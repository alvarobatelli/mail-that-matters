import json
import re
import unittest

from tests import SCRIPTS  # noqa: F401  (puts the scripts folder on sys.path)
from tests.fakes.candidates import ACCOUNT_EMAIL, inline

from mail_that_matters import jev_payload as jp

HOSTILE = (
    "Hi, please call +55 11 91234-5678 or write to ana@example.org today.\n"
    "Reset here: https://bank.example.com/reset?t=abc and use code 482913.\n"
    "> earlier mail from bob@example.net\n"
    "Please send the report by Friday.\n"
    "On Mon, Dec 21, 2026 at 10:00 AM Bob <bob@example.net> wrote:\n"
    "Old quoted text that must not leave the computer.\n"
)
EMAIL = re.compile(r"[^\s@]+@[^\s@]+")
PHONE = re.compile(r"\d[\d\s().-]{6,}\d")
URL = re.compile(r"https?://|www\.", re.IGNORECASE)


class ScrubTest(unittest.TestCase):
    def test_scrub_masks_email_phone_link_code_and_quotes(self):
        out = jp.scrub(HOSTILE)
        for leaked in ("ana@example.org", "bob@example.net", "91234", "https://", "/reset", "t=abc", "482913",
                       "earlier mail", "Old quoted text"):
            self.assertNotIn(leaked, out)
        for kept in ("bank.example.com", "[email]", "[phone]", "Please send the report by Friday."):
            self.assertIn(kept, out)

    def test_scrub_quote_blocks_in_portuguese_and_wrapped(self):
        out = jp.scrub("Ok, feito.\nEm seg., 21 de dez. de 2026 10:00, Ana <ana@example.org>\nescreveu:\nTexto antigo\n")
        self.assertEqual(out.strip(), "Ok, feito.")
        out = jp.scrub("Done.\nOn Mon, Dec 21, 2026, Ana <ana@example.org>\nwrote:\nold\n")
        self.assertEqual(out.strip(), "Done.")

    def test_scrub_keeps_dates_and_short_numbers(self):
        out = jp.scrub("Pay by 2026-12-21 or 21/12/2026, 21.12.2026. Invoice 123 for R$ 45,90 at 10:30.")
        self.assertEqual(out, "Pay by 2026-12-21 or 21/12/2026, 21.12.2026. Invoice 123 for R$ 45,90 at 10:30.")

    def test_scrub_keeps_a_date_next_to_a_long_number(self):
        out = jp.scrub("Due 2026-12-21 order 1234567890123")
        self.assertEqual(out, "Due 2026-12-21 order [phone]")

    def test_scrub_links_variants(self):
        out = jp.scrub("See www.Example.com/a?b=1, https://user:pw@host.example.org:8080/x#y and "
                       "http://[bad/ end https://ana@example.org/u.")
        self.assertNotIn("/", out.replace("and ", ""))
        self.assertNotIn("pw", out)
        self.assertNotIn("@", out)
        self.assertIn("example.com", out)
        self.assertIn("host.example.org", out)

    def test_scrub_removes_every_at_sign_even_lookalikes(self):
        out = jp.scrub("a＠example.org b﹫example.org <c@localhost> @handle d@e.f")
        self.assertFalse(any(ch in out for ch in "@＠﹫"))

    def test_scrub_non_text_and_huge_input(self):
        self.assertEqual(jp.scrub(None), "")
        self.assertEqual(jp.scrub(""), "")
        self.assertIsInstance(jp.scrub("x@y " * 200_000), str)


class StateTest(unittest.TestCase):
    def candidate(self, **headers):
        return inline({"Subject": "Your code 482913 via ana@example.org", **headers}, HOSTILE)

    def test_review_state_fields(self):
        c = self.candidate(**{"In-Reply-To": "<1@example.org>"})
        state = jp.review_state(c, ACCOUNT_EMAIL)
        self.assertEqual(list(state), ["sender_domain", "subject", "excerpt", "sent_directly_to_you", "reply_to_you"])
        self.assertEqual(state["sender_domain"], "example.org")
        self.assertTrue(state["sent_directly_to_you"])
        self.assertTrue(state["reply_to_you"])
        self.assertLessEqual(len(state["excerpt"]), jp.EXCERPT_CHARS)
        self.assertNotIn("@", json.dumps(state))

    def test_review_flags_false(self):
        c = inline({"To": "Other <other@example.com>"}, "Hello.\r\n")
        state = jp.review_state(c, ACCOUNT_EMAIL)
        self.assertFalse(state["sent_directly_to_you"])
        self.assertFalse(state["reply_to_you"])
        self.assertFalse(jp.review_state(inline({"In-Reply-To": "<1@example.org>", "To": "x@example.com"}),
                                         ACCOUNT_EMAIL)["reply_to_you"])

    def test_excerpt_is_cut_after_scrubbing(self):
        state = jp.review_state(inline({}, "word " * 1000), ACCOUNT_EMAIL)
        self.assertLessEqual(len(state["excerpt"]), jp.EXCERPT_CHARS)
        self.assertGreater(len(state["excerpt"]), 900)

    def test_payload_never_holds_address_phone_link_code_or_quote(self):
        for state in (jp.review_state(self.candidate(), ACCOUNT_EMAIL), jp.rescue_state(self.candidate(), "no_reply")):
            wire = json.dumps(state, ensure_ascii=False)
            self.assertIsNone(EMAIL.search(wire))
            self.assertIsNone(PHONE.search(wire))
            self.assertIsNone(URL.search(wire))
            for leaked in ("482913", "earlier mail", "Old quoted", "ana", "Sam", ACCOUNT_EMAIL, "work", "demo"):
                self.assertNotIn(leaked, wire)

    def test_rescue_state_fields(self):
        c = self.candidate()
        state = jp.rescue_state(c, "no_reply")
        self.assertEqual(list(state), ["sender_domain", "subject", "dropped_because"])
        self.assertEqual(state["dropped_because"], "sent from a no-reply address")
        self.assertEqual(jp.rescue_state(c, "auto")["dropped_because"], "marked as an automatic message")
        self.assertNotIn("excerpt", state)

    def test_hostile_sender_header_never_raises(self):
        c = inline({"From": "<<>> @@ (", "To": "\x01 ,,, <", "Subject": "=?bad?= x"}, "")
        state = jp.review_state(c, ACCOUNT_EMAIL)
        self.assertEqual(state["sender_domain"], "")
        self.assertEqual(jp.rescue_state(c, "auto")["sender_domain"], "")


class QuestionsTest(unittest.TestCase):
    def all_questions(self):
        return [("rescue", jp.RESCUE_QUESTIONS), ("review", jp.REVIEW_QUESTIONS)]

    def test_questions_wire_format(self):
        c = inline({}, "Hello.")
        state_keys = {"rescue": set(jp.rescue_state(c, "auto")), "review": set(jp.review_state(c, ACCOUNT_EMAIL))}
        for kind, questions in self.all_questions():
            self.assertTrue(questions)
            for name, q in questions.items():
                self.assertEqual(q["type"], "noul", name)
                path = re.findall(r"`(\w+)`", q["instructions"])
                self.assertEqual(len(path), 1, name)
                self.assertIn(path[0], state_keys[kind], name)
                self.assertEqual(set(q["criteria"]), {"true", "false"}, name)
                for side in q["criteria"].values():
                    self.assertTrue(side["what"], name)
                    self.assertGreaterEqual(len(side["examples"]), 1, name)
                    self.assertTrue(all(isinstance(e, str) and e for e in side["examples"]), name)
                self.assertEqual(set(q), {"type", "instructions", "criteria"})

    def test_question_names(self):
        self.assertEqual(list(jp.RESCUE_QUESTIONS), ["problem_notice"])
        self.assertEqual(list(jp.REVIEW_QUESTIONS), ["asks_action", "written_to_recipient", "states_deadline",
                                                     "auto_reply", "instructions_to_ai"])

    def test_questions_json_serializable_and_no_address(self):
        wire = json.dumps([jp.RESCUE_QUESTIONS, jp.REVIEW_QUESTIONS])
        self.assertNotIn("@", wire)

    def test_questions_version_is_1(self):
        self.assertEqual(jp.QUESTIONS_VERSION, 1)
        self.assertEqual(jp.EXCERPT_CHARS, 1000)


if __name__ == "__main__":
    unittest.main()
