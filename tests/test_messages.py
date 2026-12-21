import os
import re
import unittest
from pathlib import Path
from unittest import mock

from tests import SCRIPTS

from mail_that_matters import messages
from mail_that_matters.config import Config
from mail_that_matters.messages import MESSAGES, error_message, known, lang, t

PKG = SCRIPTS / "mail_that_matters"
# Where a code is written down as a literal, and the ones that reach a command through a variable.
CODE_PATTERNS = (
    r'cli\.fail\(\s*"(\w+)"', r'fail_code\(\s*"(\w+)"', r'(?:ReadError|PendingError|BackendError|ImapError)\(\s*"(\w+)"',
    r'"code": "(\w+)"',
)
VIA_VARIABLE = {"app_password_required", "web_login_required", "blocked_by_admin", "advanced_setup",
                "imap_host_missing", "no_pending_file", "empty_password", "invalid_password", "unsafe_path"}
ENGLISH_ONLY_TASK_13 = "The mail server did not accept the login for this account."


def codes_in_the_package() -> set[str]:
    found = set(VIA_VARIABLE)
    for path in PKG.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in CODE_PATTERNS:
            found.update(re.findall(pattern, text))
    return found


class EveryCodeTest(unittest.TestCase):
    def test_each_code_has_en_and_pt(self):
        missing = [code for code in sorted(codes_in_the_package())
                   if not (MESSAGES.get(code, {}).get("en") and MESSAGES.get(code, {}).get("pt"))]
        self.assertEqual(missing, [])

    def test_the_two_languages_say_something_different(self):
        same = [key for key, entry in MESSAGES.items() if entry["en"] == entry["pt"]]
        self.assertEqual(same, [])

    def test_the_diagnostic_sentences_are_the_fixed_ones(self):
        self.assertEqual(t("timeout", "en"), "The server did not answer in time.")
        self.assertEqual(t("host_not_found", "en"),
                         "The server name was not found. Check the IMAP host or your connection.")
        self.assertEqual(t("blocked_by_admin", "en"),
                         "Your organization blocks this kind of access. Ask the administrator to allow IMAP.")
        self.assertEqual(t("tls_failed", "en"),
                         "The secure connection failed (TLS). Check the date and time of this computer.")
        self.assertTrue(t("auth_failed", "en").startswith("The password was refused. If it is a Gmail or Yahoo"))
        self.assertNotEqual(t("auth_failed", "en"), ENGLISH_ONLY_TASK_13)

    def test_no_sentence_has_a_dash_used_as_punctuation(self):
        bad = [(key, lng) for key, entry in MESSAGES.items() for lng, text in entry.items()
               if "\u2014" in text or "\u2013" in text or " - " in text]
        self.assertEqual(bad, [])


class LangTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("MTM_LANG", None)

    def test_lang_pt_from_env(self):
        os.environ["MTM_LANG"] = "pt"
        self.assertEqual(lang(None), "pt")
        self.assertEqual(error_message("timeout"), t("timeout", "pt"))

    def test_the_config_wins_over_the_environment(self):
        os.environ["MTM_LANG"] = "pt"
        self.assertEqual(lang(Config(accounts={}, language="en")), "en")
        self.assertEqual(lang(Config(accounts={}, language="pt-BR")), "pt")

    def test_a_portuguese_locale_means_pt(self):
        for name in ("pt_BR", "Portuguese_Brazil"):
            with mock.patch.object(messages.locale, "getlocale", return_value=(name, "UTF-8")):
                self.assertEqual(lang(None), "pt")

    def test_everything_else_is_english(self):
        os.environ["MTM_LANG"] = "xx"
        with mock.patch.object(messages.locale, "getlocale", return_value=("de_DE", "UTF-8")):
            self.assertEqual(lang(Config(accounts={}, language="fr")), "en")
        with mock.patch.object(messages.locale, "getlocale", side_effect=ValueError("odd")):
            self.assertEqual(lang(None), "en")


class SentenceTest(unittest.TestCase):
    def test_names_are_filled_in_and_braces_in_names_are_harmless(self):
        text = t("password_file_next", "en", name="work")
        self.assertIn("accounts password-save work", text)
        self.assertIn("{x}", t("password_file_next", "en", name="{x}"))

    def test_a_missing_value_leaves_the_sentence_whole(self):
        self.assertIn("{name}", t("password_file_next", "en", other="x"))

    def test_an_unknown_key_or_language_never_raises(self):
        self.assertEqual(t("nope", "en"), "Something went wrong.")
        self.assertEqual(t("nope", "pt"), "Algo deu errado.")
        self.assertEqual(t("timeout", "xx"), t("timeout", "en"))
        self.assertEqual(error_message(None, "en"), "Something went wrong.")  # type: ignore[arg-type]

    def test_known_matches_the_table(self):
        self.assertTrue(known("auth_failed"))
        self.assertFalse(known("nope"))
        self.assertFalse(known(None))
        self.assertFalse(known(["auth_failed"]))

    def test_the_default_language_of_error_message_follows_lang(self):
        with mock.patch.dict(os.environ, {"MTM_LANG": "pt"}):
            self.assertEqual(error_message("auth_failed"), t("auth_failed", "pt"))
        self.assertEqual(error_message("auth_failed", "en"), t("auth_failed", "en"))


if __name__ == "__main__":
    unittest.main()
