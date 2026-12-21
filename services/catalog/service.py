"""Catalog/read service: CQRS read model + in-memory TTL cache.

Reads are eventually consistent (updated from outbox events by the worker /
inline publisher); only inventory writes are strongly consistent. Cache is
invalidated explicitly on every stock change for that store.
"""
import time

from sqlalchemy import select

from app.db import catalog_read, inventory

_cache = {}          # store_id -> (expires_at, products)
CACHE_TTL = 5.0      # seconds; short because flash-sale stock moves fast


def invalidate(store_id):
    _cache.pop(store_id, None)


def list_products(engine, store_id):
    hit = _cache.get(store_id)
    if hit and hit[0] > time.time():
        return hit[1]
    with engine.connect() as conn:
        rows = conn.execute(select(catalog_read).where(
            catalog_read.c.store_id == store_id)).mappings().all()
        if not rows:  # read model not built yet: fall back to source of truth
            rows = conn.execute(select(inventory).where(
                inventory.c.store_id == store_id)).mappings().all()
    products = [{"store_id": r["store_id"], "product_id": r["product_id"],
                 "available": r["available"],
                 "in_stock": r["available"] > 0} for r in rows]
    _cache[store_id] = (time.time() + CACHE_TTL, products)
    return products
