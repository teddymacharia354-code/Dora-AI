import json
import time
import bcrypt
import jwt
from cryptography.fernet import Fernet
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session, attributes as orm_attributes
from .config import settings
from .db import get_db
from . import models

bearer = HTTPBearer(auto_error=False)


def can_access_diagnostics(user):
    return bool(user.email_verified and user.email.casefold() in settings.diagnostics_emails)


def hash_password(p: str) -> str:
    return bcrypt.hashpw(p.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(p: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(p.encode()[:72], h.encode())
    except ValueError:
        return False


def create_token(user_id: int, org_id: int | None = None) -> str:
    issued_at = time.time()
    payload = {"sub": str(user_id), "typ": "session", "exp": int(issued_at) + settings.token_ttl,
               "issued_at": issued_at}
    if org_id:
        payload["org"] = int(org_id)  # the context this session entered; never trusted without a membership check
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                 db: Session = Depends(get_db)) -> models.User:
    # Structured codes so the browser can say "Your session has expired" instead of a raw message. An expired, invalid
    # or orphaned token is treated the same way: the user signs in again. WWW-Authenticate keeps the 401 standard.
    if not creds:
        raise _unauth("not_authenticated", "Please sign in to continue.")
    try:
        data = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"],
                          options={"require": ["exp", "sub"]})
        if data.get("typ", "session") != "session":
            raise ValueError("not a session token")
        user = db.get(models.User, int(data["sub"]))
    except (jwt.PyJWTError, ValueError, KeyError, TypeError):
        raise _unauth("session_expired", "Your session has expired. Please sign in again.")
    if not user:
        raise _unauth("session_expired", "Your session has expired. Please sign in again.")
    if user.sessions_revoked_at is not None:
        issued_at = data.get("issued_at")
        if type(issued_at) not in (int, float) or issued_at <= models.as_utc(user.sessions_revoked_at).timestamp():
            raise _unauth("session_expired", "Your session has expired. Please sign in again.")
    # The token can carry an organization context. It is honoured only for an active membership, and the value is
    # applied with set_committed_value so a later commit never persists the switch into the user's primary row.
    try:
        claim = int(data.get("org", user.org_id))
    except (TypeError, ValueError):
        raise _unauth("session_expired", "Your session has expired. Please sign in again.")
    org = db.get(models.Org, claim)
    member = db.query(models.Membership).filter_by(user_id=user.id, org_id=claim).first()
    if not org or org.deleted_at or (member and member.status != "active") or (not member and claim != user.org_id):
        raise _unauth("context_forbidden", "You no longer have access to that context. Please sign in again.")
    orm_attributes.set_committed_value(user, "org_id", org.id)
    if member:
        orm_attributes.set_committed_value(user, "role", member.role)
    return user


def _unauth(code: str, message: str) -> HTTPException:
    return HTTPException(401, {"code": code, "message": message}, headers={"WWW-Authenticate": "Bearer"})


def require_admin(user: models.User = Depends(current_user)) -> models.User:
    if user.role not in ("admin", "owner"):
        raise HTTPException(403, {"code": "forbidden", "message": "Only an admin or owner can do that."})
    return user


def require_verified(user: models.User = Depends(current_user),
                     db: Session = Depends(get_db)) -> models.User:
    """Email verification gate for actions that reach real cloud accounts (spec PART 1.A.3)."""
    if not user.email_verified:
        raise HTTPException(403, {"code": "email_not_verified",
                                  "message": "Please verify your email address to continue. You can resend the "
                                             "verification email from Account settings."})
    return user


def encrypt_json(obj: dict) -> str:
    return Fernet(settings.fernet_key.encode()).encrypt(json.dumps(obj).encode()).decode()


def decrypt_json(token: str) -> dict:
    return json.loads(Fernet(settings.fernet_key.encode()).decrypt(token.encode()))


def encrypt_bytes(b: bytes) -> str:
    return Fernet(settings.fernet_key.encode()).encrypt(b).decode()


def decrypt_bytes(t: str) -> bytes:
    return Fernet(settings.fernet_key.encode()).decrypt(t.encode())
