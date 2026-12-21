import os
import tempfile

# Must be set before app imports (config reads env at import time).
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["EVAL_MODE"] = "true"
os.environ["RESERVATION_TTL_SECONDS"] = "300"
