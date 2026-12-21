import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import commands_jev, config, jev_key, paths, secrets_store
from mail_that_matters.messages import MESSAGES, t

from tests.fakes.clirun import CliHomeCase, run_cli
from tests.fakes.secret_store import FakeOsStore

KEY = "tsk-live-4f9d2c8e71b0a3d5"
OPENROUTER_KEY = "sk-or-v1-7c1e90aa55b2d4f6"
PASSWORD = "app-pass-1234"


class FakeJevError(Exception):
    """What the engine's JevError looks like to the command: an exception with a `code`."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class FakeClient:
    def __init__(self, answers=None, error=None):
        self.answers = {"problem_notice": 0.9} if answers is None else answers
        self.error = error
        self.keys, self.calls = [], []

    def factory(self, key):
        self.keys.append(key)
        return self

    def ask(self, state, questions):
        self.calls.append((state, questions))
        if self.error is not None:
            raise self.error
        return self.answers


class JevCase(CliHomeCase):
    def setUp(self):
        super().setUp()
        for name in (jev_key.ENV,):
            os.environ.pop(name, None)

    def save_jev_key(self, value=KEY):
        code, out = run_cli("jev", "key-file", "--no-open")
        self.assertEqual(code, 0, out)
        Path(out["path"]).write_text(value + "\n", encoding="utf-8")
        code, out = run_cli("jev", "key-save")
        self.assertEqual(code, 0, out)
        return out

    @staticmethod
    def flags():
        return {name: acct.jev for name, acct in config.load().accounts.items()}

    @staticmethod
    def config_text():
        return (paths.config_dir() / "config.json").read_text(encoding="utf-8")


class OnOffTest(JevCase):
    def test_jev_on_without_yes_only_previews(self):
        self.add_account("work")
        before = self.config_text()
        code, out = run_cli("jev", "on")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["preview"], out["enabled"], out["accounts"]), (True, False, ["work"]))
        self.assertEqual(len(out["leaves_the_computer"]), 4)
        self.assertIn("1000", out["leaves_the_computer"][2])
        self.assertIn("Never sent", out["never_leaves_the_computer"])
        self.assertEqual(out["hosts"], ["api.typesafe.ai", "openrouter.ai"])  # no key yet: either could be used
        self.assertIsNone(out["service"])
        self.assertEqual(out["price_usd_per_million_input_tokens"], 0.042)
        self.assertEqual(out["max_requests_per_run"], 200)
        self.assertIn("0.042", out["message"])
        self.assertIn("200", out["message"])
        self.assertEqual(out["confirm"], "jev on --yes")
        self.assertEqual(self.config_text(), before)
        self.assertEqual(self.flags(), {"work": False})

    def test_the_preview_names_the_service_of_the_saved_key(self):
        self.add_account("work")
        self.save_jev_key(OPENROUTER_KEY)
        code, out = run_cli("jev", "on", "--account", "work")
        self.assertEqual((code, out["service"], out["hosts"]), (0, "openrouter", ["openrouter.ai"]))
        self.assertEqual(out["confirm"], "jev on --yes --account work")
        self.save_jev_key(KEY)
        self.assertEqual(run_cli("jev", "on")[1]["hosts"], ["api.typesafe.ai"])

    def test_the_preview_text_is_in_both_languages(self):
        for key in ("jev_leaves_domain", "jev_leaves_subject", "jev_leaves_excerpt", "jev_leaves_flags",
                    "jev_never_leaves", "jev_preview_note"):
            self.assertTrue(MESSAGES[key]["en"] and MESSAGES[key]["pt"], key)
        self.add_account("work")
        with mock.patch.dict(os.environ, {"MTM_LANG": "pt"}):
            out = run_cli("jev", "on")[1]
        self.assertIn("Nunca enviado", out["never_leaves_the_computer"])

    def test_jev_on_yes_sets_all_accounts(self):
        self.add_account("work")
        self.add_account("home", "me@yahoo.com")
        code, out = run_cli("jev", "on", "--yes")
        self.assertEqual((code, out["preview"], out["enabled"], out["accounts"]), (0, False, True, ["work", "home"]))
        self.assertEqual(self.flags(), {"work": True, "home": True})
        self.assertEqual((out["warning"], out["next"], out["has_key"]), ("no_key", "jev key-file", False))

    def test_jev_on_with_a_saved_key_has_no_warning(self):
        self.add_account("work")
        self.save_jev_key()
        out = run_cli("jev", "on", "--yes")[1]
        self.assertNotIn("warning", out)
        self.assertTrue(out["has_key"])

    def test_jev_on_account_sets_one(self):
        self.add_account("work")
        self.add_account("home", "me@yahoo.com")
        code, out = run_cli("jev", "on", "--account", "home", "--yes")
        self.assertEqual((code, out["accounts"]), (0, ["home"]))
        self.assertEqual(self.flags(), {"work": False, "home": True})

    def test_jev_on_for_a_missing_account_or_none_at_all_fails_in_words(self):
        code, out = run_cli("jev", "on", "--yes")
        self.assertEqual((code, out["error"]["code"]), (1, "no_accounts"))
        self.add_account("work")
        for name, expected in (("ghost", "unknown_account"), ("../x", "invalid_account_name")):
            code, out = run_cli("jev", "on", "--account", name, "--yes")
            self.assertEqual((code, out["error"]["code"]), (1, expected), name)
        self.assertEqual(self.flags(), {"work": False})

    def test_jev_off(self):
        self.add_account("work")
        self.add_account("home", "me@yahoo.com")
        run_cli("jev", "on", "--yes")
        code, out = run_cli("jev", "off", "--account", "work")
        self.assertEqual((code, out["enabled"], out["accounts"]), (0, False, ["work"]))
        self.assertEqual(self.flags(), {"work": False, "home": True})
        code, out = run_cli("jev", "off")
        self.assertEqual((code, out["accounts"]), (0, ["work", "home"]))
        self.assertEqual(self.flags(), {"work": False, "home": False})
        self.assertNotIn("key_deleted", out)

    def test_jev_off_with_no_accounts_is_fine(self):
        self.assertEqual(run_cli("jev", "off")[0], 0)

    def test_jev_off_forget_key_clears_key_and_all_flags(self):
        self.add_account("work")
        self.add_account("home", "me@yahoo.com")
        self.save_jev_key()
        run_cli("jev", "on", "--yes")
        key_path = jev_key.key_file()
        key_path.write_text("half pasted", encoding="utf-8")  # a key file nobody saved yet goes too
        code, out = run_cli("jev", "off", "--forget-key")
        self.assertEqual((code, out["key_deleted"], out["accounts"]), (0, True, ["work", "home"]))
        self.assertEqual(self.flags(), {"work": False, "home": False})
        self.assertIsNone(jev_key.load_key())
        self.assertFalse(key_path.exists())
        self.assertEqual(run_cli("jev", "off", "--forget-key")[1]["key_deleted"], False)

    def test_forget_key_cannot_be_limited_to_one_account(self):
        self.add_account("work")
        self.save_jev_key()
        run_cli("jev", "on", "--yes")
        code, out = run_cli("jev", "off", "--account", "work", "--forget-key")
        self.assertEqual((code, out["error"]["code"]), (2, "jev_forget_all"))
        self.assertEqual(jev_key.load_key(), KEY)
        self.assertEqual(self.flags(), {"work": True})

    def test_removing_an_account_removes_its_jev_choice(self):
        self.add_account("work")
        self.add_account("home", "me@yahoo.com")
        self.save_jev_key()
        run_cli("jev", "on", "--yes")
        self.assertEqual(run_cli("accounts", "remove", "work", "--yes")[0], 0)
        self.assertEqual(self.flags(), {"home": True})
        self.add_account("work")
        self.assertEqual(self.flags(), {"home": True, "work": False})
        self.assertEqual(jev_key.load_key(), KEY)  # the key is for every account: it stays


class StatusTest(JevCase):
    def test_jev_status_reports_per_account_and_global_service(self):
        self.add_account("work")
        self.add_account("home", "me@yahoo.com")
        run_cli("jev", "on", "--account", "home", "--yes")
        code, out = run_cli("jev", "status")
        self.assertEqual(code, 0)
        self.assertEqual(out["accounts"], [{"name": "work", "jev": False}, {"name": "home", "jev": True}])
        self.assertEqual((out["has_key"], out["service"], out["hosts"]), (False, None, []))
        self.save_jev_key(OPENROUTER_KEY)
        out = run_cli("jev", "status")[1]
        self.assertEqual((out["has_key"], out["service"], out["hosts"]), (True, "openrouter", ["openrouter.ai"]))
        self.save_jev_key(KEY)
        self.assertEqual(run_cli("jev", "status")[1]["service"], "typesafe")

    def test_status_with_no_accounts(self):
        out = run_cli("jev", "status")[1]
        self.assertEqual((out["accounts"], out["has_key"]), ([], False))

    def test_the_environment_key_counts(self):
        with mock.patch.dict(os.environ, {jev_key.ENV: OPENROUTER_KEY}):
            out = run_cli("jev", "status")[1]
        self.assertEqual((out["has_key"], out["service"]), (True, "openrouter"))
        self.assertNotIn(OPENROUTER_KEY, json.dumps(out))


class KeyFlowTest(JevCase):
    def test_key_file_then_key_save_stores_and_deletes_file(self):
        code, out = run_cli("jev", "key-file", "--no-open")
        self.assertEqual((code, out["opened"]), (0, False))
        path = Path(out["path"])
        self.assertEqual(path, jev_key.key_file())
        self.assertEqual(path.parent, paths.state_dir() / "jev")
        self.assertEqual((path.read_text(encoding="utf-8"), "jev key-save" in out["message"]), ("", True))
        path.write_text(f"{KEY}\nignored second line\n", encoding="utf-8")
        code, out = run_cli("jev", "key-save")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["saved"], out["stored_in"], out["service"], out["key_file_removed"], out["next"]),
                         (True, "file", "typesafe", True, "jev test"))
        self.assertEqual((out["warning"], out["message"]), ("plain_file", t("jev_key_plain_file", "en")))
        self.assertFalse(path.exists())
        self.assertEqual(jev_key.load_key(), KEY)

    def test_an_openrouter_key_is_named_so(self):
        self.assertEqual(self.save_jev_key(OPENROUTER_KEY)["service"], "openrouter")

    def test_key_file_opens_in_the_editor_unless_told_not_to(self):
        with mock.patch.object(commands_jev.commands_accounts, "_open_in_editor", return_value=True) as opener:
            code, out = run_cli("jev", "key-file")
        self.assertEqual((code, out["opened"]), (0, True))
        opener.assert_called_once_with(jev_key.key_file())

    def test_a_second_key_file_wipes_the_first(self):
        path = Path(run_cli("jev", "key-file", "--no-open")[1]["path"])
        path.write_text(KEY, encoding="utf-8")
        run_cli("jev", "key-file", "--no-open")
        self.assertEqual(path.read_text(encoding="utf-8"), "")

    def test_key_save_problems_are_said_in_words_about_the_key(self):
        code, out = run_cli("jev", "key-save")
        self.assertEqual((code, out["error"]["code"]), (1, "jev_no_key_file"))
        path = Path(run_cli("jev", "key-file", "--no-open")[1]["path"])
        code, out = run_cli("jev", "key-save")
        self.assertEqual(out["error"]["code"], "jev_empty_key")
        path.write_bytes(b"\xff\xfe\x00bad")
        code, out = run_cli("jev", "key-save")
        self.assertEqual(out["error"]["code"], "jev_invalid_key")
        self.assertTrue(path.exists())  # kept for a second try
        for code_name in ("jev_no_key_file", "jev_empty_key", "jev_invalid_key"):
            self.assertNotIn("password", t(code_name, "en").lower())

    def test_key_never_printed(self):
        self.add_account("work")
        outputs = [self.save_jev_key(), run_cli("jev", "status")[1], run_cli("jev", "on")[1],
                   run_cli("jev", "on", "--yes")[1], run_cli("uninstall")[1], run_cli("doctor")[1],
                   run_cli("accounts", "list")[1]]
        client = FakeClient()
        with mock.patch.object(commands_jev, "make_client", client.factory):
            outputs.append(run_cli("jev", "test")[1])
        client.error = FakeJevError("key_refused")
        with mock.patch.object(commands_jev, "make_client", client.factory):
            outputs.append(run_cli("jev", "test")[1])
        outputs.append(run_cli("jev", "off", "--forget-key")[1])
        text = json.dumps(outputs)
        self.assertNotIn(KEY, text)
        self.assertNotIn(KEY[:8], text)
        self.assertIn("jev_key", text)  # the uninstall preview did run

    def test_a_key_in_the_environment_is_used_and_never_printed(self):
        with mock.patch.dict(os.environ, {jev_key.ENV: "  env-key-abc123  "}):
            self.assertEqual(jev_key.load_key(), "env-key-abc123")
            client = FakeClient()
            with mock.patch.object(commands_jev, "make_client", client.factory):
                out = run_cli("jev", "test")[1]
        self.assertEqual(client.keys, ["env-key-abc123"])
        self.assertNotIn("env-key-abc123", json.dumps(out))


class NamespaceTest(JevCase):
    def test_key_namespace_never_collides_with_account_named_jev(self):
        for name in ("jev", "key"):  # the account names the Jev key uses inside its own namespace
            self.add_account(name, f"{name}@gmail.com")
            self.save_password(name, f"{PASSWORD}-{name}")
        self.save_jev_key()
        self.assertEqual(secrets_store.get_password("jev"), f"{PASSWORD}-jev")
        self.assertEqual(secrets_store.get_password("key"), f"{PASSWORD}-key")
        self.assertEqual(jev_key.load_key(), KEY)
        self.assertEqual(sorted(p.name for p in (paths.state_dir() / "secrets").iterdir()), ["jev", "key"])
        self.assertEqual(run_cli("jev", "off", "--forget-key")[1]["key_deleted"], True)
        self.assertEqual(secrets_store.get_password("jev"), f"{PASSWORD}-jev")  # the passwords stay
        self.assertEqual(secrets_store.get_password("key"), f"{PASSWORD}-key")
        secrets_store.delete_password("jev")
        self.save_jev_key()
        self.assertEqual(jev_key.load_key(), KEY)  # and the account's end does not take the key along

    def test_in_an_os_store_the_key_has_a_target_of_its_own(self):
        store = FakeOsStore()
        with store.active():
            self.assertEqual(secrets_store.set_password("jev", PASSWORD), "fake")
            self.assertEqual(jev_key.save_key(KEY), "fake")
            self.assertEqual(secrets_store.get_password("jev"), PASSWORD)
            self.assertEqual(jev_key.load_key(), KEY)
            self.assertEqual(len(store.items), 2)
            self.assertEqual(store.items[("mail-that-matters", "jev")], PASSWORD)
            self.assertEqual(store.items[("mail-that-matters-jev", "key")], KEY)
            self.assertTrue(jev_key.forget_key())
            self.assertEqual(list(store.items), [("mail-that-matters", "jev")])
        self.assertEqual(secrets_store._wincred_target("jev"), "mail-that-matters:jev")
        self.assertEqual(secrets_store._wincred_target("key", "mail-that-matters-jev"), "mail-that-matters-jev:key")

    def test_the_other_stores_name_the_key_apart_too(self):
        seen = []
        done = mock.Mock(returncode=0, stdout=b"")
        for platform, label in (("darwin", "security"), ("linux", "secret-tool")):
            with mock.patch.object(secrets_store, "_platform", lambda: platform), \
                    mock.patch.dict(os.environ, {"MTM_SECRETS_BACKEND": ""}), \
                    mock.patch.object(secrets_store.subprocess, "run", side_effect=lambda argv, **kw: seen.append(argv)
                                      or done):
                secrets_store.set_password("jev", PASSWORD)
                secrets_store.set_secret("key", KEY, namespace="jev")
        mac = [argv for argv in seen if argv[0] == "security" and argv[1] == "add-generic-password"]
        self.assertEqual([argv[argv.index("-s") + 1] for argv in mac], ["mail-that-matters", "mail-that-matters-jev"])
        tool = [argv for argv in seen if argv[0] == "secret-tool" and argv[1] == "store"]
        self.assertEqual([argv[2] for argv in tool], ["--label=mail-that-matters: jev", "--label=mail-that-matters-jev: key"])
        self.assertEqual([argv[4] for argv in tool], ["mail-that-matters", "mail-that-matters-jev"])
        self.assertTrue(all(KEY.encode() not in b"".join(a.encode() for a in argv if a != "-w") for argv in tool))

    def test_an_account_environment_override_never_reaches_the_key(self):
        self.save_jev_key()
        with mock.patch.dict(os.environ, {"MTM_SECRET_KEY": "someone-elses-password"}):
            self.assertEqual(jev_key.load_key(), KEY)
            self.assertEqual(secrets_store.get_password("key"), "someone-elses-password")

    def test_the_key_file_is_not_the_password_file_of_an_account_named_key(self):
        self.add_account("key", "key@gmail.com")
        account_file = Path(run_cli("accounts", "password-file", "key", "--no-open")[1]["path"])
        account_file.write_text(PASSWORD, encoding="utf-8")
        key_file = Path(run_cli("jev", "key-file", "--no-open")[1]["path"])
        self.assertNotEqual(account_file, key_file)
        self.assertEqual(account_file.read_text(encoding="utf-8"), PASSWORD)  # the Jev file did not touch it
        self.assertEqual(key_file.read_text(encoding="utf-8"), "")


class TestCommandTest(JevCase):
    def test_jev_test_ok(self):
        self.save_jev_key(OPENROUTER_KEY)
        client = FakeClient()
        with mock.patch.object(commands_jev, "make_client", client.factory):
            code, out = run_cli("jev", "test")
        self.assertEqual((code, out["result"], out["service"]), (0, "ok", "openrouter"))
        self.assertEqual(out["message"], t("jev_test_ok", "en"))
        self.assertEqual(client.keys, [OPENROUTER_KEY])
        (state, questions), = client.calls
        self.assertEqual(set(state), {"sender_domain", "subject"})  # a made-up sample: no mail, no address
        self.assertEqual(list(questions), ["problem_notice"])
        self.assertNotIn("@", json.dumps([state, questions]))

    def test_jev_test_key_refused_message(self):
        self.save_jev_key()
        client = FakeClient(error=FakeJevError("key_refused"))
        with mock.patch.object(commands_jev, "make_client", client.factory):
            code, out = run_cli("jev", "test")
        self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "jev_key_refused"))
        self.assertIn("refused the key", out["error"]["message"])
        self.assertNotIn(KEY, json.dumps(out))

    def test_every_engine_error_has_its_sentence_in_both_languages(self):
        self.save_jev_key()
        for code_name in ("key_refused", "rate_limited", "timeout", "bad_request", "network", "bad_answer"):
            client = FakeClient(error=FakeJevError(code_name))
            with mock.patch.object(commands_jev, "make_client", client.factory):
                code, out = run_cli("jev", "test")
            self.assertEqual((code, out["error"]["code"]), (1, f"jev_{code_name}"))
            self.assertEqual(out["error"]["message"], t(f"jev_{code_name}", "en"))
            self.assertTrue(MESSAGES[f"jev_{code_name}"]["pt"])

    def test_an_unexpected_failure_or_answer_is_a_plain_failure(self):
        self.save_jev_key()
        for client, expected in ((FakeClient(error=RuntimeError(f"boom {KEY}")), "jev_failed"),
                                 (FakeClient(error=FakeJevError("surprise")), "jev_failed"),
                                 (FakeClient(answers={}), "jev_bad_answer"),
                                 (FakeClient(answers=["no"]), "jev_bad_answer")):
            with mock.patch.object(commands_jev, "make_client", client.factory):
                code, out = run_cli("jev", "test")
            self.assertEqual((code, out["error"]["code"]), (1, expected))
            self.assertNotIn("boom", json.dumps(out))

    def test_jev_test_without_a_key_says_so_and_asks_nothing(self):
        client = FakeClient()
        with mock.patch.object(commands_jev, "make_client", client.factory):
            code, out = run_cli("jev", "test")
        self.assertEqual((code, out["error"]["code"], client.calls), (1, "jev_no_key", []))

    def test_the_engine_is_imported_only_when_a_test_really_runs(self):
        # Other test files import the engine; start from a module table without it.
        modules = mock.patch.dict(sys.modules)  # enterContext needs 3.11; 3.10 is supported
        modules.start()
        self.addCleanup(modules.stop)
        sys.modules.pop("mail_that_matters.jev_engine", None)
        self.save_jev_key()
        self.add_account("work")
        for argv in (("jev", "status"), ("jev", "on", "--yes"), ("jev", "off"), ("jev", "on")):
            run_cli(*argv)
        client = FakeClient()
        with mock.patch.object(commands_jev, "make_client", client.factory):
            run_cli("jev", "test")
        self.assertNotIn("mail_that_matters.jev_engine", sys.modules)


class StaysInStepWithTheEngineTest(unittest.TestCase):
    """Texts only: importing the engine here would put it in `sys.modules` for the tests that watch for that.
    Skipped until the engine is part of the package."""

    @staticmethod
    def source_of(module: str) -> str:
        spec = importlib.util.find_spec(f"mail_that_matters.{module}")
        if spec is None or spec.origin is None:
            raise unittest.SkipTest(f"{module}.py is not in this checkout")
        return Path(spec.origin).read_text(encoding="utf-8")

    def test_the_excerpt_length_in_the_preview_is_the_payloads(self):
        source = self.source_of("jev_payload")
        self.assertIn(f"EXCERPT_CHARS = {commands_jev.EXCERPT_CHARS}\n", source)

    def test_the_hosts_and_the_key_prefix_are_the_engines(self):
        source = self.source_of("jev_engine")
        for host in jev_key.SERVICE_HOSTS.values():
            self.assertIn(f'"{host}"', source)
        self.assertIn(f'"{jev_key.OPENROUTER_PREFIX}"', source)


if __name__ == "__main__":
    unittest.main()
