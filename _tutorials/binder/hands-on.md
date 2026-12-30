---
title: "Binder 实验：用日志和 Perfetto 观察调用"
summary: 用一个双进程示例，确认调用跨越进程、找到执行线程，并比较同步与 oneway 的时间线。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - Binder
---

## 1. 背景

前两篇根据源码分析了 [Binder 的框架](/android/binder/overview/)和[一次调用的通路](/android/binder/trace-a-call/)。本文给出一个可以自己运行的示例，说明怎样用日志和 Perfetto 验证其中的结论。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 示例工程 | [examples/binder-demo](https://github.com/ProgrammerBill/ProgrammerBill.github.io/tree/master/examples/binder-demo) |
| 异常转换 | `frameworks/base/core/jni/android_util_Binder.cpp` |
| 死亡通知 | `frameworks/native/libs/binder/BpBinder.cpp` |

本文尚未附真机输出。“预期结果”根据示例代码和 AOSP 源码推导，用来和你自己设备上的输出对照；进程号和耗时会因设备而异。

## 2. 示例的结构

![示例 App 的两个进程和五个接口](/img/bill/tutorials/binder/demo-structure.svg)
{: .diagram}

Service 在清单中声明了 `android:process=":remote"`，运行在独立进程：

```kotlin
private val binder = object : IDemoService.Stub() {
    override fun getPid(): Int = handle("getPid") { Process.myPid() }
    override fun add(a: Int, b: Int): Int = handle("add") { a + b }
    override fun fireAndForget(seq: Int) = handle("fireAndForget#$seq") {
        SystemClock.sleep(500) // stand-in for slow work
        logCall("server", "fireAndForget#$seq done")
    }
    // ...
}
```

`handle()` 做两件事：打印进程号、线程名和 `getCallingPid()`，并用 `Trace.beginSection()` 标出服务端的执行区间。客户端在名为 `demo-client` 的线程上发起调用，同样带有日志和跟踪点。

编译、安装并启动：

```sh
cd examples/binder-demo
./gradlew installDebug
adb shell am start -n xyz.billcong.binderdemo/.MainActivity
adb logcat -s BinderDemo
```

需要 Android 11 及以上的设备，不需要 root。

## 3. 确认调用跨越了进程

点击“普通调用”，界面显示 `add(2, 3)` 的结果和服务端进程号。预期日志顺序：

| 顺序 | 输出者 | 内容 |
|---|---|---|
| 1 | 客户端进程，`demo-client` 线程 | `client ... add start` |
| 2 | 服务端进程，Binder 线程 | `server ... add callingPid=<客户端进程号>` |
| 3 | 服务端进程，Binder 线程 | `server ... getPid callingPid=<客户端进程号>` |
| 4 | 客户端进程，`demo-client` 线程 | `client ... add end` |

需要核对三点：

1. 两侧打印的 `pid` 不同，说明代码运行在两个进程。
2. 服务端的 `callingPid` 等于客户端的 `pid`，这个值由驱动填写。
3. 服务端线程名形如 `binder:<pid>_<序号>`，说明没有运行在主线程。

再用系统命令核对进程名：

```sh
adb shell ps -A -o PID,NAME | grep binderdemo
adb shell dumpsys activity services xyz.billcong.binderdemo
```

第一条应列出 `xyz.billcong.binderdemo` 和 `xyz.billcong.binderdemo:remote` 两个进程。第二条的 `app=` 显示 Service 所在进程，`ConnectionRecord` 显示绑定关系。

作为对照，删除清单里的 `android:process` 后重新安装，两侧的 `pid` 会相同，线程名变成 `demo-client`。此时 `asInterface()` 直接返回本地对象，调用不经过驱动。

## 4. 在 Perfetto 中查看

### 4.1 抓取

```sh
adb shell perfetto -o /data/misc/perfetto-traces/binder.perfetto-trace \
    -t 10s -b 64mb --app xyz.billcong.binderdemo \
    sched freq binder_driver am
adb pull /data/misc/perfetto-traces/binder.perfetto-trace
```

命令运行的 10 秒内，依次点击“普通调用”和“oneway 调用”，然后在 [ui.perfetto.dev](https://ui.perfetto.dev) 打开文件。

### 4.2 同步调用

![同步调用在两个进程上的时间关系](/img/bill/tutorials/binder/demo-sync.svg)
{: .diagram}

搜索 `client:add` 定位客户端线程，预期看到：

- `demo-client` 上的 `client:add` 切片覆盖整个调用过程。
- 它的内部有驱动产生的 `binder transaction` 切片，期间线程处于 Sleeping 状态。
- 服务端某个 Binder 线程上有 `binder reply` 切片，内部是 `server:add`。
- 点击 `binder transaction`，界面用箭头连到对端的 `binder reply`。

`client:add` 内会有两个 `binder transaction`，分别对应 `add()` 和 `getPid()`。取其中一个与它对应的 `binder reply` 相比，长度之差就是传输和调度的开销，而不是 `add()` 的执行时间。

### 4.3 oneway 调用

`fireAndForget()` 在服务端睡眠 500 ms。快速点击两次“oneway 调用”，预期看到：

![两次 oneway 调用的时间关系](/img/bill/tutorials/binder/demo-oneway.svg)
{: .diagram}

| 观察点 | 同步 | oneway |
|---|---|---|
| 客户端切片 | 覆盖服务端执行时间 | 服务端开始执行前后就已结束 |
| 服务端的 `callingPid` | 客户端进程号 | 0 |
| 连续两次调用 | 可由不同线程并行处理 | 第二次等第一次完成后才开始 |

第三行对应驱动中的 `async_todo` 队列：同一个 Binder 对象上的 oneway 事务依次执行。即使线程池空闲，两个 `server:fireAndForget` 切片也不会重叠。

## 5. 两种失败

### 5.1 数据过大

“发送 2 MB 数据”按钮发送 2 MB 的数组，超过了服务端约 1 MB 的接收区。驱动分配缓冲区失败，返回 `BR_FAILED_REPLY`，再由 [signalExceptionForError](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/android_util_Binder.cpp) 转成异常：

```cpp
if (canThrowRemoteException && parcelSize > 200*1024) {
    // bona fide large payload
    exceptionToThrow = "android/os/TransactionTooLargeException";
    msg = base::StringPrintf("data parcel size %d bytes", parcelSize);
}
```

预期客户端得到 `TransactionTooLargeException`，消息中的字节数略大于 2 MB，多出的部分是接口描述符和长度字段。服务端没有任何日志，因为请求没有送达。

### 5.2 服务端进程死亡

“杀掉服务端”按钮依次注册死亡通知、让服务端杀死自己，然后用旧引用再次调用：

```kotlin
it.asBinder().linkToDeath({ died.countDown() }, 0)
it.killSelf()
died.await(5, TimeUnit.SECONDS)
"add(1, 1) = ${it.add(1, 1)}" // expected to throw: this reference is dead for good
```

预期抛出 `DeadObjectException`。原因在 [BpBinder::sendObituary](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/libs/binder/BpBinder.cpp)，它收到死亡通知后把代理标记为失效：

```cpp
mAlive = 0;
if (mObitsSent) return;
```

由于使用了 `BIND_AUTO_CREATE`，系统会重新启动 Service 并再次回调 `onServiceConnected()`。新的连接给出新的引用，旧引用不会恢复。

## 6. 自动化测试

工程包含一组仪器测试，把上面的结论写成断言：

| 测试 | 断言 |
|---|---|
| `service_runs_in_another_process` | 服务端进程号与当前进程不同 |
| `add_returns_sum` | `add(2, 3) == 5` |
| `oneway_returns_before_work_finishes` | 服务端睡眠 500 ms，客户端在 200 ms 内返回 |
| `large_payload_throws` | 抛出 `TransactionTooLargeException` |
| `call_after_kill_throws` | 抛出 `DeadObjectException` |

连接设备后运行：

```sh
./gradlew connectedAndroidTest
```

## 7. 小结

- 对照进程号、线程名和 `getCallingPid()`，可以确认调用跨越进程，并在 Binder 线程上执行。
- 在 Perfetto 中，同步调用的客户端切片覆盖服务端执行时间，oneway 不覆盖。
- 同一对象上的 oneway 调用依次执行，时间线上不会重叠。
- 旧引用在服务端死亡后永久失效，需要重新获取。

## 8. 参考

- [用 logcat、dumpsys 和 Perfetto 观察系统](/android/tools/observing/)
- [Binder 常见异常分析](/android/binder/troubleshooting/)
- [Perfetto 文档](https://perfetto.dev/docs/)
