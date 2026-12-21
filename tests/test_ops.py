"""M7: dashboard + data-backed ops assistant."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _seed_and_order():
    client.post("/api/eval/setup", json={
        "store_id": "s-ops", "product_id": "p1", "stock": 4, "users": 0})
    rid = client.post("/api/cart/reserve", json={
        "store_id": "s-ops", "product_id": "p1"}).json()["reservation_id"]
    oid = client.post("/api/checkout", json={"reservation_id": rid},
                      headers={"Idempotency-Key": "k-ops"}).json()["id"]
    return oid


def test_dashboard_renders_metrics_and_stock():
    _seed_and_order()
    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "Ops Dashboard" in r.text and "s-ops" in r.text
    assert "Oversell violations" in r.text


def test_ops_summary_shape():
    d = client.get("/api/ops/summary").json()
    assert d["oversell_violations"] == []
    assert "requests" in d["metrics"] and "waiting_room" in d


def test_ops_ask_answers_from_real_data():
    oid = _seed_and_order()
    a = client.post("/api/ops/ask",
                    json={"question": f"status of order {oid}"}).json()
    assert "PENDING_PAYMENT" in a["answer"]

    a = client.post("/api/ops/ask", json={"question": "any oversell?"}).json()
    assert "No oversell" in a["answer"]

    a = client.post("/api/ops/ask",
                    json={"question": "stock for store s-ops"}).json()
    assert "s-ops/p1" in a["answer"] and "available=" in a["answer"]

    a = client.post("/api/ops/ask", json={"question": "sale summary"}).json()
    assert "confirmed=" in a["answer"] and a["data"]["orders"]

    a = client.post("/api/ops/ask", json={"question": "error rate"}).json()
    assert "Error rate" in a["answer"]
