import ast
import importlib.util
import imaplib
import inspect
import socket
import ssl
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import imap_direct
from mail_that_matters.imap_direct import ImapError
from mail_that_matters.model import FolderState, RawHeaders
from tests.fakes.fake_imap import FakeImap, ForbiddenCommand, make_message, patch_imaplib

FAKE_PATH = Path(__file__).resolve().parent / "fakes" / "fake_imap.py"
# Built in two pieces: the plain section token (read without PEEK) must not appear in the source.
NO_PEEK_SECTION = "BODY" + "[]"


def mailbox(*messages, name="INBOX"):
    return FakeImap({name: list(messages)})


def selected(fake, name="INBOX"):
    fake.select(imap_direct.quote_folder(name), readonly=True)
    return fake


def commands(fake, name):
    return [c for c in fake.calls if c[0] == name]


def sent(call):
    return " ".join(str(a) for a in call[1:] if a is not None)


class SelectTest(unittest.TestCase):
    def test_select_readonly_returns_uidvalidity(self):
        fake = FakeImap({"INBOX": [make_message(4), make_message(7)]}, uidvalidity=42)
        self.assertEqual(imap_direct.select_readonly(fake, "INBOX"), FolderState(42, 8))
        self.assertEqual(commands(fake, "SELECT"), [("SELECT", '"INBOX"', True)])

    def test_empty_folder_state(self):
        self.assertEqual(imap_direct.select_readonly(mailbox(), "INBOX"), FolderState(1, 1))

    def test_missing_folder_is_none(self):
        self.assertIsNone(imap_direct.select_readonly(mailbox(), "Nope"))

    def test_a_fake_without_folders_has_nothing_to_select(self):
        self.assertIsNone(imap_direct.select_readonly(FakeImap(), "INBOX"))

    def test_quote_folder_escapes_backslash_and_quote(self):
        self.assertEqual(imap_direct.quote_folder("INBOX"), '"INBOX"')
        self.assertEqual(imap_direct.quote_folder('a"b\\c'), '"a\\"b\\\\c"')

    def test_quote_folder_refuses_line_breaks(self):
        with self.assertRaises(ImapError) as ctx:
            imap_direct.quote_folder("INBOX\r\nA1 DELETE x")
        self.assertEqual(ctx.exception.code, "protocol")


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.fake = selected(
            mailbox(
                make_message(1, "Old", "carol@example.com", received=date(2026, 12, 1)),
                make_message(2, "Bill", "alice@example.com", received=date(2026, 12, 17), flags={"\\Seen"}),
                make_message(3, "Invoice", "alice@example.com", received=date(2026, 12, 18)),
                make_message(5, "Last", "dave@example.com", received=date(2026, 12, 19)),
            )
        )

    def test_search_since_uses_internal_date_key(self):
        uids = imap_direct.search_uids(self.fake, since=date(2026, 12, 17))
        self.assertIn("SINCE 17-Dec-2026", sent(commands(self.fake, "SEARCH")[0]))
        self.assertEqual(uids, [2, 3, 5])

    def test_since_pads_the_day(self):
        imap_direct.search_uids(self.fake, since=date(2026, 12, 1))
        self.assertIn("SINCE 01-Dec-2026", sent(commands(self.fake, "SEARCH")[0]))

    def test_search_min_uid_filters_star_quirk(self):
        self.assertEqual(imap_direct.search_uids(self.fake, min_uid=9), [])
        self.assertIn("UID 9:*", sent(commands(self.fake, "SEARCH")[0]))

    def test_min_uid_keeps_newer_messages(self):
        self.assertEqual(imap_direct.search_uids(self.fake, min_uid=3), [3, 5])

    def test_search_gmail_raw(self):
        self.assertEqual(imap_direct.search_uids(self.fake, gmail_raw="invoice"), [3])
        self.assertIn('X-GM-RAW "invoice"', sent(commands(self.fake, "SEARCH")[0]))

    def test_unseen_and_sender_combine(self):
        self.assertEqual(imap_direct.search_uids(self.fake, unseen=True), [1, 3, 5])
        self.assertEqual(imap_direct.search_uids(self.fake, unseen=True, sender="alice@example.com"), [3])
        self.assertIn('FROM "alice@example.com"', sent(commands(self.fake, "SEARCH")[-1]))

    def test_no_criteria_means_all_and_ascending(self):
        self.assertEqual(imap_direct.search_uids(self.fake), [1, 2, 3, 5])
        self.assertEqual(sent(commands(self.fake, "SEARCH")[0]), "ALL")

    def test_search_text_cannot_carry_a_second_command(self):
        with self.assertRaises(ImapError):
            imap_direct.search_uids(self.fake, sender='x"\r\nA2 LOGOUT')
        self.assertEqual(commands(self.fake, "SEARCH"), [])


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.fake = selected(
            mailbox(
                make_message(1, "One", flags={"\\Seen"}),
                make_message(2, "Two"),
                make_message(3, "Three", flags={"\\Seen", "\\Flagged"}),
                make_message(7, "Seven"),
            )
        )

    def test_fetch_headers_one_round_trip(self):
        result = imap_direct.fetch_headers(self.fake, [3, 1, 2])
        self.assertEqual(len(commands(self.fake, "FETCH")), 1)
        self.assertEqual(commands(self.fake, "FETCH")[0][2], "(UID FLAGS BODY.PEEK[HEADER])")
        self.assertEqual([r.uid for r in result], ["3", "1", "2"])
        self.assertEqual(result[0].flags, frozenset({"\\Seen", "\\Flagged"}))
        self.assertEqual(result[1].flags, frozenset({"\\Seen"}))
        self.assertEqual(result[2].flags, frozenset())
        self.assertIsInstance(result[0], RawHeaders)
        self.assertTrue(result[0].raw.endswith(b"\r\n\r\n"))
        self.assertIn(b"Subject: Three", result[0].raw)
        self.assertNotIn(b"Body text", result[0].raw)

    def test_fetch_headers_fields_subset(self):
        result = imap_direct.fetch_headers(self.fake, [2], fields=["From", "Subject"])
        self.assertEqual(commands(self.fake, "FETCH")[0][2], "(UID FLAGS BODY.PEEK[HEADER.FIELDS (From Subject)])")
        self.assertEqual(result[0].uid, "2")
        self.assertIn(b"Subject: Two", result[0].raw)
        self.assertIn(b"From: alice@example.com", result[0].raw)
        self.assertNotIn(b"To:", result[0].raw)
        self.assertNotIn(b"Message-ID", result[0].raw)

    def test_fields_never_drop_uid_or_flags(self):
        result = imap_direct.fetch_headers(self.fake, [1], fields=["Subject"])
        self.assertEqual(result[0].flags, frozenset({"\\Seen"}))
        self.assertEqual(result[0].uid, "1")

    def test_bad_field_name_is_refused(self):
        with self.assertRaises(ValueError):
            imap_direct.fetch_headers(self.fake, [1], fields=["Subject)] BODY[]"])
        self.assertEqual(commands(self.fake, "FETCH"), [])

    def test_empty_uid_list_does_not_call_the_server(self):
        self.assertEqual(imap_direct.fetch_headers(self.fake, []), [])
        self.assertEqual(commands(self.fake, "FETCH"), [])

    def test_unknown_uids_are_skipped(self):
        result = imap_direct.fetch_headers(self.fake, [9, 2, 8])
        self.assertEqual([r.uid for r in result], ["2"])

    def test_uid_set_is_compact(self):
        imap_direct.fetch_headers(self.fake, [1, 2, 3, 7])
        self.assertEqual(commands(self.fake, "FETCH")[0][1], "1:3,7")

    def test_fetch_message_uses_peek(self):
        message, flags = imap_direct.fetch_message(self.fake, 3)
        self.assertIn(b"Subject: Three", message)
        self.assertEqual(flags, frozenset({"\\Seen", "\\Flagged"}))
        fetches = commands(self.fake, "FETCH")
        self.assertEqual(len(fetches), 1)
        self.assertIn("BODY.PEEK[]", fetches[0][2])
        self.assertNotIn(NO_PEEK_SECTION, fetches[0][2])
        self.assertEqual(commands(self.fake, "STORE"), [])
        self.assertEqual([c for c in self.fake.calls if c[0] in ("STORE", "APPEND", "COPY", "EXPUNGE")], [])

    def test_fetch_message_gone_is_none(self):
        self.assertIsNone(imap_direct.fetch_message(self.fake, 99))


class _Conn:
    """Answers one fetch with canned data, to cover shapes the fake does not produce."""

    def __init__(self, data):
        self.data = data

    def uid(self, command, *args):
        return "OK", self.data


class ParseShapeTest(unittest.TestCase):
    def test_flags_after_the_literal(self):
        data = [(b"1 (UID 7 BODY[HEADER] {5}", b"Hi: x"), b" FLAGS (\\Seen \\Answered))"]
        result = imap_direct.fetch_headers(_Conn(data), [7])
        self.assertEqual(result, [RawHeaders("7", frozenset({"\\Seen", "\\Answered"}), b"Hi: x")])

    def test_uid_after_the_literal(self):
        data = [(b"1 (FLAGS (\\Seen) BODY[HEADER] {5}", b"Hi: x"), b" UID 7)"]
        self.assertEqual(imap_direct.fetch_headers(_Conn(data), [7])[0].uid, "7")

    def test_message_text_that_looks_like_a_uid_is_ignored(self):
        data = [(b"1 (UID 7 FLAGS () BODY[HEADER] {20}", b"Subject: UID 99 FLAGS (x)"), b")"]
        result = imap_direct.fetch_headers(_Conn(data), [7])
        self.assertEqual((result[0].uid, result[0].flags), ("7", frozenset()))

    def test_no_answer_data(self):
        self.assertEqual(imap_direct.fetch_headers(_Conn([None]), [7]), [])

    def test_a_refusal_is_a_protocol_error(self):
        class Refusing:
            def uid(self, *args):
                return "NO", [b"[SERVERBUG] try later"]

        with self.assertRaises(ImapError) as ctx:
            imap_direct.fetch_headers(Refusing(), [7])
        self.assertEqual(ctx.exception.code, "protocol")
        self.assertIn("try later", ctx.exception.detail)


class FetchMessageShapeTest(unittest.TestCase):
    @staticmethod
    def entry(uid, payload):
        head = b"1 (UID " + uid + b" FLAGS () " + NO_PEEK_SECTION.encode() + b" {%d}" % len(payload)
        return [(head, payload), b")"]

    def test_the_entry_for_the_requested_uid_wins_over_unsolicited_ones(self):
        data = self.entry(b"8", b"other") + self.entry(b"7", b"wanted")
        self.assertEqual(imap_direct.fetch_message(_Conn(data), 7), (b"wanted", frozenset()))

    def test_only_unsolicited_entries_mean_the_message_is_gone(self):
        self.assertIsNone(imap_direct.fetch_message(_Conn(self.entry(b"8", b"other")), 7))

    def test_text_the_ascii_wire_cannot_carry_is_a_protocol_error(self):
        class Strict:
            def uid(self, *args):
                raise UnicodeEncodeError("ascii", "caf\xe9", 3, 4, "ordinal not in range(128)")

        with self.assertRaises(ImapError) as ctx:
            imap_direct.search_uids(Strict(), gmail_raw="caf\xe9")
        self.assertEqual(ctx.exception.code, "protocol")


class ConnectTest(unittest.TestCase):
    PHRASES = [
        ("[AUTHENTICATIONFAILED] Invalid credentials (Failure)", "auth_failed"),
        ("Invalid credentials", "auth_failed"),
        ("LOGIN failed.", "auth_failed"),
        ("[ALERT] Application-specific password required: https://support.example.com/a", "app_password_required"),
        ("[WEBALERT https://accounts.example.com/signin] Web login required", "web_login_required"),
        ("[ALERT] Please log in via your web browser: https://support.example.com/b (Failure)", "web_login_required"),
        ("[ALERT] Your administrator has turned off IMAP access", "blocked_by_admin"),
        ("[UNAVAILABLE] Temporary authentication failure", "protocol"),
        ("[INUSE] Mailbox is locked by another session", "protocol"),
        ("[LIMIT] Connection limit reached for this account", "protocol"),
        ("[SERVERBUG] Internal error, try again", "protocol"),
        ("[OVERQUOTA] The account is over its quota", "protocol"),
        ("Too many simultaneous connections for this user", "protocol"),
    ]

    def connect_with(self, login_error):
        fake = FakeImap()
        fake.login_error = login_error
        with patch_imaplib(fake):
            with self.assertRaises(ImapError) as ctx:
                imap_direct.connect("imap.example.com", "u@example.com", "s3cret-pw")
        return fake, ctx.exception

    def test_auth_error_mapping(self):
        for phrase, code in self.PHRASES:
            for form in (phrase, phrase.encode()):
                with self.subTest(phrase=phrase, form=type(form).__name__):
                    self.assertEqual(self.connect_with(form)[1].code, code)

    def test_a_dropped_connection_during_login_is_not_a_bad_password(self):
        class Dropping(FakeImap):
            def login(self, user, password):
                raise imaplib.IMAP4.abort("socket error: EOF while using s3cret-pw")

        fake = Dropping()
        with patch_imaplib(fake):
            with self.assertRaises(ImapError) as ctx:
                imap_direct.connect("imap.example.com", "u@example.com", "s3cret-pw")
        self.assertEqual(ctx.exception.code, "protocol")
        self.assertIn("EOF", ctx.exception.detail)
        for text in (ctx.exception.detail, str(ctx.exception), repr(ctx.exception)):
            self.assertNotIn("s3cret-pw", text)
        self.assertIn(("LOGOUT",), fake.calls)

    def test_capabilities_are_refreshed_from_the_login_reply(self):
        class Listing(FakeImap):
            def login(self, user, password):
                self.untagged_responses = {"CAPABILITY": [b"IMAP4rev1 MOVE X-GM-EXT-1"]}
                return super().login(user, password)

        fake = Listing()
        with patch_imaplib(fake):
            conn = imap_direct.connect("imap.example.com", "u", "p")
        self.assertEqual(conn.capabilities, ("IMAP4REV1", "MOVE", "X-GM-EXT-1"))
        self.assertTrue(imap_direct.has_capability(conn, "x-gm-ext-1"))

    def test_capabilities_stay_as_they_were_without_a_login_listing(self):
        fake = FakeImap()
        with patch_imaplib(fake):
            conn = imap_direct.connect("imap.example.com", "u", "p")
        self.assertEqual(conn.capabilities, ("IMAP4REV1",))

    def test_a_user_with_a_line_break_or_nul_is_refused_before_connecting(self):
        for user in ("u@example.com\r\nA1 LOGOUT", "u\nx", "u\rx", "u\x00x"):
            with self.subTest(user=repr(user)):
                fake = FakeImap()
                with patch_imaplib(fake):
                    with self.assertRaises(ImapError) as ctx:
                        imap_direct.connect("imap.example.com", user, "s3cret-pw")
                self.assertEqual(ctx.exception.code, "protocol")
                self.assertNotIn("s3cret-pw", ctx.exception.detail)
                self.assertEqual(fake.calls, [])
                self.assertIsNone(fake.host)

    def test_connect_is_annotated_as_returning_the_tls_connection(self):
        self.assertIs(inspect.signature(imap_direct.connect).return_annotation, imaplib.IMAP4_SSL)

    def test_a_failed_login_closes_the_connection(self):
        fake, _ = self.connect_with("Invalid credentials")
        self.assertIn(("LOGOUT",), fake.calls)

    def test_error_detail_never_holds_the_password(self):
        _, err = self.connect_with("[AUTHENTICATIONFAILED] bad password s3cret-pw for u@example.com")
        self.assertEqual(err.code, "auth_failed")
        self.assertIn("bad password", err.detail)
        for text in (err.detail, str(err), repr(err)):
            self.assertNotIn("s3cret-pw", text)

    def test_a_password_imap_cannot_send_is_an_auth_error_without_the_text(self):
        class Strict(FakeImap):
            def login(self, user, password):
                password.encode("ascii")

        fake = Strict()
        with patch_imaplib(fake):
            with self.assertRaises(ImapError) as ctx:
                imap_direct.connect("imap.example.com", "u", "senhá")
        self.assertEqual(ctx.exception.code, "auth_failed")
        self.assertNotIn("senh", ctx.exception.detail)

    def test_host_not_found_code(self):
        fake = FakeImap()
        fake.connect_error = socket.gaierror(11001, "getaddrinfo failed")
        with patch_imaplib(fake):
            with self.assertRaises(ImapError) as ctx:
                imap_direct.connect("nope.example.com", "u", "p")
        self.assertEqual(ctx.exception.code, "host_not_found")

    def test_network_failures_have_their_own_codes(self):
        cases = [
            (socket.timeout("timed out"), "timeout"),
            (TimeoutError("timed out"), "timeout"),
            (ssl.SSLCertVerificationError(1, "certificate verify failed"), "tls_failed"),
            (ssl.SSLError(1, "wrong version number"), "tls_failed"),
            (ConnectionRefusedError(111, "refused"), "protocol"),
            (imaplib.IMAP4.error("unexpected greeting"), "protocol"),
        ]
        for exc, code in cases:
            with self.subTest(exc=repr(exc)):
                fake = FakeImap()
                fake.connect_error = exc
                with patch_imaplib(fake):
                    with self.assertRaises(ImapError) as ctx:
                        imap_direct.connect("imap.example.com", "u", "p")
                self.assertEqual(ctx.exception.code, code)

    def test_a_dropped_session_during_a_read_is_an_imap_error(self):
        class Dropping(FakeImap):
            def uid(self, *args):
                raise ConnectionResetError(104, "reset by peer")

        with self.assertRaises(ImapError) as ctx:
            imap_direct.search_uids(selected(Dropping({"INBOX": []})))
        self.assertEqual(ctx.exception.code, "protocol")

    def test_a_bug_in_the_caller_is_not_swallowed(self):
        class Broken:
            def uid(self, *args):
                raise KeyError("bug")

        with self.assertRaises(KeyError):
            imap_direct.search_uids(Broken())

    def test_fake_records_connection_args(self):
        fake = FakeImap()
        with patch_imaplib(fake):
            conn = imap_direct.connect("imap.example.com", "u", "p", port=993, timeout=60.0)
        self.assertIs(conn, fake)
        self.assertEqual((fake.host, fake.port, fake.timeout), ("imap.example.com", 993, 60.0))
        self.assertEqual(fake.credentials, ("u", "p"))
        self.assertEqual(fake.folders, {})

    def test_the_tls_context_checks_certificates(self):
        fake = FakeImap()
        with patch_imaplib(fake):
            imap_direct.connect("imap.example.com", "u", "p")
        self.assertEqual(fake.ssl_context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(fake.ssl_context.check_hostname)

    def test_has_capability(self):
        fake = FakeImap()
        fake.capabilities = ("IMAP4REV1", "X-GM-EXT-1")
        self.assertTrue(imap_direct.has_capability(fake, "x-gm-ext-1"))
        self.assertFalse(imap_direct.has_capability(fake, "MOVE"))

    def test_unknown_error_code_is_refused(self):
        with self.assertRaises(ValueError):
            ImapError("made_up")


class FakeBehaviourTest(unittest.TestCase):
    def test_fake_fetch_without_uid_item(self):
        fake = FakeImap({"INBOX": [make_message(7, flags={"\\Seen"})]})
        fake.select('"INBOX"')
        typ, data = fake.uid("fetch", "7", "(FLAGS BODY.PEEK[])")
        self.assertEqual(typ, "OK")
        raw = make_message(7)[1]
        self.assertEqual(
            data,
            [(b"1 (UID 7 FLAGS (\\Seen) BODY[] {%d}" % len(raw), raw), b")"],
        )

    def test_fake_answers_the_older_client_dialect(self):
        fake = FakeImap({"INBOX": [make_message(1), make_message(2, "Two")]})
        self.assertEqual(fake.select('"INBOX"')[0], "OK")
        self.assertEqual(fake.uid("search", None, "ALL"), ("OK", [b"1 2"]))
        self.assertEqual(fake.uid("search", None, "UID 9:*"), ("OK", [b"2"]))
        self.assertEqual(fake.uid("search", None, "SINCE", "30-Dec-2026"), ("OK", [b""]))
        typ, data = fake.uid("fetch", "2", "(BODY.PEEK[HEADER.FIELDS (DATE SUBJECT)])")
        head, payload = data[0]
        self.assertTrue(head.startswith(b"2 (UID 2 BODY[HEADER.FIELDS (DATE SUBJECT)] {"))
        self.assertEqual(
            payload,
            b"Subject: Two\r\nDate: Thu, 17 Dec 2026 10:00:00 +0000\r\n\r\n",
        )
        self.assertEqual(data[1], b")")
        self.assertEqual(fake.uid("fetch", "9", "(FLAGS)"), ("OK", [None]))

    def test_fake_needs_a_selected_folder(self):
        with self.assertRaises(imaplib.IMAP4.error):
            FakeImap({"INBOX": []}).uid("search", None, "ALL")

    def test_fake_refuses_anything_that_changes_the_mailbox(self):
        fake = selected(mailbox(make_message(1)))
        attempts = [
            lambda: fake.store("1", "+FLAGS", "\\Seen"),
            lambda: fake.append("INBOX", None, None, b"x"),
            lambda: fake.copy("1", "Other"),
            lambda: fake.expunge(),
            lambda: fake.uid("store", "1", "+FLAGS", "(\\Seen)"),
            lambda: fake.uid("fetch", "1", "(" + NO_PEEK_SECTION + ")"),
            lambda: fake.uid("fetch", "1", "(RFC822)"),
            lambda: fake.uid("fetch", "1", "(UID RFC822.TEXT)"),
        ]
        for attempt in attempts:
            with self.assertRaises(ForbiddenCommand):
                attempt()

    def test_fake_fails_loudly_on_a_fetch_item_it_cannot_answer(self):
        fake = selected(mailbox(make_message(1)))
        for item in ("(INTERNALDATE)", "(UID ENVELOPE)", "(RFC822.SIZE)"):
            with self.subTest(item=item):
                with self.assertRaises(NotImplementedError):
                    fake.uid("fetch", "1", item)

    def test_allow_writes_lets_a_non_peek_fetch_through(self):
        fake = selected(FakeImap({"INBOX": [make_message(1)]}, allow_writes=True))
        typ, data = fake.uid("fetch", "1", "(" + NO_PEEK_SECTION + ")")
        self.assertEqual(typ, "OK")

    def test_fake_is_self_contained(self):
        tree = ast.parse(FAKE_PATH.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "relative import in the fake")
                roots = [node.module.split(".")[0]]
            elif isinstance(node, ast.Import):
                roots = [alias.name.split(".")[0] for alias in node.names]
            else:
                continue
            for root in roots:
                self.assertIn(root, sys.stdlib_module_names, f"{root} is not standard library")
        spec = importlib.util.spec_from_file_location("fake_imap_by_path", FAKE_PATH)
        loaded = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(loaded)
        fake = loaded.FakeImap({"INBOX": [loaded.make_message(3)]})
        with loaded.patch_imaplib(fake):
            conn = imaplib.IMAP4_SSL("imap.example.com", 993)
            conn.login("u", "p")
            conn.select('"INBOX"')
            self.assertEqual(conn.uid("search", None, "ALL"), ("OK", [b"3"]))
        self.assertIs(conn, fake)

    def test_fake_loads_alone_in_a_clean_interpreter(self):
        code = (
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('fake_imap_alone', sys.argv[1])\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "assert 'mail_that_matters' not in sys.modules\n"
            "print(sorted(mod.FakeImap().folders))\n"
        )
        with tempfile.TemporaryDirectory() as elsewhere:
            done = subprocess.run(
                [sys.executable, "-I", "-c", code, str(FAKE_PATH)],
                cwd=elsewhere, capture_output=True, text=True, timeout=60,
            )
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "[]"), done.stderr)


class NoReadWithoutPeekTest(unittest.TestCase):
    def test_the_module_never_spells_the_unsafe_fetch_item(self):
        source = (Path(SCRIPTS) / "mail_that_matters" / "imap_direct.py").read_text(encoding="utf-8")
        without_peek = [line for line in source.splitlines() if "BODY" + "[" in line]
        self.assertEqual(without_peek, [])
        self.assertIn("BODY.PEEK[", source)


if __name__ == "__main__":
    unittest.main()
