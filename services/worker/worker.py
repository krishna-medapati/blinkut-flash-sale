"""Notification/outbox worker: publishes outbox -> Redis Streams,
updates catalog read model, expires reservations. Run: python -m services.worker.worker
Graceful fallback: without Redis, events are still applied to the read
model and marked published (logged), so local dev needs no broker.
"""
import json
import logging
import time

from app.db import engine
from app.events import process_outbox_once
from services.inventory.service import release_expired

logging.basicConfig(level=logging.INFO,
                    format='{"ts":"%(asctime)s","service":"worker","msg":"%(message)s"}')
log = logging.getLogger("worker")


def main():
    log.info(json.dumps({"event": "worker_started"}))
    while True:
        try:
            released = release_expired(engine)
            processed = process_outbox_once(engine)
            if released or processed:
                log.info(json.dumps({"event": "tick", "released": released,
                                     "processed": processed}))
        except Exception as exc:  # keep the worker alive; outbox is durable
            log.exception("worker tick failed: %s", exc)
        time.sleep(1)


if __name__ == "__main__":
    main()
