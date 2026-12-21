import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests import SCRIPTS

from mail_that_matters import matching, packs
from mail_that_matters.packs import Pack, PackError

MTM = str(SCRIPTS / "mtm.py")


def mtm(home: str, *args):
    env = dict(os.environ, MAIL_THAT_MATTERS_HOME=home)
    proc = subprocess.run([sys.executable, "-I", MTM, *args], capture_output=True,
                          text=True, encoding="utf-8", env=env)
    return proc.returncode, json.loads(proc.stdout)


def good_pack(**overrides) -> dict:
    data = {
        "name": "sample", "version": 1, "description": "A sample pack.", "category": "test",
        "brands": [{"name": "Example Bank", "domains": ["example.com"]}],
        "rules": [{"id": "late", "weight": 4, "from_domains": ["example.com"],
                   "subject_any": ["payment late"], "body_any": []}],
        "examples": {
            "match": [{"from": "a@example.com", "subject": f"Payment late {n}", "body": "", "rule": "late"}
                      for n in range(3)],
            "ignore": [{"from": "a@example.org", "subject": "Hello", "body": ""} for _ in range(2)],
        },
    }
    data.update(overrides)
    return data


def load_dict(data: dict, filename: str = "sample.json") -> Pack:
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / filename).write_text(json.dumps(data), encoding="utf-8")
        return packs.load_all(Path(tmp))[data["name"]]


def invalid_message(data: dict, filename: str = "sample.json") -> str:
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / filename).write_text(json.dumps(data), encoding="utf-8")
        with unittest.TestCase().assertRaises(PackError) as ctx:
            packs.load_all(Path(tmp))
    return str(ctx.exception)


class ShippedPacksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.all = packs.load_all()

    def test_packs_dir_exists(self):
        self.assertTrue(packs.PACKS_DIR.is_dir())
        self.assertTrue((packs.PACKS_DIR / "SCHEMA.md").is_file())

    def test_all_shipped_packs_valid(self):
        self.assertEqual(set(self.all), {"google-ads", "brasil", "essenciais"})
        for name, pack in self.all.items():
            self.assertTrue(pack.rules, name)
            self.assertGreaterEqual(len(pack.examples["match"]), 3, name)
            self.assertGreaterEqual(len(pack.examples["ignore"]), 2, name)

    def test_shipped_pack_examples_pass(self):
        for pack in self.all.values():
            self.assertEqual(packs.run_examples(pack), [], pack.name)

    def test_schema_md_example_is_a_valid_pack(self):
        text = (packs.PACKS_DIR / "SCHEMA.md").read_text(encoding="utf-8")
        block = text.split("```json\n", 1)[1].split("```", 1)[0]
        pack = packs.parse_pack(json.loads(block), "my-shop.json")
        self.assertEqual(packs.run_examples(pack), [])

    def test_shipped_packs_stay_generic(self):
        text = " ".join(path.read_text(encoding="utf-8")
                        for path in packs.PACKS_DIR.glob("*")).lower()
        self.assertIsNone(re.search(r"\b[a-z]:[\\/]", text))
        allowed = ("example.com", "example.org", "example.net", "google.com", "gmail.com", "gov.br")
        allowed_suffixes = (".example.com", ".example.org", ".example.net", ".google.com", ".gov.br")
        for domain in re.findall(r"[a-z0-9._%+-]+@([a-z0-9.-]+\.[a-z]{2,})", text):
            self.assertTrue(domain in allowed or domain.endswith(allowed_suffixes), domain)

    def test_google_ads_core_rules(self):
        pack = self.all["google-ads"]
        sender = "Google Ads <ads-noreply@google.com>"
        self.assertIn("payment-declined", packs.match(pack, sender, "Your payment was declined", ""))
        self.assertIn("account-suspended", packs.match(pack, sender, "Account suspended", ""))
        self.assertEqual(packs.match(pack, "ads@example.com", "Your payment was declined", ""), [])

    def test_brasil_boleto_pt(self):
        pack = self.all["brasil"]
        self.assertIn("boleto", packs.match(pack, "cobranca@example.com", "Seu boleto vence amanhã", ""))
        self.assertIn("boleto", packs.match(pack, "cobranca@example.com", "Boletos em aberto", ""))

    def test_brasil_gov_br_matches_subdomain_by_domain(self):
        pack = self.all["brasil"]
        rules = packs.match(pack, "Receita <no-reply@receita.fazenda.gov.br>", "Aviso", "")
        self.assertIn("gov-br", rules)
        self.assertEqual(packs.match(pack, "x@evilgov.br", "Aviso", ""), [])
        self.assertEqual(packs.match(pack, "x@gov.br.example.com", "Aviso", ""), [])

    def test_brasil_declares_gov_br_brand(self):
        self.assertIn(("gov.br", ["gov.br"]), packs.brands([self.all["brasil"]]))


class InvalidPackTest(unittest.TestCase):
    def test_invalid_pack_names_field(self):
        data = good_pack()
        data["rules"][0]["weight"] = 9
        message = invalid_message(data)
        self.assertIn("sample.json", message)
        self.assertIn("rules[0].weight", message)

    def test_missing_name_names_field(self):
        data = good_pack()
        del data["name"]
        self.assertIn("'name'", invalid_message(data))

    def test_name_must_match_file(self):
        self.assertIn("file name", invalid_message(good_pack(), "other.json"))

    def test_rule_without_condition_is_refused(self):
        data = good_pack()
        data["rules"][0] = {"id": "all", "weight": 1}
        self.assertIn("rules[0]", invalid_message(data))

    def test_unknown_key_is_refused(self):
        data = good_pack()
        data["rules"][0]["subject_anny"] = ["x"]
        self.assertIn("subject_anny", invalid_message(data))

    def test_phrase_with_no_words_is_refused(self):
        data = good_pack()
        data["rules"][0]["subject_any"] = ["!!!"]
        self.assertIn("rules[0].subject_any[0]", invalid_message(data))

    def test_too_few_examples(self):
        data = good_pack()
        data["examples"]["match"] = data["examples"]["match"][:2]
        self.assertIn("examples.match", invalid_message(data))

    def test_example_rule_must_exist(self):
        data = good_pack()
        data["examples"]["match"][0]["rule"] = "nope"
        self.assertIn("examples.match[0].rule", invalid_message(data))

    def test_duplicate_rule_id(self):
        data = good_pack()
        data["rules"].append(dict(data["rules"][0]))
        self.assertIn("rules[1].id", invalid_message(data))

    def test_weight_must_be_a_whole_number(self):
        for weight in (True, 2.5, "3", 0):
            data = good_pack()
            data["rules"][0]["weight"] = weight
            self.assertIn("weight", invalid_message(data), weight)

    def test_single_label_domain_is_refused(self):
        data = good_pack()
        data["rules"][0]["from_domains"] = ["com"]
        self.assertIn("from_domains[0]", invalid_message(data))

    def test_not_json_names_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "broken.json").write_text("{nope", encoding="utf-8")
            with self.assertRaises(PackError) as ctx:
                packs.load_all(Path(tmp))
        self.assertIn("broken.json", str(ctx.exception))

    def test_missing_folder_is_an_error(self):
        with self.assertRaises(PackError):
            packs.load_all(Path(tempfile.gettempdir()) / "mtm-no-such-packs-folder")

    def test_good_pack_loads(self):
        pack = load_dict(good_pack())
        self.assertEqual(packs.run_examples(pack), [])

    def test_bom_file_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "sample.json").write_text(json.dumps(good_pack()), encoding="utf-8-sig")
            self.assertIn("sample", packs.load_all(Path(tmp)))


class MatchTest(unittest.TestCase):
    def setUp(self):
        self.pack = load_dict(good_pack(rules=[
            {"id": "late", "weight": 3, "subject_any": ["payment late", "pagamento atrasado"]},
            {"id": "pix", "weight": 2, "subject_any": ["pix"]},
            {"id": "body", "weight": 1, "from_domains": ["example.com"], "body_any": ["wire transfer"]},
        ], examples={
            "match": [{"from": "a@example.org", "subject": "Payment late", "rule": "late"}] * 3,
            "ignore": [{"from": "a@example.org", "subject": "Hello"}] * 2,
        }))

    def match(self, sender="a@example.org", subject="", body=""):
        return packs.match(self.pack, sender, subject, body)

    def test_match_without_accents(self):
        self.assertEqual(self.match(subject="PAGAMENTO ATRASADO"), ["late"])
        self.assertEqual(self.match(subject="Pagamento atrasádo"), ["late"])

    def test_pix_does_not_match_pixel(self):
        self.assertEqual(self.match(subject="Pixel 9 launch"), [])
        self.assertEqual(self.match(subject="Pix recebido!"), ["pix"])
        self.assertEqual(self.match(subject="chave-pix"), ["pix"])

    def test_phrase_is_a_contiguous_whole_word_sequence(self):
        self.assertEqual(self.match(subject="late payment"), [])
        self.assertEqual(self.match(subject="payment was late"), [])
        self.assertEqual(self.match(subject="prepayment late"), [])
        self.assertEqual(self.match(subject="Re: payment, late"), ["late"])

    def test_all_non_empty_fields_must_match(self):
        self.assertEqual(self.match(sender="a@example.com", body="wire transfer ready"), ["body"])
        self.assertEqual(self.match(sender="a@example.net", body="wire transfer ready"), [])
        self.assertEqual(self.match(sender="a@example.com", body="nothing"), [])

    def test_sender_forms(self):
        for sender in ("A@Example.COM", "Ann <a@example.com>", '"x@y.org" <a@sub.example.com>'):
            self.assertEqual(self.match(sender=sender, body="wire transfer"), ["body"], sender)

    def test_ambiguous_sender_never_matches_a_domain(self):
        self.assertEqual(self.match(sender="a@example.com, b@example.org", body="wire transfer"), [])
        self.assertEqual(self.match(sender="", body="wire transfer"), [])
        self.assertEqual(self.match(sender="not an address", body="wire transfer"), [])

    def test_invisible_characters_do_not_split_words(self):
        self.assertEqual(self.match(subject="p\u200bix"), ["pix"])
        self.assertEqual(self.match(subject="pay\u00adment late"), ["late"])

    def test_body_is_capped(self):
        padding = "x " * 100_000  # 200,000 characters
        self.assertEqual(self.match(sender="a@example.com", body=padding + "wire transfer"), [])
        self.assertEqual(self.match(sender="a@example.com", body=padding[:-20] + "wire transfer"), ["body"])

    def test_subject_is_capped(self):
        subject = "x " * 2048 + "pix"
        self.assertEqual(self.match(subject=subject), [])

    def test_garbage_never_raises(self):
        for value in (None, 5, b"x", "\ud800", "\x00" * 10, "\u202e" * 50, "﷽" * 1000):
            self.match(sender=value, subject=value, body=value)

    def test_hostile_input_is_fast(self):
        started = time.monotonic()
        self.match(sender="a@example.com", subject="payment " * 1000, body="payment " * 25_000)
        self.match(sender="a@example.com", subject="x", body="a" * 200_000)
        self.assertLess(time.monotonic() - started, 3.0)

    def test_expanding_characters_are_not_quadratic(self):
        # unicodedata.normalize alone needs 11 s for 200,000 of these (each expands to 18 characters)
        for char in ("\ufdfa", "\ufdfd", "\u00e9"):
            started = time.monotonic()
            self.match(sender="a@example.com", subject="x", body=char * 200_000)
            self.assertLess(time.monotonic() - started, 3.0, repr(char))

    def test_text_cut_inside_an_accent_pair_still_folds(self):
        text = "x" * 999 + "e\u0301" + "z " + "payment late"
        self.assertEqual(matching.tokens(text, 10_000)[0], "x" * 999 + "ez")
        self.assertEqual(self.match(subject="y" * 998 + " pagamento atrasa\u0301do"), ["late"])

    def test_many_repeated_first_words_stay_linear(self):
        phrases = [f"payment {n}" for n in range(100)]
        pack = load_dict(good_pack(rules=[{"id": "late", "weight": 1, "body_any": phrases}]))
        started = time.monotonic()
        self.assertEqual(packs.match(pack, "a@example.com", "", "payment " * 24_000), [])
        self.assertLess(time.monotonic() - started, 1.0)


class RunExamplesTest(unittest.TestCase):
    def test_failures_are_readable(self):
        data = good_pack()
        data["examples"]["match"][0]["subject"] = "Something else"
        data["examples"]["ignore"][0]["subject"] = "Payment late"
        data["examples"]["ignore"][0]["from"] = "z@example.com"
        failures = packs.run_examples(load_dict(data))
        self.assertEqual(len(failures), 2)
        self.assertIn("sample", failures[0])
        self.assertIn("late", failures[0])
        self.assertIn("ignore", failures[1])


class BrandsTest(unittest.TestCase):
    def test_brands_merge_without_duplicates(self):
        one = load_dict(good_pack())
        two = load_dict(good_pack(name="sample"))
        self.assertEqual(packs.brands([one, two]), [("Example Bank", ["example.com"])])


class PacksCommandTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name

    def test_list_shows_enabled_default(self):
        code, out = mtm(self.home, "packs", "list")
        self.assertEqual(code, 0)
        names = {item["name"]: item["enabled"] for item in out["packs"]}
        self.assertEqual(names, {"brasil": False, "essenciais": True, "google-ads": False})
        self.assertEqual(out["enabled"], ["essenciais"])

    def test_enable_and_disable_persist_in_config(self):
        code, out = mtm(self.home, "packs", "enable", "brasil")
        self.assertEqual((code, out["changed"]), (0, True))
        self.assertEqual(out["enabled"], ["essenciais", "brasil"])
        self.assertEqual(mtm(self.home, "packs", "enable", "brasil")[1]["changed"], False)
        code, out = mtm(self.home, "packs", "disable", "essenciais")
        self.assertEqual((code, out["enabled"]), (0, ["brasil"]))
        self.assertEqual(mtm(self.home, "packs", "list")[1]["enabled"], ["brasil"])

    def test_enable_unknown_pack_names_it(self):
        code, out = mtm(self.home, "packs", "enable", "nope")
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertIn("nope", out["error"]["message"])

    def test_packs_test_passes_on_shipped_packs(self):
        code, out = mtm(self.home, "packs", "test")
        self.assertEqual(code, 0)
        self.assertTrue(out["ok"])
        self.assertEqual(out["failures"], [])
        self.assertEqual(out["packs"], 3)


if __name__ == "__main__":
    unittest.main()
