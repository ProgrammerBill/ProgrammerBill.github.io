"""Diagrams for the "interaction" stage. Run: python3 -m scripts.diagrams.interaction"""
from scripts.diagrams.flow import layers, swimlanes


def touch_input():
    layers("input/framework.svg", "Input 系统框架", [
        ("App 进程", "client", [("ViewRootImpl", "主线程接收并分发")]),
        ("system_server", "server", [("InputReader", "原始数据 → 事件"), ("中间处理者", "误触过滤、分类"), ("InputDispatcher", "选择窗口并发送"), ("PhoneWindowManager", "Java 层按键策略")]),
        ("内核", "kernel", [("/dev/input/eventX", "evdev 设备节点"), ("触摸屏、按键驱动", "中断与坐标")]),
    ], links=[((2, 0), (1, 0), "EventHub 读取"), ((1, 2), (0, 0), "InputChannel")])
    swimlanes("input/window-info.svg", "窗口信息的流向",
              [("WMS", "server"), ("SurfaceFlinger", "plain"), ("InputDispatcher", "server")], [
        (0, "InputMonitor", "可触摸区域、标志"),
        (1, "应用到图层", "结合位置与层级", "Transaction"),
        (1, "汇总窗口列表", "按显示顺序"),
        (2, "onWindowInfosChanged", "更新窗口信息", "监听回调"),
        (2, "分发时查找", "命中坐标的窗口"),
    ])
    layers("input/anr.svg", "输入 ANR 的判断", [
        ("发送", "server", [("写入 Socket，进入 waitQueue", "记录 timeoutTime")]),
        ("等待", "client", [("App 主线程处理事件", "完成后写回 finished")]),
        ("结果", "server", [("期限内收到回复", "移出 waitQueue，停止计时"), ("超过期限未收到", "processAnrsLocked → onAnrLocked")]),
    ], links=[((0, 0), (1, 0), "InputChannel"), ((1, 0), (2, 0), "已回复"), ((1, 0), (2, 1), "未回复")])
    swimlanes("input/touch-path.svg", "一次触摸的分发通路",
              [("InputReader", "plain"), ("InputDispatcher", "server"), ("App 主线程", "client")], [
        (0, "notifyMotion", "策略检查后入队"),
        (1, "dispatchOnce", "取出事件", "唤醒"),
        (1, "findTouchedWindowTargets", "按坐标选择窗口"),
        (1, "startDispatchCycleLocked", "写入 Socket"),
        (2, "handleEvent", "读取并创建 MotionEvent", "InputChannel"),
        (2, "InputStage", "输入法等阶段"),
        (2, "Activity", "dispatchTouchEvent"),
        (2, "ViewGroup → View", "拦截与处理"),
        (2, "finishInputEvent", "写回处理结果"),
        (1, "finishDispatchCycleLocked", "停止计时", "finished"),
    ])
    layers("input/viewgroup.svg", "ViewGroup 的分发", [
        ("ACTION_DOWN", "client", [("清除旧状态", "resetTouchState"), ("询问拦截", "onInterceptTouchEvent"), ("遍历子 View", "从上到下查找")]),
        ("记录结果", "plain", [("mFirstTouchTarget", "返回 true 的子 View")]),
        ("后续 MOVE / UP", "server", [("有目标，未拦截", "直接发给目标"), ("有目标，被拦截", "目标收到 CANCEL"), ("没有目标", "自己处理")]),
    ])


def window():
    layers("window/structure.svg", "三个进程中的对应对象", [
        ("App", "client", [("Activity", "Window、DecorView"), ("ViewRootImpl", "View 树的管理者"), ("Surface", "绘制目标")]),
        ("WMS", "server", [("ActivityRecord", "Activity 的记录"), ("WindowState", "窗口的记录"), ("SurfaceControl", "图层句柄")]),
        ("SurfaceFlinger", "plain", [("Layer", "参与合成的图层")]),
    ], links=[((0, 1), (1, 1), "IWindowSession"), ((1, 2), (2, 0), "Transaction")])
    layers("window/hierarchy.svg", "WMS 的窗口层级", [
        ("屏幕", "plain", [("DisplayContent", "一个显示设备")]),
        ("区域", "plain", [("TaskDisplayArea", "应用任务所在区域"), ("其他 DisplayArea", "状态栏、导航栏、输入法等")]),
        ("任务", "server", [("Task", "最近任务中的一项")]),
        ("Activity", "server", [("ActivityRecord", "继承 WindowToken")]),
        ("窗口", "client", [("WindowState", "主窗口"), ("WindowState", "子窗口，如菜单")]),
    ], links=[((0, 0), (1, 0), ""), ((0, 0), (1, 1), ""), ((1, 0), (2, 0), ""), ((2, 0), (3, 0), ""), ((3, 0), (4, 0), ""), ((3, 0), (4, 1), "")])
    swimlanes("window/traversal.svg", "一次遍历的过程",
              [("App 主线程", "client"), ("WMS", "server"), ("RenderThread", "plain")], [
        (0, "measureHierarchy", "预测量窗口大小"),
        (0, "relayoutWindow", "首次或窗口变化时"),
        (1, "计算窗口大小", "必要时创建 Surface", "Binder"),
        (0, "performMeasure", "确定 View 大小", "返回结果"),
        (0, "performLayout", "确定 View 位置"),
        (0, "performDraw", "更新显示列表"),
        (2, "DrawFrameTask", "GPU 绘制", "同步"),
    ])


def surfaceflinger():
    layers("surfaceflinger/framework.svg", "SurfaceFlinger 整体框架", [
        ("客户端", "client", [("App", "提交缓冲区"), ("SystemUI", "状态栏、导航栏"), ("WMS", "位置、层级、动画")]),
        ("SurfaceFlinger", "server", [("FrontEnd", "图层与快照"), ("Scheduler", "VSYNC 与刷新率"), ("CompositionEngine", "组织合成")]),
        ("合成", "plain", [("RenderEngine", "GPU 合成"), ("Composer HAL", "硬件叠加")]),
        ("硬件", "kernel", [("GPU", ""), ("显示控制器", "输出到屏幕")]),
    ])
    swimlanes("surfaceflinger/buffer-queue.svg", "缓冲区的状态循环",
              [("生产者", "client"), ("BufferQueue", "plain"), ("消费者", "server")], [
        (1, "FREE", "空闲缓冲区"),
        (0, "DEQUEUED", "正在绘制", "dequeueBuffer"),
        (1, "QUEUED", "已画好，等待使用", "queueBuffer"),
        (2, "ACQUIRED", "正在合成或显示", "acquireBuffer"),
        (1, "FREE", "可以再次使用", "releaseBuffer"),
    ])
    layers("surfaceflinger/vsync.svg", "按 VSYNC 错开执行", [
        ("周期 1", "plain", [("App", "绘制第 N 帧"), ("SurfaceFlinger", "合成第 N-1 帧"), ("显示设备", "显示第 N-2 帧")]),
        ("周期 2", "plain", [("App", "绘制第 N+1 帧"), ("SurfaceFlinger", "合成第 N 帧"), ("显示设备", "显示第 N-1 帧")]),
        ("周期 3", "plain", [("App", "绘制第 N+2 帧"), ("SurfaceFlinger", "合成第 N+1 帧"), ("显示设备", "显示第 N 帧")]),
    ], links=[((0, 0), (1, 1), "第 N 帧"), ((1, 1), (2, 2), "第 N 帧")])
    swimlanes("surfaceflinger/hwc-negotiate.svg", "合成方式的协商",
              [("SurfaceFlinger", "server"), ("Composer HAL", "plain"), ("GPU", "kernel")], [
        (0, "设置图层状态", "期望 DEVICE 或 CLIENT"),
        (1, "validate", "检查硬件能力", "图层列表"),
        (0, "应用修改", "部分图层改为 CLIENT", "返回变化"),
        (2, "合成 CLIENT 图层", "输出到一块缓冲区", "RenderEngine"),
        (1, "present", "叠加其余图层并显示", "提交"),
    ])
    swimlanes("surfaceflinger/frame-path.svg", "一帧画面的通路",
              [("App 主线程", "client"), ("RenderThread", "client"), ("SurfaceFlinger", "server"), ("Composer HAL", "kernel")], [
        (0, "doFrame", "输入、动画、遍历"),
        (0, "syncAndDrawFrame", "等待同步"),
        (1, "syncFrameState", "复制显示列表", "post"),
        (1, "CanvasContext::draw", "GPU 绘制"),
        (1, "queueBuffer", "经 BLASTBufferQueue"),
        (2, "commit", "应用 Transaction", "Binder"),
        (2, "composite", "组织合成"),
        (3, "validate", "决定合成方式", "图层"),
        (3, "present", "VSYNC 时显示"),
        (2, "取得 release fence", "旧缓冲区", "返回"),
        (1, "缓冲区归还", "等 release fence", "回调"),
    ])
    swimlanes("surfaceflinger/fence-path.svg", "缓冲区的归属与 fence",
              [("App", "client"), ("SurfaceFlinger", "server"), ("显示设备", "kernel")], [
        (0, "dequeueBuffer", "等待 release fence"),
        (0, "GPU 绘制", "产生 acquire fence"),
        (1, "取得缓冲区", "检查 acquire fence", "queueBuffer"),
        (2, "扫描输出", "产生 present fence", "present"),
        (1, "被新的一帧替换", "取得 release fence", "下一帧"),
        (0, "再次可用", "循环使用", "回调"),
    ])


if __name__ == "__main__":
    touch_input()
    window()
    surfaceflinger()
