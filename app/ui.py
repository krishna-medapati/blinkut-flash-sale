"""Server-rendered UI: landing page + ops dashboard.

No JS build step, no external assets (works on free tier, nothing to
break). All dynamic values are HTML-escaped. The dashboard is a view
over app.ops.summary() — same numbers as /api/ops/summary.
"""
import html

_CSS = """
:root{--bg:#0b0f17;--panel:#121826;--panel2:#171f31;--line:#24304a;
--text:#e8edf7;--muted:#93a1bb;--green:#34d399;--amber:#fbbf24;
--red:#f87171;--blue:#60a5fa;--violet:#a78bfa}
*{box-sizing:border-box}body{margin:0;font-family:Inter,system-ui,-apple-system,
'Segoe UI',Roboto,sans-serif;background:radial-gradient(1100px 500px at 80% -10%,
#1d2b4d 0,var(--bg) 55%);color:var(--text);min-height:100vh}
a{color:var(--blue);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1180px;margin:0 auto;padding:28px 20px 48px}
nav{display:flex;justify-content:space-between;align-items:center;gap:16px;
flex-wrap:wrap;margin-bottom:26px}
.logo{font-size:22px;font-weight:800;letter-spacing:-.02em}
.logo span{color:var(--green)}
.pill{display:inline-block;padding:3px 10px;border:1px solid var(--line);
border-radius:999px;font-size:12px;color:var(--muted);background:var(--panel)}
.pill.ok{color:var(--green);border-color:#14532d}
.links a{margin-left:16px;font-size:14px}
h1{font-size:clamp(28px,4.5vw,44px);line-height:1.08;margin:8px 0 12px;
letter-spacing:-.025em}
.sub{color:var(--muted);font-size:17px;max-width:760px;line-height:1.55}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));
gap:14px;margin:24px 0}
.card{background:linear-gradient(180deg,var(--panel2),var(--panel));
border:1px solid var(--line);border-radius:16px;padding:18px}
.card .v{font-size:32px;font-weight:800;letter-spacing:-.02em}
.card .k{color:var(--muted);font-size:13px;margin-top:4px}
.card .hint{color:var(--muted);font-size:12px;margin-top:8px;line-height:1.45}
.good{color:var(--green)}.warn{color:var(--amber)}.bad{color:var(--red)}
.banner{border-radius:16px;padding:16px 20px;margin:20px 0;border:1px solid;
font-size:15px;line-height:1.5}
.banner.ok{background:#06281c;border-color:#14532d}
.banner.bad{background:#2b0d12;border-color:#7f1d1d}
section{background:var(--panel);border:1px solid var(--line);
border-radius:16px;padding:20px;margin:16px 0;overflow-x:auto}
h2{margin:0 0 6px;font-size:19px} .note{color:var(--muted);font-size:13px;
margin:0 0 14px;line-height:1.5}
table{border-collapse:collapse;width:100%;font-size:14px;min-width:560px}
th{color:var(--muted);text-align:left;font-weight:600;font-size:12px;
text-transform:uppercase;letter-spacing:.06em}
td,th{padding:9px 10px;border-bottom:1px solid var(--line)}
tr:last-child td{border-bottom:0}
.bar{height:8px;background:#0b1220;border-radius:99px;overflow:hidden;
min-width:110px}.bar i{display:block;height:100%;background:linear-gradient(
90deg,var(--green),var(--blue))}
.tag{font-size:11px;padding:2px 8px;border-radius:99px;border:1px solid var(--line);
color:var(--muted)}.tag.pub{color:var(--green)}.tag.pend{color:var(--amber)}
.tag.dead{color:var(--red)}
.flow{display:flex;gap:10px;flex-wrap:wrap;align-items:stretch;margin:18px 0}
.step{flex:1 1 150px;background:var(--panel);border:1px solid var(--line);
border-radius:14px;padding:14px}.step b{display:block;margin-bottom:5px}
.step p{margin:0;color:var(--muted);font-size:13px;line-height:1.5}
.arrow{align-self:center;color:var(--muted)}
.btn{display:inline-block;background:var(--green);color:#04150d!important;
font-weight:700;padding:11px 18px;border-radius:12px;margin:6px 10px 6px 0}
.btn.ghost{background:transparent;color:var(--text)!important;
border:1px solid var(--line)}
.ask{display:flex;gap:10px;flex-wrap:wrap}.ask input{flex:1 1 320px;
background:#0b1220;border:1px solid var(--line);border-radius:12px;
color:var(--text);padding:12px 14px;font-size:15px}
.ask button{background:var(--blue);border:0;border-radius:12px;
padding:12px 20px;font-weight:700;cursor:pointer}
#ans{white-space:pre-wrap;background:#0b1220;border:1px solid var(--line);
border-radius:12px;padding:14px;margin-top:12px;color:#c7d2e8;display:none;
line-height:1.55}
footer{color:var(--muted);font-size:13px;margin-top:28px;line-height:1.6}
code{background:#0b1220;border:1px solid var(--line);padding:1px 6px;
border-radius:6px;font-size:13px}
"""

_NAV = """<nav><div class="logo">blink<span>ut</span> <span class="pill">flash sale</span></div>
<div class="links"><a href="/">Home</a><a href="/dashboard">Ops dashboard</a>
<a href="/docs">API docs</a><a href="/health">Health</a><a href="/ready">Ready</a>
<a href="/metrics">Metrics</a></div></nav>"""


def _page(title, body, refresh=False):
    meta = '<meta http-equiv="refresh" content="10">' if refresh else ""
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"{meta}<title>{html.escape(title)}</title><style>{_CSS}</style>"
            f"</head><body><div class='wrap'>{_NAV}{body}</div></body></html>")


def landing():
    body = """
<span class="pill ok">● live · zero-oversell backend</span>
<h1>A flash sale that can<br>never oversell.</h1>
<p class="sub">500 dark stores, 20 hot products, a 100× traffic spike and
flaky payments. Blinkut reserves stock with one atomic database update,
confirms or compensates through a checkout saga, and sheds spike load
through a FIFO waiting room — so the last unit is sold exactly once.</p>
<p><a class="btn" href="/dashboard">Open ops dashboard →</a>
<a class="btn ghost" href="/docs">Explore the API</a></p>
<div class="flow">
<div class="step"><b>1 · Reserve (TTL)</b><p>Atomic
<code>UPDATE … WHERE available ≥ qty</code>. Rowcount 1 = reserved,
0 = clean 409. No read-then-write race.</p></div><div class="arrow">→</div>
<div class="step"><b>2 · Checkout saga</b><p>Idempotency-Key on reserve
and checkout. Retries and double-clicks never double-book.</p></div>
<div class="arrow">→</div>
<div class="step"><b>3 · Signed webhook</b><p>HMAC-verified payment event
confirms the order, or failure/timeout releases stock exactly once.</p></div>
<div class="arrow">→</div>
<div class="step"><b>4 · Outbox events</b><p>State + event commit in one
transaction; worker publishes to Redis Streams. Broker down = nothing lost.</p></div>
</div>
<div class="grid">
<div class="card"><div class="v good">0</div><div class="k">oversell, by construction</div>
<div class="hint">50 threads race for stock 10 in tests: exactly 10 succeed.</div></div>
<div class="card"><div class="v">429</div><div class="k">clean load shedding</div>
<div class="hint">Rate limit + waiting room with queue position and Retry-After.</div></div>
<div class="card"><div class="v">DLQ</div><div class="k">poison-event isolation</div>
<div class="hint">Dead-letter after 3 tries, replay endpoint after a fix.</div></div>
<div class="card"><div class="v">CQRS</div><div class="k">catalog read model</div>
<div class="hint">Strong consistency for stock/money, eventual for browsing.</div></div>
</div>
<section><h2>Try it</h2><p class="note">Eval flow (EVAL_MODE): seed stock,
reserve, checkout, send a signed webhook, watch the order reach
<code>CONFIRMED</code> — then check the dashboard invariant banner.</p>
<p><code>POST /api/eval/setup</code> · <code>POST /api/cart/reserve</code> ·
<code>POST /api/checkout</code> · <code>POST /api/payments/webhook</code> ·
<code>GET /api/orders/{id}</code></p></section>
<footer>India AI Open Round 2 · Software Engineer (Backend) · Scale ·
FastAPI + Postgres + Redis Streams · Architecture and trade-offs in the
repo README / ARCHITECTURE.md.</footer>"""
    return _page("Blinkut Flash Sale — Zero-Oversell Backend", body)


def _esc(v):
    return html.escape(str(v))


def dashboard(d):
    m = d["metrics"]
    violations = len(d["oversell_violations"])
    if violations:
        banner = (f"<div class='banner bad'><b>⚠ Oversell invariant "
                  f"violated</b> — Oversell violations: {violations} store/product rows. "
                  f"Investigate before selling.</div>")
    else:
        banner = ("<div class='banner ok'><b>✓ Zero-oversell invariant "
                  "holds</b> — every store/product: available ≥ 0 and "
                  "available + reserved ≤ total. Oversell violations: 0.</div>")
    cards = [
        (m["requests"], "requests served", ""),
        (f"{m['error_rate']:.2%}", "error rate (5xx)",
         "bad" if m["error_rate"] else "good"),
        (f"{m.get('p95_latency_ms', 0)}ms", "p95 latency",
         f"p50 {m.get('p50_latency_ms', 0)}ms · p99 {m.get('p99_latency_ms', 0)}ms"),
        (d["orders"]["CONFIRMED"], "orders confirmed",
         f"{d['orders']['PENDING_PAYMENT']} pending payment · "
         f"{d['orders']['PAYMENT_FAILED']} failed"),
        (d["reservations"]["ACTIVE"], "active reservations",
         f"{d['reservations']['EXPIRED']} expired · "
         f"{d['reservations']['RELEASED']} released"),
        (d["outbox_pending"], "outbox pending",
         "warn" if d["outbox_pending"] else "good"),
        (d["outbox_dead"], "dead-letter events",
         "bad" if d["outbox_dead"] else "good"),
    ]
    card_html = "".join(
        f"<div class='card'><div class='v {hint if hint in ('good','warn','bad') else ''}'>"
        f"{_esc(v)}</div><div class='k'>{_esc(k)}</div>"
        + (f"<div class='hint'>{_esc(hint)}</div>"
           if hint not in ("good", "warn", "bad", "") else "")
        + "</div>" for v, k, hint in cards)

    inv_rows = ""
    for r in d["inventory"]:
        total = r["total"] or 1
        pct = max(0, min(100, round(100 * r["available"] / total)))
        inv_rows += (
            f"<tr><td>{_esc(r['store_id'])}</td><td>{_esc(r['product_id'])}</td>"
            f"<td><b>{r['available']}</b></td><td>{r['reserved']}</td>"
            f"<td>{r['total']}</td><td><div class='bar'><i style='width:{pct}%'>"
            f"</i></div></td><td>{pct}% left</td></tr>")
    if not inv_rows:
        inv_rows = ("<tr><td colspan='7'>No inventory seeded yet — "
                    "POST /api/eval/setup to seed a store/product.</td></tr>")

    ev_rows = ""
    for e in d["recent_events"]:
        state = {0: ("pending", "pend"), 1: ("published", "pub"),
                 2: ("dead-letter", "dead")}.get(
                     e["published"], (str(e["published"]), ""))
        ev_rows += (f"<tr><td><code>{_esc(e['type'])}</code></td>"
                    f"<td>{_esc(e['aggregate'])}</td>"
                    f"<td><span class='tag {state[1]}'>{state[0]}</span></td>"
                    f"<td>{e['age_s']}s ago</td></tr>")
    if not ev_rows:
        ev_rows = "<tr><td colspan='4'>No events yet.</td></tr>"

    wr = d["waiting_room"]
    body = f"""
<span class="pill">ops · auto-refresh 10s</span>
<h1 style="font-size:34px">Flash-sale operations</h1>
<p class="sub">Live RED metrics, stock source of truth, outbox and queue —
the same snapshot as <code>GET /api/ops/summary</code>.</p>
{banner}
<div class="grid">{card_html}</div>
<section><h2>Ask ops</h2>
<p class="note">Answers are computed from the database at ask time —
no hallucinated numbers. Try “any oversell?”, “sale summary”,
“stock”, “error rate”, “dlq”, “waiting room”.</p>
<div class="ask"><input id="q" value="any oversell?"
onkeydown="if(event.key==='Enter')ask()">
<button onclick="ask()">Ask</button></div><div id="ans"></div></section>
<section><h2>Inventory — source of truth</h2>
<p class="note">Reserve is one atomic UPDATE per (store, product) row;
this table can never go negative.</p>
<table><tr><th>Store</th><th>Product</th><th>Available</th><th>Reserved</th>
<th>Total</th><th>Stock</th><th></th></tr>{inv_rows}</table></section>
<section><h2>Recent outbox events</h2>
<p class="note">Written in the same transaction as the state change;
worker publishes to Redis Streams, consumers are idempotent.</p>
<table><tr><th>Event</th><th>Aggregate</th><th>State</th><th>Age</th></tr>
{ev_rows}</table></section>
<section><h2>Spike protection</h2>
<p class="note">Waiting room snapshot: <code>{_esc(wr)}</code><br>
Responses by status: <code>{_esc(m['by_status'])}</code> ·
Avg latency {_esc(m['avg_latency_ms'])}ms</p></section>
<footer>Blinkut Flash Sale · <a href="/docs">API docs</a> ·
<a href="/metrics">raw metrics</a> · <a href="/ready">readiness</a></footer>
<script>
async function ask(){{const q=document.getElementById('q').value;
const a=document.getElementById('ans');a.style.display='block';
a.textContent='Checking live data…';
try{{const r=await fetch('/api/ops/ask',{{method:'POST',
headers:{{'Content-Type':'application/json'}},
body:JSON.stringify({{question:q}})}});const j=await r.json();
a.textContent=j.answer;}}catch(e){{a.textContent='Request failed: '+e;}}}}
</script>"""
    return _page("Blinkut — Ops Dashboard", body, refresh=True)
