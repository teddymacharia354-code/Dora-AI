"""Production configuration and failure behavior without infrastructure credentials."""

import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient
import jwt
import pytest

from app import approvals, authcore, errors, main, security, terraform, tfservice, worker
from app.config import Settings, settings


@pytest.mark.parametrize("url", [
    "sqlite:///./dora.db",
    "postgresql://dora@db/dora",
    "postgresql://dora:synthetic@external.example/dora?sslmode=require",
    "invalid-url-containing-a-test-secret",
])
def test_production_database_fails_closed(url):
    config = Settings()
    config.production = True
    config.database_url = url
    with pytest.raises(RuntimeError, match="DATABASE_URL|External PostgreSQL") as error:
        config.validate_database()
    assert url not in str(error.value)


@pytest.mark.parametrize("url", [
    "postgresql+psycopg2://dora:synthetic@db/dora",
    "postgresql+psycopg2://dora:synthetic@rds.example/dora?sslmode=verify-full",
])
def test_production_accepts_private_or_verified_tls_postgres(url):
    config = Settings()
    config.production = True
    config.database_url = url
    config.validate_database()


@pytest.mark.parametrize("url", [
    "postgresql://dora_runtime:synthetic@db:5432/jarvis",
    "postgresql://dora_runtime:synthetic@db:5432/dora?dbname=jarvis",
    "postgresql://dora:synthetic@db:5432/dora",
    "postgresql://dora_owner:synthetic@db:5432/dora",
])
def test_existing_ec2_rejects_other_databases_and_the_legacy_login(url):
    config = Settings()
    config.production = True
    config.existing_database_role = "dora_runtime"
    config.database_url = url
    with pytest.raises(RuntimeError, match="existing-EC2|dedicated Dora"):
        config.validate_database()
    config.database_url = "postgresql://dora_runtime:synthetic@db:5432/dora"
    config.validate_database()


def test_paused_infrastructure_stops_before_claiming_jobs_or_contacting_providers(monkeypatch):
    monkeypatch.setattr(settings, "infra_execution_paused", True)
    assert worker.claim(None) is None
    with pytest.raises(ValueError, match="planning is paused"):
        tfservice.propose_bound(None, None, None, None, None, None)
    with pytest.raises(RuntimeError, match="OpenTofu is paused"):
        terraform.run_tf_job(1, None)
    with pytest.raises(RuntimeError, match="execution is paused"):
        approvals.require_execution_approval(None, None)


def test_readiness_reports_database_problems_without_details(monkeypatch):
    def fail():
        raise RuntimeError("sensitive synthetic database error")

    monkeypatch.setattr(main, "require_schema", fail)
    check = main.ready()
    assert check.status_code == 503
    assert check.body == b'{"ok":false}'
    assert main.health() == {"ok": True}


def test_production_request_error_keeps_exception_out_of_logs(monkeypatch, caplog):
    monkeypatch.setattr(settings, "production", True)
    app = FastAPI()
    errors.install(app)

    @app.get("/test")
    def fail():
        raise RuntimeError("sensitive synthetic request error")

    with caplog.at_level(logging.ERROR):
        response = TestClient(app).get("/test")
    assert response.status_code == 500
    assert response.json()["detail"]["request_id"] in caplog.text
    assert "sensitive synthetic request error" not in caplog.text
    assert "sensitive synthetic request error" not in response.text


def test_session_requires_expiration():
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials

    token = jwt.encode({"sub": "1", "typ": "session"}, settings.jwt_secret, algorithm="HS256")
    with pytest.raises(HTTPException) as error:
        security.current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), db=None)
    assert error.value.status_code == 401


def test_rate_limiter_bounds_distinct_keys_and_reuses_expired_slots(monkeypatch):
    monkeypatch.setattr(authcore, "RATE_LIMIT_MAX_KEYS", 2)
    monkeypatch.setattr(authcore.time, "monotonic", lambda: 0)
    limiter = authcore.RateLimiter(2, 60)
    assert limiter.hit("first") and limiter.hit("second")
    assert not limiter.hit("third")
    assert limiter.hit("second") and not limiter.hit("second")
    monkeypatch.setattr(authcore.time, "monotonic", lambda: 61)
    assert limiter.hit("third")
    assert len(limiter._hits) == 2
