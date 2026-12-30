---
title: "JNI 调用机制"
summary: 分析库的加载、方法的静态与动态注册、线程状态切换，以及引用管理和常见错误。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - JNI
---

## 1. 背景

框架中大量 Java 类只有一层封装，真正的工作在 C++ 完成，例如 `MessageQueue`、`BinderProxy` 和 `AudioTrack`。两种语言通过 JNI（Java Native Interface）连接。

本文分析 `System.loadLibrary()` 之后发生了什么、`native` 方法怎样找到 C++ 函数、调用时线程状态如何变化，以及引用的有效范围。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| 库的加载与符号查找 | `art/runtime/jni/java_vm_ext.cc` |
| JNI 函数的实现 | `art/runtime/jni/jni_internal.cc` |
| 首次调用时的查找 | `art/runtime/entrypoints/jni/jni_entrypoints.cc` |
| 框架的注册 | `frameworks/base/core/jni/AndroidRuntime.cpp` |

## 2. 整体流程

![从 loadLibrary 到首次调用 native 方法](/img/bill/tutorials/jni/load-and-call.svg)
{: .diagram}

三个基本概念：

| 名称 | 范围 | 说明 |
|---|---|---|
| `JavaVM` | 每个进程一个 | 可以跨线程保存和使用 |
| `JNIEnv` | 每个线程一个 | 函数表，不能传给其他线程 |
| `jobject` 等 | 见第 6 节 | 对 Java 对象的引用，不是对象地址 |

## 3. 加载动态库

`System.loadLibrary("demo")` 按规则拼出 `libdemo.so`，进入 [JavaVMExt::LoadNativeLibrary](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:art/runtime/jni/java_vm_ext.cc)。同一个库已经由同一个 ClassLoader 加载过时直接返回，否则打开它：

```cpp
void* handle = android::OpenNativeLibrary(
    env,
    runtime_->GetTargetSdkVersion(),
    path_str,
    class_loader,
```

`OpenNativeLibrary()` 传入了 `class_loader`，因为每个应用的 ClassLoader 对应一个链接器命名空间。应用只能加载自己的库和公开的 NDK 库，直接 `dlopen()` 系统私有库会失败。

随后查找并调用 `JNI_OnLoad`：

```cpp
void* sym = library->FindSymbol("JNI_OnLoad", nullptr, android::kJNICallTypeRegular);
// ...
JNI_OnLoadFn jni_on_load = reinterpret_cast<JNI_OnLoadFn>(sym);
int version = (*jni_on_load)(this, nullptr);
```

`JNI_OnLoad` 可以没有。如果有，必须返回支持的 JNI 版本号，返回 `JNI_ERR` 或无效版本都会使加载失败。

## 4. 方法注册

### 4.1 静态注册

不调用注册函数时，ART 在首次调用时按名字查找。规则是 `Java_` 加包名、类名、方法名，点号换成下划线，名称中原有的下划线写成 `_1`：

```text
xyz.billcong.Demo.add  →  Java_xyz_billcong_Demo_add
```

[FindNativeMethodInternal](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:art/runtime/jni/java_vm_ext.cc) 遍历已加载的库，先找短名，再找带参数签名的长名：

```cpp
void* fn = library->FindSymbol(jni_short_name, arg_shorty, jni_call_type);
if (fn == nullptr) {
  fn = library->FindSymbol(jni_long_name, arg_shorty, jni_call_type);
}
```

它只搜索由相同 ClassLoader 加载的库。都找不到时，[artFindNativeMethodRunnable](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:art/runtime/entrypoints/jni/jni_entrypoints.cc) 抛出 `UnsatisfiedLinkError`：

```cpp
native_code = vm->FindCodeForNativeMethod(method, &error_msg, /*can_suspend=*/ true);
if (native_code == nullptr) {
  LOG(ERROR) << error_msg;
  self->ThrowNewException("Ljava/lang/UnsatisfiedLinkError;", error_msg.c_str());
  return nullptr;
}
```

找到后会登记到方法上，后续调用一般不再查找。

### 4.2 动态注册

框架代码普遍使用动态注册：准备一张表，调用 `RegisterNatives()` 一次性登记。以 `MessageQueue` 的注册表 [gMessageQueueMethods](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/android_os_MessageQueue.cpp) 为例：

```cpp
{"nativePollOnce", "(JI)V", (void*)android_os_MessageQueue_nativePollOnce},
{"nativeWake", "(J)V", (void*)android_os_MessageQueue_nativeWake},
```

Zygote 启动虚拟机时，[AndroidRuntime::startReg](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/AndroidRuntime.cpp) 执行 `gRegJNI` 数组里的所有注册函数，因此 App 进程 `fork()` 出来时，框架的 native 方法已经可用。

| | 静态注册 | 动态注册 |
|---|---|---|
| 绑定时机 | 首次调用 | 调用 `RegisterNatives()` 时 |
| 函数名 | 固定格式 | 任意 |
| 签名写错 | 参数错乱或首次调用失败 | 注册时立即报错 |
| 混淆 | 类名、方法名不能改 | 同样需要保留，表中仍是字符串 |

### 4.3 签名

| Java 类型 | 签名 |
|---|---|
| `int`、`long`、`boolean` | `I`、`J`、`Z` |
| `byte[]` | `[B` |
| `String` | `Ljava/lang/String;` |
| `long f(int, String)` | `(ILjava/lang/String;)J` |

`long` 是 `J`、`boolean` 是 `Z`，写错会得到 `NoSuchMethodError`。可以用 `javap -s` 直接输出签名。

## 5. 一次调用的开销

Java 调用 native 方法时，ART 需要转换参数、建立引用表，并切换线程状态，见 [artJniMethodStart](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:art/runtime/entrypoints/quick/quick_jni_entrypoints.cc)：

```cpp
// Transition out of runnable.
self->TransitionFromRunnableToSuspended(ThreadState::kNative);
```

![普通 native 方法调用前后的线程状态](/img/bill/tutorials/jni/thread-state.svg)
{: .diagram}

处于 `kNative` 状态的线程不会直接访问 Java 堆，GC 不必等它。所以 native 代码可以长时间执行或阻塞，不影响垃圾回收。返回 Java、或者通过 `JNIEnv` 访问对象时，线程要先回到可运行状态，此时如果 GC 要求暂停就会等待。

对于执行时间极短的方法，这两次切换占比不小，于是有两个注解：

| 注解 | 省略的步骤 | 限制 |
|---|---|---|
| `@FastNative` | 线程状态切换 | 执行期间会推迟 GC，不能阻塞 |
| `@CriticalNative` | 状态切换、`JNIEnv` 和 `jclass` 参数 | 只能是静态方法，参数和返回值只能是基本类型 |

[Trace.nativeTraceEnd](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/os/Trace.java) 等跟踪函数就使用了这两种注解。

## 6. 引用

native 代码拿到的 `jobject` 是引用表中的句柄。GC 移动对象时更新表项，句柄保持不变。

| 类型 | 有效范围 | 创建 | 释放 |
|---|---|---|---|
| 局部引用 | 当前线程，到 native 方法返回 | JNI 函数的返回值、方法参数 | 自动，或 `DeleteLocalRef` |
| 全局引用 | 直到主动删除 | `NewGlobalRef` | `DeleteGlobalRef` |
| 弱全局引用 | 直到主动删除，不阻止回收 | `NewWeakGlobalRef` | `DeleteWeakGlobalRef` |

全局引用有数量上限，见 [kGlobalsMax](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:art/runtime/jni/java_vm_ext.cc)：

```cpp
static constexpr size_t kGlobalsMax = 51200;
```

由此产生两类常见错误：

1. 把局部引用保存到全局变量，下次调用时使用。它已经失效，开启 CheckJNI 时会直接终止进程。
2. 只创建不删除全局引用，数量超过上限后进程终止，日志中有 `global reference table overflow`。

在循环中创建大量局部引用时，也应及时 `DeleteLocalRef()`，不要等方法返回。

## 7. 在 native 线程中调用 Java

用 `pthread_create()` 创建的线程没有 `JNIEnv`，需要先附加到虚拟机：

```cpp
// 示意代码
JNIEnv* env = nullptr;
gVm->AttachCurrentThread(&env, nullptr);
env->CallVoidMethod(gCallback, gOnEvent);
gVm->DetachCurrentThread();
```

线程退出前必须 `DetachCurrentThread()`，否则 ART 会终止进程。

在这种线程上调用 `FindClass()` 查找应用类通常会失败。[FindClass](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:art/runtime/jni/jni_internal.cc) 根据调用栈上的 Java 方法确定 ClassLoader，而新附加的线程没有 Java 栈帧，只能使用系统的 ClassLoader。常用做法是在 `JNI_OnLoad` 中查好类，保存为全局引用。

## 8. 异常

native 代码调用 Java 方法后，如果 Java 抛出异常，C++ 不会自动跳转，异常处于挂起状态。此时继续调用大多数 JNI 函数属于错误用法。每次 `CallXxxMethod()` 后应检查：

```cpp
// 示意代码
env->CallVoidMethod(obj, method);
if (env->ExceptionCheck()) {
    return;  // 返回 Java 后异常继续抛出
}
```

调试时可以打开 CheckJNI，它会检查线程、引用和异常状态。可调试的应用默认开启，也可以用 `adb shell setprop debug.checkjni 1` 对之后启动的应用生效。

## 9. 小结

- `loadLibrary` 打开库并执行 `JNI_OnLoad`，库的可见范围由 ClassLoader 决定。
- 静态注册按名字延迟查找，动态注册用表一次登记，框架主要使用后者。
- 进入普通 native 方法时线程离开可运行状态，GC 不必等待它。
- 局部引用在方法返回后失效，需要长期保存时使用全局引用并负责释放。

## 10. 参考

- [JNI 示例](/2019/02/22/android-jni-demo/)：2019 年的旧文，介绍创建工程的步骤。
- [JNI 提示](https://developer.android.com/training/articles/perf-jni)
