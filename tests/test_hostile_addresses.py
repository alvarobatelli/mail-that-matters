"""Address headers with hostile comment nesting: the stdlib address parser recurses once per nested `(` and
raises RecursionError, so every place that reads an address from mail must treat such a header as unreadable
instead of crashing the run. Balanced nesting does it on every CPython; a long run of `(` does it on older
patch releases only."""
import email
import unittest
from collections import Counter

from tests import SCRIPTS  # noqa: F401  (puts the scripts folder on sys.path)
from tests.fakes.candidates import ACCOUNT_EMAIL, inline, make, pack

from mail_that_matters import domains, grouping, handoff, matching, packs, prefs, signals, sender_check, stage1
from mail_that_matters.auth_results import AuthResult
from mail_that_matters.sender_check import check_sender

BALANCED = "(" * 1500 + ")" * 1500
BALANCED_WITH_ADDRESS = "(" * 1500 + "x@example.org" + ")" * 1500
DEEP_RUN = "(" * 5000
HOSTILE = (BALANCED, BALANCED_WITH_ADDRESS, DEEP_RUN)
# Each hostile run next to something that reads as an address.
SHAPES = ("{v}", "Bob <bob@example.com> {v}", "{v} <bob@example.com>", '"Bob" {v}')
TOTALS = {"new": 1, "accounts": 1, "skipped_backlog": 0}


def shapes():
    return [shape.format(v=value) for value in HOSTILE for shape in SHAPES]


class AddressReadingTest(unittest.TestCase):
    def test_address_domain_never_raises_and_reads_no_domain_it_could_not_parse(self):
        for value in shapes():
            with self.subTest(value=value[:12] + "..." + value[-12:]):
                self.assertIn(domains.address_domain(value), ("", "example.com", "example.org"))
        self.assertEqual(domains.address_domain(BALANCED), "")

    def test_a_nested_header_is_ambiguous_not_read_around_the_parser(self):
        # No fallback to a regex that would read a domain out of text the parser refused.
        self.assertEqual(domains.address_domain("Bob <bob@example.com> " + BALANCED), "")
        self.assertEqual(matching.sender_domain("Bob <bob@example.com> " + BALANCED), "")
        self.assertEqual(matching.sender_address("Bob <bob@example.com> " + BALANCED), "")

    def test_sender_domain_and_address_never_raise(self):
        for value in shapes():
            with self.subTest(value=value[:12] + "..." + value[-12:]):
                self.assertIsInstance(matching.sender_domain(value), str)
                self.assertIsInstance(matching.sender_address(value), str)

    def test_a_hostile_sender_never_matches_the_important_list_or_a_sender_rule(self):
        important = {"bob@example.com", "example.com"}
        rule = prefs.parse_rule("ignore from:bob@example.com")
        domain_rule = prefs.parse_rule("ignore domain:example.com")
        for value in (BALANCED, "Bob <bob@example.com> " + BALANCED):
            with self.subTest(value=value[:12]):
                self.assertFalse(prefs.is_important_sender(value, important))
                self.assertFalse(prefs.rule_matches(rule, value, "s"))
                self.assertFalse(prefs.rule_matches(domain_rule, value, "s"))

    def test_a_pack_rule_tied_to_a_sender_domain_does_not_fire_for_a_hostile_sender(self):
        google_ads = pack("google-ads")
        value = "Google Ads <ads@accounts.google.com> " + BALANCED
        self.assertEqual(packs.match(google_ads, value, "Payment declined", "Your payment was declined"), [])


class ToHeaderTest(unittest.TestCase):
    def _signals(self, c):
        return signals.score(c, important=set(), rules=[], packs=[], account_email=ACCOUNT_EMAIL)[1]

    def test_a_hostile_to_value_scores_without_raising_and_is_not_counted_as_mine(self):
        for value in HOSTILE:
            with self.subTest(value=value[:12]):
                c = inline({"To": value, "In-Reply-To": "<x@example.org>"})
                self.assertNotIn("reply_to_you", self._signals(c))

    def test_the_other_to_headers_still_count(self):
        raw = (f"From: Sam <sam@example.org>\r\nTo: {BALANCED}\r\nTo: Demo <{ACCOUNT_EMAIL}>\r\n"
               "In-Reply-To: <x@example.org>\r\nSubject: Hello\r\n\r\nHello.\r\n").encode()
        self.assertIn("reply_to_you", self._signals(make(raw)))


class SenderCheckTest(unittest.TestCase):
    EVIL = AuthResult(authserv_id="mx.example.net", dmarc="pass", header_from="example.org")

    def test_display_names_of_a_hostile_from_never_raise(self):
        for value in HOSTILE:
            with self.subTest(value=value[:12]):
                self.assertIsInstance(sender_check._names_in(value), list)

    def test_a_hostile_from_is_never_verified(self):
        for value in HOSTILE:
            with self.subTest(value=value[:12]):
                message = email.message_from_string(f"From: {value}\r\nSubject: s\r\n\r\n")
                self.assertNotEqual(check_sender(message, self.EVIL, []).status, "verified")


class PipelineTest(unittest.TestCase):
    def test_a_hostile_from_is_not_dropped_by_the_sender_rules(self):
        for value in HOSTILE:
            with self.subTest(value=value[:12]):
                c = inline({"From": value})
                self.assertIsNone(stage1.drop_reason(c, important=set(), rules=[], packs=[]))

    def test_a_hostile_from_is_grouped_alone_and_handed_over(self):
        for value in HOSTILE:
            with self.subTest(value=value[:12]):
                c = inline({"From": f"Bob <bob@example.com> {value}"})
                groups = grouping.group([c])
                out = handoff.level1(groups, Counter(), [], TOTALS, 5)
                self.assertEqual(len(out["items"]), 1)


if __name__ == "__main__":
    unittest.main()
