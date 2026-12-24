"""The owner hears what needs them, once, and nothing else: two looks before an alarm, the server's own clock, odd
money, buyers no email reaches. And real sales wait until the settings are right.
Real server code, a fake Square, a fake mail server and captured emails on loopback; no network."""
import json
import os
import sys
import tempfile
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import gate  # noqa: E402
import mailer  # noqa: E402
import monitor  # noqa: E402
import server  # noqa: E402
import square_api as pay  # noqa: E402
import vault  # noqa: E402
from test_floods import _ask, anyone, base, small, web  # noqa: E402,F401
from test_money_gaps import DAY, SITE, api, fresh_server, oid, outcome, refund, refunded_money, report, site, sq  # noqa: E402,F401
from test_nobody_left_behind import OWNER, deep, mail, marks, owner_hears, parts, quiet, restart, sold, to  # noqa: E402,F401
from test_saved_reports import s3  # noqa: E402,F401
from test_v2_server import call, result, smtp, tls_pair, wait_for  # noqa: E402,F401

FULL = 2900


@pytest.fixture
def clock(monkeypatch):
    """Time that only moves when a test says so."""
    now = [time.time()]
    monkeypatch.setattr(server.time, "time", lambda: now[0])
    return lambda seconds: now.__setitem__(0, now[0] + seconds)


def owners(mail):
    return [x.removeprefix("Checkup alert: ") for x in to(mail, OWNER)]


# ---------------------------------------------------------------- one bad look is a hiccup

@pytest.fixture
def looks(monkeypatch):
    """What each part answers; the real clock's rules stay as they are."""
    s = dict.fromkeys(server.PARTS, True)
    for k in s:
        monkeypatch.setitem(server.PARTS, k, lambda k=k: s[k])
    return s


def test_a_hiccup_is_no_alarm_and_trouble_is_told_a_minute_later(sq, site, mail, looks, clock):              # noqa: F811
    assert server.status()["ok"]
    clock(1800)
    looks["payments"] = False
    assert not server.status()["ok"]                              # who looks sees it at once
    assert server._look["next"] - time.time() == server.TWO_LOOKS_S + 5                      # and the server looks again soon
    clock(30)
    server.status()
    looks["payments"] = True
    clock(35)
    assert server.status()["ok"] and quiet() and mail == []
    clock(1800)
    looks["payments"] = False
    server.status()
    clock(59)
    server.status()
    assert quiet() and mail == []
    clock(6)
    server.status()
    assert owner_hears(mail, "Payments stopped working.")
    clock(65)
    server.status()
    assert server._look["next"] - time.time() == server.LOOK_TROUBLE_S                       # they know: now for the good news
    for _ in range(20):
        clock(300)
        server.status()
    assert quiet() and len(mail) == 1
    looks["payments"] = True
    clock(300)
    for _ in range(3):
        server.status()
        clock(300)
    assert wait_for(lambda: owners(mail) == ["Payments stopped working.", 'The trouble with "payments" is over.'])
    assert "UTC" in mail[1].get_content() and server._look_again_in() == server.LOOK_EVERY_S


def test_a_part_that_keeps_going_up_and_down_is_not_told_all_day(sq, site, mail, looks, clock):              # noqa: F811
    def once():
        looks["storage"] = False
        for _ in range(2):
            server.status()
            clock(65)
        assert quiet()
        looks["storage"] = True
        server.status()
        clock(700)
        assert quiet()
    for _ in range(6):
        once()
    assert owners(mail) == ["Storage stopped working.", 'The trouble with "storage" is over.'] * 3
    assert "until tomorrow" in mail[4].get_content() and "until tomorrow" not in mail[2].get_content()
    clock(86400)
    once()
    assert owners(mail)[6:] == ["Storage stopped working.", 'The trouble with "storage" is over.']


def test_a_restart_neither_repeats_the_alarm_nor_forgets_the_good_news(sq, site, mail, looks, clock):        # noqa: F811
    """A free server is started anew whenever somebody wakes it."""
    looks["checker"] = False
    for _ in range(5):
        for _ in range(3):
            server.status()
            clock(65)
        assert quiet()
        fresh_server()
    assert owners(mail) == ["Checker stopped working."]
    looks["checker"] = True
    server.status()
    assert wait_for(lambda: owners(mail)[1:] == ['The trouble with "checker" is over.']) and quiet()
    fresh_server()
    clock(65)
    server.status()
    assert quiet() and len(mail) == 2


def test_a_new_server_that_knows_nothing_yet_sends_no_good_news(sq, site, mail, looks, clock, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "start_prewarm", lambda *a, **k: None)
    sold(sq, "STUCK", age=3 * 3600)
    server.sweep()
    for _ in range(2):
        server.status()
        clock(65)
    assert owner_hears(mail, "Someone who paid is still waiting.")
    fresh_server()
    server.status()
    assert quiet() and len(mail) == 1                             # it hasn't asked Square yet
    server.sweep()
    server.status()
    assert quiet() and len(mail) == 1
    sq.orders[oid("STUCK")]["metadata"]["apex_report_delivered"] = "1"
    sq.orders[oid("STUCK")]["metadata"]["apex_ready_mailed"] = "1"
    clock(10)
    server.sweep()
    server.status()
    assert wait_for(lambda: owners(mail)[1:] == ["Everyone who paid has been taken care of."])


def test_trouble_with_the_emails_themselves_is_told_when_they_work_again(sq, site, mail, looks, clock, monkeypatch):    # noqa: F811,E501
    monkeypatch.setattr(server, "ALERT_RETRIES", (0,))
    real = mailer.send
    monkeypatch.setattr(mailer, "send", lambda *a, **k: False)
    looks["emails"] = False
    for _ in range(3):
        server.status()
        clock(65)
        assert quiet()
    monkeypatch.setattr(mailer, "send", real)
    looks["emails"] = True
    server.status()
    assert wait_for(lambda: owners(mail) == ['The trouble with "emails" is over.'])


def test_the_server_looks_at_itself_without_being_asked(sq, site, mail, looks, monkeypatch):                 # noqa: F811
    done = server.threading.Event()

    class Fast:
        def wait(self, s):
            time.sleep(0.02)
            return done.is_set()
    looks["storage"] = False
    monkeypatch.setattr(server, "TWO_LOOKS_S", 0)
    monkeypatch.setattr(server, "CHECK_KEEP_S", dict.fromkeys(server.CHECK_KEEP_S, 0))
    monkeypatch.setattr(server, "_look_again_in", lambda: 0)
    server._look["next"] = 0
    t = server.threading.Thread(target=server._keep_sweeping, args=(Fast(),), daemon=True)
    t.start()
    try:
        assert wait_for(lambda: owners(mail) == ["Storage stopped working."])
        looks["storage"] = True
        assert wait_for(lambda: owners(mail)[1:] == ['The trouble with "storage" is over.'])
    finally:
        done.set()
        t.join(5)
    assert server.LOOK_EVERY_S <= 1800 and server.SWEEP_EVERY_S <= 1800


def test_a_stale_answer_about_mail_or_storage_is_no_second_look(sq, mail, smtp, s3, monkeypatch):            # noqa: F811
    """works() answers from memory and looks again behind the scenes. The owner's alarm must rest on two real looks."""
    monkeypatch.setenv("ALERT_EMAIL", OWNER)
    smtp.login_ok, s3.down = False, 403
    assert server.PARTS["emails"]() is False and server.PARTS["storage"]() is False
    smtp.login_ok, s3.down = True, 0
    assert server.PARTS["emails"]() is False                      # asked a moment ago
    with mailer._health_lock:
        mailer._health["until"] = 0
    vault._state["until"] = 0
    assert server.PARTS["emails"]() is True and server.PARTS["storage"]() is True


# ---------------------------------------------------------------- is anybody outside looking?

@pytest.fixture
def real(sq, mail, monkeypatch):                                                             # noqa: F811
    """Every setting that real sales need, filled in rightly."""
    monkeypatch.setattr(pay, "env_name", lambda: "production")
    monkeypatch.setattr(pay, "_api_base", lambda env: sq.base)
    for k, v in {"SQUARE_WEBHOOK_SIGNATURE_KEY": "k" * 22, "SQUARE_WEBHOOK_URL": "https://api.example/api/square/webhook",
                 "ADMIN_TOKEN": "t" * 30, "REPORT_STORE": "disk", "REPORT_DISK_IS_PERMANENT": "1", "TRUST_PROXY": "1",
                 "TRUSTED_PROXY_HOPS": "1"}.items():
        monkeypatch.setenv(k, v)


def test_the_owner_hears_once_that_nobody_watches_also_across_restarts(api, site, mail, real, parts, clock, monkeypatch):    # noqa: F811,E501
    assert deep(api, "9.9.9.9")[0] == 200 and quiet()
    for _ in range(3):                                            # the owner's own looks don't count: they can't look at night
        clock(20 * 3600)
        fresh_server()
        code, _, body = call(api, "/health?deep=1", headers={"X-Forwarded-For": "9.9.9.9"})
        assert code == 200 and quiet()                            # nothing is broken
    assert body["notes"] == [server.NO_WATCHER] and owners(mail) == ["Nobody is watching your checkup from outside."]
    me = {"Authorization": "Bearer " + "t" * 30, "X-Forwarded-For": "9.9.9.9"}
    assert call(api, "/api/admin/summary?sales=0", headers=me)[2]["notes"] == [server.NO_WATCHER]
    assert call(api, "/health?deep=1&by=watch", headers={"X-Forwarded-For": "9.9.9.9"})[2]["notes"] == [] and quiet()
    fresh_server()
    clock(3600)
    assert call(api, "/health?deep=1", headers={"X-Forwarded-For": "9.9.9.9"})[2]["notes"] == []
    clock(2 * DAY)
    server.status()
    assert wait_for(lambda: len(mail) == 2)                       # it stopped again: that is news


def test_practice_mode_says_so(sq, site, mail, looks):                                       # noqa: F811
    assert server._side_notes(False) == server.status()["notes"] and "sandbox" in server.status()["notes"][0]
    os.environ["MAIL_BACKEND"] = "off"                            # (monkeypatch puts it back)
    got = server.status()
    assert got["parts"]["emails"] is True and "emails are off" in got["notes"][1]


# ---------------------------------------------------------------- real sales wait for the settings

@pytest.mark.parametrize("change,why", [
    ({"TRUSTED_PROXY_HOPS": None}, "TRUSTED_PROXY_HOPS is not set"), ({"TRUSTED_PROXY_HOPS": "one"}, "TRUSTED_PROXY_HOPS"),
    ({"SQUARE_WEBHOOK_URL": "not an address"}, "SQUARE_WEBHOOK_URL"), ({"SQUARE_WEBHOOK_URL": "http://api.example/api/square/webhook"}, "https"),
    ({"SQUARE_WEBHOOK_URL": "https://api.example/"}, pay.WEBHOOK_PATH), ({"SQUARE_WEBHOOK_URL": "https://api.example/api/square/webhook "}, "WEBHOOK_URL"),
    ({"APEX_DATA_DIR": None}, "APEX_DATA_DIR"), ({"ALERT_EMAIL": None}, "ALERT_EMAIL")])
def test_real_sales_wait_and_say_why(sq, site, mail, real, looks, monkeypatch, capsys, tmp_path, change, why):          # noqa: F811,E501
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))       # (where things go without APEX_DATA_DIR)
    assert server.can_sell("checkup") and server.status()["ok"]
    for k, v in change.items():
        monkeypatch.setenv(k, v) if v is not None else monkeypatch.delenv(k)
    assert not server.can_sell("checkup")
    got = server.status()
    assert got["parts"]["settings"] is False and why in got["why"]["settings"]
    monkeypatch.delenv("SELFSERVE_TEST_ALLOW_LOOPBACK")
    server.check_startup()
    err = capsys.readouterr().err
    assert why in err and "nothing is on sale" in err


def test_a_folder_for_temporary_files_is_no_lasting_disk(sq, monkeypatch, tmp_path):         # noqa: F811
    monkeypatch.setenv("REPORT_STORE", "disk")
    monkeypatch.setenv("REPORT_DISK_IS_PERMANENT", "1")
    monkeypatch.delenv("SELFSERVE_TEST_ALLOW_LOOPBACK")
    (tmp_path / "link").symlink_to(tempfile.gettempdir())
    for bad in ("data", "/tmp/x", tempfile.gettempdir(), str(tmp_path / "link" / "y"), "/var/tmp"):
        monkeypatch.setenv("APEX_DATA_DIR", bad)
        assert not vault.chosen(), bad
    for good in ("/var/data", "/tmpfiles-of-mine"):
        monkeypatch.setenv("APEX_DATA_DIR", good)
        assert vault.chosen(), good


def test_with_production_square_and_mail_off_emails_never_says_true(sq, site, mail, real, monkeypatch):      # noqa: F811
    for k in ("checker", "pdf"):
        monkeypatch.setitem(server.PARTS, k, lambda: True)
    monkeypatch.setenv("MAIL_BACKEND", "off")
    for _ in range(2):
        got = server.status()
        assert got["parts"]["emails"] is False and "MAIL_BACKEND is off" in got["why"]["emails"] and not server.can_sell("checkup")


def test_the_owner_measures_before_anything_is_sold(web, sq, mail, real, monkeypatch):       # noqa: F811
    """The number isn't set, so nothing is on sale, and the measuring page answers all the same."""
    monkeypatch.delenv("TRUSTED_PROXY_HOPS")
    me = {"Authorization": "Bearer " + "t" * 30}

    def measure(sent):
        got = call(base(web), "/api/admin/summary?proxies=1", headers=dict(me, **{"X-Forwarded-For": sent} if sent else {}))[2]
        return got["entries"], got["address"]
    assert not server.can_sell("checkup")
    assert measure("203.0.113.7, 10.0.0.1") == (2, "203.0.113.7")
    for hops, counts in (("2", "203.0.113.7"), ("1", "10.0.0.1"), ("3", "127.0.0.1")):       # only the right one gives your own address
        monkeypatch.setenv("TRUSTED_PROXY_HOPS", hops)
        assert measure("203.0.113.7, 10.0.0.1") == (2, counts)
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "2")
    assert measure("6.6.6.6, 203.0.113.7, 10.0.0.1") == (3, "203.0.113.7")
    assert measure("") == (0, "127.0.0.1")
    assert "address" not in call(base(web), "/api/admin/summary?proxies=1", headers={"X-Forwarded-For": "1.1.1.1"})[2]


def test_a_number_that_is_too_high_is_noticed(web, sq, site, mail, real, looks, monkeypatch):               # noqa: F811
    ask = lambda path, **h: call(base(web), path, headers=h)[2]                               # noqa: E731
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "2")
    for _ in range(5):
        ask("/health")                                            # the host's own look, from inside
    assert server.status()["ok"]
    ask("/api/plans", **{"X-Forwarded-For": "203.0.113.7"})
    got = server.status()
    assert got["parts"]["settings"] is False and "higher than the number" in got["why"]["settings"]
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    for _ in range(3):
        ask("/api/plans", **{"X-Forwarded-For": "203.0.113.7"})
    assert server.status()["ok"]


# ---------------------------------------------------------------- money that isn't one payment of the full price

def pay_part(sq, o, cents, n=1, age=3650, **kw):                                             # noqa: F811
    first = sq.payments["PAY" + o[-20:]]
    p = dict(first, id="PAYPART%d" % n + o[-16:], amount_money={"amount": cents, "currency": "USD"},
             created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age)), **kw)
    p.pop("refund_ids", None)
    sq.payments[p["id"]] = p
    sq.orders[o]["tenders"].append({"id": "T" + p["id"], "payment_id": p["id"]})
    return p


def bought(sq, tag, first=FULL, age=3700, **kw):                                             # noqa: F811
    """An order from our own checkout, so it says what it asked."""
    o = sold(sq, tag, age=age, **kw)
    sq.orders[o]["metadata"]["price_cents"] = str(FULL)
    sq.payments["PAY" + o[-20:]]["amount_money"]["amount"] = first
    return o


def all_back(sq, o):                                                                         # noqa: F811
    return sum(sq.live_refunds(p) for p in sq.payments.values() if p["order_id"] == o)


def test_a_gift_card_and_a_card_are_one_payment(sq, site, mail, api):                        # noqa: F811
    o = bought(sq, "SPLIT", 1000)
    pay_part(sq, o, 1900)
    assert server.sweep()["report"] == 1 and wait_for(lambda: marks(sq, o) == "1")
    assert report(api, o)[0] == 200 and to(mail, OWNER) == []
    got = pay.sales_summary()
    assert (got["orders"], got["gross_cents"], len(got["recent"])) == (1, FULL, 1)
    assert [x["order_id"] for x in pay.find_orders("buyer@example.com")] == [o]


def test_two_equal_payments_are_two_refunds(sq, site, mail, api):                            # noqa: F811
    """Square answers a repeated key with its first answer: with one key for both, the second half would never go back."""
    o = bought(sq, "HALVES", 1450)
    pay_part(sq, o, 1450)
    site.up = False
    report(api, o)
    assert refund(api, o)[0] == 200 and all_back(sq, o) == FULL


def test_both_payments_go_back(sq, site, mail, api):                                         # noqa: F811
    o = bought(sq, "SPLITBACK", 1000)
    other = pay_part(sq, o, 1900)
    site.up = False
    assert report(api, o)[0] == 422 and refund(api, o) == (200, {"ok": True, "status": "pending"})
    assert all_back(sq, o) == FULL and len({r["idempotency_key"] for r in sq.refunds}) == 2
    assert refund(api, o)[0] == 200 and all_back(sq, o) == FULL
    site.up = True
    assert report(api, o)[0] == 402
    sq.refund_rows[other["refund_ids"][0]]["status"] = "FAILED"   # one of them fails days later: only that one is made again
    sq._total_refunds(other)
    server.refund_failed_later(other["id"])
    assert wait_for(lambda: all_back(sq, o) == FULL) and len(sq.refunds) == 3 and report(api, o)[0] == 402


def test_half_a_refund_never_opens_the_report_again(sq, site, mail, api, tmp_path, monkeypatch):             # noqa: F811
    o = bought(sq, "HALFWAY", 1000)
    other = pay_part(sq, o, 1900)
    site.up = False
    report(api, o)
    real = pay._refund_part
    monkeypatch.setattr(pay, "_refund_part", lambda paid, pid, cents, key: real(paid, pid, cents, key) if pid == other["id"] else
                        (_ for _ in ()).throw(pay.RefundFailed("no")))
    code, body = refund(api, o)
    assert code == 502 and "by hand" in body["error"] and all_back(sq, o) == 1900
    site.up = True
    assert report(api, o)[0] == 422                               # not the report and the money too
    assert owner_hears(mail, "A part of a refund has to be made by hand.")
    restart(tmp_path)
    monkeypatch.setattr(pay, "_refund_part", real)
    sq.orders[o]["metadata"]["apex_report_delivered"] = "refund.0.aaaaaaaa.%d" % (time.time() - 600)
    assert server.sweep()["refund"] == 1 and all_back(sq, o) == FULL                         # Square changed its mind: the rest follows


def test_the_last_part_turned_down_after_an_earlier_part_went_back(sq, site, mail, api):       # noqa: F811
    """$10 went back some time ago and the other $19 is refused now. "No money has moved" would be untrue."""
    o = bought(sq, "LASTPART", 1000)
    pay_part(sq, o, 1900)
    sq.add_refund(sq.payments["PAY" + o[-20:]], {"amount": 1000, "currency": "USD"}, "COMPLETED")
    site.up = False
    report(api, o)
    sq.decline_refunds = True
    code, body = refund(api, o)
    assert code == 502 and "by hand" in body["error"] and all_back(sq, o) == 1000
    assert owner_hears(mail, "A part of a refund has to be made by hand.")
    site.up = True
    assert report(api, o)[0] == 422                               # and the report stays closed


def test_a_part_square_will_not_show_is_not_a_part_that_is_missing(sq, site, mail, api):     # noqa: F811
    o = bought(sq, "HIDDENPART", 1000)
    other = pay_part(sq, o, 1900)
    sq.fail_paths["/v2/payments/" + other["id"]] = 403
    assert report(api, o)[0] == 503                               # "try again", not "you paid too little"
    sq.fail_paths.clear()
    assert report(api, o)[0] == 200


def test_a_payment_for_another_order_pays_nothing_here(sq, site, mail, api):                 # noqa: F811
    o, rich = bought(sq, "BORROWER", 1000), bought(sq, "RICH")
    sq.orders[o]["tenders"] = [{"id": "T", "payment_id": "PAY" + rich[-20:]}]
    assert report(api, o)[0] == 402 and report(api, rich)[0] == 200


def test_two_currencies_never_add_up(sq, site, mail, api):                                   # noqa: F811
    o = bought(sq, "MIXED", 1000)
    pay_part(sq, o, 1900)["amount_money"]["currency"] = "CAD"
    assert report(api, o)[0] == 402
    o = bought(sq, "MIXED2", 1000)
    pay_part(sq, o, 1900)
    sq.payments["PAY" + o[-20:]]["amount_money"]["currency"] = "CAD"
    assert report(api, o)[0] == 402


def test_paid_too_much_is_told_even_after_a_small_refund(sq, site, mail, api):               # noqa: F811
    o = bought(sq, "TWICELESS")
    sq.add_refund(pay_part(sq, o, FULL), {"amount": 500, "currency": "USD"}, "COMPLETED")
    server.sweep()
    assert owner_hears(mail, "Someone paid more than the price.")


@pytest.mark.parametrize("plan", ["checkup", "monitor"])
def test_the_email_about_a_failed_check_lets_people_cancel(plan):
    """The terms promise it: every email leads to the dashboard, and a monthly plan's terms come by email."""
    _, body = server.mailer.compose("check_trouble", "a@b.example", order_id="ORDERORDER12", site="a.example", plan=plan,
                                    terms={"first_cents": 2900, "cents": 2900})
    assert "/dashboard.html?order_id=ORDERORDER12" in body and ("$29 a month" in body) is (plan == "monitor")


def test_a_buyer_of_the_monthly_plan_gets_its_terms_when_the_check_fails(sq, site, mail, monkeypatch):      # noqa: F811
    o = sold(sq, "MONTHLYDOWN")
    monkeypatch.setattr(server, "plan_of", lambda sess: "monitor")
    monkeypatch.setattr(server, "monitor_terms", lambda: {"first_cents": 2900, "cents": 2900})
    assert server.send_check_trouble(o) is True and wait_for(lambda: to(mail, "buyer@example.com"))
    assert "$29 a month" in [m for m in mail if m["To"] == "buyer@example.com"][0].get_content()


def test_when_square_turns_down_the_first_part_no_money_moved_and_the_report_is_possible(sq, site, mail, api):    # noqa: F811,E501
    o = bought(sq, "NOPART", 1000)
    pay_part(sq, o, 1900)
    site.up = False
    report(api, o)
    sq.decline_refunds = True
    assert refund(api, o)[0] == 502 and all_back(sq, o) == 0 and outcome(sq, o) == "0.1"
    site.up = True
    assert report(api, o)[0] == 200


@pytest.mark.parametrize("how", ["short", "short split", "other money"])
def test_too_little_money_is_told_once_and_buys_nothing(sq, site, mail, api, how):           # noqa: F811
    o = bought(sq, "SHORT", 1000)
    if how == "short split":
        pay_part(sq, o, 1000)
    if how == "other money":
        sq.payments["PAY" + o[-20:]]["amount_money"] = {"amount": FULL, "currency": "CAD"}
    code, body = report(api, o)
    assert code == 402 and "not its full price" in body["error"]
    for _ in range(3):
        assert server.sweep()["owed"] == 0
        assert owner_hears(mail, "Money came in for an order, but not its full price.")
        fresh_server()
    text = mail[0].get_content()
    assert "bobs-roofing.example" in text and {"short": "$10", "short split": "$20", "other money": "29 CAD"}[how] in text


def test_money_that_may_still_be_coming_or_that_someone_settled_is_no_news(sq, site, mail):  # noqa: F811
    bought(sq, "FRESH", 1000, age=600)                            # the rest may follow
    o = bought(sq, "BANK", 1000)
    pay_part(sq, o, 1900, status="PENDING")                       # and here it does
    with pytest.raises(pay.PaymentPending):
        pay.get_paid_order(o)
    o = bought(sq, "BACK", 1000)
    sq.add_refund(sq.payments["PAY" + o[-20:]], {"amount": 1000, "currency": "USD"}, "PENDING")
    o = bought(sq, "SETTLED", 1000)
    sq.orders[o]["state"] = "COMPLETED"
    bought(sq, "EDGE", 1000, age=34.5 * DAY)                      # a part of it may be just out of sight
    o = sold(sq, "OLDORDER", amount=1000)                         # doesn't say what it asked: today's price proves nothing
    assert server.sweep()["owed"] == 0 and quiet() and mail == []


def test_paying_twice_gets_the_report_and_the_owner_hears_until_it_went_back(sq, site, mail, api):           # noqa: F811
    o = bought(sq, "TWICE")
    twin = pay_part(sq, o, FULL)
    server.sweep()
    assert owner_hears(mail, "Someone paid more than the price.") and wait_for(lambda: marks(sq, o) == "1")
    assert report(api, o)[0] == 200
    sq.add_refund(twin, {"amount": FULL, "currency": "USD"}, "COMPLETED")
    server._reports.clear()
    assert report(api, o)[0] == 200 and pay.get_paid_order(o)["refunded"] is False           # they still paid for one
    o = bought(sq, "TWICESETTLED")
    sq.add_refund(pay_part(sq, o, FULL), {"amount": FULL, "currency": "USD"}, "COMPLETED")
    fresh_server()
    server.sweep()
    assert quiet() and len(to(mail, OWNER)) == 1


def test_the_newest_payment_says_when_an_order_was_paid(sq, site, mail):                     # noqa: F811
    """Both ways of reading it, or the sweep and the link would disagree about the month."""
    o = bought(sq, "NEWEST", 1000, age=31 * DAY)
    pay_part(sq, o, 1900, age=29 * DAY)
    assert abs(pay.get_paid_order(o)["created"] - (time.time() - 29 * DAY)) < 5
    row, = pay.unfinished_orders()
    assert abs(row["created"] - (time.time() - 29 * DAY)) < 5 and row["amount"] == FULL


def test_the_sweep_keeps_little_of_a_payment(sq, monkeypatch):                               # noqa: F811
    o = sold(sq, "SLIM")
    sq.payments["PAY" + o[-20:]].update(card_details={"card": {"fingerprint": "x" * 500}}, receipt_url="https://x" * 50)
    for n in range(5):
        sq.add("SHOPSALE%016d" % n, "", marker=None)
    kept = []
    real = pay._as_one
    monkeypatch.setattr(pay, "_as_one", lambda pays: kept.extend(pays) or real(pays))
    assert len(pay.unfinished_orders()) == 1 and len(kept) == 1   # what isn't ours is gone before the next page is read
    assert set(kept[0]) <= {*pay.PAY_KEEP, "amount_money", "refunded_money", "refund_ids"}


# ---------------------------------------------------------------- buyers no email reaches

@pytest.fixture
def refusing(sq, smtp, monkeypatch):                                                         # noqa: F811
    """A real conversation with a mail server that takes everything but the buyer's address."""
    monkeypatch.setenv("ALERT_EMAIL", OWNER)
    monkeypatch.setenv("REPORT_STORE", "disk")
    for k in ("PREWARM_DELAYS", "READY_RETRIES", "TROUBLE_RETRIES", "MARK_RETRIES"):
        monkeypatch.setattr(server, k, (0.05,) * 6)
    monkeypatch.setattr(server, "ALERT_RETRIES", (0, 0.05, 0.05))
    smtp.dead = ("buyer@example.com",)
    assert mailer.works()
    return smtp


def told(smtp):                                                                              # noqa: F811
    from email import message_from_string
    got = [message_from_string(m["data"]) for m in smtp.messages if OWNER in m["rcpt"][0]]
    return [m for m in got if m["Subject"].startswith("Checkup alert")]


def test_an_address_that_refuses_us_three_times_is_the_owners(sq, site, refusing, parts, api, tmp_path, capsys):      # noqa: F811,E501
    o = sold(sq, "REFUSED", age=3 * 3600)
    server.sweep()
    assert wait_for(lambda: marks(sq, o) == "none") and quiet()
    assert sum("buyer@example.com" in c for c in refusing.commands) == 3
    text, = [m.get_payload(decode=True).decode() for m in told(refusing)]
    assert "bobs-roofing.example" in text and "refused our emails three times" in text and time.strftime("%Y-", time.gmtime()) in text
    err = capsys.readouterr().err
    assert o not in err and "bobs-roofing" not in err and "@" not in err
    for _ in range(2):
        assert deep(api) == (200, [])                             # no alarm that nobody can switch off
        restart(tmp_path)
        assert server.sweep()["owed"] == 0
    assert len(told(refusing)) == 1 and report(api, o)[0] == 200  # it's still theirs


def test_no_alarm_when_that_buyer_has_the_report_open(sq, site, refusing, parts, api):       # noqa: F811
    o = sold(sq, "OPENED", age=3 * 3600)
    assert report(api, o)[0] == 200
    assert wait_for(lambda: marks(sq, o) == "none") and quiet() and told(refusing) == []
    server.sweep()
    assert deep(api) == (200, [])


def test_a_refused_address_and_a_site_that_cannot_be_checked(sq, site, refusing, tmp_path):  # noqa: F811
    o = sold(sq, "REFUSEDDOWN")
    site.up = False
    server.sweep()
    assert wait_for(lambda: marks(sq, o) == "none") and quiet() and len(told(refusing)) == 1
    restart(tmp_path)
    assert server.sweep()["owed"] == 0 and len(told(refusing)) == 1


def test_a_server_that_says_later_is_not_refusing(sq, smtp):                                 # noqa: F811
    import smtplib
    for e in (smtplib.SMTPRecipientsRefused({"a@b.example": (450, b"later")}), smtplib.SMTPDataError(451, b"later"), OSError(),
              smtplib.SMTPSenderRefused(550, b"no", "me")):
        mailer._count_no("a@b.example", e)
    assert mailer.refused("a@b.example") == 0
    for e in (smtplib.SMTPRecipientsRefused({"a@b.example": (550, b"no")}), smtplib.SMTPDataError(554, b"no")):
        mailer._count_no("A@b.example", e)
    assert mailer.refused("a@b.example") == 2


def test_an_address_is_not_given_up_while_the_server_refuses_everyone(sq, site, refusing):   # noqa: F811
    o = sold(sq, "ALLREFUSED")
    refusing.data_ok = refusing.rcpt_ok = False
    server.sweep()
    assert quiet() and wait_for(lambda: not mailer.works()) and mailer.refused("buyer@example.com") >= 1
    assert marks(sq, o) is None and list(server._owed) == [o]


def test_a_sale_is_not_marked_as_settled_before_the_owner_knows(sq, site, mail, monkeypatch):               # noqa: F811
    o = sold(sq, "NOTYETTOLD", age=2 * 3600, email="")
    real, tried = mailer.send, []
    monkeypatch.setattr(mailer, "send", lambda kind, *a, **k: bool(tried.append(kind)))

    def looked():
        server._taken_up.clear()
        server.sweep()
        return quiet() and tried
    assert wait_for(looked) and set(tried) == {"owner_alert"}
    assert quiet() and marks(sq, o) is None and list(server._owed) == [o]
    monkeypatch.setattr(mailer, "send", real)
    server._taken_up.clear()
    server.sweep()
    assert wait_for(lambda: marks(sq, o) == "none") and len(owners(mail)) == 1


@pytest.mark.parametrize("copy", ["saved", "nowhere"])
def test_handed_over_with_no_copy_and_no_address_is_told_once(sq, site, mail, tmp_path, copy):              # noqa: F811
    """Square recorded the delivery, and the server died before the answer went out."""
    o = sold(sq, "UNSEEN", age=1800, email="", delivered=True)
    if copy == "saved":
        vault.save(o, result(site="bobs-roofing.example"), "checkup")
    for _ in range(3):
        server.sweep()
        assert wait_for(lambda: marks(sq, o) == "none") and quiet()
        sq.orders[o]["metadata"].pop("apex_ready_mailed")         # (Square lost our note: the storage remembers)
        fresh_server()
    assert owners(mail) == ([] if copy == "saved" else ["A buyer can't open the report they paid for."])


def test_the_same_sale_is_told_once_across_restarts(sq, site, mail, api):                    # noqa: F811
    o = sold(sq, "DOWNAGAIN", delivered=True)
    site.up = False
    for _ in range(3):
        assert report(api, o)[0] == 422 and quiet()
        fresh_server()
    assert owners(mail) == ["A buyer can't open the report they paid for."]


def test_told_twice_is_better_than_never(sq, mail, s3):                                      # noqa: F811
    s3.down = 500
    assert mailer.alert("something for you", about="A", once=True) is True
    mailer._alerted.clear()
    assert mailer.alert("something for you", about="A", once=True) is True and len(mail) == 2
    s3.down = 0
    mailer._alerted.clear()
    for _ in range(3):
        assert mailer.alert("something for you", about="A", once=True) is True
        mailer._alerted.clear()
    assert len(mail) == 3 and mailer.alert("something for you", about="B", once=True) is True and len(mail) == 4


# ---------------------------------------------------------------- a web address that doesn't fit on the order

def test_an_address_that_would_be_cut_is_refused_before_anyone_pays(sq, site, api):          # noqa: F811
    fits = "https://bobs-roofing.example/?" + "a" * (255 - 30)
    code, _, body = call(api, "/api/checkout", {"url": fits})
    assert code == 200 and sq.orders[body["order_id"]]["metadata"]["website"] == fits
    for long in (fits + "a", fits + "a" * 40, fits + "a" * 3000, " " * 200 + fits + "a", "bobs-roofing.example/" + "b" * 240):
        for path in ("/api/checkout", "/api/check"):
            code, _, body = call(api, path, {"url": long})
            assert code == 400 and "too long" in body["error"], (len(long), path)
    assert len(sq.links) == 1 and site.runs == []
    for plan in ("checkup", "monitor"):
        with pytest.raises(pay.PaymentError):
            pay._order_meta(fits + "a", plan, FULL)


# ---------------------------------------------------------------- mistakes that no test noticed

def test_how_long_another_server_is_given_to_send_an_email(sq):                              # noqa: F811
    o = sold(sq, "LEASE")
    p, now = pay.get_paid_order(o), time.time()
    assert pay.claim_mail(p, now=now, server="aaaaaaaa") == "ok"
    assert pay.claim_mail(p, now=now + 290, server="bbbbbbbb") == "busy"
    assert pay.claim_mail(p, now=now + 301, server="bbbbbbbb") == "ok"
    assert mailer.SEND_LIMIT_S * 2 < pay.MAIL_LEASE_S == 300


def test_the_sweep_waits_while_another_server_is_sending(sq, site, mail):                    # noqa: F811
    o = sold(sq, "SENDING")
    pay.claim_mail(pay.get_paid_order(o), now=time.time() - 100, server="aaaaaaaa")
    info = {}
    assert pay.unfinished_orders(info=info) == [] and 150 < info["again"] - time.time() < 201
    assert len(pay.unfinished_orders(now=time.time() + 201)) == 1


def test_an_opened_report_is_owed_its_email_for_a_week(sq, site):                            # noqa: F811
    for tag, age in (("SIXDAYS", 6.9), ("EIGHTDAYS", 7.1)):
        sold(sq, tag, age=age * DAY, delivered=True)
    assert [(x["order_id"], x["kind"]) for x in pay.unfinished_orders()] == [(oid("SIXDAYS"), "email")]


def test_a_refund_wanted_before_the_report_came_back_is_settled_by_the_ready_email(sq, site):                # noqa: F811
    for tag, mailed in (("ASKED", ""), ("ASKEDTROUBLE", "trouble"), ("GOTREPORT", "1")):
        o = sold(sq, tag)
        sq.orders[o]["metadata"].update(apex_report_delivered="0.1", **({"apex_ready_mailed": mailed} if mailed else {}))
    assert {x["order_id"]: x["kind"] for x in pay.unfinished_orders()} == {oid("ASKED"): "refund", oid("ASKEDTROUBLE"): "refund"}


def test_the_trouble_email_and_the_note_on_a_closed_order(sq, site, mail, tmp_path):         # noqa: F811
    """Square won't take our note there, so the storage has it: no second email after a restart."""
    o = sold(sq, "CLOSEDDOWN")
    sq.orders[o]["state"], site.up = "COMPLETED", False
    data = os.environ["APEX_DATA_DIR"]
    for _ in range(3):
        assert server.send_check_trouble(o) is True and quiet()
        fresh_server()
        server.store_mod.default().release_email("check_trouble:" + o)
        assert data == os.environ["APEX_DATA_DIR"]
    assert len(to(mail, "buyer@example.com")) == 1 and vault.noted("mailed", o)


def test_a_made_up_id_holds_its_turn(web, sq, monkeypatch):                                  # noqa: F811
    monkeypatch.setattr(server, "GUESS_SLOT_S", 0.6)
    t0 = time.monotonic()
    assert call(base(web), "/api/report?order_id=" + oid("MADEUP"))[0] == 402
    assert time.monotonic() - t0 >= 0.6
    o = sold(sq, "REALONE")
    server._not_ours.clear()
    monkeypatch.setattr(server, "GUESS_SLOT_S", 30)               # a real one doesn't
    assert call(base(web), "/api/dashboard?order_id=" + o)[0] == 200


def test_a_request_is_read_up_to_a_limit(web, sq):                                           # noqa: F811
    class Endless:
        left = 10 ** 9

        def readline(self, n=-1):
            return b"a" * min(n, 65536)
        read = readline
    f = gate._Capped(Endless(), gate.MAX_REQUEST)
    with pytest.raises(gate.TooBig):
        for _ in range(1000):
            f.readline(65536)
    assert gate.MAX_REQUEST == 100 * 1024 and gate.READ_S == 10 and gate.WRITE_S == 60


def test_the_default_limits_are_what_the_readme_says():
    want = {"free-ip": (5, 3600), "free-host": (3, 3600), "free-all": (20, 600), "checkout-ip": (10, 3600), "checkout-all": (30, 60),
            "find-ip": (10, 3600), "order-ip": (60, 3600), "order": (120, 3600), "admin-fail": (10, 3600)}
    import subprocess
    got = json.loads(subprocess.run([sys.executable, "-c", "import json, server; print(json.dumps([server.LIMITS, server.PER_VISITOR]))"],
                                    cwd=os.path.dirname(HERE), env={"PATH": os.environ["PATH"], "PYTHONPATH": os.environ.get("PYTHONPATH", "")},
                                    capture_output=True, text=True, timeout=60).stdout)
    assert {k: tuple(got[0][k]) for k in want} == want and got[1] == 3


@pytest.mark.parametrize("path,body,most", [("/api/checkout", {"url": "bobs-roofing.example"}, 10), ("/api/check", {"url": "x%d.example"}, 5)])
def test_a_visitor_reaches_their_limit_and_the_next_one_does_not_care(web, sq, monkeypatch, anyone, path, body, most):    # noqa: F811,E501
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")

    def ask(ip, n):
        return call(base(web), path, {"url": body["url"].replace("%d", str(n))}, headers={"X-Forwarded-For": ip})[0]
    assert [ask("203.0.113.7", n) for n in range(most + 1)] == [200] * most + [429]
    assert ask("203.0.113.8", 99) == 200


# ---------------------------------------------------------------- whatever the report side adds

def test_fields_we_do_not_know_reach_the_buyer_and_stay(sq, site, mail, api, s3, tmp_path, monkeypatch):     # noqa: F811
    new = {"grade_note": "The grade stops at C until this is fixed.", "extra": {"deep": [1, None, "é"]}}

    def run(mode, url, pool=None):
        r = result(site="bobs-roofing.example")
        r.update(new, markdown="# x")
        r["report"] = dict(r["report"], grade_note=new["grade_note"], findings=[{"id": "1.1", "title": "t", "caps_grade": True}])
        return r
    monkeypatch.setattr(server, "run_checkup", run)
    o = sold(sq, "NEWFIELDS")
    code, first = report(api, o)
    assert code == 200 and first["grade_note"] == first["report"]["grade_note"] == new["grade_note"] and first["extra"] == new["extra"]
    assert first["report"]["findings"][0]["caps_grade"] is True and "markdown" not in first and "mode" not in first
    restart(tmp_path)
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: 1 / 0)
    assert report(api, o)[1] == first                             # saved and loaded
    monkeypatch.setattr(server, "run_checkup", run)
    assert server._monitor_result(o, run("full", SITE)) is True and report(api, o)[1]["report"]["grade_note"] == new["grade_note"]
    assert monitor.issues_of(run("full", SITE)) == [{"id": "1.1", "title": "t", "severity": ""}]
    down = sold(sq, "NEWFIELDSDOWN")
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: {"ok": False, "fatal": True, "error": "x", **new})
    assert report(api, down)[0] == 422 and refund(api, down)[0] == 200 and refunded_money(sq, down) == FULL
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: dict(run("light", SITE), top=[], report=None))
    assert call(api, "/api/check", {"url": "bobs-roofing.example"})[2]["grade_note"] == new["grade_note"]


assert _ask and small
