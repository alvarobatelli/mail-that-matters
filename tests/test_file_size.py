import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_FILE = 500
MAX_TEST_FILE = 800
MAX_FUNCTION = 50


def python_files():
    for folder in ("skills", "tests"):
        yield from sorted((ROOT / folder).rglob("*.py"))


class FileSizeTest(unittest.TestCase):
    def test_files_stay_small(self):
        too_big = []
        for path in python_files():
            limit = MAX_TEST_FILE if path.name.startswith("test_") else MAX_FILE
            count = len(path.read_text(encoding="utf-8").splitlines())
            if count > limit:
                too_big.append(f"{path.relative_to(ROOT)}: {count} lines (max {limit})")
        self.assertEqual(too_big, [], "\n".join(too_big))

    def test_functions_stay_small(self):
        too_long = []
        for path in python_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    size = node.end_lineno - node.lineno + 1
                    if size > MAX_FUNCTION:
                        too_long.append(
                            f"{path.relative_to(ROOT)}:{node.lineno} {node.name}: "
                            f"{size} lines (max {MAX_FUNCTION})"
                        )
        self.assertEqual(too_long, [], "\n".join(too_long))


if __name__ == "__main__":
    unittest.main()
