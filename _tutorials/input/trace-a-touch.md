---
title: "跟踪一次触摸的分发"
summary: 从 InputDispatcher 选择窗口，到 ViewRootImpl、Activity、ViewGroup 和 View 的完整通路。
date: 2026-12-30
aosp: android-16.0.0_r4
tags:
    - android
    - Input
---

## 1. 背景

[上一篇](/android/input/overview/)介绍了 Input 系统的结构。本文跟踪一次按下操作，从 `InputDispatcher` 收到事件，到按钮的 `onTouchEvent()`，再到回复系统。

涉及的主要源文件：

| 进程 | 文件 |
|---|---|
| `system_server` | `frameworks/native/services/inputflinger/dispatcher/InputDispatcher.cpp` |
| App（Native） | `frameworks/base/core/jni/android_view_InputEventReceiver.cpp` |
| App（Java） | `frameworks/base/core/java/android/view/`：`ViewRootImpl.java`、`ViewGroup.java`、`View.java` |

## 2. 整体通路

![一次触摸从分发到处理的通路](/img/bill/tutorials/input/touch-path.svg)
{: .diagram}

## 3. 分发线程

### 3.1 入队与唤醒

`InputReader` 线程调用 [InputDispatcher::notifyMotion](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/inputflinger/dispatcher/InputDispatcher.cpp)，先询问系统策略，再把事件放入队列，必要时唤醒分发线程：

```cpp
needWake = enqueueInboundEventLocked(std::move(newEntry));
```

分发线程的循环在 [dispatchOnce](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/inputflinger/dispatcher/InputDispatcher.cpp)：

```cpp
if (!haveCommandsLocked()) {
    dispatchOnceInnerLocked(/*byref*/ nextWakeupTime);
}
// ...
const nsecs_t nextAnrCheck = processAnrsLocked();
nextWakeupTime = std::min(nextWakeupTime, nextAnrCheck);
// ...
mLooper->pollOnce(timeoutMillis);
```

循环结构与主线程消息循环相同，睡眠时间由下一个事件和下一次 ANR 检查共同决定。

### 3.2 选择窗口

[findTouchedWindowTargets](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/inputflinger/dispatcher/InputDispatcher.cpp) 对 `ACTION_DOWN` 按坐标查找窗口，结果保存在 `TouchState` 中。后续的 `MOVE` 和 `UP` 不再重新查找，手指滑出窗口后事件仍发给原来的窗口。

除前台窗口外，还可能加入监视窗口，系统手势就是通过它们观察触摸的：

```cpp
std::vector<sp<WindowInfoHandle>> newTouchedWindows =
        findTouchedSpyWindowsAt(displayId, x, y, isStylus, entry.deviceId, mWindowInfos);
if (newTouchedWindowHandle != nullptr) {
    // Process the foreground window first so that it is the first to receive the event.
    newTouchedWindows.insert(newTouchedWindows.begin(), newTouchedWindowHandle);
}
```

返回手势确认后，监视窗口接管触摸，App 会收到 `ACTION_CANCEL`。所以 `onTouchEvent()` 必须处理 `CANCEL`，否则按钮可能停留在按下状态。

### 3.3 发送

每个窗口对应一个 `Connection`，包含两个队列。[startDispatchCycleLocked](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/native/services/inputflinger/dispatcher/InputDispatcher.cpp) 从发送队列取出事件，设置超时时间并写入 Socket：

```cpp
std::unique_ptr<DispatchEntry>& dispatchEntry = connection->outboundQueue.front();
dispatchEntry->deliveryTime = currentTime;
const std::chrono::nanoseconds timeout = getDispatchingTimeoutLocked(connection);
dispatchEntry->timeoutTime = currentTime + timeout.count();
// ...
connection->waitQueue.emplace_back(std::move(dispatchEntry));
connection->outboundQueue.erase(connection->outboundQueue.begin());
```

| 队列 | 含义 |
|---|---|
| `outboundQueue` | 等待发送 |
| `waitQueue` | 已发送，等待 App 回复 |

`dumpsys input` 会列出这两个队列。`waitQueue` 持续增长说明 App 处理不过来。

## 4. App 主线程接收

Socket 可读时，主线程的 `Looper` 从 `epoll_wait()` 返回，回调 [NativeInputEventReceiver::handleEvent](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/jni/android_view_InputEventReceiver.cpp)：

```cpp
status_t status = consumeEvents(env, /*consumeBatches=*/false, -1, nullptr);
```

`consumeEvents()` 读取事件，创建 Java 的 `MotionEvent`，再调用 `InputEventReceiver.dispatchInputEvent()`。

`MOVE` 事件的频率可能高于屏幕刷新率。多个 `MOVE` 会合并，等到下一次 VSYNC 再交给应用，历史点保存在 `MotionEvent` 中，可用 `getHistoricalX()` 取得。`DOWN` 和 `UP` 不等待，立即处理。

## 5. ViewRootImpl 的处理阶段

事件进入 `ViewRootImpl` 后，依次经过一串 `InputStage`，在 `setView()` 中建立：

```java
InputStage viewPostImeStage = new ViewPostImeInputStage(mSyntheticInputStage);
// ...
InputStage earlyPostImeStage = new EarlyPostImeInputStage(nativePostImeStage);
// ...
InputStage viewPreImeStage = new ViewPreImeInputStage(imeStage);
// ...
mFirstInputStage = nativePreImeStage;
```

中间有一个阶段把按键交给输入法。输入法处理不了，或者事件是普通触摸时，继续向后传递。触摸最终在 [ViewPostImeInputStage](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/ViewRootImpl.java) 中交给 View 树：

```java
handled = handled || mView.dispatchPointerEvent(event);
```

`mView` 是 `DecorView`。

## 6. 先到 Activity，再到 View 树

`DecorView` 收到事件后先交给 `Window.Callback`，也就是 Activity，见 [Activity.dispatchTouchEvent](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/app/Activity.java)：

```java
if (getWindow().superDispatchTouchEvent(ev)) {
    return true;
}
return onTouchEvent(ev);
```

`superDispatchTouchEvent()` 再回到 `DecorView`，这时才开始遍历 View 树。所有 View 都不处理时，由 `Activity.onTouchEvent()` 兜底。

## 7. ViewGroup 的分发

### 7.1 是否拦截

[ViewGroup.dispatchTouchEvent](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/ViewGroup.java) 首先判断是否拦截：

```java
if (actionMasked == MotionEvent.ACTION_DOWN || mFirstTouchTarget != null) {
    final boolean disallowIntercept = (mGroupFlags & FLAG_DISALLOW_INTERCEPT) != 0;
    if (!disallowIntercept) {
        // Allow back to intercept touch
        intercepted = onInterceptTouchEvent(ev);
        ev.setAction(action); // restore action in case it was changed
    } else {
        intercepted = false;
    }
} else {
    // There are no touch targets and this action is not an initial down
    // so this view group continues to intercept touches.
    intercepted = true;
}
```

`mFirstTouchTarget` 记录接收 `DOWN` 的子 View。由条件可以得出：

- 没有子 View 处理 `DOWN` 时，后续事件不再向下分发，也不再调用 `onInterceptTouchEvent()`。
- 子 View 调用 `requestDisallowInterceptTouchEvent(true)` 后，父布局不能拦截。但 `DOWN` 到来时会先执行 `resetTouchState()` 清除这个标志，所以父布局总能检查 `DOWN`。

### 7.2 查找目标

不拦截时，按绘制顺序从上到下遍历子 View，找到包含触摸点的，把坐标换算到子 View 的坐标系后继续分发。子 View 返回 `true` 就成为目标，后续事件直接发给它。

![ViewGroup 对 DOWN 和后续事件的处理](/img/bill/tutorials/input/viewgroup.svg)
{: .diagram}

### 7.3 中途拦截

父布局可以在 `MOVE` 时开始拦截，例如列表判断出用户在滚动。此时原来的子 View 收到 `ACTION_CANCEL`，之后的事件由父布局自己处理。这就是手指按住列表项后滑动，按下效果会消失的原因。

## 8. View 的处理

[View.dispatchTouchEvent](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/View.java) 先调用监听器，再调用自身方法：

```java
handled = li.mOnTouchListener.onTouch(this, event);
// ...
if (handled) {
    return true;
}
// ...
return onTouchEvent(event);
```

优先级从高到低为 `OnTouchListener`、`onTouchEvent()`、`OnClickListener`。点击在 `onTouchEvent()` 处理 `ACTION_UP` 时触发，因此 `OnTouchListener` 返回 `true` 会使点击失效。

## 9. 回复系统

事件处理完成后，[ViewRootImpl.finishInputEvent](https://cs.android.com/android/platform/superproject/+/android-16.0.0_r4:frameworks/base/core/java/android/view/ViewRootImpl.java) 通过 `InputEventReceiver` 写回处理结果。分发线程收到后执行 `finishDispatchCycleLocked()`，把事件从 `waitQueue` 中移除，停止计时。

无论 View 是否处理，都会回复。`onTouchEvent()` 返回 `false` 不会造成 ANR，只有长时间不返回才会。

## 10. 小结

| 步骤 | 进程与线程 | 关键函数 |
|---|---|---|
| 入队 | `system_server`，InputReader | `notifyMotion` |
| 选择窗口 | `system_server`，InputDispatcher | `findTouchedWindowTargets` |
| 发送 | `system_server`，InputDispatcher | `startDispatchCycleLocked` |
| 接收 | App 主线程 | `NativeInputEventReceiver::handleEvent` |
| 分阶段处理 | App 主线程 | `ViewRootImpl` 的 `InputStage` |
| View 分发 | App 主线程 | `ViewGroup.dispatchTouchEvent` |
| 回复 | App → `system_server` | `finishInputEvent` |

## 11. 参考

- [管理 ViewGroup 中的触摸事件](https://developer.android.com/develop/ui/views/touch-and-input/gestures/viewgroup)
- [WMS 与 View 的绘制](/android/window/wms-and-views/)
