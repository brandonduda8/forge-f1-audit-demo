"""Is a text something a busy shop owner understands? Small measures used by test_plain_words.py and
selfserve/site/tests/test_site.py: words that need a dictionary, sentence length, school grade, promises."""
import re

# names only a web person knows. They may stand in brackets after the plain words, never on their own.
JARGON = re.compile(
    r"\b(JSON-LD|schema(?:\.org)?|LocalBusiness|H[1-6]|meta(?: |-)(?:description|tags?)|alt(?: |-)(?:text|attributes?)|TTFB|SPF|DMARC|DKIM|HSTS|SSL|TLS|CSP|CDN|DNS|"
    r"regex|heuristics?|HEAD|GET|Lighthouse|Playwright|CLI|render(?:s|ed|ing)?|viewport|canonical|noindex|robots\.txt|sitemap(?:\.xml|s)?|JavaScript|HTML|CSS|"
    r"HTTPS?|WCAG|WebP|LCP|CLS|TBT|NAP|GBP|SEO|CTA|URL|href|tel:|header|headers|scripts?|stylesheets?|API|registrar|selectors?|"
    r"redirects?|crawl(?:er|s|ed)?|minif(?:y|ied)|defer|async|null|None(?! (?:of|is)\b)|True|False|pinned|snippets?|unlabell?ed|decorative|"
    r"measured|not measured|below the bar|evidence)\b")
# promises and claims the product can't keep
OVERCLAIM = re.compile(r"\b(guarantee[sd]?|instant(?:ly)?|nothing (?:is )?guessed|100%|always finds?|every problem|all problems|complete audit|"
                       r"rank(?:s|ed)? (?:higher|first|better)|more (?:customers|sales|calls) (?:guaranteed|now)|boosts?|top of google)\b", re.I)


def outside_brackets(text):
    """The text without anything in (round brackets), nested ones too."""
    out, depth = [], 0
    for c in text:
        depth += c == "("
        if not depth:
            out.append(c)
        depth -= c == ")" and depth > 0
    return "".join(out)


def jargon(text):
    # a file name or address the owner can type (/sitemap.xml, /.env) is not a word they have to understand
    return JARGON.findall(re.sub(r"(?<!\w)/[\w./%~-]+", " ", outside_brackets(text)))


def sentences(text):
    text = re.sub(r"(?<=\d)\.(?=\d)|(?<=\w)\.(?=\w)", "_", text)          # 4.5, sitemap.xml
    parts = re.split(r"[.!?]+[\"')\]]*(?:\s+|$)", text)
    return [p.strip() for p in parts if re.search(r"[A-Za-z]", p)]


def words(text):
    return re.findall(r"[A-Za-z0-9][\w'-]*", text)


def longest(text):
    return max((len(words(s)), s) for s in sentences(text)) if sentences(text) else (0, "")


def syllables(word):
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 1
    w = re.sub(r"(?<=[^aeiouy])e$", "", w) if not re.search(r"[^aeiouy]le$", w) else w
    w = re.sub(r"(?<=[^tdaeiouy])ed$", "d", w)
    return max(1, len(re.findall(r"[aeiouy]+", w)))


def grade(text):
    """Flesch-Kincaid: the US school grade that can read this. Technical names in brackets are for the web person."""
    text = outside_brackets(text)
    s, w = sentences(text), words(text)
    if not s or not w:
        return 0.0
    return 0.39 * len(w) / len(s) + 11.8 * sum(map(syllables, w)) / len(w) - 15.59
