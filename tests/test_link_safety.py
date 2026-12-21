"""Links inside the tool's own folders, and local paths in the list commands' errors (task 14, fix round 1)."""
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import config, erase, packs, paths, prefs, secrets_store, seen
from mail_that_matters.listfiles import ListFileError
from mail_that_matters.messages import t

from tests.fakes.clirun import CliHomeCase, make_dir_link, run_cli

PASSWORD = "app-pass-1234"


def files_under(root) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in Path(root).rglob("*") if p.is_file()}


class ListCommandsHidePathsTest(CliHomeCase):
    def assert_fixed(self, out: dict, code: str):
        self.assertEqual((out["ok"], out["error"]["code"], out["error"]["message"]), (False, code, t(code, "en")))
        text = json.dumps(out)
        for leak in (self.home, "Expecting", "config.json", "secret", "Traceback"):
            self.assertNotIn(leak, text)
        self.assertNotIn(os.sep + "tmp", text.lower())

    def test_a_broken_config_gives_the_fixed_sentence_on_packs(self):
        (paths.config_dir() / "config.json").write_text("{broken /secret/path", encoding="utf-8")
        for argv in (("packs", "list"), ("packs", "enable", "essenciais"), ("packs", "disable", "x")):
            code, out = run_cli(*argv)
            self.assertEqual(code, 1)
            self.assert_fixed(out, "config_error")

    def test_a_pack_that_cannot_be_loaded_gives_the_fixed_sentence(self):
        with mock.patch.object(packs, "load_all", side_effect=packs.PackError("C:/Users/x/secret.json", "rules", "is wrong")):
            code, out = run_cli("packs", "list")
        self.assertEqual(code, 1)
        self.assert_fixed(out, "invalid_pack")

    def test_no_packs_does_not_name_the_folder(self):
        with mock.patch.object(packs, "load_all", return_value={}):
            code, out = run_cli("packs", "test")
        self.assertEqual(code, 1)
        self.assert_fixed(out, "no_packs")

    def test_a_list_file_problem_gives_the_fixed_sentence(self):
        with mock.patch.object(prefs, "load_rules_with_warnings", side_effect=ListFileError("C:/Users/x/secret.txt")):
            code, out = run_cli("prefs", "list")
        self.assertEqual(code, 1)
        self.assert_fixed(out, "file_error")


class RemoveRefusesLinksTest(CliHomeCase):
    """`accounts remove --yes` checks every folder before it deletes anything, so a link means no deletion."""

    def set_up_everything(self):
        self.add_account("work", "me@gmail.com")
        self.save_password("work")
        self.remember("work")
        _, out = run_cli("accounts", "password-file", "work", "--no-open")
        self.assertTrue(Path(out["path"]).exists())

    def link_in_place_of(self, path: Path) -> Path:
        """Move the real folder (or file) to `moved` and leave a link at its old place; returns `moved`."""
        moved = Path(self.home) / ("moved-" + path.name)
        os.rename(path, moved)
        if moved.is_dir():
            make_dir_link(self, path, moved)
        else:
            try:
                os.symlink(moved, path)
            except (OSError, NotImplementedError):
                self.skipTest("this OS or account cannot create symbolic links")
        return moved

    def assert_refused_and_nothing_deleted(self, label: str, moved: Path):
        before = files_under(moved) if moved.is_dir() else {moved.name: moved.read_bytes()}
        code, preview = run_cli("accounts", "remove", "work")
        self.assertEqual((code, preview["warnings"]), (0, ["unsafe_path"]), label)
        code, out = run_cli("accounts", "remove", "work", "--yes")
        self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "unsafe_path"), label)
        self.assertEqual(out["error"]["message"], t("unsafe_path", "en"))
        self.assertNotIn(self.home, json.dumps(out))
        after = files_under(moved) if moved.is_dir() else {moved.name: moved.read_bytes()}
        self.assertEqual(after, before, label)  # not one file reached through the link was touched
        self.assertIn("work", config.load().accounts)
        self.assertEqual(secrets_store.get_password("work"), PASSWORD)
        self.assertEqual(seen.remembered("work"), 1)
        self.assertTrue((paths.state_dir() / "pending" / "work.txt").exists())

    def test_a_locks_folder_that_is_a_link_is_not_deleted_through(self):
        self.set_up_everything()
        locks = paths.state_dir() / "locks"
        locks.mkdir(exist_ok=True)  # a real run makes it on first use
        (locks / "elsewhere.lock").write_text("x", encoding="utf-8")
        moved = self.link_in_place_of(locks)
        (moved / "work.lock").write_text("outside lock", encoding="utf-8")
        self.assert_refused_and_nothing_deleted("locks", moved)
        self.assertTrue((moved / "work.lock").exists())

    def test_a_pending_folder_that_is_a_link_stops_remove_before_anything_goes(self):
        self.set_up_everything()
        moved = self.link_in_place_of(paths.state_dir() / "pending")
        self.assert_refused_and_nothing_deleted("pending", moved)

    def test_a_secrets_folder_that_is_a_link_stops_remove(self):
        self.set_up_everything()
        moved = self.link_in_place_of(paths.state_dir() / "secrets")
        self.assert_refused_and_nothing_deleted("secrets", moved)

    def test_a_seen_file_that_is_a_link_stops_remove(self):
        self.set_up_everything()
        moved = self.link_in_place_of(paths.state_dir() / "seen.json")
        self.assert_refused_and_nothing_deleted("seen", moved)

    def test_a_config_folder_that_is_a_link_stops_remove(self):
        self.set_up_everything()
        moved = self.link_in_place_of(paths.config_dir())
        self.assert_refused_and_nothing_deleted("config", moved)

    def test_remove_works_again_once_the_link_is_gone(self):
        self.set_up_everything()
        locks = paths.state_dir() / "locks"
        locks.mkdir(exist_ok=True)
        moved = self.link_in_place_of(locks)
        self.assertEqual(run_cli("accounts", "remove", "work", "--yes")[0], 1)
        erase.remove_file(locks)  # the link only
        os.rename(moved, locks)
        self.assertEqual(run_cli("accounts", "remove", "work", "--yes")[0], 0)


class SecretsFolderLinkTest(CliHomeCase):
    def linked_secrets(self) -> Path:
        outside = Path(self.home) / "outside"
        outside.mkdir()
        (outside / "work").write_text("precious", encoding="utf-8")
        state = paths.state_dir()
        make_dir_link(self, state / "secrets", outside)
        return outside

    def test_delete_password_does_not_follow_a_linked_secrets_folder(self):
        self.add_account("work", "me@gmail.com")
        outside = self.linked_secrets()
        self.assertFalse(secrets_store.delete_password("work"))
        self.assertEqual((outside / "work").read_text(encoding="utf-8"), "precious")

    def test_uninstall_leaves_what_a_linked_secrets_folder_points_to(self):
        self.add_account("work", "me@gmail.com")
        outside = self.linked_secrets()
        code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, out["left"]), (0, []))
        self.assertEqual((outside / "work").read_text(encoding="utf-8"), "precious")
        self.assertFalse(os.path.lexists(paths.state_dir() / "secrets") if paths.state_dir().exists() else False)

    def test_saving_a_password_does_not_write_through_a_linked_secrets_folder(self):
        self.add_account("work", "me@gmail.com")
        outside = self.linked_secrets()
        _, made = run_cli("accounts", "password-file", "work", "--no-open")
        Path(made["path"]).write_text(PASSWORD + "\n", encoding="utf-8")
        code, out = run_cli("accounts", "password-save", "work")
        self.assertEqual((code, out["error"]["code"]), (1, "file_error"))
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["work"])
        self.assertEqual((outside / "work").read_text(encoding="utf-8"), "precious")
        self.assertNotIn(PASSWORD, json.dumps(out))


if __name__ == "__main__":
    unittest.main()
