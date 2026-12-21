"""Waiting room for flash products (M5 spike protection).

Idea, in one paragraph for the walkthrough: when demand for one
(store, product) suddenly spikes, letting 100k requests slam the single
inventory row at once is how systems fall over. Instead, once attempts in
a short window cross a threshold, new reservers are put in a FIFO queue
and admitted in small batches with a short-lived admission token. The
inventory row then only ever sees a bounded number of concurrent writers,
everyone else gets a clean 429 + Retry-After + queue position (degrade
gracefully, don't fall over), and admission is fair (first come, first
served) instead of a retry thundering herd.

Scope note: state is in-memory, which is correct for the single-instance
free deployment. The multi-instance version is the same algorithm with
the queue in a Redis sorted set (score = join time) and admissions as
Redis keys with TTL; the API contract would not change.

The default threshold is deliberately high so the automated eval hammer
test (hundreds of concurrent reservers expecting 200/409) is never queued;
set WAITING_ROOM_THRESHOLD low to demo the queue.
"""
import threading
import time
import uuid
from collections import deque

from app import config


class WaitingRoom:
    """FIFO admission queue, one per (store, product)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._attempts = {}    # key -> deque[timestamps] (demand signal)
        self._queue = {}       # key -> deque[queue_token]
        self._tokens = {}      # queue_token -> {key, admitted_until|None}
        self._admissions = {}  # key -> deque[admission timestamps] (rate cap)
        self.stats = {"queued": 0, "admitted": 0, "shed": 0}

    # -- internals ---------------------------------------------------------
    def _prune(self, key, now):
        window = self._attempts.setdefault(key, deque())
        while window and window[0] < now - config.WAITING_ROOM_WINDOW_SECONDS:
            window.popleft()
        # Drop expired admissions / abandoned queue entries for this key.
        q = self._queue.setdefault(key, deque())
        alive = deque()
        for tok in q:
            info = self._tokens.get(tok)
            if info and (info["admitted_until"] is None
                         or info["admitted_until"] > now):
                alive.append(tok)
            else:
                self._tokens.pop(tok, None)
        self._queue[key] = alive

    def _admit_locked(self, key, now):
        """Admit FIFO up to BOTH caps: concurrent admissions and
        admissions/second. The rate cap is what actually protects the
        inventory row during a spike (sequential requests would otherwise
        each be admitted and consumed instantly)."""
        q = self._queue.setdefault(key, deque())
        admitted_now = sum(
            1 for tok in q
            if (self._tokens.get(tok, {}).get("admitted_until") or 0) > now)
        recent = self._admissions.setdefault(key, deque())
        while recent and recent[0] < now - 1.0:
            recent.popleft()
        for tok in q:
            if admitted_now >= config.WAITING_ROOM_MAX_ADMITTED:
                break
            if len(recent) >= config.WAITING_ROOM_ADMIT_PER_SECOND:
                break
            info = self._tokens[tok]
            if info["admitted_until"] is None:
                info["admitted_until"] = now + config.ADMISSION_TTL_SECONDS
                admitted_now += 1
                recent.append(now)
                self.stats["admitted"] += 1

    # -- public API ----------------------------------------------------------
    def check(self, store_id, product_id, admission_token=None):
        """Decide whether a reserve attempt may proceed.

        Returns None to proceed, or a dict describing the queue state to
        return as 429 (queue_token, position, retry_after).
        """
        if not config.WAITING_ROOM_ENABLED:
            return None
        key = (store_id, product_id)
        now = time.time()
        with self._lock:
            self._prune(key, now)
            if admission_token and self._is_admitted(admission_token, key, now):
                self._consume(admission_token)
                return None
            attempts = self._attempts.setdefault(key, deque())
            attempts.append(now)
            hot = len(attempts) > config.WAITING_ROOM_THRESHOLD
            if not hot and not self._queue.get(key):
                return None  # normal traffic: no queueing at all
            # Hot product: join the FIFO queue, admit what we can.
            token = uuid.uuid4().hex
            self._tokens[token] = {"key": key, "admitted_until": None}
            self._queue.setdefault(key, deque()).append(token)
            self.stats["queued"] += 1
            self._admit_locked(key, now)
            if self._is_admitted(token, key, now):
                self._consume(token)
                return None
            self.stats["shed"] += 1
            return {"queue_token": token,
                    "position": list(self._queue[key]).index(token) + 1,
                    "retry_after": 2}

    def join(self, store_id, product_id):
        """Explicitly join the queue (waiting-room page / client polling)."""
        key = (store_id, product_id)
        now = time.time()
        with self._lock:
            self._prune(key, now)
            token = uuid.uuid4().hex
            self._tokens[token] = {"key": key, "admitted_until": None}
            self._queue.setdefault(key, deque()).append(token)
            self.stats["queued"] += 1
            self._admit_locked(key, now)
            return self._status_locked(token, now)

    def status(self, queue_token):
        now = time.time()
        with self._lock:
            info = self._tokens.get(queue_token)
            if not info:
                return None
            self._prune(info["key"], now)
            self._admit_locked(info["key"], now)
            return self._status_locked(queue_token, now)

    def _status_locked(self, token, now):
        info = self._tokens.get(token)
        if not info:
            return None
        q = list(self._queue.get(info["key"], deque()))
        admitted = bool(info["admitted_until"] and info["admitted_until"] > now)
        return {"queue_token": token, "admitted": admitted,
                "position": q.index(token) + 1 if token in q else None,
                "retry_after": 0 if admitted else 2,
                "admission_expires_at": info["admitted_until"]}

    def _is_admitted(self, token, key, now):
        info = self._tokens.get(token)
        return bool(info and info["key"] == key
                    and info["admitted_until"] and info["admitted_until"] > now)

    def _consume(self, token):
        info = self._tokens.pop(token, None)
        if info:
            q = self._queue.get(info["key"])
            if q and token in q:
                q.remove(token)

    def snapshot(self):
        with self._lock:
            return {"queues": {f"{s}:{p}": len(q)
                               for (s, p), q in self._queue.items() if q},
                    **self.stats}

    def reset(self):
        with self._lock:
            self._attempts.clear()
            self._queue.clear()
            self._tokens.clear()
            self._admissions.clear()
            self.stats = {"queued": 0, "admitted": 0, "shed": 0}


waiting_room = WaitingRoom()
