"""Project allowlisted canonical fields into an organization graph."""

from sqlalchemy import select

from .. import models
from .outbox import Event
from .schema import Edge, Node

MAX_REBUILD_ROWS = 5000

ENTITIES = {
    Event.RESOURCE_CHANGED: (models.Resource, Node.RESOURCE, ("account_id", "workspace_id", "provider", "region", "type")),
    Event.RESOURCE_REMOVED: (models.Resource, Node.RESOURCE, ("account_id", "workspace_id", "provider", "region", "type")),
    Event.PLAN_CHANGED: (models.Plan, Node.PLAN, ("account_id", "workspace_id", "status")),
    Event.APPROVAL_CHANGED: (models.PlanApproval, Node.APPROVAL, ("plan_id",)),
    Event.EXECUTION_CHANGED: (models.Job, Node.EXECUTION, ("plan_id", "status")),
    Event.AUTOMATION_CHANGED: (models.Automation, Node.AUTOMATION, ("account_id", "workspace_id")),
    Event.AUTOMATION_RUN_CHANGED: (models.AutomationRun, Node.AUTOMATION_RUN, ("automation_id", "status")),
}


def _scope(db, model, org_id):
    if model in (models.Job, models.PlanApproval):
        return select(model).join(models.Plan, models.Plan.id == model.plan_id).where(models.Plan.org_id == org_id)
    return select(model).where(model.org_id == org_id)


def _node(connection, label, row, key, fields):
    if row is None:
        connection.execute(f"MATCH (n:DoraEntity:{label.value} {{id: $id}}) DETACH DELETE n", {"id": key})
        return
    props = {field: getattr(row, field) for field in fields if getattr(row, field) is not None}
    props["id"] = key
    connection.execute(f"MERGE (n:DoraEntity:{label.value} {{id: $id}}) SET n = $properties",
                       {"id": key, "properties": props})


def _relationship(connection, row, row_id):
    if row is None:
        connection.execute("MATCH ()-[r]->() WHERE r.dora_evidence_id = $id DELETE r", {"id": row_id})
        return
    label = Edge(row.relationship).value
    connection.execute(
        f"MATCH (a:CloudResource {{id: $source}}), (b:CloudResource {{id: $target}}) "
        f"MERGE (a)-[r:{label} {{dora_evidence_id: $id}}]->(b) SET r.observed_at = $observed_at",
        {"source": row.source_key, "target": row.target_key, "id": row_id,
         "observed_at": models.as_utc(row.observed_at).isoformat()},
    )


def project(db, connection, event):
    if event.payload != {"version": 1} or not event.entity_key.isdecimal():
        raise ValueError("Invalid outbox event")
    kind = Event(event.event_type)
    ident = int(event.entity_key)
    if kind == Event.RELATIONSHIP_CHANGED:
        row = db.scalar(_scope(db, models.GraphRelationship, event.org_id).where(models.GraphRelationship.id == ident))
        _relationship(connection, row, ident)
        return
    model, label, fields = ENTITIES[kind]
    row = db.scalar(_scope(db, model, event.org_id).where(model.id == ident))
    _node(connection, label, row, str(ident), fields)


def rebuild(db, connection, organization):
    connection.execute("MATCH (n:DoraEntity) DETACH DELETE n")
    _node(connection, Node.ORGANIZATION, organization, str(organization.id), ())
    sources = [
        (models.Workspace, Node.WORKSPACE, ("is_production",)),
        (models.CloudAccount, Node.ACCOUNT, ("provider", "region", "workspace_id")),
        *dict.fromkeys(ENTITIES.values()),
    ]
    remaining = MAX_REBUILD_ROWS
    for model, label, fields in sources:
        rows = db.scalars(_scope(db, model, organization.id).order_by(model.id).limit(remaining + 1)).all()
        remaining -= len(rows)
        if remaining < 0:
            raise ValueError("Projection exceeds rebuild capacity")
        for row in rows:
            _node(connection, label, row, str(row.id), fields)
    relationships = db.scalars(_scope(db, models.GraphRelationship, organization.id)
                               .order_by(models.GraphRelationship.id).limit(remaining + 1)).all()
    if len(relationships) > remaining:
        raise ValueError("Projection exceeds rebuild capacity")
    for row in relationships:
        _relationship(connection, row, row.id)
