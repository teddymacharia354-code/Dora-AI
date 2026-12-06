"""Change impact grounded in the saved OpenTofu plan and graph observations."""

from hashlib import sha256

from fastapi import HTTPException

from .. import models
from .access import scoped_account
from .queries import dependencies, observations
from .store import GraphUnavailable

MAX_CHANGES = 25
MAX_LOOKUP_ROWS = 1000
ACTIONS = {("create",): "create", ("update",): "update", ("delete",): "delete",
           ("create", "delete"): "replace", ("delete", "create"): "replace"}


def digest(identifier):
    return sha256(identifier.encode()).hexdigest()


def change_targets(plan_json):
    changes = []
    for entry in plan_json.get("resource_changes", []):
        if entry.get("mode") != "managed":
            continue
        change = entry.get("change") or {}
        action = ACTIONS.get(tuple(change.get("actions") or ()))
        if action is None:
            continue
        before, sensitive = change.get("before"), change.get("before_sensitive") or {}
        identifiers = set()
        if isinstance(before, dict) and isinstance(sensitive, dict):
            for field in ("id", "arn", "resource_id", "instance_id"):
                value = before.get(field)
                if isinstance(value, str) and 0 < len(value) <= 512 and not sensitive.get(field):
                    identifiers.add(digest(value.lower() if entry.get("type", "").startswith("azurerm_") else value))
        changes.append({"address": entry.get("address", "")[:300], "action": action,
                        "identifiers": sorted(identifiers)})
        if len(changes) > MAX_CHANGES:
            break
    return {"changes": changes[:MAX_CHANGES], "truncated": len(changes) > MAX_CHANGES}


def report(db, user, plan_id, workspace_id, *, account_id=None):
    plan = db.get(models.Plan, plan_id)
    if (plan is None or plan.org_id != user.org_id
            or (account_id is not None and plan.account_id != account_id)):
        raise HTTPException(404, "Plan is unavailable")
    account = scoped_account(db, user, plan.account_id, workspace_id)
    if plan.conversation_id:
        chat = db.get(models.Conversation, plan.conversation_id)
        if chat is None or chat.user_id != user.id or chat.workspace_id != workspace_id:
            raise HTTPException(404, "Plan is unavailable in this scope")
    elif plan.created_by != user.id:
        raise HTTPException(404, "Plan is unavailable in this scope")

    data = (plan.tf or {}).get("dii_targets")
    projection = db.get(models.GraphProjectionState, user.org_id)
    result = {"plan_id": plan.id, "changes": [], "freshness": "observed_snapshot",
              "graph_version": projection.schema_version if projection else None,
              "projected_at": models.as_utc(projection.projected_at).isoformat() if projection else None,
              "limitations": ["Based on last observed dependencies. Missing paths do not establish safety."]}
    if not data:
        result["status"] = "no_saved_change_targets"
        return result

    rows = db.scalars(observations(db, user.org_id, account.id, workspace_id)
                      .order_by(models.GraphObservedResource.id).limit(MAX_LOOKUP_ROWS + 1)).all()
    by_id = {}
    for row in rows[:MAX_LOOKUP_ROWS]:
        identifier = row.identifier.lower() if account.provider == "azure" else row.identifier
        by_id.setdefault(digest(identifier), set()).add(row.graph_key)
    result["truncated"] = data["truncated"] or len(rows) > MAX_LOOKUP_ROWS
    result["status"] = "observed"
    remaining_traversals = 4
    for target in data["changes"]:
        candidates = set().union(*(by_id.get(key, set()) for key in target["identifiers"]))
        row = {"address": target["address"], "action": target["action"], "status": "unresolved"}
        if len(candidates) == 1 and remaining_traversals and len(rows) <= MAX_LOOKUP_ROWS:
            remaining_traversals -= 1
            try:
                key = next(iter(candidates))
                row["downstream"] = dependencies(db, user, account.id, workspace_id, key, direction="downstream",
                                                 depth=2, limit=10)
                row["upstream"] = dependencies(db, user, account.id, workspace_id, key, direction="upstream",
                                               depth=2, limit=10)
                row["status"] = "observed"
            except GraphUnavailable:
                row["status"] = "graph_unavailable"
        elif len(candidates) > 1:
            row["status"] = "ambiguous_identity"
        elif len(candidates) == 1:
            row["status"] = "analysis_limit"
        result["changes"].append(row)
    return result
