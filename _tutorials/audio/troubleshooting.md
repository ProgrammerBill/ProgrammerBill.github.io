---
title: "音频常见问题分析"
summary: 无声、断音、变调、延迟高、路由错误：按数据通路逐层定位的方法。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 音频
---

## 1. 背景

音频问题的现象往往相似，但原因可能在任何一层。有效的方法是沿数据通路逐层确认“数据到了没有、对不对”，找到第一个出错的位置。

本文按现象整理排查步骤，原理见[从 AudioTrack 到扬声器](/android/audio/trace-playback/)。

> 本文尚未附真机输出。步骤根据 Android 16 源码整理。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 客户端 | `frameworks/av/media/libaudioclient/AudioTrack.cpp` |
| 混音线程 | `frameworks/av/services/audioflinger/Threads.cpp` |
| 策略 | `frameworks/av/services/audiopolicy/managerdefault/AudioPolicyManager.cpp` |

## 2. 排查顺序

![音频问题的分层排查](/img/bill/tutorials/audio/troubleshoot.svg)
{: .diagram}

先保存现场，再开始操作。重启播放或插拔设备可能让问题消失：

```sh
adb shell dumpsys audio                 > audio.txt
adb shell dumpsys media.audio_policy    > policy.txt
adb shell dumpsys media.audio_flinger   > flinger.txt
adb logcat -d -b all                    > logcat.txt
```

## 3. 没有声音

| 检查 | 方法 | 说明 |
|---|---|---|
| 应用是否在播放 | `dumpsys audio` 中的播放器状态 | 没有 `started` 状态，问题在应用 |
| 是否失去焦点 | `dumpsys audio` 的焦点栈 | 应用可能主动暂停或降低音量 |
| 音量 | 系统音量、音轨音量、静音标志 | 任何一级为 0 都没有声音 |
| 是否有对应音轨 | `media.audio_flinger` 的音轨表 | 没有则创建失败，查日志 |
| 线程是否运行 | 连续两次比较 `Total writes` | 不变说明线程停在写入或待机 |
| 输出设备 | `Output devices` | 可能输出到了其他设备 |
| 内核设备 | `/proc/asound` 下的 `status` | `RUNNING` 说明 DMA 在工作 |

如果线程在写入，内核 DMA 也在运行，而扬声器没有声音，问题多半在 mixer 通路、功放或硬件。

数据本身是静音也会造成“无声”。例如录音权限不足时，系统可能返回全零数据，再播放自然没有声音。

## 4. 断音与卡顿

先判断是哪一级没有及时提供数据：

| 现象 | 位置 | 常见原因 |
|---|---|---|
| 音轨 underrun 计数增加 | 应用 | 解码慢、GC、写入线程优先级低 |
| 日志有 `BUFFER TIMEOUT` | 应用 | 长时间没有写入 |
| 音轨正常，HAL 写入延迟 | 混音线程或 HAL | CPU 抢占、效果处理耗时 |
| 内核 `status` 出现 `XRUN` | HAL 与驱动之间 | 写入不及时，周期过小 |

`BUFFER TIMEOUT` 的来源见 [prepareTracks_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.cpp)：

```cpp
ALOGI("%s BUFFER TIMEOUT: remove track(%d) from active list due to underrun"
```

音轨因此被停用后，客户端再次写入时会自动重启。源码在 [AudioTrack::releaseBuffer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudioclient/AudioTrack.cpp) 中，日志为 `disabled due to previous underrun, restarting`。

处理原则：

- 应用侧提前解码，写入线程只做拷贝。
- 不在音频回调中加锁、分配内存、读写文件或打印大量日志。
- 适当加大缓冲区。`AudioTrack` 可以根据 `getUnderrunCount()` 动态调整。

加大缓冲区能掩盖偶发抖动，但不能解决平均处理速度不足。应先确认处理一块数据的耗时小于这块数据的播放时长。

## 5. 变调、变速或噪声

| 现象 | 原因 | 计算 |
|---|---|---|
| 音调偏高且变快 | 低采样率数据按高采样率播放 | 44.1k 按 48k 播放，约 1.088 倍 |
| 音调偏低且变慢 | 相反 | 48k 按 44.1k 播放，约 0.919 倍 |
| 速度为 2 倍或 0.5 倍 | 声道数错误 | 单声道数据按双声道解释，速度为 2 倍 |
| 强烈噪声 | 采样格式或字节序错误 | 16 位数据按浮点解释 |
| 周期性爆音 | 两块数据相位不连续，或缓冲区边界错误 | 爆音间隔通常等于一个缓冲区时长 |

用已知频率的正弦波测试，录下输出并测量频率，可以根据比值直接判断哪两个采样率混用。

爆音的间隔很有用。间隔 20 ms 指向普通混音周期，间隔 4 ms 指向 HAL 周期，与应用写入块大小一致则指向应用。

## 6. 延迟过高

1. 确认是否使用低延迟路径。日志中的 `AUDIO_OUTPUT_FLAG_FAST denied` 列出了未满足的条件，见 [PlaybackThread::createTrack_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.cpp)。
2. 使用设备原生采样率，由 `AudioManager.PROPERTY_OUTPUT_SAMPLE_RATE` 取得。
3. 检查应用自身的缓冲。播放器常常预缓冲几百毫秒，远大于系统延迟。
4. 确认输出设备。蓝牙音频的编码和重传会增加较多延迟，不受 `AudioTrack` 参数控制。

音效可能使低延迟标志被取消。`createTrack_l()` 会检查同一会话上效果链的兼容性。

## 7. 输出到错误的设备

策略结果由用途、已连接设备和强制设置共同决定。检查顺序：

1. `dumpsys audio` 中，设备是否被识别为已连接。
2. `dumpsys media.audio_policy` 中，设备是否出现在可用设备列表。
3. 应用设置的 `AudioAttributes` 是否正确。用途设为通知的音乐，会按通知的规则路由。
4. 是否有应用调用了 `setCommunicationDevice()` 或处于通话模式。通话模式会改变多种声音的路由。

入口函数为 [getOutputForAttr](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audiopolicy/managerdefault/AudioPolicyManager.cpp)。

## 8. audioserver 异常退出

`audioserver` 崩溃或被监控机制重启后，已有的 `AudioTrack` 失效，客户端库会尝试重新创建。表现为短暂无声，随后恢复。

```sh
adb shell ps -A -o PID,ETIME,NAME | grep audioserver
adb logcat -d -b crash
adb shell ls -t /data/tombstones
```

运行时间明显短于系统运行时间，说明发生过重启。崩溃堆栈位于 tombstone 中，读取通常需要 root 权限，也可以从 `adb bugreport` 获得。HAL 无响应时，超时机制可能使 `audioserver` 主动退出，此时应继续检查 HAL 进程的堆栈。

## 9. 小结

| 现象 | 优先检查 |
|---|---|
| 无声 | 音轨是否存在，线程是否写入，输出设备 |
| 断音 | 哪一级发生 underrun |
| 变调 | 采样率、声道数、格式是否一致 |
| 延迟高 | 是否进入低延迟路径，应用缓冲大小 |
| 设备错误 | 用途、连接状态、通话模式 |

记录问题时，同时写明设备、系统版本、音频格式、输出设备和复现概率，这些信息决定了能否缩小范围。

## 10. 参考

- [音频调试](https://source.android.com/docs/core/audio/debugging)
- [AAOS Audio 学习记录](/2024/03/27/AAOS-Audio学习记录/)
- [Audio ALSA 编程记录](/2024/03/04/Audio-ALSA编程记录/)
