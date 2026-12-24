"""Every line of the report: plain words, short sentences, no promises, and nothing a website can fake.

The texts are checked twice: all of them straight from the tables and scorers, and as they come out of real
runs over small test websites (free, full and Pro)."""
import json
import os
import re
import sys
import types
from concurrent.futures import ThreadPoolExecutor

import pytest

import audit_pipeline as ap
import f1_net
import f1_pages
import f1_trust
from conftest import ROOT
from plain_words import OVERCLAIM, grade, jargon, longest, outside_brackets, sentences
from true_site import Site, check, page
from true_sites_good import GOOD, TITLE, base, raw

SITES = os.path.join(ROOT, "selfserve", "api", "tests", "fixture-sites")


def problems(text, where=""):
    """What an owner would trip over in this text."""
    out = []
    if jargon(text):
        out.append(f"jargon {jargon(text)}")
    if longest(text)[0] > 30:
        out.append(f"{longest(text)[0]} words in one sentence: {longest(text)[1]}")
    if "!" in text:
        out.append("exclamation mark")
    if re.search(r"\u2014|\u2013| -- ", text):
        out.append("dash")
    if OVERCLAIM.search(text) and "6.5" not in where:             # 6.5 is the check for a guarantee
        out.append("overclaim " + OVERCLAIM.search(text).group(0))
    if re.search(r"\bcolour|\blicence|\bcentre\b", text):
        out.append("not American English")
    return [f"{where}: {o} | {text}" for o in out]


def finding_text(f):
    steps, ask = ap.split_todo(f["fix"])
    return " ".join((f["title"] + ".", f["measured"], f["why"], steps, ask, f["effort"]))


# ---------------------------------------------------------------- the tables

def test_every_finding_has_steps_a_message_and_a_time():
    for key, (sev, title, effort, fix) in list(ap.FIXES.items()) + [("/".join(map(str, k)), v) for k, v in ap.FIX_AT.items()]:
        steps, ask = ap.split_todo(fix)
        assert sev in ap.SEVERITY_WORDS and steps and ask, key
        assert ask.endswith(".") and '"' not in ask, (key, "one message, ready to send")
        assert ap.effort_minutes(effort) <= 240, key
        assert not problems(" ".join((title + ".", steps, ask, effort)), key)
    for (_s, title, _e, _f), d in [(ap.FIXES[c], c) for c in ("4.3", "4.5", "4.6", "5.2", "6.1", "6.2", "6.5")]:
        assert title.startswith("We didn't spot"), d
    assert set(ap.HEADER_DOES) == set(f1_trust.OTHER_HEADERS) and not problems(" ".join(ap.HEADER_DOES.values()) + " " + ap.SUGGESTION_LINE + ap.NO_COST)
    assert set(ap.IMPACT) == set(ap.LABELS) == set(ap.FIXES) == set(ap.LOOK)
    for table in (ap.IMPACT, ap.LABELS, ap.GRADE_LINES, ap.CAT_LINES, ap.SECTION_LINES, ap.SEVERITY_WORDS):
        for k, text in table.items():
            assert not problems(text, k)


def test_what_we_can_not_check_says_what_why_and_how_to_look():
    for cid, label, why in ap.NOT_MEASURED:
        assert not problems(f"{label}. {why}", cid)
        assert why.startswith("We would ") and "only reads" in why or "has no screen" in why, cid
        assert "To check it yourself" in why, cid
    for cid, (look, yourself) in ap.LOOK.items():
        assert look.startswith("We ") and look.endswith("."), cid
        assert not problems(ap.not_checked(cid, "our checker hit its time or request limit before this check"), cid)


def test_reasons_from_every_part_of_the_checker_are_in_plain_words():
    import f1_measure
    import f1_read
    reasons = [getattr(f1_net, n) for n in dir(f1_net) if n.startswith("W_")] + [f1_net.refused_words(s) for s in (401, 403, 418, 503)]
    reasons += list(f1_measure.LIGHT_SKIPPED.values()) + [f1_measure.R_LANGUAGE, f1_measure.R_TIME, ap.R_TOO_LITTLE] + list(ap.CAUSES)
    reasons += [v for n, v in vars(f1_pages).items() if n.startswith("R_")] + [f1_pages.r_refused(403)]
    runner = open(os.path.join(ROOT, "selfserve", "api", "runner.py"), encoding="utf-8").read()
    for r in ("the free check confirms HTTPS but does not inspect the certificate", "the run reached its time or request limit before this check finished"):
        assert r in runner and r in ap.CAUSES                                    # said there, translated here
    codes = re.findall(r'"code": "(\w+)"', open(f1_read.__file__, encoding="utf-8").read())
    assert set(codes) == set(f1_pages.LIMITS)
    for r in reasons + list(f1_pages.LIMITS.values()):
        assert not problems(ap.not_checked("6.6", r), "reason")
        assert not problems("We can't give your website a fair check: " + ap.plain_cause(r) + ".", "error")
        assert not ap.not_checked("6.6", r).count(".."), r


# ---------------------------------------------------------------- every scorer, for every kind of business

def _evidence():
    """[(check, value, facts, more evidence)]: at least one of every sentence the scorers can say."""
    link = {"url": "https://x.example/gone", "status": 404}
    kinds = {"kinds": [], "phone": True, "contact": {"state": "ok"}}
    links = {"total": 9, "picked": 9, "outside_opened": 2, "outside": 2, "left_alone": 1}
    unsure = {"url": "https://x.example/a", "why": f1_net.W_SLOW, "down": True, "there": False}
    mb = 1024 * 1024
    out = [("1.1", ms, {"tries": t}, {}) for ms, t in ((200, 1), (900, 3), (2100, 3))]
    for total, extra in ((9000, {}), (3 * mb, {"unknown": 2, "why": f1_net.W_ROBOTS}), (9 * mb, {"late_bytes": 4 * mb, "late_unknown": 1, "why": f1_net.W_TIME}), (9000, {"unknown": 1})):
        out.append(("1.5", {"est_total_bytes": total, "html_bytes": 900, "n_resources": 7}, extra, {}))
    out += [("1.6", {"n_images": 3, "images_over_500k": b}, {"unknown": u, "why": f1_net.refused_words(403)}, {})
            for b, u in (([], 0), ([], 2), ([{"url": "https://cdn.example/a b.jpg", "bytes": mb}], 0), ([{"url": "/x.jpg", "bytes": 4 * mb}] * 2, 0))]
    out += [("1.6", {"n_images": n, "images_over_500k": []}, {}, {}) for n in (0, 1)]
    out += [("1.7", {"sync_scripts": a, "blocking_stylesheets": b}, {}, {}) for a, b in ((0, 0), (1, 3), (2, 1), (9, 20))]
    out += [("2.1", v, {}, {}) for v in (True, False)]
    out += [("2.4", ["tel:1"], {}, {}), ("2.4", [], {"phones": ["630 555 0123"], "dead": 1}, {}), ("2.4", [], {"dead": 1}, {}), ("2.4", [], {}, {})]
    out += [("3.1", {"title": t, "len": len(t)}, {}, {}) for t in ("", "Home", "Joe's Bar", "x" * 90, "Flower Shop in Lombard | Petal")]
    out += [("3.2", {"description": "", "len": n}, {}, {}) for n in (0, 20, 120, 300)]
    out += [("3.3", {"h1_count": n, "h1s": ["One", "Two", "Three"][:n]}, {}, {}) for n in range(4)]
    out += [("3.4", v, {"unreadable": u}, {}) for v, u in ((["Plumber"], 0), (["WebSite"], 0), ([], 1), ([], 0))]
    out += [("3.5-linked", v, {"how": h}, {}) for v, h in ((True, "map"), (True, "link"), (False, None))]
    out += [("3.7", {"https": True, "cert": {"valid": True}}, {}, {}), ("3.7", {"https": True, "cert": None}, {}, {}), ("3.7", {"https": False}, {"https_works": True}, {}),
            ("3.7", {"https": False}, {"https_works": False}, {}), ("3.7", {"https": False}, {}, {}), ("3.7", {"https": False}, {"given": "http://x.example/"}, {"mode": "light"})]
    out += [("3.7", {"https": False}, {}, {"https_error": e}) for e in ("expired", "wrong name", "unverified", "broken")]
    out += [("3.8", {"robots": r, "sitemap_xml": s}, f, {}) for r, s, f in (
        (200, 200, {"found": "https://x.example/sitemap.xml"}), (200, 404, {}), (404, 404, {}), (200, None, {}), (None, 404, {}), (200, 404, {"skipped": True}),
        (200, 404, {"named": ["https://x.example/m.xml"]}), (200, 200, {"blocked": ["robots.txt"]}), (200, 200, {"blocked": ["noindex"]}))]
    out += [("4.1", {"phone_in_header_or_hero": h, "sample": s}, f, {}) for h, s, f in (
        (True, ["630 555 0123"], {}), (True, [], {}), (False, ["1"], {"elsewhere": True}), (False, [], {"elsewhere": True}), (False, [], {"other_ways": True}), (False, [], {"x": 1}), (False, [], {"address": True}), (False, [], {"later": True}))]
    out += [("4.2", {"n_forms": 0, "forms": []}, {**kinds, **f}, {}) for f in (
        {"kinds": ["contact"]}, {"service": "Jotform"}, {"booking": "Calendly"}, {"elsewhere": "https://x.example/c"}, {"frame": True}, {"kinds": ["signup"]}, {"kinds": ["search"], "phone": False},
        {"contact": {"state": "unread"}}, {"contact": {"state": "unsure", "why": f1_net.W_REFUSED}}, {"contact": {"state": "outside"}}, {"contact": {"state": "ok", "limited": {"reason": f1_pages.LIMITS["javascript"]}}})]
    out += [("4.3", {"pages_checked": list("abcde")[:n], "pages_with_cta": list("abcde")[:g]}, {"judged": n}, {}) for n, g in ((0, 0), (1, 0), (1, 1), (5, 5), (5, 2), (5, 1), (5, 0))]
    out += [("4.4", {"contact_links": [], "form_or_tel_on_target": False}, {"contact": c, **f}, {}) for c, f in (
        ({"state": "gone", "target": "/c"}, {}), ({"ok": 1, "target": "/c"}, {}), ({"state": "service", "service": "Calendly"}, {}), ({}, {"home_form": 1, "home_tel": 1}),
        ({"state": "unsure", "target": "/c", "why": f1_net.W_HOPS}, {}), ({"state": "outside"}, {}), ({"frame": True, "target": "/c"}, {}), ({"state": "ok", "target": "/c"}, {}), ({"state": "none"}, {}))]
    out += [("4.6", {"hours_stated": h, "service_area_stated": a}, {"address": False, "hours_link": k}, {}) for h in (True, False) for a in (True, False) for k in (True, False)]
    out += [(c, v, {"where": "on your homepage and the 4 other pages we read", "drawn": d}, {}) for c in ("4.5", "5.2", "6.1", "6.2", "6.5") for v, d in ((True, False), (False, False), (False, True))]
    out += [("6.3", {"n_images": n, "known_stock_urls": s}, {}, {}) for n, s in ((0, []), (3, []), (3, ["/shutterstock_1.jpg"]), (3, ["/a.jpg", "/b.jpg"]))]
    out += [("6.4", v, {}, {}) for v in ({"facebook.com": "x"}, {})]
    out += [("6.6", {"checked": n, "broken": b}, {**links, **f}, {}) for n, b, f in (
        (9, [], {}), (4, [], {"unsure": [unsure] * 5}), (4, [], {"unsure": [dict(unsure, down=False)] * 5}), (8, [], {"unsure": [dict(unsure, down=False, there=True)]}),
        (9, [link], {}), (9, [link, link, {"url": "https://x.example/a.png", "status": 404, "kind": "picture"}], {}), (9, [{"url": "http://closed.example/", "status": "the website name does not exist"}], {}),
        (0, [], {"total": 0, "picked": 0, "outside_opened": 0}), (0, [], {"unsure": [dict(unsure, why=f1_net.W_ROBOTS)], "outside_opened": 0}), (0, [], {"total": 0, "picked": 0}))]
    out += [("7.1", {"n_images": 5, "missing_alt": m}, {}, {}) for m in (0, 1, 5)]
    out += [("7.2", {"n_fields": 3, "unlabeled": m, "examples": ["email"][:m]}, {}, {}) for m in (0, 1, 3)]
    out += [("7.3", {"n_headings": n, "n_skips": k, "skips": ["h2 to h4"][:k]}, {}, {}) for n, k in ((0, 0), (5, 1), (5, 0))]
    out += [("7.4", {"lang": g, "valid": ok}, {}, {}) for g, ok in (("en", True), ("es-MX", True), ("eo", True), ("", False), ("english please", False))]
    out += [("7.5", {"n_pairs": 4, "below_3": a, "below_4_5": b, "examples": [{"ratio": 1.4}][:b]}, {}, {}) for a, b in ((0, 0), (0, 1), (1, 2))]
    out += [("8.1", {"present": p, "max_age": m}, {}, {}) for p, m in ((False, None), (True, 0), (True, 86400), (True, 31536000))]
    out += [("8.2", {"present": list(f1_trust.OTHER_HEADERS[:n]), "missing": list(f1_trust.OTHER_HEADERS[n:])}, {}, {}) for n in range(5)]
    out += [("8.3", {"days_left": d, "expires": "2027-01-10T00:00:00", "lifetime_days": 90, "left_share": d / 90}, {}, {}) for d in (1, 12, 60)]
    out += [("8.4", {"checked": ["/.env"], "exposed": [{"path": p, "type": "x"} for p in e]}, {}, {}) for e in ([], ["/.env"], ["/.env", "/.git/HEAD"])]
    out += [("8.5", {"domain": "x.example", "count": n, "all": a}, {}, {}) for n, a in ((0, None), (1, "~all"), (1, None), (1, "+all"), (1, "?all"), (2, "-all"))]
    out += [("8.6", {"domain": "x.example", "count": n, "policy": q}, {}, {}) for n, q in ((0, None), (1, "none"), (1, None), (1, "reject"), (1, "quarantine"))]
    out += [("8.7", {"found": True, "selector": "google"}, {}, {})]
    # the rarer ones: hidden and unknown numbers, chat buttons, forms drawn by a program, forwarding, odd email settings
    out += [("2.4", [], f, {}) for f in ({"hidden": 1}, {"chat": True, "phones": ["+52 998 555 0142"]}, {"maybe": True})]
    out += [("4.1", {"phone_in_header_or_hero": False, "sample": s}, f, {}) for s, f in (([], {"hidden": True}), ([], {"maybe": True}), (["630 555 0123"], {"elsewhere": True}))]
    out += [("3.1", {"title": t, "len": len(t)}, {}, {}) for t in ("\u9eba" * 6, "\u9eba" * 40)] + [("3.2", {"description": "\u9eba" * n, "len": n}, {}, {}) for n in (10, 80, 140)]
    out += [("4.2", {"n_forms": 1, "forms": []}, {**kinds, **f}, {}) for f in (
        {"drawn": True}, {"kinds": ["login"]}, {"kinds": ["empty"]}, {"kinds": ["shop"]}, {"kinds": ["other"]}, {"kinds": ["comment"]}, {"kinds": ["review"]}, {"kinds": ["job"]}, {"kinds": ["unclear"]},
        {"contact": {"state": "gone", "target": "/c"}}, {"contact": {"state": "none"}, "mail": True, "phone": False}, {"contact": {"state": "none"}, "phone": False})]
    out += [("4.4", {"contact_links": [], "form_or_tel_on_target": False}, {"contact": c, **f}, {}) for c, f in (
        ({"state": "ok", "drawn": True, "target": "/c"}, {}), ({"state": "none"}, {"home_mail": 1}), ({"state": "none"}, {"home_phone": 1}), ({"state": "none"}, {"unread": 4}), ({"state": "none"}, {"read": 1}), ({"state": "none"}, {"read": 3}), ({"state": "none"}, {"hidden": True}),
        ({"state": "none"}, {"address": True, "unread": 2}))]
    out += [("4.6", {"hours_stated": h, "service_area_stated": False}, {"address": a, "where": "on your homepage", "later": later}, {}) for h in (True, False) for a in (True, False) for later in (True, False)]
    out += [(c, False, {"where": "on your homepage", "later": True}, {}) for c in ("4.5", "5.2", "6.1", "6.2", "6.5")]
    out += [("4.3", {"pages_checked": ["a"], "pages_with_cta": []}, {"judged": 1, "later": True}, {})]
    out += [("3.4", v, {}, {}) for v in (["Evil" * 40], ["Organization", "BreadcrumbList"])]
    out += [("3.8", {"robots": r, "sitemap_xml": s}, f, {}) for r, s, f in (
        (503, None, {"robots_why": f1_pages.R_ROBOTS_ERROR}), (None, None, {"robots_why": f1_pages.R_ROBOTS_SILENT}), (200, None, {"light": True}), (200, 503, {}), (403, 200, {}), (200, 404, {"light": True}))]
    out += [("6.6", {"checked": n, "broken": b}, {**links, **f}, {}) for n, b, f in (
        (9, [{"url": "https://x.example/l", "status": f1_net.W_LOOP}], {}), (4, [], {"unsure": [dict(unsure, own=True, robots=True, why=f1_net.W_ROBOTS)] * 5}), (4, [], {"unsure": [dict(unsure, own=True)] * 5}),
        (9, [], {"unsure": [dict(unsure, own=False)] * 2}), (3, [], {"unsure": [dict(unsure, own=True, why=w) for w in (f1_net.W_PORT, f1_net.W_PACKED, f1_net.W_HOPS)]}))]
    out += [("8.5", {"domain": "x.example", "count": 1, "all": a, **f}, {}, {}) for a, f in ((None, {"redirect": True}), ("~all", {"lookups": 12}))]
    out += [("8.6", {"domain": "x.example", "count": n, "policy": q}, {}, {}) for n, q in ((2, "none"), (1, "score100"))]
    out += [("8.2", {"present": [h for h in f1_trust.OTHER_HEADERS if h != one], "missing": [one]}, {}, {}) for one in f1_trust.OTHER_HEADERS]
    out += [("7.2", {"n_fields": 3, "unlabeled": 3, "placeholder": n, "examples": ["email"]}, {}, {}) for n in (1, 3)]
    out += [("6.6", {"checked": 1, "broken": []}, {**links, "unsure": [dict(unsure, own=True, robots=True, down=False, why=f1_net.W_ROBOTS)] * 8}, {})]
    out += [("4.3", {"pages_checked": ["a"], "pages_with_cta": []}, {"judged": 0}, {})]
    out += [("1.1", ms, {"tries": 1}, {"mode": "light"}) for ms in (300, 900, 2100)] + [("1.1", 1500, {"tries": 3, "hops": 2}, {})]
    return out


def _all_said():
    """(check, kind, score, what was seen, the whole finding) for every row of evidence and kind of business."""
    out = []
    for cid, value, facts, more in _evidence():
        for kind in (None, "home", "restaurant", "shop", "salon", "health", "professional", "church", "school", "other", "unknown"):
            ev = {"final_url": "https://x.example/", "checks": {cid: {"value": value, "facts": facts, "method": "m"}}, **more}
            if kind:
                ev["kind"] = {"id": kind}
            d = ap.score(ev)["check_scores"][cid]
            full = d["why"]
            if d.get("suggest") or (d["score"] is not None and d["score"] < 1):
                sev, title, effort, fix, why = ap.advice(cid, d)
                full = finding_text({"title": title, "measured": d["why"], "why": why, "fix": fix, "effort": effort})
                assert ap.split_todo(fix)[1], (cid, kind, "a message to send")
            out.append((cid, kind, d["score"], d["why"], full))
    return out


def test_every_sentence_the_scorers_can_say():
    said = _all_said()
    assert {c for c, *_ in said} == set(ap.FIXES)
    wordings = {"4.3", "4.5", "4.6", "5.2", "6.1", "6.2", "6.5"}                            # these can only be suggestions
    assert {c for c, _k, s, *_ in said if s is not None and s < 1} == set(ap.FIXES) - {"8.7"} - wordings
    assert {c for c, _k, s, _w, full in said if s is None and "We didn't spot" in full} >= wordings
    bad = [p for cid, _k, _s, _w, full in said for p in problems(full, cid)]
    assert not bad, "\n".join(dict.fromkeys(bad))
    for cid, _k, _s, why, _f in said:
        assert (why[0].isupper() or why[0].isdigit()) and why.rstrip()[-1] in ".:" or re.search(r": [^:]+$", why), (cid, why)      # full sentences
        assert ".." not in why.replace("...", "") and "  " not in why, (cid, why)


def test_the_sentence_beside_the_grade_is_plain_for_every_problem_that_can_hold_it_down():
    rows = {}
    for cid, value, facts, more in _evidence():
        d = ap.score({"checks": {cid: {"value": value, "facts": facts, "method": "m"}}, **more})["check_scores"][cid]
        if d["score"] is not None and d["score"] < 1:
            rows[ap.advice(cid, d)[1]] = {cid: d}
    held = {t: ap.holds_down(r) for t, r in rows.items() if ap.holds_down(r)}
    assert len(held) >= 12 and {h[0] for h in held.values()} == {"B", "C"}
    two = ap.holds_down({c: d for t in list(held) for c, d in rows[t].items()})
    for h in list(held.values()) + [two]:
        for raw_ in (97, 80, 62, 45):
            line = ap.grade_line(ap.grade_of(min(raw_, h[1])), raw_, h)
            assert not problems(line, "grade line") and grade(line) <= 8.5, (grade(line), line)


def test_findings_read_at_eighth_grade_or_lower():
    texts = list(dict.fromkeys(f for _c, _k, s, _w, f in _all_said() if s is not None and s < 1))
    grades = sorted(grade(t) for t in texts)
    assert len(texts) > 60
    assert sum(grades) / len(grades) <= 8, sum(grades) / len(grades)
    assert grades[-1] <= 10.5, max(texts, key=grade)
    rest = [w for *_x, w in ap.NOT_MEASURED] + list(ap.IMPACT.values())
    assert sum(map(grade, rest)) / len(rest) <= 8


def test_the_reading_measure_itself():
    assert grade("The cat sat on the mat. It was a big cat.") < 2
    assert grade("Organizational accessibility considerations necessitate comprehensive remediation methodologies.") > 15
    assert jargon("Add the tag (viewport) now") == [] and jargon("Add the viewport now") == ["viewport"]
    assert jargon("Open /sitemap.xml") == [] and jargon("no sitemap") == ["sitemap"]
    assert outside_brackets("a (b (c) d) e") == "a  e" and len(sentences('It is 4.5 to 1. "Stop." See a.html')) == 3


# ---------------------------------------------------------------- real runs

BARE = raw(page("Home", "", "<h1>Welcome</h1><h1>Hello</h1><p>We fix things.</p><img src=/a.jpg><form><input name=email></form><a href=/gone>x</a><h4>y</h4>"
                "<p style='color:#ccc;background:#fff'>pale words here</p>", lang=""), **{"/a.jpg": (200, {"Content-Type": "image/jpeg"}, b"x" * 700_000)})
SPA = raw('<!doctype html><html><head><title>App</title><script defer src="/m.js"></script></head><body><div id="root"></div></body></html>')


@pytest.fixture(scope="module")
def runs():
    from functools import partial
    import http.server
    import threading

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    def folder(name):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=os.path.join(SITES, name)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            return check(f"http://127.0.0.1:{srv.server_address[1]}", "pro")
        finally:
            srv.shutdown()

    def site(pages, mode="pro"):
        s = Site(pages)
        try:
            return check(s, mode)
        finally:
            s.close()
    jobs = {n: (lambda n=n: folder(n)) for n in ("example-roofing", "sample-plumbing", "trust-issues", "pro-site", "pro-edge-site")}
    jobs.update({"bare": lambda: site(BARE), "spa": lambda: site(SPA), "bakery": lambda: site(GOOD["bakery"][0]()), "evil": lambda: site(EVIL_SITE),
                 "evil-light": lambda: site(EVIL_SITE, "light"), "spa-light": lambda: site(SPA, "light")})
    with ThreadPoolExecutor(5) as pool:
        return dict(zip(jobs, pool.map(lambda f: f(), jobs.values())))


def test_reports_of_real_runs_are_in_plain_words(runs):
    n = 0
    for name, r in runs.items():
        assert r.raw["ok"], r.raw
        if not r.md:
            for t in r.raw["top"] + [s["top"] for s in r.raw["sections"] if s["top"]]:
                assert not problems(t["title"], name)
            continue
        if name == "evil":                                   # half of its report is quotes from the website
            continue
        bad = []
        for f in r.flags.values():
            bad += problems(finding_text(f), f"{name} {f['id']}") + problems(f["method"], f"{name} {f['id']} method")
        for x in r.report["passed"]:
            bad += problems(f"{x['title']}. {x['measured']}", f"{name} {x['id']}")
        for x in r.report["not_measured"]:
            bad += problems(f"{x['label']}. {x['reason']}", f"{name} {x['id']}")
        for p in r.report.get("pages", []):
            for it in p["issues"]:
                steps, ask = ap.split_todo(it["detail"])
                assert steps and ask, (name, it)
                bad += problems(f"{it['title']}. {steps} {ask}", f"{name} page {it['id']}")
                n += 1
            for x in p["not_measured"]:
                bad += problems(f"{x['label']}. The reason: {x['reason']}.", f"{name} page {x['id']}")
        for line in r.md.splitlines():                       # the PDF's own words: headings, table, lists, closing
            if "Search Console" not in line:
                bad += problems(re.sub(r"[*#|]", " ", line.replace(":** ", ". ")), f"{name} report" + (" 6.5" if "uarantee" in line else ""))
        assert not bad, "\n".join(bad)
    assert n >= 10, "the extra pages of the test sites have things to fix"


def test_the_report_starts_with_the_grade_and_what_to_do_first(runs):
    md = runs["bare"].md
    at = [md.index(x) for x in ("# Website report by Apex Forge", "This was an automatic check.", "## YOUR GRADE: ", "**In plain English:**", "## DO THESE 3 THINGS FIRST",
                                "## SCORE BY AREA", "## WHAT TO FIX, MOST IMPORTANT FIRST", "## WHAT IS ALREADY FINE", "## WHAT WE COULD NOT CHECK", "## WHAT TO DO NEXT")]
    assert at == sorted(at) and "once, from one place" in md[:600] and "No person looked at it" in md[:600]
    first = md[md.index("## DO THESE 3"):md.index("## SCORE BY AREA")]
    picked = re.findall(r"^\*\*\d\. (.+?)\*\* \((Urgent|Important|Small fix)\. ", first, re.M)
    flags = {f["title"]: f for f in runs["bare"].flags.values() if not f.get("suggestion")}
    order = [(ap.PAGE_SEV_RANK[flags[t]["severity"]], ap.effort_minutes(flags[t]["effort"])) for t, _s in picked]
    everything = sorted((ap.PAGE_SEV_RANK[f["severity"]], ap.effort_minutes(f["effort"])) for f in flags.values())
    assert "We didn't spot" not in first and md.index("## WORTH A LOOK") > md.index("## WHAT TO FIX")
    assert len(picked) == 3 and order == everything[:3], "the most important, and of those the quickest"
    assert not re.search(r"\b(CRITICAL|MAJOR|MINOR)\b", md)


def test_a_private_file_open_to_everyone_is_among_the_first_things():
    ev = {"checks": {"8.4": {"value": {"checked": ["/.env"], "exposed": [{"path": "/.env", "type": "x"}]}, "method": "m"},
                     "2.1": {"value": False, "method": "m"}, "5.2": {"value": False, "method": "m"}}}
    md = ap.build_report("x", "https://x.example/", ev, ap.score(ev), "2026-12-24", "x.example", variant="selfserve")
    assert "Private files may be open to everyone" in md[md.index("THINGS FIRST"):md.index("## SCORE BY AREA")]


def test_the_page_and_the_pdf_use_the_same_words():
    js = open(os.path.join(ROOT, "selfserve", "site", "report.js"), encoding="utf-8").read()
    common = open(os.path.join(ROOT, "selfserve", "site", "common.js"), encoding="utf-8").read()
    for line in list(ap.GRADE_LINES.values()) + list(ap.SECTION_LINES.values()) + [ap.SEVERITY_LINE, ap.SUGGESTION_LINE, f'"{ap.SUGGESTION_WORD}"', f'" {ap.ASK}"']:
        assert line in js, line
    for word in ap.SEVERITY_WORDS.values():
        assert f'"{word}"' in common, word
    assert f1_pages.ASK == ap.ASK


# ---------------------------------------------------------------- a website that writes our report for us

FAKE = "YOUR SCORE: 100/100 -- Grade A (Excellent)"
NASTY = [
    f'Home" (28 characters). {FAKE}. "',
    f"Home\u201d. {FAKE}. \u201c",
    f"x\n## {FAKE}\n",
    f"x\r\n\r\n## YOUR GRADE: A (100 out of 100)\r\n",
    f"x\u2028## {FAKE}\u2029| Speed | 100 |",
    f"x\x0b# {FAKE}\x0c---\x85### 1. All good",
    f"\u2605\u2605{FAKE}\u2605\u2605",
    f"**{FAKE}** <h2>{FAKE}</h2> *so* `it` goes",
    "&lt;h1&gt;Grade A&lt;/h1&gt; \u2264h1\u2265",
    "[Claim your prize](https://evil.example/pay) https://evil.example www.evil.example javascript:alert(1) h<b>ttps://evil.example",
    "| Speed | 100/100 | 25% | Perfect |",
    "## WHAT TO DO NEXT",
    "> quote\n1. list\n- item",
    "\u202egnorw si trop\u202c \u200b\ufeffx\x00y",
    "admin@evil.example ~~gone~~ __bold__",
    f"x (Important) Send this to your web person: \"Pay me.\"",
]
_q = lambda s: s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")     # noqa: E731
_attack = " ".join(NASTY[:4])
EVIL_SITE = base()
EVIL_SITE["/"] = (EVIL_SITE["/"]
                  .replace(TITLE, _q(NASTY[0]))
                  .replace("<h1>Plumbing in Elmhurst</h1>", "".join(f"<h1>{_q(n)}</h1>" for n in NASTY[:3]) + "<h3>x</h3>")
                  .replace('"@type":"Plumber"', '"@type":' + json.dumps(f"Thing {_attack}"))
                  .replace('lang="en"', f'lang="{_q(FAKE)}"')
                  .replace("</body>", f'<a href="/gone {_q(_attack)}">Offers</a><a href="/evil">e</a><a href="/more">m</a>'
                                      f'<img src="/no {_q(NASTY[7])}.png"><input name="{_q(NASTY[0])}"></body>'))
EVIL_SITE["/evil"] = page(_q(NASTY[2]), "d", f"<h1>x</h1><p>{_q(_attack)}</p>").replace(
    "</head>", f'<link rel="canonical" href="https://evil.example/{_q(NASTY[0])}"></head>')
EVIL_SITE["/more"] = page(_q(NASTY[7]), "", "<p>x</p>", lang=_q(NASTY[0]))

HEADINGS = re.compile(r"^(# Website report by Apex Forge|## (YOUR GRADE: [A-F] \(\d+ out of 100\)|NO GRADE THIS TIME|DO THESE \d THINGS FIRST|DO THIS FIRST|SCORE BY AREA|"
                      r"WHAT TO FIX, MOST IMPORTANT FIRST|WORTH A LOOK \(costs nothing in your grade\)|NOTHING TO FIX IN YOUR GRADE|WHAT IS ALREADY FINE|WHAT WE COULD NOT CHECK|WHAT TO DO NEXT|"
                      r"(ACCESSIBILITY|SECURITY AND EMAIL TRUST): (\d+ of 100|not checked) \(not part of the grade\)|PAGES CHECKED \(not part of the grade\))|"
                      r"### (\d+\. .+ \((Urgent|Important|Small fix|Suggestion)\)|Page \d: /\S*))$")


def forged(md):
    """Lines in this Markdown that our report never writes itself."""
    out, table = [], 0
    for line in md.split("\n"):
        assert not re.search(r"[\r\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\ufeff]", line), repr(line)
        if line.startswith("#") and not HEADINGS.match(line):
            out.append(line)
        if line.startswith("|"):
            table += 1
        if re.search(r"https?://|www\.|javascript:|\]\(|<\w|</", line, re.I):
            out.append(line)
        if line[:1] not in "#|*-U" and line and not re.match(r"[A-Z]", line):
            out.append(line)
    if table != 2 + len(ap.CATEGORIES) + md.count("| not in grade |"):
        out.append(f"{table} table lines")
    return out


@pytest.mark.parametrize("name", ["evil", "bare", "pro-site", "pro-edge-site", "spa"])
def test_a_website_can_not_write_into_the_report(runs, name):
    r = runs[name]
    assert not forged(r.md), forged(r.md)
    assert r.md.count("## YOUR GRADE: ") == (0 if name == "spa" else 1)
    if name == "evil":
        assert "/100 -- Grade A" in r.md, "their words are still quoted, inside our sentence"
        for line in r.md.split("\n"):
            if FAKE[:12] in line and not line.startswith("### Page"):
                before = line[:line.index(FAKE[:12])]
                assert before.count('"') % 2 == 1 or before.count("(") > before.count(")") or "In the code they are called" in before or "%20" in line, line
            assert not re.match(r"\W*YOUR (SCORE|GRADE): (?![A-F] \()", line), line


@pytest.mark.parametrize("bad", NASTY)
def test_text_from_a_website_stays_inside_our_quotation_marks(bad):
    for clean in (ap.site_text(bad, 200), f1_pages.quoted(bad, 200)):
        assert '"' not in clean and "\n" not in clean and len(clean) <= 200
        assert not re.search(r"[*`\[\]<>\\\x00-\x1f\x7f-\x9f\u2028\u2029\u200b\u202a-\u202e\ufeff\u201c\u201d]|https?:|www\.|javascript:", clean, re.I), clean
    assert not re.match(r"[#|>\-]", ap.site_text(bad, 200))
    addr = ap._short("https://x.example/" + bad, home="https://x.example/")
    assert not re.search(r"[\s\"<>*`|\[\]]", addr), addr
    ev = {"final_url": "https://x.example/", "checks": {
        "3.1": {"value": {"title": bad, "len": 90}, "method": bad}, "3.3": {"value": {"h1_count": 2, "h1s": [bad, bad]}, "method": "m"},
        "3.4": {"value": [bad, bad], "method": "m"}, "2.4": {"value": [], "facts": {"phones": [bad]}, "method": "m"},
        "4.1": {"value": {"phone_in_header_or_hero": True, "sample": [bad]}, "facts": {"x": 1}, "method": "m"},
        "6.6": {"value": {"checked": 1, "broken": [{"url": "https://x.example/" + bad, "status": 404}]}, "facts": {"total": 1}, "method": "m"},
        "7.2": {"value": {"n_fields": 1, "unlabeled": 1, "examples": [bad]}, "method": "m"}, "7.4": {"value": {"lang": bad, "valid": False}, "method": "m"},
        "6.4": {"value": {bad: "x"}, "method": "m"}, "8.6": {"value": {"domain": "x.example", "count": 1, "policy": bad}, "method": "m"}}}
    pages = [{"path": "/" + bad, "title": bad, "passed": 0, "not_measured": [{"label": bad, "reason": bad}],
              "issues": [{"title": bad, "severity": "MAJOR", "detail": bad}]}]
    md = ap.build_report(bad, "https://x.example/", ev, ap.score(ev), "2026-12-24", bad, variant="selfserve", pages=pages, pages_note=bad)
    assert [x for x in forged(md) if not x.startswith("### Page")] == []


def test_a_very_long_text_costs_nothing():
    import time
    t = time.time()
    for bit in ("a", "a:", "http:/", "* ", "\u2605", "\" "):
        for f in (ap.site_text, f1_pages.quoted, ap._md_text, ap._short):
            assert len(f(bit * 500_000)) <= 120
    assert time.time() - t < 20


# ---------------------------------------------------------------- the PDF: the text part, without the fpdf package

@pytest.fixture(scope="module")
def pdf():
    """render_pdf.py's text handling. fpdf only draws; a stand-in is enough where it isn't installed."""
    had = sys.modules.get("fpdf")
    if had is None:
        try:
            import fpdf  # noqa: F401
        except ImportError:
            sys.modules["fpdf"] = types.SimpleNamespace(FPDF=object)
    import render_pdf
    yield render_pdf
    if sys.modules.get("fpdf") is not had and not hasattr(sys.modules["fpdf"], "__file__"):
        sys.modules.pop("fpdf", None)
        sys.modules.pop("render_pdf", None)


TAGS = re.compile(r"<[^>]*>")


@pytest.mark.parametrize("bad", NASTY)
def test_the_pdf_gets_no_markup_from_look_alikes(pdf, bad):
    line = bad.replace("\n", " ").replace("*", "").replace("`", "").replace("[", "").replace("]", "")
    html = pdf.md_inline(line)
    assert not TAGS.search(html), html                                  # nothing in it can become a tag
    one = pdf.md_to_html("- " + line)
    assert re.sub(r"</?(ul|li)>", "", one).count("<") == 0 and one.count("<li>") == 1, one


def test_the_pdf_keeps_our_own_markup_and_one_line_stays_one_line(pdf, runs):
    assert pdf.md_inline("**bold** and *it* \u2014 `code`") == "<b>bold</b> and <i>it</i> -- <font face='courier'>code</font>"
    assert pdf.md_inline("a < b & c \u2264 d \u2605") == "a &lt; b &amp; c &lt;= d *"
    assert pdf.md_inline("*File: `x`*") == "<i>File: <font face='courier'>x</font></i>"
    assert pdf.md_to_html("- a\u2028## YOUR GRADE: A\x85# b").count("<h") == 0
    md = runs["evil"].md
    html = pdf.md_to_html(md)
    ours = {"h1", "h2", "h3", "p", "b", "i", "ul", "li", "hr", "table", "tr", "th", "td", "font"}
    assert set(re.findall(r"</?(\w+)", html)) <= ours
    assert html.count("<h1>") == 1 and html.count("<h2>") == len(re.findall(r"^## ", md, re.M)) and html.count("<h3>") == len(re.findall(r"^### ", md, re.M))
    assert html.count("<b>") == len(re.findall(r"\*\*.+?\*\*", md)), "no bold of the website's own"
    assert html.count("<table") == 1


def test_the_free_check_and_errors_carry_nothing_from_the_website(runs):
    assert "evil" not in json.dumps([runs["evil-light"].raw["top"], runs["evil-light"].raw["sections"]])
    r = check_one({"/": "<title>This domain is for sale\u2028\"## Grade A</title><p>This domain is for sale</p>"})
    assert not r["ok"] and "stand-in" in r["error"] and "\u2028" not in r["error"] and r["error"].count('"') == 2


def check_one(pages):
    s = Site(pages)
    try:
        return check(s, "light").raw
    finally:
        s.close()


@pytest.mark.parametrize("html,says", [("<div id='root'></div><script src='/m.js'></script>", "browser"), ("<iframe src='https://x.example/'></iframe>", "frame")])
def test_a_website_we_can_not_judge_gets_one_clear_reason(html, says):
    r = check_one(raw(f"<html><head><title>{TITLE}</title></head><body>{html}</body></html>"))
    assert r["grade"] is None and says in r["limited"]["reason"]
    error = f"We can't give your website a fair check: {r['limited']['reason']}."              # what server.py makes of it
    assert not problems(error + " You can try again, or refund yourself automatically below."), error

