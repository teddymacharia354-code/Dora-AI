"""Offline snapshot engine.

A snapshot is a compact, read-only picture of the user's cloud work that Gemini Nano can read with no network:
cloud inventory, projects, recent plans, recent chats (summaries and the last few messages), saved preferences.

Rules:
  * Never include credentials, access tokens or decrypted secrets (only names, ids, statuses, regions, outputs).
  * One snapshot per user at a STABLE key, replaced in place. The previous copy stays valid until the new one is
    stored successfully (S3 PUT is atomic; the DB row is updated only after the object write succeeds).
  * Nothing is uploaded when the content did not change (hash comparison, the timestamp is excluded).
"""
import hashlib
import json
from datetime import datetime, timezone
from sqlalchemy import inspect as sa_inspect
from . import aws, azure_cloud, bindings, gcp_cloud, models, secretscan, storage
from .security import decrypt_bytes, decrypt_json, encrypt_bytes, encrypt_json

VERSION = 2
SNAPSHOT_TARGETS = {
    "aws": ["ec2", "s3", "security_groups"],
    "azure": ["resource_groups", "vms", "storage_accounts", "nsgs"],
    "gcp": ["instances", "buckets", "firewalls"],
}
PROVIDERS = {"aws": aws, "azure": azure_cloud, "gcp": gcp_cloud}
_KIND = {("aws", "ec2"): "EC2 instance", ("aws", "s3"): "S3 bucket", ("aws", "security_groups"): "Security group rule",
         ("azure", "resource_groups"): "Resource group", ("azure", "vms"): "Virtual machine",
         ("azure", "storage_accounts"): "Storage account", ("azure", "nsgs"): "NSG rule",
         ("gcp", "instances"): "VM instance", ("gcp", "buckets"): "Storage bucket", ("gcp", "firewalls"): "Firewall rule"}
REASONS = {"interval", "first", "plan_proposed", "plan_completed", "reconnect", "manual"}


class SnapshotStoreError(RuntimeError):
    """The snapshot was built but could not be stored on the server. `code` is a stable, translatable error code."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


def compact(provider: str, target: str, data) -> list[dict]:
    """Turn an inspect() result into short, uniform rows that fit Gemini Nano's context window."""
    rows = []
    if not isinstance(data, dict):
        return rows
    for _key, items in data.items():
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("name") or it.get("bucket") or it.get("id") or it.get("group") or it.get("rule") or it.get("nsg")
            status = it.get("state") or it.get("status") or it.get("power_state")
            if isinstance(status, str):
                status = status.replace("PowerState/", "")
            row = {"kind": _KIND.get((provider, target), target), "name": str(name or "?")}
            if it.get("id") and it.get("id") != name:
                row["id"] = it["id"]
            loc = it.get("location") or it.get("zone")
            if loc:
                row["location"] = loc
            if status:
                row["status"] = str(status)
            size = it.get("type") or it.get("size") or it.get("machine_type") or it.get("sku")
            if size:
                row["size"] = str(size)
            if it.get("public_ip"):
                row["public_ip"] = it["public_ip"]
            if it.get("managed_by_dora"):
                row["dora"] = True
            if target in ("security_groups", "nsgs", "firewalls"):
                row["warning"] = "open to the internet"
                ports = it.get("ports") or ([it.get("from"), it.get("to")] if it.get("from") is not None else None)
                if ports:
                    row["ports"] = str(ports)
            if target == "s3" and it.get("public_access_block") not in (None, "all_blocked"):
                row["warning"] = "public access not fully blocked"
            rows.append(row)
    return rows


def _clean(text: str, n: int) -> str:
    t, _ = secretscan.redact(text or "")
    return t[:n]


def _inventory(db, u) -> list[dict]:
    out = []
    for a in bindings.usable_accounts(db, u):
        mod, creds = PROVIDERS.get(a.provider), None
        entry = {"account_id": a.id, "name": a.name, "provider": a.provider, "region": a.region or "",
                 "resources": [], "errors": []}
        try:
            creds = decrypt_json(a.creds_enc)
        except Exception:
            entry["errors"].append("credentials unreadable")
        for target in SNAPSHOT_TARGETS.get(a.provider, []) if creds and mod else []:
            try:
                entry["resources"] += compact(a.provider, target, mod.inspect(creds, target))
            except Exception as e:  # one failing API must not lose the rest of the snapshot
                entry["errors"].append(f"{target}: {type(e).__name__}")
        del creds  # credentials are used for the read-only call only and never enter the snapshot
        out.append(entry)
    return out


def _projects(db, u, accts) -> list[dict]:
    out = []
    W = models.TfWorkspace
    for w in db.query(W).filter(W.org_id == u.org_id).order_by(W.id.desc()).limit(30).all():
        a = accts.get(w.account_id)
        if not a:
            continue
        last = db.query(models.Plan).filter_by(workspace_id=w.id).order_by(models.Plan.id.desc()).first()
        done = db.query(models.Plan).filter_by(workspace_id=w.id, status="completed").order_by(models.Plan.id.desc()).first()
        outputs = ((done.tf or {}).get("outputs") if done else None) or {}
        out.append({"id": w.id, "name": w.name, "account": a.name, "provider": a.provider, "region": w.region or "",
                    "deployed": bool(w.state_enc), "last_status": last.status if last else None,
                    "resources": db.query(models.Resource).filter_by(workspace_id=w.id).count(),
                    "outputs": {k: _clean(v if isinstance(v, str) else json.dumps(v, default=str), 300)
                                for k, v in list(outputs.items())[:10]},
                    "conversation_id": last.conversation_id if last else None})
    return out


def _plans(db, u, accts) -> list[dict]:
    P = models.Plan
    rows = (db.query(P).filter(P.org_id == u.org_id, P.account_id.in_(list(accts) or [0]))
            .order_by(P.id.desc()).limit(15).all())
    return [{"id": p.id, "title": _clean(p.title, 200), "status": p.status, "provider": p.provider or "",
             "region": p.region or "", "conversation_id": p.conversation_id,
             "created": p.created.isoformat() if p.created else None} for p in rows]


def _chats(db, u) -> list[dict]:
    C, M = models.Conversation, models.Message
    out = []
    convs = (db.query(C).filter(C.user_id == u.id, C.archived.is_(False))
             .order_by(C.updated.desc().nullslast(), C.id.desc()).limit(8).all())
    for c in convs:
        msgs = db.query(M).filter(M.conversation_id == c.id).order_by(M.id.desc()).limit(4).all()
        b = bindings.describe(bindings.resolve(db, u, c))
        out.append({"id": c.id, "title": _clean(c.title or "New chat", 200), "summary": _clean(c.summary, 800),
                    "account": b.get("name") or "", "region": b.get("region") or "",
                    "recent": [{"role": m.role, "content": _clean(m.content, 400)} for m in reversed(msgs)]})
    return out


def _prefs(db, u) -> list[dict]:
    Mem = models.Memory
    rows = db.query(Mem).filter_by(org_id=u.org_id, user_id=u.id).order_by(Mem.updated.desc()).limit(20).all()
    return [{"kind": m.kind, "key": _clean(m.key, 120), "value": _clean(m.value, 300)} for m in rows]


def build(db, u) -> dict:
    accounts = _inventory(db, u)
    accts = {a.id: a for a in bindings.usable_accounts(db, u)}
    snap = {"version": VERSION, "taken_at": datetime.now(timezone.utc).isoformat(),
            "accounts": accounts, "projects": _projects(db, u, accts), "plans": _plans(db, u, accts),
            "chats": _chats(db, u), "preferences": _prefs(db, u)}
    snap["content_hash"] = content_hash(snap)
    return snap


def content_hash(snap: dict) -> str:
    body = {k: v for k, v in snap.items() if k not in ("taken_at", "content_hash")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def meaningful(snap: dict) -> bool:
    """A snapshot is worth keeping once there is real project state (an account, a project, a plan or a chat)."""
    return bool(snap.get("accounts") or snap.get("projects") or snap.get("plans")
                or any(c.get("recent") for c in snap.get("chats") or []))


def table_ready(db) -> bool:
    return sa_inspect(db.get_bind()).has_table("workspace_snapshots")


def iso(dt) -> str | None:
    """ISO-8601 in UTC (SQLite returns naive datetimes)."""
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


def stable_key(u) -> str:
    return f"org/{int(u.org_id)}/snapshots/user-{int(u.id)}.json"


def current(db, u) -> models.WorkspaceSnapshot | None:
    return db.get(models.WorkspaceSnapshot, u.id) if table_ready(db) else None


def store(db, u, snap: dict, reason: str) -> dict:
    """Store the snapshot at the user's stable key. Returns {changed, stored_at, location}.
    Raises SnapshotStoreError; in that case the previous stored snapshot is untouched."""
    if not table_ready(db):
        raise SnapshotStoreError("snapshot_store_unavailable", "database not migrated (alembic upgrade head)")
    row = db.get(models.WorkspaceSnapshot, u.id)
    if row and row.content_hash == snap["content_hash"]:
        return {"changed": False, "stored_at": iso(row.stored_at), "location": row.location}
    data = json.dumps(snap, default=str).encode()
    location, key, enc = "db", None, None
    if storage.enabled():
        try:
            # Encrypted with the server's Fernet key before upload (defence in depth on top of bucket SSE), and a
            # single PUT to the same key: S3 replaces the object atomically, so a failed upload leaves the
            # previous snapshot in place.
            key = storage.put(stable_key(u), encrypt_bytes(data).encode(), "application/octet-stream")
            location = "s3"
        except storage.StorageError as e:
            raise SnapshotStoreError("snapshot_upload_failed", str(e))
    else:
        enc = encrypt_json(snap)
    stored_at = datetime.now(timezone.utc)
    fields = dict(org_id=u.org_id, content_hash=snap["content_hash"], taken_at=datetime.fromisoformat(snap["taken_at"]),
                  stored_at=stored_at, location=location, s3_key=key, data_enc=enc, size=len(data),
                  reason=reason if reason in REASONS else "interval")
    if row:
        for k, v in fields.items():
            setattr(row, k, v)
    else:
        db.add(models.WorkspaceSnapshot(user_id=u.id, **fields))
    models.audit(db, u.org_id, u.id, "snapshot.stored", reason=fields["reason"], location=location, size=len(data))
    db.commit()
    return {"changed": True, "stored_at": iso(stored_at), "location": location}


def _decode(raw: bytes) -> dict:
    """S3 objects are Fernet tokens; objects written before encryption was added are plain JSON."""
    raw = raw.strip()
    if raw[:1] == b"{":
        return json.loads(raw.decode())
    return json.loads(decrypt_bytes(raw.decode()))


def load(db, u) -> dict | None:
    row = current(db, u)
    if not row:
        return None
    if row.location == "s3" and row.s3_key:
        return _decode(storage.get(row.s3_key))
    return decrypt_json(row.data_enc) if row.data_enc else None
