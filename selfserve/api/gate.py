"""gate.py - the server's front door: idle, slow and oversized connections can't take it over
(stdlib only).

Python's own server gives every connection a thread for as long as the other side likes. Here:
  * at most MAX_CONNECTIONS at once. When all are taken, the oldest one that is still sending us
    its request makes room (that is what a flood of idle connections looks like); when everyone is
    really being served, the newcomer gets a quick 503
  * a request has to be complete within READ_S, however slowly it drips in, and an answer has to be
    taken within WRITE_S
  * a request, headers included, is at most MAX_REQUEST bytes
A connection is only watched, never the work behind it: building a report may take minutes.
"""
import json
import re
import socket
import sys
import threading
import time
from http.server import ThreadingHTTPServer

MAX_CONNECTIONS = 150
READ_S = 10
WRITE_S = 60
MAX_REQUEST = 100 * 1024
BUSY = (b"HTTP/1.0 503 Service Unavailable\r\nContent-Type: application/json\r\nRetry-After: 10\r\n"
        b"Connection: close\r\n\r\n" + b'{"ok": false, "error": "We are very busy just now. Try again in a minute."}')


MAX_DEPTH = 100
_STRINGS = re.compile(r'"(?:[^"\\]|\\.)*"?', re.S)      # (an unclosed one runs to the end: always one pass)


def read_json(text, **kw):
    """json.loads for text a stranger wrote. Python's reader calls itself once for every "[" inside a "[": enough of them
    can end the whole process, not just raise an error, where a thread has a small stack. Too deep: ValueError."""
    depth = 0
    for m in re.finditer(r"[\[{\]}]", _STRINGS.sub("", text)):
        depth += 1 if m.group() in "[{" else -1
        if depth > MAX_DEPTH:
            raise ValueError("nested too deeply")
    return json.loads(text, **kw)


class TooBig(Exception):
    pass


class _Capped:
    """The request stream, up to MAX_REQUEST bytes in all."""

    def __init__(self, f, limit):
        self.f, self.left = f, limit

    def _took(self, data):
        self.left -= len(data)
        if self.left < 0:
            raise TooBig()
        return data

    def readline(self, n=-1):
        return self._took(self.f.readline(min(self.left + 1, n) if n >= 0 else self.left + 1))

    def read(self, n=-1):
        return self._took(self.f.read(min(self.left + 1, n) if n >= 0 else self.left + 1))

    def __getattr__(self, name):
        return getattr(self.f, name)


class Gate(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, *a, **k):
        self.seats = {}                    # socket -> [phase, since]; phase: "read", "work" or "write"
        self.seats_lock = threading.Lock()
        self.turned_away = 0
        self._stop = threading.Event()
        super().__init__(*a, **k)
        threading.Thread(target=self._watch, daemon=True, name="apex-gate").start()

    # ---- a connection's life
    def process_request(self, request, client_address):
        if not self._sit(request):
            self.turned_away += 1
            try:
                request.settimeout(1)
                request.sendall(BUSY)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except RuntimeError:                   # no more threads just now
            self._leave(request)
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._leave(request)

    def handle_error(self, request, client_address):
        e = sys.exc_info()[0]
        if e is not None and not issubclass(e, (OSError, TooBig, ValueError)):
            sys.stderr.write(f"request failed: {e.__name__}\n")        # never the request itself

    def _sit(self, request):
        with self.seats_lock:
            if len(self.seats) >= MAX_CONNECTIONS:
                reading = [(s[1], r) for r, s in self.seats.items() if s[0] == "read"]
                if not reading:
                    return False
                oldest = min(reading, key=lambda x: x[0])[1]
                del self.seats[oldest]
                _cut(oldest)
            self.seats[request] = ["read", time.monotonic()]
            return True

    def _leave(self, request):
        with self.seats_lock:
            self.seats.pop(request, None)

    def phase(self, request, name):
        with self.seats_lock:
            seat = self.seats.get(request)
            if seat:
                seat[:] = [name, time.monotonic()]

    def _watch(self):
        while not self._stop.wait(0.5):
            now = time.monotonic()
            with self.seats_lock:
                late = [r for r, (p, t) in self.seats.items() if p == "read" and now - t > READ_S]
                for r in late:
                    _cut(r)

    def server_close(self):
        self._stop.set()
        super().server_close()


def _cut(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)        # wakes the thread that reads or writes it
    except OSError:
        pass


class Guarded:
    """Mix into the request handler, before BaseHTTPRequestHandler."""

    def setup(self):
        self.timeout = READ_S
        super().setup()
        self.rfile = _Capped(self.rfile, MAX_REQUEST)

    def _phase(self, name):
        if name == "write":
            self.connection.settimeout(WRITE_S)       # for the whole answer, however slowly it is taken
        f = getattr(self.server, "phase", None)
        if f:
            f(self.connection, name)

    def body_length(self):
        """The Content-Length as a number, 0 without a body, or None when it makes no sense."""
        raw = self.headers.get_all("Content-Length") or []
        if self.headers.get("Transfer-Encoding") or len(set(raw)) > 1:
            return None
        if not raw:
            return 0
        n = raw[0].strip()
        return int(n) if n.isascii() and n.isdigit() and len(n) <= 9 else None

    def read_body(self, limit):
        """The body, or None when it is missing, too long, cut short or oddly described."""
        n = self.body_length()
        if not n or n > limit:
            return None
        try:
            data = self.rfile.read(n)
        except (OSError, TooBig):
            return None
        return data if len(data) == n else None
