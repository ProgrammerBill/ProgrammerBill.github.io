---
title: "WMS 与 View 的绘制"
summary: 窗口如何添加到系统，以及测量、布局、绘制三个阶段在 ViewRootImpl 中的执行过程。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - 窗口
---

## 1. 背景

App 里的按钮、文字是 View，系统管理的单位是窗口。一个 Activity 通常对应一个窗口，窗口内的 View 树由 App 自己绘制，窗口的位置、大小和层级由 WindowManagerService（WMS）决定。

本文分析窗口的添加过程，以及 View 树从请求更新到完成绘制的流程。

涉及的主要源文件：

| 内容 | 文件 |
|---|---|
| App 侧窗口管理 | `frameworks/base/core/java/android/view/ViewRootImpl.java` |
| 帧调度与硬件加速 | 同目录 `Choreographer.java`、`ThreadedRenderer.java` |
| 系统侧窗口管理 | `frameworks/base/services/core/java/com/android/server/wm/`：`WindowManagerService.java`、`WindowState.java` |

## 2. 整体结构

![App、WMS 和 SurfaceFlinger 中的对应对象](/img/bill/tutorials/window/structure.svg)
{: .diagram}

| 组件 | 负责 | 不负责 |
|---|---|---|
| App | 测量、布局和绘制自己的 View | 决定窗口位置 |
| WMS | 窗口的层级、大小、焦点、动画 | 绘制内容 |
| SurfaceFlinger | 把所有图层合成为一帧 | 理解窗口的含义 |

图形数据不经过 WMS。WMS 为窗口创建 Surface 并交给 App，之后 App 直接向 SurfaceFlinger 提交。

## 3. 窗口的层级

WMS 用一棵树管理窗口，节点都继承自 `WindowContainer`：

![WMS 的窗口层级树](/img/bill/tutorials/window/hierarchy.svg)
{: .diagram}

`ActivityRecord` 同时继承 `WindowToken`，这是 Activity 管理与窗口管理结合的位置。移动一个 `Task`，其中的所有窗口都随之移动，分屏和多窗口都以此为基础。

每个节点对应 SurfaceFlinger 中的一个图层，树的结构一致，因此动画只需修改上层节点。

## 4. 添加窗口

[启动过程](/android/app-launch/trace-a-launch/)的最后，`handleResumeActivity()` 调用 `WindowManager.addView()`，创建 `ViewRootImpl` 并执行 `setView()`。它做两件事：先调用 `requestLayout()` 安排第一次遍历，再请求 WMS 添加窗口：

```java
res = mWindowSession.addToDisplayAsUser(mWindow, mWindowAttributes,
```

WMS 在 [addWindow](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/WindowManagerService.java) 中检查权限和 token，创建 `WindowState`，并建立输入通道：

```java
final WindowState win = new WindowState(this, session, client, token, parentWindow,
// ...
    win.openInputChannel(outInputChannel);
```

常见的 `BadTokenException` 在这一步产生。Activity 已经销毁后再显示对话框，它的 token 已失效，WMS 拒绝添加。

此时还没有可以绘制的 Surface。Surface 在第一次遍历时通过 `relayoutWindow()` 取得。

## 5. 请求更新

### 5.1 requestLayout 与 invalidate

| 方法 | 含义 | 触发的阶段 |
|---|---|---|
| `requestLayout()` | 尺寸或位置可能改变 | 测量、布局，通常也会绘制 |
| `invalidate()` | 只有内容改变 | 绘制 |

两者都沿父节点向上传到 `ViewRootImpl`，见 [requestLayout](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/ViewRootImpl.java)：

```java
public void requestLayout() {
    if (!mHandlingLayoutInLayoutRequest) {
        checkThread();
        mLayoutRequested = true;
        scheduleTraversals();
    }
}
```

`checkThread()` 检查当前线程是否为创建 View 树的线程，不是则抛出 `CalledFromWrongThreadException`。限制的是“创建它的线程”，不一定是主线程，只是通常恰好是主线程。

在 `ViewRootImpl` 创建之前，例如 `onCreate()` 中，子线程修改 View 可能不会报错，因为还没有执行检查的对象。这不代表这样做是安全的。

### 5.2 等待 VSYNC

`scheduleTraversals()` 插入同步屏障，并向 `Choreographer` 登记回调，原理见 [Handler 与消息循环](/android/handler/message-loop/)。同一帧内多次调用只登记一次。

VSYNC 到来后，[Choreographer.doFrame](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/Choreographer.java) 按固定顺序执行回调：

```java
doCallbacks(Choreographer.CALLBACK_INPUT, frameIntervalNanos);
// ...
doCallbacks(Choreographer.CALLBACK_ANIMATION, frameIntervalNanos);
doCallbacks(Choreographer.CALLBACK_INSETS_ANIMATION, frameIntervalNanos);
// ...
doCallbacks(Choreographer.CALLBACK_TRAVERSAL, frameIntervalNanos);
```

先处理输入，再更新动画，最后遍历 View 树。这样输入和动画引起的变化能在同一帧画出来。

## 6. 一次遍历

[performTraversals](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/ViewRootImpl.java) 是核心，方法接近千行，主线如下：

![performTraversals 的执行过程](/img/bill/tutorials/window/traversal.svg)
{: .diagram}

### 6.1 测量

父 View 把约束传给子 View，子 View 返回需要的大小。约束用 `MeasureSpec` 表示，一个 `int` 同时包含模式和尺寸：

| 模式 | 含义 | 常见来源 |
|---|---|---|
| `EXACTLY` | 必须是这个大小 | 固定数值、`match_parent` |
| `AT_MOST` | 不能超过这个大小 | `wrap_content` |
| `UNSPECIFIED` | 没有限制 | 滚动容器测量子 View |

父 View 可能对子 View 测量多次，例如带权重的 `LinearLayout`。多层嵌套时测量次数会成倍增加，这是减少布局层级的原因之一。

### 6.2 与 WMS 协商

首次遍历或窗口大小变化时，App 通过 `relayoutWindow()` 告诉 WMS 期望的尺寸。WMS 根据屏幕、系统栏、多窗口状态计算最终结果，并在需要时创建 Surface，见 [WindowManagerService.relayoutWindow](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/services/core/java/com/android/server/wm/WindowManagerService.java)：

```java
result = createSurfaceControl(outSurfaceControl, result, win, winAnimator);
```

App 得到 `SurfaceControl` 后，在 `updateBlastSurfaceIfNeeded()` 中创建 `BLASTBufferQueue`，之后的图形缓冲区由它管理。

### 6.3 布局

`performLayout()` 从根节点开始调用 `layout()`，确定每个 View 的四条边。测量得到的是期望大小，布局才确定最终位置，所以应在布局完成后读取 `getWidth()`。

### 6.4 绘制

开启硬件加速时，[ThreadedRenderer.draw](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/ThreadedRenderer.java) 分两步：

```java
updateRootDisplayList(view, callbacks);
// ...
int syncResult = syncAndDrawFrame(frameInfo);
```

1. 主线程更新显示列表。`onDraw()` 中的 `canvas.drawXxx()` 只是记录命令，没有真正画出像素。
2. 主线程把显示列表同步给 RenderThread，由它执行 GPU 绘制。

每个 View 有自己的 `RenderNode`。只有调用过 `invalidate()` 的 View 重新执行 `onDraw()`，其余直接复用已有命令。平移、缩放、透明度动画只修改 `RenderNode` 的属性，不重新执行 `onDraw()`，这就是属性动画开销小的原因。

RenderThread 之后的过程见[一帧画面的渲染与合成流程](/android/surfaceflinger/trace-a-frame/)。

## 7. 焦点与输入

WMS 决定哪个窗口拥有焦点，按键发给焦点窗口。窗口的可触摸区域也由 WMS 写入图层，经 SurfaceFlinger 传给输入系统。

对话框、弹出菜单和 Toast 是独立的窗口，有自己的 `ViewRootImpl` 和 Surface。它们的显示和触摸问题，应检查对应的窗口，而不是 Activity 的窗口。

## 8. 观察

```sh
adb shell dumpsys window windows              # 窗口列表和属性
adb shell dumpsys window displays | grep -E "mCurrentFocus|mFocusedApp"
adb shell dumpsys activity top                # 当前 Activity 的 View 树
adb shell dumpsys gfxinfo com.example.app     # 帧耗时统计
```

在 Perfetto 中，主线程的 `Choreographer#doFrame` 切片内包含 `measure`、`layout`、`draw` 等子切片，可以直接看出一帧的时间花在哪个阶段。

## 9. 小结

- WMS 管理窗口的层级、大小和焦点，App 绘制内容，SurfaceFlinger 合成。
- `addWindow()` 登记窗口，Surface 在第一次 `relayoutWindow()` 时创建。
- 更新请求合并到下一次 VSYNC，按输入、动画、遍历的顺序执行。
- 硬件加速时 `onDraw()` 只记录命令，GPU 绘制在 RenderThread 中进行。

## 10. 参考

- [View 的绘制过程](https://developer.android.com/guide/topics/ui/how-android-draws)
- [窗口管理](https://source.android.com/docs/core/display/multi_display/displays)
- [SurfaceFlinger 合成机制概述](/android/surfaceflinger/overview/)
