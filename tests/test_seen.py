import json
import os
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import seen
from mail_that_matters.lock import account_lock
from mail_that_matters.model import FolderState, RawHeaders
from mail_that_matters.paths import HOME_ENV, state_dir
from mail_that_matters.seen import FIRST_RUN_DAYS, MAX_SEEN_IDS, FolderMemory, SeenError

TODAY = date(2026, 12, 21)


def headers(*uids: str, ids: tuple[str, ...] = ()) -> list[RawHeaders]:
    items = []
    for position, uid in enumerate(uids):
        mid = ids[position] if position < len(ids) else f"m{uid}@example.com"
        raw = f"From: a@example.com\r\nMessage-ID: <{mid}>\r\nSubject: hi\r\n\r\n".encode()
        items.append(RawHeaders(uid, frozenset(), raw))
    return items


def state(validity=1, nxt=100) -> FolderState:
    return FolderState(uidvalidity=validity, uidnext=nxt)


class SeenTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {HOME_ENV: tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def path() -> Path:
        return state_dir() / "seen.json"

    def write(self, body) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.path().write_bytes(data)

    @staticmethod
    def doc(**entries) -> dict:
        return {"schema": 1, "folders": entries}


class PlanTest(SeenTestCase):
    def test_first_run_three_days(self):
        plan = seen.plan_read(None, state(), TODAY)
        self.assertEqual((plan.after_uid, plan.since, plan.renumbered), (None, date(2026, 12, 18), False))
        self.assertEqual(FIRST_RUN_DAYS, 3)

    def test_missing_folder_gets_the_window(self):
        mem = FolderMemory(1, 50)
        plan = seen.plan_read(mem, None, TODAY)
        self.assertEqual((plan.after_uid, plan.renumbered), (None, False))

    def test_next_run_after_last_uid(self):
        seen.record("work", "INBOX", state(), headers("7", "12", "9"))
        mem, warnings = seen.load("work", "INBOX")
        self.assertEqual(warnings, [])
        self.assertEqual(mem.last_uid, 12)
        later = date(2027, 2, 1)  # weeks later: still everything above the last UID
        plan = seen.plan_read(mem, state(nxt=20), later)
        self.assertEqual((plan.after_uid, plan.renumbered), (12, False))

    def test_uidvalidity_change_restarts_window(self):
        plan = seen.plan_read(FolderMemory(1, 50), state(validity=2, nxt=60), TODAY)
        self.assertIs(plan.renumbered, True)
        self.assertIsNone(plan.after_uid)
        self.assertEqual(plan.since, date(2026, 12, 18))

    def test_uidnext_not_above_last_uid_counts_as_renumbered(self):
        for nxt in (50, 3):
            with self.subTest(uidnext=nxt):
                plan = seen.plan_read(FolderMemory(1, 50), state(nxt=nxt), TODAY)
                self.assertTrue(plan.renumbered)
                self.assertIsNone(plan.after_uid)
        self.assertEqual(seen.plan_read(FolderMemory(1, 50), state(nxt=51), TODAY).after_uid, 50)

    def test_unknown_uidnext_is_trusted_but_unknown_uidvalidity_is_not(self):
        self.assertEqual(seen.plan_read(FolderMemory(1, 50), FolderState(1, None), TODAY).after_uid, 50)
        plan = seen.plan_read(FolderMemory(1, 50), FolderState(None, 99), TODAY)
        self.assertTrue(plan.renumbered)

    def test_memory_without_a_last_uid_uses_the_window(self):
        plan = seen.plan_read(FolderMemory(1, None), state(), TODAY)
        self.assertEqual((plan.after_uid, plan.renumbered), (None, False))


class RecordTest(SeenTestCase):
    def test_record_writes_the_highest_uid(self):
        seen.record("work", "INBOX", state(validity=7), headers("3", "12", "7"))
        stored = json.loads(self.path().read_text())
        self.assertEqual(stored["folders"]["work/INBOX"]["last_uid"], 12)
        self.assertEqual(stored["folders"]["work/INBOX"]["uidvalidity"], 7)
        self.assertEqual(stored["schema"], 1)

    def test_last_uid_never_goes_down(self):
        seen.record("work", "INBOX", state(), headers("40"))
        seen.record("work", "INBOX", state(), headers("5"))
        seen.record("work", "INBOX", state(), [])
        self.assertEqual(seen.load("work", "INBOX")[0].last_uid, 40)

    def test_uidvalidity_change_starts_fresh_with_the_new_value(self):
        seen.record("work", "INBOX", state(validity=1), headers("40"))
        seen.record("work", "INBOX", state(validity=2), headers("3"))
        mem, _ = seen.load("work", "INBOX")
        self.assertEqual((mem.uidvalidity, mem.last_uid), (2, 3))

    def test_renumbered_state_heals_after_the_next_record(self):
        seen.record("work", "INBOX", state(nxt=100), headers("50"))
        folder = state(nxt=10)  # same UIDVALIDITY, but uidnext fell below the stored maximum
        mem, _ = seen.load("work", "INBOX")
        self.assertTrue(seen.plan_read(mem, folder, TODAY).renumbered)
        seen.record("work", "INBOX", folder, headers("3", "9"))
        mem, _ = seen.load("work", "INBOX")
        self.assertEqual(mem.last_uid, 9)
        plan = seen.plan_read(mem, folder, TODAY)
        self.assertEqual((plan.after_uid, plan.renumbered), (9, False))

    def test_renumbered_state_with_nothing_read_forgets_the_old_maximum(self):
        seen.record("work", "INBOX", state(nxt=100), headers("50"))
        seen.record("work", "INBOX", state(nxt=10), [])
        mem, _ = seen.load("work", "INBOX")
        self.assertIsNone(mem.last_uid)
        self.assertFalse(seen.plan_read(mem, state(nxt=10), TODAY).renumbered)

    def test_unknown_uidnext_keeps_the_maximum(self):
        seen.record("work", "INBOX", state(nxt=100), headers("50"))
        seen.record("work", "INBOX", FolderState(1, None), headers("4"))
        self.assertEqual(seen.load("work", "INBOX")[0].last_uid, 50)

    def test_missing_folder_writes_nothing(self):
        seen.record("work", "Nope", None, headers("1"))
        self.assertFalse(self.path().exists())

    def test_bad_uids_are_ignored_with_a_uid_folder(self):
        seen.record("work", "INBOX", state(), headers("abc", "-4", "0", "5.5", "99999999999", " 8", "6"))
        self.assertEqual(seen.load("work", "INBOX")[0].last_uid, 6)

    def test_folders_and_accounts_are_kept_apart(self):
        seen.record("work", "INBOX", state(), headers("10"))
        seen.record("work", "[Gmail]/Sent", state(), headers("20"))
        seen.record("home", "INBOX", state(), headers("30"))
        self.assertEqual(seen.load("work", "INBOX")[0].last_uid, 10)
        self.assertEqual(seen.load("work", "[Gmail]/Sent")[0].last_uid, 20)
        self.assertEqual(seen.load("home", "INBOX")[0].last_uid, 30)
        self.assertIn("work/[Gmail]/Sent", json.loads(self.path().read_text())["folders"])
        self.assertEqual(seen.load("home", "Sent"), (None, []))

    def test_unusable_account_name_is_rejected(self):
        for bad in ("a/b", "", "..", "con"):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    seen.record(bad, "INBOX", state(), [])
        self.assertFalse(self.path().exists())

    def test_write_is_atomic_and_leaves_no_temp_file(self):
        seen.record("work", "INBOX", state(), headers("1"))
        seen.record("work", "INBOX", state(), headers("2"))
        self.assertEqual(sorted(p.name for p in state_dir().iterdir() if p.is_file()), ["seen.json"])
        with mock.patch("mail_that_matters.seen.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(SeenError):
                seen.record("work", "INBOX", state(), headers("3"))
        self.assertEqual(seen.load("work", "INBOX")[0].last_uid, 2)
        self.assertEqual(sorted(p.name for p in state_dir().iterdir() if p.is_file()), ["seen.json"])

    def test_locked_file_gives_seen_error(self):
        with mock.patch.object(seen, "LOCK_WAIT_SECONDS", 0.3):
            with account_lock("seen", timeout_s=1, lock_dir=state_dir() / "file-locks"):
                with self.assertRaises(SeenError):
                    seen.record("work", "INBOX", state(), headers("1"))


class NoUidTest(SeenTestCase):
    NO_UID = FolderState(None, None)

    def test_no_uid_engine_uses_seen_ids(self):
        batch = headers("a", "b", "", ids=("new@example.com", "mid@example.com", "old@example.com"))
        seen.record("work", "INBOX", self.NO_UID, batch)
        mem, warnings = seen.load("work", "INBOX")
        self.assertEqual(warnings, [])
        self.assertEqual(mem.seen_ids, ["<old@example.com>", "<mid@example.com>", "<new@example.com>"])
        self.assertIsNone(mem.last_uid)
        plan = seen.plan_read(mem, self.NO_UID, TODAY)
        self.assertEqual((plan.after_uid, plan.since, plan.renumbered), (None, date(2026, 12, 18), False))

    def test_ids_are_not_stored_by_a_uid_engine(self):
        seen.record("work", "INBOX", state(), headers("1", "2"))
        self.assertEqual(seen.load("work", "INBOX")[0].seen_ids, [])

    def test_ids_are_deduplicated_across_runs_and_capped_oldest_first(self):
        first = headers(*[str(n) for n in range(1500)], ids=tuple(f"a{n}@example.com" for n in range(1500)))
        second = headers(*[str(n) for n in range(1500)], ids=tuple(f"b{n}@example.com" for n in range(1500)))
        seen.record("work", "INBOX", self.NO_UID, first)
        seen.record("work", "INBOX", self.NO_UID, first)
        self.assertEqual(len(seen.load("work", "INBOX")[0].seen_ids), 1500)
        seen.record("work", "INBOX", self.NO_UID, second)
        ids = seen.load("work", "INBOX")[0].seen_ids
        self.assertEqual(len(ids), MAX_SEEN_IDS)
        self.assertEqual(ids[-1], "<b0@example.com>")  # newest first in, so the newest is added last
        self.assertEqual(ids[-1500], "<b1499@example.com>")
        self.assertEqual(ids[0], "<a499@example.com>")  # the 1000 oldest (a1499 .. a500) went first
        self.assertNotIn("<a500@example.com>", ids)

    def test_message_ids_taken_from_header_bytes(self):
        good = b"Message-ID: <x@example.com>\r\n\r\nbody"
        cases = {
            "plain": (good, "<x@example.com>"),
            "case and folding": (b"message-id:\r\n <y@example.com>\r\nSubject: s\r\n\r\n", "<y@example.com>"),
            "first one wins": (b"Message-ID: <1@example.com>\r\nMessage-Id: <2@example.com>\r\n\r\n", "<1@example.com>"),
            "not in the body": (b"Subject: s\r\n\r\nMessage-ID: <z@example.com>\r\n", None),
            "lookalike header": (b"X-Message-ID: <z@example.com>\r\nIn-Reply-To: <q@example.com>\r\n\r\n", None),
            "no brackets": (b"Message-ID: x@example.com\r\n\r\n", None),
            "space inside": (b"Message-ID: <x y@example.com>\r\n\r\n", None),
            "nested brackets": (b"Message-ID: <<x@example.com>>\r\n\r\n", None),
            "non ascii": ("Message-ID: <caf\u00e9@example.com>\r\n\r\n".encode(), None),
            "control char": (b"Message-ID: <a\x00b@example.com>\r\n\r\n", None),
            "empty": (b"Message-ID: <>\r\n\r\n", None),
            "raw 8 bit": (b"Message-ID: <\xff\xfe@example.com>\r\n\r\n", None),
            "too long": (b"Message-ID: <" + b"a" * 999 + b"@example.com>\r\n\r\n", None),
            "empty input": (b"", None),
        }
        for name, (raw, expected) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(seen.message_id(raw), expected)

    def test_message_id_longest_allowed_and_hostile_sizes(self):
        edge = "<" + "a" * 996 + ">"
        self.assertEqual(len(edge), 998)
        self.assertEqual(seen.message_id(f"Message-ID: {edge}\r\n\r\n".encode()), edge)
        hostile = b"Message-ID: <a@example.com>" + b"\r\n x" * 30000 + b"\r\n\r\n"
        started = time.monotonic()
        self.assertIsNone(seen.message_id(hostile))
        self.assertIsNone(seen.message_id(b"A: b\r\n" * 20000 + b"Message-ID: <a@example.com>\r\n\r\n"))
        self.assertIsNone(seen.message_id(b"\r\n" * 100000))
        self.assertLess(time.monotonic() - started, 1)
        self.assertIsNone(seen.message_id(None))


class HostileFileTest(SeenTestCase):
    def assertReset(self, key=("work", "INBOX")):
        mem, warnings = seen.load(*key)
        self.assertEqual((mem, warnings), (None, ["seen_reset"]))
        plan = seen.plan_read(mem, state(), TODAY)
        self.assertEqual((plan.after_uid, plan.renumbered), (None, False))

    def test_corrupt_file_resets_with_warning(self):
        for name, body in {
            "garbage": b"\x00\xff{not json",
            "empty": b"",
            "list": b"[]",
            "null": b"null",
            "no folders": b'{"schema":1}',
            "wrong schema": json.dumps({"schema": 2, "folders": {}}).encode(),
            "folders is a list": b'{"schema":1,"folders":[]}',
            "too deep": b"[" * 100000 + b"]" * 100000,
            "bad utf8": b'{"schema":1,"folders":{"\xff":1}}',
        }.items():
            with self.subTest(file=name):
                self.write(body)
                self.assertReset()

    def test_oversized_file_and_too_many_folders_reset(self):
        self.write(b" " * (seen.MAX_FILE_BYTES + 1))
        self.assertReset()
        many = {f"work/f{n}": {"uidvalidity": 1, "last_uid": 2, "seen_ids": []} for n in range(seen.MAX_FOLDERS + 1)}
        self.write(self.doc(**many))
        self.assertReset(("work", "f1"))

    def test_bad_entries_reset_only_themselves(self):
        good = {"uidvalidity": 1, "last_uid": 9, "seen_ids": []}
        bad_entries = {
            "negative": {"uidvalidity": 1, "last_uid": -5},
            "zero": {"uidvalidity": 0, "last_uid": 5},
            "bool": {"uidvalidity": True, "last_uid": 5},
            "float": {"uidvalidity": 1, "last_uid": 5.5},
            "string": {"uidvalidity": 1, "last_uid": "5"},
            "huge": {"uidvalidity": 1, "last_uid": 10**40},
            "past 32 bits": {"uidvalidity": 2**32, "last_uid": 5},
            "ids not a list": {"uidvalidity": 1, "last_uid": 5, "seen_ids": "<a@example.com>"},
            "id not text": {"uidvalidity": 1, "last_uid": 5, "seen_ids": [5]},
            "id empty": {"uidvalidity": 1, "last_uid": 5, "seen_ids": [""]},
            "id too long": {"uidvalidity": 1, "last_uid": 5, "seen_ids": ["x" * 999]},
            "not an object": [1, 2],
        }
        for name, entry in bad_entries.items():
            with self.subTest(entry=name):
                self.write(self.doc(**{"work/INBOX": entry, "work/Sent": good}))
                self.assertReset()
                self.assertEqual(seen.load("work", "Sent"), (FolderMemory(1, 9, []), []))

    def test_bad_key_is_dropped_and_account_with_slash_is_not_split_wrong(self):
        good = {"uidvalidity": 1, "last_uid": 9, "seen_ids": []}
        self.write(self.doc(**{"nofolder": good, "a b/INBOX": good, "work/": good, "work/a/b": good}))
        self.assertEqual(seen.load("work", "a/b"), (FolderMemory(1, 9, []), []))
        self.assertEqual(seen.load("a b", "INBOX"), (None, ["seen_reset"]))  # stored, but not a valid key
        self.assertEqual(seen.load("home", "INBOX"), (None, []))

    def test_huge_stored_id_list_is_cut_to_the_newest(self):
        ids = [f"<m{n}@example.com>" for n in range(MAX_SEEN_IDS + 500)]
        self.write(self.doc(**{"work/INBOX": {"uidvalidity": None, "last_uid": None, "seen_ids": ids}}))
        mem, warnings = seen.load("work", "INBOX")
        self.assertEqual(warnings, [])
        self.assertEqual((len(mem.seen_ids), mem.seen_ids[-1]), (MAX_SEEN_IDS, ids[-1]))

    def test_record_replaces_a_corrupt_file_and_keeps_good_entries(self):
        good = {"uidvalidity": 1, "last_uid": 9, "seen_ids": []}
        self.write(self.doc(**{"work/INBOX": {"last_uid": -1}, "work/Sent": good}))
        seen.record("work", "INBOX", state(), headers("4"))
        self.assertEqual(seen.load("work", "INBOX"), (FolderMemory(1, 4, []), []))
        self.assertEqual(seen.load("work", "Sent"), (FolderMemory(1, 9, []), []))
        self.write(b"garbage")
        seen.record("work", "INBOX", state(), headers("5"))
        self.assertEqual(seen.load("work", "INBOX"), (FolderMemory(1, 5, []), []))

    def test_load_never_raises_when_the_file_cannot_be_read(self):
        self.path().mkdir()  # a directory where the file should be
        self.assertEqual(seen.load("work", "INBOX"), (None, ["seen_reset"]))

    def test_read_error_makes_record_raise_and_leaves_the_file_untouched(self):
        seen.record("work", "INBOX", state(), headers("10"))
        seen.record("work", "Sent", state(), headers("20"))
        before = self.path().read_bytes()
        real_open = open

        def locked_open(file, *args, **kwargs):
            if Path(file).name == "seen.json":
                raise PermissionError(13, "The process cannot access the file")
            return real_open(file, *args, **kwargs)

        with mock.patch("mail_that_matters.seen.open", locked_open, create=True):
            with self.assertRaises(SeenError):
                seen.record("work", "INBOX", state(), headers("11"))
            self.assertEqual(seen.load("work", "INBOX"), (None, ["seen_reset"]))  # load itself never raises
        self.assertEqual(self.path().read_bytes(), before)
        self.assertEqual(seen.load("work", "Sent")[0].last_uid, 20)

    def test_no_file_means_no_memory_and_no_warning(self):
        self.assertEqual(seen.load("work", "INBOX"), (None, []))

    def test_file_over_the_size_cap_is_shrunk_when_written(self):
        big = [f"<{n:08d}{'x' * 900}@example.com>" for n in range(MAX_SEEN_IDS)]
        others = {f"acct/f{n}": {"uidvalidity": None, "last_uid": None, "seen_ids": big} for n in range(2)}
        self.write(self.doc(**others))
        self.assertLess(self.path().stat().st_size, seen.MAX_FILE_BYTES)
        ids = tuple(f"{n:07d}{'y' * 970}@example.com" for n in range(MAX_SEEN_IDS))
        batch = headers(*[str(n) for n in range(MAX_SEEN_IDS)], ids=ids)
        seen.record("work", "INBOX", FolderState(None, None), batch)
        self.assertLessEqual(self.path().stat().st_size, seen.MAX_FILE_BYTES)
        self.assertEqual(len(seen.load("work", "INBOX")[0].seen_ids), MAX_SEEN_IDS)
        self.assertEqual(seen.load("acct", "f0"), (FolderMemory(None, None, []), []))


if __name__ == "__main__":
    unittest.main()
