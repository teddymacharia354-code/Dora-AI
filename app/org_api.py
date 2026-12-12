"""Account, context and organization API (spec PART 1, 2, 11, 12, 13)."""
import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from math import ceil

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import inspect, or_, select, update
from sqlalchemy.orm import Session

from . import (authcore, catalogs, channels, contexts, mailer, models, secretscan, storage, terms)
from .config import settings
from .db import get_db
from .security import create_token, current_user, hash_password, verify_password
from .recovery_api import revoke_links

router = APIRouter(prefix="/api")
INVITE_TTL_DAYS = 7
VERIFY_TTL_HOURS = 48
VERIFY_COOLDOWN_SECONDS = 60
VERIFY_IP_LIMIT = authcore.RateLimiter(12, 60)
VERIFY_RESEND_IP_LIMIT = authcore.RateLimiter(6, 60)


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(dt):
    return dt.isoformat() if dt else None


def _org(db, user, org_id: int | None = None) -> models.Org:
    return contexts.context(db, user, org_id)


def _email_link(path: str, token: str) -> str:
    return f"{settings.frontend_url}/#{path}={token}"


# ---------------------------------------------------------------- verification

def _revoke_verifications(db: Session, user_id: int):
    db.execute(update(models.EmailToken).where(models.EmailToken.user_id == user_id,
               models.EmailToken.kind == "verify", models.EmailToken.used.is_(False)).values(used=True))


def issue_verification(db: Session, user: models.User) -> dict:
    """Issue under a lock on the existing user row, or in the new user's registration transaction."""
    email = user.email
    now = models.now()
    _revoke_verifications(db, user.id)
    token = secrets.token_urlsafe(32)
    db.add(models.EmailToken(user_id=user.id, kind="verify", token_hash=_h(token),
                             issued_email=email, expires=now + timedelta(hours=VERIFY_TTL_HOURS)))
    user.verify_sent_at = now
    db.commit()
    link = _email_link("/verify", token)
    result = mailer.send_verification(email, link)
    if result["sent"]:
        message = "Verification email sent. Check your inbox."
    elif result["configured"]:
        message = "We couldn't send the verification email. Try resending it in a minute."
    else:
        message = "Verification email is unavailable because email delivery isn't configured."
    out = {"sent": result["sent"], "configured": result["configured"], "error": result["error"],
           "expires_hours": VERIFY_TTL_HOURS, "message": message}
    if settings.dev_email_links and not settings.production and not result["sent"]:
        out["dev_link"] = link  # development only; never enabled on a public deployment
    return out


class VerifyIn(BaseModel):
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


def _verification_rate_limit(request: Request, limiter: authcore.RateLimiter):
    if not limiter.hit(authcore.client_ip(request)):
        raise HTTPException(429, {"code": "rate_limited", "message": "Too many attempts. Try again in a minute."},
                            headers={"Retry-After": "60"})


def _invalid_verification():
    return HTTPException(400, {"code": "verification_invalid",
                              "message": "This verification link is invalid or has expired. Request a new one."})


def _limit_verify(request: Request):
    _verification_rate_limit(request, VERIFY_IP_LIMIT)


def _limit_resend(request: Request):
    _verification_rate_limit(request, VERIFY_RESEND_IP_LIMIT)


@router.post("/auth/verify", dependencies=[Depends(_limit_verify)])
def verify_email(b: VerifyIn, db: Session = Depends(get_db)):
    digest = _h(b.token)
    tokens = models.EmailToken
    user_id = db.scalar(select(tokens.user_id).where(tokens.token_hash == digest, tokens.kind == "verify",
                                                     tokens.used.is_(False), tokens.expires > models.now()))
    if user_id is None:
        raise _invalid_verification()
    # Issuing, changing the address and redeeming all lock the user before touching token rows.
    user = db.scalar(select(models.User).where(models.User.id == user_id).with_for_update())
    if user is None or user.deletion_requested_at is not None:
        raise _invalid_verification()
    claimed = db.execute(update(tokens).where(tokens.user_id == user.id, tokens.kind == "verify",
                         tokens.token_hash == digest, tokens.issued_email == user.email,
                         tokens.used.is_(False), tokens.expires > models.now()).values(used=True))
    if claimed.rowcount != 1:
        raise _invalid_verification()
    _revoke_verifications(db, user.id)
    user.email_verified = True
    user.onboarding_step = "choose_context" if user.onboarding_step in ("verify", "signup") else user.onboarding_step
    models.audit(db, user.org_id, user.id, "account.email_verified")
    db.commit()
    return {"verified": True}


@router.post("/auth/resend-verification", dependencies=[Depends(_limit_resend)])
def resend_verification(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    now = models.now()
    cutoff = now - timedelta(seconds=VERIFY_COOLDOWN_SECONDS)
    # Claim the cooldown before issuing. The database rechecks the condition if another request holds the row.
    claim = db.execute(update(models.User).where(
        models.User.id == u.id, models.User.email_verified.is_(False), models.User.deletion_requested_at.is_(None),
        or_(models.User.verify_sent_at.is_(None), models.User.verify_sent_at <= cutoff),
    ).values(verify_sent_at=now).execution_options(synchronize_session=False))
    db.refresh(u, attribute_names=["email", "email_verified", "verify_sent_at", "deletion_requested_at"])
    if claim.rowcount == 1:
        return issue_verification(db, u)
    if u.deletion_requested_at is not None:
        raise HTTPException(403, {"code": "verification_unavailable", "message": "Email verification is unavailable."})
    if u.email_verified:
        return {"already_verified": True, "message": "Your email is already verified."}
    remaining = VERIFY_COOLDOWN_SECONDS - (models.now() - models.as_utc(u.verify_sent_at)).total_seconds()
    raise HTTPException(429, {"code": "rate_limited", "message": "Wait a minute before requesting another email."},
                        headers={"Retry-After": str(max(1, ceil(remaining)))})


# ---------------------------------------------------------------- contexts and onboarding

class TypeIn(BaseModel):
    account_type: str = Field(pattern="^(personal|organization)$")


@router.get("/contexts")
def get_contexts(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    rows = contexts.contexts(db, u)
    active = contexts.context(db, u, u.org_id)
    return {"contexts": rows, "active": {"org_id": active.id, "name": active.name, "is_personal": bool(active.is_personal),
                                         "role": contexts.role_of(db, u, active.id)},
            "account_type": u.account_type, "onboarding_step": u.onboarding_step,
            "email_verified": bool(u.email_verified), "terms_version": terms.TERMS_VERSION}


class SwitchIn(BaseModel):
    org_id: int


@router.post("/contexts/enter")
def enter_context(b: SwitchIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = contexts.context(db, u, b.org_id)
    role = contexts.role_of(db, u, org.id)
    models.audit(db, org.id, u.id, "context.entered", role=role)
    db.commit()
    return {"token": create_token(u.id, org.id),
            "context": {"org_id": org.id, "name": org.name, "is_personal": bool(org.is_personal), "role": role}}


@router.post("/onboarding/type")
def choose_type(b: TypeIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    u.account_type = b.account_type
    u.onboarding_step = "create_organization" if b.account_type == "organization" else "ready"
    models.audit(db, u.org_id, u.id, "account.type_chosen", account_type=b.account_type)
    db.commit()
    return {"account_type": u.account_type, "next": u.onboarding_step}


@router.post("/onboarding/complete")
def complete_onboarding(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    u.onboarding_step = "ready"
    db.commit()
    return {"onboarding_step": "ready"}


# ---------------------------------------------------------------- terms

terms_router = APIRouter(prefix="/api/terms")


@terms_router.get("")
def terms_doc():
    return {**terms.document(), "required": True}


@terms_router.get("/status")
def terms_status(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    last = terms.latest_acceptance(db, u)
    org_accept = terms.latest_acceptance(db, u, org_id=u.org_id, context_type="organization")
    return {"version": terms.TERMS_VERSION, "effective": terms.TERMS_EFFECTIVE,
            "accepted": terms.accepted(db, u, org_id=u.org_id, context_type=(
                "personal" if (db.get(models.Org, u.org_id) or u).is_personal else "organization")),
            "personal_accepted": terms.accepted(db, u, context_type="personal"),
            "organization_accepted": bool(org_accept),
            "last": None if not last else {"version": last.terms_version, "accepted_at": _iso(last.accepted_at),
                                           "event": last.event, "scope": last.scope},
            "needs_renewal": terms.needs_renewal(db, u, org_id=u.org_id)}


class AcceptIn(BaseModel):
    scope: str = Field(default="general", max_length=40)
    event: str = Field(default="signup", max_length=40)
    connection_id: int | None = None
    context_type: str | None = Field(default=None, pattern="^(personal|organization)$")


@terms_router.post("/accept")
def terms_accept(b: AcceptIn, request: Request, u: models.User = Depends(current_user),
                 db: Session = Depends(get_db)):
    org = db.get(models.Org, u.org_id)
    ctx_type = b.context_type or ("organization" if org and not org.is_personal else "personal")
    row = terms.record(db, u, org_id=u.org_id, context_type=ctx_type, event=b.event, scope=b.scope,
                       connection_id=b.connection_id, request=request)
    db.commit()
    return {"accepted": True, "acceptance_id": row.id, "version": row.terms_version, "accepted_at": _iso(row.accepted_at)}


@terms_router.get("/acceptances")
def terms_acceptances(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    rows = (db.query(models.TermsAcceptance).filter_by(user_id=u.id)
            .order_by(models.TermsAcceptance.id.desc()).limit(50).all())
    return [{"id": r.id, "version": r.terms_version, "event": r.event, "scope": r.scope,
             "context_type": r.context_type, "org_id": r.org_id, "connection_id": r.connection_id,
             "permission_config_hash": r.permission_config_hash, "accepted_at": _iso(r.accepted_at)} for r in rows]


# ---------------------------------------------------------------- profile and security

class ProfileIn(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    default_region: str | None = Field(default=None, max_length=40)


@router.get("/me/profile")
def profile(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = db.get(models.Org, u.org_id)
    last = terms.latest_acceptance(db, u)
    return {"id": u.id, "email": u.email, "name": u.name or "", "account_type": u.account_type,
            "email_verified": bool(u.email_verified), "auth_provider": u.auth_provider,
            "role": contexts.role_of(db, u, u.org_id), "context": {"org_id": org.id, "name": org.name,
                                                                   "is_personal": bool(org.is_personal)},
            "personal_org_id": u.personal_org_id, "default_region": u.default_region,
            "terms": None if not last else {"version": last.terms_version, "accepted_at": _iso(last.accepted_at)},
            "created": _iso(u.created), "deletion": deletion_state(u)}


@router.put("/me/profile")
def update_profile(b: ProfileIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    if b.name is not None:
        if not b.name.strip():
            raise HTTPException(422, {"code": "name_required", "message": "Enter your name."})
        u.name = b.name.strip()[:120]
    if b.default_region is not None:
        u.default_region = b.default_region.strip() or None
    models.audit(db, u.org_id, u.id, "account.profile_updated")
    db.commit()
    return {"ok": True}


class PasswordIn(BaseModel):
    current_password: str = ""
    password: str = ""
    password_confirm: str | None = None


@router.put("/me/password")
def change_password(b: PasswordIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(select(models.User.id).where(models.User.id == u.id).with_for_update())
    db.refresh(u, attribute_names=["password_hash", "auth_provider"])
    if u.auth_provider == "email" and not verify_password(b.current_password, u.password_hash):
        raise authcore.auth_error(403, "invalid_credentials", "Your current password is not correct.")
    p = authcore.check_new_password(b.password, b.password_confirm, require_confirm=True)
    u.password_hash = hash_password(p)
    revoke_links(db, u.id)
    models.audit(db, u.org_id, u.id, "account.password_changed")
    db.commit()
    return {"ok": True, "sessions": "Existing sessions remain valid until they expire."}


class EmailIn(BaseModel):
    email: str = ""
    password: str = ""


@router.put("/me/email")
def change_email(b: EmailIn, u: models.User = Depends(current_user),
                 db: Session = Depends(get_db)):
    db.execute(select(models.User.id).where(models.User.id == u.id).with_for_update())
    db.refresh(u, attribute_names=["password_hash", "auth_provider"])
    if u.auth_provider == "email" and not verify_password(b.password, u.password_hash):
        raise authcore.auth_error(403, "invalid_credentials", "Confirm your password to change your email.")
    email = authcore.normalize_email(b.email)
    if db.query(models.User).filter(models.User.email == email, models.User.id != u.id).first():
        raise authcore.auth_error(409, "account_exists", "That email is already used by another Dora account.")
    revoke_links(db, u.id)
    u.email, u.email_verified = email, False
    models.audit(db, u.org_id, u.id, "account.email_changed")
    return {"email": email, "verification": issue_verification(db, u)}


@router.get("/me/sessions")
def sessions(u: models.User = Depends(current_user)):
    return {"items": [], "note": "Dora uses short-lived bearer tokens; individual sessions are not stored server-side."}


@router.get("/files")
def files(conversation_id: int | None = None, u: models.User = Depends(current_user),
          db: Session = Depends(get_db)):
    q = db.query(models.Attachment).filter_by(org_id=u.org_id, user_id=u.id)
    if conversation_id:
        q = q.filter_by(conversation_id=conversation_id)
    rows = q.order_by(models.Attachment.id.desc()).limit(300).all()
    return {"items": [{"id": a.id, "name": a.name, "size": a.size, "status": a.status,
                      "is_text": bool(a.is_text), "conversation_id": a.conversation_id,
                      "created": _iso(a.created), "findings": a.findings or []} for a in rows],
            "storage": bool(settings.s3_bucket)}


@router.delete("/files/{aid}")
def delete_file(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = db.get(models.Attachment, aid)
    if not a or a.user_id != u.id or a.org_id != u.org_id:
        raise HTTPException(404, {"code": "file_not_found", "message": "That file was not found."})
    from . import storage
    if a.s3_key:
        storage.delete(a.s3_key)
    db.delete(a)
    models.audit(db, u.org_id, u.id, "file.deleted", name=a.name)
    db.commit()
    return {"ok": True}


@router.get("/invitations")
def my_invitations(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    rows = (db.query(models.Invitation).filter(models.Invitation.email == u.email,
                                               models.Invitation.status == "pending")
            .order_by(models.Invitation.id.desc()).all())
    out = []
    for inv in rows:
        org = db.get(models.Org, inv.org_id)
        if not org or org.deleted_at:
            continue
        out.append({"id": inv.id, "org": {"id": org.id, "name": org.name}, "role": inv.role,
                    "expires": _iso(inv.expires), "expired": models.as_utc(inv.expires) < models.now()})
    return {"items": out}


# ---------------------------------------------------------------- organizations

class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    slug: str = ""
    description: str = Field(default="", max_length=500)
    invites: list[dict] = Field(default_factory=list)
    accept_terms: bool = False
    providers: list[str] = Field(default_factory=list)


@router.post("/orgs")
def create_org(b: OrgIn, request: Request, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    contexts.ensure_personal_org(db, u)
    slug = contexts.slugify(b.slug or b.name)
    if b.slug and db.query(models.Org).filter_by(slug=slug).first():
        raise HTTPException(409, {"code": "slug_taken", "message": "That organization slug is already in use."})
    slug = contexts.unique_slug(db, b.slug or b.name)
    org = models.Org(name=b.name.strip()[:100], slug=slug, description=b.description.strip()[:500],
                     is_personal=False, owner_user_id=u.id)
    db.add(org)
    db.flush()
    db.add(models.Membership(user_id=u.id, org_id=org.id, role="owner", status="active"))
    workspace = models.Workspace(org_id=org.id, name="General", slug="general", created_by=u.id)
    db.add(workspace)
    db.flush()
    models.audit(db, org.id, u.id, "workspace.created", workspace_id=workspace.id, name=workspace.name)
    u.account_type = "organization"
    u.onboarding_step = "ready"
    models.audit(db, org.id, u.id, "org.created", name=org.name, slug=slug)
    if b.providers:
        allowed = [p for p in b.providers if p in catalogs.PROVIDER_INFO]
        if allowed:
            db.merge(models.Policy(org_id=org.id, workspace_id=None, key="allowed_providers",
                                   value={"value": allowed}, updated_by=u.id))
    if b.accept_terms:
        terms.record(db, u, org_id=org.id, context_type="organization", event="organization",
                     scope="general", request=request)
    db.commit()
    sent = []
    for inv in b.invites[:20]:
        email = str(inv.get("email") or "").strip().lower()
        role = str(inv.get("role") or "developer")
        if email:
            try:
                sent.append(invite_member(db, u, org, email, role, request))
            except HTTPException as e:
                sent.append({"email": email, "error": e.detail})
    return {"id": org.id, "name": org.name, "slug": org.slug, "role": "owner", "invitations": sent, "workspace_id": workspace.id,
            "token": create_token(u.id, org.id)}


@router.get("/orgs/{org_id}")
def org_get(org_id: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    ctxs = contexts.require(db, u, "view", org=org.id)
    owner = db.get(models.User, org.owner_user_id) if org.owner_user_id else None
    return {"id": org.id, "name": org.name, "slug": org.slug, "description": org.description,
            "is_personal": bool(org.is_personal), "owner": (owner.name or owner.email.split("@")[0]) if owner else None,
            "owner_user_id": org.owner_user_id, "created": _iso(org.created), "role": ctxs["role"],
            "effective": ctxs}


class OrgPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=500)


@router.patch("/orgs/{org_id}")
def org_patch(org_id: int, b: OrgPatch, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_settings", org=org.id)
    if b.name is not None:
        org.name = b.name.strip()[:100]
    if b.description is not None:
        org.description = b.description.strip()[:500]
    models.audit(db, org.id, u.id, "org.updated", name=org.name)
    db.commit()
    return {"ok": True, "name": org.name, "description": org.description}


@router.delete("/orgs/{org_id}")
def org_delete(org_id: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    if org.is_personal:
        raise HTTPException(422, {"code": "personal_context", "message": "The personal context is removed with your account."})
    contexts.require(db, u, "delete_org", org=org.id)
    org.deleted_at = models.now()
    models.audit(db, org.id, u.id, "org.deleted", soft=True)
    db.commit()
    return {"ok": True, "note": "The organization is closed. Its records are retained for audit and then removed."}


# ---------------------------------------------------------------- members and invitations

def invite_member(db: Session, user, org: models.Org, email: str, role: str, request: Request | None = None) -> dict:
    contexts.require(db, user, "manage_members", org=org.id)
    email = authcore.normalize_email(email)
    if role not in ("admin", "developer", "viewer"):
        raise HTTPException(422, {"code": "invalid_role", "message": "Choose admin, developer or viewer."})
    if db.query(models.Membership).join(models.User, models.User.id == models.Membership.user_id).filter(
            models.Membership.org_id == org.id, models.Membership.status == "active",
            models.User.email == email).first():
        raise HTTPException(409, {"code": "already_member", "message": f"{email} is already a member."})
    existing = (db.query(models.Invitation).filter_by(org_id=org.id, email=email, status="pending").first())
    token = secrets.token_urlsafe(32)
    if existing:
        existing.status = "revoked"
        db.flush()
    inv = models.Invitation(org_id=org.id, email=email, role=role, token_hash=_h(token),
                             invited_by=user.id, expires=models.now() + timedelta(days=INVITE_TTL_DAYS))
    db.add(inv)
    db.flush()
    link = _email_link("/invite", token)
    result = mailer.send_invitation(email, org.name, user.name or user.email, contexts.display_role(role), link)
    models.audit(db, org.id, user.id, "member.invited", email=email, role=role, invitation_id=inv.id)
    db.commit()
    out = {"id": inv.id, "email": email, "role": role, "status": "pending", "expires": _iso(inv.expires),
           "email_sent": result["sent"], "email_configured": result["configured"]}
    if settings.dev_email_links and not result["sent"]:
        out["dev_link"] = link
    return out


class InviteIn(BaseModel):
    email: str = ""
    role: str = "developer"


@router.post("/orgs/{org_id}/invitations")
def invite(org_id: int, b: InviteIn, request: Request, u: models.User = Depends(current_user),
           db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    return invite_member(db, u, org, b.email, b.role, request)


@router.get("/orgs/{org_id}/members")
def members(org_id: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "view", org=org.id)
    rows = (db.query(models.Membership, models.User).join(models.User, models.User.id == models.Membership.user_id)
            .filter(models.Membership.org_id == org.id, models.Membership.status == "active").all())
    can_manage = contexts.allows(db, u, "manage_members", org=org.id)
    return {"members": [{"user_id": usr.id, "name": usr.name or "", "email": usr.email,
                         "role": contexts.norm_role(m.role), "role_label": contexts.display_role(contexts.norm_role(m.role)),
                         "joined": _iso(m.created), "is_owner": contexts.norm_role(m.role) == "owner",
                         "email_verified": bool(usr.email_verified)} for m, usr in rows],
            "pending": invitation_rows(db, org.id, "pending") if can_manage else [],
            "can_manage": can_manage, "role": contexts.role_of(db, u, org.id)}


def invitation_rows(db: Session, org_id: int, status: str | None = None) -> list[dict]:
    now = models.now()
    q = db.query(models.Invitation).filter_by(org_id=org_id)
    if status:
        q = q.filter_by(status=status)
    rows = q.order_by(models.Invitation.id.desc()).limit(100).all()
    out = []
    for r in rows:
        st = r.status
        if st == "pending" and models.as_utc(r.expires) < now:
            st = "expired"
        out.append({"id": r.id, "email": r.email, "role": r.role, "status": st,
                    "invited_by": r.invited_by, "created": _iso(r.created), "expires": _iso(r.expires),
                    "accepted_at": _iso(r.accepted_at)})
    return out


@router.get("/orgs/{org_id}/invitations")
def invitations(org_id: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_members", org=org.id)
    return {"items": invitation_rows(db, org.id)}


def _invitation(db: Session, org_id: int, iid: int) -> models.Invitation:
    inv = db.get(models.Invitation, iid)
    if not inv or inv.org_id != org_id:
        raise HTTPException(404, {"code": "invitation_not_found", "message": "That invitation was not found."})
    return inv


@router.post("/orgs/{org_id}/invitations/{iid}/resend")
def resend_invitation(org_id: int, iid: int, request: Request, u: models.User = Depends(current_user),
                      db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_members", org=org.id)
    inv = _invitation(db, org.id, iid)
    if inv.status == "accepted":
        raise HTTPException(409, {"code": "already_accepted", "message": "That invitation was already accepted."})
    token = secrets.token_urlsafe(32)
    inv.token_hash, inv.status, inv.expires = _h(token), "pending", models.now() + timedelta(days=INVITE_TTL_DAYS)
    link = _email_link("/invite", token)
    result = mailer.send_invitation(inv.email, org.name, u.name or u.email, contexts.display_role(inv.role), link)
    models.audit(db, org.id, u.id, "member.invitation_resent", invitation_id=inv.id, email=inv.email)
    db.commit()
    out = {"ok": True, "email_sent": result["sent"], "email_configured": result["configured"]}
    if settings.dev_email_links and not result["sent"]:
        out["dev_link"] = link
    return out


@router.post("/orgs/{org_id}/invitations/{iid}/revoke")
def revoke_invitation(org_id: int, iid: int, u: models.User = Depends(current_user),
                      db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_members", org=org.id)
    inv = _invitation(db, org.id, iid)
    if inv.status != "pending":
        raise HTTPException(409, {"code": "not_pending", "message": f"That invitation is {inv.status}."})
    inv.status = "revoked"
    models.audit(db, org.id, u.id, "member.invitation_revoked", invitation_id=inv.id, email=inv.email)
    db.commit()
    return {"ok": True, "status": "revoked"}


@router.get("/invitations/{token}")
def invitation_preview(token: str, db: Session = Depends(get_db)):
    inv = db.query(models.Invitation).filter_by(token_hash=_h(token)).first()
    if not inv:
        raise HTTPException(404, {"code": "invitation_invalid", "message": "This invitation link is not valid."})
    org = db.get(models.Org, inv.org_id)
    expired = models.as_utc(inv.expires) < models.now()
    return {"org": org.name if org else "an organization", "role": inv.role, "status": inv.status,
            "expired": expired, "email_hint": re.sub(r"(^.).*(@.*$)", r"\1***\2", inv.email),
            "expires": _iso(inv.expires)}


class AcceptInviteIn(BaseModel):
    token: str


@router.post("/invitations/accept")
def accept_invitation(b: AcceptInviteIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    inv = db.query(models.Invitation).filter_by(token_hash=_h(b.token)).first()
    if not inv:
        raise HTTPException(404, {"code": "invitation_invalid", "message": "This invitation link is not valid."})
    if inv.status != "pending" or models.as_utc(inv.expires) < models.now():
        raise HTTPException(409, {"code": "invitation_expired",
                                  "message": "This invitation is no longer valid. Ask an admin to resend it."})
    if not u.email_verified:
        raise HTTPException(403, {"code": "email_not_verified",
                                  "message": "Verify your email address before joining an organization."})
    if u.email.strip().lower() != inv.email.strip().lower():
        raise HTTPException(403, {"code": "wrong_account",
                                  "message": "This invitation was sent to a different email address. Sign in with "
                                             "that address to accept it."})
    org = db.get(models.Org, inv.org_id)
    if not org or org.deleted_at:
        raise HTTPException(409, {"code": "org_unavailable", "message": "That organization is no longer available."})
    m = db.query(models.Membership).filter_by(user_id=u.id, org_id=org.id).first()
    if m and m.status == "active":
        raise HTTPException(409, {"code": "already_member", "message": "You already belong to this organization."})
    if m:
        m.role, m.status = inv.role, "active"
    else:
        db.add(models.Membership(user_id=u.id, org_id=org.id, role=inv.role, status="active"))
    inv.status, inv.accepted_by, inv.accepted_at = "accepted", u.id, models.now()
    models.audit(db, org.id, u.id, "member.joined", role=inv.role, invitation_id=inv.id)
    db.commit()
    return {"ok": True, "org": {"id": org.id, "name": org.name}, "role": inv.role,
            "token": create_token(u.id, org.id)}


class RoleIn(BaseModel):
    role: str


class OwnershipIn(BaseModel):
    user_id: int


def _lock_membership_org(db: Session, user: models.User, org_id: int) -> models.Org:
    _org(db, user, org_id)
    return db.query(models.Org).filter_by(id=org_id).populate_existing().with_for_update().one()


@router.patch("/orgs/{org_id}/members/{user_id}")
def change_role(org_id: int, user_id: int, b: RoleIn, u: models.User = Depends(current_user),
                db: Session = Depends(get_db)):
    org = _lock_membership_org(db, u, org_id)
    contexts.require(db, u, "manage_members", org=org.id)
    m = db.query(models.Membership).filter_by(org_id=org.id, user_id=user_id, status="active").first()
    if not m:
        raise HTTPException(404, {"code": "member_not_found", "message": "That member was not found."})
    if contexts.norm_role(m.role) == "owner":
        raise HTTPException(409, {"code": "owner_role", "message": "Ownership cannot be changed here."})
    role = b.role if b.role in ("admin", "developer", "viewer") else None
    if not role:
        raise HTTPException(422, {"code": "invalid_role", "message": "Choose admin, developer or viewer."})
    old, m.role = m.role, role
    models.audit(db, org.id, u.id, "member.role_changed", member=user_id, **{"from": old, "to": role})
    db.commit()
    return {"ok": True, "role": role}


@router.post("/orgs/{org_id}/ownership")
def transfer_ownership(org_id: int, b: OwnershipIn, u: models.User = Depends(current_user),
                       db: Session = Depends(get_db)):
    org = _lock_membership_org(db, u, org_id)
    if org.is_personal or org.deleted_at or org.owner_user_id != u.id:
        raise HTTPException(403, {"code": "owner_required", "message": "Only the current organization owner can transfer ownership."})
    if b.user_id == u.id:
        raise HTTPException(422, {"code": "invalid_owner", "message": "Choose another active administrator."})
    owner = db.query(models.Membership).filter_by(org_id=org_id, user_id=u.id, status="active", role="owner").first()
    successor = db.query(models.Membership).filter_by(
        org_id=org_id, user_id=b.user_id, status="active", role="admin"
    ).with_for_update().first()
    recipient = db.query(models.User).filter_by(id=b.user_id).populate_existing().with_for_update().first() if successor else None
    if not owner or not recipient or not recipient.email_verified or recipient.deletion_requested_at:
        raise HTTPException(409, {"code": "invalid_owner", "message": "Choose an active administrator with a verified email and no pending account deletion."})
    owner.role, successor.role, org.owner_user_id = "admin", "owner", recipient.id
    models.audit(db, org.id, u.id, "org.ownership_transferred", new_owner_id=recipient.id)
    db.commit()
    return {"ok": True, "owner_user_id": recipient.id}


@router.delete("/orgs/{org_id}/members/{user_id}")
def remove_member(org_id: int, user_id: int, u: models.User = Depends(current_user),
                  db: Session = Depends(get_db)):
    org = _lock_membership_org(db, u, org_id)
    contexts.require(db, u, "manage_members", org=org.id)
    m = db.query(models.Membership).filter_by(org_id=org.id, user_id=user_id).first()
    if not m:
        raise HTTPException(404, {"code": "member_not_found", "message": "That member was not found."})
    if contexts.norm_role(m.role) == "owner":
        raise HTTPException(409, {"code": "owner_role", "message": "The owner cannot be removed from the organization."})
    m.status = "removed"
    for wm in db.query(models.WorkspaceMember).filter_by(user_id=user_id).all():
        w = db.get(models.Workspace, wm.workspace_id)
        if w and w.org_id == org.id:
            db.delete(wm)
    models.audit(db, org.id, u.id, "member.removed", member=user_id)
    db.commit()
    return {"ok": True}


@router.post("/orgs/{org_id}/leave")
def leave_org(org_id: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _lock_membership_org(db, u, org_id)
    m = db.query(models.Membership).filter_by(org_id=org.id, user_id=u.id).first()
    if not m:
        raise HTTPException(404, {"code": "member_not_found", "message": "You are not a member."})
    if contexts.norm_role(m.role) == "owner":
        raise HTTPException(409, {"code": "owner_role", "message": "Transfer ownership before leaving."})
    m.status = "left"
    models.audit(db, org.id, u.id, "member.left")
    personal = contexts.ensure_personal_org(db, u)
    db.commit()
    return {"ok": True, "token": create_token(u.id, personal.id)}


# ---------------------------------------------------------------- account deletion
DELETION_DAYS = 30


def deletion_state(u: models.User) -> dict:
    if not u.deletion_requested_at:
        return {"requested": False, "due_at": None, "days": DELETION_DAYS}
    return {"requested": True, "requested_at": _iso(u.deletion_requested_at), "due_at": _iso(u.deletion_due_at),
            "cancellable": True, "days": DELETION_DAYS}


def _owns_shared_org(db: Session, user_id: int) -> bool:
    return db.query(models.Org.id).filter_by(
        owner_user_id=user_id, is_personal=False, deleted_at=None
    ).first() is not None


class DeleteIn(BaseModel):
    confirm: str = ""
    password: str = ""


@router.post("/me/delete")
def request_deletion(b: DeleteIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    if b.confirm.strip().upper() not in ("DELETE", u.email.upper()):
        raise HTTPException(422, {"code": "confirm_required",
                                  "message": "Type DELETE to confirm that you want to delete your account."})
    if u.auth_provider == "email" and not verify_password(b.password, u.password_hash):
        raise HTTPException(403, {"code": "invalid_credentials", "message": "Confirm your password."})
    db.query(models.User.id).filter_by(id=u.id).with_for_update().one()
    if _owns_shared_org(db, u.id):
        raise HTTPException(409, {"code": "owner_role", "message": "Transfer organization ownership before deleting your account."})
    if u.deletion_requested_at:
        return {"deletion": deletion_state(u)}
    u.deletion_requested_at = models.now()
    u.deletion_due_at = models.now() + timedelta(days=DELETION_DAYS)
    models.audit(db, u.org_id, u.id, "account.deletion_requested", due=_iso(u.deletion_due_at))
    db.commit()
    return {"deletion": deletion_state(u), "cloud_resources": "Your AWS, GCP and Azure resources are not deleted. "
                                                              "Deleting Dora does not delete cloud infrastructure."}


@router.post("/me/delete/cancel")
def cancel_deletion(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    if not u.deletion_requested_at:
        return {"deletion": deletion_state(u)}
    u.deletion_requested_at = u.deletion_due_at = None
    models.audit(db, u.org_id, u.id, "account.deletion_cancelled")
    db.commit()
    return {"deletion": deletion_state(u)}


@router.get("/me/deletion")
def get_deletion(u: models.User = Depends(current_user)):
    return {"deletion": deletion_state(u)}


def _purge_storage(keys):
    """Best effort: an unavailable bucket must never keep the database records alive. Keys are opaque."""
    for key in keys:
        if key:
            try:
                storage.delete(key)
            except Exception:
                pass


def _purge_user(db: Session, u: models.User) -> None:
    """Remove one person's data without touching shared organization infrastructure.

    Deleted: their chats and messages, files (rows and objects), plans and Terraform artifacts (saved plans,
    generated files, outputs), resources and memories they created, snapshots, memberships and tokens, and cloud
    credentials they connected. Kept, because it belongs to an organization: the organization itself, its members'
    content, and its audit trail - with this person's identity removed.
    """
    org_ids = [m.org_id for m in db.query(models.Membership).filter_by(user_id=u.id).all()]
    conv_ids = [c.id for c in db.query(models.Conversation).filter_by(user_id=u.id).all()]
    if conv_ids:
        db.query(models.Message).filter(models.Message.conversation_id.in_(conv_ids)).delete(synchronize_session=False)

    # Files: rows and the objects behind them.
    att_keys = [a.s3_key for a in db.query(models.Attachment).filter_by(user_id=u.id).all()]
    snap_keys = [s.s3_key for s in db.query(models.WorkspaceSnapshot).filter_by(user_id=u.id).all()]

    # Plans this person created: job rows and artifacts first, then the objects. A plan whose job is still running
    # or queued is left alone (deleting it under the worker would break execution); it is org data after deletion.
    busy = {j.plan_id for j in db.query(models.Job).filter(models.Job.status.in_(("queued", "running"))).all()}
    plan_ids = [p.id for p in db.query(models.Plan).filter_by(created_by=u.id).all() if p.id not in busy]
    object_keys = list(att_keys) + list(snap_keys)
    if plan_ids:
        for art in db.query(models.TfArtifact).filter(models.TfArtifact.plan_id.in_(plan_ids)).all():
            object_keys += [art.plan_key, art.gen_key]
            object_keys += [m.get("key") for m in (art.assets or {}).values() if isinstance(m, dict)]
        for plan in db.query(models.Plan).filter(models.Plan.id.in_(plan_ids)).all():
            if isinstance(plan.tf, dict):
                object_keys.append(plan.tf.get("outputs_key"))
        db.query(models.Job).filter(models.Job.plan_id.in_(plan_ids)).delete(synchronize_session=False)
        db.query(models.TfArtifact).filter(models.TfArtifact.plan_id.in_(plan_ids)).delete(synchronize_session=False)
        db.query(models.Plan).filter(models.Plan.id.in_(plan_ids)).delete(synchronize_session=False)

    for model in (models.Conversation, models.Attachment, models.Memory, models.Resource,
                  models.Membership, models.EmailToken, models.WorkspaceMember, models.TeamMember,
                  models.TermsAcceptance, models.WorkspaceSnapshot, models.ChannelLink,
                  models.ChannelLinkCode):
        db.query(model).filter(model.user_id == u.id).delete(synchronize_session=False)
    db.query(models.HybridTurnUsage).filter_by(user_id=u.id).delete(synchronize_session=False)
    db.query(models.Invitation).filter(models.Invitation.accepted_by == u.id).update(
        {"accepted_by": None, "email": "deleted-user"}, synchronize_session=False)
    db.query(models.Invitation).filter(models.Invitation.invited_by == u.id).update(
        {"invited_by": None}, synchronize_session=False)
    # The audit trail stays (organizations need it) but no longer identifies the person.
    db.query(models.Audit).filter(models.Audit.user_id == u.id).update({"user_id": None}, synchronize_session=False)

    # Personal contexts own their cloud connections; organization connections stay with the organization.
    for org_id in org_ids:
        org = db.get(models.Org, org_id)
        if org and org.is_personal:
            for acct in db.query(models.CloudAccount).filter_by(org_id=org.id).all():
                db.delete(acct)
            org.deleted_at = org.deleted_at or models.now()
    for acct in db.query(models.CloudAccount).filter_by(org_id=u.org_id, owner_user_id=u.id).all():
        # A connection the organization still uses is kept, now owned by the organization rather than the person.
        acct.owner_user_id, acct.shared = None, True

    u.email = f"deleted-{u.id}-{secrets.token_hex(4)}@deleted.invalid"
    u.name, u.password_hash = None, hash_password(secrets.token_urlsafe(24))
    u.default_account_id = u.default_region = None
    u.deletion_requested_at = u.deletion_due_at = None
    u.auth_provider = "deleted"
    models.audit(db, u.org_id, None, "account.deleted", deleted_user_id=u.id)
    db.commit()
    _purge_storage(object_keys)


def purge_due(db: Session) -> int:
    """Worker job: permanently remove accounts whose deletion period ended. Cloud infrastructure is untouched."""
    due = (db.query(models.User).filter(models.User.deletion_due_at.isnot(None),
                                       models.User.deletion_due_at <= models.now()).all())
    count = 0
    for u in due:
        try:
            db.query(models.User.id).filter_by(id=u.id).with_for_update().one()
            db.refresh(u)
            if u.deletion_due_at is None or models.as_utc(u.deletion_due_at) > models.now() or _owns_shared_org(db, u.id):
                db.rollback()
                continue
            _purge_user(db, u)
            count += 1
        except Exception as e:  # one broken account must not stop or roll back the others
            db.rollback()
            print(f"[worker] deletion failed for user {u.id}: {type(e).__name__}: {e}", flush=True)
    return count


# ---------------------------------------------------------------- teams

class TeamIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)


def _team(db, org, tid) -> models.Team:
    t = db.get(models.Team, tid)
    if not t or t.org_id != org.id:
        raise HTTPException(404, {"code": "team_not_found", "message": "That team was not found."})
    return t


@router.get("/orgs/{org_id}/teams")
def teams(org_id: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "view", org=org.id)
    out = []
    for t in db.query(models.Team).filter_by(org_id=org.id).order_by(models.Team.name).all():
        ms = (db.query(models.TeamMember, models.User).join(models.User, models.User.id == models.TeamMember.user_id)
              .filter(models.TeamMember.team_id == t.id).all())
        out.append({"id": t.id, "name": t.name, "description": t.description, "created": _iso(t.created),
                    "members": [{"user_id": usr.id, "name": usr.name or "", "email": usr.email} for _, usr in ms]})
    return {"items": out, "can_manage": contexts.allows(db, u, "manage_teams", org=org.id)}


@router.post("/orgs/{org_id}/teams")
def create_team(org_id: int, b: TeamIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_teams", org=org.id)
    t = models.Team(org_id=org.id, name=b.name.strip()[:80], description=b.description.strip()[:300])
    db.add(t)
    db.flush()
    models.audit(db, org.id, u.id, "team.created", team_id=t.id, name=t.name)
    db.commit()
    return {"id": t.id, "name": t.name, "description": t.description, "members": []}


@router.patch("/orgs/{org_id}/teams/{tid}")
def update_team(org_id: int, tid: int, b: TeamIn, u: models.User = Depends(current_user),
                db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_teams", org=org.id)
    t = _team(db, org, tid)
    t.name, t.description = b.name.strip()[:80], b.description.strip()[:300]
    models.audit(db, org.id, u.id, "team.updated", team_id=t.id, name=t.name)
    db.commit()
    return {"ok": True}


@router.delete("/orgs/{org_id}/teams/{tid}")
def delete_team(org_id: int, tid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_teams", org=org.id)
    t = _team(db, org, tid)
    db.query(models.TeamMember).filter_by(team_id=t.id).delete(synchronize_session=False)
    db.delete(t)
    models.audit(db, org.id, u.id, "team.deleted", team_id=tid, name=t.name)
    db.commit()
    return {"ok": True}


class MemberIdIn(BaseModel):
    user_id: int


@router.post("/orgs/{org_id}/teams/{tid}/members")
def add_team_member(org_id: int, tid: int, b: MemberIdIn, u: models.User = Depends(current_user),
                    db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_teams", org=org.id)
    t = _team(db, org, tid)
    m = db.query(models.Membership).filter_by(org_id=org.id, user_id=b.user_id, status="active").first()
    if not m:
        raise HTTPException(404, {"code": "member_not_found", "message": "That person is not a member of this organization."})
    if not db.query(models.TeamMember).filter_by(team_id=t.id, user_id=b.user_id).first():
        db.add(models.TeamMember(team_id=t.id, user_id=b.user_id))
    models.audit(db, org.id, u.id, "team.member_added", team_id=t.id, member=b.user_id)
    db.commit()
    return {"ok": True}


@router.delete("/orgs/{org_id}/teams/{tid}/members/{user_id}")
def remove_team_member(org_id: int, tid: int, user_id: int, u: models.User = Depends(current_user),
                       db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_teams", org=org.id)
    t = _team(db, org, tid)
    db.query(models.TeamMember).filter_by(team_id=t.id, user_id=user_id).delete(synchronize_session=False)
    models.audit(db, org.id, u.id, "team.member_removed", team_id=t.id, member=user_id)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- workspaces

class WorkspaceIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)
    is_production: bool = False
    member_ids: list[int] = Field(default_factory=list)


@router.get("/orgs/{org_id}/workspaces")
def workspaces(org_id: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "view", org=org.id)
    out = []
    for w in db.query(models.Workspace).filter_by(org_id=org.id).order_by(models.Workspace.name).all():
        if not contexts.can_see_workspace(db, u, w):
            continue
        members = (db.query(models.WorkspaceMember, models.User)
                   .join(models.User, models.User.id == models.WorkspaceMember.user_id)
                   .filter(models.WorkspaceMember.workspace_id == w.id).all())
        out.append({"id": w.id, "name": w.name, "slug": w.slug, "description": w.description,
                    "is_production": bool(w.is_production), "created": _iso(w.created),
                    "members": [{"user_id": usr.id, "name": usr.name or "", "email": usr.email,
                                 "role": m.role} for m, usr in members],
                    "chats": db.query(models.Conversation).filter_by(workspace_id=w.id, user_id=u.id).count(),
                    "connections": db.query(models.CloudAccount).filter_by(workspace_id=w.id, status="active").count()})
    return {"items": out}


@router.post("/orgs/{org_id}/workspaces")
def create_workspace(org_id: int, b: WorkspaceIn, u: models.User = Depends(current_user),
                     db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_workspaces", org=org.id)
    base = contexts.slugify(b.name)
    slug, n = base, 2
    while db.query(models.Workspace).filter_by(org_id=org.id, slug=slug).first():
        slug, n = f"{base[:55]}-{n}", n + 1
    w = models.Workspace(org_id=org.id, name=b.name.strip()[:80], slug=slug,
                         description=b.description.strip()[:300], is_production=bool(b.is_production),
                         created_by=u.id)
    db.add(w)
    db.flush()
    for uid in list(dict.fromkeys([u.id] + list(b.member_ids)))[:100]:
        if db.query(models.Membership).filter_by(org_id=org.id, user_id=uid, status="active").first():
            db.add(models.WorkspaceMember(workspace_id=w.id, user_id=uid, role="lead" if uid == u.id else "developer"))
    models.audit(db, org.id, u.id, "workspace.created", workspace_id=w.id, name=w.name,
                 production=bool(w.is_production))
    db.commit()
    return {"id": w.id, "name": w.name, "slug": w.slug, "is_production": bool(w.is_production)}


class WorkspacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    is_production: bool | None = None


@router.patch("/orgs/{org_id}/workspaces/{wid}")
def patch_workspace(org_id: int, wid: int, b: WorkspacePatch, u: models.User = Depends(current_user),
                    db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_workspaces", org=org.id)
    w = contexts.workspace(db, u, wid, org=org.id)
    if b.name is not None:
        w.name = b.name.strip()[:80]
    if b.description is not None:
        w.description = b.description.strip()[:300]
    if b.is_production is not None:
        w.is_production = bool(b.is_production)
    models.audit(db, org.id, u.id, "workspace.updated", workspace_id=w.id)
    db.commit()
    return {"ok": True}


@router.delete("/orgs/{org_id}/workspaces/{wid}")
def delete_workspace(org_id: int, wid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_workspaces", org=org.id)
    w = contexts.workspace(db, u, wid, org=org.id)
    if w.is_production:
        raise HTTPException(409, {"code": "production_workspace",
                                  "message": "A production workspace cannot be deleted while it is marked as production."})
    if inspect(db.connection()).has_table("engineering_projects") and db.query(models.EngineeringProject.id).filter_by(
        org_id=org.id, workspace_id=w.id
    ).first():
        raise HTTPException(409, "This workspace has engineering projects that must be retained.")
    if inspect(db.connection()).has_table("knowledge_items") and db.query(models.KnowledgeItem.id).filter_by(
        org_id=org.id, workspace_id=w.id
    ).first():
        raise HTTPException(409, "This workspace has library items that must be retained.")
    db.query(models.WorkspaceMember).filter_by(workspace_id=w.id).delete(synchronize_session=False)
    db.delete(w)
    models.audit(db, org.id, u.id, "workspace.deleted", workspace_id=wid, name=w.name)
    db.commit()
    return {"ok": True}


class WorkspaceMemberIn(BaseModel):
    user_id: int
    role: str = "developer"


@router.post("/orgs/{org_id}/workspaces/{wid}/members")
def add_workspace_member(org_id: int, wid: int, b: WorkspaceMemberIn, u: models.User = Depends(current_user),
                         db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_workspaces", org=org.id)
    w = contexts.workspace(db, u, wid, org=org.id)
    if not db.query(models.Membership).filter_by(org_id=org.id, user_id=b.user_id, status="active").first():
        raise HTTPException(404, {"code": "member_not_found", "message": "That person is not a member."})
    m = db.query(models.WorkspaceMember).filter_by(workspace_id=w.id, user_id=b.user_id).first()
    role = b.role if b.role in ("lead", "developer", "viewer") else "developer"
    if m:
        m.role = role
    else:
        db.add(models.WorkspaceMember(workspace_id=w.id, user_id=b.user_id, role=role))
    models.audit(db, org.id, u.id, "workspace.member_added", workspace_id=w.id, member=b.user_id, role=role)
    db.commit()
    return {"ok": True}


@router.delete("/orgs/{org_id}/workspaces/{wid}/members/{user_id}")
def remove_workspace_member(org_id: int, wid: int, user_id: int, u: models.User = Depends(current_user),
                            db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_workspaces", org=org.id)
    w = contexts.workspace(db, u, wid, org=org.id)
    db.query(models.WorkspaceMember).filter_by(workspace_id=w.id, user_id=user_id).delete(synchronize_session=False)
    models.audit(db, org.id, u.id, "workspace.member_removed", workspace_id=w.id, member=user_id)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- policies and effective permissions

@router.get("/orgs/{org_id}/policies")
def get_policies(org_id: int, workspace_id: int | None = None, u: models.User = Depends(current_user),
                 db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "view", org=org.id)
    if workspace_id:
        contexts.workspace(db, u, workspace_id, org=org.id)
    merged = contexts.policies(db, org.id, workspace_id)
    rows = db.query(models.Policy).filter_by(org_id=org.id, workspace_id=workspace_id).all()
    overridden = {r.key: r.value.get("value") for r in rows if isinstance(r.value, dict)}
    return {"workspace_id": workspace_id, "values": merged, "overridden": overridden,
            "defaults": contexts.POLICY_DEFAULTS, "labels": {k: {"label": v[0], "type": v[1], "hint": v[2]}
                                                              for k, v in contexts.POLICY_LABELS.items()},
            "can_edit": "manage_policies" in contexts.require(db, u, "view", org=org.id)["permissions"]}


class PolicyIn(BaseModel):
    key: str
    value: object = None
    workspace_id: int | None = None


@router.put("/orgs/{org_id}/policies")
def set_policy(org_id: int, b: PolicyIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "manage_policies", org=org.id)
    if b.key not in contexts.POLICY_DEFAULTS:
        raise HTTPException(422, {"code": "unknown_policy", "message": "Unknown organization policy."})
    value = b.value
    expected = contexts.POLICY_LABELS[b.key][1]
    if expected == "boolean" and not isinstance(value, bool):
        raise HTTPException(422, {"code": "invalid_value", "message": "That policy needs true or false."})
    if expected.startswith("choice:") and value not in expected.split(":", 1)[1].split(","):
        raise HTTPException(422, {"code": "invalid_value", "message": "Choose one of the allowed values."})
    if expected.startswith("list:"):
        allowed = expected.split(":", 1)[1].split(",")
        if not isinstance(value, list) or any(v not in allowed for v in value) or not value:
            raise HTTPException(422, {"code": "invalid_value", "message": "Choose at least one allowed value."})
    if expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise HTTPException(422, {"code": "invalid_value", "message": "That policy needs a number of 0 or more."})
    if expected == "csv":
        if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() or len(v) > 80 for v in value):
            raise HTTPException(422, {"code": "invalid_value", "message": "Give a list of short text values."})
    if expected == "json":
        if not isinstance(value, dict) or len(str(value)) > 2000:
            raise HTTPException(422, {"code": "invalid_value", "message": "That policy needs a JSON object."})
    if b.workspace_id:
        contexts.workspace(db, u, b.workspace_id, org=org.id)
    row = db.query(models.Policy).filter_by(org_id=org.id, workspace_id=b.workspace_id, key=b.key).first()
    if row:
        row.value, row.updated_by, row.updated = {"value": value}, u.id, models.now()
    else:
        db.add(models.Policy(org_id=org.id, workspace_id=b.workspace_id, key=b.key, value={"value": value},
                             updated_by=u.id))
    models.audit(db, org.id, u.id, "policy.updated", key=b.key, value=value, workspace_id=b.workspace_id)
    db.commit()
    return {"ok": True, "values": contexts.policies(db, org.id, b.workspace_id)}


@router.get("/orgs/{org_id}/effective")
def effective_perms(org_id: int, workspace_id: int | None = None, user_id: int | None = None,
                    u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "view", org=org.id)
    target = u
    if user_id and user_id != u.id:
        contexts.require(db, u, "manage_members", org=org.id)
        target = db.query(models.User).join(models.Membership, models.Membership.user_id == models.User.id).filter(
            models.User.id == user_id, models.Membership.org_id == org.id, models.Membership.status == "active"
        ).first()
        if not target:
            raise HTTPException(404, {"code": "member_not_found", "message": "That member was not found."})
    if workspace_id:
        workspace = contexts.workspace(db, u, workspace_id, org=org.id)
        if not contexts.can_see_workspace(db, target, workspace):
            raise HTTPException(403, {"code": "workspace_forbidden", "message": "This member has no access to that workspace."})
    return contexts.effective(db, target, org.id, workspace_id)


# ---------------------------------------------------------------- overview, billing, audit

@router.get("/orgs/{org_id}/overview")
def overview(org_id: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "view", org=org.id)
    member_count = db.query(models.Membership).filter_by(org_id=org.id, status="active").count()
    pending_invites = len([i for i in invitation_rows(db, org.id) if i["status"] == "pending"])
    workspaces = db.query(models.Workspace).filter_by(org_id=org.id).count()
    accounts = db.query(models.CloudAccount).filter_by(org_id=org.id, status="active").count()
    teams_n = db.query(models.Team).filter_by(org_id=org.id).count()
    pending_plans = db.query(models.Plan).filter_by(org_id=org.id, status="proposed").count()
    recent = (db.query(models.Audit).filter_by(org_id=org.id).order_by(models.Audit.id.desc()).limit(8).all())
    return {"org": {"id": org.id, "name": org.name, "slug": org.slug, "description": org.description,
                     "is_personal": bool(org.is_personal)}, "role": contexts.role_of(db, u, org.id),
            "counts": {"members": member_count, "pending_invitations": pending_invites, "teams": teams_n,
                       "workspaces": workspaces, "connections": accounts, "pending_approvals": pending_plans},
            "empty": {"members": member_count <= 1, "workspaces": workspaces == 0, "connections": accounts == 0,
                      "teams": teams_n == 0, "activity": len(recent) == 0},
            "recent_activity": [{"id": a.id, "event": a.event, "ts": _iso(a.ts)} for a in recent],
            "billing_status": "No paid plan is configured. Dora is free while there is no billing integration."}


@router.get("/orgs/{org_id}/billing")
def billing(org_id: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    contexts.require(db, u, "view", org=org.id)
    plans = db.query(models.Plan).filter_by(org_id=org.id).count()
    return {"configured": False, "plan": "Free (no billing integration)", "status": "active",
            "billing_cycle": None, "payment_methods": [], "invoices": [], "billing_history": [],
            "usage": {"members": db.query(models.Membership).filter_by(org_id=org.id, status="active").count(),
                      "workspaces": db.query(models.Workspace).filter_by(org_id=org.id).count(),
                      "plans": plans,
                      "connections": db.query(models.CloudAccount).filter_by(org_id=org.id, status="active").count()},
            "note": "Dora billing is separate from AWS, Google Cloud and Azure charges. No invoices or payments are "
                    "shown because this deployment has no billing integration."}

SENSITIVE_DETAIL_KEYS = {"policies", "hash", "role_arn", "policy", "credential", "secret", "token", "permission_config_hash"}


@router.get("/orgs/{org_id}/audit")
def audit_log(org_id: int, limit: int = 100, event: str = "", u: models.User = Depends(current_user),
              db: Session = Depends(get_db)):
    org = _org(db, u, org_id)
    e = contexts.require(db, u, "view", org=org.id)
    can_full = "view_audit" in e["permissions"]
    q = db.query(models.Audit).filter_by(org_id=org.id)
    if event:
        q = q.filter(models.Audit.event.like(event.replace("%", "") + "%"))
    rows = q.order_by(models.Audit.id.desc()).limit(min(max(1, limit), 300)).all()
    users = {x.id: (x.name or x.email.split("@")[0]) for x in db.query(models.User).filter(
        models.User.id.in_({r.user_id for r in rows if r.user_id})).all()}
    out = []
    for r in rows:
        detail = dict(r.detail or {})
        if not can_full:
            detail = {k: v for k, v in detail.items() if k not in SENSITIVE_DETAIL_KEYS}
        out.append({"id": r.id, "event": r.event, "actor": users.get(r.user_id, "system" if not r.user_id else "former member"),
                    "user_id": r.user_id if can_full else None, "detail": detail, "ts": _iso(r.ts),
                    "outcome": detail.get("outcome", "recorded")})
    return {"items": out, "full_detail": can_full}


# ---------------------------------------------------------------- integrations

INTEGRATIONS = {
    "github": {"label": "GitHub", "description": "Review pull requests and plan changes from repositories you authorize.",
                "configured": lambda: bool(settings.github_client_id and settings.github_client_secret), "channel": None},
    "telegram": {"label": "Telegram", "description": "Get plan ready and result notifications, and run plan commands.",
                  "configured": lambda: bool(settings.telegram_bot_token), "channel": "telegram"},
    "whatsapp": {"label": "WhatsApp", "description": "Notifications and plan commands through the WhatsApp Cloud API.",
                  "configured": lambda: bool(settings.whatsapp_token and settings.whatsapp_phone_number_id), "channel": "whatsapp"},
    "slack": {"label": "Slack", "description": "Direct-message plan notifications and commands in your workspace.",
               "configured": lambda: bool(settings.slack_bot_token and settings.slack_signing_secret), "channel": "slack"},
}


@router.get("/integrations")
def integrations(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    links = {l.channel: l for l in db.query(models.ChannelLink).filter_by(user_id=u.id).all()}
    rows = {r.provider: r for r in db.query(models.Integration).filter_by(user_id=u.id).all()}
    out = []
    for key, spec in INTEGRATIONS.items():
        row = rows.get(key)
        link = links.get(spec["channel"]) if spec["channel"] else None
        if not spec["configured"]():
            state = "not_configured"
        elif row and row.status == "connected" or link:
            state = "connected"
        else:
            state = "not_connected"
        out.append({"id": key, "label": spec["label"], "description": spec["description"], "state": state,
                    "connected_at": _iso(link.created if link else (row.connected_at if row else None)),
                    "account": (row.external_account if row else "") or ("linked" if link else ""),
                    "actions": (["connect", "disconnect"] if state == "connected" else
                                (["connect"] if state in ("not_connected", "not_configured") else [])),
                    "note": None if spec["configured"]() else "Not configured on this server. The administrator must set its credentials."})
    return {"items": out}


class IntegrationIn(BaseModel):
    external_account: str = Field(default="", max_length=200)


@router.post("/integrations/{provider}/connect")
def integration_connect(provider: str, b: IntegrationIn, u: models.User = Depends(current_user),
                        db: Session = Depends(get_db)):
    spec = INTEGRATIONS.get(provider)
    if not spec:
        raise HTTPException(404, {"code": "unknown_integration", "message": "Unknown integration."})
    if not spec["configured"]():
        raise HTTPException(409, {"code": "integration_not_configured",
                                  "message": f"{spec['label']} is not configured on this server. The administrator "
                                             "must set its credentials first."})
    if provider == "github":
        row = db.query(models.Integration).filter_by(user_id=u.id, provider="github").first() or \
            models.Integration(org_id=u.org_id, user_id=u.id, provider="github")
        row.status, row.external_account, row.connected_at = "connected", b.external_account.strip(), models.now()
        db.add(row)
        models.audit(db, u.org_id, u.id, "integration.connected", provider=provider)
        db.commit()
        return {"state": "connected", "provider": provider,
                "note": "GitHub sign-in is already configured; repository access follows the scopes the GitHub app "
                        "was granted and is enforced when Dora uses it."}
    token = secrets.token_urlsafe(6).upper()[:8]
    db.add(models.ChannelLinkCode(user_id=u.id, code_hash=_h(token), expires=models.now() + timedelta(minutes=10)))
    models.audit(db, u.org_id, u.id, "integration.link_code", provider=provider)
    db.commit()
    return {"state": "pending_link", "provider": provider, "code": token, "expires_minutes": 10,
            "instructions": f"Send `link {token}` to the Dora {spec['label']} account within 10 minutes."}


@router.delete("/integrations/{provider}")
def integration_disconnect(provider: str, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    spec = INTEGRATIONS.get(provider)
    if not spec:
        raise HTTPException(404, {"code": "unknown_integration", "message": "Unknown integration."})
    row = db.query(models.Integration).filter_by(user_id=u.id, provider=provider).first()
    if row:
        row.status, row.connected_at = "disconnected", None
    if spec["channel"]:
        db.query(models.ChannelLink).filter_by(user_id=u.id, channel=spec["channel"]).delete(synchronize_session=False)
    models.audit(db, u.org_id, u.id, "integration.disconnected", provider=provider)
    db.commit()
    return {"ok": True, "state": "not_connected"}
