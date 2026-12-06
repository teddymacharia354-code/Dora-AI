"""Project allowlisted canonical fields into an organization graph."""

from collections import Counter

from sqlalchemy import select

from .. import models
from .outbox import Event
from .schema import Edge, Node

MAX_REBUILD_ROWS = 5000

ENTITIES = {
    Event.OBSERVATION_CHANGED: (models.GraphObservedResource, Node.RESOURCE,
                               ("account_id", "workspace_id", "provider", "region", "type", "identifier")),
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


def _key(row):
    return row.graph_key if isinstance(row, models.GraphObservedResource) else str(row.id)


def _properties(row, key, fields):
    properties = {"id": key}
    for field in fields:
        value = getattr(row, field)
        if value is not None:
            properties[field] = value
    if isinstance(row, models.GraphObservedResource):
        properties["observed_at"] = models.as_utc(row.observed_at).isoformat()
    return properties


def _node(connection, label, row, key, fields):
    if row is None:
        connection.execute(f"MATCH (n:DoraEntity:{label.value} {{id: $id}}) DETACH DELETE n", {"id": key})
        return
    connection.execute(f"MERGE (n:DoraEntity:{label.value} {{id: $id}}) SET n = $properties",
                       {"id": key, "properties": _properties(row, key, fields)})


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
    _node(connection, label, row, _key(row) if row is not None else str(ident), fields)


def _canonical(db, organization):
    sources = [
        (models.Workspace, Node.WORKSPACE, ("is_production",)),
        (models.CloudAccount, Node.ACCOUNT, ("provider", "region", "workspace_id")),
        *dict.fromkeys(ENTITIES.values()),
    ]
    nodes = [(Node.ORGANIZATION, organization, ())]
    remaining = MAX_REBUILD_ROWS - len(nodes)
    for model, label, fields in sources:
        rows = db.scalars(_scope(db, model, organization.id).order_by(model.id).limit(remaining + 1)).all()
        remaining -= len(rows)
        if remaining < 0:
            raise ValueError("Projection exceeds rebuild capacity")
        nodes.extend((label, row, fields) for row in rows)
    relationships = db.scalars(_scope(db, models.GraphRelationship, organization.id)
                               .order_by(models.GraphRelationship.id).limit(remaining + 1)).all()
    if len(relationships) > remaining:
        raise ValueError("Projection exceeds rebuild capacity")
    return nodes, relationships


def rebuild(db, connection, organization):
    nodes, relationships = _canonical(db, organization)
    connection.execute("MATCH (n:DoraEntity) DETACH DELETE n")
    for label, row, fields in nodes:
        _node(connection, label, row, _key(row), fields)
    for row in relationships:
        _relationship(connection, row, row.id)


def verify(db, connection, organization):
    """Count missing and extra records without returning infrastructure details."""
    nodes, relationships = _canonical(db, organization)
    expected_nodes = {(label.value, _key(row)): _properties(row, _key(row), fields)
                      for label, row, fields in nodes}
    expected_edges = {(row.source_key, row.target_key, Edge(row.relationship).value, row.id)
                      for row in relationships}
    raw_nodes = connection.execute(
        "MATCH (n:DoraEntity) RETURN n.id AS id, labels(n) AS labels, properties(n) AS properties LIMIT $limit",
        {"limit": MAX_REBUILD_ROWS + 1},
    ).fetchall()
    raw_edges = connection.execute(
        "MATCH (a:DoraEntity)-[r]->(b:DoraEntity) "
        "RETURN a.id AS source, b.id AS target, type(r) AS kind, r.dora_evidence_id AS id LIMIT $limit",
        {"limit": MAX_REBUILD_ROWS + 1},
    ).fetchall()
    actual_nodes = {}
    node_counts = Counter()
    untyped_nodes = 0
    for row in raw_nodes:
        labels = [label for label in row["labels"] if label != "DoraEntity"]
        if len(labels) != 1:
            untyped_nodes += 1
            continue
        key = (labels[0], row["id"])
        node_counts[key] += 1
        actual_nodes[key] = row["properties"]
    actual_edges = {(row["source"], row["target"], row["kind"], row["id"]) for row in raw_edges}
    return {
        "missing_nodes": len(expected_nodes.keys() - actual_nodes.keys()),
        "extra_nodes": len(actual_nodes.keys() - expected_nodes.keys()),
        "untyped_nodes": untyped_nodes,
        "duplicate_nodes": sum(count - 1 for count in node_counts.values()),
        "stale_nodes": sum(actual_nodes[key] != expected_nodes[key] for key in actual_nodes.keys() & expected_nodes.keys()),
        "missing_edges": len(expected_edges - actual_edges),
        "extra_edges": len(actual_edges - expected_edges),
        "duplicate_edges": len(raw_edges) - len(actual_edges),
        "truncated": max(len(raw_nodes), len(raw_edges)) > MAX_REBUILD_ROWS,
    }
