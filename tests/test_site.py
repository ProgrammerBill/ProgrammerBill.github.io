"""Checks on the built site. Run scripts/build_site.sh first."""
import re
import unittest
import xml.etree.ElementTree as ET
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


def elements(html: str, tag: str, cls: str) -> list[str]:
    """Return the full markup of every non-nested <tag> carrying the class."""
    pattern = rf'<{tag}\b[^>]*class="(?:[^"]*\s)?{cls}(?:\s[^"]*)?"[^>]*>.*?</{tag}>'
    return re.findall(pattern, html, re.S)


def drafts() -> list[str]:
    """URLs of tutorial sources marked published: false."""
    urls = []
    for src in sorted((ROOT / "_tutorials").rglob("*.md")):
        front = src.read_text(encoding="utf-8").split("---")[1]
        if re.search(r"^published:\s*false\s*$", front, re.M):
            key = src.relative_to(ROOT / "_tutorials").with_suffix("").as_posix()
            urls.append(f"/android/{key}/")
    return urls


class RoadmapTest(unittest.TestCase):
    def test_roadmap_has_six_stages_and_27_chapters(self):
        html = read("android/index.html")
        self.assertEqual(len(elements(html, "section", "stage")), 6)
        self.assertEqual(len(elements(html, "li", "chapter")), 27)

    def test_unpublished_chapters_are_not_links(self):
        for chapter in elements(read("android/index.html"), "li", "chapter"):
            link = re.search(r'<a href="([^"]+)"', chapter)
            if link:
                self.assertTrue((SITE / link[1].strip("/") / "index.html").is_file(), link[1])
                self.assertNotIn("计划中", chapter)
            else:
                self.assertIn("计划中", chapter)

    def test_drafts_are_absent(self):
        pages = read("android/index.html") + read("feed.xml")
        for url in drafts():
            self.assertFalse((SITE / url.strip("/")).exists(), url)
            self.assertNotIn(url, pages)

    def test_entry_points(self):
        html = read("index.html")
        self.assertIn('href="/android/"', html.split("<nav")[1].split("</nav>")[0])
        entry = elements(html, "div", "tutorial-entry")
        self.assertEqual(len(entry), 1)
        self.assertIn('href="/android/"', entry[0])

    def test_feed_is_valid_xml(self):
        ET.fromstring(read("feed.xml"))


if __name__ == "__main__":
    unittest.main()
