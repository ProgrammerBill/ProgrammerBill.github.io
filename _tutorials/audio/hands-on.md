---
title: "观察并测量音频链路"
summary: 用 dumpsys、Perfetto 和 tinyalsa 找到一次播放使用的线程、缓冲区和硬件参数。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 音频
---

## 1. 背景

本文给出观察一次播放的完整步骤：播放一段固定频率的声音，找到它对应的混音线程和缓冲区参数，再计算理论延迟。

> 本文尚未附真机输出。命令和字段名根据 Android 16 源码整理，不同厂商的系统可能有差异。

需要的环境：

- 已开启 USB 调试的设备。
- 任意能够播放音乐的应用，或下面的测试代码。
- 第 5 节读取内核信息可能需要 `userdebug` 系统的 root 权限。

![观察点与对应的工具](/img/bill/tutorials/audio/observe.svg)
{: .diagram}

## 2. 产生稳定的声音

测试代码生成 440 Hz 正弦波。固定频率的声音中，断音和变调都很容易听出来：

```kotlin
// 示意代码：在工作线程中运行
val rate = 48000
val track = AudioTrack.Builder()
    .setAudioAttributes(AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA).build())
    .setAudioFormat(AudioFormat.Builder()
        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
        .setSampleRate(rate)
        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
    .build()
val buffer = ShortArray(480)             // 10 ms
var n = 0L
track.play()
while (running) {
    for (i in buffer.indices) {
        buffer[i] = (sin(2 * PI * 440 * n++ / rate) * 8000).toInt().toShort()
    }
    track.write(buffer, 0, buffer.size)
}
track.release()
```

振幅取 8000，约为最大值的四分之一，避免声音过大。`n` 连续累加，保证相邻两块数据的相位连续，否则每 10 ms 会出现一次爆音。

## 3. 查看策略与输出线程

播放过程中执行：

```sh
adb shell dumpsys audio | less                  # 音量、焦点、播放器列表
adb shell dumpsys media.audio_policy | less     # 设备、输出流、路由
adb shell dumpsys media.audio_flinger | less    # 线程与音轨
```

在 `media.audio_flinger` 的输出中，每个线程有一段信息。先找到 `Standby: no` 的线程，再看这些字段：

| 字段 | 含义 |
|---|---|
| `Sample rate` | 输出流的采样率 |
| `HAL frame count` | HAL 每次写入的帧数 |
| `Normal frame count` | 普通混音周期的帧数 |
| `Processing format` | 混音使用的格式 |
| `Output devices` | 当前输出设备 |
| `Total writes` | 累计写入次数，连续执行两次可判断线程是否在运行 |

字段来自 [ThreadBase::dumpBase_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.cpp) 等函数，阅读源码可以确认每个值的来源。

线程信息之后是音轨表，包含会话编号、格式、采样率、音量、缓冲区大小和 underrun 计数。按应用的 uid 或会话编号找到自己的音轨。

## 4. 计算周期与延迟

用上一步的数值计算：

```text
HAL 周期  = HAL frame count / Sample rate
混音周期  = Normal frame count / Sample rate
应用缓冲  = 音轨缓冲区帧数 / 音轨采样率
```

例如 HAL frame count 为 192、采样率 48000 时，周期为 4 ms；Normal frame count 为 960 时，周期为 20 ms。这组数字仅用于说明算法，应以自己设备的输出为准。

应用中可以同时读取：

| 方法 | 内容 |
|---|---|
| `getBufferSizeInFrames()` | 当前使用的缓冲区大小 |
| `getUnderrunCount()` | 数据不足的次数 |
| `getTimestamp()` | 某一帧到达设备的时刻 |

由时间戳估算延迟：

```text
当前播放帧 = 时间戳帧 + (现在时刻 - 时间戳时刻) × 采样率
延迟       = (已写入帧 - 当前播放帧) / 采样率
```

计算时要使用同一种时钟。`AudioTimestamp.nanoTime` 默认对应 `System.nanoTime()`。

## 5. 查看内核参数

使用 ALSA 的设备上，可以确认硬件实际采用的参数：

```sh
adb shell cat /proc/asound/cards
adb shell cat /proc/asound/pcm
adb shell cat /proc/asound/card0/pcm0p/sub0/hw_params
adb shell cat /proc/asound/card0/pcm0p/sub0/status
```

- `hw_params` 在设备关闭时显示 `closed`，播放时显示格式、采样率、周期大小和缓冲区大小。
- 声卡和设备编号因机型而异，先从前两条命令的输出中确定。
- 商用系统可能禁止 shell 用户读取，此时会提示权限不足。

厂商系统带有 tinyalsa 工具时，还可以用 `tinymix` 查看通路控制项。修改控制项会直接改变硬件状态，只读查看即可，不建议在不了解含义时写入。

## 6. 用 Perfetto 观察时序

```sh
adb shell perfetto -o /data/misc/perfetto-traces/audio.perfetto-trace \
    -t 10s -b 64mb sched freq audio
adb pull /data/misc/perfetto-traces/audio.perfetto-trace
```

在 [ui.perfetto.dev](https://ui.perfetto.dev) 中打开，展开 `audioserver` 进程：

| 观察内容 | 说明 |
|---|---|
| `AudioOut_` 开头的线程 | 普通混音线程，数字为输出流编号 |
| `FastMixer` 线程 | 唤醒间隔应接近 HAL 周期 |
| 线程处于 Runnable 的时间 | 过长说明 CPU 被抢占 |
| `write` 切片 | 写入耗时，阻塞在其中属于正常节流 |

## 7. 对照实验

每次只改变一个条件，记录第 3、4 节的数值：

| 改变 | 预期 | 验证的内容 |
|---|---|---|
| 测试代码改为 44100 Hz | 输出线程采样率不变 | 发生了重采样 |
| 设置 `PERFORMANCE_MODE_LOW_LATENCY` | 音轨可能出现在 Fast Track 中 | 低延迟条件 |
| 写入前 `sleep` 500 ms | underrun 计数增加，听到断音 | 数据不足的表现 |
| 切换到蓝牙耳机 | 输出线程或设备改变，延迟变大 | 路由切换 |

预期由源码推断得出，若与实际不符，以实际输出为准，并进一步查找原因。

## 8. 小结

- `dumpsys media.audio_flinger` 给出线程、周期和音轨，是最重要的观察入口。
- 帧数除以采样率，可以把所有缓冲区换算为时间。
- 内核 `hw_params` 反映硬件的真实参数，与上层对照可以发现格式转换。
- 对照实验每次只改变一个条件。

## 9. 参考

- [音频调试](https://source.android.com/docs/core/audio/debugging)
- [测量音频延迟](https://source.android.com/docs/core/audio/latency/measure)
- [音频常见问题分析](/android/audio/troubleshooting/)
