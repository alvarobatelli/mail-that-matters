"""A cross-process lock per account, so two runs never read the same mailbox at once."""
import errno
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from .names import is_usable_account_name, unusable_name_message
from .paths import state_dir

POLL_SECONDS = 0.2

# Only "somebody else holds it" means wait; any other failure is real and must surface.
_CONTENTION = {errno.EACCES, errno.EAGAIN, errno.EDEADLK}
_CONTENTION |= {getattr(errno, n) for n in ("EDEADLOCK", "EWOULDBLOCK") if hasattr(errno, n)}

if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in _CONTENTION:
                return False
            raise
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in _CONTENTION:
                return False
            raise
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class LockTimeout(Exception):
    """Another run kept the account locked for the whole waiting time."""


def _check_name(name: str) -> None:
    if not is_usable_account_name(name):
        raise ValueError(unusable_name_message(name))


@contextmanager
def account_lock(name: str, timeout_s: float = 120.0, lock_dir: Path | None = None):
    _check_name(name)
    folder = Path(lock_dir) if lock_dir is not None else state_dir() / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    fd = os.open(folder / f"{name}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + timeout_s
        while not _try_lock(fd):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LockTimeout(
                    f"Account '{name}' is in use by another run. "
                    f"Waited {timeout_s:g} seconds. Try again in a moment."
                )
            time.sleep(min(POLL_SECONDS, remaining))
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)
