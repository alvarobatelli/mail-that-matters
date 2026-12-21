import email
import time
import unittest

from mail_that_matters.auth_results import AuthResult, topmost_trusted
from mail_that_matters.backends.demo import DEMO_AUTHSERV_ID, DEMO_ROOT
from mail_that_matters.sender_check import SenderVerdict, check_sender

BRANDS = [("Google Ads", ["google.com"]), ("Google", ["google.com"])]


def msg(from_value="Alice <alice@example.com>", *, bytes_value=None):
    if bytes_value is not None:
        return email.message_from_bytes(b"From: " + bytes_value + b"\r\nSubject: s\r\n\r\n")
    return email.message_from_string(f"From: {from_value}\r\nSubject: s\r\n\r\n")


def auth(**fields):
    return AuthResult(authserv_id="mx.example.net", **fields)


def demo_verdict(prefix):
    path = next(DEMO_ROOT.glob(f"{prefix}-*.eml"))
    message = email.message_from_bytes(path.read_bytes())
    return check_sender(message, topmost_trusted(message, [DEMO_AUTHSERV_ID]), BRANDS)


class VerifiedTest(unittest.TestCase):
    def test_dmarc_pass_verified(self):
        verdict = check_sender(msg(), auth(dmarc="pass", header_from="example.com"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("verified", []))

    def test_dmarc_pass_without_header_from_verified(self):
        self.assertEqual(check_sender(msg(), auth(dmarc="pass"), BRANDS).status, "verified")

    def test_header_from_compares_after_case_and_final_dot(self):
        verdict = check_sender(msg(), auth(dmarc="pass", header_from="Example.COM."), BRANDS)
        self.assertEqual(verdict.status, "verified")

    def test_forwarded_spf_fail_dkim_aligned_is_verified(self):
        verdict = check_sender(msg(), auth(spf="fail", dkim=[("pass", "example.com")]), BRANDS)
        self.assertEqual(verdict, SenderVerdict("verified", []))

    def test_dkim_for_a_subdomain_of_from_is_aligned(self):
        verdict = check_sender(msg(), auth(dkim=[("pass", "mail.example.com")]), BRANDS)
        self.assertEqual(verdict.status, "verified")

    def test_spf_fail_with_dmarc_pass_stays_verified(self):
        verdict = check_sender(msg(), auth(spf="fail", dmarc="pass", header_from="example.com"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("verified", []))

    def test_real_brand_sender_is_verified(self):
        message = msg('"Google Ads" <ads@accounts.google.com>')
        verdict = check_sender(message, auth(dmarc="pass", header_from="accounts.google.com"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("verified", []))


class NotVerifiedTest(unittest.TestCase):
    def test_dmarc_fail_is_suspicious(self):
        verdict = check_sender(msg(), auth(dmarc="fail", header_from="example.com"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("suspicious", ["dmarc_fail"]))

    def test_dmarc_fail_beats_an_aligned_dkim_pass(self):
        verdict = check_sender(msg(), auth(dmarc="fail", dkim=[("pass", "example.com")]), BRANDS)
        self.assertEqual(verdict.status, "suspicious")
        self.assertEqual(verdict.reasons, ["dmarc_fail"])

    def test_spf_fail_alone_suspicious(self):
        verdict = check_sender(msg(), auth(spf="fail"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("suspicious", ["spf_fail_no_dkim"]))

    def test_spf_softfail_with_unaligned_dkim_suspicious(self):
        verdict = check_sender(msg(), auth(spf="softfail", dkim=[("pass", "example.net")]), BRANDS)
        self.assertEqual(verdict, SenderVerdict("suspicious", ["spf_fail_no_dkim"]))

    def test_no_header_unverified(self):
        self.assertEqual(check_sender(msg(), None, BRANDS), SenderVerdict("unverified", ["no_auth_results"]))

    def test_auth_without_a_pass_is_unverified_without_reasons(self):
        verdict = check_sender(msg(), auth(spf="none", dkim=[("none", "")], dmarc="none"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("unverified", []))

    def test_unaligned_dkim_alone_never_makes_a_message_suspicious(self):
        verdict = check_sender(msg(), auth(dkim=[("pass", "esp.example.net")]), BRANDS)
        self.assertEqual(verdict, SenderVerdict("unverified", []))

    def test_dkim_for_a_sibling_domain_does_not_verify(self):
        message = msg("Alice <alice@news.example.com>")
        verdict = check_sender(message, auth(dkim=[("pass", "mail.example.com")]), BRANDS)
        self.assertEqual(verdict.status, "unverified")

    def test_dmarc_pass_for_another_header_from_does_not_verify(self):
        verdict = check_sender(msg(), auth(dmarc="pass", header_from="example.org"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("unverified", ["dmarc_header_from_mismatch"]))

    def test_dmarc_header_from_mismatch_then_spf_fail_is_suspicious(self):
        verdict = check_sender(msg(), auth(dmarc="pass", header_from="example.org", spf="fail"), BRANDS)
        self.assertEqual(verdict.status, "suspicious")
        self.assertEqual(verdict.reasons, ["spf_fail_no_dkim", "dmarc_header_from_mismatch"])

    def test_dmarc_pass_does_not_verify_a_message_with_no_usable_from(self):
        verdict = check_sender(msg("not an address"), auth(dmarc="pass"), BRANDS)
        self.assertEqual(verdict.status, "unverified")


class ImpersonationTest(unittest.TestCase):
    def test_display_name_spoof_on_verified_gmail(self):
        message = msg('"Google Ads" <ads.billing@gmail.com>')
        verdict = check_sender(message, auth(dmarc="pass", header_from="gmail.com"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("suspicious", ["display_name_spoof"]))

    def test_display_name_spoof_ignores_case_and_accents(self):
        message = msg('"G\u00d6\u00d6GLE ADS Team" <x@example.org>')
        verdict = check_sender(message, auth(dmarc="pass"), BRANDS)
        self.assertEqual(verdict.status, "suspicious")
        self.assertIn("display_name_spoof", verdict.reasons)

    def test_encoded_word_display_name_is_decoded(self):
        message = msg("=?utf-8?B?R8O2w7ZnbGUgQWRz?= <x@example.org>")  # "Google Ads" with o-umlauts
        self.assertIn("display_name_spoof", check_sender(message, None, BRANDS).reasons)

    def test_raw_utf8_display_name_is_decoded(self):
        message = msg(bytes_value='"G\u00f6\u00f6gle Ads" <x@example.org>'.encode("utf-8"))
        self.assertIn("display_name_spoof", check_sender(message, None, BRANDS).reasons)

    def test_brand_must_match_whole_words(self):
        message = msg('"Googleplex Fans" <fans@example.org>')
        verdict = check_sender(message, auth(dmarc="pass"), [("Google", ["google.com"])])
        self.assertEqual(verdict, SenderVerdict("verified", []))

    def test_brand_with_several_words_matches_across_spacing(self):
        message = msg('"The  Google   Ads, Billing" <x@example.org>')
        self.assertIn("display_name_spoof", check_sender(message, None, BRANDS).reasons)

    def test_empty_display_name_never_matches(self):
        verdict = check_sender(msg("<ads@example.org>"), None, BRANDS)
        self.assertEqual(verdict, SenderVerdict("unverified", ["no_auth_results"]))
        self.assertEqual(check_sender(msg("ads@example.org"), None, [("", ["google.com"])]).reasons,
                         ["no_auth_results"])

    def test_brand_domain_must_end_on_a_label_boundary(self):
        message = msg('"Example" <x@evilmail.example.com>')
        verdict = check_sender(message, None, [("Example", ["mail.example.com"])])
        self.assertIn("display_name_spoof", verdict.reasons)
        message = msg('"Google" <x@google.com.evil.example>')
        self.assertIn("display_name_spoof", check_sender(message, None, BRANDS).reasons)

    def test_two_addresses_in_from_cannot_pass_as_the_brand(self):
        message = msg('"Google Ads" <a@google.com>, <b@example.org>')
        verdict = check_sender(message, auth(dmarc="pass", header_from="google.com"), BRANDS)
        self.assertEqual(verdict.status, "suspicious")

    def test_two_from_headers_are_ambiguous(self):
        message = email.message_from_string(
            "From: Alice <alice@example.com>\r\nFrom: Bob <bob@example.com>\r\nSubject: s\r\n\r\n")
        verdict = check_sender(message, auth(dmarc="pass", header_from="example.com"), BRANDS)
        self.assertEqual(verdict.status, "unverified")

    def test_lookalike_g00gle(self):
        message = msg('"Billing" <billing@g00gle.com>')
        verdict = check_sender(message, auth(dmarc="pass", header_from="g00gle.com"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("suspicious", ["lookalike_domain:Google Ads"]))

    def test_lookalike_names_the_brand_that_owns_the_domain(self):
        brands = [("Example Pay", ["example.org"]), ("Google", ["google.com"])]
        verdict = check_sender(msg("Bob <b@g00gle.com>"), None, brands)
        self.assertEqual(verdict.reasons, ["no_auth_results", "lookalike_domain:Google"])

    def test_reasons_are_unique_and_in_rule_order(self):
        message = msg('"Google" <x@g00gle.com>')
        verdict = check_sender(message, auth(dmarc="fail", spf="fail"), BRANDS)
        self.assertEqual(verdict.status, "suspicious")
        self.assertEqual(verdict.reasons, [
            "dmarc_fail", "spf_fail_no_dkim", "display_name_spoof", "lookalike_domain:Google Ads"])

    def test_no_brands_means_no_impersonation_checks(self):
        message = msg('"Google Ads" <x@g00gle.com>')
        self.assertEqual(check_sender(message, auth(dmarc="pass"), []).status, "verified")


def raw(*from_lines):
    return email.message_from_string("".join(f"From: {line}\r\n" for line in from_lines) + "Subject: s\r\n\r\n")


class SpoofGapTest(unittest.TestCase):
    EVIL = auth(dmarc="pass", header_from="evil.example")

    def test_second_from_header_without_a_display_name_check_gap(self):
        verdict = check_sender(raw("Google", "x@evil.example"), self.EVIL, BRANDS)
        self.assertEqual(verdict.status, "suspicious")
        self.assertIn("display_name_spoof", verdict.reasons)

    def test_two_from_headers_never_verify(self):
        verdict = check_sender(raw("x@evil.example", "y@evil.example"), self.EVIL, BRANDS)
        self.assertEqual(verdict.status, "unverified")

    def test_from_value_without_an_at_sign_is_ambiguous(self):
        verdict = check_sender(raw("Google"), auth(dmarc="pass"), BRANDS)
        self.assertEqual(verdict.status, "suspicious")
        self.assertIn("display_name_spoof", verdict.reasons)

    def test_group_syntax_is_ambiguous_and_its_label_is_a_display_name(self):
        for value in ("Google Security: x@evil.example;", '"Google Security": x@evil.example;'):
            with self.subTest(value=value):
                verdict = check_sender(raw(value), self.EVIL, BRANDS)
                self.assertEqual(verdict.status, "suspicious")
                self.assertIn("display_name_spoof", verdict.reasons)

    def test_plain_group_without_a_brand_never_verifies(self):
        verdict = check_sender(raw("Team: x@evil.example;"), self.EVIL, BRANDS)
        self.assertEqual(verdict.status, "unverified")

    def test_pathological_from_is_fast(self):
        message = raw('"\\' * 50_000)
        started = time.monotonic()
        verdict = check_sender(message, self.EVIL, BRANDS)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertIn(verdict.status, {"unverified", "suspicious"})

    def test_oversized_from_is_ambiguous_but_its_head_is_checked(self):
        message = raw('"Google Ads" <' + "a" * 5000 + "@evil.example>")
        verdict = check_sender(message, self.EVIL, BRANDS)
        self.assertEqual(verdict.status, "suspicious")
        self.assertIn("display_name_spoof", verdict.reasons)
        plain = raw("<" + "a" * 5000 + "@evil.example>")
        self.assertEqual(check_sender(plain, self.EVIL, BRANDS).status, "unverified")

    def test_disguised_brand_names_are_caught(self):
        names = ["Goo\u200bgle Ads", "Goo\u00adgle", "G\u03bf\u03bfgle", "G\u043e\u043egle Ads", "G00gle",
                 "Google\u2122 Ads", "Google\u00ae", "GOOGLE\u2122", "G\u043e\u043egle\u200b Ads", "Google\u2060"]
        for name in names:
            with self.subTest(name=name):
                verdict = check_sender(msg(f'"{name}" <x@evil.example>'), self.EVIL, BRANDS)
                self.assertEqual(verdict.status, "suspicious")
                self.assertIn("display_name_spoof", verdict.reasons)

    def test_similar_words_are_still_not_the_brand(self):
        for name in ("Googleplex Fans", "Goog1eplex", "Gooooogle"):
            with self.subTest(name=name):
                verdict = check_sender(msg(f'"{name}" <x@evil.example>'), self.EVIL, [("Google", ["google.com"])])
                self.assertNotIn("display_name_spoof", verdict.reasons)

    def test_lone_surrogate_in_from_never_raises(self):
        for value in ("\ud800 <x@example.com>", "\udc80 <x@example.com>", '"G\ud800ogle" <x@example.com>'):
            with self.subTest(value=ascii(value)):
                verdict = check_sender(raw(value), None, BRANDS)
                self.assertIn(verdict.status, {"unverified", "suspicious"})

    def test_idn_sender_matches_a_punycode_header_from(self):
        message = msg("Bob <bob@b\u00fccher.example>")
        verdict = check_sender(message, auth(dmarc="pass", header_from="xn--bcher-kva.example"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("verified", []))
        verdict = check_sender(message, auth(dkim=[("pass", "xn--bcher-kva.example")]), BRANDS)
        self.assertEqual(verdict.status, "verified")

    def test_accents_never_make_two_domains_equal(self):
        message = msg("Bob <bob@b\u00fccher.example>")
        verdict = check_sender(message, auth(dmarc="pass", header_from="bucher.example"), BRANDS)
        self.assertEqual(verdict, SenderVerdict("unverified", ["dmarc_header_from_mismatch"]))


def distinct_chars(count: int) -> str:
    base = 0x4E00 if count <= 4000 else 0x20000
    return "".join(chr(base + i) for i in range(count))


class BoundedWorkTest(unittest.TestCase):
    def check_fast(self, message, result):
        started = time.monotonic()
        verdict = check_sender(message, result, BRANDS)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertNotEqual(verdict.status, "verified")
        return verdict

    def test_long_non_ascii_from_domain_is_cheap_and_never_verified(self):
        for count in (4000, 40_000, 100_000):
            label = distinct_chars(count)
            with self.subTest(count=count):
                self.check_fast(msg(f"Bob <bob@{label}.example>"),
                                auth(dmarc="pass", header_from=f"{label}.example"))
                self.check_fast(msg(f"Bob <bob@{label}.example>"), auth(dkim=[("pass", f"{label}.example")]))

    def test_long_non_ascii_header_from_is_cheap(self):
        for count in (4000, 40_000, 100_000):
            with self.subTest(count=count):
                label = distinct_chars(count)
                self.check_fast(msg(), auth(dmarc="pass", header_from=f"{label}.example"))

    def test_many_from_headers_are_cheap_and_ambiguous(self):
        self.check_fast(raw(*["x@evil.example"] * 3000), SpoofGapTest.EVIL)

    def test_only_the_first_five_from_headers_are_read_for_names(self):
        verdict = check_sender(raw("a", "b", "c", "d", "Google", "x@evil.example"), SpoofGapTest.EVIL, BRANDS)
        self.assertEqual(verdict.status, "suspicious")
        self.assertIn("display_name_spoof", verdict.reasons)
        six = check_sender(raw("a@evil.example", "b", "c", "d", "e", "Google"), SpoofGapTest.EVIL, BRANDS)
        self.assertEqual(six.status, "unverified")  # past the fifth value nothing is read, and nothing verifies

    def test_many_long_from_headers_are_cheap(self):
        value = '"Bob" <' + "a" * 3500 + "@evil.example>"
        self.check_fast(raw(*[value] * 3000), SpoofGapTest.EVIL)


class OutsideTheMailboxTest(unittest.TestCase):
    EVIL = auth(dmarc="pass", header_from="evil.example")

    def test_brand_text_next_to_the_mailbox_is_a_display_name(self):
        values = ["Bob <x@evil.example>, Google Ads: ;", "<x@evil.example>, Google: ;", "<x@evil.example> Google",
                  '<x@evil.example> "Google"', "Google x@evil.example", "x@evil.example (Google Ads)",
                  "Google;x@evil.example", "Google,x@evil.example"]
        for value in values:
            with self.subTest(value=value):
                verdict = check_sender(raw(value), self.EVIL, BRANDS)
                self.assertEqual(verdict.status, "suspicious")
                self.assertIn("display_name_spoof", verdict.reasons)

    def test_brand_word_before_an_unclosed_delimiter_is_a_display_name(self):
        for value in ("Google<x@evil.example,", 'Google"x@evil.example', "Google<<x@evil.example"):
            with self.subTest(value=value):
                verdict = check_sender(raw(value), self.EVIL, BRANDS)
                self.assertEqual(verdict.status, "suspicious")
                self.assertIn("display_name_spoof", verdict.reasons)

    def test_brand_word_glued_to_an_address_by_any_delimiter_never_verifies(self):
        shapes = ("Google{d}x@evil.example", "x@evil.example{d}Google", "Google{d}x@evil.example{d}",
                  "Bob <x@evil.example>{d}Google", "Google{d}{d}x@evil.example", "Google Ads{d}x@evil.example")
        for delimiter in ('<', '>', '"', '(', ')', '[', ']', "\\", ",", ";", ":", "<<", ",<", "<\"", " "):
            for shape in shapes:
                value = shape.format(d=delimiter)
                with self.subTest(value=value):
                    self.assertNotEqual(check_sender(raw(value), self.EVIL, BRANDS).status, "verified")

    def test_delimiters_in_ordinary_senders_do_not_cost_them_their_verdict(self):
        good = auth(dmarc="pass", header_from="example.com")
        for value in ("Bob Smith <bob@example.com>", '"Smith, Bob" <bob@example.com>',
                      "Bob (work) <bob@example.com>", '"Bob [work]" <bob@example.com>'):
            with self.subTest(value=value):
                self.assertEqual(check_sender(raw(value), good, BRANDS), SenderVerdict("verified", []))

    def test_deeply_nested_comments_never_raise_and_never_verify(self):
        verdict = check_sender(raw("(" * 600 + ")" * 600), self.EVIL, BRANDS)
        self.assertNotEqual(verdict.status, "verified")
        verdict = check_sender(raw("(" * 600 + "x@evil.example" + ")" * 600), self.EVIL, BRANDS)
        self.assertNotEqual(verdict.status, "verified")

    def test_a_colon_outside_quotes_comments_and_brackets_makes_a_group(self):
        verdict = check_sender(raw("Bob <x@evil.example>, Team: ;"), self.EVIL, BRANDS)
        self.assertEqual(verdict.status, "unverified")

    def test_ordinary_senders_stay_verified(self):
        good = auth(dmarc="pass", header_from="example.com")
        for value in ("Bob Smith <bob@example.com>", '"Smith, Bob" <bob@example.com>', "bob@example.com",
                      '"Re: Hello" <bob@example.com>', "Bob <bob@example.com> (note: hi)", "<bob@example.com>"):
            with self.subTest(value=value):
                self.assertEqual(check_sender(raw(value), good, BRANDS), SenderVerdict("verified", []))

    def test_invisible_characters_inside_a_name_cannot_split_the_brand_from_its_words(self):
        for name in ("Google\u200bSupport", "Google\u2060Support", "Google\u00adSupport", "Google\u200dSecurity"):
            with self.subTest(name=ascii(name)):
                verdict = check_sender(msg(f'"{name}" <x@evil.example>'), self.EVIL, BRANDS)
                self.assertEqual(verdict.status, "suspicious")
                self.assertIn("display_name_spoof", verdict.reasons)


class RobustnessTest(unittest.TestCase):
    def test_malformed_or_missing_from_never_raises(self):
        values = ["", "not an address", "<>", "a@", "@b", "Name <a@b", '"unterminated <a@b.example>',
                  "a@b@c.example", "(comment", "<a@b.example>, ", "G\u00f6\u00f6gle <x@\u00e9xample.example>"]
        for value in values:
            for result in (None, auth(), auth(dmarc="pass", header_from="example.com"), auth(spf="fail")):
                with self.subTest(value=value, result=result):
                    verdict = check_sender(msg(value), result, BRANDS)
                    self.assertIn(verdict.status, {"verified", "unverified", "suspicious"})

    def test_message_without_from_header(self):
        message = email.message_from_string("Subject: no sender\r\n\r\n")
        self.assertEqual(check_sender(message, None, BRANDS), SenderVerdict("unverified", ["no_auth_results"]))

    def test_header_only_message(self):
        message = email.message_from_string("From: Alice <alice@example.com>\r\nSubject: header only")
        self.assertEqual(check_sender(message, auth(dmarc="pass"), BRANDS).status, "verified")

    def test_undecodable_bytes_in_from(self):
        message = msg(bytes_value=b'"Google \xff\xfe Ads" <x@example.org>')
        self.assertIn(check_sender(message, None, BRANDS).status, {"unverified", "suspicious"})

    def test_bad_encoded_word_never_raises(self):
        message = msg("=?bogus-charset?Q?Google?= <x@example.org>")
        self.assertIsInstance(check_sender(message, None, BRANDS), SenderVerdict)

    def test_non_ascii_domain_in_from(self):
        message = msg('"Google Ads" <x@g\u043e\u043egle.com>')
        verdict = check_sender(message, None, BRANDS)
        self.assertEqual(verdict.status, "suspicious")
        self.assertIn("lookalike_domain:Google Ads", verdict.reasons)

    def test_verdict_reasons_are_a_fresh_list(self):
        self.assertIsNot(SenderVerdict("verified").reasons, SenderVerdict("verified").reasons)


class DemoFixtureTest(unittest.TestCase):
    def test_google_ads_payment_declined_is_verified(self):
        self.assertEqual(demo_verdict("01"), SenderVerdict("verified", []))

    def test_scam_display_name_is_suspicious(self):
        verdict = demo_verdict("09")
        self.assertEqual(verdict.status, "suspicious")
        self.assertIn("display_name_spoof", verdict.reasons)

    def test_lookalike_domain_is_suspicious(self):
        verdict = demo_verdict("10")
        self.assertEqual(verdict.status, "suspicious")
        self.assertTrue({"lookalike_domain:Google Ads", "lookalike_domain:Google"} & set(verdict.reasons))

    def test_forged_pass_below_the_real_header_is_suspicious(self):
        verdict = demo_verdict("12")
        self.assertEqual(verdict.status, "suspicious")
        self.assertIn("dmarc_fail", verdict.reasons)

    def test_every_demo_message_gets_a_verdict(self):
        for path in sorted(DEMO_ROOT.glob("*.eml")):
            with self.subTest(fixture=path.name):
                message = email.message_from_bytes(path.read_bytes())
                result = topmost_trusted(message, [DEMO_AUTHSERV_ID])
                self.assertIn(check_sender(message, result, BRANDS).status,
                              {"verified", "unverified", "suspicious"})


if __name__ == "__main__":
    unittest.main()
