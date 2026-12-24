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
and listed under "what we could not check", never invented, never estimated. When too few
checks could be answered (for example a page drawn by JavaScript), the total and
the grade are None and "limited" gives the reason.
"""
import json, os, re, sys, subprocess, shutil, unicodedata
from datetime import datetime, timezone
from urllib.parse import urlparse

VENV_PY = os.environ.get("AUDIT_PYBIN",
                         os.path.expanduser("~/workspace/vendor/genesis-tools-venv/bin/python"))
F1 = os.environ.get("F1_DIR",
                    os.path.expanduser("~/workspace/genesis-os/war-room/empire/forge/f1-audit-product"))

# ---- the words of every finding, for an owner who knows nothing about websites ----
# severity: CRITICAL ("Urgent": fix it this week) / MAJOR ("Important": this month) / MINOR ("Small fix": when there's time)
# A technical name only ever comes in brackets after the plain words, for whoever runs the site.
ASK = "Send this to your web person: "


def _todo(steps, ask):
    """What to do: the steps, then one message that can be sent as it is. Every "fix" text has this shape."""
    return f'{steps} {ASK}"{ask}"'


def split_todo(fix):
    """(steps, message to send or "") of a "fix" text."""
    steps, mark, ask = str(fix or "").partition(" " + ASK)
    return steps, (ask.strip().strip('"') if mark else "")


# Some checks look for words. A "no" there only means that we didn't spot any of the words we know, which is no fact
# about the business: it is shown as a suggestion, costs nothing, and says so. A "yes" is a fact and counts.
SUGGESTION_WORD = "Suggestion"
SUGGESTION_LINE = "These cost you nothing in your grade. We look for the usual words and can miss yours. So look for yourself first."
LOOK_FIRST = "Look for it on your website first. If it is there, skip this one."
NO_COST = " It may still be there in other words. So this costs you nothing in your grade."
R_FULL_LOOKS = "the free check reads only your homepage, and this may be on another page. The full report looks on more of your pages"


def _you(t): return f"You can do this yourself. About {t}."
def _web(t): return f"A job for your web person. About {t}."
def _host(t): return f"A job for your website host. About {t}."
def _mail(t): return f"A job for your web person or email provider. About {t}."


# a wrong line in these settings can stop the owner's own email, so nobody should try it alone
MAIL_CARE = "Don't try this one alone, because a mistake here can stop your own email. "
MAIL_TEST = " Then send a test email to someone outside your business."


def effort_minutes(effort):
    """The most minutes an effort text names, to put quick jobs first."""
    m = re.search(r"(\d+)(?: to (\d+))? (minute|hour)", str(effort or ""))
    return int(m.group(2) or m.group(1)) * (60 if m.group(3) == "hour" else 1) if m else 10 ** 6


FIXES = {
 "1.1": ("MAJOR", "Your website is slow to answer", _web("2 to 4 hours"),
         _todo("Ask your website host or builder to turn on caching. That keeps ready-made copies of your pages. If it stays slow, ask which add-ons "
               "slow it down.",
               "Our homepage is slow to answer. Please turn on page caching, look for slow add-ons, and tell us if a better hosting plan "
               "would help (server response time, CDN).")),
 "1.5": ("MAJOR", "Your homepage is very heavy to load", _web("2 to 4 hours"),
         _todo("Start with your biggest pictures. Make them smaller, save them compressed, and upload them again. Then remove add-ons you don't use.",
               "Our homepage loads too much. Please get it under 2 MB: shrink the pictures and remove files we don't use "
               "(scripts, stylesheets, fonts).")),
 "1.6": ("MINOR", "Some pictures are too big", _you("1 hour"),
         _todo("Find each big picture. Make it only as large as it shows on the page, and save it compressed. Free picture tools can do this. "
               "Then upload it again.",
               "Please shrink every homepage picture over 500 KB to the size it is shown at, and save it compressed (WebP works well).")),
 "1.7": ("MAJOR", "Your homepage waits for too many files", _web("1 to 2 hours"),
         _todo("This is a job for your web person. If you use a site builder, removing add-ons you no longer need also helps.",
               "Please let our homepage show before its extra files load. Load program files later (defer or async) and drop design files we "
               "don't use (render-blocking CSS).")),
 "2.1": ("CRITICAL", "Your website isn't set up for phones", _web("30 minutes"),
         _todo("Look in your site builder for a mobile or responsive setting and turn it on. If there is none, it is a small change to the page's code.",
               "Please make our pages fit phone screens (viewport tag: width=device-width, initial-scale=1).")),
 "2.4": ("MAJOR", "Your phone number isn't a call link", _you("15 minutes"),
         _todo("In your site editor, select your phone number and add a link to it. Pick phone as the kind of link and type your number. "
               "Then test it on your own phone.",
               "Please make our phone number start a call when people tap it, on every page (a tel: link).")),
 "3.1": ("MINOR", "Your page title could say more", _you("5 minutes"),
         _todo("Open the settings of your homepage and find the page title. Write what you do, your town and your name, in 30 to 60 characters. "
               "For example: Flower Shop in Lombard | Petal Florist.",
               "Please change our homepage title to what we do, our town and our name, in 30 to 60 characters (title tag).")),
 "3.2": ("MINOR", "Google has no description of your homepage", _you("10 minutes"),
         _todo("Open the settings of your homepage and find the search description. Write one or two sentences, 120 to 155 characters in all. "
               "Say what you do, where, and how to reach you.",
               "Please add a short text for Google to our homepage: what we do, where, and how to reach us (meta description, 120 to 155 characters).")),
 "3.3": ("MAJOR", "Your homepage has no main headline", _you("15 minutes"),
         _todo("Put one clear headline at the top of your homepage. Say what you do and where. In your editor, pick the largest heading style for it. "
               "Making normal text bigger does not count.",
               "Please give our homepage one main headline that says what we do and where (exactly one H1).")),
 "3.4": ("MINOR", "Google isn't given your business details", _web("1 hour"),
         _todo("Look for a business profile or business info page in your site builder, and fill in everything. Many builders pass it on to Google. "
               "If yours doesn't, your web person can add it.",
               "Please add our business type, name, address, phone and hours to the homepage code, so search engines can read them "
               "(LocalBusiness data, schema.org).")),
 "3.5-linked": ("MINOR", "No link to your Google listing", _you("10 minutes"),
         _todo("Find your business in Google Maps, press Share and copy the link. Add it to the bottom of your homepage with the words: Find us on Google.",
               "Please add a link to our Google Maps listing at the bottom of our website.")),
 "3.7": ("MAJOR", 'Browsers call your website "Not secure" (no https)', _host("1 hour"),
         _todo("Ask your website host to turn on a security certificate for your address. Many hosts include one for free. Then every visitor should "
               "be sent to the secure address.",
               "Please turn on the secure version of our website and send every visitor to it (https, SSL certificate, redirect from http).")),
 "3.8": ("MINOR", "Google has no list of your pages", _you("30 minutes"),
         _todo("Look in the search settings of your site builder for a list of pages for Google (sitemap) and turn it on. Then add it in Google "
               "Search Console, which is free.",
               "Please turn on the list of our pages for Google and submit it in Google Search Console (sitemap.xml).")),
 "4.1": ("CRITICAL", "No phone number found on your homepage", _you("15 minutes"),
         _todo("Put your phone number at the top of the homepage, next to your name or logo. Type it as text, not inside a picture. Then look at it "
               "on your phone without scrolling.",
               "Please put our phone number at the top of every page, as text people can tap to call (a tel: link).")),
 "4.2": ("CRITICAL", "No contact form found", _you("1 hour"), ""),                        # the text is FORM_FIX_ANY, set below
 "4.3": ("MINOR", "We didn't spot a clear next step on some pages", _you("1 hour"),
         _todo("Go through your main pages. End each one with one clear button, such as Call us, Contact us, Book or Visit us.",
               "Please add a clear button to every main page, such as Call us, Contact us, Book or Visit us (call to action).")),
 "4.4": ("MAJOR", "No clear way to get in touch", _you("1 hour"),
         _todo("Add the word Contact to your menu. Let it lead to a page with your phone number, your email address or a form. Then try it yourself.",
               "Please add a Contact link to our menu that leads to a page with our phone number, email address and a short form.")),
 "4.5": ("MINOR", "We didn't spot how fast you answer", _you("10 minutes"),
         _todo(f"{LOOK_FIRST} If not, add one line near your phone number that says how fast you call back or come out. Only promise what you can keep.",
               "Please add a line near our phone number that says how fast we answer. We will send you the exact words.")),
 "4.6": ("MINOR", "We didn't spot your hours or service area", _you("15 minutes"),
         _todo(f"{LOOK_FIRST} If not, write your opening hours on your website, and where you are or which area you serve. Use text, not a picture.",
               "Please add our opening hours and our address or service area to the website, as text. We will send you the details.")),
 "5.2": ("MINOR", "We didn't spot customer reviews on your website", _you("30 minutes"),
         _todo(f"{LOOK_FIRST} If not, pick two or three real reviews from customers. Put them on your homepage with a first name, or link to your Google reviews.",
               "Please add these customer reviews to our homepage, with a link to our Google reviews.")),
 "6.1": ("MINOR", "We didn't spot who runs the business", _you("30 minutes"),
         _todo(f"{LOOK_FIRST} If not, write three or four sentences about who you are and how you started. Add your real name and a real photo.",
               "Please add a short About section with our name, our story and a real photo. We will send you both.")),
 "6.2": ("MINOR", "We didn't spot a license or insurance", _you("10 minutes"),
         _todo(f"{LOOK_FIRST} If not, and if it is true, say that you are insured. Add your license number if your trade has one. The bottom of every page is a good place.",
               "Please add our license number and the words about our insurance to the bottom of every page. We will send you both.")),
 "6.3": ("MINOR", "Your website uses stock photos", _you("1 hour"),
         _todo("Take a few photos of your people, your place and your work. A phone camera is fine. Put them where the stock photos are now.",
               "Please replace the stock photos on our homepage with our own. We will send you the pictures.")),
 "6.4": ("MINOR", "No link to your social pages", _you("15 minutes"),
         _todo("If you keep a Facebook, Instagram or other page up to date, link to it from the bottom of your homepage. If you don't, skip this one.",
               "Please add links to our social pages at the bottom of our website. We will send you the addresses.")),
 "6.5": ("MINOR", "We didn't spot a guarantee or warranty", _you("10 minutes"),
         _todo(f"{LOOK_FIRST} If you stand behind your work with a guarantee or warranty, say so in one clear line. Only write what is true.",
               "Please add one line about our warranty to the homepage. We will send you the exact words.")),
 "6.6": ("MAJOR", "Some links or pictures are broken", _web("1 hour"),
         _todo("Open the address named above to see it for yourself. Then point the link at the right page, or take the link away. Put back any missing picture.",
               "Please fix or remove the broken links and missing files on our homepage. Our report names one of them.")),
 # 7.x can people with weak eyesight, or who can't use a mouse, use the site?
 "7.1": ("MAJOR", "Pictures have no description for blind visitors", _you("30 minutes"),
         _todo("Click each picture in your site editor and find the box for its description (alt text). Write a few words about what it shows. "
               "Mark pictures that are only decoration as decoration.",
               "Please add a short description to every picture on our website, and an empty one to pictures that are only decoration (alt text).")),
 "7.2": ("MAJOR", "Boxes in your form have no label", _web("30 minutes"),
         _todo("Open your form in the site editor and give every box its own label, such as Name or Phone. Gray text inside the box is not enough.",
               "Please give every box in our forms a visible label that is tied to it (label element, or aria-label).")),
 "7.3": ("MINOR", "Your headings skip a level", _you("20 minutes"),
         _todo("Open your homepage in the editor and look at the heading styles. Use level 1 for the headline, level 2 for each part, and level 3 inside a part.",
               "Please put the headings on our homepage in order, with no level skipped (H1, then H2, then H3).")),
 "7.4": ("MINOR", "Your website doesn't say which language it is in", _web("5 minutes"),
         _todo("Look for a language setting in your site builder and pick your language.",
               'Please set the language of our website (for example lang=en on the html tag).')),
 "7.5": ("MAJOR", "Some text is too pale to read easily", _you("30 minutes"),
         _todo("Make the text darker, or the color behind it lighter. Then read it on your phone outside, in daylight.",
               "Please make the pale text on our homepage darker (contrast of at least 4.5 to 1, or 3 to 1 for large headings).")),
 # 8.x is the site locked, and can others send email in your name?
 "8.1": ("MINOR", "Browsers aren't told to always use the secure address", _host("15 minutes"),
         _todo("Look in your hosting settings for an option to always use the secure address, and turn it on.",
               "Please tell browsers to always use our secure address (Strict-Transport-Security, max-age of at least 6 months).")),
 "8.2": ("MINOR", "Some safety settings are missing", _web("30 minutes"),
         _todo("This is a job for your web person or host. Forward the message below, with the names from this report.",
               "Please add the missing safety settings to our website, and test it afterwards (security headers).")),
 "8.3": ("MAJOR", "Your security certificate runs out soon", _host("15 minutes"),
         _todo("Ask your website host if the certificate renews by itself. If it doesn't, ask them to renew it now.",
               "Our security certificate runs out soon and has not renewed. Please renew it and turn on automatic renewal (SSL certificate).")),
 "8.4": ("CRITICAL", "Private files may be open to everyone", _web("30 minutes"),
         _todo("In your browser, type your website address and add /.env at the end. Then do it again with /.git/HEAD at the end. If you see text or a download starts, call your web person "
               "today. They should block the file and change every password in it.",
               "Please check today if anyone can open private files on our website (.env and .git). Block them, and change every password and key in them.")),
 "8.5": ("MAJOR", "No list of who may send your email (SPF)", _mail("15 minutes"),
         _todo(MAIL_CARE + "Ask your email provider or web person to add the list, with every service that sends email for you." + MAIL_TEST,
               "Please add a list of who may send email for our domain, with only the services we use. Check with us which ones those are, and test our email "
               "afterwards (SPF record, ending in ~all or -all).")),
 "8.6": ("MAJOR", "No rule against fake email in your name (DMARC)", _mail("15 minutes"),
         _todo(MAIL_CARE + "Get the list of who may send your email right first. Then ask your email provider or web person to add a rule that only watches at the start." + MAIL_TEST,
               "Please add a rule for fake email to our domain, and send its reports to us. Start with one that only watches (DMARC record at _dmarc, starting with v=DMARC1; p=none).")),
 "8.7": ("MINOR", "Your email isn't signed as yours (DKIM)", _mail("15 minutes"),
         _todo(MAIL_CARE + "Ask your email provider how to turn on signing, and let them or your web person add the line it needs." + MAIL_TEST,
               "Please turn on signing for our email and add the key to our domain settings (DKIM).")),
}

# 8.2: what each of the four settings does, one sentence each
HEADER_DOES = {
    "content-security-policy": "One of them limits which programs may run on your pages (content-security-policy).",
    "x-content-type-options": "One keeps browsers from treating a file as something it isn't (x-content-type-options).",
    "x-frame-options": "One stops other websites from showing yours inside their own page (x-frame-options).",
    "referrer-policy": "One keeps other websites from seeing which of your pages a visitor came from (referrer-policy).",
}

# the text for one score of a check, where half marks are a different (and smaller) problem
FIX_AT = {
 ("1.1", 0.5): ("MINOR", "Your website is a little slow to answer", _host("1 to 2 hours"),
         _todo("Ask your website host or builder to turn on caching. That keeps ready-made copies of your pages. Then check the time again.",
               "Our homepage is a little slow to answer. Please turn on page caching and time it again (server response time).")),
 ("1.5", 0.5): ("MINOR", "Your homepage is a bit heavy to load", _you("1 to 2 hours"),
         _todo("Start with your biggest pictures. Make them smaller, save them compressed, and upload them again. Aim for about 2 MB in all.",
               "Our homepage is a bit heavy. Please shrink the largest pictures first, and aim for about 2 MB in all (page weight).")),
 ("3.1", 0): ("MAJOR", "Your homepage has no title", _you("5 minutes"), FIXES["3.1"][3]),
 ("3.2", 0.5): ("MINOR", "Your description for Google is the wrong length", _you("10 minutes"),
         _todo("Open the settings of your homepage and find the search description. Make it 120 to 155 characters long. Say what you do, where, and how to reach you.",
               "Please rewrite the short text for Google on our homepage to 120 to 155 characters (meta description).")),
 ("3.3", 0.5): ("MINOR", "Your homepage has more than one main headline", _you("15 minutes"),
         _todo("Keep the headline that says what you do. In your editor, set the others to the second heading style.",
               "Please keep one main headline on our homepage and make the others second-level headings (one H1, the rest H2).")),
 ("3.4", 0.5): ("MINOR", "The business details for Google are incomplete", _web("1 hour"),
         _todo("Look for a business profile or business info page in your site builder, and fill in everything. Pick the type that fits you best.",
               "Please add our type of business, address, phone and hours to the data for search engines on our homepage (LocalBusiness data, schema.org).")),
 ("7.3", 0): ("MINOR", "No headings on the homepage", _you("20 minutes"),
         _todo("Give your homepage a headline, and a heading for each part. Use the heading styles in your editor, not bold text.",
               "Please turn the titles on our homepage into real headings (H1 for the headline, H2 for each part).")),
 ("8.3", 0): ("CRITICAL", "Your security certificate runs out this week", _host("15 minutes"),
         _todo("Call or write to your website host today. Ask them to renew your certificate now and to make it renew by itself.",
               "Our security certificate runs out within 7 days. Please renew it today and turn on automatic renewal (SSL certificate).")),
 ("8.5", 0.5): ("MAJOR", "The list of who may send your email has a problem (SPF)", _mail("15 minutes"),
         _todo(MAIL_CARE + "Ask your email provider or web person to correct the list. There should be only one, with every service that sends email for you." + MAIL_TEST,
               "Please correct the list of who may send email for our domain. We need one record, with only our services. Test our email afterwards (SPF, ending in ~all or -all, never +all).")),
 ("8.6", 0.5): ("MINOR", "Your rule against fake email only watches (DMARC)", _mail("10 minutes"),
         _todo(MAIL_CARE + "First have your email provider or web person make sure that your own email passes. Then ask them to change the rule so that fake email goes to spam." + MAIL_TEST,
               "Once our own email passes, please change our rule for fake email so that it goes to spam (DMARC, from p=none to p=quarantine).")),
}

CATEGORIES = [
    ("Speed", 25, ["1.1", "1.5", "1.6", "1.7"]),
    ("Mobile", 20, ["2.1", "2.4"]),
    ("Basics for Google", 20, ["3.1", "3.2", "3.3", "3.4", "3.5-linked", "3.7", "3.8"]),
    ("Easy to reach", 15, ["4.1", "4.2", "4.3", "4.4", "4.5", "4.6"]),
    ("Reviews", 10, ["5.2"]),
    ("Trust", 10, ["6.1", "6.2", "6.3", "6.4", "6.5", "6.6"]),
]

# Shown with their own score next to the grade. Not part of the 0-100 grade, so
# grades stay comparable with earlier checkups.
SECTIONS = [
    ("Accessibility", ["7.1", "7.2", "7.3", "7.4", "7.5"]),
    ("Security and email trust", ["8.1", "8.2", "8.3", "8.4", "8.5", "8.6", "8.7"]),
]
SECTION_LINES = {
    "Accessibility": "Can people with weak eyesight, or who can't use a mouse, use your website?",
    "Security and email trust": "Is your website locked, and can others send email that pretends to be from you?",
}
SECTION_IDS = {cid for _n, ids in SECTIONS for cid in ids}

PAGESPEED = ("To check it yourself, search for Google PageSpeed Insights, type your address there and wait about a minute. It is free.")
THUMB = "To check it yourself, open your website on your phone"
# what this kind of check can never see: (id, name, what we would look at, why we can't, how to look yourself)
NOT_MEASURED = [
    ("1.2", "How soon the main part of the page shows",
     "We would time when the biggest picture or text appears (LCP). That needs a real browser, and our checker only reads the page's code. " + PAGESPEED),
    ("1.3", "Whether the page jumps while it loads",
     "We would watch if text and buttons move while people read (CLS). That needs a real browser, and our checker only reads the page's code. " + PAGESPEED),
    ("1.4", "How soon the page reacts to a tap",
     "We would time how long the page stays busy before it reacts (TBT). That needs a real browser, and our checker only reads the page's code. " + PAGESPEED),
    ("2.2", "Buttons big enough for a thumb",
     f"We would measure the buttons on a phone screen, but our checker has no screen. {THUMB} and tap every button with your thumb."),
    ("2.3", "Text you can read without zooming",
     f"We would measure the letters on a phone screen, but our checker has no screen. {THUMB} and read a page without zooming in."),
    ("2.5", "The menu on a phone",
     f"We would open the menu on a phone screen, but our checker has no screen. {THUMB}, open the menu and try every line in it."),
    ("2.6", "Filling in your form on a phone",
     f"We would fill in your form on a phone, but our checker has no screen and never sends forms. {THUMB} and send yourself a message."),
    ("3.5b", "Your listing on Google",
     "We would read your Google Business Profile, but this check only reads your website. To check it yourself, search for your business name on Google. "
     "Look at the hours, phone number and photos."),
    ("3.6", "The same name, address and phone number everywhere",
     "We would compare your website with Google, Yelp and other listings, but this check only reads your website. To check it yourself, search for your phone "
     "number and compare what the listings say."),
    ("5.1", "Your Google reviews and star rating",
     "We would read your reviews on Google, but this check only reads your website. To check it yourself, search for your business name on Google."),
    ("5.3", "How new your latest reviews are",
     "We would look for reviews from the last 90 days, but this check only reads your website. To check it yourself, open your Google reviews and sort them by newest."),
    ("5.4", "Whether you answer your reviews",
     "We would look for your replies, but this check only reads your website. To check it yourself, open your Google reviews and see which ones have no answer."),
]

# for a check that had no answer this time: (what we look at, how to look yourself)
LOOK = {
    "1.1": ("We time how long your website takes to start answering.", "To check it yourself, open your homepage on your phone and count the seconds."),
    "1.5": ("We add up the files that your homepage's code asks for.", PAGESPEED),
    "1.6": ("We look for homepage pictures over 500 KB.", "To check it yourself, open your picture library and sort it by size."),
    "1.7": ("We count the files your homepage waits for.", PAGESPEED),
    "2.1": ("We look for the setting that makes a page fit phones.", THUMB + ". If the words are tiny, it is not set up."),
    "2.4": ("We look for a call link, so that people can tap your number.", THUMB + " and tap your number."),
    "3.1": ("We read the title of your homepage.", "To check it yourself, look at the words in the browser tab."),
    "3.2": ("We read the short text your homepage gives to Google.", "To check it yourself, search for your business name and read the text under your link."),
    "3.3": ("We look for one main headline on your homepage.", "To check it yourself, see if the first big words say what you do and where."),
    "3.4": ("We look for business details written for Google in the page's code.", "To check it yourself, ask your web person if Google can read your business details."),
    "3.5-linked": ("We look for a link to your Google listing.", "To check it yourself, look for a map or a Google link on your homepage."),
    "3.7": ("We check that your website opens over a secure connection and that its certificate is valid.",
            "To check it yourself, open your website and click the icon next to the address."),
    "3.8": ("We look for a list of your pages for Google (sitemap).", "To check it yourself, add /sitemap.xml to your website address and see if a list opens."),
    "4.1": ("We look for your phone number near the top of the homepage.", THUMB + " and see if your number shows without scrolling."),
    "4.2": ("We look for a form that people can use to reach you.", "To check it yourself, send yourself a message from your website."),
    "4.3": ("We look for a clear next step on your main pages.", "To check it yourself, open each page and look for a button that says what to do."),
    "4.4": ("We follow your contact link to see if people can reach you there.", "To check it yourself, click your contact link."),
    "4.5": ("We look for words about how fast you answer.", "To check it yourself, look near your phone number."),
    "4.6": ("We look for your opening hours and your address or service area.", "To check it yourself, try to find your hours on your website within ten seconds."),
    "5.2": ("We look for customer reviews on your website.", "To check it yourself, look for words from real customers on your homepage."),
    "6.1": ("We look for words about who runs the business.", "To check it yourself, see if your website shows a name or a face."),
    "6.2": ("We look for your license or insurance.", "To check it yourself, look at the bottom of your homepage."),
    "6.3": ("We look for pictures that come from a stock-photo library.", "You know best if the photos are your own."),
    "6.4": ("We look for links to your social pages.", "To check it yourself, look at the bottom of your homepage."),
    "6.5": ("We look for a guarantee or warranty.", "To check it yourself, look for it on your homepage."),
    "6.6": ("We open the links on your homepage to see if any are broken.", "To check it yourself, click every link on your homepage."),
    "7.1": ("We look for pictures without a description for blind visitors (alt text).", ""),
    "7.2": ("We look for boxes in your forms without a label.", ""),
    "7.3": ("We look at the order of your headings.", ""),
    "7.4": ("We look for the language setting of your page.", ""),
    "7.5": ("We compare the color of the text with the color behind it.", "To check it yourself, read your website on your phone in daylight."),
    "8.1": ("We check if browsers are told to always use your secure address (HSTS).", ""),
    "8.2": ("We look for safety settings your website sends to browsers (security headers).", ""),
    "8.3": ("We read the date your security certificate runs out.", "To check it yourself, click the icon next to your address in the browser and open the certificate."),
    "8.4": ("We check if private files on your website can be opened by anyone.", ""),
    "8.5": ("We look for the list of who may send email for your domain (SPF).", "To check it yourself, ask your email provider."),
    "8.6": ("We look for a rule against fake email in your name (DMARC).", "To check it yourself, ask your email provider."),
    "8.7": ("We look for the key that signs your email as yours (DKIM).", "To check it yourself, ask your email provider if signing is on."),
}


def not_checked(cid, cause):
    """What we would have looked at, why we couldn't, and how the owner can look."""
    cause = plain_cause(cause)
    look, yourself = LOOK.get(cid, ("", ""))
    if cause.startswith("no "):
        return f"There was nothing to check: {cause}."
    said = cause + "." if cause[:1].isupper() else f"We couldn't this time, because {cause}."
    return " ".join(x for x in (look, said, yourself) if x)


# reasons other parts of the checker give in their own words -> an owner's words
CAUSES = {
    "your robots.txt asks robots to stay out": "a file on your website asks robots to stay out (robots.txt asks robots to stay out)",
    "the checkup reached its time or request limit first": "our checker hit its time or request limit first",
    "the run reached its time or request limit before this check finished": "our checker hit its time or request limit before this check finished",
    "its address could not be looked up": "we could not find where that address leads",
    "it forwards too many times": "it sends visitors on too many times",
    "the free check confirms HTTPS but does not inspect the certificate": "the free check does not read the certificate. The secure connection itself works",
    "HTTPS loaded fine; the separate certificate inspection did not complete": "our look at the certificate did not finish. The secure connection itself works",
    "robots.txt or sitemap.xml could not be fetched in this run": "the usual addresses did not answer (robots.txt, sitemap.xml)",
}


def plain_cause(why):
    why = str(why or "").strip().rstrip(".")
    return CAUSES.get(why, why) or "it was not checked in this run"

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
OnlineStore OnlineBusiness PetGroomer HousekeepingService MedicalSpa CateringBusiness ParkingFacility
CatholicChurch BuddhistTemple HinduTemple Mosque Synagogue
EducationalOrganization CollegeOrUniversity ElementarySchool HighSchool MiddleSchool NGO
""".split()}
# other types a page's data often has: only names from these two lists are ever repeated in a report
OTHER_TYPES = {t.lower() for t in """
WebSite WebPage Organization Corporation Person Product ProductGroup Service Offer Event Article NewsArticle BlogPosting Blog
BreadcrumbList FAQPage AboutPage ContactPage CollectionPage ItemPage ProfilePage ItemList SiteNavigationElement WPHeader WPFooter
WPSideBar VideoObject Menu MenuItem Recipe Course JobPosting Brand Thing CreativeWork SearchResultsPage QAPage Question HowTo
Table SoftwareApplication Book Movie MusicGroup PerformingGroup SportsTeam Place Residence Apartment House RealEstateListing
""".split()}


def is_local_business_type(t):
    """True when a JSON-LD @type (str, or "A/B" joined list) is LocalBusiness or a subtype."""
    parts = [x.strip().rsplit("/", 1)[-1].rsplit(":", 1)[-1] for x in str(t).split("/")]
    return any(x.lower() in LOCAL_BUSINESS_TYPES for x in parts if x)


def known_types(types):
    """The types we know, as schema.org spells them. Anyone can write anything into a type, so nothing else is repeated."""
    out = []
    for t in types or []:
        for x in str(t).split("/"):
            x = x.strip().rsplit(":", 1)[-1]
            if x.lower() in LOCAL_BUSINESS_TYPES | OTHER_TYPES and x not in out:
                out.append(x)
    return out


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
            d.get("impact", IMPACT.get(cid, "This is worth fixing.")))


# ---------------------------------------------------------------- what each kind of business needs

KIND_NAMES = {"home": "a home or trade service", "restaurant": "a food business", "shop": "a shop", "salon": "a salon or spa",
              "health": "a health practice", "professional": "a professional service", "church": "a place of worship",
              "school": "a school", "other": "this kind of business"}
# checks that only make sense for some trades. For any other business a "no" is not a fault: the
# check is left out of the grade, and a "yes" still counts for the site.
NEEDED_BY = {"4.5": {"home"}, "6.2": {"home"}, "6.5": {"home"},
             "5.2": {"home", "restaurant", "shop", "salon", "health", "professional", "other", "unknown"}}      # nobody reviews a church
FORM_NEEDED = {"home", "professional", "health", "unknown", "other"}
LIVES_FROM_CALLS = {"home", "health"}        # a missing number is only a big problem for these
WALK_IN = {"restaurant", "shop", "salon", "church", "school", "other"}       # an address is a way to reach them
HOURS_AND_PLACE = {"home", "restaurant", "shop", "salon", "health"}

FORM_ASK = "Please add a short contact form to our website, with a box for a name, a phone number or email, and a message. Then send us a test."
FORM_FIX = {
    "home": _todo("Add a short form to your homepage. Ask for a name, a phone number or email, and what the job is. Then send yourself a test.",
                  "Please add a short form to our homepage: name, phone or email, and what the job is. Then send us a test."),
    "professional": _todo("Add a short form to your website. Ask for a name, a phone number or email, and what they need help with. Then send yourself a test.", FORM_ASK),
    "health": _todo("Add a short form to ask for an appointment, or a link to your online booking page. Then try it yourself.",
                    "Please add a short form to ask for an appointment, or a button that opens our online booking page."),
}
FORM_FIX_ANY = _todo("Add a short form to your homepage or contact page. Ask for a name, a phone number or email, and a message. Then send yourself a test.", FORM_ASK)
FIXES["4.2"] = FIXES["4.2"][:3] + (FORM_FIX_ANY,)
MIN_GRADED = 10          # graded checks that must have an answer before a grade means anything
R_TOO_LITTLE = "too few of our checks got an answer from this website for a fair grade"


# ---------------------------------------------------------------- text that comes from the website itself

ODD_SPACE = re.compile(r"[\s\x00-\x1f\x7f-\x9f]+")
MARKUP = re.compile(r"[*`\[\]<>\\]|_{2,}|~{2,}")
LINKISH = re.compile(r"[a-z][\w+-]*\s*:\s*//+|\b(?:(?:javascript|vbscript|mailto)\s*:|data\s*:\s*\w+/|www\.)", re.I)


def _visible(s):
    """One line, without characters nobody sees (direction switches, zero-width marks, control codes)."""
    s = ODD_SPACE.sub(" ", str("" if s is None else s))
    return "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn"))


def site_text(s, n=70):
    """Words a website wrote, made safe to quote in our sentences. The site can't end our quotation marks, and
    can't start a line, heading, table, link or bold text of its own in the web page, the Markdown or the PDF."""
    s = MARKUP.sub("", _visible(str("" if s is None else s)[:2000]))       # a megabyte title must not cost a minute
    s = LINKISH.sub("", LINKISH.sub("", s))
    s = re.sub(r"[\"\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033\uff02]", "'", s)
    s = re.sub(r"(?<=\w)@(?=\w)", " at ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^(?:[#|>=\- ]|\+(?!\d))+", "", s).strip()                     # "+48 22 555..." is a number, "+ x" a list
    return s if len(s) <= n else s[:n - 3].rstrip() + "..."


def _address(s):
    """An address from a website, with everything that isn't plain address text written as %XX."""
    return re.sub(r"[\s\x00-\x20\x7f-\xa0*`\[\]<>\\\"|{}^]|_{2,}|/{2,}",
                  lambda m: "".join(f"%{b:02X}" for b in m.group(0).encode("utf-8", "replace")),
                  "".join(c for c in str(s) if unicodedata.category(c) not in ("Cf", "Cs", "Co", "Cn")))


def _mb(n):
    return f"{n/1024/1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, round(n/1024))} KB"


def _s(n, one, many=None):
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _short(u, n=70, home=""):
    """An address as the owner knows it: the part after their own name, or the other website's name."""
    try:
        p = urlparse(str(u))
        s = (p.path or "/") + (f"?{p.query}" if p.query else "") if p.netloc else str(u)
        if home and p.hostname and p.hostname != (urlparse(home).hostname or p.hostname):
            s = p.hostname + ("" if s == "/" else s)
    except ValueError:                               # an address no browser could open either
        s = str(u)
    s = _address(s if len(s) <= n else s[:n - 3])
    return s if len(s) <= n else s[:n - 3] + "..."


def _where(f):
    return f.get("where") or "on the pages we read"


# Each function gets (value, facts, kind, evidence) and returns (score or None, what was seen[, overrides]).
# What was seen is one or more full sentences. For a check without an answer it may also be just the reason
# ("the page is not in English"), which not_checked() turns into sentences.

def _unspotted(f, said, title, **more):
    """We looked for words and didn't find any we know. In the free check, the full report still looks elsewhere."""
    if f.get("later"):
        return None, R_FULL_LOOKS
    return None, said + NO_COST, {"suggest": True, "title": title, **more}


def _s_ttfb(v, f, kind, ev):
    if v >= 800 and ev.get("mode") == "light":
        return None, f"it took {v/1000:.2f} seconds this one time. That can be a busy moment, so the full report times it again"
    how = "We timed it once" if f.get("tries", 1) == 1 else f"This is the best of {f['tries']} tries"
    score = 1 if v < 800 else (0 if v >= 1500 else 0.5)
    hops, sent_on = f.get("hops") or 0, f.get("hop_ms") or 0
    way = f" That includes being sent on {_s(hops, 'time')} from one address to the next." if hops and (score < 1 or sent_on >= 300) else ""
    return score, (f"Your website took {v/1000:.2f} seconds to start answering.{way}" + (" Under 0.8 seconds is good." if score < 1 else "")
                   + f" {how}, from one server of ours. Visitors in other places can see a different time.")


def _s_weight(v, f, kind, ev):
    total, late, unknown = v["est_total_bytes"], f.get("late_bytes", 0), f.get("unknown", 0) + f.get("late_unknown", 0)
    n = v["n_resources"]
    said = f"Your homepage loads {'at least ' if f.get('unknown') else ''}{_mb(total)} before anyone scrolls."
    if late or f.get("late_unknown"):
        said += f" {'At least ' if f.get('late_unknown') else ''}{_mb(late)} more loads while people scroll."
    said += f" It uses {_s(n, 'file')} in all."
    if f.get("unknown") or f.get("late_unknown"):
        said += f" We could not see the size of {_s(unknown, 'file')}" + (f", because {plain_cause(f['why'])}." if f.get("why") else ".")
    about = " We don't count fonts, background pictures, or what programs on the page load by themselves."
    if total >= 4 * 1024 * 1024:
        return 0, said + " Under 2 MB is good." + about
    if total >= 2 * 1024 * 1024 or total + late >= 8 * 1024 * 1024:
        return 0.5, said + " Under 2 MB is good." + about
    return (None if unknown else 1), said + about


def _s_images(v, f, kind, ev):
    big, n, unknown = v.get("images_over_500k") or [], v.get("n_images", 0), f.get("unknown", 0)
    if n == 0:
        return None, "no pictures in your homepage's code. We can't see background pictures"
    if big:
        top = max(big, key=lambda i: i.get("bytes") or 0)
        extra = {"severity": "MAJOR"} if sum(i.get("bytes") or 0 for i in big) >= 3 * 1024 * 1024 else {}
        size = f" is {'at least ' if top.get('bytes') == 1024 * 1024 else ''}{_mb(top['bytes'])}" if top.get("bytes") else " is this one"
        return 0, (f"{len(big)} of {_s(n, 'picture')} on your homepage {'is' if len(big) == 1 else 'are'} over 500 KB. "
                   f"The largest{size}: {_short(top.get('url'), home=ev.get('final_url') or '')}"), extra
    if unknown:
        return None, (f"None of the pictures we could check is over 500 KB, but the size of {unknown} of {n} could not be checked"
                      + (f", because {plain_cause(f['why'])}." if f.get("why") else "."))
    return 1, f"None of the {n} pictures on your homepage is over 500 KB." if n > 1 else "The one picture on your homepage is under 500 KB."


def _s_blocking(v, f, kind, ev):
    js, css = v["sync_scripts"], v["blocking_stylesheets"]
    if not js and not css:
        return 1, "Your homepage can show right away. It doesn't wait for other files."
    said = f"Before your homepage can show anything, it loads {_s(js, 'program file')} and {_s(css, 'design file')} (scripts, stylesheets)."
    if js <= 1 and css <= 6:
        return 1, said + " That is a normal number."
    said += " Up to 1 program file and 6 design files is normal."
    return (0, said) if js >= 4 or css >= 16 else (0.5, said, {"severity": "MINOR"})


def _s_viewport(v, f, kind, ev):
    if v:
        return 1, "Your page fits itself to the width of a phone."
    note = str(f.get("note") or "the page has no phone setting (viewport tag)").rstrip(".")
    return 0, note[:1].upper() + note[1:] + "."


def _s_tel(v, f, kind, ev):
    if v:
        return 1, f"We found {_s(len(v), 'call link')} on your homepage."
    if f.get("hidden"):
        return None, "the only call link is in a part of your homepage that is hidden at first, for example a menu that opens on phones"
    if f.get("chat"):
        return None, "your number opens WhatsApp, not a call. That is fine if your customers use it"
    if f.get("phones"):
        return 0, f"Your homepage shows {site_text(f['phones'][0], 30)}, but it isn't a call link. Some phones make plain numbers work by themselves. Others don't." + \
            (" The link behind it has no number in it." if f.get("dead") else "")
    if f.get("dead"):
        return 0, "Your homepage has a call button with no number behind it."
    if f.get("maybe"):
        return None, "your homepage may show a phone number, but it is written in a way our checker doesn't know"
    return 0, "We found no phone number in the words of your homepage, and no call link.", \
        {"severity": "MINOR", "title": "No phone number to tap on your homepage", "fix": _todo(
            "If you take calls, put your phone number on the homepage. In your site editor, add a link to it and pick phone as the kind of link.",
            "Please add our phone number to the homepage as text that starts a call when people tap it (a tel: link).")}


def _wide(s):
    return sum(1 for c in str(s)[:2000] if unicodedata.east_asian_width(c) in "WF")


def _s_title(v, f, kind, ev):
    t, n = v["title"], v["len"]
    said = site_text(t)
    if not n:
        return 0, "Your homepage has no title."
    if f.get("generic") or t.strip().lower() in ("home", "home page", "homepage", "welcome", "untitled"):
        return 0.5, f'Your homepage title is "{said}". It doesn\'t say who you are or what you do.'
    room, cut = n + _wide(t), 30 if _wide(t) > n / 2 else 60         # one Chinese or Japanese character takes the room of two
    if room < 20:
        return 0.5, f'Your homepage title is "{said}". That is only {n} characters. There is room to say what you do and where.'
    if room > 65:
        return 0.5, f'Your homepage title is {n} characters long. Google often cuts titles off after about {cut}. It starts with "{said}".'
    return 1, f'Your homepage title is "{said}". At {n} characters, the length is fine.'


def _s_description(v, f, kind, ev):
    n = v["len"]
    wide = _wide(v.get("description") or "")
    room, most, limit, cut = (n + wide, 100, 120, 100) if wide > n / 2 else (n + wide, 150, 160, 155)
    if not n:
        return 0, "Your homepage gives Google no short text about your business (meta description)."
    if room < 50:
        return 0.5, f"Your short text for Google is only {n} characters. There is room for about {most}."
    if n > limit:
        return 0.5, f"Your short text for Google is {n} characters. Google may cut it off after about {cut}."
    return 1, f"Your homepage gives Google a short text about your business. Its length is fine ({n} characters)."


def _s_h1(v, f, kind, ev):
    n = v["h1_count"]
    if n == 1:
        return 1, "Your homepage has one main headline."
    if not n:
        return 0, "Your homepage has no main headline (H1)."
    names = " and ".join(f'"{site_text(h, 40)}"' for h in (v.get("h1s") or [])[:2])
    return 0.5, f"Your homepage has {n} different main headlines (H1)." + (f" Two of them are {names}." if names and n > 2 else f" They are {names}." if names else "")


def _s_schema(v, f, kind, ev):
    known = known_types(v)
    local = [t for t in known if is_local_business_type(t)]
    if local:
        return 1, f"The page's code tells Google what kind of business you are ({', '.join(local[:3])}). We only looked at the kind, not at whether the other details are right."
    if v:
        what = f"some data for Google ({', '.join(known[:4])})" if known else "some data for Google, of a kind we don't know"
        return 0.5, f"The page's code has {what}. None of it says that you are a local business."
    if f.get("unreadable"):
        return 0, "The page's code has data for Google, but a typing mistake in it makes it unreadable."
    return 0, "We found no business details for Google in the page's code."


def _s_maps(v, f, kind, ev):
    return (1, "Your homepage links to Google Maps or your Google listing." if f.get("how") != "map" else "Your homepage shows a Google map.") if v \
        else (0, "We found no link to Google Maps or to your Google listing on your homepage.")


NO_SECURE_STEP = "Your old address doesn't lead to a secure one (https)"


def _s_https(v, f, kind, ev):
    err = ev.get("https_error")
    if v.get("https"):
        if v.get("cert") and v["cert"].get("valid"):
            return 1, "Your website opens over a secure connection (https), and its certificate is valid."
        return None, "Your website opens over a secure connection, but our look at its certificate did not finish."
    cert = {"expired": "Your website's security certificate has expired. Browsers warn people who open your secure address.",
            "wrong name": "Your website's security certificate was made for another address. Browsers warn people who open your secure address.",
            "unverified": "We could not confirm your website's security certificate. Some browsers may warn people who open your secure address."}
    if err in cert:
        title, warned, fix = {
            "expired": ("Your security certificate has expired", "People who open your secure address see a full-page warning instead of your website. Many turn back there.",
                        _todo("Call or write to your website host today. Ask them to renew the certificate and to make it renew by itself from now on.",
                              "Our security certificate has expired. Please renew it today and turn on automatic renewal (SSL certificate).")),
            "wrong name": ("Your security certificate is for another address", "People who open your secure address see a full-page warning instead of your website. Many turn back there.",
                           _todo("Call or write to your website host today. Ask them for a certificate for your exact address, with and without www.",
                                 "Our security certificate is made for another address. Please install one for our own name, with and without www (SSL certificate).")),
            "unverified": ("Your security certificate could not be confirmed", "Some browsers and apps may show a warning instead of your website. Others may open it.",
                           _todo("Open your secure address on two or three phones and computers. If one of them warns you, ask your website host to reinstall the certificate.",
                                 "Some programs can't confirm our security certificate. Please reinstall it together with the certificates it depends on (SSL certificate chain).")),
        }[err]
        return 0, cert[err], {"severity": "MAJOR" if err == "unverified" else "CRITICAL", "title": title, "effort": _host("15 minutes"), "impact": warned, "fix": fix}
    if f.get("https_works"):
        return 0.5, "Your website has a secure address, and it works. But people who use the old address are not sent on to it (http to https).", \
            {"severity": "MINOR", "title": NO_SECURE_STEP, "effort": _host("15 minutes"),
             "impact": 'People who use the old address see "Not secure" in their browser, even though you have a secure one.',
             "fix": _todo("Look in your hosting settings for an option that forces the secure address, and turn it on.",
                          "Please send every visitor of our old address on to the secure one (force https, 301 redirect).")}
    if ev.get("mode") == "light" and not err and str(f.get("given") or "").lower().startswith("http://"):
        # three addresses and no more: whether a secure one works too is for the full report to say
        return 0.5, ("The address you typed opened without a secure connection, and did not send us on to a secure one (http, not https). "
                     "The free check doesn't try the secure address itself. The full report does."), \
            {"severity": "MINOR", "title": NO_SECURE_STEP, "effort": _host("15 minutes"), "impact": 'People who use this address see "Not secure" in their browser.'}
    if err or f.get("https_works") is False:
        return 0, "Your website only opened without a secure connection (http). Its secure address did not work when we tried it (https)."
    return 0, "Your website opened without a secure connection, and did not switch to one (http, not https)."


def _s_found(v, f, kind, ev):
    """3.8: may search engines come in, and do they get a sitemap?"""
    if f.get("blocked"):
        by = "A file on your website tells Google to stay away from your homepage (robots.txt)." if "robots.txt" in f["blocked"] else \
            "A setting on your homepage tells Google not to list it (noindex)."
        return 0, by, {"severity": "CRITICAL", "title": "Your website tells Google to stay away", "effort": _web("15 minutes"),
                       "impact": "While this is on, people who search on Google may not find your website at all.",
                       "fix": _todo("If you want to be found, turn this off. Look in the search settings of your site builder for an option that hides the site "
                                    "from search engines.",
                                    "Our website tells Google to stay away. Please turn that off (robots.txt rule or noindex tag).")}
    r, s, named = v["robots"], v["sitemap_xml"], f.get("named") or []
    if f.get("found") or s == 200:
        return 1, "We found a list of your pages for Google (sitemap)" + (f" at {_short(f['found'])}" if f.get("found") else "") + "."
    if named:
        return 1, f"Your website names a list of your pages for Google (sitemap) at {_short(named[0])}. We did not open it."
    if f.get("robots_why"):
        return None, f"{f['robots_why']}. Google may stay away from a website for as long as that file gives an error"
    if f.get("skipped"):
        return None, plain_cause("your robots.txt asks robots to stay out")
    if s is None or (isinstance(s, int) and s not in (404, 410) and s >= 400):
        return None, "the usual address did not open (sitemap.xml)"
    if r is None or (isinstance(r, int) and r not in (404, 410) and r >= 400):
        return None, "the usual address has none, and we were not allowed to read the file that may name another (robots.txt)"
    if f.get("light"):
        return None, "the free check looks at one usual address only, and there was no list there. The full report looks at more"
    return 0.5, "We found no list of your pages for Google at the usual addresses (sitemap)."


def _s_phone_top(v, f, kind, ev):
    num = site_text((v.get("sample") or [""])[0], 30)
    if v["phone_in_header_or_hero"]:
        return 1, f"Your phone number is near the top of your homepage: {num}" if num else "There is a call button near the top of your homepage."
    if f.get("elsewhere"):
        return 0.5, (f"Your homepage shows {num or 'a call link'}, but further down. We go by the order of the page's code, so look at it on your phone to be sure."), \
            {"title": "Your phone number isn't near the top of the page", "severity": "MAJOR" if kind == "home" else "MINOR"}
    if f.get("hidden"):
        return None, "the only call link is in a part of your homepage that is hidden at first, for example a menu that opens on phones"
    if f.get("maybe"):
        return None, "your homepage may show a phone number, but it is written in a way our checker doesn't know"
    said = "We found no phone number in the words of your homepage. We can't read one that is inside a picture."
    if not f:
        return 0, said
    if_calls = _todo("If you take calls, put your phone number at the top of the homepage. Type it as text, not inside a picture.",
                     "Please put our phone number at the top of every page, as text people can tap to call (a tel: link).")
    if kind in LIVES_FROM_CALLS:
        # the free check doesn't open the page that may have the number
        return (0, said, {"severity": "MAJOR", "fix": if_calls}) if f.get("other_ways") or f.get("later") else (0, said)
    another = f.get("other_ways") or f.get("later") or (kind in WALK_IN and f.get("address"))
    return 0, said, {"severity": "MINOR" if another else "MAJOR", "fix": if_calls}


def _s_form(v, f, kind, ev):
    if not f:                                        # evidence without the newer facts
        if not v["n_forms"]:
            return 0, "We found no form on your homepage."
        best = max(sum(1 for x in fm["fields"] if x and re.search(r"(name|phone|tel|message)", str(x), re.I)) for fm in v["forms"])
        return (1 if best >= 3 else 0.5), f"Your homepage has {_s(v['n_forms'], 'form')}. The best one asks for {best} of these 3: name, phone and message."
    if "contact" in f["kinds"]:
        return 1, "Your homepage has a form people can fill in to reach you. We never send forms, so send yourself a test now and then."
    if f.get("service"):
        return 1, f"Your homepage has a form or booking tool from {site_text(f['service'], 40)}. We can't see inside it."
    if f.get("booking"):
        return 1, f"Your homepage links to your page on {site_text(f['booking'], 40)}."
    if f.get("elsewhere"):
        return 1, f"There is a form on {_short(f['elsewhere'])}, one click from your homepage."
    c = f.get("contact") or {}
    only = {"signup": "a sign-up box that only takes an email address", "search": "a search box", "login": "a login box",
            "empty": "an empty form with no boxes to fill in", "shop": "shop buttons", "other": "a form that doesn't ask how to reach the visitor",
            "comment": "a box for comments", "review": "a box for reviews", "job": "a form for job applications", "unclear": "a form whose code doesn't say what it asks for"}
    seen = [only[k] for k in dict.fromkeys(f["kinds"]) if k in only]
    seen = f" We only saw {seen[0]}." if seen else ""
    if f.get("frame"):
        return None, "Your homepage shows a frame from another website that may hold a form, and we can't look inside it."
    if f.get("drawn") or c.get("drawn"):
        return None, "Your website has a place where a program may show a form or a chat window, and our checker can't see what it shows."
    if kind not in FORM_NEEDED:
        return None, f"We found no contact form. That is normal for {KIND_NAMES.get(kind, 'this kind of business')}, so it isn't counted."
    if c.get("state") == "unread":
        return None, "There is no form on your homepage. Another page may have one, but this check didn't open your other pages."
    if c.get("state") == "unsure" or c.get("limited") or c.get("frame"):
        why = c.get("why") or (c.get("limited") or {}).get("reason") or "it shows a frame from another website"
        return None, f"There is no form on your homepage, and your contact page could not be checked. The reason: {plain_cause(why)}."
    if c.get("state") == "outside":
        return None, "There is no form on your homepage. Your contact link goes to another website, and we did not open that."
    where = "on your homepage or your contact page" if c.get("state") == "ok" else "on your homepage"
    reach = f.get("phone") or f.get("mail")
    extra = {"severity": ("MAJOR" if kind in ("home", "professional") else "MINOR") if reach else "CRITICAL",
             "fix": FORM_FIX.get(kind, FORM_FIX_ANY)}
    return 0, f"We found no form {where} that people can use to reach you.{seen}", extra


def _s_cta(v, f, kind, ev):
    pages, good = v["pages_checked"], v["pages_with_cta"]
    if not pages:
        return None, "no links to other pages on your homepage"
    n = f.get("judged", len(pages))
    if not n:
        return None, "none of the pages your homepage links to could be read"
    ratio = len(good) / n
    bad = [p for p in pages if p not in good]
    who = f"We read {_s(n, 'page')}. " + (f"{len(good) or 'None'} of them {'has' if len(good) == 1 else 'have'}" if n > 1 else "It has" if good else "It doesn't have")
    said = f"{who} a clear next step, such as a button, a form, or a phone or email link."
    if ratio >= 0.8:
        return 1, said
    if n == len(pages) and bad:
        said += f" This page doesn't: {_short(bad[0], 50)}"
    return _unspotted(f, said, "We didn't spot a clear next step on " + ("some of your pages" if ratio > 0 else "your other pages" if n > 1 else "your other page"))


def _s_path(v, f, kind, ev):
    c = f.get("contact") or {}
    if not f:
        if not v["contact_links"]:
            return 0, "We found no contact link on your homepage."
        return (1, f"Your contact link leads to {_short(v['contact_links'][0])}, which has a form or call link.") if v["form_or_tel_on_target"] \
            else (0, f"Your contact link leads to {_short(v['contact_links'][0])}. We found no form or call link there.")
    ways = [w for w, k in (("a form", "home_form"), ("a call link", "home_tel"), ("an email address", "home_mail"),
                                 ("a phone number", "home_phone")) if f.get(k)][:2]
    if c.get("state") == "gone":
        return 0, f"Your contact link leads to {_short(c['target'])}, and that page is missing (page not found).", \
            {**({} if ways or f.get("hidden") else {"severity": "CRITICAL"}), "title": "Your contact link leads to a missing page", "fix": _todo(
                "Click the contact link on your homepage to see it. Then point it at your real contact page, or put that page back.",
                "The contact link on our homepage leads to a missing page. Please point it at the right page or put the page back.")}
    if c.get("ok"):
        return 1, f"Your contact link leads to {_short(c['target'])}, where people can reach you."
    if c.get("state") == "service":
        return 1, f"Your homepage links to your page on {site_text(c['service'], 40)}."
    if ways:
        return 1, f"People can reach you straight from your homepage. It has {' and '.join(ways)}."
    if c.get("state") == "unsure":
        return None, f"Your contact page {_short(c['target'])} could not be checked. The reason: {plain_cause(c.get('why'))}."
    if c.get("state") == "outside":
        return None, "Your contact link goes to another website, and we did not open that."
    if c.get("limited") or c.get("frame"):
        why = (c.get("limited") or {}).get("reason") or "it shows a frame from another website"
        return None, f"Your contact page could not be checked. The reason: {plain_cause(why)}."
    if c.get("state") == "ok":
        return 0, f"Your contact link leads to {_short(c['target'])}. We found no form, phone number or email address there.", \
            {"title": "Your contact page gives no way to reach you", "fix": _todo(
                "Open your contact page and add your phone number, your email address or a short form. Then try it yourself.",
                "Please add our phone number, email address and a short form to our contact page.")}
    said, n = "We found no contact link, form, phone number or email address on your homepage", f.get("read", 0)
    if kind in WALK_IN and f.get("address"):
        return None, f"{said}. Your address is there, and that can be enough for a place that people walk into. So it isn't counted."
    if f.get("hidden"):
        return None, "one of your pages may show a form or a chat window that our checker can't see"
    if f.get("unread"):                              # the way there may have a name we don't know
        return _unspotted(f, said.replace("found no", "didn't spot a") + ".", "We didn't spot a way to get in touch on your homepage", severity="MINOR")
    return 0, said + (f", and none on the {f'{n} other pages' if n > 1 else 'other page'} we read." if n else ", and no other pages."), \
        {"severity": "CRITICAL", "title": f"No way to get in touch on your {'website' if n else 'homepage'}"}


def _s_response(v, f, kind, ev):
    return (1, "Your website says how fast you answer or come out.") if v else \
        _unspotted(f, f"We didn't spot anything about how fast you answer {_where(f)}.", "We didn't spot how fast you answer")


def _s_hours(v, f, kind, ev):
    h, a, addr = v["hours_stated"], v["service_area_stated"], f.get("address", False)
    if kind is None:
        place, what = a, "service area"
    elif kind == "home":
        place, what = a, "service area"
    else:
        place, what = a or addr, "address"
    said = f"Opening hours: {'found' if h else 'not spotted'}. {what.capitalize()}: {'found' if place else 'not spotted'}. We looked {_where(f)}."
    if not h and f.get("hours_link") and (place or kind not in HOURS_AND_PLACE):
        return None, "Your homepage links to a page about your hours, and this check could not confirm them."
    if kind is not None and kind not in HOURS_AND_PLACE:
        return (1, said) if h or place else _unspotted(f, said, "We didn't spot your hours or location", fix=_todo(
            f"{LOOK_FIRST} If not, say when people can reach you, and where you are or which area you cover. Use text, not a picture.",
            "Please add our hours and our location to the website, as text. We will send you the details."))
    if h and place:
        return 1, said
    if kind == "home":
        fix = _todo(f"{LOOK_FIRST} If not, write your opening hours and the towns you serve on your website. Use text, not a picture.",
                    "Please add our opening hours and the towns we serve to the website, as text. We will send you both.")
    else:
        fix = _todo(f"{LOOK_FIRST} If not, write your opening hours and your address on your website. Use text, not a picture.",
                    "Please add our opening hours and our address to the website, as text. We will send you both.")
    title = "We didn't spot your " + ("opening hours" if place else what if h else f"hours or {what}")
    extra = {"fix": fix} if kind else {}
    if kind and kind != "home":
        extra["impact"] = "People want to know when you are open and where to find you before they set out."
    return _unspotted(f, said + " We can't read hours inside a picture." * (not h), title, **extra)


def _s_reviews(v, f, kind, ev):
    if not v and f.get("drawn"):
        return None, "your website has a headline for reviews with nothing under it in the page's code. A program may fill it in, and our checker can't see that"
    return (1, "Your website shows customer reviews or links to them.") if v else \
        _unspotted(f, f"We didn't spot customer reviews {_where(f)}.", "We didn't spot customer reviews on your website")


def _s_about(v, f, kind, ev):
    return (1, "Your website says who is behind the business.") if v else \
        _unspotted(f, f"We didn't spot who runs the business {_where(f)}.", "We didn't spot who runs the business")


def _s_license(v, f, kind, ev):
    if v:
        return 1, "Your website mentions a license, insurance or bonding."
    return _unspotted(f, f"We didn't spot words about a license or insurance {_where(f)}.", "We didn't spot a license or insurance")


def _s_stock(v, f, kind, ev):
    stock = v.get("known_stock_urls") or []
    if stock:
        return 0, (f"{_s(len(stock), 'picture')} on your homepage {'seems' if len(stock) == 1 else 'seem'} to come from a stock-photo library, going by the name. "
                   f"One of them: {_short(stock[0])}")
    if not v["n_images"]:
        return None, "no pictures on your homepage"
    return None, "Nothing marks your pictures as stock photos, but we can't prove that they are your own."


def _s_social(v, f, kind, ev):
    return (1, f"Your homepage links to: {', '.join(site_text(k, 40) for k in v)}.") if v else (0, "We found no links to social pages on your homepage.")


def _s_guarantee(v, f, kind, ev):
    return (1, "Your website mentions a guarantee or warranty.") if v else \
        _unspotted(f, f"We didn't spot a guarantee or warranty {_where(f)}.", "We didn't spot a guarantee or warranty")


def _s_links(v, f, kind, ev):
    broken, home = v["broken"], ev.get("final_url") or ""
    lost = [b for b in broken if b.get("kind")]
    dead = [b for b in broken if not b.get("kind")]
    total, picked, outside = f.get("total", v["checked"]), f.get("picked", v["checked"]), f.get("outside_opened", 0)
    did = f"We opened {_s(v['checked'], 'link')}"
    if f:
        did = (f"We opened {'all ' if total == v['checked'] > 1 else str(v['checked']) + ' of ' if total != v['checked'] else ''}"
               f"{'the ' if total != v['checked'] else ''}{_s(total, 'link')} to your own pages on your homepage") if total else \
            "Your homepage has no links to other pages of your own"
    if outside:
        did += f", and {outside} to other websites" if total or not f else f". We opened {_s(outside, 'link')} to other websites"
    did += "."
    if f.get("left_alone"):
        did += f" We left alone {_s(f['left_alone'], 'link')} that would fill a cart or log someone out."
    unsure = f.get("unsure") or []
    if broken:
        if dead:
            b = dead[0]
            words = {404: "page not found", 410: "page removed"}.get(b["status"], b["status"])
            did += (f" {_s(len(dead), 'link')} {'leads' if len(dead) == 1 else 'lead'} nowhere. {'It is' if len(dead) == 1 else 'One of them is'} "
                    f"{_short(b['url'], home=home)} ({words}).")
        if lost:
            did += (f" {_s(len(lost), 'picture or file', 'pictures or files')} on the page {'is' if len(lost) == 1 else 'are'} missing. "
                    f"{'It is' if len(lost) == 1 else 'One of them is'} {_short(lost[0]['url'], home=home)}.")
        site = home.split("/")[2:3]
        own = lost or any(site == str(b["url"]).split("/")[2:3] for b in dead) or not f
        name = _short((dead or lost)[0]["url"], home=home)
        return 0, did, {**({} if own else {"severity": "MINOR"}), "fix": _todo(
            "Try it yourself first: click through your homepage. Then point the link at the right page, or take the link away. Put back any missing picture.",
            f"Please fix or remove the broken links and missing files on our homepage, for example {name} (404 errors).")}
    mine = [u for u in unsure if u.get("own", True)]
    others = [u for u in unsure if not u.get("own", True)]
    shut = [u for u in mine if u.get("robots") or "robots.txt" in str(u["why"])]
    if f and not v["checked"] and not outside:
        return None, ("None of the links could be checked. The reason: " + plain_cause(unsure[0]["why"]) + ".") if unsure else "no links to check on your homepage"
    down = [u for u in mine if u["down"]]
    if down:
        return None, (f"{did} None of these is broken. But {_s(len(down), 'other link')} did not answer properly when we tried, "
                      f"for example {_short(down[0]['url'], home=home)}. The reason: {plain_cause(down[0]['why'])}. Open {'it' if len(down) == 1 else 'them'} yourself to be sure.")
    # a page that asks for a login is there; one we never got to ask about may not be. Pages that the owner keeps
    # robots out of (a cart, a filtered list) are their own choice, unless that is half of the website.
    unasked = [u for u in mine if not u.get("there") and u not in shut]
    if unasked and len(unasked) > 0.2 * picked:
        return None, f"{did} None of these is broken. But {_s(len(unasked), 'link')} could not be checked. The reason: {plain_cause(unasked[0]['why'])}."
    if shut and len(shut) >= 0.5 * max(picked, 1):
        return None, f"{did} None of these is broken. But {_s(len(shut), 'link')} could not be checked. The reason: {plain_cause(shut[0]['why'])}."
    said = f"{did} None is broken."
    if shut:
        said += f" We left out {_s(len(shut), 'link')} to pages that you ask robots to stay out of (robots.txt)."
    rest = [u for u in mine if u not in shut]
    if rest:
        said += f" {_s(len(rest), 'link')} to your own pages could not be checked. The reason: {plain_cause(rest[0]['why'])}."
    if others:
        said += (f" {_s(len(others), 'link')} to {'another website' if len(others) == 1 else 'other websites'} could not be checked, for example "
                 f"{_short(others[0]['url'], 40, home=home)}. The reason: {plain_cause(others[0]['why'])}.")
    return 1, said


SCORERS = {"1.1": _s_ttfb, "1.5": _s_weight, "1.6": _s_images, "1.7": _s_blocking, "2.1": _s_viewport, "2.4": _s_tel, "3.1": _s_title,
           "3.2": _s_description, "3.3": _s_h1, "3.4": _s_schema, "3.5-linked": _s_maps, "3.7": _s_https, "3.8": _s_found,
           "4.1": _s_phone_top, "4.2": _s_form, "4.3": _s_cta, "4.4": _s_path, "4.5": _s_response, "4.6": _s_hours, "5.2": _s_reviews,
           "6.1": _s_about, "6.2": _s_license, "6.3": _s_stock, "6.4": _s_social, "6.5": _s_guarantee, "6.6": _s_links}


LANGUAGES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian", "pt": "Portuguese", "pl": "Polish", "nl": "Dutch", "ru": "Russian", "uk": "Ukrainian",
             "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "vi": "Vietnamese", "tl": "Tagalog", "fil": "Filipino", "ar": "Arabic", "he": "Hebrew", "hi": "Hindi", "ur": "Urdu", "fa": "Persian",
             "gu": "Gujarati", "pa": "Punjabi", "ta": "Tamil", "te": "Telugu", "tr": "Turkish", "el": "Greek", "cs": "Czech", "sk": "Slovak", "ro": "Romanian", "hu": "Hungarian", "bg": "Bulgarian",
             "lt": "Lithuanian", "lv": "Latvian", "et": "Estonian", "sv": "Swedish", "da": "Danish", "no": "Norwegian", "nb": "Norwegian", "nn": "Norwegian", "fi": "Finnish", "ga": "Irish", "cy": "Welsh",
             "ht": "Haitian Creole", "th": "Thai", "id": "Indonesian", "ms": "Malay", "sr": "Serbian", "hr": "Croatian", "sl": "Slovenian", "sq": "Albanian", "am": "Amharic", "so": "Somali", "sw": "Swahili"}

# ---------------------------------------------------------------- the grade can't be better than the worst open problem

GRADES = (("A", 90), ("B", 75), ("C", 60), ("D", 40), ("F", 0))
WEIGHTY = {"3.7", "4.4", "8.3"}                      # with these open and important, no A: the connection, the way to reach the owner, the certificate


def grade_of(total):
    return next(g for g, least in GRADES if total >= least)


def holds_down(checks):
    """(best grade, highest score, [(check id, title)]) while a problem that matters more than its points is open, or None.
    One rule for the free check and the paid report, and for graded and ungraded areas alike: with anything urgent open a C is the best
    there is. With no secure connection, a dead way to get in touch or a certificate that is about to run out it is a B."""
    fails = [(c, advice(c, d)) for c, d in split_results(checks)[0]]
    for sev, among, best in (("CRITICAL", None, "C"), ("MAJOR", WEIGHTY, "B")):
        found = [(a[0], a[2], (c, a[1])) for c, a in fails if a[0] == sev and (among is None or c in among)]
        if found:
            above = min(least for _g, least in GRADES if least > dict(GRADES)[best])
            return best, above - 1, first_things(found, len(found))
    return None


def grade_line(grade, raw, held):
    """The one sentence or two beside the grade. raw is what the points alone add up to."""
    if not held or grade in ("D", "F"):
        return GRADE_LINES[grade]
    best, most, problems = held
    first, n, word = problems[0][1], len(problems), "urgent" if best == "C" else "important"
    if raw <= most:
        return f"{GRADE_LINES[grade]} Start with this one: {first}."
    return (f"Our checks add up to {raw} out of 100. " +
            (f"But one {word} problem holds your grade down: {first}. Until it is fixed" if n == 1 else
             f"But {n} {word} problems hold your grade down. The first one: {first}. Until they are fixed") + f", we give no more than a {best}.")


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
            res[cid] = {"score": None, "why": not_checked(cid, "the result of this check is missing")}
            continue
        if (isinstance(c, dict) and c.get("status") == "NOT_MEASURED") or v is None:
            res[cid] = {"score": None, "why": not_checked(cid, c.get("note"))}
            continue
        if cid in SCORERS:
            facts = dict(c.get("facts") or {})
            if cid == "2.1":
                facts["note"] = c.get("note")
            out = SCORERS[cid](v, facts, kind, ev)
            val, why, extra = out if len(out) == 3 else (*out, {})
            suggest = val is None and bool(extra.get("suggest"))
            if suggest or (val is not None and val < 1):
                if kind is not None and kind not in NEEDED_BY.get(cid, {kind}):
                    val, extra, suggest = None, {}, False
                    why = why.replace(NO_COST, "")
                    why = (f"{why} That is normal for {KIND_NAMES[kind]}, so it isn't counted." if kind in KIND_NAMES else
                           f"{why} But not every business needs one, and we couldn't tell what kind of business this is. So it isn't counted.")
                elif limited and cid in ("2.1", "3.1", "3.2"):       # the page may fill this in after it loads
                    val, extra, why = None, {}, limited["reason"]
            if suggest and not limited:
                put(cid, None, why, suggest=True, **{k: x for k, x in extra.items() if x and k != "suggest"})
                continue
            if val is None:
                extra = {}
                if "isn't counted" not in why:
                    why = not_checked(cid, why)
            put(cid, val, why, **{k: x for k, x in extra.items() if x})
            continue
        if cid == "7.1":
            n, miss = v["n_images"], v["missing_alt"]
            put(cid, 1 if miss == 0 else (0.5 if miss <= 0.2 * n else 0),
                f"{miss} of {_s(n, 'picture')} on your homepage {'has' if miss == 1 else 'have'} no description (alt text)." if miss else
                "Every picture on your homepage has a description, or is marked as decoration.")
        elif cid == "7.2":
            n, un = v["n_fields"], v["unlabeled"]
            ex = f" In the code they are called: {', '.join(site_text(x, 40) for x in v['examples'])}." if un and v.get("examples") else ""
            if un and v.get("placeholder"):
                ex += f" {v['placeholder']} of them only {'has' if v['placeholder'] == 1 else 'have'} gray text inside the box. That text goes away when people type, and not all software reads it."
            put(cid, 1 if un == 0 else (0.5 if un * 2 <= n else 0),
                f"{un} of {_s(n, 'box', 'boxes')} in the forms on your homepage {'has' if un == 1 else 'have'} no label that software can read.{ex}" if un else
                "Every box in the forms on your homepage has a label.")
        elif cid == "7.3":
            if not v["n_headings"]:
                put(cid, 0, "Your homepage has no headings.")
            elif v["n_skips"]:
                skip = re.sub(r"h([1-6])", r"level \1", v["skips"][0])
                put(cid, 0.5, f"Your homepage has {_s(v['n_headings'], 'heading')}. A level is skipped {_s(v['n_skips'], 'time')}, for example from {skip}.")
            else:
                put(cid, 1, f"Your homepage has {_s(v['n_headings'], 'heading')}, and no level is skipped.")
        elif cid == "7.4" and limited and not v["valid"]:
            put(cid, None, not_checked(cid, limited["reason"]))
        elif cid == "7.4":
            name = LANGUAGES.get(str(v["lang"]).lower().split("-")[0])
            put(cid, 1 if v["valid"] else 0, (f"Your website says that it is in {name}." if name else f'Your website names its language with the code "{site_text(v["lang"], 20)}".') if v["valid"] else
                ("We found no language setting on your homepage." if not v["lang"] else f'Your website gives "{site_text(v["lang"], 20)}" as its language, and that is not a valid code.'))
        elif cid == "7.5":
            n, b3, b45 = v["n_pairs"], v["below_3"], v["below_4_5"]
            worst = f" The palest has a contrast of {v['examples'][0]['ratio']} to 1. Normal text needs 4.5 to 1." if v.get("examples") else ""
            put(cid, 0 if b3 else (0.5 if b45 else 1),
                f"We could check {_s(n, 'piece')} of text. {b45 or 'None'} {'is' if b45 < 2 else 'are'} too pale to read easily.{worst} "
                "We can't see colors that are set in the design files (stylesheets).")
        elif cid == "8.1":
            tech = "(Strict-Transport-Security)"
            if not v["present"]:
                put(cid, 0, f"Your website doesn't tell browsers to always use your secure address {tech}.")
            elif not v["max_age"]:
                put(cid, 0, f"Your website has this setting, but its time is 0 or missing. That switches it off {tech}.")
            elif (v["max_age"] or 0) < 15552000:
                put(cid, 0.5, f"Your website tells browsers to use your secure address, but only for {_s(v['max_age'] // 86400, 'day')} {tech}. Six months or more is good.")
            else:
                put(cid, 1, f"Your website tells browsers to always use your secure address {tech}.")
        elif cid == "8.2":
            n = len(v["present"])
            put(cid, 1 if n == 4 else (0.5 if n >= 2 else 0),
                f"Your website has {n} of the 4 safety settings we look for." + (f" Missing: {len(v['missing'])} ({', '.join(v['missing'])})." if v["missing"] else ""),
                **({"impact": " ".join(HEADER_DOES[h] for h in v["missing"] if h in HEADER_DOES) + " Without them your website still works.", "fix": _todo("This is a job for your web person or your website host. Forward them the message below.",
                                 f"Please add the missing safety settings to our website, and test it afterwards ({', '.join(v['missing'])}).")} if v["missing"] else {}))
        elif cid == "8.3":
            d, share, life = v["days_left"], v.get("left_share"), v.get("lifetime_days")
            if share is None:                    # no issue date: assume a common 90-day certificate
                share = d / 90
            # a quarter of its own life left means automatic renewal should already have happened
            late = share < 0.25 and d < 30
            put(cid, 0 if (late and d < 7) else (0.5 if late else 1),
                f"Your security certificate runs out in {_s(d, 'day')}, on {v['expires'][:10]}." + (f" It was made for {_s(life, 'day')}." if life else "")
                + (" One that renews by itself would be new by now." if late else ""))
        elif cid == "8.4":
            ex = v["exposed"]
            put(cid, 0 if ex else 1, (f"{_s(len(ex), 'private file')} answered as if anyone can open {'it' if len(ex) == 1 else 'them'} ({', '.join(e['path'] for e in ex)}). "
                                      "We did not open the contents, so please check.") if ex else
                f"The private files we asked for are not open to the public ({', '.join(v['checked'])}).")
        elif cid == "8.5":
            dom = site_text(v["domain"], 80)
            if not v["count"]:
                put(cid, 0, f"We found no list of who may send email for {dom} (SPF).")
            elif v["count"] > 1:
                put(cid, 0.5, f"We found {v['count']} lists of who may send email for {dom}. Only one is allowed, so mail services may ignore them all (SPF).")
            elif v["all"] in ("+all", "all"):
                put(cid, 0.5, f"The list of who may send email for {dom} ends in a way that lets anyone send as you (SPF, {v['all']}).")
            elif not v["all"] and v.get("redirect"):
                put(cid, 1, f"There is a list of who may send email for {dom}. It points to another list, and we did not open that one (SPF, redirect).")
            elif not v["all"]:
                put(cid, 0.5, f"The list of who may send email for {dom} has no ending, so it does not say what to do with other senders (SPF, no all at the end).")
            elif (v.get("lookups") or 0) > 10:
                put(cid, 0.5, f"The list of who may send email for {dom} asks mail services to look up {v['lookups']} other names. The limit is 10, so they may treat the whole list as broken (SPF).")
            elif v["all"] == "?all":
                put(cid, 0.5, f"The list of who may send email for {dom} does not say what to do with other senders (SPF, ?all).")
            else:
                put(cid, 1, f"There is a list of who may send email for {dom} (SPF" + (f", ending in {v['all']}" if v["all"] else "") + ").")
        elif cid == "8.6":
            dom = site_text(v["domain"], 80)
            if not v["count"]:
                put(cid, 0, f"We found no rule against fake email for {dom} (DMARC).")
            elif v["count"] > 1:
                put(cid, 0, f"We found {v['count']} rules against fake email for {dom}. Only one is allowed, so mail services ignore them all (DMARC).",
                    title="Your rules against fake email cancel each other out (DMARC)", fix=_todo(
                        "Log in where you bought your website name and open the domain settings. Keep the rule your email provider gave you and delete the others.",
                        "Our domain has more than one rule for fake email. Please keep the right one and delete the rest (DMARC records at _dmarc)."))
            elif v["policy"] in ("quarantine", "reject"):
                put(cid, 1, f"There is a rule against fake email for {dom}. It asks mail services to {'send it to spam' if v['policy'] == 'quarantine' else 'turn it away'} (DMARC, {v['policy']}).")
            elif v["policy"] == "none":
                put(cid, 0.5, f"There is a rule against fake email for {dom}, but it only watches and stops nothing (DMARC, p=none).")
            else:
                put(cid, 0.5, f"There is a rule against fake email for {dom}, but it doesn't say what to do with it in words mail services know. So it stops nothing (DMARC, p=).",
                    title="Your rule against fake email stops nothing (DMARC)")
        elif cid == "8.7":
            put(cid, 1, f"We found the key that signs your email as yours (DKIM, under the name {v['selector']}).")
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
    raw = round(sum(c["score"] * c["weight"] for c in measured) / wsum)
    held = holds_down(res)
    total = min(raw, held[1]) if held else raw       # the number and the letter always say the same
    grade = grade_of(total)
    return {"categories": cats, "sections": sections, "total": total, "grade": grade, "grade_line": grade_line(grade, raw, held), "check_scores": res, "limited": None}

CAT_LINES = {
    "Speed": "How fast your homepage answers and loads.",
    "Mobile": "Whether your website is ready for people on a phone.",
    "Basics for Google": "What your website tells Google about you.",
    "Easy to reach": "Whether people can quickly call, write or find you.",
    "Reviews": "Whether your website shows what customers say.",
    "Trust": "Whether your website shows who you are and that it is looked after.",
}

# Why it matters to a customer of theirs. General and honest: no statistics, no invented numbers, no promises.
IMPACT = {
    "1.1": "Nothing can show until your website answers. On a phone, a long wait makes some people go back and try someone else.",
    "1.5": "All of this has to arrive before the page is fully there. On phone data that is slow, and some people won't wait.",
    "1.6": "Big photos are often the slowest part of a page. They are also one of the easiest things to fix.",
    "1.7": "Until these files arrive, visitors may look at an empty page.",
    "2.1": "Phones show a tiny copy of the desktop page. People have to pinch and zoom to read it.",
    "2.4": "Someone on a phone wants to tap and call. If they have to copy the number by hand, some won't bother.",
    "3.1": "The title is usually the headline of your link on Google. A clear one tells people that they found the right business.",
    "3.2": "This text can show under your link on Google. Without a good one, Google picks some words from your page.",
    "3.3": "The main headline tells visitors and Google what your page is about.",
    "3.4": "Google can read these details directly. Without them, it has to work out what you do and where from the words on the page.",
    "3.5-linked": "With a link, people can see your reviews and get directions in one tap.",
    "3.7": 'Browsers show "Not secure" next to your address. That can stop people from typing in their phone number or address.',
    "3.8": "The list helps Google find all your pages. A small website can be found without it, but new pages may take longer.",
    "4.1": "People who want to call look at the top of the page first. If the number isn't there, some may leave.",
    "4.2": "Some people would rather write than call, most of all after hours. Without a form, you may not hear from them.",
    "4.3": "Someone who has read a page needs one clear thing to do next. Without it, they may just leave.",
    "4.4": "People who can't quickly see how to reach you may give up and try someone else.",
    "4.5": "People in a hurry pick someone who says when they will hear back.",
    "4.6": "People want to know when you are open and if you come to their town before they call.",
    "5.2": "Reviews help people decide. It helps to show them where people are deciding, on your own website.",
    "6.1": "A real name and face make it easier for a new customer to trust you.",
    "6.2": "Many people look for a license and insurance before they let someone work on their home.",
    "6.3": "Stock photos look like everyone else's. Your own photos show people what they will really get.",
    "6.4": "Social pages show recent work, and that your business is active.",
    "6.5": "It makes trying you for the first time feel less risky.",
    "6.6": "Someone who clicks a broken link is stuck. It can also make a business look closed.",
    "7.1": "Blind visitors use software that reads the page aloud. Without a description, it can't tell them what the picture shows.",
    "7.2": "Software that reads the page aloud may not say what to type in a box without a label. Some people will give up on the form.",
    "7.3": "People who listen to a page jump from heading to heading. A skipped level makes it sound like something is missing.",
    "7.4": "Software that reads the page aloud needs the language to say the words right.",
    "7.5": "Pale text is hard to read for many older people, and for anyone on a phone in the sun.",
    "8.1": "On public Wi-Fi, someone could step in when a visitor types your address without https. This setting stops that for people who have been on your website before. It can't help on their very first visit.",
    "8.2": "Each of these settings blocks one common trick, such as showing your website inside someone else's page.",
    "8.3": "When it runs out, browsers show a full-page warning instead of your website. Many people turn back there.",
    "8.4": "Files like these often hold passwords. With them, someone could take over your website or your accounts.",
    "8.5": "Mail services use this list to check who really sent an email. Without it, your own email may land in spam more often. The list alone does not stop fake email that shows your address. That also takes the rule for fake email (DMARC).",
    "8.6": "This rule tells mail services what to do with email that shows your exact address but isn't from you. Without it, each one goes by its own filters. The rule does nothing about addresses that only look like yours.",
    "8.7": "The signature shows mail services that an email really comes from you.",
}


# Neutral names for checks. Used for what passed and what wasn't checked, where the
# failure titles in FIXES would read as a problem the site does not have.
LABELS = {
    "1.1": "How fast your website answers",
    "1.5": "How heavy your homepage is",
    "1.6": "The size of your pictures",
    "1.7": "Files your homepage waits for",
    "2.1": "Ready for phones",
    "2.4": "A call link",
    "3.1": "The title of your homepage",
    "3.2": "Your short text for Google",
    "3.3": "One main headline",
    "3.4": "Business details for Google",
    "3.5-linked": "A link to your Google listing",
    "3.7": "A secure connection (https)",
    "3.8": "Open to Google, with a list of your pages",
    "4.1": "Phone number near the top",
    "4.2": "Contact form",
    "4.3": "A clear next step on your pages",
    "4.4": "A way to get in touch",
    "4.5": "How fast you answer",
    "4.6": "Hours and location",
    "5.2": "Customer reviews on your website",
    "6.1": "Who runs the business",
    "6.2": "License and insurance",
    "6.3": "Your own photos",
    "6.4": "Links to your social pages",
    "6.5": "Guarantee or warranty",
    "6.6": "Working links and pictures",
    "7.1": "Descriptions for blind visitors",
    "7.2": "Labels on form boxes",
    "7.3": "Headings in order",
    "7.4": "The language of your website",
    "7.5": "Text that is easy to read",
    "8.1": "Always the secure address (HSTS)",
    "8.2": "Safety settings (security headers)",
    "8.3": "How long your certificate is good for",
    "8.4": "Private files are not public",
    "8.5": "List of who may send your email (SPF)",
    "8.6": "Rule against fake email (DMARC)",
    "8.7": "Email signed as yours (DKIM)",
}

SEVERITY_WORDS = {"CRITICAL": "Urgent", "MAJOR": "Important", "MINOR": "Small fix"}
SEVERITY_LINE = "Urgent means: fix it this week. Important means: fix it this month. A small fix can wait until you have time."
# one plain sentence for each grade (report.js has the same ones)
GRADE_LINES = {
    "A": "Your website does well on almost everything we could check.",
    "B": "Your website is in good shape, with a few things to fix.",
    "C": "The basics are there, but several things need work.",
    "D": "Many things need work. Start with the first three below.",
    "F": "Most of what we checked needs work. Start with the first three below.",
}
ABOUT_THIS_CHECK = ("This was an automatic check. A computer looked at your website once, from one place. No person looked at it. "
                    "Your website can look or act differently at another time or in another place.")

SELFSERVE_CLOSING = [
    "## WHAT TO DO NEXT",
    "",
    "**Start with the things at the top.** Then work down the list when you have time.",
    "",
    "**Someone else runs your website?** Send them this report. Each finding has a message you can copy.",
    "",
    "**Check your work for free.** Run the free check on the Apex Forge site again after you make changes. It looks at fewer things than this report does.",
    "",
    "The times we give are rough guesses.",
    "",
    "---",
    "",
    "*This report is automated information about your public website, not professional advice. It makes no promise about search rankings or sales.*",
]

PAGE_SEV_RANK = {"CRITICAL": 0, "MAJOR": 1, "MINOR": 2}


def _md_text(s, n=120):
    """One line of text for the Markdown: no markup, no invisible characters. Words quoted from a
    website went through site_text() before; this is the second lock on the same door."""
    s = MARKUP.sub("", _visible(str("" if s is None else s)[:4000]))
    s = LINKISH.sub("", LINKISH.sub("", s))
    return re.sub(r"\s+", " ", s).strip()[:n].rstrip()


def first_things(items, n=3):
    """The n things to do first: the most important, and of those the quickest. items: [(severity, effort, item)],
    already in the report's order. report.js picks the same way."""
    return [x[2] for x in sorted(items, key=lambda x: (PAGE_SEV_RANK.get(x[0], 3), effort_minutes(x[1])))[:n]]


def ranked(items):
    """[(check id, its result)], the most important first: the order of the report."""
    return sorted(items, key=lambda x: (PAGE_SEV_RANK[advice(x[0], x[1])[0]], x[1]["score"] or 0, x[0]))


def split_results(checks):
    """(what is wrong, what is only a suggestion): two lists of (check id, its result), each in the report's order."""
    return ranked([(c, d) for c, d in checks.items() if d["score"] is not None and d["score"] < 1]), \
        ranked([(c, d) for c, d in checks.items() if d["score"] is None and d.get("suggest")])


def no_score_note(category, checks):
    """Why an area has no score although we looked: all we can say is that we didn't spot it."""
    return "nothing to score" if any(checks.get(i, {}).get("suggest") for i in category[2]) else "not checked"


def pages_section(pages, note=None):
    """'PAGES CHECKED' lines for the Pro checkup: the extra pages, not part of the grade."""
    L = []
    A = L.append
    A("## PAGES CHECKED (not part of the grade)")
    A("")
    if not pages:
        A("No other pages were checked" + (f": {_md_text(note, 200)}." if note else "."))
        A("")
        return L
    A(f"We also looked at {_s(len(pages), 'more page')} of your website. On each one we looked at ten basic things. Does it open, and may Google list it? "
      "Is there a title, a short text for Google, one headline, enough text and a main address? Do pictures have a description? "
      "Is it ready for phones, and does it say which language it is in?")
    A("")
    for i, p in enumerate(pages, 1):
        nm = p.get("not_measured") or []
        issues = sorted(p.get("issues") or [], key=lambda x: PAGE_SEV_RANK.get(x.get("severity"), 3))
        A(f"### Page {i}: {_short(p.get('path') or '/', 100)}")
        title = site_text(p.get("title"), 120)
        if title:
            A(f'- **Its title:** "{title}"')
        if p.get("passed", 0) == 0 and not issues and nm and len({n.get('reason') for n in nm}) == 1:
            A(f"- **Not checked:** {_md_text(nm[0].get('reason'), 300)}. This is not counted as a problem.")
            A("")
            continue
        A(f"- **Result:** {p.get('passed', 0)} fine, {len(issues)} to fix, {len(nm)} not checked.")
        for it in issues:
            steps, ask = split_todo(it.get("detail"))
            A(f"- **{_md_text(it.get('title'))}** ({SEVERITY_WORDS.get(it.get('severity'), 'Small fix')}). {_md_text(steps, 700)}"
              + (f' {ASK}"{_md_text(ask, 300)}"' if ask else ""))
        by_reason = {}
        for n in nm:
            by_reason.setdefault(n.get("reason"), []).append(_md_text(n.get("label")))
        for reason, labels in by_reason.items():
            A(f"- Not checked: {', '.join(labels)}. The reason: {_md_text(reason, 300)}. This is not counted as a problem.")
        A("")
    return L


def build_report(name, url, ev, sc, date_str, domain, variant="snapshot", pages=None, pages_note=None):
    checks = sc["check_scores"]

    all_fails, suggestions = split_results(checks)
    fails_sorted = [f for f in all_fails if f[0] not in SECTION_IDS]               # graded checks only
    passes = sorted(cid for cid, d in checks.items() if d["score"] == 1)
    sections = sc.get("sections") or {}

    L = []

    def A(line):
        L.append(ODD_SPACE.sub(" ", line).rstrip())       # whatever is in it, one call is one line

    def finding(i, cid, d):
        sev, title, effort, fix, impact = advice(cid, d)
        steps, ask = split_todo(fix)
        A(f"### {i}. {title} ({SUGGESTION_WORD if d.get('suggest') else SEVERITY_WORDS[sev]})")
        A(f"- **What we saw:** {_md_text(d['why'], 900)}")
        A(f"- **Why it matters:** {impact}")
        A(f"- **What to do:** {steps}")
        if ask:
            A(f'- **{ASK.rstrip(": ")}:** "{ask}"')
        A(f"- **Time:** {effort}")
        A("")

    A("# Website report by Apex Forge")
    dom, who = _md_text(domain, 100), _md_text(name, 100)
    A(f"**Prepared for: {dom if name == domain else f'{who} | {dom}'} | Checked on {date_str}**")
    A(f"*{ABOUT_THIS_CHECK}*")
    A("")
    A("---")
    A("")
    limited = sc.get("limited")
    graded = sc["grade"] is not None
    if graded:
        A(f"## YOUR GRADE: {sc['grade']} ({sc['total']} out of 100)")
        A("")
        worst = sorted([c for c in CATEGORIES if (sc["categories"][c[0]]["score"] or 100) < 90 or sc["categories"][c[0]]["score"] == 0],
                       key=lambda c: sc["categories"][c[0]]["score"])[:2]
        text = f"**In plain English:** {_md_text(sc.get('grade_line') or GRADE_LINES[sc['grade']], 500)} "
        if worst:
            text += ("The weakest area is " if len(worst) == 1 else "The weakest areas are ") + \
                " and ".join(f"{c[0]} ({sc['categories'][c[0]]['score']} out of 100)" for c in worst) + "."
        else:
            text += "No graded area stands out as weak."
        weak = [(n, s["score"]) for n, s in (sc.get("sections") or {}).items() if s.get("score") is not None and s["score"] < 90]
        if weak:
            text += " Not part of the grade, but worth a look: " + " and ".join(f"{n} ({s} out of 100)" for n, s in weak) + "."
        A(text)
    else:
        A("## NO GRADE THIS TIME")
        A("")
        why = (limited or {}).get("reason") or R_TOO_LITTLE
        A(f"**We could not check most of this website. The reason: {_md_text(why, 300)}.** This is a limit of our checker, not a fault of the website. "
          "Below is the little we could check. Nothing else counts against you.")
    A("")
    everything = fails_sorted + [f for f in all_fails if f[0] in SECTION_IDS]
    if everything:
        first = first_things([(advice(c, d)[0], advice(c, d)[2], (c, d)) for c, d in everything])
        A(f"## DO THESE {len(first)} THINGS FIRST" if len(first) > 1 else "## DO THIS FIRST")
        A("")
        for i, (cid, d) in enumerate(first, 1):
            sev, title, effort, fix, _impact = advice(cid, d)
            A(f"**{i}. {title}** ({SEVERITY_WORDS[sev]}. {effort})")
            A(split_todo(fix)[0])
            A("")
        if len(first) > 1:
            A("These are the most important ones, with the quickest first. You can read more about each one below.")
            A("")
    A("---")
    A("")
    A("## SCORE BY AREA")
    A("")
    A("| Area | Score | Part of grade | What it is about |")
    A("|---|---|---|---|")
    for cat in CATEGORIES:
        cname = cat[0]
        cs = sc['categories'][cname]['score']
        A(f"| {cname} | {no_score_note(cat, checks) if cs is None else str(cs) + ' of 100'} | {sc['categories'][cname]['weight']}% | {CAT_LINES[cname]} |")
    for sname, _ids in SECTIONS:
        if sname in sections and sections[sname]["checks"]:
            ss = sections[sname]["score"]
            A(f"| {sname} | {'not checked' if ss is None else str(ss) + ' of 100'} | not in grade | {SECTION_LINES[sname]} |")
    A("")
    A("---")
    A("")
    if fails_sorted:
        A("## WHAT TO FIX, MOST IMPORTANT FIRST")
        A("")
        A(SEVERITY_LINE)
        A("")
        for i, (cid, d) in enumerate(fails_sorted, 1):
            finding(i, cid, d)
    else:
        A("## NOTHING TO FIX IN YOUR GRADE")
        A(("We found nothing to fix in the checks that count for your grade." if graded else "We found nothing to fix in the little we could check.")
          + ("" if variant == "selfserve" else " The Audit + Fix Plan adds a side-by-side with two local competitors."))
        A("")
    if suggestions:
        A("## WORTH A LOOK (costs nothing in your grade)")
        A("")
        A(SUGGESTION_LINE)
        A("")
        for i, (cid, d) in enumerate(suggestions, 1):
            finding(i, cid, d)
    for sname, ids in SECTIONS:
        if sname not in sections or not sections[sname]["checks"]:
            continue                       # evidence from before these rows existed
        sfails = [f for f in all_fails if f[0] in ids]
        ss = sections[sname]["score"]
        A("---")
        A("")
        A(f"## {sname.upper()}: {'not checked' if ss is None else str(ss) + ' of 100'} (not part of the grade)")
        A("")
        A(SECTION_LINES[sname])
        A("")
        if sfails:
            for i, (cid, d) in enumerate(sfails, 1):
                finding(i, cid, d)
        else:
            A("We found nothing to fix here." if ss is not None else
              "We could check too little here this time. The reasons are in the last part of this report.")
            A("")
    A("---")
    A("")
    if pages is not None:                  # the Pro checkup's extra pages
        L.extend(pages_section(pages, pages_note))
        A("---")
        A("")
    if passes:
        A("## WHAT IS ALREADY FINE")
        A("")
        for cid in passes:
            A(f"- **{LABELS.get(cid, cid)}:** {_md_text(checks[cid]['why'], 900)}")
        A("")
    A("## WHAT WE COULD NOT CHECK")
    A("")
    A("Nothing here counts against you.")
    A("")
    for cid, d in sorted(checks.items(), key=lambda x: x[0]):
        if d["score"] is None and not d.get("suggest"):
            A(f"- **{LABELS.get(cid, cid)}:** {_md_text(d['why'], 900)}")
    for _cid, label, why in NOT_MEASURED:
        A(f"- **{label}:** {why}")
    A("")
    A("---")
    A("")
    if variant == "selfserve":
        L.extend(SELFSERVE_CLOSING)
        return "\n".join(L)
    A("## WHAT HAPPENS NEXT")
    A("")
    A("**Fix it yourself.** Everything above is yours to keep. Work down the list.")
    A("")
    A("**Audit + Walkthrough ($150).** This audit plus a check of your Google Business Profile and reviews, and a 30-minute recorded video that walks through your fixes in order.")
    A("")
    A("**Audit + Fix Plan ($300).** Everything in the Walkthrough. It adds a side-by-side with two local competitors, checked the same way. It also has a step-by-step fix plan and a re-check 30 days later.")
    A("")
    A("If you already bought this $75 Snapshot Audit, it counts toward either upgrade.")
    A("")
    A("---")
    A("")
    A("*Questions? Reply to this email. It reaches Brandon directly.*")
    A(f"*Evidence file: `{ev.get('evidence_file','')}` (every result, how we got it, and when).*")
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
