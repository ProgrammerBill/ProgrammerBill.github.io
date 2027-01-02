---
title: "Binder 常见异常分析"
summary: 从源码分析数据过大、对端死亡、线程池耗尽和 oneway 堆积的成因与排查顺序。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - Binder
---

## 1. 背景

Binder 调用失败时，应用看到的通常只有一个异常名，或者一次没有报错的卡顿。本文从源码出发，分析四类常见问题的成因，并给出排查顺序。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 错误码到异常的转换 | `frameworks/base/core/jni/android_util_Binder.cpp` |
| 线程池与命令处理 | `frameworks/native/libs/binder/IPCThreadState.cpp` |
| 缓冲区分配 | `drivers/android/binder_alloc.c` |

本文结论来自阅读源码，没有附故障设备的日志。

## 2. 错误的来源

![Binder 错误从驱动到 Java 异常的转换](/img/bill/tutorials/binder/error-path.svg)
{: .diagram}

同步调用失败时，驱动主要返回三种命令，`IPCThreadState` 把它们换成错误码，JNI 再换成 Java 异常：

| 驱动返回 | 错误码 | Java 异常 | 含义 |
|---|---|---|---|
| `BR_DEAD_REPLY` | `DEAD_OBJECT` | `DeadObjectException` | 目标进程或对象已不存在 |
| `BR_FAILED_REPLY` | `FAILED_TRANSACTION` | 见第 3 节 | 事务没有送达，原因不明 |
| `BR_FROZEN_REPLY` | `FAILED_TRANSACTION` | 见第 3 节 | 目标进程已被冻结，日志有 `Transaction failed because process frozen` |

服务端业务代码抛出的异常不走这条路径，它们写在回复的 `Parcel` 中，由 `readException()` 读出。所以 `SecurityException` 说明通信成功、但服务拒绝了请求；`DeadObjectException` 说明通信本身失败。

## 3. TransactionTooLargeException

### 3.1 异常名只是推测

`FAILED_TRANSACTION` 有多种原因，对端处于冻结状态也是其中之一，而错误码不区分是哪一种。[signalExceptionForError](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/android_util_Binder.cpp) 按数据大小猜测：

```cpp
if (canThrowRemoteException && parcelSize > 200*1024) {
    // bona fide large payload
    exceptionToThrow = "android/os/TransactionTooLargeException";
    msg = base::StringPrintf("data parcel size %d bytes", parcelSize);
} else {
    // ...
    exceptionToThrow = (canThrowRemoteException)
            ? "android/os/DeadObjectException"
            : "java/lang/RuntimeException";
    msg = "Transaction failed on small parcel; remote process probably died, but "
          "this could also be caused by running out of binder buffer space";
```

因此有两种容易误判的情况：

- 数据超过 200 KB 但远小于 1 MB，也会得到 `TransactionTooLargeException`。此时往往是接收区已被其他事务占用。
- 数据很小却得到 `DeadObjectException`，消息为 `Transaction failed on small parcel`。对端可能活着，只是接收区满了。

### 3.2 空间被谁占用

接收区约 1 MB，由整个进程共用。一次事务的缓冲区从分配开始占用，直到服务端处理完并归还。同步调用的回复占用**客户端**的接收区，所以查询大量数据时，失败的可能是客户端自己。

常见来源：

| 场景 | 原因 |
|---|---|
| Activity 跳转 | `Intent` 中放了 `Bitmap` 或长列表 |
| 退到后台 | `onSaveInstanceState()` 保存的数据过大 |
| 查询 PMS | 一次返回全部应用的完整信息 |
| 自定义 AIDL | 返回整个 `List` 或 `byte[]` |

### 3.3 处理

系统没有承诺可用空间，源码中的建议值 `IBinder.getSuggestedMaxIpcSizeBytes()` 返回 64 KB。更大的数据应改用以下方式：

- 列表分页传递，框架内部使用 `ParceledListSlice`。
- 大块数据用 `SharedMemory` 或文件描述符，Binder 只传描述符。
- 页面间只传 ID，由目标页面自己加载。

## 4. DeadObjectException

### 4.1 成因

服务端进程死亡时，内核关闭它的 Binder 文件描述符，驱动随即清理该进程的 `binder_node`，并向注册了死亡通知的客户端发送 `BR_DEAD_BINDER`。此后对旧 `handle` 的调用返回 `BR_DEAD_REPLY`。

![服务端死亡后客户端收到的两种信号](/img/bill/tutorials/binder/death.svg)
{: .diagram}

客户端得知死亡有两条途径，先后顺序不固定：

1. 调用时得到 `DeadObjectException`。
2. `linkToDeath()` 注册的 `binderDied()` 被回调，运行在 Binder 线程。

### 4.2 处理

- 引用不会自动恢复。使用 `bindService()` 时等待新的 `onServiceConnected()`，系统服务则重新 `getService()`。
- `binderDied()` 不在主线程，更新界面或共享状态需要切换线程或加锁。
- 调用失败时不能确定服务端是否已经执行。死亡可能发生在执行之后、回复之前，有副作用的操作应设计成可以安全重试。

### 4.3 排查

`DeadObjectException` 是结果，原因在服务端进程。先确认它为什么死亡：

```sh
adb logcat -b events -d | grep -E "am_proc_died|am_kill"
adb logcat -b crash -d
adb shell dumpsys activity exit-info <包名>
```

`exit-info` 记录了退出原因，可以区分崩溃、ANR、内存不足和用户停止。

## 5. 线程池耗尽

### 5.1 现象

这类问题没有异常。客户端调用迟迟不返回，如果发生在主线程，最终表现为 ANR，而 ANR 堆栈停在 `BinderProxy.transactNative`。

App 进程默认最多 16 个 Binder 线程，`system_server` 设为 31 个，见 [sMaxBinderThreads](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/java/com/android/server/SystemServer.java)。所有线程都在处理请求时，新请求停留在驱动的 `proc->todo` 队列中。

线程不会无故占满，通常是都在等同一个资源：一把锁、一次磁盘读写，或另一个进程的回复。

### 5.2 日志

libbinder 会记录线程池持续占满的时间，见 [IPCThreadState::getAndExecuteCommand](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)：

```cpp
if (starvationTime > 100ms) {
    ALOGE("binder thread pool (%zu threads) starved for %" PRId64 " ms", maxThreads,
          to_ms(starvationTime));
}
```

这条日志由**服务端**进程打印，并且要等到有线程空闲后才输出。线程池一直没有恢复时看不到它。

### 5.3 排查顺序

1. 从客户端堆栈确认正在调用哪个服务。
2. 查看服务端的线程使用情况：`dumpsys --thread <服务名>`。
3. 抓取服务端所有线程的堆栈，统计 Binder 线程停在哪一行。
4. 多数线程等待同一把锁时，找到持有锁的线程，看它在做什么。

客户端也应自我保护：不在主线程调用耗时不确定的服务，不在持锁时发起同步调用。两个进程互相持锁调用，会形成跨进程死锁，任何一侧单独看都没有问题。

## 6. oneway 堆积

### 6.1 oneway 不是没有代价

oneway 调用立即返回，但数据仍要拷贝到服务端的接收区，直到处理完才释放。同一个对象上的 oneway 事务还要排队。发送速度超过处理速度时，占用会持续增长。

oneway 最多使用接收区的一半。配额用完后，新的 oneway 调用失败；同步调用还有剩余空间，所以会出现“部分功能正常、部分通知丢失”的现象。

### 6.2 驱动的检测

剩余异步空间低于接收区总大小的十分之一时，驱动开始检查谁占用最多，见 [debug_low_async_space_locked](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c)：

```c
if (alloc->free_async_space >= alloc->buffer_size / 10) {
    alloc->oneway_spam_detected = false;
    return false;
}
```

发现可疑的发送者后，驱动返回 `BR_ONEWAY_SPAM_SUSPECT`，由**发送方**进程打印日志和调用栈，见 [IPCThreadState::waitForResponse](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)：

```cpp
case BR_ONEWAY_SPAM_SUSPECT:
    ALOGE("Process seems to be sending too many oneway calls.");
    CallStack::logStack("oneway spamming", CallStack::getCurrent().get(),
            ANDROID_LOG_ERROR);
```

搜索 `oneway spamming` 就能得到发送位置。

### 6.3 处理

- 高频回调合并后再发送，例如进度更新限制为每 100 ms 一次。
- 服务端收到 oneway 后尽快返回，耗时工作转交自己的线程。
- 需要流量控制时，改用同步调用，或让接收方主动确认。

## 7. 其他常见问题

| 现象 | 原因 |
|---|---|
| `Unknown transaction code` | 两侧 AIDL 不一致，或服务端版本较旧 |
| `Not allowed to write file descriptors here` | 在不允许的场景传递文件描述符 |
| `getCallingUid()` 返回自己的 UID | 已切换到其他线程，或同进程调用 |
| 服务端抛异常，客户端没有收到 | oneway 调用，或异常类型不能跨进程传递 |

## 8. 速查

| 现象 | 先查 |
|---|---|
| `TransactionTooLargeException` | 本次数据大小，再查接收方是否有积压 |
| `DeadObjectException` | 服务端的退出原因 |
| 调用不返回、主线程 ANR | 服务端 Binder 线程的堆栈 |
| oneway 通知丢失 | 发送方日志中的 `oneway spamming` |

root 或 userdebug 设备上，还可以查看驱动自己的记录：

```sh
adb shell cat /dev/binderfs/binder_logs/failed_transaction_log
adb shell cat /dev/binderfs/binder_logs/state
```

## 9. 小结

- `FAILED_TRANSACTION` 的原因驱动没有说明，Java 层按 200 KB 的界限猜测异常类型。
- 接收区整个进程共用，失败的事务不一定是占用空间最多的那个。
- `DeadObjectException` 要到服务端找原因，线程池耗尽要看服务端堆栈。
- oneway 同样占用对端内存，并且只有一半配额。

## 10. 参考

- [Binder 驱动深入](/android/binder/driver-internals/)
- [Binder 实验：用日志和 Perfetto 观察调用](/android/binder/hands-on/)
- [TransactionTooLargeException](https://developer.android.com/reference/android/os/TransactionTooLargeException)
- [常用调试方法](/2025/04/08/常用调试方法/)
