import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import models, projects_api


def test_project_lifecycle_and_scope():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        org = models.Org(name="Engineering", is_personal=False)
        foreign = models.Org(name="Other", is_personal=False)
        db.add_all([org, foreign])
        db.flush()
        owner = models.User(org_id=org.id, email="owner@example.invalid", password_hash="test", role="admin")
        viewer = models.User(org_id=org.id, email="viewer@example.invalid", password_hash="test", role="viewer")
        outsider = models.User(org_id=foreign.id, email="outside@example.invalid", password_hash="test", role="admin")
        workspace = models.Workspace(org_id=org.id, name="Team", slug="team")
        db.add_all([owner, viewer, outsider, workspace])
        db.flush()

        private = projects_api.create(projects_api.CreateProject(name="Private project"), owner, db)
        shared = projects_api.create(
            projects_api.CreateProject(name="Team project", workspace_id=workspace.id), owner, db,
        )
        for user, record in ((viewer, private), (outsider, shared)):
            with pytest.raises(HTTPException) as exc:
                projects_api.detail(record["id"], user, db)
            assert exc.value.status_code == 404

        assert projects_api.detail(shared["id"], viewer, db)["name"] == "Team project"
        data = projects_api.EditProject(name="Team project", archived=True)
        with pytest.raises(HTTPException) as exc:
            projects_api.update(shared["id"], data, viewer, db)
        assert exc.value.status_code == 403
        projects_api.update(shared["id"], data, owner, db)
        assert projects_api.projects(workspace.id, False, "", 0, owner, db)["items"] == []
        assert projects_api.projects(workspace.id, True, "Team", 0, owner, db)["items"][0]["id"] == shared["id"]
        assert not db.scalars(select(models.TfWorkspace)).all()
