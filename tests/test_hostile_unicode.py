"""One hostile message must never stop a run, and the memory must not move before the output exists."""
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

from tests import SCRIPTS  # noqa: F401
from tests.fakes import engines
from tests.fakes.clirun import run_cli, run_triage_cli
from tests.fakes.engines import FakeBackend, raw_message

from mail_that_matters import cli, commands_triage, handoff, seen, triage
from mail_that_matters.paths import state_dir
from mail_that_matters.sanitize import strip_invisible

TODAY = date(2026, 3, 6)
LONE = "\ud800"
GOOD = raw_message("Your account will be suspended", "Pat <pat@example.org>")
HOSTILE_FROM = raw_message("Invoice", "=?unicode_escape?q?Bank=5Cud800?= <billing@example.com>")


def hostile_body() -> bytes:
    head = ("From: Eve <eve@example.net>\r\nTo: me@example.com\r\nSubject: Report\r\n"
            "Date: Thu, 05 Mar 2026 09:14:00 +0000\r\n"
            "Content-Type: text/plain; charset=unicode_escape\r\n\r\n")
    return head.encode("ascii") + b"Hello \\ud800 there"


def hostile_attachment() -> bytes:
    return (b"From: Eve <eve@example.net>\r\nTo: me@example.com\r\nSubject: File\r\n"
            b"Date: Thu, 05 Mar 2026 09:14:00 +0000\r\nMIME-Version: 1.0\r\n"
            b"Content-Type: multipart/mixed; boundary=XX\r\n\r\n--XX\r\n"
            b"Content-Type: text/plain\r\n\r\nSee file\r\n--XX\r\n"
            b"Content-Type: application/pdf\r\n"
            b"Content-Disposition: attachment; filename*=unicode_escape''%5Cud800.pdf\r\n\r\nDATA\r\n--XX--\r\n")


class HomeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = {"MAIL_THAT_MATTERS_HOME": tmp.name, "MTM_LANG": "en"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli_triage(self, backend, *argv):
        return run_triage_cli(backend, *argv)


class LoneSurrogateTest(HomeCase):
    def test_strip_invisible_drops_lone_surrogates(self):
        text, count = strip_invisible(f"a{LONE}b\udfffc")
        self.assertEqual(text, "abc")
        self.assertEqual(count, 2)

    def test_emit_never_raises_on_a_lone_surrogate(self):
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
        with mock.patch.object(sys, "stdout", out):
            cli.emit({"x": f"a{LONE}b"})
            out.flush()
            line = out.buffer.getvalue().decode("utf-8")
        self.assertEqual(json.loads(line)["x"], "a?b")

    def test_a_hostile_sender_name_does_not_stop_the_run_and_the_other_mail_is_listed(self):
        backend = FakeBackend({"INBOX": {"1": HOSTILE_FROM, "2": GOOD}})
        code, out = self.cli_triage(backend)
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertIn("work:INBOX:2", [item["ref"] for item in out["items"]])

    def test_a_hostile_body_charset_does_not_stop_the_run(self):
        backend = FakeBackend({"INBOX": {"1": hostile_body(), "2": GOOD}})
        code, out = self.cli_triage(backend)
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertIn("work:INBOX:2", [item["ref"] for item in out["items"]])

    def test_a_hostile_attachment_name_does_not_stop_show(self):
        backend = FakeBackend({"INBOX": {"1": hostile_attachment()}})
        cfg = engines.config("work")
        with mock.patch.object(commands_triage.config, "load", lambda: cfg), \
                mock.patch.object(handoff, "open_backend", lambda acct: backend):
            code, out = run_cli("show", "work:INBOX:1")
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertEqual(len(out["attachments"]), 1)


class AttachmentTypeTest(HomeCase):
    def test_the_attachment_type_is_cut_at_100_characters(self):
        kind = "application/" + "x" * 150
        raw = hostile_attachment().replace(b"application/pdf", kind.encode()).replace(
            b"filename*=unicode_escape''%5Cud800.pdf", b"filename=a.pdf")
        out = handoff.level2("work:INBOX:1", engines.config("work"),
                             backend_factory=lambda acct: FakeBackend({"INBOX": {"1": raw}}))
        self.assertEqual(len(out["attachments"][0]["type"]), 100)


class MemoryAfterOutputTest(HomeCase):
    def test_a_failure_while_building_the_output_leaves_the_memory_alone(self):
        backend = FakeBackend({"INBOX": {"1": GOOD}})
        cfg = engines.config("work")
        with mock.patch.object(handoff, "level1", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                triage.run_deferred(cfg, today=TODAY, backend_factory=engines.factory(work=backend))
        self.assertFalse((state_dir() / "seen.json").exists())

    def test_the_memory_moves_only_when_the_commit_runs(self):
        backend = FakeBackend({"INBOX": {"1": GOOD}})
        payload, commit = triage.run_deferred(engines.config("work"), today=TODAY,
                                              backend_factory=engines.factory(work=backend))
        self.assertEqual(len(payload["items"]), 1)
        self.assertFalse((state_dir() / "seen.json").exists())
        self.assertEqual(commit(), [])
        self.assertEqual(seen.load("work", "INBOX")[0].last_uid, 1)

    def test_a_failed_emit_keeps_the_mail_for_the_next_run(self):
        backend = FakeBackend({"INBOX": {"1": GOOD}})
        with mock.patch.object(cli, "emit", side_effect=BrokenPipeError):
            with self.assertRaises(BrokenPipeError):
                self.cli_triage(backend)
        self.assertFalse((state_dir() / "seen.json").exists())
        code, out = self.cli_triage(backend)
        self.assertEqual(len(out["items"]), 1)

    def test_a_save_error_after_the_output_is_reported_on_stderr_only(self):
        backend = FakeBackend({"INBOX": {"1": GOOD}})
        err = io.StringIO()
        with mock.patch.object(seen, "record", side_effect=seen.SeenError("disk full")), \
                mock.patch.object(sys, "stderr", err):
            code, out = self.cli_triage(backend)
        self.assertEqual((code, out["ok"]), (0, True))
        self.assertIn("seen_not_saved:work", err.getvalue())
        self.assertNotIn("disk full", err.getvalue())


if __name__ == "__main__":
    unittest.main()
