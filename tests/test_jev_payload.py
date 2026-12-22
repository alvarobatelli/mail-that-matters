import json
import re
import time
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


class ScrubSpeedTest(unittest.TestCase):
    LIMIT_SECONDS = 0.5

    def test_hostile_shapes_stay_linear(self):
        shapes = {
            "letters": "a" * 20000,
            "cjk": "こんにちは世界" * 3000,
            "base64": "QUJD" * 5000,
            "digits": "1" * 20000,
            "dashes": "-" * 20000,
            "dots": "." * 20000,
            "labels": "a." * 10000,
            "on lines": "On\n" * 6000,
            "from lines": "From: x\n" * 2500,
            "spaced at": "a @ " * 5000,
            "long lines": ("On " + "b" * 297 + "\n") * 65,
            "schemes": "ab://" * 4000,
            "at signs": "x@y " * 5000,
        }
        for name, text in shapes.items():
            started = time.perf_counter()
            self.assertIsInstance(jp.scrub(text), str)
            self.assertLess(time.perf_counter() - started, self.LIMIT_SECONDS, name)


class QuotedMailTest(unittest.TestCase):
    OLD = "Texto privado antiguo con el saldo 12.345,67"

    def assertCut(self, reply: str):
        out = jp.scrub("Thanks, noted.\n" + reply)
        self.assertEqual(out.strip(), "Thanks, noted.", reply)

    def test_spanish(self):
        self.assertCut(f"El lun, 21 dic 2026 a las 10:00, Ana <ana@example.org> escribió:\n{self.OLD}\n")

    def test_french(self):
        self.assertCut(f"Le lun. 21 déc. 2026 à 10:00, Ana <ana@example.org> a écrit :\n{self.OLD}\n")

    def test_german(self):
        self.assertCut(f"Am Mo., 21. Dez. 2026 um 10:00 Uhr schrieb Ana <ana@example.org>:\n{self.OLD}\n")

    def test_dutch(self):
        self.assertCut(f"Op ma 21 dec 2026 om 10:00 schreef Ana <ana@example.org>:\n{self.OLD}\n")

    def test_danish_and_swedish(self):
        self.assertCut(f"Den 21. dec. 2026 kl. 10.00 skrev Ana <ana@example.org>:\n{self.OLD}\n")
        self.assertCut(f"Den mån 21 dec 2026 kl 10:00 skrev Ana <ana@example.org>:\n{self.OLD}\n")

    def test_dutch_and_danish_stay_bounded_and_do_not_eat_plain_sentences(self):
        started = time.perf_counter()
        jp.scrub(("Op " + "schreef " * 150 + "\n") * 60 + "Den " + "skrev " * 400)
        self.assertLess(time.perf_counter() - started, ScrubSpeedTest.LIMIT_SECONDS)
        text = "Op de tafel ligt het rapport.\nDen skrev jeg til dig i går."
        self.assertEqual(jp.scrub(text), text)

    def test_italian(self):
        self.assertCut(f"Il giorno lun 21 dic 2026 alle ore 10:00 Ana <ana@example.org> ha scritto:\n{self.OLD}\n")

    def test_space_before_colon_and_three_line_wrap(self):
        self.assertCut(f"On Mon, Dec 21, 2026 at 10:00 AM Ana\n<ana@example.org>\nwrote :\n{self.OLD}\n")

    def test_outlook_blocks(self):
        for header in ("From: Ana <ana@example.org>\nSent: Monday, December 21, 2026 10:00\nTo: Sam\nSubject: Hi\n",
                       "De: Ana <ana@example.org>\nEnviada: segunda-feira, 21 de dezembro de 2026\nPara: Sam\n",
                       "Von: Ana <ana@example.org>\nGesendet: Montag, 21. Dezember 2026\nAn: Sam\n",
                       "De : Ana\nEnvoyé : lundi 21 décembre 2026\nÀ : Sam\n",
                       "Da: Ana\nInviato: lunedì 21 dicembre 2026\nA: Sam\n"):
            rule = jp.scrub("Thanks, noted.\n________________________________\n" + header + self.OLD)
            self.assertEqual(rule.strip(), "Thanks, noted.\n________________________________")  # only the rule stays
            self.assertCut(header + self.OLD)

    def test_original_message_rules(self):
        for title in ("Original Message", "Mensagem original", "Mensaje original", "Message d'origine",
                      "Ursprüngliche Nachricht", "Messaggio originale"):
            self.assertCut(f"-----{title}-----\n{self.OLD}\n")

    def test_plain_sentences_are_kept(self):
        text = "Le rapport est prêt.\nFrom now on we meet at noon.\nA: the plan is simple."
        self.assertEqual(jp.scrub(text), text)

    def test_html_only_spanish_reply_through_the_candidate(self):
        html = ("<p>Gracias, lo reviso.</p><div>El lun, 21 dic 2026 a las 10:00, Ana &lt;ana@example.org&gt; escribió:"
                f"<blockquote>{self.OLD}</blockquote></div>")
        c = inline({"Content-Type": "text/html; charset=utf-8"}, html)
        state = jp.review_state(c, ACCOUNT_EMAIL)
        self.assertEqual(state["excerpt"], "Gracias, lo reviso.")


class PhoneAndLinkTest(unittest.TestCase):
    def test_phone_shapes_from_the_review(self):
        for number in ("(11) 91234 - 5678", "+55 11 - 91234 - 5678", "55-11-9123-4567", "44-20-7946-0958",
                       "11 91234\u20115678", "11 91234\u201356 78".replace(" 78", "78"), "11 91234\u20135678",
                       "+55 (11) 91234-5678", "11 9 1234 5678"):
            self.assertEqual(jp.scrub(f"ligue {number} agora"), "ligue [phone] agora", number)

    def test_dates_next_to_dashes_stay(self):
        for text in ("2026-12-21", "21.12.2026", "21-12-2026", "Due 2026-12-21, then 2027-01-05."):
            self.assertEqual(jp.scrub(text), text)

    def test_bare_and_odd_scheme_links_become_the_host(self):
        out = jp.scrub("go Bank.Example.com/reset?token=SECRET123 now, or ftp://files.example.com/a/SECRET.zip, "
                       "or hxxps://evil.example.com/p?t=SECRET2 and www.host.example.net/x?t=SECRET3.")
        self.assertEqual(out, "go bank.example.com now, or files.example.com, or evil.example.com and www.host.example.net.")
        for plain in ("see example.com today", "and/or 24/7 e.g. 1.5/10", "src/main.py"):
            self.assertEqual(jp.scrub(plain), plain)

    def test_spaced_address_is_masked_whole(self):
        for text in ("ana @ example.org", "ana\t@\texample.co.uk", "ana ＠ example.org"):
            self.assertEqual(jp.scrub(f"write {text} please"), "write [email] please", text)
        self.assertNotIn("ana", jp.scrub("write ana @ example.org please"))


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
