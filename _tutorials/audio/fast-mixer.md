---
title: "FastMixer 的实现"
summary: 分析 FastMixer 与 MixerThread 之间的管道和状态队列、冷启动与预热，以及 underrun 的判断。
date: 2027-01-02
aosp: android-16.0.0_r4
tags:
    - android
    - 音频
---

## 1. 背景

[播放流程](/android/audio/trace-playback/)第 7 节介绍了 FastMixer 的作用：以 HAL 的短周期运行，直接读取低延迟音轨。本文分析它的实现。

以 48 kHz、每周期 192 帧的 HAL 为例，周期是 4 ms。错过一次就可能断音，因此 FastMixer 的主循环要避免任何时长不确定的操作，包括等待锁、分配内存和 Binder 调用。但它仍然需要从普通优先级的 `MixerThread` 取得音频数据和音轨配置，如何在不等待对方的前提下交换这些信息，是设计的重点。

| 内容 | 源码（`frameworks/av/` 下） |
|---|---|
| 主循环 | `services/audioflinger/fastpath/FastThread.cpp` |
| 混音与写入 | `services/audioflinger/fastpath/FastMixer.cpp` |
| 状态队列 | `services/audioflinger/fastpath/StateQueue.cpp` |
| 数据管道 | `media/libnbaio/MonoPipe.cpp` |
| 创建与控制 | `services/audioflinger/Threads.cpp` |

## 2. 两个线程的关系

![MixerThread 与 FastMixer 之间的三条通道](/img/bill/tutorials/audio/fast-structure.svg)
{: .diagram}

FastMixer 是 `MixerThread` 的附属线程，由它创建和控制。两者之间有三条通道：音频数据走 `MonoPipe`，配置走 `StateQueue`，统计信息写入 `FastMixerDumpState`。

### 2.1 何时创建

默认策略是 `FastMixer_Static`，条件为 HAL 的周期小于普通混音周期：`mFrameCount < mNormalFrameCount`。空间音频、bit-perfect 和 deep buffer 类型的输出不创建。

### 2.2 普通混音周期

`MixerThread` 有了 FastMixer 之后，不必跟随 HAL 的短周期，可以一次混合更多数据，减少唤醒次数。[PlaybackThread::readOutputParameters_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.cpp) 计算这个周期：

```cpp
multiplier = (double) minNormalFrameCount / (double) mFrameCount;
if (multiplier <= 1.0) {
    multiplier = 1.0;
} else if (multiplier <= 2.0) {
    if (2 * mFrameCount <= maxNormalFrameCount) {
        multiplier = 2.0;
    } else {
        multiplier = (double) maxNormalFrameCount / (double) mFrameCount;
    }
} else {
    multiplier = floor(multiplier);
}
```

`minNormalFrameCount` 对应 20 ms，`maxNormalFrameCount` 对应 24 ms。上面的例子中，20 ms 是 960 帧，倍数为 5，`mNormalFrameCount` 为 960。FastMixer 每 4 ms 运行一次，`MixerThread` 平均每 20 ms 运行一次。

## 3. 音频数据：MonoPipe

### 3.1 结构

普通音轨的混音结果写入 `MonoPipe`，这是单写单读的无锁 FIFO。FastMixer 把管道的读端当作第 0 号音轨，与其他 Fast Track 一起混合：

```cpp
MonoPipe *monoPipe = new MonoPipe(mNormalFrameCount * 4, format, true /*writeCanBlock*/);
```

管道的容量至少是 4 个普通周期。

### 3.2 用睡眠模拟阻塞

直接写 HAL 时，硬件没有空间就会阻塞，写入速度自然等于播放速度。写管道没有这个约束。如果读端负责唤醒写端，高优先级的 FastMixer 就要多做系统调用。

[MonoPipe::write](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libnbaio/MonoPipe.cpp) 的做法是写入后自己计算睡眠时间，根据管道的填充量调节快慢：

```cpp
if (filled <= mSetpoint / 2) {
    // pipe is (nearly) empty, fill quickly
    ns = written * ( 500000000 / Format_sampleRate(mFormat));
} else if (filled <= (mSetpoint * 3) / 4) {
    // pipe is below setpoint, fill at slightly faster rate
    ns = written * ( 750000000 / Format_sampleRate(mFormat));
} else if (filled <= (mSetpoint * 5) / 4) {
    // pipe is at setpoint, fill at nominal rate
    ns = written * (1000000000 / Format_sampleRate(mFormat));
```

写入 960 帧，填充量接近目标值时睡眠 20 ms，偏低时缩短到 10 ms 或 15 ms，偏高时延长。实际睡眠还要扣除上次写入以来已经过去的时间。读写双方的时钟不需要同步，填充量会自动稳定在目标值附近。

### 3.3 代价

目标填充量在亮屏时是两个普通周期，上例中是 1920 帧，即 40 ms。[MixerThread::correctLatency_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.cpp) 把它计入延迟：

```cpp
MonoPipe *pipe = (MonoPipe *)mPipeSink.get();
latency += (pipe->getAvgFrames() * 1000) / mSampleRate;
```

普通音轨经过管道，因此多出这部分延迟，Fast Track 不经过。熄屏后目标值提高到容量的 7/8，用更高的延迟换取对调度抖动的容忍。

## 4. 配置：StateQueue

### 4.1 问题

音轨的增减、命令的切换由 `MixerThread` 决定，FastMixer 每个周期都要读取。若用互斥锁保护，持锁的 `MixerThread` 被抢占时，FastMixer 只能等待，这就是优先级反转。

### 4.2 实现

`StateQueue` 保存 4 份完整的状态，只有一个写入方和一个读取方。写入方修改自己的一份，完成后发布指针，见 [StateQueue::push](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/fastpath/StateQueue.cpp)：

```cpp
mNext.store((uintptr_t)mMutating, std::memory_order_release);
mExpecting = mMutating;

// copy with circular wraparound
if (++mMutating >= &mStates[kN]) {
    mMutating = &mStates[0];
}
*mMutating = *mExpecting;
```

读取方的 `poll()` 只有一次原子读取，没有循环和等待：

```cpp
const T *next = (const T *) mNext.load(std::memory_order_acquire);

if (next != mCurrent) {
    mAck = next;    // no additional barrier needed
    mCurrent = next;
```

发布之后，写入方不再修改那一份，转而使用下一份。`mAck` 告诉写入方，读取方已经换到新的状态。

### 4.3 等待由写入方承担

`push()` 的参数决定写入方等到什么程度，等待方式是每 3 ms 检查一次 `mAck`：

| 参数 | 行为 | 使用场景 |
|---|---|---|
| `BLOCK_NEVER` | 上一次修改尚未被读取就返回 false | FastMixer 处于冷待机 |
| `BLOCK_UNTIL_PUSHED` | 等到可以发布 | 启动、增加音轨 |
| `BLOCK_UNTIL_ACKED` | 等到读取方确认 | 移除音轨、进入待机 |

移除音轨必须等待确认。源码注释说明了原因：`MixerThread` 随后会释放音轨的最后一个引用，如果 FastMixer 仍在使用旧状态，就会访问已释放的内存。

这里的取舍很明确：低优先级的一方可以等待，高优先级的一方从不等待。

## 5. 启动与待机

![FastMixer 从待机到正常输出的过程](/img/bill/tutorials/audio/fast-states.svg)
{: .diagram}

### 5.1 冷待机

没有活动音轨时，`MixerThread::threadLoop_standby()` 发布 `COLD_IDLE`，并等待确认，保证 FastMixer 不再访问 HAL，然后才关闭硬件。FastMixer 在 [FastThread::threadLoop](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/fastpath/FastThread.cpp) 中通过 futex 睡眠：

```cpp
const int32_t old = android_atomic_dec(coldFutexAddr);
if (old <= 0) {
    syscall(__NR_futex, coldFutexAddr, FUTEX_WAIT_PRIVATE, old - 1, nullptr);
}
```

再次播放时，[MixerThread::threadLoop_write](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Threads.cpp) 把计数加一，旧值为 -1 时执行唤醒。若加一发生在 FastMixer 减一之前，FastMixer 看到的旧值是 1，不会睡眠，因此两者的先后顺序不影响结果。

### 5.2 预热

刚启动的 HAL 可能立即接收几次写入来填充自己的缓冲区，这时写入不阻塞，周期没有规律。如果马上混合音轨，会在很短时间内消耗掉应用准备好的数据，造成 underrun。

因此 FastMixer 启动后先写入静音，同时测量每次循环的时间，见 [FastThread](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/fastpath/FastThread.cpp)：

```cpp
if (mWarmupNsMin <= nsec && nsec <= mWarmupNsMax) {
    // ...
    ++mWarmupConsecutiveInRangeCycles;
} else {
    // ...
    mWarmupConsecutiveInRangeCycles = 0;
}
if ((mWarmupConsecutiveInRangeCycles >= MIN_WARMUP_CYCLES) ||
        (mWarmupCycles >= MAX_WARMUP_CYCLES)) {
    mIsWarm = true;
```

连续 2 次在 0.75 到 1.25 个周期之间，或总共满 10 次，才开始混音。预热占用的时间是首次出声延迟的一部分。

### 5.3 优先级

FastMixer 应以 `SCHED_FIFO` 运行。`MixerThread` 创建它之后，通过 `SchedulingPolicyService` 请求 system_server 设置，这是一个异步的过程。从冷待机唤醒时线程检查自己的调度策略，不符合时打印 `did not receive expected priority boost on time`。在自定义系统上看到这条日志，应检查 `scheduling_policy` 服务和相关权限。

## 6. 混音循环

[FastMixer::onWork](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/fastpath/FastMixer.cpp) 每个周期检查所有音轨的可读帧数：

```cpp
if (framesReady < frameCount) {
    if (framesReady == 0) {
        underruns.mBitFields.mEmpty++;
        underruns.mBitFields.mMostRecent = UNDERRUN_EMPTY;
        mMixer->disable(name);
    } else {
        // allow mixing partial buffer
        underruns.mBitFields.mPartial++;
        underruns.mBitFields.mMostRecent = UNDERRUN_PARTIAL;
        mMixer->enable(name);
        anyEnabledTracks = true;
    }
```

所有音轨都没有数据时，写入静音。写入不能停止，否则 HAL 也会断流。

FastMixer 不做重采样，这是 Fast Track 要求采样率与硬件一致的原因。重采样的计算量较大，不同比例下差异明显，难以保证在几毫秒内完成。

代码注释也指出了尚未解决的问题：查询可读帧数时使用 `tryLock`，可能阻塞最多 1 ms；应用新配置时可能分配内存。所以“从不等待”是设计目标，并非所有路径都严格满足。

## 7. underrun 的两种含义

两种情况都叫 underrun，但原因和责任方不同：

| | 音轨 underrun | 周期 underrun |
|---|---|---|
| 含义 | 应用没有及时提供数据 | FastMixer 两次循环间隔过长 |
| 判断 | 可读帧数小于一个周期 | 间隔超过 1.75 个周期 |
| 统计 | 每个音轨的 Partial、Empty | 整体的 `underruns` |
| 影响 | 该音轨 | 所有声音 |
| 检查方向 | 应用的回调或写入线程 | CPU 调度、HAL 写入耗时 |

### 7.1 音轨 underrun 的处理

FastMixer 只负责计数，不决定音轨的去留。`MixerThread` 在 `prepareTracks_l()` 中比较前后两次的计数：

- 只有部分不足时，音轨一直保留。
- 出现完全没有数据的情况，递减重试次数，用完后调用 `track->disable()`，并将其移出活动列表。应用随后如何恢复，见[共享内存协议](/android/audio/shared-memory/)第 8 节。

### 7.2 间隔过短

两次循环间隔小于 0.5 个周期称为 overrun，说明 HAL 没有按预期阻塞。FastMixer 主动睡眠到 0.95 个周期，避免过快地消耗音轨数据。紧跟在一次 underrun 之后的除外，那是正常的追赶。

## 8. 成为 Fast Track

条件在[播放流程](/android/audio/trace-playback/)第 7 节已经列出，这里补充两点：

- **数量有限。** 槽位总数由 `ro.audio.max_fast_tracks` 配置，默认 8 个，最多 32 个。0 号留给普通混音的管道，因此默认只有 7 个可用。槽位在创建音轨时分配，不是播放时，创建后不释放的低延迟音轨会一直占用。
- **缓冲区有下限。** 流模式的缓冲区至少是 HAL 周期的 2 倍，可用 `af.fast_track_multiplier` 改为 1 倍。申请更小的值会被提高到下限，不会因此被拒绝。

## 9. 观察

`dumpsys media.audio_flinger` 中的 FastMixer 部分由 [FastMixerDumpState::dump](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/fastpath/FastMixerDumpState.cpp) 输出，开头几行的格式为：

```text
FastMixer command=<状态> writeSequence=<n> framesWritten=<n>
          numTracks=<n> writeErrors=<n> underruns=<n> overruns=<n>
          sampleRate=<n> frameCount=<n> measuredWarmup=<n> ms, warmupCycles=<n>
          mixPeriod=<n> ms latency=<n> ms
```

后面是每个 Fast Track 一行，包含 Full、Partial、Empty 三个计数。分析顺序：

1. 断音时 `underruns` 是否增加。增加说明 FastMixer 没有按时运行，或 HAL 写入耗时过长。
2. `underruns` 不变，某个音轨的 Partial 或 Empty 增加，问题在对应的应用。
3. 0 号音轨的计数增加，说明 `MixerThread` 没有按时写入管道，检查普通混音和音效的耗时。

Perfetto 中 FastMixer 线程上名为 `underrun` 的切片，标出了周期过长的时刻，可以对照当时的 CPU 调度。

本文的结论来自阅读源码，尚未附真机输出。

## 10. 小结

| 需求 | 做法 |
|---|---|
| 传递数据而不互相等待 | `MonoPipe`，写入方自行睡眠调速 |
| 更新配置而不用锁 | `StateQueue`，读取方只做一次原子读取 |
| 安全释放音轨 | 写入方等待确认 |
| 启动阶段不丢数据 | 先写静音，周期稳定后再混音 |
| 限制单次工作量 | 限制音轨数量，不做重采样 |

普通音轨的延迟包含管道中的约 40 ms（48 kHz、960 帧的例子），这是 Fast Track 与普通音轨延迟差距的主要来源之一。

## 11. 参考

- [播放流程](/android/audio/trace-playback/)
- [AudioTrack 共享内存协议](/android/audio/shared-memory/)
- [音频问题排查](/android/audio/troubleshooting/)
