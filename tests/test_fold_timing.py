"""Long text that expands under Unicode normalization must not stall a run (200,000 x U+FDFA took 10 s)."""
import random
import time
import unittest
from unittest import mock

from tests import SCRIPTS  # noqa: F401

from mail_that_matters import analysis, domains, injection, sanitize

LIMIT_SECONDS = 2.0


def raw(body: str, kind: str) -> bytes:
    head = ("From: A <a@example.com>\r\nTo: you@example.com\r\nSubject: hi\r\nDate: Mon, 21 Dec 2026 09:00:00 +0000\r\n"
            f"MIME-Version: 1.0\r\nContent-Type: text/{kind}; charset=utf-8\r\n\r\n")
    return (head + body).encode("utf-8")


class TimingTest(unittest.TestCase):
    def analyse(self, body: str, kind: str) -> float:
        data = raw(body, kind)
        acct, settings = analysis.demo_account(), analysis.load_settings(None, True)
        start = time.perf_counter()
        c = analysis.new_candidate("demo", "INBOX", "1", data)
        analysis.check_headers(c, acct, settings)
        analysis.analyse(c, data, acct, settings)
        spent = time.perf_counter() - start
        self.assertFalse(c.unreadable)
        return spent

    def test_200k_arabic_ligatures_as_plain_text(self):
        self.assertLess(self.analyse("\ufdfa" * 200_000, "plain"), LIMIT_SECONDS)

    def test_the_same_as_html(self):
        self.assertLess(self.analyse("<p>" + "\ufdfa" * 170_000 + "</p>", "html"), LIMIT_SECONDS)

    def test_hidden_html_text_of_the_same_kind(self):
        body = '<p style="display:none">' + "\ufdfa" * 150_000 + "</p><p>Hello</p>"
        self.assertLess(self.analyse(body, "html"), LIMIT_SECONDS)

    def test_the_marker_scan_alone_on_text_as_the_sanitizer_hands_it_over(self):
        text, _ = sanitize.strip_invisible("\ufdfa" * 200_000)
        start = time.perf_counter()
        injection.find_markers(text, text)
        self.assertLess(time.perf_counter() - start, LIMIT_SECONDS)


class SameResultTest(unittest.TestCase):
    """Normalizing in pieces gives what normalizing the whole text gives, wherever the pieces are cut."""

    ALPHABET = ["a", "e", "n", " ", "\n", "\u0301", "\u0308", "\u0323", "\u00e9", "\u1100", "\u1161", "\u11a8",
                "\uac00", "\u0b47", "\u0b3e", "\ufb01", "\u00a8", "\u2460", "\ufdfa", "x"]

    def test_pieces_equal_whole(self):
        rng = random.Random(7)
        with mock.patch.object(domains, "PIECE_CHARS", 5), mock.patch.object(domains, "PIECE_SLACK", 4):
            for _ in range(400):
                text = "".join(rng.choice(self.ALPHABET) for _ in range(rng.randint(0, 60)))
                for form in ("NFKC", "NFKD"):
                    import unicodedata
                    self.assertEqual(domains.normalize_in_pieces(form, text), unicodedata.normalize(form, text),
                                     (form, ascii(text)))

    def test_strip_invisible_keeps_a_composed_accent_across_a_cut(self):
        text = ("e\u0301" * 3000)
        cleaned, _ = sanitize.strip_invisible(text)
        self.assertEqual(cleaned, "\u00e9" * 3000)


if __name__ == "__main__":
    unittest.main()
