"""Hides one-time codes and password-reset links in text before the AI reads it.

A code is 4 to 8 digits (also written in groups split by spaces, tabs, line breaks or dashes, `482 913`, or with a letter and a dash,
`G-123456`) standing within NEAR characters of a word that talks about codes (before or after it). A reset link
is a web address whose own text, or the 120 characters before it or the 60 after it, talk about a password
reset. Both are replaced by a marker. The work is linear in the text and the text is cut at MAX_CHARS first.
"""
import re
from bisect import bisect_right
from urllib.parse import unquote

CODE_HIDDEN = "[code hidden]"
LINK_HIDDEN = "[link hidden]"
MAX_CHARS = 250_000
NEAR = 40
LINK_BEFORE = 120
LINK_AFTER = 60

_LETTER = r"[^\W\d_]"
_KEYWORD = re.compile(
    rf"(?<!{_LETTER})(?:codes?|c[oó]digos?|otp|verification|verifica[cç][aã]o|2fa|pins?|tokens?|one[- ]time"
    rf"|passcodes?)(?!{_LETTER})",
    re.IGNORECASE,
)
# Groups of digits may be split by a short run of spaces, tabs, line breaks or dashes (at most 4 characters).
_CODE = re.compile(r"(?<![\d.,])(?:[A-Za-z]-)?(?:\d{4,8}|\d{2,4}(?:[\s-]{1,4}\d{2,4}){1,3})(?!\d)")
_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"'`]+", re.IGNORECASE)
_RESET = re.compile(r"reset|redefin|password|passwd|senha", re.IGNORECASE)


def _digits(text: str) -> int:
    return sum(char.isdigit() for char in text)


def _code_spans(text: str) -> list[tuple[int, int]]:
    """The code-looking runs that stand near a code word."""
    keywords = [match.span() for match in _KEYWORD.finditer(text)]
    if not keywords:
        return []
    starts = [start for start, _ in keywords]
    spans = []
    for match in _CODE.finditer(text):
        start, end = match.span()
        if not 4 <= _digits(match.group(0)) <= 8:
            continue
        # The last keyword that starts before this run's end plus NEAR is the closest one that can be near.
        found = bisect_right(starts, end + NEAR) - 1
        if found >= 0 and start - keywords[found][1] <= NEAR:
            spans.append((start, end))
    return spans


def is_reset_text(text: str) -> bool:
    """True when `text` talks about resetting a password (a link text such as "Reset your password")."""
    return isinstance(text, str) and _RESET.search(unquote(text[:MAX_CHARS])) is not None


def _link_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    for match in _URL.finditer(text):
        start, end = match.span()
        around = text[max(0, start - LINK_BEFORE):end + LINK_AFTER]
        if is_reset_text(around):
            spans.append((start, end))
    return spans


def mask(text: str) -> tuple[str, bool]:
    """`text` with codes and reset links replaced, and whether anything was replaced. Never raises."""
    if not isinstance(text, str) or not text:
        return "", False
    text = text[:MAX_CHARS]
    merged = sorted([(start, end, LINK_HIDDEN) for start, end in _link_spans(text)]
                    + [(start, end, CODE_HIDDEN) for start, end in _code_spans(text)])
    out, cursor = [], 0
    for start, end, marker in merged:
        if start < cursor:  # inside or overlapping what was already replaced
            continue
        out.append(text[cursor:start])
        out.append(marker)
        cursor = end
    out.append(text[cursor:])
    return "".join(out), bool(merged)
