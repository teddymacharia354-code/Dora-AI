import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import knowledge_api as library, models


def test_workspace_publication_and_immutable_revisions():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        org = models.Org(name="Engineering", is_personal=False)
        db.add(org)
        db.flush()
        owner = models.User(org_id=org.id, email="owner@example.invalid", password_hash="test", role="admin")
        reader = models.User(org_id=org.id, email="reader@example.invalid", password_hash="test", role="viewer")
        workspace = models.Workspace(org_id=org.id, name="Team", slug="team")
        db.add_all([owner, reader, workspace])
        db.flush()
        item = library.create(library.CreateInput(title="Runbook", content="First version", workspace_id=workspace.id),
                              owner, db)
        ident = item["id"]
        with pytest.raises(HTTPException) as exc:
            library.detail(ident, None, reader, db)
        assert exc.value.status_code == 404
        library.edit(ident, library.EditInput(title="Runbook", content="Second version", expected_revision=1), owner, db)
        assert library.detail(ident, 1, owner, db)["content"] == "First version"

        def move(before, after):
            return library.transition(ident, library.TransitionInput(expected_revision=2, expected_status=before,
                                                                   status=after), owner, db)

        move("draft", "in_review")
        move("in_review", "published")
        assert library.detail(ident, None, reader, db)["content"] == "Second version"
        with pytest.raises(HTTPException) as exc:
            library.detail(ident, 1, reader, db)
        assert exc.value.status_code == 404
        move("published", "archived")
        assert library.items(workspace.id, "", 0, reader, db)["items"] == []
