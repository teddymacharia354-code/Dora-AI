"""Operator v1 HTTP API under /api/op. Read endpoints accept a session or a scoped API token; anything that changes
policy, suppresses findings or creates plans needs a signed-in human with the right role. No endpoint here executes
anything in a cloud: remediation creates a *proposed* plan that goes through the normal approval gate.
"""
from datetime import timedelta
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from . import (approvals, auditchain, authcore, bindings, costs, demo, findings, incidents, inventory, models, policy,
               risk, tokens)
from .actions import validate_actions
from .config import settings
from .db import get_db
from .planning import plan_digest
from .security import current_user, require_admin

router = APIRouter(prefix="/api/op", tags=["operator"])
token_limiter = authcore.RateLimiter(settings.token_rate_per_minute, 60)


def _store(db):
    if not policy.store_available(db):
        raise HTTPException(503, {"code": "operator_store_unavailable",
                                  "message": "Operator features need the 0008 migration. Run: alembic upgrade head"})


def _accounts(db, user) -> list[models.CloudAccount]:
    """Accounts this user may see: usable active accounts plus the org's demo account (never another org's)."""
    rows = bindings.usable_accounts(db, user)
    rows += db.query(models.CloudAccount).filter_by(org_id=user.org_id, status="demo").all()
    return rows


def _account(db, user, aid: int) -> models.CloudAccount:
    a = next((x for x in _accounts(db, user) if x.id == aid), None)
    if not a:
        raise HTTPException(404, "account not found")
    return a


def _p(scope):
    dep = tokens.principal(scope)

    def inner(request: Request, pr: tokens.Principal = Depends(dep)) -> tokens.Principal:
        if pr.token is not None and not token_limiter.hit(f"tok:{pr.token.id}"):
            raise HTTPException(429, {"code": "rate_limited", "message": "Too many requests for this token."})
        return pr
    return inner


# ---------- status / overview ----------
@router.get("/status")
def status(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    return {"store": policy.store_available(db), "demo_data_enabled": settings.demo_data,
            "discovery_interval_minutes": settings.discovery_interval_minutes, "role": u.role,
            "coverage": inventory.COVERAGE}


@router.get("/overview")
def overview(pr: tokens.Principal = Depends(_p("read")), db: Session = Depends(get_db)):
    _store(db)
    accts = _accounts(db, pr.user)
    ids = [a.id for a in accts] or [-1]
    open_f = db.query(models.Finding).filter(models.Finding.org_id == pr.org_id, models.Finding.account_id.in_(ids),
                                             models.Finding.status == "open").all()
    sev = {s: 0 for s in findings.SEV_ORDER}
    for f in open_f:
        sev[f.severity] = sev.get(f.severity, 0) + 1
    pending = db.query(models.Plan).filter(models.Plan.org_id == pr.org_id, models.Plan.status == "proposed").count()
    inc = db.query(models.Incident).filter(models.Incident.org_id == pr.org_id,
                                           models.Incident.status != "resolved").count()
    res = db.query(models.InventoryResource).filter(models.InventoryResource.org_id == pr.org_id,
                                                    models.InventoryResource.account_id.in_(ids),
                                                    models.InventoryResource.deleted_at.is_(None)).count()
    envs = {a.id: policy.for_account(db, a.id) for a in accts}
    return {"accounts": [{"id": a.id, "name": a.name, "provider": a.provider, "region": a.region, "status": a.status,
                          "environment": envs[a.id].environment, "tier": envs[a.id].tier} for a in accts],
            "freshness": inventory.freshness(db, pr.org_id, [a.id for a in accts]),
            "resources": res, "findings_open": sev, "plans_awaiting_approval": pending, "incidents_open": inc,
            "cost": costs.summary(db, pr.org_id, ids, 30), "demo": any(a.status == "demo" for a in accts)}


# ---------- environments & policy ----------
class EnvIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    tier: str
    required_approvals: int | None = None
    allow_self_approval: bool | None = None
    change_freeze: bool | None = None
    auto_rollback: bool | None = None
    notes: str | None = None


def _env(e: models.Environment, db) -> dict:
    accts = [m.account_id for m in db.query(models.AccountEnvironment).filter_by(environment_id=e.id).all()]
    req = max(e.required_approvals, 2) if e.tier == "prod" else e.required_approvals
    return {"id": e.id, "name": e.name, "tier": e.tier, "required_approvals": req,
            "allow_self_approval": e.allow_self_approval and e.tier != "prod", "change_freeze": e.change_freeze,
            "auto_rollback": e.auto_rollback and e.tier != "prod", "notes": e.notes, "account_ids": accts}


@router.get("/environments")
def list_envs(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _store(db)
    return [_env(e, db) for e in db.query(models.Environment).filter_by(org_id=u.org_id).order_by(models.Environment.id)]


@router.post("/environments")
def create_env(b: EnvIn, u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    _store(db)
    try:
        e = policy.new_environment(u.org_id, b.name, b.tier, required_approvals=b.required_approvals,
                                   allow_self_approval=b.allow_self_approval, change_freeze=b.change_freeze,
                                   auto_rollback=b.auto_rollback, notes=b.notes)
    except ValueError as x:
        raise HTTPException(422, str(x))
    if db.query(models.Environment).filter_by(org_id=u.org_id, name=e.name).first():
        raise HTTPException(409, "an environment with that name exists")
    db.add(e)
    db.flush()
    models.audit(db, u.org_id, u.id, "environment.created", environment_id=e.id, name=e.name, tier=e.tier,
                 required_approvals=e.required_approvals, allow_self_approval=e.allow_self_approval)
    db.commit()
    return _env(e, db)


@router.put("/environments/{eid}")
def update_env(eid: int, b: EnvIn, u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    _store(db)
    e = db.get(models.Environment, eid)
    if not e or e.org_id != u.org_id:
        raise HTTPException(404, "environment not found")
    try:
        n = policy.new_environment(u.org_id, b.name, b.tier, required_approvals=b.required_approvals,
                                   allow_self_approval=b.allow_self_approval, change_freeze=b.change_freeze,
                                   auto_rollback=b.auto_rollback, notes=b.notes)
    except ValueError as x:
        raise HTTPException(422, str(x))
    before = _env(e, db)
    for k in ("name", "tier", "required_approvals", "allow_self_approval", "change_freeze", "auto_rollback", "notes"):
        setattr(e, k, getattr(n, k))
    models.audit(db, u.org_id, u.id, "environment.updated", environment_id=e.id, before=before,
                 after={k: getattr(e, k) for k in ("name", "tier", "required_approvals", "allow_self_approval",
                                                    "change_freeze", "auto_rollback")})
    db.commit()
    return _env(e, db)


class MapIn(BaseModel):
    environment_id: int | None


@router.put("/accounts/{aid}/environment")
def map_account(aid: int, b: MapIn, u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    _store(db)
    a = _account(db, u, aid)
    m = db.get(models.AccountEnvironment, a.id)
    before = m.environment_id if m else None
    if b.environment_id is None:
        if m:
            db.delete(m)
    else:
        e = db.get(models.Environment, b.environment_id)
        if not e or e.org_id != u.org_id:
            raise HTTPException(404, "environment not found")
        if m:
            m.environment_id = e.id
        else:
            db.add(models.AccountEnvironment(account_id=a.id, org_id=u.org_id, environment_id=e.id))
    models.audit(db, u.org_id, u.id, "account.environment", account_id=a.id, before=before, after=b.environment_id)
    db.commit()
    return {"account_id": a.id, "policy": policy.for_account(db, a.id).as_dict()}


# ---------- plan review (what the approval card shows) ----------
@router.get("/plans/{pid}/review")
def plan_review(pid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(models.Plan, pid)
    if not p or p.org_id != u.org_id:
        raise HTTPException(404, "plan not found")
    st = approvals.status(db, p)
    pol = st["policy"]
    can, why = True, ""
    if p.status != "proposed":
        can, why = False, f"plan is {p.status}"
    elif pol["tier"] == "unclassified" and u.role != "admin":
        can, why = False, "only an admin can approve plans for unclassified accounts"
    elif pol["tier"] != "unclassified" and not policy.can_approve_role(u):
        can, why = False, "your role cannot approve"
    elif pol["change_freeze"]:
        can, why = False, f"{pol['environment']} is in a change freeze"
    elif not pol["allow_self_approval"] and u.id == p.created_by:
        can, why = False, "you requested this change; someone else must approve it"
    elif u.id in st["approved_by"]:
        can, why = False, "you already approved; waiting for another approver"
    digest_ok = p.plan_hash not in ("pending", "") and plan_digest(p) == p.plan_hash
    return {"plan_id": p.id, "status": p.status, "kind": p.kind, "risk": risk.assess(db, p), "approval": st,
            "you_can_approve": can and digest_ok, "why_not": why or ("" if digest_ok else "plan digest not ready"),
            "confirm_phrase": f"APPROVE {p.id}" if (p.needs_confirm or pol["typed_confirm_always"]) else None,
            "digest": p.plan_hash, "digest_verified": digest_ok,
            "execution": "Nothing runs until the approval policy above is satisfied. A background worker then "
                         "re-checks this digest before running and verifies each step."}


# ---------- inventory ----------
@router.post("/accounts/{aid}/discover")
def discover(aid: int, u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    _store(db)
    a = _account(db, u, aid)
    if a.status != "active":
        raise HTTPException(409, "discovery runs only on active connected accounts (demo data is loaded separately)")
    run = inventory.discover(db, a)
    f = findings.evaluate(db, u.org_id, a.id)
    return {"run_id": run.id, "status": run.status, "counts": run.counts, "errors": run.errors, "findings": f}


@router.get("/inventory")
def list_inventory(account_id: int | None = None, rtype: str | None = None, q: str | None = None,
                   include_deleted: bool = False, limit: int = 200,
                   pr: tokens.Principal = Depends(_p("read")), db: Session = Depends(get_db)):
    _store(db)
    ids = [a.id for a in _accounts(db, pr.user)]
    if account_id is not None:
        ids = [i for i in ids if i == account_id]
    qq = db.query(models.InventoryResource).filter(models.InventoryResource.org_id == pr.org_id,
                                                   models.InventoryResource.account_id.in_(ids or [-1]))
    if rtype:
        qq = qq.filter(models.InventoryResource.rtype == rtype)
    if not include_deleted:
        qq = qq.filter(models.InventoryResource.deleted_at.is_(None))
    if q:
        like = f"%{q[:100]}%"
        qq = qq.filter(models.InventoryResource.name.ilike(like) | models.InventoryResource.native_id.ilike(like))
    rows = qq.order_by(models.InventoryResource.id).limit(max(1, min(limit, 1000))).all()
    return {"items": [inventory.serialize(r) for r in rows], "freshness": inventory.freshness(db, pr.org_id, ids),
            "coverage": inventory.COVERAGE,
            "limits": "Inventory shows only resource types Dora's read-only inspectors read. Relationships are "
                      "recorded only where provider data states them."}


@router.get("/inventory/{rid}")
def get_resource(rid: int, pr: tokens.Principal = Depends(_p("read")), db: Session = Depends(get_db)):
    _store(db)
    r = db.get(models.InventoryResource, rid)
    if not r or r.org_id != pr.org_id or r.account_id not in {a.id for a in _accounts(db, pr.user)}:
        raise HTTPException(404, "resource not found")
    ch = db.query(models.InventoryChange).filter_by(resource_id=r.id).order_by(models.InventoryChange.id.desc()).limit(50)
    fs = db.query(models.Finding).filter_by(resource_id=r.id).all()
    cost = findings._cost_for(db, r.org_id, r.account_id, r.native_id)
    return {"resource": inventory.serialize(r),
            "changes": [{"kind": c.kind, "ts": c.ts.isoformat(), "diff": c.diff, "run_id": c.run_id} for c in ch],
            "findings": [findings.serialize(f) for f in fs], "cost": cost or {"available": False}}


@router.get("/drift")
def drift(pr: tokens.Principal = Depends(_p("read")), db: Session = Depends(get_db)):
    _store(db)
    return inventory.drift(db, pr.org_id, [a.id for a in _accounts(db, pr.user)] or [-1])


# ---------- findings ----------
@router.get("/findings")
def list_findings(status: str = "open", category: str | None = None, severity: str | None = None,
                  pr: tokens.Principal = Depends(_p("read")), db: Session = Depends(get_db)):
    _store(db)
    ids = [a.id for a in _accounts(db, pr.user)] or [-1]
    q = db.query(models.Finding).filter(models.Finding.org_id == pr.org_id, models.Finding.account_id.in_(ids))
    if status != "all":
        q = q.filter(models.Finding.status == status)
    if category:
        q = q.filter(models.Finding.category == category)
    if severity:
        q = q.filter(models.Finding.severity == severity)
    rows = q.limit(500).all()
    res = {r.id: r for r in db.query(models.InventoryResource).filter(
        models.InventoryResource.id.in_([f.resource_id for f in rows if f.resource_id] or [-1])).all()}
    rows.sort(key=lambda f: (findings.SEV_ORDER.get(f.severity, 9), -f.id))
    return [findings.serialize(f, res.get(f.resource_id)) for f in rows]


class SuppressIn(BaseModel):
    reason: str = Field(min_length=5, max_length=2000)
    days: int = Field(default=30, ge=1, le=365)


@router.post("/findings/{fid}/suppress")
def suppress(fid: int, b: SuppressIn, u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    _store(db)
    f = db.get(models.Finding, fid)
    if not f or f.org_id != u.org_id:
        raise HTTPException(404, "finding not found")
    f.status, f.suppressed_by, f.suppress_reason = "suppressed", u.id, b.reason
    f.suppressed_until = models.now() + timedelta(days=b.days)
    models.audit(db, u.org_id, u.id, "finding.suppressed", finding_id=f.id, rule_id=f.rule_id, reason=b.reason,
                 days=b.days)
    db.commit()
    return findings.serialize(f)


@router.post("/findings/{fid}/plan")
def remediation_plan(fid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """Create a PROPOSED plan from the finding's catalog remediation. It runs only after normal approval."""
    _store(db)
    f = db.get(models.Finding, fid)
    if not f or f.org_id != u.org_id:
        raise HTTPException(404, "finding not found")
    if not f.remediation_action:
        raise HTTPException(409, "no automated remediation for this rule; follow the written guidance")
    if f.status != "open":
        raise HTTPException(409, f"finding is {f.status}")
    a = bindings.get_account(db, u, f.account_id)
    if not a:
        raise HTTPException(409, "remediation needs an active connected account you may use (demo data cannot run)")
    try:
        actions = validate_actions([f.remediation_action], a.provider)
    except ValueError as e:
        raise HTTPException(422, str(e))
    p = models.Plan(org_id=u.org_id, account_id=a.id, created_by=u.id, title=f"Remediate: {f.title}"[:200],
                    summary=f"{f.remediation}\n\nEvidence: {f.evidence}", actions=actions,
                    risks=["Anything relying on the current exposure (for example public reads) will stop working."],
                    needs_confirm=False, plan_hash="pending", status="proposed", provider=a.provider, region=a.region,
                    hash_v=2, kind="actions")
    db.add(p)
    db.flush()
    p.plan_hash = plan_digest(p)
    f.plan_id = p.id
    models.audit(db, u.org_id, u.id, "plan.proposed", plan_id=p.id, source="finding", finding_id=f.id,
                 hash=p.plan_hash)
    db.commit()
    return {"plan_id": p.id, "status": p.status, "plan_hash": p.plan_hash,
            "note": "Proposed only. Review the plan and approve it under your environment policy."}


# ---------- costs ----------
@router.post("/accounts/{aid}/costs/import")
async def import_costs(aid: int, request: Request, pr: tokens.Principal = Depends(_p("costs:write")),
                       db: Session = Depends(get_db)):
    _store(db)
    if pr.is_human and pr.user.role != "admin":
        raise HTTPException(403, "Admin role required")
    a = _account(db, pr.user, aid)
    body = await request.body()
    if len(body) > 20 * 1024 * 1024:
        raise HTTPException(413, "file too large (20 MB max)")
    try:
        r = costs.import_records(db, pr.user, a, body.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as e:
        raise HTTPException(422, str(e))
    findings.evaluate(db, pr.org_id, a.id)  # refresh cost estimates on findings
    return r


@router.get("/costs/summary")
def cost_summary(days: int = 30, pr: tokens.Principal = Depends(_p("read")), db: Session = Depends(get_db)):
    _store(db)
    ids = [a.id for a in _accounts(db, pr.user)] or [-1]
    return {"summary": costs.summary(db, pr.org_id, ids, max(1, min(days, 365))),
            "anomalies": costs.anomalies(db, pr.org_id, ids), "forecast": costs.forecast(db, pr.org_id, ids),
            "waste": costs.waste(db, pr.org_id, ids)}


# ---------- incidents ----------
@router.post("/alerts/{source}")
def receive_alert(source: str, payload: dict = Body(...), pr: tokens.Principal = Depends(_p("alerts:write")),
                  db: Session = Depends(get_db)):
    _store(db)
    try:
        return {"results": incidents.ingest(db, pr.org_id, source, payload)}
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/incidents")
def list_incidents(status: str = "active", pr: tokens.Principal = Depends(_p("read")), db: Session = Depends(get_db)):
    _store(db)
    q = db.query(models.Incident).filter(models.Incident.org_id == pr.org_id)
    if status == "active":
        q = q.filter(models.Incident.status != "resolved")
    elif status != "all":
        q = q.filter(models.Incident.status == status)
    return [incidents.serialize(i) for i in q.order_by(models.Incident.id.desc()).limit(200)]


def _incident(db, org_id, iid):
    i = db.get(models.Incident, iid)
    if not i or i.org_id != org_id:
        raise HTTPException(404, "incident not found")
    return i


@router.get("/incidents/{iid}")
def get_incident(iid: int, pr: tokens.Principal = Depends(_p("read")), db: Session = Depends(get_db)):
    _store(db)
    i = _incident(db, pr.org_id, iid)
    ev = db.query(models.IncidentEvent).filter_by(incident_id=i.id).order_by(models.IncidentEvent.id).all()
    al = db.query(models.Alert).filter_by(incident_id=i.id).order_by(models.Alert.id.desc()).limit(100).all()
    return incidents.serialize(i, ev, al)


class IncStatusIn(BaseModel):
    status: str
    note: str = ""


@router.post("/incidents/{iid}/status")
def incident_status(iid: int, b: IncStatusIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _store(db)
    i = _incident(db, u.org_id, iid)
    try:
        incidents.set_status(db, u, i, b.status, b.note)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return incidents.serialize(i)


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@router.post("/incidents/{iid}/notes")
def incident_note(iid: int, b: NoteIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _store(db)
    i = _incident(db, u.org_id, iid)
    db.add(models.IncidentEvent(org_id=i.org_id, incident_id=i.id, kind="note", actor_user_id=u.id,
                                detail={"text": b.text}))
    db.commit()
    return {"ok": True}


@router.post("/incidents/{iid}/assign")
def incident_assign(iid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _store(db)
    i = _incident(db, u.org_id, iid)
    before, i.owner_user_id = i.owner_user_id, u.id
    db.add(models.IncidentEvent(org_id=i.org_id, incident_id=i.id, kind="owner", actor_user_id=u.id,
                                detail={"before": before, "after": u.id}))
    models.audit(db, u.org_id, u.id, "incident.assigned", incident_id=i.id, owner=u.id)
    db.commit()
    return incidents.serialize(i)


@router.get("/incidents/{iid}/postmortem")
def incident_postmortem(iid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _store(db)
    return {"markdown": incidents.postmortem_draft(db, _incident(db, u.org_id, iid)), "draft": True}


# ---------- audit ----------
@router.get("/audit")
def audit_page(before_id: int | None = None, event: str | None = None, limit: int = 100,
               pr: tokens.Principal = Depends(_p("audit:export")), db: Session = Depends(get_db)):
    if pr.is_human and pr.user.role != "admin":
        raise HTTPException(403, "Admin role required")
    q = db.query(models.Audit).filter(models.Audit.org_id == pr.org_id)
    if before_id:
        q = q.filter(models.Audit.id < before_id)
    if event:
        q = q.filter(models.Audit.event.like(f"{event[:40]}%"))
    rows = q.order_by(models.Audit.id.desc()).limit(max(1, min(limit, 500))).all()
    return [{"id": a.id, "user_id": a.user_id, "event": a.event, "detail": a.detail, "ts": a.ts.isoformat()}
            for a in rows]


@router.get("/audit/verify")
def audit_verify(pr: tokens.Principal = Depends(_p("audit:export")), db: Session = Depends(get_db)):
    if pr.is_human and pr.user.role != "admin":
        raise HTTPException(403, "Admin role required")
    return auditchain.verify(db, pr.org_id)


@router.get("/audit/export")
def audit_export(since_id: int = 0, pr: tokens.Principal = Depends(_p("audit:export")), db: Session = Depends(get_db)):
    if pr.is_human and pr.user.role != "admin":
        raise HTTPException(403, "Admin role required")
    models.audit(db, pr.org_id, pr.user.id, "audit.exported", since_id=since_id,
                 via="token" if pr.token else "session")
    db.commit()
    lines = list(auditchain.export(db, pr.org_id, since_id))
    return StreamingResponse(iter(lines), media_type="application/x-ndjson",
                             headers={"Content-Disposition": "attachment; filename=dora-audit.jsonl"})


# ---------- API tokens ----------
class TokenIn(BaseModel):
    name: str
    scopes: list[str]
    ttl_days: int = 90


@router.get("/tokens")
def list_tokens(u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    _store(db)
    return {"scopes": tokens.SCOPES, "items": [
        {"id": t.id, "name": t.name, "prefix": t.prefix, "scopes": t.scopes, "revoked": t.revoked,
         "expires": t.expires.isoformat() if t.expires else None,
         "last_used": t.last_used.isoformat() if t.last_used else None, "created": t.created.isoformat()}
        for t in db.query(models.ApiToken).filter_by(org_id=u.org_id).order_by(models.ApiToken.id.desc())]}


@router.post("/tokens")
def create_token(b: TokenIn, u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    _store(db)
    try:
        t, secret = tokens.create(db, u, b.name, b.scopes, b.ttl_days)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"id": t.id, "token": secret, "scopes": t.scopes, "expires": t.expires.isoformat(),
            "note": "Copy this token now; Dora stores only its hash and cannot show it again."}


@router.delete("/tokens/{tid}")
def revoke_token(tid: int, u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    _store(db)
    t = db.get(models.ApiToken, tid)
    if not t or t.org_id != u.org_id:
        raise HTTPException(404, "token not found")
    t.revoked = True
    models.audit(db, u.org_id, u.id, "token.revoked", token_id=t.id)
    db.commit()
    return {"ok": True}


# ---------- demo ----------
@router.post("/demo/load")
def load_demo(u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    _store(db)
    if not settings.demo_data:
        raise HTTPException(404, "demo data is disabled (set DORA_DEMO_DATA=true on a non-production install)")
    return demo.load(db, u)
