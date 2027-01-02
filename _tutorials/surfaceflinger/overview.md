---
title: "SurfaceFlinger 合成机制概述"
summary: 图层、缓冲区队列、VSYNC 和硬件合成器如何配合，把多个窗口合成为一帧。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - SurfaceFlinger
---

## 1. 背景

屏幕上同时有状态栏、应用窗口、导航栏，它们由不同进程绘制。SurfaceFlinger 收集这些图层，按层级、位置和透明度合成为一帧，交给显示设备。

本文介绍它的核心概念，[下一篇](/android/surfaceflinger/trace-a-frame/)跟踪一帧的完整过程。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 服务主体 | `frameworks/native/services/surfaceflinger/SurfaceFlinger.cpp` |
| 合成 | 同目录 `CompositionEngine/src/Output.cpp`、`DisplayHardware/HWComposer.cpp` |
| 调度 | 同目录 `Scheduler/` |
| 缓冲区队列 | `frameworks/native/libs/gui/`：`BufferQueueProducer.cpp`、`BLASTBufferQueue.cpp` |
| 合成器 HAL | `hardware/interfaces/graphics/composer/aidl/` |

## 2. 整体框架

![SurfaceFlinger 的整体框架](/img/bill/tutorials/surfaceflinger/framework.svg)
{: .diagram}

SurfaceFlinger 是独立进程，由 `init` 启动。它有两类客户端：

- App 等内容提供者，提交已画好的缓冲区。
- WMS 等管理者，修改图层的位置、层级、裁剪和透明度。

两类操作都通过 Transaction 提交，经 Binder 到达 [SurfaceFlinger::setTransactionState](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/surfaceflinger/SurfaceFlinger.cpp)。

## 3. 核心概念

### 3.1 Layer 与 SurfaceControl

图层（Layer）是合成的基本单位，包含一块缓冲区和一组属性。`SurfaceControl` 是客户端持有的句柄，用来修改图层属性。`Surface` 是生产者接口，用来提供缓冲区。

| 对象 | 用途 | 典型使用者 |
|---|---|---|
| `Surface` | 绘制内容 | App 的 RenderThread |
| `SurfaceControl` | 修改位置、层级、透明度 | WMS、动画 |

图层构成一棵树，子图层继承父图层的位置和透明度，与 WMS 的窗口树对应。

### 3.2 Transaction

Transaction 把多个修改合成一个整体，要么全部在同一帧生效，要么都不生效。没有它，窗口大小改变和新内容到达可能发生在不同帧，产生闪烁或黑边。

### 3.3 GraphicBuffer

图形缓冲区由图形内存分配器分配，本质是一块可以跨进程共享的内存。传递时只传文件描述符，不拷贝像素。1080×2400、每像素 4 字节的一帧约 10 MB，每秒 60 帧时拷贝一次就需要约 600 MB/s 的带宽，因此全程不拷贝很重要。

### 3.4 Fence

GPU 是异步执行的，CPU 提交命令后 GPU 可能还没画完。Fence 表示“某项硬件工作何时完成”，与缓冲区一起传递：

| Fence | 含义 |
|---|---|
| acquire fence | 生产者画完的时刻，合成前必须等待它 |
| release fence | 显示设备不再读取的时刻，生产者重新写入前必须等待它 |
| present fence | 这一帧真正显示的时刻 |

有了 Fence，CPU 不必等待 GPU 完成就能继续处理后面的工作。

## 4. 缓冲区队列

App 与 SurfaceFlinger 之间是生产者与消费者的关系，由 BufferQueue 管理：

![BufferQueue 中缓冲区的状态循环](/img/bill/tutorials/surfaceflinger/buffer-queue.svg)
{: .diagram}

| 操作 | 调用者 | 作用 |
|---|---|---|
| `dequeueBuffer` | 生产者 | 取得一块空闲缓冲区 |
| `queueBuffer` | 生产者 | 提交已画好的缓冲区 |
| `acquireBuffer` | 消费者 | 取得最新内容 |
| `releaseBuffer` | 消费者 | 归还 |

App 窗口使用 [BLASTBufferQueue](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/gui/BLASTBufferQueue.cpp)，队列的消费者一端也位于 App 进程。它取出缓冲区后，放进 Transaction 发给 SurfaceFlinger：

```cpp
t->setBuffer(mSurfaceControl, buffer, fence, bufferItem.mFrameNumber, mProducerId,
```

这样缓冲区与窗口几何信息可以放在同一个 Transaction 中，解决了两者不同步的问题。较早的版本中，消费者一端在 SurfaceFlinger 进程，旧资料里的 `BufferQueueLayer` 描述的是那种结构。

队列中有多块缓冲区：一块正在显示，一块等待合成，一块正在绘制。App 偶尔超时一帧，可以由已排队的内容补上。代价是缓冲越多，延迟越高。数量的计算方法见 [BufferQueue 与 Fence 深入](/android/surfaceflinger/buffer-and-fence/)。

## 5. VSYNC

显示设备按固定频率刷新，60 Hz 的周期约 16.7 ms，120 Hz 约 8.3 ms。每次刷新开始时产生 VSYNC 信号。

App 和 SurfaceFlinger 都由 VSYNC 驱动，但时刻不同：

![VSYNC 下 App 与 SurfaceFlinger 的错开执行](/img/bill/tutorials/surfaceflinger/vsync.svg)
{: .diagram}

SurfaceFlinger 不会为每次硬件 VSYNC 都接收中断。它用少量采样建立模型，预测后续时刻，再根据工作时长提前唤醒 App 和自己。画面静止时不再请求 VSYNC，以便节省电量。

所以“VSYNC 每 16.7 ms 触发一次 App 绘制”并不准确：只有 App 请求了下一帧，才会收到信号。

## 6. 两种合成方式

| 方式 | 执行者 | 特点 |
|---|---|---|
| 设备合成（DEVICE） | 显示硬件 | 扫描输出时直接叠加，功耗低，但图层数量和格式有限制 |
| 客户端合成（CLIENT） | GPU，通过 RenderEngine | 没有限制，需要额外的 GPU 工作和一块输出缓冲区 |

由 HAL 决定每个图层用哪种方式，类型定义在 [Composition](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:hardware/interfaces/graphics/composer/aidl/android/hardware/graphics/composer3/Composition.aidl) 中。SurfaceFlinger 提出建议，HAL 检查后返回需要修改的图层：

![SurfaceFlinger 与 HAL 协商合成方式](/img/bill/tutorials/surfaceflinger/hwc-negotiate.svg)
{: .diagram}

一帧可以混用两种方式：GPU 先把一部分图层合成到一块缓冲区，显示硬件再把它与其余图层叠加。

圆角、模糊、复杂变换往往需要 GPU 合成。对没有内容变化的图层，SurfaceFlinger 还可能缓存合成结果，减少重复工作。

## 7. 刷新率

支持多刷新率的设备由 SurfaceFlinger 选择当前刷新率，依据包括：

- 图层最近的更新频率，例如 24 fps 的视频适合 48 Hz 或 120 Hz。
- App 通过 `setFrameRate()` 提出的期望。
- 触摸时提高刷新率，静止一段时间后降低。

因此两次测量的帧周期不同，不一定是性能问题，应先确认当时的刷新率。

## 8. 观察

```sh
adb shell dumpsys SurfaceFlinger                  # 图层、显示、合成方式
adb shell dumpsys SurfaceFlinger --list           # 图层名称
adb shell dumpsys SurfaceFlinger --latency-clear
adb shell dumpsys gfxinfo com.example.app
```

第一条命令的输出中，每个显示设备有一张表，列出每个图层使用 `DEVICE` 还是 `CLIENT`。滚动卡顿而 GPU 负载偏高时，可以先看是否有过多图层退回到 `CLIENT`。

## 9. 小结

- SurfaceFlinger 按图层合成，内容和属性都通过 Transaction 提交。
- 缓冲区跨进程共享，不拷贝像素，Fence 表示硬件工作的完成时刻。
- App 与 SurfaceFlinger 按 VSYNC 错开执行，静止画面不产生新的帧。
- 合成方式由 HAL 决定，硬件叠加更省电，GPU 合成没有数量限制。

## 10. 参考

- [Android 图形架构](https://source.android.com/docs/core/graphics)
- [硬件混合渲染器 HAL](https://source.android.com/docs/core/graphics/hwc)
- [BufferQueue 和 Gralloc](https://source.android.com/docs/core/graphics/arch-bq-gralloc)
