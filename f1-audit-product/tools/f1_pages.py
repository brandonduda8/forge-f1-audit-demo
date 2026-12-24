#!/usr/bin/env python3
"""f1_pages.py - the Pro checkup's extra pages (beyond the homepage).

After the homepage has been measured (f1_measure.measure), the Pro checkup looks
at up to 4 more pages on the same site and checks each one for the on-page
basics: title, meta description, one H1, image alt text, page language, mobile
viewport, thin content, noindex, canonical link, and whether the page loads
without an error or a redirect.

* Pages come from the homepage's links (nav and header links first) and the
  site's sitemap, preferring pages that look like about, services, contact,
  pricing, products, menu or locations. Other hosts, files (PDFs, images...),
  anchors, links with a query string, and paths robots.txt disallows for us
  are never fetched.
* Every request goes through the `requests_mod` it is given (the guarded client
  in the self-serve runner), and responses already fetched while measuring the
  homepage are reused from `cache` instead of being fetched again.
* It stops cleanly before the run's request or time budget runs out: a page it
  did not get to is listed with every check "not measured", never failed.
* robots.txt means the same everywhere (robots_verdict): an answer is its rules, a 4xx means
  there are none, and an error or silence means we stay out of the other pages.
* robots.txt paths are compared in one normalized, percent-encoded form, and a
  redirect is followed one hop at a time: an address robots.txt disallows is not
  requested, and a page that redirects there is "not measured".
* Only 404 and 410 make a page "broken". Any other error (401, 403, 429, 5xx) or
  a bot-check page means the site refused our checker: "not measured".
* A malformed link or sitemap address (e.g. "http://[x/") is skipped, never fatal.

Nothing here touches the grade: these results are reported beside it.
"""
import functools
import gc
import re
import time
import unicodedata
from urllib.parse import quote, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

import f1_net
import f1_read as rd
import f1_trust

UA_TOKEN = "forge-f1-audit"         # the product token in f1_measure.UA, for robots.txt groups
MAX_PAGES = 4
MIN_TIME_S = 6.0                     # don't start a page fetch with less time left than this
FETCH_TIMEOUT_S = 15
THIN_WORDS = 150
TITLE_MAX = 65
DESC_MAX = 160
ROBOTS_MAX_BYTES = 500 * 1024
HOME_TAGS, PAGE_TAGS = 160_000, 50_000   # "<" signs in a page we still parse: each element costs about a kilobyte of memory
MAX_SITEMAP_LOCS = 2000
MAX_HOPS = 5                         # redirects followed for one extra page, each one a counted request
BROKEN_STATUS = (404, 410)           # the page is gone; any other error status means the site refused us
REDIRECT_STATUS = (301, 302, 303, 307, 308)
UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")

CHECKS = [
    ("status", "The page opens"),
    ("title", "Title"),
    ("meta_description", "Short text for Google"),
    ("h1", "One main headline"),
    ("alt_text", "Picture descriptions"),
    ("lang", "Language"),
    ("viewport", "Ready for phones"),
    ("thin_content", "Enough text"),
    ("noindex", "Google may list it"),
    ("canonical", "Main address of the page"),
]
LABEL = dict(CHECKS)
CONTENT_IDS = [cid for cid, _l in CHECKS if cid != "status"]

# preferred kinds of page, in order; matched against the words of the URL path
KEYWORDS = [
    ("about", {"about", "about-us", "aboutus", "our-story", "story", "team", "who-we-are"}),
    ("services", {"services", "service", "what-we-do", "solutions"}),
    ("contact", {"contact", "contact-us", "contactus", "get-in-touch", "quote", "estimate"}),
    ("pricing", {"pricing", "prices", "price", "rates", "plans", "packages"}),
    ("products", {"products", "product", "shop", "store", "catalog", "collections"}),
    ("menu", {"menu", "menus", "food", "drinks"}),
    ("locations", {"locations", "location", "find-us", "directions", "service-area", "areas", "areas-we-serve"}),
]
PAGE_EXT = {"", ".html", ".htm", ".php", ".asp", ".aspx", ".jsp", ".shtml", ".cfm"}
SRC_RANK = {"nav": 0, "page": 1, "sitemap": 2}
LOC_RE = re.compile(r"<loc>\s*([^<\s]{1,2000})\s*</loc>", re.I)
# "?page_id=2": how a website without nice addresses names its pages. Any other query is a copy, a filter or a session.
PAGE_QUERY = re.compile(r"^(?:page_id|p|page|pageid|id|pg|view)=[\w-]{1,60}$")
QUERY_PATH = re.compile(r"(?:/|\.(?:php|aspx?|cfm|jsp))$", re.I)

R_BUDGET = "our checker hit its time or request limit before it got to this page"
R_ROBOTS_FINAL = "the page sends visitors on to an address that your website asks robots not to visit (robots.txt)"
R_BAD_REDIRECT = "the page sends visitors on to an address that is not a valid web address"
R_CIRCLE = "the page sends visitors around in a circle"
R_HOPS = "the page sends visitors on too many times"


def r_refused(status):
    return f"your website refused our checker (HTTP {status})"


R_PACKED = "the page arrives packed in a way our checker can't open (compression)"
R_BOT_CHECK = "your website refused our checker and asked it to prove that it is human (bot-check page)"


ASK = "Send this to your web person: "         # audit_pipeline and report.js split a text on this


def quoted(s, n=80):
    """Words from the website, to put between our quotation marks: they can't end the quote or hide anything."""
    s = "".join(c for c in re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", str(s or "")[:2000]) if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn"))
    s = re.sub(r"[*`\[\]<>\\]", "", re.sub(r"[\"\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033\uff02]", "'", s))
    for _twice in (1, 2):                             # taking one out can put another one together
        s = re.sub(r"(?i)[a-z][\w+-]*\s*:\s*//+|\b(?:(?:javascript|vbscript|mailto)\s*:|data\s*:\s*\w+/|www\.)", "", s)
    s = s.strip()
    return s if len(s) <= n else s[:n - 3].rstrip() + "..."


# why a page can't be judged from its code, for an owner (f1_read.limits finds out which one it is)
LIMITS = {
    "javascript": "the page is put together inside the visitor's browser (JavaScript), and our checker only sees an almost empty page",
    "frame": "the page only shows another page inside a frame, and our checker can't look inside frames",
    "pictures": "almost everything on the page is inside pictures, and our checker can't read words in pictures",
    "forward": "this address only forwards visitors to another page, in a way our checker can't follow",
}


def plain_limit(limited):
    """The same {"code", "reason"} with the reason in everyday words."""
    return dict(limited, reason=LIMITS.get(limited.get("code"), limited.get("reason"))) if limited else limited


def _here(path):
    """A path from the website inside one of our sentences: plain address text, or no address at all."""
    path = str(path or "/")
    return path if len(path) <= 80 and re.fullmatch(r"[\w/.,;:@!$&'()+=?%~-]+", path) and "__" not in path else "one of our pages"


def _todo(seen, steps, ask):
    return f'{seen} {steps} {ASK}"{ask}"'


def _clean(s, n=120):
    return re.sub(r"\s+", " ", s or "").strip()[:n]


# ---------------------------------------------------------------- robots.txt (RFC 9309)

def parse_robots(text, token=UA_TOKEN):
    """Allow/Disallow rules that apply to one robot (us, unless told otherwise): its own group if the
    file has one, else '*'."""
    groups, cur, in_agents = [], None, False
    text = (text or "")[:ROBOTS_MAX_BYTES].lstrip("\ufeff\u00ef\u00bb\u00bf \t\r\n")      # a byte order mark is not part of the first line
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, val = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if not in_agents:
                cur = {"agents": [], "rules": []}
                groups.append(cur)
                in_agents = True
            cur["agents"].append(val.lower())
        elif key in ("allow", "disallow"):
            in_agents = False
            if cur is not None and val:
                cur["rules"].append((key == "allow", val))
        else:
            in_agents = False if key != "sitemap" else in_agents
    ours = [g for g in groups if any(a.split("/")[0] == token for a in g["agents"])]
    star = [g for g in groups if "*" in g["agents"]]
    rules = []
    for g in ours or star:
        rules += g["rules"]
    return rules


R_ROBOTS_ERROR = "the file with your rules for robots gave an error, so we stayed out of your other pages (robots.txt, HTTP %s)"
R_ROBOTS_SILENT = "we could not read your rules for robots, so we stayed out of your other pages (robots.txt)"


def robots_verdict(status, text="", looks_like_a_page=False):
    """The one rule for robots.txt, for every part of the checker (RFC 9309): (rules, why not).
    2xx: its rules, and a web page in its place has none. 4xx: there are no rules. An error of the server or no
    answer: nobody knows what it asks, so rules is None and other pages are left alone."""
    if status is None:
        return None, R_ROBOTS_SILENT
    if status >= 500 or 300 <= status < 400:
        return None, R_ROBOTS_ERROR % status
    return ([] if status >= 400 or looks_like_a_page else parse_robots(text)), None


def robots_sitemaps(text):
    text = (text or "").lstrip("\ufeff\u00ef\u00bb\u00bf")
    return [line.split(":", 1)[1].strip() for line in (text or "")[:ROBOTS_MAX_BYTES].splitlines()
            if line.split(":", 1)[0].strip().lower() == "sitemap" and ":" in line]


HAS_VALUE = {"unavailable_after", "max-snippet", "max-image-preview", "max-video-preview"}


def says_noindex(value, robots=("robots", "googlebot", "*")):
    """Does the text of a robots meta tag or an X-Robots-Tag header keep a page out of Google? Whole directives
    are compared: "max-image-preview:none" only switches off previews, and "noindexed" is no directive. In a header,
    "otherbot: noindex" speaks to that robot alone."""
    who = "*"
    for part in re.split(r"[,;\s]+", re.sub(r"\s*:\s*", ":", str(value or "")[:2000].lower())):
        name, colon, val = part.partition(":")
        if colon and name in HAS_VALUE:
            continue
        if colon:
            who, part = name, val.rpartition(":")[2]
        if part in ("noindex", "none") and who in robots:
            return True
    return False


def header_noindex(resp):
    """Does an X-Robots-Tag header hide the page from every robot, or from Google?"""
    return says_noindex((getattr(resp, "headers", None) or {}).get("X-Robots-Tag", ""))


def tag_noindex(soup):
    """Does a robots tag in the page do so?"""
    return any(says_noindex(m.get("content")) for m in soup.find_all("meta")
               if str(m.get("name") or "").strip().lower() in ("robots", "googlebot"))


@functools.lru_cache(maxsize=32768)
def norm_path(s):
    """A path in the one form robots.txt matching compares (RFC 9309 2.2.2): characters outside
    ASCII (as UTF-8) and unsafe ASCII percent-encoded, %xx in upper case, and %xx of an unreserved
    character decoded. So /caf\u00e9, /caf%c3%a9 and /caf%C3%A9 are the same path, and so are /%7Eme and /~me."""
    s = quote(s or "", safe="/:@!$&'()*+,;=?#[]%~")
    s = re.sub(r"%(?![0-9A-Fa-f]{2})", "%25", s)

    def fix(m):
        h = m.group(1).upper()
        c = chr(int(h, 16))
        return c if c in UNRESERVED else "%" + h
    return re.sub(r"%([0-9A-Fa-f]{2})", fix, s)


def rule_matches(pattern, path):
    """Does a robots.txt path (with * for anything and $ for the end) fit this path? Both normalized. The pieces
    between the stars are looked for one after the other, so no pattern can make this slow."""
    anchored = pattern.endswith("$")
    first, *rest = (pattern[:-1] if anchored else pattern).split("*")
    if not path.startswith(first):
        return False
    at = len(first)
    if not rest:
        return not anchored or at == len(path)
    last = rest.pop() if anchored else ""
    for piece in rest:
        found = path.find(piece, at)
        if found < 0:
            return False
        at = found + len(piece)
    return len(path) - len(last) >= at and path.endswith(last)


def robots_allowed(rules, path):
    """Longest matching rule wins; Allow wins a tie; no matching rule means allowed."""
    path = norm_path(path[:4000])
    if path == "/robots.txt":
        return True
    best_len, allow = -1, True
    for is_allow, pat in rules:
        pat = norm_path(pat)
        n = len(pat)
        if (n > best_len or (n == best_len and is_allow)) and rule_matches(pat, path):
            best_len, allow = n, is_allow
    return allow


# ---------------------------------------------------------------- choosing pages

def _origin(u):
    """(scheme, host[:port]) of a URL, or None when it is not a valid URL (e.g. "http://[x/")."""
    try:
        p = urlparse(u)
    except ValueError:
        return None
    return (p.scheme, (p.netloc or "").lower())


def page_key(u):
    """Dedupe key: same path with or without a trailing slash or index.html is one page."""
    p = urlparse(u)
    path = re.sub(r"/index\.(html?|php)$", "/", p.path or "/", flags=re.I)
    path = path.rstrip("/") or "/"
    return f"{path}?{p.query}" if page_query(p) else path


def page_query(p):
    """Is this address a page of its own because of what follows the question mark ("/?page_id=2")?"""
    return bool(PAGE_QUERY.match(p.query or "") and QUERY_PATH.search(p.path or "/"))


def shown_path(url):
    p = urlparse(url)
    return (p.path or "/") + (f"?{p.query}" if page_query(p) else "")


def _candidate(href, base, origin):
    """The absolute URL to check for a link, or None if it is not a same-site web page."""
    href = (href or "").strip()
    if not href or href.startswith("#"):
        return None
    try:
        full = urljoin(base, href)
        p = urlparse(full)
    except ValueError:                        # a malformed link ("http://[x/") is skipped, never fatal
        return None
    if p.scheme not in ("http", "https") or p.scheme != origin[0] or not _same_host((p.netloc or "").lower(), origin[1]):
        return None
    if (p.query and not page_query(p)) or p.params or p.username or p.password or "/cdn-cgi/" in p.path or len(full) > 2000:
        return None                           # query strings: duplicates and session links; /cdn-cgi/: Cloudflare's own
    last = (p.path or "/").rsplit("/", 1)[-1]
    ext = ("." + last.rsplit(".", 1)[-1].lower()) if "." in last else ""
    if ext not in PAGE_EXT:
        return None                           # a file, not a page
    return urlunparse((p.scheme, origin[1], p.path or "/", "", p.query, ""))


def _keyword(u):
    words = set(re.split(r"[/._]+", urlparse(u).path.lower()))
    words |= {w for part in list(words) for w in part.split("-")}
    for i, (_name, kws) in enumerate(KEYWORDS):
        if words & kws:
            return i
    return None


def _short_by_design(u):
    """Contact, menu and location pages do their job with few words."""
    i = _keyword(u)
    return KEYWORDS[i][0] if i is not None and KEYWORDS[i][0] in ("contact", "menu", "locations") else None


def _same_host(a, b):
    """www.example.com and example.com are one site to everyone but a computer."""
    strip = lambda h: h[4:] if (h or "").startswith("www.") else (h or "")    # noqa: E731
    return strip(a) == strip(b)


def homepage_links(soup):
    """[(href, source)] in page order; links in nav, header or role=navigation are 'nav'."""
    out = []
    for a in soup.find_all("a", href=True):
        nav = a.find_parent(["nav", "header"]) is not None or \
            a.find_parent(attrs={"role": "navigation"}) is not None
        out.append((a["href"], "nav" if nav else "page"))
    return out


def base_address(soup, url):
    tag = soup.find("base", href=True)
    return (_join(url, tag["href"]) if tag is not None else None) or url


def _join(base, href):
    try:
        return urljoin(base, (href or "").strip())
    except ValueError:
        return None


def sitemap_locs(xml_text):
    return LOC_RE.findall(xml_text or "")[:MAX_SITEMAP_LOCS]


def choose_pages(home_url, links, locs, rules=None, max_pages=MAX_PAGES):
    """Pick up to max_pages same-site pages: one of each preferred kind first, then the rest.

    links: [(href, source)] from the homepage; locs: sitemap URLs; rules: parsed robots rules
    (None = robots.txt unknown, so nothing is filtered here and the caller must not fetch)."""
    origin = _origin(home_url)
    home = page_key(home_url)
    cands, order = {}, 0
    for href, src in list(links) + [(u, "sitemap") for u in locs]:
        u = _candidate(href, home_url, origin)
        if not u:
            continue
        k = page_key(u)
        if k == home:
            continue
        if rules is not None and not robots_allowed(rules, shown_path(u)):
            continue
        if k in cands:
            c = cands[k]
            c["rank"] = min(c["rank"], SRC_RANK[src])
            continue
        cands[k] = {"url": u, "rank": SRC_RANK[src], "order": order, "kw": _keyword(u),
                    "depth": (urlparse(u).path or "/").strip("/").count("/")}
        order += 1
    pool = sorted(cands.values(), key=lambda c: (c["rank"], c["depth"], c["order"]))
    picked = []
    for i in range(len(KEYWORDS)):
        for c in pool:
            if c["kw"] == i and c not in picked:
                picked.append(c)
                break
        if len(picked) >= max_pages:
            break
    rest = [c for c in pool if c not in picked]
    rest.sort(key=lambda c: (c["kw"] is None, c["kw"] or 0, c["rank"], c["depth"], c["order"]))
    picked += rest[:max(0, max_pages - len(picked))]
    return [c["url"] for c in picked[:max_pages]]


# ---------------------------------------------------------------- checking one page

def _issue(cid, title, severity, detail):
    return {"id": cid, "title": title, "severity": severity, "detail": _clean(detail, 900)}


def _nm(cid, reason):
    return {"id": cid, "label": LABEL[cid], "reason": reason}


def unmeasured_page(url, reason, title=""):
    return {"url": url, "path": shown_path(url), "title": title, "issues": [], "passed": 0,
            "not_measured": [_nm(cid, reason) for cid, _l in CHECKS]}


class TooManyTags(Exception):
    """The page has more pieces than our checker can take apart in the memory it has."""


def _parse(markup, tags):
    n = markup.count(b"<" if isinstance(markup, bytes) else "<")
    if n > tags:
        raise TooManyTags(f"{n} tags")
    return BeautifulSoup(markup, "lxml")


def soup_of(raw, tags=PAGE_TAGS):
    """Parse a page's bytes when nobody said how its text is encoded: valid UTF-8 is UTF-8, anything
    else goes by the page's own <meta charset>, or the parser's best guess."""
    try:
        return _parse(raw.decode("utf-8"), tags)
    except UnicodeDecodeError:
        # a cut-off last character is not a reason to guess the encoding
        try:
            return _parse(raw[:-3].decode("utf-8") if len(raw) > 200 else raw, tags)
        except UnicodeDecodeError:
            return _parse(raw, tags)


def page_soup(resp, tags=PAGE_TAGS):
    """Parse a page. Without a charset in Content-Type, requests decodes HTML as Latin-1, so a
    UTF-8 link like /caf\u00e9 would read as /caf\u00c3\u00a9 (wrong page, wrong robots match); the raw
    bytes let the page speak for itself instead. Bytes that are valid UTF-8 with accents in them are UTF-8
    whatever the server says."""
    ctype = str((getattr(resp, "headers", None) or {}).get("Content-Type", "")).lower()
    raw = getattr(resp, "content", None)
    if isinstance(raw, bytes) and raw:
        if "charset=" not in ctype:
            return soup_of(raw, tags)
        try:
            return _parse(raw.decode("utf-8-sig"), tags)
        except UnicodeDecodeError:
            pass
    return _parse(resp.text or "", tags)


def let_go(soup):
    """Give a parsed page's memory back now: its parts point at each other, so only the collector can free them."""
    if soup is not None:
        soup.__dict__.clear()                # it points at its last part, and through that at every other one
    gc.collect()


_meta = rd.meta


def word_count(soup):
    """Words outside the menu, header and footer. Scripts written without spaces count two characters a word."""
    text = rd.PageText(soup.body or soup, skip=("nav", "header", "footer")).spaced
    cjk = len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", text))
    text = re.sub(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+", " ", text)
    return len(re.findall(r"[^\W_]+", text)) + cjk // 2


def check_content(url, resp, soup, home):
    """The nine content checks for one fetched HTML page. Returns (issues, passed, not_measured)."""
    issues, passed, nm = [], 0, []

    def ok():
        nonlocal passed
        passed += 1

    here_ = _here(shown_path(url))
    title = _clean(rd.page_title(soup), 300)
    if not title:
        issues.append(_issue("title", "This page has no title", "MAJOR", _todo(
            "Google makes up a title, or shows the bare address.", "Open the page settings and write a title of 30 to 60 characters.",
            f"Please add a title to {here_} (title tag).")))
    elif home.get("title") and title.lower() == home["title"].lower():
        issues.append(_issue("title", "Same title as the homepage", "MINOR", _todo(
            f'Its title is "{quoted(title)}", just like your homepage. Google can\'t tell the two apart.', "Give this page a title of its own.",
            f"Please give {here_} its own title (title tag).")))
    elif len(title) + rd.wide(title) > TITLE_MAX:
        issues.append(_issue("title", "The title is too long", "MINOR", _todo(
            f"It is {len(title)} characters long. Google often cuts titles off after about {30 if rd.wide(title) > len(title) / 2 else 60}.", "Put the most important words first and make it shorter.",
            f"Please shorten the title of {here_} to 60 characters or less (title tag).")))
    else:
        ok()

    md = _meta(soup, "description")
    desc = _clean(md.get("content") if md else "", 400)
    if not desc:
        issues.append(_issue("meta_description", "No short text for Google", "MINOR", _todo(
            "Google picks some words from the page to show under your link.", "Open the page settings and write one or two sentences about this page.",
            f"Please add a short text for Google to {here_} (meta description, 120 to 155 characters).")))
    elif home.get("description") and desc.lower() == home["description"].lower():
        issues.append(_issue("meta_description", "Same short text for Google as the homepage", "MINOR", _todo(
            "It is a copy of the text on your homepage.", "Write one or two sentences that are only about this page.",
            f"Please give {here_} its own short text for Google (meta description).")))
    elif len(desc) > (120 if rd.wide(desc) > len(desc) / 2 else DESC_MAX):
        issues.append(_issue("meta_description", "The short text for Google is too long", "MINOR", _todo(
            f"It is {len(desc)} characters long. Google may cut it off after about {100 if rd.wide(desc) > len(desc) / 2 else 155}.", "Make it shorter, with the most important words first.",
            f"Please shorten the text for Google on {here_} to 155 characters (meta description).")))
    else:
        ok()

    h1s = rd.main_headings(soup)
    if len(h1s) == 1:
        ok()
    elif not h1s:
        issues.append(_issue("h1", "No main headline", "MAJOR", _todo(
            "Visitors and Google use the main headline to see what a page is about.", "Add one at the top, in the largest heading style of your editor.",
            f"Please give {here_} one main headline (H1).")))
    else:
        issues.append(_issue("h1", "More than one main headline", "MINOR", _todo(
            f"This page has {len(h1s)} of them. One makes it clearest what the page is about.", "Keep the best one and set the others to the second heading style.",
            f"Please keep one main headline on {here_} and make the others second-level headings (one H1, the rest H2).")))

    a = f1_trust.alt_text(soup)
    if not a["n_images"]:
        nm.append(_nm("alt_text", "there are no pictures on this page"))
    elif a["missing_alt"] == 0:
        ok()
    else:
        sev = "MAJOR" if a["missing_alt"] > 0.2 * a["n_images"] else "MINOR"
        issues.append(_issue("alt_text", "Pictures have no description for blind visitors", sev, _todo(
            f"{a['missing_alt']} of {a['n_images']} pictures have none (alt text).", "Click each picture in your editor and write a few words about what it shows.",
            f"Please add a short description to every picture on {here_} (alt text).")))

    lg = f1_trust.page_lang(soup)
    if lg["valid"]:
        ok()
    else:
        found = f' It says "{quoted(lg["lang"], 20)}", and that is not a valid code.' if lg["lang"] else ""
        issues.append(_issue("lang", "The page doesn't say which language it is in", "MINOR", _todo(
            "Software that reads pages aloud needs this to say the words right." + found, "Look for a language setting in your site builder.",
            f"Please set the language of {here_} (lang attribute on the html tag).")))

    good, wrong = rd.viewport(soup)
    if good:
        ok()
    else:
        issues.append(_issue("viewport", "Not set up for phones", "MAJOR", _todo(
            wrong[:1].upper() + wrong[1:] + ".", "Look for a mobile setting in your site builder and turn it on.",
            f"Please make {here_} fit phone screens (viewport tag: width=device-width, initial-scale=1).")))

    short = _short_by_design(url)
    if short:
        nm.append(_nm("thin_content", f"a {short.rstrip('s')} page does its job with few words"))
    else:
        n = word_count(soup)
        if n >= THIN_WORDS:
            ok()
        else:
            issues.append(_issue("thin_content", "Very little text", "MINOR", _todo(
                f"We counted about {n} words, without the menu and the bottom of the page. We look for {THIN_WORDS}.",
                "Add what people ask you about this topic, in your own words.",
                f"Please add more text to {here_}. We will send you the words.")))

    in_page = tag_noindex(soup)
    if in_page or header_noindex(resp):
        where = "noindex tag" if in_page else "X-Robots-Tag header"
        issues.append(_issue("noindex", "This page tells Google to stay away", "MAJOR", _todo(
            f"A setting asks Google not to list it ({where}).", "If people should find this page, turn that off in the page settings.",
            f"Please let Google list {here_} again (remove the {where}).")))
    else:
        ok()

    canon = [l for l in soup.find_all("link", href=True)
             if "canonical" in [str(x).lower() for x in (l.get("rel") or [])]]
    fix_it = "This is a small change for your web person."
    if not canon:
        issues.append(_issue("canonical", "The page doesn't name its main address", "MINOR", _todo(
            "The same page can often be opened at more than one address. Without a main address, Google may see copies.", fix_it,
            f"Please add the main address to the code of {here_} (canonical link).")))
    else:
        here = resp.url or url
        try:
            target = urljoin(here, canon[0]["href"].strip())
            target_host = urlparse(target).hostname
        except ValueError:
            target = target_host = None
        if len(canon) > 1:
            issues.append(_issue("canonical", "The page names more than one main address", "MINOR", _todo(
                f"It names {len(canon)} of them, so Google may ignore them all.", fix_it,
                f"Please leave one main address in the code of {here_} (canonical link).")))
        elif target is None:
            issues.append(_issue("canonical", "The page's main address is not a valid address", "MINOR", _todo(
                "Google ignores an address that can't exist.", fix_it,
                f"Please correct the main address in the code of {here_} (canonical link).")))
        elif not _same_host((target_host or "").lower(), (urlparse(here).hostname or "").lower()):
            issues.append(_issue("canonical", "The page names another website as its main address", "MAJOR", _todo(
                f'It names "{quoted(target_host, 60)}". Google may list that website instead of this page.', fix_it,
                f"Please correct the main address in the code of {here_} so that it is our own (canonical link).")))
        elif page_key(target) != page_key(here) and not (page_query(urlparse(here)) and page_key(target) != "/"):
            issues.append(_issue("canonical", "The page names a different page as its main address", "MAJOR", _todo(
                f'It names "{quoted(urlparse(target).path or "/", 60)}". Google may leave this page out.', fix_it,
                f"Please correct the main address in the code of {here_} (canonical link).")))
        else:
            ok()
    return issues, passed, nm, title


def _classify(e):
    s = f"{type(e).__name__} {e}"
    if "BUDGET" in s or "BudgetExceeded" in s:
        return R_BUDGET, True
    if "BLOCKED" in s or "Blocked" in s:
        return "the page sends visitors on to an address that is not a public website", False
    if "TooLarge" in s or "larger than" in s:
        return "the page is too big for our checker", False
    if "TooManyRedirects" in s:
        return "the page sends visitors on too many times", False
    return "the page did not load this time", False


def check_page(url, resp, home, linked=True):
    """One page dict from a response (redirects already followed). linked: does the homepage link to it, or did
    only the site's list of pages (sitemap) name it?"""
    page = {"url": url, "path": shown_path(url), "title": "", "issues": [], "passed": 0,
            "not_measured": []}
    this = _here(page["path"])
    status = resp.status_code
    final = resp.url or url
    hops = len(getattr(resp, "history", None) or [])
    if status >= 400 and status not in BROKEN_STATUS:
        # 401, 403, 429, 5xx...: the site turned our checker away; that says nothing about the page
        return unmeasured_page(url, r_refused(status))
    if status >= 400:
        page["issues"].append(_issue("status", f"This page is missing (error {status})", "CRITICAL" if linked else "MINOR", _todo(
            f"A link to {this} on your website leads to an error. People who click it are stuck.", "Put the page back, or change the link.",
            f"Please put {this} back or fix the links to it (HTTP {status}).") if linked else _todo(
            f"Your list of pages for Google (sitemap) names {this}, but the page is gone.", "Put the page back, or take it off the list.",
            f"Please put {this} back or take it out of our list of pages (sitemap.xml, HTTP {status}).")))
        page["not_measured"] = [_nm(cid, "the page is missing")
                                for cid in CONTENT_IDS]
        return page
    off_site = _origin(final) != _origin(url)
    if hops:
        dest = final[:120] if off_site else (urlparse(final).path or "/")
        page["issues"].append(_issue("status", "This address sends people on to another one", "MINOR", _todo(
            f'{this} sends visitors on to "{quoted(dest, 80)}". That costs a little time.', "Change the link so that it goes straight there.",
            f"Please update our links to {this} so that they go straight to the final address (redirect).") if linked else _todo(
            f'Your list of pages for Google (sitemap) names {this}, and that sends visitors on to "{quoted(dest, 80)}".', "Put the final address on the list instead.",
            f"Please put the final address of {this} in our list of pages (sitemap.xml).")))
    else:
        page["passed"] += 1
    if off_site:
        page["not_measured"] = [_nm(cid, "the page sends visitors on to another website")
                                for cid in CONTENT_IDS]
        return page
    ctype = str((getattr(resp, "headers", None) or {}).get("Content-Type", "")).lower()
    if ctype and "html" not in ctype:
        page["not_measured"] = [_nm(cid, f"it is a file, not a web page ({quoted(ctype.split(';')[0], 40)})") for cid in CONTENT_IDS]
        return page
    if f1_net.packed(resp):
        return unmeasured_page(url, R_PACKED)
    try:
        soup = page_soup(resp)
    except TooManyTags:
        return unmeasured_page(url, "the page is too big for our checker")
    try:
        return _check_html(url, resp, soup, home, page, this, linked)
    finally:
        let_go(soup)


def _check_html(url, resp, soup, home, page, this, linked):
    if rd.is_bot_check(soup, f1_net.text_of(resp)):
        return unmeasured_page(url, R_BOT_CHECK)
    if rd.nothing_there(soup, f1_net.text_of(resp)):
        return unmeasured_page(url, "there was nothing to read on it")
    if rd.says_not_found(soup):
        page["passed"] = 0
        page["issues"] = [_issue("status", "This page says it can't be found", "CRITICAL", _todo(
            (f'A link to {this} on your website opens a "page not found" page. People who click it are stuck.' if linked else
             f'Your list of pages for Google (sitemap) names {this}, but it opens a "page not found" page.'), "Put the page back, or change the link.",
            f"Please put {this} back or fix the links to it."))]
        page["not_measured"] = [_nm(cid, "the page says it can't be found")
                                for cid in CONTENT_IDS]
        return page
    limited = rd.limits(soup, rd.page_text(soup))
    if limited:
        page["title"] = _clean(rd.page_title(soup))
        page["not_measured"] = [_nm(cid, plain_limit(limited)["reason"]) for cid in CONTENT_IDS]
        return page
    issues, passed, nm, title = check_content(url, resp, soup, home)
    page["issues"] += issues
    page["passed"] += passed
    page["not_measured"] += nm
    page["title"] = _clean(title)
    return page


# ---------------------------------------------------------------- the whole step

def budget_reason(req, need=1):
    """Why a new fetch must not start now, or None."""
    mx, count = getattr(req, "max_requests", None), getattr(req, "count", 0)
    if mx is not None and mx - count < need:
        return R_BUDGET
    dl = getattr(req, "deadline", None)
    if dl is not None and dl - time.monotonic() < MIN_TIME_S:
        return R_BUDGET
    return None


def _timeout(req):
    dl = getattr(req, "deadline", None)
    if dl is None:
        return FETCH_TIMEOUT_S
    return max(1.0, min(FETCH_TIMEOUT_S, dl - time.monotonic() - 3))


def _get(req, url, cache, ua):
    if cache is not None and url in cache:
        return cache[url]
    r = req.get(url, headers={"User-Agent": ua, **f1_net.PLAIN}, timeout=_timeout(req))
    if cache is not None:
        cache[url] = r
    return r


class _Stopped:
    """A redirect we did not follow (to another site or address): enough for check_page to report it."""

    def __init__(self, url, status, history):
        self.url, self.status_code, self.history = url, status, history
        self.headers, self.text = {}, ""


def fetch_page(req, url, cache, ua, rules, origin):
    """GET one extra page, following same-site redirects one counted request at a time and
    checking every address it redirects to against robots.txt before asking for it.
    Returns (response, None, False), or (None, why it is not measured, whether that is the budget)."""
    if cache is not None and url in cache:
        r = cache[url]                       # fetched (redirects followed) while measuring the homepage
        final = r.url or url
        if getattr(r, "history", None) and _origin(final) == origin and \
                not robots_allowed(rules, shown_path(final)):
            return None, R_ROBOTS_FINAL, False
        return r, None, False
    silent = getattr(req, "silent", None) or {}
    if url in silent:                        # it did not answer a moment ago: don't make it wait again
        return None, f"the page did not open: {silent[url]}", False
    history, cur = [], url
    for _hop in range(MAX_HOPS + 1):
        if history:
            why = budget_reason(req)
            if why:
                return None, why, True
        try:
            r = req.get(cur, headers={"User-Agent": ua, **f1_net.PLAIN}, timeout=_timeout(req), allow_redirects=False)
        except ValueError:
            # requests parses Location even when not following it; "http://[x/" raises here
            return None, R_BAD_REDIRECT, False
        loc = str((getattr(r, "headers", None) or {}).get("Location", "")).strip()
        if r.status_code not in REDIRECT_STATUS or not loc:
            r.history = history
            return r, None, False
        history.append(r)
        try:
            nxt = urljoin(cur, loc)
            p = urlparse(nxt)
        except ValueError:
            return None, R_BAD_REDIRECT, False
        if p.scheme not in ("http", "https") or _origin(nxt) != origin:
            return _Stopped(nxt, r.status_code, history), None, False   # not fetched
        if not robots_allowed(rules, p.path or "/"):
            return None, R_ROBOTS_FINAL, False
        nxt = urlunparse((p.scheme, p.netloc, p.path or "/", p.params, p.query, ""))
        if nxt == cur and not (getattr(r, "headers", None) or {}).get("Set-Cookie"):
            return None, R_CIRCLE, False
        cur = nxt
    return None, R_HOPS, False


def new_state():
    return {"selected": [], "pages": [], "note": None}


def finish_unmeasured(state, reason=R_BUDGET):
    """Mark every selected page not done yet as not measured (after an interruption)."""
    done = {p["url"] for p in state["pages"]}
    for u in state["selected"]:
        if u not in done:
            state["pages"].append(unmeasured_page(u, reason))
    return state


def check_pages(req, home_url, home_resp, ua, cache=None, max_pages=MAX_PAGES, state=None):
    """Choose and check up to max_pages extra pages. Fills and returns state:
    {"selected": [url], "pages": [page], "note": str | None}.

    home_url is the address the homepage was finally served from; home_resp its response."""
    st = state if state is not None else new_state()
    soup = page_soup(home_resp, HOME_TAGS)
    md = _meta(soup, "description")
    home = {"title": _clean(rd.page_title(soup), 300),
            "description": _clean(md.get("content") if md else "", 400)}
    links = homepage_links(soup)
    base = base_address(soup, home_url)
    md = None                                # one part keeps the whole page alive
    let_go(soup)
    if base != home_url:                     # the homepage's relative links start somewhere else
        links = [(_join(base, h) or h, src) for h, src in links]
    origin = _origin(home_url)

    robots_url = urljoin(home_url, "/robots.txt")
    rules, robots_text, robots_why = None, "", None
    why = None if (cache and robots_url in cache) else budget_reason(req)
    if why:
        robots_why = why
    else:
        try:
            silent = (getattr(req, "silent", None) or {}).get(robots_url)
            if silent:                       # it did not answer a moment ago: don't make it wait again
                raise OSError(silent)
            rr = _get(req, robots_url, cache, ua)
            robots_text = f1_net.text_of(rr)
            page = re.search(r"<\s*(!doctype html|html|head|body)\b", robots_text[:3000], re.I) is not None
            rules, robots_why = robots_verdict(rr.status_code, robots_text, page)
            robots_text = "" if page or rr.status_code != 200 else robots_text
        except Exception as e:     # noqa: BLE001 - every failure becomes "not measured"
            reason, budget = _classify(e)
            robots_why = reason if budget else R_ROBOTS_SILENT

    # the sitemap: /sitemap.xml, or the first same-site Sitemap: line in robots.txt
    locs = []
    if rules is not None:
        tried = []
        sm_urls = [urljoin(home_url, "/sitemap.xml")] + [u for u in robots_sitemaps(robots_text)
                                                          if _origin(u) == origin]
        for sm in sm_urls:
            if locs or len(tried) >= 2:
                break
            if sm in tried:
                continue
            tried.append(sm)
            if not robots_allowed(rules, urlparse(sm).path or "/"):
                continue
            if not (cache and sm in cache) and budget_reason(req, need=2):
                break
            try:
                r = _get(req, sm, cache, ua)
            except Exception:      # noqa: BLE001 - no sitemap: homepage links still count
                continue
            if r.status_code != 200:
                continue
            body = f1_net.text_of(r)
            if re.search(r"<sitemapindex", body, re.I):
                child = [u for u in sitemap_locs(body) if _origin(u) == origin
                         and robots_allowed(rules, urlparse(u).path or "/")][:1]
                if child and ((cache and child[0] in cache) or not budget_reason(req, need=2)):
                    try:
                        cr = _get(req, child[0], cache, ua)
                        if cr.status_code == 200:
                            locs = sitemap_locs(f1_net.text_of(cr))
                    except Exception:  # noqa: BLE001
                        pass
            else:
                locs = sitemap_locs(body)

    st["selected"] = choose_pages(home_url, links, locs, rules, max_pages)
    linked = {page_key(u) for u in (_candidate(h, home_url, origin) for h, _src in links) if u}
    if robots_why:
        # without robots.txt we may not fetch; list what we would have checked
        st["note"] = robots_why
        st["pages"] = [unmeasured_page(u, robots_why) for u in st["selected"]]
        return st
    if not st["selected"]:
        st["note"] = "we found no other pages in the links on your homepage or in your list of pages (sitemap)"
        return st

    stopped = None
    for u in st["selected"]:
        if stopped is None and not (cache and u in cache):
            stopped = budget_reason(req)
        if stopped:
            st["pages"].append(unmeasured_page(u, stopped))
            continue
        try:
            r, why, budget = fetch_page(req, u, cache, ua, rules, origin)
            if r is None:
                if budget:
                    stopped = why
                st["pages"].append(unmeasured_page(u, why))
            else:
                st["pages"].append(check_page(u, r, home, linked=page_key(u) in linked))
        except Exception as e:     # noqa: BLE001 - every failure becomes "not measured"
            reason, budget = _classify(e)
            if budget:
                stopped = reason
            st["pages"].append(unmeasured_page(u, reason))
    return st
