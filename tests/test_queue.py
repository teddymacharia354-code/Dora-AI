"""Queue semantics on SQLite (same SQL as Postgres path)."""
import os
import tempfile
os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "q.db")
from datetime import timedelta
import pytest
from app.db import Base, engine, SessionLocal
from app import models
from app.worker import claim


@pytest.fixture()
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    org = models.Org(name="o"); s.add(org); s.flush()
    acct = models.CloudAccount(org_id=org.id, provider="aws", name="a", region="us-east-1")
    s.add(acct); s.flush()
    for i in range(2):
        p = models.Plan(org_id=org.id, account_id=acct.id, created_by=1, title="t", actions=[], plan_hash="h")
        s.add(p); s.flush()
        s.add(models.Job(plan_id=p.id, status="queued", log=[], verification=[]))
    s.commit()
    yield s
    s.close()


def test_each_job_claimed_once(db):
    a, b = claim(db, "w1"), claim(db, "w2")
    assert a and b and a != b
    assert claim(db, "w3") is None


def test_attempts_and_lease(db):
    j = claim(db, "w1")
    job = db.get(models.Job, j)
    db.refresh(job)
    assert job.attempts == 1 and job.locked_by == "w1" and job.status == "running"


def test_expired_lease_is_reclaimed(db):
    first = claim(db, "w1", lease=60)
    claim(db, "w1", lease=60)
    assert claim(db, "w2") is None            # both leased, nothing claimable
    job = db.get(models.Job, first)
    job.locked_until = models.now() - timedelta(seconds=5)   # worker "died"
    db.commit()
    again = claim(db, "w2")
    assert again == first
    db.refresh(db.get(models.Job, first))
    assert db.get(models.Job, first).attempts == 2 and db.get(models.Job, first).locked_by == "w2"
