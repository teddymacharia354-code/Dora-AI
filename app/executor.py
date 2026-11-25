"""Approval-gated executor, run ONLY by the worker. Safe to resume after a crash: every action in the
catalog is idempotent, and progress (verified actions) is committed after each step."""
import threading
import traceback
from .db import SessionLocal
from .models import Job, Plan, CloudAccount, audit, now
from .security import decrypt_json
from .planning import plan_digest
from .actions import ROLLBACK, validate_actions, run_action, verify_action


def _log(db, job, level, msg):
    job.log = [*job.log, {"t": now().isoformat(), "level": level, "msg": msg}]
    db.commit()


def run_job(job_id: int, lease_lost: threading.Event | None = None):
    lease_lost = lease_lost or threading.Event()
    d0 = SessionLocal()
    try:
        phase = d0.get(Job, job_id).phase
    finally:
        d0.close()
    if phase in ("tf_plan", "tf_apply"):
        from .terraform import run_tf_job
        return run_tf_job(job_id, lease_lost)
    db = SessionLocal()
    try:
        job = db.get(Job, job_id)
        plan = db.get(Plan, job.plan_id)
        job.status, job.started, plan.status = "running", job.started or now(), "executing"
        db.commit()

        # ---- preflight: never run anything that differs from what was approved ----
        if not plan.approved_hash or plan_digest(plan) != plan.approved_hash:
            raise RuntimeError("plan content does not match approved hash; aborting")
        acct = db.get(CloudAccount, plan.account_id)
        if not acct or acct.org_id != plan.org_id or acct.status != "active" or not acct.creds_enc:
            raise RuntimeError("cloud account is not active")
        actions = validate_actions(plan.actions, acct.provider)
        creds = decrypt_json(acct.creds_enc)

        # ---- resume: keep the contiguous prefix of actions already executed AND verified ----
        verification = []
        for v in job.verification or []:
            if v.get("verified") and v.get("index") == len(verification):
                verification.append(v)
            else:
                break
        start = len(verification)
        if job.attempts > 1:
            _log(db, job, "warn", f"Attempt {job.attempts}: resuming after interruption at action {start + 1} "
                                  f"({start} already verified). Actions are idempotent.")
        _log(db, job, "info", f"Preflight OK. {len(actions) - start} action(s) to run on {acct.name}.")

        done, failed, cancelled = start, False, False
        for i in range(start, len(actions)):
            act = actions[i]
            if lease_lost.is_set():
                _log(db, job, "warn", "Lease lost; stopping. Another worker will resume this job.")
                return
            db.refresh(job)
            if job.cancel_requested:
                cancelled = True
                _log(db, job, "warn", f"Cancelled before action {i + 1}; remaining actions skipped.")
                break
            _log(db, job, "info", f"[{i + 1}/{len(actions)}] {act['type']} {act['params']}")
            try:
                res = run_action(creds, act, {"plan_id": plan.id, "index": i})
                _log(db, job, "info", f"  executed: {res}")
            except Exception as e:
                failed = True
                _log(db, job, "error", f"  FAILED: {type(e).__name__}: {e}")
                verification.append({"index": i, "type": act["type"], "executed": False, "verified": False,
                                     "detail": f"execution failed: {e}"})
                break
            try:
                ok, detail = verify_action(creds, act, res)
            except Exception as e:
                ok, detail = False, f"verification error: {type(e).__name__}: {e}"
            verification.append({"index": i, "type": act["type"], "executed": True, "verified": ok, "detail": detail})
            _log(db, job, "info" if ok else "error", f"  verify: {'PASS' if ok else 'FAIL'} - {detail}")
            job.verification = list(verification)
            db.commit()
            if not ok:
                failed = True
                break
            done += 1

        for j in range(len(verification), len(actions)):
            verification.append({"index": j, "type": actions[j]["type"], "executed": False, "verified": False,
                                 "detail": "skipped"})
        job.verification = verification
        if cancelled:
            job.status, plan.status = "cancelled", ("partial" if done else "cancelled")
        elif not failed:
            job.status, plan.status = "completed", "completed"
        else:
            job.status, plan.status = "failed", ("partial" if done else "failed")
        job.finished, job.locked_until = now(), None
        if failed or cancelled:
            # Partial-failure report: what ran, and how each step that ran could be reverted. Dora does NOT revert
            # automatically (no v1 action is marked safe_auto_rollback); a human decides and approves a new plan.
            ran = [v for v in verification if v.get("executed")]
            guidance = [{"index": v["index"], "type": v["type"], "verified": v["verified"],
                         "rollback": ROLLBACK.get(v["type"], {}).get("strategy", "No documented rollback; review manually.")}
                        for v in ran]
            if ran:
                _log(db, job, "warn", f"{len(ran)} action(s) ran before the stop. Nothing is reverted automatically; "
                                      "review the rollback guidance and approve a new plan if needed.")
                audit(db, plan.org_id, plan.approved_by, "job.rollback_required", plan_id=plan.id, job_id=job.id,
                      actions=guidance)
        audit(db, plan.org_id, plan.approved_by, "job.finished", plan_id=plan.id, job_id=job.id,
              status=job.status, verified=done, total=len(actions), attempts=job.attempts)
        db.commit()
    except Exception as e:
        db.rollback()
        try:
            job = db.get(Job, job_id)
            plan = db.get(Plan, job.plan_id)
            verified = sum(1 for v in (job.verification or []) if v.get("verified"))
            job.status, plan.status, job.finished = "failed", ("partial" if verified else "failed"), now()
            job.log = [*job.log, {"t": now().isoformat(), "level": "error", "msg": f"Aborted: {e}"}]
            audit(db, plan.org_id, plan.approved_by, "job.aborted", plan_id=plan.id, error=str(e))
            db.commit()
        except Exception:
            traceback.print_exc()
    finally:
        db.close()
