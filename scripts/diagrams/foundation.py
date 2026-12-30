"""Diagrams for the Handler and JNI chapters. Run: python3 -m scripts.diagrams.foundation"""
from scripts.diagrams.flow import layers, swimlanes


def main():
    layers("handler/structure.svg", "消息循环的结构", [
        ("发送方：任意线程", "client", [("Handler", "sendMessage / post")]),
        ("Java 队列", "plain", [("MessageQueue", "按执行时间排序"), ("Looper", "取出并分发")]),
        ("Native", "server", [("NativeMessageQueue", "mPtr 指向它"), ("Looper (C++)", "epoll 封装")]),
        ("内核", "kernel", [("eventfd", "用于唤醒"), ("epoll", "等待多个描述符")]),
    ], [((0, 0), (1, 0), "enqueueMessage"), ((1, 0), (2, 0), "JNI"), ((2, 1), (3, 1), "epoll_wait"), ((2, 0), (3, 0), "wake")])
    swimlanes("handler/send-path.svg", "跨线程发送消息的通路",
              [("发送线程", "client"), ("内核", "kernel"), ("目标线程", "server")], [
        (2, "Looper::pollInner", "没有消息"),
        (1, "epoll_wait", "目标线程睡眠", "进入内核"),
        (0, "Handler.sendMessage", "其他线程发来消息"),
        (0, "enqueueMessage", "插入队列，判断 needWake"),
        (0, "Looper::wake", "nativeWake"),
        (1, "write(eventfd)", "epoll 就绪，唤醒线程", "写入 1"),
        (2, "MessageQueue.next", "取出到期的消息", "返回"),
        (2, "Handler.dispatchMessage", "执行回调"),
    ])
    layers("handler/barrier.svg", "同步屏障", [
        ("没有屏障：按时间顺序处理", "plain", [("同步 A", "先执行"), ("同步 B", "第二"), ("异步 C", "第三")]),
        ("队首有屏障：只处理异步消息", "client", [("屏障", "target 为空"), ("同步 A", "等待"), ("同步 B", "等待"), ("异步 C", "先执行")]),
        ("屏障移除后", "server", [("同步 A", "恢复处理"), ("同步 B", "恢复处理")]),
    ], [((0, 1), (1, 1), "postSyncBarrier"), ((1, 1), (2, 0), "removeSyncBarrier")])
    swimlanes("jni/load-and-call.svg", "加载库与首次调用",
              [("Java 代码", "client"), ("ART", "plain"), ("libdemo.so", "server")], [
        (0, "System.loadLibrary", "静态代码块中"),
        (1, "LoadNativeLibrary", "dlopen", "加载"),
        (2, "JNI_OnLoad", "可在此动态注册", "调用"),
        (1, "登记方法入口", "RegisterNatives", "注册"),
        (0, "调用 native 方法", "首次", "加载完成"),
        (1, "FindNativeMethod", "未注册时按名字查找", "没有入口"),
        (2, "C++ 函数", "执行", "跳转"),
    ])
    swimlanes("jni/thread-state.svg", "native 调用的线程状态",
              [("线程状态：可运行", "client"), ("线程状态：kNative", "server")], [
        (0, "Java 代码", "可以访问 Java 堆"),
        (1, "C++ 函数", "GC 不必等待该线程", "artJniMethodStart"),
        (0, "通过 JNIEnv 访问对象", "GC 暂停时在此等待", "临时切回"),
        (1, "继续执行 C++", "可以阻塞", "切换"),
        (0, "返回 Java", "清理局部引用", "artJniMethodEnd"),
    ])


if __name__ == "__main__":
    main()
