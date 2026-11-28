"""The automation engine: durable scheduler, run queue and workflow execution.

Design in one paragraph: automations live in the database, a scheduler claims due ones with an atomic conditional
update, runs are claimed with a lease (so several workers are safe and a crashed worker's run is recovered), and each
run executes typed steps, persisting progress after every step. Nothing depends on a browser, a chat or a model
staying alive. AI is used only *inside* steps, through ``automation_ai``; the step types themselves are fixed and
validated by ``automation_spec``, and anything that would change infrastructure becomes an ordinary Dora plan, which
still needs human approval and then runs through the existing Terraform worker.
"""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import func, or_, select, update

from . import (automation_ai, automation_spec, aws, azure_cloud, cloudauth, gcp_cloud, leastprivilege, models,
               permissions, tfservice)
from .config import settings
from .db import SessionLocal
from .planning import is_expired
from .security import decrypt_json

RUN_LEASE_SECONDS = int(__import__("os").getenv("AUTOMATION_RUN_LEASE_SECONDS", "300"))
MAX_ATTEMPTS_CAP = 5

PROVIDER_MODULE = {"aws": aws, "azure": azure_cloud, "gcp": gcp_cloud}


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
def tick(db, now: datetime | None = None) -> dict:
    """One scheduler pass. Safe to run on several workers at once (conditional updates)."""
    t = now or models.now()
    created, reconciled, stale = 0, 0, 0
    # Recover a claim that crashed between "reserve" and "create the run".
    for a in (db.query(models.Automation)
              .filter(models.Automation.active_run_id.isnot(None), models.Automation.status == "active").limit(200)):
        if a.active_run_id in (0, -1) and (a.updated is None or models.as_utc(a.updated) < t - timedelta(minutes=10)):
            a.active_run_id, a.updated = None, t
            stale += 1
    db.commit()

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
    return {"created": created, "reconciled": reconciled, "recovered_claims": stale}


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
    t = models.now()
    claimable = or_(models.AutomationRun.locked_until.is_(None), models.AutomationRun.locked_until < t)
    ids = db.execute(select(models.AutomationRun.id)
                     .where(models.AutomationRun.status == "queued", claimable)
                     .order_by(models.AutomationRun.id).limit(5)).scalars().all()
    for rid in ids:
        r = db.execute(update(models.AutomationRun)
                       .where(models.AutomationRun.id == rid, models.AutomationRun.status == "queued", claimable)
                       .values(status="running", locked_by=worker_id[:80],
                               locked_until=t + timedelta(seconds=lease),
                               started=func.coalesce(models.AutomationRun.started, t),
                               attempts=models.AutomationRun.attempts + 1))
        db.commit()
        if r.rowcount == 1:
            return rid
    return None


def heartbeat(db, run_id: int, worker_id: str, lease: int = RUN_LEASE_SECONDS) -> bool:
    r = db.execute(update(models.AutomationRun)
                   .where(models.AutomationRun.id == run_id, models.AutomationRun.locked_by == worker_id,
                          models.AutomationRun.status == "running")
                   .values(locked_until=models.now() + timedelta(seconds=lease)))
    db.commit()
    return r.rowcount == 1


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
    return acct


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


def _plan(db, run, step, definition, acct) -> dict:
    """Turn an investigation into an ordinary Dora plan, which still needs a human approval."""
    user = db.get(models.User, db.get(models.Automation, run.automation_id).created_by)
    if not user:
        raise RuntimeError("the person who created this automation no longer exists, so a plan cannot be attributed")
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


def execute(db, run_id: int, worker_id: str = "worker"):
    """Run one automation run. Returns the final status. Progress is committed after every step."""
    run = db.get(models.AutomationRun, run_id)
    if not run or run.status != "running":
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
            if run.cancel_requested:
                return _cancel(db, run, "Cancelled before the next step.")
            if models.now() > deadline:
                raise TimeoutError("this run exceeded its time limit")
            if step.status in ("completed", "skipped"):
                continue
            step.status, step.started, step.error = "running", models.now(), None
            db.commit()
            spec = (definition.get("steps") or [])[step.idx] if step.idx < len(definition.get("steps") or []) else {}
            try:
                if step.type == "inspect":
                    out = _inspect(db, run, spec, acct)
                elif step.type == "analyze":
                    out = _analyze(db, run, spec, definition, acct)
                elif step.type == "propose_plan":
                    out = _plan(db, run, spec, definition, acct)
                elif step.type == "notify":
                    user_id = auto.created_by
                    notify(db, run.org_id, user_id, "automation.notice",
                           spec.get("message") or f"{auto.name}: {step.title or 'notification'}",
                           "", {"automation_id": auto.id, "run_id": run.id})
                    run.notifications = (run.notifications or 0) + 1
                    out = {"notified": bool(user_id)}
                elif step.type == "report":
                    text, summary = _render_report(auto, run, definition, acct, steps)
                    out = {"report_chars": len(text), "summary": summary}
                else:
                    raise RuntimeError(f"unsupported step type {step.type}")
                step.output, step.status, step.finished = out, "completed", models.now()
                db.commit()
            except Exception as e:  # one step failed: record it, then decide retry or fail the run
                message = _safe_error(e)
                fix = _notify_fix(db, run, acct, f"{e}", definition)
                step.status, step.error, step.finished = "failed", message, models.now()
                if fix:
                    step.output = {"permission_fix": fix}
                db.commit()
                raise _StepFailed(step, message)
        if run.plan_id:
            db.refresh(run)
            run.status, run.finished = "waiting_approval", None
            db.commit()
            models.audit(db, run.org_id, None, "automation.run_waiting_approval", automation_id=auto.id, run_id=run.id,
                         plan_id=run.plan_id)
            return "waiting_approval"
        _finish(db, run, "completed")
        return "completed"
    except _StepFailed as f:
        return _handle_failure(db, run, auto, definition, retry, f.message, f.step)
    except TimeoutError as e:
        return _handle_failure(db, run, auto, definition, retry, str(e), None)
    except Exception as e:
        return _handle_failure(db, run, auto, definition, retry, _safe_error(e), None)


class _StepFailed(Exception):
    def __init__(self, step, message):
        super().__init__(message)
        self.step, self.message = step, message


def _handle_failure(db, run, auto, definition, retry, message: str, step) -> str:
    attempts = max(1, int(run.attempts or 1))
    max_attempts = min(MAX_ATTEMPTS_CAP, max(1, int(retry.get("max_attempts") or 1)))
    if attempts < max_attempts:
        backoff = max(0, int(retry.get("backoff_seconds") or 60))
        run.status, run.error, run.summary = "queued", message[:2000], f"Attempt {attempts} failed; retrying."
        run.locked_by, run.locked_until = None, models.now() + timedelta(seconds=backoff)
        if step is not None:
            step.status = "pending"  # retried from this step
            step.error = None
        db.commit()
        models.audit(db, run.org_id, None, "automation.run_retry", automation_id=auto.id, run_id=run.id,
                     attempt=attempts, error=message[:200])
        return "queued"
    run.status, run.error = "failed", message[:2000]
    run.summary = f"Failed: {message[:400]}"
    _finish(db, run, "failed", error=message)
    return "failed"


def _cancel(db, run, reason: str) -> str:
    run.status, run.finished, run.summary = "cancelled", models.now(), reason
    _finish(db, run, "cancelled", summary=reason)
    return "cancelled"


# ---------------------------------------------------------------- worker loop
def loop(stop, worker_id: str = "automation-worker"):
    """Scheduler + run processor. Started as a daemon thread by app/worker.py."""
    import time
    heal_every, last_heal = 60.0, 0.0
    while not stop.is_set():
        db = SessionLocal()
        try:
            tick(db)
            rid = claim(db, worker_id)
        except Exception as e:
            print(f"[automation] scheduler error: {type(e).__name__}: {e}", flush=True)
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
            print(f"[automation] run {rid} crashed: {type(e).__name__}: {e}", flush=True)
        finally:
            db.close()
