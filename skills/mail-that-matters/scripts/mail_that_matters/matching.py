"""How packs and preferences match mail: whole words, whole labels, bounded work.

Text is matched as folded word tokens (accents off, lowercase, invisible characters dropped), so a phrase
matches only as a contiguous run of whole words: "pix" never matches "pixel". Domains match when equal or when
the sender's domain is a subdomain at a label boundary (`receita.fazenda.gov.br` matches `gov.br`,
`evilgov.br` does not). This is deliberately not `org_domain`, which would never fire for gov.br.

Every attacker-controlled size is capped before any work, and the work is linear in the input.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

from .domains import (MAX_DOMAIN_CHARS, MAX_LABEL_CHARS, address_domain, fold, punycode_domain, read_mailbox,
                      read_mailboxes)

MAX_SUBJECT_CHARS = 4096
MAX_BODY_CHARS = 200_000
MAX_SENDER_CHARS = 4096
MAX_PHRASE_CHARS = 200
MAX_PHRASE_WORDS = 8
MAX_ADDRESS_CHARS = 254
MAX_LOCAL_CHARS = 64
MAX_TO_ADDRESSES = 200
FOLD_PIECE_CHARS = 1000

_WORD = re.compile(r"[^\W_]+")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")
_ANGLE = re.compile(r"<([^<>]*)>")
_BAD_LOCAL = re.compile(r'[\s<>(),;:"\[\]\\\ufffd\x00-\x1f\x7f-\x9f]')


def tokens(text, limit: int) -> tuple[str, ...]:
    """Folded word tokens of the first `limit` characters of `text`. () for anything that is not text."""
    if not isinstance(text, str):
        return ()
    text = text[:limit]
    if not text.isascii():
        text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return tuple(_WORD.findall(_fold_in_pieces(text)))


def _fold_in_pieces(text: str) -> str:
    """`fold` piece by piece: unicodedata.normalize is quadratic on a long run of characters that expand
    (200,000 of U+FDFA took 11 s). Cutting inside a base+accent pair is harmless: fold drops the lone accent."""
    if len(text) <= FOLD_PIECE_CHARS:
        return fold(text)
    return "".join(fold(text[start:start + FOLD_PIECE_CHARS])
                   for start in range(0, len(text), FOLD_PIECE_CHARS))


@lru_cache(maxsize=256)
def _cached_tokens(subject: str) -> tuple[str, ...]:
    return tokens(subject, MAX_SUBJECT_CHARS)


def subject_tokens(subject) -> tuple[str, ...]:
    if not isinstance(subject, str):
        return ()
    return _cached_tokens(subject[:MAX_SUBJECT_CHARS])  # cut before it becomes a cache key


def body_tokens(body) -> tuple[str, ...]:
    return tokens(body, MAX_BODY_CHARS)


@dataclass(frozen=True, eq=False)
class PhraseIndex:
    """A set of phrases, looked up by first word so one pass over the text finds any of them."""
    phrases: frozenset[tuple[str, ...]] = frozenset()
    lengths_by_first: dict[str, tuple[int, ...]] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.phrases)


def phrase_words(phrase) -> tuple[str, ...]:
    return tokens(phrase, MAX_PHRASE_CHARS)


def build_index(phrases) -> PhraseIndex:
    wanted = frozenset(words for words in map(phrase_words, phrases) if words)
    lengths: dict[str, set[int]] = {}
    for words in wanted:
        lengths.setdefault(words[0], set()).add(len(words))
    return PhraseIndex(wanted, {first: tuple(sorted(sizes)) for first, sizes in lengths.items()})


@lru_cache(maxsize=512)
def single_phrase_index(phrase: str) -> PhraseIndex:
    return build_index([phrase])


def has_phrase(words: tuple[str, ...], index: PhraseIndex) -> bool:
    """True when any phrase of `index` occurs in `words` as a contiguous run."""
    if not index or not words:
        return False
    starts = index.lengths_by_first
    phrases = index.phrases
    for position, word in enumerate(words):
        for length in starts.get(word, ()):
            if words[position:position + length] in phrases:
                return True
    return False


def normalize_domain(value) -> str:
    """Lowercase ASCII (punycode) domain with at least two valid labels. ValueError otherwise."""
    text = str(value).strip().lower().rstrip(".")
    if len(text) > MAX_DOMAIN_CHARS:
        raise ValueError("the domain is too long")
    domain = punycode_domain(text)
    labels = domain.split(".")
    if len(labels) < 2 or not domain.isascii():
        raise ValueError(f"'{value}' is not a domain with a name and an ending, like example.com")
    for label in labels:
        if len(label) > MAX_LABEL_CHARS or not _LABEL.fullmatch(label):
            raise ValueError(f"'{value}' is not a valid domain")
    return domain


def normalize_address(value) -> str:
    """`local@domain` in lowercase with a punycode domain. ValueError when it is not one plain address."""
    text = str(value).strip()
    if len(text) > MAX_ADDRESS_CHARS:
        raise ValueError("the address is too long")
    local, at, domain = text.rpartition("@")
    problem = not at or not local or len(local) > MAX_LOCAL_CHARS or _BAD_LOCAL.search(local)
    if problem or "@" in local or any(unicodedata.category(ch) == "Cf" for ch in local):
        raise ValueError(f"'{value}' is not a plain address like name@example.com")
    return local.casefold() + "@" + normalize_domain(domain)


def sender_domain(sender) -> str:
    """Domain of the one address in a From value; "" when there is none or when it is ambiguous."""
    if not isinstance(sender, str):
        return ""
    return address_domain(sender[:MAX_SENDER_CHARS])


def sender_address(sender) -> str:
    """The one address of a From value, normalized; "" when none, ambiguous or malformed."""
    if not isinstance(sender, str):
        return ""
    text = sender[:MAX_SENDER_CHARS]
    if not address_domain(text):
        return ""
    parsed = read_mailbox(text)
    if parsed is None:  # cannot happen after address_domain read it, but never raise on content
        return ""
    address = parsed[1]
    if "@" not in address:
        found = _ANGLE.search(text)
        address = found.group(1) if found else text
    try:
        return normalize_address(address)
    except ValueError:
        return ""


def domain_suffixes(domain: str) -> list[str]:
    """`a.b.example.com` -> [a.b.example.com, b.example.com, example.com]; [] for a malformed domain."""
    text = punycode_domain(domain) if isinstance(domain, str) else ""
    labels = text.split(".")
    if not text.isascii() or len(text) > MAX_DOMAIN_CHARS or len(labels) < 2:
        return []
    if any(not label or len(label) > MAX_LABEL_CHARS for label in labels):
        return []
    return [".".join(labels[start:]) for start in range(len(labels) - 1)]


def domain_listed(domain: str, listed) -> bool:
    """True when `domain` equals a listed domain or is a subdomain of one (whole labels only)."""
    return any(suffix in listed for suffix in domain_suffixes(domain))


def addressed_to(c, account_email: str) -> bool:
    """True when the account's address is one of the To addresses of the candidate `c` (case does not matter)."""
    try:
        mine = normalize_address(account_email)
    except ValueError:
        return False
    for value in c.header_values("to"):
        for _name, address in (read_mailboxes(value) or [])[:MAX_TO_ADDRESSES]:  # unreadable value: no addresses
            try:
                if normalize_address(address) == mine:
                    return True
            except ValueError:
                continue
    return False
