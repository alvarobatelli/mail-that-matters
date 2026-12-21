import email
import unittest

from mail_that_matters.auth_results import AuthResult, aligned_dkim_pass, parse, topmost_trusted
from mail_that_matters.backends.demo import DEMO_AUTHSERV_ID, DEMO_ROOT
from mail_that_matters.domains import address_domain, fold, org_domain

GMAIL_HEADER = (
    "mx.google.com;\r\n"
    "       dkim=pass header.i=@example.com header.s=selector1 header.b=AbCdEfGh;\r\n"
    "       spf=pass (google.com: domain of bounces@mail.example.com designates "
    "sender as permitted sender) smtp.mailfrom=bounces@mail.example.com;\r\n"
    "       dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=example.com"
)


def message(*auth_values, body="Hello\r\n"):
    lines = [f"Authentication-Results: {value}" for value in auth_values]
    lines += ["From: Sender <sender@example.com>", "Subject: test", "", body]
    return email.message_from_string("\r\n".join(lines))


def demo_message(prefix):
    path = next(DEMO_ROOT.glob(f"{prefix}-*.eml"))
    return email.message_from_bytes(path.read_bytes())


class ParseTest(unittest.TestCase):
    def test_parse_gmail_header(self):
        result = parse(GMAIL_HEADER)
        self.assertEqual(result.authserv_id, "mx.google.com")
        self.assertEqual(result.spf, "pass")
        self.assertEqual(result.dkim, [("pass", "example.com")])
        self.assertEqual(result.dmarc, "pass")
        self.assertEqual(result.header_from, "example.com")

    def test_parse_with_comments(self):
        value = (
            "mx.example.net (internal (nested) comment; with semicolon) 1;"
            " spf=pass (note: \"quoted\" part) smtp.mailfrom=example.org;"
            " dkim=fail (bad signature) header.d=Example.COM (second) header.s=s1;"
            " dkim=pass header.d=mail.example.net;"
            " dmarc=fail (p=NONE) header.from=Example.com"
        )
        result = parse(value)
        self.assertEqual(result.authserv_id, "mx.example.net")
        self.assertEqual(result.spf, "pass")
        self.assertEqual(result.dkim, [("fail", "example.com"), ("pass", "mail.example.net")])
        self.assertEqual(result.dmarc, "fail")
        self.assertEqual(result.header_from, "example.com")

    def test_parse_is_case_insensitive_and_lowercases_values(self):
        result = parse("MX.Example.NET; SPF=PASS; DKIM=PASS HEADER.D=Example.COM; DMARC=Fail HEADER.FROM=Example.COM")
        self.assertEqual(result.authserv_id, "mx.example.net")
        self.assertEqual(result.spf, "pass")
        self.assertEqual(result.dkim, [("pass", "example.com")])
        self.assertEqual(result.dmarc, "fail")
        self.assertEqual(result.header_from, "example.com")

    def test_header_d_wins_over_header_i(self):
        result = parse("mx.example.net; dkim=pass header.i=@other.example.org header.d=example.com")
        self.assertEqual(result.dkim, [("pass", "example.com")])

    def test_dkim_without_domain_keeps_empty_domain(self):
        self.assertEqual(parse("mx.example.net; dkim=none").dkim, [("none", "")])

    def test_order_of_methods_does_not_matter(self):
        result = parse("mx.example.net; dmarc=pass header.from=example.com; dkim=pass header.d=example.com; spf=fail")
        self.assertEqual((result.spf, result.dmarc), ("fail", "pass"))
        self.assertEqual(result.dkim, [("pass", "example.com")])

    def test_none_marker_gives_empty_fields(self):
        result = parse("mx.example.net; none")
        self.assertEqual(result, AuthResult("mx.example.net", None, [], None, None))

    def test_parse_never_raises_on_garbage(self):
        for value in ["", "   ", "(only a comment)", "mx.example.net (unbalanced; spf=pass",
                      "mx.example.net) spf=pass", "mx.example.net spf=pass dkim=pass",
                      "spf=pass; dkim=pass header.d=example.com", ";;;", "mx.example.net; =; ===;",
                      'mx.example.net; dkim=pass header.d="example.com', "\x00\xff", None, 42]:
            with self.subTest(value=value):
                result = parse(value)
                self.assertTrue(result is None or isinstance(result, AuthResult))

    def test_missing_semicolon_gives_no_fields(self):
        result = parse("mx.example.net spf=pass dkim=pass header.d=example.com")
        self.assertEqual(result, AuthResult("mx.example.net", None, [], None, None))

    def test_missing_authserv_id_is_rejected(self):
        self.assertIsNone(parse("spf=pass; dkim=pass header.d=example.com"))
        self.assertIsNone(parse("(just a comment)"))


class TopmostTrustedTest(unittest.TestCase):
    def test_topmost_trusted_ignores_forged_below(self):
        msg = message(
            "mx.example.net; spf=fail; dkim=none; dmarc=fail header.from=example.com",
            "mx.example.net; spf=pass; dkim=pass header.d=example.com; dmarc=pass header.from=example.com",
        )
        result = topmost_trusted(msg, ["mx.example.net"])
        self.assertEqual(result.dmarc, "fail")
        self.assertEqual(result.dkim, [("none", "")])

    def test_untrusted_id_on_top_is_skipped(self):
        msg = message(
            "evil.example; dkim=pass header.d=example.com; dmarc=pass header.from=example.com",
            "mx.google.com; dkim=fail header.d=example.com; dmarc=fail header.from=example.com",
        )
        result = topmost_trusted(msg, ["mx.google.com"])
        self.assertEqual(result.authserv_id, "mx.google.com")
        self.assertEqual(result.dmarc, "fail")

    def test_no_trusted_header_gives_none(self):
        msg = message("evil.example; dmarc=pass header.from=example.com")
        self.assertIsNone(topmost_trusted(msg, ["mx.google.com"]))
        self.assertIsNone(topmost_trusted(message(), ["mx.google.com"]))

    def test_suffix_entry_matches_subdomains_only(self):
        msg = message("mx1.mail.example.net; dmarc=pass header.from=example.com")
        self.assertEqual(topmost_trusted(msg, [".example.net"]).dmarc, "pass")
        self.assertIsNone(topmost_trusted(msg, [".example.org"]))
        self.assertIsNone(topmost_trusted(message("example.net; dmarc=pass"), [".example.net"]))
        self.assertIsNone(topmost_trusted(message("evilexample.net; dmarc=pass"), [".example.net"]))

    def test_exact_match_ignores_case_and_final_dot(self):
        msg = message("MX.Example.NET.; dmarc=pass header.from=example.com")
        self.assertEqual(topmost_trusted(msg, ["mx.example.net"]).dmarc, "pass")
        self.assertEqual(topmost_trusted(msg, ["MX.EXAMPLE.NET."]).dmarc, "pass")
        self.assertIsNone(topmost_trusted(msg, ["example.net"]))

    def test_empty_list_trusts_only_the_first_header(self):
        msg = message("evil.example; dmarc=pass", "mx.example.net; dmarc=fail")
        self.assertEqual(topmost_trusted(msg, []).authserv_id, "evil.example")
        self.assertIsNone(topmost_trusted(message(), []))

    def test_unparseable_header_on_top_is_skipped_when_ids_are_listed(self):
        msg = message("(garbage)", "mx.example.net; dmarc=fail header.from=example.com")
        self.assertEqual(topmost_trusted(msg, ["mx.example.net"]).dmarc, "fail")

    def test_demo_fixture_with_forged_pass_below_reads_the_top(self):
        msg = demo_message("12")
        self.assertGreater(len(msg.get_all("Authentication-Results")), 1)
        self.assertIn("dmarc=pass", msg.get_payload())
        result = topmost_trusted(msg, [DEMO_AUTHSERV_ID])
        self.assertEqual(result.dmarc, "fail")
        self.assertEqual(result.spf, "fail")
        self.assertFalse(aligned_dkim_pass(result, "google.com"))

    def test_demo_fixture_google_ads_is_aligned(self):
        msg = demo_message("01")
        result = topmost_trusted(msg, [DEMO_AUTHSERV_ID])
        self.assertEqual(result.dkim, [("pass", "google.com")])
        self.assertEqual(result.header_from, "google.com")
        self.assertTrue(aligned_dkim_pass(result, address_domain(msg["From"])))


class AlignmentTest(unittest.TestCase):
    def result(self, *dkim):
        return AuthResult("mx.example.net", None, list(dkim), None, None)

    def test_alignment_subdomain(self):
        auth = parse("mx.example.net; dkim=pass header.d=mail.example.com")
        self.assertTrue(aligned_dkim_pass(auth, "example.com"))

    def test_alignment_needs_a_pass(self):
        self.assertFalse(aligned_dkim_pass(self.result(("fail", "example.com")), "example.com"))
        self.assertFalse(aligned_dkim_pass(self.result(("neutral", "example.com")), "example.com"))

    def test_alignment_any_passing_signature_counts(self):
        auth = self.result(("fail", "example.com"), ("pass", "bounce.example.net"), ("pass", "example.com"))
        self.assertTrue(aligned_dkim_pass(auth, "example.com"))

    def test_alignment_rejects_other_domains(self):
        auth = self.result(("pass", "example.net"))
        self.assertFalse(aligned_dkim_pass(auth, "example.com"))
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "example.com.evil.example")), "example.com"))
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "")), ""))
        self.assertFalse(aligned_dkim_pass(self.result(), "example.com"))

    def test_alignment_fails_closed_for_unlisted_registries(self):
        for attacker, bank in [("attacker.co.za", "bank.co.za"), ("attacker.com.sg", "bank.com.sg"),
                               ("attacker.com.co", "bank.com.co"), ("attacker.co.nz", "bank.co.nz"),
                               ("attacker.com.tr", "bank.com.tr")]:
            with self.subTest(attacker=attacker):
                self.assertFalse(aligned_dkim_pass(self.result(("pass", attacker)), bank))
        self.assertTrue(aligned_dkim_pass(self.result(("pass", "mail.bank.co.za")), "bank.co.za"))

    def test_alignment_from_subdomain_of_signer(self):
        self.assertTrue(aligned_dkim_pass(self.result(("pass", "example.com")), "pay.example.com"))
        self.assertTrue(aligned_dkim_pass(self.result(("pass", "Example.COM.")), "PAY.example.com."))

    def test_alignment_needs_a_label_boundary(self):
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "evilexample.com")), "example.com"))
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "example.com")), "evilexample.com"))

    def test_alignment_siblings_do_not_align(self):
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "a.example.com")), "b.example.com"))

    def test_alignment_rejects_a_bare_suffix_or_single_label(self):
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "com.br")), "bank.com.br"))
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "bank.com.br")), "com.br"))
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "com")), "example.com"))
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "example")), "example"))

    def test_alignment_with_two_label_suffix(self):
        self.assertTrue(aligned_dkim_pass(self.result(("pass", "mail.example.com.br")), "example.com.br"))
        self.assertFalse(aligned_dkim_pass(self.result(("pass", "other.com.br")), "example.com.br"))


class DomainsTest(unittest.TestCase):
    def test_org_domain_com_br(self):
        self.assertEqual(org_domain("mail.example.com.br"), "example.com.br")
        self.assertEqual(org_domain("example.com.br"), "example.com.br")
        self.assertEqual(org_domain("a.b.example.co.uk"), "example.co.uk")
        self.assertEqual(org_domain("deep.sub.example.gov.br"), "example.gov.br")

    def test_org_domain_plain(self):
        self.assertEqual(org_domain("a.b.Example.COM."), "example.com")
        self.assertEqual(org_domain("example.com"), "example.com")
        self.assertEqual(org_domain("localhost"), "localhost")
        self.assertEqual(org_domain(""), "")

    def test_address_domain(self):
        self.assertEqual(address_domain('Google Ads <Ads@Google.COM>'), "google.com")
        self.assertEqual(address_domain("user@example.com"), "example.com")
        self.assertEqual(address_domain("USER@EXAMPLE.COM."), "example.com")
        self.assertEqual(address_domain('"Boss <boss@example.net>" <real@example.com>'), "example.com")
        self.assertEqual(address_domain("<user@example.org>"), "example.org")

    def test_address_domain_without_at_is_empty(self):
        for value in ["", "no address here", "Name <nobody>", "example.com"]:
            with self.subTest(value=value):
                self.assertEqual(address_domain(value), "")

    def test_address_domain_with_several_addresses_is_empty(self):
        for value in ["Name <a@evil.example> <b@example.com>", "<a@evil.example>, <b@example.com>",
                      "a@evil.example, b@example.com", "A <a@evil.example>, B <b@example.com>"]:
            with self.subTest(value=value):
                self.assertEqual(address_domain(value), "")

    def test_address_domain_ignores_at_signs_inside_quotes(self):
        self.assertEqual(address_domain('"a@evil.example" <b@example.com>'), "example.com")
        self.assertEqual(address_domain('"a@b"@example.com'), "example.com")

    def test_fold(self):
        self.assertEqual(fold("São PAULO"), "sao paulo")
        self.assertEqual(fold("sao paulo"), "sao paulo")
        self.assertEqual(fold("Ação Ç"), "acao c")


if __name__ == "__main__":
    unittest.main()
