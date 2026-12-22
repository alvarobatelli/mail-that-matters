"""The Jev pass in the triage, with a fake client (no network, no engine connection)."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tests import SCRIPTS
from tests.fakes.engines import ME, FakeBackend

from mail_that_matters import handoff, jev_cache, jev_key, jev_pass, prefs, triage
from mail_that_matters.backends.demo import DEMO_AUTHSERV_ID, DEMO_ROOT, DemoBackend
from mail_that_matters.config import Account, Config
from mail_that_matters.jev_engine import JevError
from mail_that_matters.messages import error_message, t
from mail_that_matters.paths import state_dir

TODAY = date(2026, 3, 6)
DAY = 86400
AUTH = ("Authentication-Results: mx.example.net; spf=pass smtp.mailfrom={d}; dkim=pass header.d={d}; "
        "dmarc=pass header.from={d}\r\n")


def mail(subject, *, local="sam", domain="shop.example.com", verified=True, body="Hello.",
         extra=(), date_="Thu, 05 Mar 2026 09:14:00 +0000", message_id=None) -> bytes:
    """A synthetic message. `verified` adds an authentication header the account's server name matches."""
    head = AUTH.format(d=domain) if verified else ""
    head += f"From: X <{local}@{domain}>\r\nTo: Me <{ME}>\r\nSubject: {subject}\r\nDate: {date_}\r\n"
    head += f"Message-ID: <{message_id or subject.replace(' ', '-')}@mx.example.net>\r\n"
    head += "".join(f"{line}\r\n" for line in extra)
    return (head + "Content-Type: text/plain; charset=utf-8\r\n\r\n" + body).encode("utf-8")


def zeros(questions) -> dict:
    return {name: 0.0 for name in questions}


class FakeClient:
    """Records every call and answers from `answer(state, questions)` (zeros by default)."""

    def __init__(self, answer=None):
        self.calls: list[tuple[dict, dict]] = []
        self.answer = answer or (lambda state, questions: zeros(questions))
        self._lock = threading.Lock()

    def ask(self, state, questions):
        with self._lock:
            self.calls.append((state, questions))
        return self.answer(state, questions)

    def subjects(self) -> list[str]:
        return sorted(state["subject"] for state, _ in self.calls)

    def factory(self, key):
        return self


def on_subject(**by_subject):
    """An answer function: the listed answers for a subject, zeros for anything else."""
    def answer(state, questions):
        return {**zeros(questions), **by_subject.get(state["subject"], {})}
    return answer


class JevCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"MAIL_THAT_MATTERS_HOME": tmp.name, "MTM_JEV_KEY": "sk-test"})
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def config(jev=True) -> Config:
        acct = Account(name="work", email="demo@example.com", imap_host="imap.example.com",
                       authserv_ids=[DEMO_AUTHSERV_ID, "mx.example.net"], jev=jev)
        return Config(accounts={"work": acct}, packs=["google-ads", "brasil"])

    def triage(self, backend, client=None, *, jev=True, commit=False, **kwargs):
        """One triage of `backend`; without `commit` the memory stays empty, so the next run reads the same mail."""
        client = client or FakeClient()
        payload, save = triage.run_deferred(self.config(jev), today=TODAY, backend_factory=lambda acct: backend,
                                            jev_client_factory=client.factory, limit=kwargs.pop("limit", 200),
                                            **kwargs)
        if commit:
            save()
        return payload

    @staticmethod
    def demo():
        return DemoBackend(DEMO_ROOT)

    @staticmethod
    def refs(out) -> list[str]:
        return [item["ref"] for item in out["items"]]

    @staticmethod
    def many(count, prefix="Note") -> FakeBackend:
        return FakeBackend({"INBOX": {str(n): mail(f"{prefix} {n}", local=f"p{n}", verified=False)
                                      for n in range(1, count + 1)}})


class OffTest(JevCase):
    def test_off_is_identical_and_never_imports_engine(self):
        pkg = sys.modules["mail_that_matters"]
        patcher = mock.patch.dict(sys.modules)  # other test files import the engine: start from a clean table
        patcher.start()
        self.addCleanup(patcher.stop)
        sys.modules.pop("mail_that_matters.jev_engine", None)
        if hasattr(pkg, "jev_engine"):  # `from . import jev_engine` would find the attribute and skip the table
            saved = pkg.jev_engine
            delattr(pkg, "jev_engine")
            self.addCleanup(setattr, pkg, "jev_engine", saved)
        with mock.patch.object(jev_key, "load_key", side_effect=AssertionError("the key is not read when off")):
            out = self.triage(self.demo(), jev=False)
        self.assertEqual(out["jev"], {"status": "off"})
        self.assertNotIn("mail_that_matters.jev_engine", sys.modules)
        with mock.patch.object(jev_pass, "run", return_value=None):  # today's triage: no pass at all
            self.assertEqual(self.triage(self.demo(), jev=False), out)
        self.assertFalse((state_dir() / "jev").exists())

    def test_the_demo_command_never_imports_the_engine(self):
        code = ("import sys; from mail_that_matters import cli; cli.main(['triage', '--demo']); "
                "sys.stderr.write('ENGINE' if 'mail_that_matters.jev_engine' in sys.modules else 'clean')")
        done = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); {code}"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stderr.strip(), "clean", done.stderr)
        self.assertEqual(json.loads(done.stdout)["jev"], {"status": "off"})


class EligibilityTest(JevCase):
    ASKED = ["Transfer confirmation: 450.00 sent to Alex Morgan", "Verify your Google Ads account",
             "Your invoice is overdue", "Your order DEMO-7421 has shipped", "Your verification code"]

    def test_the_demo_asks_about_two_dropped_notices_and_three_low_score_kept_messages(self):
        client = FakeClient()
        out = self.triage(self.demo(), client)
        self.assertEqual(client.subjects(), sorted(self.ASKED))
        kinds = {state["subject"]: "rescue" if "dropped_because" in state else "review" for state, _ in client.calls}
        self.assertEqual(sorted(kinds.values()), ["rescue", "rescue", "review", "review", "review"])
        self.assertEqual(out["jev"], {"status": "ok", "asked": 5, "answered": 5, "rescued": 0, "promoted": 0})

    def test_only_no_reply_and_auto_from_verified_senders_are_rescued(self):
        backend = FakeBackend({"INBOX": {
            "1": mail("Payment failed", local="noreply"),
            "2": mail("Card expired", local="billing", extra=["Auto-Submitted: auto-generated"]),
            "3": mail("Unverified notice", local="noreply", verified=False),
            "4": mail("Weekly digest", extra=["List-Unsubscribe: <mailto:u@shop.example.com>"]),
            "5": mail("Big sale", local="deals"),
            "6": mail("Can you send the contract?", local="ana", verified=False),
        }}, categories={"promotions": {"5"}})
        client = FakeClient()
        out = self.triage(backend, client)
        self.assertEqual(out["ignored_summary"], {"no_reply": 2, "auto": 1, "newsletter": 1, "promotions": 1})
        self.assertEqual(client.subjects(), ["Can you send the contract?", "Card expired", "Payment failed"])
        reasons = {state["subject"]: state["dropped_because"] for state, _ in client.calls
                   if "dropped_because" in state}
        self.assertEqual(reasons, {"Payment failed": "sent from a no-reply address",
                                   "Card expired": "marked as an automatic message"})

    def test_band_0_and_the_other_drop_reasons_are_not_asked(self):
        client = FakeClient()
        self.triage(self.demo(), client)
        asked = set(client.subjects())
        for subject in ("Your invoice is ready", "Final notice: your ads account will be suspended",
                        "Re: Saturday plans", "Seu boleto vence amanhã"):
            self.assertNotIn(subject, asked)  # a score of 3 or more is band 0, suspicious or not
        self.assertFalse({"Weekend sale: 30% off everything", "Your weekly digest: 5 articles worth reading"} & asked)

    def test_social_and_preference_drops_are_not_asked(self):
        prefs.add_rule('ignore subject:"weekly summary"')
        backend = FakeBackend({"INBOX": {
            "1": mail("New follower", local="noreply"),
            "2": mail("Weekly summary", local="digest"),
            "3": mail("Payment failed", local="noreply"),
        }}, categories={"social": {"1"}})
        client = FakeClient()
        out = self.triage(backend, client)
        self.assertEqual(out["ignored_summary"], {"social": 1, "preference": 1, "no_reply": 1})
        self.assertEqual(client.subjects(), ["Payment failed"])  # social wins over no_reply; the person's rule wins

    def test_a_suspicious_low_score_message_is_asked_and_stays_suspicious(self):
        loud = FakeClient(lambda state, questions: {name: 1.0 for name in questions})
        out = self.triage(self.demo(), loud)
        item = next(i for i in out["items"] if i["subject"] == "Verify your Google Ads account")
        self.assertEqual(item["sender"]["status"], "suspicious")
        self.assertIn("jev:instructions_to_ai", item["sender"]["reasons"])
        self.assertTrue(len(item["sender"]["reasons"]) > 1)  # the local reasons are still there


class EffectTest(JevCase):
    SHIPPED = "Your order DEMO-7421 has shipped"

    def test_rescued_item_moves_from_ignored_to_items(self):
        before = self.triage(self.demo(), jev=False)
        client = FakeClient(on_subject(**{self.SHIPPED: {"problem_notice": 0.95}}))
        out = self.triage(self.demo(), client)
        self.assertEqual(before["ignored_summary"]["no_reply"], 2)
        self.assertEqual(out["ignored_summary"]["no_reply"], 1)
        self.assertEqual(out["totals"]["ignored"], before["totals"]["ignored"] - 1)
        self.assertEqual(out["totals"]["new"], before["totals"]["new"])
        self.assertIn("work:INBOX:7", self.refs(out))
        self.assertNotIn("work:INBOX:7", self.refs(before))
        item = next(i for i in out["items"] if i["ref"] == "work:INBOX:7")
        self.assertEqual((item["score"], item["signals"]), (0, ["jev:problem_notice"]))
        self.assertEqual(out["jev"], {"status": "ok", "asked": 5, "answered": 5, "rescued": 1, "promoted": 0})
        listed = self.triage(self.demo(), FakeClient(on_subject(**{self.SHIPPED: {"problem_notice": 0.95}})),
                             include_ignored=True, commit=False)
        self.assertNotIn("work:INBOX:7", [entry["ref"] for entry in listed["ignored"]])

    def test_a_request_to_the_person_is_promoted_with_its_deadline(self):
        backend = FakeBackend({"INBOX": {
            "1": mail("Can you sign by Friday?", local="ana", verified=False, date_="Mon, 02 Mar 2026 09:00:00 +0000"),
            "2": mail("Lunch menu", local="bob", verified=False, date_="Thu, 05 Mar 2026 09:00:00 +0000"),
        }})
        plain = self.refs(self.triage(backend, jev=False))
        self.assertEqual(plain, ["work:INBOX:2", "work:INBOX:1"])  # the newer one first, same band
        asks = {"asks_action": 0.9, "written_to_recipient": 0.8, "states_deadline": 0.9}
        out = self.triage(backend, FakeClient(on_subject(**{"Can you sign by Friday?": asks})))
        self.assertEqual(self.refs(out), ["work:INBOX:1", "work:INBOX:2"])
        self.assertEqual(out["items"][0]["signals"], ["jev:asks_action", "jev:deadline"])
        self.assertEqual(out["jev"]["promoted"], 1)

    def test_invariant_full_list_never_shrinks(self):
        """Even a service that answers 1.0 to everything can only add: no ref and no alert goes away."""
        without = self.triage(self.demo(), jev=False)
        loud = FakeClient(lambda state, questions: {name: 1.0 for name in questions})
        with_jev = self.triage(self.demo(), loud)
        by_ref = {item["ref"]: item for item in with_jev["items"]}
        self.assertTrue(set(self.refs(without)) <= set(by_ref))
        for item in without["items"]:
            now = by_ref[item["ref"]]
            self.assertTrue(set(item["signals"]) <= set(now["signals"]), item["ref"])
            self.assertEqual(item["score"], now["score"])
            if item["sender"]["status"] == "suspicious":
                self.assertEqual(now["sender"]["status"], "suspicious", item["ref"])
                self.assertTrue(set(item["sender"]["reasons"]) <= set(now["sender"]["reasons"]))
        top_before = [r for r in self.refs(without) if without["items"][self.refs(without).index(r)]["score"] >= 3]
        self.assertEqual([r for r in self.refs(with_jev) if r in top_before], top_before)  # band 0 keeps its order

    def test_a_promoted_message_that_is_not_the_lead_lifts_its_group(self):
        backend = FakeBackend({"INBOX": {
            "1": mail("Budget question", local="ana", verified=False, date_="Mon, 02 Mar 2026 09:00:00 +0000",
                      message_id="q1"),
            "2": mail("Re: Budget question", local="ana", verified=False, date_="Mon, 02 Mar 2026 10:00:00 +0000",
                      extra=["In-Reply-To: <q1@mx.example.net>"], message_id="q2"),
            "3": mail("Lunch menu", local="bob", verified=False, date_="Thu, 05 Mar 2026 09:00:00 +0000"),
        }})
        self.assertEqual(self.refs(self.triage(backend, jev=False)), ["work:INBOX:3", "work:INBOX:2"])
        promote = {"asks_action": 0.9, "written_to_recipient": 0.9}
        out = self.triage(backend, FakeClient(on_subject(**{"Budget question": promote})))
        first = out["items"][0]
        self.assertEqual((first["ref"], first["count"]), ("work:INBOX:2", 2))  # the lead is the newer reply...
        self.assertEqual(first["signals"], ["jev:asks_action"])  # ...and the group says why it was lifted
        self.assertEqual(self.refs(out), ["work:INBOX:2", "work:INBOX:3"])


class StatusTest(JevCase):
    def test_no_key_status_and_normal_list(self):
        client = FakeClient()
        with mock.patch.object(jev_key, "load_key", return_value=None):
            out = self.triage(self.demo(), client)
        self.assertEqual(out["jev"], {"status": "no_key", "asked": 0, "answered": 0, "rescued": 0, "promoted": 0,
                                      "message": error_message("jev_no_key")})
        self.assertEqual(client.calls, [])
        off = self.triage(self.demo(), jev=False)
        self.assertEqual({**out, "jev": None}, {**off, "jev": None})

    def test_key_refused_stops_after_first_401(self):
        def refuse(state, questions):
            raise JevError("key_refused")
        client = FakeClient(refuse)
        out = self.triage(self.many(30), client)
        self.assertEqual(out["jev"]["status"], "key_refused")
        self.assertEqual(out["jev"]["message"], error_message("jev_key_refused"))
        for lang in ("en", "pt"):  # the sentence says the key was refused or has no credit
            self.assertRegex(t("jev_key_refused", lang), r"(?i)cr[e\u00e9]dit")
        self.assertLessEqual(len(client.calls), jev_pass.WORKERS)  # what was already in flight, nothing more
        self.assertEqual((out["jev"]["answered"], out["jev"]["promoted"]), (0, 0))
        off = self.triage(self.many(30), jev=False)
        self.assertEqual(out["items"], off["items"])  # the normal list

    def test_partial_on_item_errors(self):
        def flaky(state, questions):
            if state["subject"].endswith(("1", "3")):
                raise JevError("timeout")
            if state["subject"] == "Note 2":
                return {**zeros(questions), "asks_action": 0.9, "written_to_recipient": 0.9}
            return zeros(questions)
        client = FakeClient(flaky)
        out = self.triage(self.many(5), client)
        self.assertEqual(out["jev"], {"status": "partial", "asked": 5, "answered": 3, "rescued": 0, "promoted": 1})
        by_subject = {item["subject"]: item for item in out["items"]}
        self.assertEqual(by_subject["Note 2"]["signals"], ["jev:asks_action"])
        for failed in ("Note 1", "Note 3"):
            self.assertEqual(by_subject[failed]["signals"], [])  # unchanged
        self.assertEqual(self.refs(out)[0], "work:INBOX:2")

    def test_an_unexpected_error_in_the_client_is_one_failed_item(self):
        def broken(state, questions):
            raise RuntimeError("boom")
        out = self.triage(self.many(3), FakeClient(broken))
        self.assertEqual(out["jev"], {"status": "partial", "asked": 3, "answered": 0, "rescued": 0, "promoted": 0})
        self.assertEqual(len(out["items"]), 3)

    def test_cap_200_and_budget(self):
        client = FakeClient()
        out = self.triage(self.many(250), client)
        self.assertEqual(len(client.calls), jev_pass.MAX_REQUESTS)
        self.assertEqual(out["jev"], {"status": "partial", "asked": 200, "answered": 200, "rescued": 0, "promoted": 0})
        client = FakeClient()
        with mock.patch.object(jev_pass, "PASS_SECONDS", 0.0):  # the time is up before the first request
            out = self.triage(self.many(5), client)
        self.assertEqual((client.calls, out["jev"]["status"]), ([], "partial"))

    def test_max_requests_is_the_one_the_preview_says(self):
        path = Path(jev_pass.__file__).with_name("commands_jev.py")
        self.assertIn(f"MAX_REQUESTS = {jev_pass.MAX_REQUESTS}\n", path.read_text(encoding="utf-8"))


class CacheTest(JevCase):
    def cache_path(self) -> Path:
        return state_dir() / "jev" / "cache.json"

    def test_second_run_uses_cache(self):
        first = FakeClient(on_subject(**{"Your order DEMO-7421 has shipped": {"problem_notice": 0.95}}))
        one = self.triage(self.demo(), first)
        second = FakeClient()
        two = self.triage(self.demo(), second)
        self.assertEqual((len(first.calls), second.calls), (5, []))
        self.assertEqual(one, two)  # the same list, the same order, the same summary
        text = self.cache_path().read_text(encoding="utf-8")
        for secret in ("DEMO-7421", "Alex Morgan", "shop.example.com", "demo@example.com", "verification"):
            self.assertNotIn(secret, text)
        entries = json.loads(text)["entries"]
        self.assertEqual(len(entries), 5)
        for entry in entries.values():
            self.assertEqual(set(entry), {"t", "a"})
            self.assertTrue(all(isinstance(v, float) for v in entry["a"].values()))

    def test_a_new_message_is_asked_and_the_old_ones_are_not(self):
        backend = self.many(3)
        self.triage(backend, FakeClient())
        backend.folders["INBOX"]["4"] = mail("Note 4", local="p4", verified=False)
        client = FakeClient()
        self.triage(backend, client)
        self.assertEqual(client.subjects(), ["Note 4"])

    def test_again_and_show_ignored_make_no_calls(self):
        loud = FakeClient(on_subject(**{"Your order DEMO-7421 has shipped": {"problem_notice": 0.95}}))
        first = self.triage(self.demo(), loud, commit=True, limit=4)
        self.assertEqual(len(loud.calls), 5)
        silent = FakeClient()
        shown = self.triage(self.demo(), silent, include_ignored=True, limit=4)
        again = self.triage(self.demo(), silent, again=True, limit=4)
        self.assertEqual(silent.calls, [])
        self.assertEqual(self.refs(shown), self.refs(first))
        full = self.triage(self.demo(), silent, include_ignored=True, limit=200)
        self.assertEqual(self.refs(first) + self.refs(again), self.refs(full))  # the same order, nothing lost
        self.assertEqual(silent.calls, [])
        self.assertEqual(shown["jev"], first["jev"])
        self.assertNotIn("work:INBOX:7", [e["ref"] for e in shown["ignored"]])

    def test_a_cache_only_run_that_misses_an_answer_is_partial_and_never_calls(self):
        client = FakeClient()
        out = self.triage(self.demo(), client, include_ignored=True)
        self.assertEqual((client.calls, out["jev"]["status"], out["jev"]["answered"]), ([], "partial", 0))

    def test_corrupt_cache_is_ignored(self):
        path = self.cache_path()
        path.parent.mkdir(parents=True)
        bad = ["{not json", "", "[]", "null", '{"schema": 99, "entries": {}}', '{"schema": 1, "entries": []}',
               '{"schema": 1, "entries": {"k": {"t": "x", "a": {"asks_action": "yes"}}}}',
               '{"schema": 1, "entries": {"k": 5}}', "\x00\x01\x02", "[" * 5000]
        for text in bad:
            path.write_text(text, encoding="utf-8")
            client = FakeClient()
            out = self.triage(self.demo(), client)
            self.assertEqual((len(client.calls), out["jev"]["status"]), (5, "ok"), repr(text[:20]))
            self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))["entries"]), 5, repr(text[:20]))
        path.write_bytes(b"\xff\xfe\x00bad bytes")
        self.assertEqual(self.triage(self.demo(), FakeClient())["jev"]["status"], "ok")

    def test_cache_that_cannot_be_written_is_not_an_error(self):
        with mock.patch.object(jev_cache.os, "replace", side_effect=OSError("disk full")):
            out = self.triage(self.demo())
        self.assertEqual(out["jev"]["status"], "ok")
        self.assertEqual([p for p in (state_dir() / "jev").glob("*")], [])  # and no temp file is left

    def test_cache_entries_older_than_7_days_are_dropped(self):
        self.triage(self.demo(), FakeClient())
        path = self.cache_path()
        for days, expected in ((6, 0), (8, 5)):
            data = json.loads(path.read_text(encoding="utf-8"))
            for entry in data["entries"].values():
                entry["t"] = time.time() - days * DAY
            path.write_text(json.dumps(data), encoding="utf-8")
            client = FakeClient()
            self.triage(self.demo(), client)
            self.assertEqual(len(client.calls), expected, days)
        stored = json.loads(path.read_text(encoding="utf-8"))["entries"]
        self.assertEqual(len(stored), 5)  # the stale ones were replaced, not kept beside the new ones

    def test_the_model_and_the_questions_version_are_part_of_the_key(self):
        c = self.demo_candidate()
        base = jev_cache.entry_key(c, "review", "jev-1.16.0", 1)
        self.assertNotEqual(base, jev_cache.entry_key(c, "review", "jev-2.0.0", 1))
        self.assertNotEqual(base, jev_cache.entry_key(c, "review", "jev-1.16.0", 2))
        self.assertNotEqual(base, jev_cache.entry_key(c, "rescue", "jev-1.16.0", 1))
        from tests.fakes.candidates import inline
        one, two = inline({"Message-ID": "<one@x.example>"}), inline({"Message-ID": "<two@x.example>"})
        self.assertNotEqual(jev_cache.entry_key(one, "review", "m", 1), jev_cache.entry_key(two, "review", "m", 1))

    @staticmethod
    def demo_candidate():
        from tests.fakes.candidates import demo
        return demo(3)

    def test_a_message_without_an_id_is_keyed_by_its_headers(self):
        from tests.fakes.candidates import inline
        one = inline({"Subject": "One"})
        two = inline({"Subject": "Two"})
        self.assertNotEqual(jev_cache.entry_key(one, "review", "m", 1), jev_cache.entry_key(two, "review", "m", 1))
        self.assertEqual(jev_cache.entry_key(one, "review", "m", 1), jev_cache.entry_key(inline({"Subject": "One"}),
                                                                                         "review", "m", 1))


class MemoryTest(JevCase):
    def test_memory_commit_unchanged_by_jev(self):
        self.triage(self.demo(), jev=False, commit=True)
        seen_file = state_dir() / "seen.json"
        without = seen_file.read_bytes()
        seen_file.unlink()
        loud = FakeClient(lambda state, questions: {name: 1.0 for name in questions})
        self.triage(self.demo(), loud, commit=True)
        self.assertTrue(loud.calls)
        self.assertEqual(seen_file.read_bytes(), without)


class HandoffGroupTest(unittest.TestCase):
    def test_group_band_is_the_best_of_its_members(self):
        from tests.fakes.candidates import inline, scored
        from mail_that_matters import grouping
        original = scored(inline({"Message-ID": "<a@example.org>", "Subject": "Plan"}, uid="1"))
        reply = scored(inline({"Message-ID": "<b@example.org>", "In-Reply-To": "<a@example.org>",
                               "Subject": "Re: Plan"}, uid="2"))
        original.score, reply.score, reply.signals = 0, 1, []
        group = grouping.group([original, reply])[0]
        self.assertIs(group.lead, reply)  # the higher score leads
        self.assertEqual(handoff._order_key(group)[0], 2)
        original.jev_band = 1  # Jev promoted the member that is not the lead
        self.assertEqual(handoff._order_key(group)[0], 1)
        self.assertEqual(handoff._signals(group), reply.signals)  # no Jev signal yet, so nothing is added
        original.signals.append("jev:asks_action")
        self.assertEqual(handoff._signals(group), reply.signals + ["jev:asks_action"])


if __name__ == "__main__":
    unittest.main()
