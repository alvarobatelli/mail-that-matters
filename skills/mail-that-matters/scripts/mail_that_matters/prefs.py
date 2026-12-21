"""The user's own rules: preferences.txt (important/ignore rules) and important-senders.txt.

preferences.txt, one rule per line (a `#` line is a comment):
    important from:boss@example.com
    ignore domain:news.example.org
    ignore subject:"weekly digest"
important-senders.txt, one address or `@domain` per line. Other programs may write to this file, so it is read
tolerantly (BOM, CRLF, bad lines skipped) and an add only appends.

Domains match by whole labels (a rule for `gov.br` also covers `receita.fazenda.gov.br`), and a subject rule
matches whole words after folding accents and case. See `matching`.
"""
import re
from dataclasses import dataclass

from . import listfiles, matching
from .paths import config_dir

VERBS = ("important", "ignore")
FIELDS = ("from", "domain", "subject")

MAX_PREF_LINES = 5000
MAX_PREF_LINE_CHARS = 1024
MAX_PREF_BYTES = 262_144
MAX_IMPORTANT_LINES = 10_000
MAX_IMPORTANT_LINE_CHARS = 320
MAX_IMPORTANT_BYTES = 1_048_576

_PREFS_LOCK = "preferences"
_IMPORTANT_LOCK = "important-senders"
_RULE = re.compile(r'(important|ignore)\s+(from|domain|subject):(?:"([^"]*)"|(\S+))\s*(?:#.*)?',
                   re.IGNORECASE)
_SYNTAX = ('A rule looks like: important|ignore from:<address> | domain:<domain> | subject:<words>. '
           'Put values with spaces in "quotes".')


@dataclass
class Rule:
    verb: str
    field: str
    value: str
    line_no: int


def _prefs_path():
    return config_dir() / "preferences.txt"


def _important_path():
    return config_dir() / "important-senders.txt"


def _is_blank_or_comment(text: str) -> bool:
    return not text or text.startswith("#")


def _rule_value(field: str, raw: str) -> str:
    if '"' in raw:
        raise ValueError("A value cannot contain a quote mark.")
    if field == "from":
        return matching.normalize_address(raw)
    if field == "domain":
        return matching.normalize_domain(raw.lstrip("@"))
    words = matching.phrase_words(raw)
    if not words or len(words) > matching.MAX_PHRASE_WORDS or len(raw) > matching.MAX_PHRASE_CHARS:
        raise ValueError(f"A subject needs 1 to {matching.MAX_PHRASE_WORDS} words with letters or digits.")
    return " ".join(raw.split())


def parse_rule(text: str, line_no: int = 0) -> Rule:
    """Read one rule line. ValueError says what is wrong, in plain words."""
    text = str(text).strip()
    if len(text) > MAX_PREF_LINE_CHARS:
        raise ValueError("The rule is too long.")
    found = _RULE.fullmatch(text)
    if not found:
        raise ValueError(_SYNTAX)
    verb, field, quoted, bare = found.groups()
    if quoted is None and bare.startswith('"'):
        raise ValueError(_SYNTAX)
    value = _rule_value(field.lower(), quoted if quoted is not None else bare)
    return Rule(verb.lower(), field.lower(), value, line_no)


def format_rule(rule: Rule) -> str:
    value = f'"{rule.value}"' if re.search(r"\s", rule.value) else rule.value
    return f"{rule.verb} {rule.field}:{value}"


def load_rules_with_warnings() -> tuple[list[Rule], list[tuple[int, str]]]:
    """Every readable rule, and (line number, problem) for each line that could not be read. Never raises
    on file content."""
    lines = listfiles.read_lines(_prefs_path(), MAX_PREF_BYTES)
    rules, warnings = [], []
    for number, raw in enumerate(lines[:MAX_PREF_LINES], start=1):
        text = raw.strip()
        if _is_blank_or_comment(text):
            continue
        try:
            rules.append(parse_rule(text, number))
        except ValueError as exc:
            warnings.append((number, str(exc)))
    if len(lines) > MAX_PREF_LINES:
        warnings.append((MAX_PREF_LINES + 1, f"Only the first {MAX_PREF_LINES} lines are read."))
    return rules, warnings


def load_rules() -> list[Rule]:
    return load_rules_with_warnings()[0]


def add_rule(text: str) -> Rule:
    """Validate and append one rule; returns it with its line number. ValueError for a bad rule."""
    rule = parse_rule(text)
    with listfiles.locked(_PREFS_LOCK):
        lines = listfiles.read_lines(_prefs_path(), MAX_PREF_BYTES, strict=True)
        if len(lines) >= MAX_PREF_LINES:
            raise ValueError(f"preferences.txt already has {MAX_PREF_LINES} lines.")
        listfiles.append_line(_prefs_path(), format_rule(rule))
    rule.line_no = len(lines) + 1
    return rule


def remove_rule(line_no: int) -> Rule:
    """Delete the rule on this file line (the number `list` shows). ValueError when it is not a rule."""
    removed: list[Rule] = []

    def transform(lines: list[str]):
        if not isinstance(line_no, int) or not 1 <= line_no <= len(lines):
            raise ValueError(f"There is no line {line_no} in preferences.txt.")
        text = lines[line_no - 1].strip()
        if _is_blank_or_comment(text):
            raise ValueError(f"Line {line_no} is not a rule.")
        try:
            removed.append(parse_rule(text, line_no))
        except ValueError:
            raise ValueError(f"Line {line_no} is not a readable rule. Edit the file by hand.") from None
        return lines[:line_no - 1] + lines[line_no:]

    with listfiles.locked(_PREFS_LOCK):
        listfiles.rewrite_with(_prefs_path(), transform, MAX_PREF_BYTES)
    return removed[-1]


def rule_matches(rule: Rule, sender: str, subject: str) -> bool:
    """Does this rule's condition hold for the message? Never raises."""
    if rule.field == "from":
        return matching.sender_address(sender) == rule.value
    if rule.field == "domain":
        return matching.domain_listed(matching.sender_domain(sender), (rule.value,))
    index = matching.single_phrase_index(rule.value)
    return matching.has_phrase(matching.subject_tokens(subject), index)


def _important_entry(text: str) -> str:
    """Normalized entry: `local@domain` or `@domain`. ValueError when it is neither."""
    text = text.strip()
    if len(text) > MAX_IMPORTANT_LINE_CHARS:
        raise ValueError("The entry is too long.")
    if text.startswith("@"):
        return "@" + matching.normalize_domain(text[1:])
    return matching.normalize_address(text)


def _important_lines() -> list[str]:
    return listfiles.read_lines(_important_path(), MAX_IMPORTANT_BYTES)[:MAX_IMPORTANT_LINES]


def load_important() -> set[str]:
    """Normalized addresses and `@domain` entries. Bad lines are skipped, never raised on."""
    entries = set()
    for raw in _important_lines():
        text = raw.strip()
        if _is_blank_or_comment(text):
            continue
        try:
            entries.add(_important_entry(text))
        except ValueError:
            continue
    return entries


def add_important(addr: str) -> bool:
    """Append an address or `@domain`; False when it was already there. ValueError for a bad entry."""
    entry = _important_entry(str(addr))
    with listfiles.locked(_IMPORTANT_LOCK):
        if len(listfiles.read_lines(_important_path(), MAX_IMPORTANT_BYTES, strict=True)) >= MAX_IMPORTANT_LINES:
            raise ValueError(f"important-senders.txt already has {MAX_IMPORTANT_LINES} lines.")
        if entry in load_important():
            return False
        listfiles.append_line(_important_path(), entry)
    return True


def remove_important(addr: str) -> bool:
    """Delete every line for this address or `@domain`, keeping all other lines. False when none was there."""
    target = _important_entry(str(addr))

    def transform(lines: list[str]):
        kept = [line for line in lines if not _is_entry(line, target)]
        return kept if len(kept) != len(lines) else None

    with listfiles.locked(_IMPORTANT_LOCK):
        return listfiles.rewrite_with(_important_path(), transform, MAX_IMPORTANT_BYTES)


def _is_entry(line: str, target: str) -> bool:
    text = line.strip()
    if _is_blank_or_comment(text):
        return False
    try:
        return _important_entry(text) == target
    except ValueError:
        return False


def is_important_sender(sender: str, important: set[str] | None = None) -> bool:
    """True when the sender's address, or its domain or a parent domain as `@domain`, is listed."""
    entries = load_important() if important is None else important
    address = matching.sender_address(sender)
    if not address:
        return False
    if address in entries:
        return True
    domain = address.rpartition("@")[2]
    return any("@" + suffix in entries for suffix in matching.domain_suffixes(domain))
