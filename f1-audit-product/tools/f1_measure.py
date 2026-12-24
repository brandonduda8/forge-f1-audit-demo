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

--light: a polite prospect check. Exactly three requests: the homepage, /robots.txt and
/sitemap.xml.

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
MAX_RESOURCES = 150
MAX_LINKS = 25                       # links to the site's own pages opened (the sales page's promise)
MAX_OUTSIDE = 8                      # links to other websites opened
CRAWL = 5                            # pages of the site read in full
BIG_IMAGE = 500 * 1024
SLOW_MS = 600                        # a slower first answer is timed again (full run only)
# requests kept back for checks that run after the links and the files
RESERVE_FOR_PROBES = 3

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
R_TIME = "our checker hit its time or request limit before this check"
# networks and services that turn every checker away, so opening the link would prove nothing
CLOSED_DOORS = re.compile(r"(^|\.)(facebook|fb|instagram|linkedin|twitter|x|tiktok|youtube|youtu|yelp|pinterest|nextdoor|threads|google|goo|g|apple|"
                          r"bbb|angi|angieslist|homeadvisor|thumbtack|houzz|amazon|tripadvisor|opentable|doordash|ubereats|grubhub|whatsapp|wa|"
                          r"m|messenger|snapchat|reddit|etsy|ebay|paypal|venmo|zillow|indeed|calendly)\.(com|net|me|be|gl|page|co|app)$", re.I)
# addresses that belong to a social network or directory, not to the business
NOT_OWN_SITE = {"facebook.com", "instagram.com", "yelp.com", "linkedin.com", "x.com", "twitter.com", "tiktok.com", "linktr.ee", "youtube.com",
                "nextdoor.com", "pinterest.com", "hugedomains.com", "dan.com", "afternic.com", "sedo.com", "sedoparking.com", "bodis.com",
                "godaddy.com"}


def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ttfb(url):
    t0 = time.time()
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=30, allow_redirects=True)
        ttfb_ms = r.elapsed.total_seconds() * 1000
        return r, ttfb_ms, t0
    except Exception:
        return None, None, t0


def cert_info(host, timeout=8):
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=timeout) as s:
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


def page_facts(soup, url=""):
    """What one page of the site says, for the checks that look across the pages that were read."""
    t = rd.PageText(soup.body or soup)
    lic, lic_denied = rd.says_license(t)
    gua, _ = rd.says_guarantee(t)
    f = rd.forms(soup)
    return {"url": url, "limited": f1_pages.plain_limit(rd.limits(soup, t)), "english": rd.is_english(soup, t),
            "not_found": rd.says_not_found(soup),
            "hours": rd.says_hours(soup, t), "area": rd.says_area(soup, t), "address": rd.says_address(soup, t),
            "response": rd.says_response(t), "reviews": rd.says_reviews(soup, t), "about": rd.says_about(soup, t),
            "license": lic, "license_denied": lic_denied, "guarantee": gua,
            "form": "contact" in f["kinds"] or bool(f["service"]), "form_kinds": f["kinds"], "service": f["service"],
            "frame": f["frame"], "tel": any(rd.tel_ok(a["href"]) for a in rd.tel_links(soup)),
            "phone": bool(rd.phones_in(t)), "booking": rd.booking_link(soup)[0],
            "mail": rd.shows_mail(soup, t),
            "next_step": rd.has_next_step(soup)}


def same_site_links(soup, base, net):
    """(distinct addresses on this site in page order, links whose address no browser could open)."""
    own, outside, bad = {}, {}, []
    for a in soup.find_all("a", href=True):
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

    r, ttfb_ms, _ = ttfb(url)
    if r is None:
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
    if ctype and ("html" not in ctype and not ctype.startswith("text/")) and not looks_html(r.text):
        return fatal(f"the address opens a file, not a web page ({f1_pages.quoted(ctype, 40)})")
    soup = f1_pages.page_soup(r)
    if rd.is_bot_check(soup, r.text):
        return fatal("your website asked our checker to prove that it is human, so we never saw your homepage (bot-check page)")
    if urlparse(final).path.rstrip("/").endswith("/password") and soup.find("input", type="password") is not None:
        return fatal("the shop isn't open to visitors yet: it asks for a password")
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
        self.text = text = rd.PageText(soup.body or soup)
        self.home = page_facts(soup, self.final)
        self.limited = self.home["limited"]
        if self.limited:
            self.ev["limited"] = dict(self.limited)
        types = rd.schema_types(soup)
        self.ev["kind"] = rd.business_kind(soup, text, types) if not self.limited else {"id": "unknown", "from": ""}

        put("1.1", round(self.ttfb_ms, 0), "the time until your homepage started to answer, from one server of ours",
            "timed once", tries=1)
        put("2.1", *self._viewport(soup))
        tel = [a["href"] for a in rd.tel_links(soup) if rd.tel_ok(a["href"])]
        tel += [m.group(0) for el in soup.find_all(onclick=True)
                for m in [re.search(r"tel:\+?[\d().\- ]{7,}", str(el["onclick"]))] if m]
        phones = rd.phones_in(text)
        put("2.4", tel, "phone links in the homepage's code", phones=phones[:3],
            dead=sum(1 for a in rd.tel_links(soup) if not rd.tel_ok(a["href"])))
        title = rd.page_title(soup)
        md = rd.meta(soup, "description")
        md = rd.squash(str(md.get("content") or "")) if md else ""
        put("3.1", {"title": title, "len": len(title)}, "the title in the homepage's code", generic=rd.generic_title(title))
        put("3.2", {"description": md[:200], "len": len(md)}, "the description in the homepage's code")
        h1s = rd.main_headings(soup)
        put("3.3", {"h1_count": len(h1s), "h1s": h1s[:5]}, "the main headlines in the homepage's code (H1)",
            all=len(soup.find_all("h1")))
        put("3.4", types, "the business details in the homepage's code (schema.org)", unreadable=rd.json_ld(soup)[1])
        put("3.5-linked", bool(rd.map_link(soup)), "links to, or a map from, Google on the homepage", how=rd.map_link(soup))
        put("3.7", {"https": self.final.startswith("https://"), "cert": None}, "the address the homepage was finally served from",
            given=self.url)
        self._phone_row()
        found = []
        for f in soup.find_all("form"):
            fields = [i.get("name") or i.get("type") for i in f.find_all(["input", "textarea", "select"])]
            found.append({"action": f.get("action"), "fields": fields[:12], "n_fields": len(fields)})
        put("4.2", {"n_forms": len(found), "forms": found[:3]}, "forms and embedded form services in the page's code (never submitted)")
        stock = [u for _k, u, _l in rd.page_files(soup) if rd.is_stock(urljoin_ok(self.base, u))]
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

    def _phone_row(self):
        """4.1: is there a phone number where people look first?"""
        soup = self.soup
        heads = [h for h in soup.find_all("header") if h.find_parent(["article", "section", "aside", "footer"]) is None] or \
                [h for h in soup.find_all(attrs={"role": "banner"})]
        top_text = rd.PageText(soup.body or soup, skip=("footer", "nav") if heads else ("footer",)).head(600 if heads else 1500)
        sample = [p for h in heads for p in rd.phones_in(rd.PageText(h))]
        sample += [p for p in rd.phones_in(top_text) if p not in sample]
        shown = bool(sample)
        if not shown:
            links = [a for h in heads for a in rd.tel_links(h)]
            h1 = soup.find("h1")                     # call buttons above the main heading or right under it
            if h1 is not None:
                links += [a for a in h1.find_all_previous("a", href=True) + h1.find_all_next("a", href=True, limit=3)
                          if a.find_parent("footer") is None]
            elif not heads:
                links = [a for a in rd.tel_links(soup) if a.find_parent("footer") is None][:2]
            shown = any(rd.tel_ok(a["href"]) and rd.shows_phone(a) for a in links)
        everywhere = rd.phones_in(self.text)
        self.put("4.1", {"phone_in_header_or_hero": shown, "sample": (sample or everywhere)[:3]},
                 "phone numbers and call links at the top of the homepage",
                 elsewhere=bool(everywhere) or self.home["tel"],
                 other_ways=self.home["form"] or self.home["mail"] or bool(self.home["booking"]))

    def _wording_rows(self):
        """Rows about what the site says. Judged over every page that was read."""
        put, all_pages = self.put, [self.home] + [p for p in self.pages if not p["limited"] and not p["not_found"]]
        n = len(all_pages)
        where = "on your homepage" if n == 1 else f"on your homepage or the {f'{n - 1} other pages' if n > 2 else 'other page'} we read"
        def any_(k): return any(p[k] for p in all_pages)
        m = "the wording of the pages that were read"
        put("4.5", any_("response"), m, where=where)
        put("4.6", {"hours_stated": any_("hours"), "service_area_stated": any_("area")}, m, where=where, address=any_("address"),
            hours_link=any(rd.HOURS_LINK.search(rd.squash(a.get_text(" ", strip=True)).lower()) for a in self.soup.find_all("a")))
        put("5.2", any_("reviews"), m, where=where)
        put("6.1", any_("about"), m, where=where)
        put("6.2", any_("license"), m, where=where, denied=any_("license_denied"))
        put("6.5", any_("guarantee"), m, where=where)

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
        if self.light:
            try:
                r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
                return r.status_code, (r.text or "")
            except Exception:                        # noqa: BLE001
                return None, ""
        r, _why = self.net.page(url, timeout=timeout)
        return (r.status_code, r.text or "") if r is not None else (None, "")

    def _robots(self):
        """/robots.txt, once, before any other address on the site, and obeyed from here on (full run)."""
        self.robots_status, text = self._get(urljoin(self.final, "/robots.txt"))
        if self.robots_status == 200 and not looks_html(text):
            self.robots_text = text
            self.net.rules = f1_pages.parse_robots(text)
        elif self.robots_status == 200:
            self.robots_status = "a web page"        # the site answers every address with a page

    def _sitemap(self):
        def real(st, text):
            return st == 200 and not looks_html(text)
        named = []
        for s in f1_pages.robots_sitemaps(self.robots_text):
            full, _bad = f1_net.join(urljoin(self.final, "/robots.txt"), s)
            if full:
                named.append(full)
        main = urljoin(self.final, "/sitemap.xml")
        skipped = not self.light and not self.net.allowed(main)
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
        robots_meta = " ".join(str(m.get("content") or "") for m in self.soup.find_all("meta")
                               if str(m.get("name") or "").strip().lower() in ("robots", "googlebot")).lower()
        if re.search(r"\b(noindex|none)\b", robots_meta) or f1_pages.header_noindex(self.r):
            blocked.append("noindex")
        self.put("3.8", {"robots": self.robots_status, "sitemap_xml": st, "sitemap_index_guess": guess},
                 "the usual addresses for a list of pages and for rules for robots (sitemap.xml, robots.txt)",
                 found=found, named=named[:3], blocked=blocked, skipped=skipped, accounted=True)

    def _time_again(self):
        """A slow first answer can be a sleeping server or a busy moment: time it twice more and keep the best."""
        best, tries = self.ttfb_ms, 1
        for _ in range(2):
            if self.net.time_left() < 40 or self.net.room() < 60:
                break
            a, _final = self.net._follow("GET", self.final, 15)
            if isinstance(a, f1_net.Answer):
                break
            tries += 1
            best = min(best, a.elapsed.total_seconds() * 1000)
            f1_net._close(a)
        self.put("1.1", round(best, 0), "the time until your homepage started to answer, from one server of ours",
                 "timed once" if tries == 1 else f"the fastest of {tries} tries", tries=tries)

    def _certificate(self):
        row = self.C["3.7"]
        host = urlparse(self.final).hostname
        if self.final.startswith("https://"):
            row["value"]["cert"] = cert_info(host)
        elif urlparse(self.final).port in (None, 80):
            r, _why = self.net.page("https://" + host + "/", timeout=8)
            row["facts"]["https_works"] = r is not None and r.status_code < 400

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
        known, facts, unread = {}, {}, []            # known: address -> Answer
        for u in crawl:
            if is_home(u, homes):
                known[u], facts[u] = f1_net.Answer(u, "ok", 200), self.home
                continue
            r, why = got.get(u) or (None, f1_net.Answer(u, "unsure", why=f1_net.W_TIME))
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
        links = [u for _k, _i, u in sorted(ranked)]
        info = {"links": links[:3], "target": None, "state": "none"}
        service, address = rd.booking_link(self.soup)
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
                            form=page["form"], limited=page["limited"], frame=bool(page["frame"]))
        elif service:
            info.update(state="service", service=service, target=address)
        else:
            for u, a in outside.items():
                if rd.contact_rank(a, u) is not None and rd.social_net(u) is None:
                    info.update(state="outside", target=u)
                    break
        self.contact = info
        good = bool(info.get("ok")) or info["state"] == "service"
        self.put("4.4", {"steps_to_send": 2 if good else "unverifiable", "contact_links": links[:3], "form_or_tel_on_target": good},
                 "the homepage, then its contact, quote or booking link", accounted=True, contact=info,
                 home_form=self.home["form"], home_tel=self.home["tel"], home_mail=self.home["mail"], home_phone=self.home["phone"])

    def _form_facts(self):
        """4.2 needs to know about the contact page too, which is only read in a full run."""
        row = self.C["4.2"]
        contact = dict(self.contact)
        if not contact:
            link = None
            for a in self.soup.find_all("a", href=True):
                full, _bad = f1_net.join(self.base, a["href"])
                if full and not is_home(full, {self.final, self.url}) and rd.contact_rank(a, full) is not None and \
                        rd.social_net(full) is None:
                    link = full
                    break
            contact = {"state": "unread" if link else "none", "target": link}
        row["facts"] = {"kinds": self.home["form_kinds"], "service": self.home["service"], "frame": self.home["frame"],
                        "booking": rd.booking_link(self.soup)[0], "contact": contact,
                        "elsewhere": next((p["url"] for p in self.pages if p["form"]), None),
                        "phone": self.home["phone"] or self.home["tel"], "mail": self.home["mail"], "accounted": True}

    # ---------------------------------------- pictures, scripts, style files

    def _files(self):
        net, files, bad = self.net, {}, []
        for kind, u, lazy in rd.page_files(self.soup):
            full, wrong = f1_net.join(self.base, u)
            if wrong:
                bad.append(u)
            elif full and "/cdn-cgi/" not in full:
                k, l = files.get(full, (kind, lazy))
                files[full] = (k, l and lazy)
        order = list(files)[:MAX_RESOURCES]
        blocked = [u for u in order if not net.allowed(u)]
        ask = [u for u in order if u not in blocked][:max(0, net.room())]
        ans = net.many(net.weigh, ask, 14)
        eager = late = 0
        unknown, floor, lost, reasons = [], False, [], {}
        images = []
        for u, (kind, lazy) in files.items():
            a = ans.get(u) or f1_net.Answer(u, "unsure", why=f1_net.W_ROBOTS if u in blocked else f1_net.W_TIME)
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
        broken += [{"url": u, "status": "not a valid address"} for u in self.bad_links]
        lost = getattr(self, "lost_files", [])
        unsure = [{"url": u, "why": known[u].why, "down": known[u].down, "there": bool(known[u].status)} for u in own + out if known[u].verdict == "unsure"]
        opened = [u for u in own if known[u].verdict != "unsure"]
        self.put("6.6", {"checked": len(opened), "broken": broken + lost},
                 f"up to {MAX_LINKS} links to your own pages and {MAX_OUTSIDE} to other websites, each opened once, plus the page's files",
                 total=self.total_links, picked=len(own), left_alone=self.left_alone, outside=len(out), outside_opened=len([u for u in out if known[u].verdict != "unsure"]),
                 unsure=unsure[:30], files=getattr(self, "checked_files", 0), accounted=True)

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
    soup = f1_pages.page_soup(r)
    if rd.is_bot_check(soup, r.text):
        return f1_net.Answer(u, "unsure", st, "it asked our checker to prove that it is human (bot check)"), None
    facts = page_facts(soup, u)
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
