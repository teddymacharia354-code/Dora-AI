"""Trust layer: plan comprehension, grounded cost, least privilege, state durability, approvals.

These are the promises an approval makes, so they are tested directly rather than through prose.
"""
import os
import tempfile
from datetime import datetime, timezone

os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "trust.db"))

import pytest

from app import approvals, bindings, contexts, leastprivilege, models, plandiff, pricing, statebackup, windows
from app.db import Base, SessionLocal, engine
from app.planning import plan_digest
from app.security import encrypt_bytes

PLAN_JSON = {
    "resource_changes": [
        {"address": "aws_db_instance.main", "type": "aws_db_instance",
         "change": {"actions": ["delete", "create"], "after_sensitive": {"password": True}, "after": {}}},
        {"address": "aws_s3_bucket.new", "type": "aws_s3_bucket", "change": {"actions": ["create"], "after": {}}},
        {"address": "aws_security_group.sg", "type": "aws_security_group",
         "change": {"actions": ["no-op"], "after": {}}},
    ]
}


def test_plan_diff_explains_replace_downtime_and_data_loss():
    d = plandiff.describe(PLAN_JSON)
    assert d["counts"] == {"create": 1, "update": 0, "replace": 1, "delete": 0}
    assert d["irreversible"] is True
    db = next(r for r in d["resources"] if r["type"] == "aws_db_instance")
    assert db["downtime"] is True and db["data_loss"] is True
    assert "password" in " ".join(db["sensitive_attributes"])
    assert any("holds data" in w for w in d["warnings"])
    assert "replaces 1" in d["plain_summary"]


def test_plan_diff_never_copies_sensitive_values():
    d = plandiff.describe({"resource_changes": [
        {"address": "x", "type": "aws_db_instance",
         "change": {"actions": ["update"], "after": {"password": "hunter2"}, "after_sensitive": {"password": True}}}]})
    assert "hunter2" not in str(d)


def test_grounded_cost_prices_known_resources_and_flags_unknown_ones():
    pj = {"planned_values": {"root_module": {"resources": [
        {"mode": "managed", "type": "aws_instance", "values": {"instance_type": "t3.micro"}},
        {"mode": "managed", "type": "aws_ebs_volume", "values": {"size": 100, "type": "gp3"}},
        {"mode": "managed", "type": "aws_nat_gateway", "values": {}},
        {"mode": "managed", "type": "aws_s3_bucket", "values": {}},
        {"mode": "managed", "type": "aws_mystery_service", "values": {}},
        {"mode": "data", "type": "aws_caller_identity", "values": {}},
    ]}}}
    est = pricing.estimate_from_plan(pj)
    assert est["monthly_usd"] == pytest.approx(round(0.0104 * 730 + 8.0 + 0.045 * 730, 2))
    assert "aws_mystery_service" in est["unpriced"]
    assert "aws_s3_bucket" in est["usage_based"]
    assert est["confidence"] == "partial"
    assert est["range"]["high"] > est["range"]["low"]
    assert est["as_of"] and est["catalog_version"]


def test_cost_is_not_invented_for_other_providers():
    est = pricing.unsupported("azure")
    assert est["supported"] is False and est["monthly_usd"] is None
    assert "will not invent" in est["notes"][0]


def test_least_privilege_is_derived_from_configuration_and_enforced():
    files = {"main.tf": 'resource "aws_s3_bucket" "b" {\n  bucket = "x"\n}\n'
                        'resource "aws_instance" "i" {\n  ami = "ami-1"\n  instance_type = "t3.micro"\n}\n'
                        'resource "aws_mystery" "m" {}\n'}
    derived = leastprivilege.derive_files(files, ["s3:CreateBucket"])
    assert "s3:CreateBucket" in derived["actions"]
    assert "ec2:RunInstances" in derived["actions"]
    assert "aws_mystery" in derived["underivable"]
    assert leastprivilege.outside(derived["actions"], ["s3:*"]) == sorted(
        a for a in derived["actions"] if not a.startswith("s3:"))
    leastprivilege.assert_allowed(["s3:CreateBucket"], ["s3:*"])
    with pytest.raises(leastprivilege.PolicyError):
        leastprivilege.assert_allowed(["ec2:RunInstances"], ["s3:*"])
    doc = leastprivilege.review("aws", derived)["policy"]
    assert doc["Statement"][0]["Action"] == derived["actions"]


def test_change_window_is_timezone_aware():
    cfg = {"enabled": True, "days": [1], "start": "09:00", "end": "17:00", "timezone": "UTC"}
    assert windows.check(cfg, datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc))[0] is True  # Monday
    ok, why = windows.check(cfg, datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc))  # Sunday
    assert ok is False and "Monday" in why
    ok, why = windows.check(cfg, datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc))
    assert ok is False and "09:00" in why
    assert windows.check({"enabled": False}, None)[0] is True


@pytest.fixture()
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as s:
        yield s


def _world(db, *, production=False, users=1):
    org = models.Org(name="Acme", is_personal=False)
    db.add(org)
    db.flush()
    rows = []
    for i in range(users):
        u = models.User(email=f"u{i}@example.com", password_hash="x", org_id=org.id, role="admin",
                        email_verified=True, account_type="organization")
        db.add(u)
        db.flush()
        db.add(models.Membership(user_id=u.id, org_id=org.id, role="owner" if i == 0 else "admin"))
        rows.append(u)
    ws = models.Workspace(org_id=org.id, name="Prod", slug="prod", is_production=production)
    db.add(ws)
    acct = models.CloudAccount(org_id=org.id, provider="aws", name="aws", region="us-east-1",
                               provider_account_id="123456789012", status="active", creds_enc="{}")
    db.add(acct)
    db.commit()
    return org, ws, acct, rows


def _plan(db, org, ws, acct, creator, **tf):
    p = models.Plan(org_id=org.id, account_id=acct.id, created_by=creator.id, title="Change", summary="",
                    actions=[], risks=[], plan_hash="pending", status="proposed", kind="terraform",
                    workspace_id=ws.id, provider="aws", region="us-east-1", tf=tf or {"mode": "apply"})
    db.add(p)
    db.commit()
    p.plan_hash = plan_digest(p)
    db.commit()
    return p


def _policy(db, org, key, value, workspace_id=None):
    db.add(models.Policy(org_id=org.id, workspace_id=workspace_id, key=key, value={"value": value}))
    db.commit()


def test_state_backups_restore_and_export_round_trip(db):
    org, ws, acct, users = _world(db)
    raw = b'{"version":4,"serial":7,"resources":[]}'
    workspace = models.TfWorkspace(org_id=org.id, account_id=acct.id, name="demo", files={},
                                   state_enc=encrypt_bytes(raw), state_serial=7)
    db.add(workspace)
    db.commit()
    row = statebackup.backup(db, workspace, "manual")
    assert row and row.serial == 7
    assert statebackup.rows(db, workspace.id)[0]["location"] == "db"
    exported = statebackup.export_payload(workspace)
    assert exported["state"]["serial"] == 7 and exported["format"].startswith("dora.tfstate")
    workspace.state_enc, workspace.state_serial = None, 0
    db.commit()
    out = statebackup.restore(db, workspace, row.id)
    assert out["serial"] == 7 and workspace.state_enc
    # importing a foreign state document is validated, not trusted
    with pytest.raises(ValueError):
        statebackup.import_payload(db, workspace, {"state": {"nope": True}})
    imported = statebackup.import_payload(db, workspace, {"state": {"version": 4, "serial": 9, "resources": []}})
    assert imported["serial"] == 9


def test_saved_tofu_plan_uses_organization_workspace_for_approval(db):
    org, production, account, users = _world(db, production=True, users=2)
    state = models.TfWorkspace(id=production.id + 100, org_id=org.id, account_id=account.id,
                               name="state-workspace", files={})
    db.add(state)
    db.flush()
    plan = _plan(db, org, state, account, users[0], mode="apply")
    db.add(models.TfArtifact(plan_id=plan.id, files={}, config_hash="synthetic"))
    db.commit()
    assert contexts.plan_workspace_id(db, plan) is None
    assert contexts.can_see_plan(db, users[0], plan)

    plan.tf = {**plan.tf, "organization_workspace_id": production.id}
    assert plan_digest(plan) != plan.plan_hash
    plan.plan_hash = plan_digest(plan)
    db.commit()
    _policy(db, org, "production_approvals_required", 2, workspace_id=production.id)
    assert approvals.checks(db, plan)["production"] is True
    first = approvals.approve(db, users[0], plan.id, plan.plan_hash)
    assert first["pending"] and first["job_id"] is None
    assert approvals.approve(db, users[1], plan.id, plan.plan_hash)["job_id"]


def test_worker_binding_uses_active_membership_and_organization_workspace(db):
    org, workspace, account, users = _world(db)
    user = users[0]
    personal = models.Org(name="Other context")
    db.add(personal)
    db.flush()
    user.org_id = personal.id
    account.workspace_id = workspace.id
    state = models.TfWorkspace(id=workspace.id + 100, org_id=org.id, account_id=account.id,
                               name="state-workspace", files={})
    db.add_all([state, models.WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="lead")])
    db.flush()
    plan = _plan(db, org, state, account, user, organization_workspace_id=workspace.id)
    bindings.assert_plan_binding(db, plan, account)
    member = db.query(models.Membership).filter_by(org_id=org.id, user_id=user.id).one()
    member.status = "removed"
    db.commit()
    with pytest.raises(bindings.BindingError, match="no longer in the organization"):
        bindings.assert_plan_binding(db, plan, account)


def test_paused_deployment_refuses_even_authorized_approval(db, monkeypatch):
    org, workspace, account, users = _world(db)
    plan = _plan(db, org, workspace, account, users[0])
    assert contexts.can_approve(db, users[0], plan)[0]
    monkeypatch.setattr(approvals.settings, "infra_execution_paused", True)
    with pytest.raises(approvals.ApprovalError) as failure:
        approvals.approve(db, users[0], plan.id, plan.plan_hash)
    assert failure.value.status == 503
    assert plan.status == "proposed"
    assert db.query(models.PlanApproval).count() == 0
    assert db.query(models.Job).count() == 0


def test_execution_approval_stops_after_quorum_lost_or_org_block(db):
    org, workspace, account, users = _world(db, production=True, users=2)
    owner, admin = users
    db.add(models.WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="lead"))
    _policy(db, org, "production_approvals_required", 2)
    _policy(db, org, "production_approvals_required", 1, workspace_id=workspace.id)
    plan = _plan(db, org, workspace, account, owner, mode="apply")
    assert approvals.approve(db, owner, plan.id, plan.plan_hash)["pending"]
    assert approvals.approve(db, admin, plan.id, plan.plan_hash)["job_id"]
    approvals.require_execution_approval(db, plan)

    member = db.query(models.Membership).filter_by(org_id=org.id, user_id=owner.id).one()
    member.status = "removed"
    db.commit()
    with pytest.raises(RuntimeError, match="approval requirements"):
        approvals.require_execution_approval(db, plan)

    _policy(db, org, "block_production_changes", True)
    _policy(db, org, "block_production_changes", False, workspace_id=workspace.id)
    with pytest.raises(RuntimeError, match="no longer has permission"):
        approvals.require_execution_approval(db, plan)


def test_production_plan_needs_two_distinct_approvers(db):
    org, ws, acct, users = _world(db, production=True, users=2)
    _policy(db, org, "production_approvals_required", 2)
    p = _plan(db, org, ws, acct, users[0])
    first = approvals.approve(db, users[0], p.id, p.plan_hash)
    assert first["pending"] is True and first["approvals"] == 1
    with pytest.raises(approvals.ApprovalError):
        approvals.approve(db, users[0], p.id, p.plan_hash)  # cannot count twice
    second = approvals.approve(db, users[1], p.id, p.plan_hash)
    assert second["pending"] is False and second["job_id"]
    db.refresh(p)
    assert p.status == "approved" and p.approved_by == users[1].id
    assert db.query(models.Job).filter_by(plan_id=p.id).count() == 1


def test_cost_budget_needs_an_explicit_over_budget_phrase(db):
    org, ws, acct, users = _world(db)
    _policy(db, org, "cost_budget_usd", 10)
    p = _plan(db, org, ws, acct, users[0], mode="apply", cost={"monthly_usd": 42.5})
    p.needs_confirm = False
    db.commit()
    with pytest.raises(approvals.ApprovalError) as e:
        approvals.approve(db, users[0], p.id, p.plan_hash)
    assert e.value.status == 400 and "budget" in e.value.msg.lower()
    out = approvals.approve(db, users[0], p.id, p.plan_hash, confirm=f"APPROVE {p.id} OVER BUDGET")
    assert out["pending"] is False and out["job_id"]


def test_allowlist_is_rechecked_when_a_plan_is_approved(db):
    org, ws, acct, users = _world(db)
    _policy(db, org, "allowed_actions", ["s3:*"])
    p = _plan(db, org, ws, acct, users[0], mode="apply",
              least_privilege={"actions": ["ec2:RunInstances"], "types": ["aws_instance"]})
    p.needs_confirm = False
    db.commit()
    # Proposed while s3-only was allowed would have been rejected earlier; a policy tightened after the plan was
    # drafted must still block the approval.
    with pytest.raises(approvals.ApprovalError) as e:
        approvals.approve(db, users[0], p.id, p.plan_hash)
    assert e.value.status == 409 and "ec2:RunInstances" in e.value.msg
    row = db.query(models.Policy).filter_by(org_id=org.id, key="allowed_actions").first()
    row.value = {"value": ["ec2:*"]}
    db.commit()
    assert approvals.approve(db, users[0], p.id, p.plan_hash)["job_id"]


def test_segregation_of_duties_blocks_the_proposer(db):
    org, ws, acct, users = _world(db, users=2)
    _policy(db, org, "segregation_of_duties", True)
    p = _plan(db, org, ws, acct, users[0])
    with pytest.raises(approvals.ApprovalError) as e:
        approvals.approve(db, users[0], p.id, p.plan_hash)
    assert e.value.status == 403
    assert approvals.approve(db, users[1], p.id, p.plan_hash)["job_id"]


def test_change_window_blocks_production_approval_outside_hours(db):
    org, ws, acct, users = _world(db, production=True)
    _policy(db, org, "change_window", {"enabled": True, "days": [1, 2, 3, 4, 5], "start": "00:00",
                                      "end": "23:59", "timezone": "Pacific/Kiritimati"})
    p = _plan(db, org, ws, acct, users[0])
    info = approvals.checks(db, p)
    # The window is open almost all day in that timezone; whichever way the test runs, the requirement is reported
    # and an approval never silently bypasses it.
    assert "change_window_ok" in info and info["change_window"]
    if info["change_window_ok"]:
        assert approvals.approve(db, users[0], p.id, p.plan_hash)["job_id"]
    else:
        with pytest.raises(approvals.ApprovalError):
            approvals.approve(db, users[0], p.id, p.plan_hash)
