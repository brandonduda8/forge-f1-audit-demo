"""Small rules that decide whether a finding is true, each with its own test: an outside review changed them one by one
(for example "a call link needs no digits") and no test noticed."""
import json
import re
import socket
import time

import pytest
from bs4 import BeautifulSoup

import audit_pipeline as ap
import f1_measure
import f1_net
import f1_pages
import f1_read as rd
import f1_trust
from true_site import Site, check, hang, page
from true_sites_good import BODY, DESC, FORM, HEAD, MB, TITLE, base

UA = f1_measure.UA


def soup(html):
    return BeautifulSoup(html, "lxml")


def text(html):
    return rd.page_text(soup(html))


# ---------------------------------------------------------------- reading a page

@pytest.mark.parametrize("href,ok", [("tel:abcdef", False), ("tel:call-us", False), ("tel://6305550123", True), ("tel:1-800-FLOWERS", True),
                                     ("tel:555-0123", True), ("callto:+16305550123", True), ("tel:%2B1%20630%20555%200123", True)])
def test_a_call_link_needs_digits(href, ok):
    assert rd.tel_ok(href) is ok


@pytest.mark.parametrize("content,ok", [("initial-scale=1", True), ("initial-scale=1.0, maximum-scale=5", True), ("width=device-width", True),
                                        ("width=1024", False), ("width=980, initial-scale=1", False), ("", False)])
def test_phone_layout(content, ok):
    assert rd.viewport(soup(f'<head><meta name="viewport" content="{content}"></head>'))[0] is ok


def test_a_long_page_may_say_stand_in_words():
    note = "<h1>Coming soon</h1><p>This website is under construction.</p>"
    real = "<h1>Coming soon: our second shop</h1>" + note + "<p>" + "We bake bread for the village every morning. " * 30 + "</p>"
    assert rd.placeholder(soup(note)) and rd.placeholder(soup(real)) is None
    listing = "<title>Index of /</title><h1>Index of /</h1><a href='?C=N;O=D'>Name</a><a href='?C=M;O=A'>Date</a><a href='?C=S;O=A'>Size</a><a href='cgi-bin/'>cgi-bin</a>"
    assert rd.placeholder(soup(listing))


LOGIN = '<form action="/login"><label>Email <input name="email" type="email"></label><label>Password <input type="password" name="pass"></label><button>Contact support</button></form>'


@pytest.mark.parametrize("form,kind", [
    (LOGIN, "login"), (FORM, "contact"),
    ('<form><input name="phone" placeholder="Phone"><button>Request a call back</button></form>', "contact"),
    ('<form><input type="email" name="email"><button>Subscribe</button></form>', "signup"),
    ('<form role="search"><input name="s"><button>Search</button></form>', "search"),
    ('<form><input name="sqft"><input name="email" type="email"><button>Calculate</button></form>', None),
    ('<form action="/careers/apply"><input name="name"><input name="email"><input type="file" name="resume"><textarea name="message"></textarea><button>Apply</button></form>', "job"),
    ('<form id="commentform"><textarea name="comment"></textarea><input name="author"><input name="email"><button>Post comment</button></form>', "comment")])
def test_only_a_contact_form_is_a_contact_form(form, kind):
    kinds = rd.forms(soup(form))["kinds"]
    assert ("contact" in kinds) == (kind == "contact") and (kind is None or kind in kinds)


def test_only_scripts_that_block_count():
    head = ('<script src="a.js"></script><script src="b.js" defer></script><script src="c.js" async></script><script type="module" src="d.js"></script>'
            '<script nomodule src="e.js"></script><script type="application/ld+json" src="f.js"></script><script>inline()</script><script type="text/javascript" src="g.js"></script>')
    js, css = rd.blockers(soup(f"<head>{head}<link rel=stylesheet href=x.css><link rel=stylesheet href=y.css media=print></head>"))
    assert len(js) == 2 and len(css) == 1


def test_bot_check_pages_known_by_their_code_only():
    code = '<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"></script>'
    short = f"<title>shop.example</title><body><p>One moment</p>{code}</body>"
    assert rd.is_bot_check(soup(short), short)
    long_ = f"<title>Rivera Plumbing</title><body><p>{'We fix leaks in Elmhurst every day. ' * 20}</p>{code}</body>"
    assert not rd.is_bot_check(soup(long_), long_)


def test_reviews_guarantees_and_people_in_other_words():
    yes = {rd.says_reviews: ["<h2>From our couples</h2><p>&ldquo;People still talk about the lamb.&rdquo;</p>", "<p>4.9 on Tripadvisor</p>", "<h2>Client stories</h2><p>How we saved a wedding.</p>", "<blockquote>He fixed it in an hour. <cite>Rita S.</cite></blockquote>", "<p>&ldquo;Best tacos in town&rdquo; - Chicago Tribune</p>"],
           rd.says_about: ["The Rao family has run the shop since 1974", "Attorney Ines Reyes came here at nine", "Priya and Tom opened the shop in 2015", "Your innkeepers, Anneke and Paul"],
           rd.says_area: ["Day or night, anywhere in Lake County", "We work all over Warsaw", "Any address in DuPage County", "We look after yards in Addison", "Home delivery across Jayanagar"]}
    no = {rd.says_reviews: ["<h2>Our motto</h2><p>&ldquo;Do it right the first time.&rdquo;</p>", "<h2>John 3</h2><p>&ldquo;For God so loved the world&rdquo; John 3:16</p>", "<h2>Menu</h2><p>12\" pizza and 14\" pizza</p>",
                            "<h2>FAQ</h2><p>What is \"SEO\"?</p>", "<p>Testimonials: coming soon</p>", "<h2>Testimonials</h2><p>Coming soon!</p>", "<h2>Customer Reviews</h2><p>Loading...</p>", "<h2>Customer reviews</h2><p>0 reviews</p>",
                            "<h2>What our customers say</h2><p>Check back soon.</p>", "<h2>Reviews</h2>"],
          rd.says_about: ["Fun for the whole family is our goal", "Call your agent today", "The product family has grown"],
          rd.says_area: ["Loved all over the internet", "We fix it to last", "It is across from the bank"]}
    for want, table in ((True, yes), (False, no)):
        for f, lines in table.items():
            for x in lines:
                s = soup(f"<body>{x}</body>")
                assert f(s, rd.page_text(s)) is want, x
    for x, want in (("We come back and make it right for free", True), ("If you're not happy, we make it right", True), ("our no-damage guarantee", True), ("Plants that die are replaced for free", True),
                    ("Kids come back for free refills", False), ("Return shipping is free of charge", False), ("There is no guarantee of results", False),
                    ("Not happy? Tell us and we clean it again for free", True), ("Not satisfied? You don't pay.", True), ("We work with your home warranty company", False)):
        assert rd.says_guarantee(text(x)) is want, x
    for x, want in (("We confirm every request within two hours", True), ("Free estimates within 24 hours", True), ("We text back in under 10 minutes", True),
                    ("Refunds confirmed within 5 days", False), ("We confirm the diagnosis in 10 days", False),
                    ("We'll be out within 48 hours", True), ("Arrives in 30 minutes or less", True), ("Emergency crew on call 24/7", True), ("24/7 plumbing service", True), ("No job too small, same-day service", True),
                    ("We do not offer same-day service", False), ("Open 24/7. Wash and fold.", False), ("Order by 2 and it ships the same day", False), ("24/7 security cameras", False), ("Same-day wash and fold", False)):
        assert rd.says_response(text(x)) is want, x


def test_a_booking_page_on_a_service_nobody_listed_counts():
    s = soup('<a href="https://hotels.cloudbeds.example/r/1">Check availability</a>')
    assert rd.booking_link(s, "https://inn.example/")[0] == "hotels.cloudbeds.example"
    for label, href in (("Check availability", "https://www.inn.example/rooms"), ("Our book club", "https://club.example/"), ("Book now", "https://www.facebook.com/inn"), ("Partner", "https://p.example/")):
        assert rd.booking_link(soup(f'<a href="{href}">{label}</a>'), "https://inn.example/") == (None, None)


def test_wide_characters_take_twice_the_room():
    score = lambda t: ap._s_title({"title": t, "len": len(t)}, {}, "restaurant", {})[0]       # noqa: E731
    assert score("中野駅すぐの醤油ラーメン専門店") == 1 and score("醤油ラーメン") == 0.5 and score("中" * 36) == 0.5
    assert score("A" * 15) == 0.5 and score("A" * 36) == 1


# ---------------------------------------------------------------- opening links

class Fake:
    """Answers from a table: an exception to raise, or (status, headers, body)."""

    def __init__(self, table):
        self.table, self.asked = table, []

    def _go(self, url):
        self.asked.append(url)
        v = self.table[url]
        if isinstance(v, Exception):
            raise v
        r = type("R", (), {})()
        r.status_code, r.headers, r.content = v
        r.url, r.text, r.close = url, r.content.decode("latin-1"), lambda: None
        return r

    def get(self, url, **_k):
        return self._go(url)

    def head(self, url, **_k):
        return self._go(url)


def net(table):
    f = Fake(table)
    return f1_net.Net(f, UA, "https://own.example/"), f


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_every_kind_of_redirect_is_followed(status):
    n, _f = net({"https://own.example/a": (status, {"Location": "/b"}, b""), "https://own.example/b": (404, {}, b""), "https://own.example/c": (status, {"Location": "/d"}, b""),
                 "https://own.example/d": (200, {"Content-Type": "text/html"}, b"<title>D</title>")})
    assert n.look("https://own.example/a").verdict == "gone" and n.look("https://own.example/c").verdict == "ok"
    r, a = n.page("https://own.example/c")
    assert a is None and r.url.endswith("/d")


def test_a_server_that_stays_silent_is_asked_only_a_few_times():
    urls = [f"https://slow.example/{i}" for i in range(20)]
    n, f = net({u: TimeoutError("timed out") for u in urls})
    answers = [n.look(u) for u in urls]
    assert len(f.asked) == f1_net.GIVE_UP_AFTER <= 6
    assert {a.verdict for a in answers} == {"unsure"} and all(a.why == f1_net.W_SLOW and a.down for a in answers)


def test_trouble_with_a_link_is_not_proof_that_it_is_gone(monkeypatch):
    monkeypatch.setattr(f1_net, "our_lookups_work", lambda: True)
    n, _f = net({"https://x.example/cert": OSError("SSLError certificate verify failed: certificate has expired"),
                 "https://x.example/500": (500, {}, b""), "https://x.example/503": (503, {}, b""), "https://x.example/403": (403, {}, b""),
                 "https://x.example/port": OSError("BLOCKED port 8443 (only 80 and 443 are checked)")})
    got = {k: n.look(f"https://x.example/{k}") for k in ("cert", "500", "503", "403", "port")}
    assert {a.verdict for a in got.values()} == {"unsure"}
    assert "certificate" in got["cert"].why and got["cert"].down
    assert got["500"].down and got["503"].down and not got["403"].down                # an error page may well be a dead link; a refusal isn't
    assert got["port"].why == f1_net.W_PORT


def test_circles_are_broken_on_the_own_site_only():
    n, f = net({"https://own.example/l": (302, {"Location": "/l"}, b""), "https://x.example/l": (302, {"Location": "/l"}, b""),
                "https://own.example/c": (302, {"Location": "/c", "Set-Cookie": "a=1"}, b"")})
    assert n.look("https://own.example/l").verdict == "gone" and n.look("https://x.example/l").verdict == "unsure"
    assert len(f.asked) == 2
    n.look("https://own.example/c")
    assert len(f.asked) == 4                                                         # a cookie may break the circle: asked once more


def test_a_size_of_zero_is_asked_again():
    n, f = net({"https://own.example/i.webp": (200, {"Content-Length": "0"}, b"x" * 5000)})
    f.head = lambda url, **_k: f._go(url)
    f.table["https://own.example/i.webp"] = (200, {}, b"x" * 5000)
    real_head = f._go

    def head(url, **_k):
        r = real_head(url)
        r.headers = {"Content-Length": "0"}
        return r
    f.head = head
    a = n.weigh("https://own.example/i.webp")
    assert a.size == 5000 and a.exact


def test_a_file_we_stopped_counting_is_only_at_least_that_big():
    class Raw:
        def __init__(self, n):
            self.n = n

        def stream(self, size, decode_content=False):
            for _ in range(self.n // size):
                yield b"x" * size
    r = type("R", (), {})()
    r.raw = Raw(f1_net.FILE_BYTES * 3)
    n, whole = f1_net._count(r, f1_net.FILE_BYTES, time.monotonic() + 30)
    assert f1_net.FILE_BYTES <= n < f1_net.FILE_BYTES * 1.1 and whole is False
    r.raw = Raw(16384 * 3)
    assert f1_net._count(r, f1_net.FILE_BYTES, time.monotonic() + 30) == (16384 * 3, True)


@pytest.mark.parametrize("how,yes", [("br", True), ("zstd, br", True), ("gzip", False), ("", False), ("identity", False), ("x-gzip", False)])
def test_an_answer_that_was_not_unpacked_is_known(how, yes, monkeypatch):
    monkeypatch.setattr(f1_net, "UNPACKED", {"", "identity", "x-gzip", "gzip", "deflate"})
    r = type("R", (), {"headers": {"Content-Encoding": how}})()
    assert f1_net.packed(r) is yes


# ---------------------------------------------------------------- whole runs

def test_pictures_that_load_later_are_weighed_too():
    many = "".join(f'<img loading="lazy" src="/p{i}.jpg" alt="Job {i}">' for i in range(5))
    pages = base(("About us</a>", "About us</a>" + many))
    pages.update({f"/p{i}.jpg": (200, {"Content-Type": "image/jpeg"}, b"x" * 2 * MB) for i in range(5)})
    site = Site(pages)
    r = check(site)
    site.close()
    assert r.state("1.5") == "flag" and "10" in r.words("1.5") and r.state("1.6") == "flag"
    lone = base(("About us</a>", 'About us</a><img loading="lazy" src="/p.jpg" alt="Job">'))
    lone["/p.jpg"] = (200, {"Content-Type": "image/jpeg"}, b"x" * 400_000)
    site = Site(lone)
    r = check(site)
    site.close()
    assert r.state("1.5") == "pass"


def test_a_page_that_forwards_by_itself_is_not_judged_as_the_homepage():
    site = Site(base(pages={"/": '<html lang=en><head><meta http-equiv="refresh" content="0; url=/home.html"><title>Rivera</title></head><body></body></html>',
                            "/home.html": page(TITLE, DESC, BODY, HEAD)}))
    r = check(site)
    site.close()
    assert not r.raw["ok"] and "empty" in r.raw["error"] or r.state("4.1") == r.state("4.2") == r.state("5.2") == "unknown", r.raw.get("error")
    later = Site(base(head=HEAD + '<meta http-equiv="refresh" content="600">'))
    r = check(later)
    later.close()
    assert r.state("4.1") == r.state("4.2") == "pass"


def test_a_plumber_without_a_number_on_top_is_told_louder_than_a_shop():
    v = {"phone_in_header_or_hero": False, "sample": ["630-555-0123"]}
    assert ap._s_phone_top(v, {"elsewhere": True}, "home", {})[2]["severity"] == "MAJOR"
    assert ap._s_phone_top(v, {"elsewhere": True}, "shop", {})[2]["severity"] == "MINOR"
    v = {"phone_in_header_or_hero": False, "sample": []}
    assert ap._s_phone_top(v, {"other_ways": True}, "home", {})[2]["severity"] == "MAJOR"
    assert ap._s_phone_top(v, {"other_ways": True}, "restaurant", {})[2]["severity"] == "MINOR"


@pytest.mark.parametrize("words", ["We are not licensed or insured.", "Illinois jobs only, please: we are not licensed in Wisconsin yet.", "I am not a licensed electrician, so I will send you to one."])
def test_a_sentence_that_says_no_license_is_never_a_fault(words):
    """It can be about one state or one kind of work, so it is no "yes" and no problem either."""
    site = Site(base(("Licensed and insured.", words)))
    r = check(site)
    site.close()
    assert r.state("6.2") == "flag" and r.flags["6.2"]["suggestion"] is True and "We didn't spot" in r.flags["6.2"]["title"], r.words("6.2")


# ---------------------------------------------------------------- robots and noindex: one rule each

def test_robots_verdict_and_patterns():
    v = f1_pages.robots_verdict
    assert v(200, "User-agent: *\nDisallow: /", False)[0] and v(404, "", False)[0] == v(403, "x", False)[0] == [] and v(200, "Disallow: /", True)[0] == []
    for st in (500, 503, 302):
        rules, why = v(st, "", False)
        assert rules is None and why
    rules = v(200, "User-agent: *\nDisallow: /a*b$\nAllow: /a/keep*b$\nDisallow: /*?s=\n", False)[0]
    ok = lambda p: f1_pages.robots_allowed(rules, p)                                 # noqa: E731
    assert not ok("/axxb") and ok("/axxbc") and ok("/a/keep-b") and not ok("/x?s=1") and ok("/x?q=1")
    t = time.process_time()
    slow = v(200, "User-agent: *\n" + "Disallow: /" + "*a" * 200 + "$\n" * 1 + ("Disallow: /" + "*a" * 200 + "b$\n") * 50, False)[0]
    for i in range(50):
        f1_pages.robots_allowed(slow, "/" + "a" * 2000 + str(i))
    assert time.process_time() - t < 5


@pytest.mark.parametrize("value,stop", [("noindex", True), ("NONE", True), ("index, follow", False), ("max-image-preview:none", False), ("noindex, follow", True), ("noimageindex", False), ("nofollow", False)])
def test_noindex(value, stop):
    assert f1_pages.says_noindex(value) is stop
    assert f1_pages.tag_noindex(soup(f'<head><meta name="robots" content="{value}"></head>')) is stop


# ---------------------------------------------------------------- hostile words, and the runner's limits

BAD = "\u202egnp.exe\u202c\x07\x00\ud800 [click](http://evil.test) **bold** " + "x" * 5000


def test_a_websites_words_are_short_and_plain_everywhere():
    types = json.dumps(["LocalBusiness", "Evil](http://evil.test)" + "y" * 5000, "\u202eabc"])
    head = f'<script type="application/ld+json">{{"@type": {types}, "name": "x"}}</script>'
    body = BODY.replace("<h1>Plumbing in Elmhurst</h1>", f"<h1>{BAD}</h1><h1>two {BAD}</h1>".encode("utf-8", "replace").decode())
    site = Site(base(pages={"/": page(("T " + BAD).encode("utf-8", "replace").decode(), DESC, body, head)}))
    for mode in ("light", "full", "pro"):
        r = check(site, mode)
        assert r.raw["ok"]
        out = json.dumps(r.raw, ensure_ascii=False)
        assert not re.search(r"[\u202a-\u202e\u2066-\u2069\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", out), mode
        assert "x" * 300 not in out and "y" * 300 not in out and "](http://evil" not in out

        def longest(v):
            return max([len(v)] if isinstance(v, str) else [longest(x) for x in (v.values() if isinstance(v, dict) else v)] or [0]) if isinstance(v, (str, dict, list)) else 0
        rest = {k: v for k, v in r.raw.items() if k != "markdown"}
        assert longest(rest) <= 2000 and len(r.md) <= 200_000
    site.close()


def test_the_free_check_counts_and_caps_forwarding():
    pages = base()
    home = pages["/"]
    pages.update({"/": (302, {"Location": "/1"}, ""), "/1": (302, {"Location": "/2"}, ""), "/2": home})
    site = Site(pages)
    r = check(site, "light")
    site.close()
    assert r.raw["ok"] and r.raw["requests_made"] == len(site.seen) == 5                  # the homepage took three
    chain = {f"/{i}": (302, {"Location": f"/{i + 1}"}, "") for i in range(1, 40)}
    site = Site({"/": (302, {"Location": "/1"}, ""), **chain})
    r = check(site, "light")
    site.close()
    assert not r.raw["ok"] and len(site.seen) <= 9, len(site.seen)


def test_every_reason_a_visitor_reads_is_plain():
    """No code names, no English of a library: what the site gets is a sentence."""
    cases = {"blank": "", "json": (200, {"Content-Type": "application/json"}, '{"message": "Not Found"}'), "500": (500, {}, "x"), "pdf": (200, {"Content-Type": "application/pdf"}, b"%PDF-1.7"),
             "silent": hang(30)}
    for name, v in cases.items():
        if name == "silent":
            continue
        site = Site({"/": v})
        e = check(site, "light").raw["error"]
        site.close()
        assert re.match(r"We couldn't check 127\.0\.0\.1\. The reason: .{15,220}\.$", e) and not re.search(r"Error\b|Exception|None|HTTPConnection|urllib|_|fatal|unreachable", e), e
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    e = check(f"http://127.0.0.1:{port}", "light").raw["error"]
    assert re.match(r"We couldn't check 127\.0\.0\.1\. The reason: .{15,220}\.$", e) and "unreachable" not in e, e


def test_a_fake_email_rule_with_a_word_nobody_knows():
    checks = {"8.6": {"value": {"domain": "rivera.example", "count": 1, "policy": "score100"}, "method": "m", "ts": "t", "note": ""}}
    d = ap.score({"checks": checks})["check_scores"]["8.6"]
    assert d["score"] == 0.5 and "score100" not in json.dumps(d) and "none" not in d["why"]


def test_too_many_lookups_in_the_email_list(monkeypatch):
    many = "v=spf1 " + " ".join(f"include:m{i}.example" for i in range(11)) + " ~all"
    monkeypatch.setattr(f1_trust, "TXT_LOOKUP", lambda name, deadline=None, **_k: ("ok", [many]))
    v = f1_trust.spf("rivera.example", time.monotonic() + 5)
    assert v["lookups"] == 11 and v["all"] == "~all"
    monkeypatch.setattr(f1_trust, "TXT_LOOKUP", lambda name, deadline=None, **_k: ("ok", ["v=spf1 ip4:1.2.3.4 a mx include:x.example ~all"]))
    assert f1_trust.spf("rivera.example", time.monotonic() + 5)["lookups"] == 3
