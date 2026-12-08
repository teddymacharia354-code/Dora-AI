"""The automation engine: durable scheduler, run queue and workflow execution.

Design in one paragraph: automations live in the database, a scheduler claims due ones with an atomic conditional
update, runs are claimed with a lease, and each run executes typed steps, persisting progress after every step.
Nothing depends on a browser, a chat or a model staying alive. AI is used only *inside* steps, through
``automation_ai``; the step types themselves are fixed and validated by ``automation_spec``, and anything that would
change infrastructure becomes an ordinary Dora plan, which still needs human approval and then runs through the
existing Terraform worker.

Ownership is fenced. A workbook only writes while a conditional UPDATE proves it still owns the run, and a long step
renews the lease from a heartbeat thread. A renewal that fails is logged, and repeated failures count as ownership
loss: a worker that can no longer prove it holds the run discards its step instead of quietly outliving its lease.
If a worker dies, its lease expires and another worker recovers the run atomically; the dead worker cannot come back
and commit over the new owner's work. Recovery keeps completed steps and
retries the one that was in flight (its result was never committed), so inspections, notifications and plans are not
duplicated.
"""
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import and_, func, or_, select, update

from . import (automation_ai, automation_spec, aws, azure_cloud, bindings, cloudauth, contexts, gcp_cloud,
               leastprivilege, models, permissions, tfservice)
from .config import settings
from .db import SessionLocal
from .planning import is_expired
from .security import decrypt_json

RUN_LEASE_SECONDS = int(os.getenv("AUTOMATION_RUN_LEASE_SECONDS", "300"))
# History retention: old runs are pruned so the run and step tables cannot grow without bound.
RUN_RETENTION_DAYS = int(os.getenv("AUTOMATION_RUN_RETENTION_DAYS", "90"))
RUNS_KEPT_PER_AUTOMATION = int(os.getenv("AUTOMATION_RUNS_KEPT_PER_AUTOMATION", "100"))
PRUNE_INTERVAL_SECONDS = int(os.getenv("AUTOMATION_PRUNE_INTERVAL_SECONDS", "3600"))
# A plan in one of these states can still be approved or applied, so its run's history is kept as evidence.
ACTIVE_PLAN_STATUSES = ("planning", "proposed", "approved", "executing")
MAX_ATTEMPTS_CAP = 5
MAX_RECOVERIES = 5
HEARTBEAT_FAILURE_LIMIT = 2  # consecutive failed lease renewals that mean the worker must stop trusting its lease

PROVIDER_MODULE = {"aws": aws, "azure": azure_cloud, "gcp": gcp_cloud}
TERMINAL_STATUSES = ("completed", "failed", "cancelled", "skipped")


# ---------------------------------------------------------------- notifications
def notify(db, org_id: int, user_id: int | None, kind: str, title: str, body: str = "", meta: dict | None = None):
    if not user_id:
        return None
    n = models.Notification(org_id=org_id, user_id=user_id, kind=kind[:40], title=title[:160], body=body[:4000],
                           meta=meta or {})
    db.add(n)
    return n


def _wants(definition: dict, event: str) -> bool:
    on = ((definition.get("notifications") or {}).get("on") or [])
    return event in on


# ---------------------------------------------------------------- scheduler
def _repair_active_refs(db, t: datetime) -> int:
    """Clear references that can no longer be running, so an automation is never blocked forever.

    A crash can leave ``active_run_id`` pointing at a run that finished (normally impossible: the run and the
    automation are updated in one transaction) or at a run that no longer exists (manual deletion, restore).
    """
    repaired = 0
    for a in db.query(models.Automation).filter(models.Automation.active_run_id.isnot(None)).limit(200):
        rid = a.active_run_id
        if rid in (0, -1):
            # Reserved but the run row was never created; give the crash window ten minutes before releasing it.
            if a.updated is None or models.as_utc(a.updated) < t - timedelta(minutes=10):
                a.active_run_id, a.updated = None, t
                repaired += 1
            continue
        run = db.get(models.AutomationRun, rid)
        if run is None or run.status in TERMINAL_STATUSES:
            a.active_run_id, a.updated = None, t
            repaired += 1
    db.commit()
    return repaired


def tick(db, now: datetime | None = None) -> dict:
    """One scheduler pass. Safe to run on several workers at once (conditional updates)."""
    t = now or models.now()
    created, reconciled = 0, 0
    repaired = _repair_active_refs(db, t)

    for a in (db.query(models.Automation)
              .filter(models.Automation.status == "active", models.Automation.next_run_at.isnot(None),
                      models.Automation.next_run_at <= t, models.Automation.active_run_id.is_(None))
              .order_by(models.Automation.id).limit(20).all()):
        definition = a.definition or {}
        trigger = definition.get("trigger") or {}
        if trigger.get("kind") != "schedule":
            continue
        today = db.query(func.count(models.AutomationRun.id)).filter(
            models.AutomationRun.automation_id == a.id,
            models.AutomationRun.created >= t - timedelta(days=1)).scalar() or 0
        if today >= int((definition.get("limits") or {}).get("max_runs_per_day") or 24):
            a.next_run_at = automation_spec.next_run(trigger.get("schedule") or {}, t)
            db.commit()
            continue
        nxt = automation_spec.next_run(trigger.get("schedule") or {}, t)
        r = db.execute(update(models.Automation)
                       .where(models.Automation.id == a.id, models.Automation.status == "active",
                              models.Automation.active_run_id.is_(None))
                       .values(active_run_id=-1, last_run_at=t, next_run_at=nxt, updated=t))
        if r.rowcount != 1:
            db.rollback()
            continue
        run = models.AutomationRun(automation_id=a.id, org_id=a.org_id, workspace_id=a.workspace_id,
                                   account_id=a.account_id, version=a.version, trigger="schedule",
                                   status="queued", findings=[])
        db.add(run)
        db.flush()
        a.active_run_id = run.id
        db.commit()
        created += 1

    # A run waiting for approval follows the plan it produced.
    for run in (db.query(models.AutomationRun).filter(models.AutomationRun.status == "waiting_approval",
                                                      models.AutomationRun.plan_id.isnot(None)).limit(50)):
        plan = db.get(models.Plan, run.plan_id)
        if not plan:
            continue
        if plan.status == "completed":
            _finish(db, run, "completed", summary="The approved plan was applied and verified.")
        elif plan.status == "proposed" and is_expired(plan):
            # Approvals expire; a run waiting on one must not stay in limbo forever.
            plan.status = "expired"
            db.commit()
            _finish(db, run, "skipped", summary="The plan expired before it was approved; nothing was applied.")
        elif plan.status in ("rejected", "expired", "cancelled"):
            _finish(db, run, "skipped", summary=f"The plan was {plan.status}; nothing was applied.")
        elif plan.status in ("failed", "partial"):
            _finish(db, run, "failed", summary=f"The plan ended {plan.status}.", error=f"plan {plan.status}")
        else:
            continue  # still proposed/approved/executing
        reconciled += 1
    return {"created": created, "reconciled": reconciled, "repaired_refs": repaired}


def _plan_still_actionable(db, run) -> bool:
    if not run.plan_id:
        return False
    plan = db.get(models.Plan, run.plan_id)
    return bool(plan and plan.status in ACTIVE_PLAN_STATUSES)


def prune(db, now: datetime | None = None, *, keep_days: int | None = None,
          keep_per_automation: int | None = None) -> dict:
    """Delete run history that is no longer useful, so the tables cannot grow forever.

    A run is deleted only when all of these hold: it is in a terminal state, it was created before the retention
    window, it is not one of the newest ``keep_per_automation`` runs of its automation, it is not the automation's
    active run, and its plan is not still waiting to be approved or applied. Steps belong to their run, so they go
    with it. One audit entry per organization records how much history was removed, which is what keeps the deletion
    reviewable after the rows are gone.
    """
    t = now or models.now()
    days = max(1, int(RUN_RETENTION_DAYS if keep_days is None else keep_days))
    keep = max(0, int(RUNS_KEPT_PER_AUTOMATION if keep_per_automation is None else keep_per_automation))
    cutoff = t - timedelta(days=days)
    # Bounded per pass: a large first run after an upgrade must not become one enormous transaction. The next pass
    # picks up where this one stopped, so the history still converges.
    automation_ids = [aid for (aid,) in db.query(models.AutomationRun.automation_id).filter(
        models.AutomationRun.status.in_(TERMINAL_STATUSES),
        models.AutomationRun.created < cutoff).distinct().order_by(models.AutomationRun.automation_id).limit(200)]
    removed_runs = removed_steps = 0
    by_org: dict[int, int] = {}
    for aid in automation_ids:
        auto = db.get(models.Automation, aid)
        if auto is None:
            continue
        old = db.query(models.AutomationRun).filter(
            models.AutomationRun.automation_id == aid,
            models.AutomationRun.status.in_(TERMINAL_STATUSES),
            models.AutomationRun.created < cutoff)
        if keep:
            # Everything older than the Nth newest run of this automation is eligible; the newest ones always stay.
            newest_kept = db.execute(select(models.AutomationRun.id)
                                     .where(models.AutomationRun.automation_id == aid)
                                     .order_by(models.AutomationRun.id.desc())
                                     .offset(keep - 1).limit(1)).scalar()
            if newest_kept is not None:
                old = old.filter(models.AutomationRun.id <= newest_kept)
        # Oldest first and bounded, so one automation with a huge backlog cannot become one enormous transaction.
        ids = [r.id for r in old.order_by(models.AutomationRun.id).limit(1000).all()
               if r.id != auto.active_run_id and not _plan_still_actionable(db, r)]
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            removed_steps += (db.query(models.AutomationStep)
                              .filter(models.AutomationStep.run_id.in_(chunk))
                              .delete(synchronize_session=False) or 0)
            # Rows another worker pruned between the two statements are not counted twice.
            deleted = (db.query(models.AutomationRun)
                       .filter(models.AutomationRun.id.in_(chunk))
                       .delete(synchronize_session=False) or 0)
            removed_runs += deleted
            by_org[auto.org_id] = by_org.get(auto.org_id, 0) + deleted
    for org_id, n in by_org.items():
        models.audit(db, org_id, None, "automation.history_pruned", runs=n, kept_days=days,
                     kept_per_automation=keep)
    db.commit()
    return {"runs": removed_runs, "steps": removed_steps}


def _finish(db, run, status: str, *, summary: str = "", error: str | None = None):
    auto = db.get(models.Automation, run.automation_id)
    run.status, run.finished = status, models.now()
    if summary:
        run.summary = (run.summary + "\n" if run.summary else "") + summary
    if error:
        run.error = error[:2000]
    if auto:
        auto.active_run_id = None
        auto.updated = models.now()
        definition = auto.definition or {}
        if status == "completed":
            auto.last_success_at, auto.consecutive_failures = run.finished, 0
        elif status == "failed":
            auto.consecutive_failures = (auto.consecutive_failures or 0) + 1
            if auto.consecutive_failures >= 3:
                auto.status = "needs_attention"
        if status in ("completed", "failed") and _wants(definition, status):
            notify(db, run.org_id, auto.created_by, f"automation.{status}", f"{auto.name}: {status}",
                   summary or (error or ""), {"automation_id": auto.id, "run_id": run.id})
            run.notifications = (run.notifications or 0) + 1
    models.audit(db, run.org_id, None, f"automation.run_{status}", automation_id=run.automation_id,
                 run_id=run.id, plan_id=run.plan_id)
    db.commit()


# ---------------------------------------------------------------- run queue
def claim(db, worker_id: str, lease: int = RUN_LEASE_SECONDS) -> int | None:
    """Claim the next run, including one abandoned by a worker that died.

    A queued run is claimed normally. A run left in ``running`` whose lease expired is recovered: ownership moves to
    this worker in a single conditional UPDATE, so two workers can never both recover it. Its in-flight step goes back
    to ``pending`` (a step's output is only committed when it completes) and completed steps are untouched, so no
    inspection, notification or plan is repeated. A run recovered too many times is failed instead of looping.
    """
    t = models.now()
    expired = or_(models.AutomationRun.locked_until.is_(None), models.AutomationRun.locked_until < t)
    ids = db.execute(select(models.AutomationRun.id).where(or_(
        and_(models.AutomationRun.status == "queued", expired),
        and_(models.AutomationRun.status == "running", expired))).order_by(models.AutomationRun.id).limit(5)
    ).scalars().all()
    for rid in ids:
        row = db.execute(select(models.AutomationRun.status, models.AutomationRun.recovered)
                         .where(models.AutomationRun.id == rid)).first()
        if row is None:
            continue
        status, recovered = row
        if status == "running":
            if (recovered or 0) + 1 > MAX_RECOVERIES:
                _abandon(db, rid, t)
                continue
            r = db.execute(update(models.AutomationRun)
                           .where(models.AutomationRun.id == rid, models.AutomationRun.status == "running", expired)
                           .values(locked_by=worker_id[:80], locked_until=t + timedelta(seconds=lease),
                                   heartbeat_at=t, recovered=models.AutomationRun.recovered + 1))
            if r.rowcount != 1:
                db.rollback()  # another worker won the race; try the next candidate
                continue
            # The in-flight step never committed its result, so it runs again from a clean state: no start or finish
            # time is left behind for a step that has not started.
            db.execute(update(models.AutomationStep)
                       .where(models.AutomationStep.run_id == rid, models.AutomationStep.status == "running")
                       .values(status="pending", error=None, started=None, finished=None))
            db.commit()
            run = db.get(models.AutomationRun, rid)
            models.audit(db, run.org_id, None, "automation.run_recovered", automation_id=run.automation_id,
                         run_id=rid, worker=worker_id[:80])
            db.commit()
            print(f"[automation] recovered run {rid} from an expired lease", flush=True)
            return rid
        r = db.execute(update(models.AutomationRun)
                       .where(models.AutomationRun.id == rid, models.AutomationRun.status == "queued", expired)
                       .values(status="running", locked_by=worker_id[:80],
                               locked_until=t + timedelta(seconds=lease), heartbeat_at=t,
                               started=func.coalesce(models.AutomationRun.started, t),
                               attempts=models.AutomationRun.attempts + 1))
        db.commit()
        if r.rowcount == 1:
            return rid
    return None


def _abandon(db, run_id: int, t: datetime):
    """A run that keeps killing its workers is failed instead of being recovered forever."""
    run = db.get(models.AutomationRun, run_id)
    if run is None:
        return
    run.status, run.finished, run.locked_by, run.locked_until = "failed", t, None, None
    run.error = "this run was abandoned by its worker several times, so Dora stopped retrying it"
    run.summary = "Failed: the worker running this automation stopped repeatedly."
    auto = db.get(models.Automation, run.automation_id)
    if auto:
        auto.active_run_id = None
        auto.consecutive_failures = (auto.consecutive_failures or 0) + 1
        auto.updated = t
        if auto.consecutive_failures >= 3:
            auto.status = "needs_attention"
        definition = auto.definition or {}
        if _wants(definition, "failed"):
            notify(db, run.org_id, auto.created_by, "automation.failed", f"{auto.name}: failed",
                   run.error, {"automation_id": auto.id, "run_id": run.id})
            run.notifications = (run.notifications or 0) + 1
    models.audit(db, run.org_id, None, "automation.run_failed", automation_id=run.automation_id, run_id=run.id,
                 reason="repeated worker loss")
    db.commit()


def _fence(db, run_id: int, worker_id: str, lease: int = RUN_LEASE_SECONDS) -> bool:
    """Renew the lease and assert ownership inside the caller's transaction.

    The UPDATE only matches while this worker owns a running run whose lease has not expired. A worker whose lease
    was taken over therefore cannot commit anything, and neither can a worker whose lease simply ran out before any
    replacement claimed the run: an expired lease is never revived by a late heartbeat. The statement affects no rows
    and the caller must abandon its work without writing.
    """
    t = models.now()
    # "fetch" keeps the session's copy in sync using the database's own comparison: the default Python-side row
    # evaluator cannot compare an aware bound datetime with the naive datetimes SQLite returns.
    r = db.execute(update(models.AutomationRun)
                   .where(models.AutomationRun.id == run_id, models.AutomationRun.locked_by == worker_id[:80],
                          models.AutomationRun.status == "running", models.AutomationRun.locked_until > t)
                   .values(locked_until=t + timedelta(seconds=lease), heartbeat_at=t)
                   .execution_options(synchronize_session="fetch"))
    return r.rowcount == 1


def heartbeat(db, run_id: int, worker_id: str, lease: int = RUN_LEASE_SECONDS) -> bool:
    ok = _fence(db, run_id, worker_id, lease)
    db.commit()
    return ok


def _heartbeat_interval(lease: int) -> float:
    return max(1.0, min(30.0, lease / 3.0))


class _Heartbeat:
    """Renews a run's lease while a step is running, and records the moment ownership is lost.

    A transient database error does not kill the step: the next beat retries. It is not silent either. The first
    failure is logged (once per step, so a broken database does not flood the log) and a run of
    ``HEARTBEAT_FAILURE_LIMIT`` consecutive failures counts as ownership loss: the worker can no longer prove it holds
    the lease, so it must not commit the step's result. Only the exception class is logged; driver messages can echo
    connection strings and credentials.
    """

    def __init__(self, run_id: int, worker_id: str, lease: int):
        self.run_id, self.worker_id, self.lease = run_id, worker_id, lease
        self.lost = threading.Event()
        self.failures = 0  # consecutive failed renewals
        self.error: str | None = None  # exception class of the last failure
        self._logged = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _beat(self):
        interval = _heartbeat_interval(self.lease)
        while not self._stop.wait(interval):
            db = SessionLocal()
            try:
                if not heartbeat(db, self.run_id, self.worker_id, self.lease):
                    print(f"[automation] lost the lease on run {self.run_id}; discarding this step", flush=True)
                    self.lost.set()
                    return
                self.failures, self.error = 0, None
            except Exception as e:  # a transient database error must not kill the step; the next beat retries
                self.failures += 1
                self.error = type(e).__name__
                if not self._logged:
                    self._logged = True
                    print(f"[automation] heartbeat failed for run {self.run_id} ({self.error}); the step keeps "
                          f"running and the next beat retries", flush=True)
                if self.failures >= HEARTBEAT_FAILURE_LIMIT:
                    print(f"[automation] treating run {self.run_id} as lost after {self.failures} consecutive "
                          f"heartbeat failures", flush=True)
                    self.lost.set()
                    return
            finally:
                db.close()

    def __enter__(self):
        self._thread = threading.Thread(target=self._beat, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        return False


# ---------------------------------------------------------------- execution
def _definition(db, run) -> dict:
    v = (db.query(models.AutomationVersion)
         .filter_by(automation_id=run.automation_id, version=run.version).first())
    if v and isinstance(v.definition, dict):
        return v.definition
    auto = db.get(models.Automation, run.automation_id)
    return dict((auto.definition if auto else {}) or {})


def _ensure_steps(db, run, definition) -> list[models.AutomationStep]:
    existing = {s.idx: s for s in db.query(models.AutomationStep).filter_by(run_id=run.id).order_by(
        models.AutomationStep.idx).all()}
    out = []
    for i, spec in enumerate(definition.get("steps") or []):
        row = existing.get(i)
        if row is None:
            row = models.AutomationStep(run_id=run.id, idx=i, type=spec["type"], title=spec.get("title") or "",
                                        status="pending")
            db.add(row)
        out.append(row)
    db.commit()
    return out


def _facts(db, run) -> dict:
    """Everything the run has learned so far, trimmed to sizes that are safe to send to a model."""
    facts = {"inspects": {}, "analyses": []}
    for s in db.query(models.AutomationStep).filter_by(run_id=run.id, status="completed").order_by(
            models.AutomationStep.idx).all():
        o = s.output or {}
        if s.type == "inspect":
            key = o.get("target") or f"step-{s.idx}"
            facts["inspects"][key] = o.get("result")
        elif s.type == "analyze":
            facts["analyses"].append({"summary": o.get("summary"), "findings": o.get("findings"),
                                      "recommendations": o.get("recommendations")})
    text = json.dumps(facts, default=str)
    if len(text) > 30000:  # deterministic trim instead of an unbounded prompt
        facts["inspects"] = {k: _trim(v) for k, v in facts["inspects"].items()}
    return facts


def _trim(value):
    if isinstance(value, list):
        return value[:40]
    if isinstance(value, dict):
        return {k: _trim(v) for k, v in list(value.items())[:20]}
    return value


def _account(db, run) -> models.CloudAccount:
    acct = db.get(models.CloudAccount, run.account_id) if run.account_id else None
    if not acct or acct.org_id != run.org_id:
        raise RuntimeError("this automation's cloud account is no longer available")
    if acct.status != "active" or not acct.creds_enc:
        raise RuntimeError("this automation's cloud connection is not active; reconnect it and run again")
    user = _run_user(db, run)
    if acct.workspace_id not in (None, run.workspace_id) or not bindings.can_use(user, acct, run.workspace_id):
        raise RuntimeError("The automation owner can no longer use this cloud account in its workspace.")
    return acct


def _run_user(db, run):
    automation = db.get(models.Automation, run.automation_id)
    owner = db.get(models.User, automation.created_by) if automation and automation.created_by else None
    role = contexts.role_of(db, owner, run.org_id) if owner and owner.auth_provider != "deleted" else None
    if role is None:
        raise RuntimeError("The automation owner is unavailable in this organization.")
    contexts.require(db, owner, "use_cloud", org=run.org_id, workspace_id=run.workspace_id)
    return SimpleNamespace(id=owner.id, org_id=run.org_id, role=role)


def _safe_error(e: Exception) -> str:
    """Provider errors can contain request ids and paths, never credentials from Dora. Keep it short and plain."""
    return f"{type(e).__name__}: {str(e)[:400]}"


def _notify_fix(db, run, acct, message: str, definition: dict):
    if not permissions.looks_denied(message, acct.provider):
        return None
    fix = permissions.fix_card(acct.provider, permissions.parse_denied(message, acct.provider), account=acct.name)
    if _wants(definition, "issue"):
        notify(db, run.org_id, db.get(models.Automation, run.automation_id).created_by, "automation.permission",
               "An automation needs more cloud permissions", fix["title"], {"run_id": run.id})
    return fix


def _inspect(db, run, step, acct) -> dict:
    if step["target"] == "dii_observations":
        from .graph.context import observed_context

        definition = _definition(db, run)
        if "dii_observations" not in (definition.get("scope") or {}).get("targets", []):
            raise RuntimeError("Cached infrastructure observations are outside the declared scope")
        owner = _run_user(db, run)
        context = observed_context(db, owner, acct.id, run.workspace_id, limit=10)
        # Run outputs are shared in their automation scope. Keep resource identifiers out of them.
        return {"target": step["target"], "result": {"source": context["source"],
                "resource_sample_count": len(context["resources"]),
                "relationship_sample_count": len(context["connections"])}}
    creds = cloudauth.resolve(acct.provider, decrypt_json(acct.creds_enc))
    mod = PROVIDER_MODULE.get(acct.provider)
    if mod is None:
        raise RuntimeError(f"unsupported provider {acct.provider}")
    return {"target": step["target"], "result": mod.inspect(creds, step["target"])}


def _analyze(db, run, step, definition, acct) -> dict:
    facts = _facts(db, run)
    if not facts["inspects"]:
        return {"available": False, "reason": "There was nothing to analyse: no inspection step succeeded.",
                "summary": "", "findings": [], "recommendations": []}
    return automation_ai.investigate(facts, step.get("focus") or "", provider=acct.provider)


def _existing_plan(db, run):
    """The plan this run already produced, if a previous attempt created one before losing its lease."""
    if run.plan_id:
        plan = db.get(models.Plan, run.plan_id)
        if plan and plan.org_id == run.org_id:
            return plan
    rows = (db.query(models.Plan)
            .filter(models.Plan.org_id == run.org_id, models.Plan.tf["origin"]["run_id"].as_integer() == run.id)
            .order_by(models.Plan.id.desc()))
    return rows.first()


def _assert_scope(db, run, definition):
    """A plan may only be prepared from resources inside the automation's declared scope.

    ``scope.targets`` is what the member allowed the automation to read. It is checked here rather than only at save
    time because a run executes a stored definition version and definitions can be changed, duplicated or seeded from
    a template: whatever the history of the definition, the version this run is executing decides what it may plan
    on. The check covers the inspections a plan is based on; it does not parse the drafted OpenTofu for resource
    types, which is why a plan still needs a human approval before anything is applied.
    """
    allowed = {str(t).lower() for t in (definition.get("scope") or {}).get("targets") or []}
    inspected = {str((s.output or {}).get("target") or "").lower()
                 for s in db.query(models.AutomationStep)
                 .filter_by(run_id=run.id, type="inspect", status="completed").all()}
    inspected.discard("")
    if not allowed:
        # A plan drafted from facts the automation never declared a scope for cannot be checked against one.
        if inspected:
            raise RuntimeError("this automation has no declared scope, so a plan cannot be prepared from what it "
                               "read; add the resources it may read to its scope")
        return
    outside = sorted(inspected - allowed)
    if outside:
        raise RuntimeError(f"this run inspected {', '.join(outside)}, which is outside the automation's declared "
                           f"scope ({', '.join(sorted(allowed))}); update its scope before preparing a plan")


def _plan(db, run, step, definition, acct) -> dict:
    """Turn an investigation into an ordinary Dora plan, which still needs a human approval."""
    existing = _existing_plan(db, run)
    if existing:
        # A retry or a recovered run must not produce a second plan for the same run.
        run.plan_id = existing.id
        db.commit()
        return {"plan_id": existing.id, "title": existing.title, "status": existing.status, "deduplicated": True,
                "note": "This plan was already prepared by an earlier attempt of this run."}
    # A retry re-adopts the plan it already made; a new plan is only drafted from inspections inside the
    # automation's declared scope.
    _assert_scope(db, run, definition)
    user = _run_user(db, run)
    region = definition.get("region") or run_region(db, run) or acct.region
    drafted = automation_ai.plan_files(step["intent"], provider=acct.provider, region=region,
                                      facts=_facts(db, run))
    derived = leastprivilege.derive_files(drafted["files"], drafted.get("required_permissions"))
    allow = (db.query(models.Policy).filter_by(org_id=run.org_id, workspace_id=run.workspace_id,
                                               key="allowed_actions").first())
    allowlist = (allow.value or {}).get("value") if allow else []
    leastprivilege.assert_allowed(derived["actions"], allowlist or [])
    conv = SimpleNamespace(id=None, workspace_id=run.workspace_id)
    plan = tfservice.propose_bound(db, user, conv, {"account": acct, "region": region}, step["workspace"],
                                   drafted["files"], None, "apply", drafted["title"], drafted["summary"],
                                   drafted["risks"], None, "", drafted.get("required_permissions"),
                                   origin={"automation_id": run.automation_id, "run_id": run.id})
    run.plan_id = plan.id
    db.commit()
    if _wants(definition, "approval_required"):
        notify(db, run.org_id, user.id, "automation.approval_required",
               f"{definition.get('name') or 'Automation'}: a plan needs your approval",
               "Dora prepared a change plan from this run. Nothing is applied until you approve it.",
               {"automation_id": run.automation_id, "run_id": run.id, "plan_id": plan.id})
        run.notifications = (run.notifications or 0) + 1
    return {"plan_id": plan.id, "title": plan.title, "status": "planning",
            "note": "The plan is being prepared in the background; a human must approve it before anything is applied."}


def _notice_exists(db, run, step) -> bool:
    """A notify step that ran before an attempt failed must not post the same notice again."""
    auto = db.get(models.Automation, run.automation_id)
    user_id = auto.created_by if auto else None
    rows = (db.query(models.Notification)
            .filter(models.Notification.org_id == run.org_id, models.Notification.kind == "automation.notice",
                    models.Notification.user_id == (user_id or 0))
            .order_by(models.Notification.id.desc()).limit(50))
    return any((n.meta or {}).get("run_id") == run.id and (n.meta or {}).get("step_idx") == step.idx for n in rows)


def run_region(db, run) -> str | None:
    acct = db.get(models.CloudAccount, run.account_id) if run.account_id else None
    return acct.region if acct else None


def _render_report(auto, run, definition, acct, steps) -> tuple[str, str]:
    lines = [f"# {auto.name}", "",
             f"Run {run.id} · {run.trigger} · {run.started.isoformat() if run.started else 'not started'} · "
             f"{acct.provider.upper()} {acct.name}", ""]
    findings_count = 0
    summary = ""
    for s in steps:
        o = s.output or {}
        if s.type == "inspect":
            result = o.get("result") or {}
            lines.append(f"## {s.title or 'Inspection: ' + str(o.get('target'))}")
            lines += _render_inspect(result)
            lines.append("")
        elif s.type == "analyze":
            if o.get("summary"):
                summary = o["summary"]
                lines += [f"## Findings", "", o["summary"], ""]
            findings = o.get("findings") or []
            findings_count = len(findings)
            for f in findings[:30]:
                lines.append(f"- **{f.get('severity', 'info').upper()}** {f.get('title')} — {f.get('detail')} "
                             f"(evidence: {f.get('evidence')})")
            if o.get("available") is False:
                lines += [f"> Dora could not reason about this run: {o.get('reason')}"]
            recs = o.get("recommendations") or []
            if recs:
                lines += ["", "### Recommendations", *[f"- {r}" for r in recs[:15]]]
            lines.append("")
        elif s.type == "propose_plan" and o.get("plan_id"):
            lines += [f"## Change plan", "", f"Dora prepared plan #{o['plan_id']} for your approval. "
                                               "Nothing has been applied.", ""]
    lines += ["", "---", "Read-only run: no infrastructure was changed by this automation." if
              all(s["type"] != "propose_plan" for s in definition.get("steps") or []) else
              "This automation can only propose changes; applying one always needs your approval."]
    text = "\n".join(lines)[:60000]
    run.report = text
    run.findings = ([{"count": findings_count}] if findings_count else [])
    if not summary:
        summary = f"{findings_count} finding(s)" if findings_count else "Completed without findings."
    run.summary = summary[:2000]
    return text, summary


def _render_inspect(result) -> list[str]:
    if not isinstance(result, dict):
        return [f"- {str(result)[:300]}"]
    out = []
    for key, val in list(result.items())[:6]:
        if isinstance(val, list):
            out.append(f"- {key}: {len(val)} item(s)")
            for item in val[:12]:
                if isinstance(item, dict):
                    bits = ", ".join(f"{k}={v}" for k, v in list(item.items())[:6] if v not in (None, "", []))
                    out.append(f"  - {bits[:400]}")
                else:
                    out.append(f"  - {str(item)[:300]}")
        elif isinstance(val, dict):
            bits = ", ".join(f"{k}={v}" for k, v in list(val.items())[:8])
            out.append(f"- {key}: {bits[:400]}")
        else:
            out.append(f"- {key}: {str(val)[:300]}")
    return out


class _StepFailed(Exception):
    def __init__(self, step, message):
        super().__init__(message)
        self.step, self.message = step, message


def execute(db, run_id: int, worker_id: str = "worker", lease: int = RUN_LEASE_SECONDS):
    """Run one automation run. Returns the final status, or ``"lost"`` if another worker took the run over.

    Progress is committed after every step and every write is preceded by an ownership check, so a worker that lost
    its lease can never overwrite what the replacement worker did.
    """
    run = db.get(models.AutomationRun, run_id)
    if not run or run.status != "running" or run.locked_by != worker_id[:80]:
        return None
    auto = db.get(models.Automation, run.automation_id)
    if not auto:
        run.status, run.finished, run.error = "failed", models.now(), "automation was deleted"
        db.commit()
        return "failed"
    definition = _definition(db, run)
    limits = definition.get("limits") or {}
    retry = definition.get("retry") or {}
    deadline = models.as_utc(run.started or models.now()) + timedelta(seconds=int(limits.get("timeout_seconds") or 900))
    steps = _ensure_steps(db, run, definition)
    try:
        acct = _account(db, run)
        for step in steps:
            db.refresh(run)
            if run.locked_by != worker_id[:80] or run.status != "running":
                db.rollback()
                return "lost"
            if run.cancel_requested:
                if not _fence(db, run.id, worker_id, lease):
                    db.rollback()
                    return "lost"
                return _cancel(db, run, "Cancelled before the next step.")
            if models.now() > deadline:
                raise TimeoutError("this run exceeded its time limit")
            if step.status in ("completed", "skipped"):
                continue
            if not _fence(db, run.id, worker_id, lease):
                db.rollback()
                return "lost"
            step.status, step.started, step.error = "running", models.now(), None
            db.commit()
            spec = (definition.get("steps") or [])[step.idx] if step.idx < len(definition.get("steps") or []) else {}
            try:
                with _Heartbeat(run.id, worker_id, lease) as beat:
                    if step.type == "inspect":
                        out = _inspect(db, run, spec, acct)
                    elif step.type == "analyze":
                        out = _analyze(db, run, spec, definition, acct)
                    elif step.type == "propose_plan":
                        out = _plan(db, run, spec, definition, acct)
                    elif step.type == "notify":
                        user_id = auto.created_by
                        if _notice_exists(db, run, step):
                            out = {"notified": bool(user_id), "deduplicated": True}
                        else:
                            notify(db, run.org_id, user_id, "automation.notice",
                                   spec.get("message") or f"{auto.name}: {step.title or 'notification'}",
                                   "", {"automation_id": auto.id, "run_id": run.id, "step_idx": step.idx})
                            run.notifications = (run.notifications or 0) + 1
                            out = {"notified": bool(user_id)}
                    elif step.type == "report":
                        text, summary = _render_report(auto, run, definition, acct, steps)
                        out = {"report_chars": len(text), "summary": summary}
                    else:
                        raise RuntimeError(f"unsupported step type {step.type}")
                owned = (not beat.lost.is_set()) and _fence(db, run.id, worker_id, lease)
                if not owned:
                    db.rollback()
                    return "lost"
                step.output, step.status, step.finished = out, "completed", models.now()
                db.commit()
            except Exception as e:  # one step failed: record it, then decide retry or fail the run
                if not _fence(db, run.id, worker_id, lease):
                    db.rollback()
                    return "lost"
                message = _safe_error(e)
                fix = _notify_fix(db, run, acct, f"{e}", definition)
                step.status, step.error, step.finished = "failed", message, models.now()
                if fix:
                    step.output = {"permission_fix": fix}
                db.commit()
                raise _StepFailed(step, message)
        if run.plan_id:
            if not _fence(db, run.id, worker_id, lease):
                db.rollback()
                return "lost"
            db.refresh(run)
            run.status, run.finished = "waiting_approval", None
            db.commit()
            models.audit(db, run.org_id, None, "automation.run_waiting_approval", automation_id=auto.id, run_id=run.id,
                         plan_id=run.plan_id)
            return "waiting_approval"
        if not _fence(db, run.id, worker_id, lease):
            db.rollback()
            return "lost"
        _finish(db, run, "completed")
        return "completed"
    except _StepFailed as f:
        return _handle_failure(db, run, auto, definition, retry, f.message, f.step, worker_id, lease)
    except TimeoutError as e:
        return _handle_failure(db, run, auto, definition, retry, str(e), None, worker_id, lease)
    except Exception as e:
        return _handle_failure(db, run, auto, definition, retry, _safe_error(e), None, worker_id, lease)


def _handle_failure(db, run, auto, definition, retry, message: str, step, worker_id: str,
                    lease: int = RUN_LEASE_SECONDS) -> str:
    if not _fence(db, run.id, worker_id, lease):
        db.rollback()
        return "lost"
    attempts = max(1, int(run.attempts or 1))
    max_attempts = min(MAX_ATTEMPTS_CAP, max(1, int(retry.get("max_attempts") or 1)))
    if attempts < max_attempts:
        backoff = max(0, int(retry.get("backoff_seconds") or 60))
        run.status, run.error, run.summary = "queued", message[:2000], f"Attempt {attempts} failed; retrying."
        run.locked_by, run.locked_until = None, models.now() + timedelta(seconds=backoff)
        if step is not None:
            step.status, step.error = "pending", None  # retried from this step
            step.started, step.finished = None, None
        db.commit()
        models.audit(db, run.org_id, None, "automation.run_retry", automation_id=auto.id, run_id=run.id,
                     attempt=attempts, error=message[:200])
        return "queued"
    run.status, run.error = "failed", message[:2000]
    run.summary = f"Failed: {message[:400]}"
    skip_remaining(db, run.id)
    _finish(db, run, "failed", error=message)
    return "failed"


def skip_remaining(db, run_id: int):
    """Mark steps that will never run as ``skipped``.

    A cancelled or failed run has no pending work left. Leaving those rows ``pending`` would tell the console the run
    may still continue, which is not true.
    """
    db.execute(update(models.AutomationStep)
               .where(models.AutomationStep.run_id == run_id, models.AutomationStep.status == "pending")
               .values(status="skipped"))


def withdraw_plan(db, run) -> bool:
    """Withdraw the plan of a run that will never be applied.

    A run cancelled while it waits for approval must not leave an approvable plan behind: otherwise someone could still
    approve and apply the change after the run that produced it was cancelled. Only a plan that is still waiting for
    approval (``planning`` or ``proposed``) is withdrawn; an approved plan is left to the executor because that
    approval was a separate human decision.
    """
    if not run.plan_id:
        return False
    plan = db.get(models.Plan, run.plan_id)
    if not plan or plan.status not in ("planning", "proposed"):
        return False
    previous = plan.status
    plan.status = "expired"
    db.flush()
    models.audit(db, run.org_id, None, "automation.plan_withdrawn", automation_id=run.automation_id,
                 run_id=run.id, plan_id=plan.id, previous=previous)
    return True


def _cancel(db, run, reason: str) -> str:
    withdraw_plan(db, run)
    run.status, run.finished, run.summary = "cancelled", models.now(), reason
    skip_remaining(db, run.id)
    _finish(db, run, "cancelled", summary=reason)
    return "cancelled"


# ---------------------------------------------------------------- worker loop
_next_prune = 0.0


def _maybe_prune(db):
    """Run the retention pass at most once per period. It must never stop scheduling."""
    global _next_prune
    import time
    now = time.time()
    if now < _next_prune:
        return
    _next_prune = now + max(60, PRUNE_INTERVAL_SECONDS)
    try:
        out = prune(db)
        if out["runs"]:
            print(f"[automation] pruned {out['runs']} old run(s) and {out['steps']} step(s)", flush=True)
    except Exception as e:  # retention is housekeeping; a failure must not stop the scheduler
        db.rollback()
        print(f"[automation] history prune failed: {type(e).__name__}", flush=True)


def loop(stop, worker_id: str = "automation-worker"):
    """Scheduler + run processor. Started as a daemon thread by app/worker.py."""
    import time
    while not stop.is_set():
        db = SessionLocal()
        try:
            _maybe_prune(db)
            tick(db)
            rid = claim(db, worker_id)
        except Exception as e:
            print(f"[automation] scheduler error: {type(e).__name__}", flush=True)
            rid = None
        finally:
            db.close()
        if rid is None:
            stop.wait(2)
            continue
        db = SessionLocal()
        try:
            print(f"[automation] running run {rid}", flush=True)
            execute(db, rid, worker_id)
        except Exception as e:
            print(f"[automation] run {rid} crashed: {type(e).__name__}", flush=True)
        finally:
            db.close()
