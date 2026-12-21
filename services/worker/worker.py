"""Notification/outbox worker: publishes outbox -> Redis Streams,
updates catalog read model, expires reservations.
Run: python -m services.worker.worker

Backpressure (M5): the worker never tries to drain an unbounded backlog
in one tick and never busy-loops. Batch size grows with backlog (bounded),
sleep shrinks while there is work and grows when idle, and failures back
off exponentially (cap 30s) so a down broker/DB is not hammered. The
outbox is durable, so slowing down loses nothing — events wait safely.
"""
import json
import logging
import time

from app.db import engine
from app.events import outbox_backlog, process_outbox_once
from services.inventory.service import (fail_orders_with_expired_holds,
                                        release_expired)

logging.basicConfig(level=logging.INFO,
                    format='{"ts":"%(asctime)s","service":"worker","msg":"%(message)s"}')
log = logging.getLogger("worker")

MAX_BATCH = 500
IDLE_SLEEP = 1.0
BUSY_SLEEP = 0.05


def tick():
    """One worker pass. Returns (released, processed, backlog)."""
    released = release_expired(engine, force=True)
    fail_orders_with_expired_holds(engine)
    backlog = outbox_backlog(engine)
    # Adaptive batch: bigger bites when behind, always bounded.
    limit = min(MAX_BATCH, max(100, backlog))
    processed = process_outbox_once(engine, limit=limit)
    return released, processed, outbox_backlog(engine)


def main():
    log.info(json.dumps({"event": "worker_started"}))
    backoff = 1.0
    while True:
        try:
            released, processed, backlog = tick()
            backoff = 1.0
            if released or processed:
                log.info(json.dumps({"event": "tick", "released": released,
                                     "processed": processed,
                                     "backlog": backlog}))
            # Backpressure: drain fast while behind, rest when idle.
            time.sleep(BUSY_SLEEP if backlog else IDLE_SLEEP)
        except Exception as exc:  # keep worker alive; outbox is durable
            log.exception("worker tick failed: %s", exc)
            time.sleep(backoff)
            backoff = min(30.0, backoff * 2)


if __name__ == "__main__":
    main()
