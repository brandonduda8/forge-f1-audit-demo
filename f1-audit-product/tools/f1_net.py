"""f1_net.py - how the checkup opens links and weighs files, politely and without guessing.

Used by f1_measure for everything after the homepage. It works with whatever client
f1_measure was given (the guarded client in the self-serve runner, or plain `requests`), and
never opens a connection of its own, so the network guard and its caps always apply.

* A same-site address the site's robots.txt disallows for us is never requested, and that
  holds for every redirect hop too.
* Only a 404 or 410 answer to a real GET, or a host name that does not exist, is "gone".
  A login wall, a bot wall, a server error, a timeout or our own limits are "unsure", with
  the reason in words: they are never reported as a fault.
* A link is opened with one small streamed GET (at most LINK_BYTES read), so a server that
  refuses the lighter HEAD request is never mistaken for a broken page.
* Work runs in a few threads, stops at a deadline, and stops asking a server that has
  stopped answering. Whatever was not reached is "unsure".
"""
import re
import socket
import threading
import time
from urllib.parse import urljoin, urlparse, urlunparse

import f1_pages

LINK_BYTES = 24 * 1024               # read of a linked page: enough for its title
FILE_BYTES = 1024 * 1024             # read of a file whose size the server doesn't state
PAGE_BYTES = 2 * 1024 * 1024         # a whole page of the site, unpacked: a bigger one is not read
MAX_HOPS = 5
WORKERS = 6
TIMEOUT_S = 6
GIVE_UP_AFTER = 4                    # timeouts from one server before we stop asking it
REDIRECT = (301, 302, 303, 307, 308)
GONE = (404, 410)

W_ROBOTS = "your robots.txt asks robots to stay out"
W_TIME = "the checkup reached its time or request limit first"
W_SLOW = "it did not answer in time"
W_REFUSED = "it did not accept the connection"
W_PRIVATE = "it is not a public web address"
W_LOOKUP = "its address could not be looked up"
W_HOPS = "it forwards too many times"
W_LOOP = "it sends visitors around in a circle"
W_PORT = "it uses an unusual port number, and our checker only opens the usual ones"
W_PACKED = "it arrives packed in a way our checker can't open"
PLAIN = {"Accept-Encoding": "gzip, deflate"}      # what we can unpack, and nothing else
RESERVED = (".invalid", ".example", ".test")       # names that can never exist on the public internet


def site_key(url):
    """The host a visitor would call "the same site": www. and the default port don't matter."""
    try:
        p = urlparse(url)
        host, port = (p.hostname or "").lower().rstrip("."), p.port
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not host:
        return None
    if host.startswith("www."):
        host = host[4:]
    return host + (f":{port}" if port not in (None, 80, 443) else "")


def join(base, href):
    """(absolute http(s) address without #fragment, None), (None, "bad") for an address no browser
    could open, or (None, None) for something that isn't a web link (mailto:, tel:, #top...)."""
    href = "".join((href or "").split("\n")).replace("\r", "").replace("\t", "").strip()
    if not href or href.startswith("#"):
        return None, None
    try:
        full = urljoin(base, href)
        p = urlparse(full)
        host = p.hostname
        p.port                                      # noqa: B018 - raises ValueError when it is not a number
    except ValueError:
        return None, ("bad" if href.lower().startswith(("http:", "https:", "//")) else None)
    if p.scheme not in ("http", "https"):
        return None, None
    if not host:
        return None, "bad"
    return urlunparse((p.scheme, p.netloc, p.path or "/", p.params, p.query, "")), None


def base_of(soup, url):
    """The address a page's relative links start from: its own, unless it carries a <base> tag."""
    tag = soup.find("base", href=True)
    if tag is None:
        return url
    return join(url, tag["href"])[0] or url


def refused_words(status):
    if status in (401, 407):
        return f"it asks for a login (error {status})"
    if status in (403, 405, 406, 429, 501, 999):
        return f"it turned our checker away (error {status})"
    if status >= 500:
        return f"the server had a problem when we tried (error {status})"
    return f"it answered with an error that does not prove it is missing (error {status})"


class Answer:
    """What one address told us. verdict: "ok", "gone" or "unsure"."""

    def __init__(self, url, verdict, status=None, why="", body=b"", ctype="", size=None, exact=False, down=False):
        self.url, self.verdict, self.status, self.why = url, verdict, status, why
        self.body, self.ctype, self.size, self.exact = body, ctype, size, exact
        self.down = down                            # nothing usable answered: it may well be dead


def _text_of(e):
    seen, out = set(), []
    while e is not None and id(e) not in seen and len(out) < 6:
        seen.add(id(e))
        out.append(f"{type(e).__name__} {e}")
        e = e.__cause__ or e.__context__
    return " | ".join(out)


def our_lookups_work():
    """Is our own name lookup alive? Asked only before calling somebody's host name non-existent."""
    try:
        return bool(socket.getaddrinfo("example.com", 443, 0, socket.SOCK_STREAM))
    except OSError:
        return False


class Net:
    def __init__(self, req, ua, home, rules=None, seconds=None):
        self.req, self.ua, self.home = req, ua, home
        self.key = site_key(home)
        self.rules = rules or []
        dl = getattr(req, "deadline", None)
        self.deadline = dl if dl is not None else time.monotonic() + (seconds or 60)
        self.reserve = 0                            # requests kept back for later checks
        self._timeouts, self._lock, self._lookups = {}, threading.Lock(), None

    # ------------------------------------------------------------ limits and manners

    def time_left(self):
        return self.deadline - time.monotonic()

    def room(self):
        mx = getattr(self.req, "max_requests", None)
        return 10 ** 6 if mx is None else mx - getattr(self.req, "count", 0) - self.reserve

    def same_site(self, url):
        return site_key(url) == self.key

    def allowed(self, url):
        """May we ask for this address? Only the site's own robots.txt was read, so only it is applied."""
        if not self.same_site(url):
            return True
        p = urlparse(url)
        return f1_pages.robots_allowed(self.rules, (p.path or "/") + (f"?{p.query}" if p.query else ""))

    def _why_not(self, url):
        if not self.allowed(url):
            return W_ROBOTS
        if self.room() < 1 or self.time_left() < 1.0:
            return W_TIME
        if self._timeouts.get(site_key(url), 0) >= GIVE_UP_AFTER:
            return W_SLOW
        return None

    def _fail(self, url, e):
        s = _text_of(e)
        host = (urlparse(url).hostname or "").lower()
        if "BUDGET" in s or "BudgetExceeded" in s:
            return Answer(url, "unsure", why=W_TIME)
        if "BLOCKED port" in s:
            return Answer(url, "unsure", why=W_PORT)
        if "BLOCKED" in s or "Blocked" in s:
            return Answer(url, "unsure", why=W_PRIVATE)
        low = s.lower()
        if "could not resolve" in low or "nameresolution" in low or "getaddrinfo" in low or "name or service not known" in low:
            if "temporary failure" not in low and (host.endswith(RESERVED) or self._lookups_ok()):
                return Answer(url, "gone", status="no such website", why="the website name does not exist")
            return Answer(url, "unsure", why=W_LOOKUP, down=True)
        if "timeout" in low or "timed out" in low:
            with self._lock:
                k = site_key(url)
                self._timeouts[k] = self._timeouts.get(k, 0) + 1
            return Answer(url, "unsure", why=W_SLOW, down=True)
        if "certificate" in low or "ssl" in low:
            return Answer(url, "unsure", why="its security certificate was not accepted", down=True)
        return Answer(url, "unsure", why=W_REFUSED, down=True)

    def _lookups_ok(self):
        if self._lookups is None:
            self._lookups = our_lookups_work()
        return self._lookups

    # ------------------------------------------------------------ one address

    def _open(self, method, url, timeout):
        """One hop, redirects not followed; a GET is streamed so only what is needed is read."""
        kw = {"headers": {"User-Agent": self.ua, **PLAIN}, "timeout": max(1.0, min(timeout, self.time_left())),
              "allow_redirects": False}
        if method == "HEAD":
            return self.req.head(url, **kw)
        opener = getattr(self.req, "open", None)
        return opener(url, **kw) if opener else self.req.get(url, stream=True, **kw)

    def _circle(self, chain, nxt, cookie):
        """Is nxt an address this link has been to before? A site may send a visitor back once, to set a cookie."""
        return chain.count(nxt) >= (2 if cookie else 1)

    def _dead_end(self, url, status):
        """A link that goes round in circles: broken on the owner's own site. Another site may do that to robots only."""
        return Answer(url, "gone" if self.same_site(url) else "unsure", status=W_LOOP if self.same_site(url) else status, why=W_LOOP, down=True)

    def _follow(self, method, url, timeout):
        """(response, final address) or an Answer saying why not. Every hop is checked against robots.txt."""
        cur, chain = url, [url]
        for _ in range(MAX_HOPS + 1):
            why = self._why_not(cur)
            if why:
                return Answer(url, "unsure", why=why if cur == url or why != W_ROBOTS else
                              "it forwards to a page your robots.txt asks robots to stay out of",
                              down=why == W_SLOW), cur
            try:
                r = self._open(method, cur, timeout)
            except Exception as e:                   # noqa: BLE001 - every failure is sorted by _fail
                a = self._fail(cur, e)
                a.url = url
                return a, cur
            loc = str(r.headers.get("Location") or "").strip()[:4000] if r.status_code in REDIRECT else ""
            if not loc:
                return r, cur
            _close(r)
            nxt, _bad = join(cur, loc)
            if not nxt:
                return Answer(url, "unsure", why="it forwards to an address that is not valid"), cur
            if self._circle(chain, nxt, bool(r.headers.get("Set-Cookie"))):
                return self._dead_end(url, r.status_code), cur
            cur = nxt
            chain.append(cur)
        return Answer(url, "unsure", why=W_HOPS, down=True), cur

    def look(self, url, cap=LINK_BYTES, timeout=TIMEOUT_S):
        """Open a link the way a visitor would and read a little of it."""
        r, final = self._follow("GET", url, timeout)
        if isinstance(r, Answer):
            return r
        st = r.status_code
        ctype = str(r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if st in GONE:
            _close(r)
            return Answer(url, "gone", st, "page not found")
        if not 200 <= st < 400:
            _close(r)
            return Answer(url, "unsure", st, refused_words(st), down=st >= 500)
        body = b""
        if ("html" in ctype or not ctype) and not packed(r):
            body = _read(r, cap, time.monotonic() + timeout)
        _close(r)
        a = Answer(url, "ok", st, body=body, ctype=ctype)
        a.final = final
        return a

    def weigh(self, url, timeout=TIMEOUT_S):
        """The download size of a picture, script or style file: size is None when it can't be known,
        and exact is False when we stopped counting (the file is at least that big)."""
        r, _final = self._follow("HEAD", url, timeout)
        if isinstance(r, Answer):
            if r.why not in (W_REFUSED,):
                return r
        else:
            n = _length(r)
            _close(r)
            if 200 <= r.status_code < 300 and n:
                return Answer(url, "ok", r.status_code, size=n, exact=True)
        r, _final = self._follow("GET", url, timeout)          # no size, or HEAD refused: ask properly
        if isinstance(r, Answer):
            return r
        st, n = r.status_code, _length(r)
        if st in GONE:
            _close(r)
            return Answer(url, "gone", st, "file not found")
        if not 200 <= st < 300:
            _close(r)
            return Answer(url, "unsure", st, refused_words(st), down=st >= 500)
        if n is not None:
            _close(r)
            return Answer(url, "ok", st, size=n, exact=True)
        got, whole = _count(r, FILE_BYTES, time.monotonic() + timeout)
        _close(r)
        return Answer(url, "ok", st, size=got, exact=whole)

    def page(self, url, timeout=8):
        """GET one whole page (up to the client's body cap). Returns (response with .history, None) or
        (None, Answer). A page fetched this way is kept in the client's cache, if it has one, and one that
        did not answer is remembered in the client's "silent" list, so nobody asks for it again."""
        r, a = self._page(url, timeout)
        silent = getattr(self.req, "silent", None)
        if a is not None and a.down and silent is not None:
            silent[url] = a.why
        return r, a

    def _page(self, url, timeout):
        cache = getattr(self.req, "cache", None)
        if cache is not None and url in cache:
            return cache[url], None
        cur, history, chain = url, [], [url]
        for _ in range(MAX_HOPS + 1):
            why = self._why_not(cur)
            if why:
                return None, Answer(url, "unsure", why=why)
            try:
                r = self.req.get(cur, headers={"User-Agent": self.ua, **PLAIN},
                                 timeout=max(1.0, min(timeout, self.time_left())), allow_redirects=False)
            except Exception as e:                    # noqa: BLE001
                if "TooLarge" in _text_of(e):
                    return None, Answer(url, "unsure", why="the page is too large to read")
                return None, self._fail(cur, e)
            loc = str(r.headers.get("Location") or "").strip()[:4000] if r.status_code in REDIRECT else ""
            if not loc:
                if packed(r):
                    return None, Answer(url, "unsure", status=r.status_code, why=W_PACKED)
                try:
                    r.history = history
                except AttributeError:
                    pass
                keep = getattr(self.req, "keep", None)
                if keep is not None:
                    keep(url, r)
                return r, None
            history.append(r)
            nxt, _bad = join(cur, loc)
            if not nxt:
                return None, Answer(url, "unsure", why="it forwards to an address that is not valid")
            if self._circle(chain, nxt, bool(r.headers.get("Set-Cookie"))):
                return None, self._dead_end(url, r.status_code)
            cur = nxt
            chain.append(cur)
        return None, Answer(url, "unsure", why=W_HOPS, down=True)

    # ------------------------------------------------------------ many addresses

    def many(self, func, items, seconds, workers=WORKERS):
        """func(item) for every item in a few threads, for at most `seconds`. Returns {item: result};
        an item that was not finished in time is missing. The threads are left behind, never waited for."""
        todo, out, cond = list(items), {}, threading.Condition()
        state = {"next": 0, "stop": False}
        end = time.monotonic() + max(0.0, min(seconds, self.time_left() - 0.5))

        def work():
            while True:
                with cond:
                    if state["stop"] or state["next"] >= len(todo):
                        return
                    item = todo[state["next"]]
                    state["next"] += 1
                try:
                    res = func(item)
                except Exception:                    # noqa: BLE001 - e.g. out of memory: not reached
                    res = None
                with cond:
                    if not state["stop"]:
                        out[item] = res
                    cond.notify_all()

        started = 0
        for _ in range(min(workers, len(todo))):
            try:
                threading.Thread(target=work, daemon=True).start()
                started += 1
            except (RuntimeError, MemoryError):
                break
        if not started and todo:
            return out
        with cond:
            while len(out) < len(todo):
                left = end - time.monotonic()
                if left <= 0:
                    break
                cond.wait(min(left, 0.5))
            state["stop"] = True
            return dict(out)


try:
    from urllib3.util.request import ACCEPT_ENCODING as _can_unpack
except ImportError:
    _can_unpack = "gzip,deflate"
UNPACKED = {"", "identity", "x-gzip", *(x.strip() for x in _can_unpack.split(","))}


def packed(r):
    """Did the server pack its answer in a way that was not unpacked (brotli although we didn't ask for it)?"""
    return any(x.strip() not in UNPACKED
               for x in str((getattr(r, "headers", None) or {}).get("Content-Encoding") or "").lower().split(","))


def text_of(r):
    """The words of an answer: UTF-8 when the bytes are UTF-8, else what the server says. A byte order mark is no text."""
    raw = getattr(r, "content", None)
    if isinstance(raw, bytes):
        for mark, enc in ((b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
            if raw.startswith(mark):
                return raw.decode(enc, "replace").lstrip("\ufeff")
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
        enc = re.search(r"charset=[\"']?([\w-]{2,30})", str((getattr(r, "headers", None) or {}).get("Content-Type") or ""), re.I)
        try:
            return raw.decode(enc.group(1) if enc else "cp1252", "replace")
        except LookupError:
            return raw.decode("cp1252", "replace")
    return getattr(r, "text", "") or ""


def _close(r):
    try:
        r.close()
    except Exception:                                # noqa: BLE001 - closing is best effort
        pass


def _length(r):
    cl = str(r.headers.get("Content-Length") or "").strip()
    return int(cl) if cl.isdigit() else None


def _read(r, cap, end):
    if not hasattr(r, "iter_content"):
        return (r.content or b"")[:cap]
    out = bytearray()
    try:
        for chunk in r.iter_content(2048):           # small bites: a packed one can unpack to a thousand times its size
            out += chunk
            if len(out) >= cap or time.monotonic() > end:
                break
    except Exception:                                # noqa: BLE001 - what arrived is enough
        pass
    return bytes(out[:cap])


def _count(r, cap, end):
    """(bytes seen, whether that was the whole file); the bytes themselves are thrown away."""
    raw = getattr(r, "raw", None)
    if raw is None or not hasattr(raw, "stream"):
        return len(r.content or b""), True
    n = 0
    try:
        for chunk in raw.stream(16384, decode_content=False):
            n += len(chunk)
            if n >= cap or time.monotonic() > end:
                return n, False
    except Exception:                                # noqa: BLE001
        return n, False
    return n, True
