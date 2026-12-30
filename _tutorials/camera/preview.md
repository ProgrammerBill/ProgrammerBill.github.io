---
title: "Camera 预览流程"
summary: 从 CameraManager.openCamera 到画面上屏：流配置、重复请求和图像缓冲区的流动。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - Camera
---

## 1. 背景

相机预览看起来是一段连续的视频，在 Android 中却由一个个独立请求组成：每一帧对应一个请求，请求说明曝光、对焦等参数和输出目标，HAL 完成后返回结果和图像。

本文基于 Camera2，跟踪从打开相机到预览显示的过程。CameraX 建立在 Camera2 之上，底层流程相同。

涉及的主要源文件：

| 位置 | 文件 |
|---|---|
| App 框架 | `frameworks/base/core/java/android/hardware/camera2/impl/`：`CameraDeviceImpl.java`、`CameraCaptureSessionImpl.java` |
| 相机服务 | `frameworks/av/services/camera/libcameraservice/`：`CameraService.cpp`、`api2/CameraDeviceClient.cpp` |
| 设备管理 | 同目录 `device3/Camera3Device.cpp`、`device3/Camera3OutputStream.cpp` |
| HAL 接口 | `hardware/interfaces/camera/device/aidl/` |

## 2. 整体框架

![Camera 框架与数据流向](/img/bill/tutorials/camera/framework.svg)
{: .diagram}

控制信息经过 Binder，图像缓冲区不经过 App 的 Java 代码。预览时，HAL 把图像写入缓冲区，`cameraserver` 再把缓冲区的引用放入 `Surface` 的队列，由 SurfaceFlinger 合成，全程不拷贝图像。

## 3. 打开相机

`CameraManager.openCamera()` 通过 Binder 调用 [CameraService::connectDevice](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/camera/libcameraservice/CameraService.cpp)。服务依次完成：

1. 检查相机权限、用户和前后台状态。
2. 处理冲突。优先级更高的客户端可以抢占，原来的客户端收到 `onDisconnected()`。
3. 创建 `CameraDeviceClient` 和 `Camera3Device`，打开 HAL 设备会话。

应用退到后台后不能继续使用相机，这是系统限制，不是设备异常。

## 4. 配置输出流

创建会话时，应用提供一组 `Surface`。每个 `Surface` 对应一路输出流：

| Surface 来源 | 用途 |
|---|---|
| `SurfaceView` / `TextureView` | 预览 |
| `ImageReader` | 拍照或逐帧分析 |
| `MediaCodec` / `MediaRecorder` | 录像 |

配置过程在 [CameraDeviceImpl.configureStreamsChecked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/hardware/camera2/impl/CameraDeviceImpl.java) 中：

```java
int streamId = mRemoteDevice.createStream(outConfig);
// ...
offlineStreamIds = mRemoteDevice.endConfigure(operatingMode,
```

服务端由 [Camera3Device::configureStreamsLocked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/camera/libcameraservice/device3/Camera3Device.cpp) 把全部流一次性交给 HAL。HAL 检查组合是否支持，并返回每路流需要的缓冲区数量和像素格式。

流的组合有限制。设备支持哪些组合，由硬件级别和 `SCALER_STREAM_CONFIGURATION_MAP` 描述。分辨率或格式不在支持范围内时，会话创建失败，回调 `onConfigureFailed()`。

重新配置流需要停止当前请求，画面会短暂中断，因此应把要用到的 `Surface` 一次配置好。

## 5. 重复请求

### 5.1 提交

应用调用 [setRepeatingRequest](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/hardware/camera2/impl/CameraDeviceImpl.java) 提交一次，之后系统自动重复：

```java
requestInfo = mRemoteDevice.submitRequestList(requestArray, repeating);
```

### 5.2 请求线程

每个相机设备有一个 `RequestThread`。普通请求队列为空时，它取重复请求继续发送，见 [waitForNextRequestLocked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/camera/libcameraservice/device3/Camera3Device.cpp)：

```cpp
while (mRequestQueue.empty()) {
    if (!mRepeatingRequests.empty()) {
        // ...
        const RequestList &requests = mRepeatingRequests;
```

所以预览期间调用 `capture()` 拍照时，拍照请求排在重复请求之前执行，完成后自动恢复预览。

### 5.3 准备缓冲区并发送

发送前，`prepareHalRequests()` 从每个输出 `Surface` 取得一块空缓冲区，然后批量交给 HAL：

```cpp
res = mInterface->processBatchCaptureRequests(requests, &numRequestProcessed);
```

HAL 侧接口是 [processCaptureRequest](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:hardware/interfaces/camera/device/aidl/android/hardware/camera/device/ICameraDeviceSession.aidl)。支持 HAL 缓冲区管理的设备可以由 HAL 在需要时再申请缓冲区，减少占用。

![一个请求从提交到返回的过程](/img/bill/tutorials/camera/request-flow.svg)
{: .diagram}

## 6. 流水线

从提交到完成通常需要几个帧周期，包括曝光、读出和图像处理。为保持帧率，HAL 同时处理多个请求：

![多个请求在流水线中重叠执行](/img/bill/tutorials/camera/pipeline.svg)
{: .diagram}

由此带来两个结果：

- 修改参数后，要过几帧才能看到效果。
- 结果应按帧号对应请求，不能假设“刚提交的请求”就是“下一个结果”。

## 7. 返回结果

HAL 通过 [ICameraDeviceCallback](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:hardware/interfaces/camera/device/aidl/android/hardware/camera/device/ICameraDeviceCallback.aidl) 返回三类信息，它们可以分别到达：

| 内容 | HAL 回调 | App 回调 |
|---|---|---|
| 曝光开始 | `notify`（快门） | `onCaptureStarted()` |
| 元数据 | `processCaptureResult` | `onCaptureProgressed()`、`onCaptureCompleted()` |
| 图像 | `processCaptureResult` | 送入 `Surface`，没有单独回调 |

图像缓冲区到达后，[Camera3OutputStream::queueBufferToConsumer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/camera/libcameraservice/device3/Camera3OutputStream.cpp) 把它放回 `Surface` 的队列。之后与普通界面相同，由 SurfaceFlinger 合成，见[一帧画面的渲染与合成流程](/android/surfaceflinger/trace-a-frame/)。

`SurfaceView` 有独立图层，可以直接由显示硬件叠加。`TextureView` 要先由 App 的 RenderThread 绘制一次，延迟和功耗更高，但可以像普通 View 一样变换。

## 8. 缓冲区与卡顿

每路流的缓冲区数量有限。消费者占用不释放，HAL 就没有可写的缓冲区，**所有流都会停住**，因为同一个请求的输出要一起准备。

典型情况是使用 `ImageReader` 分析图像而没有及时 `close()`：

```kotlin
// 示意代码
reader.setOnImageAvailableListener({ r ->
    r.acquireLatestImage()?.use { image ->
        analyze(image)
    }
}, backgroundHandler)
```

`acquireLatestImage()` 丢弃旧图像只取最新一帧，适合实时分析。`use` 保证图像被关闭。

## 9. 排查方法

```sh
adb shell dumpsys media.camera                  # 设备、客户端、流和请求
adb logcat -s CameraService Camera3-Device Camera3-OutputStream
```

| 现象 | 检查 |
|---|---|
| 打开失败 | 权限、是否被其他应用占用、错误码 |
| 配置失败 | 流组合、分辨率、`Surface` 是否有效 |
| 黑屏但有结果回调 | 预览 `Surface` 是否加入请求 |
| 预览卡住 | 是否有流的缓冲区未归还 |
| 帧率低 | 曝光时间、`CONTROL_AE_TARGET_FPS_RANGE` |
| 画面方向或比例错误 | `SENSOR_ORIENTATION`、预览尺寸与 View 比例 |

光线较暗时帧率下降，往往是自动曝光延长了曝光时间。曝光 50 ms 时，帧率不可能超过 20 fps。

## 10. 小结

- 预览由重复请求驱动，每帧对应一个请求和一个结果。
- 流在会话创建时一次配置，HAL 决定缓冲区数量。
- 请求流水线化执行，参数修改会延迟几帧生效。
- 图像缓冲区直接进入 `Surface`，不经过 App 的 Java 代码。

## 11. 参考

- [Camera2 概览](https://developer.android.com/media/camera/camera2)
- [相机 HAL](https://source.android.com/docs/core/camera/camera3)
- 早期文章：[Camera2 应用](/2020/06/09/camera2-app/)、[Camera API 与 HAL](/2020/11/02/camera-api-and-hal/)
