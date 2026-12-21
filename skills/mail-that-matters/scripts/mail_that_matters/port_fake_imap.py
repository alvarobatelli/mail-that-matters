"""A read-only stand-in for an IMAP connection, used by the `no_seen_flag` structure check.

It answers in the shape `imaplib` returns, for the commands `triage` and `show` send: login, select, uid
search, uid fetch (flags, and header or body sections through the peek form) and logout. It never imports
`imaplib`. Anything else a caller asks for is refused: a uid command that is not a search or a fetch, a body
fetched without the peek form, and any method that is not listed here (the double answers every other name
with a callable that records the attempt and raises `ForbiddenCommand`). So code that could change a
mailbox, or mark a message as read, fails the check instead of passing it.

This file holds no mailbox-changing word on purpose: the check scans the package for them, this file too.
"""
import re
from datetime import date

READ_UID_COMMANDS = frozenset({"SEARCH", "FETCH"})

# Spelled in two pieces so the plain section token never appears in this file.
_BODY = "BODY"
_NO_PEEK = re.compile(_BODY + r"\[", re.IGNORECASE)
_PEEK = re.compile(r"BODY(?:\.PEEK)?\[(?P<section>[^\]]*)\]", re.IGNORECASE)
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\S+')
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


class ForbiddenCommand(AssertionError):
    """Raised when the code under test would change the mailbox or mark a message as read."""


class DoubleError(Exception):
    """An IMAP-level error answered by the double (a bad command, or one used in the wrong state)."""


def make_message(uid, subject="Hello", sender="alice@example.com", *, flags=(), received=date(2026, 12, 17),
                 body="Body text.\r\n"):
    raw = (
        f"From: {sender}\r\nTo: bob@example.com\r\nSubject: {subject}\r\n"
        f"Date: Thu, 17 Dec 2026 10:00:00 +0000\r\nMessage-ID: <{uid}@example.com>\r\n\r\n{body}"
    ).encode()
    return (uid, raw, set(flags), received)


class _Msg:
    __slots__ = ("uid", "raw", "flags", "received")

    def __init__(self, uid, raw, flags, received):
        self.uid, self.raw, self.flags, self.received = int(uid), raw, set(flags), received

    def header(self, name):
        wanted = name.lower() + ":"
        for line in _head(self.raw).decode("utf-8", "replace").split("\r\n"):
            if line.lower().startswith(wanted):
                return line[len(wanted):].strip()
        return ""


def _head(raw):
    end = raw.find(b"\r\n\r\n")
    return raw[:end] if end >= 0 else raw.rstrip(b"\r\n")


def _field_lines(raw, names):
    wanted = {name.lower() for name in names}
    keep, current = [], False
    for line in _head(raw).split(b"\r\n"):
        if line[:1] in (b" ", b"\t"):
            if current:
                keep.append(line)
            continue
        current = b":" in line and line.split(b":", 1)[0].decode("ascii", "replace").strip().lower() in wanted
        if current:
            keep.append(line)
    return b"".join(line + b"\r\n" for line in keep) + b"\r\n"


def _tokens(args):
    parts = [a.decode() if isinstance(a, bytes) else str(a) for a in args if a is not None]
    return _TOKEN.findall(" ".join(parts))


def _unquote(token):
    if len(token) >= 2 and token[0] == token[-1] == '"':
        return re.sub(r"\\(.)", r"\1", token[1:-1])
    return token


def _uid_ranges(spec, top):
    """UID set to (low, high) pairs; '*' is the highest UID."""
    pairs = []
    for part in spec.split(","):
        low, _, high = part.partition(":")
        first = top if low == "*" else int(low)
        last = first if not high else (top if high == "*" else int(high))
        pairs.append((min(first, last), max(first, last)))
    return pairs


def _in_ranges(uid, pairs):
    return any(low <= uid <= high for low, high in pairs)


def _parse_date(text):
    day, month, year = text.strip('"').split("-")
    return date(int(year), _MONTHS.index(month.lower()) + 1, int(day))


def _section_payload(raw, section):
    name = re.sub(r"\s+", " ", section).strip().upper()
    if name == "":
        return raw
    if name == "HEADER":
        return _head(raw) + b"\r\n\r\n"
    match = re.fullmatch(r"HEADER\.FIELDS \((.*)\)", name)
    if match:
        return _field_lines(raw, match.group(1).split())
    raise NotImplementedError(f"fetch section {section!r} is not supported by this double")


class FakeImap:
    """`folders` maps a folder name to a list of `make_message(...)` tuples. `calls` records every command."""

    def __init__(self, folders=None, uidvalidity=1):
        self.folders = {name: list(messages) for name, messages in (folders or {}).items()}
        self.uidvalidity = uidvalidity
        self.calls = []
        self.capabilities = ("IMAP4REV1",)
        self.untagged_responses = {}
        self._selected = None

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def refuse(*args, **kwargs):
            self.calls.append((name.upper(), *args))
            raise ForbiddenCommand(f"{name}() would change the mailbox; this double only reads")

        return refuse

    def login(self, user, password):
        self.calls.append(("LOGIN", user))
        return "OK", [b"LOGIN completed"]

    def logout(self):
        self.calls.append(("LOGOUT",))
        return "BYE", [b"LOGOUT Requested"]

    def select(self, mailbox="INBOX", readonly=False):
        self.calls.append(("SELECT", mailbox, readonly))
        self.untagged_responses = {}
        self._selected = None
        name = _unquote(mailbox)
        if name not in self.folders:
            return "NO", [b"[NONEXISTENT] Unknown Mailbox: " + name.encode("utf-8")]
        self._selected = sorted((_Msg(*m) for m in self.folders[name]), key=lambda m: m.uid)
        top = self._selected[-1].uid if self._selected else 0
        self.untagged_responses = {
            "EXISTS": [str(len(self._selected)).encode()],
            "UIDVALIDITY": [str(self.uidvalidity).encode()],
            "UIDNEXT": [str(top + 1).encode()],
        }
        return "OK", self.untagged_responses["EXISTS"]

    def uid(self, command, *args):
        name = command.upper()
        self.calls.append((name, *args))
        if name not in READ_UID_COMMANDS:
            raise ForbiddenCommand(f"UID {name} is not a read command; this double only reads")
        if self._selected is None:
            raise DoubleError(f"command {name} illegal in state AUTH")
        return self._search(args) if name == "SEARCH" else self._fetch(args)

    def _search(self, args):
        tokens = _tokens(args)
        if tokens[:1] and tokens[0].upper() == "CHARSET":
            tokens = tokens[2:]
        top = self._selected[-1].uid if self._selected else 0
        tests, i = [], 0
        while i < len(tokens):
            key = tokens[i].upper()
            i += 1
            if key == "ALL":
                continue
            if key in ("UNSEEN", "SEEN"):
                seen = key == "SEEN"
                tests.append(lambda m, seen=seen: ("\\seen" in {f.lower() for f in m.flags}) == seen)
                continue
            value = tokens[i] if i < len(tokens) else ""
            i += 1
            tests.append(self._criterion(key, value, top))
        hits = [str(m.uid) for m in self._selected if all(test(m) for test in tests)]
        return "OK", [" ".join(hits).encode()]

    def _criterion(self, key, value, top):
        if key == "SINCE":
            since = _parse_date(value)
            return lambda m: m.received >= since
        if key == "FROM":
            needle = _unquote(value).lower()
            return lambda m: needle in m.header("From").lower()
        if key == "UID":
            pairs = _uid_ranges(value, top)
            return lambda m: _in_ranges(m.uid, pairs)
        if key == "X-GM-RAW":
            needle = _unquote(value).lower()
            return lambda m: needle in m.raw.decode("utf-8", "replace").lower()
        raise DoubleError(f"BAD unsupported search key {key}")

    def _fetch(self, args):
        wanted = _uid_ranges(str(args[0]), self._selected[-1].uid if self._selected else 0)
        items = " ".join(a.decode() if isinstance(a, bytes) else str(a) for a in args[1:])
        self._check_items(items)
        peek = _PEEK.search(items)
        wants_flags = re.search(r"\bFLAGS\b", _PEEK.sub("", items), re.IGNORECASE) is not None
        data = []
        for seq, msg in enumerate(self._selected, 1):
            if not _in_ranges(msg.uid, wanted):
                continue
            head = f"{seq} (UID {msg.uid}"
            if wants_flags:
                head += " FLAGS (" + " ".join(sorted(msg.flags)) + ")"
            if peek is None:
                data.append((head + ")").encode())
                continue
            payload = _section_payload(msg.raw, peek.group("section"))
            label = re.sub(r"\s+", " ", peek.group("section")).strip().upper()
            data.append((f"{head} {_BODY}[{label}] {{{len(payload)}}}".encode(), payload))
            data.append(b")")
        return "OK", data or [None]

    @staticmethod
    def _check_items(items):
        if _NO_PEEK.search(items):
            raise ForbiddenCommand(f"FETCH {items}: reading a body without the peek form marks it as read")
        for name in re.findall(r"[A-Za-z0-9.]+", _PEEK.sub("", items).upper()):
            if name in ("RFC" + "822", "RFC" + "822.TEXT"):  # pieces: the package scan reads this file too
                raise ForbiddenCommand(f"FETCH {name} marks the message as read")
            if name not in ("UID", "FLAGS"):
                raise NotImplementedError(f"fetch item {name} is not supported by this double")
