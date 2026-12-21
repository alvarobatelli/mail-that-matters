"""Small text files the user and other programs edit: read them tolerantly, append, or rewrite safely.

Reading accepts a byte order mark, CRLF and bad bytes (they never raise). Appending never rewrites the file.
Rewriting runs under a lock and replaces the file in one step, and starts over when somebody changed the file
while it was being prepared.
"""
import os
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .lock import LockTimeout, account_lock

LOCK_WAIT_SECONDS = 10.0
REWRITE_TRIES = 3


class ListFileError(Exception):
    """A problem with a list file, in plain words."""


@contextmanager
def locked(name: str):
    """Hold the lock called `name` (shared by every run on this machine) while editing a list file."""
    with ExitStack() as stack:
        try:
            stack.enter_context(account_lock(name, timeout_s=LOCK_WAIT_SECONDS))
        except LockTimeout:
            raise ListFileError(
                f"The '{name}' list is in use by another run. Try again in a moment.") from None
        yield


def read_lines(path: Path, max_bytes: int, strict: bool = False) -> list[str]:
    """Lines of the file without line endings or byte order mark; [] when it does not exist.

    Past `max_bytes` the rest is ignored (the cut falls on a line end), or ListFileError when `strict`.
    """
    try:
        with open(path, "rb") as handle:
            data = handle.read(max_bytes + 1)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise ListFileError(f"Could not read {path}: {exc}") from None
    if len(data) > max_bytes:
        if strict:
            raise ListFileError(f"{path.name} is bigger than {max_bytes} bytes; edit it by hand.")
        data = data[:max_bytes]
        data = data[:data.rfind(b"\n") + 1] if b"\n" in data else b""
    text = data.decode("utf-8-sig", errors="replace")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def append_line(path: Path, line: str) -> None:
    """Add one line at the end, first ending the last line when the file does not end with a newline."""
    try:
        with open(path, "ab+") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() > 0:
                handle.seek(-1, os.SEEK_END)
                if handle.read(1) != b"\n":
                    handle.write(b"\n")
            handle.write(line.encode("utf-8") + b"\n")
    except OSError as exc:
        raise ListFileError(f"Could not write {path}: {exc}") from None


def _stamp(path: Path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_size, info.st_mtime_ns


def _replace(path: Path, lines: list[str]) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.stem + "-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("".join(line + "\n" for line in lines))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def rewrite_with(path: Path, transform, max_bytes: int) -> bool:
    """Replace the file by `transform(lines)`; False (nothing written) when it returns None.

    Callers hold the lock for the file. Other programs may still append meanwhile, so the file is read again
    and the change redone when it moved between reading and replacing.
    """
    for _ in range(REWRITE_TRIES):
        before = _stamp(path)
        new_lines = transform(read_lines(path, max_bytes, strict=True))
        if new_lines is None:
            return False
        if _stamp(path) == before:
            try:
                _replace(path, new_lines)
            except OSError as exc:
                raise ListFileError(f"Could not write {path}: {exc}") from None
            return True
    raise ListFileError(f"{path.name} kept changing while it was being edited. Try again.")
