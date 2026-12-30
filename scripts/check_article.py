#!/usr/bin/env python3
"""Check a tutorial article: required sections, a diagram, code block size, source links.

cs.android.com is a web app that may answer 200 for files that do not exist, so
links are resolved to android.googlesource.com and the file is searched for the
symbol used as the link text, e.g. [IPCThreadState::transact](...).
"""
import base64
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable

AOSP_TAG = "android-16.0.0_r4"
KERNEL_COMMIT = "e7bfa0cef142bfc8d0d7da32134301e3d6f80098"
SECTIONS = ("背景", "小结", "参考")
MAX_CODE_LINES = 20

FENCE = re.compile(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```[ \t]*$", re.S | re.M)
SOURCE_LINK = re.compile(
    r"\[([^\]]+)\]\((https://(?:cs\.android\.com|android\.googlesource\.com)/[^)\s]+)\)")
PLATFORM = re.compile(r"https://cs\.android\.com/android/platform/superproject/\+/([^:]+):([^;#?]+)")
KERNEL = re.compile(r"https://android\.googlesource\.com/kernel/common/\+/([0-9a-f]{40})/([^;#?]+)")


def resolve(url: str) -> str | None:
    """Return the raw-text URL for a link at a pinned version, else None."""
    if m := PLATFORM.fullmatch(url.split("#")[0].split(";")[0]):
        tag, path = m.groups()
        parts = path.split("/")
        depth = 2
        if parts[0] == "packages" or parts[:2] in (["frameworks", "libs"], ["system", "memory"]):
            depth = 3
        elif parts[0] in ("art", "libnativehelper"):
            depth = 1
        if tag == AOSP_TAG and len(parts) > depth:
            project, file = "/".join(parts[:depth]), "/".join(parts[depth:])
            return (f"https://android.googlesource.com/platform/{project}/+/refs/tags/"
                    f"{tag}/{file}?format=TEXT")
    elif m := KERNEL.fullmatch(url.split("#")[0]):
        commit, path = m.groups()
        if commit == KERNEL_COMMIT:
            return f"https://android.googlesource.com/kernel/common/+/{commit}/{path}?format=TEXT"
    return None


def check_text(text: str) -> list[str]:
    problems = []
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    for name in SECTIONS:
        if not any(name in h for h in headings):
            problems.append(f"缺少小节：{name}")
    if '<pre class="mermaid">' not in text and not re.search(r"!\[[^\]]+\]\([^)]+\.svg\)", text):
        problems.append("缺少通路图或框架图")
    for m in FENCE.finditer(text):
        lines = m[1].count("\n")
        body = [line for line in m[1].splitlines() if line.strip()]
        if "\t" in m[1] or (body and all(line.startswith(" ") for line in body)):
            problems.append(f"代码块整体缩进或含制表符：{body[0].strip()}")
        if lines > MAX_CODE_LINES:
            problems.append(f"代码块 {lines} 行，超过 {MAX_CODE_LINES} 行：{m[1].splitlines()[0]}")
    for label, url in SOURCE_LINK.findall(text):
        if resolve(url) is None:
            problems.append(f"源码链接不是固定版本：[{label}]({url})")
    return problems


def check_links(text: str, fetch: Callable[[str], str]) -> list[str]:
    problems = []
    cache: dict[str, str | None] = {}
    for label, url in SOURCE_LINK.findall(text):
        raw = resolve(url)
        if raw is None:
            continue  # reported by check_text
        if raw not in cache:
            try:
                cache[raw] = fetch(raw)
            except OSError as e:
                cache[raw] = None
                problems.append(f"无法读取源码：{url}（{e}）")
        source = cache[raw]
        words = re.findall(r"\w+", label)
        if source is not None and words and not re.search(rf"\b{re.escape(words[-1])}\b", source):
            problems.append(f"源码中没有 {words[-1]}：{url}")
    return problems


def length_warning(text: str) -> str | None:
    body = text.split("---", 2)[2] if text.startswith("---") else text
    body = FENCE.sub("", body)
    body = re.sub(r"<pre class=\"mermaid\">.*?</pre>", "", body, flags=re.S)
    body = re.sub(r"\]\([^)]*\)", "]", body)
    count = len(re.findall(r"[\u4e00-\u9fff]|[A-Za-z0-9_]+", body))
    return None if 2000 <= count <= 4000 else f"正文约 {count} 字，建议 2000～4000 字"


def fetch_source(url: str) -> str:
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return base64.b64decode(r.read()).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404 or attempt == 3:
                raise
        except OSError:
            if attempt == 3:
                raise
        time.sleep(3 * (attempt + 1))
    raise AssertionError("unreachable")


def main(paths: list[str]) -> int:
    failed = False
    for path in paths:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        problems = check_text(text) + check_links(text, fetch_source)
        failed |= bool(problems)
        links = len(SOURCE_LINK.findall(text))
        print(f"{path}: {'失败' if problems else '通过'}（{links} 个源码链接）")
        for p in problems:
            print(f"  - {p}")
        if warning := length_warning(text):
            print(f"  警告：{warning}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
