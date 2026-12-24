"""v2 server: store, monitoring, buyer emails, dashboard, cancel, admin, plans.

Everything runs in this process against local servers only: the API's own
Handler on 127.0.0.1, a tiny fake SMTP server (with real STARTTLS using a
throwaway self-signed certificate), and fake square_api functions (the real
Square calls are builder A's and are tested in test_square_kit.py).
"""
import base64
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
API = os.path.dirname(HERE)
sys.path.insert(0, API)
import mailer  # noqa: E402
import monitor  # noqa: E402
import server  # noqa: E402
import square_api  # noqa: E402
import store as store_mod  # noqa: E402

ORIGIN = "https://checkup.example"
ADMIN = "a" * 20 + "-admin-token-xyz"          # 36 chars
OID_CHECKUP, OID_PRO, OID_MON, OID_OLD, OID_REFUNDED = ("ORD" + c * 22 for c in "CPMOR")
SUB = "SUBSCRIPTION0000001"
DAY = 24 * 3600
JAN1 = 1767225600.0                              # 2026-01-01T00:00:00Z


# ---------------------------------------------------------------- helpers

def result(score=80, grade="B", findings=(), sections=(), pages=None, site="shop.example"):
    rep = {"findings": [dict(f) for f in findings],
           "sections": [{"name": n, "score": 1, "findings": [dict(f) for f in fs]} for n, fs in sections],
           "categories": [], "passed": [], "not_measured": []}
    if pages is not None:
        rep["pages"] = pages
    return {"ok": True, "site": site, "url": "https://" + site + "/", "score": score, "grade": grade,
            "report": rep, "markdown": "# r\n"}


F1 = {"id": "1.1", "title": "Page loads slowly", "severity": "MAJOR"}
F2 = {"id": "2.3", "title": "No meta description", "severity": "MINOR"}
F3 = {"id": "4.1", "title": "Phone number not clickable", "severity": "MAJOR"}


class FakePay:
    """Stand-ins for builder A's square_api functions (contract shapes)."""

    def __init__(self):
        self.orders = {
            OID_CHECKUP: {"website": "https://shop.example/", "plan": "checkup"},
            OID_PRO: {"website": "https://pro.example/", "plan": "pro"},
            OID_MON: {"website": "https://watch.example/", "plan": "monitor"},
            OID_OLD: {"website": "https://old.example/"},                      # no plan field
            OID_REFUNDED: {"website": "https://gone.example/", "plan": "checkup", "refunded": True},
        }
        self.checkouts, self.cancels, self.summaries, self.refunds, self.events = [], [], [], [], []
        self.state, self.ready, self.trouble, self.state_writes = {}, set(), set(), []
        self.mark_fails = 0
        self.found, self.found_monitor = [], []
        self.cancel_fails = False
        self.sub = {"id": SUB, "status": "ACTIVE", "start_date": "2026-01-01",
                    "charged_through_date": "2026-02-01", "canceled_date": None}
        self.sites = [{"subscription_id": SUB, "customer_id": "CUST1", "order_id": OID_MON,
                       "website": "https://watch.example/", "email": "owner@watch.example"}]
        self.unavailable = False
        self.order_calls = 0

    def get_paid_order(self, oid, now=None):
        self.order_calls += 1
        if self.unavailable:
            raise square_api.SquareUnavailable("down")
        if oid not in self.orders:
            raise square_api.NotOurs("We couldn't find a payment for this link.")
        o = self.orders[oid]
        out = {"order_id": oid, "website": o["website"], "payment_id": "PAY" + oid[-10:], "amount": 2900,
               "created": o.get("created", JAN1 - 40 * DAY),
               "buyer_email": "buyer-" + oid[-3:].lower() + "@example.com",
               "refunded": o.get("refunded", False), "delivered": o.get("delivered", False), "order_version": 3,
               "customer_id": "CUST1", "ready_mailed": oid in self.ready, "trouble_mailed": oid in self.trouble,
               "monitor_state": self._state(oid)}
        if "plan" in o:
            out["plan"] = o["plan"]
        return out

    def _state(self, oid):
        return dict(self.state.get(oid) or {"last": None, "month": None, "failing": [], "not_measured": []})

    def claim_delivery(self, paid):
        self.orders[paid["order_id"]]["delivered"] = True
        return "ok"

    def order_of_payment(self, pid):
        return next((o for o in self.orders if o.endswith(pid[3:])), "")

    def claim_refund(self, paid):
        return "taken" if self.orders[paid["order_id"]].get("delivered") else "ok"

    def release_refund(self, paid, tried=True):
        return True

    def claim_mail(self, paid):
        return "sent" if paid["order_id"] in self.ready else "ok"

    def set_monitor_state(self, paid, *, last, month, failing, not_measured):
        self.state_writes.append((paid["order_id"], last, month))
        self.state[paid["order_id"]] = {"last": float(last), "month": month, "failing": list(failing),
                                        "not_measured": list(not_measured)}
        return True

    def mark_mailed(self, paid, flag="ready"):
        if self.mark_fails:
            self.mark_fails -= 1
            return False
        (self.ready if flag == "ready" else self.trouble).add(paid["order_id"])
        return True

    def plan_info(self, plan_id):
        if plan_id == "monitor":
            return {"id": "monitor", "label": "Monthly Monitoring", "cents": 1900, "first_cents": 2900,
                    "kind": "subscription", "mode": "full", "available": True}
        return None

    def refund(self, paid):
        self.events.append("refund")
        self.refunds.append(paid["order_id"])
        return "succeeded"

    def find_orders(self, email):
        return [dict(f) for f in self.found if f.get("email") == email]

    def find_monitor_orders(self, email):
        return [dict(f) for f in self.found_monitor if f.get("email") == email]

    def create_checkout(self, website, redirect_url, plan="checkup"):
        if plan not in ("checkup", "pro", "monitor"):
            raise square_api.PaymentError("unknown plan")
        if plan == "monitor" and os.environ.get("FAKE_NO_MONITOR") == "1":
            raise square_api.PaymentError("not available")
        self.checkouts.append((website, redirect_url, plan))
        return "https://square.link/u/fake" + str(len(self.checkouts)), "ORDNEW" + "X" * 20

    def public_plans(self):
        return [{"id": "checkup", "label": "Website Checkup", "cents": 2900, "kind": "one_time", "available": True},
                {"id": "pro", "label": "Pro Checkup", "cents": 7900, "kind": "one_time", "available": True},
                {"id": "monitor", "label": "Monthly Monitoring", "cents": 1900, "first_cents": 2900,
                 "kind": "subscription", "available": os.environ.get("FAKE_NO_MONITOR") != "1"}]

    def subscription_for_order(self, paid):
        return dict(self.sub) if paid.get("plan") == "monitor" else None

    def cancel_subscription(self, sid, pinned=""):
        if self.cancel_fails:
            raise square_api.SquareUnavailable("down")
        self.events.append("cancel")
        self.cancels.append(sid)
        self.sub["canceled_date"] = "2026-02-01"
        return {"status": "ACTIVE", "ends": "2026-02-01"}

    def monitored_sites(self):
        if self.unavailable:
            raise square_api.SquareUnavailable("down")
        return [dict(s, state=self._state(s["order_id"])) for s in self.sites]

    def sales_summary(self, days=30, now=None):
        self.summaries.append(days)
        if self.unavailable:
            raise square_api.SquareUnavailable("down")
        return {"days": days, "orders": 3, "gross_cents": 12700, "refunded_cents": 0, "net_cents": 12700,
                "by_plan": {"checkup": {"count": 1, "gross_cents": 2900}}, "active_subscriptions": 1,
                "mrr_cents": 1900, "recent": []}

    def verify_webhook(self, raw, sig):
        return sig == "good"

    def event_kind(self, event):
        t = event.get("type", "")
        if t == "payment.updated":
            return "payment_completed", event["order_id"]
        if t.startswith("subscription."):
            return "subscription_changed", event.get("subscription_id")
        return None, None

    def install(self, monkeypatch):
        for name in ("get_paid_order", "order_of_payment", "claim_delivery", "claim_refund", "release_refund", "claim_mail", "create_checkout", "public_plans",
                     "subscription_for_order", "cancel_subscription", "monitored_sites", "sales_summary",
                     "verify_webhook", "event_kind", "set_monitor_state", "mark_mailed", "plan_info",
                     "refund", "find_orders", "find_monitor_orders"):
            monkeypatch.setattr(square_api, name, getattr(self, name), raising=False)


def leftovers_done():
    """What the test before this one started in the background may still hold an order that this one uses too."""
    def busy():
        return any(w in t.name for t in threading.enumerate() for w in ("(_prewarm_round)", "(_after_delivery)", "(sweep)"))
    end = time.monotonic() + 10
    while (busy() or server._inflight) and time.monotonic() < end:
        time.sleep(0.02)


@pytest.fixture(autouse=True)
def _quick(monkeypatch, tmp_path):
    """No 2-second pauses between monitored sites in tests; fresh in-memory server marks and saved reports."""
    leftovers_done()
    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(monitor, "PAUSE_BETWEEN_S", 0)
    monkeypatch.setattr(server, "FIND_SLOT_S", 0)
    monkeypatch.setattr(server, "GUESS_SLOT_S", 0)
    monkeypatch.setattr(server.vault, "RACE_S", 0)
    mailer._alerted.clear()
    mailer._refused.clear()
    with server._lock:
        for d in (server._refunded, server._not_ours, server._ready_sent, server._finished, server._misses, server._prewarming,
                  server._sending, server._unsure, server._orders_met, server._orders_paid, server._owed,
                  server._taken_up, server._done, server._rooms, server._sales, server._book,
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
    server.jobs.clear()
    yield


@pytest.fixture
def db(tmp_path):
    s = store_mod.Store(str(tmp_path / "data" / "apex.sqlite3"))
    store_mod.set_default(s)
    yield s
    store_mod.set_default(None)
    s.close()


@pytest.fixture
def fake(monkeypatch):
    f = FakePay()
    f.install(monkeypatch)
    return f


@pytest.fixture
def capture_mail(monkeypatch):
    monkeypatch.setenv("SELFSERVE_TEST_ALLOW_LOOPBACK", "1")
    monkeypatch.setenv("MAIL_BACKEND", "capture")
    monkeypatch.setenv("MAIL_FROM", "checkup@apex.example")
    monkeypatch.setenv("SITE_ORIGIN", ORIGIN)
    mailer.CAPTURED.clear()
    yield mailer.CAPTURED
    mailer.CAPTURED.clear()


@pytest.fixture
def api(monkeypatch, db, fake):
    """The real Handler on a loopback port, with fresh in-memory state."""
    monkeypatch.setenv("SITE_ORIGIN", ORIGIN)
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN)
    with server._lock:
        server._hits.clear()
        server._reports.clear()
        server._pdfs.clear()
        server._fatal.clear()
        for k in server._counters:
            server._counters[k] = 0
    runs = []

    def fake_run(mode, url, pool=None):
        runs.append((mode, url))
        return result(site=url.split("//")[1].strip("/"), findings=[F1])
    monkeypatch.setattr(server, "run_checkup", fake_run)
    monkeypatch.setattr(server, "_run_runner", lambda mode, url: fake_run(mode, url))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    yield {"base": "http://127.0.0.1:%d" % srv.server_address[1], "runs": runs, "fake": fake, "db": db}
    srv.shutdown()
    srv.server_close()


def call(base, path, body=None, method=None, headers=None, origin=ORIGIN, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(base + path, data=data, method=method or ("POST" if data is not None else "GET"))
    if data:
        req.add_header("Content-Type", "application/json")
    if origin:
        req.add_header("Origin", origin)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as r:
            b = r.read()
            return r.status, dict(r.headers), (json.loads(b) if b else None)
    except urllib.error.HTTPError as e:
        b = e.read()
        return e.code, dict(e.headers), (json.loads(b) if b else None)


def bearer(t=ADMIN):
    return {"Authorization": "Bearer " + t}


def wait_for(cond, timeout=25):
    """(By a clock that no test turns: one that does must fail in the end too, not hang.)"""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


# ---------------------------------------------------------------- store

def test_store_creates_missing_dir_and_persists(tmp_path, monkeypatch):
    d = tmp_path / "nested" / "dir"
    monkeypatch.setenv("APEX_DATA_DIR", str(d))
    s = store_mod.Store()
    assert os.path.isdir(d) and os.path.exists(d / "apex.sqlite3")
    t = time.time() - 100
    s.add_scan(OID_CHECKUP, "shop.example", "B", 80, [F1], at=t, plan="checkup")
    s.close()
    s2 = store_mod.Store()
    assert s2.history(OID_CHECKUP) == [{"at": t, "grade": "B", "score": 80}]
    assert s2.last_scan(OID_CHECKUP)["issues"] == [F1]
    s2.close()


def test_store_history_newest_first_max_24(db):
    for i in range(30):
        db.add_scan(OID_MON, "watch.example", "C", i, [], at=1000 + i, plan="monitor")
    db.add_scan(OID_PRO, "pro.example", "A", 99, [], at=time.time())
    h = db.history(OID_MON)
    assert len(h) == 24 and h[0]["score"] == 29 and h[-1]["score"] == 6
    assert [x["at"] for x in h] == sorted((x["at"] for x in h), reverse=True)
    assert db.history(OID_MON, limit=500) == h
    assert db.latest_changes(OID_MON) is None
    db.add_scan(OID_MON, "watch.example", "B", 50, [], at=9000, changes={"new": [F1], "fixed": []}, plan="monitor")
    assert db.latest_changes(OID_MON) == {"new": [F1], "fixed": []}
    assert db.last_scan("ORDNOTHING00000000") is None and db.history("ORDNOTHING00000000") == []


def test_store_email_claim_is_once_even_across_threads(db):
    wins = []
    ts = [threading.Thread(target=lambda: wins.append(db.claim_email("report_ready:" + OID_PRO)))
          for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert wins.count(True) == 1 and db.email_sent("report_ready:" + OID_PRO)
    db.release_email("report_ready:" + OID_PRO)
    assert not db.email_sent("report_ready:" + OID_PRO) and db.claim_email("report_ready:" + OID_PRO)


def test_store_runs(db):
    assert db.last_run() is None
    rid = db.start_run(at=10)
    assert db.last_run() == {"started": 10, "finished": None, "counts": None}
    db.finish_run(rid, {"sites": 2}, at=20)
    assert db.last_run() == {"started": 10, "finished": 20, "counts": {"sites": 2}}


def test_store_keeps_no_email_addresses(db, fake, monkeypatch):
    monitor.run_monitoring(lambda m, u: result(findings=[F1]), now=JAN1, store=db)
    raw = open(db.path, "rb").read()
    for p in (db.path + "-wal",):
        if os.path.exists(p):
            raw += open(p, "rb").read()
    assert b"owner@watch.example" not in raw


# ---------------------------------------------------------------- diffing

def test_issues_of_collects_findings_sections_and_pages():
    res = result(findings=[F1, F2], sections=[("Accessibility", [F3]), ("Security", [F1])],
                 pages=[{"path": "/about", "issues": [{"id": "p.h1", "title": "No H1", "severity": "MINOR"}]}])
    got = monitor.issues_of(res)
    assert [i["id"] for i in got] == ["1.1", "2.3", "4.1", "page:/about:p.h1"]
    assert got[-1]["title"] == "/about: No H1"
    assert monitor.issues_of({"ok": True}) == []
    tip = {"id": "6.5", "title": "We didn't spot a guarantee", "severity": "MINOR", "suggestion": True}
    assert monitor.issues_of(result(findings=[F1, tip])) == monitor.issues_of(result(findings=[F1]))   # a tip isn't a problem


def test_diff_new_fixed_and_score_change():
    prev = {"at": 5, "grade": "C", "score": 70, "issues": [F1, F2, {"id": "", "title": "Old untitled-id"}]}
    cur = [F2, F3, {"id": "", "title": "Old untitled-id"}]
    d = monitor.diff(prev, cur, "B", 78)
    assert d["new"] == [F3] and d["fixed"] == [F1]
    assert d["score_before"] == 70 and d["score_after"] == 78 and d["score_change"] == 8
    assert d["grade_before"] == "C" and d["grade_after"] == "B" and d["since"] == 5
    assert monitor.diff(None, cur, "B", 78) is None
    same = monitor.diff({"score": 70, "issues": [F1]}, [F1], "C", 70)
    assert same["new"] == [] and same["fixed"] == [] and same["score_change"] == 0


# ---------------------------------------------------------------- monitoring

def test_monitoring_first_scan_saves_and_emails_once(db, fake, capture_mail):
    seen = []

    def run(mode, url):
        seen.append((mode, url))
        return result(site="watch.example", findings=[F1])
    got = []
    c = monitor.run_monitoring(run, now=JAN1, store=db, on_result=lambda oid, r: got.append(oid))
    assert c == {"sites": 1, "scanned": 1, "skipped_recent": 0, "not_checked": 0,
                 "emails_sent": 1, "emails_skipped": 0}
    assert seen == [("full", "https://watch.example/")] and got == [OID_MON]
    s = db.last_scan(OID_MON)
    assert s["source"] == "monitor" and s["changes"] is None and s["issues"] == [F1]
    assert len(capture_mail) == 1
    m = capture_mail[0]
    assert m["To"] == "owner@watch.example" and "watch.example" in m["Subject"]
    body = m.get_content()
    assert ORIGIN + "/dashboard.html?order_id=" + OID_MON in body     # where the buyer can cancel
    assert ORIGIN + "/report.html?order_id=" + OID_MON in body
    assert "cancel" in body.lower()
    assert db.last_run()["counts"]["scanned"] == 1


def test_monitoring_skips_recent_and_rescans_after_25_days(db, fake, capture_mail):
    db.add_scan(OID_MON, "watch.example", "C", 70, [F1, F2], at=JAN1 - 10 * DAY)   # the purchase report
    calls = []

    def run(mode, url):
        calls.append(url)
        return result(score=82, grade="B", site="watch.example", findings=[F2, F3])
    c = monitor.run_monitoring(run, now=JAN1, store=db)
    assert c["skipped_recent"] == 1 and c["scanned"] == 0 and calls == [] and not capture_mail
    c = monitor.run_monitoring(run, now=JAN1 + 16 * DAY, store=db)                 # 26 days after the report
    assert c["scanned"] == 1 and len(calls) == 1
    ch = db.latest_changes(OID_MON)
    assert ch["new"] == [F3] and ch["fixed"] == [F1] and ch["score_change"] == 12
    body = capture_mail[0].get_content()
    assert "70 -> 82 (+12)" in body and "Phone number not clickable" in body and "Page loads slowly" in body
    assert "1 new problem, 1 fixed" in capture_mail[0]["Subject"]


def test_monitoring_email_is_once_per_subscription_per_month(db, fake, capture_mail, monkeypatch):
    monkeypatch.setattr(monitor, "RESCAN_AFTER_S", 0)          # even with no 25-day wait
    run = lambda mode, url: result(site="watch.example")      # noqa: E731
    jan5, jan20, feb2 = JAN1 + 4 * DAY, JAN1 + 19 * DAY, JAN1 + 32 * DAY
    assert monitor.run_monitoring(run, now=jan5, store=db)["emails_sent"] == 1
    c = monitor.run_monitoring(run, now=jan20, store=db)       # this month's email already went out
    assert c["scanned"] == 0 and c["emails_sent"] == 0 and c["skipped_recent"] == 1
    assert monitor.run_monitoring(run, now=feb2, store=db)["emails_sent"] == 1
    assert len(capture_mail) == 2
    assert db.email_sent(f"monitor:{SUB}:2026-01") and db.email_sent(f"monitor:{SUB}:2026-02")
    assert [w[2] for w in fake.state_writes] == ["2026-01", "2026-02"]


def test_monitoring_failed_send_can_retry(db, fake, capture_mail, monkeypatch):
    monkeypatch.setattr(monitor, "RESCAN_AFTER_S", 0)
    monkeypatch.setattr(mailer, "send", lambda *a, **k: False)
    run = lambda mode, url: result(site="watch.example")      # noqa: E731
    assert monitor.run_monitoring(run, now=JAN1, store=db)["emails_sent"] == 0
    assert not db.email_sent(f"monitor:{SUB}:2026-01")         # released for the next try
    assert fake.state_writes == []                             # nothing durable changed


def test_monitoring_unreachable_site_is_not_checked_not_a_fail(db, fake, capture_mail):
    for res in ({"ok": False, "fatal": True, "error": "down"}, {"ok": False, "busy": True}):
        c = monitor.run_monitoring(lambda m, u, r=res: r, now=JAN1, store=db)
        assert c["not_checked"] == 1 and c["scanned"] == 0
    def boom(m, u):
        raise RuntimeError("x")
    assert monitor.run_monitoring(boom, now=JAN1, store=db)["not_checked"] == 1
    assert db.last_scan(OID_MON) is None and not capture_mail


def test_monitoring_skips_bad_rows_and_duplicate_subscriptions(db, fake, capture_mail):
    fake.sites = fake.sites * 2 + [{"subscription_id": "S2", "order_id": "", "website": "x", "email": "a@b.example"},
                                   {"subscription_id": "S3", "order_id": OID_PRO, "website": "https://pro.example/",
                                    "email": "not an email"}]
    c = monitor.run_monitoring(lambda m, u: result(), now=JAN1, store=db)
    assert c["sites"] == 2 and c["scanned"] == 2 and c["emails_sent"] == 1 and c["emails_skipped"] == 1


def test_monitoring_square_down_and_mail_off(db, fake, monkeypatch, capsys):
    monkeypatch.delenv("MAIL_BACKEND", raising=False)
    fake.unavailable = True
    c = monitor.run_monitoring(lambda m, u: result(), now=JAN1, store=db)
    assert c["error"] == "square_unavailable" and db.last_run()["counts"]["error"] == "square_unavailable"
    fake.unavailable = False
    c = monitor.run_monitoring(lambda m, u: result(), now=JAN1, store=db)
    assert c["scanned"] == 1 and c["emails_sent"] == 0
    err = capsys.readouterr().err
    assert OID_MON not in err and "owner@watch.example" not in err and SUB not in err


def test_monitoring_one_run_at_a_time(db, fake):
    gate, started = threading.Event(), threading.Event()

    def slow(mode, url):
        started.set()
        gate.wait(10)
        return result()
    assert monitor.start_in_background(slow, store=db) is True
    assert started.wait(5) and monitor.is_running()
    assert monitor.start_in_background(slow, store=db) is False
    assert monitor.run_monitoring(slow, store=db) == {"busy": True}
    gate.set()
    assert wait_for(lambda: not monitor.is_running())
    assert db.last_run()["counts"]["scanned"] == 1


# ---------------------------------------------------------------- mailer

class FakeSMTP:
    """A tiny SMTP server on 127.0.0.1: EHLO, STARTTLS (real TLS), AUTH PLAIN, MAIL, RCPT, DATA, QUIT."""

    def __init__(self, ctx=None, offer_starttls=True):
        self.ctx, self.offer = ctx, offer_starttls
        self.messages, self.commands, self.auth = [], [], []
        self.tls_seen = False
        self.login_ok = self.sender_ok = self.rcpt_ok = self.data_ok = True
        self.refuses, self.dead, self.drip, self.mute_after_data, self.odd_bye = (), (), False, False, False
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        state = {"conn": conn, "tls": False}
        f = conn.makefile("rb")

        def w(s):
            state["conn"].sendall(s.encode() + b"\r\n")
        try:
            w("220 fake.smtp ESMTP")
            mail = {}
            while True:
                line = f.readline()
                if not line:
                    return
                cmd = line.decode("utf-8", "replace").rstrip("\r\n")
                up = cmd.upper()
                while self.drip:                       # an answer that never ends
                    state["conn"].sendall(b"250-still thinking\r\n")
                    time.sleep(0.05)
                self.commands.append(cmd if not up.startswith("AUTH") else "AUTH ***")
                if up.startswith("EHLO") or up.startswith("HELO"):
                    lines = ["fake.smtp"]
                    if self.offer and not state["tls"]:
                        lines.append("STARTTLS")
                    if state["tls"]:
                        lines.append("AUTH PLAIN")
                    lines.append("SIZE 100000")
                    for i, x in enumerate(lines):
                        w(("250 " if i == len(lines) - 1 else "250-") + x)
                elif up == "STARTTLS" and self.offer:
                    w("220 go ahead")
                    state["conn"] = self.ctx.wrap_socket(state["conn"], server_side=True)
                    state["tls"] = self.tls_seen = True
                    f = state["conn"].makefile("rb")
                elif up.startswith("AUTH PLAIN"):
                    self.auth.append(base64.b64decode(cmd.split()[2]).split(b"\0"))
                    w("235 ok" if self.login_ok else "535 no")
                elif up.startswith("MAIL FROM:"):
                    mail = {"from": cmd[10:], "rcpt": [], "tls": state["tls"]}
                    w("250 ok" if self.sender_ok else "550 sender not verified")
                elif up.startswith("RCPT TO:"):
                    mail["rcpt"].append(cmd[8:])
                    w("250 ok" if self.rcpt_ok and not any(d in cmd for d in self.dead) else "550 no such mailbox")
                elif up == "DATA":
                    w("354 end with .")
                    data = b""
                    while not data.endswith(b"\r\n.\r\n"):
                        chunk = f.readline()
                        if not chunk:
                            return
                        data += chunk
                    if not self.data_ok or any(w0.encode() in data for w0 in self.refuses):
                        w("554 account suspended")
                        continue
                    mail["data"] = data[:-5].decode()
                    self.messages.append(mail)
                    if self.mute_after_data:
                        return
                    w("250 queued")
                elif up == "RSET":
                    w("250 ok")
                elif up == "QUIT":
                    w("250 as you wish" if self.odd_bye else "221 bye")
                    return
                else:
                    w("502 no")
        except (OSError, ssl.SSLError):
            return
        finally:
            try:
                state["conn"].close()
            except OSError:
                pass

    def close(self):
        self.sock.close()


@pytest.fixture(scope="module")
def tls_pair(tmp_path_factory):
    if not shutil.which("openssl"):
        pytest.skip("openssl not installed")
    d = tmp_path_factory.mktemp("tls")
    key, cert = d / "k.pem", d / "c.pem"
    p = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
                        "-out", str(cert), "-days", "1", "-subj", "/CN=127.0.0.1",
                        "-addext", "subjectAltName=IP:127.0.0.1"], capture_output=True, timeout=60)
    if p.returncode != 0:
        pytest.skip("openssl could not make a test certificate")
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(str(cert), str(key))
    return server_ctx, str(cert)


def smtp_env(monkeypatch, port, **extra):
    env = {"MAIL_BACKEND": "smtp", "SMTP_HOST": "127.0.0.1", "SMTP_PORT": str(port), "SMTP_USER": "apexuser",
           "SMTP_PASSWORD": "smtp-secret-pw", "MAIL_FROM": "checkup@apex.example",
           "MAIL_REPLY_TO": "help@apex.example", "SITE_ORIGIN": ORIGIN}
    env.update(extra)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_mailer_sends_over_starttls_with_login(monkeypatch, tls_pair, capsys):
    server_ctx, cafile = tls_pair
    smtp = FakeSMTP(server_ctx)
    smtp_env(monkeypatch, smtp.port)
    monkeypatch.setattr(mailer, "_tls_context", lambda: ssl.create_default_context(cafile=cafile))
    try:
        assert mailer.enabled()
        assert mailer.send("report_ready", "buyer@shop.example", order_id=OID_PRO, site="pro.example", plan="pro")
        assert wait_for(lambda: smtp.messages)
    finally:
        smtp.close()
    m = smtp.messages[0]
    assert m["tls"] is True and smtp.commands.index("STARTTLS") < smtp.commands.index("AUTH ***")
    assert smtp.auth == [[b"", b"apexuser", b"smtp-secret-pw"]]
    assert "buyer@shop.example" in m["rcpt"][0] and len(m["rcpt"]) == 1
    data = m["data"]
    assert "Subject: Your website checkup for pro.example is ready" in data
    assert "Reply-To: help@apex.example" in data and "Content-Type: text/plain" in data
    assert ORIGIN + "/report.html?order_id=" + OID_PRO in data
    assert ORIGIN + "/dashboard.html?order_id=" + OID_PRO in data
    assert capsys.readouterr().err == ""


def test_the_certificate_is_checked_against_the_mail_servers_name(monkeypatch, tls_pair):
    """The certificate says 127.0.0.1; "localhost" reaches the same server but isn't on it."""
    server_ctx, cafile = tls_pair
    smtp, names = FakeSMTP(server_ctx), []
    smtp_env(monkeypatch, smtp.port, SMTP_HOST="localhost")

    class Context(ssl.SSLContext):
        def wrap_socket(self, sock, server_side=False, server_hostname=None, **k):
            names.append(server_hostname)
            return super().wrap_socket(sock, server_side=server_side, server_hostname=server_hostname, **k)

    def ctx():
        c = Context(ssl.PROTOCOL_TLS_CLIENT)
        c.load_verify_locations(cafile)
        return c
    monkeypatch.setattr(mailer, "_tls_context", ctx)
    try:
        assert mailer.send("report_ready", "buyer@shop.example", order_id=OID_PRO, site="pro.example") is False
        monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
        assert mailer.send("report_ready", "buyer@shop.example", order_id=OID_PRO, site="pro.example") is True
    finally:
        smtp.close()
    assert names == ["localhost", "127.0.0.1"] and len(smtp.messages) == 1


def test_mailer_refuses_without_starttls(monkeypatch, capsys):
    smtp = FakeSMTP(offer_starttls=False)
    smtp_env(monkeypatch, smtp.port)
    try:
        assert mailer.send("report_ready", "buyer@shop.example", order_id=OID_PRO, site="pro.example") is False
        time.sleep(0.2)
    finally:
        smtp.close()
    assert smtp.messages == [] and smtp.auth == []
    assert not any(c.upper().startswith(("MAIL", "AUTH")) for c in smtp.commands)
    err = capsys.readouterr().err
    assert "MailError" in err and "buyer@shop.example" not in err and OID_PRO not in err
    assert "smtp-secret-pw" not in err


def test_mailer_bad_tls_certificate_sends_nothing(monkeypatch, tls_pair):
    server_ctx, _ = tls_pair
    smtp = FakeSMTP(server_ctx)
    smtp_env(monkeypatch, smtp.port)                           # default context: self-signed cert is refused
    try:
        assert mailer.send("report_ready", "buyer@shop.example", order_id=OID_PRO, site="pro.example") is False
    finally:
        smtp.close()
    assert smtp.messages == [] and smtp.auth == []


def test_mailer_unreachable_server_never_raises(monkeypatch):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    smtp_env(monkeypatch, port)
    assert mailer.send("monitor_report", "a@b.example", order_id=OID_MON, site="x.example") is False


@pytest.mark.parametrize("to", ["buyer@shop.example\r\nBcc: evil@x.example", "buyer@shop.example\nX: y",
                                "Buyer <buyer@shop.example>", "a@b.example, evil@x.example", "", "no-at-sign",
                                "x" * 70 + "@shop.example"])
def test_mailer_rejects_header_injection_in_recipient(capture_mail, to):
    assert mailer.send("report_ready", to, order_id=OID_PRO, site="pro.example") is False
    assert capture_mail == []


def test_mailer_rejects_bad_sender_and_sanitizes_text(capture_mail, monkeypatch):
    monkeypatch.setenv("MAIL_FROM", "checkup@apex.example\r\nBcc: evil@x.example")
    assert not mailer.enabled() and mailer.send("report_ready", "a@b.example", order_id=OID_PRO, site="x") is False
    monkeypatch.setenv("MAIL_FROM", "checkup@apex.example")
    monkeypatch.setenv("MAIL_REPLY_TO", "help@apex.example\nBcc: evil@x.example")
    assert mailer.send("report_ready", "a@b.example", order_id=OID_PRO, site="x.example") is False
    monkeypatch.delenv("MAIL_REPLY_TO")
    evil = {"new": [{"id": "9", "title": "Bad\r\nBcc: evil@x.example"}], "fixed": [], "score_before": 1, "score_after": 2}
    assert mailer.send("monitor_report", "a@b.example", order_id=OID_MON, site="evil.example\r\nBcc: e@x.example",
                       grade="B\r\nX: y", score=2, changes=evil)
    m = capture_mail[-1]
    raw = m.as_string()
    assert "Bcc" not in [k for k in m.keys()] and set(m.keys()) == {
        "From", "To", "Subject", "Date", "Message-ID", "Auto-Submitted", "Content-Type",
        "Content-Transfer-Encoding", "MIME-Version"}
    assert "\n" not in m["Subject"] and "your website" in m["Subject"]
    assert "Bad Bcc: evil@x.example" in m.get_content() and "\nBcc:" not in raw


def test_mailer_off_by_default_sends_and_logs_nothing(monkeypatch, capsys):
    for k in ("MAIL_BACKEND", "SMTP_HOST"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SITE_ORIGIN", ORIGIN)
    monkeypatch.setenv("MAIL_FROM", "checkup@apex.example")
    assert mailer.backend() == "off" and not mailer.enabled()
    assert mailer.send("report_ready", "buyer@shop.example", order_id=OID_PRO, site="pro.example") is False
    assert capsys.readouterr().err == ""
    # the capture backend is test-only: without loopback test mode it is "off"
    monkeypatch.setenv("MAIL_BACKEND", "capture")
    monkeypatch.delenv("SELFSERVE_TEST_ALLOW_LOOPBACK", raising=False)
    assert mailer.backend() == "off"
    # smtp without a host or without SITE_ORIGIN never sends
    monkeypatch.setenv("MAIL_BACKEND", "smtp")
    assert not mailer.enabled()
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SITE_ORIGIN", "")
    assert not mailer.enabled()


def test_mailer_compose_texts():
    s, b = mailer.compose("report_ready", "a@b.example", order_id=OID_MON, site="watch.example", plan="monitor")
    assert "watch.example" in s and "renews every month" in b and "cancel" in b.lower()
    s, b = mailer.compose("monitor_report", "a@b.example", order_id=OID_MON, site="watch.example",
                          grade="B", score=81, changes=None)
    assert "first monitoring check" in b and "Grade now: B (score 81" in b
    many = {"new": [{"id": str(i), "title": "P%d" % i} for i in range(14)], "fixed": [],
            "score_before": 90, "score_after": 60}
    s, b = mailer.compose("monitor_report", "a@b.example", order_id=OID_MON, site="w.example", changes=many)
    assert "14 new problems" in s and "...and 4 more" in b and "90 -> 60 (-30)" in b
    with pytest.raises(mailer.MailError):
        mailer.compose("newsletter", "a@b.example", order_id=OID_MON, site="w.example")


# ---------------------------------------------------------------- routes

def test_plans_route(api):
    code, h, body = call(api["base"], "/api/plans")
    assert code == 200 and [p["id"] for p in body["plans"]] == ["checkup", "pro", "monitor"]
    assert h["Cache-Control"] == "no-store" and h["Access-Control-Allow-Origin"] == ORIGIN


@pytest.mark.parametrize("plan,expect", [(None, "checkup"), ("checkup", "checkup"), ("pro", "pro"),
                                         ("monitor", "monitor")])
def test_checkout_passes_plan(api, capture_mail, plan, expect):
    body = {"url": "shop.example"} if plan is None else {"url": "shop.example", "plan": plan}
    code, _, out = call(api["base"], "/api/checkout", body)
    assert code == 200 and set(out) == {"ok", "checkout_url", "order_id"}
    assert api["fake"].checkouts[-1] == ("https://shop.example/", ORIGIN + "/report.html", expect)
    assert server._counters["checkouts_started"] == 1


@pytest.mark.parametrize("plan", ["gold", "PRO", "../x", "monitor; drop"])
def test_checkout_unknown_plan_never_reaches_square(api, plan):
    code, _, out = call(api["base"], "/api/checkout", {"url": "shop.example", "plan": plan})
    assert code == 400 and not out["ok"] and api["fake"].checkouts == []


def test_checkout_unavailable_plan(api, monkeypatch, capture_mail):
    monkeypatch.setenv("FAKE_NO_MONITOR", "1")
    code, _, out = call(api["base"], "/api/checkout", {"url": "shop.example", "plan": "monitor"})
    assert code == 400 and out["error"] == "That plan isn't available."


def test_monitor_not_sold_when_mail_is_off(api, monkeypatch):
    monkeypatch.delenv("MAIL_BACKEND", raising=False)
    code, _, body = call(api["base"], "/api/plans")
    by = {p["id"]: p for p in body["plans"]}
    assert by["monitor"]["available"] is False and by["checkup"]["available"] is True
    code, _, out = call(api["base"], "/api/checkout", {"url": "shop.example", "plan": "monitor"})
    assert code == 400 and out["error"] == "That plan isn't available." and api["fake"].checkouts == []
    # with buyer emails on it is for sale, with both prices
    for k, v in (("SELFSERVE_TEST_ALLOW_LOOPBACK", "1"), ("MAIL_BACKEND", "capture"),
                 ("MAIL_FROM", "checkup@apex.example")):
        monkeypatch.setenv(k, v)
    by = {p["id"]: p for p in call(api["base"], "/api/plans")[2]["plans"]}
    assert by["monitor"]["available"] is True and (by["monitor"]["first_cents"], by["monitor"]["cents"]) == (2900, 1900)


@pytest.mark.parametrize("oid,mode", [(OID_PRO, "pro"), (OID_CHECKUP, "full"), (OID_MON, "full"), (OID_OLD, "full")])
def test_paid_report_uses_plan_mode_and_records_history(api, oid, mode):
    code, _, body = call(api["base"], "/api/report?order_id=" + oid)
    assert code == 200 and body["ok"]
    assert api["runs"] == [(mode, api["fake"].orders[oid]["website"])]
    assert server.RUN_TIMEOUT["pro"] == 150
    assert len(api["db"].history(oid)) == 1 and server._counters["reports_delivered"] == 1
    # a re-run soon after (e.g. after a restart) does not add a duplicate history row
    server._reports.clear()
    call(api["base"], "/api/report?order_id=" + oid)
    assert len(api["db"].history(oid)) == 1


def test_dashboard_checkup(api):
    db = api["db"]
    t = time.time() - 1000
    db.add_scan(OID_CHECKUP, "shop.example", "C", 70, [F1], at=t, plan="checkup")
    db.add_scan(OID_CHECKUP, "shop.example", "B", 80, [], at=t + 100, changes={"new": [], "fixed": [F1]},
                plan="checkup")
    code, h, body = call(api["base"], "/api/dashboard?order_id=" + OID_CHECKUP)
    assert code == 200 and h["Cache-Control"] == "no-store"
    assert body == {"ok": True, "site": "shop.example", "plan": "checkup", "refunded": False,
                    "report_path": "report.html?order_id=" + OID_CHECKUP, "subscription": None,
                    "history": [{"at": t + 100, "grade": "B", "score": 80}, {"at": t, "grade": "C", "score": 70}],
                    "latest_changes": {"new": [], "fixed": [F1]}}


def test_dashboard_monitor_and_old_orders(api):
    code, _, body = call(api["base"], "/api/dashboard?orderId=" + OID_MON)
    assert code == 200 and body["plan"] == "monitor" and body["history"] == [] and body["latest_changes"] is None
    assert body["subscription"] == {"status": "ACTIVE", "start_date": "2026-01-01",
                                    "charged_through_date": "2026-02-01", "canceled_date": None}
    code, _, body = call(api["base"], "/api/dashboard?order_id=" + OID_OLD)
    assert code == 200 and body["plan"] == "checkup" and body["subscription"] is None


def test_dashboard_refusals(api):
    assert call(api["base"], "/api/dashboard?order_id=bad!")[0] == 400
    assert call(api["base"], "/api/dashboard")[0] == 400
    assert call(api["base"], "/api/dashboard?order_id=ORD" + "Z" * 22)[0] == 402
    assert call(api["base"], "/api/dashboard?order_id=" + OID_REFUNDED)[0] == 402
    api["fake"].unavailable = True
    assert call(api["base"], "/api/dashboard?order_id=" + OID_CHECKUP)[0] == 503


def test_dashboard_rate_limited(api, monkeypatch):
    monkeypatch.setitem(server.LIMITS, "order", (3, 3600))        # also an order that was paid
    codes = [call(api["base"], "/api/dashboard?order_id=" + OID_CHECKUP)[0] for _ in range(5)]
    assert codes == [200, 200, 200, 200, 429]                     # (the first one found out that it was paid)


def test_cancel_only_for_monitor_orders(api):
    for oid in (OID_CHECKUP, OID_PRO, OID_OLD):
        code, _, body = call(api["base"], "/api/cancel", {"order_id": oid})
        assert code == 409 and not body["ok"]
    assert api["fake"].cancels == []
    code, h, body = call(api["base"], "/api/cancel", {"order_id": OID_MON})
    assert code == 200 and body == {"ok": True, "status": "ACTIVE", "ends": "2026-02-01"}
    assert api["fake"].cancels == [SUB] and h["Cache-Control"] == "no-store"
    # a second click doesn't cancel again
    code, _, body = call(api["base"], "/api/cancel", {"order_id": OID_MON})
    assert code == 200 and body["ends"] == "2026-02-01" and api["fake"].cancels == [SUB]


def test_cancel_refusals_and_limits(api, monkeypatch):
    assert call(api["base"], "/api/cancel", {"order_id": "../x"})[0] == 400
    assert call(api["base"], "/api/cancel", {})[0] == 400
    assert call(api["base"], "/api/cancel", {"order_id": "ORD" + "Z" * 22})[0] == 402
    api["fake"].sub = None
    api["fake"].subscription_for_order = lambda paid: None
    monkeypatch.setattr(square_api, "subscription_for_order", api["fake"].subscription_for_order)
    assert call(api["base"], "/api/cancel", {"order_id": OID_MON})[0] == 404
    codes = [call(api["base"], "/api/cancel", {"order_id": OID_MON})[0] for _ in range(5)]
    assert codes[-1] == 429                                   # 5 per order per hour
    api["fake"].unavailable = True
    assert call(api["base"], "/api/cancel", {"order_id": OID_CHECKUP})[0] == 503


@pytest.mark.parametrize("token", ["", "short-token", "x" * 23])
def test_admin_off_without_long_token(api, monkeypatch, token):
    monkeypatch.setenv("ADMIN_TOKEN", token)
    assert call(api["base"], "/api/admin/summary", headers=bearer(token))[0] == 404
    assert call(api["base"], "/api/admin/run-monitoring", method="POST", raw=b"", headers=bearer(token))[0] == 404
    assert api["fake"].summaries == []


@pytest.mark.parametrize("hdr", [None, "Bearer wrong-token-wrong-token-wrong", "Basic " + ADMIN, ADMIN,
                                 "Bearer " + ADMIN + "x", "Bearer " + ADMIN[:-1], "Bearer "])
def test_admin_wrong_token(api, hdr):
    h = {"Authorization": hdr} if hdr is not None else {}
    code, headers, body = call(api["base"], "/api/admin/summary", headers=h)
    assert code == 401 and body == {"ok": False, "error": "unauthorized"}
    assert headers["Cache-Control"] == "no-store"
    assert call(api["base"], "/api/admin/run-monitoring", method="POST", raw=b"", headers=h)[0] == 401
    assert api["fake"].summaries == [] and not monitor.is_running()


def test_admin_failures_are_rate_limited(api, monkeypatch):
    monkeypatch.setitem(server.LIMITS, "admin-fail", (3, 3600))
    codes = [call(api["base"], "/api/admin/summary", headers=bearer("nope" * 8))[0] for _ in range(4)]
    assert codes == [401, 401, 401, 429]
    assert call(api["base"], "/api/admin/summary", headers=bearer())[0] == 429   # locked out for this address


def test_admin_summary(api, capture_mail):
    call(api["base"], "/api/report?order_id=" + OID_PRO)
    call(api["base"], "/api/checkout", {"url": "shop.example", "plan": "pro"})
    code, h, body = call(api["base"], "/api/admin/summary?days=7", headers={"Authorization": "bearer " + ADMIN})
    assert code == 200 and h["Cache-Control"] == "no-store"
    assert body["sales"]["mrr_cents"] == 1900 and api["fake"].summaries == [7]
    c = body["counters"]
    assert c["checkouts_started"] == 1 and c["reports_delivered"] == 1 and c["free_checks"] == 0 and c["since"]
    assert body["monitoring"] == {"running": False, "last_run": None}
    for q, want in (("?days=9999", 365), ("?days=0", 1), ("?days=abc", 30), ("", 30)):
        call(api["base"], "/api/admin/summary" + q, headers=bearer())
        assert api["fake"].summaries[-1] == want
    n = len(api["fake"].summaries)
    code, _, body = call(api["base"], "/api/admin/summary?sales=0", headers=bearer())
    assert code == 200 and "sales" not in body and len(api["fake"].summaries) == n
    api["fake"].unavailable = True
    code, _, body = call(api["base"], "/api/admin/summary", headers=bearer())
    assert code == 200 and body["sales"] is None and body["sales_error"]


def test_admin_run_monitoring_202_then_409(api, monkeypatch, capture_mail):
    gate = threading.Event()

    def slow(mode, url):
        gate.wait(10)
        return result(site="watch.example", findings=[F2])
    monkeypatch.setattr(server, "_run_runner", slow)          # monitoring takes paid workers itself
    code, h, body = call(api["base"], "/api/admin/run-monitoring", method="POST", raw=b"", headers=bearer())
    assert code == 202 and body == {"ok": True, "started": True} and h["Cache-Control"] == "no-store"
    code, _, body = call(api["base"], "/api/admin/run-monitoring", method="POST", raw=b"", headers=bearer())
    assert code == 409 and not body["ok"]
    code, _, body = call(api["base"], "/api/admin/summary?sales=0", headers=bearer())
    assert body["monitoring"]["running"] is True
    gate.set()
    assert wait_for(lambda: not monitor.is_running())
    code, _, body = call(api["base"], "/api/admin/summary?sales=0", headers=bearer())
    assert body["monitoring"]["last_run"]["counts"]["scanned"] == 1
    assert len(capture_mail) == 1 and capture_mail[0]["To"] == "owner@watch.example"
    # the report link now shows the monitoring result, without another run
    code, _, rep = call(api["base"], "/api/report?order_id=" + OID_MON)
    assert code == 200 and rep["report"]["findings"] == [F2]


def test_cors_allows_authorization_for_site_origin_only(api):
    code, h, _ = call(api["base"], "/api/admin/summary", method="OPTIONS")
    assert code == 204 and h["Access-Control-Allow-Origin"] == ORIGIN
    assert "Authorization" in h["Access-Control-Allow-Headers"]
    code, h, _ = call(api["base"], "/api/admin/summary", method="OPTIONS", origin="https://evil.example")
    assert "Access-Control-Allow-Origin" not in h and "Authorization" not in h["Access-Control-Allow-Headers"]
    code, h, _ = call(api["base"], "/api/admin/summary", method="OPTIONS", origin=None)
    assert "Authorization" not in h["Access-Control-Allow-Headers"]


def hook(base, event, sig="good"):
    return call(base, "/api/square/webhook", raw=json.dumps(event).encode(), origin=None,
                headers={"x-square-hmacsha256-signature": sig})


def test_webhook_payment_completed_prewarms_and_emails_once(api, capture_mail):
    ev = {"type": "payment.updated", "order_id": OID_PRO}
    assert hook(api["base"], ev, sig="bad")[0] == 401
    assert hook(api["base"], ev)[0] == 200
    assert wait_for(lambda: len(capture_mail) == 1)
    assert api["runs"] == [("pro", "https://pro.example/")]
    m = capture_mail[0]
    assert m["To"] == "buyer-ppp@example.com" and "pro.example" in m["Subject"]
    assert ORIGIN + "/dashboard.html?order_id=" + OID_PRO in m.get_content()
    for _ in range(3):                                         # Square retries the event
        assert hook(api["base"], ev)[0] == 200
    time.sleep(0.5)
    assert len(capture_mail) == 1 and len(api["runs"]) == 1


def test_webhook_other_events_do_nothing(api, capture_mail):
    assert hook(api["base"], {"type": "subscription.updated", "subscription_id": SUB})[0] == 200
    assert hook(api["base"], {"type": "refund.updated"})[0] == 200
    assert hook(api["base"], {"type": "payment.updated", "order_id": "../../x"})[0] == 200
    time.sleep(0.3)
    assert api["runs"] == [] and capture_mail == []


def test_webhook_with_mail_off_still_prewarms(api, monkeypatch):
    monkeypatch.delenv("MAIL_BACKEND", raising=False)
    assert hook(api["base"], {"type": "payment.updated", "order_id": OID_CHECKUP})[0] == 200
    assert wait_for(lambda: api["runs"])
    assert not api["db"].email_sent("report_ready:" + OID_CHECKUP)


def test_no_order_ids_tokens_or_emails_in_logs(api, capture_mail, capsys, monkeypatch):
    monkeypatch.setitem(server.LIMITS, "admin-fail", (50, 3600))
    call(api["base"], "/api/dashboard?order_id=" + OID_MON)
    call(api["base"], "/api/cancel", {"order_id": OID_MON})
    call(api["base"], "/api/admin/summary", headers=bearer())
    call(api["base"], "/api/admin/summary", headers=bearer("guess-" * 6))
    hook(api["base"], {"type": "payment.updated", "order_id": OID_PRO})
    wait_for(lambda: capture_mail)
    err = capsys.readouterr().err
    assert "/api/dashboard" in err                            # paths are logged...
    for secret in (OID_MON, OID_PRO, SUB, ADMIN, "buyer-ppp@example.com", "owner@watch.example"):
        assert secret not in err                              # ...never ids, tokens or emails


def test_startup_warns_on_short_admin_token(monkeypatch, capsys):
    monkeypatch.setenv("SQUARE_ENV", "sandbox")
    monkeypatch.delenv("SELFSERVE_TEST_ALLOW_LOOPBACK", raising=False)
    monkeypatch.setenv("SQUARE_WEBHOOK_SIGNATURE_KEY", "k")
    monkeypatch.setenv("ADMIN_TOKEN", "short")
    server.check_startup()
    err = capsys.readouterr().err
    assert "admin is off" in err and "short" not in err.replace("shorter", "")


def test_monitor_workflow_is_gated_on_secrets():
    repo = os.path.abspath(os.path.join(API, "..", ".."))
    yml = open(os.path.join(repo, ".github", "workflows", "apex-monitor.yml")).read()
    assert "schedule:" in yml and "workflow_dispatch:" in yml
    assert "secrets.APEX_API_BASE" in yml and "secrets.APEX_ADMIN_TOKEN" in yml
    assert yml.count("-X POST") == 1 and "/api/admin/run-monitoring" in yml
    assert "so nothing was re-checked" in yml and "exit 0" in yml
    assert "Bearer $APEX_ADMIN_TOKEN\" " not in yml            # token is never on a curl command line


# ---------------------------------------------------------------- review fixes (round 1)

def unreachable(oid):
    """The paid run could not reach the site: the automatic refund is allowed."""
    with server._lock:
        server._fatal[oid] = time.time()


def test_refund_of_monitor_order_cancels_subscription_first(api):
    leftovers_done()
    unreachable(OID_MON)
    code, _, body = call(api["base"], "/api/refund", {"order_id": OID_MON})
    assert code == 200 and body == {"ok": True, "status": "succeeded"}
    assert api["fake"].events == ["cancel", "refund"] and api["fake"].cancels == [SUB]
    # one-time plans: no subscription involved
    leftovers_done()
    unreachable(OID_CHECKUP)
    assert call(api["base"], "/api/refund", {"order_id": OID_CHECKUP})[0] == 200
    assert api["fake"].events == ["cancel", "refund", "refund"]


def test_refund_of_monitor_order_refused_when_cancel_fails(api, monkeypatch):
    unreachable(OID_MON)
    api["fake"].cancel_fails = True
    code, _, body = call(api["base"], "/api/refund", {"order_id": OID_MON})
    assert code == 503 and "renewal" in body["error"] and "nothing was refunded" in body["error"]
    assert api["fake"].refunds == []
    # no subscription found: refused too (a refund must never leave the renewal running)
    api["fake"].cancel_fails = False
    monkeypatch.setattr(square_api, "subscription_for_order", lambda paid: None)
    code, _, body = call(api["base"], "/api/refund", {"order_id": OID_MON})
    assert code == 409 and "by hand" in body["error"] and api["fake"].refunds == []   # a way on, not "try again"
    # an already-cancelled subscription: the refund goes ahead without cancelling twice
    monkeypatch.setattr(square_api, "subscription_for_order",
                        lambda paid: dict(api["fake"].sub, canceled_date="2026-02-01"))
    assert call(api["base"], "/api/refund", {"order_id": OID_MON})[0] == 200
    assert api["fake"].refunds == [OID_MON] and api["fake"].cancels == []


def test_refunded_monitor_order_still_gets_dashboard_and_cancel(api):
    api["fake"].orders[OID_MON]["refunded"] = True
    code, _, body = call(api["base"], "/api/dashboard?order_id=" + OID_MON)
    assert code == 200 and body["refunded"] is True and body["plan"] == "monitor"
    assert body["report_path"] is None and body["subscription"]["status"] == "ACTIVE"
    code, _, body = call(api["base"], "/api/cancel", {"order_id": OID_MON})
    assert code == 200 and body["ends"] == "2026-02-01" and api["fake"].cancels == [SUB]
    assert call(api["base"], "/api/report?order_id=" + OID_MON)[0] == 402      # the report itself is gone


def test_no_cached_monitoring_result_for_refunded_orders(api, db):
    unreachable(OID_MON)
    assert call(api["base"], "/api/refund", {"order_id": OID_MON})[0] == 200
    server._monitor_result(OID_MON, result(site="watch.example"))     # a run that was already going
    assert server._cached(OID_MON) is None
    # and the monitoring run itself leaves a refunded order alone (Square says refunded)
    api["fake"].orders[OID_MON]["refunded"] = True
    got = []
    c = monitor.run_monitoring(lambda m, u: result(), now=JAN1, store=db, on_result=lambda o, r: got.append(o))
    assert c["sites"] == 0 and c["scanned"] == 0 and got == [] and db.last_scan(OID_MON) is None


def test_monitoring_with_a_fresh_store_every_day_emails_once_a_month(fake, capture_mail, tmp_path):
    """Render's free disk is wiped on every redeploy: the monthly marker lives on the Square order."""
    scans = []

    def run(mode, url):
        scans.append(url)
        return result(site="watch.example", findings=[F1])
    for day in range(75):
        st = store_mod.Store(str(tmp_path / ("day%d" % day) / "apex.sqlite3"))
        try:
            monitor.run_monitoring(run, now=JAN1 + day * DAY + 3600, store=st)
        finally:
            st.close()
    months = [w[2] for w in fake.state_writes]
    assert months == ["2026-01", "2026-02", "2026-03"] and len(capture_mail) == 3 and len(scans) == 3
    assert fake.state[OID_MON]["failing"] == ["1.1"]


def test_failed_monthly_send_is_retried_the_next_day(fake, capture_mail, tmp_path, monkeypatch):
    real_send, tries = mailer.send, []

    def flaky(kind, to, **kw):
        tries.append(kind)
        return False if len(tries) == 1 else real_send(kind, to, **kw)
    monkeypatch.setattr(mailer, "send", flaky)
    counts = []
    for day in range(4):
        st = store_mod.Store(str(tmp_path / ("d%d" % day) / "apex.sqlite3"))     # fresh disk each day
        counts.append(monitor.run_monitoring(lambda m, u: result(site="watch.example"),
                                             now=JAN1 + day * DAY, store=st))
        st.close()
    assert [c["scanned"] for c in counts] == [1, 1, 0, 0]
    assert [c["emails_sent"] for c in counts] == [0, 1, 0, 0]
    assert len(tries) == 2 and len(capture_mail) == 1 and len(fake.state_writes) == 1


def test_diff_never_calls_a_not_measured_check_fixed_or_new():
    prev = {"at": 1, "score": 70, "issues": [F1, F2], "not_measured": ["4.1"]}
    # 1.1 not measured now (not "fixed"); 4.1 failing now but not measured before (not "new")
    d = monitor.diff(prev, [F2, F3], "C", 70, ["1.1"])
    assert d["fixed"] == [] and d["new"] == []
    d = monitor.diff(prev, [F3], "C", 75, [])
    assert d["fixed"] == [F1, F2] and d["new"] == []
    res = result(findings=[F1])
    res["report"]["not_measured"] = [{"id": "3.7", "label": "x", "reason": "limit"}]
    res["report"]["pages"] = [{"path": "/a", "issues": [], "not_measured": [{"id": "p.h1"}]}]
    assert monitor.not_measured_of(res) == ["3.7", "page:/a:p.h1"]


def test_monitoring_diff_uses_the_emailed_baseline_from_square(fake, capture_mail, tmp_path):
    fake.state[OID_MON] = {"last": JAN1 - 30 * DAY, "month": "2025-12", "failing": ["1.1", "2.3"],
                           "not_measured": ["4.1"]}
    st = store_mod.Store(str(tmp_path / "x" / "apex.sqlite3"))              # empty disk: no local copy
    res = result(site="watch.example", findings=[F3])
    res["report"]["not_measured"] = [{"id": "2.3"}]
    res["report"]["passed"] = [{"id": "1.1", "title": "Page loads slowly"}]
    monitor.run_monitoring(lambda m, u: res, now=JAN1, store=st)
    ch = st.latest_changes(OID_MON)
    assert [i["id"] for i in ch["fixed"]] == ["1.1"] and ch["new"] == []    # 2.3 not measured, 4.1 was not
    assert ch["fixed"][0]["title"] == "Page loads slowly"
    st.close()


def test_buyer_report_views_do_not_reset_the_monitoring_clock(api, db, fake, monkeypatch):
    monkeypatch.setenv("REPORT_STORE", "off")             # so each visit after a restart checks again
    code, _, _ = call(api["base"], "/api/report?order_id=" + OID_MON)            # the purchase report
    assert code == 200 and wait_for(lambda: fake.state_writes)
    assert len(fake.state_writes) == 1 and fake.state_writes[0][2] is None
    first_at = fake.state[OID_MON]["last"]
    with db._lock:                                                              # make it a month old
        db._db.execute("UPDATE scans SET at=at-? WHERE order_id=?", (26 * DAY, OID_MON))
    fake.state[OID_MON]["last"] = first_at - 26 * DAY
    server._reports.clear()
    assert call(api["base"], "/api/report?order_id=" + OID_MON)[0] == 200       # the buyer opens it again
    time.sleep(0.3)
    assert len(fake.state_writes) == 1                                          # clock not moved
    assert db.last_scan(OID_MON)["source"] == "view"
    assert db.baseline(OID_MON)["source"] == "report"                           # nor the baseline
    c = monitor.run_monitoring(lambda m, u: result(site="watch.example"), store=db)
    assert c["scanned"] == 1                                                    # due, despite the view


def test_report_ready_from_page_load_when_prewarm_was_busy_and_once_across_a_wipe(api, capture_mail, monkeypatch,
                                                                                     tmp_path):
    busy = {"on": True}

    def run(mode, url, pool=None):
        if busy["on"]:
            return dict(server.BUSY)
        return result(site="watch.example")
    monkeypatch.setattr(server, "run_checkup", run)
    assert hook(api["base"], {"type": "payment.updated", "order_id": OID_MON})[0] == 200
    time.sleep(0.5)
    assert capture_mail == []                                                   # prewarm got "busy", tries again in 2 min
    busy["on"] = False
    assert call(api["base"], "/api/report?order_id=" + OID_MON)[0] == 200       # the buyer's own page load
    assert wait_for(lambda: len(capture_mail) == 1)
    body = capture_mail[0].get_content()
    assert capture_mail[0]["To"] == "buyer-mmm@example.com"
    assert "$29 for the first month" in body and "then $19 a month" in body
    assert "renews every month until you cancel" in body and "end of the month you have already paid" in body
    assert ORIGIN + "/dashboard.html?order_id=" + OID_MON in body
    assert wait_for(lambda: OID_MON in api["fake"].ready)
    # restart on a wiped disk: no second email (the mark is on the Square order)
    fresh = store_mod.Store(str(tmp_path / "wiped" / "apex.sqlite3"))
    store_mod.set_default(fresh)
    with server._lock:
        server._reports.clear()
        server._ready_sent.clear()
    assert call(api["base"], "/api/report?order_id=" + OID_MON)[0] == 200
    assert hook(api["base"], {"type": "payment.updated", "order_id": OID_MON})[0] == 200
    time.sleep(0.5)
    assert len(capture_mail) == 1
    fresh.close()


def test_report_ready_for_one_time_plan_has_no_renewal_terms(api, capture_mail):
    assert call(api["base"], "/api/report?order_id=" + OID_CHECKUP)[0] == 200
    assert wait_for(lambda: len(capture_mail) == 1)
    assert "renews" not in capture_mail[0].get_content()


def test_a_waiting_buyer_gets_a_worker_before_the_next_monitoring_site(monkeypatch):
    sem = threading.BoundedSemaphore(1)
    monkeypatch.setitem(server.POOLS, "paid", sem)
    order = []

    def runner(mode, url):
        order.append(url)
        time.sleep(0.2)
        return result()
    monkeypatch.setattr(server, "_run_runner", runner)
    assert sem.acquire(timeout=1)                         # a scan is running
    mon = threading.Thread(target=server.background_run_checkup, args=("full", "https://monitor.example/"))
    mon.start()
    time.sleep(0.4)                                       # monitoring is waiting for the worker
    buyer = threading.Thread(target=server.run_checkup, args=("full", "https://buyer.example/"))
    buyer.start()
    assert wait_for(lambda: server._paid_waiting == 1)
    sem.release()
    buyer.join(10)
    mon.join(10)
    assert order == ["https://buyer.example/", "https://monitor.example/"]
    assert server._paid_waiting == 0


def test_reports_a_restart_left_unfinished_let_every_live_buyer_go_first(monkeypatch, capture_mail):
    """Twenty to make up for, one worker: someone who just paid waits for the check that is running, not for twenty."""
    monkeypatch.setitem(server.POOLS, "paid", threading.BoundedSemaphore(1))
    started, go, order = threading.Event(), threading.Event(), []

    def runner(mode, url):
        order.append(url)
        started.set()
        assert go.wait(20)
        return result()
    monkeypatch.setattr(server, "_run_runner", runner)
    monkeypatch.setattr(server.vault, "load", lambda o: None)
    monkeypatch.setattr(server, "_save", lambda sid, res, plan: res)
    monkeypatch.setattr(server, "_follow_up", lambda *a: None)
    monkeypatch.setattr(square_api, "claim_delivery", lambda sess: "ok")
    monkeypatch.setattr(square_api, "get_paid_order", lambda o, **k: {"order_id": o, "website": "https://%s.example/" % o[-6:].lower(),
                                                                      "plan": "checkup"})
    old = ["ORD%022d" % n for n in range(20)]
    for o in old:
        server.start_prewarm(o, background=True)
    assert started.wait(10) and wait_for(lambda: len(server._inflight) == 20)
    got = {}
    live = [threading.Thread(target=lambda o=o: got.update({o: server.paid_result(o)[0]})) for o in ("ORD" + "L" * 22, old[-1], old[-2])]
    [t.start() for t in live]
    try:
        # someone new, and two buyers whose own report was still waiting for a quiet moment
        assert wait_for(lambda: server._paid_waiting == 3)
        go.set()
        [t.join(20) for t in live]
        assert set(got.values()) == {200}
        assert {u[8:14] for u in order[1:4]} == {"llllll", "%06d" % 19, "%06d" % 18}
        assert wait_for(lambda: not server._prewarming and not server._inflight)
        assert len(order) == len(set(order)) == 21                # and each was checked once
    finally:
        go.set()


def test_one_site_that_goes_wrong_never_costs_the_others_their_monthly_check(db, fake, capture_mail, monkeypatch):
    fake.sites = [{"subscription_id": "S%d" % n, "order_id": o, "website": w, "email": "m%d@shop.example" % n}
                  for n, (o, w) in enumerate([(OID_MON, "https://watch.example/"), (OID_PRO, "https://pro.example/"),
                                              (OID_OLD, "https://old.example/"), (OID_CHECKUP, "https://shop.example/")])]
    real, kept = fake.get_paid_order, []
    monkeypatch.setattr(square_api, "get_paid_order", lambda o: real(o) if o != OID_MON else {}["cut off"])

    def on_result(o, res):
        if o == OID_PRO:
            raise RuntimeError("odd")

    def on_failed(o):
        kept.append(o)
        raise server.vault.VaultDown("x")
    c = monitor.run_monitoring(lambda m, u: result() if "old" not in u else {"ok": False}, now=JAN1, store=db, on_result=on_result,
                               on_failed=on_failed)
    assert (c["sites"], c["scanned"], c["not_checked"], c["emails_sent"]) == (4, 1, 3, 1)
    assert kept == [OID_MON, OID_PRO, OID_OLD]                    # each of these keeps the report it has


def test_monitoring_pauses_between_sites(fake, db, monkeypatch, capture_mail):
    monkeypatch.setattr(monitor, "PAUSE_BETWEEN_S", 0.3)
    fake.sites = fake.sites + [dict(fake.sites[0], subscription_id="SUB2", order_id=OID_PRO,
                                    website="https://pro.example/")]
    times = []

    def run(mode, url):
        times.append(time.time())
        return result()
    assert monitor.run_monitoring(run, now=JAN1, store=db)["scanned"] == 2
    assert times[1] - times[0] >= 0.3


def test_webhook_prewarm_does_not_spend_the_paid_ip_bucket(api, monkeypatch):
    monkeypatch.setitem(server.LIMITS, "paid-ip", (1, 3600))
    for oid in (OID_CHECKUP, OID_PRO, OID_OLD):
        assert hook(api["base"], {"type": "payment.updated", "order_id": oid})[0] == 200
    assert wait_for(lambda: len(api["runs"]) == 3)
    assert call(api["base"], "/api/report?order_id=" + OID_MON)[0] == 200      # the buyer's own bucket is untouched


def test_webhook_for_a_non_apex_order_asks_square_once(api):
    other = "ORDSHOPSALE00000000000001"
    before = api["fake"].order_calls
    for _ in range(4):
        assert hook(api["base"], {"type": "payment.updated", "order_id": other})[0] == 200
        time.sleep(0.2)
    assert api["fake"].order_calls - before == 1 and api["runs"] == []


def test_find_emails_the_links_when_mail_is_on(api, capture_mail):
    fake = api["fake"]
    fake.found = [{"email": "buyer@shop.example", "order_id": OID_CHECKUP, "website": "https://shop.example/",
                   "created": JAN1}]
    fake.found_monitor = [{"email": "buyer@shop.example", "order_id": OID_MON, "website": "https://www.shop.example",
                           "created": JAN1 - 200 * DAY}]                   # older than 30 days: still found
    code, _, body = call(api["base"], "/api/find", {"email": "Buyer@Shop.example", "website": "shop.example"})
    assert code == 200 and body == {"ok": True, "emailed": True}
    assert wait_for(lambda: len(capture_mail) == 1)
    m = capture_mail[0]
    text = m.get_content()
    assert m["To"] == "buyer@shop.example" and m["Subject"] == "Your Apex Forge checkup links"
    for oid in (OID_CHECKUP, OID_MON):
        assert ORIGIN + "/report.html?order_id=" + oid in text and ORIGIN + "/dashboard.html?order_id=" + oid in text
    # nothing found: the very same answer, and no email
    for email, site in (("buyer@shop.example", "other.example"), ("nobody@shop.example", "shop.example")):
        code2, _, body2 = call(api["base"], "/api/find", {"email": email, "website": site})
        assert (code2, body2) == (code, body)
    time.sleep(0.4)
    assert len(capture_mail) == 1
    assert call(api["base"], "/api/find", {"email": "not an email", "website": "shop.example"})[0] == 400


def test_find_never_shows_links_even_when_mail_is_off(api, monkeypatch):
    """Knowing a buyer's email and website is not proof of being that buyer."""
    monkeypatch.delenv("MAIL_BACKEND", raising=False)
    api["fake"].found = [{"email": "buyer@shop.example", "order_id": OID_CHECKUP,
                          "website": "https://shop.example/", "created": JAN1}]
    asked = []
    monkeypatch.setattr(square_api, "find_orders", lambda email: asked.append(email) or api["fake"].find_orders(email))
    hit = call(api["base"], "/api/find", {"email": "buyer@shop.example", "website": "shop.example"})
    assert hit[0] == 503 and hit[2] == {"ok": False, "emails_off": True, "error": server.EMAILS_OFF_MSG}
    # a miss gets the very same answer, so it doesn't even say whether someone is a customer
    for email, site in (("buyer@shop.example", "x.example"), ("nobody@shop.example", "shop.example")):
        miss = call(api["base"], "/api/find", {"email": email, "website": site})
        assert (miss[0], miss[2]) == (hit[0], hit[2])
    assert asked == []


@pytest.mark.parametrize("mail", ["off", "on"])
def test_no_endpoint_gives_an_order_reference_for_an_email(api, monkeypatch, capture_mail, mail):
    if mail == "off":
        monkeypatch.delenv("MAIL_BACKEND", raising=False)
    api["fake"].found = [{"email": "buyer@shop.example", "order_id": OID_CHECKUP,
                          "website": "https://shop.example/", "created": JAN1}]
    who = {"email": "buyer@shop.example", "website": "shop.example", "url": "https://shop.example/"}
    for path in ("/api/find", "/api/check", "/api/cancel", "/api/refund"):
        assert OID_CHECKUP not in json.dumps(call(api["base"], path, who)[2])
    for path in ("/api/report", "/api/report.pdf", "/api/dashboard"):
        assert OID_CHECKUP not in json.dumps(call(api["base"], path + "?email=buyer@shop.example&website=shop.example")[2])


@pytest.fixture
def smtp(monkeypatch, tls_pair):
    """A mail server that takes our mail, until a test tells it not to."""
    server_ctx, cafile = tls_pair
    f = FakeSMTP(server_ctx)
    smtp_env(monkeypatch, f.port)
    monkeypatch.setattr(mailer, "_tls_context", lambda: ssl.create_default_context(cafile=cafile))
    yield f
    f.close()


@pytest.fixture
def real_money(monkeypatch):
    monkeypatch.setenv("SQUARE_ENV", "production")
    monkeypatch.setenv("SQUARE_WEBHOOK_SIGNATURE_KEY", "k" * 22)
    monkeypatch.setenv("SQUARE_WEBHOOK_URL", "https://api.example/api/square/webhook")
    monkeypatch.setenv("ALERT_EMAIL", "owner@apex.example")
    monkeypatch.setenv("REPORT_STORE", "disk")
    monkeypatch.setenv("REPORT_DISK_IS_PERMANENT", "1")
    monkeypatch.delenv("SELFSERVE_TEST_ALLOW_LOOPBACK", raising=False)
    monkeypatch.setattr(server.vault, "_is_temporary", lambda folder: False)                 # (tests live in a temporary folder)


def on_sale(api):
    """(plans the site offers, status of a checkout attempt)"""
    server._hits.clear()
    plans = call(api["base"], "/api/plans")[2]["plans"]
    code = call(api["base"], "/api/checkout", {"url": "shop.example"})[0]
    return [p["id"] for p in plans if p["available"]], code


def forget_answer():
    """As if the last answer from the mail server had just run out."""
    with mailer._health_lock:
        mailer._health["until"] = 0


ALL_PLANS = ["checkup", "pro", "monitor"]


def test_real_sales_wait_until_the_report_can_be_emailed(api, monkeypatch, capsys, real_money):
    """With real money, a buyer who closes the tab must be able to get the report back."""
    monkeypatch.delenv("MAIL_BACKEND", raising=False)
    assert on_sale(api) == ([], 503) and api["fake"].checkouts == []
    server.check_startup()
    assert "checkout stays off" in capsys.readouterr().err
    # practice mode sells without email, so the first test purchase needs less setup
    monkeypatch.setenv("SQUARE_ENV", "sandbox")
    assert on_sale(api) == (["checkup", "pro"], 200)


def test_real_sales_start_when_the_mail_server_lets_us_in(api, smtp, real_money):
    assert on_sale(api) == (ALL_PLANS, 200)
    assert smtp.messages == []                                    # the check itself emails nobody


@pytest.mark.parametrize("fault", ["login", "sender", "port blocked", "no reply"])
def test_no_real_sale_while_mail_is_switched_on_but_does_not_work(api, smtp, real_money, monkeypatch, fault, capsys):
    """Filled-in settings prove nothing: Render's free servers block the usual mail port."""
    silent = None
    if fault == "login":
        smtp.login_ok = False
    elif fault == "sender":
        smtp.sender_ok = False
    elif fault == "port blocked":
        with socket.create_server(("127.0.0.1", 0)) as free:
            monkeypatch.setenv("SMTP_PORT", str(free.getsockname()[1]))       # nobody listens there any more
    else:
        silent = socket.create_server(("127.0.0.1", 0))           # takes the call, says nothing (a firewall)
        monkeypatch.setenv("SMTP_PORT", str(silent.getsockname()[1]))
        monkeypatch.setattr(mailer, "CHECK_LIMIT_S", 0.5)
    assert mailer.enabled() and on_sale(api) == ([], 503)
    assert "mail is not working" in capsys.readouterr().err and mailer.why_not()
    # and a lost link can't be promised to anyone, customer or not
    api["fake"].found = [{"email": "buyer@shop.example", "order_id": OID_PRO, "website": "https://shop.example/"}]
    answers = [call(api["base"], "/api/find", {"email": e, "website": "shop.example"})[::2]
               for e in ("buyer@shop.example", "nobody@shop.example")]
    assert answers[0] == answers[1] == (503, {"ok": False, "emails_off": True, "error": server.EMAILS_OFF_MSG})
    if silent:
        silent.close()


def test_sales_stop_when_mail_breaks_and_start_again_when_it_is_back(api, smtp, real_money):
    assert on_sale(api)[1] == 200
    smtp.login_ok = False                                         # e.g. the mail password was changed
    assert mailer.send("report_ready", "b@shop.example", order_id=OID_PRO, site="pro.example") is False
    assert on_sale(api) == ([], 503)                              # at once, not at the next check
    smtp.login_ok = True
    assert on_sale(api)[1] == 503                                 # asked a moment ago
    forget_answer()
    assert wait_for(lambda: on_sale(api)[1] == 200)


def test_a_stale_good_answer_is_checked_again_in_the_background(api, smtp, real_money):
    assert on_sale(api)[1] == 200
    smtp.login_ok = False
    forget_answer()
    assert wait_for(lambda: on_sale(api)[1] == 503)


def owner_mail(smtp):
    return [m for m in smtp.messages if "owner@apex.example" in m["rcpt"][0]]


def refuse(smtp, *words, all_of_them=False):
    smtp.refuses = words
    smtp.data_ok = not all_of_them


def ready_mail(to="b@shop.example", site="pro.example"):
    return mailer.send("report_ready", to, order_id=OID_PRO, site=site)


def settled():
    return wait_for(lambda: not mailer._health["testing"])


def test_one_refused_email_does_not_close_the_shop(api, smtp, real_money):
    """A dead address, or one website name that a mail filter dislikes, is that buyer's problem."""
    assert on_sale(api)[1] == 200
    smtp.dead = ("gone@shop.example",)
    assert ready_mail("gone@shop.example") is False and ready_mail("not an address") is False
    assert settled() and on_sale(api)[1] == 200
    assert len(owner_mail(smtp)) == 1                             # that is how we know
    refuse(smtp, "casino.example")
    for _ in range(10):
        assert ready_mail(site="casino.example") is False
        assert settled() and on_sale(api)[1] == 200
    assert len(owner_mail(smtp)) == 1                             # and he isn't mailed again for each one
    assert ready_mail() is True


@pytest.mark.parametrize("fault", ["every message", "every recipient"])
def test_sales_stop_when_every_email_is_refused_and_stay_stopped(api, smtp, real_money, monkeypatch, fault):
    """Signing in still works, so only an email that goes through can open the shop again."""
    assert on_sale(api)[1] == 200
    if fault == "every message":
        smtp.data_ok = False
    else:
        smtp.rcpt_ok = False
    assert ready_mail() is False
    assert wait_for(lambda: on_sale(api)[1] == 503)
    for _ in range(3):
        forget_answer()
        on_sale(api)
        time.sleep(0.3)
        assert on_sale(api)[1] == 503
    smtp.data_ok = smtp.rcpt_ok = True
    forget_answer()
    assert wait_for(lambda: on_sale(api)[1] == 200) and len(owner_mail(smtp)) == 1


def test_a_mail_server_that_drips_forever_is_cut_off(api, smtp, real_money, monkeypatch):
    assert on_sale(api)[1] == 200
    monkeypatch.setattr(mailer, "CHECK_LIMIT_S", 0.6)
    monkeypatch.setattr(mailer, "SEND_LIMIT_S", 0.6)
    smtp.drip = True
    t0 = time.time()
    assert ready_mail() is False and time.time() - t0 < 3
    forget_answer()
    assert wait_for(lambda: on_sale(api)[1] == 503, 5)
    # nor does it keep the first visitors of a new server waiting
    with mailer._health_lock:
        mailer._health["for"] = None
    t0, got = time.time(), []
    ts = [threading.Thread(target=lambda: got.append(mailer.works())) for _ in range(20)]
    [t.start() for t in ts], [t.join(10) for t in ts]
    assert got == [False] * 20 and time.time() - t0 < 5


def test_the_owners_stop_button(api, smtp, real_money, monkeypatch):
    assert on_sale(api)[1] == 200
    for v in ("off", " OFF ", "no", "false", "0", "stop", "off.", '"off"', ""):              # whatever they type, they meant stop
        monkeypatch.setenv("SELLING", v)
        assert on_sale(api) == ([], 503), v
    for v in ("on", " On "):
        monkeypatch.setenv("SELLING", v)
        assert on_sale(api)[1] == 200
    monkeypatch.delenv("SELLING")
    assert on_sale(api)[1] == 200
    monkeypatch.setenv("SELLING", "off")
    monkeypatch.setenv("SQUARE_ENV", "sandbox")
    assert on_sale(api) == ([], 503)


def test_no_real_sale_while_reports_cannot_be_saved(api, smtp, real_money, monkeypatch):
    assert on_sale(api)[1] == 200
    monkeypatch.setattr(server.vault, "works", lambda: False)
    assert on_sale(api) == ([], 503)


ADDRESSES = ("Brandon <me@apex.example>", "me@apex", "me@apex.example, you@apex.example", "me at apex")


@pytest.mark.parametrize("name", ["MAIL_FROM", "MAIL_REPLY_TO", "ALERT_EMAIL"])
def test_one_address_that_cannot_be_used_stops_real_sales_and_is_named(api, smtp, real_money, monkeypatch, capsys, name):
    """With a bad MAIL_REPLY_TO every email failed, while the mail server let us in and the shop stayed open."""
    import square_cli
    assert on_sale(api)[1] == 200 and ready_mail() is True
    for bad in ADDRESSES:
        monkeypatch.setenv(name, bad)
        assert not mailer.enabled() and mailer.bad_setting() == name and on_sale(api) == ([], 503)
        [(level, line)] = square_cli._mail_rows()
        server.check_startup()
        err = capsys.readouterr().err
        assert level == "FAIL" and name in line and name in err and bad not in line + err
    monkeypatch.setenv(name, " me@apex.example ")
    assert mailer.enabled() and mailer.bad_setting() == ""
    assert wait_for(lambda: on_sale(api)[1] == 200) and ready_mail() is True


def test_an_email_we_cannot_write_is_noticed_before_anyone_buys(api, smtp, real_money, monkeypatch):
    real = mailer.compose
    for kind in mailer.KINDS:                                     # each kind that a buyer or the owner may need
        monkeypatch.setattr(mailer, "compose", lambda k, to, **c: real(k, to, **c) if k != kind else {}["a mistake in a text"])
        with mailer._health_lock:
            mailer._health["for"] = None
        assert mailer.works() is False and mailer.why_not() == "KeyError" and on_sale(api) == ([], 503)
    assert smtp.messages == []


def test_many_visitors_cause_one_mail_check(smtp):
    smtp.commands.clear()
    ts = [threading.Thread(target=mailer.works) for _ in range(12)]
    [t.start() for t in ts], [t.join(10) for t in ts]
    assert smtp.commands.count("STARTTLS") == 1 and mailer.works()


@pytest.mark.parametrize("missing", ["SQUARE_WEBHOOK_SIGNATURE_KEY", "SQUARE_WEBHOOK_URL", "ALERT_EMAIL", "REPORT_STORE"])
def test_no_real_sale_while_a_setting_a_buyer_depends_on_is_missing(api, smtp, real_money, monkeypatch, missing, capsys):
    """Without them, a buyer who closes the tab right after paying gets no report and no email."""
    monkeypatch.delenv(missing)
    assert on_sale(api) == ([], 503)
    server.check_startup()
    assert "nothing is on sale" in capsys.readouterr().err


# ---------------------------------------------------------------- the emails a buyer must not miss

def quick_retries(monkeypatch):
    monkeypatch.setattr(server, "PREWARM_DELAYS", (0.05, 0.05, 0.05, 0.05, 0.05))
    monkeypatch.setattr(server, "READY_RETRIES", (0.05,) * 40)


def paid(api, oid=OID_PRO):
    assert hook(api["base"], {"type": "payment.updated", "order_id": oid})[0] == 200


def buyers(box):
    return [m["Subject"] for m in box if m["To"].startswith("buyer")]


def subjects(box):
    return [m["Subject"] for m in box]


def test_ready_email_goes_out_after_a_mail_outage(api, smtp, monkeypatch, capsys):
    quick_retries(monkeypatch)
    monkeypatch.setattr(mailer, "BROKEN_S", 0.05)
    smtp.login_ok = False
    paid(api)
    assert wait_for(lambda: server._built(OID_PRO))
    time.sleep(0.4)
    assert smtp.messages == []
    smtp.login_ok = True
    assert wait_for(lambda: smtp.messages)
    time.sleep(0.4)
    assert len(smtp.messages) == 1 and OID_PRO in api["fake"].ready
    err = capsys.readouterr().err
    assert OID_PRO not in err and "@" not in err and "pro.example" not in err


def test_reopening_a_report_sends_the_email_that_never_went_out(api, capture_mail, monkeypatch):
    monkeypatch.setattr(server, "READY_RETRIES", (0.05, 0.05))
    real = mailer.send
    monkeypatch.setattr(mailer, "send", lambda *a, **k: False)
    assert call(api["base"], "/api/report?order_id=" + OID_PRO)[0] == 200
    time.sleep(0.5)                                               # every retry is used up
    monkeypatch.setattr(mailer, "send", real)
    assert capture_mail == []
    for _ in range(3):
        assert call(api["base"], "/api/report?order_id=" + OID_PRO)[0] == 200
    assert wait_for(lambda: capture_mail)
    time.sleep(0.3)
    assert subjects(capture_mail) == ["Your website checkup for pro.example is ready"]


def cannot_check(api, monkeypatch, answer=None):
    """Every check fails; returns the switch and the list of tries."""
    state = {"down": True, "tries": []}

    def run(mode, url, pool=None):
        state["tries"].append(mode)
        if state["down"]:
            return dict(answer or {"ok": False, "fatal": True, "error": "We couldn't load that website."})
        return result(site=url.split("//")[1].strip("/"))
    monkeypatch.setattr(server, "run_checkup", run)
    return state


@pytest.mark.parametrize("answer", [None, {"ok": False, "error": "The check failed unexpectedly."}])
def test_a_buyer_who_left_hears_from_us_when_the_check_fails(api, capture_mail, monkeypatch, answer):
    quick_retries(monkeypatch)
    state = cannot_check(api, monkeypatch, answer)
    paid(api)
    paid(api)                                                     # Square sends several notices per payment
    assert wait_for(lambda: capture_mail)
    time.sleep(0.4)
    assert buyers(capture_mail) == ["We couldn't finish the check of pro.example yet"] and state["tries"] == ["pro"] * 3
    m = capture_mail[0]
    assert m["To"] == "buyer-ppp@example.com" and ORIGIN + "/report.html?order_id=" + OID_PRO in m.get_content()
    paid(api)
    time.sleep(0.4)
    assert len(capture_mail) == 1                                 # once is enough
    # they open the link once the site is back: the report, and the usual email
    state["down"] = False
    assert call(api["base"], "/api/report?order_id=" + OID_PRO)[0] == 200
    assert wait_for(lambda: len(capture_mail) == 2)
    assert subjects(capture_mail)[1] == "Your website checkup for pro.example is ready"


def test_a_site_that_is_back_on_the_second_try_gives_the_normal_email(api, capture_mail, monkeypatch):
    quick_retries(monkeypatch)
    monkeypatch.setattr(server, "PREWARM_DELAYS", (0.3, 0.3))
    state = cannot_check(api, monkeypatch)
    paid(api)
    assert wait_for(lambda: state["tries"])
    state["down"] = False
    assert wait_for(lambda: capture_mail)
    assert subjects(capture_mail) == ["Your website checkup for pro.example is ready"]


NO_GRADE = dict(result(site="app.example", score=None, grade=None),
                limited={"code": "javascript", "reason": "this page is drawn by JavaScript"})


def test_a_site_we_cannot_judge_is_not_sold_and_the_free_check_says_why(api, monkeypatch):
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: dict(NO_GRADE))
    code, _, body = call(api["base"], "/api/check", {"url": "app.example"})
    assert code == 200 and body["grade"] is None and body["limited"]["reason"] == "this page is drawn by JavaScript"
    code, _, body = call(api["base"], "/api/checkout", {"url": "https://www.app.example/"})
    assert code == 400 and "fair check" in body["error"] and api["fake"].checkouts == []
    assert call(api["base"], "/api/checkout", {"url": "other.example"})[0] == 200
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: result(site="app.example"))      # they rebuilt it
    assert call(api["base"], "/api/check", {"url": "app.example"})[0] == 200
    assert call(api["base"], "/api/checkout", {"url": "app.example"})[0] == 200


def test_a_paid_check_without_an_honest_grade_ends_in_a_refund_not_an_empty_report(api, capture_mail, monkeypatch):
    quick_retries(monkeypatch)
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: dict(NO_GRADE))
    paid(api)
    assert wait_for(lambda: capture_mail)
    assert buyers(capture_mail) == ["We couldn't finish the check of pro.example yet"]
    code, _, body = call(api["base"], "/api/report?order_id=" + OID_CHECKUP)
    assert code == 422 and body["refundable"] is True and "drawn by JavaScript" in body["error"] and "report" not in body
    assert "You can try again" not in body["error"] and "refund yourself" in body["error"]    # another try ends the same
    server._fatal.clear()                                         # after a restart the refund looks again
    assert call(api["base"], "/api/refund", {"order_id": OID_CHECKUP})[0] == 200


def test_the_owner_hears_when_a_subscriber_gets_no_monthly_result(fake, db, capture_mail, monkeypatch):
    monkeypatch.setenv("ALERT_EMAIL", "owner@apex.example")
    fake.state[OID_MON] = {"last": JAN1, "month": "2025-12", "failing": [], "not_measured": []}
    for day, mails in ((30, 0), (39, 0), (41, 1), (42, 1)):
        c = monitor.run_monitoring(lambda m, u: dict(NO_GRADE), now=JAN1 + day * DAY, store=db)
        assert c["not_checked"] == 1 and len(capture_mail) == mails
    assert capture_mail[0]["To"] == "owner@apex.example" and "watch.example" in capture_mail[0].get_content()


def test_no_trouble_email_after_a_refund(api, capture_mail, monkeypatch):
    quick_retries(monkeypatch)
    monkeypatch.setattr(server, "PREWARM_DELAYS", (0.3, 0.3))
    state = cannot_check(api, monkeypatch)
    paid(api)
    assert wait_for(lambda: state["tries"])
    api["fake"].orders[OID_PRO]["refunded"] = True
    time.sleep(1.2)
    assert capture_mail == []


def test_we_keep_trying_while_square_is_down_after_a_sale(api, capture_mail, monkeypatch):
    quick_retries(monkeypatch)
    monkeypatch.setattr(server, "PREWARM_DELAYS", (0.1,) * 12)
    api["fake"].unavailable = True
    paid(api)
    time.sleep(0.7)                                               # more than three tries
    api["fake"].unavailable = False
    assert wait_for(lambda: capture_mail)
    assert subjects(capture_mail) == ["Your website checkup for pro.example is ready"]


def test_we_keep_trying_while_the_checker_is_busy_and_say_nothing_untrue(api, capture_mail, monkeypatch):
    """We never got to their website, so "we tried to check it" waits until nothing else is left to do."""
    quick_retries(monkeypatch)
    state = cannot_check(api, monkeypatch, server.BUSY)
    monkeypatch.setattr(server, "PREWARM_DELAYS", (0.05,) * 5 + (0.6,))
    paid(api)
    assert wait_for(lambda: len(state["tries"]) == 6) and capture_mail == []       # and busy never uses up the tries
    state["down"] = False
    assert wait_for(lambda: capture_mail)
    assert subjects(capture_mail) == ["Your website checkup for pro.example is ready"]
    assert wait_for(lambda: not server._prewarming)


def test_a_payment_that_shows_up_late_on_the_order_is_not_thrown_away(api, capture_mail, monkeypatch):
    """Square's notice can arrive a moment before its own order shows the payment."""
    quick_retries(monkeypatch)
    real, asked = api["fake"].get_paid_order, []

    def lagging(oid, now=None):
        asked.append(oid)
        if len(asked) < 3:
            raise square_api.NotPaidYet("We couldn't find a completed payment for this link.")
        return real(oid)
    monkeypatch.setattr(square_api, "get_paid_order", lagging)
    paid(api)
    assert wait_for(lambda: capture_mail)
    assert subjects(capture_mail) == ["Your website checkup for pro.example is ready"]


def test_no_ready_email_after_a_refund_made_during_the_check(api, capture_mail, monkeypatch):
    def run(mode, url, pool=None):
        api["fake"].orders[OID_PRO]["refunded"] = True            # in the Dashboard, meanwhile
        return result(site="pro.example")
    monkeypatch.setattr(server, "run_checkup", run)
    paid(api)
    assert wait_for(lambda: not server._prewarming)
    time.sleep(0.3)
    assert capture_mail == []


@pytest.mark.parametrize("field", ["refund_started", "ready_mailed", "trouble_mailed", "delivered"])
def test_no_email_that_does_not_fit_the_order_any_more(api, capture_mail, monkeypatch, field):
    real = api["fake"].get_paid_order
    monkeypatch.setattr(square_api, "get_paid_order", lambda oid, now=None: dict(real(oid), **{field: True}))
    assert server.send_check_trouble(OID_PRO) is True
    if field in ("refund_started", "ready_mailed"):
        assert server.send_report_ready(OID_PRO) is False
    assert capture_mail == []


def test_no_trouble_email_once_the_report_is_built(api, capture_mail):
    server._cache_put(server._finished, OID_PRO, {"at": time.time(), "result": result()})
    assert server.send_check_trouble(OID_PRO) is True and capture_mail == []


def test_the_note_that_a_buyer_was_mailed_is_tried_again(api, capture_mail, monkeypatch):
    """After a restart with a wiped disk it is all that stops a second email."""
    monkeypatch.setattr(server, "MARK_RETRIES", (0.05,) * 5)
    api["fake"].mark_fails = 3
    paid(api)
    assert wait_for(lambda: OID_PRO in api["fake"].ready) and len(capture_mail) == 1


def test_an_email_that_was_accepted_is_not_sent_again(api, smtp, monkeypatch):
    quick_retries(monkeypatch)
    smtp.odd_bye = True                                           # a goodbye that doesn't follow the rules
    paid(api)
    assert wait_for(lambda: OID_PRO in api["fake"].ready)
    time.sleep(0.3)
    assert len(smtp.messages) == 1 and mailer.works()


def test_an_email_whose_answer_got_lost_is_sent_twice_at_most(api, smtp, monkeypatch):
    quick_retries(monkeypatch)
    smtp.mute_after_data = True
    paid(api)
    assert wait_for(lambda: OID_PRO in api["fake"].ready)
    time.sleep(0.4)
    assert len(smtp.messages) == 2


def test_a_hanging_mail_server_does_not_hold_up_money(api, smtp, monkeypatch):
    monkeypatch.setattr(mailer, "SEND_LIMIT_S", 3)
    assert mailer.works()
    smtp.drip = True
    done = []
    server.jobs.later("mail-job", lambda: ready_mail() is not False, [0], lane="mail")
    time.sleep(0.2)
    server.jobs.later("money-job", lambda: done.append(1), [0])
    assert wait_for(lambda: done, 1.5)


def test_no_threads_left_does_not_lose_the_order(api, capture_mail, monkeypatch):
    real = server._start_round
    monkeypatch.setattr(server.threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("can't start")))
    with pytest.raises(RuntimeError):
        server.start_prewarm(OID_PRO)
    monkeypatch.undo()
    assert server._start_round is real and OID_PRO not in server._prewarming


# ---------------------------------------------------------------- find my report: limits

def find(api, email="buyer@shop.example", website="shop.example"):
    code, _, body = call(api["base"], "/api/find", {"email": email, "website": website})
    return code, body


def bought(api, *sites, email="buyer@shop.example"):
    api["fake"].found = [{"email": email, "order_id": "ORDFIND%013d" % n, "website": "https://%s/" % w, "created": JAN1 + n}
                         for n, w in enumerate(sites)]


def test_a_stranger_cannot_use_up_a_buyers_lookups(api, capture_mail, monkeypatch):
    monkeypatch.setitem(server.LIMITS, "find-ip", (1000, 3600))
    bought(api, "shop.example")
    for n in range(20):
        assert find(api, website="guess%d.example" % n)[0] == 200
    assert find(api)[0] == 200
    assert wait_for(lambda: len(capture_mail) == 1)


def test_find_limits_hold(api, capture_mail, monkeypatch):
    monkeypatch.setitem(server.LIMITS, "find-ip", (1000, 3600))
    sites = ["s%d.example" % n for n in range(8)]
    bought(api, *sites)
    codes = [find(api, website=sites[0])[0] for _ in range(6)]
    assert codes == [200] * 5 + [429]                             # 5 lookups an hour for one address and site
    server._find_queue.join()
    assert len(capture_mail) == 2                                 # of which 2 send an email
    for w in sites[1:]:
        assert find(api, website=w)[0] == 200
    server._find_queue.join()
    assert len(capture_mail) == 6                                 # and 6 a day for one address
    monkeypatch.setitem(server.LIMITS, "find-mail-all", (6, 86400))
    bought(api, "third.example", email="third@shop.example")
    assert find(api, "third@shop.example", "third.example")[0] == 200
    server._find_queue.join()
    assert len(capture_mail) == 6                                 # and a daily total


def test_the_find_queue_moves_at_the_same_pace_for_customers_and_others(api, capture_mail, monkeypatch):
    monkeypatch.setitem(server.LIMITS, "find-ip", (1000, 3600))
    monkeypatch.setattr(server, "FIND_SLOT_S", 0.4)
    bought(api, "shop.example")
    took = []
    for who in ("nobody@shop.example", "buyer@shop.example"):
        t0 = time.time()
        assert find(api, who)[0] == 200
        server._find_queue.join()
        took.append(time.time() - t0)
    assert len(capture_mail) == 1 and abs(took[0] - took[1]) < 0.1 and min(took) >= 0.4


def test_find_ip_limit(api, capture_mail):
    codes = [find(api, "a%d@shop.example" % n)[0] for n in range(11)]
    assert codes == [200] * 10 + [429]


def test_a_failed_send_does_not_count_against_the_buyer(api, capture_mail, monkeypatch):
    bought(api, "shop.example")
    real = mailer.send
    monkeypatch.setattr(mailer, "send", lambda *a, **k: False)
    for _ in range(3):
        assert find(api)[0] == 200
    server._find_queue.join()
    monkeypatch.setattr(mailer, "send", real)
    assert find(api)[0] == 200
    assert wait_for(lambda: len(capture_mail) == 1)


def test_find_answers_at_once_and_bounds_the_work_while_square_hangs(api, capture_mail, monkeypatch):
    monkeypatch.setitem(server.LIMITS, "find-ip", (1000, 3600))
    monkeypatch.setattr(server, "_find_queue", server.queue.Queue(maxsize=5))
    monkeypatch.setattr(server, "_find_thread", None)
    go, working = threading.Event(), []

    def slow(email):
        working.append(email)
        go.wait(20)
        return []
    monkeypatch.setattr(square_api, "find_orders", slow)
    before, t0 = threading.active_count(), time.time()
    first = find(api, "a0@shop.example")
    assert wait_for(lambda: working)
    codes = [find(api, "a%d@shop.example" % n)[0] for n in range(1, 40)]
    try:
        assert first[0] == 200 and time.time() - t0 < 5
        assert codes == [200] * 5 + [503] * 34 and len(working) == 1
        assert threading.active_count() - before <= 4
        # a full list says the same to everyone
        bought(api, "shop.example")
        assert find(api) == find(api, "nobody@shop.example")
    finally:
        go.set()
        server._find_queue.join()


def test_a_real_send_leaves_no_address_or_order_in_the_logs(api, smtp, capsys):
    bought(api, "shop.example")
    assert find(api)[0] == 200
    assert wait_for(lambda: smtp.messages)
    smtp.data_ok = False
    assert find(api)[0] == 200
    server._find_queue.join()
    err = capsys.readouterr().err
    assert "mail find_links not sent" in err
    assert "ORDFIND" not in err and "buyer" not in err and "shop.example" not in err and "smtp-secret" not in err


def test_a_malformed_request_line_puts_nothing_private_in_the_logs(api, capsys):
    host, port = api["base"].split("//")[1].split(":")
    for raw in (b"GET /api/report?order_id=" + OID_PRO.encode() + b" X HTTP/9.x\r\n\r\n",
                b"GET /api/report?order_id=" + OID_PRO.encode() + b" EXTRA HTTP/1.1\r\n\r\n",
                b"buyer@shop.example " + OID_PRO.encode() + b"\r\n\r\n"):
        with socket.create_connection((host, int(port)), timeout=5) as s:
            s.sendall(raw)
            s.recv(2000)
    time.sleep(0.2)
    err = capsys.readouterr().err
    assert OID_PRO not in err and "buyer@" not in err


def test_store_deletes_one_time_scans_after_30_days(db):
    now = time.time()
    db.add_scan(OID_CHECKUP, "shop.example", "B", 80, [], at=now - 31 * DAY, plan="checkup")
    db.add_scan(OID_PRO, "pro.example", "B", 80, [], at=now - 31 * DAY, plan="pro")
    db.add_scan(OID_OLD, "old.example", "B", 80, [], at=now - 31 * DAY)             # old row: no plan
    db.add_scan(OID_MON, "watch.example", "B", 80, [], at=now - 31 * DAY, plan="monitor")
    db.add_scan(OID_CHECKUP, "shop.example", "A", 90, [], at=now - 1 * DAY, plan="checkup")
    assert db.purge_old() == 3
    assert [h["score"] for h in db.history(OID_CHECKUP)] == [90]
    assert db.history(OID_PRO) == [] and db.history(OID_OLD) == [] and len(db.history(OID_MON)) == 1


def test_store_folder_and_file_are_private(tmp_path, monkeypatch):
    d = tmp_path / "data"
    d.mkdir(mode=0o755)
    os.chmod(d, 0o755)
    old = os.umask(0o022)
    try:
        monkeypatch.setenv("APEX_DATA_DIR", str(d))
        s = store_mod.Store()
        s.add_scan(OID_MON, "watch.example", "B", 80, [], plan="monitor")
    finally:
        os.umask(old)
    assert os.stat(d).st_mode & 0o777 == 0o700
    for f in ("apex.sqlite3", "apex.sqlite3-wal", "apex.sqlite3-shm"):
        if os.path.exists(d / f):
            assert os.stat(d / f).st_mode & 0o777 == 0o600, f
    s.close()


def test_renewal_terms_one_price_reads_as_one_price():
    import mailer as _m
    lines = " ".join(_m.renewal_terms({"first_cents": 2900, "cents": 2900}))
    assert "$29.00 a month" in lines or "$29 a month" in lines
    assert "for the first month" not in lines and "then" not in lines.split("renews")[0]
    two = " ".join(_m.renewal_terms({"first_cents": 2900, "cents": 1900}))
    assert "for the first month" in two
