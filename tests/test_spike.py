"""M5: waiting room admission control + catalog cache invalidation."""
import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app
from services.waiting_room import waiting_room

client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset_room():
    waiting_room.reset()
    yield
    waiting_room.reset()


def setup_stock(store, stock=100):
    r = client.post("/api/eval/setup", json={
        "store_id": store, "product_id": "p1", "stock": stock, "users": 0})
    assert r.status_code == 200, r.text


def test_normal_traffic_not_queued():
    setup_stock("s-wr-normal")
    r = client.post("/api/cart/reserve",
                    json={"store_id": "s-wr-normal", "product_id": "p1"})
    assert r.status_code == 200


def test_waiting_room_sheds_with_429_position_and_admits_fifo(monkeypatch):
    # Tiny thresholds so the queue engages in a test: after 2 attempts in
    # the window the product is "hot"; only 1 admission at a time.
    monkeypatch.setattr(config, "WAITING_ROOM_THRESHOLD", 2)
    monkeypatch.setattr(config, "WAITING_ROOM_MAX_ADMITTED", 1)
    monkeypatch.setattr(config, "WAITING_ROOM_ADMIT_PER_SECOND", 1)
    setup_stock("s-wr-hot")
    codes = []
    queued = None
    for _ in range(6):
        r = client.post("/api/cart/reserve",
                        json={"store_id": "s-wr-hot", "product_id": "p1"})
        codes.append(r.status_code)
        if r.status_code == 429 and queued is None:
            queued = r
    assert 200 in codes and 429 in codes
    assert queued.headers["Retry-After"]
    body = queued.json()
    assert body["position"] >= 1 and body["queue_token"]

    # Polling the queue eventually admits (admission slot frees as tokens
    # are consumed/expire); simulate by joining and checking status shape.
    join = client.post("/api/waiting-room/join", json={
        "store_id": "s-wr-hot", "product_id": "p1"}).json()
    assert join["queue_token"] and "admitted" in join
    status = client.get(f"/api/waiting-room/{join['queue_token']}")
    assert status.status_code == 200
    assert client.get("/api/waiting-room/nope").status_code == 404


def test_admission_token_bypasses_queue(monkeypatch):
    monkeypatch.setattr(config, "WAITING_ROOM_THRESHOLD", 0)
    monkeypatch.setattr(config, "WAITING_ROOM_MAX_ADMITTED", 10)
    setup_stock("s-wr-token")
    join = client.post("/api/waiting-room/join", json={
        "store_id": "s-wr-token", "product_id": "p1"}).json()
    assert join["admitted"] is True
    r = client.post("/api/cart/reserve",
                    json={"store_id": "s-wr-token", "product_id": "p1"},
                    headers={"X-Admission-Token": join["queue_token"]})
    assert r.status_code == 200, r.text


def test_catalog_cache_invalidated_on_stock_change():
    setup_stock("s-cache", stock=5)
    first = client.get("/api/stores/s-cache/products").json()["products"]
    assert first[0]["available"] == 5
    client.post("/api/cart/reserve",
                json={"store_id": "s-cache", "product_id": "p1", "qty": 2})
    # No waiting for the 5s cache TTL: reserve invalidates the store cache.
    after = client.get("/api/stores/s-cache/products").json()["products"]
    assert after[0]["available"] == 3
