"""One computer can't freeze the server, fill its memory or lock paying buyers out.
The real server class and handler on loopback; no network."""
import json
import os
import socket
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
    monkeypatch.setattr(gate, "MAX_CONNECTIONS", 20)
    monkeypatch.setattr(gate, "READ_S", 1.5)
    monkeypatch.setattr(gate, "WRITE_S", 1.5)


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
def test_idle_connections_never_keep_a_visitor_out(web, opening):
    held = [dial(web, opening) for _ in range(100)]
    for _ in range(5):
        t0 = time.time()
        assert b" 200 " in ask(web, HEALTH).split(b"\r\n")[0] and time.time() - t0 < 1
    assert len(web.seats) <= gate.MAX_CONNECTIONS
    assert wait_for(lambda: not web.seats, 5)                     # and their time runs out
    [c.close() for c in held]


def test_a_request_that_drips_in_is_cut_off(web):
    c, t0 = dial(web, b"GET /health HTTP/1.1\r\n"), time.time()
    try:
        while time.time() - t0 < 8:
            c.sendall(b"X-A: b\r\n")                             # always something new, never the end
            time.sleep(0.1)
    except OSError:
        pass
    assert time.time() - t0 < 4


def test_an_answer_nobody_reads_is_cut_off(web, monkeypatch):
    monkeypatch.setattr(server, "status", lambda: {"ok": True, "x": "y" * 30_000_000})
    c = dial(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n")
    assert wait_for(lambda: web.seats)
    assert wait_for(lambda: not web.seats, 8)
    c.close()


def test_people_being_served_are_never_cut_off_for_a_newcomer(web, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(server, "status", lambda: go.wait(20) and {"ok": True})
    busy = [dial(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n") for _ in range(gate.MAX_CONNECTIONS)]
    assert wait_for(lambda: sum(s[0] == "work" for s in web.seats.values()) == gate.MAX_CONNECTIONS)
    time.sleep(2)                                                 # longer than a request may take to arrive
    t0, got = time.time(), ask(web, HEALTH)
    assert got.startswith(b"HTTP/1.0 503") and b"Retry-After" in got and time.time() - t0 < 1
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


# ---------------------------------------------------------------- order ids and checks

def test_guessing_order_ids_never_locks_a_buyer_out(web, sq, monkeypatch):                   # noqa: F811
    monkeypatch.setitem(server.LIMITS, "guess-all", (10, 60))
    monkeypatch.setitem(server.LIMITS, "paid-ip", (10000, 3600))
    monkeypatch.setitem(server.LIMITS, "dash-ip", (10000, 3600))
    code, _, body = call(base(web), "/api/checkout", {"url": "bobs-roofing.example"})
    assert code == 200
    sq.pay(body["order_id"])
    asked = []
    real = pay._request
    monkeypatch.setattr(pay, "_request", lambda m, p, b=None: asked.append(p) or real(m, p, b))
    codes = [call(base(web), "/api/%s?order_id=%s" % (("report", "dashboard")[n % 2], oid("GUESS%d" % n)))[0] for n in range(40)]
    assert codes == [402] * 10 + [503] * 30 and len(asked) == 10
    assert call(base(web), "/api/refund", {"order_id": oid("GUESSX")})[0] == 503 and len(asked) == 10
    assert call(base(web), "/api/report?order_id=" + body["order_id"])[0] == 200             # straight from the checkout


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
    monkeypatch.setattr(server, "_run_runner", lambda mode, url: go.wait(20) and {"ok": False, "error": "x"})
    srv = gate.Gate(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    got = []

    def one(n):
        got.append(call(base(srv), "/api/check", {"url": "s%d.example" % n})[0])
    ts = [threading.Thread(target=one, args=(n,), daemon=True) for n in range(40)]
    [t.start() for t in ts]
    try:
        assert wait_for(lambda: len(got) == 40 - 1 - server.MAX_WAITING["free"], 8)          # one runs, 8 wait, the rest know at once
        assert set(got) == {503} and call(base(srv), "/health")[0] == 200
    finally:
        go.set()
        [t.join(20) for t in ts]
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
    assert wait_for(lambda: len(got) >= 15 - server.MAX_TABS - 1, 8) and set(got) == {503}
    site.go.set()
    [t.join(20) for t in ts]
    assert got.count(200) >= 1 and len(site.runs) == 1


def test_asking_for_the_deep_health_often_does_not_pile_up(web, monkeypatch):
    go, runs = threading.Event(), []
    monkeypatch.setattr(server, "PARTS", {"payments": lambda: runs.append(1) or go.wait(10)})
    server._status.clear()
    first = dial(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n")
    assert wait_for(lambda: runs)
    server._status["payments"] = {"ok": True, "at": 0}
    monkeypatch.setattr(server, "_last_status", {"ok": True, "parts": {"payments": True}})
    t0 = time.time()
    assert b" 200 " in ask(web, b"GET /health?deep=1 HTTP/1.0\r\n\r\n") and time.time() - t0 < 1 and len(runs) == 1
    go.set()
    answer(first)
    assert urllib.parse and Site
