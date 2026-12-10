"""Curated knowledge, with private drafts and immutable revisions."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from . import contexts, models, secretscan
from .db import get_db
from .memwindow import like_pattern
from .security import current_user

router = APIRouter(prefix="/api/knowledge")
Item = models.KnowledgeItem
Revision = models.KnowledgeRevision
TRANSITIONS = {"draft": {"in_review", "archived"}, "in_review": {"draft", "published", "archived"},
               "published": {"archived"}, "archived": {"draft"}}


class RevisionInput(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]
    kind: Literal["Document", "Code", "Architecture", "Runbook", "Template", "Knowledge", "Standard", "Research",
                  "Decision"] = "Document"
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20000)]


class CreateInput(RevisionInput):
    workspace_id: int | None = Field(default=None, gt=0)


class EditInput(RevisionInput):
    expected_revision: int = Field(gt=0)


class TransitionInput(BaseModel):
    expected_revision: int = Field(gt=0)
    expected_status: Literal["draft", "in_review", "published", "archived"]
    status: Literal["draft", "in_review", "published", "archived"]


def _scope(db, user, workspace_id, *, write=False):
    if workspace_id is not None:
        contexts.workspace(db, user, workspace_id, org=user.org_id)
    access = contexts.require(db, user, "manage_files" if write else "view", org=user.org_id, workspace_id=workspace_id)
    if write and workspace_id is not None and access["role"] == "viewer":
        raise HTTPException(403, "Viewers cannot contribute library items")


def _item(db, user, ident, *, write=False):
    stmt = select(Item).filter_by(id=ident, org_id=user.org_id)
    item = db.scalar(stmt.with_for_update() if write else stmt)
    if (item is None or (item.owner_id != user.id and (
        item.workspace_id is None or item.status != "published" or write
    ))):
        raise HTTPException(404, "Library item is unavailable")
    _scope(db, user, item.workspace_id, write=write)
    return item


def _summary(item, rev, user):
    return {"id": item.id, "title": rev.title, "kind": rev.kind, "status": item.status, "revision": rev.revision,
            "workspace_id": item.workspace_id, "can_edit": item.owner_id == user.id}


def _create_revision(db, item, body, user):
    if secretscan.scan(body.title) or secretscan.scan(body.content):
        raise HTTPException(422, "Remove secrets from the library item")
    rev = Revision(item_id=item.id, revision=item.revision, author_id=user.id,
                   title=body.title, kind=body.kind, content=body.content)
    db.add(rev)
    return rev


def _audit(db, item, user, event):
    models.audit(db, user.org_id, user.id, "knowledge." + event, item_id=item.id, revision=item.revision,
                 workspace_id=item.workspace_id, status=item.status)


@router.get("")
def items(workspace_id: int | None = Query(default=None, gt=0), q: str = Query(default="", max_length=100),
          offset: int = Query(default=0, ge=0, le=10000),
          user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _scope(db, user, workspace_id)
    stmt = select(Item, Revision).join(Revision, and_(Revision.item_id == Item.id, Revision.revision == Item.revision))
    stmt = stmt.where(Item.org_id == user.org_id, Item.workspace_id == workspace_id)
    if workspace_id is None:
        stmt = stmt.where(Item.owner_id == user.id)
    else:
        stmt = stmt.where(or_(Item.owner_id == user.id, Item.status == "published"))
    if q.strip():
        pattern = like_pattern(q.strip())
        stmt = stmt.where(or_(Revision.title.ilike(pattern, escape="\\"), Revision.content.ilike(pattern, escape="\\")))
    rows = db.execute(stmt.order_by(Item.id.desc()).offset(offset).limit(51)).all()
    return {"items": [_summary(item, rev, user) for item, rev in rows[:50]],
            "next_offset": offset + 50 if len(rows) > 50 else None}


@router.post("", status_code=201)
def create(body: CreateInput, user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _scope(db, user, body.workspace_id, write=True)
    item = Item(org_id=user.org_id, workspace_id=body.workspace_id, owner_id=user.id)
    db.add(item)
    db.flush()
    rev = _create_revision(db, item, body, user)
    _audit(db, item, user, "created")
    db.commit()
    return _summary(item, rev, user)


@router.get("/{ident}")
def detail(ident: int, revision: int | None = Query(default=None, gt=0),
           user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    item = _item(db, user, ident)
    requested = revision or item.revision
    if requested != item.revision and item.owner_id != user.id:
        raise HTTPException(404, "Library revision is unavailable")
    rev = db.get(Revision, (item.id, requested))
    if rev is None:
        raise HTTPException(404, "Library revision is unavailable")
    return {**_summary(item, rev, user), "current_revision": item.revision, "content": rev.content}


@router.post("/{ident}/revisions")
def edit(ident: int, body: EditInput, user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    item = _item(db, user, ident, write=True)
    if item.revision != body.expected_revision or item.status != "draft":
        raise HTTPException(409, "Refresh the item and return it to draft before editing")
    item.revision += 1
    rev = _create_revision(db, item, body, user)
    _audit(db, item, user, "revised")
    db.commit()
    return _summary(item, rev, user)


@router.put("/{ident}/status")
def transition(ident: int, body: TransitionInput, user: models.User = Depends(current_user),
               db: Session = Depends(get_db)):
    item = _item(db, user, ident, write=True)
    if (item.revision != body.expected_revision or item.status != body.expected_status
            or body.status not in TRANSITIONS[item.status]):
        raise HTTPException(409, "This transition is unavailable. Refresh the library item.")
    item.status = body.status
    rev = db.get(Revision, (item.id, item.revision))
    _audit(db, item, user, "status_changed")
    db.commit()
    return _summary(item, rev, user)
