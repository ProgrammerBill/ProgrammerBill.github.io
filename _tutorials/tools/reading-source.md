---
title: "查找与阅读 AOSP 源码"
summary: 在线搜索、按版本定位、只下载需要的仓库，以及从 API 追到实现的方法。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 源码阅读
---

## 1. 背景

[上一篇](/android/tools/architecture/)介绍了系统的分层和目录。本文说明怎样找到一段代码、确认它的版本和所在进程，并以 `Toast.show()` 为例，从公开 API 追到系统服务。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| Toast 客户端 | `frameworks/base/core/java/android/widget/Toast.java` |
| 通知服务 | `frameworks/base/services/core/java/com/android/server/notification/NotificationManagerService.java` |
| JNI 注册 | `frameworks/base/core/jni/android_os_MessageQueue.cpp` |

## 2. 在线阅读

三个网站各有用途：

| 网站 | 适合 |
|---|---|
| [cs.android.com](https://cs.android.com) | 搜索、跳转定义、查找引用 |
| [android.googlesource.com](https://android.googlesource.com) | 查看任意标签的原始文件和提交记录 |
| [source.android.com](https://source.android.com) | 官方架构文档 |

日常阅读以 cs.android.com 为主。常用的搜索语法：

| 语法 | 作用 |
|---|---|
| `file:ActivityThread.java` | 按路径过滤 |
| `class:Looper` | 按类名搜索 |
| `function:handleBindApplication` | 按函数名搜索 |
| `lang:aidl IActivityManager` | 按语言过滤 |
| `-file:test` | 排除测试代码 |

多个条件用空格连接，表示同时满足。

## 3. 固定版本

### 3.1 为什么要固定

默认打开的是开发分支，内容每天变化，行号、函数名甚至文件位置都可能与手机上的系统不同。先确定设备版本：

```sh
adb shell getprop ro.build.version.release   # Android 版本
adb shell getprop ro.build.version.sdk       # API 级别
adb shell uname -r                           # 内核版本
```

再到[标签列表](https://source.android.com/docs/setup/reference/build-numbers)中选择对应的标签。本系列固定使用 `android-16.0.0_r4`，标签可以直接写进网址：

```text
https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:<文件路径>
```

### 3.2 内核单独对应

平台标签不包含内核。`uname -r` 输出中的 `6.12`、`android16` 等字段对应 `kernel/common` 的分支名，例如 `android16-6.12`。厂商内核在通用内核之上还有改动，设备行为不一致时应以厂商公布的源码为准。

## 4. 下载需要的部分

完整的 AOSP 源码需要数百 GB 磁盘空间，只读代码不必全部下载。Git 的部分克隆可以只取某个仓库的几个目录：

```sh
git clone --depth 1 --filter=blob:none --sparse \
    -b android-16.0.0_r4 \
    https://android.googlesource.com/platform/frameworks/native
cd native
git sparse-checkout set libs/binder services/surfaceflinger
```

三个参数分别表示只取一个提交、按需下载文件内容、只检出指定目录。写作本系列时，用这种方式下载了 8 个仓库的相关目录，工作区和 Git 数据合计约 400 MB。

本地代码配合 `rg` 搜索：

```sh
rg -n "nativePollOnce" -g '*.{java,cpp}'
rg -l "class NotificationManagerService"
```

## 5. 从 API 追到实现

![从公开 API 追到系统服务的四个步骤](/img/bill/tutorials/tools/trace-method.svg)
{: .diagram}

### 5.1 找到跨进程的位置

[Toast.show](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/widget/Toast.java) 中取得服务对象并调用它：

```java
INotificationManager service = getService();
String pkg = mContext.getOpPackageName();
TN tn = mTN;
```

`INotificationManager` 以 `I` 开头，由同名的 `.aidl` 文件生成，说明后续是一次 Binder 调用。类名以 `I` 开头、方法声明 `throws RemoteException`、对象来自 `ServiceManager.getService()`，都是跨进程的标志。

### 5.2 找到服务端

AIDL 会为 `INotificationManager` 生成抽象类 `INotificationManager.Stub`，服务端必须继承它。所以搜索下面的字符串，就能找到实现：

```text
"INotificationManager.Stub"
```

结果指向 [NotificationManagerService](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/notification/NotificationManagerService.java)：

```java
final IBinder mService = new INotificationManager.Stub() {
```

客户端调用的方法名，在这个匿名类中能找到同名实现。

C++ 的 AIDL 接口搜索 `BnXxx`（服务端基类），例如 `BnAudioFlingerService`。HAL 接口同样如此。

### 5.3 确认所在进程

可以从两个方向确认：

1. 看谁创建了它。Java 系统服务大多由 `SystemServer` 启动，运行在 `system_server`。Native 服务查看对应的 `.rc` 文件，`service` 一行写明可执行文件。
2. 在设备上查询。`dumpsys --pid <服务名>` 输出提供服务的进程号，再用 `ps -p` 查看进程名：

```sh
adb shell dumpsys --pid notification
adb shell ps -p <上一步的进程号>
```

## 6. 从 Java 追到 C++

遇到 `native` 方法时，框架代码大多用动态注册，C++ 函数名和 Java 方法名没有固定对应关系。按类名找 JNI 文件更可靠：`android.os.MessageQueue` 对应 `android_os_MessageQueue.cpp`，文件末尾的 [gMessageQueueMethods](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/android_os_MessageQueue.cpp) 列出全部对应关系：

```cpp
{"nativePollOnce", "(JI)V", (void*)android_os_MessageQueue_nativePollOnce},
{"nativeWake", "(J)V", (void*)android_os_MessageQueue_nativeWake},
```

第二列是方法签名，`(JI)V` 表示参数为 `long` 和 `int`，返回 `void`。

Java 对象里常有名为 `mPtr`、`mNativePtr` 的 `long` 字段，保存的是 C++ 对象地址。看到它被传进 native 方法，就可以到 C++ 侧找 `reinterpret_cast`，确认对应的类：

```cpp
NativeMessageQueue* nativeMessageQueue = reinterpret_cast<NativeMessageQueue*>(ptr);
```

## 7. 阅读时的取舍

系统源码的单个文件经常有上万行，从头读到尾效率很低。下面几种做法比较实用：

- **先确定一条主线。** 只追一个具体操作，比如“一次触摸如何到达 `onTouchEvent()`”，其余分支先跳过。
- **先跳过防御代码。** 参数校验、日志、特性开关可以第二遍再看。
- **关注线程切换。** `Handler.post()`、`sendMessage()`、条件变量的等待和唤醒会让调用栈断开，需要到另一端继续找。
- **关注 Flags。** Android 16 中有大量 `Flags.xxx()` 判断，同一标签在不同设备上可能走不同分支，读到时应把条件记下来。
- **用 `git log` 或 blame 查原因。** 看不懂某行代码存在的理由时，提交说明通常比代码本身更清楚。

追踪过程建议记成一张表，每行写“文件、函数、进程、线程”，跨进程和跨线程的位置单独标出。本系列的通路图就是按这种方式整理的。

## 8. 小结

- 用 cs.android.com 搜索，用标签固定版本，内核按 `uname -r` 单独对应。
- 部分克隆可以只下载几个目录，不需要整套源码。
- 看到 `IXxx` 就搜索 `IXxx.Stub` 或 `BnXxx`，可以从客户端跳到服务端。
- `native` 方法按类名找到 JNI 文件，再查注册表。

## 9. 参考

- [Code Search 语法说明](https://developers.google.com/code-search/reference)
- [AOSP 源码下载](https://source.android.com/docs/setup/download)
- [Binder 通信流程](/android/binder/trace-a-call/)
