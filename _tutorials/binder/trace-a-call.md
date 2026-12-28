---
title: Binder 通信流程：一次 AIDL 调用的完整通路
summary: 沿 add(2, 3) 分析 Java、JNI、libbinder 和驱动的代码，以及线程的睡眠与唤醒。
date: 2026-12-28
aosp: android-16.0.0_r4
published: false
---

## 1. 背景

[上一篇](/android/binder/overview/)介绍了 Binder 的分层和驱动数据结构。本文以一次同步的 AIDL 调用为例，分析从客户端 `Stub.Proxy` 到服务端实现、再返回结果的完整代码通路。

示例的 Service 通过 `android:process=":remote"` 运行在独立进程，接口如下：

```java
interface IDemoService {
    int add(int a, int b);
    // ...
}
```

客户端执行 `service.add(2, 3)`，得到 `5`。本文从客户端已经拿到 `IDemoService` 代理开始，`bindService()` 的过程在应用启动篇分析。

## 2. 整体通路

### 2.1 调用栈

进程内的箭头是请求方向，跨越用户态和内核的命令都通过 `ioctl(BINDER_WRITE_READ)` 交换。回复也走 `binder_transaction()`，但直接唤醒原来的调用线程，不经过 `binder_proc_transaction()`：

<pre class="mermaid">
flowchart TB
  subgraph CP["客户端进程：调用线程"]
    direction TB
    A1["IDemoService.Stub.Proxy.add"] --> A2["BinderProxy.transact"]
    A2 -->|JNI| A3["android_os_BinderProxy_transact"]
    A3 --> A4["BpBinder::transact"]
    A4 --> A5["IPCThreadState::transact"]
    A5 --> A6["waitForResponse<br/>talkWithDriver"]
  end
  subgraph SP["服务端进程：Binder 线程"]
    direction BT
    C1["IPCThreadState::executeCommand"] --> C2["BBinder::transact"]
    C2 --> C3["JavaBBinder::onTransact"]
    C3 -->|JNI| C4["Binder.execTransact"]
    C4 --> C5["IDemoService.Stub.onTransact"]
    C5 --> C6["服务实现 add"]
  end
  subgraph KP["内核 binder 驱动"]
    direction TB
    B1["binder_ioctl_write_read"] --> B2["binder_thread_write"]
    B2 --> B3["binder_transaction"]
    B3 --> B4["binder_proc_transaction<br/>选择线程"]
    B4 -.->|"唤醒目标线程"| B5["binder_thread_read<br/>由被唤醒的线程执行"]
  end
  CP <-->|"BC_TRANSACTION / BR_REPLY"| KP
  SP <-->|"BR_TRANSACTION / BC_REPLY"| KP
</pre>

### 2.2 命令交互

用户态与驱动之间通过命令通信，`BC_` 开头的由用户态发给驱动，`BR_` 开头的由驱动返回给用户态。

<pre class="mermaid">
sequenceDiagram
  participant C as 客户端线程
  participant D as binder 驱动
  participant S as Binder 线程
  S->>D: ioctl，睡眠等待
  C->>D: BC_TRANSACTION
  Note over D: 分配缓冲区<br/>拷贝数据<br/>写入 sender_euid
  D->>S: BR_TRANSACTION
  Note over C: 睡眠等待
  Note over S: 执行 add
  S->>D: BC_REPLY
  D->>C: BR_TRANSACTION_COMPLETE<br/>BR_REPLY
  D->>S: BR_TRANSACTION_COMPLETE
  Note over C: 读取 reply，得到 5
  S->>D: ioctl，睡眠等待
</pre>

## 3. 客户端：从 Java 到 libbinder

### 3.1 Stub.Proxy

AIDL 编译后生成 `Stub`（服务端使用）和 `Stub.Proxy`（客户端使用）。`Proxy.add()` 如下：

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

`TRANSACTION_add` 是按方法顺序生成的整数编号，跨进程传递的是编号，不是方法名。因此客户端和服务端的 AIDL 文件必须一致，在已发布的接口中间插入方法，会使后面的编号错位。

最后一个参数 `flags` 为 0 表示同步调用，oneway 方法传的是 `FLAG_ONEWAY`。

### 3.2 BinderProxy 与 JNI

`mRemote` 是 `BinderProxy`，[BinderProxy.transact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/BinderProxy.java) 完成一些检查和统计后，调用 `transactNative()` 进入 [android_os_BinderProxy_transact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/android_util_Binder.cpp)：

```cpp
    IBinder* target = getBPNativeData(env, obj)->mObject.get();
    // ...
    status_t err = target->transact(code, *data, reply, flags);

    if (err == NO_ERROR) {
        return JNI_TRUE;
    }
    // ...
    signalExceptionForError(env, obj, err, true /*canThrowRemoteException*/, data->dataSize());
```

`target` 是 `BpBinder`。返回错误时，`signalExceptionForError()` 把 `status_t` 转成 Java 异常，`DeadObjectException` 和 `TransactionTooLargeException` 都从这里抛出。

[BpBinder::transact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/BpBinder.cpp) 取出 `handle`，交给当前线程的 `IPCThreadState`：

```cpp
status = IPCThreadState::self()->transact(binderHandle(), code, data, reply, flags);
```

### 3.3 IPCThreadState 写入命令

[IPCThreadState::transact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp) 先调用 [writeTransactionData](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)，把参数整理成驱动认识的 `binder_transaction_data`：

```cpp
    tr.target.handle = handle;
    tr.code = code;
    tr.flags = binderFlags;
    // ...
        tr.data_size = data.ipcDataSize();
        tr.data.ptr.buffer = data.ipcData();
        tr.offsets_size = data.ipcObjectsCount()*sizeof(binder_size_t);
        tr.data.ptr.offsets = data.ipcObjects();
    // ...
    mOut.writeInt32(cmd);
    mOut.write(&tr, sizeof(tr));
```

写进 `mOut` 的只有命令和这个结构体，`Parcel` 的数据以指针形式带给驱动，此时还没有拷贝，也没有进入内核。

随后同步调用进入 [waitForResponse](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)，循环执行 [talkWithDriver](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp) 并处理返回的命令：

```cpp
    bwr.write_size = outAvail;
    bwr.write_buffer = (uintptr_t)mOut.data();
    // ...
        bwr.read_size = mIn.dataCapacity();
        bwr.read_buffer = (uintptr_t)mIn.data();
    // ...
        if (ioctl(mProcess->mDriverFD, BINDER_WRITE_READ, &bwr) >= 0)
```

一次 `ioctl` 同时带上写缓冲区和读缓冲区，所以发送请求和等待回复通常在同一次系统调用里完成。

## 4. 驱动：处理 BC_TRANSACTION

### 4.1 先写后读

[binder_ioctl_write_read](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 先处理写缓冲区中的命令，再处理读：

```c
	if (bwr.write_size > 0) {
		ret = binder_thread_write(proc, thread,
		// ...
	}
	if (bwr.read_size > 0) {
		ret = binder_thread_read(proc, thread, bwr.read_buffer,
		// ...
	}
```

这里没有切换线程，仍然是客户端的调用线程在执行内核代码。

### 4.2 binder_transaction

`binder_thread_write()` 遇到 `BC_TRANSACTION` 后调用 [binder_transaction](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c)。主要步骤如下：

<pre class="mermaid">
flowchart TB
  T1["创建 binder_transaction<br/>写入 sender_euid、code、flags"] --> T2["binder_get_ref_olocked<br/>handle 转换为 ref，再到 node 和 target_proc"]
  T2 --> T3["security_binder_transaction<br/>SELinux 检查"]
  T3 --> T4["binder_alloc_new_buf<br/>在目标进程分配缓冲区"]
  T4 --> T5["拷贝数据<br/>转换 Binder 对象和文件描述符"]
  T5 --> T6["压入 transaction_stack"]
  T6 --> T7["binder_proc_transaction<br/>选线程、入队、唤醒"]
</pre>

其中有两点值得留意：

- 服务端的权限检查之前，驱动已经做过一次 SELinux 检查（`security_binder_transaction()`），两个进程的安全域不允许通信时，事务直接失败。
- 事务会压入客户端线程的 `transaction_stack`，回复时靠它找回等待的线程。

### 4.3 选择线程

[binder_proc_transaction](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 决定由谁处理，简化后如下：

```c
	if (!thread && !pending_async)
		thread = binder_select_thread_ilocked(proc);
	// ...
	if (thread) {
		binder_transaction_priority(thread, t, node);
		binder_enqueue_thread_work_ilocked(thread, &t->work);
	} else if (!pending_async) {
		// ...
			binder_enqueue_work_ilocked(&t->work, &proc->todo);
	} else {
		// ...
			binder_enqueue_work_ilocked(&t->work, &node->async_todo);
	}
```

| 情况 | 事务进入的队列 |
|---|---|
| `waiting_threads` 中有空闲线程 | 该线程的 `thread->todo` |
| 没有空闲线程 | `proc->todo`，等线程空出来再取 |
| oneway，且同一 node 上已有未完成的 oneway | `node->async_todo`，排队串行执行 |

线程池耗尽时，请求停在 `proc->todo`，客户端没有任何报错，只表现为调用一直不返回。

### 4.4 客户端睡眠

写处理完成后，客户端线程进入 `binder_thread_read()`，没有可处理的工作时，在 [binder_wait_for_work](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 中睡眠：

```c
	for (;;) {
		prepare_to_wait(&thread->wait, &wait, TASK_INTERRUPTIBLE|TASK_FREEZABLE);
		if (binder_has_work_ilocked(thread, do_proc_work))
			break;
		// ...
		schedule();
		// ...
	}
```

同步调用的 `BR_TRANSACTION_COMPLETE` 会延后，不会立刻唤醒客户端返回用户态，而是与后面的 `BR_REPLY` 一起交付。源码注释说明这是为了让目标进程尽快开始处理，降低延迟。

如果调用发生在主线程，服务端处理多久，主线程就阻塞多久。

## 5. 服务端：从驱动到 Java

### 5.1 Binder 线程池

App 进程由 Zygote fork 出来后，在 [onZygoteInit](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/cmds/app_process/app_main.cpp) 中调用 `startThreadPool()`，创建第一个 Binder 线程。线程名形如 `binder:<pid>_1`，执行 [IPCThreadState::joinThreadPool](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)：

```cpp
    do {
        processPendingDerefs();
        // now get the next command to be processed, waiting if necessary
        result = getAndExecuteCommand();
        // ...
    } while (result != -ECONNREFUSED && result != -EBADF);
```

没有请求时，这些线程同样睡在 `binder_wait_for_work()`，并挂在 `proc->waiting_threads` 上。

线程不够时由驱动通知进程创建，条件在 `binder_thread_read()` 末尾：

```c
	if (force_spawn || (proc->requested_threads == 0 &&
	    list_empty(&thread->proc->waiting_threads) &&
	    proc->requested_threads_started < proc->max_threads &&
```

条件满足时返回 `BR_SPAWN_LOOPER`，用户态再创建一个线程。上限 [DEFAULT_MAX_BINDER_THREADS](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/ProcessState.cpp) 为 15，不含最初主动创建的那个，所以普通 App 默认最多 16 个。

### 5.2 executeCommand

服务端线程被唤醒后，驱动填好 `BR_TRANSACTION`，由 [IPCThreadState::executeCommand](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp) 处理：

```cpp
            Parcel buffer;
            buffer.ipcSetDataReference(
                reinterpret_cast<const uint8_t*>(tr.data.ptr.buffer),
            // ...
            mCallingUid = tr.sender_euid;
            // ...
                    BBinder* binder = reinterpret_cast<BBinder*>(tr.cookie);
                    error = doTransactBinder(binder, tr.code, buffer, &reply, tr.flags);
```

`ipcSetDataReference()` 让 `Parcel` 直接引用 mmap 区域，没有再拷贝。`tr.cookie` 就是上一篇提到的 `binder_node.cookie`，转换回来便是目标 `BBinder` 对象。

### 5.3 进入 Java

对 Java 服务来说，这个对象是 [JavaBBinder](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/android_util_Binder.cpp)，它的 `onTransact()` 通过 JNI 调用 Java 层的 [Binder.execTransact](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/Binder.java)：

```cpp
        jboolean res = env->CallBooleanMethod(mObject, gBinderOffsets.mExecTransact,
            code, reinterpret_cast<jlong>(&data), reinterpret_cast<jlong>(reply), flags);
```

`execTransact()` 经过 `execTransactInternal()` 调用 `onTransact()`，AIDL 生成的 `Stub` 按编号分发：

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

从唤醒到这里都在同一个 Binder 线程上，没有切换到主线程。多个客户端并发调用时，`add()` 会在多个线程上同时执行，访问共享数据需要加锁。

服务实现抛出的 `RuntimeException` 在 `execTransactInternal()` 中捕获。同步调用通过 `reply.writeException()` 写回，其中只有 `SecurityException`、`IllegalArgumentException` 等有限的几类能在客户端重新抛出。

## 6. 返回结果

`add()` 返回后，`executeCommand()` 调用 [IPCThreadState::sendReply](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp)：

```cpp
    err = writeTransactionData(BC_REPLY, flags, -1, 0, reply, &statusBuffer);
    if (err < NO_ERROR) return err;

    return waitForResponse(nullptr, nullptr);
```

`handle` 传的是 -1，回复不需要指定目标。驱动仍执行 `binder_transaction()`，只是走 `reply` 分支，从事务栈中取回原来的请求：

```c
		in_reply_to = thread->transaction_stack;
		// ...
		thread->transaction_stack = in_reply_to->to_parent;
		// ...
		target_thread = binder_get_txn_from_and_acq_inner(in_reply_to);
```

`target_thread` 就是发起请求的客户端线程。驱动在客户端进程的接收区分配缓冲区，拷贝 `reply`，把事务放进该线程的 `todo` 并唤醒它。

客户端的 `waitForResponse()` 读到 `BR_REPLY`，同样用 `ipcSetDataReference()` 让 `reply` 引用接收区，逐层返回到 `Proxy.add()`，读出 `5`。`_reply.recycle()` 时发送 `BC_FREE_BUFFER` 释放这块缓冲区。

一次同步调用因此有两次主体数据拷贝，请求和回复各一次。

## 7. 两种特殊情况

### 7.1 oneway

oneway 调用同样执行 `waitForResponse()`，但两个参数都是空，收到 `BR_TRANSACTION_COMPLETE` 就返回，不等服务端执行：

```cpp
        case BR_TRANSACTION_COMPLETE:
            if (!reply && !acquireResult) goto finish;
            break;
```

| | 同步 | oneway |
|---|---|---|
| 客户端返回时机 | 收到 `BR_REPLY` | 驱动接收事务后 |
| 返回值和服务端异常 | 有 | 无 |
| 服务端读到的调用者 PID | 有效 | 0 |
| 同一 node 上的多个调用 | 可由多个线程并发处理 | 串行 |
| 可用缓冲区 | 整个接收区 | 最多一半 |

### 7.2 嵌套调用

A 同步调用 B，B 在处理过程中又同步调用 A。驱动沿 `transaction_stack` 向上查找，若发现目标进程中有线程正在等待这条调用链，就直接交给它：

```c
				from = tmp->from;
				if (from && from->proc == target_proc) {
					atomic_inc(&from->tmp_ref);
					target_thread = from;
```

此时 A 的处理代码运行在原来发起调用的线程上，而不是另取一个 Binder 线程。如果 A 在主线程发起调用，回调也会在主线程执行。这样可以避免线程池耗尽造成的死锁，但若 A 在持有锁时发起调用，回调又在同一线程重入，仍需注意锁和状态的一致性。

本节结论来自阅读源码，没有实测。

## 8. 小结

| 阶段 | 执行者 | 关键函数 | 工作 |
|---|---|---|---|
| 打包 | 客户端线程 | `Stub.Proxy.add` | 参数写入 `Parcel` |
| 进入 Native | 客户端线程 | `BpBinder::transact` | 取得 `handle` |
| 进入内核 | 客户端线程 | `IPCThreadState::talkWithDriver` | `ioctl(BINDER_WRITE_READ)` |
| 转交 | 客户端线程 | `binder_transaction` | 查目标、拷数据、选线程、唤醒 |
| 等待 | 客户端线程 | `binder_wait_for_work` | 睡眠 |
| 分发 | Binder 线程 | `executeCommand` → `execTransact` | 找到对象，按编号调用方法 |
| 回复 | Binder 线程 | `sendReply` → `binder_transaction` | 拷回结果，唤醒客户端线程 |

## 9. 参考

以下旧文写于 2019 年，基于 Android P 和 Linux 4.9，主线相通，函数细节已有变化：

- [Parcel 读写流程简析](/2019/05/17/android-parcel-read-and-write/)
- [Android 强弱指针简析](/2019/05/15/smart-pointer/)
- [Binder 驱动简析](/2019/07/02/binder-driver-analyze/)
