#!/usr/bin/env python3
"""f1_measure.py - the measuring half of the website checkup.

Usage: f1_measure.py <business-name> <url> [outdir] [--light]
Writes <outdir>/<slug>-evidence.json with {value, method, ts, note, facts} records for every
checklist row that can be measured without a browser. audit_pipeline.py turns them into a report.

* f1_read.py reads the page (phones, forms, hours, kind of business...), f1_net.py opens links
  and weighs files, f1_trust.py does accessibility (7.x) and security / email trust (8.x).
* Rows that need a rendered browser are not here: audit_pipeline.NOT_MEASURED lists them.
* A row that could not be measured says so ("status": "NOT_MEASURED", with the reason in
  "note"). It is never a fault, and it never counts as a pass either.
* A page we can't judge from its code (drawn by JavaScript, only a frame around another page)
  sets evidence["limited"] = {"code", "reason"}; every row that needs the page's words is then
  not measured.

Order of work: the homepage, everything that can be read from it, then /robots.txt (once,
before any other address), then the network checks. If time runs out half way, what was read
from the homepage is already recorded.

--light: a polite prospect check of three addresses: the homepage, /robots.txt and /sitemap.xml.
When the homepage's address forwards, each hop is one more (counted) request; the other two are not
followed anywhere. It reads one page, so whatever could be on another page is "the full report looks
for this", never a fault.

Rows about what the site says (4.3, 4.5, 4.6, 5.2, 6.1, 6.2, 6.5) look for wordings we know. True
means the site says it. False only means that we didn't spot it, and never costs anything.

Never invents: every value traces to something this run fetched.
"""
import json, re, ssl, sys, time, socket, os
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests

import f1_net
import f1_pages
import f1_read as rd

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Forge-F1-Audit/1.0 (+public-audit)"
MAX_RESOURCES = 60                   # files of the homepage weighed (the sales page's promise)
MAX_LINKS = 25                       # links to the site's own pages opened (the sales page's promise)
MAX_OUTSIDE = 8                      # links to other websites opened
CRAWL = 5                            # pages of the site read in full
BIG_IMAGE = 500 * 1024
SLOW_MS = 600                        # a slower first answer is timed again (full run only)
# requests kept back for checks that run after the links and the files
RESERVE_FOR_PROBES = 3
HOMEPAGE_TIMEOUT = 30

LIGHT_SKIPPED = {
    "1.5": "the free check doesn't open the page's files",
    "1.6": "the free check doesn't open pictures",
    "4.3": "the free check reads only the homepage",
    "4.4": "the free check doesn't open the contact page",
    "6.6": "the free check doesn't open links",
    "8.3": "the free check doesn't read the certificate",
    "8.4": "the free check doesn't ask for private files",
    "8.7": "the free check doesn't look for signing keys",
}
# rows that need the page's own words, links or pictures
CONTENT_ROWS = ("1.5", "1.6", "1.7", "2.4", "3.3", "3.4", "3.5-linked", "4.1", "4.2", "4.3", "4.4", "4.5", "4.6",
                "5.2", "6.1", "6.2", "6.3", "6.4", "6.5", "6.6", "7.1", "7.2", "7.3", "7.5")
# rows that look for English wording
WORDING_ROWS = ("4.3", "4.5", "4.6", "5.2", "6.1", "6.2", "6.5")
R_LANGUAGE = "the page isn't in English, and our checker only understands English"
R_MANY_FILES = f"our checker weighs {MAX_RESOURCES} files at most, and we took the ones that load first"
R_TIME = "our checker hit its time or request limit before this check"
# networks and services that turn every checker away, so opening the link would prove nothing
COOKIE_NOTE = re.compile(r"cookie|consent|onetrust|gdpr|cky-|skip-link|skip-to", re.I)
CLOSED_DOORS = re.compile(r"(^|\.)(facebook|fb|instagram|linkedin|twitter|x|tiktok|youtube|youtu|yelp|pinterest|nextdoor|threads|google|goo|g|apple|"
                          r"bbb|angi|angieslist|homeadvisor|thumbtack|houzz|amazon|tripadvisor|opentable|doordash|ubereats|grubhub|whatsapp|wa|"
                          r"m|messenger|snapchat|reddit|etsy|ebay|paypal|venmo|zillow|indeed|calendly)\.(com|net|me|be|gl|page|co|app)$", re.I)
# addresses that belong to a social network or directory, not to the business
NOT_OWN_SITE = {"facebook.com", "instagram.com", "yelp.com", "linkedin.com", "x.com", "twitter.com", "tiktok.com", "linktr.ee", "youtube.com",
                "nextdoor.com", "pinterest.com", "hugedomains.com", "dan.com", "afternic.com", "sedo.com", "sedoparking.com", "bodis.com",
                "godaddy.com"}


def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ttfb(url):
    """(answer, milliseconds a visitor waits for the first of it, None) or (None, None, why). The time spent on
    being sent on from one address to the next is part of the wait."""
    try:
        r = requests.get(url, headers={"User-Agent": UA, **f1_net.PLAIN}, timeout=HOMEPAGE_TIMEOUT, allow_redirects=True)
        hops = getattr(r, "history", None) or []
        return r, (r.elapsed.total_seconds() + sum(h.elapsed.total_seconds() for h in hops)) * 1000, None
    except Exception as e:                           # noqa: BLE001 - sorted into plain words
        return None, None, _why_closed(e)


def _why_closed(e):
    s = f1_net._text_of(e).lower()
    if "toomanyredirects" in s:
        return "your address sends visitors on too many times or around in a circle, so your homepage never opens"
    if "could not resolve" in s or "nameresolution" in s or "getaddrinfo" in s or "name or service not known" in s:
        return "we could not find a website at this address. Please check the spelling"
    if "timeout" in s or "timed out" in s:
        return "your homepage did not answer in time"
    if "refused" in s:
        return "your website did not accept the connection"
    return "your homepage did not open when we tried it"


def cert_info(host, timeout=8, port=443):
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=timeout) as s:
            with ctx.wrap_socket(s, server_hostname=host) as ss:
                cert = ss.getpeercert()
                exp = ssl.cert_time_to_seconds(cert["notAfter"])
                sans = [v for t, v in cert.get("subjectAltName", []) if t == "DNSName"]
                nb = cert.get("notBefore")
                issued = datetime.fromtimestamp(ssl.cert_time_to_seconds(nb), timezone.utc).isoformat() if nb else None
                return {"valid": True, "expires": datetime.fromtimestamp(exp, timezone.utc).isoformat(), "issued": issued,
                        "sans": sans, "host_in_san": host in sans or any(x.startswith("*.") and host.endswith(x[1:]) for x in sans)}
    except Exception as e:
        return {"valid": False, "error": str(e)}


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def looks_html(text):
    return bool(re.search(r"<\s*(!doctype html|html|head|body)\b", (text or "")[:3000], re.I))


def wire_bytes(r):
    """What the page's own code cost to download (compressed, when the server compresses it)."""
    try:
        n = r.raw.tell()
        if n:
            return n
    except Exception:
        pass
    return len(r.content)


def page_facts(soup, url="", text=None):
    """What one page of the site says, for the checks that look across the pages that were read."""
    t = rd.page_text(soup) if text is None else text
    f = rd.forms(soup, url)
    return {"url": url, "limited": f1_pages.plain_limit(rd.limits(soup, t)), "english": rd.is_english(soup, t),
            "not_found": rd.says_not_found(soup),
            "hours": rd.says_hours(soup, t), "area": rd.says_area(soup, t), "address": rd.says_address(soup, t),
            "response": rd.says_response(t), "reviews": rd.says_reviews(soup, t), "reviews_drawn": rd.reviews_drawn(soup), "about": rd.says_about(soup, t),
            "license": rd.says_license(t), "guarantee": rd.says_guarantee(t),
            "form": "contact" in f["kinds"] or bool(f["service"]), "form_kinds": f["kinds"], "service": f["service"],
            "frame": f["frame"], "drawn": f["drawn"] or "unclear" in f["kinds"], "tel": bool(rd.call_buttons(soup)),
            "phone": bool(rd.phones_in(t)), "booking": rd.booking_link(soup, url)[0],
            "mail": rd.shows_mail(soup, t),
            "next_step": rd.has_next_step(soup, t, f)}


def same_site_links(soup, base, net):
    """(distinct addresses on this site in page order, links whose address no browser could open)."""
    own, outside, bad = {}, {}, []
    for a in rd.links(soup):
        full, wrong = f1_net.join(base, a["href"])
        if wrong:
            if a["href"].strip() not in bad:
                bad.append(a["href"].strip())
            continue
        if not full or "/cdn-cgi/" in full:          # not a page: Cloudflare's own helper addresses
            continue
        (own if net.same_site(full) else outside).setdefault(full, a)
    return own, outside, bad


def measure(name, url, outdir, light=False):
    ev = {"business": name, "url": url, "measured_at": now(), "checks": {},
          "mode": "light" if light else "full"}
    path = os.path.join(outdir, f"{slugify(name)}-evidence.json")

    def save():
        with open(path, "w") as f:
            json.dump(ev, f, indent=2)
        return ev

    def fatal(why):
        ev["fatal"] = why
        return save()

    r, ttfb_ms, why = ttfb(url)
    if r is None:
        ev["fatal_reason"] = why                     # the runner tells the visitor this
        return fatal("homepage unreachable")
    final = r.url
    ev["homepage_status"] = r.status_code
    ev["final_url"] = final
    ev["redirects"] = len(getattr(r, "history", []) or [])
    if r.status_code >= 400:
        # an error page is not the site: grading it would report invented problems
        return fatal(f"your homepage gives an error instead of a page (HTTP {r.status_code})")
    landlord = next((h for h in NOT_OWN_SITE if ("." + (f1_net.site_key(final) or "")).endswith("." + h)), None)
    if landlord:
        return fatal(f"the address leads to a page on {landlord}, not to a website of your own")
    ctype = str(r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if f1_net.packed(r):
        return fatal(f"your website sends its homepage packed in a way our checker can't open, although we asked for a plain one "
                     f"(compression: {f1_pages.quoted(r.headers.get('Content-Encoding'), 20)})")
    raw = f1_net.text_of(r)
    if ctype and "html" not in ctype and not looks_html(raw):
        return fatal(f"the address opens a file, not a web page ({f1_pages.quoted(ctype, 40)})")
    try:
        soup = f1_pages.page_soup(r, f1_pages.HOME_TAGS)
    except f1_pages.TooManyTags:
        return fatal("your homepage is too big for our checker: its code has more pieces than we can take apart")
    if rd.is_bot_check(soup, raw):
        return fatal("your website asked our checker to prove that it is human, so we never saw your homepage (bot-check page)")
    if urlparse(final).path.rstrip("/").endswith("/password") and soup.find("input", type="password") is not None:
        return fatal("the shop isn't open to visitors yet: it asks for a password")
    nothing = rd.nothing_there(soup, raw)
    if nothing:
        return fatal({"blank": "your homepage opens, but it is empty: there is nothing on it to check",
                      "data": "the address opens data meant for a program, not a web page",
                      "garbled": "your homepage opens, but our checker can't make out any text in it"}[nothing])
    stand_in = rd.placeholder(soup)
    if stand_in:
        return fatal(f'the address shows a stand-in page instead of a business website. It says "{f1_pages.quoted(stand_in, 60)}"')

    run = _Run(ev, r, soup, url, final, light, ttfb_ms)
    run.homepage()
    try:
        run.network()
    except Exception as e:                           # noqa: BLE001 - out of time or memory: keep what was read
        run.cut_short(e)
    run.finish()
    run = None                                       # it keeps the links it found
    f1_pages.let_go(soup)                            # the other pages come next: never hold two pages taken apart
    save()
    print("wrote", path)
    return ev


class _Run:
    def __init__(self, ev, r, soup, url, final, light, ttfb_ms):
        self.ev, self.C, self.r, self.soup = ev, ev["checks"], r, soup
        self.url, self.final, self.light, self.ttfb_ms = url, final, light, ttfb_ms
        self.base = f1_net.base_of(soup, final)      # where the page's own relative links start from
        self.net = f1_net.Net(requests, UA, final)
        self.pages = []                              # facts of the other pages that were read
        self.contact = {}                            # what became of the contact page
        self.robots_text = ""

    # ------------------------------------------------------------ writing rows

    def put(self, cid, value, method, note="", **facts):
        if self.light and cid in LIGHT_SKIPPED:
            self.skip(cid, LIGHT_SKIPPED[cid], method)
            return
        row = {"value": value, "method": method, "ts": now(), "note": note}
        if facts:
            row["facts"] = facts
        self.C[cid] = row

    def skip(self, cid, why, method="not measured in this run"):
        self.C[cid] = {"value": None, "status": "NOT_MEASURED", "method": method, "ts": now(), "note": why,
                       "facts": {"accounted": True}}

    # ------------------------------------------------------------ read from the homepage, no requests

    def homepage(self):
        soup, put = self.soup, self.put
        self.text = text = rd.page_text(soup)
        self.home = page_facts(soup, self.final, text)
        self.limited = self.home["limited"]
        if self.limited:
            self.ev["limited"] = dict(self.limited)
        items, unreadable = rd.json_ld(soup)
        types = rd.schema_types(soup, items)
        self.ev["kind"] = rd.business_kind(soup, text, types) if not self.limited else {"id": "unknown", "from": ""}

        self._ttfb_row(self.ttfb_ms, 1)
        put("2.1", *self._viewport(soup))
        calls = rd.call_buttons(soup)
        self.calls = [(el, t) for el, t in calls if not rd.in_unseen(el)]
        phones = rd.phones_in(text)
        put("2.4", [t[:60] for _el, t in self.calls][:20], "phone links in the homepage's code", phones=[p[:40] for p in phones[:3]],
            dead=sum(1 for a in rd.tel_links(soup) if not rd.tel_ok(a["href"])), hidden=len(calls) - len(self.calls),
            chat=bool(phones) and rd.opens_whatsapp(soup, phones), maybe=self._maybe_phone(phones))
        title = rd.page_title(soup)
        md = rd.meta(soup, "description")
        md = rd.squash(str(md.get("content") or "")) if md else ""
        put("3.1", {"title": title[:300], "len": len(title)}, "the title in the homepage's code", generic=rd.generic_title(title))
        put("3.2", {"description": md[:200], "len": len(md)}, "the description in the homepage's code")
        h1s = rd.main_headings(soup)
        put("3.3", {"h1_count": len(h1s), "h1s": [h[:200] for h in h1s[:5]]}, "the main headlines in the homepage's code (H1)",
            all=len(soup.find_all("h1")))
        put("3.4", types, "the business details in the homepage's code (schema.org)", unreadable=unreadable)
        put("3.5-linked", bool(rd.map_link(soup)), "links to, or a map from, Google on the homepage", how=rd.map_link(soup))
        put("3.7", {"https": self.final.startswith("https://"), "cert": None}, "the address the homepage was finally served from",
            given=self.url)
        self._phone_row(phones)
        found = []
        for f in soup.find_all("form"):
            fields = [str(i.get("name") or i.get("type") or "")[:60] or None for i in f.find_all(["input", "textarea", "select"], limit=50)]
            found.append({"action": str(f["action"])[:200] if f.get("action") is not None else None, "fields": fields[:12], "n_fields": len(fields)})
        put("4.2", {"n_forms": len(found), "forms": found[:3]}, "forms and embedded form services in the page's code (never submitted)")
        stock = [u[:300] for _k, u, _l in rd.page_files(soup) if rd.is_stock(urljoin_ok(self.base, u))]
        alts = [i.get("alt") or "" for i in soup.find_all("img")]
        put("6.3", {"n_images": len(alts), "with_alt": sum(1 for a in alts if a.strip()), "known_stock_urls": stock},
            "picture addresses and file names that belong to stock-photo libraries")
        put("6.4", rd.socials(soup), "links to social pages on the homepage")
        js, css = rd.blockers(soup)
        put("1.7", {"sync_scripts": len(js), "blocking_stylesheets": len(css)},
            "files in the homepage's code that hold up the first view (scripts, stylesheets)")
        self._wording_rows()

    @staticmethod
    def _viewport(soup):
        ok, why = rd.viewport(soup)
        return ok, "the phone setting in the homepage's code (viewport tag)", why

    def _ttfb_row(self, ms, tries):
        hops = getattr(self.r, "history", None) or []
        self.put("1.1", round(ms, 0), "the time until your homepage started to answer, from one server of ours",
                 "timed once" if tries == 1 else f"the fastest of {tries} tries", tries=tries, hops=len(hops),
                 hop_ms=round(sum(h.elapsed.total_seconds() for h in hops) * 1000))

    def _maybe_phone(self, phones):
        """Figures behind a word like "Phone" in a shape we don't know: we can't say that there is no number."""
        return not phones and bool(re.search(r"\b(?:phone|tel|telephone|call(?: us)?|t)\b[:. ]{1,3}[+(]?\d[\d ()./-]{6,}\d", self.text.low))

    def _phone_row(self, everywhere):
        """4.1: is there a phone number where people look first? "First" goes by the order of the page's code."""
        soup = self.soup
        heads = [h for h in soup.find_all("header", limit=50) if h.find_parent(["article", "section", "aside", "footer"]) is None and not rd.in_unseen(h)] or \
                [h for h in soup.find_all(attrs={"role": "banner"}, limit=5) if not rd.in_unseen(h)]
        h1 = soup.find("h1")

        def not_first(n):
            """What stands in the code before a visitor's first view: menus and cookie notes are not text to read past."""
            if n.name == "footer" or COOKIE_NOTE.search(" ".join([str(n.get("id") or "")] + (n.get("class") or []))[:300]):
                return True
            return n.name == "a" and not re.match(r"\s*(tel|callto):", str(n.get("href") or ""), re.I) and not rd.find_phones(n.get_text(" ")[:120])
        top = rd.PageText(soup.body or soup, drop=not_first, limit=20_000)
        # up to the headline and a little below it
        title = rd._tidy(h1.get_text(" ")[:200]).split("\n")[0][:40] if h1 is not None else ""
        room = min(2500, max(600 if heads else 1000, (top.spaced.find(title) if title else 0) + 500))
        sample = [p for h in heads for p in rd.phones_in(rd.PageText(h, limit=5000))]
        sample += [p for p in rd.find_phones(top.spaced[:room]) + rd.find_phones(top.joined[:room]) if p not in sample]
        shown = bool(sample)
        if not shown:
            # call buttons in the header, or above the headline, or right under it
            links = {id(el) for h in heads for el in h.find_all(True)} if heads else set()
            if h1 is not None:
                links |= {id(e) for e in h1.find_all_previous(["a", "button"], limit=300)} | {id(e) for e in h1.find_all_next(["a", "button"], limit=3)}
            elif not heads:
                links = {id(el) for el, _t in self.calls[:2]}
            shown = any(id(el) in links and el.find_parent("footer") is None and rd.shows_phone(el) for el, _t in self.calls)
        self.put("4.1", {"phone_in_header_or_hero": shown, "sample": [p[:40] for p in (sample or everywhere)[:3]]},
                 "phone numbers and call links near the top of the homepage's code",
                 elsewhere=bool(everywhere) or bool(self.calls), hidden=self.home["tel"] and not self.calls,
                 maybe=self._maybe_phone(everywhere),
                 other_ways=self.home["form"] or self.home["mail"] or bool(self.home["booking"]))

    def _more_pages(self):
        """Does the homepage link to other pages of the site, where the full report could still find something?"""
        if not hasattr(self, "_more"):
            own, _out, _bad = same_site_links(self.soup, self.base, self.net)
            self._more = [u for u in own if not is_home(u, {self.final, self.url})]
        return self._more

    def _wording_rows(self):
        """Rows about what the site says. Judged over every page that was read."""
        all_pages = [self.home] + [p for p in self.pages if not p["limited"] and not p["not_found"]]
        n = len(all_pages)
        where = "on your homepage" if n == 1 else f"on your homepage and the {f'{n - 1} other pages' if n > 2 else 'other page'} we read"
        def any_(k): return any(p[k] for p in all_pages)
        m = "the wording of the pages that were read"

        def put(cid, value, **facts):
            # the free check doesn't open the other pages, where it may well be
            self.put(cid, value, m, where=where, later=self.light and bool(self._more_pages()), **facts)
        put("4.5", any_("response"))
        put("4.6", {"hours_stated": any_("hours"), "service_area_stated": any_("area")}, address=any_("address"),
            hours_link=any(rd.HOURS_LINK.search(rd.squash(a.get_text(" ", strip=True)[:200]).lower()) for a in self.soup.find_all("a")))
        put("5.2", any_("reviews"), drawn=any_("reviews_drawn"))
        put("6.1", any_("about"))
        put("6.2", any_("license"))
        put("6.5", any_("guarantee"))

    # ------------------------------------------------------------ everything that asks the site for more

    def network(self):
        net, light = self.net, self.light
        self._robots()
        self._sitemap()
        if not light:
            if self.ttfb_ms >= SLOW_MS:
                self._time_again()
            self._certificate()
        if not light and not self.limited:
            self._links()
            self._wording_rows()
            net.reserve = RESERVE_FOR_PROBES
            self._files()
            net.reserve = 0
        elif not light:
            for cid in ("1.5", "1.6", "4.3", "4.4", "6.6"):
                self.skip(cid, self.limited["reason"])
        else:
            for cid in ("1.5", "1.6", "4.3", "4.4", "6.6"):
                self.skip(cid, LIGHT_SKIPPED[cid])
        self._form_facts()
        import f1_trust
        f1_trust.add_checks(self.put, self.C, self.r, self.soup, self.url, self.final, light, requests, net=net)

    def _get(self, url, timeout=8):
        """One of the site's own service files. (status or None, text)."""
        if self.light:                               # three addresses and no more: a file that forwards is not followed
            try:
                r = requests.get(url, headers={"User-Agent": UA, **f1_net.PLAIN}, timeout=timeout, allow_redirects=False)
            except Exception:                        # noqa: BLE001
                return None, ""
        else:
            r, _why = self.net.page(url, timeout=timeout)
        if r is None:
            return None, ""
        return r.status_code, "" if f1_net.packed(r) else f1_net.text_of(r)

    def _robots(self):
        """/robots.txt, once, before any other address on the site, and obeyed from here on."""
        self.robots_status, text = self._get(urljoin(self.final, "/robots.txt"))
        page = self.robots_status == 200 and looks_html(text)
        rules, self.robots_why = f1_pages.robots_verdict(self.robots_status, text, page)
        self.net.rules = rules if rules is not None else [(False, "/")]        # nobody knows what it asks: stay out
        if self.robots_status == 200 and not page:
            self.robots_text = text
        elif page:
            self.robots_status = "a web page"        # the site answers every address with a page

    def _sitemap(self):
        def real(st, text):
            return st == 200 and not looks_html(text)
        named = []
        for s in f1_pages.robots_sitemaps(self.robots_text)[:20]:
            full, _bad = f1_net.join(urljoin(self.final, "/robots.txt"), s[:2000])
            if full:
                named.append(full)
        main = urljoin(self.final, "/sitemap.xml")
        skipped = not self.net.allowed(main)
        st, text = (None, "") if skipped else self._get(main)
        found = main if real(st, text) else None
        if st == 200 and not found:
            st = "a web page"
        guess = None
        if not self.light:
            for u in [n for n in named if n != main and self.net.same_site(n)][:1] + [urljoin(self.final, "/sitemap_index.xml"),
                                                                                    urljoin(self.final, "/wp-sitemap.xml")]:
                if found:
                    break
                if not self.net.allowed(u):
                    skipped = True
                    continue
                gst, gtext = self._get(u)
                guess = gst if guess is None else guess
                found = u if real(gst, gtext) else None
        blocked = []
        if self.robots_text:
            home_path = urlparse(self.final).path or "/"
            if not f1_pages.robots_allowed(f1_pages.parse_robots(self.robots_text, "googlebot"), home_path):
                blocked.append("robots.txt")
        if f1_pages.tag_noindex(self.soup) or f1_pages.header_noindex(self.r):
            blocked.append("noindex")
        self.put("3.8", {"robots": self.robots_status, "sitemap_xml": st, "sitemap_index_guess": guess},
                 "the usual addresses for a list of pages and for rules for robots (sitemap.xml, robots.txt)",
                 found=found, named=[n[:300] for n in named[:3]], blocked=blocked, skipped=skipped, accounted=True, light=self.light,
                 robots_why=self.robots_why)

    def _time_again(self):
        """A slow first answer can be a sleeping server or a busy moment: time it twice more, from the address that
        was typed in and through every hop, and keep the best."""
        best, tries = self.ttfb_ms, 1
        for _ in range(2):
            if self.net.time_left() < 40 or self.net.room() < 60:
                break
            ms, cur = 0.0, self.url
            for _hop in range(f1_net.MAX_HOPS + 1):
                try:
                    a = self.net._open("GET", cur, 15)
                except Exception:                    # noqa: BLE001 - this try tells us nothing
                    ms = None
                    break
                ms += a.elapsed.total_seconds() * 1000
                loc = str(a.headers.get("Location") or "").strip()[:4000] if a.status_code in f1_net.REDIRECT else ""
                f1_net._close(a)
                if not loc:
                    break
                cur = f1_net.join(cur, loc)[0]
                if not cur:
                    ms = None
                    break
            if ms is None:
                break
            tries += 1
            best = min(best, ms)
        self._ttfb_row(best, tries)

    def _certificate(self):
        row = self.C["3.7"]
        host = urlparse(self.final).hostname
        if self.final.startswith("https://"):
            row["value"]["cert"] = cert_info(host)
        elif urlparse(self.final).port in (None, 80):
            r, _why = self.net.page("https://" + host + "/", timeout=8)
            row["facts"]["https_works"] = r is not None and r.status_code < 400 and str(r.url).lower().startswith("https://")

    # ---------------------------------------- pages and links

    def _links(self):
        net = self.net
        own, outside, bad = same_site_links(self.soup, self.base, net)
        homes = {self.final, self.url}
        useful = [u for u, a in own.items() if not rd.RISKY_LINK.search(u)]
        # 4.3: read the first few main pages in full
        crawl = [u for u in useful if not rd.LEGAL_PATH.search(rd.words_of_path(urlparse(u).path))
                 and re.search(r"(/|\.(html?|php|aspx?|cfm|jsp)|/[^./]*)$", urlparse(u).path or "/", re.I)][:CRAWL]
        got = net.many(net.page, [u for u in crawl if not is_home(u, homes)], 12, workers=4)
        known, facts = {}, {}                        # known: address -> Answer
        for u in crawl:
            if is_home(u, homes):
                known[u], facts[u] = f1_net.Answer(u, "ok", 200), self.home
                continue
            r, why = got.pop(u, None) or (None, f1_net.Answer(u, "unsure", why=f1_net.W_TIME))
            known[u], page = read_page(u, r, why)
            if page:
                facts[u] = page
        self.pages = [facts[u] for u in crawl if u in facts and facts[u] is not self.home]
        judged = [u for u in crawl if u in facts and not facts[u]["limited"] and facts[u]["english"]]
        self.put("4.3", {"pages_checked": crawl, "pages_with_cta": [u for u in judged if facts[u]["next_step"]]},
                 "the first pages your homepage links to, read in full", judged=len(judged), read=len(facts), accounted=True)
        self._contact_page(own, outside, known, facts)
        # 6.6: open the links
        for u in own:
            if is_home(u, homes):
                known.setdefault(u, f1_net.Answer(u, "ok", 200))
        todo = [u for u in useful if u not in known]
        first = [u for u in useful if u in known]
        todo = todo[:max(0, MAX_LINKS - len(first))]
        out = [u for u in outside if not CLOSED_DOORS.search(urlparse(u).hostname or "") and not rd.service_of(u)
               and not rd.RISKY_LINK.search(u)][:MAX_OUTSIDE]
        blocked = [u for u in todo if not net.allowed(u)]
        ask = [u for u in todo if u not in blocked]
        ans = net.many(net.look, ask + out, 15)
        for u in blocked:
            known[u] = f1_net.Answer(u, "unsure", why=f1_net.W_ROBOTS)
        for u in ask + out:
            a = ans.get(u) or f1_net.Answer(u, "unsure", why=f1_net.W_TIME)
            if a.verdict == "ok" and a.body:
                try:
                    s = f1_pages.soup_of(a.body)
                    a.body = b""
                    if rd.is_bot_check(s):
                        a = f1_net.Answer(u, "unsure", a.status, "it asked our checker to prove that it is human (bot check)")
                    elif rd.says_not_found(s):
                        a = f1_net.Answer(u, "gone", a.status, 'it opens a "page not found" page')
                except Exception:                    # noqa: BLE001 - it did open, which is what is asked
                    pass
            known[u] = a
        self.known, self.own_links = known, [u for u in first + todo]
        self.outside_links, self.total_links, self.bad_links = out, len(own), bad
        self.left_alone = len(own) - len(useful)

    def _contact_page(self, own, outside, known, facts):
        """Which link is the contact, quote or booking page, and does it offer a way to get in touch?"""
        ranked = []
        for i, (u, a) in enumerate(own.items()):
            k = rd.contact_rank(a, u)
            if k is not None and not is_home(u, {self.final, self.url}):
                ranked.append((k, i, u))
        links = [u for k, _i, u in sorted(ranked) if k < rd.SOFT]
        maybe = [u for k, _i, u in sorted(ranked) if k == rd.SOFT]
        info = {"links": links[:3], "target": None, "state": "none"}
        service, address = rd.booking_link(self.soup, self.final)
        if links:
            open_ = [u for u in links if self.net.allowed(u)]
            u = open_[0] if open_ else links[0]
            info["target"] = u
            if u not in known:
                r, why = self.net.page(u)
                known[u], page = read_page(u, r, why)
                if page:
                    facts[u] = page
                    self.pages.append(page)
            a, page = known[u], facts.get(u)
            info.update(state=a.verdict, why=a.why, status=a.status)
            if page:
                info.update(ok=bool(page["form"] or page["tel"] or page["mail"] or page["booking"] or page["phone"]),
                            form=page["form"], limited=page["limited"], frame=bool(page["frame"]), drawn=bool(page["drawn"]))
        elif service:
            info.update(state="service", service=service, target=address[:300])
        else:
            # "Find us", "About": nobody called it the contact page, so it only counts when it does help
            for u in maybe + [u for u in facts if u not in maybe]:
                page = facts.get(u)
                if page and page is not self.home and not page["limited"] and (page["form"] or page["tel"] or page["mail"] or page["phone"]):
                    info.update(state="ok", target=u, ok=True, form=page["form"])
                    break
        if info["state"] == "none":
            for u, a in outside.items():
                if rd.is_contact(a, u) and rd.social_net(u) is None:
                    info.update(state="outside", target=u)
                    break
        self.contact = info
        good = bool(info.get("ok")) or info["state"] == "service"
        self.put("4.4", {"steps_to_send": 2 if good else "unverifiable", "contact_links": links[:3], "form_or_tel_on_target": good},
                 "the homepage, then its contact, quote or booking link", accounted=True, contact=info,
                 read=len(self.pages), unread=len([u for u in own if u not in facts and not is_home(u, {self.final, self.url})]),
                 address=any(p["address"] for p in [self.home] + self.pages),
                 hidden=any(p["drawn"] or p["frame"] or p["limited"] for p in [self.home] + self.pages),
                 home_form=self.home["form"], home_tel=self.home["tel"], home_mail=self.home["mail"], home_phone=self.home["phone"])

    def _form_facts(self):
        """4.2 needs to know about the contact page too, which is only read in a full run."""
        row, all_pages = self.C["4.2"], [self.home] + self.pages
        contact = dict(self.contact)
        if not contact:
            # the free check: a form may be on any page it doesn't open
            links = [(f1_net.join(self.base, a["href"])[0], a) for a in rd.links(self.soup)]
            links = [(u, a) for u, a in links if u and not is_home(u, {self.final, self.url}) and rd.social_net(u) is None]
            link = next((u for u, a in links if rd.is_contact(a, u)), None) or next(iter(self._more_pages()), None)
            contact = {"state": "unread" if link else "none", "target": link}
        row["facts"] = {"kinds": self.home["form_kinds"], "service": self.home["service"], "frame": self.home["frame"], "drawn": self.home["drawn"] or any(p["drawn"] for p in self.pages),
                        "booking": self.home["booking"], "contact": contact,
                        "elsewhere": next((p["url"] for p in self.pages if p["form"]), None),
                        "phone": any(p["phone"] or p["tel"] for p in all_pages), "mail": any(p["mail"] for p in all_pages), "accounted": True}
        # 4.1 weighs a missing number by the other ways there are to get in touch, on any page
        self.C["4.1"].setdefault("facts", {}).update(
            other_ways=any(p["form"] or p["mail"] or p["phone"] or p["tel"] or p["booking"] for p in all_pages),
            address=any(p["address"] for p in all_pages), later=self.light and contact["state"] == "unread")

    # ---------------------------------------- pictures, scripts, style files

    def _files(self):
        net, files, bad = self.net, {}, []
        for kind, u, lazy in rd.page_files(self.soup):
            full, wrong = f1_net.join(self.base, u)
            if wrong:
                bad.append(u[:300])
            elif full and "/cdn-cgi/" not in full:
                k, l = files.get(full, (kind, lazy))
                files[full] = (k, l and lazy)
        order = list(files)[:MAX_RESOURCES]
        blocked = [u for u in order if not net.allowed(u)]
        ask = [u for u in order if u not in blocked][:max(0, net.room())]
        over = set(list(files)[MAX_RESOURCES:]) | (set(order) - set(blocked) - set(ask))
        ans = net.many(net.weigh, ask, 14)
        eager = late = 0
        unknown, floor, lost, reasons = [], False, [], {}
        images = []
        for u, (kind, lazy) in files.items():
            a = ans.get(u) or f1_net.Answer(u, "unsure", why=f1_net.W_ROBOTS if u in blocked else R_MANY_FILES if u in over else f1_net.W_TIME)
            if kind == "img" and a.verdict != "gone":
                images.append({"url": u, "bytes": a.size if a.verdict == "ok" else None, "status": a.status, "exact": a.exact})
            if a.verdict == "gone" and kind != "img" and not net.same_site(u):
                continue                             # somebody else's script went away: nothing a visitor would notice
            if a.verdict == "gone":
                lost.append({"url": u, "status": a.status, "kind": "picture" if kind == "img" else "file"})
                continue
            if a.size is not None:
                if lazy:
                    late += a.size
                else:
                    eager += a.size
                floor = floor or not a.exact
            if a.size is None or not a.exact:
                if not lazy or kind == "img":
                    unknown.append((u, kind, lazy))
                reasons[a.why or "the server doesn't say how big it is"] = reasons.get(a.why or "the server doesn't say how big it is", 0) + 1
        html_bytes = wire_bytes(self.r)
        why = max(reasons, key=reasons.get) if reasons else ""
        self.put("1.5", {"html_bytes": html_bytes, "resource_bytes_known": eager, "est_total_bytes": html_bytes + eager,
                         "n_resources": len(files)},
                 "the size of the page's code, plus the sizes that servers give for its pictures, program files and design files",
                 unknown=len([x for x in unknown if not x[2]]), late_bytes=late, late=sum(1 for _k, l in files.values() if l), why=why,
                 late_unknown=len([x for x in unknown if x[2]]), accounted=True)
        big = [{k: i[k] for k in ("url", "bytes", "status")} for i in images if i["bytes"] and i["bytes"] > BIG_IMAGE]
        img_unknown = [i for i in images if i["bytes"] is None or (not i["exact"] and i["bytes"] <= BIG_IMAGE)]
        self.put("1.6", {"n_images": len(images), "images_over_500k": big,
                         "nonmodern": [i["url"] for i in images if re.search(r"\.(jpe?g|png)$", i["url"], re.I)]},
                 "the size each picture's server gives for it", unknown=len(img_unknown), why=why, accounted=True)
        self.lost_files = lost + [{"url": u, "status": "not a valid address", "kind": "file"} for u in bad]
        self.checked_files = len([1 for a in ans.values() if a and a.verdict != "unsure"])

    # ------------------------------------------------------------ closing the books

    def _broken_row(self):
        known = getattr(self, "known", None)
        if known is None:
            return
        own, out = self.own_links, self.outside_links
        broken = [{"url": u, "status": known[u].status if known[u].status in f1_net.GONE else known[u].why}
                  for u in own + out if known[u].verdict == "gone"]
        broken += [{"url": u[:300], "status": "not a valid address"} for u in self.bad_links]
        lost = getattr(self, "lost_files", [])
        unsure = [{"url": u, "why": known[u].why, "down": known[u].down, "there": bool(known[u].status),
                   "own": self.net.same_site(u), "robots": known[u].why == f1_net.W_ROBOTS} for u in own + out if known[u].verdict == "unsure"]
        opened = [u for u in own if known[u].verdict != "unsure"]
        self.put("6.6", {"checked": len(opened), "broken": broken + lost},
                 f"up to {MAX_LINKS} links to your own pages and {MAX_OUTSIDE} to other websites, each opened once, plus the page's files",
                 total=self.total_links, picked=len(own), left_alone=self.left_alone, outside=len(out), outside_opened=len([u for u in out if known[u].verdict != "unsure"]),
                 unsure=sorted(unsure, key=lambda x: not x["own"])[:40], files=getattr(self, "checked_files", 0), accounted=True)

    def cut_short(self, e):
        """Time (or memory) ran out half way: stop the clock so the rest can be written down in peace."""
        self.ev["cut_short"] = type(e).__name__
        calm = getattr(requests, "calm", None)
        if calm:
            calm()

    def finish(self):
        """Fill in every row that was not reached, and take back every row this page can't answer."""
        self._broken_row()
        for cid in ("1.5", "1.6", "3.8", "4.3", "4.4", "6.6", "7.1", "7.2", "7.3", "7.4", "7.5",
                    "8.1", "8.2", "8.3", "8.4", "8.5", "8.6", "8.7"):
            if cid not in self.C:
                self.skip(cid, LIGHT_SKIPPED.get(cid) if self.light and cid in LIGHT_SKIPPED else R_TIME)
        if "facts" not in self.C["4.2"]:
            self._form_facts()
        if self.limited:
            for cid in CONTENT_ROWS:
                self.skip(cid, self.limited["reason"])
        elif not self.home["english"]:
            for cid in WORDING_ROWS:
                if not (cid in ("4.6", "5.2") and self._good(cid)):
                    self.skip(cid, R_LANGUAGE)

    def _good(self, cid):
        v = self.C[cid]["value"]
        return v is True or (isinstance(v, dict) and all(v.values()))


def urljoin_ok(base, u):
    return f1_net.join(base, u)[0] or ""


def is_home(u, homes):
    try:
        return any(f1_net.site_key(u) == f1_net.site_key(h) and f1_pages.page_key(u) == f1_pages.page_key(h)
                   and not urlparse(u).query for h in homes)
    except ValueError:
        return False


def read_page(u, r, why):
    """(Answer for the link, facts of the page or None) from a full GET of one of the site's pages."""
    if r is None:
        return why, None
    st = r.status_code
    if st in f1_net.GONE:
        return f1_net.Answer(u, "gone", st, "page not found"), None
    if not 200 <= st < 400:
        return f1_net.Answer(u, "unsure", st, f1_net.refused_words(st), down=st >= 500), None
    ctype = str(r.headers.get("Content-Type") or "").lower()
    if ctype and "html" not in ctype:
        return f1_net.Answer(u, "ok", st), None
    try:
        soup = f1_pages.page_soup(r)
    except f1_pages.TooManyTags:
        return f1_net.Answer(u, "unsure", st, "the page is too large to read"), None
    try:
        if rd.is_bot_check(soup, f1_net.text_of(r)):
            return f1_net.Answer(u, "unsure", st, "it asked our checker to prove that it is human (bot check)"), None
        facts = page_facts(soup, u)
    finally:
        f1_pages.let_go(soup)
    if facts["not_found"]:
        return f1_net.Answer(u, "gone", st, 'it opens a "page not found" page'), None
    return f1_net.Answer(u, "ok", st), facts


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--light"]
    light = "--light" in sys.argv[1:]
    name, url = args[0], args[1]
    outdir = args[2] if len(args) > 2 else "."
    os.makedirs(outdir, exist_ok=True)
    measure(name, url, outdir, light=light)
