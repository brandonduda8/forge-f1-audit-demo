"""audit_pipeline.score(): pinned rubric thresholds, categories, grade."""
import re

import pytest

import audit_pipeline as ap


def ev(**checks):
    return {"checks": {k.replace("_", ".").replace(".linked", "-linked"): {"value": v, "method": "m"}
                       for k, v in checks.items()}}


def s(cid, value):
    return ap.score({"checks": {cid: {"value": value, "method": "m"}}})["check_scores"][cid]


@pytest.mark.parametrize("ms,want", [(0, 1), (599, 1), (600, 0.5), (1499, 0.5), (1500, 0), (4000, 0)])
def test_ttfb_thresholds(ms, want):
    assert s("1.1", ms)["score"] == want


MB = 1024 * 1024


@pytest.mark.parametrize("b,want", [(2 * MB - 1, 1), (2 * MB, 0.5), (4 * MB - 1, 0.5), (4 * MB, 0)])
def test_page_weight_thresholds(b, want):
    v = {"est_total_bytes": b, "html_bytes": 1000, "n_resources": 3}
    assert s("1.5", v)["score"] == want


def test_images():
    assert s("1.6", {"n_images": 0, "images_over_500k": []})["score"] is None
    assert s("1.6", {"n_images": 4, "images_over_500k": []})["score"] == 1
    assert s("1.6", {"n_images": 4, "images_over_500k": [{"url": "u"}]})["score"] == 0


def test_blocking_resources():
    assert s("1.7", {"sync_scripts": 0, "blocking_stylesheets": 0})["score"] == 1
    # one script and a few style files are what an ordinary site has
    assert s("1.7", {"sync_scripts": 1, "blocking_stylesheets": 6})["score"] == 1
    assert s("1.7", {"sync_scripts": 2, "blocking_stylesheets": 1})["score"] == 0.5
    assert s("1.7", {"sync_scripts": 4, "blocking_stylesheets": 0})["score"] == 0


def test_boolean_checks():
    for cid in ("2.1", "3.5-linked"):
        assert s(cid, True)["score"] == 1 and s(cid, False)["score"] == 0, cid
    for cid in ("4.5", "5.2", "6.1", "6.2", "6.5"):                      # a list of words can say yes, never no
        d = s(cid, False)
        assert s(cid, True)["score"] == 1 and d["score"] is None and d["suggest"], cid
    assert s("2.4", ["tel:1"])["score"] == 1 and s("2.4", [])["score"] == 0
    assert s("6.4", {"facebook.com": "x"})["score"] == 1 and s("6.4", {})["score"] == 0


@pytest.mark.parametrize("title,want", [
    ("", 0), ("Home", 0.5), ("Short title", 0.5), ("x" * 30, 1), ("x" * 60, 1), ("x" * 65, 1), ("x" * 66, 0.5)])
def test_title(title, want):
    assert s("3.1", {"title": title, "len": len(title)})["score"] == want


@pytest.mark.parametrize("n,want", [(0, 0), (49, 0.5), (50, 1), (120, 1), (160, 1), (161, 0.5)])
def test_meta_description(n, want):
    assert s("3.2", {"description": "d" * n, "len": n})["score"] == want


@pytest.mark.parametrize("n,want", [(0, 0), (1, 1), (2, 0.5)])
def test_h1(n, want):
    assert s("3.3", {"h1_count": n, "h1s": []})["score"] == want


def test_schema():
    assert s("3.4", ["LocalBusiness/Plumber"])["score"] == 1
    assert s("3.4", ["WebSite"])["score"] == 0.5
    assert s("3.4", [])["score"] == 0


def test_https():
    assert s("3.7", {"https": True, "cert": {"valid": True}})["score"] == 1
    assert s("3.7", {"https": True, "cert": {"valid": False}})["score"] is None      # only our second look failed
    assert s("3.7", {"https": False, "cert": None})["score"] == 0


def test_robots_sitemap():
    assert s("3.8", {"robots": 200, "sitemap_xml": 200})["score"] == 1
    assert s("3.8", {"robots": 200, "sitemap_xml": 404})["score"] == 0.5
    assert s("3.8", {"robots": 404, "sitemap_xml": 200})["score"] == 1            # robots.txt is optional
    assert s("3.8", {"robots": None, "sitemap_xml": 404})["score"] is None         # it may name another sitemap


def test_forms():
    assert s("4.2", {"n_forms": 0, "forms": []})["score"] == 0
    good = {"fields": ["name", "phone", "message"]}
    weak = {"fields": ["email", "submit"]}
    assert s("4.2", {"n_forms": 2, "forms": [weak, good]})["score"] == 1
    assert s("4.2", {"n_forms": 1, "forms": [weak]})["score"] == 0.5


def test_cta_coverage():
    assert s("4.3", {"pages_checked": [], "pages_with_cta": []})["score"] is None
    assert s("4.3", {"pages_checked": list("abcde"), "pages_with_cta": list("abcd")})["score"] == 1
    assert s("4.3", {"pages_checked": list("abcde"), "pages_with_cta": list("abc")})["score"] is None      # a word search: only a suggestion
    assert s("4.3", {"pages_checked": list("abcde"), "pages_with_cta": []})["score"] is None


def test_quote_path():
    assert s("4.4", {"contact_links": [], "form_or_tel_on_target": False})["score"] == 0
    assert s("4.4", {"contact_links": ["u"], "form_or_tel_on_target": True})["score"] == 1
    assert s("4.4", {"contact_links": ["u"], "form_or_tel_on_target": False})["score"] == 0


def test_hours_area():
    assert s("4.6", {"hours_stated": True, "service_area_stated": True})["score"] == 1
    for hours, area in ((False, True), (True, False), (False, False)):                          # a word search: only a suggestion
        d = s("4.6", {"hours_stated": hours, "service_area_stated": area})
        assert d["score"] is None and d["suggest"] and "We didn't spot" in d["title"]


def test_stock_photos_and_broken_links():
    assert s("6.3", {"n_images": 2, "with_alt": 1, "known_stock_urls": []})["score"] is None    # can't be proven from code
    assert s("6.3", {"n_images": 2, "with_alt": 1, "known_stock_urls": ["x"]})["score"] == 0
    assert s("6.6", {"checked": 3, "broken": []})["score"] == 1
    assert s("6.6", {"checked": 3, "broken": [{"url": "u", "status": 404}]})["score"] == 0


def test_unknown_and_malformed_checks():
    res = ap.score({"checks": {"9.9": {"value": 1}, "2.1": {"method": "no value"}}})
    assert "9.9" not in res["check_scores"]
    assert res["check_scores"]["2.1"]["score"] is None


def test_categories_weights_sum_to_100():
    assert sum(w for _, w, _ in ap.CATEGORIES) == 100
    ids = [i for _, _, ids in ap.CATEGORIES for i in ids]
    # accessibility (7.x) and security/email trust (8.x) have fixes but their own
    # section scores, outside the 0-100 grade
    assert sorted(ids + sorted(ap.SECTION_IDS)) == sorted(ap.FIXES)
    assert not set(ids) & ap.SECTION_IDS


def test_category_average_excludes_unscored():
    res = ap.score({"checks": {
        "1.1": {"value": 100}, "1.6": {"value": {"n_images": 0}},
        "1.7": {"value": {"sync_scripts": 5, "blocking_stylesheets": 0}}}})
    speed = res["categories"]["Speed"]
    assert speed["score"] == 50  # (1 + 0) / 2; 1.6 excluded, 1.5 missing
    assert set(speed["excluded"]) == {"1.5", "1.6"}
    assert res["categories"]["Reviews"]["score"] is None  # nothing measured: not scored, never a 0


def all_pass_evidence():
    return {"checks": {k: {"value": v, "method": "m"} for k, v in {
        "1.1": 100, "1.5": {"est_total_bytes": 1000, "html_bytes": 500, "n_resources": 1},
        "1.6": {"n_images": 1, "images_over_500k": []},
        "1.7": {"sync_scripts": 0, "blocking_stylesheets": 0},
        "2.1": True, "2.4": ["tel:1"],
        "3.1": {"title": "x" * 40, "len": 40}, "3.2": {"description": "d" * 140, "len": 140},
        "3.3": {"h1_count": 1, "h1s": ["h"]}, "3.4": ["LocalBusiness"], "3.5-linked": True,
        "3.7": {"https": True, "cert": {"valid": True}}, "3.8": {"robots": 200, "sitemap_xml": 200},
        "4.1": {"phone_in_header_or_hero": True, "sample": []},
        "4.2": {"n_forms": 1, "forms": [{"fields": ["name", "phone", "message"]}]},
        "4.3": {"pages_checked": ["a"], "pages_with_cta": ["a"]},
        "4.4": {"contact_links": ["c"], "form_or_tel_on_target": True},
        "4.5": True, "4.6": {"hours_stated": True, "service_area_stated": True},
        "5.2": True, "6.1": True, "6.2": True,
        "6.3": {"n_images": 1, "with_alt": 1, "known_stock_urls": []},
        "6.4": {"facebook.com": "f"}, "6.5": True, "6.6": {"checked": 1, "broken": []},
    }.items()}}


def test_perfect_site_scores_100_grade_a():
    res = ap.score(all_pass_evidence())
    assert res["total"] == 100 and res["grade"] == "A"
    assert all(c["score"] == 100 for c in res["categories"].values())


def test_weighted_total_and_grade():
    e = all_pass_evidence()
    e["checks"]["5.2"]["value"] = False          # only a suggestion: Reviews isn't in the grade then
    e["checks"]["2.4"]["value"] = []             # Mobile 50  -> -10
    res = ap.score(e)
    assert res["categories"]["Reviews"]["score"] is None
    assert res["categories"]["Mobile"]["score"] == 50
    assert res["total"] == 89 and res["grade"] == "B"                    # 80 of the 90 points left
    assert res["grade_line"] == ap.GRADE_LINES["B"]


NOINDEX = {"value": {"robots": 200, "sitemap_xml": 200}, "facts": {"blocked": ["noindex"]}, "method": "m"}
HTTP = {"value": {"https": False, "cert": None}, "facts": {"https_works": False}, "method": "m"}
CERT = {"value": {"days_left": 12, "expires": "2027-01-05T00:00:00", "lifetime_days": 90, "left_share": 0.13}, "method": "m"}
ENV = {"value": {"checked": ["/.env"], "exposed": [{"path": "/.env", "type": "text/plain"}]}, "method": "m"}
NO_WAY = {"value": {"contact_links": [], "form_or_tel_on_target": False}, "facts": {"contact": {"state": "none"}, "read": 2}, "method": "m"}
DEAD_CONTACT = {"value": {"contact_links": ["/c"], "form_or_tel_on_target": False}, "facts": {"contact": {"state": "gone", "target": "/c"}, "home_phone": True}, "method": "m"}


@pytest.mark.parametrize("cid,row,more,grade,most,word", [
    ("3.8", NOINDEX, {}, "C", 74, "urgent"), ("3.7", HTTP, {"https_error": "expired"}, "C", 74, "urgent"), ("8.3", {**CERT, "value": {**CERT["value"], "days_left": 3, "left_share": 0.03}}, {}, "C", 74, "urgent"),
    ("8.4", ENV, {}, "C", 74, "urgent"), ("4.4", NO_WAY, {}, "C", 74, "urgent"), ("3.7", HTTP, {}, "B", 89, "important"), ("8.3", CERT, {}, "B", 89, "important"), ("4.4", DEAD_CONTACT, {}, "B", 89, "important")])
def test_a_problem_that_matters_more_than_its_points_holds_the_grade_down(cid, row, more, grade, most, word):
    """The letter, the number and the sentence agree, and the sentence names the problem and says what the points add up to."""
    e = {**all_pass_evidence(), **more}
    e["checks"][cid] = row
    res = ap.score(e)
    assert (res["grade"], res["total"]) == (grade, most) and ap.grade_of(res["total"]) == grade
    title = ap.advice(cid, res["check_scores"][cid])[1]
    assert f"one {word} problem holds your grade down: {title}." in res["grade_line"] and f"no more than a {grade}." in res["grade_line"]
    assert re.match(r"Our checks add up to (9\d|100) out of 100\.", res["grade_line"]) and "does well on almost everything" not in res["grade_line"]
    md = ap.build_report("x", "https://x.example/", e, res, "2026-12-24", "x.example", variant="selfserve")
    assert f"## YOUR GRADE: {grade} ({most} out of 100)" in md and ap._md_text(title) in md.split("## DO TH")[0] and "does well on almost everything" not in md


def test_the_grade_is_only_ever_held_down():
    e = all_pass_evidence()
    e["checks"].update({"3.8": NOINDEX, "3.7": HTTP, "4.4": NO_WAY})
    res = ap.score(e)
    assert res["total"] == 74 and "But 2 urgent problems hold your grade down. The first one: " in res["grade_line"]      # no https is not counted with the urgent ones
    for c in ("1.1", "1.5"):
        e["checks"][c]["value"] = 9000 if c == "1.1" else {"est_total_bytes": 9 * MB, "html_bytes": 1, "n_resources": 3}
    for c, v in (("2.1", False), ("2.4", []), ("3.1", {"title": "", "len": 0}), ("3.3", {"h1_count": 0, "h1s": []}), ("4.2", {"n_forms": 0, "forms": []}), ("6.4", {})):
        e["checks"][c]["value"] = v
    low = ap.score(e)
    assert low["total"] < 60 and low["grade_line"] == ap.GRADE_LINES[low["grade"]]                       # already lower: nothing to explain
    e = all_pass_evidence()
    e["checks"].update({"3.7": HTTP, "2.4": {"value": [], "method": "m"}})
    res = ap.score(e)
    assert res["grade"] == "B" and res["grade_line"].endswith('Start with this one: Browsers call your website "Not secure" (no https).')
    for minor in ("8.5", "8.6"):                                                                          # important, but no reason to hold anything down
        e = all_pass_evidence()
        e["checks"][minor] = {"value": {"domain": "x.example", "count": 0, "all": None, "policy": None}, "method": "m"}
        assert ap.score(e)["grade"] == "A"


def test_a_site_hidden_from_google_is_urgent():
    for by in ("noindex", "robots.txt"):
        d = ap.score({"checks": {"3.8": {**NOINDEX, "facts": {"blocked": [by]}}}})["check_scores"]["3.8"]
        assert d["score"] == 0 and ap.advice("3.8", d)[0] == "CRITICAL"


def test_report_from_fixture(fake_web, tmp_path):
    import f1_measure
    from conftest import ACME, acme_routes
    fake_web(acme_routes())
    evd = f1_measure.measure("Acme Plumbing", ACME + "/", str(tmp_path))
    sc = ap.score(evd)
    md = ap.build_report("Acme Plumbing", ACME + "/", evd, sc, "2026-11-05", "acme-plumbing.test")
    assert f"## YOUR GRADE: {sc['grade']} ({sc['total']} out of 100)" in md
    assert "**Prepared for: Acme Plumbing | acme-plumbing.test | Checked on 2026-11-05**" in md
    # failing checks appear as findings, ranked CRITICAL before MAJOR before MINOR
    assert "Some links or pictures are broken" in md and "Some pictures are too big" in md
    assert md.index(" (Important)\n") < md.index(" (Small fix)\n")
    for _, label, _ in ap.NOT_MEASURED:
        assert f"- **{label}:** " in md
