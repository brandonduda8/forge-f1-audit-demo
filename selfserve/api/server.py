#!/usr/bin/env python3
"""server.py - Apex Forge Website Checkup API (stdlib only, one process).

Endpoints (all JSON unless noted; CORS allowed for SITE_ORIGIN only):
  GET  /health                         {"ok": true}  (the page calls this to wake a sleeping free server;
                                       it also starts a sweep for unserved buyers now and then)
  GET  /health?deep=1                  200 when everything a buyer needs works, else 503, with which part
                                       doesn't (payments, emails, storage, checker, pdf, owed, settings); no secrets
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
                                       counters since start, the last monitoring run (sales=0: skip Square)
  POST /api/admin/run-monitoring       owner only: start the monthly re-checks in the background

Card data never reaches this server: buyers pay on Square's hosted checkout page.

Every audit runs in a separate short-lived process (runner.py) with the
network guard installed and without any secret in its environment.

Environment:
  PORT (default 10000), BIND (default 0.0.0.0)
  SITE_ORIGIN       e.g. https://apex-checkup.onrender.com (the static site); required for CORS
  TRUST_PROXY=1     take the client address from X-Forwarded-For (Render sets it). The first
                    entry is used: a client can fake it, which only weakens the per-address
                    free-check limit; the per-site and overall limits still cap the cost.
  CLIENT_IP_HEADER  optional: a header the host sets to the real client address (used first)
  FREE_WORKERS / PAID_WORKERS  concurrent checks of each kind (default 1 each)
  SQUARE_ACCESS_TOKEN, SQUARE_ENV, SQUARE_LOCATION_ID, SQUARE_WEBHOOK_SIGNATURE_KEY,
  SQUARE_WEBHOOK_URL, CHECKUP_PRICE_CENTS, PRO_PRICE_CENTS, MONITOR_FIRST_CENTS, MONITOR_PRICE_CENTS,
  SQUARE_MONITOR_PLAN_VARIATION_ID   see square_api.py
  SELLING           "off" stops all new sales at once; people who already paid keep everything
  ADMIN_TOKEN       owner token for /api/admin/*; admin is OFF unless it is at least 24 characters
  APEX_DATA_DIR     where scan history lives (store.py; a temporary disk on Render free: history is
                    best effort, while money data and the monthly-monitoring marker live in Square)
  REPORT_STORE, S3_ENDPOINT, S3_BUCKET, S3_REGION, S3_KEY_ID, S3_SECRET   where finished reports are saved: see vault.py
  MAIL_BACKEND, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, MAIL_FROM, MAIL_REPLY_TO   see mailer.py
"""
import hmac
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
_orders_met = OrderedDict()     # order_id -> time: a real order of ours (its checkout was made here, or it was paid)
_ready_sent = OrderedDict()     # order_id -> time: report-ready email went out (this process)
_prewarming = set()             # order ids whose report is being built (or waits for a new try) in the background
_paid_waiting = 0               # buyers waiting for a paid worker (monitoring waits while > 0)
MAX_CACHE = 500
NOT_OURS_S = 600                # ignore repeated webhooks for a non-Apex order this long
BACKGROUND_WAIT_S = 900         # how long a monitoring scan waits for a free paid worker
REFUND_WAIT_S = 5               # how long a refund waits for a report that is being built
REPORT_WAIT_S = 170             # how long a second request waits for a report that is being built
FINISHED_S = 6 * 3600           # a built report nobody has opened yet is kept this long
RECHECK_S = 600                 # ask Square again whether an open report was refunded, at most this often
MISSES_MAX = 2                  # after this many failed checks a paid order can be refunded
PREWARM_DELAYS = (120, 600, 1800, 3600, 4 * 3600, 12 * 3600, 24 * 3600)     # new tries for a paid report
PREWARM_TELL = 2                # from this retry on, a buyer whose website we couldn't check gets an email
READY_RETRIES = (60, 300, 900, 3600, 3600, 4 * 3600, 12 * 3600, 24 * 3600)     # the "report ready" email
SAVE_RETRIES = (30, 120, 600, 3600, 3600, 4 * 3600, 12 * 3600)
MARK_RETRIES = (30, 120, 600, 3600, 3600)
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
    "free-all": (_env_int("LIMIT_FREE_TOTAL", 60), 3600),
    "paid-session": (4, 3600),
    "prewarm": (3, 3600),       # reports started by Square's payment notice, per order
    "paid-ip": (30, 3600),      # report lookups that miss the cache (each asks Square)
    "refund-session": (3, 3600),
    "guess-all": (_env_int("LIMIT_GUESSES_TOTAL", 60), 60),     # order ids that turned out not to exist, a minute
    "find-ip": (10, 3600),
    "find-pair": (5, 3600),     # lookups for one address and website: nobody can use up another site's
    "find-mail": (2, 3600),     # "find my report" emails that went out for one address and website
    "find-mail-day": (6, 86400),    # ... for one address
    "find-mail-all": (100, 86400),  # ... in total, so they never eat the mail plan's daily allowance
    "checkout-ip": (_env_int("LIMIT_CHECKOUT_PER_IP", 10), 3600),
    "checkout-all": (_env_int("LIMIT_CHECKOUT_TOTAL", 200), 3600),
    "dash-ip": (60, 3600),      # dashboard loads (each asks Square)
    "cancel-ip": (10, 3600),
    "cancel-session": (5, 3600),
    "admin-fail": (_env_int("LIMIT_ADMIN_FAILS", 10), 3600),   # wrong admin tokens per address
}


_guess_slots = threading.BoundedSemaphore(20)     # orders we haven't met, looked up at the same time
MAX_WAITING = {"free": 8, "paid": 20}             # checks that may wait for a worker; the rest hear "busy" at once
_waiting_for = {"free": 0, "paid": 0}
MAX_TABS = 4                    # requests for one order's report at the same time
MAX_KEYS = 20000                # rate-limit keys remembered at once (a flood brings a new one per request)


def _tidy_hits(now):
    """The caller holds _lock. Forget keys whose time is up; when that isn't enough, visitor
    addresses first (those are what a flood makes up), the ones used longest ago. Without this a flood of made-up addresses fills the memory for good."""
    for k in [k for k, q in _hits.items() if not q or now - q[-1] > LIMITS[k[0]][1]]:
        del _hits[k]
    if len(_hits) >= MAX_KEYS:
        for k in sorted(_hits, key=lambda k: (not k[0].endswith("-ip"), _hits[k][-1]))[:MAX_KEYS // 4]:
            del _hits[k]


def allow(kind, key, now=None):
    now = now or time.time()
    n, win = LIMITS[kind]
    with _lock:
        if len(_hits) >= MAX_KEYS:
            _tidy_hits(now)
        q = _hits[(kind, key)]
        while q and now - q[0] > win:
            q.popleft()
        if len(q) >= n:
            return False
        q.append(now)
        return True


def _known(sid):
    """We have met this order: we made its checkout, or a payment notice or a visit was good."""
    with _lock:
        return sid in _orders_met


def order_gate(sid):
    """None, or the answer for an order id that isn't worth asking Square about right now.
    Guessing ids costs a request to Square each. When someone floods us with made-up ones, only
    orders we haven't met wait; a buyer coming back from the checkout never does."""
    if _known(sid):
        return None
    if _recently_not_ours(sid):
        return 402, {"ok": False, "error": "We couldn't find a payment for this link."}
    if blocked("guess-all", "*"):
        return 503, {"ok": False, "error": "We are very busy just now. Try again in a minute."}
    return None


def get_order(sid):
    """pay.get_paid_order for a visitor, keeping count of made-up ids and of how many we are
    looking up at once."""
    met = _known(sid)
    if not met and not _guess_slots.acquire(blocking=False):
        raise pay.SquareUnavailable("too many unknown orders at once")
    try:
        sess = pay.get_paid_order(sid)
    except pay.NotOurs:
        allow("guess-all", "*")
        _remember(_not_ours, sid)            # e.g. a shop sale: don't ask Square about it for a while
        raise
    finally:
        if not met:
            _guess_slots.release()
    _remember(_orders_met, sid)
    return sess


def give_back(kind, key):
    """That event didn't really happen (the checker was busy): don't count it."""
    with _lock:
        q = _hits.get((kind, key))
        if q:
            q.pop()


def blocked(kind, key, now=None):
    """True when this key already used up its limit (does not count as an event)."""
    now = now or time.time()
    n, win = LIMITS[kind]
    with _lock:
        q = _hits[(kind, key)]
        while q and now - q[0] > win:
            q.popleft()
        return len(q) >= n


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


def background_run_checkup(mode, url):
    """For the monitoring run: takes a paid worker only while no buyer is waiting for one,
    so a buyer who is waiting always gets the next free worker."""
    sem = POOLS["paid"]
    end = time.time() + BACKGROUND_WAIT_S
    while True:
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


def public_report(sid, res, plan=None):
    keep = ("site", "url", "final_url", "redirects", "requests_made", "score", "grade", "measured_at", "report")
    out = {k: res[k] for k in keep if k in res}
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


def _remember(store, key):
    with _lock:
        store[key] = time.time()
        store.move_to_end(key)
        while len(store) > 5000:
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


def paid_result(sid, ip="-"):
    """(http status, payload) for a buyer asking for their report. Builds it if needed."""
    ans = _open_report(sid)
    if ans:
        return ans
    with _lock:
        tabs = (_inflight.get(sid) or (None, 0))[1]
    if tabs >= MAX_TABS:
        return 503, {"ok": False, "error": "Your report is still being built. Try again in a minute."}
    with order_lock(sid, timeout=REPORT_WAIT_S) as mine:   # a second tab waits instead of starting another
        if not mine:
            return 503, {"ok": False, "error": "Your report is still being built. Try again in a minute."}
        return _open_report(sid) or _paid_run(sid, ip)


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


def _paid_run(sid, ip):
    """The caller holds the order's lock."""
    if not allow("paid-ip", ip):
        return 429, {"ok": False, "error": "Too many report requests. Try again in an hour."}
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
    try:
        sess = get_order(sid)
    except pay.NotPaidYet as e:              # ours; the payment may show up on the order a moment later
        return None, (402, {"ok": False, "error": str(e), "unpaid": True})
    except pay.PaymentError as e:
        return None, (402, {"ok": False, "error": str(e)})
    except pay.SquareUnavailable:
        return None, (503, {"ok": False, "error": "We couldn't confirm the payment just now. Try again in a minute."})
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
    never changes. Storage trouble never keeps a report from the buyer: we save it later, and by
    then this is the one they saw."""
    try:
        return vault.save(sid, res, plan, replace=replace)
    except vault.VaultDown as e:
        sys.stderr.write(f"a report could not be saved yet ({e})\n")

        def again():
            if not _is_refunded(sid):
                vault.save(sid, res, plan, replace=True)
        jobs.later("save:" + sid, again, SAVE_RETRIES)
        return res


def _gone(sid):
    """This payment was refunded: forget the report, here and in the storage."""
    _remember(_refunded, sid)
    _forget(sid)

    def drop():
        vault.delete(sid)
    try:
        drop()
    except vault.VaultDown:
        jobs.later("drop:" + sid, drop, SAVE_RETRIES)


def _built(sid):
    """A finished report that is waiting to be handed over, or None (this server's memory only)."""
    with _lock:
        hit = _finished.get(sid)
        if hit and time.time() - hit["at"] > FINISHED_S:
            hit = _finished.pop(sid, None) and None
    return hit["result"] if hit else None


def _cannot_check(sess, msg):
    """The answer when the site can't be checked. A refund is offered only while one is possible."""
    if sess.get("delivered"):
        return 422, {"ok": False, "refundable": False, "site": site_host(sess["website"]),
                     "error": msg + " Our records show this report was already handed over, so there is no automatic "
                                    "refund. Try again later, or write to us and we'll sort it out."}
    return 422, {"ok": False, "refundable": True, "site": site_host(sess["website"]),
                 "error": msg + " You can try again, or refund yourself automatically below."}


def _limited_msg(res):
    reason = str((res.get("limited") or {}).get("reason") or "").strip().rstrip(".")
    return "We can't give your website a fair check: " + (reason or "too little of it can be read") + "."


def _build(sid, sess, limit):
    """Run the check for a paid order. (result, None) or (None, answer). limit: the kind of
    allowance the caller used, given back when the checker was too busy to start."""
    res = run_checkup(PLAN_MODE[plan_of(sess)], sess["website"])
    if res.get("busy"):
        give_back(limit, sid)
        return None, (503, {"ok": False, "error": res["error"]})
    if res.get("ok") and res.get("limited"):     # no honest report is possible: not what they paid for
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
        return None, _cannot_check(sess, msg)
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
            pay.release_refund(sess)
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
            if sess.get("refunded") or sess.get("delivered"):
                return True
            if not sess.get("refund_started") and not sess.get("refund_attempt"):
                return True                      # e.g. the refund that failed was made in the Dashboard
            if max(sess.get("failed_refunds", 0), sess.get("refund_attempt", 0)) > REFUND_RETRIES:
                by_hand("Square keeps turning a refund down", sess, "The buyer asked for it. Refund them another way.")
                return True
            code, body = _refund(sid)
            sys.stderr.write(f"an unfinished refund was tried again: {code}\n")
            if code == 409 and body.get("report_possible"):
                start_prewarm(sid)               # their site is back: they get what they bought instead
                return True
            return code not in (429, 502, 503)
    except pay.PaymentError:
        return True
    except pay.SquareUnavailable:
        return False


def by_hand(what, sess, todo):
    """Something only the owner can settle. Names the sale the way the Square Dashboard shows it."""
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(sess.get("created") or time.time()))
    site = site_host(sess.get("website") or "") or "unknown website"
    mailer.alert(what, "", f"Website: {site}", f"Paid: {when}, {mailer.money(sess.get('amount')) or 'amount unknown'}", "",
                 todo, "You can find the payment by its date and amount in your Square Dashboard.",
                 about=sess.get("order_id") or site + when)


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


def can_sell(plan):
    """Real money is only taken while a buyer who closes the tab still gets what they paid for:
    Square's payment notice starts the report, and our email brings the link. So with production
    Square both must work, not just be switched on, the finished report must be saved where a
    restart can't lose it, and the owner's own address must be set, to hear about trouble. Practice mode (Square sandbox) needs neither,
    except for Monthly Monitoring, whose buyers must always get the terms and cancel link."""
    if os.environ.get("SELLING", "on").strip().lower() == "off":      # the owner's stop button
        return False
    if pay.env_name() == "production":
        return (pay.webhook_ready() and bool(mailer.owner()) and vault.chosen()
                and mailer.works() and vault.works())
    return plan != "monitor" or mailer.works()


def plans_on_sale():
    """Square's plans, each on sale only when can_sell() says so."""
    plans = pay.public_plans()
    for p in plans:
        if not can_sell(p.get("id")):
            p["available"] = False
    return plans


def start_checkout(raw_url, plan="checkup"):
    """Normalize the website first, so a buyer only ever pays for an address we can check."""
    if not PLAN_RE.match(plan or "") or plan not in PLAN_MODE:
        return 400, {"ok": False, "error": "That plan isn't available."}
    if not can_sell(plan):
        if plan == "monitor":
            return 400, {"ok": False, "error": "That plan isn't available."}
        return 503, {"ok": False, "error": "Checkout isn't switched on yet."}
    try:
        url = runner_normalize(raw_url)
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
    if not pay.ORDER_RE.match(sid or ""):
        return 400, {"ok": False, "error": "missing payment reference"}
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
    out = {"ok": True, "counters": counters, "monitoring": monitoring_state()}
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


def _monitor_run(mode, url):
    return background_run_checkup(mode, url)


def start_monitoring():
    if monitor.start_in_background(_monitor_run, store=data(), on_result=_monitor_result):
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
    def mark():
        return pay.mark_mailed(sess, flag)
    if not mark():
        jobs.later("mark:%s:%s" % (flag, sess["order_id"]), mark, MARK_RETRIES)


def send_report_ready(order_id):
    """Email the buyer that the report is ready, once per order, even across a wiped disk
    (the order's mailed flag in Square is the durable mark). Never raises.
    True: sent now. False: nothing to send. None: it should go out but couldn't, so try again."""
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
            to = (sess.get("buyer_email") or "").strip()
            if sess.get("refunded"):
                return False
            if not mailer.valid_address(to):
                _remember(_ready_sent, order_id)          # nobody to write to: don't ask again
                sys.stderr.write("a paid order has no email address, so its buyer gets no email\n")
                return False
            if not mailer.works():
                return None
            plan = plan_of(sess)
            ok = _went_out(key, mailer.send(
                "report_ready", to, order_id=order_id, site=site_host(sess["website"]), plan=plan,
                terms=monitor_terms() if plan == "monitor" else None))
            if not ok:
                return None
            _remember(_ready_sent, order_id)
            _note_sent(key)
            _mark_on_order(sess, "ready")
            return True
        except pay.PaymentError:
            return False
        except Exception as e:
            sys.stderr.write(f"report email skipped: {type(e).__name__}\n")
            return None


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
            to = (sess.get("buyer_email") or "").strip()
            if (sess.get("refunded") or sess.get("refund_started") or sess.get("delivered") or sess.get("ready_mailed")
                    or sess.get("trouble_mailed") or _saved(order_id) is not None or not mailer.valid_address(to)):
                return True
            if not mailer.works():
                return False
            if not _went_out(key, mailer.send("check_trouble", to, order_id=order_id, site=site_host(sess["website"]))):
                return False
            _remember(_ready_sent, key)
            _note_sent(key)
            _mark_on_order(sess, "trouble")
            return True
        except pay.PaymentError:
            return True
        except Exception as e:
            sys.stderr.write(f"trouble email skipped: {type(e).__name__}\n")
            return False


def prewarm(order_id):
    """A payment completed: build the report now, so it's ready when the buyer lands,
    then email the buyer once that it is ready. It isn't handed over yet: only the buyer
    opening it counts as delivered. A payment that isn't an Apex order (a shop sale, a
    renewal invoice) stops at the payment check and is remembered for a while, so Square's
    repeated events don't ask Square again and again. False: no report yet, try again later;
    "checked": the same, and we really tried their website."""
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
                    _, refusal = _build(order_id, sess, "prewarm")
                    if refusal:
                        return "checked" if refusal[0] == 422 else False
        if send_report_ready(order_id) is None:
            chase_ready_mail(order_id)
        return True
    except Exception as e:  # a background run must never take the server down
        sys.stderr.write(f"prewarm failed: {type(e).__name__}\n")
        return False


def paid_without_report(order_id):
    try:
        sess = pay.get_paid_order(order_id)
    except (pay.PaymentError, pay.SquareUnavailable):
        return
    if not (sess.get("delivered") or sess.get("refunded")):
        by_hand("someone paid and has no report yet", sess,
                "We couldn't check their website. They got an email with a link to try again or refund themselves.")


def start_prewarm(order_id):
    """In the background, with new tries. When the third try fails too, and we really tried
    their website, the buyer gets an email, because someone who closed the tab after paying would otherwise never
    hear from us. While the reason is on our side (Square, our mail or the checker is busy or
    down) we go on trying instead. Square sends several notices per payment: one round at a time
    per order."""
    with _lock:
        if order_id in _prewarming:
            return
        _prewarming.add(order_id)
    _start_round(order_id, 0, 0)


def _start_round(order_id, tries, checked):
    try:
        threading.Thread(target=_prewarm_round, args=(order_id, tries, checked), daemon=True).start()
    except RuntimeError:                       # no more threads just now: Square's next notice starts over
        with _lock:
            _prewarming.discard(order_id)
        raise


def _prewarm_round(order_id, tries, checked):
    going_on = False
    try:
        got = prewarm(order_id)
        if got is True:
            return
        checked += got == "checked"
        last = tries >= len(PREWARM_DELAYS)
        if ((checked and tries >= PREWARM_TELL) or last) and send_check_trouble(order_id):
            paid_without_report(order_id)
            return
        if not last:
            going_on = jobs.later(f"prewarm:{order_id}:{tries}",
                                  lambda: _start_round(order_id, tries + 1, checked) or True, [PREWARM_DELAYS[tries]])
    finally:
        if not going_on:
            with _lock:
                _prewarming.discard(order_id)


# ------------------------------------------------- the sweep: nobody who paid is forgotten

SWEEP_EVERY_S = 1800            # /health starts one when the last is older than this
SWEEP_MAX = 20                  # orders taken up per sweep
_sweep_lock = threading.Lock()
_sweep = {"at": 0.0, "tried": 0.0, "owed": None, "oldest": None, "purged": 0.0}


def sweep():
    """Ask Square who paid and is still owed a report, an email or a refund, and take care of each.
    Retries live in memory, so this is what survives a restart, a wiped disk or a sleeping server.
    Returns the counts, or None when Square can't be reached or a sweep is already going."""
    if not _sweep_lock.acquire(blocking=False):
        return None
    try:
        _sweep["tried"] = time.time()
        rows = pay.unfinished_orders()
        now = time.time()
        _sweep.update(at=now, owed=len(rows), oldest=min((x["created"] for x in rows), default=None))
        counts = {"owed": len(rows), "report": 0, "email": 0, "refund": 0}
        for row in sorted(rows, key=lambda x: x["created"])[:SWEEP_MAX]:
            counts[row["kind"]] += 1
            if row["kind"] == "refund":
                finish_refund(row["order_id"])
            elif row["kind"] == "email":
                if send_report_ready(row["order_id"]) is None:
                    chase_ready_mail(row["order_id"])
            else:
                start_prewarm(row["order_id"])
        if now - _sweep["purged"] > 86400:
            _sweep["purged"] = now
            try:
                vault.purge(now)
            except vault.VaultDown as e:
                sys.stderr.write(f"old reports could not be deleted ({e})\n")
        if rows:
            sys.stderr.write("sweep: " + " ".join(f"{k}={v}" for k, v in counts.items()) + "\n")
        return counts
    except (pay.SquareUnavailable, pay.PaymentError):
        sys.stderr.write("sweep: could not ask Square\n")
        return None
    except Exception as e:
        sys.stderr.write(f"sweep failed: {type(e).__name__}\n")
        return None
    finally:
        _sweep_lock.release()


def maybe_sweep():
    """Start a sweep in the background when the last one is a while ago (at most one try a minute)."""
    now = time.time()
    if now - _sweep["at"] < SWEEP_EVERY_S or now - _sweep["tried"] < 60 or not pay.configured():
        return
    _sweep["tried"] = now
    try:
        threading.Thread(target=sweep, daemon=True).start()
    except RuntimeError:
        pass


# ------------------------------------------------- is everything a buyer needs working?

CHECK_KEEP_S = {"payments": 120, "emails": 60, "storage": 60, "checker": 1500, "pdf": 6 * 3600}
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


PARTS = {"payments": lambda: pay.ping(), "emails": lambda: mailer.works(),
         "storage": lambda: vault.works(), "checker": _checker_works, "pdf": _pdf_works}


def status():
    """{"ok", "parts": {name: True/False}}: whether someone who pays now gets what they pay for.
    Each part's answer is kept for a while, so asking often costs nothing. When a part goes from
    good to bad the owner gets one email (when mail is the broken part, the watching workflow in
    GitHub is what tells them)."""
    global _last_status
    out = {}
    if not _status_lock.acquire(timeout=0 if len(_status) >= len(PARTS) else 100):
        with _lock:                          # being checked right now: the last answer will do
            return dict(_last_status or {"ok": False, "parts": {}})
    try:                                     # one check at a time, everyone gets the same answer
        for name, works in PARTS.items():
            had = _status.get(name) or {"ok": None, "at": 0.0}
            if time.time() - had["at"] >= (CHECK_KEEP_S[name] if had["ok"] else min(60, CHECK_KEEP_S[name])):
                try:
                    ok = works()
                except Exception:
                    ok = False
                if ok is None:
                    ok = had["ok"] is not False
                if ok is False and had["ok"] is not False:
                    mailer.alert(f"{name} stopped working", "", PART_HELP[name])
                elif ok and had["ok"] is False:
                    sys.stderr.write(f"{name} works again\n")
                _status[name] = had = {"ok": bool(ok), "at": time.time()}
            out[name] = had["ok"]
    finally:
        _status_lock.release()
    real = pay.env_name() == "production"
    if not mailer.enabled() and not real:
        out["emails"] = True                 # practice mode sells without emails
    oldest = _sweep["oldest"]
    out["owed"] = not (oldest and time.time() - oldest > OWED_TOO_LONG_S)
    if real:
        out["settings"] = pay.webhook_ready() and bool(mailer.owner()) and admin_token() is not None and vault.chosen()
    _last_status = {"ok": all(out.values()), "parts": out}
    return dict(_last_status)


PART_HELP = {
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
        return 401, {"ok": False}
    try:
        event = json.loads(raw.decode())
    except Exception:
        return 400, {"ok": False}
    kind, oid = event_kind(event)
    if kind == "payment_completed" and oid and pay.ORDER_RE.match(oid) and not _recently_not_ours(oid):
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


def client_ip(handler):
    hdr = os.environ.get("CLIENT_IP_HEADER", "")
    if hdr and handler.headers.get(hdr):
        return handler.headers.get(hdr).strip()[:64]
    if os.environ.get("TRUST_PROXY") == "1":
        xff = handler.headers.get("X-Forwarded-For", "")
        if xff:
            return xff.split(",")[0].strip()
    return handler.client_address[0]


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
            d = json.loads((raw or b"").decode())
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
        if p.path in ("/", "/health"):
            maybe_sweep()                    # every page load asks this, and so does the watching workflow
            if q.get("deep"):
                state = status()
                return self._send(200 if state["ok"] else 503, state)
            return self._send(200, {"ok": True, "service": "apex-checkup-api"})
        if p.path == "/api/plans":
            try:
                plans = plans_on_sale()
            except (pay.SquareUnavailable, pay.PaymentError):
                return self._send(503, {"ok": False, "error": "Plans are not available just now."})
            return self._send(200, {"ok": True, "plans": plans})
        if p.path in ("/api/dashboard", "/api/report", "/api/report.pdf") and pay.ORDER_RE.match(sid):
            no = order_gate(sid)
            if no:
                return self._send(*no)
        if p.path == "/api/dashboard":
            if not pay.ORDER_RE.match(sid):
                return self._send(400, {"ok": False, "error": "missing payment reference"})
            if not allow("dash-ip", client_ip(self)):
                return self._send(429, {"ok": False, "error": "Too many requests. Try again in an hour."})
            code, payload = dashboard(sid)
            return self._send(code, payload)
        if p.path == "/api/admin/summary":
            denied = admin_check(self.headers.get("Authorization"), client_ip(self))
            if denied:
                return self._send(*denied, extra={"Vary": "Authorization"})
            code, payload = admin_summary((q.get("days") or ["30"])[0],
                                          with_sales=(q.get("sales") or ["1"])[0] != "0")
            return self._send(code, payload, extra={"Vary": "Authorization"})
        if p.path == "/api/report":
            code, payload = paid_result(sid, client_ip(self))
            return self._send(code, payload)
        if p.path == "/api/report.pdf":
            if not pay.ORDER_RE.match(sid):
                return self._send(400, {"ok": False, "error": "missing payment reference"})
            code, payload = paid_result(sid, client_ip(self))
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
            url = str(body.get("url") or "")[:300]
            ip = client_ip(self)
            host = site_key(url)
            if not allow("free-ip", ip):
                return self._send(429, {"ok": False, "error": "You've run several free checks this hour. Try again later."})
            if host and not allow("free-host", host):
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
            keep = ("site", "score", "grade", "top", "failing", "passed", "not_measured", "sections", "measured_at", "limited")
            return self._send(200, dict({k: res[k] for k in keep if k in res}, ok=True))
        if p.path == "/api/find":
            email = str(body.get("email") or "").strip().lower()[:254]
            website = str(body.get("website") or "")[:300]
            if not allow("find-ip", client_ip(self)):
                return self._send(429, {"ok": False, "error": "Too many lookups. Try again in an hour."})
            code, payload = find_reports(email, website)
            return self._send(code, payload)
        if p.path == "/api/checkout":
            if not allow("checkout-ip", client_ip(self)) or not allow("checkout-all", "*"):
                return self._send(429, {"ok": False, "error": "Too many checkouts started. Try again later."})
            code, payload = start_checkout(str(body.get("url") or "")[:300], str(body.get("plan") or "checkup")[:20])
            return self._send(code, payload)
        if p.path in ("/api/cancel", "/api/refund") and pay.ORDER_RE.match(str(body.get("order_id") or "")):
            no = order_gate(str(body["order_id"]))
            if no:
                return self._send(*no)
        if p.path == "/api/cancel":
            sid = str(body.get("order_id") or "")
            if not pay.ORDER_RE.match(sid):
                return self._send(400, {"ok": False, "error": "missing payment reference"})
            if not allow("cancel-ip", client_ip(self)):
                return self._send(429, {"ok": False, "error": "Too many attempts. Try again in an hour."})
            code, payload = cancel(sid)
            return self._send(code, payload)
        if p.path == "/api/refund":
            sid = str(body.get("order_id") or "")
            if not pay.ORDER_RE.match(sid):
                return self._send(400, {"ok": False, "error": "missing payment reference"})
            code, payload = do_refund(sid)
            return self._send(code, payload)
        return self._send(404, {"ok": False, "error": "not found"})


def check_startup():
    if pay.env_name() is None:
        raise SystemExit("refusing to start: SQUARE_ENV must be sandbox or production")
    if os.environ.get("SELFSERVE_TEST_ALLOW_LOOPBACK") == "1" and pay.env_name() == "production":
        raise SystemExit("refusing to start: test loopback mode with production Square")
    if not pay.webhook_ready():
        sys.stderr.write("warning: SQUARE_WEBHOOK_SIGNATURE_KEY or SQUARE_WEBHOOK_URL is missing, so "
                         + ("nothing is on sale\n" if pay.env_name() == "production" else
                            "reports start when the buyer lands\n"))
    if os.environ.get("ADMIN_TOKEN") and admin_token() is None:
        sys.stderr.write(f"warning: ADMIN_TOKEN is shorter than {ADMIN_MIN_LEN} characters, so admin is off\n")
    if mailer.backend() != "off" and not mailer.enabled():
        sys.stderr.write("warning: MAIL_BACKEND is on but SMTP_HOST, MAIL_FROM or SITE_ORIGIN is missing; no email is sent\n")
    if mailer.enabled() and not mailer.owner():
        sys.stderr.write("warning: ALERT_EMAIL is missing" + (", so nothing is on sale\n" if pay.env_name() == "production"
                                                              else ", so nobody hears when something breaks\n"))
    if pay.env_name() == "production" and not mailer.enabled():
        sys.stderr.write("warning: buyer emails are off, so checkout stays off with production Square "
                         "(a buyer who closes the tab could not get the report back)\n")
    if not vault.chosen():
        sys.stderr.write("warning: REPORT_STORE is not set, so finished reports are only on this server's own disk"
                         + (" and nothing is on sale\n" if pay.env_name() == "production" else "\n"))
    threading.Thread(target=vault.works, daemon=True).start()
    if mailer.enabled():
        threading.Thread(target=mailer.works, daemon=True).start()     # so the first visitor doesn't wait for it
    maybe_sweep()                              # whatever the last server didn't finish


def main():
    check_startup()
    port = int(os.environ.get("PORT", "10000"))
    srv = gate.Gate((os.environ.get("BIND", "0.0.0.0"), port), Handler)
    sys.stderr.write(f"apex checkup api on :{port}\n")
    srv.serve_forever()


if __name__ == "__main__":
    main()
