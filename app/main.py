"""Gateway/API app: exposes the EXACT eval endpoints on one port.

Services live in services/{catalog,inventory,checkout,worker}; this module
is the thin HTTP layer (auth, rate limiting, correlation IDs, metrics).
Run: uvicorn app.main:app --host 0.0.0.0 --port 8000
OpenAPI docs: /docs
"""
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections import defaultdict, deque

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy import insert, select, update

from app import config
from app.db import catalog_read, engine, inventory, users
from app.events import process_outbox_once
from services.catalog import service as catalog
from services.checkout import service as checkout_svc
from services.inventory import service as inventory_svc
from services.inventory.service import NotFound, SoldOut
from services.waiting_room import waiting_room

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("blinkut")

from contextlib import asynccontextmanager


@asynccontextmanager
async def _lifespan(_app):
    # Sync endpoints run in Starlette's threadpool (default 40). A flash
    # spike needs more concurrent reservers than that; the DB pool (50+50)
    # and waiting room bound the real work.
    import anyio
    anyio.to_thread.current_default_thread_limiter().total_tokens = 200
    yield


app = FastAPI(title="Blinkut Flash Sale", version="0.1.0",
              description="Zero-oversell flash-sale inventory backend",
              lifespan=_lifespan)

# --- RED metrics (Rate, Errors, Duration) ---------------------------------
metrics = {"requests": 0, "errors": 0, "latency_ms_total": 0.0,
           "by_status": defaultdict(int)}

# --- Rate limiting: sliding window per client IP ---------------------------
_hits = defaultdict(deque)


@app.middleware("http")
async def observability_and_limits(request: Request, call_next):
    correlation_id = request.headers.get("X-Correlation-ID", str(uuid.uuid4()))
    start = time.time()
    client = request.client.host if request.client else "unknown"
    window = _hits[client]
    while window and window[0] < start - 60:
        window.popleft()
    if len(window) >= config.RATE_LIMIT_PER_MINUTE:
        # Spike protection: shed load cleanly instead of falling over.
        return JSONResponse(status_code=429,
                            content={"detail": "rate limited, retry later"},
                            headers={"Retry-After": "5",
                                     "X-Correlation-ID": correlation_id})
    window.append(start)
    response = await call_next(request)
    latency_ms = (time.time() - start) * 1000
    metrics["requests"] += 1
    metrics["latency_ms_total"] += latency_ms
    metrics["by_status"][response.status_code] += 1
    if response.status_code >= 500:
        metrics["errors"] += 1
    response.headers["X-Correlation-ID"] = correlation_id
    log.info(json.dumps({
        "ts": time.time(), "correlation_id": correlation_id,
        "method": request.method, "path": request.url.path,
        "status": response.status_code, "latency_ms": round(latency_ms, 2)}))
    return response


def check_auth(authorization):
    """Bearer tokens are issued by /api/eval/setup. For the eval flow a
    missing token does not block (documented); set REQUIRE_AUTH=true in a
    real deployment to enforce. A present-but-unknown token is rejected
    only when REQUIRE_AUTH is on."""
    if not config.REQUIRE_AUTH:
        return None
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "missing bearer token")
    token = authorization.split(" ", 1)[1]
    with engine.connect() as conn:
        row = conn.execute(select(users).where(
            users.c.token == token)).mappings().first()
    if not row:
        raise HTTPException(401, "invalid token")
    return row["id"]


import threading as _threading
_sync_lock = _threading.Lock()


def _sync_read_model(store_id=None):
    """Publish pending outbox events and refresh the catalog read model.

    Single-flight: under a spike, hundreds of reservers calling this at
    once would duplicate the same drain and serialise on the DB writer.
    One thread drains; the rest skip (the worker + next request catch
    any remainder — the outbox is durable, nothing is lost)."""
    if _sync_lock.acquire(blocking=False):
        try:
            process_outbox_once(engine)
        except Exception:
            pass  # outbox is durable; worker will catch up
        finally:
            _sync_lock.release()
    if store_id:
        catalog.invalidate(store_id)


# --- Request bodies (accept snake_case and camelCase) ----------------------
class ReserveBody(BaseModel):
    store_id: str = Field(validation_alias=AliasChoices("store_id", "storeId"))
    product_id: str = Field(validation_alias=AliasChoices("product_id", "productId"))
    qty: int = 1
    user_id: str | None = Field(
        default=None, validation_alias=AliasChoices("user_id", "userId"))


class CheckoutBody(BaseModel):
    reservation_id: str = Field(
        validation_alias=AliasChoices("reservation_id", "reservationId"))


class EvalSetupBody(BaseModel):
    store_id: str = Field(validation_alias=AliasChoices("store_id", "storeId"))
    product_id: str = Field(validation_alias=AliasChoices("product_id", "productId"))
    stock: int
    users: int | list = 0


# --- Endpoints --------------------------------------------------------------
@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics")
def get_metrics():
    n = metrics["requests"] or 1
    return {"requests": metrics["requests"], "errors": metrics["errors"],
            "avg_latency_ms": round(metrics["latency_ms_total"] / n, 2),
            "by_status": dict(metrics["by_status"])}


@app.get("/api/stores/{store_id}/products")
def list_products(store_id: str, authorization: str | None = Header(None)):
    check_auth(authorization)
    _sync_read_model(store_id)  # read-your-writes for the catalog
    return {"store_id": store_id,
            "products": catalog.list_products(engine, store_id)}


@app.post("/api/cart/reserve")
def reserve(body: ReserveBody, authorization: str | None = Header(None),
            x_admission_token: str | None = Header(None, alias="X-Admission-Token")):
    user_id = check_auth(authorization) or body.user_id
    # M5 waiting room: under a spike, shed to a FIFO queue with a clean
    # 429 + Retry-After + position instead of slamming the inventory row.
    queued = waiting_room.check(body.store_id, body.product_id,
                                x_admission_token)
    if queued:
        return JSONResponse(
            status_code=429,
            content={"detail": "waiting room: flash sale queue",
                     **queued},
            headers={"Retry-After": str(queued["retry_after"])})
    try:
        result = inventory_svc.reserve(engine, body.store_id, body.product_id,
                                       body.qty, user_id)
    except SoldOut:
        raise HTTPException(409, "sold out")
    except NotFound as e:
        raise HTTPException(404, str(e))
    catalog.invalidate(body.store_id)
    return result


class WaitingRoomBody(BaseModel):
    store_id: str = Field(validation_alias=AliasChoices("store_id", "storeId"))
    product_id: str = Field(validation_alias=AliasChoices("product_id", "productId"))


@app.post("/api/waiting-room/join")
def waiting_room_join(body: WaitingRoomBody):
    """Join the flash-sale queue; poll status until admitted, then call
    /api/cart/reserve with header X-Admission-Token: <queue_token>."""
    return waiting_room.join(body.store_id, body.product_id)


@app.get("/api/waiting-room/{queue_token}")
def waiting_room_status(queue_token: str):
    status = waiting_room.status(queue_token)
    if not status:
        raise HTTPException(404, "queue token not found or expired")
    return status


@app.post("/api/checkout")
def checkout(body: CheckoutBody, authorization: str | None = Header(None),
             idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    check_auth(authorization)
    try:
        order = checkout_svc.checkout(engine, body.reservation_id,
                                      idempotency_key)
    except NotFound as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"id": order["id"], "order_id": order["id"],
            "reservation_id": order["reservation_id"],
            "status": order["status"]}


@app.get("/api/orders/{order_id}")
def get_order(order_id: str, authorization: str | None = Header(None)):
    check_auth(authorization)
    order = checkout_svc.get_order(engine, order_id)
    if not order:
        raise HTTPException(404, "order not found")
    return {"id": order["id"], "order_id": order["id"],
            "reservation_id": order["reservation_id"],
            "status": order["status"]}


@app.post("/api/payments/webhook")
async def payment_webhook(request: Request):
    raw = await request.body()
    signature = request.headers.get("X-Signature", "")
    # Verify HMAC-SHA256(secret, "<t>.<raw body>") exactly as the brief says.
    parts = dict(p.split("=", 1) for p in signature.split(",") if "=" in p)
    t, v1 = parts.get("t"), parts.get("v1")
    if not t or not v1:
        raise HTTPException(401, "missing X-Signature t/v1")
    expected = hmac.new(config.PAYMENT_WEBHOOK_SECRET.encode(),
                        f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, v1):
        raise HTTPException(401, "bad webhook signature")
    payload = json.loads(raw or b"{}")
    data = payload.get("data", payload)
    event_id = str(payload.get("id") or payload.get("event_id")
                   or data.get("id") or uuid.uuid4())
    order_id = data.get("order_id") or data.get("orderId") or payload.get("order_id")
    if not order_id:
        raise HTTPException(400, "order_id missing")
    kind = str(payload.get("type") or payload.get("event")
               or data.get("status") or "").lower()
    succeeded = any(k in kind for k in ("succeed", "success", "paid", "confirm"))
    failed = any(k in kind for k in ("fail", "declin", "cancel"))
    if not (succeeded or failed):
        raise HTTPException(400, f"unknown payment event type: {kind}")
    try:
        order, duplicate = checkout_svc.handle_payment_webhook(
            engine, event_id, order_id, succeeded)
    except NotFound as e:
        raise HTTPException(404, str(e))
    return {"id": order["id"], "status": order["status"],
            "duplicate": duplicate}


@app.post("/api/eval/setup")
def eval_setup(body: EvalSetupBody):
    if not config.EVAL_MODE:
        raise HTTPException(403, "eval mode disabled (set EVAL_MODE=true)")
    count = body.users if isinstance(body.users, int) else len(body.users)
    created = []
    with engine.begin() as conn:
        existing = conn.execute(select(inventory).where(
            inventory.c.store_id == body.store_id,
            inventory.c.product_id == body.product_id)).first()
        values = dict(total=body.stock, available=body.stock, reserved=0)
        if existing:
            conn.execute(update(inventory).where(
                inventory.c.store_id == body.store_id,
                inventory.c.product_id == body.product_id).values(**values))
        else:
            conn.execute(insert(inventory).values(
                store_id=body.store_id, product_id=body.product_id, **values))
        cat = conn.execute(select(catalog_read).where(
            catalog_read.c.store_id == body.store_id,
            catalog_read.c.product_id == body.product_id)).first()
        if cat:
            conn.execute(update(catalog_read).where(
                catalog_read.c.store_id == body.store_id,
                catalog_read.c.product_id == body.product_id).values(
                available=body.stock, updated_at=time.time()))
        else:
            conn.execute(insert(catalog_read).values(
                store_id=body.store_id, product_id=body.product_id,
                available=body.stock, updated_at=time.time()))
        for _ in range(count):
            uid, token = str(uuid.uuid4()), uuid.uuid4().hex
            conn.execute(insert(users).values(id=uid, token=token))
            created.append({"id": uid, "token": token})
    catalog.invalidate(body.store_id)
    return {"store_id": body.store_id, "product_id": body.product_id,
            "stock": body.stock, "users": created}


@app.post("/api/stores")
def register_store(body: dict):
    """Register a store location (bonus: nearest-store fulfilment)."""
    from app.db import store_locations
    store_id, lat, lng = body.get("store_id"), body.get("lat"), body.get("lng")
    if not store_id or lat is None or lng is None:
        raise HTTPException(400, "store_id, lat, lng required")
    with engine.begin() as conn:
        existing = conn.execute(select(store_locations).where(
            store_locations.c.store_id == store_id)).first()
        values = dict(name=body.get("name"), lat=float(lat), lng=float(lng))
        if existing:
            conn.execute(update(store_locations).where(
                store_locations.c.store_id == store_id).values(**values))
        else:
            conn.execute(insert(store_locations).values(
                store_id=store_id, **values))
    return {"store_id": store_id, **values}


@app.get("/api/products/{product_id}/nearest")
def nearest(product_id: str, lat: float, lng: float, qty: int = 1):
    """Bonus: nearest stores that can fulfil qty of this product."""
    from app.bonus import nearest_stores
    return {"product_id": product_id,
            "stores": nearest_stores(engine, product_id, lat, lng, qty)}


@app.get("/api/ops/restock-suggestions")
def restock(window_minutes: int = 60):
    """Bonus: reorder suggestions from recent sales velocity."""
    from app.bonus import restock_suggestions
    return {"suggestions": restock_suggestions(engine, window_minutes)}


@app.get("/api/ops/dlq")
def ops_dlq():
    from app.events import list_dlq
    return {"dead_letter": list_dlq(engine)}


@app.post("/api/ops/dlq/replay")
def ops_dlq_replay(body: dict | None = None):
    """Replay dead-lettered events after a consumer fix.
    Body optional: {"event_id": "..."} to replay just one."""
    from app.events import replay_dlq
    return replay_dlq(engine, (body or {}).get("event_id"))


@app.get("/api/ops/summary")
def ops_summary():
    from app.ops import summary
    return summary(engine, metrics)


@app.post("/api/ops/ask")
def ops_ask(body: dict):
    """AI ops assistant: rule-based over real DB/metrics (app/ops.py).
    Try: 'sale summary', 'any oversell?', 'stock for store X',
    'status of order <id>', 'error rate', 'dlq', 'waiting room'."""
    from app.ops import ask
    answer, data = ask(engine, metrics, str(body.get("question", "")))
    return {"question": body.get("question"), "answer": answer, "data": data}


@app.get("/dashboard")
def dashboard():
    """M7 dashboard: RED metrics, stock, orders, events, DLQ, queue.
    Server-rendered, auto-refreshes; no JS build step to break."""
    from fastapi.responses import HTMLResponse
    from app.ops import summary
    d = summary(engine, metrics)
    m = d["metrics"]
    inv_rows = "".join(
        f"<tr><td>{r['store_id']}</td><td>{r['product_id']}</td>"
        f"<td>{r['available']}</td><td>{r['reserved']}</td><td>{r['total']}</td></tr>"
        for r in d["inventory"]) or "<tr><td colspan=5>no inventory seeded</td></tr>"
    ev_rows = "".join(
        f"<tr><td>{e['type']}</td><td>{e['aggregate']}</td>"
        f"<td>{e['published']}</td><td>{e['age_s']}s</td></tr>"
        for e in d["recent_events"]) or "<tr><td colspan=4>no events yet</td></tr>"
    html = f"""<!doctype html><html><head><title>Blinkut Flash Sale — Ops</title>
<meta http-equiv="refresh" content="5">
<style>body{{font-family:system-ui;margin:2rem;background:#0f1115;color:#e6e6e6}}
.card{{display:inline-block;background:#1a1e27;border-radius:12px;padding:1rem 1.4rem;margin:.4rem}}
.big{{font-size:1.8rem;font-weight:700}} table{{border-collapse:collapse;margin:1rem 0}}
td,th{{border:1px solid #333;padding:.35rem .8rem;text-align:left}}
.ok{{color:#4ade80}} .bad{{color:#f87171}}</style></head><body>
<h1>Blinkut Flash Sale — Ops Dashboard</h1>
<div class="card"><div class="big">{m['requests']}</div>requests</div>
<div class="card"><div class="big">{m['error_rate']:.2%}</div>error rate</div>
<div class="card"><div class="big">{m['avg_latency_ms']}ms</div>avg latency</div>
<div class="card"><div class="big">{d['orders']['CONFIRMED']}</div>orders confirmed</div>
<div class="card"><div class="big">{d['reservations']['ACTIVE']}</div>active reservations</div>
<div class="card"><div class="big">{d['outbox_pending']}</div>outbox pending</div>
<div class="card"><div class="big">{d['outbox_dead']}</div>DLQ events</div>
<p>Oversell violations: <b class="{'bad' if d['oversell_violations'] else 'ok'}">
{len(d['oversell_violations'])}</b> · Waiting room: {d['waiting_room']}
· By status: {m['by_status']}</p>
<h2>Inventory (source of truth)</h2>
<table><tr><th>store</th><th>product</th><th>available</th><th>reserved</th><th>total</th></tr>{inv_rows}</table>
<h2>Recent events (outbox)</h2>
<table><tr><th>type</th><th>aggregate</th><th>published</th><th>age</th></tr>{ev_rows}</table>
<p>Ask the ops assistant: POST /api/ops/ask {{"question": "any oversell?"}}</p>
</body></html>"""
    return HTMLResponse(html)
