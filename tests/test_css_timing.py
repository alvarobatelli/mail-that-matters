"""A message full of distinct background colors from rules that match nothing must not stall a run.

`[qN]{background:#0n0n0n}` cannot be pinned to an element, so each one adds a color the text may sit on. Judging
every element against all of them (sort, join, loop) took 50 s for one 500 KB message; only the darkest and the
lightest color decide whether text is unseen on every one of them.
"""
import time
import unittest

from tests import SCRIPTS  # noqa: F401

from mail_that_matters import analysis, sanitize

LIMIT_SECONDS = 1.0
RULES = 9_000
PARAGRAPHS = 7_000


def near_black(n: int) -> str:
    """Distinct colors, each channel 0 to 20 (21 ** 3 = 9261 of them), none readable against #000001."""
    return "#%02x%02x%02x" % (n % 21, n // 21 % 21, n // 441)


def message(body_style: str = "") -> str:
    """About 480 KB: thousands of distinct near-black painted colors and thousands of elements to judge."""
    rules = "".join("[q%d]{background:%s}" % (n, near_black(n)) for n in range(1, RULES + 1))
    paragraphs = '<p style="color:#000001">word</p>' * PARAGRAPHS
    return f"<style>{rules}</style><body{body_style}>{paragraphs}<p>Hello there</p></body>"


def raw(html: str) -> bytes:
    head = ("From: A <a@example.com>\r\nTo: you@example.com\r\nSubject: hi\r\nDate: Mon, 21 Dec 2026 09:00:00 +0000\r\n"
            "MIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\n\r\n")
    return (head + html).encode("utf-8")


def analyse(html: str) -> float:
    data = raw(html)
    acct, settings = analysis.demo_account(), analysis.load_settings(None, True)
    start = time.perf_counter()
    c = analysis.new_candidate("demo", "INBOX", "1", data)
    analysis.check_headers(c, acct, settings)
    analysis.analyse(c, data, acct, settings)
    spent = time.perf_counter() - start
    assert not c.unreadable
    return spent


class PaintedColorsTimingTest(unittest.TestCase):
    def test_the_message_is_about_the_size_of_the_cap(self):
        size = len(message())
        self.assertGreater(size, 400_000)
        self.assertLess(size, sanitize.MAX_HTML_CHARS)

    def test_one_message_through_the_sanitizer(self):
        html = message()
        start = time.perf_counter()
        result = sanitize.html_to_text(html)
        self.assertLess(time.perf_counter() - start, LIMIT_SECONDS)
        self.assertIn("word", result.text)  # white is a possible background too: the text can be seen on it
        self.assertNotIn("low_contrast", result.removed)

    def test_the_same_on_a_black_page_is_removed_in_time(self):
        html = message(' style="background:#000"')
        start = time.perf_counter()
        result = sanitize.html_to_text(html)
        self.assertLess(time.perf_counter() - start, LIMIT_SECONDS)
        self.assertNotIn("word", result.text)  # near-black on black and on every painted near-black
        self.assertIn("Hello there", result.text)
        self.assertGreater(sum(result.removed.values()), 0)

    def test_three_messages_through_the_analysis(self):
        spent = sum(analyse(message(style)) for style in ("", ' style="background:#000"', ""))
        self.assertLess(spent, 3 * LIMIT_SECONDS)


if __name__ == "__main__":
    unittest.main()
