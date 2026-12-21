import errno
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import SCRIPTS

from mail_that_matters.lock import LockTimeout, account_lock

HOLDER = (
    "import sys, time\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from pathlib import Path\n"
    "from mail_that_matters.lock import account_lock\n"
    "with account_lock('work', timeout_s=5, lock_dir=Path(sys.argv[2])):\n"
    "    print('locked', flush=True)\n"
    "    time.sleep(float(sys.argv[3]))\n"
)


class LockTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.lock_dir = Path(self._tmp.name)

    @staticmethod
    def _reap(proc):
        proc.kill()
        proc.wait()
        proc.stdout.close()
        proc.stderr.close()

    def _start_holder(self, seconds):
        proc = subprocess.Popen(
            [sys.executable, "-I", "-c", HOLDER, str(SCRIPTS), str(self.lock_dir), str(seconds)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self._reap, proc)
        line = proc.stdout.readline().strip()
        self.assertEqual(line, "locked", proc.stderr.read() if proc.poll() is not None else "")
        return proc

    def test_second_holder_times_out(self):
        self._start_holder(3)
        with self.assertRaises(LockTimeout) as ctx:
            with account_lock("work", timeout_s=0.5, lock_dir=self.lock_dir):
                self.fail("the lock must not be granted while a child holds it")
        message = str(ctx.exception)
        self.assertIn("work", message)
        self.assertIn("0.5", message)

    def test_other_accounts_do_not_block_each_other(self):
        self._start_holder(2)
        with account_lock("other", timeout_s=0.5, lock_dir=self.lock_dir):
            pass

    def test_waits_for_the_holder_to_finish(self):
        self._start_holder(1)
        with account_lock("work", timeout_s=10, lock_dir=self.lock_dir):
            pass

    def test_lock_released_after_with(self):
        with account_lock("work", timeout_s=0.5, lock_dir=self.lock_dir):
            pass
        with account_lock("work", timeout_s=0.5, lock_dir=self.lock_dir):
            pass

    def test_lock_released_after_exception(self):
        with self.assertRaises(RuntimeError):
            with account_lock("work", timeout_s=0.5, lock_dir=self.lock_dir):
                raise RuntimeError("boom")
        with account_lock("work", timeout_s=0.5, lock_dir=self.lock_dir):
            pass

    def test_same_process_cannot_take_it_twice(self):
        with account_lock("work", timeout_s=0.5, lock_dir=self.lock_dir):
            with self.assertRaises(LockTimeout):
                with account_lock("work", timeout_s=0.3, lock_dir=self.lock_dir):
                    pass

    def test_lock_file_name(self):
        with account_lock("work", timeout_s=0.5, lock_dir=self.lock_dir):
            self.assertTrue((self.lock_dir / "work.lock").exists())

    def test_name_cannot_escape_the_lock_dir(self):
        for bad in ("", "..", "a/b", "a\\b", "c:x"):
            with self.assertRaises(ValueError):
                with account_lock(bad, timeout_s=0.1, lock_dir=self.lock_dir):
                    pass


    def test_reserved_and_odd_names_are_rejected(self):
        for bad in ("CON", "nul", "Com1", "lpt9.log", "x.", "a b", "caf\u00e9"):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError) as ctx:
                    with account_lock(bad, timeout_s=0.1, lock_dir=self.lock_dir):
                        pass
                self.assertIn("is not a usable account name", str(ctx.exception))

    def test_an_unexpected_lock_error_is_raised_not_waited_on(self):
        target = "msvcrt.locking" if sys.platform == "win32" else "fcntl.flock"
        failure = OSError(errno.ENOLCK, "No locks available")
        started = time.monotonic()
        with mock.patch(target, side_effect=failure):
            with self.assertRaises(OSError) as ctx:
                with account_lock("work", timeout_s=30, lock_dir=self.lock_dir):
                    pass
        self.assertEqual(ctx.exception.errno, errno.ENOLCK)
        self.assertLess(time.monotonic() - started, 5)


if __name__ == "__main__":
    unittest.main()
