"""OpenTofu runner (worker side; module keeps its historical name). Phases:
  tf_plan : init + `plan -out` in a temp dir, store the encrypted binary plan, summarize -> plan becomes 'proposed'
  tf_apply: only after human approval. Verifies the approved digest, applies THE SAVED PLAN FILE (not the config),
            persists state while running, then verifies by re-planning (must be empty) / state list (destroy)."""
import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from sqlalchemy import or_, select, update
import io
import tarfile
from . import bindings, leastprivilege, permissions, plandiff, pricing, storage, tfpolicy
from .config import settings
from .db import SessionLocal
from .models import CloudAccount, Job, Memory, Plan, Resource, TfArtifact, TfWorkspace, audit, now
from .planning import config_hash, plan_digest
from .security import decrypt_bytes, decrypt_json, encrypt_bytes

TF_BIN = os.getenv("TERRAFORM_BIN", "tofu")  # OpenTofu (MPL 2.0). Terraform >= 1.6 is BSL: do not ship it.
MAX_GEN_BYTES = 20 * 1024 * 1024
_SKIP_GEN = {"tfplan", "terraform.tfstate", "terraform.tfstate.backup", ".terraform.lock.hcl"}
CACHE = os.getenv("TF_PLUGIN_CACHE_DIR", "/var/cache/dora-tf")
PLAN_TIMEOUT = int(os.getenv("TF_PLAN_TIMEOUT", "900"))
APPLY_TIMEOUT = int(os.getenv("TF_APPLY_TIMEOUT", "3600"))


# ---------- helpers ----------
def provider_env(acct, creds, workdir, region=None):
    """Minimal environment: NEVER pass the app's own env (JWT/Fernet/API keys) to tofu.
    region = the plan's bound region (hash v2). TF_VAR_dora_region lets configs say `region = var.dora_region`."""
    from . import cloudauth
    creds = cloudauth.resolve(acct.provider, creds)  # role/federated connections get short-lived credentials
    env = {"PATH": os.environ.get("PATH", ""), "HOME": workdir, "TMPDIR": workdir, "TF_IN_AUTOMATION": "1",
           "TF_INPUT": "0", "CHECKPOINT_DISABLE": "1", "DISABLE_CHECKPOINT": "1"}
    if region:
        env["TF_VAR_dora_region"] = region
    if CACHE:
        os.makedirs(CACHE, exist_ok=True)
        env["TF_PLUGIN_CACHE_DIR"] = CACHE
    if acct.provider == "aws":
        rg = region or creds.get("region", "us-east-1")
        env.update(AWS_ACCESS_KEY_ID=creds["access_key_id"], AWS_SECRET_ACCESS_KEY=creds["secret_access_key"],
                   AWS_REGION=rg, AWS_DEFAULT_REGION=rg, AWS_EC2_METADATA_DISABLED="true")
        if creds.get("session_token"):
            env["AWS_SESSION_TOKEN"] = creds["session_token"]
        secrets = [creds["secret_access_key"], creds.get("session_token", "")]
    elif acct.provider == "azure":
        env.update(ARM_TENANT_ID=creds["tenant_id"], ARM_CLIENT_ID=creds["client_id"],
                   ARM_CLIENT_SECRET=creds["client_secret"], ARM_SUBSCRIPTION_ID=creds["subscription_id"])
        secrets = [creds["client_secret"]]
    else:
        info = creds["service_account_info"]
        env.update(GOOGLE_CREDENTIALS=json.dumps(info), GOOGLE_PROJECT=info["project_id"])
        if region:
            env["GOOGLE_REGION"] = region
        secrets = [info["private_key"], info.get("private_key_id", "")]
    return env, [x for x in secrets if x]


def _redact(s, secrets):
    for x in secrets:
        s = s.replace(x, "***")
    return s


def _log(db, job, level, *lines):
    t = now().isoformat()
    job.log = [*job.log, *({"t": t, "level": level, "msg": m} for m in lines)]
    db.commit()


def _stage(db, job, plan, name, started):
    """Record one real stage duration (ms) on the plan, alongside the human-readable progress stage.

    Timings are numbers only: no prompts, resource names, HCL, logs or credentials ever go here.
    """
    ms = int((time.monotonic() - started) * 1000)
    tf = dict(plan.tf or {})
    timings = dict(tf.get("timings") or {})
    timings[name] = timings.get(name, 0) + ms
    tf["timings"] = timings
    tf["stage"] = name
    plan.tf = tf
    _log(db, job, "timing", f"{name}: {ms} ms")
    return ms


def _save_state(db, ws_id, path, last_hash):
    try:
        data = open(path, "rb").read()
    except FileNotFoundError:
        return last_hash
    h = hashlib.sha256(data).hexdigest()
    if h == last_hash:
        return last_hash
    try:
        serial = int(json.loads(data).get("serial", 0))
    except Exception:
        return last_hash  # partially written; try again next tick
    ws = db.get(TfWorkspace, ws_id)
    db.refresh(ws)
    ws.state_enc, ws.state_serial, ws.updated = encrypt_bytes(data), serial, now()
    db.commit()
    try:  # durable copy for restore/export; never fail the apply because a backup failed
        from . import statebackup
        statebackup.backup(db, ws, "apply")
    except Exception as e:
        print(f"[tf] state backup failed for workspace {ws_id}: {type(e).__name__}", flush=True)
    return h


def acquire_ws(db, ws_id, job_id):
    t = now()
    live = select(Job.id).where(Job.status == "running", Job.locked_until > t)
    r = db.execute(update(TfWorkspace).where(
        TfWorkspace.id == ws_id,
        or_(TfWorkspace.busy_job_id.is_(None), TfWorkspace.busy_job_id == job_id,
            TfWorkspace.busy_job_id.not_in(live))).values(busy_job_id=job_id))
    db.commit()
    return r.rowcount == 1


def release_ws(ws_id, job_id):
    if not ws_id:
        return
    db = SessionLocal()
    try:
        db.execute(update(TfWorkspace).where(TfWorkspace.id == ws_id, TfWorkspace.busy_job_id == job_id)
                   .values(busy_job_id=None))
        db.commit()
    finally:
        db.close()


def _run(args, db, job, workdir, env, secrets, timeout, lease_lost, ws_id=None, state_last=None):
    """Run terraform, streaming (redacted) output into the job log. Honors cancel (SIGINT = graceful stop),
    timeout (kill) and, when ws_id is given, snapshots state to the DB every few seconds."""
    proc = subprocess.Popen([TF_BIN, *args], cwd=workdir, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    stop, flags = threading.Event(), {"cancel": False, "timeout": False}
    sp = os.path.join(workdir, "terraform.tfstate")

    def watch():
        wdb, t0, last = SessionLocal(), time.time(), state_last
        try:
            while not stop.wait(3):
                if time.time() - t0 > timeout:
                    flags["timeout"] = True
                    proc.kill()
                    return
                c = wdb.execute(select(Job.cancel_requested).where(Job.id == job.id)).scalar()
                wdb.commit()
                if (c or lease_lost.is_set()) and not flags["cancel"]:
                    flags["cancel"] = True
                    try:
                        proc.send_signal(signal.SIGINT)
                    except ProcessLookupError:
                        pass
                if ws_id is not None:
                    last = _save_state(wdb, ws_id, sp, last)
        finally:
            wdb.close()

    th = threading.Thread(target=watch, daemon=True)
    th.start()
    buf, t = [], time.time()
    try:
        for line in proc.stdout:
            buf.append(_redact(line.rstrip(), secrets))
            if len(buf) >= 25 or time.time() - t > 2:
                _log(db, job, "info", *buf)
                buf, t = [], time.time()
        rc = proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
        stop.set()
        th.join(timeout=10)
        if buf:
            _log(db, job, "info", *buf)
    return rc, flags


def _capture(args, workdir, env, secrets, timeout=300):
    r = subprocess.run([TF_BIN, *args], cwd=workdir, env=env, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, _redact(r.stderr[-1500:], secrets)


def _safe_join(workdir, rel):
    full = os.path.normpath(os.path.join(workdir, rel))
    if rel.startswith("/") or ".." in rel.split("/") or not full.startswith(os.path.normpath(workdir) + os.sep):
        raise RuntimeError(f"unsafe path {rel!r}")
    return full


def _write_assets(workdir, assets):
    for rel, data in (assets or {}).items():
        full = _safe_join(workdir, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)


def _pack_generated(workdir, files, assets):
    """Files tofu generated during plan (e.g. build/fn.zip from archive_file). The saved plan refers to them by hash, so
    apply must see byte-identical copies: we store them next to the plan and restore them before apply."""
    known, out, total = set(files) | set(assets or {}), {}, 0
    for root, dirs, fs in os.walk(workdir):
        dirs[:] = [d for d in dirs if d != ".terraform"]
        for fn in fs:
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, workdir)
            if rel in _SKIP_GEN or rel in known or os.path.islink(full):
                continue
            data = open(full, "rb").read()
            total += len(data)
            if total > MAX_GEN_BYTES:
                raise RuntimeError("generated files are too large")
            out[rel] = data
    if not out:
        return None, None
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel in sorted(out):
            ti = tarfile.TarInfo(rel)
            ti.size, ti.mtime, ti.mode = len(out[rel]), 0, 0o644
            tar.addfile(ti, io.BytesIO(out[rel]))
    blob = buf.getvalue()
    return blob, hashlib.sha256(blob).hexdigest()


def _unpack_generated(workdir, blob):
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for m in tar.getmembers():
            if not m.isreg():
                raise RuntimeError("generated archive contains a non-file entry")
            full = _safe_join(workdir, m.name)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(tar.extractfile(m).read())


def _write_tree(workdir, files, state_enc=None, lock=None, plan_bytes=None, assets=None):
    _write_assets(workdir, assets)
    for name, content in files.items():
        with open(os.path.join(workdir, name), "w") as f:
            f.write(content)
    if state_enc:
        with open(os.path.join(workdir, "terraform.tfstate"), "wb") as f:
            f.write(decrypt_bytes(state_enc))
    if lock:
        with open(os.path.join(workdir, ".terraform.lock.hcl"), "w") as f:
            f.write(lock)
    if plan_bytes:
        with open(os.path.join(workdir, "tfplan"), "wb") as f:
            f.write(plan_bytes)


# ---------- permission handling ----------
def _recent_log(job, n=400):
    return "\n".join(l.get("msg", "") for l in (job.log or [])[-n:])


def _fix(acct, creds, plan, text, perms=None):
    perms = perms if perms is not None else permissions.parse_denied(text, acct.provider)
    principal, project, member = None, "", ""
    if acct.provider == "aws":
        pr = permissions.aws_principal(text)
        principal = pr[1] if pr else None
    elif acct.provider == "gcp":
        info = (creds or {}).get("service_account_info", {})
        project, member = info.get("project_id", ""), "serviceAccount:" + info.get("client_email", "")
    return permissions.fix_card(acct.provider, perms, principal=principal, account=acct.name,
                                region=plan.region or "", project=project, member=member)


def _block(db, job, plan, acct, creds, text, perms=None):
    """Stop before anything is applied and show the friendly fix card instead of the raw cloud error."""
    fix = _fix(acct, creds, plan, text, perms)
    plan.tf = {**(plan.tf or {}), "permission_fix": fix}
    plan.status, job.status, job.finished, job.locked_until = "blocked", "failed", now(), None
    job.verification = [{"index": 0, "type": "permissions", "executed": False, "verified": False,
                         "detail": fix["title"]}]
    _log(db, job, "warn", "Permissions are missing, so nothing was changed. " + fix["title"] + ".")
    audit(db, plan.org_id, plan.created_by, "tf.blocked_permissions", plan_id=plan.id, missing=fix["missing"])
    db.commit()


# ---------- entry ----------
def run_tf_job(job_id, lease_lost):
    if settings.infra_execution_paused:
        raise RuntimeError("OpenTofu is paused on this deployment.")
    db, workdir, ws_id = SessionLocal(), None, None
    try:
        job = db.get(Job, job_id)
        plan = db.get(Plan, job.plan_id)
        job.status, job.started = "running", job.started or now()
        db.commit()
        ws_id = plan.workspace_id
        workdir = tempfile.mkdtemp(prefix="dora-tf-")
        (_do_plan if job.phase == "tf_plan" else _do_apply)(db, job, plan, workdir, lease_lost)
    except Exception as e:
        db.rollback()
        try:
            job, plan = db.get(Job, job_id), db.get(Plan, db.get(Job, job_id).plan_id)
            was_applying = job.phase == "tf_apply" and plan.status == "executing"
            job.status, job.finished = "failed", now()
            plan.status = "partial" if was_applying else "failed"
            job.log = [*job.log, {"t": now().isoformat(), "level": "error", "msg": f"Aborted: {type(e).__name__}: {e}"}]
            acct = db.get(CloudAccount, plan.account_id)
            if acct and acct.creds_enc and permissions.looks_denied(f"{e}\n{_recent_log(job)}", acct.provider):
                plan.tf = {**(plan.tf or {}), "permission_fix": _fix(acct, decrypt_json(acct.creds_enc), plan,
                                                                  f"{e}\n{_recent_log(job)}")}
            audit(db, plan.org_id, plan.approved_by, "job.aborted", plan_id=plan.id, error=str(e)[:300])
            db.commit()
        except Exception:
            pass
    finally:
        release_ws(ws_id, job_id)
        if workdir:
            shutil.rmtree(workdir, ignore_errors=True)
        db.close()


def _load_assets(art):
    """Fetch assets from S3 and verify every hash against what was recorded (and hashed into the approval digest)."""
    out = {}
    for rel, meta in (art.assets or {}).items():
        data = storage.get(meta["key"])
        if hashlib.sha256(data).hexdigest() != meta["sha256"]:
            raise RuntimeError(f"asset {rel} was modified in storage; aborting")
        out[rel] = data
    return out


def _setup(db, job, plan, workdir):
    ws, acct = db.get(TfWorkspace, plan.workspace_id), db.get(CloudAccount, plan.account_id)
    bindings.assert_plan_binding(db, plan, acct)  # user + org + provider + account + region, re-checked at execution
    if not ws or ws.org_id != plan.org_id or ws.account_id != acct.id:
        raise RuntimeError("workspace does not match account")
    v2 = (plan.hash_v or 1) >= 2
    region = plan.region if v2 else None
    if v2 and ws.region and ws.region != plan.region:
        raise RuntimeError(f"this workspace lives in {ws.region}; the plan is for {plan.region}")
    art = db.get(TfArtifact, plan.id)
    assets = _load_assets(art) if art and art.assets else {}
    if not art or config_hash(art.files, {n: m["sha256"] for n, m in (art.assets or {}).items()}) != art.config_hash:
        raise RuntimeError("configuration snapshot missing or modified")
    # re-validate at execution time, never trust stored data (includes the region/provider/assets sandbox rules)
    tfpolicy.validate_files(art.files, acct.provider, assets=assets if v2 else None, region=region)
    if not acquire_ws(db, ws.id, job.id):
        raise RuntimeError("workspace is busy with another job; try again when it finishes")
    creds = decrypt_json(acct.creds_enc)
    env, secrets = provider_env(acct, creds, workdir, region)
    return ws, acct, art, env, secrets, assets, creds


def _do_plan(db, job, plan, workdir, lease_lost):
    ws, acct, art, env, secrets, assets, creds = _setup(db, job, plan, workdir)
    mode = plan.tf["mode"]
    req = [str(x) for x in (plan.tf.get("required_permissions") or [])][:200]
    if req and mode == "apply":  # best-effort preflight (AWS: IAM simulation, GCP: testIamPermissions)
        t = time.monotonic()
        missing = permissions.preflight(acct.provider, creds, req)
        _stage(db, job, plan, "preflight", t)
        if missing:
            return _block(db, job, plan, acct, creds, "", perms=missing)
    _write_tree(workdir, art.files, ws.state_enc, assets=assets)
    _log(db, job, "info", f"tofu init ({acct.provider}, workspace {ws.name})")
    t = time.monotonic()
    rc, _ = _run(["init", "-input=false", "-no-color"], db, job, workdir, env, secrets, PLAN_TIMEOUT, lease_lost)
    _stage(db, job, plan, "init", t)
    if rc != 0:
        if permissions.looks_denied(_recent_log(job), acct.provider):
            return _block(db, job, plan, acct, creds, _recent_log(job))
        raise RuntimeError("tofu init failed (see log)")
    args = ["plan", "-input=false", "-no-color", "-detailed-exitcode", "-out=tfplan"] + (["-destroy"] if mode == "destroy" else [])
    _log(db, job, "info", f"tofu {' '.join(args[:1] + (['-destroy'] if mode == 'destroy' else []))}")
    t = time.monotonic()
    rc, flags = _run(args, db, job, workdir, env, secrets, PLAN_TIMEOUT, lease_lost)
    _stage(db, job, plan, "plan", t)
    if rc == 0:
        # Same rule as below: a plan withdrawn while this job ran stays withdrawn instead of being completed.
        if plan.status == "planning":
            plan.status = "completed"
        job.status, job.finished = "completed", now()
        _log(db, job, "info", "No changes: infrastructure already matches the configuration.")
        timings = dict((plan.tf or {}).get("timings") or {})
        if job.started:
            timings["job_total"] = int((models_as_utc(now()) - models_as_utc(job.started)).total_seconds() * 1000)
        plan.tf = {**(plan.tf or {}), "timings": timings, "stage": "completed"}
        job.verification = [{"index": 0, "type": "terraform_plan", "executed": True, "verified": True,
                             "detail": "no changes required"}]
        db.commit()
        return
    if rc != 2:
        if permissions.looks_denied(_recent_log(job), acct.provider):
            return _block(db, job, plan, acct, creds, _recent_log(job))
        raise RuntimeError("tofu plan failed" + (" (timed out)" if flags["timeout"] else "") + " (see log)")
    t = time.monotonic()
    rc, out, err = _capture(["show", "-json", "tfplan"], workdir, env, secrets)
    if rc != 0:
        raise RuntimeError(f"tofu show failed: {err}")
    pj = json.loads(out)
    changes, counts, risks = tfpolicy.summarize_plan(pj)
    # Human-readable diff, grounded cost and the plan's real permission set: all derived from the saved plan.
    detail = plandiff.describe(pj)
    cost = (pricing.estimate_from_plan(pj) if acct.provider == "aws" else pricing.unsupported(acct.provider))
    derived = leastprivilege.derive_plan(pj, req)
    lp = {**derived, "review": leastprivilege.review(acct.provider, derived)}
    plan_bytes = open(os.path.join(workdir, "tfplan"), "rb").read()
    lock = None
    lock_path = os.path.join(workdir, ".terraform.lock.hcl")
    if os.path.exists(lock_path):
        lock = open(lock_path).read()
    enc = encrypt_bytes(plan_bytes)
    if storage.enabled():  # saved plans live in S3 (KMS); the blob is also Fernet-encrypted
        art.plan_key, art.plan_enc = storage.put(storage.new_key(plan.org_id, "plan"), enc.encode()), None
    else:
        art.plan_enc = enc
    art.lock_file = lock
    gen_blob, gen_sha = _pack_generated(workdir, art.files, assets)
    if gen_blob:
        art.gen_key = storage.put(storage.new_key(plan.org_id, "gen"), gen_blob)
    plan.actions = changes
    plan.risks = [*plan.risks, *risks]
    plan.summary = (plan.summary + "\n\n" if plan.summary else "") + (
        f"Plan: {counts['create']} to add, {counts['update']} to change, "
        f"{counts['delete']} to destroy, {counts['replace']} to replace.")
    plan.needs_confirm = (plan.needs_confirm or counts["delete"] > 0 or counts["replace"] > 0
                          or bool(detail.get("irreversible")))
    if cost.get("monthly_usd") is not None:
        plan.est_monthly_cost = float(cost["monthly_usd"])
        plan.cost_assumptions = " ".join(cost.get("notes") or [])[:2000]
    plan.tf = {**plan.tf, "config_hash": art.config_hash, "plan_sha256": hashlib.sha256(plan_bytes).hexdigest(),
               "state_serial": ws.state_serial, "counts": counts, "gen_sha256": gen_sha,
               "changes": detail, "cost": cost, "least_privilege": lp}
    if os.environ.get("DORA_GRAPH_ROOT"):
        from .graph.impact import change_targets

        plan.tf = {**plan.tf, "dii_targets": change_targets(pj)}
    plan.plan_hash = plan_digest(plan)
    # A plan withdrawn while this job ran (the automation run was cancelled) must stay withdrawn: only a plan still
    # waiting for the job may move to "proposed".
    if plan.status == "planning":
        plan.status = "proposed"
    job.status, job.finished = "completed", now()
    timings = dict((plan.tf or {}).get("timings") or {})
    timings["plan_save"] = timings.get("plan_save", 0) + int((time.monotonic() - t) * 1000)
    timings["job_total"] = int((now() - job.started).total_seconds() * 1000) if job.started else None
    plan.tf = {**(plan.tf or {}), "timings": timings, "stage": "proposed"}
    job.verification = [{"index": 0, "type": "terraform_plan", "executed": True, "verified": True,
                         "detail": f"plan saved: {counts}"}]
    _log(db, job, "info", f"Plan ready for approval: {counts}")
    audit(db, plan.org_id, plan.created_by, "tf.plan_ready", plan_id=plan.id, counts=counts)
    db.commit()


def _do_apply(db, job, plan, workdir, lease_lost):
    from .approvals import require_execution_approval
    require_execution_approval(db, plan)
    ws, acct, art, env, secrets, assets, creds = _setup(db, job, plan, workdir)
    tf = plan.tf or {}
    if art.plan_key:
        plan_bytes = decrypt_bytes(storage.get(art.plan_key).decode())
    elif art.plan_enc:
        plan_bytes = decrypt_bytes(art.plan_enc)
    else:
        raise RuntimeError("saved plan is missing")
    if hashlib.sha256(plan_bytes).hexdigest() != tf["plan_sha256"]:
        raise RuntimeError("saved plan was modified after approval; aborting")
    if config_hash(art.files, {n: m["sha256"] for n, m in (art.assets or {}).items()}) != tf["config_hash"]:
        raise RuntimeError("configuration changed after approval; aborting")
    if ws.state_serial != tf["state_serial"]:
        raise RuntimeError(f"state changed since the plan (serial {tf['state_serial']} -> {ws.state_serial}); create a new plan")
    gen_blob = None
    if tf.get("gen_sha256"):
        gen_blob = storage.get(art.gen_key)
        if hashlib.sha256(gen_blob).hexdigest() != tf["gen_sha256"]:
            raise RuntimeError("generated build files were modified after approval; aborting")
    mode, before = tf["mode"], ws.state_serial
    _write_tree(workdir, art.files, ws.state_enc, art.lock_file, plan_bytes, assets=assets)
    if gen_blob:
        _unpack_generated(workdir, gen_blob)
    plan.status = "executing"
    db.commit()
    # Approval waiting is reported separately from execution: it is a human delay, not compute.
    if plan.approved_at and job.started:
        wait = int((models_as_utc(job.started) - models_as_utc(plan.approved_at)).total_seconds() * 1000)
        _merge_timings(plan, {"approval_wait": max(0, wait)})
        _log(db, job, "timing", f"approval_wait: {max(0, wait)} ms (human approval, excluded from execution)")
    _log(db, job, "info", "Preflight OK (approved digest, user, account, region, plan hash, config hash, state serial all match).")
    t = time.monotonic()
    rc, _ = _run(["init", "-input=false", "-no-color", "-lockfile=readonly"], db, job, workdir, env, secrets, PLAN_TIMEOUT, lease_lost)
    _stage(db, job, plan, "init_apply", t)
    if rc != 0:
        raise RuntimeError("tofu init failed (see log)")
    sp = os.path.join(workdir, "terraform.tfstate")
    last = hashlib.sha256(open(sp, "rb").read()).hexdigest() if os.path.exists(sp) else None
    _log(db, job, "info", "tofu apply (saved plan)")
    t = time.monotonic()
    rc, flags = _run(["apply", "-input=false", "-no-color", "tfplan"], db, job, workdir, env, secrets,
                     APPLY_TIMEOUT, lease_lost, ws_id=ws.id, state_last=last)
    _stage(db, job, plan, "apply", t)
    _save_state(db, ws.id, sp, last)  # final snapshot, even after failure/cancel
    db.refresh(ws)
    changed = ws.state_serial != before
    entry = {"index": 0, "type": f"terraform_{mode}", "executed": rc == 0, "verified": False, "detail": ""}
    if flags["cancel"] or rc != 0:
        why = "cancelled" if flags["cancel"] else ("timed out" if flags["timeout"] else f"exit code {rc}")
        entry["detail"] = f"apply {why}; state {'partially changed (snapshot saved)' if changed else 'unchanged'}"
        job.status = "cancelled" if flags["cancel"] else "failed"
        plan.status = "partial" if changed else ("cancelled" if flags["cancel"] else "failed")
        text = _recent_log(job)
        if not flags["cancel"] and permissions.looks_denied(text, acct.provider):
            fix = _fix(acct, creds, plan, text)
            plan.tf = {**plan.tf, "permission_fix": fix}
            entry["detail"] = fix["title"] + ("; some resources were already created" if changed else "; nothing was changed")
    else:
        t = time.monotonic()
        ok, detail = _verify(mode, workdir, env, secrets)
        _stage(db, job, plan, "verify", t)
        entry["verified"], entry["detail"] = ok, detail
        if ok:
            job.status, plan.status = "completed", "completed"
            if mode == "apply":
                ws.files = art.files
            ws.region = plan.region or ws.region
            outs = _outputs_dict(workdir, env, secrets)
            _log(db, job, "info", "Outputs (non-sensitive): " + json.dumps(outs, default=str)[:1500])
            _record_success(db, plan, acct, ws, mode, outs, workdir, env, secrets)
        else:
            job.status, plan.status = "failed", "partial"  # applied, but reality does not match: say so
    _log(db, job, "info" if entry["verified"] else "error", f"verify: {'PASS' if entry['verified'] else 'FAIL'} - {entry['detail']}")
    timings = dict((plan.tf or {}).get("timings") or {})
    if job.started:
        timings["job_total"] = int((models_as_utc(now()) - models_as_utc(job.started)).total_seconds() * 1000)
    plan.tf = {**(plan.tf or {}), "timings": timings, "stage": "finished" if entry["verified"] else "failed"}
    job.verification, job.finished, job.locked_until = [entry], now(), None
    audit(db, plan.org_id, plan.approved_by, "job.finished", plan_id=plan.id, job_id=job.id, status=job.status,
          verified=entry["verified"], kind="terraform")
    db.commit()


def _merge_timings(plan, values: dict):
    tf = dict(plan.tf or {})
    timings = dict(tf.get("timings") or {})
    for k, v in values.items():
        if v is not None:
            timings[k] = v
    tf["timings"] = timings
    plan.tf = tf


def models_as_utc(dt):
    """SQLite returns naive datetimes; compare them in UTC (same helper as models.as_utc)."""
    from .models import as_utc
    return as_utc(dt)


def _verify(mode, workdir, env, secrets):
    """Verification reads the REAL cloud through the provider: a fresh refresh + plan must show no differences."""
    if mode == "destroy":
        rc, out, err = _capture(["state", "list"], workdir, env, secrets)
        if rc == 0 and not out.strip():
            return True, "state is empty: all managed resources destroyed"
        return False, f"resources remain in state: {out.strip()[:300] or err}"
    rc, out, err = _capture(["plan", "-detailed-exitcode", "-input=false", "-no-color", "-lock=false"],
                            workdir, env, secrets, timeout=PLAN_TIMEOUT)
    if rc == 0:
        return True, "re-checked against the cloud API: everything exists and matches the plan"
    if rc == 2:
        return False, "re-check still shows differences: what exists in the cloud differs from the plan (drift or a non-idempotent resource)"
    return False, f"verification check failed: {err}"


def _outputs_dict(workdir, env, secrets):
    try:
        rc, out, _ = _capture(["output", "-json"], workdir, env, secrets, timeout=60)
        o = json.loads(out) if rc == 0 and out.strip() else {}
        return {k: v.get("value") for k, v in o.items() if not v.get("sensitive")}
    except Exception:
        return {}


def _outputs(workdir, env, secrets):  # kept for compatibility
    return "Outputs (non-sensitive): " + json.dumps(_outputs_dict(workdir, env, secrets), default=str)[:1500]


_SKIP_TYPES = ("random_", "archive_", "time_", "null_", "tls_")


def _resource_rows(state_json: dict):
    """From `tofu show -json` -> [(type, name, identifier)] for managed resources worth listing in the Library."""
    root = (state_json.get("values") or {}).get("root_module") or {}
    out = []
    for r in root.get("resources") or []:
        if r.get("mode") != "managed" or str(r.get("type", "")).startswith(_SKIP_TYPES):
            continue
        v = r.get("values") or {}
        ident = (v.get("arn") or v.get("website_endpoint") or v.get("self_link") or v.get("id") or v.get("name") or "")
        out.append((r["type"], r["name"], str(ident)[:500]))
    return out[:500]


def _record_success(db, plan, acct, ws, mode, outs, workdir, env, secrets):
    """Persist outputs (S3 + plan), the resource list (Library/Projects/search) and a long-term 'past deploy' memory."""
    try:
        meta = {**(plan.tf or {}), "outputs": outs}
        if storage.enabled():
            meta["outputs_key"] = storage.put(storage.new_key(plan.org_id, "out"),
                                              json.dumps({"plan_id": plan.id, "outputs": outs}, default=str).encode(),
                                              "application/json")
        plan.tf = meta
        db.query(Resource).filter_by(workspace_id=ws.id).delete()
        if mode == "apply":
            rc, out, _ = _capture(["show", "-json"], workdir, env, secrets, timeout=120)
            if rc == 0 and out.strip():
                for typ, name, ident in _resource_rows(json.loads(out)):
                    db.add(Resource(org_id=plan.org_id, user_id=plan.created_by, account_id=acct.id, workspace_id=ws.id,
                                    plan_id=plan.id, conversation_id=plan.conversation_id, provider=acct.provider,
                                    region=plan.region or "", type=typ, name=name, identifier=ident))
            shown = "; ".join(f"{k}={v}" for k, v in list(outs.items())[:6])[:500]
            db.add(Memory(org_id=plan.org_id, user_id=plan.created_by, kind="deploy", key=f"plan-{plan.id}",
                          value=f"{plan.title} on {acct.name} ({acct.provider}, {plan.region}). Workspace {ws.name}."
                                + (f" Outputs: {shown}" if shown else ""),
                          conversation_id=plan.conversation_id, plan_id=plan.id))
        else:
            db.add(Memory(org_id=plan.org_id, user_id=plan.created_by, kind="deploy", key=f"plan-{plan.id}",
                          value=f"Destroyed workspace {ws.name} on {acct.name} ({plan.region}).",
                          conversation_id=plan.conversation_id, plan_id=plan.id))
        db.commit()
    except Exception as e:  # never fail a successful deploy because bookkeeping failed
        db.rollback()
        print(f"[tf] bookkeeping failed for plan {plan.id}: {type(e).__name__}", flush=True)
