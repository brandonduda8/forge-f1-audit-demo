"""A small pretend internet for the checkup: real domain names, real HTTPS (own test CA), DNS answers, robots, redirects.

Everything is on 127.0.0.1. `World(hosts, txt=...)` serves {host: {path: page}}; `World.check(mode, address)` runs
selfserve/api/runner.py in its own process with name lookups pointed at the World, exactly as the server runs it.
Run as a script it is that process: small_internet.py <mode> <url> <json>. Making certificates needs the
`cryptography` package; tests that use a World skip themselves without it (needs_certificates)."""
import datetime
import http.server
import ipaddress
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.environ.get("REVIEW_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = "text/html; charset=utf-8"
GOOD_HEADERS = {"Strict-Transport-Security": "max-age=31536000", "Content-Security-Policy": "frame-ancestors 'self'",
                "X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN", "Referrer-Policy": "strict-origin-when-cross-origin"}
GOOD_TXT = {"v": "v=spf1 include:_spf.google.com ~all", "d": "v=DMARC1; p=quarantine; rua=mailto:dmarc@reports.example"}


def child(mode, url, conf):
    import socket
    api = os.path.join(ROOT, "selfserve", "api")
    sys.path[:0] = [api, os.path.join(ROOT, "f1-audit-product", "tools"), os.path.join(ROOT, "audit-demo")]
    ports, lookups = conf["ports"], conf["lookups"]
    asked = []

    def getaddrinfo(host, port=0, *a, **k):
        host = str(host).lower().rstrip(".")
        asked.append(host)
        if host == "example.com" and host not in lookups:
            return [(2, 1, 6, "", ("127.0.0.1", 9))]
        try:
            ipaddress.ip_address(host)
            return real(host, port, *a, **k)
        except ValueError:
            pass
        want = lookups.get(host)
        if want is None:
            raise socket.gaierror(-2, "Name or service not known")
        if isinstance(want, list):                   # DNS that changes its answer
            want = want[min(sum(1 for x in asked if x == host), len(want)) - 1]
        if want == "http only" and int(port or 0) == 443:
            return [(2, 1, 6, "", ("127.0.0.1", 9))]
        if want in ("world", "http only"):
            return [(2, 1, 6, "", ("127.0.0.1", ports["https"] if int(port or 0) == 443 else ports["http"]))]
        fam = 10 if ":" in want else 2
        return [(fam, 1, 6, "", (want, port or 0) if fam == 2 else (want, port or 0, 0, 0))]
    real, socket.getaddrinfo = socket.getaddrinfo, getaddrinfo
    os.environ["SSL_CERT_FILE"] = conf["ca"]
    import requests.adapters
    import requests.utils
    requests.utils.DEFAULT_CA_BUNDLE_PATH = requests.adapters.DEFAULT_CA_BUNDLE_PATH = conf["ca"]
    import runner
    import f1_trust
    txt = conf["txt"]

    def lookup(name, deadline=None, **_k):
        v = txt.get(name.lower())
        if v == "error":
            return "error", []
        return ("ok", v) if v else ("nxdomain", [])
    f1_trust.TXT_LOOKUP = lookup
    res = runner.run(mode, url)
    res["_mb"] = int(re.search(r"VmHWM:\s+(\d+)", open("/proc/self/status").read()).group(1)) / 1024
    print(json.dumps(res))


# ---------------------------------------------------------------- certificates

_CA, _CA_LOCK = {}, threading.RLock()


def _ca():
    with _CA_LOCK:
        return _CA if _CA else _new_ca()


def _new_ca():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    d = tempfile.mkdtemp(prefix="world-ca-")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Pretend Internet CA")])
    now = datetime.datetime.now(datetime.timezone.utc)
    crt = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
           .not_valid_before(now - datetime.timedelta(days=900)).not_valid_after(now + datetime.timedelta(days=900))
           .add_extension(x509.BasicConstraints(True, None), True)
           .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
           .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), True).sign(key, hashes.SHA256()))
    from cryptography.hazmat.primitives.serialization import Encoding
    p = os.path.join(d, "ca.pem")
    with open(p, "wb") as f:
        f.write(crt.public_bytes(Encoding.PEM))
    _CA.update(dir=d, key=key, name=name, crt=crt, path=p, n=1)
    return _CA


def make_cert(names, issued=30, left=60, signed=True):
    """A server certificate context: issued so many days ago, with so many days left."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
    from cryptography.x509.oid import NameOID
    ca = _ca()
    with _CA_LOCK:
        ca["n"] += 1
        n = ca["n"]
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    sub = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0][:60])])
    b = (x509.CertificateBuilder().subject_name(sub).issuer_name(ca["name"] if signed else sub).public_key(key.public_key())
         .serial_number(n).not_valid_before(now - datetime.timedelta(days=issued)).not_valid_after(now + datetime.timedelta(days=left, hours=2))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False)
         .add_extension(x509.BasicConstraints(False, None), True))
    if signed:
        b = b.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca["key"].public_key()), False)
    crt = b.sign(ca["key"] if signed else key, hashes.SHA256())
    p = os.path.join(ca["dir"], f"{n}.pem")
    with open(p, "wb") as f:
        f.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()) + crt.public_bytes(Encoding.PEM))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(p)
    return ctx


# ---------------------------------------------------------------- servers

class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _go(self, body):
        w = self.server.world
        self.close_connection = True
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        scheme = self.server.scheme
        w.seen.append((self.command, f"{scheme}://{host}{self.path}"))
        site = w.hosts.get(host)
        if site is None:
            return self._send(404, {}, b"no such site here", body)
        if scheme == "http" and host not in w.plain:
            return self._send(301, {"Location": f"https://{host}{self.path}"}, b"", body)
        if isinstance(site, str):                    # another name of the same site
            return self._send(301, {"Location": f"{scheme}://{site}{self.path}"}, b"", body)
        v = site.get((self.command, self.path), site.get(self.path, site.get("*")))
        if callable(v):
            v = v(self)
            if v is None:
                return None
        if v is None:
            v = (404, {}, "<!doctype html><html lang=en><head><title>Page not found</title></head><body><h1>Page not found</h1></body></html>")
        if isinstance(v, (str, bytes)):
            v = (200, {}, v)
        self._send(v[0], v[1], v[2], body)

    def _send(self, st, h, data, body):
        data = data.encode("utf-8") if isinstance(data, str) else data
        hd = {"Content-Type": HTML, "Content-Length": str(len(data)), **self.server.world.headers, **h}
        self.send_response(st)
        for k, x in hd.items():
            if x is not None:
                self.send_header(k, x)
        self.send_header("Connection", "close")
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
    request_queue_size = 128

    def handle_error(self, *a):
        pass

    def finish_request(self, request, client_address):
        if self.scheme == "https":
            request = self.world.wrap(request)
        super().finish_request(request, client_address)


class World:
    """hosts: {name: {path: str | bytes | (status, headers, body) | callable}, "other-name": "main-name" (a redirect)}."""

    def __init__(self, hosts, txt=None, headers=None, plain=(), certs=None, lookups=None):
        self.hosts, self.plain, self.seen = hosts, set(plain), []
        self.headers = dict(GOOD_HEADERS if headers is None else headers)
        self.certs = certs or {}
        self.lookups = {h: "world" for h in hosts}
        self.lookups.update(lookups or {})
        self.txt = {}
        for h in hosts:
            org = h[4:] if h.startswith("www.") else h
            self.txt.setdefault(org, [GOOD_TXT["v"]])
            self.txt.setdefault("_dmarc." + org, [GOOD_TXT["d"]])
        self.txt.update(txt or {})
        self.txt = {k: v for k, v in self.txt.items() if v is not None}
        good = make_cert([h for h in hosts] or ["x.example"])
        self.servers = {}
        self._ctx = good
        for h, c in self.certs.items():
            c.sni_callback = None
        good.sni_callback = lambda s, name, _c: setattr(s, "context", self.certs[name]) if name in self.certs else None
        for scheme in ("http", "https"):
            srv = _Server(("127.0.0.1", 0), _Handler)
            srv.world, srv.scheme = self, scheme
            threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
            self.servers[scheme] = srv

    def wrap(self, sock):
        sock.settimeout(30)
        return self._ctx.wrap_socket(sock, server_side=True)

    def close(self):
        for s in self.servers.values():
            s.shutdown()
            s.server_close()

    def check(self, mode="full", address=None, timeout=200, env=None):
        address = address or next(h for h, v in self.hosts.items() if not isinstance(v, str))
        conf = {"ports": {k: s.server_address[1] for k, s in self.servers.items()}, "lookups": self.lookups, "txt": self.txt, "ca": _ca()["path"]}
        e = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8", "SELFSERVE_TEST_ALLOW_LOOPBACK": "1", "REVIEW_ROOT": ROOT, **(env or {})}
        t, mark = time.time(), len(self.seen)
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__), mode, address, json.dumps(conf)], env=e,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        timer = threading.Timer(timeout, p.kill)
        timer.start()
        out, err = p.communicate()
        timer.cancel()
        assert p.returncode == 0 and out.strip(), err[-3000:]
        raw = json.loads(out.strip().splitlines()[-1])
        return Result(raw, time.time() - t, raw.pop("_mb"), self.seen[mark:])


class Result:
    def __init__(self, raw, secs=0.0, rss_mb=0.0, seen=()):
        self.raw, self.secs, self.rss_mb, self.seen = raw, secs, rss_mb, list(seen)
        self.report, self.md = raw.get("report") or {}, raw.get("markdown") or ""
        self.flags = {f["id"]: f for f in self.report.get("findings", []) + [x for s in self.report.get("sections", []) for x in s["findings"]]}
        self.passed = {p["id"]: p["measured"] for p in self.report.get("passed", [])}
        self.unknown = {n["id"]: n["reason"] for n in self.report.get("not_measured", [])}

    def state(self, cid):
        return "flag" if cid in self.flags else "pass" if cid in self.passed else "unknown" if cid in self.unknown else "missing"

    def words(self, cid):
        f = self.flags.get(cid)
        return f"{f['severity']} {f['title']} | {f['measured']} | {f['fix']}" if f else self.passed.get(cid) or self.unknown.get(cid, "")


def needs_certificates():
    """Call at the top of a test file: skips all of it where test certificates can't be made."""
    import pytest
    pytest.importorskip("cryptography", reason="the pretend internet needs the cryptography package for its certificates")


if __name__ == "__main__":
    child(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]))
