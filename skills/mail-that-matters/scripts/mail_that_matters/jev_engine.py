"""The network engine of the optional Jev pass: one POST to one of two fixed hosts, and nothing else.

Only this file and `imap_direct.py` may open a connection, and only this file may import `http.client`.
Its one network import is `http.client`: no `socket`, `ssl` or `imaplib` (the scoreboard refuses them here).
Without a context, `HTTPSConnection` uses the standard library's default one: TLS with the certificate and
the host name checked.
The scoreboard (`port_checks.jev_fixed_hosts`) reads this source and fails if a connection is opened to a
host that does not come from `SERVICES`, or if any request is not a POST. So the host table below is the
whole network surface: the configuration picks *which* of the two, never an address.

Errors carry a code and no text. A response body can echo the mail excerpt that was sent, and the key
travels in a header, so neither is ever put into a message.
"""
import http.client
import json
import time

MODEL = "jev-1.16.0"
SERVICES = {
    "typesafe": ("api.typesafe.ai", "/v1/systemone"),
    "openrouter": ("openrouter.ai", "/api/v1/systemone"),
}
ERROR_CODES = frozenset({"key_refused", "rate_limited", "timeout", "bad_request", "network", "bad_answer"})

_OPENROUTER_KEY_PREFIX = "sk-or-"
_BUSY = frozenset({429, 529})  # "try again later": both are retried with a growing wait
_KEY_STATUS = frozenset({401, 402, 403})  # refused key, no credit left, key not allowed: the pass stops
_MAX_ANSWER_BYTES = 1_000_000


def service_for_key(key: str) -> str:
    """A key that starts with `sk-or-` is an OpenRouter key; any other key goes to TypeSafe."""
    return "openrouter" if key.startswith(_OPENROUTER_KEY_PREFIX) else "typesafe"


class JevError(Exception):
    """A failed call. `code` is one of `ERROR_CODES`; the message is the code and never any response text."""

    def __init__(self, code: str):
        if code not in ERROR_CODES:
            raise ValueError(f"unknown Jev error code: {code}")
        super().__init__(code)
        self.code = code


class JevClient:
    """Asks the Jev service questions about one message state. A call keeps its own connection, so the client
    can be shared between threads; `last_usage` is the one shared field (the last call to finish wins, so it
    is exact only for one thread at a time).

    `last_usage`: the `usage` dict of the last successful answer (token counts), or None when the answer had
    none or the last call failed. It is for the bench to read; nothing logs it.

    `connection_factory(host, timeout)` returns an object with `request`, `getresponse` and `close` (a test
    double); without it the real TLS connection is used.
    """

    def __init__(self, key: str, *, timeout: float = 10.0, retries: int = 2, sleep=time.sleep,
                 connection_factory=None):
        self.service = service_for_key(key)
        self.timeout = timeout
        self.retries = retries
        self._key = key
        self._sleep = sleep
        self._factory = connection_factory
        self.last_usage: dict | None = None

    def ask(self, state: dict, questions: dict) -> dict[str, float]:
        """The `noul` value (the probability of "yes", 0 to 1) of each question, by name."""
        self.last_usage = None
        body = json.dumps({"model": MODEL, "state": state, "questions": questions}).encode("utf-8")
        for attempt in range(self.retries + 1):
            status, raw = self._post(body)
            if status == 200:
                values, self.last_usage = _parse_answer(raw, questions)
                return values
            if status in _BUSY:
                if attempt < self.retries:
                    self._sleep(2 ** attempt)  # 1 s, then 2 s
                    continue
                raise JevError("rate_limited")
            raise JevError(_code_for_status(status))
        raise JevError("rate_limited")  # unreachable with retries >= 0; keeps a negative value from returning None

    def _post(self, body: bytes) -> tuple[int, bytes]:
        path = SERVICES[self.service][1]
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        conn = None
        try:
            conn = self._connection()
            conn.request("POST", path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        except TimeoutError:  # socket.timeout is the same class since Python 3.10
            raise JevError("timeout") from None
        except (OSError, http.client.HTTPException):
            raise JevError("network") from None
        except ValueError:  # a key that cannot be sent as a header value
            raise JevError("bad_request") from None
        finally:
            if conn is not None:
                conn.close()

    def _connection(self):
        host = SERVICES[self.service][0]
        if self._factory is not None:
            return self._factory(host, self.timeout)
        return http.client.HTTPSConnection(host, timeout=self.timeout)


def _code_for_status(status: int) -> str:
    if status in _KEY_STATUS:
        return "key_refused"
    if 400 <= status < 500:
        return "bad_request"
    return "network"


def _parse_answer(raw: bytes, questions: dict) -> tuple[dict[str, float], dict | None]:
    if len(raw) > _MAX_ANSWER_BYTES:
        raise JevError("bad_answer")
    try:
        data = json.loads(raw)
    except ValueError:  # includes bytes that are not UTF-8
        raise JevError("bad_answer") from None
    answers = data.get("answers") if isinstance(data, dict) else None
    if not isinstance(answers, dict):
        raise JevError("bad_answer")
    values = {}
    for name in questions:
        item = answers.get(name)
        value = item.get("noul") if isinstance(item, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
            raise JevError("bad_answer")  # also catches NaN: it is in no range
        values[name] = float(value)
    usage = data.get("usage")
    return values, usage if isinstance(usage, dict) else None
