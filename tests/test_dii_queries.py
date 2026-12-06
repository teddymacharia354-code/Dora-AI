from contextlib import contextmanager
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.graph.queries import dependencies


def test_dependency_paths_recheck_endpoint_scope():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = models.User(id=1, org_id=1, email="owner@example.invalid", password_hash="synthetic")
        db.add_all([models.Org(id=1, name="Test"), user,
                    models.CloudAccount(id=1, org_id=1, name="Allowed", provider="aws", region="us-east-1")])
        for key, account_id in (("start", 1), ("second", 1), ("hidden", 2)):
            db.add(models.GraphObservedResource(org_id=1, account_id=account_id, graph_key=key, identity=key,
                                                provider="aws", region="us-east-1", type="instance",
                                                identifier=key, observed_at=models.now()))
        for ident, target in ((1, "second"), (2, "hidden")):
            db.add(models.GraphRelationship(id=ident, org_id=1, scope_key="scope", edge_key=target,
                                            source_key="start", target_key=target, relationship="DEPENDS_ON",
                                            evidence={"confidence": "confirmed"}, observed_at=models.now()))
        db.flush()

        class Store:
            @contextmanager
            def open(self, org_id):
                assert org_id == 1
                def execute(query, params):
                    assert params["account"] == 1 and params["workspace"] == 0
                    if "RETURN n.id" in query:
                        rows = [{"id": "start"}]
                    elif params["id"] == "start":
                        rows = [{"target": "second", "evidence": 1}, {"target": "hidden", "evidence": 2}]
                    else:
                        rows = []
                    return SimpleNamespace(fetchall=lambda: rows)
                yield SimpleNamespace(execute=execute)

        result = dependencies(db, user, 1, None, "start", direction="upstream", store=Store())
        assert [item["resource"]["key"] for item in result["paths"]] == ["second"]
        assert result["paths"][0]["path"][0]["evidence"]["confidence"] == "confirmed"
