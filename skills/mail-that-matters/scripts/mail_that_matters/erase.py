"""Deleting inside this tool's own folders, never following a link out of them.

A symbolic link or a Windows junction found inside a folder is removed as the link it is: what it points to is
never listed, opened or deleted. Nothing here raises for a file that cannot be removed; the name of what is left
comes back instead, as a path relative to the folder, never an absolute one.
"""
import os
import stat
from pathlib import Path

REPARSE_POINT = 0x400  # Windows: a junction, a symlink or a cloud placeholder
ZERO_CHUNK = 64 * 1024


def is_link(path) -> bool:
    """A symbolic link or, on Windows, any reparse point (a junction). False when the path does not exist."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & REPARSE_POINT)


def contained(root, path) -> bool:
    """True when `path`, once every link in it is resolved, lies strictly inside `root` (also resolved)."""
    inner, outer = os.path.realpath(path), os.path.realpath(root)
    try:
        return inner != outer and os.path.commonpath([inner, outer]) == outer
    except ValueError:  # another drive
        return False


def _unlink_link(path) -> None:
    try:
        os.unlink(path)
    except OSError:  # a directory link on Windows is removed like an empty directory
        os.rmdir(path)


def _unlink_file(path) -> None:
    try:
        os.unlink(path)
    except PermissionError:  # read-only on Windows
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        os.unlink(path)


def _remove(path: str, label: str, left: list[str]) -> None:
    try:
        if is_link(path):
            _unlink_link(path)
        elif os.path.isdir(path):
            with os.scandir(path) as entries:
                names = [entry.name for entry in entries]
            for name in names:
                _remove(os.path.join(path, name), f"{label}/{name}", left)
            os.rmdir(path)
        else:
            _unlink_file(path)
    except (OSError, RecursionError):
        left.append(label)


def remove_contents(root) -> list[str]:
    """Delete everything inside the folder `root` (the folder stays). Returns what could not be deleted."""
    left: list[str] = []
    try:
        with os.scandir(root) as entries:
            names = [entry.name for entry in entries]
    except OSError:
        return []
    for name in names:
        _remove(os.path.join(root, name), name, left)
    return left


def remove_folder_if_empty(root) -> bool:
    """Remove the folder itself when nothing is left in it; a link is never followed, and never removed."""
    if is_link(root):
        return False
    try:
        os.rmdir(root)
    except OSError:
        return False
    return True


def remove_file(path) -> bool:
    """Delete one file, or one link (never what it points to). True when it is gone."""
    left: list[str] = []
    if os.path.lexists(path):
        _remove(str(path), "file", left)
    return not left


def wipe_and_remove(path) -> bool:
    """Overwrite a file with zeros of the same length, then delete it. True when it is gone."""
    path = Path(path)
    try:
        if os.path.lexists(path) and not is_link(path) and os.path.isfile(path):
            left = os.path.getsize(path)
            with open(path, "r+b") as handle:
                while left > 0:
                    handle.write(bytes(min(left, ZERO_CHUNK)))
                    left -= ZERO_CHUNK
                handle.flush()
                os.fsync(handle.fileno())
    except OSError:
        pass  # still removed below; a file that cannot be overwritten is reported only if it cannot be removed
    return remove_file(path)
