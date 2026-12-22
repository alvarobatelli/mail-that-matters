import time
import unittest

from tests import SCRIPTS  # noqa: F401  (puts the scripts folder on sys.path)
from tests.fakes.candidates import demo, demo_raw, inline, make, scored

from mail_that_matters.grouping import Group, group
from mail_that_matters.jev_policy import REASON_INSTRUCTIONS, SIGNAL_PROBLEM_NOTICE
from mail_that_matters.sender_check import SenderVerdict


def notice(n: int, account: str = "a", sender: bytes = b"ads-account-noreply@google.com", **kwargs):
    """A copy of demo message 1 with its own Message-ID, scored as the orchestrator would."""
    raw = demo_raw(1).replace(b"demo-01@", f"demo-01-{n}@".encode()).replace(b"ads-account-noreply@google.com", sender)
    return scored(make(raw, account=account, uid=str(n), **kwargs))


def msg(headers: dict, **kwargs):
    return scored(inline(headers, **kwargs))


def verdict(c, status: str):
    c.verdict = SenderVerdict(status, [])
    return c


def sizes(groups):
    return sorted(g.count for g in groups)


class DuplicateTest(unittest.TestCase):
    def test_same_message_two_accounts_once(self):
        first = scored(demo(1, account="work"))
        second = scored(demo(1, account="home"))
        groups = group([first, second])
        self.assertEqual(len(groups), 1)
        self.assertEqual((groups[0].kind, groups[0].count, groups[0].accounts), ("duplicate", 2, 2))
        self.assertEqual(groups[0].members, [first, second])

    def test_forged_message_id_from_another_sender_stays_separate(self):
        real = scored(demo(1, account="work"))
        forged = scored(make(demo_raw(1).replace(b"ads-account-noreply@google.com", b"ads-account-noreply@g00gle.example.com"),
                             account="home"))
        groups = group([real, forged])
        self.assertEqual(len(groups), 2)
        self.assertEqual([g.kind for g in groups], ["single", "single"])

    def test_a_missing_or_unreadable_message_id_or_sender_never_merges(self):
        same = {"Message-ID": "<same@example.org>"}
        self.assertEqual(len(group([msg({"X": "1"}), msg({"X": "2"})])), 2)  # no Message-ID at all
        self.assertEqual(len(group([msg({**same, "From": "garbage"}), msg({**same, "From": "garbage"})])), 2)
        self.assertEqual(len(group([msg({**same, "Subject": "A"}), msg({**same, "Subject": "A"})])), 1)

    def test_a_suspicious_copy_is_not_folded_under_a_good_one(self):
        good = verdict(msg({"Message-ID": "<same@example.org>"}), "verified")
        bad = verdict(msg({"Message-ID": "<same@example.org>"}), "suspicious")
        self.assertEqual(len(group([good, bad])), 2)
        self.assertEqual(len(group([bad, good])), 2)
        other = verdict(msg({"Message-ID": "<same@example.org>"}), "suspicious")
        self.assertEqual(len(group([good, bad, other])), 2)


class RepeatedNoticeTest(unittest.TestCase):
    def test_twenty_notices_one_line(self):
        accounts = ["a", "b", "c"]
        cands = [notice(n, account=accounts[n % 3]) for n in range(20)]
        groups = group(cands)
        self.assertEqual(len(groups), 1)
        self.assertEqual((groups[0].count, groups[0].accounts, groups[0].kind), (20, 3, "repeated"))
        self.assertIs(groups[0].lead, cands[0])  # all the same score: the first one leads
        self.assertEqual(groups[0].members, cands)

    def test_a_suspicious_copy_is_not_folded_under_verified_notices(self):
        good = [verdict(notice(n), "verified") for n in range(19)]
        bad = verdict(notice(99), "suspicious")
        groups = group(good + [bad])
        self.assertEqual(sizes(groups), [1, 19])
        alone = next(g for g in groups if g.count == 1)
        self.assertIs(alone.lead, bad)
        self.assertEqual(alone.kind, "single")

    def test_a_different_verdict_status_is_a_different_line(self):
        cands = [verdict(notice(1), "verified"), verdict(notice(2), "unverified"), verdict(notice(3), "verified"),
                 notice(4)]
        self.assertEqual(sizes(group(cands)), [1, 1, 2])

    def test_other_domain_or_other_rule_is_another_line(self):
        other_domain = notice(1, sender=b"ads-account-noreply@ads.google.com")  # same organisation, other sender
        elsewhere = scored(make(demo_raw(1).replace(b"google.com", b"example.com")))  # no pack rule there
        declined = scored(make(demo_raw(1).replace(b"payment was declined", b"account has been suspended")))
        self.assertEqual(sizes(group([notice(2), other_domain])), [1, 1])
        self.assertEqual(sizes(group([notice(2), elsewhere, scored(demo(2))])), [1, 1, 1])
        self.assertEqual(sizes(group([notice(2), declined])), [1, 1])

    def test_different_senders_of_a_shared_domain_stay_separate(self):
        def boleto(sender: str, n: int):
            return msg({"From": f"X <{sender}>", "Message-ID": f"<b{n}@example.org>", "Subject": "Segunda via do boleto"})

        for one, two in (("a@gmail.com", "b@gmail.com"), ("a@outlook.com", "b@outlook.com"),
                         ("a@uol.com.br", "b@uol.com.br"), ("a@mail.gmail.com", "b@mail.gmail.com"),
                         ("a@bank1.example.co.za", "b@bank2.example.co.za"), ("a@bank1.example.co.za", "a@bank2.example.co.za")):
            with self.subTest(one=one, two=two):
                first, second = boleto(one, 1), boleto(two, 2)
                self.assertIn("pack:brasil/boleto", first.signals)
                self.assertEqual(sizes(group([first, second])), [1, 1])

    def test_the_same_sender_still_folds(self):
        for sender in ("a@gmail.com", "a@bank1.example.co.za", "A@Bank1.example.co.za"):
            with self.subTest(sender=sender):
                cands = [msg({"From": f"X <{sender}>", "Message-ID": f"<b{n}@example.org>",
                              "Subject": "Segunda via do boleto"}) for n in range(3)]
                self.assertEqual(sizes(group(cands)), [3])
        one_domain = [msg({"From": f"X <{who}@bank1.example.co.za>", "Message-ID": f"<c{n}@example.org>",
                           "Subject": "Boleto em aberto"}) for n, who in enumerate(("a", "b"))]
        self.assertEqual(sizes(group(one_domain)), [2])  # one company domain: the same sender

    def test_an_unreadable_sender_never_folds(self):
        cands = [msg({"From": "garbage", "Message-ID": f"<g{n}@example.org>", "Subject": "Segunda via do boleto"})
                 for n in range(3)]
        self.assertEqual(sizes(group(cands)), [1, 1, 1])

    def test_messages_without_a_pack_rule_are_not_folded_by_sender_alone(self):
        cands = [msg({"Message-ID": f"<{n}@example.org>", "Subject": f"Topic {n}"}) for n in range(5)]
        self.assertEqual(sizes(group(cands)), [1] * 5)


class ThreadTest(unittest.TestCase):
    def test_references_and_in_reply_to_join_across_accounts(self):
        root = msg({"Message-ID": "<root@example.org>", "Subject": "Plans"}, account="a")
        reply = msg({"Message-ID": "<r1@example.org>", "In-Reply-To": "<root@example.org>",
                     "Subject": "Totally different"}, account="b")
        deep = msg({"Message-ID": "<r2@example.org>", "References": "<root@example.org> <r1@example.org>",
                    "Subject": "Another"}, account="c")
        groups = group([reply, deep, root])
        self.assertEqual(len(groups), 1)
        self.assertEqual((groups[0].kind, groups[0].count, groups[0].accounts), ("thread", 3, 3))

    def test_replies_to_a_message_that_is_not_here_still_join(self):
        one = msg({"Message-ID": "<r1@example.org>", "In-Reply-To": "<gone@example.org>", "Subject": "A"})
        two = msg({"Message-ID": "<r2@example.org>", "References": "<gone@example.org>", "Subject": "B"})
        three = msg({"Message-ID": "<r3@example.org>", "In-Reply-To": "<other@example.org>", "Subject": "C"})
        self.assertEqual(sizes(group([one, two, three])), [1, 2])

    def test_a_reused_message_id_does_not_make_a_thread(self):
        one = msg({"Message-ID": "<same@example.org>", "From": "A <a@example.org>", "Subject": "One"})
        two = msg({"Message-ID": "<same@example.org>", "From": "B <b@example.net>", "Subject": "Two"})
        self.assertEqual(len(group([one, two])), 2)

    def test_a_suspicious_reply_does_not_join_a_good_thread(self):
        root = verdict(msg({"Message-ID": "<root@example.org>", "Subject": "Plans"}), "verified")
        fake = verdict(msg({"Message-ID": "<f@example.net>", "In-Reply-To": "<root@example.org>",
                            "Subject": "Re: Plans", "From": "Mallory <m@example.net>"}), "suspicious")
        self.assertEqual(len(group([root, fake])), 2)

    def test_subject_threading_needs_a_prefix_on_one_side_and_the_same_account(self):
        plain = msg({"Message-ID": "<p@example.org>", "Subject": "Lunch on Friday"}, account="a")
        for prefix in ("Re: ", "RE: ", "Fwd: ", "fw: ", "Res: ", "Enc: ", "AW: ", "RV: ", "Re: Re: Fwd: ", "re : "):
            with self.subTest(prefix=prefix):
                reply = msg({"Message-ID": "<q@example.org>", "Subject": prefix + "Lunch on Friday"}, account="a")
                self.assertEqual(len(group([plain, reply])), 1)
                self.assertEqual(len(group([reply, plain])), 1)
        other_account = msg({"Message-ID": "<q@example.org>", "Subject": "Re: Lunch on Friday"}, account="b")
        self.assertEqual(len(group([plain, other_account])), 2)
        again = msg({"Message-ID": "<r@example.org>", "Subject": "Lunch on Friday"}, account="a")
        self.assertEqual(len(group([plain, again])), 2)  # two plain subjects are two messages
        self.assertEqual(len(group([msg({"Subject": "Re:"}), msg({"Subject": "Re:"})])), 2)  # nothing left
        self.assertEqual(len(group([plain, msg({"Subject": "Reunion on Friday"})])), 2)

    def test_prefixed_messages_join_each_other_without_the_original(self):
        one = msg({"Message-ID": "<1@example.org>", "Subject": "Re: Budget"})
        two = msg({"Message-ID": "<2@example.org>", "Subject": "Fwd: budget!"})
        self.assertEqual(sizes(group([one, two])), [2])

    def test_the_other_unprefixed_messages_stay_apart(self):
        first = msg({"Message-ID": "<1@example.org>", "Subject": "Invoice"})
        second = msg({"Message-ID": "<2@example.org>", "Subject": "Invoice", "From": "Z <z@example.net>"})
        reply = msg({"Message-ID": "<3@example.org>", "Subject": "Re: Invoice"})
        self.assertEqual(sizes(group([first, second, reply])), [1, 2])


class GroupShapeTest(unittest.TestCase):
    def test_lead_is_the_highest_score_and_the_first_on_a_tie(self):
        low = notice(1)
        high = notice(2)
        high.score = low.score + 4
        tie = notice(3)
        tie.score = high.score
        groups = group([low, high, tie])
        self.assertEqual(len(groups), 1)
        self.assertIs(groups[0].lead, high)
        self.assertEqual(groups[0].members, [low, high, tie])  # input order, the lead included

    def test_every_candidate_lands_in_exactly_one_group_in_first_seen_order(self):
        cands = [notice(1), msg({"Subject": "Solo"}), notice(2), scored(demo(4)), scored(demo(2))]
        groups = group(cands)
        self.assertEqual([g.members[0] for g in groups], [cands[0], cands[1], cands[3], cands[4]])
        self.assertEqual(sum(g.count for g in groups), len(cands))
        self.assertEqual([g.kind for g in groups], ["repeated", "single", "single", "single"])
        self.assertIsInstance(groups[0], Group)

    def test_empty_and_single(self):
        self.assertEqual(group([]), [])
        only = scored(demo(1))
        self.assertEqual(group([only])[0].members, [only])


class HostileGroupingTest(unittest.TestCase):
    def test_garbage_headers_never_raise(self):
        cands = [msg({"Message-ID": "<<<>>>", "References": "<" * 3000, "In-Reply-To": ">" * 3000,
                      "Subject": "Re: " * 1000, "From": "<<@>>"}) for _ in range(3)]
        self.assertGreaterEqual(len(group(cands)), 1)

    def test_a_thousand_messages_with_huge_headers_are_fast(self):
        refs = " ".join(f"<r{n}@example.org>" for n in range(500))
        cands = [msg({"Message-ID": f"<m{n}@example.org>", "References": refs,
                      "Subject": ("Re: " * 800) + f"s{n % 7}"}) for n in range(300)]
        start = time.perf_counter()
        groups = group(cands)
        self.assertLess(time.perf_counter() - start, 1.0)
        self.assertEqual(sum(g.count for g in groups), 300)

    def test_a_long_chain_of_replies_is_one_thread_quickly(self):
        cands = [msg({"Message-ID": f"<m{n}@example.org>", "In-Reply-To": f"<m{n - 1}@example.org>",
                      "Subject": f"S{n}"}) for n in range(1, 2000)]
        start = time.perf_counter()
        groups = group(cands)
        self.assertLess(time.perf_counter() - start, 1.0)
        self.assertEqual(sizes(groups), [1999])


class JevFlaggedTest(unittest.TestCase):
    """What the optional Jev pass flags or rescues never merges lines: it may change a verdict or bring back a
    header-only notice, and neither may hide a ref or a local alert."""

    def thread(self):
        return (msg({"Message-ID": "<a@example.org>", "Subject": "Report"}, uid="1"),
                msg({"Message-ID": "<b@example.org>", "In-Reply-To": "<a@example.org>", "Subject": "Re: Report"},
                    uid="2"))

    def test_a_thread_is_one_line_without_jev(self):
        self.assertEqual(sizes(group(list(self.thread()))), [2])

    def test_a_message_jev_marked_suspicious_stays_alone(self):
        first, second = self.thread()
        first.verdict = SenderVerdict("suspicious", [REASON_INSTRUCTIONS])
        self.assertEqual(sizes(group([first, second])), [1, 1])

    def test_a_rescued_notice_stays_alone(self):
        first, second = self.thread()
        first.signals.append(SIGNAL_PROBLEM_NOTICE)
        self.assertEqual(sizes(group([first, second])), [1, 1])

    def test_other_jev_signals_do_not_matter_to_grouping(self):
        first, second = self.thread()
        first.signals += ["jev:asks_action", "jev:maybe_instructions", "jev:auto_reply"]
        first.jev_band = 1
        self.assertEqual(sizes(group([first, second])), [2])


class UnreadableTest(unittest.TestCase):
    def test_an_unreadable_message_never_joins_a_group(self):
        first = verdict(msg({"Subject": "Invoice", "Message-ID": "<a@example.org>"}), "verified")
        reply = verdict(msg({"Subject": "Re: Invoice", "In-Reply-To": "<a@example.org>",
                             "Message-ID": "<b@example.org>"}), "verified")
        reply.unreadable = True
        again = verdict(msg({"Subject": "Re: Invoice", "References": "<a@example.org>",
                             "Message-ID": "<c@example.org>"}), "verified")
        groups = group([first, reply, again])
        self.assertEqual(sizes(groups), [1, 2])
        alone = next(g for g in groups if reply in g.members)
        self.assertEqual(alone.members, [reply])


if __name__ == "__main__":
    unittest.main()
