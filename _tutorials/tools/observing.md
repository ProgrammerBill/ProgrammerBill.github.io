---
title: "用 logcat、dumpsys 和 Perfetto 观察系统"
summary: 三种观察工具的原理、常用命令，以及怎样按问题选择工具。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 调试工具
---

## 1. 背景

读源码得到的是“代码会怎么执行”，设备上看到的是“实际执行了什么”，两者需要互相印证。本文介绍三种最常用的观察工具：logcat 看事件，dumpsys 看状态，Perfetto 看时间。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 日志写入 | `frameworks/base/core/jni/android_util_Log.cpp` |
| dumpsys | `frameworks/native/cmds/dumpsys/dumpsys.cpp` |
| 应用侧跟踪点 | `frameworks/base/core/java/android/os/Trace.java` |

文中命令依据源码和官方文档整理，没有附某台设备的输出，字段会随系统版本变化。

## 2. 三种工具的关系

![logcat、dumpsys、Perfetto 的数据来源](/img/bill/tutorials/tools/observing.svg)
{: .diagram}

| 工具 | 回答的问题 | 数据形式 | 局限 |
|---|---|---|---|
| logcat | 发生过什么 | 按时间排列的文本 | 只有代码里打印过的内容 |
| dumpsys | 现在是什么状态 | 某一时刻的快照 | 看不到过程 |
| Perfetto | 时间花在哪里 | 带纳秒时间戳的跟踪记录 | 需要在问题发生时抓取 |

## 3. logcat

### 3.1 数据来源

`Log.d()` 通过 [println_native](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/android_util_Log.cpp) 进入 C++：

```cpp
int res = __android_log_buf_write(bufID, (android_LogPriority)priority, tag, msg);
```

日志写入 `logd` 进程，保存在内存里的几个环形缓冲区中。缓冲区满后旧日志会被清理，因此问题发生后应尽快导出。

| 缓冲区 | 内容 |
|---|---|
| `main` | 应用日志 |
| `system` | 框架日志（`Slog`） |
| `crash` | 崩溃堆栈 |
| `events` | 结构化事件，例如 `am_proc_start` |
| `radio` | 通信模块日志 |

### 3.2 常用命令

```sh
adb logcat -v threadtime                  # 显示日期、PID、TID
adb logcat --pid=$(adb shell pidof -s com.example.app)
adb logcat -b crash -d                    # 导出崩溃日志后退出
adb logcat -b events -s am_proc_start,am_proc_died
adb logcat ActivityTaskManager:I '*:S'    # 只看一个标签
adb logcat -G 16M                         # 增大缓冲区
```

`-v threadtime` 输出中的 PID 和 TID 很有用。主线程的 TID 等于 PID，据此可以判断一行日志是否来自主线程。

`events` 缓冲区由系统在关键节点写入，格式稳定，比搜索普通日志更适合确认进程启动、死亡、Activity 切换的先后顺序。

## 4. dumpsys

### 4.1 原理

每个 Binder 服务都可以实现 `dump()` 方法。[startDumpThread](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/cmds/dumpsys/dumpsys.cpp) 先查到服务，再把管道的写端传给它：

```cpp
sp<IBinder> service = sm_->checkService(serviceName);
// ...
status_t err = service->dump(remote_end.get(), args);
```

输出由服务进程自己写入管道，`dumpsys` 只负责转发。由此可知：

- 输出格式由各服务决定，没有统一规范。
- 服务持锁卡死时，`dumpsys` 也会等待，直到超时。
- 参数会原样传给服务，不同服务支持的参数不同，多数支持 `-h`。

### 4.2 常用命令

| 命令 | 用途 |
|---|---|
| `dumpsys -l` | 列出所有服务 |
| `dumpsys --pid <服务>` | 查看服务所在进程 |
| `dumpsys --thread <服务>` | 查看服务进程的 Binder 线程使用情况 |
| `dumpsys -t 30 <服务>` | 设置超时秒数 |
| `dumpsys activity activities` | 任务栈和 Activity 状态 |
| `dumpsys activity processes` | 进程优先级 |
| `dumpsys window windows` | 窗口列表 |
| `dumpsys package <包名>` | 安装信息和权限 |
| `dumpsys meminfo <包名>` | 内存占用 |
| `dumpsys gfxinfo <包名>` | 帧耗时统计 |
| `dumpsys media.audio_flinger` | 音频线程和音轨 |
| `dumpsys SurfaceFlinger` | 图层和显示状态 |

看不懂某个字段时，用字段名在服务的 `dump()` 实现中搜索，通常能直接找到对应的成员变量。这也是从现象进入源码的一条捷径。

## 5. Perfetto

### 5.1 数据来源

Perfetto 把多种来源的数据放到同一条时间轴上：

- 内核 ftrace：线程调度、唤醒、Binder 事务、CPU 频率。
- atrace：框架和应用里的跟踪点。
- 其他数据源：内存、日志、功耗、帧时间线等。

应用可以用 `Trace` 添加自己的跟踪点，[Trace.beginSection](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/Trace.java) 的实现如下：

```java
public static void beginSection(@NonNull String sectionName) {
    if (isTagEnabled(TRACE_TAG_APP)) {
        if (sectionName.length() > MAX_SECTION_NAME_LEN) {
            throw new IllegalArgumentException("sectionName is too long");
        }
        nativeTraceBegin(TRACE_TAG_APP, sectionName);
    }
}
```

没有抓取时，`isTagEnabled()` 直接返回 `false`，开销很小。`beginSection()` 和 `endSection()` 必须在同一线程成对出现，跨线程的过程使用 `beginAsyncSection()`。

### 5.2 抓取

命令行的简单模式：

```sh
adb shell perfetto -o /data/misc/perfetto-traces/demo.perfetto-trace \
    -t 10s -b 64mb \
    sched freq idle am wm gfx view input binder_driver
adb pull /data/misc/perfetto-traces/demo.perfetto-trace
```

最后一行是要打开的类别。`sched` 用来看线程何时运行、何时等待，几乎每次都需要。

应用自己的 `Trace` 需要按包名打开，在简单模式后加 `--app com.example.app`。

抓到的文件用 [ui.perfetto.dev](https://ui.perfetto.dev) 打开。没有命令行环境时，也可以使用开发者选项中的“系统跟踪”。

### 5.3 看图的顺序

![在 Perfetto 中定位耗时的步骤](/img/bill/tutorials/tools/perfetto-steps.svg)
{: .diagram}

线程状态的含义：

| 状态 | 含义 | 常见原因 |
|---|---|---|
| Running | 正在 CPU 上执行 | 代码本身耗时 |
| Runnable | 可以执行，在等 CPU | 负载高、优先级低 |
| Sleeping | 主动等待 | 等锁、等 Binder 回复、等消息 |
| Uninterruptible Sleep | 不可中断的等待 | 磁盘 I/O、缺页 |

同样是 100 ms 的卡顿，处于 Running 和 Sleeping 要查的方向完全不同。前者看代码，后者看它在等谁。

### 5.4 用 SQL 统计

Perfetto 的记录可以用 SQL 查询。下面的语句列出耗时最长的 Binder 调用：

```text
INCLUDE PERFETTO MODULE android.binder;
SELECT client_process, server_process, aidl_name,
       client_dur / 1e6 AS client_ms, server_dur / 1e6 AS server_ms
FROM android_binder_txns
WHERE is_sync
ORDER BY client_dur DESC LIMIT 20;
```

`client_ms` 明显大于 `server_ms` 时，说明时间花在了等待服务端线程或调度上，而不是服务端的业务代码。

## 6. 按问题选择工具

| 问题 | 先用 | 再用 |
|---|---|---|
| App 崩溃 | `logcat -b crash` | 源码 |
| 功能没有生效 | `dumpsys <服务>` 看状态是否改变 | logcat 找拒绝原因 |
| 启动慢、掉帧 | Perfetto | `dumpsys gfxinfo` |
| 无响应（ANR） | `logcat -b events` 看 `am_anr` | ANR 堆栈和 Perfetto |
| 进程被杀 | `logcat -b events` 看 `am_kill`、`am_proc_died` | `dumpsys activity exit-info` |
| 没有声音 | `dumpsys media.audio_flinger` | `dumpsys audio` |

定位问题时，先确定“应该出现哪条日志、哪个状态”，再去设备上找。先抓一大份日志再逐行看，通常更慢。

## 7. 小结

- logcat 记录事件，dumpsys 给出当前状态，Perfetto 展示时间关系。
- `dumpsys` 的内容由服务自己生成，可以用字段名反查源码。
- 分析耗时先看线程状态，再决定查代码还是查等待对象。

## 8. 参考

- [Logcat 命令行工具](https://developer.android.com/tools/logcat)
- [dumpsys](https://developer.android.com/tools/dumpsys)
- [Perfetto 文档](https://perfetto.dev/docs/)
- [常用调试方法](/2025/04/08/常用调试方法/)
