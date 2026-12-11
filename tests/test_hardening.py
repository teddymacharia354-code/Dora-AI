"""Regression tests for the hardening pass: workspace policy enforcement, chat/account consistency across
workspaces, AI provider failure handling and account-deletion completeness."""
import os
import tempfile
import time

os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "hardening.db"))

import pytest
from fastapi.testclient import TestClient

from app import ai_providers, authcore, bindings, cloud_chat, connections, contexts, models, org_api, storage
from app.config import settings
from app.db import Base, SessionLocal, engine
from app.main import app
from app.security import create_token, encrypt_json

GOOD = "correct-horse-battery"


@pytest.fixture()
def client():
    # Many tests register an account from the same test client address; reset the per-minute limiter.
    authcore.login_limiter.reset()
    authcore.ip_limiter.reset()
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


def verify(email):
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email=email).one()
        u.email_verified = True
        s.commit()


def seed_org(client, name="Hardening Co"):
    t = register(client)
    org = client.post("/api/orgs", headers=auth(t), json={"name": name, "accept_terms": True}).json()
    verify("owner@example.com")
    return org["token"], org


def _workspaces(org_id):
    with SessionLocal() as s:
        a = models.Workspace(org_id=org_id, name="Alpha", slug="alpha")
        b = models.Workspace(org_id=org_id, name="Beta", slug="beta")
        s.add_all([a, b])
        s.flush()
        s.commit()
        return a.id, b.id


def _account(org_id, workspace_id=None, name="AWS", provider="aws"):
    with SessionLocal() as s:
        a = models.CloudAccount(org_id=org_id, provider=provider, name=name, region="us-east-1",
                                provider_account_id="111111111111", creds_enc=encrypt_json({"x": "y"}),
                                owner_user_id=None, shared=True, connection_state="connected",
                                permissions=["ReadOnlyAccess"], workspace_id=workspace_id)
        s.add(a)
        s.flush()
        s.commit()
        return a.id


# ---------------------------------------------------------------- workspace policies

def test_workspace_policy_can_narrow_allowed_providers(client):
    t, org = seed_org(client)
    alpha, _ = _workspaces(org["id"])
    r = client.put(f"/api/orgs/{org['id']}/policies", headers=auth(t),
                   json={"key": "allowed_providers", "value": ["aws"], "workspace_id": alpha})
    assert r.status_code == 200, r.text
    body = {"provider": "gcp", "method": "fast", "name": "GCP in AWS workspace",
            "permissions": ["roles/viewer"], "workspace_id": alpha}
    refused = client.post("/api/connections", headers=auth(t), json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "provider_not_allowed"
    # The same provider is still allowed org-wide (the workspace policy only narrows its workspace).
    assert client.post("/api/connections", headers=auth(t), json={**body, "workspace_id": None}).status_code == 200


def test_workspace_verification_rechecks_the_workspace_policy(client):
    t, org = seed_org(client)
    alpha, _ = _workspaces(org["id"])
    body = {"provider": "gcp", "method": "fast", "name": "Draft GCP", "permissions": ["roles/viewer"],
            "workspace_id": alpha}
    made = client.post("/api/connections", headers=auth(t), json=body)
    assert made.status_code == 200, made.text
    aid = made.json()["connection"]["id"]
    client.put(f"/api/orgs/{org['id']}/policies", headers=auth(t),
               json={"key": "allowed_providers", "value": ["aws"], "workspace_id": alpha})
    out = client.post(f"/api/connections/{aid}/verify", headers=auth(t), json={"values": {}})
    assert out.status_code == 403 and out.json()["detail"]["code"] == "provider_not_allowed"


# ---------------------------------------------------------------- chat / account consistency

def test_resolve_never_uses_an_account_from_another_workspace(client):
    t, org = seed_org(client)
    alpha, beta = _workspaces(org["id"])
    acct = _account(org["id"], workspace_id=alpha)
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email="owner@example.com").one()
        conv = models.Conversation(org_id=org["id"], user_id=u.id, provider="aws", account_id=acct, workspace_id=beta)
        s.add(conv)
        s.commit()
        u.org_id = org["id"]  # the active context the request carries
        b = bindings.resolve(s, u, conv)
        assert b["account"] is None and b["source"] == "workspace_mismatch"
        with pytest.raises(bindings.BindingError):
            bindings.switch(s, u, conv, account_id=acct, region="us-east-1")
        # The same account is usable inside its own workspace.
        assert bindings.can_use(u, s.get(models.CloudAccount, acct), alpha) is True


def test_chat_cannot_move_to_a_workspace_without_its_account(client):
    _, org = seed_org(client)
    alpha, beta = _workspaces(org["id"])
    acct = _account(org["id"], workspace_id=alpha)
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email="owner@example.com").one()
        conv = models.Conversation(org_id=org["id"], user_id=u.id, provider="aws", account_id=acct,
                                   workspace_id=alpha)
        s.add(conv)
        s.commit()
        cid, uid = conv.id, u.id
    token = create_token(uid, org["id"])
    moved = client.post(f"/api/worlds/chats/{cid}/switch", headers=auth(token), json={"workspace_id": beta})
    assert moved.status_code == 409 and moved.json()["detail"]["code"] == "account_not_in_workspace"
    ok = client.post(f"/api/worlds/chats/{cid}/switch", headers=auth(token),
                     json={"workspace_id": beta, "account_id": _account(org["id"], workspace_id=beta, name="Beta AWS")})
    assert ok.status_code == 200, ok.text
    assert ok.json()["workspace_id"] == beta
    # Only accounts of the current workspace are offered.
    ctx = client.get(f"/api/worlds/chats/{cid}/context", headers=auth(token)).json()
    assert [a["name"] for a in ctx["accounts"]] == ["Beta AWS"]


def test_workspace_viewer_cannot_propose_a_plan(client):
    _, org = seed_org(client)
    alpha, _ = _workspaces(org["id"])
    acct = _account(org["id"], workspace_id=alpha)
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(email="owner@example.com").one()
        viewer = models.User(email="viewer@example.com", password_hash="x", org_id=org["id"], role="viewer")
        s.add(viewer)
        s.flush()
        s.add(models.Membership(user_id=viewer.id, org_id=org["id"], role="viewer"))
        s.add(models.WorkspaceMember(workspace_id=alpha, user_id=viewer.id, role="viewer"))
        conv = models.Conversation(org_id=org["id"], user_id=viewer.id, provider="aws", account_id=acct,
                                   workspace_id=alpha, region="us-east-1")
        s.add(conv)
        s.commit()
        viewer.org_id = org["id"]
        out = cloud_chat.agent.run_tool(s, viewer, conv, "deploy", {
            "workspace": "viewer-plan", "files": {"main.tf": "resource \"null_resource\" \"x\" {}"},
            "title": "x", "summary": ""}, [])
        assert "error" in out and "role" in out["error"].lower()
        assert s.query(models.Plan).filter_by(created_by=viewer.id).count() == 0
        assert owner.id != viewer.id


def test_workspace_chat_send_reports_a_binding_mismatch(client):
    _, org = seed_org(client)
    alpha, beta = _workspaces(org["id"])
    acct = _account(org["id"], workspace_id=alpha)
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email="owner@example.com").one()
        conv = models.Conversation(org_id=org["id"], user_id=u.id, provider="aws", account_id=acct,
                                   workspace_id=beta)
        s.add(conv)
        s.commit()
        cid, uid = conv.id, u.id
    r = client.post(f"/api/worlds/chats/{cid}/send", headers=auth(create_token(uid, org["id"])),
                    json={"text": "hello"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "account_not_in_workspace"


# ---------------------------------------------------------------- AI provider failure handling

def test_provider_fallback_on_empty_and_malformed_answers(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "k")
    monkeypatch.setattr(settings, "groq_api_key", "k")
    monkeypatch.setattr(settings, "openrouter_api_key", "k")
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "ai_provider_order", "gemini,groq,openrouter")

    def fake_gemini(system, messages, tools, timeout=None):
        return ai_providers.AIResult(error="empty_response", provider="gemini")

    def fake_openai(provider, system, messages, tools, timeout=None):
        if provider == "groq":
            return ai_providers.AIResult(error="malformed_response", provider=provider)
        return ai_providers.AIResult(text="served", provider=provider)

    monkeypatch.setattr(ai_providers, "_call_gemini", fake_gemini)
    monkeypatch.setattr(ai_providers, "_call_openai_like", fake_openai)
    res = ai_providers.complete("sys", [{"role": "user", "content": "hi"}])
    assert res.text == "served" and res.provider == "openrouter"
    assert [a["provider"] for a in res.attempts] == ["gemini", "groq"]
    assert [a["error"] for a in res.attempts] == ["empty_response", "malformed_response"]


def test_slow_provider_is_bounded_and_the_next_one_serves(monkeypatch):
    import requests

    monkeypatch.setattr(settings, "gemini_api_key", "k")
    monkeypatch.setattr(settings, "groq_api_key", "k")
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "ai_provider_order", "gemini,groq")
    monkeypatch.setattr(settings, "ai_attempt_timeout", 0.05)

    def hang(*a, **k):
        time.sleep(0.2)
        raise requests.Timeout("slow")

    monkeypatch.setattr(ai_providers, "_call_gemini", hang)
    monkeypatch.setattr(ai_providers, "_call_openai_like",
                        lambda provider, *a, **k: ai_providers.AIResult(text="fast", provider=provider))
    t0 = time.monotonic()
    res = ai_providers.complete("sys", [{"role": "user", "content": "hi"}])
    assert res.text == "fast" and time.monotonic() - t0 < 1.0
    assert res.attempts[0]["error"] == "timeout"


def test_invalid_tool_arguments_are_reported_not_executed():
    assert ai_providers._openai_args("{not json") == ({}, "invalid_json")
    assert ai_providers._openai_args("[1,2]") == ({}, "not_an_object")
    assert ai_providers._openai_args('{"a": 1}') == ({"a": 1}, None)


# ---------------------------------------------------------------- agent loop guards

def _cloud_chat(db, org_id, account_id, workspace_id=None):
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email="owner@example.com").one()
        conv = models.Conversation(org_id=org_id, user_id=u.id, provider="aws", account_id=account_id,
                                   workspace_id=workspace_id, region="us-east-1")
        s.add(conv)
        s.commit()
        return s.get(models.User, u.id), s.get(models.Conversation, conv.id)


def test_repeated_tool_calls_are_not_executed_again(client, monkeypatch):
    t, org = seed_org(client)
    acct = _account(org["id"])
    monkeypatch.setattr(cloud_chat.ai_providers, "complete", lambda *a, **k: ai_providers.AIResult(
        text="", provider="fake", model="fake",
        tool_calls=[{"id": f"c{i}", "name": "get_context", "args": {}} for i in range(3)]))
    ran = []

    def fake_tool(db, user, conv, name, args, plan_ids):
        ran.append(name)
        return {"ok": True}

    monkeypatch.setattr(cloud_chat.agent, "run_tool", fake_tool)
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email="owner@example.com").one()
        conv = models.Conversation(org_id=org["id"], user_id=u.id, provider="aws", account_id=acct,
                                   region="us-east-1")
        s.add(conv)
        s.commit()
        u.org_id = org["id"]
        cloud_chat.send(s, u, conv, "hello")
    assert len(ran) == 2  # the third identical call is refused, not executed


def test_invalid_arguments_and_loop_exhaustion_are_honest(client, monkeypatch):
    t, org = seed_org(client)
    acct = _account(org["id"])
    monkeypatch.setattr(settings, "ai_max_tool_calls", 2)
    calls = {"n": 0}
    ran = []

    def fake_complete(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return ai_providers.AIResult(text="", provider="fake",
                                         tool_calls=[{"id": "c1", "name": "deploy", "args": {},
                                                      "args_error": "invalid_json"}])
        return ai_providers.AIResult(text="", provider="fake", tool_calls=[
            {"id": "c2", "name": "get_context", "args": {"n": 2}}])

    monkeypatch.setattr(cloud_chat.ai_providers, "complete", fake_complete)

    def fake_tool(db, user, conv, name, args, plan_ids):
        ran.append(name)
        return {"ok": True}

    monkeypatch.setattr(cloud_chat.agent, "run_tool", fake_tool)
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email="owner@example.com").one()
        conv = models.Conversation(org_id=org["id"], user_id=u.id, provider="aws", account_id=acct,
                                   region="us-east-1")
        s.add(conv)
        s.commit()
        u.org_id = org["id"]
        out = cloud_chat.send(s, u, conv, "build me a bucket")
    assert ran == ["get_context"]  # the malformed deploy call never executed
    assert out["error"] == "tool_limit" and "stopped after 2 steps" in out["reply"]
    assert out["timings"]["steps"] == 2 and out["timings"]["tool_calls"] == 2


# ---------------------------------------------------------------- account deletion

def test_deletion_removes_content_and_files_but_keeps_anonymized_audit(client, monkeypatch):
    deleted = []
    monkeypatch.setattr(storage, "delete", lambda key: deleted.append(key))
    t, org = seed_org(client)
    register(client, "successor@example.com")
    verify("successor@example.com")
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email="owner@example.com").one()
        successor = s.query(models.User).filter_by(email="successor@example.com").one()
        successor_id = successor.id
        s.add(models.Membership(user_id=successor_id, org_id=org["id"], role="admin"))
        personal = models.Org(name="Personal", is_personal=True, owner_user_id=u.id)
        s.add(personal)
        s.flush()
        s.add(models.Membership(user_id=u.id, org_id=personal.id, role="owner"))
        acct = models.CloudAccount(org_id=personal.id, provider="aws", name="Mine", region="us-east-1",
                                   creds_enc="enc", status="active", owner_user_id=u.id)
        s.add(acct)
        s.flush()
        conv = models.Conversation(org_id=personal.id, user_id=u.id, provider="aws", account_id=acct.id)
        s.add(conv)
        s.flush()
        s.add(models.Message(conversation_id=conv.id, role="user", content="hello"))
        plan = models.Plan(org_id=personal.id, account_id=acct.id, conversation_id=conv.id, created_by=u.id,
                           title="P", summary="", actions=[], risks=[], plan_hash="h", status="completed",
                           kind="terraform", workspace_id=None, tf={"outputs_key": "org/1/out/x"})
        s.add(plan)
        s.flush()
        s.add(models.Job(plan_id=plan.id, phase="tf_plan", status="completed", log=[]))
        s.add(models.TfArtifact(plan_id=plan.id, files={"main.tf": ""}, config_hash="c", plan_key="org/1/plan/x",
                                gen_key="org/1/gen/x", assets={"assets/a": {"key": "org/1/asset/x"}}))
        s.add(models.Attachment(org_id=personal.id, user_id=u.id, name="a.txt", s3_key="org/1/asset/a"))
        s.add(models.Memory(org_id=personal.id, user_id=u.id, kind="note", key="k", value="v"))
        s.add(models.Resource(org_id=personal.id, user_id=u.id, account_id=acct.id, provider="aws",
                              type="aws_s3_bucket", name="b"))
        s.add(models.WorkspaceSnapshot(user_id=u.id, org_id=personal.id, content_hash="h", taken_at=models.now(),
                                       location="s3", s3_key="org/1/snap/x", size=1))
        s.add(models.Audit(org_id=personal.id, user_id=u.id, event="cloud.chat.turn", detail={}))
        s.commit()
        uid = u.id
        plan_id = plan.id
    from datetime import timedelta
    with SessionLocal() as s:
        s.get(models.User, uid).deletion_due_at = models.now() - timedelta(days=1)
        s.commit()
        assert org_api.purge_due(s) == 0
        assert s.get(models.User, uid).email == "owner@example.com"
    transfer = client.post(f'/api/orgs/{org["id"]}/ownership', headers=auth(t), json={"user_id": successor_id})
    assert transfer.status_code == 200, transfer.text
    with SessionLocal() as s:
        assert org_api.purge_due(s) == 1
        s.expire_all()
        assert s.get(models.User, uid).email.startswith("deleted-")
        assert s.get(models.Plan, plan_id) is None
        assert s.query(models.Message).count() == 0
        assert s.query(models.TfArtifact).count() == 0
        assert s.query(models.Job).filter_by(plan_id=plan_id).count() == 0
        assert s.query(models.Attachment).count() == 0
        assert s.query(models.Memory).filter_by(user_id=uid).count() == 0
        assert s.query(models.Resource).filter_by(user_id=uid).count() == 0
        assert s.query(models.WorkspaceSnapshot).filter_by(user_id=uid).count() == 0
        assert s.query(models.CloudAccount).filter_by(name="Mine").count() == 0
        assert s.query(models.Audit).filter_by(user_id=uid).count() == 0
        assert s.query(models.Audit).filter_by(event="account.deleted").count() == 1
    for key in ("org/1/plan/x", "org/1/gen/x", "org/1/asset/x", "org/1/asset/a", "org/1/snap/x", "org/1/out/x"):
        assert key in deleted
