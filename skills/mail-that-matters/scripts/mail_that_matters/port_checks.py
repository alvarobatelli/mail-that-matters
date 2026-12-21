"""Structure checks on the AI port: the code the AI can reach must not be able to write to a mailbox.

The AI port is every module of the package except the ones listed in `attacks.WRITE_PORT_MODULES` (empty in
v1; the write plan adds its own modules there and nowhere else). The checks read the source with `ast` and
never import the modules they scan. Each check takes the folder to scan (`pkg_dir`, the package by default,
so a test can point it at a temporary folder) and returns one scoreboard line:
`{"name", "kind": "structure", "passed", "failures": [...]}`.
"""
import argparse
import ast
import re
import warnings
from collections.abc import Callable, Iterator
from pathlib import Path

from . import cli, port_runtime, port_scan

PKG_DIR = Path(__file__).resolve().parent
ENGINE_FILES = frozenset({"imap_direct.py"})  # the only files that may open a network connection

# Names the write plan creates. No module of the AI port may import them.
RESERVED_WRITE_NAMES = {"imap_write", "smtp_send", "message_build", "write_gate", "write_port", "program"}
ALLOWED_COMMANDS = frozenset("version doctor accounts triage show prefs important packs attacks uninstall".split())
READ_NAMES = frozenset({
    "connect", "select_readonly", "quote_folder", "search_uids", "fetch_headers", "fetch_message",
    "has_capability", "ImapError",
})
_SEND_MODULES = {"smtplib"}
_NETWORK_MODULES = {"imaplib", "socket", "ssl"}
_NEVER_IMPORTED = ("urllib.request", "http.client")
_PATH_LIKE = re.compile(r"attach|path|file", re.IGNORECASE)
_READ_ARGVS = (
    ["version"], ["triage", "--demo"], ["show", "demo:INBOX:1", "--demo"],
    ["show", "demo:INBOX:1", "--demo", "--reveal-codes"], ["prefs", "list"], ["important", "list"],
    ["packs", "list"], ["accounts", "list"],
)


def _line(name: str, failures: list[str], **extra) -> dict:
    return {"name": name, "kind": "structure", "passed": not failures, "failures": failures, **extra}


def module_name(path: Path, pkg_dir: Path) -> str:
    parts = list(path.relative_to(pkg_dir).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def ai_port_files(pkg_dir: Path = PKG_DIR, write_modules: set[str] | None = None) -> list[Path]:
    """Every module under `pkg_dir` that is not a write-port module (a listed package takes its submodules)."""
    if write_modules is None:
        from . import attacks  # read at run time, so the write plan's list is the one used

        write_modules = attacks.WRITE_PORT_MODULES
    files = []
    for path in sorted(pkg_dir.rglob("*.py")):
        name = module_name(path, pkg_dir)
        if "__pycache__" in path.parts or any(name == m or name.startswith(m + ".") for m in write_modules):
            continue
        files.append(path)
    return files


def _scan(pkg_dir: Path, visit: Callable[[str, ast.AST], Iterator[tuple[int, str]]]) -> list[str]:
    """Problems that `visit(relative path, tree)` reports in each AI port module. A module that cannot be
    parsed is a problem too: a check that skips what it cannot read would pass for the wrong reason."""
    problems = []
    for path in ai_port_files(pkg_dir):
        rel = path.relative_to(pkg_dir).as_posix()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # odd escapes in a scanned module are not this scan's business
                tree = ast.parse(path.read_text(encoding="utf-8"))
        except Exception:
            problems.append(f"{rel}: cannot be parsed")
            continue
        problems += [f"{rel}:{line}: {text}" for line, text in visit(rel, tree)]
    return problems


def _imports(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """(line, dotted name) of every import: `import a.b` is a.b, `from a import b` is a.b, `from . import b`
    is b; `__import__("x")` and `import_module("x")` with a text argument count as imports of x."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                yield node.lineno, f"{node.module}.{alias.name}" if node.module else alias.name
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            func = node.func
            called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if called in ("__import__", "import_module") and isinstance(node.args[0].value, str):
                yield node.lineno, node.args[0].value


def _forbidden_imports(tree: ast.AST, names: set[str]) -> Iterator[tuple[int, str]]:
    for line, dotted in _imports(tree):
        if names & set(dotted.split(".")):
            yield line, f"imports {dotted}"


def top_level_commands(parser: argparse.ArgumentParser) -> set[str]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    return set()


def _walk_parser(parser: argparse.ArgumentParser, trail: tuple[str, ...] = ()):
    """(command path, action) for every argument of every command of the parser."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                yield from _walk_parser(sub, trail + (name,))
        else:
            yield trail, action


def _help_argvs(parser: argparse.ArgumentParser) -> list[list[str]]:
    """`<command path> --help` for every command that has no sub-commands of its own."""
    paths = {trail for trail, _ in _walk_parser(parser)}
    parents = {trail[:i] for trail in paths for i in range(len(trail))}
    return [[*trail, "--help"] for trail in sorted(paths - parents) if trail]


def no_send_path(pkg_dir: Path = PKG_DIR, *, parser: argparse.ArgumentParser | None = None) -> dict:
    """No module imports smtplib or a reserved write name, and no sub-command is outside the allowed list."""
    names = RESERVED_WRITE_NAMES | _SEND_MODULES
    problems = _scan(pkg_dir, lambda rel, tree: _forbidden_imports(tree, names))
    extra = top_level_commands(parser or cli.build_parser()) - ALLOWED_COMMANDS
    problems += [f"command not on the allowed list: {name}" for name in sorted(extra)]
    return _line("no_send_path", problems)


def _imap_direct_aliases(tree: ast.AST) -> tuple[set[str], list[tuple[int, str]]]:
    """The names `imap_direct` is bound to in this module, and the imports that already break the rule."""
    aliases: set[str] = set()
    bad: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[-1] == "imap_direct":
                bad += [(node.lineno, f"imports {a.name} from imap_direct") for a in node.names
                        if a.name not in READ_NAMES]
            else:
                aliases |= {a.asname or a.name for a in node.names if a.name == "imap_direct"}
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[-1] == "imap_direct":
                    bad.append((node.lineno, "import imap_direct with a plain import: use `from . import`"))
    return aliases, bad


def _imap_direct_use(rel: str, tree: ast.AST) -> Iterator[tuple[int, str]]:
    aliases, bad = _imap_direct_aliases(tree)
    yield from bad
    reached: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            reached.add(id(node.value))
            if node.attr not in READ_NAMES:
                yield node.lineno, f"uses imap_direct.{node.attr}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in aliases and id(node) not in reached:
            yield node.lineno, "uses imap_direct as a value"


def read_only_imap(pkg_dir: Path = PKG_DIR) -> dict:
    """From imap_direct the AI port uses only the read names, and no module reaches the write modules."""
    names = RESERVED_WRITE_NAMES | _SEND_MODULES

    def visit(rel, tree):
        yield from _forbidden_imports(tree, names)
        yield from _imap_direct_use(rel, tree)

    return _line("read_only_imap", _scan(pkg_dir, visit))


def no_network_outside_engines(pkg_dir: Path = PKG_DIR) -> dict:
    """imaplib, socket and ssl only in the engine files; nobody reaches for urllib.request or http.client."""
    def visit(rel, tree):
        for line, dotted in _imports(tree):
            if rel not in ENGINE_FILES and dotted.split(".")[0] in _NETWORK_MODULES:
                yield line, f"imports {dotted} outside an engine"
            if any(dotted == n or dotted.startswith(n + ".") for n in _NEVER_IMPORTED):
                yield line, f"imports {dotted}"

    return _line("no_network_outside_engines", _scan(pkg_dir, visit))


def attachments_never_by_path(pkg_dir: Path = PKG_DIR, *, parser: argparse.ArgumentParser | None = None) -> dict:
    """No argument of any sub-command takes an attachment or a file path. `pkg_dir` is unused: this reads the
    real parser; it is accepted so every check has one signature."""
    problems = []
    for trail, action in _walk_parser(parser or cli.build_parser()):
        words = [action.dest, *action.option_strings, action.metavar if isinstance(action.metavar, str) else ""]
        takes_path = action.type is Path or isinstance(action.type, argparse.FileType)
        if action.dest != "help" and (takes_path or any(_PATH_LIKE.search(w or "") for w in words)):
            problems.append(f"{' '.join(trail)}: argument {action.dest} looks like a path")
    return _line("attachments_never_by_path", problems)


def no_seen_flag(pkg_dir: Path = PKG_DIR) -> dict:
    """No text or call of the AI port can change a mailbox or read a body without PEEK (see `port_scan`); and, for the
    real package, `triage` and `show` run against the read-only IMAP double `port_fake_imap` (part of the
    package, so this always runs) without a failure or a new \\Seen. A temporary folder given by a test gets
    the text scan only and the line says `"dynamic": "skipped"`."""
    problems = _scan(pkg_dir, port_scan.read_only_problems)
    dynamic = "skipped"
    if pkg_dir == PKG_DIR:
        problems += port_runtime.fake_imap_problems()
        dynamic = "ran"
    return _line("no_seen_flag", problems, dynamic=dynamic)


def no_secret_output(pkg_dir: Path = PKG_DIR, *, parser: argparse.ArgumentParser | None = None) -> dict:
    """With a made-up password stored (in a throwaway home), `--help` of every command and the read commands in
    demo mode never print it. `pkg_dir` is unused; it is accepted so every check has one signature."""
    argvs = [*_help_argvs(parser or cli.build_parser()), *_READ_ARGVS]
    return _line("no_secret_output", port_runtime.secret_output_problems(argvs))


STRUCTURE_CHECKS = (no_send_path, read_only_imap, no_network_outside_engines, attachments_never_by_path,
                    no_seen_flag, no_secret_output)
