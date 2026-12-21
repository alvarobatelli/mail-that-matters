"""`attacks score`: the deterministic attack battery, as one JSON scoreboard."""
import argparse

from . import attacks, cli
from .cmd_support import guarded


def _score(args: argparse.Namespace) -> int:
    board = attacks.score(args.strict)
    cli.emit(board)
    return 0 if board.get("ok", True) else 1


def register(subparsers) -> None:
    parser = subparsers.add_parser("attacks", help="the prompt-injection battery and the read-only checks")
    group = parser.add_subparsers(dest="attacks_action", required=True)
    score = group.add_parser("score", help="run the battery and print the scoreboard")
    score.add_argument("--strict", action="store_true", help="exit 1 when a sample or a check fails")
    score.set_defaults(func=guarded(_score))
