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

app = FastAPI(title="Blinkut Flash Sale", version="0.1.0",
              description="Zero-oversell flash-sale inventory backend")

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


def _sync_read_model(store_id=None):
    """Publish pending outbox events (Redis Streams if configured) and
    refresh the catalog read model; invalidate cache for the store."""
    try:
        process_outbox_once(engine)
    except Exception:
        pass  # outbox is durable; worker will catch up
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
    _sync_read_model(body.store_id)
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
    _sync_read_model()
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
    _sync_read_model()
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


@app.post("/api/ops/ask")
def ops_ask(body: dict):
    """AI-ops v1: rule-based answers over live metrics/state (no external
    LLM needed, so it works on the free deployment). Question examples:
    'how many orders confirmed?', 'error rate?', 'stock for store X?'"""
    q = str(body.get("question", "")).lower()
    from sqlalchemy import func
    from app.db import orders as orders_t, reservations as res_t
    with engine.connect() as conn:
        confirmed = conn.execute(select(func.count()).select_from(orders_t)
                                 .where(orders_t.c.status == "CONFIRMED")).scalar()
        pending = conn.execute(select(func.count()).select_from(orders_t)
                               .where(orders_t.c.status == "PENDING_PAYMENT")).scalar()
        active_res = conn.execute(select(func.count()).select_from(res_t)
                                  .where(res_t.c.status == "ACTIVE")).scalar()
    answer = (f"orders confirmed={confirmed}, pending_payment={pending}, "
              f"active_reservations={active_res}, "
              f"requests={metrics['requests']}, errors={metrics['errors']}")
    return {"question": body.get("question"), "answer": answer}
