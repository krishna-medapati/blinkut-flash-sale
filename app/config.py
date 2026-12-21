import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./blinkut.db")
# Render/Heroku-style URLs start postgres:// ; SQLAlchemy needs postgresql://
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]
EVAL_MODE = os.getenv("EVAL_MODE", "false").lower() in ("1", "true", "yes")
RESERVATION_TTL_SECONDS = int(os.getenv("RESERVATION_TTL_SECONDS", "300"))
PAYMENT_WEBHOOK_SECRET = os.getenv("PAYMENT_WEBHOOK_SECRET", "whsec_aiopen_r2_test")
REDIS_URL = os.getenv("REDIS_URL", "")
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "10000"))
REQUIRE_AUTH = os.getenv("REQUIRE_AUTH", "false").lower() in ("1", "true", "yes")

# Waiting room (M5). Threshold = reserve attempts per window for one
# (store, product) before queueing kicks in. Default is high so the eval
# hammer test is never queued; lower it to demo admission control.
WAITING_ROOM_ENABLED = os.getenv("WAITING_ROOM_ENABLED", "true").lower() in ("1", "true", "yes")
WAITING_ROOM_THRESHOLD = int(os.getenv("WAITING_ROOM_THRESHOLD", "500"))
WAITING_ROOM_WINDOW_SECONDS = int(os.getenv("WAITING_ROOM_WINDOW_SECONDS", "10"))
WAITING_ROOM_MAX_ADMITTED = int(os.getenv("WAITING_ROOM_MAX_ADMITTED", "100"))
ADMISSION_TTL_SECONDS = int(os.getenv("ADMISSION_TTL_SECONDS", "60"))
WAITING_ROOM_ADMIT_PER_SECOND = int(os.getenv("WAITING_ROOM_ADMIT_PER_SECOND", "100"))

# In-process maintenance loop (TTL expiry + outbox drain). Needed on hosts
# with no background workers (Render free). Set false when services/worker
# runs separately (docker-compose sets this on the api container).
BACKGROUND_WORKER = os.getenv("BACKGROUND_WORKER", "true").lower() in ("1", "true", "yes")
