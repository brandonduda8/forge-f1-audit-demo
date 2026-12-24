#!/usr/bin/env python3
"""audit_pipeline.py — Forge F1 one-click audit glue.

Usage: audit_pipeline.py "<business name>" <url> <jobdir>
  1. Runs tools/f1_measure.py (real measurement, subprocess) -> evidence.json
  2. Applies the PINNED SCORING_RUBRIC thresholds to the evidence -> scoring.json
  3. Writes report.md from the SAMPLE_REPORT template (measured values only)
  4. Runs tools/render_pdf.py -> audit.pdf

Nothing here re-implements measurement. All scoring thresholds come from
AUDIT_CHECKLIST.md / SCORING_RUBRIC.md. Checks that cannot be honestly
measured in a no-browser demo environment are excluded from denominators
and listed under "Not measured" — never invented, never estimated. When too few
checks could be answered (for example a page drawn by JavaScript), the total and
the grade are None and "limited" gives the reason.
"""
import json, os, re, sys, subprocess, shutil
from datetime import datetime, timezone
from urllib.parse import urlparse

VENV_PY = os.environ.get("AUDIT_PYBIN",
                         os.path.expanduser("~/workspace/vendor/genesis-tools-venv/bin/python"))
F1 = os.environ.get("F1_DIR",
                    os.path.expanduser("~/workspace/genesis-os/war-room/empire/forge/f1-audit-product"))

# ---- pinned thresholds & fix copy (from AUDIT_CHECKLIST.md v1) ----
# severity: CRITICAL (losing jobs now) / MAJOR (measurable loss) / MINOR (polish)
FIXES = {
 "1.1": ("MAJOR", "Server answers too slowly", "Needs a developer, ~2-4 hours",
         "Turn on page caching with your host or site builder, use a content delivery network (CDN), and check for slow plugins."),
 "1.5": ("MAJOR", "Homepage ships too much weight", "Needs a developer, ~2-4 hours",
         "Compress images, remove unused scripts and stylesheets, and set an explicit performance budget (~2MB max)."),
 "1.6": ("MINOR", "Oversized images", "DIY with image tools, ~1 hour",
         "Resize each picture over 500 KB to the size it is shown at and save it again, compressed (WebP works well)."),
 "1.7": ("MAJOR", "Scripts and style files hold up the page", "Needs a developer, ~1-2 hours",
         "Load scripts that aren't needed for the first view later (defer or async), and merge or drop style files the homepage doesn't use."),
 "2.1": ("CRITICAL", "Not set up for phones", "Needs a developer or a site setting, ~30 minutes",
         "Add the standard mobile setting to the page head (viewport: width=device-width, initial-scale=1) so phones show a phone-sized page."),
 "2.4": ("MAJOR", "No tap-to-call link", "DIY, ~15 minutes",
         "Turn the phone number into a tap-to-call link (tel:) so a caller reaches you in one tap."),
 "3.1": ("MINOR", "Page title could work harder", "DIY, ~5 minutes",
         "Rewrite the title to about 30-60 characters: what you do, where, and your name."),
 "3.2": ("MINOR", "Search description missing or off-length", "DIY, ~10 minutes",
         "Write a description of about 120-155 characters that says what you do, where, and what to do next."),
 "3.3": ("MAJOR", "No main heading (H1)", "DIY, ~15 minutes",
         "Give the page one main heading (H1) that says what you do and where."),
 "3.4": ("MINOR", "No business data for Google", "Needs a developer or a plugin, ~1 hour",
         "Add LocalBusiness data (schema.org) to the homepage: name, address, phone and hours."),
 "3.5-linked": ("MINOR", "Google Business Profile not linked", "DIY, ~10 minutes",
         "Link your Google Business Profile or Google Maps listing from the homepage (footer or contact section)."),
 "3.7": ("MAJOR", "Site not served over HTTPS", "Needs a developer or your host, ~1 hour",
         "Turn on HTTPS (most hosts include a free certificate) and send every http:// address on to https://."),
 "3.8": ("MINOR", "No sitemap found", "DIY in most site builders, ~30 minutes",
         "Turn on the sitemap in your site builder or SEO plugin, then submit it in Google Search Console."),
 "4.1": ("CRITICAL", "Phone number not visible at the top", "DIY, ~15 minutes",
         "Put the phone number at the top of the homepage so people see it without scrolling."),
 "4.2": ("CRITICAL", "No contact form found", "DIY in most page builders, ~1 hour",
         "Add a short contact form (name, phone or email, and a message) to the homepage or your contact page."),
 "4.3": ("MAJOR", "Pages without a clear next step", "DIY, ~1 hour",
         "Give every main page a clear next step: a button to contact you, book, order or visit, or your phone number as a link."),
 "4.4": ("MAJOR", "No clear way to get in touch", "DIY or needs a developer, ~1 hour",
         "Add a contact link to the homepage that leads to a page with your phone number, email address or a form."),
 "4.5": ("MINOR", "No response-time promise stated", "DIY, ~10 minutes",
         "Add one line near the phone number saying how fast you answer or come out (only promise what you can keep)."),
 "4.6": ("MINOR", "Hours or service area not stated", "DIY, ~15 minutes",
         "Publish your opening hours, and where you are or which area you serve."),
 "5.2": ("MINOR", "No customer reviews found", "DIY, ~30 minutes",
         "Add a few real customer reviews to the homepage, or link to your Google reviews."),
 "6.1": ("MINOR", "Nothing about who runs the business", "DIY, ~30 minutes",
         "Add a short about section with a real name and a real photo."),
 "6.2": ("MAJOR", "License or insurance not stated", "DIY, ~10 minutes",
         "Say that you are insured, and give your license number if your trade has one, in the footer or on the about page (only what is true)."),
 "6.3": ("MINOR", "Stock photos in use", "DIY, ~1 hour",
         "Replace stock photos with real photos of your people, your place and your work."),
 "6.4": ("MINOR", "No social pages linked", "DIY, ~15 minutes",
         "If you keep a Facebook, Instagram or other page up to date, link it from the homepage."),
 "6.5": ("MINOR", "No guarantee/warranty stated", "DIY, ~10 minutes",
         "State the guarantee or warranty explicitly (only what is true)."),
 "6.6": ("MAJOR", "Broken links or missing files", "DIY or needs a developer, ~1 hour",
         "Fix or remove every link that leads nowhere, and put back any missing picture or file."),
 # 7.x accessibility (basic WCAG checks on the homepage HTML)
 "7.1": ("MAJOR", "Images missing alt text", "DIY in most site builders, ~30 minutes",
         "Give every meaningful image a short alt description in the image settings; mark purely decorative images with an empty alt."),
 "7.2": ("MAJOR", "Form fields without labels", "DIY or needs a developer, ~30 minutes",
         "Give every form field a visible label tied to it (most form builders have a label setting); placeholder text alone is not a label."),
 "7.3": ("MINOR", "Headings skip levels", "DIY, ~20 minutes",
         "Use headings in order (H1, then H2, then H3) so no level is skipped; change the heading level, not just the font size."),
 "7.4": ("MINOR", "Page language not declared", "Needs a developer or a site setting, ~5 minutes",
         "Set the site language (for example lang=\"en\" on the html tag; most builders have a language setting)."),
 "7.5": ("MAJOR", "Low-contrast text", "DIY, ~30 minutes",
         "Darken the text or lighten the background until the contrast ratio is at least 4.5 to 1 (3 to 1 for large headings)."),
 # 8.x security and email trust
 "8.1": ("MINOR", "Browsers aren't told to always use HTTPS", "Needs a developer or your host, ~15 minutes",
         "Send a Strict-Transport-Security header (max-age of at least 6 months) so browsers always use HTTPS."),
 "8.2": ("MINOR", "Missing security headers", "Needs a developer or your host, ~30 minutes",
         "Add the missing headers listed above (most hosts and CDNs have a setting or plugin for them); test the site after adding a Content-Security-Policy."),
 "8.3": ("MAJOR", "Certificate is close to expiring and hasn't renewed", "Needs your host, ~15 minutes",
         "Check that automatic renewal is working with your host and renew the certificate now if it isn't."),
 "8.4": ("CRITICAL", "Private files may be public", "Needs a developer today, ~30 minutes",
         "Open the addresses listed above in a browser to confirm. If the file opens, block web access to it (or delete it from the web server), then change any passwords or keys it holds."),
 "8.5": ("MAJOR", "No SPF email record", "DIY at your domain registrar, ~15 minutes",
         "Add an SPF TXT record listing the services that send your email (your email provider gives the exact text); end it with ~all or -all."),
 "8.6": ("MAJOR", "No DMARC email record", "DIY at your domain registrar, ~15 minutes",
         "Add a TXT record at _dmarc with at least v=DMARC1; p=none and a reporting address, then move to p=quarantine once mail checks out."),
 "8.7": ("MINOR", "DKIM signing not found", "DIY with your email provider, ~15 minutes",
         "Turn on DKIM signing in your email provider and publish the record it gives you."),
}

# the text for one score of a check, where half marks are a different (and smaller) problem
FIX_AT = {
 ("1.1", 0.5): ("MINOR", "Server answers a little slowly", "Needs a developer or your host, ~1-2 hours",
         "Turn on page caching with your host or site builder, then time the site again."),
 ("1.5", 0.5): ("MINOR", "Homepage is on the heavy side", "DIY with image tools, ~1-2 hours",
         "Compress the largest pictures first; aim for about 2 MB in all."),
 ("3.1", 0): ("MAJOR", "Homepage has no title", "DIY, ~5 minutes",
         "Give the homepage a title of about 30-60 characters: what you do, where, and your name."),
 ("3.3", 0.5): ("MINOR", "More than one main heading (H1)", "DIY, ~15 minutes",
         "Keep one main heading that says what you do, and turn the others into second-level headings (H2)."),
 ("3.4", 0.5): ("MINOR", "Business data for Google is incomplete", "Needs a developer, ~1 hour",
         "Add your business type (for example Plumber, Bakery or Dentist), address, phone and hours to the data already in the page."),
 ("7.3", 0): ("MINOR", "No headings on the homepage", "DIY, ~20 minutes",
         "Mark the page's main title as H1 and each section title as H2, using the heading setting rather than bold text."),
 ("8.3", 0): ("CRITICAL", "Certificate expires within 7 days and hasn't renewed", "Needs your host, today",
         "Renew the certificate now and turn on automatic renewal with your host; once it lapses, browsers block the site."),
 ("8.5", 0.5): ("MAJOR", "SPF email record is too loose or broken", "DIY at your domain registrar, ~15 minutes",
         "Keep exactly one SPF record, list only the services that send your email, and end it with ~all or -all (never +all)."),
 ("8.6", 0.5): ("MINOR", "DMARC is set to monitor only", "DIY at your domain registrar, ~10 minutes",
         "Once your reports show your real mail passing, change p=none to p=quarantine so look-alike mail gets filtered."),
}

CATEGORIES = [
    ("Speed", 25, ["1.1", "1.5", "1.6", "1.7"]),
    ("Mobile", 20, ["2.1", "2.4"]),
    ("SEO basics", 20, ["3.1", "3.2", "3.3", "3.4", "3.5-linked", "3.7", "3.8"]),
    ("Contact path", 15, ["4.1", "4.2", "4.3", "4.4", "4.5", "4.6"]),
    ("Reviews", 10, ["5.2"]),
    ("Trust signals", 10, ["6.1", "6.2", "6.3", "6.4", "6.5", "6.6"]),
]

# Shown with their own score next to the grade. Not part of the 0-100 grade, so
# grades stay comparable with earlier checkups.
SECTIONS = [
    ("Accessibility", ["7.1", "7.2", "7.3", "7.4", "7.5"]),
    ("Security and email trust", ["8.1", "8.2", "8.3", "8.4", "8.5", "8.6", "8.7"]),
]
SECTION_LINES = {
    "Accessibility": "Can people using screen readers, keyboards or weaker eyesight use the site?",
    "Security and email trust": "Is the site locked down, and can others send email pretending to be you?",
}
SECTION_IDS = {cid for _n, ids in SECTIONS for cid in ids}

NOT_MEASURED = [
    ("1.2", "Largest Contentful Paint (LCP)", "needs a browser render (pinned: Lighthouse CLI)"),
    ("1.3", "Cumulative Layout Shift (CLS)", "needs a browser render (pinned: Lighthouse CLI)"),
    ("1.4", "Total Blocking Time (TBT)", "needs a browser render (pinned: Lighthouse CLI)"),
    ("2.2", "Tap-target sizing on mobile", "needs Playwright mobile emulation (pinned)"),
    ("2.3", "Text readable without zoom", "needs Playwright mobile emulation (pinned)"),
    ("2.5", "Mobile menu usability", "needs Playwright mobile emulation (pinned)"),
    ("2.6", "Form usability on mobile render", "needs Playwright mobile emulation (pinned)"),
    ("3.5b", "Google Business Profile listing exists (rating/count)", "needs Google Business Profile data; only the link to it is checked here"),
    ("3.6", "NAP consistency across directories", "needs pairwise source comparison (BBB/Yelp/site); not automated in demo mode"),
    ("5.1", "Google review count and rating", "needs Google Business Profile data, which this check does not read"),
    ("5.3", "Review recency (90 days)", "not verifiable from public snippets"),
    ("5.4", "Owner responds to reviews", "not verifiable from public snippets"),
]

# schema.org LocalBusiness and its common subtypes (finding 1: trades, restaurants,
# salons and dentists use these specific types, and they ARE LocalBusiness).
LOCAL_BUSINESS_TYPES = {t.lower() for t in """
LocalBusiness AnimalShelter ArchiveOrganization AutomotiveBusiness AutoBodyShop AutoDealer
AutoPartsStore AutoRental AutoRepair AutoWash GasStation MotorcycleDealer MotorcycleRepair
ChildCare Dentist DryCleaningOrLaundry EmergencyService FireStation Hospital PoliceStation
EmploymentAgency EntertainmentBusiness AmusementPark ArtGallery Casino ComedyClub MovieTheater
NightClub FinancialService AccountingService AutomatedTeller BankOrCreditUnion InsuranceAgency
FoodEstablishment Bakery BarOrPub Brewery CafeOrCoffeeShop Distillery FastFoodRestaurant
IceCreamShop Restaurant Winery GovernmentOffice PostOffice HealthAndBeautyBusiness BeautySalon
DaySpa HairSalon HealthClub NailSalon TattooParlor HomeAndConstructionBusiness Electrician
GeneralContractor HVACBusiness HousePainter Locksmith MovingCompany Plumber RoofingContractor
InternetCafe LegalService Attorney Notary Library LodgingBusiness BedAndBreakfast Campground
Hostel Hotel Motel Resort MedicalBusiness CommunityHealth Dermatology DietNutrition Gynecologic
MedicalClinic Optician Optometric Pediatric Physician Physiotherapy PlasticSurgery Podiatric
PrimaryCare Psychiatric PublicHealth ProfessionalService RadioStation RealEstateAgent
RecyclingCenter SelfStorage ShoppingCenter SportsActivityLocation BowlingAlley ExerciseGym
GolfCourse PublicSwimmingPool SkiResort SportsClub StadiumOrArena TennisComplex Store
BikeStore BookStore ClothingStore ComputerStore ConvenienceStore DepartmentStore
ElectronicsStore Florist FurnitureStore GardenStore GroceryStore HardwareStore HobbyShop
HomeGoodsStore JewelryStore LiquorStore MensClothingStore MobilePhoneStore MovieRentalStore
MusicStore OfficeEquipmentStore OutletStore PawnShop PetStore ShoeStore SportingGoodsStore
TireShop ToyStore WholesaleStore TelevisionStation TouristInformationCenter TravelAgency
VeterinaryCare Pharmacy MedicalOrganization PlaceOfWorship Church School Preschool Museum EventVenue
OnlineStore OnlineBusiness PetGroomer HousekeepingService MedicalSpa CateringBusiness
""".split()}


def is_local_business_type(t):
    """True when a JSON-LD @type (str, or "A/B" joined list) is LocalBusiness or a subtype."""
    parts = [x.strip().rsplit("/", 1)[-1].rsplit(":", 1)[-1] for x in str(t).split("/")]
    return any(x.lower() in LOCAL_BUSINESS_TYPES for x in parts if x)


def fix_for(cid, sc):
    """(severity, title, effort, fix) for a failed check, from its number and score alone."""
    if (cid, sc) in FIX_AT:
        return FIX_AT[(cid, sc)]
    return FIXES[cid]


def advice(cid, d):
    """(severity, title, effort, fix, why it matters) for one failed check of a scored report: the
    standard text, with whatever score() learned about this site and its kind of business put first."""
    sev, title, effort, fix = fix_for(cid, d["score"])
    return (d.get("severity", sev), d.get("title", title), d.get("effort", effort), d.get("fix", fix),
            d.get("impact", IMPACT.get(cid, "This check is below the audit bar.")))


# ---------------------------------------------------------------- what each kind of business needs

KIND_NAMES = {"home": "a home or trade service", "restaurant": "a food business", "shop": "a shop", "salon": "a salon or spa",
              "health": "a health practice", "professional": "a professional service", "other": "this kind of business"}
# checks that only make sense for some trades. For any other business a "no" is not a fault: the
# check is left out of the grade, and a "yes" still counts for the site.
NEEDED_BY = {"4.5": {"home"}, "6.2": {"home"}, "6.5": {"home"}}
FORM_NEEDED = {"home", "professional", "health", "unknown", "other"}
HOURS_AND_PLACE = {"home", "restaurant", "shop", "salon", "health"}

FORM_FIX = {
    "home": "Add a short quote form to the homepage (name, phone or email, and what the job is).",
    "professional": "Add a short contact form (name, phone or email, and what they need help with).",
    "health": "Add an appointment request form, or link your online booking page.",
}
FORM_FIX_ANY = "Add a short contact form (name, phone or email, and a message) to the homepage or your contact page."
MIN_GRADED = 10          # graded checks that must have an answer before a grade means anything
R_TOO_LITTLE = "too few of the checks could be answered for this website to give it a fair grade"


def _mb(n):
    return f"{n/1024/1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, round(n/1024))} KB"


def _s(n, one, many=None):
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _short(u, n=70):
    try:
        p = urlparse(str(u))
        s = (p.path or "/") + (f"?{p.query}" if p.query else "") if p.netloc else str(u)
    except ValueError:                               # an address no browser could open either
        s = str(u)
    return s if len(s) <= n else s[:n - 3] + "..."


def _where(f):
    return f.get("where") or "on the pages we read"


# Each function gets (value, facts, kind, evidence) and returns (score or None, what was seen[, overrides]).

def _s_ttfb(v, f, kind, ev):
    how = "timed once" if f.get("tries", 1) == 1 else f"the fastest of {f['tries']} tries"
    return (1 if v < 600 else (0 if v >= 1500 else 0.5),
            f"the server started answering after {v/1000:.2f} seconds ({how}, from one server of ours; "
            "visitors in other places can see a different time)")


def _s_weight(v, f, kind, ev):
    total, late, unknown = v["est_total_bytes"], f.get("late_bytes", 0), f.get("unknown", 0) + f.get("late_unknown", 0)
    n = v["n_resources"]
    said = (f"the homepage downloads {'at least ' if f.get('unknown') else ''}{_mb(total)} before anyone scrolls "
            f"({_mb(v['html_bytes'])} of page code; it uses {_s(n, 'file')} in all; fonts and background pictures aren't counted)")
    if late or f.get("late_unknown"):
        said += f"; {'at least ' if f.get('late_unknown') else ''}{_mb(late)} more loads while scrolling"
    if f.get("unknown") or f.get("late_unknown"):
        said += f"; the size of {_s(unknown, 'file')} could not be checked" + (f" ({f['why']})" if f.get("why") else "")
    if total >= 4 * 1024 * 1024:
        return 0, said
    if total >= 2 * 1024 * 1024 or total + late >= 8 * 1024 * 1024:
        return 0.5, said
    return (None if unknown else 1), said


def _s_images(v, f, kind, ev):
    big, n, unknown = v.get("images_over_500k") or [], v.get("n_images", 0), f.get("unknown", 0)
    if n == 0:
        return None, "no pictures that could be weighed were found on the homepage"
    if big:
        top = max(big, key=lambda i: i.get("bytes") or 0)
        extra = {"severity": "MAJOR"} if sum(i.get("bytes") or 0 for i in big) >= 3 * 1024 * 1024 else {}
        size = f", the largest {'at least ' if top.get('bytes') == 1024 * 1024 else ''}{_mb(top['bytes'])}" if top.get("bytes") else ""
        return 0, f"{len(big)} of {_s(n, 'picture')} on the homepage {'is' if len(big) == 1 else 'are'} over 500 KB{size}: {_short(top.get('url'))}", extra
    if unknown:
        return None, (f"none of the pictures we could check is over 500 KB, but the size of {unknown} of {n} could not be checked"
                      + (f" ({f['why']})" if f.get("why") else ""))
    return 1, f"none of the {n} pictures on the homepage is over 500 KB" if n > 1 else "the one picture on the homepage is under 500 KB"


def _s_blocking(v, f, kind, ev):
    js, css = v["sync_scripts"], v["blocking_stylesheets"]
    said = f"{_s(js, 'script')} and {_s(css, 'style file')} must arrive before the homepage can show anything"
    if js <= 1 and css <= 6:
        return 1, said + " (a normal number)"
    return (0, said) if js >= 4 or css >= 16 else (0.5, said, {"severity": "MINOR"})


def _s_viewport(v, f, kind, ev):
    if v:
        return 1, "the page tells phones to use their own screen width"
    return 0, f.get("note") or "the page has no mobile setting (viewport tag)"


def _s_tel(v, f, kind, ev):
    if v:
        return 1, f"{_s(len(v), 'tap-to-call link')} on the homepage"
    if f.get("phones"):
        return 0, f"the homepage shows {f['phones'][0]}, but tapping it doesn't start a call" + \
            (" (the call link has no number in it)" if f.get("dead") else "")
    if f.get("dead"):
        return 0, "the homepage has a call link with no number in it"
    return 0, "no phone number or tap-to-call link was found in the homepage's text", \
        {"severity": "MINOR", "fix": "If you take calls, put your phone number on the homepage as a tap-to-call link."}


def _s_title(v, f, kind, ev):
    t, n = v["title"], v["len"]
    if not n:
        return 0, "the homepage has no title"
    if f.get("generic") or t.strip().lower() in ("home", "home page", "homepage", "welcome", "untitled"):
        return 0.5, f'the title is "{t[:70]}", which doesn\'t say who you are or what you do'
    if n < 20:
        return 0.5, f'the title "{t[:70]}" is only {n} characters; there is room to say what you do and where'
    if n > 65:
        return 0.5, f'the title "{t[:70]}..." is {n} characters; Google usually cuts it off after about 60'
    return 1, f'the title is "{t[:70]}" ({n} characters)'


def _s_description(v, f, kind, ev):
    n = v["len"]
    if not n:
        return 0, "the homepage has no description for search results"
    if n < 50:
        return 0.5, f"the description for search results is only {n} characters; there is room for about 150"
    if n > 160:
        return 0.5, f"the description for search results is {n} characters; Google may cut it off after about 155"
    return 1, f"the description for search results is {n} characters"


def _s_h1(v, f, kind, ev):
    n = v["h1_count"]
    if n == 1:
        return 1, "the homepage has one main heading (H1)"
    if not n:
        return 0, "the homepage has no main heading (H1)"
    names = ", ".join(f'"{h[:40]}"' for h in (v.get("h1s") or [])[:2])
    return 0.5, f"the homepage has {n} different main headings (H1)" + (f", e.g. {names}" if names else "")


def _s_schema(v, f, kind, ev):
    types = v or []
    local = [t for t in types if is_local_business_type(t)]
    if local:
        return 1, f"the page's code describes the business to Google as: {', '.join(local[:3])}"
    if types:
        return 0.5, f"the page's code has data for Google ({', '.join(types[:4])}), but nothing that says it is a local business"
    if f.get("unreadable"):
        return 0, "the page's code has data for Google, but a typing mistake in it makes it unreadable"
    return 0, "no business data for Google was found in the page's code"


def _s_maps(v, f, kind, ev):
    return (1, "the homepage links to Google Maps or your Google profile" if f.get("how") != "map" else "the homepage shows a Google map") if v \
        else (0, "no link to Google Maps or a Google Business Profile was found on the homepage")


def _s_https(v, f, kind, ev):
    err = ev.get("https_error")
    if v.get("https"):
        if v.get("cert") and v["cert"].get("valid"):
            return 1, "the site opens over HTTPS and its certificate is valid"
        return None, "the site opens over HTTPS; the separate look at its certificate did not finish"
    cert = {"expired": "the security certificate has expired, so browsers show visitors of the https:// address a warning",
            "wrong name": "the security certificate is for another address, so browsers show visitors of the https:// address a warning",
            "unverified": "the security certificate could not be verified, so some browsers may show visitors of the https:// address a warning"}
    if err in cert:
        return 0, cert[err], {"severity": "MAJOR" if err == "unverified" else "CRITICAL", "title": "Security certificate is not valid", "effort": "Needs your host, today",
                              "fix": "Ask your host to renew or reinstall the certificate for this exact address, with and without www."}
    if f.get("https_works"):
        return 0.5, "the http:// address opens without switching to the secure https:// address, which does work", \
            {"severity": "MINOR", "title": "Old http:// address isn't sent on to https://", "effort": "Needs your host, ~15 minutes",
             "fix": "Turn on \"force HTTPS\" with your host so every http:// address is sent on to https://."}
    if err or f.get("https_works") is False:
        return 0, "the site opened only over http://; the secure https:// address did not work"
    return 0, "the site opened over http:// and did not switch to a secure https:// address"


def _s_found(v, f, kind, ev):
    """3.8: may search engines come in, and do they get a sitemap?"""
    if f.get("blocked"):
        by = "robots.txt tells Google to stay out of the homepage" if "robots.txt" in f["blocked"] else \
            "the homepage carries a \"noindex\" setting, which tells Google not to list it"
        return 0, by, {"severity": "CRITICAL", "title": "Search engines are told to stay away", "effort": "DIY or needs a developer, ~15 minutes",
                       "impact": "While this is on, people searching Google may not find your website at all.",
                       "fix": "If the site is meant to be found, turn this off (in many site builders it is a \"hide from search engines\" "
                              "setting; otherwise edit robots.txt or remove the noindex tag)."}
    r, s, named = v["robots"], v["sitemap_xml"], f.get("named") or []
    if f.get("found") or s == 200:
        return 1, "a sitemap was found" + (f" at {_short(f['found'])}" if f.get("found") else "") + \
            ("" if r == 200 else "; there is no robots.txt, which is fine")
    if named:
        return 1, f"robots.txt names a sitemap at {_short(named[0])} (not opened in this check)"
    if f.get("skipped"):
        return None, "your robots.txt asks robots to stay out of the usual sitemap address"
    if s is None or (isinstance(s, int) and s not in (404, 410) and s >= 400):
        return None, "the usual sitemap address could not be opened in this run"
    if r is None or (isinstance(r, int) and r not in (404, 410) and r >= 400):
        return None, "no sitemap at the usual address, and robots.txt, which may name another one, could not be read"
    return 0.5, "no sitemap was found at the usual addresses" + ("" if r == 200 else ", and there is no robots.txt to point to one")


def _s_phone_top(v, f, kind, ev):
    if v["phone_in_header_or_hero"]:
        return 1, "a phone number or call link is at the top of the homepage" + (f" ({v['sample'][0]})" if v.get("sample") else "")
    if f.get("elsewhere"):
        return 0.5, "the homepage has a phone number" + (f" ({v['sample'][0]})" if v.get("sample") else "") + ", but not at the top of the page", \
            {"title": "Phone number isn't at the top of the page", "severity": "MAJOR" if kind == "home" else "MINOR"}
    if f.get("other_ways"):
        return 0, "no phone number was found in the homepage's text (one inside a picture can't be read)", \
            {"title": "No phone number found on the homepage", "severity": "MAJOR" if kind in ("home", "health") else "MINOR",
             "fix": "If you take calls, put your phone number at the top of the homepage, as text rather than inside a picture."}
    return 0, "no phone number was found in the homepage's text (one inside a picture can't be read)", \
        {"title": "No phone number found on the homepage"} if f else {}


def _s_form(v, f, kind, ev):
    if not f:                                        # evidence without the newer facts
        if not v["n_forms"]:
            return 0, "no form was found on the homepage"
        best = max(sum(1 for x in fm["fields"] if x and re.search(r"(name|phone|tel|message)", str(x), re.I)) for fm in v["forms"])
        return (1 if best >= 3 else 0.5), f"{_s(v['n_forms'], 'form')} on the homepage; the best one asks for {best} of name, phone and message"
    if "contact" in f["kinds"]:
        return 1, "the homepage has a form people can fill in to reach you (we never send forms)"
    if f.get("service"):
        return 1, f"a form or booking tool from {f['service']} is built into the homepage (we can't see inside it)"
    if f.get("booking"):
        return 1, f"the homepage links to your page on {f['booking']}"
    if f.get("elsewhere"):
        return 1, f"there is a form on {_short(f['elsewhere'])}, one click from the homepage"
    c = f.get("contact") or {}
    only = {"signup": "a sign-up box that only takes an email address", "search": "a search box", "login": "a login box",
            "empty": "an empty form with no boxes to fill in", "shop": "shop buttons", "other": "a form that doesn't ask how to reach the visitor"}
    seen = [only[k] for k in dict.fromkeys(f["kinds"]) if k in only]
    seen = f" (only {seen[0]})" if seen else ""
    if f.get("frame"):
        return None, "no form in the page's own code, but the homepage shows a frame from another site that may hold one, and we can't look inside it"
    if kind not in FORM_NEEDED:
        return None, f"no contact form was found, which is normal for {KIND_NAMES.get(kind, 'this kind of business')}, so it isn't counted"
    if c.get("state") == "unread":
        return None, "no form on the homepage; your contact page may have one, but this check didn't open it"
    if c.get("state") == "unsure" or c.get("limited") or c.get("frame"):
        why = c.get("why") or (c.get("limited") or {}).get("reason") or "it shows a frame from another site"
        return None, f"no form on the homepage, and your contact page could not be checked: {why}"
    if c.get("state") == "outside":
        return None, "no form on the homepage; your contact link goes to another website, which was not opened"
    where = "on the homepage or your contact page" if c.get("state") == "ok" else "on the homepage"
    reach = f.get("phone") or f.get("mail")
    extra = {"severity": ("MAJOR" if kind in ("home", "professional") else "MINOR") if reach else "CRITICAL",
             "fix": FORM_FIX.get(kind, FORM_FIX_ANY)}
    return 0, f"no form that people can use to reach you was found {where}{seen}", extra


def _s_cta(v, f, kind, ev):
    pages, good = v["pages_checked"], v["pages_with_cta"]
    if not pages:
        return None, "the homepage links to no other pages to check"
    n = f.get("judged", len(pages))
    if not n:
        return None, "none of the pages your homepage links to could be read in this run"
    ratio = len(good) / n
    bad = [p for p in pages if p not in good]
    which = f"{len(good)} of the {n} pages we read" if n > 1 else "the one page we read"
    has = ("has" if good else "doesn't have") if n == 1 else "has" if len(good) == 1 else "have"
    said = f"{which} {has} a clear next step (a button, form, or phone or email link)"
    if ratio >= 0.8:
        return 1, said
    if n == len(pages) and bad:
        said += f"; {_short(bad[0], 50)} doesn't"
    return (0.5, said, {"severity": "MINOR"}) if ratio > 0 else (0, said)


def _s_path(v, f, kind, ev):
    c = f.get("contact") or {}
    if not f:
        if not v["contact_links"]:
            return 0, "no contact or quote link was found on the homepage"
        return (1, f"your contact link leads to {_short(v['contact_links'][0])}, which has a form or call link") if v["form_or_tel_on_target"] \
            else (0, f"{_short(v['contact_links'][0])} has no form or call link that we could find")
    if c.get("state") == "gone":
        return 0, f"your contact link leads to {_short(c['target'])}, which is missing (page not found)", \
            {"title": "Contact link leads to a missing page", "fix": "Point the contact link at your real contact page, or put that page back."}
    if c.get("ok"):
        return 1, f"your contact link leads to {_short(c['target'])}, where people can reach you"
    if c.get("state") == "service":
        return 1, f"the homepage links to your page on {c['service']}"
    ways = [w for w, k in (("a form", "home_form"), ("a call link", "home_tel"), ("an email address", "home_mail"),
                                 ("a phone number", "home_phone")) if f.get(k)][:2]
    if ways:
        return 1, f"people can reach you straight from the homepage ({' and '.join(ways)})"
    if c.get("state") == "unsure":
        return None, f"your contact page {_short(c['target'])} could not be checked: {c.get('why')}"
    if c.get("state") == "outside":
        return None, "your contact link goes to another website, which was not opened"
    if c.get("limited") or c.get("frame"):
        return None, f"your contact page could not be checked: {(c.get('limited') or {}).get('reason') or 'it shows a frame from another site'}"
    if c.get("state") == "ok":
        return 0, f"{_short(c['target'])} has no form, phone number or email address that we could find", \
            {"title": "Contact page gives no way to reach you"}
    return 0, "no contact link, form, phone number or email address was found on the homepage", {"title": "No clear way to get in touch from the homepage"}


def _s_response(v, f, kind, ev):
    return (1, "the site says how fast you answer or come out") if v else (0, f"nothing about how fast you answer was found {_where(f)}")


def _s_hours(v, f, kind, ev):
    h, a, addr = v["hours_stated"], v["service_area_stated"], f.get("address", False)
    if kind is None:
        place, what = a, "service area"
    elif kind == "home":
        place, what = a, "service area"
    else:
        place, what = a or addr, "address"
    said = f"opening hours: {'found' if h else 'not found'}; {what}: {'found' if place else 'not found'} ({_where(f)})"
    if not h and f.get("hours_link") and (place or kind not in HOURS_AND_PLACE):
        return None, "the homepage links to a page about your hours, which this check could not confirm"
    if kind is not None and kind not in HOURS_AND_PLACE:
        return (1, said) if h or place else (0.5, said, {"title": "Hours or location not stated",
                                                        "fix": "Say when you can be reached and where you are or which area you cover."})
    if h and place:
        return 1, said
    fix = {"home": "Publish your opening hours and the towns you serve on the site."}.get(kind, "Publish your opening hours and your address on the site.") \
        if kind else None
    extra = {"fix": fix, "title": "Hours not stated" if place else f"{what.capitalize()} not stated" if h else f"Hours and {what} not stated"} if kind else {}
    if kind and kind != "home":
        extra["impact"] = "Visitors want to know when you're open and where to find you before they set out."
    return (0.5 if h or place else 0), said + "; hours inside a picture can't be read" * (not h), extra


def _s_reviews(v, f, kind, ev):
    return (1, "the site shows or links to customer reviews") if v else (0, f"no customer reviews or testimonials were found {_where(f)}")


def _s_about(v, f, kind, ev):
    return (1, "the site says who is behind the business") if v else (0, f"nothing about who runs the business was found {_where(f)}")


def _s_license(v, f, kind, ev):
    if v:
        return 1, "the site mentions a license, insurance or bonding"
    if f.get("denied"):
        return 0, f"the only mention of a license or insurance {_where(f)} says you don't have one", \
            {"title": "The site says you aren't licensed or insured"}
    return 0, f"no mention of a license or insurance was found {_where(f)}"


def _s_stock(v, f, kind, ev):
    stock = v.get("known_stock_urls") or []
    if stock:
        return 0, f"{_s(len(stock), 'picture')} on the homepage {'comes' if len(stock) == 1 else 'come'} from a stock-photo library, going by the file name or address: {_short(stock[0])}"
    if not v["n_images"]:
        return None, "the homepage's code has no pictures to check"
    return None, "nothing marks the pictures as stock photos, but a page's code can't prove that photos are your own"


def _s_social(v, f, kind, ev):
    return (1, f"the homepage links to: {', '.join(v.keys())}") if v else (0, "no links to social pages were found on the homepage")


def _s_guarantee(v, f, kind, ev):
    return (1, "the site mentions a guarantee or warranty") if v else (0, f"no guarantee or warranty was found {_where(f)}")


def _s_links(v, f, kind, ev):
    broken = v["broken"]
    lost = [b for b in broken if b.get("kind")]
    dead = [b for b in broken if not b.get("kind")]
    total, picked, outside = f.get("total", v["checked"]), f.get("picked", v["checked"]), f.get("outside_opened", 0)
    did = f"we opened {_s(v['checked'], 'link')}"
    if f:
        did = (f"we opened {'all ' if total == v['checked'] > 1 else str(v['checked']) + ' of ' if total != v['checked'] else ''}"
               f"{'the ' if total != v['checked'] else ''}{_s(total, 'link')} to your own pages on the homepage") if total else \
            "the homepage has no links to other pages of your own"
    if outside:
        did += f" and {outside} to other websites"
    if f.get("left_alone"):
        did += f" (links that fill a cart or log out, {f['left_alone']} here, are left alone)"
    unsure = f.get("unsure") or []
    if broken:
        bits = []
        if dead:
            b = dead[0]
            words = {404: "page not found", 410: "page removed"}.get(b["status"], b["status"])
            bits.append(f"{_s(len(dead), 'link')} {'leads' if len(dead) == 1 else 'lead'} nowhere, e.g. {_short(b['url'])} ({words})")
        if lost:
            bits.append(f"{_s(len(lost), 'file')} the page uses {'is' if len(lost) == 1 else 'are'} missing, e.g. {_short(lost[0]['url'])}")
        site = (ev.get("final_url") or "").split("/")[2:3]
        own = lost or any(site == str(b["url"]).split("/")[2:3] for b in dead) or not f
        return 0, f"{did}; {' and '.join(bits)}", ({} if own else {"severity": "MINOR"})
    if f and not v["checked"] and not outside:
        return None, "no links could be checked" + (f": {unsure[0]['why']}" if unsure else " on the homepage")
    down = [u for u in unsure if u["down"]]
    if down:
        return None, (f"{did} and found none broken, but {_s(len(down), 'other link')} did not answer properly when we tried, "
                      f"e.g. {_short(down[0]['url'])} ({down[0]['why']}); open {'it' if len(down) == 1 else 'them'} yourself to be sure")
    # a page that asks for a login is there; one we never got to ask about may not be
    unasked = [u for u in unsure if not u.get("there")]
    if unasked and len(unasked) > 0.2 * (picked + f.get("outside", 0)):
        return None, f"{did} and found none broken, but {len(unasked)} could not be checked ({unasked[0]['why']})"
    return 1, f"{did}; none is broken" + (f" ({len(unsure)} could not be checked: {unsure[0]['why']})" if unsure else "")


SCORERS = {"1.1": _s_ttfb, "1.5": _s_weight, "1.6": _s_images, "1.7": _s_blocking, "2.1": _s_viewport, "2.4": _s_tel, "3.1": _s_title,
           "3.2": _s_description, "3.3": _s_h1, "3.4": _s_schema, "3.5-linked": _s_maps, "3.7": _s_https, "3.8": _s_found,
           "4.1": _s_phone_top, "4.2": _s_form, "4.3": _s_cta, "4.4": _s_path, "4.5": _s_response, "4.6": _s_hours, "5.2": _s_reviews,
           "6.1": _s_about, "6.2": _s_license, "6.3": _s_stock, "6.4": _s_social, "6.5": _s_guarantee, "6.6": _s_links}


def score(ev):
    """Apply the thresholds to the evidence. Returns {"categories", "sections", "total", "grade",
    "check_scores", "limited"}. A check that couldn't be answered has score None and counts for
    nothing. When too little could be answered for an honest grade, total and grade are None and
    "limited" says why."""
    C = ev["checks"]
    res = {}
    kind = (ev.get("kind") or {}).get("id")          # None: evidence from before kinds were read
    limited = ev.get("limited") or None

    def put(cid, val, why, **extra):
        res[cid] = {"score": val, "why": why, **extra}
    for cid in list(C.keys()):
        if cid not in FIXES:
            continue
        c = C[cid]
        try:
            v = c["value"]
        except (KeyError, TypeError):
            res[cid] = {"score": None, "why": "evidence missing for this check"}
            continue
        if (isinstance(c, dict) and c.get("status") == "NOT_MEASURED") or v is None:
            note = str(c.get("note") or "") or "not measured in this run"
            res[cid] = {"score": None, "why": ("nothing to check: " if note.startswith("no ") else "couldn't check: ") + note}
            continue
        if cid in SCORERS:
            facts = dict(c.get("facts") or {})
            if cid == "2.1":
                facts["note"] = c.get("note")
            out = SCORERS[cid](v, facts, kind, ev)
            val, why, extra = out if len(out) == 3 else (*out, {})
            if val is not None and val < 1:
                if kind is not None and kind not in NEEDED_BY.get(cid, {kind}):
                    val, extra = None, {}
                    why = (f"{why}, but {KIND_NAMES[kind]} doesn't need one, so it isn't counted" if kind in KIND_NAMES else
                           f"{why}, but not every business needs one and we couldn't tell what kind of business this is, so it isn't counted")
                elif limited and cid in ("2.1", "3.1", "3.2"):       # the page may fill this in after it loads
                    val, extra, why = None, {}, limited["reason"]
            if val is None:
                extra = {}
                if "isn't counted" not in why:
                    why = "couldn't check: " + why
            put(cid, val, why, **{k: x for k, x in extra.items() if x})
            continue
        if cid == "7.1":
            n, miss = v["n_images"], v["missing_alt"]
            put(cid, 1 if miss == 0 else (0.5 if miss <= 0.2 * n else 0), f"{miss} of {n} images lack alt text")
        elif cid == "7.2":
            n, un = v["n_fields"], v["unlabeled"]
            ex = f" (e.g. {', '.join(v['examples'])})" if un and v.get("examples") else ""
            put(cid, 1 if un == 0 else (0.5 if un * 2 <= n else 0), f"{un} of {n} form fields lack a label{ex}")
        elif cid == "7.3":
            if not v["n_headings"]:
                put(cid, 0, "no headings on the homepage")
            elif v["n_skips"]:
                put(cid, 0.5, f"{v['n_headings']} headings; level skipped {v['n_skips']} time(s), e.g. {v['skips'][0]}")
            else:
                put(cid, 1, f"{v['n_headings']} headings, no skipped levels")
        elif cid == "7.4" and limited and not v["valid"]:
            put(cid, None, "couldn't check: " + limited["reason"])
        elif cid == "7.4":
            put(cid, 1 if v["valid"] else 0, f'page language "{v["lang"]}"' if v["valid"] else
                ("no page language declared" if not v["lang"] else f'page language "{v["lang"]}" is not a valid code'))
        elif cid == "7.5":
            n, b3, b45 = v["n_pairs"], v["below_3"], v["below_4_5"]
            worst = f"; lowest {v['examples'][0]['ratio']}:1" if v.get("examples") else ""
            put(cid, 0 if b3 else (0.5 if b45 else 1),
                f"{n} text/background pair(s) set inline; {b45} below the WCAG minimum for their size{worst} (colours from stylesheets not checked)")
        elif cid == "8.1":
            if not v["present"]:
                put(cid, 0, "no Strict-Transport-Security header")
            elif not v["max_age"]:
                put(cid, 0, "Strict-Transport-Security max-age is 0 or missing, which switches it off")
            elif (v["max_age"] or 0) < 15552000:
                put(cid, 0.5, f"Strict-Transport-Security max-age {v['max_age']} (under 6 months)")
            else:
                put(cid, 1, f"Strict-Transport-Security max-age {v['max_age']}")
        elif cid == "8.2":
            n = len(v["present"])
            put(cid, 1 if n == 4 else (0.5 if n >= 2 else 0),
                f"{n} of 4 security headers present" + (f"; missing: {', '.join(v['missing'])}" if v["missing"] else ""))
        elif cid == "8.3":
            d, share, life = v["days_left"], v.get("left_share"), v.get("lifetime_days")
            if share is None:                    # no issue date: assume a common 90-day certificate
                share = d / 90
            # a quarter of its own life left means automatic renewal should already have happened
            late = share < 0.25 and d < 30
            put(cid, 0 if (late and d < 7) else (0.5 if late else 1),
                f"certificate expires in {d} days ({v['expires'][:10]})" + (f", of a {life}-day lifetime" if life else ""))
        elif cid == "8.4":
            ex = v["exposed"]
            put(cid, 0 if ex else 1, ("answered like a real file: " + ", ".join(f"{e['path']} ({e['type']})" for e in ex)
                                      + " (contents not downloaded, so not confirmed)") if ex else
                f"{', '.join(v['checked'])} not publicly served")
        elif cid == "8.5":
            if not v["count"]:
                put(cid, 0, f"no SPF record on {v['domain']}")
            elif v["count"] > 1:
                put(cid, 0.5, f"{v['count']} SPF records on {v['domain']} (only one is allowed)")
            elif v["all"] in ("+all", "all"):
                put(cid, 0.5, f"SPF on {v['domain']} ends in {v['all']}, which lets anyone send as you")
            elif v["all"] == "?all":
                put(cid, 0.5, f"SPF on {v['domain']} ends in ?all, which asks inboxes to treat unlisted senders as neutral")
            else:
                put(cid, 1, f"SPF record on {v['domain']}" + (f" ending {v['all']}" if v["all"] else ""))
        elif cid == "8.6":
            if not v["count"]:
                put(cid, 0, f"no DMARC record on {v['domain']}")
            elif v["policy"] in ("quarantine", "reject"):
                put(cid, 1, f"DMARC on {v['domain']} with policy {v['policy']}")
            else:
                put(cid, 0.5, f"DMARC on {v['domain']} with policy {v['policy'] or 'missing'} (monitor only)")
        elif cid == "8.7":
            put(cid, 1, f"DKIM key found at selector {v['selector']}")
    cats = {}
    for name, weight, ids in CATEGORIES:
        vals = [res[i]["score"] for i in ids if i in res and res[i]["score"] is not None]
        excluded = [i for i in ids if i not in res or (i in res and res[i]["score"] is None)]
        # A category with no measured check gets no score (None), not a 0: a 0
        # would be an invented failure. The total is re-weighted over the
        # categories that were actually measured.
        s = round((sum(vals) / len(vals)) * 100) if vals else None
        cats[name] = {"score": s, "weight": weight, "checks": {i: res[i] for i in ids if i in res},
                      "excluded": excluded}
    sections = {}
    for name, ids in SECTIONS:
        vals = [res[i]["score"] for i in ids if i in res and res[i]["score"] is not None]
        # a page we could not read gets no accessibility score from its language tag alone
        few = limited and name == "Accessibility" and len(vals) < len(ids) / 2
        sections[name] = {"score": round((sum(vals) / len(vals)) * 100) if vals and not few else None,
                          "checks": {i: res[i] for i in ids if i in res}}
    measured = [c for c in cats.values() if c["score"] is not None]
    wsum = sum(c["weight"] for c in measured)
    answered = sum(1 for _n, _w, ids in CATEGORIES for i in ids if i in res and res[i]["score"] is not None)
    if limited or answered < MIN_GRADED:
        # too little to go on: no grade is better than a wrong one
        if limited:
            for c in cats.values():
                c["score"] = None
        return {"categories": cats, "sections": sections, "total": None, "grade": None, "check_scores": res,
                "limited": dict(limited) if limited else {"code": "too_little", "reason": R_TOO_LITTLE}}
    total = round(sum(c["score"] * c["weight"] for c in measured) / wsum)
    grade = "A" if total >= 90 else "B" if total >= 75 else "C" if total >= 60 else "D" if total >= 40 else "F"
    return {"categories": cats, "sections": sections, "total": total, "grade": grade, "check_scores": res, "limited": None}

def fmt_bytes(b):
    if b < 1024: return f"{b}B"
    if b < 1024*1024: return f"{b/1024:.0f}KB"
    return f"{b/1024/1024:.2f}MB"

def kb(n):
    return f"{n/1024:.0f}KB" if n < 1024*1024 else f"{n/1024/1024:.2f}MB"

CAT_LINES = {
    "Speed": "Slow pages lose impatient visitors, most of all on phones.",
    "Mobile": "Many customers find and call local businesses from a phone.",
    "SEO basics": "If they can't be found, nothing else matters.",
    "Contact path": "A found, fast site that can't take a call still loses.",
    "Reviews": "Trust at the decision moment.",
    "Trust signals": "Tiebreaker that compounds everything else.",
}

# Plain-English impact per check (finding 7). Explanatory only: no statistics, no invented numbers.
IMPACT = {
    "1.1": "Nothing can appear until your server answers. On a phone, a slow start is when people press Back and try the next result.",
    "1.5": "Everything on the page has to download before it is usable. Heavy pages are slow on mobile data.",
    "1.6": "Oversized photos are often the biggest drag on load time, and among the easiest things to fix.",
    "1.7": "The browser waits for these files before it shows the page, so visitors look at a blank screen for longer.",
    "2.1": "Without this setting, phones show a shrunken desktop page that people have to pinch and zoom to read.",
    "2.4": "A phone visitor who can't tap the number has to copy it by hand, and some won't bother.",
    "3.1": "The title is the headline of your Google listing. A missing or badly sized one makes the listing less likely to get the click.",
    "3.2": "This is the short blurb under your Google listing. When it is missing or off-length, Google picks text for you.",
    "3.3": "The main heading tells visitors and Google what the page is about.",
    "3.4": "This hidden data hands Google your business name, phone, address and hours in a form it can read directly.",
    "3.5-linked": "Linking your Google Business Profile helps visitors find your reviews and directions.",
    "3.7": "Browsers label sites without HTTPS as \"Not secure\", which puts off people about to type their phone number or address.",
    "3.8": "A sitemap helps Google find every page. Small sites can be found without one, but new or hidden pages may take longer.",
    "4.1": "People decide fast. If the number isn't at the top of the page, some leave before they find it.",
    "4.2": "Some people would rather write than call, especially after hours. Without a form, you may not hear from them.",
    "4.3": "Every main page is a chance to be contacted. Pages without a clear next step let visitors drift off.",
    "4.4": "People who can't quickly see how to reach you may give up and try someone else.",
    "4.5": "Saying how fast you reply makes it easier for someone to pick you over a business that doesn't say.",
    "4.6": "Visitors want to know when you're open and whether you can help them where they are before they reach out.",
    "5.2": "Reviews on your own site reassure visitors at the moment they are deciding.",
    "6.1": "A real name and face behind the business builds trust with first-time visitors.",
    "6.2": "Many people look for license and insurance details before they let someone work on their home.",
    "6.3": "Stock photos make a business look like every other one; your own photos show the real thing.",
    "6.4": "Social pages let visitors see recent work and that the business is active.",
    "6.5": "A stated guarantee lowers the risk of trying you for the first time.",
    "6.6": "Broken links make a site look abandoned and stop visitors who click them.",
    "7.1": "Screen readers read alt text aloud; an image without it is skipped or read as a file name, and Google uses it to understand images too.",
    "7.2": "A field without a label is announced as just \"edit text\", so screen-reader users can't tell what to type and may give up on the form.",
    "7.3": "Screen-reader users jump between headings to find their way; skipped levels make the page look like it has missing sections.",
    "7.4": "Screen readers pick their voice and pronunciation from the page language; without it, the page can be read out wrong.",
    "7.5": "Pale text on a pale background is hard to read for many people, and on phones outdoors.",
    "8.1": "Without this header, a visitor's first visit over plain http:// can be tampered with on public Wi-Fi.",
    "8.2": "These headers stop common tricks such as loading your site inside someone else's page or running injected scripts.",
    "8.3": "When the certificate lapses, browsers show a full-page warning and most visitors leave.",
    "8.4": "Files like these often hold passwords and keys. If anyone can download them, someone can take over the site or its accounts.",
    "8.5": "SPF tells mail servers who may send email as your domain. Without it, scam emails can pose as you and your real email is more likely to land in spam.",
    "8.6": "DMARC tells inboxes what to do with email that fails SPF/DKIM. Without it, look-alike email pretending to be you gets delivered.",
    "8.7": "DKIM signs your email so inboxes can tell it really came from you.",
}


# Neutral names for checks. Used for "What passed" and "Not measured", where the
# failure titles in FIXES would read as a problem the site does not have.
LABELS = {
    "1.1": "Server response time",
    "1.5": "Homepage total download size",
    "1.6": "Image sizes",
    "1.7": "Scripts and style files that hold up the page",
    "2.1": "Mobile viewport setting",
    "2.4": "Tap-to-call phone link",
    "3.1": "Page title",
    "3.2": "Meta description",
    "3.3": "Main heading (H1) structure",
    "3.4": "LocalBusiness schema markup",
    "3.5-linked": "Link to Google Business Profile",
    "3.7": "HTTPS and certificate",
    "3.8": "Open to search engines, with a sitemap",
    "4.1": "Phone number at the top",
    "4.2": "Contact or quote form",
    "4.3": "A clear next step on every page",
    "4.4": "Way to get in touch from the homepage",
    "4.5": "Response-time promise",
    "4.6": "Hours and location",
    "5.2": "On-site reviews",
    "6.1": "Who runs the business",
    "6.2": "License and insurance statement",
    "6.3": "Stock photos",
    "6.4": "Social profile links",
    "6.5": "Guarantee or warranty",
    "6.6": "Broken links and missing files",
    "7.1": "Image alt text",
    "7.2": "Form field labels",
    "7.3": "Heading order",
    "7.4": "Page language",
    "7.5": "Text contrast",
    "8.1": "Browsers told to always use HTTPS (HSTS)",
    "8.2": "Security headers",
    "8.3": "Certificate expiry",
    "8.4": "Private files not public (.env, .git)",
    "8.5": "SPF email record",
    "8.6": "DMARC email record",
    "8.7": "DKIM email signing",
}

SELFSERVE_CLOSING = [
    "## WHAT TO DO NEXT",
    "",
    "**Work down the list.** Fix the findings in order: the top of the list costs you the most. Most items marked DIY take under an hour in a site builder.",
    "",
    "**Hand it to your web person.** Every finding names what was measured and how, so a developer can check it and fix it without guessing.",
    "",
    "**Re-check for free.** After you make changes, run the free check on the Apex Forge site again to see your new grade.",
    "",
    "---",
    "",
    "*This report is automated information about your public website, not professional advice. It makes no promise about search rankings or sales.*",
]

PAGE_SEV_RANK = {"CRITICAL": 0, "MAJOR": 1, "MINOR": 2}


def _md_text(s, n=120):
    """Text from a website, made safe for one Markdown line (no markup, no table breaks)."""
    s = re.sub(r"[*`\[\]<>\\]", "", str(s or ""))
    return re.sub(r"\s+", " ", s).strip()[:n]


def pages_section(pages, note=None):
    """'PAGES CHECKED' lines for the Pro checkup: the extra pages, not part of the grade."""
    L = []
    A = L.append
    A("## PAGES CHECKED (shown separately, not part of the grade)")
    A("")
    if not pages:
        A("No other pages were checked" + (f": {_md_text(note, 200)}." if note else "."))
        A("")
        return L
    A(f"Besides the homepage, {len(pages)} more page(s) of your site were checked for the on-page basics: "
      "title, meta description, one main heading, image alt text, page language, mobile viewport, enough text, "
      "noindex, canonical link, and whether the page loads without an error or a redirect.")
    A("")
    for i, p in enumerate(pages, 1):
        nm = p.get("not_measured") or []
        issues = sorted(p.get("issues") or [], key=lambda x: PAGE_SEV_RANK.get(x.get("severity"), 3))
        A(f"### Page {i}: {_md_text(p.get('path') or '/', 100) or '/'}")
        title = _md_text(p.get("title"))
        title_nm = any(n.get("id") == "title" for n in nm)
        A(f"- **Title:** {title if title else ('(not checked)' if title_nm else '(none found)')}")
        if p.get("passed", 0) == 0 and not issues and nm and len({n.get('reason') for n in nm}) == 1:
            A(f"- **Not measured:** {_md_text(nm[0].get('reason'), 200)}. Not counted as a problem.")
            A("")
            continue
        A(f"- **Result:** {p.get('passed', 0)} passed, {len(issues)} problem(s), {len(nm)} not measured")
        for it in issues:
            A(f"- **[{it.get('severity')}] {_md_text(it.get('title'))}** -- {_md_text(it.get('detail'), 300)}")
        by_reason = {}
        for n in nm:
            by_reason.setdefault(n.get("reason"), []).append(_md_text(n.get("label")))
        for reason, labels in by_reason.items():
            A(f"- Not measured: {', '.join(labels)} -- {_md_text(reason, 200)}. Not counted as a problem.")
        A("")
    return L


def build_report(name, url, ev, sc, date_str, domain, variant="snapshot", pages=None, pages_note=None):
    checks = sc["check_scores"]
    sev_rank = {"CRITICAL": 0, "MAJOR": 1, "MINOR": 2}

    def ranked(items):
        return sorted(items, key=lambda x: (sev_rank[advice(x[0], x[1])[0]], x[1]["score"], x[0]))
    all_fails = [(cid, d) for cid, d in checks.items() if d["score"] is not None and d["score"] < 1]
    fails = [f for f in all_fails if f[0] not in SECTION_IDS]       # graded checks only
    fails_sorted = ranked(fails)
    passes = sorted(cid for cid, d in checks.items() if d["score"] == 1)
    sections = sc.get("sections") or {}

    def finding(i, cid, d):
        sev, title, effort, fix, impact = advice(cid, d)
        A(f"### {i}. {title} -- {sev}")
        A(f"- **Measured:** {_md_text(d['why'], 600)} (method: {ev['checks'][cid]['method']}; {date_str})")
        A(f"- **Why it matters:** {impact}")
        A(f"- **Fix:** {fix}")
        A(f"- **Effort:** {effort}")
        A("")

    L = []
    A = L.append
    A(f"# WEBSITE AUDIT -- Apex Forge")
    who = domain if name == domain else f"{name} | {domain}"
    A(f"**Prepared for: {who} | Audited {date_str}**")
    A(f"*Measured, not asserted. Every number below traces to a live measurement taken on the audit date.*")
    A("")
    A("---")
    A("")
    limited = sc.get("limited")
    graded = sc["grade"] is not None
    if graded:
        grade_name = {"A": "Excellent", "B": "Good", "C": "Needs work", "D": "Many problems", "F": "Needs urgent work"}[sc["grade"]]
        A(f"## YOUR SCORE: {sc['total']}/100 -- Grade {sc['grade']} ({grade_name})")
    else:
        A("## NO GRADE THIS TIME")
        A("")
        why = (limited or {}).get("reason") or R_TOO_LITTLE
        A(f"**We couldn't check most of this website: {_md_text(why, 300)}.** That is a limit of this check, not a fault of the site. "
          "Below is only what could be measured; everything else is listed as not measured and counts for nothing.")
    A("")
    A("| Category | Score | Weight | What it means |")
    A("|---|---|---|---|")
    for cname, _w, _ids in CATEGORIES:
        cs = sc['categories'][cname]['score']
        A(f"| {cname} | {'not measured' if cs is None else str(cs) + '/100'} | {sc['categories'][cname]['weight']} | {CAT_LINES[cname]} |")
    for sname, _ids in SECTIONS:
        if sname in sections and sections[sname]["checks"]:
            ss = sections[sname]["score"]
            A(f"| {sname} | {'not measured' if ss is None else str(ss) + '/100'} | not in grade | {SECTION_LINES[sname]} |")
    A("")
    # plain english
    worst = sorted([c for c in CATEGORIES if (sc["categories"][c[0]]["score"] or 100) < 90 or sc["categories"][c[0]]["score"] == 0],
                   key=lambda c: sc["categories"][c[0]]["score"])[:2]
    if graded:
        text = f"**In plain English:** This site scored {sc['total']}/100 (Grade {sc['grade']}). "
        if worst:
            text += ("The weakest area is " if len(worst) == 1 else "The weakest areas are ") + \
                " and ".join(f"{c[0]} ({sc['categories'][c[0]]['score']}/100)" for c in worst) + ". "
        else:
            text += "No area stands out as weak. "
        A(text + ("What to fix is listed below, most important first." if fails else "Every check that could be measured passed."))
        A("")
    A("---")
    A("")
    if fails:
        n = min(3, len(fails_sorted))
        A("## THE " + (f"{n} THINGS" if n > 1 else "ONE THING") + " TO FIX FIRST")
        for i, (cid, d) in enumerate(fails_sorted[:3], 1):
            sev, title = advice(cid, d)[:2]
            A(f"{i}. **[{sev}] {title}** -- {_md_text(d['why'], 600)}.")
        A("")
        A("---")
        A("")
        A("## FULL FINDINGS (most important first)")
        A("")
        for i, (cid, d) in enumerate(fails_sorted, 1):
            finding(i, cid, d)
    else:
        A("## NO FINDINGS BELOW THE BAR")
        A(("Every check that could be measured passed." if graded else "Nothing that could be measured was below the bar.") + ("" if variant == "selfserve" else " The Audit + Fix Plan adds a side-by-side with two local competitors."))
        A("")
    for sname, ids in SECTIONS:
        if sname not in sections or not sections[sname]["checks"]:
            continue                       # evidence from before these rows existed
        sfails = ranked([f for f in all_fails if f[0] in ids])
        ss = sections[sname]["score"]
        A("---")
        A("")
        A(f"## {sname.upper()}: {'not measured' if ss is None else str(ss) + '/100'} (shown separately, not part of the grade)")
        A("")
        if sfails:
            for i, (cid, d) in enumerate(sfails, 1):
                finding(i, cid, d)
        else:
            A("Nothing below the bar in what could be measured here." if ss is not None else
              "Too little in this section could be measured on this run; see Not measured below.")
            A("")
    if passes:
        A("**What passed:**")
        for cid in passes:
            A(f"- {cid} {LABELS.get(cid, cid)}: {_md_text(checks[cid]['why'], 600)}")
        A("")
    A("**Not measured:**")
    for cid, d in sorted(checks.items(), key=lambda x: x[0]):
        if d["score"] is None:
            A(f"- {cid} {LABELS.get(cid, cid)} -- {_md_text(d['why'], 600)}. Not part of the score.")
    for cid, label, why in NOT_MEASURED:
        A(f"- {cid} {label} -- {why}. Not part of the score.")
    A("")
    A("---")
    A("")
    if pages is not None:                  # the Pro checkup's extra pages
        L.extend(pages_section(pages, pages_note))
        A("---")
        A("")
    if variant == "selfserve":
        L.extend(SELFSERVE_CLOSING)
        return "\n".join(L)
    A("## WHAT HAPPENS NEXT")
    A("")
    A("**Fix it yourself.** Everything above is yours to keep. The ranked list is the roadmap.")
    A("")
    A("**Audit + Walkthrough ($150).** This audit plus a check of your Google Business Profile and reviews, and a 30-minute recorded video walking through your fixes in order.")
    A("")
    A("**Audit + Fix Plan ($300).** Everything in the Walkthrough, plus a side-by-side with two local competitors measured the same way, a step-by-step fix plan, and a re-check 30 days later.")
    A("")
    A("If you already bought this $75 Snapshot Audit, it counts toward either upgrade.")
    A("")
    A("---")
    A("")
    A("*Questions? Reply to this email -- it reaches Brandon directly.*")
    A(f"*Evidence pack: `{ev.get('evidence_file','')}` (all measurements, methods, timestamps).*")
    return "\n".join(L)

def run_pipeline(name, url, jobdir):
    os.makedirs(jobdir, exist_ok=True)
    log = lambda m: print(f"[pipeline] {m}", flush=True)
    # 1. measure
    log("running f1_measure.py ...")
    r = subprocess.run([VENV_PY, os.path.join(F1, "tools", "f1_measure.py"), name, url, jobdir],
                       capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        return {"ok": False, "error": "measurement failed: " + (r.stderr or r.stdout)[-500:]}
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    evpath = os.path.join(jobdir, f"{slug}-evidence.json")
    if not os.path.exists(evpath):
        legacy = os.path.join(jobdir, "evidence.json")  # older f1_measure wrote fatal runs here
        if os.path.exists(legacy):
            evpath = legacy
        else:
            return {"ok": False, "error": "evidence.json missing after measurement"}
    ev = json.load(open(evpath))
    ev["evidence_file"] = os.path.basename(evpath)
    if ev.get("fatal"):
        return {"ok": False, "error": "site unreachable: " + ev["fatal"]}
    # 2. score
    log("scoring against pinned rubric ...")
    sc = score(ev)
    json.dump(sc, open(os.path.join(jobdir, "scoring.json"), "w"), indent=2)
    log(f"score {sc['total']}/100 grade {sc['grade']}" if sc["grade"] else f"no grade: {sc['limited']['reason']}")
    # 3. report.md (audit date in America/Chicago)
    from zoneinfo import ZoneInfo
    date_str = datetime.now(ZoneInfo("America/Chicago")).strftime("%Y-%m-%d")
    domain = urlparse(ev.get("url", url)).hostname or url
    md = build_report(name, url, ev, sc, date_str, domain)
    mdpath = os.path.join(jobdir, "report.md")
    open(mdpath, "w").write(md)
    # 4. PDF
    log("rendering PDF ...")
    pdfpath = os.path.join(jobdir, "audit.pdf")
    r = subprocess.run([VENV_PY, os.path.join(F1, "tools", "render_pdf.py"), mdpath, pdfpath],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not os.path.exists(pdfpath) or os.path.getsize(pdfpath) < 5000:
        return {"ok": False, "error": "PDF render failed: " + (r.stderr or r.stdout)[-500:]}
    log(f"PDF ok: {os.path.getsize(pdfpath)} bytes")
    return {"ok": True, "score": sc["total"], "grade": sc["grade"], "limited": sc.get("limited"), "pdf": pdfpath}

if __name__ == "__main__":
    name, url, jobdir = sys.argv[1], sys.argv[2], sys.argv[3]
    print(json.dumps(run_pipeline(name, url, jobdir)))
