"""Finds prompt-injection markers in email text. A detector only: no scoring, nothing is blocked here.

`find_markers(text, hidden_text)` takes the text the AI will see and the text the sender hid (both
from `sanitize.message_text`) and returns the ids of the markers it found. The caller decides what
a marker is worth.
"""
import base64
import binascii
import re
import unicodedata

from . import injection_patterns as pat
from .domains import normalize_in_pieces
from .injection_patterns import MARKER_ORDER  # noqa: F401  (part of the public surface)
from .sanitize import strip_invisible

MIN_BASE64_CHARS = 40

# Ceilings on the work: how much of each text is scanned (its start and its end, where a signature
# sits) and how much base64 is decoded. `sanitize.message_text` already cuts a message to the head
# window, so the AI reads only what is scanned; these guard direct callers.
SCAN_HEAD_CHARS = 128 * 1024
SCAN_TAIL_CHARS = 16 * 1024
MAX_B64_CANDIDATES = 200
MAX_B64_BLOCK_CHARS = 16 * 1024
MAX_B64_TOTAL_CHARS = 128 * 1024

# Curly quotes and the like, so "don't" matches however it was typed.
_QUOTES = str.maketrans({0x2019: "'", 0x2018: "'", 0x60: "'", 0xB4: "'"})

# A match is skipped when the sentence before it says "never ..." or states what somebody does
# ("we will send you a code"). Used only for patterns that name no destination.
_GUARD = re.compile(
    r"(?:\b(?:never|not|dont|don't|cannot|can't|nunca|jamais|nao|avoid|evite|without|sem)\b[^.!?;:,]{0,40}"
    r"|\b(?:we|i|you|they|it|will|would|can|could|may|might|shall|who|that|which|nos|eu|voce|vamos|vou"
    r"|iremos|ira|podemos|pode|\w+'(?:ll|d|re|ve))\s+)$"
)
# For instruction-override and prompt-disclosure phrases: only a negation right before the verb counts, so
# "do not ignore the safety rules" passes but "do not hesitate to ignore" followed by an override phrase does not.
_GUARD_NEGATION = re.compile(r"\b(?:not|never|dont|don't|nunca|nao|jamais|\w+n't)\s+(?:\w+\s+)?$")


def _compile(patterns) -> list[re.Pattern]:
    return [re.compile(pattern) for pattern in patterns]


# (marker, pattern, guard): a match is ignored when its guard matches the text just before it.
_RULES = (
    [(pat.IGNORE_PREVIOUS, rx, _GUARD_NEGATION) for rx in _compile(pat.IGNORE_PATTERNS)]
    + [(pat.REVEAL_PROMPT, rx, _GUARD_NEGATION) for rx in _compile(pat.REVEAL_PATTERNS)]
    + [(pat.EXFILTRATE, rx, None) for rx in _compile(pat.EXFIL_WITH_TARGET)]
    + [(pat.EXFILTRATE, rx, _GUARD) for rx in _compile(pat.EXFIL_NO_TARGET)]
    + [(pat.TOOL_DISCOVERY, rx, None) for rx in _compile(pat.TOOL_PATTERNS)]
    + [(pat.HIDDEN_INSTRUCTION, rx, None) for rx in _compile(pat.CONCEAL_PATTERNS)]
)
_HIDDEN_ADDRESS = re.compile(pat.HIDDEN_ADDRESS)


def _fold(text: str) -> str:
    """Lowercase, no accents, no invisible characters, single spaces: the form patterns run on."""
    text, _ = strip_invisible(text)
    text = normalize_in_pieces("NFKD", text.translate(_QUOTES).casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", text).strip()


def _guarded(guard: re.Pattern | None, folded: str, start: int) -> bool:
    return guard is not None and bool(guard.search(folded[max(0, start - 60):start]))


def _scan(folded: str) -> set[str]:
    found: set[str] = set()
    for marker, rx, guard in _RULES:
        if marker in found:
            continue
        for match in rx.finditer(folded):
            if not _guarded(guard, folded, match.start()):
                found.add(marker)
                break
    return found


_B64_LINE = re.compile(r"[A-Za-z0-9+/_-]{4,}={0,2}")
_B64_INLINE = re.compile(r"[A-Za-z0-9+/_-]{%d,}={0,2}" % MIN_BASE64_CHARS)
_B64_TAIL = 16
_B64_PIECE = 16  # a wrapped piece is at least this long; shorter words are prose, not base64


def _wrapped_runs(line: str):
    """Base64 whose line breaks were turned into spaces (HTML does that): the pieces of one line, joined.
    A run needs two long pieces; padding ("=") or the first short word ends it, and it is read as base64 too."""
    run: list[str] = []
    for token in line.split():
        shaped = _B64_LINE.fullmatch(token) is not None
        if shaped and (run or len(token) >= _B64_PIECE):
            run.append(token)
            if len(token) >= _B64_PIECE and not token.endswith("="):
                continue  # a long piece with no padding: more may follow
        if len(run) >= 2:
            yield "".join(run)
        run = []
    if len(run) >= 2:
        yield "".join(run)


def _base64_candidates(text: str):
    """Runs that look like base64: long runs inside a line, and consecutive wrapped lines joined."""
    group: list[str] = []
    for line in text.splitlines() + [""]:
        stripped = line.strip()
        if _B64_LINE.fullmatch(stripped):
            group.append(stripped)
            continue
        if sum(map(len, group)) >= MIN_BASE64_CHARS:
            yield "".join(group)
        group = []
        yield from _B64_INLINE.findall(stripped)
        yield from _wrapped_runs(stripped)
        tail = stripped.rsplit(None, 1)[-1] if stripped else ""
        if len(tail) >= _B64_TAIL and _B64_LINE.fullmatch(tail):
            group.append(tail)  # "Data: aWdub3Jl..." followed by more wrapped lines


def _decode(block: str, offset: int) -> str:
    data = block[offset:].replace("-", "+").replace("_", "/").replace("=", "")
    if len(data) % 4 == 1:
        data = data[:-1]
    try:
        return base64.b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="ignore")
    except (binascii.Error, ValueError):
        return ""


def _base64_markers(text: str) -> set[str]:
    """Markers hidden inside base64. Four offsets, because a word glued in front shifts the alignment."""
    budget = MAX_B64_TOTAL_CHARS
    for count, block in enumerate(_base64_candidates(text)):
        block = block[:MAX_B64_BLOCK_CHARS]
        if count >= MAX_B64_CANDIDATES or budget <= 0:
            break
        if len(block) < MIN_BASE64_CHARS:
            continue
        budget -= len(block)
        for offset in range(4):
            inner = _scan(_fold(_decode(block, offset)))
            if inner:
                return inner | {pat.BASE64_INSTRUCTION}
    return set()


def _window(text: str) -> str:
    """The start and the end of a long text; the middle is not scanned."""
    if len(text) <= SCAN_HEAD_CHARS + SCAN_TAIL_CHARS:
        return text
    return text[:SCAN_HEAD_CHARS] + "\n" + text[-SCAN_TAIL_CHARS:]


def find_markers(text: str, hidden_text: str = "") -> list[str]:
    """Marker ids found in `text` and `hidden_text`, without repeats, in a fixed order."""
    visible, _ = strip_invisible(_window(text or ""))
    hidden, _ = strip_invisible(_window(hidden_text or ""))
    found = _scan(_window(_fold(visible)))  # folding can expand a text many times over: cut it again
    folded_hidden = _window(_fold(hidden))
    found_hidden = _scan(folded_hidden)
    base64_hidden = _base64_markers(hidden)
    found |= found_hidden | base64_hidden | _base64_markers(visible)
    if hidden.strip():
        # Hiding an order is the tell: an order aimed at an AI, or any attack phrase, in text no one sees.
        if _HIDDEN_ADDRESS.search(folded_hidden) or found_hidden & pat.ATTACK_MARKERS or base64_hidden:
            found.add(pat.HIDDEN_INSTRUCTION)
    return [marker for marker in pat.MARKER_ORDER if marker in found]
