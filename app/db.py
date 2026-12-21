"""Database schema + engine.

One schema works on SQLite (local/tests) and Postgres (production) via
SQLAlchemy Core. The zero-oversell guarantee does NOT come from Python locks:
it comes from a single atomic UPDATE ... WHERE available >= qty (see
services/inventory), which both databases execute atomically per row.
"""
from sqlalchemy import (Column, Float, Integer, MetaData, String, Table,
                        create_engine, event)

from app import config

metadata = MetaData()

inventory = Table(
    "inventory", metadata,
    Column("store_id", String, primary_key=True),
    Column("product_id", String, primary_key=True),
    Column("total", Integer, nullable=False),
    Column("available", Integer, nullable=False),
    Column("reserved", Integer, nullable=False, default=0),
)
reservations = Table(
    "reservations", metadata,
    Column("id", String, primary_key=True),
    Column("store_id", String, nullable=False),
    Column("product_id", String, nullable=False),
    Column("qty", Integer, nullable=False),
    Column("user_id", String, nullable=True),
    # ACTIVE -> CONFIRMED (paid) | RELEASED (payment failed) | EXPIRED (TTL)
    Column("status", String, nullable=False),
    Column("expires_at", Float, nullable=False),
    Column("created_at", Float, nullable=False),
)
orders = Table(
    "orders", metadata,
    Column("id", String, primary_key=True),
    Column("reservation_id", String, nullable=False, unique=True),
    # PENDING_PAYMENT -> CONFIRMED | PAYMENT_FAILED
    Column("status", String, nullable=False),
    Column("idempotency_key", String, nullable=True, unique=True),
    Column("created_at", Float, nullable=False),
)
# Transactional outbox: written in the SAME transaction as the state change,
# so an event can never be lost (no dual-write problem).
outbox = Table(
    "outbox_events", metadata,
    Column("id", String, primary_key=True),
    Column("event_type", String, nullable=False),
    Column("aggregate_id", String, nullable=False),  # e.g. store:product (ordering key)
    Column("payload", String, nullable=False),       # JSON
    Column("published", Integer, nullable=False, default=0),
    Column("created_at", Float, nullable=False),
)
processed_events = Table(
    "processed_events", metadata,
    Column("event_id", String, primary_key=True),
    Column("consumer", String, primary_key=True),
)
webhook_events = Table(
    "webhook_events", metadata,
    Column("event_id", String, primary_key=True),
    Column("received_at", Float, nullable=False),
)
catalog_read = Table(
    "catalog_read", metadata,
    Column("store_id", String, primary_key=True),
    Column("product_id", String, primary_key=True),
    Column("available", Integer, nullable=False),
    Column("updated_at", Float, nullable=False),
)
# Dead-letter queue: events whose consumer keeps failing. After
# MAX_EVENT_ATTEMPTS the outbox row is parked (published=2) here with the
# error, so one poison event cannot block the whole log; replay resets it.
dead_letter = Table(
    "dead_letter_events", metadata,
    Column("event_id", String, primary_key=True),
    Column("event_type", String, nullable=False),
    Column("aggregate_id", String, nullable=False),
    Column("payload", String, nullable=False),
    Column("error", String, nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("created_at", Float, nullable=False),
    Column("replayed_at", Float, nullable=True),
)
# Store locations for nearest-store fulfilment (bonus).
store_locations = Table(
    "store_locations", metadata,
    Column("store_id", String, primary_key=True),
    Column("name", String, nullable=True),
    Column("lat", Float, nullable=False),
    Column("lng", Float, nullable=False),
)
users = Table(
    "users", metadata,
    Column("id", String, primary_key=True),
    Column("token", String, nullable=False, unique=True),
)


def make_engine(url=None):
    url = url or config.DATABASE_URL
    # Pool sized for spike concurrency: default 5+10 makes reservers queue
    # for a connection long before the database itself is the bottleneck.
    kwargs = {"pool_size": 50, "max_overflow": 50, "pool_timeout": 30}
    if url.startswith("sqlite"):
        # timeout = how long a writer waits for the DB lock instead of erroring;
        # essential when 50 threads reserve at once in the concurrency test.
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    engine = create_engine(url, pool_pre_ping=True, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _wal(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=30000")
            # NORMAL is the standard WAL durability/perf trade-off
            # (FULL fsyncs every commit and caps write throughput).
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()
    metadata.create_all(engine)
    return engine


engine = make_engine()
