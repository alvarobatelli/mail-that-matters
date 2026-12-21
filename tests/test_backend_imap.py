import imaplib
import unittest
from datetime import date

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import imap_direct
from mail_that_matters.backends import imap as imap_backend
from mail_that_matters.backends import open_backend
from mail_that_matters.backends.imap import FETCH_BATCH, ImapBackend
from mail_that_matters.config import Account
from mail_that_matters.model import BackendError, FolderState, NewMessages
from tests.fakes.fake_imap import FakeImap, make_message, patch_imaplib

PASSWORD = "s3cret-pw"
LONG_AGO = date(2026, 12, 10)
RECENT = date(2026, 12, 18)
WINDOW_START = date(2026, 12, 17)


def account(name="work"):
    return Account(name=name, email="bob@example.com", imap_host="imap.example.com")


def backend_for(fake, password=PASSWORD):
    """An ImapBackend wired to `fake`; `fake.connect_args` records how it was connected."""

    def connect(host, user, pw, **kwargs):
        fake.connect_args = (host, user, pw, kwargs)
        return fake

    return ImapBackend(account(), password_getter=lambda name: password, connect=connect)


def calls(fake, name):
    return [c for c in fake.calls if c[0] == name]


def sent(call):
    return " ".join(str(a) for a in call[1:] if a is not None)


def uids(result):
    return [item.uid for item in result.items]


class ListNewTest(unittest.TestCase):
    def test_list_new_first_run_uses_since(self):
        fake = FakeImap({"INBOX": [
            make_message(1, received=LONG_AGO),
            make_message(2, received=RECENT),
            make_message(3, received=RECENT),
        ]})
        with backend_for(fake) as backend:
            result = backend.list_new("INBOX", after_uid=None, since=WINDOW_START, limit=10)
        self.assertIsInstance(result, NewMessages)
        self.assertEqual(uids(result), ["3", "2"])
        self.assertEqual(result.total, 2)
        search = sent(calls(fake, "SEARCH")[0])
        self.assertIn("SINCE 17-Dec-2026", search)
        self.assertNotIn("UID", search)

    def test_list_new_after_uid(self):
        fake = FakeImap({"INBOX": [make_message(n, received=RECENT) for n in (1, 2, 3, 4)]})
        with backend_for(fake) as backend:
            result = backend.list_new("INBOX", after_uid=2, since=WINDOW_START, limit=10)
        self.assertEqual(uids(result), ["4", "3"])
        self.assertEqual(result.total, 2)
        search = sent(calls(fake, "SEARCH")[0])
        self.assertIn("UID 3:*", search)
        self.assertNotIn("SINCE", search)

    def test_gap_longer_than_window_reads_all_new(self):
        old = [make_message(n, received=LONG_AGO) for n in (11, 12, 13, 14)]
        fake = FakeImap({"INBOX": [make_message(n, received=LONG_AGO) for n in range(1, 11)] + old})
        with backend_for(fake) as backend:
            result = backend.list_new("INBOX", after_uid=10, since=WINDOW_START, limit=10)
        self.assertEqual(uids(result), ["14", "13", "12", "11"])
        self.assertEqual(result.total, 4)

    def test_list_new_caps_to_newest(self):
        fake = FakeImap({"INBOX": [make_message(n, received=RECENT) for n in range(1, 6)]})
        with backend_for(fake) as backend:
            result = backend.list_new("INBOX", after_uid=None, since=WINDOW_START, limit=2)
        self.assertEqual(uids(result), ["5", "4"])
        self.assertEqual(result.total, 5)
        fetched = " ".join(sent(c) for c in calls(fake, "FETCH"))
        self.assertNotIn("1:3", fetched)

    def test_headers_come_back_as_raw_headers_with_flags(self):
        fake = FakeImap({"INBOX": [make_message(1, subject="Hi", flags=("\\Seen",), received=RECENT)]})
        with backend_for(fake) as backend:
            item = backend.list_new("INBOX", after_uid=None, since=WINDOW_START, limit=5).items[0]
        self.assertEqual(item.uid, "1")
        self.assertIsInstance(item.uid, str)
        self.assertEqual(item.flags, frozenset({"\\Seen"}))
        self.assertIn(b"Subject: Hi", item.raw)

    def test_after_uid_at_end_returns_nothing(self):
        # Real servers answer "UID n:*" with the last message even when n is past it; the fake does too.
        fake = FakeImap({"INBOX": [make_message(n, received=RECENT) for n in (1, 2, 3)]})
        with backend_for(fake) as backend:
            result = backend.list_new("INBOX", after_uid=3, since=WINDOW_START, limit=10)
            beyond = backend.list_new("INBOX", after_uid=40, since=WINDOW_START, limit=10)
        self.assertEqual(result, NewMessages([], 0))
        self.assertEqual(beyond, NewMessages([], 0))
        self.assertEqual(calls(fake, "SEARCH"), [])
        self.assertEqual(calls(fake, "FETCH"), [])

    def test_after_uid_at_end_is_filtered_when_uidnext_is_missing(self):
        class NoUidNext(FakeImap):
            def select(self, mailbox="INBOX", readonly=False):
                result = super().select(mailbox, readonly)
                self.untagged_responses.pop("UIDNEXT", None)
                return result

        fake = NoUidNext({"INBOX": [make_message(n, received=RECENT) for n in (1, 2, 3)]})
        with backend_for(fake) as backend:
            result = backend.list_new("INBOX", after_uid=3, since=WINDOW_START, limit=10)
        self.assertEqual(len(calls(fake, "SEARCH")), 1)  # the guard could not apply, so it did search
        self.assertEqual(result, NewMessages([], 0))  # and the quirk's echo of UID 3 was dropped

    def test_header_fetch_is_split_into_batches(self):
        count = FETCH_BATCH * 2 + 50
        fake = FakeImap({"INBOX": [make_message(n, received=RECENT) for n in range(1, count + 1)]})
        with backend_for(fake) as backend:
            result = backend.list_new("INBOX", after_uid=None, since=WINDOW_START, limit=count)
        self.assertEqual(len(calls(fake, "FETCH")), 3)
        self.assertEqual(uids(result), [str(n) for n in range(count, 0, -1)])
        self.assertEqual(result.total, count)

    def test_fetches_only_as_many_headers_as_the_limit(self):
        count = FETCH_BATCH + 10
        fake = FakeImap({"INBOX": [make_message(n, received=RECENT) for n in range(1, count + 1)]})
        with backend_for(fake) as backend:
            result = backend.list_new("INBOX", after_uid=None, since=WINDOW_START, limit=FETCH_BATCH + 5)
        self.assertEqual(len(result.items), FETCH_BATCH + 5)
        self.assertEqual(len(calls(fake, "FETCH")), 2)
        self.assertEqual(result.total, count)

    def test_nothing_matching_makes_no_fetch(self):
        fake = FakeImap({"INBOX": [make_message(1, received=LONG_AGO)]})
        with backend_for(fake) as backend:
            result = backend.list_new("INBOX", after_uid=None, since=WINDOW_START, limit=5)
        self.assertEqual(result, NewMessages([], 0))
        self.assertEqual(calls(fake, "FETCH"), [])

    def test_missing_folder_is_folder_missing(self):
        with backend_for(FakeImap({"INBOX": []})) as backend:
            with self.assertRaises(BackendError) as caught:
                backend.list_new("Nope", after_uid=None, since=WINDOW_START, limit=5)
        self.assertEqual(caught.exception.code, "folder_missing")


class FolderAndRawTest(unittest.TestCase):
    def test_folder_state(self):
        fake = FakeImap({"INBOX": [make_message(4), make_message(7)]}, uidvalidity=42)
        with backend_for(fake) as backend:
            self.assertEqual(backend.folder_state("INBOX"), FolderState(42, 8))
            self.assertIsNone(backend.folder_state("Nope"))

    def test_fetch_raw_returns_whole_messages_and_skips_missing(self):
        fake = FakeImap({"INBOX": [make_message(1, body="one\r\n"), make_message(2, body="two\r\n")]})
        with backend_for(fake) as backend:
            raw = backend.fetch_raw("INBOX", ["2", "9"])
        self.assertEqual(list(raw), ["2"])
        self.assertTrue(raw["2"].endswith(b"two\r\n"))
        self.assertIn("BODY.PEEK[]", sent(calls(fake, "FETCH")[0]))

    def test_fetch_raw_in_a_missing_folder(self):
        with backend_for(FakeImap({"INBOX": []})) as backend:
            with self.assertRaises(BackendError) as caught:
                backend.fetch_raw("Nope", ["1"])
        self.assertEqual(caught.exception.code, "folder_missing")


class CategoryTest(unittest.TestCase):
    def messages(self):
        return [
            make_message(1, body="labels: category:promotions\r\n"),
            make_message(2, body="plain\r\n"),
            make_message(3, body="labels: category:promotions\r\n"),
        ]

    def test_category_uids_only_with_gm_ext(self):
        plain = FakeImap({"INBOX": self.messages()})
        with backend_for(plain) as backend:
            self.assertIsNone(backend.category_uids("INBOX", "promotions"))
        self.assertEqual(calls(plain, "SEARCH"), [])

        gmail = FakeImap({"INBOX": self.messages()})
        gmail.capabilities = ("IMAP4REV1", "X-GM-EXT-1")
        with backend_for(gmail) as backend:
            self.assertEqual(backend.category_uids("INBOX", "promotions"), {"1", "3"})
        self.assertIn("X-GM-RAW", sent(calls(gmail, "SEARCH")[0]))
        self.assertIn("category:promotions", sent(calls(gmail, "SEARCH")[0]))


class ConnectionTest(unittest.TestCase):
    def test_connects_with_the_account_and_logs_out(self):
        fake = FakeImap({"INBOX": []})
        with backend_for(fake):
            pass
        host, user, password, kwargs = fake.connect_args
        self.assertEqual((host, user, password), ("imap.example.com", "bob@example.com", PASSWORD))
        self.assertEqual(kwargs.get("port"), 993)
        self.assertEqual(calls(fake, "LOGOUT"), [("LOGOUT",)])

    def test_logs_out_when_the_body_raises(self):
        fake = FakeImap({"INBOX": []})
        with self.assertRaises(KeyError):
            with backend_for(fake):
                raise KeyError("boom")
        self.assertEqual(len(calls(fake, "LOGOUT")), 1)

    def test_password_is_looked_up_by_account_name(self):
        asked = []
        fake = FakeImap({"INBOX": []})
        backend = ImapBackend(
            account("personal"),
            password_getter=lambda name: asked.append(name) or PASSWORD,
            connect=lambda *args, **kwargs: fake,
        )
        with backend:
            pass
        self.assertEqual(asked, ["personal"])

    def test_missing_password_is_auth_failed(self):
        fake = FakeImap({"INBOX": []})
        with self.assertRaises(BackendError) as caught:
            with backend_for(fake, password=None):
                self.fail("must not get in without a password")
        self.assertEqual(caught.exception.code, "auth_failed")
        self.assertIn("run accounts password-file", str(caught.exception))
        self.assertFalse(hasattr(fake, "connect_args"))

    def test_imap_error_on_connect_becomes_backend_error_with_same_code(self):
        def refuse(*args, **kwargs):
            raise imap_direct.ImapError("host_not_found", "no such host")

        backend = ImapBackend(account(), password_getter=lambda name: PASSWORD, connect=refuse)
        with self.assertRaises(BackendError) as caught:
            backend.__enter__()
        self.assertEqual(caught.exception.code, "host_not_found")

    def test_refused_login_keeps_its_code_and_never_shows_the_password(self):
        fake = FakeImap({"INBOX": []})
        fake.login_error = f"[ALERT] Application-specific password required, you sent {PASSWORD}"
        backend = ImapBackend(account(), password_getter=lambda name: PASSWORD, connect=imap_direct.connect)
        with patch_imaplib(fake):
            with self.assertRaises(BackendError) as caught:
                backend.__enter__()
        self.assertEqual(caught.exception.code, "app_password_required")
        self.assertNotIn(PASSWORD, str(caught.exception))
        self.assertNotIn(PASSWORD, repr(caught.exception))
        self.assertNotIn(PASSWORD, repr(backend))

    def test_imap_error_mid_session_becomes_backend_error_with_same_code(self):
        fake = FakeImap({"INBOX": [make_message(1, received=RECENT)]})
        with backend_for(fake) as backend:
            def broken(*args):
                raise imaplib.IMAP4.error("server fell over")

            fake.uid = broken
            with self.assertRaises(BackendError) as caught:
                backend.list_new("INBOX", after_uid=None, since=WINDOW_START, limit=5)
        self.assertEqual(caught.exception.code, "protocol")

    def test_calling_before_entering_is_a_programming_error(self):
        backend = ImapBackend(account(), password_getter=lambda name: PASSWORD, connect=lambda *a, **k: None)
        with self.assertRaises(RuntimeError):
            backend.folder_state("INBOX")


class OpenBackendTest(unittest.TestCase):
    def test_open_backend_picks_imap(self):
        backend = open_backend(account())
        self.assertIsInstance(backend, ImapBackend)
        self.assertEqual(backend.name, "imap")


class ReadOnlyTest(unittest.TestCase):
    def test_never_writes(self):
        fake = FakeImap({"INBOX": [make_message(n, received=RECENT, body="category:promotions\r\n") for n in (1, 2, 3)]})
        fake.capabilities = ("IMAP4REV1", "X-GM-EXT-1")
        with backend_for(fake) as backend:
            backend.folder_state("INBOX")
            backend.list_new("INBOX", after_uid=None, since=WINDOW_START, limit=5)
            backend.list_new("INBOX", after_uid=1, since=WINDOW_START, limit=5)
            backend.fetch_raw("INBOX", ["1", "2"])
            backend.category_uids("INBOX", "promotions")

        names = {c[0] for c in fake.calls}
        self.assertEqual(names - {"LOGIN", "SELECT", "SEARCH", "FETCH", "LOGOUT"}, set())
        for write in ("STORE", "APPEND", "COPY", "EXPUNGE", "MOVE"):
            self.assertNotIn(write, names)
        selects = calls(fake, "SELECT")
        self.assertGreaterEqual(len(selects), 4)
        self.assertTrue(all(c[2] is True for c in selects), selects)
        fetches = calls(fake, "FETCH")
        self.assertGreaterEqual(len(fetches), 1)
        self.assertTrue(all("BODY.PEEK[" in sent(c) for c in fetches), fetches)
        self.assertFalse(any("BODY[" in sent(c).replace("BODY.PEEK[", "") for c in fetches))


class ModuleShapeTest(unittest.TestCase):
    def test_batch_constant(self):
        self.assertEqual(imap_backend.FETCH_BATCH, 200)


if __name__ == "__main__":
    unittest.main()
