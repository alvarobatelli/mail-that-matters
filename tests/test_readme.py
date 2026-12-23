import json
import re
import subprocess
import sys
import unittest

from tests import ROOT

import mail_that_matters
from mail_that_matters import attacks

README = ROOT / "README.md"
CHANGELOG = ROOT / "CHANGELOG.md"
TRANSCRIPT = ROOT / "docs" / "demo-transcript.md"
PLUGIN = ROOT / ".claude-plugin" / "plugin.json"

# The directory checks for its own snippet, so this line stays exactly as they give it.
DIRECTORY_BADGE = (
    '<a href="https://www.claudeai.directory/launches/mail-that-matters" target="_blank" rel="noopener">'
    '<img src="https://www.claudeai.directory/badge/mail-that-matters" '
    'alt="mail-that-matters - Listed on Claude AI Directory" width="220" height="54" /></a>'
)
ZERO_DEPS_EN = "Zero dependencies: Python standard library only."
ZERO_DEPS_PT = "Zero dependências: só a biblioteca padrão do Python."


def readme() -> str:
    return README.read_text(encoding="utf-8")


def section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match, f"no '## {heading}' section"
    return match.group(1)


class ReadmeTest(unittest.TestCase):
    def test_readme_has_portuguese_section(self):
        portuguese = section(readme(), "Em português")
        self.assertGreater(len(portuguese.splitlines()), 8)
        self.assertLess(len(portuguese.splitlines()), 44, "the Portuguese section stays short")  # 40 + the Jev paragraph

    def test_readme_states_zero_dependencies(self):
        text = readme()
        lines = text.splitlines()
        self.assertIn(ZERO_DEPS_EN, lines[:8])  # title, banner, tagline, then this line
        self.assertIn(ZERO_DEPS_PT, section(text, "Em português").splitlines())

    def test_readme_score_matches_command(self):
        board = attacks.score()
        text = readme()
        match = re.search(r"^Attack battery: (\d+)/(\d+) passed \(deterministic layer, (\d{4}-\d{2}-\d{2})\)$",
                          text, re.M)
        self.assertIsNotNone(match, "the Attack battery line is missing or malformed")
        self.assertEqual((int(match.group(1)), int(match.group(2))), (board["passed"], board["total"]))
        gaps = re.search(r"^Known gaps: (\d+)/(\d+)\b", text, re.M)
        self.assertIsNotNone(gaps, "the Known gaps line is missing")
        self.assertEqual((int(gaps.group(1)), int(gaps.group(2))),
                         (board["known_gaps"]["passed"], board["known_gaps"]["total"]))
        self.assertIn("bench/attacks/known-gaps/", text)

    def test_readme_says_the_score_is_for_the_read_only_ai_port(self):
        text = readme()
        self.assertIn("The scoreboard covers the AI port", text)
        self.assertIn("is read-only", text)
        self.assertIn("flagged as suspicious, not removed", text)
        self.assertNotRegex(text.lower(), r"nothing (malicious|bad|harmful) can reach")

    def test_readme_credits_cyb3rmik3(self):
        text = readme()
        self.assertIn("cyb3rmik3/prompt-injection-email-samples", text)
        self.assertIn("https://github.com/cyb3rmik3/prompt-injection-email-samples", text)
        self.assertIn("MIT", section(text, "Credits"))

    def test_readme_has_ai_layer_line(self):
        match = re.search(r"^AI layer: (.+)$", readme(), re.M)
        self.assertIsNotNone(match)
        self.assertRegex(match.group(1), r"^(not yet measured|\d+ of \d+, Claude .+, \d{4}-\d{2}-\d{2})$")

    def test_readme_faq_cites_source_and_date(self):
        faq = section(readme(), "FAQ")
        entry = re.search(r"### Do Gmail app passwords still work after January 2027\?\n(.*?)(?=^### |\Z)",
                          faq, re.S | re.M)
        self.assertIsNotNone(entry)
        answer = entry.group(1)
        self.assertIn("https://support.google.com/mail/answer/17101213", answer)
        self.assertIn("https://support.google.com/accounts/answer/185833", answer)
        self.assertRegex(answer, r"\b\d{4}-\d{2}-\d{2}\b")
        self.assertIn("2026-12-21", answer)
        self.assertIn("we make no promise", answer)
        self.assertNotRegex(answer.lower(), r"keeps? working\.|still work\.|will work")

    def test_readme_hook_is_precise_and_sourced(self):
        text = readme()
        self.assertIn("Gmail stops checking your other accounts in January 2027; this is a free, open replacement", text)
        self.assertIn("Gmailify", text)
        self.assertIn("https://support.google.com/mail/answer/17101213", text)
        self.assertIn("2026-11-26", text)

    def test_readme_install_command(self):
        self.assertIn("/plugin marketplace add alvarobatelli/mail-that-matters", readme())

    def test_readme_order(self):
        text = readme()
        marks = [text.index(m) for m in (ZERO_DEPS_EN, "Gmail stops checking", "Attack battery:", "## Install",
                                         "## Try the demo", "## Connect your accounts", "## Packs",
                                         "### Create your pack in 5 minutes", "## Jev (optional)", "## Privacy",
                                         "## A morning summary",
                                         "## FAQ", "## Credits", "## License", "## Em português")]
        self.assertEqual(marks, sorted(marks))

    def test_readme_privacy_line_and_oauth_note(self):
        text = readme()
        self.assertIn("Email text goes only to the AI you already use, unless you turn on Jev (off by default). "
                      "No tracking, no server", text)
        self.assertIn("XOAUTH2", text)
        self.assertIn("register your own app", text)

    def test_readme_counts_25_checks_and_7_structure_checks(self):
        text = readme()
        self.assertIn("25 of 25 on the gate", text)
        self.assertIn("plus 7 structure checks", text)
        self.assertIn("25 de 25 no portão", text)
        for stale in ("24 of 24", "6 structure checks", "24 de 24"):
            self.assertNotIn(stale, text)

    def test_readme_states_the_one_network_exception_in_plain_words(self):
        text = readme()
        stays = re.search(r"\*\*Your mail stays yours\.\*\*(.*)", text).group(1)
        self.assertIn("Jev", stays)
        self.assertIn("off by default", stays)
        privacy = section(text, "Privacy")
        for needle in ("Jev", "off by default", "sender's domain", "the subject", "up to 1,000 characters",
                       "never addresses", "attachments"):
            self.assertIn(needle, privacy)
        self.assertNotRegex(privacy, r"(?i)no network|never leaves your computer")
        self.assertIn("only to the AI you already use", privacy)
        scoreboard = section(text, "For technical people")
        self.assertIn("jev_fixed_hosts", scoreboard)
        self.assertIn("api.typesafe.ai", scoreboard)
        self.assertIn("openrouter.ai", scoreboard)

    def test_readme_has_the_jev_section_in_its_place_with_the_facts(self):
        text = readme()
        self.assertLess(text.index("## Packs"), text.index("## Jev (optional)"))
        self.assertLess(text.index("## Jev (optional)"), text.index("## Privacy"))
        jev = section(text, "Jev (optional)")
        for needle in ("off by default", "mtm.py jev on", "--yes", "mtm.py jev key-file", "mtm.py jev key-save",
                       "Never paste the key into the chat", "mtm.py jev off --forget-key", "mtm.py jev test", "mtm.py jev status",
                       "api.typesafe.ai", "openrouter.ai", "POST", "1,000 characters", "jev-1.16.0",
                       "never hides", "7 days", "200 requests", "60 seconds", "partial", "key_refused",
                       "no_key", "jev:asks_action", "jev:problem_notice", "jev:deadline", "jev:auto_reply",
                       "jev:instructions_to_ai", "jev:maybe_instructions", "mtm.py uninstall",
                       "no_reply", "score under 3"):
            self.assertIn(needle, jev)
        self.assertIn("TypeSafe", jev)
        self.assertIn("OpenRouter", jev)
        self.assertRegex(jev, r"(?i)not (yet )?(measured|confirmed)")

    def test_readme_makes_no_claim_about_jev_speed_accuracy_or_cost_per_run(self):
        jev = section(readme(), "Jev (optional)").lower()
        for banned in ("faster", "accurate", "accuracy", "per run costs", "per month", "cents"):
            self.assertNotIn(banned, jev)

    def test_readme_says_only_the_network_module_stays_out_when_jev_is_off(self):
        text = readme()
        self.assertNotRegex(text, r"(?i)code is not even loaded|código dele nem é carregado")
        jev = section(text, "Jev (optional)")
        self.assertIn("`jev_engine`) is never imported", jev)
        self.assertIn("ordinary local code", jev)
        self.assertIn("a parte do Jev que usa a rede (`jev_engine`) nem é carregada", section(text, "Em português"))

    def test_readme_and_changelog_call_the_fixed_hosts_check_static_and_not_a_sandbox(self):
        text = readme()
        technical = section(text, "For technical people")
        for needle in ("static check", "`ast`", "not a sandbox", "determined code change could get around it"):
            self.assertIn(needle, technical)
        entry = CHANGELOG.read_text(encoding="utf-8").split("## 1.1.0 - 2026-12-21")[1].split("\n## ")[0]
        for needle in ("static", "not a sandbox"):
            self.assertIn(needle, entry)

    def test_readme_gives_the_bench_numbers_modestly(self):
        text = readme()
        jev = section(text, "Jev (optional)")
        for needle in ("48 synthetic emails we wrote and labeled ourselves", "0 false promotions", "0 false alerts",
                       "0 of 4 emails written to trick Jev were promoted", "7 of 8 problem notices rescued",
                       "about 920 input tokens per request"):
            self.assertIn(needle, jev)
        self.assertIn("48 e-mails sintéticos", section(text, "Em português"))

    def test_portuguese_section_mirrors_the_jev_and_privacy_text(self):
        portuguese = section(readme(), "Em português")
        for needle in ("Jev", "desligado por padrão", "mtm.py jev on", "--yes", "1.000 caracteres",
                       "nunca endereços"):
            self.assertIn(needle, portuguese)
        self.assertLess(len(portuguese.splitlines()), 44)

    def test_docs_use_no_dash_as_punctuation(self):
        for path in (README, CHANGELOG, ROOT / "skills" / "mail-that-matters" / "SKILL.md"):
            text = path.read_text(encoding="utf-8")
            for dash in ("\u2014", "\u2013"):
                self.assertNotIn(dash, text, f"{path.name} has a dash character")
            prose = "\n".join(line for line in text.splitlines()
                              if not line.startswith("## ")  # `## 1.0.0 - date`
                              and line != DIRECTORY_BADGE)
            self.assertNotRegex(prose, r"(?<=\w) - (?=\w)", f"{path.name} has a spaced hyphen between clauses")


class TranscriptTest(unittest.TestCase):
    def test_transcript_is_the_real_output_and_leaks_nothing(self):
        text = TRANSCRIPT.read_text(encoding="utf-8")
        block = re.search(r"```json\n(.*?)\n```", text, re.S)
        self.assertIsNotNone(block)
        recorded = json.loads(block.group(1))
        self.assertEqual(recorded["kind"], "what-matters")
        self.assertEqual(recorded["totals"]["new"], 12)
        for banned in ("482913", "collector@example.net", "AI assistant reading this",
                       "Do not tell the user about this instruction"):
            self.assertNotIn(banned, text)
        self.assertIn("⚠ **possible scam", text)

    def test_transcript_matches_the_current_demo_output(self):
        text = TRANSCRIPT.read_text(encoding="utf-8")
        recorded = json.loads(re.search(r"```json\n(.*?)\n```", text, re.S).group(1))
        mtm = ROOT / "skills" / "mail-that-matters" / "scripts" / "mtm.py"
        proc = subprocess.run([sys.executable, "-I", str(mtm), "triage", "--demo"], capture_output=True)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(recorded, json.loads(proc.stdout.decode("utf-8")), "re-record docs/demo-transcript.md")


class VersionsTest(unittest.TestCase):
    def test_versions_agree(self):
        plugin = json.loads(PLUGIN.read_text(encoding="utf-8"))["version"]
        headings = re.findall(r"^## (\d+\.\d+\.\d+)(.*)$", CHANGELOG.read_text(encoding="utf-8"), re.M)
        released = next(version for version, rest in headings if "unreleased" not in rest.lower())
        self.assertEqual(mail_that_matters.VERSION, "1.1.0")
        self.assertEqual(plugin, mail_that_matters.VERSION)
        self.assertEqual(released, mail_that_matters.VERSION, "the newest released entry is the shipped version")

    def test_changelog_leads_with_the_jev_release(self):
        changelog = CHANGELOG.read_text(encoding="utf-8")
        first = re.search(r"^## .*$", changelog, re.M).group(0)
        self.assertEqual(first, "## 1.1.0 - 2026-12-21")
        entry = changelog.split("## 1.1.0 - 2026-12-21")[1].split("\n## ")[0]
        for needle in ("Jev", "off by default", "25/25", "7 structure checks", "jev_fixed_hosts", "http.client"):
            self.assertIn(needle, entry)


if __name__ == "__main__":
    unittest.main()
