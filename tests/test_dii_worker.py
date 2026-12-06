from contextlib import contextmanager
from types import SimpleNamespace

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import models
from app.graph import worker
from app.graph.outbox import Event, enqueue


def test_retry_keeps_event_pending_until_projection_commits(monkeypatch):
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    calls = []

    class Store:
        @contextmanager
        def open(self, org_id, *, read_only):
            assert (org_id, read_only) == (1, False)
            yield SimpleNamespace(
                execute=lambda _: SimpleNamespace(fetchall=lambda: [{"id": "current"}]),
                commit=lambda: calls.append("commit"),
            )

    def project(db, _, event):
        calls.append(event.entity_key)
        if len(calls) == 1:
            raise RuntimeError("sensitive provider details")

    monkeypatch.setattr(worker.projection, "project", project)
    with Session(engine) as db:
        db.add(models.Org(id=1, name="Synthetic organization"))
        enqueue(db, 1, Event.PLAN_CHANGED, 10)
        db.commit()

        assert worker.process_one(db, Store())
        db.commit()
        event = db.scalar(select(models.GraphOutbox))
        assert (event.status, event.attempts, event.last_error) == ("pending", 1, "projection_failed")
        assert not worker.process_one(db, Store())

        event.next_attempt_at = None
        db.commit()
        assert worker.process_one(db, Store())
        db.commit()
        assert (event.status, event.attempts, event.last_error) == ("done", 2, None)
        assert worker.health(db, 1)["pending"] == 0
    assert calls == ["10", "10", "commit"]
