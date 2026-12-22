"""`jev ...`: turn the optional Jev pass on or off, keep its key, test it. No command here prints the key.

The choice is a flag per account in the config file; the key is one for all accounts (`jev_key`). `jev test` is
the only place that talks to the service, and it imports the engine only when it runs.
"""
import argparse

from . import cli, commands_accounts, config, jev_key
from .cmd_support import fail_code, guarded, language
from .messages import t
from .names import is_usable_account_name
from .pending import PendingError

# What the preview says. The payload is cut by `jev_payload.EXCERPT_CHARS` (a test compares the two when that
# module is present). The cap of 200 requests per run belongs to `jev_pass.MAX_REQUESTS`; this file must not
# import it (that would load the pass), so a test in `tests/test_jev_pass.py` compares the two source texts.
MAX_REQUESTS = 200
EXCERPT_CHARS = 1000
PRICE_USD_PER_MILLION_INPUT_TOKENS = 0.042
PRICE_FROM = "2027-01-01"

_KEY_FILE_ERRORS = {"no_pending_file": "jev_no_key_file", "empty_password": "jev_empty_key",
                    "invalid_password": "jev_invalid_key"}
_ENGINE_ERRORS = {"key_refused", "rate_limited", "timeout", "bad_request", "network", "bad_answer"}

# A made-up sample for `jev test`: no email is involved.
_TEST_STATE = {"sender_domain": "example.com", "subject": "Your payment failed, please update your card"}
_TEST_QUESTIONS = {
    "problem_notice": {
        "type": "noul",
        "instructions": "Does `subject` report a problem with the recipient's account, payment, order or "
                        "security that the recipient must act on?",
        "criteria": {
            "true": {"what": "The subject reports a problem the recipient must act on.",
                     "examples": ["Your payment failed"]},
            "false": {"what": "The subject reports nothing that needs action.",
                      "examples": ["Your order has shipped"]},
        },
    },
}


def make_client(key: str):
    """The Jev client for this key. The engine is imported here, so it loads only when a test really runs."""
    from . import jev_engine

    return jev_engine.JevClient(key)


def _choose(cfg: config.Config, name: str | None, *, allow_none: bool = False) -> tuple[list[str] | None, int]:
    """(account names, 0), or (None, exit code) after printing why. No name means every account."""
    if name is None:
        if not cfg.accounts and not allow_none:
            return None, fail_code("no_accounts")
        return list(cfg.accounts), 0
    if not is_usable_account_name(name):
        return None, fail_code("invalid_account_name")
    if name not in cfg.accounts:
        return None, fail_code("unknown_account")
    return [name], 0


def _hosts(key: str | None) -> tuple[str | None, list[str]]:
    """(service, hosts it would use): the service of the saved key, or both hosts while there is no key."""
    if key is None:
        return None, sorted(jev_key.SERVICE_HOSTS.values())
    service = jev_key.service_name(key)
    return service, [jev_key.SERVICE_HOSTS[service]]


def _preview(key: str | None) -> dict:
    lang = language()
    service, hosts = _hosts(key)
    return {
        "leaves_the_computer": [t("jev_leaves_domain", lang), t("jev_leaves_subject", lang),
                                t("jev_leaves_excerpt", lang, chars=EXCERPT_CHARS), t("jev_leaves_flags", lang)],
        "never_leaves_the_computer": t("jev_never_leaves", lang),
        "service": service,
        "hosts": hosts,
        "price_usd_per_million_input_tokens": PRICE_USD_PER_MILLION_INPUT_TOKENS,
        "price_from": PRICE_FROM,
        "output_price": "free",
        "max_requests_per_run": MAX_REQUESTS,
        "has_key": key is not None,
        "message": t("jev_preview_note", lang, price=PRICE_USD_PER_MILLION_INPUT_TOKENS, from_date=PRICE_FROM,
                     cap=MAX_REQUESTS),
    }


def _confirm(args: argparse.Namespace) -> str:
    return "jev on --yes" + (f" --account {args.account}" if args.account else "")


def _on(args: argparse.Namespace) -> int:
    cfg = config.load()
    names, code = _choose(cfg, args.account)
    if names is None:
        return code
    key = jev_key.load_key()
    if not args.yes:
        cli.emit({"preview": True, "enabled": False, "accounts": names, **_preview(key), "confirm": _confirm(args)})
        return 0
    for name in names:
        cfg.accounts[name].jev = True
    config.save(cfg)
    out = {"preview": False, "enabled": True, "accounts": names, "has_key": key is not None}
    if key is None:  # allowed: the triage then says `no_key` until one is saved
        out.update(warning="no_key", message=t("jev_no_key", language()), next="jev key-file")
    cli.emit(out)
    return 0


def _off(args: argparse.Namespace) -> int:
    if args.forget_key and args.account:
        return fail_code("jev_forget_all", 2)
    cfg = config.load()
    names, code = _choose(cfg, args.account, allow_none=True)
    if names is None:
        return code
    for name in names:
        cfg.accounts[name].jev = False
    if names:
        config.save(cfg)
    out = {"enabled": False, "accounts": names}
    if args.forget_key:
        out["key_deleted"] = jev_key.forget_key()
    cli.emit(out)
    return 0


def _status(args: argparse.Namespace) -> int:
    cfg = config.load()
    key = jev_key.load_key()
    service, hosts = _hosts(key)
    cli.emit({"accounts": [{"name": acct.name, "jev": acct.jev} for acct in cfg.accounts.values()],
              "has_key": key is not None, "service": service, "hosts": hosts if key is not None else []})
    return 0


def _key_file(args: argparse.Namespace) -> int:
    path = jev_key.make_key_file()
    opened = False if args.no_open else commands_accounts._open_in_editor(path)
    cli.emit({"path": str(path), "opened": opened, "message": t("jev_key_file_next", language())})
    return 0


def _key_save(args: argparse.Namespace) -> int:
    try:
        value = jev_key.read_key_file()
    except PendingError as exc:
        return fail_code(_KEY_FILE_ERRORS.get(exc.code, exc.code))
    try:
        stored_in = jev_key.save_key(value)
    except ValueError:  # the store refused it; the file stays for a second try
        return fail_code("jev_invalid_key")
    out = {"saved": True, "stored_in": stored_in, "service": jev_key.service_name(value),
           "key_file_removed": jev_key.discard_key_file(), "next": "jev test"}
    if stored_in == "file":
        out.update(warning="plain_file", message=t("jev_key_plain_file", language()))
    cli.emit(out)
    return 0


def _test(args: argparse.Namespace) -> int:
    key = jev_key.load_key()
    if key is None:
        return fail_code("jev_no_key")
    try:
        answers = make_client(key).ask(_TEST_STATE, _TEST_QUESTIONS)
    except Exception as exc:  # the engine's JevError carries a `code`; anything else is a plain failure
        code = getattr(exc, "code", None)
        return fail_code(f"jev_{code}" if code in _ENGINE_ERRORS else "jev_failed")
    if not isinstance(answers, dict) or "problem_notice" not in answers:
        return fail_code("jev_bad_answer")
    cli.emit({"result": "ok", "service": jev_key.service_name(key), "message": t("jev_test_ok", language())})
    return 0


def _leaf(group, command: str, func, help_text: str):
    parser = group.add_parser(command, help=help_text)
    parser.set_defaults(func=guarded(func))
    return parser


def register(subparsers) -> None:
    jev = subparsers.add_parser("jev", help="the optional Jev pass: turn it on or off, keep its key, test it")
    group = jev.add_subparsers(dest="jev_action", required=True)
    parser = _leaf(group, "on", _on, "turn Jev on (without --yes, only show what would be sent and what it costs)")
    parser.add_argument("--account", metavar="NAME", help="one account (default: all of them)")
    parser.add_argument("--yes", action="store_true", help="really turn it on")
    parser = _leaf(group, "off", _off, "turn Jev off at once")
    parser.add_argument("--account", metavar="NAME", help="one account (default: all of them)")
    parser.add_argument("--forget-key", action="store_true", help="also turn it off everywhere and delete the key")
    _leaf(group, "status", _status, "which accounts have Jev on, which service, and whether a key is available (saved, or set in MTM_JEV_KEY)")
    parser = _leaf(group, "key-file", _key_file, "make a private file to paste the Jev key into")
    parser.add_argument("--no-open", action="store_true", help="do not open the file in an editor")
    _leaf(group, "key-save", _key_save, "store the key from that file, then delete it")
    _leaf(group, "test", _test, "send one made-up request to check the key works, in plain words")
