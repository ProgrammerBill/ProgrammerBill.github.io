---
title: "AudioTrack 共享内存协议"
summary: 分析 audio_track_cblk_t 的字段、环形缓冲区的下标计算、futex 等待唤醒，以及 underrun 和音轨失效后的恢复。
date: 2027-01-02
aosp: android-16.0.0_r4
tags:
    - android
    - 音频
---

## 1. 背景

[播放流程](/android/audio/trace-playback/)第 5 节说明，应用与 AudioFlinger 通过共享内存传递音频数据，不使用互斥锁。本文分析这套协议的细节：双方怎样判断可读写的范围，缓冲区满时怎样等待，以及 AudioFlinger 怎样通知应用音轨已经停用或失效。

`write()` 阻塞、`getUnderrunCount()` 增长、日志中出现 `restarting` 或 `creating a new one`，都可以在这套协议里找到对应的代码。

| 内容 | 源码 |
|---|---|
| 控制块与代理类的定义 | `frameworks/av/include/private/media/AudioTrackShared.h` |
| 代理类的实现 | `frameworks/av/media/libaudioclient/AudioTrackShared.cpp` |
| 客户端的恢复逻辑 | `frameworks/av/media/libaudioclient/AudioTrack.cpp` |
| 服务端的音轨 | `frameworks/av/services/audioflinger/Tracks.cpp` |

双方都不直接操作控制块，而是通过代理类：应用侧是 `AudioTrackClientProxy`，AudioFlinger 侧是 `AudioTrackServerProxy`。

## 2. 内存布局

共享内存由 AudioFlinger 分配，开头是控制块 [audio_track_cblk_t](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/include/private/media/AudioTrackShared.h)，后面紧接数据区。控制块的主要字段按写入方分类如下：

| 字段 | 写入方 | 含义 |
|---|---|---|
| `mRear` | 应用 | 已写入的总帧数 |
| `mFront` | AudioFlinger | 已读取的总帧数 |
| `mFlush`、`mStop` | 应用 | 清空和停止的位置 |
| `mVolumeLR`、`mSampleRate` | 应用 | 音量和采样率 |
| `mBufferSizeInFrames` | 应用 | 实际使用的缓冲区大小 |
| `mMinimum` | 应用 | 空闲达到多少帧才唤醒 |
| `mUnderrunFrames`、`mUnderrunCount` | AudioFlinger | 数据不足的统计 |
| `mFutex` | 双方 | 等待与唤醒 |
| `mFlags` | 双方 | 状态标志 |

大部分字段只有一个写入方，这是不需要锁的前提。双方都会修改的 `mFutex` 和 `mFlags`，使用原子的与、或操作。

修改音量只写共享内存，不发起 Binder 调用，混音线程在下一个周期读取。

静态模式（`MODE_STATIC`）的数据一次写入、反复播放，没有读写位置，控制块中使用另一组字段。本文只讨论流模式。

## 3. 读写位置

### 3.1 下标计算

`mRear` 和 `mFront` 记录累计值，只增加，不回到 0。已填充的帧数是两者之差，见 [ClientProxy::obtainBuffer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudioclient/AudioTrackShared.cpp)：

```cpp
ssize_t filled = audio_utils::safe_sub_overflow(rear, front);
```

这样可以区分缓冲区空和满：差为 0 是空，差为 `mFrameCount` 是满。如果保存的是数组下标，两种情况下两个下标都相等，需要额外的标志。

累计值是 32 位整数，最终会溢出。只要差值不超过表示范围，溢出后的减法结果仍然正确。

换算为数组下标时使用按位与：

```cpp
rear &= mFrameCountP2 - 1;
part1 = mFrameCountP2 - rear;
```

`mFrameCountP2` 是 `mFrameCount` 向上取到的 2 的幂。数据区按它分配，但可写空间仍按 `mFrameCount` 计算。

![环形缓冲区的下标计算示例](/img/bill/tutorials/audio/ring-index.svg)
{: .diagram}

图中 `frameCount` 为 3000，数据区有 4096 帧，任意时刻最多使用其中 3000 帧。

### 3.2 只返回连续部分

可用空间跨越数组末尾时，`obtainBuffer()` 只返回末尾之前的一段，剩余数量放在 `mNonContig` 中。调用者用一次 `memcpy` 处理返回的部分，再次调用取得剩下的。因此一次 `write()` 可能对应两次以上的拷贝。

### 3.3 内存顺序

写入方先写数据，再更新位置。如果读取方先看到新的位置，后看到数据，就会读到旧内容。代码用 release 和 acquire 语义避免这种情况：

```cpp
int32_t rear = cblk->u.mStreaming.mRear;
android_atomic_release_store(stepCount + rear, &cblk->u.mStreaming.mRear);
```

读取方用 `android_atomic_acquire_load()` 读取对方的位置。自己的位置只有自己修改，普通读取即可。

### 3.4 校验

共享内存可以被应用进程任意修改，AudioFlinger 不能信任其中的内容。服务端每次都检查差值是否在合理范围内：

```cpp
if (!(0 <= filled && (size_t) filled <= mFrameCount)) {
    ALOGE("Shared memory control block is corrupt (filled=%zd, mFrameCount=%zu); shutting down",
            filled, mFrameCount);
    mIsShutdown = true;
}
```

`mIsShutdown` 设置后，这个音轨不再提供数据。影响仅限于该音轨，不会让混音线程越界访问。

## 4. 等待与唤醒

### 4.1 客户端等待

没有可写空间时，`write()` 需要睡眠。`mFutex` 中的 `CBLK_FUTEX_WAKE` 位表示“有一次唤醒尚未处理”。客户端先清除它：

```cpp
int32_t old = android_atomic_and(~CBLK_FUTEX_WAKE, &cblk->mFutex);
// ...
if (!(old & CBLK_FUTEX_WAKE) && !inactive) {
    // ...
    (void) syscall(__NR_futex, &cblk->mFutex,
            mClientInServer ? FUTEX_WAIT_PRIVATE : FUTEX_WAIT, old & ~CBLK_FUTEX_WAKE, ts);
```

原来已经置位，说明服务端刚刚释放过空间，直接重新检查，不进入内核。

![缓冲区已满时的等待与唤醒过程](/img/bill/tutorials/audio/futex.svg)
{: .diagram}

清除标志和进入睡眠之间，服务端可能恰好置位。`FUTEX_WAIT` 带有期望值，内核发现当前值与期望值不同就立即返回 `EWOULDBLOCK`，因此不会漏掉唤醒。源码把这种情况标注为 `benign race condition with server`。

### 4.2 服务端唤醒

混音线程每次读取后调用 [ServerProxy::releaseBuffer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudioclient/AudioTrackShared.cpp)，推进 `mFront`，再判断是否需要唤醒：

```cpp
if (!mIsOut || (mAvailToClient + stepCount >= minimum)) {
    // ...
    int32_t old = android_atomic_or(CBLK_FUTEX_WAKE, &cblk->mFutex);
    if (!(old & CBLK_FUTEX_WAKE)) {
        (void) syscall(__NR_futex, &cblk->mFutex,
                mClientInServer ? FUTEX_WAKE_PRIVATE : FUTEX_WAKE, INT_MAX);
    }
}
```

这里有两处减少系统调用的设计：

- 空闲空间不到 `minimum` 时不唤醒，避免应用每次只写入很少的数据。`minimum` 未设置时取缓冲区的一半，设置过大时也限制为一半。
- 标志已经置位时不重复唤醒。

所以阻塞写入的节奏不一定与混音周期一致。缓冲区较大时，应用被唤醒的间隔也较长。

## 5. 开始播放的条件

`start()` 之后，音轨并不立即参与混音。[Track::isReady](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Tracks.cpp) 要求数据先达到一定数量：

```cpp
const size_t framesToBeReady = std::clamp(  // clamp again to validate client values.
        std::min(startThresholdInFrames, bufferSizeInFrames), size_t(1), mFrameCount);

if (framesReady() >= framesToBeReady || (mCblk->mFlags & CBLK_FORCEREADY)) {
```

默认阈值等于整个缓冲区，也就是写满才开始。总时长小于缓冲区的短音，在流模式下可能一直达不到条件。调用 `stop()` 后不再要求阈值，已写入的数据会播放完；也可以用 `setStartThresholdInFrames()` 降低阈值。

`setBufferSizeInFrames()` 可以在不重新创建音轨的情况下减小实际使用的缓冲区，范围是 16 帧到 `frameCount`。它同时影响可写空间和开始条件，是降低延迟的常用方法。

## 6. flush 与 stop

`flush()` 要丢弃尚未播放的数据，但读位置 `mFront` 属于 AudioFlinger，应用不能直接修改。应用把当前的写位置写入 `mFlush`，由服务端下次读取时把 `mFront` 推进到该位置，见 [AudioTrackClientProxy::sendStreamingFlushStop](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudioclient/AudioTrackShared.cpp)：

```cpp
// A client stop sets mStop to the current write position;
// the server will not read past this point until start() or subsequent flush().
// A client flush sets both mStop and mFlush to the current write position.
```

`mFlush` 的高位还包含一个计数，每次加一。连续两次在同一位置清空时，数值仍然不同，服务端可以识别为新的请求。

`stop()` 写入 `mStop`，服务端读到这个位置为止。

## 7. 数据不足

应用写入过慢时，混音线程取不到足够的数据。[AudioTrackServerProxy::tallyUnderrunFrames](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudioclient/AudioTrackShared.cpp) 更新统计：

```cpp
cblk->u.mStreaming.mUnderrunFrames += frameCount;

if (!mUnderrunning) { // start of underrun?
    mUnderrunCount++;
    cblk->u.mStreaming.mUnderrunCount = mUnderrunCount;
    mUnderrunning = true;
```

`mUnderrunCount` 记录的是次数，连续多个周期没有数据只算一次。`mUnderrunFrames` 累计缺少的帧数。应用用 `AudioTrack.getUnderrunCount()` 读到的是前者，因此次数少不等于静音时间短。

长时间没有数据时，混音线程把音轨移出活动列表，并调用 `Track::disable()` 设置 `CBLK_DISABLED`。

## 8. 通知与恢复

### 8.1 通知方式

服务端通过 [Track::signalClientFlag](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Tracks.cpp) 通知应用：

```cpp
android_atomic_or(flag, &cblk->mFlags);
android_atomic_release_store(0x40000000, &cblk->mFutex);
// client is not in server, so FUTEX_WAKE is needed instead of FUTEX_WAKE_PRIVATE
(void) syscall(__NR_futex, &cblk->mFutex, FUTEX_WAKE, INT_MAX);
```

先设置标志，再唤醒可能正在等待的线程。应用不在等待时，下次调用 `obtainBuffer()` 会检查到标志。

![两种标志对应的恢复路径](/img/bill/tutorials/audio/track-recovery.svg)
{: .diagram}

### 8.2 停用后重新启动

`CBLK_DISABLED` 表示音轨因数据不足被移出活动列表，共享内存和服务端对象都还在。[AudioTrack::restartIfDisabled](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudioclient/AudioTrack.cpp) 清除标志并重新调用 `start()`，日志为 `disabled due to previous underrun, restarting`。

这条日志说明之前有较长时间没有写入数据，应检查解码或网络等上游环节。

### 8.3 失效后重新创建

输出设备切换等情况下，音轨需要换到另一个输出线程，原来的共享内存不能继续使用。服务端设置 `CBLK_INVALID`，客户端得到 `DEAD_OBJECT`，进入 [AudioTrack::restoreTrack_l](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libaudioclient/AudioTrack.cpp) 重新创建：

```cpp
if (!forceRestore &&
    (isOffloadedOrDirect_l() || mDoNotReconnect)) {
    // ...
    result = DEAD_OBJECT;
    return result;
}
```

- 普通 PCM 音轨自动重建，应用的 `write()` 通常感觉不到。
- offload 和 direct 音轨不自动重建，错误返回给应用，由播放器重新创建。
- 创建失败时间隔 150 ms 重试，源码注释提到蓝牙设备连接过程中服务端可能暂时拒绝。
- 旧缓冲区中未播放的数据丢失，播放位置按已写入的数量计算。切换设备时听到短暂跳跃，这是原因之一。

audioserver 崩溃时，没有服务端可以设置标志。客户端收到 Binder 死亡通知后，由 `ClientProxy::binderDied()` 自己设置 `CBLK_INVALID`，之后走相同的流程。

### 8.4 序号

重建期间，另一个线程可能还持有旧缓冲区。`AudioTrack` 每次重建时增加 `mSequence`，`releaseBuffer()` 发现序号不一致就忽略这次释放，避免把旧数据的帧数计入新的写位置。

## 9. 观察

`dumpsys media.audio_flinger` 中每个音轨的一行由 `Track::appendDump()` 输出，其中几列直接来自共享内存：

| 内容 | 来源 |
|---|---|
| 标志，`0x` 开头的三位十六进制 | `mFlags` |
| 服务端已读取的帧数 | `mServer` |
| 缓冲区帧数，后缀 `r` 表示应用缩小过 | `mBufferSizeInFrames` |
| 可读帧数 | `mRear - mFront` |
| 填充状态，`f` 为填充中，`A` 为活动 | `mFillingStatus` |
| 缺少的帧数，后缀 `<` 为部分不足，`*` 为完全没有 | `mUnderrunFrames` |

间隔一段时间取两次：服务端已读取的帧数不变，说明混音线程没有消费；可读帧数长期接近 0，说明应用写入过慢。后缀 `<` 和 `*` 来自 Fast Track 的统计，含义见 [FastMixer 的实现](/android/audio/fast-mixer/)。

本文的结论来自阅读源码，尚未附真机输出。

## 10. 小结

| 问题 | 做法 |
|---|---|
| 不用锁 | 每个位置只有一个写入方，配合 acquire 和 release |
| 区分空与满 | 保存累计值，相减得到数量 |
| 避免漏掉唤醒 | 标志位加 `FUTEX_WAIT` 的期望值 |
| 减少系统调用 | 空闲达到 `minimum`，且标志未置位才唤醒 |
| 防止应用破坏 | 服务端每次校验范围 |
| 音轨停用 | `CBLK_DISABLED`，重新 `start()` |
| 音轨失效 | `CBLK_INVALID`，重新创建，未播放的数据丢失 |

## 11. 参考

- [播放流程](/android/audio/trace-playback/)
- [音频问题排查](/android/audio/troubleshooting/)
