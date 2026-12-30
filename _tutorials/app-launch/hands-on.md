---
title: "测量并观察启动过程"
summary: 用 am start、events 日志和 Perfetto 测量启动耗时，并把耗时归到具体阶段。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 应用启动
---

## 1. 背景

前两篇分析了[启动的阶段](/android/app-launch/overview/)和[代码通路](/android/app-launch/trace-a-launch/)。本文说明怎样测量启动时间，并判断时间花在哪个阶段。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 启动耗时统计 | `frameworks/base/services/core/java/com/android/server/wm/ActivityMetricsLogger.java` |
| 事件日志定义 | `am/EventLogTags.logtags`、`wm/EventLogTags.logtags`、`frameworks/base/core/java/android/app/EventLogTags.logtags` |

本文尚未附真机输出。日志格式取自 AOSP 源码，字段可能因系统定制而不同。

## 2. 两个指标

![TTID 与 TTFD 在启动过程中的位置](/img/bill/tutorials/app-launch/metrics.svg)
{: .diagram}

| 指标 | 终点 | 由谁报告 |
|---|---|---|
| TTID（初始显示时间） | 首帧绘制完成 | 系统自动记录 |
| TTFD（完全显示时间） | 主要内容加载完成 | App 调用 `reportFullyDrawn()` |

首帧可能只有一个加载动画。TTID 很短不代表用户能开始使用，两个指标需要同时看。

## 3. 命令行测量

### 3.1 am start

```sh
adb shell am force-stop com.example.app
adb shell am start -W -n com.example.app/.MainActivity
```

`-W` 等待启动完成，输出包括：

| 字段 | 含义 |
|---|---|
| `LaunchState` | `COLD`、`WARM` 或 `HOT` |
| `TotalTime` | 从系统处理启动请求到首帧的时间 |
| `WaitTime` | `am` 命令从发出请求到收到结果的总时间，比 `TotalTime` 多出命令自身的调用开销 |

先确认 `LaunchState` 与预期一致，再比较时间。`force-stop` 后的首次启动才是冷启动。

### 3.2 Displayed 日志

系统每次启动都会打印，见 [logAppDisplayed](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/ActivityMetricsLogger.java)：

```java
sb.append("Displayed ");
sb.append(info.launchedActivityShortComponentName);
sb.append(" for user ");
sb.append(info.userId);
sb.append(": ");
TimeUtils.formatDuration(info.windowsDrawnDelayMs, sb);
Log.i(TAG, sb.toString());
```

```sh
adb logcat -s ActivityTaskManager | grep -E "Displayed|Fully drawn"
```

它不需要用命令启动，从桌面点击图标也会记录，更接近真实使用。

### 3.3 多次测量

单次结果受 CPU 频率、温度和文件缓存影响很大。建议至少测 10 次，比较中位数，并记录设备型号和编译类型。调试版应用关闭了部分优化，不能代表发布版的速度。

正式的对比使用 Jetpack Macrobenchmark，它会自动重复启动、控制编译状态，并给出统计结果。

## 4. 用 events 日志划分阶段

```sh
adb logcat -b events -v threadtime -s \
    wm_create_activity,am_proc_start,am_proc_bound,wm_restart_activity,\
wm_on_create_called,wm_on_resume_called,wm_activity_launch_time
```

各事件与代码的对应关系：

| 事件 | 进程 | 对应的位置 |
|---|---|---|
| `wm_create_activity` | `system_server` | `ActivityStarter` 创建新的 Activity |
| `am_proc_start` | `system_server` | 已请求 Zygote 创建进程 |
| `am_proc_bound` | `system_server` | 新进程已报到 |
| `wm_restart_activity` | `system_server` | 通知 App 创建 Activity |
| `wm_on_create_called` | App | `onCreate()` 执行完 |
| `wm_on_resume_called` | App | `onResume()` 执行完 |
| `wm_activity_launch_time` | `system_server` | 首帧完成，附带总耗时 |

相邻事件的时间差就是对应阶段的耗时。ContentProvider 和 `Application.onCreate()` 的耗时落在哪一段，取决于系统何时下发 Activity：

- 系统等待 `finishAttachApplication()` 时，落在 `am_proc_bound` 与 `wm_restart_activity` 之间。
- 提前下发时，落在 `wm_restart_activity` 与 `wm_on_create_called` 之间。

可以在 Perfetto 中用 `bindApplication` 切片确认。

## 5. 用 Perfetto 定位原因

### 5.1 抓取

```sh
adb shell am force-stop com.example.app
adb shell perfetto -o /data/misc/perfetto-traces/launch.perfetto-trace \
    -t 10s -b 64mb --app com.example.app \
    sched freq am wm gfx view dalvik binder_driver res
```

抓取期间点击图标，然后导出文件，在 [ui.perfetto.dev](https://ui.perfetto.dev) 打开。

### 5.2 找到关键切片

`Android App Startups` 轨道标出了启动的时间范围。展开 App 主线程，依次能看到：

| 切片 | 阶段 |
|---|---|
| `bindApplication` | 绑定应用 |
| `activityStart` | 创建 Activity，包含 `onCreate()` |
| `activityResume` | `onResume()` |
| `Choreographer#doFrame` | 第一次遍历 |
| `DrawFrame`（RenderThread） | 首帧渲染 |

这些名称来自 `ActivityThread` 和渲染代码中的跟踪点，可以在源码中直接搜索到。

### 5.3 判断原因

![由现象判断启动慢的原因](/img/bill/tutorials/app-launch/diagnosis.svg)
{: .diagram}

| 观察到的现象 | 可能原因 | 处理方向 |
|---|---|---|
| `bindApplication` 内有很多小切片 | 第三方库集中初始化 | 推迟或移到后台 |
| 主线程长时间 Uninterruptible Sleep | 读取文件、加载 so | 减少启动时的 I/O |
| 主线程 Sleeping，内有 `binder transaction` | 同步等待系统服务 | 减少或缓存调用 |
| 主线程 Runnable 比例高 | 后台线程抢占 CPU | 减少启动期的线程 |
| 大量 `VerifyClass`、JIT 活动 | 代码没有预先编译 | 使用 Baseline Profile |
| `inflate` 很长 | 布局复杂 | 简化首屏，延迟加载 |

### 5.4 SQL 查询

```text
INCLUDE PERFETTO MODULE android.startup.startups;
SELECT package, startup_type, dur / 1e6 AS dur_ms
FROM android_startups;
```

## 6. 添加自己的标记

系统的切片只到框架层。要看清 `Application.onCreate()` 内部，需要自己添加：

```kotlin
override fun onCreate() {
    super.onCreate()
    trace("initNetwork") { initNetwork() }   // androidx.tracing
    trace("initImageLoader") { initImageLoader() }
}
```

主要内容加载完成后调用 `reportFullyDrawn()`，系统会打印 `Fully drawn` 日志，也能在 Perfetto 中看到终点。

## 7. 一个分析顺序

1. 用 `am start -W` 确认启动类型，多次测量取中位数。
2. 用 events 日志确定最慢的阶段。
3. 在 Perfetto 中看该阶段主线程的状态，区分执行代码、等待 CPU、等待 I/O 和等待 Binder。
4. 修改后在相同条件下重新测量。

`Application` 之前的阶段由系统决定，应用能影响的主要是 `bindApplication` 之后的部分。

## 8. 小结

- TTID 由系统记录，TTFD 需要应用调用 `reportFullyDrawn()`。
- `am start -W` 和 `Displayed` 日志给出总时间，events 日志给出阶段，Perfetto 给出原因。
- 比较前先确认启动类型、编译类型和测量次数一致。

## 9. 参考

- [应用启动时间](https://developer.android.com/topic/performance/vitals/launch-time)
- [Macrobenchmark](https://developer.android.com/topic/performance/benchmarking/macrobenchmark-overview)
- [用 logcat、dumpsys 和 Perfetto 观察系统](/android/tools/observing/)
