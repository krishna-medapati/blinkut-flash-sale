# Architecture — Blinkut Flash Sale

## Problem in one line

During a flash sale, thousands of users race for limited stock per store.
The system must never oversell, must survive flaky/delayed payment webhooks,
and must degrade gracefully under a ~100x spike instead of falling over.

## Services (implemented, one repo)

```
                ┌──────────────── gateway (app/main.py) ────────────────┐
 client ───────►│ auth · rate limit 429 · correlation IDs · RED metrics │
                └──┬──────────────┬────────────────┬────────────────────┘
                   ▼              ▼                ▼
             catalog/read    inventory        checkout (saga)
             CQRS + cache    source of truth  order + webhook
                   ▲              │                │
                   │        transactional outbox (same DB tx)
                   │              ▼
                   └──── worker: publish → Redis Streams,
                         update read model, expire reservations
```

1. **Catalog / read service** (`services/catalog`) — CQRS read model
   (`catalog_read` table) + 5s in-memory cache, invalidated on stock change.
2. **Inventory service** (`services/inventory`) — source of truth per
   (store, product). Reserve/confirm/release with TTL.
3. **Checkout service** (`services/checkout`) — saga: reserve → order
   `PENDING_PAYMENT` → webhook confirms or compensates (stock returned).
4. **Event backbone** — transactional outbox table + Redis Streams
   (fallback: log/apply locally when no broker, so dev needs no Redis).
5. **Worker** (`services/worker`) — publishes outbox, updates read model,
   expires reservations. Idempotent via `processed_events`, backpressure
   via adaptive batch/sleep + failure backoff.
6. **Waiting room** (`services/waiting_room.py`) — FIFO admission control
   for hot products; **ops** (`app/ops.py`, `/dashboard`, `/api/ops/ask`)
   answers from real DB state; **bonus** (`app/bonus.py`) nearest-store
   haversine + restock velocity.

Stack: Python/FastAPI, Postgres in production, SQLite locally (same
SQLAlchemy schema), Docker Compose (api + worker + postgres + redis).

## Key decisions to defend in the walkthrough

- **Consistency model:** strong consistency only where stock/money is
  decided (inventory row, order status); eventual consistency for catalog
  reads (read model updated from events).
- **Hardest race — last unit:** solved in the database, not the app.
  One atomic `UPDATE ... SET available=available-:qty
  WHERE available>=:qty`; rowcount 1 = reserved, 0 = clean 409. No
  read-then-write, no app lock. Proven by a 50-thread test (stock 10 →
  exactly 10 succeed).
- **Idempotency, layered:** checkout `Idempotency-Key` → same order;
  webhook `event_id` primary key → duplicate delivery is a no-op; atomic
  status transitions (`WHERE status='PENDING_PAYMENT'`) → even distinct
  events cannot double-confirm or double-release.
- **No dual writes:** state change + outbox row commit in one transaction;
  the worker publishes afterwards. Broker down = events wait in the
  outbox, nothing is lost. Consumers check `processed_events`, so
  replaying the log rebuilds the read model safely.
- **Broker choice:** Redis Streams — already needed for cache/rate
  limiting, consumer groups + replay, far simpler to run free than Kafka
  at this scale. Trade-off: weaker partitioning/retention than Kafka;
  ordering is per aggregate (`store:product`) via outbox sequence.
- **Spike protection:** per-client sliding-window rate limit → 429 +
  `Retry-After`; FIFO **waiting room** per flash product once demand
  crosses a threshold (admission tokens with TTL, concurrency +
  admissions/sec caps, queue position in the 429); worker backpressure
  (adaptive batch/sleep, exponential failure backoff); short-TTL catalog
  cache with explicit invalidation on stock change. Waiting-room state
  is in-memory for the single-instance deployment; multi-instance moves
  the queue to a Redis sorted set, same contract.
- **Failure handling / DLQ:** each outbox event processes in its own
  transaction. Broker down → events wait in the durable outbox and drain
  on recovery. Poison consumer → attempts counted, event parked in the
  dead-letter table (`published=2`) after 3 tries so the log keeps
  flowing; `POST /api/ops/dlq/replay` re-queues after a fix. Chaos-tested.
- **What breaks first at 10x:** the single inventory row per hot product
  (row-lock contention) and DB connections. Measured locally (SQLite,
  shared box): 200 VUs/stock 100 → 67 rps, p95 2.7s, zero oversell;
  sequential reserve ≈9ms. Next steps: Postgres (row locks only),
  partition stock into shards per product, waiting-room admission
  already bounds writers, read replicas for catalog.

## Data model

- `inventory(store_id, product_id, total, available, reserved)` PK pair
- `reservations(id, store_id, product_id, qty, user_id, status, expires_at)`
  status: `ACTIVE → CONFIRMED | RELEASED | EXPIRED`
- `orders(id, reservation_id UNIQUE, status, idempotency_key UNIQUE)`
  status: `PENDING_PAYMENT → CONFIRMED | PAYMENT_FAILED`
- `outbox_events(id, event_type, aggregate_id, payload JSON, published)`
- `processed_events(event_id, consumer)` PK pair — consumer idempotency
- `webhook_events(event_id)` PK — webhook idempotency
- `catalog_read(store_id, product_id, available, updated_at)` — CQRS model
- `users(id, token)` — eval-issued bearer tokens
- `dead_letter_events(event_id, type, aggregate, payload, error, attempts, replayed_at)`
- `store_locations(store_id, name, lat, lng)` — nearest-store bonus

## Event schemas

All events: `{event_id, type, aggregate_id: "<store>:<product>", payload}`.
Ordering guaranteed per aggregate by outbox insertion order.

| Event | Payload |
| --- | --- |
| `inventory.reserved` | store_id, product_id, reservation_id, qty, available |
| `inventory.released` | store_id, product_id, reservation_id, qty, reason (`ttl_expired`/`payment_failed`), available |
| `order.created` | store_id, product_id, order_id, reservation_id, available |
| `order.confirmed` | store_id, product_id, order_id, available |

## Indexes, pooling, hot-SKU strategy

- Inventory reserve is a primary-key point update on
  `(store_id, product_id)` — never a scan. Supporting indexes:
  `reservations(status, expires_at)` for the TTL sweep,
  `outbox_events(published, created_at)` for drain order,
  `orders(status, created_at)`, `catalog_read(product_id)`, plus unique
  idempotency keys on reserve/checkout. Created idempotently on boot for
  already-deployed databases.
- Connection pool 50 + 50 overflow, `pool_pre_ping`, 30s timeout; the
  waiting room bounds concurrent writers well below pool exhaustion.
- Hot SKU today: waiting-room admission (concurrency + admissions/sec
  caps) in front of the atomic UPDATE. Next step at larger scale: shard
  stock per product and/or a Redis admission counter — as a shedder,
  never as source of truth.

## Health, readiness, shutdown

`GET /health` = liveness (no DB). `GET /ready` = DB reachable and not
shutting down (503 otherwise) for load-balancer routing. On shutdown the
app stops admitting new work (503 + Retry-After, probes stay up), drains
the outbox once, and disposes the pool; uvicorn drains in-flight requests.
