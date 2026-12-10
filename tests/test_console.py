"""Product experience endpoints: provider catalogs, contexts, Terms, invitations, elevated permissions and worlds."""
import os
import tempfile

os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "console.db"))

import pytest
from fastapi.testclient import TestClient

from app import catalogs, cloud_chat, connections, contexts, models
from app.security import create_token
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


def test_ownership_transfer_preserves_an_active_owner(client):
    token = register(client)
    org = client.post("/api/orgs", headers=auth(token), json={"name": "Ownership Co", "accept_terms": True}).json()
    register(client, "successor@example.com")
    verify("successor@example.com")
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(email="owner@example.com").one()
        successor = s.query(models.User).filter_by(email="successor@example.com").one()
        oid, owner_id, successor_id = org["id"], owner.id, successor.id
        s.add(models.Membership(org_id=oid, user_id=successor_id, role="admin"))
        s.commit()
    path = f"/api/orgs/{oid}"
    headers = auth(org["token"])
    assert client.delete(f"{path}/members/{owner_id}", headers=headers).status_code == 409
    assert client.post(f"{path}/ownership", headers=headers, json={"user_id": successor_id}).status_code == 200
    assert client.delete(f"{path}/members/{successor_id}", headers=headers).status_code == 409
    assert client.post(f"{path}/ownership", headers=headers, json={"user_id": owner_id}).status_code == 403
    roles = client.get(f"{path}/members", headers=headers).json()["members"]
    assert {row["user_id"]: row["role"] for row in roles} == {owner_id: "admin", successor_id: "owner"}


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
    org_id = org["id"]
    body = {"name": "Production", "description": "Live", "is_production": True}
    r = client.post(f"/api/orgs/{org_id}/workspaces", headers=auth(org["token"]), json=body)
    assert r.status_code == 200, r.text
    assert r.json()["is_production"] is True
    items = client.get(f"/api/orgs/{org_id}/workspaces", headers=auth(org["token"])).json()["items"]
    assert [w["name"] for w in items] == ["General", "Production"]
    assert items[0]["id"] == org["workspace_id"]
    assert items[1]["members"][0]["role"] == "lead"


def _workspace_org(org_id: int):
    """An organization with a developer who leads a workspace, a workspace viewer, and the owner."""
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(email="ws-owner@example.com").one()
        dev = models.User(email="ws-dev@example.com", password_hash="x", org_id=org_id, role="developer",
                          email_verified=True)
        viewer = models.User(email="ws-viewer@example.com", password_hash="x", org_id=org_id, role="viewer",
                             email_verified=True)
        s.add_all([dev, viewer])
        s.flush()
        s.add_all([models.Membership(user_id=dev.id, org_id=org_id, role="developer"),
                   models.Membership(user_id=viewer.id, org_id=org_id, role="viewer")])
        w = models.Workspace(org_id=org_id, name="Delivery", slug="delivery", created_by=owner.id)
        s.add(w)
        s.flush()
        s.add_all([models.WorkspaceMember(workspace_id=w.id, user_id=dev.id, role="lead"),
                   models.WorkspaceMember(workspace_id=w.id, user_id=viewer.id, role="viewer")])
        s.commit()
        return {"org": org_id, "workspace": w.id, "owner": owner.id, "dev": dev.id, "viewer": viewer.id,
                "personal": owner.personal_org_id}


def test_workspace_lead_keeps_lead_permissions(client):
    t = register(client, "ws-owner@example.com")
    org = client.post("/api/orgs", headers=auth(t), json={"name": "Workspace Co", "accept_terms": True}).json()
    ids = _workspace_org(org["id"])
    with SessionLocal() as s:
        lead = contexts.effective(s, s.get(models.User, ids["dev"]), ids["org"], ids["workspace"])
        viewer = contexts.effective(s, s.get(models.User, ids["viewer"]), ids["org"], ids["workspace"])
    assert contexts.norm_workspace_role("lead") == "lead"
    assert {"approve", "use_cloud", "connect_cloud", "chat"} <= set(lead["permissions"])
    assert "approve" not in viewer["permissions"] and "use_cloud" not in viewer["permissions"]


def test_workspace_lead_can_approve_but_viewer_cannot(client):
    t = register(client, "ws-owner@example.com")
    org = client.post("/api/orgs", headers=auth(t), json={"name": "Workspace Co", "accept_terms": True}).json()
    ids = _workspace_org(org["id"])
    with SessionLocal() as s:
        acct = models.CloudAccount(org_id=ids["org"], provider="aws", name="Lead AWS", region="us-east-1",
                                   provider_account_id="111111111111", owner_user_id=ids["dev"], shared=True,
                                   connection_state="connected", creds_enc="x", workspace_id=ids["workspace"],
                                   permissions=["ReadOnlyAccess"])
        s.add(acct)
        s.flush()
        plan = models.Plan(org_id=ids["org"], created_by=ids["dev"], title="Lead plan", summary="", actions=[],
                           risks=[], kind="actions", status="proposed", provider="aws", region="us-east-1",
                           workspace_id=ids["workspace"], account_id=acct.id, plan_hash="not-the-digest")
        s.add(plan)
        s.commit()
        pid = plan.id
        dev = s.get(models.User, ids["dev"])
        viewer = s.get(models.User, ids["viewer"])
        assert contexts.can_approve(s, dev, plan)[0] is True
        assert contexts.can_approve(s, viewer, plan)[0] is False
    lead = client.post(f"/api/plans/{pid}/approve", headers=auth(create_token(ids["dev"], ids["org"])),
                       json={"plan_hash": "not-the-digest"})
    assert lead.status_code != 403, lead.text
    denied = client.post(f"/api/plans/{pid}/approve", headers=auth(create_token(ids["viewer"], ids["org"])),
                         json={"plan_hash": "not-the-digest"})
    assert denied.status_code == 403


def test_workspace_membership_limits_cloud_connections(client):
    t = register(client, "ws-owner@example.com")
    org = client.post("/api/orgs", headers=auth(t), json={"name": "Workspace Co", "accept_terms": True}).json()
    ids = _workspace_org(org["id"])
    body = {"provider": "aws", "method": "fast", "name": "Workspace AWS", "permissions": ["ReadOnlyAccess"],
            "workspace_id": ids["workspace"]}
    viewer = client.post("/api/connections", headers=auth(create_token(ids["viewer"], ids["org"])), json=body)
    assert viewer.status_code == 403 and viewer.json()["detail"]["code"] == "forbidden"
    lead = client.post("/api/connections", headers=auth(create_token(ids["dev"], ids["org"])), json=body)
    assert lead.status_code == 200, lead.text
    assert lead.json()["connection"]["workspace_id"] == ids["workspace"]


def test_connection_setup_cannot_be_edited_by_a_viewer(client):
    t = register(client, "ws-owner@example.com")
    org = client.post("/api/orgs", headers=auth(t), json={"name": "Workspace Co", "accept_terms": True}).json()
    ids = _workspace_org(org["id"])
    with SessionLocal() as s:
        a = models.CloudAccount(org_id=ids["org"], provider="aws", name="Shared AWS", region="us-east-1",
                                owner_user_id=ids["owner"], shared=True, connection_state="connecting",
                                permissions=["ReadOnlyAccess"], connection_meta={"external_id": "dora-test"})
        s.add(a)
        s.commit()
        aid = a.id
    r = client.post(f"/api/connections/{aid}/setup", headers=auth(create_token(ids["viewer"], ids["org"])),
                    json={"values": {"role_arn": "arn:aws:iam::111111111111:role/Hijacked"}})
    assert r.status_code == 403
    ok = client.post(f"/api/connections/{aid}/setup", headers=auth(create_token(ids["owner"], ids["org"])),
                     json={"values": {"role_arn": "arn:aws:iam::111111111111:role/DoraConnection"}})
    assert ok.status_code == 200


def test_chats_are_isolated_between_contexts(client):
    t = register(client, "ws-owner@example.com")
    org = client.post("/api/orgs", headers=auth(t), json={"name": "Workspace Co", "accept_terms": True}).json()
    ids = _workspace_org(org["id"])
    with SessionLocal() as s:
        c = models.Conversation(org_id=ids["org"], user_id=ids["owner"], provider="aws", title="Org chat")
        s.add(c)
        s.commit()
        cid = c.id
    org_token = create_token(ids["owner"], ids["org"])
    personal_token = create_token(ids["owner"], ids["personal"])
    assert client.get(f"/api/worlds/chats/{cid}", headers=auth(org_token)).status_code == 200
    assert client.get(f"/api/worlds/chats/{cid}", headers=auth(personal_token)).status_code == 404
    assert client.get(f"/api/chats/{cid}", headers=auth(personal_token)).status_code == 404
    listed = client.get("/api/chats", headers=auth(personal_token)).json()
    assert cid not in [x["id"] for x in listed["chats"]]


def test_audit_detail_is_redacted_for_viewers(client):
    t = register(client, "ws-owner@example.com")
    org = client.post("/api/orgs", headers=auth(t), json={"name": "Workspace Co", "accept_terms": True}).json()
    ids = _workspace_org(org["id"])
    with SessionLocal() as s:
        s.add(models.Audit(org_id=ids["org"], user_id=ids["owner"], event="cloud.connected",
                           detail={"role_arn": "arn:aws:iam::111111111111:role/Dora", "outcome": "recorded"}))
        s.commit()
    visible = client.get("/api/audit", headers=auth(create_token(ids["viewer"], ids["org"]))).json()
    row = next(x for x in visible if x["event"] == "cloud.connected")
    assert "role_arn" not in row["detail"] and row["user_id"] is None
    full = client.get("/api/audit", headers=auth(create_token(ids["owner"], ids["org"]))).json()
    row = next(x for x in full if x["event"] == "cloud.connected")
    assert row["detail"]["role_arn"].startswith("arn:aws:iam::")


def test_verification_reports_identity_and_permissions_separately():
    ok = connections._permission_report("aws", ["ReadOnlyAccess"], level="attached_policies", checked=["ReadOnlyAccess"])
    assert ok["identity_verified"] is True and ok["permissions_verified"] is True
    assert ok["checked"] == ["ReadOnlyAccess"] and ok["selected"] == 1
    unknown = connections._all_unverified("aws", ["ReadOnlyAccess"], "identity_only", "iam_policy_inspection_failed")
    assert unknown["identity_verified"] is True and unknown["permissions_verified"] is False
    assert unknown["unverified"] == ["ReadOnlyAccess"]
    partial = connections._gcp_report(["roles/viewer", "roles/cloudsql.viewer"],
                                      ["roles/viewer", "roles/cloudsql.viewer"], True, [])
    assert partial["checked"] == ["roles/viewer"] and partial["unverified"] == ["roles/cloudsql.viewer"]
    assert partial["permissions_verified"] is False


def test_console_and_terms_pages_are_served(client):
    assert "Dora Console" in client.get("/console").text
    assert "Terms" in client.get("/terms").text
