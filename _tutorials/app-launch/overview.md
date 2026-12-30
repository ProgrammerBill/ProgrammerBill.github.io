---
title: "应用启动流程概述"
summary: 冷启动、温启动、热启动的区别，参与启动的进程和对象，以及启动窗口的作用。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 应用启动
---

## 1. 背景

点击桌面图标后，App 的第一个界面出现。这个过程主要涉及桌面、`system_server`、Zygote、App、SystemUI 和 SurfaceFlinger 六个进程。

本文介绍参与者和整体阶段，[下一篇](/android/app-launch/trace-a-launch/)沿源码跟踪一次冷启动。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| Activity 与任务管理 | `frameworks/base/services/core/java/com/android/server/wm/`：`ActivityTaskManagerService.java`、`ActivityStarter.java`、`ActivityTaskSupervisor.java` |
| 进程管理 | `frameworks/base/services/core/java/com/android/server/am/`：`ActivityManagerService.java`、`ProcessList.java` |
| App 侧 | `frameworks/base/core/java/android/app/ActivityThread.java` |

## 2. 三种启动

| 类型 | 启动前的状态 | 需要做的工作 |
|---|---|---|
| 冷启动 | 进程不存在 | 创建进程、创建 `Application`、创建 Activity、首帧绘制 |
| 温启动 | 进程存在，Activity 需要重建 | 创建 Activity、首帧绘制 |
| 热启动 | 进程和 Activity 都在 | 切换到前台，通常只需重新绘制 |

系统用一个判断区分是否需要创建进程，见 [ActivityTaskSupervisor.startSpecificActivity](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/ActivityTaskSupervisor.java)：

```java
if (wpc != null && wpc.hasThread()) {
    try {
        realStartActivityLocked(r, wpc, andResume, checkConfig);
        return;
// ...
mService.startProcessAsync(r, knownToBeDead, isTop,
        isTop ? HostingRecord.HOSTING_TYPE_TOP_ACTIVITY
                : HostingRecord.HOSTING_TYPE_ACTIVITY);
```

目标进程存在且已连接时，直接通知它创建 Activity，否则先启动进程。

## 3. 参与者

![应用启动涉及的进程和对象](/img/bill/tutorials/app-launch/participants.svg)
{: .diagram}

`system_server` 中的职责分为两部分，从 Android 10 开始拆成两个服务：

| 服务 | 管理对象 | 所在包 |
|---|---|---|
| ATMS（`ActivityTaskManagerService`） | Activity、任务栈、显示 | `com.android.server.wm` |
| AMS（`ActivityManagerService`） | 进程、Service、广播、内存优先级 | `com.android.server.am` |

两者各有一把锁。ATMS 需要启动进程时，通过消息转给 AMS，避免持有自己的锁再去请求对方的锁：

```java
// Post message to start process to avoid possible deadlock of calling into AMS with the
// ATMS lock held.
final Message m = PooledLambda.obtainMessage(ActivityManagerInternal::startProcess,
        mAmInternal, activity.processName, activity.info.applicationInfo, knownToBeDead,
        isTop, hostingType, activity.intent.getComponent());
mH.sendMessage(m);
```

这段代码位于 [startProcessAsync](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/ActivityTaskManagerService.java)。

### 3.1 同一个 Activity 的三种表示

| 对象 | 所在进程 | 作用 |
|---|---|---|
| `ActivityRecord` | `system_server` | 系统保存的状态，也是窗口层级中的节点 |
| `ActivityClientRecord` | App | `ActivityThread` 保存的状态 |
| `Activity` | App | 应用代码 |

三者通过同一个 Binder token 对应。App 向系统报告状态时带上 token，系统据此找到 `ActivityRecord`。

### 3.2 双向的 Binder 接口

| 方向 | 接口 | 用途 |
|---|---|---|
| App → 系统 | `IActivityTaskManager`、`IActivityManager` | 请求启动、报告状态 |
| 系统 → App | `IApplicationThread` | 绑定应用、下发生命周期 |

`IApplicationThread` 的实现是 `ActivityThread` 的内部类 `ApplicationThread`。它在 Binder 线程上收到请求，再转成消息交给主线程，所以生命周期回调都在主线程执行。

## 4. 冷启动的阶段

![冷启动的五个阶段](/img/bill/tutorials/app-launch/phases.svg)
{: .diagram}

| 阶段 | 主要工作 | 应用能否优化 |
|---|---|---|
| 解析与检查 | 查找目标 Activity、检查权限、确定任务栈 | 否 |
| 创建进程 | Zygote `fork()` | 否 |
| 绑定应用 | 加载 APK、安装 ContentProvider、`Application.onCreate()` | 是 |
| 创建 Activity | `onCreate()`、加载布局、`onResume()` | 是 |
| 首帧 | 测量、布局、绘制、合成 | 是 |

启动第一个 Activity 之前，桌面的 Activity 会先进入暂停。目标进程的创建与桌面的暂停可以并行，不必完全串行。

## 5. 启动窗口

从点击到 App 画出首帧之间，屏幕需要有内容，否则用户会以为没有响应。系统在 App 进程就绪之前先显示启动窗口（Starting Window），Android 12 起它统一为 SplashScreen 样式，由 SystemUI 进程根据主题属性绘制。

入口在 [ActivityRecord.showStartingWindow](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/ActivityRecord.java)。有合适的快照时，热启动或温启动可能改为显示上次的界面截图。

由此产生两个常见现象：

- 点击后很快有画面，但停留在图标页面，说明 App 自身初始化慢。
- 启动窗口消失后出现空白，说明首帧已经提交，但内容还没有加载完。

## 6. 任务栈与启动模式

目标 Activity 放入哪个任务，由启动模式、`Intent` 标志和 `taskAffinity` 共同决定，计算过程在 `ActivityStarter` 中：

| 模式 | 行为 |
|---|---|
| `standard` | 每次创建新实例 |
| `singleTop` | 已在栈顶时复用，回调 `onNewIntent()` |
| `singleTask` | 任务中只有一个实例，复用时清除它上面的 Activity |
| `singleInstance` | 独占一个任务 |
| `singleInstancePerTask` | 作为任务的根，每个任务一个实例（Android 12 起） |

用 `dumpsys activity activities` 可以查看当前的任务和 Activity 顺序。

## 7. bindService 与启动的关系

[Binder 概述](/android/binder/overview/)中提到，App 的 Service 不注册到 ServiceManager。它的连接过程与启动 Activity 类似：

![bindService 获取 Binder 引用的过程](/img/bill/tutorials/app-launch/bind-service.svg)
{: .diagram}

AMS 在中间转交 Binder 对象：服务端 App 通过 `publishService()` 把 `onBind()` 的返回值交给 AMS，AMS 再通过 `IServiceConnection.connected()` 交给客户端。此后两个 App 直接通信，AMS 不再参与每次调用。

## 8. 小结

- 冷启动需要创建进程，温启动只重建 Activity，热启动只切换前台。
- ATMS 管理 Activity 和任务，AMS 管理进程，两者通过消息和内部接口协作。
- 系统通过 `IApplicationThread` 通知 App，App 转到主线程执行。
- 启动窗口由系统绘制，用来掩盖进程创建和初始化的时间。

## 9. 参考

- [应用启动时间](https://developer.android.com/topic/performance/vitals/launch-time)
- [Android 启动模式](/2019/01/29/android-start-modes/)、[Android AMS 简析](/2019/01/24/android-ams/)：2019 年的旧文，当时 Activity 管理仍在 AMS 中。
- [从 init 到 Zygote](/android/boot/init-to-zygote/)
