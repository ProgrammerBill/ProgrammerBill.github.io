---
title: "BufferQueue 与 Fence 深入"
summary: 分析缓冲区槽位的状态、缓冲区数量的计算、BLAST 的提交与归还，以及 acquire fence 和 release fence 的传递。
date: 2027-01-02
aosp: android-16.0.0_r4
tags:
    - android
    - SurfaceFlinger
---

## 1. 背景

[一帧的流程](/android/surfaceflinger/trace-a-frame/)介绍了从 `dequeueBuffer` 到合成的主线。本文分析缓冲区循环的细节：一个 Surface 有几个缓冲区，`dequeueBuffer` 在等什么，fence 由谁产生、由谁等待，缓冲区又是怎样归还的。

| 内容 | 源码（`frameworks/native/` 下） |
|---|---|
| 槽位与状态 | `libs/gui/include/gui/BufferSlot.h` |
| 生产者与消费者 | `libs/gui/BufferQueueProducer.cpp`、`BufferQueueConsumer.cpp` |
| App 侧的适配层 | `libs/gui/BLASTBufferQueue.cpp` |
| fence 的封装 | `libs/ui/Fence.cpp` |
| 合成端 | `services/surfaceflinger/SurfaceFlinger.cpp` |

`BufferQueue` 的两端都在 App 进程：RenderThread 是生产者，`BLASTBufferQueue` 是消费者。跨进程传给 SurfaceFlinger 的是 Transaction。

## 2. 槽位与状态

`BufferQueue` 用槽位编号代替缓冲区本身。生产者第一次得到某个槽位时取得 `GraphicBuffer`，之后只传递编号。槽位的状态定义在 [BufferSlot.h](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/include/gui/BufferSlot.h)，由三个计数推导得出：

```cpp
inline bool isFree() const {
    return !isAcquired() && !isDequeued() && !isQueued();
}
```

| 状态 | 持有者 | 进入方式 |
|---|---|---|
| FREE | `BufferQueue` | 初始，或 `releaseBuffer` |
| DEQUEUED | 生产者 | `dequeueBuffer` |
| QUEUED | `BufferQueue` | `queueBuffer` |
| ACQUIRED | 消费者 | `acquireBuffer` |

空闲槽位分两类：`mFreeBuffers` 中的已经分配过内存，`mFreeSlots` 中的没有。`dequeueBuffer` 优先使用前者。两者都没有时才等待，见 [waitForFreeSlotThenRelock](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BufferQueueProducer.cpp)：

```cpp
int slot = getFreeBufferLocked();
if (slot != BufferQueueCore::INVALID_BUFFER_SLOT) {
    *found = slot;
} else if (mCore->mAllowAllocation) {
    *found = getFreeSlotLocked();
}
```

取得的缓冲区为空，或尺寸、格式、用途与请求不符，返回值带 `BUFFER_NEEDS_REALLOCATION`，并重新分配图形内存。窗口刚打开或尺寸变化时，前几帧的 `dequeueBuffer` 较慢，原因通常在这里，不是等待归还。

## 3. 缓冲区数量

常说的“双缓冲”“三缓冲”并不是一个固定配置，而是计算的结果，见 [BufferQueueCore::getMaxBufferCountLocked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BufferQueueCore.cpp)：

```cpp
int maxBufferCount = mMaxAcquiredBufferCount + mMaxDequeuedBufferCount +
        ((mAsyncMode || mDequeueBufferCannotBlock) ? 1 : 0);
```

![缓冲区总数由两侧的需求相加得到](/img/bill/tutorials/surfaceflinger/buffer-count.svg)
{: .diagram}

生产者一侧，HWUI 在 [CanvasContext](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/libs/hwui/renderthread/CanvasContext.cpp) 中请求“消费者最少占用数加 2”，结果是最多同时持有 2 个。消费者一侧由 SurfaceFlinger 计算，见 [calculateMaxAcquiredBufferCount](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/surfaceflinger/SurfaceFlinger.cpp)：

```cpp
int64_t pipelineDepth = presentLatency.count() / refreshRate.getPeriodNsecs();
if (presentLatency.count() % refreshRate.getPeriodNsecs()) {
    pipelineDepth++;
}
const int64_t maxAcquiredBuffers =
        std::min(pipelineDepth - 1, maxAcquiredBuffersOpt.value_or(pipelineDepth - 1));
return std::max(minAcquiredBuffers, maxAcquiredBuffers);
```

`presentLatency` 是分配给 App 和 SurfaceFlinger 的工作时间之和。同样的时间，刷新率越高，跨越的周期越多，需要的缓冲区也越多。

假设工作时间之和为 40 ms：

| 刷新率 | 周期 | 流水线深度 | `maxAcquired` | 总数 |
|---|---|---|---|---|
| 60 Hz | 16.7 ms | 3 | 2 | 4 |
| 120 Hz | 8.3 ms | 5 | 4 | 6 |

表中的 40 ms 仅用于说明计算方法，实际数值由设备配置决定。结果还受 `ro.surface_flinger.max_acquired_buffers` 限制。

[BLASTBufferQueue](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BLASTBufferQueue.cpp) 初始化时按设备支持的最高刷新率取得 `maxAcquired`。实际运行在较低刷新率时，多余的缓冲区会让画面提前排队，增加延迟。因此 SurfaceFlinger 每次归还缓冲区时带上当前刷新率对应的数量，BLAST 据此扣留一部分：

```cpp
const uint32_t numPendingBuffersToHold =
        isEGL ? std::max(0, mMaxAcquiredBuffers - (int32_t)mCurrentMaxAcquiredBufferCount) : 0;
```

总数不变，可用的减少。源码注释说明，这项处理只针对 EGL 客户端。

## 4. Fence

### 4.1 作用

CPU 提交 GPU 命令后立即返回，绘制由 GPU 异步完成。如果每次交接都等 GPU 画完，CPU 和 GPU 就只能轮流工作。fence 把“工作是否完成”变成可以传递的对象：缓冲区先交出去，附带一个 fence，使用者在真正访问内容之前等待它。

[Fence](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/ui/Fence.cpp) 类封装内核 sync_file 的文件描述符：

- 描述符为 -1 是 `NO_FENCE`，表示不需要等待。
- 可以通过 Binder 或 socket 传给其他进程，不需要的一方直接转交即可。
- `Fence::merge()` 把两个合并成一个，全部完成才算完成。
- fence 只能从未完成变为完成，并记录完成时间。

### 4.2 两个方向

![缓冲区与 fence 的一次循环](/img/bill/tutorials/surfaceflinger/slot-cycle.svg)
{: .diagram}

| | acquire fence | release fence |
|---|---|---|
| 含义 | 生产者写完了 | 消费者读完了 |
| 产生者 | App 的 GPU 驱动 | HWC，或 SurfaceFlinger 的 GPU 合成 |
| 随什么传递 | `queueBuffer` | `releaseBuffer`，下一次 `dequeueBuffer` 取出 |
| 等待者 | SurfaceFlinger，或 HWC | App 的 GPU |

`dequeueBuffer` 返回，不等于缓冲区已经可以写入。屏幕可能仍在读取它，必须先等待 release fence。这个等待交给 GPU 执行，以 Vulkan 为例，[VulkanManager::dequeueNextBuffer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/libs/hwui/renderthread/VulkanManager.cpp) 把 fence 导入为信号量，让 GPU 命令在它完成之后开始，CPU 继续录制命令。

## 5. 提交

`queueBuffer` 通知 `onFrameAvailable()`，[BLASTBufferQueue::acquireNextBufferLocked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BLASTBufferQueue.cpp) 取出缓冲区，与 acquire fence、帧编号一起放入 Transaction，以 oneway 方式发送。BLAST 已持有的数量达到上限时先不取出：

```cpp
if (mNumAcquired >= (mMaxAcquiredBuffers + 2)) {
```

使用 Transaction 提交的好处是，缓冲区可以与窗口的位置、大小一起生效。调整窗口大小时，系统把新尺寸的缓冲区合并到修改窗口的 Transaction 中，两者在同一帧应用，避免内容被拉伸。

## 6. SurfaceFlinger 的检查

Transaction 到达后先排队，[transactionReadyBufferCheck](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/surfaceflinger/SurfaceFlinger.cpp) 逐个判断是否可以应用：

| 检查 | 不满足时 |
|---|---|
| 依赖的前一个缓冲区是否已到达（barrier） | 等待，超过 4 秒后忽略 |
| 本次提交中，该图层是否已有缓冲区 | 留到下一帧 |
| acquire fence 是否完成 | 见下文 |

第二项是 backpressure。App 在一个周期内提交两帧时，第二帧不会覆盖第一帧，而是排到下一个周期显示。

第三项默认要等 fence 完成才应用。例外由 [shouldLatchUnsignaled](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/surfaceflinger/SurfaceFlinger.cpp) 判断，当前默认的 `AutoSingleLayer` 配置要求同时满足：

- Transaction 只修改一个图层。
- 是本次处理的第一个 Transaction。
- VSYNC 配置不处于 early 状态。窗口动画、切换刷新率或使用 GPU 合成期间属于 early。
- 只更新缓冲区，没有改变大小等属性。

满足时，未完成的 fence 继续传给 HWC，由显示硬件等待，App 的 GPU 因此多得到一段时间。不满足时，这一帧推迟到下一次提交，对应的跟踪切片名是 `fence unsignaled` 加图层名。

## 7. 归还

### 7.1 release fence 的产生

缓冲区不能在合成后立即归还，因为屏幕还要继续读取，直到新的一帧替换它。[Output::presentFrameAndReleaseLayers](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/surfaceflinger/CompositionEngine/src/Output.cpp) 在每次提交后收集 fence：

```cpp
if (auto hwcLayer = layer->getHwcLayer()) {
    if (auto f = frame.layerFences.find(hwcLayer); f != frame.layerFences.end()) {
        releaseFence = f->second;
    }
}
```

从 HWC 得到的 fence 针对的是该图层上一次的缓冲区。所以第 N 帧的缓冲区，要等第 N+1 帧提交后才能归还。画面静止、App 不再提交新帧时，最后一个缓冲区一直由 SurfaceFlinger 持有，这是正常现象。

图层由 GPU 合成时，SurfaceFlinger 的 GPU 也在读取它，需要把 GPU 合成的 fence 合并进来。

### 7.2 传回 App

归还消息通过一对专用的本地 socket 传递，内容是缓冲区编号、帧编号、release fence 和当前的 `maxAcquired`。写入端在 SurfaceFlinger，读取端在 App 的 `BLASTBufferQueue`。

RenderThread 没有空闲缓冲区时，直接在 [BLASTBufferQueue](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BLASTBufferQueue.cpp) 的 `waitForBufferRelease()` 中等待这个 socket：

```cpp
status_t status =
        mBufferReleaseReader->readBlocking(id, fence, maxAcquiredBufferCount, timeout);
// ...
bbq->releaseBufferCallback(id, fence, maxAcquiredBufferCount);
```

等待的线程自己收消息、自己归还缓冲区，然后继续。不需要先唤醒一个 Binder 线程，再由它唤醒 RenderThread，少了一次线程切换。

### 7.3 帧编号

同一个槽位会反复使用，迟到的归还消息可能对应更早的一帧。[BufferQueueConsumer::releaseBuffer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BufferQueueConsumer.cpp) 比较帧编号：

```cpp
if (frameNumber != mSlots[slot].mFrameNumber &&
        !mSlots[slot].mBufferState.isShared()) {
    return STALE_BUFFER_SLOT;
}
```

不一致时忽略，避免把正在使用的缓冲区错误地标记为空闲。

## 8. 缓冲区堆积

某一帧超时后，即使后续每一帧都按时完成，画面也可能持续晚一个周期显示：

1. 第 N 帧没有赶上预定的周期（例如 SurfaceFlinger 合成超时），屏幕重复显示上一帧。
2. App 照常在每个 VSYNC 绘制，第 N+1 帧按时提交，但这个周期要显示的是第 N 帧。
3. 第 N+1 帧排队等待，之后每一帧都多等一个周期。

此时不再掉帧，但从触摸到显示的延迟增加了。缓冲区用完后，`dequeueBuffer` 在每一帧都要等待归还。源码把这种状态称为 buffer stuffing，说明文档见 [Buffer Stuffing](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BufferStuffing.md)。

`waitForBufferRelease()` 结束时会把等待时长通知给 `Choreographer`，由它把后续动画的时间线推迟一帧，使生产与消费重新对齐。在 Perfetto 中看到每帧的 `dequeueBuffer` 都较长，而 GPU 和 SurfaceFlinger 都不忙，应向前查找第一次超时的帧。

## 9. 观察

打开 `gfx` 跟踪类别后，[FenceMonitor](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/FenceMonitor.cpp) 为每种 fence 创建一个线程，逐个等待并输出切片：

| 线程名 | fence | 切片过长说明 |
|---|---|---|
| `GPU completion` | acquire fence | App 的 GPU 绘制耗时长 |
| `HWC release` | release fence | 缓冲区归还较晚 |

切片名的格式是 `waiting for <名称> <序号>`。这些线程只用于跟踪，它们的等待不影响绘制。

分析 `dequeueBuffer` 耗时，可以按以下顺序区分：

| 现象 | 原因 |
|---|---|
| 只出现在窗口刚打开或尺寸变化时 | 分配图形内存 |
| 内部有较长的 `waitForBufferRelease` | 没有空闲缓冲区，检查归还和堆积 |
| `dequeueBuffer` 很短，`GPU completion` 很长 | GPU 绘制慢，或 GPU 在等 release fence |

日志 `waitForever: ... didn't signal in 3000 ms` 表示 fence 超过 3 秒没有完成。[Fence::waitForever](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/ui/Fence.cpp) 打印后继续等待，通常意味着 GPU 或显示驱动异常，日志中的 `timeline` 和 `drv` 指出产生它的驱动。

本文的结论来自阅读源码，尚未附真机输出。

## 10. 小结

| 问题 | 结论 |
|---|---|
| 有几个缓冲区 | `maxAcquired + maxDequeued`，随最高刷新率和工作时间变化 |
| `dequeueBuffer` 等什么 | 等空闲槽位；release fence 由 GPU 等 |
| 谁等 acquire fence | SurfaceFlinger 检查，满足条件时交给 HWC |
| 何时归还 | 下一帧替换它之后 |
| 为什么不掉帧也有延迟 | 缓冲区堆积 |

## 11. 参考

- [一帧的流程](/android/surfaceflinger/trace-a-frame/)
- [SurfaceFlinger 概览](/android/surfaceflinger/overview/)
