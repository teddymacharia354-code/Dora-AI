"""Authenticated infrastructure intelligence routes."""

import os
from threading import BoundedSemaphore

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import contexts, models
from ..db import get_db
from ..regions import normalize_region
from ..security import current_user, decrypt_json
from . import aws_discovery, multicloud
from .access import scoped_account
from .discovery import ingest
from .store import GraphStore, GraphUnavailable

router = APIRouter(prefix="/api/dii")
discovery_slot = BoundedSemaphore(1)


class NoteIn(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


@router.post("/accounts/{account_id}/discover")
def discover(account_id: int, region: str = Query(default="", max_length=40),
             workspace_id: int | None = Query(default=None, gt=0),
             user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    if not os.environ.get("DORA_GRAPH_ROOT"):
        raise HTTPException(503, "Infrastructure intelligence is disabled")
    account = scoped_account(db, user, account_id, workspace_id)
    try:
        contexts.require(db, user, "use_cloud", org=user.org_id, workspace_id=workspace_id)
    except contexts.ContextError as exc:
        raise HTTPException(403, "Cloud discovery is unavailable for this role") from exc
    adapter = {"aws": aws_discovery.discover, "azure": multicloud.azure, "gcp": multicloud.gcp}.get(account.provider)
    if adapter is None:
        raise HTTPException(422, "Provider discovery is unavailable")
    credential_token = account.creds_enc
    native_account = account.provider_account_id
    if not credential_token or not native_account:
        raise HTTPException(422, "Cloud account must be verified before discovery")
    if account.provider == "aws":
        try:
            region = normalize_region("aws", region)
        except ValueError as exc:
            raise HTTPException(422, "Discovery for an AWS account needs a valid region") from exc
    elif region:
        try:
            region = normalize_region(account.provider, region)
        except ValueError as exc:
            raise HTTPException(422, "Invalid cloud region") from exc
    if not discovery_slot.acquire(blocking=False):
        raise HTTPException(409, "Another discovery is running. Try again after it completes.")
    try:
        result = adapter(decrypt_json(credential_token), region, native_account)
    except ValueError:
        raise HTTPException(409, "The cloud account identity changed; reconnect it before discovering") from None
    except Exception:
        raise HTTPException(502, "Cloud inventory could not be read. Check that the connected account still has read access.") from None
    finally:
        discovery_slot.release()
    lock = select(models.CloudAccount).where(models.CloudAccount.id == account_id).with_for_update()
    db.scalar(lock.execution_options(populate_existing=True))
    account = scoped_account(db, user, account_id, workspace_id)
    if account.creds_enc != credential_token or account.provider_account_id != native_account:
        raise HTTPException(409, "Cloud account changed during discovery")
    summary = ingest(db, account, result)
    models.audit(db, account.org_id, user.id, "dii.discovery", account_id=account.id, region=region,
                 coverage=summary["coverage"])
    db.commit()
    return summary


@router.get("/accounts/{account_id}/resources")
def resources(account_id: int, workspace_id: int | None = Query(default=None, gt=0),
              after: str = Query(default="", max_length=64), kind: str | None = Query(default=None, max_length=100),
              q: str = Query(default="", max_length=100),
              limit: int = Query(default=25, ge=1, le=50),
              user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from .queries import inventory

    return inventory(db, user, account_id, workspace_id, after=after, kind=kind, q=q, limit=limit)


@router.get("/accounts/{account_id}/overview")
def overview(account_id: int, workspace_id: int | None = Query(default=None, gt=0),
             user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from .queries import account_overview

    account = scoped_account(db, user, account_id, workspace_id)
    try:
        available = GraphStore.configured().worker_available()
    except GraphUnavailable:
        available = False
    return {**account_overview(db, account), "worker_active": available,
            "can_discover": contexts.allows(db, user, "use_cloud", org=user.org_id, workspace_id=workspace_id)}


@router.get("/accounts/{account_id}/resources/{key}/dependencies")
def dependencies(account_id: int, key: str, workspace_id: int | None = Query(default=None, gt=0),
                 direction: str = Query(default="downstream", pattern="^(upstream|downstream)$"),
                 depth: int = Query(default=2, ge=1, le=4), limit: int = Query(default=25, ge=1, le=50),
                 user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from .queries import dependencies as traverse
    try:
        return traverse(db, user, account_id, workspace_id, key, direction=direction, depth=depth, limit=limit)
    except GraphUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/accounts/{account_id}/resources/{key}/impact")
def resource_impact(account_id: int, key: str, workspace_id: int | None = Query(default=None, gt=0),
                    user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from .queries import dependencies as traverse

    try:
        result = traverse(db, user, account_id, workspace_id, key, direction="downstream", depth=4, limit=25)
    except GraphUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    direct = sum(len(item["path"]) == 1 for item in result["paths"])
    return {**result, "direct": direct, "indirect": len(result["paths"]) - direct}


@router.get("/plans/{plan_id}/impact")
def change_impact(plan_id: int, workspace_id: int | None = Query(default=None, gt=0),
                  user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from .impact import report

    return report(db, user, plan_id, workspace_id)


@router.put("/accounts/{account_id}/resources/{key}/note")
def resource_note(account_id: int, key: str, body: NoteIn, workspace_id: int | None = Query(default=None, gt=0),
                  user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from ..memory import remember
    from .queries import observations

    account = scoped_account(db, user, account_id, workspace_id)
    if len(key) != 64 or db.scalar(observations(account)
                                  .filter_by(graph_key=key)) is None:
        raise HTTPException(404, "Resource is unavailable")
    note = body.note.strip()
    if not note:
        raise HTTPException(422, "A note must contain 1 to 1000 characters")
    try:
        saved = remember(db, user, None, "resource_note", f"resource:{key}", note, resource=True)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {**saved, "note": note}


@router.get("/accounts/{account_id}/resources/{key}/note")
def get_resource_note(account_id: int, key: str, workspace_id: int | None = Query(default=None, gt=0),
                      user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from .queries import observations

    account = scoped_account(db, user, account_id, workspace_id)
    if len(key) != 64 or db.scalar(observations(account)
                                  .filter_by(graph_key=key)) is None:
        raise HTTPException(404, "Resource is unavailable")
    note = db.scalar(select(models.Memory).filter_by(org_id=user.org_id, user_id=user.id,
                                                       kind="resource_note", key=f"resource:{key}").limit(1))
    return {"note": note.value if note else None}


@router.get("/accounts")
def accounts(user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    from ..bindings import usable_accounts

    if not os.environ.get("DORA_GRAPH_ROOT"):
        return {"enabled": False, "accounts": []}
    available = []
    for account in usable_accounts(db, user)[:50]:
        try:
            scoped_account(db, user, account.id, account.workspace_id)
        except HTTPException:
            continue
        available.append({"id": account.id, "provider": account.provider, "name": account.name,
                          "region": account.region, "workspace_id": account.workspace_id})
    return {"enabled": True, "accounts": available}
