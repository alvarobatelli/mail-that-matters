"""`triage --show-ignored` and `triage --again` read the last run's window again and never remember anything."""
import os
import tempfile
import unittest
from unittest import mock

from tests import SCRIPTS  # noqa: F401
from tests.fakes.clirun import run_triage_cli
from tests.fakes.engines import FakeBackend, raw_message

from mail_that_matters import seen
from mail_that_matters.paths import state_dir


def news(n):
    return raw_message(f"Sale {n}", f"Shop <s{n}@example.net>", list_unsubscribe="<mailto:u@example.net>")


def plain(n):
    return raw_message(f"Topic {n}", f"S{n} <s{n}@example.org>")


class RereadCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"MAIL_THAT_MATTERS_HOME": tmp.name, "MTM_LANG": "en"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def triage(self, backend, *argv):
        code, out = run_triage_cli(backend, *argv)
        self.assertEqual((code, out["ok"]), (0, True), out)
        return out

    @staticmethod
    def memory_bytes():
        path = state_dir() / "seen.json"
        return path.read_bytes() if path.exists() else None

    @staticmethod
    def refs(out, key="items"):
        return [item["ref"] for item in out[key]]


class ShowIgnoredTest(RereadCase):
    def test_the_second_run_lists_what_the_first_one_ignored(self):
        backend = FakeBackend({"INBOX": {"1": plain(1), "2": news(2), "3": plain(3), "4": news(4)}})
        first = self.triage(backend)
        self.assertEqual((first["totals"]["ignored"], "ignored" in first), (2, False))
        self.assertEqual(self.triage(backend)["items"], [])  # a normal run now has nothing new
        again = self.triage(backend, "--show-ignored")
        self.assertEqual(sorted(self.refs(again, "ignored")), ["work:INBOX:2", "work:INBOX:4"])
        self.assertEqual(sorted(self.refs(again)), ["work:INBOX:1", "work:INBOX:3"])

    def test_it_reads_only_the_last_window_and_never_remembers(self):
        backend = FakeBackend({"INBOX": {"1": plain(1), "2": news(2)}})
        self.triage(backend)
        backend.folders["INBOX"].update({"3": plain(3), "4": news(4)})
        self.triage(backend)
        saved = self.memory_bytes()
        out = self.triage(backend, "--show-ignored")
        self.assertEqual(self.refs(out, "ignored"), ["work:INBOX:4"])
        self.assertEqual(self.refs(out), ["work:INBOX:3"])
        self.assertEqual(self.memory_bytes(), saved)
        self.assertEqual(seen.load("work", "INBOX")[0].last_uid, 4)

    def test_a_run_that_found_nothing_keeps_the_mark(self):
        backend = FakeBackend({"INBOX": {"1": plain(1), "2": news(2)}})
        self.triage(backend)
        self.triage(backend)
        self.triage(backend)
        self.assertEqual(self.refs(self.triage(backend, "--show-ignored"), "ignored"), ["work:INBOX:2"])

    def test_before_any_run_it_reads_the_first_window_and_still_writes_nothing(self):
        backend = FakeBackend({"INBOX": {"1": plain(1), "2": news(2)}})
        out = self.triage(backend, "--show-ignored")
        self.assertEqual(self.refs(out, "ignored"), ["work:INBOX:2"])
        self.assertIsNone(self.memory_bytes())

    def test_a_renumbered_folder_falls_back_to_the_first_window(self):
        backend = FakeBackend({"INBOX": {"1": plain(1), "2": news(2)}}, uidvalidity=5)
        self.triage(backend)
        backend.uidvalidity = 6
        out = self.triage(backend, "--show-ignored")
        self.assertEqual(self.refs(out, "ignored"), ["work:INBOX:2"])


class AgainTest(RereadCase):
    def test_again_lists_the_lines_the_last_run_left_out(self):
        backend = FakeBackend({"INBOX": {str(n): plain(n) for n in range(1, 21)}})
        first = self.triage(backend, "--limit", "5")
        self.assertEqual((len(first["items"]), first["more"]), (5, 15))
        saved = self.memory_bytes()
        second = self.triage(backend, "--again", "--limit", "5")
        self.assertEqual((len(second["items"]), second["more"]), (5, 10))
        self.assertFalse(set(self.refs(first)) & set(self.refs(second)))
        third = self.triage(backend, "--again", "--limit", "15")
        self.assertEqual((len(third["items"]), third["more"]), (5, 0))
        self.assertEqual(self.memory_bytes(), saved)

    def test_again_with_nothing_left_out_is_empty(self):
        backend = FakeBackend({"INBOX": {"1": plain(1)}})
        self.triage(backend)
        out = self.triage(backend, "--again")
        self.assertEqual((out["items"], out["more"]), ([], 0))


class MarkTest(RereadCase):
    def test_the_stored_mark_is_the_value_before_the_last_run_that_found_mail(self):
        backend = FakeBackend({"INBOX": {"1": plain(1)}})
        self.triage(backend)
        self.assertIsNone(seen.load("work", "INBOX")[0].prev_last_uid)
        backend.folders["INBOX"]["5"] = plain(5)
        self.triage(backend)
        mem = seen.load("work", "INBOX")[0]
        self.assertEqual((mem.prev_last_uid, mem.last_uid), (1, 5))
        self.triage(backend)
        self.assertEqual(seen.load("work", "INBOX")[0].prev_last_uid, 1)

    def test_a_bad_stored_mark_resets_the_entry_instead_of_failing(self):
        for bad in ("7", -1, 2**40, True):
            (state_dir()).mkdir(parents=True, exist_ok=True)
            (state_dir() / "seen.json").write_text(
                '{"schema":1,"folders":{"work/INBOX":{"uidvalidity":7,"last_uid":3,"prev_last_uid":%s}}}'
                % ('"7"' if bad == "7" else str(bad).lower()), encoding="utf-8")
            mem, warnings = seen.load("work", "INBOX")
            self.assertEqual((mem, warnings), (None, ["seen_reset"]), bad)


if __name__ == "__main__":
    unittest.main()
