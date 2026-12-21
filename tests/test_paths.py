import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import paths


def _env(tmp, **extra):
    """A clean environment: only the variables the test names, plus a fake home."""
    base = {"HOME": tmp, "USERPROFILE": tmp}
    base.update(extra)
    return mock.patch.dict(os.environ, base, clear=True)


class PathsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def test_env_override_wins(self):
        with _env(self.tmp, **{paths.HOME_ENV: self.tmp}):
            self.assertEqual(paths.config_dir(), Path(self.tmp) / "config")
            self.assertEqual(paths.state_dir(), Path(self.tmp) / "state")
            self.assertTrue((Path(self.tmp) / "config").is_dir())
            self.assertTrue((Path(self.tmp) / "state").is_dir())

    def test_windows_layout(self):
        roaming = str(Path(self.tmp) / "roaming")
        local = str(Path(self.tmp) / "local")
        with _env(self.tmp, APPDATA=roaming, LOCALAPPDATA=local), mock.patch(
            "sys.platform", "win32"
        ):
            self.assertEqual(paths.config_dir(), Path(roaming) / "mail-that-matters")
            self.assertEqual(paths.state_dir(), Path(local) / "mail-that-matters")

    def test_linux_xdg_layout(self):
        cfg = str(Path(self.tmp) / "xdg-config")
        state = str(Path(self.tmp) / "xdg-state")
        with _env(self.tmp, XDG_CONFIG_HOME=cfg, XDG_STATE_HOME=state), mock.patch(
            "sys.platform", "linux"
        ):
            self.assertEqual(paths.config_dir(), Path(cfg) / "mail-that-matters")
            self.assertEqual(paths.state_dir(), Path(state) / "mail-that-matters")

    def test_linux_defaults_without_xdg(self):
        with _env(self.tmp), mock.patch("sys.platform", "linux"):
            self.assertEqual(
                paths.config_dir(), Path(self.tmp) / ".config" / "mail-that-matters"
            )
            self.assertEqual(
                paths.state_dir(),
                Path(self.tmp) / ".local" / "state" / "mail-that-matters",
            )

    def test_macos_layout(self):
        expected = Path(self.tmp) / "Library" / "Application Support" / "mail-that-matters"
        with _env(self.tmp), mock.patch("sys.platform", "darwin"):
            self.assertEqual(paths.config_dir(), expected)
            self.assertEqual(paths.state_dir(), expected)
            self.assertTrue(expected.is_dir())


if __name__ == "__main__":
    unittest.main()
