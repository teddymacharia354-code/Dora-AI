"""Durable job worker:  python -m app.worker
- Claims jobs from the DB atomically (works on Postgres and SQLite, multiple workers are safe).
- Holds a lease renewed by a heartbeat thread. If the worker dies, the lease expires and another
  worker resumes the job (verified actions are skipped, all actions are idempotent).
- A job interrupted more than MAX_ATTEMPTS times is failed for human review instead of looping."""
import os
import signal
import socket
import threading
import uuid
from datetime import timedelta
from sqlalchemy import and_, or_, select, update
from .config import settings
from .db import SessionLocal
from . import channels
from .executor import run_job
from .models import Job, Plan, audit, now

WORKER_ID = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
LEASE_SECONDS = int(os.getenv("JOB_LEASE_SECONDS", "60"))
HEARTBEAT_SECONDS = int(os.getenv("JOB_HEARTBEAT_SECONDS", "15"))
POLL_SECONDS = float(os.getenv("JOB_POLL_SECONDS", "2"))
MAX_ATTEMPTS = int(os.getenv("JOB_MAX_ATTEMPTS", "3"))
_stop = threading.Event()


def _claimable(t):
    return or_(Job.status == "queued", and_(Job.status == "running", Job.locked_until < t))


def claim(db, worker_id: str = WORKER_ID, lease: int = LEASE_SECONDS):
    """Atomically claim one job. Returns job id or None."""
    t = now()
    ids = db.execute(select(Job.id).where(_claimable(t)).order_by(Job.id).limit(5)).scalars().all()
    for jid in ids:
        r = db.execute(update(Job).where(Job.id == jid, _claimable(t)).values(
            status="running", locked_by=worker_id, locked_until=t + timedelta(seconds=lease),
            attempts=Job.attempts + 1))
        db.commit()
        if r.rowcount == 1:
            return jid
    return None


def _heartbeat(jid, stop, lost):
    db = SessionLocal()
    try:
        while not stop.wait(HEARTBEAT_SECONDS):
            r = db.execute(update(Job).where(Job.id == jid, Job.locked_by == WORKER_ID, Job.status == "running")
                           .values(locked_until=now() + timedelta(seconds=LEASE_SECONDS)))
            db.commit()
            if r.rowcount != 1:
                lost.set()
                return
    finally:
        db.close()


def _fail_exhausted(jid):
    db = SessionLocal()
    try:
        job = db.get(Job, jid)
        plan = db.get(Plan, job.plan_id)
        verified = sum(1 for v in (job.verification or []) if v.get("verified"))
        job.status, plan.status, job.finished, job.locked_until = "failed", ("partial" if verified else "failed"), now(), None
        job.log = [*job.log, {"t": now().isoformat(), "level": "error",
                              "msg": f"Interrupted {job.attempts - 1} times; not retrying. Needs human review. "
                                     f"{verified} action(s) were verified before interruption."}]
        audit(db, plan.org_id, plan.approved_by, "job.abandoned", plan_id=plan.id, job_id=job.id)
        db.commit()
    finally:
        db.close()


def _fail_interrupted_apply(jid):
    db = SessionLocal()
    try:
        job = db.get(Job, jid)
        plan = db.get(Plan, job.plan_id)
        job.status, plan.status, job.finished, job.locked_until = "failed", "partial", now(), None
        job.log = [*job.log, {"t": now().isoformat(), "level": "error", "msg":
                              "Terraform apply was interrupted. It is NOT auto-resumed (a half-applied plan cannot be "
                              "safely replayed). The last state snapshot was saved. Create a new plan to reconcile."}]
        audit(db, plan.org_id, plan.approved_by, "job.abandoned", plan_id=plan.id, job_id=job.id, reason="tf_apply interrupted")
        db.commit()
    finally:
        db.close()


def process(jid):
    db = SessionLocal()
    try:
        j = db.get(Job, jid)
        attempts, phase = j.attempts, j.phase
    finally:
        db.close()
    if phase == "tf_apply" and attempts > 1:
        return _fail_interrupted_apply(jid)
    if attempts > MAX_ATTEMPTS:
        return _fail_exhausted(jid)
    stop, lost = threading.Event(), threading.Event()
    hb = threading.Thread(target=_heartbeat, args=(jid, stop, lost), daemon=True)
    hb.start()
    try:
        run_job(jid, lost)
    finally:
        stop.set()
        hb.join(timeout=5)


def operator_tick(db, discover_due: bool) -> dict:
    """One maintenance pass: seal new audit rows into the hash chain and, when due, run read-only discovery and
    finding evaluation for every active account. Errors are per account and never stop the worker."""
    from . import auditchain, findings, inventory, policy
    from .models import CloudAccount
    out = {"sealed": 0, "discovered": [], "errors": []}
    if not policy.store_available(db):
        return out
    out["sealed"] = auditchain.seal_all(db)
    if discover_due:
        for a in db.query(CloudAccount).filter_by(status="active").all():
            try:
                run = inventory.discover(db, a)
                findings.evaluate(db, a.org_id, a.id)
                out["discovered"].append({"account_id": a.id, "status": run.status})
            except Exception as e:
                db.rollback()
                out["errors"].append({"account_id": a.id, "error": type(e).__name__})
    return out


def operator_loop(stop: threading.Event):
    import time
    interval = settings.discovery_interval_minutes * 60
    last = 0.0
    while not stop.is_set():
        due = interval > 0 and time.monotonic() - last >= interval
        db = SessionLocal()
        try:
            r = operator_tick(db, due)
            if due:
                last = time.monotonic()
                print(f"[worker] discovery pass: {r['discovered']} errors={r['errors']}", flush=True)
        except Exception as e:
            print(f"[worker] operator tick error: {type(e).__name__}", flush=True)
        finally:
            db.close()
        stop.wait(30)


def main():
    settings.validate()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: _stop.set())
    for fn in (channels.inbox_loop, channels.notify_loop, operator_loop):
        threading.Thread(target=fn, args=(_stop,), daemon=True).start()
    print(f"[worker {WORKER_ID}] started (lease={LEASE_SECONDS}s poll={POLL_SECONDS}s)", flush=True)
    while not _stop.is_set():
        db = SessionLocal()
        try:
            jid = claim(db)
        except Exception as e:  # DB hiccup: back off, keep running
            print(f"[worker] claim error: {e}", flush=True)
            jid = None
        finally:
            db.close()
        if jid is None:
            _stop.wait(POLL_SECONDS)
            continue
        print(f"[worker] claimed job {jid}", flush=True)
        try:
            process(jid)
        except Exception as e:
            print(f"[worker] job {jid} crashed: {e}", flush=True)
    print("[worker] stopped", flush=True)


if __name__ == "__main__":
    main()
