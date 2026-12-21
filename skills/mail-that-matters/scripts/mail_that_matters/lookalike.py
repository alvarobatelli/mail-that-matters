"""Look-alike domains: a sender domain that is not a brand's own but reads like it (g00gle.com, rnicrosoft.com).

Nothing here touches the network. A domain that is not a brand's own counts as a look-alike when its
"skeleton" (what the eye reads after confusable characters are folded together) equals the brand's, or
when the skeleton of its main label is at most one edit away from the brand's main label. That also
catches the brand's name under another suffix (`google.net`).

Brand packs must therefore list every legitimate domain of the brand, regional ones included
(`google.de`, `google.com.br`...): a domain missing from the list reads as a look-alike. This fails
closed, on purpose.
"""
from typing import Iterable

from .domains import MAX_DOMAIN_CHARS, fold, org_domain, punycode_domain

# Characters and pairs that look like another letter. Single characters are replaced first, then the pairs.
HOMOGLYPHS = {
    "0": "o", "1": "l", "3": "e", "5": "s",
    "rn": "m", "vv": "w",
    "\u0430": "a",  # Cyrillic a
    "\u043e": "o",  # Cyrillic o
    "\u0435": "e",  # Cyrillic e
    "\u0440": "p",  # Cyrillic er
    "\u0441": "c",  # Cyrillic es
    "\u0445": "x",  # Cyrillic ha
    "\u0443": "y",  # Cyrillic u
    "\u0456": "i",  # Cyrillic i
    "\u0455": "s",  # Cyrillic dze
    "\u0458": "j",  # Cyrillic je
    "\u04bb": "h",  # Cyrillic shha
    "\u0501": "d",  # Cyrillic komi de
    "\u04cf": "l",  # Cyrillic palochka
    "\u03bf": "o",  # Greek omicron
    "\u03b1": "a",  # Greek alpha
    "\u03b5": "e",  # Greek epsilon
    "\u03b9": "i",  # Greek iota
    "\u03ba": "k",  # Greek kappa
    "\u03bd": "v",  # Greek nu
    "\u03c1": "p",  # Greek rho
    "\u03c4": "t",  # Greek tau
}
_SINGLE = str.maketrans({key: value for key, value in HOMOGLYPHS.items() if len(key) == 1})
_PAIRS = [(key, value) for key, value in HOMOGLYPHS.items() if len(key) > 1]

MIN_LABEL_FOR_DISTANCE = 5  # shorter labels are too easy to confuse by chance (abc / abd)
MAX_LABEL = 63  # longest valid DNS label; anything longer is neither decoded nor compared by distance


def _clean(domain: str) -> str:
    return punycode_domain(domain)


def _decode_label(label: str) -> str:
    """Unicode form of an `xn--` label; the label unchanged when it is not valid punycode. Never raises."""
    if label.startswith("xn--") and len(label) <= MAX_LABEL:
        try:
            decoded = label[4:].encode("ascii").decode("punycode")
        except Exception:  # invalid punycode or non-ASCII junk: keep the label as written
            return label
        return decoded or label
    return label


def confusable_fold(text: str) -> str:
    """Lowercase, accents removed and single-character confusables replaced by the letter they imitate."""
    return fold(text).translate(_SINGLE)


def skeleton(domain: str) -> str:
    """The domain as it reads at a glance: punycode decoded, lowercase, no accents, confusables folded."""
    labels = [confusable_fold(_decode_label(label)) for label in str(domain).strip().lower().split(".")]
    text = ".".join(labels)
    for pair, letter in _PAIRS:
        text = text.replace(pair, letter)
    return text


def is_brand_domain(domain: str, brand_domains: Iterable[str]) -> bool:
    """True when `domain` is one of the brand domains or a subdomain of one (whole labels, never a suffix match)."""
    candidate = _clean(domain)
    if not candidate:
        return False
    for brand in map(_clean, brand_domains):
        if brand and (candidate == brand or candidate.endswith("." + brand)):
            return True
    return False


def _edit_distance(a: str, b: str, limit: int = 1) -> int:
    """Damerau-Levenshtein distance (optimal string alignment), or limit + 1 when it exceeds `limit`."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    rows = [list(range(len(b) + 1))]
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            best = min(rows[i - 1][j] + 1, row[j - 1] + 1, rows[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                best = min(best, rows[i - 2][j - 2] + 1)
            row.append(best)
        rows.append(row)
    return rows[-1][-1]


def _main_label(org: str) -> str:
    """Skeleton of the leftmost label of an organisational domain."""
    return skeleton(org.split(".")[0])


def _close_labels(first: str, second: str) -> bool:
    """Same or one edit apart, for labels long enough that this is unlikely to be chance."""
    if min(len(first), len(second)) < MIN_LABEL_FOR_DISTANCE:
        return False
    if max(len(first), len(second)) > MAX_LABEL:
        return False
    return _edit_distance(first, second) <= 1


def lookalike_of(domain: str, brand_domains: Iterable[str]) -> str | None:
    """The brand domain that `domain` imitates, or None.

    None when `domain` is itself a brand domain or one of its subdomains. Otherwise the first brand
    domain whose organisational domain has the same skeleton, or whose main label has a skeleton at
    most one edit away from the brand's main label (so the brand's name under another suffix counts).
    """
    brands = [brand for brand in map(_clean, brand_domains) if brand]
    candidate = _clean(domain)
    if not candidate or len(candidate) > MAX_DOMAIN_CHARS or not brands or is_brand_domain(candidate, brands):
        return None  # a name longer than DNS allows imitates nothing and is not worth the work
    org = org_domain(candidate)
    org_skeleton, label = skeleton(org), _main_label(org)
    for brand in brands:
        brand_org = org_domain(brand)
        if brand_org == org:
            continue
        if skeleton(brand_org) == org_skeleton or _close_labels(label, _main_label(brand_org)):
            return brand
    return None
