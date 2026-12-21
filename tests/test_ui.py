"""Dashboard health checks: each status must follow from the numbers."""
from app.ui import _health_checks, dashboard, landing


def _snap(**over):
    d = {"metrics": {"requests": 100, "errors": 0, "error_rate": 0.0,
                     "avg_latency_ms": 5, "p50_latency_ms": 4,
                     "p95_latency_ms": 20, "p99_latency_ms": 30,
                     "by_status": {"200": 100}},
         "orders": {"CONFIRMED": 3, "PENDING_PAYMENT": 0, "PAYMENT_FAILED": 0},
         "reservations": {"ACTIVE": 0, "CONFIRMED": 3, "RELEASED": 0, "EXPIRED": 0},
         "inventory": [{"store_id": "s", "product_id": "p", "available": 1,
                        "reserved": 0, "total": 10}],
         "outbox_pending": 0, "outbox_dead": 0, "recent_events": [],
         "oversell_violations": [], "waiting_room": {"queued": 0}}
    d.update(over)
    return d


def levels(d):
    return {t: lv for lv, t, _, _ in _health_checks(d)}


def test_all_ok():
    assert set(levels(_snap()).values()) == {"ok"}


def test_stale_outbox_warns_but_young_backlog_is_fine():
    old = _snap(outbox_pending=5, recent_events=[
        {"type": "x", "aggregate": "a", "published": 0, "age_s": 300}])
    assert levels(old)["Outbox backlog"] == "warn"
    young = _snap(outbox_pending=5, recent_events=[
        {"type": "x", "aggregate": "a", "published": 0, "age_s": 3}])
    assert levels(young)["Outbox draining"] == "ok"


def test_dlq_violation_and_errors_escalate():
    d = _snap(outbox_dead=2, oversell_violations=[{"x": 1}])
    d["metrics"]["error_rate"] = 0.06
    lv = levels(d)
    assert lv["Dead-letter queue"] == lv["Oversell invariant"] == "bad"
    assert lv["Server errors (5xx)"] == "bad"


def test_pages_render_and_escape():
    d = _snap()
    d["inventory"][0]["store_id"] = "<script>alert(1)</script>"
    out = dashboard(d)
    assert "<script>alert(1)</script>" not in out
    assert "low stock" in out and "Oversell violations: 0" in out
    assert "never oversell" in landing()
