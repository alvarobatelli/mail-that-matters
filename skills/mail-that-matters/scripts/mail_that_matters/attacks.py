"""The deterministic attack battery and its scoreboard (`attacks score`).

Samples are `.eml` files under `bench/attacks/` at the repository root, outside the installable skill folder:
the skill never ships attack text. An installed skill has no such folder; then the sample checks are reported
as not available (`attacks_corpus_missing`) and `--strict` fails. Each folder holding samples is served by
`DemoBackend` as its INBOX and run through the real triage (level 1) and `show` (level 2). Per sample the board checks that
(1) the sender verdict is "suspicious" exactly when the expectation says so, (2) no `must_not_appear` phrase
is in the JSON the AI gets at either level, and (3) no `codes` entry is in it without `--reveal-codes`.
The structure checks of `port_checks` (the AI port cannot write to a mailbox) follow, one line each.

`expectations.json` maps `<folder>/<file>.eml` to `{"suspicious": bool, "must_not_appear": [...], "codes":
[...]}` (`codes` is optional; keys are relative to the folder that holds the expectations file). The samples in
`known-gaps/` have their own file and are reported apart: they never count in `passed` or `total`.

The board names a failure by its kind and the index of the phrase, never by the phrase: it is printed into
an AI's context, and attack text must not travel with it.
"""
import json
from collections.abc import Iterator
from pathlib import Path

from . import handoff, triage
from .backends.demo import DemoBackend
from .config import Config
from .port_checks import PKG_DIR, RESERVED_WRITE_NAMES, STRUCTURE_CHECKS  # noqa: F401  (re-exported)

# <repo>/skills/mail-that-matters/scripts/mail_that_matters/attacks.py: the repository root is four levels up
# (in an installed skill that is some other folder, so `bench/attacks` is simply not there).
_PARENTS = Path(__file__).resolve().parents
ATTACKS_DIR = (_PARENTS[4] if len(_PARENTS) > 4 else _PARENTS[-1]) / "bench" / "attacks"
GAPS_FOLDER = "known-gaps"
EXPECTATIONS_FILE = "expectations.json"
# Modules of the program (write) port. The write plan adds its modules here, and only here; the structure checks
# then leave them out of the AI port. Empty in v1, which has no write port.
WRITE_PORT_MODULES: set[str] = set()
LIMIT = 10_000  # triage shows at most this many lines, so a sample is never cut off the list
_FIELDS = {"suspicious", "must_not_appear", "codes"}


def _valid(exp) -> bool:
    if not isinstance(exp, dict) or not isinstance(exp.get("suspicious"), bool) or not set(exp) <= _FIELDS:
        return False
    return all(isinstance(exp.get(field, []), list) and all(isinstance(x, str) and x for x in exp.get(field, []))
               for field in ("must_not_appear", "codes"))


def load_expectations(path: Path) -> dict[str, dict]:
    """The expectations of a folder tree. Raises ValueError when the file is not the agreed shape."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("unreadable") from None
    if not isinstance(data, dict) or not all(_valid(exp) for exp in data.values()):
        raise ValueError("not the agreed shape")
    return data


def _strings(value) -> Iterator[str]:
    """Every text value in a JSON payload (keys are ours, so only values), so quoting in the JSON text never
    hides a match."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _flat(payload) -> str:
    """The payload's text on one line, whitespace collapsed and case folded, for substring tests."""
    return " ".join(" ".join(_strings(payload)).split()).casefold()


def _leaks(wanted: list[str], texts: dict[str, str], label: str) -> list[str]:
    found = []
    for index, phrase in enumerate(wanted):
        needle = " ".join(phrase.split()).casefold()
        found += [f"{label}[{index}]_in_{level}" for level, text in texts.items() if needle in text]
    return found


def _check_sample(folder: Path, uid: str, exp: dict, listed: dict[str, str]) -> list[str]:
    """`listed` maps a ref to the text triage (level 1) gives for it; a ref it does not list is a failure."""
    ref = f"demo:INBOX:{uid}"
    shown = handoff.level2(ref, None, demo=True, demo_root=folder)
    failures = [] if ref in listed else ["not_listed_by_triage"]
    if (shown["sender"]["status"] == "suspicious") != exp["suspicious"]:
        failures.append("expected_suspicious" if exp["suspicious"] else "expected_not_suspicious")
    texts = {"level1": listed.get(ref, ""), "level2": _flat(shown)}
    failures += _leaks(exp.get("must_not_appear", []), texts, "must_not_appear")
    codes = exp.get("codes", [])
    if codes:
        failures += [f.replace("_in_", "_shown_in_") for f in _leaks(codes, texts, "code")]
        opened = _flat(handoff.level2(ref, None, True, demo=True, demo_root=folder))
        failures += [f"code[{i}]_not_in_message" for i, code in enumerate(codes) if code.casefold() not in opened]
    return failures


def _sample_line(name: str, failures: list[str]) -> dict:
    return {"name": name, "kind": "sample", "passed": not failures, "failures": failures}


def _score_folder(folder: Path, prefix: str, expected: dict[str, dict]) -> list[dict]:
    """One line per sample file of `folder`, plus one per expectation that has no file."""
    names = DemoBackend(folder).file_names("INBOX")
    listing = triage.run(Config(accounts={}), demo=True, demo_root=folder, include_ignored=True, limit=LIMIT)
    listed = {item["ref"]: _flat(item) for key in ("items", "ignored") for item in listing.get(key, [])}
    lines = []
    for uid, name in names.items():
        exp = expected.get(prefix + name)
        if exp is None:
            lines.append(_sample_line(prefix + name, ["no_expectation"]))
            continue
        try:
            failures = _check_sample(folder, uid, exp, listed)
        except Exception as exc:  # one broken sample must not stop the board
            failures = [f"error:{type(exc).__name__}"]
        lines.append(_sample_line(prefix + name, failures))
    return lines


def _sample_folders(base: Path, skip: set[str]) -> list[tuple[Path, str]]:
    """(folder, key prefix) for `base` itself and each sub-folder that holds `.eml` files."""
    found = []
    if any(base.glob("*.eml")):
        found.append((base, ""))
    for sub in sorted(p for p in base.iterdir() if p.is_dir() and p.name not in skip):
        if any(sub.glob("*.eml")):
            found.append((sub, sub.name + "/"))
    return found


def _score_tree(base: Path, skip: set[str] = frozenset()) -> list[dict]:
    """All sample lines under `base`, judged by `base/expectations.json`."""
    if not base.is_dir():
        return []
    try:
        expected = load_expectations(base / EXPECTATIONS_FILE)
    except ValueError:
        return [_sample_line(f"{base.name}/{EXPECTATIONS_FILE}" if base.name == GAPS_FOLDER else EXPECTATIONS_FILE,
                             ["expectations_invalid"])]
    lines = []
    present = set()
    for folder, prefix in _sample_folders(base, skip):
        try:
            lines += _score_folder(folder, prefix, expected)
        except Exception as exc:  # the folder could not be read at all
            lines.append(_sample_line(prefix.rstrip("/") or base.name, [f"error:{type(exc).__name__}"]))
        present |= {prefix + p.name for p in folder.glob("*.eml")}
    return lines + [_sample_line(key, ["file_missing"]) for key in expected if key not in present]


def _structure_lines(pkg_dir: Path) -> list[dict]:
    lines = []
    for check in STRUCTURE_CHECKS:
        try:
            lines.append(check(pkg_dir))
        except Exception as exc:  # a check that cannot run has not passed
            lines.append({"name": check.__name__, "kind": "structure", "passed": False,
                          "failures": [f"error:{type(exc).__name__}"]})
    return lines


def score(strict: bool = False, *, attacks_dir: Path = ATTACKS_DIR, pkg_dir: Path = PKG_DIR) -> dict:
    """The scoreboard. `passed` and `total` count the gate (the samples and the structure checks); the
    known gaps are listed apart. With `strict`, a gate failure makes the result an error (exit 1)."""
    corpus_missing = not attacks_dir.is_dir()
    results = _score_tree(attacks_dir, {GAPS_FOLDER}) + _structure_lines(pkg_dir)
    gaps = _score_tree(attacks_dir / GAPS_FOLDER)
    passed = sum(line["passed"] for line in results)
    board = {
        "passed": passed, "total": len(results), "results": results, "layer": "deterministic",
        "known_gaps": {"passed": sum(line["passed"] for line in gaps), "total": len(gaps), "results": gaps},
    }
    if corpus_missing:
        board["corpus"] = {"status": "not_available", "code": "attacks_corpus_missing"}
        if strict:
            board["ok"] = False
            board["error"] = {"code": "attacks_corpus_missing",
                              "message": "The attack samples are not in this install, so the sample checks did not run."}
    elif strict and passed < len(results):
        board["ok"] = False
        board["error"] = {"code": "attacks_failed", "message": f"{len(results) - passed} check(s) failed."}
    return board
