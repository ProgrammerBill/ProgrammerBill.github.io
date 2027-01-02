---
title: "Binder 驱动深入：缓冲区、优先级与引用计数"
summary: 分析驱动如何分配和回收接收缓冲区、传递线程优先级、管理对象引用，以及处理进程死亡和冻结。
date: 2027-01-02
aosp: android-16.0.0_r4
tags:
    - android
    - Binder
---

## 1. 背景

[通信流程](/android/binder/trace-a-call/)一篇沿着一次调用走完了主线。本文分析主线之外、由驱动负责的几项工作：接收缓冲区如何分配和回收，服务端线程以什么优先级执行，跨进程的对象何时可以销毁，以及对端死亡或被冻结时怎样处理。

这些机制平时不可见，出问题时却直接对应到具体现象，例如“总空间足够但分配失败”“oneway 突然不再执行”“服务对象一直不释放”。

本文分析的是内核中的 C 语言实现。这个版本的内核还包含一份 Rust 实现，通过模块参数 `impl` 选择，数据结构和函数名不同，本文不涉及。

| 内容 | 源码 |
|---|---|
| 缓冲区分配与回收 | `drivers/android/binder_alloc.c` |
| 事务、优先级、引用计数、死亡、冻结 | `drivers/android/binder.c` |
| 设置节点的最低优先级 | `frameworks/native/libs/binder/Binder.cpp` |

## 2. 缓冲区分配

### 2.1 数据结构

每个进程映射的接收区由一个 `binder_alloc` 管理，其中的每一段用 `binder_buffer` 描述。同一批 `binder_buffer` 同时挂在几个结构上：

| 结构 | 排序依据 | 用途 |
|---|---|---|
| `buffers` 链表 | 地址 | 找到前后相邻的段，用于合并 |
| `free_buffers` 红黑树 | 大小 | 分配时查找合适的空闲段 |
| `allocated_buffers` 红黑树 | 地址 | 释放时按用户态传回的地址查找 |

`binder_buffer` 没有记录自己占用的总长度，而是用下一段的起始地址减去自己的起始地址，见 [binder_alloc_buffer_size](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c)：

```c
if (list_is_last(&buffer->entry, &alloc->buffers))
    return alloc->buffer + alloc->buffer_size - buffer->user_data;
return binder_buffer_next(buffer)->user_data - buffer->user_data;
```

因此拆分和合并只需要增删链表节点，不需要修改相邻节点的长度字段。

### 2.2 最佳适配

一次分配的大小是数据、偏移数组和附加区三部分之和，每部分先按指针大小对齐。[binder_alloc_new_buf_locked](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c) 在 `free_buffers` 中查找能放下它的最小空闲段：

```c
if (size < buffer_size) {
    best_fit = n;
    n = n->rb_left;
} else if (size > buffer_size) {
    n = n->rb_right;
} else {
    best_fit = n;
    break;
}
```

找到的段大于所需时，从中切开，剩余部分作为新的空闲段放回树中。

分配要求地址连续。空闲总量足够，但没有一段足够长时，分配仍然失败。日志分两行输出，第二行由 [debug_no_space_locked](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c) 打印：

```text
<pid>: binder_alloc_buf size <n> failed, no address space
allocated: <n> (num: <n> largest: <n>), free: <n> (num: <n> largest: <n>)
```

`free` 之后的 `largest` 是最大的连续空闲段。它小于请求大小，而 `free` 的总量大于请求大小，说明问题是碎片，不是总量。碎片通常来自长时间没有释放的缓冲区，例如服务端处理缓慢，或持有 `Parcel` 不回收。

### 2.3 oneway 的配额

oneway 事务在查找空闲段之前，先检查单独的配额：

```c
if (is_async && alloc->free_async_space < size) {
```

`free_async_space` 的初值是接收区的一半。它只是一个计数，并不对应一段独立的地址。oneway 与同步事务共用同一片地址空间，限制数量是为了保证 oneway 堆积时，同步调用仍有机会分配到空间。

配额剩余不足接收区的 10% 时，驱动开始检查当前调用者。同一进程占用超过 50 个缓冲区，或超过接收区的四分之一，打印 `spamming oneway`。排查方法见[问题排查](/android/binder/troubleshooting/)的第 6 节。

## 3. 物理页的安装与回收

接收区的虚拟地址在 `mmap` 时确定，物理页则按需安装。分配完成后，[binder_install_buffer_pages](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c) 检查缓冲区覆盖的每一页，缺页才申请。

释放缓冲区时，物理页没有立即归还系统，而是放入 `binder_freelist`，这是一个按最近使用顺序排列的链表。紧接着的下一次分配往往用到同一批页，从链表取回即可，省去申请和清零。

缓冲区按字节紧密排列，一个物理页可能同时属于两个缓冲区，这样的页必须等两边都释放才能回收。下图是三页大小的示例，A 占 6000 字节，B 占 3000 字节：

![缓冲区释放与物理页回收的三个阶段](/img/bill/tutorials/binder/buffer-pages.svg)
{: .diagram}

释放 A 之后，页 1 仍被 B 使用，只有页 0 可以回收。释放 B 时，它与前后两个空闲段合并成一段，[binder_delete_free_buffer](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c) 在合并过程中判断边界所在的页是否还有其他使用者，再把页 1 和页 2 放入链表。

内存紧张时，内核通过 shrinker 调用 [binder_alloc_free_page](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c)，解除映射并释放链表中的页。因此缓冲区释放后，进程占用的物理内存不会马上下降，这是缓存，不是泄漏。

`/sys/kernel/debug/binder/proc/<pid>` 中的 `pages` 一行由 [binder_alloc_print_pages](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder_alloc.c) 输出，三个数字依次是使用中、可回收和未安装的页数：

```text
pages: <active>:<lru>:<free>
pages high watermark: <n>
```

## 4. 缓冲区释放与 oneway 的串行

用户态处理完事务后发送 `BC_FREE_BUFFER`，驱动在 [binder_free_buf](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 中处理。对 oneway 事务，这里还承担调度工作：

```c
w = binder_dequeue_work_head_ilocked(
        &buf_node->async_todo);
if (!w) {
    buf_node->has_async_transaction = false;
} else {
    // ...
        binder_enqueue_work_ilocked(w, &proc->todo);
    binder_wakeup_proc_ilocked(proc);
}
```

同一个 `binder_node` 上的 oneway 事务逐个执行。上一个事务的缓冲区释放时，才从 `async_todo` 取出下一个，放入进程的队列。

由此可以得到两个推论：

- 推进队列的条件是释放缓冲区，不是 `onTransact()` 返回。正常情况下 `Parcel` 随事务结束而销毁，两者几乎同时发生。
- 串行以 `binder_node` 为单位。同一进程的两个服务对象之间，oneway 事务可以并行执行。

## 5. 线程优先级

### 5.1 为什么需要传递

高优先级线程同步调用另一个进程，实际工作由对方的 Binder 线程完成。如果后者以普通优先级运行，就可能被其他线程抢占，调用者只能等待。驱动因此把调用者的优先级带给服务端线程，处理完成后再恢复。

### 5.2 计算过程

事务创建时，[binder_transaction](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 先记录一个初值：

```c
if (!(t->flags & TF_ONE_WAY) &&
    binder_supported_policy(current->policy)) {
    /* Inherit supported policies for synchronous transactions */
    t->priority.sched_policy = current->policy;
    t->priority.prio = current->prio;
} else {
    /* Otherwise, fall back to the default priority */
    t->priority = target_proc->default_priority;
}
```

oneway 的调用者不等待结果，因此不继承调用者的优先级。

选定目标线程后，[binder_transaction_priority](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 再按服务节点的设置修正：

```c
if (!node->inherit_rt && is_rt_policy(desired.sched_policy)) {
    desired.prio = NICE_TO_PRIO(0);
    desired.sched_policy = SCHED_NORMAL;
}

if (node_prio.prio < desired.prio ||
```

![目标线程优先级的计算步骤](/img/bill/tutorials/binder/priority.svg)
{: .diagram}

第一个判断说明，实时优先级默认不会传递。调用者是 `SCHED_FIFO` 线程，服务端线程也只得到普通优先级，除非服务对象明确允许。第二个判断保证结果不低于节点设置的下限。内核中 `prio` 的数值越小，优先级越高。

没有空闲线程时，事务先进入 `proc->todo`，此时还不知道由谁执行，优先级在线程取出事务时设置。

### 5.3 服务端的设置

节点的两个属性来自 [BBinder::setMinSchedulerPolicy](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/Binder.cpp) 和 [BBinder::setInheritRt](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/Binder.cpp)，在对象第一次跨进程传递时写入 `flat_binder_object.flags`。驱动只在创建 `binder_node` 时读取，所以必须在传递之前调用，否则触发 `LOG_ALWAYS_FATAL`。

AudioFlinger 的音轨接口就使用了这两项设置，见 [TrackHandle](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/av/services/audioflinger/Tracks.cpp)：

```cpp
setMinSchedulerPolicy(SCHED_NORMAL, ANDROID_PRIORITY_AUDIO);
setInheritRt(true);
```

音频回调线程可能是实时线程，它调用 `start()` 等接口时，服务端线程需要保持相同的级别。

### 5.4 恢复

设置之前，驱动把线程原来的策略和优先级存入 `t->saved_priority`，同步事务在发送回复后恢复。嵌套调用时，每个事务保存各自的值，逐层恢复。

## 6. 引用计数

### 6.1 逐级计数

服务端的 `BBinder` 是进程内的 C++ 对象，销毁时机由 `sp<>` 强引用计数决定。客户端在另一个进程，无法直接增加这个计数，由驱动代为维护：

| 计数 | 位置 | 含义 |
|---|---|---|
| `binder_ref.data.strong` | 驱动，每个客户端进程一份 | 该进程对 handle 的引用次数 |
| `binder_node.internal_strong_refs` | 驱动，每个服务对象一份 | 持有强引用的 `binder_ref` 数量 |
| `BBinder` 的强引用计数 | 服务进程 | 进程内的引用，加上驱动代持的一次 |

只有从 0 变为 1 或从 1 变为 0 时，才向上一级传递，见 [binder_inc_ref_olocked](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c)：

```c
if (ref->data.strong == 0) {
    ret = binder_inc_node(ref->node, 1, 1, target_list);
    if (ret)
        return ret;
}
ref->data.strong++;
```

因此无论有多少个客户端、每个客户端引用多少次，驱动在服务端只占用一次强引用。

### 6.2 传递过程

![服务对象的引用计数从建立到释放](/img/bill/tutorials/binder/refcount.svg)
{: .diagram}

服务进程把 `BBinder` 写入 `Parcel` 发给客户端时，[binder_translate_binder](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 创建节点和引用，把对象指针替换为 handle，并在发送方线程的队列中放入一项节点工作。发送方随后读到 `BR_INCREFS` 和 `BR_ACQUIRE`，对 `BBinder` 执行 `incStrong()`。

即使服务端代码不再持有这个对象，只要客户端还有引用，它就不会被销毁。最后一个客户端释放引用后，服务端收到 `BR_RELEASE`，减去这一次计数。

减少计数没有在收到命令时立即执行，而是先放入 `mPendingStrongDerefs`，由 `processPendingDerefs()` 在处理完当前命令后统一执行。对象的析构函数可能再次发起 Binder 调用，延后处理可以避免在命令解析过程中重入。

### 6.3 常见的泄漏

Java 服务对象被 `JavaBBinder` 以全局引用持有。客户端进程没有释放代理，服务端的 Java 对象就不能回收。典型情况是客户端反复注册回调而不注销，此时被泄漏的是客户端进程中的回调对象，持有引用的是系统服务。

## 7. 进程死亡

进程退出时，内核关闭它打开的 `/dev/binder`，驱动在 [binder_deferred_release](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 中清理。无论进程是正常退出、崩溃还是被强制结束，都会经过这里，所以死亡通知不依赖对方主动发送。

对该进程的每个服务节点，[binder_node_release](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 执行：

```c
node->proc = NULL;
// ...
hlist_for_each_entry(ref, &node->refs, node_entry) {
    // ...
    if (!ref->death) {
        // ...
        continue;
    }
    // ...
    ref->death->work.type = BINDER_WORK_DEAD_BINDER;
    binder_enqueue_work_ilocked(&ref->death->work,
                    &ref->proc->todo);
```

`ref->death` 非空，说明客户端调用过 `linkToDeath()`。客户端的某个 Binder 线程读到 `BR_DEAD_BINDER`，调用 `BpBinder::sendObituary()`，逐个通知接收者。

- 通知送到 `proc->todo`，由客户端进程的 Binder 线程执行，不在主线程。没有线程在等待进程级工作时，通知不会被及时处理。
- `node->proc` 变为空，之后对它的调用返回 `BR_DEAD_REPLY`，不再进入队列。
- 节点本身暂不释放，移到 `binder_dead_nodes`，直到所有客户端释放引用。

## 8. 进程冻结

缓存进程会被冻结，原因见[进程生命周期](/android/apps/lifecycle-and-lmkd/)第 4 节。冻结的进程不能执行代码，必须先保证没有正在进行的事务，否则调用者会一直等待。

[binder_ioctl_freeze](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c) 先设置 `is_frozen` 阻止新的同步事务，再等待已有事务结束：

```c
if (info->timeout_ms > 0)
    ret = wait_event_interruptible_timeout(
        target_proc->freeze_wait,
        (!target_proc->outstanding_txns),
        msecs_to_jiffies(info->timeout_ms));
```

之后仍有未完成的事务，返回 `-EAGAIN` 并撤销冻结状态，由上层稍后重试。

冻结期间到达的事务按类型处理，见 [binder_proc_transaction](https://android.googlesource.com/kernel/common/+/e7bfa0cef142bfc8d0d7da32134301e3d6f80098/drivers/android/binder.c)：

| 事务 | 处理 | 调用者得到 |
|---|---|---|
| 同步 | 拒绝 | `BR_FROZEN_REPLY` |
| oneway | 正常排队，解冻后执行 | `BR_TRANSACTION_PENDING_FROZEN` |

oneway 在冻结期间持续堆积，会耗尽异步配额。对“只有最新值有意义”的事务，发送方可以加上 `TF_UPDATE_TXN`，驱动用新事务替换 `async_todo` 中同一节点、同一编号的旧事务，并释放旧事务的缓冲区。

## 9. 观察

需要 root，并且内核挂载了 debugfs 或 binderfs。节点内容由驱动中的格式字符串决定：

| 内容 | 含义 |
|---|---|
| `free async space` | 剩余的 oneway 配额，持续下降说明在堆积 |
| `ready threads` | 空闲的 Binder 线程数，长期为 0 说明线程不足 |
| `buffer ... active` | 事务仍在处理 |
| `buffer ... delivered` | 事务已处理完，用户态还没有释放缓冲区 |
| `elapsed ... ms` | 事务已经存在的时间 |

`delivered` 数量持续增加，说明接收方没有释放 `Parcel`。

本文的结论来自阅读源码，尚未附真机输出。

## 10. 小结

| 机制 | 关键点 |
|---|---|
| 分配 | 最佳适配，要求地址连续，碎片会导致失败 |
| 物理页 | 释放后先缓存，内存紧张时才归还 |
| oneway | 配额是计数；释放缓冲区时才取出下一个 |
| 优先级 | 同步调用继承，实时策略默认不传递 |
| 引用计数 | 逐级汇总，驱动在服务端只占一次强引用 |
| 死亡 | 由关闭设备文件触发，不依赖对方发送 |
| 冻结 | 同步事务被拒绝，oneway 排队 |

## 11. 参考

- [Binder 通信流程](/android/binder/trace-a-call/)
- [Binder 问题排查](/android/binder/troubleshooting/)
- [Binder 驱动简析](/2019/07/02/binder-driver-analyze/)（2019 年，基于 Linux 4.9）
