"""DII access rules: an organization-wide connection follows workspace visibility, a workspace connection does not."""
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.graph.access import scoped_account
from app.graph.impact import report


def _db():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    db = Session(engine)
    db.add_all([
        models.Org(id=1, name="Synthetic organization", is_personal=False),
        models.Workspace(id=1, org_id=1, name="One", slug="one"),
        models.Workspace(id=2, org_id=1, name="Two", slug="two"),
        models.Workspace(id=3, org_id=1, name="Three", slug="three"),
        models.WorkspaceMember(workspace_id=3, user_id=99, role="developer"),
        models.User(id=1, org_id=1, email="owner@example.invalid", password_hash="synthetic", role="admin"),
        models.User(id=2, org_id=1, email="developer@example.invalid", password_hash="synthetic", role="developer"),
        models.CloudAccount(id=1, org_id=1, name="Organization", provider="aws", region="us-east-1",
                            provider_account_id="111111111111", status="active", connection_state="connected"),
        models.CloudAccount(id=2, org_id=1, name="Workspace two", provider="aws", region="us-east-1",
                            provider_account_id="222222222222", status="active", connection_state="connected",
                            workspace_id=2),
        models.CloudAccount(id=3, org_id=1, name="Private", provider="aws", region="us-east-1",
                            provider_account_id="333333333333", status="active", connection_state="connected",
                            owner_user_id=99, shared=False),
    ])
    db.flush()
    return db


def _plan(db, ident, account_id, workspace_id):
    db.add(models.Plan(id=ident, org_id=1, account_id=account_id, created_by=99, title="Synthetic plan",
                       actions=[], plan_hash="0" * 64, kind="terraform", tf={}, workspace_id=workspace_id))
    db.flush()
    return db.get(models.Plan, ident)


def test_organization_wide_connection_is_usable_from_a_visible_workspace():
    db = _db()
    try:
        user = db.get(models.User, 1)
        assert scoped_account(db, user, 1, None).id == 1
        assert scoped_account(db, user, 1, 1).id == 1
        assert scoped_account(db, user, 2, 2).id == 2
        developer = db.get(models.User, 2)
        assert scoped_account(db, developer, 1, 1).id == 1
        with pytest.raises(HTTPException):
            scoped_account(db, developer, 1, 3)  # a workspace this member cannot see
        for workspace in (None, 1):
            with pytest.raises(HTTPException) as exc:
                scoped_account(db, user, 2, workspace)
            assert exc.value.status_code == 404
    finally:
        db.close()


def test_note_input_is_typed_and_bounded():
    from pydantic import ValidationError

    from app.graph.api import NoteIn

    assert NoteIn(note="Observed dependency").note == "Observed dependency"
    for value in ("", "x" * 1001):
        with pytest.raises(ValidationError):
            NoteIn(note=value)


def test_plan_impact_follows_plan_visibility_and_workspace_scope():
    db = _db()
    try:
        user = db.get(models.User, 1)
        organization_plan = _plan(db, 1, 1, 1)
        workspace_plan = _plan(db, 2, 2, 2)
        wrong_scope = _plan(db, 3, 2, 1)
        private_account = _plan(db, 4, 3, 1)

        # A plan created by another member is reviewable by the organization, as its details already are.
        assert report(db, user, organization_plan.id, None)["status"] == "no_saved_change_targets"
        assert report(db, user, organization_plan.id, 1)["status"] == "no_saved_change_targets"
        assert report(db, user, workspace_plan.id, 2)["status"] == "no_saved_change_targets"
        assert report(db, user, workspace_plan.id, None)["status"] == "no_saved_change_targets"

        for plan, workspace in ((workspace_plan, 1), (wrong_scope, None), (private_account, 1)):
            with pytest.raises(HTTPException) as exc:
                report(db, user, plan.id, workspace)
            assert exc.value.status_code == 404
    finally:
        db.close()
