"""Diagrams for the "apps" stage. Run: python3 -m scripts.diagrams.apps"""
from scripts.diagrams.flow import layers, swimlanes


def launch():
    layers("app-launch/participants.svg", "应用启动的参与者", [
        ("发起方与目标", "client", [("桌面进程", "Instrumentation"), ("目标 App 进程", "ActivityThread、Activity")]),
        ("system_server", "server", [("ATMS", "ActivityRecord、任务栈"), ("AMS", "ProcessRecord、优先级"), ("WMS", "窗口与启动窗口")]),
        ("其他进程", "plain", [("Zygote", "创建进程"), ("SystemUI", "绘制启动窗口"), ("SurfaceFlinger", "合成显示")]),
    ])
    swimlanes("app-launch/phases.svg", "冷启动的五个阶段", [("system_server 与 Zygote", "server"), ("App 主线程", "client")], [
        (0, "解析与检查", "目标、权限、任务栈"),
        (0, "创建进程", "Zygote fork"),
        (1, "绑定应用", "Provider、Application", "新进程启动"),
        (1, "创建 Activity", "onCreate → onResume"),
        (1, "首帧", "测量、布局、绘制"),
    ])
    swimlanes("app-launch/bind-service.svg", "bindService 获取 Binder 引用",
              [("客户端 App", "client"), ("AMS", "server"), ("服务端 App", "plain")], [
        (0, "bindService", "传入 IServiceConnection"),
        (1, "bindServiceLocked", "必要时创建进程", "Binder"),
        (2, "handleBindService", "调用 onBind()", "scheduleBindService"),
        (1, "publishService", "保存返回的 IBinder", "交回 IBinder"),
        (0, "onServiceConnected", "主线程得到引用", "connected"),
    ])
    swimlanes("app-launch/call-path.svg", "冷启动的代码通路",
              [("桌面", "plain"), ("system_server", "server"), ("Zygote", "kernel"), ("目标 App", "client")], [
        (0, "execStartActivity", "主线程"),
        (1, "startActivityInner", "ActivityStarter", "Binder"),
        (1, "startSpecificActivity", "进程不存在"),
        (1, "startProcessLocked", "ProcessList"),
        (2, "processCommand", "fork 新进程", "Socket"),
        (3, "ActivityThread.main", "建立主线程循环", "fork"),
        (3, "attachApplication", "向系统报到"),
        (1, "attachApplicationLocked", "bindApplication", "Binder"),
        (3, "handleBindApplication", "Application", "oneway"),
        (1, "启动等待的 Activity", "时机见第 6 节", "finishAttach"),
        (3, "handleLaunchActivity", "onCreate", "oneway"),
        (3, "handleResumeActivity", "onResume、addView"),
    ])
    layers("app-launch/lifecycle-path.svg", "TransactionExecutor 的执行路径", [
        ("系统下发的事务", "server", [("LaunchActivityItem", "创建"), ("ResumeActivityItem", "目标状态 RESUMED")]),
        ("App 主线程依次执行", "client", [("ON_CREATE", "由 Launch 执行"), ("ON_START", "自动补齐"), ("ON_RESUME", "由 Resume 执行")]),
    ], [((0, 0), (1, 0), "execute"), ((0, 1), (1, 2), "execute")])
    swimlanes("app-launch/metrics.svg", "两个启动指标", [("启动过程", "client"), ("指标", "plain")], [
        (0, "系统处理启动请求", "计时开始"),
        (0, "创建进程与 Application", ""),
        (0, "创建 Activity", ""),
        (0, "首帧绘制完成", "可能只有占位内容"),
        (1, "TTID", "Displayed 日志", "系统记录"),
        (0, "主要内容加载完成", "调用 reportFullyDrawn()", "继续加载"),
        (1, "TTFD", "Fully drawn 日志", "应用报告"),
    ])
    layers("app-launch/diagnosis.svg", "由线程状态判断原因", [
        ("最慢阶段中，主线程主要处于", "client", [("Running", "执行代码"), ("Runnable", "等待 CPU"), ("Sleeping", "等待别人"), ("不可中断睡眠", "等待 I/O")]),
        ("接下来查看", "plain", [("切片与调用栈", "哪段代码最长"), ("同时运行的线程", "谁占用 CPU"), ("唤醒来源", "锁或 Binder 对端"), ("文件读取", "so、资源、数据库")]),
    ], [((0, i), (1, i), "") for i in range(4)])


def apps():
    layers("apps/pms-structure.svg", "PMS 的数据", [
        ("使用者", "client", [("ActivityStarter", "解析 Intent"), ("App", "PackageManager API"), ("安装方", "PackageInstaller")]),
        ("PMS（system_server）", "server", [("Computer 快照", "只读查询"), ("mPackages", "已解析的清单"), ("Settings", "安装状态")]),
        ("磁盘", "plain", [("/data/app", "APK 与 so"), ("packages.xml", "UID、签名、路径"), ("packages.list", "供 Native 程序读取")]),
    ])
    swimlanes("apps/install-flow.svg", "APK 安装流程", [("安装方", "client"), ("PackageInstallerSession", "plain"), ("InstallPackageHelper", "server")], [
        (0, "createSession", "写入 APK"),
        (1, "commit", "封存，必要时请用户确认", "Binder"),
        (1, "verifyNonStaged", "校验"),
        (2, "Prepare、Scan", "解析 APK，分配 UID", "后台线程"),
        (2, "Reconcile", "核对签名与共享库"),
        (2, "Rename、Dexopt", "移到最终路径，按需编译"),
        (2, "Commit", "切换到新版本，写 packages.xml"),
        (0, "安装结果", "同时发送广播", "回调"),
    ])
    swimlanes("apps/lmkd-flow.svg", "从生命周期到进程回收", [("App 进程", "client"), ("system_server", "server"), ("lmkd", "plain"), ("内核", "kernel")], [
        (0, "Activity 停止", "切到后台"),
        (1, "OomAdjuster", "重新计算优先级", "Binder"),
        (1, "setOomAdj", "ProcessList"),
        (2, "LMK_PROCPRIO", "记录分数", "Socket"),
        (3, "oom_score_adj", "写入 /proc", "写文件"),
        (3, "PSI 超过阈值", "内存压力出现"),
        (2, "find_and_kill_process", "从高分开始选择", "epoll"),
        (0, "SIGKILL", "没有回调", "结束进程"),
    ])
    layers("apps/adj-propagation.svg", "优先级沿绑定关系传递", [
        ("前台应用 A：adj = 0", "client", [("Activity 正在显示", "进程 A")]),
        ("进程 B：没有界面，本应是缓存进程", "server", [("Service", "被 A 绑定，优先级随之提高")]),
        ("进程 C：没有界面，本应是缓存进程", "plain", [("ContentProvider", "被 B 使用，优先级随之提高")]),
    ], [((0, 0), (1, 0), "bindService"), ((1, 0), (2, 0), "使用 Provider")])


if __name__ == "__main__":
    launch()
    apps()
