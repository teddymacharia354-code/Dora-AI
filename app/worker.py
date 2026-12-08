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
from .db import SessionLocal, require_schema
from .health import mark_healthy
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
    if settings.infra_execution_paused:
        return None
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
            t = now()
            r = db.execute(update(Job).where(Job.id == jid, Job.locked_by == WORKER_ID, Job.status == "running",
                                            Job.locked_until > t)
                           .values(locked_until=t + timedelta(seconds=LEASE_SECONDS)))
            db.commit()
            if r.rowcount != 1:
                lost.set()
                return
            if settings.production:
                mark_healthy("worker")
    except Exception as exc:
        lost.set()
        print(f"[worker] lease renewal failed for job {jid}: {type(exc).__name__}", flush=True)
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


def main():
    settings.validate()
    if settings.production:
        try:
            require_schema()
        except Exception:
            raise RuntimeError("Worker requires reachable PostgreSQL at this release's schema revision") from None
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: _stop.set())
    background = [threading.Thread(target=fn, args=(_stop,), daemon=True)
                  for fn in (channels.inbox_loop, channels.notify_loop)]
    # Automations have their own durable queue and scheduler; they never run inside a chat request.
    from .automation_engine import loop as automation_loop
    background.append(threading.Thread(target=automation_loop, args=(_stop, f"{WORKER_ID}-automation"), daemon=True))
    for thread in background:
        thread.start()
    print(f"[worker {WORKER_ID}] started (lease={LEASE_SECONDS}s poll={POLL_SECONDS}s)", flush=True)
    last_purge = 0.0
    while not _stop.is_set():
        if any(not thread.is_alive() for thread in background):
            raise RuntimeError("A worker background loop exited")
        import time as _time
        if _time.time() - last_purge > 300:  # deletion lifecycle (spec PART 13.C): enforce the retention window
            last_purge = _time.time()
            pdb = SessionLocal()
            try:
                from .org_api import purge_due
                n = purge_due(pdb)
                if n:
                    print(f"[worker] deleted {n} account(s) whose deletion period ended", flush=True)
            except Exception as e:
                print(f"[worker] deletion purge error: {type(e).__name__}", flush=True)
                pdb.rollback()
            finally:
                pdb.close()
        db = SessionLocal()
        try:
            jid = claim(db)
            if settings.production:
                mark_healthy("worker")
        except Exception as e:  # DB hiccup: back off, keep running
            print(f"[worker] claim error: {type(e).__name__}", flush=True)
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
            print(f"[worker] job {jid} crashed: {type(e).__name__}", flush=True)
    for thread in background:
        thread.join(timeout=10)
    print("[worker] stopped", flush=True)


if __name__ == "__main__":
    main()
