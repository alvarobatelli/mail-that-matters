import time
import unittest

from tests import SCRIPTS  # noqa: F401  (puts the scripts folder on sys.path)
from tests.fakes.candidates import ACCOUNT_EMAIL, demo, inline, pack, scored

from mail_that_matters import prefs, signals
from mail_that_matters.sender_check import SenderVerdict


def run(c, *, enabled=("google-ads", "brasil"), important=(), rules=(), account=ACCOUNT_EMAIL):
    return signals.score(c, important=set(important), rules=[prefs.parse_rule(r) for r in rules],
                         packs=[pack(name) for name in enabled], account_email=account)


class PackAndKeywordScoreTest(unittest.TestCase):
    def test_google_ads_scores_high(self):
        score, names = run(demo(1))
        self.assertEqual(names, ["pack:google-ads/payment-declined", "keyword:money"])
        self.assertEqual(score, 5 + signals.KEYWORD_MONEY)
        self.assertGreaterEqual(score, signals.IMPORTANT_THRESHOLD)

    def test_boleto_pt_scores_high(self):
        score, names = run(demo(2))
        self.assertEqual(names, ["pack:brasil/boleto", "keyword:deadline", "keyword:money"])
        self.assertEqual(score, 4 + signals.KEYWORD_DEADLINE + signals.KEYWORD_MONEY)

    def test_suspicious_keeps_score(self):
        c = demo(1)
        before = run(c)
        c.verdict = SenderVerdict("suspicious", ["display_name_brand_mismatch"])
        self.assertEqual(run(c), before)

    def test_a_pack_that_is_not_enabled_adds_nothing(self):
        self.assertEqual(run(demo(1), enabled=("brasil",)), (signals.KEYWORD_MONEY, ["keyword:money"]))

    def test_each_signal_counts_once(self):
        twice = run(demo(1), enabled=("google-ads", "google-ads"))
        self.assertEqual(twice, run(demo(1), enabled=("google-ads",)))
        c = inline({"Subject": "Payment due, payment due: invoice until Friday"})
        self.assertEqual(run(c, enabled=()), (signals.KEYWORD_DEADLINE + signals.KEYWORD_MONEY,
                                              ["keyword:deadline", "keyword:money"]))

    def test_keywords_are_whole_words(self):
        for subject in ("Pixel 9 review", "Residue report", "Unlocked fun", "Duel at dawn", "Locker room"):
            with self.subTest(subject=subject):
                self.assertEqual(run(inline({"Subject": subject}), enabled=()), (0, []))
        self.assertEqual(run(inline({"Subject": "Pix recebido"}), enabled=())[1], ["keyword:money"])
        self.assertEqual(run(inline({"Subject": "Entrega até amanhã"}), enabled=())[1], ["keyword:deadline"])
        self.assertEqual(run(inline({"Subject": "Conta bloqueada"}), enabled=())[1], ["keyword:block"])
        self.assertEqual(run(inline({"Subject": "Seu pagamento"}), enabled=())[1], ["keyword:money"])

    def test_keywords_are_found_in_the_visible_body_too(self):
        c = inline({"Subject": "Update"}, body="Your account was suspended. Pay by the deadline.\r\n")
        self.assertEqual(run(c, enabled=())[1], ["keyword:deadline", "keyword:block"])
        self.assertEqual(run(c, enabled=())[0], signals.KEYWORD_BLOCK + signals.KEYWORD_DEADLINE)

    def test_a_phrase_does_not_straddle_the_subject_and_the_body(self):
        c = inline({"Subject": "Entrega até"}, body="amanhã chega.\r\n")
        self.assertEqual(run(c, enabled=()), (0, []))

    def test_hidden_text_is_not_scored(self):
        c = demo(11)
        self.assertNotIn("keyword:block", run(c, enabled=())[1])


class SenderAndReplyScoreTest(unittest.TestCase):
    def test_important_sender_and_preference(self):
        c = inline({"From": "Boss <boss@example.org>"})
        self.assertEqual(run(c, enabled=(), important={"boss@example.org"}), (5, ["important_sender"]))
        self.assertEqual(run(c, enabled=(), important={"@example.org"}), (5, ["important_sender"]))
        self.assertEqual(run(c, enabled=(), rules=["important from:boss@example.org"]),
                         (5, ["preference:important"]))
        both = run(c, enabled=(), important={"boss@example.org"},
                   rules=["important from:boss@example.org", "important domain:example.org"])
        self.assertEqual(both, (10, ["important_sender", "preference:important"]))
        self.assertEqual(run(c, enabled=(), rules=["ignore from:boss@example.org"]), (0, []))

    def test_reply_to_you(self):
        score, names = run(demo(4), enabled=())
        self.assertEqual(names, ["reply_to_you"])
        self.assertEqual(score, signals.REPLY_TO_YOU)
        self.assertGreaterEqual(score, signals.IMPORTANT_THRESHOLD)

    def test_reply_to_you_needs_both_the_header_and_the_address(self):
        reply = {"In-Reply-To": "<a@example.org>"}
        self.assertEqual(run(inline(reply), enabled=())[1], ["reply_to_you"])
        self.assertEqual(run(inline(reply), enabled=(), account="DEMO@Example.COM")[1], ["reply_to_you"])
        self.assertEqual(run(inline({}), enabled=())[1], [])
        self.assertEqual(run(inline({**reply, "To": "Other <other@example.org>"}), enabled=())[1], [])
        self.assertEqual(run(inline(reply), enabled=(), account="other@example.org")[1], [])
        self.assertEqual(run(inline(reply), enabled=(), account="not an address")[1], [])

    def test_reply_to_you_reads_a_list_of_recipients(self):
        to = "A <a@example.org>, \"Demo, User\" <Demo@Example.com>, b@example.net"
        self.assertEqual(run(inline({"In-Reply-To": "<a@example.org>", "To": to}), enabled=())[1],
                         ["reply_to_you"])
        cc_only = inline({"In-Reply-To": "<a@example.org>", "To": "a@example.org", "Cc": ACCOUNT_EMAIL})
        self.assertEqual(run(cc_only, enabled=())[1], [])


class HostileScoreTest(unittest.TestCase):
    def test_garbage_headers_never_raise(self):
        c = inline({"To": "<<<>>>, ((((, \"unterminated, a@b@c, @, <@>", "In-Reply-To": "\x00\x01",
                    "Subject": "=?bogus?q?x?= =?utf-8?b?!!!?="})
        self.assertEqual(run(c)[0] >= 0, True)

    def test_hostile_to_header_is_fast(self):
        for value in (",".join(["a@example.org"] * 400), "(" * 4000, '"' * 4000, "<" * 4000,
                      ("a" * 60 + "@") * 60):
            with self.subTest(value=value[:20]):
                c = inline({"To": value, "In-Reply-To": "<x@example.org>"})
                start = time.perf_counter()
                run(c)
                self.assertLess(time.perf_counter() - start, 1.0)

    def test_hundred_kb_hostile_body_is_fast(self):
        for body in ("\ufdfa" * 100_000, "pix " * 25_000, ("a\u0301" * 50_000), "due\u200b" * 30_000):
            with self.subTest(body=body[:6]):
                c = inline({"Subject": "x" * 4000}, body=body)
                start = time.perf_counter()
                run(c, enabled=("google-ads", "brasil"))
                self.assertLess(time.perf_counter() - start, 1.0)

    def test_scoring_never_changes_the_candidate(self):
        c = demo(1)
        run(c)
        self.assertEqual((c.score, c.signals), (0, []))
        scored(c)
        self.assertEqual(c.signals[0], "pack:google-ads/payment-declined")


if __name__ == "__main__":
    unittest.main()
