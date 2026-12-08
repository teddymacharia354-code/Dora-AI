"""Single-writer outbox processing and operator reconciliation."""

import argparse
import json
from datetime import timedelta
import logging
import signal
from threading import Event
import time

from sqlalchemy import delete, func, or_, select

from .. import models
from ..config import settings
from ..db import SessionLocal, require_schema
from ..health import mark_healthy
from . import projection, schema
from .store import GraphStore

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 6
RETENTION_DAYS = 7
PRUNE_BATCH = 5000
PRUNE_INTERVAL_SECONDS = 3600


def _organization(db, org_id):
    return db.scalar(select(models.Org).where(models.Org.id == org_id, models.Org.deleted_at.is_(None))
                     .with_for_update())


def _events(org_id):
    return select(models.GraphOutbox).where(models.GraphOutbox.org_id == org_id)


def _state(db, org_id, event_id):
    state = db.get(models.GraphProjectionState, org_id)
    if state is None:
        state = models.GraphProjectionState(org_id=org_id, last_event_id=0)
        db.add(state)
    state.schema_version = schema.VERSION
    state.last_event_id = max(state.last_event_id, event_id)
    state.projected_at = models.now()


def _complete(event):
    event.processed_at = models.now()
    event.status = "done"
    event.next_attempt_at = event.last_error = None


def _build(db, connection, organization):
    projection.rebuild(db, connection, organization)
    connection.execute("MERGE (:DoraProjection {id: 'current'})")


def process_one(db, store):
    now = models.now()
    candidates = select(models.GraphOutbox.org_id).join(models.Org, models.Org.id == models.GraphOutbox.org_id)
    org_id = db.scalar(candidates.where(models.Org.deleted_at.is_(None), models.GraphOutbox.status == "pending",
                                       or_(models.GraphOutbox.next_attempt_at.is_(None),
                                           models.GraphOutbox.next_attempt_at <= now))
                       .order_by(models.GraphOutbox.id).limit(1))
    if org_id is None:
        return False
    organization = _organization(db, org_id)
    if organization is None:
        return False
    event = db.scalar(_events(org_id).where(models.GraphOutbox.status == "pending",
                                            or_(models.GraphOutbox.next_attempt_at.is_(None),
                                                models.GraphOutbox.next_attempt_at <= now))
                      .order_by(models.GraphOutbox.id).limit(1))
    if event is None:
        return False
    event.attempts += 1
    try:
        with store.open(org_id, read_only=False) as connection:
            connection.autocommit = False
            marker = connection.execute("MATCH (p:DoraProjection {id: 'current'}) RETURN p.id AS id LIMIT 1")
            if not marker.fetchall():
                _build(db, connection, organization)
            projection.project(db, connection, event)
            connection.commit()
    except Exception as exc:
        event.last_error = "invalid_event" if isinstance(exc, (ValueError, KeyError)) else "projection_failed"
        event.status = "failed" if event.attempts >= MAX_ATTEMPTS else "pending"
        event.next_attempt_at = now + timedelta(seconds=min(300, 2 ** event.attempts))
    else:
        _complete(event)
        _state(db, org_id, event.id)
    return True


def reconcile(db, store, org_id):
    organization = _organization(db, org_id)
    if organization is None:
        raise ValueError("Organization is unavailable")
    supported = [event.value for event in projection.ENTITIES] + [projection.Event.RELATIONSHIP_CHANGED.value]
    events = db.scalars(_events(org_id).where(models.GraphOutbox.status != "done",
                                            models.GraphOutbox.event_type.in_(supported))
                       .order_by(models.GraphOutbox.id).limit(1000)).all()
    with store.open(org_id, read_only=False) as connection:
        connection.autocommit = False
        _build(db, connection, organization)
        connection.commit()
    for event in events:
        _complete(event)
    _state(db, org_id, max((event.id for event in events), default=0))



def verify(db, store, org_id):
    organization = _organization(db, org_id)
    if organization is None:
        raise ValueError("Organization is unavailable")
    with store.open(org_id) as connection:
        return projection.verify(db, connection, organization)


def purge_closed(db, store, org_id):
    organization = db.scalar(select(models.Org).where(models.Org.id == org_id).with_for_update())
    if organization is None or organization.deleted_at is None:
        raise ValueError("Only a closed organization can be purged")
    store.remove(org_id)
    db.execute(delete(models.GraphProjectionState).where(models.GraphProjectionState.org_id == org_id))
    db.execute(delete(models.GraphOutbox).where(models.GraphOutbox.org_id == org_id))


def prune_done(db, older_than_days=RETENTION_DAYS):
    """Delete processed outbox references in bounded batches.

    The outbox only holds a reference to canonical rows, so completed events are disposable once the graph
    projection no longer needs their ordering. Pending and failed events are always kept for retry.
    """
    cutoff = models.now() - timedelta(days=older_than_days)
    ids = db.scalars(select(models.GraphOutbox.id)
                     .where(models.GraphOutbox.status == "done",
                            models.GraphOutbox.processed_at.is_not(None),
                            models.GraphOutbox.processed_at < cutoff)
                     .order_by(models.GraphOutbox.id).limit(PRUNE_BATCH)).all()
    if ids:
        db.execute(delete(models.GraphOutbox).where(models.GraphOutbox.id.in_(ids)))
    return len(ids)


def health(db, org_id):
    state = db.get(models.GraphProjectionState, org_id)
    counts = dict(db.execute(select(models.GraphOutbox.status, func.count())
                             .where(models.GraphOutbox.org_id == org_id)
                             .group_by(models.GraphOutbox.status)).all())
    return {"schema_version": state.schema_version if state else None,
            "projected_at": models.as_utc(state.projected_at).isoformat() if state else None,
            "pending": counts.get("pending", 0), "failed": counts.get("failed", 0)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reconcile", type=int, metavar="ORG_ID")
    mode.add_argument("--verify", type=int, metavar="ORG_ID")
    mode.add_argument("--purge-closed", type=int, metavar="ORG_ID")
    args = parser.parse_args()
    store = GraphStore.configured()
    if settings.production:
        try:
            require_schema()
            store._private_directory(store.root, create=False)
        except Exception:
            raise RuntimeError("Graph worker requires the release database and a private graph directory") from None
    if args.reconcile is not None:
        with SessionLocal.begin() as db:
            reconcile(db, store, args.reconcile)
        return 0
    if args.verify is not None:
        with SessionLocal.begin() as db:
            report = verify(db, store, args.verify)
        print(json.dumps(report))
        return int(any(report.values()))
    if args.purge_closed is not None:
        with SessionLocal.begin() as db:
            purge_closed(db, store, args.purge_closed)
        return 0
    pruned_at = 0.0
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    log.warning("Graph worker started")
    while not stop.is_set():
        if time.monotonic() - pruned_at >= PRUNE_INTERVAL_SECONDS:
            try:
                with SessionLocal.begin() as db:
                    prune_done(db)
            except Exception:
                log.error("Graph outbox retention failed")
            pruned_at = time.monotonic()
        try:
            with SessionLocal.begin() as db:
                processed = process_one(db, store)
            if settings.production:
                mark_healthy("graph-worker")
        except Exception:
            log.error("Graph worker transaction failed")
            processed = False
        if not processed:
            stop.wait(2)


if __name__ == "__main__":
    raise SystemExit(main())
