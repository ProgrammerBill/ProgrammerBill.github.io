"""Checks on the built site. Run scripts/build_site.sh first."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "_site"


def read(path: str) -> str:
    return (SITE / path).read_text(encoding="utf-8")


class ExistingSiteTest(unittest.TestCase):
    def test_old_urls_unchanged(self):
        baseline = (ROOT / "tests/baseline_urls.txt").read_text(encoding="utf-8").splitlines()
        missing = [p for p in baseline if not (SITE / p).is_file()]
        self.assertGreater(len(baseline), 0)
        self.assertEqual(missing, [])

    def test_private_dirs_not_published(self):
        present = [d for d in ("docs", "scripts", "tests", "examples") if (SITE / d).exists()]
        self.assertEqual(present, [])


if __name__ == "__main__":
    unittest.main()
