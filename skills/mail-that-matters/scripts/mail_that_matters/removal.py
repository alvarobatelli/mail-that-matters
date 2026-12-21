"""What `accounts remove` and `uninstall` show (the preview) and delete (with --yes).

Only this tool's own data goes: the config file's account entry, the stored password, the seen memory, the
password file and, for `uninstall`, the Jev key and the contents of `config_dir()` and `state_dir()` (never
through a link). The Jev choice is a field of the account, so it goes with the account entry.
"""
import os

from . import config, erase, jev_key, pending, secrets_store, seen
from .cmd_support import has_password
from .lock import account_lock
from .paths import config_dir, state_dir

LOCK_WAIT_SECONDS = 5.0


def linked_places() -> list[str]:
    """Which of the tool's own folders and files is a link to somewhere else (labels, never paths).

    Everything `accounts remove` touches goes through these: when one is a link, it could lead out of the tool's
    folders, so nothing is deleted at all.
    """
    state = state_dir()
    places = {"config": config_dir(), "state": state, "locks": state / "locks", "secrets": state / "secrets",
              "pending": state / "pending", "seen": state / "seen.json"}
    return [label for label, path in places.items() if erase.is_link(path)]


def preview_account(acct: config.Account) -> dict:
    """What `accounts remove --yes` would delete for this account. Nothing is deleted or changed."""
    out = {
        "account": acct.name,
        "email": acct.email,
        "password": has_password(acct.name),
        "memory_folders": seen.remembered(acct.name),
        "password_file": pending.exists(acct.name),
    }
    if linked_places():
        out["warnings"] = ["unsafe_path"]  # `--yes` would refuse
    return out


def remove_account(acct: config.Account) -> dict:
    """Delete the account, its stored password, its seen memory and its password file.

    The config entry goes last: a step that fails leaves the account in place, so the command can be run again.
    """
    name = acct.name
    if linked_places():  # every check comes before the first deletion, so a refusal leaves everything in place
        raise pending.PendingError("unsafe_path")
    cfg = config.load()
    with account_lock(name, timeout_s=LOCK_WAIT_SECONDS):
        folders = seen.forget(name)
        password = secrets_store.delete_password(name)
        pending.discard(name)
        cfg.accounts.pop(name, None)
        config.save(cfg)
    erase.remove_file(state_dir() / "locks" / f"{name}.lock")  # only possible once the lock is released
    return {"account": name, "password_deleted": password, "memory_folders": folders}


def _roots() -> list[tuple[str, str]]:
    """The folders to empty, as (label, path); one entry when both are the same folder (macOS)."""
    config_root, state_root = str(config_dir()), str(state_dir())
    if os.path.realpath(config_root) == os.path.realpath(state_root):
        return [("data", config_root)]
    return [("config", config_root), ("state", state_root)]


def _accounts_or_none() -> list[config.Account] | None:
    """The accounts of the config file, or None when it cannot be read (then no password can be listed)."""
    try:
        return list(config.load().accounts.values())
    except config.ConfigError:
        return None


def _warnings(accounts, roots) -> list[str]:
    found = ["config_unreadable"] if accounts is None else []
    if any(erase.is_link(root) for _label, root in roots):
        found.append("unsafe_path")  # a folder that is a link to somewhere else is left alone
    return found


def preview_all() -> dict:
    """What `uninstall --yes` would delete. Nothing is deleted or changed."""
    accounts, roots = _accounts_or_none(), _roots()
    out = {
        "folders": [path for _label, path in roots],
        "accounts": [{"name": a.name, "has_password": has_password(a.name)} for a in accounts or []],
        "jev_key": jev_key.stored_key_exists(),
    }
    if warnings := _warnings(accounts, roots):
        out["warnings"] = warnings
    return out


def remove_all() -> dict:
    """Delete every stored password, then everything inside the config and state folders. `left` names what
    could not be deleted (paths relative to its folder; a whole folder that is a link is named by its label and
    is never entered)."""
    accounts, roots = _accounts_or_none(), _roots()  # roots first: asking for a folder creates it
    warnings = _warnings(accounts, roots)
    passwords = sum(1 for acct in accounts or [] if secrets_store.delete_password(acct.name))
    jev = jev_key.forget_key()  # its own store entry, and the key file inside `state_dir()/jev`
    left = []
    for label, root in roots:
        if erase.is_link(root):
            left.append(label)
            continue
        left += [f"{label}/{item}" for item in erase.remove_contents(root)]
        erase.remove_folder_if_empty(root)
    out = {"folders": [root for _label, root in roots], "passwords_deleted": passwords, "jev_key_deleted": jev,
           "left": left}
    if warnings:
        out["warnings"] = warnings
    return out
