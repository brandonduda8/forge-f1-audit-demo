"""114 website situations written by an outside reviewer, each with its right answer written down before the run.

SITES: (name, World arguments, checks that must be flagged, checks that may honestly stay "couldn't check / not
counted", what a check's words must say, what they must not say). Anything flagged beyond the first list is a false
alarm, anything in it that isn't flagged is a miss, and a "couldn't check" outside the second list is needless.
"refused" among the words means that the right answer is no report at all, with that reason.
A flag can be a problem or a suggestion ("We didn't spot..."): WORDINGS lists the checks where a "no" is only that.
Markup follows what Wix, Squarespace, WordPress, GoDaddy and Shopify print."""
import gzip
import json
import time

from small_internet import make_cert

XML = {"Content-Type": "application/xml"}
TXT = {"Content-Type": "text/plain"}
PIC = (200, {"Content-Type": "image/webp"}, b"x" * 60_000)
JS = (200, {"Content-Type": "text/javascript"}, "/* */")
CSS = (200, {"Content-Type": "text/css"}, "a{}")
ROBOTS = (200, TXT, "User-agent: *\nDisallow: /wp-admin/\nAllow: /wp-admin/admin-ajax.php\n\nSitemap: https://www.example-host.com/sitemap.xml\n")
SMAP = (200, XML, '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://x/</loc></url></urlset>')
ALWAYS = {"6.3", "7.5", "8.7"}                       # stock photos, stylesheet colours, unknown DKIM names: never provable
NOT_HOME = {"4.5", "6.2", "6.5"}                     # not counted for this trade when not stated
SITES = []


def site(name, host, pages, faults=(), maybe=(), says=None, never=None, **world):
    p = {"/robots.txt": (200, TXT, "User-agent: *\nDisallow:\n"), "/sitemap.xml": SMAP}
    p.update(pages)
    p = {k: v for k, v in p.items() if v is not None}
    hosts = {host: p}
    if host.startswith("www."):
        hosts[host[4:]] = host
    hosts.update(world.pop("more", {}))
    SITES.append((name, dict(hosts=hosts, **world), set(faults), set(maybe) | ALWAYS, says or {}, never or {}))


def doc(title, desc, body, head="", lang="en", vp='<meta name="viewport" content="width=device-width, initial-scale=1">'):
    d = f'<meta name="description" content="{desc}">' if desc else ""
    return f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8">{vp}<title>{title}</title>{d}{head}</head><body>{body}</body></html>'


def ld(**k):
    return '<script type="application/ld+json">' + json.dumps({"@context": "https://schema.org", **k}) + "</script>"


FORM = ('<form action="/send" method="post"><label for="n">Name</label><input id="n" name="your-name"><label for="e">Email</label><input id="e" type="email" name="your-email">'
        '<label for="m">Message</label><textarea id="m" name="your-message"></textarea><button>Send</button></form>')


def inner(h1, more="<a href='/contact'>Contact us</a>"):
    return doc(h1, h1 + " page of our website", f"<h1>{h1}</h1><p>Some words about {h1.lower()}.</p>{more}")


# =============================================================== whole sites, by builder and trade

# 1. Wix, dentist: nested mesh divs, wow-image, zero-width guards, form with placeholder and aria-label, "top of page" text
WIX_HEAD = ('<meta name="generator" content="Wix.com Website Builder"/><link rel="canonical" href="https://www.brightsmilelagrange.com"/>'
            '<script type="application/json" id="wix-essential-viewer-model">{"fleetConfig":{"fleetName":"thunderbolt"}}</script>'
            '<script>var wixBiSession = {initialTimestamp : Date.now()};</script>'
            '<script defer src="https://static.parastorage.example/services/wix-thunderbolt/main.js"></script>')
site("wix dentist, healthy", "www.brightsmilelagrange.com", {
    "/": doc("Bright Smile Dental | Family Dentist in La Grange, IL",
             "Gentle dental care for the whole family in La Grange. Cleanings, crowns, Invisalign and same-week emergency visits. Request your appointment online.",
             """<script>var bodyCacheable = true;</script><div id="SITE_CONTAINER"><div id="main_MF" class="main_MF"><div id="SCROLL_TO_TOP" role="region" tabindex="-1" aria-label="top of page"><span>top of page</span></div>
<div id="site-root" class="site-root"><div id="masterPage" class="mesh-layout masterPage"><header id="SITE_HEADER" tabindex="-1"><div class="wixui-rich-text" data-testid="richTextElement"><p class="font_8"><span class="wixGuard">\u200b</span>Call us:&nbsp;<a href="tel:708-555-0144" target="_self">708-555-0144</a></p></div>
<wix-dropdown-menu><nav aria-label="Site"><ul><li><a data-testid="linkElement" href="https://www.brightsmilelagrange.com" aria-current="page"><p>Home</p></a></li><li><a href="https://www.brightsmilelagrange.com/services"><p>Services</p></a></li>
<li><a href="https://www.brightsmilelagrange.com/our-team"><p>Our Team</p></a></li><li><a href="https://www.brightsmilelagrange.com/contact"><p>Contact</p></a></li></ul></nav></wix-dropdown-menu></header>
<main id="PAGES_CONTAINER"><div id="SITE_PAGES"><section class="wixui-section"><div class="wixui-rich-text"><h1 class="font_0 wixui-rich-text__text"><span>A dentist your kids<br>will ask to visit</span></h1></div>
<wow-image id="img_comp-k1" data-image-info='{"containerId":"comp-k1","displayMode":"fill"}'><img src="https://static.wixstatic.example/media/11_ab.jpg/v1/fill/w_147,h_98,al_c,q_80,blur_2/photo.jpg" alt="Dr. Osei with a young patient" style="width:560px"></wow-image></section>
<section><h2>What our patients say</h2><p>&ldquo;Kind, quick and painless.&rdquo;</p></section><section><h2>Visit us</h2><p>14 S La Grange Rd,</p><p>La Grange, IL 60525</p><p>Mon - Thu: 8am - 5pm</p><p>Fri: 8am - 1pm</p><a href="https://goo.gl/maps/abc123">Directions</a></section>
<section><h2>Request an appointment</h2><form id="comp-k3"><div><label for="input_comp-k4">First name</label><input id="input_comp-k4" name="first-name" placeholder="e.g. Ana"></div><div><label for="input_comp-k5">Phone</label><input id="input_comp-k5" type="tel" name="phone"></div>
<button aria-label="Send" class="wixui-button"><span>Send</span></button></form></section></div></main>
<footer id="SITE_FOOTER"><ul aria-label="Social Bar"><li><a href="https://www.facebook.com/brightsmilelagrange" aria-label="Facebook"><img alt="Facebook" src="https://static.wixstatic.example/media/fb.png/v1/fb.png"></a></li></ul><p>&copy;2035 by Bright Smile. Powered and secured by <a href="https://www.wix.com">Wix</a></p></footer></div></div>
<div id="SCROLL_TO_BOTTOM"><span>bottom of page</span></div></div></div>""", WIX_HEAD + ld(**{"@type": "Dentist", "name": "Bright Smile", "telephone": "708-555-0144"})),
    "/services": inner("Services"), "/our-team": inner("Our Team"), "/contact": inner("Contact", FORM)},
    maybe=NOT_HOME, more={"static.wixstatic.example": {"*": PIC}, "static.parastorage.example": {"*": JS}, "www.wix.com": {"*": "<p>Wix</p>"}, "goo.gl": {}})

# 2. Squarespace 7.1, wedding photographer: <base href="">, doubled mobile and desktop header, srcset with format=, kind words instead of "reviews"
SQ_IMG = ('<img data-stretch="false" data-image="https://images.sqcdn.example/content/v1/5f/{0}.jpg" data-image-dimensions="2500x1667" data-load="false" src="https://images.sqcdn.example/content/v1/5f/{0}.jpg" '
          'width="2500" height="1667" alt="{1}" sizes="100vw" srcset="https://images.sqcdn.example/content/v1/5f/{0}.jpg?format=100w 100w, https://images.sqcdn.example/content/v1/5f/{0}.jpg?format=1500w 1500w, '
          'https://images.sqcdn.example/content/v1/5f/{0}.jpg?format=2500w 2500w" loading="lazy" decoding="async" data-loader="sqs">')
SQ_NAV = ('<div class="header-nav-item"><a href="/portfolio">Portfolio</a></div><div class="header-nav-item"><a href="/about">About</a></div>'
          '<div class="header-nav-item"><a href="/inquire">Inquire</a></div>')
site("squarespace photographer, healthy", "www.junipereastphoto.com", {
    "/": doc("Juniper East Photography | Chicago Wedding Photographer",
             "Documentary wedding and family photography in Chicago and the Midwest by Mara Quill. Honest color, no stiff posing. Ask about your date today.",
             f"""<div id="siteWrapper" class="clearfix site-wrapper"><div id="floatingCart" class="floating-cart hidden"><a href="/cart" class="icon"><span class="Cart-label">0</span></a></div>
<header data-test="header" id="header" class="header theme-col--primary"><div class="sqs-announcement-bar-dropzone"></div><a href="#page" class="header-skip-link sqs-button-element--primary">Skip to Content</a>
<div class="header-display-desktop"><div class="header-title"><a id="site-title" href="/">Juniper East</a></div><nav class="header-nav-list">{SQ_NAV}</nav><div class="header-actions"><a href="tel:+13125550171">312.555.0171</a></div></div>
<div class="header-display-mobile"><div class="header-title"><a href="/">Juniper East</a></div><button class="header-burger-btn" aria-label="Open Menu"></button></div><div class="header-menu"><nav class="header-menu-nav-list">{SQ_NAV}</nav></div></header>
<main id="page"><section class="page-section"><h1 style="text-align:center;white-space:pre-wrap;">Weddings, honestly photographed</h1>{SQ_IMG.format("one", "Couple laughing under a train bridge")}</section>
<section><p>I&rsquo;m Mara Quill, and I photograph weddings the way they felt. Based at 1821 W Hubbard St, Chicago, by appointment.</p><h2>Kind words</h2><p>&ldquo;Mara caught everything.&rdquo; &mdash; June &amp; Theo</p></section>
<section><h2>What our couples say</h2></section><section class="section-social"><a href="http://instagram.com/junipereastphoto" target="_blank" aria-label="Instagram"><svg viewBox="23 23 64 64"><use xlink:href="#instagram-unauth-icon"></use></svg></a>
<a href="https://maps.app.goo.gl/JuniperEast">Find the studio</a></section></main></div><svg xmlns="http://www.w3.org/2000/svg" style="display:none"><symbol id="instagram-unauth-icon"><title>Instagram</title></symbol></svg>""",
             '<base href=""><link rel="stylesheet" type="text/css" href="https://static1.sqcdn.example/site.css"/><script type="text/javascript" crossorigin="anonymous" defer="defer" src="//static1.sqcdn.example/common.js"></script>'
             '<script>Static = window.Static || {}; Static.SQUARESPACE_CONTEXT = {"facebookAppId":"314192535267336"};</script>' + ld(**{"@type": "LocalBusiness", "name": "Juniper East"}), lang="en-US"),
    "/portfolio": inner("Portfolio", "<a href='/inquire'>Inquire</a><a href='/contact'>Contact</a>"), "/contact": inner("Contact"), "/about": inner("About"), "/inquire": inner("Inquire", FORM), "/cart": inner("Cart")},
    maybe=NOT_HOME, more={"images.sqcdn.example": {"*": PIC}, "static1.sqcdn.example": {"*": CSS}})

# 3. WordPress + Elementor + WP Rocket, roofer: lazy pictures with noscript twins, delayed scripts, styles loaded without blocking (preload + noscript)
ASYNC = "".join(f'<link rel="preload" as="style" href="/wp-content/cache/{i}.css" onload="this.onload=null;this.rel=\'stylesheet\'"><noscript><link rel="stylesheet" href="/wp-content/cache/{i}.css"></noscript>' for i in range(9))
site("wordpress roofer, styles loaded without blocking, healthy", "www.fourseasonsroof.com", {
    "/": doc("Four Seasons Roofing | Roof Repair in Naperville, IL",
             "Roof repair, storm damage and full replacement in Naperville and DuPage County. Licensed, insured and local since 2004. Free estimates within a day.",
             """<a class="skip-link screen-reader-text" href="#content">Skip to content</a><div data-elementor-type="header" class="elementor elementor-12 elementor-location-header"><section class="elementor-section"><div class="elementor-widget-icon-list"><ul class="elementor-icon-list-items">
<li><a href="tel:6305550131"><span class="elementor-icon-list-icon"><i aria-hidden="true" class="fas fa-phone-alt"></i></span><span class="elementor-icon-list-text">(630) 555-0131</span></a></li></ul></div></section>
<section><nav class="elementor-nav-menu--main"><ul id="menu-1"><li><a href="https://www.fourseasonsroof.com/" aria-current="page">Home</a></li><li><a href="https://www.fourseasonsroof.com/roof-repair/">Roof Repair</a></li><li><a href="https://www.fourseasonsroof.com/about-us/">About Us</a></li><li><a href="https://www.fourseasonsroof.com/contact/">Contact</a></li></ul></nav></section></div>
<div id="content"><h1 class="elementor-heading-title">Roof repair in Naperville</h1><a href="#elementor-action%3Aaction%3Dpopup%3Aopen%26settings%3DeyJpZCI6IjE1In0%3D" class="elementor-button">Free estimate</a>
<img width="800" height="600" src="data:image/svg+xml,%3Csvg%20xmlns='http://www.w3.org/2000/svg'%20viewBox='0%200%20800%20600'%3E%3C/svg%3E" alt="Crew on a roof" data-lazy-srcset="/wp-content/uploads/crew.jpg 800w, /wp-content/uploads/crew-300x225.jpg 300w" data-lazy-src="/wp-content/uploads/crew.jpg"><noscript><img src="/wp-content/uploads/crew.jpg" alt="Crew on a roof"></noscript>
<h2>Why homeowners choose us</h2><p>Fully licensed and insured. 10-year workmanship warranty. We respond within one business day.</p><h2>Service areas</h2><p>Naperville, Lisle, Wheaton</p><h2>Reviews</h2><div class="ti-widget" data-src="https://cdn.trustindex.io/loader.js"></div><p>Hours: Mon-Sat 7am-6pm</p>
<form class="elementor-form" method="post" name="New Form"><input type="hidden" name="post_id" value="12"/><div class="elementor-field-group"><label for="form-field-name" class="elementor-field-label elementor-screen-only">Name</label><input size="1" type="text" name="form_fields[name]" id="form-field-name" placeholder="Name"></div>
<div><label for="form-field-phone">Phone</label><input type="tel" name="form_fields[phone]" id="form-field-phone"></div><button type="submit"><span>Send</span></button></form></div>
<footer><a href="https://www.facebook.com/fourseasonsroofing">Facebook</a><a href="https://g.page/fourseasonsroof">Google</a></footer>""",
             ASYNC + '<script type="rocketlazyloadscript" data-rocket-src="/wp-includes/js/jquery.min.js"></script><script defer src="/wp-content/cache/min.js"></script><noscript><style>.no-js{}</style></noscript>'
             + ld(**{"@graph": [{"@type": "WebPage"}, {"@type": "RoofingContractor", "name": "Four Seasons"}]})),
    **{f"/wp-content/cache/{i}.css": CSS for i in range(9)}, "/wp-content/cache/min.js": JS, "/wp-content/uploads/crew.jpg": PIC,
    "/roof-repair/": inner("Roof repair", "<a href='/contact/'>Get a quote</a>"), "/about-us/": inner("About us", "<a href='/contact/'>Contact</a>"), "/contact/": inner("Contact", FORM),
    "/robots.txt": (200, TXT, "User-agent: *\r\nDisallow: /wp-admin/\r\nAllow: /wp-admin/admin-ajax.php\r\n\r\nSitemap: https://www.fourseasonsroof.com/sitemap_index.xml\r\n"),
    "/sitemap.xml": (301, {"Location": "/sitemap_index.xml"}, ""), "/sitemap_index.xml": (200, XML, "<?xml version='1.0'?><sitemapindex><sitemap><loc>https://www.fourseasonsroof.com/page-sitemap.xml</loc></sitemap></sitemapindex>")})

# 4. GoDaddy Websites + Marketing, auto repair: data-srclazy pictures, role=heading, form behind a button, hours in a table widget
site("godaddy auto repair, healthy", "castleautorepair.com", {
    "/": doc("Castle Auto Repair - Brakes and Oil Changes in Berwyn",
             "Honest car repair in Berwyn since 1994: brakes, oil changes, tires and check-engine lights. Written estimates before we start. Call or drop by.",
             """<div id="layout-1" class="layout"><div data-ux="Page"><div id="header" class="widget widget-header"><div data-ux="Header" role="main"><section data-ux="Section"><div data-ux="Container"><p>Now hiring mechanics</p><a rel="" href="tel:708-555-0119" data-aid="HEADER_PHONE_RENDERED" data-ux="Link">708-555-0119</a></div>
<nav data-ux="Nav"><a rel="" data-page="1" href="/">Home</a><a href="/services">Services</a><a href="/about-us">About Us</a><a href="/contact">Contact</a></nav><h1 role="heading" aria-level="1" data-ux="HeroHeading" data-aid="HEADER_TAGLINE_RENDERED">Your neighborhood garage in Berwyn</h1></section></div></div>
<img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" data-lazyimg="true" data-srclazy="//img1.wsimg.example/isteam/ip/1/shop.jpg/:/rs=w:400,cg:true" data-srcsetlazy="//img1.wsimg.example/isteam/ip/1/shop.jpg/:/rs=w:400,cg:true, //img1.wsimg.example/isteam/ip/1/shop.jpg/:/rs=w:800,cg:true 2x" alt="The shop on Cermak Road" data-ux="ImageThumbnail">
<div class="widget widget-reviews"><h2 role="heading">Customer Reviews</h2></div><div class="widget widget-contact"><h2>Contact Us</h2><p data-aid="CONTACT_INFO_ADDRESS_REND">6900 Cermak Road, Berwyn, Illinois 60402, United States</p>
<table data-aid="CONTACT_HOURS_REND"><tr><td>Mon</td><td>08:00 am &ndash; 05:30 pm</td></tr><tr><td>Sun</td><td>Closed</td></tr></table><a href="https://www.google.com/maps/dir/?api=1&destination=6900+Cermak">Get directions</a>
<form data-aid="CONTACT_FORM_CONTAINER_REND" aria-live="polite" data-ux="Form"><div><span id="input1-label">Name</span><input type="text" role="textbox" aria-labelledby="input1-label" data-aid="CONTACT_FORM_NAME" value=""></div><div><span id="input2-label">Email*</span><input type="text" aria-labelledby="input2-label" data-aid="CONTACT_FORM_EMAIL"></div>
<textarea aria-label="Message" data-aid="CONTACT_FORM_MESSAGE"></textarea><button type="submit" data-aid="CONTACT_SUBMIT_BUTTON_REND">Send</button></form></div>
<a href="https://www.facebook.com/castleautorepair" data-ux="SocialLink" aria-label="Facebook Social Link"><svg viewBox="0 0 24 24"></svg></a><p>Copyright &copy; 2026 Castle Auto Repair - All Rights Reserved.</p>
<div data-aid="FOOTER_COOKIE_BANNER_RENDERED" role="dialog"><h2>This website uses cookies.</h2><p>We use cookies to analyze website traffic. By accepting, your data will be aggregated with all other user data.</p><a href="">Accept</a></div></div></div>
<script src="//img1.wsimg.example/poly/v3/polyfill.min.js"></script><script defer src="//img1.wsimg.example/blobby/script.js"></script>""", ld(**{"@type": "AutoRepair", "name": "Castle Auto Repair"}), lang="en-US"),
    "/services": inner("Services"), "/about-us": inner("About us"), "/contact": inner("Contact", FORM)},
    maybe=NOT_HOME | {"4.2", "5.2"}, says={"5.2": "headline for reviews with nothing under it"}, more={"img1.wsimg.example": {"*": PIC}})

# 5. Shopify, home goods store: protocol-relative files, cart and country forms, wildcard robots.txt, header inside a section, no form needed
SHOPIFY_ROBOTS = """# we use Shopify as our ecommerce platform
User-agent: *
Disallow: /a/downloads/-/*
Disallow: /admin
Disallow: /cart
Disallow: /orders
Disallow: /checkouts/
Disallow: /collections/*sort_by*
Disallow: /*/collections/*+*
Disallow: /blogs/*%2B*
Disallow: /*?*oseid=*
Disallow: /*preview_theme_id*
Disallow: /policies/
Disallow: /search
Sitemap: https://wrenandtallow.com/sitemap.xml

# Google adsbot ignores robots.txt unless specifically named!
User-agent: adsbot-google
Disallow: /checkouts/

User-agent: AhrefsBot
Crawl-delay: 10
Disallow: /a/downloads/-/*

User-agent: Nutch
Disallow: /
"""
site("shopify store, healthy", "wrenandtallow.com", {
    "/": doc("Wren &amp; Tallow | Handmade Soy Candles and Home Goods &ndash; Wren &amp; Tallow".replace(" &ndash; Wren &amp; Tallow", ""),
             "Small-batch soy candles, wooden wick refills and linen from our shop in Forest Park, Illinois. Free shipping over $60. Order online or stop by.",
             """<a class="skip-to-content-link button visually-hidden" href="#MainContent">Skip to content</a><div id="shopify-section-sections--1__announcement-bar" class="shopify-section"><p>Free shipping over $60</p></div>
<div id="shopify-section-sections--1__header" class="shopify-section section-header"><sticky-header><header class="header header--middle-left"><header-drawer data-breakpoint="tablet"><details id="Details-menu-drawer-container"><summary aria-label="Menu"><span></span></summary><ul><li><a href="/collections/all">Shop all</a></li></ul></details></header-drawer>
<h1 class="header__heading"><a href="/" class="header__heading-link"><img src="//wrenandtallow.com/cdn/shop/files/logo.png?v=16&width=600" alt="Wren &amp; Tallow" srcset="//wrenandtallow.com/cdn/shop/files/logo.png?v=16&width=130 130w, //wrenandtallow.com/cdn/shop/files/logo.png?v=16&width=195 195w" width="130" height="60"></a></h1>
<nav><a href="/collections/all">Shop all</a><a href="/collections/candles?sort_by=best-selling">Candles</a><a href="/pages/our-story">Our story</a><a href="/pages/contact">Contact</a></nav><a href="tel:+17085550183">(708) 555-0183</a>
<form action="/search" method="get" role="search" class="search search-modal__form"><input id="Search-In-Modal" type="search" name="q" value="" placeholder="Search" role="combobox"><label for="Search-In-Modal">Search</label></form><a href="/account/login">Log in</a><a href="/cart" id="cart-icon-bubble">Cart</a></header></sticky-header></div>
<main id="MainContent"><h2>Hand-poured in Forest Park</h2><ul><li><h3><a href="/products/fig-candle?variant=4411">Fig candle</a></h3><img srcset="//wrenandtallow.com/cdn/shop/files/fig.jpg?v=1&width=165 165w,//wrenandtallow.com/cdn/shop/files/fig.jpg?v=1&width=533 533w,//wrenandtallow.com/cdn/shop/files/fig.jpg?v=1 2400w" src="//wrenandtallow.com/cdn/shop/files/fig.jpg?v=1&width=533" alt="Fig candle in a brown jar" loading="lazy">
<form method="post" action="/cart/add" id="quick-add-1" accept-charset="UTF-8" class="form" data-type="add-to-cart-form"><input type="hidden" name="form_type" value="product" /><input type="hidden" name="id" value="4411"><button type="submit" name="add">Add to cart</button></form></li></ul>
<h2>4,000+ five-star reviews</h2><p>Visit the shop: 7430 Madison St, Forest Park, IL 60130. Thu&ndash;Sun, 11&ndash;6. <a href="https://maps.google.com/?q=7430+Madison">Map</a></p></main>
<footer><form method="post" action="/contact#ContactFooter" id="ContactFooter" accept-charset="UTF-8" class="footer__newsletter newsletter-form"><input type="hidden" name="form_type" value="customer" /><input id="NewsletterForm--1" type="email" name="contact[email]" autocomplete="email" placeholder="Email" required><label for="NewsletterForm--1">Email</label><button type="submit" name="commit" aria-label="Subscribe"></button></form>
<form method="post" action="/localization" id="FooterCountryForm"><input type="hidden" name="form_type" value="localization"><button type="button">United States (USD $)</button><input type="hidden" name="country_code" value="US"></form><a href="https://instagram.com/wrenandtallow">Instagram</a><a href="/policies/refund-policy">Refund policy</a></footer>""",
             '<link rel="preconnect" href="https://cdn.shopify.example" crossorigin><script src="//wrenandtallow.com/cdn/shop/t/2/assets/constants.js?v=5" defer="defer"></script><link href="//wrenandtallow.com/cdn/shop/t/2/assets/base.css?v=1" rel="stylesheet" type="text/css" media="all" />'
             + ld(**{"@type": "Organization", "name": "Wren & Tallow"}) + ld(**{"@type": "Store", "name": "Wren & Tallow"})),
    "/robots.txt": (200, TXT, SHOPIFY_ROBOTS), **{f"/cdn/shop/{x}": PIC for x in ("files/logo.png?v=16&width=600", "files/logo.png?v=16&width=195", "files/fig.jpg?v=1", "files/fig.jpg?v=1&width=533")},
    "/cdn/shop/t/2/assets/constants.js?v=5": JS, "/cdn/shop/t/2/assets/base.css?v=1": CSS, "/collections/all": inner("All products", "<button>Add to cart</button>"),
    "/collections/candles?sort_by=best-selling": inner("Candles"), "/pages/our-story": inner("Our story"), "/pages/contact": inner("Contact", FORM), "/products/fig-candle?variant=4411": inner("Fig candle", "<button>Add to cart</button>"),
    "/account/login": inner("Login", "<form><input name=email type=email aria-label=Email><input type=password name=p aria-label=Password></form>"), "/policies/refund-policy": inner("Refunds"), "/cart": inner("Cart")},
    maybe=NOT_HOME)

# 6. Bootstrap template, bakery: number is plain text in a <nav>, and the page's <header> is only the big banner; faults: number isn't tappable
site("bootstrap bakery, phone in the nav bar as text", "butterandrye.com", {
    "/": doc("Butter &amp; Rye | Bakery and Coffee in Elmhurst, IL",
             "Rye loaves, laminated pastry and good coffee, baked from 5am every day in downtown Elmhurst. Order ahead for pickup or stop by the counter.",
             """<nav class="navbar navbar-expand-lg fixed-top"><div class="container"><a class="navbar-brand" href="#page-top">Butter &amp; Rye</a><ul class="navbar-nav"><li><a class="nav-link" href="#menu">Menu</a></li><li><a class="nav-link" href="/about.html">About</a></li><li><a class="nav-link" href="/order.html">Order</a></li></ul><span class="navbar-text">(630) 555-0142</span></div></nav>
<header class="masthead"><div class="container"><h1>Bread before breakfast</h1><a class="btn btn-primary" href="#menu">See the menu</a></div></header><section id="menu"><h2>Menu</h2><p>Croissant 4, Rye loaf 9, Coffee 3</p></section>
<section><h2>What customers say</h2><p>Worth the line.</p><p>112 N York St, Elmhurst, IL 60126. Open daily 5am to 1pm.</p><a href="https://maps.app.goo.gl/x">Map</a><a href="https://www.instagram.com/butterandrye">Instagram</a></section>""",
             ld(**{"@type": "Bakery", "name": "Butter & Rye"})),
    "/about.html": inner("About", "<a href='/order.html'>Order now</a>"), "/order.html": inner("Order", FORM)},
    faults={"2.4"}, maybe=NOT_HOME | {"1.6", "4.2"})

# 7. law firm: the free consultation form is on the contact page; "contact" in the footer too; badge pictures; disclaimer words
site("law firm, healthy", "www.parkandlowe.com", {
    "/": doc("Park &amp; Lowe | Estate Planning Attorneys in Wheaton, IL",
             "Wills, trusts and probate handled by two attorneys who call you back. Serving families in Wheaton and DuPage County. Schedule a consultation.",
             """<header><a href="/"><img src="/img/logo.svg" alt="Park &amp; Lowe"></a><nav><ul><li><a href="/practice-areas">Practice Areas</a></li><li><a href="/attorneys">Attorneys</a></li><li><a href="/contact">Contact</a></li></ul></nav><a href="tel:+1-630-555-0155">630.555.0155</a></header>
<h1>Estate planning without the jargon</h1><p>Our attorneys have 40 years of experience between them.</p><h2>Client testimonials</h2><p>Clear and kind.</p><p>Office: 220 N Main St., Suite 300, Wheaton, IL 60187. Monday through Friday, 9 to 5.</p>
<footer><p>No guarantee of results. This website is not legal advice.</p><a href="https://www.linkedin.com/company/park-lowe">LinkedIn</a><a href="https://goo.gl/maps/zz">Directions</a><a href="/privacy">Privacy</a></footer>""", ld(**{"@type": "Attorney", "name": "Park & Lowe"})),
    "/img/logo.svg": (200, {"Content-Type": "image/svg+xml"}, "<svg/>"), "/practice-areas": inner("Practice areas"), "/attorneys": inner("Attorneys"), "/contact": inner("Contact", FORM), "/privacy": inner("Privacy")},
    maybe=NOT_HOME)

# 8. church: service times instead of opening hours, "Plan a visit", CatholicChurch type, no reviews needed? (reviews are flagged for everyone: a fair answer is "not a fault")
site("church, healthy", "stbrendanlombard.org", {
    "/": doc("St. Brendan Parish | Catholic Church in Lombard, IL",
             "St. Brendan is a Catholic parish in Lombard. Weekend Masses Saturday 5pm and Sunday 8am and 10am. Everyone is welcome. Plan your first visit.",
             """<header><a href="/">St. Brendan</a><nav><a href="/mass-times">Mass Times</a><a href="/about">About Us</a><a href="/give">Give</a><a href="/contact">Contact</a></nav><a href="tel:630-555-0160">630-555-0160</a></header><h1>Welcome to St. Brendan</h1>
<p>Sunday Mass 8:00 and 10:00 am. Confessions Saturday 4 to 4:45 pm. 310 S Main St, Lombard.</p><p>Office open Mon-Thu 9am-3pm.</p><h2>Our pastor</h2><p>Fr. Kevin Adebayo joined the parish in 2019.</p><a href="https://www.facebook.com/stbrendanlombard">Facebook</a><a href="https://goo.gl/maps/sb">Map</a>""",
             ld(**{"@type": "CatholicChurch", "name": "St. Brendan"})),
    "/mass-times": inner("Mass times"), "/about": inner("About us"), "/give": inner("Give"), "/contact": inner("Contact", FORM)},
    maybe=NOT_HOME | {"1.6", "5.2"})

# 9. private school, several buildings, <address> tags, HighSchool type
site("school, healthy", "www.harborpointacademy.org", {
    "/": doc("Harbor Point Academy | Private High School in Oak Lawn",
             "A small college-prep high school in Oak Lawn with a 9 to 1 student-teacher ratio. Schedule a tour, meet the faculty and apply for next fall.",
             """<header><a href="/">Harbor Point Academy</a> <a href="tel:7085550174">(708) 555-0174</a><nav><a href="/admissions">Admissions</a><a href="/faculty">Faculty</a><a href="/about">About</a><a href="/visit">Schedule a visit</a></nav></header><h1>Small classes, big questions</h1>
<h2>What parents say</h2><p>&ldquo;Our daughter loves it.&rdquo; Read more parent reviews on our admissions page.</p><h2>Campuses</h2><address>9400 S Cicero Ave, Oak Lawn, IL 60453</address><address>5200 W 95th St, Oak Lawn, IL 60453</address><p>School hours: 8:10am - 3:05pm</p>
<h3>Reviews</h3><a href="https://goo.gl/maps/hp">Directions</a><a href="https://www.youtube.com/@harborpointacademy">YouTube</a>""", ld(**{"@type": "HighSchool", "name": "Harbor Point"})),
    "/admissions": inner("Admissions", "<a href='/visit'>Schedule a visit</a>"), "/faculty": inner("Faculty", "<a href='/visit'>Schedule a visit</a>"), "/about": inner("About", "<a href='/visit'>Schedule a visit</a>"), "/visit": inner("Visit", FORM)},
    maybe=NOT_HOME | {"1.6"})

# 10. gym that books through Mindbody, class schedule page, three locations in a table
site("gym with three locations, healthy", "ironorchardfitness.com", {
    "/": doc("Iron Orchard Fitness | Gym and Classes in DuPage County",
             "Strength gym with coached classes in Lombard, Downers Grove and Lisle. First week free, no contract. Book your intro session online today.",
             """<header><a href="/">Iron Orchard</a><nav><a href="/schedule">Class Schedule</a><a href="/coaches">Coaches</a><a href="/pricing">Pricing</a><a href="/contact">Contact</a></nav><a class="btn" href="https://clients.mindbodyonline.com/classic/ws?studioid=1">Book a class</a> <a href="tel:+16305550188">630 555 0188</a></header>
<h1>Get strong with people who know your name</h1><h2>Our locations</h2><table><thead><tr><th>Gym</th><th>Address</th><th>Phone</th><th>Hours</th></tr></thead><tbody><tr><td>Lombard</td><td>21 E Roosevelt Rd</td><td>630-555-0188</td><td>5a-10p daily</td></tr><tr><td>Lisle</td><td>4700 Main St</td><td>630-555-0189</td><td>5a-9p daily</td></tr></tbody></table>
<h2>Member reviews</h2><p>Meet the coaches: all certified.</p><a href="https://www.google.com/maps/place/Iron+Orchard">Map</a><a href="https://www.instagram.com/ironorchard">Instagram</a>""", ld(**{"@type": "ExerciseGym", "name": "Iron Orchard"})),
    "/schedule": inner("Schedule"), "/coaches": inner("Coaches"), "/pricing": inner("Pricing"), "/contact": inner("Contact", FORM)},
    maybe=NOT_HOME | {"1.6"})

# 11. accountant, WordPress with plain "?page_id=" links
site("accountant on query-string links, healthy", "lindholmcpa.com", {
    "/": doc("Lindholm CPA | Tax and Bookkeeping in Downers Grove",
             "Tax returns, bookkeeping and payroll for families and small businesses in Downers Grove. Fixed fees agreed up front. Book a call before April.",
             """<header><a href="/">Lindholm CPA</a><nav><a href="/?page_id=2">About</a><a href="/?page_id=7">Services</a><a href="/?page_id=9">Contact</a></nav>630-555-0112</header><h1>Taxes, done early</h1><p>Call <a href="tel:6305550112">630-555-0112</a>. Mon to Fri 9 to 5, 5120 Main Street, Downers Grove.</p>
<h2>What clients say</h2><p>Never late.</p><a href="https://www.linkedin.com/in/lindholmcpa">LinkedIn</a><a href="https://goo.gl/maps/lcpa">Map</a>""", ld(**{"@type": "AccountingService", "name": "Lindholm CPA"})),
    "/?page_id=2": inner("About", "<a href='/?page_id=9'>Contact</a>"), "/?page_id=7": inner("Services", "<a href='/?page_id=9'>Contact</a>"), "/?page_id=9": inner("Contact", FORM)},
    maybe=NOT_HOME | {"1.6"})

# 12. optician: "Contact Lenses" is a product page, and the real contact page is the seventh link
OPT = ["eye-exams", "contact-lenses", "glasses", "dry-eye", "childrens-vision", "insurance"]
site("optician whose menu has Contact Lenses, healthy", "www.maplevisioncare.com", {
    "/": doc("Maple Vision Care | Eye Exams and Glasses in Glen Ellyn",
             "Eye exams, glasses and contact lenses for all ages in Glen Ellyn with Dr. Priya Raman. Most vision plans accepted. Call or ask for a visit online.",
             "<header><a href='/'>Maple Vision Care</a><nav>" + "".join(f"<a href='/{p}'>{p.replace('-', ' ').title()}</a>" for p in OPT) + """<a href="/contact-us">Contact Us</a></nav><a href="tel:6305550166">(630) 555-0166</a></header><h1>See the difference</h1>
<p>Meet Dr. Raman. 480 Duane St, Glen Ellyn, IL 60137. Tuesday-Saturday 9:30am-6pm.</p><h2>Patient reviews</h2><p>Friendly.</p><a href="https://goo.gl/maps/mv">Map</a><a href="https://facebook.com/maplevision">Facebook</a>""", ld(**{"@type": "Optician", "name": "Maple Vision Care"})),
    **{f"/{p}": inner(p.replace("-", " ").title(), "<a href='tel:6305550166'>Call us</a>") for p in OPT}, "/contact-us": inner("Contact us", FORM)},
    maybe=NOT_HOME | {"1.6"})

# 13. Atlanta plumber, area code 404: the contact page's first heading is the phone number
site("plumber in area code 404, healthy", "peachlineplumbing.com", {
    "/": doc("Peachline Plumbing | Plumber in Decatur and East Atlanta",
             "Drain cleaning, water heaters and leak repair in Decatur and East Atlanta. Licensed and insured. Same-day service when you call before noon.",
             """<header><a href="/">Peachline</a><nav><a href="/drains">Drains</a><a href="/contact">Contact</a></nav><a href="tel:4045550188">(404) 555-0188</a></header><h1>Plumbing in Decatur</h1><p>Family owned. Licensed and insured. Serving Decatur and East Atlanta. Open 24/7, same-day service. One-year warranty.</p>
<h2>What our customers say</h2><p>Quick.</p><a href="https://goo.gl/maps/pp">Map</a><a href="https://facebook.com/peachline">Facebook</a>""", ld(**{"@type": "Plumber", "name": "Peachline"})),
    "/drains": inner("Drain cleaning"), "/contact": doc("Contact Peachline", "How to reach Peachline Plumbing", "<h1>(404) 555-0188</h1><p>Call or write any time.</p>" + FORM)},
    maybe={"1.6"})

# 14. florist with a name that starts with "Home": the Facebook address starts with "home"
site("florist whose Facebook name starts with home, healthy", "homegrownstems.com", {
    "/": doc("Homegrown Stems | Florist and Flower Delivery in Batavia",
             "Seasonal bouquets, wedding flowers and same-day local delivery from our flower shop in Batavia. Order online or visit us on Wilson Street.",
             """<header><a href="/">Homegrown Stems</a><nav><a href="/shop">Shop flowers</a><a href="/weddings">Weddings</a><a href="/about">About</a><a href="/contact">Contact</a></nav><a href="tel:6305550120">630-555-0120</a></header><h1>Flowers from fields nearby</h1><p>7 E Wilson St, Batavia, IL 60510. Tue-Sat 10-5.</p><h2>Reviews</h2><p>Lovely.</p>
<a href="https://goo.gl/maps/hs">Map</a><a href="https://www.facebook.com/homegrownstems">Facebook</a><a href="https://www.instagram.com/homegrownstems/">Instagram</a>""", ld(**{"@type": "Florist", "name": "Homegrown Stems"})),
    "/shop": inner("Shop", "<button>Add to cart</button>"), "/weddings": inner("Weddings"), "/about": inner("About"), "/contact": inner("Contact", FORM)},
    maybe=NOT_HOME | {"1.6"})

# 15. Mexican restaurant in Chicago, Spanish page, NANP number, WhatsApp link
site("Spanish taqueria in Chicago, healthy", "taquerialaesquina.com", {
    "/": doc("Taquería La Esquina | Tacos al pastor en Pilsen, Chicago",
             "Tacos al pastor, tortas y aguas frescas hechas cada día en Pilsen. Ordene por teléfono o venga a vernos en la calle 18, abierto todos los días.",
             """<header><a href="/">La Esquina</a><nav><a href="/menu">Menú</a><a href="/nosotros">Nosotros</a><a href="/contacto">Contacto</a></nav><a href="tel:+13125550136">(312) 555-0136</a></header><h1>El pastor de la esquina</h1><p>Somos una familia de Puebla y cocinamos para usted con recetas de la abuela. Nuestros tacos se preparan al momento, con tortillas hechas a mano en la casa y salsas que muelen cada mañana.</p>
<p>1534 W 18th St, Chicago, IL 60608. Lunes a domingo de 10:00 a 22:00.</p><a href="https://goo.gl/maps/le">Mapa</a><a href="https://www.facebook.com/laesquina">Facebook</a><a href="https://wa.me/13125550136">WhatsApp</a>""", ld(**{"@type": "Restaurant", "name": "La Esquina"}), lang="es"),
    "/menu": doc("Menú", "El menú", "<h1>Menú</h1><p>Tacos de la casa con todo para usted y los suyos.</p><a href='tel:+13125550136'>Llame</a>", lang="es"), "/nosotros": doc("Nosotros", "Quiénes somos", "<h1>Nosotros</h1><p>La familia.</p>", lang="es"),
    "/contacto": doc("Contacto", "Contacto", "<h1>Contacto</h1><a href='tel:+13125550136'>Llame</a>", lang="es")},
    maybe=NOT_HOME | {"1.6", "4.2", "4.3", "4.6", "5.2", "6.1"})

# 16. French bakery with a French number, no call link
site("French bakery in Lyon, number written the French way", "www.fournildesterreaux.fr", {
    "/": doc("Le Fournil des Terreaux | Boulangerie à Lyon 1er",
             "Pain au levain, viennoiseries pur beurre et tartes de saison dans le premier arrondissement de Lyon. Commandez par téléphone ou passez nous voir.",
             """<header><a href="/">Le Fournil</a><nav><a href="/produits">Nos pains</a><a href="/contact">Contact</a></nav><span>04 78 12 34 56</span></header><h1>Le pain, tout simplement</h1><p>Nous sommes une famille de boulangers et nous travaillons la nuit pour que votre pain soit chaud le matin. Venez nous voir dans notre boutique, au coeur de la ville, pour le pain et les viennoiseries.</p><p>12 rue Sainte-Catherine, 69001 Lyon</p>
<a href="https://goo.gl/maps/ft">Plan</a><a href="https://www.instagram.com/fournildesterreaux">Instagram</a>""", ld(**{"@type": "Bakery", "name": "Le Fournil"}), lang="fr"),
    "/produits": doc("Nos pains", "Pains", "<h1>Nos pains</h1><p>Le pain de la maison et les tartes.</p>", lang="fr"), "/contact": doc("Contact", "Contact", "<h1>Contact</h1><p>04 78 12 34 56</p>", lang="fr")},
    faults={"2.4"}, maybe=NOT_HOME | {"1.6", "4.2", "4.3", "4.6", "5.2", "6.1"}, says={"2.4": "04 78 12 34 56"}, never={"2.4": "no phone number"})

# 17. UK heating engineer: Gas Safe instead of a US licence, UK number, postcode, "24-hour callout"
site("UK heating engineer, healthy", "www.thornburyheating.co.uk", {
    "/": doc("Thornbury Heating | Boiler Repair and Plumbing in Leeds",
             "Boiler repair, servicing and installation across Leeds by Gas Safe registered engineers. Fixed prices and same-day callouts. Ring us any time.",
             """<header><a href="/">Thornbury Heating</a><nav><a href="/boilers">Boilers</a><a href="/about">About us</a><a href="/contact">Contact</a></nav><a href="tel:01134960123">0113 496 0123</a></header><h1>Boiler repairs in Leeds</h1><p>Gas Safe registered (no. 512345) and fully insured. We cover all of Leeds and the surrounding areas. Same-day callouts, Mon&ndash;Sat 7.30am&ndash;6pm. All work guaranteed for 12 months.</p>
<h2>Our customers say</h2><p>Rated 5 stars.</p><p>4 Kirkgate, Leeds LS1 6BY</p><a href="https://maps.google.co.uk/maps?q=LS1+6BY">Map</a><a href="https://www.facebook.com/thornburyheating">Facebook</a>""", ld(**{"@type": "HVACBusiness", "name": "Thornbury"}), lang="en-GB"),
    "/boilers": inner("Boilers"), "/about": inner("About us"), "/contact": inner("Contact", FORM)}, maybe={"1.6"}, more={"maps.google.co.uk": {"*": "<p>Google Maps</p>"}})

# 18. hair salon: everything on one page, hidden pop-up, cookie banner first in the page, Square booking
site("one-page salon with a cookie banner and hidden pop-up, healthy", "saltandsage.studio", {
    "/": doc("Salt &amp; Sage Studio | Hair Salon in Geneva, Illinois",
             "Cuts, color and curls by appointment in downtown Geneva. Four stylists, one calm room. Book online in a minute or call the front desk to chat.",
             """<div id="onetrust-consent-sdk"><div class="onetrust-pc-dark-filter" style="display:none"></div><div id="onetrust-banner-sdk" role="region" aria-label="Cookie banner"><p>""" + "By clicking Accept All Cookies, you agree to the storing of cookies on your device to enhance site navigation, analyze site usage, and assist in our marketing efforts. " * 5 + """</p><button>Accept all</button><button>Reject all</button></div></div>
<div class="modal" id="promo" style="display:none"><h2>Join our list</h2><form><input type="email" name="email" aria-label="Email"><button>Sign up</button></form></div><header><a href="#top">Salt &amp; Sage</a><a href="tel:+16305550199"><img src="/phone.svg" alt="Call 630-555-0199"></a><a href="#menu">Menu</a></header>
<h1>Hair that behaves on Monday</h1><a href="https://saltandsage.square.site/">Book now</a><h2 id="team">Meet the stylists</h2><h2>Client reviews</h2><p>Best curls of my life.</p><p>Tues &ndash; Sat 10 &ndash; 7, closed Sun &amp; Mon. 15 S 3rd St, Geneva.</p><a href="https://g.co/kgs/abc">Google</a><a href="https://www.instagram.com/saltandsage">Instagram</a><a href="mailto:hi@saltandsage.studio">Email</a>""",
             ld(**{"@type": "HairSalon", "name": "Salt & Sage"})), "/phone.svg": (200, {"Content-Type": "image/svg+xml"}, "<svg/>")},
    maybe=NOT_HOME | {"4.3", "6.6"}, more={"saltandsage.square.site": {"*": "<p>x</p>"}})

# 19. GoDaddy restaurant with planted faults: no viewport, dead menu link, no hours anywhere
site("restaurant with three planted faults", "www.lakesidegrill.net", {
    "/": doc("Lakeside Grill | Steaks and Seafood in Fox Lake, IL",
             "Steaks, walleye and a long patio on the water in Fox Lake. Family run since 1987. Call for a table or come by boat and tie up at our dock.",
             """<header><a href="/">Lakeside Grill</a><nav><a href="/menus/dinner.pdf">Dinner Menu</a><a href="/about">About</a><a href="/contact">Contact</a></nav><a href="tel:8475550170">847.555.0170</a></header><h1>Dinner on the dock</h1><h2>Our guests say</h2><p>What our guests say: best walleye around.</p><p>71 W Grand Ave, Fox Lake, IL 60020</p>
<a href="https://goo.gl/maps/lg">Map</a><a href="https://www.facebook.com/lakesidegrillfoxlake">Facebook</a>""", ld(**{"@type": "Restaurant", "name": "Lakeside Grill"}), vp=""),
    "/about": inner("About"), "/contact": inner("Contact", FORM)}, faults={"2.1", "6.6", "4.6"}, maybe=NOT_HOME | {"1.6"}, says={"6.6": "dinner.pdf", "4.6": "Opening hours: not spotted"})

# 20. electrician with planted faults: license denied nowhere, no reviews, number only in a picture with alt text
site("electrician whose number is only inside a picture", "brightwireelectric.com", {
    "/": doc("Bright Wire Electric | Electrician in Aurora, Illinois",
             "Panel upgrades, EV chargers and repairs in Aurora by licensed electricians. Upfront prices and tidy work. Send a request and get a reply today.",
             """<header><a href="/"><img src="/banner.webp" alt="Bright Wire Electric, call 630-555-0107"></a><nav><a href="/services">Services</a><a href="/about">About us</a><a href="/contact">Request service</a></nav></header><h1>Electrician in Aurora</h1><p>Licensed and insured. Serving Aurora and Batavia, Mon-Fri 7am-5pm. We reply the same day. Two-year warranty.</p><a href="https://goo.gl/maps/bw">Map</a><a href="https://www.facebook.com/brightwire">Facebook</a>""",
             ld(**{"@type": "Electrician", "name": "Bright Wire"})),
    "/banner.webp": PIC, "/services": inner("Services"), "/about": inner("About us"), "/contact": inner("Request service", FORM)},
    faults={"2.4", "4.1", "5.2"}, says={"4.1": "picture"})

# 21. photographer one-pager: "Hi, I'm Dana", "Don't just take my word for it", gallery of 48 small lazy pictures
site("photographer with a 48-picture gallery, healthy", "danawhitfieldphoto.com", {
    "/": doc("Dana Whitfield Photography | Portraits in St. Charles",
             "Relaxed family and senior portraits in St. Charles and the Fox Valley. See recent sessions, prices and dates, then send a note to hold yours.",
             """<header><a href="/">Dana Whitfield</a><nav><a href="/sessions">Sessions</a><a href="/contact">Contact</a></nav><a href="tel:6305550103">630.555.0103</a></header><h1>Portraits that look like you</h1><p>Hi, I&rsquo;m Dana! I have photographed families in the Fox Valley for twelve years from my studio at 212 W Main St, St. Charles, IL 60174, by appointment.</p>"""
             + "".join(f'<img loading="lazy" src="/g/{i}.webp" alt="Family portrait {i}">' for i in range(48)) +
             """<h2>Don&rsquo;t just take my word for it</h2><blockquote>&ldquo;Our kids actually smiled.&rdquo; &mdash; The Okafor family</blockquote><p>4.9 &#9733; on Google (87)</p><a href="https://share.google/AbC123">See us on Google</a><a href="https://www.instagram.com/danawhitfieldphoto">Instagram</a>""", ld(**{"@type": "LocalBusiness", "name": "Dana Whitfield"})),
    **{f"/g/{i}.webp": PIC for i in range(48)}, "/sessions": inner("Sessions"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME, more={"share.google": {"*": "<p>Google</p>"}})

# 22. fencing club (the sport)
site("fencing club is not a fence contractor, healthy", "elmhurstfencingclub.com", {
    "/": doc("Elmhurst Fencing Club | Foil and Epee Lessons for Kids",
             "Learn to fence in Elmhurst: foil, epee and sabre lessons for ages 7 and up, with loaner gear. Try a first class free. Register online or call.",
             """<header><a href="/">Elmhurst Fencing Club</a><nav><a href="/classes">Classes</a><a href="/coaches">Coaches</a><a href="/register">Register</a><a href="/contact">Contact</a></nav><a href="tel:6305550117">630-555-0117</a></header><h1>Fencing for beginners and competitors</h1><p>Our coaches have won national medals. About the club: founded in 2008. 640 N Industrial Dr, Elmhurst. Mon-Thu 4pm-9pm.</p><h2>Reviews</h2><p>My son loves it.</p>
<a href="https://goo.gl/maps/ef">Map</a><a href="https://www.instagram.com/elmhurstfencing">Instagram</a>""", ld(**{"@type": "SportsClub", "name": "Elmhurst Fencing Club"})),
    "/classes": inner("Classes"), "/coaches": inner("Coaches"), "/register": inner("Register", FORM), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME | {"1.6"})

# 23. vet clinic behind Cloudflare: gzip answer, hidden email, email-decode script; two real faults: two images without alt, SPF missing
site("vet clinic, gzip, two planted faults", "www.prairiepawsvet.com", {
    "/": (200, {"Content-Encoding": "gzip"}, gzip.compress(doc("Prairie Paws Veterinary Clinic | Vet in Plainfield, IL",
             "Checkups, dental care and surgery for dogs and cats in Plainfield. Open six days a week with same-day sick visits. Call or request a time online.",
             """<header><a href="/">Prairie Paws</a><nav><a href="/services">Services</a><a href="/our-team">Our team</a><a href="/contact">Contact</a></nav><a href="tel:8155550128">(815) 555-0128</a></header><h1>Care for the whole pack</h1><img src="/dog.webp"><img src="/cat.webp"><p>24012 W Lockport St, Plainfield, IL 60544. Mon-Fri 8am-6pm, Sat 8am-12pm.</p><h2>Reviews</h2><p>Gentle.</p>
<a href="/cdn-cgi/l/email-protection" class="__cf_email__" data-cfemail="ab">[email&#160;protected]</a><a href="https://goo.gl/maps/pv">Map</a><a href="https://www.facebook.com/prairiepaws">Facebook</a><script data-cfasync="false" src="/cdn-cgi/scripts/5c5dd728/cloudflare-static/email-decode.min.js"></script>""", ld(**{"@type": "VeterinaryCare", "name": "Prairie Paws"})).encode())),
    "/dog.webp": PIC, "/cat.webp": PIC, "/services": inner("Services"), "/our-team": inner("Our team"), "/contact": inner("Contact", FORM)},
    faults={"7.1", "8.5"}, maybe=NOT_HOME, txt={"prairiepawsvet.com": ["google-site-verification=abc", "MS=ms123"]})

# 24. handyman on a hand-written old page: unclosed tags, frameset era markup, uppercase, no lang, no description, no H1
site("old hand-written handyman page with three planted faults", "bobfixesit.com", {
    "/": """<HTML><HEAD><TITLE>Bob Fixes It - Handyman in Villa Park, Illinois</TITLE><META NAME="viewport" CONTENT="width=device-width"><SCRIPT TYPE="application/ld+json">{"@type":"HomeAndConstructionBusiness","name":"Bob"}</SCRIPT></HEAD>
<BODY BGCOLOR=white><CENTER><B><FONT SIZE=6>Bob Fixes It<BR></FONT></B><P>Call Bob: <A HREF="tel:6305550109">630-555-0109</A><P>Doors, drywall, decks, gutters<LI>Licensed &amp; insured<LI>Serving Villa Park and Lombard<LI>Open Mon thru Sat 7 to 6<LI>I call you back the same day<LI>All work guaranteed
<P>Bob has been the owner since 1999<H2>What my customers say</H2><P>He came on time<P><A HREF="mailto:bob@bobfixesit.com">bob@bobfixesit.com</A> <A HREF="photos.htm">Photos</A> <A HREF=quote.htm>Get a quote</A><A HREF="http://maps.google.com/maps?q=villa+park">Map</A><A HREF="http://www.facebook.com/bobfixesit">Facebook</A><IMG SRC=bob.jpg ALT="Bob and his van">""",
    "/photos.htm": "<HTML><BODY><H2>Photos</H2><A HREF=quote.htm>Get a quote</A>", "/quote.htm": "<HTML><BODY><H1>Quote</H1>" + FORM, "/bob.jpg": PIC},
    faults={"3.2", "3.3", "7.4"})

# 25. personal injury firm on a page built with Next.js (server rendered), unread JSON, no visible faults
site("server-rendered next.js law office, healthy", "ortizinjurylaw.com", {
    "/": doc("Ortiz Injury Law | Car Accident Lawyer in Cicero, IL",
             "Car accident and work injury lawyers in Cicero. No fee unless you win. Hablamos español. Free consultation by phone, video or in our office.",
             """<div id="__next"><header><a href="/">Ortiz Injury Law</a><nav><a href="/results">Results</a><a href="/team">Our team</a><a href="/contact">Free consultation</a></nav><a href="tel:+17085550150">708-555-0150</a></header><main><h1>Hurt in a crash?</h1><p>Call us today for a free consultation. 5800 W Cermak Rd, Cicero, IL 60804. Open 24/7.</p><h2>Client reviews</h2><p>They fought for me.</p></main>
<footer><a href="https://goo.gl/maps/ol">Map</a><a href="https://www.facebook.com/ortizlaw">Facebook</a></footer></div><script id="__NEXT_DATA__" type="application/json">{"props":{}}</script>""",
             '<noscript data-n-css=""></noscript><script defer nomodule src="/_next/static/chunks/polyfills.js"></script><script src="/_next/static/chunks/main.js" defer></script>' + ld(**{"@type": "LegalService", "name": "Ortiz"})),
    "/_next/static/chunks/main.js": JS, "/results": inner("Results"), "/team": inner("Our team"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME | {"1.6"})

# 26. house painter with the license written as "Illinois License 104-015234" and reviews called testimonials
site("painter whose license has no number sign, healthy", "truecoatpainting.com", {
    "/": doc("True Coat Painting | House Painters in Schaumburg, IL",
             "Interior and exterior house painting in Schaumburg and the northwest suburbs. Two-coat promise, clean job sites. Ask for a free written estimate.",
             """<header><a href="/">True Coat</a><nav><a href="/interior">Interior</a><a href="/about">About us</a><a href="/estimate">Free estimate</a></nav><a href="tel:8475550122">847-555-0122</a></header><h1>House painting in Schaumburg</h1><p>Serving Schaumburg and Palatine. Mon-Fri 8am-5pm. We reply within one business day. 5-year warranty.</p><h2>Testimonials</h2><p>Spotless.</p>
<footer>Illinois Contractor License 104-015234 <a href="https://goo.gl/maps/tc">Map</a><a href="https://www.facebook.com/truecoat">Facebook</a></footer>""", ld(**{"@type": "HousePainter", "name": "True Coat"})),
    "/interior": inner("Interior"), "/about": inner("About us"), "/estimate": inner("Estimate", FORM)}, maybe={"1.6"})

# 27. daycare in Dublin, no street number, Irish number, eircode
site("nursery in Ireland, healthy", "www.littleacornsgalway.ie", {
    "/": doc("Little Acorns | Creche and Preschool in Galway City",
             "Warm, small-group childcare in Galway city for ages one to five. Outdoor play every day. Ring us or send a message to arrange a visit this week.",
             """<header><a href="/">Little Acorns</a><nav><a href="/about">About us</a><a href="/fees">Fees</a><a href="/contact">Contact</a></nav><a href="tel:+35391555012">(091) 555 012</a></header><h1>A second home for small people</h1><p>Lower Salthill, Galway, H91 E8K2. Monday to Friday, 7.45am to 6pm.</p><h2>What parents say</h2><h3>Reviews</h3><p>Wonderful staff.</p>
<a href="https://goo.gl/maps/la">Map</a><a href="https://www.facebook.com/littleacorns">Facebook</a>""", ld(**{"@type": "ChildCare", "name": "Little Acorns"}), lang="en-IE"),
    "/about": inner("About us"), "/fees": inner("Fees"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME | {"1.6"})

# 28. pest control page where everything sits on the inner pages, as many small sites do
site("pest control with proof on the About page, healthy", "clearhousepest.com", {
    "/": doc("Clearhouse Pest Control | Exterminator in Joliet, IL",
             "Ant, mouse and wasp control in Joliet and Will County. Safe for pets and kids. See what we treat, then call or send a short request for service.",
             """<header><a href="/">Clearhouse</a><nav><a href="/what-we-treat">What we treat</a><a href="/about">Learn more</a><a href="/contact">Contact</a></nav><a href="tel:8155550141">815-555-0141</a></header><h1>Pest control in Joliet</h1><p>Ants, mice, wasps. Gone.</p><a href="https://goo.gl/maps/ch">Map</a><a href="https://www.facebook.com/clearhouse">Facebook</a>""", ld(**{"@type": "HomeAndConstructionBusiness", "name": "Clearhouse"})),
    "/what-we-treat": inner("What we treat"), "/about": inner("About us", "<p>Family owned. Licensed and insured. Serving Joliet and Shorewood. Open Mon-Sat 8am-6pm. We respond within 2 hours. Satisfaction guaranteed. What our customers say: great.</p><a href='/contact'>Contact us</a>"), "/contact": inner("Contact", FORM)}, maybe={"1.6"})


# =============================================================== one healthy electrician, one thing changed at a time

E_HEAD = ld(**{"@type": "Electrician", "name": "Voltline Electric"})
E_PHONE = '<a href="tel:+16305550125">(630) 555-0125</a>'
E_NAV = '<nav><a href="/">Home</a><a href="/services">Services</a><a href="/about">About us</a><a href="/contact">Contact</a></nav>'
E_BODY = (f'<header><a href="/">Voltline</a>{E_NAV}{E_PHONE}</header><h1>Electrician in Wheaton</h1><p>Licensed and insured. Serving Wheaton and Winfield. Hours: Mon-Fri 7am-5pm. We reply within one hour. One-year warranty.</p>'
          '<h2>What our customers say</h2><p>On time, tidy, fair.</p><img src="/van.webp" alt="Our van"><footer><a href="https://maps.app.goo.gl/vl">Map</a><a href="https://www.facebook.com/voltline">Facebook</a></footer>')
E_TITLE = "Voltline Electric | Licensed Electrician in Wheaton, IL"
E_DESC = "Panel upgrades, lighting and repairs in Wheaton by licensed electricians. Clear prices before we start. Call or send a request and hear back today."


def volt(name, *changes, faults=(), maybe=(), says=None, never=None, pages=None, title=E_TITLE, desc=E_DESC, head=E_HEAD, lang="en", home=None, wrap=None, **world):
    body = E_BODY
    for a, b in changes:
        assert a in body, a
        body = body.replace(a, b, 1)
    h = home if home is not None else doc(title, desc, body, head, lang)
    p = {"/": wrap(h) if wrap else h, "/services": inner("Services"), "/about": inner("About us"), "/contact": inner("Contact", FORM), "/van.webp": PIC, **(pages or {})}
    site(name, "voltlineelectric.com", p, faults, maybe, says, never, **world)


FOOT = "<footer>"
volt("control: the healthy electrician")

# --- links
volt("other websites turn robots away (403, 429, 999)", (FOOT, FOOT + '<a href="https://partner.example/a">BBB</a><a href="https://partner.example/b">Supplier</a><a href="https://partner.example/c">Award</a>'),
     more={"partner.example": {"/a": (403, {}, ""), "/b": (429, {}, ""), "/c": (999, {}, "")}})
volt("one supplier's website answers 503 to robots", (FOOT, FOOT + '<a href="https://partner.example/a">Supplier</a>'), more={"partner.example": {"/a": (503, {}, "")}}, never={"6.6": "nowhere"})
volt("own page is stuck in a redirect loop", ('<a href="/about">About us</a>', '<a href="/about">About us</a><a href="/loop">Specials</a>'), pages={"/loop": (302, {"Location": "/loop"}, "")}, faults={"6.6"}, says={"6.6": "/loop"})
volt("trailing slash and http to https hops", ('href="/about"', 'href="http://voltlineelectric.com/about"'), pages={"/about": (301, {"Location": "/about/"}, ""), "/about/": inner("About us")})
volt("query-string, anchor, mailto, sms, javascript, whatsapp and empty links", (FOOT, FOOT + '<a href="/services?ref=footer#panels">Panels</a><a href="#top">Top</a><a href="mailto:hi@voltline.example?subject=Hi">Mail</a><a href="sms:+16305550125">Text us</a>'
     '<a href="javascript:void(0)">Chat</a><a href="whatsapp://send?phone=1630">WhatsApp</a><a href="">Reload</a><a href="?lang=en">English</a>'), pages={"/services?ref=footer": inner("Services"), "/?lang=en": "<p>Home</p>"})
volt("protocol-relative link and picture", ('src="/van.webp"', 'src="//voltlineelectric.com/van.webp"'), ('href="/services"', 'href="//voltlineelectric.com/services"'))
volt("Facebook link typed without https://", ('href="https://www.facebook.com/voltline"', 'href="www.facebook.com/voltline"'), faults={"6.6", "6.4"}, says={"6.6": "www.facebook.com/voltline"})
volt("link left as a bare http://", (FOOT, FOOT + '<a href="http://">Coming soon</a>'), faults={"6.6"})
volt("link with spaces and accents in its address", (FOOT, FOOT + '<a href="/our work/café.html">Our work</a>'), pages={"/our%20work/caf%C3%A9.html": inner("Our work")})
volt("small page that asks 'Can't find what you need?'", pages={"/services": doc("Services", "Services", "<h2>Not found what you need?</h2><p>Contact us and we will help you.</p><a href='/contact'>Contact us</a>")})
volt("dead link behind a redirect", ('href="/services"', 'href="/old-services"'), pages={"/old-services": (301, {"Location": "/services-2019"}, "")}, faults={"6.6"}, says={"6.6": "/old-services"})
volt("ten old city pages removed", (FOOT, FOOT + "".join(f'<a href="/areas/town-{i}">Town {i}</a>' for i in range(10))), faults={"6.6"}, says={"6.6": "10 links"})
volt("PDF brochure link", (FOOT, FOOT + '<a href="/brochure.pdf">Brochure</a>'), pages={"/brochure.pdf": (200, {"Content-Type": "application/pdf"}, b"%PDF-1.7" + b"0" * 90000)})

# --- phones and call links
volt("call button that dials by script", (E_PHONE, """<button onclick="window.location.href='tel:+16305550125'">Call now</button>"""), says={}, never={"4.1": "No phone number"})
volt("only phone number is in a hidden pop-up", (E_PHONE, '<div class="popup" style="display:none">Call (630) 555-0125</div>'), pages={"/services": inner("Services"), "/contact": inner("Contact", FORM)}, faults={"2.4", "4.1"})
volt("number typed with an extension", ("(630) 555-0125", "(630) 555-0125 ext. 4"))
volt("number written with letters and digits", ("(630) 555-0125", "630-55-VOLTS"), never={"4.1": "No phone"})
volt("number is a business line and a fax in the header", (E_PHONE, E_PHONE + " Fax (630) 555-0126"))
volt("fifty-link menu before the number in the hero", (E_NAV, "<ul>" + "".join(f'<li><a href="/services">Electrician in Town Number {i}</a></li>' for i in range(40)) + '<li><a href="/about">About us</a></li><li><a href="/contact">Contact</a></li></ul>'), (E_PHONE, ""),
     ("<h1>Electrician in Wheaton</h1>", "<h1>Electrician in Wheaton</h1><p>Call (630) 555-0125 today</p>"), faults={"2.4"})

# --- hours, area, wording
volt("hours in a table with separate open and close columns", ("Hours: Mon-Fri 7am-5pm. ", ""), ("<h2>What", "<table><tr><th>Day</th><th>Open</th><th>Close</th></tr><tr><td>Monday</td><td>7:00 AM</td><td>5:00 PM</td></tr><tr><td>Tuesday</td><td>7:00 AM</td><td>5:00 PM</td></tr></table><h2>What"))
volt("hours written 0700-1700", ("Hours: Mon-Fri 7am-5pm", "Hours: Monday to Friday 0700-1700"))
volt("license written as 'License: 055-042345'", ("Licensed and insured", "Illinois electrical license: 055-042345"), title="Voltline Electric | Electrician in Wheaton, Illinois", says={})
volt("speed promise in the words 'We answer within one hour'", ("We reply within one hour", "We answer within one hour"))
volt("no licence words anywhere", ("Licensed and insured. ", ""), title="Voltline Electric | Electrician in Wheaton, Illinois", faults={"6.2"})
volt("reviews shown as 4.9 stars on Google", ("<h2>What our customers say</h2><p>On time, tidy, fair.</p>", "<h2>Loved by neighbors</h2><p>4.9 &#9733; on Google (212)</p>"))
volt("reviews under 'Don't take our word for it'", ("<h2>What our customers say</h2>", "<h2>Don&rsquo;t just take our word for it</h2>"))
volt("guarantee and review words only in hidden text", ("One-year warranty.", '<span style="display:none">One-year warranty. Guaranteed.</span>'), faults={"6.5"})

# --- forms
volt("only a mailing list form with first and last name", pages={"/contact": inner("Contact", '<form action="https://voltline.us1.list-manage.example/subscribe/post" id="mc-embedded-subscribe-form"><label for="a">Email Address</label><input type="email" name="EMAIL" id="a"><label for="b">First Name</label><input name="FNAME" id="b"><label for="c">Last Name</label><input name="LNAME" id="c"><input type="submit" value="Subscribe"></form>')}, faults={"4.2"})
volt("only form is a blog comment box", ('<a href="/about">About us</a>', '<a href="/about">About us</a><a href="/blog/led">LED tips</a>'), pages={"/contact": inner("Contact", "<p>Call us.</p>"), "/blog/led": inner("LED tips", '<form action="/wp-comments-post.php" method="post" id="commentform" class="comment-form"><label for="c">Comment</label><textarea id="c" name="comment"></textarea><label for="a">Name</label><input id="a" name="author"><label for="b">Email</label><input id="b" name="email"></form>')}, faults={"4.2"})
volt("booking widget added by a script tag", pages={"/contact": inner("Contact", "<p>Pick a time or <a href='tel:6305550125'>call us</a>:</p><div class='jobber-inline'></div>")}, home=doc(E_TITLE, E_DESC, E_BODY + '<script src="https://d3ey4dbjkt2f6s.cloudfront.example/assets/external/work_request_embed.js" clienthub_id="1"></script><a href="https://clienthub.getjobber.com/client_hubs/1/public/work_request/new">Request work</a>', E_HEAD))

# --- JavaScript and pictures
volt("react page with a logo while it loads", home='<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width"><title>Voltline Electric of Wheaton</title><script type="module" src="/assets/index-4f.js"></script></head><body><div id="root"><div class="splash"><img src="/van.webp" alt="Voltline"></div></div></body></html>',
     maybe={"1.5", "1.6", "1.7", "2.4", "3.2", "3.3", "3.4", "3.5-linked", "4.1", "4.2", "4.3", "4.4", "4.5", "4.6", "5.2", "6.1", "6.2", "6.4", "6.5", "6.6", "7.1", "7.2", "7.3"}, says={"4.1": "JavaScript"})
volt("short static page with an empty chat holder", home=doc(E_TITLE, E_DESC, E_BODY.replace("<footer>", '<div id="app"></div><footer>') + '<script src="/chat.js"></script>', E_HEAD), pages={"/chat.js": JS})
volt("page whose text is all in one big picture with full alt text", home=doc(E_TITLE, E_DESC, '<img src="/van.webp" alt="Voltline Electric. Licensed electrician in Wheaton. Call (630) 555-0125. Open Mon-Fri 7am to 5pm. Serving Wheaton and Winfield.">', E_HEAD),
     maybe={"1.5", "1.6", "1.7", "2.4", "3.3", "3.4", "3.5-linked", "4.1", "4.2", "4.3", "4.4", "4.5", "4.6", "5.2", "6.1", "6.2", "6.4", "6.5", "6.6", "7.1", "7.2", "7.3"}, says={"4.1": "picture"})

# --- robots, sitemaps, indexing
R = "/robots.txt"
volt("robots.txt with a BOM shuts everyone out", pages={R: (200, TXT, b"\xef\xbb\xbfUser-agent: *\nDisallow: /\n")}, faults={"3.8"}, maybe={"1.5", "1.6", "4.2", "4.3", "6.6", "8.4", "4.4"})
volt("robots.txt: Allow is longer than Disallow", pages={R: (200, TXT, "User-agent: *\nDisallow: /s\nAllow: /services\nAllow: /sitemap.xml\n")})
volt("robots.txt: wildcard, crawl-delay and comments", pages={R: (200, TXT, "# hi\nUser-agent: *\nCrawl-delay: 10\nDisallow: /*.php$\nDisallow: /*?s=\n")})
volt("robots.txt answers with the site's own 404 page and status 200", pages={R: "<!doctype html><html><body>User-agent: * Disallow: /</body></html>"})
volt("picture previews switched off is not noindex", head=E_HEAD + '<meta name="robots" content="index, follow, max-snippet:-1, max-image-preview:none">')
volt("X-Robots-Tag limits previews only", pages={"/": (200, {"X-Robots-Tag": "max-image-preview: none"}, doc(E_TITLE, E_DESC, E_BODY, E_HEAD))})
volt("sitemap index at /wp-sitemap.xml only", pages={"/sitemap.xml": None, "/wp-sitemap.xml": (200, XML, "<?xml version='1.0'?><sitemapindex/>")})
volt("no sitemap anywhere", pages={"/sitemap.xml": None}, faults={"3.8"})

# --- encodings, sizes, markup
volt("windows-1252 page that says it is utf-8", title="Voltline Électric | Licensed Electrician in Wheaton, IL", pages={}, wrap=lambda h: (200, {"Content-Type": "text/html"}, h.replace('charset="utf-8"', 'charset="windows-1252"').encode("cp1252", "replace")), says={"3.1": "Électric"})
volt("server says iso-8859-1, page is utf-8", title="Voltline Électric | Licensed Electrician in Wheaton, IL", wrap=lambda h: (200, {"Content-Type": "text/html; charset=ISO-8859-1"}, h.encode()))
volt("title with an emoji and an ampersand", title="Voltline &amp; Sons \u26a1 Licensed Electricians in Wheaton, IL", says={"3.1": "& Sons"})
volt("1.5 MB of page code", (FOOT, "<div>" + "<span class='x-very-long-builder-class-name'></span>" * 32000 + "</div>" + FOOT))
volt("broken HTML: unclosed tags and stray quotes", ("<p>Licensed", '<p class="x""><b><i>Licensed'), ("<h2>What", "</div></p><h2>What"))


def slow_first(seconds=2.2):
    """The first visit wakes a sleeping server; later ones are quick."""
    state = {"n": 0}

    def go(h):
        state["n"] += 1
        if state["n"] in (1,):
            time.sleep(seconds)
        return 200, {}, doc(E_TITLE, E_DESC, E_BODY, E_HEAD)
    return go


volt("slow only on the very first visit", pages={"/": slow_first()})
volt("certificate from a 6-day short-lived issuer, renewed yesterday", certs=lambda: {"voltlineelectric.com": make_cert(["voltlineelectric.com"], 1, 5)})
volt("90-day certificate with 12 days left", certs=lambda: {"voltlineelectric.com": make_cert(["voltlineelectric.com"], 78, 12)}, faults={"8.3"})
volt("expired certificate, http still opens", certs=lambda: {"voltlineelectric.com": make_cert(["voltlineelectric.com"], 100, -3)}, plain=("voltlineelectric.com",), faults={"3.7"}, maybe={"8.1", "8.3"}, says={"3.7": "expired"})
volt("self-signed certificate, http still opens", certs=lambda: {"voltlineelectric.com": make_cert(["voltlineelectric.com"], 10, 300, signed=False)}, plain=("voltlineelectric.com",), faults={"3.7"}, maybe={"8.1", "8.3"})
volt("certificate for another name, http still opens", certs=lambda: {"voltlineelectric.com": make_cert(["cpanel.hosting.example"], 10, 60)}, plain=("voltlineelectric.com",), faults={"3.7"}, maybe={"8.1", "8.3"}, says={"3.7": "another address"})
volt("a 5 MB photo on the homepage", pages={"/van.webp": (200, {"Content-Type": "image/jpeg"}, b"x" * 5 * 1024 * 1024)}, faults={"1.5", "1.6"}, says={"1.6": "5.0 MB"})
volt("60 small pictures, scripts and styles, as WordPress sites have", (FOOT, "".join(f'<img src="/i/{i}.webp" alt="Job {i}">' for i in range(45)) + FOOT), pages={f"/i/{i}.webp": (200, {"Content-Type": "image/webp"}, b"x" * 9000) for i in range(45)})

# --- certificates and email records
volt("SPF passed on with redirect=", txt={"voltlineelectric.com": ["v=spf1 redirect=_spf.mailhost.example"]})
volt("SPF without any 'all'", txt={"voltlineelectric.com": ["v=spf1 include:_spf.google.com mx"]}, faults={"8.5"})
volt("SPF that lets anyone in", txt={"voltlineelectric.com": ["v=spf1 +all"]}, faults={"8.5"})
volt("two SPF records", txt={"voltlineelectric.com": ["v=spf1 include:a.example ~all", "v=spf1 include:b.example ~all"]}, faults={"8.5"})
volt("two DMARC records", txt={"_dmarc.voltlineelectric.com": ["v=DMARC1; p=reject", "v=DMARC1; p=none"]}, faults={"8.6"})
volt("DMARC on p=none", txt={"_dmarc.voltlineelectric.com": ["v=DMARC1; p=none; rua=mailto:x@y.example"]}, faults={"8.6"})
volt("DMARC with odd spacing and capitals", txt={"_dmarc.voltlineelectric.com": ["V=DMARC1 ;P = Reject ; pct=100"]})
volt("name server does not answer", txt={"voltlineelectric.com": "error", "_dmarc.voltlineelectric.com": "error"}, maybe={"8.5", "8.6"})
volt("only one security header", headers={"Strict-Transport-Security": "max-age=63072000", "X-Content-Type-Options": "nosniff"}, faults={"8.2"})
volt("site that only opens over http", plain=("voltlineelectric.com",), lookups={"voltlineelectric.com": "http only"}, faults={"3.7"}, maybe={"8.1", "8.3"})

# =============================================================== second round

volt("other owners' words: 'Refunds within 5 business days' is not a speed promise", ("We reply within one hour. ", "Refunds within 5 business days. "), faults={"4.5"})
volt("contact page headed by the phone number, area code 404 written with dots", pages={"/contact": doc("Contact Voltline", "Contact", "<h1>404.555.0125</h1>" + FORM)})
volt("robots.txt welcomes Google only", pages={R: (200, TXT, "User-agent: Googlebot\nDisallow:\n\nUser-agent: *\nDisallow: /\n")}, maybe={"3.8", "1.5", "1.6", "4.2", "4.3", "4.4", "6.6", "8.4"})
volt("robots.txt answers 403, sitemap is there", pages={R: (403, {}, "no")}, never={"3.8": "there is no robots.txt"})
volt("server sends brotli although we didn't ask", pages={"/": (200, {"Content-Encoding": "br"}, b"\x1b\xb7\x06\x00\x8c\x0f\x99\x81" + bytes(range(256)) * 20)}, says={"refused": "packed in a way our checker can't open"})
volt("page saved as UTF-16", wrap=lambda h: (200, {"Content-Type": "text/html"}, h.replace('<meta charset="utf-8">', "").encode("utf-16")))
volt("grey text on a white button, set inline", ("<h2>What", '<p style="color:#aaaaaa;background-color:#ffffff">Ask about financing</p><h2>What'), faults={"7.5"})
volt("section titles jump from H2 to H4", ("<p>On time", "<h4>Ana, Wheaton</h4><p>On time"), faults={"7.3"})
volt("cookie banner heading before the main heading", ("<header>", '<div role="dialog"><h2>We value your privacy</h2><p>We use cookies.</p><button>Accept</button></div><header>'))
volt("contact form without labels, only placeholders", ("<footer>", '<form><input name="name" placeholder="Name"><input name="phone" placeholder="Phone"><textarea name="msg" placeholder="Message"></textarea><button>Send</button></form><footer>'), faults={"7.2"})
volt("fixed-width page and no call link", (E_PHONE, "(630) 555-0125"), home=None, faults={"2.4"})
volt("two different main headings and a dead picture", ("<h2>What our customers say</h2>", "<h1>What our customers say</h1>"), ("/van.webp", "/vam.webp"), faults={"3.3", "6.6"}, maybe={"1.6"}, says={"6.6": "vam.webp"})
volt("title cut short and description too long", title="Voltline", desc=E_DESC + " " + E_DESC, faults={"3.1", "3.2"})
volt("logo linked with the full address and index.html", ('<a href="/">Voltline</a>', '<a href="https://www.voltlineelectric.com/index.html">Voltline</a>'), pages={"/index.html": inner("Home")}, more={"www.voltlineelectric.com": "voltlineelectric.com"})
volt("many old scripts in the head", head=E_HEAD + "".join(f'<script src="/j{i}.js"></script>' for i in range(5)), pages={f"/j{i}.js": JS for i in range(5)}, faults={"1.7"})
volt("email only on the contact page, no form at all", pages={"/contact": inner("Contact", "<a href='mailto:hi@voltlineelectric.com'>Email us</a>")}, faults={"4.2"})
volt("HTTPS works but the typed address goes to the www name", more={"www.voltlineelectric.com": "voltlineelectric.com"})

site("hardware store is not a plumber, healthy", "villagehardwareparkridge.com", {
    "/": doc("Village Hardware | Hardware Store in Park Ridge, IL",
             "Paint, tools, keys, plumbing and electrical supplies in Park Ridge since 1951. Ask our staff anything. Open seven days, free parking out back.",
             """<header><a href="/">Village Hardware</a><nav><a href="/departments">Departments</a><a href="/about">About us</a><a href="/contact">Contact</a></nav><a href="tel:8475550147">847-555-0147</a></header><h1>Your neighborhood hardware store</h1><h2>Plumbing and electrical supplies</h2><p>Faucets, drains, water heaters, gutters and paint.</p><h2>Reviews</h2><p>They have everything.</p>
<p>15 S Prospect Ave, Park Ridge, IL 60068. Open 7 days, 8am-7pm.</p><a href="https://goo.gl/maps/vh">Map</a><a href="https://www.facebook.com/villagehardware">Facebook</a>""", ld(**{"@type": "LocalBusiness", "name": "Village Hardware"})),
    "/departments": inner("Departments"), "/about": inner("About us"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME | {"1.6"})
site("airport parking lot that says 'parked free', healthy", "skyparkrosemont.com", {
    "/": doc("SkyPark Rosemont | Airport Parking near O'Hare Airport",
             "Covered airport parking near O'Hare with a shuttle every ten minutes. Book a space online or call the lot. Open day and night, all year round.",
             """<header><a href="/">SkyPark</a><nav><a href="/rates">Rates</a><a href="/about">About us</a><a href="/book">Book a space</a></nav><a href="tel:8475550158">847-555-0158</a></header><h1>Park here, fly there</h1><p>Your first day is parked free when you book online. Open 24 hours, 6100 N River Rd, Rosemont, IL 60018.</p><h2>Reviews</h2><p>Fast shuttle.</p><a href="https://goo.gl/maps/sp">Map</a><a href="https://www.facebook.com/skypark">Facebook</a>""",
             ld(**{"@type": "LocalBusiness", "name": "SkyPark"})),
    "/rates": inner("Rates"), "/about": inner("About us"), "/book": inner("Book", FORM)}, maybe=NOT_HOME | {"1.6"})
site("Madrid dentist, English page, number written the Spanish way", "www.clinicasolmadrid.es", {
    "/": doc("Clinica Sol | English-Speaking Dentist in Madrid, Spain",
             "English-speaking dentists in central Madrid for checkups, whitening and emergencies. New patients welcome. Call or write and we reply the same day.",
             """<header><a href="/">Clinica Sol</a><nav><a href="/treatments">Treatments</a><a href="/team">Our team</a><a href="/contact">Contact</a></nav><p>912 34 56 78</p></header><h1>Your dentist in Madrid</h1><p>Find us at Calle Mayor 12, 28013 Madrid. Mon-Fri 9:00-19:00.</p><h2>Patient reviews</h2><p>Lovely.</p><a href="https://goo.gl/maps/cs">Map</a><a href="https://www.instagram.com/clinicasol">Instagram</a>""",
             ld(**{"@type": "Dentist", "name": "Clinica Sol"}), lang="en"),
    "/treatments": inner("Treatments"), "/team": inner("Our team"), "/contact": inner("Contact", FORM)}, faults={"2.4"}, maybe=NOT_HOME | {"1.6"}, says={"2.4": "912 34 56 78"})
site("WooCommerce tea shop with 'Reviews (0)' and no reviews", "steepandstone.com", {
    "/": doc("Steep &amp; Stone | Loose Leaf Tea Shop in Evanston, IL",
             "Loose leaf tea, pots and gifts from a small shop in Evanston. Free shipping over $40. Order online or come in and smell a few before you choose.",
             """<header><a href="/">Steep &amp; Stone</a><nav><a href="/shop/">Shop</a><a href="/product/oolong/">Oolong</a><a href="/about/">About us</a><a href="/contact/">Contact</a></nav><a href="tel:8475550163">847-555-0163</a></header><h1>Tea worth sitting down for</h1><p>1601 Sherman Ave, Evanston, IL 60201. Daily 10am-6pm.</p><a href="https://goo.gl/maps/ss">Map</a><a href="https://www.instagram.com/steepandstone">Instagram</a>""", ld(**{"@type": "Store", "name": "Steep & Stone"})),
    "/shop/": inner("Shop", "<a href='/?add-to-cart=1'>Add to cart</a>"), "/product/oolong/": inner("Oolong", '<button>Add to cart</button><ul class="tabs"><li><a href="#tab-reviews">Reviews (0)</a></li></ul><div id="tab-reviews"><h2 class="woocommerce-Reviews-title">Reviews</h2><p class="woocommerce-noreviews">There are no reviews yet.</p></div>'),
    "/about/": inner("About us", "<a href='/contact/'>Contact us</a>"), "/contact/": inner("Contact", FORM)}, faults={"5.2"}, maybe=NOT_HOME | {"1.6"})
