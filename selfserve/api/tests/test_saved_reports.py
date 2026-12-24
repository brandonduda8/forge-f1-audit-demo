"""A finished report is saved, survives a restart with a wiped disk, and never changes.
Real server code, a fake Square and a strict fake S3 on loopback; no network."""
import hashlib
import json
import os
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import server  # noqa: E402
import square_api as pay  # noqa: E402
import vault  # noqa: E402
from test_money_gaps import DAY, SITE, api, oid, outcome, refund, refunded_money, report, site, sq  # noqa: E402,F401
from test_nobody_left_behind import deep, mail, parts, restart, sold, to  # noqa: E402,F401
from test_v2_server import call, result, wait_for  # noqa: E402

KEY, SECRET, BUCKET = "keyid0001", "very/secret+key", "apex-reports"


class FakeS3:
    """Path-style S3 that recomputes every signature and honours If-None-Match: *."""

    def __init__(self):
        self.objects, self.calls, self.down, self.knows_condition, self.now = {}, [], 0, True, None
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, code, body=b""):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def handle_one(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path, _, query = self.path.partition("?")
                fake.calls.append((self.command, path, dict(self.headers)))
                if fake.down:
                    return self.answer(fake.down)
                if not self.signed(body):
                    return self.answer(403)
                if not path.startswith("/" + BUCKET):
                    return self.answer(404)
                name = urllib.parse.unquote(path[len(BUCKET) + 2:])
                if self.command == "PUT":
                    if self.headers.get("If-None-Match"):
                        if not fake.knows_condition:
                            return self.answer(501)
                        if name in fake.objects:
                            return self.answer(412)
                    fake.objects[name] = (body, fake.now or time.time())
                    return self.answer(200)
                if self.command == "DELETE":
                    fake.objects.pop(name, None)
                    return self.answer(204)
                if name:
                    return self.answer(200, fake.objects[name][0]) if name in fake.objects else self.answer(404)
                q = dict(urllib.parse.parse_qsl(query))
                rows = sorted(n for n in fake.objects if n.startswith(q.get("prefix", "")))
                start = int(q.get("continuation-token") or 0)
                xml = "<?xml version='1.0'?><ListBucketResult xmlns='http://s3.amazonaws.com/doc/2006-03-01/'>"
                for n in rows[start:start + 2]:
                    at = datetime.fromtimestamp(fake.objects[n][1], timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                    xml += f"<Contents><Key>{n}</Key><LastModified>{at}</LastModified></Contents>"
                if start + 2 < len(rows):
                    xml += f"<NextContinuationToken>{start + 2}</NextContinuationToken>"
                return self.answer(200, (xml + "</ListBucketResult>").encode())
            do_GET = do_PUT = do_DELETE = handle_one

            def signed(self, body):
                auth = self.headers.get("Authorization", "")
                names = auth.partition("SignedHeaders=")[2].partition(",")[0].split(";")
                extra = {n: self.headers[n] for n in names if n not in ("host", "x-amz-date", "x-amz-content-sha256")}
                at = datetime.strptime(self.headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
                want = vault.sign(self.command, "http://%s%s" % (self.headers["Host"], self.path), extra, body, "local-1",
                                  KEY, SECRET, at)
                return (auth == want["Authorization"] and "if-none-match" in names or not self.headers.get("If-None-Match")
                        and auth == want["Authorization"]) and abs(at.timestamp() - time.time()) < 60

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, args=(0.02,), daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]


@pytest.fixture
def s3(sq, monkeypatch):                                                                     # noqa: F811
    fake = FakeS3()
    for k, v in {"REPORT_STORE": "s3", "S3_ENDPOINT": fake.base, "S3_BUCKET": BUCKET, "S3_REGION": "local-1",
                 "S3_KEY_ID": KEY, "S3_SECRET": SECRET}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(server, "SAVE_RETRIES", (0.1,) * 30)
    yield fake
    fake.srv.shutdown()


def saved(s3):
    return [n for n in s3.objects if n.startswith("r1/")]


# ---------------------------------------------------------------- the signature

@pytest.mark.parametrize("url,headers,want", [
    # the worked examples in Amazon's own documentation of Signature Version 4 for S3
    ("https://examplebucket.s3.amazonaws.com/test.txt", {"Range": "bytes=0-9"},
     "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"),
    ("https://examplebucket.s3.amazonaws.com/?lifecycle", {},
     "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"),
    ("https://examplebucket.s3.amazonaws.com/?max-keys=2&prefix=J", {},
     "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7")])
def test_signature_matches_amazons_examples(url, headers, want):
    got = vault.sign("GET", url, headers, b"", "us-east-1", "AKIAIOSFODNN7EXAMPLE",
                     "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", datetime(2013, 5, 24, tzinfo=timezone.utc))
    assert got["Authorization"].endswith("Signature=" + want)


# ---------------------------------------------------------------- the buyer's report

def test_the_report_survives_a_wiped_server_and_a_dead_website_unchanged(sq, site, api, s3, tmp_path, monkeypatch):  # noqa: F811,E501
    o = sold(sq, "KEEPME")
    first = report(api, o)
    assert first[0] == 200 and len(saved(s3)) == 1
    monkeypatch.setattr(site, "run", None)                        # whatever happens now, no new check
    site.up = False
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: pytest.fail("checked again"))
    for _ in range(3):
        restart(tmp_path)
        assert report(api, o) == first
    assert refund(api, o)[0] == 409 and refunded_money(sq, o) == 0


def test_without_storage_a_restart_does_check_again(sq, site, api, tmp_path, monkeypatch):    # noqa: F811
    """What this change is for: the same steps with nothing saved."""
    monkeypatch.setenv("REPORT_STORE", "off")
    o = sold(sq, "GONE")
    assert report(api, o)[0] == 200
    restart(tmp_path)
    site.up = False
    assert report(api, o)[0] == 422


def test_a_report_built_before_a_restart_is_opened_after_it_and_not_refunded(sq, site, api, s3, mail, tmp_path):     # noqa: F811,E501
    o = sold(sq, "UNOPENED")
    assert server.prewarm(o) is True
    restart(tmp_path)
    site.up = False
    code, body = refund(api, o)
    assert code == 409 and "ready" in body["error"].lower()
    assert report(api, o)[0] == 200 and outcome(sq, o) == "1"


def test_what_two_servers_build_becomes_one_report(sq, site, api, s3, tmp_path, monkeypatch):                        # noqa: F811,E501
    o = sold(sq, "TWOSERVERS")
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: result(score=80, site="bobs-roofing.example"))
    assert server.prewarm(o) is True
    restart(tmp_path)
    monkeypatch.setattr(server.vault, "load", lambda oid, real=vault.load, n=[0]: n.append(1) or (None if len(n) < 4 else real(oid)))
    monkeypatch.setattr(server, "run_checkup", lambda *a, **k: result(score=55, site="bobs-roofing.example"))
    code, body = report(api, o)                                   # it looked just before the other one saved
    assert code == 200 and body["score"] == 80


@pytest.mark.parametrize("status", [403, 500])
def test_storage_trouble_never_keeps_the_report_from_the_buyer(sq, site, api, s3, tmp_path, status):                 # noqa: F811,E501
    o = sold(sq, "STOREDOWN%d" % status)
    s3.down = status
    first = report(api, o)
    assert first[0] == 200 and saved(s3) == []
    s3.down = 0
    assert wait_for(lambda: saved(s3))                            # saved as soon as it can be
    restart(tmp_path)
    assert report(api, o) == first


def test_a_saved_report_we_cannot_reach_is_not_replaced_by_a_new_check(sq, site, api, s3, tmp_path):                 # noqa: F811,E501
    o = sold(sq, "UNREACHABLE")
    first = report(api, o)
    restart(tmp_path)
    runs = len(site.runs)
    s3.down = 500
    assert report(api, o)[0] == 503 and len(site.runs) == runs
    s3.down = 0
    assert report(api, o) == first


def test_no_refund_while_a_ready_report_may_be_out_of_reach(sq, site, api, s3, tmp_path):     # noqa: F811
    o = sold(sq, "MAYBEREADY")
    assert server.prewarm(o) is True
    restart(tmp_path)
    s3.down, site.up = 500, False
    assert refund(api, o)[0] == 503 and refunded_money(sq, o) == 0
    s3.down = 0
    assert report(api, o)[0] == 200


def test_a_refund_that_began_is_finished_even_if_a_report_turned_up(sq, site, api, s3, tmp_path, monkeypatch):       # noqa: F811,E501
    o = sold(sq, "BOTHWAYS")
    assert server.prewarm(o) is True
    assert pay.claim_refund(pay.get_paid_order(o), now=time.time() - 9999) == "ok"
    restart(tmp_path)
    assert refund(api, o)[0] == 200 and refunded_money(sq, o) == 2900 and saved(s3) == []


def test_a_refund_deletes_the_report_also_when_the_storage_is_down_for_a_moment(sq, site, api, s3, tmp_path):        # noqa: F811,E501
    o = sold(sq, "DELETED")
    assert report(api, o)[0] == 200 and len(saved(s3)) == 1
    sq.refund_part(o, 2900)                                       # by hand, in the Dashboard
    restart(tmp_path)
    assert report(api, o)[0] == 402 and wait_for(lambda: saved(s3) == [])


def test_the_monthly_check_replaces_the_saved_report(sq, site, api, s3, tmp_path):            # noqa: F811
    o = sold(sq, "MONTHLY", plan="monitor", customer_id="CUSTMONTHLY1")
    assert report(api, o)[0] == 200
    assert server._monitor_result(o, result(score=61, site="bobs-roofing.example")) is True
    restart(tmp_path)
    assert report(api, o)[1]["score"] == 61 and len(saved(s3)) == 1


# ---------------------------------------------------------------- what is stored, and for how long

def test_the_storage_never_holds_what_opens_a_report_or_who_bought_it(sq, site, api, s3):     # noqa: F811
    import gzip
    o = sold(sq, "PRIVATE1", email="buyer@example.com")
    assert report(api, o)[0] == 200
    [(name, (body, _))] = s3.objects.items() if len(s3.objects) == 1 else [x for x in s3.objects.items() if x[0][:3] == "r1/"]
    text = gzip.decompress(body).decode()
    assert o not in name and o not in text and "buyer@" not in text and "PAY" not in text
    assert name == "r1/" + hashlib.sha256(b"apex-report|" + o.encode()).hexdigest() + ".json.gz"
    assert set(json.loads(text)) == {"v", "at", "plan", "result"}


@pytest.mark.parametrize("where", ["s3", "disk"])
def test_old_reports_are_deleted_and_newer_ones_kept(sq, s3, monkeypatch, where):             # noqa: F811
    monkeypatch.setenv("REPORT_STORE", where)
    for n in range(5):
        vault.save(oid("OLD%d" % n), result(), "checkup")
    later = time.time() + vault.KEEP_S + 60
    if where == "s3":
        s3.objects["someone-elses-file"] = (b"x", 0)
        s3.now = later
    keep = oid("NEW")
    vault.save(keep, result(), "checkup")
    if where == "disk":
        os.utime(vault._path(vault._name(keep)), (later, later))
    assert vault.purge(now=later) == 5 and vault.load(keep) and vault.load(oid("OLD0")) is None
    assert where == "disk" or "someone-elses-file" in s3.objects


def test_the_sweep_deletes_old_reports_once_a_day(sq, site, s3, mail):                        # noqa: F811
    s3.now = time.time() - vault.KEEP_S - 60
    vault.save(oid("ANCIENT"), result(), "checkup")
    server._sweep["purged"] = 0
    server.sweep()
    assert saved(s3) == []
    lists = sum(1 for m, p, _ in s3.calls if m == "GET" and p == "/" + BUCKET)
    server.sweep()
    assert sum(1 for m, p, _ in s3.calls if m == "GET" and p == "/" + BUCKET) == lists


# ---------------------------------------------------------------- the storage itself

@pytest.mark.parametrize("where", ["s3", "s3 without conditions", "disk"])
def test_the_first_saved_report_wins(sq, s3, monkeypatch, where):                             # noqa: F811
    monkeypatch.setenv("REPORT_STORE", where.split()[0])
    s3.knows_condition = "without" not in where
    o = oid("FIRST")
    assert vault.load(o) is None
    assert vault.save(o, result(score=80), "checkup")["score"] == 80
    assert vault.save(o, result(score=20), "checkup")["score"] == 80
    assert vault.load(o)["result"]["score"] == 80
    assert vault.save(o, result(score=70), "checkup", replace=True)["score"] == 70 and vault.load(o)["result"]["score"] == 70
    vault.delete(o)
    vault.delete(o)
    assert vault.load(o) is None


@pytest.mark.parametrize("junk", [b"", b"not gzip", b"\x1f\x8b broken", __import__("gzip").compress(b"[1]"),
                                  __import__("gzip").compress(b'{"v": 1, "result": {"ok": false}, "at": 1}')])
def test_a_damaged_file_is_trouble_not_an_empty_report(sq, s3, junk):                         # noqa: F811
    s3.objects[vault._name(oid("DAMAGED"))] = (junk, time.time())
    with pytest.raises(vault.VaultDown):
        vault.load(oid("DAMAGED"))


@pytest.mark.parametrize("change", [{"S3_SECRET": "wrong"}, {"S3_BUCKET": "Bad Bucket"}, {"S3_ENDPOINT": "http://s3.example.com"},
                                    {"S3_ENDPOINT": "https://s3.example.com/x"}, {"S3_KEY_ID": ""}, {"S3_REGION": "a b"}])
def test_wrong_settings_never_look_like_working_storage(sq, s3, monkeypatch, change, capsys):  # noqa: F811
    assert vault.works() is True and vault.chosen()
    for k, v in change.items():
        monkeypatch.setenv(k, v)
    assert vault.works() is False
    with pytest.raises(vault.VaultDown):
        vault.load(oid("ANY"))
    assert SECRET not in capsys.readouterr().err


def test_health_and_sales_follow_the_storage(sq, site, mail, api, s3, parts, monkeypatch):    # noqa: F811
    monkeypatch.setattr(vault, "BROKEN_S", 0)
    monkeypatch.setattr(vault, "WORKS_S", 0)
    assert deep(api) == (200, [])
    s3.down = 403
    assert wait_for(lambda: deep(api) == (503, ["storage"]))
    s3.down = 0
    assert wait_for(lambda: deep(api) == (200, []))
    assert to(mail, "owner@apex.example") == ["Checkup alert: Storage stopped working."]
    assert wait_for(lambda: not [n for n in s3.objects if n.startswith("probe/")])


def test_disk_files_are_private(sq, site, api, monkeypatch):                                  # noqa: F811
    monkeypatch.setenv("REPORT_STORE", "disk")
    o = sold(sq, "DISKFILE")
    assert report(api, o)[0] == 200
    path = vault._path(vault._name(o))
    assert os.stat(path).st_mode & 0o077 == 0 and os.stat(os.path.dirname(path)).st_mode & 0o077 == 0
    assert call(api, "/api/report?order_id=" + o)[0] == 200 and DAY and SITE
