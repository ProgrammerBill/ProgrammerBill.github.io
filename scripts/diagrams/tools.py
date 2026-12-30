"""Diagrams for the "tools" stage. Run: python3 -m scripts.diagrams.tools"""
from scripts.diagrams.flow import layers, swimlanes


def main():
    layers("tools/layers.svg", "Android 分层框架", [
        ("应用", "client", [("系统应用", "桌面、设置"), ("第三方应用", "Java / Kotlin")]),
        ("Java 框架", "client", [("公开 API", "XxxManager"), ("系统服务", "AMS、WMS、PMS")]),
        ("Native 与运行时", "server", [("ART", "执行字节码"), ("Native 库", "libbinder 等"), ("Native 服务", "SurfaceFlinger 等")]),
        ("硬件抽象层", "plain", [("音频 HAL", "AIDL 接口"), ("相机 HAL", "AIDL 接口"), ("显示 HAL", "AIDL 接口")]),
        ("Linux 内核", "kernel", [("Binder", "进程间通信"), ("ALSA、V4L2、DRM", "设备驱动"), ("调度与内存", "进程管理")]),
    ])
    layers("tools/processes.svg", "关键进程的创建关系", [
        ("第一个用户态进程", "kernel", [("init", "解析 .rc 文件")]),
        ("由 init 启动", "plain", [("Native 服务", "surfaceflinger、audioserver 等"), ("zygote64", "预加载类和资源")]),
        ("由 Zygote fork", "client", [("system_server", "第一个被 fork 的进程"), ("App 进程", "按需创建")]),
    ], [((0, 0), (1, 0), "启动"), ((0, 0), (1, 1), "启动"), ((1, 1), (2, 0), "fork"), ((1, 1), (2, 1), "fork")])
    swimlanes("tools/volume-call.svg", "setStreamVolume 经过的进程",
              [("App 进程", "client"), ("system_server", "server"), ("audioserver", "kernel"), ("音频 HAL 进程", "plain")], [
        (0, "AudioManager", "客户端封装"),
        (1, "AudioService", "检查权限，保存音量", "Binder"),
        (2, "AudioPolicyService", "换算音量曲线", "Binder"),
        (2, "AudioFlinger", "应用音量"),
        (3, "IStreamOut", "使用硬件音量时", "Binder"),
    ])
    swimlanes("tools/trace-method.svg", "从 API 追到实现",
              [("App 进程", "client"), ("接口定义", "plain"), ("system_server", "server")], [
        (0, "Toast.show()", "公开 API"),
        (1, "INotificationManager", "同名 .aidl 文件", "找 IXxx"),
        (2, "NotificationManagerService", "继承 Stub 的类", "搜 Stub"),
        (2, "同名方法", "真正的实现"),
    ])
    layers("tools/observing.svg", "三种观察工具的数据来源", [
        ("工具", "client", [("logcat", "事件"), ("dumpsys", "状态"), ("Perfetto", "时间")]),
        ("数据的保存者", "server", [("logd", "环形缓冲区"), ("各 Binder 服务", "实现 dump()"), ("traced", "跟踪缓冲区")]),
        ("数据来源", "kernel", [("Log / Slog", "应用和框架"), ("服务内的成员变量", "当前值"), ("ftrace 与 atrace", "内核和跟踪点")]),
    ], [((2, 0), (1, 0), "写入"), ((1, 0), (0, 0), "读取"), ((0, 1), (1, 1), "Binder"), ((1, 1), (2, 1), ""),
        ((2, 2), (1, 2), "写入"), ((1, 2), (0, 2), "读取")])
    layers("tools/perfetto-steps.svg", "在 Perfetto 中定位耗时", [
        ("第一步：确定时间范围", "client", [("框选卡顿的区间", "用帧或切片作标记")]),
        ("第二步：展开关键线程", "client", [("查看线程状态占比", "通常从主线程开始")]),
        ("第三步：看占比", "plain", [("Running", "看切片，定位代码"), ("Runnable", "看 CPU 被谁占用"), ("Sleeping", "看由谁唤醒")]),
    ], [((0, 0), (1, 0), ""), ((1, 0), (2, 0), "代码耗时"), ((1, 0), (2, 1), "等 CPU"), ((1, 0), (2, 2), "等别人")])


if __name__ == "__main__":
    main()
