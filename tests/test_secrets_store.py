import contextlib
import io
import os
import secrets
import subprocess
import sys
import tempfile
import traceback
import unittest
from pathlib import Path
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import secrets_store as store
from mail_that_matters import wincred


def _done(returncode=0, stdout=b""):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr=b"")


class _StoreCase(unittest.TestCase):
    """Every test gets its own state folder and the file backend, unless it says otherwise."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patcher = mock.patch.dict(os.environ, {
            "MAIL_THAT_MATTERS_HOME": str(self.home),
            "MTM_SECRETS_BACKEND": "file",
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in [k for k in os.environ if k.startswith("MTM_SECRET_")]:
            del os.environ[key]

    def secrets_dir(self):
        return self.home / "state" / "secrets"


class FileBackendTest(_StoreCase):
    def test_set_get_delete_roundtrip(self):
        self.assertEqual(store.set_password("work", "p4ss word!"), "file")
        self.assertEqual(store.get_password("work"), "p4ss word!")
        self.assertTrue(store.delete_password("work"))
        self.assertIsNone(store.get_password("work"))
        self.assertFalse(store.delete_password("work"))

    def test_missing_password_is_none(self):
        self.assertIsNone(store.get_password("nobody"))

    def test_overwrite_keeps_only_the_new_password(self):
        store.set_password("work", "old")
        store.set_password("work", "new")
        self.assertEqual(store.get_password("work"), "new")
        self.assertEqual([p.name for p in self.secrets_dir().iterdir()], ["work"])

    def test_non_ascii_password_roundtrips(self):
        store.set_password("work", "señha-çãõ-密码")
        self.assertEqual(store.get_password("work"), "señha-çãõ-密码")

    @unittest.skipIf(sys.platform == "win32", "POSIX permission bits")
    def test_file_backend_is_private(self):
        store.set_password("work", "secret")
        self.assertEqual((self.secrets_dir() / "work").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.secrets_dir().stat().st_mode & 0o777, 0o700)

    def test_private_modes_are_requested_on_every_os(self):
        modes = []
        real_chmod = os.chmod

        def spy(path, mode, *args, **kwargs):
            modes.append((Path(path).parent.name, mode))
            return real_chmod(path, mode, *args, **kwargs)

        with mock.patch.object(store.os, "chmod", spy):
            store.set_password("work", "secret")
        self.assertIn(("state", 0o700), modes)  # the secrets folder itself
        self.assertIn(("secrets", 0o600), modes)  # the file, before it takes its final name

    def test_no_temp_file_is_left_behind(self):
        store.set_password("work", "secret")
        with mock.patch.object(store.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                store.set_password("other", "secret")
        self.assertEqual([p.name for p in self.secrets_dir().iterdir()], ["work"])


class EnvironmentOverrideTest(_StoreCase):
    def test_secret_env_name(self):
        self.assertEqual(store.secret_env_name("work"), "MTM_SECRET_WORK")
        self.assertEqual(store.secret_env_name("my.mail-2_x"), "MTM_SECRET_MY_MAIL_2_X")

    def test_env_secret_wins_over_store(self):
        store.set_password("my-mail", "stored")
        self.assertEqual(store.get_password("my-mail"), "stored")
        with mock.patch.dict(os.environ, {"MTM_SECRET_MY_MAIL": "env-pass"}):
            self.assertEqual(store.get_password("my-mail"), "env-pass")
        with mock.patch.dict(os.environ, {"MTM_SECRET_MY_MAIL": ""}):
            self.assertEqual(store.get_password("my-mail"), "stored")
        self.assertEqual(store.get_password("my-mail"), "stored")

    def test_env_secret_works_without_any_stored_password(self):
        with mock.patch.dict(os.environ, {"MTM_SECRET_CI": "from-ci"}):
            self.assertEqual(store.get_password("ci"), "from-ci")

    def test_delete_does_not_touch_the_environment(self):
        store.set_password("work", "stored")
        with mock.patch.dict(os.environ, {"MTM_SECRET_WORK": "env-pass"}):
            self.assertTrue(store.delete_password("work"))
            self.assertEqual(os.environ["MTM_SECRET_WORK"], "env-pass")
            self.assertEqual(store.get_password("work"), "env-pass")


class EnvNameClashTest(unittest.TestCase):
    def test_names_that_map_to_the_same_variable_clash(self):
        self.assertEqual(store.env_name_clash("a_b", ["x", "a.b"]), "a.b")
        self.assertEqual(store.env_name_clash("work", ["Work"]), "Work")
        self.assertEqual(store.env_name_clash("a-b", iter(["a.b"])), "a.b")

    def test_no_clash_gives_none(self):
        self.assertIsNone(store.env_name_clash("work", ["work2", "a.b"]))
        self.assertIsNone(store.env_name_clash("work", []))

    def test_a_name_never_clashes_with_itself(self):
        self.assertIsNone(store.env_name_clash("a.b", ["a.b"]))
        self.assertEqual(store.env_name_clash("a.b", ["a.b", "a_b"]), "a_b")


class InputValidationTest(_StoreCase):
    def test_bad_account_names_never_reach_a_path_or_a_program(self):
        bad = ["", "../x", "a/b", "a\\b", "a b", "CON", "x.", "..", "name;rm", "a\x00b", None]
        with mock.patch.object(store.subprocess, "run") as run:
            for name in bad:
                for action in (
                    lambda n: store.set_password(n, "secret"),
                    store.get_password,
                    store.delete_password,
                ):
                    with self.assertRaises(ValueError, msg=repr(name)):
                        action(name)
        run.assert_not_called()
        self.assertFalse(self.secrets_dir().exists())

    def test_unusable_password_is_refused_without_echoing_it(self):
        for bad in ("", "line\nbreak", "nul\x00byte", None):
            with self.assertRaises(ValueError) as caught:
                store.set_password("work", bad)
            if bad:
                self.assertNotIn(bad, str(caught.exception))
        self.assertIsNone(store.get_password("work"))

    def test_password_that_cannot_be_encoded_is_refused_without_echoing_it(self):
        bad = "ab\ud800cd"  # a lone surrogate: not valid text in any file or store
        with self.assertRaises(ValueError) as caught:
            store.set_password("work", bad)
        text = str(caught.exception)
        for part in ("ab", "cd", "ud800", "\ud800", "codec"):
            self.assertNotIn(part, text)
        self.assertIsNone(caught.exception.__cause__)
        self.assertIsNone(caught.exception.__context__)
        self.assertEqual(text, "The password must be one non-empty line of text.")
        self.assertFalse(self.secrets_dir().exists())

    def test_failing_to_delete_the_file_is_best_effort(self):
        store.set_password("work", "secret")
        for error in (PermissionError("denied"), OSError("busy")):
            with mock.patch.object(Path, "unlink", side_effect=error):
                self.assertFalse(store._delete_file("work"))
        self.assertTrue(store._delete_file("work"))
        self.assertFalse(store._delete_file("work"))

    def test_delete_password_survives_an_undeletable_file(self):
        store.set_password("work", "secret")
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("denied")):
            self.assertFalse(store.delete_password("work"))


class OsBackendTest(_StoreCase):
    """The real OS stores are exercised by faking subprocess; Windows has its own live test."""

    def setUp(self):
        super().setUp()
        del os.environ["MTM_SECRETS_BACKEND"]

    def _run_as(self, platform, fake):
        for patcher in (
            mock.patch.object(store, "_platform", lambda: platform),
            mock.patch.object(store.subprocess, "run", side_effect=fake),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_linux_password_goes_through_stdin_never_argv(self):
        calls = []

        def fake(argv, **kwargs):
            calls.append((argv, kwargs))
            return _done()

        self._run_as("linux", fake)
        self.assertEqual(store.set_password("work", "s3cret"), "secret-tool")
        argv, kwargs = calls[0]
        self.assertEqual(argv[:2], ["secret-tool", "store"])
        self.assertEqual(argv[-4:], ["service", "mail-that-matters", "account", "work"])
        self.assertEqual(kwargs["input"], b"s3cret")
        self.assertFalse(any("s3cret" in part for part in argv))
        self.assertFalse(self.secrets_dir().exists())

    def test_linux_lookup_and_clear(self):
        stored = {"pw": b"s3cret"}

        def fake(argv, **kwargs):
            if argv[1] == "lookup":
                return _done(0, stored["pw"]) if stored["pw"] else _done(1)
            if argv[1] == "clear":
                stored["pw"] = b""
            return _done()

        self._run_as("linux", fake)
        self.assertEqual(store.get_password("work"), "s3cret")
        self.assertTrue(store.delete_password("work"))
        self.assertIsNone(store.get_password("work"))
        self.assertFalse(store.delete_password("work"))

    def test_macos_commands(self):
        calls = []

        def fake(argv, **kwargs):
            calls.append(argv)
            return _done(0, b"s3cret\n") if argv[1] == "find-generic-password" else _done()

        self._run_as("darwin", fake)
        self.assertEqual(store.set_password("work", "s3cret"), "keychain")
        self.assertEqual(
            calls[0],
            ["security", "add-generic-password", "-U", "-s", "mail-that-matters",
             "-a", "work", "-w", "s3cret"],
        )
        self.assertEqual(store.get_password("work"), "s3cret")
        self.assertEqual(calls[1][:2], ["security", "find-generic-password"])
        self.assertEqual(calls[1][-1], "-w")
        self.assertTrue(store.delete_password("work"))
        self.assertEqual(calls[-1][:2], ["security", "delete-generic-password"])

    def test_missing_program_falls_back_to_the_private_file(self):
        self._run_as("linux", FileNotFoundError("secret-tool"))
        self.assertEqual(store.set_password("work", "s3cret"), "file")
        self.assertEqual(store.get_password("work"), "s3cret")
        self.assertTrue(store.delete_password("work"))
        self.assertIsNone(store.get_password("work"))

    def test_failing_store_falls_back_and_never_leaks_the_password(self):
        failure = subprocess.CalledProcessError(1, ["security", "-w", "s3cret"])
        self._run_as("darwin", failure)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(store.set_password("work", "s3cret"), "file")
            self.assertEqual(store.get_password("work"), "s3cret")
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))

    def test_a_failing_store_and_a_failing_file_raise_without_the_password(self):
        self._run_as("darwin", subprocess.CalledProcessError(1, ["security", "-w", "s3cret"]))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with mock.patch.object(store.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError) as caught:
                    store.set_password("work", "s3cret")
        shown = "".join(traceback.format_exception(caught.exception)) + repr(caught.exception)
        self.assertNotIn("s3cret", shown)
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
        self.assertEqual([p.name for p in self.secrets_dir().iterdir()], [])

    def test_undeletable_stale_file_does_not_break_a_store_write(self):
        self._run_as("linux", lambda argv, **kwargs: _done())
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("denied")):
            self.assertEqual(store.set_password("work", "s3cret"), "secret-tool")

    def test_timeout_counts_as_a_failed_store(self):
        self._run_as("linux", subprocess.TimeoutExpired(["secret-tool"], 1))
        self.assertEqual(store.set_password("work", "s3cret"), "file")

    def test_file_left_by_a_fallback_does_not_outlive_a_newer_store_entry(self):
        working = {"on": False}

        def fake(argv, **kwargs):
            if not working["on"]:
                raise FileNotFoundError("secret-tool")
            return _done()

        self._run_as("linux", fake)
        self.assertEqual(store.set_password("work", "older"), "file")
        self.assertTrue((self.secrets_dir() / "work").exists())
        working["on"] = True
        self.assertEqual(store.set_password("work", "newer"), "secret-tool")
        self.assertFalse((self.secrets_dir() / "work").exists())


class WincredFallbackTest(_StoreCase):
    """Credential Manager behaviour with the Windows calls faked, on every OS."""

    def setUp(self):
        super().setUp()
        del os.environ["MTM_SECRETS_BACKEND"]
        for patcher in (
            mock.patch.object(store, "_platform", lambda: "win32"),
            mock.patch.object(store.wincred, "read", return_value=None),
            mock.patch.object(store.wincred, "delete", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_oversized_password_falls_back_to_the_file(self):
        big = "x" * 1281  # 2562 bytes as UTF-16: over the 2560 byte limit
        self.assertGreater(len(big.encode("utf-16-le")), wincred.CRED_MAX_CREDENTIAL_BLOB_SIZE)
        with mock.patch.object(wincred, "_api") as api:
            self.assertEqual(store.set_password("work", big), "file")
        api.assert_not_called()
        self.assertEqual(store.get_password("work"), big)
        self.assertTrue((self.secrets_dir() / "work").exists())

    def test_a_store_that_errors_counts_as_no_store(self):
        failure = OSError("access denied")
        with mock.patch.object(store.wincred, "write", side_effect=failure):
            self.assertEqual(store.set_password("work", "s3cret"), "file")
        with mock.patch.object(store.wincred, "read", side_effect=failure):
            self.assertEqual(store.get_password("work"), "s3cret")
        with mock.patch.object(store.wincred, "delete", side_effect=failure):
            self.assertTrue(store.delete_password("work"))
            self.assertFalse(store.delete_password("work"))


@unittest.skipUnless(sys.platform == "win32", "Windows Credential Manager only")
class WincredTest(_StoreCase):
    def setUp(self):
        super().setUp()
        del os.environ["MTM_SECRETS_BACKEND"]
        self.account = "mtm-test-" + secrets.token_hex(6)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        from mail_that_matters import wincred

        wincred.delete(f"mail-that-matters:{self.account}")
        store.delete_password(self.account)

    def test_wincred_roundtrip(self):
        password = "pa55 wörd/密码"
        self.assertEqual(store.set_password(self.account, password), "wincred")
        self.assertEqual(store.get_password(self.account), password)
        self.assertFalse((self.secrets_dir() / self.account).exists())
        self.assertEqual(store.set_password(self.account, "second"), "wincred")
        self.assertEqual(store.get_password(self.account), "second")
        self.assertTrue(store.delete_password(self.account))
        self.assertIsNone(store.get_password(self.account))
        self.assertFalse(store.delete_password(self.account))


if __name__ == "__main__":
    unittest.main()
