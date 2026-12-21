"""Level 2 hides a code however the sender laid the lines out, as level 1 does."""
import os
import tempfile
import unittest
from unittest import mock

from tests import SCRIPTS  # noqa: F401
from tests.fakes import engines
from tests.fakes.engines import FakeBackend, raw_message

from mail_that_matters import handoff
from mail_that_matters.secrets_mask import CODE_HIDDEN


class Level2MaskingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"MAIL_THAT_MATTERS_HOME": tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def body_of(self, body: str, **kwargs) -> dict:
        backend = FakeBackend({"INBOX": {"1": raw_message("Your code", "Sec <s@example.org>", body=body)}})
        return handoff.level2("work:INBOX:1", engines.config("work"), backend_factory=lambda acct: backend, **kwargs)

    def test_a_code_after_many_blank_lines_is_hidden(self):
        out = self.body_of("Hello,\r\n\r\nYour verification code is:\r\n" + "\r\n" * 60 + "482913\r\n\r\nExpires soon.")
        self.assertNotIn("482913", out["body"])
        self.assertIn(CODE_HIDDEN, out["body"])
        self.assertTrue(out["codes_hidden"])

    def test_a_code_far_from_its_word_on_the_same_line_is_hidden(self):
        out = self.body_of("Your verification code is:" + " " * 80 + "482913\r\nExpires soon.")
        self.assertNotIn("482913", out["body"])

    def test_an_indented_layout_with_blank_lines_between_is_hidden(self):
        body = "      Your verification code\r\n" + "      \r\n" * 6 + "      482913\r\n"
        self.assertNotIn("482913", self.body_of(body)["body"])

    def test_the_body_keeps_one_line_per_line_of_text(self):
        out = self.body_of("Hello,\r\n\r\n   Pay   by Friday.\r\n\r\n\r\nThanks")
        self.assertEqual(out["body"], "Hello,\nPay by Friday.\nThanks")

    def test_reveal_codes_still_shows_the_code(self):
        out = self.body_of("Your verification code is:\r\n\r\n482913", reveal_codes=True)
        self.assertIn("482913", out["body"])


if __name__ == "__main__":
    unittest.main()
