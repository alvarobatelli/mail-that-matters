import json
import unittest

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters.account_test import test_account as run_account_test
from mail_that_matters.config import Account
from mail_that_matters.messages import MESSAGES, t
from mail_that_matters.model import BackendError

from tests.fakes.engines import FakeBackend

ACCT = Account(name="work", email="me@example.com", imap_host="imap.example.com")


def factory(backend):
    return lambda acct: backend


class Raises:
    """An engine whose very construction fails, the way a missing engine does."""

    def __init__(self, exc):
        self.exc = exc

    def __call__(self, acct):
        raise self.exc


class AccountTestTest(unittest.TestCase):
    def test_account_test_maps_auth_failed(self):
        backend = FakeBackend({"INBOX": {}}, fail="enter", fail_code="auth_failed")
        out = run_account_test(ACCT, factory(backend), language="en")
        self.assertEqual((out["account"], out["ok"], out["code"]), ("work", False, "auth_failed"))
        self.assertEqual(out["message"], t("auth_failed", "en"))
        self.assertIn("accounts password-file work", out["fix"])

    def test_the_server_words_never_reach_the_answer(self):
        backend = FakeBackend({"INBOX": {}}, fail="enter", fail_code="auth_failed")
        out = run_account_test(ACCT, factory(backend), language="en")
        self.assertNotIn("hunter2", json.dumps(out))
        self.assertNotIn("SERVER-SAID", json.dumps(out))

    def test_every_diagnostic_code_has_a_sentence_and_a_fix(self):
        for code in ("auth_failed", "app_password_required", "web_login_required", "blocked_by_admin",
                     "host_not_found", "timeout", "tls_failed"):
            backend = FakeBackend({"INBOX": {}}, fail="enter", fail_code=code)
            for language in ("en", "pt"):
                out = run_account_test(ACCT, factory(backend), language=language)
                self.assertEqual((out["ok"], out["code"], out["message"]), (False, code, t(code, language)))
                self.assertTrue(out["fix"], code)
                self.assertNotIn("{", out["fix"])

    def test_a_working_account_says_so(self):
        out = run_account_test(ACCT, factory(FakeBackend({"INBOX": {}})), language="pt")
        self.assertEqual(out, {"account": "work", "ok": True, "code": None,
                               "message": t("test_ok", "pt"), "fix": None})

    def test_a_missing_inbox_is_folder_missing(self):
        out = run_account_test(ACCT, factory(FakeBackend({"Other": {}})), language="en")
        self.assertEqual((out["ok"], out["code"]), (False, "folder_missing"))

    def test_the_inbox_is_the_only_thing_looked_at(self):
        class Spy(FakeBackend):
            def __init__(self):
                super().__init__({"INBOX": {"1": b"x"}})
                self.asked = []

            def folder_state(self, folder):
                self.asked.append(folder)
                return super().folder_state(folder)

            def fetch_raw(self, folder, uids):
                raise AssertionError("a test must not read messages")

        spy = Spy()
        run_account_test(ACCT, factory(spy))
        self.assertEqual(spy.asked, ["INBOX"])

    def test_an_unknown_code_or_a_crash_is_internal_error(self):
        odd = Raises(BackendError("made_up_code", "path C:/Users/x"))
        crash = Raises(RuntimeError("secret /home/user"))
        for failing in (odd, crash):
            out = run_account_test(ACCT, failing, language="en")
            self.assertEqual((out["ok"], out["code"], out["fix"]), (False, "internal_error", None))
            self.assertNotIn("secret", json.dumps(out))
            self.assertNotIn("Users", json.dumps(out))

    def test_fix_keys_exist_in_both_languages(self):
        for key, entry in MESSAGES.items():
            if key.startswith("fix_"):
                self.assertIn(key[4:], MESSAGES)
                self.assertTrue(entry["en"] and entry["pt"])


if __name__ == "__main__":
    unittest.main()
