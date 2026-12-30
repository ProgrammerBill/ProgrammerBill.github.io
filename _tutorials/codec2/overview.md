---
title: "Codec2 与编解码"
summary: MediaCodec 的缓冲区模型，以及 CCodec、C2Work 和组件进程的协作方式。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - Codec2
---

## 1. 背景

播放视频需要把压缩数据解码为图像，录像需要反过来。Android 通过 `MediaCodec` 提供统一接口，底层可能是芯片厂商的硬件编解码器，也可能是系统自带的软件实现。

Codec2 是连接两者的框架，用来取代较早的 OMX。本文说明它的结构，并跟踪一帧数据的解码过程。

涉及的主要源文件：

| 内容 | 路径 |
|---|---|
| 框架层 | `frameworks/av/media/libstagefright/MediaCodec.cpp` |
| Codec2 适配层 | `frameworks/av/media/codec2/sfplugin/`：`CCodec.cpp`、`CCodecBufferChannel.cpp` |
| 核心定义 | `frameworks/av/media/codec2/core/include/C2Work.h` |
| 软件组件 | `frameworks/av/media/codec2/components/` |
| HAL 接口 | `hardware/interfaces/media/c2/aidl/` |

## 2. 整体框架

![MediaCodec 与 Codec2 的分层结构](/img/bill/tutorials/codec2/framework.svg)
{: .diagram}

编解码器要处理来自网络和文件的数据，解析代码复杂，历史上出现过较多安全漏洞。把组件放在独立进程，可以限制漏洞的影响范围，崩溃时也不会带走应用。

## 3. MediaCodec 的使用模型

`MediaCodec` 有两组缓冲区，应用在输入端填充压缩数据，在输出端取得结果：

![MediaCodec 的输入和输出缓冲区循环](/img/bill/tutorials/codec2/buffer-loop.svg)
{: .diagram}

| 步骤 | 方法 |
|---|---|
| 创建 | `createDecoderByType()` |
| 配置 | `configure(format, surface, crypto, flags)` |
| 启动 | `start()` |
| 输入 | `dequeueInputBuffer()` → 填充 → `queueInputBuffer()` |
| 输出 | `dequeueOutputBuffer()` → 使用 → `releaseOutputBuffer()` |
| 结束 | 输入带 `BUFFER_FLAG_END_OF_STREAM` 的缓冲区，等待输出端出现同样的标志 |

异步模式用 `setCallback()` 接收通知，不需要轮询，推荐使用。

输入和输出不是一一对应的。解码器可能需要多帧输入才产生第一帧输出，B 帧还会使输出顺序与输入顺序不同。应使用时间戳对应，不能按次数计算。

## 4. 选择实现

[MediaCodec::GetCodecBase](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/libstagefright/MediaCodec.cpp) 根据名称选择底层：

```cpp
if (name.startsWithIgnoreCase("c2.")) {
    return CreateCCodec();
} else if (name.startsWithIgnoreCase("omx.")) {
    // at this time only ACodec specifies a mime type.
    return new ACodec;
```

因此从名称就能判断使用的框架。常见前缀：

| 名称 | 含义 |
|---|---|
| `c2.android.*` | 系统自带的软件实现 |
| `c2.` 加厂商名 | 厂商实现，通常为硬件 |
| `OMX.*` | 旧框架 |

判断是否为硬件加速应使用 `MediaCodecInfo.isHardwareAccelerated()`，而不是解析名称。

## 5. CCodec 与 CCodecBufferChannel

`CCodec` 负责控制，`CCodecBufferChannel` 负责数据：

| 类 | 工作 |
|---|---|
| [CCodec](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/codec2/sfplugin/CCodec.cpp) | 创建组件、配置参数、启动和停止、处理状态 |
| [CCodecBufferChannel](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/codec2/sfplugin/CCodecBufferChannel.cpp) | 管理缓冲区、提交输入、接收输出、送往 `Surface` |

配置时，`CCodec` 把 `MediaFormat` 中的键转换为 Codec2 的参数。每个参数是一个有编号的结构体，组件可以声明支持的范围，并对不支持的值返回错误或调整后的值。

## 6. C2Work：工作单元

Codec2 用 [C2Work](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/codec2/core/include/C2Work.h) 描述一次处理，同时包含输入和输出：

```cpp
struct C2Work {
// ...
    std::shared_ptr<C2WorkChainInfo> chainInfo;
// ...
    C2FrameData input;
```

| 成员 | 内容 |
|---|---|
| `input` | 输入数据、时间戳、帧序号、标志 |
| `worklets` | 处理步骤，每一步包含参数和输出 |
| `result` | 处理结果 |

客户端提交 `C2Work`，组件填写输出后把同一个对象返回。参数可以随 `C2Work` 一起提交，在指定的帧生效，例如动态调整码率。

## 7. 跟踪一帧

![一帧数据的解码过程](/img/bill/tutorials/codec2/work-flow.svg)
{: .diagram}

### 7.1 提交输入

应用调用 `queueInputBuffer()` 后，消息依次经过 `MediaCodec` 和 `CCodecBufferChannel`。[queueInputBufferInternal](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/codec2/sfplugin/CCodecBufferChannel.cpp) 创建 `C2Work` 并提交给组件：

```cpp
err = std::atomic_load(&mComponent)->queue(&items);
```

`mComponent` 是组件的客户端代理，请求跨进程到达组件所在进程。压缩数据放在共享缓冲区中，只传递引用。

### 7.2 组件处理

软件组件的公共逻辑在 [SimpleC2Component::processQueue](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/codec2/components/base/SimpleC2Component.cpp)。它从队列取出工作，交给具体解码器：

```cpp
process(work, mOutputBlockPool);
```

`process()` 由子类实现，例如调用第三方解码库。输出图像从缓冲池申请，可以直接是 `GraphicBuffer`。硬件组件由厂商实现，内部通常把任务交给内核驱动，等待完成中断。

### 7.3 返回输出

组件完成后调用监听器，经 [CCodec::onWorkDone](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/codec2/sfplugin/CCodec.cpp) 进入 `CCodecBufferChannel`：

```cpp
mChannel->onWorkDone(
        std::move(work), inputFormat, outputFormat,
```

缓冲通道按显示顺序整理输出，再通知应用有可用的输出缓冲区。

### 7.4 显示

配置了 `Surface` 时，`releaseOutputBuffer(index, true)` 触发 [renderOutputBuffer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/media/codec2/sfplugin/CCodecBufferChannel.cpp)，把图像送入 `Surface`：

```cpp
status_t result = std::atomic_load(&mComponent)->queueToOutputSurface(block, qbi, &qbo);
```

传递的是图形缓冲区的引用，解码后的图像不拷贝到应用内存。只有不配置 `Surface`，并用 `getOutputImage()` 读取时，才需要 CPU 访问像素。

使用带时间戳的重载 `releaseOutputBuffer(index, renderTimestampNs)` 可以指定显示时刻，适合音画同步。

## 8. 缓冲区不归还

输出缓冲区数量有限。应用长时间持有不释放，组件就无法申请新的输出，解码停止，随后输入缓冲区也不再可用。表现为两端的 `dequeue` 都超时，但没有错误。

另一个常见原因是没有消费输出就一直送输入。同步模式中，应在同一个循环里交替处理输入和输出。

## 9. 排查方法

```sh
adb shell dumpsys media.player                   # 编解码器列表和能力
adb logcat -s MediaCodec CCodec CCodecBufferChannel
adb shell ps -A | grep -iE "codec|c2"            # 组件所在进程
```

| 现象 | 检查 |
|---|---|
| `configure()` 失败 | 分辨率、profile、level 是否在能力范围内 |
| 花屏 | 是否从关键帧开始，是否丢失 SPS/PPS 等配置数据 |
| 解码停住 | 输出缓冲区是否释放 |
| 颜色错误 | 色彩空间、动态范围、YUV 排列和行跨度 |
| 性能不足 | 是否选到软件实现 |
| 创建失败 | 同时使用的实例数是否超过上限，未使用的是否 `release()` |

直接读取 YUV 时，行跨度（stride）往往大于图像宽度。应从 `Image.Plane` 取得 `rowStride` 和 `pixelStride`，不能假设数据紧密排列。

## 10. 小结

- `MediaCodec` 是统一接口，名称以 `c2.` 开头的使用 Codec2。
- `CCodec` 负责控制，`CCodecBufferChannel` 负责缓冲区。
- `C2Work` 同时描述输入、参数和输出，在客户端与组件进程之间往返。
- 配合 `Surface` 使用时，解码图像不经过应用内存。

## 11. 参考

- [MediaCodec](https://developer.android.com/reference/android/media/MediaCodec)
- [媒体框架强化](https://source.android.com/docs/core/media/framework-hardening)
- 早期文章：[Android Codec2 框架分析](/2022/05/11/Android-Codec2框架分析/)
