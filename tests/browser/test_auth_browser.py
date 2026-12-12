"""Sign-in screen in a real browser: messages, password visibility, confirmation, session expiry, OAuth errors."""
import json
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3
import time
import urllib.request

import pytest

from conftest import _route_google

PW = "correct-horse-battery"


@pytest.fixture
def anon(browser, server, fake_gemini):
    """A signed-out page on the landing screen."""
    ctxs = []

    def _make(path="/", viewport=None):
        ctx = browser.new_context(service_workers="block", locale="en-US", viewport=viewport or {"width": 1280,
                                                                                                    "height": 900})
        ctxs.append(ctx)
        _route_google(ctx, fake_gemini, None)
        pg = ctx.new_page()
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.goto(server["base"] + path)
        return pg

    yield _make
    for c in ctxs:
        c.close()


def _open_email(pg, register=False):
    pg.click("#landLogin")
    pg.click("#bemail")
    if register:
        pg.click("#swm")
    pg.wait_for_selector("#em", state="visible")


def _err(pg):
    pg.wait_for_function("document.getElementById('lerr').textContent.trim().length>0")
    return pg.inner_text("#lerr").strip()


def _email():
    return f"b{int(time.time() * 1000)}@example.test"


def test_signed_out_verification_and_link_reuse(anon, server, user):
    token = secrets.token_urlsafe(32)
    with sqlite3.connect(Path(server["tmp"]) / "dora.db") as db:
        db.execute(
            "UPDATE email_tokens SET token_hash=? WHERE kind='verify' AND "
            "user_id=(SELECT id FROM users WHERE email=?)",
            (sha256(token.encode()).hexdigest(), user["email"]),
        )
    pg = anon(f"/#/verify={token}")
    pg.wait_for_selector("#verify-email", state="visible")
    assert not pg.evaluate("Boolean(location.hash || localStorage.getItem('t'))")
    assert not pg.locator("#emailbox").is_visible()
    with pg.expect_request(lambda request: request.url.endswith("/api/auth/verify")) as call:
        pg.click("#verify-email")
    assert "authorization" not in call.value.headers
    pg.get_by_text("Email verified. You can continue to Dora.").wait_for()
    assert not pg.evaluate("Boolean(localStorage.getItem('t'))")
    pg.get_by_role("link", name="Continue to Dora").click()
    pg.wait_for_url("**/#sign-in")
    pg.get_by_role("button", name="Continue with Email").wait_for()
    pg.goto(f"{server['base']}/#/verify={token}")
    pg.reload()
    pg.click("#verify-email")
    pg.get_by_text("This verification link is invalid or expired.").wait_for()


def test_signup_delivery_failure_and_resend_feedback(anon, server):
    pg = anon()
    failed = {
        "sent": False, "configured": True, "error": "email_delivery_failed",
        "message": "We couldn't send the verification email. Try resending it in a minute.",
    }

    def simulate_delivery_failure(route):
        response = route.fetch()
        payload = response.json()
        payload["verification"].update(failed)
        route.fulfill(response=response, json=payload)

    pg.route("**/api/auth/register", simulate_delivery_failure)
    _open_email(pg, register=True)
    pg.fill("#em", _email())
    pg.fill("#pw", PW)
    pg.fill("#pw2", PW)
    pg.click("#dologin")
    pg.get_by_text(failed["message"], exact=True).wait_for()
    pg.goto(f"{server['base']}/static/console.html#/start")
    pg.get_by_role("button", name="Resend verification email").wait_for()
    pg.click("#resend")
    pg.get_by_text("Wait a minute before requesting another email.", exact=True).wait_for()
    pg.route("**/api/auth/resend-verification", lambda route: route.fulfill(status=200, json=failed))
    pg.click("#resend")
    pg.get_by_text(failed["message"], exact=True).wait_for()


def test_password_toggle_shows_and_hides_without_submitting(anon):
    pg = anon()
    _open_email(pg, register=True)
    pg.fill("#em", "judge@example.com")
    pg.fill("#pw", PW)
    eye = pg.locator('.eye[data-for="pw"]')
    assert pg.get_attribute("#pw", "type") == "password" and eye.get_attribute("aria-pressed") == "false"
    assert eye.get_attribute("aria-label") == "Show password" and eye.get_attribute("type") == "button"
    eye.click()
    assert pg.get_attribute("#pw", "type") == "text" and eye.get_attribute("aria-pressed") == "true"
    assert eye.get_attribute("aria-label") == "Hide password"
    assert pg.input_value("#pw") == PW and pg.inner_text("#lerr").strip() == ""
    eye.press("Enter")  # keyboard operable, still never submits
    assert pg.get_attribute("#pw", "type") == "password" and pg.input_value("#pw") == PW
    assert pg.is_visible("#login") and not pg.is_visible("#app")
    # the confirm field has its own independent toggle
    pg.locator('.eye[data-for="pw2"]').click()
    assert pg.get_attribute("#pw2", "type") == "text" and pg.get_attribute("#pw", "type") == "password"


@pytest.mark.parametrize("path,destination", [("/#/projects", "**/#/projects"),
                                             ("/console#/org", "**/static/console.html#/org")])
def test_protected_deep_link_returns_after_sign_in(anon, user, path, destination):
    pg = anon(path)
    pg.click("#bemail")
    pg.fill("#em", user["email"])
    pg.fill("#pw", "Passw0rd!long-enough")
    pg.click("#dologin")
    pg.wait_for_url(destination, timeout=15000)
    pg.wait_for_function("!!localStorage.t")
    pg.reload()
    pg.wait_for_url(destination, timeout=15000)
    assert not pg.errors


@pytest.mark.parametrize("email,pw,pw2,expect", [
    ("", "", "", "Please complete all required fields."),
    ("not-an-email", PW, PW, "Please enter a valid email address."),
    ("judge@example.com", "", "", "Please enter your password."),
    ("judge@example.com", "short", "short", "Your password must contain at least 10 characters."),
    ("judge@example.com", PW, PW + "x", "Your passwords don't match. Please try again."),
])
def test_register_messages_are_human(anon, email, pw, pw2, expect):
    pg = anon()
    _open_email(pg, register=True)
    pg.fill("#em", email)
    pg.fill("#pw", pw)
    pg.fill("#pw2", pw2)
    pg.click("#dologin")
    msg = _err(pg)
    assert msg == expect
    assert "[" not in msg and "{" not in msg and "string_too_short" not in msg and "Type something" not in msg


def test_server_validation_never_shows_raw_json(anon, server):
    """Even if the browser checks are bypassed, the server's answer is shown as a sentence."""
    pg = anon()
    _open_email(pg, register=True)
    msg = pg.evaluate("""async () => { try { await api('/auth/register', {method: 'POST',
        body: {email: 'judge@example.com', password: 'short'}}); return 'no error' }
        catch (e) { return e.message } }""")
    assert msg == "Your password must contain at least 10 characters."


def test_register_then_sign_in_and_wrong_password(anon):
    email = _email()
    pg = anon()
    _open_email(pg, register=True)
    pg.fill("#em", email)
    pg.fill("#pw", PW)
    pg.fill("#pw2", PW)
    pg.click("#dologin")
    pg.wait_for_selector("#app:not(.hide)", timeout=15000)
    assert pg.evaluate("!!localStorage.t")

    pg2 = anon()
    _open_email(pg2)
    pg2.fill("#em", email)
    pg2.fill("#pw", "wrong-password-1")
    pg2.click("#dologin")
    wrong = _err(pg2)
    assert wrong == ("We couldn't sign you in with those details. Check your email and password, "
                     "or create an account if you're new to Dora.")
    # the email is kept; only the wrong password is cleared and focused for a retry
    assert pg2.input_value("#em") == email and pg2.input_value("#pw") == ""
    assert pg2.evaluate("document.activeElement.id") == "pw"
    pg3 = anon()
    _open_email(pg3)
    pg3.fill("#em", "nobody-" + email)
    pg3.fill("#pw", "wrong-password-1")
    pg3.click("#dologin")
    assert _err(pg3) == wrong  # same message whether or not the email is registered
    pg2.fill("#pw", PW)
    pg2.click("#dologin")
    pg2.wait_for_selector("#app:not(.hide)", timeout=15000)
    assert not pg.errors and not pg2.errors


def test_existing_account_message(anon, user):
    pg = anon()
    _open_email(pg, register=True)
    pg.fill("#em", user["email"])
    pg.fill("#pw", PW)
    pg.fill("#pw2", PW)
    pg.click("#dologin")
    msg = _err(pg)
    assert "sign in instead" in msg and user["email"] not in msg


def test_expired_session_returns_to_sign_in_with_notice(browser, server, fake_gemini):
    ctx = browser.new_context(service_workers="block", locale="en-US")
    try:
        _route_google(ctx, fake_gemini, None)
        ctx.add_init_script("if(!sessionStorage.seeded){sessionStorage.seeded=1;"
                            "localStorage.t='eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIiwiZXhwIjoxfQ.bad'}")
        pg = ctx.new_page()
        pg.goto(server["base"] + "/")
        pg.wait_for_selector("#login:not(.hide)", timeout=15000)
        assert _err(pg) == "Your session has expired. Please sign in again."
        assert pg.evaluate("!localStorage.t")
    finally:
        ctx.close()


@pytest.mark.parametrize("code,expect", [
    ("oauth_cancelled", "cancel"),
    ("oauth_unavailable", "isn't available"),
    ("<script>alert(1)</script>", "couldn't complete sign-in"),
])
def test_oauth_error_fragment(anon, code, expect):
    from urllib.parse import quote
    pg = anon("/#auth_error=" + quote(code))
    msg = _err(pg)
    assert expect.lower() in msg.lower() and "<script" not in msg
    assert "auth_error" not in pg.url  # removed from the address bar


def test_google_button_hidden_when_not_configured(anon, server):
    prov = json.loads(urllib.request.urlopen(server["base"] + "/api/auth/providers").read())
    pg = anon()
    pg.click("#landLogin")
    pg.wait_for_timeout(500)
    assert pg.is_visible("#bgoogle") == prov["google"]
    assert pg.is_visible("#bemail")


def test_mobile_login_fits(anon):
    pg = anon(viewport={"width": 360, "height": 740})
    _open_email(pg, register=True)
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
    pg.click("#dologin")
    _err(pg)
    pg.wait_for_function("(() => { const r = document.getElementById('lerr').getBoundingClientRect();"
                         " return r.top >= 0 && r.bottom <= innerHeight })()", timeout=3000)
