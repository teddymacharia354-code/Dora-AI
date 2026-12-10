import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models, resource_inventory


def test_inventory_excludes_resources_from_hidden_workspaces():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        org = models.Org(name="Test", is_personal=False)
        db.add(org)
        db.flush()
        owner = models.User(org_id=org.id, email="owner@example.invalid", password_hash="test", role="admin")
        reader = models.User(org_id=org.id, email="reader@example.invalid", password_hash="test", role="viewer")
        workspace = models.Workspace(org_id=org.id, name="Private", slug="private")
        account = models.CloudAccount(org_id=org.id, name="Shared", provider="aws", region="us-east-1")
        db.add_all([owner, reader, workspace, account])
        db.flush()
        db.add(models.WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="lead"))
        chat = models.Conversation(org_id=org.id, user_id=owner.id, workspace_id=workspace.id)
        db.add(chat)
        db.flush()
        values = {"org_id": org.id, "account_id": account.id, "provider": "aws", "type": "instance"}
        shared = models.Resource(name="Visible", **values)
        hidden = models.Resource(name="Hidden", conversation_id=chat.id, **values)
        db.add_all([shared, hidden])
        db.flush()
        records = resource_inventory.resources(None, "", None, "", "", "", 1, reader, db)
        assert [row["name"] for row in records["items"]] == ["Visible"]
        with pytest.raises(HTTPException) as exc:
            resource_inventory.detail(hidden.id, reader, db)
        assert exc.value.status_code == 404
        assert resource_inventory.detail(hidden.id, owner, db)["conversation_id"] == chat.id
        ordered = resource_inventory.resources(None, "", None, "", "", "", 1, owner, db, sort="name")
        assert [row["name"] for row in ordered["items"]] == ["Hidden", "Visible"]
