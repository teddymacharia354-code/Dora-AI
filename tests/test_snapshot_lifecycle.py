"""Workspace snapshot lifecycle: listing what the server really holds, read-back errors, and never replacing a good
stored inventory with an empty one when a cloud read fails. Synthetic data only; S3 is stubbed in memory, no real
bucket or object is touched and nothing is ever deleted."""
from app import aws, models, snapshots, storage
from app.config import settings
from app.db import SessionLocal
from app.security import create_token
from tests.test_hybrid import _fake_inspect, client  # noqa: F401  (pytest fixture)


def _failing_inspect(monkeypatch, exc=RuntimeError):
    def boom(creds, what):
        raise exc("ExpiredToken")
    monkeypatch.setattr(aws, "inspect", boom)


def _memory_s3(monkeypatch):
    blobs = {}
    monkeypatch.setattr(storage, "enabled", lambda: True)
    monkeypatch.setattr(storage, "put", lambda k, d, ct="": blobs.__setitem__(k, d) or k)
    monkeypatch.setattr(storage, "get", lambda k: blobs[k])
    return blobs


def test_list_is_empty_without_a_stored_snapshot(client):
    c, h, _ = client
    r = c.get("/api/hybrid/snapshots", headers=h)
    assert r.status_code == 200 and r.json()["items"] == [] and r.json()["table_ready"] is True


def test_list_shows_the_real_stored_snapshot_with_counts(client, monkeypatch):
    c, h, other = client
    _fake_inspect(monkeypatch)
    _memory_s3(monkeypatch)
    took = c.post("/api/hybrid/snapshot", json={"reason": "first"}, headers=h).json()
    items = c.get("/api/hybrid/snapshots", headers=h).json()["items"]
    assert len(items) == 1
    it = items[0]
    assert it["location"] == "s3" and it["reason"] == "first" and it["readable"] is True and it["error"] is None
    assert it["content_hash"] == took["snapshot"]["content_hash"] and it["stored_at"] == took["stored_at"]
    s = SessionLocal()
    row = s.get(models.WorkspaceSnapshot, 1)
    assert it["size"] == row.size > 0
    s.close()
    assert it["summary"]["accounts"] == 1 and it["summary"]["resources"] == 1
    # never another user's snapshot
    assert c.get("/api/hybrid/snapshots", headers=other).json()["items"] == []


def test_same_user_cannot_restore_saved_snapshot_from_another_context(client, monkeypatch):
    c, primary, _ = client
    _fake_inspect(monkeypatch)
    _memory_s3(monkeypatch)
    saved = c.post("/api/hybrid/snapshot", json={"reason": "first"}, headers=primary)
    assert saved.status_code == 200
    with SessionLocal.begin() as db:
        user = db.query(models.User).filter_by(email="a@x.com").one()
        alternate = db.query(models.Org).filter_by(name="o2").one()
        db.add(models.Membership(user_id=user.id, org_id=alternate.id, role="viewer"))
        alternate_token = create_token(user.id, alternate.id)
    other_context = {"Authorization": f"Bearer {alternate_token}"}
    assert c.get("/api/hybrid/snapshots", headers=other_context).json()["items"] == []
    assert c.get("/api/hybrid/snapshot/latest", headers=other_context).status_code == 404
    assert c.get("/api/hybrid/snapshot/latest", headers=primary).status_code == 200


def test_existing_ec2_preserves_snapshot_reference_with_s3_disabled(client, monkeypatch):
    c, headers, _ = client
    _fake_inspect(monkeypatch)
    blobs = _memory_s3(monkeypatch)
    assert c.post("/api/hybrid/snapshot", json={"reason": "first"}, headers=headers).json()["location"] == "s3"
    monkeypatch.setattr(settings, "existing_database_role", "dora_runtime")
    monkeypatch.setattr(storage, "enabled", lambda: False)
    response = c.post("/api/hybrid/snapshot", json={"reason": "manual"}, headers=headers)
    assert response.json()["store_error"] == "snapshot_recovery_required"
    with SessionLocal() as db:
        row = db.query(models.WorkspaceSnapshot).one()
        assert row.location == "s3" and row.s3_key in blobs


def test_unreadable_s3_object_is_listed_with_its_error_not_hidden(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    _memory_s3(monkeypatch)
    c.post("/api/hybrid/snapshot", json={"reason": "first"}, headers=h)

    def denied(k):
        raise storage.StorageError("could not read from storage: ClientError: AccessDenied")
    monkeypatch.setattr(storage, "get", denied)
    it = c.get("/api/hybrid/snapshots", headers=h).json()["items"][0]
    assert it["readable"] is False and it["error"] == "snapshot_download_failed" and "AccessDenied" in it["detail"]
    assert it["location"] == "s3" and it["size"] > 0  # the row is still reported as it exists
    r = c.get("/api/hybrid/snapshot/latest", headers=h)
    assert r.status_code == 502 and r.json()["detail"]["code"] == "snapshot_download_failed"


def test_undecryptable_object_reports_snapshot_unreadable(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    blobs = _memory_s3(monkeypatch)
    c.post("/api/hybrid/snapshot", json={}, headers=h)
    k = next(iter(blobs))
    blobs[k] = b"gAAAAABnot-a-valid-fernet-token"  # e.g. FERNET_KEY changed after the object was written
    it = c.get("/api/hybrid/snapshots", headers=h).json()["items"][0]
    assert it["readable"] is False and it["error"] == "snapshot_unreadable"
    assert c.get("/api/hybrid/snapshot/latest", headers=h).json()["detail"]["code"] == "snapshot_unreadable"


def test_failed_cloud_read_never_replaces_stored_resources_with_an_empty_list(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    _memory_s3(monkeypatch)
    good = c.post("/api/hybrid/snapshot", json={"reason": "first"}, headers=h).json()
    assert good["snapshot"]["accounts"][0]["resources"][0]["name"] == "web"
    _failing_inspect(monkeypatch)  # expired credentials / throttling while the next snapshot is built
    r = c.post("/api/hybrid/snapshot", json={"reason": "interval"}, headers=h).json()
    acct = r["snapshot"]["accounts"][0]
    assert acct["errors"], "the failure is still reported"
    web = [x for x in acct["resources"] if x["name"] == "web"]
    assert web and web[0]["stale"] is True and web[0]["as_of"] == good["snapshot"]["taken_at"]
    assert "ec2" in acct["stale_targets"]
    latest = c.get("/api/hybrid/snapshot/latest", headers=h).json()["snapshot"]
    assert any(x["name"] == "web" for x in latest["accounts"][0]["resources"])
    # once the cloud answers again the rows are fresh, not stale
    _fake_inspect(monkeypatch, "stopped")
    fresh = c.post("/api/hybrid/snapshot", json={}, headers=h).json()["snapshot"]["accounts"][0]["resources"]
    assert fresh == [{"kind": "EC2 instance", "name": "web", "id": "i-1", "status": "stopped", "size": "t3.micro"}]


def test_failed_cloud_read_with_unreadable_previous_copy_keeps_the_stored_row(client, monkeypatch):
    c, h, _ = client
    _fake_inspect(monkeypatch)
    _memory_s3(monkeypatch)
    first = c.post("/api/hybrid/snapshot", json={"reason": "first"}, headers=h).json()
    monkeypatch.setattr(storage, "get", lambda k: (_ for _ in ()).throw(storage.StorageError("read failed")))
    _failing_inspect(monkeypatch)
    r = c.post("/api/hybrid/snapshot", json={}, headers=h).json()
    assert r["store_error"] == "snapshot_incomplete" and r["snapshot"]["incomplete"] is True
    s = SessionLocal()
    row = s.get(models.WorkspaceSnapshot, 1)
    assert row.content_hash == first["snapshot"]["content_hash"] and row.reason == "first"
    s.close()


def test_startup_reason_is_recorded_as_startup():
    assert "startup" in snapshots.REASONS and "restore" in snapshots.REASONS


def test_carry_forward_only_touches_failed_targets():
    prev = {"taken_at": "2026-11-01T00:00:00+00:00", "accounts": [{"account_id": 1, "provider": "aws", "resources": [
        {"kind": "EC2 instance", "name": "web"}, {"kind": "S3 bucket", "name": "old-bucket"}]}]}
    new = {"accounts": [{"account_id": 1, "provider": "aws", "errors": ["ec2: ClientError"],
                         "resources": [{"kind": "S3 bucket", "name": "new-bucket"}]}]}
    out = snapshots.carry_forward(new, prev)["accounts"][0]["resources"]
    names = {(x["name"], bool(x.get("stale"))) for x in out}
    assert names == {("new-bucket", False), ("web", True)}  # the S3 list was read fine: old-bucket is not revived
