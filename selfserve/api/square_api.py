"""square_api.py - the Square calls Apex Forge needs, over plain HTTPS.

Card data never reaches this server: the buyer pays on Square's own hosted
checkout page (card, Apple Pay, Google Pay, whatever the Square account has
switched on). This module only talks to Square's API.

Plans (PLANS below; prices come from env, never from the browser):
  checkup  one-time  Website Checkup                       CHECKUP_PRICE_CENTS  (2900)
  pro      one-time  Pro Checkup (homepage + 4 more pages)  PRO_PRICE_CENTS      (7900)
  monitor  monthly   Monthly Monitoring: MONITOR_PRICE_CENTS (2900) every month, first month
                     included (it includes the full report). Optional intro price: set
                     MONITOR_FIRST_CENTS to something else for a two-phase plan (first month at
                     MONITOR_FIRST_CENTS, then MONITOR_PRICE_CENTS); Square's checkout documents only
                     one paid phase, so that option is unconfirmed (doctor warns).
  "monitor" is offered only when SQUARE_MONITOR_PLAN_VARIATION_ID is set (the server also
  hides it unless buyer emails work, and with production Square sells nothing at all until
  buyer emails and the webhook work: see server.can_sell).

* create_checkout(website, redirect_url, plan): POST /v2/online-checkout/payment-links.
  One-time plans send an order WE price, with the website and plan on the order's
  metadata. "monitor" sends quick_pay + checkout_options.subscription_plan_id (the
  plan VARIATION id); Square documents only quick_pay for subscription links, and
  quick_pay carries no metadata, so we write the metadata onto the link's order
  with UpdateOrder right after. If that write fails the link is deleted and the
  buyer is never sent to pay for something we couldn't tie to their website.
  Returns the hosted checkout URL and the order id (the buyer's report reference).
* get_paid_order(order_id): GET /v2/orders/{id}, then GET /v2/payments/{id} for its
  tender. Refuses unless the order is ours (location + metadata marker), the payment
  is COMPLETED, covers the price THIS order asked for (price_cents on its metadata, written
  when the checkout was made, so a later price change never locks out a buyer who paid), is
  under 30 days old (for "monitor" the 30 days are waived while the subscription is
  current: ACTIVE and charged through today), and the website is on the order.
  If a monitor order has no payment of its own, the paired subscription's first
  invoice may stand in for it (see _invoice_payment); anything ambiguous is refused.
* subscription_for_order / monitored_sites / find_monitor_orders / cancel_subscription:
  the Subscriptions API. Square does not link a payment-link subscription to its
  order, so we pair them by customer + payment time (see _pair) and pin the pair on
  the order's metadata once found. Ambiguous pairs are never guessed or pinned.
* Durable state on the order's metadata (Square keeps it; our disk may be wiped):
  apex_report_delivered (the order's outcome, see _outcome), apex_ready_mailed (see mark_mailed), apex_mailing,
  apex_subscription_id, and apex_mon (the monthly monitoring state, <= 255 chars). Every
  write reads the order first, sends the whole metadata map back with the version it read,
  and starts over when someone else wrote in between (_update_meta). A payment-link order
  stays OPEN after it is paid, which is what lets us write to it; Square refuses to update an
  order someone has closed by hand.
* Report or refund, never both: claim_delivery and claim_refund write that one outcome, so
  Square lets exactly one of them win, even when two servers run at once (every redeploy does
  that for a moment). A refund claim names the server that made it: only that server can use
  it or take it back, until it is CLAIM_LEASE_S old.
* A subscription is ours when its plan is one create_monitor_plan() made, not only when it is
  the plan on sale today, so a new price or taking monitoring off sale never strands a subscriber.
* An order is paid when its COMPLETED payments add up to its price: a gift card can pay a part and a card the
  rest. A refund then goes back to each of them. Too little or too much money is told to the owner by the sweep.
* unfinished_orders(): paid orders whose buyer is still owed a report, an email or a refund.
  Everything else that remembers this is in memory and gone after a restart. It starts from the
  payments, so checkouts nobody paid for cost nothing, however many there are.
* claim_mail(): before an email goes out the server writes its name on the order (apex_mailing),
  so two servers running at once (every redeploy) don't both send it.
* sales_summary(days): money numbers read from Square (ListPayments + SearchOrders +
  SearchSubscriptions + the plan's catalog price), so they survive any restart or wiped disk.
* mark_ready_mailed, set_monitor_state, refund, find_orders,
  verify_webhook, paid_order_id_from_event, event_kind: see their docstrings.
* check_setup() and create_monitor_plan(): used by square_cli.py (doctor, create-monitor-plan).

Configuration comes from environment variables only (never files):
  SQUARE_ACCESS_TOKEN               access token of the Square application (sandbox or production)
  SQUARE_ENV                        "sandbox" (default) or "production"
  SQUARE_LOCATION_ID                the location the sales go to
  SQUARE_MONITOR_PLAN_VARIATION_ID  catalog id of the monitoring plan variation (optional)
  SQUARE_WEBHOOK_SIGNATURE_KEY      signature key of the webhook subscription
  SQUARE_WEBHOOK_URL                the exact notification URL registered for it
  CHECKUP_PRICE_CENTS / PRO_PRICE_CENTS / MONITOR_FIRST_CENTS / MONITOR_PRICE_CENTS
  SQUARE_VERSION                    Square-Version header (default below)
  SQUARE_API_BASE                   tests only: honoured only when SELFSERVE_TEST_ALLOW_LOOPBACK=1
                                    and it points at loopback; otherwise SQUARE_ENV picks the host
Logs never contain ids, tokens or emails.
"""
import base64
import hashlib
import hmac
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

ORDER_RE = re.compile(r"^[A-Za-z0-9_-]{10,64}\Z")
CATALOG_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}\Z")
INVOICE_RE = re.compile(r"^[A-Za-z0-9_:.-]{8,255}\Z")      # Square invoice ids look like inv:0-ChC...
MAX_AGE_S = 30 * 24 * 3600
MARKER = "apex-checkup-v1"
DEFAULT_VERSION = "2025-01-23"
BASES = {"sandbox": "https://connect.squareupsandbox.com", "production": "https://connect.squareup.com"}
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
# hosts Square's hosted checkout may live on; the site only follows these
CHECKOUT_HOSTS = ("square.link", "checkout.square.site", "squareup.com", "squareupsandbox.com")
PAIR_WINDOW_S = 3 * 24 * 3600          # how far back we LOOK for a subscription's checkout order
PAIR_SLACK_S = 30 * 60                 # a subscription is created within this long of its payment
MAX_PAGES = 20
MAX_PAYMENT_PAGES = 500                # 100 payments each
META_VALUE_MAX = 255                   # Square: metadata values are at most 255 characters
MON_KEY = "apex_mon"
PRICE_KEY = "price_cents"              # what this order asked for, written when the checkout is made
OUTCOME_KEY = "apex_report_delivered"  # the order's outcome, see _outcome
THIS_SERVER = uuid.uuid4().hex[:8]     # names this process in a refund claim
CLAIM_LEASE_S = 180                    # another server may take over a refund claim this old...
CLAIM_USE_S = 30                       # ...so a claim is only used while it is fresh (see refund)
MAIL_LEASE_S = 300                     # a server that said it is sending an email gets this long
MONITOR_PLAN_NAME = "Apex Forge Monthly Monitoring"
PAID_INVOICE = ("PAID", "PARTIALLY_REFUNDED", "REFUNDED")

PLANS = {
    "checkup": {"label": "Website Checkup", "price_env": "CHECKUP_PRICE_CENTS",
                "default_cents": 2900, "kind": "one_time", "mode": "full"},
    "pro": {"label": "Pro Checkup (homepage + up to 4 more pages)", "price_env": "PRO_PRICE_CENTS",
            "default_cents": 7900, "kind": "one_time", "mode": "pro"},
    "monitor": {"label": "Monthly Monitoring (full report now, re-checked every month, one email a month with what changed)",
                "price_env": "MONITOR_PRICE_CENTS", "default_cents": 2900, "kind": "subscription",
                "mode": "full", "first_env": "MONITOR_FIRST_CENTS", "default_first_cents": 2900},
}


class PaymentError(Exception):
    """No usable paid order for this link. Message is safe to show."""


class NotOurs(PaymentError):
    """This order isn't an Apex Forge purchase (a shop sale, a renewal invoice, a made-up id)."""


class NotPaidYet(PaymentError):
    """Our order, but Square doesn't show a finished payment on it (yet)."""


class PaymentPending(NotPaidYet):
    """Paid by a method that takes days to clear (a bank transfer). Not usable yet."""


class SquareUnavailable(Exception):
    """Square could not be reached or gave an answer we can't act on, or the server is not configured."""


class WrongAmount(PaymentError):
    """Our order, and money came in for it, but not the full price in USD."""


class RefundFailed(Exception):
    """Square answered that this refund will not happen (REJECTED or FAILED). No money moved."""


class RefundHalfway(Exception):
    """The order was paid in several payments. Some of that money went back, and Square turned the rest down."""


def _test_mode():
    return os.environ.get("SELFSERVE_TEST_ALLOW_LOOPBACK") == "1"


def env_name():
    e = os.environ.get("SQUARE_ENV", "sandbox").strip().lower()
    return e if e in BASES else None


def _cents(env_key, default):
    try:
        p = int(os.environ.get(env_key, str(default)))
    except ValueError:
        p = default
    return p if 100 <= p <= 100000 else default


def price_cents():
    """The Website Checkup price (kept for older callers)."""
    return _cents("CHECKUP_PRICE_CENTS", 2900)


def monitor_variation_id():
    v = os.environ.get("SQUARE_MONITOR_PLAN_VARIATION_ID", "").strip()
    return v if CATALOG_ID_RE.match(v) else ""


def plan_info(plan_id):
    """{"id","label","cents","first_cents","kind","mode","available"} or None for an unknown plan.

    cents is the plan's price (for "monitor": every month after the first, and the first too
    unless MONITOR_FIRST_CENTS sets an intro price); first_cents is
    what the first payment must be at least (equal to cents for one-time plans)."""
    p = PLANS.get(plan_id) if isinstance(plan_id, str) else None
    if not p:
        return None
    cents = _cents(p["price_env"], p["default_cents"])
    first = _cents(p["first_env"], p["default_first_cents"]) if p.get("first_env") else cents
    return {"id": plan_id, "label": p["label"], "cents": cents, "first_cents": first,
            "kind": p["kind"], "mode": p["mode"],
            "available": plan_id != "monitor" or bool(monitor_variation_id())}


WEBHOOK_PATH = "/api/square/webhook"


def webhook_problem():
    """What is wrong with the settings for Square's payment notices, or ""."""
    if not os.environ.get("SQUARE_WEBHOOK_SIGNATURE_KEY"):
        return "SQUARE_WEBHOOK_SIGNATURE_KEY is not set"
    url = os.environ.get("SQUARE_WEBHOOK_URL", "")
    if not url:
        return "SQUARE_WEBHOOK_URL is not set"
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?" + WEBHOOK_PATH, url):
        return "SQUARE_WEBHOOK_URL is set but can't be right: it must be https://, your API's address and " + WEBHOOK_PATH
    return ""


def webhook_ready():
    """Square can tell us about payments: without that, a buyer who closes the tab right after
    paying gets no report and no email."""
    return not webhook_problem()


def public_plans():
    """What the site may show: [{"id","label","cents","first_cents","kind","available"}] (no ids, no secrets)."""
    out = []
    for pid in PLANS:
        i = plan_info(pid)
        out.append({k: i[k] for k in ("id", "label", "cents", "first_cents", "kind", "available")})
    return out


def _api_base(env):
    """Square's host for SQUARE_ENV. SQUARE_API_BASE is a test hook: it counts only in test
    mode and only when it points at loopback, so it can never redirect a sandbox run to
    production (or the other way round) and get around create-monitor-plan's guard.
    Outside test mode an https value is ignored; a plain-http value is refused outright
    (RuntimeError), so nothing is ever sent over plain http."""
    over = os.environ.get("SQUARE_API_BASE", "").strip().rstrip("/")
    if not over:
        return BASES[env]
    if not _test_mode():
        if not over.lower().startswith("https://"):
            raise RuntimeError("SQUARE_API_BASE must be https (and is only used by tests)")
        return BASES[env]
    try:
        host = (urllib.parse.urlsplit(over).hostname or "").lower()
    except ValueError:
        host = ""
    return over if host in LOOPBACK_HOSTS else BASES[env]


def _cfg():
    token = os.environ.get("SQUARE_ACCESS_TOKEN", "")
    env = env_name()
    loc = os.environ.get("SQUARE_LOCATION_ID", "")
    if not token or not env or not loc:
        raise SquareUnavailable("payments are not configured on this server")
    return token, _api_base(env), loc


def _request(method, path, body=None):
    token, base, _ = _cfg()
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Square-Version", os.environ.get("SQUARE_VERSION", DEFAULT_VERSION))
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # no proxies
    try:
        with opener.open(req, timeout=20) as r:
            out = json.loads(r.read().decode() or "{}")
            if not isinstance(out, dict):
                raise ValueError("not an object")
            return r.status, out
    except urllib.error.HTTPError as e:
        try:
            out = json.loads(e.read().decode() or "{}")
        except Exception:
            out = {}
        out = out if isinstance(out, dict) else {}
        kind = "/".join(path.split("?")[0].split("/")[:3])      # e.g. /v2/orders, never an id
        codes = ",".join(str(x.get("code", "")) for x in (out.get("errors") or [])[:3])
        sys.stderr.write(f"square {method} {kind} -> {e.code} {codes}\n")
        if e.code >= 500 or e.code == 429:
            raise SquareUnavailable(f"Square answered {e.code}") from None
        return e.code, out
    except (OSError, ValueError, http.client.HTTPException) as e:      # also an answer cut off in the middle
        raise SquareUnavailable(f"could not reach Square: {type(e).__name__}") from None


def _error_codes(out):
    return {str(e.get("code") or "") for e in ((out or {}).get("errors") or [])}


def checkout_url_ok(url):
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    if p.scheme != "https" and not _test_mode():
        return False
    if _test_mode() and host == "127.0.0.1":
        return True
    return any(host == h or host.endswith("." + h) for h in CHECKOUT_HOSTS)


def _order_meta(website, plan, cents):
    if len(website) > META_VALUE_MAX:      # cut short it would be another address: the buyer would pay for the wrong page
        raise PaymentError("That web address is too long.")
    meta = {"apex": MARKER, "website": website, PRICE_KEY: str(cents)}
    if plan != "checkup":          # an order without "plan" is a checkup (older orders have none)
        meta["plan"] = plan
    return meta


def _short(label):
    return label.split(" (")[0]


def create_checkout(website, redirect_url, plan="checkup"):
    """(checkout_url, order_id). website must already be normalized.

    Unknown or unavailable plan -> PaymentError (safe to show)."""
    info = plan_info(plan)
    if not info or not info["available"]:
        raise PaymentError("That plan isn't available.")
    _, _, loc = _cfg()
    options = {"redirect_url": redirect_url, "ask_for_shipping_address": False}
    if plan != "monitor":              # nothing on Square's page may change the price we record
        options.update(allow_tipping=False, enable_coupon=False, enable_loyalty=False)
    body = {"idempotency_key": str(uuid.uuid4()),
            "description": "Apex Forge " + _short(info["label"]),
            "checkout_options": options,
            "payment_note": (_short(info["label"]) + ": " + website)[:500]}
    meta = _order_meta(website, plan, info["first_cents"])
    if plan == "monitor":
        # Square: subscription payment links take quick_pay only, and price_money should
        # equal the price of the plan's first priced phase (here the first month).
        money = {"amount": info["first_cents"], "currency": "USD"}
        body["quick_pay"] = {"name": MONITOR_PLAN_NAME, "price_money": money, "location_id": loc}
        options["subscription_plan_id"] = monitor_variation_id()
    else:
        money = {"amount": info["cents"], "currency": "USD"}
        body["order"] = {
            "location_id": loc,
            "line_items": [{"name": _short(info["label"]), "quantity": "1",
                            "note": website[:500], "base_price_money": money}],
            "metadata": meta,
        }
    code, out = _request("POST", "/v2/online-checkout/payment-links", body)
    if code != 200:
        raise SquareUnavailable(f"Square answered {code}")
    link = out.get("payment_link") or {}
    url, order_id = link.get("url") or "", link.get("order_id") or ""
    if not checkout_url_ok(url) or not ORDER_RE.match(order_id):
        raise SquareUnavailable("Square returned an unexpected checkout link")
    if plan == "monitor" and not _set_meta(order_id, meta):
        _delete_link(link.get("id") or "")
        raise SquareUnavailable("could not record the website on the subscription order")
    return url, order_id


# ---------------------------------------------------------------- order metadata writes

def _update_meta(order_id, change, tries=4):
    """Read an order, let change(metadata) say which keys to write, and write them.

    change returns {key: value}, or None to leave the order alone. Returns (what, metadata):
    "ok" written, "same" left alone, "closed" when Square won't let this order be updated
    (COMPLETED or CANCELED, or it plainly refuses). Raises SquareUnavailable for anything else, including an answer
    that doesn't show our write.

    * The whole map goes back, not only our keys: Square's docs don't say whether metadata is
      merged key by key, and this is right either way.
    * The version we read goes with it, so a write based on an old read is refused and we look
      again. That is what makes the outcome claims safe.
    * Every request has a new idempotency key. Square answers a repeated key with the FIRST
      answer, which could tell us an old write "worked" after someone else undid it."""
    if not ORDER_RE.match(order_id or ""):
        raise SquareUnavailable("not an order id")
    path = "/v2/orders/" + urllib.parse.quote(order_id)
    for _ in range(tries):
        code, out = _request("GET", path)
        if code != 200:
            raise SquareUnavailable(f"Square answered {code}")
        order = out.get("order") or {}
        meta = dict(order.get("metadata") or {})
        new = change(dict(meta))
        if new is None:
            return "same", meta
        if str(order.get("state") or "").upper() in ("COMPLETED", "CANCELED"):
            return "closed", meta
        meta.update(new)
        code, out = _request("PUT", path, {"idempotency_key": str(uuid.uuid4()),
                                           "order": {"version": order.get("version"), "metadata": meta}})
        if code == 200:
            kept = (out.get("order") or {}).get("metadata") or {}
            if any(kept.get(k) != v for k, v in new.items()):
                raise SquareUnavailable("Square's answer doesn't show the write")
            return "ok", kept
        if "VERSION_MISMATCH" not in _error_codes(out):
            if code in (400, 403, 404, 405, 422):       # a plain no, and it will be no again
                sys.stderr.write(f"Square refuses to update an order ({code})\n")
                return "closed", meta
            raise SquareUnavailable(f"Square answered {code} to an order update")
    raise SquareUnavailable("the order kept changing")


def _set_meta(order_id, new):
    """Best effort _update_meta: True when Square recorded these keys. Never raises."""
    try:
        return _update_meta(order_id, lambda _meta: new)[0] == "ok"
    except SquareUnavailable:
        return False


def _delete_link(link_id):
    if not ORDER_RE.match(link_id or ""):
        return
    try:
        _request("DELETE", "/v2/online-checkout/payment-links/" + urllib.parse.quote(link_id))
    except SquareUnavailable:
        pass


def _outcome(value):
    """The order's outcome, one metadata value:
      ""                nothing yet
      "1"               the report was handed over
      "refund.N.SERVER.TIME"  refund attempt N was started by that server at that time
      "0.N"             the buyer wants their money back, and no refund is on its way: earlier attempts
                        were turned down (or never got as far as asking); the next one is number N
    refund_wanted: the last two, so until it says "1" the money still has to go back."""
    v = str(value or "")
    m = re.match(r"^(?:refund\.(\d{1,4})\.([0-9a-f]{8})\.(\d{1,12})|0\.(\d{1,4}))\Z", v)
    return {"outcome": v, "delivered": v == "1", "refund_started": v.startswith("refund"),
            "refund_wanted": v.startswith("refund") or bool(m),
            "refund_attempt": int(m.group(1) or m.group(4)) if m else 0,
            "refund_by": (m.group(2) or "") if m else "", "refund_at": int(m.group(3) or 0) if m else 0}


def claim_delivery(paid):
    """Record that the report is handed over. "ok": recorded, now or earlier. "taken": a refund
    was started first. "closed": Square won't update this order. Raises SquareUnavailable."""
    def change(meta):
        o = _outcome(meta.get(OUTCOME_KEY))
        return None if o["delivered"] or o["refund_started"] else {OUTCOME_KEY: "1"}
    what, meta = _update_meta(paid.get("order_id"), change)
    if what == "closed":
        return "closed"
    paid.update(_outcome(meta.get(OUTCOME_KEY)))
    return "ok" if paid["delivered"] else "taken"


def claim_refund(paid, now=None, server=THIS_SERVER):
    """Record that a refund is starting, right before asking for it. "ok", "taken" (the report
    was handed over) or "closed" as for claim_delivery, or "busy": another server claimed this
    refund less than CLAIM_LEASE_S ago and may be asking Square for it right now. If we took
    over, saw it turned down and released it, their request could still go through after the
    report went out. An older claim (that server is gone) is taken over with the same attempt
    number, so Square sees the same refund."""
    now = time.time() if now is None else now
    seen = {}

    def change(meta):
        o = _outcome(meta.get(OUTCOME_KEY))
        seen["busy"] = bool(o["refund_started"] and o["refund_by"] != server and now - o["refund_at"] < CLAIM_LEASE_S)
        if o["delivered"] or seen["busy"]:
            return None
        return {OUTCOME_KEY: f"refund.{o['refund_attempt']}.{server}.{int(now)}"}
    what, meta = _update_meta(paid.get("order_id"), change)
    if what == "closed":
        return "closed"
    paid.update(_outcome(meta.get(OUTCOME_KEY)))
    if seen["busy"]:
        return "busy"
    if what == "ok":
        paid["claimed"] = time.monotonic()
        return "ok"
    return "taken"


def release_refund(paid, tried=True):
    """This refund definitely did not happen: the payment buys the report again. Only takes
    back our own claim. tried=False: we never got as far as asking Square for the money, so it
    doesn't count as an attempt. True when the order says so; never raises."""
    mine = paid.get("outcome") or ""

    def change(meta):
        if not mine.startswith("refund") or meta.get(OUTCOME_KEY) != mine:
            return None
        return {OUTCOME_KEY: "0.%d" % (paid.get("refund_attempt", 0) + bool(tried))}
    try:
        what, meta = _update_meta(paid.get("order_id"), change)
    except SquareUnavailable:
        return False
    paid.update(_outcome(meta.get(OUTCOME_KEY)))
    return what == "ok"


MAILED_KEY = "apex_ready_mailed"
MAILING_KEY = "apex_mailing"
_MAILED = {"ready": "1", "trouble": "trouble", "none": "none"}


def _mailing(meta):
    """(server, since) of the server that is sending this buyer an email, or ("", 0)."""
    m = re.match(r"^([0-9a-f]{8})\.(\d{1,12})\Z", str(meta.get(MAILING_KEY) or ""))
    return (m.group(1), int(m.group(2))) if m else ("", 0)


def claim_mail(paid, now=None, server=THIS_SERVER):
    """Say on the order that this server is about to email the buyer. "ok": go ahead. "sent": the
    report-ready email went out already. "busy": another server said so less than MAIL_LEASE_S
    ago; look again later, because it may die before the email is out. "closed": Square won't
    update this order. Raises SquareUnavailable."""
    now = time.time() if now is None else now
    seen = {}

    def change(meta):
        by, since = _mailing(meta)
        seen["not"] = ("sent" if meta.get(MAILED_KEY) == "1" else
                       "busy" if by and by != server and now - since < MAIL_LEASE_S else "")
        return None if seen["not"] else {MAILING_KEY: f"{server}.{int(now)}"}
    what, _ = _update_meta(paid.get("order_id"), change)
    return "closed" if what == "closed" else seen["not"] or "ok"


def mark_mailed(paid, flag="ready"):
    """Record on the order what the buyer was told: "ready" (the report is ready), "trouble" (we
    couldn't check their website) or "none" (they left no email address, so there is nothing to
    send). "ready" replaces the others, never the other way round. Never raises. False when it
    is worth trying again."""
    order = ("", "none", "trouble", "1")                  # a later one replaces an earlier one
    want = _MAILED[flag]

    def change(meta):
        had = meta.get(MAILED_KEY) or ""
        return {MAILED_KEY: want} if had not in order or order.index(had) < order.index(want) else None
    if paid.get(flag + "_mailed"):
        return True
    try:
        _update_meta(paid.get("order_id"), change)
    except SquareUnavailable:
        return False
    paid[flag + "_mailed"] = True
    return True


def mark_ready_mailed(paid):
    return mark_mailed(paid)


# ---------------------------------------------------------------- monitoring state (apex_mon)

_CHECK_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def empty_monitor_state():
    return {"last": None, "month": None, "failing": [], "not_measured": [], "truncated": False}


def _clean_ids(ids):
    out = []
    for i in ids or []:
        s = str(i)
        if _CHECK_ID_RE.match(s) and s not in out:
            out.append(s)
    return sorted(out)


def encode_monitor_state(*, last=None, month=None, failing=(), not_measured=()):
    """The compact apex_mon value, e.g. "t=1795731516;m=2026-12;f=1.2,3.4;n=6.6".

    t = when the last monthly scan was recorded (epoch seconds), m = the month last emailed,
    f = failing check ids, n = not-measured check ids. Ids Square can't hold safely are
    dropped; if the lists don't fit in 255 characters the last ids are cut (failing ids are
    kept first) and "x=1" says so."""
    head = []
    try:
        if last is not None and float(last) > 0:
            head.append("t=%d" % int(float(last)))
    except (TypeError, ValueError):
        pass
    if isinstance(month, str) and _MONTH_RE.match(month):
        head.append("m=" + month)
    lists = {"f": _clean_ids(failing), "n": _clean_ids(not_measured)}

    def build(fl, nl, cut):
        parts = head + ["f=" + ",".join(fl), "n=" + ",".join(nl)] + (["x=1"] if cut else [])
        return ";".join(parts)

    full = build(lists["f"], lists["n"], False)
    if len(full) <= META_VALUE_MAX:
        return full
    kept = {"f": [], "n": []}
    for key in ("f", "n"):
        for i in lists[key]:
            trial = dict(kept)
            trial[key] = kept[key] + [i]
            if len(build(trial["f"], trial["n"], True)) <= META_VALUE_MAX:
                kept = trial
            else:
                break
    return build(kept["f"], kept["n"], True)


def decode_monitor_state(value):
    """{"last": float|None, "month": str|None, "failing": [str], "not_measured": [str],
    "truncated": bool} from an apex_mon value. Missing or unreadable parts come back empty."""
    st = empty_monitor_state()
    if not isinstance(value, str) or len(value) > 1000:
        return st
    for part in value.split(";"):
        k, sep, v = part.partition("=")
        if not sep:
            continue
        if k == "t" and v.isdigit() and 0 < len(v) <= 12:
            st["last"] = float(int(v))
        elif k == "m" and _MONTH_RE.match(v):
            st["month"] = v
        elif k == "f":
            st["failing"] = _clean_ids(x for x in v.split(",") if x)
        elif k == "n":
            st["not_measured"] = _clean_ids(x for x in v.split(",") if x)
        elif k == "x" and v == "1":
            st["truncated"] = True
    return st


def set_monitor_state(paid, *, last, month, failing, not_measured):
    """Save the monitoring state on the order (apex_mon). paid needs "order_id" (a
    get_paid_order result or a monitored_sites row both work). Best effort, never raises. True when Square recorded it."""
    try:
        value = encode_monitor_state(last=last, month=month, failing=failing, not_measured=not_measured)
        if not _set_meta((paid or {}).get("order_id"), {MON_KEY: value}):
            return False
        paid["monitor_state"] = decode_monitor_state(value)
        if "state" in paid:                      # a monitored_sites row keeps it under "state"
            paid["state"] = decode_monitor_state(value)
        return True
    except Exception as e:                       # never let bookkeeping break a monitoring run
        sys.stderr.write(f"could not save monitoring state: {type(e).__name__}\n")
        return False


# ---------------------------------------------------------------- paid orders

def _parse_time(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today(now=None):
    return datetime.fromtimestamp(now or time.time(), timezone.utc).strftime("%Y-%m-%d")


def subscription_is_current(sub, now=None):
    """ACTIVE is not the same as paid: a subscription counts as current only while its
    status is ACTIVE and Square has charged it through today (UTC) or later."""
    if not sub or str(sub.get("status") or "").upper() != "ACTIVE":
        return False
    ctd = str(sub.get("charged_through_date") or "")
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", ctd)) and ctd >= _today(now)


PAY_KEEP = ("id", "order_id", "location_id", "status", "created_at", "customer_id", "buyer_email_address")


def _slim(pay):
    """What we use of a payment. Square's own object is ten times as big, and the sweep reads up to 50,000."""
    out = {k: pay[k] for k in PAY_KEEP if pay.get(k)}
    out["amount_money"] = pay.get("amount_money") or {}
    for k in ("refunded_money", "refund_ids"):
        if pay.get(k):
            out[k] = pay[k]
    return out


def _as_one(pays):
    """The finished payments of one order, read as one: nearly always it is one, but a gift card can pay a part and
    a card the rest. The amounts are the sums, the time is the newest one's (that is when the price was
    paid in full), and "parts" keeps each payment, because each is refunded by itself (see refund)."""
    pays = sorted(pays, key=lambda p: _parse_time(p.get("created_at")), reverse=True)
    one = dict(pays[0], parts=pays)
    if len(pays) > 1:
        kinds = {(p.get("amount_money") or {}).get("currency") for p in pays}
        cur = kinds.pop() if len(kinds) == 1 else "mixed"
        for k in ("amount_money", "refunded_money"):
            one[k] = {"amount": sum(_money(p.get(k)) for p in pays), "currency": cur}
        one["refund_ids"] = [i for p in pays for i in p.get("refund_ids") or []]
        for k in ("customer_id", "buyer_email_address"):
            one[k] = next((p[k] for p in pays if p.get(k)), "")
    return one


def _paid_payment(order, pending=None):
    """The COMPLETED payments that paid this order, as one (see _as_one), or None. pending: a list that gets
    the payments that are made but not finished (a bank transfer takes days)."""
    done = []
    for pid in dict.fromkeys(t.get("payment_id") or t.get("id") for t in order.get("tenders") or []):
        if not pid or not ORDER_RE.match(pid):
            continue
        code, out = _request("GET", "/v2/payments/" + urllib.parse.quote(pid))
        if code == 404:
            continue
        if code != 200:                      # without this one we can't say how much was paid
            raise SquareUnavailable(f"Square answered {code} for a payment")
        pay = out.get("payment") or {}
        if pay.get("order_id") != order.get("id"):
            continue
        if pay.get("status") == "COMPLETED":
            done.append(pay)
        elif pay.get("status") in ("PENDING", "APPROVED") and pending is not None:
            pending.append(pay)
    return _as_one(done) if done else None


def _money(m):
    try:
        return int((m or {}).get("amount") or 0)
    except (TypeError, ValueError):
        return 0


def _refund_status(pay):
    """{"back": cents refunded or on their way, "full": all of it, "failed": refunds that didn't happen}.

    Square keeps every refund's id on the payment, also the ones that were REJECTED or FAILED,
    and refunded_money may not include one that is still PENDING, so when the ids don't settle
    it each refund is read. When one can't be read we can't tell, and say so (SquareUnavailable):
    calling it refunded would take the report away, or tell the buyer money is coming when it isn't."""
    paid, done = _money(pay.get("amount_money")), _money(pay.get("refunded_money"))
    ids = [i for i in pay.get("refund_ids") or [] if isinstance(i, str)]
    if done >= paid > 0:
        return {"back": done, "full": True, "failed": 0}
    if not ids:
        return {"back": done, "full": False, "failed": 0}
    back = failed = 0
    for rid in ids[:20]:
        code, out = _request("GET", "/v2/refunds/" + urllib.parse.quote(rid, safe=""))
        row = (out.get("refund") or {}) if code == 200 else {}
        status = str(row.get("status") or "").upper()
        if status in ("REJECTED", "FAILED"):
            failed += 1
        elif status:
            back += _money(row.get("amount_money"))
        else:
            raise SquareUnavailable(f"Square answered {code} for a refund")
    back = max(back, done)
    return {"back": back, "full": back >= paid > 0, "failed": failed}


def _refunded(pay):
    """The whole payment went back (or is on its way). Part of it, or a refund Square turned
    down, is not a refund: the buyer still paid for the report."""
    return _refund_status(pay)["full"]


def _asked_cents(meta, plan):
    """What this order asked the buyer for. Orders from before the price was recorded fall
    back to today's price."""
    raw = str((meta or {}).get(PRICE_KEY) or "")
    if re.match(r"^[1-9][0-9]{2,5}$", raw) and int(raw) <= 100000:
        return int(raw)
    return plan_info(plan)["first_cents"]


def order_of_payment(payment_id):
    """The order id a payment belongs to, or "". """
    if not ORDER_RE.match(payment_id or ""):
        return ""
    code, out = _request("GET", "/v2/payments/" + urllib.parse.quote(payment_id))
    oid = ((out.get("payment") or {}).get("order_id") or "") if code == 200 else ""
    return oid if ORDER_RE.match(oid) else ""


def _amount_ok(pay, plan, meta):
    money = pay.get("amount_money") or {}
    return money.get("currency") == "USD" and _money(money) >= _asked_cents(meta, plan)


def _plan_of(meta):
    p = (meta or {}).get("plan") or "checkup"
    return p if p in PLANS else None


def _invoice_payment(sub, cust, loc):
    """The COMPLETED payment of a subscription's FIRST invoice, when that invoice is plainly
    this subscription's and was paid; else None.

    Square lists a subscription's invoice_ids newest first, so the first invoice is the last
    id. Checked: the invoice names this subscription, our location and this customer, its
    status is PAID (or since refunded), and its order's payment is COMPLETED at our location."""
    ids = sub.get("invoice_ids") or []
    if not isinstance(ids, list) or not ids or not INVOICE_RE.match(str(ids[-1])):
        return None
    code, out = _request("GET", "/v2/invoices/" + urllib.parse.quote(str(ids[-1]), safe=""))
    inv = (out.get("invoice") or {}) if code == 200 else {}
    rec = (inv.get("primary_recipient") or {}).get("customer_id")
    if (inv.get("subscription_id") != sub.get("id") or inv.get("location_id") != loc
            or str(inv.get("status") or "").upper() not in PAID_INVOICE or rec != cust
            or not ORDER_RE.match(inv.get("order_id") or "")):
        return None
    code, out = _request("GET", "/v2/orders/" + urllib.parse.quote(inv["order_id"]))
    order = (out.get("order") or {}) if code == 200 else {}
    if order.get("location_id") != loc:
        return None
    pay = _paid_payment(order)
    if not pay or pay.get("location_id", loc) != loc or pay.get("customer_id", cust) != cust:
        return None
    return pay


PENDING_MSG = ("Your payment is still being processed. Bank transfers can take a few business days. "
               "Keep this link: your report will be here once the payment has cleared.")


def get_paid_order(order_id, now=None):
    if not ORDER_RE.match(order_id or ""):
        raise PaymentError("This link is missing a valid payment reference.")
    _, _, loc = _cfg()
    code, out = _request("GET", "/v2/orders/" + urllib.parse.quote(order_id))
    if code == 404:
        raise NotOurs("We couldn't find a payment for this link.")
    if code != 200:
        raise SquareUnavailable(f"Square answered {code}")
    order = out.get("order") or {}
    meta = order.get("metadata") or {}
    plan = _plan_of(meta)
    if order.get("location_id") != loc or meta.get("apex") != MARKER or not plan:
        raise NotOurs("This payment reference is not for this site.")
    outcome = _outcome(meta.get(OUTCOME_KEY))
    pending = []
    pay, via, found_sub = _paid_payment(order, pending), "checkout", None
    if not pay and plan == "monitor":
        # Unconfirmed: Square may charge the first month on an invoice of its own rather
        # than on the link's order. Accept that only when everything lines up.
        cust = order.get("customer_id") or ""
        if ORDER_RE.match(cust):
            found_sub = _pair_for(loc, cust, _search_subscriptions([cust]), order, {})
            # (an unfinished refund still has to find its payment after the subscription ended)
            if found_sub and (subscription_is_current(found_sub, now) or outcome["refund_wanted"]):
                pay, via = _invoice_payment(found_sub, cust, loc), "invoice"
    if not pay and pending:
        raise PaymentPending(PENDING_MSG)
    if not pay:
        raise NotPaidYet("We couldn't find a completed payment for this link.")
    if not _amount_ok(pay, plan, meta):
        if pending:                          # the rest is on its way
            raise PaymentPending(PENDING_MSG)
        raise WrongAmount("We received a payment for this order, but not its full price. Write to us and we'll sort it out.")
    website = (meta.get("website") or "").strip()
    if not website:
        raise PaymentError("No website was entered at checkout.")
    amount = _money(pay.get("amount_money"))
    parts = [dict(_refund_status(p), id=p.get("id"), amount=_money(p.get("amount_money"))) for p in pay["parts"]]
    back = {k: sum(p[k] for p in parts) for k in ("back", "failed")}
    created = _parse_time(pay.get("created_at"))
    cust = pay.get("customer_id") or order.get("customer_id") or ""
    pinned = meta.get("apex_subscription_id") or ""
    if via == "invoice" and not pinned:
        if _set_meta(order_id, {"apex_subscription_id": found_sub["id"]}):
            pinned = found_sub["id"]
    paid = {"order_id": order_id, "website": website, "payment_id": pay.get("id"),
            "amount": amount, "created": created, "buyer_email": _email_for(pay, cust),
            "refunded": back["back"] >= amount > 0, "refunded_cents": back["back"], "failed_refunds": back["failed"],
            "parts": parts,
            **outcome, "plan": plan,
            "customer_id": cust,
            "order_created": _parse_time(order.get("created_at")) or created,
            "pinned_subscription": pinned,
            "ready_mailed": meta.get(MAILED_KEY) == "1", "trouble_mailed": meta.get(MAILED_KEY) == "trouble",
            "none_mailed": meta.get(MAILED_KEY) == "none",
            "monitor_state": decode_monitor_state(meta.get(MON_KEY)),
            "paid_via": via}
    # a refund the buyer asked for and hasn't got never expires: they are still owed
    owed = outcome["refund_wanted"] and not paid["refunded"]
    if (now or time.time()) - created > MAX_AGE_S and not owed:
        sub = subscription_for_order(paid, now=now) if plan == "monitor" else None
        if not sub or not sub["current"]:
            raise PaymentError("This report link has expired (links work for 30 days after purchase).")
    return paid


def _refund_key(paid, cents, part=None):
    """The same for every retry of one refund (also from another server), new once an attempt was
    turned down or the amount changed. Square answers a repeated key with the first answer. part: which
    payment, when the order was paid in several."""
    what = "|".join(str(x) for x in (paid["order_id"], paid.get("refund_attempt") or 0,
                                     (part or paid).get("failed" if part else "failed_refunds") or 0, cents)
                    + ((part["id"],) if part else ()))
    return "apex-refund-" + hashlib.sha256(what.encode()).hexdigest()[:32]


def refund(paid):
    """Refund what is left of the payment. Returns 'succeeded' or 'pending'. Raises
    RefundFailed when Square says no money will move, SquareUnavailable when we can't tell
    (press again: the same refund is never made twice). Needs a claim_refund made just before.
    An order paid in several payments gets each of them back. RefundHalfway: some went back and the rest was
    turned down, so this order may never get its report again and a person has to finish it."""
    parts = paid.get("parts") or [{"id": paid.get("payment_id"), "amount": paid["amount"],
                                   "back": paid.get("refunded_cents") or 0, "failed": paid.get("failed_refunds") or 0}]
    if not all(p["id"] and ORDER_RE.match(p["id"]) for p in parts):
        raise PaymentError("This payment can't be refunded automatically.")
    got = []
    for p in parts:
        left = int(p["amount"]) - int(p["back"])
        if left <= 0:
            continue
        try:
            got.append(_refund_part(paid, p["id"], left, _refund_key(paid, left, p if len(parts) > 1 else None)))
        except RefundFailed:
            if len(parts) > 1 and (got or any(x["back"] for x in parts)):
                raise RefundHalfway() from None
            raise
    return "pending" if "pending" in got else "succeeded"


def _refund_part(paid, pid, cents, key):
    if time.monotonic() - paid.get("claimed", float("-inf")) > CLAIM_USE_S:
        raise SquareUnavailable("no fresh claim_refund for this order")
    body = {"idempotency_key": key,
            "payment_id": pid,
            "amount_money": {"amount": cents, "currency": "USD"},
            "reason": "Website could not be checked (automatic refund)"}
    code, out = _request("POST", "/v2/refunds", body)
    if code == 200:
        st = ((out.get("refund") or {}).get("status") or "").upper()
        if st == "COMPLETED":
            return "succeeded"
        if st in ("FAILED", "REJECTED"):
            raise RefundFailed(st.lower())
        return "pending"
    errs = _error_codes(out)
    if code not in (401, 403, 408):            # Square said no. Is it because the money already went back?
        got, now = _request("GET", "/v2/payments/" + urllib.parse.quote(pid))
        if got != 200:
            raise SquareUnavailable(f"Square answered {got}")
        if _refunded(now.get("payment") or {}):
            return "succeeded"
        raise RefundFailed(",".join(sorted(x for x in errs if x)) or str(code))
    raise SquareUnavailable(f"refund failed ({code} {','.join(sorted(x for x in errs if x))})")


# ---------------------------------------------------------------- subscriptions

def _sub_public(s, now=None):
    return {"id": s.get("id"), "status": s.get("status") or "",
            "start_date": s.get("start_date"), "charged_through_date": s.get("charged_through_date"),
            "canceled_date": s.get("canceled_date"), "current": subscription_is_current(s, now)}


def _catalog_object(oid):
    """The catalog object, or {} when Square says there is none. Anything else: SquareUnavailable."""
    code, out = _request("GET", "/v2/catalog/object/" + urllib.parse.quote(oid))
    if code not in (200, 404):
        raise SquareUnavailable(f"Square answered {code}")
    return (out.get("object") or {}) if code == 200 else {}


_variation_cache = {}                  # variation id -> is it one of our monitoring plans?


def _our_variation(vid):
    """True for the plan variation on sale now and for every earlier one create_monitor_plan()
    made. Square keeps subscribers on the variation they bought, so after a price change (or
    with monitoring off sale) their variation is no longer the configured one."""
    if not CATALOG_ID_RE.match(vid or ""):
        return False
    if vid == monitor_variation_id():
        return True
    if vid not in _variation_cache:                 # only a real answer is remembered
        ours = False
        obj = _catalog_object(vid)
        plan = (obj.get("subscription_plan_variation_data") or {}).get("subscription_plan_id") or ""
        if obj.get("type") == "SUBSCRIPTION_PLAN_VARIATION" and CATALOG_ID_RE.match(plan):
            ours = (_catalog_object(plan).get("subscription_plan_data") or {}).get("name") == MONITOR_PLAN_NAME
        _variation_cache[vid] = ours
    return _variation_cache[vid]


def _search_subscriptions(customer_ids=None, info=None, pinned=""):
    """Every subscription of OUR monitoring plans at OUR location (optionally for some
    customers), whatever its status. pinned: a subscription id one of our own orders already
    names; it is ours whatever its plan is called now. info["truncated"] is set when the page
    cap was hit."""
    _, _, loc = _cfg()
    filt = {"location_ids": [loc]}
    if customer_ids:
        filt["customer_ids"] = list(customer_ids)[:100]
    cursor, subs = None, []
    for _ in range(MAX_PAGES):
        body = {"limit": 200, "query": {"filter": filt}}
        if cursor:
            body["cursor"] = cursor
        code, out = _request("POST", "/v2/subscriptions/search", body)
        if code != 200:
            raise SquareUnavailable(f"Square answered {code}")
        for s in out.get("subscriptions") or []:
            if (s.get("location_id") == loc and ORDER_RE.match(s.get("id") or "")
                    and ((pinned and s["id"] == pinned) or _our_variation(s.get("plan_variation_id")))):
                subs.append(s)
        cursor = out.get("cursor")
        if not cursor:
            break
    else:
        if cursor and info is not None:
            info["truncated"] = True
    return subs


def _search_orders(location, *, customer_ids=None, created_from=None, created_to=None, info=None):
    """Orders at our location carrying our marker (SearchOrders, newest first)."""
    filt = {}
    if customer_ids:
        filt["customer_filter"] = {"customer_ids": list(customer_ids)[:10]}
    if created_from is not None:
        filt["date_time_filter"] = {"created_at": {"start_at": _iso(created_from),
                                                   "end_at": _iso(created_to or time.time())}}
    cursor, found = None, []
    for _ in range(MAX_PAGES):
        body = {"location_ids": [location], "limit": 500,
                "query": {"filter": filt, "sort": {"sort_field": "CREATED_AT", "sort_order": "DESC"}}}
        if cursor:
            body["cursor"] = cursor
        code, out = _request("POST", "/v2/orders/search", body)
        if code != 200:
            raise SquareUnavailable(f"Square answered {code}")
        for o in out.get("orders") or []:
            if (o.get("metadata") or {}).get("apex") == MARKER and ORDER_RE.match(o.get("id") or ""):
                found.append(o)
        cursor = out.get("cursor")
        if not cursor:
            break
    else:
        if cursor and info is not None:
            info["truncated"] = True
    return found


def _our_orders(order_ids):
    """{order_id: order} for those of these orders that carry our marker."""
    _, _, loc = _cfg()
    ids = sorted({i for i in order_ids if isinstance(i, str) and ORDER_RE.match(i)})
    found = {}
    for n in range(0, len(ids), 100):
        code, out = _request("POST", "/v2/orders/batch-retrieve", {"location_id": loc, "order_ids": ids[n:n + 100]})
        if code != 200:
            raise SquareUnavailable(f"Square answered {code}")
        for o in out.get("orders") or []:
            if (o.get("location_id") == loc and (o.get("metadata") or {}).get("apex") == MARKER
                    and ORDER_RE.match(o.get("id") or "")):
                found[o["id"]] = o
    return found


def _pay_of(order, cache):
    oid = order.get("id")
    if oid not in cache:
        cache[oid] = _paid_payment(order)
    return cache[oid]


def _order_time(order, pay):
    """When the buyer paid: the payment's created_at. An order with no payment of its own
    (see _invoice_payment) falls back to when Square last touched the order."""
    if pay:
        return _parse_time(pay.get("created_at"))
    for k in ("closed_at", "updated_at", "created_at"):
        t = _parse_time(order.get(k)) if order.get(k) else 0
        if t:
            return t
    return 0


def _pair(orders, subs, times):
    """{order_id: subscription} for one customer's monitor orders and subscriptions.

    Pass ALL the customer's subscriptions (any status), so an old cancelled one keeps its
    own order and can't leave its order free to grab a newer subscription.
    An order that already names its subscription (metadata apex_subscription_id) keeps it.
    The rest pair only when exactly one free subscription was created within PAIR_SLACK_S
    of the order's payment AND that subscription fits no other free order. Anything else is
    ambiguous: no pair (and so nothing is pinned)."""
    by_id = {s["id"]: s for s in subs}
    pairs, claimed = {}, set()
    for o in orders:
        sid = (o.get("metadata") or {}).get("apex_subscription_id")
        if sid in by_id and sid not in claimed:
            pairs[o["id"]] = by_id[sid]
            claimed.add(sid)
    free_orders = [o for o in orders if o["id"] not in pairs]
    free_subs = [s for s in subs if s["id"] not in claimed]

    def fits(o, s):
        t = times.get(o["id"]) or 0
        st = _parse_time(s.get("created_at"))
        return bool(t and st) and abs(st - t) <= PAIR_SLACK_S

    for o in free_orders:
        cands = [s for s in free_subs if fits(o, s)]
        if len(cands) != 1:
            continue
        if sum(1 for o2 in free_orders if fits(o2, cands[0])) != 1:
            continue
        pairs[o["id"]] = cands[0]
    return pairs


def _monitor_orders(orders):
    return [o for o in orders if _plan_of(o.get("metadata")) == "monitor"]


def _customer_monitor_orders(loc, cust, subs, cache):
    """This customer's monitor orders. Square may leave customer_id off a payment-link
    order (it's on the payment), so when the customer filter finds none we look at our
    monitor orders made in the days before the subscriptions started and keep those that
    name this customer on the order or on its payment."""
    orders = _monitor_orders(_search_orders(loc, customer_ids=[cust]))
    if orders:
        return orders
    times = [_parse_time(s.get("created_at")) for s in subs if s.get("created_at")]
    if not times:
        return []
    near = _monitor_orders(_search_orders(loc, created_from=min(times) - PAIR_WINDOW_S,
                                          created_to=max(times) + 3600))
    return [o for o in near if o.get("customer_id") == cust or (_pay_of(o, cache) or {}).get("customer_id") == cust]


def _pair_for(loc, cust, subs, order, cache):
    """The subscription that unambiguously belongs to this order, or None."""
    if not subs:
        return None
    orders = _customer_monitor_orders(loc, cust, subs, cache)
    if not any(o.get("id") == order.get("id") for o in orders):
        orders.append(order)
    times = {o["id"]: _order_time(o, _pay_of(o, cache)) for o in orders}
    return _pair(orders, subs, times).get(order.get("id"))


def subscription_for_order(paid, now=None):
    """{"id","status","start_date","charged_through_date","canceled_date","current"} or None.

    Only for "monitor" orders. Square does not tie a payment-link subscription to its
    order, so we pair by customer + payment time and pin the result on the order (best
    effort). An ambiguous pairing returns None and pins nothing. current: see
    subscription_is_current."""
    if (paid or {}).get("plan") != "monitor":
        return None
    cust = paid.get("customer_id") or ""
    if not ORDER_RE.match(cust) or not ORDER_RE.match(paid.get("order_id") or ""):
        return None
    _, _, loc = _cfg()
    pinned = paid.get("pinned_subscription") or ""
    subs = _search_subscriptions([cust], pinned=pinned)
    if not subs:
        return None
    if pinned:
        for s in subs:
            if s["id"] == pinned:
                return _sub_public(s, now)
    code, out = _request("GET", "/v2/orders/" + urllib.parse.quote(paid["order_id"]))
    if code != 200:
        return None
    order = out.get("order") or {}
    s = _pair_for(loc, cust, subs, order, {})
    if not s:
        return None
    _pin(order, s["id"])
    return _sub_public(s, now)


def _pin(order, sub_id):
    """Best effort: remember the pairing on the order, so later lookups never re-guess."""
    if (order.get("metadata") or {}).get("apex_subscription_id"):
        return
    _set_meta(order.get("id"), {"apex_subscription_id": sub_id})


def _email_for(pay, customer_id):
    """The address on the payment, or when it has none, the one on Square's customer profile.
    Can't tell because Square is down: raises, so nobody decides there is no address."""
    email = ((pay or {}).get("buyer_email_address") or "").strip()
    if not email and ORDER_RE.match(customer_id or ""):
        code, out = _request("GET", "/v2/customers/" + urllib.parse.quote(customer_id))
        if code >= 500 or code == 429:
            raise SquareUnavailable(f"Square answered {code}")
        if code == 200:
            email = ((out.get("customer") or {}).get("email_address") or "").strip()
    return email if EMAIL_RE.match(email) else ""


def monitored_sites(now=None):
    """[{"subscription_id","customer_id","order_id","website","email","state"}] for every
    CURRENT subscription (ACTIVE and charged through today) of our monitoring plans at our
    location that pairs unambiguously with one of our monitor orders whose first payment
    covered the first-month price and was not refunded.

    Pairing uses ALL of a customer's subscriptions, the same way subscription_for_order
    does, so both always agree. email is "" when Square has none for the buyer.
    state is the order's monitoring state (see decode_monitor_state)."""
    _, _, loc = _cfg()
    by_cust = {}
    for s in _search_subscriptions():
        if ORDER_RE.match(s.get("customer_id") or ""):
            by_cust.setdefault(s["customer_id"], []).append(s)
    out = []
    for cust, subs in by_cust.items():
        if not any(subscription_is_current(s, now) for s in subs):
            continue
        try:
            _monitored_by(cust, subs, loc, now, out)
        except Exception as e:           # one customer we can't read must not stop everyone else's check
            sys.stderr.write(f"monitoring: one customer could not be read this time ({type(e).__name__})\n")
    return out


def _monitored_by(cust, subs, loc, now, out):
    """One customer's rows for monitored_sites, added to out."""
    cache = {}
    orders = _customer_monitor_orders(loc, cust, subs, cache)
    times = {o["id"]: _order_time(o, _pay_of(o, cache)) for o in orders}
    pairs = _pair(orders, subs, times)
    for o in orders:
        s = pairs.get(o["id"])
        meta = o.get("metadata") or {}
        website = (meta.get("website") or "").strip()
        if not s or not website or not subscription_is_current(s, now):
            continue
        try:
            pay = _pay_of(o, cache) or _invoice_payment(s, cust, loc)
            if not pay or not _amount_ok(pay, "monitor", meta) or _refunded(pay):
                continue
            email = _email_for(pay, cust)
        except SquareUnavailable:            # one order we can't read must not stop the others
            sys.stderr.write("monitoring: one order could not be read this time\n")
            continue
        out.append({"subscription_id": s["id"], "customer_id": cust, "order_id": o["id"],
                    "website": website, "email": email,
                    "state": decode_monitor_state(meta.get(MON_KEY))})


SETTLE_S = 120                 # Square's own notice gets this long to start a report first
OWED_DAYS = 35                 # how far back we look for people who are owed a report or an email
REFUND_DAYS = 180              # ...and, now and then, for a refund that never got through
ODD_MONEY_S = 3600             # money that isn't the full price: the rest gets this long to come in


def unfinished_orders(now=None, days=OWED_DAYS, info=None):
    """[{"order_id", "kind", "website", "created", "amount"}]: paid orders whose buyer is still owed
    something, read from Square, so it works after any restart or wiped disk. kind:
      "report"  neither the report nor an email about it reached the buyer
      "email"   they opened the report (in the last 7 days) but never got the email with the link
      "refund"  they asked for their money back, and it isn't on its way
    days: how many days of payments to read; only refunds are looked for past OWED_DAYS.
    info, when given, gets: "paid" (every paid order of ours we read), "again" (when something that is
    still too fresh to touch is due, or None), "truncated" (Square had more payments than we
    read), "sales" ({order_id: when it was paid}, for the same orders as "paid") and "hand" (rows only a person
    can settle, with "why": "closed", "late", "short": less than the price came in, or "twice": more did).
    It costs a request per 100 payments, one per 100 orders and one for subscriptions; more only
    for people who are owed something. A page is reduced to what is ours before the next one is read, so
    a busy shop's other sales take no memory."""
    now = now or time.time()
    _, _, loc = _cfg()
    info = {} if info is None else info
    info.update(paid=[], sales={}, again=None, hand=[], truncated=False)
    ours, money, unfinished = {}, {}, set()
    for page in _payment_pages(now - days * 86400, now, info=info, pages=MAX_PAYMENT_PAGES):
        got = {}
        for pay in page:
            if pay.get("order_id") and pay.get("status") in ("COMPLETED", "PENDING", "APPROVED"):
                got.setdefault(pay["order_id"], []).append(pay)
        for oid, o in _our_orders(got).items():
            ours[oid] = {k: o[k] for k in ORDER_KEEP if o.get(k)}
            unfinished.update(p["order_id"] for p in got[oid] if p["status"] != "COMPLETED")
            money.setdefault(oid, []).extend(p for p in got[oid] if p["status"] == "COMPLETED")
    pairs = [(o, _as_one(money[oid])) for oid, o in ours.items() if money[oid]]
    try:
        pairs += _paid_by_invoice(loc, now, pairs)
    except SquareUnavailable:                # everyone else still gets what they are owed
        sys.stderr.write("sweep: could not read the subscriptions this time\n")
    out = []
    for order, pay in pairs:
        try:
            info["paid"].append(order["id"])
            info["sales"][order["id"]] = _parse_time(pay.get("created_at"))
            why = _odd_money(order, pay, now)
            if why and order["id"] not in unfinished and not info["truncated"]:
                info["hand"].append(dict(_row(order, pay), kind="", why=why))
            row = _owed_to(order, pay, now, info)
        except Exception as e:               # one odd order must not hide the others
            sys.stderr.write(f"sweep: an order could not be read ({type(e).__name__})\n")
            continue
        if row:
            out.append(row)
    return out


ORDER_KEEP = ("id", "state", "customer_id", "created_at", "metadata")


def _row(o, pay):
    return {"order_id": o["id"], "created": _parse_time(pay.get("created_at")),
            "website": ((o.get("metadata") or {}).get("website") or "").strip(), "amount": _money(pay.get("amount_money")),
            "currency": (pay.get("amount_money") or {}).get("currency") or ""}


def _odd_money(o, pay, now):
    """"short" when what came in for this order isn't its full price in USD, "twice" when several payments
    are more than it, else "". Only when the order says what it asked, the owner hasn't closed it, and the money
    is still here; and not at the far end of what we read, where a part of the money may be out of sight."""
    meta, age = o.get("metadata") or {}, now - _parse_time(pay.get("created_at"))
    plan = _plan_of(meta)
    if (not plan or not meta.get(PRICE_KEY) or not ODD_MONEY_S < age < (OWED_DAYS - 1) * 86400
            or str(o.get("state") or "").upper() in ("COMPLETED", "CANCELED")):
        return ""
    enough = _amount_ok(pay, plan, meta)
    if enough and (len(pay["parts"]) < 2 or _money(pay["amount_money"]) <= _asked_cents(meta, plan)):
        return ""
    back = _refund_status(pay)
    if back["full"] or (enough and _money(pay["amount_money"]) - back["back"] <= _asked_cents(meta, plan)):
        return ""
    return "twice" if enough else "short"


def _owed_to(o, pay, now, info):
    """The row for unfinished_orders, or None. See there for info."""
    meta = o.get("metadata") or {}
    plan = _plan_of(meta)
    if not plan or not _amount_ok(pay, plan, meta) or _money(pay.get("refunded_money")) >= _money(pay.get("amount_money")):
        return None
    created = _parse_time(pay.get("created_at"))
    age, did, mailed = now - created, _outcome(meta.get(OUTCOME_KEY)), meta.get(MAILED_KEY) or ""
    due = created + SETTLE_S
    if did["refund_started"] or (did["refund_wanted"] and mailed != "1"):   # ("1": their site came back, and so did the report)
        kind = "refund"
        if did["refund_started"]:
            due = did["refund_at"] + CLAIM_LEASE_S            # a claim this young may be in use right now
    elif did["delivered"]:
        kind = "email" if mailed not in ("1", "none") and age < 7 * 86400 else ""
    else:
        kind = "report" if not mailed and age < OWED_DAYS * 86400 else ""
    if kind in ("report", "email") and _mailing(meta)[0]:
        due = max(due, _mailing(meta)[1] + MAIL_LEASE_S)
    if not kind or (pay.get("refund_ids") and _is_going_back(pay)):
        return None
    row = dict(_row(o, pay), kind=kind)
    if str(o.get("state") or "").upper() in ("COMPLETED", "CANCELED"):
        if kind != "email":                  # we can't write on it, so nothing we do for it would be remembered
            info["hand"].append(dict(row, why="closed"))
    elif kind == "report" and age > MAX_AGE_S:
        info["hand"].append(dict(row, why="late"))            # its link no longer works
    elif now < due:
        info["again"] = min(info["again"] or due, due)
    else:
        return row
    return None


def _is_going_back(pay):
    """The whole payment is refunded or on its way back, also while Square still calls it PENDING."""
    try:
        return _refunded(pay)
    except SquareUnavailable:
        return False


def _paid_by_invoice(loc, now, pairs):
    """[(order, payment)] of the monitoring orders whose first month Square charged on an invoice of its
    own (see _invoice_payment), so that no payment leads to them. Goes by the subscriptions, and
    only looks closer when a customer has more new ones than monitoring orders we already have."""
    have = {}
    for o, pay in pairs:
        if _plan_of(o.get("metadata")) == "monitor":
            cust = pay.get("customer_id") or o.get("customer_id")
            have.setdefault(cust, set()).add(o["id"])
    by_cust = {}
    for s in _search_subscriptions():
        if ORDER_RE.match(s.get("customer_id") or ""):
            by_cust.setdefault(s["customer_id"], []).append(s)
    out = []
    for cust, subs in by_cust.items():
        known = have.get(cust, set())
        if sum(now - _parse_time(s.get("created_at")) < OWED_DAYS * 86400 for s in subs) <= len(known):
            continue
        try:
            cache = {}
            orders = _customer_monitor_orders(loc, cust, subs, cache)
            subs_of = _pair(orders, subs, {o["id"]: _order_time(o, _pay_of(o, cache)) for o in orders})
            for o in orders:
                if o["id"] in subs_of and o["id"] not in known and not _pay_of(o, cache):
                    pay = _invoice_payment(subs_of[o["id"]], cust, loc)
                    if pay:
                        out.append((o, pay))
        except SquareUnavailable:
            sys.stderr.write("sweep: a subscription could not be read this time\n")
    return out


def subscriber_orders(now=None):
    """The ids of our monitoring orders that may belong to a current subscriber, however old. Only good
    for recognising a visitor: whether an order is paid and current is always asked again."""
    _, _, loc = _cfg()
    subs = [s for s in _search_subscriptions() if subscription_is_current(s, now)]
    custs = [c for c in dict.fromkeys(s.get("customer_id") or "" for s in subs) if ORDER_RE.match(c)]
    orders, named = [], set()
    for n in range(0, len(custs), 10):
        for o in _monitor_orders(_search_orders(loc, customer_ids=custs[n:n + 10])):
            orders.append(o)
            named.add(o.get("customer_id"))
    spans = []                               # Square may leave the customer off the order: then go by the time
    for t in sorted(_parse_time(s.get("created_at")) for s in subs if s.get("customer_id") not in named):
        if spans and t - PAIR_WINDOW_S <= spans[-1][1]:
            spans[-1][1] = t + 3600
        else:
            spans.append([t - PAIR_WINDOW_S, t + 3600])
    for begin, end in spans:
        orders += _monitor_orders(_search_orders(loc, created_from=begin, created_to=end))
    return list(dict.fromkeys(o["id"] for o in orders))


def configured():
    try:
        _cfg()
        return True
    except SquareUnavailable:
        return False


def ping():
    """True when Square answers with our token and our location is active. Never raises."""
    try:
        _, _, loc = _cfg()
        code, out = _request("GET", "/v2/locations/" + urllib.parse.quote(loc))
    except SquareUnavailable:
        return False
    return code == 200 and (out.get("location") or {}).get("status", "ACTIVE") == "ACTIVE"


def cancel_subscription(subscription_id, pinned=""):
    """{"status": ..., "ends": "YYYY-MM-DD" | None}. Square cancels at the end of the paid
    period: the status stays ACTIVE until then and canceled_date says when it ends.
    Refuses (PaymentError) a subscription that isn't one of our plans at our location, unless
    it is the one our own order names (pinned)."""
    if not ORDER_RE.match(subscription_id or ""):
        raise PaymentError("This subscription reference isn't valid.")
    _, _, loc = _cfg()
    path = "/v2/subscriptions/" + urllib.parse.quote(subscription_id)
    code, out = _request("GET", path)
    if code == 404:
        raise PaymentError("We couldn't find that subscription.")
    if code != 200:
        raise SquareUnavailable(f"Square answered {code}")
    s = out.get("subscription") or {}
    if s.get("location_id") != loc or not (subscription_id == pinned or _our_variation(s.get("plan_variation_id"))):
        raise PaymentError("This subscription is not for this site.")
    if s.get("canceled_date") or s.get("status") not in ("ACTIVE", "PENDING", "PAUSED"):
        return {"status": s.get("status") or "", "ends": s.get("canceled_date")}
    code, out = _request("POST", path + "/cancel", {})
    if code != 200:
        raise SquareUnavailable(f"Square answered {code}")
    s = out.get("subscription") or {}
    return {"status": s.get("status") or "", "ends": s.get("canceled_date")}


# ---------------------------------------------------------------- numbers for the owner

def _payment_pages(begin, end, info=None, pages=None):
    """The payments at our location, newest first, a page (up to 100) at a time and slim."""
    _, _, loc = _cfg()
    cursor = None
    for _ in range(pages or MAX_PAGES * 5):
        q = {"begin_time": _iso(begin), "end_time": _iso(end), "location_id": loc,
             "limit": "100", "sort_order": "DESC"}
        if cursor:
            q["cursor"] = cursor
        code, out = _request("GET", "/v2/payments?" + urllib.parse.urlencode(q))
        if code != 200:
            raise SquareUnavailable(f"Square answered {code}")
        page, cursor = [_slim(p) for p in out.get("payments") or []], out.get("cursor")
        del out
        yield page
        if not cursor:
            return
    if info is not None:
        info["truncated"] = True


def _host(website):
    try:
        return (urllib.parse.urlsplit(website).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def _variation_phases(obj):
    """[{"ordinal","cadence","periods","type","cents"}] of a SUBSCRIPTION_PLAN_VARIATION, in order."""
    phases = ((obj.get("subscription_plan_variation_data") or {}).get("phases")) or []
    out = []
    for i, p in enumerate(phases):
        pricing = p.get("pricing") or {}
        pm = pricing.get("price_money") or pricing.get("price") or {}
        if not pm and p.get("recurring_price_money"):          # older plans keep the price here
            pm = p["recurring_price_money"]
        out.append({"ordinal": p.get("ordinal", i), "cadence": p.get("cadence"), "periods": p.get("periods"),
                    "type": pricing.get("type") or ("STATIC" if pm else None), "cents": pm.get("amount")})
    out.sort(key=lambda x: x["ordinal"] if isinstance(x["ordinal"], int) else 0)
    return out


def _renewal_cents(variation_id):
    """What our plan charges every month once it settles: the price of its last phase, read
    from Square's catalog (not from env). Raises SquareUnavailable when it can't be read."""
    code, out = _request("GET", "/v2/catalog/object/" + urllib.parse.quote(variation_id))
    phases = _variation_phases((out.get("object") or {}) if code == 200 else {})
    cents = phases[-1]["cents"] if phases else None
    if not isinstance(cents, int) or cents <= 0:
        raise SquareUnavailable("could not read the monitoring plan's price from Square")
    return cents


def sales_summary(days=30, now=None):
    """Sales of OUR checkout orders over the last `days` days, read from Square.

    Counts each order of ours with COMPLETED USD payments created in the window.
    Monthly renewals are charged by Square's subscription billing on orders we didn't
    make, so they are not in gross; they show up as active_subscriptions / mrr_cents.
    active_subscriptions: current subscriptions (ACTIVE, charged through today) that will
    renew; cancelling: current ones already scheduled to end. mrr_cents: what the active
    ones renew at, from each one's price override or the plan's catalog price.
    truncated: True when a page cap was hit, so the numbers may be low.
    recent: newest 20, site = hostname only (never emails or ids); refunded = money was
    actually refunded (refunded_money > 0)."""
    days = max(1, min(int(days), 366))
    now = now or time.time()
    info = {"truncated": False}
    orders, money = {}, {}
    for page in _payment_pages(now - days * 86400, now, info=info):
        page = [p for p in page if p.get("status") == "COMPLETED"]
        found = _our_orders(p.get("order_id") for p in page)
        orders.update(found)
        for p in page:
            if p.get("order_id") in found:
                money.setdefault(p["order_id"], []).append(p)
    by_plan = {p: {"count": 0, "gross_cents": 0} for p in PLANS}
    gross = refunded = count = 0
    recent = []
    for oid, o in orders.items():
        pay, plan = _as_one(money[oid]), _plan_of(o.get("metadata"))
        if not plan or pay["amount_money"].get("currency") != "USD":
            continue
        amt = _money(pay["amount_money"])
        ref = max(0, min(amt, _money(pay.get("refunded_money"))))
        count += 1
        gross += amt
        refunded += ref
        by_plan[plan]["count"] += 1
        by_plan[plan]["gross_cents"] += amt
        recent.append({"created": pay.get("created_at") or "", "plan": plan, "amount_cents": amt,
                       "site": _host((o.get("metadata") or {}).get("website") or ""),
                       "refunded": ref > 0})
    recent.sort(key=lambda r: _parse_time(r["created"]), reverse=True)
    current = [s for s in _search_subscriptions(info=info) if subscription_is_current(s, now)]
    active = [s for s in current if not s.get("canceled_date")]
    mrr, renew = 0, {}
    for s in active:
        over = (s.get("price_override_money") or {}).get("amount")
        if over is not None:
            mrr += int(over)
            continue
        v = s.get("plan_variation_id")
        if v not in renew:             # each subscriber pays the price of the plan they bought
            renew[v] = _renewal_cents(v)
        mrr += renew[v]
    return {"days": days, "orders": count, "gross_cents": gross, "refunded_cents": refunded,
            "net_cents": gross - refunded, "by_plan": by_plan,
            "active_subscriptions": len(active), "cancelling": len(current) - len(active),
            "mrr_cents": mrr, "truncated": info["truncated"], "recent": recent[:20]}


EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}$")


def find_orders(email, now=None, max_pages=5):
    """[{order_id, website, created}] paid by this email in the last 30 days, newest first."""
    if not EMAIL_RE.match(email or ""):
        raise PaymentError("Enter the email address you paid with.")
    _, _, loc = _cfg()
    begin = datetime.fromtimestamp((now or time.time()) - MAX_AGE_S, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cursor, hits, profiles = None, [], None
    for _ in range(max_pages):
        q = {"begin_time": begin, "location_id": loc, "limit": "100", "sort_order": "DESC"}
        if cursor:
            q["cursor"] = cursor
        code, out = _request("GET", "/v2/payments?" + urllib.parse.urlencode(q))
        if code != 200:
            raise SquareUnavailable(f"Square answered {code}")
        for pay in out.get("payments") or []:
            if pay.get("status") != "COMPLETED" or not ORDER_RE.match(pay.get("order_id") or ""):
                continue
            typed = (pay.get("buyer_email_address") or "").strip().lower()
            if not typed and ORDER_RE.match(pay.get("customer_id") or ""):
                if profiles is None:         # no address on this payment: go by the customer profile
                    profiles = _customers_by_email(email)
                typed = email.lower() if pay["customer_id"] in profiles else ""
            if typed != email.lower():
                continue
            hits.append(pay["order_id"])
        cursor = out.get("cursor")
        if not cursor:
            break
    found = []
    for oid in list(dict.fromkeys(hits))[:10]:
        try:
            p = get_paid_order(oid, now=now)
        except PaymentError:
            continue
        if not p["refunded"]:
            found.append({"order_id": oid, "website": p["website"], "created": p["created"]})
    found.sort(key=lambda x: -x["created"])
    return found


def _customers_by_email(email):
    """Customer ids whose profile email is this address (SearchCustomers, exact match).
    Square doesn't say whether "exact" ignores case, so a lower-case search runs too and
    every hit is re-checked here without regard to case."""
    ids = []
    for q in dict.fromkeys([email, email.lower()]):
        cursor = None
        for _ in range(3):
            body = {"limit": 100, "query": {"filter": {"email_address": {"exact": q}}}}
            if cursor:
                body["cursor"] = cursor
            code, out = _request("POST", "/v2/customers/search", body)
            if code != 200:
                raise SquareUnavailable(f"Square answered {code}")
            for c in out.get("customers") or []:
                cid = c.get("id") or ""
                if (ORDER_RE.match(cid) and (c.get("email_address") or "").strip().lower() == email.lower()
                        and cid not in ids):
                    ids.append(cid)
            cursor = out.get("cursor")
            if not cursor:
                break
    return ids[:20]


def find_monitor_orders(email, now=None):
    """[{order_id, website, created}] of Monthly Monitoring purchases by this email, newest
    first, with no 30-day limit: customer profiles with this email -> their subscriptions of
    our monitoring plans -> the order each one pairs with. Only orders whose report link works
    (get_paid_order accepts them: within 30 days, or the subscription is current) are listed.
    Refunded ones are kept, so the buyer can still reach the dashboard and cancel."""
    if not EMAIL_RE.match(email or ""):
        raise PaymentError("Enter the email address you paid with.")
    _, _, loc = _cfg()
    custs = _customers_by_email(email)
    if not custs:
        return []
    subs = _search_subscriptions(custs)
    found, seen = [], set()
    for cust in custs:
        mine = [s for s in subs if s.get("customer_id") == cust]
        if not mine:
            continue
        cache = {}
        orders = _customer_monitor_orders(loc, cust, mine, cache)
        times = {o["id"]: _order_time(o, _pay_of(o, cache)) for o in orders}
        pairs = _pair(orders, mine, times)
        for o in orders:
            if o["id"] not in pairs or o["id"] in seen:
                continue
            try:
                p = get_paid_order(o["id"], now=now)
            except PaymentError:
                continue
            seen.add(o["id"])
            paid_with = (p.get("buyer_email") or "").strip().lower()
            if paid_with and paid_with != email.strip().lower():
                continue        # the profile's address was changed since, or two people share a profile
            found.append({"order_id": o["id"], "website": p["website"], "created": p["created"]})
    found.sort(key=lambda x: -x["created"])
    return found[:10]


def verify_webhook(raw_body, signature_header):
    """True when Square signed this exact body for our notification URL."""
    key = os.environ.get("SQUARE_WEBHOOK_SIGNATURE_KEY", "")
    url = os.environ.get("SQUARE_WEBHOOK_URL", "")
    if not key or not url or not signature_header:
        return False
    if isinstance(raw_body, str):
        raw_body = raw_body.encode()
    mac = hmac.new(key.encode(), url.encode() + raw_body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(mac).decode(), signature_header.strip())


def paid_order_id_from_event(event):
    """The order id of a payment event whose payment is COMPLETED, else None."""
    if not isinstance(event, dict) or not str(event.get("type", "")).startswith("payment."):
        return None
    pay = (((event.get("data") or {}).get("object") or {}).get("payment")) or {}
    oid = pay.get("order_id") or ""
    return oid if pay.get("status") == "COMPLETED" and ORDER_RE.match(oid) else None


def event_kind(event):
    """(kind, id): ("payment_completed", order_id), ("subscription_changed", subscription_id),
    ("refund_failed", payment_id) or (None, None). Square sends subscription.created / subscription.updated, but may send
    nothing when a subscription simply reaches its canceled_date, so always re-read status."""
    oid = paid_order_id_from_event(event)
    if oid:
        return "payment_completed", oid
    if isinstance(event, dict) and event.get("type") in ("subscription.created", "subscription.updated"):
        data = event.get("data") or {}
        sid = (((data.get("object") or {}).get("subscription")) or {}).get("id") or data.get("id") or ""
        if isinstance(sid, str) and ORDER_RE.match(sid):
            return "subscription_changed", sid
    if isinstance(event, dict) and event.get("type") in ("refund.created", "refund.updated"):
        ref = (((event.get("data") or {}).get("object") or {}).get("refund")) or {}
        pid = ref.get("payment_id") or ""
        if str(ref.get("status") or "").upper() in ("FAILED", "REJECTED") and isinstance(pid, str) and ORDER_RE.match(pid):
            return "refund_failed", pid
    return None, None


# ---------------------------------------------------------------- setup (square_cli.py)

def _mask(v):
    v = str(v or "")
    return ("..." + v[-4:]) if len(v) > 8 else "set"


def _dollars(c):
    return f"${c / 100:,.2f}" if isinstance(c, int) else "an unknown price"


def check_setup():
    """[(status, message)] with status in OK / WARN / FAIL. Never includes a token or key,
    and never raises: anything Square says (or fails to say) becomes a FAIL line."""
    res = []
    try:
        _check_setup(res)
    except SquareUnavailable as e:
        res.append(("FAIL", f"could not reach Square ({e})"))
    except Exception as e:                       # a surprising answer must not end in a traceback
        res.append(("FAIL", f"Square gave an answer the check couldn't read ({type(e).__name__})"))
    return res


def _check_setup(res):
    env = env_name()
    res.append(("OK", f"SQUARE_ENV is {env}") if env else ("FAIL", "SQUARE_ENV must be sandbox or production"))
    tok = os.environ.get("SQUARE_ACCESS_TOKEN", "")
    res.append(("OK", "SQUARE_ACCESS_TOKEN is set") if tok else ("FAIL", "SQUARE_ACCESS_TOKEN is not set"))
    loc = os.environ.get("SQUARE_LOCATION_ID", "")
    res.append(("OK", f"SQUARE_LOCATION_ID is set ({_mask(loc)})") if loc else
               ("FAIL", "SQUARE_LOCATION_ID is not set"))
    over = os.environ.get("SQUARE_API_BASE", "").strip()
    if over and not _test_mode():
        if not over.lower().startswith("https://"):
            res.append(("FAIL", "SQUARE_API_BASE is set to a plain-http address; remove it (it's only for tests)"))
            return
        res.append(("WARN", "SQUARE_API_BASE is set but ignored (it's for tests); SQUARE_ENV picks Square's address"))
    prices = [(PLANS[p]["price_env"], plan_info(p)["cents"], p) for p in PLANS]
    prices.insert(2, ("MONITOR_FIRST_CENTS", plan_info("monitor")["first_cents"], "monitor first month"))
    for key, cents, what in prices:
        raw = os.environ.get(key)
        bad = raw is not None and raw.strip() != str(cents)
        res.append(("WARN" if bad else "OK", f"{what} price is {_dollars(cents)}"
                    + (f" ({key} is not usable, so the default is used)" if bad else "")))
    mon = plan_info("monitor")
    if mon["first_cents"] < plan_info("checkup")["cents"]:
        res.append(("WARN", "the first month of monitoring costs less than a Website Checkup, "
                            "so monitoring undercuts the Checkup"))
    if os.environ.get("SQUARE_WEBHOOK_SIGNATURE_KEY") and os.environ.get("SQUARE_WEBHOOK_URL") and webhook_problem():
        res.append(("FAIL", webhook_problem()))
    for k in ("SQUARE_WEBHOOK_SIGNATURE_KEY", "SQUARE_WEBHOOK_URL"):
        res.append(("OK", f"{k} is set") if os.environ.get(k) else
                   ("FAIL" if env == "production" else "WARN",
                    f"{k} is not set (" + ("so nothing is on sale" if env == "production" else
                                           "reports then start only when the buyer lands") + ")"))
    if not (tok and env and loc):
        res.append(("FAIL", "skipped the Square checks because settings above are missing"))
        return
    try:
        code, out = _request("GET", "/v2/locations")
    except SquareUnavailable as e:
        res.append(("FAIL", f"could not reach Square ({e})"))
        return
    if code == 401:
        other = "production" if env == "sandbox" else "sandbox"
        res.append(("FAIL", f"Square refused the access token (wrong token, or a {other} token?)"))
        return
    if code != 200:
        res.append(("FAIL", f"Square answered {code} to the locations check"))
        return
    res.append(("OK", f"the access token works with Square {env}"))
    match = [x for x in out.get("locations") or [] if x.get("id") == loc]
    if not match:
        res.append(("FAIL", "SQUARE_LOCATION_ID is not one of this account's locations"))
    else:
        L = match[0]
        if L.get("status") != "ACTIVE":
            res.append(("FAIL", "the location is not ACTIVE"))
        else:
            res.append(("OK", "location found: " + str(L.get("name") or "")[:60]))
        if L.get("currency") and L.get("currency") != "USD":
            res.append(("FAIL", f"the location's currency is {L.get('currency')}, but the prices are in USD"))
    var = os.environ.get("SQUARE_MONITOR_PLAN_VARIATION_ID", "").strip()
    if not var:
        res.append(("WARN", "SQUARE_MONITOR_PLAN_VARIATION_ID is not set, so Monthly Monitoring is hidden "
                            "(run create-monitor-plan)"))
        return
    if not monitor_variation_id():
        res.append(("FAIL", "SQUARE_MONITOR_PLAN_VARIATION_ID doesn't look like a Square catalog id"))
        return
    try:
        code, out = _request("GET", "/v2/catalog/object/" + urllib.parse.quote(var))
    except SquareUnavailable as e:
        res.append(("FAIL", f"could not read the monitoring plan from Square ({e})"))
        return
    obj = (out.get("object") or {}) if code == 200 else {}
    if obj.get("type") != "SUBSCRIPTION_PLAN_VARIATION" or obj.get("is_deleted"):
        res.append(("FAIL", "SQUARE_MONITOR_PLAN_VARIATION_ID is not a subscription plan variation in this "
                            "account (sandbox and production have different ids)"))
        return
    res.extend(_check_phases(_variation_phases(obj), mon["first_cents"], mon["cents"]))


TWO_PHASE_WARNING = ("Square's checkout documents only one paid phase, so test month two in sandbox "
                     "(what Square charges after the first month) before selling monitoring")


def _check_phases(phases, first, monthly):
    """With one price (first == monthly) the plan must be one never-ending MONTHLY STATIC phase
    at that price. With an intro price it must be phase 0 MONTHLY for 1 period at `first`,
    then phase 1 MONTHLY with no end at `monthly`, both STATIC (plus a WARN: unconfirmed
    with Square's checkout)."""
    monthly_static = all(p["cadence"] == "MONTHLY" and p["type"] == "STATIC" for p in phases)
    redo = ("Run create-monitor-plan --force and paste the new variation id")
    if first == monthly:
        if len(phases) == 1 and monthly_static and not phases[0]["periods"]:
            if phases[0]["cents"] != monthly:
                return [("FAIL", f"the plan variation charges {phases[0]['cents']} cents a month "
                                 f"but MONITOR_PRICE_CENTS is {monthly}")]
            return [("OK", f"Monthly Monitoring plan found: {_dollars(monthly)} a month")]
        return [("FAIL", f"the plan variation isn't one plain monthly price of {_dollars(monthly)}. " + redo)]
    shape_ok = (len(phases) == 2 and monthly_static
                and phases[0]["periods"] == 1 and not phases[1]["periods"])
    if not shape_ok:
        return [("FAIL", "the plan variation isn't the two-phase plan your settings ask for (first month "
                         f"{_dollars(first)}, then {_dollars(monthly)} every month). " + redo)]
    out = [("WARN", TWO_PHASE_WARNING)]
    if phases[0]["cents"] != first:
        out.append(("FAIL", f"the plan variation charges {phases[0]['cents']} cents for the first month "
                            f"but MONITOR_FIRST_CENTS is {first}"))
    if phases[1]["cents"] != monthly:
        out.append(("FAIL", f"the plan variation charges {phases[1]['cents']} cents a month after the first "
                            f"but MONITOR_PRICE_CENTS is {monthly}"))
    if len(out) == 1:
        out.append(("OK", f"Monthly Monitoring plan found: {_dollars(first)} for the first month, "
                          f"then {_dollars(monthly)} a month"))
    return out


def create_monitor_plan(cents=None, first_cents=None):
    """Make the catalog SUBSCRIPTION_PLAN and its variation (no items).

    first_cents == cents (the default): one never-ending MONTHLY STATIC phase at cents, the
    shape Square's checkout documents. Otherwise two phases: phase 0 MONTHLY for 1 period at
    first_cents (MONITOR_FIRST_CENTS), then phase 1 MONTHLY with no end at cents
    (MONITOR_PRICE_CENTS), both STATIC; unconfirmed with Square's checkout.

    {"plan_id","variation_id","cents","first_cents"}. The caller (square_cli.py) guards production."""
    info = plan_info("monitor")
    cents = int(cents or info["cents"])
    first_cents = int(first_cents or info["first_cents"])
    for c in (cents, first_cents):
        if not 100 <= c <= 100000:
            raise PaymentError("prices must be between 100 and 100000 cents")
    seed = str(uuid.uuid4())
    plan_body = {"idempotency_key": "apex-mplan-" + seed, "object": {
        "type": "SUBSCRIPTION_PLAN", "id": "#apex-monitor-plan",
        "subscription_plan_data": {"name": MONITOR_PLAN_NAME}}}
    code, out = _request("POST", "/v2/catalog/object", plan_body)
    plan_id = (out.get("catalog_object") or {}).get("id") or ""
    if code != 200 or not CATALOG_ID_RE.match(plan_id):
        raise SquareUnavailable(f"Square answered {code} when creating the plan")

    def phase(ordinal, amount, periods=None):
        p = {"cadence": "MONTHLY", "ordinal": ordinal,
             "pricing": {"type": "STATIC", "price_money": {"amount": amount, "currency": "USD"}}}
        if periods:
            p["periods"] = periods
        return p

    var_body = {"idempotency_key": "apex-mvar-" + seed, "object": {
        "type": "SUBSCRIPTION_PLAN_VARIATION", "id": "#apex-monitor-monthly",
        "subscription_plan_variation_data": {
            "name": "Monthly", "subscription_plan_id": plan_id,
            "phases": ([phase(0, cents)] if first_cents == cents
                       else [phase(0, first_cents, periods=1), phase(1, cents)])}}}
    code, out = _request("POST", "/v2/catalog/object", var_body)
    var_id = (out.get("catalog_object") or {}).get("id") or ""
    if code != 200 or not CATALOG_ID_RE.match(var_id):
        raise SquareUnavailable(f"Square answered {code} when creating the monthly variation")
    return {"plan_id": plan_id, "variation_id": var_id, "cents": cents, "first_cents": first_cents}
