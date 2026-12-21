"""Setting up accounts (`accounts ...`) and the first check (`doctor`). No command here prints a password."""
import argparse
import os
import re
import subprocess
import sys

from . import cli, config, pending, removal, secrets_store
from .account_test import test_account
from .cmd_support import fail_code, guarded, has_password, language
from .messages import t
from .names import is_usable_account_name

OUTLOOK_DOMAINS = {"outlook.com", "hotmail.com", "live.com", "msn.com", "outlook.com.br", "hotmail.com.br",
                   "live.com.br", "hotmail.co.uk", "outlook.co.uk", "live.co.uk"}
MIN_PYTHON = (3, 10)
MAX_EMAIL, MAX_HOST = 254, 253
_LOCAL_PART = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]{1,64}")
_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def _valid_host(host: str) -> bool:
    if not host or len(host) > MAX_HOST or not host.isascii():
        return False
    return all(_LABEL.fullmatch(label) for label in host.split("."))


def _valid_email(email: str) -> bool:
    if not email or len(email) > MAX_EMAIL:
        return False
    local, at, domain = email.rpartition("@")
    return bool(at) and _LOCAL_PART.fullmatch(local) is not None and "." in domain and _valid_host(domain)


def _port(text) -> int | None:
    if isinstance(text, str) and text.isascii() and text.isdecimal() and len(text) <= 5 and 1 <= int(text) <= 65535:
        return int(text)
    return None


def _summary(acct: config.Account) -> dict:
    return {"name": acct.name, "email": acct.email, "engine": acct.engine, "imap_host": acct.imap_host,
            "has_password": has_password(acct.name)}


def _list(args: argparse.Namespace) -> int:
    cli.emit({"accounts": [_summary(acct) for acct in config.load().accounts.values()]})
    return 0


def _host_for(email: str, given: str | None) -> tuple[str | None, str | None]:
    """(host, error code): the host the person gave, else the provider's known one."""
    if given is not None and given.strip():
        return given.strip(), None
    host = config.guess_imap_host(email)
    if host is not None:
        return host, None
    domain = email.rpartition("@")[2].lower()
    return None, "advanced_setup" if domain in OUTLOOK_DOMAINS else "imap_host_missing"


def _add(args: argparse.Namespace) -> int:
    email, port = args.email.strip(), _port(args.imap_port)
    if not is_usable_account_name(args.name):
        return fail_code("invalid_account_name")
    if not _valid_email(email):
        return fail_code("invalid_email")
    if port is None:
        return cli.fail("usage", t("usage_port", language()), 2)
    host, code = _host_for(email, args.imap_host)
    if host is None:
        return fail_code(code)
    if not _valid_host(host):
        return fail_code("invalid_host")
    cfg = config.load()
    if args.name in cfg.accounts:
        return fail_code("account_exists")
    acct = config.Account(name=args.name, email=email, imap_host=host, imap_port=port, engine=args.engine)
    cfg.accounts[acct.name] = acct
    config.save(cfg)
    cli.emit({"account": _summary(acct), "imap_port": port, "next": f"accounts password-file {acct.name}"})
    return 0


def _find(name: str) -> tuple[config.Account | None, int]:
    """(account, 0), or (None, exit code) after printing why the name does not lead to an account."""
    if not is_usable_account_name(name):
        return None, fail_code("invalid_account_name")
    acct = config.load().accounts.get(name)
    if acct is None:
        return None, fail_code("unknown_account")
    return acct, 0


def _open_in_editor(path) -> bool:
    """Open the file in the system's default text editor. False when there is none to open it."""
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            argv = ["open", "-t", str(path)] if sys.platform == "darwin" else ["xdg-open", str(path)]
            subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, AttributeError):
        return False
    return True


def _password_file(args: argparse.Namespace) -> int:
    acct, code = _find(args.name)
    if acct is None:
        return code
    path = pending.create(acct.name)
    opened = False if args.no_open else _open_in_editor(path)
    cli.emit({"account": acct.name, "path": str(path), "opened": opened,
              "message": t("password_file_next", language(), name=acct.name)})
    return 0


def _password_save(args: argparse.Namespace) -> int:
    acct, code = _find(args.name)
    if acct is None:
        return code
    password = pending.take(acct.name)
    try:
        stored_in = secrets_store.set_password(acct.name, password)
    except ValueError:  # the store refused it (a control character, say); the file stays for a second try
        return fail_code("invalid_password")
    removed = pending.discard(acct.name)
    out = {"account": acct.name, "saved": True, "stored_in": stored_in, "password_file_removed": removed,
           "next": f"accounts test {acct.name}"}
    if stored_in == "file":
        out.update(warning="plain_file", message=t("plain_file", language()))
    cli.emit(out)
    return 0


def _remove(args: argparse.Namespace) -> int:
    acct, code = _find(args.name)
    if acct is None:
        return code
    if not args.yes:
        cli.emit({"preview": True, "removed": False, **removal.preview_account(acct),
                  "confirm": f"accounts remove {acct.name} --yes"})
        return 0
    cli.emit({"preview": False, "removed": True, **removal.remove_account(acct)})
    return 0


def _test(args: argparse.Namespace) -> int:
    accounts = config.load().accounts
    if args.name is not None:
        acct, code = _find(args.name)
        if acct is None:
            return code
        chosen = [acct]
    else:
        chosen = list(accounts.values())
    if not chosen:
        return fail_code("no_accounts")
    results = [test_account(acct, language=language()) for acct in chosen]
    if all(result["ok"] for result in results):
        cli.emit({"results": results})
        return 0
    cli.emit({"ok": False, "error": {"code": "test_failed", "message": t("test_failed", language())},
              "results": results})
    return 1


def _doctor(args: argparse.Namespace) -> int:
    version = tuple(sys.version_info)
    ok = tuple(sys.version_info[:2]) >= MIN_PYTHON
    out = {"python": ".".join(str(part) for part in version[:3]), "python_ok": ok, "accounts": [], "warnings": []}
    if not ok:
        out["message"] = t("python_old", language())
    try:
        out["accounts"] = [{"name": a.name, "engine": a.engine, "has_password": has_password(a.name)}
                           for a in config.load().accounts.values()]
    except config.ConfigError:
        out["warnings"].append({"code": "config_error", "message": t("config_error", language())})
    cli.emit(out)
    return 0


def _leaf(group, command: str, func, help_text: str):
    parser = group.add_parser(command, help=help_text)
    parser.set_defaults(func=guarded(func))
    return parser


def register(subparsers) -> None:
    accounts = subparsers.add_parser("accounts", help="set up and check email accounts")
    group = accounts.add_subparsers(dest="accounts_action", required=True)
    _leaf(group, "list", _list, "list the accounts (never the passwords)")
    parser = _leaf(group, "add", _add, "add an account (the password comes later, by password-file)")
    parser.add_argument("name", help="a short name for the account, such as work")
    parser.add_argument("--email", required=True, help="the email address")
    parser.add_argument("--imap-host", metavar="HOST", help="the IMAP server (guessed for common providers)")
    parser.add_argument("--imap-port", default="993", metavar="PORT", help="the IMAP port (default 993)")
    parser.add_argument("--engine", choices=["imap"], default="imap", help="how to read the mail (default imap)")
    parser = _leaf(group, "password-file", _password_file, "make a private file to paste the password into")
    parser.add_argument("name", help="the account")
    parser.add_argument("--no-open", action="store_true", help="do not open the file in an editor")
    parser = _leaf(group, "password-save", _password_save, "store the password from that file, then delete it")
    parser.add_argument("name", help="the account")
    parser = _leaf(group, "remove", _remove, "remove an account, its password and its memory")
    parser.add_argument("name", help="the account")
    parser.add_argument("--yes", action="store_true", help="really delete (without it, only show what would go)")
    parser = _leaf(group, "test", _test, "try to log in and read the inbox, in plain words")
    parser.add_argument("name", nargs="?", help="the account (default: all of them)")
    parser = subparsers.add_parser("doctor", help="check Python and list the accounts")
    parser.set_defaults(func=guarded(_doctor))
