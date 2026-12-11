import secrets
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
import json
from . import authcore, aws, azure_cloud, bindings, gcp_cloud, models
from .db import get_db
from . import approvals, connections, contexts, tfservice
from .security import (can_access_diagnostics, create_token, current_user, encrypt_json, hash_password,
                       require_admin, verify_password)

router = APIRouter(prefix="/api")


# ---------- auth ----------
# Fields are plain strings so that missing or malformed input reaches the shared validators in authcore and comes
# back as a clear, translated message instead of FastAPI's raw validation list.
class RegisterIn(BaseModel):
    email: str = ""
    password: str = ""
    password_confirm: str | None = None  # required; compared with password, then discarded (never stored/logged)
    org_name: str = ""
    name: str = Field(default="", max_length=120)
    accept_terms: bool = False


class LoginIn(BaseModel):
    email: str = ""
    password: str = ""


@router.post("/auth/register")
def register(b: RegisterIn, request: Request, db: Session = Depends(get_db)):
    if not (b.email or "").strip() and not b.password:
        raise authcore.auth_error(422, "missing_fields")
    email = authcore.normalize_email(b.email)
    authcore.enforce_rate_limit(request, email)
    password = authcore.check_new_password(b.password, b.password_confirm, require_confirm=True)
    org_name = (b.org_name or "").strip() or f"{email.split('@')[0]}'s workspace"
    if len(org_name) > 100:
        raise authcore.auth_error(422, "workspace_name_too_long", field="org_name")
    if db.query(models.User).filter_by(email=email).first():
        raise authcore.auth_error(409, "account_exists")
    org = models.Org(name=org_name, is_personal=True)
    db.add(org)
    db.flush()
    u = models.User(email=email, password_hash=hash_password(password), org_id=org.id, role="admin",
                    email_verified=False, name=b.name.strip() or None, account_type="personal", personal_org_id=org.id,
                    onboarding_step="verify")
    db.add(u)
    db.flush()
    org.owner_user_id = u.id
    db.add(models.Membership(user_id=u.id, org_id=org.id, role="owner"))
    models.audit(db, org.id, u.id, "org.created")
    if b.accept_terms:
        from . import terms

        terms.record(db, u, org_id=org.id, context_type="personal", event="signup", request=request)
    db.commit()
    from .org_api import issue_verification
    verification = issue_verification(db, u, request)
    return {"token": create_token(u.id, org.id), "created": True, "verification": verification,
            "email_verified": False, "onboarding_step": u.onboarding_step,
            "message": "Check your email for a verification link. You can chat with Dora now; connecting a cloud "
                       "account needs a verified email."}


# A real bcrypt hash of a random value: checking against it when the email is unknown keeps the response time the
# same as for a wrong password, so timing does not reveal whether an email is registered.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(24))


@router.post("/auth/login")
def login(b: LoginIn, request: Request, db: Session = Depends(get_db)):
    if not (b.email or "").strip() and not b.password:
        raise authcore.auth_error(422, "missing_fields")
    email = authcore.normalize_email(b.email)
    if not b.password:
        raise authcore.auth_error(422, "password_required", field="password")
    authcore.enforce_rate_limit(request, email)
    u = db.query(models.User).filter_by(email=email).first()
    ok = verify_password(b.password, u.password_hash if u else _DUMMY_HASH)
    if not u or not ok:
        raise authcore.auth_error(401, "invalid_credentials")
    models.audit(db, u.org_id, u.id, "login")
    db.commit()
    return {"token": create_token(u.id, u.org_id), "email_verified": bool(u.email_verified),
            "onboarding_step": u.onboarding_step, "account_type": u.account_type}


@router.get("/me")
def me(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = db.get(models.Org, u.org_id)
    name = u.name or u.email.split("@")[0].replace(".", " ").replace("_", " ").title()
    return {"id": u.id, "email": u.email, "role": u.role, "org": org.name, "name": name,
            "default_account_id": u.default_account_id, "default_region": u.default_region,
            "org_id": u.org_id, "is_personal": bool(org.is_personal), "account_type": u.account_type,
            "email_verified": bool(u.email_verified), "onboarding_step": u.onboarding_step,
            "deletion_requested": bool(u.deletion_requested_at), "internal_diagnostics": can_access_diagnostics(u)}


@router.get("/internal/diagnostics", include_in_schema=False)
def diagnostics_access(user: models.User = Depends(current_user)):
    if not can_access_diagnostics(user):
        raise HTTPException(403, "Diagnostics are restricted to Dora operators")
    return {"allowed": True}


# ---------- team ----------
class MemberIn(BaseModel):
    email: str = ""
    password: str = ""
    role: str = "member"


@router.get("/team/members")
def members(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    return [{"id": x.id, "email": x.email, "role": x.role}
            for x in db.query(models.User).filter_by(org_id=u.org_id).all()]


@router.post("/team/members")
def add_member(b: MemberIn, u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    if b.role not in ("admin", "member"):
        raise HTTPException(422, "role must be admin or member")
    email = authcore.normalize_email(b.email)
    password = authcore.check_new_password(b.password)
    if db.query(models.User).filter_by(email=email).first():
        raise authcore.auth_error(409, "account_exists", "A Dora account with that email already exists.")
    n = models.User(email=email, password_hash=hash_password(password), org_id=u.org_id, role=b.role)
    db.add(n)
    db.flush()
    models.audit(db, u.org_id, u.id, "member.added", member_id=n.id, role=b.role)
    db.commit()
    return {"id": n.id}


# ---------- cloud accounts ----------
class AccountIn(BaseModel):
    provider: str
    name: str = Field(min_length=1, max_length=100)
    region: str = "us-east-1"
    access_key_id: str = ""
    secret_access_key: str = ""
    session_token: str = ""
    tenant_id: str = ""
    client_id: str = ""
    client_secret: str = ""
    subscription_id: str = ""
    service_account_json: str = ""
    shared: bool = False  # private to the person who connects it unless shared with the organization


def _acct(a):
    return {"id": a.id, "provider": a.provider, "name": a.name, "region": a.region,
            "provider_account_id": a.provider_account_id, "status": a.status,
            "owner_user_id": a.owner_user_id, "shared": a.shared}


@router.get("/accounts")
def accounts(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    return [_acct(a) for a in bindings.usable_accounts(db, u)]  # never lists another user's private account


class ShareIn(BaseModel):
    shared: bool


@router.put("/accounts/{aid}/share")
def share_account(aid: int, b: ShareIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = db.get(models.CloudAccount, aid)
    if not a or a.org_id != u.org_id:
        raise HTTPException(404, "not found")
    contexts.require(db, u, "connect_cloud", org=a.org_id)
    if not connections._owner_allowed(db, u, a):
        raise HTTPException(404, "not found")
    a.shared = b.shared
    models.audit(db, u.org_id, u.id, "account.shared" if b.shared else "account.unshared", account_id=a.id)
    db.commit()
    return _acct(a)


@router.post("/accounts")
def connect(b: AccountIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    if b.provider not in ("aws", "azure", "gcp"):
        raise HTTPException(422, "provider must be aws, azure or gcp")
    contexts.require(db, u, "connect_cloud", org=u.org_id)
    if not contexts.provider_allowed(db, u.org_id, b.provider):
        raise HTTPException(403, {"code": "provider_not_allowed",
                                  "message": "This organization does not allow that cloud provider."})
    try:
        if b.provider == "aws":
            creds = {"access_key_id": b.access_key_id.strip(), "secret_access_key": b.secret_access_key.strip(),
                     "session_token": b.session_token.strip(), "region": b.region.strip()}
            pid, region = aws.whoami(creds)["Account"], creds["region"]
        elif b.provider == "azure":
            creds = {"tenant_id": b.tenant_id.strip(), "client_id": b.client_id.strip(),
                     "client_secret": b.client_secret.strip(), "subscription_id": b.subscription_id.strip()}
            pid, region = azure_cloud.validate(creds)["id"], "global"
        else:
            creds = {"service_account_info": json.loads(b.service_account_json)}
            pid, region = gcp_cloud.validate(creds)["project_id"], "global"
    except Exception as e:  # message is trimmed; credentials are never included in SDK errors
        raise HTTPException(400, f"{b.provider} rejected these credentials: {type(e).__name__}: {str(e)[:200]}")
    a = models.CloudAccount(org_id=u.org_id, provider=b.provider, name=b.name, region=region,
                            provider_account_id=pid, creds_enc=encrypt_json(creds),
                            owner_user_id=u.id, shared=bool(b.shared), connection_state="connected",
                            verified_at=models.now(), verified_identity={"provider": b.provider, "account": pid},
                            permission_meta={"verification": connections._all_unverified(
                                b.provider, [], "identity_only", "credentials_only_legacy_endpoint",
                                "This endpoint proves the credentials work; it does not verify a selected permission set.")})
    db.add(a)
    db.flush()
    models.audit(db, u.org_id, u.id, "account.connected", account_id=a.id, provider=b.provider, provider_account_id=pid)
    db.commit()
    return _acct(a)


@router.delete("/accounts/{aid}")
def revoke(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = db.get(models.CloudAccount, aid)
    if not a or a.org_id != u.org_id:
        raise HTTPException(404, "not found")
    contexts.require(db, u, "connect_cloud", org=a.org_id)
    if not connections._owner_allowed(db, u, a):
        raise HTTPException(404, "not found")
    if u.default_account_id == a.id:
        u.default_account_id = None
    a.status, a.creds_enc = "revoked", None  # credentials are destroyed
    models.audit(db, u.org_id, u.id, "account.revoked", account_id=aid)
    db.commit()
    return {"ok": True}


# ---------- chat ----------
@router.post("/chat")
def chat():
    # Retired: Dora's AI no longer runs on the server. The web app talks to Gemini through Firebase AI Logic.
    raise HTTPException(410, {"code": "endpoint_retired",
                              "message": "Chat runs in the Dora web app through Firebase AI Logic (/api/hybrid/*)."})


# ---------- plans & approvals ----------
def _plan(p):
    tf = p.tf
    dii_available = bool(tf and "dii_targets" in tf)
    if dii_available:
        tf = {key: value for key, value in tf.items() if key != "dii_targets"}
    return {"id": p.id, "account_id": p.account_id, "title": p.title, "summary": p.summary, "actions": p.actions,
            "risks": p.risks, "est_monthly_cost": p.est_monthly_cost, "cost_assumptions": p.cost_assumptions,
            "needs_confirm": p.needs_confirm, "plan_hash": p.plan_hash, "kind": p.kind, "tf": tf, "status": p.status,
            "dii_available": dii_available,
            "approved_by": p.approved_by, "created": p.created.isoformat(),
            "provider": p.provider, "region": p.region, "retry_of": p.retry_of, "conversation_id": p.conversation_id,
            "stage": (p.tf or {}).get("stage"),
            "timings": (p.tf or {}).get("timings") or None,
            # Plan comprehension, grounded cost and least privilege: derived from the saved plan, never from a model.
            "changes": (p.tf or {}).get("changes"),
            "cost": (p.tf or {}).get("cost"),
            "least_privilege": (p.tf or {}).get("least_privilege"),
            "origin": (p.tf or {}).get("origin"),
            "confirm_phrase": f"APPROVE {p.id}" if p.needs_confirm else None}


def _get_plan(db, u, pid) -> models.Plan:
    p = db.get(models.Plan, pid)
    if not contexts.can_see_plan(db, u, p):
        raise HTTPException(404, "plan not found")
    return p


@router.get("/plans")
def plans(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(models.Plan).filter_by(org_id=u.org_id).order_by(models.Plan.id.desc()).limit(100).all()
    return [_plan(p) for p in rows if contexts.can_see_plan(db, u, p)]


@router.get("/plans/{pid}")
def plan(pid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    return _plan(_get_plan(db, u, pid))


class ApproveIn(BaseModel):
    plan_hash: str
    confirm: str = ""


@router.post("/plans/{pid}/approve")
def approve(pid: int, b: ApproveIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        return approvals.approve(db, u, pid, b.plan_hash, b.confirm, via="web")
    except approvals.ApprovalError as e:
        raise HTTPException(e.status, e.msg)


@router.get("/plans/{pid}/requirements")
def plan_requirements(pid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """What this plan needs before it can run: approvers, change window, budget phrase."""
    return approvals.checks(db, _get_plan(db, u, pid))


@router.post("/plans/{pid}/reject")
def reject(pid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        approvals.reject(db, u, pid, via="web")
    except approvals.ApprovalError as e:
        raise HTTPException(e.status, e.msg)
    return {"ok": True}


# ---------- jobs ----------
STAGES = {"preflight": "Checking permissions", "init": "Initializing", "plan": "Planning",
          "plan_save": "Preparing approval", "approval_wait": "Awaiting approval", "init_apply": "Initializing",
          "apply": "Applying", "verify": "Verifying", "proposed": "Awaiting approval",
          "completed": "Completed", "finished": "Completed", "failed": "Failed"}


def _job(j):
    # The last stage marker the worker wrote, so the UI can say what is happening without inventing percentages.
    stage = next((e.get("msg", "").split(":", 1)[0] for e in reversed(j.log or []) if e.get("level") == "timing"), None)
    elapsed = None
    if j.started:
        elapsed = int((models.as_utc(j.finished or models.now()) - models.as_utc(j.started)).total_seconds())
    return {"id": j.id, "plan_id": j.plan_id, "status": j.status, "log": j.log,
            "verification": j.verification, "attempts": j.attempts, "started": j.started and j.started.isoformat(),
            "finished": j.finished and j.finished.isoformat(), "stage": stage,
            "stage_label": STAGES.get(stage) if stage else None, "elapsed_seconds": elapsed}


@router.get("/plans/{pid}/job")
def plan_job(pid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    p = _get_plan(db, u, pid)
    if not contexts.can_see_plan_logs(db, u, p):
        raise HTTPException(403, {"code": "forbidden",
                                  "message": "Execution logs contain technical detail that your role cannot read."})
    j = db.query(models.Job).filter_by(plan_id=pid).order_by(models.Job.id.desc()).first()
    if not j:
        raise HTTPException(404, "no job yet")
    return _job(j)


@router.post("/plans/{pid}/cancel")
def cancel(pid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    p = _get_plan(db, u, pid)
    contexts.require(db, u, "approve", org=p.org_id, workspace_id=contexts.plan_workspace_id(db, p))
    j = db.query(models.Job).filter_by(plan_id=pid).order_by(models.Job.id.desc()).first()
    if not j or j.status not in ("queued", "running"):
        raise HTTPException(409, "no running job")
    j.cancel_requested = True
    models.audit(db, u.org_id, u.id, "job.cancel_requested", job_id=j.id)
    db.commit()
    return {"ok": True}


@router.get("/audit")
def audit_log(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from .org_api import SENSITIVE_DETAIL_KEYS
    e = contexts.require(db, u, "view", org=u.org_id)
    can_full = "view_audit" in e["permissions"]
    rows = db.query(models.Audit).filter_by(org_id=u.org_id).order_by(models.Audit.id.desc()).limit(100).all()
    out = []
    for a in rows:
        detail = dict(a.detail or {})
        if not can_full:
            detail = {k: v for k, v in detail.items() if k not in SENSITIVE_DETAIL_KEYS}
        out.append({"id": a.id, "user_id": a.user_id if can_full else None, "event": a.event, "detail": detail,
                    "ts": a.ts.isoformat()})
    return out


# ---------- terraform ----------
class TfProposeIn(BaseModel):
    account_id: int
    workspace: str
    files: dict = {}
    mode: str = "apply"
    title: str = ""
    summary: str = ""


@router.post("/tf/propose")
def tf_propose(b: TfProposeIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = db.get(models.CloudAccount, b.account_id)
    if not a or a.org_id != u.org_id or a.status != "active":
        raise HTTPException(404, "account not found")
    contexts.require(db, u, "use_cloud", org=u.org_id)
    if not bindings.can_use(u, a):
        raise HTTPException(404, {"code": "account_not_usable", "message": "That cloud account is not available to you."})
    try:
        p = tfservice.propose(db, u, a, b.workspace, b.files, b.mode, b.title, b.summary)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return _plan(p)


@router.get("/tf/workspaces")
def tf_workspaces(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(models.TfWorkspace).filter_by(org_id=u.org_id).all()
    accounts = {account.id for account in bindings.usable_accounts(db, u)}
    return [{"id": w.id, "name": w.name, "account_id": w.account_id, "files": w.files,
             "has_state": bool(w.state_enc), "state_serial": w.state_serial} for w in rows
            if w.account_id in accounts and all(contexts.can_see_plan(db, u, p) for p in contexts.state_plans(db, w).yield_per(50))]
