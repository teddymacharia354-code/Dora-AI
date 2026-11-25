"""Tamper-evident audit log.

Each audit row is sealed into a per-org hash chain: entry_hash = sha256(prev_hash + canonical_json(row)). Verifying
recomputes the chain; an edited, deleted or reordered row breaks it from that point on. On PostgreSQL migration 0008
also makes `audit` and `audit_seals` append-only with a trigger.

Limits, stated plainly: a database superuser who rewrites both rows and seals consistently is not detected by this
alone. For that, export the chain head (`head_hash`) regularly to storage the database admin cannot write (for example
an S3 bucket with Object Lock). That export is documented, not automated, in v1.
"""
import hashlib
import json
from datetime import timezone
from . import models, policy

GENESIS = "0" * 64


def _ts(dt) -> str:
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat(timespec="seconds")


def canonical(a: models.Audit) -> str:
    return json.dumps({"id": a.id, "org_id": a.org_id, "user_id": a.user_id, "event": a.event,
                       "detail": a.detail or {}, "ts": _ts(a.ts)}, sort_keys=True, separators=(",", ":"), default=str)


def _h(prev: str, a: models.Audit) -> str:
    return hashlib.sha256((prev + canonical(a)).encode()).hexdigest()


def seal(db, org_id: int, limit: int = 5000) -> int:
    """Seal unsealed rows in id order. Deterministic, so concurrent sealers compute identical rows (one wins)."""
    if not policy.store_available(db):
        return 0
    last = db.query(models.AuditSeal).filter_by(org_id=org_id).order_by(models.AuditSeal.seq.desc()).first()
    prev, seq, after = (last.entry_hash, last.seq, last.audit_id) if last else (GENESIS, 0, 0)
    rows = db.query(models.Audit).filter(models.Audit.org_id == org_id, models.Audit.id > after) \
        .order_by(models.Audit.id).limit(limit).all()
    for a in rows:
        seq += 1
        h = _h(prev, a)
        db.add(models.AuditSeal(audit_id=a.id, org_id=org_id, seq=seq, prev_hash=prev, entry_hash=h))
        prev = h
    try:
        db.commit()
    except Exception:
        db.rollback()  # another sealer won the race; its seals are identical
        return 0
    return len(rows)


def seal_all(db) -> int:
    orgs = [o.id for o in db.query(models.Org.id).all()]
    return sum(seal(db, o) for o in orgs)


def verify(db, org_id: int) -> dict:
    if not policy.store_available(db):
        return {"available": False, "ok": None, "reason": "audit seals need migration 0008"}
    seal(db, org_id)
    seals = db.query(models.AuditSeal).filter_by(org_id=org_id).order_by(models.AuditSeal.seq).all()
    rows = {a.id: a for a in db.query(models.Audit).filter_by(org_id=org_id).all()}
    prev, problems = GENESIS, []
    for i, s in enumerate(seals, start=1):
        a = rows.get(s.audit_id)
        if s.seq != i:
            problems.append({"seq": s.seq, "problem": "sequence gap or reorder"})
        if s.prev_hash != prev:
            problems.append({"seq": s.seq, "audit_id": s.audit_id, "problem": "chain link broken"})
        if a is None:
            problems.append({"seq": s.seq, "audit_id": s.audit_id, "problem": "sealed audit row is missing (deleted)"})
        elif _h(s.prev_hash, a) != s.entry_hash:
            problems.append({"seq": s.seq, "audit_id": s.audit_id, "problem": "audit row content changed after sealing"})
        prev = s.entry_hash
        if len(problems) >= 50:
            break
    sealed_ids = {s.audit_id for s in seals}
    unsealed = sum(1 for i in rows if i not in sealed_ids)
    return {"available": True, "ok": not problems, "entries": len(seals), "unsealed": unsealed,
            "head_hash": seals[-1].entry_hash if seals else GENESIS, "problems": problems}


def export(db, org_id: int, since_id: int = 0, limit: int = 10000):
    """JSON Lines: each audit row with its seal. Any auditor can re-verify with only this file (see docs)."""
    seal(db, org_id)
    seals = {s.audit_id: s for s in db.query(models.AuditSeal).filter_by(org_id=org_id).all()} \
        if policy.store_available(db) else {}
    rows = db.query(models.Audit).filter(models.Audit.org_id == org_id, models.Audit.id > since_id) \
        .order_by(models.Audit.id).limit(limit).all()
    for a in rows:
        s = seals.get(a.id)
        yield json.dumps({"entry": json.loads(canonical(a)),
                          "seal": {"seq": s.seq, "prev_hash": s.prev_hash, "entry_hash": s.entry_hash} if s else None},
                         sort_keys=True) + "\n"


def verify_export(lines) -> dict:
    """Offline verifier for an export file (used by tests and by auditors)."""
    prev, n = None, 0
    for line in lines:
        if not line.strip():
            continue
        d = json.loads(line)
        s = d.get("seal")
        if not s:
            return {"ok": False, "at": n, "problem": "unsealed entry"}
        canon = json.dumps(d["entry"], sort_keys=True, separators=(",", ":"), default=str)
        if prev is not None and s["prev_hash"] != prev:
            return {"ok": False, "at": n, "problem": "chain link broken"}
        if hashlib.sha256((s["prev_hash"] + canon).encode()).hexdigest() != s["entry_hash"]:
            return {"ok": False, "at": n, "problem": "entry hash mismatch"}
        prev, n = s["entry_hash"], n + 1
    return {"ok": True, "entries": n, "head_hash": prev}
