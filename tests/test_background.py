"""In-process maintenance loop (Render free tier has no separate worker):
TTL reservations expire and the outbox drains with NO incoming requests.
Also guards the eval/setup reset against the stock-inflation hole."""
import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.db import engine, inventory, outbox, reservations
from app.main import _maintenance_loop, app
from services.inventory.service import release_expired, reserve

client = TestClient(app)


def _setup(store, product, stock):
    r = client.post("/api/eval/setup", json={
        "store_id": store, "product_id": product, "stock": stock, "users": 1})
    assert r.status_code == 200, r.text


def _stock(store, product):
    with engine.connect() as c:
        return c.execute(select(inventory.c.available, inventory.c.reserved,
                                inventory.c.total).where(
            inventory.c.store_id == store,
            inventory.c.product_id == product)).first()


def test_loop_expires_reservation_and_drains_outbox_without_traffic():
    _setup("s-bg", "p-bg", 5)
    res = reserve(engine, "s-bg", "p-bg", 2)
    with engine.begin() as c:  # force the hold to be already expired
        c.execute(update(reservations).where(
            reservations.c.id == res["reservation_id"]).values(
            expires_at=time.time() - 1))
    stop = threading.Event()
    t = threading.Thread(target=_maintenance_loop, args=(stop,), daemon=True)
    t.start()
    deadline = time.time() + 5
    while time.time() < deadline:
        with engine.connect() as c:
            pending = c.execute(select(func.count()).select_from(outbox)
                                .where(outbox.c.published == 0)).scalar()
        if _stock("s-bg", "p-bg")[0] == 5 and pending == 0:
            break
        time.sleep(0.1)
    stop.set()
    t.join(timeout=3)
    assert _stock("s-bg", "p-bg") == (5, 0, 5)  # stock returned once
    assert pending == 0                          # outbox fully drained


def test_eval_setup_reset_does_not_let_old_hold_inflate_stock():
    _setup("s-reset", "p-reset", 10)
    res = reserve(engine, "s-reset", "p-reset", 4)
    _setup("s-reset", "p-reset", 10)             # re-seed while hold is live
    with engine.begin() as c:                    # old hold now times out
        c.execute(update(reservations).where(
            reservations.c.id == res["reservation_id"]).values(
            expires_at=time.time() - 1))
    release_expired(engine, force=True)
    avail, reserved, total = _stock("s-reset", "p-reset")
    assert (avail, reserved, total) == (10, 0, 10)  # never > total
