# Blinkut Flash Sale — Zero-Oversell Inventory Backend

India AI Open Round 2 · Software Engineer (Backend) · Scale

Backend for a festival flash sale: 500 dark stores, 50,000 units of 20 hot
products, ~100x traffic spike, flaky payments — and stock that is never
oversold. No store may sell more than it has.

## Status

Day 1 (21 Dec 2026): architecture and contracts. Implementation in progress;
feature status will be updated here as each mandatory item lands.

| Item | Status |
| --- | --- |
| M1 Services & contracts (OpenAPI, event schemas, auth, one-command run) | In progress |
| M2 Inventory: reserve/confirm/release with TTL, zero oversell | Planned |
| M3 Checkout saga + idempotent checkout/webhooks | Planned |
| M4 Outbox, idempotent consumers, replayable read model | Planned |
| M5 Spike protection: rate limits, waiting room, caching | Planned |
| M6 Load test (k6) with results | Planned |
| M7 Observability + AI ops assistant | Planned |

## API contract (exact endpoints)

- `GET /api/stores/:storeId/products`
- `POST /api/cart/reserve`
- `POST /api/checkout` (with `Idempotency-Key`)
- `POST /api/payments/webhook`
- `GET /api/orders/:id`
- `POST /api/eval/setup` (eval seeding, behind env flag)

## Run

One-command local run instructions will land with the first service
(`docker compose up` target).

## AI usage log

- 21 Dec: Muse (AI assistant) helped read the brief, draft this README and
  ARCHITECTURE.md skeleton, and plan the build order. All design decisions
  reviewed and owned by Krishna; every line shipped will be understood and
  explainable in the walkthrough.
