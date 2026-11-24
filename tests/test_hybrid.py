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
def client(monkeypatch):
    monkeypatch.setattr(storage, "enabled", lambda: False)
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
    assert blocked.json()["detail"]["code"] == "tool_limit" and "24 tool calls" in blocked.json()["detail"]["message"]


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
    finish_body = {"conversation_id": cid, "turn_id": st["turn_id"], "user_text": st["user_text"], "reply": "You have 1 account.",
                    "plan_ids": [999], "inference_source": "in_cloud", "notice": st["notice"]}
    f = c.post("/api/hybrid/turn/finish", json=finish_body, headers=h).json()
    assert f["plan_ids"] == [] and f["reply"].startswith("Heads up")
    # A lost HTTP response followed by a client retry must return the committed turn, not duplicate it.
    repeated = c.post("/api/hybrid/turn/finish", json=finish_body, headers=h)
    assert repeated.status_code == 200 and repeated.json()["reply"] == f["reply"]
    failed_after_commit = c.post("/api/hybrid/turn/fail", json={
        "conversation_id": cid, "turn_id": st["turn_id"], "user_text": st["user_text"], "partial": "stale"
    }, headers=h).json()
    assert failed_after_commit["already_completed"] is True and failed_after_commit["reply"] == f["reply"]
    msgs = c.get(f"/api/chats/{cid}", headers=h).json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["turn_status"] == "complete"


def test_explicit_new_chat_action_always_creates_a_fresh_conversation(client):
    c, h, _ = client
    first = c.post("/api/chats", json={}, headers=h).json()
    second = c.post("/api/chats", json={"force_new": True}, headers=h).json()
    third = c.post("/api/chats", json={"force_new": True}, headers=h).json()
    assert len({first["id"], second["id"], third["id"]}) == 3
    # Older clients that omit force_new retain the server's empty-draft reuse behaviour.
    reused = c.post("/api/chats", json={}, headers=h).json()
    assert reused["id"] == third["id"]


def test_failed_turn_is_persisted_and_retry_updates_same_exchange(client):
    c, h, _ = client
    start = c.post("/api/hybrid/turn/start", json={"message": "Explain a VPC"}, headers=h).json()
    cid, tid = start["conversation_id"], start["turn_id"]
    failed = c.post("/api/hybrid/turn/fail", json={
        "conversation_id": cid, "turn_id": tid, "user_text": start["user_text"],
        "partial": "A VPC is a logically isolated network."
    }, headers=h)
    assert failed.status_code == 200
    retry_id = failed.json()["retry_turn_id"]
    repeated = c.post("/api/hybrid/turn/fail", json={
        "conversation_id": cid, "turn_id": tid, "user_text": start["user_text"], "partial": "ignored"
    }, headers=h)
    assert repeated.status_code == 200 and repeated.json()["retry_turn_id"] == retry_id
    msgs = c.get(f"/api/chats/{cid}", headers=h).json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["turn_status"] == "failed" and msgs[1]["content"].startswith("A VPC")

    retry = c.post("/api/hybrid/turn/start", json={
        "message": "Explain a VPC", "conversation_id": cid, "retry_turn_id": retry_id
    }, headers=h).json()
    assert all(m["content"] != "Explain a VPC" and m["content"] != "A VPC is a logically isolated network."
               for m in retry["history"])
    done = c.post("/api/hybrid/turn/finish", json={
        "conversation_id": cid, "turn_id": retry["turn_id"], "user_text": retry["user_text"],
        "reply": "A VPC is a logically isolated virtual network.", "retry_turn_id": retry_id
    }, headers=h)
    assert done.status_code == 200
    msgs = c.get(f"/api/chats/{cid}", headers=h).json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["content"] == "A VPC is a logically isolated virtual network."
    assert msgs[1]["turn_status"] == "complete"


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


# ---------- v4: snapshot engine, summaries, offline sync, retired endpoints ----------
from app import snapshots, storage  # noqa: E402,F401


def _fake_inspect(monkeypatch, state="running"):
    monkeypatch.setattr(aws, "inspect", lambda creds, what: {"instances": [
        {"id": "i-1", "type": "t3.micro", "state": state, "name": "web"}]} if what == "ec2" else {})


def test_snapshot_is_stored_once_and_skipped_when_unchanged(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    a = c.post("/api/hybrid/snapshot", json={"reason": "first"}, headers=h).json()
    assert a["meaningful"] and a["changed"] is True and a["location"] == "db" and a["store_error"] is None
    b = c.post("/api/hybrid/snapshot", json={"reason": "interval"}, headers=h).json()
    assert b["changed"] is False and b["stored_at"] == a["stored_at"]
    _fake_inspect(monkeypatch, "stopped")
    d = c.post("/api/hybrid/snapshot", json={"reason": "plan_completed"}, headers=h).json()
    assert d["changed"] is True
    s = SessionLocal()
    assert s.query(models.WorkspaceSnapshot).count() == 1  # one row per user, replaced in place
    s.close()
    latest = c.get("/api/hybrid/snapshot/latest", headers=h).json()
    assert latest["snapshot"]["accounts"][0]["resources"][0]["status"] == "stopped"


def test_snapshot_never_contains_credentials(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    d = c.post("/api/hybrid/snapshot", json={}, headers=h).json()
    text = str(d["snapshot"])
    assert "secret_access_key" not in text and "access_key_id" not in text
    assert set(d["snapshot"]) >= {"accounts", "projects", "plans", "chats", "preferences", "content_hash"}


def test_failed_upload_keeps_previous_snapshot(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    first = c.post("/api/hybrid/snapshot", json={}, headers=h).json()
    monkeypatch.setattr(storage, "enabled", lambda: True)

    def boom(*a, **k):
        raise storage.StorageError("could not write to storage: EndpointConnectionError")
    monkeypatch.setattr(storage, "put", boom)
    _fake_inspect(monkeypatch, "stopped")
    r = c.post("/api/hybrid/snapshot", json={}, headers=h).json()
    assert r["store_error"] == "snapshot_upload_failed" and r["snapshot"]  # browser still gets it to cache
    monkeypatch.setattr(storage, "enabled", lambda: False)
    latest = c.get("/api/hybrid/snapshot/latest", headers=h).json()
    assert latest["stored_at"] == first["stored_at"]
    assert latest["snapshot"]["accounts"][0]["resources"][0]["status"] == "running"


def test_s3_snapshot_uses_stable_key(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    blobs = {}
    monkeypatch.setattr(storage, "enabled", lambda: True)
    monkeypatch.setattr(storage, "put", lambda k, d, ct="": blobs.__setitem__(k, d) or k)
    monkeypatch.setattr(storage, "get", lambda k: blobs[k])
    c.post("/api/hybrid/snapshot", json={}, headers=h)
    _fake_inspect(monkeypatch, "stopped")
    c.post("/api/hybrid/snapshot", json={}, headers=h)
    assert len(blobs) == 1 and next(iter(blobs)).endswith("/snapshots/user-1.json")
    assert c.get("/api/hybrid/snapshot/latest", headers=h).json()["location"] == "s3"


def test_latest_snapshot_is_per_user(client, monkeypatch):
    c, h, other = client
    _fake_inspect(monkeypatch)
    c.post("/api/hybrid/snapshot", json={}, headers=h)
    r = c.get("/api/hybrid/snapshot/latest", headers=other)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_snapshot"


def test_empty_workspace_snapshot_is_not_stored(client):
    c, _, other = client  # the other org has no accounts, projects or chats
    d = c.post("/api/hybrid/snapshot", json={}, headers=other).json()
    assert d["meaningful"] is False and d["stored_at"] is None


def _turn(c, h, text, reply="ok", cid=None):
    st = c.post("/api/hybrid/turn/start", json={"message": text, "conversation_id": cid}, headers=h).json()
    return c.post("/api/hybrid/turn/finish", json={"conversation_id": st["conversation_id"], "turn_id": st["turn_id"],
                                                   "user_text": st["user_text"], "reply": reply,
                                                   "inference_source": "in_cloud"}, headers=h).json()


def test_summary_round_trip(client, monkeypatch):
    c, h, _ = client
    from app import memory
    monkeypatch.setattr(memory, "pending_fold", lambda db, conv: {"through": 2, "previous": "", "messages": []})
    f = _turn(c, h, "hello")
    assert f["summarize"]["through"] == 2
    bad = c.post("/api/hybrid/summary", json={"conversation_id": f["conversation_id"], "through": 1, "summary": "x"}, headers=h)
    assert bad.status_code == 409 and bad.json()["detail"]["code"] == "summary_stale"
    ok = c.post("/api/hybrid/summary", json={"conversation_id": f["conversation_id"], "through": 2,
                                            "summary": "User said hi. key AKIAIOSFODNN7EXAMPLE",
                                            "inference_source": "on_device"}, headers=h)
    assert ok.status_code == 200
    s = SessionLocal()
    conv = s.get(models.Conversation, f["conversation_id"])
    assert conv.summary_through == 2 and "AKIAIOSFODNN7EXAMPLE" not in conv.summary
    s.close()


def test_offline_sync_is_idempotent_and_isolated(client):
    c, h, other = client
    body = {"conversation_id": None, "turns": [
        {"id": "t-12345678", "user_text": "what is running?", "reply": "web is running", "source": "on_device"}]}
    r = c.post("/api/hybrid/offline/sync", json=body, headers=h).json()
    assert r["saved"] == 1 and r["conversation_id"]
    body["conversation_id"] = r["conversation_id"]
    assert c.post("/api/hybrid/offline/sync", json=body, headers=h).json()["saved"] == 0
    msgs = c.get(f"/api/chats/{r['conversation_id']}", headers=h).json()["messages"]
    assert len(msgs) == 2 and msgs[0]["offline"] is True
    assert c.post("/api/hybrid/offline/sync", json=body, headers=other).status_code == 404


def test_server_side_chat_endpoint_is_retired(client):
    c, h, _ = client
    r = c.post("/api/chat", json={"message": "hi"}, headers=h)
    assert r.status_code == 410


def test_config_exposes_fast_and_deep_models(client):
    d = client[0].get("/api/hybrid/config").json()
    assert d["cloud_model"] == "gemini-3.5-flash-lite" and d["cloud_model_deep"]


# ---------- v5: App Check declaration, model allowlist, encrypted S3 snapshots, reply language ----------
def test_config_declares_appcheck_enforcement_without_tokens(client, monkeypatch):
    c, _, _ = client
    from app.config import settings
    for v in ("unknown", "unenforced", "enforced"):
        monkeypatch.setattr(settings, "appcheck_enforcement", v)
        d = c.get("/api/hybrid/config").json()
        assert d["appcheck"]["enforcement"] == v
        assert set(d["appcheck"]) == {"enterprise_key", "v3_key", "enforcement"}  # never a token
        assert "token" not in str(d["appcheck"]).lower()


def test_enforcement_values_are_normalised():
    from app.config import _enforcement
    assert _enforcement("Enforced") == "enforced" and _enforcement(" unenforced ") == "unenforced"
    assert _enforcement("") == "unknown" and _enforcement("off") == "unknown"


def test_model_ids_are_validated_against_allowlist(monkeypatch, caplog):
    from app.config import DEFAULT_CLOUD_MODEL, SUPPORTED_CLOUD_MODELS, _model
    monkeypatch.setenv("FIREBASE_CLOUD_MODEL", "gemini-1.0-pro")  # retired, not on the list
    assert _model("FIREBASE_CLOUD_MODEL", DEFAULT_CLOUD_MODEL) == DEFAULT_CLOUD_MODEL
    assert "not a supported" in caplog.text
    monkeypatch.setenv("FIREBASE_CLOUD_MODEL", "gemini-4-hydrogen")
    assert _model("FIREBASE_CLOUD_MODEL", DEFAULT_CLOUD_MODEL) == "gemini-4-hydrogen"
    # previews, routed and image/audio models are deliberately excluded
    for bad in ("gemini-3.1-pro-preview", "gemini-3.7-flash", "gemini-3.5-flash", "gemini-2.5-flash", "gemini-3.1-flash-image"):
        assert bad not in SUPPORTED_CLOUD_MODELS


def test_config_models_are_distinct_and_allowed(client):
    c, _, _ = client
    d = c.get("/api/hybrid/config").json()
    assert d["cloud_model"] in d["models_allowed"] and d["cloud_model_deep"] in d["models_allowed"]
    assert d["cloud_model"] != d["cloud_model_deep"]  # fallback is only meaningful between two different models


def test_reply_language_rule_uses_content_language(client):
    c, h, _ = client
    st = c.post("/api/hybrid/turn/start", json={"message": "サーバーは動いていますか", "locale": "en", "content_lang": "ja"}, headers=h).json()
    assert "'ja'" in st["system"] and "Always reply in the language of their latest message" in st["system"]
    bad = c.post("/api/hybrid/turn/start", json={"message": "x", "content_lang": "ja'; drop"}, headers=h)
    assert bad.status_code == 422


def test_s3_snapshot_is_encrypted_and_legacy_plaintext_still_loads(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    blobs = {}
    monkeypatch.setattr(storage, "enabled", lambda: True)
    monkeypatch.setattr(storage, "put", lambda k, d, ct="": blobs.__setitem__(k, d) or k)
    monkeypatch.setattr(storage, "get", lambda k: blobs[k])
    c.post("/api/hybrid/snapshot", json={}, headers=h)
    (k, raw), = blobs.items()
    assert b"web" not in raw and b"accounts" not in raw  # ciphertext, not JSON
    assert c.get("/api/hybrid/snapshot/latest", headers=h).json()["snapshot"]["accounts"][0]["resources"][0]["name"] == "web"
    blobs[k] = b'{"taken_at": "2026-01-01T00:00:00+00:00", "accounts": [], "legacy": true}'
    assert snapshots._decode(blobs[k])["legacy"] is True


def _stubbed_s3(monkeypatch):
    """A real boto3 S3 client wired to botocore's Stubber: exercises storage.put/get exactly as in production
    (bucket, key, SSE headers) without any network call, real bucket or real data."""
    import boto3
    from botocore.stub import Stubber
    from app.config import settings
    cl = boto3.client("s3", region_name="us-east-1", aws_access_key_id="testing", aws_secret_access_key="testing")
    st = Stubber(cl)
    monkeypatch.setattr(storage, "_client", cl)
    monkeypatch.setattr(settings, "s3_bucket", "dora-unit-test-bucket")
    monkeypatch.setattr(settings, "s3_sse", "s3")
    monkeypatch.setattr(storage, "enabled", lambda: True)
    return st


def test_s3_put_uses_stable_key_and_sse_with_stubbed_boto3(client, monkeypatch):
    from botocore.stub import ANY
    c, h, _ = client
    _fake_inspect(monkeypatch)
    st = _stubbed_s3(monkeypatch)
    st.add_response("put_object", {}, {"Bucket": "dora-unit-test-bucket", "Key": "org/1/snapshots/user-1.json", "Body": ANY,
                                       "ContentType": "application/octet-stream", "ServerSideEncryption": "AES256"})
    with st:
        r = c.post("/api/hybrid/snapshot", json={}, headers=h).json()
    assert r["location"] == "s3" and r["store_error"] is None
    st.assert_no_pending_responses()


def test_s3_access_denied_keeps_previous_snapshot_with_stubbed_boto3(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    first = c.post("/api/hybrid/snapshot", json={}, headers=h).json()  # stored in the DB location
    st = _stubbed_s3(monkeypatch)
    st.add_client_error("put_object", service_error_code="AccessDenied", http_status_code=403)
    _fake_inspect(monkeypatch, "stopped")
    with st:
        r = c.post("/api/hybrid/snapshot", json={}, headers=h).json()
    assert r["store_error"] == "snapshot_upload_failed" and r["snapshot"]
    monkeypatch.setattr(storage, "enabled", lambda: False)
    latest = c.get("/api/hybrid/snapshot/latest", headers=h).json()
    assert latest["stored_at"] == first["stored_at"]


def test_snapshot_code_never_deletes_objects():
    import inspect
    src = inspect.getsource(snapshots)
    assert "storage.delete" not in src and "delete_object" not in src


# ---------- v5.1: billing-required models excluded, App Check demo configuration documented ----------
BILLING_MODELS = ("gemini-4-neon", "gemini-4-carbon", "gemini-4-argon")


def test_billing_required_models_are_not_allowed(monkeypatch, caplog):
    from app.config import (BILLING_REQUIRED_MODELS, DEFAULT_CLOUD_MODEL, DEFAULT_CLOUD_MODEL_DEEP,
                            SUPPORTED_CLOUD_MODELS, _model)
    assert set(BILLING_REQUIRED_MODELS) == set(BILLING_MODELS)
    assert not set(BILLING_MODELS) & set(SUPPORTED_CLOUD_MODELS)
    assert (DEFAULT_CLOUD_MODEL, DEFAULT_CLOUD_MODEL_DEEP) == ("gemini-3.5-flash-lite", "gemini-3.8-flash")
    for m in BILLING_MODELS:
        for env, default in (("FIREBASE_CLOUD_MODEL", DEFAULT_CLOUD_MODEL), ("FIREBASE_CLOUD_MODEL_DEEP", DEFAULT_CLOUD_MODEL_DEEP)):
            monkeypatch.setenv(env, m)
            assert _model(env, default) == default  # env can't select a billing model
    assert "not a supported" in caplog.text


def test_config_models_allowed_excludes_billing_models(client):
    d = client[0].get("/api/hybrid/config").json()
    assert d["cloud_model"] == "gemini-3.5-flash-lite" and d["cloud_model_deep"] == "gemini-3.8-flash"
    # The browser only accepts Remote Config values from this list, so Remote Config can't select them either.
    assert not set(BILLING_MODELS) & set(d["models_allowed"])


def test_unenforced_app_check_needs_no_key_or_token(client, monkeypatch):
    c, _, _ = client
    from app.config import settings
    monkeypatch.setattr(settings, "appcheck_enforcement", "unenforced")
    monkeypatch.setattr(settings, "appcheck_recaptcha_enterprise_key", "")
    monkeypatch.setattr(settings, "appcheck_recaptcha_v3_key", "")
    d = c.get("/api/hybrid/config").json()["appcheck"]
    assert d == {"enterprise_key": "", "v3_key": "", "enforcement": "unenforced"}


def test_docs_describe_unenforced_app_check_without_required_keys():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    readme, testing, env = ((root / n).read_text(encoding="utf-8") for n in ("README.md", "TESTING.md", ".env.example"))
    sub = (root / "SUBMISSION.md").read_text(encoding="utf-8")
    assert "\nAPPCHECK_ENFORCEMENT=unenforced\n" in env
    for doc in (readme, testing, env, sub):
        assert "Unenforced" in doc
        assert "No reCAPTCHA key" in doc or "no reCAPTCHA key" in doc
    # The old, contradictory instructions must be gone.
    stale = ("App Check is required by the hackathon rules", "Set ONE site key", "an App Check key (README",
             "Firebase AI Logic requires App Check. Dora supports", "debug tokens are accepted", "Configure App Check (see App Check)")
    for doc in (readme, testing, env, sub):
        for s in stale:
            assert s not in doc, s
    # Enabling enforcement is documented only as optional.
    assert "### Optional: turning enforcement on later" in readme and "The demo doesn't need this." in readme
