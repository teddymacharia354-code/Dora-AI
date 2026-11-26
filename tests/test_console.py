"""Product experience endpoints: provider catalogs, contexts, Terms, invitations, elevated permissions and worlds."""
import os
import tempfile

os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "console.db"))

import pytest
from fastapi.testclient import TestClient

from app import catalogs, cloud_chat, contexts, models
from app.config import settings
from app.db import Base, SessionLocal, engine
from app.main import app

GOOD = "correct-horse-battery"


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def register(c, email="owner@example.com", password=GOOD):
    r = c.post("/api/auth/register", json={"email": email, "password": password, "password_confirm": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def auth(t):
    return {"Authorization": f"Bearer {t}"}


def verify(email):
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email=email).one()
        u.email_verified = True
        s.commit()
        return u.id


def test_catalogs_cover_all_three_providers(client):
    for provider in ("aws", "gcp", "azure"):
        r = client.get(f"/api/catalogs/{provider}")
        assert r.status_code == 200
        d = r.json()
        assert len(d["categories"]) == 15
        assert d["methods"][0]["recommended"] is True
        assert {m["id"] for m in d["methods"]} == {"fast", "secure", "organization"}
    aws = client.get("/api/catalogs/aws").json()
    keys = {p["key"] for c in aws["categories"] for p in c["permissions"]}
    assert "AdministratorAccess" in keys
    admin = next(p for c in aws["categories"] for p in c["permissions"] if p["key"] == "AdministratorAccess")
    assert admin["elevated"] is True and admin["identifier"].startswith("arn:aws:iam::aws:policy/")
    assert catalogs.is_elevated("aws", ["AdministratorAccess"]) is True
    assert catalogs.is_elevated("aws", ["ReadOnlyAccess"]) is False
    with pytest.raises(ValueError):
        catalogs.selections("aws", ["NotARealPolicy"])


def test_org_summary_is_derived_from_selection(client):
    s = catalogs.summary("gcp", ["roles/viewer"])
    assert s["elevated"] is False and "view" in s["text"].lower()
    s2 = catalogs.summary("azure", ["Owner"])
    assert s2["elevated"] is True
    assert s["catalog_version"] == catalogs.CATALOG_VERSION
    plural = catalogs.summary("aws", ["AmazonS3FullAccess", "CloudFrontFullAccess"])
    assert "policies" in plural["text"] and "policys" not in plural["text"]


def test_terms_acceptance_is_recorded(client):
    t = register(client)
    st = client.get("/api/terms/status", headers=auth(t)).json()
    assert st["version"] and st["accepted"] is False
    doc = client.get("/api/terms").json()
    assert len(doc["sections"]) >= 12
    r = client.post("/api/terms/accept", headers=auth(t), json={"event": "signup", "scope": "general"})
    assert r.status_code == 200 and r.json()["accepted"] is True
    assert client.get("/api/terms/status", headers=auth(t)).json()["accepted"] is True
    rows = client.get("/api/terms/acceptances", headers=auth(t)).json()
    assert rows and rows[0]["version"] == doc["version"]


def test_contexts_include_personal_and_organization(client):
    t = register(client)
    d = client.get("/api/contexts", headers=auth(t)).json()
    assert d["contexts"] and any(c["is_personal"] for c in d["contexts"])
    org = client.post("/api/orgs", headers=auth(t), json={"name": "Acme Cloud", "slug": "acme-cloud",
                                                          "accept_terms": True}).json()
    assert org["role"] == "owner" and org["token"]
    d2 = client.get("/api/contexts", headers=auth(org["token"])).json()
    names = {c["name"]: c for c in d2["contexts"]}
    assert "Acme Cloud" in names and names["Acme Cloud"]["role"] == "owner"
    entered = client.post("/api/contexts/enter", headers=auth(org["token"]),
                          json={"org_id": names["Acme Cloud"]["org_id"]}).json()
    assert entered["context"]["name"] == "Acme Cloud"
    me = client.get("/api/me", headers=auth(entered["token"])).json()
    assert me["org"] == "Acme Cloud" and me["is_personal"] is False


def test_invitation_lifecycle(client, monkeypatch):
    monkeypatch.setattr(settings, "dev_email_links", True)
    t = register(client, "owner@example.com")
    org = client.post("/api/orgs", headers=auth(t), json={"name": "Invite Co", "accept_terms": True}).json()
    with SessionLocal() as s:
        org_id = s.query(models.User).filter_by(email="owner@example.com").one().org_id
    inv = client.post(f"/api/orgs/{org_id}/invitations", headers=auth(org["token"]),
                      json={"email": "dev@example.com", "role": "developer"}).json()
    assert inv["status"] == "pending" and inv["dev_link"]
    token = inv["dev_link"].split("#/invite=", 1)[1]
    preview = client.get(f"/api/invitations/{token}")
    assert preview.status_code == 200 and preview.json()["role"] == "developer"

    t2 = register(client, "dev@example.com")
    early = client.post("/api/invitations/accept", headers=auth(t2), json={"token": token})
    assert early.status_code == 403 and early.json()["detail"]["code"] == "email_not_verified"
    verify("dev@example.com")
    ok = client.post("/api/invitations/accept", headers=auth(t2), json={"token": token})
    assert ok.status_code == 200 and ok.json()["role"] == "developer"
    members = client.get(f"/api/orgs/{org_id}/members", headers=auth(org["token"])).json()
    assert {m["email"] for m in members["members"]} == {"owner@example.com", "dev@example.com"}


def test_elevated_permissions_require_terms_acceptance(client):
    t = register(client)
    verify("owner@example.com")
    body = {"provider": "aws", "method": "fast", "name": "Prod", "permissions": ["AdministratorAccess"],
            "region": "us-east-1", "accept_terms": False}
    refused = client.post("/api/connections", headers=auth(t), json=body)
    assert refused.status_code in (400, 403)
    assert refused.json()["detail"]["code"] in ("terms_required", "email_not_verified")
    body["accept_terms"] = True
    made = client.post("/api/connections", headers=auth(t), json=body)
    assert made.status_code == 200, made.text
    conn = made.json()["connection"]
    assert conn["connection_state"] == "connecting"
    assert made.json()["setup"]["external_id"]
    with SessionLocal() as s:
        acc = s.query(models.TermsAcceptance).filter_by(connection_id=conn["id"]).one()
        assert acc.permission_config_hash and acc.scope == "elevated_cloud_access"
        a = s.get(models.CloudAccount, conn["id"])
        assert a.connection_state == "connecting" and a.verified_at is None


def test_worlds_refuse_chat_without_verified_connection(client):
    t = register(client)
    d = client.get("/api/worlds", headers=auth(t)).json()
    assert [w["provider"] for w in d["worlds"]] == ["aws", "gcp", "azure"]
    assert all(w["connected"] is False for w in d["worlds"])
    r = client.post("/api/worlds/aws/chats", headers=auth(t), json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_connection"
    inner = client.post("/api/worlds/ghost/chats", headers=auth(t), json={})
    assert inner.status_code == 404


def test_cross_cloud_requests_are_not_switched_silently():
    assert cloud_chat.cross_cloud("do the same thing in gcp", "aws") == "gcp"
    assert cloud_chat.cross_cloud("create a bucket", "aws") is None
    assert cloud_chat.cross_cloud("deploy the equivalent on azure", "aws") == "azure"
    assert cloud_chat.cross_cloud("create a bucket also in aws", "aws") is None


def test_policies_are_scoped_and_enforced(client):
    t = register(client)
    with SessionLocal() as s:
        uid = s.query(models.User).filter_by(email="owner@example.com").one().id
        org_id = s.get(models.User, uid).org_id
        e = contexts.effective(s, s.get(models.User, uid), org_id)
        assert "approve" in e["permissions"]
    r = client.put(f"/api/orgs/{org_id}/policies", headers=auth(t),
                   json={"key": "block_production_changes", "value": True})
    assert r.status_code == 200 and r.json()["values"]["block_production_changes"] is True
    with SessionLocal() as s:
        e = contexts.effective(s, s.get(models.User, uid), org_id)
        assert "approve_production" not in e["permissions"]
    bad = client.put(f"/api/orgs/{org_id}/policies", headers=auth(t),
                     json={"key": "audit_visibility", "value": "nobody"})
    assert bad.status_code == 422


def test_workspace_creation_does_not_fail(client):
    t = register(client, "ws@example.com")
    org = client.post("/api/orgs", headers=auth(t), json={"name": "WS Co", "accept_terms": True}).json()
    with SessionLocal() as s:
        org_id = s.query(models.User).filter_by(email="ws@example.com").one().org_id
    body = {"name": "Production", "description": "Live", "is_production": True}
    r = client.post(f"/api/orgs/{org_id}/workspaces", headers=auth(org["token"]), json=body)
    assert r.status_code == 200, r.text
    assert r.json()["is_production"] is True
    items = client.get(f"/api/orgs/{org_id}/workspaces", headers=auth(org["token"])).json()["items"]
    assert [w["name"] for w in items] == ["Production"]
    assert items[0]["members"][0]["role"] == "lead"


def test_console_and_terms_pages_are_served(client):
    assert "Dora Console" in client.get("/console").text
    assert "Terms" in client.get("/terms").text
