"""The IMAP backend: reads a real mailbox through `imap_direct`, never changes it.

A session is a `with` block: the connection opens on entry and logs out on exit. Every folder is
opened read-only and every message is read with PEEK (both are done by `imap_direct`), so nothing is
marked as read. Every `ImapError` leaves this module as a `BackendError` with the same code.
"""
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date
from typing import TYPE_CHECKING

from .. import imap_direct, secrets_store
from ..imap_direct import ImapError
from ..model import BackendError, FolderState, NewMessages, RawHeaders

if TYPE_CHECKING:
    from ..config import Account

# Headers are fetched this many UIDs per command, so one command line never grows without bound.
FETCH_BATCH = 200
GMAIL_EXTENSION = "X-GM-EXT-1"
NO_PASSWORD_HINT = "no password is stored for account '{name}'; run accounts password-file to save one"


@contextmanager
def _as_backend_error():
    try:
        yield
    except ImapError as exc:
        raise BackendError(exc.code, exc.detail) from None


class ImapBackend:
    name = "imap"

    def __init__(
        self,
        account: "Account",
        password_getter: Callable[[str], str | None] = secrets_store.get_password,
        connect: Callable = imap_direct.connect,
    ):
        self._account = account
        self._password_getter = password_getter
        self._connect = connect
        self._conn = None

    def __enter__(self) -> "ImapBackend":
        account = self._account
        password = self._password_getter(account.name)
        if not password:
            raise BackendError("auth_failed", NO_PASSWORD_HINT.format(name=account.name))
        with _as_backend_error():
            self._conn = self._connect(account.imap_host, account.email, password, port=account.imap_port)
        return self

    def __exit__(self, *exc_info) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass  # the session is over either way; a failed goodbye is not worth hiding the real error

    def folder_state(self, folder: str) -> FolderState | None:
        with _as_backend_error():
            return imap_direct.select_readonly(self._connection(), folder)

    def list_new(self, folder: str, *, after_uid: int | None, since: date, limit: int) -> NewMessages:
        with _as_backend_error():
            conn = self._connection()
            state = self._open(folder)
            if after_uid is not None:
                # "UID n:*" answers with the last message when n is past the end, so do not ask then.
                if state.uidnext is not None and after_uid + 1 >= state.uidnext:
                    return NewMessages([], 0)
                found = imap_direct.search_uids(conn, min_uid=after_uid + 1)
                found = [uid for uid in found if uid > after_uid]
            else:
                found = imap_direct.search_uids(conn, since=since)
            newest = sorted(found, reverse=True)[: max(limit, 0)]
            return NewMessages(self._headers(newest), len(found))

    def fetch_raw(self, folder: str, uids: list[str]) -> dict[str, bytes]:
        with _as_backend_error():
            conn = self._connection()
            self._open(folder)
            messages = {}
            for uid in uids:
                if not str(uid).isdecimal():
                    continue
                found = imap_direct.fetch_message(conn, int(uid))
                if found is not None:
                    messages[uid] = found[0]
            return messages

    def category_uids(self, folder: str, category: str) -> set[str] | None:
        with _as_backend_error():
            conn = self._connection()
            if not imap_direct.has_capability(conn, GMAIL_EXTENSION):
                return None
            self._open(folder)
            found = imap_direct.search_uids(conn, gmail_raw=f"category:{category}")
            return {str(uid) for uid in found}

    def _connection(self):
        if self._conn is None:
            raise RuntimeError("ImapBackend is used inside a with block")
        return self._conn

    def _open(self, folder: str) -> FolderState:
        state = imap_direct.select_readonly(self._connection(), folder)
        if state is None:
            raise BackendError("folder_missing", f"no such folder: {folder}")
        return state

    def _headers(self, uids: list[int]) -> list[RawHeaders]:
        items: list[RawHeaders] = []
        for start in range(0, len(uids), FETCH_BATCH):
            items += imap_direct.fetch_headers(self._connection(), uids[start : start + FETCH_BATCH])
        return items
