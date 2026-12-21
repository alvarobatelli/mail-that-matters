"""The Jev key: one key for every account, kept apart from the account passwords.

It lives in a namespace of its own (`secrets_store`): another target in the Windows Credential Manager, another
keychain and secret-tool service, another folder for the private file (`state_dir()/jev`). An account may be
called `jev`, `key` or anything else valid and still never reach it. The key reaches this tool the way an account
password does (a private file the person pastes into), and nothing here prints it or puts it in an error.

`MTM_JEV_KEY` in the environment overrides the stored key. A key that starts with `sk-or-` belongs to OpenRouter,
any other key to TypeSafe. `SERVICE_HOSTS` only names the hosts for the preview and the status line; the engine
(`jev_engine.py`) owns the addresses the program really connects to.
"""
import os
from pathlib import Path

from . import pending, secrets_store

ENV = "MTM_JEV_KEY"
NAMESPACE = "jev"
SLOT = "key"  # the name inside the namespace; a plain word, as the secret store asks for an account-like name
OPENROUTER_PREFIX = "sk-or-"
SERVICE_HOSTS = {"typesafe": "api.typesafe.ai", "openrouter": "openrouter.ai"}


def service_name(key: str) -> str:
    """"openrouter" for a key that starts with `sk-or-`, else "typesafe"."""
    return "openrouter" if key.startswith(OPENROUTER_PREFIX) else "typesafe"


def key_file() -> Path:
    """Where the private file for the key is (it may not exist yet)."""
    return pending.path_for(SLOT, NAMESPACE)


def make_key_file() -> Path:
    """An empty private file for the person to paste the key into."""
    return pending.create(SLOT, NAMESPACE)


def read_key_file() -> str:
    """The first line of the key file. Raises `pending.PendingError`."""
    return pending.take(SLOT, NAMESPACE)


def discard_key_file() -> bool:
    """Wipe and delete the key file, if there is one. True when nothing is left of it."""
    return pending.discard(SLOT, NAMESPACE)


def save_key(value: str) -> str:
    """Store the key; returns where it went (wincred, keychain, secret-tool or file). Raises ValueError for a
    key that is not one plain line."""
    return secrets_store.set_secret(SLOT, value, namespace=NAMESPACE)


def load_key() -> str | None:
    """The key: the environment variable wins, then the secret store, then the private file; None when unset."""
    from_env = os.environ.get(ENV, "").strip()
    if from_env:
        return from_env
    return secrets_store.get_secret(SLOT, namespace=NAMESPACE)


def stored_key_exists() -> bool:
    """Whether a key is saved in the secret store or the private file (the environment variable does not count)."""
    return secrets_store.get_secret(SLOT, namespace=NAMESPACE) is not None


def forget_key() -> bool:
    """Delete the stored key and any key file waiting to be saved. True when a stored key was removed. The
    environment is left alone. Never raises: a folder that is a link is left untouched."""
    removed = secrets_store.delete_secret(SLOT, namespace=NAMESPACE)
    try:
        discard_key_file()
    except (pending.PendingError, OSError):
        pass  # not ours to delete (a link), or busy: the stored key is what matters here
    return removed
