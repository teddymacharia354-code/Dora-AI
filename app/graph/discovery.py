"""Provider-neutral inventory observations and transactional ingestion."""

from dataclasses import dataclass, field
from hashlib import sha256
import re

from sqlalchemy import select

from .. import models, secretscan
from .identity import discovery_scope_key, native_account_key, resource_key
from .outbox import Event, enqueue
from .schema import Edge

SAFE_IDENTIFIER = re.compile(r"[A-Za-z0-9_./:@+=,-]{1,512}\Z")


@dataclass(frozen=True)
class Resource:
    location: str
    kind: str
    native_id: str

    def key(self, provider, native_account):
        if not all(SAFE_IDENTIFIER.fullmatch(value) for value in (self.location, self.kind, self.native_id)):
            raise ValueError("Invalid provider resource identifier")
        return resource_key(provider, native_account, self.location, self.kind, self.native_id)


@dataclass(frozen=True)
class Relationship:
    source: Resource
    target: Resource
    kind: Edge
    field: str


@dataclass
class Observation:
    native_account: str
    resources: set[Resource] = field(default_factory=set)
    relationships: set[Relationship] = field(default_factory=set)
    coverage: dict[str, str] = field(default_factory=dict)


def ingest(db, account, observation):
    """Stale or partial discovery cannot delete previously observed infrastructure."""
    db.execute(select(models.CloudAccount.id).where(models.CloudAccount.id == account.id).with_for_update()).scalar_one()
    org_id = account.org_id
    scope = discovery_scope_key(account.id, account.workspace_id)
    now = models.now()
    native_key = native_account_key(account.provider, observation.native_account)
    keys = {}
    for item in sorted(observation.resources, key=lambda item: (item.kind, item.location, item.native_id)):
        if secretscan.scan(item.native_id):
            continue
        try:
            identity = item.key(account.provider, observation.native_account)
        except ValueError:
            continue
        scoped = sha256(f"{scope}:{identity}".encode()).hexdigest()
        keys[item] = scoped
        row = db.scalar(select(models.GraphObservedResource).filter_by(org_id=org_id, graph_key=scoped))
        if row is None:
            row = models.GraphObservedResource(org_id=org_id, account_id=account.id, workspace_id=account.workspace_id,
                                               graph_key=scoped, identity=identity, provider=account.provider,
                                               region=item.location, type=item.kind, identifier=item.native_id)
            db.add(row)
        row.native_account_key = native_key
        row.observed_at = now
        db.flush()
        enqueue(db, org_id, Event.OBSERVATION_CHANGED, row.id)
    relationships = 0
    for edge in observation.relationships:
        if edge.source not in keys or edge.target not in keys or not SAFE_IDENTIFIER.fullmatch(edge.field):
            continue
        source, target = keys[edge.source], keys[edge.target]
        edge_key = sha256(f"{source}:{edge.kind.value}:{target}:{edge.field}".encode()).hexdigest()
        row = db.scalar(select(models.GraphRelationship).filter_by(org_id=org_id, scope_key=scope, edge_key=edge_key))
        if row is None:
            row = models.GraphRelationship(org_id=org_id, scope_key=scope, edge_key=edge_key,
                                           source_key=source, target_key=target, relationship=edge.kind.value)
            db.add(row)
        row.observed_at = now
        row.evidence = {"method": "provider_inventory", "field": edge.field, "confidence": "confirmed",
                        "source": account.provider, "version": 1}
        db.flush()
        enqueue(db, org_id, Event.RELATIONSHIP_CHANGED, row.id)
        relationships += 1
    return {"resources": len(keys), "relationships": relationships, "coverage": observation.coverage}
