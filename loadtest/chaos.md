# Chaos checks (good-to-have G1/G2)

Automated versions live in `tests/test_dlq_chaos.py` and run in CI/local
pytest. Manual version against Docker Compose:

1. `docker compose up --build`, seed + reserve a few units.
2. Kill the broker mid-flow: `docker compose stop redis`.
   Reserves/checkouts keep working; outbox rows stay `published=0`
   (watch `/dashboard` outbox pending + `/api/ops/ask` "dlq").
3. `docker compose start redis` — worker drains the outbox, catalog
   read model converges, no event double-applies (`processed_events`).
4. Poison event: insert a malformed outbox row; after 3 attempts it is
   parked in the DLQ (`GET /api/ops/dlq`, `published=2`) and later
   events keep flowing. Fix + `POST /api/ops/dlq/replay` re-applies it.
5. Kill the worker (`docker compose stop worker`) during reserves:
   API inline publisher keeps the read model fresh; on restart the
   worker resumes TTL expiry + publishing from the durable outbox.

Expected invariant throughout: zero oversell, no lost events,
no double-confirm.
