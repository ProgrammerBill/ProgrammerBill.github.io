---
title: "PMS 与应用安装"
summary: PackageManagerService 保存什么、一次安装经过哪些步骤，以及 Intent 如何匹配到组件。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 应用管理
---

## 1. 背景

系统启动 Activity 之前，要知道应用是否安装、清单里声明了哪些组件、拥有哪些权限。这些信息由 PackageManagerService（PMS）管理。

本文分析 PMS 保存的数据、一次 APK 安装的过程，以及 `Intent` 的匹配。

涉及的主要源文件（目录 `frameworks/base/services/core/java/com/android/server/pm/`）：

| 内容 | 文件 |
|---|---|
| 服务入口 | `PackageManagerService.java` |
| 安装会话 | `PackageInstallerSession.java`、`InstallingSession.java` |
| 安装步骤 | `InstallPackageHelper.java`、`ReconcilePackageUtils.java` |
| 持久化 | `Settings.java` |
| 查询 | `ComputerEngine.java` |

## 2. PMS 保存的数据

![PMS 的内存数据、磁盘文件和使用者](/img/bill/tutorials/apps/pms-structure.svg)
{: .diagram}

| 数据 | 来源 | 用途 |
|---|---|---|
| 已解析的清单 | APK 中的 `AndroidManifest.xml` | 组件信息、`Intent` 匹配 |
| 安装状态 | `/data/system/packages.xml` | UID、签名、安装来源、路径 |
| 每用户状态 | `/data/system/users/<用户>/` | 停用、隐藏、停止状态 |

文件名定义在 [Settings](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/pm/Settings.java)：

```java
mSettingsFilename = new File(mSystemDir, "packages.xml");
// ...
mPackageListFilename = new File(mSystemDir, "packages.list");
```

`packages.list` 是精简的文本列表，供不方便使用 Binder 的 Native 程序读取包名与 UID 的对应关系。

### 2.1 开机扫描

PMS 启动时先扫描系统分区的应用，再扫描 `/data/app`，见 [initNonSystemApps](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/pm/InitAppsHelper.java)：

```java
scanDirTracedLI(mPm.getAppInstallDir(), 0,
```

扫描结果与 `packages.xml` 的记录核对，两边不一致时以规则修正，例如删除文件已丢失的应用。解析结果有缓存，系统未升级时不必重新解析每个 APK。

### 2.2 UID

每个应用在安装时分配一个 UID，从 10000 开始，见 [registerAppIdLPw](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/pm/Settings.java)：

```java
if (p.getAppId() == 0 || forceNew) {
    // Assign new user ID
    p.setAppId(mAppIds.acquireAndRegisterNewAppId(p));
```

UID 是应用沙箱的基础。私有目录 `/data/user/0/<包名>` 归该 UID 所有，内核据此阻止其他应用访问。Binder 调用中系统服务检查的也是这个 UID。更新应用时 UID 保持不变。

## 3. 安装流程

### 3.1 整体过程

![APK 安装的完整流程](/img/bill/tutorials/apps/install-flow.svg)
{: .diagram}

所有安装方式，包括应用商店、文件管理器和 `adb install`，最终都使用 `PackageInstaller` 会话。

### 3.2 写入会话

安装方创建会话，把 APK 写入 PMS 准备的临时目录，然后调用 `commit()`。使用会话有两个好处：可以边下载边写入，写入中断不影响已安装的版本；一个应用的多个 split APK 可以作为整体提交。

[commit](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/pm/PackageInstallerSession.java) 之后内容不能再修改。没有静默安装权限的安装方，此时需要用户在系统界面确认。

### 3.3 校验与安装

校验完成后由 [InstallingSession](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/pm/InstallingSession.java) 转到 PMS 的后台线程处理：

```java
// Queue up an async operation since the package installation may take a little while.
mPm.mHandler.post(() -> processInstallRequests(
        mRet == PackageManager.INSTALL_SUCCEEDED /* success */,
        Collections.singletonList(installRequest)));
```

核心步骤在 [InstallPackageHelper](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/pm/InstallPackageHelper.java) 中：

```java
if (prepareInstallPackages(requests)
        && scanInstallPackages(requests, createdAppId, versionInfos)) {
    List<ReconciledPackage> reconciledPackages =
            reconcileInstallPackages(requests, versionInfos);
    // ...
    if (renameAndUpdatePaths(requests)) {
        // rename before dexopt because art will encoded the path in the odex/vdex file
        pendingForDexopt = true;
        // ...
        prepPerformDexoptIfNeeded(reconciledPackages, actionsAfterDexopt);
    }
}
```

| 步骤 | 工作 | 失败的常见原因 |
|---|---|---|
| Prepare | 解析 APK，检查签名、版本、权限定义 | 清单错误、降级安装 |
| Scan | 生成新的包信息，分配 UID | 与系统中已有的包或共享用户冲突 |
| Reconcile | 与已安装的包核对签名、共享库 | 签名不一致 |
| Rename | 临时目录改名为最终路径 | 空间不足 |
| Dexopt | 按需编译代码 | 编译失败一般不阻止安装 |
| Commit | 更新内存数据，写入 `packages.xml` | 正常情况下不会失败 |

ABI 不匹配（`INSTALL_FAILED_NO_MATCHING_ABIS`）通常更早，在安装会话解压 so 时就已报错。

Commit 之前的步骤都不改变当前状态，失败时直接丢弃。真正的切换集中在 `commitPackagesLocked()`，它持有 PMS 的锁执行，所以其他应用看到的要么是旧版本，要么是新版本。

更新正在运行的应用时，提交之前会先结束它的进程，并阻止它重新启动。

### 3.4 安装之后

提交后创建应用的数据目录，并发送广播：

- `ACTION_PACKAGE_ADDED`：新安装或更新。
- `ACTION_PACKAGE_REPLACED`：仅更新时发送。

桌面收到通知后显示图标。从 Android 8.0 起，大部分隐式广播不再发给清单中注册的接收者，应用不能依靠这种方式长期监听其他应用的安装。

## 4. 签名

更新时，新旧版本的签名必须满足兼容规则，否则拒绝安装。检查在 [ReconcilePackageUtils](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/pm/ReconcilePackageUtils.java) 中进行。

| 方案 | 引入版本 | 特点 |
|---|---|---|
| v1 | 最早 | 基于 JAR 签名，逐个文件校验 |
| v2 | Android 7.0 | 校验整个 APK，速度更快 |
| v3 | Android 9 | 支持更换签名密钥 |
| v4 | Android 11 | 配合增量安装，边传输边校验 |

签名证明的是“与已安装版本来自同一个开发者”，不证明内容安全。

## 5. Intent 匹配

启动 Activity 时，`ActivityStarter` 向 PMS 查询目标，入口为 [queryIntentActivitiesInternal](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/pm/ComputerEngine.java)。

- **显式 Intent**：指定了包名和类名，直接查找组件。
- **隐式 Intent**：按 action、category、data 与各应用声明的 `intent-filter` 匹配，有多个结果时按优先级排序，或让用户选择。

匹配还受两条规则限制：

1. 以 Android 12（API 31）及以上为目标版本的应用，声明了 `intent-filter` 的组件必须写明 `android:exported`。
2. 以 Android 11（API 30）及以上为目标版本的应用，默认看不到其他应用，需要在清单的 `<queries>` 中声明。查询结果为空时，先检查这一项。

## 6. 锁与快照

查询 PMS 的调用非常频繁，如果都等待安装过程持有的锁，会造成卡顿。PMS 为此准备了只读快照：查询使用 `Computer` 接口，多数情况下由快照对象应答，不需要 PMS 的主锁。数据改变后旧快照失效，下次查询时重新生成。

阅读代码时可以借助方法名后缀判断锁的要求：`LPr`、`LPw` 表示需要持有 `mLock` 进行读或写，`LI` 表示需要持有安装锁 `mInstallLock`。

## 7. 常用命令

```sh
adb shell pm list packages -f              # 包名与路径
adb shell pm path com.example.app
adb shell dumpsys package com.example.app  # 版本、UID、权限、组件
adb shell cmd package resolve-activity --brief \
    -a android.intent.action.VIEW -d https://example.com
adb install -r app.apk                     # 保留数据更新
```

安装失败时，错误码比提示文字更有用：

| 错误码 | 含义 |
|---|---|
| `INSTALL_FAILED_UPDATE_INCOMPATIBLE` | 与已安装版本签名不一致 |
| `INSTALL_FAILED_VERSION_DOWNGRADE` | 版本号低于已安装版本 |
| `INSTALL_FAILED_NO_MATCHING_ABIS` | 没有设备支持的 so |
| `INSTALL_PARSE_FAILED_NO_CERTIFICATES` | 缺少有效签名 |

用错误码在 PMS 目录中搜索，可以直接找到抛出它的条件。

## 8. 小结

- PMS 在内存中保存已解析的清单，安装状态持久化在 `packages.xml`。
- 安装经过准备、扫描、核对、改名、编译和提交，提交之前不影响已安装的版本。
- UID 在首次安装时分配，是沙箱和权限检查的基础。
- 隐式 `Intent` 由 PMS 匹配，结果受 `exported` 和包可见性限制。

## 9. 参考

- [应用签名](https://source.android.com/docs/security/features/apksigning)
- [包可见性](https://developer.android.com/training/package-visibility)
- [应用安装失败分析](/2019/08/14/app-install-failed/)：2019 年的旧文。
