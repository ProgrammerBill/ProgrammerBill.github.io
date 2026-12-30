---
title: "Handler 与消息循环"
summary: 分析 Looper、MessageQueue 和 epoll 的配合，以及同步屏障、空闲回调和 Android 16 的无锁队列。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - Handler
---

## 1. 背景

Android 应用的主线程从启动到退出一直运行在一个循环里：取一条消息，处理，再取下一条。触摸、绘制、生命周期回调和 `Handler.post()` 都以消息的形式进入这个循环。

本文分析消息的发送、等待、唤醒和分发，以及同步屏障和空闲回调。

涉及的主要源文件：

| 层次 | 文件 |
|---|---|
| Java | `frameworks/base/core/java/android/os/`：`Handler.java`、`Looper.java`、`Message.java`、`LegacyMessageQueue/MessageQueue.java` |
| JNI | `frameworks/base/core/jni/android_os_MessageQueue.cpp` |
| Native | `system/core/libutils/Looper.cpp` |

## 2. 整体结构

![Handler、MessageQueue、Looper 与 Native Looper 的关系](/img/bill/tutorials/handler/structure.svg)
{: .diagram}

| 对象 | 数量 | 作用 |
|---|---|---|
| `Looper` | 每个线程最多一个 | 循环取消息并分发 |
| `MessageQueue` | 每个 `Looper` 一个 | 按执行时间保存消息，没有消息时让线程睡眠 |
| `Handler` | 任意多个 | 发送消息，并处理发给自己的消息 |
| `Message` | 每次发送一个 | 携带数据、执行时间和目标 `Handler` |

`Looper` 保存在 `ThreadLocal` 中，[Looper.prepare](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/Looper.java) 保证每个线程只创建一次：

```java
private static void prepare(boolean quitAllowed) {
    if (sThreadLocal.get() != null) {
        throw new RuntimeException("Only one Looper may be created per thread");
    }
    sThreadLocal.set(new Looper(quitAllowed));
}
```

主线程的循环由 [ActivityThread.main](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/app/ActivityThread.java) 建立：

```java
Looper.prepareMainLooper();
// ...
thread.attach(false, startSeq);
// ...
Looper.loop();
```

`Looper.loop()` 正常情况下不会返回，返回就意味着主线程结束。

## 3. 发送消息

`post()`、`sendMessage()`、`sendMessageDelayed()` 最后都进入 [Handler.enqueueMessage](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/Handler.java)：

```java
msg.target = this;
msg.workSourceUid = ThreadLocalWorkSource.getUid();

if (mAsynchronous) {
    msg.setAsynchronous(true);
}
return queue.enqueueMessage(msg, uptimeMillis);
```

`target` 记录由谁处理。延迟时间在此之前已换算成绝对时间：`SystemClock.uptimeMillis() + delayMillis`。这个时钟在设备休眠时停止，所以延迟消息不能用来做跨休眠的定时，那类需求应使用 `AlarmManager`。

队列按执行时间排序。下面是 [MessageQueue.enqueueMessage](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/LegacyMessageQueue/MessageQueue.java) 传统实现的关键部分：

```java
if (p == null || when == 0 || when < p.when) {
    // New head, wake up the event queue if blocked.
    msg.next = p;
    mMessages = msg;
    needWake = mBlocked;
// ...
} else {
    // ...
    needWake = mBlocked && p.target == null && msg.isAsynchronous();
```

线程正在睡眠时，有两种情况需要唤醒：

- 新消息排到队首。
- 队首是同步屏障，而新消息是最早的一条异步消息，屏障的作用见第 6 节。

其他消息不会改变最早的唤醒时间，不必打扰目标线程。

## 4. 等待与唤醒

### 4.1 取消息

目标线程在 [MessageQueue.next](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/LegacyMessageQueue/MessageQueue.java) 中取消息，简化后如下：

```java
for (;;) {
    // ...
    nativePollOnce(ptr, nextPollTimeoutMillis);
    synchronized (this) {
        final long now = SystemClock.uptimeMillis();
        // ...
        if (msg != null) {
            if (now < msg.when) {
                nextPollTimeoutMillis = (int) Math.min(msg.when - now, Integer.MAX_VALUE);
            } else {
                // ...
                return msg;
            }
        } else {
            nextPollTimeoutMillis = -1;
        }
```

| `nextPollTimeoutMillis` | 含义 |
|---|---|
| `0` | 立即返回，不睡眠 |
| 大于 0 | 最多睡眠这么久，到下一条消息的执行时间 |
| `-1` | 一直睡眠，直到被唤醒 |

### 4.2 epoll 与 eventfd

`nativePollOnce()` 最后调用 [Looper::pollInner](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/core/libutils/Looper.cpp)：

```cpp
eventCount = epoll_wait(mEpollFd.get(), eventItems, EPOLL_MAX_EVENTS, timeoutMillis);
```

线程在 `epoll_wait()` 中睡眠，不占用 CPU。所以主线程虽然运行在无限循环里，空闲时并没有消耗。

其他线程通过 [Looper::wake](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/core/libutils/Looper.cpp) 唤醒它，方法是向一个 `eventfd` 写入数值：

```cpp
uint64_t inc = 1;
ssize_t nWrite = TEMP_FAILURE_RETRY(write(mWakeEventFd.get(), &inc, sizeof(uint64_t)));
```

![跨线程发送消息的完整通路](/img/bill/tutorials/handler/send-path.svg)
{: .diagram}

使用 epoll 还有一个好处：可以同时监听其他文件描述符。触摸事件的 socket 和 VSYNC 信号的通道都注册在主线程的同一个 epoll 上，一个线程就能等待多种来源。

## 5. 分发消息

[Looper.loopOnce](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/Looper.java) 每次处理一条：

```java
Message msg = me.mQueue.next(); // might block
if (msg == null) {
    // No message indicates that the message queue is quitting.
    return false;
}
```

随后交给目标 `Handler`，[Handler.dispatchMessage](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/Handler.java) 按三级顺序查找处理者：

```java
if (msg.callback != null) {
    handleCallback(msg);
} else {
    if (mCallback != null) {
        if (mCallback.handleMessage(msg)) {
            return;
        }
    }
    handleMessage(msg);
}
```

`post(Runnable)` 的 `Runnable` 就保存在 `msg.callback` 中，优先级最高。

一条消息处理完之前，后面的消息都要等待。主线程上某条消息执行 200 ms，期间到来的触摸和绘制就会延后 200 ms。这就是主线程耗时操作导致卡顿的原因。

消息处理后回收到对象池，上限 50 个，`Message.obtain()` 优先从池中取。回收后的消息可能立刻被复用，处理完不应再保留它的引用。

## 6. 同步屏障

绘制需要比普通消息更早执行。[ViewRootImpl.scheduleTraversals](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/ViewRootImpl.java) 在请求绘制时插入一个屏障：

```java
mTraversalBarrier = mQueue.postSyncBarrier();
mChoreographer.postCallback(
        Choreographer.CALLBACK_TRAVERSAL, mTraversalRunnable, null);
```

屏障是一条 `target` 为空的消息。`next()` 遇到它时，会跳过后面的同步消息，只找异步消息：

```java
if (msg != null && msg.target == null) {
    // Stalled by a barrier.  Find the next asynchronous message in the queue.
    do {
        prevMsg = msg;
        msg = msg.next;
    } while (msg != null && !msg.isAsynchronous());
}
```

![同步屏障前后的消息选择](/img/bill/tutorials/handler/barrier.svg)
{: .diagram}

`Choreographer` 的帧回调使用异步消息，因此 VSYNC 到来时能越过排队中的普通消息。执行遍历前屏障会被移除，同步消息恢复处理。

`postSyncBarrier()` 是隐藏 API。如果屏障没有被移除，主线程的普通消息会一直得不到处理，表现为界面无响应，而 CPU 是空闲的。

## 7. 空闲回调

没有到期的消息时，`next()` 在睡眠前执行 `IdleHandler`：

```java
if (pendingIdleHandlerCount < 0
        && (mMessages == null || now < mMessages.when)) {
    pendingIdleHandlerCount = mIdleHandlers.size();
}
```

`queueIdle()` 返回 `false` 表示只执行一次。它适合做可以推迟的初始化，但没有执行时间的保证：主线程持续繁忙时，可能很久都不会触发。回调本身也运行在主线程，耗时同样会造成卡顿。

## 8. Android 16 的并发队列

上面引用的是 `LegacyMessageQueue`。传统实现用一把锁保护整个链表，多个线程同时向主线程发消息时会竞争这把锁；如果持锁的低优先级线程被抢占，主线程就得等它。

在本文使用的标签中，`MessageQueue` 有多套实现，构建时选择一套，见 `frameworks/base/core/java/Android.bp` 的 `messagequeue-gen`。未另外配置时采用 `CombinedMessageQueue`，它同时包含传统和并发两种实现，进程启动时由 [computeUseConcurrent](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/CombinedMessageQueue/MessageQueue.java) 决定使用哪种：

```java
if (Flags.useConcurrentMessageQueueInApps()) {
// ...
if (UserHandle.isCore(Process.myUid())) {
```

归纳起来：

- 特性开关打开时，应用也使用并发实现。
- 开关关闭时，只有系统核心 UID 的进程使用，普通应用仍走传统实现。
- 源码注释说明了限制应用的原因：测试代码常用反射访问 `mMessages` 等私有字段。

并发实现中，发送线程先把消息放进一个无锁的栈，由 Looper 线程搬到按时间排序的 `ConcurrentSkipListSet`，发送方不再与它争用同一把锁。对外的行为保持一致，本文描述的等待、唤醒、屏障规则都仍然适用。

## 9. 常见问题

| 现象 | 原因 |
|---|---|
| 子线程 `new Handler()` 抛异常 | 该线程没有调用 `Looper.prepare()` |
| `HandlerThread` 用完后线程仍存在 | 没有调用 `quitSafely()` |
| Activity 泄漏 | 非静态内部类 `Handler` 持有 Activity，而延迟消息持有 `Handler` |
| 退出页面后回调仍执行 | 没有调用 `removeCallbacksAndMessages(null)` |

排查消息耗时，可以用 `Looper.setMessageLogging()` 打印每条消息的开始和结束，或者在 Perfetto 中查看主线程的切片。

## 10. 小结

- 消息按执行时间排序，由 `Looper` 在目标线程上依次取出并分发。
- 空闲时线程睡在 `epoll_wait()`，新消息排到队首时通过 `eventfd` 唤醒。
- 同步屏障挡住普通消息，让绘制相关的异步消息先执行。
- 按本文标签的默认配置，Android 16 的系统核心进程改用并发队列，应用是否使用由开关决定。

## 11. 参考

- [Handler 示例](/2019/05/10/android-Handler-demo/)：2019 年的旧文，介绍基本用法。
- [Looper 文档](https://developer.android.com/reference/android/os/Looper)
- [Input 系统概述](/android/input/overview/)、[一帧画面的渲染与合成流程](/android/surfaceflinger/trace-a-frame/)
