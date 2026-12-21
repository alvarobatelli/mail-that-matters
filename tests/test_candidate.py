import email
import unittest

from tests import SCRIPTS  # noqa: F401  (puts the scripts folder on sys.path)
from tests.fakes.candidates import demo, inline

from mail_that_matters.model import MAX_HEADER_CHARS, MAX_HEADER_VALUES, Candidate, parse_ref


def bare(msg, account="work", folder="INBOX", uid="7") -> Candidate:
    return Candidate(account, folder, uid, msg, frozenset(), set())


class CandidateTest(unittest.TestCase):
    def test_defaults_are_not_shared(self):
        one, two = inline({}), inline({})
        one.signals.append("x")
        one.categories.add("promotions")
        self.assertEqual((two.signals, two.categories, two.score, two.body is None, two.verdict), ([], set(), 0, False, None))
        self.assertEqual((bare(one.msg).body, bare(one.msg).verdict, bare(one.msg).signals), (None, None, []))

    def test_ref_is_account_folder_uid_with_the_colon_encoded(self):
        self.assertEqual(bare(None).ref, "work:INBOX:7")
        self.assertEqual(bare(None, folder="Work:Clients").ref, "work:Work%3AClients:7")
        self.assertEqual(bare(None, folder="Work:A:B").ref, "work:Work%3AA%3AB:7")

    def test_ref_encodes_percent_first_and_parses_back(self):
        self.assertEqual(bare(None, folder="100%").ref, "work:100%25:7")
        self.assertEqual(bare(None, folder="A%3AB").ref, "work:A%253AB:7")
        for folder in ("INBOX", "Work:A:B", "100%", "A%3AB", "%:%25:%3A", "[Gmail]/Sent Mail", "Entrada é"):
            ref = bare(None, folder=folder).ref
            self.assertEqual(parse_ref(ref), ("work", folder, "7"), ref)

    def test_parse_ref_rejects_malformed_refs(self):
        bad = ["", "work", "work:INBOX", "work:INBOX:7:8", "work::7", "wo rk:INBOX:7", "work:INBOX:0",
               "work:INBOX:x", "work:INBOX:-1", "work:INBOX:\u0663", "work:INBOX:99999999999", "work:A:B:7",
               "work:100%:7", "work:%3a:7", "work:%41:7", "work:IN\nBOX:7", "work:IN\x00BOX:7", "../x:INBOX:7",
               "work:" + "x" * 2000 + ":7", None, 7, b"work:INBOX:7"]
        for ref in bad:
            self.assertIsNone(parse_ref(ref), repr(ref))

    def test_first_header_wins_and_values_are_capped(self):
        c = inline({"Subject": "x" * 10_000})
        self.assertEqual(len(c.header("subject")), MAX_HEADER_CHARS)
        raw = b"".join(b"List-Id: <%d.example.org>\r\n" % n for n in range(20)) + b"From: a@example.org\r\n\r\n"
        many = bare(email.message_from_bytes(raw))
        self.assertEqual(many.header("list-id"), "<0.example.org>")
        self.assertEqual(len(many.header_values("list-id")), MAX_HEADER_VALUES)

    def test_subject_is_decoded_for_either_email_policy(self):
        raw = demo(2).msg.as_bytes()
        for message in (email.message_from_bytes(raw), demo(2).msg):
            self.assertEqual(bare(message).subject, "Seu boleto vence amanhã")

    def test_raw_8bit_headers_are_read_as_utf8(self):
        c = inline({"Subject": "Entrega até amanhã", "From": "Cobrança <cobranca@example.org>"})
        self.assertEqual(c.subject, "Entrega até amanhã")
        self.assertEqual(c.sender, "Cobrança <cobranca@example.org>")
        broken = bare(email.message_from_bytes(b"Subject: caf\xe9 \xff\r\n\r\n"))
        self.assertEqual(broken.subject, "caf\ufffd \ufffd")

    def test_a_bad_encoded_word_is_kept_as_written(self):
        self.assertEqual(inline({"Subject": "=?bogus-charset?q?x?="}).subject, "=?bogus-charset?q?x?=")

    def test_it_never_raises_on_a_message_it_cannot_read(self):
        for broken in (None, object(), "text"):
            c = bare(broken)
            self.assertEqual((c.sender, c.subject, c.header("to"), c.header_values("to")), ("", "", "", []))
        self.assertEqual(bare(email.message_from_bytes(b"\xff\xfe: \x00\r\n\r\n")).sender, "")

    def test_body_text(self):
        self.assertEqual(bare(None).body_text, "")
        self.assertIn("Google Ads", demo(1).body_text)


if __name__ == "__main__":
    unittest.main()
