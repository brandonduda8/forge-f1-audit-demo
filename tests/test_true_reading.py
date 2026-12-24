"""Reading a page the way a person would: phones, hours, places, reviews, trades, email names, encodings.
Pure functions, no network. Every line is a phrasing seen on ordinary small-business sites."""
import os
import sys
import time

import pytest
from bs4 import BeautifulSoup

import audit_pipeline as ap
import f1_measure
import f1_net
import f1_pages
import f1_read as rd
import f1_trust
from conftest import ACME, ROOT, acme_routes


def soup(html):
    return BeautifulSoup(html, "lxml")


def read(html):
    s = soup(f"<html><body>{html}</body></html>")
    return s, rd.PageText(s.body)


# ---------------------------------------------------------------- phone numbers

@pytest.mark.parametrize("text", [
    "(630)555-0123", "(630) 555-0123", "630.555.0123", "630-555-0123", "+1 630 555 0123", "+1 (630) 555-0123", "1.630.555.0123", "6305550123",
    "630 555 0123", "630\u00a0555\u20110123", "(630) 555\u20130123", "630 - 555 - 0123", "Phone: 630/555-0123", "tel.630.555.0123",
    "Text or call 6305550123.", "Phone/Fax: 630-555-0123", "License? Call 630-555-0123", "1-800-FLOWERS", "1-800-GOT-JUNK", "1 (800) 555-0199",
    "630-555-ROOF", "020 7946 0958", "+44 20 7946 0958", "Call: 02079460958", "0412 345 678", "1300 123 456", "+49 30 901820"])
def test_phone_numbers_are_recognised(text):
    assert rd.find_phones(text)


@pytest.mark.parametrize("text", [
    "2024-12-25", "12/25/2024", "2024.12.25", "01-02-2024 10:30", "01 02 2024", "$1,234,567", "$250 $500 $1000", "250 500 1000", "10,000 5,000 2000",
    "60126-1234", "Elmhurst, IL 60126", "Order #6305550123", "Order number 630-555-0123", "SKU 8005551234", "Lic. 6305550123", "Fax: 630-555-0123",
    "ISBN 978-0-13-468599-1", "9780134685991", "4111 1111 1111 1111", "1734567890", "41.8995, -87.9403", "192.168.1.100", "Over 800 WINDOWS installed", "1998 2024"])
def test_other_numbers_are_not_phones(text):
    assert rd.find_phones(text) == []


@pytest.mark.parametrize("href,ok", [("tel:+16305550123", True), ("TEL:630-555-0123", True), (" tel:(630)%20555-0123", True), ("tel:1-800-FLOWERS", True),
                                     ("tel:911", False), ("tel:", False), ("tel:#", False), ("mailto:a@b.c", False)])
def test_call_links_must_dial_something(href, ok):
    assert rd.tel_ok(href) is ok


# ---------------------------------------------------------------- plain statements

SAYS = {
    "hours": (rd.says_hours,
              ["Mon-Fri: 8am-5pm", "Monday - Friday 8:00 AM - 5:00 PM", "M-F 8-5", "Mo\u2013Fr 08.00\u201317.00", "Open daily 11am \u2013 10pm", "Hours: 9-5 Monday thru Friday",
               "Open 24/7", "Closed Sundays", "Hours 10:00-18:00", "We're open until 9pm", "Mon<br>8:00 a.m. \u2013 5:00 p.m.", "<table><tr><td>Monday</td><td>8 AM to 5 PM</td></tr></table>",
               "Friday &amp; Saturday 5pm\u2013midnight", "By appointment only", "Lunch: 11:30am\u20132pm Tue-Fri", "Wednesday: Closed", "Hours: 9 to 5", "Office is staffed from nine to five", "Kitchen closes at 9", "Lunch 11:30-2, dinner 5-9"],
              ["Open house on 5 May", "Satisfaction guaranteed since 1995", "Open to new ideas", "Sunday school", "Saturday specials", "Friday night live",
               "Our team is open and honest, 24 people", "Read chapters 9-5 of the book", "Open house: Saturday 6 pm - 9 pm, June 14", "June 14, Saturday 6 pm - 9 pm", "Concert Friday 7pm-9pm", "Work takes 2-3 hours"]),
    "area": (rd.says_area,
             ["Serving Elmhurst and Lombard", "Proudly serving DuPage County", "Areas we serve: Elmhurst", "Chicago and surrounding suburbs", "We cover all of DuPage County", "Free visits in Plainfield, Joliet and Oswego", "We proudly serve the western suburbs", "Based in Lombard, IL"],
             ["Now serving breakfast", "Serving size: 2", "serving you since 1990", "We serve fresh food", "Self-serve kiosk", "We do not serve Cook County", "Closed in January, February and March", "Classes in English, Spanish and Polish", "We specialize in Roofing, Siding and Gutters", "Trust us in Wills, Trusts and Probate", "Thanks to Maria, Tom and Lee"]),
    "address": (rd.says_address,
                ["123 Main St, Elmhurst, IL 60126", "18 Mill Street", "200 W Front St.", "1500 N. Lake Shore Drive", "10 Downing Street, London SW1A 2AA"],
                ["We have 5 great ways to help", "30 years on the way to success", "100 percent the best place", "in 2024 our way"]),
    "response": (lambda s, t: rd.says_response(t),
                 ["We respond within 1 hour", "Same-day service", "24/7 emergency", "We'll get back to you within one business day", "30-minute response", "Next-day appointments", "We come the same day"],
                 ["within 5 miles of downtown", "within our community", "Day spa", "two hours of fun"]),
    "reviews": (rd.says_reviews,
                ["What our clients say", "Testimonials", "Read our Google reviews", "Rated 4.9 by customers", "\u2605\u2605\u2605\u2605\u2605", "120+ reviews", "<h3>Reviews</h3><p>Quick and kind.</p>", "<a href='/r'>Reviews</a>"],
                ["Review our terms", "We review your policy", "dinner under the stars", "peer-reviewed", "&ldquo;We do it right the first time.&rdquo; - Sam Ortiz, Owner", "&ldquo;The time is always right to do right.&rdquo; - Martin Luther King, Jr.", "Please review the agreement", "rated 5 amps", "stars and stripes"]),
    "about": (rd.says_about,
              ["About us", "Meet Dr. Lee", "Family-owned and operated", "Owner Jim Smith", "Hi, I'm Dana, the owner of Rivera", "Hi, I'm Dana! I have photographed families", "Our pastor Fr. Kevin", "A husband and wife team", "<a href='/a'>About</a>"],
              ["homeowners trust us", "home owner tips", "business owners love us", "For pet owners", "owner's manual", "How about a coffee", "Since 1998", "founded in 1988", "Established 2004", "20 years of experience"]),
    "license": (lambda s, t: rd.says_license(t),
                ["Licensed &amp; insured", "Fully insured", "License #055-012345", "Lic. # 12345", "Lic. #104.017234", "We carry full liability and workers' comp", "Never hire an unlicensed plumber. We are licensed."],
                ["not licensed", "We are not licensed or insured", "unlicensed", "We aren't insured", "We accept most insurance", "License agreement", "creative license", "We are not licensed in Wisconsin yet", "Hiring: must have a valid CDL license"]),
    "guarantee": (lambda s, t: rd.says_guarantee(t),
                  ["Satisfaction guaranteed", "1-year warranty", "We guarantee our work", "money-back"],
                  ["no guarantee", "cannot guarantee", "without warranty of any kind", "We do not guarantee"]),
}


@pytest.mark.parametrize("what", SAYS)
def test_statements_are_read_as_a_person_reads_them(what):
    f, yes, no = SAYS[what]
    assert [t for t in yes if not f(*read(f"<p>{t}</p>"))] == []
    assert [t for t in no if f(*read(f"<p>{t}</p>"))] == []


@pytest.mark.parametrize("want,title,h1", [
    ("home", "Lawn Care & Landscaping in Naperville | GreenCo", "Mowing and more"), ("home", "ABC Heating & Cooling - Furnace Repair", "AC and furnace"),
    ("home", "Two Guys Moving Company", "Movers"), ("restaurant", "The Daily Grind | Coffee Shop", "Espresso and pastries"), ("restaurant", "Rosie's Bakery and Catering", "Wedding cakes"),
    ("shop", "Books & Co - Independent Bookstore", "Shop new arrivals"), ("salon", "Bella Nails & Spa", "Manicures"), ("health", "Paws Veterinary Clinic", "Pets and patients"),
    ("professional", "Lee CPA | Tax and Accounting", "Bookkeeping"), ("professional", "Homes by Ana - Realtor", "Real estate"), ("other", "Mike's Auto Repair", "Brakes and oil change"),
    ("unknown", "Acme Industries", "We make widgets"),
    # a street or a town may borrow the word: a name ends in its trade
    ("salon", "Church Street Barbers | Church Street, Evanston", "Fades, beards and haircuts"), ("home", "Chapel Hill Plumbing | Chapel Hill, NC", "Drains and water heaters"), ("shop", "Falls Church Florist", "Bouquets in Falls Church"),
    ("home", "Academy Plumbing", "Leaks and drains in Elgin"), ("restaurant", "The Law Firm Cafe", "Espresso in the old law office"), ("professional", "Hotel Street Attorneys", "Lawyers on Hotel Street"),
    ("church", "First Church of Lombard", "Sunday worship at 10"), ("church", "Chapel Hill Bible Church", "Come and worship with us"), ("school", "Oak Academy", "Admissions and tuition"), ("other", "Hotel Baker", "Rooms on the river"),
    # one word alone proves nothing
    ("unknown", "The Old Chapel", "Come by and see us"), ("unknown", "Academy", "We are open"), ("unknown", "Church Street Partners", "We help you grow"), ("unknown", "Church Street Studio", "Have a little faith in yourself"), ("unknown", "Parking Lot Striping Pros", "Lines that last")])
def test_the_trade_is_read_from_the_page(want, title, h1):
    s = soup(f"<html><head><title>{title}</title></head><body><h1>{h1}</h1></body></html>")
    assert rd.business_kind(s, rd.PageText(s.body), [])["id"] == want


def test_the_trade_named_in_the_business_data_wins():
    s = soup("<title>Plumbing Supply and Roofing Books</title>")
    assert rd.business_kind(s, rd.PageText(s), ["WebSite", "Bakery"])["id"] == "restaurant"


@pytest.mark.parametrize("lang,text,want", [
    ("es", "Reparamos fugas en su casa con precios claros y el mejor servicio de la ciudad para los clientes. " * 3, False),
    ("en", "Reparamos fugas en su casa con precios claros y el mejor servicio de la ciudad para los clientes. " * 3, False),
    ("nl", "Wij zijn de bakker van het dorp en bakken met liefde voor onze klanten in een warme winkel. " * 3, False),
    ("", "\u041c\u044b \u0447\u0438\u043d\u0438\u043c \u0442\u0440\u0443\u0431\u044b " * 10, False),
    ("de", "We fix leaks for you and your family with clear prices, and our team is happy to help. " * 3, True),
    ("en", "Espresso 3 Latte 4 Mocha 5 Bagel 3 Muffin 4 Scone 3 Cookie 2 Tart 6 Quiche 7 Sandwich 9 Soup 6 Salad 8 " * 4, True)])
def test_other_languages_are_noticed_and_menus_are_not_one(lang, text, want):
    s = soup(f'<html lang="{lang}"><body><p>{text}</p></body></html>')
    assert rd.is_english(s, rd.PageText(s.body)) is want


@pytest.mark.parametrize("url,want", [("https://form.jotform.com/1", "Jotform"), ("https://notjotform.com/x", None), ("https://docs.google.com/document/1", None),
                                      ("https://docs.google.com/forms/d/1", "Google Forms"), ("//embed.typeform.com/x", "Typeform"), ("https://squareup.com/us/en", None),
                                      ("https://example.com/?u=calendly.com", None), ("http://[x/", None)])
def test_form_services_are_matched_on_their_own_address(url, want):
    assert rd.service_of(url) == want


# ---------------------------------------------------------------- pages from common site builders are ordinary pages

@pytest.mark.parametrize("html", [
    '<div id="SITE_CONTAINER"><div id="main_MF"><header>Rivera</header><h1>Plumbing</h1><p>%s</p></div></div><script src="https://static.parastorage.com/x.js"></script>',      # Wix
    '<div id="siteWrapper"><h1>Plumbing</h1><p>%s</p></div><script src="https://assets.squarespace.com/x.js"></script>',
    '<div id="__next"><main><h1>Plumbing</h1><p>%s</p></main></div><script src="/_next/static/main.js"></script>',
    '<div id="page-container"><div id="et-main-area"><h1>Plumbing</h1><p>%s</p></div></div><noscript>Enable JavaScript for the map</noscript><script src="/divi.js"></script>',
    '<h1>Plumbing</h1><p>%s</p><div id="app"></div><script src="/booking-widget.js"></script>',      # a widget's mount point on a full page
])
def test_builder_pages_with_text_are_judged(html):
    s = soup("<body>" + html % ("We fix leaks and drains in your home with clear prices. " * 20) + "</body>")
    assert rd.limits(s, rd.PageText(s.body)) is None


# ---------------------------------------------------------------- email names, sharing a builder's address

def test_the_name_the_owner_registered():
    for host, org in [("example.com", "example.com"), ("a.b.example.com", "example.com"), ("shop.smith.co.uk", "smith.co.uk"), ("www.joes.com.au", "joes.com.au"),
                      ("smith.co.nz", "smith.co.nz"), ("x.school.nz", "x.school.nz"), ("mail.acme.co", "acme.co")]:
        assert f1_trust.org_domain(host) == org
    assert f1_trust.landlord("joes.wixsite.com") == "wixsite.com" and f1_trust.landlord("wixsite.com.example.org") is None


def test_an_address_lent_by_a_site_builder_is_not_blamed_for_email(monkeypatch):
    monkeypatch.setattr(f1_trust, "TXT_LOOKUP", lambda *a, **k: ("nxdomain", []))
    rows = {}
    f1_trust.add_checks(lambda cid, v, m, note="": rows.__setitem__(cid, (v, note)), {}, type("R", (), {"headers": {}})(), soup("<p>x</p>"),
                        "https://joes.square.site/", "https://joes.square.site/", True, None)
    assert rows["8.5"][0] is None and "square.site" in rows["8.5"][1] and rows["8.6"][0] is None


def test_security_settings_inside_the_page_count():
    s = soup('<meta http-equiv="Content-Security-Policy" content="default-src \'self\'"><meta name="referrer" content="no-referrer">')
    assert f1_trust.other_headers(type("R", (), {"headers": {}})(), s)["present"] == ["content-security-policy", "referrer-policy"]


# ---------------------------------------------------------------- a website that doesn't exist, and our own bad day

class _Req:
    def __init__(self, error):
        self.error = error

    def get(self, url, **kw):
        raise OSError(self.error)


def test_an_unknown_name_is_broken_only_when_our_own_lookups_work(monkeypatch):
    gone = _Req("could not resolve partner.com: [Errno -2] Name or service not known")
    monkeypatch.setattr(f1_net, "our_lookups_work", lambda: True)
    assert f1_net.Net(gone, "ua", "https://a.com/").look("https://partner.com/").verdict == "gone"
    monkeypatch.setattr(f1_net, "our_lookups_work", lambda: False)
    assert f1_net.Net(gone, "ua", "https://a.com/").look("https://partner.com/").verdict == "unsure"
    monkeypatch.setattr(f1_net, "our_lookups_work", lambda: True)
    for err in ("could not resolve partner.com: [Errno -3] Temporary failure in name resolution", "connection reset by peer", "timed out", "[Errno 111] Connection refused"):
        assert f1_net.Net(_Req(err), "ua", "https://a.com/").look("https://partner.com/").verdict == "unsure", err


def test_www_and_plain_are_one_site_and_base_tags_are_followed():
    assert f1_net.site_key("https://www.a.com/x") == f1_net.site_key("http://a.com:80/")
    assert f1_net.base_of(soup('<base href="/shop/">'), "https://a.com/x") == "https://a.com/shop/"
    assert f1_net.join("https://a.com/", "http://[x/") == (None, "bad") and f1_net.join("https://a.com/", "mailto:x@y.z") == (None, None)
    links = f1_pages.choose_pages("https://a.com/", [("https://www.a.com/about", "nav")], [])
    assert links == ["https://a.com/about"]


# ---------------------------------------------------------------- slow once is not slow

def test_a_slow_first_answer_is_timed_again(fake_web, tmp_path):
    times = iter([2600, 300, 280])
    routes = acme_routes()
    web = fake_web(routes)
    real = web._resp

    def resp(method, url):
        r = real(method, url)
        if url == ACME + "/" and method == "GET":
            r.elapsed = __import__("datetime").timedelta(milliseconds=next(times))
        return r
    web._resp = resp
    row = f1_measure.measure("Acme", ACME + "/", str(tmp_path))["checks"]["1.1"]
    assert row["value"] == 280 and row["facts"]["tries"] == 3
    d = ap.score({"checks": {"1.1": row}})["check_scores"]["1.1"]
    assert d["score"] == 1 and "one server of ours" in d["why"] and "3 tries" in d["why"]


# ---------------------------------------------------------------- the grade and the report

def test_no_grade_from_too_few_answers():
    few = ap.score({"checks": {"2.1": {"value": True, "method": "m"}, "2.4": {"value": ["tel:1"], "method": "m"}}})
    assert few["grade"] is None and few["total"] is None and few["limited"]["code"] == "too_little"
    assert few["categories"]["Mobile"]["score"] == 100 and few["categories"]["Speed"]["score"] is None


def test_report_wording_follows_the_score():
    from test_scoring import all_pass_evidence
    sc = ap.score(all_pass_evidence())
    md = ap.build_report("x", "https://x.example/", all_pass_evidence(), sc, "2026-12-24", "x.example", variant="selfserve")
    assert "No graded area stands out as weak" in md and "weakest" not in md and "leak" not in md.lower()


def test_certificate_problems_are_named_no_further_than_seen(monkeypatch):
    sys.path[:0] = [os.path.join(ROOT, "selfserve", "api")]
    import runner
    p = runner._certificate_problem
    assert p("certificate verify failed: certificate has expired") == "expired"
    assert p("certificate verify failed: Hostname mismatch, certificate is not valid for 'x'") == "wrong name"
    assert p("certificate verify failed: unable to get local issuer certificate") == "unverified"
    assert p("[SSL: WRONG_VERSION_NUMBER] wrong version number") == "broken"
    row = {"3.7": {"value": {"https": False, "cert": None}, "method": "m"}}
    s = ap.score({"checks": row, "https_error": "expired"})["check_scores"]["3.7"]
    assert s["score"] == 0 and s["severity"] == "CRITICAL" and "expired" in s["why"]
    s = ap.score({"checks": row, "https_error": "broken"})["check_scores"]["3.7"]
    assert "did not work" in s["why"] and "severity" not in s


def test_odd_text_never_stalls_the_reader():
    for bit in ("630 555 ", "mon ", "not ", "within ", "9 A ", "80-A-A-A-A-", "{{", "x", "+1 ", "9", "0123 ", "hours 9 - 5 ", "- ", "N. ", "1 A ", "we ", "reply ", "what our ", "Serving ", "all of a ",
                "1 rue ", "open ", "9 9 ", "(0", "i'm ", "a-", "throughout x ", "in Ab, ", "in Ab Cd, Ef ", "Ab Cd, Ef ", "\" ab ", "Ab C. ", "calls 24/7 ", "we do again ", "hours 9 ", "reviews ", "no reviews ", "not a b c ", "church street ", "lunch 1-2 ",
                "| Church ", "june 14, "):
        s = soup("<html><head><title>" + bit * 300 + "</title></head><body><p>" + bit * (190_000 // len(bit)) + "</p></body></html>")
        t = time.thread_time()                       # this thread's own work: what else the machine is doing doesn't count
        f1_measure.page_facts(s)
        assert time.thread_time() - t < 6, bit


def test_a_headline_counts_with_the_level_it_is_given():
    from bs4 import BeautifulSoup
    import f1_trust
    order = lambda html: f1_trust.heading_order(BeautifulSoup(html, "lxml"))["skips"]      # noqa: E731
    assert order('<h1>a</h1><h4 aria-level="2">b</h4><h4 aria-level="3">c</h4>') == []
    assert order('<h1>a</h1><h4 aria-level="x">b</h4>') == ["h1 to h4"] and order('<h1>a</h1><h2 aria-level="4">b</h2>') == ["h1 to h4"]
