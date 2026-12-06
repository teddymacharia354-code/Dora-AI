from contextlib import contextmanager
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.graph.identity import native_account_key
from app.graph.queries import dependencies


def test_dependency_paths_recheck_endpoint_scope():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = models.User(id=1, org_id=1, email="owner@example.invalid", password_hash="synthetic")
        db.add_all([models.Org(id=1, name="Test"), user,
                    models.CloudAccount(id=1, org_id=1, name="Allowed", provider="aws", region="us-east-1",
                                        provider_account_id="account-one")])
        for key, account_id in (("start", 1), ("second", 1), ("hidden", 2)):
            db.add(models.GraphObservedResource(org_id=1, account_id=account_id, graph_key=key, identity=key,
                                                provider="aws", region="us-east-1", type="instance",
                                                native_account_key=native_account_key("aws", "account-one"),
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

        import pytest
        from fastapi import HTTPException
        account = db.get(models.CloudAccount, 1)
        account.provider_account_id = "rebound-account"
        db.flush()
        with pytest.raises(HTTPException) as exc:
            dependencies(db, user, 1, None, "start", direction="upstream", store=Store())
        assert exc.value.status_code == 404


def test_shared_dependencies_keeps_both_paths_and_their_freshness(monkeypatch):
    from app.graph import queries

    upstream = {
        "a": {"paths": [{"resource": {"key": "shared"}, "path": ["from-a"]}],
              "freshness": "observed_snapshot", "truncated": False},
        "b": {"paths": [{"resource": {"key": "shared"}, "path": ["from-b"]}],
              "freshness": "stale", "truncated": False},
    }
    monkeypatch.setattr(queries, "dependencies", lambda db, user, account_id, workspace_id, key, **kwargs: upstream[key])
    result = queries.shared_dependencies(None, None, 1, None, "a", "b")
    assert result == {"resources": [{"resource": {"key": "shared"}, "first_path": ["from-a"],
                                     "second_path": ["from-b"]}], "freshness": "stale", "truncated": False}
