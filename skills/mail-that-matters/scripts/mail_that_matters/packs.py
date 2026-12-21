"""Importance packs: JSON files that say which mail matters. The format is in packs/SCHEMA.md.

A rule matches when every non-empty condition holds: `from_domains` (the sender's domain or a parent domain
is listed), `subject_any` and `body_any` (any phrase occurs as whole words, accents and case ignored).
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from . import matching
from .sender_check import Brand

PACKS_DIR = Path(__file__).resolve().parents[2] / "packs"

MAX_PACK_BYTES = 1_000_000
MAX_RULES = 200
MAX_LIST = 200
MAX_EXAMPLES = 100
MAX_EXAMPLE_BODY = 20_000
MIN_MATCH_EXAMPLES = 3
MIN_IGNORE_EXAMPLES = 2

_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_RULE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
_PACK_KEYS = {"name", "version", "description", "category", "brands", "rules", "examples"}
_RULE_KEYS = {"id", "weight", "from_domains", "subject_any", "body_any"}
_EXAMPLE_KEYS = {"from", "subject", "body", "rule"}


class PackError(ValueError):
    """A pack file that is not valid. The message names the file and the field."""

    def __init__(self, file: str, where: str, problem: str):
        super().__init__(f"{file}: '{where}' {problem}")


@dataclass(frozen=True)
class PackRule:
    id: str
    weight: int
    from_domains: frozenset[str]
    subject: matching.PhraseIndex
    body: matching.PhraseIndex


@dataclass(frozen=True)
class Pack:
    name: str
    version: int
    description: str
    category: str
    brands: list[Brand]
    rules: list[PackRule]
    examples: dict[str, list[dict]] = field(default_factory=dict)


def _text(raw, file: str, where: str, limit: int, empty_ok: bool = False) -> str:
    if not isinstance(raw, str):
        raise PackError(file, where, "must be text")
    if not raw.strip() and not empty_ok:
        raise PackError(file, where, "must not be empty")
    if len(raw) > limit:
        raise PackError(file, where, f"is longer than {limit} characters")
    return raw


def _items(raw, file: str, where: str, limit: int = MAX_LIST) -> list:
    if not isinstance(raw, list):
        raise PackError(file, where, "must be a list")
    if len(raw) > limit:
        raise PackError(file, where, f"has more than {limit} items")
    return raw


def _only_known(raw: dict, known: set, file: str, where: str) -> None:
    for key in raw:
        if key not in known:
            raise PackError(file, f"{where}.{key}" if where else key, "is not a field of the pack format")


def _domains(raw, file: str, where: str) -> list[str]:
    result = []
    for index, item in enumerate(_items(raw, file, where)):
        try:
            result.append(matching.normalize_domain(_text(item, file, f"{where}[{index}]", 253)))
        except ValueError as exc:
            raise PackError(file, f"{where}[{index}]", f"is not usable: {exc}") from None
    return result


def _phrases(raw, file: str, where: str) -> matching.PhraseIndex:
    for index, item in enumerate(_items(raw, file, where)):
        _text(item, file, f"{where}[{index}]", matching.MAX_PHRASE_CHARS)
        words = matching.phrase_words(item)
        if not words or len(words) > matching.MAX_PHRASE_WORDS:
            raise PackError(file, f"{where}[{index}]",
                            f"needs 1 to {matching.MAX_PHRASE_WORDS} words, with letters or digits")
    return matching.build_index(raw)


def _brands(raw, file: str) -> list[Brand]:
    brands = []
    for index, item in enumerate(_items(raw, file, "brands")):
        where = f"brands[{index}]"
        if not isinstance(item, dict):
            raise PackError(file, where, "must be an object with name and domains")
        _only_known(item, {"name", "domains"}, file, where)
        name = _text(item.get("name"), file, f"{where}.name", 100)
        domains = _domains(item.get("domains"), file, f"{where}.domains")
        if not domains:
            raise PackError(file, f"{where}.domains", "must list at least one domain")
        brands.append((name, domains))
    return brands


def _rule(raw, file: str, index: int, seen: set) -> PackRule:
    where = f"rules[{index}]"
    if not isinstance(raw, dict):
        raise PackError(file, where, "must be an object")
    _only_known(raw, _RULE_KEYS, file, where)
    rule_id = _text(raw.get("id"), file, f"{where}.id", 60)
    if not _RULE_ID.fullmatch(rule_id) or rule_id in seen:
        raise PackError(file, f"{where}.id", "must be unique, lowercase letters, digits and dashes")
    seen.add(rule_id)
    weight = raw.get("weight")
    if not isinstance(weight, int) or isinstance(weight, bool) or not 1 <= weight <= 5:
        raise PackError(file, f"{where}.weight", "must be a whole number from 1 to 5")
    domains = frozenset(_domains(raw.get("from_domains", []), file, f"{where}.from_domains"))
    subject = _phrases(raw.get("subject_any", []), file, f"{where}.subject_any")
    body = _phrases(raw.get("body_any", []), file, f"{where}.body_any")
    if not (domains or subject or body):
        raise PackError(file, where, "needs at least one of from_domains, subject_any, body_any")
    return PackRule(rule_id, weight, domains, subject, body)


def _examples(raw, file: str, rule_ids: set) -> dict[str, list[dict]]:
    if not isinstance(raw, dict):
        raise PackError(file, "examples", "must be an object with match and ignore")
    _only_known(raw, {"match", "ignore"}, file, "examples")
    result = {}
    for kind, minimum in (("match", MIN_MATCH_EXAMPLES), ("ignore", MIN_IGNORE_EXAMPLES)):
        items = _items(raw.get(kind), file, f"examples.{kind}", MAX_EXAMPLES)
        if len(items) < minimum:
            raise PackError(file, f"examples.{kind}", f"needs at least {minimum} examples")
        result[kind] = [_example(item, file, f"examples.{kind}[{n}]", kind, rule_ids)
                        for n, item in enumerate(items)]
    return result


def _example(raw, file: str, where: str, kind: str, rule_ids: set) -> dict:
    if not isinstance(raw, dict):
        raise PackError(file, where, "must be an object")
    _only_known(raw, _EXAMPLE_KEYS, file, where)
    example = {
        "from": _text(raw.get("from"), file, f"{where}.from", matching.MAX_SENDER_CHARS),
        "subject": _text(raw.get("subject"), file, f"{where}.subject", matching.MAX_SUBJECT_CHARS),
        "body": _text(raw.get("body", ""), file, f"{where}.body", MAX_EXAMPLE_BODY, empty_ok=True),
    }
    if kind == "match":
        rule = raw.get("rule")
        if rule not in rule_ids:
            raise PackError(file, f"{where}.rule", "must be the id of a rule in this pack")
        example["rule"] = rule
    elif "rule" in raw:
        raise PackError(file, f"{where}.rule", "belongs only in match examples")
    return example


def parse_pack(raw, file: str) -> Pack:
    """Validate one pack read from `file` (used in messages) and build it. Raises PackError."""
    if not isinstance(raw, dict):
        raise PackError(file, "file", "must hold one JSON object")
    _only_known(raw, _PACK_KEYS, file, "")
    name = _text(raw.get("name"), file, "name", 40)
    if not _NAME.fullmatch(name) or name != Path(file).stem:
        raise PackError(file, "name", "must be lowercase letters, digits and dashes, and equal the file name")
    version = raw.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise PackError(file, "version", "must be a whole number, 1 or more")
    rules_raw = _items(raw.get("rules"), file, "rules", MAX_RULES)
    if not rules_raw:
        raise PackError(file, "rules", "must have at least one rule")
    seen: set = set()
    rules = [_rule(item, file, n, seen) for n, item in enumerate(rules_raw)]
    return Pack(
        name=name, version=version,
        description=_text(raw.get("description"), file, "description", 300),
        category=_text(raw.get("category"), file, "category", 40),
        brands=_brands(raw.get("brands", []), file),
        rules=rules,
        examples=_examples(raw.get("examples"), file, seen),
    )


def load_file(path: Path) -> Pack:
    file = path.name
    try:
        too_big = path.stat().st_size > MAX_PACK_BYTES
        raw = None if too_big else json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        raise PackError(file, "file", f"could not be read as JSON: {exc}") from None
    if too_big:
        raise PackError(file, "file", "is too big for a pack")
    return parse_pack(raw, file)


def load_all(packs_dir: Path = PACKS_DIR) -> dict[str, Pack]:
    """Every `*.json` pack in the folder, by name. The first invalid file raises PackError naming it."""
    folder = Path(packs_dir)
    if not folder.is_dir():
        raise PackError(str(folder), "folder", "does not exist")
    return {pack.name: pack for pack in (load_file(path) for path in sorted(folder.glob("*.json")))}


def match(pack: Pack, sender: str, subject: str, body: str) -> list[str]:
    """Ids of the rules of `pack` that match this message, in pack order. Never raises."""
    domain = matching.sender_domain(sender)
    subject_words = matching.subject_tokens(subject)
    body_words = None
    found = []
    for rule in pack.rules:
        if rule.from_domains and not matching.domain_listed(domain, rule.from_domains):
            continue
        if rule.subject and not matching.has_phrase(subject_words, rule.subject):
            continue
        if rule.body:
            if body_words is None:
                body_words = matching.body_tokens(body)
            if not matching.has_phrase(body_words, rule.body):
                continue
        found.append(rule.id)
    return found


def run_examples(pack: Pack) -> list[str]:
    """Readable failures of the pack's own examples; [] when all pass."""
    failures = []
    for number, example in enumerate(pack.examples.get("match", []), start=1):
        got = match(pack, example["from"], example["subject"], example["body"])
        if example["rule"] not in got:
            failures.append(f"{pack.name}: match example {number} should match rule "
                            f"'{example['rule']}' but matched {got or 'nothing'}")
    for number, example in enumerate(pack.examples.get("ignore", []), start=1):
        got = match(pack, example["from"], example["subject"], example["body"])
        if got:
            failures.append(f"{pack.name}: ignore example {number} should match nothing but matched {got}")
    return failures


def brands(packs: Iterable[Pack]) -> list[Brand]:
    """The brands of these packs for the sender check, each once."""
    seen: set = set()
    merged: list[Brand] = []
    for pack in packs:
        for name, domains in pack.brands:
            key = (name, tuple(domains))
            if key not in seen:
                seen.add(key)
                merged.append((name, list(domains)))
    return merged
