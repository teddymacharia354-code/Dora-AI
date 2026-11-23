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
    return jwt.encode({"sub": str(user_id), "exp": int(time.time()) + settings.token_ttl},
                      settings.jwt_secret, algorithm="HS256")


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                 db: Session = Depends(get_db)) -> models.User:
    if not creds:
        raise HTTPException(401, "Not authenticated")
    try:
        data = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"])
        user = db.get(models.User, int(data["sub"]))
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "Invalid or expired token")
    if not user:
        raise HTTPException(401, "Unknown user")
    return user


def require_admin(user: models.User = Depends(current_user)) -> models.User:
    if user.role != "admin":
        raise HTTPException(403, "Admin role required")
    return user


def encrypt_json(obj: dict) -> str:
    return Fernet(settings.fernet_key.encode()).encrypt(json.dumps(obj).encode()).decode()


def decrypt_json(token: str) -> dict:
    return json.loads(Fernet(settings.fernet_key.encode()).decrypt(token.encode()))


def encrypt_bytes(b: bytes) -> str:
    return Fernet(settings.fernet_key.encode()).encrypt(b).decode()


def decrypt_bytes(t: str) -> bytes:
    return Fernet(settings.fernet_key.encode()).decrypt(t.encode())
