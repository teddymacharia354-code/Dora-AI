"""Exercise the real embedded Relate engine: projection, outbox processing, traversal and verification.

Skipped when the native wheel is not installed; the rest of the DII tests never need it.
"""
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

import pytest

pytest.importorskip("relate")

from app import models  # noqa: E402
from app.graph import worker  # noqa: E402
from app.graph.identity import native_account_key  # noqa: E402
from app.graph.outbox import Event, enqueue  # noqa: E402
from app.graph.queries import dependencies, inventory  # noqa: E402
from app.graph.store import GraphStore  # noqa: E402


def test_real_projection_traversal_and_verification(tmp_path):
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    store = GraphStore(tmp_path / "graphs")
    with Session(engine) as db:
        db.add_all([
            models.Org(id=1, name="Synthetic organization"),
            models.Workspace(id=1, org_id=1, name="Synthetic workspace", slug="synthetic"),
            models.User(id=1, org_id=1, email="owner@example.invalid", password_hash="synthetic", role="admin"),
            models.CloudAccount(id=1, org_id=1, name="Synthetic AWS", provider="aws", region="us-east-1",
                                provider_account_id="123", status="active", connection_state="connected"),
        ])
        db.flush()
        key = native_account_key("aws", "123")
        for graph_key, kind in (("vpc-key", "vpc"), ("subnet-key", "subnet")):
            db.add(models.GraphObservedResource(org_id=1, account_id=1, graph_key=graph_key, identity=graph_key,
                                                provider="aws", region="us-east-1", type=kind,
                                                identifier=graph_key, native_account_key=key,
                                                observed_at=models.now()))
        db.add(models.GraphRelationship(id=1, org_id=1, scope_key="scope", edge_key="edge", source_key="subnet-key",
                                        target_key="vpc-key", relationship="ATTACHED_TO",
                                        evidence={"method": "provider_inventory", "field": "VpcId",
                                                  "confidence": "confirmed", "source": "aws", "version": 1},
                                        observed_at=models.now()))
        for event, ident in ((Event.OBSERVATION_CHANGED, 1), (Event.OBSERVATION_CHANGED, 2),
                             (Event.RELATIONSHIP_CHANGED, 1)):
            enqueue(db, 1, event, ident)
        db.commit()

        for _ in range(3):
            assert worker.process_one(db, store)
            db.commit()
        assert [event.status for event in db.scalars(select(models.GraphOutbox)).all()] == ["done"] * 3
        assert worker.health(db, 1)["pending"] == 0
        assert not any(worker.verify(db, store, 1).values())

        user = db.get(models.User, 1)
        found = inventory(db, user, 1, None)
        assert {row["kind"] for row in found["resources"]} == {"vpc", "subnet"}
        paths = dependencies(db, user, 1, None, "subnet-key", direction="upstream", store=store)
        assert [item["resource"]["key"] for item in paths["paths"]] == ["vpc-key"]
        # An organization-wide connection is usable from a workspace; its observations stay in the account scope.
        in_workspace = dependencies(db, user, 1, 1, "subnet-key", direction="upstream", store=store)
        assert [item["resource"]["key"] for item in in_workspace["paths"]] == ["vpc-key"]
        assert paths["paths"][0]["path"][0]["evidence"]["field"] == "VpcId"
        assert paths["freshness"] == "observed_snapshot"
