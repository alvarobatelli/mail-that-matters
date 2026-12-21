"""`uninstall`: show, then delete, everything this tool keeps on the computer."""
import argparse

from . import cli, removal
from .cmd_support import guarded, language
from .messages import t


def _uninstall(args: argparse.Namespace) -> int:
    if not args.yes:
        cli.emit({"preview": True, "removed": False, **removal.preview_all(), "confirm": "uninstall --yes"})
        return 0
    sentence = t("uninstall_incomplete", language())  # asked before deleting: reading the config recreates its folder
    result = removal.remove_all()
    if result["left"]:
        cli.emit({"ok": False, "error": {"code": "uninstall_incomplete", "message": sentence}, **result})
        return 1
    cli.emit({"preview": False, "removed": True, **result})
    return 0


def register(subparsers) -> None:
    parser = subparsers.add_parser("uninstall", help="show, then delete, everything this tool keeps")
    parser.add_argument("--yes", action="store_true", help="really delete (without it, only show what would go)")
    parser.set_defaults(func=guarded(_uninstall))
