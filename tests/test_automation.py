"""Automation: authorization, lifecycle, scheduling, execution, approvals and isolation.

These tests use a real SQLite database and the real engine. Cloud calls are the only thing simulated (the provider
inspect function and the AI layer are monkeypatched); scheduling, persistence, leases, validation, approval
reconciliation and HTTP authorization are the production code paths.
"""
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone

os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "automation.db"))

import pytest
from fastapi.testclient import TestClient

from app import automation_ai, automation_api, automation_engine, automation_spec, contexts, models
from app.db import Base, SessionLocal, engine
from app.main import app
from app.security import create_token, encrypt_json

GOOD = "correct-horse-battery"


@pytest.fixture()
def client():
    from app import authcore
    authcore.ip_limiter.reset()  # the limiter is process-wide; tests register from the same test address
    authcore.login_limiter.reset()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def register(c, email="owner@example.com"):
    r = c.post("/api/auth/register", json={"email": email, "password": GOOD, "password_confirm": GOOD})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def auth(t):
    return {"Authorization": f"Bearer {t}"}


def account_for(token, provider="aws", region="us-east-1", shared=True):
    """Insert a verified cloud account directly (the connection flow is covered by its own tests)."""
    with SessionLocal() as db:
        user = db.query(models.User).order_by(models.User.id).first()
        acct = models.CloudAccount(
            org_id=user.org_id, provider=provider, name=f"{provider} test account", region=region,
            provider_account_id="123456789012", status="active", connection_state="connected",
            creds_enc=encrypt_json({"access_key_id": "AKIA" + "A" * 16, "secret_access_key": "s" * 20,
                                    "region": region}), owner_user_id=user.id, shared=shared)
        db.add(acct)
        db.commit()
        return acct.id, user.org_id, user.id


def definition(**kw):
    d = {"name": "Daily EC2 health check", "description": "Reads instances and reports.",
         "provider": "aws", "region": "us-east-1", "permission_level": 1,
         "scope": {"targets": ["ec2"]},
         "trigger": {"kind": "schedule", "schedule": {"kind": "daily", "time": "08:00", "timezone": "UTC"}},
         "steps": [{"type": "inspect", "target": "ec2"}, {"type": "report"}]}
    d.update(kw)
    return d


def make(c, token, d=None, activate=True):
    acct_id, org_id, uid = account_for(token)
    body = definition(**(d or {}))
    body["account_id"] = acct_id
    r = c.post("/api/automations", headers=auth(token), json={"definition": body, "activate": activate})
    assert r.status_code == 200, r.text
    return r.json(), acct_id


# ---------------------------------------------------------------- authorization
def test_requires_authentication(client):
    assert client.get("/api/automations").status_code == 401
    assert client.post("/api/automations", json={"definition": definition()}).status_code == 401


def test_automations_are_isolated_between_organizations(client):
    a_token = register(client, "a@example.com")
    a, _ = make(client, a_token)
    b_token = register(client, "b@example.com")
    assert client.get(f"/api/automations/{a['id']}", headers=auth(b_token)).status_code == 404
    assert client.post(f"/api/automations/{a['id']}/run", headers=auth(b_token)).status_code == 404
    assert client.get("/api/automations", headers=auth(b_token)).json()["items"] == []


def test_manual_retry_preserves_the_failed_run_and_queues_only_readonly_runs(client):
    token = register(client)
    auto, _ = make(client, token)
    headers = auth(token)
    response = client.post(f"/api/automations/{auto['id']}/run", headers=headers)
    run_id = response.json()["run"]["id"]
    with SessionLocal() as db:
        previous = db.get(models.AutomationRun, run_id)
        previous.status = "failed"
        db.get(models.Automation, auto["id"]).active_run_id = None
        db.commit()
    path = f"/api/automation-runs/{run_id}"
    assert client.get(path, headers=headers).json()["can_retry"] is True
    other = register(client, "outsider@example.com")
    assert client.post(path + "/retry", headers=auth(other)).status_code == 404
    result = client.post(path + "/retry", headers=headers)
    assert result.status_code == 200, result.text
    assert result.json()["run"]["id"] != run_id
    assert result.json()["run"]["status"] == "queued"
    assert client.get(path, headers=headers).json()["status"] == "failed"
    assert client.post(path + "/retry", headers=headers).status_code == 409
    with SessionLocal() as db:
        automation = db.get(models.Automation, auto["id"])
        automation.active_run_id = None
        automation.permission_level = 3
        db.commit()
    assert client.post(path + "/retry", headers=headers).status_code == 409


def test_list_is_limited_to_workspaces_the_member_can_see(client):
    owner_token = register(client, "visibility-owner@example.com")
    acct_id, org_id, owner_id = account_for(owner_token)
    with SessionLocal() as db:
        owner = db.get(models.User, owner_id)
        alpha = models.Workspace(org_id=org_id, name="Alpha", slug="alpha", created_by=owner.id)
        beta = models.Workspace(org_id=org_id, name="Beta", slug="beta", created_by=owner.id)
        db.add_all([alpha, beta])
        db.flush()
        dev = models.User(email="visibility-dev@example.com", password_hash="x", org_id=org_id,
                          role="developer", email_verified=True)
        db.add(dev)
        db.flush()
        db.add(models.Membership(user_id=dev.id, org_id=org_id, role="developer"))
        # Both workspaces have explicit members, so the developer (only in Alpha) cannot see Beta.
        db.add_all([models.WorkspaceMember(workspace_id=alpha.id, user_id=dev.id, role="lead"),
                    models.WorkspaceMember(workspace_id=beta.id, user_id=owner.id, role="lead")])
        made = {}
        for ws, name in ((alpha.id, "Alpha audit"), (beta.id, "Beta audit"), (None, "Org-wide audit")):
            auto = models.Automation(org_id=org_id, workspace_id=ws, account_id=acct_id, created_by=owner.id,
                                     name=name, description="", permission_level=1, definition=definition(),
                                     version=1, status="active")
            db.add(auto)
            db.flush()
            run = models.AutomationRun(automation_id=auto.id, org_id=org_id, workspace_id=ws,
                                       account_id=acct_id, version=1, trigger="manual", status="failed",
                                       summary=f"{name} summary", error=f"{name} error", findings=[])
            db.add(run)
            db.flush()
            made[name] = {"automation": auto.id, "run": run.id}
        db.commit()
        alpha_id, beta_id, dev_id = alpha.id, beta.id, dev.id
    dev_token = create_token(dev_id, org_id)
    out = client.get("/api/automations", headers=auth(dev_token)).json()
    assert {i["name"] for i in out["items"]} == {"Alpha audit", "Org-wide audit"}
    assert out["stats"]["total"] == 2
    assert out["stats"]["failed_runs_7d"] == 2  # Alpha and the org-wide automation only
    assert {r["automation_name"] for r in out["recent_runs"]} == {"Alpha audit", "Org-wide audit"}
    blob = str(out)
    assert "Beta audit" not in blob and "Beta audit error" not in blob
    # An explicitly requested invisible workspace is refused, not silently filtered.
    assert client.get(f"/api/automations?workspace_id={beta_id}", headers=auth(dev_token)).status_code == 404
    # Detail endpoints carry the same visibility rule, so a workspace id or run id cannot be used to bypass the list.
    assert client.get(f"/api/automations/{made['Beta audit']['automation']}",
                      headers=auth(dev_token)).status_code == 404
    assert client.get(f"/api/automations/{made['Beta audit']['automation']}/runs",
                      headers=auth(dev_token)).status_code == 404
    assert client.get(f"/api/automation-runs/{made['Beta audit']['run']}",
                      headers=auth(dev_token)).status_code == 404
    assert client.post(f"/api/automation-runs/{made['Beta audit']['run']}/cancel",
                       headers=auth(dev_token)).status_code == 404
    assert client.get(f"/api/automation-runs/{made['Alpha audit']['run']}",
                      headers=auth(dev_token)).status_code == 200
    narrowed = client.get(f"/api/automations?workspace_id={alpha_id}", headers=auth(dev_token)).json()
    assert [i["name"] for i in narrowed["items"]] == ["Alpha audit"]
    assert narrowed["stats"]["failed_runs_7d"] == 1


def test_workspace_policy_can_switch_automation_off(client):
    token = register(client)
    acct_id, org_id, _ = account_for(token)
    client.put(f"/api/orgs/{org_id}/policies", headers=auth(token),
               json={"key": "automation_enabled", "value": False})
    body = definition(account_id=acct_id)
    r = client.post("/api/automations", headers=auth(token), json={"definition": body})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "automation_disabled"


# ---------------------------------------------------------------- templates
def test_template_library_is_backend_executable(client):
    token = register(client)
    r = client.get("/api/automation-templates", headers=auth(token))
    assert r.status_code == 200
    cats = r.json()["categories"]
    assert len(cats) >= 6
    seen = 0
    for cat in cats:
        for t in cat["templates"]:
            seen += 1
            clean, errors = automation_spec.validate_definition(t["definition"], provider="aws")
            assert errors == [], (t["key"], errors)
            assert clean["steps"], t["key"]
            if t["read_only"]:
                assert clean["permission_level"] == 1
            assert t["schedule_text"]
    assert seen >= 9
    assert all(t["definition"]["steps"] for c in cats for t in c["templates"])


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize("mutate", [
    {"steps": [{"type": "shell", "target": "ec2"}]},
    {"steps": [{"type": "inspect", "target": "not_a_target"}, {"type": "report"}]},
    {"permission_level": 1, "steps": [{"type": "propose_plan", "workspace": "auto", "intent": "make it private"},
                                      {"type": "report"}]},
    # a plan step with no declared scope has nothing to enforce at planning time
    {"permission_level": 2, "scope": {"targets": []},
     "steps": [{"type": "propose_plan", "workspace": "auto", "intent": "make it private"}, {"type": "report"}]},
    # the declared scope is the read boundary the console shows, so inspect steps may not go beyond it
    {"scope": {"targets": ["s3"]},
     "steps": [{"type": "inspect", "target": "ec2"}, {"type": "report"}]},
    # and a read-only automation must declare the targets it reads at all
    {"scope": {"targets": []},
     "steps": [{"type": "inspect", "target": "ec2"}, {"type": "report"}]},
    {"steps": [{"type": "inspect", "target": "ec2"}]},  # no report/notify/plan: produces nothing readable
    {"name": ""},
])
def test_invalid_definitions_are_rejected(client, mutate):
    token = register(client)
    acct_id, _, _ = account_for(token)
    body = definition(**mutate)
    body["account_id"] = acct_id
    r = client.post("/api/automations", headers=auth(token), json={"definition": body})
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["errors"]


def test_the_declared_scope_covers_every_inspected_target(client):
    token = register(client, "read-scope@example.com")
    acct_id, _, _ = account_for(token)
    body = definition(scope={"targets": ["ec2", "s3"]},
                      steps=[{"type": "inspect", "target": "ec2"},
                             {"type": "inspect", "target": "s3"}, {"type": "report"}])
    body["account_id"] = acct_id
    r = client.post("/api/automations", headers=auth(token), json={"definition": body})
    assert r.status_code == 200, r.text
    # The scope the console shows is the scope the definition reads, no wider and no narrower.
    assert set(r.json()["targets"]) == {"EC2 instances", "S3 buckets"}
    # Narrowing the scope below what the steps read is refused, so the shown scope cannot understate the reads.
    body["scope"] = {"targets": ["ec2"]}
    r = client.post("/api/automations", headers=auth(token), json={"definition": body})
    assert r.status_code == 422, r.text
    assert any("outside the declared scope" in e for e in r.json()["detail"]["errors"])


def test_creating_without_an_account_is_refused(client):
    token = register(client)
    r = client.post("/api/automations", headers=auth(token), json={"definition": definition()})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "account_required"


def test_ai_design_is_honest_without_a_provider(client, monkeypatch):
    token = register(client)
    acct_id, _, _ = account_for(token)
    monkeypatch.setattr(automation_ai, "available", lambda: False)
    r = client.post("/api/automations/design", headers=auth(token),
                    json={"request": "Every morning inspect my EC2 instances and report", "account_id": acct_id})
    assert r.status_code == 503
    assert "AI provider" in r.json()["detail"]["message"]


# ---------------------------------------------------------------- lifecycle
def test_lifecycle_create_activate_pause_resume_run_duplicate_delete(client):
    token = register(client)
    a, _ = make(client, token, activate=False)
    assert a["status"] == "draft" and a["next_run_at"] is None
    # a draft cannot be run
    assert client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).status_code == 409
    act = client.post(f"/api/automations/{a['id']}/activate", headers=auth(token)).json()
    assert act["status"] == "active" and act["next_run_at"]
    paused = client.post(f"/api/automations/{a['id']}/pause", headers=auth(token)).json()
    assert paused["status"] == "paused" and paused["next_run_at"] is None
    assert client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).status_code == 200
    resumed = client.post(f"/api/automations/{a['id']}/resume", headers=auth(token)).json()
    assert resumed["status"] == "active" and resumed["next_run_at"]
    dup = client.post(f"/api/automations/{a['id']}/duplicate", headers=auth(token)).json()
    assert dup["status"] == "draft" and dup["id"] != a["id"]
    deleted = client.delete(f"/api/automations/{dup['id']}", headers=auth(token))
    assert deleted.status_code == 200
    assert client.get(f"/api/automations/{dup['id']}", headers=auth(token)).status_code == 404


def test_cannot_run_two_runs_at_once(client):
    token = register(client)
    a, _ = make(client, token)
    assert client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).status_code == 200
    r = client.post(f"/api/automations/{a['id']}/run", headers=auth(token))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_running"


def test_edit_requires_no_running_run_and_bumps_version(client):
    token = register(client)
    a, _ = make(client, token)
    body = dict(client.get(f"/api/automations/{a['id']}", headers=auth(token)).json()["definition"])
    body["name"] = "Renamed automation"
    r = client.put(f"/api/automations/{a['id']}", headers=auth(token), json={"definition": body})
    assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["name"] == "Renamed automation"
    with SessionLocal() as db:
        versions = db.query(models.AutomationVersion).filter_by(automation_id=a["id"]).count()
        assert versions == 2


def test_run_cancel_is_persisted(client):
    token = register(client)
    a, _ = make(client, token)
    run = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]
    with SessionLocal() as db:  # the step rows a claimed run would already have
        row = db.get(models.AutomationRun, run["id"])
        automation_engine._ensure_steps(db, row, automation_engine._definition(db, row))
        db.commit()
    r = client.post(f"/api/automation-runs/{run['id']}/cancel", headers=auth(token))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    with SessionLocal() as db:
        auto = db.get(models.Automation, a["id"])
        assert auto.active_run_id is None
        assert db.get(models.AutomationRun, run["id"]).cancel_requested is True
        # Work that will never run is not left looking pending in the console.
        statuses = {s.status for s in db.query(models.AutomationStep).filter_by(run_id=run["id"]).all()}
        assert statuses == {"skipped"}


def test_cancelled_run_keeps_the_attempt_error_separate_from_the_cancel_reason(client):
    token = register(client)
    a, _ = make(client, token)
    run = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]
    with SessionLocal() as db:  # the first attempt reached the provider, failed, and the run is queued for a retry
        row = db.get(models.AutomationRun, run["id"])
        row.error = "InvalidClientTokenId: the security token included in the request is invalid"
        db.commit()
    assert client.post(f"/api/automation-runs/{run['id']}/cancel", headers=auth(token)).status_code == 200
    detail = client.get(f"/api/automation-runs/{run['id']}", headers=auth(token)).json()
    assert detail["status"] == "cancelled" and detail["summary"] == "Cancelled by you."
    # The provider error is preserved, but labelled as an earlier attempt instead of reading as the cancel reason.
    assert "InvalidClientTokenId" in detail["attempt_error"]
    assert detail["attempt_error"] != detail["summary"]


def test_cancelling_a_run_waiting_for_approval_withdraws_its_plan(client, monkeypatch):
    token = register(client, "cancel-plan@example.com")
    a, _ = make(client, token, {
        "permission_level": 2, "approval": {"mode": "plan_requires_approval"},
        "steps": [{"type": "inspect", "target": "ec2"},
                  {"type": "propose_plan", "workspace": "cancel-plan", "intent": "tag the instance"},
                  {"type": "report"}]})
    monkeypatch.setattr(automation_engine.aws, "inspect", lambda creds, what: {"instances": []})
    monkeypatch.setattr(automation_ai, "plan_files", lambda intent, provider, region, facts: {
        "files": {"main.tf": 'resource "aws_s3_bucket" "b" { bucket = "dora-cancel-plan-test" }'},
        "title": "Cancel plan", "summary": "Creates a bucket.", "risks": [], "required_permissions": []})
    client.post(f"/api/automations/{a['id']}/run", headers=auth(token))
    with SessionLocal() as db:
        rid = automation_engine.claim(db, "test-worker")
        automation_engine.execute(db, rid, "test-worker")
        run = db.get(models.AutomationRun, rid)
        db.refresh(run)
        assert run.status == "waiting_approval" and run.plan_id
        plan = db.get(models.Plan, run.plan_id)
        plan_id = plan.id
        # The plan job has finished while the run waits for a human, so approval is the only thing left.
        plan.status = "proposed"
        db.commit()
    r = client.post(f"/api/automation-runs/{rid}/cancel", headers=auth(token))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    with SessionLocal() as db:
        # The plan is no longer in the only state that can be approved, and the scheduler cannot bring the run back.
        plan = db.get(models.Plan, plan_id)
        assert plan.status == "expired" and plan.approved_hash is None
        assert db.get(models.AutomationRun, rid).status == "cancelled"
        assert db.get(models.Automation, a["id"]).active_run_id is None
        automation_engine.tick(db)
        assert db.get(models.Plan, plan_id).status == "expired"
        assert db.get(models.AutomationRun, rid).status == "cancelled"


def test_duplicate_refuses_a_provider_the_policy_no_longer_allows(client):
    token = register(client, "dup-provider@example.com")
    a, _ = make(client, token, activate=False)
    with SessionLocal() as db:
        user = db.query(models.User).order_by(models.User.id).first()
        db.add(models.Policy(org_id=user.org_id, workspace_id=None, key="allowed_providers",
                             value={"value": ["gcp"]}))
        db.commit()
    r = client.post(f"/api/automations/{a['id']}/duplicate", headers=auth(token))
    assert r.status_code == 422
    assert any("AWS" in e for e in r.json()["detail"]["errors"])


def test_duplicate_checks_the_approve_permission_for_a_level_3_automation(client, monkeypatch):
    token = register(client, "dup-level3@example.com")
    a, _ = make(client, token, {"permission_level": 3, "approval": {"mode": "plan_requires_approval"},
                               "steps": [{"type": "inspect", "target": "ec2"}, {"type": "report"}]})
    # Someone who may approve can duplicate it.
    assert client.post(f"/api/automations/{a['id']}/duplicate", headers=auth(token)).status_code == 200
    asks = []
    real = contexts.require

    def require(db, user, perm, **kw):
        asks.append(perm)
        if perm == "approve":
            raise contexts.ContextError(403, "forbidden",
                                        "Duplicating a level 3 automation needs someone who may approve changes.")
        return real(db, user, perm, **kw)

    monkeypatch.setattr(automation_api.contexts, "require", require)
    r = client.post(f"/api/automations/{a['id']}/duplicate", headers=auth(token))
    assert r.status_code == 403 and "approve" in asks


# ---------------------------------------------------------------- scheduling
def test_schedule_math():
    base = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)  # Monday
    daily = automation_spec.next_run({"kind": "daily", "time": "08:00", "timezone": "UTC"}, base)
    assert daily == datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc)
    weekly = automation_spec.next_run({"kind": "weekly", "weekday": 1, "time": "07:00", "timezone": "UTC"}, base)
    assert weekly == datetime(2026, 11, 30, 7, 0, tzinfo=timezone.utc)  # later today (Monday)
    interval = automation_spec.next_run({"kind": "interval", "minutes": 90}, base)
    assert interval == base + timedelta(minutes=90)
    once = automation_spec.next_run({"kind": "once", "at": "2026-01-01T00:00:00+00:00"}, base)
    assert once is None  # in the past never fires
    monthly = automation_spec.next_run({"kind": "monthly", "day": 15, "time": "09:00", "timezone": "UTC"}, base)
    assert monthly == datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
    # Base is 09:00 in Nairobi, so a daily 08:00 there has already passed today: the next one is tomorrow 05:00 UTC.
    nairobi = automation_spec.next_run({"kind": "daily", "time": "08:00", "timezone": "Africa/Nairobi"}, base)
    assert nairobi == datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)


def test_scheduler_creates_one_run_and_advances_next_run(client):
    token = register(client)
    a, _ = make(client, token)
    past = models.now() - timedelta(minutes=5)
    with SessionLocal() as db:
        auto = db.get(models.Automation, a["id"])
        auto.next_run_at = past
        db.commit()
        out = automation_engine.tick(db)
        assert out["created"] == 1
        db.refresh(auto)
        assert auto.active_run_id is not None
        assert models.as_utc(auto.next_run_at) > past
        runs = db.query(models.AutomationRun).filter_by(automation_id=auto.id).count()
        assert runs == 1
        # the second pass must not start an overlapping run
        automation_engine.tick(db)
        assert db.query(models.AutomationRun).filter_by(automation_id=auto.id).count() == runs
        assert db.query(models.AutomationRun).first().trigger == "schedule"


# ---------------------------------------------------------------- execution
def test_readonly_run_executes_and_produces_a_report(client, monkeypatch):
    token = register(client)
    a, _ = make(client, token, {"steps": [{"type": "inspect", "target": "ec2"}, {"type": "analyze"},
                                         {"type": "report"}]})
    monkeypatch.setattr(automation_engine.aws, "inspect",
                        lambda creds, what: {"instances": [{"id": "i-1", "state": "stopped"}]})
    monkeypatch.setattr(automation_ai, "investigate", lambda facts, focus, provider: {
        "available": True, "summary": "One instance is stopped.", "recommendations": ["Check if it is needed"],
        "findings": [{"title": "Stopped instance", "severity": "low", "detail": "i-1 is stopped", "evidence": "state"}]})
    client.post(f"/api/automations/{a['id']}/run", headers=auth(token))
    with SessionLocal() as db:
        rid = automation_engine.claim(db, "test-worker")
        assert rid is not None
        automation_engine.execute(db, rid, "test-worker")
        run = db.get(models.AutomationRun, rid)
        db.refresh(run)
        assert run.status == "completed"
        assert "One instance is stopped." in run.report
        assert db.query(models.AutomationStep).filter_by(run_id=run.id, status="completed").count() == 3
        auto = db.get(models.Automation, a["id"])
        assert auto.active_run_id is None and auto.last_success_at is not None
        assert db.query(models.Notification).filter_by(kind="automation.completed").count() == 1


def test_failed_step_marks_the_run_failed_without_leaking_secrets(client, monkeypatch):
    token = register(client)
    a, _ = make(client, token, {"retry": {"max_attempts": 1, "backoff_seconds": 0}})

    def boom(creds, what):
        raise RuntimeError("AccessDenied: not authorized to perform: ec2:DescribeInstances")
    monkeypatch.setattr(automation_engine.aws, "inspect", boom)
    client.post(f"/api/automations/{a['id']}/run", headers=auth(token))
    with SessionLocal() as db:
        rid = automation_engine.claim(db, "test-worker")
        automation_engine.execute(db, rid, "test-worker")
        run = db.get(models.AutomationRun, rid)
        db.refresh(run)
        assert run.status == "failed"
        assert "AccessDenied" in (run.error or "")
        step = db.query(models.AutomationStep).filter_by(run_id=run.id, status="failed").first()
        assert step is not None and step.output and step.output.get("permission_fix")
        # the credentials are never written to the step output, the report or the error
        blob = (step.error or "") + (run.report or "") + (run.error or "")
        assert "s" * 20 not in blob


def test_plan_step_waits_for_approval_then_reconciles(client, monkeypatch):
    token = register(client)
    a, _ = make(client, token, {
        "permission_level": 2, "approval": {"mode": "plan_requires_approval"},
        "steps": [{"type": "inspect", "target": "ec2"},
                  {"type": "propose_plan", "workspace": "auto-remediation", "intent": "tag the instance"},
                  {"type": "report"}]})
    monkeypatch.setattr(automation_engine.aws, "inspect", lambda creds, what: {"instances": []})
    monkeypatch.setattr(automation_ai, "plan_files", lambda intent, provider, region, facts: {
        "files": {"main.tf": 'resource "aws_s3_bucket" "b" { bucket = "dora-automation-test" }'},
        "title": "Automation plan", "summary": "Creates a bucket.", "risks": [], "required_permissions": []})
    client.post(f"/api/automations/{a['id']}/run", headers=auth(token))
    with SessionLocal() as db:
        rid = automation_engine.claim(db, "test-worker")
        automation_engine.execute(db, rid, "test-worker")
        run = db.get(models.AutomationRun, rid)
        db.refresh(run)
        assert run.status == "waiting_approval" and run.plan_id
        plan = db.get(models.Plan, run.plan_id)
        assert plan.kind == "terraform" and plan.status == "planning"
        assert (plan.tf or {}).get("origin", {}).get("run_id") == run.id
        # the operator approves and the plan completes (simulated here)
        plan.status = "completed"
        db.commit()
        automation_engine.tick(db)
        db.refresh(run)
        assert run.status == "completed"
        assert db.get(models.Automation, a["id"]).active_run_id is None


def test_retry_requeues_then_succeeds(client, monkeypatch):
    token = register(client)
    a, _ = make(client, token, {"retry": {"max_attempts": 2, "backoff_seconds": 0}})
    calls = {"n": 0}

    def flaky(creds, what):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("temporary provider fault")
        return {"instances": []}
    monkeypatch.setattr(automation_engine.aws, "inspect", flaky)
    monkeypatch.setattr(automation_ai, "investigate", lambda *a, **k: {"available": False, "reason": "no model",
                                                                      "summary": "", "findings": [],
                                                                      "recommendations": []})
    client.post(f"/api/automations/{a['id']}/run", headers=auth(token))
    with SessionLocal() as db:
        rid = automation_engine.claim(db, "w")
        automation_engine.execute(db, rid, "w")
        run = db.get(models.AutomationRun, rid)
        db.refresh(run)
        assert run.status == "queued" and run.error
        run.locked_until = models.now() - timedelta(seconds=1)
        db.commit()
        assert automation_engine.claim(db, "w2") == run.id
        retried = db.query(models.AutomationStep).filter_by(run_id=rid, idx=0).first()
        # A step that is queued again has not started, so it carries no stale start/finish time.
        assert retried.status == "pending" and retried.started is None and retried.finished is None
        automation_engine.execute(db, rid, "w2")
        db.refresh(run)
        assert run.status == "completed" and run.attempts == 2


# ---------------------------------------------------------------- lease recovery

def test_expired_lease_is_recovered_and_completed_steps_are_kept(client, monkeypatch):
    token = register(client)
    a, _ = make(client, token)
    calls = {"n": 0}

    def counting(creds, what):
        calls["n"] += 1
        return {"instances": [{"id": "i-new"}]}
    monkeypatch.setattr(automation_engine.aws, "inspect", counting)
    rid = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]["id"]
    with SessionLocal() as db:
        assert automation_engine.claim(db, "dead-worker") == rid
        run = db.get(models.AutomationRun, rid)
        steps = automation_engine._ensure_steps(db, run, automation_engine._definition(db, run))
        # The worker finished the inspection, died while running the report, and never came back.
        steps[0].status, steps[0].output = "completed", {"target": "ec2", "result": {"instances": [{"id": "i-kept"}]}}
        steps[1].status = "running"
        run.locked_until = models.now() - timedelta(seconds=1)
        db.commit()
    with SessionLocal() as db:
        assert automation_engine.claim(db, "w2") == rid  # recovered, not stuck
        run = db.get(models.AutomationRun, rid)
        assert run.status == "running" and run.locked_by == "w2" and run.recovered == 1
        assert db.query(models.AutomationStep).filter_by(run_id=rid, idx=0).first().status == "completed"
        assert db.query(models.AutomationStep).filter_by(run_id=rid, idx=1).first().status == "pending"
        # The dead worker cannot write anything, even if it wakes up.
        assert automation_engine.execute(db, rid, "dead-worker") is None
        db.refresh(run)
        assert run.locked_by == "w2" and run.status == "running"
        assert automation_engine.execute(db, rid, "w2") == "completed"
        assert calls["n"] == 0  # the completed inspection was not repeated
        assert db.get(models.Automation, a["id"]).active_run_id is None
        assert "i-kept" in db.get(models.AutomationRun, rid).report


def test_heartbeat_renews_the_lease_and_refuses_after_takeover(client):
    token = register(client)
    a, _ = make(client, token)
    rid = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]["id"]
    with SessionLocal() as db:
        assert automation_engine.claim(db, "w1", lease=60) == rid
        before = db.get(models.AutomationRun, rid).locked_until
        assert automation_engine.heartbeat(db, rid, "w1", lease=600)
        after = db.get(models.AutomationRun, rid)
        assert models.as_utc(after.locked_until) > models.as_utc(before)
        assert after.heartbeat_at is not None
        after.locked_until = models.now() - timedelta(seconds=1)
        db.commit()
        assert automation_engine.claim(db, "w2") == rid
        assert automation_engine.heartbeat(db, rid, "w1", lease=600) is False


def test_late_heartbeat_cannot_revive_an_expired_lease(client):
    token = register(client)
    a, _ = make(client, token)
    rid = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]["id"]
    with SessionLocal() as db:
        assert automation_engine.claim(db, "w1", lease=60) == rid
        run = db.get(models.AutomationRun, rid)
        expired = models.now() - timedelta(seconds=1)
        run.locked_until = expired
        db.commit()
        # No other worker has claimed the run yet. The lease is still over, so this worker may not renew it: recovery
        # (not the late owner) decides what happens to the run next.
        assert automation_engine.heartbeat(db, rid, "w1", lease=600) is False
        db.refresh(run)
        assert models.as_utc(run.locked_until) == models.as_utc(expired)
        assert run.status == "running" and run.locked_by == "w1"


def test_failing_heartbeats_are_logged_and_become_ownership_loss(client, monkeypatch, capsys):
    token = register(client)
    a, _ = make(client, token)
    rid = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]["id"]

    def boom(*args, **kwargs):
        raise RuntimeError("could not connect: postgresql://dora:hunter2@db.internal/dora")
    monkeypatch.setattr(automation_engine, "heartbeat", boom)
    monkeypatch.setattr(automation_engine, "_heartbeat_interval", lambda lease: 0.01)
    with SessionLocal() as db:
        assert automation_engine.claim(db, "w", lease=300) == rid
        beat = automation_engine._Heartbeat(rid, "w", 300)
        with beat:
            deadline = time.time() + 5
            while not beat.lost.is_set() and time.time() < deadline:
                time.sleep(0.01)
        assert beat.lost.is_set()
        assert beat.failures >= automation_engine.HEARTBEAT_FAILURE_LIMIT
        assert beat.error == "RuntimeError"
        # Losing confidence in the lease never rewrites the run: recovery still owns the row.
        run = db.get(models.AutomationRun, rid)
        db.refresh(run)
        assert run.status == "running" and run.locked_by == "w"
    out = capsys.readouterr().out
    assert out.count("heartbeat failed") == 1  # once per step, not once per beat
    assert "hunter2" not in out  # the driver message is never echoed


def test_step_result_is_discarded_when_heartbeats_keep_failing(client, monkeypatch):
    token = register(client)
    a, _ = make(client, token)
    rid = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]["id"]
    monkeypatch.setattr(automation_engine, "heartbeat",
                        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("database is unreachable")))
    monkeypatch.setattr(automation_engine, "_heartbeat_interval", lambda lease: 0.01)
    monkeypatch.setattr(automation_engine, "_inspect",
                        lambda db, run, spec, acct: (time.sleep(0.15), {"instances": []})[1])
    with SessionLocal() as db:
        assert automation_engine.claim(db, "w", lease=300) == rid
        assert automation_engine.execute(db, rid, "w") == "lost"
        step = db.query(models.AutomationStep).filter_by(run_id=rid, idx=0).first()
        assert step.status == "running" and step.output is None  # rolled back, not committed as completed
        run = db.get(models.AutomationRun, rid)
        db.refresh(run)
        assert run.status == "running" and run.locked_by == "w"
        assert db.get(models.Automation, a["id"]).active_run_id == rid  # still owned until the lease expires


def test_run_abandoned_by_too_many_workers_is_failed(client):
    token = register(client)
    a, _ = make(client, token)
    rid = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]["id"]
    with SessionLocal() as db:
        run = db.get(models.AutomationRun, rid)
        run.status, run.locked_by, run.attempts = "running", "dead", 1
        run.recovered = automation_engine.MAX_RECOVERIES
        run.locked_until = models.now() - timedelta(seconds=1)
        db.commit()
        assert automation_engine.claim(db, "w3") is None
        db.refresh(run)
        assert run.status == "failed" and run.locked_by is None and "abandoned" in (run.error or "")
        assert db.get(models.Automation, a["id"]).active_run_id is None


def test_tick_repairs_an_orphaned_active_run_reference(client):
    token = register(client)
    a, _ = make(client, token)
    with SessionLocal() as db:
        auto = db.get(models.Automation, a["id"])
        auto.active_run_id = 10 ** 6  # the run row no longer exists
        db.commit()
        automation_engine.tick(db)
        assert db.get(models.Automation, a["id"]).active_run_id is None
        run = models.AutomationRun(automation_id=a["id"], org_id=auto.org_id, workspace_id=auto.workspace_id,
                                   account_id=auto.account_id, version=auto.version, status="completed", findings=[])
        db.add(run)
        db.commit()
        auto.active_run_id = run.id  # terminal run still referenced
        db.commit()
        automation_engine.tick(db)
        assert db.get(models.Automation, a["id"]).active_run_id is None


def test_recovered_notify_step_does_not_repeat_the_notice(client):
    token = register(client)
    a, _ = make(client, token, {"steps": [{"type": "notify", "title": "Note", "message": "check ran"},
                                         {"type": "report"}]})
    rid = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]["id"]
    with SessionLocal() as db:
        assert automation_engine.claim(db, "w") == rid
        run = db.get(models.AutomationRun, rid)
        auto = db.get(models.Automation, run.automation_id)
        automation_engine.notify(db, run.org_id, auto.created_by, "automation.notice", "Note", "",
                                 {"automation_id": auto.id, "run_id": rid, "step_idx": 0})
        db.commit()
        assert automation_engine.execute(db, rid, "w") == "completed"
        assert db.query(models.Notification).filter_by(kind="automation.notice").count() == 1


def test_retry_does_not_repeat_a_completed_notification(client, monkeypatch):
    token = register(client)
    a, _ = make(client, token, {"steps": [{"type": "notify", "title": "Note", "message": "check ran"},
                                         {"type": "inspect", "target": "ec2"}, {"type": "report"}],
                                "retry": {"max_attempts": 2, "backoff_seconds": 0}})
    calls = {"n": 0}

    def flaky(creds, what):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("temporary provider fault")
        return {"instances": []}
    monkeypatch.setattr(automation_engine.aws, "inspect", flaky)
    rid = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]["id"]
    with SessionLocal() as db:
        assert automation_engine.claim(db, "w") == rid
        assert automation_engine.execute(db, rid, "w") == "queued"
        run = db.get(models.AutomationRun, rid)
        run.locked_until = models.now() - timedelta(seconds=1)
        db.commit()
        assert automation_engine.claim(db, "w2") == rid
        assert automation_engine.execute(db, rid, "w2") == "completed"
        assert db.query(models.Notification).filter_by(kind="automation.notice").count() == 1


def test_a_recovered_plan_step_reuses_the_plan_it_already_created(client, monkeypatch):
    token = register(client)
    a, _ = make(client, token)
    rid = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]["id"]
    with SessionLocal() as db:
        run = db.get(models.AutomationRun, rid)
        user = db.query(models.User).order_by(models.User.id).first()
        plan = models.Plan(org_id=run.org_id, account_id=run.account_id, created_by=user.id, title="Existing plan",
                           actions=[], plan_hash="h" * 64, kind="terraform", workspace_id=run.workspace_id,
                           tf={"origin": {"automation_id": run.automation_id, "run_id": rid}})
        db.add(plan)
        db.commit()
        monkeypatch.setattr(automation_ai, "plan_files",
                            lambda *args, **kw: (_ for _ in ()).throw(AssertionError("must not draft a second plan")))
        acct = db.get(models.CloudAccount, run.account_id)
        out = automation_engine._plan(db, run, {"type": "propose_plan", "intent": "make it private",
                                               "workspace": "auto"},
                                      automation_engine._definition(db, run), acct)
        assert out["deduplicated"] is True and out["plan_id"] == plan.id
        assert db.get(models.AutomationRun, rid).plan_id == plan.id


# ---------------------------------------------------------------- API read surface
def test_run_detail_exposes_steps_and_report(client):
    token = register(client)
    a, _ = make(client, token)
    run = client.post(f"/api/automations/{a['id']}/run", headers=auth(token)).json()["run"]
    detail = client.get(f"/api/automation-runs/{run['id']}", headers=auth(token))
    assert detail.status_code == 200
    assert detail.json()["automation"]["id"] == a["id"]
    assert "steps" in detail.json()


# ---------------------------------------------------------------- scope and retention
def test_a_plan_is_refused_when_the_run_inspected_outside_its_scope(client, monkeypatch):
    token = register(client, "scope@example.com")
    a, _ = make(client, token, {
        "permission_level": 2, "scope": {"targets": ["ec2"]},
        "retry": {"max_attempts": 1, "backoff_seconds": 0},
        "steps": [{"type": "inspect", "target": "ec2"},
                  {"type": "propose_plan", "workspace": "scope-plan", "intent": "tag the instance"},
                  {"type": "report"}]})
    with SessionLocal() as db:
        # Saving this definition is refused now, but the engine must still check the stored version a run executes:
        # a definition can be changed or seeded through a path that does not go through API validation.
        version = db.query(models.AutomationVersion).filter_by(automation_id=a["id"], version=1).first()
        narrowed = dict(version.definition)
        narrowed["scope"] = {"targets": ["s3"]}
        version.definition = narrowed
        db.commit()
    monkeypatch.setattr(automation_engine.aws, "inspect", lambda creds, what: {"instances": []})
    monkeypatch.setattr(automation_ai, "plan_files",
                        lambda *args, **kw: (_ for _ in ()).throw(AssertionError("must not draft a plan")))
    client.post(f"/api/automations/{a['id']}/run", headers=auth(token))
    with SessionLocal() as db:
        rid = automation_engine.claim(db, "scope-worker")
        automation_engine.execute(db, rid, "scope-worker")
        run = db.get(models.AutomationRun, rid)
        db.refresh(run)
        # The inspection it would plan from is outside what the automation was allowed to read, so no plan exists.
        assert run.status == "failed" and "declared scope" in (run.error or "")
        assert run.plan_id is None
        assert db.query(models.Plan).filter_by(org_id=run.org_id).count() == 0


def test_prune_removes_old_history_but_keeps_recent_live_and_approvable_runs(client):
    token = register(client, "prune@example.com")
    a, _ = make(client, token)
    old = models.now() - timedelta(days=400)
    with SessionLocal() as db:
        auto = db.get(models.Automation, a["id"])

        def add_run(status="completed"):
            r = models.AutomationRun(automation_id=auto.id, org_id=auto.org_id, workspace_id=auto.workspace_id,
                                     account_id=auto.account_id, version=1, trigger="manual", status=status,
                                     summary="", findings=[])
            db.add(r)
            db.flush()
            return r

        approvable = add_run()  # old, but its plan can still be approved, so it is evidence and stays
        plan = models.Plan(org_id=auto.org_id, account_id=auto.account_id, created_by=auto.created_by,
                           title="Old plan", actions=[], plan_hash="h" * 64, kind="terraform",
                           workspace_id=auto.workspace_id, status="proposed")
        db.add(plan)
        db.flush()
        approvable.plan_id, approvable.created = plan.id, old
        first, second = add_run(), add_run()
        first.created = second.created = old
        db.add(models.AutomationStep(run_id=first.id, idx=0, type="report", title="", status="completed"))
        db.add(models.AutomationStep(run_id=approvable.id, idx=0, type="report", title="", status="completed"))
        live = add_run(status="waiting_approval")  # still waiting for a human, so never pruned
        live.created = old
        recent = add_run()
        db.commit()
        ids = {name: row.id for name, row in {"approvable": approvable, "first": first, "second": second,
                                             "live": live, "recent": recent}.items()}
    with SessionLocal() as db:
        assert automation_engine.prune(db, keep_days=90, keep_per_automation=2) == {"runs": 2, "steps": 1}
        left = {i for (i,) in db.query(models.AutomationRun.id)
                .filter(models.AutomationRun.automation_id == a["id"]).all()}
        assert left == {ids["approvable"], ids["live"], ids["recent"]}
        assert db.query(models.AutomationStep).filter_by(run_id=ids["first"]).count() == 0
        assert db.query(models.AutomationStep).filter_by(run_id=ids["approvable"]).count() == 1
        # The deletion is reviewable from the audit log, and a second pass has nothing left to delete.
        assert db.query(models.Audit).filter_by(event="automation.history_pruned").count() == 1
        assert automation_engine.prune(db, keep_days=90, keep_per_automation=2) == {"runs": 0, "steps": 0}
