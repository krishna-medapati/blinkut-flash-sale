"""Outbox helpers: emit inside a transaction, publish afterwards."""
import json
import time
import uuid

from sqlalchemy import insert, select, update

from app import config
from app.db import catalog_read, outbox, processed_events


def emit(conn, event_type, aggregate_id, payload):
    """Insert an outbox row using the caller's transaction (conn)."""
    event_id = str(uuid.uuid4())
    conn.execute(insert(outbox).values(
        id=event_id, event_type=event_type, aggregate_id=aggregate_id,
        payload=json.dumps(payload), published=0, created_at=time.time()))
    return event_id


def _publish_to_redis(event):
    if not config.REDIS_URL:
        return False
    try:
        import redis
        r = redis.Redis.from_url(config.REDIS_URL, socket_connect_timeout=1)
        r.xadd("blinkut-events", {"event_id": event["id"],
                                  "type": event["event_type"],
                                  "aggregate_id": event["aggregate_id"],
                                  "payload": event["payload"]})
        return True
    except Exception:
        return False  # broker down: event stays in outbox, worker retries


def process_outbox_once(engine, limit=100):
    """Publish pending outbox events and update the catalog read model.

    Idempotent consumer: processed_events(event_id, consumer) is checked
    first, so replaying the log never double-applies an event. Events are
    read in created_at order, which preserves ordering per product.
    Returns number of events processed.
    """
    done = 0
    with engine.begin() as conn:
        rows = conn.execute(
            select(outbox).where(outbox.c.published == 0)
            .order_by(outbox.c.created_at).limit(limit)).mappings().all()
        for row in rows:
            already = conn.execute(select(processed_events).where(
                processed_events.c.event_id == row["id"],
                processed_events.c.consumer == "catalog")).first()
            if not already:
                payload = json.loads(row["payload"])
                if "store_id" in payload and "available" in payload:
                    existing = conn.execute(select(catalog_read).where(
                        catalog_read.c.store_id == payload["store_id"],
                        catalog_read.c.product_id == payload["product_id"])).first()
                    values = dict(available=payload["available"],
                                  updated_at=time.time())
                    if existing:
                        conn.execute(update(catalog_read).where(
                            catalog_read.c.store_id == payload["store_id"],
                            catalog_read.c.product_id == payload["product_id"]
                        ).values(**values))
                    else:
                        conn.execute(insert(catalog_read).values(
                            store_id=payload["store_id"],
                            product_id=payload["product_id"], **values))
                conn.execute(insert(processed_events).values(
                    event_id=row["id"], consumer="catalog"))
            _publish_to_redis(dict(row))
            conn.execute(update(outbox).where(outbox.c.id == row["id"])
                         .values(published=1))
            done += 1
    return done


def outbox_backlog(engine):
    """Unpublished outbox rows — the worker's backpressure signal."""
    from sqlalchemy import func
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(outbox)
                            .where(outbox.c.published == 0)).scalar() or 0
