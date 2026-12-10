"""Hybrid AI endpoints (#BuildHybridAI).

Every model call runs in the browser through Firebase AI Logic. The server never calls a model.
  * online  -> cloud Gemini (function calling) drives Dora's tools through /api/hybrid/tool
  * offline -> Gemini Nano on the device answers from the last snapshot and prepares drafts
  * chat summaries -> cloud Gemini

The server keeps every guarantee it had before: tools run here with the same per-user/per-org checks, the model
never executes anything (deploy only proposes a plan) and a human still approves every plan.
"""
from datetime import datetime, timedelta, timezone
import uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, update
from sqlalchemy.orm import Session
import time

from . import agent, bindings, contexts, memory, models, secretscan, snapshots, storage
from .config import SUPPORTED_CLOUD_MODELS, settings
from .db import get_db
from .memwindow import title_from
from .security import current_user
from .snapshots import compact  # noqa: F401  (re-exported for tests and older imports)

router = APIRouter(prefix="/api/hybrid")

MAX_TOOL_CALLS_PER_TURN = 24
_PERF_KEYS = ("start_api_ms", "first_chunk_ms", "first_text_ms", "model_ms", "tool_ms", "finish_api_ms",
              "total_ms")


def _perf(raw) -> dict:
    """Accept only measured latency numbers, so no prompt, file name or resource id can reach the audit log."""
    out = {}
    for k in _PERF_KEYS:
        v = (raw or {}).get(k) if isinstance(raw, dict) else None
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)) and 0 <= v <= 3_600_000:
            out[k] = int(v)
    for k in ("steps", "tool_calls"):
        v = (raw or {}).get(k) if isinstance(raw, dict) else None
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10_000:
            out[k] = v
    return out


# ---------- public config for the Firebase web SDK ----------
@router.get("/config")
def config():
    s = settings
    # Site keys are public identifiers. Debug tokens are supplied by localhost browsers only; the server never
    # returns any token. "enforcement" is the declared console state, so the client can tell an intentionally
    # disabled App Check apart from a broken one.
    appcheck = {"enterprise_key": s.appcheck_recaptcha_enterprise_key, "v3_key": s.appcheck_recaptcha_v3_key,
                "enforcement": s.appcheck_enforcement}
    return {
        "firebase": {"apiKey": s.firebase_api_key, "authDomain": s.firebase_auth_domain,
                     "projectId": s.firebase_project_id, "storageBucket": s.firebase_storage_bucket,
                     "messagingSenderId": s.firebase_messaging_sender_id, "appId": s.firebase_app_id,
                     "measurementId": s.firebase_measurement_id},
        "appcheck": appcheck,
        "cloud_model": s.cloud_model,
        "cloud_model_deep": s.cloud_model_deep,
        "models_allowed": list(SUPPORTED_CLOUD_MODELS),
        "snapshot_minutes": s.snapshot_minutes,
        "tools": gemini_tools(),
    }


# ---------- tool schema adapted for Gemini function calling ----------
def gemini_tools() -> list[dict]:
    """Gemini's schema has no free-form maps, so deploy's files/assets become lists of {path, content...}.
    normalize_args() converts them back before the tool runs."""
    out = []
    for t in agent.TOOLS:
        params = _clean_schema(t["parameters"])
        if t["name"] == "deploy":
            props = params["properties"]
            props["files"] = {"type": "array", "description": "Every OpenTofu file of the project (*.tf / *.tfvars only)",
                              "items": {"type": "object", "properties": {
                                  "name": {"type": "string"}, "content": {"type": "string"}},
                                  "required": ["name", "content"]}}
            props["assets"] = {"type": "array", "description": "Files under assets/ (code, html, user-data). Give content, "
                               "or attachment_id for an uploaded file, or base64 for binary",
                               "items": {"type": "object", "properties": {
                                   "path": {"type": "string", "description": "assets/<name>"},
                                   "content": {"type": "string"}, "attachment_id": {"type": "integer"},
                                   "base64": {"type": "string"}}, "required": ["path"]}}
        decl = {"name": t["name"], "description": t["description"]}
        if params.get("properties"):
            decl["parameters"] = params
        out.append(decl)
    return out


def _clean_schema(s: dict) -> dict:
    s = dict(s)
    if s.get("type") == "object":
        s["properties"] = {k: _clean_schema(v) for k, v in (s.get("properties") or {}).items()}
        if "required" in s:
            s["required"] = [r for r in s["required"] if r in s["properties"]]
    if s.get("type") == "array" and "items" in s:
        s["items"] = _clean_schema(s["items"])
    return s


def normalize_args(name: str, args: dict) -> dict:
    args = dict(args or {})
    if name == "deploy":
        files = args.get("files")
        if isinstance(files, list):
            args["files"] = {f["name"]: f.get("content", "") for f in files if isinstance(f, dict) and f.get("name")}
        assets = args.get("assets")
        if isinstance(assets, list):
            conv = {}
            for a in assets:
                if not isinstance(a, dict) or not a.get("path"):
                    continue
                path = a["path"] if a["path"].startswith("assets/") else "assets/" + a["path"].lstrip("/")
                if a.get("attachment_id") is not None:
                    conv[path] = {"attachment_id": int(a["attachment_id"])}
                elif a.get("base64"):
                    conv[path] = {"base64": a["base64"]}
                else:
                    conv[path] = {"content": a.get("content", "")}
            args["assets"] = conv
    for k in ("account_id", "attachment_id"):
        if k in args and isinstance(args[k], float) and args[k].is_integer():
            args[k] = int(args[k])  # JSON numbers from the model
    return args


# ---------- one chat turn = start -> (tool)* -> finish ----------
def _conv(db, u, cid) -> models.Conversation:
    conv = db.get(models.Conversation, cid) if cid else None
    if not conv or conv.user_id != u.id or conv.org_id != u.org_id:
        raise err(404, "conversation_not_found", "conversation not found")
    if conv.workspace_id is not None:
        contexts.workspace(db, u, conv.workspace_id, org=u.org_id)
    return conv


def err(status: int, code: str, message: str):
    """Structured error: a stable `code` the UI translates, plus technical detail for diagnostics."""
    return HTTPException(status, {"code": code, "message": message})


class StartIn(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    conversation_id: int | None = None
    attachment_ids: list[int] = []
    retry_turn_id: str | None = Field(default=None, min_length=36, max_length=36)
    locale: str = Field(default="", max_length=20, pattern=r"^[A-Za-z-]*$")
    content_lang: str = Field(default="", max_length=20, pattern=r"^[A-Za-z-]*$")


@router.post("/turn/start")
def turn_start(b: StartIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    if b.conversation_id:
        conv = _conv(db, u, b.conversation_id)
    else:
        conv = models.Conversation(org_id=u.org_id, user_id=u.id)
        db.add(conv)
        db.commit()
    text, found = secretscan.redact(b.message)  # secrets never reach the model or the database
    atts = []
    for aid in b.attachment_ids[:10]:
        att = db.get(models.Attachment, aid)
        if att and att.org_id == u.org_id and att.user_id == u.id:
            att.conversation_id = conv.id
            atts.append(att)
    db.commit()
    if b.retry_turn_id:
        prior = db.query(models.Message).filter_by(conversation_id=conv.id).order_by(models.Message.id.desc()).limit(100).all()
        prior_user = next((m for m in prior if m.role == "user" and (m.meta or {}).get("hybrid_turn_id") == b.retry_turn_id), None)
        prior_assistant = next((m for m in prior if m.role == "assistant" and (m.meta or {}).get("hybrid_turn_id") == b.retry_turn_id), None)
        if not prior_user or not prior_assistant:
            raise err(404, "retry_turn_not_found", "The failed message could not be found. Please send it as a new message.")
        if prior_user.content != text:
            raise err(409, "retry_turn_mismatch", "Retry must use the original saved message.")
    t_ctx = time.monotonic()
    system, history, turn = agent.prepare_turn(db, u, conv, text, atts)
    context_ms = int((time.monotonic() - t_ctx) * 1000)
    if b.retry_turn_id:
        # The failed user/assistant pair is already persisted. Remove it from model history because
        # cloudTurn appends the retried user message as the new final turn.
        for i in range(len(history) - 2, -1, -1):
            if (history[i].get("role") == "user" and history[i].get("content") == prior_user.content
                    and history[i + 1].get("role") == "assistant"
                    and history[i + 1].get("content") == prior_assistant.content):
                del history[i:i + 2]
                break
        system += "\n\nThe latest user message is being retried because the previous assistant response was interrupted. Treat that previous assistant response as incomplete; answer the user's request from the beginning."
    if b.locale or b.content_lang:
        wrote = f" Their latest message appears to be in '{b.content_lang}'." if b.content_lang else ""
        system += (f"\n\nThe customer's app language is '{b.locale or b.content_lang}'.{wrote} Always reply in the language "
                   "of their latest message; if it is unclear, use the app language.")
    db.execute(delete(models.HybridTurnUsage).where(models.HybridTurnUsage.created < datetime.now(timezone.utc) - timedelta(days=1)))
    turn_id = str(uuid.uuid4())
    db.add(models.HybridTurnUsage(id=turn_id, user_id=u.id, conversation_id=conv.id, calls=0))
    db.commit()
    notice = ("Heads up: your message contained " + secretscan.describe(found) +
              ". I removed it before saving or using it, and I won't deploy secrets. Rotate it if it was real.") if found else ""
    return {"conversation_id": conv.id, "system": system, "history": history, "turn": turn, "user_text": text,
            "notice": notice, "max_tool_calls": MAX_TOOL_CALLS_PER_TURN, "turn_id": turn_id,
            "retry_turn_id": b.retry_turn_id, "context_ms": context_ms}


class ToolIn(BaseModel):
    conversation_id: int
    turn_id: str = Field(min_length=36, max_length=36)
    name: str = Field(min_length=1, max_length=64)
    args: dict = {}


@router.post("/tool")
def tool(b: ToolIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conv(db, u, b.conversation_id)
    if b.name not in {t["name"] for t in agent.TOOLS}:
        return {"result": {"error": f"unknown tool {b.name}"}, "plan_ids": []}
    # A conditional UPDATE is atomic across workers: exactly 24 requests can claim a slot.
    claimed = db.execute(
        update(models.HybridTurnUsage)
        .where(models.HybridTurnUsage.id == b.turn_id,
               models.HybridTurnUsage.user_id == u.id,
               models.HybridTurnUsage.conversation_id == conv.id,
               models.HybridTurnUsage.calls < MAX_TOOL_CALLS_PER_TURN)
        .values(calls=models.HybridTurnUsage.calls + 1)
        .returning(models.HybridTurnUsage.calls)
    ).scalar_one_or_none()
    if claimed is None:
        db.rollback()
        raise err(429, "tool_limit", f"Maximum of {MAX_TOOL_CALLS_PER_TURN} tool calls reached for this turn. "
                  "Start a new message to continue.")
    db.commit()
    plan_ids: list[int] = []
    t_tool = time.monotonic()
    result = agent.run_tool(db, u, conv, b.name, normalize_args(b.name, b.args), plan_ids)
    return {"result": result, "plan_ids": plan_ids, "server_ms": int((time.monotonic() - t_tool) * 1000)}


class FinishIn(BaseModel):
    conversation_id: int
    turn_id: str = Field(min_length=36, max_length=36)
    user_text: str = Field(min_length=1, max_length=20000)
    reply: str = Field(default="", max_length=60000)
    plan_ids: list[int] = []
    attachment_ids: list[int] = []
    inference_source: str = Field(default="in_cloud", pattern="^(in_cloud|on_device)$")
    notice: str = ""
    retry_turn_id: str | None = Field(default=None, min_length=36, max_length=36)
    timings: dict = Field(default_factory=dict)  # measured latency numbers only; anything else is ignored


class FailIn(BaseModel):
    conversation_id: int
    turn_id: str = Field(min_length=36, max_length=36)
    user_text: str = Field(min_length=1, max_length=20000)
    partial: str = Field(default="", max_length=60000)
    attachment_ids: list[int] = []
    retry_turn_id: str | None = Field(default=None, min_length=36, max_length=36)


@router.post("/turn/fail")
def turn_fail(b: FailIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """Persist an interrupted turn; retries update this same message pair instead of duplicating it."""
    conv = _conv(db, u, b.conversation_id)
    claimed = db.execute(delete(models.HybridTurnUsage).where(
        models.HybridTurnUsage.id == b.turn_id,
        models.HybridTurnUsage.user_id == u.id,
        models.HybridTurnUsage.conversation_id == conv.id,
    ).returning(models.HybridTurnUsage.id)).scalar_one_or_none()
    if claimed is None:
        # A response may be lost after the transaction committed. Make a repeated failure save idempotent.
        original_id = b.retry_turn_id or b.turn_id
        prior = db.query(models.Message).filter_by(conversation_id=conv.id).order_by(models.Message.id.desc()).limit(100).all()
        existing = next((m for m in prior if m.role == "assistant" and (m.meta or {}).get("hybrid_turn_id") == original_id
                         and (m.meta or {}).get("turn_status") == "failed"), None)
        if existing:
            return {"conversation_id": conv.id, "saved": True, "retry_turn_id": original_id}
        completed = next((m for m in prior if m.role == "assistant" and
                          ((m.meta or {}).get("last_turn_id") == b.turn_id or
                           ((m.meta or {}).get("hybrid_turn_id") == b.turn_id and
                            (m.meta or {}).get("turn_status") == "complete"))), None)
        if completed:
            return {"conversation_id": conv.id, "saved": True, "already_completed": True,
                    "reply": completed.content, "plan_ids": (completed.meta or {}).get("plan_ids") or [],
                    "title": conv.title,
                    "context": bindings.describe(bindings.resolve(db, u, conv))}
        raise err(404, "turn_not_found", "This interrupted turn is no longer available.")
    partial, _ = secretscan.redact(b.partial or "")
    if b.retry_turn_id:
        rows = db.query(models.Message).filter_by(conversation_id=conv.id).order_by(models.Message.id.desc()).limit(100).all()
        assistant = next((m for m in rows if m.role == "assistant" and (m.meta or {}).get("hybrid_turn_id") == b.retry_turn_id), None)
        if not assistant:
            raise err(404, "retry_turn_not_found", "The failed response could not be found.")
        assistant.content = partial or "The response was interrupted before Dora could finish."
        assistant.meta = {**(assistant.meta or {}), "turn_status": "failed"}
    else:
        text, _ = secretscan.redact(b.user_text)
        db.add(models.Message(conversation_id=conv.id, role="user", content=text,
                              meta={"hybrid_turn_id": b.turn_id, "attachment_ids": b.attachment_ids[:10]}))
        db.add(models.Message(conversation_id=conv.id, role="assistant",
                              content=partial or "The response was interrupted before Dora could finish.",
                              meta={"hybrid_turn_id": b.turn_id, "turn_status": "failed"}))
        if not conv.title:
            conv.title = memory.title_from(text)
    conv.updated = models.now()
    models.audit(db, u.org_id, u.id, "ai.turn_failed", conversation_id=conv.id, turn_id=b.turn_id)
    db.commit()
    return {"conversation_id": conv.id, "saved": True, "retry_turn_id": b.retry_turn_id or b.turn_id}


@router.post("/turn/finish")
def turn_finish(b: FinishIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conv(db, u, b.conversation_id)
    active = db.get(models.HybridTurnUsage, b.turn_id)
    if not active or active.user_id != u.id or active.conversation_id != conv.id:
        rows = db.query(models.Message).filter_by(conversation_id=conv.id).order_by(models.Message.id.desc()).limit(100).all()
        original_id = b.retry_turn_id or b.turn_id
        completed = next((m for m in rows if m.role == "assistant" and
                          ((m.meta or {}).get("last_turn_id") == b.turn_id or
                           ((m.meta or {}).get("hybrid_turn_id") == original_id and
                            (m.meta or {}).get("turn_status") == "complete"))), None)
        if completed:
            return {"conversation_id": conv.id, "reply": completed.content,
                    "plan_ids": (completed.meta or {}).get("plan_ids") or [], "title": conv.title,
                    "context": bindings.describe(bindings.resolve(db, u, conv)),
                    "summarize": memory.pending_fold(db, conv)}
        raise err(404, "turn_not_found", "This turn is no longer active.")
    text, _ = secretscan.redact(b.user_text)
    reply, _ = secretscan.redact(b.reply or "(no response)")
    # Only plans that really belong to this chat and user can be attached to the message.
    plan_ids = [p.id for p in db.query(models.Plan).filter(models.Plan.id.in_(b.plan_ids or [-1])).all()
                if p.conversation_id == conv.id and p.org_id == u.org_id]
    if b.notice:
        reply = b.notice + "\n\n" + reply
    if b.retry_turn_id:
        prior = db.query(models.Message).filter_by(conversation_id=conv.id).order_by(models.Message.id.desc()).limit(100).all()
        prior_assistant = next((m for m in prior if m.role == "assistant" and (m.meta or {}).get("hybrid_turn_id") == b.retry_turn_id), None)
        if not prior_assistant:
            raise err(404, "retry_turn_not_found", "The failed response could not be found.")
        prior_assistant.content = reply
        prior_assistant.meta = {**(prior_assistant.meta or {}), "turn_status": "complete",
                                "plan_ids": plan_ids, "last_turn_id": b.turn_id}
        conv.updated = models.now()
    else:
        db.add(models.Message(conversation_id=conv.id, role="user", content=text,
                              meta={"hybrid_turn_id": b.turn_id, "attachment_ids": b.attachment_ids[:10]}))
        db.add(models.Message(conversation_id=conv.id, role="assistant", content=reply,
                              meta={"hybrid_turn_id": b.turn_id, "last_turn_id": b.turn_id,
                                    "turn_status": "complete", "plan_ids": plan_ids}))
        conv.updated = models.now()
        if not conv.title:
            conv.title = memory.title_from(text)
    perf = _perf(b.timings)
    models.audit(db, u.org_id, u.id, "ai.turn", conversation_id=conv.id, inference_source=b.inference_source,
                 plans=plan_ids, **({"timings": perf} if perf else {}))
    db.execute(delete(models.HybridTurnUsage).where(
        models.HybridTurnUsage.id == b.turn_id,
        models.HybridTurnUsage.user_id == u.id,
        models.HybridTurnUsage.conversation_id == conv.id))
    db.commit()
    return {"conversation_id": conv.id, "reply": reply, "plan_ids": plan_ids, "title": conv.title,
            "context": bindings.describe(bindings.resolve(db, u, conv)),
            "summarize": memory.pending_fold(db, conv)}


# ---------- rolling chat summary, produced in the browser (hybrid: on-device when available, else cloud) ----------
class SummaryIn(BaseModel):
    conversation_id: int
    through: int
    summary: str = Field(min_length=1, max_length=4000)
    inference_source: str = Field(default="in_cloud", pattern="^(in_cloud|on_device)$")


@router.post("/summary")
def save_summary(b: SummaryIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conv(db, u, b.conversation_id)
    todo = memory.pending_fold(db, conv)
    if not todo or todo["through"] != b.through:
        raise err(409, "summary_stale", "The chat changed; this summary is no longer needed.")
    text, _ = secretscan.redact(b.summary)
    conv.summary, conv.summary_through = text[:2500], b.through
    models.audit(db, u.org_id, u.id, "ai.summary", conversation_id=conv.id, inference_source=b.inference_source)
    db.commit()
    return {"ok": True}


# ---------- offline turns answered by Gemini Nano, synced into the chat on reconnect ----------
class OfflineTurn(BaseModel):
    id: str = Field(min_length=8, max_length=64)
    user_text: str = Field(min_length=1, max_length=20000)
    reply: str = Field(default="", max_length=20000)
    at: str = Field(default="", max_length=40)
    source: str = Field(default="on_device", pattern="^(on_device|snapshot)$")
    draft_id: str | None = Field(default=None, max_length=64)


class OfflineSyncIn(BaseModel):
    conversation_id: int | None = None
    turns: list[OfflineTurn] = Field(default_factory=list, max_length=50)


@router.post("/offline/sync")
def offline_sync(b: OfflineSyncIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    if b.conversation_id:
        conv = _conv(db, u, b.conversation_id)
    else:
        conv = models.Conversation(org_id=u.org_id, user_id=u.id)
        db.add(conv)
        db.commit()
    M = models.Message
    seen = {(m.meta or {}).get("offline_id") for m in
            db.query(M).filter(M.conversation_id == conv.id).order_by(M.id.desc()).limit(200).all()}
    saved = 0
    for t in b.turns:
        if t.id in seen:
            continue  # idempotent: a retried sync never duplicates messages
        user_text, _ = secretscan.redact(t.user_text)
        reply, _ = secretscan.redact(t.reply or "")
        meta = {"offline": True, "offline_id": t.id, "source": t.source, "at": t.at[:40]}
        db.add(M(conversation_id=conv.id, role="user", content=user_text, meta=meta))
        db.add(M(conversation_id=conv.id, role="assistant", content=reply or "(saved offline)", meta=dict(meta)))
        saved += 1
    if saved:
        conv.updated = models.now()
        if not conv.title:
            conv.title = title_from(b.turns[0].user_text)
        models.audit(db, u.org_id, u.id, "ai.offline_sync", conversation_id=conv.id, turns=saved,
                     inference_source="on_device")
    db.commit()
    return {"conversation_id": conv.id, "saved": saved, "title": conv.title}


# ---------- offline snapshot (see app/snapshots.py) ----------
class SnapIn(BaseModel):
    reason: str = Field(default="interval", max_length=20)


def _take(db, u, reason):
    snap = snapshots.build(db, u)
    out = {"snapshot": snap, "meaningful": snapshots.meaningful(snap), "changed": None, "stored_at": None,
           "location": None, "store_error": None}
    if not out["meaningful"]:
        return out  # nothing worth keeping yet: no account, project, plan or chat
    try:
        out.update(snapshots.store(db, u, snap, reason))
    except snapshots.SnapshotStoreError as e:
        db.rollback()
        out["store_error"] = e.code  # the previous server copy is untouched
        if e.code == "snapshot_incomplete":
            snap["incomplete"] = True  # the browser must not replace a good cached copy with this one
    return out


@router.post("/snapshot")
def snapshot_take(b: SnapIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """Build a read-only snapshot and store it at the user's stable key (skipped when nothing changed)."""
    return _take(db, u, b.reason)


@router.get("/snapshot")
def snapshot(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """Legacy: same as POST with reason=manual, returns the snapshot itself."""
    return _take(db, u, "manual")["snapshot"]


@router.get("/snapshot/latest")
def snapshot_latest(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """Recover the last stored snapshot (new browser, cleared storage, or a failed local cache)."""
    row = snapshots.current(db, u)
    if not row:
        raise err(404, "no_snapshot", "No saved snapshot yet.")
    try:
        snap = snapshots.load(db, u)
    except snapshots.SnapshotReadError as e:
        raise err(502, e.code, e.detail or e.code)
    return {"snapshot": snap, "stored_at": snapshots.iso(row.stored_at), "location": row.location,
            "reason": row.reason, "size": row.size}


@router.get("/snapshots")
def snapshot_list(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """The snapshots the server really holds for this user (one per user, replaced in place), with a read-back check.
    Lets the browser show what exists and whether its own cached copy matches, without downloading the content."""
    info = snapshots.describe(db, u)
    return {"items": [info] if info else [], "storage": "s3" if storage.enabled() else "db",
            "table_ready": snapshots.table_ready(db)}
