"""The source scans behind the `no_seen_flag` check: what text or call could change a mailbox or mark a
message as read.

Two rules, both read with `ast` and never run:

* A string literal may not hold an IMAP command shape: a mailbox-changing word in capitals, a flag change, a
  message section read without the peek form, or the whole-message item that marks a message as read.
  Capitals and brackets keep ordinary prose ("delete", "copy the link") out of it.
* A call may not be a mailbox-changing method (`conn.store(...)`, `.expunge()`, `.create(...)` ...), and a
  command sent through `uid(...)` must be a literal search or fetch.

The words are built from pieces so this file passes its own scan.
"""
import ast
import re
from collections.abc import Iterator

_WORDS = "|".join(("ST" + "ORE", "APP" + "END", "CO" + "PY", "MO" + "VE", "EXP" + "UNGE"))
_COMMAND_WORD = re.compile(r"\b(?:" + _WORDS + r")\b")  # capitals only: prose says "move", IMAP says MOVE
_FLAG_CHANGE = re.compile(r"[+-]FL" + "AGS", re.IGNORECASE)
_SECTION = re.compile(r"\b(?:BO" + "DY|BIN" + r"ARY)(?!\.PEEK)\[", re.IGNORECASE)
_WHOLE_MESSAGE = re.compile(r"\bRFC" + r"822\b(?!\.(?:HEADER|SIZE))", re.IGNORECASE)

# Method names that change a mailbox whatever the object is (a module of ours with such a name is skipped).
_ALWAYS = frozenset(
    ("sto" + "re move exp" + "unge create delete rename subscribe unsubscribe setacl deleteacl").split()
)
_COMMAND_SENDERS = frozenset({"uid", "_simple_command", "_command", "xatom"})
READ_COMMANDS = frozenset({"search", "fetch"})


def write_literals(rel: str, tree: ast.AST) -> Iterator[tuple[int, str]]:
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        text = node.value
        if (_COMMAND_WORD.search(text) or _FLAG_CHANGE.search(text) or _SECTION.search(text)
                or _WHOLE_MESSAGE.search(text)):
            yield node.lineno, "text that could change or mark a message"


def _imported_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split(".")[0] for a in node.names}
    return names


def _sent_command(node: ast.Call) -> list[ast.expr]:
    """The argument holding the IMAP command: the first of `x.uid(...)`, or the one after `uid` when it is
    passed as a value (`_run(conn.uid, "SEARCH", ...)`; there only text, or text built by code, counts, so
    `Entry(e.uid, e.flags)` is left alone). Empty when the call does not send one."""
    if isinstance(node.func, ast.Attribute) and node.func.attr in _COMMAND_SENDERS:
        return node.args[:1]
    for index, arg in enumerate(node.args):
        if isinstance(arg, ast.Attribute) and arg.attr in _COMMAND_SENDERS:
            after = node.args[index + 1:index + 2]
            return [a for a in after if isinstance(a, (ast.Constant, ast.BinOp, ast.JoinedStr))]
    return []


def write_calls(rel: str, tree: ast.AST) -> Iterator[tuple[int, str]]:
    imported = _imported_names(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute):
            on_module = isinstance(func.value, ast.Name) and func.value.id in imported
            name = func.attr.lower()
            changes = name in _ALWAYS or (name == "append" and len(node.args) >= 2) or (name == "copy" and node.args)
            if changes and not on_module:
                yield node.lineno, f"calls .{func.attr}(...), which can change a mailbox"
        for command in _sent_command(node):
            if not (isinstance(command, ast.Constant) and isinstance(command.value, str)):
                yield node.lineno, "sends an IMAP command that is not a literal"
            elif command.value.strip().lower() not in READ_COMMANDS:
                yield node.lineno, f"sends the IMAP command {command.value!r}"


def read_only_problems(rel: str, tree: ast.AST) -> Iterator[tuple[int, str]]:
    yield from write_literals(rel, tree)
    yield from write_calls(rel, tree)
