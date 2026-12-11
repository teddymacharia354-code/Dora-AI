"""v3 web API: chat history, files, per-chat account/region, memories, search, library, projects, plan view/retry."""
import base64
import hashlib
import re
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from . import bindings, contexts, memory, models, secretscan, storage, tfservice
from .api import _plan
from .config import settings
from .db import get_db
from .memwindow import like_pattern
from .models import now
from .security import current_user

router = APIRouter(prefix="/api")


def _conv(db, u, cid) -> models.Conversation:
    # Contexts are isolated: a chat from another organization (or personal space) is not readable here.
    c = db.get(models.Conversation, cid)
    if not c or c.user_id != u.id or c.org_id != u.org_id:
        raise HTTPException(404, "chat not found")
    if c.workspace_id is not None:
        contexts.workspace(db, u, c.workspace_id, org=u.org_id)
    return c


def _ago(dt):
    return dt.isoformat() if dt else None


def _chat_row(db, u, c):
    b = bindings.resolve(db, u, c)
    return {"id": c.id, "title": c.title or "New chat", "pinned": c.pinned, "channel": c.channel,
            "updated": _ago(c.updated or c.created), "created": _ago(c.created), "context": bindings.describe(b),
            "workspace_id": c.workspace_id}


# ---------------- chats ----------------
@router.get("/chats")
def chats(q: str = "", limit: int = 30, offset: int = 0, u: models.User = Depends(current_user),
          db: Session = Depends(get_db)):
    C = models.Conversation
    allowed_workspaces = [workspace.id for workspace in db.query(models.Workspace).filter_by(org_id=u.org_id)
                          if contexts.can_see_workspace(db, u, workspace)]
    scope = C.workspace_id.is_(None) | C.workspace_id.in_(allowed_workspaces)
    qry = db.query(C).filter(scope, C.user_id == u.id, C.org_id == u.org_id, C.archived.is_(False),
                             C.title.isnot(None))  # untitled = empty draft chats
    if q.strip():
        qry = qry.filter(C.title.ilike(like_pattern(q.strip()[:100]), escape="\\"))
    qry = qry.order_by(C.updated.desc(), C.id.desc())
    total = qry.count()
    rows = qry.offset(max(0, offset)).limit(min(max(1, limit), 100)).all()
    pinned = [] if offset else db.query(C).filter(scope, C.user_id == u.id, C.org_id == u.org_id, C.archived.is_(False),
                                                 C.title.isnot(None), C.pinned.is_(True)) \
        .order_by(C.updated.desc()).limit(20).all()
    return {"total": total, "pinned": [_chat_row(db, u, c) for c in pinned],
            "chats": [_chat_row(db, u, c) for c in rows if not (c.pinned and not offset and not q.strip())]}


class NewChatIn(BaseModel):
    account_id: int | None = None
    region: str | None = None
    prompt: str | None = None
    force_new: bool = False
    workspace_id: int | None = Field(default=None, gt=0)


@router.post("/chats")
def new_chat(b: NewChatIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    if b.workspace_id is not None:
        contexts.workspace(db, u, b.workspace_id, org=u.org_id)
    contexts.require(db, u, "chat", org=u.org_id, workspace_id=b.workspace_id)
    # reuse the user's latest empty draft chat instead of piling up empty rows
    c = None if b.force_new else (db.query(models.Conversation)
         .filter_by(user_id=u.id, org_id=u.org_id, archived=False, channel="web", workspace_id=b.workspace_id)
         .filter(models.Conversation.title.is_(None)).order_by(models.Conversation.id.desc()).first())
    if c is not None and db.query(models.Message.id).filter_by(conversation_id=c.id).first() is None:
        c.account_id = c.region = None  # a fresh chat starts from the user's default again
        c.updated = now()
    else:
        c = models.Conversation(org_id=u.org_id, user_id=u.id, updated=now(), workspace_id=b.workspace_id)
        db.add(c)
    if b.account_id or b.region:
        db.flush()
        try:
            bindings.switch(db, u, c, account_id=b.account_id, region=b.region)
        except bindings.BindingError as e:
            db.rollback()
            raise HTTPException(422, str(e)) from e
    else:
        db.commit()
    return _chat_row(db, u, c)


@router.get("/chats/{cid}")
def chat_get(cid: int, before: int | None = None, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    c = _conv(db, u, cid)
    M = models.Message
    q = db.query(M).filter(M.conversation_id == c.id)
    if before:
        q = q.filter(M.id < before)
    rows = list(reversed(q.order_by(M.id.desc()).limit(100).all()))
    plan_ids = {pid for m in rows for pid in ((m.meta or {}).get("plan_ids") or [])}
    plans = {}
    for pid in plan_ids:
        p = db.get(models.Plan, pid)
        if contexts.can_see_plan(db, u, p):
            plans[pid] = _plan(p)
    atts = {}
    for m in rows:
        for aid in ((m.meta or {}).get("attachment_ids") or []):
            a = db.get(models.Attachment, aid)
            if a and a.user_id == u.id:
                atts[aid] = {"id": a.id, "name": a.name, "size": a.size, "status": a.status}
    return {**_chat_row(db, u, c), "has_more": bool(rows) and db.query(M.id).filter(M.conversation_id == c.id, M.id < rows[0].id).first() is not None,
            "messages": [{"id": m.id, "role": m.role, "content": m.content, "created": _ago(m.created),
                          "plan_ids": (m.meta or {}).get("plan_ids") or [],
                          "attachment_ids": (m.meta or {}).get("attachment_ids") or [],
                          "offline": bool((m.meta or {}).get("offline")),
                          "turn_status": (m.meta or {}).get("turn_status"),
                          "hybrid_turn_id": (m.meta or {}).get("hybrid_turn_id")} for m in rows],
            "plans": plans, "attachments": atts, "has_summary": bool(c.summary)}


class ChatPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    pinned: bool | None = None
    archived: bool | None = None


@router.patch("/chats/{cid}")
def chat_patch(cid: int, b: ChatPatch, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    c = _conv(db, u, cid)
    if b.title is not None and b.title.strip():
        c.title = b.title.strip()
    if b.pinned is not None:
        c.pinned = b.pinned
    if b.archived is not None:
        c.archived = b.archived  # archived chats are hidden, never deleted
    db.commit()
    return _chat_row(db, u, c)


class ContextIn(BaseModel):
    account_id: int | None = None
    region: str | None = None
    make_default: bool = False


@router.put("/chats/{cid}/context")
def chat_context(cid: int, b: ContextIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    c = _conv(db, u, cid)
    try:
        bindings.switch(db, u, c, account_id=b.account_id, region=b.region, make_default=b.make_default)
    except bindings.BindingError as e:
        raise HTTPException(422, str(e))
    return _chat_row(db, u, c)


@router.get("/context")
def context(conversation_id: int | None = None, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    c = _conv(db, u, conversation_id) if conversation_id else None
    b = bindings.resolve(db, u, c)
    return {"active": bindings.describe(b), "source": b["source"],
            "accounts": [{"id": a.id, "provider": a.provider, "name": a.name, "region": a.region, "shared": a.shared,
                          "mine": a.owner_user_id == u.id} for a in bindings.scoped_accounts(db, u, c.workspace_id if c else None)]}


# ---------------- files ----------------
class FileIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    content: str | None = None      # text
    base64: str | None = None       # binary / any file
    conversation_id: int | None = None


_NAME = re.compile(r"[^A-Za-z0-9_.\-]")


@router.post("/files")
def upload(b: FileIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """Paste or upload a file. It is scanned for secrets first: a file with a secret is BLOCKED and never stored."""
    if b.content is None and b.base64 is None:
        raise HTTPException(422, "content or base64 required")
    try:
        data = b.content.encode("utf-8") if b.content is not None else base64.b64decode(b.base64, validate=True)
    except Exception:
        raise HTTPException(422, "invalid file data")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, f"file is larger than {settings.max_upload_bytes // 1024 // 1024} MB")
    if b.conversation_id:
        _conv(db, u, b.conversation_id)
    name = _NAME.sub("_", b.name.split("/")[-1].split("\\")[-1])[:120] or "file"
    try:
        text, is_text = data.decode("utf-8"), b"\x00" not in data
    except UnicodeDecodeError:
        text, is_text = "", False
    findings = secretscan.scan(text) if is_text else []
    att = models.Attachment(org_id=u.org_id, user_id=u.id, conversation_id=b.conversation_id, name=name, size=len(data),
                            sha256=hashlib.sha256(data).hexdigest(), is_text=is_text,
                            status="blocked_secrets" if findings else "ok", findings=findings,
                            preview=(text[:300] if is_text and not findings else ""))
    if not findings:
        try:
            att.s3_key = storage.put(storage.new_key(u.org_id, "upload"), data)
        except storage.StorageError as e:
            raise HTTPException(503, str(e))
    db.add(att)
    models.audit(db, u.org_id, u.id, "file.uploaded" if not findings else "file.blocked_secrets", name=name, size=len(data),
                 kinds=sorted({f["kind"] for f in findings}))
    db.commit()
    return {"id": att.id, "name": att.name, "size": att.size, "status": att.status, "is_text": is_text,
            "findings": findings,
            "message": None if not findings else
            f"This file contains {secretscan.describe(findings)}. I blocked it and didn't store it. "
            "Remove the secret (or replace it with a variable) and add it again."}


# ---------------- memories ----------------
class MemoryIn(BaseModel):
    kind: str = "note"
    key: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=2000)


def _mem(m):
    return {"id": m.id, "kind": m.kind, "key": m.key, "value": m.value, "plan_id": m.plan_id,
            "conversation_id": m.conversation_id, "updated": _ago(m.updated)}


@router.get("/memories")
def memories(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    M = models.Memory
    return [_mem(m) for m in db.query(M).filter_by(org_id=u.org_id, user_id=u.id)
            .filter(M.kind != "resource_note").order_by(M.updated.desc()).limit(300).all()]


@router.post("/memories")
def memory_add(b: MemoryIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        r = memory.remember(db, u, None, b.kind, b.key, b.value)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return _mem(db.get(models.Memory, r["id"]))


@router.put("/memories/{mid}")
def memory_edit(mid: int, b: MemoryIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    m = db.get(models.Memory, mid)
    if not m or m.user_id != u.id or m.org_id != u.org_id or m.kind == "resource_note":
        raise HTTPException(404, "not found")
    if secretscan.scan(b.value):
        raise HTTPException(422, "that looks like a secret; I never store secrets in memory")
    m.key, m.value, m.updated = b.key.strip(), b.value.strip(), now()
    db.commit()
    return _mem(m)


@router.delete("/memories/{mid}")
def memory_del(mid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    m = db.get(models.Memory, mid)
    if not m or m.user_id != u.id or m.org_id != u.org_id:
        raise HTTPException(404, "not found")
    db.delete(m)
    db.commit()
    return {"ok": True}


# ---------------- search / library / projects / explore ----------------
@router.get("/search")
def search(q: str = "", u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    return memory.search(db, u, q, 6, [a.id for a in bindings.usable_accounts(db, u)])


@router.get("/library")
def library(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    ids = [a.id for a in bindings.usable_accounts(db, u)]
    R = models.Resource
    rows = db.query(R).filter(R.org_id == u.org_id, R.account_id.in_(ids or [0])).order_by(R.id.desc()).limit(300).all()
    return [{"id": r.id, "type": r.type, "name": r.name, "identifier": r.identifier, "provider": r.provider,
             "region": r.region, "conversation_id": r.conversation_id, "created": _ago(r.created)} for r in rows]


@router.get("/projects")
def projects(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    accts = {a.id: a for a in bindings.usable_accounts(db, u)}
    out = []
    for w in db.query(models.TfWorkspace).filter(models.TfWorkspace.org_id == u.org_id).order_by(models.TfWorkspace.id.desc()).all():
        if w.account_id not in accts:
            continue
        state_plans = contexts.state_plans(db, w)
        if not all(contexts.can_see_plan(db, u, p) for p in state_plans.yield_per(50)):
            continue
        last = state_plans.first()
        done = state_plans.filter_by(status="completed").first()
        out.append({"id": w.id, "name": w.name, "account": accts[w.account_id].name, "provider": accts[w.account_id].provider,
                    "region": w.region, "deployed": bool(w.state_enc), "last_status": last.status if last else None,
                    "resources": db.query(models.Resource).filter_by(workspace_id=w.id).count(),
                    "outputs": ((done.tf or {}).get("outputs") if done else None) or {},
                    "conversation_id": last.conversation_id if last else None})
    return out


@router.get("/templates")
def templates(db: Session = Depends(get_db), u: models.User = Depends(current_user)):
    return [{"id": t.id, "title": t.title, "subtitle": t.subtitle, "prompt": t.prompt, "provider": t.provider}
            for t in db.query(models.Template).order_by(models.Template.sort).all()]


# ---------------- plans: friendly view + retry ----------------
@router.get("/plans/{pid}/view")
def plan_view(pid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(models.Plan, pid)
    if not contexts.can_see_plan(db, u, p):
        raise HTTPException(404, "plan not found")
    a = db.get(models.CloudAccount, p.account_id)
    j = db.query(models.Job).filter_by(plan_id=p.id).order_by(models.Job.id.desc()).first()
    art = db.get(models.TfArtifact, p.id) if p.kind == "terraform" else None
    t = p.tf or {}
    from . import approvals
    show_logs = contexts.can_see_plan_logs(db, u, p)
    rows = (db.query(models.PlanApproval).filter_by(plan_id=p.id)
            .order_by(models.PlanApproval.id).all()) if a else []
    return {**_plan(p), "account_name": a.name if a else None,
            "job": None if not j else {"id": j.id, "status": j.status,
                                       "verification": j.verification if show_logs else [],
                                       "log_tail": [l["msg"] for l in (j.log or [])[-6:]] if show_logs else []},
            "assets": sorted((art.assets or {}).keys()) if art else [],
            "outputs": t.get("outputs") or {}, "permission_fix": t.get("permission_fix"),
            "approvals": [{"user_id": r.user_id, "decision": r.decision,
                           "created": r.created.isoformat() if r.created else None} for r in rows],
            "requirements": approvals.checks(db, p)}


# ---------------- Terraform state: backups, export, restore ----------------
def _state_ws(db, u, wid: int) -> models.TfWorkspace:
    from . import bindings, statebackup
    ws = statebackup.find_workspace(db, u, wid)
    if not ws:
        raise HTTPException(404, "project not found")
    acct = db.get(models.CloudAccount, ws.account_id) if ws.account_id else None
    if acct and not bindings.can_use(u, acct):
        raise HTTPException(404, "project not found")
    if not all(contexts.can_see_plan(db, u, plan) for plan in contexts.state_plans(db, ws).yield_per(50)):
        raise HTTPException(404, "project not found")
    return ws


@router.get("/projects/{wid}/backups")
def state_backups(wid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from . import statebackup
    ws = _state_ws(db, u, wid)
    contexts.require(db, u, "view", org=ws.org_id)
    return {"workspace": ws.name, "serial": ws.state_serial, "backups": statebackup.rows(db, ws.id)}


@router.post("/projects/{wid}/backups")
def state_backup_now(wid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from . import statebackup
    ws = _state_ws(db, u, wid)
    contexts.require(db, u, "use_cloud", org=ws.org_id)
    row = statebackup.backup(db, ws, "manual")
    if not row:
        raise HTTPException(409, "this project has no state to back up yet")
    return {"ok": True, "id": row.id, "serial": row.serial, "sha256": row.sha256}


@router.get("/projects/{wid}/state")
def state_export(wid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """Download the real Terraform state so the customer is never locked in to Dora."""
    from . import statebackup
    ws = _state_ws(db, u, wid)
    contexts.require(db, u, "use_cloud", org=ws.org_id)
    try:
        payload = statebackup.export_payload(ws)
    except ValueError as e:
        raise HTTPException(409, str(e))
    models.audit(db, ws.org_id, u.id, "tf.state_exported", workspace_id=ws.id, serial=ws.state_serial)
    db.commit()
    return payload


class StateImportIn(BaseModel):
    state: dict | None = None
    format: str | None = None


@router.put("/projects/{wid}/state")
def state_import(wid: int, b: StateImportIn, u: models.User = Depends(current_user),
                 db: Session = Depends(get_db)):
    from . import statebackup
    ws = _state_ws(db, u, wid)
    contexts.require(db, u, "approve", org=ws.org_id)
    try:
        return statebackup.import_payload(db, ws, b.model_dump())
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/projects/{wid}/backups/{bid}/restore")
def state_restore(wid: int, bid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from . import statebackup
    ws = _state_ws(db, u, wid)
    contexts.require(db, u, "approve", org=ws.org_id)
    try:
        out = statebackup.restore(db, ws, bid)
    except ValueError as e:
        raise HTTPException(422, str(e))
    models.audit(db, ws.org_id, u.id, "tf.state_restore_requested", workspace_id=ws.id, backup_id=bid)
    db.commit()
    return out


@router.post("/plans/{pid}/retry")
def plan_retry(pid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(models.Plan, pid)
    if not contexts.can_see_plan(db, u, p):
        raise HTTPException(404, "plan not found")
    if settings.infra_execution_paused:
        raise HTTPException(503, "Infrastructure execution is paused on this deployment")
    contexts.require(db, u, "use_cloud", org=p.org_id, workspace_id=contexts.plan_workspace_id(db, p))
    acct = db.get(models.CloudAccount, p.account_id) if p.account_id else None
    if not acct or not bindings.can_use(u, acct):
        raise HTTPException(404, {"code": "account_not_usable", "message": "That cloud account is not available to you."})
    if p.status not in ("blocked", "failed", "partial"):
        raise HTTPException(409, f"plan is {p.status}; nothing to retry")
    try:
        n = tfservice.retry_plan(db, u, p)
    except (ValueError, bindings.BindingError) as e:
        raise HTTPException(422, str(e))
    return _plan(n)
