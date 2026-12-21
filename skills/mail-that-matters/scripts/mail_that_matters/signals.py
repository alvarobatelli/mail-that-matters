"""Stage 2: how much a message matters. `score` adds up named signals and says which ones fired.

Each signal counts once: a pack rule adds its own weight, each keyword group adds its weight, and so on.
A suspicious sender does not lower the score; the sender verdict is shown next to it, never subtracted.
"""
from . import matching
from .domains import read_mailboxes
from .model import Candidate
from .packs import Pack, match as match_pack
from .prefs import Rule, is_important_sender, rule_matches

IMPORTANT_SENDER = 5
PREF_IMPORTANT = 5
REPLY_TO_YOU = 3
KEYWORD_BLOCK = 3
KEYWORD_DEADLINE = 2
KEYWORD_MONEY = 2
IMPORTANT_THRESHOLD = 3

MAX_TO_ADDRESSES = 200

DEADLINE_WORDS = ("due", "deadline", "until", "vence", "prazo", "até amanhã")
MONEY_WORDS = ("invoice", "payment", "fatura", "pagamento", "boleto", "pix", "transferência")
BLOCK_WORDS = ("suspended", "blocked", "locked", "suspensa", "bloqueada")

_KEYWORD_GROUPS = (
    ("deadline", KEYWORD_DEADLINE, matching.build_index(DEADLINE_WORDS)),
    ("money", KEYWORD_MONEY, matching.build_index(MONEY_WORDS)),
    ("block", KEYWORD_BLOCK, matching.build_index(BLOCK_WORDS)),
)


def _keyword_signals(c: Candidate) -> list[tuple[str, int]]:
    """The keyword groups found in the subject or the visible body text, each once."""
    subject_words = matching.subject_tokens(c.subject)
    body_words = matching.body_tokens(c.body_text)
    return [(f"keyword:{name}", weight) for name, weight, index in _KEYWORD_GROUPS
            if matching.has_phrase(subject_words, index) or matching.has_phrase(body_words, index)]


def _addressed_to(c: Candidate, account_email: str) -> bool:
    """True when the account's address is one of the To addresses (case does not matter)."""
    try:
        mine = matching.normalize_address(account_email)
    except ValueError:
        return False
    for value in c.header_values("to"):
        for _name, address in (read_mailboxes(value) or [])[:MAX_TO_ADDRESSES]:  # unreadable value: no addresses
            try:
                if matching.normalize_address(address) == mine:
                    return True
            except ValueError:
                continue
    return False


def _pack_signals(c: Candidate, packs: list[Pack]) -> list[tuple[str, int]]:
    found = []
    for pack in packs:
        hits = set(match_pack(pack, c.sender, c.subject, c.body_text))
        found += [(f"pack:{pack.name}/{rule.id}", rule.weight) for rule in pack.rules if rule.id in hits]
    return found


def score(c: Candidate, *, important: set[str], rules: list[Rule], packs: list[Pack],
          account_email: str) -> tuple[int, list[str]]:
    """(score, signals) of `c`, for example `(5, ["pack:google-ads/payment-declined"])`. Never raises on content."""
    found: dict[str, int] = {}  # a signal counts once, however many times it fires
    sender, subject = c.sender, c.subject
    if is_important_sender(sender, important):
        found["important_sender"] = IMPORTANT_SENDER
    if any(rule.verb == "important" and rule_matches(rule, sender, subject) for rule in rules):
        found["preference:important"] = PREF_IMPORTANT
    found.update(_pack_signals(c, packs))
    if c.header("in-reply-to") and _addressed_to(c, account_email):
        found["reply_to_you"] = REPLY_TO_YOU
    found.update(_keyword_signals(c))
    return sum(found.values()), list(found)
