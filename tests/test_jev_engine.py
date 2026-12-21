import http.client
import json
import socket
import ssl
import unittest
from pathlib import Path
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import jev_engine
from mail_that_matters.jev_engine import JevClient, JevError

QUESTIONS = {"a": {"type": "noul", "instructions": "Does `excerpt` ask for something?"}}
STATE = {"sender_domain": "example.com", "subject": "Hello", "excerpt": "Please reply."}


def answer(**noul) -> bytes:
    return json.dumps({"model": "jev-1.16.0", "answers": {k: {"type": "noul", "noul": v} for k, v in noul.items()},
                       "usage": {"input_tokens": 10, "output_tokens": 1}}).encode()


class FakeResponse:
    def __init__(self, status: int, body: bytes):
        self.status = status
        self._body = body

    def read(self, *args) -> bytes:
        return self._body


class FakeConnection:
    """Records `(method, host, path, headers, body)` and replays one scripted outcome: `(status, body)` or an
    exception to raise from the request."""

    def __init__(self, host: str, outcome, log: list):
        self.host, self.outcome, self.log, self.closed = host, outcome, log, False

    def request(self, method, path, body=None, headers=None):
        self.log.append((method, self.host, path, dict(headers or {}), body))
        if isinstance(self.outcome, BaseException):
            raise self.outcome

    def getresponse(self):
        return FakeResponse(*self.outcome)

    def close(self):
        self.closed = True


class Rig:
    """A client wired to a scripted fake: one outcome per connection, in order."""

    def __init__(self, *outcomes, key="k", **kwargs):
        self.outcomes = list(outcomes)
        self.log: list = []
        self.connections: list[FakeConnection] = []
        self.sleeps: list = []
        self.client = JevClient(key, sleep=self.sleeps.append, connection_factory=self.connect, **kwargs)

    def connect(self, host, timeout):
        conn = FakeConnection(host, self.outcomes.pop(0), self.log)
        self.connections.append(conn)
        return conn

    def ask(self, questions=None):
        return self.client.ask(STATE, questions or QUESTIONS)


class AskTest(unittest.TestCase):
    def test_ask_posts_to_typesafe_with_bearer_and_model(self):
        rig = Rig((200, answer(a=0.5)), key="k")
        rig.ask()
        (method, host, path, headers, body), = rig.log
        self.assertEqual((method, host, path), ("POST", "api.typesafe.ai", "/v1/systemone"))
        self.assertEqual(headers["Authorization"], "Bearer k")
        self.assertEqual(headers["Content-Type"], "application/json")
        sent = json.loads(body)
        self.assertEqual(sent["model"], "jev-1.16.0")
        self.assertEqual((sent["state"], sent["questions"]), (STATE, QUESTIONS))

    def test_openrouter_key_goes_to_openrouter(self):
        rig = Rig((200, answer(a=0.5)), key="sk-or-x")
        rig.ask()
        (method, host, path, headers, body), = rig.log
        self.assertEqual((method, host, path), ("POST", "openrouter.ai", "/api/v1/systemone"))
        self.assertEqual(headers["Authorization"], "Bearer sk-or-x")

    def test_service_for_key(self):
        self.assertEqual(jev_engine.service_for_key("sk-or-abc"), "openrouter")
        self.assertEqual(jev_engine.service_for_key("anything-else"), "typesafe")
        self.assertEqual(jev_engine.service_for_key(""), "typesafe")

    def test_the_hosts_are_the_two_fixed_ones(self):
        self.assertEqual(jev_engine.SERVICES, {"typesafe": ("api.typesafe.ai", "/v1/systemone"),
                                               "openrouter": ("openrouter.ai", "/api/v1/systemone")})
        self.assertEqual(jev_engine.MODEL, "jev-1.16.0")

    def test_returns_noul_per_question(self):
        body = json.dumps({"answers": {"a": {"type": "noul", "noul": 0.93}}}).encode()
        self.assertEqual(Rig((200, body)).ask(), {"a": 0.93})

    def test_several_questions_come_back_by_name_and_extra_answers_are_ignored(self):
        questions = {"a": {}, "b": {}}
        result = Rig((200, answer(a=0, b=1, extra=0.4))).ask(questions)
        self.assertEqual(result, {"a": 0.0, "b": 1.0})
        self.assertTrue(all(isinstance(v, float) for v in result.values()))

    def test_one_connection_per_call_and_it_is_closed(self):
        rig = Rig((200, answer(a=0.1)), (200, answer(a=0.2)))
        rig.ask()
        rig.ask()
        self.assertEqual(len(rig.connections), 2)
        self.assertTrue(all(c.closed for c in rig.connections))

    def test_the_connection_is_closed_after_a_failure_too(self):
        rig = Rig((401, b"{}"))
        with self.assertRaises(JevError):
            rig.ask()
        self.assertTrue(rig.connections[0].closed)


class LastUsageTest(unittest.TestCase):
    def test_last_usage_is_the_usage_of_the_last_successful_answer(self):
        rig = Rig((200, answer(a=0.5)), (200, json.dumps({"answers": {"a": {"noul": 0.1}}}).encode()))
        self.assertIsNone(rig.client.last_usage)
        rig.ask()
        self.assertEqual(rig.client.last_usage, {"input_tokens": 10, "output_tokens": 1})
        rig.ask()  # this answer has no usage
        self.assertIsNone(rig.client.last_usage)

    def test_a_usage_that_is_not_a_dict_is_none(self):
        body = json.dumps({"answers": {"a": {"noul": 0.1}}, "usage": [1]}).encode()
        rig = Rig((200, body))
        rig.ask()
        self.assertIsNone(rig.client.last_usage)

    def test_a_failed_call_clears_it(self):
        rig = Rig((200, answer(a=0.5)), (500, b""))
        rig.ask()
        with self.assertRaises(JevError):
            rig.ask()
        self.assertIsNone(rig.client.last_usage)

    def test_openrouter_extras_in_usage_are_kept_as_they_come(self):
        body = json.dumps({"answers": {"a": {"noul": 0.1}}, "usage": {"input_tokens": 5, "cost": 0.001}}).encode()
        rig = Rig((200, body), key="sk-or-x")
        rig.ask()
        self.assertEqual(rig.client.last_usage["input_tokens"], 5)

    def test_the_engine_never_logs_or_prints(self):
        source = Path(jev_engine.__file__).read_text(encoding="utf-8")
        for word in ("print(", "logging", "logger", "stderr", "stdout"):
            self.assertNotIn(word, source)


class FailureTest(unittest.TestCase):
    def code(self, rig) -> str:
        with self.assertRaises(JevError) as caught:
            rig.ask()
        return caught.exception.code

    def test_401_raises_key_refused(self):
        rig = Rig((401, b'{"detail": "bad key"}'))
        self.assertEqual(self.code(rig), "key_refused")
        self.assertEqual(rig.sleeps, [])
        self.assertEqual(len(rig.log), 1)

    def test_429_retries_twice_then_rate_limited(self):
        rig = Rig((429, b""), (429, b""), (429, b""))
        self.assertEqual(self.code(rig), "rate_limited")
        self.assertEqual(rig.sleeps, [1, 2])
        self.assertEqual(len(rig.log), 3)

    def test_529_then_200_succeeds(self):
        rig = Rig((529, b""), (200, answer(a=0.7)))
        self.assertEqual(rig.ask(), {"a": 0.7})
        self.assertEqual(rig.sleeps, [1])
        self.assertEqual(len(rig.log), 2)

    def test_529_twice_then_200_succeeds_on_the_last_try(self):
        rig = Rig((529, b""), (429, b""), (200, answer(a=0.2)))
        self.assertEqual(rig.ask(), {"a": 0.2})
        self.assertEqual(rig.sleeps, [1, 2])

    def test_retries_can_be_changed(self):
        rig = Rig((429, b""), key="k", retries=0)
        self.assertEqual(self.code(rig), "rate_limited")
        self.assertEqual(rig.sleeps, [])

    def test_timeout_raises_timeout(self):
        for error in (TimeoutError("slow"), socket.timeout("slow")):
            with self.subTest(error=error):
                self.assertEqual(self.code(Rig(error)), "timeout")

    def test_a_timeout_while_reading_the_answer_is_a_timeout(self):
        class Slow(FakeConnection):
            def getresponse(self):
                raise TimeoutError("slow")

        client = JevClient("k", sleep=lambda s: None, connection_factory=lambda host, timeout: Slow(host, (0, b""), []))
        with self.assertRaises(JevError) as caught:
            client.ask(STATE, QUESTIONS)
        self.assertEqual(caught.exception.code, "timeout")

    def test_connection_problems_raise_network(self):
        for error in (ConnectionResetError("reset"), OSError("down"), ssl.SSLError("tls"),
                      http.client.RemoteDisconnected("gone")):
            with self.subTest(error=error):
                self.assertEqual(self.code(Rig(error)), "network")

    def test_402_and_403_stop_the_pass_like_401(self):
        for status in (401, 402, 403):
            with self.subTest(status=status):
                rig = Rig((status, b"{}"))
                self.assertEqual(self.code(rig), "key_refused")
                self.assertEqual((rig.sleeps, len(rig.log)), ([], 1))

    def test_other_statuses(self):
        for status, code in ((400, "bad_request"), (413, "bad_request"), (415, "bad_request"),
                             (422, "bad_request"), (500, "network"), (502, "network"), (301, "network")):
            with self.subTest(status=status):
                self.assertEqual(self.code(Rig((status, b"{}"))), code)

    def test_missing_answer_raises_bad_answer(self):
        self.assertEqual(self.code(Rig((200, answer(other=0.5)))), "bad_answer")

    def test_noul_outside_0_1_raises_bad_answer(self):
        for value in (1.5, -0.1, 2, -1):
            with self.subTest(value=value):
                self.assertEqual(self.code(Rig((200, answer(a=value)))), "bad_answer")

    def test_a_noul_that_is_not_a_number_raises_bad_answer(self):
        for noul in ("0.5", None, True, [0.5], {"v": 1}, float("nan")):
            with self.subTest(noul=noul):
                self.assertEqual(self.code(Rig((200, answer(a=noul)))), "bad_answer")

    def test_a_body_that_is_not_the_expected_shape_raises_bad_answer(self):
        for body in (b"not json", b"", b"[]", b'{"answers": []}', b'{"answers": {"a": 0.5}}', b'{"answers": {"a": {}}}',
                     b'{"model": "x"}', b"\xff\xfe"):
            with self.subTest(body=body):
                self.assertEqual(self.code(Rig((200, body))), "bad_answer")

    def test_an_error_never_carries_the_response_text_or_the_key(self):
        secret = "SECRET-RESPONSE-TEXT"
        for status, body in ((400, secret.encode()), (401, secret.encode()), (500, secret.encode()),
                             (429, secret.encode()), (200, secret.encode()),
                             (200, json.dumps({"answers": {"a": {"noul": secret}}}).encode())):
            with self.subTest(status=status), self.assertRaises(JevError) as caught:
                Rig((status, body), (status, body), (status, body), key="sk-or-key-value").ask()
            text = " ".join([str(caught.exception), repr(caught.exception), *map(str, caught.exception.args)])
            self.assertNotIn(secret, text)
            self.assertNotIn("key-value", text)

    def test_an_error_from_the_connection_does_not_leak_its_text(self):
        with self.assertRaises(JevError) as caught:
            Rig(OSError("host=10.1.2.3 token=abc")).ask()
        self.assertNotIn("10.1.2.3", str(caught.exception))

    def test_a_header_that_cannot_be_sent_is_a_bad_request(self):
        with self.assertRaises(JevError) as caught:
            Rig(ValueError("Invalid header value"), key="bad\nkey").ask()
        self.assertEqual(caught.exception.code, "bad_request")

    def test_error_codes_are_the_known_ones(self):
        self.assertEqual(JevError("timeout").code, "timeout")
        with self.assertRaises(ValueError):
            JevError("made_up")


class DefaultConnectionTest(unittest.TestCase):
    def test_the_real_connection_is_tls_to_the_fixed_host_with_the_default_verifying_context(self):
        response = FakeResponse(200, answer(a=0.4))
        with mock.patch.object(http.client, "HTTPSConnection") as connection:
            connection.return_value.getresponse.return_value = response
            self.assertEqual(JevClient("sk-or-x", timeout=7.0).ask(STATE, QUESTIONS), {"a": 0.4})
        self.assertEqual(connection.call_args, mock.call("openrouter.ai", timeout=7.0))
        connection.return_value.close.assert_called_once_with()

    def test_the_default_context_of_the_standard_library_checks_certificate_and_host(self):
        context = http.client.HTTPSConnection("openrouter.ai")._context  # what the engine's call gets
        self.assertEqual((context.verify_mode, context.check_hostname), (ssl.CERT_REQUIRED, True))

    def test_the_engine_reads_no_proxy_variable(self):
        source = Path(jev_engine.__file__).read_text(encoding="utf-8").lower()
        for word in ("proxy", "environ", "getenv"):
            self.assertNotIn(word, source)


if __name__ == "__main__":
    unittest.main()
