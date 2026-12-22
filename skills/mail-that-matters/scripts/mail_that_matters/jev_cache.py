"""The answers Jev already gave, kept for 7 days so the same mail is never sent twice.

Each entry is the probabilities of one request, under the hash of the exact request: the state that would be sent
and its questions, the kind, the account, the model and the questions' version. The sender controls the
Message-ID, so it is not in the key: the same text gets the same answer, other text never inherits one. Only probabilities are stored: no address, subject, excerpt or text of any kind. The file
is `state_dir()/jev/cache.json`, written by replacing it whole under a lock after merging what another run wrote
meanwhile, so a run that dies leaves the old file. A file that is missing, unreadable or in the wrong shape counts as empty and is rewritten at the next save; a cache
problem is never a triage problem.
"""
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

from . import erase
from .lock import LockTimeout, account_lock
from .paths import state_dir

TTL_SECONDS = 7 * 24 * 3600
MAX_ENTRIES = 5000  # the newest are kept
MAX_FILE_BYTES = 2_000_000  # a bigger file is not ours: it is ignored
_SCHEMA = 1
LOCK_WAIT_SECONDS = 5.0


def cache_file() -> Path:
    return state_dir() / "jev" / "cache.json"


def entry_key(state: dict, questions: dict, kind: str, account: str, model: str, version: int) -> str:
    """The hash of the exact request (state and questions), the kind, the account, the model and the version."""
    request = json.dumps({"state": state, "questions": questions}, sort_keys=True, ensure_ascii=True)
    material = "\x1f".join((request, kind, account, model, str(version)))
    return hashlib.sha256(material.encode("utf-8", "replace")).hexdigest()


def _clean(answers) -> dict[str, float] | None:
    """The answers as a dict of numbers from 0 to 1, or None when they are anything else."""
    if not isinstance(answers, dict) or not answers:
        return None
    clean = {}
    for name, value in answers.items():
        if (not isinstance(name, str) or isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0 <= value <= 1):
            return None
        clean[name] = float(value)
    return clean


class Cache:
    """Answers by key, with the time each was stored. `load` never raises."""

    def __init__(self, entries: dict[str, tuple[float, dict[str, float]]] | None = None):
        self.entries = entries or {}
        self.changed = False

    @classmethod
    def load(cls, now: float) -> "Cache":
        """The file's entries younger than 7 days; an empty cache when the file is missing or broken."""
        path = cache_file()
        try:
            if erase.is_link(path.parent) or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
                return cls()
            data = json.loads(path.read_text(encoding="utf-8"))
            raw = data["entries"] if isinstance(data, dict) and data.get("schema") == _SCHEMA else None
            if not isinstance(raw, dict):
                return cls()
        except (OSError, ValueError, KeyError, RecursionError):
            return cls()
        entries = {}
        for key, item in raw.items():
            stored = item.get("t") if isinstance(item, dict) else None
            answers = _clean(item.get("a")) if isinstance(item, dict) else None
            if (isinstance(key, str) and answers is not None and isinstance(stored, (int, float))
                    and not isinstance(stored, bool) and math.isfinite(stored) and 0 <= now - stored <= TTL_SECONDS):
                entries[key] = (float(stored), answers)
        cache = cls(entries)
        cache.changed = len(entries) != len(raw)  # something old or broken was dropped: save without it
        return cache

    def get(self, key: str) -> dict[str, float] | None:
        found = self.entries.get(key)
        return dict(found[1]) if found else None

    def put(self, key: str, answers: dict[str, float], now: float) -> None:
        clean = _clean(answers)
        if clean is not None:
            self.entries[key] = (now, clean)
            self.changed = True

    def save(self, now: float) -> bool:
        """Merge the file as it is now (another run may have written it) with these entries, newest `t` per key,
        keep the newest MAX_ENTRIES and replace the file, all under a lock. False when it could not be written
        (the triage goes on; the caller says so, because `--again` then has no answers for these items)."""
        if not self.changed:
            return True
        tmp_name = None
        try:
            folder = cache_file().parent
            if erase.is_link(folder):
                return False
            folder.mkdir(mode=0o700, exist_ok=True)
            with account_lock("jevcache", timeout_s=LOCK_WAIT_SECONDS, lock_dir=state_dir() / "file-locks"):
                merged = dict(Cache.load(now).entries)
                for key, entry in self.entries.items():
                    if key not in merged or entry[0] >= merged[key][0]:
                        merged[key] = entry
                newest = sorted(merged.items(), key=lambda pair: pair[1][0], reverse=True)[:MAX_ENTRIES]
                data = json.dumps({"schema": _SCHEMA, "entries": {key: {"t": stored, "a": answers}
                                                                  for key, (stored, answers) in newest}},
                                  separators=(",", ":")).encode("utf-8")
                fd, tmp_name = tempfile.mkstemp(dir=folder, prefix="cache-", suffix=".tmp")
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, cache_file())
            self.changed = False
            return True
        except (OSError, LockTimeout, ValueError):
            if tmp_name and os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
            return False
