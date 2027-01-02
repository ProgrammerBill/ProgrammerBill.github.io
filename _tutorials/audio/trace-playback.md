---
title: "从 AudioTrack 到扬声器"
summary: 跟踪一次 PCM 播放：创建音轨、写共享内存、混音线程取数据，直到写入 HAL。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 音频
---

## 1. 背景

[上一篇](/android/audio/overview/)介绍了音频系统的分层。本文跟踪一次普通的 PCM 播放，回答三个问题：音轨怎样创建，数据怎样跨进程，混音线程怎样工作。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 客户端 | `frameworks/av/media/libaudioclient/AudioTrack.cpp` |
| 服务端 | `frameworks/av/services/audioflinger/`：`AudioFlinger.cpp`、`Threads.cpp`、`Tracks.cpp` |
| 策略 | `frameworks/av/services/audiopolicy/managerdefault/AudioPolicyManager.cpp` |
| HAL 封装 | `frameworks/av/media/libaudiohal/impl/StreamHalAidl.cpp` |

## 2. 整体通路

![PCM 播放的数据通路](/img/bill/tutorials/audio/playback-path.svg)
{: .diagram}

创建和启动通过 Binder 调用，音频数据通过共享内存传递。每次 `write()` 都不需要 Binder。

## 3. 创建音轨

![创建音轨的调用过程](/img/bill/tutorials/audio/create-track.svg)
{: .diagram}

Java 的 `AudioTrack` 经 JNI 创建 Native 对象，后者在 [AudioTrack::createTrack_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudioclient/AudioTrack.cpp) 中请求 AudioFlinger：

```cpp
status = audioFlinger->createTrack(aidlInput.value(), response);
```

[AudioFlinger::createTrack](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/AudioFlinger.cpp) 先向策略服务询问应该使用哪个输出，再找到对应的线程创建音轨：

```cpp
lStatus = AudioSystem::getOutputForAttr(&localAttr, &output.outputId, sessionId, &streamType,
// ...
IAfPlaybackThread* thread = checkPlaybackThread_l(output.outputId);
// ...
track = thread->createTrack_l(client, streamType, localAttr, &output.sampleRate,
```

返回给客户端的内容包括共享内存、实际采样率和缓冲区大小。实际值可能与请求不同，应用应使用返回后的结果。

## 4. 输出线程的类型

策略服务打开输出时，AudioFlinger 根据标志创建线程，见 [openOutput_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/AudioFlinger.cpp)：

```cpp
} else if (*flags & AUDIO_OUTPUT_FLAG_COMPRESS_OFFLOAD) {
    thread = IAfPlaybackThread::createOffloadThread(this, outputStream, *output,
// ...
} else if ((*flags & AUDIO_OUTPUT_FLAG_DIRECT)
// ...
    thread = IAfPlaybackThread::createDirectOutputThread(this, outputStream, *output,
// ...
} else {
    thread = IAfPlaybackThread::createMixerThread(
```

以下按 `MixerThread` 分析。

## 5. 共享内存与写入

共享内存分为两部分：

| 部分 | 内容 |
|---|---|
| 控制块 `audio_track_cblk_t` | 读写位置、音量、状态标志 |
| 数据区 | 环形缓冲区，存放 PCM |

[AudioTrack::write](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudioclient/AudioTrack.cpp) 循环取得可写空间并拷贝：

```cpp
while (userSize >= mFrameSize) {
    audioBuffer.frameCount = userSize / mFrameSize;

    status_t err = obtainBuffer(&audioBuffer,
            blocking ? &ClientProxy::kForever : &ClientProxy::kNonBlocking);
    // ...
    size_t toWrite = audioBuffer.size();
    memcpy(audioBuffer.raw, buffer, toWrite);
    // ...
    releaseBuffer(&audioBuffer);
}
```

![环形缓冲区的读写位置](/img/bill/tutorials/audio/ring-buffer.svg)
{: .diagram}

`obtainBuffer()` 在缓冲区满时阻塞，直到服务端消费了一部分。阻塞写入因此具有节流作用：正常播放时，`write()` 的平均速度等于播放速度。

写入方只修改写位置，读取方只修改读位置，双方不需要互斥锁。等待和唤醒使用 futex，仅在需要时进入内核。协议的细节见 [AudioTrack 共享内存协议](/android/audio/shared-memory/)。

## 6. 混音线程

### 6.1 主循环

[PlaybackThread::threadLoop](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.cpp) 每个周期执行三步：

```cpp
mMixerStatus = prepareTracks_l(&tracksToRemove);
// ...
if (mMixerStatus == MIXER_TRACKS_READY) {
    // threadLoop_mix() sets mCurrentWriteLength
    threadLoop_mix();
// ...
ret = threadLoop_write();
```

| 步骤 | 工作 |
|---|---|
| `prepareTracks_l()` | 检查每个音轨的数据量，设置音量、重采样参数，移除已结束的音轨 |
| `threadLoop_mix()` | 调用 `AudioMixer` 混合 |
| `threadLoop_write()` | 写入 HAL 或 FastMixer 的管道 |

没有活动音轨持续一段时间后，线程进入待机，关闭硬件输出以便省电。再次播放时需要重新打开，因此首次出声通常比后续慢。

### 6.2 混音

混音把多个音轨的采样相加。各音轨的采样率、格式和声道数可能不同，先转换为输出流的格式，乘以音量后累加。中间结果使用浮点，减少相加时的溢出风险，最后再转换为输出格式。

采样率相同可以省去重采样，减少计算量和一部分延迟。

### 6.3 数据不足

音轨没有足够数据时发生 underrun，见 [prepareTracks_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.cpp)：

```cpp
if (framesReady < desiredFrames && !track->isStopped() && !track->isPaused()) {
    // ...
    underrunFrames = desiredFrames;
}
```

连续多个周期仍没有数据，音轨会从活动列表中移除：

```cpp
if (--(track->retryCount()) <= 0) {
    ALOGI("%s BUFFER TIMEOUT: remove track(%d) from active list due to underrun"
          " on thread %d", __func__, trackId, mId);
```

日志中的 `BUFFER TIMEOUT` 说明应用没有及时写入，问题在应用一侧或其上游的解码，不在 HAL。

## 7. FastMixer

普通混音线程的周期至少为 20 ms，由 `kMinNormalSinkBufferSizeMs` 限定。HAL 的周期更短时，由另一个高优先级线程 FastMixer 直接面对 HAL：

![普通混音与 FastMixer 的关系](/img/bill/tutorials/audio/fast-mixer.svg)
{: .diagram}

- 普通音轨由 `MixerThread` 混合，结果写入管道，作为 FastMixer 的一路输入。
- 低延迟音轨（Fast Track）由 FastMixer 直接读取，省去一级缓冲。

是否能成为 Fast Track 由 [createTrack_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.cpp) 判断，条件包括：

```cpp
// hardware sample rate
(sampleRate == mSampleRate) &&
// normal mixer has an associated fast mixer
hasFastMixer() &&
// there are sufficient fast track slots available
(mFastTrackAvailMask != 0)
```

不满足时打印 `AUDIO_OUTPUT_FLAG_FAST denied`，日志列出各项数值，然后按普通音轨处理。最常见的原因是采样率与硬件不一致。管道、状态同步和预热的实现见 [FastMixer 的实现](/android/audio/fast-mixer/)。

## 8. 写入 HAL

混音结果经 `AudioStreamOut` 到达 `libaudiohal`。AIDL 版本的实现是 [StreamHalAidl::transfer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudiohal/impl/StreamHalAidl.cpp)，它把数据写入快速消息队列，再发送命令并等待回复。

HAL 进程取出数据，写入 PCM 设备。内核的 DMA 按固定速度从环形缓冲区搬运数据到数字音频接口，编解码芯片转换为模拟信号，经功放驱动扬声器。

整条通路的速度由硬件时钟决定：DMA 消费一个周期，HAL 的写入才返回，混音线程才继续，应用的 `write()` 才有空间。每一级都是被下一级“拉着走”的。

## 9. 延迟的组成

| 环节 | 影响因素 |
|---|---|
| 应用缓冲区 | `AudioTrack` 的缓冲区大小 |
| 普通混音 | 一到两个混音周期 |
| FastMixer | 一到两个 HAL 周期 |
| HAL 与驱动 | DMA 周期数和大小 |
| 设备 | DSP 处理、蓝牙编码和传输 |

蓝牙耳机的延迟主要来自最后一项。减小 `AudioTrack` 的缓冲区对它帮助有限。

实际播放位置用 `AudioTrack.getTimestamp()` 取得。它返回某一帧到达设备的时刻，适合音画同步。`getPlaybackHeadPosition()` 不包含完整的硬件延迟，精度较低。

## 10. 小结

| 阶段 | 关键函数 |
|---|---|
| 创建 | `AudioTrack::createTrack_l` → `AudioFlinger::createTrack` |
| 选择输出 | `AudioPolicyManager::getOutputForAttr` |
| 写入 | `AudioTrack::write` → `obtainBuffer` |
| 混音 | `prepareTracks_l` → `threadLoop_mix` |
| 输出 | `threadLoop_write` → `StreamHalAidl::transfer` |

## 11. 参考

- [AudioTrack](https://developer.android.com/reference/android/media/AudioTrack)
- [避免优先级反转](https://source.android.com/docs/core/audio/avoiding_pi)
- [观察并测量音频链路](/android/audio/hands-on/)
