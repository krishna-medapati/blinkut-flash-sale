"""Database schema + engine.

One schema works on SQLite (local/tests) and Postgres (production) via
SQLAlchemy Core. The zero-oversell guarantee does NOT come from Python locks:
it comes from a single atomic UPDATE ... WHERE available >= qty (see
services/inventory), which both databases execute atomically per row.
"""
from sqlalchemy import (Column, Float, Index, Integer, MetaData, String,
                        Table, create_engine, event, inspect, text)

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
    # Reserve idempotency: retries/double-clicks with same key return same
    # reservation instead of double-reserving (unique, nullable).
    Column("idempotency_key", String, nullable=True, unique=True),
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

# Indexes for hot paths (item 9): TTL sweep, outbox drain ordering,
# order/reservation lookups. Inventory itself is PK (store_id, product_id),
# so the atomic reserve UPDATE is a PK point update, never a table scan.
Index("ix_reservations_status_expires", reservations.c.status,
      reservations.c.expires_at)
Index("ix_reservations_store_product", reservations.c.store_id,
      reservations.c.product_id)
Index("ix_outbox_published_created", outbox.c.published, outbox.c.created_at)
Index("ix_outbox_aggregate_created", outbox.c.aggregate_id, outbox.c.created_at)
Index("ix_orders_status_created", orders.c.status, orders.c.created_at)
Index("ix_catalog_product", catalog_read.c.product_id)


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
    _migrate(engine)
    return engine


def _migrate(engine):
    """Idempotent in-place upgrades for already-deployed databases
    (create_all never alters existing tables): add the reserve
    idempotency column + hot-path indexes if missing. Works on
    SQLite and Postgres; safe to run on every boot."""
    insp = inspect(engine)
    if "reservations" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("reservations")}
        if "idempotency_key" not in cols:
            with engine.begin() as conn:
                conn.execute(text(
                    "ALTER TABLE reservations ADD COLUMN idempotency_key VARCHAR"))
    stmts = [
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_reservations_idempotency "
        "ON reservations (idempotency_key)",
        "CREATE INDEX IF NOT EXISTS ix_reservations_status_expires "
        "ON reservations (status, expires_at)",
        "CREATE INDEX IF NOT EXISTS ix_reservations_store_product "
        "ON reservations (store_id, product_id)",
        "CREATE INDEX IF NOT EXISTS ix_outbox_published_created "
        "ON outbox_events (published, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_outbox_aggregate_created "
        "ON outbox_events (aggregate_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_orders_status_created "
        "ON orders (status, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_catalog_product "
        "ON catalog_read (product_id)",
    ]
    with engine.begin() as conn:
        for stmt in stmts:
            conn.execute(text(stmt))


engine = make_engine()
