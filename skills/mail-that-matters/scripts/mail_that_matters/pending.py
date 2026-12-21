"""The password file: where a person pastes an app password so it never passes through the chat.

`create` makes an empty private file `state_dir()/pending/<account>.txt`. `take` reads its first line. The caller
stores the password, then `discard` overwrites the file with zeros and deletes it. Nothing here prints a password.

A `namespace` moves the file into the folder `state_dir()/<namespace>` (the Jev key does this), so a name that is
also a valid account name can never reach it.
"""
import os
from pathlib import Path

from . import erase
from .names import is_usable_account_name
from .paths import state_dir

MAX_PASSWORD_BYTES = 4096  # an app password is a few dozen characters; more than this is not a password
_NO_FOLLOW = getattr(os, "O_NOFOLLOW", 0)


class PendingError(Exception):
    """A problem with the password file, reported by its `code` (a key of `messages.MESSAGES`)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _folder(namespace: str | None = None) -> Path:
    return state_dir() / ("pending" if namespace is None else namespace)


def path_for(account: str, namespace: str | None = None) -> Path:
    """Where the password file of an account is. The name is checked before it becomes part of a path."""
    if not is_usable_account_name(account):
        raise PendingError("invalid_account_name")
    return _folder(namespace) / f"{account}.txt"


def _checked_folder(namespace: str | None = None) -> Path:
    folder = _folder(namespace)
    if erase.is_link(folder):
        raise PendingError("unsafe_path")
    folder.mkdir(mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    if not erase.contained(state_dir(), folder):
        raise PendingError("unsafe_path")
    return folder


def _checked_file(path: Path) -> None:
    """A file that is there must be a plain file of ours, not a link to somewhere else."""
    if os.path.lexists(path) and (erase.is_link(path) or not os.path.isfile(path)):
        raise PendingError("unsafe_path")


def create(account: str, namespace: str | None = None) -> Path:
    """An empty file, readable by its owner only. An older one (maybe still holding a password) is wiped first."""
    path = path_for(account, namespace)
    _checked_folder(namespace)
    _checked_file(path)
    if os.path.lexists(path) and not erase.wipe_and_remove(path):
        raise PendingError("unsafe_path")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NO_FOLLOW, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)
    return path


def take(account: str, namespace: str | None = None) -> str:
    """The first line of the file, stripped. Raises PendingError: no file, a link, not text, empty."""
    path = path_for(account, namespace)
    if _folder(namespace).exists():
        _checked_folder(namespace)
    if not os.path.lexists(path):
        raise PendingError("no_pending_file")
    _checked_file(path)
    with open(path, "rb") as handle:
        data = handle.read(MAX_PASSWORD_BYTES + 1)
    if len(data) > MAX_PASSWORD_BYTES:
        raise PendingError("invalid_password")
    try:
        text = data.decode("utf-8-sig")  # some editors put a byte order mark at the start
    except UnicodeDecodeError:
        raise PendingError("invalid_password") from None
    password = text.split("\n", 1)[0].strip()
    if not password:
        raise PendingError("empty_password")
    return password


def discard(account: str, namespace: str | None = None) -> bool:
    """Wipe and delete the file of an account, if there is one. True when nothing is left of it."""
    path = path_for(account, namespace)
    if erase.is_link(_folder(namespace)):  # the folder leads somewhere else: its files are not ours to delete
        raise PendingError("unsafe_path")
    return erase.wipe_and_remove(path)


def exists(account: str, namespace: str | None = None) -> bool:
    return os.path.lexists(path_for(account, namespace)) and not erase.is_link(_folder(namespace))
