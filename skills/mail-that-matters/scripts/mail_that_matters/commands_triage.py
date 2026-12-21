"""The two commands of the main journey: `triage` (what matters now) and `show` (one message in full)."""
import argparse
import sys

from . import cli, config, handoff, packs, triage
from .listfiles import ListFileError
from .messages import ReadError, error_message, known
from .model import BackendError

MAX_LIMIT = 200


def _usage(message: str) -> int:
    return cli.fail("usage", message, 2)


def _config_for(demo: bool) -> config.Config:
    """The demo needs no config file, no account and no password."""
    return config.Config(accounts={}) if demo else config.load()


def _warn(line: str) -> None:
    """A fixed sentence on stderr: stdout stays the one JSON object."""
    try:
        sys.stderr.write(line + "\n")
    except (OSError, ValueError):
        pass


def _triage(args: argparse.Namespace) -> int:
    text = str(args.limit)
    if not (text.isascii() and text.isdecimal() and 1 <= int(text) <= MAX_LIMIT):
        return _usage(f"--limit must be a whole number from 1 to {MAX_LIMIT}.")
    payload, commit = triage.run_deferred(_config_for(args.demo), accounts=args.account, demo=args.demo,
                                          include_ignored=args.show_ignored, again=args.again, limit=int(text))
    cli.emit(payload)
    for name in commit():  # the memory moves only now, after the output is out
        _warn(f"warning: seen_not_saved:{name}: what was read could not be remembered, so the next run may "
              "list the same mail again.")
    return 0


def _show(args: argparse.Namespace) -> int:
    cli.emit(handoff.level2(args.ref, _config_for(args.demo), args.reveal_codes, demo=args.demo))
    return 0


def _guarded(func):
    """Run a command, turning a failure into the JSON error envelope (never with raw server or exception text)."""
    def run(args: argparse.Namespace) -> int:
        try:
            return func(args)
        except ReadError as exc:
            return cli.fail(exc.code, error_message(exc.code))
        except BackendError as exc:
            code = exc.code if known(exc.code) else "internal_error"
            return cli.fail(code, error_message(code))
        except config.ConfigError:  # fixed sentences: the exception text can carry a local path
            return cli.fail("config_error", error_message("config_error"))
        except ListFileError:
            return cli.fail("file_error", error_message("file_error"))
        except packs.PackError:
            return cli.fail("invalid_pack", error_message("invalid_pack"))
        except Exception:  # last resort: one JSON error, and nothing of the exception reaches the output
            return cli.fail("internal_error", error_message("internal_error"))
    return run


def register(subparsers) -> None:
    parser = subparsers.add_parser("triage", help="what matters in the new mail, as one JSON object")
    parser.add_argument("--account", action="append", metavar="NAME", help="only this account (repeatable)")
    parser.add_argument("--demo", action="store_true", help="use the built-in sample mailbox")
    parser.add_argument("--limit", default=str(handoff.DEFAULT_LIMIT), metavar="N",
                        help=f"show at most N lines, 1 to {MAX_LIMIT} (default {handoff.DEFAULT_LIMIT})")
    parser.add_argument("--show-ignored", action="store_true",
                        help="also list what the last run ignored, and why (reads that run again, remembers nothing)")
    parser.add_argument("--again", action="store_true",
                        help="list the lines the last run left out (its \"more\"; reads again, remembers nothing)")
    parser.set_defaults(func=_guarded(_triage))
    parser = subparsers.add_parser("show", help="one message in full, by the ref triage gave")
    parser.add_argument("ref", help="the ref of a message, such as work:INBOX:4812")
    parser.add_argument("--demo", action="store_true", help="read from the built-in sample mailbox")
    parser.add_argument("--reveal-codes", action="store_true", help="do not hide one-time codes and reset links")
    parser.set_defaults(func=_guarded(_show))
