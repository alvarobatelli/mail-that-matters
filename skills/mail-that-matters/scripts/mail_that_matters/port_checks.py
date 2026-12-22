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
ENGINE_FILES = frozenset({"imap_direct.py"})  # the only file that may use imaplib, socket and ssl
HTTP_CLIENT_FILES = frozenset({"jev_engine.py"})  # the only file that may import http.client (and no socket, no ssl)
JEV_ENGINE = "jev_engine.py"

# Names the write plan creates. No module of the AI port may import them.
RESERVED_WRITE_NAMES = {"imap_write", "smtp_send", "message_build", "write_gate", "write_port", "program"}
ALLOWED_COMMANDS = frozenset("version doctor accounts triage show prefs important packs attacks uninstall jev".split())
READ_NAMES = frozenset({
    "connect", "select_readonly", "quote_folder", "search_uids", "fetch_headers", "fetch_message",
    "has_capability", "ImapError",
})
_SEND_MODULES = {"smtplib"}
_NETWORK_MODULES = {"imaplib", "socket", "ssl"}
_NEVER_IMPORTED = ("urllib.request", "http.client")
_TLS_CONNECTION = "HTTPSConnection"
_PLAIN_CONNECTION = "HTTPConnection"  # the key would travel unencrypted: never allowed
_REQUEST_CALLS = frozenset({"request", "putrequest"})
_TABLE = "SERVICES"  # the fixed host table of `jev_engine`
_TABLE_READS = frozenset({"get", "values", "items"})
_PATH_LIKE = re.compile(r"attach|path|file", re.IGNORECASE)
_READ_ARGVS = (
    ["version"], ["triage", "--demo"], ["show", "demo:INBOX:1", "--demo"],
    ["show", "demo:INBOX:1", "--demo", "--reveal-codes"], ["prefs", "list"], ["important", "list"],
    ["packs", "list"], ["accounts", "list"], ["jev", "status"], ["jev", "on"],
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
    """imaplib, socket and ssl only in imap_direct; http.client only in the Jev engine, which gets nothing else;
    nobody reaches for urllib.request."""
    def visit(rel, tree):
        refused = tuple(n for n in _NEVER_IMPORTED if n != "http.client" or rel not in HTTP_CLIENT_FILES)
        for line, dotted in _imports(tree):
            if rel not in ENGINE_FILES and dotted.split(".")[0] in _NETWORK_MODULES:
                yield line, f"imports {dotted} outside an engine"
            if any(dotted == n or dotted.startswith(n + ".") for n in refused):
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
    """With a made-up password and a made-up Jev key stored (in a throwaway home), `--help` of every command and
    the read commands in demo mode, `jev status` and the `jev on` preview never print them. `pkg_dir` is unused; it is accepted so every check has one signature."""
    argvs = [*_help_argvs(parser or cli.build_parser()), *_READ_ARGVS]
    return _line("no_secret_output", port_runtime.secret_output_problems(argvs))


def _scope_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """The nodes of one scope: a function or module body without the bodies of the functions nested in it."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            todo.extend(ast.iter_child_nodes(node))


def _bindings(scope: ast.AST) -> dict[str, list[ast.expr]]:
    """name -> the expressions this scope assigns to it. A name unpacked from an expression is bound to the
    whole expression (`host, path = SERVICES[x]` binds both to `SERVICES[x]`)."""
    bound: dict[str, list[ast.expr]] = {}

    def bind(target: ast.AST, value: ast.expr | None) -> None:
        if isinstance(target, ast.Name) and value is not None:
            bound.setdefault(target.id, []).append(value)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for item in target.elts:
                bind(item.value if isinstance(item, ast.Starred) else item, value)

    for node in _scope_nodes(scope):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                bind(target, node.value)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
            bind(node.target, node.value)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            bind(node.target, node.iter)
    return bound


def _from_table(expr: ast.AST, scopes: list[dict], seen: frozenset = frozenset()) -> bool:
    """Is the value taken from `SERVICES` and nothing else: the table itself, an item of it, or a name that
    only ever holds such a value. Text built from it (`host + ".x"`), a literal and a parameter are not."""
    if isinstance(expr, ast.Name):
        if expr.id == _TABLE:
            return True
        if expr.id in seen:
            return False
        for bound in scopes:  # innermost scope first; the first one that binds the name decides
            if expr.id in bound:
                return all(_from_table(v, scopes, seen | {expr.id}) for v in bound[expr.id])
        return False  # a parameter, or a name nobody binds here
    if isinstance(expr, ast.Subscript):
        return _from_table(expr.value, scopes, seen)
    if isinstance(expr, ast.IfExp):
        return _from_table(expr.body, scopes, seen) and _from_table(expr.orelse, scopes, seen)
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
        one_key = len(expr.args) == 1 and not isinstance(expr.args[0], ast.Starred) and not expr.keywords
        plain = one_key if expr.func.attr == "get" else not (expr.args or expr.keywords)  # no fallback value
        return expr.func.attr in _TABLE_READS and plain and _from_table(expr.func.value, scopes, seen)
    return False


def _called_name(node: ast.Call) -> str:
    func = node.func
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")


def _host_argument(node: ast.Call) -> ast.expr | None:
    if node.args and not isinstance(node.args[0], ast.Starred):
        return node.args[0]
    return next((k.value for k in node.keywords if k.arg == "host"), None)


def _method_argument(node: ast.Call) -> ast.expr | None:
    if node.args and not isinstance(node.args[0], ast.Starred):
        return node.args[0]
    return next((k.value for k in node.keywords if k.arg == "method"), None)


def _name_of(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else None


def _jev_engine_problems(tree: ast.Module) -> Iterator[tuple[int, str]]:
    aliases = {_TLS_CONNECTION}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            aliases |= {a.asname for a in node.names if a.asname and a.name == _TLS_CONNECTION}
            if any(a.name == _PLAIN_CONNECTION for a in node.names):
                yield node.lineno, f"imports {_PLAIN_CONNECTION}: only TLS connections"
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if _name_of(node) == _PLAIN_CONNECTION:
            yield node.lineno, f"uses {_PLAIN_CONNECTION}: only TLS connections"
        elif _name_of(node) in aliases and id(node) not in called and isinstance(node.ctx, ast.Load):
            yield node.lineno, "uses a connection class as a value"  # it could be called later with any host
    yield from _table_problems(tree)
    yield from _scoped_calls(tree, [], aliases)


def _binds_table(node: ast.AST) -> bool:
    """Does this node bind or rebind the name `SERVICES` (an assignment, a parameter, an import, `global`...)?"""
    if isinstance(node, ast.Name):
        return node.id == _TABLE and not isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.arg):
        return node.arg == _TABLE
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler)):
        return node.name == _TABLE
    if isinstance(node, ast.alias):
        return (node.asname or node.name).split(".")[0] == _TABLE
    return isinstance(node, (ast.Global, ast.Nonlocal)) and _TABLE in node.names


def _is_table(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == _TABLE


def _is_text(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _table_literal_ok(value: ast.AST) -> bool:
    """`{"name": ("host", "/path"), ...}` with text constants only."""
    return (isinstance(value, ast.Dict) and all(k is not None and _is_text(k) for k in value.keys)
            and all(isinstance(v, ast.Tuple) and len(v.elts) == 2 and all(map(_is_text, v.elts))
                    for v in value.values))


def _table_problems(tree: ast.Module) -> Iterator[tuple[int, str]]:
    """`SERVICES` is bound once, at module level, to a literal of text pairs, and only read: by item, `.get(key)`,
    `.values()` or `.items()`. Without this the hosts would be fixed only in name."""
    nodes = list(ast.walk(tree))
    uses_table = any(_is_table(n) for n in nodes) or any(
        isinstance(n, ast.Call) and _name_of(n.func) == _TLS_CONNECTION for n in nodes)
    if not uses_table:
        return
    reads = {id(n.value) for n in nodes if (isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load))
             or (isinstance(n, ast.Attribute) and n.attr in _TABLE_READS)}
    for node in nodes:
        if isinstance(node, ast.Subscript) and _is_table(node.value) and not isinstance(node.ctx, ast.Load):
            yield node.lineno, f"changes an item of {_TABLE}"
        elif isinstance(node, ast.Attribute) and _is_table(node.value) and node.attr not in _TABLE_READS:
            yield node.lineno, f"calls {_TABLE}.{node.attr}"
        elif _is_table(node) and isinstance(node.ctx, ast.Load) and id(node) not in reads:
            yield node.lineno, f"uses {_TABLE} as a value"
    bindings = [n for n in nodes if _binds_table(n)]
    top = [s for s in tree.body if isinstance(s, (ast.Assign, ast.AnnAssign))
           and any(_is_table(x) for x in (s.targets if isinstance(s, ast.Assign) else [s.target]))]
    if len(bindings) != 1 or len(top) != 1 or not _table_literal_ok(top[0].value):
        yield (top[0].lineno if top else 1), f"{_TABLE} must be bound once, at module level, to a literal of text pairs"


def _scoped_calls(scope: ast.AST, outer: list[dict], aliases: set[str]) -> Iterator[tuple[int, str]]:
    scopes = [_bindings(scope), *outer]
    for node in _scope_nodes(scope):
        if isinstance(node, ast.Call):
            name = _called_name(node)
            if name in aliases:
                host = _host_argument(node)
                if host is None or not _from_table(host, scopes):
                    yield node.lineno, f"{name} to a host that is not from {_TABLE}"
            elif name in _REQUEST_CALLS and isinstance(node.func, ast.Attribute):
                method = _method_argument(node)
                if not (isinstance(method, ast.Constant) and method.value == "POST"):
                    yield node.lineno, f".{name}(...) with a method that is not the literal POST"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            yield from _scoped_calls(node, scopes, aliases)


def jev_fixed_hosts(pkg_dir: Path = PKG_DIR) -> dict:
    """In `jev_engine.py`, every connection goes to a host taken from the fixed `SERVICES` table and every
    request is a literal POST. A missing file leaves nothing to check (the network check still refuses
    `http.client` in any other file); a file that cannot be parsed fails."""
    path = pkg_dir / JEV_ENGINE
    if not path.is_file():
        return _line("jev_fixed_hosts", [])
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception:
        return _line("jev_fixed_hosts", [f"{JEV_ENGINE}: cannot be parsed"])
    return _line("jev_fixed_hosts", [f"{JEV_ENGINE}:{line}: {text}" for line, text in _jev_engine_problems(tree)])


STRUCTURE_CHECKS = (no_send_path, read_only_imap, no_network_outside_engines, attachments_never_by_path,
                    no_seen_flag, no_secret_output, jev_fixed_hosts)
