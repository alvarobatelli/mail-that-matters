import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import account_test, commands_accounts, config, erase, paths, secrets_store, seen
from mail_that_matters.lock import account_lock
from mail_that_matters.messages import t

from tests.fakes.clirun import CliHomeCase, run_cli
from tests.fakes.engines import FakeBackend

MTM = str(SCRIPTS / "mtm.py")
PASSWORD = "app-pass-1234"


def config_text() -> str:
    return (paths.config_dir() / "config.json").read_text(encoding="utf-8")


def tree_text(root) -> str:
    """Every byte under a folder, as text, so a test can prove a secret is nowhere in it."""
    parts = []
    for path in Path(root).rglob("*"):
        if path.is_file():
            parts.append(path.read_bytes().decode("utf-8", "replace"))
    return "\n".join(parts)


class AddTest(CliHomeCase):
    def test_add_gmail_guesses_host_and_saves_config(self):
        code, out = run_cli("accounts", "add", "work", "--email", "me@gmail.com")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["account"]["name"], out["account"]["imap_host"], out["account"]["has_password"]),
                         ("work", "imap.gmail.com", False))
        self.assertEqual(out["next"], "accounts password-file work")
        saved = config.load().accounts["work"]
        self.assertEqual((saved.email, saved.imap_host, saved.imap_port, saved.engine),
                         ("me@gmail.com", "imap.gmail.com", 993, "imap"))

    def test_add_outlook_is_advanced_setup(self):
        for address in ("me@outlook.com", "me@HOTMAIL.com", "me@live.com"):
            code, out = run_cli("accounts", "add", "work", "--email", address)
            self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "advanced_setup"))
            self.assertIn("OAuth", out["error"]["message"])
            self.assertIn("README", out["error"]["message"])
        self.assertEqual(config.load().accounts, {})

    def test_outlook_with_a_host_of_its_own_choice_is_accepted(self):
        out = self.add_account("work", "me@outlook.com", "--imap-host", "imap.example.com", "--imap-port", "143")
        self.assertEqual(out["imap_port"], 143)
        self.assertEqual(config.load().accounts["work"].imap_host, "imap.example.com")

    def test_an_unknown_provider_needs_a_host(self):
        code, out = run_cli("accounts", "add", "work", "--email", "me@example.com")
        self.assertEqual((code, out["error"]["code"]), (1, "imap_host_missing"))
        self.add_account("work", "me@example.com", "--imap-host", "imap.example.com")

    def test_bad_names_never_become_paths(self):
        for name in ("../evil", "a/b", "con", "x" * 65, "", "a b", "name."):
            code, out = run_cli("accounts", "add", name, "--email", "me@gmail.com")
            self.assertEqual((code, out["error"]["code"]), (1, "invalid_account_name"), name)
        self.assertEqual(config.load().accounts, {})

    def test_bad_emails_hosts_and_ports(self):
        for address in ("me", "@gmail.com", "me@localhost", "me@exa mple.com", "me@" + "a" * 64 + ".com",
                        "m" * 65 + "@gmail.com", "me@gmail.com" + "x" * 300, "me@exämple.com", "me@@gmail.com"):
            code, out = run_cli("accounts", "add", "w", "--email", address)
            self.assertEqual((code, out["error"]["code"]), (1, "invalid_email"), address)
        self.assertEqual(run_cli("accounts", "add", "w", "--email", "  me@gmail.com\n")[0], 0)  # blanks are trimmed
        for host in ("bad host", "-x.com", "a..com", "h" * 254, "exämple.com", "imap.example.com/x"):
            code, out = run_cli("accounts", "add", "w", "--email", "me@example.com", f"--imap-host={host}")
            self.assertEqual(out["error"]["code"], "invalid_host", host)
        for port in ("0", "65536", "-1", "abc", "9" * 40, "99999", "1.5", ""):
            code, out = run_cli("accounts", "add", "w", "--email", "me@gmail.com", f"--imap-port={port}")
            self.assertEqual((code, out["error"]["code"]), (2, "usage"), port)
            self.assertIn("65535", out["error"]["message"])

    def test_an_existing_name_is_not_overwritten(self):
        self.add_account("work", "me@gmail.com")
        code, out = run_cli("accounts", "add", "work", "--email", "other@gmail.com")
        self.assertEqual((code, out["error"]["code"]), (1, "account_exists"))
        self.assertEqual(config.load().accounts["work"].email, "me@gmail.com")

    def test_two_names_that_share_a_secret_variable_are_refused_with_a_fixed_sentence(self):
        self.add_account("my-work", "me@gmail.com")
        code, out = run_cli("accounts", "add", "my.work", "--email", "me2@gmail.com")
        self.assertEqual((code, out["error"]["code"]), (1, "config_error"))
        self.assertEqual(out["error"]["message"], t("config_error", "en"))


class ListTest(CliHomeCase):
    def test_list_has_no_password_but_says_whether_there_is_one(self):
        self.add_account("work", "me@gmail.com")
        self.add_account("home", "me@yahoo.com")
        self.save_password("work")
        code, out = run_cli("accounts", "list")
        self.assertEqual(code, 0)
        by_name = {item["name"]: item for item in out["accounts"]}
        self.assertEqual((by_name["work"]["has_password"], by_name["home"]["has_password"]), (True, False))
        self.assertEqual((by_name["work"]["engine"], by_name["home"]["imap_host"]), ("imap", "imap.mail.yahoo.com"))
        self.assertNotIn(PASSWORD, json.dumps(out))

    def test_list_with_nothing_set_up_is_empty(self):
        self.assertEqual(run_cli("accounts", "list"), (0, {"schema": 1, "ok": True, "accounts": []}))


class PasswordFileTest(CliHomeCase):
    def test_password_file_then_save_deletes_file(self):
        self.add_account()
        code, out = run_cli("accounts", "password-file", "work", "--no-open")
        self.assertEqual((code, out["opened"]), (0, False))
        path = Path(out["path"])
        self.assertEqual((path.parent, path.name), (paths.state_dir() / "pending", "work.txt"))
        self.assertEqual(path.read_bytes(), b"")
        self.assertIn("accounts password-save work", out["message"])
        path.write_text(PASSWORD + "\n", encoding="utf-8")
        code, saved = run_cli("accounts", "password-save", "work")
        self.assertEqual((code, saved["saved"], saved["stored_in"]), (0, True, "file"))
        self.assertEqual(saved["warning"], "plain_file")
        self.assertTrue(saved["password_file_removed"])
        self.assertFalse(path.exists())
        self.assertEqual(secrets_store.get_password("work"), PASSWORD)
        self.assertNotIn(PASSWORD, json.dumps([out, saved]))

    @unittest.skipIf(sys.platform == "win32", "file modes are not enforced on Windows")
    def test_the_file_and_its_folder_are_private(self):
        self.add_account()
        _, out = run_cli("accounts", "password-file", "work", "--no-open")
        self.assertEqual(stat.S_IMODE(os.stat(out["path"]).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(Path(out["path"]).parent).st_mode), 0o700)

    def test_the_file_is_overwritten_with_zeros_before_it_is_deleted(self):
        self.add_account()
        _, out = run_cli("accounts", "password-file", "work", "--no-open")
        Path(out["path"]).write_bytes(PASSWORD.encode() + b"\n")
        seen_before_delete = []

        def spy(path):
            seen_before_delete.append(Path(path).read_bytes())
            return True

        with mock.patch.object(erase, "remove_file", side_effect=spy):
            code, _ = run_cli("accounts", "password-save", "work")
        self.assertEqual(code, 0)
        self.assertEqual(seen_before_delete, [bytes(len(PASSWORD) + 1)])

    def test_password_never_in_config_json(self):
        self.add_account()
        outputs = [self.save_password("work", PASSWORD), run_cli("accounts", "list")[1], run_cli("doctor")[1]]
        self.assertNotIn(PASSWORD, config_text())
        self.assertNotIn(PASSWORD, json.dumps(outputs))
        pending_dir = paths.state_dir() / "pending"
        self.assertEqual(list(pending_dir.iterdir()), [])
        holders = [p.name for p in Path(self.home).rglob("*") if p.is_file() and PASSWORD in p.read_text("utf-8", "replace")]
        self.assertEqual(holders, ["work"])  # only the private store file of the account

    def test_first_line_only_stripped_and_a_byte_order_mark_is_ignored(self):
        self.add_account()
        for raw, expected in ((b"\xef\xbb\xbf  abc def  \r\nsecond line\r\n", "abc def"), (b"one", "one"),
                              (b"  x y\n\n\n", "x y")):
            _, out = run_cli("accounts", "password-file", "work", "--no-open")
            Path(out["path"]).write_bytes(raw)
            self.assertEqual(run_cli("accounts", "password-save", "work")[0], 0)
            self.assertEqual(secrets_store.get_password("work"), expected)

    def test_an_empty_file_is_empty_password_and_stays_for_another_try(self):
        self.add_account()
        _, out = run_cli("accounts", "password-file", "work", "--no-open")
        for body in (b"", b"   \r\n", b"\n" + PASSWORD.encode()):  # the first line is what counts
            Path(out["path"]).write_bytes(body)
            code, failed = run_cli("accounts", "password-save", "work")
            self.assertEqual((code, failed["error"]["code"]), (1, "empty_password"), body)
            self.assertTrue(Path(out["path"]).exists())
        self.assertIsNone(secrets_store.get_password("work"))

    def test_a_bad_file_is_refused_and_the_password_never_quoted(self):
        self.add_account()
        _, out = run_cli("accounts", "password-file", "work", "--no-open")
        for body in (b"\xff\xfe\x00bad", b"x" * 5000, b"a\x00b\n"):
            Path(out["path"]).write_bytes(body)
            code, failed = run_cli("accounts", "password-save", "work")
            self.assertEqual((code, failed["error"]["code"]), (1, "invalid_password"), body[:5])
            self.assertNotIn("xxxx", json.dumps(failed))
            self.assertTrue(Path(out["path"]).exists())

    def test_save_without_a_file_or_for_an_unknown_account(self):
        self.add_account()
        self.assertEqual(run_cli("accounts", "password-save", "work")[1]["error"]["code"], "no_pending_file")
        self.assertEqual(run_cli("accounts", "password-save", "nobody")[1]["error"]["code"], "unknown_account")
        self.assertEqual(run_cli("accounts", "password-file", "nobody", "--no-open")[1]["error"]["code"],
                         "unknown_account")
        for name in ("../x", "a/b", "con"):
            self.assertEqual(run_cli("accounts", "password-file", name, "--no-open")[1]["error"]["code"],
                             "invalid_account_name")
            self.assertEqual(run_cli("accounts", "password-save", name)[1]["error"]["code"], "invalid_account_name")
        self.assertFalse((paths.state_dir() / "pending").exists() and list((paths.state_dir() / "pending").iterdir()))

    def test_asking_again_wipes_what_an_earlier_file_held(self):
        self.add_account()
        _, out = run_cli("accounts", "password-file", "work", "--no-open")
        Path(out["path"]).write_text("left-over-secret", encoding="utf-8")
        _, again = run_cli("accounts", "password-file", "work", "--no-open")
        self.assertEqual(Path(again["path"]).read_bytes(), b"")

    def test_a_pending_folder_that_is_a_link_is_refused(self):
        self.add_account()
        outside = Path(self.home) / "elsewhere"
        outside.mkdir()
        link = paths.state_dir() / "pending"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available here")
        code, out = run_cli("accounts", "password-file", "work", "--no-open")
        self.assertEqual((code, out["error"]["code"]), (1, "unsafe_path"))
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_password_file_that_is_a_link_is_refused(self):
        self.add_account()
        outside = Path(self.home) / "other.txt"
        outside.write_text("keep me", encoding="utf-8")
        folder = paths.state_dir() / "pending"
        folder.mkdir()
        try:
            os.symlink(outside, folder / "work.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available here")
        self.assertEqual(run_cli("accounts", "password-save", "work")[1]["error"]["code"], "unsafe_path")
        self.assertEqual(run_cli("accounts", "password-file", "work", "--no-open")[1]["error"]["code"], "unsafe_path")
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep me")


class OpenInEditorTest(CliHomeCase):
    def test_each_system_opens_its_own_editor(self):
        for platform, expected in (("darwin", ["open", "-t"]), ("linux", ["xdg-open"])):
            with mock.patch.object(sys, "platform", platform), \
                    mock.patch.object(commands_accounts.subprocess, "Popen") as popen:
                self.assertTrue(commands_accounts._open_in_editor("/x/work.txt"))
            self.assertEqual(popen.call_args.args[0], [*expected, "/x/work.txt"])
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(os, "startfile", create=True) as start:
            self.assertTrue(commands_accounts._open_in_editor("C:/x/work.txt"))
        start.assert_called_once_with("C:/x/work.txt")

    def test_no_editor_means_not_opened_not_an_error(self):
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(commands_accounts.subprocess, "Popen", side_effect=FileNotFoundError):
            self.assertFalse(commands_accounts._open_in_editor("/x/work.txt"))

    def test_the_command_opens_the_file_unless_told_not_to(self):
        self.add_account()
        with mock.patch.object(commands_accounts, "_open_in_editor", return_value=True) as opener:
            _, out = run_cli("accounts", "password-file", "work")
        self.assertEqual((out["opened"], opener.call_args.args[0]), (True, Path(out["path"])))
        with mock.patch.object(commands_accounts, "_open_in_editor") as opener:
            run_cli("accounts", "password-file", "work", "--no-open")
        opener.assert_not_called()


class RemoveTest(CliHomeCase):
    def set_up_everything(self):
        self.add_account("work", "me@gmail.com")
        self.add_account("home", "me@yahoo.com")
        self.save_password("work")
        self.save_password("home", "other-pass-9")
        self.remember("work", "INBOX")
        self.remember("work", "[Gmail]/Sent")
        self.remember("home", "INBOX")
        _, out = run_cli("accounts", "password-file", "work", "--no-open")
        return Path(out["path"])

    def test_remove_preview_then_yes(self):
        pending_file = self.set_up_everything()
        code, preview = run_cli("accounts", "remove", "work")
        self.assertEqual(code, 0)
        self.assertEqual((preview["preview"], preview["removed"], preview["account"], preview["password"],
                          preview["memory_folders"], preview["password_file"]), (True, False, "work", True, 2, True))
        self.assertEqual(preview["confirm"], "accounts remove work --yes")
        self.assertIn("work", config.load().accounts)  # nothing went
        self.assertEqual(secrets_store.get_password("work"), PASSWORD)
        self.assertEqual(seen.remembered("work"), 2)
        self.assertTrue(pending_file.exists())
        code, done = run_cli("accounts", "remove", "work", "--yes")
        self.assertEqual((code, done["removed"], done["password_deleted"], done["memory_folders"]), (0, True, True, 2))
        self.assertEqual(list(config.load().accounts), ["home"])
        self.assertIsNone(secrets_store.get_password("work"))
        self.assertEqual((seen.remembered("work"), seen.remembered("home")), (0, 1))
        self.assertFalse(pending_file.exists())
        self.assertFalse((paths.state_dir() / "locks" / "work.lock").exists())
        self.assertEqual(secrets_store.get_password("home"), "other-pass-9")
        self.assertNotIn(PASSWORD, tree_text(self.home))

    def test_remove_unknown_or_badly_named(self):
        self.assertEqual(run_cli("accounts", "remove", "nobody", "--yes")[1]["error"]["code"], "unknown_account")
        self.assertEqual(run_cli("accounts", "remove", "../x", "--yes")[1]["error"]["code"], "invalid_account_name")

    def test_remove_waits_for_a_run_that_uses_the_account(self):
        self.set_up_everything()
        with mock.patch("mail_that_matters.removal.LOCK_WAIT_SECONDS", 0.2), account_lock("work"):
            code, out = run_cli("accounts", "remove", "work", "--yes")
        self.assertEqual((code, out["error"]["code"]), (1, "account_busy"))
        self.assertIn("work", config.load().accounts)
        self.assertEqual(secrets_store.get_password("work"), PASSWORD)

    def test_a_failing_step_leaves_the_account_so_the_command_can_be_repeated(self):
        self.set_up_everything()
        with mock.patch.object(seen, "forget", side_effect=seen.SeenError("busy /secret/path")):
            code, out = run_cli("accounts", "remove", "work", "--yes")
        self.assertEqual((code, out["error"]["code"]), (1, "account_busy"))
        self.assertNotIn("secret", json.dumps(out))
        self.assertEqual(run_cli("accounts", "remove", "work", "--yes")[0], 0)

    def test_remove_never_follows_a_link_out_of_the_state_folder(self):
        self.add_account("work", "me@gmail.com")
        outside = Path(self.home) / "outside"
        outside.mkdir()
        precious = outside / "work.txt"
        precious.write_text("precious", encoding="utf-8")
        folder = paths.state_dir() / "pending"
        folder.mkdir()
        try:
            os.symlink(precious, folder / "work.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available here")
        code, out = run_cli("accounts", "remove", "work", "--yes")
        self.assertEqual(code, 0, out)
        self.assertEqual(precious.read_text(encoding="utf-8"), "precious")
        self.assertFalse(os.path.lexists(folder / "work.txt"))


class SeenForgetTest(CliHomeCase):
    def test_forget_keeps_other_accounts_and_a_similar_prefix(self):
        for account in ("work", "work2", "home"):
            self.remember(account)
        self.remember("work", "Archive")
        self.assertEqual(seen.forget("work"), 2)
        self.assertEqual([seen.remembered(a) for a in ("work", "work2", "home")], [0, 1, 1])
        self.assertEqual(seen.forget("work"), 0)

    def test_forget_with_no_file_creates_none(self):
        self.assertEqual(seen.forget("work"), 0)
        self.assertFalse((paths.state_dir() / "seen.json").exists())

    def test_forget_leaves_an_unreadable_file_alone_and_never_raises_for_remembered(self):
        (paths.state_dir() / "seen.json").write_bytes(b"{not json")
        self.assertEqual((seen.forget("work"), seen.remembered("work")), (0, 0))
        self.assertEqual((paths.state_dir() / "seen.json").read_bytes(), b"{not json")

    def test_forget_refuses_a_name_that_is_not_an_account_name(self):
        with self.assertRaises(ValueError):
            seen.forget("../x")


class TestCommandTest(CliHomeCase):
    def fake_engine(self, **kwargs):
        backend = FakeBackend({"INBOX": {}}, **kwargs)
        self.asked = []
        real = account_test.test_account

        def run(acct, language=None):
            self.asked.append(acct.name)
            return real(acct, lambda _acct: backend, language=language)

        return mock.patch.object(commands_accounts, "test_account", side_effect=run)

    def test_all_accounts_and_one_account(self):
        self.add_account("work", "me@gmail.com")
        self.add_account("home", "me@yahoo.com")
        with self.fake_engine():
            code, out = run_cli("accounts", "test")
            self.assertEqual((code, [r["account"] for r in out["results"]], self.asked), (0, ["work", "home"],
                                                                                          ["work", "home"]))
            self.asked.clear()
            code, out = run_cli("accounts", "test", "home")
        self.assertEqual((code, self.asked, out["results"][0]["ok"]), (0, ["home"], True))

    def test_a_failure_is_one_plain_answer_with_exit_1(self):
        self.add_account("work", "me@gmail.com")
        with self.fake_engine(fail="enter", fail_code="web_login_required"):
            code, out = run_cli("accounts", "test", "work")
        self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "test_failed"))
        result = out["results"][0]
        self.assertEqual((result["code"], result["message"]), ("web_login_required", t("web_login_required", "en")))
        self.assertIn("accounts test work", result["fix"])
        self.assertNotIn("hunter2", json.dumps(out))

    def test_no_password_stored_is_explained_without_touching_the_network(self):
        self.add_account("work", "me@gmail.com")
        code, out = run_cli("accounts", "test", "work")
        self.assertEqual((code, out["results"][0]["code"]), (1, "auth_failed"))
        self.assertIn("accounts password-file work", out["results"][0]["fix"])

    def test_the_answer_follows_the_language(self):
        self.add_account("work", "me@gmail.com")
        with mock.patch.dict(os.environ, {"MTM_LANG": "pt"}), self.fake_engine():
            _, out = run_cli("accounts", "test", "work")
        self.assertEqual(out["results"][0]["message"], t("test_ok", "pt"))

    def test_nothing_set_up_or_an_unknown_account(self):
        self.assertEqual(run_cli("accounts", "test")[1]["error"]["code"], "no_accounts")
        self.add_account("work", "me@gmail.com")
        self.assertEqual(run_cli("accounts", "test", "nobody")[1]["error"]["code"], "unknown_account")


class DoctorTest(CliHomeCase):
    def test_doctor_reports_python_and_accounts(self):
        self.add_account("work", "me@gmail.com")
        self.save_password("work")
        code, out = run_cli("doctor")
        self.assertEqual(code, 0)
        self.assertEqual(out["python"], ".".join(str(p) for p in sys.version_info[:3]))
        self.assertEqual((out["python_ok"], out["accounts"]),
                         (True, [{"name": "work", "engine": "imap", "has_password": True}]))
        self.assertNotIn(PASSWORD, json.dumps(out))
        self.assertNotIn("message", out)

    def test_doctor_flags_python_below_3_10(self):
        with mock.patch.object(sys, "version_info", (3, 9)):
            code, out = run_cli("doctor")
        self.assertEqual((code, out["python"], out["python_ok"]), (0, "3.9", False))
        self.assertIn("python.org", out["message"])
        self.assertIn("winget install Python.Python.3.12", out["message"])

    def test_doctor_still_answers_when_the_config_is_broken(self):
        (paths.config_dir() / "config.json").write_text("{broken /secret/path", encoding="utf-8")
        code, out = run_cli("doctor")
        self.assertEqual((code, out["ok"], out["accounts"]), (0, True, []))
        self.assertEqual(out["warnings"][0]["code"], "config_error")
        self.assertNotIn("secret", json.dumps(out))

    def test_doctor_runs_as_a_program(self):
        env = {**os.environ, paths.HOME_ENV: self.home}
        proc = subprocess.run([sys.executable, "-I", MTM, "doctor"], capture_output=True, text=True,
                              encoding="utf-8", env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(proc.stdout.strip().splitlines()), 1)
        self.assertTrue(json.loads(proc.stdout)["python_ok"])


class SentencesTest(CliHomeCase):
    def test_triage_reports_a_broken_config_without_the_exception_text(self):
        with mock.patch.object(config, "load", side_effect=config.ConfigError("could not read /home/me/secret.json")):
            code, out = run_cli("triage")
        self.assertEqual((code, out["error"]["code"], out["error"]["message"]), (1, "config_error",
                                                                                 t("config_error", "en")))

    def test_the_sentences_follow_the_config_language(self):
        self.add_account("work", "me@gmail.com")
        cfg = config.load()
        cfg.language = "pt"
        config.save(cfg)
        with mock.patch.dict(os.environ, {"MTM_LANG": "en"}):
            code, out = run_cli("accounts", "add", "work", "--email", "me@gmail.com")
        self.assertEqual(out["error"]["message"], t("account_exists", "pt"))


if __name__ == "__main__":
    unittest.main()
