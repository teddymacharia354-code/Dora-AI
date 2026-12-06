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


def test_verify_reports_missing_extra_and_stale_nodes():
    from app.graph import projection

    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        org = models.Org(id=1, name="Synthetic organization")
        db.add_all([org, models.Workspace(id=2, org_id=1, name="Test", slug="test")])
        db.flush()
        rows = [
            {"id": "1", "labels": ["DoraEntity", "Organization"], "properties": {"id": "1", "unexpected": True}},
            {"id": "4", "labels": ["DoraEntity", "Workspace"], "properties": {"id": "4"}},
        ]
        connection = SimpleNamespace(execute=lambda query, params: SimpleNamespace(
            fetchall=lambda: rows if "labels(n)" in query else [],
        ))
        result = projection.verify(db, connection, org)
        assert (result["missing_nodes"], result["extra_nodes"], result["stale_nodes"]) == (1, 1, 1)
        assert not result["truncated"]


def test_purge_requires_closed_org_and_leaves_canonical_rows(tmp_path):
    import pytest

    from app.graph.store import GraphStore

    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    root = tmp_path / "graphs"
    root.mkdir(mode=0o700)
    tenant = root / "1"
    tenant.mkdir(mode=0o700)
    (tenant / "snapshot").write_text("synthetic content")
    store = GraphStore(root)

    with Session(engine) as db:
        org = models.Org(id=1, name="Synthetic organization")
        db.add(org)
        enqueue(db, 1, Event.PLAN_CHANGED, 10)
        db.commit()
        with pytest.raises(ValueError, match="Only a closed organization"):
            worker.purge_closed(db, store, 1)
        assert tenant.is_dir()

        org.deleted_at = models.now()
        db.commit()
        worker.purge_closed(db, store, 1)
        worker.purge_closed(db, store, 1)
        db.commit()
        assert not tenant.exists()
        assert db.get(models.Org, 1).deleted_at is not None
        assert db.scalars(select(models.GraphOutbox)).all() == []
