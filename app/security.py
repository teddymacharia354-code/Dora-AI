import json
import time
import bcrypt
import jwt
from cryptography.fernet import Fernet
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from .config import settings
from .db import get_db
from . import models

bearer = HTTPBearer(auto_error=False)


def hash_password(p: str) -> str:
    return bcrypt.hashpw(p.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(p: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(p.encode()[:72], h.encode())
    except ValueError:
        return False


def create_token(user_id: int) -> str:
    return jwt.encode({"sub": str(user_id), "typ": "session", "exp": int(time.time()) + settings.token_ttl},
                      settings.jwt_secret, algorithm="HS256")


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                 db: Session = Depends(get_db)) -> models.User:
    # Structured codes so the browser can say "Your session has expired" instead of a raw message. An expired, invalid
    # or orphaned token is treated the same way: the user signs in again. WWW-Authenticate keeps the 401 standard.
    if not creds:
        raise _unauth("not_authenticated", "Please sign in to continue.")
    try:
        data = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"])
        if data.get("typ", "session") != "session":
            raise ValueError("not a session token")
        user = db.get(models.User, int(data["sub"]))
    except (jwt.PyJWTError, ValueError, KeyError, TypeError):
        raise _unauth("session_expired", "Your session has expired. Please sign in again.")
    if not user:
        raise _unauth("session_expired", "Your session has expired. Please sign in again.")
    return user


def _unauth(code: str, message: str) -> HTTPException:
    return HTTPException(401, {"code": code, "message": message}, headers={"WWW-Authenticate": "Bearer"})


def require_admin(user: models.User = Depends(current_user)) -> models.User:
    if user.role != "admin":
        raise HTTPException(403, {"code": "forbidden", "message": "Only a workspace admin can do that."})
    return user


def encrypt_json(obj: dict) -> str:
    return Fernet(settings.fernet_key.encode()).encrypt(json.dumps(obj).encode()).decode()


def decrypt_json(token: str) -> dict:
    return json.loads(Fernet(settings.fernet_key.encode()).decrypt(token.encode()))


def encrypt_bytes(b: bytes) -> str:
    return Fernet(settings.fernet_key.encode()).encrypt(b).decode()


def decrypt_bytes(t: str) -> bytes:
    return Fernet(settings.fernet_key.encode()).decrypt(t.encode())
