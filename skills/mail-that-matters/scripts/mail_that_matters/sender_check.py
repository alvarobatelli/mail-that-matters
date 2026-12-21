"""Is this sender who it claims to be? Combines the receiving server's authentication verdict with
impersonation checks (a display name borrowed from a brand, a domain that imitates a brand's).

Works on the headers alone, so triage can judge a message before any body is fetched. When the From
header is ambiguous (several headers, a group, no address, absurdly long) the domain is "" and nothing
verifies, while every display name in it is still checked.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from email.header import decode_header, make_header
from email.utils import getaddresses

from .auth_results import AuthResult, aligned_dkim_pass
from .domains import MAX_DOMAIN_CHARS, MAX_LABEL_CHARS, address_domain, punycode_domain
from .lookalike import confusable_fold, is_brand_domain, lookalike_of

Brand = tuple[str, list[str]]  # (name as it appears in display names, the brand's own domains)

# Reasons that explain why nothing vouches for the sender but are not a sign of an attack by themselves.
NEUTRAL_REASONS = frozenset({"no_auth_results", "dmarc_header_from_mismatch"})

MAX_FROM_CHARS = 4096  # one From value longer than this is read only up to here, and is ambiguous
MAX_FROM_VALUES = 5  # more From headers than this are ambiguous, and only the first ones are read for names

_ANGLE = re.compile(r"<[^<>]*>")
_SEPARATORS = re.compile(r'[\s,;<>"()\[\]\\]+')


@dataclass
class SenderVerdict:
    status: str  # "verified", "unverified" or "suspicious"
    reasons: list[str] = field(default_factory=list)


def _text_of(value) -> str:
    """A header value as clean text: undecodable bytes and lone surrogates become U+FFFD, never an error."""
    text = value if isinstance(value, str) else str(value)
    try:
        data = text.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        data = text.encode("utf-8", "replace")
    return data.decode("utf-8", "replace")


def _raw_from_values(msg) -> tuple[list[str], bool]:
    """The first MAX_FROM_VALUES From headers as text (stored values, so bad bytes survive until decoded),
    and whether anything was left out: more headers than that, or a value longer than MAX_FROM_CHARS."""
    try:
        if hasattr(msg, "raw_items"):
            values = [value for name, value in msg.raw_items() if str(name).lower() == "from"]
        else:
            values = msg.get_all("From") or []
        texts = [_text_of(value) for value in values[:MAX_FROM_VALUES]]
    except Exception:
        return [], False
    cut = len(values) > MAX_FROM_VALUES or any(len(text) > MAX_FROM_CHARS for text in texts)
    return [text[:MAX_FROM_CHARS] for text in texts], cut


def _has_group_colon(text: str) -> bool:
    """True when a `:` stands outside quotes, comments, `<...>` and `[...]`: group syntax (`Label: a@b;`)."""
    in_quote = escaped = in_angle = in_bracket = False
    comment = 0
    for ch in text:
        if escaped:
            escaped = False
        elif in_quote:
            escaped = ch == "\\"
            in_quote = ch != '"'
        elif comment:
            escaped = ch == "\\"
            comment += (ch == "(") - (ch == ")")
        elif ch == '"':
            in_quote = True
        elif ch == "(":
            comment = 1
        elif ch in "<>":
            in_angle = ch == "<"
        elif ch in "[]":
            in_bracket = ch == "["
        elif ch == ":" and not (in_angle or in_bracket):
            return True
    return False


def _stray_text(text: str) -> str:
    """What is left of a From value once every address is taken out: `<...>` parts and tokens holding an `@`.
    Tokens end at whitespace, `,`, `;` and any bracket, quote or backslash, so a word glued to an address by
    an unclosed delimiter (`Google<x@evil.example,`) is still read as a word."""
    return " ".join(token for token in _SEPARATORS.split(_ANGLE.sub(" ", text)) if token and "@" not in token)


def _display_text(name: str) -> str:
    try:
        return str(make_header(decode_header(name)))
    except Exception:  # unknown charset or broken encoded word: use the text as written
        return name


def _names_in(text: str) -> list[str]:
    """Every display name a reader could take from one From value: the parsed names, and all text outside the
    addresses (a bare word, a group label, words after the mailbox)."""
    try:
        names = [name for name, _ in getaddresses([text]) if name]
    except Exception:
        names = []
    return names + [_stray_text(text)]


def _usable_domain(domain: str) -> str:
    """The domain when it is ASCII and within DNS limits, else "" (so it never verifies)."""
    labels = domain.split(".")
    ok = domain.isascii() and len(domain) <= MAX_DOMAIN_CHARS and all(len(label) <= MAX_LABEL_CHARS for label in labels)
    return domain if ok else ""


def _from_parts(msg) -> tuple[list[str], str]:
    """(display names, address domain in ASCII form) of the From header; the domain is "" when ambiguous."""
    texts, cut = _raw_from_values(msg)
    names = [_display_text(name) for text in texts for name in _names_in(text)]
    if cut or len(texts) != 1 or _has_group_colon(texts[0]):
        return names, ""
    try:
        domain = punycode_domain(address_domain(texts[0]))
    except Exception:  # the address parser recurses on nested comments: anything it cannot read is ambiguous
        return names, ""
    return names, _usable_domain(domain)


def _name_key(text: str, invisible_as_space: bool = False) -> str:
    """A display name as it reads: invisible characters gone (or read as gaps), trademark-style symbols as
    spaces, confusables folded."""
    kept = []
    for ch in text:
        category = unicodedata.category(ch)
        if category == "Cf":
            if invisible_as_space:
                kept.append(" ")
            continue
        if category in ("So", "Sm"):
            letters = unicodedata.normalize("NFKD", ch)
            ch = ch if len(letters) == 1 and letters.isalnum() else " "
        kept.append(ch)
    return confusable_fold("".join(kept))


def _brand_in_name(brand_name: str, display_names: list[str]) -> bool:
    """True when the brand name appears in a display name as whole words, however it is disguised."""
    words = _name_key(brand_name).split()
    if not words:
        return False
    pattern = re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)")
    keys = [_name_key(name, gap) for name in display_names for gap in (False, True)]  # either reading counts
    return any(pattern.search(key) for key in keys)


def _header_from_matches(auth: AuthResult, from_domain: str) -> bool:
    """header.from equals the From domain, both in ASCII form; accents are never ignored (bucher is not bücher)."""
    return auth.header_from is None or punycode_domain(auth.header_from) == from_domain


def _authentication(auth: AuthResult | None, from_domain: str) -> tuple[bool, list[str]]:
    """(verified, problem codes) from rules 1 to 4."""
    if auth is None:
        return False, ["no_auth_results"]
    dmarc_pass = auth.dmarc == "pass"
    matches = _header_from_matches(auth, from_domain)
    verified = bool(from_domain) and (aligned_dkim_pass(auth, from_domain) or (dmarc_pass and matches))
    reasons = []
    if auth.dmarc == "fail":
        reasons.append("dmarc_fail")
    if not verified and auth.spf in ("fail", "softfail"):
        reasons.append("spf_fail_no_dkim")
    if dmarc_pass and not matches:
        reasons.append("dmarc_header_from_mismatch")
    return verified, reasons


def _impersonation(display_names: list[str], from_domain: str, brands: list[Brand]) -> list[str]:
    reasons = []
    for name, domains in brands:
        if _brand_in_name(name, display_names) and not is_brand_domain(from_domain, domains):
            reasons.append("display_name_spoof")
            break
    all_domains = [domain for _, domains in brands for domain in domains]
    imitated = lookalike_of(from_domain, all_domains)
    if imitated is not None:
        owner = next((name for name, domains in brands if is_brand_domain(imitated, domains)), "")
        reasons.append(f"lookalike_domain:{owner}")
    return reasons


def check_sender(msg, auth: AuthResult | None, brands: list[Brand]) -> SenderVerdict:
    """Judge the sender of `msg` (headers are enough). Never raises.

    `suspicious` comes from a failed DMARC, a failed SPF with no aligned DKIM, a display name that
    borrows a brand, or a look-alike of a brand's domain. Otherwise `verified` when DMARC passes for the
    From domain or a DKIM signature aligns with it, and `unverified` when nothing vouches for it.
    """
    display_names, from_domain = _from_parts(msg)
    verified, reasons = _authentication(auth, from_domain)
    reasons += _impersonation(display_names, from_domain, brands)
    reasons = list(dict.fromkeys(reasons))
    if any(reason not in NEUTRAL_REASONS for reason in reasons):
        return SenderVerdict("suspicious", reasons)
    return SenderVerdict("verified" if verified else "unverified", reasons)
