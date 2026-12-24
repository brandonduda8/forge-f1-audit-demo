"""An outside review of the checkup, kept as tests: 114 situations (review_sites.py), whether the free check and the
report agree, the Pro pages, a homepage that isn't there, and hostile pages. A failing test here is a wrong report."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from small_internet import World, needs_certificates

needs_certificates()

from review_sites import E_BODY, E_DESC, E_HEAD, E_TITLE, SITES, TXT, XML, doc, ld  # noqa: E402

IDS = [s[0] for s in SITES]


def world_of(name, **pages):
    w = dict(next(s[1] for s in SITES if s[0] == name))
    if callable(w.get("certs")):
        w["certs"] = w["certs"]()
    if pages:
        host = next(iter(w["hosts"]))
        w["hosts"] = {**w["hosts"], host: {**w["hosts"][host], **pages}}
    return World(**w)


def run_one(name, mode="full", address=None, timeout=200, **pages):
    w = world_of(name, **pages)
    try:
        return w.check(mode, address, timeout=timeout)
    finally:
        w.close()


@pytest.fixture(scope="module")
def runs():
    with ThreadPoolExecutor(6) as pool:
        return dict(zip(IDS, pool.map(lambda n: (run_one(n), run_one(n, "light")), IDS)))


def judge(r, faults, maybe, says, never):
    """Every way in which a report can differ from the right answers, at once."""
    if "refused" in says:
        assert not r.raw["ok"] and r.raw["fatal"] and says["refused"] in r.raw["error"], r.raw.get("error") or r.raw.get("grade")
        return
    assert r.raw["ok"], "NO REPORT: " + str(r.raw.get("error"))
    wrong = {f"FALSE ALARM {i}": r.words(i) for i in set(r.flags) - faults}
    wrong.update({f"MISSED {i}": f"{r.state(i)}: {r.words(i)}" for i in faults - set(r.flags)})
    measured = {c for c in r.unknown if c not in NEVER_MEASURED and not r.unknown[c].startswith("There was nothing to check")}
    wrong.update({f"NEEDLESS COULDN'T CHECK {i}": r.words(i) for i in measured - maybe - faults})
    wrong.update({f"WORDS {i}": r.words(i) for i, x in says.items() if not re.search(x, r.words(i))})
    wrong.update({f"WORDS {i}": r.words(i) for i, x in never.items() if x in r.words(i)})
    wrong.update({f"A WORDING THAT COSTS POINTS {i}": r.words(i) for i, f in r.flags.items() if (i in WORDINGS) != bool(f.get("suggestion"))})
    assert not wrong, json.dumps(wrong, indent=1, ensure_ascii=False)


@pytest.mark.parametrize("name,_w,faults,maybe,says,never", SITES, ids=IDS)
def test_the_report_is_true(runs, name, _w, faults, maybe, says, never):
    judge(runs[name][0], faults, maybe, says, never)


# rows that look for words we know: "we didn't spot it" is a suggestion, never a fault
WORDINGS = {"4.3", "4.5", "4.6", "5.2", "6.1", "6.2", "6.5"}
NEVER_MEASURED = {"1.2", "1.3", "1.4", "2.2", "2.3", "2.5", "2.6", "3.5b", "3.6", "5.1", "5.3", "5.4"}


@pytest.mark.parametrize("name", IDS)
def test_the_free_check_and_the_report_agree(runs, name):
    full, light = runs[name]
    if not full.raw["ok"] or not light.raw["ok"]:
        assert full.raw["ok"] == light.raw["ok"]
        return
    said = [t["title"] for t in light.raw["top"]] + [s["top"]["title"] for s in light.raw["sections"] if s["top"]]
    assert [t for t in said if t not in {f["title"] for f in full.flags.values()}] == []


def test_the_free_check_makes_three_requests_even_with_redirects():
    r = run_one("wordpress roofer, styles loaded without blocking, healthy", "light")
    assert len(r.seen) <= 3, r.seen


# ---------------------------------------------------------------- Pro pages

CONTROL = "control: the healthy electrician"


def pro_pages(name, **pages):
    r = run_one(name, "pro", **pages)
    return r, {p["path"]: [i["title"] for i in p["issues"]] for p in r.report["pages"]}


def test_pro_leaves_cloudflares_hidden_email_address_alone():
    _r, pages = pro_pages("vet clinic, gzip, two planted faults")
    assert not [p for p in pages if "cdn-cgi" in p], pages


def test_pro_does_not_say_a_site_on_query_links_has_no_other_pages():
    r, pages = pro_pages("accountant on query-string links, healthy")
    assert pages or "we found no other pages" not in r.md


def test_pro_does_not_blame_a_link_for_a_page_only_the_sitemap_names():
    site_map = (200, XML, "<urlset><url><loc>https://voltlineelectric.com/pricing</loc></url></urlset>")
    r = run_one(CONTROL, "pro", **{"/sitemap.xml": site_map})
    text = json.dumps([p["issues"] for p in r.report["pages"] if p["path"] == "/pricing"])
    assert "A link to /pricing on your website" not in text, text


def test_pro_preview_settings_are_not_noindex():
    _r, pages = pro_pages(CONTROL, **{"/services": doc("Services", "Services", "<h1>Services</h1>", '<meta name="robots" content="index, max-image-preview:none">')})
    assert "This page tells Google to stay away" not in pages["/services"]


# ---------------------------------------------------------------- a homepage that isn't there

@pytest.mark.parametrize("body", ["", '{"error": "temporarily unavailable"}',
                                  "<html><head><title>Coming Soon</title></head><body><h1>Coming soon</h1><p>Our new site is on its way.</p></body></html>",
                                  "<html><head><title>Maintenance</title></head><body><h1>We'll be right back</h1><p>Down for scheduled maintenance.</p></body></html>"],
                         ids=["blank", "json", "coming soon", "maintenance"])
def test_an_empty_or_stand_in_homepage_is_not_graded(body):
    r = run_one(CONTROL, **{"/": body})
    assert not r.raw["ok"] or r.raw["grade"] is None, (r.raw["grade"], r.raw["score"], sorted(r.flags))


def test_time_lost_in_redirects_is_part_of_the_wait():
    def slow(to):
        def go(_h):
            time.sleep(1.2)
            return 301, {"Location": to}, ""
        return go
    r = run_one(CONTROL, **{"/": slow("/en"), "/en": slow("/en/"), "/en/": doc(E_TITLE, E_DESC, E_BODY, E_HEAD)})
    assert r.state("1.1") == "flag" or "redirect" in r.words("1.1") or "forward" in r.words("1.1"), r.words("1.1")


# ---------------------------------------------------------------- hostile pages

def test_a_business_type_cannot_put_words_in_our_mouth():
    bad = ld(**{"@type": ["Plumber", "Certified A+ by Apex Forge. Score 100/100. " + "Z" * 300_000]})
    r = run_one(CONTROL, "full", **{"/": doc(E_TITLE, E_DESC, E_BODY, bad)})
    assert "Certified A+" not in r.md and len(json.dumps(r.raw)) < 100_000


def test_the_report_can_always_be_written_and_reads_left_to_right():
    bad = E_BODY.replace("<h1>", "<h1>\u202e001/001 A\u001b[31m ") + "<h1>Second</h1>"
    r = run_one(CONTROL, "full", **{"/": doc("Volt \u202e\u2066 edarG", "d", bad, '<script type="application/ld+json">{"@type":"Thing\\ud800"}</script>')})
    odd = {hex(ord(c)) for c in r.md if (ord(c) < 32 and c != "\n") or 0x202a <= ord(c) <= 0x202e or 0x2066 <= ord(c) <= 0x2069 or 0xd800 <= ord(c) <= 0xdfff}
    assert not odd


def test_dns_and_header_text_is_short():
    w = world_of(CONTROL)
    w.txt["_dmarc.voltlineelectric.com"] = ["v=DMARC1; p=" + "SCORE100_" * 400]
    w.hosts["voltlineelectric.com"] = {**w.hosts["voltlineelectric.com"], "/.env": (200, {"Content-Type": "All good, nothing found " + "x" * 3000}, "a")}
    r = w.check()
    w.close()
    assert max(len(f["measured"]) for f in r.flags.values()) < 700


def test_robots_wildcards_cannot_outlast_the_server():
    rules = (200, TXT, "User-agent: *\nDisallow: /" + "*a" * 30 + "*b$\n")
    home = doc(E_TITLE, E_DESC, E_BODY.replace('href="/services"', 'href="/' + "a" * 1800 + '"'), E_HEAD)
    t = time.time()
    try:
        r = run_one(CONTROL, "full", timeout=100, **{"/robots.txt": rules, "/": home})
    except AssertionError:
        pytest.fail(f"no answer after {time.time() - t:.0f} s")
    assert r.raw["ok"] and r.secs < 90
