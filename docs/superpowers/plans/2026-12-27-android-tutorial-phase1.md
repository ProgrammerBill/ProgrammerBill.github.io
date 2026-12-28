# 《读懂 Android》第一期实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在博客上建立 `/android/` 教程栏目，并完成 4 篇 Binder 样章与配套示例 App。

**Architecture:** 教程是 Jekyll 集合 `tutorials`，顺序与状态由 `_data/android_roadmap.yml` 加上已发布文档共同决定。用固定版本的容器构建网站，用 Python 标准库脚本检查构建结果和文章。示例 App 独立放在 `examples/binder-demo/`。

**Tech Stack:** Jekyll 3.10.0（github-pages 232）、Liquid、Mermaid（本站托管）、Python 3 标准库、Kotlin + AIDL、Gradle。

**Spec:** `docs/superpowers/specs/2026-12-27-android-tutorial-design.md`

## Global Constraints

- 只用 GitHub Pages 支持的插件；不改任何旧文的内容或链接
- 平台源码版本：`android-16.0.0_r4`；内核：`kernel/common` 提交 `e7bfa0cef142bfc8d0d7da32134301e3d6f80098`（取自 `android16-6.12`）
- 正文约 2000～4000 字；每段源码不超过 20 行，省略处标 `// ...`
- 实验输出必须来自真实运行；未实际运行的，不得写成已运行
- 不含雇主未公开信息（仓库是公开的，提交前就要检查）
- 新文章一律 `published: false`，只有 Bill 能决定改为发布
- 在分支 `feat/android-tutorial` 上工作；合并到 `master` 即上线，须由 Bill 同意

## Review Focus

1. 草稿文章：不能被生成页面，也不能在路线图、上下篇或 RSS 中出现链接（任务 2、3）
2. 手机上的宽图和长代码：在自身区域内滚动，页面不横向溢出（任务 3）
3. Mermaid 加载失败或禁用 JS：仍能看到图的文本源码（任务 3）
4. 多篇教程同一天发布：评论区不能串到一起（任务 3）
5. 旧文网址：改动前后完全一致（任务 1、2）

## 文件结构

| 文件 | 职责 |
|---|---|
| `scripts/build_site.sh` | 容器内构建到 `_site` |
| `tests/test_site.py` | 检查构建结果 |
| `tests/baseline_urls.txt` | 改动前的全部页面路径 |
| `scripts/check_article.py`、`tests/test_check_article.py` | 检查文章结构与源码链接 |
| `_data/android_roadmap.yml` | 六阶段、27 篇的顺序与标题 |
| `_tutorials/binder/*.md` | 4 篇样章 |
| `android/index.html` | 路线图入口页 |
| `_layouts/tutorial.html` | 教程版式 |
| `css/tutorial.css`、`js/vendor/mermaid.min.js` | 只供教程页使用 |
| `examples/binder-demo/` | 示例 App |

---

### Task 1: 可重复的本地构建与基线

**Files:** Create `scripts/build_site.sh`、`tests/test_site.py`、`tests/baseline_urls.txt`；Modify `_config.yml`（`exclude` 增加 `scripts`、`tests`、`examples`）

**Interfaces:**
- Produces: `scripts/build_site.sh`（无参数，输出 `_site/`，失败时返回非零）；`test_site.py` 中的 `SITE: Path`、`read(path: str) -> str`

- [ ] 建分支 `feat/android-tutorial`
- [ ] 写 `build_site.sh`：镜像 `ruby:3.3`，安装 `github-pages` 232，gem 缓存到具名 volume，以当前用户身份写出 `_site`
- [ ] 运行脚本，期望退出码 0；在修改模板之前，把 `_site` 下所有 `.html` 的相对路径排序写入 `baseline_urls.txt`
- [ ] 抽取 5 篇旧文，确认本地路径在线上返回 200，证明基线与线上一致
- [ ] 写测试（`unittest`）：
  - `test_old_urls_unchanged`：基线中的每个路径仍存在
  - `test_private_dirs_not_published`：`_site` 下没有 `docs`、`scripts`、`tests`、`examples`
- [ ] 运行 `python3 -m unittest tests.test_site -v`，期望 PASS
- [ ] 提交：`build: add reproducible site build and URL baseline`

### Task 2: 路线图数据与入口页

**Files:** Create `_data/android_roadmap.yml`、`android/index.html`；Modify `_config.yml`、`index.html`、`feed.xml`、`tests/test_site.py`

**Interfaces:**
- Produces: 集合 `tutorials`，配置 `output: true`、`permalink: /android/:path/`，默认 `layout: tutorial`
- Produces: 数据结构 `[{id, title, question, chapters: [{module, title, key}]}]`；`key` 如 `binder/overview`，网址恒为 `/android/<key>/`
- 发布判定：`site.tutorials` 中存在相同 `url` 的文档才算已发布，不在数据文件里另记状态

Binder 四篇的 `key`：`binder/overview`、`binder/trace-a-call`、`binder/hands-on`、`binder/troubleshooting`。

- [ ] 写失败的测试：
  - `test_roadmap_has_six_stages_and_27_chapters`：入口页有 6 个 `.stage`、27 个 `.chapter`
  - `test_unpublished_chapters_are_not_links`：无对应页面的章节含“计划中”且没有 `<a>`
  - `test_drafts_are_absent`：`_tutorials` 中 `published: false` 的文件，在 `_site`、入口页和 `feed.xml` 中都没有其网址
  - `test_entry_points`：首页正文和导航栏都有指向 `/android/` 的链接
- [ ] 运行，期望 FAIL（入口页不存在）
- [ ] 按设计文档第 5 节填写数据文件，篇数依次为 3、6、2、5、5、6
- [ ] 实现入口页（标题“Android 教程”，`order: 1`），顶部写明读者对象、源码版本，以及“由 AI 协助写作，经人工核对”
- [ ] 首页文章列表上方加入口；`feed.xml` 在旧文之后输出 `site.tutorials`
- [ ] 构建并运行测试，期望 PASS；用 `xml.etree` 确认 `feed.xml` 可解析
- [ ] 提交：`feat: add Android tutorial roadmap page`

### Task 3: 教程版式

**Files:** Create `_layouts/tutorial.html`、`css/tutorial.css`、`js/vendor/mermaid.min.js`、`tests/fixtures/tutorials/*.md`；Modify `_includes/comments.html`、`scripts/build_site.sh`、`tests/test_site.py`

**Interfaces:**
- 文章 front matter：`title`、`summary`、`date`、`aosp`、`published`
- 图的写法：直接写 `<pre class="mermaid">…</pre>`，不用代码围栏，避免被代码高亮改写
- `comments.html` 接受可选参数 `include.id`；不传时仍用 `page.date`，旧文评论不受影响
- `build_site.sh --fixtures`：把仓库复制到临时目录、加入测试文章，再构建到 `_site_fixtures`（加入 `.gitignore`）

- [ ] 准备 3 篇测试文章：两篇已发布且 `date` 相同，一篇为草稿；含一张宽图和一行 200 字符的代码
- [ ] 写失败的测试（基于 `_site_fixtures`）：
  - `test_prev_next_skip_drafts`：上下篇按路线图顺序，并跳过草稿
  - `test_comment_ids_are_unique`：两篇的 Gitalk `id` 不同，等于各自的 `page.url`，且不超过 50 字符
  - `test_old_post_comment_id_unchanged`：旧文的 `id` 仍为其日期
  - `test_mermaid_only_on_tutorials`：脚本只出现在教程页，图的源码存在于 HTML 中
  - `test_version_badge`：页面显示 `android-16.0.0_r4`
- [ ] 运行，期望 FAIL
- [ ] 实现版式：章节目录、版本标记、正文、上下篇、评论。目录在宽屏时放侧栏，小屏用 `<details>` 收起
- [ ] 样式要求：`.mermaid` 与代码块均为 `overflow-x: auto`；CSS 只作用于 `.tutorial` 内
- [ ] 构建并运行测试，期望 PASS
- [ ] 用 Chromium 在 375px 和 1280px 宽度下截图查看，并确认 `document.documentElement.scrollWidth` 不大于视口宽度；再禁用 JS 确认图的源码可读
- [ ] 提交：`feat: add tutorial layout`

### Task 4: 文章检查工具

**Files:** Create `scripts/check_article.py`、`tests/test_check_article.py`

**Interfaces:**
- Produces: `check_text(text: str) -> list[str]`（离线，返回问题列表）；`check_links(text: str, fetch: Callable[[str], str]) -> list[str]`；命令行 `check_article.py <file>...`，有问题则返回 1
- 源码链接约定：链接文字是符号名，如 `[IPCThreadState::transact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)`

cs.android.com 是网页应用，文件不存在也可能返回 200，所以**不能只看状态码**。脚本要换算成 `android.googlesource.com/platform/<项目>/+/refs/tags/<标签>/<路径>?format=TEXT`，Base64 解码后，确认其中有该符号的最后一段（如 `transact`）。内核链接直接使用 `android.googlesource.com/kernel/common/+/<提交>/<路径>`，同样检查。

- [ ] 写失败的测试：
  - 缺少“读完你能回答”“前置知识”“常见误解”“自测”“延伸阅读”任一小节时报错
  - 源码块 21 行报错，20 行通过；Mermaid 图不计入
  - 标签不是 `android-16.0.0_r4` 或内核提交不符时报错
  - 文件存在但没有该符号时报错；文件 404 时报错
  - 正文字数超出 2000～4000 只给警告，不算失败
- [ ] 运行 `python3 -m unittest tests.test_check_article -v`，期望 FAIL；实现后期望 PASS
- [ ] 用上面的 `IPCThreadState` 链接联网试一次，期望通过；把符号改成不存在的名字，期望失败
- [ ] 提交：`feat: add article checker`

### Task 5: Binder 示例 App

**前提：** Android SDK（API 36）和 Android 16 模拟器或真机。方式由 Bill 选择；安装 SDK 前先得到同意。

**Files:** Create `examples/binder-demo/`（Gradle 工程，包名 `xyz.billcong.binderdemo`，`minSdk 30`、`targetSdk 36`）

**Interfaces:**

```aidl
interface IDemoService {
    int getPid();
    int add(int a, int b);
    oneway void fireAndForget(int seq);
    int sendBytes(in byte[] data);   // 返回收到的字节数
    oneway void killSelf();
}
```

- `DemoService` 设 `android:process=":remote"`、`android:exported="false"`
- 界面四个按钮：普通调用、oneway、超大数据（2 MB）、杀掉服务端
- 日志标签 `BinderDemo`，每行包含进程号、线程名、方法名；用 `Trace.beginSection` 标记客户端和服务端

- [ ] 写仪器测试 `DemoServiceTest`：
  - `service_runs_in_another_process`：`getPid() != Process.myPid()`
  - `add_returns_sum`：`add(2, 3) == 5`
  - `oneway_returns_before_work_finishes`：服务端处理 500 ms，客户端调用在 200 ms 内返回
  - `large_payload_throws`：2 MB 抛出 `TransactionTooLargeException`
  - `call_after_kill_throws`：服务端被杀后，用旧引用调用抛出 `DeadObjectException`
- [ ] 运行 `./gradlew connectedAndroidTest`，期望 FAIL；实现后期望 5 项 PASS
- [ ] 手动点四个按钮，App 均不崩溃，并把结果显示在界面上
- [ ] 提交：`feat: add binder demo app`

### Task 6: 第 1、2 篇

**Files:** Create `_tutorials/binder/overview.md`、`_tutorials/binder/trace-a-call.md`

**Interfaces:** 使用任务 3 的 front matter 与图写法、任务 4 的链接约定；`published: false`

- [ ] 写 `overview.md`。三个问题：为什么 App 不能直接调用系统服务？“一次拷贝”省掉了哪一次？服务端怎么知道调用者是谁？本篇不贴源码；比喻之后说明它在哪里不成立
- [ ] 写 `trace-a-call.md`。三个问题：调用线程在等什么？服务端代码在哪个线程执行？返回值怎么回来？
  - 用时序图画出客户端进程、内核、服务端进程
  - 逐步核实设计文档第 7 节的主线。**若源码与它不同，以源码为准**，并告知 Bill
  - 每步写明文件、函数和所在进程；`bindService` 只提一句
  - 延伸阅读链接 Parcel、智能指针、两篇 Binder 驱动旧文，并说明版本差异
- [ ] 运行 `python3 scripts/check_article.py _tutorials/binder/overview.md _tutorials/binder/trace-a-call.md`，期望退出码 0
- [ ] 列出无法从源码确认的说法，附在提交说明里
- [ ] 提交：`docs: draft binder chapters 1-2`

### Task 7: 第 3、4 篇

**Files:** Create `_tutorials/binder/hands-on.md`、`_tutorials/binder/troubleshooting.md`、`img/bill/tutorials/binder/`

- [ ] 在 Android 16 环境运行示例，保存 `uname -r`、logcat 输出，以及包含 `binder_driver`、`sched` 的 Perfetto 记录与截图
- [ ] 写 `hands-on.md`。三个问题：怎么证明调用跨了进程？怎么找到处理请求的 Binder 线程？同步与 oneway 在时间线上有什么不同？若设备内核与固定的内核提交不同，在文中注明
- [ ] 写 `troubleshooting.md`。三个问题：数据过大、对端死亡、线程池占满时，各先查什么？
  - 前两种用示例的真实异常堆栈
  - 线程池占满只依据源码讲解，并注明未在示例中复现
  - 说明 oneway 不等于没有代价，对端的异步缓冲区也有限
- [ ] 对两篇运行检查工具，期望退出码 0
- [ ] 提交：`docs: draft binder chapters 3-4`

### Task 8: 审阅与上线

- [ ] 临时把 4 篇视为已发布进行本地构建，交给 Bill 预览
- [ ] Bill 完成人工检查：脱稿讲清主线、亲自跑过实验、确认无雇主信息
- [ ] Bill 同意后，把通过的文章改为发布，运行全部测试并构建
- [ ] 经 Bill 同意合并并推送 `master`
- [ ] 上线后检查 `/android/`、4 篇文章、首页、归档、`feed.xml` 和 5 篇旧文均返回 200
- [ ] 与 Bill 复盘写作模板，再开始第二期网站改版
