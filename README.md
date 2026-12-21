# Blinkut Flash Sale — Zero-Oversell Inventory Backend

India AI Open Round 2 · Software Engineer (Backend) · Scale

Backend for a festival flash sale: 500 dark stores, 50,000 units of 20 hot
products, ~100x traffic spike, flaky payments — and stock that is never
oversold. No store may sell more than it has.

Stack: Python + FastAPI, Postgres in production (SQLite locally),
Redis Streams broker (graceful fallback), Docker Compose.

## Status

Day 1 (21 Dec 2026): working core — zero-oversell reservations, checkout
saga, signed idempotent webhooks, transactional outbox, rate limiting,
structured logs/metrics. 8 pytest tests passing (see below).

| Item | Status |
| --- | --- |
| M1 Services & contracts (OpenAPI at `/docs`, event schemas, auth, one-command run) | Done (core) |
| M2 Inventory: reserve/confirm/release with TTL, zero oversell | Done, concurrency-tested |
| M3 Checkout saga + idempotent checkout/webhooks | Done, tested |
| M4 Outbox, idempotent consumers, replayable read model | Done (core); replay tool pending |
| M5 Spike protection: rate limits (429 + Retry-After), catalog cache + invalidation | Partial; waiting room pending |
| M6 Load test (k6 script in `loadtest/`) | Script ready; run on deployment + record numbers |
| M7 Observability (JSON logs, correlation IDs, `/metrics`, `/api/ops/ask`) + AI ops | Partial; dashboard pending |

## API contract (exact endpoints)

- `GET /api/stores/:storeId/products`
- `POST /api/cart/reserve` `{store_id, product_id, qty}` → `{reservation_id}`;
  409 sold out, 429 + `Retry-After` when shedding load
- `POST /api/checkout` `{reservation_id}` + `Idempotency-Key` header → order
- `POST /api/payments/webhook` with
  `X-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`
- `GET /api/orders/:id` → status (`CONFIRMED` once paid)
- `POST /api/eval/setup` `{store_id, product_id, stock, users}` →
  `{users:[{id,token}]}` (only when `EVAL_MODE=true`)
- `GET /health`, `GET /metrics`, `POST /api/ops/ask`

Auth: bearer tokens issued by eval/setup. A missing token does not block
the eval flow (documented); set `REQUIRE_AUTH=true` to enforce.
Test logins: create them any time via `POST /api/eval/setup` with
`EVAL_MODE=true` — no hardcoded credentials in the repo.

## Run (one command)

```bash
docker compose up --build
# API on http://localhost:8000  ·  docs at http://localhost:8000/docs
```

Without Docker (SQLite, no broker needed):

```bash
pip install -r requirements.txt
EVAL_MODE=true uvicorn app.main:app --port 8000
```

Config: copy `.env.example` to `.env`. Key vars: `DATABASE_URL`,
`REDIS_URL`, `EVAL_MODE`, `PAYMENT_WEBHOOK_SECRET`,
`RESERVATION_TTL_SECONDS`, `RATE_LIMIT_PER_MINUTE`, `REQUIRE_AUTH`.

## Tests

```bash
pip install pytest httpx
python -m pytest tests -q   # 8 passed
```

Covers: zero oversell under 50-thread concurrency (stock 10 → exactly 10
succeed), idempotent checkout, webhook signature + double-webhook
idempotency, payment-failure compensation, TTL release, and the full
eval/setup → reserve → checkout → webhook → `CONFIRMED` happy path.

## Load test

```bash
BASE_URL=http://localhost:8000 k6 run loadtest/flash_sale.js
```

200 VUs race for stock=100; expected exactly 100 reserved + 100 clean 409s.
Results (rps / p95 / error rate) to be recorded here after the deployed run.

## AI usage log

- 21 Dec: Muse (AI assistant) helped read the brief, draft README/
  ARCHITECTURE skeleton, and plan the build order.
- 21 Dec: Muse wrote the first working core (services, gateway, tests,
  Docker, k6 script) while Krishna wrote his HackerRank tests. Design
  decisions (atomic-update zero oversell, outbox, saga compensation,
  idempotency layers) are documented in code comments and
  ARCHITECTURE.md; Krishna reviews and owns every line before submission
  and must be able to explain it in the walkthrough.
