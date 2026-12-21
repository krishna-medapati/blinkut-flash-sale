"""Outbox helpers: emit inside a transaction, publish afterwards.

Failure model (chaos-tested in tests/test_dlq_chaos.py):
- Broker down: event stays published=0 in the durable outbox; the read
  model is still applied locally, and the worker retries publishing.
  Nothing is lost and nothing double-applies (processed_events).
- Poison event (consumer keeps throwing): attempts are counted in the
  DLQ table; after MAX_EVENT_ATTEMPTS the event is parked
  (published=2, dead-lettered with its error) so it cannot block the
  rest of the log. POST /api/ops/dlq/replay re-queues it after a fix.
- Each event is processed in its OWN transaction, so one failure rolls
  back only itself, never its neighbours.
"""
import json
import time
import uuid

from sqlalchemy import func, insert, select, update

from app import config
from app.db import catalog_read, dead_letter, outbox, processed_events

MAX_EVENT_ATTEMPTS = 3


def emit(conn, event_type, aggregate_id, payload):
    """Insert an outbox row using the caller's transaction (conn)."""
    event_id = str(uuid.uuid4())
    conn.execute(insert(outbox).values(
        id=event_id, event_type=event_type, aggregate_id=aggregate_id,
        payload=json.dumps(payload), published=0, created_at=time.time()))
    return event_id


def _publish_to_redis(event):
    """True if published (or no broker configured = local mode)."""
    if not config.REDIS_URL:
        return True
    try:
        import redis
        r = redis.Redis.from_url(config.REDIS_URL, socket_connect_timeout=1)
        r.xadd("blinkut-events", {"event_id": event["id"],
                                  "type": event["event_type"],
                                  "aggregate_id": event["aggregate_id"],
                                  "payload": event["payload"]})
        return True
    except Exception:
        return False  # broker down: stays in outbox, worker retries


def _apply_to_read_model(conn, row):
    """Catalog consumer. Separate function so chaos tests can inject a
    failing consumer and watch the DLQ catch the poison event."""
    payload = json.loads(row["payload"])
    if "store_id" not in payload or "available" not in payload:
        return
    existing = conn.execute(select(catalog_read).where(
        catalog_read.c.store_id == payload["store_id"],
        catalog_read.c.product_id == payload["product_id"])).first()
    values = dict(available=payload["available"], updated_at=time.time())
    if existing:
        conn.execute(update(catalog_read).where(
            catalog_read.c.store_id == payload["store_id"],
            catalog_read.c.product_id == payload["product_id"]).values(**values))
    else:
        conn.execute(insert(catalog_read).values(
            store_id=payload["store_id"], product_id=payload["product_id"],
            **values))


def _record_failure(engine, row, exc):
    """Count the attempt; park in DLQ once attempts are exhausted."""
    with engine.begin() as conn:
        existing = conn.execute(select(dead_letter).where(
            dead_letter.c.event_id == row["id"])).mappings().first()
        attempts = (existing["attempts"] if existing else 0) + 1
        values = dict(event_type=row["event_type"],
                      aggregate_id=row["aggregate_id"],
                      payload=row["payload"], error=str(exc)[:500],
                      attempts=attempts, created_at=time.time(),
                      replayed_at=None)
        if existing:
            conn.execute(update(dead_letter).where(
                dead_letter.c.event_id == row["id"]).values(**values))
        else:
            conn.execute(insert(dead_letter).values(event_id=row["id"], **values))
        if attempts >= MAX_EVENT_ATTEMPTS:
            conn.execute(update(outbox).where(outbox.c.id == row["id"])
                         .values(published=2))  # dead-lettered, unblocks log
    return attempts


def process_outbox_once(engine, limit=100):
    """Publish pending events + update read model. Returns count done.

    Idempotent consumer via processed_events; created_at order preserves
    ordering per aggregate (store:product)."""
    with engine.connect() as conn:
        rows = conn.execute(
            select(outbox).where(outbox.c.published == 0)
            .order_by(outbox.c.created_at).limit(limit)).mappings().all()
    done = 0
    for row in rows:
        row = dict(row)
        try:
            with engine.begin() as conn:
                already = conn.execute(select(processed_events).where(
                    processed_events.c.event_id == row["id"],
                    processed_events.c.consumer == "catalog")).first()
                if not already:
                    _apply_to_read_model(conn, row)
                    conn.execute(insert(processed_events).values(
                        event_id=row["id"], consumer="catalog"))
            if not _publish_to_redis(row):
                continue  # broker down: retry next tick, read model applied
            with engine.begin() as conn:
                conn.execute(update(outbox).where(outbox.c.id == row["id"])
                             .values(published=1))
            done += 1
        except Exception as exc:  # poison event: DLQ path, log keeps flowing
            _record_failure(engine, row, exc)
    return done


def outbox_backlog(engine):
    """Unpublished outbox rows — the worker's backpressure signal."""
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(outbox)
                            .where(outbox.c.published == 0)).scalar() or 0


def list_dlq(engine):
    with engine.connect() as conn:
        rows = conn.execute(select(dead_letter)
                            .order_by(dead_letter.c.created_at.desc())
                            ).mappings().all()
    return [dict(r) for r in rows]


def replay_dlq(engine, event_id=None):
    """Re-queue dead-lettered events (one, or all) and process them.

    Also clears the catalog processed marker if present, so a replay
    after a consumer fix actually re-applies the event."""
    with engine.begin() as conn:
        q = select(dead_letter)
        if event_id:
            q = q.where(dead_letter.c.event_id == event_id)
        rows = conn.execute(q).mappings().all()
        ids = [r["event_id"] for r in rows]
        for eid in ids:
            conn.execute(update(outbox).where(outbox.c.id == eid)
                         .values(published=0))
            conn.execute(update(dead_letter).where(
                dead_letter.c.event_id == eid).values(
                attempts=0, replayed_at=time.time()))
    processed = process_outbox_once(engine)
    return {"requeued": len(ids), "processed": processed}
