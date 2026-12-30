---
title: "Android 系统的整体架构"
summary: 从应用到内核的分层、关键进程、源码目录，以及一次系统调用经过哪些层。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 系统架构
---

## 1. 背景

阅读系统源码之前，需要先知道三件事：代码属于哪一层、运行在哪个进程、放在哪个目录。Android 的源码有上百个 Git 仓库，缺少这三项定位信息，很容易在搜索结果里迷路。

本文给出整体框架，后续文章会逐个展开其中的模块。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 第一个用户态进程的配置 | `system/core/rootdir/init.rc` |
| Zygote 入口 | `frameworks/base/core/java/com/android/internal/os/ZygoteInit.java` |
| 系统服务的启动 | `frameworks/base/services/java/com/android/server/SystemServer.java` |
| 服务的获取 | `frameworks/base/core/java/android/app/SystemServiceRegistry.java` |

## 2. 分层

![Android 分层框架图：应用、Java 框架、Native、HAL 与内核](/img/bill/tutorials/tools/layers.svg)
{: .diagram}

| 层 | 语言 | 职责 | 例子 |
|---|---|---|---|
| 应用 | Java / Kotlin | 用户直接使用的功能 | 桌面、设置、第三方 App |
| Java 框架 | Java | 向应用提供 API，在系统进程中管理全局状态 | AMS、WMS、PMS |
| Native 服务与库 | C++ / Rust | 性能敏感或贴近硬件的工作 | SurfaceFlinger、AudioFlinger、libbinder |
| ART | C++ | 执行字节码，管理堆内存 | 解释器、JIT、GC |
| HAL | C++ / Rust 等 | 用统一接口屏蔽硬件差异，由厂商实现 | 音频、相机、显示 |
| 内核 | C | 进程、内存、驱动 | Binder、ALSA、DRM |

分层描述的是依赖关系，不等于进程边界。应用进程里同时存在 Java 框架代码、ART 和 Native 库，它们和 App 的代码共用同一个虚拟地址空间。

## 3. 关键进程

### 3.1 进程从哪里来

内核启动后运行的第一个用户态进程是 `init`。它解析 `.rc` 文件，按配置启动其余 Native 进程。`servicemanager` 的启动写在 [init.rc](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/core/rootdir/init.rc) 中：

```text
# Start essential services.
start servicemanager
start hwservicemanager
start vndservicemanager
```

`Zygote` 也由 `init` 启动。它提前加载框架的类和资源，之后每个 App 进程都由它 `fork()` 产生，因此新进程可以直接共享这些内存页。`system_server` 是 Zygote 创建的第一个 Java 进程，见 [ZygoteInit.forkSystemServer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/com/android/internal/os/ZygoteInit.java)。

![init、Zygote、system_server 和 App 进程的创建关系](/img/bill/tutorials/tools/processes.svg)
{: .diagram}

### 3.2 各进程的职责

| 进程 | 职责 |
|---|---|
| `init` | 启动并监管 Native 服务，管理系统属性 |
| `servicemanager` | 保存“服务名 → Binder 对象”的登记表 |
| `zygote64` | 创建 App 进程 |
| `system_server` | 运行 AMS、WMS、PMS、InputManager 等大部分 Java 系统服务 |
| `surfaceflinger` | 合成各窗口的图层并提交显示 |
| `audioserver` | 运行 AudioFlinger 和 AudioPolicyService |
| `cameraserver` | 运行 CameraService |
| HAL 进程 | 运行厂商实现，通常每个硬件模块一个 |
| App 进程 | 默认每个 App 一个，可用 `android:process` 拆分 |

把相机、音频放在独立进程，一是缩小权限范围，二是限制崩溃影响。`audioserver` 崩溃后由 `init` 重新拉起，而 `system_server` 崩溃会连带 Zygote 和所有 App 重启。

## 4. 一次 API 调用经过哪些层

以调节音量为例，App 执行：

```kotlin
val am = getSystemService(AudioManager::class.java)
am.setStreamVolume(AudioManager.STREAM_MUSIC, 5, 0)
```

`AudioManager` 运行在 App 进程内，它是系统服务的客户端封装。`getSystemService()` 从 [SystemServiceRegistry](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/app/SystemServiceRegistry.java) 的注册表中取得对象：

```java
registerService(Context.AUDIO_SERVICE, AudioManager.class,
        new CachedServiceFetcher<AudioManager>() {
    @Override
    public AudioManager createService(ContextImpl ctx) {
        return new AudioManager(ctx);
    }});
```

随后的调用沿进程边界向下传递：

![setStreamVolume 从 App 到 HAL 经过的进程](/img/bill/tutorials/tools/volume-call.svg)
{: .diagram}

图中每次换到另一个进程，都是一次 Binder 调用。多数系统 API 都遵循同一模式：

1. App 进程内的 `XxxManager` 负责参数整理和客户端缓存。
2. `system_server` 内的 `XxxService` 负责权限检查和全局状态。
3. 与硬件有关的操作再交给 Native 服务或 HAL。

因此，读一个新模块可以先找到这三个类，再看它们之间的 AIDL 接口。

## 5. 源码目录

| 目录 | 内容 | 所在进程 |
|---|---|---|
| `frameworks/base/core/java` | 公开 API 与框架客户端 | 所有 Java 进程 |
| `frameworks/base/services` | Java 系统服务 | `system_server` |
| `frameworks/base/core/jni` | 框架的 JNI 实现 | 所有 Java 进程 |
| `frameworks/native` | libbinder、SurfaceFlinger、InputFlinger | 各 Native 进程 |
| `frameworks/av` | 音频、相机、编解码 | `audioserver`、`cameraserver` 等 |
| `system/core` | init、基础库 | `init` 等 |
| `art` | 运行时 | 所有 Java 进程 |
| `hardware/interfaces` | HAL 的 AIDL/HIDL 接口定义 | HAL 两侧 |
| `packages/modules` | 可独立更新的 Mainline 模块 | 视模块而定 |
| `packages/apps` | 系统应用 | 各应用进程 |

内核不在平台源码树内，通用内核位于单独的 `kernel/common` 仓库。

其中“所在进程”最容易弄错。`InputFlinger` 的源码在 `frameworks/native/services`，但它以库的形式运行在 `system_server` 中，没有名为 `inputflinger` 的常驻进程。确认方法放在[下一篇](/android/tools/reading-source/)。

## 6. 框架与厂商实现的边界

从 Android 8.0 的 Treble 开始，系统分区和厂商分区分开更新，两侧只能通过稳定接口通信：

- `system` 分区：AOSP 框架和系统厂商的改动。
- `vendor` 分区：芯片和硬件厂商提供的 HAL、固件。
- 接口：定义在 `hardware/interfaces`，早期使用 HIDL，新接口使用 AIDL。

这条边界也决定了公开源码能看到哪里。接口以上和 AOSP 参考实现是公开的，具体芯片的 HAL 实现通常不公开，本系列只分析公开部分。

另一条边界来自 Mainline：ART、部分媒体组件等模块以 APEX 的形式独立更新，设备上的版本可能比系统版本新。对照源码时如果发现行为不一致，需要考虑这一点。

## 7. 小结

- Android 按应用、Java 框架、Native、HAL、内核分层，分层不等于进程边界。
- `init` 启动 Native 服务和 Zygote，Zygote 创建 `system_server` 和所有 App。
- 多数系统 API 的结构是 `XxxManager`（App 进程）→ `XxxService`（`system_server`）→ Native 服务或 HAL。
- 阅读代码时，先确定它属于哪一层、运行在哪个进程、位于哪个目录。

## 8. 参考

- [Android 平台架构](https://developer.android.com/guide/platform)
- [AOSP 架构概览](https://source.android.com/docs/core/architecture)
- [Binder 概述](/android/binder/overview/)
