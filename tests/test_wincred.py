import ctypes
import unittest
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import wincred

NOT_FOUND = 1168
ACCESS_DENIED = 5


class _Cred(ctypes.Structure):
    _fields_ = [("pad", ctypes.c_int)]


class WincredErrorsTest(unittest.TestCase):
    """The Windows API is faked, so these run on every OS."""

    def _fake(self, last_error):
        api = mock.Mock()
        for name in ("CredWriteW", "CredReadW", "CredDeleteW"):
            getattr(api, name).return_value = 0
        patches = [
            mock.patch.object(wincred, "_api", return_value=(api, _Cred, ctypes.POINTER(_Cred))),
            # create=True: ctypes has no get_last_error / WinError off Windows, and these tests run everywhere.
            mock.patch.object(wincred.ctypes, "get_last_error", create=True, return_value=last_error),
            mock.patch.object(
                wincred.ctypes, "WinError", create=True,
                side_effect=lambda code: OSError(f"windows error {code}"),
            ),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_not_found_means_nothing_stored(self):
        self._fake(NOT_FOUND)
        self.assertIsNone(wincred.read("t"))
        self.assertFalse(wincred.delete("t"))

    def test_other_failures_are_raised_as_oserror(self):
        self._fake(ACCESS_DENIED)
        for call in (
            lambda: wincred.read("t"),
            lambda: wincred.delete("t"),
            lambda: wincred.write("t", "u", "s3cret"),
        ):
            with self.assertRaises(OSError) as caught:
                call()
            self.assertIn(str(ACCESS_DENIED), str(caught.exception))
            self.assertNotIn("s3cret", str(caught.exception))
            self.assertNotIn("s3cret", repr(caught.exception))

    def test_a_failed_write_is_an_error_not_a_quiet_false(self):
        self._fake(NOT_FOUND)  # the code is irrelevant for a write: it must still raise
        with self.assertRaises(OSError):
            wincred.write("t", "u", "s3cret")

    def test_oversized_secret_is_refused_without_calling_windows(self):
        with mock.patch.object(wincred, "_api") as api:
            self.assertFalse(wincred.write("t", "u", "x" * 1281))
        api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
