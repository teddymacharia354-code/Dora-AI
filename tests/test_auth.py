"""Authentication: validation messages, enumeration-safe login, sessions, error shapes, Google/GitHub OAuth and CORS."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "auth.db"))
import jwt
import pytest
from fastapi.testclient import TestClient

from app import authcore, models, oauth
from app.config import Settings, settings
from app.db import Base, SessionLocal, engine
from app.main import app

ROOT = Path(__file__).resolve().parents[1]
GOOD = "correct-horse-battery"


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    authcore.login_limiter.reset()
    authcore.ip_limiter.reset()
    with TestClient(app, base_url="https://testserver") as c:
        yield c
    authcore.login_limiter.reset()
    authcore.ip_limiter.reset()


def _code(r):
    d = r.json()["detail"]
    assert isinstance(d, dict), d
    return d["code"]


def _reg(c, email="judge@example.com", password=GOOD, confirm=GOOD, **kw):
    body = {"email": email, "password": password, **kw}
    if confirm is not None:
        body["password_confirm"] = confirm
    return c.post("/api/auth/register", json=body)


def test_diagnostics_requires_an_explicitly_allowlisted_verified_operator(client, monkeypatch):
    monkeypatch.setattr(settings, "diagnostics_emails", {"operator@example.com"})
    for email, allowed in (("ordinary@example.com", False), ("operator@example.com", True)):
        token = _reg(client, email).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/internal/diagnostics", headers=headers).status_code == 403
        with SessionLocal.begin() as db:
            db.query(models.User).filter_by(email=email).one().email_verified = True
        assert client.get("/api/me", headers=headers).json()["internal_diagnostics"] is allowed
        assert client.get("/api/internal/diagnostics", headers=headers).status_code == (200 if allowed else 403)


def test_private_workspace_plans_remain_hidden_in_the_organization(client):
    owner_token = _reg(client).json()["token"]
    _reg(client, email="workspace-viewer@example.com")
    from app.security import create_token

    with SessionLocal.begin() as db:
        owner = db.query(models.User).filter_by(email="judge@example.com").one()
        viewer = db.query(models.User).filter_by(email="workspace-viewer@example.com").one()
        workspace = models.Workspace(org_id=owner.org_id, name="Restricted", slug="restricted")
        account = models.CloudAccount(org_id=owner.org_id, name="Test", provider="aws", region="us-east-1")
        db.add_all([workspace, account, models.Membership(user_id=viewer.id, org_id=owner.org_id, role="viewer")])
        db.flush()
        db.add(models.WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="lead"))
        state = models.TfWorkspace(id=workspace.id + 100, org_id=owner.org_id, account_id=account.id,
                                   name="restricted-state", files={})
        plan = models.Plan(org_id=owner.org_id, account_id=account.id, workspace_id=state.id,
                           created_by=owner.id, title="Restricted plan", actions=[], plan_hash="fixture",
                           kind="terraform", tf={"organization_workspace_id": workspace.id})
        db.add_all([state, plan])
        db.flush()
        pid, wid = plan.id, state.id
        viewer_token = create_token(viewer.id, owner.org_id)
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    viewer_headers = {"Authorization": f"Bearer {viewer_token}"}
    assert client.get(f"/api/plans/{pid}/view", headers=owner_headers).status_code == 200
    assert client.get("/api/plans", headers=viewer_headers).json() == []
    for suffix in ("", "/view", "/job", "/requirements"):
        assert client.get(f"/api/plans/{pid}{suffix}", headers=viewer_headers).status_code == 404
    assert client.post(f"/api/plans/{pid}/approve", headers=viewer_headers,
                       json={"plan_hash": "fixture"}).status_code == 404
    assert client.get("/api/projects", headers=viewer_headers).json() == []
    assert client.get(f"/api/projects/{wid}/state", headers=viewer_headers).status_code == 404


# ---------- registration ----------

def test_register_success_without_workspace_name(client):
    r = _reg(client)
    assert r.status_code == 200 and r.json()["token"]
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email="judge@example.com").one()
        assert s.get(models.Org, u.org_id).name == "judge's workspace"
        assert u.password_hash != GOOD and GOOD not in u.password_hash


@pytest.mark.parametrize("body,code,msg", [
    ({}, "missing_fields", "Please complete all required fields."),
    ({"email": "", "password": ""}, "missing_fields", "Please complete all required fields."),
    ({"email": "judge@example.com", "password": ""}, "password_required", "Please enter your password."),
    ({"email": "", "password": GOOD}, "email_required", None),
    ({"email": "not-an-email", "password": GOOD}, "email_invalid", "Please enter a valid email address."),
    ({"email": "a@b", "password": GOOD}, "email_invalid", None),
    ({"email": "judge@example.com", "password": "short"}, "password_too_short",
     "Your password must contain at least 10 characters."),
    ({"email": "judge@example.com", "password": "x" * 201}, "password_too_long", None),
    ({"email": "judge@example.com", "password": GOOD, "password_confirm": GOOD + "!"}, "password_mismatch",
     "Your passwords don't match. Please try again."),
    ({"email": "judge@example.com", "password": GOOD, "password_confirm": GOOD, "org_name": "w" * 101},
     "workspace_name_too_long", None),
    ({"email": "judge@example.com", "password": GOOD}, "confirm_required", "Please confirm your password."),
])
def test_register_validation_messages(client, body, code, msg):
    r = client.post("/api/auth/register", json=body)
    assert r.status_code == 422
    assert _code(r) == code
    if msg:
        assert r.json()["detail"]["message"] == msg
    # The old bug: FastAPI's raw pydantic list (with the typed password echoed back) reached the screen.
    assert "string_too_short" not in r.text and "short\"" not in r.text.replace('"password_too_short"', "")


def test_register_short_password_not_echoed(client):
    r = _reg(client, password="hunter2", confirm="hunter2")
    assert r.status_code == 422 and "hunter2" not in r.text


def test_register_boundary_lengths(client):
    assert _reg(client, "a@example.com", "x" * 9, "x" * 9).status_code == 422
    assert _reg(client, "b@example.com", "x" * 10, "x" * 10).status_code == 200
    assert _reg(client, "c@example.com", "x" * 200, "x" * 200).status_code == 200


@pytest.mark.parametrize("extra", [{}, {"password_confirm": None}, {"password_confirm": ""}])
def test_register_requires_confirmation(client, extra):
    r = client.post("/api/auth/register", json={"email": "judge@example.com", "password": GOOD, **extra})
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d == {"code": "confirm_required", "message": "Please confirm your password.", "field": "password_confirm"}
    assert GOOD not in r.text
    with SessionLocal() as s:
        assert s.query(models.User).count() == 0


def test_register_mismatch_rejected_without_echo_or_logging(client, caplog):
    confirm = "different-confirmation-value"
    with caplog.at_level("DEBUG"):
        r = _reg(client, password=GOOD, confirm=confirm)
    assert r.status_code == 422 and _code(r) == "password_mismatch"
    assert r.json()["detail"]["field"] == "password_confirm"
    assert confirm not in r.text and GOOD not in r.text
    assert confirm not in caplog.text and GOOD not in caplog.text
    with SessionLocal() as s:
        assert s.query(models.User).count() == 0


def test_register_matching_confirmation_accepted_and_not_logged(client, caplog):
    with caplog.at_level("DEBUG"):
        r = _reg(client, password=GOOD, confirm=GOOD)
    assert r.status_code == 200 and r.json()["token"]
    assert GOOD not in r.text and GOOD not in caplog.text


def test_login_does_not_need_confirmation(client):
    assert _reg(client).status_code == 200
    ok = client.post("/api/auth/login", json={"email": "judge@example.com", "password": GOOD})
    assert ok.status_code == 200 and ok.json()["token"]
    # an extra field from an old client is ignored, not validated as a confirmation
    extra = client.post("/api/auth/login", json={"email": "judge@example.com", "password": GOOD,
                                                 "password_confirm": "anything"})
    assert extra.status_code == 200
    bad = client.post("/api/auth/login", json={"email": "judge@example.com", "password": "wrong-password-1"})
    assert bad.status_code == 401 and _code(bad) == "invalid_credentials"


def test_register_normalizes_email_and_rejects_duplicates(client):
    assert _reg(client, "  Judge@Example.COM ").status_code == 200
    r = _reg(client, "judge@example.com")
    assert r.status_code == 409 and _code(r) == "account_exists"
    assert "judge@example.com" not in r.text
    with SessionLocal() as s:
        assert s.query(models.User).count() == 1


def test_confirmation_password_never_stored(client):
    assert _reg(client).status_code == 200
    with SessionLocal() as s:
        u = s.query(models.User).one()
        cols = {c.name: getattr(u, c.name) for c in models.User.__table__.columns}
    assert not any("confirm" in k for k in cols)
    assert not any(isinstance(v, str) and GOOD in v for v in cols.values())


def test_wrong_types_get_clean_validation_error(client):
    r = client.post("/api/auth/register", json={"email": ["x"], "password": {"a": 1}})
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["code"] == "validation_failed" and set(d["fields"]) <= {"email", "password"}
    assert "type" not in json.dumps(d["fields"])
    r = client.post("/api/auth/login", content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and _code(r) == "validation_failed"


# ---------- login ----------

def test_login_success_and_case_insensitive_email(client):
    _reg(client)
    r = client.post("/api/auth/login", json={"email": "JUDGE@example.com ", "password": GOOD})
    assert r.status_code == 200 and r.json()["token"]


def test_login_does_not_reveal_registered_emails(client):
    _reg(client)
    wrong_pw = client.post("/api/auth/login", json={"email": "judge@example.com", "password": "wrong-password-1"})
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong-password-1"})
    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json() == unknown.json()
    assert wrong_pw.json()["detail"]["message"] == (
        "We couldn't sign you in with those details. Check your email and password, "
        "or create an account if you're new to Dora.")


@pytest.mark.parametrize("body,code", [
    ({}, "missing_fields"),
    ({"email": "judge@example.com"}, "password_required"),
    ({"password": GOOD}, "email_required"),
    ({"email": "nope", "password": GOOD}, "email_invalid"),
])
def test_login_validation(client, body, code):
    r = client.post("/api/auth/login", json=body)
    assert r.status_code == 422 and _code(r) == code


def test_login_accepts_legacy_short_passwords(client):
    """Accounts created before the 10-character rule must still be able to sign in."""
    from app.security import hash_password
    with SessionLocal() as s:
        o = models.Org(name="old")
        s.add(o)
        s.flush()
        s.add(models.User(email="old@example.com", password_hash=hash_password("eight888"), org_id=o.id, role="admin"))
        s.commit()
    assert client.post("/api/auth/login", json={"email": "old@example.com", "password": "eight888"}).status_code == 200


def test_login_rate_limited(client):
    _reg(client)
    authcore.login_limiter.reset()  # registration counts towards the same window
    authcore.ip_limiter.reset()
    codes = [client.post("/api/auth/login", json={"email": "judge@example.com", "password": "wrong-password-1"})
             for _ in range(11)]
    assert [r.status_code for r in codes[:10]] == [401] * 10
    last = codes[10]
    assert last.status_code == 429 and _code(last) == "rate_limited" and last.headers.get("Retry-After")


def test_rate_limits_configurable(monkeypatch):
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_IP", "0")
    assert authcore._limit("AUTH_RATE_LIMIT_PER_IP", 30) == 0
    off = authcore.RateLimiter(0, 60)
    assert all(off.hit("k") for _ in range(100))
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_IP", "nonsense")
    assert authcore._limit("AUTH_RATE_LIMIT_PER_IP", 30) == 30
    two = authcore.RateLimiter(2, 60)
    assert [two.hit("a"), two.hit("a"), two.hit("a"), two.hit("b")] == [True, True, False, True]


# ---------- sessions ----------

def test_session_expired_and_missing(client):
    r = client.get("/api/me")
    assert r.status_code == 401 and _code(r) == "not_authenticated"
    assert r.headers.get("WWW-Authenticate", "").startswith("Bearer")
    tok = _reg(client).json()["token"]
    sub = jwt.decode(tok, settings.jwt_secret, algorithms=["HS256"])["sub"]
    old = jwt.encode({"sub": sub, "exp": int(time.time()) - 10}, settings.jwt_secret, algorithm="HS256")
    r = client.get("/api/me", headers={"Authorization": f"Bearer {old}"})
    assert r.status_code == 401 and _code(r) == "session_expired"
    assert r.json()["detail"]["message"] == "Your session has expired. Please sign in again."
    assert client.get("/api/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 200


def test_oauth_state_token_cannot_be_used_as_session(client):
    tok = _reg(client).json()["token"]
    sub = jwt.decode(tok, settings.jwt_secret, algorithms=["HS256"])["sub"]
    st = jwt.encode({"sub": sub, "typ": "oauth_state", "exp": int(time.time()) + 60}, settings.jwt_secret,
                    algorithm="HS256")
    assert client.get("/api/me", headers={"Authorization": f"Bearer {st}"}).status_code == 401


def test_unhandled_error_is_generic_and_logged(caplog):
    from fastapi import APIRouter

    r = APIRouter()

    @r.get("/api/_test_boom")
    def boom():
        raise RuntimeError("secret-internal-detail /etc/passwd")

    app.include_router(r)
    try:
        with TestClient(app, raise_server_exceptions=False) as c, caplog.at_level("ERROR"):
            res = c.get("/api/_test_boom")
        assert res.status_code == 500
        d = res.json()["detail"]
        assert d["code"] == "server_error" and d["message"] == "We couldn't complete your request. Please try again."
        assert "secret-internal-detail" not in res.text and "Traceback" not in res.text
        assert d["request_id"] in caplog.text and "secret-internal-detail" in caplog.text
    finally:
        app.router.routes[:] = [x for x in app.router.routes if getattr(x, "path", "") != "/api/_test_boom"]


# ---------- Google / GitHub ----------

@pytest.fixture()
def google(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "test-client.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "google_client_secret", "test-secret")
    monkeypatch.setattr(settings, "frontend_url", "https://dora-ai-6ccc9.web.app")
    monkeypatch.setattr(settings, "public_url", "https://api.example.test")
    return monkeypatch


def _frag(r):
    loc = r.headers["location"]
    assert loc.startswith(settings.frontend_url + "/#"), loc
    return parse_qs(urlparse(loc).fragment)


def _start(c):
    r = c.get("/api/auth/google/start", follow_redirects=False)
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["location"]).query)
    return r, q


def test_providers_off_does_not_break_email(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "")
    monkeypatch.setattr(settings, "github_client_id", "")
    assert client.get("/api/auth/providers").json() == {"google": False, "github": False, "email": True}
    r = client.get("/api/auth/google/start", follow_redirects=False)
    assert r.status_code == 303 and _frag(r)["auth_error"] == ["oauth_unavailable"]
    assert _reg(client).status_code == 200


def test_google_start_uses_state_pkce_and_scoped_cookie(client, google):
    r, q = _start(client)
    assert r.headers["location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert q["redirect_uri"] == ["https://api.example.test/api/auth/google/callback"]
    assert q["code_challenge_method"] == ["S256"] and q["scope"] == ["openid email profile"]
    assert "test-secret" not in r.headers["location"]
    st = jwt.decode(q["state"][0], settings.jwt_secret, algorithms=["HS256"])
    assert st["typ"] == "oauth_state" and st["p"] == "google"
    cookie = r.headers["set-cookie"]
    assert "dora_oauth=" in cookie and "Path=/api/auth" in cookie and "HttpOnly" in cookie
    assert "samesite=lax" in cookie.lower() and "Secure" in cookie


def test_google_cancel(client, google):
    _start(client)
    r = client.get("/api/auth/google/callback?error=access_denied", follow_redirects=False)
    assert _frag(r)["auth_error"] == ["oauth_cancelled"]


@pytest.mark.parametrize("requested,allowed", [("https://preview.example.test", True),
                                              ("https://preview.example.test.attacker.test", False),
                                              ("https://preview.example.test/path", False)])
def test_oauth_returns_only_to_the_signed_allowlisted_origin(client, google, requested, allowed):
    preview = "https://preview.example.test"
    google.setattr(settings, "cors_allowed_origins", (preview,))
    google.setattr(oauth, "google_identity", lambda *_: ("preview@example.com", "Preview", "sub-preview"))
    start = client.get("/api/auth/google/start", params={"return_origin": requested}, follow_redirects=False)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    response = client.get("/api/auth/google/callback", params={"code": "test", "state": state,
                          "return_origin": "https://untrusted.example.test"}, follow_redirects=False)
    assert response.status_code == 303
    expected = preview if allowed else settings.frontend_url
    assert response.headers["location"].startswith(expected + "/#token=")


def test_google_bad_state(client, google):
    _, q = _start(client)
    forged = jwt.encode({"typ": "oauth_state", "p": "google", "n": "attacker", "exp": int(time.time()) + 60},
                        settings.jwt_secret, algorithm="HS256")
    for state in ("garbage", forged):
        r = client.get(f"/api/auth/google/callback?code=c&state={state}", follow_redirects=False)
        assert _frag(r)["auth_error"] == ["oauth_state"]
    client.cookies.clear()  # state is valid but the browser that started the flow is not this one
    r = client.get(f"/api/auth/google/callback?code=c&state={q['state'][0]}", follow_redirects=False)
    assert _frag(r)["auth_error"] == ["oauth_state"]


def test_google_success_creates_then_links_without_duplicates(client, google):
    seen = {}

    def ident(code, verifier):
        seen["verifier"] = verifier
        return "judge@example.com", "Judge", "sub-1"

    google.setattr(oauth, "google_identity", ident)
    _, q = _start(client)
    r = client.get(f"/api/auth/google/callback?code=abc&state={q['state'][0]}", follow_redirects=False)
    tok = _frag(r)["token"][0]
    assert seen["verifier"] and r.headers.get("cache-control") == "no-store"
    assert client.get("/api/me", headers={"Authorization": f"Bearer {tok}"}).json()["email"] == "judge@example.com"
    # an email account already exists for another address -> Google sign-in with that address links to it
    _reg(client, "both@example.com")
    google.setattr(oauth, "google_identity", lambda c, v: ("both@example.com", "Both", "sub-2"))
    _, q = _start(client)
    r = client.get(f"/api/auth/google/callback?code=abc&state={q['state'][0]}", follow_redirects=False)
    assert _frag(r)["auth_error"] == ["oauth_link_verification_required"]
    assert "token" not in _frag(r)
    with SessionLocal() as s:
        existing = s.query(models.User).filter_by(email="both@example.com").one()
        existing.email_verified = True
        s.commit()
    _, q = _start(client)
    r = client.get(f"/api/auth/google/callback?code=abc&state={q['state'][0]}", follow_redirects=False)
    assert "token" in _frag(r)
    with SessionLocal() as s:
        assert s.query(models.User).filter_by(email="both@example.com").count() == 1
        assert s.query(models.User).count() == 2
    # the password still works after linking
    assert client.post("/api/auth/login", json={"email": "both@example.com", "password": GOOD}).status_code == 200


def test_google_unverified_and_expired_code(client, google):
    class Resp:
        def __init__(self, code, body):
            self.status_code, self._b = code, body

        def json(self):
            return self._b

    google.setattr(oauth.requests, "post", lambda *a, **k: Resp(400, {"error": "invalid_grant"}))
    _, q = _start(client)
    r = client.get(f"/api/auth/google/callback?code=old&state={q['state'][0]}", follow_redirects=False)
    assert _frag(r)["auth_error"] == ["oauth_expired"]

    google.setattr(oauth.requests, "post", lambda *a, **k: Resp(200, {"access_token": "at"}))
    google.setattr(oauth.requests, "get", lambda *a, **k: Resp(200, {"email": "x@example.com", "email_verified": False}))
    _, q = _start(client)
    r = client.get(f"/api/auth/google/callback?code=c&state={q['state'][0]}", follow_redirects=False)
    assert _frag(r)["auth_error"] == ["oauth_unverified"]
    with SessionLocal() as s:
        assert s.query(models.User).filter_by(email="x@example.com").count() == 0


def test_google_id_token_audience_checked(client, google):
    class Resp:
        status_code = 200

        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b

    bad = jwt.encode({"aud": "someone-else", "iss": "https://accounts.google.com", "exp": int(time.time()) + 60},
                     "k" * 32, algorithm="HS256")
    google.setattr(oauth.requests, "post", lambda *a, **k: Resp({"access_token": "at", "id_token": bad}))
    google.setattr(oauth.requests, "get", lambda *a, **k: Resp({"email": "x@example.com", "email_verified": True}))
    _, q = _start(client)
    r = client.get(f"/api/auth/google/callback?code=c&state={q['state'][0]}", follow_redirects=False)
    assert _frag(r)["auth_error"] == ["oauth_failed"]


def test_google_unexpected_failure_is_generic(client, google):
    def boom(code, verifier):
        raise RuntimeError("db exploded")

    google.setattr(oauth, "google_identity", boom)
    _, q = _start(client)
    r = client.get(f"/api/auth/google/callback?code=c&state={q['state'][0]}", follow_redirects=False)
    assert _frag(r)["auth_error"] == ["oauth_failed"] and "exploded" not in r.headers["location"]


# ---------- CORS / origins ----------

VALID_ORIGINS = [
    "https://dora-ai-6ccc9.web.app",
    "https://dora-ai-6ccc9.firebaseapp.com",
    "https://api.example.com:8443",
    "https://localhost",
    "http://localhost",
    "http://localhost:5000",
    "http://127.0.0.1",
    "http://127.0.0.1:8000",
]
INVALID_ORIGINS = [
    # look-alike hosts that the old startswith() check accepted
    "http://localhost.attacker.com", "http://127.0.0.1.attacker.com", "http://localhost:5000.attacker.com",
    "http://localhostattacker.com", "http://127.0.0.10", "http://localhost@attacker.com",
    "http://attacker.com#@localhost", "http://attacker.com?localhost", "http://[::1]:5000", "http://0.0.0.0",
    # plain http for anything else
    "http://dora-ai-6ccc9.web.app", "http://api.example.com",
    # wildcards
    "*", "https://*", "https://*.web.app", "https://dora-*.web.app",
    # credentials, paths, query strings, fragments
    "https://user@dora-ai-6ccc9.web.app", "https://user:pw@dora-ai-6ccc9.web.app",
    "https://dora-ai-6ccc9.web.app/", "https://dora-ai-6ccc9.web.app/app", "https://dora-ai-6ccc9.web.app?x=1",
    "https://dora-ai-6ccc9.web.app#frag", "https://dora-ai-6ccc9.web.app/;p",
    # malformed
    "", " ", "https://", "https:///path", "https:dora-ai-6ccc9.web.app", "dora-ai-6ccc9.web.app", "//dora.web.app",
    "ftp://dora.web.app", "javascript:alert(1)", "https://dora.web.app:abc", "https://dora.web.app:99999",
    "https://dora.web.app:0", "https://dora..web.app", "https://-dora.web.app", "https://exa mple.com",
    " https://dora.web.app", "https://dora.web.app ", "https://dora.web.app\\@evil.com",
    # not in the exact lower-case form browsers send in the Origin header
    "HTTPS://dora-ai-6ccc9.web.app", "https://Dora-AI-6ccc9.web.app",
]


@pytest.mark.parametrize("origin", VALID_ORIGINS)
def test_secure_origin_accepts(origin):
    from app.config import _secure_origin
    assert _secure_origin(origin)


@pytest.mark.parametrize("origin", INVALID_ORIGINS)
def test_secure_origin_rejects(origin):
    from app.config import _secure_origin
    assert not _secure_origin(origin)


def test_origin_rules(monkeypatch):
    s = Settings()
    monkeypatch.setattr(s, "public_url", "https://api.example.test")
    monkeypatch.setattr(s, "frontend_url", "https://dora-ai-6ccc9.web.app")
    monkeypatch.setattr(s, "cors_allowed_origins", ("https://dora-ai-6ccc9.firebaseapp.com",))
    assert s.allowed_origins() == ["https://dora-ai-6ccc9.firebaseapp.com", "https://dora-ai-6ccc9.web.app"]
    s.validate()
    for bad in INVALID_ORIGINS:
        if not bad.strip():
            continue  # empty entries are dropped when CORS_ALLOWED_ORIGINS is parsed
        monkeypatch.setattr(s, "cors_allowed_origins", (bad,))
        with pytest.raises(RuntimeError):
            s.validate()
    for good in VALID_ORIGINS:
        monkeypatch.setattr(s, "cors_allowed_origins", (good,))
        s.validate()


@pytest.mark.parametrize("value,ok", [
    ("https://dora-ai-6ccc9.web.app", True), ("http://localhost:5000", True),
    ("http://localhost.attacker.com", False), ("https://dora-ai-6ccc9.web.app/app", False),
])
def test_frontend_url_validated(monkeypatch, value, ok):
    monkeypatch.setenv("FRONTEND_URL", value)
    s = Settings()
    monkeypatch.setattr(s, "frontend_url", value)
    monkeypatch.setattr(s, "public_url", "https://api.example.test")
    monkeypatch.setattr(s, "cors_allowed_origins", ())
    if ok:
        s.validate()
    else:
        with pytest.raises(RuntimeError):
            s.validate()


def test_cors_headers_only_for_configured_origins():
    """CORS middleware is configured at import time, so check it in a fresh interpreter."""
    code = r"""
import json, os
from fastapi.testclient import TestClient
from app.main import app
c = TestClient(app)
out = {}
for o in ("https://dora-ai-6ccc9.web.app", "https://evil.example"):
    r = c.options("/api/auth/login", headers={"Origin": o, "Access-Control-Request-Method": "POST",
                                              "Access-Control-Request-Headers": "content-type"})
    g = c.get("/api/auth/providers", headers={"Origin": o})
    out[o] = [r.headers.get("access-control-allow-origin"), g.headers.get("access-control-allow-origin"),
              r.headers.get("access-control-allow-credentials")]
print(json.dumps(out))
"""
    env = {**os.environ, "PUBLIC_URL": "https://api.example.test", "FRONTEND_URL": "https://dora-ai-6ccc9.web.app",
           "CORS_ALLOWED_ORIGINS": "https://dora-ai-6ccc9.firebaseapp.com",
           "DATABASE_URL": "sqlite:///" + os.path.join(tempfile.mkdtemp(), "cors.db")}
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    out = json.loads(p.stdout.strip().splitlines()[-1])
    good, evil = out["https://dora-ai-6ccc9.web.app"], out["https://evil.example"]
    assert good[:2] == ["https://dora-ai-6ccc9.web.app"] * 2 and good[2] is None
    assert evil[0] is None and evil[1] is None


def test_same_origin_default_sends_no_cors_headers(client):
    r = client.get("/api/auth/providers", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


# ---------- browser/server agreement ----------

def test_browser_password_rules_match_server():
    html = (ROOT / "app/static/index.html").read_text()
    assert re.search(r"PW_MIN\s*=\s*(\d+)", html).group(1) == str(authcore.PASSWORD_MIN)
    assert re.search(r"PW_MAX\s*=\s*(\d+)", html).group(1) == str(authcore.PASSWORD_MAX)
    # no code path may show a raw JSON body to the user any more
    assert "JSON.stringify(d.detail" not in html and "JSON.stringify(j.detail" not in html


def test_every_auth_code_is_translated():
    codes = set(authcore.MESSAGES) | {"network", "invalid_credentials"} | {
        oauth.ERR_UNAVAILABLE, oauth.ERR_CANCELLED, oauth.ERR_STATE, oauth.ERR_EXPIRED, oauth.ERR_UNVERIFIED,
        oauth.ERR_FAILED}
    for f in (ROOT / "app/static/locales").glob("*.json"):
        d = json.loads(f.read_text())
        flat = d.get("auth", d) if isinstance(d.get("auth"), dict) else {k[5:]: v for k, v in d.items()
                                                                         if k.startswith("auth.")}
        missing = sorted(c for c in codes if c not in flat)
        assert not missing, f"{f.name}: {missing}"
