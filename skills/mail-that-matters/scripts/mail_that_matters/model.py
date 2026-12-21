"""Plain data types and the backend interface shared by the mail modules."""
import re
from dataclasses import dataclass, field
from datetime import date
from email.header import decode_header, make_header
from itertools import islice
from typing import TYPE_CHECKING, Protocol

from .names import is_usable_account_name

if TYPE_CHECKING:
    from email.message import EmailMessage

    from .sanitize import SanitizeResult
    from .sender_check import SenderVerdict

MAX_HEADER_CHARS = 4096  # one header value is read only up to here
MAX_HEADER_VALUES = 5  # the first this many values of a repeated header are kept
MAX_HEADERS_SCANNED = 2000  # a message with more header lines than this is read only up to here
_READ_HEADERS = frozenset({
    "from", "to", "subject", "message-id", "in-reply-to", "references",
    "list-unsubscribe", "list-id", "precedence", "auto-submitted", "date",
})
MAX_REF_CHARS = 1200
MAX_UID = 2**32 - 1  # UIDs are unsigned 32-bit numbers
_REF_FOLDER = re.compile(r"(?:[^%:\x00-\x1f\x7f]|%25|%3A)+")
_REF_ESCAPE = re.compile(r"%(25|3A)")


def encode_folder(folder: str) -> str:
    """A folder name as it sits inside a ref: `%` becomes `%25`, then `:` becomes `%3A`."""
    return folder.replace("%", "%25").replace(":", "%3A")


def parse_ref(ref) -> tuple[str, str, str] | None:
    """(account, folder, uid) of a `Candidate.ref`, or None when it is not a well-formed one."""
    if not isinstance(ref, str) or len(ref) > MAX_REF_CHARS:
        return None
    parts = ref.split(":")
    if len(parts) != 3:
        return None
    account, folder, uid = parts
    if not is_usable_account_name(account) or _REF_FOLDER.fullmatch(folder) is None:
        return None
    if not (uid.isascii() and uid.isdecimal() and len(uid) <= 10 and 1 <= int(uid) <= MAX_UID):
        return None
    return account, _REF_ESCAPE.sub(lambda m: "%" if m.group(1) == "25" else ":", folder), uid


@dataclass(frozen=True)
class FolderState:
    """What a read-only SELECT reported; either number is None when the server left it out."""

    uidvalidity: int | None
    uidnext: int | None


@dataclass(frozen=True)
class RawHeaders:
    """One message as fetched: its UID, its flags, and only the header bytes that were asked for."""

    uid: str
    flags: frozenset[str]
    raw: bytes


@dataclass(frozen=True)
class NewMessages:
    """The newest messages of a listing, newest first, and how many matched before the cap.

    `total` is None when the engine cannot tell.
    """

    items: list[RawHeaders]
    total: int | None


class BackendError(Exception):
    """A backend failure with a machine-readable `code`.

    The codes are those of `imap_direct.ImapError` (auth_failed, app_password_required,
    web_login_required, blocked_by_admin, host_not_found, timeout, tls_failed, folder_missing,
    protocol) plus `unsupported_engine`.
    """

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


class Backend(Protocol):
    """Where messages come from. Every method only reads; nothing here changes a mailbox."""

    name: str

    def __enter__(self) -> "Backend": ...

    def __exit__(self, *exc_info) -> None: ...

    def folder_state(self, folder: str) -> FolderState | None:
        """UIDVALIDITY and UIDNEXT of the folder, or None when it does not exist."""

    def list_new(self, folder: str, *, after_uid: int | None, since: date, limit: int) -> NewMessages:
        """The `limit` newest messages, newest first.

        With `after_uid`: every UID above it, whatever its date, and `since` is ignored.
        Without it: messages that arrived on or after `since`.
        `total` counts what matched before the cap.
        """

    def fetch_raw(self, folder: str, uids: list[str]) -> dict[str, bytes]:
        """The whole message for each UID that exists; UIDs that do not exist are left out."""

    def category_uids(self, folder: str, category: str) -> set[str] | None:
        """UIDs the engine files under `category` (such as "promotions"); None when it cannot tell."""


def _clean(value) -> str:
    """A header value as safe text, cut to MAX_HEADER_CHARS. Raw 8-bit bytes (kept by the parser as surrogate
    escapes) are read as UTF-8, and anything that does not decode becomes U+FFFD. Never raises."""
    try:
        text = value if isinstance(value, str) else str(value)
        text = text[:MAX_HEADER_CHARS]
        try:
            data = text.encode("utf-8", "surrogateescape")
        except UnicodeEncodeError:  # a lone surrogate that is not a raw byte
            data = text.encode("utf-8", "replace")
        return data.decode("utf-8", "replace")
    except Exception:
        return ""


def _stored_headers(msg) -> dict[str, list[str]]:
    """The first MAX_HEADER_VALUES values of each header the triage reads, by lowercase name. Reads the stored
    (unparsed) values, so an address list or date that would be slow or impossible to parse costs nothing."""
    found: dict[str, list[str]] = {}
    try:
        for name, value in islice(msg.raw_items(), MAX_HEADERS_SCANNED):
            key = str(name).lower()
            if key in _READ_HEADERS:
                values = found.setdefault(key, [])
                if len(values) < MAX_HEADER_VALUES:
                    values.append(_clean(value))
    except Exception:
        return found
    return found


@dataclass(eq=False)
class Candidate:
    """One message on its way through triage: where it lives, what it is, and what has been found out so far."""

    account: str
    folder: str
    uid: str
    msg: "EmailMessage"
    flags: frozenset[str]
    categories: set[str]
    body: "SanitizeResult | None" = None
    verdict: "SenderVerdict | None" = None
    signals: list[str] = field(default_factory=list)
    score: int = 0
    unreadable: bool = False  # the message could not be read; it is shown, never dropped
    jev_band: int | None = None  # 1 when the optional Jev pass promoted it; never above band 0
    jev_sink: bool = False  # the Jev pass found an automatic reply: last in band 2, still shown
    _stored: dict | None = field(default=None, init=False, repr=False)

    @property
    def ref(self) -> str:
        """`account:folder:uid`, with `%` and `:` inside the folder name written as `%25` and `%3A` (see
        `parse_ref`). An account name never holds a `:` (see `names`)."""
        return f"{self.account}:{encode_folder(self.folder)}:{self.uid}"

    def header_values(self, name: str) -> list[str]:
        """Up to MAX_HEADER_VALUES values of one of the headers the triage reads, each capped. Never raises."""
        if self._stored is None:
            self._stored = _stored_headers(self.msg)
        return self._stored.get(name.lower(), [])

    def header(self, name: str) -> str:
        """The first value of the header, whitespace folded, "" when there is none. Never raises."""
        values = self.header_values(name)
        return " ".join(values[0].split()) if values else ""

    @property
    def sender(self) -> str:
        return self.header("from")

    @property
    def subject(self) -> str:
        text = self.header("subject")
        if "=?" in text:
            try:
                text = _clean(str(make_header(decode_header(text))))
            except Exception:  # unknown charset or broken encoded word: use the text as written
                pass
        return text

    @property
    def body_text(self) -> str:
        return self.body.text if self.body is not None else ""
