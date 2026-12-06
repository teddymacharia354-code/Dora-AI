"""Persistent memory (DB side): per-chat context windows, rolling summaries, long-term memories, search.
Per chat: the newest N messages are sent in FULL; older ones are folded into a summary of important details
(what was built, resource names/ARNs/URLs, region, account, decisions, failures). Nothing is deleted."""
import json
from sqlalchemy import or_
from . import models
from .config import settings
from .memwindow import context_split, fold_range, like_pattern, snippet, title_from
from .models import now
from . import secretscan

SUMMARY_PROMPT = """You maintain a running memory of a cloud-engineering chat between a customer and Dora (an AI cloud engineer).
Update the summary using the new messages. Keep ONLY details that matter later: what was built or changed, resource names,
ARNs, URLs, IDs, regions, which cloud account, decisions and preferences, failures and their causes, open questions.
Drop greetings and chatter. Never include secrets, passwords or keys. Max 1800 characters, plain text, short lines.
Output only the updated summary."""


def pending_fold(db, conv) -> dict | None:
    """Messages that should be folded into the rolling summary now, or None.
    The browser summarises them with Gemini through Firebase AI Logic and posts the result back (hybrid_api)."""
    M = models.Message
    ids = [r[0] for r in db.query(M.id).filter(M.conversation_id == conv.id).order_by(M.id).all()]
    fold = fold_range(ids, conv.summary_through or 0, settings.recent_messages, settings.summary_batch)
    if not fold:
        return None
    rows = db.query(M).filter(M.id.in_(fold)).order_by(M.id).all()
    return {"through": fold[-1], "previous": conv.summary or "",
            "messages": [{"role": m.role, "content": (m.content or "")[:4000]} for m in rows]}


def maybe_summarize(db, conv, summarizer=None):
    """Fold older messages into conv.summary in batches. Safe to call after every turn; failures are non-fatal."""
    M = models.Message
    ids = [r[0] for r in db.query(M.id).filter(M.conversation_id == conv.id).order_by(M.id).all()]
    fold = fold_range(ids, conv.summary_through or 0, settings.recent_messages, settings.summary_batch)
    if not fold:
        return False
    rows = db.query(M).filter(M.id.in_(fold)).order_by(M.id).all()
    try:
        if summarizer is None:
            return False  # summaries are produced in the browser (Firebase AI Logic); see pending_fold()
        new = summarizer(conv.summary or "", [(m.role, m.content) for m in rows])
    except Exception as e:
        print(f"[memory] summary failed for chat {conv.id}: {type(e).__name__}: {e}", flush=True)
        return False
    if new:
        conv.summary, conv.summary_through = new, fold[-1]
        db.commit()
    return True


def save_turn(db, user, conv, user_text: str, reply: str, plan_ids=None, attachment_ids=None):
    """Single place that stores a chat turn (web AND Telegram/Slack/WhatsApp)."""
    db.add(models.Message(conversation_id=conv.id, role="user", content=user_text,
                          meta={"attachment_ids": attachment_ids or []} if attachment_ids else None))
    db.add(models.Message(conversation_id=conv.id, role="assistant", content=reply,
                          meta={"plan_ids": plan_ids} if plan_ids else None))
    conv.updated = now()
    if not conv.title:
        conv.title = title_from(user_text)
    db.commit()


# ---------------- context for the model ----------------
def plan_ledger(db, conv, limit=12) -> str:
    plans = db.query(models.Plan).filter_by(conversation_id=conv.id).order_by(models.Plan.id.desc()).limit(limit).all()
    if not plans:
        return ""
    lines = []
    for p in reversed(plans):
        acct = db.get(models.CloudAccount, p.account_id)
        t = p.tf or {}
        line = f"- Plan #{p.id} \"{p.title}\": {p.status} on {acct.name if acct else '?'} ({p.provider or acct and acct.provider}, {p.region or '?'})"
        if t.get("outputs"):
            line += " | outputs: " + json.dumps(t["outputs"], default=str)[:400]
        if t.get("permission_fix"):
            line += " | blocked: " + t["permission_fix"]["title"]
        if p.status in ("failed", "partial"):
            j = db.query(models.Job).filter_by(plan_id=p.id).order_by(models.Job.id.desc()).first()
            errs = [l["msg"] for l in (j.log or []) if l.get("level") == "error"] if j else []
            if errs:
                line += " | last error: " + errs[-1][:160]
        lines.append(line)
    return "\n".join(lines)


def memories_text(db, user, limit=24) -> str:
    M = models.Memory
    rows = db.query(M).filter_by(org_id=user.org_id, user_id=user.id).filter(M.kind != "resource_note").order_by(M.updated.desc()).limit(limit).all()
    return "\n".join(f"- [{m.kind}] {m.key}: {m.value[:300]}" for m in rows)


def build_context(db, user, conv) -> tuple[str, list[dict]]:
    """-> (extra system text, messages). Newest N messages in full + older pending messages trimmed + summary."""
    M = models.Message
    ids = [r[0] for r in db.query(M.id).filter(M.conversation_id == conv.id).order_by(M.id).all()]
    pending, recent = context_split(ids, conv.summary_through or 0, settings.recent_messages)
    rows = {m.id: m for m in db.query(M).filter(M.id.in_(pending + recent)).all()} if ids else {}
    parts = []
    if conv.summary:
        parts.append("## Earlier in this chat (summary of older messages)\n" + conv.summary)
    if pending:
        parts.append("## Older messages not yet summarized (trimmed)\n" +
                     "\n".join(f"{rows[i].role}: {rows[i].content[:500]}" for i in pending if i in rows))
    led = plan_ledger(db, conv)
    if led:
        parts.append("## Plans in this chat (live status; this is the truth about what happened)\n" + led)
    mem = memories_text(db, user)
    if mem:
        parts.append("## Long-term memories about this customer\n" + mem)
    msgs = [{"role": rows[i].role, "content": rows[i].content} for i in recent if i in rows]
    if msgs and msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": "(earlier part of this conversation is in the summary above)"})
    return "\n\n".join(parts), msgs


# ---------------- long-term memories ----------------
def remember(db, user, conv_id, kind: str, key: str, value: str, *, resource=False) -> dict:
    if kind not in (("resource_note",) if resource else ("pref", "note")):
        raise ValueError("kind must be pref or note")
    key, value = key.strip()[:120], value.strip()[:2000]
    if not key or not value:
        raise ValueError("key and value are required")
    if secretscan.scan(value) or secretscan.scan(key):
        raise ValueError("that looks like a secret; I never store secrets in memory")
    M = models.Memory
    row = db.query(M).filter_by(org_id=user.org_id, user_id=user.id, kind=kind, key=key).first()
    if row:
        row.value, row.updated = value, now()
    else:
        row = M(org_id=user.org_id, user_id=user.id, kind=kind, key=key, value=value, conversation_id=conv_id)
        db.add(row)
    db.commit()
    return {"id": row.id, "kind": kind, "key": key}


# ---------------- search (chats, resources, memories) ----------------
def search(db, user, q: str, limit: int = 8, account_ids: list[int] | None = None) -> dict:
    q = (q or "").strip()[:100]
    if len(q) < 2:
        return {"chats": [], "resources": [], "memories": []}
    pat = like_pattern(q)
    C, M, R, Mem = models.Conversation, models.Message, models.Resource, models.Memory
    chats, seen = [], set()
    for c in (db.query(C).filter(C.user_id == user.id, C.org_id == user.org_id, C.archived.is_(False),
                                 or_(C.title.ilike(pat, escape="\\"), C.summary.ilike(pat, escape="\\")))
              .order_by(C.updated.desc()).limit(limit).all()):
        seen.add(c.id)
        chats.append({"id": c.id, "title": c.title or "New chat", "snippet": snippet(c.title if q.lower() in (c.title or "").lower() else c.summary, q)})
    if len(chats) < limit:
        rows = (db.query(M, C).join(C, C.id == M.conversation_id)
                .filter(C.user_id == user.id, C.org_id == user.org_id, C.archived.is_(False),
                        M.content.ilike(pat, escape="\\"))
                .order_by(M.id.desc()).limit(limit * 3).all())
        for m, c in rows:
            if c.id not in seen and len(chats) < limit:
                seen.add(c.id)
                chats.append({"id": c.id, "title": c.title or "New chat", "snippet": snippet(m.content, q)})
    rq = db.query(R).filter(R.org_id == user.org_id,
                            or_(R.name.ilike(pat, escape="\\"), R.type.ilike(pat, escape="\\"), R.identifier.ilike(pat, escape="\\")))
    if account_ids is not None:
        rq = rq.filter(R.account_id.in_(account_ids or [0]))
    resources = [{"id": r.id, "type": r.type, "name": r.name, "identifier": r.identifier, "provider": r.provider,
                  "region": r.region, "conversation_id": r.conversation_id}
                 for r in rq.order_by(R.id.desc()).limit(limit).all()]
    mems = [{"id": m.id, "kind": m.kind, "key": m.key, "value": m.value[:200]}
            for m in db.query(Mem).filter(Mem.org_id == user.org_id, Mem.user_id == user.id, Mem.kind != "resource_note",
                                          or_(Mem.value.ilike(pat, escape="\\"), Mem.key.ilike(pat, escape="\\")))
            .order_by(Mem.updated.desc()).limit(limit).all()]
    return {"chats": chats, "resources": resources, "memories": mems}
