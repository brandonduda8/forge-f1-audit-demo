"""Does the checkup tell the truth? Small websites with known right answers, run through the real runner.

Three groups: healthy sites (one per trade) that must raise no false alarm, situations real sites are in
(each with the one right answer for one check), and runs against sites that hang, refuse or are huge."""
import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from true_site import ROBOTS, SITEMAP, TXT, WEBP, Site, check, page
from true_sites_good import (BODY, CONTACT, DESC, FORM, GOOD, HEAD, IMG, JPG, MB, NO_SIZE, OLD, TITLE, base, raw)

SPA = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>%s</title>'
       '<script defer src="/static/js/main.js"></script></head><body>%s</body></html>')

CASES = []


def case(name, pages, cid, want, says=None, never=None):
    CASES.append((name, pages, cid, want, says, never))


# --- a. pages drawn by JavaScript, and small pages that are not
case("react shell", raw(SPA % (TITLE, '<div id="root"></div><noscript>You need to enable JavaScript to run this app.</noscript>')), "4.1", "unknown", "JavaScript")
case("react shell: the form too", raw(SPA % (TITLE, '<div id="root"></div>')), "4.2", "unknown", "JavaScript")
case("vue shell with a spinner", raw(SPA % (TITLE, '<div id="app"><div class="spinner">Loading...</div></div>')), "2.4", "unknown", "JavaScript")
case("next shell with a static footer", raw(SPA % (TITLE, '<div id="__next"></div><footer>Rivera Plumbing, Elmhurst</footer>')), "3.3", "unknown", "JavaScript")
case("angular tag", raw(SPA % (TITLE, "<app-root></app-root>")), "4.1", "unknown", "JavaScript")
case("body filled by a script alone", raw(SPA % (TITLE, "")), "6.4", "unknown", "JavaScript")
case("angularjs placeholders", raw(SPA % (TITLE, '<h1>{{title}}</h1><p>{{intro}}</p><a href="{{link}}">{{label}}</a>')), "4.1", "unknown", "JavaScript")
case("server-rendered next app is an ordinary page", base(("<h1>Plumbing", '<div id="__next"><h1>Plumbing'), ("About us</a>", "About us</a></div>")), "3.3", "pass")
case("a really small plain page is judged", raw("<html><head><title>Joe's Barber</title><script src='https://www.googletagmanager.com/gtag/js'></script></head>"
                                               "<body><h1>Joe's Barber</h1><p>12 Main St. Walk in.</p></body></html>"), "2.1", "flag")
case("page that is only a frame around another", raw('<html><head><title>Rivera</title></head><body><iframe src="https://rivera.example/site" width="100%"></iframe></body></html>'),
     "4.1", "unknown", "frame")
case("address that only forwards by script", raw('<html><head><script>window.location.href="/home"</script></head><body></body></html>'), "4.1", "unknown", "forwards")

# --- b. forms
for svc, tag in {
        "jotform": '<iframe src="https://form.jotform.com/123"></iframe>', "typeform": '<div data-tf-live="01H"></div><script src="//embed.typeform.com/next/embed.js"></script>',
        "hubspot": '<script src="//js.hsforms.net/forms/embed/v2.js"></script><script>hbspt.forms.create({portalId:"1"})</script>',
        "calendly": '<div class="calendly-inline-widget" data-url="https://calendly.com/r"></div>', "google forms": '<iframe src="https://docs.google.com/forms/d/e/1/viewform"></iframe>',
        "wufoo": '<iframe src="https://rivera.wufoo.com/embed/z1/"></iframe>', "formstack": '<script src="https://rivera.formstack.com/forms/js.php/q"></script>',
        "housecall pro": '<iframe src="https://book.housecallpro.com/book/Rivera"></iframe>', "jobber": '<iframe src="https://clienthub.getjobber.com/booking/1"></iframe>',
        "a frame called Request a quote": '<iframe title="Request a quote" src="https://apps.rivera.example/x"></iframe>'}.items():
    case(f"embedded form: {svc}", base((FORM, tag), pages={"/contact": "<h1>Contact</h1>"}), "4.2", "pass")
case("frame we know nothing about", base((FORM, '<iframe src="https://apps.partner.example/w/8812"></iframe>'), pages={"/contact": "<h1>Contact</h1>"}), "4.2", "unknown", "can't look inside")
case("map and video frames are not forms", base((FORM, '<iframe src="https://www.youtube.com/embed/1"></iframe><iframe src="https://www.google.com/maps/embed?q"></iframe>'),
                                                pages={"/contact": "<h1>Contact</h1>"}), "4.2", "flag")
case("form only on the contact page", base((FORM, "")), "4.2", "pass", "/contact")
case("no form anywhere", base((FORM, ""), pages={"/contact": "<h1>Contact us</h1><form></form>"}), "4.2", "flag")
case("only a search box and a sign-up box", base((FORM, '<form role="search"><input name="s"></form><form><input type="email" name="EMAIL"><button>Subscribe</button></form>'),
                                               pages={"/contact": "<h1>Contact us</h1>"}), "4.2", "flag", "sign-up|search")
case("builder form with meaningless field names", base((FORM, '<form><input name="input_1"><input name="input_2"><textarea name="input_3"></textarea></form>')), "4.2", "pass")
case("contact page is down for a moment", base((FORM, ""), pages={"/contact": (503, {}, "busy")}), "4.2", "unknown", "could not be checked")

# --- c. phones
for label, shown in {"no space after the bracket": "(630)555-0123", "dots": "630.555.0123", "+1 and spaces": "+1 630 555 0123", "digits only": "6305550123",
                     "vanity": "1-800-FLOWERS", "split over tags": "<span>(630)</span> <b>555</b>-<i>0123</i>", "hard spaces and hyphens": "630&nbsp;555&#8209;0123",
                     "UK": "020 7946 0958"}.items():
    case(f"phone: {label}", base((f'<a href="tel:+16305550123">{OLD}</a>', f"<p>{shown}</p>")), "4.1", "pass")
case("phone: a Call us button", base((OLD, "Call us")), "4.1", "pass")
case("phone: only an icon", base((OLD, '<svg viewBox="0 0 1 1"></svg>')), "4.1", "pass")
for label, shown in {"date": "Since 2024-12-25", "price": "From $6,305,550", "ZIP+4": "Elmhurst 60126-1234", "order number": "Order #6305550123", "fax": "Fax: 630-555-0199"}.items():
    case(f"not a phone: {label}", base((f'<a href="tel:+16305550123">{OLD}</a>', f"<p>{shown}</p>")), "4.1", "flag")
case("number shown but not tappable", base(('href="tel:+16305550123"', 'href="/contact"')), "2.4", "flag", r"\(630\) 555-0123")
case("call link with no number", base(("tel:+16305550123", "tel:")), "2.4", "flag")
case("phone only in the footer", base((f'<a href="tel:+16305550123">{OLD}</a>', ""), ("About us</a>", "About us</a><footer>(630) 555-0123</footer>")), "4.1", "flag", "further down")

# --- d, f. links
case("server refuses HEAD with 405", base(pages={("HEAD", "/about"): (405, {}, ""), ("HEAD", "/contact"): (501, {}, "")}), "6.6", "pass")
case("HEAD gets 403 and 404, GET works", base(pages={("HEAD", "/about"): (403, {}, ""), ("HEAD", "/contact"): (404, {}, "")}), "6.6", "pass")
case("login wall", base(("About us</a>", 'About us</a><a href="/members">Members</a>'), pages={"/members": (401, {}, "")}), "6.6", "pass", "login")
case("page answers 503", base(pages={"/about": (503, {}, "")}), "6.6", "unknown", "503")
case("page turns robots away with a bot check", base(pages={"/about": (200, {}, "<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>")}),
     "6.6", "pass", "bot check")
case("a dead link", base(("/about", "/gone")), "6.6", "flag", "/gone")
case("a removed page (410)", base(pages={"/about": (410, {}, "")}), "6.6", "flag")
case("a 'page not found' page that answers normally", base(pages={"/about": page("Page not found", "", "<h1>404</h1><p>Sorry.</p>")}), "6.6", "flag")
case("a dead link after many good ones", base(("About us</a>", "About us</a>" + "".join(f'<a href="/p{i}">p</a>' for i in range(15)) + '<a href="/gone">x</a>'),
                                            pages={f"/p{i}": "<p>book now</p>" for i in range(15)}), "6.6", "flag", "/gone")
case("link to a website that does not exist", base(("About us</a>", 'About us</a><a href="http://closed-shop.invalid/">Partner</a>')), "6.6", "flag", "does not exist")
case("missing picture", base(pages={"/a.webp": (404, {}, "")}), "6.6", "flag", "a.webp")
case("a link no browser can open", base(("About us</a>", 'About us</a><a href="http://[x/">x</a>')), "6.6", "flag")
case("24 dead links are counted", base(("About us</a>", "About us</a>" + "".join(f'<a href="/dead{i}">d</a>' for i in range(30)))), "6.6", "flag", r"25 of the 32")

# --- e. which page is the contact page
case("Facebook icon before the contact link", base(("<header>", '<header><a href="https://www.facebook.com/rivera">f</a>')), "4.4", "pass", never="facebook")
case("bookstore page is not a contact page", base((">Get a quote</a>", ">Find us</a>"), ("/contact", "/bookstore"), pages={"/bookstore": "<p>books</p>"}), "4.4", "pass", never="bookstore")
case("contact link leads nowhere", base(pages={"/contact": (404, {}, "")}), "4.4", "flag", "/contact")
case("contact page with nothing on it", base((FORM, ""), (f'<a href="tel:+16305550123">{OLD}</a>', ""), pages={"/contact": "<h1>Contact</h1><p>Soon.</p>"}), "4.4", "flag")
case("contact page answers 503", base(pages={"/contact": (503, {}, "")}), "4.4", "pass", never="503")
case("cart links are left alone", base(("About us</a>", 'About us</a><a href="/?add-to-cart=4">Add</a><a href="/logout">Log out</a>')), "6.6", "pass", "left alone")

# --- g. weight
case("one 6 MB photo", base(pages={"/a.webp": (200, JPG, b"x" * 6 * MB)}), "1.5", "flag")
case("one 6 MB photo is also too big a picture", base(pages={"/a.webp": (200, JPG, b"x" * 6 * MB)}), "1.6", "flag")
case("photo whose server hides its size, small", base(pages={"/a.webp": (200, NO_SIZE, b"x" * 5000)}), "1.5", "pass")
case("photo whose server hides its size, big", base(pages={"/a.webp": (200, NO_SIZE, b"x" * 3 * MB)}), "1.6", "flag", "at least")
case("size can't be learned", base(pages={"/a.webp": (403, {}, "")}), "1.5", "unknown", "at least")
case("size can't be learned: pictures", base(pages={"/a.webp": (403, {}, "")}), "1.6", "unknown")
case("srcset offers a small copy", base((IMG, '<img src="/huge.jpg" srcset="/s.webp 600w, /m.webp 1200w, /huge.jpg 4000w" alt="x">'),
                                      pages={"/huge.jpg": (200, JPG, b"x" * 5 * MB), "/s.webp": WEBP, "/m.webp": WEBP}), "1.6", "pass")
case("lazy big photo is still found", base((IMG, '<img src="data:image/gif;base64,R0" data-src="/huge.jpg" alt="x">'), pages={"/huge.jpg": (200, JPG, b"x" * 3 * MB)}), "1.6", "flag")
case("fallback link tags are not downloads", base(("<header>", "<header>"), head=HEAD + '<link rel="canonical" href="/"><link rel="alternate" href="/feed"><link rel="stylesheet" media="print" href="/p.css">',
                                                pages={"/feed": (200, {}, b"x" * 5 * MB), "/p.css": (200, {}, b"x" * 5 * MB)}), "1.5", "pass")

# --- h and the hunt: page basics
case("viewport fixed at 1024", raw(base()["/"].replace("width=device-width, initial-scale=1", "width=1024")), "2.1", "flag", "1024")
case("no viewport", raw(base()["/"].replace('name="viewport"', 'name="x"')), "2.1", "flag")
case("title inside a drawing", raw(base()["/"].replace(f"<title>{TITLE}</title>", "").replace("<h1>", "<svg><title>Logo</title></svg><h1>")), "3.1", "flag", "no title")
case("drawing before the real title", raw(base()["/"].replace("<head>", "<head><svg><title>x</title></svg>")), "3.1", "pass", "Rivera")
case("title Home", base(title="Home"), "3.1", "flag")
case("title of 63 characters", base(title="Rivera Plumbing Company - Licensed Plumbers in Elmhurst, IL 601"), "3.1", "pass")
case("two different H1", base(("<h2>What our", "<h1>What our"), ("say</h2>", "say</h1>")), "3.3", "flag")
case("same H1 twice for phone and desktop", base(("<h1>Plumbing in Elmhurst</h1>", "<h1>Plumbing in Elmhurst</h1><h1>Plumbing in Elmhurst</h1>")), "3.3", "pass")
case("H1 is a logo with alt text", base(("<h1>Plumbing in Elmhurst</h1>", '<h1><img src="/a.webp" alt="Rivera Plumbing"></h1>')), "3.3", "pass")
case("no H1", base(("<h1>Plumbing in Elmhurst</h1>", "<p>Plumbing</p>")), "3.3", "flag")
case("data in @graph", base(('{"@context":"https://schema.org","@type":"Plumber","name":"Rivera"}', '{"@graph":[{"@type":"WebPage"},{"@type":["Plumber"]}]}')), "3.4", "pass")
case("no business data", base(head=""), "3.4", "flag")
case("one stylesheet and jQuery are normal", base(head=HEAD + '<link rel=stylesheet href=/s.css><script src=/jq.js></script>', pages={"/s.css": "a{}", "/jq.js": "//"}), "1.7", "pass")
case("six scripts in the head", base(head=HEAD + "".join(f"<script src=/j{i}.js></script>" for i in range(6)), pages={f"/j{i}.js": "//" for i in range(6)}), "1.7", "flag")
case("sitemap named in robots.txt", base(pages={"/sitemap.xml": (404, {}, ""), "/maps/all.xml": SITEMAP, "/robots.txt": (200, TXT, "Sitemap: /maps/all.xml")}), "3.8", "pass")
case("no robots.txt but a sitemap", base(pages={"/robots.txt": (404, {}, "")}), "3.8", "pass")
case("no sitemap", base(pages={"/sitemap.xml": (404, {}, "")}), "3.8", "flag")
case("every address answers with a page", base(pages={"/sitemap.xml": page("Home", "", "<p>x</p>"), "/sitemap_index.xml": page("Home", "", "<p>x</p>"), "/wp-sitemap.xml": page("Home", "", "<p>x</p>")}),
     "3.8", "flag")
case("sitemap answers 503", base(pages={"/sitemap.xml": (503, {}, ""), "/robots.txt": (200, TXT, "")}), "3.8", "unknown")
case("robots.txt shuts Google out", base(pages={"/robots.txt": (200, TXT, "User-agent: Googlebot\nDisallow: /\n")}), "3.8", "flag", "Google")
case("homepage set to noindex", base(head=HEAD + '<meta name="robots" content="noindex, nofollow">'), "3.8", "flag", "noindex")

# --- wording checks
case("says not licensed or insured", base(("Licensed and insured", "We are not licensed or insured")), "6.2", "flag")
case("unlicensed helpers don't hide a license", base(("Licensed and insured", "Never hire an unlicensed plumber. We are licensed and bonded")), "6.2", "pass")
case("no license mentioned", base(("Licensed and insured. ", "")), "6.2", "flag")
case("review our terms", base(("What our customers say", "Fees"), ("Great reviews.", "Review our terms. Under the stars.")), "5.2", "flag")
case("homeowners are not the owner", base(("Family owned since 1998. ", "Homeowners trust us. "), ("About us</a>", "More</a>"), pages={"/about": "<p>call us now</p>"}), "6.1", "flag")
case("hours 8:00 to 17:00", base(("8am - 5pm", "8:00 to 17:00")), "4.6", "pass")
case("hours only on the contact page", base(("Open Mon-Fri 8am - 5pm. ", ""), pages={"/contact": CONTACT.replace("Call us today", "Mon-Sat 9-6")}), "4.6", "pass")
case("no hours", base(("Open Mon-Fri 8am - 5pm. ", "Open to ideas. ")), "4.6", "flag", "not spotted")
case("wix.com is not a social page", base(("https://facebook.com/rivera", "https://www.wix.com/about")), "6.4", "flag")
case("share button is not a profile", base(("https://facebook.com/rivera", "https://www.facebook.com/sharer/sharer.php?u=x")), "6.4", "flag")
case("no guarantee", base((" All work guaranteed.", " We can not guarantee arrival times.")), "6.5", "flag")
case("livestock.jpg is not a stock photo", base((IMG, '<img src="/livestock.jpg" alt="x">'), pages={"/livestock.jpg": WEBP}), "6.3", "unknown")
case("Shutterstock file name", base((IMG, '<img src="/uploads/shutterstock_123456789.jpg" alt="x">'), pages={"/uploads/shutterstock_123456789.jpg": WEBP}), "6.3", "flag")
case("a page in Spanish", raw(page("Plomería Rivera | Plomeros en Elmhurst", DESC, "<header>(630) 555-0123</header><h1>Plomería</h1><p>" + "Reparamos fugas y calentadores de agua en su casa con precios claros. " * 8 + "</p>", lang="es")),
     "5.2", "unknown", "English")
case("next step on inner pages", base(pages={"/about": "<h1>About</h1><p>Our history of the scheduler script</p>", "/contact": "<h1>x</h1>"}), "4.3", "flag")

case("English page with a wrong language tag", raw(base()["/"].replace('lang="en"', 'lang="de"')), "5.2", "pass")

# --- things site builders and Cloudflare do
case("Cloudflare hides an email address", base(("About us</a>", 'About us</a><a href="/cdn-cgi/l/email-protection#ab12">[email&#160;protected]</a>')), "6.6", "pass", never="cdn-cgi")
case("relative links with a base tag", base(('"/about"', '"about"'), head=HEAD + '<base href="/site/">', pages={"/site/about": "<p>call us now</p>"}), "6.6", "pass")
case("call button right under the heading, plain header", base((f'<a href="tel:+16305550123">{OLD}</a>', ""), ("<p>Family", '<a href="tel:6305550123">Call us</a><p>Family')), "4.1", "pass")
case("one-page site that only writes its email address", base((FORM, "hello@rivera.example"), (f'<a href="tel:+16305550123">{OLD}</a>', ""), ('<a href="/contact">Get a quote</a>', '<a href="#c">Contact</a>')),
     "4.4", "pass", "email address")
case("a page that is one big picture", raw('<html lang="en"><head><title>Rivera Plumbing of Elmhurst</title></head><body><img src="/a.webp" alt="All our details"></body></html>'), "4.1", "unknown", "pictures")

# --- i. robots.txt
SHUT = {"/robots.txt": (200, TXT, "User-agent: *\nDisallow: /private/\n")}
case("disallowed contact page", base((FORM, ""), ('"/contact"', '"/private/contact"'), pages=SHUT), "4.2", "unknown", "robots.txt")
case("disallowed links are not broken", base(('"/about"', '"/private/about"'), pages=SHUT), "6.6", "unknown", "robots.txt")
case("disallowed picture has no size", base(('"/a.webp"', '"/private/a.webp"'), pages=SHUT), "1.6", "unknown", "robots.txt")


@pytest.fixture(scope="module")
def results():
    def go(c):
        site = Site(c[1])
        try:
            return check(site)
        finally:
            site.close()
    with ThreadPoolExecutor(6) as pool:
        return dict(zip([c[0] for c in CASES], pool.map(go, CASES)))


def test_case_names_are_unique():
    assert len({c[0] for c in CASES}) == len(CASES) >= 100


@pytest.mark.parametrize("name,_pages,cid,want,says,never", CASES, ids=[c[0] for c in CASES])
def test_situation(results, name, _pages, cid, want, says, never):
    r = results[name]
    assert r.raw["ok"], r.raw
    text = r.words(cid)
    assert r.state(cid) == want, f"{cid} should be {want}, got {r.state(cid)}: {text}"
    if says:
        assert re.search(says, text), text
    if never:
        assert never not in text, text


# ---------------------------------------------------------------- healthy sites, one per trade

@pytest.fixture(scope="module")
def trades():
    def go(k):
        site = Site(GOOD[k][0]())
        try:
            return k, (check(site), check(site, "light"), check(site, "pro"))
        finally:
            site.close()
    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(go, GOOD))


@pytest.mark.parametrize("trade", GOOD)
def test_a_healthy_site_gets_no_false_alarm(trades, trade):
    full, light, _pro = trades[trade]
    wrong = {i: full.words(i) for i in full.flags if i != "3.7"}        # the test server has no HTTPS: that one is true
    assert not wrong
    # and it holds the grade at a B, in the paid report. The free check, typed with http, can't say if a secure address works
    assert (full.raw["grade"], full.raw["score"]) == ("B", 89) and "limited" not in full.raw
    assert re.match(r"Our checks add up to (9\d|100) out of 100\. But one important problem holds your grade down: Browsers call", full.raw["grade_line"])
    assert full.report["grade_line"] == full.raw["grade_line"] and full.raw["grade_line"] in full.md
    assert light.raw["requests_made"] == 3 and light.raw["grade"] == "A" and light.raw["grade_line"]
    assert [t["title"] for t in light.raw["top"]] == ["Your old address doesn't lead to a secure one (https)"]


@pytest.mark.parametrize("trade", GOOD)
def test_pro_pages_of_a_healthy_site_are_not_called_broken(trades, trade):
    pro = trades[trade][2]
    assert (pro.raw["grade"], pro.raw["score"]) == ("B", 89)                  # no https on the test server
    for p in pro.report["pages"]:
        assert "status" not in {i["id"] for i in p["issues"]}, p


def test_advice_fits_the_trade():
    """The same bare site, as different businesses: only the plumber is asked for a license, area or guarantee."""
    def bare(what, title, words):
        return raw(page(title, DESC, f"<header>(630) 555-0123</header><h1>{what}</h1><p>{words}</p><a href='/contact'>Contact</a>"),
                   **{"/contact": "<h1>Contact</h1><p>Hello.</p>"})
    sites = {"plumber": bare("Plumbing and drain repair", "Rivera Plumbing | Water Heater Repair", "Leaks and water heaters."),
             "bakery": bare("Bread and pastries", "Mill Bakery | Bread, Cakes and Coffee", "Croissants and coffee."),
             "florist": bare("Bouquets and gifts", "Petal Florist | Flowers and Gifts", "Our flower shop."),
             "barber": bare("Haircuts and shaves", "Main Street Barber | Haircuts", "Hair and beard."),
             "dentist": bare("Gentle dentistry", "Lee Dental | Family Dentist", "Patients welcome."),
             "lawyer": bare("Wills and probate", "Dunn Law Firm | Estate Planning Attorney", "Legal help."),
             "unknown": bare("Welcome to Northwind", "Northwind | Welcome to our place here", "Good things happen.")}

    def go(k):
        s = Site(sites[k])
        try:
            return k, check(s)
        finally:
            s.close()
    with ThreadPoolExecutor(4) as pool:
        got = dict(pool.map(go, sites))
    for cid in ("4.5", "6.2", "6.5"):
        assert got["plumber"].state(cid) == "flag", cid
        for k in set(sites) - {"plumber"}:
            assert got[k].state(cid) == "unknown", (k, cid, got[k].words(cid))
    for k in ("bakery", "florist", "barber"):
        assert got[k].state("4.2") == "unknown"
        assert "address" in got[k].words("4.6") and "towns" not in got[k].words("4.6")
    assert "towns you serve" in got["plumber"].words("4.6")
    assert "appointment" in got["dentist"].words("4.2")
    for k in set(sites) - {"plumber"}:
        text = json.dumps(got[k].report["findings"]).lower()
        for word in ("license", "quote form", "their home", "service area", "crew", "trucks"):
            assert word not in text, (k, word)


# ---------------------------------------------------------------- saying up front that a page can't be judged

@pytest.mark.parametrize("mode", ["light", "full", "pro"])
def test_javascript_page_gets_no_grade_and_says_why_up_front(mode):
    site = Site(raw(SPA % (TITLE, '<div id="root"></div><noscript>You need to enable JavaScript to run this app.</noscript>')))
    r = check(site, mode)
    site.close()
    assert r.raw["ok"] and r.raw["grade"] is None and r.raw["score"] is None
    assert r.raw["limited"]["code"] == "javascript" and "JavaScript" in r.raw["limited"]["reason"]
    if mode == "light":
        assert r.raw["requests_made"] == 3 and [t["title"] for t in r.raw["top"]] == ["Your old address doesn't lead to a secure one (https)"]
        return
    assert r.report["limited"] == r.raw["limited"]
    assert set(r.flags) == {"3.7"}                                            # true, and measured
    assert all(c["score"] is None for c in r.report["categories"])
    assert r.state("2.1") == r.state("3.1") == "pass"
    top = r.md[:900]
    assert "NO GRADE" in top and "JavaScript" in top and "not a fault of the website" in top
    assert "None" not in r.md and "out of 100" not in r.md


def test_forwarding_to_facebook_and_stand_in_pages_are_not_graded():
    def one(pages):
        s = Site(pages)
        r = check(s, "light")
        s.close()
        return r.raw
    assert "stand-in" in one({"/": "<html><head><title>Welcome to nginx!</title></head><body><h1>Welcome to nginx!</h1></body></html>"})["error"]
    assert "stand-in" in one({"/": "<html><head><title>rivera.example</title></head><body><p>This domain is for sale</p></body></html>"})["error"]
    assert "asks for a password" in one({"/": (302, {"Location": "/password"}, ""), "/password": "<title>Shop</title><form><input type='password' name='password'></form>"})["error"]
    assert "not a web page" in one({"/": (200, {"Content-Type": "application/pdf"}, b"%PDF-1.4")})["error"]
    ok = one(raw(page("Home Security Check-Ups | Access Denied Locksmiths", DESC, BODY)))
    assert ok["ok"], ok                                                       # a real page that only mentions such words


# ---------------------------------------------------------------- weight on other hosts, unknown sizes

def test_big_photos_on_another_host_are_counted():
    cdn = Site({f"/b{i}.jpg": (200, JPG, b"x" * 6 * MB) for i in range(5)})
    imgs = "".join(f'<img src="{cdn.base}/b{i}.jpg" alt="x">' for i in range(5))
    site = Site(base((IMG, imgs)))
    r = check(site)
    site.close()
    cdn.close()
    assert r.state("1.5") == "flag" and "30.0 MB" in r.words("1.5")
    assert r.state("1.6") == "flag" and "5 of 5" in r.words("1.6")
    assert sum(1 for m, _p in cdn.seen if m == "GET") == 0                    # their size was stated: nothing was downloaded


def test_a_page_is_never_passed_on_sizes_nobody_knows():
    cdn = Site({"*": (403, {}, "")})
    site = Site(base((IMG, "".join(f'<img src="{cdn.base}/b{i}.jpg" alt="x">' for i in range(5)))))
    r = check(site)
    site.close()
    cdn.close()
    assert r.state("1.5") == "unknown" and "at least" in r.words("1.5") and "5 files" in r.words("1.5")
    assert r.state("1.6") == "unknown"


# ---------------------------------------------------------------- manners: robots.txt, HEAD-less servers, request counts

def test_robots_is_read_first_once_and_obeyed_everywhere():
    links = "".join(f'<a href="/private/{i}">Contact {i}</a><img src="/private/{i}.webp" alt="x"><script src="/private/{i}.js"></script>' for i in range(8))
    pages = base(("About us</a>", 'About us</a><a href="/hop">Offers</a>' + links), pages=dict(SHUT))
    pages["/hop"] = (302, {"Location": "/private/offers"}, "")
    site = Site(pages)
    r = check(site)
    site.close()
    paths = [p for _m, p in site.seen]
    assert not [p for p in paths if p.startswith("/private")]
    assert paths.count("/robots.txt") == 1 and paths.index("/robots.txt") == 1
    assert "6.6" not in r.flags and "4.4" not in r.flags
    assert "robots.txt asks robots to stay out" in r.words("6.6")
    assert r.raw["requests_made"] == len(paths)


def test_one_rule_for_robots_everywhere():
    """No file (any 4xx, or a web page in its place) is no rule. An error means nobody knows what it asks: we stay out, in every
    part of the checker, and say so. That is how search engines read it (RFC 9309)."""
    for answer in ((404, {}, "no"), (403, {}, "no"), (401, {}, "no"), page("Home", "", "<p>User-agent: *</p>")):
        site = Site(base(pages={"/robots.txt": answer}))
        r = check(site, "pro")
        site.close()
        assert r.state("6.6") == "pass" and "/about" in [p for _m, p in site.seen], answer
        assert r.report["pages"] and all(p["passed"] for p in r.report["pages"]), answer
    for status in (500, 503):
        site = Site(base(pages={"/robots.txt": (status, {}, "no")}))
        r = check(site, "pro")
        site.close()
        assert {p for _m, p in site.seen} == {"/", "/robots.txt"}
        assert r.state("6.6") == r.state("4.3") == r.state("1.5") == r.state("3.8") == "unknown" and str(status) in r.words("3.8")
        assert r.raw["grade"] and all(p["passed"] == 0 and not p["issues"] for p in r.report["pages"])


def test_utf8_page_without_a_charset_reads_right():
    html = base(title="Café Olé Plumbing | José Núñez, Elmhurst")["/"].replace('<meta charset="utf-8">', "")
    site = Site(raw((200, {"Content-Type": "text/html"}, html.encode("utf-8"))))
    r = check(site)
    site.close()
    assert "Café Olé Plumbing | José Núñez" in r.words("3.1")


def test_a_secure_address_that_does_not_work_is_a_finding_not_a_dead_end():
    site = Site(base())
    r = check(site.base.replace("http://", "https://"), "light")
    site.close()
    if r.raw["ok"]:                                                           # plain http on the same port: found by the fallback
        assert any("https" in t["title"] or "certificate" in t["title"].lower() for t in r.raw["top"])
        assert r.raw["requests_made"] <= 3
    else:
        assert r.raw["fatal"]


# ---------------------------------------------------------------- plain words

def test_what_was_seen_is_said_in_plain_words(results, trades):
    from plain_words import jargon
    for r in list(results.values()) + [t[0] for t in trades.values()]:
        for f in r.report["findings"]:
            text = " ".join((f["title"], f["measured"], f["fix"], f["why"], f["effort"], f["method"]))
            assert not jargon(text), (jargon(text), text)
        for x in r.report["passed"]:
            assert not jargon(x["measured"]), (jargon(x["measured"]), x)
        for x in r.report["not_measured"]:
            assert not jargon(x["reason"]), (jargon(x["reason"]), x)
