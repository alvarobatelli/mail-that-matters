"""An in-memory stand-in for an OS secret store, to prove where each secret really goes."""
import contextlib
from unittest import mock

from mail_that_matters import secrets_store


class FakeOsStore:
    """Entries by (service, account), the way the three real stores key them."""

    def __init__(self):
        self.items: dict[tuple[str, str], str] = {}

    def write(self, account, password, service=secrets_store.SERVICE) -> bool:
        self.items[(service, account)] = password
        return True

    def read(self, account, service=secrets_store.SERVICE):
        return self.items.get((service, account))

    def delete(self, account, service=secrets_store.SERVICE) -> bool:
        return self.items.pop((service, account), None) is not None

    @contextlib.contextmanager
    def active(self):
        """While this runs, `secrets_store` uses this store instead of the private-file fallback."""
        stores = {"fake": (self.write, self.read, self.delete)}
        with mock.patch.object(secrets_store, "_backend", lambda: "fake"), \
                mock.patch.dict(secrets_store._OS_STORES, stores):
            yield self
