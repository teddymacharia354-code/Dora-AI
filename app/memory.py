"""Persistent memory (DB side): per-chat context windows, rolling summaries, long-term memories, search.
Per chat: the newest N messages are sent in FULL; older ones are folded into a summary of important details
(what was built, resource names/ARNs/URLs, region, account, decisions, failures). Nothing is deleted."""
from datetime import timedelta
from sqlalchemy import func, or_
from . import models, opsrecord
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
# Three layers, cheapest first. The model gets layers A and B in every turn's system prompt, so ordinary recall
# ("what did you just create?", "what happened to Plan #8?", "what are my preferences?") needs NO tool call:
#   A. working memory   - this chat: recent messages, summary, active account/region, and the structured record of
#                         every operation in this chat (opsrecord.record: real resource names, status, verification).
#   B. long-term memory - durable preferences/notes (remember) plus ONE record per deployed project from other chats.
#   C. history          - operation_history (structured plans, any chat) and search_memory (old chat text): tools,
#                         used only when A and B do not contain the answer.
def plan_ledger(db, conv, limit=12) -> str:
    """Layer A: structured records of the plans in THIS chat, newest first (the latest outcome is what
    "what did you just do?" refers to). Account lookups are batched; each record reads one job row."""
    plans = db.query(models.Plan).filter_by(conversation_id=conv.id).order_by(models.Plan.id.desc()).limit(limit).all()
    if not plans:
        return ""
    accts = {a.id: a for a in db.query(models.CloudAccount).filter(
        models.CloudAccount.id.in_({p.account_id for p in plans})).all()}
    return "\n".join(opsrecord.record_text(opsrecord.record(db, p, accts.get(p.account_id))) for p in plans)


def _deploy_rows(db, user, conv, limit):
    """Long-term 'deploy' memories from OTHER chats, one per project (legacy plan-N rows deduplicated by workspace)."""
    M = models.Memory
    q = db.query(M).filter_by(org_id=user.org_id, user_id=user.id, kind="deploy")
    if conv is not None:
        q = q.filter(or_(M.conversation_id.is_(None), M.conversation_id != conv.id))
    rows = q.order_by(M.updated.desc()).limit(limit * 4).all()
    ws = {p.id: p.workspace_id for p in db.query(models.Plan.id, models.Plan.workspace_id)
          .filter(models.Plan.id.in_({r.plan_id for r in rows if r.plan_id} or {-1})).all()}
    out, seen = [], set()
    for r in rows:
        k = ws.get(r.plan_id) or r.key
        if k in seen:
            continue  # an older record of the same project: superseded
        seen.add(k)
        out.append(r)
        if len(out) >= limit:
            break
    return out


def memories_text(db, user, limit=24, conv=None) -> str:
    """Layer B. Preferences and notes are never crowded out by deployment records (separate budgets)."""
    M = models.Memory
    rows = (db.query(M).filter(M.org_id == user.org_id, M.user_id == user.id, M.kind.in_(("pref", "note")))
            .order_by(M.updated.desc()).limit(limit).all())
    out = "\n".join(f"- [{m.kind}] {m.key}: {m.value[:300]}" for m in rows)
    dep = _deploy_rows(db, user, conv, 8)
    if dep:
        out += ("\n" if out else "") + "Past deployments in other chats (records; check the live cloud before relying on them):\n" + \
            "\n".join(f"- {m.value[:300]}" for m in dep)
    return out


def build_context(db, user, conv) -> tuple[str, list[dict]]:
    """-> (extra system text, messages). Newest N messages in full + older pending messages trimmed + summary."""
    M = models.Message
    ids = [r[0] for r in db.query(M.id).filter(M.conversation_id == conv.id).order_by(M.id).all()]
    pending, recent = context_split(ids, conv.summary_through or 0, settings.recent_messages)
    rows = {m.id: m for m in db.query(M).filter(M.id.in_(pending + recent)).all()} if ids else {}
    parts = []
    led = plan_ledger(db, conv)
    if led:
        parts.append("## Operations in this chat (working memory, newest first; recorded by the executor, this is the "
                     "truth about what happened. Answer questions about what you created, changed, deleted or what "
                     "happened to a plan from here, without calling a tool.)\n" + led)
    if conv.summary:
        parts.append("## Earlier in this chat (summary of older messages)\n" + conv.summary)
    if pending:
        parts.append("## Older messages not yet summarized (trimmed)\n" +
                     "\n".join(f"{rows[i].role}: {rows[i].content[:500]}" for i in pending if i in rows))
    mem = memories_text(db, user, conv=conv)
    if mem:
        parts.append("## Long-term memory about this customer\n" + mem)
    msgs = [{"role": rows[i].role, "content": rows[i].content} for i in recent if i in rows]
    if msgs and msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": "(earlier part of this conversation is in the summary above)"})
    return "\n\n".join(parts), msgs


# ---------------- long-term memories ----------------
def _norm_key(key: str) -> str:
    return " ".join((key or "").strip().split())[:120]


def remember(db, user, conv_id, kind: str, key: str, value: str) -> dict:
    """Save or UPDATE a durable fact. The key is matched case- and space-insensitively across pref/note, so saying
    "default region" twice (or "Default  Region") replaces the old value instead of storing a contradiction."""
    if kind not in ("pref", "note"):
        raise ValueError("kind must be pref or note")
    key, value = _norm_key(key), value.strip()[:2000]
    if not key or not value:
        raise ValueError("key and value are required")
    if secretscan.scan(value) or secretscan.scan(key):
        raise ValueError("that looks like a secret; I never store secrets in memory")
    M = models.Memory
    row = (db.query(M).filter(M.org_id == user.org_id, M.user_id == user.id, M.kind.in_(("pref", "note")),
                              func.lower(M.key) == key.lower()).order_by(M.updated.desc()).first())
    if row:
        replaced = row.value if row.value != value else None
        row.value, row.kind, row.key, row.updated = value, kind, key, now()
    else:
        replaced = None
        row = M(org_id=user.org_id, user_id=user.id, kind=kind, key=key, value=value, conversation_id=conv_id)
        db.add(row)
    db.commit()
    out = {"id": row.id, "kind": kind, "key": key}
    if replaced:
        out["replaced_previous_value"] = replaced[:200]
    return out


# ---------------- structured operation history (layer C, structured) ----------------
def operation_history(db, user, account_ids, plan_id=None, days=None, status=None, limit=10) -> dict:
    """Plans this user created on accounts they may still use, as structured records. Cheap indexed queries; no
    text search. plan_id -> that plan; otherwise the newest plans, optionally within `days` and by status."""
    P = models.Plan
    q = db.query(P).filter(P.org_id == user.org_id, P.created_by == user.id, P.account_id.in_(account_ids or [0]))
    if plan_id is not None:
        p = q.filter(P.id == int(plan_id)).first()
        return {"operations": [opsrecord.record(db, p)] if p else [],
                **({} if p else {"note": f"Plan #{plan_id} was not found for this customer."})}
    if days:
        q = q.filter(P.created >= now() - timedelta(days=max(1, min(int(days), 3650))))
    if status:
        raw = [k for k, v in opsrecord.CUSTOMER_STATUS.items() if v.startswith(status) or k == status]
        if raw:
            q = q.filter(P.status.in_(raw))
    rows = q.order_by(P.id.desc()).limit(max(1, min(int(limit or 10), 25))).all()
    return {"operations": [opsrecord.record(db, p) for p in rows]}


# ---------------- search (chats, resources, memories) ----------------
def search(db, user, q: str, limit: int = 8, account_ids: list[int] | None = None) -> dict:
    q = (q or "").strip()[:100]
    if len(q) < 2:
        return {"chats": [], "resources": [], "memories": []}
    pat = like_pattern(q)
    C, M, R, Mem = models.Conversation, models.Message, models.Resource, models.Memory
    chats, seen = [], set()
    for c in (db.query(C).filter(C.user_id == user.id, C.archived.is_(False),
                                 or_(C.title.ilike(pat, escape="\\"), C.summary.ilike(pat, escape="\\")))
              .order_by(C.updated.desc()).limit(limit).all()):
        seen.add(c.id)
        chats.append({"id": c.id, "title": c.title or "New chat", "snippet": snippet(c.title if q.lower() in (c.title or "").lower() else c.summary, q)})
    if len(chats) < limit:
        rows = (db.query(M, C).join(C, C.id == M.conversation_id)
                .filter(C.user_id == user.id, C.archived.is_(False), M.content.ilike(pat, escape="\\"))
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
            for m in db.query(Mem).filter(Mem.org_id == user.org_id, Mem.user_id == user.id,
                                          or_(Mem.value.ilike(pat, escape="\\"), Mem.key.ilike(pat, escape="\\")))
            .order_by(Mem.updated.desc()).limit(limit).all()]
    return {"chats": chats, "resources": resources, "memories": mems}
