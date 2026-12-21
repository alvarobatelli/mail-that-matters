"""Where passwords live: the OS secret store, or a private file when there is none.

This is the only module that reads a stored password. No function here prints or logs
one, and no error raised here carries one (or the command line that held it).

A secret can live in a `namespace` of its own (the Jev key does; see `set_secret`): another service name in the
OS stores and another folder for the private file, so no account name can ever reach it. The environment
override of an account (`MTM_SECRET_<NAME>`) belongs to `get_password` only; the caller owns any other variable.
"""
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

from . import wincred
from .erase import is_link
from .names import is_usable_account_name, unusable_name_message
from .paths import state_dir

SERVICE = "mail-that-matters"
BACKEND_ENV = "MTM_SECRETS_BACKEND"
ENV_PREFIX = "MTM_SECRET_"
COMMAND_TIMEOUT_S = 20


def secret_env_name(account: str) -> str:
    """The environment variable that overrides the stored password of this account."""
    return ENV_PREFIX + re.sub(r"[^A-Z0-9]", "_", account.upper())


def env_name_clash(name: str, existing: Iterable[str]) -> str | None:
    """The account in `existing` whose environment variable equals this one's, else None.

    Two accounts sharing a variable would read each other's password override. A name
    never clashes with itself.
    """
    wanted = secret_env_name(name)
    for other in existing:
        if other != name and secret_env_name(other) == wanted:
            return other
    return None


def _service(namespace: str | None) -> str:
    return SERVICE if namespace is None else f"{SERVICE}-{namespace}"


def _platform() -> str:
    return sys.platform


def _check_account(account) -> None:
    if not is_usable_account_name(account):
        raise ValueError(unusable_name_message(account))


def _check_password(password) -> None:
    ok = isinstance(password, str) and password != ""
    ok = ok and not any(ch in password for ch in "\r\n\x00")
    if ok:
        try:
            password.encode("utf-8")  # a lone surrogate cannot be stored anywhere
        except UnicodeEncodeError:
            ok = False  # dropped here: its text would quote the offending character
    if not ok:
        raise ValueError("The password must be one non-empty line of text.")


def _run(argv: list[str], stdin: bytes | None = None):
    """Run a secret-store program. Any failure means "no usable store": nothing is raised."""
    try:
        done = subprocess.run(
            argv, input=stdin, capture_output=True, timeout=COMMAND_TIMEOUT_S, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done if done.returncode == 0 else None


def _text(done) -> str | None:
    if done is None:
        return None
    try:
        value = done.stdout.decode("utf-8").rstrip("\r\n")
    except UnicodeDecodeError:
        return None
    return value or None


# Windows Credential Manager

def _wincred_target(account: str, service: str = SERVICE) -> str:
    return f"{service}:{account}"


def _wincred_write(account: str, password: str, service: str = SERVICE) -> bool:
    try:
        return wincred.write(_wincred_target(account, service), account, password)
    except (OSError, AttributeError):
        return False


def _wincred_read(account: str, service: str = SERVICE) -> str | None:
    try:
        return wincred.read(_wincred_target(account, service))
    except (OSError, AttributeError):
        return None


def _wincred_delete(account: str, service: str = SERVICE) -> bool:
    try:
        return wincred.delete(_wincred_target(account, service))
    except (OSError, AttributeError):
        return False


# macOS Keychain. "security" takes the password as an argument; that is its documented interface.

def _keychain_write(account: str, password: str, service: str = SERVICE) -> bool:
    argv = ["security", "add-generic-password", "-U", "-s", service, "-a", account, "-w", password]
    return _run(argv) is not None


def _keychain_read(account: str, service: str = SERVICE) -> str | None:
    return _text(_run(["security", "find-generic-password", "-s", service, "-a", account, "-w"]))


def _keychain_delete(account: str, service: str = SERVICE) -> bool:
    return _run(["security", "delete-generic-password", "-s", service, "-a", account]) is not None


# Linux Secret Service (libsecret). The password travels through stdin only.

def _secret_tool_key(account: str, service: str = SERVICE) -> list[str]:
    return ["service", service, "account", account]


def _secret_tool_write(account: str, password: str, service: str = SERVICE) -> bool:
    argv = ["secret-tool", "store", f"--label={service}: {account}", *_secret_tool_key(account, service)]
    return _run(argv, stdin=password.encode("utf-8")) is not None


def _secret_tool_read(account: str, service: str = SERVICE) -> str | None:
    return _text(_run(["secret-tool", "lookup", *_secret_tool_key(account, service)]))


def _secret_tool_delete(account: str, service: str = SERVICE) -> bool:
    if _secret_tool_read(account, service) is None:  # "clear" succeeds even when nothing was there
        return False
    return _run(["secret-tool", "clear", *_secret_tool_key(account, service)]) is not None


_OS_STORES = {
    "wincred": (_wincred_write, _wincred_read, _wincred_delete),
    "keychain": (_keychain_write, _keychain_read, _keychain_delete),
    "secret-tool": (_secret_tool_write, _secret_tool_read, _secret_tool_delete),
}


def _backend() -> str:
    if os.environ.get(BACKEND_ENV, "").strip().lower() == "file":
        return "file"
    platform = _platform()
    if platform == "win32":
        return "wincred"
    return "keychain" if platform == "darwin" else "secret-tool"


# Private-file fallback

def _secrets_root(namespace: str | None) -> Path:
    return state_dir() / ("secrets" if namespace is None else namespace)


def _secrets_dir(namespace: str | None = None) -> Path:
    folder = _secrets_root(namespace)
    if is_link(folder):  # it would lead out of the tool's own folder: nothing is written or deleted there
        raise OSError("the secrets folder is a link")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    return folder


def _file_path(account: str, namespace: str | None = None) -> Path:
    return _secrets_root(namespace) / account


def _write_file(account: str, password: str, namespace: str | None = None) -> None:
    folder = _secrets_dir(namespace)
    fd, temp_name = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            os.chmod(temp_name, 0o600)
            handle.write(password.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, folder / account)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def _read_file(account: str, namespace: str | None = None) -> str | None:
    try:
        value = _file_path(account, namespace).read_bytes().decode("utf-8")
    except (FileNotFoundError, UnicodeDecodeError):
        return None
    return value or None


def _delete_file(account: str, namespace: str | None = None) -> bool:
    if is_link(_secrets_root(namespace)):
        return False
    try:
        _file_path(account, namespace).unlink()
    except OSError:  # best effort: nothing to remove, or it cannot be removed right now
        return False
    return True


# Public interface

def set_secret(name: str, value: str, *, namespace: str | None = None) -> str:
    """Store a secret; returns where it went: wincred, keychain, secret-tool or file.

    Callers: the CLI command that stores one must put `"warning": "plain_file"` in its answer when this
    returns "file", because the secret then sits in a private file instead of the OS secret store.

    Known gap, rare and accepted: if a store write fails and the best-effort delete of
    the older store entry fails too, that older entry can shadow the newer file copy on
    the next read (the store is read before the file).
    """
    _check_account(name)
    _check_password(value)
    service = _service(namespace)
    backend = _backend()
    if backend != "file":
        write, _, delete = _OS_STORES[backend]
        if write(name, value, service):
            _delete_file(name, namespace)  # a copy left by an earlier fallback must not outlive this
            return backend
        delete(name, service)  # best effort: an older store entry must not shadow the file
    _write_file(name, value, namespace)
    return "file"


def get_secret(name: str, *, namespace: str | None = None) -> str | None:
    """A stored secret from the OS store or, failing that, the private file. No environment variable here."""
    _check_account(name)
    backend = _backend()
    if backend != "file":
        found = _OS_STORES[backend][1](name, _service(namespace))
        if found is not None:
            return found
    return _read_file(name, namespace)


def delete_secret(name: str, *, namespace: str | None = None) -> bool:
    """Forget a stored secret everywhere it may be."""
    _check_account(name)
    backend = _backend()
    removed = False
    if backend != "file":
        removed = _OS_STORES[backend][2](name, _service(namespace))
    return _delete_file(name, namespace) or removed


def set_password(account: str, password: str) -> str:
    """Store the password of an account; returns where it went (see `set_secret`)."""
    return set_secret(account, password)


def get_password(account: str) -> str | None:
    """The one place a stored password is read. The environment variable wins."""
    _check_account(account)
    from_env = os.environ.get(secret_env_name(account))
    return from_env if from_env else get_secret(account)


def delete_password(account: str) -> bool:
    """Forget the stored password everywhere it may be. The environment is left alone."""
    return delete_secret(account)
