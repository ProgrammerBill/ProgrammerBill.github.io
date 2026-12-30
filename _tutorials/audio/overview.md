---
title: "Android 音频全景"
summary: 从 AudioTrack 到声卡驱动的分层结构，以及策略与数据两条路径的分工。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 音频
---

## 1. 背景

Android 的音频系统要同时完成两件事：决定声音从哪个设备输出，以及把多个应用的数据混合后稳定地送到硬件。前者是策略，后者是数据传输，两者由不同的组件负责。

本文说明整体结构。[后续文章](/android/audio/trace-playback/)跟踪一次播放的源码。

涉及的主要源文件：

| 内容 | 路径 |
|---|---|
| Java API | `frameworks/base/media/java/android/media/` |
| 客户端库 | `frameworks/av/media/libaudioclient/` |
| 混音与传输 | `frameworks/av/services/audioflinger/` |
| 路由策略 | `frameworks/av/services/audiopolicy/` |
| HAL 接口 | `hardware/interfaces/audio/aidl/` |

## 2. 整体框架

![Android 音频系统分层框架](/img/bill/tutorials/audio/framework.svg)
{: .diagram}

| 组件 | 进程 | 职责 |
|---|---|---|
| `AudioTrack` / `AudioRecord` | App | 播放和录音的客户端 |
| AudioService | `system_server` | 音量、音频焦点、设备连接状态 |
| AudioPolicyService | `audioserver` | 选择输出设备和输出流 |
| AudioFlinger | `audioserver` | 混音、重采样、写入 HAL |
| Audio HAL | 厂商进程 | 把标准接口转换为具体硬件的操作 |
| ALSA / ASoC | 内核 | 驱动 DMA、数字接口和编解码芯片 |

## 3. 策略与数据

### 3.1 AudioPolicyService：决定走哪里

应用用 `AudioAttributes` 描述用途，例如媒体、通话、闹钟。策略服务结合当前连接的设备选择输出：

![由用途到输出流的选择过程](/img/bill/tutorials/audio/policy.svg)
{: .diagram}

入口是 [AudioPolicyManager::getOutputForAttr](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audiopolicy/managerdefault/AudioPolicyManager.cpp)。设备有哪些输出、支持什么格式，由厂商的配置或 HAL 提供，策略代码本身不写死。

这也解释了一个常见现象：插着耳机时，闹钟会同时从扬声器和耳机响，而音乐只从耳机响。两者用途不同，策略也不同。

### 3.2 AudioFlinger：把数据送过去

每个打开的输出流或输入流对应 AudioFlinger 中的一个线程，输出线程的类型主要由输出标志决定：

| 线程 | 用途 |
|---|---|
| `MixerThread` | 混合多个应用的 PCM，最常用 |
| `DirectOutputThread` | 单个应用独占，不混音，例如多声道 HDMI 输出 |
| `OffloadThread` | 把压缩数据交给 DSP 解码，适合熄屏听歌 |
| `DuplicatingThread` | 同一份声音送往多个输出 |
| `MmapPlaybackThread` | 管理 MMAP 输出流，数据不经过它混合 |
| `BitPerfectThread` | 不改变采样数据，用于支持该能力的 USB 设备 |
| `RecordThread` | 录音 |

定义在 [Threads.h](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.h) 的 [MixerThread](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.h) 等类中。

## 4. 三个基本参数

| 参数 | 含义 | 常见值 |
|---|---|---|
| 采样率 | 每秒采样次数 | 44100、48000 Hz |
| 采样格式 | 每个采样的表示方式 | 16 位整数、32 位浮点 |
| 声道数 | 同时采样的通道数 | 1、2 |

一**帧**（frame）是同一时刻所有声道的采样。双声道 16 位时，一帧 4 字节。缓冲区大小用帧表示，可以直接换算为时间：

```text
时长 = 帧数 / 采样率
960 帧 / 48000 Hz = 20 ms

数据率 = 采样率 × 声道数 × 每采样字节数
48000 × 2 × 2 = 192000 字节/秒
```

很多音频问题都可以先用这两个公式判断。例如把 44100 Hz 的数据按 48000 Hz 播放，速度变为约 1.088 倍，音调随之升高。

## 5. 延迟与功耗

缓冲区越大，CPU 唤醒次数越少，越省电，但延迟越高。Android 提供多条路径供不同场景选择：

| 路径 | 特点 | 适用场景 |
|---|---|---|
| Deep Buffer | 缓冲区大，延迟高 | 音乐、视频 |
| 普通混音 | 折中 | 一般声音 |
| Fast Track | 由高优先级的 FastMixer 线程混音，周期短 | 按键音、游戏 |
| MMAP | App 直接写入与硬件共享的缓冲区 | 实时演奏 |
| Offload | 由 DSP 解码，CPU 可以睡眠 | 长时间听歌 |

MMAP 通过 AAudio 使用，需要硬件和驱动支持。App 只能提出要求，例如 `PERFORMANCE_MODE_LOW_LATENCY`，系统不满足条件时会退回普通路径，且不会报错。

## 6. HAL 与内核

Android 13 及以前的音频 HAL 使用 HIDL，Android 14 起提供 AIDL 接口。两种实现由 `libaudiohal` 统一包装，AudioFlinger 不需要区分。

AIDL 接口的核心是 [IModule](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:hardware/interfaces/audio/aidl/android/hardware/audio/core/IModule.aidl) 和流描述符 [StreamDescriptor](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:hardware/interfaces/audio/aidl/android/hardware/audio/core/StreamDescriptor.aidl)。音频数据不通过 Binder 传输，而是使用共享内存的快速消息队列。

内核侧的 ASoC 框架把声卡驱动分为三部分：

| 部分 | 内容 |
|---|---|
| Platform | SoC 侧的 DMA 和数字音频接口 |
| Codec | 编解码芯片 |
| Machine | 描述具体电路板的连接方式 |

HAL 通常使用 tinyalsa 打开 `/dev/snd/pcmC0D0p` 这样的节点，并通过 mixer 控制项切换通路。具体实现由厂商决定。

## 7. 音量在哪里生效

一次播放的最终音量来自多级控制：

![音量的各级控制](/img/bill/tutorials/audio/volume.svg)
{: .diagram}

排查“声音太小”或“没有声音”时，需要逐级确认，不能只看系统音量。

## 8. 阅读建议

1. 先读 `AudioTrack` 的创建和写入，理解共享内存。
2. 再读 AudioFlinger 的 `threadLoop()`，它是数据的主循环。
3. 然后读 AudioPolicyManager 的输出选择。
4. 最后结合具体设备看 HAL 和内核。

AudioFlinger 的初始化过程可以参考早期文章 [Audio 初始化流程](/2019/07/10/audio-initialize/)。该文基于较早的版本，类名和文件位置已有变化，主要流程仍可对照。

## 9. 小结

- AudioPolicyService 决定声音去哪里，AudioFlinger 负责把数据送过去，两者都在 `audioserver` 进程。
- 每个输出流对应一个线程，普通播放使用 `MixerThread`。
- 帧数除以采样率得到时长，是分析延迟和断音的基础。
- 低延迟和低功耗的要求相反，系统用不同路径分别满足。

## 10. 参考

- [Android 音频架构](https://source.android.com/docs/core/audio)
- [音频延迟](https://source.android.com/docs/core/audio/latency/latency)
- [AAudio](https://developer.android.com/ndk/guides/audio/aaudio/aaudio)
