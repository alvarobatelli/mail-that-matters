"""Candidates for the triage tests: from the demo inbox, or from a few headers written inline."""
import email
import email.policy
from functools import cache
from pathlib import Path

from mail_that_matters import packs, signals
from mail_that_matters.backends.demo import DEMO_ROOT, DemoBackend
from mail_that_matters.model import Candidate
from mail_that_matters.sanitize import message_text

ACCOUNT_EMAIL = "demo@example.com"
_CATEGORIES = ("promotions", "social")


@cache
def _all_packs():
    return packs.load_all()


def pack(name: str):
    return _all_packs()[name]


def demo_raw(number: int) -> bytes:
    """The raw bytes of demo message `number` (1 to 12)."""
    path: Path = next(DEMO_ROOT.glob(f"{number:02d}-*.eml"))
    return path.read_bytes()


def make(raw: bytes, *, account: str = "work", folder: str = "INBOX", uid: str = "1",
         categories=(), body: bool = True) -> Candidate:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    return Candidate(account, folder, uid, msg, frozenset(), set(categories),
                     body=message_text(msg) if body else None)


def demo(number: int, **kwargs) -> Candidate:
    """Demo message `number` with the categories the demo backend files it under (as a real engine would)."""
    if "categories" not in kwargs:
        with DemoBackend(DEMO_ROOT) as backend:
            kwargs["categories"] = {name for name in _CATEGORIES
                                    if str(number) in (backend.category_uids("INBOX", name) or set())}
    return make(demo_raw(number), uid=str(number), **kwargs)


def inline(headers: dict[str, str], body: str = "Hello.\r\n", **kwargs) -> Candidate:
    """A message from the given headers (a missing From/To/Subject gets a harmless default)."""
    full = {"From": "Sam <sam@example.org>", "To": f"Demo <{ACCOUNT_EMAIL}>", "Subject": "Hello", **headers}
    raw = "".join(f"{name}: {value}\r\n" for name, value in full.items()) + "\r\n" + body
    return make(raw.encode("utf-8"), **kwargs)


def scored(c: Candidate, *, enabled=("google-ads", "brasil"), important=frozenset(), rules=()) -> Candidate:
    """Run stage 2 on `c` and keep the result on it, as the orchestrator will."""
    c.score, c.signals = signals.score(c, important=set(important), rules=list(rules),
                                       packs=[pack(name) for name in enabled], account_email=ACCOUNT_EMAIL)
    return c
