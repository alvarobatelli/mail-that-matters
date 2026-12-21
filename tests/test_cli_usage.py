"""Every way of ending a run prints exactly one JSON object, a wrong command line included."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests import SCRIPTS
from tests.fakes.clirun import CliHomeCase, run_cli

from mail_that_matters import cli, config

MTM = str(SCRIPTS / "mtm.py")
BAD_LINES = (
    [],
    ["bogus"],
    ["triage", "--limit"],
    ["show"],
    ["prefs", "add"],
    ["show", "demo:INBOX:1", "--demo", "--bogus"],
    ["prefs"],
    ["prefs", "remove", "notanumber"],
)


class UsageErrorTest(unittest.TestCase):
    def mtm(self, *args):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "MAIL_THAT_MATTERS_HOME": home, "MTM_LANG": "en"}
            return subprocess.run([sys.executable, "-I", MTM, *args], capture_output=True, text=True,
                                  encoding="utf-8", env=env)

    def test_every_wrong_command_line_is_one_json_object_and_exit_2(self):
        for argv in BAD_LINES:
            proc = self.mtm(*argv)
            self.assertEqual(proc.returncode, 2, argv)
            lines = proc.stdout.splitlines()
            self.assertEqual(len(lines), 1, (argv, proc.stdout, proc.stderr))
            out = json.loads(lines[0])
            self.assertEqual((out["schema"], out["ok"], out["error"]["code"]), (1, False, "usage"), argv)
            self.assertIn("--help", out["error"]["message"])
            self.assertEqual(proc.stderr, "", argv)

    def test_the_message_says_what_was_wrong_and_stays_short(self):
        out = json.loads(self.mtm("triage", "--bogus-flag-" + "x" * 500).stdout)
        self.assertLessEqual(len(out["error"]["message"]), 400)
        out = json.loads(self.mtm("show").stdout)
        self.assertIn("ref", out["error"]["message"])

    def test_help_stays_plain_text(self):
        proc = self.mtm("--help")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(proc.stdout.startswith("usage:"))
        self.assertEqual(self.mtm("triage", "--help").returncode, 0)


class LastResortTest(CliHomeCase):
    def test_a_command_that_raises_prints_one_json_error_without_the_text(self):
        with mock.patch.object(cli, "_cmd_version", side_effect=RuntimeError("secret C:/Users/x/file")):
            code, out = run_cli("version")
        self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "internal_error"))
        self.assertNotIn("secret", json.dumps(out))

    def test_a_write_error_in_a_list_command_is_a_fixed_sentence_without_the_path(self):
        with mock.patch.object(config, "save", side_effect=PermissionError("C:/locked/secret-path/config.json")):
            code, out = run_cli("packs", "enable", "google-ads")
        self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "file_error"))
        self.assertNotIn("secret-path", json.dumps(out))

    def test_an_error_after_the_output_does_not_print_a_second_object(self):
        def emit_then_fail(args):
            cli.emit({"version": "x"})
            raise RuntimeError("late")

        buf = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
        with mock.patch.object(cli, "_cmd_version", emit_then_fail), mock.patch.object(sys, "stdout", buf):
            code = cli.main(["version"])
            buf.flush()
            text = buf.buffer.getvalue().decode("utf-8")
        self.assertEqual((code, len(text.splitlines())), (1, 1))


if __name__ == "__main__":
    unittest.main()
