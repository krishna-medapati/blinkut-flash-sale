"""Inventory service: source of truth per (store, product).

THE core invariant — zero oversell — is enforced by one atomic statement:

    UPDATE inventory SET available = available - :qty,
                         reserved  = reserved + :qty
    WHERE store_id=:s AND product_id=:p AND available >= :qty

If 1,000 requests race for the last unit, the database serialises the row
updates: exactly one sees available>=qty and succeeds (rowcount=1); the
rest match no row (rowcount=0) and get a clean 409. No application lock,
no read-then-write race. This is the answer to "hardest race" in the
walkthrough.
"""
import threading
import time
import uuid

from sqlalchemy import insert, select, update

from app import config
from app.db import inventory, reservations
from app.events import emit


class SoldOut(Exception):
    pass


class NotFound(Exception):
    pass


def _available(conn, store_id, product_id):
    row = conn.execute(select(inventory.c.available).where(
        inventory.c.store_id == store_id,
        inventory.c.product_id == product_id)).first()
    return row[0] if row else None


_sweep_lock = threading.Lock()
_last_sweep = 0.0


def release_expired(engine, force=False):
    """Compensation: return stock of TTL-expired ACTIVE reservations.

    The status transition is itself atomic (WHERE status='ACTIVE'), so two
    workers racing to expire the same reservation release stock only once.
    Throttled to one sweep/second per process: reserve() calls this on the
    hot path, and 500 concurrent sweeps would serialise on the DB writer
    for no benefit (TTL granularity is seconds anyway).
    """
    global _last_sweep
    now = time.time()
    if not force:
        with _sweep_lock:
            if now - _last_sweep < 1.0:
                return 0
            _last_sweep = now
    released = 0
    with engine.begin() as conn:
        rows = conn.execute(select(reservations).where(
            reservations.c.status == "ACTIVE",
            reservations.c.expires_at < now)).mappings().all()
        for r in rows:
            res = conn.execute(update(reservations).where(
                reservations.c.id == r["id"],
                reservations.c.status == "ACTIVE").values(status="EXPIRED"))
            if res.rowcount == 1:
                conn.execute(update(inventory).where(
                    inventory.c.store_id == r["store_id"],
                    inventory.c.product_id == r["product_id"]).values(
                    available=inventory.c.available + r["qty"],
                    reserved=inventory.c.reserved - r["qty"]))
                emit(conn, "inventory.released",
                     f"{r['store_id']}:{r['product_id']}",
                     {"store_id": r["store_id"], "product_id": r["product_id"],
                      "reservation_id": r["id"], "qty": r["qty"],
                      "reason": "ttl_expired",
                      "available": _available(conn, r["store_id"], r["product_id"])})
                released += 1
    return released


def reserve(engine, store_id, product_id, qty=1, user_id=None):
    if qty <= 0:
        raise ValueError("qty must be positive")
    release_expired(engine)
    reservation_id = str(uuid.uuid4())
    now = time.time()
    with engine.begin() as conn:
        if _available(conn, store_id, product_id) is None:
            raise NotFound("store/product not seeded")
        res = conn.execute(update(inventory).where(
            inventory.c.store_id == store_id,
            inventory.c.product_id == product_id,
            inventory.c.available >= qty).values(
            available=inventory.c.available - qty,
            reserved=inventory.c.reserved + qty))
        if res.rowcount == 0:
            raise SoldOut("sold out")
        conn.execute(insert(reservations).values(
            id=reservation_id, store_id=store_id, product_id=product_id,
            qty=qty, user_id=user_id, status="ACTIVE",
            expires_at=now + config.RESERVATION_TTL_SECONDS, created_at=now))
        emit(conn, "inventory.reserved", f"{store_id}:{product_id}",
             {"store_id": store_id, "product_id": product_id,
              "reservation_id": reservation_id, "qty": qty,
              "available": _available(conn, store_id, product_id)})
    return {"reservation_id": reservation_id, "store_id": store_id,
            "product_id": product_id, "qty": qty, "status": "ACTIVE",
            "expires_at": now + config.RESERVATION_TTL_SECONDS}
