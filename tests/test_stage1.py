import time
import unittest

from tests import SCRIPTS  # noqa: F401  (puts the scripts folder on sys.path)
from tests.fakes.candidates import demo, demo_raw, inline, make, pack

from mail_that_matters import prefs
from mail_that_matters.packs import parse_pack
from mail_that_matters.stage1 import drop_reason


def reason(c, *, important=(), rules=(), enabled=()):
    return drop_reason(c, important=set(important), rules=[prefs.parse_rule(r) for r in rules],
                       packs=[pack(name) for name in enabled])


class DropReasonTest(unittest.TestCase):
    def test_newsletter_dropped(self):
        self.assertEqual(reason(demo(5)), "newsletter")

    def test_each_newsletter_header_alone_drops(self):
        for headers in ({"List-Unsubscribe": "<mailto:u@example.org>"}, {"List-Id": "<x.example.org>"},
                        {"Precedence": "bulk"}, {"Precedence": "LIST"}, {"Precedence": "bulk; x=y"}):
            with self.subTest(headers=headers):
                self.assertEqual(reason(inline(headers)), "newsletter")

    def test_other_precedence_and_empty_list_headers_do_not_drop(self):
        for headers in ({"Precedence": "first-class"}, {"List-Id": ""}, {"List-Unsubscribe": "  "}):
            with self.subTest(headers=headers):
                self.assertIsNone(reason(inline(headers)))

    def test_noreply_dropped_unless_pack(self):
        self.assertEqual(reason(demo(7)), "no_reply")
        copy = make(demo_raw(1).replace(b"ads-account-noreply@", b"no-reply@"))
        self.assertIn(b"no-reply@google.com", demo_raw(1).replace(b"ads-account-noreply@", b"no-reply@"))
        self.assertEqual(reason(copy), "no_reply")  # no pack passed: nothing protects it
        self.assertIsNone(reason(copy, enabled=["google-ads"]))
        self.assertIsNone(reason(demo(1), enabled=["google-ads"]))

    def test_noreply_names_are_exact_and_the_plus_tag_is_ignored(self):
        for local in ("noreply", "No-Reply", "donotreply", "do-not-reply", "naoresponda", "nao-responda",
                      "noreply+abc123"):
            with self.subTest(local=local):
                self.assertEqual(reason(inline({"From": f"Shop <{local}@shop.example.com>"})), "no_reply")
        for local in ("no_reply", "noreply2", "myno-reply", "reply", "ads-account-noreply"):
            with self.subTest(local=local):
                self.assertIsNone(reason(inline({"From": f"Shop <{local}@shop.example.com>"})))

    def test_important_sender_never_dropped(self):
        self.assertIsNone(reason(demo(7), important={"noreply@shop.example.com"}))
        self.assertIsNone(reason(demo(7), important={"@shop.example.com"}))
        self.assertIsNone(reason(demo(5), important={"@example.com"}))  # parent domain of newsletter.example.com
        self.assertEqual(reason(demo(7), important={"noreply@shop.example.org"}), "no_reply")

    def test_important_rule_never_dropped(self):
        self.assertIsNone(reason(demo(5), rules=["important from:news@newsletter.example.com"]))
        self.assertIsNone(reason(demo(5), rules=['important subject:"weekly digest"']))

    def test_promotions_category_dropped(self):
        self.assertEqual(reason(demo(6)), "promotions")
        self.assertEqual(reason(inline({}, categories={"Social"})), "social")
        self.assertIsNone(reason(inline({}, categories={"updates"})))

    def test_category_wins_over_other_reasons(self):
        self.assertEqual(reason(demo(6)), "promotions")  # it also carries List-Unsubscribe

    def test_auto_submitted(self):
        for value, expected in (("auto-generated", "auto"), ("auto-replied", "auto"), ("no", None),
                                ("No", None), ("", None), ("no; extra", None)):
            with self.subTest(value=value):
                self.assertEqual(reason(inline({"Auto-Submitted": value})), expected)

    def test_ignore_rule_drops_as_preference(self):
        self.assertEqual(reason(inline({}), rules=["ignore from:sam@example.org"]), "preference")
        self.assertEqual(reason(inline({}), rules=["ignore domain:example.org"]), "preference")
        self.assertEqual(reason(inline({"Subject": "Weekly digest #4"}), rules=['ignore subject:"weekly digest"']),
                         "preference")
        self.assertIsNone(reason(inline({}), rules=["ignore domain:example.net"]))

    def test_never_drop_wins_over_an_ignore_rule(self):
        ignore = "ignore domain:example.org"
        mine = inline({"From": "Sam <sam@example.org>"})
        self.assertEqual(reason(mine, rules=[ignore]), "preference")
        self.assertIsNone(reason(mine, rules=[ignore], important={"sam@example.org"}))
        self.assertIsNone(reason(mine, rules=[ignore, "important from:sam@example.org"]))
        google = demo(1)
        self.assertEqual(reason(google, rules=["ignore domain:google.com"]), "preference")
        self.assertIsNone(reason(google, rules=["ignore domain:google.com"], enabled=["google-ads"]))

    def test_only_the_packs_passed_in_count(self):
        copy = make(demo_raw(1).replace(b"ads-account-noreply@", b"no-reply@"))
        self.assertEqual(reason(copy, enabled=["brasil"]), "no_reply")
        self.assertIsNone(reason(copy, enabled=["brasil", "google-ads"]))

    def test_body_only_pack_rule_protects_once_the_body_is_known(self):
        body_pack = parse_pack({
            "name": "bodies", "version": 1, "description": "Body rules.", "category": "test",
            "rules": [{"id": "expires", "weight": 3, "body_any": ["expires soon"]}],
            "examples": {"match": [{"from": "a@example.org", "subject": "s", "body": "it expires soon",
                                    "rule": "expires"}] * 3,
                         "ignore": [{"from": "a@example.org", "subject": "s", "body": "fine"}] * 2},
        }, "bodies.json")
        raw = b"From: Bank <noreply@bank.example.com>\r\nSubject: Notice\r\n\r\nYour boleto expires soon.\r\n"
        args = dict(important=set(), rules=[], packs=[body_pack])
        self.assertIsNone(drop_reason(make(raw), **args))
        self.assertEqual(drop_reason(make(raw, body=False), **args), "no_reply")  # stage 1 before the fetch

    def test_verification_code_noreply_is_dropped(self):
        self.assertEqual(reason(demo(8)), "no_reply")

    def test_nothing_special_is_kept(self):
        for number in (2, 3, 4, 9, 10, 11, 12):
            with self.subTest(demo=number):
                self.assertIsNone(reason(demo(number)))


class HostileInputTest(unittest.TestCase):
    def test_garbage_never_raises(self):
        raws = [
            b"",
            b"\xff\xfe\x00junk",
            b"From: \xff\xfe <\xc3\x28@example.org>\r\nSubject: =?bogus-charset?q?x?=\r\n\r\nbody",
            b"From: a@b@c\r\nFrom: second@example.org\r\nAuto-Submitted\r\n\r\n",
            b"List-Id:\r\nPrecedence: \x00\r\nSubject: x\r\n\r\n",
        ]
        for raw in raws:
            with self.subTest(raw=raw[:30]):
                c = make(raw)
                reason(c, important={"a@example.org"}, rules=["ignore domain:example.org"], enabled=["brasil"])

    def test_huge_headers_are_capped_and_fast(self):
        big = "x" * 200_000
        c = inline({"Subject": big, "From": f"{big} <noreply@example.org>", "List-Id": big,
                    "Auto-Submitted": big, "X-Other": big})
        start = time.perf_counter()
        reason(c, important={"a@example.org"}, rules=["ignore subject:hello"], enabled=["google-ads", "brasil"])
        self.assertLess(time.perf_counter() - start, 1.0)

    def test_hundred_kb_hostile_body_is_fast(self):
        body = ("\ufdfa" * 50_000) + (" pix due " * 10_000)
        c = inline({"From": "Bank <noreply@example.org>"}, body=body)
        start = time.perf_counter()
        reason(c, enabled=["google-ads", "brasil", "essenciais"])
        self.assertLess(time.perf_counter() - start, 1.0)

    def test_many_headers_are_bounded(self):
        c = inline({f"X-{n}": "v" for n in range(20_000)} | {"List-Id": "<late.example.org>"})
        start = time.perf_counter()
        self.assertIsNone(reason(c))  # the header after the scan limit is not read, and that is fine
        self.assertLess(time.perf_counter() - start, 1.0)


if __name__ == "__main__":
    unittest.main()
