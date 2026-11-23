"""Chat channels (Telegram, Slack DMs, WhatsApp): outbound senders, inbound processing, notifications.
Identity model: a chat identity must be LINKED to a Dora user (one-time code issued in the web app). All
permissions (org, role) come from that user. Approvals over chat are off by default (org setting), admin-only,
non-destructive plans only, and bound to the plan digest the user was shown."""
import json
import time
import traceback
from datetime import timedelta
import requests
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from . import agent, approvals, memory, models, permissions, secretscan
from .chanutil import LIMITS, hash_code, parse_command, split_text
from .config import settings
from .db import SessionLocal
from .models import now

NOTIFY = ("proposed", "completed", "partial", "failed", "cancelled", "blocked")
HELP = ("I'm Dora, your cloud engineer. Just tell me what you want (e.g. 'audit my S3 buckets').\n"
        "Commands: plans, status <id>, approve <id> <digest>, reject <id>, new, unlink, help\n"
        "You can also say 'use my Azure account' or 'switch region to eu-west-1' (applies to this chat only).")
HELP_UNLINKED = ("Hi, I'm Dora. This chat isn't linked to a Dora account yet.\n"
                 "In the Dora web app open Channels, generate a link code, then send me: link YOURCODE")


def configured() -> dict:
    return {"telegram": bool(settings.telegram_bot_token and settings.telegram_webhook_secret),
            "slack": bool(settings.slack_bot_token and settings.slack_signing_secret),
            "whatsapp": bool(settings.whatsapp_token and settings.whatsapp_phone_number_id
                             and settings.whatsapp_app_secret and settings.whatsapp_verify_token)}


# ---------- outbound ----------
def _post(url, **kw):
    try:
        r = requests.post(url, timeout=15, **kw)
    except requests.RequestException as e:  # never include the URL (it can contain a bot token)
        raise RuntimeError(f"send failed: {type(e).__name__}")
    return r


def _send_one(channel, target, text):
    if channel == "telegram":
        r = _post(f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
                  json={"chat_id": target, "text": text})
        ok = r.ok
    elif channel == "slack":
        r = _post("https://slack.com/api/chat.postMessage",
                  headers={"Authorization": f"Bearer {settings.slack_bot_token}"},
                  json={"channel": target, "text": text})
        ok = r.ok and r.json().get("ok")
    elif channel == "whatsapp":
        r = _post(f"https://graph.facebook.com/v20.0/{settings.whatsapp_phone_number_id}/messages",
                  headers={"Authorization": f"Bearer {settings.whatsapp_token}"},
                  json={"messaging_product": "whatsapp", "to": target, "type": "text", "text": {"body": text}})
        ok = r.ok
    else:
        raise RuntimeError(f"unknown channel {channel}")
    if not ok:
        raise RuntimeError(f"{channel} send rejected (HTTP {r.status_code})")


def send(channel, target, text):
    for chunk in split_text(text, LIMITS[channel]):
        _send_one(channel, target, chunk)


# ---------- inbound queue ----------
def enqueue(channel, external_id, key, text, meta) -> str:
    db = SessionLocal()
    try:
        n = db.query(models.ChannelInbox).filter(
            models.ChannelInbox.channel == channel, models.ChannelInbox.external_id == external_id,
            models.ChannelInbox.created > now() - timedelta(minutes=10)).count()
        if n >= 30:
            return "rate_limited"
        db.add(models.ChannelInbox(channel=channel, external_id=external_id, event_key=key,
                                   text=(text or "")[:4000], meta=meta))
        db.commit()
        return "queued"
    except IntegrityError:
        db.rollback()
        return "duplicate"
    finally:
        db.close()


def _claimable(t):
    I = models.ChannelInbox
    return or_(I.status == "queued", and_(I.status == "processing", I.locked_until < t))


def claim_inbox(db, lease=300):
    I, t = models.ChannelInbox, now()
    for iid in db.execute(select(I.id).where(_claimable(t)).order_by(I.id).limit(5)).scalars().all():
        r = db.execute(update(I).where(I.id == iid, _claimable(t)).values(
            status="processing", locked_until=t + timedelta(seconds=lease), attempts=I.attempts + 1))
        db.commit()
        if r.rowcount == 1:
            return iid
    return None


def process_inbox(iid):
    db = SessionLocal()
    try:
        row = db.get(models.ChannelInbox, iid)
        if row.attempts > 3:
            row.status, row.error = "failed", "too many attempts"
            db.commit()
            return
        try:
            handle(db, row)
            row.status, row.error = "done", None
        except Exception as e:
            db.rollback()
            row = db.get(models.ChannelInbox, iid)
            row.status, row.error = "failed", f"{type(e).__name__}: {str(e)[:300]}"
            traceback.print_exc()
            try:
                send(row.channel, (row.meta or {}).get("target"), "Sorry, something went wrong handling that. Please try again.")
            except Exception:
                pass
        db.commit()
    finally:
        db.close()


def inbox_loop(stop):
    while not stop.is_set():
        db = SessionLocal()
        try:
            iid = claim_inbox(db)
        except Exception as e:
            print(f"[inbox] claim error: {e}", flush=True)
            iid = None
        finally:
            db.close()
        if iid is None:
            stop.wait(1.5)
        else:
            process_inbox(iid)


# ---------- handling ----------
def _short(h):
    return h[:8]


def format_plan(p, can_approve_here: bool) -> str:
    lines = [f"Plan #{p.id}: {p.title}",
             f"Status: {p.status} | account #{p.account_id}" + (f" | {p.provider} {p.region}" if p.region else "")]
    if p.summary:
        lines.append(p.summary[:600])
    if p.actions:
        lines.append("Changes:")
        for a in p.actions[:8]:
            lines.append(" - " + (f"{'+'.join(a['actions'])} {a['address']}" if "address" in a
                                  else f"{a['type']} {json.dumps(a.get('params', {}))[:120]}"))
        if len(p.actions) > 8:
            lines.append(f" ... and {len(p.actions) - 8} more")
    if p.risks:
        lines.append("Risks:")
        lines += [" - " + r[:200] for r in p.risks[:5]]
    if p.est_monthly_cost is not None:
        lines.append(f"Est. cost: ${p.est_monthly_cost}/mo (estimate, not a bill)")
    lines.append(f"Digest: {_short(p.plan_hash)}")
    if p.needs_confirm:
        lines.append("High-impact: approve it in the Dora web app (typed confirmation required).")
    elif can_approve_here:
        lines.append(f"To approve exactly this plan, reply: approve {p.id} {_short(p.plan_hash)}")
    else:
        lines.append("Approve it in the Dora web app.")
    return "\n".join(lines)


def _can_approve_here(db, user, p) -> bool:
    org = db.get(models.Org, user.org_id)
    return bool(org.chat_approvals and user.role == "admin" and not p.needs_confirm)


def _do_link(db, row, args, reply):
    I = models.ChannelLinkCode
    rec = db.query(I).filter(I.code_hash == hash_code(args[0]), I.used.is_(False), I.expires > now()).first()
    if not rec:
        return reply("That code is invalid or expired. Generate a new one in the Dora web app (Channels).")
    rec.used = True
    user = db.get(models.User, rec.user_id)
    try:
        db.add(models.ChannelLink(org_id=user.org_id, user_id=user.id, channel=row.channel,
                                  external_id=row.external_id, meta=row.meta or {}))
        models.audit(db, user.org_id, user.id, "channel.linked", channel=row.channel)
        db.commit()
    except IntegrityError:
        db.rollback()
        return reply("This chat is already linked to an account. Send 'unlink' first.")
    reply(f"Linked to {user.email}. {HELP}")


def _plan_status(db, user, pid):
    p = db.get(models.Plan, pid)
    if not p or p.org_id != user.org_id:
        return "Plan not found."
    out = [f"Plan #{p.id} {p.title}: {p.status}"]
    j = db.query(models.Job).filter_by(plan_id=p.id).order_by(models.Job.id.desc()).first()
    if j:
        out.append(f"Job #{j.id}: {j.status}")
        out += [f"{'PASS' if v.get('verified') else 'FAIL'} {v['type']}: {v['detail'][:160]}" for v in (j.verification or [])[:6]]
    return "\n".join(out)


def handle(db, row):
    link = db.query(models.ChannelLink).filter_by(channel=row.channel, external_id=row.external_id).first()
    target = ((link.meta if link else row.meta) or {}).get("target")
    reply = lambda m: send(row.channel, target, m)  # noqa: E731
    text = (row.text or "").strip()
    cmd, args = parse_command(text)
    if not link:
        if cmd in ("link", "start") and args:
            return _do_link(db, row, args, reply)
        return reply(HELP_UNLINKED)
    user = db.get(models.User, link.user_id)
    if cmd == "help" or cmd == "start":
        return reply(HELP)
    if cmd == "link":
        return reply("This chat is already linked. Send 'unlink' to remove the link.")
    if cmd == "unlink":
        db.delete(link)
        models.audit(db, user.org_id, user.id, "channel.unlinked", channel=row.channel)
        db.commit()
        return reply("Unlinked. I will no longer respond to or notify this chat.")
    if cmd == "new":
        link.conversation_id = None
        db.commit()
        return reply("Started a new conversation.")
    if cmd == "plans":
        ps = db.query(models.Plan).filter_by(org_id=user.org_id, status="proposed").order_by(models.Plan.id.desc()).limit(5).all()
        return reply("\n".join(f"#{p.id} {p.title} [digest {_short(p.plan_hash)}]" for p in ps) or "No plans awaiting approval.")
    if cmd == "status":
        return reply(_plan_status(db, user, int(args[0])) if args and args[0].isdigit() else "Usage: status <plan id>")
    if cmd in ("approve", "reject"):
        return _approval_cmd(db, user, cmd, args, reply)
    if not text:
        return
    if not settings.groq_api_key:
        return reply("Chat in this channel isn't enabled on this server yet. Use the Dora web app, or ask your admin "
                     "to set GROQ_API_KEY. Commands like plans, status and approve still work.")
    conv = db.get(models.Conversation, link.conversation_id) if link.conversation_id else None
    if not conv or conv.user_id != user.id:
        conv = models.Conversation(org_id=user.org_id, user_id=user.id, channel=row.channel, updated=now())
        db.add(conv)
        db.commit()
        link.conversation_id = conv.id
        db.commit()
    text, found = secretscan.redact(text)  # secrets are never stored or sent to the model
    answer, plan_ids = agent.chat_turn(db, user, conv, text)
    if found:
        answer = ("I removed " + secretscan.describe(found) + " from your message before saving it. "
                  "I never deploy secrets; rotate it if it was real.\n\n" + answer)
    memory.save_turn(db, user, conv, text, answer, plan_ids)
    reply(answer)
    for pid in plan_ids:
        p = db.get(models.Plan, pid)
        if p.status == "proposed":
            p.notify_status = "proposed"  # already shown here; do not notify again
            db.commit()
            reply(format_plan(p, _can_approve_here(db, user, p)))
        else:
            reply(f"Plan #{pid} is being prepared. I'll message you when it's ready.")


def _approval_cmd(db, user, cmd, args, reply):
    if not args or not args[0].isdigit():
        return reply(f"Usage: {cmd} <plan id>" + (" <digest>" if cmd == "approve" else ""))
    pid = int(args[0])
    p = db.get(models.Plan, pid)
    if not p or p.org_id != user.org_id:
        return reply("Plan not found.")
    try:
        if cmd == "reject":
            approvals.reject(db, user, pid, via="chat")
            return reply(f"Plan #{pid} rejected.")
        if not _can_approve_here(db, user, p):
            return reply("Approving in chat is not available for this plan or account (admins can enable it in "
                         "Channels; high-impact plans always need the web app). Please use the Dora web app.")
        prefix = (args[1] if len(args) > 1 else "").lower()
        if len(prefix) < 8 or not p.plan_hash.startswith(prefix):
            return reply(f"Digest mismatch. Review the plan and reply: approve {pid} {_short(p.plan_hash)}")
        job_id = approvals.approve(db, user, pid, p.plan_hash, "", via="chat")
        reply(f"Approved plan #{pid}. Job #{job_id} is queued. I'll message you when it finishes.")
    except approvals.ApprovalError as e:
        reply(f"Cannot do that: {e.msg}")


# ---------- notifications ----------
def _recipients(db, p):
    ids = {p.created_by}
    if p.approved_by:
        ids.add(p.approved_by)
    if p.status == "proposed":
        ids |= {u.id for u in db.query(models.User).filter_by(org_id=p.org_id, role="admin").all()}
    return db.query(models.ChannelLink).filter(models.ChannelLink.user_id.in_(ids), models.ChannelLink.org_id == p.org_id).all()


def _terminal_text(db, p):
    out = [f"Plan #{p.id} {p.title}: {p.status.upper()}"]
    fix = (p.tf or {}).get("permission_fix")
    if fix:  # friendly fix instead of the raw AccessDenied
        return "\n".join(out + [permissions.chat_text(fix)])
    j = db.query(models.Job).filter_by(plan_id=p.id).order_by(models.Job.id.desc()).first()
    if j:
        out += [f"{'PASS' if v.get('verified') else 'FAIL'} {v['type']}: {v['detail'][:160]}" for v in (j.verification or [])[:6]]
        errs = [l["msg"] for l in (j.log or []) if l.get("level") == "error"]
        if errs and p.status in ("failed", "partial"):
            out.append("Last error: " + errs[-1][:200])
    out.append("Full log: Dora web app > Plans.")
    return "\n".join(out)


def deliver(db, p):
    for link in _recipients(db, p):
        user = db.get(models.User, link.user_id)
        text = format_plan(p, _can_approve_here(db, user, p)) if p.status == "proposed" else _terminal_text(db, p)
        try:
            send(link.channel, (link.meta or {}).get("target"), text)
        except Exception as e:
            print(f"[notify] {link.channel} to user {link.user_id} failed: {e}", flush=True)


def notify_once():
    db = SessionLocal()
    try:
        P = models.Plan
        cand = db.query(P).filter(P.status.in_(NOTIFY), or_(P.notify_status.is_(None), P.notify_status != P.status),
                                  P.created > now() - timedelta(days=7)).order_by(P.id).limit(20).all()
        for p in cand:
            r = db.execute(update(P).where(P.id == p.id, or_(P.notify_status.is_(None), P.notify_status != p.status))
                           .values(notify_status=p.status))  # claim first: at most once across workers
            db.commit()
            if r.rowcount == 1:
                db.refresh(p)
                deliver(db, p)
    finally:
        db.close()


def notify_loop(stop):
    while not stop.wait(5):
        try:
            notify_once()
        except Exception as e:
            print(f"[notify] error: {e}", flush=True)
