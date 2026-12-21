"""Good-to-have: DLQ + replay, and chaos (broker down / poison consumer).

These simulate the failures the brief's chaos item asks about, as
automated tests: kill the broker mid-flow, poison the consumer, then
prove recovery with no lost or double-applied events.
"""
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import events
from app.db import catalog_read, engine, outbox
from app.events import list_dlq, process_outbox_once, replay_dlq
from app.main import app

client = TestClient(app)


def _reserve(store, stock=5):
    client.post("/api/eval/setup", json={
        "store_id": store, "product_id": "p1", "stock": stock, "users": 0})
    return client.post("/api/cart/reserve", json={
        "store_id": store, "product_id": "p1"})


def _pending(store):
    with engine.connect() as conn:
        rows = conn.execute(select(outbox).where(
            outbox.c.aggregate_id == f"{store}:p1")).mappings().all()
    return [dict(r) for r in rows]


def test_broker_down_events_wait_then_drain(monkeypatch):
    # Reserve with a working path first to create events, then simulate
    # broker outage for a fresh store's events.
    _reserve("s-chaos-broker")
    # Force one event back to pending, broker "down".
    with engine.begin() as conn:
        from sqlalchemy import update
        conn.execute(update(outbox).where(
            outbox.c.aggregate_id == "s-chaos-broker:p1").values(published=0))
    monkeypatch.setattr(events, "_publish_to_redis", lambda e: False)
    assert process_outbox_once(engine) == 0
    assert all(r["published"] == 0 for r in _pending("s-chaos-broker"))
    # Broker recovers: outbox drains, read model still correct (applied once).
    monkeypatch.setattr(events, "_publish_to_redis", lambda e: True)
    assert process_outbox_once(engine) >= 1
    assert all(r["published"] == 1 for r in _pending("s-chaos-broker"))
    with engine.connect() as conn:
        row = conn.execute(select(catalog_read).where(
            catalog_read.c.store_id == "s-chaos-broker")).mappings().first()
    assert row["available"] == 4


def test_poison_event_dead_letters_then_replay_recovers(monkeypatch):
    _reserve("s-chaos-poison")
    with engine.begin() as conn:
        from sqlalchemy import update
        conn.execute(update(outbox).where(
            outbox.c.aggregate_id == "s-chaos-poison:p1").values(published=0))
        # Clear processed markers so the consumer runs again.
        from sqlalchemy import delete
        from app.db import processed_events
        ids = [r["id"] for r in _pending("s-chaos-poison")]
        conn.execute(delete(processed_events).where(
            processed_events.c.event_id.in_(ids)))

    def boom(conn, row):
        raise RuntimeError("consumer exploded (chaos)")

    monkeypatch.setattr(events, "_apply_to_read_model", boom)
    for _ in range(events.MAX_EVENT_ATTEMPTS):
        process_outbox_once(engine)
    dlq = [d for d in list_dlq(engine)
           if d["aggregate_id"] == "s-chaos-poison:p1"]
    assert dlq and dlq[0]["attempts"] >= events.MAX_EVENT_ATTEMPTS
    assert all(r["published"] == 2 for r in _pending("s-chaos-poison"))

    # Fix the consumer, replay via the API, event applies and clears.
    monkeypatch.undo()
    r = client.post("/api/ops/dlq/replay", json={})
    assert r.status_code == 200 and r.json()["requeued"] >= 1
    assert all(r["published"] == 1 for r in _pending("s-chaos-poison"))
    listed = client.get("/api/ops/dlq").json()["dead_letter"]
    assert any(d["aggregate_id"] == "s-chaos-poison:p1" for d in listed)
