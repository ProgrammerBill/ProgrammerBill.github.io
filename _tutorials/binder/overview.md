---
title: Binder 概述：框架、内存映射与调用者身份
summary: 结合 Android 16 源码，分析 Binder 的分层框架、一次拷贝、对象转换和 UID 校验。
date: 2026-12-28
aosp: android-16.0.0_r4
published: false
---

## 1. 背景

App 调用 `getSystemService()` 拿到的 `ActivityManager`、`WindowManager` 等对象，只是系统服务在 App 进程内的封装。真正的实现大多运行在 `system_server` 进程，两者之间通过 Binder 通信。

本文分析 Binder 的分层框架、驱动中的数据结构、一次拷贝的实现、Binder 对象的跨进程转换，以及调用者身份的来源。一次调用的完整代码流程放在[下一篇](/android/binder/trace-a-call/)。

涉及的主要源文件：

| 层次 | 文件 |
|---|---|
| Java | `frameworks/base/core/java/android/os/`：`Binder.java`、`BinderProxy.java` |
| JNI | `frameworks/base/core/jni/android_util_Binder.cpp` |
| libbinder | `frameworks/native/libs/binder/`：`BpBinder.cpp`、`Binder.cpp`、`IPCThreadState.cpp`、`ProcessState.cpp` |
| 驱动 | `drivers/android/`：`binder.c`、`binder_alloc.c`、`binder_internal.h` |

## 2. 为什么不用 Linux 已有的 IPC

进程的虚拟地址空间互相隔离，`system_server` 里的对象指针传给 App 没有意义，数据必须经过内核中转，或者放在双方都映射了的内存里。Linux 已有的几种 IPC 与 Binder 对比如下：

| 方式 | 拷贝次数 | 调用者身份 | 接口形式 |
|---|---|---|---|
| 管道 | 2 | 不提供 | 字节流 |
| Unix Socket | 2 | `SO_PEERCRED` 等方式查询 | 字节流或数据报 |
| 共享内存 | 0 | 不提供 | 裸内存，同步自行处理 |
| Binder | 1 | 驱动随每次调用附带 | 对象 + 方法编号 |

拷贝次数指普通读写路径下，主体数据在用户态和内核之间拷贝的次数。

系统服务的调用很频繁，单次数据量一般不大，而且几乎都要检查权限。共享内存虽然没有拷贝，但同步和鉴权都要另做；Socket 能查到对端身份，但方法分发、对象引用计数、对端死亡通知都得在上层实现。Binder 把这些放进了驱动和 libbinder。

大块数据仍然走共享内存，例如音频的 PCM 缓冲和图形的 GraphicBuffer，Binder 只负责传递它们的文件描述符。

## 3. 整体框架

### 3.1 分层

客户端和服务端的分层是对称的，两边在每一层都有对应的类。请求在客户端自上而下，在服务端自下而上：

<pre class="mermaid">
flowchart TB
  subgraph CP["客户端进程"]
    direction TB
    C1["业务代码"] --> C2["AIDL Stub.Proxy<br/>打包参数"]
    C2 --> C3["BinderProxy (Java)"]
    C3 -->|JNI| C4["BpBinder (C++)<br/>持有 handle"]
    C4 --> C5["IPCThreadState<br/>调用线程"]
  end
  subgraph SP["服务端进程"]
    direction BT
    S5["IPCThreadState<br/>Binder 线程"] --> S4["JavaBBinder (C++)<br/>继承 BBinder"]
    S4 -->|JNI| S3["Binder (Java)"]
    S3 --> S2["AIDL Stub<br/>解包参数"]
    S2 --> S1["服务实现"]
  end
  subgraph KP["内核 binder 驱动"]
    direction LR
    K1["binder.c<br/>事务、线程选择、对象引用"] --- K2["binder_alloc.c<br/>接收缓冲区管理"]
  end
  CP <-->|ioctl| KP
  SP <-->|ioctl| KP
</pre>

- `ProcessState` 每个进程一个，保存驱动的文件描述符和映射地址，并管理线程池。
- `IPCThreadState` 每个线程一个，用 `mOut`、`mIn` 两个缓冲区与驱动交换命令。
- 使用 C++ 编写的服务没有 Java 和 JNI 两层，`BBinder` 的子类直接就是服务实现。

### 3.2 驱动中的数据结构

驱动用下面几个结构描述通信双方，定义在 [binder_internal.h](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_internal.h) 中：

| 结构 | 含义 | 部分关键字段 |
|---|---|---|
| `binder_proc` | 一个打开了驱动的进程 | `threads`、`nodes`、`refs_by_desc`、`waiting_threads`、`todo`、`alloc` |
| `binder_thread` | 一个使用 Binder 的线程 | `transaction_stack`、`todo`、`wait` |
| `binder_node` | 一个服务端 Binder 对象 | `proc`、`ptr`、`cookie`、`async_todo` |
| `binder_ref` | 某进程对某个 node 的引用 | `proc`、`node`、`data.desc`（即 handle） |
| `binder_transaction` | 一次事务 | `from`、`to_proc`、`to_thread`、`buffer`、`sender_euid` |

<pre class="mermaid">
flowchart LR
  subgraph A["客户端 binder_proc"]
    R["binder_ref<br/>desc = handle"]
  end
  subgraph B["服务端 binder_proc"]
    N["binder_node<br/>ptr / cookie"]
    L["alloc<br/>接收缓冲区"]
  end
  R -->|"ref-&gt;node"| N
  N -->|"cookie"| O["用户态 BBinder 对象"]
</pre>

`cookie` 保存的是服务端用户态 `BBinder` 对象的地址，驱动只负责原样带回，不会解引用。客户端拿到的只有 `handle`，看不到这个地址。

## 4. 一次拷贝的实现

### 4.1 用户态 mmap

进程第一次使用 Binder 时会创建 `ProcessState`，打开驱动节点并映射一段内存，见 [ProcessState](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/ProcessState.cpp) 的构造函数：

```cpp
#define BINDER_VM_SIZE ((1 * 1024 * 1024) - sysconf(_SC_PAGE_SIZE) * 2)
// ...
        // mmap the binder, providing a chunk of virtual address space to receive transactions.
        mVMStart = mmap(nullptr, BINDER_VM_SIZE, PROT_READ, MAP_PRIVATE | MAP_NORESERVE,
                        opened.get(), 0);
```

从这几行可以看出：

- 这段内存用来**接收**数据，用户态只读（`PROT_READ`），写入由驱动完成。
- 大小是 1 MB 减去两个页，4 KB 页的设备上为 1016 KB。
- 每个进程只有一份，由该进程正在处理的所有事务共用。`TransactionTooLargeException` 不一定是单次数据超过 1 MB，也可能是并发事务已经占用了大部分空间。

### 4.2 驱动侧的映射和拷贝

`mmap()` 时驱动只记录地址范围，不分配物理页。有事务到来时，[binder_alloc_new_buf](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c) 先从接收进程的空闲缓冲区中，按最佳匹配（best fit）找一块大小够用的，再为它补齐缺少的物理页：

```c
	buffer = binder_alloc_new_buf_locked(alloc, next, size, is_async);
	// ...
	ret = binder_install_buffer_pages(alloc, buffer, size);
```

物理页分配后通过 [binder_page_insert](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c) 插入接收进程的地址空间：

```c
	vma = lock_vma_under_rcu(mm, addr);
	if (vma) {
		if (binder_alloc_is_mapped(alloc))
			ret = vm_insert_page(vma, addr, page);
		vma_end_read(vma);
		return ret;
	}
```

这里的 `mm` 属于接收进程。随后 [binder_alloc_copy_user_to_buffer](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c) 把发送进程的数据写进同一批物理页：

```c
		page = binder_alloc_get_page(alloc, buffer,
					     buffer_offset, &pgoff);
		size = min_t(size_t, bytes, PAGE_SIZE - pgoff);
		kptr = kmap_local_page(page) + pgoff;
		ret = copy_from_user(kptr, from, size); // 唯一一次拷贝
		kunmap_local(kptr);
```

页已经映射到接收进程，因此不需要再 `copy_to_user()` 搬运主体数据，驱动把缓冲区的用户态地址告诉接收方即可：

```c
		trd->data_size = t->buffer->data_size;
		trd->offsets_size = t->buffer->offsets_size;
		trd->data.ptr.buffer = t->buffer->user_data;
```

`trd` 指向的 `binder_transaction_data` 是定长的描述信息，它仍通过 `copy_to_user()` 返回给接收线程。整个过程如下：

<pre class="mermaid">
flowchart LR
  subgraph S["发送进程"]
    A["Parcel 数据"]
  end
  subgraph K["内核"]
    P["物理页<br/>属于接收进程的 binder_alloc"]
  end
  subgraph R["接收进程"]
    B["mmap 区域，只读"]
  end
  A -->|"copy_from_user，唯一一次"| P
  P -.->|"vm_insert_page 建立映射"| B
</pre>

“一次拷贝”只统计这一步。参数写入 `Parcel`、从 `Parcel` 反序列化出对象，都有各自的开销。同步调用的返回值走反方向，还会再拷贝一次。

### 4.3 缓冲区的配额与释放

oneway 事务能用的空间只有一半，驱动在初始化时就划定了配额：

```c
	alloc->free_async_space = alloc->buffer_size / 2;
```

这样即使 oneway 调用堆积，也会给同步调用留出空间。

接收方用完数据后，[IPCThreadState::freeBuffer](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp) 发送 `BC_FREE_BUFFER` 归还缓冲区。在归还之前，这部分空间一直被占用。

## 5. Binder 对象的跨进程转换

`Parcel` 里的整数、字符串原样拷贝即可，Binder 对象则不行：它在服务端是一个地址，在客户端必须是 `handle`。`Parcel` 用一个 offsets 数组记录这类对象的位置，驱动拷贝时逐个处理，见 [binder_translate_binder](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c)：

```c
	node = binder_get_node(proc, fp->binder);
	if (!node) {
		node = binder_new_node(proc, fp);
		// ...
	}
	// ...
	ret = binder_inc_ref_for_node(target_proc, node,
			fp->hdr.type == BINDER_TYPE_BINDER,
			&thread->todo, &rdata);
	// ...
		fp->hdr.type = BINDER_TYPE_HANDLE;
	// ...
	fp->handle = rdata.desc;
```

发送方第一次传出某个 Binder 对象时，驱动为它创建 `binder_node`；接着在目标进程中查找或创建 `binder_ref`，并把数据中的地址改写成目标进程的 `handle`。

反过来传递 `handle` 时由 [binder_translate_handle](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 处理，分两种情况：

| 发送内容 | 目标进程 | 接收方得到 |
|---|---|---|
| 本地 Binder 对象 | 其他进程 | 新的或已有的 `handle` |
| `handle` | 对象所在的进程 | 还原为本地对象 |
| `handle` | 第三方进程 | 该进程自己的 `handle` |

所以 `handle` 只在当前进程内有效，两个进程中数值相同的 `handle` 可能指向不同的服务，作用与文件描述符类似。App 也无法靠猜测 `handle` 访问未授予它的 Binder 对象，因为它的 `binder_proc` 中没有对应的 `binder_ref`。

## 6. 调用者身份

系统服务用 `Binder.getCallingUid()` 判断调用者。这个值不在 `Parcel` 里，而是驱动在 [binder_transaction](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 中写入的：

```c
	t->sender_euid = current_euid();
```

`binder_transaction()` 运行在发起调用的线程上，`current_euid()` 取到的就是调用进程的 EUID，App 改不了。

服务端线程收到事务后，[IPCThreadState::executeCommand](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/IPCThreadState.cpp) 将它保存到线程对应的 `IPCThreadState`，处理完再恢复成原来的值：

```cpp
            mCallingPid = tr.sender_pid;
            // ...
            mCallingUid = tr.sender_euid;
```

使用时注意两点：

1. `getCallingUid()` 与线程绑定。在 `onTransact()` 里把任务 post 到其他线程后再调用，得到的是本进程的 UID。需要先取出来，再传过去。
2. oneway 调用的 `sender_pid` 为 0，`getCallingPid()` 不可用，UID 仍然有效。

驱动只保证 UID 真实，是否放行由服务自己检查，例如 `checkCallingPermission()`。

## 7. ServiceManager

`handle` 由别的 Binder 调用传过来，因此需要一个固定的起点。驱动把 0 号留给 ServiceManager，见 [ProcessState::getContextObject](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/ProcessState.cpp)：

```cpp
sp<IBinder> ProcessState::getContextObject(const sp<IBinder>& /*caller*/)
{
    sp<IBinder> context = getStrongProxyForHandle(0);
```

系统服务启动时调用 `addService()`，向 ServiceManager 注册名字和 Binder 对象；客户端用 `getService()` 按名字查询，得到自己进程内可用的 `handle`。注册和查询本身也是 Binder 调用。

<pre class="mermaid">
flowchart TB
  S[服务端] -->|addService| M[ServiceManager，handle 0]
  C[客户端] -->|getService| M
  C -->|transact| D[Binder 驱动]
  D --> S
</pre>

图中省略了注册和查询经过驱动的部分。

App 通过 `bindService()` 使用的 Service 不在 ServiceManager 中注册，它的 Binder 对象由 AMS 转交给客户端，这部分在应用启动篇分析。

另外，同进程内 `bindService()` 时，AIDL 的 `Stub.asInterface()` 会通过 `queryLocalInterface()` 直接返回服务对象，后续是普通方法调用，不经过驱动。这种情况下 `getCallingUid()` 返回本进程的 UID。

## 8. 小结

- Binder 自上而下分为 AIDL、Java Binder、JNI、libbinder 和驱动，客户端与服务端逐层对应。
- 接收进程预先 `mmap` 一段只读内存，驱动把数据直接拷进映射好的物理页，省掉内核到接收方的拷贝。
- 接收区略小于 1 MB，整个进程共用，其中 oneway 最多使用一半。
- 调用者 UID 由驱动填写，在服务端与处理线程绑定。
- Binder 对象跨进程时由驱动在地址和 `handle` 之间转换，`handle` 只在进程内有效，0 号固定为 ServiceManager。

## 9. 参考

- [Binder 驱动的数据结构](/2019/05/21/binder-driver/)、[Binder 驱动简析](/2019/07/02/binder-driver-analyze/)：2019 年的旧文，基于 Linux 4.9 和 Android P，部分字段已有变化。
- [Android 接口定义语言（AIDL）](https://developer.android.com/develop/background-work/services/aidl)
