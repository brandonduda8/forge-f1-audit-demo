"""f1_read.py - reads a small-business web page the way a careful person would.

Pure functions on an already fetched page: no network, nothing guessed. f1_measure and
f1_pages use them so one fact (is there a phone number, a contact form, opening hours...) is
worked out in one place.

The rule everywhere: match whole words and real shapes ("(630)555-0123", "Mon-Fri 9-5"), not
pieces of words ("book" in "facebook", "owner" in "homeowner"), and when a page can't be
judged (drawn by JavaScript, another language, a frame around another site) say so.

A "yes" from says_...() is something the page really says. A "no" only means that none of the
wordings we know was there: callers must never turn it into "your website doesn't say it".

Words nobody sees (hidden, display:none) are not read. Every pattern here runs on text a stranger
wrote, so none of them may need more than a few steps per character.
"""
import json
import re
import unicodedata
from urllib.parse import unquote, urlparse

BLOCKS = {"address", "article", "aside", "blockquote", "br", "dd", "details", "div", "dl", "dt", "fieldset",
          "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li",
          "main", "nav", "ol", "option", "p", "pre", "section", "select", "summary", "table", "tbody", "td",
          "tfoot", "th", "thead", "tr", "ul"}
SPACED = {"a", "button", "label", "input", "textarea", "img", "svg", "iframe"}
SILENT = {"script", "style", "noscript", "template", "title", "head", "svg"}
MAX_TEXT = 200_000


MAX_DEPTH = 100
_STRINGS = re.compile(r'"(?:[^"\\]|\\.)*"?', re.S)      # (an unclosed one runs to the end: always one pass)


def read_json(text, **kw):
    """json.loads for text a stranger wrote. Python's reader calls itself once for every "[" inside a "[": enough of them
    can end the whole process, not just raise an error, where a thread has a small stack. Too deep: ValueError."""
    depth = 0
    for m in re.finditer(r"[\[{\]}]", _STRINGS.sub("", text)):
        depth += 1 if m.group() in "[{" else -1
        if depth > MAX_DEPTH:
            raise ValueError("nested too deeply")
    return json.loads(text, **kw)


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


UNSEEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)


def unseen(n):
    """Is this one element switched off in the page's own code?"""
    if n.name in ("html", "body"):                       # a page that hides itself until its script runs is still a page
        return False
    a = n.attrs
    if n.name == "dialog" and "open" not in a:
        return True
    if not a:
        return False
    if "hidden" in a and str(a["hidden"]).lower() != "until-found":
        return True
    return "style" in a and bool(UNSEEN.search(str(a["style"])))


def in_unseen(n):
    """Is this element, or anything around it, switched off?"""
    while n is not None:
        if unseen(n):
            return True
        n = n.parent
    return False


class PageText:
    """The readable words of a page (or part of it), one block of the page per line.

    joined: pieces inside one line touch, as they do on screen when a number is split over tags;
    spaced: every piece is kept apart, so "Home" and "About" never become "HomeAbout".
    drop(element) -> True leaves an element out."""

    def __init__(self, node, skip=(), hidden=False, drop=None, limit=MAX_TEXT):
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
                if size > limit:
                    break
                continue
            if name in BLOCKS:
                joined.append("\n")
                spaced.append("\n")
            elif name in SPACED:
                joined.append(" ")
            if closing or (n is not node and (name in skip or (not hidden and unseen(n)) or (drop is not None and drop(n)))):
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

    def lines(self):
        return self.spaced.split("\n")


def page_text(soup):
    """The words of a whole page. When nearly all of it is switched off until a script turns it on,
    the switched-off words are the page."""
    body = soup.body or soup
    t = PageText(body)
    if t.words() < 25:
        full = PageText(body, hidden=True)
        if full.words() > 60:
            return full
    return t


def _tidy(s):
    s = re.sub(r"[^\S\n]+", " ", fold(s))
    return re.sub(r" ?\n[ \n]*", "\n", s).strip()


# ---------------------------------------------------------------- phone numbers

SEP = r"[ .\-/]{0,3}"
NANP = re.compile(r"(?<![\w$\u20ac\u00a3/#\-])(?<!\d[.,])(?P<cc>\+?1[ .\-]{0,3})?(?P<area>\([2-9]\d{2}\)|[2-9]\d{2})(?P<s1>" + SEP + r")"
                  r"(?P<ex>\d{3})(?P<s2>[ .\-]{0,3})(?P<last>\d{4})(?!\d|[.,/:]\d|-\d)")
INTL = re.compile(r"(?<![\w+])\+\d{1,3}[ .\-]{0,2}(?:\(0?\d{1,4}\)[ .\-]{0,2})?\d{1,5}(?:[ .\-/]{0,2}\d{1,5}){1,5}(?!\d)")
# national numbers that start with 0: "020 7946 0958", "030/1234567", "(022) 2345 6789", "04 78 12 34 56", "0176 12 34 56 78"
ZERO = re.compile(r"(?<![\w$\u20ac\u00a3.,/#+\-])\(?0\d{1,4}\)?(?P<s>[ \-/]{0,3})\d{1,8}(?:[ \-]{0,3}\d{2,5}){0,4}(?!\d|[.,:/]\d|-\d)")
PAIRS = re.compile(r"(?<![\w+.,/\-])0[1-9](?P<s>[ .\-])\d\d(?:(?P=s)\d\d){3}(?![\d]|[.,/\-]\d)")                    # French: 04.78.12.34.56
# national numbers without a 0: Spain and Poland "912 34 56 78", "91 234 56 78", "22 123 45 67"; Mexico "55 1234 5678",
# "(55) 1234-5678"; Brazil "(11) 91234-5678". Shapes that nothing else on a page has.
SHAPES = re.compile(r"(?<![\w$\u20ac\u00a3.,/#+\-:])(?<!\d )(?:[6-9]\d{2} \d{2} \d{2} \d{2}|\(?[1-9]\d\)? \d{3} \d{2} \d{2}|"
                    r"\([1-9]\d\) ?9?\d{4}[ \-]\d{4}|[1-9]\d 9?\d{4}[ \-]\d{4})(?! ?\d|[.,:/]\d|-\d)")
# figures that are a phone number only when a word says so, or when they stand alone on a line: "98765 43210", "512 345 678", "555-0123"
MAYBE = re.compile(r"(?<![\w$\u20ac\u00a3.,/#+\-:])(?<!\d )(?:[6-9]\d{4}[ \-]\d{5}|[1-9]\d{2} \d{3} \d{3}|[1-9]\d{8,9}|[2-9]\d{2}-\d{4}|1[38] ?\d{2} ?\d{2})(?! ?\d|[.,:/]\d|-\d)")
AU = re.compile(r"(?<![\w$.,/#+\-])1[38]00[ \-]\d{3}[ \-]\d{3}(?!\d)")
VANITY = re.compile(r"(?<![\w$#])(?:(?:\+?1[ .\-]{1,2})\(?8(?:00|33|44|55|66|77|88)\)?[ .\-]{0,2}|\(?8(?:00|33|44|55|66|77|88)\)?-)"
                    r"(?=[A-Z0-9\-]{0,8}[A-Z]{3})[A-Z0-9](?:-?[A-Z0-9]){6,9}(?![A-Za-z0-9])")
VANITY_LOCAL = re.compile(r"(?<![\w$#\-])(?:1-)?(?:\([2-9]\d{2}\) ?|[2-9]\d{2}-)(?=[A-Z0-9\-]{3,9}(?![\w\-]))"
                          r"(?:[A-Z0-9]{3}-[A-Z]{4}|[A-Z]{3}-[A-Z0-9]{4}|\d{2}-[A-Z]{5}|\d-[A-Z]{6}|\d{3}[A-Z]{4})(?![\w\-])")
PHONE_WORD = re.compile(r"(?:\b(?:phone|phones|tel|telephone|t[e\u00e9]l[e\u00e9]phone|tel[e\u00e9]fono?|telefon|t[e\u00e9]l|call|calls|text|sms|whatsapp|ph|mobile|m[o\u00f3]vil|celular|handy|cell|contact|us|office|"
                        r"direct|ring|dial|appelez|llame|llame al|ll[a\u00e1]menos|ligue|anrufen|t|p|m|c)\b)"
                        r"[\W_]*(?:(?:us|now|today|at|on|number|no|#|fax)[\W_]*){0,3}$", re.I)
NOT_PHONE = re.compile(r"(?:#|\b(?:orders?|invoice|item|sku|part|model|serial|tracking|parcel|account|acct|policy|licen[sc]e|lic|"
                       r"permit|reg|registration|registered|ein|vat|abn|iban|id|isbn|upc|ean|ref|reference|case|claim|company|"
                       r"certificate|cert|member|stock|dot|usdot|npi|fax|f|roc|ccb|cslb|mls|pin|apn|gps|iso|zips?|zip codes?|suites?|model|lot|plot)\b"
                       r"[\s.:#]*(?:(?:no|number|num|nr|id|is)\b)?[\s.:#]*)$", re.I)
CLOCK = re.compile(r"^(?:[01]\d|2[0-4])[0-5]\d$")
YEAR = re.compile(r"^(?:19|20)\d\d$")


def find_phones(text):
    """Phone numbers as written in one piece of text. Dates, prices, ZIP+4 and order numbers are not."""
    text, out = fold(text), []

    def before(m):
        return text[max(0, m.start() - 40):m.start()].rsplit("\n", 1)[-1]

    def add(m):
        line = before(m)
        if NOT_PHONE.search(line) and not PHONE_WORD.search(line):
            return
        out.append((m.start(), _as_shown(squash(m.group(0)))))

    def groups(m):
        return re.findall(r"\d+", m.group(0))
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
        g = groups(m)
        n = sum(map(len, g))
        if all(CLOCK.match(x) for x in g) or ("/" in m.group("s") and len(g[0]) < 3) or \
                (len(g[0]) == 2 and any(YEAR.match(x) for x in g[1:])):
            continue                                 # "0800 - 1700 0900 - 1600", "01/02 2024"
        word, seps = PHONE_WORD.search(before(m)), len(g) > 1
        if (9 <= n <= 12 and seps and (len(g[0]) > 2 or n >= 10)) or n == 11 or (n in (9, 10) and word):
            add(m)
    for m in PAIRS.finditer(text):
        add(m)
    for m in SHAPES.finditer(text):
        if not any(YEAR.match(x) for x in groups(m)[1:]):
            add(m)
    for m in MAYBE.finditer(text):
        end = text.find("\n", m.end())
        alone = not before(m).strip(" -|") and not text[m.end():end if end >= 0 else len(text)].strip(" -|")
        g = groups(m)
        if PHONE_WORD.search(before(m)) or (alone and [len(x) for x in g] == [3, 3, 3]):
            add(m)
    for rx in (AU, VANITY, VANITY_LOCAL):
        for m in rx.finditer(text):
            add(m)
    seen, res = [], []
    for _pos, p in sorted(out):
        k = re.sub(r"\W", "", p).lower()
        k = k[1:] if len(k) == 11 and k[0] == "1" else k
        if not any(k in x or x in k for x in seen):   # one number that two patterns saw
            seen.append(k)
            res.append(p)
            if len(res) >= 50:
                break
    return res


def _as_shown(p):
    """A number whose digits stand in separate tags comes with spaces a visitor doesn't see: "555 -0144"."""
    return re.sub(r"(?<=\d) ?- ?(?=\d)", "-", p)


def phones_in(t):
    """Phone numbers in a PageText, also when a number is split over several tags."""
    out = find_phones(t.spaced)
    digits = [re.sub(r"\W", "", p) for p in out]
    return out + [p for p in find_phones(t.joined) if not any(re.sub(r"\W", "", p) in d or d in re.sub(r"\W", "", p) for d in digits)]


def tel_ok(href):
    """A tel: link that really dials something ("tel:" and "tel:#" don't)."""
    m = re.match(r"\s*(?:tel|callto):(.*)$", unquote(str(href or "")[:300]), re.I | re.S)
    if not m:
        return False
    num = re.split(r"[;,]|ext|x", m.group(1), maxsplit=1)[0] if re.search(r"\d", m.group(1)) else m.group(1)
    return len(re.sub(r"[^0-9A-Za-z]", "", num)) >= 5 and len(re.findall(r"\d", num)) >= 3


def links(node):
    """Everything a visitor can click to go somewhere: links, and the areas of a picture that are links."""
    return node.find_all(["a", "area"], href=True)


def tel_links(node):
    return [a for a in links(node) if re.match(r"\s*(tel|callto):", a["href"], re.I)]


TEL_CODE = re.compile(r"tel:[+\d(%][\w().%\- ]{5,30}")


def call_buttons(node):
    """[(element, tel: address)]: links that dial, and buttons that dial by script (onclick)."""
    out = [(a, a["href"].strip()) for a in tel_links(node) if tel_ok(a["href"])]
    for el in node.find_all(onclick=True):
        m = TEL_CODE.search(str(el["onclick"])[:2000])
        if m and tel_ok(m.group(0)):
            out.append((el, m.group(0)))
    return out


def opens_whatsapp(node, phones):
    """Is one of these numbers a link that opens a WhatsApp chat with it?"""
    for a in node.find_all("a", href=re.compile(r"^\s*(?:https?://(?:wa\.me|api\.whatsapp\.com|web\.whatsapp\.com)/|whatsapp:)", re.I)):
        link = re.sub(r"\D", "", a["href"][:200])
        if len(link) >= 8 and any(link.endswith(re.sub(r"\D", "", p)[-8:]) for p in phones if len(re.sub(r"\D", "", p)) >= 8):
            return True
    return False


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
    known = soup.__dict__.get("_ld")
    if known is not None:
        return known
    items, bad = [], 0
    for s in soup.find_all("script"):
        if "ld+json" not in str(s.get("type") or "").lower():
            continue
        raw = (s.string if s.string is not None else s.get_text()) or ""
        raw = re.sub(r"^\s*(?:<!--|//\s*<!\[CDATA\[|/\*\s*<!\[CDATA\[\s*\*/)|(?:-->|//\s*\]\]>|/\*\s*\]\]>\s*\*/)\s*$", "", raw.strip())
        if not raw.strip():
            continue
        try:
            d = read_json(raw, strict=False)
        except (ValueError, RecursionError):
            try:
                d = read_json(re.sub(r",\s*([}\]])", r"\1", raw), strict=False)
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
    soup.__dict__["_ld"] = (items, bad)
    return items, bad


# things a page's data describes that are not "what this page or business is"
PART_TYPES = {"postaladdress", "geocoordinates", "openinghoursspecification", "imageobject", "searchaction",
              "entrypoint", "listitem", "readaction", "propertyvaluespecification", "contactpoint", "aggregaterating",
              "rating", "person", "review", "offer", "country", "city", "state", "place", "administrativearea",
              "quantitativevalue", "geocircle"}
TYPE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9]{1,49}$")       # what a schema.org type looks like: anything else is not one


def _type_names(t):
    """"http://schema.org/HairSalon" or ["LocalBusiness", "Plumber"] -> the bare names, whatever else is in there left out."""
    out = []
    for x in (t if isinstance(t, list) else [t])[:10]:
        if isinstance(x, str):
            for y in ([x] if "//" in x else x[:300].split("/")):
                y = y[-300:].strip().rstrip("/#").rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
                if TYPE_NAME.match(y):
                    out.append(y)
    return list(dict.fromkeys(out))


def schema_types(soup, items=None):
    """schema.org types on the page, e.g. ["Plumber", "WebSite"]: data blocks first, then marked-up HTML."""
    found = [_type_names(it["@type"]) for it in (json_ld(soup)[0] if items is None else items)]
    found += [_type_names(str(el["itemtype"])[:300].split()[:3]) for el in soup.find_all(attrs={"itemtype": True})]
    for el in soup.find_all(attrs={"typeof": True}):
        found += [[n] for n in _type_names(str(el["typeof"])[:300].split()) if n[:1].isupper()]
    out = ["/".join(names) for names in found if names and not all(n.lower() in PART_TYPES for n in names)]
    return list(dict.fromkeys(out))[:20]


def schema_has(soup, *keys):
    keys = {k.lower() for k in keys}
    for it in json_ld(soup)[0]:
        for k, v in it.items():
            if k.lower() in keys and v:
                return True
    return any(str(e["itemprop"]).lower() in keys for e in soup.find_all(attrs={"itemprop": True}))


# ---------------------------------------------------------------- title, headings, viewport

def wide(s):
    """How many characters take the room of two in Google's results (Chinese, Japanese, Korean)."""
    return sum(1 for c in s[:2000] if unicodedata.east_asian_width(c) in "WF")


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
    real = [s for s in scripts if not HARMLESS_SCRIPT.search((s.get("src") or "")[:400] + " " + (s.string or "")[:400])]
    js = {"code": "javascript", "reason": R_JS}
    if words < 25:
        frames = [f for f in soup.find_all(["iframe", "frame"]) if (f.get("src") or "").strip()
                  and f.find_parent("noscript") is None and not NOT_FORM_FRAME.search(f["src"])
                  and str(f.get("width")) not in ("0", "1") and str(f.get("height")) not in ("0", "1")
                  and not in_unseen(f)]
        if soup.find("frameset") is not None or (words < 10 and frames and body.find(["h1", "img", "form"]) is None):
            return {"code": "frame", "reason": R_FRAME}
        for m in soup.find_all("meta"):
            if str(m.get("http-equiv") or "").lower() == "refresh" and re.search(r"url\s*=", str(m.get("content") or "")[:2000], re.I):
                return {"code": "forward", "reason": R_FORWARD}
        for s in scripts:
            if re.search(r"(?:window|document|self|top)?\.?location(?:\.href)?\s*=\s*[\"']|location\.(?:replace|assign)\(", (s.string or "")[:20_000]) \
                    and body.find(["h1", "img", "form"]) is None:
                return {"code": "forward", "reason": R_FORWARD}
    headings = [h for h in body.find_all(["h1", "h2"], limit=30) if PageText(h).words()]
    if real and words < 150:
        # an empty place where a program builds the page. A chat window's empty holder on a page that has its own
        # headline and words is not one.
        for el in _app_root(soup):
            inside = PageText(el).words()
            if inside > 20 or el.find(["h1", "h2", "form", "p"]) is not None:
                continue
            outside = words - inside
            if outside <= 60 and not (outside >= 15 and any(el not in h.parents for h in headings)):
                return js
    # a page that says a whole line, or gives its number, is a small page: only one without can be all pictures
    if words < 15 and not headings and body.find("form") is None and not phones_in(text) and \
            not any(len(re.findall(r"[^\W\d_]+", x)) >= 5 for x in text.lines()) and \
            any(str(i.get("width", "")) not in ("0", "1") for i in body.find_all("img") if i.find_parent("noscript") is None):
        return {"code": "pictures", "reason": R_PICTURES}
    if not scripts:
        return None
    noscript = " ".join(n.get_text(" ", strip=True)[:500] for n in soup.find_all("noscript", limit=20)).lower()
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


# a host's or owner's stand-in page. As a whole title or headline...
STAND_IN_HEAD = re.compile(
    r"^\W*(?:(?:website |site |page |our (?:new )?(?:web ?)?site (?:is )?|we(?:'re| are) )?(?:coming (?:very )?soon|launching soon|under (?:construction|maintenance))|(?:site |website )?maintenance(?: mode)?|"
    r"(?:grand )?opening (?:very )?soon|(?:we(?:'ll| will) be )?(?:right back|back (?:soon|shortly)|back online (?:soon|shortly))|(?:down for |scheduled |site )maintenance|temporarily (?:unavailable|closed for maintenance)|"
    r"service (?:temporarily )?unavailable|(?:this )?account (?:has been )?suspended|(?:web)?site (?:not found|is suspended|unavailable|not published|is not published|not configured)|(?:web ?)?site (?:has )?expired|"
    r"domain (?:name )?(?:parked|expired|for sale)|parked domain|welcome to nginx|(?:apache2? .{0,20}|default |iis )(?:default )?(?:web ?(?:site|server) )?(?:default )?page(?:: it works)?|it works|"
    r"iis windows server|test page.{0,60}|index of /.{0,80}|error establishing a database connection)\W*$", re.I)
# ...or as a sentence only such a page has
STAND_IN_TEXT = re.compile(
    r"(?:this|the) (?:domain|domain name|web ?page|website) (?:name )?(?:is|may be|has been|has) (?:for sale|parked|expired|available for purchase)|buy this domain|this (?:web ?page|domain) is parked|"
    r"parked free,? courtesy of|this account has been suspended|(?:our|the|this|new) (?:new )?(?:web ?)?site is (?:coming soon|under construction|currently (?:under|down for)|being (?:built|updated|worked on)|on its way|almost ready)|"
    r"(?:down|closed|offline) for (?:scheduled |planned |routine )?maintenance|scheduled maintenance|briefly unavailable for scheduled|"
    r"website coming soon|future home of\b|this (?:store|shop|online store) is (?:currently |temporarily )?unavailable|welcome to nginx|apache2? .{0,20}default page|test page for (?:the )?(?:apache|nginx)|there has been a critical error on this website|"
    r"error establishing a database connection|default web(?:site| site) page", re.I)


# sentences that no working business website has, however many links stand around them
NOBODY_HOME = re.compile(
    r"this domain (?:name )?(?:is|has been) registered,? but may still be available|(?:the |this )?(?:domain(?: name)?|[\w-]{2,60}\.[a-z]{2,12})(?: [\w.-]{3,60})? (?:may|might) be (?:for sale|available for purchase)|"
    r"parked free,? courtesy of|welcome to wordpress\. this is your first post", re.I)


BACK_SOON = re.compile(r"\b(?:back|shortly|soon|sorry|inconvenience|working on|updating|offline)\b")


def placeholder(soup):
    """What a stand-in page says (parked, suspended, coming soon, maintenance, an empty web server) when that is all
    there is instead of a business website, or None. A real page may say such words too: it has more to it."""
    t = page_text(soup)
    n = t.words()
    m = NOBODY_HOME.search(t.flat[:3000]) if n <= 300 else None
    if m:
        return squash(m.group(0))[:60]
    if n > 120 or len({a["href"] for a in soup.find_all("a", href=True) if not re.match(r"\s*(#|\?|mailto:|tel:|https?:|//|javascript:)", a["href"], re.I)}) >= 3:
        return None
    heads = [page_title(soup)] + [h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2"] if n <= 60 else ["h1"], limit=4)]
    for h in heads:
        for part in [h] + re.split(r"\s[|\u2013\u2014\-]\s", h[:200]):
            m = STAND_IN_HEAD.match(squash(fold(part[:200])))
            # "Site maintenance" is also something a landscaper sells
            if m and (not re.fullmatch(r"\W*(?:site |website )?maintenance\W*", part, re.I) or (n <= 60 and t.find(BACK_SOON))):
                return squash(m.group(0))[:60]
    m = STAND_IN_TEXT.search(t.flat[:800])
    return squash(m.group(0))[:60] if m else None


def nothing_there(soup, raw=""):
    """Why there is no web page in this answer at all: "blank", "data" or "garbled", or None."""
    start = (raw or "")[:4000].lstrip("\ufeff \t\r\n")
    if start[:1] in "{[" and "<" not in start[:200]:
        try:
            read_json(raw.strip().lstrip("\ufeff"))
            return "data"
        except (ValueError, RecursionError):
            if re.match(r'[{\[]\s*[{\["]', start):
                return "data"
    odd = sum(1 for c in start if c == "\ufffd" or (c < " " and c not in "\t\r\n\f"))
    if start and odd > 0.05 * len(start):
        return "garbled"
    body = soup.body or soup
    if page_text(soup).words() == 0 and PageText(body, hidden=True).words() == 0 and \
            soup.find(["img", "svg", "iframe", "frame", "object", "embed", "video", "canvas", "form", "script", "picture"]) is None:
        return "blank" if not any(str(m.get("http-equiv") or "").lower() == "refresh" for m in soup.find_all("meta")) else None
    return None


# a whole title or headline that says the page isn't there
NOT_FOUND = re.compile(r"^\W*(?:(?:error\W*)?(?:404\W{0,4})?(?:(?:the |this |that |your )?page (?:not|can'?t be|cannot be|could not be|couldn'?t be|was not|wasn'?t) found|(?:oops\W+)?.{0,20}(?:page|that) (?:doesn'?t|does not|no longer) exists?)|"
                       r"(?:error\W*)?404\W{0,4}(?:error|not found|file not found|page)?\W*$|error 404\b|not found\W*$|nothing (?:was )?found(?: here)?\W*$|page (?:is )?(?:missing|unavailable)\W*$)", re.I)
# "404" in front of a name ("404 | Joe's Plumbing"): only with words that say it. 404 is also a phone area code and a shop name.
MAYBE_NOT_FOUND = re.compile(r"^\W*404\b(?!\W{0,3}\d)", re.I)
NOT_FOUND_WORDS = re.compile(r"\b(?:not (?:be )?found|does(?:n'?t| not) exist|can(?:'?t|not) (?:seem to )?find|no longer (?:here|available|exists?)|may have (?:been )?(?:moved|removed|deleted)|"
                             r"has been (?:moved|removed|deleted)|page you (?:are|were|'re) looking for|broken link|mistyped)\b", re.I)


def says_not_found(soup):
    """A page that answers normally but tells the visitor it isn't there."""
    t = PageText(soup.body or soup)
    if t.words() > 250:
        return False
    h1 = soup.find(["h1", "h2"])
    heads = [page_title(soup)[:300]] + ([squash(fold(h1.get_text(" ", strip=True)))[:300]] if h1 is not None else [])
    return any(NOT_FOUND.search(h) for h in heads) or \
        (any(MAYBE_NOT_FOUND.search(h) for h in heads) and bool(t.find(NOT_FOUND_WORDS)))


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
    "tally.so": "Tally", "forms.zoho": "Zoho", "zohopublic": "Zoho", "forms.office.com": "Microsoft Forms", "outlook.office365.com/owa/calendar": "Microsoft Bookings", "outlook.office.com/book": "Microsoft Bookings",
    "calendar.google.com/calendar/appointments": "Google Calendar", "calendar.app.google": "Google Calendar",
    "airtable.com/embed": "Airtable", "leadconnectorhq.com": "HighLevel", "msgsndr.com": "HighLevel", "marketo.com": "Marketo",
    "formsite.com": "Formsite", "elfsight.com/form": "Elfsight", "emailmeform.com": "EmailMeForm", "youcanbook.me": "YouCanBookMe",
    "zocdoc.com": "Zocdoc", "nexhealth.com": "NexHealth", "localmed.com": "LocalMed", "janeapp.com": "Jane",
    "opentable.com": "OpenTable", "resy.com": "Resy", "exploretock.com": "Tock", "toasttab.com": "Toast",
    "chownow.com": "ChowNow", "clover.com/online-ordering": "Clover", "doordash.com": "DoorDash", "ubereats.com": "Uber Eats",
    "grubhub.com": "Grubhub", "slicelife.com": "Slice", "clio.com": "Clio", "lawmatics.com": "Lawmatics", "square.site": "Square",
    "scheduleengine.net": "ServiceTitan", "scheduleengine.com": "ServiceTitan", "workiz.com": "Workiz", "servicem8.com": "ServiceM8", "gorilladesk.com": "GorillaDesk", "kickserv.com": "Kickserv",
    "vcita.com": "vcita", "vcdnita.com": "vcita", "getsquire.com": "Squire", "joinblvd.com": "Boulevard", "blvd.co": "Boulevard", "mangomint.com": "Mangomint", "phorest.com": "Phorest", "zenoti.com": "Zenoti",
    "momence.com": "Momence", "wellnessliving.com": "WellnessLiving", "timely.com": "Timely", "gettimely.com": "Timely", "sevenrooms.com": "SevenRooms", "yelp.com/reservations": "Yelp",
    "getweave.com": "Weave", "patientpop.com": "Tebra", "tebra.com": "Tebra", "simplepractice.com": "SimplePractice", "clientsecure.me": "SimplePractice", "phreesia.com": "Phreesia", "intakeq.com": "IntakeQ",
    "cal.com": "Cal.com", "savvycal.com": "SavvyCal", "square.online": "Square", "olo.com": "Olo", "thinkreservations.com": "ThinkReservations", "cloudbeds.com": "Cloudbeds",
    "fillout.com": "Fillout", "formstack.io": "Formstack", "pipedrive.com": "Pipedrive", "gravityforms.com": "Gravity Forms", "powr.io/form-builder": "POWR",
}
NOT_FORM_FRAME = re.compile(r"(tawk\.to|intercom|crisp\.chat|livechat|tidio|drift\.com|zendesk|consent|cookie|onetrust|widget\.trustpilot|youtube|youtu\.be|vimeo|wistia|google\.[a-z.]+/maps|maps\.google|openstreetmap|mapbox|"
                            r"facebook\.com|instagram\.com|tiktok\.com|twitter\.com|platform\.x\.com|googletagmanager|doubleclick|"
                            r"googlesyndication|recaptcha|hcaptcha|spotify|soundcloud|matterport|about:blank|yelp\.com|"
                            r"trustpilot|birdeye|elfsight|stripe\.com|paypal|weather|^data:|^javascript:)", re.I)
FORM_WORDS = re.compile(r"(\b|_|-)(form|forms|quote|contact|book|booking|schedul\w*|appointment\w*|estimate\w*|request|inquiry|enquiry|reserv\w*)(\b|_|-)", re.I)
FORM_PATH = re.compile(r"(\b|_|-)(form|forms|quote|contact|booking|appointments?|estimates?|inquiry|enquiry)(\b|_|-)", re.I)
FORM_CODE = re.compile(r"(hbspt\.forms\.create|hbspt\.meetings|MktoForms2|Calendly\.(?:init|show)|typeform\.com/|jotform\.com/|"
                       r"cognitoforms\.com/|paperform\.co/)", re.I)
# the names of those services as they stand in a page's code: an address in a data attribute or a small program
_HOSTS = "|".join(sorted((re.escape(k) for k in {k.partition("/")[0] for k in FORM_SERVICES} if "." in k), key=len, reverse=True))
SERVICE_ADDRESS = re.compile(rf"//((?:[\w-]{{1,63}}\.){{0,4}}(?:{_HOSTS}|forms\.zoho\w*\.[a-z.]{{2,6}})(?:/[\w./%~-]{{0,300}})?)", re.I)
MAX_CODE = 400_000                                   # of the programs written into one page, this much is searched
# programs from other companies that never hold a contact form: a site builder's own files (its forms stand in the page's code), statistics, adverts, fonts,
# maps, videos, consent notes, payment, call counting, share buttons, pictures and reviews
NO_FORM_HOST = re.compile(
    r"(?:^|\.)(?:parastorage|wixstatic|wixapps|wix|squarespace|squarespace-cdn|sqspcdn|wsimg|godaddy|editmysite|weebly|cdn-website|multiscreensite|dudamobile|dudaone|website-files|webflow|shopify|shopifycdn|shopifysvc|shopifycloud|bigcommerce|"
    r"wp|w|wordpress|gravatar|jimstatic|jimdo|framer|framerusercontent|cloudflare|cloudflareinsights|jsdelivr|unpkg|bootstrapcdn|jquery|jqueryui|polyfill|aspnetcdn|fontawesome|typekit|fonts|google|googleapis|gstatic|googletagmanager|google-analytics|"
    r"googleadservices|googlesyndication|doubleclick|googleoptimize|ampproject|facebook|fbcdn|twitter|x|instagram|cdninstagram|tiktok|ttwstatic|linkedin|licdn|pinterest|pinimg|snapchat|sc-static|bing|msn|clarity|hotjar|segment|mixpanel|heap|heapanalytics|"
    r"mouseflow|crazyegg|luckyorange|fullstory|optimizely|newrelic|nr-data|sentry-cdn|sentry|datadoghq-browser-agent|quantserve|scorecardresearch|adroll|criteo|taboola|outbrain|matomo|plausible|fathom|statcounter|"
    r"callrail|calltrk|calltrackingmetrics|tctm|whatconverts|userway|acsbapp|acsbap|accessibe|audioeye|equalweb|cookiebot|cookielaw|onetrust|cookieyes|cookie-script|termly|osano|iubenda|usercentrics|privacy-center|trustarc|"
    r"stripe|paypal|paypalobjects|klarna|afterpay|affirm|youtube|ytimg|vimeo|vimeocdn|wistia|spotify|soundcloud|mapbox|openstreetmap|leafletjs|trustpilot|trustindex|judge|yotpo|stamped|okendo|loox|reviewsonmywebsite|bbb|"
    r"snapwidget|lightwidget|curator|juicer|embedsocial|addtoany|addthis|sharethis|chimpstatic|list-manage|klaviyo|ctctcdn|constantcontact|mailerlite|convertkit|omnisend|privy|optinmonster|omappapi|weatherwidget|flickr|amazon-adsystem)\.[a-z.]{2,12}$", re.I)
EMPTY_WIDGET = re.compile(r"(?:^|[\s_-])(?:widget|embed|embedded|elfsight|mount|portlet)(?:$|[\s_-])", re.I)
OTHER_WIDGET = re.compile(r"review|testimonial|rating|insta|social|feed|map|weather|video|slider|carousel|gallery|cookie|consent|music|player|translate|currency|cart", re.I)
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


def _by_id(soup):
    """{id: its words} for the few elements that label a form box from elsewhere (aria-labelledby)."""
    want = {i for f in soup.find_all(attrs={"aria-labelledby": True}) for i in str(f["aria-labelledby"])[:200].split()}
    return {str(e["id"]): e.get_text(" ", strip=True)[:120] for e in soup.find_all(id=True) if str(e["id"]) in want} if want else {}


def _labels(soup):
    labels = {}
    for lb in soup.find_all("label"):
        if lb.get("for"):
            labels.setdefault(lb["for"], lb.get_text(" ", strip=True)[:200])
    return labels


def _field_hint(f, labels, ids):
    bits = [str(f.get(k) or "")[:120] for k in ("name", "id", "type", "placeholder", "aria-label", "title", "autocomplete", "data-aid")]
    lab = labels.get(f.get("id"))
    if lab is None and f.find_parent("label") is not None:
        lab = f.find_parent("label").get_text(" ", strip=True)[:200]
    bits += [lab or ""] + [ids.get(i, "") for i in str(f.get("aria-labelledby") or "")[:200].split()]
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", " ".join(bits)).lower().replace("_", " ")


F_EMAIL = re.compile(r"e-?mail|correo|courriel|\bmel\b")
F_PHONE = re.compile(r"\b(?:phone|tel|telephone|mobile|cell|whatsapp|t[e\u00e9]l[e\u00e9]phone|tel[e\u00e9]fono?|telefone?|telefon\w*|handy|celular)\b|phone\b|phone ?number")
F_MESSAGE = re.compile(r"message|comments?\b|details|describe|how can we|how may we|project|question|what do you need|what can we|tell us|inquiry|enquiry|mensaje|mensagem|nachricht|consulta|commentaire|\bjob\b|problem|notes?\b")
F_CLEAR = re.compile(r"[^\W\d_]{3,}")
VAGUE = {"text", "input", "field", "fields", "form", "textarea", "select", "one", "item", "element", "wpforms", "gform", "gravity", "ninja", "forms", "nf", "fld", "comp", "box", "value", "data", "txt", "off", "required"}
A_COMMENT = re.compile(r"comment-?form|wp-comments-post|\bcomments?\b(?!s? ?form)|/comment|respond\b")
A_SIGNUP = re.compile(r"subscri\w*|newsletter|mailchimp|mc-embedded|mc4wp|list-manage|klaviyo|constantcontact|ctct|mailing|mailerlite|convertkit|optin|opt-in|sign-?up")
A_JOB = re.compile(r"\b(?:resume|r[e\u00e9]sum[e\u00e9]|curriculum|cv|cover letter|employment|careers?|vacanc\w+|apply for|job application|desired position|position applied|work experience)\b")
A_REVIEW = re.compile(r"\brating\b|reviewform|review-form|your review|leave a review|write a review")
B_CONTACT = re.compile(r"\b(?:send|submit|request|contact|quotes?|estimates?|appointments?|book|booking|reserve|schedule|call me|call back|callback|consultation|availability|get started|get in touch|ask|inquire|enquire|"
                       r"inquiry|enquiry|message|reach|let'?s talk|enviar|envoyer|senden|absenden|anfragen|solicitar|contactar|invia|wy\u015blij|verstuur|verzenden)\b", re.I)
B_SIGNUP = re.compile(r"\b(?:subscribe|sign ?-?up|join|notify me|get updates|keep me posted|download|get the (?:guide|book|coupon)|abonnieren|s'abonner|suscrib\w+)\b", re.I)
B_STRONG = re.compile(r"\b(?:quotes?|estimates?|appointments?|book|call me|call back|callback|consultation|request|contact|get in touch|inquir\w+|enquir\w+|message|schedule|reserve)\b", re.I)


def _kind_of_fields(fields, hints, act, buttons):
    """What one set of form boxes is for. "contact" needs an email address or phone number to answer to, plus
    room for a message or a button that asks for contact. "unclear" is a form whose code doesn't say."""
    types = [str(f.get("type") or "text").lower() if f.name == "input" else f.name for f in fields]
    whole = " | ".join(hints)
    if "password" in types:
        return "login"
    if len(fields) <= 2 and ("search" in types or re.search(r"\bsearch", whole + " " + act)
                             or any(str(f.get("name") or "").lower() in ("q", "s", "query") for f in fields)):
        return "search"
    if re.search(r"add[_-]?to[_-]?cart|/cart|product[-_]form|variations_form|/checkout", act):
        return "shop"
    if A_REVIEW.search(act + " " + whole):
        return "review"
    if A_COMMENT.search(act) or (any(re.search(r"\bcomment\b", h) for h in hints) and any(re.search(r"\bauthor\b", h) for h in hints)):
        return "comment"
    if "file" in types and A_JOB.search(whole + " " + act + " " + buttons.lower()) or A_JOB.search(act + " " + buttons.lower()):
        return "job"
    email = "email" in types or bool(F_EMAIL.search(whole))
    phone = "tel" in types or bool(F_PHONE.search(whole))
    area = "textarea" in types
    message = area or bool(F_MESSAGE.search(whole))
    vague = [h for h in hints if not [w for w in F_CLEAR.findall(h) if w not in VAGUE]]
    if (email or phone) and message:
        return "contact"
    signup = bool(A_SIGNUP.search(act) or B_SIGNUP.search(buttons))
    if (email or phone) and not signup and B_CONTACT.search(buttons) and (phone or len(fields) >= 2 or B_STRONG.search(buttons)):
        return "contact"
    if (email or phone) and (signup or len(fields) <= 2):
        return "signup"
    if area and vague:
        return "contact"                             # field names some builders use say nothing ("input_1")
    if vague and len(vague) >= len(fields) / 2 and len(fields) >= 2:
        return "unclear"
    if (email or phone) and len(fields) >= 3:
        return "unclear"
    return "other"


def _real_field(f):
    return not (f.name == "input" and str(f.get("type") or "text").lower() in SKIP_TYPES) \
        and "recaptcha" not in str(f.get("name") or "").lower() and "honeypot" not in str(f.get("name") or "").lower() and not unseen(f)


def form_kind(form, labels=None, ids=None):
    """"contact" (you can leave your details), "signup" (a mailing list), "search", "login", "shop", "comment",
    "review", "job", "unclear", "other" or "empty"."""
    labels = _labels(form) if labels is None else labels
    fields = [f for f in form.find_all(["input", "textarea", "select"], limit=200) if _real_field(f)]
    if not fields:
        return "empty"
    hints = [_field_hint(f, labels, ids or {}) for f in fields]
    act = " ".join(str(x)[:300] for x in (form.get("action") or "", form.get("id") or "", form.get("name") or "", " ".join(form.get("class") or []),
                                          form.get("role") or "", form.get("aria-label") or "")).lower()
    buttons = " | ".join((b.get_text(" ", strip=True) or str(b.get("value") or "") or str(b.get("aria-label") or ""))[:80]
                         for b in form.find_all(["button", "input"], limit=300)
                         if b.name == "button" or str(b.get("type") or "").lower() in ("submit", "button"))
    return _kind_of_fields(fields, hints, act, buttons)


HOLDER = re.compile(r"(?:^|[\s_-])(?:contact|quote|booking|appointment|estimate|inquiry|enquiry|request|lead|embed|embedded)?-?(?:form|forms|booking|scheduler|appointments?|contact-?form)(?:$|[\s_-])", re.I)


def _service_in_code(soup):
    """The form or booking service whose address stands in the page's code: in any attribute of any element (a program's own address,
    form_url, data-tally-src...) or in a program written into the page. Links and pictures are not code."""
    for el in soup.find_all(True):
        if el.name in ("img", "link", "meta", "source", "form", "base") or not el.attrs:
            continue
        for k, v in el.attrs.items():
            if k != "href" and isinstance(v, str) and "//" in v:
                m = SERVICE_ADDRESS.search(v[:5000])
                if m and service_of("https://" + m.group(1)):
                    return service_of("https://" + m.group(1))
    left = MAX_CODE
    for el in soup.find_all("script", src=False):
        code = (el.string or "")[:left]
        if not code or "ld+json" in str(el.get("type") or "").lower():     # the business's own data names its pages elsewhere
            continue
        left -= len(code)
        m = SERVICE_ADDRESS.search(code.replace("\\/", "/"))
        if m and service_of("https://" + m.group(1)):
            return service_of("https://" + m.group(1))
        m = FORM_CODE.search(code)
        if m:
            return service_of(m.group(1)) or {"hbspt": "HubSpot", "mktof": "Marketo", "calen": "Calendly"}.get(m.group(1)[:5].lower(), "another service")
        if left <= 0:
            break
    return None


A_HOST = re.compile(r"(?:https?:)?//([\w-]{1,63}(?:\.[\w-]{1,63}){1,5})(?=[/\"'?:])", re.I)


def _strange_program(soup, page):
    """Does the page load a program from a company we don't know? It may draw a form or a chat window that we can't see."""
    from f1_trust import org_domain
    try:
        here = org_domain((urlparse(page).hostname or "").lower()) if page else None
    except ValueError:
        here = None

    def strange(address, host):
        host = host.lower()
        return org_domain(host) != here and not NO_FORM_HOST.search(host) and not HARMLESS_SCRIPT.search(address)
    left = MAX_CODE
    for x in soup.find_all("script"):
        if x.get("src"):
            m = A_HOST.match(str(x["src"]).strip()[:2000] + "/")
            if m and not x.has_attr("nomodule") and strange(str(x["src"])[:2000], m.group(1)):
                return True
            continue
        code = (x.string or "")[:max(left, 0)]
        left -= len(code)
        if "createElement" in code:                  # the usual snippet: a small program that fetches the real one
            code = code.replace("\\/", "/")
            if any(strange(code[m.start():m.end() + 80], m.group(1)) for m in A_HOST.finditer(code)):
                return True
    return False


def _empty_place(soup):
    """An empty element whose name says that a program puts a form or a widget there."""
    for el in soup.find_all(True, limit=20_000):
        if el.name not in ("div", "section", "span") and "-" not in el.name:
            continue
        name = " ".join([str(el.get("id") or "")] + (el.get("class") or []))[:500] if "-" not in el.name else el.name
        if (HOLDER.search(name) or (EMPTY_WIDGET.search(name) and not OTHER_WIDGET.search(name))) \
                and el.find(["input", "textarea", "form", "a", "img"]) is None and not PageText(el).words():
            return True
    return False


def forms(soup, page=""):
    """{"kinds": [...], "service": name of an embedded form service or None, "frame": address of a frame that
    may hold a form but can't be looked into, or None, "drawn": may a program draw a form here that we can't see}."""
    labels, ids = _labels(soup), _by_id(soup)
    all_forms = soup.find_all("form", limit=60)
    kinds = [form_kind(f, labels, ids) for f in all_forms]
    if "contact" not in kinds:
        # builders that draw a form without the form tag: a message box plus other fields outside any form
        loose = [f for f in soup.find_all(["input", "textarea", "select"], limit=300) if f.find_parent("form") is None and _real_field(f)]
        if any(f.name == "textarea" for f in loose) and len(loose) >= 3 and \
                _kind_of_fields(loose, [_field_hint(f, labels, ids) for f in loose], "", "send") == "contact":
            kinds.append("contact")
    service = frame = None
    for f in soup.find_all(["iframe", "embed", "object"], limit=200):
        src = str(f.get("src") or f.get("data-src") or f.get("data") or f.get("data-lazy-src") or "").strip()[:2000]
        if not src or f.find_parent("noscript") is not None or NOT_FORM_FRAME.search(src):
            continue
        name = service_of(src)
        words = " ".join(str(f.get(k) or "")[:200] for k in ("title", "name", "id", "aria-label")) + " " + " ".join(f.get("class") or [])
        try:
            path = urlparse(src).path
        except ValueError:
            path = ""
        if name:
            service = service or name
        elif FORM_WORDS.search(words) or FORM_PATH.search(path):
            service = service or "another service"
        elif str(f.get("width")) not in ("0", "1") and str(f.get("height")) not in ("0", "1") and not in_unseen(f):
            frame = frame or src[:120]
    if service is None and "contact" not in kinds:
        service = _service_in_code(soup)
    if service is None:
        for attrs in FORM_HOLDER:
            if soup.find(attrs=attrs) is not None:
                service = "another service"
                break
    drawn = service is None and "contact" not in kinds and soup.find("script") is not None and \
        (_strange_program(soup, page) or _empty_place(soup))
    return {"kinds": kinds, "service": service, "frame": frame, "drawn": drawn}


MAIL_LINK = re.compile(r"^\s*mailto:[^?\s]+@|/cdn-cgi/l/email-protection", re.I)      # the second is Cloudflare hiding one
MAIL_TEXT = re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{2,63}){1,4}")


def shows_mail(soup, text):
    """An email link, or an email address written out."""
    return soup.find("a", href=MAIL_LINK) is not None or bool(text.find(MAIL_TEXT)) or \
        soup.find(class_="__cf_email__") is not None


BOOK_LABEL = re.compile(r"\b(?:book (?:now|online|here|today|direct|a|an|your|this|my|our|appointments?)|book$|book it|reserve|reservations?|check availability|schedule|appointments?|order online|order (?:now|here|pickup|delivery)|"
                        r"buy tickets|get tickets|register|enroll)\b")


def booking_link(soup, page=""):
    """(service name, address) of the first link to an outside form, booking or ordering service. With the page's own
    address, a link to any other website that says "Book now" counts too: nobody knows every booking service."""
    from f1_net import site_key
    said = None, None
    here = site_key(page) if page else None
    for a in links(soup):
        if not re.match(r"\s*(https?:)?//", a["href"], re.I):
            continue
        n = service_of(a["href"])
        if n:
            return n, a["href"].strip()
        if here and not said[0]:
            u = re.sub(r"^\s*//", "https://", a["href"].strip())
            there = site_key(u)
            if there and there != here and not social_net(u) and not MAPS.search(u[:2000]) and BOOK_LABEL.search(squash(fold((a.get_text(" ", strip=True) or str(a.get("alt") or ""))[:60])).lower()):
                said = (urlparse(u).hostname or "")[:60], u
    return said


# ---------------------------------------------------------------- which link is the contact page?

_CT = r"(?:contact(?:e|o|ez|ar)?|kontakt|contatti|contato)"
CONTACT_RANK = [
    re.compile(rf"^(?:{_CT}|{_CT} (?:us|me|nous|page|info|information|details|form|our \w+)|contacts? (?:&|and) \w+|get in touch|reach us|reach out|talk to us|message us|write to us|email us|nous contacter)$"),
    re.compile(rf"\b(?<!non )(?<!no )(?:{_CT}|contacts|contactenos|get in touch|reach us|reach out|talk to us|message us|write to us|email us)\b(?! (?:lens|lenses|sports?|allerg\w+|dermatitis|prescriptions?))"),
    re.compile(r"\b(quotes?|estimates?|enquir(?:y|e|ies)|inquir(?:y|e|ies)|consultation|consult|request (?:service|info|information|a call|a callback|an? appointment))\b"),
    re.compile(r"\b(book|booking|bookings|schedule|scheduling|appointments?|reserve|reservations?)\b(?! (?:club|store|shop|stores|reviews?|list|of|release))"),
    # not called "contact", but people do look there: only ever counted when it does help
    re.compile(r"\b(say hello|find us|visit us|visit|connect with us|connect|let'?s talk|directions|locations?|help|support|impressum|about(?: us)?)\b"),
]
SOFT = len(CONTACT_RANK) - 1


def words_of_path(path):
    path = re.sub(r"\.(html?|php|aspx?|cfm|jsp)$", "", unquote(path or ""), flags=re.I)
    path = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", path)
    return squash(re.sub(r"[^A-Za-z0-9]+", " ", path)).lower()


def contact_rank(a, url):
    """0 to 3 for a link to a contact, quote or booking page (0 is the best), SOFT for a page that may also say
    how to get in touch, None for any other link. Judged on the link's words and the page's own path, never
    on the host name."""
    label = squash(fold(" ".join([a.get_text(" ", strip=True), a.get("aria-label") or "", a.get("title") or "", (a.get("alt") or "") if a.name == "area" else ""]))).lower()
    try:
        path = words_of_path(urlparse(url).path[-200:])
    except ValueError:
        return None
    if len(label) > 60:
        label = ""                                   # a whole card or paragraph, not a button
    for i, rx in enumerate(CONTACT_RANK):
        if rx.search(label) or rx.search(path):
            return i
    return None


def is_contact(a, url):
    k = contact_rank(a, url)
    return k is not None and k < SOFT


LEGAL_PATH = re.compile(r"\b(privacy|terms|cookies?|legal|disclaimer|accessibility|sitemap|login|log in|sign in|signin|cart|"
                        r"checkout|account|wp admin|wp login|feed|tag|category|author|policy|policies|conditions)\b")
RISKY_LINK = re.compile(r"(add[-_]to[-_]cart|logout|log-out|signout|sign-out|unsubscribe|remove_item|delete|empty-cart|replytocom)", re.I)

CTA = re.compile(r"\b(get (?:a |your |an |my )?(?:free |instant |fast |no-obligation )*(?:quotes?|estimates?|started|in touch|directions)|"
                 r"(?:free|request (?:a |an |your )?(?:free )?|instant|online) ?(?:quotes?|estimates?|consultations?|inspections?|appointments?|service|info|information)|"
                 r"schedule|book|booking|reserve|reservations?|order (?:now|online|here|today)|shop (?:now|online|all)|buy (?:now|online|tickets)|add to (?:cart|bag|basket)|"
                 r"contact|call (?:us|now|today|for)|text us|email us|message us|visit us|find us|come (?:see|visit)|stop by|sign up|subscribe|enroll|register|apply now|"
                 r"make an appointment|view (?:our )?menu|talk to|ask (?:us|about)|donate|give (?:now|today|online)|join|plan (?:a|your) visit|get (?:help|pricing|prices|tickets)|see (?:our )?(?:prices|menu|times)|start (?:now|here|today)|check availability|request|enquire|inquire|write (?:to )?us|send (?:us )?a message)\b")


def has_next_step(soup, text=None, found=None):
    """Does the page offer a clear next step: a phone or email link, a form, or a button or link that asks?"""
    if call_buttons(soup):
        return True
    if soup.find("a", href=re.compile(r"^\s*(mailto:[^?\s]+@|sms:|https?://(wa\.me|api\.whatsapp|m\.me)/)|/cdn-cgi/l/email-protection", re.I)) is not None:
        return True
    f = found or forms(soup)
    if "contact" in f["kinds"] or "shop" in f["kinds"] or f["service"] or booking_link(soup)[0]:
        return True
    for el in soup.find_all(["a", "button", "input"]):
        label = el.get_text(" ", strip=True) or str(el.get("value") or el.get("aria-label") or "")
        if len(label) <= 60 and CTA.search(fold(label).lower()):
            return True
    return bool(CTA_TEXT.search((page_text(soup) if text is None else text).low))


CTA_TEXT = re.compile(r"\b(get a (free )?quote|free estimate|call (?:us|now|today)|contact us|book (?:now|online|today)|request service|"
                      r"give us a (?:call|ring)|schedule (?:a|an|your|now|today|online)|email us|stop by|visit us)\b|\bcall(?: us)?(?: at| on)?:? ?[(+]?\d")


# ---------------------------------------------------------------- hours, place, and other plain statements

_T = r"\d{1,2}(?:[:.]\d{2})? ?(?:[ap]\.? ?m\b\.?|[ap]\b|h(?:\d\d)?\b)?"
_TT = r"(?:\d{1,2}(?:[:.]\d{2})? ?[ap]\.? ?m\b\.?|\d{1,2}:\d{2}|\d{1,2} ?[ap]\b|\d{1,2} ?h(?:\d{2})?\b|noon|midday|midnight)"
_DAY = r"\b(?:mon|tues?|wed(?:nes)?|thur?s?|fri|sat(?:ur)?|sun)(?:days?)?\b\.?|\b(?:daily|every ?day|weekdays?|weekends?|weeknights?|nightly)\b"
_DAY += r"|\b(?:mo?|tu|we?|th|fr?|sa) ?- ?(?:th|fr?|sat?|sun?|s)\b\.?"
_TO = r" ?(?:-|to|until|till?|through|and) ?"
_MIL = r"(?:[01]\d|2[0-3])[0-5]\d"
# what makes two numbers something else than a time: "Sunday: 3-5 guests", "Monday 12.24.2024"
_NOT = (r"(?! ?(?:guests?|people|persons?|inch\w*|feet|ft|years?|yrs?|ages?|kids|child\w*|students?|lbs?|pounds|miles?|days?\b|weeks?|months?|%|percent|dollars|minutes?|mins?|pm? ?class|"
        r"players?|seats?|servings?|cups|sets?|reps?|cm|mm|kg)|[./]\d)")
HOURS = [
    re.compile(rf"(?:{_DAY})[^\d$#]{{0,40}}(?<!\bages )(?<!\bage ){_T}{_TO}(?:{_T}|noon|midnight|close|late){_NOT}"),
    re.compile(rf"\b(?:hours|open|opening times?|we'?re here|business hours)\b.{{0,40}}?(?:{_TT}{_TO}(?:{_T}|close|late)|{_T}{_TO}{_TT}){_NOT}"),
    re.compile(rf"\bhours\b.{{0,12}}?{_T}{_TO}{_T}[^\d]{{0,25}}(?:{_DAY})"),
    re.compile(rf"\bopen\b.{{0,30}}\b(?:until|till?|from|at) {_TT}{_NOT}"),
    re.compile(rf"{_TT}{_TO}{_TT}[^\d]{{0,25}}(?:{_DAY})"),
    re.compile(rf"(?:{_DAY})[^\d]{{0,20}}{_TT}[ |,]{{1,3}}{_TT}{_NOT}"),                             # a table: Monday | 7:00 AM | 5:00 PM
    re.compile(rf"(?:{_DAY}|\bhours\b|\bopen\b)[^\d$#]{{0,30}}{_MIL} ?(?:h|hrs|hours)?{_TO}{_MIL}\b(?!-)"),       # 0700-1700
    re.compile(r"\bopen (?:from )?\d{1,2}(?:-| to )\d{1,2}\b(?=[.,;|]|$| daily| every| \w+day)"),
    re.compile(r"\b24 ?/ ?7\b|\b(?:open|available|here) 24[ -]hours\b|\b24 hours,? (?:a day|every day|7 days)\b|\bopen (?:daily|every ?day|(?:7|seven) days|year[ -]round|day and night)|\b(?:7|seven) days a week\b|\bdawn (?:to|till?|until) dusk\b"),
    re.compile(r"\bby appointment\b"),
    re.compile(rf"\bclosed (?:on )?(?:{_DAY})|(?:{_DAY}) ?:? ?closed\b"),
    re.compile(rf"(?<!\d )(?<!-)\bhours ?(?:are |is |: ?|- ?)?(?:from )?\d{{1,2}}{_TO}\d{{1,2}}\b{_NOT}(?![:.]?\d| ?hours?)"),                       # "Hours: 9 to 5"
    re.compile(r"\b(?:open|hours|staffed|here)\b[^.!?|]{0,20}\b(?:eight|nine|ten) (?:to|until|till) (?:four|five|six|seven)\b"),
    re.compile(rf"\b(?:we|kitchen|shop|store|office|taproom|bar|counter) (?:is )?(?:opens?|closes?|closed) at (?:\d{{1,2}}(?::\d\d)?\b|noon|midnight){_NOT}"),
    re.compile(rf"\b(?:breakfast|brunch|lunch|dinner|supper):? (?:is |from |served |daily ){{0,2}}{_T}{_TO}{_T}{_NOT}(?! ?(?:courses?|dollars|items?))"),
    # a church or a class has starting times instead
    re.compile(rf"\b(?:mass(?:es)?|worship|services?|service times?|shabbat|prayers?|liturgy|confessions?)\b[^\d]{{0,40}}{_T}"),
]
HOURS_LINK = re.compile(r"^(?:opening |business |store |our |shop |office )?(?:hours|opening times)\b|\bhours (?:&|and) (?:location|directions)|\blocations? (?:&|and) hours\b|\b(?:service|mass|worship) times\b")


# a day in the calendar right beside the times, or the name of a happening before them: those are the times of one event
_DATE = r"(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]{0,6}\.? \d{1,2}(?:st|nd|rd|th)?\b|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"
DATE_AFTER, DATE_BEFORE = re.compile(rf"^[\s,|(-]{{0,4}}(?:on )?\b(?:{_DATE})"), re.compile(rf"\b(?:{_DATE})[\s,|:)-]{{0,4}}(?:from |at )?$")
ONE_EVENT = re.compile(r"\b(?:event|open house|concert|workshop|webinar|party|fundraiser|tasting|recital|festival|book signing|ribbon cutting|grand opening)\b[^.!?|]{0,20}$")


def says_hours(soup, text):
    if schema_has(soup, "openingHours", "openingHoursSpecification"):
        return True
    for t in (text.low, text._low_joined):
        for rx in HOURS:
            for m in rx.finditer(t):
                before = t[max(0, m.start() - 40):m.start()]
                if not (DATE_AFTER.search(t[m.end():m.end() + 30]) or DATE_BEFORE.search(before) or ONE_EVENT.search(before)):
                    return True
    return False


# original spelling: a place starts with a capital letter ("Serving Elmhurst", not "serving suggestion" or "Serving size")
AREA_NAMED = re.compile(r"\b(?:(?:[Ss]erving|SERVING|[Cc]overing|[Ss]erves|[Ww]e (?:proudly )?(?:serve|cover|work in|travel to|service)|[Aa]vailable in|[Ll]ocated in|[Bb]ased in|[Tt]hroughout|"
                        r"[Aa]nywhere in|[Aa]ll over|[Aa]ny (?:address|home|house|town|job) in|[Aa]cross|\b[Ww]e (?:proudly )?(?:help|look after|care for|fix|clean|mow|paint|deliver|cater|repair|install|work)\b[^.!?|]{0,30}? (?:in|around|near|across|to))"
                        r"(?: (?:all of|all|the|greater|homes in|homeowners in|families in|customers in|clients in|patients in|businesses in|people in|families and businesses in|residents of|both|downtown|metro|north\w*|south\w*|east\w*|west\w*)){0,4}"
                        r" (?!Breakfast|Lunch|Dinner|Brunch|Size|Suggest|Up\b|Food|Fresh|You\b|Your\b|Our\b|Customers|Clients|Families|On\b|Hot|Cold|Tea|Coffee|As\b|Time|Since|Beer|Wine|Alcohol|Patio|All\b|Only|Each)[A-Z][\w.'-]+)")
# "in Plainfield, Joliet and Oswego": three or more places in a row
TOWNS = re.compile(r"\b(?:in|In|near|around|cover) (?!(?:Spring|Summer|Fall|Autumn|Winter|January|February|March|April|May|June|July|August|September|October|November|December|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|English|Spanish|Polish|French|German|Italian|"
                   r"Red|Blue|Green|Black|White|Small|Medium|Large|Google|Facebook|Yelp|Word|Excel)\b)[A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,2},(?: [A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,2},){0,12}(?: [A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,2})? (?:and|&) (?:(?:all of|the) )?[A-Z][\w'-]+")
AREA = re.compile(r"\bservice (?:areas?|locations?)\b|\bareas? (?:we )?(?:serve|served|serviced|cover|covered)\b|\bcoverage area\b|\b(?:communities|cities|towns|places|neighborhoods|suburbs) (?:that )?we (?:serve|cover|work in)\b"
                  r"|\b(?:and|the|all|its|&) (?:surrounding|nearby|neighboring|neighbouring) (?:areas?|communities|suburbs|towns|cities|counties|villages|neighborhoods)\b"
                  r"|(?<!not )(?<!n't )\b(?:serv(?:e|es|ing)|cover(?:s|ing)?) (?:all |all of |the |most of |both ){0,3}(?:[a-z.]+ ){0,3}(?:suburbs|counties|county|towns|communities|metro)\b"
                  r"|\bwithin (?:a )?\d+[ -](?:miles?|km|kilometers|minutes?)(?: radius)? of\b|\b(?:all of|throughout|across|and all of) [a-z .]{2,30}\b(?:county|counties|metro|area|suburbs)\b"
                  r"|\bwe (?:come|travel|drive) to you\b|\b(?:chicagoland|tri-?state area|metro area)\b")
STREET = (r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Ct|Court|Pl|Place|Pkwy|Parkway|Hwy|Highway|"
          r"Way|Sq|Square|Ter|Terrace|Cir|Circle|Plaza|Trail|Trl|Pike|Broadway|Route|Rte|Close|Mews|Crescent)")
# written the way addresses are: a number, then capitalised words ("18 Mill St", not "30 years on the way")
STREET_LINE = re.compile(rf"(?<![\w.])\d{{1,5}}[A-Za-z]?,? (?!(?:Day|Minute|Min|Hour|Star|Year|Bedroom|Best|Easy|Percent|Mile|Step|Great|Simple|Quick|Top|Reasons?|Ways?|Tips?)s?\b)(?:[NSEW]{{1,2}}\.? )?(?:(?:[A-Z][\w.'-]*|\d+(?:st|nd|rd|th)) ){{0,4}}"
                         rf"(?:{STREET}|{STREET.upper().replace('(?:', '(?:', 1)})\b")
ADDRESS = [
    re.compile(r"\b(?:al|ak|az|ar|ca|co|ct|de|dc|fl|ga|hi|ia|id|il|in|ks|ky|la|ma|md|me|mi|mn|mo|ms|mt|nc|nd|ne|nh|nj|nm|nv|ny|oh|"
               r"ok|or|pa|ri|sc|sd|tn|tx|ut|va|vt|wa|wi|wv|wy),? \d{5}(?:-\d{4})?\b"),
    re.compile(r"\b[a-z]{1,2}\d[a-z\d]? \d[a-z]{2}\b"),
    re.compile(r"\b[a-z]\d[a-z] ?\d[a-z]\d\b"),
    re.compile(r"\b(?:calle|avenida|avda\.?|carrer|plaza|paseo|rua|via|viale|piazza|rue|place|boulevard|quai) [\w'-]+(?: [\w'-]+){0,4},? \d{1,4}\b|\b\d{1,4},? (?:bis )?(?:rue|avenue|boulevard|place|quai|chemin) [a-z]"),
    re.compile(r"\b[a-z\u00df-\u00ff-]{3,30}(?:stra(?:\u00df|ss)e|str\.|platz|weg|allee|gasse) \d{1,4}\b|\bul\. [\w'-]+(?: [\w'-]+){0,3} \d{1,4}\b"),
]
MAPS = re.compile(r"(^|[/.])(google\.[a-z.]{2,7}/maps|maps\.google\.|maps\.app\.goo\.gl|goo\.gl/maps|g\.page|g\.co/kgs|g\.co/maps|share\.google/|business\.google\.com|"
                  r"search\.google\.[a-z.]{2,7}/local/|google\.[a-z.]{2,7}/search\?[^\"']{0,500}(?:ludocid=|kgmid=|lrd=|stick=)|google\.[a-z.]{2,7}/local/)", re.I)
MAP_CODE = re.compile(r"maps\.googleapis\.com/maps/api/|maps\.google\.[a-z.]{2,7}/maps/api/", re.I)


def map_link(soup):
    """A link to, or an embedded map of, the business on Google."""
    for a in links(soup):
        if MAPS.search(a["href"][:2000]):
            return "link"
    for f in soup.find_all("iframe"):
        if MAPS.search(str(f.get("src") or f.get("data-src") or f.get("data-lazy-src") or "")[:2000]):
            return "map"
    if any(MAP_CODE.search(str(x.get("src") or "")[:300]) for x in soup.find_all(["script", "img"])):
        return "map"
    return None


# "We specialize in Roofing, Siding and Gutters" lists work, not towns
LISTS_WORK = re.compile(r"\b(?:speciali[sz]\w*|specialists?|experts?|expertise|experienced?|trained|training|certified|degrees?|skilled|focus\w*|classes|lessons|courses|interested|believe|deals?|dealing)\b[^.!?|]{0,25}$", re.I)


def _names_towns(flat):
    return any(not LISTS_WORK.search(flat[max(0, m.start() - 50):m.start()]) and not any(rx.search(m.group(0).lower()) for rx in KIND_RX.values()) for m in TOWNS.finditer(flat))


def says_area(soup, text):
    return bool(AREA_NAMED.search(text.flat) or _names_towns(text.flat) or text.find(AREA)) or schema_has(soup, "areaServed", "serviceArea")


def says_address(soup, text):
    return bool(STREET_LINE.search(text.flat)) or any(text.find(rx) for rx in ADDRESS) or schema_has(soup, "streetAddress") or bool(map_link(soup)) or \
        any(re.search(r"\d", a.get_text()) for a in soup.find_all("address"))


_SOON = (r"(?:\d{1,3}|one|two|three|four|five|ten|twenty|thirty|sixty|a few|a couple of|an?|the|the same|the next|1-2|24-48) ?(?:to \d{1,3} )?(?:business |working |full )?"
         r"(?:hours?|hrs?|minutes?|mins?|days?|rings?|evening|morning)\b")
_BACK = (r"(?:repl(?:y|ies)|respon[ds]\w*|answer(?:s|ed)?|get back to you|(?:call|ring|phone|text|write|e-?mail) (?:you )?back|call-?backs?|be (?:there|out|with you|in touch|at your door)|on[ -]?site|on our way|arriv(?:e|es|al)|"
         r"come out|hear (?:back )?from us|hear back|contact you|reach out to you|there|"
         r"return (?:all |every |your )?(?:calls?|messages?|e-?mails?|texts?)|confirm (?:all |every |each |your )?(?:requests?|bookings?|messages?|orders?|appointments?)|(?:free )?(?:quotes?|estimates?|bids?)|(?:written|firm|fixed|exact) price)")
_VISIT = r"(?:service|appointments?|visits?|repairs?|response|replies|reply|answers?|calls?|call-?backs?|call-?outs?|quotes?|estimates?|emergenc\w+|help|care|install\w*|fix\w*|availability|booking|inspections?|plumb\w+|heating|cooling|hvac|tow\w*)"
# how fast somebody answers or comes. "Refunds within 5 business days" is about something else.
RESPONSE = re.compile(rf"\b{_BACK}\b[^.!?|]{{0,40}}?\b(?:within|in|under|inside|by|less than|no more than) (?:less than |under |about |just )?{_SOON}"
                      rf"|\b(?:within|in under|in less than|under) {_SOON}[^.!?|]{{0,30}}\b{_BACK}\b"
                      rf"|\b{_BACK}\b[^.!?|]{{0,30}}\b(?:the )?(?:same|next) (?:business )?(?:day|evening)\b|\b(?:reply|respond|answer|call back)\w* (?:right away|immediately|fast|quickly|in minutes)\b"
                      rf"|\b(?:same|next)[ -]day (?:[a-z-]+ (?:and |& )?)?{_VISIT}\b(?! (?:delivery|shipping))|\b(?:fixed|repaired|done|installed|finished|completed|we(?:'ll| will| can)? (?:come|visit))\b[^.!?|]{{0,20}}\bthe same day\b"
                      rf"|\b{_BACK}\b[^.!?|]{{0,40}}?\b{_SOON} or less\b"
                      # around the clock says how fast only when it is about answering or coming: a laundromat is open 24/7 too
                      r"|\b(?:emergenc\w+|service|answer\w*|calls?|text|on call|available|respon\w+|support|help|reach us|here for you|dispatch\w*)\b[^.!?|]{0,30}\b24 ?/ ?7\b"
                      r"|\b24 ?/ ?7\b[^.!?|]{0,40}\b(?:emergenc\w+|service|support|respon\w+|calls?|dispatch|repairs?|help|answer\w*|locksmiths?|plumb\w+|towing)\b"
                      r"|\b24[ -]hour (?:emergency|service|response|call-?outs?|support|plumb\w+|repairs?|towing|locksmiths?)\b|\banswer(?:s|ed) (?:live )?(?:24 hours|day (?:and|or) night)\b|\bemergency (?:service|repairs?|calls?|call-?outs?)[^.!?]{0,20}\b(?:day (?:and|or) night|any ?time|24 hours)\b"
                      r"|\b(?:fast|quick|rapid|prompt|(?:\d+|one|two)[ -](?:minute|hour)) (?:response|call-?backs?|repl(?:y|ies))\b|\bresponse time\b")
# "We do not offer same-day service": the "not" stands right before it, not in the sentence part before a comma
NOT_OFFERED = re.compile(r"(?:\bnot|n't|\bnever|\bcannot|\bno|\bno longer|\bwithout|\bunable to|\binstead of)(?: (?!only|just)[\w-]+){0,3} $")


def says_response(text):
    return any(not NOT_OFFERED.search(t[max(0, m.start() - 50):m.start()]) for t in (text.low, text._low_joined) for m in RESPONSE.finditer(t))


_WHO = r"(?:customers|clients|patients|guests|people|neighbou?rs|members|families|couples|brides|homeowners|home owners|parents|students|owners|others|folks|locals|riders|diners|buyers|sellers|tenants|residents|pet (?:owners|parents)|our fans)"
REVIEWS = re.compile(rf"\btestimonials?\b|\b(?:what|why|see what|hear what|read what) (?:our |my |the |some |other |local |happy |past |recent ){{0,3}}{_WHO} (?:are saying|have to say|have said|had to say|say|said|think|love)\b"
                     rf"|\b(?:our|my|happy) {_WHO} (?:say|love us|love me)\b|\b(?:hear(?: it)?|words|notes|letters|feedback|stories) from (?:our |some of our |my )?(?:happy )?{_WHO}\b"
                     r"|\b(?:customer|client|patient|guest|google|yelp|facebook|verified|happy|recent|great|5-star|five-star|5 star|five star|star|our|parent|member|\d[\d,]*\+?) reviews\b(?! (?:are (?:important|key|essential)|matter|of\b))"
                     r"|\b(?:rated|rating:?) (?:us )?[45](?:\.\d\b|[ -](?:stars?|out|by|on)\b| ?/ ?5)|\b[45]\.\d ?(?:stars?|out of (?:5|five)|/ ?5|\u2605|\u2b50)|\b(?:google|yelp|facebook|average|customer) rating:? ?[45]\b|\b[45]\.\d \(\d"
                     r"|\b(?:5|five) stars\b|\b5-star rat\w+|\bread (?:our |more |all )?reviews\b|[\u2605\u2b50]{3,}|\u2605 on google|\breview(?:ed)? us on\b"
                     r"|\b(?:kind words|client love|customer love|love notes|raving fans|word of mouth|success stories|(?:client|customer|patient|guest|member) stories|happy (?:customers|clients) say|praise for|customer feedback|client feedback)\b"
                     r"|\b(?:don'?t|do not) (?:just )?take (?:our|my) word\b")
_SOON_HERE = r"(?:(?:are |is |will be )?coming (?:very )?soon|check back|(?:still |now )?loading|to come\b|none yet|will appear here|under construction)"
REVIEW_HEAD = re.compile(r"\breviews\b(?! ?\(0\))")
# a shop's empty review tab: the word is there, the reviews are not
NO_REVIEWS = re.compile(rf"\b(?:(?:customer|client|patient|guest|google) )?(?:testimonials?|reviews|(?:are saying|say|think))\b[\s:.!?-]{{0,4}}{_SOON_HERE}|"
                        r"\b(?:no|0|zero) (?:customer |product )?reviews\b(?! needed)|\breviews? ?\(0\)|\bbe the first (?:one )?to (?:write a |leave a )?review|\bnot (?:yet )?(?:been )?reviewed\b|\bno ratings? yet\b")
REVIEW_WIDGET = re.compile(r"(trustindex|elfsight.{0,200}review|birdeye|podium|reviewsonmywebsite|sociablekit.{0,200}review|widget\.trustpilot|embedsocial|"
                           r"grade\.us|nicejob|gatherup|reviews\.io|yotpo|judge\.me|stamped\.io|shopperapproved|broadly)", re.I)
REVIEW_PLACE = re.compile(r"(?:yelp\.[a-z.]{2,7}/biz/|tripadvisor\.[a-z.]{2,7}/|trustpilot\.com/review/|angi\.com/companylist|houzz\.com/(?:pro|professionals)/|search\.google\.[a-z.]{2,7}/local/reviews|theknot\.com/marketplace/|weddingwire\.com/(?:biz|reviews)/|healthgrades\.com/)", re.I)


RATED_ON = re.compile(r"\b[45]\.\d (?:stars? |out of 5 |/ ?5 )?(?:on|at|from) (?:google|yelp|tripadvisor|facebook|trustpilot|booking\.com|airbnb|the ?knot|wedding ?wire|angi|houzz|healthgrades|zocdoc|avvo)\b")
QUOTE = re.compile(r"^\W{0,3}[\"\u201c\u201e\u00ab][^\"\u201d\u201c\u00bb]{12,600}[.!?,\u2026]?[\"\u201d\u201c\u00bb]")
OWN_QUOTE = re.compile(r"\b(?:motto|mission|verse|scripture|quote of|vision|values|believe|promise|slogan|psalm|gospel)\b")


def _quoted_people(soup):
    """A headline with a quoted sentence right under it ("From our couples: 'People still talk about the lamb.'")."""
    for h in soup.find_all(["h2", "h3", "h4"], limit=60):
        nxt = h.find_next(["p", "blockquote", "div", "li", "figure"])
        if nxt is None or in_unseen(h) or OWN_QUOTE.search(squash(fold(h.get_text(" ", strip=True)[:200])).lower()):
            continue
        said = nxt.get_text(" ", strip=True)[:700]
        if QUOTE.match(said) and not re.search(r"\d+:\d+", said):
            return True
    return False


# somebody signed it: "<blockquote>... <cite>Rita S.</cite>", '"Best tacos in town" - Chicago Tribune'
_SIGNED = r"(?:[A-Z][a-z]+ [A-Z]\.|[A-Z]\. ?[A-Z]\.|[Tt]he [A-Z]\w+ [Ff]amily|[A-Z][\w.' ]{2,40}, (?!Jr\b|Sr\b|Owner|Co-|Founder|President|CEO|Chef|Manager|Director|Pastor|Attorney|Dentist|Doctor|Partner|Head|Lead|Master)[A-Z][a-z]+|(?:[A-Z][\w']+ ){0,3}(?:Tribune|Times|Reporter|Magazine|News|Herald|Post|Journal|Gazette|Eater|Yelp|Google|Trip ?[Aa]dvisor|Facebook))"
SIGNED_QUOTE = re.compile(rf"\"[^\"\n]{{12,400}}\"[\s.,]{{0,3}}[-~|(]{{0,2}} ?{_SIGNED}")
SIGNED_END = re.compile(rf"(?:^|[-~.!?\"|)] ?){_SIGNED}\W*$")


def _signed_quote(soup, text):
    if SIGNED_QUOTE.search(text.flat):
        return True
    for q in soup.find_all("blockquote", limit=30):
        said = squash(fold(q.get_text(" ", strip=True)[:1500]))
        if len(said) > 25 and not in_unseen(q) and SIGNED_END.search(said) and not re.search(r"\d+:\d+", said):
            return True
    return False


def _empty_heads(soup):
    """[(words of a review headline, what is wrong under it)]: "drawn" when there is nothing there yet, or "Loading...", so a program may fill
    it in, and "none" for "coming soon" or "0 reviews"."""
    out = []
    for h in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"], limit=100):
        said = squash(fold(h.get_text(" ", strip=True)[:200])).lower()
        if not (REVIEWS.search(said) or REVIEW_HEAD.search(said)) or in_unseen(h):
            continue
        under, inside, more = "", {id(x) for x in h.descendants}, False
        for n, x in enumerate(h.next_elements):
            if n > 400:                              # far enough: what stands there we don't know
                more = True
                break
            name = getattr(x, "name", None)
            if id(x) in inside:
                continue
            if name in ("footer", "form", "nav") or (name and re.fullmatch("h[1-6]", name) and name <= h.name):
                break
            if name in ("img", "iframe", "a", "video", "picture"):              # a picture or a link may well be a review
                more = True
                break
            if name is None and type(x).__name__ == "NavigableString" and x.parent.name not in SILENT:
                under += " " + str(x)[:300]
                if len(under) > 160:
                    more = True
                    break
        under = squash(fold(under)).lower()
        if more:
            continue
        if not re.search(r"\w", under) or re.match(r"\W*(?:still |now )?loading\b", under):
            out.append((said, "drawn"))
        elif re.match(rf"\W*{_SOON_HERE}", under) or NO_REVIEWS.search(under):
            out.append((said, "none"))
    return out


def reviews_drawn(soup):
    """Is there a headline for reviews over an empty place, on a page with programs that may fill it?"""
    return soup.find("script", src=True) is not None and any(why == "drawn" for _h, why in _empty_heads(soup))


def says_reviews(soup, text):
    empty = _empty_heads(soup)
    none = bool(empty) or text.find(NO_REVIEWS)
    low = NO_REVIEWS.sub(" ", text.low) if none else text.low
    for said, _why in empty:
        low = low.replace(said, " ")
    if none:                                         # what is left of an empty review tab: "Customer reviews"
        low = re.sub(r"\b(?:customer|client|product|patient|guest) reviews\b", " ", low)
    if REVIEWS.search(low) or (not none and text.find(REVIEWS)) or schema_has(soup, "aggregateRating", "reviewRating"):
        return True
    if any(set(_type_names(it.get("@type"))) & {"Review", "AggregateRating"} for it in json_ld(soup)[0]):
        return True
    if any(REVIEW_WIDGET.search(str(s.get("src") or s.get("data-src") or "")[:500]) for s in soup.find_all(["script", "iframe", "div"], limit=5000)):
        return True
    if any(REVIEW_PLACE.search(a["href"][:500]) for a in soup.find_all("a", href=True)):
        return True
    if any(re.search(r"\b[45](?:\.\d)? ?(?:-| )?stars?\b(?! hotel)", str(i.get("alt") or "")[:200], re.I) for i in soup.find_all("img", alt=True)):
        return True
    if RATED_ON.search(low) or _quoted_people(soup) or _signed_quote(soup, text):
        return True
    for el in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "a", "button"]) if not none else ():
        t = squash(fold(el.get_text(" ", strip=True)[:200])).lower()
        if len(t) <= 60 and REVIEW_HEAD.search(t) and not re.search(r"\b(?:write|leave|peer|policy|case|book|performance|plan)\b", t):
            return True
    return False


ABOUT = re.compile(r"\babout (?:us|me|the (?:owners?|team|company|shop|chef|founders?|doctors?|artist|practice|firm|club|school|studio|author|photographer|designer|farm|family|attorneys?|agent))\b"
                   r"|\b(?:our|my) (?:story|team(?! of (?:\w+ )?(?:professionals|experts|specialists))|founders?|staff|crew|doctors|dentists|attorneys|lawyers|people|pastors?|ministers?|priests?|rabbi|imam|principal|faculty|coaches|teachers|instructors|stylists|leadership|family has|family)\b"
                   r"|\bmeet (?:the |our |your |my |dr\b|\w+,|\w+$|\w+ \w+$)|\bwho we are\b|\bwho i am\b|\b(?:founded|started|established|opened|run|owned|led) (?:(?:and|&) (?:run|operated|owned|led) )?by\b"
                   r"|\b(?:family|locally|woman|women|veteran|minority|black|latina?o?|independently|employee)[ -](?:owned|run|operated|led)\b|\bfamily (?:business|owned|bakery|farm|practice|company|firm)\b"
                   r"|\b(?<!home )(?<!home-)(?<!business )(?<!pet )(?<!property )(?<!car )(?<!dog )(?<!vehicle )(?<!building )(?<!truck )(?<!boat )(?<!cat )(?<!house )(?:owner|co-owner|founder|co-founder|proprietor)\b(?!s\b|'s| manual| financ| of (?:a|your|the))"
                   r"|\b(?:two|three|four|second|third|fourth|fifth|\d)[ -]generations?\b|\b(?:husband[ -]and[ -]wife|father[ -]and[ -](?:son|daughter)|mother[ -]and[ -](?:son|daughter)|(?:two|three) (?:brothers|sisters|friends))\b"
                   r"|\b(?:our (?:hosts?|innkeepers?|chefs?|pharmacists?|broker)|your (?:hosts|innkeepers?))\b|\bthe (?!whole|entire|human|royal|modern|average|new|product|rest|cat |dog )[a-z'-]{2,20} family (?:has|have|runs?|owns?|opened|started|is|are)\b|\bmy name is\b|\b(?:hi|hello|hey)[,!]? (?:there[,!]? )?(?:i'?m|i am|we'?re|we are|my name)\b|\bleadership team\b|\bqui[e\u00e9]nes somos\b|\b[u\u00fc]ber uns\b|\bqui sommes[- ]nous\b")
I_AM = re.compile(r"\bI(?:'m| am) (?:[A-Z][a-z]+|a |an |the )|\bDr\. [A-Z][a-z]+(?: [A-Z][a-z]+)? (?:is|has|grew|was|earned|graduated|founded|leads|and)\b"
                  r"|\b(?:[Aa]ttorney|[Cc]hef|[Oo]wner|[Mm]aster [Pp]lumber|[Mm]aster [Ee]lectrician|[Bb]roker|[Pp]harmacists?|[Pp]astor|[Cc]oach|[Dd]irector|[Pp]rincipal) [A-Z][a-z]+ [A-Z][a-z]+\b"
                  r"|\b[A-Z][a-z]+(?: [A-Z][a-z]+)?(?: and [A-Z][a-z]+(?: [A-Z][a-z]+)?)? (?:started|founded|opened|bought|took over) (?:the|this|our|with|it|a) ")


def says_about(soup, text):
    """Does the site say who is behind it? "Since 1998" says when, not who."""
    if text.find(ABOUT) or I_AM.search(text.flat):
        return True
    for a in soup.find_all("a", href=True):
        label = squash(fold(a.get_text(" ", strip=True)[:120])).lower()
        if re.match(r"^(?:about|our story|the team|team|our team|meet|who we are|leadership|staff|faculty|coaches|(?:our|your) (?:hosts?|innkeepers?)|attorneys?|dr\b)", label) and len(label) <= 40:
            return True
    return schema_has(soup, "founder")


LICENSE = re.compile(r"\blicen[sc]ed\b(?! (?:driver|under|merch\w*|product|nfl|nba|mlb|nhl|by|from|to|realtors|content|music|image|character|apparel|and unlicensed))|\b(?:fully |properly )?insured\b(?! (?:parcel|shipping|mail|deliver|post|driver|patients?))|\bbonded\b(?! (?:leather|warehouse))"
                     r"|\blicen[sc]es?(?: (?:no|nos|number|numbers|num|nr|id)\b\.?)? ?[:#] ?#? ?(?=[\w.-]*\d)[\w.-]{3,}|\blicen[sc]e (?:no\b\.?|number|#)? ?(?=[\w.-]*\d{3})[\w.-]{4,}|\blic\b\.? ?(?:no\b\.?|#|:)? ?#? ?(?=[\w.-]*\d{3})[\w.-]{4,}"
                     r"|\b(?:hold|holds|have|has|carry|carries) (?:an? |all |the |our |full ){0,2}(?:\w+ ){0,3}licen[sc]es?\b|\bproof of insurance\b|\bcertificates? of insurance\b|\bliability (?:insurance|coverage)\b|\bcarry (?:\w+ ){0,4}(?:insurance\b|liability\b|workers'? comp)"
                     r"|\b(?:roc|ccb|cslb|dpor|lara|cbc|cfc|cgc|ccc|ec|er|cac)[ .:#-]{0,3}(?:lic(?:ense)?\.?)?[ .:#-]{0,3}\d{4,}\b|\bmaster (?:plumber|electrician)\b[^.]{0,20}\d{3,}|\bstate[ -](?:certified|licen[sc]ed|registered)\b"
                     r"|\bgas safe (?:registered|engineers?)\b|\b(?:niceic|napit|corgi)\b|\bregistered (?:electrician|plumber|gas ?fitter)s?\b|\bepa[ -]certified\b")
NEGATED = re.compile(r"\b(?:(?<!if you're )(?<!if you are )(?<!if it's )(?<!if it is )not|never|isn'?t|aren'?t|no longer|neither|nor|without|don'?t|cannot|can'?t|no(?!-)|voids?)\b[^.!?;]{0,40}$")
# advice to the reader or a question ("Is your roofer insured?") says nothing about this business
ADVICE = re.compile(r"\b(?:must|need to (?:be|have)|is your|are your|if your|bring your|show your|send your|does your|make sure|ask (?:if|for|whether|to see)|hir(?:e|ing) an?|choos(?:e|ing) an?|find an?|look(?:ing)? for|only use|check that|they(?:'re| are))\b[^.!?;]{0,40}$")

def _stated(rx, text):
    """Does the page say it, somewhere where it isn't denied or advice to the reader?"""
    for t in (text.low, text._low_joined):
        for m in rx.finditer(t):
            before = t[max(0, m.start() - 60):m.start()]
            if not NEGATED.search(before) and not ADVICE.search(before):
                return True
    return False


def says_license(text):
    """Does the page mention a license or insurance of the business? "We are not licensed in Wisconsin yet" is no yes, and no
    fault either: a sentence that says no can be about one job, one state or one kind of work."""
    return _stated(LICENSE, text)


GUARANTEE = re.compile(r"\bguarantee[ds]?\b(?! (?:issue|low prices|delivery))|\bwarrant(?:y|ies|ied|eed)\b(?! (?:registration|claims?|void|compan|provider|plans?))|\bmoney[ -]back\b|\bsatisfaction (?:is )?(?:guaranteed|promise|assured)\b|\bwe stand behind\b"
                       r"|\b(?:we|we'll|we will) make it right\b|\b100% satisfaction\b|\bor (?:it'?s free|you don'?t pay)\b|\bmake (?:it|things) right\b|\b(?:replaced?|redo|re-do|repaired?|fix(?:ed)?)\b[^.!?;|]{0,30}\b(?:for free|free of charge|at no (?:extra )?(?:cost|charge)|on us|no charge)\b|\bour (?:promise|pledge)\b|\bhappiness guarantee\b"
                       r"|\bwe(?:'ll| will)? (?:come|clean|paint|wash|treat|cut|trim|do|spray|mow|service)\b[^.!?;|]{0,30}\b(?:again|back|until|over)\b[^.!?;|]{0,20}\b(?:free|no charge)\b(?! (?:refills?|drinks?|coffee|seconds))"
                       r"|\bnot (?:completely |100% |fully )?(?:happy|satisfied)\b[.,?!]? (?:then )?you (?:don'?t pay|pay nothing)\b|\b(?:workmanship|labor) (?:coverage|warranty)\b")


def says_guarantee(text):
    return _stated(GUARANTEE, text)


SOCIAL = {"facebook.com": "facebook.com", "fb.com": "facebook.com", "fb.me": "facebook.com", "instagram.com": "instagram.com",
          "linkedin.com": "linkedin.com", "youtube.com": "youtube.com", "youtu.be": "youtube.com", "twitter.com": "twitter.com",
          "x.com": "x.com", "tiktok.com": "tiktok.com", "yelp.com": "yelp.com", "pinterest.com": "pinterest.com",
          "nextdoor.com": "nextdoor.com", "bsky.app": "bsky.app", "snapchat.com": "snapchat.com", "threads.net": "threads.net", "threads.com": "threads.net"}
# the first part of the address: whole names only, or "homegrownstems" would be Facebook's "home" page
NOT_PROFILE = {"", "share", "sharer", "sharer.php", "share.php", "sharearticle", "intent", "dialog", "plugins", "embed", "watch", "home", "home.php", "login", "login.php", "signup", "cws", "hashtag", "search",
               "policies", "policy", "privacy", "help", "legal", "about", "terms", "explore", "tr", "shareArticle".lower(), "messages", "settings", "i"}


# pages of website builders, and names nobody chose: what a template links to until the owner changes it
TEMPLATE_PAGES = {"wix", "wixcom", "wixstudio", "squarespace", "godaddy", "weebly", "wordpress", "wordpresscom", "wordpressdotcom", "shopify", "webflow", "duda", "elementor", "elemntor", "elegantthemes",
                  "jimdo", "strikingly", "site123", "zyro", "hostinger", "bigcommerce", "ionos", "networksolutions", "vistaprint", "carrd", "framer", "envato", "themeforest",
                  "yourpage", "yourname", "yourbusiness", "yourbusinessname", "yourcompany", "yourusername", "yourprofile", "youraccount", "username", "example", "facebook", "instagram", "twitter", "linkedin", "youtube"}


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
    for a in links(soup):
        net = social_net(a["href"].strip())
        if not net:
            continue
        parts = (urlparse(a["href"].strip()).path or "").lower().strip("/").split("/")
        who = parts[1] if parts[0] in ("company", "in", "user", "c", "channel", "pages", "pg", "school", "showcase") and len(parts) > 1 else parts[0]
        if parts[0] in NOT_PROFILE or (parts[:2] == ["pin", "create"]) or re.sub(r"[^a-z0-9]", "", who) in TEMPLATE_PAGES:
            continue
        out.setdefault(net, a["href"].strip()[:300])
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
    """[(address, width or None, density or None)] of a srcset attribute, read the way a browser does."""
    v, out, i = str(value or "")[:30_000], [], 0
    while i < len(v) and len(out) < 100:
        while i < len(v) and (v[i].isspace() or v[i] == ","):
            i += 1
        j = i
        while j < len(v) and not v[j].isspace():
            j += 1
        url, i = v[i:j], j
        n = kind = None
        if url.endswith(","):
            url = url.rstrip(",")
        else:
            k = v.find(",", i)
            size = v[i:k if k >= 0 else len(v)].strip()[:20]
            i = k + 1 if k >= 0 else len(v)
            m = re.match(r"([\d.]{1,10})([wx])\b", size)
            if m:
                try:
                    n, kind = float(m.group(1)), m.group(2)
                except ValueError:
                    pass
        if url:
            out.append((url, n if kind == "w" else None, n if kind == "x" else None))
    return [c for c in out if not c[0].startswith("data:")]


def _pick(cands):
    """The copy a typical phone or laptop would download, not the biggest one on offer."""
    ws = sorted((c for c in cands if c[1]), key=lambda c: c[1])
    if ws:
        return next((c[0] for c in ws if c[1] >= 1200), ws[-1][0])
    xs = sorted((c for c in cands if (c[2] or 1) <= 2), key=lambda c: c[2] or 1)
    return xs[-1][0] if xs else (cands[0][0] if cands else None)


LAZY_ATTRS = ("data-src", "data-lazy-src", "data-srclazy", "data-original", "data-lazy", "data-srcset", "data-lazy-srcset", "data-srcsetlazy", "data-bg")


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


def _style_link(l):
    """Is this <link> a design file the page downloads? Also when it is loaded without holding up the page
    (rel=preload as=style, switched on once it has arrived)."""
    rel = [str(x).lower() for x in (l.get("rel") or [])]
    if "alternate" in rel or l.has_attr("disabled"):
        return False
    if "stylesheet" in rel:
        return _screen(l.get("media")) or "media" in str(l.get("onload") or "")
    return "preload" in rel and str(l.get("as") or "").lower() == "style" and "stylesheet" in str(l.get("onload") or "")


JS_TYPE = re.compile(r"^(?:|module|(?:text|application)/(?:x-)?(?:java|ecma)script.*)$", re.I)


def page_files(soup):
    """Files the page downloads: [(kind, address, lazy)], kind "img", "video", "script" or "style". The ones that
    matter most come first: what loads right away (pictures, then code), then what waits for scrolling."""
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
        if str(s["src"]).strip() and JS_TYPE.match(str(s.get("type") or "").strip()) and not s.has_attr("nomodule"):
            rest.append(("script", s["src"].strip(), False))
    for l in soup.find_all("link", href=True):
        if l.find_parent("noscript") is None and _style_link(l):
            rest.append(("style", l["href"].strip(), False))
    return first + rest + late


def _screen(media):
    m = str(media or "").strip().lower()
    return not m or m == "all" or "screen" in m or m.startswith("(")


def blockers(soup):
    """(scripts, style files) in the page's head that must arrive before anything can show."""
    head = soup.head or soup
    js = [s["src"] for s in head.find_all("script", src=True) if not s.has_attr("async") and not s.has_attr("defer")
          and not s.has_attr("nomodule") and str(s.get("type") or "").strip().lower() in ("", "text/javascript", "application/javascript", "application/x-javascript")
          and s.find_parent("noscript") is None]
    css = [l["href"] for l in head.find_all("link", href=True)
           if "stylesheet" in [str(x).lower() for x in (l.get("rel") or [])]
           and str(l.get("media") or "all").strip().lower() in ("all", "screen", "") and not l.has_attr("disabled")
           and "alternate" not in [str(x).lower() for x in (l.get("rel") or [])] and l.find_parent("noscript") is None]
    return js, css


# ---------------------------------------------------------------- what kind of business is this?

KINDS = {
    "home": "home or trade service", "restaurant": "food business", "shop": "shop", "salon": "salon or spa",
    "health": "health practice", "professional": "professional service", "church": "church", "school": "school", "other": "local business",
}
KIND_WORDS = {
    "home": r"plumb(?:er|ers|ing)|roof(?:er|ers|ing|s)?|hvac|heating|furnace|air conditioning|electricians?|electrical|landscap(?:e|er|ers|ing)|lawn care|"
            r"mowing|remodel(?:ing|er|ers)|handyman|(?:general )?contractors?|gutters?|siding|(?:house |interior |exterior )paint(?:er|ers|ing)|painting contractors?|house painters?|"
            r"pest control|exterminators?|garage doors?|drywall|concrete|paving|masonry|fence (?:install\w*|compan\w*|repairs?|contractors?|builders?)|fencing (?:contractors?|compan\w*|install\w*|services?)|privacy fences?|"
            r"tree (?:service|removal|trimming)|(?:house|home|carpet|window|maid|office) cleaning|"
            r"maids?|junk removal|movers|moving company|locksmiths?|pool service|appliance repair|pressure washing|power washing|foundation repair|septic|"
            r"chimney|insulation|snow removal|water damage|restoration services?|drains?|water heaters?|kitchen (?:and|&) bath|flooring installation|deck builders?|solar installation|boilers?|damp proofing",
    "restaurant": r"restaurants?|menus?|dine[- ]in|dining|cuisine|pizza|pizzeria|bistro|grill|caf[e\u00e9]|coffee|espresso|baker(?:y|ies)|bakers?|bread|breads|pastr(?:y|ies)|"
                  r"cupcakes?|brewery|brewing|taproom|taqueria|tacos?|sushi|ramen|bbq|barbecue|diner|catering|takeout|take-out|appetizers?|entrees?|brunch|chef|food truck|sandwich(?:es)?|deli|ice cream|donuts?|burgers?",
    "shop": r"shop|shops|stores?|boutique|add to (?:cart|bag|basket)|checkout|gifts?|apparel|clothing|jewell?ery|jewell?ers?|books|bookstore|bookshop|florists?|flowers|bouquets?|furniture|toys|"
            r"pet supplies|in stock|free shipping|new arrivals|hardware store|antiques?|vintage|thrift|records|bikes?|retail|returns policy|garden cent(?:er|re)",
    "salon": r"salons?|hair|haircuts?|barbers?|barbershop|nails?|manicures?|pedicures?|spa|lash(?:es)?|brows?|waxing|beauty|stylists?|facials?|tattoos?|massages?|blowouts?|balayage|microblading",
    "health": r"dentists?|dental|dentistry|orthodont\w+|doctors?|physicians?|clinic|chiropract\w+|physical therap\w+|optometr\w+|eye (?:care|exams?)|pediatric\w*|"
              r"medical|therapists?|psycholog\w+|counsel(?:ing|ors?)|veterinar\w+|vet|pharmac(?:y|ies)|patients?|dermatolog\w+|podiatr\w+|acupuncture|urgent care|implants",
    "professional": r"attorneys?|lawyers?|probate|wills|divorces?|personal injury|immigration law|law (?:firm|offices?|group)|legal|accountants?|accounting|cpas?|tax(?:es)?|bookkeep(?:er|ers|ing)|insurance (?:agency|agent|agents|broker)|real estate|"
                    r"realtors?|realty|brokerage|financial (?:advis\w+|planning)|consult(?:ing|ants?)|architects?|architecture|engineering|marketing agency|web design|notary|photograph(?:y|er|ers)|payroll|estate planning",
    "church": r"church|parish|chapel|cathedral|synagogue|mosque|temple|ministry|ministries|worship|sermons?|mass times|pastor|congregation|bible study",
    "school": r"academy|high school|elementary school|middle school|private school|charter school|montessori school|admissions|tuition|faculty|college[- ]prep|student handbook|school year",
    "other": r"auto repair|auto body|mechanics?|body shop|oil changes?|brakes|tires?|auto glass|windshields?|car wash|towing|gym|fitness|yoga|pilates|personal training|martial arts|dance studio|hotel|motel|inn|bed and breakfast|"
             r"daycare|preschool|child care|driving school|tutoring|nonprofit|museum|theater|theatre|bowling|self storage|dog grooming|pet grooming|boarding|kennels?|funeral home|parking|fencing club",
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
             "sportsactivitylocation lodgingbusiness hotel motel bedandbreakfast hostel resort campground childcare preschool "
             "drycleaningorlaundry selfstorage entertainmentbusiness museum library animalshelter recyclingcenter tireshop",
}
KIND_TYPES["church"] = "church catholicchurch placeofworship buddhisttemple hindutemple mosque synagogue"
KIND_TYPES["school"] = "school highschool middleschool elementaryschool collegeoruniversity educationalorganization"
KIND_TYPES["other"] += " sportsclub golfcourse bowlingalley skiresort tenniscomplex stadiumorarena publicswimmingpool artgallery amusementpark casino movietheater nightclub comedyclub " \
                       "eventvenue petgroomer organizationngo ngo touristinformationcenter parkingfacility"
KIND_TYPES["home"] += " housekeepingservice"
KIND_TYPES["restaurant"] += " cateringbusiness"
KIND_TYPES["shop"] += " shoppingcenter movierentalstore"
KIND_TYPES["salon"] += " medicalspa"
KIND_TYPES["health"] += " publichealth medicaltherapy"
KIND_TYPES["professional"] += " bankorcreditunion"
# what the words of a name add up to. A name ends in its trade: "Church Street Barbers" cut hair, "The Law Firm Cafe" pours coffee, and
# "Village Hardware Store" is a shop, whatever its shelves hold. Where two of these fit the same words, the first one counts.
KIND_HEADS = [(k, re.compile(rf"\b(?:{v})\b")) for k, v in (
    ("other", r"(?:dog|pet|cat) (?:grooming(?: salon| shop)?|groomers?|boarding|daycare|day care|training|walking)|kennels?|dance (?:studio|school|academy)|yoga(?: studio)?|fencing (?:club|academy|lessons|classes|school)|"
              r"(?:driving|swim|music|cooking|language|flight|dance|karate|martial arts|riding) (?:school|academy|lessons)|(?:sports?|tennis|golf|country|soccer|rowing|boat|yacht|climbing|boxing|fitness|health) club|"
              r"gym|museum|self[- ]storage|funeral homes?|auto (?:body|repair|glass)|car repair|body shop|tires?(?: shop)?|repair shop|car wash|towing|bowling|daycare|day care|preschool|child ?care|nursery school|parking (?:garage|deck)|"
              r"hotel|motel|inn|bed (?:and|&) breakfast|theat(?:er|re)|laundromat|laundry"),
    ("church", r"church|parish|chapel|cathedral|synagogue|mosque|masjid|temple|ministries|tabernacle"),
    ("school", r"high school|elementary school|middle school|private school|charter school|montessori(?: school)?|academy|school"),
    ("salon", r"(?:barber|nail|hair|beauty|tattoo) (?:shop|salon|studio|bar|parlou?r)|barbershop|barber'?s?|barbers|day spa|spa|salon|nails|massage(?: therapy)?"),
    ("professional", r"attorneys?(?: at law)?|lawyers?|law(?: (?:firm|offices?|group))?|cpas?|accountants?|accounting|bookkeepers?|bookkeeping|insurance(?: (?:agency|agent|broker))?|realtors?|realty|real estate|photographers?|photography|architects?|consulting"),
    ("restaurant", r"(?:coffee|sandwich|pizza|ice cream|donut|doughnut|bagel|pastry|cake|tea|juice|smoothie) (?:shop|house|bar|truck)|restaurant|bistro|pizzeria|pizza|taqueria|bakery|brewery|brewing(?: co\w*)?|diner|food truck|steakhouse|"
                   r"caf[e\u00e9]|coffee|grill|tavern|pub|deli|eatery|catering|sushi|bbq|creamery"),
    ("health", r"dentists?|dentistry|dental(?: (?:clinic|office|practice|care|group))?|chiropract\w+|veterinar\w+|physical therap\w+|optometrists?|medical (?:clinic|center)|clinic|pharmacy|orthodontics|orthodontists?|pediatrics|acupuncture"),
    ("home", r"plumb(?:ing|ers?)|roof(?:ing|ers?|s)|hvac|heating|cooling|air conditioning|electric(?:al|ians?)?|landscap(?:ing|ers?)|lawn care|paint(?:ing|ers?)|remodel(?:ing|ers?)|contractors?|construction|builders|handyman|"
             r"clean(?:ing|ers)(?: services?)?|maids?|movers|moving(?: company)?|locksmiths?|pest control|garage doors?|gutters?|siding|masonry|concrete|paving|fence|fencing|tree service|repair pros?|appliance repair|chimney(?: sweeps?)?|"
             r"flooring|drywall|insulation|restoration|junk removal|pressure washing|pool service|septic|drains?"),
    ("shop", r"(?:hardware|paint|lighting|flooring|furniture|book|grocery|liquor|toy|pet|shoe|clothing|bike|fence|deck|plumbing supply|garden|thrift|antique|gift|flower|candle|home goods|tea|wine|record|music|comic) (?:& \w+ )?(?:store|shop|market|outlet)|"
             r"\w+ store|garden cent(?:er|re)|boutique|florists?|flowers|bookstore|bookshop|books|\w+ supply(?: store)?|\w+ shop|jewel(?:ers?|ry)|antiques|furniture|hardware"),
)]
# a trade has to show in its own words too: a name alone ("Falls Church", "Academy") proves nothing
KIND_PROOF = {
    "church": r"worship|sermons?|mass|masses|pastors?|reverend|ministr(?:y|ies)|congregations?|prayers?|bible|scripture|jesus|christ|god|faith|gospel|holy|communion|imam|rabbi|shabbat|torah|khutbah|quran|diocese|sunday school|"
              r"lutheran|methodist|catholic|presbyterian|episcopal|baptist|orthodox|evangelical|parishioners?",
    "school": r"students?|pupils?|tuition|admissions?|enroll\w*|faculty|curriculum|classrooms?|principal|kindergarten|grades? (?:\d|k)|teachers?|k-?(?:8|12)",
    "other": r"rooms|guests|check-?in|nights?|tickets?|plays|exhibits?|members?|memberships?|classes|lessons|trainers?|washers|dryers|machines|wheels|alignment|dogs?|cats?|children|kids|families|services?|repairs?|units|ages? \d|lunch",
}
KIND_PROOF = {k: re.compile(rf"\b(?:{v})\b") for k, v in KIND_PROOF.items()}
# streets and towns that borrow the word: "Church Street", "Chapel Hill", "Falls Church"
BORROWED = re.compile(r"\bfalls church\b|\b(?:church|chapel|temple|abbey|parish|cathedral|academy|college|university|school|seminary|hotel|museum|theat(?:er|re)|court|market|mill|park|garden|hospital|bank|depot|station|barber|baker|cook|law) "
                      r"(?:street|st|road|rd|avenue|ave|lane|ln|hills?|drive|dr|boulevard|blvd|way|square|sq|row|point|creek|grove|heights|village|town|city|terrace|corner|crossing|district|county|island|valley|river|springs|parkway|pkwy|station)\b(?! church| chapel| school)")
_CUT = re.compile(r"\s[|\u2013\u2014-]+\s|[|:,;\u00b7\u2022!?]|\s(?:in|on|at|near|serving|for|from|since|by|to|with|of the)\s")


def _trades_named(line):
    """[(kind, word)]: the trade each part of a title or headline ends in."""
    out = []
    for part in _CUT.split(line):
        found = [(m.end(), m.start() - m.end(), i, k, m.group(0)) for i, (k, rx) in enumerate(KIND_HEADS) for m in rx.finditer(part)]
        if found:
            _e, _w, _i, kind, word = max(found, key=lambda x: (x[0], -x[1], -x[2]))
            out.append((kind, word))
    return out


TYPE_TO_KIND = {t: k for k, v in KIND_TYPES.items() for t in v.split()}


def business_kind(soup, text, types):
    """{"id": one of KINDS or "unknown", "from": the evidence}. Only what the page itself says is used:
    its business data first, then the words of its title, headings and text. A trade needs two separate signs, and a close
    call is "unknown": then nothing in the report speaks of a trade."""
    for t in types:
        for part in re.split(r"[/:]", t):
            k = TYPE_TO_KIND.get(part.strip().lower())
            if k:
                return {"id": k, "from": f"the business type in the page's data ({part.strip()})"}

    def plain(x):
        return BORROWED.sub(" ", fold(x).lower())
    md = meta(soup, "description")
    title, h1 = plain(page_title(soup)[:300]), [plain(h.get_text(" ", strip=True)[:200]) for h in soup.find_all("h1", limit=3)]
    places = [(5, title), (4, " | ".join(h1)), (2, plain(str((md.get("content") if md else "") or "")[:2000])),
              (2, plain(" | ".join(h.get_text(" ", strip=True)[:200] for h in soup.find_all(["h2", "h3"])[:30]))), (1, plain(text.flat[:20_000]))]
    score, words = dict.fromkeys(KINDS, 0), {k: [] for k in KINDS}
    for weight, said in places:
        for k, rx in KIND_RX.items():
            hits = list(dict.fromkeys(m.group(0) for m in rx.finditer(said)))
            score[k] += weight * min(len(hits), 3)
            words[k] += [h for h in hits if h not in words[k]]
    everything = " | ".join(p[1] for p in places)

    def proven(kind, name):
        """Is there a second sign, apart from the word in the name?"""
        if kind in KIND_PROOF:
            return any(m.group(0) not in name for m in KIND_PROOF[kind].finditer(everything)) or \
                (kind == "other" and any(w not in name for w in words[kind]))
        return any(w not in name and name not in w for w in words[kind])
    all_named = [(k, w) for line in [title] + h1[:2] for k, w in _trades_named(line)]
    named = [(k, w) for k, w in all_named if proven(k, w)]
    if named:
        kind, word = max(named, key=lambda x: score[x[0]])                   # max keeps the first of equals: the title's
        if score[kind] >= 0.4 * max(score.values()):
            return {"id": kind, "from": f"the words in the title or headline ({word})"}
    order = sorted(score, key=score.get, reverse=True)
    best, second = order[0], order[1]
    if score[best] >= 5 and score[best] >= 1.6 * score[second] and (len(words[best]) > 1 or best not in KIND_PROOF) and \
            (best not in ("church", "school") or proven(best, words[best][0])) and \
            (not all_named or any(k == best for k, _w in all_named)):          # never against what the name says
        return {"id": best, "from": "the words on the page (" + ", ".join(words[best][:3]) + ")"}
    return {"id": "unknown", "from": ""}
