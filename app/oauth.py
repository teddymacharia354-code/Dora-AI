"""Google / GitHub sign-in. Buttons appear only when the provider is configured (see /api/auth/providers).
Email + password login is unchanged. A signed, short-lived `state` plus a matching cookie prevents login CSRF."""
import secrets
import time
from urllib.parse import urlencode
import jwt
import requests
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from . import models
from .config import settings
from .db import get_db
from .security import create_token, hash_password

router = APIRouter(prefix="/api/auth")
_TIMEOUT = 15


def _cfg(provider: str):
    if provider == "google" and settings.google_client_id and settings.google_client_secret:
        return settings.google_client_id, settings.google_client_secret
    if provider == "github" and settings.github_client_id and settings.github_client_secret:
        return settings.github_client_id, settings.github_client_secret
    return None


def _redirect_uri(provider):
    return f"{settings.public_url}/api/auth/{provider}/callback"


@router.get("/providers")
def providers():
    return {"google": bool(_cfg("google")), "github": bool(_cfg("github")), "email": True}


@router.get("/{provider}/start")
def start(provider: str):
    if provider not in ("google", "github") or not _cfg(provider):
        raise HTTPException(404, f"{provider} sign-in is not configured")
    cid, _ = _cfg(provider)
    nonce = secrets.token_urlsafe(16)
    state = jwt.encode({"p": provider, "n": nonce, "exp": int(time.time()) + 600}, settings.jwt_secret, algorithm="HS256")
    if provider == "google":
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": cid, "redirect_uri": _redirect_uri(provider), "response_type": "code",
            "scope": "openid email profile", "state": state, "prompt": "select_account"})
    else:
        url = "https://github.com/login/oauth/authorize?" + urlencode({
            "client_id": cid, "redirect_uri": _redirect_uri(provider), "scope": "read:user user:email", "state": state})
    r = RedirectResponse(url)
    r.set_cookie("dora_oauth", nonce, max_age=600, httponly=True, samesite="lax", secure=settings.public_url.startswith("https"))
    return r


def _google_identity(code):
    cid, sec = _cfg("google")
    t = requests.post("https://oauth2.googleapis.com/token", data={
        "code": code, "client_id": cid, "client_secret": sec, "redirect_uri": _redirect_uri("google"),
        "grant_type": "authorization_code"}, timeout=_TIMEOUT).json()
    if "access_token" not in t:
        raise ValueError("Google did not accept the sign-in")
    i = requests.get("https://openidconnect.googleapis.com/v1/userinfo",
                     headers={"Authorization": f"Bearer {t['access_token']}"}, timeout=_TIMEOUT).json()
    if not i.get("email") or not i.get("email_verified"):
        raise ValueError("Your Google email is not verified")
    return i["email"].lower(), i.get("name") or ""


def _github_identity(code):
    cid, sec = _cfg("github")
    t = requests.post("https://github.com/login/oauth/access_token", headers={"Accept": "application/json"}, data={
        "code": code, "client_id": cid, "client_secret": sec, "redirect_uri": _redirect_uri("github")}, timeout=_TIMEOUT).json()
    if "access_token" not in t:
        raise ValueError("GitHub did not accept the sign-in")
    h = {"Authorization": f"Bearer {t['access_token']}", "Accept": "application/vnd.github+json"}
    me = requests.get("https://api.github.com/user", headers=h, timeout=_TIMEOUT).json()
    emails = requests.get("https://api.github.com/user/emails", headers=h, timeout=_TIMEOUT).json()
    good = [e for e in emails if isinstance(e, dict) and e.get("verified")]
    pick = next((e for e in good if e.get("primary")), good[0] if good else None)
    if not pick:
        raise ValueError("Your GitHub account has no verified email")
    return pick["email"].lower(), me.get("name") or me.get("login") or ""


@router.get("/{provider}/callback")
def callback(provider: str, request: Request, code: str = "", state: str = "", db: Session = Depends(get_db)):
    if provider not in ("google", "github") or not _cfg(provider):
        raise HTTPException(404, "not configured")
    try:
        st = jwt.decode(state, settings.jwt_secret, algorithms=["HS256"])
        if st.get("p") != provider or st.get("n") != request.cookies.get("dora_oauth"):
            raise ValueError("state mismatch")
        email, name = (_google_identity if provider == "google" else _github_identity)(code)
    except Exception as e:
        return RedirectResponse("/#error=" + urlencode({"m": f"Sign-in failed: {e}"})[2:])
    u = db.query(models.User).filter_by(email=email).first()
    if not u:
        org = models.Org(name=f"{(name or email.split('@')[0])}'s workspace"[:100])
        db.add(org)
        db.flush()
        u = models.User(email=email, password_hash=hash_password(secrets.token_urlsafe(32)), org_id=org.id, role="admin",
                        name=name or None, auth_provider=provider)
        db.add(u)
        db.flush()
        models.audit(db, org.id, u.id, "org.created", via=provider)
    elif name and not u.name:
        u.name = name
    models.audit(db, u.org_id, u.id, "login", via=provider)
    db.commit()
    r = RedirectResponse(f"/#token={create_token(u.id)}")
    r.delete_cookie("dora_oauth")
    return r
