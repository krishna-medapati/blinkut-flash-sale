"""Bonus: nearest-store fulfilment + restock suggestions."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_nearest_store_with_stock_first():
    # Two stores near Vijayawada; far store has stock, near store sold out
    # of qty=5, mid store can fulfil.
    for store, lat, lng, stock in [
            ("s-near", 16.5062, 80.6480, 2),
            ("s-mid", 16.52, 80.66, 10),
            ("s-far", 17.3850, 78.4867, 10)]:  # Hyderabad
        client.post("/api/stores", json={
            "store_id": store, "lat": lat, "lng": lng})
        client.post("/api/eval/setup", json={
            "store_id": store, "product_id": "p-bonus",
            "stock": stock, "users": 0})
    r = client.get("/api/products/p-bonus/nearest",
                   params={"lat": 16.5062, "lng": 80.6480, "qty": 5})
    stores = r.json()["stores"]
    assert [s["store_id"] for s in stores] == ["s-mid", "s-far"]
    assert stores[0]["distance_km"] < stores[1]["distance_km"]


def test_restock_suggestions_from_velocity():
    client.post("/api/eval/setup", json={
        "store_id": "s-restock", "product_id": "p1", "stock": 10, "users": 0})
    for _ in range(4):
        client.post("/api/cart/reserve", json={
            "store_id": "s-restock", "product_id": "p1"})
    r = client.get("/api/ops/restock-suggestions",
                   params={"window_minutes": 60})
    sug = [s for s in r.json()["suggestions"]
           if s["store_id"] == "s-restock"]
    assert sug and sug[0]["sold_in_window"] == 4
    assert sug[0]["available"] == 6
    assert sug[0]["suggested_reorder_qty"] > 0
    assert sug[0]["hours_of_stock_left"] is not None
