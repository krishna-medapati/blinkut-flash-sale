# Blinkut Flash Sale — Zero-Oversell Inventory Backend

India AI Open Round 2 · Software Engineer (Backend) · Scale

Backend for a festival flash sale: 500 dark stores, 50,000 units of 20 hot
products, ~100x traffic spike, flaky payments — and stock that is never
oversold. No store may sell more than it has.

Stack: Python + FastAPI, Postgres in production (SQLite locally),
Redis Streams broker (graceful fallback), Docker Compose.

## Status

Day 1 (21 Dec 2026): core + waiting room + dashboard/AI ops + DLQ/chaos +
bonus endpoints + deployment blueprint. **19 pytest tests passing.**

| Item | Status |
| --- | --- |
| M1 Services & contracts (OpenAPI at `/docs`, event schemas, auth, one-command run) | Done |
| M2 Inventory: reserve/confirm/release with TTL, zero oversell | Done, concurrency-tested |
| M3 Checkout saga + idempotent checkout/webhooks | Done, tested |
| M4 Outbox, idempotent consumers, replayable read model, DLQ + replay | Done, chaos-tested |
| M5 Spike protection: rate limits, waiting room admission, worker backpressure, cache invalidation | Done, tested |
| M6 Load test (k6 + Python equivalent in `loadtest/`) | Local numbers below; rerun on deployment |
| M7 Observability: JSON logs, correlation IDs, `/metrics`, `/dashboard`, AI ops | Done |
| G1/G2 Chaos test + DLQ replay tool | Done (`tests/test_dlq_chaos.py`, `loadtest/chaos.md`) |
| Bonus: nearest-store fulfilment, restock suggestions | Done |
| Deployment | Live: https://blinkut-flash-sale.onrender.com (Render free, verified eval flow 21 Dec) |

## API contract (exact endpoints)

- `GET /api/stores/:storeId/products`
- `POST /api/cart/reserve` `{store_id, product_id, qty}` → `{reservation_id}`;
  409 sold out, 429 + `Retry-After` + queue position when in waiting room
  (then poll `/api/waiting-room/{token}`, retry with `X-Admission-Token`)
- `POST /api/checkout` `{reservation_id}` + `Idempotency-Key` header → order
- `POST /api/payments/webhook` with
  `X-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`
- `GET /api/orders/:id` → status (`CONFIRMED` once paid)
- `POST /api/eval/setup` `{store_id, product_id, stock, users}` →
  `{users:[{id,token}]}` (only when `EVAL_MODE=true`)

Ops / bonus endpoints:

- `GET /dashboard` — RED metrics, stock, orders, events, DLQ, queue
- `GET /health`, `GET /metrics`, `GET /api/ops/summary`
- `POST /api/ops/ask` `{"question": "any oversell?"}` — data-backed AI ops
  (order status, oversell invariant, stock, error rate, DLQ, sale summary)
- `GET /api/ops/dlq`, `POST /api/ops/dlq/replay` `{"event_id": "..."}` (optional)
- `POST /api/waiting-room/join`, `GET /api/waiting-room/{queue_token}`
- `POST /api/stores` `{store_id, lat, lng}`,
  `GET /api/products/{id}/nearest?lat=&lng=&qty=`
- `GET /api/ops/restock-suggestions?window_minutes=60`

Auth: bearer tokens issued by eval/setup. A missing token does not block
the eval flow (documented); set `REQUIRE_AUTH=true` to enforce.
Test logins: create them any time via `POST /api/eval/setup` with
`EVAL_MODE=true` — no hardcoded credentials in the repo.

## Run (one command)

```bash
docker compose up --build
# API on http://localhost:8000  ·  docs /docs  ·  dashboard /dashboard
```

Without Docker (SQLite, no broker needed):

```bash
pip install -r requirements.txt
EVAL_MODE=true uvicorn app.main:app --port 8000
```

Config: copy `.env.example` to `.env`. Key vars: `DATABASE_URL`,
`REDIS_URL`, `EVAL_MODE`, `PAYMENT_WEBHOOK_SECRET`,
`RESERVATION_TTL_SECONDS`, `RATE_LIMIT_PER_MINUTE`, `REQUIRE_AUTH`,
`WAITING_ROOM_THRESHOLD`, `WAITING_ROOM_MAX_ADMITTED`,
`WAITING_ROOM_ADMIT_PER_SECOND`, `ADMISSION_TTL_SECONDS`.

## Deploy (Render free tier) — live at https://blinkut-flash-sale.onrender.com

1. Create a free Render account, **New → Blueprint**, point it at this repo
   (`render.yaml` creates web + worker + Postgres).
2. Set `PAYMENT_WEBHOOK_SECRET` in the dashboard to the test secret from
   the brief. Optionally add a free Key Value (Redis) and set `REDIS_URL`;
   without it the outbox drains locally (documented fallback).
3. Verify in incognito: `/health`, `/dashboard`, eval/setup → reserve →
   checkout → webhook → `CONFIRMED`. Keep the link up till 31 Jan.
   Note free web services sleep when idle (cold start) and free Postgres
   may expire — swap in a free Neon `DATABASE_URL` if needed (see
   comments in `render.yaml`).

## Tests

```bash
pip install pytest httpx
python -m pytest tests -q   # 19 passed
```

Covers: zero oversell under 50-thread concurrency (stock 10 → exactly 10
succeed), idempotent checkout, webhook signature + double-webhook
idempotency, payment-failure compensation, TTL release, waiting-room
429/admission, cache invalidation, dashboard/ops answers, broker-down
outbox drain, poison-event DLQ + replay, nearest-store, restock, and the
full eval/setup → reserve → checkout → webhook → `CONFIRMED` happy path.

## Load test

```bash
BASE_URL=http://localhost:8000 k6 run loadtest/flash_sale.js
# or, without k6:
BASE_URL=http://localhost:8000 python loadtest/load_test.py
```

Local results, 21 Dec 2026 (single uvicorn process, SQLite WAL, shared
dev box under heavy unrelated load — load average >12; Postgres on the
deployment should do better, rerun there before submission):

| Scenario | Throughput | p50 | p95 | Result |
| --- | --- | --- | --- | --- |
| 200 VUs race, stock=100 | 67.3 rps | 1916ms | 2745ms | exactly 100×200 + 100×409, 0 errors, available=0 |
| 500 VUs race, stock=100 | 53.3 rps | 4316ms | 8867ms | exactly 100×200 + 400×409, 0 errors, available=0 |

Sequential reserve latency ≈ 9ms median. The bottleneck is the single
hot inventory row + SQLite's single writer — exactly the "what breaks
first" story in ARCHITECTURE.md. Correctness (zero oversell) holds at
both concurrencies; latency is the trade-off to improve on Postgres.

## AI usage log

- 21 Dec: Muse (AI assistant) helped read the brief, draft README/
  ARCHITECTURE skeleton, and plan the build order.
- 21 Dec: Muse wrote the first working core (services, gateway, tests,
  Docker, k6 script) while Krishna wrote his HackerRank tests.
- 21 Dec: Muse continued building at Krishna's request ("do the building
  how much u can do"): waiting room, dashboard/AI ops, DLQ + chaos tests,
  bonus endpoints, Render blueprint, load-test runs and perf tuning
  (DB pool, sweep throttle, single-flight outbox sync, async load client).
  Design decisions are documented in code comments and ARCHITECTURE.md;
  Krishna reviews and owns every line before submission and must be able
  to explain it in the walkthrough.
