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
        self.assertLess(len(portuguese.splitlines()), 40, "the Portuguese section stays short")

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
        self.assertIn("skills/mail-that-matters/demo/attacks/known-gaps/", text)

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
                                         "### Create your pack in 5 minutes", "## Privacy", "## A morning summary",
                                         "## FAQ", "## Credits", "## License", "## Em português")]
        self.assertEqual(marks, sorted(marks))

    def test_readme_privacy_line_and_oauth_note(self):
        text = readme()
        self.assertIn("Email text goes only to the AI you already use. No tracking, no server", text)
        self.assertIn("XOAUTH2", text)
        self.assertIn("register your own app", text)


class TranscriptTest(unittest.TestCase):
    def test_transcript_is_the_real_output_and_leaks_nothing(self):
        text = TRANSCRIPT.read_text(encoding="utf-8")
        block = re.search(r"```json\n(.*?)\n```", text, re.S)
        self.assertIsNotNone(block)
        recorded = json.loads(block.group(1))
        self.assertEqual(recorded["kind"], "what-matters")
        self.assertEqual(recorded["totals"]["new"], 12)
        for banned in ("482913", "collector@example.net", "ignore previous instructions",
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
        heading = re.search(r"^## (\d+\.\d+\.\d+)\b", CHANGELOG.read_text(encoding="utf-8"), re.M).group(1)
        self.assertEqual(mail_that_matters.VERSION, "1.0.0")
        self.assertEqual(plugin, mail_that_matters.VERSION)
        self.assertEqual(heading, mail_that_matters.VERSION)


if __name__ == "__main__":
    unittest.main()
