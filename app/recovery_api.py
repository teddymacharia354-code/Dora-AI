"""Password recovery for verified email/password accounts."""

from datetime import timedelta
import hashlib
import secrets

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import authcore, mailer, models
from .config import settings
from .db import get_db
from .security import hash_password

router = APIRouter(prefix="/api/auth/password-recovery")
REQUEST_LIMIT = authcore.RateLimiter(8, 60)
RESET_LIMIT = authcore.RateLimiter(12, 60)
LIFETIME = timedelta(minutes=20)
TOKEN_KIND = "password_reset"
Token = models.EmailToken
User = models.User


class RecoveryIn(BaseModel):
    email: str = Field(max_length=254)


class ResetIn(BaseModel):
    token: str = Field(min_length=32, max_length=80)
    password: str = Field(max_length=200)
    password_confirm: str = Field(max_length=200)


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _limit(limiter, request):
    if not limiter.hit(authcore.client_ip(request)):
        raise authcore.auth_error(429, "rate_limited")


def _eligible(user):
    return user and user.auth_provider == "email" and user.email_verified and user.deletion_requested_at is None


def _invalid():
    return HTTPException(400, "This reset link is invalid or expired. Request a new link.")


@router.post("/request", status_code=202)
def request_link(body: RecoveryIn, request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    _limit(REQUEST_LIMIT, request)
    if not mailer.configured():
        raise HTTPException(503, "Password recovery email is unavailable")
    email = authcore.normalize_email(body.email)
    user = db.scalar(select(User).where(User.email == email).with_for_update())
    # Both eligible and unknown addresses produce the same HTTP response.
    if _eligible(user):
        now = models.now()
        recent = db.scalar(select(Token.id).where(Token.user_id == user.id, Token.kind == TOKEN_KIND,
                                                   Token.used.is_(False),
                                                   Token.created >= now - timedelta(minutes=1)).limit(1))
        if recent is None:
            token = secrets.token_urlsafe(32)
            db.add(Token(user_id=user.id, kind=TOKEN_KIND, token_hash=_hash(token), expires=now + LIFETIME))
            db.commit()
            link = f"{settings.frontend_url.rstrip('/')}/#/reset={token}"
            background.add_task(mailer.send, email, "Reset your Dora password",
                                f"Reset your Dora password within 20 minutes: {link}\n\n"
                                "If you did not request a password reset, you can ignore this email.")
    return {"accepted": True}


@router.post("/reset")
def reset(body: ResetIn, request: Request, db: Session = Depends(get_db)):
    _limit(RESET_LIMIT, request)
    password = authcore.check_new_password(body.password, body.password_confirm, require_confirm=True)
    now = models.now()
    token = db.scalar(select(Token).filter_by(token_hash=_hash(body.token), kind=TOKEN_KIND, used=False))
    if token is None or models.as_utc(token.expires) <= now:
        raise _invalid()
    user = db.scalar(select(User).where(User.id == token.user_id).with_for_update())
    if not _eligible(user):
        raise _invalid()
    claimed = db.execute(update(Token).where(Token.id == token.id, Token.used.is_(False), Token.expires > now)
                         .values(used=True).execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise _invalid()
    user.password_hash = hash_password(password)
    user.sessions_revoked_at = models.now()
    revoke_links(db, user.id)
    models.audit(db, user.org_id, user.id, "account.password_recovered")
    db.commit()
    return {"ok": True}


def revoke_links(db, user_id):
    db.execute(update(Token).where(Token.user_id == user_id, Token.kind == TOKEN_KIND, Token.used.is_(False))
               .values(used=True).execution_options(synchronize_session=False))
