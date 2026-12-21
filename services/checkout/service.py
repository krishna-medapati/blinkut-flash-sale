"""Checkout service: the saga.

reserve (inventory) -> checkout creates order PENDING_PAYMENT ->
payment webhook confirms (CONFIRMED) or compensates (release stock).

Idempotency, two layers:
1. Checkout: same Idempotency-Key returns the same order, never a second.
2. Webhook: same event_id processed twice is a no-op (webhook_events PK),
   and the order status transition is atomic (WHERE status='PENDING_PAYMENT')
   so even different events cannot double-confirm / double-release.
"""
import time
import uuid

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from app.db import inventory, orders, reservations, webhook_events
from app.events import emit
from services.inventory.service import NotFound, _available, release_expired


def checkout(engine, reservation_id, idempotency_key=None):
    release_expired(engine)
    with engine.begin() as conn:
        if idempotency_key:
            existing = conn.execute(select(orders).where(
                orders.c.idempotency_key == idempotency_key)).mappings().first()
            if existing:
                return dict(existing)
        existing = conn.execute(select(orders).where(
            orders.c.reservation_id == reservation_id)).mappings().first()
        if existing:
            return dict(existing)
        r = conn.execute(select(reservations).where(
            reservations.c.id == reservation_id)).mappings().first()
        if not r:
            raise NotFound("reservation not found")
        if r["status"] != "ACTIVE":
            raise ValueError(f"reservation is {r['status']}, cannot checkout")
        order_id = str(uuid.uuid4())
        conn.execute(insert(orders).values(
            id=order_id, reservation_id=reservation_id,
            status="PENDING_PAYMENT", idempotency_key=idempotency_key,
            created_at=time.time()))
        emit(conn, "order.created", f"{r['store_id']}:{r['product_id']}",
             {"store_id": r["store_id"], "product_id": r["product_id"],
              "order_id": order_id, "reservation_id": reservation_id,
              "available": _available(conn, r["store_id"], r["product_id"])})
        return {"id": order_id, "reservation_id": reservation_id,
                "status": "PENDING_PAYMENT",
                "idempotency_key": idempotency_key}


def get_order(engine, order_id):
    with engine.connect() as conn:
        row = conn.execute(select(orders).where(
            orders.c.id == order_id)).mappings().first()
        return dict(row) if row else None


def handle_payment_webhook(engine, event_id, order_id, succeeded):
    """Apply a payment result exactly once. Returns (order, duplicate)."""
    try:
        with engine.begin() as conn:
            conn.execute(insert(webhook_events).values(
                event_id=event_id, received_at=time.time()))
            order = conn.execute(select(orders).where(
                orders.c.id == order_id)).mappings().first()
            if not order:
                raise NotFound("order not found")
            r = conn.execute(select(reservations).where(
                reservations.c.id == order["reservation_id"])).mappings().first()
            new_status = "CONFIRMED" if succeeded else "PAYMENT_FAILED"
            # Claim the reservation first and only while it is still ACTIVE.
            # If the hold already expired (stock was returned), a late
            # payment result must NOT touch stock again: confirming would
            # drive reserved negative / resell sold stock, and a late failure
            # would release the same units twice.
            claim = conn.execute(update(reservations).where(
                reservations.c.id == r["id"],
                reservations.c.status == "ACTIVE").values(
                status="CONFIRMED" if succeeded else "RELEASED"))
            if claim.rowcount == 0:
                conn.execute(update(orders).where(
                    orders.c.id == order_id,
                    orders.c.status == "PENDING_PAYMENT").values(
                    status="PAYMENT_FAILED"))
                if succeeded:
                    # Customer was charged for stock we no longer hold:
                    # surface it so payments can refund.
                    emit(conn, "payment.refund_required",
                         f"{r['store_id']}:{r['product_id']}",
                         {"order_id": order_id, "reservation_id": r["id"],
                          "reason": "paid_after_hold_expired"})
            else:
                res = conn.execute(update(orders).where(
                    orders.c.id == order_id,
                    orders.c.status == "PENDING_PAYMENT").values(
                    status=new_status))
                if res.rowcount == 1:
                    if succeeded:
                        conn.execute(update(inventory).where(
                            inventory.c.store_id == r["store_id"],
                            inventory.c.product_id == r["product_id"]).values(
                            reserved=inventory.c.reserved - r["qty"]))
                        emit(conn, "order.confirmed",
                             f"{r['store_id']}:{r['product_id']}",
                             {"store_id": r["store_id"],
                              "product_id": r["product_id"],
                              "order_id": order_id,
                              "available": _available(conn, r["store_id"],
                                                      r["product_id"])})
                    else:
                        # Compensation: give the stock back (once).
                        conn.execute(update(inventory).where(
                            inventory.c.store_id == r["store_id"],
                            inventory.c.product_id == r["product_id"]).values(
                            available=inventory.c.available + r["qty"],
                            reserved=inventory.c.reserved - r["qty"]))
                        emit(conn, "inventory.released",
                             f"{r['store_id']}:{r['product_id']}",
                             {"store_id": r["store_id"],
                              "product_id": r["product_id"],
                              "reservation_id": r["id"], "qty": r["qty"],
                              "reason": "payment_failed",
                              "available": _available(conn, r["store_id"],
                                                      r["product_id"])})
            final = conn.execute(select(orders).where(
                orders.c.id == order_id)).mappings().first()
            return dict(final), False
    except IntegrityError:
        # Same event_id seen before: idempotent no-op.
        return get_order(engine, order_id), True
