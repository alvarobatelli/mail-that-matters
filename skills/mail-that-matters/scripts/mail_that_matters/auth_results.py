"""Authentication-Results parsing (RFC 8601): only the receiving server's own header is believed.

Anyone can write an Authentication-Results header into a message, so a value counts only when its
authserv-id names a server the account trusts, and only the topmost such header is read (the
receiving server adds its header first, above everything a sender could have put in).
"""
import re
from dataclasses import dataclass, field

from .domains import MULTI_PART_SUFFIXES

_PAIR = re.compile(r'([A-Za-z0-9._/-]+)\s*=\s*("(?:[^"\\]|\\.)*"|[^\s;]*)')


@dataclass
class AuthResult:
    authserv_id: str
    spf: str | None = None
    dkim: list[tuple[str, str]] = field(default_factory=list)  # (result, signing domain)
    dmarc: str | None = None
    header_from: str | None = None


def _split_segments(value: str) -> list[str]:
    """Split on `;` outside quotes and comments, dropping the comments. Never raises."""
    segments, current = [], []
    depth, in_quote, escaped = 0, False, False
    for ch in value:
        if escaped:
            escaped = False
            if in_quote:
                current.append(ch)
        elif ch == "\\" and (in_quote or depth):
            escaped = True
            if in_quote:
                current.append(ch)
        elif in_quote:
            current.append(ch)
            in_quote = ch != '"'
        elif depth:
            depth += (ch == "(") - (ch == ")")
        elif ch == "(":
            depth = 1
            current.append(" ")
        elif ch == ";":
            segments.append("".join(current))
            current = []
        elif ch != ")":
            current.append(ch)
            in_quote = ch == '"'
    segments.append("".join(current))
    return segments


def _pairs(segment: str) -> list[tuple[str, str]]:
    found = []
    for key, raw in _PAIR.findall(segment):
        if raw.startswith('"'):
            body = raw[1:-1] if len(raw) > 1 and raw.endswith('"') else raw[1:]
            raw = re.sub(r"\\(.)", r"\1", body)
        found.append((key.lower(), raw.strip().lower()))
    return found


def _signing_domain(props: dict[str, str]) -> str:
    """header.d when present, else the domain of header.i (Google reports only the latter)."""
    if props.get("header.d"):
        return props["header.d"].lstrip("@")
    return props.get("header.i", "").rpartition("@")[2]


def _apply(result: AuthResult, pairs: list[tuple[str, str]]) -> None:
    method, outcome = pairs[0][0].split("/")[0], pairs[0][1]
    props: dict[str, str] = {}
    for key, val in pairs[1:]:
        props.setdefault(key, val)
    if method == "spf" and result.spf is None:
        result.spf = outcome
    elif method == "dkim":
        result.dkim.append((outcome, _signing_domain(props)))
    elif method == "dmarc" and result.dmarc is None:
        result.dmarc = outcome
        result.header_from = props.get("header.from") or result.header_from


def parse(value: str) -> AuthResult | None:
    """Read one Authentication-Results value; None when it has no authserv-id. Never raises."""
    if not isinstance(value, str):
        value = str(value) if value is not None else ""
    head, *rest = _split_segments(value)
    tokens = head.split()
    if not tokens or "=" in tokens[0] or tokens[0].lower() == "none":
        return None
    result = AuthResult(tokens[0].lower().rstrip("."))
    for segment in rest:
        pairs = _pairs(segment)
        if pairs:
            _apply(result, pairs)
    return result


def _normalise_id(text: str) -> str:
    return str(text).strip().lower().rstrip(".")


def _trusts(authserv_id: str, trusted: list[str]) -> bool:
    for item in map(_normalise_id, trusted):
        if not item.lstrip("."):
            continue
        if authserv_id == item or (item.startswith(".") and authserv_id.endswith(item)):
            return True
    return False


def topmost_trusted(msg, authserv_ids: list[str]) -> AuthResult | None:
    """The first Authentication-Results from the top whose authserv-id is trusted; all others are ignored.

    An empty `authserv_ids` list trusts only the very first header on top.
    """
    values = msg.get_all("Authentication-Results") or []
    if not authserv_ids:
        return parse(values[0]) if values else None
    for value in values:
        result = parse(value)
        if result is not None and _trusts(result.authserv_id, authserv_ids):
            return result
    return None


def _usable_domain(domain: str) -> str:
    """Lowercase, no final dot; "" for a single label or a bare listed suffix, which nobody signs as."""
    text = str(domain).strip().lower().rstrip(".")
    if text.count(".") < 1 or "" in text.split(".") or text in MULTI_PART_SUFFIXES:
        return ""
    return text


def aligned_dkim_pass(auth: AuthResult, from_domain: str) -> bool:
    """True when a passing DKIM signature is for the From domain or for a parent or child of it.

    Fails closed: it compares whole labels, never an organisational domain, because the suffix list is
    short and an attacker could otherwise sign under a sibling domain of an unlisted registry.
    """
    sender = _usable_domain(from_domain)
    if not sender:
        return False
    for outcome, signer in auth.dkim:
        signer = _usable_domain(signer)
        if outcome != "pass" or not signer:
            continue
        if signer == sender or sender.endswith("." + signer) or signer.endswith("." + sender):
            return True
    return False
