"""Transactional graph invalidation events."""

from enum import Enum

from sqlalchemy.orm import Session

from ..models import GraphOutbox


class Event(str, Enum):
    RESOURCE_CHANGED = "resource_changed"
    OBSERVATION_CHANGED = "observation_changed"
    RESOURCE_REMOVED = "resource_removed"
    RELATIONSHIP_CHANGED = "relationship_changed"
    PLAN_CHANGED = "plan_changed"
    APPROVAL_CHANGED = "approval_changed"
    EXECUTION_CHANGED = "execution_changed"
    FINDING_CHANGED = "finding_changed"
    AUTOMATION_CHANGED = "automation_changed"
    AUTOMATION_RUN_CHANGED = "automation_run_changed"
    MEMORY_CHANGED = "memory_changed"


def enqueue(db: Session, org_id: int, event: Event, entity_id: int) -> GraphOutbox:
    """Record a reference in the caller's transaction so the worker can read current canonical data."""
    if type(org_id) is not int or org_id <= 0 or type(entity_id) is not int or entity_id <= 0:
        raise ValueError("Invalid graph event reference")
    row = GraphOutbox(org_id=org_id, event_type=event.value, entity_key=str(entity_id), payload={"version": 1})
    db.add(row)
    return row
