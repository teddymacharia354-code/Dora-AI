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
import os
from datetime import datetime, timezone
from sqlalchemy import inspect as sa_inspect
from . import aws, azure_cloud, bindings, contexts, gcp_cloud, models, secretscan, storage
from .config import settings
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
REASONS = {"interval", "first", "startup", "plan_proposed", "plan_completed", "account_connected", "reconnect", "manual",
           "restore"}


class SnapshotReadError(RuntimeError):
    """The stored snapshot exists but could not be read back. `code` is a stable, translatable error code:
    snapshot_download_failed (object storage read failed, e.g. missing s3:GetObject / kms:Decrypt, or the object is
    gone) or snapshot_unreadable (the object was read but could not be decrypted or parsed, e.g. FERNET_KEY changed)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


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
        plans = contexts.state_plans(db, w).all()
        if any(not contexts.can_see_plan(db, u, p) for p in plans):
            continue
        last = plans[0] if plans else None
        done = next((p for p in plans if p.status == "completed"), None)
        outputs = ((done.tf or {}).get("outputs") if done else None) or {}
        out.append({"id": w.id, "name": w.name, "account": a.name, "provider": a.provider, "region": w.region or "",
                    "deployed": bool(w.state_enc), "last_status": last.status if last else None,
                    "resources": db.query(models.Resource).filter_by(org_id=u.org_id, workspace_id=w.id).count(),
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
             "created": p.created.isoformat() if p.created else None}
            for p in rows if contexts.can_see_plan(db, u, p)]


def _chats(db, u) -> list[dict]:
    C, M = models.Conversation, models.Message
    out = []
    convs = (db.query(C).filter(C.user_id == u.id, C.org_id == u.org_id, C.archived.is_(False))
             .order_by(C.updated.desc().nullslast(), C.id.desc()).limit(8).all())
    for c in convs:
        msgs = db.query(M).filter(M.conversation_id == c.id).order_by(M.id.desc()).limit(4).all()
        b = bindings.describe(bindings.resolve(db, u, c))
        out.append({"id": c.id, "title": _clean(c.title or "New chat", 200), "summary": _clean(c.summary, 800),
                    "account": b.get("name") or "", "region": b.get("region") or "",
                    "account_id": b.get("account_id") if c.org_id == u.org_id else None, "workspace_id": c.workspace_id,
                    "recent": [{"role": m.role, "content": _clean(m.content, 400)} for m in reversed(msgs)]})
    return out


def _prefs(db, u) -> list[dict]:
    Mem = models.Memory
    rows = db.query(Mem).filter_by(org_id=u.org_id, user_id=u.id).filter(Mem.kind != "resource_note").order_by(Mem.updated.desc()).limit(20).all()
    return [{"kind": m.kind, "key": _clean(m.key, 120), "value": _clean(m.value, 300)} for m in rows]


def build(db, u) -> dict:
    accounts = _inventory(db, u)
    accts = {a.id: a for a in bindings.usable_accounts(db, u)}
    snap = {"version": VERSION, "taken_at": datetime.now(timezone.utc).isoformat(),
            "accounts": accounts, "projects": _projects(db, u, accts), "plans": _plans(db, u, accts),
            "chats": _chats(db, u), "preferences": _prefs(db, u)}
    if os.environ.get("DORA_GRAPH_ROOT") and sa_inspect(db.connection()).has_table("graph_observed_resources"):
        from .graph.context import offline_context

        snap["infrastructure_context"] = offline_context(db, u)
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
    row = db.get(models.WorkspaceSnapshot, u.id) if table_ready(db) else None
    return row if row and row.org_id == u.org_id else None


def store(db, u, snap: dict, reason: str) -> dict:
    """Store the snapshot at the user's stable key. Returns {changed, stored_at, location}.
    Raises SnapshotStoreError; in that case the previous stored snapshot is untouched."""
    if not table_ready(db):
        raise SnapshotStoreError("snapshot_store_unavailable", "database not migrated (alembic upgrade head)")
    row = db.get(models.WorkspaceSnapshot, u.id)
    if settings.existing_database_role and row and row.location == "s3" and not storage.enabled():
        raise SnapshotStoreError("snapshot_recovery_required",
                                 "The saved snapshot requires recovery from existing object storage.")
    same_org = row and row.org_id == u.org_id
    if same_org and failed_targets(snap):
        # A cloud read failed while building this snapshot (expired credentials, throttling, a network blip). Never
        # replace a good stored inventory with an empty one: carry the last known rows forward, marked stale.
        try:
            prev = load(db, u)
        except SnapshotReadError as e:
            raise SnapshotStoreError("snapshot_incomplete", f"cloud inventory incomplete and previous copy unreadable: {e.code}")
        carry_forward(snap, prev)
    if same_org and row.content_hash == snap["content_hash"]:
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
    """The stored snapshot, or None when there is none. Raises SnapshotReadError when it exists but cannot be read."""
    row = current(db, u)
    if not row:
        return None
    if row.location == "s3" and row.s3_key:
        try:
            raw = storage.get(row.s3_key)
        except storage.StorageError as e:
            raise SnapshotReadError("snapshot_download_failed", str(e)[:300])
        try:
            return _decode(raw)
        except Exception as e:
            raise SnapshotReadError("snapshot_unreadable", type(e).__name__)
    if not row.data_enc:
        raise SnapshotReadError("snapshot_unreadable", "row has no data")
    try:
        return decrypt_json(row.data_enc)
    except Exception as e:
        raise SnapshotReadError("snapshot_unreadable", type(e).__name__)


# ---------- incomplete inventories ----------
_TARGET_OF = {v: k[1] for k, v in _KIND.items()}


def failed_targets(snap: dict) -> dict[int, set[str]]:
    """{account_id: {target, ...}} for every cloud read that failed while this snapshot was built."""
    out = {}
    for a in snap.get("accounts") or []:
        targets = set(SNAPSHOT_TARGETS.get(a.get("provider"), []))
        bad = set()
        for e in a.get("errors") or []:
            if e == "credentials unreadable":
                bad |= targets
            else:
                t = str(e).split(":", 1)[0].strip()
                if t in targets:
                    bad.add(t)
        if bad:
            out[a.get("account_id")] = bad
    return out


def carry_forward(snap: dict, prev: dict | None) -> dict:
    """For each failed (account, target), reuse the rows of that kind from the previous snapshot, marked stale with
    the time they were last seen. Rows from targets that were read successfully are never touched. Updates the
    content hash. The snapshot still lists the errors, so nothing is hidden from the user or the model."""
    bad = failed_targets(snap)
    prev_accts = {a.get("account_id"): a for a in (prev or {}).get("accounts") or []}
    for a in snap.get("accounts") or []:
        targets = bad.get(a.get("account_id"))
        old = prev_accts.get(a.get("account_id"))
        if not targets or not old:
            continue
        kinds = {_KIND.get((a.get("provider"), t), t) for t in targets}
        as_of = old.get("resources_as_of") or (prev or {}).get("taken_at")
        kept = []
        for r in old.get("resources") or []:
            if r.get("kind") in kinds:
                r = dict(r)
                r["stale"] = True
                r.setdefault("as_of", r.get("as_of") or as_of)
                kept.append(r)
        if kept:
            a["resources"] = (a.get("resources") or []) + kept
            a["stale_targets"] = sorted(targets)
    snap["content_hash"] = content_hash(snap)
    return snap


def summary(snap: dict | None) -> dict | None:
    """Counts shown in the Snapshots page; derived from the real stored content, never estimated."""
    if not snap:
        return None
    accts = snap.get("accounts") or []
    return {"accounts": len(accts), "resources": sum(len(a.get("resources") or []) for a in accts),
            "stale_resources": sum(1 for a in accts for r in a.get("resources") or [] if r.get("stale")),
            "inventory_errors": sum(len(a.get("errors") or []) for a in accts),
            "projects": len(snap.get("projects") or []), "plans": len(snap.get("plans") or []),
            "chats": len(snap.get("chats") or []), "preferences": len(snap.get("preferences") or [])}


def describe(db, u) -> dict | None:
    """Metadata of the stored snapshot plus a real read-back check. None when the user has no stored snapshot."""
    row = current(db, u)
    if not row:
        return None
    info = {"stored_at": iso(row.stored_at), "taken_at": iso(row.taken_at), "location": row.location, "size": row.size,
            "reason": row.reason, "content_hash": row.content_hash, "readable": None, "error": None, "detail": None,
            "summary": None}
    try:
        snap = load(db, u)
        info["readable"] = snap is not None
        info["summary"] = summary(snap)
    except SnapshotReadError as e:
        info.update(readable=False, error=e.code, detail=e.detail)
    return info
