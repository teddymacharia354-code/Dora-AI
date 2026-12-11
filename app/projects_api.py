"""Engineering projects without changes to Terraform state or existing project APIs."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import contexts, models, secretscan
from .db import get_db
from .memwindow import like_pattern
from .security import current_user

router = APIRouter(prefix="/api/engineering-projects")
Project = models.EngineeringProject
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Kind = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class ProjectFields(BaseModel):
    name: Name
    description: str = Field(default="", max_length=1000)
    kind: Kind = "Other"


class CreateProject(ProjectFields):
    workspace_id: int | None = Field(default=None, gt=0)


class EditProject(ProjectFields):
    archived: bool


def _scope(db, user, workspace_id, *, write=False):
    if workspace_id is not None:
        contexts.workspace(db, user, workspace_id, org=user.org_id)
    access = contexts.require(db, user, "manage_files" if write else "view", org=user.org_id, workspace_id=workspace_id)
    if write and (access["role"] == "viewer" or (
        workspace_id is not None and contexts.workspace_role(db, user, workspace_id) == "viewer"
    )):
        raise HTTPException(403, "Viewers cannot change engineering projects")


def _read(db, user, project_id, *, write=False):
    project = db.get(Project, project_id)
    if (project is None or project.org_id != user.org_id
            or (project.workspace_id is None and project.owner_id != user.id)):
        raise HTTPException(404, "Project is unavailable")
    _scope(db, user, project.workspace_id, write=write)
    return project


def _display(project):
    return {"id": project.id, "workspace_id": project.workspace_id, "name": project.name,
            "description": project.description, "kind": project.kind, "archived": project.archived,
            "updated_at": models.as_utc(project.updated_at).isoformat()}


def _values(body):
    if any(secretscan.scan(value) for value in (body.name, body.description, body.kind)):
        raise HTTPException(422, "Remove secrets from the project metadata")
    return {"name": body.name, "description": body.description.strip(), "kind": body.kind}


@router.get("")
def projects(workspace_id: int | None = Query(default=None, gt=0), archived: bool = False,
             q: str = Query(default="", max_length=100), offset: int = Query(default=0, ge=0, le=10000),
             user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _scope(db, user, workspace_id)
    stmt = select(Project).filter_by(org_id=user.org_id, workspace_id=workspace_id, archived=archived)
    if workspace_id is None:
        stmt = stmt.filter_by(owner_id=user.id)
    if q.strip():
        stmt = stmt.where(Project.name.ilike(like_pattern(q.strip()), escape="\\"))
    rows = db.scalars(stmt.order_by(Project.updated_at.desc(), Project.id.desc()).offset(offset).limit(51)).all()
    return {"items": [_display(row) for row in rows[:50]], "next_offset": offset + 50 if len(rows) > 50 else None}


@router.post("", status_code=201)
def create(body: CreateProject, user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    _scope(db, user, body.workspace_id, write=True)
    project = Project(org_id=user.org_id, workspace_id=body.workspace_id, owner_id=user.id, **_values(body))
    db.add(project)
    db.flush()
    models.audit(db, user.org_id, user.id, "engineering_project.created", project_id=project.id,
                 workspace_id=body.workspace_id)
    db.commit()
    return _display(project)


@router.get("/{project_id}")
def detail(project_id: int, user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    return _display(_read(db, user, project_id))


@router.put("/{project_id}")
def update(project_id: int, body: EditProject, user: models.User = Depends(current_user),
           db: Session = Depends(get_db)):
    project = _read(db, user, project_id, write=True)
    for field, value in _values(body).items():
        setattr(project, field, value)
    project.archived = body.archived
    project.updated_at = models.now()
    models.audit(db, user.org_id, user.id, "engineering_project.updated", project_id=project.id,
                 workspace_id=project.workspace_id, archived=body.archived)
    db.commit()
    return _display(project)
