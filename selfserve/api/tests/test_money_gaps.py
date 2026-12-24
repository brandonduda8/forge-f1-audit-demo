"""Money gaps: a price rise never locks out someone who already paid, a buyer gets the
report or the refund but never both, and a refund that Square turns down never leaves the
buyer with neither. Real server code and a fake Square on loopback; no network."""
import json
import os
import socket
import sys
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
API = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, API)
from helpers import LOC, FakeSquare  # noqa: E402

import server  # noqa: E402
import square_api as pay  # noqa: E402
import store as store_mod  # noqa: E402
import vault  # noqa: E402
from test_v2_server import call, result, wait_for  # noqa: E402

SITE = "https://bobs-roofing.example/"
DAY = 86400
PRICES = ("CHECKUP_PRICE_CENTS", "PRO_PRICE_CENTS", "MONITOR_PRICE_CENTS", "MONITOR_FIRST_CENTS")


def oid(tag):
    return "ORD" + "0" * (25 - len(tag)) + tag


@pytest.fixture
def sq(monkeypatch, tmp_path):
    fake = FakeSquare(page_size=3)
    for k in PRICES + ("SQUARE_MONITOR_PLAN_VARIATION_ID", "MAIL_BACKEND", "TRUST_PROXY", "CLIENT_IP_HEADER", "TRUSTED_PROXY_HOPS"):
        monkeypatch.delenv(k, raising=False)
    for k, v in {"SQUARE_ACCESS_TOKEN": "EAAAfake", "SQUARE_ENV": "sandbox", "SQUARE_LOCATION_ID": LOC,
                 "SQUARE_API_BASE": fake.base, "REPORT_STORE": "off", "SELFSERVE_TEST_ALLOW_LOOPBACK": "1",
                 "SITE_ORIGIN": "https://checkup.example", "APEX_DATA_DIR": str(tmp_path / "data")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(pay, "_variation_cache", {})
    monkeypatch.setattr(server, "GUESS_SLOT_S", 0)
    monkeypatch.setattr(vault, "RACE_S", 0)
    s = store_mod.Store(str(tmp_path / "data" / "apex.sqlite3"))
    store_mod.set_default(s)
    fresh_server()
    yield fake
    store_mod.set_default(None)
    s.close()
    fake.srv.shutdown()
    fake.srv.server_close()                                # work left over from this test hears "no" at once


def fresh_server():
    """What a restart leaves in memory: nothing."""
    with server._lock:
        for d in (server._reports, server._pdfs, server._fatal, server._refunded, server._not_ours,
                  server._ready_sent, server._hits, server._inflight, server._finished, server._misses,
                  server._prewarming, server._sending, server._unsure, server._orders_met, server._orders_paid,
                  server._owed, server._taken_up, server._done, server._rooms, server._sales, server._book,
                  server._hops_seen, server._handed):
            d.clear()
        server._paid_waiting = 0
        server._sweep.update(next=0.0, tried=time.time(), purged=time.time(), refunds=0.0, subscribers=False,
                             partial=False, read=0.0)             # tried: no sweep unless a test asks
        server._notices.update(last=0.0, bad=0.0, read=False)
        server._watch.update(seen=0.0, told=False, saved=0.0)
        server._look["next"] = time.time() + 10 ** 6              # and no look at itself either
        server._book_read[0] = False
        server._last_status = None
        server._status.clear()
    server.mailer._alerted.clear()
    server.mailer._refused.clear()
    server.jobs.clear()


class Site:
    """The buyer's website: up or down, and it can hold the check open."""

    def __init__(self, monkeypatch):
        self.up, self.runs = True, []
        self.started, self.go = threading.Event(), threading.Event()
        self.go.set()
        monkeypatch.setattr(server, "run_checkup", self.run)
        monkeypatch.setattr(server, "background_run_checkup", lambda mode, url, wanted=None: self.run(mode, url))

    def run(self, mode, url, pool=None):
        self.runs.append(mode)
        up = self.up
        self.started.set()
        assert self.go.wait(20)
        if not up:
            return {"ok": False, "fatal": True, "error": "We couldn't check that website.", "site": "bobs-roofing.example"}
        return result(site="bobs-roofing.example")


@pytest.fixture
def site(sq, monkeypatch):
    return Site(monkeypatch)


@pytest.fixture
def api(sq, site):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def report(api, o):
    return call(api, "/api/report?order_id=" + o)[0::2]


def refund(api, o):
    return call(api, "/api/refund", {"order_id": o})[0::2]


def refunded_money(sq, o):
    """Cents sent back or on their way back."""
    return sq.live_refunds(sq.payments["PAY" + o[-20:]])


# ---------------------------------------------------------------- price changes

@pytest.mark.parametrize("plan,env", [("checkup", "CHECKUP_PRICE_CENTS"), ("pro", "PRO_PRICE_CENTS")])
def test_a_price_rise_never_locks_out_a_buyer_who_paid_the_old_price(sq, monkeypatch, plan, env):
    _, o = pay.create_checkout(SITE, "https://checkup.example/report.html", plan=plan)
    sq.pay(o)
    assert pay.get_paid_order(o)["plan"] == plan
    monkeypatch.setenv(env, "9900")
    assert pay.get_paid_order(o)["website"] == SITE


def test_a_checkout_opened_before_the_price_rise_and_paid_after_it_counts(sq, monkeypatch):
    _, o = pay.create_checkout(SITE, "https://checkup.example/report.html")
    monkeypatch.setenv("CHECKUP_PRICE_CENTS", "3900")
    sq.pay(o)                                              # Square charged what its page showed: $29
    assert pay.get_paid_order(o)["amount"] == 2900


def test_the_price_asked_is_kept_on_the_order_and_still_has_to_be_paid(sq, monkeypatch):
    monkeypatch.setenv("CHECKUP_PRICE_CENTS", "3900")
    _, o = pay.create_checkout(SITE, "https://checkup.example/report.html")
    sq.pay(o, amount=2900)                                 # short of what THIS order asked for
    monkeypatch.setenv("CHECKUP_PRICE_CENTS", "2900")      # a later price cut doesn't excuse it
    with pytest.raises(pay.PaymentError):
        pay.get_paid_order(o)


@pytest.mark.parametrize("bad", ["", "0", "-5", "99", "1e9", "29.00", "100001", "x"])
def test_an_unreadable_recorded_price_falls_back_to_the_plan_price(sq, bad):
    sq.add(oid("ODD"), SITE, amount=100)
    sq.orders[oid("ODD")]["metadata"]["price_cents"] = bad
    with pytest.raises(pay.PaymentError):
        pay.get_paid_order(oid("ODD"))


def subscriber(sq, monkeypatch, var, tag="SUBSCRIBER1", created=None):
    monkeypatch.setenv("SQUARE_MONITOR_PLAN_VARIATION_ID", var)
    _, o = pay.create_checkout(SITE, "https://checkup.example/report.html", plan="monitor")
    t = created or time.time() - 60
    sq.pay(o, customer_id="CUST" + tag, created=t)
    sq.subscribe("sub-" + tag.lower(), "CUST" + tag, variation=var, created=t + 5)
    return o


def test_a_new_monitoring_price_keeps_existing_subscribers_and_lets_them_cancel(sq, monkeypatch):
    old = sq.add_plan_variation(2900)
    o = subscriber(sq, monkeypatch, old)
    # he raises the price: Square needs a new plan variation, and existing subscribers stay on the old one
    monkeypatch.setenv("SQUARE_MONITOR_PLAN_VARIATION_ID", sq.add_plan_variation(4900))
    monkeypatch.setenv("MONITOR_PRICE_CENTS", "4900")
    monkeypatch.setenv("MONITOR_FIRST_CENTS", "4900")
    paid = pay.get_paid_order(o)
    sub = pay.subscription_for_order(paid)
    assert sub and sub["status"] == "ACTIVE"
    assert [m["order_id"] for m in pay.monitored_sites()] == [o]           # still re-checked every month
    s = pay.sales_summary(days=30)
    assert s["active_subscriptions"] == 1 and s["mrr_cents"] == 2900        # and counted at what they really pay
    assert pay.cancel_subscription(sub["id"])["ends"]
    assert sq.cancels == ["sub-subscriber1"]


def test_taking_monitoring_off_sale_never_traps_a_subscriber(sq, monkeypatch):
    o = subscriber(sq, monkeypatch, sq.add_plan_variation(2900))
    sq.add_customer("CUSTSUBSCRIBER1", "buyer@example.com")
    monkeypatch.delenv("SQUARE_MONITOR_PLAN_VARIATION_ID")
    pay._variation_cache.clear()                                            # e.g. after the restart
    assert not pay.plan_info("monitor")["available"]
    assert [f["order_id"] for f in pay.find_monitor_orders("buyer@example.com")] == [o]
    sub = pay.subscription_for_order(pay.get_paid_order(o))
    assert pay.cancel_subscription(sub["id"])["ends"] and sq.cancels == ["sub-subscriber1"]


def test_someone_elses_subscription_plan_is_never_ours(sq, monkeypatch):
    theirs = sq.add_plan_variation(1500)                   # e.g. a coffee club in the same Square account
    plan_id = sq.catalog[theirs]["subscription_plan_variation_data"]["subscription_plan_id"]
    sq.catalog[plan_id]["subscription_plan_data"]["name"] = "Coffee club"
    monkeypatch.setenv("SQUARE_MONITOR_PLAN_VARIATION_ID", sq.add_plan_variation(2900))
    sq.subscribe("sub-coffee-0001", "CUSTCOFFEE001", variation=theirs)
    assert pay.sales_summary(days=30)["active_subscriptions"] == 0
    with pytest.raises(pay.PaymentError):
        pay.cancel_subscription("sub-coffee-0001")
    assert sq.cancels == []


# ---------------------------------------------------------------- report or refund, never both

def test_no_refund_once_the_report_was_delivered_even_when_the_site_is_down(sq, site, api):
    """After a restart only Square remembers the delivery; a site that is down now changes nothing."""
    o = oid("DELIVERED")
    sq.add(o, SITE)
    assert report(api, o)[0] == 200
    fresh_server()
    site.up = False
    code, body = refund(api, o)
    assert code == 409 and "delivered" in body["error"]
    assert sq.refunds == []


def test_no_refund_while_the_report_is_in_this_servers_memory(sq, site, api):
    o = oid("INMEMORY")
    sq.add(o, SITE)
    assert report(api, o)[0] == 200
    sq.orders[o]["metadata"].pop("apex_report_delivered")  # pretend Square never recorded the delivery
    with server._lock:
        server._fatal[o] = time.time()
    assert refund(api, o)[0] == 409 and sq.refunds == []


def test_a_refund_pressed_while_the_report_is_being_built_never_gives_both(sq, site, api, monkeypatch):
    """The scorecard's race: fail once, bring the site back, press refund during the re-check."""
    monkeypatch.setattr(server, "REFUND_WAIT_S", 0.3)
    o = oid("RACE")
    sq.add(o, SITE)
    site.up = False
    assert report(api, o)[0] == 422
    site.up = True
    site.started.clear()
    site.go.clear()
    got = {}
    t = threading.Thread(target=lambda: got.update(r=report(api, o)))
    t.start()
    assert site.started.wait(10)
    code, body = refund(api, o)
    site.go.set()
    t.join(20)
    has_report, has_refund = got["r"][0] == 200, refunded_money(sq, o) > 0
    assert has_report != has_refund, (got["r"][0], code, body)
    assert code == 409 and "being checked" in body["error"]
    assert refund(api, o)[0] == 409 and refunded_money(sq, o) == 0


def test_two_servers_can_never_give_the_report_and_the_refund(sq, site, api):
    """During a redeploy two servers run at once and share no memory. Square's order decides."""
    o = oid("TWOSERVERS")
    sq.add(o, SITE)
    a, b = pay.get_paid_order(o), pay.get_paid_order(o)    # both read the order before either acts
    assert pay.claim_refund(a) == "ok"
    assert pay.claim_delivery(b) == "taken"
    p = oid("TWOSERVERS2")
    sq.add(p, SITE)
    a, b = pay.get_paid_order(p), pay.get_paid_order(p)
    assert pay.claim_delivery(a) == "ok"
    assert pay.claim_refund(b) == "taken"


def test_the_other_server_refunded_during_the_check_so_no_report(sq, site, api):
    o = oid("OTHERSIDE")
    sq.add(o, SITE)
    site.go.clear()
    got = {}
    t = threading.Thread(target=lambda: got.update(r=report(api, o)))
    t.start()
    assert site.started.wait(10)
    other = pay.get_paid_order(o)                          # the other server
    assert pay.claim_refund(other, server=OTHER) == "ok" and pay.refund(other)
    site.go.set()
    t.join(20)
    assert got["r"][0] in (402, 422) and "report" not in got["r"][1]
    assert call(api, "/api/report.pdf?order_id=" + o)[0] != 200


def test_many_presses_at_once_make_one_refund_and_no_report(sq, site, api):
    o = oid("MANY")
    sq.add(o, SITE)
    site.up = False
    assert report(api, o)[0] == 422
    site.up = True
    out = []
    ts = [threading.Thread(target=lambda i=i: out.append((i % 2, (refund if i % 2 else report)(api, o)[0])))
          for i in range(8)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    reports = [c for kind, c in out if kind == 0]
    assert (200 in reports) != (refunded_money(sq, o) > 0), out
    assert len({r["idempotency_key"] for r in sq.refunds}) <= 1


def test_report_is_held_until_square_has_recorded_it_and_is_not_run_again(sq, site, api):
    """Square stops answering between the payment check and the delivery mark."""
    o = oid("HELD")
    sq.add(o, SITE)
    real = pay._request

    def down_for_writes(method, path, body=None):
        if method == "PUT":
            raise pay.SquareUnavailable("down")
        return real(method, path, body)
    pay._request = down_for_writes
    try:
        code, body = report(api, o)
    finally:
        pay._request = real
    assert code == 503 and "ready" in body["error"] and "report" not in body
    code, body = report(api, o)
    assert code == 200 and site.runs == ["full"]           # the finished check was kept, not run twice
    assert sq.orders[o]["metadata"]["apex_report_delivered"] == "1"


# ---------------------------------------------------------------- refunds that don't go through

def test_square_down_during_the_refund_can_be_finished_later(sq, site, api):
    o = oid("LATER")
    sq.add(o, SITE)
    site.up = False
    assert report(api, o)[0] == 422
    sq.fail_paths["/v2/refunds"] = 500
    assert refund(api, o)[0] == 503
    sq.fail_paths.clear()
    site.up = True
    code, body = report(api, o)                            # the refund may be on its way: no report meanwhile
    assert code == 422 and body["refundable"] is True and "refund" in body["error"].lower()
    assert refund(api, o)[0] == 200 and refunded_money(sq, o) == 2900


def test_a_refund_square_turns_down_leaves_the_buyer_a_way_on(sq, site, api):
    o = oid("REJECTED")
    sq.add(o, SITE)
    site.up = False
    assert report(api, o)[0] == 422
    sq.refund_status = "REJECTED"
    code, body = refund(api, o)
    assert code == 502 and "refund" in body["error"].lower()
    # nothing came back, so the payment still buys the report...
    site.up = True
    assert not pay.get_paid_order(o)["refunded"]
    # ...or a second try makes a NEW refund instead of replaying the rejected one
    site.up = False
    sq.refund_status = "COMPLETED"
    assert report(api, o)[0] == 422
    assert refund(api, o)[0] == 200 and refunded_money(sq, o) == 2900
    assert len({r["idempotency_key"] for r in sq.refunds}) == 2


def test_a_pending_refund_that_fails_days_later_is_not_a_refund(sq, site, api):
    o = oid("FAILSLATER")
    sq.add(o, SITE)
    site.up = False
    assert report(api, o)[0] == 422 and refund(api, o)[0] == 200
    assert pay.get_paid_order(o)["refunded"] is True       # PENDING counts: the money is on its way
    sq.settle_refund(o, "FAILED")
    fresh_server()
    assert pay.get_paid_order(o)["refunded"] is False
    code, body = report(api, o)
    assert code == 422 and body["refundable"] is True      # finish the refund with one press
    assert refund(api, o)[0] == 200


def test_a_goodwill_partial_refund_keeps_the_report_and_the_monthly_checks(sq, site, api, monkeypatch):
    o = oid("GOODWILL")
    sq.add(o, SITE, refund_cents=500)                      # he sent $5 back from the Square Dashboard
    assert report(api, o)[0] == 200
    m = subscriber(sq, monkeypatch, sq.add_plan_variation(2900))
    sq.refund_part(m, 500)
    assert [x["order_id"] for x in pay.monitored_sites()] == [m]


def test_automatic_refund_returns_only_what_is_left(sq, site, api):
    o = oid("LEFTOVER")
    sq.add(o, SITE, refund_cents=500)
    site.up = False
    assert report(api, o)[0] == 422 and refund(api, o)[0] == 200
    assert sq.refunds[-1]["amount_money"]["amount"] == 2400 and refunded_money(sq, o) == 2900


def test_refund_of_monitoring_that_cannot_stop_the_renewal_gives_the_claim_back(sq, site, api, monkeypatch):
    o = subscriber(sq, monkeypatch, sq.add_plan_variation(2900))
    site.up = False
    assert report(api, o)[0] == 422
    sq.fail_paths["/v2/subscriptions/sub-subscriber1/cancel"] = 500
    code, body = refund(api, o)
    assert code == 503 and "nothing was refunded" in body["error"] and sq.refunds == []
    sq.fail_paths.clear()
    site.up = True
    assert report(api, o)[0] == 200                        # not stuck: the report is still theirs


# ---------------------------------------------------------------- housekeeping

def test_order_locks_are_not_kept_for_ever(sq, site, api):
    for i in range(20):
        report(api, oid("LOCK%d" % i))
    assert wait_for(lambda: not server._inflight)


def test_the_fake_square_behaves_like_square_about_order_states(sq):
    """Square: a paid payment-link order stays OPEN, and a COMPLETED order can't be updated."""
    _, o = pay.create_checkout(SITE, "https://checkup.example/report.html")
    sq.pay(o)
    assert sq.orders[o]["state"] == "OPEN"
    sq.orders[o]["state"] = "COMPLETED"                    # someone closed it by hand in the Dashboard
    p = pay.get_paid_order(o)
    assert pay.claim_delivery(p) == "closed" and pay.claim_refund(p) == "closed"


def test_an_order_closed_by_hand_gets_its_report_but_never_an_automatic_refund(sq, site, api):
    o = oid("CLOSED")
    sq.add(o, SITE)
    sq.orders[o]["state"] = "COMPLETED"
    assert report(api, o)[0] == 200                        # they paid
    fresh_server()                                         # nothing remembers the delivery now
    site.up = False
    code, body = refund(api, o)
    assert code == 409 and "by hand" in body["error"] and refunded_money(sq, o) == 0


def test_square_says_no_because_the_money_already_went_back(sq, site, api):
    """He refunded it in the Square Dashboard a moment before the buyer pressed the button."""
    o = oid("DASHBOARD")
    sq.add(o, SITE)
    p = pay.get_paid_order(o)
    assert pay.claim_refund(p) == "ok"
    sq.refund_part(o, 2900)
    assert pay.refund(p) == "succeeded" and refunded_money(sq, o) == 2900


# ---------------------------------------------------------------- the limits belong to one visitor

def test_one_visitors_limit_never_counts_against_another(sq, site, api, monkeypatch):
    """The scorecard's second missed mistake: nothing noticed when every visitor shared one address."""
    monkeypatch.setitem(server.LIMITS, "checkout-ip", (2, 3600))
    monkeypatch.setenv("CLIENT_IP_HEADER", "X-Real-Client")

    def buy(ip):
        return call(api, "/api/checkout", {"url": "bobs-roofing.example"}, headers={"X-Real-Client": ip})[0]
    assert [buy("203.0.113.5") for _ in range(3)] == [200, 200, 429]
    assert buy("203.0.113.6") == 200


def test_without_a_trusted_proxy_the_address_is_the_connections_own(sq, site, api, monkeypatch):
    monkeypatch.setitem(server.LIMITS, "checkout-ip", (2, 3600))
    codes = [call(api, "/api/checkout", {"url": "bobs-roofing.example"},
                  headers={"X-Forwarded-For": "198.51.100.%d" % i})[0] for i in range(3)]
    assert codes == [200, 200, 429]
    # ...and a visitor on another connection has their own limit
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", int(api.rsplit(":", 1)[1]), timeout=20,
                                   source_address=("127.0.0.2", 0))
    c.request("POST", "/api/checkout", json.dumps({"url": "bobs-roofing.example"}),
              {"Content-Type": "application/json"})
    assert c.getresponse().status == 200
    c.close()


# ================================================================ what an independent reviewer broke

OTHER = "0bbbbbb0"                     # a second server, as named in its refund claims


def outcome(sq, o):
    return sq.orders[o]["metadata"].get("apex_report_delivered", "")


class Reject:
    """Square turns refunds down while this is active: "row" = a REJECTED refund, "400" = a plain no."""

    def __init__(self, sq, how):
        self.sq, self.how = sq, how

    def __enter__(self):
        self.was = self.sq.refund_status
        if self.how == "row":
            self.sq.refund_status = "REJECTED"
        else:
            self.sq.decline_refunds = True

    def __exit__(self, *a):
        self.sq.refund_status, self.sq.decline_refunds = self.was, False


@pytest.mark.parametrize("how", ["row", "400"])
def test_an_old_read_of_the_order_can_never_win_a_later_claim(sq, site, api, how):
    """Server B read the order, then server A tried a refund, gave up, and the report went out."""
    o = oid("REPLAY")
    sq.add(o, SITE)
    a, b = pay.get_paid_order(o), pay.get_paid_order(o)
    assert pay.claim_refund(a) == "ok"
    with Reject(sq, how), pytest.raises(pay.RefundFailed):
        pay.refund(a)
    assert pay.release_refund(a) is True
    assert report(api, o)[0] == 200 and outcome(sq, o) == "1"
    assert pay.claim_refund(b) == "taken" and outcome(sq, o) == "1"


def test_only_one_server_at_a_time_can_make_the_refund(sq, site, api, monkeypatch):
    """A has claimed and is about to ask Square. If B could take over, be turned down and give the
    claim back, the report would go out and A's refund would still go through."""
    o = oid("OWNER")
    sq.add(o, SITE)
    a = pay.get_paid_order(o)
    assert pay.claim_refund(a, server=OTHER) == "ok"
    b = pay.get_paid_order(o)
    assert pay.claim_refund(b) == "busy"
    site.up = False
    code, body = refund(api, o)
    assert code == 503 and "already being made" in body["error"] and sq.refunds == []
    # A never came back (it was shut down): after the lease B makes the very same refund
    late = time.time() + pay.CLAIM_LEASE_S + 1
    assert pay.claim_refund(b, now=late) == "ok" and b["refund_attempt"] == a["refund_attempt"]
    assert pay._refund_key(a, 2900) == pay._refund_key(b, 2900)
    assert pay.release_refund(a) is False                  # A's claim is gone, so A changes nothing
    code, body = report(api, o)
    assert code == 422 and "report" not in body
    assert pay.refund(b) in ("succeeded", "pending") and refunded_money(sq, o) == 2900
    # and a claim that has gone stale is never used
    a["claimed"] -= pay.CLAIM_USE_S + 1
    with pytest.raises(pay.SquareUnavailable):
        pay.refund(a)


def test_random_order_of_everything_on_two_servers_never_gives_both(sq, site, monkeypatch):
    """Two servers, each delivering and refunding, half of the refunds turned down and a tenth of
    the order writes losing their answer. Whatever the order, a buyer gets one or the other."""
    import random
    rnd = random.Random(20261224)
    # no HTTP here, only the same request handling: 3,000 orders in a few seconds
    monkeypatch.setattr(pay, "_request", sq.direct)
    both = done = open_again = 0
    for n in range(3000):
        o = oid("STRESS%d" % n)
        sq.add(o, SITE)
        got = {"report": False}

        def deliver(server_name):
            s = pay.get_paid_order(o)
            yield
            if pay.claim_delivery(s) == "ok":
                got["report"] = True

        def give_back(server_name):
            s = pay.get_paid_order(o)
            yield
            if pay.claim_refund(s, server=server_name) != "ok":
                return
            yield
            sq.decline_refunds = rnd.random() < 0.5
            try:
                pay.refund(s)
            except pay.RefundFailed:
                yield
                pay.release_refund(s)
        steps = [f(name) for f in (deliver, give_back) for name in (OTHER, pay.THIS_SERVER)]
        while steps:
            g = rnd.choice(steps)
            if rnd.random() < 0.1:
                sq.lose_answers.append((rnd.choice(["PUT", "POST"]), "/v2/"))
            try:
                next(g)
            except StopIteration:
                steps.remove(g)
            except pay.SquareUnavailable:
                steps.remove(g)
            sq.lose_answers.clear()
            sq.decline_refunds = False
        both += got["report"] and refunded_money(sq, o) > 0
        done += got["report"] or refunded_money(sq, o) > 0
        if not got["report"] and not refunded_money(sq, o):       # nobody is stuck: one or the other still works
            last = pay.get_paid_order(o)
            if last["refund_started"]:
                assert pay.claim_refund(last, now=time.time() + pay.CLAIM_LEASE_S + 1) == "ok" and pay.refund(last)
            else:
                assert pay.claim_delivery(last) == "ok"
            open_again += 1
    assert both == 0 and done > 2000 and open_again > 0


@pytest.mark.parametrize("lost", ["delivery", "refund claim", "refund"])
def test_a_lost_answer_never_gives_both_or_a_dead_end(sq, site, api, lost):
    """Square did it, but its answer never reached us."""
    o = oid("LOST" + lost[:3].upper())
    sq.add(o, SITE)
    if lost == "delivery":
        sq.lose_answers = [("PUT", "/v2/orders/")]
        assert report(api, o)[0] == 503
        assert report(api, o)[0] == 200 and site.runs == ["full"]
        site.up = False
        assert refund(api, o)[0] == 409 and refunded_money(sq, o) == 0
        return
    site.up = False
    assert report(api, o)[0] == 422
    sq.lose_answers = [("PUT", "/v2/orders/")] if lost == "refund claim" else [("POST", "/v2/refunds")]
    assert refund(api, o)[0] == 503
    site.up = True
    code, body = report(api, o)
    assert code == (422 if lost == "refund claim" else 402) and "report" not in body
    assert refund(api, o)[0] == 200 and refunded_money(sq, o) == 2900


def test_monthly_recheck_is_a_delivery_like_any_other(sq, site, api, monkeypatch):
    import monitor
    monkeypatch.setattr(monitor, "PAUSE_BETWEEN_S", 0)
    o = subscriber(sq, monkeypatch, sq.add_plan_variation(2900), created=time.time() - 26 * DAY)
    site.up = False
    assert report(api, o)[0] == 422
    c = monitor.run_monitoring(lambda m, u: result(), store=store_mod.default(), on_result=server._monitor_result)
    assert c["scanned"] == 1 and report(api, o)[0] == 200 and outcome(sq, o) == "1"
    fresh_server()
    assert refund(api, o)[0] == 409 and refunded_money(sq, o) == 0


@pytest.mark.parametrize("when", ["before the check", "during the check"])
def test_monthly_recheck_never_hands_a_report_to_a_refund_in_progress(sq, site, api, monkeypatch, when):
    import monitor
    monkeypatch.setattr(monitor, "PAUSE_BETWEEN_S", 0)
    o = subscriber(sq, monkeypatch, sq.add_plan_variation(2900), created=time.time() - 26 * DAY)
    if when == "before the check":
        assert pay.claim_refund(pay.get_paid_order(o)) == "ok"

    def check(mode, url):
        if when == "during the check":
            assert pay.claim_refund(pay.get_paid_order(o)) == "ok"
        return result()
    c = monitor.run_monitoring(check, store=store_mod.default(), on_result=server._monitor_result)
    assert c["scanned"] == 0 and server._cached(o) is None and store_mod.default().last_scan(o) is None
    code, body = report(api, o)
    assert code == 422 and "report" not in body


@pytest.mark.parametrize("status", [401, 409, 500])
def test_a_report_square_cannot_record_is_held_and_never_refunded_too(sq, site, api, status):
    """Handing it over unrecorded would make the order look refundable after a restart."""
    o = oid("NOWRITE%d" % status)
    sq.add(o, SITE)
    real = pay._request

    def no_writes(method, path, body=None):
        return (status, {"errors": [{"code": "OOPS"}]}) if method == "PUT" else real(method, path, body)
    pay._request = no_writes
    try:
        for _ in range(3):
            code, body = report(api, o)
            assert code == 503 and "ready" in body["error"] and "report" not in body
        site.up = False
        assert refund(api, o)[0] == 409                    # it's ready: not refundable either
        fresh_server()
        assert refund(api, o)[0] == 503 and refunded_money(sq, o) == 0
    finally:
        pay._request = real
    site.up = True
    assert report(api, o)[0] == 200 and outcome(sq, o) == "1"      # as soon as Square lets us


@pytest.mark.parametrize("status", [400, 403])
def test_when_square_plainly_refuses_to_record_the_buyer_still_gets_the_report(sq, site, api, status, capsys):
    """It would refuse the refund mark too, so the refund is a person's job and nobody gets both."""
    o = oid("REFUSED%d" % status)
    sq.add(o, SITE)
    real = pay._request
    pay._request = lambda m, p, b=None: (status, {"errors": [{"code": "FORBIDDEN"}]}) if m == "PUT" else real(m, p, b)
    try:
        assert report(api, o)[0] == 200
        err = []
        assert wait_for(lambda: err.append(capsys.readouterr().err)
                        or "ALERT a report was handed over that Square won't let us record" in "".join(err))
        fresh_server()
        site.up = False
        code, body = refund(api, o)
        assert code == 409 and "by hand" in body["error"] and refunded_money(sq, o) == 0
    finally:
        pay._request = real


def test_a_report_nobody_opened_is_not_delivered(sq, site, api):
    """The webhook built it, the server restarted, and the site is down when the buyer lands."""
    o = oid("PREWARM")
    sq.add(o, SITE)
    assert server.prewarm(o) is True and outcome(sq, o) == ""
    code, body = refund(api, o)
    assert code == 409 and "ready" in body["error"]        # while it's here, they can simply open it
    fresh_server()
    site.up = False
    code, body = report(api, o)
    assert code == 422 and body["refundable"] is True
    assert refund(api, o)[0] == 200 and refunded_money(sq, o) == 2900


def test_a_delivered_order_is_never_offered_a_refund_it_cannot_have(sq, site, api):
    o = oid("NOFALSEHOPE")
    sq.add(o, SITE)
    assert report(api, o)[0] == 200
    fresh_server()
    site.up = False
    code, body = report(api, o)
    assert code == 422 and body["refundable"] is False and "write to us" in body["error"]


def test_a_checker_that_keeps_failing_ends_in_a_refund(sq, site, api, monkeypatch):
    o = oid("CRASHES")
    sq.add(o, SITE)
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: {"ok": False, "error": "The website took too long to answer."})
    codes = [report(api, o) for _ in range(5)]
    assert codes[0][0] == 503
    assert all(c == 422 and b["refundable"] for c, b in codes[1:]), codes     # also once the retry limit is used up
    assert refund(api, o)[0] == 200


def test_two_plans_that_cannot_be_told_apart_get_a_person_not_a_loop(sq, site, api, monkeypatch):
    var = sq.add_plan_variation(2900)
    monkeypatch.setenv("SQUARE_MONITOR_PLAN_VARIATION_ID", var)
    orders = []
    for i in range(2):
        _, o = pay.create_checkout("https://s%d.example/" % i, "https://checkup.example/report.html", plan="monitor")
        t = time.time() - 600 + i * 300
        sq.pay(o, customer_id="CUSTTWO00001", created=t)
        sq.subscribe("sub-two-0000%d" % i, "CUSTTWO00001", variation=var, created=t + 5)
        orders.append(o)
    site.up = False
    assert report(api, orders[0])[0] == 422
    code, body = refund(api, orders[0])
    assert code == 409 and "write to us" in body["error"].lower() and sq.refunds == [] and sq.cancels == []
    code, _, body = call(api, "/api/cancel", {"order_id": orders[0]})
    assert code == 404 and "write to us" in body["error"].lower()


def test_a_refund_that_fails_after_the_link_expired_can_still_be_finished(sq, site, api):
    o = oid("LATEFAIL")
    sq.add(o, SITE, created=time.time() - 29.9 * DAY)
    site.up = False
    assert report(api, o)[0] == 422 and refund(api, o)[0] == 200
    sq.settle_refund(o, "FAILED")
    late = pay.get_paid_order(o, now=time.time() + 5 * DAY)
    assert late["refund_started"] and not late["refunded"]
    q = oid("OLDANDDONE")                                  # an ordinary old link still expires
    sq.add(q, SITE, created=time.time() - 31 * DAY)
    with pytest.raises(pay.PaymentError, match="expired"):
        pay.get_paid_order(q)


def test_square_reports_a_failed_refund_and_a_new_one_is_made(sq, site, api, monkeypatch):
    o = oid("AUTORETRY")
    sq.add(o, SITE)
    site.up = False
    assert report(api, o)[0] == 422 and refund(api, o)[0] == 200
    sq.settle_refund(o, "FAILED")
    monkeypatch.setattr(pay, "verify_webhook", lambda raw, sig: True)
    ev = {"type": "refund.updated", "data": {"object": {"refund": {
        "id": "R", "status": "FAILED", "payment_id": "PAY" + o[-20:]}}}}
    assert server.handle_webhook(json.dumps(ev).encode(), "x")[0] == 200
    assert wait_for(lambda: refunded_money(sq, o) == 2900)
    assert len({r["idempotency_key"] for r in sq.refunds}) == 2
    # a refund he made by hand in the Dashboard that fails is his to look at
    p = oid("NOTOURS")
    sq.add(p, SITE)
    server.refund_failed_later("PAY" + p[-20:])
    assert refunded_money(sq, p) == 0


@pytest.mark.parametrize("status", [403, 404])
def test_a_refund_we_cannot_read_is_never_called_done(sq, site, api, status):
    o = oid("UNREADABLE%d" % status)
    sq.add(o, SITE, refund_cents=500)
    sq.fail_paths["/v2/refunds/"] = status
    assert report(api, o)[0] == 503 and refund(api, o)[0] == 503
    sq.fail_paths.clear()
    assert report(api, o)[0] == 200


def test_the_amount_can_change_between_two_tries(sq, site, api):
    """Square answered 500, then he sent $5 back by hand, then the buyer pressed again."""
    o = oid("PARTKEY")
    sq.add(o, SITE)
    site.up = False
    assert report(api, o)[0] == 422
    sq.fail_paths["/v2/refunds"] = 500
    assert refund(api, o)[0] == 503
    sq.fail_paths.clear()
    sq.refund_part(o, 500)
    assert refund(api, o)[0] == 200 and refunded_money(sq, o) == 2900


def test_every_new_try_after_a_no_is_a_new_refund(sq, site, api):
    o = oid("DECLINED")
    sq.add(o, SITE)
    site.up = False
    assert report(api, o)[0] == 422
    with Reject(sq, "400"):
        assert [refund(api, o)[0] for _ in range(2)] == [502, 502]
    assert refund(api, o)[0] == 200
    assert len({r["idempotency_key"] for r in sq.refunds}) == 3


def test_refund_keys_never_collide_for_long_order_ids(sq):
    a, b = ({"order_id": "A" * 40 + x} for x in ("ONE", "TWO"))
    assert pay._refund_key(a, 2900) != pay._refund_key(b, 2900) and len(pay._refund_key(a, 2900)) <= 45


def test_square_notices_never_use_up_the_buyers_tries(sq, site, api):
    o = oid("NOTICES")
    sq.add(o, SITE)
    site.up = False
    for _ in range(8):
        server.prewarm(o)
    assert len(site.runs) <= 3                             # and they don't hammer the site either
    code, body = report(api, o)
    assert code == 422 and body["refundable"] is True


def test_refund_presses_during_a_check_do_not_use_up_the_tries(sq, site, api, monkeypatch):
    monkeypatch.setattr(server, "REFUND_WAIT_S", 0.1)
    o = oid("IMPATIENT")
    sq.add(o, SITE)
    site.up = False
    site.go.clear()
    t = threading.Thread(target=report, args=(api, o))
    t.start()
    assert site.started.wait(10)
    assert [refund(api, o)[0] for _ in range(5)] == [409] * 5
    site.go.set()
    t.join(20)
    assert refund(api, o)[0] == 200


def test_a_working_site_is_not_refunded_after_a_restart(sq, site, api):
    o = oid("WORKING")
    sq.add(o, SITE)
    code, body = refund(api, o)
    assert code == 409 and "can be reached now" in body["error"] and site.runs == ["light"] and sq.refunds == []


def test_the_buyer_hears_that_the_plan_is_cancelled_when_the_refund_is_not(sq, site, api, monkeypatch):
    o = subscriber(sq, monkeypatch, sq.add_plan_variation(2900))
    site.up = False
    assert report(api, o)[0] == 422
    with Reject(sq, "row"):
        code, body = refund(api, o)
    assert code == 502 and "already cancelled" in body["error"] and sq.cancels == ["sub-subscriber1"]


def test_a_catalog_hiccup_is_not_remembered_as_not_ours(sq, monkeypatch):
    o = subscriber(sq, monkeypatch, sq.add_plan_variation(2900))
    monkeypatch.delenv("SQUARE_MONITOR_PLAN_VARIATION_ID")
    sq.fail_paths["/v2/catalog"] = 403
    with pytest.raises(pay.SquareUnavailable):
        pay.subscription_for_order(pay.get_paid_order(o))
    sq.fail_paths.clear()
    assert pay.subscription_for_order(pay.get_paid_order(o))["status"] == "ACTIVE"


def test_a_plan_renamed_in_the_dashboard_can_still_be_cancelled(sq, site, api, monkeypatch):
    var = sq.add_plan_variation(2900)
    o = subscriber(sq, monkeypatch, var)
    assert pay.subscription_for_order(pay.get_paid_order(o))       # seen once: now pinned on our order
    plan_id = sq.catalog[var]["subscription_plan_variation_data"]["subscription_plan_id"]
    sq.catalog[plan_id]["subscription_plan_data"]["name"] = "Site watch"
    monkeypatch.setenv("SQUARE_MONITOR_PLAN_VARIATION_ID", sq.add_plan_variation(4900))
    pay._variation_cache.clear()
    assert call(api, "/api/cancel", {"order_id": o})[0] == 200 and sq.cancels == ["sub-subscriber1"]


def test_a_full_refund_in_the_dashboard_closes_an_open_report(sq, site, api, monkeypatch):
    o = oid("DASHREFUND")
    sq.add(o, SITE)
    assert report(api, o)[0] == 200
    sq.refund_part(o, 2900)
    monkeypatch.setattr(server, "RECHECK_S", -1)
    code, body = report(api, o)
    assert code == 402 and "refunded" in body["error"]
    assert call(api, "/api/report.pdf?order_id=" + o)[0] == 402
    # Square being down never takes a paid report away
    p = oid("STILLMINE")
    sq.add(p, SITE)
    assert report(api, p)[0] == 200
    sq.fail_paths["/v2"] = 500
    assert report(api, p)[0] == 200


def test_a_bank_transfer_that_has_not_cleared_says_so(sq, site, api):
    o = oid("BANK")
    sq.add(o, SITE)
    sq.payments["PAY" + o[-20:]]["status"] = "PENDING"
    code, body = report(api, o)
    assert code == 402 and "still being processed" in body["error"] and site.runs == []
    sq.payments["PAY" + o[-20:]]["status"] = "COMPLETED"
    assert report(api, o)[0] == 200


def test_checkout_page_offers_nothing_that_changes_the_price(sq):
    pay.create_checkout(SITE, "https://checkup.example/report.html")
    opts = sq.links[-1]["checkout_options"]
    assert opts["allow_tipping"] is opts["enable_coupon"] is opts["enable_loyalty"] is False


def test_order_ids_with_a_newline_are_not_order_ids(sq, site, api):
    o = oid("NEWLINE")
    sq.add(o, SITE)
    assert not pay.ORDER_RE.match(o + "\n")
    assert call(api, "/api/report?order_id=" + o + "%0A")[0] == 402 and site.runs == []


def test_waiting_for_one_report_has_an_end(sq, site, monkeypatch):
    monkeypatch.setattr(server, "REPORT_WAIT_S", 0.2)
    o = oid("PILE")
    sq.add(o, SITE)
    site.go.clear()
    t = threading.Thread(target=server.paid_result, args=(o,))
    t.start()
    assert site.started.wait(10)
    assert server.paid_result(o)[0] == 503
    site.go.set()
    t.join(20)


@pytest.mark.parametrize("path,body,bucket", [
    ("/api/report?order_id=" + oid("NOBODY"), None, "order-ip"),
    ("/api/dashboard?order_id=" + oid("NOBODY"), None, "order-ip"),
    ("/api/cancel", {"order_id": oid("NOBODY")}, "order-ip"),
    ("/api/refund", {"order_id": oid("NOBODY")}, "order-ip"),
    ("/api/check", {"url": "bobs-roofing.example"}, "free-ip"),
    ("/api/find", {"email": "a@b.example", "website": "b.example"}, "find-ip"),
    ("/api/checkout", {"url": "bobs-roofing.example"}, "checkout-ip")])
def test_every_visitor_limit_is_per_visitor(sq, site, api, monkeypatch, path, body, bucket):
    monkeypatch.setitem(server.LIMITS, bucket, (1, 3600))
    sq.add(oid("NOBODY"), SITE, paid=None)                 # a checkout nobody finished
    monkeypatch.setenv("CLIENT_IP_HEADER", "X-Real-Client")

    def go(ip):
        return call(api, path, body, headers={"X-Real-Client": ip})[0]
    assert go("203.0.113.5") != 429 and go("203.0.113.5") == 429 and go("203.0.113.6") != 429


def test_later_jobs_retry_until_done_and_never_run_twice_at_once():
    import jobs
    jobs.clear()
    tries = []

    def flaky():
        tries.append(1)
        if len(tries) == 1:
            raise RuntimeError("first time")
        return len(tries) >= 3
    assert jobs.later("k", flaky, [0.01] * 10) and jobs.later("k", flaky, [0.01] * 10)
    assert wait_for(lambda: not jobs.waiting("k"))
    time.sleep(0.1)
    assert len(tries) == 3
