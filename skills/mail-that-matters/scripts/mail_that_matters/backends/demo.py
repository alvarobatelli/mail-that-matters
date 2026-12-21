"""A fake mailbox read from .eml files, for the demo inbox and the attack samples.

Folder mapping: the `folder` argument names a SUBFOLDER of the root the backend was built with,
except `"INBOX"` (any letter case), which is the root itself. So `DemoBackend(DEMO_ROOT)` serves the
demo inbox as `"INBOX"`, and `DemoBackend(Path("demo/attacks"))` serves `"ours"` or `"cyb3rmik3"`.
Only `*.eml` files directly inside a folder are messages; other files and subfolders are ignored.
A folder name that would leave the root is treated as missing.

UIDs are positions (1..n) in file name order, UIDVALIDITY is always 1, and a message's arrival date
is the date of its `Date` header (a message without a usable one counts as `date.min`, so only an
uncut listing shows it). Nothing here depends on today's date.
"""
import re
from datetime import date
from email.parser import BytesHeaderParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import NamedTuple

from ..model import BackendError, FolderState, NewMessages, RawHeaders

DEMO_ROOT = Path(__file__).resolve().parents[3] / "demo" / "inbox"
DEMO_AUTHSERV_ID = "mx.example.net"
INBOX = "INBOX"
CATEGORY_HEADER = "X-Demo-Category"
_HEADER_END = re.compile(rb"\r?\n\r?\n")


class _Entry(NamedTuple):
    uid: str
    path: Path
    headers: bytes
    arrived: date
    category: str


def _header_block(raw: bytes) -> bytes:
    match = _HEADER_END.search(raw)
    return raw[: match.end()] if match else raw


def _arrival(message) -> date:
    try:
        return parsedate_to_datetime(message["Date"]).date()
    except (TypeError, ValueError):
        return date.min


class DemoBackend:
    name = "demo"

    def __init__(self, root: Path):
        self._root = Path(root).resolve()

    def __enter__(self) -> "DemoBackend":
        return self

    def __exit__(self, *exc_info) -> None:
        return None

    def folder_state(self, folder: str) -> FolderState | None:
        folder_dir = self._folder_dir(folder)
        if folder_dir is None:
            return None
        return FolderState(uidvalidity=1, uidnext=len(self._files(folder_dir)) + 1)

    def list_new(self, folder: str, *, after_uid: int | None, since: date, limit: int) -> NewMessages:
        entries = self._entries(folder)
        if after_uid is not None:
            matched = [entry for entry in entries if int(entry.uid) > after_uid]
        else:
            matched = [entry for entry in entries if entry.arrived >= since]
        newest = sorted(matched, key=lambda entry: int(entry.uid), reverse=True)[: max(limit, 0)]
        items = [RawHeaders(entry.uid, frozenset(), entry.headers) for entry in newest]
        return NewMessages(items=items, total=len(matched))

    def fetch_raw(self, folder: str, uids: list[str]) -> dict[str, bytes]:
        by_uid = {entry.uid: entry for entry in self._entries(folder)}
        return {uid: by_uid[uid].path.read_bytes() for uid in uids if uid in by_uid}

    def category_uids(self, folder: str, category: str) -> set[str] | None:
        wanted = category.strip().lower()
        return {entry.uid for entry in self._entries(folder) if entry.category == wanted}

    def file_names(self, folder: str) -> dict[str, str]:
        """uid -> file name, so a caller that holds a ref can tell which sample file it is."""
        return {entry.uid: entry.path.name for entry in self._entries(folder)}

    def _folder_dir(self, folder: str) -> Path | None:
        if folder.upper() == INBOX:
            return self._root
        if not folder:
            return None
        candidate = (self._root / folder).resolve()
        if candidate == self._root or not candidate.is_relative_to(self._root):
            return None
        return candidate if candidate.is_dir() else None

    @staticmethod
    def _files(folder_dir: Path) -> list[Path]:
        return sorted(
            (path for path in folder_dir.iterdir() if path.is_file() and path.suffix.lower() == ".eml"),
            key=lambda path: path.name,
        )

    def _entries(self, folder: str) -> list[_Entry]:
        folder_dir = self._folder_dir(folder)
        if folder_dir is None:
            raise BackendError("folder_missing", f"no such demo folder: {folder}")
        entries = []
        for position, path in enumerate(self._files(folder_dir), start=1):
            headers = _header_block(path.read_bytes())
            message = BytesHeaderParser().parsebytes(headers)
            category = (message[CATEGORY_HEADER] or "").strip().lower()
            entries.append(_Entry(str(position), path, headers, _arrival(message), category))
        return entries
