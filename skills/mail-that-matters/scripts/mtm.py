"""Entry point: python -I mtm.py <command>. Runs from any folder."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mail_that_matters import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli.main())
