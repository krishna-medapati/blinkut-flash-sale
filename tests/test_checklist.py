"""Checklist 4/10/13: reserve idempotency, readiness, percentile metrics,
landing page. (Checkout idempotency, TTL, webhook compensation, waiting
room and outbox/DLQ are covered in test_core/test_spike/test_dlq_chaos.)"""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _seed(store, stock=5):
    r = client.post("/api/eval/setup", json={
        "store_id": store, "product_id": "p1", "stock": stock, "users": 1})
    assert r.status_code == 200
    return r.json()["users"][0]["token"]


def test_reserve_idempotency_key_no_double_reserve():
    token = _seed("s-idem-reserve", stock=5)
    h = {"Authorization": f"Bearer {token}", "Idempotency-Key": "reserve-key-1"}
    body = {"store_id": "s-idem-reserve", "product_id": "p1", "qty": 2}
    first = client.post("/api/cart/reserve", json=body, headers=h)
    assert first.status_code == 200
    retry = client.post("/api/cart/reserve", json=body, headers=h)
    assert retry.status_code == 200
    assert retry.json()["reservation_id"] == first.json()["reservation_id"]
    products = client.get("/api/stores/s-idem-reserve/products").json()
    assert products["products"][0]["available"] == 3  # decremented once
    # Same key, different request -> conflict, not a silent second reserve.
    clash = client.post("/api/cart/reserve",
                        json={**body, "qty": 1}, headers=h)
    assert clash.status_code == 409


def test_ready_and_landing_and_percentiles():
    ready = client.get("/ready")
    assert ready.status_code == 200 and ready.json()["status"] == "ready"
    root = client.get("/")
    assert root.status_code == 200 and "never oversell" in root.text
    assert "/dashboard" in root.text
    metrics = client.get("/metrics").json()
    for key in ("p50_latency_ms", "p95_latency_ms", "p99_latency_ms"):
        assert key in metrics
    assert metrics["p99_latency_ms"] >= metrics["p50_latency_ms"]
