"""Read-only operations feed that retains separate job and automation records."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, literal, or_, select, union_all
from sqlalchemy.orm import Session

from . import bindings, contexts, models
from .db import get_db
from .security import current_user

router = APIRouter(prefix="/api/operations")
PAGE_SIZE = 25


@router.get("/executions")
def executions(workspace_id: int | None = Query(default=None, gt=0),
               kind: Literal["all", "job", "automation"] = "all",
               status: str = Query(default="", max_length=24),
               page: int = Query(default=1, ge=1, le=1000),
               user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    contexts.require(db, user, "view", org=user.org_id, workspace_id=workspace_id)
    visible = {workspace.id for workspace in db.scalars(select(models.Workspace).filter_by(org_id=user.org_id))
               if contexts.can_see_workspace(db, user, workspace)}
    if workspace_id is not None and workspace_id not in visible:
        raise HTTPException(404, "Workspace is unavailable")
    accounts = [a.id for a in bindings.usable_accounts(db, user, workspace_id)
                if a.workspace_id is None or a.workspace_id in visible]

    job, plan, chat, run, auto = models.Job, models.Plan, models.Conversation, models.AutomationRun, models.Automation
    jobs = (
        select(literal("job").label("kind"), job.id.label("id"), job.status.label("status"), plan.title.label("title"),
               func.coalesce(job.started, plan.created).label("time"), job.finished.label("finished"),
               job.attempts.label("attempts"), plan.id.label("parent_id"))
        .join(plan, job.plan_id == plan.id)
        .outerjoin(chat, (chat.id == plan.conversation_id) & (chat.org_id == plan.org_id))
        .where(plan.org_id == user.org_id, plan.account_id.in_(accounts))
    )
    runs = (
        select(literal("automation").label("kind"), run.id, run.status, auto.name.label("title"),
               func.coalesce(run.started, run.created).label("time"), run.finished,
               run.attempts, auto.id.label("parent_id"))
        .join(auto, (auto.id == run.automation_id) & (auto.org_id == run.org_id))
        .where(run.org_id == user.org_id, run.account_id.in_(accounts))
    )
    if workspace_id is not None:
        jobs = jobs.where(chat.workspace_id == workspace_id)
        runs = runs.where(run.workspace_id == workspace_id)
    else:
        jobs = jobs.where(or_(plan.conversation_id.is_(None), chat.id.is_not(None) & or_(
            chat.workspace_id.is_(None), chat.workspace_id.in_(visible),
        )))
        runs = runs.where(or_(run.workspace_id.is_(None), run.workspace_id.in_(visible)))
    source = (union_all(jobs, runs) if kind == "all" else jobs if kind == "job" else runs).subquery()
    stmt = select(source)
    if status:
        stmt = stmt.where(source.c.status == status)
    rows = db.execute(stmt.order_by(source.c.time.desc(), source.c.kind, source.c.id.desc())
                      .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1)).mappings().all()
    visible_rows = []
    for row in rows[:PAGE_SIZE]:
        if row["kind"] == "job" and not contexts.can_see_plan(db, user, db.get(plan, row["parent_id"])):
            continue
        visible_rows.append(dict(row))
    return {"items": visible_rows, "has_more": len(rows) > PAGE_SIZE}
