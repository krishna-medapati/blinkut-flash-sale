import hashlib
import hmac
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.db import engine, inventory, reservations
from app.main import app
from services.inventory.service import SoldOut, release_expired, reserve

client = TestClient(app)
SECRET = "whsec_aiopen_r2_test"


def setup_stock(store, product, stock, users=5):
    r = client.post("/api/eval/setup", json={
        "store_id": store, "product_id": product, "stock": stock,
        "users": users})
    assert r.status_code == 200, r.text
    return r.json()


def signed_webhook(payload):
    raw = json.dumps(payload).encode()
    t = str(int(time.time()))
    sig = hmac.new(SECRET.encode(), f"{t}.".encode() + raw,
                   hashlib.sha256).hexdigest()
    return client.post("/api/payments/webhook", content=raw,
                       headers={"X-Signature": f"t={t},v1={sig}",
                                "Content-Type": "application/json"})


def test_happy_path_eval_reserve_checkout_webhook_confirmed():
    data = setup_stock("s-happy", "p1", stock=3, users=2)
    token = data["users"][0]["token"]
    r = client.post("/api/cart/reserve",
                    json={"store_id": "s-happy", "product_id": "p1", "qty": 1},
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    rid = r.json()["reservation_id"]

    r = client.post("/api/checkout", json={"reservation_id": rid},
                    headers={"Idempotency-Key": "key-happy-1"})
    assert r.status_code == 200, r.text
    order_id = r.json()["id"]
    assert r.json()["status"] == "PENDING_PAYMENT"

    r = signed_webhook({"id": "evt-happy-1", "type": "payment.succeeded",
                        "data": {"order_id": order_id}})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "CONFIRMED"

    r = client.get(f"/api/orders/{order_id}")
    assert r.json()["status"] == "CONFIRMED"

    r = client.get("/api/stores/s-happy/products")
    assert r.json()["products"][0]["available"] == 2


def test_zero_oversell_under_concurrency():
    setup_stock("s-race", "p1", stock=10, users=0)
    results = {"ok": 0, "sold_out": 0}
    lock = threading.Lock()

    def attempt():
        try:
            reserve(engine, "s-race", "p1", qty=1)
            with lock:
                results["ok"] += 1
        except SoldOut:
            with lock:
                results["sold_out"] += 1

    threads = [threading.Thread(target=attempt) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == {"ok": 10, "sold_out": 40}
    with engine.connect() as conn:
        row = conn.execute(select(inventory).where(
            inventory.c.store_id == "s-race")).mappings().first()
    assert row["available"] == 0 and row["reserved"] == 10


def test_sold_out_returns_409():
    setup_stock("s-empty", "p1", stock=0, users=0)
    r = client.post("/api/cart/reserve",
                    json={"store_id": "s-empty", "product_id": "p1"})
    assert r.status_code == 409


def test_idempotent_checkout_same_key_same_order():
    setup_stock("s-idem", "p1", stock=5, users=0)
    rid = client.post("/api/cart/reserve", json={
        "store_id": "s-idem", "product_id": "p1"}).json()["reservation_id"]
    a = client.post("/api/checkout", json={"reservation_id": rid},
                    headers={"Idempotency-Key": "same-key"}).json()
    b = client.post("/api/checkout", json={"reservation_id": rid},
                    headers={"Idempotency-Key": "same-key"}).json()
    assert a["id"] == b["id"]


def test_webhook_bad_signature_rejected():
    r = client.post("/api/payments/webhook",
                    content=b'{"id":"e1","type":"payment.succeeded","data":{"order_id":"x"}}',
                    headers={"X-Signature": "t=1,v1=deadbeef",
                             "Content-Type": "application/json"})
    assert r.status_code == 401


def test_double_webhook_no_double_confirm_and_failure_compensates():
    setup_stock("s-hook", "p1", stock=2, users=0)
    rid = client.post("/api/cart/reserve", json={
        "store_id": "s-hook", "product_id": "p1"}).json()["reservation_id"]
    oid = client.post("/api/checkout", json={"reservation_id": rid},
                      headers={"Idempotency-Key": "k-hook"}).json()["id"]
    payload = {"id": "evt-dup-1", "type": "payment.succeeded",
               "data": {"order_id": oid}}
    first = signed_webhook(payload).json()
    second = signed_webhook(payload).json()
    assert first["status"] == "CONFIRMED" and first["duplicate"] is False
    assert second["status"] == "CONFIRMED" and second["duplicate"] is True

    # Payment failure returns stock (compensation).
    rid2 = client.post("/api/cart/reserve", json={
        "store_id": "s-hook", "product_id": "p1"}).json()["reservation_id"]
    oid2 = client.post("/api/checkout", json={"reservation_id": rid2},
                       headers={"Idempotency-Key": "k-hook-2"}).json()["id"]
    r = signed_webhook({"id": "evt-fail-1", "type": "payment.failed",
                        "data": {"order_id": oid2}})
    assert r.json()["status"] == "PAYMENT_FAILED"
    products = client.get("/api/stores/s-hook/products").json()["products"]
    assert products[0]["available"] == 1  # 2 - 1 confirmed, failed one returned


def test_reservation_ttl_release_returns_stock():
    setup_stock("s-ttl", "p1", stock=1, users=0)
    rid = client.post("/api/cart/reserve", json={
        "store_id": "s-ttl", "product_id": "p1"}).json()["reservation_id"]
    # Force expiry, then run the compensation sweep.
    with engine.begin() as conn:
        conn.execute(update(reservations).where(reservations.c.id == rid)
                     .values(expires_at=time.time() - 1))
    assert release_expired(engine, force=True) >= 1
    # Stock is back: a new reservation succeeds.
    r = client.post("/api/cart/reserve",
                    json={"store_id": "s-ttl", "product_id": "p1"})
    assert r.status_code == 200, r.text


def test_health_and_metrics():
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/metrics").json()["requests"] >= 1
