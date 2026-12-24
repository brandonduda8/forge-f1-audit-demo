"""One computer can't freeze the server, fill its memory or lock paying buyers out.
The real server class and handler on loopback; no network."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import gate  # noqa: E402
import server  # noqa: E402
import square_api as pay  # noqa: E402
from test_money_gaps import SITE, Site, fresh_server, oid, site, sq  # noqa: E402,F401
from test_v2_server import call, wait_for  # noqa: E402

HEALTH = b"GET /health HTTP/1.0\r\n\r\n"


@pytest.fixture
def small(monkeypatch):
    """Few seats. The time limits stay as they are: on a busy machine an honest request may take a second or two."""
    monkeypatch.setattr(gate, "MAX_CONNECTIONS", 20)


@pytest.fixture
def web(sq, site, small):                                                                    # noqa: F811
    srv = gate.Gate(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def dial(web, first=b""):
    c = socket.create_connection(web.server_address, timeout=10)
    if first:
        c.sendall(first)
    return c


def answer(c):
    out = b""
    try:
        while True:
            got = c.recv(65536)
            if not got:
                return out
            out += got
    except OSError:
        return out


def ask(web, raw):
    with dial(web, raw) as c:
        return answer(c)


def base(web):
    return "http://127.0.0.1:%d" % web.server_address[1]


# ---------------------------------------------------------------- connections

@pytest.mark.parametrize("opening", [b"", b"GET /hea", b"POST /api/check HTTP/1.1\r\nHost: x\r\nContent-Length: 4000\r\n\r\n{"])
def test_idle_connections_never_keep_a_visitor_out(web, monkeypatch, opening):
    monkeypatch.setattr(gate, "READ_S", 600)                      # nobody leaves because their time is up
    held = [dial(web, opening) for _ in range(100)]
    for _ in range(5):
        assert b" 200 " in ask(web, HEALTH).split(b"\r\n")[0]
    assert len(web.seats) <= gate.MAX_CONNECTIONS
    monkeypatch.setattr(gate, "READ_S", 0.1)
    assert wait_for(lambda: not web.seats)                        # and then it is
    [c.close() for c in held]


def test_a_request_that_drips_in_is_cut_off(web, monkeypatch):
    monkeypatch.setattr(gate, "READ_S", 1.5)
    c, t0 = dial(web, b"GET /health HTTP/1.1\r\n"), time.time()
    try:
        while time.time() - t0 < 60:
            c.sendall(b"X-A: b\r\n")                             # always something new, never the end
            time.sleep(0.1)
    except OSError:
        pass
    assert time.time() - t0 < 30


def test_an_answer_nobody_reads_is_cut_off(web, monkeypatch):
    monkeypatch.setattr(gate, "WRITE_S", 1.5)
    monkeypatch.setattr(server, "status", lambda: {"ok": True, "x": "y" * 30_000_000})
    c = dial(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n")
    assert wait_for(lambda: web.seats)
    assert wait_for(lambda: not web.seats)
    c.close()


def test_an_answer_may_take_longer_than_a_request(web, monkeypatch):
    """A report on a slow phone line: as long as it is done within WRITE_S, it is not cut short."""
    monkeypatch.setattr(gate, "READ_S", 1.5)
    monkeypatch.setattr(gate, "WRITE_S", 60)
    monkeypatch.setattr(server, "status", lambda: {"ok": True, "x": "y" * 20_000_000})
    c = dial(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n")
    assert wait_for(lambda: any(x[0] == "write" for x in web.seats.values()))
    time.sleep(2.5)                                               # reads nothing for longer than a request may take
    assert len(answer(c)) > 20_000_000


def test_the_one_who_dawdled_longest_makes_room(web, monkeypatch):
    monkeypatch.setattr(gate, "READ_S", 600)
    held = []
    for _ in range(gate.MAX_CONNECTIONS):
        held.append(dial(web, b"GET /health HTTP/1.0\r\n"))
        assert wait_for(lambda: len(web.seats) == len(held))
    new = dial(web, b"GET /health HTTP/1.0\r\n")
    assert answer(held[0]) == b"" and wait_for(lambda: len(web.seats) == gate.MAX_CONNECTIONS)
    for c in held[1:] + [new]:                                    # everyone else is still there
        c.sendall(b"\r\n")
        assert b" 200 " in answer(c).split(b"\r\n")[0]


def test_a_connection_we_have_no_thread_for_leaves_no_seat_taken(web, monkeypatch):
    def none_left(self, *a):
        raise RuntimeError("can't start new thread")
    with monkeypatch.context() as m:
        m.setattr(gate.ThreadingHTTPServer, "process_request", none_left)
        assert [answer(dial(web, HEALTH)) for _ in range(gate.MAX_CONNECTIONS + 5)] == [b""] * (gate.MAX_CONNECTIONS + 5)
        assert not web.seats
    assert b" 200 " in ask(web, HEALTH)


def test_people_being_served_are_never_cut_off_for_a_newcomer(web, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(server, "status", lambda: go.wait(60) and {"ok": True})
    busy = [dial(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n") for _ in range(gate.MAX_CONNECTIONS)]
    assert wait_for(lambda: sum(s[0] == "work" for s in web.seats.values()) == gate.MAX_CONNECTIONS)
    monkeypatch.setattr(gate, "READ_S", 0.2)
    time.sleep(1.5)                                               # longer than a request may take to arrive
    got = ask(web, HEALTH)
    assert got.startswith(b"HTTP/1.0 503") and b"Retry-After" in got and not go.is_set()
    json.loads(got.split(b"\r\n\r\n")[1])
    go.set()
    assert all(b" 200 " in answer(c) for c in busy)


@pytest.mark.parametrize("lines", [b"X: " + b"a" * 200_000, b"\r\n".join(b"H%d: " % i + b"a" * 60_000 for i in range(90))])
def test_huge_headers_are_refused_early(web, lines, capsys):
    c = dial(web)
    try:
        c.sendall(b"GET /health HTTP/1.1\r\n" + lines + b"\r\n\r\n")
    except OSError:
        pass
    assert b" 200 " not in answer(c)
    assert b" 200 " in ask(web, HEALTH) and "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("path", ["/api/check", "/api/square/webhook", "/api/refund", "/api/find"])
@pytest.mark.parametrize("header", ["Content-Length: abc", "Content-Length: -5", "Content-Length: 1e3", "Content-Length: 99999999999",
                                    "Content-Length: 2\r\nContent-Length: 3", "Transfer-Encoding: chunked", "X: y",
                                    "Content-Length: \u0661"])
def test_an_odd_body_length_is_a_plain_400(web, path, header, capsys):
    got = ask(web, f"POST {path} HTTP/1.1\r\nHost: x\r\n{header}\r\n\r\n{{}}".encode())
    assert got.split(b"\r\n")[0].endswith(b"400 Bad Request")
    assert "Traceback" not in capsys.readouterr().err


def test_a_deeply_nested_body_or_a_broken_address_is_a_plain_400(web, capsys):
    deep = b"[" * 4000
    for raw in (b"POST /api/check HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % len(deep) + deep,
                b"GET http://[ HTTP/1.1\r\n\r\n", b"POST http://[ HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}"):
        assert b" 400 " in ask(web, raw).split(b"\r\n")[0]
    assert "Traceback" not in capsys.readouterr().err


# ---------------------------------------------------------------- memory

def test_made_up_visitors_do_not_fill_the_memory(monkeypatch):
    fresh_server()
    monkeypatch.setattr(server, "MAX_KEYS", 1000)
    now = time.time()
    for n in range(5000):
        server.allow("free-ip", "10.0.%d.%d" % divmod(n, 256), now=now)
    assert len(server._hits) <= 1000
    server.allow("paid-session", "KEEP", now=now + 1)
    for n in range(300):
        server.allow("free-ip", "late%d" % n, now=now + 2)
    assert ("paid-session", "KEEP") in server._hits              # the newest stay
    server.allow("find-mail-day", "x", now=now + 3)
    for n in range(1000):
        server.allow("free-ip", "nextday%d" % n, now=now + 4000)
    assert ("find-mail-day", "x") in server._hits                # an hour later the hourly ones went, not the daily one


@pytest.mark.parametrize("sent,counts_as", [
    ("203.0.113.7", "203.0.113.7"), (" 203.0.113.7 , 10.0.0.1", "203.0.113.7"), ("A" * 60000, "127.0.0.1"),
    ("203.0.113.7" + "A" * 60000, "127.0.0.1"), ("", "127.0.0.1"), ("unknown", "127.0.0.1"), ("1.2.3", "127.0.0.1"),
    ("fe80::1%" + "z" * 50000, "127.0.0.1"), ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::"), ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::"),
    ("::ffff:203.0.113.7", "203.0.113.7")])
def test_only_an_ip_address_ever_becomes_a_visitor(monkeypatch, anyone, sent, counts_as):
    class Handler:
        headers, client_address = {PROXY: sent}, ("127.0.0.1", 1)
    assert server.client_ip(Handler) == counts_as
    monkeypatch.setenv("CLIENT_IP_HEADER", PROXY)
    monkeypatch.delenv("TRUST_PROXY")
    assert server.client_ip(Handler) == (counts_as if "," not in sent else "127.0.0.1")


def _ask(header, conn="198.51.100.4"):
    from email.message import Message
    m = Message()
    for h in header if isinstance(header, list) else [header]:
        m.add_header("X-Forwarded-For", h)
    return server.client_ip(type("H", (), {"headers": m, "client_address": (conn, 1)}))


@pytest.mark.parametrize("hops,sent,counts_as", [
    ("1", "203.0.113.7", "203.0.113.7"),
    ("1", "6.6.6.6, 203.0.113.7", "203.0.113.7"), ("1", "6.6.6.6,7.7.7.7,203.0.113.7", "203.0.113.7"),
    ("2", "6.6.6.6, 203.0.113.7, 10.0.0.1", "203.0.113.7"),
    ("1", ["6.6.6.6", "7.7.7.7, 203.0.113.7"], "203.0.113.7"), ("2", ["203.0.113.7", "10.0.0.1"], "203.0.113.7"),
    ("2", "203.0.113.7", "198.51.100.4"), ("1", "6.6.6.6, nonsense", "198.51.100.4"), ("1", "6.6.6.6,", "198.51.100.4"),
    ("1", "6.6.6.6, 2001:db8:1:2:aaaa::1", "2001:db8:1:2::"),
    # not a whole number of 1 or more: exactly as before
    ("", "6.6.6.6, 203.0.113.7", "6.6.6.6"), ("0", "6.6.6.6, 203.0.113.7", "6.6.6.6"), ("-1", "6.6.6.6, 203.0.113.7", "6.6.6.6"),
    ("1.5", "6.6.6.6, 203.0.113.7", "6.6.6.6"), ("one", "6.6.6.6, 203.0.113.7", "6.6.6.6")])
def test_nobody_can_fake_the_entry_our_own_proxy_wrote(monkeypatch, anyone, hops, sent, counts_as):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", hops)
    assert _ask(sent) == counts_as


def test_made_up_addresses_no_longer_dodge_the_free_limit(web, monkeypatch, anyone):
    """One computer, a new made-up address each time, behind one proxy that adds the real one."""
    monkeypatch.setitem(server.LIMITS, "find-ip", (3, 3600))
    ask = lambda n: call(base(web), "/api/find", {"email": "a%d@b.example" % n, "website": "x%d.example" % n},      # noqa: E731
                         headers={PROXY: "9.9.9.%d, 203.0.113.7" % n})[0]
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    assert [ask(n) for n in range(6)][3:] == [429] * 3


def test_the_owner_can_measure_the_proxies(web, monkeypatch, anyone):
    monkeypatch.setenv("ADMIN_TOKEN", "t" * 30)
    path, me = "/api/admin/summary?proxies=1", {"Authorization": "Bearer " + "t" * 30}
    assert call(base(web), path, headers={PROXY: "1.1.1.1"})[0] == 401
    got = call(base(web), path, headers=dict(me, **{PROXY: "203.0.113.7, 10.0.0.1"}))[2]
    assert (got["entries"], got["trusted"]) == (2, 0)
    assert call(base(web), path, headers=me)[2]["entries"] == 0


def test_huge_made_up_addresses_do_not_fill_the_memory(web, monkeypatch, anyone):
    for n in range(20):
        assert call(base(web), "/api/find", {"email": "a@b.example", "website": "x.example"}, headers={PROXY: "%d." % n + "A" * 60000})[0] in (429, 503)
    server.allow("find-pair", "x" * 100000)
    assert all(len(k) <= 100 for _, k in server._hits)
    monkeypatch.setitem(server.LIMITS, "find-pair", (1, 3600))
    assert server.allow("find-pair", "y" * 5000) and not server.allow("find-pair", "y" * 5000) and server.allow("find-pair", "y" * 5001)
    assert server.blocked("find-pair", "y" * 5000) and not server.blocked("find-pair", "never seen")
    assert ("find-pair", "never seen") not in server._hits        # asking doesn't remember


# ---------------------------------------------------------------- order ids and checks

PROXY = "X-Forwarded-For"


def ask_as(web, ip, path, body=None):
    return call(base(web), path, body, headers={PROXY: ip})[0::2]


@pytest.fixture
def anyone(monkeypatch):
    """Behind a proxy whose header a visitor can fake: every request may come from a new address."""
    monkeypatch.setenv("TRUST_PROXY", "1")
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)


def flood(n, one):
    """n threads that keep calling one(thread, count) until the test is over."""
    stop = threading.Event()

    def go(i):
        k = 0
        while not stop.is_set():
            k += 1
            try:
                one(i, k)
            except OSError:
                pass
    ts = [threading.Thread(target=go, args=(i,), daemon=True) for i in range(n)]
    [t.start() for t in ts]
    return lambda: (stop.set(), [t.join(60) for t in ts])


@pytest.mark.parametrize("everyone_from", ["one address", "a new address each time"])
def test_guessing_order_ids_never_locks_a_buyer_out(web, sq, monkeypatch, anyone, everyone_from):     # noqa: F811
    """A buyer we have never met (the server restarted) opens the link from their email, while someone tries
    made-up order ids as fast as they can."""
    monkeypatch.setattr(gate, "MAX_CONNECTIONS", 150)
    monkeypatch.setattr(server, "GUESS_SLOT_S", 0.05)
    monkeypatch.setitem(server.LIMITS, "order-ip", (10 ** 6, 3600))
    if everyone_from == "one address":
        done = flood(30, lambda i, k: ask_as(web, "6.6.6.6", "/api/refund", {"order_id": oid("G%dX%d" % (i, k))}))
    else:
        done = flood(12, lambda i, k: ask_as(web, "9.%d.%d.%d" % (i, k // 250, k % 250), "/api/dashboard?order_id=" + oid("G%dX%d" % (i, k))))
    try:
        assert wait_for(lambda: server._rooms.get("strangers", 0) >= server.PER_VISITOR)
        for n in range(3):
            o = oid("REAL%d" % n)
            sq.add(o, SITE)
            assert ask_as(web, "1.2.3.%d" % n, "/api/report?order_id=" + o)[0] == 200
            assert ask_as(web, "1.2.3.%d" % n, "/api/dashboard?order_id=" + o)[0] == 200
    finally:
        done()


def test_someone_who_paid_never_waits_behind_strangers(web, sq, monkeypatch):                # noqa: F811
    monkeypatch.setattr(server, "GUESS_WAIT_S", 0.1)
    old, new = oid("PAIDLONGAGO"), oid("PAIDNOW")
    sq.add(old, SITE, created=time.time() - 9 * 86400, delivered=True)
    sq.add(new, SITE)
    holding = [server._guess_slots.acquire(blocking=False) for _ in range(10)].count(True)
    try:
        t0 = time.time()
        assert call(base(web), "/api/report?order_id=" + old)[0] == 503 and time.time() - t0 < 30    # it waits, but not for ever
        server.sweep()                                            # the first thing a new server does
        assert call(base(web), "/api/report?order_id=" + old)[0] == 200
        monkeypatch.setattr(pay, "verify_webhook", lambda raw, sig: True)
        notice = {"type": "payment.updated", "data": {"object": {"payment": {"order_id": new, "status": "COMPLETED"}}}}
        with server._lock:
            server._orders_paid.pop(new)                          # paid after the sweep: Square's own notice tells us
        assert call(base(web), "/api/square/webhook", notice)[0] == 200
        assert call(base(web), "/api/report?order_id=" + new)[0] == 200
    finally:
        [server._guess_slots.release() for _ in range(holding)]


def test_strangers_are_refused_when_their_room_is_full_and_never_pile_up(web, sq, monkeypatch, anyone):   # noqa: F811
    monkeypatch.setattr(gate, "MAX_CONNECTIONS", 150)
    monkeypatch.setattr(server, "GUESS_WAIT_S", 60)               # those who wait keep waiting until we let them go
    go, asked = threading.Event(), []
    monkeypatch.setattr(pay, "get_paid_order", lambda o: asked.append(o) or go.wait(60) or {}["x"])
    got = []
    ts = [threading.Thread(target=lambda n=n: got.append(ask_as(web, "7.7.7.%d" % n, "/api/report?order_id=" + oid("PILE%d" % n))[0]),
                           daemon=True) for n in range(60)]
    [t.start() for t in ts]
    try:
        assert wait_for(lambda: len(got) == 60 - server.STRANGERS_AT_ONCE) and set(got) == {503}
        assert len(asked) == 3                                    # that is all Square gets to see at once
    finally:
        monkeypatch.setattr(pay, "get_paid_order", lambda o: (_ for _ in ()).throw(pay.NotOurs("no")))
        go.set()
        [t.join(60) for t in ts]
    assert wait_for(lambda: not server._rooms)


def test_the_attackers_own_unpaid_orders_do_not_hold_every_seat(web, sq, site, monkeypatch, anyone):      # noqa: F811
    """Checkouts nobody paid are orders we have met. Asking about them costs Square a request each."""
    monkeypatch.setattr(gate, "MAX_CONNECTIONS", 60)
    monkeypatch.setattr(server, "UNPAID_AT_ONCE", 8)
    paid = oid("PAYER")
    sq.add(paid, SITE)
    assert ask_as(web, "1.2.3.4", "/api/report?order_id=" + paid)[0] == 200
    own = [ask_as(web, "6.6.6.%d" % n, "/api/checkout", {"url": "bobs-roofing.example"})[1]["order_id"] for n in range(4)]
    go, asked, got = threading.Event(), [], []
    real = pay.get_paid_order
    monkeypatch.setattr(pay, "get_paid_order", lambda o, **k: (asked.append(o), go.wait(60) if o in own else None, real(o, **k))[2])
    ways = ("/api/dashboard?order_id=%s", "/api/report?order_id=%s", "/api/cancel", "/api/refund")

    def one(n):
        o, way = own[0] if n < 40 else own[n % 4], ways[n % 4]
        got.append(ask_as(web, "9.9.%d.%d" % (n, n), way % o if "%" in way else way, None if "%" in way else {"order_id": o})[0])
    ts = [threading.Thread(target=one, args=(n,), daemon=True) for n in range(70)]
    [t.start() for t in ts[:40]]
    try:
        assert wait_for(lambda: len(got) == 40 - server.MAX_TABS) and set(got) == {503}     # one order: a few at a time, whatever the page
        [t.start() for t in ts[40:]]
        assert wait_for(lambda: len(got) == 70 - 8) and set(got) == {503} and len(asked) == 8
        assert ask_as(web, "1.2.3.4", "/api/report?order_id=" + paid)[0] == 200
        assert ask_as(web, "1.2.3.4", "/api/dashboard?order_id=" + paid)[0] == 200
    finally:
        go.set()
        [t.join(60) for t in ts]
    assert wait_for(lambda: not server._rooms)


def test_seats_are_left_for_people_who_paid():
    others = (server.UNPAID_AT_ONCE + server.STRANGERS_AT_ONCE + server.CHECKOUTS_AT_ONCE + server.PLANS_AT_ONCE
              + server.MAX_WAITING["free"] + 2)
    assert others <= gate.MAX_CONNECTIONS * 0.6


def test_one_order_cannot_be_asked_about_for_ever(web, sq, site, monkeypatch):               # noqa: F811
    monkeypatch.setitem(server.LIMITS, "order", (5, 3600))
    o = oid("LOOPED")
    sq.add(o, SITE)
    codes = [call(base(web), "/api/dashboard?order_id=" + o)[0] for _ in range(7)]
    assert codes == [200] * 6 + [429]                             # (the very first one only found out that it's paid)
    server._hits.clear()
    assert call(base(web), "/api/report?order_id=" + o)[0] == 200
    assert {call(base(web), "/api/report?order_id=" + o)[0] for _ in range(20)} == {200}     # an open report costs Square nothing


# ---------------------------------------------------------------- the checkout

def test_nobody_can_close_the_checkout_for_long(web, sq, monkeypatch, anyone):               # noqa: F811
    told = []
    monkeypatch.setattr(server, "tell_owner", lambda what, *a, **k: told.append(what))
    for n in range(200):                                          # mistakes cost nothing, whoever makes them
        assert ask_as(web, "7.7.7.%d" % (n // 2), "/api/checkout", {"url": ("", "http://", "nope")[n % 3]})[0] == 400
    assert not told and ask_as(web, "1.2.3.4", "/api/checkout", {"url": "bobs-roofing.example"})[0] == 200
    codes = [ask_as(web, "8.8.%d.8" % n, "/api/checkout", {"url": "x%d.example" % n})[0] for n in range(40)]
    most = server.LIMITS["checkout-all"][0]
    assert codes == [200] * (most - 1) + [503] * (41 - most)      # every one of these is a real request to Square
    assert set(told) == {"someone may be flooding your checkout"}
    assert server.LIMITS["checkout-all"][1] <= 60                 # a minute later the shop is open again
    now = time.time()
    monkeypatch.setattr(server.time, "time", lambda: now + 61)
    assert ask_as(web, "1.2.3.4", "/api/checkout", {"url": "bobs-roofing.example"})[0] == 200


def test_a_slow_square_does_not_let_checkouts_take_every_seat(web, sq, monkeypatch, anyone):              # noqa: F811
    monkeypatch.setattr(gate, "MAX_CONNECTIONS", 60)
    go, got = threading.Event(), []
    real = pay.create_checkout
    monkeypatch.setattr(pay, "create_checkout", lambda *a, **k: go.wait(60) and real(*a, **k))
    ts = [threading.Thread(target=lambda n=n: got.append(ask_as(web, "5.5.5.%d" % n, "/api/checkout", {"url": "bobs-roofing.example"})[0]),
                           daemon=True) for n in range(30)]
    [t.start() for t in ts]
    assert wait_for(lambda: len(got) == 30 - server.CHECKOUTS_AT_ONCE) and set(got) == {503}
    go.set()
    [t.join(60) for t in ts]
    assert got.count(200) == server.CHECKOUTS_AT_ONCE


def test_a_mistyped_address_costs_the_visitor_no_free_check(web, monkeypatch):
    assert [call(base(web), "/api/check", {"url": "not an address"})[0] for _ in range(8)] == [400] * 8
    assert call(base(web), "/api/check", {"url": "fine.example"})[0] == 200


@pytest.mark.parametrize("text", ["[" * 40000, '{"a":' * 9000, '["\\"]", ' * 9000])
def test_deeply_nested_text_never_ends_the_process(text):
    """On Python 3.12 and 3.13 it did, in a thread with a small stack: a crash, not an error that can be caught."""
    code = ("import sys, threading; sys.path[:0] = %r; import gate, f1_read\n"
            "threading.stack_size(512 * 1024); got = []\n"
            "def go():\n for f in (gate.read_json, f1_read.read_json):\n  try: f(%r)\n  except ValueError: got.append(1)\n"
            "t = threading.Thread(target=go); t.start(); t.join(); print(len(got))") % (
                [os.path.dirname(server.__file__), os.path.join(server.REPO if hasattr(server, "REPO") else os.path.abspath(
                    os.path.join(os.path.dirname(server.__file__), "..", "..")), "f1-audit-product", "tools")], text)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert (r.returncode, r.stdout.strip()) == (0, "2"), r.stderr[-500:]


def test_looking_for_depth_takes_one_pass():
    t = time.process_time()
    for text in ('\\"' * 50000, '"' + '\\"' * 50000, '"\\' * 50000, '"' * 99999):
        with pytest.raises(ValueError):
            gate.read_json(text)
    assert time.process_time() - t < 3


def test_brackets_inside_words_and_ordinary_depth_are_fine():
    assert gate.read_json(json.dumps({"a": "[" * 500, "b": [[[1]]]})) == {"a": "[" * 500, "b": [[[1]]]}
    assert gate.read_json("[" * 100 + "]" * 100) and pytest.raises(ValueError, gate.read_json, "[" * 101 + "]" * 101)


def test_one_made_up_id_is_looked_up_once(web, monkeypatch):
    asked = []
    real = pay._request
    monkeypatch.setattr(pay, "_request", lambda m, p, b=None: asked.append(p) or real(m, p, b))
    assert [call(base(web), "/api/report?order_id=" + oid("SAMEONE"))[0] for _ in range(6)] == [402] * 6
    assert len(asked) == 1


def test_a_pile_of_free_checks_leaves_room_for_everyone_else(sq, small, monkeypatch):         # noqa: F811
    monkeypatch.setitem(server.LIMITS, "free-ip", (1000, 3600))
    monkeypatch.setattr(gate, "MAX_CONNECTIONS", 60)
    go = threading.Event()
    monkeypatch.setattr(server, "_run_runner", lambda mode, url: go.wait(60) and {"ok": False, "error": "x"})
    srv = gate.Gate(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    got = []

    def one(n):
        got.append(call(base(srv), "/api/check", {"url": "s%d.example" % n})[0])
    ts = [threading.Thread(target=one, args=(n,), daemon=True) for n in range(40)]
    [t.start() for t in ts]
    try:
        assert wait_for(lambda: len(got) == 40 - 1 - server.MAX_WAITING["free"])             # one runs, 8 wait, the rest know at once
        assert set(got) == {503} and call(base(srv), "/health")[0] == 200
    finally:
        go.set()
        [t.join(60) for t in ts]
        srv.shutdown()
        srv.server_close()
    assert server._waiting_for == {"free": 0, "paid": 0}


def test_many_tabs_of_one_report_do_not_take_every_seat(web, sq, site):                      # noqa: F811
    o = oid("TABS")
    sq.add(o, SITE)
    site.go.clear()
    got = []
    ts = [threading.Thread(target=lambda: got.append(call(base(web), "/api/report?order_id=" + o)[0]), daemon=True) for _ in range(15)]
    [t.start() for t in ts]
    assert wait_for(lambda: len(got) >= 15 - server.MAX_TABS - 1) and set(got) == {503}
    site.go.set()
    [t.join(60) for t in ts]
    assert got.count(200) >= 1 and len(site.runs) == 1


def test_only_one_request_waits_for_the_first_deep_health(web, monkeypatch):
    """Right after a start there is no last answer yet, and finding out can take minutes."""
    go, runs = threading.Event(), []
    monkeypatch.setattr(server, "PARTS", {"payments": lambda: runs.append(1) or go.wait(60)})
    monkeypatch.setattr(server, "_last_status", None)
    server._status.clear()
    first = dial(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n")
    assert wait_for(lambda: runs)
    t0 = time.time()
    for _ in range(gate.MAX_CONNECTIONS + 5):
        assert b" 503 " in ask(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n").split(b"\r\n")[0]
    assert time.time() - t0 < 50 and len(runs) == 1
    go.set()
    assert b" 200 " in answer(first).split(b"\r\n")[0]


def test_asking_for_the_deep_health_often_does_not_pile_up(web, monkeypatch):
    go, runs = threading.Event(), []
    monkeypatch.setattr(server, "PARTS", {"payments": lambda: runs.append(1) or go.wait(60)})
    server._status.clear()
    first = dial(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n")
    assert wait_for(lambda: runs)
    server._status["payments"] = {"ok": True, "at": 0}
    monkeypatch.setattr(server, "_last_status", {"ok": True, "parts": {"payments": True}})
    t0 = time.time()
    assert b" 200 " in ask(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n") and time.time() - t0 < 50 and len(runs) == 1
    go.set()
    answer(first)
    assert urllib.parse and Site
