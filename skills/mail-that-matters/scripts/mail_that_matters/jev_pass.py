"""The optional Jev pass: between the account reads and the grouping, outside every account lock.

For the accounts that turned it on, two kinds of question go to Jev (`jev_engine`, imported only here and only
when a key exists):
  rescue  an item stage 1 dropped as `no_reply` or `auto`, from a `verified` sender: is it a notice that needs
          action? Only its subject and domain go out (the body was never read).
  review  a kept item that is not in band 0 (score under 3; suspicious ones included, spec 5.1): does it ask
          the person to act, is it automatic, does it talk to an AI? The scrubbed excerpt goes out
          (`jev_payload`). An unreadable message has no text to send and is left out.
Answers become bands and signals through `jev_policy`, which only promotes or adds an alert. A rescued item moves
from `folder.ignored` to `folder.kept`. The memory (`seen`) is not touched here.

At most MAX_REQUESTS requests per run, WORKERS at a time, and no new request after PASS_SECONDS. A key the service
refuses (401, 402 or 403) stops the pass at once. An item whose request failed stays as it was and the status is
`partial`. Answers are cached (`jev_cache`); a "read again" run (`--again`, `--show-ignored`) reads that cache only
and never calls the service. A broken or missing cache is never an error.
"""
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass

from . import jev_cache, jev_key, jev_payload, jev_policy
from .messages import error_message
from .model import Candidate
from .signals import IMPORTANT_THRESHOLD

MAX_REQUESTS = 200  # `commands_jev.MAX_REQUESTS` (the preview's number) must be the same; a test compares them
WORKERS = 8
PASS_SECONDS = 60.0
RESCUE_REASONS = frozenset({"no_reply", "auto"})
_ERROR_CODES = frozenset({"key_refused", "rate_limited", "timeout", "bad_request", "network", "bad_answer"})


@dataclass
class _Job:
    kind: str  # "rescue" or "review"
    cand: Candidate
    folder: object  # the FolderRead it came from
    reason: str  # why stage 1 dropped it (rescue only)
    email: str  # the account's address (review only)
    state: dict | None = None  # what would be sent
    questions: dict | None = None
    key: str = ""  # the cache key
    answers: dict | None = None
    error: str | None = None
    asked: bool = False  # a request was made for it (or the cache answered)


def _rescuable(c: Candidate, reason: str) -> bool:
    return (reason in RESCUE_REASONS and not c.unreadable and c.verdict is not None
            and c.verdict.status == "verified")


def _reviewable(c: Candidate) -> bool:
    """Kept, readable and below band 0. A locally suspicious item is asked too (spec 5.1): the answer can only
    add a reason or a signal to it, never clear one."""
    return not c.unreadable and c.score < IMPORTANT_THRESHOLD


def _with_request(job: _Job) -> bool:
    """Build the request the job would send (it is also what the cache is keyed on). False when it cannot be
    built: the job keeps no state, is never asked, and counts as an item without an answer (`partial`)."""
    try:
        if job.kind == "rescue":
            job.state, job.questions = jev_payload.rescue_state(job.cand, job.reason), jev_payload.RESCUE_QUESTIONS
        else:
            job.state, job.questions = jev_payload.review_state(job.cand, job.email), jev_payload.REVIEW_QUESTIONS
    except Exception:
        return False
    return True


def _jobs(on: list) -> list[_Job]:
    """Rescue jobs first (a lost notice costs more than a missed promotion), then review jobs, in read order."""
    rescue, review = [], []
    for read, acct in on:
        for folder in read.folders:
            rescue += [_Job("rescue", c, folder, reason, acct.email) for c, reason in folder.ignored
                       if _rescuable(c, reason)]
            review += [_Job("review", c, folder, "", acct.email) for c in folder.kept if _reviewable(c)]
    jobs = rescue + review
    for job in jobs:
        _with_request(job)
    return jobs


def _ask(client, job: _Job) -> tuple[dict | None, str | None]:
    """(answers, None) or (None, error code). Never raises: one bad item must not stop the others."""
    try:
        answers = client.ask(job.state, job.questions)
        return (answers, None) if isinstance(answers, dict) else (None, "bad_answer")
    except Exception as exc:  # the engine's JevError carries a code; anything else is a failed call
        code = getattr(exc, "code", None)
        return None, code if code in _ERROR_CODES else "network"


def _dispatch(client, todo: list[_Job], deadline: float) -> bool:
    """Ask for `todo` with WORKERS in flight. Stops handing out work at the deadline or after a refused key.
    Fills `answers` or `error` of each job it asked. True when the key was refused."""
    refused = False
    queue = iter(todo)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        flying = {}
        while True:
            while len(flying) < WORKERS and not refused and time.monotonic() < deadline:
                job = next(queue, None)
                if job is None:
                    break
                job.asked = True
                flying[pool.submit(_ask, client, job)] = job
            if not flying:
                return refused
            done, _ = wait(flying, return_when=FIRST_COMPLETED)
            for future in done:
                job = flying.pop(future)
                job.answers, job.error = future.result()
                refused = refused or job.error == "key_refused"


def _move_rescued(rescued: list[_Job]) -> None:
    """A rescued item leaves `folder.ignored` for `folder.kept` (so `totals.new` is unchanged)."""
    by_folder: dict[int, list[_Job]] = {}
    for job in rescued:
        by_folder.setdefault(id(job.folder), []).append(job)
    for jobs in by_folder.values():
        folder = jobs[0].folder
        gone = {id(job.cand) for job in jobs}
        folder.ignored = [(c, reason) for c, reason in folder.ignored if id(c) not in gone]
        folder.kept += [job.cand for job in jobs]


def _apply(answered: list[_Job]) -> tuple[int, int]:
    """Let the policy read each answer. Returns (rescued, promoted)."""
    rescued, promoted = [], 0
    for job in answered:
        if job.kind == "rescue":
            if jev_policy.apply_rescue(job.cand, job.answers):
                rescued.append(job)
        else:
            jev_policy.apply_review(job.cand, job.answers)
            promoted += job.cand.jev_band == 1
    _move_rescued(rescued)
    return len(rescued), promoted


def _outcome(jobs: list[_Job], refused: bool) -> str:
    if refused:
        return "key_refused"
    return "ok" if all(job.answers is not None for job in jobs) else "partial"


def run(reads: list, cfg, *, reread: bool, client_factory=None, now: float | None = None) -> dict:
    """Run the pass over `reads` (the AccountRead list of the triage) and return the `jev_policy.summary`.
    Mutates candidates and moves rescued ones to `kept`. `client_factory(key)` builds the client (a test double
    in tests); `now` is epoch seconds (the cache's clock). Status: `off` (no account has Jev on), `no_key`,
    `key_refused` (the last two add a one-sentence `message` for the person), `partial` (an item failed, a cap or
    the time limit was reached, or a cache-only run missed an answer) or `ok`. `warning` is `cache_not_saved`
    when the answers could not be written to the cache (the triage itself is unaffected)."""
    on = [(read, cfg.accounts[read.name]) for read in reads
          if read.name in cfg.accounts and cfg.accounts[read.name].jev and not read.error]
    if not on:
        return {"status": "off"}  # exactly what the handoff says without the pass
    try:
        key = jev_key.load_key()
    except Exception:  # a secret store that cannot be read is no key
        key = None
    if key is None:
        return {**jev_policy.summary("no_key"), "message": error_message("jev_no_key")}
    from . import jev_engine  # the only place the engine loads: never without an account on and a key

    clock = time.time() if now is None else now
    cache = jev_cache.Cache.load(clock)
    jobs = _jobs(on)
    todo = []
    for job in (job for job in jobs if job.state is not None):
        job.key = jev_cache.entry_key(job.state, job.questions, job.kind, job.cand.account, jev_engine.MODEL,
                                      jev_payload.QUESTIONS_VERSION)
        job.answers = cache.get(job.key)
        job.asked = job.answers is not None
        if job.answers is None:
            todo.append(job)
    refused, saved = False, True
    if todo and not reread:
        client = (client_factory or jev_engine.JevClient)(key)
        refused = _dispatch(client, todo[:MAX_REQUESTS], time.monotonic() + PASS_SECONDS)
        for job in todo:
            if job.answers is not None:
                cache.put(job.key, job.answers, clock)
        saved = cache.save(clock)
    answered = [job for job in jobs if job.answers is not None]
    rescued, promoted = _apply(answered)
    status = _outcome(jobs, refused)
    result = jev_policy.summary(status, sum(job.asked for job in jobs), len(answered), rescued, promoted)
    if refused:
        result["message"] = error_message("jev_key_refused")
    if not saved:
        result["warning"] = "cache_not_saved"  # `--again` will not find these answers
    return result
