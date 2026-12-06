from types import SimpleNamespace
import sys

import pytest

from app.graph import schema
from app.graph.identity import resource_key
from app.graph.store import GraphStore, GraphUnavailable


def test_identity_is_scoped_and_preserves_provider_identifier_case():
    key = resource_key("aws", "123", "us-east-1", "s3", "bucket")
    assert key == resource_key("aws", "123", "US-EAST-1", "S3", "bucket")
    assert key != resource_key("aws", "234", "us-east-1", "s3", "bucket")
    assert key != resource_key("aws", "123", "us-east-1", "s3", "Bucket")
    assert resource_key("azure", "SUB", "eastus", "vm", "/A/B") == resource_key(
        "azure", "sub", "eastus", "vm", "/a/b"
    )


def test_invalid_tenant_never_opens_storage(tmp_path):
    store = GraphStore(tmp_path / "graphs")
    for value in ("../2", True, 0, -1):
        with pytest.raises(ValueError):
            with store.open(value, read_only=False):
                pytest.fail("invalid tenant opened")
    assert not store.root.exists()


def test_store_initializes_schema_and_opens_a_fresh_reader(tmp_path, monkeypatch):
    opened = []
    versions = []

    class FakeConnection:
        def __init__(self, path, read_only):
            self.closed = False
            opened.append((path, read_only, self))

        def execute(self, statement, params=None):
            if statement == schema.READ_VERSION:
                return SimpleNamespace(fetchall=lambda: versions)
            assert statement == schema.CREATE_VERSION
            versions.append(params)
            return SimpleNamespace(consume=lambda: None)

        def close(self):
            self.closed = True

    monkeypatch.setitem(sys.modules, "relate", SimpleNamespace(connect=FakeConnection))
    store = GraphStore(tmp_path / "graphs")
    with pytest.raises(GraphUnavailable):
        with store.open(1):
            pytest.fail("missing store opened")
    assert not store.root.exists()

    with store.open(1, read_only=False) as writer:
        assert not writer.closed
    with store.open(1) as reader:
        assert reader is not writer
    assert opened == [(str(store.root / "1"), False, writer), (str(store.root / "1"), True, reader)]
    assert writer.closed and reader.closed

    versions[:] = [{"version": schema.VERSION + 1}]
    with pytest.raises(GraphUnavailable, match="requires a rebuild"):
        with store.open(1):
            pytest.fail("unsupported schema opened")
    assert opened[-1][2].closed


def test_outbox_uses_caller_transaction_and_stores_only_a_reference():
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from app.graph.outbox import Event, enqueue
    from app.models import GraphOutbox, Org

    engine = create_engine("sqlite://")
    Org.__table__.create(engine)
    GraphOutbox.__table__.create(engine)
    with Session(engine) as db:
        db.add(Org(id=1, name="Synthetic tenant"))
        db.commit()
        enqueue(db, 1, Event.PLAN_CHANGED, 42)
        db.flush()
        db.rollback()
        assert db.scalars(select(GraphOutbox)).all() == []
        enqueue(db, 1, Event.PLAN_CHANGED, 42)
        db.commit()
        row = db.scalars(select(GraphOutbox)).one()
        assert (row.event_type, row.entity_key, row.payload, row.status) == (
            "plan_changed", "42", {"version": 1}, "pending"
        )
