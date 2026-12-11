"""Bounded dependency traversal with authorization on every hop."""

from collections import deque
from datetime import timedelta
import time

from fastapi import HTTPException
from sqlalchemy import func, select

from .. import memwindow, models
from .access import scoped_account
from .identity import native_account_key
from .store import GraphStore, GraphUnavailable

MAX_DEPTH = 4
MAX_RESULTS = 50
BUDGET_SECONDS = 2
STALE_AFTER = timedelta(hours=24)
OUTGOING = "(a)-[r]->(b)"
INCOMING = "(a)<-[r]-(b)"
DIRECTIONS = {"upstream": OUTGOING, "downstream": INCOMING}


def observations(account):
    return select(models.GraphObservedResource).filter_by(
        org_id=account.org_id, account_id=account.id, workspace_id=account.workspace_id,
        native_account_key=native_account_key(account.provider, account.provider_account_id),
    )


def observation_freshness(observed_at):
    return "stale" if models.now() - models.as_utc(observed_at) > STALE_AFTER else "recent_observation"


def public_resource(row):
    return {"key": row.graph_key, "kind": row.type, "provider": row.provider, "region": row.region,
            "identifier": row.identifier, "observed_at": models.as_utc(row.observed_at).isoformat(),
            "freshness": observation_freshness(row.observed_at)}


def inventory(db, user, account_id, workspace_id, *, after="", kind=None, q="", limit=MAX_RESULTS):
    account = scoped_account(db, user, account_id, workspace_id)
    stmt = observations(account)
    if kind:
        stmt = stmt.where(models.GraphObservedResource.type == kind)
    if q.strip():
        stmt = stmt.where(models.GraphObservedResource.identifier.ilike(memwindow.like_pattern(q.strip()), escape="\\"))
    stmt = stmt.where(models.GraphObservedResource.graph_key > after)
    rows = db.scalars(stmt.order_by(models.GraphObservedResource.graph_key).limit(limit + 1)).all()
    return {"resources": [public_resource(row) for row in rows[:limit]],
            "next": rows[limit - 1].graph_key if len(rows) > limit else None}


def account_overview(db, account):
    scope = observations(account).subquery()
    rows = db.execute(select(scope.c.type, func.count()).group_by(scope.c.type).order_by(scope.c.type)).all()
    keys = select(scope.c.graph_key)
    edges = models.GraphRelationship
    relationships = db.scalar(select(func.count()).select_from(edges).where(
        edges.org_id == account.org_id, edges.source_key.in_(keys), edges.target_key.in_(keys)))
    events = db.scalars(select(models.Audit).where(
        models.Audit.org_id == account.org_id, models.Audit.event == "dii.discovery",
        models.Audit.detail["account_id"].as_integer() == account.id,
    ).order_by(models.Audit.id.desc()).limit(1)).first()
    detail = events.detail if events else {}
    return {"resources": sum(count for _, count in rows), "types": dict(rows), "relationships": relationships,
            "last_discovery": models.as_utc(events.ts).isoformat() if events else None,
            "coverage": detail.get("coverage", {}), "region": detail.get("region")}


def dependencies(db, user, account_id, workspace_id, key, *, direction="downstream", depth=2,
                 limit=MAX_RESULTS, store=None):
    account = scoped_account(db, user, account_id, workspace_id)
    if direction not in DIRECTIONS or type(depth) is not int or not 1 <= depth <= MAX_DEPTH \
            or type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        raise HTTPException(422, "Invalid traversal bounds")
    scope = observations(account)
    resource = db.scalar(scope.where(models.GraphObservedResource.graph_key == key))
    if resource is None:
        raise HTTPException(404, "Resource is unavailable in this scope")
    # The projection records the connector's workspace, not the caller's: an organization-wide connection is
    # usable from several workspaces while its observations stay in the account's own scope.
    workspace = account.workspace_id or 0
    paths = []
    visited = {key}
    pending = deque([(key, [])])
    truncated = False
    deadline = time.monotonic() + BUDGET_SECONDS
    pattern = DIRECTIONS[direction]
    query = (
        f"MATCH {pattern} WHERE a:CloudResource AND b:CloudResource AND a.id = $id "
        "AND a.account_id = $account AND b.account_id = $account "
        "AND coalesce(a.workspace_id, 0) = $workspace AND coalesce(b.workspace_id, 0) = $workspace "
        "RETURN b.id AS target, r.dora_evidence_id AS evidence ORDER BY b.id, r.dora_evidence_id LIMIT $limit"
    )
    try:
        with (store or GraphStore.configured()).open(user.org_id) as connection:
            root = connection.execute(
                "MATCH (n:CloudResource {id: $id, account_id: $account}) "
                "WHERE coalesce(n.workspace_id, 0) = $workspace RETURN n.id AS id LIMIT 1",
                {"id": key, "account": account_id, "workspace": workspace},
            ).fetchall()
            if not root:
                raise GraphUnavailable("Resource is pending projection")
            while pending and len(paths) < limit:
                if time.monotonic() >= deadline:
                    truncated = True
                    break
                current, path = pending.popleft()
                if len(path) >= depth:
                    continue
                rows = connection.execute(query, {"id": current, "account": account_id,
                                                  "workspace": workspace, "limit": limit + 1}).fetchall()
                truncated |= len(rows) > limit
                for row in rows[:limit]:
                    if len(paths) >= limit or time.monotonic() >= deadline:
                        truncated = True
                        break
                    target, edge_id = row["target"], row["evidence"]
                    if target in visited or edge_id is None:
                        continue
                    node = db.scalar(scope.where(models.GraphObservedResource.graph_key == target))
                    edge = db.scalar(select(models.GraphRelationship).filter_by(id=edge_id, org_id=user.org_id))
                    endpoints = (current, target) if direction == "upstream" else (target, current)
                    if node is None or edge is None or (edge.source_key, edge.target_key) != endpoints:
                        continue
                    visited.add(target)
                    segment = {"from": current, "to": target, "type": edge.relationship,
                               "evidence": edge.evidence, "observed_at": models.as_utc(edge.observed_at).isoformat(),
                               "freshness": observation_freshness(edge.observed_at)}
                    route = [*path, segment]
                    paths.append({"resource": public_resource(node), "path": route})
                    pending.append((target, route))
    except GraphUnavailable:
        raise
    except Exception:
        raise GraphUnavailable("Dependencies could not be read") from None
    stale = observation_freshness(resource.observed_at) == "stale" or any(
        item["resource"]["freshness"] == "stale" or any(edge["freshness"] == "stale" for edge in item["path"])
        for item in paths
    )
    return {"resource": public_resource(resource), "paths": paths,
            "truncated": truncated or (bool(pending) and len(paths) >= limit),
            "direction": direction, "max_depth": depth, "freshness": "stale" if stale else "observed_snapshot"}


def shared_dependencies(db, user, account_id, workspace_id, first, second):
    left = dependencies(db, user, account_id, workspace_id, first, direction="upstream", limit=15)
    right = dependencies(db, user, account_id, workspace_id, second, direction="upstream", limit=15)
    right_paths = {row["resource"]["key"]: row["path"] for row in right["paths"]}
    return {
        "resources": [{"resource": row["resource"], "first_path": row["path"],
                       "second_path": right_paths[row["resource"]["key"]]}
                      for row in left["paths"] if row["resource"]["key"] in right_paths],
        "freshness": "stale" if "stale" in (left["freshness"], right["freshness"]) else "observed_snapshot",
        "truncated": left["truncated"] or right["truncated"],
    }
