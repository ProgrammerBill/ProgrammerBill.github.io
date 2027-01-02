---
title: "一帧画面的渲染与合成流程"
summary: 从 VSYNC 到像素上屏：主线程、RenderThread、BLASTBufferQueue、SurfaceFlinger 和 HAL 的完整通路。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - SurfaceFlinger
---

## 1. 背景

[上一篇](/android/surfaceflinger/overview/)介绍了合成的核心概念。本文跟踪一帧画面，从 App 调用 `invalidate()` 到显示在屏幕上，并说明怎样用这条通路分析掉帧。

涉及的主要源文件：

| 位置 | 文件 |
|---|---|
| App 主线程 | `frameworks/base/core/java/android/view/Choreographer.java` |
| RenderThread | `frameworks/base/libs/hwui/renderthread/`：`DrawFrameTask.cpp`、`CanvasContext.cpp` |
| 缓冲区提交 | `frameworks/native/libs/gui/BLASTBufferQueue.cpp` |
| SurfaceFlinger | `frameworks/native/services/surfaceflinger/`：`SurfaceFlinger.cpp`、`Scheduler/Scheduler.cpp`、`CompositionEngine/src/Output.cpp` |

## 2. 整体通路

![一帧画面从 App 到显示设备的通路](/img/bill/tutorials/surfaceflinger/frame-path.svg)
{: .diagram}

## 3. 主线程：生成绘制命令

`invalidate()` 让 `Choreographer` 请求下一次 VSYNC。信号到来后执行 `doFrame()`，依次处理输入、动画和遍历，过程见 [WMS 与 View 的绘制](/android/window/wms-and-views/)。

`doFrame()` 会比较预定时刻与实际执行时刻。差距达到一定帧数时打印日志，见 [Choreographer.doFrame](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/Choreographer.java)：

```java
final long skippedFrames = jitterNanos / frameIntervalNanos;
if (skippedFrames >= SKIPPED_FRAME_WARNING_LIMIT) {
    Log.i(TAG, "Skipped " + skippedFrames + " frames!  "
```

这条日志说明主线程没能按时**开始**处理，原因是前面的消息占用了主线程，而不是这一帧本身画得慢。

## 4. 主线程与 RenderThread 同步

主线程记录完显示列表后，把任务交给 RenderThread，并等待，见 [DrawFrameTask::postAndWait](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/libs/hwui/renderthread/DrawFrameTask.cpp)：

```cpp
void DrawFrameTask::postAndWait() {
    ATRACE_CALL();
    AutoMutex _lock(mLock);
    mRenderThread->queue().post([this]() { run(); });
    mSignal.wait(mLock);
}
```

RenderThread 在 [DrawFrameTask::run](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/libs/hwui/renderthread/DrawFrameTask.cpp) 中先复制显示列表，再释放主线程，然后绘制：

```cpp
canUnblockUiThread = syncFrameState(info);
// ...
if (canUnblockUiThread) {
    unblockUiThread();
}
// ...
    context->draw(solelyTextureViewUpdates);
```

主线程只等待同步，不等待绘制。同步期间会上传新的 `Bitmap` 纹理，所以首次显示大图时，主线程的等待可能明显变长。

## 5. RenderThread：GPU 绘制

[CanvasContext::draw](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/libs/hwui/renderthread/CanvasContext.cpp) 的主要步骤：

| 步骤 | 函数 | 工作 |
|---|---|---|
| 1 | `mRenderPipeline->getFrame()` | 取得缓冲区，内部调用 `dequeueBuffer` |
| 2 | `mRenderPipeline->draw()` | Skia 把显示列表转换为 OpenGL 或 Vulkan 命令 |
| 3 | `mRenderPipeline->swapBuffers()` | 提交命令，内部调用 `queueBuffer` |

`swapBuffers()` 返回时 GPU 通常还没画完，缓冲区附带 acquire fence 一起提交。

`dequeueBuffer` 可能阻塞。所有缓冲区都在使用时，说明生产速度超过了消费速度，RenderThread 要等待归还。在 Perfetto 中看到很长的 `dequeueBuffer`，应该检查下游的合成或 GPU，而不是当前这一帧的绘制代码。

## 6. BLASTBufferQueue：提交 Transaction

`queueBuffer` 之后触发 [BLASTBufferQueue::onFrameAvailable](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BLASTBufferQueue.cpp)，在 [acquireNextBufferLocked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BLASTBufferQueue.cpp) 中取出缓冲区，连同 fence 和帧编号写入 Transaction：

```cpp
t->setBuffer(mSurfaceControl, buffer, fence, bufferItem.mFrameNumber, mProducerId,
```

随后以 oneway 方式发给 SurfaceFlinger，App 侧的工作到此结束。

## 7. SurfaceFlinger：commit

### 7.1 接收

Transaction 由 Binder 线程放入队列，再通过 [setTransactionFlags](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/surfaceflinger/SurfaceFlinger.cpp) 请求下一次提交：

```cpp
scheduleCommit(frameHint);
```

真正的处理都在主线程，由 VSYNC 触发 [Scheduler::onFrameSignal](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/surfaceflinger/Scheduler/Scheduler.cpp)，分为 commit 和 composite 两个阶段。

### 7.2 应用修改

`SurfaceFlinger::commit()` 取出已就绪的 Transaction，应用到图层，并生成图层快照。

Transaction 就绪的条件之一是 acquire fence 已经完成。未完成时可能留到下一帧，这样某个 App 的 GPU 任务过慢，只影响它自己，不会拖慢整个屏幕。

某些情况下允许不等待 fence，直接把未完成的缓冲区交给后续环节，由硬件等待。是否采用由系统配置和图层情况决定，条件见 [BufferQueue 与 Fence 深入](/android/surfaceflinger/buffer-and-fence/)。

## 8. SurfaceFlinger：composite

`SurfaceFlinger::composite()` 收集需要刷新的显示设备，交给 CompositionEngine。每个输出设备执行 [Output::present](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/surfaceflinger/CompositionEngine/src/Output.cpp)：

```cpp
updateColorProfile(refreshArgs);
updateCompositionState(refreshArgs);
planComposition();
writeCompositionState(refreshArgs);
setColorTransform(refreshArgs);
beginFrame();
// ...
    prepareFrame();
// ...
finishFrame(std::move(result));
```

| 步骤 | 工作 |
|---|---|
| `updateCompositionState` | 更新每个可见图层的合成状态和几何信息 |
| `writeCompositionState` | 把图层状态写给 HAL |
| `prepareFrame` | 与 HAL 协商合成方式 |
| `finishFrame` | 需要时用 GPU 合成客户端图层 |
| `presentFrameAndReleaseLayers` | 提交显示，取得 release fence |

被上层不透明图层完全遮住的图层，在 `present()` 之前的 `Output::prepare()` 中就被排除，不参与合成。

协商发生在 [HWComposer::getDeviceCompositionChanges](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/surfaceflinger/DisplayHardware/HWComposer.cpp)。当前没有图层需要 GPU 合成，并且不会过早显示时，可以把验证和提交合并为一次调用：

```cpp
if (canSkipValidate) {
    // ...
    error = hwcDisplay->presentOrValidate(expectedPresentTime, frameInterval.getPeriodNsecs(),
```

HAL 认为不需要改动时直接完成显示，省去一次往返。

## 9. 显示与归还

HAL 在下一次 VSYNC 切换到新的一帧。present fence 在此时完成，SurfaceFlinger 用它校准 VSYNC 模型。

旧缓冲区不再被读取后，release fence 完成。SurfaceFlinger 通过回调把缓冲区编号和 fence 交还 App 的 `BLASTBufferQueue`，缓冲区重新变为空闲，可以再次使用。

![缓冲区在各阶段的归属与 fence](/img/bill/tutorials/surfaceflinger/fence-path.svg)
{: .diagram}

## 10. 延迟与掉帧

App 在一个周期内绘制，SurfaceFlinger 在随后的周期内合成，再等待显示，因此从 VSYNC 到上屏通常需要两到三个刷新周期。掉帧则是某个环节没有在期限内完成。

Perfetto 的帧时间线（Frame Timeline）给每一帧标出预期时间和实际时间，并给出掉帧归因：

| 现象 | 位置 | 方向 |
|---|---|---|
| 主线程 `doFrame` 过长 | App 主线程 | 简化布局，减少主线程工作 |
| `doFrame` 开始得晚 | App 主线程 | 检查前一条消息 |
| `DrawFrame` 过长 | RenderThread | 减少过度绘制、大图上传 |
| `dequeueBuffer` 等待 | 下游 | 检查 GPU 和合成 |
| GPU 完成过晚 | GPU | 降低着色复杂度、模糊范围 |
| SurfaceFlinger 主线程过长 | SurfaceFlinger | 检查图层数量和 GPU 合成 |

抓取命令：

```sh
adb shell perfetto -o /data/misc/perfetto-traces/frame.perfetto-trace \
    -t 10s -b 64mb --app com.example.app sched freq gfx view input
```

简单模式不一定包含帧时间线数据源。需要时在 [ui.perfetto.dev](https://ui.perfetto.dev) 的录制页面勾选 Frame Timeline，再使用它生成的配置。

## 11. 小结

| 阶段 | 执行者 | 输出 |
|---|---|---|
| 记录命令 | App 主线程 | 显示列表 |
| GPU 绘制 | App RenderThread | 缓冲区和 acquire fence |
| 提交 | `BLASTBufferQueue` | Transaction |
| commit | SurfaceFlinger 主线程 | 图层快照 |
| composite | SurfaceFlinger 与 HAL | 一帧输出 |
| 归还 | HAL → App | release fence |

## 12. 参考

- [检测界面卡顿](https://developer.android.com/topic/performance/vitals/render)
- [Perfetto 帧时间线](https://perfetto.dev/docs/data-sources/frametimeline)
- [跟踪一次触摸的分发](/android/input/trace-a-touch/)
