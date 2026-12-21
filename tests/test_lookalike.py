import time
import unittest

from mail_that_matters.domains import punycode_domain
from mail_that_matters.lookalike import HOMOGLYPHS, is_brand_domain, lookalike_of, skeleton

CYRILLIC_O = "\u043e"
BRANDS = ["google.com", "gmail.com"]


def punycode(domain: str) -> str:
    return domain.encode("idna").decode("ascii")


class SkeletonTest(unittest.TestCase):
    def test_digits_become_letters(self):
        self.assertEqual(skeleton("g00gle.com"), "google.com")
        self.assertEqual(skeleton("retai1.example"), "retail.example")
        self.assertEqual(skeleton("s3cure5.example"), "secures.example")

    def test_rn_and_vv_after_single_characters(self):
        self.assertEqual(skeleton("rnarket.example"), "market.example")
        self.assertEqual(skeleton("vvebmail.example.com"), "webmail.example.com")
        self.assertEqual(skeleton("g0rn.example"), "gom.example")

    def test_lowercases_and_strips_accents(self):
        self.assertEqual(skeleton("GOOGLE.com."), "google.com.")
        self.assertEqual(skeleton("g\u00f6\u00f6gle.com"), "google.com")

    def test_cyrillic_letters_map_to_latin(self):
        self.assertEqual(skeleton(f"g{CYRILLIC_O}{CYRILLIC_O}gle.com"), "google.com")
        self.assertEqual(skeleton("\u0435\u0445\u0430mpl\u0435.com"), "example.com")
        self.assertEqual(skeleton("\u0440\u0441\u0443.example"), "pcy.example")

    def test_punycode_labels_are_decoded(self):
        self.assertEqual(skeleton(punycode(f"g{CYRILLIC_O}{CYRILLIC_O}gle.com")), "google.com")

    def test_invalid_punycode_label_never_raises(self):
        for domain in ("xn--.com", "xn--zzzzzzzz-.example.com", "xn--a.b", "xn--\u00e9.com",
                       "xn--" + "9" * 70 + ".com", ""):
            with self.subTest(domain=domain):
                self.assertIsInstance(skeleton(domain), str)
        self.assertEqual(skeleton("xn--.com"), "xn--.com")

    def test_homoglyph_table_has_the_required_entries(self):
        for key, value in (("0", "o"), ("1", "l"), ("3", "e"), ("5", "s"), ("rn", "m"), ("vv", "w")):
            self.assertEqual(HOMOGLYPHS[key], value)
        for key in "\u0430\u043e\u0435\u0440\u0441\u0445\u0443":
            self.assertIn(key, HOMOGLYPHS)


class LookalikeTest(unittest.TestCase):
    def test_lookalike_g00gle(self):
        self.assertEqual(lookalike_of("g00gle.com", BRANDS), "google.com")

    def test_lookalike_cyrillic_punycode(self):
        domain = punycode(f"g{CYRILLIC_O}{CYRILLIC_O}gle.com")
        self.assertTrue(domain.startswith("xn--"))
        self.assertEqual(lookalike_of(domain, BRANDS), "google.com")

    def test_lookalike_cyrillic_unicode_form(self):
        self.assertEqual(lookalike_of(f"g{CYRILLIC_O}{CYRILLIC_O}gle.com", BRANDS), "google.com")

    def test_real_brand_not_lookalike(self):
        for domain in ("google.com", "GOOGLE.COM.", "accounts.google.com", "mail.gmail.com"):
            with self.subTest(domain=domain):
                self.assertIsNone(lookalike_of(domain, BRANDS))

    def test_ownership_is_on_label_boundaries(self):
        self.assertFalse(is_brand_domain("evilmail.example.com", ["mail.example.com"]))
        self.assertFalse(is_brand_domain("google.com.evil.example", BRANDS))
        self.assertTrue(is_brand_domain("a.b.google.com", BRANDS))
        self.assertTrue(is_brand_domain("Google.com.", BRANDS))

    def test_subdomain_of_a_lookalike_is_a_lookalike(self):
        self.assertEqual(lookalike_of("billing.g00gle.com", BRANDS), "google.com")

    def test_edit_distance_one_on_a_long_label(self):
        shop = ["retail.example"]
        self.assertEqual(lookalike_of("retaill.example", shop), "retail.example")  # one letter more
        self.assertEqual(lookalike_of("retal.example", shop), "retail.example")  # one letter less
        self.assertEqual(lookalike_of("retial.example", shop), "retail.example")  # transposition counts as one

    def test_short_labels_are_not_matched_by_distance(self):
        self.assertIsNone(lookalike_of("maik.example", ["mail.example"]))
        self.assertIsNone(lookalike_of("abd.example", ["abc.example"]))

    def test_distance_two_is_not_a_lookalike(self):
        self.assertIsNone(lookalike_of("rretaill.example", ["retail.example"]))
        self.assertIsNone(lookalike_of("example.org", BRANDS))

    def test_unrelated_domain_and_empty_inputs(self):
        self.assertIsNone(lookalike_of("example.org", BRANDS))
        self.assertIsNone(lookalike_of("", BRANDS))
        self.assertIsNone(lookalike_of("g00gle.com", []))
        self.assertIsNone(lookalike_of("g00gle.com", [""]))

    def test_multi_part_suffix_uses_the_registrable_label(self):
        self.assertEqual(lookalike_of("\u0435xample.com.br", ["example.com.br"]), "example.com.br")
        self.assertIsNone(lookalike_of("shop.example.com.br", ["example.com.br"]))

    def test_greek_and_cyrillic_look_alikes_and_other_tlds(self):
        for domain in ("xn--ggle-0nda.com", "xn--goog-y4d73g.com", "xn--ggl-tdd6ba.net", "g00gle.net",
                       "google.net", "g00gles.com"):
            with self.subTest(domain=domain):
                self.assertEqual(lookalike_of(domain, BRANDS), "google.com")

    def test_confusable_table_covers_greek_and_extra_cyrillic(self):
        for key in "\u03bf\u03b1\u03b5\u03b9\u03ba\u03bd\u03c1\u03c4\u0456\u0455\u0458\u04bb\u0501\u04cf":
            self.assertIn(key, HOMOGLYPHS)

    def test_oversized_labels_never_raise(self):
        self.assertIsNone(lookalike_of("a" * 5000 + ".com", BRANDS))

    def test_long_non_ascii_domains_are_cheap(self):
        for count in (4000, 40_000, 100_000):
            label = "".join(chr(0x20000 + i if count > 4000 else 0x4E00 + i) for i in range(count))
            with self.subTest(count=count):
                started = time.monotonic()
                self.assertIsNone(lookalike_of(label + ".example", BRANDS))
                self.assertIsNone(lookalike_of("g00gle.com", [label + ".example"]))
                self.assertEqual(punycode_domain(label + ".example"), label + ".example")
                self.assertLess(time.monotonic() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
