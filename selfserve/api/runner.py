#!/usr/bin/env python3
"""runner.py - one guarded checkup run, in its own short-lived process.

Usage: python3 -I runner.py <light|full|pro> <url>
Prints one JSON object on stdout and exits 0, or exits 2 on bad usage.

* light: the free mini-check. f1_measure --light opens three addresses
  (homepage, /robots.txt, /sitemap.xml) with one request each. When the
  homepage's address forwards, every hop is one request more, five at most, and
  "requests_made" counts them all; the other two are not followed. Plus two DNS
  TXT lookups (SPF, DMARC) that never touch the site. Returns only the grade, the
  score, the titles of the 3 things to do first (the report's own rule), and the
  first one in each separate section (accessibility; security and email trust).
  It never says that something is missing which the full report could still find.
* full: the paid report. Homepage, robots, sitemap, up to 60 of its
  files (their sizes only), up to 5 internal pages, the first contact page, up
  to 25 links to the site's own pages and 8 to other websites (each opened with
  one small GET), one HEAD each to /.env and /.git/HEAD (never downloaded),
  with a hard cap of 90 requests and 75 seconds; plus DNS TXT lookups for SPF,
  DMARC and common DKIM names. Addresses robots.txt disallows are never asked for.
  Returns the structured report and the Markdown used for the PDF.
* pro: the Pro checkup. First exactly what `full` does for the homepage, under
  full's own caps (90 requests, 75 seconds), then up to 4 more same-site pages
  (f1_pages.py: chosen from the homepage's nav links and the sitemap, robots.txt
  respected, responses already fetched for the homepage reused), each checked
  for the on-page basics. Hard cap for the whole run: 150 requests, 120 seconds.
  The grade is the homepage's; the pages are reported beside it in
  report["pages"] and a "PAGES CHECKED" section of the Markdown. A page the
  budget did not reach is "not measured", never failed.

Measurement is f1_measure.py and scoring is audit_pipeline.score(), imported
from this repo unchanged in spirit: nothing is re-implemented here. This file
only (1) installs netguard so the run cannot reach private addresses, (2) caps
the run, and (3) turns anything a cap or the guard cut short into
"not measured" so no failure is invented by our own limits.

A finding with "suggestion": true is not a fault: we looked for words and didn't
spot them. It costs nothing in the grade, comes last in report["findings"], and is
in neither "failing" nor the free check's "top".

"grade_line" (top level and report["grade_line"]) is the plain sentence that belongs beside the
grade. An open urgent problem holds the grade and the score down (audit_pipeline.holds_down), and
then this sentence names the problem.

When a page can't be judged from its code (for example it is drawn by JavaScript),
"grade" and "score" are null and "limited" = {"code", "reason"} says why, both at the
top level and in report["limited"].
"""
import json
import os
import re
import resource
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "f1-audit-product", "tools"))
sys.path.insert(0, os.path.join(REPO, "audit-demo"))

import netguard  # noqa: E402

LIMITS = {
    "light": {"max_requests": 3, "deadline_s": 40, "max_resources": 0},
    "full": {"max_requests": 90, "deadline_s": 75, "max_resources": 60},
    "pro": {"max_requests": 150, "deadline_s": 120, "max_resources": 60},
}
PRO_PAGES = 4
LIGHT_HOPS = 5          # redirects of the homepage the free check follows on top of its three addresses
CACHE_MAX = 24          # GET responses kept from the homepage phase for reuse (each <= 2 MB)...
CACHE_BYTES = 8 * 1024 * 1024                   # ...and their size together
# checks whose value can be partial if a cap or the guard cut the run short
CAP_SENSITIVE = ("1.5", "1.6", "4.3", "4.4", "6.6")
# memory ceiling for one run (Render's free instance has 512 MB for everything)
MEM_LIMIT_BYTES = int(os.environ.get("CHECKUP_MEM_MB", "240")) * 1024 * 1024
MAX_ADDRESS = 255       # what fits in the note Square keeps with an order
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def normalize_url(raw):
    """Accept 'example.com', 'www.example.com/page' or a full http(s) URL."""
    s = (raw or "").strip()
    if not s or any(c.isspace() for c in s):
        raise ValueError("Enter a website address like example.com")
    if not SCHEME_RE.match(s) or re.match(r"^[^/]+:\d+(/|$)", s):
        s = "https://" + s     # "example.com" or "example.com:443/x" (host:port, no scheme)
    try:
        p = urlparse(s)
    except ValueError:                               # "http://[x/"
        raise ValueError("Enter a full website address like example.com") from None
    if p.scheme not in ("http", "https"):
        raise ValueError("Enter a website address that starts with http:// or https://, or just the name, like example.com")
    if p.username or p.password:
        raise ValueError("Take the name and password out of the website address and try again")
    host = (p.hostname or "").rstrip(".").lower()
    if not host or "." not in host or ":" in host:   # a colon here is an IPv6 number ("[::ffff:1.2.3.4]"), not a website's name
        raise ValueError("Enter a full website address like example.com")
    try:
        port = p.port
    except ValueError:
        raise ValueError("The part after the colon in that address is not a number. Try it without that part") from None
    if port not in (None, 80, 443) and os.environ.get("SELFSERVE_TEST_ALLOW_LOOPBACK") != "1":
        raise ValueError("We can't check an address with a number after a colon. Try it without that part")
    netloc = host if port is None else f"{host}:{port}"
    url = f"{p.scheme}://{netloc}{p.path or '/'}" + (f"?{p.query}" if p.query else "")
    if len(url) > MAX_ADDRESS:
        raise ValueError("That address is too long for us. Type the short one, like example.com")
    return url


def _mark_not_measured(ev, cid, why):
    c = ev["checks"].get(cid)
    if c is None:
        return
    c["status"] = "NOT_MEASURED"
    c["value"] = None
    c["note"] = why


def sanitize_evidence(ev, events, mode):
    """Turn cap/guard side effects into honest 'not measured' rows.

    f1_measure accounts for its own limits: such a row says in its facts what it did not reach
    ("accounted"), and is left alone. The rules here catch rows without that bookkeeping."""
    checks = ev.get("checks", {})

    def accounted(c):
        return bool((c.get("facts") or {}).get("accounted"))
    capped = any(e.startswith("budget") or e == "too_large" for e in events)
    blocked = "blocked" in events
    if capped:
        for cid in CAP_SENSITIVE:
            if cid in checks and checks[cid].get("status") != "NOT_MEASURED" and not accounted(checks[cid]):
                _mark_not_measured(ev, cid, "the run reached its time or request limit before this check finished")
    # 6.6: an internal link we refused to follow (non-public address) or could
    # not fetch because of our own limits is not a broken link.
    c66 = checks.get("6.6")
    if c66 and isinstance(c66.get("value"), dict) and not accounted(c66):
        kept, dropped = [], 0
        for b in c66["value"].get("broken", []):
            st = str(b.get("status", ""))
            if "BLOCKED" in st or "BUDGET" in st:
                dropped += 1
            else:
                kept.append(b)
        if dropped:
            c66["value"]["broken"] = kept
            c66["note"] = (c66.get("note") or "") + f" ({dropped} link(s) not checkable from here were left out)"
    # 3.7 in light mode: no direct TLS check is made, so HTTPS is confirmed but
    # the certificate is not. Say so instead of scoring it as a problem.
    if "3.7" in checks:
        v = checks["3.7"].get("value") or {}
        cert = v.get("cert") or {}
        if v.get("https") and not cert.get("valid"):
            # the page itself loaded over verified HTTPS; only the separate
            # certificate inspection is missing, which is not a site problem
            why = ("the free check confirms HTTPS but does not inspect the certificate" if mode == "light"
                   else "HTTPS loaded fine; the separate certificate inspection did not complete")
            _mark_not_measured(ev, "3.7", why)
    c38 = checks.get("3.8")
    if c38 and isinstance(c38.get("value"), dict) and not accounted(c38):
        v = c38["value"]
        if v.get("robots") is None or v.get("sitemap_xml") is None:
            _mark_not_measured(ev, "3.8", "robots.txt or sitemap.xml could not be fetched in this run")
    if blocked and ev.get("fatal"):
        ev["fatal"] = "that address does not lead to a public website"
    elif "too_large" in events and ev.get("fatal"):
        ev["fatal"] = "your homepage is too big for our checker (its code is over %d MB)" % (netguard.MAX_BODY_BYTES // (1024 * 1024))
    elif "budget:time" in events and ev.get("fatal"):
        ev["fatal"] = "your homepage took too long to load"
    elif ev.get("fatal") == "homepage unreachable":
        ev["fatal"] = ev.get("fatal_reason") or "your homepage did not open when we tried it"
    return ev


CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ud800-\udfff\ufff0-\uffff]")
MAX_TEXT, MAX_MARKDOWN = 2000, 200_000


def tidy(x, limit=MAX_TEXT):
    """The last door: no text in the result is long, turns the reading direction around, or can't be written down.
    Whatever a website put in was made safe where it was quoted; this catches what nobody thought of."""
    if isinstance(x, str):
        x = CONTROL.sub("", x[:limit * 2])
        return x if len(x) <= limit else x[:limit - 3] + "..."
    if isinstance(x, dict):
        return {str(k)[:200]: tidy(v, MAX_MARKDOWN if k == "markdown" else limit) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [tidy(v, limit) for v in x[:500]]
    return x


def structured(ev, sc, pipe):
    """The paid report as data for the report page (all text, no HTML)."""
    checks = sc["check_scores"]
    fails, suggestions = pipe.split_results(checks)

    def finding(cid, d):
        sev, title, effort, fix, impact = pipe.advice(cid, d)
        f = {"id": cid, "severity": sev, "title": title, "measured": d["why"],
             "method": ev["checks"].get(cid, {}).get("method", ""),
             "why": impact, "fix": fix, "effort": effort}
        return dict(f, suggestion=True) if d.get("suggest") else f
    # the graded checks; accessibility and security have their own sections
    findings = [finding(cid, d) for cid, d in fails + suggestions if cid not in pipe.SECTION_IDS]
    sections = [{"name": name, "score": (sc.get("sections") or {}).get(name, {}).get("score"),
                 "findings": [finding(cid, d) for cid, d in fails if cid in ids]}
                for name, ids in pipe.SECTIONS if any(cid in checks for cid in ids)]
    passed = [{"id": cid, "title": pipe.LABELS.get(cid, cid), "measured": d["why"]}
              for cid, d in sorted(checks.items()) if d["score"] == 1]
    not_measured = [{"id": cid, "label": pipe.LABELS.get(cid, cid), "reason": d["why"]}
                    for cid, d in sorted(checks.items()) if d["score"] is None and not d.get("suggest")]
    not_measured += [{"id": cid, "label": label, "reason": why} for cid, label, why in pipe.NOT_MEASURED]
    cats = []
    for cat in pipe.CATEGORIES:
        score = sc["categories"][cat[0]]["score"]
        cats.append({"name": cat[0], "score": score, "weight": cat[1]})
        if score is None and pipe.no_score_note(cat, checks) != "not checked":
            cats[-1]["note"] = pipe.no_score_note(cat, checks)       # we looked, and there was only a suggestion
    return {"categories": cats, "findings": findings, "sections": sections, "passed": passed,
            "not_measured": not_measured}


def _certificate_problem(s):
    """What a failed secure connection says, no further than it goes. "unverified" (often a missing link in
    the certificate chain) is a warning in some browsers only; "broken" is no secure connection at all."""
    s = s.lower()
    if "expired" in s:
        return "expired"
    if "hostname" in s or "doesn't match" in s or "not valid for" in s or "ip address mismatch" in s:
        return "wrong name"
    return "unverified" if "certificate" in s else "broken"


CERT_WORDS = {"expired": "its security certificate has expired, so browsers show visitors a warning instead of the website",
              "wrong name": "its security certificate is made for another address, so browsers show visitors a warning instead of the website",
              "unverified": "we could not confirm its security certificate"}


class _Client(netguard.GuardedRequests):
    """The guarded client, safe to use from f1_net's few threads, plus open(): a GET that is read
    only as far as the caller needs. Same guard, same request count, same deadline.

    With keep=True (Pro) it also keeps the pages of the homepage phase, so the Pro page step reuses
    them (robots.txt, sitemap.xml, pages the crawl already read) instead of asking the site twice."""

    cache_max = CACHE_MAX

    def __init__(self, *a, keep=False, **kw):
        self._local, self._lock = threading.local(), threading.Lock()
        super().__init__(*a, **kw)
        self.cache = {} if keep else None
        self._cached = 0
        self.silent = {}                            # address -> why, for pages that did not answer

    @property
    def session(self):
        """One session per thread: requests' sessions are not made to be shared."""
        s = getattr(self._local, "session", None)
        if s is None:
            s = self._local.session = netguard.new_session()
        return s

    @session.setter
    def session(self, _value):
        pass                                        # the base class sets one; ours is made per thread

    https_failed = None                              # why the https:// homepage could not be opened at all

    def _admit(self, timeout, hop=False):
        with self._lock:
            return super()._admit(timeout, hop)

    def keep(self, url, r):
        """Keep a page for the Pro step, as long as there is room for it."""
        size = len(r.content or b"")
        with self._lock:
            if self.cache is not None and url not in self.cache and len(self.cache) < self.cache_max and self._cached + size <= CACHE_BYTES:
                self.cache[url] = r
                self._cached += size

    def get(self, url, **kw):
        try:
            r = super().get(url, **kw)
        except netguard.requests.exceptions.SSLError as e:
            self.https_failed = self.https_failed or _certificate_problem(str(e))
            raise
        except netguard.requests.exceptions.ConnectionError as e:
            if self.count == 1 and "refused" in str(e).lower():
                self.https_failed = "refused"
            raise
        if kw.get("allow_redirects", True):
            self.keep(url, r)
        return r

    def open(self, url, headers=None, timeout=15, allow_redirects=False, **_kw):
        """A streamed GET, one hop, nothing of the body read yet. The caller reads a capped part and closes it."""
        t = self._admit(timeout)
        try:
            return self.session.request("GET", url, headers=headers, timeout=t, allow_redirects=allow_redirects, stream=True)
        except netguard.requests.exceptions.ConnectionError as e:
            if "BLOCKED" in str(e):
                raise netguard.Blocked(str(e)) from None
            raise

    @staticmethod
    def calm():
        """Time is up and f1_measure is writing down what it has: no more alarms."""
        signal.setitimer(signal.ITIMER_REAL, 0)


def _small_threads():
    """f1_net uses a few threads. By default each may reserve 8 MB of stack and a 64 MB memory pool of
    its own, which would eat the run's memory ceiling without being used."""
    try:
        threading.stack_size(512 * 1024)
    except (ValueError, RuntimeError):
        pass
    try:
        import ctypes
        ctypes.CDLL(None).mallopt(-8, 1)            # M_ARENA_MAX: one shared pool
    except Exception:                               # noqa: BLE001 - not glibc: nothing to tune
        pass


R_PAGES_FAILED = "the other pages could not be checked in this run"


def _limits(mode):
    lim = dict(LIMITS[mode])
    if os.environ.get("SELFSERVE_TEST_ALLOW_LOOPBACK") == "1":          # tests only
        if os.environ.get("RUNNER_TEST_DEADLINE"):
            lim["deadline_s"] = int(os.environ["RUNNER_TEST_DEADLINE"])
        if os.environ.get("RUNNER_TEST_MAX_REQUESTS"):
            lim["max_requests"] = int(os.environ["RUNNER_TEST_MAX_REQUESTS"])
    return lim


def _pages_phase(client, lim, t0, ev, f1_measure, state):
    """Pro only: up to PRO_PAGES more pages inside what is left of the whole run's budget.
    Fills state; the caller marks whatever was not reached as not measured."""
    import f1_pages
    client.max_requests = lim["max_requests"]
    client.deadline = t0 + lim["deadline_s"]
    home_resp = client.cache.get(ev.get("url")) or client.cache.get(ev.get("final_url"))
    if home_resp is None:
        state["note"] = "the homepage response was not available for choosing other pages"
        return
    left = client.deadline - time.monotonic()
    if left <= 1:
        state["note"] = f1_pages.R_BUDGET
        return
    signal.setitimer(signal.ITIMER_REAL, left, 1.0)
    try:
        f1_pages.check_pages(client, ev.get("final_url") or ev["url"], home_resp, f1_measure.UA,
                             cache=client.cache, max_pages=PRO_PAGES, state=state)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def run(mode, raw_url):
    if mode not in LIMITS:
        raise ValueError("mode must be light, full or pro")
    url = normalize_url(raw_url)
    lim = _limits(mode)
    # pro: the homepage gets exactly full's caps; the pages get the rest of pro's budget
    home_lim = lim if mode != "pro" else {
        "max_requests": min(LIMITS["full"]["max_requests"], lim["max_requests"]),
        "deadline_s": min(LIMITS["full"]["deadline_s"], lim["deadline_s"]),
        "max_resources": lim["max_resources"]}
    try:
        resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT_BYTES, MEM_LIMIT_BYTES))
    except (ValueError, OSError):
        pass
    netguard.install()
    import f1_measure
    import audit_pipeline as pipe
    t0 = time.monotonic()
    _small_threads()
    client = _Client(home_lim["max_requests"], home_lim["deadline_s"], keep=(mode == "pro"))
    client.free_hops = LIGHT_HOPS if mode == "light" else 0
    f1_measure.requests = client            # every get/head goes through the guard
    f1_measure.MAX_RESOURCES = lim["max_resources"] or f1_measure.MAX_RESOURCES
    host = urlparse(url).hostname

    def _too_slow(_sig, _frm):
        # a site that drips bytes slowly can outlast per-read timeouts; this
        # fires at the deadline and then every second until the run ends
        if "budget:time" not in client.events:
            client.events.append("budget:time")
        raise netguard.BudgetExceeded("BUDGET time limit reached")

    signal.signal(signal.SIGALRM, _too_slow)
    signal.setitimer(signal.ITIMER_REAL, home_lim["deadline_s"], 1.0)
    import tempfile
    try:
        with tempfile.TemporaryDirectory() as tmp:
            import io
            import contextlib
            with contextlib.redirect_stdout(io.StringIO()):
                try:
                    ev = f1_measure.measure(host, url, tmp, light=(mode == "light"))
                    if ev.get("fatal") == "homepage unreachable" and url.startswith("https://") and client.https_failed:
                        # the secure address does not work at all; plenty of small sites still open over http://
                        plain = "http://" + url[len("https://"):]
                        again = f1_measure.measure(host, plain, tmp, light=(mode == "light"))
                        if not again.get("fatal"):
                            ev, url = again, plain
                            ev["https_error"] = client.https_failed
                        elif client.https_failed in CERT_WORDS:
                            ev["fatal"] = CERT_WORDS[client.https_failed]
                except MemoryError:
                    ev = {"fatal": "your homepage is too big for our checker", "checks": {}}
                except netguard.BudgetExceeded:
                    ev = {"fatal": "your homepage took too long to load", "checks": {}}
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    ev = sanitize_evidence(ev, list(client.events), mode)
    pages = None
    if mode == "pro" and not ev.get("fatal"):
        import f1_pages
        pages = f1_pages.new_state()
        try:
            _pages_phase(client, lim, t0, ev, f1_measure, pages)
        except (netguard.BudgetExceeded, MemoryError):
            # cut short: what was not reached is marked below
            if not pages["selected"] and not pages["pages"]:
                pages["note"] = "the run reached its time or request limit before other pages could be chosen"
            f1_pages.finish_unmeasured(pages)
        except Exception:      # noqa: BLE001 - the pages step never costs the buyer the homepage report
            if not pages["selected"] and not pages["pages"]:
                pages["note"] = R_PAGES_FAILED
            f1_pages.finish_unmeasured(pages, R_PAGES_FAILED)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            client.cache.clear()
        f1_pages.finish_unmeasured(pages)
    base = {"site": host, "url": url, "mode": mode, "measured_at": ev.get("measured_at"),
            "requests_made": client.count}
    if ev.get("fatal"):
        return tidy(dict(base, ok=False, fatal=True, error=f"We couldn't check {host}. The reason: {ev['fatal']}."))
    final_host = urlparse(ev.get("final_url") or url).hostname
    if final_host and final_host != host:
        base["final_url"] = ev["final_url"]          # say which site was really checked
    base["redirects"] = ev.get("redirects", 0)
    sc = pipe.score(ev)
    rep = structured(ev, sc, pipe)
    # grade and score are null when too little could be checked for an honest one; "limited" says why
    out = dict(base, ok=True, score=sc["total"], grade=sc["grade"])
    if sc.get("grade_line"):                         # the sentence that belongs beside the grade, and says what holds it down
        out["grade_line"] = rep["grade_line"] = sc["grade_line"]
    if sc.get("limited"):
        out["limited"] = rep["limited"] = dict(sc["limited"])
    if mode == "light":
        def first(items, n):
            """What the report would put first, by its own rule. Suggestions are no problems."""
            real = [(f["severity"], f["effort"], f) for f in items if not f.get("suggestion")]
            return [{"severity": f["severity"], "title": f["title"]} for f in pipe.first_things(real, n)]
        real = [f for f in rep["findings"] if not f.get("suggestion")]
        out["top"] = first(real, 3)
        out["failing"] = len(real)
        out["passed"] = len(rep["passed"])
        out["not_measured"] = len(rep["not_measured"]) + len(rep["findings"]) - len(real)
        # the first finding from each separate section (accessibility, security and email trust)
        out["sections"] = [{"name": s["name"], "score": s["score"], "failing": len(s["findings"]),
                            "top": (first(s["findings"], 1) or [None])[0]} for s in rep["sections"]]
        return tidy(out)
    from zoneinfo import ZoneInfo
    date_str = datetime.now(ZoneInfo("America/Chicago")).strftime("%Y-%m-%d")
    if pages is not None:
        rep["pages"] = pages["pages"]
        out["report"] = rep
        out["markdown"] = pipe.build_report(host, url, ev, sc, date_str, host, variant="selfserve",
                                            pages=pages["pages"], pages_note=pages.get("note"))
        return tidy(out)
    out["report"] = rep
    out["markdown"] = pipe.build_report(host, url, ev, sc, date_str, host, variant="selfserve")
    return tidy(out)


def main(argv):
    if len(argv) != 3:
        print(__doc__.splitlines()[2], file=sys.stderr)
        return 2
    try:
        normalize_url(argv[2])                       # only a bad address is the visitor's mistake
        if argv[1] not in LIMITS:
            raise ValueError("mode must be light, full or pro")
    except ValueError as e:
        res = {"ok": False, "fatal": False, "error": str(e), "input_error": True}
    else:
        res = run(argv[1], argv[2])
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
