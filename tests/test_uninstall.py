import json
import os
import unittest
from pathlib import Path
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import erase, jev_key, paths, removal, secrets_store
from mail_that_matters.messages import t

from tests.fakes.clirun import CliHomeCase, make_dir_link, run_cli
from tests.fakes.secret_store import FakeOsStore

PASSWORD = "app-pass-1234"
JEV_KEY = "tsk-live-4f9d2c8e71b0a3d5"


class UninstallTest(CliHomeCase):
    def set_up_everything(self):
        self.add_account("work", "me@gmail.com")
        self.add_account("home", "me@yahoo.com")
        self.save_password("work")
        self.remember("work")
        (paths.config_dir() / "preferences.txt").write_text("ignore subject:digest\n", encoding="utf-8")

    def test_uninstall_preview_lists_secrets(self):
        self.set_up_everything()
        code, out = run_cli("uninstall")
        self.assertEqual(code, 0)
        self.assertEqual((out["preview"], out["removed"]), (True, False))
        self.assertEqual(out["folders"], [str(paths.config_dir()), str(paths.state_dir())])
        self.assertEqual(out["accounts"], [{"name": "work", "has_password": True},
                                           {"name": "home", "has_password": False}])
        self.assertEqual(out["confirm"], "uninstall --yes")
        self.assertNotIn(PASSWORD, json.dumps(out))
        self.assertEqual(secrets_store.get_password("work"), PASSWORD)  # nothing was deleted
        self.assertTrue((paths.config_dir() / "config.json").exists())
        self.assertTrue((paths.state_dir() / "seen.json").exists())

    def test_uninstall_yes_deletes_everything_and_the_folders(self):
        self.set_up_everything()
        config_root, state_root = paths.config_dir(), paths.state_dir()
        code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, out["removed"], out["passwords_deleted"], out["left"]), (0, True, 1, []))
        self.assertFalse(config_root.exists())
        self.assertFalse(state_root.exists())
        self.assertEqual(list(Path(self.home).iterdir()), [])

    def test_uninstall_removes_jev_key_and_cache_dir(self):
        self.set_up_everything()
        run_cli("jev", "on", "--yes")
        jev_dir = paths.state_dir() / "jev"
        cache = jev_dir / "cache"
        cache.mkdir(parents=True)
        (cache / "answers.json").write_text("{}", encoding="utf-8")
        store = FakeOsStore()
        with store.active():  # the key sits in an OS store, outside every folder uninstall empties
            jev_key.save_key(JEV_KEY)
            secrets_store.set_password("work", PASSWORD)
            preview = run_cli("uninstall")[1]
            self.assertEqual(preview["jev_key"], True)
            self.assertEqual(len(store.items), 2)
            code, out = run_cli("uninstall", "--yes")
            self.assertEqual((code, out["removed"], out["jev_key_deleted"], out["left"]), (0, True, True, []))
            self.assertEqual(store.items, {})
        self.assertFalse(jev_dir.exists())
        self.assertEqual(list(Path(self.home).iterdir()), [])
        self.assertNotIn(JEV_KEY, json.dumps(out))

    def test_uninstall_removes_a_jev_key_kept_in_a_private_file_and_the_waiting_key_file(self):
        jev_key.save_key(JEV_KEY)
        jev_key.make_key_file()
        self.assertEqual(run_cli("uninstall")[1]["jev_key"], True)
        code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, out["jev_key_deleted"], out["left"]), (0, True, []))
        self.assertIsNone(jev_key.load_key())
        self.assertEqual(run_cli("uninstall")[1]["jev_key"], False)

    def test_uninstall_with_nothing_set_up_is_fine(self):
        code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, out["removed"], out["passwords_deleted"], out["jev_key_deleted"]), (0, True, 0, False))

    def test_the_passwords_go_even_when_the_os_store_holds_them(self):
        self.set_up_everything()
        deleted = []
        with mock.patch.object(secrets_store, "delete_password", side_effect=lambda n: deleted.append(n) or True):
            code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, sorted(deleted), out["passwords_deleted"]), (0, ["home", "work"], 2))

    def test_a_broken_config_still_uninstalls_and_says_the_passwords_could_not_be_listed(self):
        (paths.config_dir() / "config.json").write_text("{broken", encoding="utf-8")
        code, preview = run_cli("uninstall")
        self.assertEqual((code, preview["accounts"], preview["warnings"]), (0, [], ["config_unreadable"]))
        code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, out["removed"], out["warnings"]), (0, True, ["config_unreadable"]))

    def test_it_never_follows_a_link_out_of_its_folders(self):
        self.set_up_everything()
        outside = Path(self.home) / "elsewhere"
        outside.mkdir()
        (outside / "precious.txt").write_text("keep", encoding="utf-8")
        (outside / "sub").mkdir()
        (outside / "sub" / "deep.txt").write_text("keep", encoding="utf-8")
        try:
            os.symlink(outside, paths.state_dir() / "dir-link", target_is_directory=True)
            os.symlink(outside / "precious.txt", paths.config_dir() / "file-link")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available here")
        code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, out["left"]), (0, []))
        self.assertEqual((outside / "precious.txt").read_text(encoding="utf-8"), "keep")
        self.assertEqual((outside / "sub" / "deep.txt").read_text(encoding="utf-8"), "keep")

    @unittest.skipUnless(os.name == "nt", "junctions exist on Windows only")
    def test_it_never_follows_a_junction_out_of_its_folders(self):
        import subprocess
        self.set_up_everything()
        outside = Path(self.home) / "elsewhere"
        outside.mkdir()
        (outside / "precious.txt").write_text("keep", encoding="utf-8")
        junction = paths.state_dir() / "junction"
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)], capture_output=True)
        if made.returncode != 0:
            self.skipTest("a junction could not be made here")
        self.assertTrue(erase.is_link(junction))
        code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, out["left"]), (0, []))
        self.assertEqual((outside / "precious.txt").read_text(encoding="utf-8"), "keep")

    def test_a_top_level_folder_that_is_a_link_is_never_entered(self):
        outside = Path(self.home) / "elsewhere"
        outside.mkdir()
        (outside / "precious.txt").write_text("keep", encoding="utf-8")
        (outside / "sub").mkdir()
        (outside / "sub" / "deep.txt").write_text("keep", encoding="utf-8")
        make_dir_link(self, Path(self.home) / "state", outside)  # before anything asks `paths` for the folder
        self.add_account("work", "me@gmail.com")
        code, preview = run_cli("uninstall")
        self.assertEqual((code, preview["warnings"]), (0, ["unsafe_path"]))
        code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "uninstall_incomplete"))
        self.assertEqual((out["left"], out["warnings"]), (["state"], ["unsafe_path"]))
        self.assertEqual((outside / "precious.txt").read_text(encoding="utf-8"), "keep")
        self.assertEqual((outside / "sub" / "deep.txt").read_text(encoding="utf-8"), "keep")
        self.assertEqual(list(paths.config_dir().iterdir()), [])  # the folder that is a real one is emptied

    def test_what_cannot_be_deleted_is_named_by_a_relative_path_and_exit_is_1(self):
        self.set_up_everything()
        real = erase._unlink_file

        def refuse(path):
            if os.path.basename(path) == "preferences.txt":
                raise PermissionError("denied C:/Users/secret/preferences.txt")
            real(path)

        with mock.patch.object(erase, "_unlink_file", side_effect=refuse):
            code, out = run_cli("uninstall", "--yes")
        self.assertEqual((code, out["ok"], out["error"]["code"]), (1, False, "uninstall_incomplete"))
        self.assertEqual(out["error"]["message"], t("uninstall_incomplete", "en"))
        self.assertEqual(out["left"], ["config/preferences.txt"])
        self.assertNotIn("secret", json.dumps(out["error"]))

    def test_the_folders_come_once_when_config_and_state_are_the_same(self):
        with mock.patch.object(removal, "config_dir", return_value=paths.state_dir()):
            code, out = run_cli("uninstall")
        self.assertEqual((code, out["folders"]), (0, [str(paths.state_dir())]))


class EraseTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_remove_contents_empties_nested_folders_and_read_only_files(self):
        folder = self.root / "box"
        (folder / "a" / "b").mkdir(parents=True)
        (folder / "a" / "b" / "f.txt").write_text("x", encoding="utf-8")
        locked = folder / "ro.txt"
        locked.write_text("x", encoding="utf-8")
        os.chmod(locked, 0o444)
        self.assertEqual(erase.remove_contents(folder), [])
        self.assertEqual(list(folder.iterdir()), [])
        self.assertTrue(erase.remove_folder_if_empty(folder))
        self.assertFalse(folder.exists())

    def test_a_folder_with_something_left_is_kept(self):
        (self.root / "f").write_text("x", encoding="utf-8")
        self.assertFalse(erase.remove_folder_if_empty(self.root))

    def test_missing_roots_are_not_errors(self):
        self.assertEqual(erase.remove_contents(self.root / "nope"), [])
        self.assertTrue(erase.remove_file(self.root / "nope"))
        self.assertTrue(erase.wipe_and_remove(self.root / "nope"))

    def test_contained_resolves_links_and_dots(self):
        inside = self.root / "a"
        inside.mkdir()
        self.assertTrue(erase.contained(self.root, inside))
        self.assertFalse(erase.contained(self.root, self.root))
        self.assertFalse(erase.contained(inside, self.root / "a" / ".." / "b"))
        self.assertFalse(erase.contained(inside, self.root))

    def test_wipe_and_remove_overwrites_before_deleting_a_big_file(self):
        big = self.root / "big.bin"
        big.write_bytes(b"s" * (erase.ZERO_CHUNK * 2 + 5))
        seen = []
        real = erase.remove_file
        with mock.patch.object(erase, "remove_file", side_effect=lambda p: seen.append(Path(p).read_bytes()) or real(p)):
            self.assertTrue(erase.wipe_and_remove(big))
        self.assertEqual(seen, [bytes(erase.ZERO_CHUNK * 2 + 5)])
        self.assertFalse(big.exists())


if __name__ == "__main__":
    unittest.main()
