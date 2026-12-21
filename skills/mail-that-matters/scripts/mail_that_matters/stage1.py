"""Stage 1: cheap checks that drop mail nobody needs to read, before any body is fetched.

`drop_reason` returns why a message is dropped, or None to keep it. It never drops mail that matters: a sender
on the important list, a sender or subject the user marked `important`, or anything that matches an enabled
pack is kept even when the message looks like a newsletter, a no-reply notice or an `ignore` rule matches too.
"""
from . import matching
from .model import Candidate
from .packs import Pack, match as match_pack
from .prefs import Rule, is_important_sender, rule_matches

NO_REPLY_LOCAL_PARTS = frozenset({
    "noreply", "no-reply", "donotreply", "do-not-reply", "naoresponda", "nao-responda",
})
BULK_PRECEDENCE = frozenset({"bulk", "list"})
CATEGORY_REASONS = (("promotions", "promotions"), ("social", "social"))


def _is_newsletter(c: Candidate) -> bool:
    if c.header("list-unsubscribe") or c.header("list-id"):
        return True
    return c.header("precedence").partition(";")[0].strip().lower() in BULK_PRECEDENCE


def _is_no_reply(c: Candidate) -> bool:
    address = matching.sender_address(c.sender)
    local = address.partition("@")[0].partition("+")[0]
    return local in NO_REPLY_LOCAL_PARTS


def _is_auto(c: Candidate) -> bool:
    kind = c.header("auto-submitted").partition(";")[0].strip().lower()
    return bool(kind) and kind != "no"


def _category_reason(c: Candidate) -> str | None:
    wanted = {str(name).lower() for name in c.categories}
    for category, reason in CATEGORY_REASONS:
        if category in wanted:
            return reason
    return None


def _reason(c: Candidate, rules: list[Rule]) -> str | None:
    """The first drop reason that fits, in the order promotions, social, newsletter, no_reply, auto, preference."""
    reason = _category_reason(c)
    if reason:
        return reason
    for name, test in (("newsletter", _is_newsletter), ("no_reply", _is_no_reply), ("auto", _is_auto)):
        if test(c):
            return name
    sender, subject = c.sender, c.subject
    if any(rule.verb == "ignore" and rule_matches(rule, sender, subject) for rule in rules):
        return "preference"
    return None


def _protected(c: Candidate, important: set[str], rules: list[Rule], packs: list[Pack]) -> bool:
    """True when the message must never be dropped: important sender, `important` rule or an enabled pack."""
    sender, subject = c.sender, c.subject
    if is_important_sender(sender, important):
        return True
    if any(rule.verb == "important" and rule_matches(rule, sender, subject) for rule in rules):
        return True
    return any(match_pack(pack, sender, subject, c.body_text) for pack in packs)


def drop_reason(c: Candidate, *, important: set[str], rules: list[Rule], packs: list[Pack]) -> str | None:
    """Why `c` is dropped ("promotions", "social", "newsletter", "no_reply", "auto" or "preference"), or None.

    `packs` are the enabled packs; only they count. Spam is never read: only the account's own folders are.
    """
    reason = _reason(c, rules)
    if reason is None or _protected(c, important, rules, packs):
        return None
    return reason
