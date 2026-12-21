"""Payment arrives AFTER the hold expired. Stock was already returned, so
the webhook must not touch stock again (no negative reserved, no double
release, no resale of paid stock) and a late success must flag a refund."""
import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.db import engine, inventory, orders, outbox, reservations
from app.main import app
from services.inventory.service import (fail_orders_with_expired_holds,
                                        release_expired)

client = TestClient(app)
SECRET = "whsec_aiopen_r2_test"


def _hook(event_id, order_id, kind):
    raw = json.dumps({"id": event_id, "type": kind,
                      "data": {"order_id": order_id}}).encode()
    t = str(int(time.time()))
    sig = hmac.new(SECRET.encode(), f"{t}.".encode() + raw,
                   hashlib.sha256).hexdigest()
    return client.post("/api/payments/webhook", content=raw, headers={
        "X-Signature": f"t={t},v1={sig}", "Content-Type": "application/json"})


def _order_with_expired_hold(store, stock=5, qty=2):
    client.post("/api/eval/setup", json={"store_id": store, "product_id": "p",
                                         "stock": stock, "users": 1})
    rid = client.post("/api/cart/reserve", json={
        "store_id": store, "product_id": "p", "qty": qty}).json()["reservation_id"]
    oid = client.post("/api/checkout", json={"reservation_id": rid}).json()["id"]
    with engine.begin() as c:
        c.execute(update(reservations).where(reservations.c.id == rid).values(
            expires_at=time.time() - 1))
    release_expired(engine, force=True)
    return oid


def _row(store):
    with engine.connect() as c:
        return tuple(c.execute(select(inventory.c.available, inventory.c.reserved,
                                      inventory.c.total).where(
            inventory.c.store_id == store)).first())


def _status(oid):
    with engine.connect() as c:
        return c.execute(select(orders.c.status).where(
            orders.c.id == oid)).scalar()


def test_expiry_fails_the_pending_order():
    oid = _order_with_expired_hold("s-late0")
    assert _status(oid) == "PAYMENT_FAILED"
    assert _row("s-late0") == (5, 0, 5)


def test_late_success_does_not_confirm_or_corrupt_stock_and_flags_refund():
    oid = _order_with_expired_hold("s-late1")
    r = _hook("evt-late-ok", oid, "payment.succeeded")
    assert r.status_code == 200
    assert _status(oid) == "PAYMENT_FAILED"      # never CONFIRMED
    assert _row("s-late1") == (5, 0, 5)          # reserved not negative
    with engine.connect() as c:
        kinds = [x[0] for x in c.execute(select(outbox.c.event_type).where(
            outbox.c.aggregate_id == "s-late1:p"))]
    assert "payment.refund_required" in kinds


def test_late_failure_does_not_release_stock_twice():
    oid = _order_with_expired_hold("s-late2")
    r = _hook("evt-late-fail", oid, "payment.failed")
    assert r.status_code == 200
    assert _row("s-late2") == (5, 0, 5)          # available never > total


def test_safety_net_fails_legacy_pending_orders():
    oid = _order_with_expired_hold("s-late3")
    with engine.begin() as c:                    # simulate pre-fix legacy row
        c.execute(update(orders).where(orders.c.id == oid).values(
            status="PENDING_PAYMENT"))
    assert fail_orders_with_expired_holds(engine) >= 1
    assert _status(oid) == "PAYMENT_FAILED"
