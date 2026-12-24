"""f1_read.py - reads a small-business web page the way a careful person would.

Pure functions on an already fetched page: no network, nothing guessed. f1_measure and
f1_pages use them so one fact (is there a phone number, a contact form, opening hours...) is
worked out in one place.

The rule everywhere: match whole words and real shapes ("(630)555-0123", "Mon-Fri 9-5"), not
pieces of words ("book" in "facebook", "owner" in "homeowner"), and when a page can't be
judged (drawn by JavaScript, another language, a frame around another site) say so.
"""
import json
import re
from urllib.parse import unquote, urlparse

BLOCKS = {"address", "article", "aside", "blockquote", "br", "dd", "details", "div", "dl", "dt", "fieldset",
          "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li",
          "main", "nav", "ol", "option", "p", "pre", "section", "select", "summary", "table", "tbody", "td",
          "tfoot", "th", "thead", "tr", "ul"}
SPACED = {"a", "button", "label", "input", "textarea", "img", "svg", "iframe"}
SILENT = {"script", "style", "noscript", "template", "title", "head", "svg"}
MAX_TEXT = 200_000


def squash(s):
    return re.sub(r"\s+", " ", s or "").strip()


_FOLD = {0x00AD: None, 0x200B: None, 0x200C: None, 0x200D: None, 0x2060: None, 0xFEFF: None,
         0x200E: None, 0x200F: None, 0x202A: None, 0x202C: None,
         0x2019: "'", 0x2018: "'", 0x201C: '"', 0x201D: '"', 0xFF0B: "+", 0xFF08: "(", 0xFF09: ")"}
for _c in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212, 0x00B7, 0x2022):
    _FOLD[_c] = "-"
for _c in (0x00A0, 0x1680, 0x202F, 0x205F, 0x3000, *range(0x2000, 0x200B)):
    _FOLD[_c] = " "


def fold(s):
    """Look-alike spaces, dashes and quotes as plain ones; invisible characters dropped."""
    return (s or "").translate(_FOLD)


class PageText:
    """The readable words of a page (or part of it), one block of the page per line.

    joined: pieces inside one line touch, as they do on screen when a number is split over tags;
    spaced: every piece is kept apart, so "Home" and "About" never become "HomeAbout"."""

    def __init__(self, node, skip=()):
        joined, spaced, size = [], [], 0
        skip = SILENT | set(skip)
        stack = [(node, False)]
        while stack:
            n, closing = stack.pop()
            name = getattr(n, "name", None)
            if name is None:
                if type(n).__name__ != "NavigableString":
                    continue                         # comments, doctype, CDATA
                s = str(n)
                joined.append(s.replace("\n", " "))
                spaced.append(s.replace("\n", " ") + " ")
                size += len(s)
                if size > MAX_TEXT:
                    break
                continue
            if name in BLOCKS:
                joined.append("\n")
                spaced.append("\n")
            elif name in SPACED:
                joined.append(" ")
            if closing or (name in skip and n is not node):
                continue
            stack.append((n, True))
            kids = getattr(n, "contents", None) or []
            stack.extend((k, False) for k in reversed(kids))
        self.joined = _tidy("".join(joined))
        self.spaced = _tidy("".join(spaced))
        self.flat = squash(self.spaced)
        self.low = self.flat.lower()
        self._low_joined = squash(self.joined).lower()

    def find(self, rx):
        return rx.search(self.low) or rx.search(self._low_joined)

    def words(self):
        return len(re.findall(r"[^\W_]+", self.spaced))

    def head(self, chars):
        t = PageText.__new__(PageText)
        t.joined, t.spaced = self.joined[:chars], self.spaced[:chars]
        t.flat = squash(t.spaced)
        t.low, t._low_joined = t.flat.lower(), squash(t.joined).lower()
        return t


def _tidy(s):
    s = re.sub(r"[^\S\n]+", " ", fold(s))
    return re.sub(r" ?\n[ \n]*", "\n", s).strip()


# ---------------------------------------------------------------- phone numbers

SEP = r"[ .\-/]{0,3}"
NANP = re.compile(r"(?<![\w$€£/#\-])(?<!\d[.,])(?P<cc>\+?1[ .\-]{0,3})?(?P<area>\([2-9]\d{2}\)|[2-9]\d{2})(?P<s1>" + SEP + r")"
                  r"(?P<ex>\d{3})(?P<s2>[ .\-]{0,3})(?P<last>\d{4})(?!\d|[.,/:]\d|-\d)")
INTL = re.compile(r"(?<![\w+])\+\d{1,3}[ .\-]{0,2}(?:\(0?\d{1,4}\)[ .\-]{0,2})?\d{1,5}(?:[ .\-]{0,2}\d{2,5}){1,4}(?!\d)")
ZERO = re.compile(r"(?<![\w$€£.,/#+\-])\(?0\d{1,4}\)?(?P<s>[ \-]{0,2})\d{2,5}(?:[ \-]{0,2}\d{2,5}){1,2}(?!\d|[.,:/]\d|-\d)")
AU = re.compile(r"(?<![\w$.,/#+\-])1[38]00[ \-]\d{3}[ \-]\d{3}(?!\d)")
VANITY = re.compile(r"(?<![\w$#])(?:(?:\+?1[ .\-]{1,2})\(?8(?:00|33|44|55|66|77|88)\)?[ .\-]{0,2}|\(?8(?:00|33|44|55|66|77|88)\)?-)"
                    r"(?=[A-Z0-9\-]{0,8}[A-Z]{3})[A-Z0-9](?:-?[A-Z0-9]){6,9}(?![A-Za-z0-9])")
VANITY_LOCAL = re.compile(r"(?<![\w$#\-])(?:1-)?(?:\([2-9]\d{2}\) ?|[2-9]\d{2}-)(?=[A-Z0-9\-]{3,8}(?![\w\-]))(?:[A-Z0-9]{3}-[A-Z]{4}|[A-Z]{3}-[A-Z0-9]{4})(?![\w\-])")
PHONE_WORD = re.compile(r"(?:\b(?:phone|tel|telephone|call|calls|text|ph|mobile|cell|contact|us|office|direct|ring|t|p|m|c)\b)"
                        r"[\W_]*(?:(?:us|now|today|at|on|number|no|#|fax)[\W_]*){0,3}$", re.I)
NOT_PHONE = re.compile(r"(?:#|\b(?:orders?|invoice|item|sku|part|model|serial|tracking|account|acct|policy|licen[sc]e|lic|"
                       r"permit|reg|registration|registered|ein|vat|abn|id|isbn|upc|ean|ref|reference|case|claim|"
                       r"certificate|cert|member|dot|usdot|npi|fax|f|roc|ccb|cslb)\b"
                       r"[\s.:#]*(?:(?:no|number|num|nr|id|is)\b)?[\s.:#]*)$", re.I)


def find_phones(text):
    """Phone numbers as written in one piece of text. Dates, prices, ZIP+4 and order numbers are not."""
    text, out = fold(text), []

    def add(m):
        line = text[max(0, m.start() - 40):m.start()].rsplit("\n", 1)[-1]
        if NOT_PHONE.search(line) and not PHONE_WORD.search(line):
            return
        out.append((m.start(), squash(m.group(0))))
    for m in NANP.finditer(text):
        area = m.group("area").strip("()")
        bare = not m.group("s1") and not m.group("s2") and "(" not in m.group("area")
        if bare and (m.group("ex")[0] in "01" or area[1:] == "11"):
            continue                                 # ten digits in a row that can't be a number
        if bare and len(set(m.group(0))) < 3:
            continue
        if m.group("s1") == m.group("s2") == " " and "(" not in m.group("area") and \
                area.endswith("0") and m.group("ex").endswith("00") and m.group("last").endswith("00"):
            continue                                 # "250 500 1000": figures side by side
        add(m)
    for m in INTL.finditer(text):
        if 8 <= len(re.sub(r"\D", "", m.group(0))) <= 15:
            add(m)
    for m in ZERO.finditer(text):
        n = len(re.sub(r"\D", "", m.group(0)))
        seps = re.search(r"\d[ \-)]", m.group(0))
        line = text[max(0, m.start() - 40):m.start()].rsplit("\n", 1)[-1]
        if (9 <= n <= 11 and seps) or (n == 11) or (n == 10 and PHONE_WORD.search(line)):
            add(m)
    for rx in (AU, VANITY, VANITY_LOCAL):
        for m in rx.finditer(text):
            add(m)
    seen, res = set(), []
    for _pos, p in sorted(out):
        k = re.sub(r"\W", "", p).lower().lstrip("+")
        k = k[1:] if len(k) == 11 and k[0] == "1" else k
        if k not in seen:
            seen.add(k)
            res.append(p)
    return res


def phones_in(t):
    """Phone numbers in a PageText, also when a number is split over several tags."""
    out = find_phones(t.spaced)
    digits = {re.sub(r"\W", "", p) for p in out}
    return out + [p for p in find_phones(t.joined) if re.sub(r"\W", "", p) not in digits]


def tel_ok(href):
    """A tel: link that really dials something ("tel:" and "tel:#" don't)."""
    m = re.match(r"\s*(?:tel|callto):(.*)$", unquote(str(href or "")), re.I | re.S)
    if not m:
        return False
    num = re.split(r"[;,]|ext|x", m.group(1), maxsplit=1)[0] if re.search(r"\d", m.group(1)) else m.group(1)
    return len(re.sub(r"[^0-9A-Za-z]", "", num)) >= 5 and len(re.findall(r"\d", num)) >= 3


def tel_links(node):
    return [a for a in node.find_all("a", href=True) if re.match(r"\s*(tel|callto):", a["href"], re.I)]


CALL_WORDS = re.compile(r"\b(call|calls|phone|telephone|tel|ring|dial|talk|speak|contact|mobile|cell)\b", re.I)


def shows_phone(a):
    """Does this tel: link look like a phone link to a visitor (a number, "Call us", a phone icon)?"""
    label = squash(" ".join([a.get_text(" ", strip=True), a.get("aria-label") or "", a.get("title") or ""] +
                            [i.get("alt") or "" for i in a.find_all("img")]))
    if not label:
        return a.find(["svg", "i", "img", "span"]) is not None
    return bool(CALL_WORDS.search(label) or find_phones(label) or re.search(r"\d{3}\D*\d{3,4}", fold(label)))


# ---------------------------------------------------------------- business data in the page (schema.org)

def json_ld(soup):
    """(all schema.org items found in the page's data blocks, how many blocks could not be read)."""
    items, bad = [], 0
    for s in soup.find_all("script"):
        if "ld+json" not in str(s.get("type") or "").lower():
            continue
        raw = (s.string if s.string is not None else s.get_text()) or ""
        raw = re.sub(r"^\s*(?:<!--|//\s*<!\[CDATA\[|/\*\s*<!\[CDATA\[\s*\*/)|(?:-->|//\s*\]\]>|/\*\s*\]\]>\s*\*/)\s*$", "", raw.strip())
        if not raw.strip():
            continue
        try:
            d = json.loads(raw, strict=False)
        except (ValueError, RecursionError):
            try:
                d = json.loads(re.sub(r",\s*([}\]])", r"\1", raw), strict=False)
            except (ValueError, RecursionError):
                bad += 1
                continue
        stack = [d]
        while stack and len(items) < 500:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(reversed(x))
            elif isinstance(x, dict):
                if x.get("@type"):
                    items.append(x)
                stack.extend(v for v in reversed(list(x.values())) if isinstance(v, (dict, list)))
    return items, bad


# things a page's data describes that are not "what this page or business is"
PART_TYPES = {"postaladdress", "geocoordinates", "openinghoursspecification", "imageobject", "searchaction",
              "entrypoint", "listitem", "readaction", "propertyvaluespecification", "contactpoint", "aggregaterating",
              "rating", "person", "review", "offer", "country", "city", "state", "place", "administrativearea",
              "quantitativevalue", "geocircle"}


def schema_types(soup):
    """schema.org types on the page, e.g. ["Plumber", "WebSite"]: data blocks first, then marked-up HTML."""
    out = []
    for it in json_ld(soup)[0]:
        t = it["@type"]
        t = "/".join(str(x) for x in t) if isinstance(t, list) else str(t)
        t = "/".join(x.rsplit("/", 1)[-1].rsplit("#", 1)[-1] for x in ([t] if "://" in t and "/http" not in t else t.split("/")))
        if t.lower() not in PART_TYPES:
            out.append(t)
    for el in soup.find_all(attrs={"itemtype": True}):
        t = str(el["itemtype"]).split()[0].rstrip("/").rsplit("/", 1)[-1] if str(el["itemtype"]).split() else ""
        if t and t.lower() not in PART_TYPES:
            out.append(t)
    for el in soup.find_all(attrs={"typeof": True}):
        for t in str(el["typeof"]).split():
            t = t.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
            if t and t.lower() not in PART_TYPES and t[:1].isupper():
                out.append(t)
    return list(dict.fromkeys(out))[:20]


def schema_has(soup, *keys):
    keys = {k.lower() for k in keys}
    for it in json_ld(soup)[0]:
        for k, v in it.items():
            if k.lower() in keys and v:
                return True
    return any(str(e["itemprop"]).lower() in keys for e in soup.find_all(attrs={"itemprop": True}))


# ---------------------------------------------------------------- title, headings, viewport

def page_title(soup):
    """The page's own title: a <title> inside a drawing (SVG) names the drawing, not the page."""
    for t in soup.find_all("title"):
        if t.find_parent("svg") is None and t.find_parent("symbol") is None:
            return squash(fold(t.get_text(" ", strip=True)))
    return ""


GENERIC_TITLE = re.compile(r"^(home( ?page)?|welcome|untitled( document)?|index|my (site|website|blog)|new (page|site)|"
                           r"website|page|document|react app|vite( \+ \w+)?|site title|just another wordpress site)$", re.I)


def generic_title(t):
    parts = [p.strip() for p in re.split(r"\s[|\-\u2013\u2014]\s", t or "") if p.strip()]
    return bool(parts) and all(GENERIC_TITLE.match(p) for p in parts)


def main_headings(soup):
    """The H1 headings that compete to be the page's main one. The same heading twice (a phone and a
    desktop copy) counts once, and so do headings of separate sections or articles after the first."""
    heads, seen, sectioned = [], set(), 0
    for h in soup.find_all("h1"):
        text = squash(h.get_text(" ", strip=True) or " ".join(i.get("alt") or "" for i in h.find_all("img")) or
                      h.get("aria-label") or "")
        if not text and h.find("svg") is not None:
            text = squash(" ".join(t.get_text() for t in h.find_all("title"))) or "(logo)"
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        if h.find_parent(["section", "article", "aside"]) is not None:
            sectioned += 1
            if heads:
                continue
        heads.append(text)
    # a sectioned heading came first and a page-wide one followed: that is still one main heading
    if sectioned and len(heads) == 2 and soup.find("h1").find_parent(["section", "article", "aside"]) is not None:
        heads = heads[1:]
    return heads


def meta(soup, name):
    for m in soup.find_all("meta"):
        if str(m.get("name") or "").strip().lower() == name:
            return m
    return None


def viewport(soup):
    """(whether phones get a phone-sized page, what is wrong)."""
    m = meta(soup, "viewport")
    if m is None:
        return False, "the page has no mobile setting (viewport tag)"
    content = str(m.get("content") or "").lower()
    w = re.search(r"(?<![\w-])width\s*=\s*([\w.-]+)", content)
    if w and w.group(1) == "device-width":
        return True, ""
    if w and re.match(r"\d+", w.group(1)):
        px = int(re.match(r"\d+", w.group(1)).group(0))
        if px <= 480:
            return True, ""
        return False, f"the mobile setting (viewport tag) fixes the page at {px} pixels wide, so phones shrink it to fit"
    if re.search(r"initial-scale\s*=\s*[\d.]+", content):
        return True, ""
    return False, "the mobile setting (viewport tag) is there but doesn't tell phones to use their own width"


# ---------------------------------------------------------------- can this page be judged at all?

APP_ROOTS = {"root", "app", "__next", "__nuxt", "___gatsby", "gatsby-focus-wrapper", "react-root", "reactroot", "app-root",
             "approot", "main-app", "q-app", "svelte", "ember-app", "vue-app", "react-app", "application", "spa",
             "__layout", "mount", "elm", "flutter_app", "site-root"}
APP_TAGS = {"app-root", "my-app", "ng-view", "ui-view", "router-outlet", "flt-glass-pane"}
HARMLESS_SCRIPT = re.compile(r"(googletagmanager|google-analytics|gtag|/gtm\.|analytics|fbevents|connect\.facebook|hotjar|"
                             r"clarity\.ms|cdn-cgi|recaptcha|cookie|consent|fonts?\.|matomo|plausible|jquery)", re.I)
R_JS = "this page is drawn by JavaScript after it loads, and this check reads the page without running JavaScript"
R_FRAME = "this page only shows another page inside a frame, and this check can't look inside frames"
R_PICTURES = "almost everything on this page is inside pictures, and this check can't read words in pictures"
R_FORWARD = "this address only forwards visitors to another page with a script or a timer, which this check can't follow"


def _app_root(soup):
    for el in soup.find_all(True):
        if el.name in APP_TAGS or el.has_attr("ng-app") or el.has_attr("data-reactroot") or el.has_attr("ng-version") \
                or str(el.get("id") or "").lower() in APP_ROOTS:
            if el.name not in ("html", "body", "head", "script"):
                yield el


def limits(soup, text):
    """Why this page can't be judged from its code: {"code", "reason"}, or None when it can."""
    body = soup.body or soup
    words = text.words()
    scripts = [s for s in soup.find_all("script") if "json" not in str(s.get("type") or "").lower()]
    real = [s for s in scripts if not HARMLESS_SCRIPT.search((s.get("src") or "") + " " + (s.string or "")[:400])]
    if words < 25:
        frames = [f for f in soup.find_all(["iframe", "frame"]) if (f.get("src") or "").strip()
                  and f.find_parent("noscript") is None and not NOT_FORM_FRAME.search(f["src"])
                  and str(f.get("width")) not in ("0", "1") and str(f.get("height")) not in ("0", "1")
                  and "display:none" not in (f.get("style") or "").replace(" ", "").lower()]
        if soup.find("frameset") is not None or (words < 10 and frames and body.find(["h1", "img", "form"]) is None):
            return {"code": "frame", "reason": R_FRAME}
        for m in soup.find_all("meta"):
            if str(m.get("http-equiv") or "").lower() == "refresh" and re.search(r"url\s*=", str(m.get("content") or ""), re.I):
                return {"code": "forward", "reason": R_FORWARD}
        for s in scripts:
            if re.search(r"(?:window|document|self|top)?\.?location(?:\.href)?\s*=\s*[\"']|location\.(?:replace|assign)\(", s.string or "") \
                    and body.find(["h1", "img", "form"]) is None:
                return {"code": "forward", "reason": R_FORWARD}
    has_text_heading = any(PageText(h).words() for h in body.find_all(["h1", "h2"]))
    if words < 15 and not has_text_heading and body.find("form") is None and \
            any(str(i.get("width", "")) not in ("0", "1") for i in body.find_all("img") if i.find_parent("noscript") is None):
        return {"code": "pictures", "reason": R_PICTURES}
    if not scripts:
        return None
    js = {"code": "javascript", "reason": R_JS}
    if words < 150:
        for el in _app_root(soup):
            inside = PageText(el).words()
            if inside <= 20 and (words <= 60 or inside <= 5) and el.find(["h1", "h2", "form", "p"]) is None and real:
                return js
    noscript = " ".join(n.get_text(" ", strip=True) for n in soup.find_all("noscript")).lower()
    if words < 20 and real and "javascript" in noscript and body.find(["h1", "form"]) is None:
        return js
    if words < 10 and real and body.find(["h1", "h2", "img", "form", "a", "object", "video", "picture"]) is None:
        return js
    if words < 200 and len(re.findall(r"\{\{[^{}]{1,80}\}\}", text.flat)) >= 3 and real:
        return js                                    # unfilled {{ placeholders }}
    return None


BOT_TITLE = re.compile(r"(just a moment|attention required|access denied|checking your browser|verify you are human|"
                       r"are you a robot|ddos protection|security check|captcha|robot check|pardon our interruption|"
                       r"one moment, please|bot verification)", re.I)
BOT_CODE = re.compile(r"(sgcaptcha|_incapsula_resource|/cdn-cgi/challenge-platform/h/|cf-chl-|px-captcha|"
                      r"captcha-delivery\.com|awswaf)", re.I)


def is_bot_check(soup, raw=""):
    """A "prove you're human" page instead of the real one. A real page that merely mentions such words
    ("Home Security Check-Ups") has far more to read than a bot check does."""
    words, title = PageText(soup.body or soup).words(), page_title(soup)
    m = BOT_TITLE.search(title)
    if m and (words < 40 or (words < 150 and len(re.sub(r"\W|cloudflare", "", title[:m.start()] + title[m.end():], flags=re.I)) < 4)):
        return True
    return words < 60 and bool(BOT_CODE.search((raw or "")[:200_000]))


PLACEHOLDER = re.compile(r"(domain (name )?(is |may be )?(for sale|parked|expired)|this domain (is|may be) for sale|parked (free|domain)|"
                         r"account (has been )?suspended|site (not found|is suspended|unavailable)|website (has )?expired|"
                         r"welcome to nginx|apache2? .{0,20}default page|test page for (the )?(apache|nginx)|"
                         r"iis windows server|index of /|default web(site| site) page|website coming soon.{0,40}(godaddy|bluehost|hostinger))", re.I)


def placeholder(soup):
    """A host's stand-in page (parked, suspended, empty web server) instead of a business website."""
    t = PageText(soup.body or soup)
    if t.words() > 200:
        return None
    m = PLACEHOLDER.search(page_title(soup)) or PLACEHOLDER.search(t.flat[:600])
    return squash(m.group(0))[:60] if m else None


NOT_FOUND = re.compile(r"^\W*(error\W*)?(404\b|page (not|can'?t be|cannot be|could not be) found|(oops\W+)?.{0,20}(page|that) (doesn'?t|does not|no longer) exist|"
                       r"not found\W*$|nothing (was )?found( here)?\W*$|page (missing|unavailable))", re.I)


def says_not_found(soup):
    """A page that answers normally but tells the visitor it isn't there."""
    if PageText(soup.body or soup).words() > 250:
        return False
    h1 = soup.find(["h1", "h2"])
    return bool(NOT_FOUND.search(page_title(soup)) or (h1 is not None and NOT_FOUND.search(fold(h1.get_text(" ", strip=True)))))


ENGLISH = {"the", "and", "our", "your", "you", "with", "for", "from", "this", "that", "are", "to", "by", "about", "we", "of", "is", "it"}
OTHER_WORDS = {"de", "la", "el", "los", "las", "y", "en", "que", "con", "para", "del", "una", "por", "su", "sus", "nuestro", "nuestra", "nuestros",
               "und", "der", "die", "das", "mit", "f\u00fcr", "ist", "wir", "sie", "von", "ihre", "le", "les", "et", "des", "pour", "nous", "vous", "votre", "dans", "sur",
               "il", "di", "per", "che", "sono", "nostro", "do", "da", "os", "com", "n\u00e3o", "uma", "seu", "het", "een", "van", "voor", "met", "naar", "onze",
               "w", "na", "si\u0119", "z", "dla", "och", "att", "som", "og"}


def is_english(soup, text):
    """False only when the words are clearly another language: the wording checks read English only.
    A wrong language tag doesn't fool it, and neither does a page of names and prices with few small words."""
    words = re.findall(r"[^\W\d_]+", text.low)[:3000]
    html = soup.find("html")
    lang = str((html.get("lang") if html else "") or "").strip().lower()
    letters = "".join(words)
    if letters and sum(ord(c) > 0x24F for c in letters) > 0.3 * len(letters):
        return False                                 # Cyrillic, Greek, Chinese, Arabic...
    if len(words) < 25:
        return not lang or lang.startswith("en")
    english, other = (sum(w in group for w in words) / len(words) for group in (ENGLISH, OTHER_WORDS))
    if lang and not lang.startswith("en"):
        return english > 0.04 and english > other
    return not (other > 0.08 and other > 2 * english)


# ---------------------------------------------------------------- forms, bookings and embeds

FORM_SERVICES = {
    "typeform.com": "Typeform", "jotform.com": "Jotform", "jotform.us": "Jotform", "jotfor.ms": "Jotform",
    "hsforms.net": "HubSpot", "hsforms.com": "HubSpot", "hubspot.com/meetings": "HubSpot", "meetings.hubspot.com": "HubSpot",
    "calendly.com": "Calendly", "docs.google.com/forms": "Google Forms", "forms.gle": "Google Forms", "wufoo.com": "Wufoo",
    "formstack.com": "Formstack", "housecallpro.com": "Housecall Pro", "getjobber.com": "Jobber", "jobber.com": "Jobber",
    "servicetitan.com": "ServiceTitan", "acuityscheduling.com": "Acuity Scheduling", "squareup.com/appointments": "Square",
    "book.squareup.com": "Square", "app.squareup.com": "Square", "vagaro.com": "Vagaro", "booksy.com": "Booksy", "fresha.com": "Fresha",
    "styleseat.com": "StyleSeat", "glossgenius.com": "GlossGenius", "mindbodyonline.com": "Mindbody", "setmore.com": "Setmore",
    "simplybook.me": "SimplyBook", "simplybook.it": "SimplyBook", "schedulicity.com": "Schedulicity",
    "cognitoforms.com": "Cognito Forms", "123formbuilder.com": "123FormBuilder", "paperform.co": "Paperform",
    "tally.so": "Tally", "forms.zoho": "Zoho", "zohopublic": "Zoho", "forms.office.com": "Microsoft Forms",
    "airtable.com/embed": "Airtable", "leadconnectorhq.com": "HighLevel", "msgsndr.com": "HighLevel", "marketo.com": "Marketo",
    "formsite.com": "Formsite", "elfsight.com/form": "Elfsight", "emailmeform.com": "EmailMeForm", "youcanbook.me": "YouCanBookMe",
    "zocdoc.com": "Zocdoc", "nexhealth.com": "NexHealth", "localmed.com": "LocalMed", "janeapp.com": "Jane",
    "opentable.com": "OpenTable", "resy.com": "Resy", "exploretock.com": "Tock", "toasttab.com": "Toast",
    "chownow.com": "ChowNow", "clover.com/online-ordering": "Clover", "doordash.com": "DoorDash", "ubereats.com": "Uber Eats",
    "grubhub.com": "Grubhub", "slicelife.com": "Slice", "clio.com": "Clio", "lawmatics.com": "Lawmatics", "square.site": "Square",
}
NOT_FORM_FRAME = re.compile(r"(youtube|youtu\.be|vimeo|wistia|google\.[a-z.]+/maps|maps\.google|openstreetmap|mapbox|"
                            r"facebook\.com|instagram\.com|tiktok\.com|twitter\.com|platform\.x\.com|googletagmanager|doubleclick|"
                            r"googlesyndication|recaptcha|hcaptcha|spotify|soundcloud|matterport|about:blank|yelp\.com|"
                            r"trustpilot|birdeye|elfsight|stripe\.com|paypal|weather|^data:|^javascript:)", re.I)
FORM_WORDS = re.compile(r"(\b|_|-)(form|forms|quote|contact|book|booking|schedul\w*|appointment\w*|estimate\w*|request|inquiry|enquiry|reserv\w*)(\b|_|-)", re.I)
FORM_CODE = re.compile(r"(hbspt\.forms\.create|hbspt\.meetings|MktoForms2|Calendly\.(?:init|show)|typeform\.com/|jotform\.com/|"
                       r"cognitoforms\.com/|paperform\.co/)", re.I)
FORM_HOLDER = [{"data-tf-widget": True}, {"data-tf-live": True}, {"data-tf-popup": True},
               {"class": re.compile(r"^(typeform-widget|calendly-inline-widget|hs-form-frame|hs-form-html|meetings-iframe-container|"
                                    r"cognito|jotform-form|acuity-embed)")}]


def service_of(url):
    """The form or booking service an address belongs to, or None. Matched on the host, never on any text."""
    try:
        p = urlparse(url if "//" in url else "https://" + url)
        host, path = (p.hostname or "").lower(), (p.path or "").lower()
    except ValueError:
        return None
    for key, name in FORM_SERVICES.items():
        h, _, rest = key.partition("/")
        if "." not in h:
            hit = h in host
        else:
            hit = host == h or host.endswith("." + h) or (h.count(".") == 1 and h.endswith(".zoho") and h in host)
        if (hit or (key == "forms.zoho" and "forms.zoho." in host + ".")) and path.startswith("/" + rest):
            return name
    return None


SKIP_TYPES = {"hidden", "submit", "button", "reset", "image"}


def _field_hint(f, labels):
    bits = [f.get(k) or "" for k in ("name", "id", "type", "placeholder", "aria-label", "title", "autocomplete")]
    lab = labels.get(f.get("id")) or f.find_parent("label")
    if lab is not None:
        bits.append(lab.get_text(" ", strip=True))
    return " ".join(str(b) for b in bits).lower()


def form_kind(form, labels=None):
    """"contact" (you can leave your details), "signup" (an email box only), "search", "login",
    "shop" or "empty"."""
    if labels is None:
        labels = {}
        for lb in form.find_all("label"):
            if lb.get("for"):
                labels.setdefault(lb["for"], lb)
    fields = [f for f in form.find_all(["input", "textarea", "select"])
              if not (f.name == "input" and str(f.get("type") or "text").lower() in SKIP_TYPES)
              and "recaptcha" not in str(f.get("name") or "").lower()
              and "display:none" not in str(f.get("style") or "").replace(" ", "").lower()]
    if not fields:
        return "empty"
    types = [str(f.get("type") or "text").lower() if f.name == "input" else f.name for f in fields]
    hints = [_field_hint(f, labels) for f in fields]
    whole = " ".join(hints)
    act = f"{form.get('action') or ''} {form.get('id') or ''} {' '.join(form.get('class') or [])} {form.get('role') or ''}".lower()
    if "password" in types:
        return "login"
    if len(fields) <= 2 and ("search" in types or str(form.get("role") or "").lower() == "search" or re.search(r"\bsearch", whole + " " + act)
                             or any(str(f.get("name") or "").lower() in ("q", "s", "query") for f in fields)):
        return "search"
    if re.search(r"add[_-]?to[_-]?cart|/cart|product[-_]form|variations_form", act):
        return "shop"
    email = bool(re.search(r"e-?mail", whole))
    phone = "tel" in types or bool(re.search(r"\b(phone|tel|mobile|cell|telephone)|phone\b", whole))
    message = "textarea" in types or bool(re.search(r"message|comment|details|describe|how can we|project|question|service|date", whole))
    name = bool(re.search(r"name", whole))
    if (email or phone) and (message or name) or (phone and email) or ("textarea" in types and len(fields) >= 2):
        return "contact"
    if len(fields) >= 3 and not re.search(r"\bsearch|filter|sort", act):
        return "contact"                             # field names some builders use say nothing ("input_1")
    buttons = " ".join(b.get_text(" ", strip=True) or str(b.get("value") or "") for b in form.find_all(["button", "input"])
                       if b.name == "button" or str(b.get("type") or "").lower() in ("submit", "button"))
    if re.search(r"\b(quotes?|estimates?|appointments?|book|call me|call back|consultation|availability|get started)\b", buttons, re.I):
        return "contact"
    return "signup" if email or phone else "other"


def forms(soup):
    """{"kinds": [...], "service": name of an embedded form service or None, "frame": address of a frame that
    may hold a form but can't be looked into, or None}."""
    labels = {}
    for lb in soup.find_all("label"):
        if lb.get("for"):
            labels.setdefault(lb["for"], lb)
    kinds = [form_kind(f, labels) for f in soup.find_all("form")]
    if not kinds or not set(kinds) & {"contact"}:
        # builders that draw a form without the form tag: a message box plus other fields outside any form
        loose = [f for f in soup.find_all(["input", "textarea", "select"]) if f.find_parent("form") is None
                 and not (f.name == "input" and str(f.get("type") or "text").lower() in SKIP_TYPES)
                 and "recaptcha" not in str(f.get("name") or "").lower()]
        if any(f.name == "textarea" for f in loose) and len(loose) >= 3:
            kinds.append("contact")
    service = frame = None
    for f in soup.find_all(["iframe", "embed", "object"]):
        src = str(f.get("src") or f.get("data-src") or f.get("data") or f.get("data-lazy-src") or "").strip()
        if not src or f.find_parent("noscript") is not None or NOT_FORM_FRAME.search(src):
            continue
        name = service_of(src)
        words = " ".join(str(f.get(k) or "") for k in ("title", "name", "id", "aria-label")) + " " + " ".join(f.get("class") or [])
        try:
            path = urlparse(src).path
        except ValueError:
            path = ""
        if name:
            service = service or name
        elif FORM_WORDS.search(words) or FORM_WORDS.search(path):
            service = service or "another service"
        elif str(f.get("width")) not in ("0", "1") and str(f.get("height")) not in ("0", "1") and \
                "display:none" not in str(f.get("style") or "").replace(" ", "").lower():
            frame = frame or src[:120]
    if service is None:
        for s in soup.find_all("script"):
            src = str(s.get("src") or "")
            if src and service_of(src):
                service = service_of(src)
                break
            m = FORM_CODE.search(s.string or "") if not src else None
            if m:
                service = service_of(m.group(1)) or {"hbspt": "HubSpot", "mktof": "Marketo", "calen": "Calendly"}.get(m.group(1)[:5].lower(), "another service")
                break
    if service is None:
        for attrs in FORM_HOLDER:
            if soup.find(attrs=attrs) is not None:
                service = "another service"
                break
    return {"kinds": kinds, "service": service, "frame": frame}


MAIL_LINK = re.compile(r"^\s*mailto:[^?\s]+@|/cdn-cgi/l/email-protection", re.I)      # the second is Cloudflare hiding one
MAIL_TEXT = re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{2,63}){1,4}")


def shows_mail(soup, text):
    """An email link, or an email address written out."""
    return soup.find("a", href=MAIL_LINK) is not None or bool(text.find(MAIL_TEXT)) or \
        soup.find(class_="__cf_email__") is not None


def booking_link(soup):
    """(service name, address) of the first link to an outside form, booking or ordering service."""
    for a in soup.find_all("a", href=True):
        n = service_of(a["href"]) if re.match(r"\s*(https?:)?//", a["href"], re.I) else None
        if n:
            return n, a["href"].strip()
    return None, None


# ---------------------------------------------------------------- which link is the contact page?

CONTACT_RANK = [
    re.compile(r"\b(contact|contacts|contact ?us|get in touch|reach us|reach out|talk to us|message us|write to us|email us)\b"),
    re.compile(r"\b(quotes?|estimates?|enquir(?:y|e|ies)|inquir(?:y|e|ies)|consultation|consult|request (?:service|info|information|a call|a callback|an? appointment))\b"),
    re.compile(r"\b(book|booking|bookings|schedule|scheduling|appointments?|reserve|reservations?)\b(?! (?:club|store|shop|stores|reviews?|list|of|release))"),
]


def words_of_path(path):
    path = re.sub(r"\.(html?|php|aspx?|cfm|jsp)$", "", unquote(path or ""), flags=re.I)
    path = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", path)
    return squash(re.sub(r"[^A-Za-z0-9]+", " ", path)).lower()


def contact_rank(a, url):
    """0, 1, 2 for a link to a contact, quote or booking page (0 is the best), None for any other link.
    Judged on the link's words and the page's own path, never on the host name."""
    label = squash(fold(" ".join([a.get_text(" ", strip=True), a.get("aria-label") or "", a.get("title") or ""]))).lower()
    try:
        path = words_of_path(urlparse(url).path)
    except ValueError:
        return None
    if len(label) > 60:
        label = ""                                   # a whole card or paragraph, not a button
    for i, rx in enumerate(CONTACT_RANK):
        if rx.search(label) or rx.search(path):
            return i
    return None


LEGAL_PATH = re.compile(r"\b(privacy|terms|cookies?|legal|disclaimer|accessibility|sitemap|login|log in|sign in|signin|cart|"
                        r"checkout|account|wp admin|wp login|feed|tag|category|author|policy|policies|conditions)\b")
RISKY_LINK = re.compile(r"(add[-_]to[-_]cart|logout|log-out|signout|sign-out|unsubscribe|remove_item|delete|empty-cart|replytocom)", re.I)

CTA = re.compile(r"\b(get (?:a |your |an |my )?(?:free |instant |fast |no-obligation )*(?:quotes?|estimates?|started|in touch|directions)|"
                 r"(?:free|request (?:a |an |your )?(?:free )?|instant|online) ?(?:quotes?|estimates?|consultations?|inspections?|appointments?|service|info|information)|"
                 r"schedule|book|booking|reserve|reservations?|order (?:now|online|here|today)|shop (?:now|online|all)|buy (?:now|online|tickets)|add to (?:cart|bag|basket)|"
                 r"contact|call (?:us|now|today|for)|text us|email us|message us|visit us|find us|come (?:see|visit)|stop by|sign up|enroll|register|apply now|"
                 r"make an appointment|view (?:our )?menu|talk to|ask (?:us|about)|donate|join)\b")


def has_next_step(soup):
    """Does the page offer a clear next step: a phone or email link, a form, or a button or link that asks?"""
    if any(tel_ok(a["href"]) for a in tel_links(soup)):
        return True
    if soup.find("a", href=re.compile(r"^\s*(mailto:[^?\s]+@|sms:|https?://(wa\.me|api\.whatsapp|m\.me)/)|/cdn-cgi/l/email-protection", re.I)) is not None:
        return True
    f = forms(soup)
    if "contact" in f["kinds"] or "shop" in f["kinds"] or f["service"] or booking_link(soup)[0]:
        return True
    for el in soup.find_all(["a", "button", "input"]):
        label = el.get_text(" ", strip=True) or str(el.get("value") or el.get("aria-label") or "")
        if len(label) <= 60 and CTA.search(fold(label).lower()):
            return True
    return bool(CTA_TEXT.search(PageText(soup.body or soup).low))


CTA_TEXT = re.compile(r"\b(get a (free )?quote|free estimate|call (?:us|now|today)|contact us|book (?:now|online|today)|request service|"
                      r"give us a (?:call|ring)|schedule (?:a|an|your|now|today|online)|email us|stop by|visit us)\b")


# ---------------------------------------------------------------- hours, place, and other plain statements

_T = r"\d{1,2}(?:[:.]\d{2})? ?(?:[ap]\.? ?m\b\.?|[ap]\b)?"
_TT = r"(?:\d{1,2}(?:[:.]\d{2})? ?[ap]\.? ?m\b\.?|\d{1,2}:\d{2}|\d{1,2} ?[ap]\b|noon|midnight)"
_DAY = r"\b(?:mon|tues?|wed(?:nes)?|thur?s?|fri|sat(?:ur)?|sun)(?:days?)?\b\.?|\b(?:daily|every ?day|weekdays?|weekends?)\b"
_DAY += r"|\b(?:mo?|tu|we?|th|fr?|sa) ?- ?(?:th|fr?|sat?|sun?|s)\b\.?"
_TO = r" ?(?:-|to|until|till?|through|and) ?"
HOURS = [
    re.compile(rf"(?:{_DAY})[^\d]{{0,40}}{_T}{_TO}(?:{_T}|noon|midnight|close|late)"),
    re.compile(rf"\b(?:hours|open|opening times?|we'?re here|business hours)\b.{{0,40}}?(?:{_TT}{_TO}(?:{_T}|close|late)|{_T}{_TO}{_TT})"),
    re.compile(rf"\bhours\b.{{0,12}}?{_T}{_TO}{_T}[^\d]{{0,25}}(?:{_DAY})"),
    re.compile(rf"\bopen\b.{{0,30}}\b(?:until|till?|from|at) {_TT}"),
    re.compile(rf"{_TT}{_TO}{_TT}[^\d]{{0,25}}(?:{_DAY})"),
    re.compile(r"\b(?:open )?24 ?/ ?7\b|\b(?:open )?24 hours(?: a day)?\b|\bopen (?:daily|every ?day|7 days|seven days)|\b7 days a week\b"),
    re.compile(r"\bby appointment\b"),
    re.compile(rf"\bclosed (?:on )?(?:{_DAY})|(?:{_DAY}) ?:? ?closed\b"),
]
HOURS_LINK = re.compile(r"^(?:opening |business |store |our |shop |office )?(?:hours|opening times)\b|\bhours (?:&|and) (?:location|directions)|\blocations? (?:&|and) hours\b")


def says_hours(soup, text):
    return any(text.find(rx) for rx in HOURS) or \
        schema_has(soup, "openingHours", "openingHoursSpecification")


AREA = re.compile(r"\b(?:proudly |now |also )?serving (?!breakfast|lunch|dinner|brunch|sizes?|up\b|food|fresh|you\b|your\b|customers|clients|on\b|hot|cold|tea|coffee|as\b|suggestion)"
                  r"|\bwe (?:proudly )?(?:serve|cover|work in|travel to) (?!breakfast|lunch|dinner|brunch|fresh|food|hot|cold|you\b|only|each|our)"
                  r"|\bservice areas?\b|\bareas? (?:we )?(?:serve|served|cover|covered)\b|\bcoverage area\b|\bcommunities we serve\b"
                  r"|\b(?:and|the) (?:surrounding|nearby|neighboring) (?:areas?|communities|suburbs|towns|cities|counties)\b"
                  r"|\bwithin \d+ (?:miles|km|kilometers|minutes) of\b|\b(?:all of|throughout|across|and all of) [a-z .]{2,30}\b(?:county|counties|metro|area)\b")
STREET = (r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Ct|Court|Pl|Place|Pkwy|Parkway|Hwy|Highway|"
          r"Way|Sq|Square|Ter|Terrace|Cir|Circle|Plaza|Trail|Trl|Pike|Broadway|Route|Rte|Close|Mews|Crescent)")
# written the way addresses are: a number, then capitalised words ("18 Mill St", not "30 years on the way")
STREET_LINE = re.compile(rf"(?<![\w.])\d{{1,5}}[A-Za-z]?,? (?:[NSEW]{{1,2}}\.? )?(?:(?:[A-Z][\w.'-]*|\d+(?:st|nd|rd|th)) ){{0,4}}"
                         rf"(?:{STREET}|{STREET.upper().replace('(?:', '(?:', 1)})\b")
ADDRESS = [
    re.compile(r"\b(?:al|ak|az|ar|ca|co|ct|de|dc|fl|ga|hi|ia|id|il|in|ks|ky|la|ma|md|me|mi|mn|mo|ms|mt|nc|nd|ne|nh|nj|nm|nv|ny|oh|"
               r"ok|or|pa|ri|sc|sd|tn|tx|ut|va|vt|wa|wi|wv|wy),? \d{5}(?:-\d{4})?\b"),
    re.compile(r"\b[a-z]{1,2}\d[a-z\d]? \d[a-z]{2}\b"),
    re.compile(r"\b[a-z]\d[a-z] ?\d[a-z]\d\b"),
]
MAPS = re.compile(r"(^|[/.])(google\.[a-z.]{2,7}/maps|maps\.google\.|maps\.app\.goo\.gl|goo\.gl/maps|g\.page|g\.co/kgs|business\.google\.com|"
                  r"google\.[a-z.]{2,7}/search\?[^\"']*ludocid=|google\.[a-z.]{2,7}/local/)", re.I)


def map_link(soup):
    """A link to, or an embedded map of, the business on Google."""
    for a in soup.find_all("a", href=True):
        if MAPS.search(a["href"]):
            return "link"
    for f in soup.find_all("iframe"):
        if MAPS.search(str(f.get("src") or f.get("data-src") or f.get("data-lazy-src") or "")):
            return "map"
    return None


def says_area(soup, text):
    return bool(text.find(AREA)) or schema_has(soup, "areaServed", "serviceArea")


def says_address(soup, text):
    return bool(STREET_LINE.search(text.flat)) or any(text.find(rx) for rx in ADDRESS) or schema_has(soup, "streetAddress") or bool(map_link(soup)) or \
        any(re.search(r"\d", a.get_text()) for a in soup.find_all("address"))


RESPONSE = re.compile(r"\bwithin (?:\d+|one|two|a few|the|an?|minutes|hours) ?(?:business |working )?(?:hours?|hrs?|minutes?|mins?|days?|same day)?\b(?! of\b)"
                      r"|\bsame[ -]day\b|\bnext[ -]day (?:service|appointments?|visits?)\b|\b(?:reply|respond|answer|call you back|get back to you) (?:within|the same|in|by)\b"
                      r"|\b24 ?/ ?7\b|\b24[ -]hour (?:emergency|service|response)\b|\b(?:fast|quick|rapid|\d+[ -]minute) response\b")
RESPONSE_REAL = re.compile(r"\b(?:hour|hours|hrs?|minute|minutes|mins?|day|days|24|same|next|response|reply|respond|back)\b")


def says_response(text):
    m = text.find(RESPONSE)
    return bool(m and RESPONSE_REAL.search(m.group(0)))


REVIEWS = re.compile(r"\btestimonials?\b|\bwhat (?:our |my )?(?:customers|clients|patients|guests|people|neighbors|members|families) (?:are saying|say|think)\b"
                     r"|\b(?:hear|words) from (?:our |some of our )?(?:happy )?(?:customers|clients|patients|guests)\b|\b(?:customer|client|patient|guest|google|yelp|facebook|verified|"
                     r"happy|recent|great|5-star|five-star|5 star|five star|star|our|\d+\+?) reviews\b|\b(?:rated|rating:?) [45](?:\.\d\b|[ -](?:stars?|out|by|on)\b| ?/ ?5)"
                     r"|\b[45]\.\d (?:stars?|out of 5|/ ?5)\b|\b(?:5|five)[ -]stars?\b|\bread (?:our |more )?reviews\b|[\u2605\u2b50]{3,}|\breview(?:ed)? us on\b")
REVIEW_HEAD = re.compile(r"\breviews\b")
REVIEW_WIDGET = re.compile(r"(trustindex|elfsight.*review|birdeye|podium|reviewsonmywebsite|sociablekit.*review|widget\.trustpilot|embedsocial|"
                           r"grade\.us|nicejob|gatherup|reviews\.io|yotpo|judge\.me|stamped\.io|shopperapproved|broadly)", re.I)


def says_reviews(soup, text):
    if text.find(REVIEWS) or schema_has(soup, "aggregateRating", "reviewRating"):
        return True
    if any(str(it.get("@type")) in ("Review", "AggregateRating") for it in json_ld(soup)[0]):
        return True
    for el in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "a", "button"]):
        t = squash(fold(el.get_text(" ", strip=True))).lower()
        if len(t) <= 60 and REVIEW_HEAD.search(t):
            return True
    return any(REVIEW_WIDGET.search(str(s.get("src") or "")) for s in soup.find_all(["script", "iframe"]))


ABOUT = re.compile(r"\babout (?:us|the (?:owner|team|company|shop|chef|founder|doctor|artist|practice|firm))\b|\bour (?:story|team|history|founders?|staff|doctors|dentists|attorneys|people|family has)\b"
                   r"|\bmeet (?:the |our |your |dr\b|\w+,)|\bwho we are\b|\b(?:founded|started|established|opened|run|owned) (?:and (?:run|operated|owned) )?(?:by|in (?:19|20)\d\d)\b"
                   r"|\b(?:family|locally|woman|women|veteran|minority|independently)[ -](?:owned|run|operated)\b|\b(?:since|established|est\.?) (?:18|19|20)\d\d\b"
                   r"|\b(?<!home )(?<!home-)(?<!business )(?<!pet )(?<!property )(?<!car )(?<!dog )(?<!vehicle )(?<!building )(?<!truck )(?<!boat )(?<!cat )(?:owner|co-owner|founder|proprietor)\b(?!s|'s| manual| of (?:a|your|the))"
                   r"|\b(?:two|three|four|\d) generations\b|\b(?:\d+|many|two|three) (?:plus |\+ ?)?years (?:of experience|in business)\b")


def says_about(soup, text):
    if text.find(ABOUT):
        return True
    for a in soup.find_all("a", href=True):
        label = squash(fold(a.get_text(" ", strip=True))).lower()
        if re.match(r"^(?:about|our story|the team|team|our team|meet)\b", label) and len(label) <= 40:
            return True
    return schema_has(soup, "founder")


LICENSE = re.compile(r"\b(?:un|non-?)?(?:licen[sc]ed|insured|bonded)\b|\blicen[sc]e (?:#|no\b\.?|number)|\blic\.? ?#|\bproof of insurance\b|"
                     r"\bcertificates? of insurance\b|\bliability insurance\b|\b(?:roc|ccb|cslb|fl|state) ?(?:lic(?:ense)?\.?)? ?# ?\w*\d{3,}")
NEGATED = re.compile(r"\b(?:not|never|isn'?t|aren'?t|no longer|neither|nor|without|don'?t|cannot|can'?t|no)\b[^.!?;]{0,40}$")


def _stated(rx, text, bad_start=("un", "non")):
    """(stated, denied): does the page say it, and does it say the opposite?"""
    denied = False
    for t in (text.low, text._low_joined):
        for m in rx.finditer(t):
            w = m.group(0)
            if any(w.startswith(b) for b in bad_start) or NEGATED.search(t[max(0, m.start() - 60):m.start()]):
                denied = True
            else:
                return True, denied
    return False, denied


def says_license(text):
    return _stated(LICENSE, text)


GUARANTEE = re.compile(r"\bguarantee[ds]?\b|\bwarrant(?:y|ies|ied|eed)\b|\bmoney[ -]back\b|\bsatisfaction (?:is )?(?:guaranteed|promise|assured)\b|\bwe stand behind\b")


def says_guarantee(text):
    return _stated(GUARANTEE, text, ())


SOCIAL = {"facebook.com": "facebook.com", "fb.com": "facebook.com", "fb.me": "facebook.com", "instagram.com": "instagram.com",
          "linkedin.com": "linkedin.com", "youtube.com": "youtube.com", "youtu.be": "youtube.com", "twitter.com": "twitter.com",
          "x.com": "x.com", "tiktok.com": "tiktok.com", "yelp.com": "yelp.com", "pinterest.com": "pinterest.com",
          "nextdoor.com": "nextdoor.com", "threads.net": "threads.net", "threads.com": "threads.net"}
NOT_PROFILE = re.compile(r"^/?(?:$|share|sharer|intent|dialog|plugins|embed|watch|home|login|pin/create|cws/share|hashtag|search|policies|privacy|help)", re.I)


def social_net(url):
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return None
    for h, net in SOCIAL.items():
        if host == h or host.endswith("." + h):
            return net
    return None


def socials(soup):
    """{network: address} of links to the business's own pages, not share buttons or bare home pages."""
    out = {}
    for a in soup.find_all("a", href=True):
        net = social_net(a["href"].strip())
        if not net:
            continue
        p = urlparse(a["href"].strip())
        if NOT_PROFILE.match(p.path or "") and not (p.path.strip("/") == "" and False):
            continue
        out.setdefault(net, a["href"].strip())
    return out


STOCK_HOST = re.compile(r"(^|\.)(shutterstock\.com|istockphoto\.com|gettyimages\.[a-z.]+|stock\.adobe\.com|ftcdn\.net|depositphotos\.com|"
                        r"dreamstime\.com|123rf\.com|unsplash\.com|pexels\.com|pixabay\.com|alamy\.com|bigstockphoto\.com)$", re.I)
STOCK_FILE = re.compile(r"(^|[/_\-])(shutterstock[_\-]\d{5,}|istock(photo)?[_\-]\d{5,}|adobestock[_\-]\d{5,}|gettyimages[_\-]\d{5,}|depositphotos[_\-]\d{5,}|"
                        r"dreamstime[_\-a-z]*\d{5,}|bigstock[_\-])", re.I)


def is_stock(url):
    try:
        p = urlparse(url)
    except ValueError:
        return False
    return bool(STOCK_HOST.search(p.hostname or "") or STOCK_FILE.search(unquote(p.path or "")))


# ---------------------------------------------------------------- pictures, scripts and style files

def _srcset(value):
    """[(address, width or None, density or None)] of a srcset attribute."""
    out = []
    for m in re.finditer(r"\s*([^\s,]\S*[^\s,]|[^\s,])(?:\s+([\d.]+)([wx]))?\s*(?:,|$)", value or ""):
        n = None
        try:
            n = float(m.group(2)) if m.group(2) else None
        except ValueError:
            pass
        out.append((m.group(1), n if m.group(3) == "w" else None, n if m.group(3) == "x" else None))
    return [c for c in out if not c[0].startswith("data:")]


def _pick(cands):
    """The copy a typical phone or laptop would download, not the biggest one on offer."""
    ws = sorted((c for c in cands if c[1]), key=lambda c: c[1])
    if ws:
        return next((c[0] for c in ws if c[1] >= 1200), ws[-1][0])
    xs = sorted((c for c in cands if (c[2] or 1) <= 2), key=lambda c: c[2] or 1)
    return xs[-1][0] if xs else (cands[0][0] if cands else None)


LAZY_ATTRS = ("data-src", "data-lazy-src", "data-original", "data-lazy", "data-srcset", "data-lazy-srcset", "data-bg")


def picture_file(img):
    """(address or None, whether it only loads when the visitor scrolls to it) for one img tag."""
    lazy = str(img.get("loading") or "").lower() == "lazy"
    pic = img.find_parent("picture")
    if pic is not None:
        for s in pic.find_all("source"):
            c = _srcset(s.get("srcset") or s.get("data-srcset"))
            if c and not s.get("media"):
                return _pick(c), lazy or not s.get("srcset")
    src = str(img.get("src") or "").strip()
    cands = _srcset(img.get("srcset"))
    waiting = [img.get(k) for k in LAZY_ATTRS if img.get(k)]
    if waiting:                                      # a script swaps the real picture in later
        c = _srcset(waiting[0]) if ("," in waiting[0] and " " in waiting[0]) or re.search(r"\s[\d.]+[wx]\s*$", waiting[0]) else []
        return (_pick(c) if c else str(waiting[0]).strip()), True
    if cands:
        return _pick(cands), lazy
    return (src if src and not src.startswith(("data:", "blob:", "about:")) else None), lazy


def page_files(soup):
    """Files the page downloads: [(kind, address, lazy)], kind "img", "video", "script" or "style". Pictures come first."""
    first, rest, late = [], [], []
    for i in soup.find_all("img"):
        if i.find_parent("noscript") is not None:
            continue
        u, lazy = picture_file(i)
        if u:
            (late if lazy else first).append(("img", u, lazy))
    for v in soup.find_all("video"):
        if v.has_attr("autoplay"):
            s = v.get("src") or next((x.get("src") for x in v.find_all("source") if x.get("src")), None)
            if s:
                first.append(("video", s, False))
    for s in soup.find_all("script", src=True):
        if str(s["src"]).strip() and "json" not in str(s.get("type") or "").lower() and not s.has_attr("nomodule"):
            rest.append(("script", s["src"].strip(), False))
    for l in soup.find_all("link", href=True):
        rel = [str(x).lower() for x in (l.get("rel") or [])]
        if "stylesheet" in rel and "alternate" not in rel and not l.has_attr("disabled") and _screen(l.get("media")):
            rest.append(("style", l["href"].strip(), False))
    return first + rest + late


def _screen(media):
    m = str(media or "").strip().lower()
    return not m or m == "all" or "screen" in m or m.startswith("(")


def blockers(soup):
    """(scripts, style files) in the page's head that must arrive before anything can show."""
    head = soup.head or soup
    js = [s["src"] for s in head.find_all("script", src=True) if not s.has_attr("async") and not s.has_attr("defer")
          and not s.has_attr("nomodule") and str(s.get("type") or "").lower() in ("", "text/javascript", "application/javascript")]
    css = [l["href"] for l in soup.find_all("link", href=True)
           if "stylesheet" in [str(x).lower() for x in (l.get("rel") or [])]
           and str(l.get("media") or "all").strip().lower() in ("all", "screen", "") and not l.has_attr("disabled")
           and "alternate" not in [str(x).lower() for x in (l.get("rel") or [])]]
    return js, css


# ---------------------------------------------------------------- what kind of business is this?

KINDS = {
    "home": "home or trade service", "restaurant": "food business", "shop": "shop", "salon": "salon or spa",
    "health": "health practice", "professional": "professional service", "other": "local business",
}
KIND_WORDS = {
    "home": r"plumb(?:er|ers|ing)|roof(?:er|ers|ing|s)?|hvac|heating|furnace|air conditioning|electricians?|electrical|landscap(?:e|er|ers|ing)|lawn care|"
            r"mowing|remodel(?:ing|er|ers)|handyman|(?:general )?contractors?|gutters?|siding|(?:house |interior |exterior )paint(?:er|ers|ing)|painting contractors?|house painters?|"
            r"pest control|exterminators?|garage doors?|drywall|concrete|paving|masonry|fenc(?:e|es|ing)|tree (?:service|removal|trimming)|(?:house|home|carpet|window|maid|office) cleaning|"
            r"maids?|junk removal|movers|moving company|locksmiths?|pool service|appliance repair|pressure washing|power washing|foundation repair|septic|"
            r"chimney|insulation|snow removal|water damage|restoration services?|drains?|water heaters?|kitchen (?:and|&) bath|flooring installation|deck builders?|solar installation",
    "restaurant": r"restaurants?|menus?|dine[- ]in|dining|cuisine|pizza|pizzeria|bistro|grill|caf[eé]|coffee|espresso|baker(?:y|ies)|bakers?|bread|breads|pastr(?:y|ies)|"
                  r"cupcakes?|brewery|taproom|taqueria|tacos?|sushi|ramen|bbq|barbecue|diner|catering|takeout|take-out|appetizers?|entrees?|brunch|chef|food truck|sandwich(?:es)?|deli|ice cream|donuts?|burgers?",
    "shop": r"shop|shops|stores?|boutique|add to (?:cart|bag|basket)|checkout|gifts?|apparel|clothing|jewell?ery|jewell?ers?|books|bookstore|bookshop|florists?|flowers|bouquets?|furniture|toys|"
            r"pet supplies|in stock|free shipping|new arrivals|hardware store|antiques?|vintage|thrift|records|bikes?|retail|returns policy|garden cent(?:er|re)",
    "salon": r"salons?|hair|haircuts?|barbers?|barbershop|nails?|manicures?|pedicures?|spa|lash(?:es)?|brows?|waxing|beauty|stylists?|facials?|tattoos?|massages?|blowouts?|balayage|microblading",
    "health": r"dentists?|dental|dentistry|orthodont\w+|doctors?|physicians?|clinic|chiropract\w+|physical therap\w+|optometr\w+|eye (?:care|exams?)|pediatric\w*|"
              r"medical|therapists?|psycholog\w+|counsel(?:ing|ors?)|veterinar\w+|vet|pharmac(?:y|ies)|patients?|dermatolog\w+|podiatr\w+|acupuncture|urgent care|implants",
    "professional": r"attorneys?|lawyers?|law (?:firm|offices?|group)|legal|accountants?|accounting|cpas?|tax(?:es)?|bookkeep(?:er|ers|ing)|insurance (?:agency|agent|agents|broker)|real estate|"
                    r"realtors?|brokerage|financial (?:advis\w+|planning)|consult(?:ing|ants?)|architects?|architecture|engineering|marketing agency|web design|notary|photograph(?:y|er|ers)|payroll|estate planning",
    "other": r"auto repair|mechanics?|body shop|oil change|brakes|car wash|towing|gym|fitness|yoga|pilates|personal training|martial arts|dance studio|hotel|motel|inn|bed and breakfast|"
             r"daycare|preschool|child care|school|tutoring|church|ministry|worship|nonprofit|museum|theater|theatre|bowling|self storage|dog grooming|pet grooming|boarding|kennels?|funeral home",
}
KIND_RX = {k: re.compile(rf"\b(?:{v})\b") for k, v in KIND_WORDS.items()}
KIND_TYPES = {
    "home": "homeandconstructionbusiness electrician generalcontractor hvacbusiness housepainter locksmith movingcompany plumber roofingcontractor",
    "restaurant": "foodestablishment bakery barorpub brewery cafeorcoffeeshop distillery fastfoodrestaurant icecreamshop restaurant winery menu",
    "shop": "store bikestore bookstore clothingstore computerstore conveniencestore departmentstore electronicsstore florist furniturestore gardenstore grocerystore "
            "hardwarestore hobbyshop homegoodsstore jewelrystore liquorstore mensclothingstore mobilephonestore musicstore officeequipmentstore outletstore pawnshop petstore "
            "shoestore sportinggoodsstore toystore wholesalestore onlinestore",
    "salon": "healthandbeautybusiness beautysalon dayspa hairsalon nailsalon tattooparlor",
    "health": "medicalbusiness communityhealth dentist dermatology dietnutrition gynecologic medicalclinic optician optometric pediatric physician physiotherapy "
              "plasticsurgery podiatric primarycare psychiatric hospital pharmacy veterinarycare medicalorganization",
    "professional": "professionalservice legalservice attorney notary accountingservice insuranceagency financialservice realestateagent employmentagency travelagency",
    "other": "automotivebusiness autobodyshop autodealer autopartsstore autorental autorepair autowash gasstation motorcycledealer motorcyclerepair healthclub exercisegym "
             "sportsactivitylocation lodgingbusiness hotel motel bedandbreakfast hostel resort campground childcare school preschool church placeofworship "
             "drycleaningorlaundry selfstorage entertainmentbusiness museum library animalshelter recyclingcenter tireshop",
}
TYPE_TO_KIND = {t: k for k, v in KIND_TYPES.items() for t in v.split()}


def business_kind(soup, text, types):
    """{"id": one of KINDS or "unknown", "from": the evidence}. Only what the page itself says is used:
    its business data first, then the words of its title, headings and text. A close call is "unknown"."""
    for t in types:
        for part in re.split(r"[/:]", t):
            k = TYPE_TO_KIND.get(part.strip().lower())
            if k:
                return {"id": k, "from": f"the business type in the page's data ({part.strip()})"}
    md = meta(soup, "description")
    places = [(5, page_title(soup)), (4, " | ".join(h.get_text(" ", strip=True) for h in soup.find_all("h1")[:3])),
              (2, str((md.get("content") if md else "") or "")),
              (2, " | ".join(h.get_text(" ", strip=True) for h in soup.find_all(["h2", "h3"])[:30])),
              (1, text.flat[:20_000])]
    score, words = dict.fromkeys(KINDS, 0), {k: [] for k in KINDS}
    for weight, s in places:
        s = fold(s).lower()
        for k, rx in KIND_RX.items():
            hits = list(dict.fromkeys(m.group(0) for m in rx.finditer(s)))
            score[k] += weight * min(len(hits), 3)
            words[k] += [h for h in hits if h not in words[k]]
    order = sorted(score, key=score.get, reverse=True)
    best, second = order[0], order[1]
    if score[best] >= 5 and score[best] >= 1.6 * score[second]:
        return {"id": best, "from": "the words on the page (" + ", ".join(words[best][:3]) + ")"}
    return {"id": "unknown", "from": ""}
