"""A scripted mail engine and message builders for the triage and handoff tests."""
from email.message import EmailMessage

from mail_that_matters.config import Account, Config
from mail_that_matters.model import BackendError, FolderState, NewMessages, RawHeaders

ME = "me@example.com"


def raw_message(subject="Hello", sender="Sam <sam@example.org>", body="Hello.", **headers) -> bytes:
    """A plain message as bytes. Extra keyword headers use `_` for `-` (in_reply_to=...)."""
    full = {"From": sender, "To": f"Me <{ME}>", "Subject": subject, "Date": "Thu, 05 Mar 2026 09:14:00 +0000",
            **{name.replace("_", "-"): value for name, value in headers.items()}}
    head = "".join(f"{name}: {value}\r\n" for name, value in full.items())
    return (head + "Content-Type: text/plain; charset=utf-8\r\n\r\n" + body).encode("utf-8")


def with_attachment(name: str, content: bytes = b"data", body="See attached.", html=None) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "Sam <sam@example.org>", ME, "With a file"
    msg["Date"] = "Thu, 05 Mar 2026 09:14:00 +0000"
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    msg.add_attachment(content, maintype="application", subtype="pdf", filename=name)
    return msg.as_bytes()


class FakeBackend:
    """Folders of (uid, raw message). `total` overrides what list_new reports; `fail` names a step
    ("enter", "list", "fetch") that raises BackendError(`fail_code`, secret detail text)."""

    name = "fake"

    def __init__(self, folders, *, uidvalidity=7, total="honest", fail=None, fail_code="auth_failed",
                 categories=None):
        self.folders = {name: dict(items) for name, items in folders.items()}
        self.uidvalidity, self.total, self.fail, self.fail_code = uidvalidity, total, fail, fail_code
        self.categories = categories or {}
        self.fetched: list[str] = []

    def __enter__(self):
        self._maybe_fail("enter")
        return self

    def __exit__(self, *exc_info):
        return None

    def _maybe_fail(self, step):
        if self.fail == step:
            raise BackendError(self.fail_code, "SERVER-SAID: password hunter2 rejected")

    def folder_state(self, folder):
        if folder not in self.folders:
            return None
        highest = max((int(uid) for uid in self.folders[folder]), default=0)
        return FolderState(self.uidvalidity, highest + 1 if self.uidvalidity is not None else None)

    def list_new(self, folder, *, after_uid, since, limit):
        self._maybe_fail("list")
        entries = sorted(((int(uid), raw) for uid, raw in self.folders[folder].items()), reverse=True)
        if after_uid is not None:
            entries = [entry for entry in entries if entry[0] > after_uid]
        items = [RawHeaders(str(uid), frozenset(), raw.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n")
                 for uid, raw in entries[:limit]]
        total = len(entries) if self.total == "honest" else self.total
        return NewMessages(items, total)

    def fetch_raw(self, folder, uids):
        self._maybe_fail("fetch")
        self.fetched += list(uids)
        return {uid: self.folders[folder][uid] for uid in uids if uid in self.folders[folder]}

    def category_uids(self, folder, category):
        return self.categories.get(category)


def account(name="work", folders=("INBOX",)) -> Account:
    return Account(name=name, email=ME, imap_host="imap.example.com", folders=list(folders))


def config(*names, packs=("essenciais",)) -> Config:
    return Config(accounts={name: account(name) for name in names}, packs=list(packs))


def factory(**backends):
    return lambda acct: backends[acct.name]
