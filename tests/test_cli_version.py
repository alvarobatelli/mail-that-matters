import json
import subprocess
import sys
import unittest

from tests import SCRIPTS

import mail_that_matters

MTM = str(SCRIPTS / "mtm.py")


def run_mtm(*args):
    return subprocess.run(
        [sys.executable, "-I", MTM, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


class VersionTest(unittest.TestCase):
    def test_version_prints_json(self):
        proc = run_mtm("version")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            json.loads(proc.stdout),
            {"schema": 1, "ok": True, "version": mail_that_matters.VERSION},
        )

    def test_output_is_a_single_line(self):
        proc = run_mtm("version")
        self.assertEqual(len(proc.stdout.strip().splitlines()), 1)

    def test_unknown_command_exits_2(self):
        self.assertEqual(run_mtm("nope").returncode, 2)


if __name__ == "__main__":
    unittest.main()
