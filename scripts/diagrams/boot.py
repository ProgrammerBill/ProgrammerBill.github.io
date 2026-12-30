"""Diagrams for the "boot" stage. Run: python3 -m scripts.diagrams.boot"""
from scripts.diagrams.flow import layers, swimlanes


def main():
    swimlanes("boot/init-flow.svg", "从内核到 Zygote",
              [("内核", "kernel"), ("init 进程", "plain"), ("Zygote 进程", "client")], [
        (0, "内核初始化", "挂载 ramdisk"),
        (1, "FirstStageMain", "挂载分区", "执行 /init"),
        (1, "SetupSelinux", "加载安全策略"),
        (1, "SecondStageMain", "属性服务，解析 .rc"),
        (1, "主循环", "执行 zygote-start"),
        (2, "app_process64", "启动 ART", "fork + exec"),
        (2, "ZygoteInit.main", "预加载类和资源"),
        (2, "forkSystemServer", "创建 system_server"),
        (2, "runSelectLoop", "等待创建 App 的请求"),
    ])
    layers("boot/zygote-memory.svg", "写时复制的内存共享", [
        ("Zygote 预加载", "plain", [("框架类", "preloadClasses"), ("系统资源", "preloadResources"), ("共享库", "preloadSharedLibraries")]),
        ("fork 之后：未修改的页继续共享", "client", [("App A", "读取：使用同一物理页"), ("App B", "写入：复制出私有页"), ("system_server", "读取：使用同一物理页")]),
    ])
    swimlanes("boot/fork-app.svg", "创建 App 进程",
              [("system_server", "server"), ("Zygote", "plain"), ("新的 App 进程", "client")], [
        (0, "ZygoteProcess.start", "UID、包名、入口类"),
        (1, "processCommand", "解析参数", "Unix Socket"),
        (1, "forkAndSpecialize", "fork，返回 PID"),
        (2, "设置 UID 与 SELinux 域", "降低权限", "子进程"),
        (2, "nativeZygoteInit", "启动 Binder 线程池"),
        (2, "ActivityThread.main", "进入主线程循环"),
    ])
    swimlanes("boot/system-server-flow.svg", "SystemServer.run",
              [("启动服务", "server"), ("启动阶段通知", "plain")], [
        (0, "准备 Looper 与 Context", "加载 libandroid_servers"),
        (0, "startBootstrapServices", "ATMS、AMS、显示、PMS"),
        (1, "阶段 100", "默认显示器可用", "过程中"),
        (0, "startCoreServices", "电池、使用统计"),
        (0, "startOtherServices", "输入、WMS、音频等"),
        (1, "阶段 200 / 480 / 500 / 520", "依次通知已启动的服务", "过程中"),
        (0, "AMS.systemReady", "启动桌面"),
        (1, "阶段 550 / 600", "第三方应用可以启动", "回调中"),
        (0, "Looper.loop", "主线程进入消息循环"),
        (1, "阶段 1000", "桌面显示后，启动完成", "之后"),
    ])
    layers("boot/phases.svg", "服务的初始化分两部分", [
        ("onStart()：不依赖其他服务", "client", [("创建自身对象", "读取配置"), ("publishBinderService", "对其他进程公开"), ("publishLocalService", "对进程内公开")]),
        ("onBootPhase()：依赖已经就绪", "server", [("阶段 500", "获取其他系统服务"), ("阶段 550", "注册广播"), ("阶段 1000", "启动后台任务")]),
    ])


if __name__ == "__main__":
    main()
