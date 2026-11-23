import json
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from . import channels, models
from .chanutil import hash_code, new_code, verify_slack, verify_telegram, verify_whatsapp
from .config import settings
from .db import get_db
from .models import now
from .security import current_user, require_admin

router = APIRouter(prefix="/api/channels")


def _need(name):
    if not channels.configured()[name]:
        raise HTTPException(404, f"{name} is not configured")


# ---------- webhooks (authenticated by provider signatures, not JWT) ----------
@router.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    _need("telegram")
    if not verify_telegram(settings.telegram_webhook_secret, request.headers.get("x-telegram-bot-api-secret-token")):
        raise HTTPException(401, "bad secret")
    upd = await request.json()
    m = upd.get("message") or {}
    if (m.get("chat") or {}).get("type") == "private" and m.get("text") and m.get("from"):
        await run_in_threadpool(channels.enqueue, "telegram", str(m["from"]["id"]), f"telegram:{upd.get('update_id')}",
                                m["text"], {"target": str(m["chat"]["id"])})
    return {"ok": True}


@router.post("/slack/events")
async def slack_events(request: Request):
    _need("slack")
    body = await request.body()
    if not verify_slack(settings.slack_signing_secret, request.headers.get("x-slack-request-timestamp", ""),
                        body, request.headers.get("x-slack-signature")):
        raise HTTPException(401, "bad signature")
    d = json.loads(body)
    if d.get("type") == "url_verification":
        return {"challenge": d.get("challenge")}
    ev = d.get("event") or {}
    # DMs only: replying with infrastructure details in shared channels would leak them
    if (d.get("type") == "event_callback" and ev.get("type") == "message" and ev.get("channel_type") == "im"
            and not ev.get("bot_id") and not ev.get("subtype") and ev.get("text") and ev.get("user")):
        await run_in_threadpool(channels.enqueue, "slack", f"{d.get('team_id')}:{ev['user']}",
                                f"slack:{d.get('event_id')}", ev["text"], {"target": ev["channel"]})
    return {"ok": True}


@router.get("/whatsapp/webhook")
async def whatsapp_verify(request: Request):
    _need("whatsapp")
    q = request.query_params
    if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == settings.whatsapp_verify_token:
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403, "verification failed")


@router.post("/whatsapp/webhook")
async def whatsapp_webhook(request: Request):
    _need("whatsapp")
    body = await request.body()
    if not verify_whatsapp(settings.whatsapp_app_secret, body, request.headers.get("x-hub-signature-256")):
        raise HTTPException(401, "bad signature")
    for entry in json.loads(body).get("entry", []):
        for ch in entry.get("changes", []):
            for msg in (ch.get("value") or {}).get("messages", []) or []:
                if msg.get("type") == "text" and msg.get("from"):
                    await run_in_threadpool(channels.enqueue, "whatsapp", msg["from"], f"whatsapp:{msg.get('id')}",
                                            msg["text"]["body"], {"target": msg["from"]})
    return {"ok": True}


# ---------- management (JWT) ----------
@router.get("")
def overview(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    org = db.get(models.Org, u.org_id)
    links = db.query(models.ChannelLink).filter_by(user_id=u.id).all()
    return {"configured": channels.configured(), "chat_approvals": org.chat_approvals,
            "telegram_bot": settings.telegram_bot_username,
            "links": [{"id": l.id, "channel": l.channel, "created": l.created.isoformat()} for l in links]}


@router.post("/link-code")
def link_code(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    code = new_code()
    db.add(models.ChannelLinkCode(user_id=u.id, code_hash=hash_code(code), expires=now() + timedelta(minutes=10)))
    models.audit(db, u.org_id, u.id, "channel.link_code_created")
    db.commit()
    return {"code": code, "expires_minutes": 10}


@router.delete("/links/{lid}")
def unlink(lid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    l = db.get(models.ChannelLink, lid)
    if not l or l.org_id != u.org_id or (l.user_id != u.id and u.role != "admin"):
        raise HTTPException(404, "not found")
    models.audit(db, u.org_id, u.id, "channel.unlinked", channel=l.channel, link_user=l.user_id)
    db.delete(l)
    db.commit()
    return {"ok": True}


class SettingsIn(BaseModel):
    chat_approvals: bool


@router.put("/settings")
def settings_put(b: SettingsIn, u: models.User = Depends(require_admin), db: Session = Depends(get_db)):
    org = db.get(models.Org, u.org_id)
    org.chat_approvals = b.chat_approvals
    models.audit(db, u.org_id, u.id, "org.chat_approvals", enabled=b.chat_approvals)
    db.commit()
    return {"chat_approvals": org.chat_approvals}
