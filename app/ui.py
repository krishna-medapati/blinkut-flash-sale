"""Server-rendered UI: landing page + ops dashboard.

No JS build step, no external assets (works on the free tier, nothing to
break). All dynamic values are HTML-escaped. The dashboard is a view over
app.ops.summary() - the same numbers as /api/ops/summary - plus a plain
rule-based "health checks" panel derived from that same snapshot, so every
status shown can be traced to a real number.

Motion is progressive enhancement: entrance fades, bar growth, count-up,
live pulse and a refresh countdown. Everything is disabled under
prefers-reduced-motion, and the 10s auto-refresh does not replay entrance
animations (only a manual load does).
"""
import html
import time

from app import config

_CSS = """
:root{--bg:#0a0e16;--panel:#111826;--panel2:#161f31;--line:#232f49;
--text:#e8edf7;--muted:#93a1bb;--green:#34d399;--amber:#fbbf24;
--red:#f87171;--blue:#60a5fa;--violet:#a78bfa}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;font-family:Inter,system-ui,-apple-system,'Segoe UI',Roboto,
sans-serif;background:var(--bg);color:var(--text);min-height:100vh;
-webkit-font-smoothing:antialiased}
body::before{content:"";position:fixed;inset:-20% -10% auto auto;width:760px;
height:520px;background:radial-gradient(closest-side,#25407a55,transparent);
filter:blur(30px);z-index:-1;animation:drift 18s ease-in-out infinite alternate}
a{color:var(--blue);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1180px;margin:0 auto;padding:24px 20px 56px}
nav{display:flex;justify-content:space-between;align-items:center;gap:16px;
flex-wrap:wrap;margin-bottom:28px;padding-bottom:16px;
border-bottom:1px solid var(--line)}
.logo{font-size:22px;font-weight:800;letter-spacing:-.02em}
.logo span{color:var(--green)}
.pill{display:inline-flex;align-items:center;gap:7px;padding:3px 11px;
border:1px solid var(--line);border-radius:999px;font-size:12px;
color:var(--muted);background:var(--panel)}
.pill.ok{color:var(--green);border-color:#14532d}
.links a{margin-left:16px;font-size:14px;color:var(--muted)}
.links a:hover,.links a.on{color:var(--text);text-decoration:none}
.dot{width:8px;height:8px;border-radius:50%;background:var(--green);
box-shadow:0 0 0 0 #34d39988;animation:pulse 2s infinite}
.dot.warn{background:var(--amber);box-shadow:0 0 0 0 #fbbf2488}
.dot.bad{background:var(--red);box-shadow:0 0 0 0 #f8717188}
h1{font-size:clamp(28px,4.5vw,46px);line-height:1.08;margin:10px 0 12px;
letter-spacing:-.025em}
h1 em{font-style:normal;background:linear-gradient(90deg,var(--green),
var(--blue),var(--violet));-webkit-background-clip:text;background-clip:text;
color:transparent;background-size:200% 100%;animation:sheen 6s linear infinite}
.sub{color:var(--muted);font-size:17px;max-width:780px;line-height:1.6}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));
gap:14px;margin:24px 0}
.card{background:linear-gradient(180deg,var(--panel2),var(--panel));
border:1px solid var(--line);border-radius:16px;padding:18px;
transition:transform .25s,border-color .25s,box-shadow .25s}
.card:hover{transform:translateY(-3px);border-color:#34466e;
box-shadow:0 10px 30px #0006}
.card .v{font-size:32px;font-weight:800;letter-spacing:-.02em;
font-variant-numeric:tabular-nums}
.card .k{color:var(--muted);font-size:13px;margin-top:4px}
.card .hint{color:var(--muted);font-size:12px;margin-top:8px;line-height:1.45}
.good{color:var(--green)}.warn{color:var(--amber)}.bad{color:var(--red)}
.banner{border-radius:16px;padding:16px 20px;margin:20px 0;border:1px solid;
font-size:15px;line-height:1.5;position:relative;overflow:hidden}
.banner.ok{background:#06281c;border-color:#14532d}
.banner.bad{background:#2b0d12;border-color:#7f1d1d}
.banner.ok::after{content:"";position:absolute;inset:0;background:linear-gradient(
100deg,transparent 30%,#34d39922 50%,transparent 70%);transform:translateX(-100%);
animation:sweep 5s ease-in-out infinite}
section{background:var(--panel);border:1px solid var(--line);
border-radius:16px;padding:20px;margin:16px 0;overflow-x:auto}
h2{margin:0 0 6px;font-size:19px}.note{color:var(--muted);font-size:13px;
margin:0 0 14px;line-height:1.55}
table{border-collapse:collapse;width:100%;font-size:14px;min-width:620px}
th{color:var(--muted);text-align:left;font-weight:600;font-size:12px;
text-transform:uppercase;letter-spacing:.06em}
td,th{padding:10px;border-bottom:1px solid var(--line)}
tr:last-child td{border-bottom:0}tbody tr{transition:background .2s}
tbody tr:hover{background:#ffffff08}
.bar{height:8px;background:#0b1220;border-radius:99px;overflow:hidden;
min-width:110px}.bar i{display:block;height:100%;background:linear-gradient(
90deg,var(--green),var(--blue));transform-origin:left;
animation:grow 1.1s cubic-bezier(.2,.8,.2,1) both}
.bar.low i{background:linear-gradient(90deg,var(--amber),#f59e0b)}
.bar.out i{background:var(--red)}
.tag{font-size:11px;padding:2px 9px;border-radius:99px;
border:1px solid var(--line);color:var(--muted);white-space:nowrap}
.tag.pub,.tag.healthy{color:var(--green);border-color:#14532d}
.tag.pend,.tag.low{color:var(--amber);border-color:#78490e}
.tag.dead,.tag.out{color:var(--red);border-color:#7f1d1d}
.checks{display:grid;gap:10px}
.check{display:grid;grid-template-columns:auto 1fr auto;gap:12px;
align-items:start;padding:12px 14px;background:#0d1422;
border:1px solid var(--line);border-radius:12px}
.check b{display:block;font-size:14px}.check p{margin:3px 0 0;
color:var(--muted);font-size:13px;line-height:1.5}
.check .st{font-size:12px;font-weight:700;padding-top:2px}
.check .dot{margin-top:5px}
.flow{display:flex;gap:10px;flex-wrap:wrap;align-items:stretch;margin:18px 0}
.step{flex:1 1 150px;background:var(--panel);border:1px solid var(--line);
border-radius:14px;padding:14px;transition:transform .25s,border-color .25s}
.step:hover{transform:translateY(-3px);border-color:#34466e}
.step b{display:block;margin-bottom:5px}
.step p{margin:0;color:var(--muted);font-size:13px;line-height:1.5}
.arrow{align-self:center;color:var(--muted);animation:nudge 1.8s ease-in-out infinite}
.btn{display:inline-block;background:var(--green);color:#04150d!important;
font-weight:700;padding:11px 18px;border-radius:12px;margin:6px 10px 6px 0;
transition:transform .2s,box-shadow .2s}
.btn:hover{transform:translateY(-2px);box-shadow:0 8px 24px #34d39944;
text-decoration:none}
.btn.ghost{background:transparent;color:var(--text)!important;
border:1px solid var(--line);box-shadow:none}
.ask{display:flex;gap:10px;flex-wrap:wrap}.ask input{flex:1 1 320px;
background:#0b1220;border:1px solid var(--line);border-radius:12px;
color:var(--text);padding:12px 14px;font-size:15px;outline:0;
transition:border-color .2s,box-shadow .2s}
.ask input:focus{border-color:var(--blue);box-shadow:0 0 0 3px #60a5fa33}
.ask button{background:var(--blue);border:0;border-radius:12px;
padding:12px 22px;font-weight:700;cursor:pointer;transition:transform .15s}
.ask button:active{transform:scale(.97)}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0 0}
.chip{font-size:12px;padding:5px 11px;border-radius:99px;cursor:pointer;
border:1px solid var(--line);background:#0d1422;color:var(--muted);
transition:color .2s,border-color .2s}
.chip:hover{color:var(--text);border-color:var(--blue)}
#ans{white-space:pre-wrap;background:#0b1220;border:1px solid var(--line);
border-radius:12px;padding:14px;margin-top:12px;color:#c7d2e8;display:none;
line-height:1.55}#ans.show{display:block;animation:fadeUp .4s both}
footer{color:var(--muted);font-size:13px;margin-top:28px;line-height:1.6}
code{background:#0b1220;border:1px solid var(--line);padding:1px 6px;
border-radius:6px;font-size:13px;word-break:break-word}
.gloss{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));
gap:12px}.gloss div{background:#0d1422;border:1px solid var(--line);
border-radius:12px;padding:12px 14px;font-size:13px;line-height:1.55;
color:var(--muted)}.gloss b{color:var(--text)}
.race{display:grid;grid-template-columns:repeat(25,1fr);gap:6px;margin:14px 0 8px;
max-width:520px}.race i{aspect-ratio:1;border-radius:50%;background:#2a3858;
transition:background .35s,transform .35s}
.race i.win{background:var(--green);transform:scale(1.15)}
.race i.lose{background:#7f1d1d}
.legend{font-size:12px;color:var(--muted)}
.refresh{display:inline-flex;align-items:center;gap:7px;font-size:12px;
color:var(--muted)}
.ring{width:16px;height:16px;transform:rotate(-90deg)}
.ring circle{fill:none;stroke-width:3}.ring .t{stroke:var(--line)}
.ring .p{stroke:var(--green);stroke-linecap:round;stroke-dasharray:44;
stroke-dashoffset:0}
.reveal{animation:fadeUp .6s cubic-bezier(.2,.8,.2,1) both;
animation-delay:calc(var(--i,0)*70ms)}
.static .reveal,.static .bar i,.static .banner.ok::after,.static #ans.show{
animation:none}
@keyframes fadeUp{from{opacity:0;transform:translateY(14px)}to{opacity:1;
transform:none}}
@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes pulse{0%{box-shadow:0 0 0 0 #34d39988}70%{box-shadow:0 0 0 9px #0000}
100%{box-shadow:0 0 0 0 #0000}}
@keyframes sweep{0%,60%{transform:translateX(-100%)}100%{transform:translateX(100%)}}
@keyframes sheen{to{background-position:-200% 0}}
@keyframes drift{to{transform:translate(-60px,40px)}}
@keyframes nudge{50%{transform:translateX(4px)}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{
animation:none!important;transition:none!important}}
@media (max-width:640px){.links a{margin-left:10px}.card .v{font-size:26px}}
"""

_NAV = """<nav><div class="logo">blink<span>ut</span> <span class="pill">flash sale</span></div>
<div class="links"><a href="/" class="{h}">Home</a><a href="/dashboard" class="{d}">Ops dashboard</a>
<a href="/docs">API docs</a><a href="/health">Health</a><a href="/ready">Ready</a>
<a href="/metrics">Metrics</a></div></nav>"""

# Runs in <head>: auto-refresh reloads must not replay entrance animations.
_HEAD_JS = """<script>try{if(sessionStorage.getItem('bk_auto')){
sessionStorage.removeItem('bk_auto');document.documentElement.className='static'}}catch(e){}</script>"""


def _page(title, body, active="", refresh=False, script=""):
    nav = _NAV.format(h="on" if active == "home" else "",
                      d="on" if active == "dash" else "")
    meta = ("<noscript><meta http-equiv='refresh' content='10'></noscript>"
            if refresh else "")
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<meta name='color-scheme' content='dark'>{meta}"
            f"<title>{html.escape(title)}</title>{_HEAD_JS}<style>{_CSS}</style>"
            f"</head><body><div class='wrap'>{nav}{body}</div>"
            f"<script>{_COMMON_JS}{script}</script></body></html>")


# Count-up for integer .v[data-count] values (skipped for reduced motion
# and for auto-refresh reloads).
_COMMON_JS = """
(function(){var rm=matchMedia('(prefers-reduced-motion:reduce)').matches;
var st=document.documentElement.className==='static';
if(rm||st)return;
document.querySelectorAll('[data-count]').forEach(function(el){
var to=parseInt(el.getAttribute('data-count'),10);if(!(to>0))return;
var t0=performance.now(),d=900;(function f(t){var p=Math.min(1,(t-t0)/d);
el.textContent=Math.round(to*(1-Math.pow(1-p,3)));if(p<1)requestAnimationFrame(f)})(t0)});
})();
"""

# Illustration of the "50 threads race for stock 10" test - NOT live data.
_RACE_JS = """
(function(){var box=document.getElementById('race');if(!box)return;
var N=50,W=10,dots=[];for(var i=0;i<N;i++){var d=document.createElement('i');
box.appendChild(d);dots.push(d)}
var rm=matchMedia('(prefers-reduced-motion:reduce)').matches;
function paint(){var order=dots.map(function(_,i){return i}).sort(function(){
return Math.random()-.5});order.forEach(function(idx,rank){
setTimeout(function(){dots[idx].className=rank<W?'win':'lose'},rm?0:rank*45)})}
function reset(){dots.forEach(function(d){d.className=''})}
paint();if(!rm)setInterval(function(){reset();setTimeout(paint,500)},6500);
})();
"""


def landing():
    body = f"""
<span class="pill ok reveal"><span class="dot"></span>live · zero-oversell backend</span>
<h1 class="reveal" style="--i:1">A flash sale that can<br>
<em>never oversell.</em></h1>
<p class="sub reveal" style="--i:2">500 dark stores, 20 hot products, a 100×
traffic spike and flaky payments. Blinkut reserves stock with one atomic
database update, confirms or compensates through a checkout saga, and sheds
spike load through a FIFO waiting room, so the last unit is sold exactly once.</p>
<p class="reveal" style="--i:3"><a class="btn" href="/dashboard">Open ops dashboard →</a>
<a class="btn ghost" href="/docs">Explore the API</a></p>

<section class="reveal" style="--i:4"><h2>The last-unit race, illustrated</h2>
<p class="note">50 buyers hit stock of 10 at the same instant. The database
lets exactly 10 through; the other 40 get a clean <code>409 sold out</code>.
This animation illustrates the concurrency test in
<code>tests/test_core.py</code>; it is not live traffic.</p>
<div class="race" id="race" aria-label="50 requests racing for 10 units"></div>
<div class="legend"><span class="good">●</span> reserved (10)
&nbsp; <span class="bad">●</span> 409 sold out (40)</div></section>

<div class="flow">
<div class="step reveal" style="--i:5"><b>1 · Reserve (TTL)</b><p>Atomic
<code>UPDATE … WHERE available ≥ qty</code>. Rowcount 1 = reserved,
0 = clean 409. No read-then-write race. Holds expire after
{config.RESERVATION_TTL_SECONDS}s.</p></div><div class="arrow">→</div>
<div class="step reveal" style="--i:6"><b>2 · Checkout saga</b><p>Idempotency-Key
on reserve and checkout. Retries and double-clicks never double-book.</p></div>
<div class="arrow">→</div>
<div class="step reveal" style="--i:7"><b>3 · Signed webhook</b><p>HMAC-verified
payment event confirms the order; failure or timeout releases stock exactly once.</p></div>
<div class="arrow">→</div>
<div class="step reveal" style="--i:8"><b>4 · Outbox events</b><p>State and event
commit in one transaction; a worker publishes after. Broker down = events wait,
nothing is lost.</p></div>
</div>

<section class="reveal" style="--i:9"><h2>What this means in the real world</h2>
<div class="gloss">
<div><b>For shoppers</b><br>If checkout succeeds, the item exists. No
"sorry, it sold out" after you have paid, and no double charge on a retry.</div>
<div><b>For store ops</b><br>One screen shows what is left, what is held in
carts, and what needs restocking, straight from the source-of-truth table.</div>
<div><b>For the business</b><br>Abandoned carts return stock automatically
when the hold expires, so inventory is not locked by people who left.</div>
<div><b>For engineers</b><br>Failures are contained: a poison event is
dead-lettered after 3 tries and replayable, without blocking the rest.</div>
</div></section>

<div class="grid">
<div class="card reveal" style="--i:10"><div class="v good">0</div>
<div class="k">oversell, by construction</div>
<div class="hint">Enforced in the database, verified by a 50-thread test.</div></div>
<div class="card reveal" style="--i:11"><div class="v">429</div>
<div class="k">clean load shedding</div>
<div class="hint">Rate limit plus waiting room with queue position and Retry-After.</div></div>
<div class="card reveal" style="--i:12"><div class="v">DLQ</div>
<div class="k">poison-event isolation</div>
<div class="hint">Dead-letter after 3 tries; replay endpoint after a fix.</div></div>
<div class="card reveal" style="--i:13"><div class="v">CQRS</div>
<div class="k">catalog read model</div>
<div class="hint">Strong consistency for stock and money, eventual for browsing.</div></div>
</div>
<section><h2>Try it</h2><p class="note">Eval flow (EVAL_MODE): seed stock,
reserve, checkout, send a signed webhook, watch the order reach
<code>CONFIRMED</code>, then check the dashboard invariant banner.</p>
<p><code>POST /api/eval/setup</code> · <code>POST /api/cart/reserve</code> ·
<code>POST /api/checkout</code> · <code>POST /api/payments/webhook</code> ·
<code>GET /api/orders/{{id}}</code></p></section>
<footer>India AI Open Round 2 · Software Engineer (Backend) · Scale ·
FastAPI + Postgres + Redis Streams (Redis optional on the free tier) ·
Architecture and trade-offs in the repo README / ARCHITECTURE.md.</footer>"""
    return _page("Blinkut Flash Sale - Zero-Oversell Backend", body,
                 active="home", script=_RACE_JS)


def _esc(v):
    return html.escape(str(v))


def _health_checks(d):
    """Plain rules over the snapshot -> (level, title, detail, action).

    level: ok | warn | bad. Thresholds are deliberately simple so each
    status can be explained in one sentence."""
    m = d["metrics"]
    checks = []

    v = len(d["oversell_violations"])
    checks.append(("bad" if v else "ok", "Oversell invariant",
                   f"{v} store/product rows violate it." if v else
                   "Every row: available ≥ 0 and available + reserved ≤ total.",
                   "Stop selling that SKU and inspect its reservations." if v
                   else "Nothing to do."))

    pending = d["outbox_pending"]
    ages = [e["age_s"] for e in d["recent_events"] if e["published"] == 0]
    oldest = max(ages) if ages else 0
    if pending == 0:
        checks.append(("ok", "Outbox", "No events waiting to publish.",
                       "Nothing to do."))
    elif oldest > 60:
        checks.append(("warn", "Outbox backlog",
                       f"{pending} events pending; oldest visible is "
                       f"{round(oldest)}s old, so the publisher is not keeping up.",
                       "Check the worker / BACKGROUND_WORKER and Redis "
                       "connectivity. Events are safe in the outbox."))
    else:
        checks.append(("ok", "Outbox draining",
                       f"{pending} events pending, all under a minute old.",
                       "Normal during a spike; should return to 0."))

    dead = d["outbox_dead"]
    checks.append(("bad" if dead else "ok", "Dead-letter queue",
                   f"{dead} events parked after repeated failures." if dead
                   else "No poison events.",
                   "Fix the consumer, then POST /api/ops/dlq/replay." if dead
                   else "Nothing to do."))

    er = m["error_rate"]
    lvl = "bad" if er >= 0.05 else "warn" if er >= 0.01 else "ok"
    checks.append((lvl, "Server errors (5xx)", f"{er:.2%} of {m['requests']} requests.",
                   "Check logs for the failing endpoint." if lvl != "ok"
                   else "Nothing to do."))

    p95 = m.get("p95_latency_ms", 0)
    lvl = "warn" if p95 > 500 else "ok"
    checks.append((lvl, "Latency", f"p95 {p95}ms · p99 {m.get('p99_latency_ms', 0)}ms.",
                   "Hot-row contention or DB pool pressure; see ARCHITECTURE.md "
                   "scaling notes." if lvl != "ok" else "Within target (p95 ≤ 500ms)."))
    return checks


def dashboard(d):
    m = d["metrics"]
    violations = len(d["oversell_violations"])
    if violations:
        banner = (f"<div class='banner bad reveal'><b>⚠ Oversell invariant "
                  f"violated</b> - Oversell violations: {violations} store/product "
                  f"rows. Investigate before selling.</div>")
    else:
        banner = ("<div class='banner ok reveal'><b>✓ Zero-oversell invariant "
                  "holds</b> - every store/product: available ≥ 0 and "
                  "available + reserved ≤ total. Oversell violations: 0.</div>")

    def num(v):
        return f"data-count='{v}'" if isinstance(v, int) else ""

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
         f"held up to {config.RESERVATION_TTL_SECONDS}s · "
         f"{d['reservations']['EXPIRED']} expired · "
         f"{d['reservations']['RELEASED']} released"),
        (d["outbox_pending"], "outbox pending",
         "warn" if d["outbox_pending"] else "good"),
        (d["outbox_dead"], "dead-letter events",
         "bad" if d["outbox_dead"] else "good"),
    ]
    card_html = "".join(
        f"<div class='card reveal' style='--i:{i}'>"
        f"<div class='v {hint if hint in ('good', 'warn', 'bad') else ''}' "
        f"{num(v)}>{_esc(v)}</div><div class='k'>{_esc(k)}</div>"
        + (f"<div class='hint'>{_esc(hint)}</div>"
           if hint not in ("good", "warn", "bad", "") else "")
        + "</div>" for i, (v, k, hint) in enumerate(cards))

    checks = _health_checks(d)
    worst = ("bad" if any(c[0] == "bad" for c in checks) else
             "warn" if any(c[0] == "warn" for c in checks) else "ok")
    status_txt = {"ok": "All systems healthy", "warn": "Needs attention",
                  "bad": "Action required"}[worst]
    label = {"ok": ("OK", "good"), "warn": ("WATCH", "warn"), "bad": ("ACT", "bad")}
    check_html = "".join(
        f"<div class='check'><span class='dot {'' if lv == 'ok' else lv}'></span>"
        f"<div><b>{_esc(t)}</b><p>{_esc(det)}<br><span style='color:var(--text)'>"
        f"→ {_esc(act)}</span></p></div>"
        f"<span class='st {label[lv][1]}'>{label[lv][0]}</span></div>"
        for lv, t, det, act in checks)

    inv_rows = ""
    low_items = []
    for r in d["inventory"]:
        total = r["total"] or 1
        pct = max(0, min(100, round(100 * r["available"] / total)))
        if r["available"] <= 0:
            state, tag, cls = "sold out", "out", "out"
            low_items.append((r["store_id"], r["product_id"], "sold out"))
        elif pct <= 20:
            state, tag, cls = "low stock", "low", "low"
            low_items.append((r["store_id"], r["product_id"],
                              f"{r['available']} left"))
        else:
            state, tag, cls = "healthy", "healthy", ""
        inv_rows += (
            f"<tr><td>{_esc(r['store_id'])}</td><td>{_esc(r['product_id'])}</td>"
            f"<td><b>{r['available']}</b></td><td>{r['reserved']}</td>"
            f"<td>{r['total']}</td><td><div class='bar {cls}'>"
            f"<i style='width:{pct}%'></i></div></td>"
            f"<td>{pct}% left</td><td><span class='tag {tag}'>{state}</span></td></tr>")
    if not inv_rows:
        inv_rows = ("<tr><td colspan='8'>No inventory seeded yet - "
                    "POST /api/eval/setup to seed a store/product.</td></tr>")
    restock = ""
    if low_items:
        items = ", ".join(f"{_esc(s)}/{_esc(p)} ({_esc(n)})"
                          for s, p, n in low_items[:6])
        restock = (f"<p class='note'><b>Restock candidates:</b> {items}. "
                   f"Held units return to <i>available</i> automatically if "
                   f"carts expire, so check "
                   f"<a href='/api/ops/restock-suggestions'>restock suggestions"
                   f"</a> before ordering more.</p>")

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
    stamp = time.strftime("%H:%M:%S", time.gmtime()) + " UTC"
    chips = "".join(
        f"<span class='chip' onclick=\"pick('{q}')\">{q}</span>"
        for q in ("any oversell?", "sale summary", "stock", "error rate",
                  "dlq", "waiting room"))
    body = f"""
<div class="reveal" style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
<span class="pill"><span class="dot {'' if worst == 'ok' else worst}"></span>{status_txt}</span>
<span class="refresh"><svg class="ring" viewBox="0 0 16 16"><circle class="t" cx="8"
cy="8" r="7"/><circle class="p" id="ringp" cx="8" cy="8" r="7"/></svg>
<span id="rtxt">refreshing every 10s</span> · snapshot {stamp}</span></div>
<h1 class="reveal" style="font-size:34px;--i:1">Flash-sale operations</h1>
<p class="sub reveal" style="--i:2">Live RED metrics, stock source of truth,
outbox and queue. The same snapshot as <code>GET /api/ops/summary</code>.</p>
{banner}
<div class="grid">{card_html}</div>

<section class="reveal" style="--i:8"><h2>Health checks</h2>
<p class="note">Simple rules over the numbers above; each line says what is
measured and what to do about it.</p><div class="checks">{check_html}</div></section>

<section class="reveal" style="--i:9"><h2>Ask ops</h2>
<p class="note">Answers are computed from the database at ask time - no
hallucinated numbers. Click a question or type your own.</p>
<div class="ask"><input id="q" value="any oversell?" aria-label="Ask ops"
onkeydown="if(event.key==='Enter')ask()"><button onclick="ask()">Ask</button></div>
<div class="chips">{chips}</div>
<div id="ans" aria-live="polite"></div></section>

<section class="reveal" style="--i:10"><h2>Inventory - source of truth</h2>
<p class="note">Reserve is one atomic UPDATE per (store, product) row, so this
table can never go negative. <b>Reserved</b> units are in someone's cart and
come back if payment does not arrive within the hold time.</p>{restock}
<table><thead><tr><th>Store</th><th>Product</th><th>Available</th><th>Reserved</th>
<th>Total</th><th>Stock</th><th></th><th>Status</th></tr></thead>
<tbody>{inv_rows}</tbody></table></section>

<section class="reveal" style="--i:11"><h2>Recent outbox events</h2>
<p class="note">Written in the same transaction as the state change; the worker
publishes them and consumers are idempotent. Showing the latest 15.</p>
<table><thead><tr><th>Event</th><th>Aggregate</th><th>State</th><th>Age</th></tr></thead>
<tbody>{ev_rows}</tbody></table></section>

<section class="reveal" style="--i:12"><h2>Spike protection</h2>
<p class="note">Waiting room snapshot: <code>{_esc(wr)}</code><br>
Responses by status: <code>{_esc(m['by_status'])}</code> ·
Avg latency {_esc(m['avg_latency_ms'])}ms</p></section>

<section class="reveal" style="--i:13"><h2>How to read this page</h2><div class="gloss">
<div><b>Available vs reserved</b><br>Available can be bought now. Reserved is held
for a cart and returns automatically on timeout or failed payment.</div>
<div><b>Outbox</b><br>Events saved with the stock change, then published.
Pending should trend to 0; a growing number means the publisher is stuck.</div>
<div><b>Dead-letter</b><br>Events that failed 3 times. They are parked, not lost,
and can be replayed after a fix.</div>
<div><b>p95 latency</b><br>95% of requests finish faster than this. Watch it
rise before errors do.</div></div></section>
<footer>Blinkut Flash Sale · <a href="/docs">API docs</a> ·
<a href="/metrics">raw metrics</a> · <a href="/ready">readiness</a></footer>"""
    return _page("Blinkut - Ops Dashboard", body, active="dash",
                 refresh=True, script=_DASH_JS)


_DASH_JS = """
function pick(t){document.getElementById('q').value=t;ask()}
async function ask(){const q=document.getElementById('q').value;
const a=document.getElementById('ans');a.className='show';
a.textContent='Checking live data…';
try{const r=await fetch('/api/ops/ask',{method:'POST',
headers:{'Content-Type':'application/json'},body:JSON.stringify({question:q})});
const j=await r.json();a.textContent=j.answer;}
catch(e){a.textContent='Request failed: '+e;}}
(function(){var left=10,ring=document.getElementById('ringp'),
txt=document.getElementById('rtxt'),C=44;
function paused(){return document.hidden||document.activeElement&&
document.activeElement.id==='q'}
setInterval(function(){if(paused())return;left--;
if(ring)ring.style.strokeDashoffset=C*(1-left/10);
if(txt)txt.textContent='refreshing in '+left+'s';
if(left<=0){try{sessionStorage.setItem('bk_auto','1')}catch(e){}
location.reload()}},1000)})();
"""
