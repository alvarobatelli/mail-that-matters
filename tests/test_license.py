import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOLDER_LINE = "Copyright (c) 2026 alvarobatelli"


class LicenseTest(unittest.TestCase):
    def test_license_is_mit_with_exact_holder_line(self):
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertEqual(lines[0].strip(), "MIT License")
        self.assertIn(HOLDER_LINE, lines)
        copyright_lines = [line for line in lines if "Copyright" in line]
        self.assertEqual(copyright_lines, [HOLDER_LINE])


if __name__ == "__main__":
    unittest.main()
