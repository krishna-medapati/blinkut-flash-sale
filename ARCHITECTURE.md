# Architecture — Blinkut Flash Sale

## Problem in one line

During a flash sale, thousands of users race for limited stock per store.
The system must never oversell, must survive flaky/delayed payment webhooks,
and must degrade gracefully under a ~100x spike instead of falling over.

## Services (planned)

1. **Catalog / read service** — CQRS read model of store products, cached;
   updated from events, never written to directly by checkout.
2. **Inventory service** — source of truth per (store, product).
   Reserve / confirm / release with TTL. Zero oversell under concurrency:
   exactly stock-many reservations succeed, the rest get a clean 409.
3. **Checkout service** — saga: reserve → payment → confirm, with
   compensation (release reservation) on payment failure. Idempotent
   checkout (`Idempotency-Key`) and idempotent webhook handling.
4. **Event backbone** — broker + transactional outbox (no dual writes).
   Idempotent consumers, ordering per product, replay rebuilds read model.
5. **Notification worker** — consumes order events.

## Key decisions to defend in the walkthrough

- Consistency model: strong consistency only where money/stock is decided
  (inventory reservation); eventual consistency for catalog reads.
- Hardest race: concurrent reservations for the last unit — solved at the
  inventory write, not with client-side checks.
- Broker choice and trade-offs: to be finalised during implementation.
- What breaks first at 10x: to be measured with the load test.

## Data model

Draft tables/collections (finalised in code): stores, products,
store_inventory (store_id, product_id, stock, reserved), reservations
(id, store_id, product_id, qty, status, expires_at), orders
(id, reservation_id, status, idempotency_key), outbox_events,
processed_events (consumer idempotency).

## Event schemas

To be documented here as each event is implemented:
`inventory.reserved`, `inventory.released`, `order.created`,
`payment.succeeded`, `payment.failed`, `order.confirmed`.
