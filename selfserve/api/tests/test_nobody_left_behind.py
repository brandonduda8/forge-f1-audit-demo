"""Nobody who paid is forgotten, whatever restarts or breaks, and the owner hears about trouble.
Real server code, a fake Square and captured emails on loopback; no network."""
import json
import os
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import mailer  # noqa: E402
import server  # noqa: E402
import square_api as pay  # noqa: E402
import store as store_mod  # noqa: E402
from test_money_gaps import (DAY, SITE, api, fresh_server, oid, outcome, refund, refunded_money, report,  # noqa: E402,F401
                             site, sq)
from test_v2_server import call, wait_for  # noqa: E402

OWNER = "owner@apex.example"


@pytest.fixture
def mail(sq, monkeypatch):                                                                   # noqa: F811
    for k, v in {"MAIL_BACKEND": "capture", "MAIL_FROM": "checkup@apex.example", "ALERT_EMAIL": OWNER}.items():
        monkeypatch.setenv(k, v)
    if os.environ["REPORT_STORE"] == "off":                       # (the storage tests bring their own)
        monkeypatch.setenv("REPORT_STORE", "disk")
    monkeypatch.setattr(server, "PREWARM_DELAYS", (0.05,) * 6)
    monkeypatch.setattr(server, "READY_RETRIES", (0.05,) * 6)
    monkeypatch.setattr(server, "REFUND_LATER", (0.05,) * 8)
    monkeypatch.setattr(server, "MARK_RETRIES", (0.05,) * 6)
    monkeypatch.setattr(server, "ALERT_RETRIES", (0, 0.05, 0.05))
    mailer.CAPTURED.clear()
    yield mailer.CAPTURED
    mailer.CAPTURED.clear()


def to(mail, who):
    return [m["Subject"] for m in mail if m["To"] == who]


def restart(tmp_path, n=[0]):
    """A new server on a wiped disk: Render's free plan does this whenever it likes."""
    n[0] += 1
    os.environ["APEX_DATA_DIR"] = str(tmp_path / ("wiped%d" % n[0]))
    store_mod.set_default(store_mod.Store(str(tmp_path / ("wiped%d" % n[0]) / "apex.sqlite3")))
    fresh_server()


def quiet():
    """Nothing is being done in the background, and nothing is about to be."""
    return wait_for(lambda: not server._prewarming and not any(                             # (a job that runs is in keys only)
        len(x.keys) > len(x.heap) or (x.heap and x.heap[0][0] < time.monotonic() + 5) for x in list(server.jobs._lanes.values())))


def sold(sq, tag, age=3600, email="buyer@example.com", **kw):                                # noqa: F811
    o = oid(tag)
    sq.add(o, SITE, created=time.time() - age, email=email, **kw)
    return o


# ---------------------------------------------------------------- the sweep

def test_a_restart_right_after_the_payment_notice_loses_nobody(sq, site, mail, tmp_path):    # noqa: F811
    """The notice was answered, the buyer closed the tab, and then the server forgot everything."""
    o = sold(sq, "FORGOTTEN")
    restart(tmp_path)
    assert server.sweep() == {"owed": 1, "report": 1, "email": 0, "refund": 0}
    assert wait_for(lambda: to(mail, "buyer@example.com"))
    assert to(mail, "buyer@example.com") == ["Your website checkup for bobs-roofing.example is ready"]
    assert wait_for(lambda: sq.orders[o]["metadata"].get("apex_ready_mailed") == "1")
    assert outcome(sq, o) == ""                                   # nobody opened it yet
    for _ in range(3):                                            # and the next servers know it's done
        restart(tmp_path)
        assert server.sweep()["owed"] == 0
    assert len(mail) == 1


def test_a_site_that_cannot_be_checked_means_one_email_whatever_restarts(sq, site, mail, tmp_path):   # noqa: F811
    sold(sq, "DOWNSITE")
    site.up = False
    assert server.sweep()["report"] == 1
    assert wait_for(lambda: len(mail) == 2) and quiet()
    assert wait_for(lambda: any(o["metadata"].get("apex_ready_mailed") == "trouble" for o in sq.orders.values()))
    assert to(mail, "buyer@example.com") == ["We couldn't finish the check of bobs-roofing.example yet"]
    assert to(mail, OWNER) == ["Checkup alert: Someone paid and has no report yet."]
    body = [m for m in mail if m["To"] == OWNER][0].get_content()
    assert "bobs-roofing.example" in body and "$29" in body and "order" not in body.lower()
    for _ in range(3):
        restart(tmp_path)
        assert server.sweep()["owed"] == 0
    assert len(mail) == 2


def test_the_sweep_leaves_everyone_else_alone(sq, site, mail):                               # noqa: F811
    sold(sq, "OPENED", age=8 * DAY, delivered=True)
    sold(sq, "REFUNDED", refund_cents=2900)
    sold(sq, "SHOPSALE", marker=None)
    sold(sq, "JUSTNOW", age=20)                                   # Square's own notice is about to arrive
    sq.add(oid("NOTPAID"), SITE, paid=None, created=time.time() - 3600)
    sold(sq, "TOOLITTLE", amount=100)
    assert server.sweep() == {"owed": 0, "report": 0, "email": 0, "refund": 0}
    assert site.runs == [] and mail == []


def test_someone_who_opened_the_report_still_gets_the_link_by_email(sq, site, mail):         # noqa: F811
    sold(sq, "NOLINK", delivered=True)
    assert server.sweep()["email"] == 1
    assert to(mail, "buyer@example.com") == ["Your website checkup for bobs-roofing.example is ready"] and site.runs == []


@pytest.mark.parametrize("when", ["before Square was asked", "after Square was asked"])
def test_a_refund_cut_off_by_a_crash_is_finished(sq, site, mail, api, tmp_path, monkeypatch, when):   # noqa: F811
    """The buyer pressed refund, and the server died before the money moved (or before it heard so)."""
    o = sold(sq, "CRASHED")
    site.up = False
    assert report(api, o)[0] == 422
    if when.startswith("before"):
        assert pay.claim_refund(pay.get_paid_order(o)) == "ok"
    else:
        assert refund(api, o)[0] == 200
    restart(tmp_path)
    assert server.sweep()["refund"] == 0                          # a claim this young may be in use right now
    monkeypatch.setattr(pay, "CLAIM_LEASE_S", -5)
    server.sweep()
    assert refunded_money(sq, o) == 2900 and len({r["idempotency_key"] for r in sq.refunds}) == 1


def test_a_refund_that_fails_days_later_is_made_again_even_after_a_restart(sq, site, mail, api, tmp_path, monkeypatch):   # noqa: F811,E501
    o = sold(sq, "DAYSLATER")
    site.up = False
    assert report(api, o)[0] == 422 and refund(api, o)[0] == 200
    sq.settle_refund(o, "FAILED")                                 # and Square's notice about it got lost
    restart(tmp_path)
    monkeypatch.setattr(pay, "CLAIM_LEASE_S", -5)
    assert server.sweep()["refund"] == 1
    assert refunded_money(sq, o) == 2900


def test_a_failed_refund_notice_is_kept_until_square_answers(sq, site, mail, api):           # noqa: F811
    o = sold(sq, "DOWNNOW")
    site.up = False
    assert report(api, o)[0] == 422 and refund(api, o)[0] == 200
    sq.settle_refund(o, "FAILED")
    sq.fail_paths["/v2/"] = 500
    server.refund_failed_later("PAY" + o[-20:])
    time.sleep(0.15)
    assert refunded_money(sq, o) == 0
    sq.fail_paths.clear()
    assert wait_for(lambda: refunded_money(sq, o) == 2900)


def test_a_refund_square_keeps_turning_down_goes_to_the_owner(sq, site, mail, api, monkeypatch):      # noqa: F811
    o = sold(sq, "STUBBORN", age=29.9 * DAY)
    site.up = False
    sq.decline_refunds = 99
    assert report(api, o)[0] == 422 and refund(api, o)[0] == 502
    for _ in range(8):
        server._status.clear()
        server.sweep()
    asked = len(sq.refunds)
    assert asked <= server.REFUND_RETRIES + 2                     # it doesn't go on for ever
    assert wait_for(lambda: to(mail, OWNER)) and quiet()
    assert to(mail, OWNER) == ["Checkup alert: Square keeps turning a refund down."]
    # and the buyer's link never expires while the money is owed
    assert pay.get_paid_order(o, now=time.time() + 10 * DAY)["refunded"] is False


def test_a_refund_no_longer_needed_becomes_the_report(sq, site, mail, api):                  # noqa: F811
    """Square turned the refund down, and meanwhile their website is back."""
    o = sold(sq, "BACKUP")
    site.up = False
    sq.decline_refunds = 1
    assert report(api, o)[0] == 422 and refund(api, o)[0] == 502
    fresh_server()
    site.up = True
    assert server.sweep()["refund"] == 1
    assert wait_for(lambda: to(mail, "buyer@example.com")) and refunded_money(sq, o) == 0


def test_the_sweep_survives_square_being_down_and_says_so(sq, site, mail, capsys):           # noqa: F811
    sq.fail_paths["/v2/"] = 500
    assert server.sweep() is None and "could not ask Square" in capsys.readouterr().err
    sq.fail_paths.clear()
    assert server.sweep() is not None


def test_a_visit_starts_a_sweep_but_a_flood_of_visits_starts_one(sq, site, mail, api, monkeypatch):   # noqa: F811
    done = []
    monkeypatch.setattr(server, "sweep", lambda: done.append(1))
    server._sweep["tried"] = 0
    for _ in range(20):
        assert call(api, "/health")[0] == 200
    assert wait_for(lambda: done) and len(done) == 1


def test_a_new_server_starts_with_a_sweep(sq, site, mail, tmp_path):                         # noqa: F811
    sold(sq, "STARTUP")
    restart(tmp_path)
    server._sweep["tried"] = 0
    server.check_startup()
    assert wait_for(lambda: to(mail, "buyer@example.com"))


# ---------------------------------------------------------------- is it working?

@pytest.fixture
def parts(monkeypatch):
    """Switches for the parts that would need a network or a PDF maker."""
    s = {"checker": True, "pdf": True}
    monkeypatch.setitem(server.PARTS, "checker", lambda: s["checker"])
    monkeypatch.setitem(server.PARTS, "pdf", lambda: s["pdf"])
    monkeypatch.setattr(server, "CHECK_KEEP_S", dict.fromkeys(server.CHECK_KEEP_S, 0))
    monkeypatch.setattr(server, "TWO_LOOKS_S", 0)                 # (the minute between two looks has its own test)
    return s


def deep(api, ip=None):                                                                      # noqa: F811
    code, _, body = call(api, "/health?deep=1", headers={"X-Forwarded-For": ip} if ip else None)
    assert body["ok"] == (code == 200) and set(body["why"]) == {k for k, ok in body["parts"].items() if not ok}
    return code, [k for k, ok in body["parts"].items() if not ok]


def test_health_notices_each_part_and_mails_the_owner_once(sq, site, mail, api, parts):      # noqa: F811
    assert deep(api) == (200, [])
    parts["checker"] = False
    for _ in range(3):
        assert deep(api) == (503, ["checker"])
    assert wait_for(lambda: to(mail, OWNER)) and quiet()
    assert to(mail, OWNER) == ["Checkup alert: Checker stopped working."]
    parts["checker"] = True
    for _ in range(3):
        assert deep(api) == (200, []) and quiet()
    assert to(mail, OWNER)[1:] == ['Checkup alert: The trouble with "checker" is over.']                    # and that is news once, too
    sq.fail_paths["/v2/"] = 500
    assert deep(api) == (503, ["payments"])
    sq.fail_paths.clear()
    sq.locations[0]["status"] = "INACTIVE"
    assert deep(api) == (503, ["payments"])
    assert call(api, "/health")[2] == {"ok": True, "service": "apex-checkup-api"}            # the page's wake-up call


def test_health_notices_mail_and_missing_settings_with_real_money(sq, site, mail, api, parts, monkeypatch):   # noqa: F811,E501
    monkeypatch.setattr(pay, "env_name", lambda: "production")
    monkeypatch.setenv("SQUARE_WEBHOOK_SIGNATURE_KEY", "k" * 22)
    monkeypatch.setenv("SQUARE_WEBHOOK_URL", "https://api.example/api/square/webhook")
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 30)
    monkeypatch.setattr(pay, "_api_base", lambda env: sq.base)
    monkeypatch.setenv("REPORT_STORE", "disk")
    assert deep(api) == (503, ["settings"])                       # is that disk still there after a restart?
    monkeypatch.setenv("REPORT_DISK_IS_PERMANENT", "1")
    assert deep(api) == (200, [])
    monkeypatch.setenv("TRUST_PROXY", "1")                        # behind a proxy, and anybody can make up an address
    assert deep(api) == (503, ["settings"])
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    assert deep(api, "203.0.113.7") == (200, [])
    monkeypatch.delenv("TRUST_PROXY")
    monkeypatch.delenv("TRUSTED_PROXY_HOPS")
    monkeypatch.delenv("ALERT_EMAIL")
    assert deep(api) == (503, ["settings"])
    monkeypatch.setenv("ALERT_EMAIL", OWNER)
    monkeypatch.delenv("REPORT_STORE")
    assert deep(api) == (503, ["settings"])
    monkeypatch.setenv("REPORT_STORE", "disk")
    monkeypatch.setenv("MAIL_BACKEND", "off")
    assert deep(api) == (503, ["emails"])


def test_health_notices_someone_who_paid_and_has_nothing(sq, site, mail, api, parts, monkeypatch):    # noqa: F811
    monkeypatch.setattr(server, "start_prewarm", lambda o: None)                             # nothing helps them
    sold(sq, "WAITING", age=600)
    server.sweep()
    assert deep(api) == (200, [])                                 # ten minutes is not an emergency
    sold(sq, "WAITINGLONG", age=3 * 3600)
    server.sweep()
    assert deep(api) == (503, ["owed"])


def test_a_busy_checker_is_not_a_broken_one(sq, monkeypatch):                                # noqa: F811
    answers = [{"ok": True}, server.BUSY, {"ok": False}]
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: answers.pop(0))
    assert [server._checker_works() for _ in range(3)] == [True, None, False]


def test_deep_health_gives_away_nothing(sq, site, mail, api, parts):                         # noqa: F811
    sold(sq, "SECRET1")
    server.sweep()
    text = json.dumps(call(api, "/health?deep=1")[2])
    assert "@" not in text and "ORD" not in text and "bobs" not in text and not any(c.isdigit() for c in text)


def test_the_owner_is_not_mailed_twice_a_day_about_one_thing(sq, mail, capsys):              # noqa: F811
    assert mailer.alert("something broke", about="A") is True and mailer.alert("something broke", about="A") is True
    assert mailer.alert("something broke", about="B") is True
    assert len(mail) == 2 and capsys.readouterr().err.count("ALERT something broke") == 2
    os.environ["ALERT_EMAIL"] = ""                                # (monkeypatch puts it back)
    assert mailer.alert("something else broke") is False


# ---------------------------------------------------------------- the sweep: everyone gets a turn, and soon

def marks(sq, o):                                                                            # noqa: F811
    return sq.orders[o]["metadata"].get("apex_ready_mailed")


def owner_hears(mail, *what):
    return wait_for(lambda: len(to(mail, OWNER)) >= len(what)) and quiet() and to(mail, OWNER) == ["Checkup alert: " + w for w in what]


def test_twenty_orders_nothing_helps_cannot_keep_the_rest_waiting(sq, site, mail, monkeypatch):               # noqa: F811
    turns = []
    monkeypatch.setattr(server, "start_prewarm", lambda o, background: turns.append(o))
    orders = [sold(sq, "QUEUE%02d" % n, age=4000 + 100 * n) for n in range(45)]              # 0 is the newest
    for so_far in (20, 40, 45):                                   # twenty at a time
        server.sweep()
        assert len(turns) == so_far
        assert server._sweep["next"] <= time.time() + server.SWEEP_SOON_S                    # someone is waiting: soon again
    assert turns == orders                                        # newest first, and everyone has had a turn
    server.sweep()
    assert len(turns) == 45                                       # they were just taken up
    server._taken_up.update({o: time.time() - server.SWEEP_AGAIN_S - 1 for o in orders[30:]})
    server.sweep()
    assert turns[45:] == orders[30:]


def test_one_order_that_breaks_never_costs_the_others_their_turn(sq, site, mail, api, monkeypatch):           # noqa: F811
    site.up = False
    orders = [sold(sq, "BREAKS%d" % n, age=7200 + n) for n in range(4)]
    for o in orders:
        sq.orders[o]["metadata"]["apex_report_delivered"] = "refund.0.aaaaaaaa.%d" % (time.time() - 900)
    sq.cut_paths = {"/v2/orders/" + orders[0]}                    # the connection drops in the middle of the answer
    real = server.finish_refund
    monkeypatch.setattr(server, "finish_refund", lambda o: real(o) if o != orders[1] else {}["odd"])
    sq.orders[orders[2]]["metadata"]["website"] = None            # something Square never sends
    assert server.sweep()["refund"] == 4
    assert refunded_money(sq, orders[3]) == 2900
    sq.cut_paths = {"/v2/payments"}                               # and a whole sweep that fails is tried again
    assert server.sweep() is None


def test_someone_who_paid_moments_before_the_crash_does_not_wait_half_an_hour(sq, site, mail, api, tmp_path, monkeypatch):  # noqa: F811,E501
    new = sold(sq, "MOMENTS", age=30)
    site.up = False
    refund_me = sold(sq, "MOMENTSREF", age=600)
    assert report(api, refund_me)[0] == 422 and pay.claim_refund(pay.get_paid_order(refund_me)) == "ok"
    site.up = True
    restart(tmp_path)
    assert server.sweep() == {"owed": 0, "report": 0, "email": 0, "refund": 0}               # too early to tell
    assert server._sweep["next"] <= time.time() + pay.CLAIM_LEASE_S
    now = time.time()
    monkeypatch.setattr(pay.time, "time", lambda: now + 200)
    assert server.sweep()["owed"] == 2
    assert wait_for(lambda: marks(sq, new) == "1" and (refunded_money(sq, refund_me) or marks(sq, refund_me) == "1"))


def test_nothing_owed_means_a_quiet_half_hour(sq, site, mail):                               # noqa: F811
    n = len(sq.headers_seen)
    server.sweep()
    assert len(sq.headers_seen) - n <= 4 and server._sweep["next"] > time.time() + server.SWEEP_EVERY_S - 60


def test_the_server_has_its_own_clock(sq, site, mail, monkeypatch):                          # noqa: F811
    """Nobody visits, and the watching workflow isn't set up."""
    import threading
    stop, ticks = threading.Event(), []
    monkeypatch.setattr(stop, "wait", lambda s: ticks.append(s) or len(ticks) > 3)
    done = []
    monkeypatch.setattr(server, "maybe_sweep", lambda: done.append(1) or {}["a hiccup"])
    server._keep_sweeping(stop)
    assert len(done) == 3 and max(ticks) <= 60

    class Stub:
        def __init__(self, *a):
            pass
        serve_forever = __init__
    started = threading.Event()
    monkeypatch.setattr(server.gate, "Gate", Stub)
    monkeypatch.setattr(server, "check_startup", lambda: None)
    monkeypatch.setattr(server, "_keep_sweeping", started.set)
    server.main()
    assert started.wait(10)


# ---------------------------------------------------------------- the alarm rings when it should, and only then

def test_a_buyer_without_an_email_address_who_has_their_report_is_no_alarm(sq, site, mail, api, parts, tmp_path):     # noqa: F811,E501
    o = sold(sq, "PHONEONLY", age=3 * 3600, email="")
    assert server.send_report_ready(o) is False                   # their report was just built, they're about to see it
    assert quiet() and mail == [] and marks(sq, o) is None
    assert report(api, o)[0] == 200
    for _ in range(2):
        server.sweep()
        assert wait_for(lambda: marks(sq, o) == "none") and deep(api) == (200, [])
        restart(tmp_path)
        assert server.sweep()["owed"] == 0
    assert mail == []


def test_a_buyer_without_an_address_who_never_opened_the_report_is_the_owners_to_find(sq, site, mail, api, tmp_path, monkeypatch):  # noqa: F811,E501
    o = sold(sq, "PHONELEFT", age=1800, email="")
    server.sweep()
    assert wait_for(lambda: server._built(o)) and quiet()
    assert mail == [] and marks(sq, o) is None                    # half an hour: they may still be looking at it
    now = time.time()
    monkeypatch.setattr(server.time, "time", lambda: now + 3600)
    for _ in range(3):
        server.sweep()
        assert owner_hears(mail, "Someone paid, left no email address and never opened their report.")
        assert wait_for(lambda: marks(sq, o) == "none")
        restart(tmp_path)
        assert server.sweep()["owed"] == 0
    assert report(api, o)[0] == 200                               # it's still theirs


def test_no_address_and_a_site_that_cannot_be_checked(sq, site, mail, tmp_path):             # noqa: F811
    o = sold(sq, "PHONEDOWN", email="")
    site.up = False
    server.sweep()
    assert owner_hears(mail, "Someone paid and has no report yet.") and wait_for(lambda: marks(sq, o) == "none")
    body = mail[0].get_content()
    assert "no email address" in body and "They got an email" not in body
    restart(tmp_path)
    assert server.sweep()["owed"] == 0 and len(mail) == 1


def test_a_refund_on_its_way_is_no_alarm(sq, site, mail, api, parts, tmp_path):              # noqa: F811
    """Square calls it PENDING for days, and the payment doesn't show the money as returned meanwhile."""
    o = sold(sq, "PENDREF", age=3 * 3600)
    site.up = False
    assert report(api, o)[0] == 422 and refund(api, o) == (200, {"ok": True, "status": "pending"})
    sq.orders[o]["metadata"]["apex_report_delivered"] = "refund.0.aaaaaaaa.%d" % (time.time() - 600)
    by_hand = sold(sq, "DASHBOARD", age=3 * 3600)                 # the owner refunded this one in the Dashboard
    sq.add_refund(sq.payments["PAY" + by_hand[-20:]], {"amount": 2900, "currency": "USD"}, "PENDING")
    restart(tmp_path)
    assert server.sweep()["owed"] == 0 and deep(api) == (200, [])
    sq.settle_refund(o, "FAILED")
    assert server.sweep()["owed"] == 1


def test_the_alarm_ends_when_the_work_is_done_not_at_the_next_sweep(sq, site, mail, api, parts):              # noqa: F811
    sold(sq, "OUTAGE", age=3 * 3600)
    back = sold(sq, "OUTAGE2", age=3 * 3600)
    sq.orders[back]["metadata"]["apex_report_delivered"] = "0.1"
    site.go.clear()
    import threading
    t = threading.Thread(target=server.sweep, daemon=True)
    t.start()
    assert wait_for(lambda: server._owed) and deep(api) == (503, ["owed"])
    site.go.set()
    t.join(20)
    assert wait_for(lambda: deep(api) == (200, []))


def test_an_order_settled_while_the_sweep_was_reading_is_not_owed(sq, site, mail, monkeypatch):               # noqa: F811
    o = sold(sq, "MEANWHILE")
    real = pay.unfinished_orders

    def slow(**k):
        rows = real(**k)
        assert server.prewarm(o) is True and wait_for(lambda: marks(sq, o) == "1")
        return rows
    monkeypatch.setattr(pay, "unfinished_orders", slow)
    assert server.sweep()["owed"] == 0 and not server._owed


@pytest.fixture
def notice(api, monkeypatch):                                                                # noqa: F811
    """Sends a payment notice about an order, signed with a key (ours is 22 times k)."""
    import base64
    import hashlib
    import hmac
    monkeypatch.setenv("SQUARE_WEBHOOK_SIGNATURE_KEY", "k" * 22)
    monkeypatch.setenv("SQUARE_WEBHOOK_URL", "https://api.example/api/square/webhook")

    def send(key, order="ORDSOMEONEELSES0000000001"):
        raw = json.dumps({"type": "payment.updated", "data": {"object": {"payment": {"order_id": order, "status": "COMPLETED"}}}}).encode()
        sig = base64.b64encode(hmac.new(key, b"https://api.example/api/square/webhook" + raw, hashlib.sha256).digest()).decode()
        return call(api, "/api/square/webhook", raw=raw, headers={"x-square-hmacsha256-signature": sig})[0]
    return send


def test_payment_notices_signed_with_another_key_are_noticed(sq, site, mail, api, parts, notice):            # noqa: F811
    o = sold(sq, "REALSALE", age=30)
    assert notice(b"another key", o) == 401 and deep(api) == (200, [])                       # we don't know yet that this one is paid
    assert report(api, o)[0] == 200
    assert notice(b"another key", o) == 401                       # Square tries again
    assert deep(api) == deep(api) == (503, ["notices"])
    assert owner_hears(mail, "Notices stopped working.")
    assert notice(b"k" * 22, o) == 200 and deep(api) == (200, [])
    assert wait_for(lambda: to(mail, OWNER)[1:] == ['Checkup alert: The trouble with "notices" is over.'])


def test_a_strangers_false_notices_are_no_alarm(sq, site, mail, api, parts, notice, monkeypatch):            # noqa: F811
    """Anybody can send us one, and anybody can open a checkout and name its order."""
    assert call(api, "/api/square/webhook", {"a": 1})[0] == 401
    own = call(api, "/api/checkout", {"url": "bobs-roofing.example"})[2]["order_id"]
    for x in ("ORDMADEUP0000000000000001", own) * 5:
        assert notice(b"a guess", x) == 401
    for junk in (b"x", b"[]", b"{}", b"[" * 5000, b'{"type": "payment.updated", "data": 7}'):
        assert call(api, "/api/square/webhook", raw=junk, headers={"x-square-hmacsha256-signature": "zz"})[0] == 401
    assert deep(api) == deep(api) == (200, []) and mail == []


def test_a_sale_that_no_notice_followed_is_noticed(sq, site, mail, api, parts, notice, monkeypatch):         # noqa: F811
    """The webhook was never set up, or points somewhere else: nothing false arrives either. A free server sleeps and is
    started anew between a sale and the look that finds this, so the storage remembers when a good notice came last."""
    monkeypatch.setattr(server, "NOTICE_SAVE", (0,))
    monkeypatch.setattr(server, "STARTED", time.time() - 7200)

    def sale(tag, age):                                                                      # (whose report is no matter here)
        sq.add(oid(tag), SITE, created=time.time() - age, delivered=True)
        sq.orders[oid(tag)]["metadata"]["apex_ready_mailed"] = "1"
        server.sweep()
    sale("BEFOREUS", 8000)                                        # before we knew anything: that proves nothing
    sale("JUSTNOW", 300)                                          # and this one's notice may still come
    assert deep(api) == (200, [])
    sale("UNHEARD", 1200)
    assert deep(api) == deep(api) == (503, ["notices"])
    assert "no payment notice" in call(api, "/health?deep=1")[2]["why"]["notices"]
    assert notice(b"k" * 22) == 200 and deep(api) == (200, []) and quiet()
    fresh_server()
    server.sweep()
    assert deep(api) == (200, [])                                 # the server before us had it
    now = time.time()
    monkeypatch.setattr(server.time, "time", lambda: now + 3600)  # they came once, and stopped
    sale("UNHEARD2", 1600)
    assert deep(api) == (503, ["notices"])
    fresh_server()
    server.sweep()
    assert deep(api) == (503, ["notices"])


def test_a_part_that_is_busy_keeps_its_last_answer_and_the_owner_hears_once(sq, site, mail, api, parts):      # noqa: F811
    parts["checker"] = None
    assert deep(api) == (200, [])                                 # busy with real work is no fault
    parts["checker"] = False
    assert [deep(api) for _ in range(3)] == [(503, ["checker"])] * 3
    parts["checker"] = None
    assert deep(api) == (503, ["checker"])
    parts["checker"] = False
    assert deep(api) == (503, ["checker"])
    assert owner_hears(mail, "Checker stopped working.") and quiet() and len(mail) == 1


# ---------------------------------------------------------------- what only a person can settle

@pytest.mark.parametrize("storage", ["disk", "off"])
def test_an_order_closed_by_hand_is_left_alone_and_the_owner_hears_once(sq, site, mail, api, tmp_path, monkeypatch, storage):  # noqa: F811,E501
    """Square refuses to update a closed order, so nothing we did for it would be remembered."""
    monkeypatch.setenv("REPORT_STORE", storage)
    o = sold(sq, "CLOSEDFIRST", email="closed@shop.example")
    done = sold(sq, "CLOSEDAFTER", delivered=True)
    for x in (o, done):
        sq.orders[x]["state"] = "COMPLETED"
    data = os.environ["APEX_DATA_DIR"]
    for n in range(3):
        assert server.sweep()["owed"] == 0
        assert owner_hears(mail, *["A buyer is still owed something, but you closed their order."] * (1 if storage == "disk" else n + 1))
        if storage == "disk":
            fresh_server()
            store_mod.default().release_email("report_ready:" + o)
            assert data == os.environ["APEX_DATA_DIR"]            # (this disk stands for the storage that lasts)
        else:
            restart(tmp_path)                                     # with nowhere to write it down, once per server
    assert to(mail, "closed@shop.example") == [] and site.runs == []
    assert report(api, o)[0] == 200                               # and the buyer's own link still works


def test_a_month_without_a_report_is_a_refund_and_the_owner_hears_once(sq, site, mail):      # noqa: F811
    sold(sq, "DAY31", age=31 * DAY)
    sold(sq, "DAY36", age=36 * DAY)
    for _ in range(2):
        assert server.sweep()["owed"] == 0
        assert owner_hears(mail, "Someone paid a month ago and never got a report.")
        fresh_server()
    assert "Refund the payment" in mail[0].get_content() and site.runs == []


def test_a_refund_that_never_got_through_stays_on_the_list(sq, site, mail, api, parts, tmp_path):            # noqa: F811
    o = sold(sq, "OLDREFUND", age=100 * DAY)
    sq.orders[o]["metadata"]["apex_report_delivered"] = "0.4"     # turned down four times
    for _ in range(3):
        assert server.sweep()["owed"] == 1 and deep(api) == (503, ["owed"])                  # also by sweeps that look less far back
    assert server._sweep["refunds"] and owner_hears(mail, "Square keeps turning a refund down.")
    restart(tmp_path)
    assert server.sweep()["owed"] == 1
    sq.add_refund(sq.payments["PAY" + o[-20:]], {"amount": 2900, "currency": "USD"}, "PENDING")      # the owner did it
    server._taken_up.clear()
    server.sweep()
    assert wait_for(lambda: deep(api) == (200, []))


def test_people_waiting_for_a_report_do_not_wait_behind_slow_refunds(sq, site, mail, monkeypatch):           # noqa: F811
    done = []
    monkeypatch.setattr(server, "finish_refund", lambda o: done.append("refund") or True)
    monkeypatch.setattr(server, "send_report_ready", lambda o, left: done.append("email") or True)
    monkeypatch.setattr(server, "start_prewarm", lambda o, background: done.append("report"))
    for n in range(3):
        sq.orders[sold(sq, "SLOW%d" % n, age=4000 + n)]["metadata"]["apex_report_delivered"] = "0.1"
        sold(sq, "MAILME%d" % n, age=5000 + n, delivered=True)
        sold(sq, "QUICK%d" % n, age=7200 + n)
    server.sweep()
    assert done == ["report"] * 3 + ["email"] * 3 + ["refund"] * 3


def test_a_renewal_that_cannot_be_stopped_uses_up_no_refund_attempts(sq, site, mail, api, monkeypatch):       # noqa: F811
    from test_money_gaps import subscriber
    o = subscriber(sq, monkeypatch, sq.add_plan_variation(2900), created=time.time() - 7200)
    site.up = False
    assert report(api, o)[0] == 422
    sq.fail_paths["/v2/subscriptions"] = 500
    assert refund(api, o)[0] == 503
    for _ in range(6):
        assert server.finish_refund(o) is False
        server._hits.clear()
    assert outcome(sq, o) == "0.0" and quiet() and to(mail, OWNER) == []
    sq.fail_paths.clear()
    assert [x["kind"] for x in pay.unfinished_orders()] == ["refund"]                        # still wanted, whatever restarts
    server.sweep()
    assert refunded_money(sq, o) == 2900 and len(sq.refunds) == 1 and to(mail, OWNER) == []


def test_square_turning_a_refund_down_is_worth_another_try(sq, site, mail, api):             # noqa: F811
    o = sold(sq, "DECLINED")
    site.up = False
    assert report(api, o)[0] == 422 and refund(api, o)[0] == 200
    sq.settle_refund(o, "FAILED")
    sq.decline_refunds = True
    assert server.finish_refund(o) is False                       # so the notice about it is kept, and tried again
    sq.decline_refunds = False
    assert server.finish_refund(o) is True and refunded_money(sq, o) == 2900
    asked = len(sq.refunds)
    assert server.finish_refund(o) is True and server.finish_refund(sold(sq, "HASIT", delivered=True)) is True
    assert len(sq.refunds) == asked


# ---------------------------------------------------------------- reading Square

def test_checkouts_nobody_paid_never_hide_someone_who_did(sq, site, mail, monkeypatch):      # noqa: F811
    monkeypatch.setattr(pay, "_request", sq.direct)
    sq.page_size = 100
    o = sold(sq, "WAITING")
    for i in range(3000):
        sq.add("ORDABANDONED%014d" % i, SITE, paid=None, created=time.time() - 600)
    n = len(sq.headers_seen)
    assert [x["order_id"] for x in pay.unfinished_orders()] == [o]
    assert len(sq.headers_seen) - n <= 4 and sq.order_searches == []


def test_more_than_a_hundred_paid_orders_are_all_looked_at(sq, monkeypatch):                 # noqa: F811
    monkeypatch.setattr(pay, "_request", sq.direct)
    sq.page_size = 100
    want = {sold(sq, "MANY%03d" % n, age=4000 + n) for n in range(250)}
    sold(sq, "SHOPSALE", marker=None)
    info = {}
    assert {x["order_id"] for x in pay.unfinished_orders(info=info)} == want == set(info["paid"])


def test_too_many_payments_to_read_is_said_out_loud(sq, site, mail, api, parts, monkeypatch):                 # noqa: F811
    monkeypatch.setattr(pay, "MAX_PAYMENT_PAGES", 2)
    for n in range(8):
        sold(sq, "BUSY%d" % n, age=4000 + n, delivered=True)
        sq.orders[oid("BUSY%d" % n)]["metadata"]["apex_ready_mailed"] = "1"
    server.sweep()
    assert deep(api) == (503, ["owed"]) and owner_hears(mail, "We can't see all your payments.")
    monkeypatch.setattr(pay, "MAX_PAYMENT_PAGES", 20)
    server.sweep()
    assert deep(api) == (200, [])


@pytest.mark.parametrize("path", ["/v2/payments", "/v2/orders/batch-retrieve"])
def test_a_page_square_does_not_give_us_is_not_the_end_of_the_list(sq, site, mail, path):    # noqa: F811
    sold(sq, "PAGED")
    sq.fail_paths[path] = 400                                     # not even a 5xx
    with pytest.raises(pay.SquareUnavailable):
        pay.unfinished_orders()
    assert server.sweep() is None


@pytest.mark.parametrize("path", ["/v2/orders/search", "/v2/subscriptions/search"])
def test_a_search_square_does_not_answer_is_not_an_empty_one(sq, path):                      # noqa: F811
    sq.fail_paths[path] = 400
    with pytest.raises(pay.SquareUnavailable):
        pay._search_orders("L", customer_ids=["CUST"]) if "orders" in path else pay._search_subscriptions()


def invoice_buyer(sq, monkeypatch, tag="INVOICE"):                                           # noqa: F811
    """A monthly buyer whose first month Square charged on an invoice of its own: the checkout's order has no payment."""
    var, t = sq.add_plan_variation(2900), time.time() - 7200
    monkeypatch.setenv("SQUARE_MONITOR_PLAN_VARIATION_ID", var)
    cust = sq.add_customer("CUST" + tag + "01", "monthly@shop.example")
    sq.add(oid(tag), SITE, plan="monitor", customer_id=cust, paid=None, created=t)
    sq.subscribe("SUB" + tag + "0001", cust, variation=var, created=t)
    sq.add_invoice("SUB" + tag + "0001", created=t)
    return oid(tag)


def test_a_monthly_buyer_billed_on_an_invoice_is_found(sq, site, mail, monkeypatch, tmp_path):                # noqa: F811
    o = invoice_buyer(sq, monkeypatch)
    assert server.sweep()["report"] == 1
    assert wait_for(lambda: marks(sq, o) == "1") and len(to(mail, "monthly@shop.example")) == 1
    restart(tmp_path)
    assert server.sweep()["owed"] == 0
    sold(sq, "OTHERS")
    sq.fail_paths["/v2/subscriptions"] = 500                      # trouble there costs only those buyers
    assert server.sweep()["owed"] == 1


@pytest.mark.parametrize("on_order", [True, False])
def test_a_new_server_recognises_old_subscribers(sq, site, mail, monkeypatch, on_order):     # noqa: F811
    """Their link works as long as they pay, which is longer than a sweep looks back."""
    var, t = sq.add_plan_variation(2900), time.time() - 300 * DAY
    monkeypatch.setenv("SQUARE_MONITOR_PLAN_VARIATION_ID", var)
    for n in range(3):
        cust = sq.add_customer("CUSTOLD%05d" % n, "old%d@shop.example" % n)
        sq.add(oid("OLDSUB%d" % n), SITE, plan="monitor", customer_id=cust, created=t + n * 40 * DAY, delivered=True)
        if not on_order:
            del sq.orders[oid("OLDSUB%d" % n)]["customer_id"]
        sq.subscribe("SUBOLD%05d" % n, cust, variation=var, created=t + n * 40 * DAY)
    old = sold(sq, "LASTWEEK", age=7 * DAY, delivered=True)
    server.sweep()
    assert set(server._orders_paid) == {old} | {oid("OLDSUB%d" % n) for n in range(3)}


# ---------------------------------------------------------------- two servers at once: every redeploy does that

OTHER = "0bbbbbb0"


def test_two_servers_never_send_the_same_email(sq, site, mail, monkeypatch):                 # noqa: F811
    o = sold(sq, "TWOMAILS")
    paid = pay.get_paid_order(o)
    assert pay.claim_mail(paid, server=OTHER) == "ok"             # the other server is just sending it
    assert server.prewarm(o) is True and mail == []
    assert pay.claim_mail(paid) == "busy" and pay.claim_mail(paid, server=OTHER) == "ok"
    assert pay.mark_mailed(paid)
    assert wait_for(lambda: server._emailed(o)) and quiet() and mail == []                   # we looked again: it went out
    assert pay.claim_mail(pay.get_paid_order(o)) == "sent"


def test_an_email_whose_sender_died_still_goes_out(sq, site, mail, tmp_path):                # noqa: F811
    o = sold(sq, "DIEDSENDING")
    assert pay.claim_mail(pay.get_paid_order(o), server=OTHER, now=time.time() - pay.MAIL_LEASE_S + 30) == "ok"
    assert server.sweep()["owed"] == 0 and server._sweep["next"] <= time.time() + 60         # maybe it's being sent right now
    assert pay.claim_mail(pay.get_paid_order(o), server=OTHER, now=time.time() - pay.MAIL_LEASE_S - 1) == "ok"
    assert server.sweep()["report"] == 1
    assert wait_for(lambda: marks(sq, o) == "1") and len(mail) == 1


def test_two_servers_never_send_the_trouble_email_twice(sq, site, mail):                     # noqa: F811
    o = sold(sq, "TWOTROUBLES")
    site.up = False
    assert pay.claim_mail(pay.get_paid_order(o), server=OTHER) == "ok"
    assert server.send_check_trouble(o) is False and mail == []
    assert pay.claim_mail(pay.get_paid_order(o), server=OTHER, now=time.time() - 9999) == "ok"
    assert server.send_check_trouble(o) is True and to(mail, "buyer@example.com")


# ---------------------------------------------------------------- the watching workflow

def test_the_watcher_never_shows_an_old_answer(tmp_path):
    """Its first look finds a server that answers, the next ones find nothing at all."""
    import subprocess
    path = os.path.join(os.path.dirname(HERE), "..", "..", ".github", "workflows", "apex-watch.yml")
    script = "\n".join(x[10:] for x in open(path).read().split("        run: |\n")[1].splitlines())
    (tmp_path / "bin").mkdir()
    for name, text in (("sleep", "exit 0"),
                       ("curl", 'n=$(cat "$T/n" 2>/dev/null || echo 0); echo $((n+1)) > "$T/n"\n[ "$n" = 0 ] || exit 7\n'
                                'while [ "$1" != -o ]; do shift; done; echo "{\\"payments\\": false}" > "$2"; printf 503')):
        (tmp_path / "bin" / name).write_text("#!/bin/bash\n" + text + "\n")
        (tmp_path / "bin" / name).chmod(0o755)
    p = subprocess.run(["bash", "-e", "-c", script], capture_output=True, text=True, env={
        "PATH": f"{tmp_path}/bin:" + os.environ["PATH"], "T": str(tmp_path), "RUNNER_TEMP": str(tmp_path),
        "APEX_API_BASE": "https://api.example"})
    assert p.returncode == 1 and p.stdout.count("API answered") == 5 and p.stdout.count('"payments": false') == 1
