"""Small test websites with known right answers, and a way to run the real checkup on them.

Everything stays on 127.0.0.1. `Site` serves a dict of pages; `check` runs selfserve/api/runner.py
in its own process, exactly as the server does, and `Result` says what became of each check:
"flag" (a finding), "pass", or "unknown" (couldn't check / not counted)."""
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNNER = os.path.join(ROOT, "selfserve", "api", "runner.py")
HTML = "text/html; charset=utf-8"


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def _go(self, body):
        srv, path = self.server, self.path
        srv.seen.append((self.command, path))
        v = srv.pages.get((self.command, path), srv.pages.get(path, srv.pages.get("*")))
        if callable(v):
            return v(self)
        if v is None:
            v = (404, {}, "<html><title>Not here</title><body>no</body></html>")
        if isinstance(v, (str, bytes)):
            v = (200, {}, v)
        status, headers, data = v
        data = data.encode("utf-8") if isinstance(data, str) else data
        headers = {"Content-Type": HTML, "Content-Length": str(len(data)), **srv.headers, **headers}
        self.send_response(status)
        for k, x in headers.items():
            if x is not None:
                self.send_header(k, x)
        self.end_headers()
        if body:
            try:
                self.wfile.write(data)
            except OSError:
                pass

    def do_GET(self):
        self._go(True)

    def do_HEAD(self):
        self._go(False)


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def handle_error(self, *a):
        pass


SAFE_HEADERS = {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'self'", "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "strict-origin"}


class Site:
    def __init__(self, pages, headers=None):
        self.srv = _Server(("127.0.0.1", 0), _Handler)
        self.srv.pages, self.srv.seen, self.srv.headers = pages, [], dict(SAFE_HEADERS if headers is None else headers)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, args=(0.02,), daemon=True).start()

    @property
    def seen(self):
        return self.srv.seen

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Result:
    def __init__(self, raw, secs=0.0, rss_mb=0.0, seen=()):
        self.raw, self.secs, self.rss_mb, self.seen = raw, secs, rss_mb, list(seen)
        self.report = raw.get("report") or {}
        self.md = raw.get("markdown") or ""

    @property
    def flags(self):
        return {f["id"]: f for f in self.report.get("findings", []) + [x for s in self.report.get("sections", []) for x in s["findings"]]}

    def state(self, cid):
        if cid in self.flags:
            return "flag"
        if any(p["id"] == cid for p in self.report.get("passed", [])):
            return "pass"
        return "unknown" if any(n["id"] == cid for n in self.report.get("not_measured", [])) else "missing"

    def words(self, cid):
        for f in self.flags.values():
            if f["id"] == cid:
                return f"{f['title']} | {f['measured']} | {f['fix']}"
        for p in self.report.get("passed", []):
            if p["id"] == cid:
                return p["measured"]
        return next((n["reason"] for n in self.report.get("not_measured", []) if n["id"] == cid), "")


def _watch_memory(pid, peak):
    """The most memory (MB) the runner itself has used. Not wait4's ru_maxrss: Linux starts that count at the size of the
    process that launched it, so under pytest it says how big pytest had grown (that was the 307-434 MB seen in CI)."""
    while True:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                started = RUNNER.encode() in f.read()                      # not yet: still a copy of this process
            with open(f"/proc/{pid}/status") as f:
                m = re.search(r"VmHWM:\s+(\d+)", f.read())
        except OSError:
            return
        if started and m is None:
            return                                                         # ended
        if started:
            peak[0] = max(peak[0], int(m.group(1)) / 1024)
        time.sleep(0.01)


def check(site, mode="full", path="/", env=None, timeout=200):
    e = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8", "SELFSERVE_TEST_ALLOW_LOOPBACK": "1", **(env or {})}
    t = time.time()
    p = subprocess.Popen([sys.executable, "-I", RUNNER, mode, (site.base if isinstance(site, Site) else site) + path], env=e,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    timer = threading.Timer(timeout, p.kill)
    timer.start()
    peak = [0.0]
    threading.Thread(target=_watch_memory, args=(p.pid, peak), daemon=True).start()
    out, err = p.communicate()
    timer.cancel()
    assert p.returncode == 0 and out.strip(), err[-2000:]
    return Result(json.loads(out.strip().splitlines()[-1]), time.time() - t, peak[0],
                  site.seen if isinstance(site, Site) else ())


def run_timeouts():
    """RUN_TIMEOUT as server.py has it: the server kills a run that takes longer."""
    src = open(os.path.join(ROOT, "selfserve", "api", "server.py"), encoding="utf-8").read()
    return json.loads(re.search(r"^RUN_TIMEOUT = (\{.*?\})", src, re.M).group(1))


TXT = {"Content-Type": "text/plain"}
XML = {"Content-Type": "application/xml"}
WEBP = (200, {"Content-Type": "image/webp"}, b"x" * 40_000)
SITEMAP = (200, XML, '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>/</loc></url></urlset>')
ROBOTS = (200, TXT, "User-agent: *\nDisallow: /wp-admin/\n")


def page(title, desc, body, head="", lang="en"):
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>{title}</title>'
            f'<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="description" content="{desc}">{head}</head>'
            f"<body>{body}</body></html>")


def hang(seconds=60):
    """An address that accepts the connection and then never answers."""
    def go(h):
        time.sleep(seconds)
    return go
