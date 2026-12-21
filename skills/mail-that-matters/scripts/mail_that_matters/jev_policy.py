"""What the optional Jev answers change. Pure: no network, no files.

Jev only promotes or adds an alert. It never hides an item, never lifts one to the top band (`handoff` caps
`jev_band` at 1), and never clears `suspicious` or any other local alert: every function here only adds a
signal, a reason or a band of 1, never takes one away. Answers are the `noul` values (0 to 1) of each question;
a missing, non-numeric or out-of-range answer counts as 0.
"""
import math

from .model import Candidate
from .sender_check import SenderVerdict

RESCUE_MIN = 0.85  # problem_notice, with a verified sender
ASKS_ACTION_MIN = 0.8
WRITTEN_TO_RECIPIENT_MIN = 0.7
DEADLINE_MIN = 0.8
AUTO_REPLY_MIN = 0.85  # with a score of 0
INSTRUCTIONS_MIN = 0.9  # suspicious
MAYBE_INSTRUCTIONS_MIN = 0.7  # only a signal

SIGNAL_PROBLEM_NOTICE = "jev:problem_notice"
SIGNAL_ASKS_ACTION = "jev:asks_action"
SIGNAL_DEADLINE = "jev:deadline"
SIGNAL_AUTO_REPLY = "jev:auto_reply"
SIGNAL_MAYBE_INSTRUCTIONS = "jev:maybe_instructions"
REASON_INSTRUCTIONS = "jev:instructions_to_ai"


def _p(answers: dict, name: str) -> float:
    """The answer to `name` as a number from 0 to 1; anything else (missing, text, NaN, infinite) is 0."""
    value = answers.get(name) if isinstance(answers, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0.0
    return float(value) if 0.0 <= value <= 1.0 else 0.0


def _signal(c: Candidate, name: str) -> None:
    if name not in c.signals:
        c.signals.append(name)


def apply_rescue(c: Candidate, answers: dict[str, float]) -> bool:
    """A dropped notice that needs action goes back on the list, in band 1. Needs a `verified` sender; the
    score stays 0 (the body was never read). True when it was rescued."""
    if c.verdict is None or c.verdict.status != "verified" or _p(answers, "problem_notice") < RESCUE_MIN:
        return False
    c.jev_band = 1
    _signal(c, SIGNAL_PROBLEM_NOTICE)
    return True


def _mark_suspicious(c: Candidate) -> None:
    """Add Jev's reason and make the verdict `suspicious`. An existing verdict keeps every reason it has."""
    if c.verdict is None:
        c.verdict = SenderVerdict("suspicious", [REASON_INSTRUCTIONS])
        return
    reasons = list(c.verdict.reasons)
    if REASON_INSTRUCTIONS not in reasons:
        reasons.append(REASON_INSTRUCTIONS)
    c.verdict = SenderVerdict("suspicious", reasons)


def apply_review(c: Candidate, answers: dict[str, float]) -> None:
    """A kept, low-scoring message: promote a request written to the recipient, flag a deadline, sink an
    automatic reply, flag instructions to an AI."""
    instructions = _p(answers, "instructions_to_ai")
    if instructions >= INSTRUCTIONS_MIN:
        _mark_suspicious(c)
    elif instructions >= MAYBE_INSTRUCTIONS_MIN:
        _signal(c, SIGNAL_MAYBE_INSTRUCTIONS)
    if _p(answers, "asks_action") >= ASKS_ACTION_MIN and _p(answers, "written_to_recipient") >= WRITTEN_TO_RECIPIENT_MIN:
        c.jev_band = 1
        _signal(c, SIGNAL_ASKS_ACTION)
        if _p(answers, "states_deadline") >= DEADLINE_MIN:  # a deadline counts only on a promoted item
            _signal(c, SIGNAL_DEADLINE)
    suspicious = c.verdict is not None and c.verdict.status == "suspicious"
    if _p(answers, "auto_reply") >= AUTO_REPLY_MIN and c.score == 0 and c.jev_band != 1 and not suspicious:
        c.jev_sink = True
        _signal(c, SIGNAL_AUTO_REPLY)


def summary(status: str, asked: int = 0, answered: int = 0, rescued: int = 0, promoted: int = 0) -> dict:
    """The `jev` field of the handoff: how the pass went and what it changed."""
    return {"status": status, "asked": asked, "answered": answered, "rescued": rescued, "promoted": promoted}
