"""vault.py - finished reports, kept so they survive a restart and never change (stdlib only).

A buyer paid for one report. Once it's built it is saved here, and every later visit reads the
saved copy: the same findings, the same score, also when the website is down that day.

REPORT_STORE says where:
  disk (default)  files under APEX_DATA_DIR/reports. Only as lasting as that disk, and Render's free
                  plan wipes it: with real money it counts only when REPORT_DISK_IS_PERMANENT=1
                  says that the disk survives a restart (a paid disk, mounted at APEX_DATA_DIR, which
                  must be set and outside the folders for temporary files)
  s3              any S3-compatible storage (Backblaze B2, Cloudflare R2, AWS, ...):
                    S3_ENDPOINT   https address of the service, e.g. https://s3.us-east-005.backblazeb2.com
                    S3_BUCKET     a PRIVATE bucket used for nothing else
                    S3_REGION     e.g. us-east-005
                    S3_KEY_ID, S3_SECRET   a key that can only touch that bucket
  off             nothing is saved (a restart then means a new check)

What is saved: the runner's result (public findings about a website) and the plan. No email, no
name, no payment. The file's name is a hash of the order id, because the order id itself opens the
report: someone who can list the storage still can't open anything on the site.

A saved report is only replaced by the monthly re-check of Monthly Monitoring, or by the copy a buyer
has already seen (replace=True). After every first save we read back what is really there, so two
servers saving at the same moment end up with the same report.
Files older than KEEP_S are deleted by purge(); a refunded one is deleted at once. keep() starts the
time over for a subscriber whose website can't be checked this month.
note() and noted() keep a few words for something that can't be written on the Square order: which things the
owner was told about (so a restart doesn't tell them twice), and when somebody outside last looked at the server.
Errors are VaultDown: "couldn't tell", never "there is none".
"""
import gzip
import hashlib
import hmac
import http.client
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone

import store as store_mod

KEEP_S = 35 * 24 * 3600          # report links work for 30 days; a monitored site is saved anew every month
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT_S = 10
WORKS_S, BROKEN_S = 900, 60      # how long the answer to "does saving work?" is kept
RACE_S = 2.0                     # where the storage may let two servers overwrite each other, we look again after this
NAME_RE = re.compile(r"^r1/[0-9a-f]{64}\.json\.gz$")


class VaultDown(Exception):
    """The storage didn't answer, or not in a way we understand."""


def kind():
    k = os.environ.get("REPORT_STORE", "disk").strip().lower()
    return k if k in ("disk", "s3") else "off"


def problem():
    """What is wrong with the settings, naming the one to look at, or "" when reports are saved
    where a restart can't lose them. Never shows a value."""
    if not os.environ.get("REPORT_STORE", "").strip():
        return "REPORT_STORE is not set"
    if kind() == "off":
        return "REPORT_STORE must be s3 (or disk)"
    if kind() == "s3":
        return _s3_problem()
    if os.environ.get("REPORT_DISK_IS_PERMANENT", "").strip() != "1":
        return "REPORT_STORE is disk, but REPORT_DISK_IS_PERMANENT=1 doesn't say that this disk survives a restart"
    where = os.environ.get("APEX_DATA_DIR", "").strip()
    if not where:
        return "REPORT_STORE is disk, but APEX_DATA_DIR doesn't say where that disk is"
    if not os.path.isabs(where) or (_is_temporary(where) and os.environ.get("SELFSERVE_TEST_ALLOW_LOOPBACK") != "1"):
        return "APEX_DATA_DIR must be a full path on the disk that survives a restart, not in a folder for temporary files"
    return ""


def _is_temporary(folder):
    real = os.path.realpath(folder)
    return any(real == t or real.startswith(t.rstrip("/") + "/")
               for t in {os.path.realpath(x) for x in (tempfile.gettempdir(), "/tmp", "/var/tmp", "/dev/shm")})


def chosen():
    """The owner picked a lasting place on purpose and filled it in: required before real sales."""
    return not problem()


def _name(order_id):
    return "r1/" + hashlib.sha256(("apex-report|" + order_id).encode()).hexdigest() + ".json.gz"


# ------------------------------------------------- the four things other code uses

def load(order_id):
    """{"result", "plan", "at"} or None when nothing was saved. Raises VaultDown."""
    if kind() == "off":
        return None
    raw = _get(_name(order_id))
    if raw is None:
        return None
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
            text = f.read(MAX_BYTES * 4 + 1)
        d = json.loads(text)
        if len(text) <= MAX_BYTES * 4 and d["v"] == 1 and isinstance(d["result"], dict) and d["result"].get("ok"):
            return {"result": d["result"], "plan": d.get("plan"), "at": float(d["at"])}
    except (OSError, EOFError, zlib.error, ValueError, KeyError, TypeError, AttributeError):
        pass
    raise VaultDown("a saved report can't be read")


def save(order_id, result, plan, replace=False):
    """Save this report and return the one that counts: the saved copy, which is an earlier one
    when there already was one (another server may have been faster). Raises VaultDown."""
    if kind() == "off":
        return result
    body = gzip.compress(json.dumps({"v": 1, "at": time.time(), "plan": plan, "result": result},
                                    separators=(",", ":")).encode(), mtime=0)
    if len(body) > MAX_BYTES:
        raise VaultDown("this report is too big to save")
    if not replace:
        had = load(order_id)
        if had:
            return had["result"]
    if _put(_name(order_id), body, only_new=not replace) and replace:
        return result
    if not _state["refuses_seconds"]:
        time.sleep(RACE_S)
    had = load(order_id)                      # ours, or the one someone else saved in between
    if had:
        return had["result"]
    raise VaultDown("the report was neither saved nor found")


def delete(order_id):
    if kind() != "off":
        _delete(_name(order_id))


def keep(order_id):
    """Save the same copy again, so purge() leaves it alone for another KEEP_S."""
    raw = _get(_name(order_id)) if kind() != "off" else None
    if raw:
        _put(_name(order_id), raw, only_new=False)


def note(what, order_id, text="1"):
    """Remember, for as long as a report, that `what` was done for this order (or, without an order, a short text)."""
    if kind() != "off":
        _put(_name(what + "|" + order_id), text.encode(), only_new=False)


def noted(what, order_id):
    """The text of that note, or "" when there is none. Raises VaultDown."""
    return ((_get(_name(what + "|" + order_id)) if kind() != "off" else None) or b"").decode("utf-8", "replace")


def purge(now=None):
    """Delete what is older than KEEP_S. Returns how many went."""
    if kind() == "off":
        return 0
    old = [n for n, at in _list() if NAME_RE.match(n) and (now or time.time()) - at > KEEP_S]
    for n in old:
        _delete(n)
    return len(old)


# ------------------------------------------------- does saving work?

_state = {"for": None, "ok": None, "until": 0.0, "refuses_seconds": False}
_lock = threading.Lock()


def _settings():
    return tuple(os.environ.get(k, "") for k in ("REPORT_STORE", "S3_ENDPOINT", "S3_BUCKET", "S3_REGION", "S3_KEY_ID",
                                                 "S3_SECRET", "APEX_DATA_DIR"))


_probe_name = "probe/" + os.urandom(8).hex()     # one name per server: a leftover is gone after the next look


def _probe():
    """Write a small file, see whether a second one is refused (then the storage itself makes sure
    that a first report stays), read it back, delete it."""
    name, body, refuses = _probe_name, os.urandom(32), False
    try:
        ok = _put(name, body, only_new=False) and _get(name) == body
        refuses = not _put(name, body, only_new=True)
        _delete(name)
        why = "" if ok else "wrong answer"
    except VaultDown as e:
        ok, why = False, str(e)
    if not ok:
        sys.stderr.write(f"saving reports doesn't work ({why})\n")
    _state.update({"for": _settings(), "ok": ok, "refuses_seconds": ok and refuses,
                   "until": time.monotonic() + (WORKS_S if ok else BROKEN_S)})


def works(wait=False):
    """True when a report can be saved and read back, as of a while ago. Only the first call waits; with
    wait=True an answer that ran out is looked up again first."""
    if kind() == "off" or (kind() == "s3" and _s3() is None):
        return False
    if _state["for"] != _settings() or (wait and time.monotonic() > _state["until"]):
        if _lock.acquire(timeout=6 * TIMEOUT_S):
            try:
                if _state["for"] != _settings() or time.monotonic() > _state["until"]:
                    _probe()
            finally:
                _lock.release()
        return bool(_state["for"] == _settings() and _state["ok"])
    if time.monotonic() > _state["until"] and _lock.acquire(blocking=False):
        def again():
            try:
                _probe()
            finally:
                _lock.release()
        try:
            threading.Thread(target=again, daemon=True).start()
        except RuntimeError:
            _lock.release()
    return bool(_state["ok"])


# ------------------------------------------------- where the bytes go

def _get(name):
    return _s3_get(name) if kind() == "s3" else _disk_get(name)


def _put(name, body, only_new):
    return _s3_put(name, body, only_new) if kind() == "s3" else _disk_put(name, body, only_new)


def _delete(name):
    return _s3_delete(name) if kind() == "s3" else _disk_delete(name)


def _list():
    return _s3_list() if kind() == "s3" else _disk_list()


def _path(name):
    return os.path.join(store_mod.data_dir(), "reports", *name.split("/"))


def _disk_get(name):
    try:
        with open(_path(name), "rb") as f:
            return f.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise VaultDown(type(e).__name__) from None


def _disk_put(name, body, only_new):
    path = _path(name)
    try:
        store_mod.private_dir(store_mod.data_dir())
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))        # 0600
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            if only_new:
                os.link(tmp, path)                # fails when the file exists: never half a file, never a swap
            else:
                os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return True
    except FileExistsError:
        return False
    except OSError as e:
        raise VaultDown(type(e).__name__) from None


def _disk_delete(name):
    try:
        os.unlink(_path(name))
    except FileNotFoundError:
        pass
    except OSError as e:
        raise VaultDown(type(e).__name__) from None


def _disk_list():
    d = _path("r1")
    try:
        return [("r1/" + e.name, e.stat().st_mtime) for e in os.scandir(d)]
    except FileNotFoundError:
        return []
    except OSError as e:
        raise VaultDown(type(e).__name__) from None


_S3_RULES = (                    # setting, what it must look like, and that in words
    ("S3_ENDPOINT", r"https://[a-z0-9.-]+(:\d+)?/?", "must be https:// and the host name in small letters, nothing after it"),
    ("S3_BUCKET", r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", "must be 3 to 63 small letters, digits, dots or hyphens"),
    ("S3_REGION", r"[a-z0-9-]{1,40}", "must be small letters, digits and hyphens, e.g. us-east-005"),
    ("S3_KEY_ID", r"[!-~]+", "must be in one piece, without spaces"),
    ("S3_SECRET", r"[!-~]+", "must be in one piece, without spaces"))


def _s3_problem():
    for name, looks, words in _S3_RULES:
        v = os.environ.get(name, "").strip()
        local = (name == "S3_ENDPOINT" and os.environ.get("SELFSERVE_TEST_ALLOW_LOOPBACK") == "1"
                 and v.startswith("http://127.0.0.1:"))
        if not v:
            return name + " is not set"
        if not local and not re.fullmatch(looks, v):
            return f"{name} is set but can't be used: it {words}"
    return ""


def _s3():
    """[base address, bucket, region, key id, secret], or None when something is missing or odd."""
    return None if _s3_problem() else [os.environ[name].strip().rstrip("/" if name == "S3_ENDPOINT" else "")
                                       for name, _, _ in _S3_RULES]


def sign(method, url, headers, body, region, key_id, secret, now):
    """AWS Signature Version 4 for S3: the headers to add. now: a UTC datetime."""
    u = urllib.parse.urlsplit(url)
    day, stamp = now.strftime("%Y%m%d"), now.strftime("%Y%m%dT%H%M%SZ")
    digest = hashlib.sha256(body).hexdigest()
    h = {k.lower(): " ".join(str(v).split()) for k, v in headers.items()}
    h.update({"host": u.netloc, "x-amz-date": stamp, "x-amz-content-sha256": digest})
    names = ";".join(sorted(h))
    query = "&".join("%s=%s" % (urllib.parse.quote(k, safe="-_.~"), urllib.parse.quote(v, safe="-_.~"))
                     for k, v in sorted(urllib.parse.parse_qsl(u.query, keep_blank_values=True)))
    canonical = "\n".join([method, u.path or "/", query, "".join(f"{k}:{h[k]}\n" for k in sorted(h)), names, digest])
    scope = f"{day}/{region}/s3/aws4_request"
    text = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + secret).encode()
    for part in (day, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(key, text.encode(), hashlib.sha256).hexdigest()
    return {"x-amz-date": stamp, "x-amz-content-sha256": digest,
            "Authorization": f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={names}, Signature={sig}"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _call(method, name, body=b"", headers=None, query="", tries=2):
    cfg = _s3()
    if cfg is None:
        raise VaultDown(_s3_problem())
    base, bucket, region, key_id, secret = cfg
    url = f"{base}/{bucket}" + ("/" + urllib.parse.quote(name, safe="/-_.~") if name else "") + ("?" + query if query else "")
    headers = dict(headers or {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    for left in range(tries - 1, -1, -1):
        req = urllib.request.Request(url, data=body if method == "PUT" else None, method=method)
        for k, v in {**headers, **sign(method, url, headers, body, region, key_id, secret, datetime.now(timezone.utc))}.items():
            req.add_header(k, v)
        try:
            with opener.open(req, timeout=TIMEOUT_S) as r:
                return r.status, r.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as e:
            if (e.code < 500 and e.code != 429) or e.code == 501:         # 501: it doesn't know this request
                return e.code, b""
            why = f"answered {e.code}"
        except (OSError, ValueError, http.client.HTTPException) as e:     # URLError and timeouts are OSErrors
            why = type(e).__name__
        if left:
            time.sleep(0.5)
    raise VaultDown(why)


def _s3_get(name):
    code, body = _call("GET", name)
    if code == 404:
        return None
    if code != 200:
        raise VaultDown(f"answered {code}")
    return body


def _s3_put(name, body, only_new):
    # If-None-Match: * makes the storage itself refuse to overwrite. Not every service knows it;
    # one that says so (400 or 501) gets a plain write, after load() saw that nothing is there.
    headers = {"Content-Type": "application/octet-stream"}
    code, _ = _call("PUT", name, body, dict(headers, **({"If-None-Match": "*"} if only_new else {})))
    if only_new and code in (400, 501):
        code, _ = _call("PUT", name, body, headers)
    if code in (200, 201, 204):
        return True
    if code in (409, 412):
        return False
    raise VaultDown(f"answered {code}")


def _s3_delete(name):
    code, _ = _call("DELETE", name)
    if code not in (200, 202, 204, 404):
        raise VaultDown(f"answered {code}")


def _s3_list():
    out, token = [], ""
    for _ in range(50):
        q = {"list-type": "2", "prefix": "r1/"}
        if token:
            q["continuation-token"] = token
        code, body = _call("GET", "", query=urllib.parse.urlencode(sorted(q.items()), quote_via=urllib.parse.quote))
        if code != 200 or b"<!DOCTYPE" in body or b"<!ENTITY" in body:
            raise VaultDown(f"answered {code}")
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            raise VaultDown("an unreadable list") from None
        ns = root.tag.partition("}")[0] + "}" if root.tag.startswith("{") else ""
        for c in root.iter(ns + "Contents"):
            try:
                at = datetime.strptime((c.findtext(ns + "LastModified") or "")[:19], "%Y-%m-%dT%H:%M:%S")
            except ValueError:
                continue
            out.append((c.findtext(ns + "Key") or "", at.replace(tzinfo=timezone.utc).timestamp()))
        token = root.findtext(ns + "NextContinuationToken") or ""
        if not token:
            break
    return out
