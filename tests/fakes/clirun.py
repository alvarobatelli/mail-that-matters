"""Run the command line in this process and read back the one JSON object it prints."""
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from tests.fakes import engines

from mail_that_matters import cli, commands_triage, paths, seen, triage
from mail_that_matters.model import FolderState, RawHeaders


def run_cli(*argv: str) -> tuple[int, dict]:
    """(exit code, the JSON object on stdout). Fails loudly when stdout is not exactly one JSON line."""
    out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
    with mock.patch.object(sys, "stdout", out):
        code = cli.main(list(argv))
        out.flush()
        text = out.buffer.getvalue().decode("utf-8")
    lines = text.splitlines()
    if len(lines) != 1:
        raise AssertionError(f"expected one JSON line, got {len(lines)}: {text!r}")
    return code, json.loads(lines[0])


def run_triage_cli(backend, *argv: str, account: str = "work") -> tuple[int, dict]:
    """`mtm.py triage <argv>` against one scripted engine, with an account of that name in the config."""
    cfg = engines.config(account)
    with mock.patch.object(commands_triage.config, "load", lambda: cfg), \
            mock.patch.object(triage, "open_backend", lambda acct: backend):
        return run_cli("triage", *argv)


def make_dir_link(test, link, target) -> None:
    """A folder link at `link` (a symbolic link, or a junction on Windows). Skips `test` only when this OS or
    account cannot create either."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        import subprocess
        if subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True).returncode == 0:
            return
    test.skipTest("this OS or account can create neither a symbolic link nor a junction")


class CliHomeCase(unittest.TestCase):
    """Every test gets its own empty home, the private-file password store and English sentences."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        env = {paths.HOME_ENV: tmp.name, "MTM_SECRETS_BACKEND": "file", "MTM_LANG": "en"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in [n for n in os.environ if n.startswith("MTM_SECRET_")]:
            del os.environ[name]

    def add_account(self, name="work", email="me@gmail.com", *extra):
        code, out = run_cli("accounts", "add", name, "--email", email, *extra)
        self.assertEqual(code, 0, out)
        return out

    def save_password(self, name="work", password="app-pass-1234"):
        code, out = run_cli("accounts", "password-file", name, "--no-open")
        self.assertEqual(code, 0, out)
        with open(out["path"], "w", encoding="utf-8") as handle:
            handle.write(password + "\n")
        code, out = run_cli("accounts", "password-save", name)
        self.assertEqual(code, 0, out)
        return out

    @staticmethod
    def remember(account="work", folder="INBOX"):
        raw = b"From: a@example.com\r\nMessage-ID: <m1@example.com>\r\nSubject: hi\r\n\r\n"
        seen.record(account, folder, FolderState(1, 10), [RawHeaders("5", frozenset(), raw)])
