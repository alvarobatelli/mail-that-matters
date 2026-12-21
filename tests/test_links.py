import time
import unittest

from mail_that_matters.links import MAX_LINKS, Link, extract_links
from mail_that_matters.sanitize import MAX_HTML_CHARS, MAX_TEXT_CHARS


def anchor(href: str, text: str) -> str:
    return f'<a href="{href}">{text}</a>'


def domains(links):
    return [link.href_domain for link in links]


class HtmlLinksTest(unittest.TestCase):
    def test_link_text_href_mismatch(self):
        links = extract_links(anchor("https://evil.example/login", "https://www.google.com/account"), None)
        self.assertEqual(len(links), 1)
        link = links[0]
        self.assertEqual(link.href_domain, "evil.example")
        self.assertEqual(link.text_domain, "www.google.com")
        self.assertTrue(link.mismatch)
        self.assertFalse(link.punycode)

    def test_bare_domain_text_is_an_address(self):
        link = extract_links(anchor("https://evil.example/x", "google.com"), None)[0]
        self.assertEqual(link.text_domain, "google.com")
        self.assertTrue(link.mismatch)

    def test_same_organisation_is_not_a_mismatch(self):
        link = extract_links(anchor("https://accounts.google.com/x", "www.google.com"), None)[0]
        self.assertEqual((link.href_domain, link.text_domain), ("accounts.google.com", "www.google.com"))
        self.assertFalse(link.mismatch)

    def test_ordinary_text_has_no_text_domain(self):
        link = extract_links(anchor("https://evil.example/x", "Click here to verify"), None)[0]
        self.assertIsNone(link.text_domain)
        self.assertFalse(link.mismatch)

    def test_file_names_are_not_addresses(self):
        link = extract_links(anchor("https://files.example.com/a", "invoice.pdf"), None)[0]
        self.assertIsNone(link.text_domain)
        self.assertFalse(link.mismatch)

    def test_text_inside_nested_tags_is_collected(self):
        html = '<a href="https://evil.example/"><b>google</b><span>.com</span></a>'
        link = extract_links(html, None)[0]
        self.assertEqual(link.text, "google.com")
        self.assertEqual(link.text_domain, "google.com")
        self.assertTrue(link.mismatch)

    def test_link_punycode_flagged(self):
        href = "https://" + "g\u043e\u043egle.com".encode("idna").decode("ascii") + "/login"
        link = extract_links(anchor(href, "Sign in"), None)[0]
        self.assertTrue(link.href_domain.startswith("xn--"))
        self.assertTrue(link.punycode)

    def test_unicode_host_is_reported_as_punycode(self):
        link = extract_links(anchor("https://g\u043e\u043egle.com/login", "Sign in"), None)[0]
        self.assertTrue(link.href_domain.startswith("xn--"))
        self.assertTrue(link.punycode)

    def test_plain_host_is_not_punycode(self):
        self.assertFalse(extract_links(anchor("https://example.com/", "x"), None)[0].punycode)

    def test_userinfo_does_not_hide_the_real_host(self):
        link = extract_links(anchor("https://google.com@evil.example/path", "https://google.com"), None)[0]
        self.assertEqual(link.href_domain, "evil.example")
        self.assertTrue(link.mismatch)

    def test_backslash_is_read_the_way_a_browser_reads_it(self):
        link = extract_links(anchor("https://google.com\\@evil.example/path", "x"), None)[0]
        self.assertEqual(link.href_domain, "google.com")

    def test_port_case_and_trailing_dot_are_normalised(self):
        links = extract_links(anchor("HTTPS://Login.Example.COM.:8443/a?b=c#d", "x"), None)
        self.assertEqual(domains(links), ["login.example.com"])

    def test_whitespace_and_control_characters_in_href_are_ignored(self):
        links = extract_links(anchor("  ht\ttps://exam\nple.com/a  ", "x"), None)
        self.assertEqual(domains(links), ["example.com"])

    def test_other_schemes_and_fragments_are_skipped(self):
        html = "".join(anchor(href, "x") for href in (
            "mailto:someone@example.com", "javascript:alert(1)", "data:text/html,hi", "tel:+10000000",
            "#section", "", "/relative/path", "ftp://example.org/x", "file:///evil.example/x"))
        self.assertEqual(extract_links(html, None), [])

    def test_invalid_hosts_never_raise(self):
        html = anchor("http://[unclosed/", "x") + anchor("http://", "x") + anchor("https://:80/", "x")
        self.assertEqual(extract_links(html, None), [])

    def test_first_href_wins_like_a_browser(self):
        html = '<a href="https://good.example/" href="https://evil.example/">x</a>'
        self.assertEqual(domains(extract_links(html, None)), ["good.example"])

    def test_scheme_separators_are_read_like_a_browser(self):
        for href in ("http:evil.example/", "https:/evil.example/", "https:///evil.example/",
                     "https:\\\\evil.example/", "HTTPS:\\/evil.example", "//evil.example/x", "///evil.example/x"):
            with self.subTest(href=href):
                self.assertEqual(domains(extract_links(anchor(href, "x"), None)), ["evil.example"])

    def test_percent_encoded_host_is_decoded(self):
        self.assertEqual(domains(extract_links(anchor("https://g%30%30gle.com/", "x"), None)), ["g00gle.com"])
        self.assertEqual(domains(extract_links(anchor("https://evil.example%2f@google.com/", "x"), None)),
                         ["google.com"])

    def test_long_non_ascii_hosts_are_cheap_and_bounded(self):
        for count in (4000, 40_000, 100_000):
            label = "".join(chr(0x20000 + i if count > 4000 else 0x4E00 + i) for i in range(count))
            with self.subTest(count=count):
                started = time.monotonic()
                links = extract_links(anchor(f"https://{label}.example/x", label + ".example"), None)
                self.assertLess(time.monotonic() - started, 1.0)
                self.assertTrue(all(len(link.href_domain) <= 253 for link in links))

    def test_mismatch_does_not_trust_unlisted_registries(self):
        link = extract_links(anchor("https://evil.co.za/x", "google.co.za"), None)[0]
        self.assertTrue(link.mismatch)
        link = extract_links(anchor("https://example.com.br/x", "google.com.br"), None)[0]
        self.assertTrue(link.mismatch)
        # siblings under an unlisted registry cannot be told from strangers, so they stay a mismatch
        link = extract_links(anchor("https://www.example.co.za/", "mail.example.co.za"), None)[0]
        self.assertTrue(link.mismatch)

    def test_same_site_is_not_a_mismatch(self):
        for href, text in (("https://mail.example.com/", "example.com"), ("https://example.com/", "mail.example.com"),
                           ("https://a.example.com/", "b.example.com"), ("https://example.co.uk/", "www.example.co.uk"),
                           ("https://example.co.za/", "www.example.co.za")):
            with self.subTest(href=href, text=text):
                self.assertFalse(extract_links(anchor(href, text), None)[0].mismatch)

    def test_edge_punctuation_and_invisible_characters_do_not_hide_the_text_domain(self):
        for text in ("google.com.", "google.com \u203a", "goo\u200bgle.com", "(google.com)", "\u00abgoogle.com\u00bb",
                     "google.com]"):
            with self.subTest(text=text):
                link = extract_links(anchor("https://evil.example/", text), None)[0]
                self.assertEqual(link.text_domain, "google.com")
                self.assertTrue(link.mismatch)

    def test_unclosed_and_nested_anchors(self):
        html = '<a href="https://one.example/">one<a href="https://two.example/">two'
        self.assertEqual(domains(extract_links(html, None)), ["one.example", "two.example"])

    def test_script_content_is_not_a_link_text(self):
        html = '<a href="https://example.com/"><script>var x = "evil.example";</script>Open</a>'
        self.assertEqual(extract_links(html, None)[0].text, "Open")

    def test_html_input_is_capped(self):
        html = "<p>" + "a" * MAX_HTML_CHARS + "</p>" + anchor("https://late.example/", "late")
        self.assertEqual(extract_links(html, None), [])

    def test_link_count_is_capped_and_duplicates_collapse(self):
        many = "".join(anchor(f"https://h{i}.example/", "x") for i in range(MAX_LINKS + 50))
        self.assertEqual(len(extract_links(many, None)), MAX_LINKS)
        repeated = anchor("https://example.com/", "x") * 100
        self.assertEqual(len(extract_links(repeated, None)), 1)


class PlainTextLinksTest(unittest.TestCase):
    def test_plain_text_urls_found(self):
        text = "Visit https://example.com/a, or www.example.org/b. Also (http://example.net/c) now!"
        links = extract_links(None, text)
        self.assertEqual(domains(links), ["example.com", "www.example.org", "example.net"])
        self.assertTrue(all(not link.mismatch for link in links))
        self.assertTrue(all(link.text_domain == link.href_domain for link in links))

    def test_plain_text_punycode_and_userinfo(self):
        text = "Go to https://google.com@evil.example/x or https://xn--ggle-55da.com/y"
        links = extract_links(None, text)
        self.assertEqual(domains(links), ["evil.example", "xn--ggle-55da.com"])
        self.assertEqual([link.punycode for link in links], [False, True])

    def test_bare_domains_in_prose_are_not_links(self):
        self.assertEqual(extract_links(None, "Write to support at example.com or see invoice.pdf."), [])

    def test_text_input_is_capped(self):
        text = "x" * MAX_TEXT_CHARS + " https://late.example/"
        self.assertEqual(extract_links(None, text), [])

    def test_html_and_text_parts_are_merged_without_repeats(self):
        html = anchor("https://example.com/a", "https://example.com/a")
        links = extract_links(html, "See https://example.com/a and https://example.org/b")
        self.assertEqual(domains(links), ["example.com", "example.org"])

    def test_empty_inputs(self):
        self.assertEqual(extract_links(None, None), [])
        self.assertEqual(extract_links("", ""), [])

    def test_link_is_a_plain_value(self):
        link = Link("t", "example.com", None, False, False)
        self.assertEqual(link, Link("t", "example.com", None, False, False))


if __name__ == "__main__":
    unittest.main()
