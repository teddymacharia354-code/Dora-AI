"""HTTP-level tests for /api/op: tenant isolation, roles, tokens, approval flow over the API, readiness."""
import os
import tempfile
os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "op.db"))
import pytest
from fastapi.testclient import TestClient
from app import models, operator_api, policy
from app.db import Base, SessionLocal, engine
from app.main import app
from app.planning import plan_digest
from app.security import create_token, encrypt_json


@pytest.fixture()
def c():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    org, org2 = models.Org(name="o"), models.Org(name="o2")
    s.add_all([org, org2])
    s.flush()
    users = {k: models.User(email=f"{k}@x.io", password_hash="x", org_id=org.id, role=r)
             for k, r in (("admin", "admin"), ("admin2", "admin"), ("appr", "approver"), ("member", "member"))}
    users["other"] = models.User(email="o@y.io", password_hash="x", org_id=org2.id, role="admin")
    s.add_all(users.values())
    s.flush()
    acct = models.CloudAccount(org_id=org.id, provider="aws", name="prod", region="us-east-1",
                               owner_user_id=users["admin"].id, shared=True,
                               creds_enc=encrypt_json({"access_key_id": "k", "secret_access_key": "s"}))
    s.add(acct)
    s.commit()
    h = {k: {"Authorization": "Bearer " + create_token(u.id)} for k, u in users.items()}
    ids = {k: u.id for k, u in users.items()}
    s.close()
    yield TestClient(app, base_url="https://testserver"), h, ids, acct.id
    operator_api.token_limiter.hits.clear() if hasattr(operator_api.token_limiter, "hits") else None


def _plan(acct_id, user_id):
    with SessionLocal() as s:
        a = s.get(models.CloudAccount, acct_id)
        p = models.Plan(org_id=a.org_id, account_id=a.id, created_by=user_id, title="t",
                        actions=[{"type": "s3_create_bucket", "params": {"bucket": "my-test-bucket-1"}}],
                        plan_hash="pending", status="proposed", provider="aws", region="us-east-1", hash_v=2)
        s.add(p)
        s.flush()
        p.plan_hash = plan_digest(p)
        s.commit()
        return p.id, p.plan_hash


def test_health_and_ready(c):
    cl, *_ = c
    assert cl.get("/health").status_code == 200
    r = cl.get("/ready")
    assert r.status_code == 200, r.text
    assert r.json()["checks"]["database"] == "ok" and r.json()["checks"]["operator_schema"] == "ok"


def test_demo_disabled_by_default(c):
    cl, h, ids, aid = c
    assert cl.post("/api/op/demo/load", headers=h["admin"]).status_code == 404


def test_demo_inventory_is_tenant_isolated(c, monkeypatch):
    cl, h, ids, aid = c
    monkeypatch.setattr(operator_api.settings, "demo_data", True)
    r = cl.post("/api/op/demo/load", headers=h["admin"])
    assert r.status_code == 200, r.text
    mine = cl.get("/api/op/inventory", headers=h["admin"]).json()
    assert mine["items"] and all(i["account_id"] != aid for i in mine["items"])
    theirs = cl.get("/api/op/inventory", headers=h["other"]).json()
    assert theirs["items"] == []
    assert cl.get("/api/op/findings", headers=h["other"]).json() == []
    fid = cl.get("/api/op/findings", headers=h["admin"]).json()[0]["id"]
    assert cl.post(f"/api/op/findings/{fid}/plan", headers=h["other"]).status_code == 404
    inc = cl.get("/api/op/incidents", headers=h["admin"]).json()[0]["id"]
    assert cl.get(f"/api/op/incidents/{inc}", headers=h["other"]).status_code == 404


def test_member_cannot_admin(c):
    cl, h, ids, aid = c
    assert cl.post("/api/op/environments", json={"name": "Prod", "tier": "prod"}, headers=h["member"]).status_code == 403
    assert cl.post("/api/op/tokens", json={"name": "t", "scopes": ["read"]}, headers=h["member"]).status_code == 403
    assert cl.post(f"/api/op/accounts/{aid}/discover", headers=h["member"]).status_code == 403


def test_prod_two_person_approval_over_http(c):
    cl, h, ids, aid = c
    e = cl.post("/api/op/environments", json={"name": "Prod", "tier": "prod", "required_approvals": 1},
                headers=h["admin"]).json()
    assert e["required_approvals"] == 2   # floor
    assert cl.put(f"/api/op/accounts/{aid}/environment", json={"environment_id": e["id"]},
                  headers=h["admin"]).status_code == 200
    pid, digest = _plan(aid, ids["member"])
    rv = cl.get(f"/api/op/plans/{pid}/review", headers=h["admin"]).json()
    assert rv["confirm_phrase"] == f"APPROVE {pid}" and rv["approval"]["remaining"] == 2
    assert "Nothing runs" in rv["execution"]
    assert cl.get(f"/api/op/plans/{pid}/review", headers=h["member"]).json()["you_can_approve"] is False
    body = {"plan_hash": digest, "confirm": f"APPROVE {pid}"}
    r1 = cl.post(f"/api/plans/{pid}/approve", json=body, headers=h["admin"])
    assert r1.status_code == 200 and r1.json()["job_id"] is None and r1.json()["approval"]["remaining"] == 1
    assert cl.post(f"/api/plans/{pid}/approve", json=body, headers=h["member"]).status_code == 403
    r2 = cl.post(f"/api/plans/{pid}/approve", json=body, headers=h["appr"])
    assert r2.status_code == 200 and r2.json()["job_id"]


def test_freeze_returns_423(c):
    cl, h, ids, aid = c
    e = cl.post("/api/op/environments", json={"name": "Stg", "tier": "staging", "change_freeze": True},
                headers=h["admin"]).json()
    cl.put(f"/api/op/accounts/{aid}/environment", json={"environment_id": e["id"]}, headers=h["admin"])
    pid, digest = _plan(aid, ids["admin"])
    assert cl.post(f"/api/plans/{pid}/approve", json={"plan_hash": digest}, headers=h["admin"]).status_code == 423


def test_cannot_map_other_orgs_account_or_environment(c):
    cl, h, ids, aid = c
    e = cl.post("/api/op/environments", json={"name": "Dev", "tier": "dev"}, headers=h["other"]).json()
    assert cl.put(f"/api/op/accounts/{aid}/environment", json={"environment_id": e["id"]},
                  headers=h["admin"]).status_code == 404
    assert cl.put(f"/api/op/accounts/{aid}/environment", json={"environment_id": e["id"]},
                  headers=h["other"]).status_code == 404


def test_tokens_scoped_and_cannot_approve(c):
    cl, h, ids, aid = c
    r = cl.post("/api/op/tokens", json={"name": "alerts", "scopes": ["alerts:write"], "ttl_days": 7}, headers=h["admin"])
    tok = {"Authorization": "Bearer " + r.json()["token"]}
    assert cl.get("/api/op/tokens", headers=h["admin"]).json()["items"][0].get("token") is None
    ok = cl.post("/api/op/alerts/generic", json={"title": "disk full", "severity": "high"}, headers=tok)
    assert ok.status_code == 200 and ok.json()["results"][0]["incident_id"]
    assert cl.get("/api/op/inventory", headers=tok).status_code == 403          # lacks read
    pid, digest = _plan(aid, ids["admin"])
    assert cl.post(f"/api/plans/{pid}/approve", json={"plan_hash": digest}, headers=tok).status_code == 401
    tid = r.json()["id"]
    assert cl.delete(f"/api/op/tokens/{tid}", headers=h["admin"]).status_code == 200
    assert cl.post("/api/op/alerts/generic", json={"title": "x"}, headers=tok).status_code == 401


def test_token_rate_limit(c, monkeypatch):
    cl, h, ids, aid = c
    from app import authcore
    monkeypatch.setattr(operator_api, "token_limiter", authcore.RateLimiter(2, 60))
    tok = {"Authorization": "Bearer " + cl.post("/api/op/tokens", json={"name": "r", "scopes": ["read"]},
                                                headers=h["admin"]).json()["token"]}
    codes = [cl.get("/api/op/overview", headers=tok).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_sns_subscription_not_followed(c):
    cl, h, ids, aid = c
    r = cl.post("/api/op/alerts/cloudwatch", json={"Type": "SubscriptionConfirmation", "SubscribeURL": "https://x"},
                headers=h["admin"])
    assert r.status_code == 422


def test_cost_import_and_summary(c):
    cl, h, ids, aid = c
    csv_text = "date,service,cost,currency\n2026-01-02,EC2,3.5,USD\n"
    r = cl.post(f"/api/op/accounts/{aid}/costs/import", content=csv_text, headers=h["admin"])
    assert r.status_code == 200 and r.json()["rows"] == 1
    bad = cl.post(f"/api/op/accounts/{aid}/costs/import", content="date,cost\nx,1\n", headers=h["admin"])
    assert bad.status_code == 422 and "row 2" in bad.text
    assert cl.post(f"/api/op/accounts/{aid}/costs/import", content=csv_text, headers=h["member"]).status_code == 403
    assert cl.post(f"/api/op/accounts/{aid}/costs/import", content=csv_text, headers=h["other"]).status_code == 404


def test_audit_verify_and_export(c):
    cl, h, ids, aid = c
    cl.post("/api/op/environments", json={"name": "Dev", "tier": "dev"}, headers=h["admin"])
    v = cl.get("/api/op/audit/verify", headers=h["admin"]).json()
    assert v["ok"] is True and v["entries"] >= 1
    ex = cl.get("/api/op/audit/export", headers=h["admin"])
    from app import auditchain
    assert ex.status_code == 200 and auditchain.verify_export(ex.text.splitlines())["ok"]


def test_operator_store_unavailable_returns_503(c, monkeypatch):
    cl, h, ids, aid = c
    monkeypatch.setattr(policy, "store_available", lambda db: False)
    r = cl.get("/api/op/inventory", headers=h["admin"])
    assert r.status_code == 503 and "operator_store_unavailable" in r.text
