"""Creating Terraform plans (DB side only). The actual `terraform plan` runs in the worker."""
import re
from . import bindings, models, tfpolicy
from .config import settings
from .planning import config_hash

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,58}[a-z0-9]$")


def _require_planning():
    if settings.infra_execution_paused:
        raise ValueError("OpenTofu planning is paused on this deployment.")


def _check_project_scope(db, ws, scope):
    if ws and any(contexts.plan_workspace_id(db, p) not in (None, scope) for p in contexts.state_plans(db, ws)):
        raise ValueError("This OpenTofu project already belongs to a different organization workspace.")


def propose(db, user, account, ws_name, files, mode="apply", title="", summary="", risks=None, conv_id=None):
    _require_planning()
    if mode not in ("apply", "destroy"):
        raise ValueError("mode must be 'apply' or 'destroy'")
    if not NAME_RE.match(ws_name or ""):
        raise ValueError("workspace name: 3-60 chars, lowercase letters, digits, - and _")
    ws = db.query(models.TfWorkspace).filter_by(org_id=user.org_id, name=ws_name).first()
    if ws and ws.account_id != account.id:
        raise ValueError("this workspace belongs to a different cloud account")
    _check_project_scope(db, ws, account.workspace_id)
    if mode == "destroy":
        if not ws or not ws.state_enc:
            raise ValueError("nothing to destroy: this workspace has no state")
        files = ws.files
    files = tfpolicy.validate_files(files, account.provider)
    if not ws:
        ws = models.TfWorkspace(org_id=user.org_id, account_id=account.id, name=ws_name, files={})
        db.add(ws)
        db.flush()
    plan = models.Plan(
        org_id=user.org_id, account_id=account.id, conversation_id=conv_id, created_by=user.id,
        kind="terraform", workspace_id=ws.id, title=(title or f"Terraform {mode}: {ws_name}")[:200],
        summary=summary or "", actions=[], risks=list(risks or []),
        cost_assumptions="Terraform plans carry no cost estimate. Review resource sizes yourself.",
        needs_confirm=(mode == "destroy"), plan_hash="pending", status="planning",
        tf={"mode": mode, "organization_workspace_id": account.workspace_id})
    db.add(plan)
    db.flush()
    db.add(models.TfArtifact(plan_id=plan.id, files=files, config_hash=config_hash(files)))
    db.add(models.Job(plan_id=plan.id, phase="tf_plan", status="queued", log=[], verification=[]))
    models.audit(db, user.org_id, user.id, "tf.plan_requested", plan_id=plan.id, workspace=ws_name, mode=mode)
    db.commit()
    return plan


# ======================= v3: bound, generic, file-aware proposals =======================
import base64
import hashlib
import re as _re
from . import contexts, leastprivilege, secretscan, storage
from .planning import config_hash as _cfg_hash
from .regions import label, normalize_region

_PERM_RE = _re.compile(r"^[A-Za-z0-9\-_.:*/]{3,120}$")


def _resolve_assets(db, user, assets_in: dict | None) -> dict:
    """assets_in: {"assets/x": {"content": "text"} | {"base64": "..."} | {"attachment_id": 12}} -> {"assets/x": bytes}.
    Attachments must belong to this user and must not have been blocked by the secret scanner."""
    out = {}
    for rel, spec in (assets_in or {}).items():
        if not isinstance(spec, dict):
            raise ValueError(f"asset {rel}: give {{content}}, {{base64}} or {{attachment_id}}")
        if "attachment_id" in spec:
            att = db.get(models.Attachment, int(spec["attachment_id"]))
            if not att or att.org_id != user.org_id or att.user_id != user.id:
                raise ValueError(f"asset {rel}: attachment not found")
            if att.status != "ok" or not att.s3_key:
                raise ValueError(f"asset {rel}: the file '{att.name}' was blocked ({secretscan.describe(att.findings)}). "
                                 "Remove the secret from the file and upload it again.")
            data = storage.get(att.s3_key)
        elif "base64" in spec:
            data = base64.b64decode(spec["base64"], validate=True)
        elif "content" in spec:
            data = str(spec["content"]).encode("utf-8")
        else:
            raise ValueError(f"asset {rel}: give content, base64 or attachment_id")
        if len(data) > settings.max_upload_bytes:
            raise ValueError(f"asset {rel} is larger than {settings.max_upload_bytes // 1024 // 1024} MB")
        out[rel] = data
    return out


def _scan_for_secrets(files: dict, assets: dict):
    for name, content in files.items():
        f = secretscan.scan(content)
        if f:
            raise ValueError(f"I found what looks like a secret in {name}: {secretscan.describe(f)}. "
                             "I won't deploy it. Remove it (use a generated password or a secrets manager) and ask again.")
    for rel, data in assets.items():
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue  # binary asset: not scanned as text
        f = secretscan.scan(text)
        if f:
            raise ValueError(f"I found what looks like a secret in {rel}: {secretscan.describe(f)}. "
                             "I won't deploy it. Remove it and ask again.")


def propose_bound(db, user, conv, binding: dict, ws_name, files, assets_in=None, mode="apply", title="", summary="",
                  risks=None, est_cost=None, cost_assumptions="", required_permissions=None, origin=None):
    """Create an IaC plan bound to exactly one user + org + provider + account + region (hash v2).
    `binding` comes from bindings.resolve/switch, NEVER from the model's arguments."""
    _require_planning()
    acct, region = binding["account"], binding["region"]
    if acct is None:
        raise ValueError("No cloud account is selected for this chat. Connect one in Cloud Accounts (website) or tell me which to use.")
    if not region:
        raise ValueError(f"No region is set for {label(acct.provider)} in this chat. Ask the user which region, then switch to it.")
    region = normalize_region(acct.provider, region)
    if mode not in ("apply", "destroy"):
        raise ValueError("mode must be 'apply' or 'destroy'")
    if not NAME_RE.match(ws_name or ""):
        raise ValueError("workspace name: 3-60 chars, lowercase letters, digits, - and _")
    ws = db.query(models.TfWorkspace).filter_by(org_id=user.org_id, name=ws_name).first()
    scope = getattr(conv, "workspace_id", None) or acct.workspace_id
    if not bindings.can_use(user, acct, scope):
        raise bindings.BindingError("This cloud account is unavailable in the plan's workspace.")
    if scope is not None:
        contexts.workspace(db, user, scope, org=user.org_id)
        contexts.require(db, user, "use_cloud", org=user.org_id, workspace_id=scope)
    if ws and ws.account_id != acct.id:
        raise ValueError("this project belongs to a different cloud account; use another name or switch back to that account")
    _check_project_scope(db, ws, scope)
    if ws and ws.region and ws.region != region:
        raise ValueError(f"this project lives in {ws.region}; this chat is on {region}. Use a new project name or switch region.")
    assets = {}
    if mode == "destroy":
        if not ws or not ws.state_enc:
            raise ValueError("nothing to destroy: this project has no deployed resources")
        files = ws.files
    else:
        assets = _resolve_assets(db, user, assets_in)
        if assets:
            storage.require()
        _scan_for_secrets(files or {}, assets)
        files = tfpolicy.validate_files(files, acct.provider, assets=assets, region=region)
    meta = {}
    for rel, data in assets.items():
        meta[rel] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
                     "key": storage.put(storage.new_key(user.org_id, "asset"), data)}
    if mode == "destroy":  # reuse the assets of the last successful apply of this project (files are already stored)
        last = (db.query(models.TfArtifact).join(models.Plan, models.Plan.id == models.TfArtifact.plan_id)
                .filter(models.Plan.workspace_id == ws.id, models.Plan.status == "completed",
                        models.Plan.kind == "terraform").order_by(models.Plan.id.desc()).first())
        meta = dict(last.assets or {}) if last else {}
    req = [p for p in (required_permissions or []) if isinstance(p, str) and _PERM_RE.match(p)][:200]
    # Least privilege is derived from the configuration itself, not only from what the model remembered to declare.
    derived = leastprivilege.derive_files(files or {}, req) if mode == "apply" else {"actions": [], "types": [],
                                                                                    "underivable": [], "provider": acct.provider}
    allow = contexts.policies(db, user.org_id, scope).get("allowed_actions") or []
    leastprivilege.assert_allowed(derived["actions"], allow)
    lp = {**derived, "review": leastprivilege.review(acct.provider, derived)}
    if not ws:
        ws = models.TfWorkspace(org_id=user.org_id, account_id=acct.id, name=ws_name, files={}, region=region)
        db.add(ws)
        db.flush()
    plan = models.Plan(
        org_id=user.org_id, account_id=acct.id, conversation_id=getattr(conv, "id", None), created_by=user.id,
        kind="terraform", workspace_id=ws.id, title=(title or f"{mode}: {ws_name}")[:200], summary=summary or "",
        actions=[], risks=list(risks or []), est_monthly_cost=est_cost, cost_assumptions=cost_assumptions or "",
        needs_confirm=(mode == "destroy"), plan_hash="pending", status="planning", provider=acct.provider,
        region=region, hash_v=2, tf={"mode": mode, "required_permissions": req, "least_privilege": lp,
                                     "organization_workspace_id": scope,
                                     **({"origin": origin} if origin else {})})
    db.add(plan)
    db.flush()
    db.add(models.TfArtifact(plan_id=plan.id, files=files, assets=meta or None,
                             config_hash=_cfg_hash(files, {n: m["sha256"] for n, m in meta.items()})))
    db.add(models.Job(plan_id=plan.id, phase="tf_plan", status="queued", log=[], verification=[]))
    models.audit(db, user.org_id, user.id, "tf.plan_requested", plan_id=plan.id, workspace=ws_name, mode=mode,
                 provider=acct.provider, account_id=acct.id, region=region, assets=len(meta))
    db.commit()
    return plan


def retry_plan(db, user, old):
    """Re-create a blocked/failed IaC plan (same files + assets, same binding) for a fresh approval."""
    _require_planning()
    if old.kind != "terraform" or old.org_id != user.org_id or (old.created_by != user.id and user.role != "admin"):
        raise ValueError("plan not found")
    art = db.get(models.TfArtifact, old.id)
    acct = db.get(models.CloudAccount, old.account_id)
    bindings.assert_plan_binding(db, old, acct)
    new = models.Plan(
        org_id=old.org_id, account_id=old.account_id, conversation_id=old.conversation_id, created_by=old.created_by,
        kind="terraform", workspace_id=old.workspace_id, title=old.title, summary=old.summary.split("\n\nPlan:")[0],
        actions=[], risks=[], est_monthly_cost=old.est_monthly_cost, cost_assumptions=old.cost_assumptions,
        needs_confirm=old.tf.get("mode") == "destroy", plan_hash="pending", status="planning", provider=old.provider,
        region=old.region, hash_v=old.hash_v, retry_of=old.id,
        tf={"mode": old.tf["mode"], "required_permissions": old.tf.get("required_permissions", []),
            "organization_workspace_id": contexts.plan_workspace_id(db, old)})
    db.add(new)
    db.flush()
    db.add(models.TfArtifact(plan_id=new.id, files=art.files, assets=art.assets, config_hash=art.config_hash))
    db.add(models.Job(plan_id=new.id, phase="tf_plan", status="queued", log=[], verification=[]))
    models.audit(db, user.org_id, user.id, "tf.plan_retried", plan_id=new.id, retry_of=old.id)
    db.commit()
    return new
