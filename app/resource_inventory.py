"""Read-only inventory of resources Dora recorded during infrastructure work."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import bindings, contexts, models, secretscan
from .db import get_db
from .memwindow import like_pattern
from .security import current_user

router = APIRouter(prefix="/api/resource-inventory")
Resource = models.Resource
Conversation = models.Conversation
PAGE_SIZE = 30


def _scope(db, user, workspace_id):
    contexts.require(db, user, "view", org=user.org_id, workspace_id=workspace_id)
    visible = {workspace.id for workspace in db.scalars(select(models.Workspace).filter_by(org_id=user.org_id))
               if contexts.can_see_workspace(db, user, workspace)}
    if workspace_id is not None and workspace_id not in visible:
        raise HTTPException(404, "Workspace is unavailable")
    accounts = {account.id: account for account in bindings.usable_accounts(db, user, workspace_id)
                if account.workspace_id is None or account.workspace_id in visible}
    stmt = select(Resource, Conversation).outerjoin(
        Conversation, (Conversation.id == Resource.conversation_id) & (Conversation.org_id == Resource.org_id)
    )
    stmt = stmt.where(Resource.org_id == user.org_id, Resource.account_id.in_(accounts))
    if workspace_id is not None:
        scoped_accounts = [account.id for account in accounts.values() if account.workspace_id == workspace_id]
        stmt = stmt.where(or_(Conversation.workspace_id == workspace_id,
                              (Resource.conversation_id.is_(None) & Resource.account_id.in_(scoped_accounts))))
    else:
        stmt = stmt.where(or_(Resource.conversation_id.is_(None),
                              (Conversation.id.is_not(None) & or_(Conversation.workspace_id.is_(None),
                                                                   Conversation.workspace_id.in_(visible)))))
    return stmt, accounts


def _row(resource, conversation, account, user):
    identifier = resource.identifier or ""
    return {
        "id": resource.id, "name": resource.name, "type": resource.type, "identifier": (
            identifier if not secretscan.scan(identifier) else ""
        ), "account_id": account.id, "account_name": account.name,
        "provider": resource.provider, "region": resource.region,
        "workspace_id": conversation.workspace_id if conversation else account.workspace_id,
        "recorded_at": models.as_utc(resource.created).isoformat(),
        "conversation_id": conversation.id if conversation and conversation.user_id == user.id else None,
        "source": "Dora deployment records",
    }


@router.get("")
def resources(workspace_id: int | None = Query(default=None, gt=0),
              provider: str = Query(default="", max_length=20), account_id: int | None = Query(default=None, gt=0),
              region: str = Query(default="", max_length=40), kind: str = Query(default="", max_length=100),
              q: str = Query(default="", max_length=100), page: int = Query(default=1, ge=1, le=1000),
              user: models.User = Depends(current_user), db: Session = Depends(get_db),
              sort: Literal["newest", "oldest", "name", "type"] = "newest"):
    stmt, accounts = _scope(db, user, workspace_id)
    for field, value in ((Resource.provider, provider), (Resource.account_id, account_id),
                         (Resource.region, region), (Resource.type, kind)):
        if value:
            stmt = stmt.where(field == value)
    if q.strip():
        pattern = like_pattern(q.strip())
        stmt = stmt.where(or_(*(field.ilike(pattern, escape="\\") for field in
                               (Resource.name, Resource.identifier, Resource.type))))
    order = {
        "newest": (Resource.created.desc(), Resource.id.desc()),
        "oldest": (Resource.created.asc(), Resource.id.asc()),
        "name": (Resource.name.asc(), Resource.id.asc()),
        "type": (Resource.type.asc(), Resource.name.asc(), Resource.id.asc()),
    }
    records = db.execute(stmt.order_by(*order[sort]).offset((page - 1) * PAGE_SIZE)
                         .limit(PAGE_SIZE + 1)).all()
    return {"items": [_row(row, chat, accounts[row.account_id], user) for row, chat in records[:PAGE_SIZE]],
            "has_more": len(records) > PAGE_SIZE,
            "accounts": [{"id": account.id, "name": account.name} for account in accounts.values()]}


@router.get("/{ident}")
def detail(ident: int, user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    stmt, accounts = _scope(db, user, None)
    found = db.execute(stmt.where(Resource.id == ident)).one_or_none()
    if not found:
        raise HTTPException(404, "Resource is unavailable")
    row, chat = found
    return _row(row, chat, accounts[row.account_id], user)
