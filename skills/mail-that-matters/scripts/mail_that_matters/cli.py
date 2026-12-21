"""Command line entry point. Every command prints one JSON line on stdout."""
import argparse
import json
import sys

from . import (SCHEMA_VERSION, VERSION, commands_accounts, commands_attacks, commands_jev, commands_lists,
               commands_triage, commands_uninstall)

# Command modules, each exposing register(subparsers). Later tasks add to this. A module reaches emit and
# fail through `from . import cli` and calls them at run time, so the import cycle is harmless.
COMMAND_MODULES = (commands_lists, commands_triage, commands_accounts, commands_uninstall, commands_attacks,
                   commands_jev)


_state = {"emitted": False}  # whether this run has already printed its one JSON object


def emit(payload: dict) -> None:
    """Print the single JSON envelope: schema and ok first, then the payload."""
    _state["emitted"] = True
    body = {"schema": SCHEMA_VERSION, "ok": True}
    body.update(payload)
    line = json.dumps(body, ensure_ascii=False) + "\n"
    sys.stdout.buffer.write(line.encode("utf-8", "replace"))  # a lone surrogate must never stop the output
    sys.stdout.buffer.flush()


def fail(code: str, message: str, exit_code: int = 1) -> int:
    emit({"ok": False, "error": {"code": code, "message": message}})
    return exit_code


def _cmd_version(args: argparse.Namespace) -> int:
    emit({"version": VERSION})
    return 0


class _Parser(argparse.ArgumentParser):
    """A wrong command line is one JSON error and exit 2, like every other failure. `--help` is the one exception:
    it stays plain text, which is what a person types it for. Sub-parsers (the `parser_class` of
    `add_subparsers` defaults to the class of the parser that makes them) inherit this."""

    def error(self, message):
        from . import cmd_support  # here, not at the top: it imports `cli` back

        detail = " ".join(f"{self.prog}: {message}".split())[:200]
        cmd_support.fail_code("usage", 2, detail=detail)
        sys.exit(2)


def build_parser():
    parser = _Parser(prog="mtm")
    subparsers = parser.add_subparsers(dest="command", required=True)
    version = subparsers.add_parser("version", help="print the version as JSON")
    version.set_defaults(func=_cmd_version)
    for module in COMMAND_MODULES:
        module.register(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    _state["emitted"] = False
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except Exception:  # last resort, for the commands that have no guard of their own (`version`)
        if _state["emitted"]:  # one object per run: the output is already out
            return 1
        from . import cmd_support

        return cmd_support.fail_code("internal_error")
