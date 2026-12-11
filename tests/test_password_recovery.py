from types import SimpleNamespace
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import models, recovery_api as recovery, security


def test_recovery_is_single_use_and_revokes_existing_sessions(monkeypatch):
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    request = SimpleNamespace(client=SimpleNamespace(host="203.0.113.1"))
    monkeypatch.setattr(recovery.mailer, "configured", lambda: True)
    with Session(engine) as db:
        org = models.Org(name="Engineering")
        db.add(org)
        db.flush()
        user = models.User(org_id=org.id, email="owner@example.invalid", email_verified=True,
                           password_hash="old-hash")
        db.add(user)
        db.commit()
        old = security.create_token(user.id, org.id)

        unknown = BackgroundTasks()
        known = BackgroundTasks()
        assert recovery.request_link(recovery.RecoveryIn(email="other@example.invalid"), request, unknown, db) == {
            "accepted": True,
        }
        assert not unknown.tasks
        assert recovery.request_link(recovery.RecoveryIn(email=user.email), request, known, db) == {"accepted": True}
        assert len(known.tasks) == 1
        link = known.tasks[0].args[2].splitlines()[0].rsplit(" ", 1)[1]
        token = urlsplit(link).fragment.removeprefix("/reset=")
        stored = db.scalars(select(models.EmailToken)).one()
        assert token and stored.token_hash != token

        password = "new-and-private-password"
        body = recovery.ResetIn(token=token, password=password, password_confirm=password)
        assert recovery.reset(body, request, db) == {"ok": True}
        assert security.verify_password(password, user.password_hash)
        with pytest.raises(HTTPException) as exc:
            recovery.reset(body, request, db)
        assert exc.value.status_code == 400
        with pytest.raises(HTTPException) as exc:
            security.current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=old), db)
        assert exc.value.status_code == 401
        fresh = security.create_token(user.id, org.id)
        assert security.current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=fresh), db).id == user.id
