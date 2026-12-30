---
title: "跟踪一次 Activity 启动"
summary: 沿源码从 startActivity 追到 onResume，标出每一步所在的进程和线程。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 应用启动
---

## 1. 背景

[上一篇](/android/app-launch/overview/)介绍了启动的参与者。本文以点击桌面图标为例，跟踪一次冷启动，从桌面进程的 `startActivity()` 到目标 Activity 的首帧。

涉及的主要源文件：

| 进程 | 文件 |
|---|---|
| 发起方 | `frameworks/base/core/java/android/app/Instrumentation.java` |
| `system_server` | `wm/ActivityStarter.java`、`wm/ActivityTaskSupervisor.java`、`am/ActivityManagerService.java`、`am/ProcessList.java` |
| 目标 App | `frameworks/base/core/java/android/app/`：`ActivityThread.java`、`servertransaction/TransactionExecutor.java` |

`wm/` 和 `am/` 是 `frameworks/base/services/core/java/com/android/server/` 下的目录。

## 2. 整体通路

![冷启动的完整代码通路](/img/bill/tutorials/app-launch/call-path.svg)
{: .diagram}

一次冷启动至少有四次跨进程通信：桌面请求系统、系统请求 Zygote、App 向系统报到、系统通知 App 创建 Activity。

## 3. 桌面进程：发起请求

`startActivity()` 最终进入 [Instrumentation.execStartActivity](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/app/Instrumentation.java)：

```java
int result = ActivityTaskManager.getService().startActivity(whoThread,
        who.getOpPackageName(), who.getAttributionTag(), intent,
        intent.resolveTypeIfNeeded(who.getContentResolver()), token,
        target != null ? target.mEmbeddedID : null, requestCode, 0, null, options);
notifyStartActivityResult(result, options);
checkStartActivityResult(result, intent);
```

这是一次同步 Binder 调用。`result` 只表示系统是否接受请求，此时目标 Activity 还没有创建。找不到 Activity 时抛出的 `ActivityNotFoundException`，就来自 `checkStartActivityResult()`。

## 4. system_server：决定如何启动

ATMS 收到请求后创建 `ActivityStarter`，依次执行：

| 方法 | 工作 |
|---|---|
| `execute()` | 解析 `Intent`，得到目标 Activity |
| `executeRequest()` | 检查权限、后台启动限制，创建 `ActivityRecord` |
| `startActivityUnchecked()` | 准备过渡动画，处理启动失败 |
| `startActivityInner()` | 计算启动模式，选择或创建任务 |

随后 [startActivityInner](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/ActivityStarter.java) 请求恢复栈顶 Activity：

```java
mRootWindowContainer.resumeFocusedTasksTopActivities(
```

恢复新的 Activity 之前要暂停当前的，也就是桌面。系统通过 `IApplicationThread` 发送 `PauseActivityItem`，并设置 500 ms 的超时，见 [PAUSE_TIMEOUT](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/ActivityRecord.java)：

```java
private static final int PAUSE_TIMEOUT = 500;
```

因此上一个页面的 `onPause()` 执行过久会拖慢下一个页面，超时后系统不再等待。

接着进入 [startSpecificActivity](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/ActivityTaskSupervisor.java)。冷启动时目标进程不存在，走 `startProcessAsync()`。

## 5. 创建进程

AMS 一侧由 [ProcessList.startProcessLocked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/am/ProcessList.java) 准备 UID、权限组、SELinux 信息，并指定入口类：

```java
final String entryPoint = "android.app.ActivityThread";

return startProcessLocked(hostingRecord, entryPoint, app, uid, gids,
        runtimeFlags, zygotePolicyFlags, mountExternal, seInfo, requiredAbi,
        instructionSet, invokeWith, startUptime, startElapsedTime);
```

参数通过 Socket 发给 Zygote，过程见[从 init 到 Zygote](/android/boot/init-to-zygote/)。系统得到 PID 后不会原地等待，而是等新进程主动报到。规定时间内没有报到，进程会被清理，超时值为 [PROC_START_TIMEOUT](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/am/ActivityManagerService.java)：

```java
static final int PROC_START_TIMEOUT = 10 * 1000 * Build.HW_TIMEOUT_MULTIPLIER;
```

## 6. App 进程：报到

新进程的入口是 `ActivityThread.main()`。它建立主线程 `Looper`，再调用 [attach](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/app/ActivityThread.java)：

```java
final IActivityManager mgr = ActivityManager.getService();
try {
    mgr.attachApplication(mAppThread, startSeq);
} catch (RemoteException ex) {
    throw ex.rethrowFromSystemServer();
}
```

`mAppThread` 是 `ApplicationThread` 对象。从这一刻起，系统拥有了可以反向调用 App 的 Binder 引用。

AMS 在 [attachApplicationLocked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/am/ActivityManagerService.java) 中先通过 `thread.bindApplication()` 下发应用信息。启动等待这个进程的 Activity 由 ATMS 完成，时机取决于一个特性开关：

```java
if (com.android.server.am.Flags.expediteActivityLaunchOnColdStart()) {
    if (normalMode) {
        mAtmInternal.attachApplication(app.getWindowProcessController());
    }
}
```

| 开关 | 何时启动 Activity |
|---|---|
| 打开 | 紧接着 `bindApplication()` 下发，App 主线程依次处理两条消息 |
| 关闭 | 默认等 App 执行完 `Application.onCreate()`，回调 `finishAttachApplication()` 之后 |

两种情况下，App 都是先绑定应用，再创建 Activity。区别在于，关闭时要等 App 的回调到达系统，才会下发 Activity。

## 7. App 进程：绑定应用

主线程处理第一条消息，执行 [handleBindApplication](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/app/ActivityThread.java)：

```java
app = data.info.makeApplicationInner(data.restrictedBackupMode, null);
// ...
        installContentProviders(app, data.providers);
// ...
    mInstrumentation.callApplicationOnCreate(app);
```

顺序值得注意：

1. 创建 `Application` 对象，期间回调 `attachBaseContext()`。
2. 安装本进程的全部 ContentProvider，调用它们的 `onCreate()`。
3. 调用 `Application.onCreate()`。

很多第三方库用 ContentProvider 自动初始化，它们在 `Application.onCreate()` 之前就执行了。分析启动耗时时不能只看 `Application`。

## 8. App 进程：创建 Activity

### 8.1 系统下发事务

[realStartActivityLocked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/ActivityTaskSupervisor.java) 把创建和目标状态合成一次事务：

```java
if (andResume) {
    lifecycleItem = new ResumeActivityItem(r.token, isTransitionForward,
            r.shouldSendCompatFakeFocus());
// ...
final boolean isSuccessful = mService.getLifecycleManager().scheduleTransactionItems(
        proc.getThread(),
        // Immediately dispatch the transaction, so that if it fails, the server can
        // restart the process and retry now.
        true /* shouldDispatchImmediately */,
        launchActivityItem, lifecycleItem);
```

### 8.2 执行生命周期

系统只说明“创建它，并到达 RESUMED”，中间状态由 App 侧的 [TransactionExecutor](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/app/servertransaction/TransactionExecutor.java) 补齐：

```java
// Cycle to the state right before the final requested state.
cycleToPath(r, lifecycleItem.getTargetState(), true /* excludeLastState */, transaction);

// Execute the final transition with proper parameters.
lifecycleItem.execute(mTransactionHandler, mPendingActions);
```

![TransactionExecutor 执行的生命周期路径](/img/bill/tutorials/app-launch/lifecycle-path.svg)
{: .diagram}

### 8.3 performLaunchActivity

`LaunchActivityItem` 执行 `handleLaunchActivity()`，核心在 [performLaunchActivity](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/app/ActivityThread.java)，它依次完成：

1. 创建 Activity 的 `Context`。
2. `mInstrumentation.newActivity()` 用反射创建对象。
3. `activity.attach()` 关联 `Context`、token，并创建 `PhoneWindow`。
4. `callActivityOnCreate()` 回调 `onCreate()`。

`setContentView()` 在第 4 步加载布局。此时只创建了 View 对象，还没有窗口，也没有尺寸，所以在 `onCreate()` 中 `getWidth()` 返回 0。

## 9. 首帧

`onResume()` 返回后，[handleResumeActivity](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/app/ActivityThread.java) 才把界面加入窗口管理：

```java
if (!performResumeActivity(r, finalStateRequest, reason)) {
// ...
        wm.addView(decor, l);
// ...
Looper.myQueue().addIdleHandler(new Idler());
```

`addView()` 创建 `ViewRootImpl`，请求第一次遍历。等到 VSYNC 信号到来，才执行测量、布局和绘制，所以 `onResume()` 被调用时，用户还看不到界面。后续过程见 [WMS 与 View 的绘制](/android/window/wms-and-views/)。

最后一行的 `Idler` 在主线程空闲时通知系统启动完成，系统借此机会处理上一个 Activity 的 `onStop()`。首个页面让主线程持续繁忙，会推迟桌面的停止。

## 10. 小结

| 步骤 | 进程 | 线程 | 关键函数 |
|---|---|---|---|
| 发起 | 桌面 | 主线程 | `Instrumentation.execStartActivity` |
| 决策 | `system_server` | Binder 线程 | `ActivityStarter.startActivityInner` |
| 请求进程 | `system_server` | 消息线程 | `ProcessList.startProcessLocked` |
| 创建进程 | Zygote | 主线程 | `ZygoteConnection.processCommand` → `fork()` |
| 报到 | App | 主线程 | `ActivityThread.attach` |
| 绑定 | App | 主线程 | `handleBindApplication` |
| 创建 Activity | App | 主线程 | `performLaunchActivity` |
| 显示 | App | 主线程、RenderThread | `handleResumeActivity` → 首次遍历 |

## 11. 参考

- [测量并观察启动过程](/android/app-launch/hands-on/)
- [Handler 与消息循环](/android/handler/message-loop/)
- [Activity 生命周期](/2019/01/30/android-activity-lifecycle/)：2019 年的旧文。
