"""f1_trust.py - accessibility and security/email-trust checks (rows 7.x and 8.x).

Called from f1_measure.measure() with the homepage response it already fetched,
so the accessibility rows and the security-header rows cost no extra request.

7.1 image alt text          7.2 form field labels      7.3 heading order
7.4 page language           7.5 text contrast (only where both colours are set
                                inline on the same element; otherwise not measured)
8.1 HSTS header             8.2 other security headers 8.3 certificate expiry (full run)
8.4 exposed /.env and /.git/HEAD (full run; one HEAD each, the files are never downloaded)
8.5 SPF   8.6 DMARC   8.7 DKIM (full run; common selector names only, never a fail)

Every value comes from this run. Anything that could not be looked at is
recorded as not measured with the reason, never as a failure.
"""
import ipaddress
import re
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import dnstxt

# name -> (status, [txt, ...]); tests replace it
TXT_LOOKUP = dnstxt.query_txt

FIELD_SKIP_TYPES = {"hidden", "submit", "button", "reset", "image"}
DKIM_SELECTORS = ("google", "default", "selector1", "selector2", "k1", "s1", "dkim", "mail")
EXPOSED_PATHS = ("/.env", "/.git/HEAD")
OTHER_HEADERS = ("content-security-policy", "x-content-type-options", "x-frame-options", "referrer-policy")
# how long the DNS part may take in total, so a slow resolver can't eat the run's time
DNS_BUDGET_S = 8.0


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- accessibility

def _has_text(v):
    return bool(v and str(v).strip())


HIDDEN_STYLE = re.compile(r"(display\s*:\s*none|visibility\s*:\s*hidden|(?:left|top)\s*:\s*-\d{4,}px)", re.I)


def _off(t):
    return t.name == "noscript" or "hidden" in t.attrs or str(t.attrs.get("aria-hidden", "")).lower() == "true" \
        or ("style" in t.attrs and bool(HIDDEN_STYLE.search(str(t.attrs["style"]))))


def _hidden(tag):
    """Not shown to anyone, or hidden from screen readers: tracking pixels, noscript fallbacks, honeypots."""
    while tag is not None and tag.name is not None:
        if tag.attrs and _off(tag) or tag.name == "noscript":
            return True
        tag = tag.parent
    return False


def _tiny(img):
    return str(img.get("width", "")).strip() in ("0", "1") or str(img.get("height", "")).strip() in ("0", "1")


def alt_text(soup):
    imgs = [i for i in soup.find_all("img")
            if not _hidden(i) and not _tiny(i)
            and str(i.get("role", "")).lower() not in ("presentation", "none")]
    missing = [i.get("src", "")[:100] for i in imgs
               if i.get("alt") is None and not _has_text(i.get("aria-label")) and not _has_text(i.get("aria-labelledby"))
               and not _has_text(i.get("title"))]
    return {"n_images": len(imgs), "missing_alt": len(missing), "examples": missing[:3]}


def field_labels(soup):
    label_for = {l.get("for") for l in soup.find_all("label") if l.get("for")}
    fields, unlabeled, gray = 0, [], 0
    for f in soup.find_all(["input", "select", "textarea"]):
        if f.name == "input" and (f.get("type") or "text").lower() in FIELD_SKIP_TYPES:
            continue
        if _hidden(f) or str(f.get("tabindex", "")).strip() == "-1" or "recaptcha" in str(f.get("name", "")).lower():
            continue                          # spam traps and captcha boxes nobody is meant to fill in
        fields += 1
        ok = ((f.get("id") and f.get("id") in label_for)
              or f.find_parent("label") is not None
              or _has_text(f.get("aria-label"))
              or _has_text(f.get("aria-labelledby"))
              or _has_text(f.get("title")))
        if not ok:
            unlabeled.append(f.get("name") or f.get("id") or f.get("placeholder") or f.name)
            gray += _has_text(f.get("placeholder"))      # text inside the box: some screen readers read it, and it goes away
    return {"n_fields": fields, "unlabeled": len(unlabeled), "placeholder": gray, "examples": [str(x)[:40] for x in unlabeled[:3]]}


def heading_order(soup):
    # a page may give a headline another level than its tag has (aria-level): software goes by that one
    said = [(h, str(h.get("aria-level") or "").strip()) for h in soup.find_all(re.compile(r"^h[1-6]$"))]
    levels = [int(a) if re.fullmatch(r"[1-6]", a, re.A) else int(h.name[1]) for h, a in said]
    skips = []
    for a, b in zip(levels, levels[1:]):
        if b > a + 1:
            skips.append(f"h{a} to h{b}")
    return {"n_headings": len(levels), "first": (f"h{levels[0]}" if levels else None), "skips": skips[:5],
            "n_skips": len(skips)}


LANG_RE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*$")


def page_lang(soup):
    html = soup.find("html")
    lang = (html.get("lang") or html.get("xml:lang") or "").strip() if html else ""
    return {"lang": lang[:20], "valid": bool(LANG_RE.match(lang))}


# --- contrast (WCAG 2 relative luminance), only for inline colour pairs

NAMED = {"black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0), "green": (0, 128, 0),
         "blue": (0, 0, 255), "yellow": (255, 255, 0), "gray": (128, 128, 128), "grey": (128, 128, 128),
         "silver": (192, 192, 192), "navy": (0, 0, 128), "orange": (255, 165, 0), "purple": (128, 0, 128),
         "maroon": (128, 0, 0), "teal": (0, 128, 128), "olive": (128, 128, 0), "lime": (0, 255, 0),
         "aqua": (0, 255, 255), "cyan": (0, 255, 255), "fuchsia": (255, 0, 255), "magenta": (255, 0, 255)}


def parse_color(v):
    """(r, g, b) for an opaque colour, else None (transparent, variables, gradients...)."""
    v = (v or "").strip().lower().replace("!important", "").strip()
    if v in NAMED:
        return NAMED[v]
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", v)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*(?:,\s*([\d.]+)\s*)?\)", v)
    if m:
        if m.group(4) is not None and float(m.group(4)) < 1:
            return None                      # see-through: depends on what's behind it
        rgb = tuple(int(m.group(i)) for i in (1, 2, 3))
        return rgb if all(0 <= x <= 255 for x in rgb) else None
    return None


def _lum(rgb):
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _style(tag):
    out = {}
    for part in (tag.get("style") or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _large(tag, st):
    """WCAG large text (3:1 is enough): at least 24px, or 18.66px bold. Default h1-h3 sizes qualify."""
    m = re.fullmatch(r"([\d.]+)\s*(px|pt|em|rem)", (st.get("font-size") or "").strip().lower())
    if m:
        px = float(m.group(1)) * {"px": 1, "pt": 4 / 3, "em": 16, "rem": 16}[m.group(2)]
        bold = (st.get("font-weight") or "").strip().lower() in ("bold", "bolder", "600", "700", "800", "900") \
            or tag.name in ("b", "strong", "h1", "h2", "h3", "h4", "h5", "h6")
        return px >= 24 or (bold and px >= 18.66)
    return tag.name in ("h1", "h2", "h3")


def contrast(soup):
    pairs = []
    for tag in soup.find_all(style=True):
        if _hidden(tag):
            continue
        st = _style(tag)
        fg = parse_color(st.get("color"))
        bg = parse_color(st.get("background-color") or st.get("background") or "")   # images, gradients: None
        # only words that sit directly in this element are sure to be shown in its colours
        if fg is None or bg is None or not any(str(s).strip() for s in tag.find_all(string=True, recursive=False)):
            continue
        ratio = round(contrast_ratio(fg, bg), 2)
        need = 3.0 if _large(tag, st) else 4.5
        pairs.append({"text": tag.get_text(" ", strip=True)[:40], "ratio": ratio, "needs": need})
    low = [p for p in pairs if p["ratio"] < p["needs"]]
    return {"n_pairs": len(pairs), "below_3": sum(1 for p in pairs if p["ratio"] < 3),
            "below_4_5": len(low), "examples": sorted(low, key=lambda p: p["ratio"])[:3]}


# ---------------------------------------------------------------- security

def header_map(resp):
    try:
        return {k.lower(): str(v) for k, v in resp.headers.items()}
    except Exception:
        return {}


def hsts(resp, final):
    h = header_map(resp)
    v = h.get("strict-transport-security", "")
    m = re.search(r"max-age\s*=\s*\"?(\d+)", v, re.I)
    return {"https": final.startswith("https://"), "present": bool(v), "max_age": int(m.group(1)) if m else None}


def other_headers(resp, soup=None):
    h = header_map(resp)
    for m in (soup.find_all("meta") if soup is not None else []):          # two of them also work from inside the page
        if str(m.get("http-equiv", "")).lower() == "content-security-policy" and _has_text(m.get("content")):
            h.setdefault("content-security-policy", re.sub(r"frame-ancestors[^;]*", "", str(m["content"]), flags=re.I) or "x")
        if str(m.get("name", "")).lower() == "referrer" and _has_text(m.get("content")):
            h.setdefault("referrer-policy", str(m["content"]))
    present = [k for k in OTHER_HEADERS if h.get(k, "").strip()]
    csp = h.get("content-security-policy", "")
    if "x-frame-options" not in present and re.search(r"frame-ancestors", csp, re.I):
        present.append("x-frame-options")           # CSP frame-ancestors does the same job
    present = [k for k in OTHER_HEADERS if k in present]
    return {"present": present, "missing": [k for k in OTHER_HEADERS if k not in present]}


def cert_expiry(cert):
    if not cert or not cert.get("valid") or not cert.get("expires"):
        return None
    try:
        exp = datetime.fromisoformat(cert["expires"])
        issued = datetime.fromisoformat(cert["issued"]) if cert.get("issued") else None
    except ValueError:
        return None
    days = (exp - datetime.now(timezone.utc)).total_seconds() / 86400
    life = (exp - issued).total_seconds() / 86400 if issued else None
    # share of the certificate's own lifetime still left: short-lived certificates that renew
    # themselves always have few days left, which is healthy
    left_share = round(days / life, 3) if life and life > 0 else None
    return {"expires": cert["expires"], "days_left": int(days), "lifetime_days": (int(life) if life else None),
            "left_share": left_share}


PROBE_TIMEOUT_S = 5


def _probe(requests_mod, url):
    """(status, content type, content length) from one HEAD, or None if it failed."""
    try:
        r = requests_mod.head(url, headers={"User-Agent": "Forge-F1-Audit/1.0", "Accept-Encoding": "gzip, deflate"}, timeout=PROBE_TIMEOUT_S,
                              allow_redirects=False)
    except Exception:
        return None
    ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()[:80]
    cl = (r.headers.get("Content-Length") or "").strip()
    return r.status_code, ctype, (int(cl) if cl.isdigit() else None)


def _looks_like_file(ans):
    st, ctype, length = ans
    return (st == 200 and ctype and ctype not in ("text/html", "application/xhtml+xml") and length != 0)


def exposed_files(requests_mod, final, net=None):
    """One HEAD per path, redirects not followed, body never downloaded, plus one HEAD to a random
    address that can't exist. "Answers as a file" = 200, a declared non-HTML type, not empty, and
    not what the site answers for any address (catch-all servers and gateways answer everything)."""
    out, unknown = [], []
    paths = [p for p in EXPOSED_PATHS if net is None or net.allowed(urljoin(final, p))]
    if not paths:
        return {"checked": [], "exposed": [], "unknown": list(EXPOSED_PATHS), "robots": True}
    unknown += [p for p in EXPOSED_PATHS if p not in paths]
    control = _probe(requests_mod, urljoin(final, "/apex-checkup-" + secrets.token_hex(8) + ".env"))
    if control is None or control[0] in (405, 501):
        return {"checked": [], "exposed": [], "unknown": list(EXPOSED_PATHS)}
    catch_all = _looks_like_file(control)
    for path in paths:
        ans = _probe(requests_mod, urljoin(final, path))
        if ans is None or ans[0] in (405, 429, 501) or ans[0] >= 500:
            unknown.append(path)                     # failed, or the server won't answer HEAD: can't tell
        elif _looks_like_file(ans):
            if catch_all and ans[1] == control[1]:
                unknown.append(path)                 # answers like any made-up address: can't tell
            else:
                out.append({"path": path, "status": 200, "type": ans[1]})
    return {"checked": [p for p in EXPOSED_PATHS if p not in unknown], "exposed": out, "unknown": unknown}


# ---------------------------------------------------------------- email trust (DNS)

def mail_domain(host):
    """The domain a business sends email from, from the website's host name."""
    h = (host or "").lower().rstrip(".")
    try:
        ipaddress.ip_address(h.strip("[]"))
        return None
    except ValueError:
        pass
    if h.startswith("www."):
        h = h[4:]
    return h if "." in h else None


def _txt(name, deadline):
    if deadline - time.monotonic() < 0.3:
        return "error", []
    try:
        return TXT_LOOKUP(name, deadline=deadline)
    except Exception:
        return "error", []


SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu", "ltd", "plc", "me", "sch", "nhs", "or", "ne", "go"}
SECOND_LEVEL_MORE = {"au": {"asn", "id"}, "nz": {"govt", "geek", "gen", "kiwi", "maori", "school", "iwi"}, "za": {"web", "law", "nom"},
                     "in": {"firm", "gen", "ind"}, "mx": {"gob"}, "uk": {"police"}, "jp": {"ad", "ed", "gr", "lg"}, "kr": {"re", "pe"},
                     "br": {"art", "adv", "eng", "med", "ind", "blog"}, "ar": {"gob", "tur"}}
# website builders and hosts that lend out an address under their own name
LANDLORDS = ("wixsite.com", "wixstudio.com", "squarespace.com", "square.site", "weebly.com", "wordpress.com", "myshopify.com",
             "godaddysites.com", "business.site", "blogspot.com", "sites.google.com", "github.io", "gitlab.io", "netlify.app", "vercel.app",
             "pages.dev", "webflow.io", "web.app", "firebaseapp.com", "herokuapp.com", "onrender.com", "jimdosite.com", "mystrikingly.com",
             "carrd.co", "azurewebsites.net", "yolasite.com", "bigcartel.com", "webnode.page", "ueniweb.com", "durable.co", "duckdns.org",
             "framer.website", "framer.app", "notion.site", "cloudfront.net", "amazonaws.com", "hubspotpagebuilder.com")


def landlord(host):
    """The website builder an address belongs to (joes.wixsite.com -> wixsite.com), or None."""
    h = (host or "").lower().rstrip(".")
    return next((x for x in LANDLORDS if h == x or h.endswith("." + x)), None)


# names a company sells addresses under, like a country does: joes.eu.com belongs to Joe, eu.com doesn't
SOLD_UNDER = {"eu.com", "uk.com", "us.com", "de.com", "gb.com", "br.com", "cn.com", "co.com", "in.net", "gb.net", "uk.net", "us.org", "jpn.com", "za.com", "ru.com", "sa.com", "se.net"}


def org_domain(domain):
    """The name the owner registered: www.shop.smith.co.uk -> smith.co.uk (a rough rule, no suffix list)."""
    parts = domain.split(".")
    if ".".join(parts[-2:]) in SOLD_UNDER:
        return ".".join(parts[-3:])
    if len(parts) >= 4 and parts[-1] == "us" and parts[-3] in ("k12", "cc", "lib", "pvt", "tec"):
        return ".".join(parts[-4:])                  # school.k12.il.us
    keep = 2
    if len(parts) >= 3 and len(parts[-1]) == 2 and (parts[-2] in SECOND_LEVEL or parts[-2] in SECOND_LEVEL_MORE.get(parts[-1], ())
                                                    or (parts[-1] == "us" and len(parts[-2]) == 2)):
        keep = 3
    return ".".join(parts[-keep:])


def parent_domain(domain):
    """shop.example.com -> example.com; None when the domain is already the registered name or a public suffix."""
    org = org_domain(domain)
    return org if org != domain else None


def spf(domain, deadline):
    names = [domain]
    if parent_domain(domain):
        names.append(parent_domain(domain))          # shop.example.com sends as example.com
    for name in names:
        st, recs = _txt(name, deadline)
        if st == "error":
            return None
        found = [r for r in recs if re.match(r"v=spf1(\s|$)", r.strip(), re.I)]
        if found:
            words = found[0].lower()[:4000].split()
            pol = [w for w in words if re.fullmatch(r"[+?~-]?all", w)]
            return {"domain": name, "count": len(found), "all": pol[-1] if pol else None,
                    "redirect": any(w.startswith("redirect=") for w in words),
                    "lookups": sum(1 for w in words if re.match(r"[+?~-]?(?:include:|a(?:[:/]|$)|mx(?:[:/]|$)|ptr(?::|$)|exists:)|redirect=", w))}
    return {"domain": domain, "count": 0, "all": None}


def dmarc(domain, deadline):
    names = ["_dmarc." + domain]
    if parent_domain(domain):
        names.append("_dmarc." + parent_domain(domain))
    for i, name in enumerate(names):
        st, recs = _txt(name, deadline)
        if st == "error":
            return None
        found = [r for r in recs if r.replace(" ", "").lower().startswith("v=dmarc1")]
        if found:
            m = re.search(r"(?:^|;)\s*p\s*=\s*(\w{1,20})", found[0][:4000], re.I)
            pol = m.group(1).lower() if m else None
            if i > 0:                                # a parent's policy covers subdomains through sp=, if set
                sp = re.search(r"(?:^|;)\s*sp\s*=\s*(\w{1,20})", found[0][:4000], re.I)
                pol = sp.group(1).lower() if sp else pol
            return {"domain": name[len("_dmarc."):], "count": len(found), "policy": pol}
    return {"domain": domain, "count": 0, "policy": None}


def dkim(domain, deadline):
    errors = 0
    for sel in DKIM_SELECTORS:
        st, recs = _txt(f"{sel}._domainkey.{domain}", deadline)
        if st == "error":
            errors += 1
            continue
        if any(("p=" in r.replace(" ", "")) for r in recs):
            return {"selector": sel, "found": True}
    return {"found": False, "errors": errors}


# ---------------------------------------------------------------- wiring

def add_checks(put, C, resp, soup, url, final, light, requests_mod, net=None):
    """Write rows 7.x and 8.x through f1_measure's put().

    Runs after every graded row, so it must never use up the run's time: the probes only start
    with room for all three to time out, and DNS stops well before the deadline. Anything these
    extra checks record in the guarded client's event log (a timeout, a refused address) is
    removed again afterwards, so it can't mark the graded rows as cut short."""
    events = getattr(requests_mod, "events", None)
    mark = len(events) if isinstance(events, list) else None
    try:
        _add_checks(put, C, resp, soup, url, final, light, requests_mod, net)
    finally:
        if mark is not None:
            del events[mark:]


def _add_checks(put, C, resp, soup, url, final, light, requests_mod, net=None):
    a = alt_text(soup)
    put("7.1", a if a["n_images"] else None, "the pictures in the homepage's code (alt attribute; an empty one marks decoration)",
        "" if a["n_images"] else "no pictures in your homepage's code")
    lb = field_labels(soup)
    put("7.2", lb if lb["n_fields"] else None,
        "the form boxes in the homepage's code (label, aria-label, aria-labelledby or title)",
        "" if lb["n_fields"] else "no form boxes on your homepage")
    put("7.3", heading_order(soup), "the headings in the homepage's code, in order (h1 to h6)")
    put("7.4", page_lang(soup), "the language set in the homepage's code (lang attribute)")
    ct = contrast(soup)
    put("7.5", ct if ct["n_pairs"] else None,
        "the colors of text where the homepage's code sets both text and background (WCAG contrast ratio)",
        "" if ct["n_pairs"] else "your colors are set in separate design files (stylesheets), and we only see the page's own code")

    put("8.1", hsts(resp, final) if final.startswith("https://") else None,
        "what your homepage sends along to browsers (Strict-Transport-Security header)",
        "" if final.startswith("https://") else "your website has no secure connection yet (https). Fix that first")
    put("8.2", other_headers(resp, soup), "what your homepage sends along to browsers (Content-Security-Policy, X-Content-Type-Options, "
        "X-Frame-Options or frame-ancestors, Referrer-Policy)")
    cert = ((C.get("3.7") or {}).get("value") or {}).get("cert")
    exp = None if light else cert_expiry(cert)
    put("8.3", exp, "the end date in the certificate itself, read over a direct connection (TLS)",
        "" if exp else "your certificate could not be read")
    left = getattr(requests_mod, "deadline", None)
    if light:
        put("8.4", None, "two private files, each asked for once and never downloaded (/.env, /.git/HEAD)")
    elif left is not None and left - time.monotonic() < 3 * PROBE_TIMEOUT_S + 5:
        put("8.4", None, "two private files, each asked for once and never downloaded (/.env, /.git/HEAD)",
            "our checker reached its time limit before this check")
    else:
        ex = exposed_files(requests_mod, final, net)
        put("8.4", ex if ex["checked"] else None,
            "two private files, each asked for once and never downloaded (/.env, /.git/HEAD)",
            "" if ex["checked"] else "a file on your website asks robots to stay out (robots.txt)" if ex.get("robots") else
            "your website's server would not answer this question")

    host = urlparse(url).hostname
    domain, lent = mail_domain(host), landlord(host)
    if not domain or lent:
        for cid in ("8.5", "8.6", "8.7"):
            put(cid, None, "your domain's public settings (DNS)", f"your website uses an address lent by {lent}, so your email comes from another name" if lent
                else "the website address is not a domain name")
        return
    deadline = time.monotonic() + DNS_BUDGET_S
    if left is not None:
        deadline = min(deadline, left - 5)
    s = spf(domain, deadline)
    put("8.5", s, f"the public settings of {domain} (DNS TXT record, v=spf1)", "" if s else "the lookup of your domain's public settings did not finish (DNS)")
    d = dmarc(domain, deadline)
    put("8.6", d, f"the public settings of {domain} (DNS TXT record at _dmarc, v=DMARC1)", "" if d else "the lookup of your domain's public settings did not finish (DNS)")
    if light:
        put("8.7", None, "the usual places in your domain's public settings (DNS, DKIM selectors)")
        return
    k = dkim(domain, deadline)
    if k["found"]:
        put("8.7", k, f"the public settings of {domain} (DNS TXT record at {k['selector']}._domainkey)")
    else:
        put("8.7", None, f"{len(DKIM_SELECTORS)} usual places in the public settings of {domain} (DNS, DKIM selectors)",
            "the key sits under a name that only your email provider knows, and the usual names gave no answer. "
            "That does not mean it is missing")
