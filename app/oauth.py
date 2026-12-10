"""Google / GitHub sign-in (OAuth 2.0 authorization-code flow, handled entirely by this backend).

Flow
  1. Browser navigates (top level) to   {PUBLIC_URL}/api/auth/{provider}/start
  2. We redirect to the provider with a signed `state` (provider, nonce, expiry) and, for Google, a PKCE S256
     challenge. The nonce and the PKCE verifier go in a short-lived HttpOnly cookie scoped to /api/auth on the
     backend origin. A login-CSRF attempt fails because the attacker cannot set that cookie in the victim's browser.
  3. The provider redirects to       {PUBLIC_URL}/api/auth/{provider}/callback   (register exactly this URL)
  4. We check state + cookie, exchange the code server-side (client secret never reaches the browser), read the
     identity from the provider over TLS, require a verified email, then find or create the Dora user.
  5. We redirect to                   {FRONTEND_URL}/#token=<session JWT>, or a configured frontend origin
     selected at the start of the flow and included in the signed state.
     The token travels in the URL fragment, which browsers never send to any server; the app removes it from the
     address bar immediately. Errors redirect to {FRONTEND_URL}/#auth_error=<code> with a fixed code only.

Email/password login is independent: when a provider is not configured its button is hidden and /start redirects
back with auth_error=oauth_unavailable, so a missing Google configuration never breaks email sign-in.
"""
import base64
import hashlib
import logging
import secrets
import time
from urllib.parse import urlencode

import jwt
import requests
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from . import models
from .config import settings
from .db import get_db
from .security import create_token, hash_password

router = APIRouter(prefix="/api/auth")
log = logging.getLogger("dora.oauth")
_TIMEOUT = 15
_COOKIE = "dora_oauth"
_STATE_TTL = 600
PROVIDERS = ("google", "github")
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")

# Fixed error codes; the browser maps each to a translated message (locales "auth.<code>").
ERR_UNAVAILABLE = "oauth_unavailable"   # provider not configured on this server
ERR_CANCELLED = "oauth_cancelled"       # user pressed Cancel / denied consent
ERR_STATE = "oauth_state"               # missing/expired/mismatched state (stale tab, CSRF attempt)
ERR_EXPIRED = "oauth_expired"           # authorization code expired or already used
ERR_UNVERIFIED = "oauth_unverified"     # provider did not confirm the email
ERR_FAILED = "oauth_failed"             # anything else (provider outage, network, unexpected response)


class OAuthError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


def _cfg(provider: str):
    if provider == "google" and settings.google_client_id and settings.google_client_secret:
        return settings.google_client_id, settings.google_client_secret
    if provider == "github" and settings.github_client_id and settings.github_client_secret:
        return settings.github_client_id, settings.github_client_secret
    return None


def redirect_uri(provider: str) -> str:
    return f"{settings.public_url}/api/auth/{provider}/callback"


def _frontend_origin(requested: str = "") -> str:
    return requested if requested in settings.allowed_origins() else settings.frontend_url


def _front(fragment: str, origin: str = "") -> RedirectResponse:
    r = RedirectResponse(f"{_frontend_origin(origin)}/#{fragment}", status_code=303)
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "no-referrer"
    return r


def _fail(code: str, origin: str = "") -> RedirectResponse:
    r = _front(urlencode({"auth_error": code}), origin)
    r.delete_cookie(_COOKIE, path="/api/auth")
    return r


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


@router.get("/providers")
def providers():
    return {"google": bool(_cfg("google")), "github": bool(_cfg("github")), "email": True}


@router.get("/{provider}/start")
def start(provider: str, return_origin: str = ""):
    if provider not in PROVIDERS or not _cfg(provider):
        return _fail(ERR_UNAVAILABLE, return_origin)
    cid, _ = _cfg(provider)
    nonce = secrets.token_urlsafe(16)
    verifier, challenge = _pkce()
    state = jwt.encode({"typ": "oauth_state", "p": provider, "n": nonce, "origin": _frontend_origin(return_origin),
                        "exp": int(time.time()) + _STATE_TTL},
                       settings.jwt_secret, algorithm="HS256")
    if provider == "google":
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": cid, "redirect_uri": redirect_uri(provider), "response_type": "code",
            "scope": "openid email profile", "state": state, "prompt": "select_account",
            "code_challenge": challenge, "code_challenge_method": "S256"})
    else:
        url = "https://github.com/login/oauth/authorize?" + urlencode({
            "client_id": cid, "redirect_uri": redirect_uri(provider), "scope": "read:user user:email",
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    r = RedirectResponse(url, status_code=302)
    r.headers["Cache-Control"] = "no-store"
    # SameSite=Lax: sent on the provider's top-level redirect back to the callback, never on cross-site subrequests.
    r.set_cookie(_COOKIE, f"{nonce}.{verifier}", max_age=_STATE_TTL, httponly=True, samesite="lax",
                 secure=settings.public_url.startswith("https"), path="/api/auth")
    return r


def _post_json(url, **kw):
    try:
        r = requests.post(url, timeout=_TIMEOUT, **kw)
        return r.status_code, r.json()
    except requests.RequestException as e:
        raise OAuthError(ERR_FAILED, f"network: {type(e).__name__}")
    except ValueError:
        raise OAuthError(ERR_FAILED, "provider returned non-JSON")


def _get_json(url, **kw):
    try:
        r = requests.get(url, timeout=_TIMEOUT, **kw)
        if r.status_code != 200:
            raise OAuthError(ERR_FAILED, f"{url} -> HTTP {r.status_code}")
        return r.json()
    except requests.RequestException as e:
        raise OAuthError(ERR_FAILED, f"network: {type(e).__name__}")
    except ValueError:
        raise OAuthError(ERR_FAILED, "provider returned non-JSON")


def _token_error(t: dict):
    err = str((t or {}).get("error") or "")
    if err in ("invalid_grant", "bad_verification_code"):
        raise OAuthError(ERR_EXPIRED, err)
    raise OAuthError(ERR_FAILED, err or "no access token")


def google_identity(code: str, verifier: str) -> tuple[str, str, str]:
    """Return (email, name, google_subject). Identity comes from Google over TLS, from our own server."""
    cid, sec = _cfg("google")
    _, t = _post_json("https://oauth2.googleapis.com/token", data={
        "code": code, "client_id": cid, "client_secret": sec, "redirect_uri": redirect_uri("google"),
        "grant_type": "authorization_code", "code_verifier": verifier})
    if not isinstance(t, dict) or "access_token" not in t:
        _token_error(t if isinstance(t, dict) else {})
    # The ID token was received directly from Google's token endpoint over TLS, so (per OpenID Connect Core 3.1.3.7)
    # its signature does not have to be re-verified; we still check audience, issuer and expiry.
    if t.get("id_token"):
        try:
            claims = jwt.decode(t["id_token"], options={"verify_signature": False})
        except jwt.PyJWTError:
            raise OAuthError(ERR_FAILED, "unreadable id_token")
        aud = claims.get("aud")
        if (aud != cid and not (isinstance(aud, list) and cid in aud)) or claims.get("iss") not in GOOGLE_ISSUERS \
                or int(claims.get("exp", 0)) < time.time() - 60:
            raise OAuthError(ERR_FAILED, "id_token audience/issuer/expiry mismatch")
    i = _get_json("https://openidconnect.googleapis.com/v1/userinfo",
                  headers={"Authorization": f"Bearer {t['access_token']}"})
    if not i.get("email") or i.get("email_verified") is not True:
        raise OAuthError(ERR_UNVERIFIED, "email not verified")
    return i["email"].strip().lower(), (i.get("name") or "")[:120], str(i.get("sub") or "")


def github_identity(code: str, verifier: str) -> tuple[str, str, str]:
    cid, sec = _cfg("github")
    _, t = _post_json("https://github.com/login/oauth/access_token", headers={"Accept": "application/json"}, data={
        "code": code, "client_id": cid, "client_secret": sec, "redirect_uri": redirect_uri("github"),
        "code_verifier": verifier})
    if not isinstance(t, dict) or "access_token" not in t:
        _token_error(t if isinstance(t, dict) else {})
    h = {"Authorization": f"Bearer {t['access_token']}", "Accept": "application/vnd.github+json"}
    me = _get_json("https://api.github.com/user", headers=h)
    emails = _get_json("https://api.github.com/user/emails", headers=h)
    good = [e for e in emails if isinstance(e, dict) and e.get("verified")] if isinstance(emails, list) else []
    pick = next((e for e in good if e.get("primary")), good[0] if good else None)
    if not pick:
        raise OAuthError(ERR_UNVERIFIED, "no verified email")
    return pick["email"].strip().lower(), (me.get("name") or me.get("login") or "")[:120], str(me.get("id") or "")


def find_or_create_user(db: Session, provider: str, email: str, name: str) -> models.User:
    """One Dora account per email address, whichever method created it.

    The provider has just proved control of a verified email, so signing in to the existing account with that
    email links the methods instead of creating a duplicate (users.email is unique). Existing passwords keep working.
    """
    u = db.query(models.User).filter_by(email=email).first()
    if not u:
        org = models.Org(name=f"{(name or email.split('@')[0])}'s personal space"[:100], is_personal=True)
        db.add(org)
        db.flush()
        # Unusable random password: the account signs in with the provider until the user sets one.
        u = models.User(email=email, password_hash=hash_password(secrets.token_urlsafe(32)), org_id=org.id,
                        role="admin", name=name or None, auth_provider=provider, email_verified=True,
                        account_type="personal", personal_org_id=org.id, onboarding_step="choose_context")
        db.add(u)
        db.flush()
        org.owner_user_id = u.id
        db.add(models.Membership(user_id=u.id, org_id=org.id, role="owner"))
        models.audit(db, org.id, u.id, "org.created", via=provider)
    else:
        if not u.email_verified:
            raise OAuthError("oauth_link_verification_required", "existing Dora email is unverified")
        if name and not u.name:
            u.name = name
        if u.auth_provider != provider:
            models.audit(db, u.org_id, u.id, "login.method_linked", via=provider)
    models.audit(db, u.org_id, u.id, "login", via=provider)
    db.commit()
    return u


@router.get("/{provider}/callback")
def callback(provider: str, request: Request, code: str = "", state: str = "", error: str = "",
             db: Session = Depends(get_db)):
    if provider not in PROVIDERS or not _cfg(provider):
        return _fail(ERR_UNAVAILABLE)
    origin = ""
    provider_failure = ERR_CANCELLED if error == "access_denied" else ERR_FAILED
    try:
        cookie = request.cookies.get(_COOKIE) or ""
        nonce, _, verifier = cookie.partition(".")
        try:
            st = jwt.decode(state, settings.jwt_secret, algorithms=["HS256"], options={"require": ["exp"]})
        except jwt.PyJWTError:
            raise OAuthError(ERR_STATE, "state invalid or expired")
        if st.get("typ") != "oauth_state" or st.get("p") != provider or not nonce \
                or not secrets.compare_digest(str(st.get("n", "")), nonce):
            raise OAuthError(ERR_STATE, "state/cookie mismatch")
        origin = st.get("origin", "")
        if error:  # The provider may return access_denied when a user cancels.
            return _fail(provider_failure, origin)
        if not code:
            raise OAuthError(ERR_FAILED, "no code")
        email, name, _sub = (google_identity if provider == "google" else github_identity)(code, verifier)
        u = find_or_create_user(db, provider, email, name)
    except OAuthError as e:
        log.warning("oauth.%s failed code=%s detail=%s", provider, e.code, e)
        return _fail(provider_failure if error else e.code, origin)
    except Exception:  # database outage, unexpected provider payload: log it, show the user a clean message
        db.rollback()
        log.exception("oauth.%s unexpected failure", provider)
        return _fail(ERR_FAILED, origin)
    r = _front(urlencode({"token": create_token(u.id)}), origin)
    r.delete_cookie(_COOKIE, path="/api/auth")
    return r
