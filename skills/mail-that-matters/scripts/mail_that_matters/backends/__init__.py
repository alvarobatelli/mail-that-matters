"""Mail backends. `open_backend` picks one by the account's engine and imports it only when used."""
from typing import TYPE_CHECKING

from ..model import Backend, BackendError

if TYPE_CHECKING:
    from ..config import Account


def open_backend(account: "Account") -> Backend:
    engine = account.engine
    if engine == "demo":
        from .demo import DEMO_ROOT, DemoBackend

        return DemoBackend(DEMO_ROOT)
    if engine == "imap":
        from .imap import ImapBackend

        return ImapBackend(account)
    raise BackendError("unsupported_engine", f"unknown engine: {engine}")
