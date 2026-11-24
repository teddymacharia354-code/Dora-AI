"""Hybrid AI endpoints: Gemini tool schema, argument normalisation, snapshot compaction and the turn API."""
import os
import tempfile
os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "hy.db"))
import pytest
from fastapi.testclient import TestClient
from app import agent, aws, hybrid_api, models
from app.db import Base, engine, SessionLocal
from app.main import app
from app.security import create_token, encrypt_json


def _walk(schema, path="$"):
    yield path, schema
    for k, v in (schema.get("properties") or {}).items():
        yield from _walk(v, f"{path}.{k}")
    if isinstance(schema.get("items"), dict):
        yield from _walk(schema["items"], path + "[]")


def test_gemini_tools_have_no_free_form_maps():
    tools = hybrid_api.gemini_tools()
    assert {t["name"] for t in tools} == {t["name"] for t in agent.TOOLS}
    for t in tools:
        for path, s in _walk(t.get("parameters") or {"type": "object", "properties": {"x": {"type": "string"}}}):
            if s.get("type") == "object":
                assert s.get("properties"), f"{t['name']} {path}: Gemini cannot fill an object without properties"
    dep = next(t for t in tools if t["name"] == "deploy")["parameters"]["properties"]
    assert dep["files"]["type"] == "array" and dep["assets"]["type"] == "array"


def test_normalize_deploy_args():
    a = hybrid_api.normalize_args("deploy", {
        "files": [{"name": "main.tf", "content": "x"}],
        "assets": [{"path": "index.html", "content": "<h1>hi</h1>"}, {"path": "assets/up.sh", "attachment_id": 7.0}]})
    assert a["files"] == {"main.tf": "x"}
    assert a["assets"] == {"assets/index.html": {"content": "<h1>hi</h1>"}, "assets/up.sh": {"attachment_id": 7}}
    assert hybrid_api.normalize_args("cloud_inspect", {"account_id": 3.0, "what": "s3"})["account_id"] == 3


def test_compact_rows():
    rows = hybrid_api.compact("aws", "ec2", {"instances": [
        {"id": "i-1", "type": "t3.micro", "state": "running", "public_ip": "1.2.3.4", "name": "web", "managed_by_dora": True}]})
    assert rows == [{"kind": "EC2 instance", "name": "web", "id": "i-1", "status": "running", "size": "t3.micro",
                     "public_ip": "1.2.3.4", "dora": True}]
    sg = hybrid_api.compact("aws", "security_groups", {"world_open_ingress_rules": [
        {"group": "sg-1", "name": "ssh", "protocol": "tcp", "from": 22, "to": 22}]})
    assert sg[0]["warning"] == "open to the internet" and sg[0]["ports"] == "[22, 22]"
    vm = hybrid_api.compact("azure", "vms", {"vms": [{"name": "v", "location": "westeurope", "power_state": "PowerState/running"}]})
    assert vm[0]["status"] == "running"


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    org, org2 = models.Org(name="o"), models.Org(name="o2")
    s.add_all([org, org2]); s.flush()
    u = models.User(email="a@x.com", password_hash="x", org_id=org.id, role="admin")
    other = models.User(email="z@x.com", password_hash="x", org_id=org2.id, role="admin")
    s.add_all([u, other]); s.flush()
    s.add(models.CloudAccount(org_id=org.id, provider="aws", name="AWS test", region="us-east-1", owner_user_id=u.id,
                              shared=True, creds_enc=encrypt_json({"access_key_id": "k", "secret_access_key": "s",
                                                                   "region": "us-east-1"})))
    s.commit()
    c = TestClient(app)
    yield c, {"Authorization": "Bearer " + create_token(u.id)}, {"Authorization": "Bearer " + create_token(other.id)}
    s.close()


def test_config_is_public_and_hides_debug_token_by_default(client):
    c, _, _ = client
    d = c.get("/api/hybrid/config").json()
    assert d["firebase"]["projectId"] and d["tools"]
    assert "debug_token" not in d["appcheck"]


def test_debug_token_is_never_returned_even_if_legacy_setting_exists(client, monkeypatch):
    c, _, _ = client
    monkeypatch.setattr(hybrid_api.settings, "appcheck_debug_token", "secret-debug-token", raising=False)
    d = c.get("/api/hybrid/config").json()
    assert "debug_token" not in d["appcheck"]
    assert "secret-debug-token" not in str(d)


def test_turn_tool_call_limit_is_enforced_server_side(client, monkeypatch):
    c, h, _ = client
    st = c.post("/api/hybrid/turn/start", json={"message": "list my accounts"}, headers=h).json()
    monkeypatch.setattr(agent, "run_tool", lambda *args, **kwargs: [])
    payload = {"conversation_id": st["conversation_id"], "turn_id": st["turn_id"], "name": "list_cloud_accounts", "args": {}}
    for _ in range(hybrid_api.MAX_TOOL_CALLS_PER_TURN):
        assert c.post("/api/hybrid/tool", json=payload, headers=h).status_code == 200
    blocked = c.post("/api/hybrid/tool", json=payload, headers=h)
    assert blocked.status_code == 429
    assert "24 tool calls" in blocked.json()["detail"]


def test_turn_flow_and_isolation(client):
    c, h, other = client
    st = c.post("/api/hybrid/turn/start", json={"message": "list my accounts, key AKIAIOSFODNN7EXAMPLE"}, headers=h).json()
    assert "AKIAIOSFODNN7EXAMPLE" not in st["turn"] and st["notice"]
    assert "You are Dora" in st["system"]
    cid = st["conversation_id"]
    t = c.post("/api/hybrid/tool", json={"conversation_id": cid, "turn_id": st["turn_id"], "name": "list_cloud_accounts", "args": {}}, headers=h).json()
    assert t["result"][0]["name"] == "AWS test"
    assert c.post("/api/hybrid/tool", json={"conversation_id": cid, "turn_id": st["turn_id"], "name": "rm_rf", "args": {}}, headers=h).json()["result"]["error"]
    # another org's user can't touch this chat
    assert c.post("/api/hybrid/tool", json={"conversation_id": cid, "turn_id": st["turn_id"], "name": "list_cloud_accounts"}, headers=other).status_code == 404
    f = c.post("/api/hybrid/turn/finish", json={"conversation_id": cid, "turn_id": st["turn_id"], "user_text": st["user_text"], "reply": "You have 1 account.",
                                                "plan_ids": [999], "inference_source": "in_cloud", "notice": st["notice"]}, headers=h).json()
    assert f["plan_ids"] == [] and f["reply"].startswith("Heads up")
    msgs = c.get(f"/api/chats/{cid}", headers=h).json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]


def test_snapshot_uses_read_only_inspect(client, monkeypatch):
    c, h, _ = client
    calls = []

    def fake(creds, what):
        calls.append(what)
        if what == "ec2":
            return {"instances": [{"id": "i-9", "type": "t3.small", "state": "stopped", "name": "api"}]}
        if what == "s3":
            raise RuntimeError("AccessDenied")
        return {"world_open_ingress_rules": []}
    monkeypatch.setattr(aws, "inspect", fake)
    d = c.get("/api/hybrid/snapshot", headers=h).json()
    acct = d["accounts"][0]
    assert set(calls) == {"ec2", "s3", "security_groups"}
    assert acct["resources"][0]["name"] == "api" and acct["errors"] == ["s3: RuntimeError"]
