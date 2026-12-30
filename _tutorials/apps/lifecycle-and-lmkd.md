---
title: "生命周期与 lmkd"
summary: 系统如何计算进程优先级，lmkd 如何在内存不足时选择要结束的进程。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 应用管理
---

## 1. 背景

用户离开应用后，进程通常不会立刻退出，下次打开可以更快。但内存有限，系统需要决定保留谁、结束谁。

本文分析生命周期状态怎样影响进程优先级，以及 `lmkd` 怎样据此回收内存。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 优先级计算 | `frameworks/base/services/core/java/com/android/server/am/`：`OomAdjuster.java`、`OomAdjusterImpl.java` |
| 优先级常量、与 lmkd 通信 | 同目录 `ProcessList.java` |
| 内存回收 | `system/memory/lmkd/lmkd.cpp` |

## 2. 整体流程

![从生命周期变化到进程被结束](/img/bill/tutorials/apps/lmkd-flow.svg)
{: .diagram}

分工很清楚：`system_server` 知道每个进程对用户有多重要，`lmkd` 知道内存是否紧张。前者持续更新分数，后者在需要时按分数选择。

## 3. 进程优先级

### 3.1 oom_adj

每个进程有一个 `oom_score_adj` 分数，数值越大越先被结束。常量定义在 [ProcessList](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/am/ProcessList.java)：

| 常量 | 值 | 含义 |
|---|---|---|
| `NATIVE_ADJ` | -1000 | 不由系统管理的 Native 进程 |
| `SYSTEM_ADJ` | -900 | `system_server` |
| `PERSISTENT_PROC_ADJ` | -800 | 常驻系统应用，例如电话 |
| `FOREGROUND_APP_ADJ` | 0 | 正在使用的前台应用 |
| `VISIBLE_APP_ADJ` | 100 | 有可见 Activity，但不在最前 |
| `PERCEPTIBLE_APP_ADJ` | 200 | 用户能感知，例如后台播放音乐 |
| `SERVICE_ADJ` | 500 | 有正在运行的后台服务 |
| `HOME_APP_ADJ` | 600 | 桌面 |
| `PREVIOUS_APP_ADJ` | 700 | 上一个使用的应用 |
| `CACHED_APP_MIN_ADJ` | 900 | 缓存进程，随时可以结束 |

### 3.2 如何计算

[OomAdjusterImpl](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/am/OomAdjusterImpl.java) 先根据进程自身的状态给出初始值，例如正在显示的应用：

```java
if (app == topApp && PROCESS_STATE_CUR_TOP == PROCESS_STATE_TOP) {
    // The last app on the list is the foreground app.
    adj = FOREGROUND_APP_ADJ;
```

有可见 Activity 的进程，由 [onVisibleActivity](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/am/OomAdjuster.java) 提高优先级：

```java
if (mAdj > VISIBLE_APP_ADJ) {
    mAdj = VISIBLE_APP_ADJ;
    mAdjType = "vis-activity";
```

再根据连接关系调整：前台应用绑定了另一个进程的 Service，被绑定的进程也会相应提高，因为结束它会直接影响前台应用。ContentProvider 同理。

![进程优先级沿绑定关系传递](/img/bill/tutorials/apps/adj-propagation.svg)
{: .diagram}

除 `adj` 外，同一次计算还得出两个结果：

| 结果 | 用途 |
|---|---|
| `procState` | 进程状态，决定网络、后台启动等限制 |
| 调度组 | 决定可用的 CPU 核和时间片 |

### 3.3 触发时机

Activity 切换、Service 启动和绑定、广播开始和结束都会触发计算。应用回到后台后，优先级会逐步降低，不是立刻变为缓存进程。

## 4. 缓存进程与冻结

缓存进程不会显示任何内容，但仍可能在后台占用 CPU。Android 11 起支持冻结：进入缓存状态一段时间后，系统通过 cgroup 暂停它的全部线程。

被冻结的进程保留内存，不执行代码。再次打开时解冻，不需要重新创建进程。需要处理 Binder 同步请求等情况时，系统会解冻或直接结束它。

因此应用在后台的定时任务可能完全停止。必须在后台执行的工作，应使用 WorkManager 或前台服务。

## 5. 分数下发

[ProcessList.setOomAdj](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/am/ProcessList.java) 通过 Socket 把结果发给 `lmkd`：

```java
buf.putInt(LMK_PROCPRIO);
buf.putInt(pid);
buf.putInt(uid);
buf.putInt(amt);
writeLmkd(buf, null);
```

`lmkd` 收到后写入 `/proc/<pid>/oom_score_adj`，并在自己的表中按分数记录进程。写入内核的分数在 `lmkd` 来不及处理时仍有用：内核自己的 OOM Killer 也参考它。

## 6. lmkd

### 6.1 监听内存压力

`lmkd` 使用 PSI（Pressure Stall Information）判断内存是否紧张。PSI 由内核统计任务因等待内存而停顿的时间，比单纯看剩余内存更能反映对用户的影响。

默认阈值见 [lmkd.cpp 的 DEF_PARTIAL_STALL](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/memory/lmkd/lmkd.cpp)：

```cpp
#define DEF_PARTIAL_STALL 70
// ...
#define DEF_COMPLETE_STALL 700
```

| 类型 | 含义 | 默认阈值 |
|---|---|---|
| partial | 至少有一个任务因内存停顿 | 1 秒窗口内 70 ms |
| complete | 所有非空闲任务同时停顿 | 1 秒窗口内 700 ms |

低内存设备的 partial 默认为 200 ms，设备可以用 `ro.lmk.*` 属性修改。

### 6.2 决定是否结束进程

收到压力事件后，`lmkd` 读取 `/proc/meminfo`、`/proc/vmstat` 等信息，按顺序判断：

| 条件 | 含义 |
|---|---|
| 交换空间不足，且页缓存反复换入换出 | 继续回收已经没有效果 |
| 剩余内存低于水位线，且交换空间不足 | 没有更多空间可用 |
| 剩余内存低于水位线，且颠簸严重 | 系统大量时间用于重新读入页面 |
| 直接回收持续过久 | 应用线程被迫自己回收内存 |

多数条件下有一层保护，只有情况严重时才会结束用户能感知的进程：

```cpp
/* Do not kill perceptible apps unless below min watermark or heavily thrashing */
if (wmark > WMARK_MIN && thrashing < thrashing_critical_pct) {
    min_score_adj = PERCEPTIBLE_APP_ADJ + 1;
}
```

### 6.3 选择进程

[find_and_kill_process](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/memory/lmkd/lmkd.cpp) 从最高分开始向下查找：

```cpp
for (i = OOM_SCORE_ADJ_MAX; i >= min_score_adj; i--) {
    // ...
    if (!choose_heaviest_task && i <= PERCEPTIBLE_APP_ADJ) {
        // ...
        choose_heaviest_task = true;
    }
    while (true) {
        procp = choose_heaviest_task ?
            proc_get_heaviest(i) : proc_adj_tail(i);
```

- 分数较高时，同分的进程取队尾，也就是较早加入的。
- 到了用户能感知的级别，改为选占用内存最多的，尽量少结束几个。

每次结束一个进程，等内存释放后再重新评估，而不是一次结束很多。

## 7. 对应用的影响

### 7.1 进程死亡时没有回调

`lmkd` 使用 `SIGKILL`，应用没有机会执行代码，`onDestroy()` 不会被调用。需要保存的状态应在 `onStop()` 之前或 `onSaveInstanceState()` 中处理，重要数据应及时写入磁盘。

### 7.2 恢复过程

进程死亡后，任务和 `ActivityRecord` 仍保留在 `system_server` 中，包括保存的状态。用户返回时系统重新创建进程和 Activity，并把 `Bundle` 传给 `onCreate()`。静态变量和单例则全部丢失。

可以用下面的方法模拟：

```sh
# 先把应用切到后台
adb shell am kill com.example.app
# 再从最近任务中打开，检查界面是否恢复
```

`am kill` 只结束可以安全结束的后台进程，效果接近 `lmkd`。`am force-stop` 会结束任务中的 Activity，保存的状态随之丢失，不能用于这项测试。

### 7.3 降低被结束的概率

- 减少内存占用，在 `onTrimMemory()` 中释放缓存。
- 用户能感知的长时间工作使用前台服务，这会提高优先级。
- 不要用互相拉起等方式保活，系统会限制这类行为，也会增加整机的内存压力。

## 8. 观察

```sh
adb shell dumpsys activity processes | grep -E "oom|adj" 
adb shell dumpsys activity oom                 # 按优先级排列的进程
adb shell cat /proc/<pid>/oom_score_adj
adb logcat -b events -s am_kill,am_proc_died,killinfo
adb logcat -s lowmemorykiller                  # lmkd 的日志
adb shell dumpsys activity exit-info com.example.app
adb shell cat /proc/pressure/memory            # PSI，需要权限
```

`exit-info` 中的 `REASON_LOW_MEMORY` 表示由低内存引起，可以与崩溃、ANR 区分开。

## 9. 小结

- `system_server` 按生命周期状态和绑定关系计算 `oom_adj`，数值越大越先被结束。
- `lmkd` 用 PSI 判断内存压力，从分数最高的进程开始选择。
- 缓存进程可能先被冻结，内存紧张时再被结束。
- 进程随时可能在没有回调的情况下退出，状态应提前保存。

## 10. 参考

- [Android lmkd 分析](/2019/04/08/android-lmkd/)：2019 年的旧文，基于 vmpressure，当前默认使用 PSI。
- [Low Memory Killer Daemon](https://source.android.com/docs/core/perf/lmkd)
- [进程和应用生命周期](https://developer.android.com/guide/components/activities/process-lifecycle)
