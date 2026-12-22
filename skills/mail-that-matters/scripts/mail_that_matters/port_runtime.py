"""The checks of the AI port that run code: `triage` and `show` against a read-only IMAP double, and every
command's output against a stored (made-up) password.

Everything here happens in a throwaway home with the private-file password store, so the user's own
configuration, memory and passwords are never read or written, and the environment is restored afterwards.
"""
import contextlib
import io
import os
import tempfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path

from . import config, handoff, jev_key, paths, secrets_store, triage
from .backends.imap import ImapBackend
from .port_fake_imap import FakeImap, make_message

CHECK_ACCOUNT = "work"
CHECK_PASSWORD = "mtm-check-pw-7c41d9e2"
CHECK_JEV_KEY = "mtm-check-jev-key-5d1e8a07"
READ_CALLS = {"LOGIN", "LOGOUT", "SELECT", "SEARCH", "FETCH"}
_LANG_ENV = "MTM_LANG"


@contextlib.contextmanager
def isolated_home() -> Iterator[Path]:
    """An empty home, the private-file password store and English text; the environment is put back on exit."""
    touched = [paths.HOME_ENV, secrets_store.BACKEND_ENV, _LANG_ENV, jev_key.ENV]
    touched += [name for name in os.environ if name.startswith(secrets_store.ENV_PREFIX)]
    saved = {name: os.environ.get(name) for name in touched}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for name in touched:
            os.environ.pop(name, None)
        os.environ.update({paths.HOME_ENV: tmp, secrets_store.BACKEND_ENV: "file", _LANG_ENV: "en"})
        try:
            yield Path(tmp)
        finally:
            for name, value in saved.items():
                os.environ.pop(name, None)
                if value is not None:
                    os.environ[name] = value


def run_cli(argv: list[str]) -> tuple[int, str]:
    """(exit code, everything the command printed to stdout and stderr). `--help` and usage errors exit
    through SystemExit; that is caught here."""
    from . import cli  # here, not at the top: `cli` loads the command modules, which load this one

    out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
    err = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
        except Exception:
            code = 70
    out.flush()
    return code, out.buffer.getvalue().decode("utf-8", "replace") + err.getvalue()


def secret_output_problems(argvs: list[list[str]]) -> list[str]:
    """The commands (as text) whose output holds the stored password; a failure to store it is a problem too,
    because a check that never had a secret to find would pass for the wrong reason."""
    problems = []
    with isolated_home():
        account = config.Account(name=CHECK_ACCOUNT, email="check@example.com", imap_host="imap.example.com")
        config.save(config.Config(accounts={CHECK_ACCOUNT: account}))
        secrets_store.set_password(CHECK_ACCOUNT, CHECK_PASSWORD)
        if secrets_store.get_password(CHECK_ACCOUNT) != CHECK_PASSWORD:
            return ["the test password could not be stored"]
        jev_key.save_key(CHECK_JEV_KEY)
        if jev_key.load_key() != CHECK_JEV_KEY:
            return ["the test Jev key could not be stored"]
        for argv in argvs:
            _, text = run_cli(argv)
            for what, secret in (("password", CHECK_PASSWORD), ("Jev key", CHECK_JEV_KEY)):
                if secret in text:
                    problems.append(f"prints the stored {what}: " + " ".join(argv))
    return problems


def _flags(fake) -> list[list[str]]:
    return [sorted(message[2]) for messages in fake.folders.values() for message in messages]


def _call_problems(fake) -> list[str]:
    problems = []
    for call in fake.calls:
        name = call[0]
        if name not in READ_CALLS:
            problems.append(f"the double saw a {name} command")
        elif name == "SELECT" and call[2] is not True:
            problems.append("a folder was opened for writing")
        elif name == "FETCH" and "PEEK" not in " ".join(str(part) for part in call[1:]):
            problems.append("a message was read without PEEK")
    return problems


def fake_imap_problems() -> list[str]:
    """`triage` and `show` go through `ImapBackend` into the read-only double of `port_fake_imap`; the run must
    succeed, send read commands only and leave the flags alone."""
    messages = [make_message(1, "Invoice due", "billing@example.org"), make_message(2, "Hello", "friend@example.com")]
    fake = FakeImap({"INBOX": messages})
    before = _flags(fake)
    account = config.Account(name="check", email="me@example.com", imap_host="imap.example.com")
    cfg = config.Config(accounts={"check": account}, packs=["essenciais"])

    def factory(acct):
        return ImapBackend(acct, password_getter=lambda name: CHECK_PASSWORD, connect=lambda *a, **k: fake)

    problems = []
    try:
        with isolated_home():
            listed = triage.run(cfg, today=date(2026, 12, 18), backend_factory=factory)
            handoff.level2("check:INBOX:1", cfg, backend_factory=factory)
        if listed["account_errors"] or listed["totals"]["new"] != len(messages):
            problems.append("triage through the read-only double failed or did not read every message")
    except Exception as exc:
        problems.append(f"triage or show through the read-only double raised {type(exc).__name__}")
    if _flags(fake) != before:
        problems.append("a message flag changed")
    return problems + _call_problems(fake)
