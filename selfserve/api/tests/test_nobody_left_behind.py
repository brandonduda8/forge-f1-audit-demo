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
    return wait_for(lambda: not server._prewarming and not any(x.heap for x in server.jobs._lanes.values()))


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
    server._sweep["at"] = 0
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
    return s


def deep(api):                                                                               # noqa: F811
    code, _, body = call(api, "/health?deep=1")
    assert set(body) == {"ok", "parts"} and body["ok"] == (code == 200)
    return code, [k for k, ok in body["parts"].items() if not ok]


def test_health_notices_each_part_and_mails_the_owner_once(sq, site, mail, api, parts):      # noqa: F811
    assert deep(api) == (200, [])
    parts["checker"] = False
    for _ in range(3):
        assert deep(api) == (503, ["checker"])
    assert to(mail, OWNER) == ["Checkup alert: Checker stopped working."]
    parts["checker"] = True
    assert deep(api) == (200, [])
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
    assert deep(api) == (200, [])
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
    assert mailer.alert("something broke", about="A") is True and mailer.alert("something broke", about="A") is False
    assert mailer.alert("something broke", about="B") is True
    assert len(mail) == 2 and capsys.readouterr().err.count("ALERT something broke") == 3
