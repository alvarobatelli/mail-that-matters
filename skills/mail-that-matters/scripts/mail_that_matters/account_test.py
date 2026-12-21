"""Try an account and say what happened in plain words: the code, a sentence about it and what to do next."""
from .backends import open_backend
from .config import Account
from .messages import MESSAGES, known, lang, t
from .model import BackendError


def _probe(acct: Account, backend_factory) -> str | None:
    """None when the inbox can be read, else the error code. Never raises, never keeps the server's own words."""
    try:
        with backend_factory(acct) as backend:
            if backend.folder_state("INBOX") is None:
                return "folder_missing"
    except BackendError as exc:
        return exc.code if known(exc.code) else "internal_error"
    except Exception:
        return "internal_error"
    return None


def test_account(acct: Account, backend_factory=open_backend, language: str | None = None) -> dict:
    """Open the engine and look at the INBOX (read only). `{"account", "ok", "code", "message", "fix"}`.

    `message` and `fix` are fixed sentences in `language` (default: the one `lang()` finds); `fix` is None when
    there is nothing for the person to do.
    """
    language = language or lang(None)
    code = _probe(acct, backend_factory)
    if code is None:
        return {"account": acct.name, "ok": True, "code": None, "message": t("test_ok", language), "fix": None}
    fix_key = f"fix_{code}"
    fix = t(fix_key, language, name=acct.name) if fix_key in MESSAGES else None
    return {"account": acct.name, "ok": False, "code": code, "message": t(code, language), "fix": fix}
