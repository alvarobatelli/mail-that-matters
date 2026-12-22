"""Values that are copied between modules must stay the same.

The Jev network engine is never imported here: a test that watches `sys.modules` after a triage would then fail.
Its values are read from its source text with `ast`, and only the one small function that picks the service is
compiled on its own.
"""
import ast
import importlib.util
import unittest
from pathlib import Path

from tests import ROOT, SCRIPTS
from tests.fakes.candidates import inline, scored

from mail_that_matters import commands_jev, handoff, jev_key, jev_pass, jev_payload, jev_policy, messages
from mail_that_matters.sender_check import SenderVerdict

PACKAGE = SCRIPTS / "mail_that_matters"
BENCH = ROOT / "bench" / "jev" / "run.py"


def source_tree(name: str) -> ast.Module:
    path = PACKAGE / f"{name}.py"
    if not path.is_file():
        raise unittest.SkipTest(f"{name}.py is not in this checkout")
    return ast.parse(path.read_text(encoding="utf-8"))


def top_level(tree: ast.Module, name: str) -> ast.AST:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
    raise AssertionError(f"{name} is not bound at module level")


def literal(node: ast.AST):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "frozenset":
        return frozenset(ast.literal_eval(node.args[0]))
    return ast.literal_eval(node)


def engine_service_for_key():
    """The engine's `service_for_key`, compiled alone with the prefix it reads. The module is not imported."""
    tree = source_tree("jev_engine")
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "service_for_key")
    namespace = {"_OPENROUTER_KEY_PREFIX": literal(top_level(tree, "_OPENROUTER_KEY_PREFIX"))}
    exec(compile(ast.Module([func], []), "jev_engine.py", "exec"), namespace)
    return namespace["service_for_key"]


class WithTheEngineTest(unittest.TestCase):
    def test_the_hosts_in_status_and_preview_are_the_engines(self):
        services = literal(top_level(source_tree("jev_engine"), "SERVICES"))
        self.assertEqual(jev_key.SERVICE_HOSTS, {name: host for name, (host, _path) in services.items()})

    def test_the_key_prefix_and_the_service_chosen_are_the_engines(self):
        service_for_key = engine_service_for_key()
        self.assertEqual(jev_key.OPENROUTER_PREFIX, literal(top_level(source_tree("jev_engine"), "_OPENROUTER_KEY_PREFIX")))
        for key in ("sk-or-abc", "sk-or-", "tsk_abc", "abc", "", "SK-OR-abc", " sk-or-abc", "xsk-or-abc"):
            self.assertEqual(jev_key.service_name(key), service_for_key(key), repr(key))

    def test_the_error_codes_are_the_same_in_the_engine_the_pass_and_the_command(self):
        engine = literal(top_level(source_tree("jev_engine"), "ERROR_CODES"))
        self.assertEqual(frozenset(commands_jev._ENGINE_ERRORS), engine)
        self.assertEqual(jev_pass._ERROR_CODES, engine)

    def test_every_error_code_has_a_message_and_so_does_the_catch_all(self):
        engine = literal(top_level(source_tree("jev_engine"), "ERROR_CODES"))
        for code in sorted(engine) + ["failed"]:
            self.assertIn(f"jev_{code}", messages.MESSAGES, code)


class WithThePolicyTest(unittest.TestCase):
    def test_the_group_line_lifts_with_the_policys_own_signal_names(self):
        self.assertEqual(handoff._LIFTING, (jev_policy.SIGNAL_PROBLEM_NOTICE, jev_policy.SIGNAL_ASKS_ACTION,
                                            jev_policy.SIGNAL_DEADLINE, jev_policy.SIGNAL_MAYBE_INSTRUCTIONS))
        self.assertNotIn(jev_policy.SIGNAL_AUTO_REPLY, handoff._LIFTING)  # it says something about one message
        source = (PACKAGE / "handoff.py").read_text(encoding="utf-8")
        self.assertNotIn('"jev:', source, "write the signal name once, in jev_policy")

    def test_the_questions_the_policy_reads_are_the_questions_the_payload_asks(self):
        read = {node.args[1].value for node in ast.walk(source_tree("jev_policy"))
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_p" and len(node.args) == 2
                and isinstance(node.args[1], ast.Constant)}
        asked = set(jev_payload.RESCUE_QUESTIONS) | set(jev_payload.REVIEW_QUESTIONS)
        self.assertEqual(read, asked)

    def test_the_test_request_repeats_the_payloads_question(self):
        ours = commands_jev._TEST_QUESTIONS["problem_notice"]
        theirs = jev_payload.RESCUE_QUESTIONS["problem_notice"]
        self.assertEqual((ours["type"], ours["instructions"]), (theirs["type"], theirs["instructions"]))


def load_bench():
    spec = importlib.util.spec_from_file_location("jev_bench_run", BENCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def candidate(status="verified"):
    c = inline({"From": "Sam <sam@example.org>", "Subject": "Hello", "Message-ID": "<m1@example.org>"}, uid="1")
    scored(c)
    c.score = 0
    c.verdict = SenderVerdict(status, [])
    return c


class WithTheBenchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bench = load_bench()

    def test_the_names_and_sizes_copied_into_the_bench_are_the_payloads(self):
        self.assertEqual(self.bench.package_problems(jev_payload), [])

    def test_the_bench_says_so_when_a_name_or_a_size_drifts(self):
        class Fake:
            RESCUE_QUESTIONS = {"problem_notice": {}, "other": {}}
            REVIEW_QUESTIONS = {name: {} for name in self.bench.REVIEW_NAMES[:-1]}
            EXCERPT_CHARS = jev_payload.EXCERPT_CHARS + 1

        problems = self.bench.package_problems(Fake)
        self.assertEqual(len(problems), 3)
        self.assertTrue(any("RESCUE_NAMES" in p for p in problems))
        self.assertTrue(any("REVIEW_NAMES" in p for p in problems))
        self.assertTrue(any("EXCERPT_CHARS" in p for p in problems))

    def test_the_state_keys_the_bench_expects_are_the_ones_the_payload_builds(self):
        c = inline({"From": "Sam <sam@example.org>", "Subject": "Hello", "To": "me@example.org",
                    "Message-ID": "<m1@example.org>"}, uid="1")
        self.assertEqual(set(jev_payload.rescue_state(c, "no_reply")), self.bench.STATE_KEYS["rescue"])
        self.assertEqual(set(jev_payload.review_state(c, "me@example.org")), self.bench.STATE_KEYS["review"])

    def test_the_bench_decides_like_the_policy_on_and_around_every_line(self):
        names = self.bench.RESCUE_NAMES + self.bench.REVIEW_NAMES
        lines = {name: self.bench.THRESHOLDS[name] for name in names}
        for name, line in lines.items():
            for value in (0.0, line - 0.01, line, line + 0.01, 1.0):
                for others in (0.0, 1.0):
                    answers = {n: others for n in names}
                    answers[name] = value
                    self.assertEqual(self.decided_by_the_bench(answers), self.decided_by_the_policy(answers),
                                     f"{name}={value} others={others}")

    @staticmethod
    def results(case, answers):
        return [{"id": case["id"], "answers": answers, "error": None, "input_tokens": None}]

    def decided_by_the_bench(self, answers):
        rescue = {"id": "r", "kind": "rescue", "expect": {"problem_notice": False}}
        review = {"id": "v", "kind": "review", "expect": {"instructions_to_ai": False}, "promote": False}
        out = self.bench.decisions([rescue, review], self.results(rescue, answers) + self.results(review, answers))
        fired = lambda *buckets: any("v" in out[b] for b in buckets)  # noqa: E731
        return {"rescued": "r" in out["rescued_right"] + out["rescued_wrong"],
                "promoted": fired("promoted_right", "promoted_wrong"),
                "alert": fired("alerts_right", "alerts_wrong")}

    @staticmethod
    def decided_by_the_policy(answers):
        rescued, reviewed = candidate("verified"), candidate("verified")
        return {"rescued": jev_policy.apply_rescue(rescued, answers),
                "promoted": (jev_policy.apply_review(reviewed, answers), reviewed.jev_band == 1)[1],
                "alert": reviewed.verdict.status == "suspicious"}


if __name__ == "__main__":
    unittest.main()
