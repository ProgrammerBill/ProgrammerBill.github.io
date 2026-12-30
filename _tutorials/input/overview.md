---
title: "Input 系统概述"
summary: 从 /dev/input 到窗口：EventHub、InputReader、InputDispatcher 和 InputChannel 的分工。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - Input
---

## 1. 背景

手指触摸屏幕时，触控芯片产生中断，驱动把坐标写入 `/dev/input/eventX`。从这个设备节点到 App 的 `onTouchEvent()`，中间要解决三个问题：把原始数据转换成手势，找到应该接收的窗口，跨进程送达。

本文介绍 Input 系统的整体结构，[下一篇](/android/input/trace-a-touch/)沿源码跟踪一次触摸。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 读取与分发 | `frameworks/native/services/inputflinger/`：`reader/EventHub.cpp`、`reader/InputReader.cpp`、`dispatcher/InputDispatcher.cpp`、`InputManager.cpp` |
| 跨进程传输 | `frameworks/native/libs/input/InputTransport.cpp` |
| Java 服务 | `frameworks/base/services/core/java/com/android/server/input/InputManagerService.java` |

## 2. 整体框架

![Input 系统框架图](/img/bill/tutorials/input/framework.svg)
{: .diagram}

`InputReader` 和 `InputDispatcher` 以库的形式运行在 `system_server` 进程中，各有一个独立线程。它们用 C++ 实现，不经过 Java 主线程，因此 `system_server` 的 Java 部分繁忙或 GC 时，事件仍能及时读取。

## 3. EventHub：读取设备

`EventHub` 用 inotify 监听设备节点的增减，用 epoll 等待所有设备的数据，见 [EventHub::getEvents](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/inputflinger/reader/EventHub.cpp)：

```cpp
int pollResult = epoll_wait(mEpollFd, mPendingEventItems, EPOLL_MAX_EVENTS, timeoutMillis);
```

插入 USB 鼠标时，`/dev/input` 下出现新节点，inotify 通知后 `EventHub` 打开它，并根据支持的事件类型判断设备种类，例如触摸屏、键盘、鼠标。

内核给出的是一组 `input_event`，每个只包含类型、编号和数值。一次触摸由多个事件组成，以 `SYN_REPORT` 结束：

| 事件 | 含义 |
|---|---|
| `ABS_MT_SLOT` | 接下来的数据属于哪根手指 |
| `ABS_MT_TRACKING_ID` | 手指编号，-1 表示抬起 |
| `ABS_MT_POSITION_X` / `Y` | 坐标 |
| `SYN_REPORT` | 一帧数据结束 |

## 4. InputReader：转换为 Android 事件

[InputReader::loopOnce](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/inputflinger/reader/InputReader.cpp) 不断取出原始事件并处理：

```cpp
std::vector<RawEvent> events = mEventHub->getEvents(timeoutMillis);
// ...
if (!events.empty()) {
    mPendingArgs += processEventsLocked(events.data(), events.size());
}
```

具体转换由各设备的 `InputMapper` 完成：

| Mapper | 设备 |
|---|---|
| `MultiTouchInputMapper` | 多点触摸屏 |
| `KeyboardInputMapper` | 键盘、音量键、电源键 |
| `CursorInputMapper` | 鼠标 |
| `TouchpadInputMapper` | 触控板 |

触摸屏的 Mapper 累积数据，遇到 `SYN_REPORT` 才计算结果：把触控芯片坐标换算为显示坐标，与上一次比较，得出 `DOWN`、`MOVE` 或 `UP`。

## 5. 中间处理

事件从 `InputReader` 到 `InputDispatcher` 要经过一串处理者，顺序写在 [InputManager](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/inputflinger/InputManager.cpp) 的注释中：

```text
InputReader
  -> UnwantedInteractionBlocker
  -> InputFilter
  -> PointerChoreographer
  -> InputProcessor
  -> InputDeviceMetricsCollector
  -> InputDispatcher
```

| 环节 | 作用 |
|---|---|
| `UnwantedInteractionBlocker` | 过滤手掌误触 |
| `InputFilter` | 无障碍功能过滤和改写按键 |
| `PointerChoreographer` | 管理鼠标指针图标 |
| `InputProcessor` | 对触摸进行分类，例如识别用力按压 |
| `InputDeviceMetricsCollector` | 统计 |

它们实现同一个接口，每个环节处理后交给下一个。

## 6. InputDispatcher：找到窗口并发送

### 6.1 窗口信息的来源

分发前需要知道每个窗口的位置、层级和是否可触摸。窗口信息由 WMS 写入各自的图层，由 SurfaceFlinger 汇总后通知 `InputDispatcher`：

![窗口信息从 WMS 到 InputDispatcher 的流向](/img/bill/tutorials/input/window-info.svg)
{: .diagram}

这样输入使用的窗口位置与屏幕上显示的一致。窗口移动动画进行时，触摸仍能命中用户看到的位置。

接收入口为 [onWindowInfosChanged](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/inputflinger/dispatcher/InputDispatcher.cpp)。

### 6.2 两种查找方式

| 事件 | 目标 |
|---|---|
| 触摸 | 按坐标从上到下查找可触摸的窗口，`DOWN` 时确定，后续事件沿用 |
| 按键 | 当前拥有焦点的窗口 |

### 6.3 系统优先处理

按键在入队前和分发前会分别询问系统策略，电源键、音量键、组合键等可以在这里被拦截。相关实现在 Java 的 `PhoneWindowManager`，方法为 `interceptKeyBeforeQueueing()` 和 `interceptKeyBeforeDispatching()`。

触摸手势不走这条路径，而是由监视窗口观察，见[下一篇](/android/input/trace-a-touch/)。

## 7. InputChannel：跨进程传输

每个窗口有一对连接，由 [InputChannel::openInputChannelPair](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/input/InputTransport.cpp) 创建：

```cpp
if (socketpair(AF_UNIX, SOCK_SEQPACKET, 0, sockets)) {
```

一端留在 `InputDispatcher`，另一端在添加窗口时通过 Binder 传给 App，注册到主线程的 epoll。

事件使用 Socket 而不是 Binder，原因可以从需求看出：

- 事件是单向的高频小数据，发送后不能等待。
- App 需要在主线程接收，用文件描述符可以直接加入主线程的 `Looper`，不经过 Binder 线程。
- `SOCK_SEQPACKET` 保留消息边界，并保证顺序。

App 处理完后，通过同一条连接回复“已处理”。`InputDispatcher` 依靠这个回复判断窗口是否响应。

## 8. ANR 的产生

事件发出后进入连接的 `waitQueue`。默认超时时间定义在 `IInputConstants.aidl` 中，为 5000 ms，并可能按编译配置放大。超过时间没有收到回复，`InputDispatcher` 报告 ANR：

![输入 ANR 的判断过程](/img/bill/tutorials/input/anr.svg)
{: .diagram}

两种情况都会触发：

| 类型 | 日志中的描述 |
|---|---|
| 窗口没有及时处理事件 | `Input dispatching timed out`，附带等待的窗口 |
| 有按键要分发，但没有焦点窗口 | `Application does not have a focused window` |

由此可以得出两点：

1. 主线程阻塞但没有新的输入时，不会触发输入 ANR。
2. 报告 ANR 时抓到的堆栈是超时那一刻的状态，造成阻塞的操作可能已经结束。

## 9. 观察

```sh
adb shell getevent -lt                # 原始事件，验证驱动
adb shell getevent -lp                # 设备支持的事件类型
adb shell dumpsys input               # 设备、窗口、队列状态
adb shell input tap 500 800           # 注入触摸，绕过驱动
```

排查“触摸没有反应”时，可以按层缩小范围：`getevent` 没有输出是驱动或硬件问题；有输出但 `dumpsys input` 中没有对应窗口，是分发问题；窗口正确，则查看 App 内部。

## 10. 小结

- `EventHub` 读取设备，`InputReader` 转换事件，`InputDispatcher` 选择窗口并发送。
- 两者运行在 `system_server` 的独立 Native 线程中。
- 窗口信息经 SurfaceFlinger 汇总，与实际显示保持一致。
- 事件通过 `InputChannel` 的 Socket 传给 App，超时未回复会触发 ANR。

## 11. 参考

- [输入系统](https://source.android.com/docs/core/interaction/input)
- [ANR 的诊断](https://developer.android.com/topic/performance/anrs/diagnose-and-fix-anrs)
- [Handler 与消息循环](/android/handler/message-loop/)
