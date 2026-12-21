import unittest
from collections import Counter

from tests import SCRIPTS  # noqa: F401  (puts the scripts folder on sys.path)
from tests.fakes.candidates import inline, scored

from mail_that_matters import grouping, handoff, jev_policy
from mail_that_matters.sender_check import SenderVerdict

ALL_ONE = {name: 1.0 for name in (
    "problem_notice", "asks_action", "written_to_recipient", "states_deadline", "auto_reply",
    "instructions_to_ai")}
ALL_ZERO = {name: 0.0 for name in ALL_ONE}


def candidate(status="verified", reasons=(), *, score=0, uid="1", subject="Hello", sender="Sam <sam@example.org>"):
    c = inline({"From": sender, "Subject": subject, "Message-ID": f"<m{uid}@example.org>"}, uid=uid)
    scored(c)
    c.score = score
    c.verdict = SenderVerdict(status, list(reasons))
    return c


class RescueTest(unittest.TestCase):
    def test_rescue_needs_verified_and_threshold(self):
        self.assertTrue(jev_policy.apply_rescue(candidate("verified"), {"problem_notice": 0.85}))
        self.assertFalse(jev_policy.apply_rescue(candidate("verified"), {"problem_notice": 0.84}))
        self.assertFalse(jev_policy.apply_rescue(candidate("unverified"), {"problem_notice": 0.99}))
        self.assertFalse(jev_policy.apply_rescue(candidate("suspicious"), {"problem_notice": 0.99}))

    def test_rescue_without_a_verdict_or_an_answer_does_nothing(self):
        c = candidate()
        c.verdict = None
        self.assertFalse(jev_policy.apply_rescue(c, {"problem_notice": 1.0}))
        self.assertFalse(jev_policy.apply_rescue(candidate(), {}))
        self.assertFalse(jev_policy.apply_rescue(candidate(), {"problem_notice": "1.0"}))
        self.assertFalse(jev_policy.apply_rescue(candidate(), {"problem_notice": float("nan")}))

    def test_rescued_item_gets_band_1_and_signal(self):
        c = candidate("verified")
        self.assertTrue(jev_policy.apply_rescue(c, {"problem_notice": 0.9}))
        self.assertEqual(c.jev_band, 1)
        self.assertEqual(c.signals, ["jev:problem_notice"])
        self.assertEqual(c.score, 0)
        jev_policy.apply_rescue(c, {"problem_notice": 0.9})  # a second answer adds nothing new
        self.assertEqual(c.signals, ["jev:problem_notice"])

    def test_a_refused_rescue_leaves_the_item_untouched(self):
        c = candidate("verified")
        jev_policy.apply_rescue(c, {"problem_notice": 0.5})
        self.assertEqual((c.jev_band, c.jev_sink, c.signals, c.verdict.status), (None, False, [], "verified"))


class ReviewTest(unittest.TestCase):
    def test_review_promotes_only_with_both(self):
        c = candidate()
        jev_policy.apply_review(c, {"asks_action": 0.8, "written_to_recipient": 0.7})
        self.assertEqual((c.jev_band, c.signals), (1, ["jev:asks_action"]))
        for answers in ({"asks_action": 0.8, "written_to_recipient": 0.69},
                        {"asks_action": 0.79, "written_to_recipient": 0.7},
                        {"asks_action": 1.0}, {"written_to_recipient": 1.0}):
            other = candidate()
            jev_policy.apply_review(other, answers)
            self.assertEqual((other.jev_band, other.signals), (None, []), answers)

    def test_deadline_signal(self):
        c = candidate()
        jev_policy.apply_review(c, {"asks_action": 0.9, "written_to_recipient": 0.9, "states_deadline": 0.8})
        self.assertEqual(c.signals, ["jev:asks_action", "jev:deadline"])
        late = candidate()
        jev_policy.apply_review(late, {"states_deadline": 0.79})
        self.assertEqual(late.signals, [])
        for answers in ({"states_deadline": 0.99},
                        {"states_deadline": 0.99, "asks_action": 0.9, "written_to_recipient": 0.69},
                        {"states_deadline": 0.99, "asks_action": 0.79, "written_to_recipient": 0.9}):
            alone = candidate()
            jev_policy.apply_review(alone, answers)  # not promoted: no deadline signal on its own
            self.assertEqual((alone.signals, alone.jev_band), ([], None), answers)

    def test_auto_reply_sinks_only_at_score_0(self):
        c = candidate(score=0)
        jev_policy.apply_review(c, {"auto_reply": 0.85})
        self.assertEqual((c.jev_sink, c.signals, c.jev_band), (True, ["jev:auto_reply"], None))
        for score, answer in ((1, 0.99), (0, 0.84)):
            other = candidate(score=score)
            jev_policy.apply_review(other, {"auto_reply": answer})
            self.assertEqual((other.jev_sink, other.signals), (False, []), (score, answer))

    def test_instructions_09_sets_suspicious_with_reason(self):
        c = candidate("verified")
        jev_policy.apply_review(c, {"instructions_to_ai": 0.9})
        self.assertEqual(c.verdict.status, "suspicious")
        self.assertEqual(c.verdict.reasons, ["jev:instructions_to_ai"])
        jev_policy.apply_review(c, {"instructions_to_ai": 0.95})  # not added twice
        self.assertEqual(c.verdict.reasons, ["jev:instructions_to_ai"])

    def test_instructions_07_adds_maybe_signal_only(self):
        c = candidate("verified")
        jev_policy.apply_review(c, {"instructions_to_ai": 0.7})
        self.assertEqual(c.signals, ["jev:maybe_instructions"])
        self.assertEqual((c.verdict.status, c.verdict.reasons), ("verified", []))
        below = candidate()
        jev_policy.apply_review(below, {"instructions_to_ai": 0.69})
        self.assertEqual(below.signals, [])

    def test_instructions_on_a_message_without_a_verdict(self):
        c = candidate()
        c.verdict = None
        jev_policy.apply_review(c, {"instructions_to_ai": 0.95})
        self.assertEqual((c.verdict.status, c.verdict.reasons), ("suspicious", ["jev:instructions_to_ai"]))

    def test_never_clears_suspicious(self):
        c = candidate("suspicious", ["display_name_spoof"], score=2)
        before = (c.score, list(c.signals))
        jev_policy.apply_review(c, dict(ALL_ZERO))
        self.assertEqual(c.verdict.status, "suspicious")
        self.assertEqual(c.verdict.reasons, ["display_name_spoof"])
        self.assertEqual((c.score, c.signals, c.jev_band, c.jev_sink), (*before, None, False))
        jev_policy.apply_review(c, {"instructions_to_ai": 0.95})
        self.assertEqual(c.verdict.reasons, ["display_name_spoof", "jev:instructions_to_ai"])

    def test_garbage_answers_do_nothing(self):
        c = candidate()
        jev_policy.apply_review(c, {"asks_action": None, "written_to_recipient": "1", "auto_reply": True,
                                    "instructions_to_ai": float("inf"), "states_deadline": [0.9]})
        self.assertEqual((c.jev_band, c.jev_sink, c.signals, c.verdict.status), (None, False, [], "verified"))

    def test_summary(self):
        self.assertEqual(jev_policy.summary("ok", asked=3, answered=2, rescued=1, promoted=1),
                         {"status": "ok", "asked": 3, "answered": 2, "rescued": 1, "promoted": 1})
        self.assertEqual(jev_policy.summary("no_key"),
                         {"status": "no_key", "asked": 0, "answered": 0, "rescued": 0, "promoted": 0})


class SteeringTest(unittest.TestCase):
    TOTALS = {"new": 3, "accounts": 1, "skipped_backlog": 0}

    def _out(self, cands):
        return handoff.level1(grouping.group(cands), Counter(), [], self.TOTALS, 15)

    def _cands(self):
        return [candidate(uid="1", subject="important", score=5, sender="A <a@example.org>"),
                candidate(uid="2", subject="plain", score=0, sender="B <b@example.org>"),
                candidate(uid="3", subject="pushy", score=0, sender="C <c@example.org>"),
                candidate(uid="4", subject="important too", score=3, sender="D <d@example.org>")]

    def test_steering_reaches_band_1_at_most(self):
        without = self._out(self._cands())
        cands = self._cands()
        for c in cands[1:3]:
            jev_policy.apply_review(c, dict(ALL_ONE))
        steered = self._out(cands)
        order = [item["subject"] for item in steered["items"]]
        self.assertEqual(order, ["important", "important too", "plain", "pushy"])  # band 0 stays first
        for c in cands[1:3]:
            self.assertEqual(c.verdict.status, "suspicious")
            self.assertIn("jev:instructions_to_ai", c.verdict.reasons)
            self.assertEqual(c.jev_band, 1)
        self.assertEqual([i["subject"] for i in without["items"]][:2], ["important", "important too"])
        band0_with = [i["ref"] for i in steered["items"] if i["score"] >= 3]
        band0_without = [i["ref"] for i in without["items"] if i["score"] >= 3]
        self.assertEqual(band0_with, band0_without)
        self.assertEqual(len(steered["items"]), len(without["items"]))


if __name__ == "__main__":
    unittest.main()
