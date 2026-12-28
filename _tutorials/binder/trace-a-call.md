---
title: 跟踪一次 AIDL 调用
summary: 从客户端的一行 add(2, 3) 出发，穿过内核，走到服务端，再带着 5 回来。
date: 2026-12-28
aosp: android-16.0.0_r4
published: false
---

上一篇建立了整体印象，这一篇只做一件事：盯住一次调用，看它依次经过哪些代码。

我们的例子是一个加法。Service 用 `android:process=":remote"` 放在独立进程，接口用 AIDL 描述：

```java
interface IDemoService {
    int add(int a, int b);
    // ...
}
```

客户端执行 `service.add(2, 3)`，得到 `5`。中间发生了什么？

## 读完你能回答

1. 调用 `add()` 之后，客户端的线程在等什么？
2. 服务端的 `add()` 在哪个线程上执行？
3. 返回值 `5` 是怎么回来的？

## 前置知识

- 读过[为什么需要 Binder](/android/binder/overview/)，知道客户端、服务端和 Binder 驱动各做什么。
- 会出现少量 C++ 和内核代码。看不懂语法没关系，每段都会说明它在做什么。

本篇从“客户端已经拿到服务的引用”讲起。至于 `bindService()` 怎样拿到这个引用，留到“应用启动”阶段。

## 先看全程

<pre class="mermaid">
sequenceDiagram
  participant C as 客户端线程
  participant D as Binder 驱动
  participant S as 服务端 Binder 线程
  S->>D: 等待新的请求
  C->>D: BC_TRANSACTION：add(2, 3)
  Note over C: 线程睡眠，等待答复
  D->>S: BR_TRANSACTION，并唤醒线程
  Note over S: 执行 add()，得到 5
  S->>D: BC_REPLY：5
  D->>C: BR_REPLY，并唤醒线程
  Note over C: 读出 5，add() 返回
</pre>

先记住一条命名规则，后面会轻松很多：

- **BC_** 开头的是**发给驱动**的命令（Binder Command）。
- **BR_** 开头的是**驱动返回**的命令（Binder Return）。

## 第 1 站：Proxy 打包参数

**客户端进程，Java 层**

编译时，AIDL 工具会生成两个类：客户端用的 `Stub.Proxy`，和服务端用的 `Stub`。你手里的 `service`，其实就是一个 `Proxy`。它的 `add()` 大致如下：

```java
@Override public int add(int a, int b) throws android.os.RemoteException
{
  android.os.Parcel _data = android.os.Parcel.obtain();
  android.os.Parcel _reply = android.os.Parcel.obtain();
  // ...
    _data.writeInterfaceToken(DESCRIPTOR);
    _data.writeInt(a);
    _data.writeInt(b);
    boolean _status = mRemote.transact(Stub.TRANSACTION_add, _data, _reply, 0);
    _reply.readException();
    _result = _reply.readInt();
  // ...
  return _result;
}
```

它做了三件事：把参数写进 `_data`，调用 `transact()` 发出去，再从 `_reply` 里读结果。`Parcel` 是专门用来跨进程传递数据的容器；`TRANSACTION_add` 是一个整数，代表“第几个方法”。

也就是说，方法名并没有传过去，传的是**编号**。

## 第 2 站：从 Java 进入 C++

**客户端进程，Java 层 → Native 层**

`mRemote` 是一个 `BinderProxy`。它的 [BinderProxy.transact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/BinderProxy.java) 做一些检查后，调用 native 方法 `transactNative()`，进入 C++ 的 [android_os_BinderProxy_transact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/android_util_Binder.cpp)：

```cpp
    IBinder* target = getBPNativeData(env, obj)->mObject.get();
    // ...
    status_t err = target->transact(code, *data, reply, flags);
```

这里的 `target` 是 `BpBinder`，也就是 Native 层的代理。它持有一个整数 `handle`，即上一篇说的“分机号”。[BpBinder::transact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/BpBinder.cpp) 带上这个编号，交给当前线程的 `IPCThreadState`：

```cpp
status = IPCThreadState::self()->transact(binderHandle(), code, data, reply, flags);
```

`IPCThreadState` 每个线程各有一个，专门负责这个线程和驱动之间的对话。

## 第 3 站：把请求交给驱动

**客户端进程，Native 层**

[IPCThreadState::transact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp) 分两步走：

```cpp
    err = writeTransactionData(BC_TRANSACTION, flags, handle, code, data, nullptr);
    // ...
    if ((flags & TF_ONE_WAY) == 0) {
        // ...
        if (reply) {
            err = waitForResponse(reply);
        }
        // ...
```

- `writeTransactionData()` 只是把命令写进本线程的发送缓冲区 `mOut`，此时还没有真正发出。
- [IPCThreadState::waitForResponse](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp) 循环调用 [IPCThreadState::talkWithDriver](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)，后者才通过系统调用 `ioctl` 进入内核：

```cpp
if (ioctl(mProcess->mDriverFD, BINDER_WRITE_READ, &bwr) >= 0)
```

`BINDER_WRITE_READ` 这个名字很直白：一次 `ioctl` 既**写**（交出请求），又**读**（等待答复）。

## 第 4 站：驱动搬运数据、挑选线程

**内核，仍由客户端线程执行**

进入内核后并没有换线程，只是同一个线程开始执行内核代码。核心函数是 [binder_transaction](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c)，它依次完成：

1. 用 `handle` 查到目标服务，以及它所在的进程。
2. 记录调用者的 UID。
3. 在**目标进程**的接收区分配一块缓冲区，由 [binder_alloc_new_buf](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c) 完成。
4. 把 `Parcel` 的主体数据拷进去。这就是上一篇说的“一次拷贝”。
5. 调用 [binder_proc_transaction](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c)，挑一个空闲的 Binder 线程，把任务交给它并唤醒。

第 2 步只有一行，却是整个权限体系的基础：

```c
	t->sender_euid = current_euid();
```

`current` 指正在执行这段代码的线程。因为此刻执行的正是客户端线程，所以取到的一定是真实的调用者。

接着，客户端线程在 [binder_wait_for_work](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 里调用 `schedule()` 让出 CPU，进入睡眠。**第一个问题的答案就在这里：它睡在内核里，等驱动送来答复。**

如果这是主线程，那么它睡多久，界面就卡多久。

## 第 5 站：服务端线程醒来

**服务端进程，Native 层**

服务端早有线程在等活。App 进程从 Zygote 创建出来后，会在 [onZygoteInit](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/cmds/app_process/app_main.cpp) 中启动 **Binder 线程池**。池里的线程都在执行同一个循环 [IPCThreadState::joinThreadPool](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)：

```cpp
    do {
        processPendingDerefs();
        // now get the next command to be processed, waiting if necessary
        result = getAndExecuteCommand();
        // ...
    } while (result != -ECONNREFUSED && result != -EBADF);
```

没有请求时，它们同样睡在驱动里。被唤醒后，线程读到 `BR_TRANSACTION`，由 [IPCThreadState::executeCommand](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp) 处理：先记下调用者身份，再调用目标对象。

线程池一开始只有一个线程，不够用时，驱动会发 `BR_SPAWN_LOOPER` 要求进程再创建。默认上限见 [DEFAULT_MAX_BINDER_THREADS](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/ProcessState.cpp)，值为 15。它限制的是应驱动要求创建的线程，不含最初那一个，所以普通 App 通常最多有 16 个。

## 第 6 站：回到 Java，执行你的代码

**服务端进程，Native 层 → Java 层**

剩下的路是第 1、2 站的镜像：

1. Native 层的 `JavaBBinder` 是 Java 服务对象的替身，它通过 JNI 调用 Java 方法 `execTransact()`。
2. [Binder.execTransact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/Binder.java) 经过 `execTransactInternal()`，调用 `onTransact()`。
3. AIDL 生成的 `Stub.onTransact()` 根据方法编号，取出参数，调用你写的 `add()`：

```java
case TRANSACTION_add:
{
  int _arg0;
  _arg0 = data.readInt();
  int _arg1;
  _arg1 = data.readInt();
  int _result = this.add(_arg0, _arg1);
  reply.writeNoException();
  reply.writeInt(_result);
  break;
}
```

从被唤醒到现在，一直是同一个 Binder 线程。**这就是第二个问题的答案：服务端代码通常在 Binder 线程池中执行，而不是主线程。** 所以多个客户端同时调用时，`add()` 可能同时在几个线程上运行，访问共享数据要考虑线程安全。

## 第 7 站：带着结果返回

**服务端进程 → 内核 → 客户端进程**

`add()` 返回后，`executeCommand()` 接着调用 [IPCThreadState::sendReply](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)，把 `reply` 用 `BC_REPLY` 发给驱动。

驱动再次执行 `binder_transaction()`，只是方向反了过来：把结果拷进**客户端**的接收区，然后唤醒正在等待的那个线程。它不需要查找，因为驱动在转交请求时已经记下了是谁在等。

客户端线程醒来，`waitForResponse()` 读到 `BR_REPLY`，让 `reply` 直接指向接收区中的数据，然后一层层返回，直到第 1 站的 `Proxy` 读出 `5`。

这就是第三个问题的答案。去程和回程各有一次主体数据的拷贝。

## 把七站连起来

| 站 | 进程 | 关键函数 | 做了什么 |
|---|---|---|---|
| 1 | 客户端 | `Stub.Proxy.add` | 参数写入 `Parcel` |
| 2 | 客户端 | `BinderProxy.transact` → `BpBinder::transact` | 从 Java 进入 C++，带上 `handle` |
| 3 | 客户端 | `IPCThreadState::transact` | 通过 `ioctl` 进入内核 |
| 4 | 内核 | `binder_transaction` | 找目标、认身份、拷数据、唤醒线程 |
| 5 | 服务端 | `IPCThreadState::executeCommand` | 取出请求 |
| 6 | 服务端 | `Binder.execTransact` → `Stub.onTransact` | 解包，执行 `add()` |
| 7 | 服务端 → 客户端 | `IPCThreadState::sendReply` | 结果原路返回 |

## 常见误解

**“服务端代码总是在线程池里执行。”**
有个例外：A 正在同步调用 B，而 B 在处理过程中又反过来同步调用 A。这时驱动会把请求直接交给 A 那个正在等待的线程，由它顺手处理，不必再占一个新线程。

**“oneway 只是不关心返回值。”**
不只如此。`oneway` 的客户端线程不等待服务端执行，驱动收下请求后就可以继续。相应地，它也得不到返回值和服务端抛出的异常。

**“服务端抛异常，会让客户端收到同样的异常。”**
只有少数几种类型会通过 `reply` 传回并在客户端重新抛出，例如 `SecurityException` 和 `IllegalArgumentException`。

## 自测

<details markdown="1">
<summary>1. 调用之后，客户端的线程在等什么？</summary>

它通过 `ioctl` 进入内核，在 `binder_wait_for_work()` 中睡眠，等待驱动送来 `BR_REPLY`。

</details>

<details markdown="1">
<summary>2. 服务端的方法在哪个线程执行？</summary>

通常在服务端进程的 Binder 线程池中，不是主线程。例外是嵌套的同步调用，可能由正在等待答复的线程直接处理。

</details>

<details markdown="1">
<summary>3. 返回值是怎么回来的？</summary>

服务端把结果写入 `reply`，用 `BC_REPLY` 交给驱动。驱动把它拷进客户端的接收区，唤醒等待的线程，再由 `Proxy` 读出来。

</details>

## 延伸阅读

以下旧文写于 2019 年，主要基于 Android P 及更早的代码。主线仍然相通，但函数细节和行号已经变化：

- [Parcel 的读写流程](/2019/05/17/android-parcel-read-and-write/)：第 1 站的参数究竟怎样写进内存。
- [智能指针](/2019/05/15/smart-pointer/)：Native 层代码里随处可见的 `sp` 和 `wp`。
- [Binder 驱动的数据结构](/2019/05/21/binder-driver/)
- [Binder 驱动分析](/2019/07/02/binder-driver-analyze/)：第 4 站的深入版本。
