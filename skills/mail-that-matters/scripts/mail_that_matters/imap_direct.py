"""Read-only IMAP access.

Every read here leaves the mailbox as it found it: folders are opened with a read-only select and
message data is always asked for with the PEEK form, so nothing is ever marked as read. This module
holds no code that changes a mailbox, and none may be added to it.

The module touches the connection only through login, select, uid, capabilities,
untagged_responses and logout, so a test double needs nothing more.
"""
import imaplib
import re
import socket
import ssl
from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

from .model import FolderState, RawHeaders

ERROR_CODES = frozenset(
    {
        "auth_failed",
        "app_password_required",
        "web_login_required",
        "blocked_by_admin",
        "host_not_found",
        "timeout",
        "tls_failed",
        "folder_missing",
        "protocol",
    }
)

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_FIELD_NAME = re.compile(r"[A-Za-z0-9-]+")
_UID_ITEM = re.compile(rb"\bUID (\d+)")
_FLAGS_ITEM = re.compile(rb"\bFLAGS \(([^)]*)\)")
_APP_PASSWORD = re.compile(r"application[- ]specific password", re.IGNORECASE)
# Refusals that say "try again later", not "wrong password" (RFC 5530 response codes and the common wording).
_NOT_THE_PASSWORD = ("[unavailable]", "[inuse]", "[limit]", "[serverbug]", "[overquota]", "too many")


class ImapError(Exception):
    """A failure talking to the server. `detail` is server text and never holds the password."""

    def __init__(self, code: str, detail: str = ""):
        if code not in ERROR_CODES:
            raise ValueError(f"unknown IMAP error code: {code}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


class _Entry(NamedTuple):
    uid: str
    flags: frozenset[str]
    payload: bytes


def _text(value) -> str:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def _exc_text(exc: BaseException) -> str:
    return " ".join(_text(arg) for arg in exc.args)


def _scrub(text: str, secret: str) -> str:
    return text.replace(secret, "***") if secret else text


def _login_code(text: str) -> str:
    low = text.lower()
    if _APP_PASSWORD.search(low):
        return "app_password_required"
    if "webalert" in low or "web login required" in low or "log in via your web browser" in low:
        return "web_login_required"
    if "[alert]" in low and ("administrator" in low or "administrador" in low):
        return "blocked_by_admin"
    if any(marker in low for marker in _NOT_THE_PASSWORD):
        return "protocol"
    return "auth_failed"


def _translate(exc: BaseException, secret: str = "") -> ImapError | None:
    """Turn a network or protocol failure into an ImapError; None means it is not ours to hide."""
    if isinstance(exc, ImapError):
        return exc
    if isinstance(exc, UnicodeError):
        return ImapError("protocol", "text contains characters that cannot be sent over IMAP as ASCII")
    detail = _scrub(_exc_text(exc), secret)
    if isinstance(exc, socket.gaierror):
        return ImapError("host_not_found", detail)
    if isinstance(exc, TimeoutError):
        return ImapError("timeout", detail)
    if isinstance(exc, ssl.SSLError):
        return ImapError("tls_failed", detail)
    if isinstance(exc, (imaplib.IMAP4.error, OSError)):
        return ImapError("protocol", detail)
    return None


def _run(func, *args, **kwargs):
    try:
        return func(*args, **kwargs)
    except Exception as exc:
        error = _translate(exc)
        if error is None:
            raise
        raise error from None


def _close_quietly(conn) -> None:
    try:
        conn.logout()
    except Exception:
        pass


def _login(conn, user: str, password: str) -> None:
    try:
        conn.login(user, password)
    except imaplib.IMAP4.abort:
        raise  # a dropped connection, not a refusal: connect() reports it as a protocol error
    except imaplib.IMAP4.error as exc:
        text = _scrub(_exc_text(exc), password)
        raise ImapError(_login_code(text), text) from None
    except UnicodeError:
        raise ImapError("auth_failed", "the password has characters IMAP LOGIN cannot send") from None


def _refresh_capabilities(conn) -> None:
    """Servers list more once logged in; take that list when the login reply carried one."""
    listed = conn.untagged_responses.get("CAPABILITY")
    if listed:
        conn.capabilities = tuple(_text(listed[-1]).upper().split())


def connect(host: str, user: str, password: str, *, port: int = 993, timeout: float = 60.0) -> imaplib.IMAP4_SSL:
    """Open a verified TLS connection and log in; every failure is an ImapError."""
    if any(ch in user for ch in "\r\n\x00"):
        raise ImapError("protocol", "the user name has a line break or NUL, which IMAP LOGIN cannot send")
    try:
        conn = imaplib.IMAP4_SSL(host, port, ssl_context=ssl.create_default_context(), timeout=timeout)
    except Exception as exc:
        error = _translate(exc, password)
        if error is None:
            raise
        raise error from None
    try:
        _login(conn, user, password)
    except Exception as exc:
        _close_quietly(conn)
        error = _translate(exc, password)
        if error is None:
            raise
        raise error from None
    _refresh_capabilities(conn)
    return conn


def _check_text(text: str) -> None:
    if any(ch in text for ch in "\r\n\x00"):
        raise ImapError("protocol", "a line break or NUL cannot be part of an IMAP string")


def _quote(text: str) -> str:
    _check_text(text)
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def quote_folder(name: str) -> str:
    """The folder name as an IMAP quoted string (backslash and double quote escaped)."""
    return _quote(name)


def _untagged_int(conn, key: str) -> int | None:
    values = conn.untagged_responses.get(key)
    if not values:
        return None
    try:
        return int(_text(values[-1]).strip())
    except ValueError:
        return None


def select_readonly(conn, folder: str) -> FolderState | None:
    """Open a folder without being able to change it; None when the server says there is no such folder."""
    typ, _ = _run(conn.select, quote_folder(folder), readonly=True)
    if typ != "OK":
        return None
    return FolderState(_untagged_int(conn, "UIDVALIDITY"), _untagged_int(conn, "UIDNEXT"))


def _imap_date(day: date) -> str:
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def search_uids(
    conn,
    *,
    since: date | None = None,
    unseen: bool = False,
    sender: str | None = None,
    min_uid: int | None = None,
    gmail_raw: str | None = None,
) -> list[int]:
    """UIDs in the open folder matching every given criterion, ascending. SINCE is the arrival date."""
    criteria: list[str] = []
    if since is not None:
        criteria += ["SINCE", _imap_date(since)]
    if unseen:
        criteria.append("UNSEEN")
    if sender:
        criteria += ["FROM", _quote(sender)]
    if min_uid is not None:
        criteria.append(f"UID {int(min_uid)}:*")
    if gmail_raw:
        criteria += ["X-GM-RAW", _quote(gmail_raw)]
    typ, data = _run(conn.uid, "SEARCH", *(criteria or ["ALL"]))
    if typ != "OK":
        raise ImapError("protocol", _text(data[-1]) if data else "search failed")
    found = {int(token) for chunk in data if chunk for token in chunk.split()}
    # "UID n:*" always includes the last message, even when it is below n.
    return sorted(uid for uid in found if min_uid is None or uid >= min_uid)


def _span(low: int, high: int) -> str:
    return str(low) if low == high else f"{low}:{high}"


def _uid_set(uids: Sequence[int]) -> str:
    """Compact set for the command line: 1,2,3,7 becomes 1:3,7."""
    ordered = sorted({int(uid) for uid in uids})
    parts, start, prev = [], ordered[0], ordered[0]
    for uid in ordered[1:]:
        if uid != prev + 1:
            parts.append(_span(start, prev))
            start = uid
        prev = uid
    parts.append(_span(start, prev))
    return ",".join(parts)


def _entries(data) -> list[_Entry]:
    """Read fetch data by position: each (info, literal) pair, with whatever the server sent after it."""
    items = list(data or [])
    out = []
    for index, item in enumerate(items):
        if not isinstance(item, tuple) or len(item) < 2:
            continue
        after = items[index + 1] if index + 1 < len(items) else b""
        info = item[0] + (after if isinstance(after, bytes) else b"")
        uid = _UID_ITEM.search(info)
        if uid is None:
            continue
        flags = _FLAGS_ITEM.search(info)
        names = flags.group(1).decode("ascii", "replace").split() if flags else []
        out.append(_Entry(uid.group(1).decode("ascii"), frozenset(names), bytes(item[1])))
    return out


def _fetch(conn, uid_set: str, items: str) -> list[_Entry]:
    typ, data = _run(conn.uid, "FETCH", uid_set, items)
    if typ != "OK":
        raise ImapError("protocol", _text(data[-1]) if data else "fetch failed")
    return _entries(data)


def _field_name(name: str) -> str:
    if not _FIELD_NAME.fullmatch(name):
        raise ValueError(f"not a header field name: {name!r}")
    return name


def fetch_headers(conn, uids: Sequence[int], fields: Sequence[str] | None = None) -> list[RawHeaders]:
    """Headers (or only the named fields) for the given UIDs in one command, in the order asked.

    UID and FLAGS are always requested. UIDs the server does not return are left out. No fields
    (None or empty) means the whole header block.
    """
    if not uids:
        return []
    section = "HEADER"
    if fields:
        section = f"HEADER.FIELDS ({' '.join(_field_name(f) for f in fields)})"
    entries = _fetch(conn, _uid_set(uids), f"(UID FLAGS BODY.PEEK[{section}])")
    found = {e.uid: RawHeaders(e.uid, e.flags, e.payload) for e in entries}
    return [found[str(int(uid))] for uid in uids if str(int(uid)) in found]


def fetch_message(conn, uid: int) -> tuple[bytes, frozenset[str]] | None:
    """The whole message and its flags, read with PEEK so it stays unread; None if it is gone."""
    wanted = str(int(uid))
    for entry in _fetch(conn, wanted, "(UID FLAGS BODY.PEEK[])"):
        if entry.uid == wanted:
            return entry.payload, entry.flags
    return None


def has_capability(conn, name: str) -> bool:
    return name.upper() in {_text(cap).upper() for cap in conn.capabilities}
