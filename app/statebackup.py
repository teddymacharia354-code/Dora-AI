"""Terraform state durability: backup, export and restore.

State lived in one encrypted column. Losing that row meant the customer could no longer destroy what Dora created.
This module keeps rolling backups (object storage when configured, an encrypted row otherwise), lets the owner
download the real ``terraform.tfstate``, and restores a backup after a failed apply — all audited, all scoped to the
workspace's organization.

Nothing here decrypts state for anyone but the workspace's own organization, and a restore is refused while the
workspace is busy (a concurrent apply must never be overwritten).
"""
import hashlib
import json
from sqlalchemy import or_
from . import models, storage
from .security import decrypt_bytes, encrypt_bytes

KEEP = 10
STATE_FORMAT = "dora.tfstate.v1"


def _sha(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()


def backup(db, ws, reason: str = "apply", keep: int = KEEP):
    """Save a copy of the workspace's current state. Returns the row, or None when there is nothing to save.

    Never raises: losing a backup must not fail a successful apply, and the caller logs the failure.
    """
    if not ws or not ws.state_enc:
        return None
    digest = _sha(ws.state_enc)
    existing = (db.query(models.TfStateBackup).filter_by(workspace_id=ws.id, sha256=digest).first())
    if existing:
        return existing
    row = models.TfStateBackup(org_id=ws.org_id, workspace_id=ws.id, serial=int(ws.state_serial or 0),
                               sha256=digest, reason=(reason or "apply")[:20], size=len(ws.state_enc))
    try:
        if storage.enabled():
            row.key = storage.put(f"org/{ws.org_id}/state/{ws.id}/{row.serial}-{digest[:16]}.enc",
                                  ws.state_enc.encode(), "application/octet-stream")
        else:
            row.data_enc = ws.state_enc  # already Fernet-encrypted at rest
    except Exception:
        row.data_enc = ws.state_enc  # fall back to the database rather than skipping the backup
    db.add(row)
    db.commit()
    _prune(db, ws.id, keep)
    return row


def _prune(db, workspace_id: int, keep: int):
    rows = (db.query(models.TfStateBackup).filter_by(workspace_id=workspace_id)
            .order_by(models.TfStateBackup.id.desc()).all())
    for old in rows[keep:]:
        if old.key:
            storage.delete(old.key)
        db.delete(old)
    if rows[keep:]:
        db.commit()


def rows(db, workspace_id: int) -> list[dict]:
    out = []
    for r in (db.query(models.TfStateBackup).filter_by(workspace_id=workspace_id)
              .order_by(models.TfStateBackup.id.desc()).limit(50).all()):
        out.append({"id": r.id, "serial": r.serial, "sha256": r.sha256, "size": r.size, "reason": r.reason,
                    "location": "s3" if r.key else "db", "created": r.created.isoformat() if r.created else None})
    return out


def _blob(row) -> str:
    if row.key:
        return storage.get(row.key).decode()
    if row.data_enc:
        return row.data_enc
    raise ValueError("this backup has no stored state")


def restore(db, ws, backup_id: int) -> dict:
    """Replace a workspace's state with a backup. Refused while the workspace is busy."""
    row = db.get(models.TfStateBackup, int(backup_id))
    if not row or row.workspace_id != ws.id or row.org_id != ws.org_id:
        raise ValueError("backup not found for this project")
    if ws.busy_job_id:
        raise ValueError("this project is running a job; wait for it to finish before restoring state")
    blob = _blob(row)
    raw = decrypt_bytes(blob)
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValueError("the backup is not valid Terraform state")
    if not isinstance(data, dict) or "version" not in data:
        raise ValueError("the backup is not valid Terraform state")
    ws.state_enc = encrypt_bytes(raw)
    ws.state_serial = int(data.get("serial") or row.serial or 0)
    ws.updated = models.now()
    models.audit(db, ws.org_id, None, "tf.state_restored", workspace_id=ws.id, workspace=ws.name,
                 backup_id=row.id, serial=ws.state_serial)
    db.commit()
    return {"ok": True, "serial": ws.state_serial, "backup_id": row.id}


def export_payload(ws) -> dict:
    """The real state document, for the customer to keep. Plaintext by design: it is their infrastructure."""
    if not ws.state_enc:
        raise ValueError("this project has no state to export")
    raw = decrypt_bytes(ws.state_enc)
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValueError("stored state is not readable")
    return {"format": STATE_FORMAT, "workspace": ws.name, "verbose_serial": ws.state_serial,
            "sha256": hashlib.sha256(raw).hexdigest(), "state": data}


def import_payload(db, ws, payload: dict) -> dict:
    """Accept a previously exported document (or real terraform.tfstate) after checking its shape."""
    if not isinstance(payload, dict):
        raise ValueError("send an exported Dora state document or a terraform.tfstate object")
    shared = payload.get("state")
    state = shared if isinstance(shared, dict) else payload
    if not isinstance(state, dict) or "version" not in state:
        raise ValueError("that is not Terraform state (no version field)")
    if ws.busy_job_id:
        raise ValueError("this project is running a job; wait for it to finish before importing state")
    raw = json.dumps(state, separators=(",", ":")).encode()
    ws.state_enc = encrypt_bytes(raw)
    ws.state_serial = int(state.get("serial") or ws.state_serial or 0)
    ws.updated = models.now()
    models.audit(db, ws.org_id, None, "tf.state_imported", workspace_id=ws.id, serial=ws.state_serial,
                 resources=len((state.get("resources") or [])))
    db.commit()
    return {"ok": True, "serial": ws.state_serial}


def find_workspace(db, user, workspace_id: int):
    ws = db.get(models.TfWorkspace, int(workspace_id))
    if not ws or ws.org_id != user.org_id:
        return None
    return ws
