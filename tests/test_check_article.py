import unittest

from scripts.check_article import KERNEL_COMMIT, check_links, check_text, length_warning, resolve

CS = "https://cs.android.com/android/platform/superproject/+/"
IPC = f"{CS}android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp"
KERNEL = "https://android.googlesource.com/kernel/common/+/"

DIAGRAM = '<pre class="mermaid">\nA-->B\n</pre>\n'


def article(body: str = "", drop: str = "") -> str:
    names = ["1. 背景", "2. 小结", "3. 参考"]
    front = "---\ntitle: t\naosp: android-16.0.0_r4\n---\n"
    sections = "".join(f"## {n}\n\n内容\n\n" for n in names if not drop or drop not in n)
    return front + sections + DIAGRAM + body


def block(lines: int, lang: str = "cpp") -> str:
    return f"```{lang}\n" + "x();\n" * lines + "```\n"


class CheckTextTest(unittest.TestCase):
    def test_complete_article_passes(self):
        self.assertEqual(check_text(article()), [])

    def test_each_missing_section_is_reported(self):
        for name in ("背景", "小结", "参考"):
            problems = check_text(article(drop=name))
            self.assertEqual(len(problems), 1, name)
            self.assertIn(name, problems[0])

    def test_missing_diagram_is_reported(self):
        problems = check_text(article().replace(DIAGRAM, ""))
        self.assertEqual(len(problems), 1)
        self.assertIn("图", problems[0])

    def test_svg_counts_as_a_diagram(self):
        svg = "![框架图](/img/bill/tutorials/binder/framework.svg)\n"
        self.assertEqual(check_text(article().replace(DIAGRAM, svg)), [])

    def test_indented_code_is_reported(self):
        for code in ("    a();\n    b();\n", "a();\n\tb();\n"):
            self.assertEqual(len(check_text(article(f"```c\n{code}```\n"))), 1, code)

    def test_code_block_limit_is_20_lines(self):
        self.assertEqual(check_text(article(block(20))), [])
        self.assertIn("21", check_text(article(block(21)))[0])

    def test_mermaid_is_not_a_code_block(self):
        self.assertEqual(check_text(article('<pre class="mermaid">\n' + "A-->B\n" * 30 + "</pre>\n")), [])

    def test_wrong_versions_are_reported(self):
        wrong_tag = f"[transact]({CS}android-15.0.0_r1:frameworks/native/libs/binder/IPCThreadState.cpp)"
        moving = f"[binder_transaction]({KERNEL}refs/heads/android16-6.12/drivers/android/binder.c)"
        self.assertEqual(len(check_text(article(wrong_tag))), 1)
        self.assertEqual(len(check_text(article(moving))), 1)

    def test_length_only_warns(self):
        self.assertEqual(check_text(article("字" * 5000)), [])
        self.assertIsNotNone(length_warning(article("字" * 5000)))
        self.assertIsNotNone(length_warning(article("字" * 100)))
        self.assertIsNone(length_warning(article("字" * 3000)))


class CheckLinksTest(unittest.TestCase):
    def test_platform_link_is_resolved_to_the_pinned_tag(self):
        seen = []

        def fetch(url):
            seen.append(url)
            return "status_t IPCThreadState::transact(int32_t handle)"

        self.assertEqual(check_links(f"[IPCThreadState::transact]({IPC})", fetch), [])
        self.assertEqual(seen, [
            "https://android.googlesource.com/platform/frameworks/native/+/refs/tags/"
            "android-16.0.0_r4/libs/binder/IPCThreadState.cpp?format=TEXT"])

    def test_project_depth_follows_the_manifest(self):
        for path, project in (("art/runtime/thread.cc", "art"),
                              ("system/memory/lmkd/lmkd.cpp", "system/memory/lmkd"),
                              ("system/core/init/init.cpp", "system/core")):
            url = resolve(f"{CS}android-16.0.0_r4:{path}")
            self.assertTrue(url.startswith(f"https://android.googlesource.com/platform/{project}/+/refs/"), url)

    def test_kernel_link_is_checked(self):
        link = f"[`binder_transaction()`]({KERNEL}{KERNEL_COMMIT}/drivers/android/binder.c)"
        self.assertEqual(check_links(link, lambda url: "static void binder_transaction("), [])

    def test_missing_symbol_is_reported(self):
        problems = check_links(f"[IPCThreadState::nope]({IPC})", lambda url: "transact nopeless")
        self.assertEqual(len(problems), 1)
        self.assertIn("nope", problems[0])

    def test_missing_file_is_reported(self):
        def fetch(url):
            raise FileNotFoundError(url)

        self.assertEqual(len(check_links(f"[transact]({IPC})", fetch)), 1)


if __name__ == "__main__":
    unittest.main()
