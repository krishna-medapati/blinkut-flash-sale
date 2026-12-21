import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./blinkut.db")
EVAL_MODE = os.getenv("EVAL_MODE", "false").lower() in ("1", "true", "yes")
RESERVATION_TTL_SECONDS = int(os.getenv("RESERVATION_TTL_SECONDS", "300"))
PAYMENT_WEBHOOK_SECRET = os.getenv("PAYMENT_WEBHOOK_SECRET", "whsec_aiopen_r2_test")
REDIS_URL = os.getenv("REDIS_URL", "")
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "10000"))
REQUIRE_AUTH = os.getenv("REQUIRE_AUTH", "false").lower() in ("1", "true", "yes")
