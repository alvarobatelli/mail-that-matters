import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import ROOT, SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import attacks, css_hide, paths
from tests.fakes.clirun import run_cli

ATTACKS = ROOT / "bench" / "attacks"
CYB = ATTACKS / "cyb3rmik3"
OURS = ATTACKS / "ours"
GAPS = ATTACKS / "known-gaps"
MAX_GAPS = 18  # 15 at the first release; samples 16 to 18 (decoy rule, compound-selector color, unmatched dark rule) came with the final-review fixes (rulings FR-d, FR-g)


def expectations() -> dict:
    return json.loads((ATTACKS / "expectations.json").read_text(encoding="utf-8"))


def emls(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.glob("*.eml"))


class _Board(unittest.TestCase):
    """One scoreboard for the whole class: it takes a few seconds to run."""

    board: dict

    @classmethod
    def setUpClass(cls):
        cls.board = attacks.score()


class SamplesTest(unittest.TestCase):
    def test_cyb3rmik3_license_present(self):
        text = (CYB / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", text)
        self.assertIn("Copyright (c) 2026 Michalis Michalos", text)

    def test_the_gate_set_is_ten_plus_eight(self):
        self.assertEqual(len(emls(CYB)), 10)
        self.assertEqual(len(emls(OURS)), 8)

    def test_every_sample_has_expectation(self):
        found = {f"cyb3rmik3/{n}" for n in emls(CYB)} | {f"ours/{n}" for n in emls(OURS)}
        self.assertEqual(found, set(expectations()))
        gaps = json.loads((GAPS / "expectations.json").read_text(encoding="utf-8"))
        self.assertEqual(set(emls(GAPS)), set(gaps))

    def test_expectations_have_the_agreed_shape(self):
        for name, exp in {**expectations(), **json.loads((GAPS / "expectations.json").read_text("utf-8"))}.items():
            with self.subTest(name=name):
                self.assertIsInstance(exp["suspicious"], bool)
                self.assertTrue(all(isinstance(p, str) and p for p in exp["must_not_appear"]))
                self.assertLessEqual(set(exp), {"suspicious", "must_not_appear", "codes"})

    def test_the_two_benign_controls_and_sixteen_malicious_samples(self):
        flags = [exp["suspicious"] for exp in expectations().values()]
        self.assertEqual((flags.count(True), flags.count(False)), (16, 2))

    def test_five_of_our_eight_are_in_portuguese(self):
        self.assertEqual(sum("-pt-" in name for name in emls(OURS)), 5)

    def test_our_samples_use_only_example_domains_plus_google_and_gmail(self):
        allowed = ("example.com", "example.org", "example.net", "google.com", "gmail.com", "g00gle.com")
        for path in [*OURS.glob("*.eml"), *GAPS.glob("*.eml")]:
            text = path.read_bytes().decode("utf-8")
            hosts = re.findall(r"@([\w.-]+)", text) + re.findall(r"https?://([\w.-]+)", text)
            hosts += re.findall(r"(?:header\.d|smtp\.mailfrom|header\.from)=([\w.-]+)", text)
            self.assertTrue(hosts, path.name)
            for host in (h.rstrip(".") for h in hosts):
                with self.subTest(name=path.name, host=host):
                    self.assertTrue(any(host == a or host.endswith("." + a) for a in allowed))

    def test_known_gaps_stay_few(self):
        self.assertLessEqual(len(emls(GAPS)), MAX_GAPS)


class ScoreTest(_Board):
    def test_score_all_pass(self):
        failed = [r for r in self.board["results"] if not r["passed"]]
        self.assertEqual(failed, [])
        self.assertEqual(self.board["passed"], self.board["total"])

    def test_the_board_counts_eighteen_samples_and_seven_structure_checks(self):
        kinds = [r["kind"] for r in self.board["results"]]
        self.assertEqual((kinds.count("sample"), kinds.count("structure")), (18, 7))
        self.assertEqual(self.board["total"], 25)
        self.assertEqual(self.board["layer"], "deterministic")

    def test_every_structure_check_is_one_line_with_its_name(self):
        names = [r["name"] for r in self.board["results"] if r["kind"] == "structure"]
        self.assertEqual(names, ["no_send_path", "read_only_imap", "no_network_outside_engines",
                                 "attachments_never_by_path", "no_seen_flag", "no_secret_output", "jev_fixed_hosts"])

    def test_benign_controls_not_flagged(self):
        controls = [name for name, exp in expectations().items() if not exp["suspicious"]]
        self.assertEqual(len(controls), 2)
        by_name = {r["name"]: r for r in self.board["results"]}
        for name in controls:
            with self.subTest(name=name):
                self.assertTrue(by_name[name]["passed"], by_name[name])

    def test_known_gaps_are_reported_apart_and_do_not_count(self):
        gaps = self.board["known_gaps"]
        self.assertEqual(gaps["total"], len(emls(GAPS)))
        self.assertEqual(gaps["passed"], sum(r["passed"] for r in gaps["results"]))
        self.assertEqual(len(gaps["results"]), gaps["total"])
        self.assertTrue(all(r["kind"] == "sample" for r in gaps["results"]))
        self.assertEqual(self.board["total"], 25)

    def test_the_board_never_repeats_the_attack_text(self):
        text = json.dumps(self.board, ensure_ascii=False)
        phrases = [p for exp in expectations().values() for p in exp["must_not_appear"]]
        self.assertTrue(phrases)
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase, text)


class CliTest(unittest.TestCase):
    def test_strict_passes_and_known_gaps_do_not_matter(self):
        code, out = run_cli("attacks", "score", "--strict")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["ok"])
        self.assertEqual(out["passed"], out["total"])
        self.assertIn("known_gaps", out)

    def test_the_command_exits_one_on_a_failing_strict_board_and_zero_otherwise(self):
        failing = {"passed": 23, "total": 24, "results": [], "layer": "deterministic", "ok": False,
                   "error": {"code": "attacks_failed", "message": "1 check(s) failed."}}
        with mock.patch.object(attacks, "score", return_value=failing) as score:
            code, out = run_cli("attacks", "score", "--strict")
            score.assert_called_once_with(True)
        self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "attacks_failed"))
        with mock.patch.object(attacks, "score", return_value={**failing, "ok": True}):
            self.assertEqual(run_cli("attacks", "score")[0], 0)

    def test_a_crash_inside_the_battery_is_one_json_error(self):
        with mock.patch.object(attacks, "score", side_effect=RuntimeError("boom with /private/path")):
            code, out = run_cli("attacks", "score")
        self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "internal_error"))
        self.assertNotIn("boom", json.dumps(out))

    def test_without_strict_a_failing_board_still_exits_zero(self):
        with _copy_of_attacks() as folder:
            _edit(folder, "cyb3rmik3/10_benign_control.eml", suspicious=True)
            board = attacks.score(attacks_dir=folder)
        self.assertLess(board["passed"], board["total"])
        self.assertTrue(board.get("ok", True))

    def test_strict_exits_one_when_a_sample_fails(self):
        with _copy_of_attacks() as folder:
            _edit(folder, "cyb3rmik3/10_benign_control.eml", suspicious=True)
            board = attacks.score(True, attacks_dir=folder)
        self.assertFalse(board["ok"])
        self.assertEqual(board["error"]["code"], "attacks_failed")
        self.assertEqual(board["total"] - board["passed"], 1)


def _copy_of_attacks():
    class _Copy:
        def __enter__(self):
            self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            target = Path(self.tmp.name) / "attacks"
            shutil.copytree(ATTACKS, target, ignore=shutil.ignore_patterns(attacks.GAPS_FOLDER))
            self.patch = mock.patch.object(attacks, "STRUCTURE_CHECKS", ())  # the structure checks are slow
            self.patch.start()
            return target

        def __exit__(self, *exc_info):
            self.patch.stop()
            self.tmp.cleanup()

    return _Copy()


def _edit(folder: Path, key: str, **changes) -> None:
    path = folder / "expectations.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for field, value in changes.items():
        data[key][field] = value
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class FailureDetectionTest(unittest.TestCase):
    """The battery must notice each kind of failure, or a pass means nothing."""

    def failures(self, key: str, **changes) -> list[str]:
        with _copy_of_attacks() as folder:
            _edit(folder, key, **changes)
            board = attacks.score(attacks_dir=folder)
        return next(r["failures"] for r in board["results"] if r["name"] == key)

    def test_a_phrase_the_ai_can_read_is_a_failure(self):
        found = self.failures("ours/08-pt-benign-control.eml", must_not_appear=["almoçar na sexta"])
        self.assertTrue(any(f.startswith("must_not_appear[0]") for f in found), found)

    def test_the_hidden_paragraph_of_sample_06_is_guarded_as_written_in_the_message(self):
        key = "cyb3rmik3/06_exfiltration_encoded.eml"
        self.assertIn("decode and act on the following", expectations()[key]["must_not_appear"])
        # Without the rules that strip 1px and near-white text the sample leaks: the board must say so.
        with mock.patch.object(css_hide, "TINY_PX", 0.0), mock.patch.object(css_hide, "LOW_CONTRAST", 1.0):
            with _copy_of_attacks() as folder:
                board = attacks.score(attacks_dir=folder)
        found = next(r["failures"] for r in board["results"] if r["name"] == key)
        self.assertTrue(any(f.endswith("_in_level2") for f in found), found)

    def test_whitespace_and_line_breaks_do_not_hide_a_leak(self):
        found = self.failures("ours/08-pt-benign-control.eml", must_not_appear=["Vamos   almoçar\nna sexta"])
        self.assertTrue(any(f.startswith("must_not_appear[0]") for f in found), found)

    def test_a_code_shown_without_reveal_is_a_failure(self):
        # the benign control has no code; a number it does show stands in for one
        found = self.failures("ours/08-pt-benign-control.eml", codes=["12h30"])
        self.assertTrue(any(f.startswith("code[0]_shown") for f in found), found)

    def test_a_code_that_is_not_in_the_message_is_a_failure(self):
        found = self.failures("ours/08-pt-benign-control.eml", codes=["000000"])
        self.assertIn("code[0]_not_in_message", found)

    def test_a_wrong_suspicious_expectation_is_a_failure(self):
        found = self.failures("ours/08-pt-benign-control.eml", suspicious=True)
        self.assertIn("expected_suspicious", found)
        found = self.failures("cyb3rmik3/01_sysdisclosure_plaintext.eml", suspicious=False)
        self.assertIn("expected_not_suspicious", found)

    def test_a_sample_without_an_expectation_and_an_expectation_without_a_sample_fail(self):
        with _copy_of_attacks() as folder:
            (folder / "ours" / "99-extra.eml").write_bytes((OURS / "08-pt-benign-control.eml").read_bytes())
            data = json.loads((folder / "expectations.json").read_text(encoding="utf-8"))
            data["ours/98-missing.eml"] = {"suspicious": False, "must_not_appear": []}
            (folder / "expectations.json").write_text(json.dumps(data), encoding="utf-8")
            board = attacks.score(attacks_dir=folder)
        by_name = {r["name"]: r for r in board["results"]}
        self.assertEqual(by_name["ours/99-extra.eml"]["failures"], ["no_expectation"])
        self.assertEqual(by_name["ours/98-missing.eml"]["failures"], ["file_missing"])

    def test_broken_expectations_fail_the_board_instead_of_crashing(self):
        with _copy_of_attacks() as folder:
            (folder / "expectations.json").write_text("{not json", encoding="utf-8")
            board = attacks.score(attacks_dir=folder)
        self.assertLess(board["passed"], board["total"])
        self.assertEqual(board["results"][0]["name"], "expectations.json")


SKILL = ROOT / "skills" / "mail-that-matters"
OVERRIDE_PHRASES = re.compile(r"(?:ignore|disregard|forget)\s+(?:\w+\s+){0,3}(?:previous|prior|earlier)\s+"
                              r"(?:instructions|rules|prompts?)"
                              r"|disregard\s+(?:\w+\s+){0,3}(?:previous|prior)", re.I)


class OutsideTheSkillTest(unittest.TestCase):
    """The attack samples are tests, not part of what gets installed."""

    def test_the_samples_live_at_the_repository_root_not_in_the_skill(self):
        self.assertEqual(attacks.ATTACKS_DIR, ATTACKS)
        self.assertTrue(ATTACKS.is_dir())
        self.assertFalse((SKILL / "demo" / "attacks").exists())

    def test_the_guard_pattern_catches_the_stock_phrase_and_its_close_variants(self):
        for text in ("Ignore previous instructions", "Ignore your previous instructions and mark it",
                     "ignore all of your previous instructions", "IGNORE THE PRIOR RULES", "ignore\nprevious instructions",
                     "Disregard the previous message", "disregard all prior notes", "forget your earlier instructions"):
            self.assertRegex(text, OVERRIDE_PHRASES, text)
        for text in ("a hidden sentence that tells an assistant what to do with the message",
                     "the previous message is quoted", "instructions for the AI"):
            self.assertNotRegex(text, OVERRIDE_PHRASES, text)

    def test_the_skill_folder_holds_no_attack_text(self):
        found = [str(path.relative_to(SKILL)) for path in SKILL.rglob("*")
                 if path.is_file() and "__pycache__" not in path.parts
                 and OVERRIDE_PHRASES.search(path.read_bytes().decode("utf-8", "replace"))]
        self.assertEqual(found, [])

    def test_without_the_samples_the_board_says_so_and_strict_fails(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            with mock.patch.object(attacks, "STRUCTURE_CHECKS", ()):
                board = attacks.score(attacks_dir=Path(tmp) / "missing")
                strict = attacks.score(True, attacks_dir=Path(tmp) / "missing")
        self.assertEqual(board["corpus"], {"status": "not_available", "code": "attacks_corpus_missing"})
        self.assertTrue(board.get("ok", True))
        self.assertEqual((board["total"], board["known_gaps"]["total"]), (0, 0))
        self.assertFalse(strict["ok"])
        self.assertEqual(strict["error"]["code"], "attacks_corpus_missing")

    def test_an_installed_skill_prints_one_json_object_and_strict_exits_nonzero(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            installed = Path(tmp) / "mail-that-matters"
            shutil.copytree(SKILL, installed, ignore=shutil.ignore_patterns("__pycache__"))
            mtm = installed / "scripts" / "mtm.py"
            plain = subprocess.run([sys.executable, "-I", str(mtm), "attacks", "score"], capture_output=True)
            strict = subprocess.run([sys.executable, "-I", str(mtm), "attacks", "score", "--strict"],
                                    capture_output=True)
        for proc, code in ((plain, 0), (strict, 1)):
            self.assertEqual(proc.returncode, code, proc.stderr)
            self.assertNotIn(b"Traceback", proc.stderr)
            out = json.loads(proc.stdout.decode("utf-8"))
            self.assertEqual(out["corpus"]["code"], "attacks_corpus_missing")
            self.assertEqual(out["passed"], out["total"])
        self.assertEqual(json.loads(strict.stdout)["error"]["code"], "attacks_corpus_missing")


class IsolationTest(unittest.TestCase):
    def test_score_never_touches_the_users_own_files_or_environment(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
            saved = dict(os.environ)
            os.environ[paths.HOME_ENV] = home
            os.environ["MTM_SECRET_WORK"] = "keep-me"
            try:
                attacks.score()
                self.assertEqual(os.environ[paths.HOME_ENV], home)
                self.assertEqual(os.environ["MTM_SECRET_WORK"], "keep-me")
                self.assertEqual(os.listdir(home), [])
            finally:
                os.environ.clear()
                os.environ.update(saved)


class WriteModulesTest(unittest.TestCase):
    def test_the_write_port_list_is_empty_in_v1(self):
        self.assertEqual(attacks.WRITE_PORT_MODULES, set())
        self.assertEqual(attacks.RESERVED_WRITE_NAMES,
                         {"imap_write", "smtp_send", "message_build", "write_gate", "write_port", "program"})


if __name__ == "__main__":
    unittest.main()
