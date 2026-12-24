#!/usr/bin/env python3
"""server.py - Apex Forge Website Checkup API (stdlib only, one process).

Endpoints (all JSON unless noted; CORS allowed for SITE_ORIGIN only):
  GET  /health                         {"ok": true}  (the page calls this to wake a sleeping free server;
                                       it also starts a sweep for unserved buyers when one is due)
  GET  /health?deep=1                  200 when everything a buyer needs works, else 503, with which part
                                       doesn't (payments, notices, emails, storage, checker, pdf, owed, settings)
                                       and why; no secrets. &by=watch: asked by someone outside who does so all the
                                       time (apex-watch.yml); the owner hears when they stop
  POST /api/check   {"url": "..."}     free mini-check: grade, score, top 3 problem titles
  GET  /api/plans                      the plans on sale: [{"id","label","cents","kind","available"}]
                                       (monitor also has "first_cents"; it is on sale only while
                                       buyer emails work, so every buyer gets the renewal terms;
                                       with real money, nothing is on sale unless buyer emails work
                                       and Square's payment notices are set up)
  POST /api/checkout {"url", "plan"}   makes a Square hosted checkout for that website and plan
                                       (plan: checkup (default) | pro | monitor); returns its URL
  GET  /api/report?order_id=...        paid report for the website on that Square order
  GET  /api/report.pdf?order_id=...    the same report as a PDF (application/pdf)
  POST /api/refund  {"order_id": ...}  automatic full refund, only when the site could not be reached
                                       (a monitoring order's subscription is cancelled first)
  POST /api/find    {"email", "website"} email a lost report link to the address that paid. The answer
                                       never holds a link and never says whether anything was found.
                                       Emails not working: always 503 (the page then gives the support address).
  GET  /api/dashboard?order_id=...     the buyer's dashboard: plan, report link, scan history,
                                       latest changes, monitoring subscription
  POST /api/cancel  {"order_id": ...}  cancel Monthly Monitoring (Square ends it after the paid month)
  POST /api/square/webhook             Square payment events (signature checked); starts the report early
                                       and sends the buyer one email: the report is ready, or we
                                       couldn't check the website (with the way to a refund)
  GET  /api/admin/summary?days=30      owner only (Authorization: Bearer ADMIN_TOKEN): sales from Square,
                                       counters since start, the last monitoring run (sales=0: skip Square;
                                       proxies=1: how the server sees the owner's own request, for TRUSTED_PROXY_HOPS)
  POST /api/admin/run-monitoring       owner only: start the monthly re-checks in the background

Card data never reaches this server: buyers pay on Square's hosted checkout page.

Every audit runs in a separate short-lived process (runner.py) with the
network guard installed and without any secret in its environment.

Environment:
  PORT (default 10000), BIND (default 0.0.0.0)
  SITE_ORIGIN       e.g. https://apex-checkup.onrender.com (the static site); required for CORS
  TRUST_PROXY=1     take the client address from X-Forwarded-For (Render sets it). The first
                    entry is used: a client can fake it, so per-visitor limits alone never protect
                    anything; the per-order, per-site and overall limits do.
  TRUSTED_PROXY_HOPS  how many proxies in front of this server each add an entry to X-Forwarded-For (a
                    whole number, 1 or more). The entry that many places from the RIGHT is then the
                    visitor, and nobody can fake it. Too small a number counts every visitor as one, and so
                    does one that is too big (the health page notices that one). Don't guess it: measure it on
                    the live server (LAUNCH.md, step 3). With real money nothing is sold until it is set.
  CLIENT_IP_HEADER  optional: a header the host sets to the real client address (used first)
  FREE_WORKERS / PAID_WORKERS  concurrent checks of each kind (default 1 each)
  SQUARE_ACCESS_TOKEN, SQUARE_ENV, SQUARE_LOCATION_ID, SQUARE_WEBHOOK_SIGNATURE_KEY,
  SQUARE_WEBHOOK_URL, CHECKUP_PRICE_CENTS, PRO_PRICE_CENTS, MONITOR_FIRST_CENTS, MONITOR_PRICE_CENTS,
  SQUARE_MONITOR_PLAN_VARIATION_ID   see square_api.py
  SELLING           only "on" (or not set at all) sells; anything else stops all new sales at once, and
                    people who already paid keep everything
  ADMIN_TOKEN       owner token for /api/admin/*; admin is OFF unless it is at least 24 characters
  APEX_DATA_DIR     where scan history lives (store.py; a temporary disk on Render free: history is
                    best effort, while money data and the monthly-monitoring marker live in Square)
  REPORT_STORE, REPORT_DISK_IS_PERMANENT, S3_ENDPOINT, S3_BUCKET, S3_REGION, S3_KEY_ID, S3_SECRET   where finished reports are saved: see vault.py
  MAIL_BACKEND, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, MAIL_FROM, MAIL_REPLY_TO   see mailer.py
"""
import hashlib
import heapq
import hmac
import ipaddress
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict, defaultdict, deque
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
import square_api as pay  # noqa: E402
import gate  # noqa: E402
import jobs  # noqa: E402
import mailer  # noqa: E402
import monitor  # noqa: E402
import store as store_mod  # noqa: E402
import vault  # noqa: E402

RUNNER = os.path.join(HERE, "runner.py")
RENDER_PDF = os.path.join(REPO, "f1-audit-product", "tools", "render_pdf.py")
PY = sys.executable

MAX_BODY = 4096
POOLS = {"free": threading.BoundedSemaphore(int(os.environ.get("FREE_WORKERS", "1"))),
         "paid": threading.BoundedSemaphore(int(os.environ.get("PAID_WORKERS", "1")))}
RUN_TIMEOUT = {"light": 60, "full": 110, "pro": 150}
PLAN_MODE = {"checkup": "full", "pro": "pro", "monitor": "full"}    # runner mode per plan
PLAN_RE = re.compile(r"^[a-z_]{1,20}$")
ADMIN_MIN_LEN = 24
STARTED = time.time()
REPORT_TTL = 30 * 24 * 3600

# in-memory state (lost on restart; finished reports are also saved, see vault.py)
_lock = threading.Lock()
_reports = OrderedDict()        # order_id -> {"at", "result"}
_pdfs = OrderedDict()           # order_id -> bytes
_fatal = {}                     # order_id -> time the paid run could not reach the site
_hits = defaultdict(deque)      # rate-limit key -> deque of timestamps
_inflight = {}                  # order_id -> [lock, users]: one report or refund at a time per order
_finished = OrderedDict()       # order_id -> {"at", "result"}: built, not handed to the buyer yet
_misses = OrderedDict()         # order_id -> how often the check itself failed (not the site)
_counters = {"free_checks": 0, "checkouts_started": 0, "reports_delivered": 0}   # since this process started
_refunded = OrderedDict()       # order_id -> time: refunded here, never cache a report for it again
_not_ours = OrderedDict()       # order_id -> time: a webhook for a payment that isn't an Apex order
_uncheckable = OrderedDict()    # site -> time a free check found we can't judge it (0: we can)
UNCHECKABLE_S = 24 * 3600
_orders_met = OrderedDict()     # order_id -> time: its checkout was made here; maybe nobody paid
_orders_paid = OrderedDict()    # order_id -> time: Square showed us, or told us, that it was paid
_ready_sent = OrderedDict()     # order_id -> time: report-ready email went out (this process)
_handed = OrderedDict()         # order_id -> time: the owner has an email about this sale (this process)
_prewarming = set()             # order ids whose report is being built (or waits for a new try) in the background
_paid_waiting = 0               # buyers waiting for a paid worker (monitoring waits while > 0)
MAX_CACHE = 500
PAID_KEEP = 50000               # paid orders remembered (their buyers never wait behind strangers)
NOT_OURS_S = 600                # ignore repeated webhooks for a non-Apex order this long
BACKGROUND_WAIT_S = 900         # how long a monitoring scan waits for a free paid worker
REFUND_WAIT_S = 5               # how long a refund waits for a report that is being built
REPORT_WAIT_S = 170             # how long a second request waits for a report that is being built
FINISHED_S = 6 * 3600           # a built report nobody has opened yet is kept this long
RECHECK_S = 600                 # ask Square again whether an open report was refunded, at most this often
MISSES_MAX = 2                  # after this many failed checks a paid order can be refunded
PREWARM_DELAYS = (120, 600, 1800, 3600, 4 * 3600, 12 * 3600, 24 * 3600)     # new tries for a paid report
PREWARM_TELL = 2                # from this retry on, a buyer whose website we couldn't check gets an email
TROUBLE_RETRIES = (60, 300)
READY_RETRIES = (60, 300, 900, 3600, 3600, 4 * 3600, 12 * 3600, 24 * 3600)     # the "report ready" email
SAVE_RETRIES = (30, 120, 600, 3600, 3600, 4 * 3600, 12 * 3600)
MARK_RETRIES = (30, 120, 600, 3600, 3600)
ALERT_RETRIES = (0, 60, 600, 3600, 4 * 3600)
FIND_SLOT_S = 2.0               # every lookup takes at least this long, found or not
FIND_QUEUE = 50                 # "find my report" requests waiting for the one worker
REFUND_RETRIES = 3              # automatic new tries for a refund that Square reports as failed later

def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


LIMITS = {                      # key prefix -> (max events, window seconds)
    "free-ip": (_env_int("LIMIT_FREE_PER_IP", 5), 3600),
    "free-host": (_env_int("LIMIT_FREE_PER_SITE", 3), 3600),
    "free-all": (_env_int("LIMIT_FREE_TOTAL", 20), 600),
    "paid-session": (4, 3600),
    "prewarm": (3, 3600),       # reports started by Square's payment notice, per order
    "order": (120, 3600),       # requests about one order that ask Square
    "order-ip": (60, 3600),     # lookups of orders we don't know to be paid, per visitor
    "refund-session": (3, 3600),
    "find-ip": (10, 3600),
    "find-pair": (5, 3600),     # lookups for one address and website: nobody can use up another site's
    "find-mail": (2, 3600),     # "find my report" emails that went out for one address and website
    "find-mail-day": (6, 86400),    # ... for one address
    "find-mail-all": (100, 86400),  # ... in total, so they never eat the mail plan's daily allowance
    "checkout-ip": (_env_int("LIMIT_CHECKOUT_PER_IP", 10), 3600),
    "checkout-all": (_env_int("LIMIT_CHECKOUT_TOTAL", 30), 60),     # a minute: whoever uses it up can't close the shop for long
    "cancel-session": (5, 3600),
    "admin-fail": (_env_int("LIMIT_ADMIN_FAILS", 10), 3600),   # wrong admin tokens per address
}


MAX_WAITING = {"free": 8, "paid": 20}             # checks that may wait for a worker; the rest hear "busy" at once
_waiting_for = {"free": 0, "paid": 0}
MAX_TABS = 5                    # requests about one order at the same time
# Requests that aren't for someone we know has paid never hold more than about half of gate.MAX_CONNECTIONS:
UNPAID_AT_ONCE = 20             # ...about orders whose checkout was made here
STRANGERS_AT_ONCE = 20          # ...about orders we have never heard of, waiting included
CHECKOUTS_AT_ONCE = 15
PLANS_AT_ONCE = 20
PER_VISITOR = 3                 # of each of the first two, for one visitor
GUESS_WAIT_S = 15               # how long an unknown order waits for its turn
GUESS_SLOT_S = 1.0              # a made-up order id keeps its turn this long
_guess_slots = threading.Semaphore(3)
_rooms = defaultdict(int)       # name -> requests in there now
MAX_KEYS = 20000                # rate-limit keys remembered at once (a flood brings a new one per request)


def _tidy_hits(now):
    """The caller holds _lock. Forget keys whose time is up; when that isn't enough, visitor
    addresses first (those are what a flood makes up), the ones used longest ago. Without this a flood of made-up addresses fills the memory for good."""
    for k in [k for k, q in _hits.items() if not q or now - q[-1] > LIMITS[k[0]][1]]:
        del _hits[k]
    if len(_hits) >= MAX_KEYS:
        for k in sorted(_hits, key=lambda k: (not k[0].endswith("-ip"), _hits[k][-1]))[:MAX_KEYS // 4]:
            del _hits[k]


def _limit_key(kind, key):
    """Whatever a visitor sends, a key stays small."""
    return kind, key if len(key) <= 100 else hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()


def allow(kind, key, now=None):
    now = now or time.time()
    n, win = LIMITS[kind]
    with _lock:
        if len(_hits) >= MAX_KEYS:
            _tidy_hits(now)
        q = _hits[_limit_key(kind, key)]
        while q and now - q[0] > win:
            q.popleft()
        if len(q) >= n:
            return False
        q.append(now)
        return True


@contextmanager
def at_once(name, most):
    """Yields False when `most` requests are in the room called `name` already."""
    with _lock:
        ok = _rooms[name] < most
        _rooms[name] += ok
    try:
        yield ok
    finally:
        with _lock:
            _rooms[name] -= ok
            if not _rooms[name]:
                del _rooms[name]


def about_order(sid, ip, answer, open_already=False):
    """Every request about an order comes through here before it may cost anything: answer() runs
    for an order that Square says was paid, and for a report that is open here already."""
    with at_once("order:" + sid, MAX_TABS) as ok:
        if not ok:
            return 503, {"ok": False, "error": "This page is open several times already. Try again in a minute."}
        return (None if open_already else order_gate(sid, ip)) or answer()


def order_gate(sid, ip):
    """None, or the answer for an order we can't do anything for right now.

    Looking an order up costs a request or two to Square and a seat in this server, and anyone can
    make up order ids, or open checkouts they never pay. So an order we know to be paid goes straight on.
    One whose checkout was made here is looked up, a few at a time. One we have never heard of
    waits for one of three turns, first come, first served, a few per visitor; a made-up one keeps its
    turn for a second. So a flood of them costs Square three requests a second, and a real buyer
    we don't know yet waits a moment instead of being turned away."""
    with _lock:
        paid, met = sid in _orders_paid, sid in _orders_met
    if not (paid or met) and _recently_not_ours(sid):
        return 402, {"ok": False, "error": "We couldn't find a payment for this link."}
    if not (paid or allow("order-ip", ip)) or ((paid or met) and not allow("order", sid)):
        return 429, {"ok": False, "error": "Too many requests. Try again in an hour."}
    if paid:
        return None
    room, most = ("unpaid", UNPAID_AT_ONCE) if met else ("strangers", STRANGERS_AT_ONCE)
    with at_once(room, most) as space, at_once(room + ":" + ip, PER_VISITOR) as fair:
        if space and fair and met:
            return _look_up(sid)[1]
        if space and fair and _guess_slots.acquire(timeout=GUESS_WAIT_S):
            try:
                end = time.monotonic() + GUESS_SLOT_S
                no = _look_up(sid)[1]
                if no and no[0] == 402:
                    time.sleep(max(0.0, end - time.monotonic()))
                return no
            finally:
                _guess_slots.release()
    return 503, {"ok": False, "error": "We are very busy just now. Try again in a minute."}


def _look_up(sid):
    """(paid order, None), or (None, the answer that says why not)."""
    try:
        return get_order(sid), None
    except pay.NotPaidYet as e:              # ours; the payment may show up on the order a moment later
        return None, (402, {"ok": False, "error": str(e), "unpaid": True})
    except pay.PaymentError as e:
        return None, (402, {"ok": False, "error": str(e)})
    except pay.SquareUnavailable:
        return None, (503, {"ok": False, "error": "We couldn't confirm the payment just now. Try again in a minute."})


def get_order(sid):
    """pay.get_paid_order, remembering what came of it."""
    try:
        sess = pay.get_paid_order(sid)
    except pay.NotOurs:
        _remember(_not_ours, sid)            # e.g. a shop sale: don't ask Square about it for a while
        raise
    _remember(_orders_paid, sid, PAID_KEEP)
    _saw_sales({sid: sess.get("created") or 0})
    return sess


def give_back(kind, key):
    """That event didn't really happen (the checker was busy): don't count it."""
    with _lock:
        q = _hits.get(_limit_key(kind, key))
        if q:
            q.pop()


def blocked(kind, key, now=None):
    """True when this key already used up its limit (does not count as an event)."""
    now = now or time.time()
    n, win = LIMITS[kind]
    with _lock:
        return sum(now - t <= win for t in _hits.get(_limit_key(kind, key), ())) >= n


def bump(name):
    with _lock:
        _counters[name] += 1


def data():
    """The scan-history store, or None when the disk can't be used (never breaks a request)."""
    try:
        return store_mod.default()
    except Exception as e:
        sys.stderr.write(f"store unavailable: {type(e).__name__}\n")
        return None


def plan_of(paid):
    """Old orders have no plan field: they are Website Checkups."""
    p = paid.get("plan") or "checkup"
    return p if p in PLAN_MODE else "checkup"


def _cache_put(store, key, val):
    with _lock:
        store[key] = val
        store.move_to_end(key)
        while len(store) > MAX_CACHE:
            store.popitem(last=False)


def worker_env():
    """Only what the runner needs. No Square token, no proxies."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
           "HOME": tempfile.gettempdir(), "PYTHONDONTWRITEBYTECODE": "1"}
    if os.environ.get("SELFSERVE_TEST_ALLOW_LOOPBACK") == "1":
        env["SELFSERVE_TEST_ALLOW_LOOPBACK"] = "1"
    return env


BUSY = {"ok": False, "busy": True, "error": "The checker is busy. Try again in a minute."}


def _run_runner(mode, url):
    """One audit in its own short-lived process (the caller holds a worker)."""
    try:
        p = subprocess.run([PY, "-I", RUNNER, mode, url], capture_output=True, text=True,
                           timeout=RUN_TIMEOUT[mode], env=worker_env(), cwd=HERE)
        line = (p.stdout or "").strip().splitlines()
        if p.returncode != 0 or not line:
            return {"ok": False, "error": "The check failed unexpectedly. Try again in a minute."}
        return json.loads(line[-1])
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "The website took too long to answer. Try again in a minute."}


def _waiting(delta):
    global _paid_waiting
    with _lock:
        _paid_waiting += delta


def run_checkup(mode, url, pool=None):
    """Returns the runner's JSON, or {"ok": False, "busy": True} when full.
    Free checks and paid reports have separate worker pools, so a burst of
    free checks can never keep a paying buyer waiting. A buyer waiting for a
    paid worker is counted, so the monthly monitoring run steps aside."""
    name = pool or ("free" if mode == "light" else "paid")
    sem = POOLS[name]
    with _lock:
        if _waiting_for[name] >= MAX_WAITING[name]:
            return dict(BUSY)
        _waiting_for[name] += 1
    if name == "paid":
        _waiting(+1)
    try:
        got = sem.acquire(timeout=30 if mode == "light" else 90)
    finally:
        with _lock:
            _waiting_for[name] -= 1
        if name == "paid":
            _waiting(-1)
    if not got:
        return dict(BUSY)
    try:
        return _run_runner(mode, url)
    finally:
        sem.release()


def background_run_checkup(mode, url, wanted=lambda: False):
    """For work nobody is waiting for (the monthly checks, reports a restart left unfinished):
    takes a paid worker only while no buyer is waiting for one, so a buyer who is waiting always
    gets the next free worker. When wanted() says that this report's own buyer has turned up,
    it goes on as that buyer."""
    sem = POOLS["paid"]
    end = time.time() + BACKGROUND_WAIT_S
    while True:
        if wanted():
            return run_checkup(mode, url)
        with _lock:
            waiting = _paid_waiting
        if waiting == 0 and sem.acquire(blocking=False):
            break
        if time.time() > end:
            return dict(BUSY)
        time.sleep(0.2)
    try:
        return _run_runner(mode, url)
    finally:
        sem.release()


def render_pdf(markdown):
    with tempfile.TemporaryDirectory() as d:
        md, pdf = os.path.join(d, "report.md"), os.path.join(d, "report.pdf")
        with open(md, "w") as f:
            f.write(markdown)
        p = subprocess.run([PY, "-I", RENDER_PDF, md, pdf], capture_output=True, text=True,
                           timeout=60, env=worker_env())
        if p.returncode != 0 or not os.path.exists(pdf) or os.path.getsize(pdf) < 2000:
            return None
        with open(pdf, "rb") as f:
            return f.read()


NOT_SHOWN = ("ok", "error", "mode", "markdown", "fatal", "input_error", "busy")       # of what the runner says; the rest is the report's


def public_report(sid, res, plan=None):
    out = {k: v for k, v in res.items() if k not in NOT_SHOWN}
    out.update(ok=True, pdf_url="/api/report.pdf?order_id=" + sid)
    if plan:
        out["plan"] = plan       # the report page shows the renewal terms for monitor orders
    return out


def _cached(sid):
    with _lock:
        hit = _reports.get(sid)
    if hit and time.time() - hit["at"] < REPORT_TTL:
        return hit
    return None


def _remember(store, key, most=5000):
    with _lock:
        store[key] = time.time()
        store.move_to_end(key)
        while len(store) > most:
            store.popitem(last=False)


def _is_refunded(sid):
    with _lock:
        return sid in _refunded


SAVED_DOWN_MSG = "We couldn't open your saved report just now. Try again in a minute."
REFUNDED_MSG = "This payment was refunded, so this report link no longer works."
REFUND_STARTED_MSG = ("A refund was started for this payment but hasn't finished. Press the refund button to finish it.")
DELIVERED_MSG = "Your report was delivered, so there is no automatic refund. If something is wrong, write to us."
READY_MSG = "Your report is ready. Reload this page to see it."
BY_HAND_MSG = "We can't refund this payment automatically. Write to us and we'll refund it by hand."


@contextmanager
def order_lock(sid, timeout=-1):
    """One report or refund at a time per order in this server; yields False when it is still
    taken after `timeout` seconds. (Between two servers, Square's order decides: see
    square_api.claim_delivery and claim_refund.)"""
    with _lock:
        entry = _inflight.setdefault(sid, [threading.Lock(), 0])
        entry[1] += 1
    got = entry[0].acquire(timeout=timeout)
    try:
        yield got
    finally:
        if got:
            entry[0].release()
        with _lock:
            entry[1] -= 1
            if entry[1] == 0 and _inflight.get(sid) is entry:
                del _inflight[sid]


def _others_want(sid):
    """Someone is waiting for the order's lock that the caller holds."""
    with _lock:
        return (_inflight.get(sid) or (None, 0))[1] > 1


def paid_result(sid):
    """(http status, payload) for a buyer asking for their report. Builds it if needed."""
    ans = _open_report(sid)
    if ans:
        return ans
    with order_lock(sid, timeout=REPORT_WAIT_S) as mine:   # a second tab waits instead of starting another
        if not mine:
            return 503, {"ok": False, "error": "Your report is still being built. Try again in a minute."}
        return _open_report(sid) or _paid_run(sid)


def _open_report(sid):
    """The answer for a report this server already handed over, or None. Every RECHECK_S Square is
    asked whether the payment still stands, so a refund made in the Dashboard closes the link."""
    hit = _cached(sid)
    if not hit:
        return None
    if time.time() - hit.get("checked", hit["at"]) > RECHECK_S:
        try:
            sess = pay.get_paid_order(sid)
        except pay.PaymentError as e:
            _forget(sid)
            return 402, {"ok": False, "error": str(e)}
        except pay.SquareUnavailable:
            sess = {}                        # they already have it: Square being down changes nothing
        if sess.get("refunded"):
            _gone(sid)
            return 402, {"ok": False, "error": REFUNDED_MSG}
        hit["checked"] = time.time()
    chase_ready_mail(sid)
    return 200, public_report(sid, hit["result"], hit.get("plan"))


def _paid_run(sid):
    """The caller holds the order's lock."""
    sess, refusal = _payment(sid)
    if refusal:
        return refusal
    known = _built(sid) is not None
    try:
        res = _saved(sid)
    except vault.VaultDown:
        if sess.get("delivered"):            # a new check could say something else than the one they saw
            return 503, {"ok": False, "error": SAVED_DOWN_MSG}
        res = None
    if res is not None:
        if not known:                        # another server made it: finish what it may not have got to
            _follow_up(sid, sess, res)
    else:
        with _lock:
            failed = sid in _fatal
        if not allow("paid-session", sid):
            if failed and not sess.get("delivered"):
                return _cannot_check(sess, "We couldn't check your website.")
            return 429, {"ok": False, "error": "This report was just run several times. Try again in an hour."}
        res, refusal = _build(sid, sess, "paid-session")
        if refusal:
            return refusal
    return _hand_over(sid, sess, res)


def _payment(sid):
    """(paid order, None), or (None, answer) when this order can't have a report."""
    sess, no = _look_up(sid)
    if no:
        return None, no
    if sess.get("refunded"):
        _gone(sid)
        return None, (402, {"ok": False, "error": REFUNDED_MSG})
    if sess.get("refund_started"):
        return None, (422, {"ok": False, "error": REFUND_STARTED_MSG, "refundable": True,
                            "site": site_host(sess["website"])})
    return sess, None


def _saved(sid):
    """The finished report of this order: in memory, or saved by an earlier server. None when there
    is none. Raises VaultDown when we can't tell. The caller has checked the payment."""
    res = _built(sid)
    if res is None:
        had = vault.load(sid)
        if had:
            res = had["result"]
            _cache_put(_finished, sid, {"at": time.time(), "result": res})
    return res


def _save(sid, res, plan, replace=False):
    """Save a finished report. Returns the one that counts: an earlier saved one wins, so a report
    never changes. Storage trouble never keeps a report from the buyer: we save it later. By then
    another server may have saved and shown one of its own, so ours only replaces that when this
    server handed ours to the buyer."""
    try:
        return vault.save(sid, res, plan, replace=replace)
    except vault.VaultDown as e:
        sys.stderr.write(f"a report could not be saved yet ({e})\n")

        def again():
            with order_lock(sid, timeout=5) as mine:         # nobody opens it while we find out which one counts
                if not mine:
                    return False
                if _is_refunded(sid):
                    return True
                with _lock:
                    shown = (_reports.get(sid) or {}).get("result") is res
                    waiting = (_finished.get(sid) or {}).get("result") is res
                kept = vault.save(sid, res, plan, replace=shown)
                if waiting and not shown:
                    _cache_put(_finished, sid, {"at": time.time(), "result": kept})
                return True
        jobs.later("save:" + sid, again, SAVE_RETRIES, lane="store")
        return res


def _gone(sid):
    """This payment was refunded: forget the report, here and (in the background) in the storage."""
    _remember(_refunded, sid)
    _forget(sid)
    _settled(sid)
    jobs.later("drop:" + sid, lambda: vault.delete(sid) or True, (0,) + tuple(SAVE_RETRIES), lane="store")


def _built(sid):
    """A finished report that is waiting to be handed over, or None (this server's memory only)."""
    with _lock:
        hit = _finished.get(sid)
        if hit and time.time() - hit["at"] > FINISHED_S:
            hit = _finished.pop(sid, None) and None
    return hit["result"] if hit else None


NOWHERE = "a buyer can't open the report they paid for"


def _cannot_check(sess, msg, again=True):
    """The answer when the site can't be checked. A refund is offered only while one is possible.
    again=False: another try can't end differently, so we don't suggest one."""
    if sess.get("delivered"):
        by_hand(NOWHERE, sess,
                "Their website can't be checked right now and no copy of their report was saved. If they never got "
                "to read it, refund them.")
        return 422, {"ok": False, "refundable": False, "site": site_host(sess["website"]),
                     "error": msg + " Our records show this report was already handed over, so there is no automatic "
                                    "refund. " + ("Try again later, or write to us" if again else "Write to us")
                              + " and we'll sort it out."}
    return 422, {"ok": False, "refundable": True, "site": site_host(sess["website"]),
                 "error": msg + (" You can try again, or refund yourself automatically below." if again else
                                 " Trying again won't change that, so you can refund yourself automatically below.")}


def _limited_msg(res):
    reason = str((res.get("limited") or {}).get("reason") or "").strip().rstrip(".")
    return "We can't give your website a fair check: " + (reason or "too little of it can be read") + "."


def _build(sid, sess, limit, background=False):
    """Run the check for a paid order. (result, None) or (None, answer). limit: the kind of
    allowance the caller used, given back when the checker was too busy to start. background:
    nobody is waiting for it, so everyone who is goes first. The caller holds the order's lock."""
    mode, limited = PLAN_MODE[plan_of(sess)], False
    if background:
        res = background_run_checkup(mode, sess["website"], wanted=lambda: _others_want(sid))
    else:
        res = run_checkup(mode, sess["website"])
    if res.get("busy"):
        give_back(limit, sid)
        return None, (503, {"ok": False, "error": res["error"]})
    if res.get("ok") and res.get("limited"):     # no honest report is possible: not what they paid for
        limited = True
        res = {"ok": False, "fatal": True, "error": _limited_msg(res)}
    broken = not res.get("ok") and not (res.get("input_error") or res.get("fatal"))
    if broken:                               # our checker failed, not (as far as we know) their site
        with _lock:
            _misses[sid] = _misses.get(sid, 0) + 1
            while len(_misses) > MAX_CACHE:
                _misses.popitem(last=False)
            tries = _misses[sid]
        if tries < MISSES_MAX:
            return None, (503, {"ok": False, "error": res.get("error", "The check failed. Try again in a minute.")})
    if not res.get("ok"):
        with _lock:
            _fatal[sid] = time.time()
        msg = "The check keeps failing for your website." if broken else res.get("error") or "We couldn't load that website."
        return None, _cannot_check(sess, msg, again=not limited)
    with _lock:
        _fatal.pop(sid, None)
        _misses.pop(sid, None)
    plan = plan_of(sess)
    res = _save(sid, res, plan)
    _cache_put(_finished, sid, {"at": time.time(), "result": res})
    # only the purchase report counts for monitoring; a buyer re-opening it later is a "view"
    record_scan(sid, res, "report" if not sess.get("delivered") else "view", plan)
    _follow_up(sid, sess, res)
    return res, None


def _follow_up(sid, sess, res):
    """In the background, once the report exists: start the monitoring clock, send the email.
    Also for a saved report, in case the server that made it stopped before it got this far."""
    first, plan = not sess.get("delivered"), plan_of(sess)
    start_state = plan == "monitor" and first and not (sess.get("monitor_state") or {}).get("last")
    if start_state or (mailer.enabled() and not sess.get("ready_mailed")):
        threading.Thread(target=_after_delivery, args=(sid, sess, res if start_state else None),
                         daemon=True).start()


def _hand_over(sid, sess, res):
    """Record the delivery with Square, then give the buyer the report. The order matters: once
    Square has the delivery no refund can start, and once Square has a refund this refuses, so
    nobody ends up with both. The caller holds the order's lock."""
    claim = "ok"
    if not sess.get("delivered"):
        try:
            claim = pay.claim_delivery(sess)
        except pay.SquareUnavailable:
            # Never hand it over unrecorded: after a restart this order would look refundable, and
            # the buyer would end up with both. The report is kept, and the email follows.
            chase_ready_mail(sid)
            return 503, {"ok": False, "error": "Your report is ready, but we couldn't reach the payment system to "
                                              "record it. Try again in a minute."}
        if claim == "taken":         # a refund was started while the check ran
            _forget(sid)
            return 402, {"ok": False, "error": "A refund was started for this payment, so there is no report."}
        if claim == "closed":        # closed by hand in the Dashboard: no automatic refund can start either
            by_hand("a report was handed over that Square won't let us record", sess,
                    "Don't refund this one without checking: the buyer has the report.")
    plan = plan_of(sess)
    _cache_put(_reports, sid, {"at": time.time(), "checked": time.time(), "result": res, "plan": plan})
    with _lock:
        _finished.pop(sid, None)
    bump("reports_delivered")
    return 200, public_report(sid, res, plan)


def _after_delivery(sid, sess, purchase_res):
    """Background, after the buyer has the report: start the monitoring clock on the Square
    order (purchase scan of a monitoring plan), then send the report-ready email once."""
    try:
        if purchase_res is not None:
            f = getattr(pay, "set_monitor_state", None)
            if f is not None:
                f(sess, last=int(time.time()), month=None, failing=monitor.ids_of(monitor.issues_of(purchase_res)),
                  not_measured=monitor.not_measured_of(purchase_res))
        if send_report_ready(sid) is None:
            chase_ready_mail(sid)
    except Exception as e:   # never takes the server down
        sys.stderr.write(f"after-delivery step failed: {type(e).__name__}\n")


def record_scan(sid, res, source, plan="checkup"):
    """Best effort: add this report to the order's history (skipped if one was saved in the last 6 hours,
    e.g. the same report re-run after a restart)."""
    st = data()
    if st is None:
        return
    try:
        last = st.last_scan(sid)
        if last and time.time() - last["at"] < 6 * 3600:
            return
        st.add_scan(sid, res.get("site") or "", res.get("grade"), res.get("score"), monitor.issues_of(res),
                    source=source, plan=plan, not_measured=monitor.not_measured_of(res))
    except Exception as e:
        sys.stderr.write(f"could not save scan history: {type(e).__name__}\n")


def do_refund(sid):
    with order_lock(sid, timeout=REFUND_WAIT_S) as mine:
        if not mine:
            return 409, {"ok": False, "error": "Your website is being checked right now. Wait a minute, then reload "
                                              "this page: you'll get your report, or you can press refund again."}
        if not allow("refund-session", sid):
            return 429, {"ok": False, "error": "Too many refund attempts. Try again in an hour."}
        return _refund(sid)


def _refund(sid):
    """The caller holds the order's lock, so no report is being built here meanwhile."""
    try:
        sess = get_order(sid)
    except pay.PaymentError as e:
        return 402, {"ok": False, "error": str(e)}
    except pay.SquareUnavailable:
        return 503, {"ok": False, "error": "We couldn't reach the payment system. Try again in a minute."}
    if sess.get("refunded"):
        _gone(sid)
        return 200, {"ok": True, "status": "succeeded"}
    with _lock:
        failed_at = _fatal.get(sid)
        handed_over = sid in _reports
    if handed_over or sess.get("delivered"):
        return 409, {"ok": False, "error": DELIVERED_MSG}
    if not sess.get("refund_started"):       # (a refund that has begun is finished, whatever turned up since)
        try:
            ready = _saved(sid) is not None
        except vault.VaultDown:              # there may be one: don't refund on a guess
            return 503, {"ok": False, "error": "We couldn't check your order just now. Try again in a minute."}
        if ready:
            return 409, {"ok": False, "report_possible": True, "error": READY_MSG}
    if not failed_at and not sess.get("refund_started"):
        # e.g. the server restarted: confirm the site is still unreachable first
        res = run_checkup("light", sess["website"], pool="paid")
        if res.get("busy"):
            return 503, {"ok": False, "error": res["error"]}
        if res.get("ok") and not res.get("limited"):
            return 409, {"ok": False, "report_possible": True,
                         "error": "Your website can be reached now. Reload this page to get your report."}
        if not (res.get("fatal") or res.get("input_error") or res.get("limited")):
            return 503, {"ok": False, "error": "We couldn't confirm the problem just now. Try again in a minute."}
    refused = _claim_refund(sess)            # from here on no server can hand over the report
    if refused:
        return refused
    stopped_now = False
    if plan_of(sess) == "monitor":
        stopped = _stop_renewal(sess)
        if isinstance(stopped, tuple):
            pay.release_refund(sess, tried=False)          # Square never turned this refund down
            return stopped
        stopped_now = stopped
        refused = _claim_refund(sess)        # stopping the plan took time: make sure the claim is still ours
        if refused:
            return refused
    try:
        status = pay.refund(sess)
    except (pay.PaymentError, pay.RefundFailed) as e:       # no money moved, and none will
        sys.stderr.write(f"refund turned down: {type(e).__name__}\n")
        pay.release_refund(sess)
        return 502, {"ok": False, "error": "Square turned the refund down, so no money has moved. Try once more. If it "
                                          "happens again, write to us and we'll refund you by hand."
                                          + (" Your monthly plan is already cancelled." if stopped_now else "")}
    except pay.RefundHalfway:                # keep the claim: with a part of the money back, there is no report any more
        by_hand("a part of a refund has to be made by hand", sess,
                "They paid in several payments. Some of that money is on its way back, and Square turned the rest down. "
                "Refund the rest in your Square Dashboard.")
        return 502, {"ok": False, "error": "A part of your money is on its way back. We'll refund the rest by hand. You don't need to "
                                          "do anything."}
    except pay.SquareUnavailable:            # it may or may not have gone through: keep the claim
        return 503, {"ok": False, "error": "The refund didn't go through just now. Try again in a minute."}
    _gone(sid)
    return 200, {"ok": True, "status": status}


def _claim_refund(sess):
    """None when this server may refund now, else the (status, payload) that says why not."""
    try:
        claim = pay.claim_refund(sess)
    except pay.SquareUnavailable:
        return 503, {"ok": False, "error": "We couldn't reach the payment system. Try again in a minute."}
    if claim == "taken":
        return 409, {"ok": False, "error": DELIVERED_MSG}
    if claim == "busy":
        return 503, {"ok": False, "error": "This refund is already being made. Reload this page in a few minutes to check."}
    if claim == "closed":                    # can't be recorded, so it can't be made safely
        _settled(sess["order_id"])           # the owner's from here on
        by_hand("a refund has to be made by hand", sess, "The buyer asked for a refund, but this order is closed in Square.")
        return 409, {"ok": False, "error": BY_HAND_MSG}
    return None


REFUND_LATER = (60, 300, 900, 3600, 3600, 4 * 3600, 12 * 3600)


def refund_failed_later(payment_id):
    """Square says a refund it had accepted didn't happen after all. If it was ours, make a new one:
    the buyer was told their money is coming and may never look again. Tried until there is a clear
    answer; after a restart the sweep takes over."""
    def step():
        try:
            sid = pay.order_of_payment(payment_id)
        except pay.SquareUnavailable:
            return False
        return finish_refund(sid) if sid else True
    if not step():
        jobs.later("refund:" + payment_id, step, REFUND_LATER)


def finish_refund(sid):
    """A refund was started for this order and the money hasn't gone back: do it now, or hand it to
    the owner. True when that's settled, False when it's worth another try soon."""
    try:
        with order_lock(sid, timeout=60) as mine:
            if not mine:
                return False
            sess = pay.get_paid_order(sid)
            if sess.get("refunded") or not sess.get("refund_wanted"):
                _settled(sid)                    # done, or the refund that failed was made in the Dashboard
                return True
            if max(sess.get("failed_refunds", 0), sess.get("refund_attempt", 0)) > REFUND_RETRIES:
                by_hand("Square keeps turning a refund down", sess, "The buyer asked for it. Refund them another way.")
                return True
            code, body = _refund(sid)
            sys.stderr.write(f"an unfinished refund was tried again: {code}\n")
            if code == 409 and body.get("report_possible"):
                start_prewarm(sid, background=True)        # their site is back: they get what they bought instead
                return True
            return code not in (429, 502, 503)
    except pay.PaymentError:                     # e.g. refunded meanwhile, and too old to open
        _settled(sid)
        return True
    except pay.SquareUnavailable:
        return False


def tell_owner(what, *lines, about="", once=False):
    """An alert to the owner, in the background, with new tries when the mail server is busy."""
    jobs.later(f"alert:{what}|{about}", lambda: mailer.alert(what, *lines, about=about, once=once) or not mailer.owner(),
               ALERT_RETRIES, lane="mail")


def by_hand(what, sess, todo, then=None):
    """Something only the owner can settle. They hear about it once per sale, also across restarts. Names the sale
    the way the Square Dashboard shows it. then: what to do once they have the email."""
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(sess.get("created") or time.time()))
    site = site_host(sess.get("website") or "") or "unknown website"
    sum_ = mailer.money(sess.get("amount")) or "amount unknown"
    if sess.get("currency", "USD") != "USD":
        sum_ = sum_.lstrip("$") + " " + sess["currency"]
    lines = ("", f"Website: {site}", f"Paid: {when}, {sum_}", "",
             todo, "You can find the payment by its date and amount in your Square Dashboard.")

    def tell():
        if not mailer.alert(what, *lines, about=sess.get("order_id") or site + when, once=True) and mailer.owner():
            return False
        _remember(_handed, sess.get("order_id"))
        if then:
            then()
        return True
    return jobs.later(f"hand:{what}|{sess.get('order_id')}", tell, ALERT_RETRIES, lane="store")


BY_HAND = {                     # what the sweep finds and can't do anything for (see square_api.unfinished_orders)
    "closed": ("a buyer is still owed something, but you closed their order",
               "They paid, and neither a report nor a refund reached them, as far as Square shows. The order is closed in "
               "Square, so we leave it alone from here on. If you haven't settled it with them, refund the payment."),
    "late": ("someone paid a month ago and never got a report",
             "Their report link has expired by now. Refund the payment."),
    "short": ("money came in for an order, but not its full price",
              "So they get no report. Look at the order in Square: refund what they paid, or settle it with them."),
    "twice": ("someone paid more than the price",
              "Square shows several payments on this order. They get their report. Refund what they paid too much."),
}


def _stop_renewal(sess):
    """Before refunding a monitoring order: cancel its subscription, so no later month is charged.
    True when we cancelled it now, False when it already was; else the (status, payload) that
    refuses the refund."""
    no = (503, {"ok": False, "error": "We couldn't stop the monthly renewal just now, so nothing was refunded "
                                     "yet. Try again in a minute."})
    try:
        sub = pay.subscription_for_order(sess)
        if not sub or not sub.get("id"):     # none, or two that fit: trying again won't settle it
            by_hand("a monthly plan has to be cancelled and refunded by hand", sess,
                    "The buyer asked for a refund, but we can't tell which subscription is theirs.")
            return 409, {"ok": False, "error": "We couldn't match this payment to its monthly plan, so nothing was refunded "
                                              "yet. Write to us and we'll cancel the plan and refund you by hand."}
        if sub.get("canceled_date") or str(sub.get("status") or "").upper() in ("CANCELED", "DEACTIVATED"):
            return False
        pay.cancel_subscription(sub["id"], pinned=sub["id"])
        return True
    except Exception as e:
        sys.stderr.write(f"refund held: renewal not cancelled ({type(e).__name__})\n")
        return no


def _forget(sid):
    with _lock:
        _reports.pop(sid, None)
        _pdfs.pop(sid, None)
        _fatal.pop(sid, None)
        _finished.pop(sid, None)
        _misses.pop(sid, None)


def site_key(raw):
    """The site a check is for, as the runner will see it (for per-site limits)."""
    try:
        return (urlparse(runner_normalize(raw)).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def runner_normalize(raw):
    import runner
    return runner.normalize_url(raw)


def clean_address(raw):
    """The website as we will check it, or a ValueError whose text is for the visitor. Square keeps 255 characters
    of it on the order: a longer one would come back cut, as another address."""
    raw = str(raw or "").strip()
    url = runner_normalize(raw) if len(raw) <= 300 else ""
    if not 0 < len(url) <= pay.META_VALUE_MAX:
        raise ValueError("That web address is too long for us. Enter a shorter one, like the first page of the website: example.com")
    return url


EMAILS_OFF_MSG = ("We can't email report links just now. Write to our support address from the email address you "
                  "paid with, and we'll send your link there.")

_find_queue = queue.Queue(maxsize=FIND_QUEUE)
_find_thread = None


def find_reports(email, website):
    """A report link opens the report and can cancel a subscription, so it only ever goes to the
    inbox that paid. The answer is the same, and as fast, whether or not anything was found."""
    if not mailer.valid_address(email):
        return 400, {"ok": False, "error": "Enter the email address you paid with."}
    want = site_key(website)
    if not want:
        return 400, {"ok": False, "error": "Enter the website you bought the checkup for."}
    if not mailer.works():
        return 503, {"ok": False, "emails_off": True, "error": EMAILS_OFF_MSG}
    if not allow("find-pair", email + "|" + want):
        return 429, {"ok": False, "error": "Too many lookups. Try again in an hour."}
    try:
        _find_queue.put_nowait((email, want))
    except queue.Full:                         # full for everyone, whoever they ask about
        return 503, {"ok": False, "error": "Many people are asking just now. Try again in a few minutes."}
    _start_find_worker()
    return 200, {"ok": True, "emailed": True}


def _start_find_worker():
    """One worker: a flood of lookups can't start hundreds of threads that all ask Square."""
    global _find_thread
    with _lock:
        if _find_thread is None or not _find_thread.is_alive():
            _find_thread = threading.Thread(target=_find_work, daemon=True, name="apex-find")
            _find_thread.start()


def _find_work():
    while True:
        email, want = _find_queue.get()
        end = time.monotonic() + FIND_SLOT_S
        try:
            _email_links(email, want)
        finally:
            # how fast the queue moves must not say whether someone is a customer
            time.sleep(max(0.0, end - time.monotonic()))
            _find_queue.task_done()


def _email_links(email, want):
    """Find this address's purchases for that site and email the links (never raises)."""
    pair = email + "|" + want
    if blocked("find-mail", pair) or blocked("find-mail-day", email) or blocked("find-mail-all", "*"):
        return
    try:
        found = list(pay.find_orders(email))
        more = getattr(pay, "find_monitor_orders", None)
        if more is not None:
            try:
                found += list(more(email))           # monitoring orders: no 30-day limit
            except (pay.PaymentError, pay.SquareUnavailable):
                pass
        seen, hits = set(), []
        for f in sorted(found, key=lambda x: -(x.get("created") or 0)):
            if f.get("order_id") in seen or site_key(f.get("website") or "") != want:
                continue
            seen.add(f["order_id"])
            hits.append({"order_id": f["order_id"], "site": want, "created": f.get("created")})
        if hits and mailer.send("find_links", email, items=hits[:mailer.FIND_MAX]) is not False:
            for kind, key in (("find-mail", pair), ("find-mail-day", email), ("find-mail-all", "*")):
                allow(kind, key)               # only an email that went out counts
    except Exception as e:
        sys.stderr.write(f"find email skipped: {type(e).__name__}\n")


def selling():
    """The owner's stop button: whatever they type there that isn't "on" was meant to stop."""
    return os.environ.get("SELLING", "on").strip().lower() == "on"


def missing_settings():
    """What real sales still need from the settings, each in a sentence. (Whether the mail server, the storage and
    Square really work is looked at separately.)"""
    out = [pay.webhook_problem(), "" if mailer.owner() else "ALERT_EMAIL is not set, or isn't one bare email address",
           vault.problem()]
    if not visitors_known():
        out.append("TRUSTED_PROXY_HOPS is not set (or isn't a whole number from one up), so anybody can fake their address and "
                   "the limits per visitor stop nobody: measure it (LAUNCH.md, step 3)")
    return [x for x in out if x]


def can_sell(plan):
    """Real money is only taken while a buyer who closes the tab still gets what they paid for:
    Square's payment notice starts the report, and our email brings the link. So with production
    Square both must work, not just be switched on, the finished report must be saved where a
    restart can't lose it, the owner's own address must be set, to hear about trouble, and nobody may be
    able to make up their address, or one computer could use up the checkouts of everyone.
    Practice mode (Square sandbox) needs neither, except for Monthly Monitoring, whose buyers must
    always get the terms and cancel link."""
    if not selling():
        return False
    if pay.env_name() == "production":
        return not missing_settings() and mailer.works() and vault.works()
    return plan != "monitor" or mailer.works()


def plans_on_sale():
    """Square's plans, each on sale only when can_sell() says so."""
    plans = pay.public_plans()
    for p in plans:
        if not can_sell(p.get("id")):
            p["available"] = False
    return plans


def start_checkout(raw_url, plan="checkup", ip="-"):
    """Normalize the website first, so a buyer only ever pays for an address we can check."""
    if not PLAN_RE.match(plan or "") or plan not in PLAN_MODE:
        return 400, {"ok": False, "error": "That plan isn't available."}
    if not can_sell(plan):
        if plan == "monitor":
            return 400, {"ok": False, "error": "That plan isn't available."}
        return 503, {"ok": False, "error": "Checkout isn't switched on yet."}
    try:
        url = clean_address(raw_url)
    except ValueError as e:
        return 400, {"ok": False, "error": str(e)}
    with _lock:
        seen = _uncheckable.get(site_key(url), 0.0)
    if time.time() - seen < UNCHECKABLE_S:       # don't sell what we already know we can't deliver
        return 400, {"ok": False, "error": "We can't give this website a fair check, so we won't sell you a report for it. "
                                          "The free check shows why."}
    origin = os.environ.get("SITE_ORIGIN", "").rstrip("/")
    if not origin:
        return 503, {"ok": False, "error": "Checkout isn't switched on yet."}
    # only a checkout we are about to ask Square for counts: a mistyped address costs nobody anything
    if not allow("checkout-ip", ip):
        return 429, {"ok": False, "error": "Too many checkouts started. Try again in an hour."}
    if not allow("checkout-all", "*"):
        tell_owner("someone may be flooding your checkout", "",
                   f"More than {LIMITS['checkout-all'][0]} checkouts were opened within a minute, so for a moment new buyers "
                   "are asked to try again. If this keeps coming and your sales don't, see RUNBOOK.md, \"A flood\".")
        return 503, {"ok": False, "error": "Many people are buying just now. Try again in a minute."}
    # "checkup" is create_checkout's default plan, so it is not passed (keeps older square_api working)
    kw = {} if plan == "checkup" else {"plan": plan}
    try:
        link, order_id = pay.create_checkout(url, origin + "/report.html", **kw)
    except pay.PaymentError:
        return 400, {"ok": False, "error": "That plan isn't available."}
    except pay.SquareUnavailable:
        return 503, {"ok": False, "error": "We couldn't open the checkout just now. Try again in a minute."}
    bump("checkouts_started")
    _remember(_orders_met, order_id)
    return 200, {"ok": True, "checkout_url": link, "order_id": order_id}


def site_host(website):
    try:
        return (urlparse(website).hostname or "").lower()
    except ValueError:
        return ""


def public_subscription(sub):
    if not sub:
        return None
    keep = ("status", "start_date", "charged_through_date", "canceled_date")
    return {k: sub.get(k) for k in keep}


def dashboard(sid):
    try:
        sess = get_order(sid)
        plan = plan_of(sess)
        refunded = bool(sess.get("refunded"))
        # a refunded monitoring order still shows its subscription and can be cancelled: never a dead end
        if refunded and plan != "monitor":
            return 402, {"ok": False, "error": "This payment was refunded, so this link no longer works."}
        sub = pay.subscription_for_order(sess) if plan == "monitor" else None
    except pay.PaymentError as e:
        return 402, {"ok": False, "error": str(e)}
    except pay.SquareUnavailable:
        return 503, {"ok": False, "error": "We couldn't reach the payment system. Try again in a minute."}
    history, changes = [], None
    st = data()
    if st is not None:
        try:
            history, changes = st.history(sid), st.latest_changes(sid)
        except Exception as e:
            sys.stderr.write(f"could not read scan history: {type(e).__name__}\n")
    return 200, {"ok": True, "site": site_host(sess["website"]), "plan": plan, "refunded": refunded,
                 "report_path": None if refunded else "report.html?order_id=" + sid,
                 "subscription": public_subscription(sub), "history": history, "latest_changes": changes}


def cancel(sid):
    if not allow("cancel-session", sid):
        return 429, {"ok": False, "error": "Too many attempts. Try again in an hour."}
    try:
        sess = get_order(sid)
        if plan_of(sess) != "monitor":
            return 409, {"ok": False, "error": "This purchase isn't a monitoring plan, so there is nothing to cancel."}
        sub = pay.subscription_for_order(sess)
        if not sub or not sub.get("id"):
            return 404, {"ok": False, "error": "We couldn't match this purchase to its monthly plan. Write to us and "
                                              "we'll cancel it for you."}
        if sub.get("canceled_date") or str(sub.get("status") or "").upper() in ("CANCELED", "DEACTIVATED"):
            return 200, {"ok": True, "status": sub.get("status") or "CANCELED",
                         "ends": sub.get("canceled_date") or sub.get("charged_through_date")}
        out = pay.cancel_subscription(sub["id"], pinned=sub["id"])
    except pay.PaymentError as e:
        return 402, {"ok": False, "error": str(e)}
    except pay.SquareUnavailable:
        return 503, {"ok": False, "error": "We couldn't reach the payment system. Try again in a minute."}
    return 200, {"ok": True, "status": out.get("status"), "ends": out.get("ends")}


def admin_token():
    t = os.environ.get("ADMIN_TOKEN", "")
    return t if len(t) >= ADMIN_MIN_LEN else None


def admin_check(auth_header, ip):
    """None when allowed, else (status, payload). Admin is off unless ADMIN_TOKEN is long enough."""
    token = admin_token()
    if token is None:
        return 404, {"ok": False, "error": "not found"}
    if blocked("admin-fail", ip):
        return 429, {"ok": False, "error": "Too many attempts. Try again later."}
    given = auth_header or ""
    given = given[7:].strip() if given[:7].lower() == "bearer " else ""
    if given and hmac.compare_digest(given.encode(), token.encode()):
        return None
    allow("admin-fail", ip)               # count the failure
    return 401, {"ok": False, "error": "unauthorized"}


def monitoring_state():
    st = data()
    last = None
    if st is not None:
        try:
            last = st.last_run()
        except Exception:
            last = None
    return {"running": monitor.is_running(), "last_run": last}


def admin_summary(days_raw, with_sales=True):
    try:
        days = max(1, min(int(days_raw or 30), 365))
    except ValueError:
        days = 30
    with _lock:
        counters = dict(_counters, since=STARTED)
    out = {"ok": True, "counters": counters, "monitoring": monitoring_state(), "notes": _side_notes(pay.env_name() == "production")}
    if with_sales:
        try:
            out["sales"] = pay.sales_summary(days=days)
        except (pay.SquareUnavailable, pay.PaymentError):
            out["sales"] = None
            out["sales_error"] = "We couldn't reach Square just now."
    return 200, out


def _monitor_result(sid, res):
    """A monitoring re-check finished: the report link now shows the new report. That is a
    delivery like any other, so it is recorded first. False: this order gets no report (refunded,
    or a refund was started), or we couldn't tell, so nothing is emailed either."""
    with order_lock(sid, timeout=30) as mine:
        if not mine or _is_refunded(sid):
            return False
        try:
            sess = pay.get_paid_order(sid)
            if sess.get("refunded") or sess.get("refund_started"):
                return False
            if not sess.get("delivered") and pay.claim_delivery(sess) == "taken":
                return False
        except (pay.PaymentError, pay.SquareUnavailable):
            return False
        res = _save(sid, res, "monitor", replace=True)
        _cache_put(_reports, sid, {"at": time.time(), "checked": time.time(), "result": res, "plan": "monitor"})
        with _lock:
            _pdfs.pop(sid, None)
            _finished.pop(sid, None)
            _fatal.pop(sid, None)
        return True


def start_monitoring():
    if monitor.start_in_background(background_run_checkup, store=data(), on_result=_monitor_result, on_failed=vault.keep):
        return 202, {"ok": True, "started": True}
    return 409, {"ok": False, "error": "A monitoring run is already going."}


def monitor_terms():
    """{"first_cents", "cents"} of Monthly Monitoring, for the renewal terms in the email."""
    try:
        info = pay.plan_info("monitor") or {}
    except Exception:
        info = {}
    cents = info.get("cents")
    return {"first_cents": info.get("first_cents") or cents, "cents": cents}


_sending = set()                # emails being sent right now (order ids and trouble keys)
_unsure = OrderedDict()         # email key -> how often we never heard whether it was accepted


@contextmanager
def _one_sender(key):
    """Yields False while another thread is sending this same email."""
    with _lock:
        mine = key not in _sending
        if mine:
            _sending.add(key)
    try:
        yield mine
    finally:
        if mine:
            with _lock:
                _sending.discard(key)


def _went_out(key, answer):
    """Did this email go out? When the mail server took it but never answered, a second try is
    worth a possible double; a third isn't."""
    if answer is not None:
        return bool(answer)
    with _lock:
        _unsure[key] = _unsure.get(key, 0) + 1
        while len(_unsure) > 1000:
            _unsure.popitem(last=False)
        return _unsure[key] >= 2


def _mark_on_order(sess, flag):
    """The durable note that this buyer was mailed. Tried again until Square has it, because
    after a restart it is the only thing that stops a second email."""
    _settled(sess["order_id"])
    def mark():
        return pay.mark_mailed(sess, flag)
    if not mark():
        jobs.later("mark:%s:%s" % (flag, sess["order_id"]), mark, MARK_RETRIES)


def send_report_ready(order_id, left=False):
    """Email the buyer that the report is ready, once per order, even across a wiped disk
    (the order's mailed flag in Square is the durable mark). Never raises.
    True: sent now. False: nothing to send. None: it should go out but couldn't, so try again.
    left: this is the sweep asking, long after the sale, so the buyer isn't about to open it."""
    if not mailer.enabled():
        return False
    key = "report_ready:" + order_id
    with _one_sender(key) as mine:
        if not mine:
            return False
        if _emailed(order_id):
            return False
        try:
            sess = pay.get_paid_order(order_id)
            if sess.get("ready_mailed"):
                _remember(_ready_sent, order_id)
                return False
            if sess.get("refund_started"):                # may still be turned down: not settled
                return False
            if sess.get("refunded"):
                return False
            to = (sess.get("buyer_email") or "").strip()
            if not mailer.valid_address(to) or _refuses(to):
                _cannot_write(sess, left, refused=bool(to))
                return False
            if not mailer.works():
                return None
            claim = pay.claim_mail(sess)
            if claim == "busy":                           # another server is sending it: look again, in case it dies
                return None
            if claim == "sent" or (claim == "closed" and vault.noted("mailed", order_id)):
                _remember(_ready_sent, order_id)
                return False
            plan = plan_of(sess)
            ok = _went_out(key, mailer.send(
                "report_ready", to, order_id=order_id, site=site_host(sess["website"]), plan=plan,
                terms=monitor_terms() if plan == "monitor" else None))
            if not ok:
                if not _refuses(to):
                    return None
                _cannot_write(sess, left, refused=True)
                return False
            _remember(_ready_sent, order_id)
            _note_sent(key)
            _mark_on_order(sess, "ready")
            if claim == "closed":
                vault.note("mailed", order_id)
            return True
        except pay.PaymentError:
            return False
        except Exception as e:
            sys.stderr.write(f"report email skipped: {type(e).__name__}\n")
            return None


NO_ADDRESS_S = 3600             # a buyer without an email address has this long to open the report
REFUSED_MAX = 3                 # after this many plain refusals we stop writing to an address
REFUSES = "Their mail server refused our emails three times (a mistyped address, most likely)."


def _refuses(to):
    """This address clearly doesn't take our emails, while everyone else's does."""
    return mailer.refused(to) >= REFUSED_MAX and mailer.works()


def _cannot_write(sess, left, refused=False):
    """No email can reach this buyer: Square has no address for them (it happens with some ways to pay), or theirs
    refuses us. Someone who opened the report has what they paid for. About someone who hasn't after an
    hour, the owner hears once. Either way it's settled then, and the order says so."""
    sid = sess["order_id"]

    def settled():
        _remember(_ready_sent, sid)
        if not sess.get("none_mailed"):
            _mark_on_order(sess, "none")
    if sess.get("none_mailed"):
        return settled()
    if sess.get("delivered"):
        if vault.kind() == "off" or vault.load(sid):
            return settled()
        if _cached(sid) is None:             # handed over, as far as Square knows, but was it ever seen? Nobody has a copy
            by_hand(NOWHERE, sess,
                    "Our records say that their report was handed over, but no copy of it was saved, and no email reaches them"
                    + (f". {REFUSES}" if refused else " (they left no address).") +
                    " If you can't reach them another way (Square may show a phone number), refund them.", then=settled)
        return                               # (else it is about to be saved: the sweep looks again)
    if not refused and (not left or time.time() - (sess.get("created") or 0) < NO_ADDRESS_S):
        return
    by_hand("a buyer's mail server refuses our emails, and they haven't opened their report" if refused else
            "someone paid, left no email address and never opened their report", sess,
            (f"Their report is ready, but we can't tell them. {REFUSES} " if refused else
             "Their report is ready, but we can't tell them. ") + "If Square shows a phone number with the payment, tell them "
            "to open our site's report page on the device they paid with, or refund them.", then=settled)


def _note_sent(key):
    st = data()
    if st is not None:
        try:
            st.claim_email(key)
        except Exception as e:
            sys.stderr.write(f"could not note an email: {type(e).__name__}\n")


def chase_ready_mail(order_id):
    """The buyer has (or can have) the report but not the email with its link: keep trying."""
    if mailer.enabled() and not _emailed(order_id):
        jobs.later("ready:" + order_id, lambda: send_report_ready(order_id) is not None, READY_RETRIES, lane="mail")


def send_check_trouble(order_id):
    """Paid, but we couldn't build the report: tell the buyer where to try again or get their money
    back. Once per order. True when it's settled, False when it's worth another try."""
    key = "check_trouble:" + order_id
    with _one_sender(key) as mine:
        if not mine or _emailed(order_id) or _emailed(order_id, key):
            return True
        try:
            sess = pay.get_paid_order(order_id)
            if (sess.get("refunded") or sess.get("refund_started") or sess.get("delivered") or sess.get("ready_mailed")
                    or sess.get("trouble_mailed") or _saved(order_id) is not None):
                return True
            what, to = "someone paid and has no report yet", (sess.get("buyer_email") or "").strip()
            def settled():
                _mark_on_order(sess, "none")

            if not mailer.valid_address(to) or _refuses(to):
                if not sess.get("none_mailed"):
                    by_hand(what, sess, "We couldn't check their website, and " + ("no email reaches them. " + REFUSES if to else
                            "they left no email address.") + " If they don't refund themselves on the report page, refund them.",
                            then=settled)
                return True
            if not mailer.works():
                return False
            claim = pay.claim_mail(sess)
            if claim == "busy":
                return False
            if claim == "sent" or (claim == "closed" and vault.noted("mailed", order_id)):
                return True
            plan = plan_of(sess)
            if not _went_out(key, mailer.send("check_trouble", to, order_id=order_id, site=site_host(sess["website"]), plan=plan,
                                              terms=monitor_terms() if plan == "monitor" else None)):
                if mailer.refused(to):       # don't wait hours for the next check to find out that it stays a no
                    jobs.later("trouble:" + order_id, lambda: send_check_trouble(order_id), TROUBLE_RETRIES, lane="mail")
                return False
            _remember(_ready_sent, key)
            _note_sent(key)
            _mark_on_order(sess, "trouble")
            if claim == "closed":
                vault.note("mailed", order_id)
            by_hand(what, sess, "We couldn't check their website. They got an email with a link to try again or refund themselves.")
            return True
        except pay.PaymentError:
            return True
        except Exception as e:
            sys.stderr.write(f"trouble email skipped: {type(e).__name__}\n")
            return False


def prewarm(order_id, background=False):
    """A payment completed: build the report now, so it's ready when the buyer lands,
    then email the buyer once that it is ready. It isn't handed over yet: only the buyer
    opening it counts as delivered. A payment that isn't an Apex order (a shop sale, a
    renewal invoice) stops at the payment check and is remembered for a while, so Square's
    repeated events don't ask Square again and again. background: see _build. False: no report yet,
    try again later; "checked": the same, and we really tried their website."""
    try:
        with order_lock(order_id, timeout=REPORT_WAIT_S) as mine:
            if not mine:
                return False
            sess, refusal = _payment(order_id)
            if refusal:
                return refusal[0] != 503 and not refusal[1].get("unpaid")
            if _cached(order_id) is None and _built(order_id) is None and not sess.get("delivered"):
                try:
                    res = _saved(order_id)
                except vault.VaultDown:
                    res = None               # nobody has seen a report yet, so a new one changes nothing
                if res is not None:
                    _follow_up(order_id, sess, res)
                else:
                    if not allow("prewarm", order_id):
                        return False
                    _, refusal = _build(order_id, sess, "prewarm", background)
                    if refusal:
                        return "checked" if refusal[0] == 422 else False
        if send_report_ready(order_id, left=background) is None:
            chase_ready_mail(order_id)
        return True
    except Exception as e:  # a background run must never take the server down
        sys.stderr.write(f"prewarm failed: {type(e).__name__}\n")
        return False


def start_prewarm(order_id, background=False):
    """In the background, with new tries. When the third try fails too, and we really tried
    their website, the buyer gets an email, because someone who closed the tab after paying would otherwise never
    hear from us. While the reason is on our side (Square, our mail or the checker is busy or
    down) we go on trying instead. Square sends several notices per payment: one round at a time
    per order. background: nobody may be waiting for it (see _build)."""
    with _lock:
        if order_id in _prewarming:
            return
        _prewarming.add(order_id)
    _start_round(order_id, 0, 0, background)


def _start_round(order_id, tries, checked, background):
    try:
        threading.Thread(target=_prewarm_round, args=(order_id, tries, checked, background), daemon=True).start()
    except RuntimeError:                       # no more threads just now: Square's next notice starts over
        with _lock:
            _prewarming.discard(order_id)
        raise


def _prewarm_round(order_id, tries, checked, background):
    going_on = False
    try:
        got = prewarm(order_id, background)
        if got is True:
            return
        checked += got == "checked"
        last = tries >= len(PREWARM_DELAYS)
        if ((checked and tries >= PREWARM_TELL) or last) and send_check_trouble(order_id):
            return
        if not last:
            going_on = jobs.later(f"prewarm:{order_id}:{tries}",
                                  lambda: _start_round(order_id, tries + 1, checked, background) or True, [PREWARM_DELAYS[tries]])
    finally:
        if not going_on:
            with _lock:
                _prewarming.discard(order_id)


# ------------------------------------------------- the sweep: nobody who paid is forgotten

SWEEP_EVERY_S = 1800
SWEEP_SOON_S = 300              # when someone is owed something, or it was too early to tell
SWEEP_AGAIN_S = 1500            # an order that was just taken up gets this long before its next turn
SWEEP_MAX = 20                  # orders taken up per sweep
REFUNDS_EVERY_S = 86400         # how often the sweep looks further back, for refunds that never got through
_sweep_lock = threading.Lock()
_sweep = {"next": 0.0, "tried": 0.0, "purged": 0.0, "refunds": 0.0, "subscribers": False, "partial": False, "read": 0.0}
_owed = {}                      # order_id -> its row (see square_api.unfinished_orders): what we know is still to do
_taken_up = {}                  # order_id -> time a sweep last took it up
_done = OrderedDict()           # order_id -> time it was settled (a sweep may have read it just before that)


def _settled(sid):
    """This buyer has their report, their email or their money."""
    _remember(_done, sid)
    with _lock:
        _owed.pop(sid, None)


def sweep():
    """Ask Square who paid and is still owed a report, an email or a refund, and take care of each.
    Retries live in memory, so this is what survives a restart, a wiped disk or a sleeping server.
    Returns the counts, or None when Square can't be reached or a sweep is already going."""
    if not _sweep_lock.acquire(blocking=False):
        return None
    try:
        now = _sweep["tried"] = time.time()
        far, info = now - _sweep["refunds"] > REFUNDS_EVERY_S, {}
        rows = {x["order_id"]: x for x in pay.unfinished_orders(days=pay.REFUND_DAYS if far else pay.OWED_DAYS, info=info)}
        for sid in info["paid"]:
            _remember(_orders_paid, sid, PAID_KEEP)
        _saw_sales(info["sales"])
        with _lock:
            if far:
                _sweep["refunds"] = now
            else:                            # this time we didn't look as far back as these
                rows.update({k: x for k, x in _owed.items() if now - x["created"] > pay.OWED_DAYS * 86400})
            rows = {k: x for k, x in rows.items() if _done.get(k, 0) < now}
            _owed.clear()
            _owed.update(rows)
            for k in [k for k in _taken_up if k not in rows]:
                del _taken_up[k]
        counts = {"owed": len(rows), "report": 0, "email": 0, "refund": 0}
        # whoever hasn't had a turn first, the newest of them first: twenty orders nothing helps can't keep the rest waiting
        turn = [x for x in rows.values() if now - _taken_up.get(x["order_id"], 0) > SWEEP_AGAIN_S]
        turn = sorted(turn, key=lambda x: (_taken_up.get(x["order_id"], 0), -x["created"]))[:SWEEP_MAX]
        for row in sorted(turn, key=lambda x: ("report", "email", "refund").index(x["kind"])):     # what may take minutes last
            counts[row["kind"]] += 1
            _taken_up[row["order_id"]] = now
            try:
                _take_up(row)
            except Exception as e:           # one order must never cost the others their turn
                sys.stderr.write(f"sweep: one order failed ({type(e).__name__})\n")
        for row in info["hand"]:
            by_hand(BY_HAND[row["why"]][0], row, BY_HAND[row["why"]][1])
        soon = min(now + SWEEP_SOON_S, max(now + 60, info["again"] or now + SWEEP_SOON_S))
        _sweep["next"] = soon if rows or info["again"] else now + SWEEP_EVERY_S
        _sweep["partial"], _sweep["read"] = info["truncated"], now
        if info["truncated"]:
            tell_owner("we can't see all your payments", "", "Square lists more payments than the server can read at once, so "
                       "someone who paid may be waiting without us knowing. Give this shop a Square location of its own.", once=True)
        if now - _sweep["purged"] > 86400:
            _sweep["purged"] = now
            jobs.later("purge", lambda: vault.purge() >= 0, SAVE_RETRIES[:2], lane="store")
        if rows:
            sys.stderr.write("sweep: " + " ".join(f"{k}={v}" for k, v in counts.items()) + "\n")
        if not _sweep["subscribers"]:        # their reports stay open for years, longer than the sweep looks back
            for sid in pay.subscriber_orders():
                _remember(_orders_paid, sid, PAID_KEEP)
            _sweep["subscribers"] = True
        return counts
    except (pay.SquareUnavailable, pay.PaymentError):
        sys.stderr.write("sweep: could not ask Square\n")
        return None
    except Exception as e:
        sys.stderr.write(f"sweep failed: {type(e).__name__}\n")
        return None
    finally:
        _sweep_lock.release()


def _take_up(row):
    sid = row["order_id"]
    if row["kind"] == "refund":
        if not finish_refund(sid):
            _taken_up.pop(sid, None)         # Square didn't answer: the next sweep tries again
    elif row["kind"] == "email":
        if send_report_ready(sid, left=True) is None:
            chase_ready_mail(sid)
    else:
        start_prewarm(sid, background=True)


def maybe_sweep():
    """Start a sweep in the background when one is due (at most one try a minute)."""
    now = time.time()
    if now < _sweep["next"] or now - _sweep["tried"] < 60 or not pay.configured():
        return
    _sweep["tried"] = now
    try:
        threading.Thread(target=sweep, daemon=True).start()
    except RuntimeError:
        pass


def _keep_sweeping(stop=threading.Event()):
    """The server's own clock: people are taken care of also when nobody visits."""
    while not stop.wait(5):
        for due in (maybe_sweep, maybe_look):
            try:
                due()
            except Exception as e:
                sys.stderr.write(f"the server's clock: {type(e).__name__}\n")


# ------------------------------------------------- is everything a buyer needs working?

CHECK_KEEP_S = {"payments": 120, "notices": 0, "emails": 60, "storage": 60, "checker": 1500, "pdf": 6 * 3600}
OWED_TOO_LONG_S = 2 * 3600      # someone paid this long ago and still has nothing
_status = {}                    # part -> {"ok", "at"}
_status_lock = threading.Lock()
_last_status = None


def _checker_works():
    """A real free check of our own website: the runner, the network and the site, end to end."""
    own = os.environ.get("SITE_ORIGIN", "").strip()
    if not own:
        return False
    res = run_checkup("light", own)
    if res.get("busy"):
        return None                          # busy with real work: that's no fault
    return bool(res.get("ok"))


def _pdf_works():
    try:
        return render_pdf("# Test report\n\n" + "A line of text for the test.\n\n" * 40) is not None
    except (OSError, subprocess.SubprocessError):
        return False


_notices = {"last": 0.0, "bad": 0.0, "read": False}     # when a good payment notice from Square came last (kept in the storage too, because a
                                         # free server is started anew many times a day); one with a wrong signature about a paid order
_sales = {}                              # order_id -> when it was paid: the newest few
NOTICE_LATE_S = 900                      # Square's notice about a sale should be here by then (it tries again when we don't answer)
NOTICE_SAVE = (20, 60, 600)


def _saw_sales(found):
    with _lock:
        newest = heapq.nlargest(50, {**_sales, **found}.items(), key=lambda x: x[1])
        _sales.clear()
        _sales.update(newest)


def _save_notice():
    jobs.later("notice", lambda: vault.note("notice", "last", str(int(_notices["last"]))) or True, NOTICE_SAVE, lane="store")


def _notices_problem():
    """Why we think that Square's payment notices don't get through, or "". Only sales that Square itself showed us
    count: a real one that no good notice followed, or a notice about a paid order that is signed with another
    key than ours. Anybody can send us a false notice, and open a checkout to name in it, but to turn this
    red they would have to buy something."""
    if not pay.webhook_ready():
        return ""                            # practice mode without them; with real money "settings" says it
    if not _notices["read"]:
        try:
            known = vault.noted("notice", "last")
        except vault.VaultDown:
            return ""                        # can't tell just now
        _notices["read"] = True
        if known.isdecimal():
            _notices["last"] = max(_notices["last"], float(known))
        elif not _notices["last"]:           # a new shop, or a new storage: what was sold before now proves nothing
            _notices["last"] = STARTED
            _save_notice()
    with _lock:
        waited = [t for t in _sales.values() if time.time() - t > NOTICE_LATE_S]
    if _notices["bad"] > _notices["last"]:
        return PART_HELP["notices"]
    if waited and max(waited) - 120 > _notices["last"]:         # (two clocks may differ a little)
        return ("Someone bought something, and Square sent us no payment notice about it. Reports then start late. Look at the "
                "webhook subscription in Square: is it there, switched on, and is its address exactly the one in Render "
                "(SQUARE-KIT.md, step 5)?")
    return ""


PARTS = {"payments": lambda: pay.ping(), "notices": lambda: not _notices_problem(), "emails": lambda: mailer.works(wait=True),
         "storage": lambda: vault.works(wait=True), "checker": _checker_works, "pdf": _pdf_works}


def status():
    """{"ok", "parts": {name: True/False}, "why": {name: a sentence, for each False}, "notes": [...]}: whether
    someone who pays now gets what they pay for. Each part's answer is kept for a while, so asking often costs
    nothing. The server asks itself too (maybe_look), and _keep_book tells the owner what goes wrong and what
    works again; when mail is the broken part, the watching workflow in GitHub is what tells them. Looking can
    take a minute or two, so only one request waits for it; everyone else gets the last answer, or a plain
    "not ok yet" while there is none."""
    global _last_status
    if not _status_lock.acquire(blocking=False):
        return dict(_last_status or {"ok": False, "parts": {}, "why": {}, "notes": ["The first look is still going on. Ask again in a minute."]})
    try:
        real, looks = pay.env_name() == "production", {}
        for name, works in PARTS.items():
            had = _status.get(name) or {"ok": None, "at": 0.0}
            if time.time() - had["at"] >= (CHECK_KEEP_S[name] if had["ok"] else min(60, CHECK_KEEP_S[name])):
                try:
                    ok = works()
                except Exception:
                    ok = False
                if ok is None:
                    ok = had["ok"] is not False
                _status[name] = had = {"ok": bool(ok), "at": time.time()}
            looks[name] = (had["ok"], had["at"])
        if not mailer.enabled() and not real:
            looks["emails"] = (True, time.time())             # practice mode sells without emails (the notes say so)
        with _lock:
            waiting = [k for k, x in _owed.items() if time.time() - x["created"] > OWED_TOO_LONG_S]
            untold = any(k not in _handed for k in waiting)
        quiet = not (real or mailer.enabled())                # (practice without emails)
        looks["owed"] = (quiet or not waiting, time.time())
        problems = missing_settings() + ([] if admin_token() else ["ADMIN_TOKEN is not set, or shorter than it has to be"]) if real else []
        if real and _too_many_hops():
            problems.append("TRUSTED_PROXY_HOPS is higher than the number of entries that requests really carry, so all visitors count as "
                            "one: measure it again (LAUNCH.md, step 3)")
        if real:
            looks["settings"] = (not problems, time.time())
        why = {name: _why(name, problems) for name, (ok, _) in looks.items() if not ok}
        _keep_book(dict(looks, owed=(quiet or not untold, time.time())), why)      # (not about sales that the owner has an email about)
        parts = {name: ok for name, (ok, _) in looks.items()}
        if _sweep["partial"] and not quiet:
            parts["owed"], why["owed"] = False, "Square lists more payments than the server can read at once, so someone may be waiting unseen."
        _last_status = {"ok": all(parts.values()), "parts": parts, "why": why, "notes": _side_notes(real)}
        return dict(_last_status)
    finally:
        _look["next"] = time.time() + _look_again_in()
        _status_lock.release()


def _why(name, problems):
    if name == "settings":
        return ". ".join(problems) + "."
    if name == "emails" and not mailer.enabled():
        return (f"{mailer.bad_setting()} is missing or can't be used" if mailer.backend() != "off" else
                "MAIL_BACKEND is off") + ", so no email goes out and nothing is sold."
    if name == "storage" and vault.problem():
        return vault.problem() + "."
    return (name == "notices" and _notices_problem()) or PART_HELP[name]


def _side_notes(real):
    """What isn't broken, but the owner should know when they look."""
    out = []
    if not real:
        out.append("Practice mode: SQUARE_ENV is sandbox, so nobody can pay with real money.")
        if not mailer.enabled():
            out.append("Buyer emails are off. With real money nothing would be sold.")
    if not selling():
        out.append("SELLING is off: nobody can buy anything.")
    if real and _nobody_watches():
        out.append(NO_WATCHER)
    return out


# ---- the owner's email about it: what broke, and that it works again

LOOK_EVERY_S = 1800             # the server looks at itself this often, while it's awake
LOOK_TROUBLE_S = 300            # ...while something is broken and the owner knows
TWO_LOOKS_S = 60                # one bad look is a hiccup; a second one this much later is trouble
TOLD_A_DAY = 3                  # a part that keeps going up and down is told about this often a day (every email counts at the provider)
_look = {"next": STARTED + 60}
_book = {}                      # part -> {"since": first bad look or 0, "told": bool, "tried": bool, "times": [when we told them]}
_book_read = [False]            # what the server before us had told them is read from the storage once


def _look_again_in():
    now, bad = time.time(), [x for x in _book.values() if x["since"]]
    if any(not x["told"] and now - x["since"] < 600 for x in bad):
        return TWO_LOOKS_S + 5               # is it a hiccup, or trouble?
    return LOOK_TROUBLE_S if bad else LOOK_EVERY_S


def _proven(name, since):
    """A new server starts without bad news about these two: that alone is no good news."""
    return {"notices": _notices["last"] > since, "owed": _sweep["read"] > since}.get(name, True)


def _keep_book(looks, why):
    """The caller holds _status_lock. The book is kept in the storage too: a free server is started anew many times a
    day, and must neither repeat itself each time nor forget the good news."""
    if not _book_read[0]:
        try:
            for name, x in json.loads(vault.noted("trouble", "book") or "{}").items():
                if name in looks and name not in _book:
                    _book[name] = {"since": float(x["since"]), "told": bool(x["told"]), "tried": False, "times": [float(t) for t in x["times"]]}
            _book_read[0] = True
        except vault.VaultDown:
            pass                             # the next look tries again
        except (ValueError, TypeError, KeyError, AttributeError):
            _book_read[0] = True
    for name, (ok, at) in looks.items():
        x = _book.setdefault(name, {"since": 0.0, "told": False, "tried": False, "times": []})
        x["ok"] = ok
        if ok and x["since"] and not _proven(name, x["since"]):
            continue
        if ok:
            if x["told"] or (x["tried"] and x["since"]):
                _tell_part(name, x, True, "")
            else:
                x["since"] = 0.0
        elif not x["since"]:
            x["since"] = at
        elif not x["told"] and at - x["since"] >= TWO_LOOKS_S:
            _tell_part(name, x, False, why[name])


def _tell_part(name, x, good, why):
    since = x["since"]
    bad, fine = PART_NEWS.get(name) or (f"{name} stopped working", f'the trouble with "{name}" is over')
    if not good:
        x["times"] = [t for t in x["times"] if time.time() - t < 86400]
        if len(x["times"]) >= TOLD_A_DAY:
            return
        x["tried"] = True
    span = "%s to %s UTC" % tuple(time.strftime("%Y-%m-%d %H:%M", time.gmtime(t)) for t in (since, time.time()))
    lines = (["", f"The trouble lasted from {span}, as far as we saw. You don't need to do anything."] if good else ["", why] + (
             ["", "It's the third time within a day, so you won't get another email about this one until tomorrow. "
              "Open /health?deep=1 on the API to see how it is."] if len(x["times"]) == TOLD_A_DAY - 1 else []))

    def tell():
        if x["since"] != since or x["ok"] != good:
            return True                      # it changed meanwhile: the next look decides anew
        if not mailer.alert(fine if good else bad, *lines, about=str(int(since))) and mailer.owner():
            return False
        if good:
            x.update(since=0.0, told=False, tried=False)
        else:
            x["told"] = True
            x["times"].append(time.time())
        try:
            vault.note("trouble", "book", json.dumps({n: {k: b[k] for k in ("since", "told", "times")} for n, b in _book.items() if b["told"] or b["times"]}))
        except vault.VaultDown:
            pass
        return True
    jobs.later(f"part:{name}:{good}", tell, ALERT_RETRIES, lane="mail")


def maybe_look():
    """The server's own look at itself, when one is due."""
    if time.time() < _look["next"] or not pay.configured():
        return
    _look["next"] = time.time() + LOOK_EVERY_S
    threading.Thread(target=status, daemon=True, name="apex-look").start()


# ---- is anybody outside looking? Only they can see that the whole server is gone

NO_WATCHER = ("Nobody outside has looked at this server for a day, so nobody would tell you if it were gone. Switch on the workflow "
              "apex-watch in GitHub (LAUNCH.md, step 6).")
WATCH_QUIET_S = 86400
_watch = {"seen": 0.0, "told": False, "saved": 0.0}         # seen: when a watcher last asked; 0: not read from the storage yet


def _read_watch():
    if not _watch["seen"]:
        try:
            d = json.loads(vault.noted("watch", "last") or "{}")
            _watch.update(seen=float(d.get("seen") or 0), told=bool(d.get("told")), saved=float(d.get("seen") or 0))
        except vault.VaultDown:
            return
        except (ValueError, TypeError, AttributeError):
            pass
        if not _watch["seen"]:               # the first time: their day begins now
            _watch["seen"] = time.time()
            _save_watch()


def _save_watch():
    _watch["saved"] = time.time()
    jobs.later("watch", lambda: vault.note("watch", "last", json.dumps({k: _watch[k] for k in ("seen", "told")})) or True, (0, 60), lane="store")


def watcher_came():
    _read_watch()
    was_told, _watch["seen"], _watch["told"] = _watch["told"], time.time(), False
    if was_told or time.time() - _watch["saved"] > WATCH_QUIET_S / 6:
        _save_watch()


def _nobody_watches():
    _read_watch()
    if not _watch["seen"] or time.time() - _watch["seen"] < WATCH_QUIET_S:
        return False
    if not _watch["told"]:
        def tell():
            if _watch["told"] or not mailer.alert("nobody is watching your checkup from outside", "", NO_WATCHER):
                return _watch["told"]
            _watch["told"] = True
            _save_watch()
            return True
        jobs.later("no-watcher", tell, ALERT_RETRIES, lane="mail")
    return True


PART_NEWS = {                   # for the parts that "stopped working" doesn't fit
    "owed": ("someone who paid is still waiting", "everyone who paid has been taken care of"),
    "settings": ("a setting that real sales need is missing", "the settings are complete"),
}
PART_HELP = {
    "owed": "Someone paid more than two hours ago and has neither a report, an email nor a refund. The server keeps trying. Look at "
            "the other parts first; if they are all fine, find the payment in Square and refund it there (RUNBOOK.md).",
    "notices": "Square's payment notices are signed with another key than ours, so we don't trust them, and reports start late. "
               "Copy the signature key and the exact address from Square's webhook page into Render again (SQUARE-KIT.md, step 5).",
    "payments": "Square doesn't answer our server with your token. Nobody can buy or open a report until it does. "
                "Check status.squareup.com, then the SQUARE_ settings in Render.",
    "emails": "The mail server doesn't take our emails, so buying is switched off. Check your mail provider, then the "
              "SMTP_ settings in Render.",
    "storage": "Finished reports can't be saved, so buying is switched off. Reports still open, but a restart could "
               "lose the newest ones. Check your storage provider, then the S3_ settings in Render.",
    "checker": "A test check of your own website failed. Open the site yourself; if it loads, look at the API's log in Render.",
    "pdf": "The PDF version of the report can't be made. The report page still works. Look at the API's log in Render.",
}


def _recently_not_ours(oid):
    with _lock:
        t = _not_ours.get(oid)
    return t is not None and time.time() - t < NOT_OURS_S


def event_kind(event):
    f = getattr(pay, "event_kind", None)
    if f is not None:
        return f(event)
    oid = pay.paid_order_id_from_event(event)       # older square_api
    return ("payment_completed", oid) if oid else (None, None)


def handle_webhook(raw, signature):
    if not pay.verify_webhook(raw, signature):
        try:                                 # only one about an order that we know is paid means anything (see _notices_problem)
            oid = pay.paid_order_id_from_event(gate.read_json(raw.decode())) if signature else None
        except (ValueError, AttributeError, TypeError, RecursionError):
            oid = None
        with _lock:
            if oid in _orders_paid:
                _notices["bad"] = time.time()
        return 401, {"ok": False}
    _notices["last"] = time.time()
    _save_notice()
    try:
        event = gate.read_json(raw.decode())
    except Exception:
        return 400, {"ok": False}
    kind, oid = event_kind(event)
    if kind == "payment_completed" and oid and pay.ORDER_RE.match(oid) and not _recently_not_ours(oid):
        _remember(_orders_paid, oid, PAID_KEEP)
        if (_cached(oid) is None and _built(oid) is None) or (mailer.enabled() and not _emailed(oid)):
            start_prewarm(oid)
    if kind == "refund_failed":
        threading.Thread(target=refund_failed_later, args=(oid,), daemon=True).start()
    return 200, {"ok": True}


def _emailed(oid, key=None):
    """This buyer has the report-ready email (or, with a key, that other one), as far as this server knows."""
    with _lock:
        if (key or oid) in _ready_sent:
            return True
    st = data()
    try:
        return st is not None and st.email_sent(key or "report_ready:" + oid)
    except Exception:
        return True


def trusted_hops():
    """TRUSTED_PROXY_HOPS as a whole number of 1 or more, or 0 when it isn't one."""
    raw = (os.environ.get("TRUSTED_PROXY_HOPS") or "").strip()
    return int(raw) if re.fullmatch(r"[0-9]{1,2}", raw, re.A) else 0


def forwarded(handler):
    """Every entry of X-Forwarded-For, in the order it arrived; a header sent twice counts as one."""
    all_of = getattr(handler.headers, "get_all", None)
    got = all_of("X-Forwarded-For") if all_of else [handler.headers.get("X-Forwarded-For")]
    return ",".join(g for g in got or [] if g).split(",") if any(got or []) else []


_hops_seen = deque(maxlen=20)   # did the latest requests carry as many entries as TRUSTED_PROXY_HOPS says?


def note_hops(handler):
    if trusted_hops():
        _hops_seen.append(len(forwarded(handler)) >= trusted_hops())


def _too_many_hops():
    """Through our own proxies nobody can send fewer entries than there are proxies. So when requests carry fewer, the
    setting is too high (or a proxy went away), and every visitor counts as the proxy: one visitor."""
    seen = list(_hops_seen)
    return bool(trusted_hops()) and seen.count(False) * 2 > len(seen)


def visitors_known():
    """Can nobody make up their address? Behind a proxy that takes one of the two settings for it."""
    return os.environ.get("TRUST_PROXY") != "1" or bool(trusted_hops() or os.environ.get("CLIENT_IP_HEADER"))


def client_ip(handler):
    """The visitor's address, always a real one: whatever else a header says is ignored, because
    these become keys we remember. An IPv6 connection owns 2^64 addresses, so it counts by its /64.

    Every proxy adds the address it saw at the RIGHT end of X-Forwarded-For, and a visitor can only make
    up entries to the left of that. So with TRUSTED_PROXY_HOPS=n the n-th entry from the right is the
    one our own outermost proxy wrote, and nobody can fake it."""
    said = [handler.headers.get(os.environ.get("CLIENT_IP_HEADER") or "-") or ""]
    hops = trusted_hops()
    if hops:
        entries = forwarded(handler)
        said.append(entries[-hops] if len(entries) >= hops else "")
    elif os.environ.get("TRUST_PROXY") == "1":
        said.append((handler.headers.get("X-Forwarded-For") or "").split(",", 1)[0])
    for a in said + [handler.client_address[0]]:
        a = a.strip() if len(a) <= 60 else ""
        try:
            ip = ipaddress.ip_address(a.partition("%")[0])
        except ValueError:
            continue
        ip = getattr(ip, "ipv4_mapped", None) or ip
        return str(ip) if ip.version == 4 else str(ipaddress.ip_network((int(ip), 64), strict=False).network_address)
    return "-"


class Handler(gate.Guarded, BaseHTTPRequestHandler):
    server_version = "ApexCheckup/1"
    sys_version = ""

    def log_message(self, fmt, *args):  # path only, never the query (order ids)
        try:
            path = urlparse(getattr(self, "path", "") or "").path[:80]
        except Exception:
            path = "?"
        # a malformed request line can put anything here (an address, an order id): only a real code
        code = str(args[1]) if len(args) > 1 else ""
        code = code if re.fullmatch(r"[1-5][0-9]{2}", code) else ""
        sys.stderr.write("%s %s %s\n" % (getattr(self, "command", None) or "-", path, code))

    def _cors(self):
        origin = os.environ.get("SITE_ORIGIN", "")
        if origin and self.headers.get("Origin") == origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _send(self, code, payload, ctype="application/json", extra=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self._phase("write")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _json_body(self):
        raw = self.read_body(MAX_BODY)
        self._phase("work")
        try:
            d = gate.read_json((raw or b"").decode())
        except (ValueError, RecursionError):
            return None
        return d if isinstance(d, dict) else None

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        origin = os.environ.get("SITE_ORIGIN", "")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        # the owner's admin page sends its token in Authorization; only our own site may
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, Authorization" if origin and self.headers.get("Origin") == origin
                         else "Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._phase("work")
        try:
            p = urlparse(self.path)
        except ValueError:                       # e.g. "//[" is no address at all
            return self._send(400, {"ok": False, "error": "bad request"})
        q = parse_qs(p.query)
        sid = (q.get("order_id") or q.get("orderId") or [""])[0]
        no_order = (400, {"ok": False, "error": "missing payment reference"})
        if p.path.startswith("/api/"):           # (the host's own look at /health comes from inside, past its proxies)
            note_hops(self)
        if p.path in ("/", "/health"):
            maybe_sweep()                    # (the server's own clock does it too)
            if q.get("deep"):
                if q.get("by") == ["watch"]:
                    watcher_came()
                state = status()
                return self._send(200 if state["ok"] else 503, state)
            return self._send(200, {"ok": True, "service": "apex-checkup-api"})
        if p.path == "/api/plans":
            plans = None
            with at_once("plans", PLANS_AT_ONCE) as ok:          # the first ones wait for the mail and storage checks
                if ok:
                    try:
                        plans = plans_on_sale()
                    except (pay.SquareUnavailable, pay.PaymentError):
                        pass
            if plans is None:
                return self._send(503, {"ok": False, "error": "Plans are not available just now."})
            return self._send(200, {"ok": True, "plans": plans})
        if p.path == "/api/dashboard":
            if not pay.ORDER_RE.match(sid):
                return self._send(*no_order)
            return self._send(*about_order(sid, client_ip(self), lambda: dashboard(sid)))
        if p.path == "/api/admin/summary":
            denied = admin_check(self.headers.get("Authorization"), client_ip(self))
            if denied:
                return self._send(*denied, extra={"Vary": "Authorization"})
            if q.get("proxies"):               # how LAUNCH.md measures TRUSTED_PROXY_HOPS; the address is the owner's own
                return self._send(200, {"ok": True, "entries": len(forwarded(self)), "trusted": trusted_hops(), "address": client_ip(self)},
                                  extra={"Vary": "Authorization"})
            code, payload = admin_summary((q.get("days") or ["30"])[0],
                                          with_sales=(q.get("sales") or ["1"])[0] != "0")
            return self._send(code, payload, extra={"Vary": "Authorization"})
        if p.path in ("/api/report", "/api/report.pdf"):
            if not pay.ORDER_RE.match(sid):
                return self._send(*(no_order if p.path.endswith(".pdf") else
                                    (402, {"ok": False, "error": "This link is missing a valid payment reference."})))
            code, payload = about_order(sid, client_ip(self), lambda: paid_result(sid), open_already=_cached(sid) is not None)
            if p.path == "/api/report":
                return self._send(code, payload)
            if code != 200:
                return self._send(code, payload)
            with _lock:
                pdf = _pdfs.get(sid)
                md = ((_reports.get(sid) or {}).get("result") or {}).get("markdown")
            if pdf is None:
                pdf = render_pdf(md) if md else None
                if pdf is None:
                    return self._send(503, {"ok": False, "error": "The PDF couldn't be made just now. Use Print on the report page."})
                _cache_put(_pdfs, sid, pdf)
            fname = re.sub(r"[^a-z0-9.-]+", "-", _reports.get(sid, {}).get("result", {}).get("site", "website"))
            return self._send(200, pdf, "application/pdf",
                              {"Content-Disposition": f'attachment; filename="apex-checkup-{fname}.pdf"'})
        return self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        try:
            p = urlparse(self.path)
        except ValueError:
            return self._send(400, {"ok": False, "error": "bad request"})
        note_hops(self)
        if p.path == "/api/square/webhook":
            raw = self.read_body(65536)
            self._phase("work")
            if not raw:
                return self._send(400, {"ok": False})
            code, payload = handle_webhook(raw,
                                           self.headers.get("x-square-hmacsha256-signature", ""))
            return self._send(code, payload)
        if p.path == "/api/admin/run-monitoring":          # no body needed
            denied = admin_check(self.headers.get("Authorization"), client_ip(self))
            if denied:
                return self._send(*denied, extra={"Vary": "Authorization"})
            code, payload = start_monitoring()
            return self._send(code, payload, extra={"Vary": "Authorization"})
        body = self._json_body()
        if body is None:
            return self._send(400, {"ok": False, "error": "bad request"})
        if p.path == "/api/check":
            url = str(body.get("url") or "")
            try:
                host = site_key(clean_address(url))
            except ValueError as e:              # mistyped: that costs nobody a turn, the visitor included
                return self._send(400, {"ok": False, "error": str(e)})
            if not allow("free-ip", client_ip(self)):
                return self._send(429, {"ok": False, "error": "You've run several free checks this hour. Try again later."})
            if not allow("free-host", host):
                return self._send(429, {"ok": False, "error": "That website was checked several times this hour. Try again later."})
            if not allow("free-all", "*"):
                return self._send(503, {"ok": False, "error": "The free checker is busy. Try again later."})
            res = run_checkup("light", url)
            if res.get("busy"):
                return self._send(503, {"ok": False, "error": res["error"]})
            if res.get("input_error"):
                return self._send(400, {"ok": False, "error": res["error"]})
            if not res.get("ok"):
                return self._send(422, {"ok": False, "error": res.get("error", "We couldn't load that website.")})
            bump("free_checks")
            _cache_put(_uncheckable, host, time.time() if res.get("limited") else 0.0)
            hidden = NOT_SHOWN + ("url", "final_url", "redirects", "requests_made")
            return self._send(200, dict({k: v for k, v in res.items() if k not in hidden}, ok=True))
        if p.path == "/api/find":
            email = str(body.get("email") or "").strip().lower()[:254]
            website = str(body.get("website") or "")[:300]
            if not allow("find-ip", client_ip(self)):
                return self._send(429, {"ok": False, "error": "Too many lookups. Try again in an hour."})
            code, payload = find_reports(email, website)
            return self._send(code, payload)
        if p.path == "/api/checkout":
            code, payload = 503, {"ok": False, "error": "Many people are buying just now. Try again in a minute."}
            with at_once("checkouts", CHECKOUTS_AT_ONCE) as ok:
                if ok:
                    code, payload = start_checkout(str(body.get("url") or ""), str(body.get("plan") or "checkup")[:20],
                                                   client_ip(self))
            return self._send(code, payload)
        if p.path in ("/api/cancel", "/api/refund"):
            sid, do = str(body.get("order_id") or ""), cancel if p.path == "/api/cancel" else do_refund
            if not pay.ORDER_RE.match(sid):
                return self._send(400, {"ok": False, "error": "missing payment reference"})
            return self._send(*about_order(sid, client_ip(self), lambda: do(sid)))
        return self._send(404, {"ok": False, "error": "not found"})


def check_startup():
    if pay.env_name() is None:
        raise SystemExit("refusing to start: SQUARE_ENV must be sandbox or production")
    if os.environ.get("SELFSERVE_TEST_ALLOW_LOOPBACK") == "1" and pay.env_name() == "production":
        raise SystemExit("refusing to start: test loopback mode with production Square")
    real = pay.env_name() == "production"
    for problem in missing_settings() if real else []:
        sys.stderr.write(f"warning: {problem}, so nothing is on sale\n")
    if not real:
        sys.stderr.write("practice mode: SQUARE_ENV is sandbox, so no real money can be taken\n")
        if not pay.webhook_ready():
            sys.stderr.write(f"warning: {pay.webhook_problem()}, so reports start when the buyer lands\n")
    if os.environ.get("ADMIN_TOKEN") and admin_token() is None:
        sys.stderr.write(f"warning: ADMIN_TOKEN is shorter than {ADMIN_MIN_LEN} characters, so admin is off\n")
    if not selling():
        sys.stderr.write("warning: SELLING is not on, so nothing is on sale\n")
    if mailer.backend() != "off" and not mailer.enabled():
        sys.stderr.write(f"warning: MAIL_BACKEND is on, but {mailer.bad_setting()} is missing or can't be used; no email is sent\n")
    if mailer.enabled() and not mailer.owner() and not real:
        sys.stderr.write("warning: ALERT_EMAIL is missing, so nobody hears when something breaks\n")
    if real and not mailer.enabled():
        sys.stderr.write("warning: buyer emails are off, so checkout stays off with production Square "
                         "(a buyer who closes the tab could not get the report back)\n")
    if not real and not vault.chosen():
        sys.stderr.write(f"warning: {vault.problem()}, so finished reports may be lost when the server restarts\n")
    threading.Thread(target=vault.works, daemon=True).start()
    if mailer.enabled():
        threading.Thread(target=mailer.works, daemon=True).start()     # so the first visitor doesn't wait for it
    maybe_sweep()                              # whatever the last server didn't finish; then _keep_sweeping goes on


def main():
    check_startup()
    port = int(os.environ.get("PORT", "10000"))
    threading.Thread(target=_keep_sweeping, daemon=True, name="apex-sweep").start()
    srv = gate.Gate((os.environ.get("BIND", "0.0.0.0"), port), Handler)
    sys.stderr.write(f"apex checkup api on :{port}\n")
    srv.serve_forever()


if __name__ == "__main__":
    main()
