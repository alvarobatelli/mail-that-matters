"""What triage learns about one message: the sender and the subject from the headers (cheap, for every
message), then the body and the score (for the messages that stay).

Nothing here is ever shown to the AI directly; `handoff` turns a Candidate into output. A message the `email`
module cannot read stays in the list, marked `unreadable`, and is never dropped.
"""
import email
import email.policy
from dataclasses import dataclass, field
from email.header import decode_header, make_header
from email.message import EmailMessage

from . import auth_results, injection, packs, prefs, sanitize, sender_check, signals
from .backends.demo import DEMO_AUTHSERV_ID
from .config import Account, Config, authserv_ids_for
from .links import extract_links
from .model import Candidate
from .stage1 import drop_reason

MAX_RAW_BYTES = 8 * 1024 * 1024  # a message is read only up to here
HIDDEN_CONTENT_SIGNAL = "hidden_content"
INJECTION_SIGNAL = "injection"
# Stage 1 runs on headers only, so a pack that matches on sender and subject protects a message from being
# dropped, while a pack rule that needs the body cannot (the body is not known yet). Scoring, after the body
# is fetched, uses the body.


@dataclass
class Settings:
    """What the user chose: enabled packs, preference rules and important senders."""

    important: set[str] = field(default_factory=set)
    rules: list = field(default_factory=list)
    packs: list = field(default_factory=list)
    brands: list = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def demo_account() -> Account:
    return Account(name="demo", email="demo@example.com", imap_host="demo.example.com", engine="demo",
                   authserv_ids=[DEMO_AUTHSERV_ID])


def load_settings(cfg: Config | None, demo: bool) -> Settings:
    """The settings of a run. The demo uses every shipped pack and nothing of the user's own files."""
    available = packs.load_all()
    if demo or cfg is None:
        enabled = list(available.values())
        return Settings(packs=enabled, brands=packs.brands(enabled))
    warnings = [f"pack_missing:{name[:40]}" for name in cfg.packs if name not in available]
    enabled = [available[name] for name in cfg.packs if name in available]
    rules, unreadable = prefs.load_rules_with_warnings()
    if unreadable:
        warnings.append("prefs_unreadable_lines")
    return Settings(prefs.load_important(), rules, enabled, packs.brands(enabled), warnings)


def parse(raw: bytes) -> EmailMessage | None:
    """The message, or None when the parser gives up. Never raises."""
    try:
        return email.message_from_bytes(bytes(raw[:MAX_RAW_BYTES]), policy=email.policy.default)
    except Exception:
        return None


def new_candidate(account: str, folder: str, uid: str, raw: bytes, flags=frozenset(), categories=()) -> Candidate:
    msg = parse(raw)
    c = Candidate(account, folder, uid, msg if msg is not None else EmailMessage(), frozenset(flags),
                  set(categories))
    c.unreadable = msg is None or not (c.sender or c.subject)
    return c


def decode_words(text: str) -> str:
    """`text` with encoded words (`=?utf-8?q?...?=`) read out; as written when they cannot be."""
    if "=?" in text:
        try:
            return str(make_header(decode_header(text)))
        except Exception:
            pass
    return text


def decoded_sender(c: Candidate) -> str:
    return decode_words(c.sender)


def _add_reasons(c: Candidate, reasons: list[str]) -> None:
    """Mark the sender suspicious for these reasons (each once)."""
    if not reasons or c.verdict is None:
        return
    c.verdict.reasons = list(dict.fromkeys([*c.verdict.reasons, *reasons]))
    c.verdict.status = "suspicious"


def _auth(c: Candidate, acct: Account):
    try:
        return auth_results.topmost_trusted(c.msg, authserv_ids_for(acct))
    except Exception:
        return None


def check_headers(c: Candidate, acct: Account, settings: Settings) -> None:
    """The sender verdict, plus a prompt-injection check of the subject and the From text. Headers only."""
    if c.unreadable:
        c.verdict = sender_check.SenderVerdict("unverified", ["unreadable"])
        return
    c.verdict = sender_check.check_sender(c.msg, _auth(c, acct), settings.brands)
    markers = injection.find_markers(f"{c.subject}\n{decoded_sender(c)}")
    _add_reasons(c, [f"injection:{marker}" for marker in markers])


def stage1(c: Candidate, settings: Settings) -> str | None:
    """Why the message is dropped, or None. A suspicious or unreadable message is never dropped."""
    if c.unreadable or (c.verdict is not None and c.verdict.status == "suspicious"):
        return None
    return drop_reason(c, important=settings.important, rules=settings.rules, packs=settings.packs)


def _body_reasons(c: Candidate, msg) -> list[str]:
    body = c.body
    reasons = [f"injection:{marker}" for marker in injection.find_markers(body.text, body.hidden_text)]
    if any(link.mismatch for link in extract_links(sanitize.html_source(msg), body.text)):
        reasons.append("link_mismatch")
    return reasons


def _finish(c: Candidate, acct: Account, settings: Settings, reasons: list[str]) -> None:
    c.score, c.signals = signals.score(c, important=settings.important, rules=settings.rules,
                                       packs=settings.packs, account_email=acct.email)
    _add_reasons(c, reasons)  # after score(): it replaces c.signals
    if c.verdict is not None and any(r.startswith("injection:") for r in c.verdict.reasons):
        c.signals.append(INJECTION_SIGNAL)
    removed = {key for key, count in (c.body.removed if c.body else {}).items() if count}
    if removed - {sanitize.TRUNCATED_KEY}:
        c.signals.append(HIDDEN_CONTENT_SIGNAL)


def analyse(c: Candidate, raw: bytes | None, acct: Account, settings: Settings) -> None:
    """Read the body from the whole message `raw` (None: not available, so score from the headers), look
    for injection and link tricks, and score. A message that cannot be processed becomes `unreadable`."""
    try:
        reasons: list[str] = []
        if raw is not None and not c.unreadable:
            msg = parse(raw)
            if msg is None:
                raise ValueError("unreadable")
            c.msg = msg
            c.body = sanitize.message_text(msg)
            reasons = _body_reasons(c, msg)
        _finish(c, acct, settings, reasons)
    except Exception:
        c.unreadable = True
        c.body = None
        c.score, c.signals = 0, []
