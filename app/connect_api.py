"""Connected cloud accounts and cloud chat worlds (spec PART 3-10)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import (ai_providers, bindings, catalogs, cloud_chat, connections, contexts, memory, models, secretscan, terms)
from .db import get_db
from .security import current_user

router = APIRouter(prefix="/api")
LABELS = connections.LABELS


def _account(db, user, aid: int) -> models.CloudAccount:
    a = db.get(models.CloudAccount, aid)
    if not a or a.org_id != user.org_id:
        raise HTTPException(404, {"code": "connection_not_found", "message": "That connection was not found."})
    return a


def _world_conv(db, user, cid: int) -> models.Conversation:
    # The context is part of the identity of a chat: a chat from another organization is never readable here.
    c = db.get(models.Conversation, cid)
    if not c or c.user_id != user.id or c.org_id != user.org_id or c.provider is None:
        raise HTTPException(404, {"code": "chat_not_found", "message": "That cloud chat was not found."})
    if c.workspace_id is not None:
        contexts.workspace(db, user, c.workspace_id, org=user.org_id)
    return c


# ---------------------------------------------------------------- catalogs and cards

@router.get("/ai/status")
def ai_status():
    return ai_providers.status()


@router.get("/catalogs/{provider}")
def catalog(provider: str):
    try:
        return catalogs.catalog(provider)
    except ValueError:
        raise HTTPException(404, {"code": "unknown_provider", "message": "Choose AWS, Google Cloud or Azure."})


@router.get("/connected-clouds")
def connected_clouds(workspace_id: int | None = None, u: models.User = Depends(current_user),
                     db: Session = Depends(get_db)):
    if workspace_id:
        contexts.workspace(db, u, workspace_id, org=u.org_id)
    rows = db.query(models.CloudAccount).filter_by(org_id=u.org_id, status="active").order_by(models.CloudAccount.id).all()
    cards = []
    for provider in ("aws", "gcp", "azure"):
        mine = [a for a in rows if a.provider == provider and (a.shared or a.owner_user_id in (None, u.id))]
        if workspace_id is not None:
            mine = [a for a in mine if a.workspace_id in (None, workspace_id)]
        states = [connections.state_of(a) for a in mine]
        if any(s == "connected" for s in states):
            status = "connected"
        elif any(s in ("connecting", "pending_verification") for s in states):
            status = "connecting"
        elif any(s == "needs_attention" for s in states):
            status = "needs_attention"
        elif any(s == "disconnected" for s in states):
            status = "disconnected"
        elif any(s == "revoked" for s in states):
            status = "revoked"
        else:
            status = "not_connected"
        cards.append({"provider": provider, "label": LABELS[provider], "status": status,
                      "account_word": catalogs.PROVIDER_INFO[provider]["scope_word"],
                      "connections": [connections._public_account(a) for a in mine if not (a.scope or {}).get("group_only")],
                      "groups": [connections._public_account(a) for a in mine if (a.scope or {}).get("group_only")],
                      "description": {"aws": "Connect an Amazon Web Services account.",
                                      "gcp": "Connect a Google Cloud project or organization.",
                                      "azure": "Connect a Microsoft Azure subscription or tenant."}[provider],
                      "allowed": contexts.provider_allowed(db, u.org_id, provider)})
    return {"cards": cards, "role": contexts.role_of(db, u), "policies": contexts.policies(db, u.org_id)}


# ---------------------------------------------------------------- create / verify

class ConnectionIn(BaseModel):
    provider: str
    method: str = "fast"
    name: str = Field(min_length=1, max_length=100)
    permissions: list[str] = Field(default_factory=list)
    region: str = ""
    scope: dict = Field(default_factory=dict)
    values: dict = Field(default_factory=dict)
    workspace_id: int | None = None
    accept_terms: bool = False


@router.post("/connections")
def create_connection(b: ConnectionIn, request: Request, u: models.User = Depends(current_user),
                      db: Session = Depends(get_db)):
    if b.workspace_id:
        contexts.workspace(db, u, b.workspace_id, org=u.org_id)
    scope = dict(b.scope or {})
    if b.workspace_id:
        scope["workspace_id"] = b.workspace_id
    try:
        a = connections.create(db, u, provider=b.provider, method=b.method, name=b.name,
                               permissions=b.permissions, region=b.region, scope=scope, values=b.values,
                               request=request, accept_terms=b.accept_terms)
    except connections.ConnectionError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.message})
    return {"connection": connections._public_account(a), "setup": connections.setup_payload(a)}


class SetupIn(BaseModel):
    values: dict = Field(default_factory=dict)
    accept_terms: bool = False


@router.post("/connections/{aid}/setup")
def refresh_setup(aid: int, b: SetupIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _account(db, u, aid)
    contexts.require(db, u, "connect_cloud", org=a.org_id, workspace_id=a.workspace_id)
    if not connections._owner_allowed(db, u, a):
        raise HTTPException(404, {"code": "connection_not_found", "message": "That connection was not found."})
    meta = dict(a.connection_meta or {})
    for k, v in (b.values or {}).items():
        if k in ("project_id", "scope_type", "scope_id", "service_account", "project_number", "role_arn",
                 "management_account_id", "accounts") and v:
            meta[k] = v
            if k == "project_id":
                a.scope = {**(a.scope or {}), "project_id": str(v)}
            if k in ("scope_type", "scope_id"):
                a.scope = {**(a.scope or {}), k: str(v)}
            if k == "accounts":
                a.scope = {**(a.scope or {}), "accounts": [x.strip() for x in str(v).split(",") if x.strip()]}
    a.connection_meta = meta
    if b.values.get("region"):
        a.region = str(b.values["region"])[:40]
    db.commit()
    return {"setup": connections.setup_payload(a)}


@router.post("/connections/{aid}/verify")
def verify_connection(aid: int, b: SetupIn, request: Request, u: models.User = Depends(current_user),
                      db: Session = Depends(get_db)):
    a = _account(db, u, aid)
    try:
        out = connections.verify(db, u, a, b.values, request)
    except connections.ConnectionError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.message})
    db.refresh(a)
    return {"connection": out, "setup": connections.setup_payload(a)}


@router.get("/connections/{aid}")
def connection_detail(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _account(db, u, aid)
    if not connections._owner_allowed(db, u, a):
        raise HTTPException(404, {"code": "connection_not_found", "message": "That connection was not found."})
    return {"connection": connections._public_account(a), "setup": connections.setup_payload(a),
            "permission_summary": a.permission_meta or catalogs.summary(a.provider, a.permissions or []),
            "cloud_side_cleanup": connections._cleanup_hint(a) if connections.state_of(a) == "revoked" else None}


@router.get("/connections/{aid}/template", response_class=PlainTextResponse)
def connection_template(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _account(db, u, aid)
    if not connections._owner_allowed(db, u, a):
        raise HTTPException(404, {"code": "connection_not_found", "message": "That connection was not found."})
    setup = connections.setup_payload(a)
    if not setup.get("template"):
        raise HTTPException(404, {"code": "no_template", "message": "This connection method has no downloadable template."})
    ext = "json" if setup.get("template_format") == "json" else "yaml"
    return PlainTextResponse(setup["template"], media_type="application/yaml" if ext == "yaml" else "application/json",
                             headers={"Content-Disposition": f'attachment; filename="dora-{a.provider}-{a.id}.{ext}"'})


@router.post("/connections/{aid}/disconnect")
def disconnect(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _account(db, u, aid)
    try:
        return connections.disconnect(db, u, a)
    except contexts.ContextError as e:
        raise HTTPException(e.status_code, e.detail)


@router.post("/connections/{aid}/revoke")
def revoke(aid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    a = _account(db, u, aid)
    try:
        return connections.revoke(db, u, a)
    except contexts.ContextError as e:
        raise HTTPException(e.status_code, e.detail)


# ---------------------------------------------------------------- worlds

@router.get("/worlds")
def worlds(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    out = []
    for provider in ("aws", "gcp", "azure"):
        acc = [a for a in bindings.usable_accounts(db, u) if a.provider == provider]
        chats = db.query(models.Conversation).filter_by(user_id=u.id, org_id=u.org_id, provider=provider).count()
        out.append({"provider": provider, "label": LABELS[provider], "connected": bool(acc),
                    "accounts": [{"id": a.id, "name": a.name, "identifier": a.provider_account_id,
                                  "region": a.region} for a in acc], "chats": chats,
                    "status": "connected" if acc else "not_connected"})
    return {"worlds": out, "active_context": {"org_id": u.org_id}}


class WorldChatIn(BaseModel):
    account_id: int | None = None
    workspace_id: int | None = None
    title: str | None = Field(default=None, max_length=200)


@router.post("/worlds/{provider}/chats")
def new_world_chat(provider: str, b: WorldChatIn, u: models.User = Depends(current_user),
                   db: Session = Depends(get_db)):
    if provider not in LABELS:
        raise HTTPException(404, {"code": "unknown_provider", "message": "Choose AWS, Google Cloud or Azure."})
    acc = None
    if b.account_id:
        acc = bindings.get_account(db, u, b.account_id)
        if not acc or acc.provider != provider:
            raise HTTPException(404, {"code": "account_not_usable", "message": "That account is not usable for this world."})
        if not bindings.in_workspace(acc, b.workspace_id):
            raise HTTPException(403, {"code": "account_not_in_workspace",
                                      "message": "That cloud account belongs to a different workspace."})
    else:
        pool = [a for a in bindings.scoped_accounts(db, u, b.workspace_id) if a.provider == provider]
        if b.workspace_id and not pool:
            raise HTTPException(409, {"code": "no_connection_in_workspace",
                                      "message": f"No verified {LABELS[provider]} connection is available in that workspace."})
        acc = pool[0] if pool else None
    if not acc:
        raise HTTPException(409, {"code": "no_connection",
                                  "message": f"Connect {LABELS[provider]} first, then start a chat in this world."})
    ws = None
    if b.workspace_id:
        ws = contexts.workspace(db, u, b.workspace_id, org=u.org_id)
        if not contexts.allows(db, u, "chat", org=u.org_id, workspace_id=ws.id):
            raise HTTPException(403, {"code": "workspace_forbidden", "message": "You cannot chat in that workspace."})
    elif contexts.policies(db, u.org_id)["require_workspace_for_cloud_chat"]:
        raise HTTPException(422, {"code": "workspace_required",
                                  "message": "This organization requires a workspace for cloud chats."})
    c = models.Conversation(org_id=u.org_id, user_id=u.id, provider=provider, account_id=acc.id,
                            region=acc.region, workspace_id=ws.id if ws else None, title=b.title,
                            updated=models.now())
    db.add(c)
    db.flush()
    models.audit(db, u.org_id, u.id, "cloud.chat.created", conversation_id=c.id, provider=provider,
                 account_id=acc.id, workspace_id=c.workspace_id)
    db.commit()
    return _chat_row(db, u, c)


def _chat_row(db, u, c) -> dict:
    return {"id": c.id, "title": c.title or "New chat", "provider": c.provider, "account_id": c.account_id,
            "workspace_id": c.workspace_id, "created": c.created.isoformat() if c.created else None,
            "updated": (c.updated or c.created).isoformat() if (c.updated or c.created) else None,
            "pinned": bool(c.pinned), "context": cloud_chat.world(db, u, c)}


@router.get("/worlds/{provider}/chats")
def world_chats(provider: str, workspace_id: int | None = None, q: str = "", u: models.User = Depends(current_user),
                db: Session = Depends(get_db)):
    if provider not in LABELS:
        raise HTTPException(404, {"code": "unknown_provider", "message": "Choose a cloud provider."})
    qry = (db.query(models.Conversation)
           .filter_by(user_id=u.id, org_id=u.org_id, provider=provider, archived=False))
    if workspace_id:
        qry = qry.filter(models.Conversation.workspace_id == workspace_id)
    if q.strip():
        qry = qry.filter(models.Conversation.title.ilike(f"%{q.strip()[:100]}%"))
    rows = qry.order_by(models.Conversation.updated.desc(), models.Conversation.id.desc()).limit(100).all()
    return {"provider": provider, "label": LABELS[provider], "chats": [_chat_row(db, u, c) for c in rows]}


@router.get("/worlds/chats/{cid}")
def world_chat_get(cid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    c = _world_conv(db, u, cid)
    rows = (db.query(models.Message).filter_by(conversation_id=c.id).order_by(models.Message.id.desc()).limit(100).all())
    rows = list(reversed(rows))
    plan_ids = {pid for m in rows for pid in ((m.meta or {}).get("plan_ids") or [])}
    plans = {}
    for pid in plan_ids:
        p = db.get(models.Plan, pid)
        if p and p.org_id == u.org_id:
            from .api import _plan
            plans[pid] = _plan(p)
    return {**_chat_row(db, u, c), "messages": [{"id": m.id, "role": m.role, "content": m.content,
                                                "created": m.created.isoformat() if m.created else None,
                                                "plan_ids": (m.meta or {}).get("plan_ids") or []} for m in rows],
            "plans": plans}


class SendIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    attachment_ids: list[int] = Field(default_factory=list)


@router.post("/worlds/chats/{cid}/send")
def world_chat_send(cid: int, b: SendIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    c = _world_conv(db, u, cid)
    if c.workspace_id:
        contexts.require(db, u, "chat", org=u.org_id, workspace_id=c.workspace_id)
        acc = db.get(models.CloudAccount, c.account_id) if c.account_id else None
        if acc and not bindings.in_workspace(acc, c.workspace_id):
            raise HTTPException(409, {"code": "account_not_in_workspace",
                                      "message": "This chat's cloud account is not part of its workspace any more. "
                                                 "Switch the account to continue."})
    atts = []
    for aid in b.attachment_ids[:10]:
        a = db.get(models.Attachment, aid)
        if a and a.user_id == u.id and a.org_id == u.org_id:
            a.conversation_id, a.workspace_id = c.id, c.workspace_id
            atts.append(a)
    db.commit()
    try:
        out = cloud_chat.send(db, u, c, b.text, atts)
    except cloud_chat.ChatError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.message})
    return {**_chat_row(db, u, c), **out}


class SwitchIn(BaseModel):
    account_id: int | None = None
    workspace_id: int | None = None
    region: str | None = None


@router.post("/worlds/chats/{cid}/switch")
def world_switch(cid: int, b: SwitchIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """Explicit context switch. The destination account is shown before the operation and never changed silently.

    A chat's account and workspace must stay consistent: the chat can only move to a workspace that the account
    (old or new) belongs to. The switch is refused with a clear message instead of leaving a half-bound chat.
    """
    c = _world_conv(db, u, cid)
    target_ws = b.workspace_id if b.workspace_id is not None else c.workspace_id
    ws = None
    if b.workspace_id is not None:
        ws = contexts.workspace(db, u, b.workspace_id, org=u.org_id) if b.workspace_id else None
        target_ws = ws.id if ws else None
        if ws and not contexts.allows(db, u, "chat", org=u.org_id, workspace_id=ws.id):
            raise HTTPException(403, {"code": "workspace_forbidden", "message": "You cannot chat in that workspace."})
    acc = None
    if b.account_id:
        acc = bindings.get_account(db, u, b.account_id)
        if not acc or acc.provider != c.provider:
            raise HTTPException(422, {"code": "wrong_provider",
                                      "message": f"This chat is in the {c.provider.upper()} world; choose a "
                                                 f"{c.provider.upper()} account."})
    elif c.account_id:
        acc = db.get(models.CloudAccount, c.account_id)
    if acc is not None and not bindings.in_workspace(acc, target_ws):
        raise HTTPException(409, {"code": "account_not_in_workspace",
                                  "message": "That cloud account belongs to a different workspace. "
                                             "Choose an account from the target workspace before moving this chat."})
    if ws is not None or b.workspace_id == 0:
        c.workspace_id = target_ws
    if b.account_id or b.region:
        try:
            bindings.switch(db, u, c, account_id=acc.id if acc else None, region=b.region)
        except bindings.BindingError as e:
            raise HTTPException(422, {"code": "binding_error", "message": str(e)})
    if b.workspace_id is not None or b.account_id or b.region:
        models.audit(db, u.org_id, u.id, "cloud.context_switched", conversation_id=c.id,
                     account_id=c.account_id, workspace_id=c.workspace_id)
        db.commit()
    return _chat_row(db, u, c)


@router.get("/worlds/chats/{cid}/context")
def world_context(cid: int, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    c = _world_conv(db, u, cid)
    acc = db.get(models.CloudAccount, c.account_id) if c.account_id else None
    return {**cloud_chat.world(db, u, c),
            "accounts": [{"id": a.id, "name": a.name, "region": a.region, "identifier": a.provider_account_id}
                         for a in bindings.usable_accounts(db, u, c.workspace_id) if a.provider == c.provider],
            "permission_summary": acc.permission_summary if acc else "",
            "permissions": (acc.permission_meta or {}) if acc else None}
