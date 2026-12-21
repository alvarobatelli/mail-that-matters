"""Small domain helpers shared by the sender checks: organisational domain, address domain, folding."""
import re
import unicodedata
from email.utils import getaddresses, parseaddr

# Registry suffixes made of two labels, where the organisational domain needs three labels.
MULTI_PART_SUFFIXES = {
    "com.br", "net.br", "org.br", "gov.br", "edu.br",
    "co.uk", "org.uk", "com.au", "co.jp", "com.mx", "com.ar", "co.in",
}

MAX_DOMAIN_CHARS = 253  # longest valid DNS name
MAX_LABEL_CHARS = 63  # longest valid DNS label

PIECE_CHARS = 1000  # normalization runs on pieces about this long (it is quadratic on long runs that expand)
PIECE_SLACK = 1000  # a cut may move on by up to this many characters to land at a safe place

_ANGLE_ADDRESS =re.compile(r"<([^<>]*)>")
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')


def org_domain(domain: str) -> str:
    """Last two labels of `domain`, or three when it ends in a two-label suffix. Lowercase, no final dot.

    A grouping heuristic, not a trust boundary: registries missing from MULTI_PART_SUFFIXES collapse to two labels.
    """
    labels = [label for label in str(domain).strip().lower().rstrip(".").split(".") if label]
    if len(labels) <= 2:
        return ".".join(labels)
    if ".".join(labels[-2:]) in MULTI_PART_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def read_mailbox(text: str) -> tuple[str, str] | None:
    """`email.utils.parseaddr(text)` as (display name, address), or None when the parser gives up.

    The stdlib parser recurses once per nested comment `(`, so a hostile header raises RecursionError (on every
    CPython for balanced nesting, on older patch releases for a long run of `(`). Every address read from mail
    goes through here, so such a header is unreadable, never a crash.
    """
    try:
        return parseaddr(text)
    except Exception:
        return None


def read_mailboxes(text: str) -> list[tuple[str, str]] | None:
    """`email.utils.getaddresses([text])`, or None when the parser gives up (see `read_mailbox`)."""
    try:
        return getaddresses([text])
    except Exception:
        return None


def address_domain(addr: str) -> str:
    """Domain part of an address or a `Name <user@host>` value. Lowercase, no final dot.

    "" without an `@`, and "" when the value holds more than one address (ambiguous, so nothing aligns).
    """
    text = str(addr)
    if _QUOTED.sub('""', text).count("@") > 1:
        return ""
    parsed = read_mailbox(text)
    if parsed is None:  # the parser gave up: ambiguous, and no other reading of the text is trusted
        return ""
    address = parsed[1]
    if "@" not in address:
        match = _ANGLE_ADDRESS.search(text)
        address = match.group(1) if match else text
    if "@" not in address:
        return ""
    return address.rpartition("@")[2].strip().strip("<>").strip().lower().rstrip(".")


def punycode_domain(domain: str) -> str:
    """Lowercase ASCII form of a domain: non-ASCII labels become `xn--` labels, a label that cannot stay as is.

    Two spellings of one internationalised domain compare equal in this form, while two different domains
    (`bucher` and `b\u00fccher`) never do. No final dot. Never raises.

    Bounded work: the encoder is quadratic, so a domain over MAX_DOMAIN_CHARS, or a label over MAX_LABEL_CHARS,
    is returned as written (lowercased), still non-ASCII. Callers treat a non-ASCII result as unusable.
    """
    text = str(domain).strip().lower().rstrip(".")
    if len(text) > MAX_DOMAIN_CHARS:
        return text
    labels = []
    for label in text.split("."):
        if not label.isascii() and len(label) <= MAX_LABEL_CHARS:
            try:
                label = label.encode("idna").decode("ascii")
            except UnicodeError:
                pass
        labels.append(label)
    return ".".join(labels)


def fold(text: str) -> str:
    """Lowercase with accents removed, so comparisons never depend on case or diacritics."""
    decomposed = unicodedata.normalize("NFKD", str(text))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _joins_previous(char: str) -> bool:
    """Whether `char` can compose with the character before it (a mark, or a Hangul jamo)."""
    code = ord(char)
    if unicodedata.combining(char) or unicodedata.category(char) in ("Mn", "Mc", "Me"):
        return True
    return 0x1100 <= code <= 0x11FF or 0xA960 <= code <= 0xA97F or 0xD7B0 <= code <= 0xD7FF


def normalize_in_pieces(form: str, text: str) -> str:
    """`unicodedata.normalize(form, text)`, piece by piece: it takes seconds on a long run of characters that
    expand (200,000 of U+FDFA took 9 s) but milliseconds on a thousand of them. A piece ends before a character
    that cannot compose with the one before, so the result is the same as normalizing the whole text (a run of
    nothing but marks is cut after PIECE_SLACK characters anyway: the work stays bounded)."""
    if text.isascii() or len(text) <= PIECE_CHARS:
        return unicodedata.normalize(form, text)
    pieces, start = [], 0
    while start < len(text):
        end = min(start + PIECE_CHARS, len(text))
        stop = min(end + PIECE_SLACK, len(text))
        while end < stop and _joins_previous(text[end]):
            end += 1
        pieces.append(unicodedata.normalize(form, text[start:end]))
        start = end
    return "".join(pieces)
