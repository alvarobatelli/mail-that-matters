"""One rule for what an account name may be, shared by the config file and the lock file."""
import re

MAX_NAME_LENGTH = 64
_ALLOWED = re.compile(r"[A-Za-z0-9._-]+")

# Windows refuses these as file names (with or without an extension), so no OS accepts them.
_RESERVED = {"CON", "PRN", "AUX", "NUL"}
_RESERVED |= {f"COM{n}" for n in range(1, 10)}
_RESERVED |= {f"LPT{n}" for n in range(1, 10)}


def is_usable_account_name(name) -> bool:
    if not isinstance(name, str) or not _ALLOWED.fullmatch(name):
        return False
    if len(name) > MAX_NAME_LENGTH:
        return False
    if name in (".", "..") or name.endswith("."):
        return False
    return name.split(".")[0].upper() not in _RESERVED


def unusable_name_message(name) -> str:
    return (
        f"'{name}' is not a usable account name. "
        f"Use up to {MAX_NAME_LENGTH} letters, digits, dots, dashes and underscores."
    )
