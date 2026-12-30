---
title: "从 init 到 Zygote"
summary: 分析内核启动 init 之后的两个阶段、rc 文件的执行，以及 Zygote 的预加载和 fork。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 启动
---

## 1. 背景

按下电源键后，引导程序加载内核，内核完成初始化后启动第一个用户态进程 `init`。本文从这里开始，分析 `init` 怎样启动系统服务，以及 Zygote 怎样成为所有 App 进程的来源。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| init 程序 | `system/core/init/`：`main.cpp`、`first_stage_init.cpp`、`init.cpp`、`service.cpp` |
| 启动配置 | `system/core/rootdir/`：`init.rc`、`init.zygote64.rc` |
| Zygote 可执行文件 | `frameworks/base/cmds/app_process/app_main.cpp` |
| Zygote 的 Java 部分 | `frameworks/base/core/java/com/android/internal/os/`：`ZygoteInit.java`、`ZygoteServer.java` |

引导程序和内核自身的初始化不在本文范围内。

## 2. 整体流程

![从内核到 Zygote 的启动流程](/img/bill/tutorials/boot/init-flow.svg)
{: .diagram}

## 3. init 的三次执行

`init` 是同一个程序，启动过程中用不同参数执行多次，入口在 [main](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/core/init/main.cpp)：

```cpp
if (!strcmp(argv[1], "selinux_setup")) {
    return SetupSelinux(argv);
}

if (!strcmp(argv[1], "second_stage")) {
    return SecondStageMain(argc, argv);
}
// ...
return FirstStageMain(argc, argv);
```

| 阶段 | 工作 |
|---|---|
| 第一阶段 | 挂载 `/dev`、`/proc`、`/sys`，加载内核模块，挂载 `system`、`vendor` 等分区 |
| SELinux 设置 | 加载安全策略并切换到强制模式 |
| 第二阶段 | 启动属性服务，解析 `.rc` 文件，进入主循环 |

阶段之间通过 `execv()` 重新执行自己。加载 SELinux 策略之前，进程运行在 `kernel` 域；策略加载后重新执行，才能转换到 `init` 域，受策略约束。

## 4. 解析 rc 文件

### 4.1 文件来源

[LoadBootScripts](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/core/init/init.cpp) 按固定顺序加载各分区的配置：

```cpp
parser.ParseConfig("/system/etc/init/hw/init.rc");
if (!parser.ParseConfig("/system/etc/init")) {
    late_import_paths.emplace_back("/system/etc/init");
}
// ...
parser.ParseConfig("/system_ext/etc/init");
if (!parser.ParseConfig("/vendor/etc/init")) {
    late_import_paths.emplace_back("/vendor/etc/init");
}
```

各服务的 `.rc` 文件随可执行文件一起安装，例如 `/system/etc/init/surfaceflinger.rc`，不需要都写进 `init.rc`。

### 4.2 action 与 service

`.rc` 文件有两种主要结构：

```text
on zygote-start
    wait_for_prop odsign.verification.done 1
    start statsd
    start zygote
    start zygote_secondary
```

`on` 定义 action，触发条件满足时依次执行里面的命令。`service` 定义服务，只描述怎样启动，由 `start` 或 `class_start` 命令真正启动。

第二阶段依次放入触发事件，见 [SecondStageMain](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/core/init/init.cpp)：

```cpp
am.QueueEventTrigger("early-init");
// ...
am.QueueEventTrigger("init");
// ...
am.QueueEventTrigger("late-init");
```

`late-init` 在 `init.rc` 中继续触发挂载用户数据、`zygote-start`、`early-boot` 和 `boot` 等事件。

### 4.3 主循环

```cpp
while (true) {
    // ...
    if (!(prop_waiter_state.MightBeWaiting() || Service::is_exec_service_running())) {
        am.ExecuteOneCommand();
    // ...
    auto epoll_result = epoll.Wait(epoll_timeout);
```

`init` 每轮只执行一条命令，然后用 epoll 等待子进程退出、属性变化等事件。命令是串行的，某条命令阻塞会推迟后面的全部启动步骤，所以耗时工作应放进单独的服务。

### 4.4 启动与重启服务

[Service::Start](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/core/init/service.cpp) 创建子进程，设置 UID、权限和 SELinux 上下文，再执行目标程序。服务退出时 `init` 收到通知，除非声明了 `oneshot`，或者是被 `stop` 等命令主动停止的，否则会重新启动它。`disabled` 只表示不随 class 自动启动，用 `start` 启动之后同样会被重启。

## 5. 启动 Zygote

64 位设备的配置在 `init.zygote64.rc`：

```text
service zygote /system/bin/app_process64 -Xzygote /system/bin --zygote --start-system-server --socket-name=zygote
    class main
    priority -20
    user root
    group root readproc reserved_disk
    socket zygote stream 660 root system
    onrestart restart audioserver
    onrestart restart cameraserver
```

`onrestart` 说明了 Zygote 的地位：它重启时，`audioserver`、`cameraserver` 等也要跟着重启，因为它们保存的客户端都已失效。

`app_process64` 的 `main()` 解析参数后，启动虚拟机并进入 Java，见 [app_main.cpp 的 main](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/cmds/app_process/app_main.cpp)：

```cpp
runtime.start("com.android.internal.os.ZygoteInit", args, zygote);
```

[AndroidRuntime::start](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/AndroidRuntime.cpp) 完成三件事：`startVm()` 创建 ART 虚拟机，`startReg()` 注册框架的 JNI 方法，最后调用 `ZygoteInit.main()`。

## 6. 预加载

[ZygoteInit.preload](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/com/android/internal/os/ZygoteInit.java) 提前加载所有应用都会用到的内容：

```java
preloadClasses();
// ...
Resources.preloadResources();
// ...
nativePreloadAppProcessHALs();
// ...
maybePreloadGraphicsDriver();
// ...
preloadSharedLibraries();
preloadTextResources();
```

`fork()` 采用写时复制，子进程与 Zygote 共享这些内存页，只有被修改的页才单独复制。好处有两个：App 启动时不必重新加载框架类；多个进程共享同一份物理内存。

![Zygote 预加载的内存在各进程间共享](/img/bill/tutorials/boot/zygote-memory.svg)
{: .diagram}

预加载期间禁止创建线程，由 `ZygoteHooks.startZygoteNoThreadCreation()` 保证。`fork()` 只复制调用它的那个线程，如果其他线程正持有锁，子进程中的这把锁就永远不会释放。

## 7. 创建 system_server 并等待请求

预加载结束后，[ZygoteInit.main](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/com/android/internal/os/ZygoteInit.java) 先创建 `system_server`：

```java
zygoteServer = new ZygoteServer(isPrimaryZygote);

if (startSystemServer) {
    Runnable r = forkSystemServer(abiList, zygoteSocketName, zygoteServer);

    // {@code r == null} in the parent (zygote) process, and {@code r != null} in the
    // child (system_server) process.
    if (r != null) {
        r.run();
        return;
    }
```

`fork()` 之后父子进程都从这里继续执行。子进程得到 `Runnable`，运行 `SystemServer.main()`；Zygote 得到 `null`，继续进入 [runSelectLoop](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/com/android/internal/os/ZygoteServer.java) 等待请求：

```java
if (pollIndex == 0) {
    // Zygote server socket
    ZygoteConnection newPeer = acceptCommandPeer(abiList);
    peers.add(newPeer);
    socketFDs.add(newPeer.getFileDescriptor());
```

需要新进程时，`system_server` 通过 Unix Socket 发来 UID、包名等参数，[ZygoteConnection.processCommand](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/com/android/internal/os/ZygoteConnection.java) 创建子进程：

![system_server 请求 Zygote 创建 App 进程](/img/bill/tutorials/boot/fork-app.svg)
{: .diagram}

这里使用 Socket 而没有使用 Binder。Binder 依赖线程池，进程一旦有多个线程，`fork()` 就会遇到上一节所说的锁问题。子进程在 `nativeZygoteInit()` 中才启动自己的 Binder 线程池。

为减少 App 启动时的等待，Zygote 还可以提前创建一批空闲进程（USAP），是否启用由系统配置决定。

## 8. 观察启动过程

```sh
adb logcat -b events -d | grep boot_progress    # 各启动节点的时间
adb shell getprop | grep init.svc               # 各服务的状态
adb shell 'ps -A -o PID,PPID,NAME | grep -E "zygote|com\.android\."'
```

`boot_progress_preload_start` 和 `boot_progress_preload_end` 之差就是预加载耗时。第三条命令列出 Zygote 和系统应用，对照 `zygote64` 的 PID 与 App 进程的 PPID，两者相同。

## 9. 小结

- `init` 分为第一阶段、SELinux 设置和第二阶段，通过 `execv()` 重新执行自己。
- `.rc` 文件中的 action 由事件触发，命令在 `init` 主循环中依次执行。
- Zygote 启动虚拟机并预加载类和资源，子进程通过写时复制共享。
- Zygote 先创建 `system_server`，再通过 Socket 接收创建 App 进程的请求。

## 10. 参考

- [Android Init Language](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:system/core/init/README.md)
- [Zygote 简介](https://source.android.com/docs/core/runtime/zygote)
- [SystemServer 与系统服务](/android/boot/system-server/)
