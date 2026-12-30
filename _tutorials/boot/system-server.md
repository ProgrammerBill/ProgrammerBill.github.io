---
title: "SystemServer 与系统服务"
summary: 分析 system_server 的启动顺序、启动阶段、服务的注册方式和 Watchdog。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 启动
---

## 1. 背景

[上一篇](/android/boot/init-to-zygote/)结束时，Zygote 创建了 `system_server` 进程。AMS、WMS、PMS 等大部分 Java 系统服务都运行在这个进程中。本文分析这些服务的启动顺序、依赖关系的处理方式，以及从服务启动到桌面出现的过程。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 启动入口 | `frameworks/base/services/java/com/android/server/SystemServer.java` |
| 服务的基类与管理 | `frameworks/base/services/core/java/com/android/server/`：`SystemService.java`、`SystemServiceManager.java` |
| 监控 | `frameworks/base/services/core/java/com/android/server/Watchdog.java` |

## 2. 整体流程

![SystemServer.run 的启动流程](/img/bill/tutorials/boot/system-server-flow.svg)
{: .diagram}

## 3. 进程初始化

[SystemServer.run](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/java/com/android/server/SystemServer.java) 先准备运行环境：

```java
BinderInternal.setMaxThreads(sMaxBinderThreads);
// ...
Looper.prepareMainLooper();
// ...
System.loadLibrary("android_servers");
// ...
createSystemContext();
// ...
mSystemServiceManager = new SystemServiceManager(mSystemContext);
```

- Binder 线程上限设为 31，高于普通应用的 15，因为它要同时响应所有 App。
- `libandroid_servers.so` 包含系统服务的 JNI 实现，InputManager 的 C++ 部分就在其中。
- `createSystemContext()` 创建一个系统 `Context`，服务用它访问框架资源。

然后分四批启动服务，最后进入消息循环：

```java
startBootstrapServices(t);
startCoreServices(t);
startOtherServices(t);
startApexServices(t);
// ...
Looper.loop();
```

| 批次 | 内容 | 例子 |
|---|---|---|
| Bootstrap | 相互依赖、其他服务都需要的 | ATMS、AMS、电源、显示、PMS |
| Core | 基本服务 | 电池、使用统计、WebView 更新 |
| Other | 其余大部分服务 | 输入、窗口、通知、音频 |
| Apex | Mainline 模块提供的服务 | 由各模块声明 |

这些方法都在主线程依次执行，所以启动顺序就是代码顺序。可以并行的工作交给 `SystemServerInitThreadPool`。

## 4. 服务的启动方式

### 4.1 SystemService

多数服务继承 `SystemService`，由 [SystemServiceManager.startService](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/SystemServiceManager.java) 创建并启动：

```java
mServices.add(service);

// Start it.
long time = SystemClock.elapsedRealtime();
try {
    service.onStart();
} catch (RuntimeException ex) {
    throw new RuntimeException("Failed to start service " + service.getClass().getName()
            + ": onStart threw an exception", ex);
}
```

服务在 `onStart()` 中完成最基本的初始化，并公开两种接口：

| 方法 | 注册位置 | 使用者 |
|---|---|---|
| `publishBinderService()` | ServiceManager | 其他进程，通过 Binder 调用 |
| `publishLocalService()` | 进程内的 `LocalServices` | `system_server` 内的其他服务 |

阅读系统代码时常见的 `ActivityManagerInternal`、`WindowManagerInternal` 就是后一种，它们是普通方法调用，没有跨进程开销，也不对应用开放。

### 4.2 直接创建

早期的服务没有继承 `SystemService`，由 `SystemServer` 直接创建并注册，WMS 仍是这样：

```java
wm = WindowManagerService.main(context, inputManager, !mFirstBoot,
        new PhoneWindowManager(), mActivityManagerService.mActivityTaskManager);
ServiceManager.addService(Context.WINDOW_SERVICE, wm, /* allowIsolated= */ false,
        DUMP_FLAG_PRIORITY_CRITICAL | DUMP_FLAG_PRIORITY_HIGH
                | DUMP_FLAG_PROTO);
```

从参数可以看出依赖关系：WMS 需要输入服务和 ATMS，因此它们必须先启动。

## 5. 启动阶段

服务之间存在循环依赖，只靠先后顺序无法解决。系统定义了一组阶段，每到一个阶段就通知所有已启动的服务：

```java
service.onBootPhase(mCurrentPhase);
```

各阶段定义在 [SystemService.java 的 PHASE_BOOT_COMPLETED](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/SystemService.java) 等常量中：

| 阶段 | 值 | 含义 |
|---|---|---|
| `PHASE_WAIT_FOR_DEFAULT_DISPLAY` | 100 | 默认显示器可用 |
| `PHASE_WAIT_FOR_SENSOR_SERVICE` | 200 | 传感器服务可用 |
| `PHASE_LOCK_SETTINGS_READY` | 480 | 可以读取锁屏设置 |
| `PHASE_SYSTEM_SERVICES_READY` | 500 | 可以调用核心系统服务 |
| `PHASE_DEVICE_SPECIFIC_SERVICES_READY` | 520 | 设备专有服务可用 |
| `PHASE_ACTIVITY_MANAGER_READY` | 550 | 可以发送广播 |
| `PHASE_THIRD_PARTY_APPS_CAN_START` | 600 | 可以启动和绑定第三方应用 |
| `PHASE_BOOT_COMPLETED` | 1000 | 启动完成 |

因此服务的初始化分为两部分：`onStart()` 只做不依赖别人的工作，需要调用其他服务的部分放到对应的 `onBootPhase()`。

![服务初始化与启动阶段的关系](/img/bill/tutorials/boot/phases.svg)
{: .diagram}

## 6. 从服务就绪到桌面出现

`startOtherServices()` 的末尾，`SystemServer` 调用 [ActivityManagerService.systemReady](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/am/ActivityManagerService.java)，并传入一个回调，在其中进入 550 和 600 阶段：

```java
mActivityManagerService.systemReady(() -> {
    Slog.i(TAG, "Making services ready");
    t.traceBegin("StartActivityManagerReadyPhase");
    mSystemServiceManager.startBootPhase(t, SystemService.PHASE_ACTIVITY_MANAGER_READY);
```

AMS 在 `systemReady()` 中启动桌面：

```java
mAtmInternal.startHomeOnAllDisplays(currentUserId, "systemReady");
```

桌面的窗口画好后，WMS 在 [performEnableScreen](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/WindowManagerService.java) 中设置属性，通知开机动画退出：

```java
SystemProperties.set("service.bootanim.exit", "1");
```

最后 [finishBooting](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/am/ActivityManagerService.java) 进入 1000 阶段，并设置启动完成标志：

```java
mSystemServiceManager.startBootPhase(t, SystemService.PHASE_BOOT_COMPLETED);
// ...
SystemProperties.set("sys.boot_completed", "1");
```

自动化脚本常用这个属性判断设备是否启动完成：

```sh
adb wait-for-device shell 'until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 1; done'
```

## 7. Watchdog

`system_server` 中任何一个关键服务卡死，都会影响整个系统。`Watchdog` 线程定期检查重要的 Handler 线程能否处理消息、关键服务的锁能否取得。

默认超时时间定义在 [DEFAULT_TIMEOUT](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/Watchdog.java)：

```java
private static final long DEFAULT_TIMEOUT = DB ? 10 * 1000 : 60 * 1000;
```

超时后，它保存堆栈并结束自己的进程：

```java
Slog.w(TAG, "*** WATCHDOG KILLING SYSTEM PROCESS: " + subject);
// ...
Process.killProcess(Process.myPid());
```

`system_server` 退出后 Zygote 也随之退出，`init` 重新启动 Zygote，所有 App 都会重启。用户看到的是开机动画再次出现，但内核没有重启，`adb shell uptime` 的时间不会清零。

排查这类“软重启”，应搜索 `WATCHDOG KILLING`，并查看 `/data/anr` 中的堆栈，找到阻塞的线程和它等待的锁。

## 8. 观察系统服务

```sh
adb shell service list                      # 所有已注册的服务
adb shell dumpsys --pid activity            # 服务所在进程
adb logcat -b events -d | grep boot_progress
adb logcat -d -s SystemServerTiming         # 各服务的启动耗时
```

## 9. 小结

- `system_server` 在主线程按 Bootstrap、Core、Other、Apex 四批启动服务。
- 服务通过 `publishBinderService()` 对外公开，通过 `publishLocalService()` 对进程内公开。
- `onBootPhase()` 用来处理服务之间的依赖，`onStart()` 中不应调用尚未就绪的服务。
- 桌面启动并绘制后开机动画退出，`sys.boot_completed` 置为 1。
- 关键线程或锁长时间无响应时，Watchdog 结束 `system_server`，触发框架重启。

## 10. 参考

- [Android AMS 简析](/2019/01/24/android-ams/)：2019 年的旧文，当时 Activity 管理尚未拆分到 ATMS。
- [Binder 概述](/android/binder/overview/)
- [应用启动流程概述](/android/app-launch/overview/)
