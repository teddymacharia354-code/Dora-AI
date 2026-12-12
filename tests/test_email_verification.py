"""Email verification API tests, including opt-in transactions against isolated PostgreSQL 16."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
import os
import subprocess
import sys
from threading import Barrier
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import api, authcore, mailer, models, org_api, planning
from app.config import settings
from app.db import get_db
from app.main import app

PASSWORD = "test-only-verification-passphrase!"
UNCONFIGURED = {"sent": False, "configured": False, "error": "email_not_configured"}
FAILED = {"sent": False, "configured": True, "error": "email_delivery_failed"}
SENT = {"sent": True, "configured": True, "error": None}


@pytest.fixture(scope="module")
def postgres():
    dsn = os.getenv("DORA_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set DORA_TEST_POSTGRES_DSN to the disposable PostgreSQL test database")
    url = make_url(dsn)
    if url.get_backend_name() != "postgresql" or url.database != "dora_verification_test":
        pytest.fail("PostgreSQL verification tests require a dedicated dora_verification_test database")
    return url


@pytest.fixture
def pg_schema(postgres):
    schema = f"verify_test_{uuid4().hex}"
    admin = create_engine(postgres, hide_parameters=True)
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    url = postgres.update_query_dict({"options": f"-csearch_path={schema}"})
    engine = create_engine(url, hide_parameters=True)
    try:
        yield engine, url
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture(params=["sqlite", "postgresql"])
def verification(request, tmp_path, monkeypatch):
    if request.param == "postgresql":
        engine, _ = request.getfixturevalue("pg_schema")
    else:
        engine = create_engine(f"sqlite:///{tmp_path / 'email-verification.db'}", hide_parameters=True)
        request.addfinalizer(engine.dispose)
    models.Base.metadata.create_all(engine)
    mail = []
    result = UNCONFIGURED.copy()

    def send(destination, link):
        mail.append((destination, link.split("#/verify=", 1)[1]))
        return result

    def database():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    monkeypatch.setattr(mailer, "send_verification", send)
    monkeypatch.setattr(settings, "dev_email_links", False)
    monkeypatch.setattr(org_api, "VERIFY_IP_LIMIT", authcore.RateLimiter(12, 60))
    monkeypatch.setattr(org_api, "VERIFY_RESEND_IP_LIMIT", authcore.RateLimiter(6, 60))
    monkeypatch.setattr(authcore, "login_limiter", authcore.RateLimiter(10, 60))
    monkeypatch.setattr(authcore, "ip_limiter", authcore.RateLimiter(30, 60))
    return TestClient(app), engine, mail, result


def register(client, email="verification@example.invalid"):
    response = client.post("/api/auth/register", json={
        "email": email, "password": PASSWORD, "password_confirm": PASSWORD,
    })
    assert response.status_code == 200
    data = response.json()
    return {"Authorization": "Bearer " + data["token"]}, data["verification"]


def redeem(client, token):
    return client.post("/api/auth/verify", json={"token": token})


def unlock_resend(engine):
    with engine.begin() as conn:
        conn.execute(update(models.User).values(verify_sent_at=models.now() - timedelta(seconds=61)))


def test_signup_binding_resend_and_single_use(verification):
    client, engine, mail, _ = verification
    headers, delivery = register(client)
    assert delivery["error"] == "email_not_configured" and "dev_link" not in delivery
    destination, first = mail[0]
    with Session(engine) as db:
        row = db.scalar(select(models.EmailToken))
        assert row.issued_email == destination
        assert row.token_hash == sha256(first.encode()).hexdigest()
        assert 47.9 < (models.as_utc(row.expires) - models.now()).total_seconds() / 3600 <= 48
    assert client.post("/api/auth/resend-verification").status_code == 401
    early = client.post("/api/auth/resend-verification", headers=headers)
    assert early.status_code == 429 and int(early.headers["Retry-After"]) > 0
    unlock_resend(engine)
    assert client.post("/api/auth/resend-verification", headers=headers).status_code == 200
    assert len(mail) == 2
    assert redeem(client, first).status_code == 400
    response = redeem(client, mail[-1][1])
    assert response.status_code == 200 and response.json() == {"verified": True}
    assert redeem(client, mail[-1][1]).status_code == 400
    assert client.get("/api/me", headers=headers).json()["email_verified"]
    assert client.post("/api/auth/resend-verification", headers=headers).json()["already_verified"]


def test_address_change_rejects_old_and_mismatched_links(verification):
    client, engine, mail, _ = verification
    headers, _ = register(client)
    old = mail[0][1]
    target = "new-address@example.invalid"
    assert client.put("/api/me/email", headers=headers, json={"email": target, "password": PASSWORD}).status_code == 200
    assert mail[-1][0] == target
    assert redeem(client, old).status_code == 400
    with engine.begin() as conn:
        # Even an outstanding token whose address is stale must fail the address check.
        conn.execute(update(models.EmailToken).where(models.EmailToken.token_hash == sha256(old.encode()).hexdigest())
                     .values(used=False))
    assert redeem(client, old).status_code == 400
    assert not client.get("/api/me", headers=headers).json()["email_verified"]
    assert redeem(client, mail[-1][1]).status_code == 200


def test_delivery_feedback_and_expiration(verification):
    client, engine, mail, delivery_result = verification
    delivery_result.update(FAILED)
    headers, delivery = register(client)
    assert delivery["configured"] and not delivery["sent"]
    assert "couldn't send" in delivery["message"] and "configured" not in delivery["message"]
    with engine.begin() as conn:
        conn.execute(update(models.EmailToken).values(expires=models.now() - timedelta(seconds=1)))
    assert redeem(client, mail[-1][1]).status_code == 400
    unlock_resend(engine)
    delivery_result.update(SENT)
    assert client.post("/api/auth/resend-verification", headers=headers).json()["sent"]


def test_dedicated_rate_limits_count_malformed_attempts(verification, monkeypatch):
    client, _, _, _ = verification
    monkeypatch.setattr(org_api, "VERIFY_IP_LIMIT", authcore.RateLimiter(1, 60))
    monkeypatch.setattr(org_api, "VERIFY_RESEND_IP_LIMIT", authcore.RateLimiter(1, 60))
    assert redeem(client, "short").status_code == 422
    assert redeem(client, "short").status_code == 429
    assert client.post("/api/auth/resend-verification").status_code == 401
    limited = client.post("/api/auth/resend-verification")
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "60"


def test_gmail_configuration_and_transport_failure_report_different_statuses(monkeypatch, caplog):
    monkeypatch.setattr(settings, "smtp_host", "smtp.gmail.com")
    monkeypatch.setattr(settings, "smtp_tls", "starttls")
    monkeypatch.setattr(settings, "smtp_from", "Dora <sender@example.invalid>")
    monkeypatch.setattr(settings, "smtp_user", "sender@example.invalid")
    monkeypatch.setattr(settings, "smtp_password", "")
    transport = MagicMock()
    monkeypatch.setattr(mailer.smtplib, "SMTP", transport)
    destination = "verification@example.invalid"
    assert mailer.send_verification(destination, "https://example.invalid") == UNCONFIGURED
    transport.assert_not_called()
    monkeypatch.setattr(settings, "smtp_password", "synthetic-app-password")
    transport.return_value.login.side_effect = mailer.smtplib.SMTPAuthenticationError(535, b"private diagnostic")
    assert mailer.send_verification(destination, "https://example.invalid") == FAILED
    assert transport.call_count == 1
    assert "SMTPAuthenticationError" in caplog.text
    assert "private diagnostic" not in caplog.text and destination not in caplog.text


def test_cloud_creation_and_plan_approval_require_verification(verification, monkeypatch):
    client, engine, mail, _ = verification
    headers, _ = register(client)
    monkeypatch.setattr(api.aws, "whoami", lambda _: {"Account": "111111111111"})
    monkeypatch.setattr(settings, "infra_execution_paused", False)
    fake_account = {"provider": "aws", "name": "Fixture", "region": "us-east-1"}
    for path in ("/api/accounts", "/api/connections"):
        denied = client.post(path, headers=headers, json=fake_account)
        assert denied.status_code == 403 and denied.json()["detail"]["code"] == "email_not_verified"
    with Session(engine) as db:
        user = db.scalar(select(models.User))
        account = models.CloudAccount(org_id=user.org_id, name="Fixture", provider="aws", region="us-east-1",
                                      provider_account_id="111111111111", owner_user_id=user.id)
        db.add(account)
        db.flush()
        plan = models.Plan(org_id=user.org_id, account_id=account.id, created_by=user.id, title="Fixture",
                           actions=[], plan_hash="", provider="aws", region="us-east-1")
        db.add(plan)
        db.flush()
        plan.plan_hash = planning.plan_digest(plan)
        pid, digest = plan.id, plan.plan_hash
        db.commit()
    path = f"/api/plans/{pid}/approve"
    assert client.post(path, headers=headers, json={"plan_hash": digest}).status_code == 403
    assert redeem(client, mail[0][1]).status_code == 200
    assert client.post("/api/accounts", headers=headers, json=fake_account).status_code == 200
    assert client.post(path, headers=headers, json={"plan_hash": digest}).status_code == 200


def test_postgresql_concurrent_redeem_and_resend(verification):
    client, engine, mail, _ = verification
    if engine.dialect.name != "postgresql":
        pytest.skip("This concurrency assertion requires PostgreSQL row locks")
    headers, _ = register(client)
    original = mail[0][1]
    unlock_resend(engine)

    def concurrently(operation):
        barrier = Barrier(2, timeout=10)

        def wait_at_user_lock(conn, cursor, statement, parameters, context, executemany):
            if ("FROM users" in statement and "FOR UPDATE" in statement
                    or statement.startswith("UPDATE users SET verify_sent_at=") and " OR " in statement):
                barrier.wait()

        event.listen(engine, "before_cursor_execute", wait_at_user_lock)
        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(operation) for _ in range(2)]
                return sorted(f.result(timeout=15).status_code for f in futures)
        finally:
            event.remove(engine, "before_cursor_execute", wait_at_user_lock)

    assert concurrently(lambda: client.post("/api/auth/resend-verification", headers=headers)) == [200, 429]
    assert len(mail) == 2 and redeem(client, original).status_code == 400
    assert concurrently(lambda: redeem(client, mail[-1][1])) == [200, 400]
    with Session(engine) as db:
        audits = db.scalars(select(models.Audit).where(models.Audit.event == "account.email_verified")).all()
        assert len(audits) == 1
        assert all(row.used for row in db.scalars(select(models.EmailToken)))


def test_postgresql_migration_invalidates_unbound_verification_only(pg_schema):
    engine, url = pg_schema
    env = {**os.environ, "DATABASE_URL": url.render_as_string(hide_password=False)}
    def migrate(revision):
        result = subprocess.run([sys.executable, "-m", "alembic", "upgrade", revision],
                                env=env, capture_output=True, timeout=45)
        assert result.returncode == 0, "Alembic upgrade failed in disposable PostgreSQL"
    migrate("0016")
    with Session(engine) as db:
        org = models.Org(name="Fixture")
        db.add(org)
        db.flush()
        user = models.User(org_id=org.id, email="fixture@example.invalid", password_hash="fixture",
                           role="admin", email_verified=True)
        db.add(user)
        db.flush()
        user_id = user.id
        db.commit()
    with engine.begin() as conn:
        for kind in ("verify", "password_reset"):
            conn.execute(text("INSERT INTO email_tokens (user_id, kind, token_hash, used, expires, created)"
                              " VALUES (:uid, :kind, :kind, false, now() + interval '1 hour', now())"),
                         {"kind": kind, "uid": user_id})
    migrate("0017")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT kind, used, issued_email FROM email_tokens ORDER BY kind")).all() == [
            ("password_reset", False, None), ("verify", True, None),
        ]
        assert conn.scalar(text("SELECT email_verified FROM users WHERE id = :uid"), {"uid": user_id}) is True
