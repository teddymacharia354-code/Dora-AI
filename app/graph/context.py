"""Compact authorized DII context for exports and scheduled inspections."""
import os

from fastapi import HTTPException
from sqlalchemy import select

from .. import bindings, models, secretscan
from .access import scoped_account
from .queries import observations, public_resource
from .store import GraphUnavailable


def observed_context(db, user, account_id, workspace_id, limit=20):
    if not os.environ.get("DORA_GRAPH_ROOT"):
        raise GraphUnavailable("Infrastructure intelligence is disabled")
    account = scoped_account(db, user, account_id, workspace_id)
    stmt = observations(account)
    rows = db.scalars(stmt.order_by(models.GraphObservedResource.observed_at.desc(),
                                  models.GraphObservedResource.id).limit(limit)).all()
    resources = {row.graph_key: public_resource(row) for row in rows if not secretscan.scan(row.identifier)}
    edges = db.scalars(select(models.GraphRelationship).where(
        models.GraphRelationship.org_id == user.org_id,
        models.GraphRelationship.source_key.in_(resources),
        models.GraphRelationship.target_key.in_(resources),
    ).order_by(models.GraphRelationship.observed_at.desc(), models.GraphRelationship.id).limit(limit)).all()
    connections = [{"source": resources[edge.source_key]["identifier"],
                    "target": resources[edge.target_key]["identifier"], "type": edge.relationship,
                    "observed_at": models.as_utc(edge.observed_at).isoformat()} for edge in edges]
    return {"account_id": account_id, "workspace_id": workspace_id, "source": "cached_observations",
            "resources": list(resources.values()), "connections": connections}


def offline_context(db, user):
    output = []
    for account in bindings.usable_accounts(db, user)[:8]:
        try:
            data = observed_context(db, user, account.id, account.workspace_id, limit=10)
        except (HTTPException, GraphUnavailable):
            continue
        if data["resources"]:
            output.append(data)
    return output
