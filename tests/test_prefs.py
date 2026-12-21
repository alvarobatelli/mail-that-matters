import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from tests import SCRIPTS

from mail_that_matters import paths, prefs
from mail_that_matters.listfiles import ListFileError

MTM = str(SCRIPTS / "mtm.py")


class HomeTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {paths.HOME_ENV: self._tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.prefs_file = paths.config_dir() / "preferences.txt"
        self.important_file = paths.config_dir() / "important-senders.txt"


class PrefsTest(HomeTestCase):
    def test_prefs_add_list_remove(self):
        first = prefs.add_rule("important from:Boss@Example.com")
        second = prefs.add_rule('ignore subject:"weekly digest"')
        third = prefs.add_rule("important domain:example.org")
        self.assertEqual((first.line_no, second.line_no, third.line_no), (1, 2, 3))
        self.assertEqual(first.value, "boss@example.com")
        self.assertEqual(
            [(r.verb, r.field, r.value) for r in prefs.load_rules()],
            [("important", "from", "boss@example.com"), ("ignore", "subject", "weekly digest"),
             ("important", "domain", "example.org")],
        )
        removed = prefs.remove_rule(2)
        self.assertEqual((removed.field, removed.value), ("subject", "weekly digest"))
        self.assertEqual([r.line_no for r in prefs.load_rules()], [1, 2])

    def test_line_numbers_count_comments_and_blank_lines(self):
        self.prefs_file.write_text(
            "# my rules\n\nimportant from:a@example.com\n# note\nignore domain:example.net\n",
            encoding="utf-8")
        self.assertEqual([r.line_no for r in prefs.load_rules()], [3, 5])
        prefs.remove_rule(5)
        text = self.prefs_file.read_text(encoding="utf-8")
        self.assertEqual(text, "# my rules\n\nimportant from:a@example.com\n# note\n")
        self.assertEqual(prefs.add_rule("ignore from:b@example.com").line_no, 5)

    def test_prefs_bad_line_is_warning(self):
        self.prefs_file.write_text(
            "important from:a@example.com\n"
            "important\n"
            "shout subject:hi\n"
            "important subject:two words\n"
            'important subject:"never closed\n'
            "important domain:com\n"
            "important from:not-an-address\n"
            "ignore domain:example.net\n",
            encoding="utf-8")
        rules, warnings = prefs.load_rules_with_warnings()
        self.assertEqual([r.line_no for r in rules], [1, 8])
        self.assertEqual([w[0] for w in warnings], [2, 3, 4, 5, 6, 7])
        self.assertTrue(all(isinstance(w[1], str) and w[1] for w in warnings))
        self.assertIn("quotes", warnings[2][1])

    def test_bom_crlf_and_comments_in_preferences(self):
        self.prefs_file.write_bytes(
            b"\xef\xbb\xbf# header\r\nimportant from:a@example.com  # my boss\r\n\r\nignore subject:newsletter\r\n")
        rules, warnings = prefs.load_rules_with_warnings()
        self.assertEqual(warnings, [])
        self.assertEqual([(r.field, r.value, r.line_no) for r in rules],
                         [("from", "a@example.com", 2), ("subject", "newsletter", 4)])

    def test_add_rule_rejects_bad_input(self):
        for text in ("", "important", "important from:", "maybe from:a@example.com",
                     "important colour:red", "important domain:com", "important subject:!!!",
                     "important from:a@b@example.com", "important subject:two words",
                     "important subject:" + "word " * 9):
            with self.assertRaises(ValueError, msg=text):
                prefs.add_rule(text)
        self.assertEqual(prefs.load_rules(), [])

    def test_remove_rule_rejects_missing_and_non_rule_lines(self):
        self.prefs_file.write_text("# only a comment\nimportant from:a@example.com\n", encoding="utf-8")
        for number in (0, 1, 3, -1):
            with self.assertRaises(ValueError, msg=number):
                prefs.remove_rule(number)
        self.assertEqual(len(prefs.load_rules()), 1)

    def test_add_to_file_without_final_newline(self):
        self.prefs_file.write_bytes(b"important from:a@example.com")
        self.assertEqual(prefs.add_rule("ignore from:b@example.com").line_no, 2)
        self.assertEqual(len(prefs.load_rules()), 2)

    def test_rule_matches_from(self):
        rule = prefs.add_rule("important from:boss@example.com")
        self.assertTrue(prefs.rule_matches(rule, "Big Boss <BOSS@Example.com>", ""))
        self.assertFalse(prefs.rule_matches(rule, "x.boss@example.com", ""))
        self.assertFalse(prefs.rule_matches(rule, "boss@example.com, other@example.org", ""))

    def test_rule_matches_domain_with_label_boundary(self):
        rule = prefs.add_rule("important domain:gov.br")
        self.assertTrue(prefs.rule_matches(rule, "a@gov.br", ""))
        self.assertTrue(prefs.rule_matches(rule, "a@receita.fazenda.gov.br", ""))
        self.assertFalse(prefs.rule_matches(rule, "a@evilgov.br", ""))
        self.assertFalse(prefs.rule_matches(rule, "a@gov.br.example.com", ""))
        self.assertFalse(prefs.rule_matches(rule, "no address here", ""))

    def test_rule_matches_subject_by_whole_words(self):
        rule = prefs.add_rule('ignore subject:"weekly digest"')
        self.assertTrue(prefs.rule_matches(rule, "a@example.com", "Your WEEKLY Digest is here"))
        self.assertFalse(prefs.rule_matches(rule, "a@example.com", "weekly digests"))
        self.assertFalse(prefs.rule_matches(rule, "a@example.com", "digest weekly"))
        pix = prefs.add_rule("important subject:pix")
        self.assertFalse(prefs.rule_matches(pix, "a@example.com", "Pixel 9"))
        self.assertTrue(prefs.rule_matches(pix, "a@example.com", "PIX recebido"))
        accents = prefs.add_rule('important subject:"nota fiscal"')
        self.assertTrue(prefs.rule_matches(accents, "a@example.com", "Nôta Fiscál emitida"))

    def test_rule_matches_never_raises_and_caps_subject(self):
        rule = prefs.add_rule("important subject:pix")
        for value in (None, 7, "\ud800", "\u200b" * 5000):
            prefs.rule_matches(rule, value, value)
        self.assertFalse(prefs.rule_matches(rule, "a@example.com", "x " * 2048 + "pix"))
        started = time.monotonic()
        prefs.rule_matches(rule, "a@example.com", "pix" * 100_000)
        self.assertLess(time.monotonic() - started, 1.0)


class ImportantTest(HomeTestCase):
    def test_important_domain_entry(self):
        prefs.add_important("@Example.com")
        prefs.add_important("Boss@Example.org")
        self.assertEqual(prefs.load_important(), {"@example.com", "boss@example.org"})
        self.assertTrue(prefs.is_important_sender("Ann <ann@example.com>"))
        self.assertTrue(prefs.is_important_sender("ann@news.example.com"))
        self.assertFalse(prefs.is_important_sender("ann@evilexample.com"))
        self.assertFalse(prefs.is_important_sender("ann@example.com.evil.net"))
        self.assertTrue(prefs.is_important_sender("BOSS@example.org"))
        self.assertFalse(prefs.is_important_sender("other@example.org"))
        self.assertFalse(prefs.is_important_sender("boss@example.org, other@example.net"))

    def test_external_program_append_is_read(self):
        self.important_file.write_text("a@example.com\n", encoding="utf-8")
        with open(self.important_file, "a", encoding="utf-8") as handle:
            handle.write("@example.net\n")
        self.assertEqual(prefs.load_important(), {"a@example.com", "@example.net"})
        self.assertTrue(prefs.is_important_sender("x@example.net"))

    def test_bom_and_crlf_file(self):
        self.important_file.write_bytes(
            b"\xef\xbb\xbf# from my other tool\r\nFirst@Example.com\r\n\r\n  @Example.net  \r\n")
        self.assertEqual(prefs.load_important(), {"first@example.com", "@example.net"})

    def test_bad_lines_are_skipped_never_raised(self):
        self.important_file.write_bytes(
            b"ok@example.com\n"
            b"not an address\n"
            b"@com\n"
            b"@\n"
            b"a@@example.com\n"
            b"two@example.com three@example.com\n"
            b"\xff\xfe\x00bad@example.org\n"
            + b"x" * 5000 + b"@example.com\n"
            b"also.ok@example.net\n")
        self.assertEqual(prefs.load_important(), {"ok@example.com", "also.ok@example.net"})

    def test_line_count_is_capped(self):
        lines = "".join(f"u{n}@example.com\n" for n in range(prefs.MAX_IMPORTANT_LINES + 50))
        self.important_file.write_text(lines, encoding="utf-8")
        self.assertEqual(len(prefs.load_important()), prefs.MAX_IMPORTANT_LINES)
        with self.assertRaises(ValueError):
            prefs.add_important("late@example.com")

    def test_add_appends_and_never_rewrites(self):
        original = "# keep me\r\nfirst@example.com"  # no final newline, CRLF style
        self.important_file.write_bytes(original.encode("utf-8"))
        self.assertTrue(prefs.add_important("second@example.com"))
        data = self.important_file.read_bytes()
        self.assertTrue(data.startswith(original.encode("utf-8")))
        self.assertEqual(prefs.load_important(), {"first@example.com", "second@example.com"})

    def test_add_twice_adds_once(self):
        self.assertTrue(prefs.add_important("a@example.com"))
        self.assertFalse(prefs.add_important("A@EXAMPLE.COM"))
        self.assertEqual(self.important_file.read_text(encoding="utf-8").count("@"), 1)

    def test_add_rejects_bad_entries(self):
        for text in ("", "nope", "@com", "a@b@example.com", "a b@example.com", "@"):
            with self.assertRaises(ValueError, msg=text):
                prefs.add_important(text)

    def test_remove_keeps_comments_and_other_lines(self):
        self.important_file.write_bytes(
            b"\xef\xbb\xbf# mine\r\nA@example.com\r\njunk line\r\n@example.net\r\n")
        self.assertTrue(prefs.remove_important("a@EXAMPLE.com"))
        self.assertFalse(prefs.remove_important("a@example.com"))
        self.assertEqual(self.important_file.read_text(encoding="utf-8"),
                         "# mine\njunk line\n@example.net\n")
        self.assertEqual(prefs.load_important(), {"@example.net"})

    def test_oversized_file_is_cut_on_read_and_refused_for_edits(self):
        line = b"user@example.com\n"
        self.important_file.write_bytes(line * (prefs.MAX_IMPORTANT_BYTES // len(line) + 10) + b"late@example.org\n")
        self.assertEqual(prefs.load_important(), {"user@example.com"})
        before = self.important_file.read_bytes()
        with self.assertRaises(ListFileError):
            prefs.remove_important("user@example.com")
        with self.assertRaises(ListFileError):
            prefs.add_important("another@example.com")
        self.assertEqual(self.important_file.read_bytes(), before)

    def test_remove_from_missing_file(self):
        self.assertFalse(prefs.remove_important("a@example.com"))
        self.assertFalse(self.important_file.exists())

    def test_idn_domain_compares_as_punycode(self):
        prefs.add_important("@bücher.example")
        self.assertIn("@xn--bcher-kva.example", prefs.load_important())
        self.assertTrue(prefs.is_important_sender("a@xn--bcher-kva.example"))


class CommandsTest(HomeTestCase):
    def run_mtm(self, *args):
        proc = subprocess.run([sys.executable, "-I", MTM, *args], capture_output=True,
                              text=True, encoding="utf-8", env=dict(os.environ))
        return proc.returncode, json.loads(proc.stdout)

    def test_prefs_commands(self):
        code, out = self.run_mtm("prefs", "add", 'ignore subject:"weekly digest"')
        self.assertEqual((code, out["rule"]["line"]), (0, 1))
        self.prefs_file.write_text(self.prefs_file.read_text(encoding="utf-8") + "bogus line\n",
                                   encoding="utf-8")
        code, out = self.run_mtm("prefs", "list")
        self.assertEqual(code, 0)
        self.assertEqual(out["rules"], [{"line": 1, "verb": "ignore", "field": "subject",
                                         "value": "weekly digest"}])
        self.assertEqual(out["warnings"][0]["line"], 2)
        code, out = self.run_mtm("prefs", "remove", "1")
        self.assertEqual((code, out["removed"]["value"]), (0, "weekly digest"))

    def test_prefs_errors(self):
        code, out = self.run_mtm("prefs", "add", "important subject:two words")
        self.assertEqual((code, out["ok"]), (1, False))
        self.assertIn("quotes", out["error"]["message"])
        code, out = self.run_mtm("prefs", "remove", "9")
        self.assertEqual((code, out["ok"]), (1, False))

    def test_important_commands(self):
        self.assertEqual(self.run_mtm("important", "add", "@example.com")[1]["added"], True)
        self.assertEqual(self.run_mtm("important", "add", "a@example.org")[0], 0)
        code, out = self.run_mtm("important", "list")
        self.assertEqual((code, out["senders"]), (0, ["@example.com", "a@example.org"]))
        code, out = self.run_mtm("important", "remove", "a@example.org")
        self.assertEqual((code, out["removed"]), (0, True))
        code, out = self.run_mtm("important", "add", "nope")
        self.assertEqual((code, out["ok"]), (1, False))


if __name__ == "__main__":
    unittest.main()
