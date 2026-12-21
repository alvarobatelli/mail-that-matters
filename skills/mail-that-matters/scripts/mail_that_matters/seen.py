"""What each folder has already been read, so a run reads only what arrived since the last one.

The memory lives in `state_dir()/seen.json`, one entry per `"<account>/<folder>"` (split at the FIRST `/`: an
account name never holds one, a folder name may, as in `[Gmail]/Sent`). An engine with UIDs keeps the UIDVALIDITY
and the highest UID read; an engine without UIDs keeps the `Message-ID`s of what it read (at most 2000).

The file is only ever replaced whole, under a lock. It is also read as hostile input: a file or an entry that does
not parse, is too big or has the wrong types counts as no memory at all (warning `seen_reset`), and the next
`record` writes a clean one. Failing that way only ever means re-reading the last few days, never skipping mail.
"""
import json
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import islice

from .lock import LockTimeout, account_lock
from .model import FolderState, RawHeaders
from .names import is_usable_account_name, unusable_name_message
from .paths import state_dir

FIRST_RUN_DAYS = 3
MAX_SEEN_IDS = 2000
MAX_ID_CHARS = 998  # RFC 5322 line limit; a Message-ID longer than this is malformed
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_FOLDERS = 1000
MAX_KEY_CHARS = 1100
MAX_UID = 2**32 - 1  # UIDs and UIDVALIDITY are unsigned 32-bit numbers
MAX_HEADER_BYTES = 64 * 1024  # a message's headers are read only up to here
LOCK_WAIT_SECONDS = 10.0
RESET_WARNING = "seen_reset"
_SCHEMA = 1
_MESSAGE_ID_LINE = re.compile(rb"^message-id[ \t]*:([^\r\n]*(?:\r?\n[ \t][^\r\n]*)*)", re.I | re.M)
_HEADER_END = re.compile(rb"\r?\n\r?\n")
_MESSAGE_ID = re.compile(r"<[\x21-\x3b\x3d\x3f-\x7e]+>")  # printable ASCII, no spaces, no angle brackets inside


class SeenError(Exception):
    """The memory could not be saved (disk problem, or another run kept the file locked)."""


@dataclass
class FolderMemory:
    """`seen_ids` is only used by an engine without UIDs; it never holds more than MAX_SEEN_IDS."""

    uidvalidity: int | None
    last_uid: int | None
    seen_ids: list[str] = field(default_factory=list)
    prev_last_uid: int | None = None  # `last_uid` before the last run that found newer mail: where "again" starts


@dataclass(frozen=True)
class ReadPlan:
    """With `after_uid` the engine reads every UID above it and ignores `since`; `renumbered` means the
    stored numbers could not be trusted, so the window starts over."""

    after_uid: int | None
    since: date
    renumbered: bool


def _uint(value) -> int | None:
    """`value` when it is a real int from 1 to MAX_UID (a bool is not one), else None."""
    if type(value) is int and 1 <= value <= MAX_UID:
        return value
    return None


def _uid(text) -> int | None:
    if isinstance(text, str) and text.isascii() and text.isdecimal() and len(text) <= 10:
        return _uint(int(text))
    return None


def message_id(raw: bytes) -> str | None:
    """The `Message-ID` of a message from its header bytes, or None when it has none or it is malformed.

    Only the first such header counts; folded lines are joined; non-ASCII, control characters, spaces inside
    the id and anything longer than MAX_ID_CHARS make it malformed. Never raises.
    """
    try:
        head = bytes(raw[:MAX_HEADER_BYTES])
        end = _HEADER_END.search(head)
        found = _MESSAGE_ID_LINE.search(head[: end.start()] if end else head)
        if found is None:
            return None
        text = " ".join(found.group(1).decode("ascii").split())
        if len(text) > MAX_ID_CHARS or not _MESSAGE_ID.fullmatch(text):
            return None
        return text
    except Exception:
        return None


def _key(account: str, folder: str) -> str:
    return f"{account}/{folder}"


def _valid_key(key) -> bool:
    if not isinstance(key, str) or len(key) > MAX_KEY_CHARS:
        return False
    account, slash, folder = key.partition("/")
    return bool(slash) and bool(folder) and is_usable_account_name(account)


def _entry(raw) -> FolderMemory | None:
    """One stored entry, validated; None when anything about it is wrong."""
    if not isinstance(raw, dict):
        return None
    uidvalidity, last_uid, ids = raw.get("uidvalidity"), raw.get("last_uid"), raw.get("seen_ids", [])
    if uidvalidity is not None and _uint(uidvalidity) is None:
        return None
    if last_uid is not None and _uint(last_uid) is None:
        return None
    prev = raw.get("prev_last_uid")
    if prev is not None and _uint(prev) is None:
        return None
    if not isinstance(ids, list):
        return None
    tail = ids[-MAX_SEEN_IDS:]
    if not all(isinstance(item, str) and 0 < len(item) <= MAX_ID_CHARS for item in tail):
        return None
    return FolderMemory(uidvalidity, last_uid, list(tail), prev)


def _read_file() -> tuple[dict[str, FolderMemory], set[str], bool]:
    """(valid entries, keys of entries that were dropped, whether the whole file's CONTENT was unusable).

    A file that cannot be read at all (OSError other than "not found", e.g. a transient lock) raises: that says
    nothing about the content, and `record` must not overwrite what it could not read.
    """
    try:
        with open(state_dir() / "seen.json", "rb") as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        return {}, set(), False
    try:
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("too big")
        doc = json.loads(data.decode("utf-8"))
        folders = doc["folders"]
        if doc["schema"] != _SCHEMA or not isinstance(folders, dict) or len(folders) > MAX_FOLDERS:
            raise ValueError("wrong shape")
    except Exception:  # bad bytes, bad JSON, too deep, huge number, wrong shape: all the same to us
        return {}, set(), True
    entries: dict[str, FolderMemory] = {}
    dropped: set[str] = set()
    for key, raw in folders.items():
        memory = _entry(raw) if _valid_key(key) else None
        if memory is None:
            dropped.add(key)
        else:
            entries[key] = memory
    return entries, dropped, False


def load(account: str, folder: str) -> tuple[FolderMemory | None, list[str]]:
    """The memory of one folder and the warnings met on the way (`["seen_reset"]` when the file or this
    folder's entry was unusable). Never raises."""
    try:
        entries, dropped, file_bad = _read_file()
        key = _key(account, folder)
        warnings = [RESET_WARNING] if file_bad or key in dropped else []
        return entries.get(key), warnings
    except Exception:
        return None, [RESET_WARNING]


def plan_read(mem: FolderMemory | None, state: FolderState | None, today: date) -> ReadPlan:
    """What to read: everything above the last UID when the stored numbers still match the folder, else the
    last FIRST_RUN_DAYS days. When the numbers cannot be checked or look wrong, the window starts over."""
    since = today - timedelta(days=FIRST_RUN_DAYS)
    if mem is None or state is None or mem.last_uid is None:
        return ReadPlan(None, since, False)
    trusted = state.uidvalidity is not None and state.uidvalidity == mem.uidvalidity
    if trusted and (state.uidnext is None or state.uidnext > mem.last_uid):
        return ReadPlan(mem.last_uid, since, False)
    return ReadPlan(None, since, True)


def plan_reread(mem: FolderMemory | None, state: FolderState | None, today: date) -> ReadPlan:
    """The window of the last run that found newer mail, to read again (nothing is recorded): everything above
    the mark kept before that run, or the first-run window when there is no usable mark."""
    since = today - timedelta(days=FIRST_RUN_DAYS)
    if mem is None or state is None or mem.last_uid is None or mem.prev_last_uid is None:
        return ReadPlan(None, since, False)
    trusted = state.uidvalidity is not None and state.uidvalidity == mem.uidvalidity
    if trusted and mem.prev_last_uid < mem.last_uid:
        return ReadPlan(mem.prev_last_uid, since, False)
    return ReadPlan(None, since, False)


@contextmanager
def _locked():
    # A lock folder of its own: no account name can be the same lock.
    try:
        with account_lock("seen", timeout_s=LOCK_WAIT_SECONDS, lock_dir=state_dir() / "file-locks"):
            yield
    except LockTimeout:
        raise SeenError("The seen memory is in use by another run. Try again in a moment.") from None


def _encode(entries: dict[str, FolderMemory], keep_ids_of: str | None) -> bytes:
    folders = {
        key: {
            "uidvalidity": mem.uidvalidity,
            "last_uid": mem.last_uid,
            "prev_last_uid": mem.prev_last_uid,
            "seen_ids": mem.seen_ids if keep_ids_of in (None, key) else [],
        }
        for key, mem in entries.items()
    }
    return json.dumps({"schema": _SCHEMA, "folders": folders}, separators=(",", ":")).encode("utf-8")


def _write(entries: dict[str, FolderMemory], current: str) -> None:
    data = _encode(entries, None)
    if len(data) > MAX_FILE_BYTES:
        # Other folders lose their ids (re-reading costs only time). What is left always fits: one folder
        # holds at most 2 MB of ids and MAX_FOLDERS entries without ids take about 1.5 MB.
        data = _encode(entries, current)
    folder = state_dir()
    fd, tmp_name = tempfile.mkstemp(dir=folder, prefix="seen-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, folder / "seen.json")
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _updated(old: FolderMemory | None, state: FolderState, headers: list[RawHeaders]) -> FolderMemory:
    uidvalidity = _uint(state.uidvalidity)
    # Memory that plan_read called renumbered (UIDVALIDITY changed, or uidnext not above the stored maximum)
    # starts over, so the state heals with this run instead of keeping the old maximum for ever.
    renumbered = (old is not None and old.last_uid is not None and uidvalidity is not None
                  and state.uidnext is not None and state.uidnext <= old.last_uid)
    keep = old is not None and old.uidvalidity == uidvalidity and not renumbered
    base = old if keep else FolderMemory(uidvalidity, None)
    if uidvalidity is not None:  # the folder has UIDs: the highest one is all that is kept
        uids = [uid for uid in (_uid(item.uid) for item in headers) if uid is not None]
        newest = max([base.last_uid or 0, *uids]) or None
        moved = newest != base.last_uid  # a run that found nothing newer keeps the mark of the run that did
        return FolderMemory(uidvalidity, newest, [], base.last_uid if moved else base.prev_last_uid)
    # no usable UIDs: keep the Message-IDs; `headers` comes newest first, so the oldest are added first
    ids = dict.fromkeys(base.seen_ids)
    for item in reversed(headers):
        found = message_id(item.raw)
        if found is not None:
            ids.setdefault(found)
    return FolderMemory(None, None, list(ids)[-MAX_SEEN_IDS:])


def remembered(account: str) -> int:
    """How many folders of this account have a memory. Never raises (an unreadable file counts as none)."""
    try:
        entries, _dropped, _bad = _read_file()
        return sum(1 for key in entries if key.startswith(f"{account}/"))
    except Exception:
        return 0


def forget(account: str) -> int:
    """Delete the memory of every folder of one account (other accounts keep theirs); returns how many folders
    it held. The file is replaced whole, under the same lock as `record`, and left alone when there is nothing
    of this account in it. Raises SeenError when it cannot save."""
    if not is_usable_account_name(account):
        raise ValueError(unusable_name_message(account))
    prefix = f"{account}/"  # an account name never holds a slash, so this cannot match another account
    try:
        with _locked():
            entries, dropped, _bad = _read_file()
            mine = [key for key in entries if key.startswith(prefix)]
            if not mine and not any(key.startswith(prefix) for key in dropped):
                return 0
            for key in mine:
                del entries[key]
            _write(entries, "")
            return len(mine)
    except OSError as exc:
        raise SeenError(f"Could not save the seen memory: {exc}") from None


def record(account: str, folder: str, state: FolderState | None, headers: list[RawHeaders]) -> None:
    """Remember what this run read. Call it only after the account finished without an error: a run that
    failed halfway must leave the old memory alone, so the next run reads the same mail again.

    `headers` is what the backend returned, newest first. With UIDs, the highest UID read is kept (never
    lowered) and a changed UIDVALIDITY starts from nothing; without UIDs, the Message-IDs are kept.
    A folder that does not exist (`state` None) has nothing to remember. Raises SeenError when it cannot save.
    """
    if not is_usable_account_name(account):
        raise ValueError(unusable_name_message(account))
    if state is None:
        return
    key = _key(account, folder)
    try:
        with _locked():
            entries, _dropped, _bad = _read_file()
            entries[key] = _updated(entries.get(key), state, headers)
            _write(entries, key)
    except OSError as exc:
        raise SeenError(f"Could not save the seen memory: {exc}") from None
