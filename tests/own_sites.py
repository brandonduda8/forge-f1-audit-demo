"""46 more website situations, written after the outside review and unlike anything in it. The right answers were
written down before the first run; see review_sites.py for what the lists mean."""
from review_sites import (E_BODY, E_DESC, E_HEAD, E_NAV, E_PHONE, E_TITLE, FOOT, FORM, NOT_HOME, PIC, SITES, TXT, doc, inner, ld, site, volt)

from small_internet import GOOD_HEADERS

_FROM = len(SITES)
WORDS_IN_ENGLISH = {"4.3", "4.5", "4.6", "5.2", "6.1", "6.2", "6.5"}          # word searches: only fair on an English page

# ================================================================ whole sites: other trades, builders and countries

site("locksmith on Duda, open round the clock", "www.keystonelocksmith.com", {
    "/": doc("Keystone Locksmith | 24 Hour Locksmith in Waukegan, IL",
             "Locked out in Waukegan or Lake County? A real locksmith answers day and night. House, car and office locks. Clear price before we start.",
             """<div id="dm"><div class="dmOuter"><div class="dmInner"><div class="dmHeaderContainer"><a href="/"><img src="/logo.webp" alt="Keystone Locksmith"></a>
<ul class="unifiednav__container"><li><a href="/home-lockout" class="unifiednav__item">Home lockout</a></li><li><a href="/car-lockout">Car lockout</a></li><li><a href="/about">Our story</a></li><li><a href="/contact">Contact</a></li></ul>
<a class="u_btn dmCall" href="tel:847-555-0161" data-type="call"><span class="iconBg"></span><span class="text">Call 24/7: 847-555-0161</span></a></div>
<div class="dmBody"><h1>Locked out? We are on our way.</h1><p>At your door in about 30 minutes, anywhere in Lake County. Day, night, weekends and holidays.</p><p>Licensed, bonded &amp; insured. Every lock we fit is guaranteed for 90 days.</p>
<h2>Family-run for 22 years</h2><h2>Rated 5.0 by 212 customers</h2><p>&ldquo;Fast, kind and honest.&rdquo; Renee P.</p><a href="https://www.google.com/maps/place/?q=place_id:abc">Find us on Google Maps</a><a href="https://www.facebook.com/keystonelock">Facebook</a></div></div></div></div>""",
             ld(**{"@type": "Locksmith", "name": "Keystone Locksmith"})),
    "/logo.webp": PIC, "/home-lockout": inner("Home lockout"), "/car-lockout": inner("Car lockout"), "/about": inner("Our story"), "/contact": inner("Contact", FORM)})

site("piano teacher who only takes email", "www.lenaplayspiano.com", {
    "/": doc("Lena Hartwell Piano | Piano Lessons in Oak Park, Illinois",
             "Piano lessons for children and nervous adults in Oak Park. Weekly lessons in a calm home studio, with two easy recitals a year. Write to Lena.",
             """<div class="wsite-header"><a href="/"><span id="wsite-title">Lena Hartwell Piano</span></a><ul class="wsite-menu-default"><li><a href="/lessons.html">Lessons</a></li><li><a href="/contact.html">Contact</a></li></ul></div>
<h1 class="wsite-content-title">Piano lessons in Oak Park</h1><div class="paragraph">My name is Lena and I have taught piano for 19 years. Lessons run Monday through Thursday, 3 to 8 pm, in my home studio in Oak Park.</div>
<h2>What parents say</h2><div class="paragraph">&ldquo;Our son practices without being asked.&rdquo;</div><a href="mailto:lena@lenaplayspiano.com">lena@lenaplayspiano.com</a> <a href="/contact.html">Ask about a first lesson</a>
<a href="https://goo.gl/maps/lena">Map</a> <a href="https://www.instagram.com/lenaplayspiano">Instagram</a>""", ld(**{"@type": "MusicSchool", "name": "Lena Hartwell Piano"})),
    "/lessons.html": inner("Lessons", "<a href='/contact.html'>Contact Lena</a>"), "/contact.html": inner("Contact", FORM)},
    faults={"2.4", "3.4", "4.1"}, maybe=NOT_HOME, says={"4.1": "MINOR", "2.4": "No phone number"})

site("funeral home, quiet words", "www.pellegrinofuneral.com", {
    "/": doc("Pellegrino &amp; Sons Funeral Home | Funerals in Cicero, IL",
             "Funerals, cremation and planning ahead, arranged with care by the Pellegrino family in Cicero. Someone is here to answer day and night.",
             """<header><a href="/">Pellegrino &amp; Sons</a><nav><a href="/obituaries">Obituaries</a><a href="/plan-ahead">Plan ahead</a><a href="/our-family">Our family</a><a href="/contact">Contact</a></nav><a href="tel:+17085550182">708.555.0182</a></header>
<h1>When a life has been lived, we are here</h1><p>We are here 24 hours a day, every day. Three generations of our family have cared for families in Cicero, Berwyn and Stickney since 1931.</p><h2>Words from families we have served</h2><p>&ldquo;You thought of everything, so we did not have to.&rdquo;</p>
<a href="https://maps.google.com/?q=Pellegrino">Directions</a><a href="https://www.facebook.com/pellegrino">Facebook</a>""", ld(**{"@type": "LocalBusiness", "name": "Pellegrino & Sons"})),
    "/obituaries": inner("Obituaries"), "/plan-ahead": inner("Plan ahead"), "/our-family": inner("Our family"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME)

site("tax adviser in Cologne, German, number not a link", "www.steuerbuero-brandt.de", {
    "/": doc("Steuerbüro Brandt | Steuerberater in Köln-Ehrenfeld",
             "Steuererklärung, Buchhaltung und Lohnabrechnung für Familien und kleine Betriebe in Köln. Feste Preise, klare Worte. Rufen Sie uns an oder schreiben Sie uns.",
             """<header><a href="/">Steuerbüro Brandt</a><nav><a href="/leistungen">Leistungen</a><a href="/ueber-uns">Über uns</a><a href="/kontakt">Kontakt</a></nav><span>Tel. 0221 / 555 01 94</span></header><h1>Steuern, einfach erklärt</h1>
<p>Montag bis Freitag 9 bis 17 Uhr. Wir betreuen Mandanten in Köln und Umgebung.</p><a href="https://maps.app.goo.gl/brandt">Anfahrt</a><a href="https://www.linkedin.com/company/brandt">LinkedIn</a>""", ld(**{"@type": "AccountingService", "name": "Brandt"}), lang="de"),
    "/leistungen": doc("Leistungen", "Leistungen", "<h1>Leistungen</h1><p>Wir machen das für Sie.</p>", lang="de"), "/ueber-uns": doc("Über uns", "Über uns", "<h1>Über uns</h1><p>Seit 1998 in Köln.</p>", lang="de"),
    "/kontakt": doc("Kontakt", "Kontakt", "<h1>Kontakt</h1><form action='/senden' method='post'><label for=a>Ihr Name</label><input id=a name=name><label for=b>E-Mail</label><input id=b name=email type=email><label for=c>Ihre Nachricht</label><textarea id=c name=nachricht></textarea><button>Absenden</button></form>", lang="de")},
    faults={"2.4"}, maybe=WORDS_IN_ENGLISH, says={"2.4": "0221"})

site("sweet shop in Bengaluru", "www.anandasweets.in", {
    "/": doc("Ananda Sweets | Fresh Mysore Pak and Snacks in Jayanagar",
             "Fresh mysore pak, laddu and savouries made every morning in Jayanagar, Bengaluru. Home delivery and festival boxes. Call or visit the shop today.",
             """<header><a href="/">Ananda Sweets</a><nav><a href="/sweets">Sweets</a><a href="/festival-boxes">Festival boxes</a><a href="/contact-us">Contact us</a></nav><a href="tel:+919845012345">+91 98450 12345</a> <span>080 4123 0188</span></header><h1>Sweets the way Amma makes them</h1>
<p>Open all days, 10 am to 9.30 pm. Home delivery across Jayanagar and JP Nagar.</p><p>The Rao family has run the shop since 1974.</p><h2>Our customers write</h2><p>&ldquo;Best mysore pak in the city.&rdquo; 4.7/5 on Google</p><a href="https://maps.app.goo.gl/ananda">Map</a><a href="https://www.instagram.com/anandasweets">Instagram</a>""",
             ld(**{"@type": "Bakery", "name": "Ananda Sweets"}), lang="en-IN"),
    "/sweets": inner("Sweets"), "/festival-boxes": inner("Festival boxes"), "/contact-us": inner("Contact us", FORM)}, maybe=NOT_HOME)

site("ramen shop in Tokyo, written in Japanese", "www.menya-kaze.jp", {
    "/": doc("麺屋かぜ｜中野駅すぐの醤油ラーメン専門店", "中野駅から歩いて三分の小さなラーメン店です。毎朝仕込む鶏と煮干しの醤油スープ、自家製の細麺をどうぞ。お持ち帰りのご予約はお電話で承ります。皆さまのお越しをお待ちしております。",
             """<header><a href="/">麺屋かぜ</a><nav><a href="/menu">お品書き</a><a href="/access">アクセス</a><a href="/contact">お問い合わせ</a></nav><a href="tel:0355500142">03-5550-0142</a></header><h1>毎朝仕込む、鶏と煮干しの一杯</h1>
<p>営業時間 11:00〜21:00 水曜定休</p><p>東京都中野区中野5丁目</p><a href="https://maps.app.goo.gl/kaze">地図</a><a href="https://www.instagram.com/menyakaze">Instagram</a>""", ld(**{"@type": "Restaurant", "name": "麺屋かぜ"}), lang="ja"),
    "/menu": doc("お品書き", "お品書き", "<h1>お品書き</h1><p>醤油ラーメン</p>", lang="ja"), "/access": doc("アクセス", "アクセス", "<h1>アクセス</h1><p>中野駅から三分</p>", lang="ja"),
    "/contact": doc("お問い合わせ", "お問い合わせ", "<h1>お問い合わせ</h1><form method=post action=/send><label for=a>お名前</label><input id=a name=name><label for=b>メール</label><input id=b type=email name=email><label for=c>内容</label><textarea id=c name=message></textarea><button>送信</button></form>", lang="ja")},
    maybe=WORDS_IN_ENGLISH)

site("food truck on one page, no form", "tacotruckluna.com", {
    "/": doc("Luna Taco Truck | Tacos and Catering in Will County, IL",
             "Fresh tacos from a sky blue truck. See where Luna parks this week in Joliet, Lockport and Plainfield, or have us cater your party. Call or text.",
             """<header><b>Luna Taco Truck</b> <a href="tel://8155550177">(815) 555-0177</a></header><h1>Find the blue truck</h1><ul><li>Thursday: French Market, Joliet, 11am-2pm</li><li>Friday: Lockport Brewery, 5pm-9pm</li><li>Saturday: Settlers Park, Plainfield, noon-8pm</li></ul>
<h2>We cater</h2><p>Email <a href="mailto:hola@tacotruckluna.com">hola@tacotruckluna.com</a> with your date.</p><p>Hi, we are Marisol and Beto, and this truck is our whole life.</p><p>&ldquo;Best al pastor in Joliet&rdquo; &#9733;&#9733;&#9733;&#9733;&#9733; Google review</p><a href="https://www.instagram.com/lunatruck">Instagram</a> <a href="https://maps.app.goo.gl/luna">Today&rsquo;s spot</a>""",
             ld(**{"@type": "FoodEstablishment", "name": "Luna Taco Truck"}))}, maybe=NOT_HOME | {"4.2"}, says={"4.2": "normal for"})

site("landscaper with one long page and anchor links", "greenthumbgarcia.com", {
    "/": doc("Garcia Landscaping | Lawn Care and Patios in Addison, IL",
             "Weekly mowing, spring cleanups, patios and planting in Addison and Elmhurst. Tell us about your yard and get a price by tomorrow. Free estimates.",
             """<header><a href="#top">Garcia Landscaping</a><nav><a href="#work">Our work</a><a href="#about">About</a><a href="#contact">Get a free estimate</a></nav><a href="tel:+16305550119">Call (630) 555-0119</a></header><section id="top"><h1>A yard you want to sit in</h1><p>We look after yards in Addison, Elmhurst and Villa Park, April to November, Monday to Saturday.</p></section>
<section id="work"><h2>Our work</h2><img src="/patio.webp" alt="Brick patio with a fire pit"></section><section id="about"><h2>About</h2><p>Hector Garcia started with one mower in 2009. He still walks every job. Fully insured. Plants that die in the first year are replaced for free.</p><p>We text back in under 10 minutes on workdays.</p></section>
<section><h2>Neighbors talk</h2><p>4.8 out of 5 from 96 reviews</p></section><section id="contact"><h2>Get a free estimate</h2>""" + FORM + """</section><footer><a href="https://maps.app.goo.gl/garcia">Google</a><a href="https://www.facebook.com/garcialandscaping">Facebook</a></footer>""",
             ld(**{"@type": "LandscapingBusiness", "name": "Garcia Landscaping"})), "/patio.webp": PIC}, faults={"3.4", "4.6"}, says={"4.6": "Opening hours: not spotted"})

site("inn that takes bookings on another website", "www.thistledowninn.com", {
    "/": doc("Thistledown Inn | Bed and Breakfast in Galena, Illinois",
             "Six quiet rooms in an 1858 brick house, two blocks from Main Street in Galena. Hot breakfast, garden and free parking. Check your dates online.",
             """<header><a href="/">Thistledown Inn</a><nav><a href="/rooms">Rooms</a><a href="/breakfast">Breakfast</a><a href="/innkeepers">Your innkeepers</a></nav><a href="tel:+18155550148">815-555-0148</a><a href="https://hotels.cloudbeds.com/reservation/thstl">Check availability</a></header>
<h1>Sleep in an old house with good beds</h1><p>Check-in 3 to 7 pm, check-out by 11 am. 214 Prospect Street, Galena, IL 61036.</p><p>Your hosts, Anneke and Paul, live next door.</p><h2>Guest reviews</h2><p>&ldquo;We slept like stones.&rdquo;</p><a href="https://goo.gl/maps/thistle">Directions</a><a href="https://www.facebook.com/thistledown">Facebook</a>""",
             ld(**{"@type": "BedAndBreakfast", "name": "Thistledown Inn"})), "/rooms": inner("Rooms", "<a href='https://hotels.cloudbeds.com/reservation/thstl'>Book this room</a>"), "/breakfast": inner("Breakfast", "<a href='tel:8155550148'>Call us</a>"),
    "/innkeepers": inner("Your innkeepers", "<a href='tel:8155550148'>Call us</a>")}, maybe=NOT_HOME | {"4.2"}, more={"hotels.cloudbeds.com": {"*": "<p>Book</p>"}})

site("animal shelter, a charity", "www.pawsandporch.org", {
    "/": doc("Paws &amp; Porch | Animal Shelter and Adoptions in Kankakee",
             "Meet dogs and cats waiting for a porch of their own in Kankakee. Visit Wednesday to Sunday, adopt, foster or give. A no-kill shelter since 2003.",
             """<header><a href="/">Paws &amp; Porch</a><nav><a href="/adopt">Adopt</a><a href="/donate">Donate</a><a href="/volunteer">Volunteer</a><a href="/about-us">About us</a><a href="/contact">Contact</a></nav><a href="tel:+18155550166">(815) 555-0166</a></header><h1>Somebody here is waiting for you</h1>
<p>Visit us Wednesday to Sunday, 12-5pm, at 90 Depot Road, Kankakee, IL 60901.</p><a href="/adopt">Meet the dogs</a><h2>Happy tails</h2><p>&ldquo;Biscuit sleeps on my feet now.&rdquo; The Lund family</p><a href="https://maps.app.goo.gl/paws">Map</a><a href="https://www.facebook.com/pawsporch">Facebook</a>""",
             ld(**{"@type": "AnimalShelter", "name": "Paws & Porch"})), "/adopt": inner("Adopt"), "/donate": inner("Donate"), "/volunteer": inner("Volunteer"), "/about-us": inner("About us"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME | {"5.2"})

site("law office in two languages", "www.reyesimmigration.com", {
    "/": doc("Reyes Immigration Law | Immigration Lawyer in Waukegan",
             "Green cards, work permits and family visas with a lawyer who speaks your language. Offices in Waukegan. Call for a first talk in English or Spanish.",
             """<header><a href="/">Reyes Immigration Law</a><div class="lang"><a hreflang="es" lang="es" href="/es/">Español</a> <a hreflang="en" href="/">English</a></div><nav><a href="/family">Family visas</a><a href="/attorney-reyes">Attorney Reyes</a><a href="/contact">Contact</a></nav><a href="tel:+18475550139">(847) 555-0139</a></header>
<h1>Keep your family together</h1><p lang="es">Hablamos español. Llame hoy.</p><p>Office hours: Mon &ndash; Thu 9 &ndash; 6, Fri 9 &ndash; 1. We help families in Waukegan, North Chicago and Zion.</p><p>Attorney Ines Reyes came here at nine years old and has practiced since 2008.</p><h2>Client stories</h2><p>&ldquo;She called me back the same night.&rdquo;</p><a href="https://goo.gl/maps/reyes">Map</a><a href="https://www.facebook.com/reyeslaw">Facebook</a>""",
             '<link rel="alternate" hreflang="es" href="https://www.reyesimmigration.com/es/">' + ld(**{"@type": "LegalService", "name": "Reyes Immigration Law"}), lang="en-US"),
    "/es/": doc("Reyes", "Reyes", "<h1>Mantenga unida a su familia</h1><p>Llame hoy para una consulta con la abogada.</p>", lang="es"), "/family": inner("Family visas"), "/attorney-reyes": inner("Attorney Reyes"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME)

site("mover with government numbers before the phone number", "bigblockmovers.com", {
    "/": doc("Big Block Movers | Local Moving Company in Des Plaines",
             "Two movers or four, flat hourly price, no fuel fee. Moving homes and apartments in Des Plaines and Chicago since 2011. Get your price in a minute.",
             """<header><small>USDOT 2845551 &middot; MC 905512 &middot; ILCC 184402</small><a href="/">Big Block Movers</a><nav><a href="/services">Services</a><a href="/about">About us</a><a href="/quote">Get a quote</a></nav><a href="tel:+18475550128">847 555 0128</a></header><h1>Moving day, minus the panic</h1>
<p>Moves seven days a week, 7am-7pm, in Des Plaines, Park Ridge and all of Chicagoland. Licensed and insured. Nothing breaks, or we fix it: our no-damage guarantee.</p><p>We confirm every request within two hours.</p><h2>Reviews</h2><p>&ldquo;They wrapped my grandmother's piano like a baby.&rdquo;</p><a href="https://maps.app.goo.gl/bigblock">Map</a><a href="https://www.instagram.com/bigblock">Instagram</a>""",
             ld(**{"@type": "MovingCompany", "name": "Big Block Movers"})), "/services": inner("Services"), "/about": inner("About us"), "/quote": inner("Quote", FORM)}, says={"4.1": "847 555 0128"})

site("nail salon that books on Vagaro", "polishedbymai.com", {
    "/": doc("Polished by Mai | Nail Salon in Schaumburg, Illinois",
             "Gel, dip and hand-painted nails in a small, clean salon in Schaumburg. Book online any time, walk in before noon, or call. New guests welcome.",
             """<header><a href="/">Polished by Mai</a><nav><a href="/services">Services</a><a href="/mai">Meet Mai</a></nav><a href="tel:+12245550153">224-555-0153</a><a class="btn" href="https://www.vagaro.com/polishedbymai/book-now">Book now</a></header><h1>Nails that last</h1>
<p>Tue&ndash;Sat 9:30&ndash;7, Sun 10&ndash;4, closed Monday. Next to the library in Schaumburg.</p><h2>330 five-star reviews</h2><a href="https://maps.app.goo.gl/mai">Map</a><a href="https://www.tiktok.com/@polishedbymai">TikTok</a>""", ld(**{"@type": "NailSalon", "name": "Polished by Mai"})),
    "/services": inner("Services", "<a href='https://www.vagaro.com/polishedbymai/book-now'>Book now</a>"), "/mai": inner("Meet Mai", "<a href='https://www.vagaro.com/polishedbymai/book-now'>Book now</a>")}, maybe=NOT_HOME, more={"www.vagaro.com": {"*": (403, {}, "")}})

site("pharmacy with a refill form", "www.cornerstonerx.com", {
    "/": doc("Cornerstone Pharmacy | Family Drugstore in Lemont, IL",
             "A neighborhood pharmacy in Lemont that knows your name. Refill online, get free delivery in town, and talk to a pharmacist without a wait. Call us.",
             """<header><a href="/">Cornerstone Pharmacy</a><nav><a href="/delivery">Free delivery</a><a href="/pharmacists">Our pharmacists</a><a href="/contact">Contact</a></nav><a href="tel:+16305550131">630-555-0131</a> Fax 630-555-0132</header><h1>Your refill, ready today</h1>
<form action="/refill" method="post"><label for=x>Prescription number</label><input id=x name=rx_number><label for=y>Last name</label><input id=y name=last_name><label for=z>Phone</label><input id=z name=phone type=tel><button>Request refill</button></form>
<p>M-F 9-7, Sat 9-3. Free delivery anywhere in Lemont.</p><p>Owned by pharmacists Dee and Omar Haddad.</p><h2>What patients say</h2><p>&ldquo;They called my doctor for me.&rdquo;</p><a href="https://maps.app.goo.gl/cornerstone">Map</a><a href="https://www.facebook.com/cornerstonerx">Facebook</a>""",
             ld(**{"@type": "Pharmacy", "name": "Cornerstone Pharmacy"})), "/delivery": inner("Free delivery"), "/pharmacists": inner("Our pharmacists"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME)

site("concrete contractor whose number is cut up for looks", "solidgroundconcrete.net", {
    "/": doc("Solid Ground Concrete | Driveways and Patios in Romeoville",
             "Driveways, patios and garage floors poured right in Romeoville and Bolingbrook. Honest prices in writing. Call or send a photo of the job today.",
             """<header><a href="/">Solid Ground</a><nav><a href="/driveways">Driveways</a><a href="/about">About us</a><a href="/contact">Free quote</a></nav><div class="ph"><span class="a">(815)</span><span class="b">&nbsp;555</span><span class="c">&#8209;0144</span></div></header><h1>Concrete that stays flat</h1>
<p>Licensed, bonded and insured. Serving Romeoville and Bolingbrook, Mon-Sat 6am-6pm. We get back to you by the next morning. Five-year crack guarantee.</p><h2>Customer reviews</h2><p>&ldquo;Straight as a ruler.&rdquo;</p><a href="https://maps.app.goo.gl/solid">Map</a><a href="https://www.facebook.com/solidground">Facebook</a>""",
             ld(**{"@type": "GeneralContractor", "name": "Solid Ground"})), "/driveways": inner("Driveways"), "/about": inner("About us"), "/contact": inner("Quote", FORM)}, faults={"2.4"}, says={"2.4": "555-0144"})

site("estate agent with a phone icon and a license number", "www.nadiasellshomes.com", {
    "/": doc("Nadia Okoro Realty | Homes for Sale in Oswego, Illinois",
             "Buy or sell in Oswego with an agent who lives here. See homes for sale, ask what yours is worth, or call Nadia. Straight answers, no pressure ever.",
             """<header><a href="tel:+13315550126" aria-label="Call Nadia"><svg viewBox="0 0 24 24"><path d="M1 1"/></svg></a><a href="/">Nadia Okoro Realty</a><nav><a href="/listings">Homes for sale</a><a href="/about-nadia">About Nadia</a><a href="/contact">Contact</a></nav></header>
<form action="/listings" method="get" role="search"><label for=q>City or ZIP</label><input id=q name=q><button>Search homes</button></form><h1>Home is ten minutes from here</h1><p>Licensed broker, IL license 475.123456. Helping buyers in Oswego, Yorkville and Plano. Weekdays 9 to 6, showings by appointment.</p>
<h2>Kind words from clients</h2><p>&ldquo;She told us not to buy the first one. She was right.&rdquo;</p><a href="https://maps.app.goo.gl/nadia">Map</a><a href="https://www.instagram.com/nadiasells">Instagram</a>""", ld(**{"@type": "RealEstateAgent", "name": "Nadia Okoro"})),
    "/listings": inner("Homes for sale"), "/about-nadia": inner("About Nadia"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME, never={"4.1": "475"})

site("caterer with a closed dialog and a page template", "longtablecatering.com", {
    "/": doc("Long Table Catering | Wedding Catering in Ottawa, Illinois",
             "Wood-fired dinners for 40 to 200 guests around Ottawa and Starved Rock. Tasting nights every month. Tell us your date and we will send a menu.",
             """<header><a href="/">Long Table</a><nav><a href="/menus">Menus</a><a href="/our-crew">Our crew</a><a href="/contact">Check my date</a></nav><a href="tel:+18155550191">(815) 555-0191</a></header><h1>Dinner for everyone you love</h1><template><h1>Template title</h1><p>Call 555-555-5555</p></template>
<dialog><h2>Leaving so soon?</h2><form method="dialog"><button>Close</button></form></dialog><p>Chef Tomas Vrba cooks at every event himself. We cater within 60 miles of Ottawa, Thursday to Sunday, 10am to midnight.</p><h2>From our couples</h2><p>&ldquo;People still talk about the lamb.&rdquo;</p><a href="https://maps.app.goo.gl/long">Map</a><a href="https://www.instagram.com/longtable">Instagram</a>""",
             ld(**{"@type": "FoodEstablishment", "name": "Long Table"})), "/menus": inner("Menus"), "/our-crew": inner("Our crew"), "/contact": inner("Check my date", FORM)}, maybe=NOT_HOME)

site("plumber in Warsaw, English page", "warsawplumber.pl", {
    "/": doc("Warsaw Plumber | English-Speaking Plumber in Mokotow",
             "Leaks, boilers and blocked drains fixed in Warsaw by plumbers who speak English. Fixed prices before we start. Call or write, seven days a week.",
             """<header><a href="/">Warsaw Plumber</a><nav><a href="/prices">Prices</a><a href="/about">About us</a><a href="/contact">Contact</a></nav><span>+48 22 555 01 23</span></header><h1>A plumber who answers in English</h1><p>We work all over Warsaw, 8:00-20:00, seven days a week. Certified gas fitters, fully insured. 24-month warranty on every repair. We reply in minutes.</p>
<h2>Reviews from expats</h2><p>&ldquo;Came the same evening.&rdquo;</p><a href="https://maps.app.goo.gl/waw">Map</a><a href="https://www.facebook.com/warsawplumber">Facebook</a>""", ld(**{"@type": "Plumber", "name": "Warsaw Plumber"}), lang="en"),
    "/prices": inner("Prices"), "/about": inner("About us"), "/contact": inner("Contact", FORM)}, faults={"2.4"}, says={"2.4": r"\+48 22"})

site("dive shop in Cancun that lives on WhatsApp", "bluedoordivers.com", {
    "/": doc("Blue Door Divers | Scuba Diving Trips in Cancun, Mexico",
             "Small-group reef and cenote dives from Cancun with patient instructors. Beginners welcome. Message us on WhatsApp with your dates and we plan it.",
             """<header><a href="/">Blue Door Divers</a><nav><a href="/trips">Trips</a><a href="/crew">Our crew</a><a href="/contact">Contact</a></nav><a href="https://wa.me/529985550142">WhatsApp +52 998 555 0142</a></header><h1>Breathe out. Go down.</h1><p>Boats leave at 8am and 1pm every day from Puerto Juarez, Cancun.</p>
<h2>Divers about us</h2><p>&ldquo;I was scared and they made it easy.&rdquo; 4.9 on Tripadvisor</p><a href="https://maps.app.goo.gl/blue">Map</a><a href="https://www.instagram.com/bluedoor">Instagram</a>""", ld(**{"@type": "TravelAgency", "name": "Blue Door Divers"})),
    "/trips": inner("Trips"), "/crew": inner("Our crew"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME | {"2.4"}, more={"wa.me": {"*": "<p>WhatsApp</p>"}})

# ================================================================ one thing changed on the healthy electrician

# --- addresses
volt("links typed with a space and a line break around the address", ('href="/about"', 'href=" /about\n"'), ('href="/services"', 'href="/services "'))
volt("own links in capitals", ('href="/about"', 'href="HTTPS://VOLTLINEELECTRIC.COM/about"'))
volt("page taken away for good (410)", (FOOT, FOOT + '<a href="/winter-deal">Winter deal</a>'), pages={"/winter-deal": (410, {}, "Gone")}, faults={"6.6"}, says={"6.6": "/winter-deal"})
volt("client area behind a password (401)", (FOOT, FOOT + '<a href="/clients/">Client login</a>'), pages={"/clients/": (401, {"WWW-Authenticate": 'Basic realm="Clients"'}, "Sign in")})
volt("contact page is gone, its form too", pages={"/contact": None}, faults={"4.2", "4.4", "6.6"}, says={"6.6": "/contact", "4.4": "missing page"})
volt("homepage moves to /en/", pages={"/": (302, {"Location": "/en/"}, ""), "/en/": doc(E_TITLE, E_DESC, E_BODY, E_HEAD)})

# --- phones
volt("only a fax number", (E_PHONE, "Fax: (630) 555-0126"), faults={"2.4", "4.1"}, says={"2.4": "No phone number"}, never={"4.1": "0126"})
volt("free number spelled out with eight letters", (E_PHONE, "1-800-VOLTLINE"), faults={"2.4"}, says={"2.4": "VOLT"})

# --- words
volt("same promises, other words", ("Licensed and insured. Serving Wheaton and Winfield. Hours: Mon-Fri 7am-5pm. We reply within one hour. One-year warranty.",
     "State-certified electricians, fully covered. Closed Sundays, open every other day from 8 to 6. Any address in DuPage County. We usually text back in under 10 minutes. If you're not happy, we come back and make it right for free."))
volt("reviews loaded by a review widget", ("<h2>What our customers say</h2><p>On time, tidy, fair.</p>", '<h2>5 stars all around</h2><div src="https://cdn.trustindex.example/loader.js?1" class="ti-widget"></div>'))
volt("Labour Day, licence and guarantee the British way", ("Licensed and insured", "Fully licenced and insured"), ("One-year warranty", "12-month workmanship guarantee"), lang="en-GB")

# --- headings, pictures, forms
volt("main heading is the logo with its name as alt text", ("<h1>Electrician in Wheaton</h1>", '<h1><img src="/van.webp" alt="Voltline Electric, electricians in Wheaton"></h1><h2>Electrician in Wheaton</h2>'))
volt("decorative pictures marked as such, without alt", (FOOT, "".join(f'<img src="/van.webp" {x}>' for x in ('role="presentation"', 'role="none"', 'aria-hidden="true"')) + FOOT))
volt("form with a trap box for robots off to the side", pages={"/contact": inner("Contact", FORM.replace("<button>", '<div style="position:absolute;left:-9999px" aria-hidden="true"><input type="text" name="b_92" tabindex="-1" value=""></div><button>'))},
     home=doc(E_TITLE, E_DESC, E_BODY.replace(FOOT, FORM.replace("<button>", '<div style="position:absolute;left:-9999px" aria-hidden="true"><input type="text" name="b_92" tabindex="-1" value=""></div><button>') + FOOT), E_HEAD))
volt("business details written in RDFa", head="", home=doc(E_TITLE, E_DESC, '<div vocab="https://schema.org/" typeof="Electrician"><span property="name">Voltline Electric</span>' + E_BODY + "</div>"))

# --- Google
volt("header tells Google's robot to stay out", pages={"/": (200, {"X-Robots-Tag": "googlebot: noindex"}, doc(E_TITLE, E_DESC, E_BODY, E_HEAD))}, faults={"3.8"})
volt("robots tag says none", head=E_HEAD + '<meta name="ROBOTS" content="NONE">', faults={"3.8"})
volt("noindex left in a comment", head=E_HEAD + '<!-- <meta name="robots" content="noindex"> -->')
volt("robots.txt that only shuts out AI robots", pages={"/robots.txt": (200, TXT, "User-agent: GPTBot\nUser-agent: CCBot\nUser-agent: ClaudeBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n")})

# --- email and safety
volt("SPF that asks for too many lookups", txt={"voltlineelectric.com": ["v=spf1 " + " ".join(f"include:mail{i}.example" for i in range(12)) + " ~all"]}, faults={"8.5"}, says={"8.5": "12"})
volt("SPF in capitals", txt={"voltlineelectric.com": ["V=SPF1 MX INCLUDE:_SPF.GOOGLE.COM -ALL"]})
volt("a name that sends no email and says so", txt={"voltlineelectric.com": ["v=spf1 -all"], "_dmarc.voltlineelectric.com": ["v=DMARC1; p=reject; sp=reject; adkim=s; aspf=s"]})
volt("HSTS switched off with max-age=0", headers={**GOOD_HEADERS, "Strict-Transport-Security": "max-age=0"}, faults={"8.1"})
volt("safety policy set in the page instead of the header", head=E_HEAD + '<meta http-equiv="Content-Security-Policy" content="default-src \'self\' https:">', headers={k: v for k, v in GOOD_HEADERS.items() if k != "Content-Security-Policy"})
site("shop on a subdomain of a .co.uk name", "shop.harrowcycles.co.uk", {
    "/": doc("Harrow Cycles | Bike Shop and Repairs in Harrow, London",
             "New bikes, second-hand bikes and same-week repairs in Harrow. Free first service with every bike. Pop in, ring the shop or send us a message today.",
             """<header><a href="/">Harrow Cycles</a><nav><a href="/bikes">Bikes</a><a href="/about">About us</a><a href="/contact">Contact</a></nav><a href="tel:+442085550147">020 8555 0147</a></header><h1>Bikes for getting about</h1><p>Open Tuesday to Saturday, 9.30am to 5.30pm. 12 Station Road, Harrow HA1 2AB.</p><p>Priya and Tom opened the shop in 2015.</p>
<h2>Customer reviews</h2><p>&ldquo;Fixed while I had a coffee.&rdquo;</p><a href="https://maps.app.goo.gl/harrow">Map</a><a href="https://www.instagram.com/harrowcycles">Instagram</a>""", ld(**{"@type": "BikeStore", "name": "Harrow Cycles"}), lang="en-GB"),
    "/bikes": inner("Bikes"), "/about": inner("About us"), "/contact": inner("Contact", FORM)}, maybe=NOT_HOME,
    txt={"harrowcycles.co.uk": ["v=spf1 include:_spf.google.com ~all"], "_dmarc.harrowcycles.co.uk": ["v=DMARC1; p=reject"], "shop.harrowcycles.co.uk": None, "_dmarc.shop.harrowcycles.co.uk": None})

# --- there is no website to grade
volt("bare list of files where a homepage should be", home="<!DOCTYPE HTML PUBLIC '-//W3C//DTD HTML 3.2 Final//EN'><html><head><title>Index of /</title></head><body><h1>Index of /</h1><pre><a href='?C=N;O=D'>Name</a> <a href='?C=M;O=A'>Last modified</a><hr><a href='cgi-bin/'>cgi-bin/</a> 2024-02-01 10:11 -<hr></pre></body></html>", says={"refused": "Index of"})
volt("WordPress can't reach its database, status 200", home="<!DOCTYPE html><html><head><title>Database Error</title></head><body><h1>Error establishing a database connection</h1></body></html>", says={"refused": "database"})

OWN = SITES[_FROM:]
del SITES[_FROM:]
