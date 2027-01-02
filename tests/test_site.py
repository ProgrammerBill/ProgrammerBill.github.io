"""Checks on the built site. Run scripts/build_site.sh first."""
import re
import subprocess
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "_site"
FIXTURES = ROOT / "_site_fixtures"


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
    def test_roadmap_has_six_stages_and_31_chapters(self):
        html = read("android/index.html")
        self.assertEqual(len(elements(html, "section", "stage")), 6)
        self.assertEqual(len(elements(html, "li", "chapter")), 31)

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


def fixture(key: str) -> str:
    return (FIXTURES / "android" / key / "index.html").read_text(encoding="utf-8")


def gitalk_id(html: str) -> str:
    return re.search(r"new Gitalk\(\{\s*id: '([^']*)'", html)[1]


class HeaderImageTest(unittest.TestCase):
    def test_car_banner(self):
        for page in ("android/index.html", "archive/index.html"):
            html = read(page)
            self.assertIn("/img/bill/xrv-night.jpg", html)
            self.assertIn("header-banner", html)
            credit = elements(html, "div", "header-img-credit")[0]
            for text in ("Dinkun Chen", "commons.wikimedia.org", "creativecommons.org/licenses/by-sa/4.0"):
                self.assertIn(text, credit)
        self.assertTrue((SITE / "img/bill/xrv-night.jpg").is_file())


class PageWeightTest(unittest.TestCase):
    PAGES = ("index.html", "life/index.html", "guitartabs/index.html",
             "about/index.html", "archive/index.html", "android/index.html")

    def test_main_page_header_images_are_small(self):
        for page in self.PAGES:
            with self.subTest(page):
                style = re.search(r'<header class="intro-header[^>]*url\(\'/([^\']+)', read(page))
                size = (SITE / style.group(1)).stat().st_size
                self.assertLess(size, 400_000, style.group(1))

    def test_avatar_is_small(self):
        avatar = re.search(r'class="short-about">\s*<img src="/([^"]+)"', read("index.html")).group(1)
        self.assertLess((SITE / avatar).stat().st_size, 100_000)


class ServiceWorkerTest(unittest.TestCase):
    def test_precached_files_exist(self):
        block = re.search(r"PRECACHE_LIST = \[(.*?)\n\]", read("sw.js"), re.S).group(1)
        for path in re.findall(r'^\s*"\./([^"]+)"', block, re.M):
            self.assertTrue((SITE / path).is_file(), path)

    def test_fetch_behaviour(self):
        run = subprocess.run(["node", str(ROOT / "tests/sw_fetch.js"), str(SITE / "sw.js")],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


class DonateTest(unittest.TestCase):
    """The fixtures build sets one donation method; the real config decides the live site."""
    ADDRESS = "0xTEST0000000000000000000000000000000000"

    def test_shown_when_configured(self):
        for path in ("2019/05/21/binder-driver/index.html", "android/binder/overview/index.html", "donate/index.html"):
            html = (FIXTURES / path).read_text(encoding="utf-8")
            self.assertEqual(html.count(f"<code>{self.ADDRESS}</code>"), 1, path)
            self.assertIn("测试网络", html)
            self.assertIn('href="/donate/"', html)

    def test_not_on_personal_posts(self):
        for src in (ROOT / "_posts").rglob("*.md"):
            if "\nlife: true" in src.read_text(encoding="utf-8", errors="replace"):
                y, m, d, slug = src.stem.split("-", 3)
                page = FIXTURES / y / m / d / slug / "index.html"
                if page.exists():
                    self.assertNotIn('class="donate"', page.read_text(encoding="utf-8"), src.name)

    def test_live_qr_images_exist(self):
        for path in re.findall(r'<img src="/([^"]+)" alt="[^"]*收款码）"', read("donate/index.html")):
            self.assertTrue((SITE / path).is_file(), path)

    def test_hidden_when_not_configured(self):
        config = (ROOT / "_config.yml").read_text(encoding="utf-8")
        if "\ndonate: []" in config:
            self.assertNotIn('class="donate"', read("2019/05/21/binder-driver/index.html"))
            self.assertNotIn('href="/donate/"', read("index.html"))


class TutorialImageTest(unittest.TestCase):
    def test_images_in_tutorials_exist(self):
        for src in (ROOT / "_tutorials").rglob("*.md"):
            for path in re.findall(r"!\[[^\]]+\]\(/([^)]+)\)", src.read_text(encoding="utf-8")):
                self.assertTrue((SITE / path).is_file(), path)


class TutorialLinkTest(unittest.TestCase):
    def test_links_between_pages_resolve(self):
        for src in (ROOT / "_tutorials").rglob("*.md"):
            for path in re.findall(r"(?<!!)\[[^\]]+\]\(/([^)#]+)\)", src.read_text(encoding="utf-8")):
                self.assertTrue((SITE / path / "index.html").is_file(), f"{src.name}: /{path}")


class TutorialLayoutTest(unittest.TestCase):
    """Uses scripts/build_site.sh --fixtures: overview and hands-on published, trace-a-call a draft."""

    def test_prev_next_skip_drafts(self):
        first, last = fixture("binder/overview"), fixture("binder/hands-on")
        self.assertFalse((FIXTURES / "android/binder/trace-a-call").exists())
        self.assertEqual(elements(first, "a", "chapter-prev"), [])
        self.assertIn('href="/android/binder/hands-on/"', elements(first, "a", "chapter-next")[0])
        self.assertIn('href="/android/binder/overview/"', elements(last, "a", "chapter-prev")[0])
        self.assertEqual(elements(last, "a", "chapter-next"), [])
        self.assertNotIn("/android/binder/trace-a-call/", first + last)

    def test_looks_like_a_post(self):
        html = fixture("binder/overview")
        for text in ('class="post-heading"', "Posted by Bill on", "/img/bill/xrv-night.jpg", "Dinkun Chen",
                     "creativecommons.org/licenses/by-sa/4.0", "post-container", 'class="catalog-body"', 'class="pager"'):
            self.assertIn(text, html)
        self.assertNotIn("navbar-fixed-top invert", html)
        self.assertIn('<h2 class="subheading"></h2>', html)
        for src in (ROOT / "_tutorials").rglob("*.md"):
            self.assertRegex(src.read_text(encoding="utf-8").split("---")[1], r"(?m)^tags:\n    - android$", src.name)

    def test_comment_ids_are_unique(self):
        for key in ("binder/overview", "binder/hands-on"):
            self.assertEqual(gitalk_id(fixture(key)), f"/android/{key}/")
        roadmap = (ROOT / "_data/android_roadmap.yml").read_text(encoding="utf-8")
        for key in re.findall(r"key: ([\w/-]+)", roadmap):
            self.assertLessEqual(len(f"/android/{key}/"), 50)

    def test_old_post_comment_id_unchanged(self):
        self.assertTrue(gitalk_id(read("2019/05/21/binder-driver/index.html")).startswith("2019-05-21 "))

    def test_mermaid_only_on_tutorials(self):
        html = fixture("binder/overview")
        self.assertIn("/js/vendor/mermaid.min.js", html)
        self.assertIn("flowchart LR", elements(html, "pre", "mermaid")[0])
        for page in ("index.html", "android/index.html", "2019/05/21/binder-driver/index.html"):
            self.assertNotIn("mermaid", read(page))

    def test_code_highlight_script(self):
        self.assertIn("/js/tutorial-code.js", fixture("binder/overview"))
        self.assertTrue((SITE / "js/tutorial-code.js").is_file())

    def test_open_source_notice(self):
        for key in ("binder/overview", "binder/hands-on"):
            notice = elements(fixture(key), "p", "source-notice")[0]
            for text in ("开源代码", "android-16.0.0_r4", "android16-6.12", "Apache License 2.0", "GPL-2.0"):
                self.assertIn(text, notice)
        self.assertIn("开源代码", elements(read("android/index.html"), "p", "roadmap-note")[0])

    def test_version_badge(self):
        self.assertIn("android-16.0.0_r4", elements(fixture("binder/overview"), "span", "aosp-version")[0])


if __name__ == "__main__":
    unittest.main()
