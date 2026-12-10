"""Automation API.

Every endpoint authenticates, resolves the member's effective permissions for the automation's own workspace, and
checks that the cloud account belongs to the member. The frontend is never trusted: activation, manual runs, edits and
deletion are all re-validated here, and an automation is never marked active unless the scheduler has a next run for it.
"""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

from . import (automation_ai, automation_engine, automation_spec, automation_templates, bindings, contexts, models)
from .automation_spec import LEVEL_LABEL, TARGET_LABEL
from .db import get_db
from .security import current_user

router = APIRouter(prefix="/api")

MAX_PER_WORKSPACE_DEFAULT = 30


# ---------------------------------------------------------------- helpers
def _require_visible(db, u, org: int, workspace_id: int | None):
    """Refuse a record whose workspace this member cannot see.

    ``contexts.require(..., "view")`` only knows the member's role; it does not know which workspaces the member may
    enter, and a developer who is not a member of a workspace with explicit members still carries ``view`` there.
    Every automation path therefore checks workspace visibility explicitly.
    """
    if workspace_id:
        contexts.workspace(db, u, int(workspace_id), org=org)


def _auto(db, u, aid: int) -> models.Automation:
    a = db.get(models.Automation, int(aid))
    if not a or a.org_id != u.org_id:
        raise HTTPException(404, {"code": "automation_not_found", "message": "That automation is not available."})
    _require_visible(db, u, a.org_id, a.workspace_id)
    return a


def _run(db, u, rid: int) -> models.AutomationRun:
    r = db.get(models.AutomationRun, int(rid))
    if not r or r.org_id != u.org_id:
        raise HTTPException(404, {"code": "run_not_found", "message": "That run is not available."})
    _require_visible(db, u, r.org_id, r.workspace_id)
    return r


def _enabled(db, org: int, workspace_id: int | None):
    if not contexts.policies(db, org, workspace_id).get("automation_enabled", True):
        raise HTTPException(409, {"code": "automation_disabled",
                                  "message": "Automation is switched off for this context by an organization policy."})


def _account(db, u, account_id: int | None):
    if not account_id:
        raise HTTPException(422, {"code": "account_required",
                                  "message": "Choose the cloud account this automation works on."})
    acct = bindings.get_account(db, u, int(account_id))
    if not acct:
        raise HTTPException(404, {"code": "account_not_usable",
                                  "message": "That cloud account is not connected or is not available to you."})
    return acct


def _clean(db, u, raw: dict, *, account_id: int | None, workspace_id: int | None,
           level: int | None = None) -> tuple[dict, list[str], models.CloudAccount | None]:
    acct = _account(db, u, account_id) if account_id else None
    if acct is None:
        raise HTTPException(422, {"code": "account_required",
                                  "message": "Choose the cloud account this automation works on."})
    provider = acct.provider if acct else (raw or {}).get("provider") or "aws"
    clean, errors = automation_spec.validate_definition(raw or {}, provider=provider, level=level,
                                                       account_id=acct.id if acct else None,
                                                       workspace_id=workspace_id)
    if acct and not contexts.provider_allowed(db, u.org_id, acct.provider, workspace_id):
        errors.append(f"this organization does not allow {acct.provider.upper()} for this workspace")
    if clean.get("permission_level") == 3 and (clean.get("approval") or {}).get("mode") != "plan_requires_approval":
        errors.append("level 3 automations must require approval for their plans")
    return clean, errors, acct


def _next_run(definition: dict):
    trig = definition.get("trigger") or {}
    if trig.get("kind") != "schedule":
        return None
    return automation_spec.next_run(trig.get("schedule") or {}, models.now())


def _row(a: models.Automation, db: Session) -> dict:
    d = a.definition or {}
    last = (db.query(models.AutomationRun).filter_by(automation_id=a.id)
            .order_by(models.AutomationRun.id.desc()).first())
    return {"id": a.id, "name": a.name, "description": a.description, "status": a.status,
            "permission_level": a.permission_level, "level_label": LEVEL_LABEL.get(a.permission_level, "Read-only"),
            "provider": d.get("provider"), "account_id": a.account_id, "workspace_id": a.workspace_id,
            "region": d.get("region"), "version": a.version,
            "schedule_text": (automation_spec.describe_schedule(d["trigger"]["schedule"])
                              if (d.get("trigger") or {}).get("schedule") else "Manual only"),
            "targets": [TARGET_LABEL.get(t, t) for t in (d.get("scope") or {}).get("targets") or []],
            "next_run_at": a.next_run_at.isoformat() if a.next_run_at else None,
            "last_run_at": a.last_run_at.isoformat() if a.last_run_at else None,
            "last_success_at": a.last_success_at.isoformat() if a.last_success_at else None,
            "consecutive_failures": a.consecutive_failures,
            "last_run": None if not last else {"id": last.id, "status": last.status,
                                               "finished": last.finished.isoformat() if last.finished else None,
                                               "summary": (last.summary or "")[:400]},
            "created": a.created.isoformat() if a.created else None}


def _run_row(r: models.AutomationRun, with_steps: bool = False, db: Session | None = None) -> dict:
    out = {"id": r.id, "automation_id": r.automation_id, "version": r.version, "trigger": r.trigger,
           "status": r.status, "started": r.started.isoformat() if r.started else None,
           "finished": r.finished.isoformat() if r.finished else None,
           "duration_seconds": (int((models.as_utc(r.finished) - models.as_utc(r.started)).total_seconds())
                                if r.started and r.finished else None),
           "summary": r.summary, "error": r.error,
           # A cancelled run may keep the error of the attempt that failed before it. It is not the reason the run
           # was cancelled, so the console must be able to show it separately.
           "attempt_error": r.error if r.status == "cancelled" else None, "findings": r.findings, "plan_id": r.plan_id,
           "notifications": r.notifications, "attempts": r.attempts,
           "created": r.created.isoformat() if r.created else None}
    if with_steps and db is not None:
        out["report"] = r.report
        out["steps"] = [{"idx": s.idx, "type": s.type, "title": s.title, "status": s.status,
                         "error": s.error, "output": s.output,
                         "started": s.started.isoformat() if s.started else None,
                         "finished": s.finished.isoformat() if s.finished else None}
                        for s in db.query(models.AutomationStep).filter_by(run_id=r.id)
                        .order_by(models.AutomationStep.idx).all()]
    return out


# ---------------------------------------------------------------- templates
@router.get("/automation-templates")
def templates(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    contexts.require(db, u, "view", org=u.org_id)
    automation_templates.ensure_seeded(db)
    rows = db.query(models.AutomationTemplate).order_by(models.AutomationTemplate.sort).all()
    groups: dict[str, list] = {}
    for t in rows:
        groups.setdefault(t.category, []).append({
            "key": t.key, "version": t.version, "category": t.category, "title": t.title,
            "description": t.description, "provider": t.provider,
            "definition": automation_spec.public(t.definition or {}),
            "read_only": bool(t.read_only), "can_plan": bool(t.can_plan),
            "requires_approval": bool(t.requires_approval),
            "level_label": LEVEL_LABEL.get((t.definition or {}).get("permission_level", 1), "Read-only"),
            "schedule_text": automation_spec.describe_schedule(
                ((t.definition or {}).get("trigger") or {}).get("schedule") or {}),
            "targets": [TARGET_LABEL.get(x, x) for x in
                        ((t.definition or {}).get("scope") or {}).get("targets") or []],
            "capabilities": _capabilities(t.definition or {}),
        })
    order = [c for c in automation_templates.CATEGORIES if c in groups]
    return {"categories": [{"name": c, "templates": groups[c]} for c in order]}


def _capabilities(definition: dict) -> list[str]:
    out = []
    if (definition.get("permission_level") or 1) == 1:
        out.append("Read-only")
    if any(s.get("type") == "propose_plan" for s in definition.get("steps") or []):
        out.append("Prepares plans (needs your approval)")
    if any(s.get("type") == "analyze" for s in definition.get("steps") or []):
        out.append("AI investigation when a provider is configured")
    return out


# ---------------------------------------------------------------- AI design
class DesignIn(BaseModel):
    request: str = Field(min_length=10, max_length=4000)
    account_id: int | None = None
    workspace_id: int | None = None
    timezone: str | None = None


@router.post("/automations/design")
def design(b: DesignIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _require_visible(db, u, u.org_id, b.workspace_id)
    _enabled(db, u.org_id, b.workspace_id)
    contexts.require(db, u, "use_cloud", org=u.org_id, workspace_id=b.workspace_id)
    acct = _account(db, u, b.account_id)
    try:
        out = automation_ai.design(b.request, provider=acct.provider, account_label=acct.name,
                                   region=acct.region, default_timezone=b.timezone or "UTC")
    except automation_ai.AIUnavailable as e:
        raise HTTPException(503, {"code": "ai_unavailable", "message": str(e)})
    except automation_ai.DesignError as e:
        raise HTTPException(422, {"code": "design_invalid", "message": str(e), "errors": e.errors,
                                  "definition": e.definition})
    definition = out["definition"]
    definition["account_id"] = acct.id
    definition["workspace_id"] = b.workspace_id
    definition["region"] = definition.get("region") or acct.region
    models.audit(db, u.org_id, u.id, "automation.designed", provider=acct.provider, account_id=acct.id,
                 steps=len(definition.get("steps") or []))
    db.commit()
    return {"definition": automation_spec.public(definition), "notice": out.get("notice") or "",
            "provider_used": out.get("provider_used")}


# ---------------------------------------------------------------- CRUD
class AutomationIn(BaseModel):
    definition: dict
    activate: bool = False
    template_key: str | None = None


def _limit_check(db, org: int, workspace_id):
    cap = int(contexts.policies(db, org, workspace_id).get("automation_max_per_workspace")
              or MAX_PER_WORKSPACE_DEFAULT)
    n = db.query(models.Automation).filter(models.Automation.org_id == org,
                                           models.Automation.workspace_id == workspace_id,
                                           models.Automation.status != "archived").count()
    if n >= cap:
        raise HTTPException(409, {"code": "automation_limit",
                                  "message": f"This workspace already has {cap} automations, its limit. Pause or "
                                             "delete one, or ask an owner to raise the limit."})


def _visible_workspaces(db, u) -> set[int]:
    """Workspace IDs in the caller's organization that the caller may see.

    A developer may belong to only some of an organization's workspaces. The detail endpoints already refuse records
    from workspaces they cannot enter; the list endpoint has to apply the same rule, otherwise names, schedules, run
    errors, findings and activity counts leak out of inaccessible workspaces.
    """
    rows = db.query(models.Workspace).filter(models.Workspace.org_id == u.org_id).all()
    return {w.id for w in rows if contexts.can_see_workspace(db, u, w)}


@router.get("/automations")
def list_automations(workspace_id: int | None = None, u: models.User = Depends(current_user),
                     db: Session = Depends(get_db)):
    contexts.require(db, u, "view", org=u.org_id)
    query = (db.query(models.Automation)
             .filter(models.Automation.org_id == u.org_id, models.Automation.status != "archived"))
    if workspace_id is not None:
        # An explicitly requested workspace must be one this member may see; refuse rather than silently filtering.
        contexts.workspace(db, u, int(workspace_id), org=u.org_id)
        rows = query.filter(models.Automation.workspace_id == workspace_id).order_by(
            models.Automation.id.desc()).all()
    else:
        visible = _visible_workspaces(db, u)
        rows = [a for a in query.order_by(models.Automation.id.desc()).all()
                if a.workspace_id is None or a.workspace_id in visible]
    items = [_row(a, db) for a in rows]
    # Recent runs and failure statistics come only from the automations this member may see, so an inaccessible
    # workspace cannot leak its run summaries, errors or findings through the dashboard. With no visible automations
    # the empty ``IN`` matches nothing, which is the answer we want.
    runs = db.query(models.AutomationRun).filter(models.AutomationRun.org_id == u.org_id,
                                                 models.AutomationRun.automation_id.in_([i["id"] for i in items]))
    active = sum(1 for i in items if i["status"] == "active")
    paused = sum(1 for i in items if i["status"] == "paused")
    attention = sum(1 for i in items if i["status"] in ("needs_attention", "failed"))
    recent = runs.order_by(models.AutomationRun.id.desc()).limit(8).all()
    upcoming = sorted([i for i in items if i["next_run_at"] and i["status"] == "active"],
                      key=lambda i: i["next_run_at"])[:5]
    return {"items": items,
            "stats": {"total": len(items), "active": active, "paused": paused, "attention": attention,
                      "draft": sum(1 for i in items if i["status"] == "draft"),
                      "failed_runs_7d": runs.filter(
                          models.AutomationRun.status == "failed",
                          models.AutomationRun.created >= models.now() - timedelta(days=7)).count()},
            "recent_runs": [dict(_run_row(r), automation_name=next((i["name"] for i in items
                                                                    if i["id"] == r.automation_id), ""))
                            for r in recent],
            "upcoming": [{"id": i["id"], "name": i["name"], "next_run_at": i["next_run_at"]} for i in upcoming]}


@router.post("/automations")
def create(b: AutomationIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    workspace_id = b.definition.get("workspace_id")
    _require_visible(db, u, u.org_id, workspace_id)
    _enabled(db, u.org_id, workspace_id)
    contexts.require(db, u, "use_cloud", org=u.org_id, workspace_id=workspace_id)
    _limit_check(db, u.org_id, workspace_id)
    clean, errors, acct = _clean(db, u, b.definition, account_id=b.definition.get("account_id"),
                                 workspace_id=workspace_id)
    if errors:
        raise HTTPException(422, {"code": "invalid_automation", "message": "This automation is not valid yet.",
                                  "errors": errors})
    if clean.get("permission_level", 1) >= 3:
        contexts.require(db, u, "approve", org=u.org_id, workspace_id=workspace_id,
                         message="Level 3 automations can prepare changes, so only someone who may approve can "
                                 "create one.")
    a = models.Automation(org_id=u.org_id, workspace_id=workspace_id, account_id=acct.id if acct else None,
                          created_by=u.id, name=clean["name"], description=clean["description"],
                          permission_level=clean["permission_level"], definition=clean, version=1,
                          status="draft")
    db.add(a)
    db.flush()
    db.add(models.AutomationVersion(automation_id=a.id, version=1, definition=clean, created_by=u.id))
    models.audit(db, u.org_id, u.id, "automation.created", automation_id=a.id, template=b.template_key,
                 level=clean["permission_level"])
    db.commit()
    if b.activate:
        return _activate(db, u, a)
    return _row(a, db)


@router.get("/automations/{aid}")
def detail(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _auto(db, u, aid)
    contexts.require(db, u, "view", org=a.org_id, workspace_id=a.workspace_id)
    versions = (db.query(models.AutomationVersion).filter_by(automation_id=a.id)
                .order_by(models.AutomationVersion.version.desc()).limit(20).all())
    runs = (db.query(models.AutomationRun).filter_by(automation_id=a.id)
            .order_by(models.AutomationRun.id.desc()).limit(25).all())
    return {**_row(a, db), "definition": automation_spec.public(a.definition or {}),
            "versions": [{"version": v.version, "created": v.created.isoformat() if v.created else None}
                         for v in versions],
            "runs": [_run_row(r) for r in runs],
            "can": {"edit": "use_cloud" in contexts.effective(db, u, a.org_id, a.workspace_id)["permissions"],
                    "run": "use_cloud" in contexts.effective(db, u, a.org_id, a.workspace_id)["permissions"],
                    "activate": "use_cloud" in contexts.effective(db, u, a.org_id, a.workspace_id)["permissions"]}}


class AutomationPatch(BaseModel):
    definition: dict | None = None
    name: str | None = None
    description: str | None = None
    permission_level: int | None = None


@router.put("/automations/{aid}")
def update(aid: int, b: AutomationPatch, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _auto(db, u, aid)
    _enabled(db, a.org_id, a.workspace_id)
    contexts.require(db, u, "use_cloud", org=a.org_id, workspace_id=a.workspace_id)
    running = db.query(models.AutomationRun).filter_by(automation_id=a.id, status="running").first()
    if running:
        raise HTTPException(409, {"code": "run_in_progress",
                                  "message": "This automation is running. Wait for the run to finish before editing "
                                             "it, so the run keeps the definition it started with."})
    raw = dict(b.definition or a.definition or {})
    if b.name is not None:
        raw["name"] = b.name
    if b.description is not None:
        raw["description"] = b.description
    if b.permission_level is not None:
        raw["permission_level"] = b.permission_level
    clean, errors, acct = _clean(db, u, raw, account_id=raw.get("account_id") or a.account_id,
                                 workspace_id=a.workspace_id)
    if errors:
        raise HTTPException(422, {"code": "invalid_automation", "message": "This automation is not valid yet.",
                                  "errors": errors})
    if clean.get("permission_level", 1) >= 3:
        contexts.require(db, u, "approve", org=a.org_id, workspace_id=a.workspace_id)
    a.definition, a.name, a.description = clean, clean["name"], clean["description"]
    a.permission_level, a.version = clean["permission_level"], (a.version or 1) + 1
    a.account_id = acct.id if acct else a.account_id
    a.updated = models.now()
    if a.status == "active":
        a.next_run_at = _next_run(clean)
    db.add(models.AutomationVersion(automation_id=a.id, version=a.version, definition=clean, created_by=u.id))
    models.audit(db, a.org_id, u.id, "automation.updated", automation_id=a.id, version=a.version)
    db.commit()
    return _row(a, db)


@router.post("/automations/{aid}/validate")
def validate(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _auto(db, u, aid)
    contexts.require(db, u, "view", org=a.org_id, workspace_id=a.workspace_id)
    clean, errors, _acct = _clean(db, u, a.definition or {}, account_id=a.account_id, workspace_id=a.workspace_id)
    return {"valid": not errors, "errors": errors, "definition": automation_spec.public(clean),
            "next_run_at": (_next_run(clean).isoformat() if _next_run(clean) else None)}


@router.post("/automations/{aid}/activate")
def activate(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    return _activate(db, u, _auto(db, u, aid))


def _activate(db, u, a: models.Automation):
    _enabled(db, a.org_id, a.workspace_id)
    contexts.require(db, u, "use_cloud", org=a.org_id, workspace_id=a.workspace_id)
    clean, errors, acct = _clean(db, u, a.definition or {}, account_id=a.account_id, workspace_id=a.workspace_id)
    if errors:
        raise HTTPException(422, {"code": "invalid_automation", "message": "Fix these before activating.",
                                  "errors": errors})
    if clean.get("permission_level", 1) >= 3:
        contexts.require(db, u, "approve", org=a.org_id, workspace_id=a.workspace_id,
                         message="Activating a level 3 automation needs someone who may approve changes.")
    if a.status == "active":
        return _row(a, db)
    a.definition, a.account_id = clean, acct.id if acct else a.account_id
    a.status = "active"
    a.next_run_at = _next_run(clean)
    a.updated = models.now()
    a.consecutive_failures = 0
    automation_engine.notify(db, a.org_id, a.created_by, "automation.activated", f"{a.name} is active",
                             f"It will run: {_row(a, db)['schedule_text']}.", {"automation_id": a.id})
    models.audit(db, a.org_id, u.id, "automation.activated", automation_id=a.id,
                 next_run_at=a.next_run_at.isoformat() if a.next_run_at else None)
    db.commit()
    return _row(a, db)


@router.post("/automations/{aid}/pause")
def pause(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _auto(db, u, aid)
    contexts.require(db, u, "use_cloud", org=a.org_id, workspace_id=a.workspace_id)
    if a.status not in ("active", "needs_attention", "failed"):
        raise HTTPException(409, {"code": "not_active", "message": f"This automation is {a.status}."})
    a.status, a.next_run_at, a.updated = "paused", None, models.now()
    automation_engine.notify(db, a.org_id, a.created_by, "automation.paused", f"{a.name} is paused",
                             "No new runs will start. A run already in progress is not interrupted.",
                             {"automation_id": a.id})
    models.audit(db, a.org_id, u.id, "automation.paused", automation_id=a.id)
    db.commit()
    return _row(a, db)


@router.post("/automations/{aid}/resume")
def resume(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _auto(db, u, aid)
    _enabled(db, a.org_id, a.workspace_id)
    contexts.require(db, u, "use_cloud", org=a.org_id, workspace_id=a.workspace_id)
    if a.status != "paused":
        raise HTTPException(409, {"code": "not_paused", "message": f"This automation is {a.status}."})
    a.status, a.next_run_at, a.updated = "active", _next_run(a.definition or {}), models.now()
    models.audit(db, a.org_id, u.id, "automation.resumed", automation_id=a.id)
    db.commit()
    return _row(a, db)


@router.post("/automations/{aid}/run")
def run_now(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _auto(db, u, aid)
    return _queue_manual_run(db, u, a)


def _queue_manual_run(db, u, a, retry_of=None):
    _enabled(db, a.org_id, a.workspace_id)
    contexts.require(db, u, "use_cloud", org=a.org_id, workspace_id=a.workspace_id)
    if a.status == "draft":
        raise HTTPException(409, {"code": "not_active", "message": "Activate this automation before running it."})
    if a.active_run_id:
        raise HTTPException(409, {"code": "already_running",
                                  "message": "This automation already has a run in progress (or one waiting for "
                                             "approval). Wait for it to finish."})
    reservation = sql_update(models.Automation).where(
        models.Automation.id == a.id, models.Automation.active_run_id.is_(None))
    if retry_of:
        acct = _account(db, u, a.account_id)
        if not bindings.in_workspace(acct, a.workspace_id):
            raise HTTPException(404, {"code": "account_not_usable", "message": "That account belongs to a different workspace."})
        if not contexts.provider_allowed(db, a.org_id, acct.provider, a.workspace_id):
            raise HTTPException(403, {"code": "provider_forbidden", "message": "This provider is unavailable in this workspace."})
        reservation = reservation.where(models.Automation.version == retry_of.version,
                                        models.Automation.permission_level == 1,
                                        models.Automation.status == a.status)
    r = db.execute(reservation.values(active_run_id=-1, last_run_at=models.now(), updated=models.now()))
    if r.rowcount != 1:
        db.rollback()
        raise HTTPException(409, {"code": "already_running", "message": "The automation changed or another run started. Refresh and try again."})
    run = models.AutomationRun(automation_id=a.id, org_id=a.org_id, workspace_id=a.workspace_id,
                               account_id=a.account_id, version=a.version, trigger="manual", status="queued",
                               findings=[])
    db.add(run)
    db.flush()
    a.active_run_id = run.id
    detail = {"retry_of": retry_of.id} if retry_of else {}
    models.audit(db, a.org_id, u.id, "automation.run_requested", automation_id=a.id, run_id=run.id, **detail)
    db.commit()
    return {"run": _run_row(run), "note": "Queued. The worker will run it; you can close this page."}


@router.post("/automations/{aid}/duplicate")
def duplicate(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _auto(db, u, aid)
    _enabled(db, a.org_id, a.workspace_id)
    contexts.require(db, u, "use_cloud", org=a.org_id, workspace_id=a.workspace_id)
    _limit_check(db, a.org_id, a.workspace_id)
    definition = dict(a.definition or {})
    definition["name"] = (a.name + " (copy)")[:120]
    definition["workspace_id"] = a.workspace_id
    definition["account_id"] = a.account_id
    # A copy is a new automation, so it goes through the same validation and permission checks as creating one: an
    # organization that stopped allowing a provider, or a member who may not approve changes, cannot use an old
    # automation as a way around those controls.
    clean, errors, acct = _clean(db, u, definition, account_id=a.account_id, workspace_id=a.workspace_id)
    if errors:
        raise HTTPException(422, {"code": "invalid_automation", "message": "This automation cannot be duplicated "
                                  "as it is.", "errors": errors})
    if clean.get("permission_level", 1) >= 3:
        contexts.require(db, u, "approve", org=a.org_id, workspace_id=a.workspace_id,
                         message="Duplicating a level 3 automation needs someone who may approve changes.")
    copy = models.Automation(org_id=a.org_id, workspace_id=a.workspace_id, account_id=acct.id if acct else a.account_id,
                             created_by=u.id, name=clean["name"], description=clean["description"],
                             permission_level=clean["permission_level"], definition=clean, version=1,
                             status="draft")
    db.add(copy)
    db.flush()
    db.add(models.AutomationVersion(automation_id=copy.id, version=1, definition=clean, created_by=u.id))
    models.audit(db, a.org_id, u.id, "automation.duplicated", automation_id=copy.id, from_id=a.id)
    db.commit()
    return _row(copy, db)


@router.delete("/automations/{aid}")
def delete(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _auto(db, u, aid)
    contexts.require(db, u, "use_cloud", org=a.org_id, workspace_id=a.workspace_id)
    if db.query(models.AutomationRun).filter(models.AutomationRun.automation_id == a.id,
                                             models.AutomationRun.status.in_(("running", "waiting_approval"))).first():
        raise HTTPException(409, {"code": "run_in_progress",
                                  "message": "Cancel or finish the current run before deleting this automation."})
    runs = db.query(models.AutomationRun).filter_by(automation_id=a.id).all()
    for r in runs:
        db.query(models.AutomationStep).filter_by(run_id=r.id).delete()
        db.delete(r)
    db.query(models.AutomationVersion).filter_by(automation_id=a.id).delete()
    models.audit(db, a.org_id, u.id, "automation.deleted", automation_id=a.id, name=a.name, runs=len(runs))
    db.delete(a)
    db.commit()
    return {"ok": True, "deleted_runs": len(runs),
            "note": "The automation and its run history are gone. Audit entries that recorded its activity are kept."}


# ---------------------------------------------------------------- runs
@router.get("/automations/{aid}/runs")
def runs(aid: int, limit: int = 25, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _auto(db, u, aid)
    contexts.require(db, u, "view", org=a.org_id, workspace_id=a.workspace_id)
    rows = (db.query(models.AutomationRun).filter_by(automation_id=a.id)
            .order_by(models.AutomationRun.id.desc()).limit(min(max(1, limit), 100)).all())
    return {"items": [_run_row(r) for r in rows]}


@router.get("/automation-runs/{rid}")
def run_detail(rid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    r = _run(db, u, rid)
    contexts.require(db, u, "view", org=r.org_id, workspace_id=r.workspace_id)
    a = db.get(models.Automation, r.automation_id)
    return {**_run_row(r, with_steps=True, db=db),
            "can_retry": bool(a and _retryable(r, a)
                              and contexts.allows(db, u, "use_cloud", org=r.org_id, workspace_id=r.workspace_id)),
            "automation": None if not a else {"id": a.id, "name": a.name, "status": a.status}}


def _retryable(run, automation):
    return (run.status == "failed" and not run.plan_id and automation.permission_level == 1
            and automation.status in ("active", "failed", "needs_attention")
            and not automation.active_run_id and run.version == automation.version
            and run.workspace_id == automation.workspace_id and run.account_id == automation.account_id)


@router.post("/automation-runs/{rid}/retry")
def retry_run(rid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    previous = _run(db, u, rid)
    a = _auto(db, u, previous.automation_id)
    contexts.require(db, u, "use_cloud", org=a.org_id, workspace_id=a.workspace_id)
    if not _retryable(previous, a):
        raise HTTPException(409, {"code": "not_retryable",
                                  "message": "Only a failed read-only run of the current automation version can be retried."})
    return _queue_manual_run(db, u, a, retry_of=previous)


@router.post("/automation-runs/{rid}/cancel")
def cancel_run(rid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    r = _run(db, u, rid)
    contexts.require(db, u, "use_cloud", org=r.org_id, workspace_id=r.workspace_id)
    if r.status not in ("queued", "running", "waiting_approval"):
        raise HTTPException(409, {"code": "not_cancellable", "message": f"This run is already {r.status}."})
    r.cancel_requested = True
    if r.status in ("queued", "waiting_approval"):
        # A cancelled run must not leave a plan behind that can still be approved and applied.
        automation_engine.withdraw_plan(db, r)
        r.status, r.finished, r.summary = "cancelled", models.now(), "Cancelled by you."
        automation_engine.skip_remaining(db, r.id)
        a = db.get(models.Automation, r.automation_id)
        if a:
            a.active_run_id = None
    models.audit(db, r.org_id, u.id, "automation.run_cancelled", automation_id=r.automation_id, run_id=r.id)
    db.commit()
    return {"ok": True, "status": r.status,
            "note": "A run that is already executing stops before its next step."}


# ---------------------------------------------------------------- notifications
@router.get("/notifications")
def notifications(unread: bool = False, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    q = db.query(models.Notification).filter_by(org_id=u.org_id, user_id=u.id)
    if unread:
        q = q.filter(models.Notification.read.is_(False))
    rows = q.order_by(models.Notification.id.desc()).limit(50).all()
    return {"unread": db.query(models.Notification).filter_by(org_id=u.org_id, user_id=u.id,
                                                              read=False).count(),
            "items": [{"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "meta": n.meta,
                       "read": bool(n.read), "created": n.created.isoformat() if n.created else None}
                      for n in rows]}


@router.post("/notifications/{nid}/read")
def read_one(nid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    n = db.get(models.Notification, int(nid))
    if not n or n.user_id != u.id or n.org_id != u.org_id:
        raise HTTPException(404, "notification not found")
    n.read = True
    db.commit()
    return {"ok": True}


@router.post("/notifications/read-all")
def read_all(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(models.Notification).filter_by(org_id=u.org_id, user_id=u.id, read=False).update({"read": True})
    db.commit()
    return {"ok": True}
