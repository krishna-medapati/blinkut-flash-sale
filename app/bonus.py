"""Bonus features: nearest-store fulfilment + restock suggestions.

Nearest store: haversine distance from the customer to every store that
actually has stock, sorted ascending — fulfil from the closest dark
store that can satisfy the quantity, instead of failing the order when
the home store is sold out.

Restock: sales velocity per (store, product) from reservations in a
recent window -> hours of stock left at that rate -> suggested reorder
quantity to cover the next 24h. Simple, explainable, data-backed.
"""
import math
import time

from sqlalchemy import func, select

from app.db import inventory, reservations, store_locations


def haversine_km(lat1, lng1, lat2, lng2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest_stores(engine, product_id, lat, lng, qty=1):
    with engine.connect() as conn:
        rows = conn.execute(
            select(inventory, store_locations.c.name,
                   store_locations.c.lat, store_locations.c.lng)
            .join(store_locations,
                  store_locations.c.store_id == inventory.c.store_id)
            .where(inventory.c.product_id == product_id,
                   inventory.c.available >= qty)).mappings().all()
    out = [{"store_id": r["store_id"], "name": r["name"],
            "available": r["available"],
            "distance_km": round(haversine_km(lat, lng, r["lat"], r["lng"]), 2)}
           for r in rows]
    return sorted(out, key=lambda x: x["distance_km"])


def restock_suggestions(engine, window_minutes=60, cover_hours=24):
    since = time.time() - window_minutes * 60
    with engine.connect() as conn:
        sold = conn.execute(
            select(reservations.c.store_id, reservations.c.product_id,
                   func.sum(reservations.c.qty).label("qty"))
            .where(reservations.c.created_at >= since,
                   reservations.c.status.in_(("ACTIVE", "CONFIRMED")))
            .group_by(reservations.c.store_id, reservations.c.product_id)
        ).mappings().all()
        inv = {(r["store_id"], r["product_id"]): r["available"]
               for r in conn.execute(select(inventory)).mappings()}
    out = []
    for r in sold:
        velocity_per_hour = r["qty"] / (window_minutes / 60)
        available = inv.get((r["store_id"], r["product_id"]), 0)
        hours_left = (available / velocity_per_hour) if velocity_per_hour else None
        suggested = max(0, math.ceil(velocity_per_hour * cover_hours - available))
        out.append({
            "store_id": r["store_id"], "product_id": r["product_id"],
            "sold_in_window": r["qty"], "window_minutes": window_minutes,
            "velocity_per_hour": round(velocity_per_hour, 2),
            "available": available,
            "hours_of_stock_left": round(hours_left, 2) if hours_left is not None else None,
            "suggested_reorder_qty": suggested})
    return sorted(out, key=lambda x: x["hours_of_stock_left"] or 1e9)
