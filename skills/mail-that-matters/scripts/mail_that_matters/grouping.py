"""Group candidates so one line can stand for several messages, without ever hiding a warning.

Three kinds of merge, tried in this order:
  duplicate  the same message seen twice: same Message-ID *and* same sender address
  thread     References / In-Reply-To links (any account), or the same subject once `Re:`/`Fwd:` is taken off
             (same account only, and only when one side carries such a prefix)
  repeated   the same notice again and again: same sender (its domain, or its address at a shared mail provider),
             same pack rule, same sender verdict

A suspicious message is never merged with a message that is not: a forged copy can neither hide inside a
group of good mail nor hide it. Work is linear in the number of candidates (every header read is capped).
"""
import re
from dataclasses import dataclass
from typing import NamedTuple

from . import jev_policy, matching
from .model import Candidate

MAX_IDS = 64
KIND_ORDER = ("thread", "repeated", "duplicate")  # which kind names a group that was joined in several ways
# Providers whose domain is shared by unrelated people: there the sender is the whole address, not the domain.
SHARED_MAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com",
    "me.com", "aol.com", "proton.me", "protonmail.com", "gmx.com", "gmx.net", "mail.com", "yandex.com",
    "uol.com.br", "bol.com.br", "terra.com.br",
})

_ID = re.compile(r"<([^<>\s]{1,255})>")
_PREFIX = re.compile(r"(?:\s*(?:re|fwd?|res|enc|aw|rv)\s*:)+\s*", re.IGNORECASE)


@dataclass
class Group:
    """Messages shown as one line. `lead` is the one with the highest score (the first of them on a tie)."""

    lead: Candidate
    members: list[Candidate]  # in input order, the lead included
    kind: str  # "single", "duplicate", "thread" or "repeated"

    @property
    def count(self) -> int:
        return len(self.members)

    @property
    def accounts(self) -> int:
        return len({member.account for member in self.members})


class _Info(NamedTuple):
    account: str
    msg_id: str
    refs: tuple[str, ...]
    sender: str
    sender_key: str
    status: str
    suspicious: bool
    subject_key: str
    prefixed: bool
    pack_rules: tuple[str, ...]


class _Sets:
    """Union-find over candidate positions that remembers how each set was joined."""

    def __init__(self, size: int):
        self.parent = list(range(size))
        self.kinds: list[set[str]] = [set() for _ in range(size)]

    def find(self, item: int) -> int:
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != root:
            self.parent[item], item = root, self.parent[item]
        return root

    def union(self, one: int, other: int, kind: str) -> None:
        one, other = self.find(one), self.find(other)
        if one != other:
            self.parent[other] = one
            self.kinds[one] |= self.kinds[other] | {kind}


def _ids(text: str) -> list[str]:
    return _ID.findall(text)[:MAX_IDS]


def _message_id(c: Candidate) -> str:
    found = _ids(c.header("message-id"))
    return found[0] if found else ""


def _reference_ids(c: Candidate, own: str) -> tuple[str, ...]:
    wanted = _ids(c.header("in-reply-to")) + _ids(c.header("references"))
    return tuple(dict.fromkeys(item for item in wanted if item != own))[:MAX_IDS]


def _subject_key(subject: str) -> tuple[str, bool]:
    """The subject as folded words without any reply/forward prefix, and whether it had one."""
    found = _PREFIX.match(subject)
    rest = subject[found.end():] if found else subject
    return " ".join(matching.subject_tokens(rest)), bool(found)


def _sender_key(sender: str) -> str:
    """Who a repeated notice comes from: the full sender domain, or the full address at a shared mail provider.
    "" (never grouped) when the sender cannot be read."""
    domain = matching.sender_domain(sender)
    if matching.domain_listed(domain, SHARED_MAIL_DOMAINS):
        return matching.sender_address(sender)
    return domain


def _jev_isolated(c: Candidate) -> bool:
    """A message the optional Jev pass flagged as speaking to an AI, or rescued from the dropped ones, stays a line
    of its own. Jev may change a verdict or bring a header-only notice back, and that must never merge lines (a ref
    or a local alert would vanish) or put the notice in front of a real message as the lead."""
    return (c.verdict is not None and jev_policy.REASON_INSTRUCTIONS in c.verdict.reasons) \
        or jev_policy.SIGNAL_PROBLEM_NOTICE in c.signals


def _info(c: Candidate) -> _Info:
    if c.unreadable or _jev_isolated(c):  # nothing about it can be trusted, so nothing links it: a line of its own
        return _Info(c.account, "", (), "", "", "", True, "", False, ())
    own = _message_id(c)
    key, prefixed = _subject_key(c.subject)
    status = str(c.verdict.status) if c.verdict is not None else ""
    pack_rules = tuple(sorted(name for name in c.signals if name.startswith("pack:")))
    return _Info(c.account, own, _reference_ids(c, own), matching.sender_address(c.sender),
                 _sender_key(c.sender), status, status == "suspicious",
                 key, prefixed, pack_rules)


def _link_duplicates(infos: list[_Info], sets: _Sets) -> None:
    first: dict[tuple, int] = {}
    for position, info in enumerate(infos):
        if info.msg_id and info.sender:  # without both there is nothing to say it is the same message
            other = first.setdefault((info.msg_id, info.sender, info.suspicious), position)
            if other != position:
                sets.union(other, position, "duplicate")


def _link_references(infos: list[_Info], sets: _Sets) -> None:
    """Join a message to the one it answers, or, when that one is not here, to the others answering it too."""
    owner: dict[tuple, int] = {}
    for position, info in enumerate(infos):
        if info.msg_id:
            owner.setdefault((info.suspicious, info.msg_id), position)
    waiting: dict[tuple, int] = {}
    for position, info in enumerate(infos):
        for ref in info.refs:
            key = (info.suspicious, ref)
            other = owner.get(key)
            if other is None:
                other = waiting.setdefault(key, position)
            if other != position:
                sets.union(other, position, "thread")


def _link_subjects(infos: list[_Info], sets: _Sets) -> None:
    """Same account, same subject: join every `Re:`/`Fwd:` message to the first plain one and to each other."""
    plain: dict[tuple, int] = {}
    prefixed: dict[tuple, int] = {}
    for position, info in enumerate(infos):
        if info.subject_key:
            where = prefixed if info.prefixed else plain
            where.setdefault((info.account, info.suspicious, info.subject_key), position)
    for position, info in enumerate(infos):
        key = (info.account, info.suspicious, info.subject_key)
        if info.prefixed and info.subject_key:
            for other in (prefixed[key], plain.get(key)):
                if other is not None and other != position:
                    sets.union(other, position, "thread")


def _link_repeated(infos: list[_Info], sets: _Sets) -> None:
    first: dict[tuple, int] = {}
    for position, info in enumerate(infos):
        if info.sender_key and info.pack_rules:
            other = first.setdefault((info.sender_key, info.pack_rules, info.status), position)
            if other != position:
                sets.union(other, position, "repeated")


def _kind(members: list[Candidate], kinds: set[str]) -> str:
    if len(members) == 1:
        return "single"
    return next((kind for kind in KIND_ORDER if kind in kinds), "duplicate")


def group(cands: list[Candidate]) -> list[Group]:
    """Fold `cands` into groups, in the order their first member appears. Needs `signals` filled in (by `score`)
    to find repeated notices. Each candidate lands in exactly one group."""
    infos = [_info(c) for c in cands]
    sets = _Sets(len(cands))
    for link in (_link_duplicates, _link_references, _link_subjects, _link_repeated):
        link(infos, sets)
    by_root: dict[int, list[Candidate]] = {}
    for position, cand in enumerate(cands):
        by_root.setdefault(sets.find(position), []).append(cand)
    return [Group(max(members, key=lambda member: member.score), members, _kind(members, sets.kinds[root]))
            for root, members in by_root.items()]
