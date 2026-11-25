"""Scoped API tokens for automation (alert webhooks, cost imports, audit export, read-only dashboards).

Format: dora_pat_<8 hex prefix>_<43 char secret>. Only sha256(token) is stored. Tokens can never approve, reject or
execute plans: approvals require an interactive human session, by design (see docs/SECURITY.md).
"""
import hashlib
import secrets
from datetime import timedelta
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from . import models
from .db import get_db
from .security import bearer, current_user

SCOPES = {
    "read": "Read inventory, findings, costs, incidents and plan reviews",
    "alerts:write": "Send alerts to the incident webhook",
    "costs:write": "Import cost records",
    "audit:export": "Export and verify the audit log",
}
PREFIX = "dora_pat_"


def _hash(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def create(db, user, name: str, scopes: list[str], ttl_days: int | None = 90):
    bad = set(scopes) - set(SCOPES)
    if bad or not scopes:
        raise ValueError(f"unknown or empty scopes: {sorted(bad)}; allowed {sorted(SCOPES)}")
    name = (name or "").strip()
    if not 1 <= len(name) <= 80:
        raise ValueError("name must be 1-80 characters")
    if ttl_days is not None and not 1 <= ttl_days <= 365:
        raise ValueError("ttl_days must be 1-365 (tokens always expire)")
    prefix = secrets.token_hex(4)
    secret = f"{PREFIX}{prefix}_{secrets.token_urlsafe(32)}"
    t = models.ApiToken(org_id=user.org_id, user_id=user.id, name=name, prefix=prefix, token_hash=_hash(secret),
                        scopes=sorted(set(scopes)), expires=models.now() + timedelta(days=ttl_days or 90))
    db.add(t)
    db.flush()
    models.audit(db, user.org_id, user.id, "token.created", token_id=t.id, name=name, scopes=t.scopes, prefix=prefix)
    db.commit()
    return t, secret


def lookup(db, raw: str):
    if not raw or not raw.startswith(PREFIX):
        return None
    t = db.query(models.ApiToken).filter_by(token_hash=_hash(raw)).first()
    if not t or t.revoked:
        return None
    exp = t.expires
    if exp is not None:
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=models.now().tzinfo)
        if exp <= models.now():
            return None
    return t


class Principal:
    """Who is calling: a signed-in human (all of their role's rights) or a token (only its scopes)."""

    def __init__(self, user, token=None):
        self.user, self.token = user, token
        self.org_id = user.org_id

    def has(self, scope: str) -> bool:
        return self.token is None or scope in (self.token.scopes or [])

    @property
    def is_human(self) -> bool:
        return self.token is None


def principal(scope: str):
    def dep(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> Principal:
        raw = creds.credentials if creds else ""
        if raw.startswith(PREFIX):
            t = lookup(db, raw)
            if not t:
                raise HTTPException(401, {"code": "invalid_token", "message": "API token is invalid, expired or revoked."},
                                    headers={"WWW-Authenticate": "Bearer"})
            if scope not in (t.scopes or []):
                raise HTTPException(403, {"code": "insufficient_scope", "message": f"Token lacks scope {scope}."})
            u = db.get(models.User, t.user_id)
            if not u or u.org_id != t.org_id:
                raise HTTPException(401, {"code": "invalid_token", "message": "Token owner no longer exists."})
            t.last_used = models.now()
            db.commit()
            return Principal(u, t)
        return Principal(current_user(creds, db))
    return dep
