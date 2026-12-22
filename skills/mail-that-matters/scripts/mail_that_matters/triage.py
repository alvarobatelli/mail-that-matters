"""Triage: read what is new in every account, drop what nobody needs, and hand over what matters.

Per account, inside its lock: open the engine; per folder: what was already read (`seen`), the newest
messages (headers only), stage 1 on the headers, then the whole message only for those that stay, then the
body check and the score. A failing account is reported and never stops the others. The memory is saved only
by the `commit` that `run_deferred` hands back, and only for the accounts whose folders were all read without an
error: the caller runs it once the output is out, so a run that dies before that reads the same mail again.
Messages from different accounts are grouped together.
"""
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

from . import analysis, grouping, handoff, jev_pass, seen
from .analysis import Settings
from .backends import open_backend
from .backends.demo import DemoBackend
from .config import Account, Config
from .handoff import DEFAULT_LIMIT
from .lock import LockTimeout, account_lock
from .messages import ReadError, error_message, known
from .model import BackendError, Candidate, FolderState, RawHeaders

MAX_NEW_PER_FOLDER = 500
BODY_BATCH = 50  # whole messages are fetched this many at a time, so memory stays small
CATEGORIES = ("promotions", "social")
_error_message = error_message  # the one place the account error sentences come from


@dataclass
class _Context:
    settings: Settings
    today: date
    demo: bool
    backend_factory: object
    demo_root: Path | None
    reread: bool = False  # read the last window again: the "show ignored" and "again" requests; remembers nothing

    def backend(self, acct: Account):
        if self.demo and self.demo_root is not None:
            return DemoBackend(self.demo_root)
        return self.backend_factory(acct)


@dataclass
class FolderRead:
    folder: str
    state: FolderState | None
    headers: list[RawHeaders]  # exactly what list_new returned, newest first (for `seen.record`)
    kept: list[Candidate] = field(default_factory=list)
    ignored: list[tuple[Candidate, str]] = field(default_factory=list)
    skipped: int | None = 0  # messages beyond the cap that were not read; None when the engine cannot tell
    renumbered: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class AccountRead:
    name: str
    folders: list[FolderRead] = field(default_factory=list)
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    ready: bool = False  # read to the end without an error: its memory may be saved once the output is out


def _error_code(exc: Exception) -> str:
    """The code a failure is reported under; never anything taken from the failure's own text."""
    if isinstance(exc, LockTimeout):
        return "account_busy"
    code = getattr(exc, "code", None) if isinstance(exc, (BackendError, ReadError)) else None
    return code if known(code) else "internal_error"


def _plan(ctx: _Context, name: str, folder: str, state: FolderState):
    """(read plan, memory, warnings). The demo reads everything and remembers nothing."""
    if ctx.demo:
        return seen.ReadPlan(None, date.min, False), None, []
    memory, warnings = seen.load(name, folder)
    plan = seen.plan_reread(memory, state, ctx.today) if ctx.reread else seen.plan_read(memory, state, ctx.today)
    return plan, memory, [f"{w}:{name}" for w in warnings]


def _unseen(items: list[RawHeaders], state: FolderState, memory, reread: bool = False) -> list[RawHeaders]:
    """An engine without UIDs cannot say "above the last one": skip what its memory already lists."""
    if state.uidvalidity is not None or memory is None or not memory.seen_ids or reread:
        return items
    listed = set(memory.seen_ids)
    return [item for item in items if seen.message_id(item.raw) not in listed]


def _categories(backend, folder: str, items: list[RawHeaders]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for name in CATEGORIES if items else ():
        for uid in backend.category_uids(folder, name) or ():  # None: the engine cannot tell
            found.setdefault(uid, set()).add(name)
    return found


def _classify(items: list[RawHeaders], backend, acct: Account, folder: str, ctx: _Context, result: FolderRead):
    """Stage 1 on the headers: fills `result.kept` and `result.ignored`."""
    cats = _categories(backend, folder, items)
    for item in items:
        c = analysis.new_candidate(acct.name, folder, item.uid, item.raw, item.flags, cats.get(item.uid, ()))
        analysis.check_headers(c, acct, ctx.settings)
        reason = analysis.stage1(c, ctx.settings)
        if reason:
            result.ignored.append((c, reason))
        else:
            result.kept.append(c)


def _read_bodies(backend, acct: Account, folder: str, ctx: _Context, kept: list[Candidate]) -> None:
    """The whole message, only for the ones that stayed, a few at a time; then body check and score."""
    for start in range(0, len(kept), BODY_BATCH):
        batch = kept[start:start + BODY_BATCH]
        wanted = [c.uid for c in batch if not c.unreadable]
        raws = backend.fetch_raw(folder, wanted) if wanted else {}
        for c in batch:
            analysis.analyse(c, raws.get(c.uid), acct, ctx.settings)


def _backlog(total: int | None, listed: int) -> tuple[int | None, list[str]]:
    """How many matching messages the cap left unread, and the warning when that cannot be known."""
    if total is not None:
        return max(total - listed, 0), []
    if listed >= MAX_NEW_PER_FOLDER:
        return None, ["backlog_unknown"]
    return 0, []


def _read_folder(backend, acct: Account, folder: str, ctx: _Context) -> FolderRead:
    state = backend.folder_state(folder)
    if state is None:
        raise BackendError("folder_missing")
    plan, memory, warnings = _plan(ctx, acct.name, folder, state)
    listing = backend.list_new(folder, after_uid=plan.after_uid, since=plan.since, limit=MAX_NEW_PER_FOLDER)
    skipped, more_warnings = _backlog(listing.total, len(listing.items))
    result = FolderRead(folder, state, listing.items, skipped=skipped, renumbered=plan.renumbered,
                        warnings=warnings + more_warnings)
    _classify(_unseen(listing.items, state, memory, ctx.reread), backend, acct, folder, ctx, result)
    _read_bodies(backend, acct, folder, ctx, result.kept)
    return result


def _commit(reads: list[AccountRead]) -> list[str]:
    """Save the memory of every account that was read to the end. Returns the names that could not be saved
    (the next run then reads their mail again)."""
    failed = []
    for read in reads:
        if not read.ready:
            continue
        try:
            for folder in read.folders:
                seen.record(read.name, folder.folder, folder.state, folder.headers)
        except Exception:
            failed.append(read.name)
    return failed


def _read_account(acct: Account, ctx: _Context) -> AccountRead:
    read = AccountRead(acct.name)
    try:
        with ExitStack() as stack:
            if not ctx.demo:
                stack.enter_context(account_lock(acct.name))
            with ctx.backend(acct) as backend:
                for folder in acct.folders:
                    read.folders.append(_read_folder(backend, acct, folder, ctx))
            read.ready = not ctx.demo and not ctx.reread  # the engine closed without an error
    except Exception as exc:
        if read.ready:  # the mail was read in full, so it is shown and its memory still saved
            read.warnings.append(f"account_close_failed:{acct.name}")
            return read
        return AccountRead(acct.name, error=_error_code(exc))
    return read


def _select(cfg: Config, names: list[str] | None, demo: bool) -> list[Account]:
    if demo:
        return [analysis.demo_account()]
    if not names:
        if not cfg.accounts:
            raise ReadError("no_accounts")
        return list(cfg.accounts.values())
    unknown = [name for name in names if name not in cfg.accounts]
    if unknown:
        raise ReadError("unknown_account")
    return [cfg.accounts[name] for name in dict.fromkeys(names)]


def _assemble(reads: list[AccountRead], settings: Settings, include_ignored: bool, limit: int,
              offset: int = 0, jev: dict | None = None) -> dict:
    cands: list[Candidate] = []
    ignored: list[tuple[Candidate, str]] = []
    errors, renumbered, warnings = [], [], list(settings.warnings)
    skipped: int | None = 0
    for read in reads:
        warnings += read.warnings
        if read.error:
            errors.append({"account": read.name, "code": read.error, "message": _error_message(read.error)})
        for folder in read.folders:
            cands += folder.kept
            ignored += folder.ignored
            warnings += folder.warnings
            if folder.renumbered:
                renumbered.append(f"{read.name}/{folder.folder}")
            skipped = None if skipped is None or folder.skipped is None else skipped + folder.skipped
    totals = {"new": len(cands) + len(ignored), "accounts": len(reads), "skipped_backlog": skipped}
    reasons = Counter(reason for _, reason in ignored)
    return handoff.level1(grouping.group(cands), reasons, errors, totals, limit,
                          ignored_items=ignored if include_ignored else None, offset=offset,
                          renumbered=renumbered, warnings=list(dict.fromkeys(warnings)), jev=jev)


def run_deferred(cfg: Config, *, accounts: list[str] | None = None, demo: bool = False,
                 include_ignored: bool = False, again: bool = False, today: date | None = None,
                 backend_factory=None, limit: int = DEFAULT_LIMIT, demo_root: Path | None = None,
                 jev_client_factory=None) -> tuple[dict, Callable[[], list[str]]]:
    """Triage every account (or the named ones). Returns the level 1 handoff and a `commit` that saves what
    was read and returns the names of the accounts it could not save. Call `commit` only after the handoff
    has been written out; a run that never commits reads the same mail again.

    `demo` reads the built-in sample mailbox (or `demo_root`) with no account, no password and no memory.
    `include_ignored` and `again` read the window of the last run that found something again, remember nothing
    (their `commit` does nothing) and, for `again`, show the lines that run left out. Raises ReadError
    (`no_accounts`, `unknown_account`).

    The optional Jev pass runs after the reads, before the grouping, for the accounts that turned it on;
    `jev_client_factory(key)` replaces its client (tests). With `include_ignored` or `again` it reads its cache
    only. It changes no memory: `commit` saves exactly what it would without Jev."""
    settings = analysis.load_settings(cfg, demo)
    ctx = _Context(settings, today or date.today(), demo, backend_factory or open_backend, demo_root,
                   reread=include_ignored or again)
    reads = [_read_account(acct, ctx) for acct in _select(cfg, accounts, demo)]
    jev = jev_pass.run(reads, cfg, reread=ctx.reread, client_factory=jev_client_factory)
    payload = _assemble(reads, settings, include_ignored, limit, limit if again else 0, jev)
    return payload, lambda: _commit(reads)


def run(cfg: Config, **kwargs) -> dict:
    """`run_deferred`, committed at once (for callers that need no output step): a save failure becomes the
    warning `seen_not_saved:<account>`."""
    payload, commit = run_deferred(cfg, **kwargs)
    failed = commit()
    for name in failed:
        payload["warnings"].append(f"seen_not_saved:{name}")
    return payload
