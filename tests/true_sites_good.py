"""One realistic, healthy website per trade. The right answer for each: nothing to flag except that
the local test server has no HTTPS (3.7). Each also carries quirks that real sites have."""
from true_site import ROBOTS, SITEMAP, TXT, WEBP, XML, page

FOOT = '<footer><p>&copy; 2026</p><a href="/privacy-policy">Privacy</a> <a href="{fb}">Facebook</a></footer>'


def _site(home, **more):
    pages = {"/": home, "/robots.txt": ROBOTS, "/sitemap.xml": SITEMAP, "/privacy-policy": page("Privacy", "x", "<h1>Privacy</h1>")}
    pages.update({("/" + k if not k.startswith("/") else k): v for k, v in more.items()})
    return pages


# --- home service: Elementor-style top bar outside <header>, Gravity Forms field names, WordPress/Yoast @graph data,
#     jQuery plus normal style files, a sitemap index named only in robots.txt
def plumber():
    home = page(
        "Rivera Plumbing | Drain &amp; Water Heater Repair in Elmhurst, IL",
        "Family-owned plumbers for Elmhurst and DuPage County. Drain cleaning, water heaters and leak repair with upfront prices. Call today.",
        """<div class="topbar"><a href="tel:+16305550123"><svg viewBox="0 0 1 1"><title>Phone</title></svg> (630)555-0123</a></div>
<header><a href="/"><img src="/logo.webp" alt="Rivera Plumbing"></a><nav><a href="/">Home</a><a href="/drain-cleaning/">Drain Cleaning</a>
<a href="/water-heaters/">Water Heaters</a><a href="/about/">About</a><a href="/contact/">Contact</a></nav></header>
<main><section><h1>Plumbing repairs in Elmhurst, done today</h1><p>Leaks, clogs and water heaters fixed the same day by a licensed, bonded and insured plumber.</p>
<a class="btn" href="/contact/">Request service</a></section>
<section><h2>What our customers are saying</h2><blockquote>They came within an hour. &mdash; Dana</blockquote></section>
<section><h2>Hours</h2><table><tr><td>Monday&ndash;Friday</td><td>7:30&nbsp;AM &ndash; 6&nbsp;PM</td></tr><tr><td>Sunday</td><td>Closed</td></tr></table>
<p>Proudly serving Elmhurst, Villa Park and Lombard. Every repair carries a one-year warranty.</p></section>
<section><h2>Tell us what's wrong</h2><form method="post" id="gform_1" action="/#gf_1">
<label for="input_1_1">Your name</label><input id="input_1_1" name="input_1"><label for="input_1_2">Phone</label><input id="input_1_2" name="input_2" type="tel">
<label for="input_1_3">What is the problem?</label><textarea id="input_1_3" name="input_3"></textarea>
<input type="text" name="input_9" style="position:absolute;left:-9999px" tabindex="-1"><input type="submit" value="Send"></form></section></main>
""" + FOOT.format(fb="https://www.facebook.com/riveraplumbing") + '<a href="https://maps.app.goo.gl/abc">Directions</a>',
        """<link rel="stylesheet" href="/a.css"><link rel="stylesheet" href="/b.css"><link rel="stylesheet" href="/c.css"><script src="/jquery.js"></script>
<script async src="/tag.js"></script><script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"WebSite","name":"Rivera"},
{"@type":["Plumber","LocalBusiness"],"name":"Rivera Plumbing","openingHours":"Mo-Fr 07:30-18:00"}]}</script>""")
    sub = "<header><a href='/contact/'>Contact</a></header><h1>%s</h1><p>We fix it.</p>"
    css = (200, {"Content-Type": "text/css"}, "a{color:#000}")
    js = (200, {"Content-Type": "text/javascript"}, "//")
    return _site(home, **{"/drain-cleaning/": page("Drain cleaning", "d", sub % "Drains"), "/water-heaters/": page("Water heaters", "d", sub % "Heaters"),
                          "/about/": page("About Rivera", "d", sub % "About"), "/contact/": page("Contact", "d", "<h1>Contact</h1><a href='tel:6305550123'>Call</a>"),
                          "/logo.webp": WEBP, "/a.css": css, "/b.css": css, "/c.css": css, "/jquery.js": js, "/tag.js": js,
                          "/sitemap.xml": (404, {}, "no"), "/sitemap_index.xml": (200, XML, "<sitemapindex></sitemapindex>"),
                          "/robots.txt": (200, TXT, "User-agent: *\nDisallow: /wp-admin/\nSitemap: /sitemap_index.xml\n")})


# --- bakery: no form, no license, no service area, no guarantee: none of these is a fault. Every visitor is
#     "served"; photos are lazy with a small first picture; the menu is a PDF.
def bakery():
    home = page(
        "Mill Street Bakery | Sourdough and Pastries in Lombard, IL",
        "Naturally leavened bread, croissants and birthday cakes baked every morning on Mill Street in downtown Lombard. Stop by or call to order.",
        """<header><img src="/logo.webp" alt="Mill Street Bakery"><nav><a href="/menu.pdf">Menu</a><a href="/our-story">Our Story</a><a href="/visit">Visit</a></nav>
<a href="tel:630.555.0142">630.555.0142</a></header><h1>Bread worth getting up for</h1><p>Baked fresh daily by two sisters since 2009.</p>
<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" data-src="/loaf.webp" alt="A sourdough loaf"><h2>Reviews</h2><p>&#9733;&#9733;&#9733;&#9733;&#9733; Best croissant in town.</p>
<h2>Visit us</h2><p>Tue &ndash; Sun, 6am&ndash;2pm (or until we sell out)</p><address>18 Mill St, Lombard, IL 60148</address>
<iframe title="Map" src="https://www.google.com/maps/embed?pb=1"></iframe>""" + FOOT.format(fb="https://instagram.com/millstreetbakery"),
        '<script type="application/ld+json">{"@context":"https://schema.org/","@type":"Bakery","name":"Mill Street Bakery","address":{"@type":"PostalAddress","streetAddress":"18 Mill St"}}</script>')
    return _site(home, **{"/our-story": page("Our story", "d", "<h1>Two sisters</h1><a href='/visit'>Visit us</a>"),
                          "/visit": page("Visit", "d", "<h1>Visit us</h1><p>18 Mill St</p><a href='tel:6305550142'>Call us</a>"),
                          "/menu.pdf": (200, {"Content-Type": "application/pdf"}, b"%PDF-1.4"), "/logo.webp": WEBP, "/loaf.webp": WEBP})


# --- shop: search and newsletter forms only, product links with add-to-cart, srcset pictures whose fallback is a huge original
def shop():
    items = "".join(f'<article><h3>Mug {i}</h3><picture><source type="image/webp" srcset="/m{i}-600.webp 600w, /m{i}-1200.webp 1200w">'
                    f'<img src="/m{i}-original.jpg" alt="Blue mug {i}"></picture><a href="/?add-to-cart={i}">Add to cart</a></article>' for i in range(3))
    home = page(
        "Copper Kettle Gifts &ndash; Mugs, Candles &amp; Cards in Oak Park",
        "A neighborhood gift shop with handmade mugs, candles and cards from Midwest makers. Shop online or visit our store on Lake Street in Oak Park.",
        """<header><a href="/">Copper Kettle Gifts</a><form role="search" action="/search"><input type="search" name="q" aria-label="Search the shop"></form>
<nav><a href="/shop">Shop</a><a href="/about-us">About us</a><a href="/contact-us">Contact us</a><a href="/cart">Cart</a></nav> +1 708 555 0168</header>
<h1>Handmade gifts from Midwest makers</h1><h2>New arrivals</h2>""" + items + """<h2>Customer reviews</h2><p>Lovely shop!</p>
<p>Open every day 10&ndash;6 at 140 Lake Street, Oak Park. Free shipping over $50. Zip 60302-1234, SKU 7085550168.</p>
<a href="https://goo.gl/maps/xyz">Find us</a> <a href="tel:+17085550168" aria-label="Call the shop"><i class="icon-phone"></i></a>
<form action="/newsletter"><label>Email <input type="email" name="EMAIL"></label><button>Join</button></form>""" + FOOT.format(fb="https://www.facebook.com/copperkettlegifts"),
        '<script type="application/ld+json">{"@type":"Store","name":"Copper Kettle"}</script>')
    more = {f"/m{i}-1200.webp": WEBP for i in range(3)}
    more.update({f"/m{i}-original.jpg": (200, {"Content-Type": "image/jpeg", "Content-Length": "6000000"}, b"") for i in range(3)})
    return _site(home, **more, **{"/shop": page("Shop", "d", "<h1>Shop</h1><button>Add to cart</button>"), "/cart": page("Cart", "d", "<h1>Your cart is empty</h1>"),
                                  "/about-us": page("About", "d", "<h1>About us</h1><a href='/contact-us'>Contact us</a>"),
                                  "/contact-us": page("Contact", "d", "<h1>Say hello</h1><a href='mailto:hi@copper.example'>Email us</a>")})


# --- salon: books through Vagaro, phone split over tags with odd spaces, one stylesheet, three H1 (one per section, a builder habit)
def salon():
    home = page(
        "Willow Hair Studio | Haircuts &amp; Color in Glen Ellyn",
        "Haircuts, balayage and color by three senior stylists in downtown Glen Ellyn. New guests welcome. Book online any time or give us a call.",
        """<header><a href="/">Willow</a><nav><a href="/services">Services</a><a href="/team">Meet the team</a></nav>
<a href="https://www.vagaro.com/willowhair" class="btn">Book now</a> <span>(630)</span>&nbsp;<span>555</span>&#8209;<b>0177</b></header>
<section><h1>Hair that moves with you</h1></section><section><h1>Services</h1><p>Cut, color, balayage.</p></section><section><h1>Find us</h1>
<p>Tues&ndash;Sat 9-7 &middot; 490 Main Street, Glen Ellyn</p><a href="https://www.google.com/maps/place/Willow">Map</a><a href="tel:16305550177">Call us</a></section>
<p>Rated 4.9 stars by our guests.</p>""" + FOOT.format(fb="https://www.instagram.com/willowhairstudio/"),
        '<link rel="stylesheet" href="/s.css"><script type="application/ld+json">{"@type":"http://schema.org/HairSalon"}</script>')
    return _site(home, **{"/services": page("Services", "d", "<h1>Services</h1><a href='https://www.vagaro.com/willowhair'>Book now</a>"),
                          "/team": page("Team", "d", "<h1>The team</h1><a href='https://www.vagaro.com/willowhair'>Book with Ana</a>"),
                          "/s.css": (200, {"Content-Type": "text/css"}, "a{}")})


# --- dentist: a frame with the appointment form, microdata instead of JSON-LD, 1-800 vanity number
def dentist():
    home = page(
        "Oakbrook Family Dental | Dentist in Oakbrook Terrace, IL",
        "Gentle family dentistry in Oakbrook Terrace: cleanings, crowns, implants and emergency visits. New patients welcome. Request an appointment online.",
        """<header itemscope itemtype="https://schema.org/Dentist"><span itemprop="name">Oakbrook Family Dental</span> <span itemprop="telephone">1-800-SMILE-IL</span>
<nav><a href="/new-patients">New Patients</a><a href="/meet-dr-lee">Meet Dr. Lee</a><a href="/book-appointment">Book</a></nav></header>
<h1>A calmer visit to the dentist</h1><p>We see patients Mon, Wed &amp; Fri 8:00 to 17:00. 17W620 14th Street, Suite 100, Oakbrook Terrace.</p>
<h2>What our patients say</h2><p>No pain at all!</p><iframe title="Request an appointment" src="https://form.jotform.com/2412345"></iframe>
<a href="tel:18007645345">Call us</a><a href="https://maps.google.com/?cid=123">Directions</a>""" + FOOT.format(fb="https://www.facebook.com/oakbrookfamilydental"))
    return _site(home, **{"/new-patients": page("New patients", "d", "<h1>New patients</h1><a href='/book-appointment'>Request an appointment</a>"),
                          "/meet-dr-lee": page("Dr. Lee", "d", "<h1>Dr. Lee</h1><a href='/book-appointment'>Make an appointment</a>"),
                          "/book-appointment": page("Book", "d", "<h1>Book</h1><iframe src='https://form.jotform.com/2412345'></iframe>")})


# --- law firm: the form is only on the contact page; server refuses HEAD altogether; title is 64 characters
def lawyer():
    no = (405, {}, "")
    home = page(
        "Dunn &amp; Park Law | Estate Planning &amp; Probate Lawyers in Wheaton IL",
        "Wills, trusts and probate for families in Wheaton and DuPage County. Speak with an attorney, not a call center. Schedule a consultation.",
        """<header><a href="/">Dunn &amp; Park</a><nav><a href="/estate-planning">Estate Planning</a><a href="/our-attorneys">Our Attorneys</a>
<a href="https://www.facebook.com/dunnparklaw">Facebook</a><a href="/reach-us">Reach us</a></nav><a href="tel:+1-630-555-0191">Call now</a></header>
<h1>Plan once, rest easy</h1><p>Our attorneys have helped families for 30 years.</p><p>Office: 200 W Front St, Wheaton, IL 60187. Hours by appointment.</p>
<h2>Client reviews</h2><p>Clear and kind.</p><a href="https://g.page/dunnpark">Google</a>""" + FOOT.format(fb="https://www.linkedin.com/company/dunn-park"),
        '<script type="application/ld+json">[{"@type":"LegalService","name":"Dunn &amp; Park",}]</script>')
    pages = _site(home, **{"/estate-planning": page("Estate planning", "d", "<h1>Wills</h1><a href='/reach-us'>Schedule a consultation</a>"),
                           "/our-attorneys": page("Attorneys", "d", "<h1>Attorneys</h1><a href='/reach-us'>Contact</a>"),
                           "/reach-us": page("Reach us", "d", "<h1>Reach us</h1><form><label>Name<input name='n'></label><label>Email<input type='email' name='e'></label>"
                                                              "<label>How can we help?<textarea name='m'></textarea></label></form>")})
    pages.update({("HEAD", p): no for p in list(pages)})
    return pages


# --- auto repair, a trade the checker has no special advice for; pages sent without a charset; no robots.txt
def garage():
    home = page(
        "Café Racer Garage | Motorcycle &amp; Auto Repair in Addison",
        "Honest auto and motorcycle repair in Addison: brakes, oil changes, tune-ups and tires. Drop in, call, or send a message for a time that suits you.",
        """<header><h1>Café Racer Garage</h1><nav><a href="/about">About</a><a href="/contact.html">Contact</a></nav><p>Call 630-555-0155</p></header>
<p>Owner José Núñez has fixed bikes in Addison since 1994.</p><p>Mon to Fri 8 to 5:30, 77 Lake St, Addison IL 60101.</p>
<h2>Testimonials</h2><p>Fair price.</p><form><label>Name<input name="name"></label><label>Phone<input name="phone"></label><button>Call me back</button></form>
<a href="tel:6305550155">Tap to call</a><iframe src="https://maps.google.com/maps?q=garage"></iframe>""" + FOOT.format(fb="https://www.facebook.com/caferacergarage"),
        '<script type="application/ld+json">{"@type":"AutoRepair"}</script>')
    raw = (200, {"Content-Type": "text/html"}, home.encode("utf-8"))
    p = _site(raw, **{"/about": page("About", "d", "<h1>About José</h1><a href='tel:6305550155'>Call</a>"),
                      "/contact.html": page("Contact", "d", "<h1>Contact</h1><p>Call us today: 630-555-0155</p>")})
    p["/robots.txt"] = (404, {}, "no")
    return p


# --- a business of no recognisable kind: general advice only
def unknown_kind():
    home = page(
        "Northwind Studio | Signs and Lettering Made in Chicago",
        "Northwind Studio makes hand-painted signs and lettering for people and places across Chicago. See recent work and get in touch to talk about yours.",
        """<header><a href="/">Northwind</a><nav><a href="/work">Work</a><a href="/about">About</a><a href="/contact">Contact</a></nav><p>Call +1 (312) 555-0119</p></header>
<h1>Signs with a steady hand</h1><p>Find us at 1500 W Fulton St, Chicago.</p><h2>Kind words</h2><p>What our clients say: superb.</p>
<a href="tel:+13125550119">Call</a><a href="https://goo.gl/maps/q">Map</a>""" + FOOT.format(fb="https://www.instagram.com/northwindstudio"),
        '<script type="application/ld+json">{"@type":"LocalBusiness"}</script>')
    form = "<h1>Contact</h1><form><input aria-label='Name' name='a'><input aria-label='Email' type='email' name='b'><textarea aria-label='Message' name='c'></textarea></form>"
    return _site(home, **{"/work": page("Work", "d", "<h1>Work</h1><a href='/contact'>Contact</a>"), "/about": page("About", "d", "<h1>About us</h1><a href='/contact'>Contact</a>"),
                          "/contact": page("Contact", "d", form)})


GOOD = {"plumber": (plumber, "home"), "bakery": (bakery, "restaurant"), "shop": (shop, "shop"), "salon": (salon, "salon"),
        "dentist": (dentist, "health"), "lawyer": (lawyer, "professional"), "garage": (garage, "other"), "unknown": (unknown_kind, "unknown")}


# ---------------------------------------------------------------- a healthy plumber to change one thing on

HEAD = '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Plumber","name":"Rivera"}</script>'
FORM = '<form><label>Name <input name="name"></label><label>Phone <input name="phone"></label><label>Message <textarea name="message"></textarea></label></form>'
BODY = """<header><a href="tel:+16305550123">Call (630) 555-0123</a> <a href="/contact">Get a quote</a></header><h1>Plumbing in Elmhurst</h1>
<p>Family owned since 1998. Licensed and insured. Serving Elmhurst. Open Mon-Fri 8am - 5pm. We respond within 1 hour. All work guaranteed.</p>
<h2>What our customers say</h2><p>Great reviews.</p><img src="/a.webp" alt="our truck">""" + FORM + """
<a href="https://facebook.com/rivera">Facebook</a><a href="https://goo.gl/maps/x">Map</a><a href="/about">About us</a>"""
TITLE = "Rivera Plumbing - Plumber in Elmhurst IL"
DESC = "Family owned plumbing company in Elmhurst. Same-day repairs and upfront prices. Call or book online today."
CONTACT = "<html lang=en><body><h1>Contact us</h1><p>Call us today</p>" + FORM + "</body></html>"


def base(*changes, head=HEAD, title=TITLE, desc=DESC, **more):
    body = BODY
    for a, b in changes:
        assert a in body or a in head, a
        body, head = body.replace(a, b), head.replace(a, b)
    pages = {"/": page(title, desc, body, head), "/contact": CONTACT, "/about": "<html lang=en><body><h1>About</h1><p>call us now</p></body></html>",
             "/robots.txt": ROBOTS, "/sitemap.xml": SITEMAP, "/a.webp": WEBP}
    pages.update(more.get("pages") or {})
    return pages


def raw(html, **more):
    p = base()
    p["/"] = html
    p.update(more)
    return p


JPG = {"Content-Type": "image/jpeg"}
MB = 1024 * 1024
NO_SIZE = {"Content-Type": "image/jpeg", "Content-Length": None}
OLD = "Call (630) 555-0123"
IMG = '<img src="/a.webp" alt="our truck">'
