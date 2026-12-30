"""Diagrams for the Binder chapters. Run: python3 -m scripts.diagrams.binder"""
from scripts.diagrams.flow import layers, swimlanes
from scripts.diagrams.svg import COLORS, LINE, MUTED, Diagram

BLUE, ORANGE, GREEN = (COLORS[k][2] for k in ("client", "kernel", "server"))


def column(d, x, w, top, step, rows, kind, up=False):
    """Stack boxes and join them with arrows, downwards or upwards."""
    for i, (title, note) in enumerate(rows):
        y = top + i * step
        d.box(x, y, w, 44, title, note, kind)
        if i:
            a, b = (y - step + 44, y)
            d.arrow([(x + w / 2, b), (x + w / 2, a)] if up else [(x + w / 2, a), (x + w / 2, b)], color=COLORS[kind][2])


def framework():
    d = Diagram(800, 640, "Binder 分层框架")
    for i, name in enumerate(("应用", "AIDL", "Java", "Native", "libbinder")):
        y = 48 + i * 68
        d.text(12, y + 27, name, 13, MUTED, "start", bold=True)
        if i:
            d.arrow([(12, y - 12), (788, y - 12)], dashed=True, color="#d5dae2", plain=True)
    d.lane(96, 8, 336, 392, "客户端进程", "client")
    d.lane(452, 8, 336, 392, "服务端进程", "server")
    column(d, 136, 256, 48, 68, [("业务代码", "service.add(2, 3)"), ("Stub.Proxy", "打包参数"), ("BinderProxy", "Java 代理"),
                                  ("BpBinder", "持有 handle"), ("IPCThreadState", "调用线程")], "client")
    column(d, 492, 256, 48, 68, [("服务实现", "add()"), ("Stub", "解包参数，按编号分发"), ("Binder", "Java 服务对象"),
                                  ("JavaBBinder", "继承 BBinder"), ("IPCThreadState", "Binder 线程")], "server", up=True)
    for x in (306, 662):
        d.tag(x, 241, "JNI")
    d.arrow([(8, 446), (792, 446)], dashed=True, color="#94a3b8", plain=True)
    d.text(12, 438, "用户态", 12, MUTED, "start")
    d.text(12, 463, "内核态", 12, MUTED, "start")
    d.lane(96, 474, 692, 158, "binder 驱动", "kernel")
    d.box(136, 510, 612, 46, "binder.c", "事务、线程选择、对象引用", "kernel")
    d.box(136, 574, 612, 46, "binder_alloc.c", "接收缓冲区管理", "kernel")
    d.arrow([(442, 556), (442, 572)], color=ORANGE)
    d.arrow([(244, 364), (244, 508)], color=BLUE)
    d.arrow([(284, 508), (284, 366)], dashed=True, color=BLUE)
    d.arrow([(600, 508), (600, 366)], color=GREEN)
    d.arrow([(640, 364), (640, 508)], dashed=True, color=GREEN)
    d.tag(264, 424, "ioctl")
    d.tag(620, 424, "ioctl")
    d.save("binder/framework.svg")


def table(d, x, y, w, title, rows, kind):
    _, border, accent = COLORS[kind]
    h = 38 + 22 * len(rows)
    d.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#fff" stroke="{border}" stroke-width="1.3"/>')
    d.text(x + 12, y + 20, title, 13, accent, "start", mono=True, bold=True)
    d.arrow([(x, y + 29), (x + w, y + 29)], color=border, plain=True)
    for i, row in enumerate(rows):
        d.text(x + 12, y + 46 + 22 * i, row, 12, anchor="start", mono=True)


def structures():
    d = Diagram(800, 430, "Binder 驱动的数据结构关系")
    d.lane(8, 8, 374, 304, "客户端在驱动中的数据", "client")
    d.lane(418, 8, 374, 304, "服务端在驱动中的数据", "server")
    table(d, 26, 46, 160, "binder_proc", ["refs_by_desc", "threads", "todo", "alloc"], "client")
    table(d, 206, 46, 158, "binder_ref", ["data.desc", "node"], "client")
    table(d, 206, 190, 158, "binder_thread", ["transaction_stack", "todo"], "client")
    table(d, 436, 46, 150, "binder_node", ["proc", "ptr", "cookie", "async_todo"], "server")
    table(d, 620, 46, 154, "binder_proc", ["nodes", "waiting_threads", "todo", "alloc"], "server")
    table(d, 620, 206, 154, "binder_buffer", ["user_data", "data_size"], "server")
    d.arrow([(186, 87), (204, 87)], color=BLUE)
    d.arrow([(186, 109), (196, 109), (196, 205), (204, 205)], color=BLUE)
    d.arrow([(364, 109), (400, 109), (400, 66), (434, 66)], color=BLUE)
    d.arrow([(586, 87), (603, 87), (603, 66), (618, 66)], color=GREEN)
    d.arrow([(697, 172), (697, 204)], color=GREEN)
    d.text(285, 150, "desc 就是 handle", 12, MUTED)
    d.arrow([(8, 340), (792, 340)], dashed=True, color="#94a3b8", plain=True)
    d.text(12, 332, "内核态", 12, MUTED, "start")
    d.text(12, 357, "用户态", 12, MUTED, "start")
    d.box(436, 372, 150, 46, "BBinder", "服务端对象", "server")
    d.box(620, 372, 154, 46, "mmap 区域", "只读", "server", mono=False)
    d.box(206, 372, 158, 46, "BpBinder", "持有 handle", "client")
    d.arrow([(511, 172), (511, 370)], color=GREEN)
    d.arrow([(697, 288), (697, 370)], color=GREEN)
    d.tag(511, 262, "cookie")
    d.tag(697, 326, "映射", mono=False)
    d.save("binder/structures.svg")


def one_copy():
    d = Diagram(800, 300, "Binder 的一次拷贝")
    d.lane(8, 8, 240, 150, "发送进程", "client")
    d.lane(552, 8, 240, 150, "接收进程", "server")
    d.lane(236, 194, 328, 98, "内核", "kernel")
    d.box(34, 64, 188, 60, "Parcel 数据", "用户态内存", "client", mono=False)
    d.box(578, 64, 188, 60, "mmap 区域", "只读，约 1 MB", "server", mono=False)
    d.box(292, 226, 216, 52, "物理页", "由接收进程的 alloc 管理", "kernel", mono=False)
    d.arrow([(128, 124), (128, 252), (290, 252)], color=BLUE)
    d.arrow([(508, 252), (672, 252), (672, 126)], dashed=True, color=GREEN)
    d.tag(128, 184, "copy_from_user")
    d.text(116, 222, "唯一一次拷贝", 12, BLUE, "end", bold=True)
    d.tag(672, 184, "vm_insert_page")
    d.text(684, 222, "建立映射，不拷贝", 12, GREEN, "start", bold=True)
    d.save("binder/one-copy.svg")


def service_manager():
    d = Diagram(800, 250, "通过 ServiceManager 注册和查询服务")
    d.box(30, 96, 180, 58, "客户端", "BpBinder(handle)", "client", mono=False)
    d.box(300, 16, 200, 58, "ServiceManager", "handle 固定为 0", "plain")
    d.box(590, 96, 180, 58, "服务端", "BBinder", "server", mono=False)
    d.arrow([(680, 96), (680, 45), (502, 45)], color=GREEN)
    d.arrow([(120, 96), (120, 45), (298, 45)], color=BLUE)
    d.arrow([(210, 125), (588, 125)], color=BLUE)
    d.tag(596, 45, "1 addService")
    d.tag(204, 45, "2 getService")
    d.tag(400, 125, "3 transact")
    d.lane(30, 196, 740, 46, "binder 驱动", "kernel")
    d.text(400, 224, "以上三种调用都是 Binder 事务，都经过驱动", 13, MUTED)
    for x in (120, 400, 680):
        d.arrow([(x, 158 if x != 400 else 142), (x, 194)], dashed=True, color=LINE)
    d.save("binder/service-manager.svg")


def call_path():
    d = Diagram(840, 658, "一次同步 AIDL 调用的代码通路")
    d.lane(8, 8, 396, 392, "客户端进程：调用线程", "client")
    d.lane(436, 8, 396, 392, "服务端进程：Binder 线程", "server")
    column(d, 58, 296, 44, 60, [("Stub.Proxy.add", "写入 Parcel"), ("BinderProxy.transact", "Java"),
                                 ("android_os_BinderProxy_transact", "JNI"), ("BpBinder::transact", "取得 handle"),
                                 ("IPCThreadState::transact", "写入 mOut"), ("talkWithDriver", "ioctl(BINDER_WRITE_READ)")], "client")
    column(d, 486, 296, 44, 60, [("服务实现 add", "返回 5"), ("Stub.onTransact", "按编号分发"),
                                  ("Binder.execTransact", "Java"), ("JavaBBinder::onTransact", "通过 JNI 调用 Java"),
                                  ("BBinder::transact", "C++"), ("IPCThreadState::executeCommand", "读取 mIn")], "server", up=True)
    d.lane(8, 452, 824, 198, "binder 驱动", "kernel")
    d.text(24, 505, "请求", 12.5, ORANGE, "start", bold=True)
    d.text(24, 591, "回复", 12.5, ORANGE, "start", bold=True)
    req = [(62, 176, "binder_thread_write", "调用线程"), (258, 160, "binder_transaction", "拷贝数据"),
           (438, 184, "binder_proc_transaction", "选择线程"), (658, 150, "binder_thread_read", "Binder 线程")]
    rep = [(62, 166, "binder_thread_read", "调用线程"), (330, 200, "binder_transaction", "查 transaction_stack"),
           (632, 176, "binder_thread_write", "Binder 线程")]
    for y, row in ((490, req), (576, rep)):
        for x, w, t, n in row:
            d.box(x, y, w, 48, t, n, "kernel")
    for (x, w, *_), (nx, *_) in zip(req, req[1:]):
        d.arrow([(x + w, 514), (nx - 1, 514)], color=ORANGE, dashed=nx == 658)
    d.arrow([(632, 600), (532, 600)], color=ORANGE)
    d.arrow([(330, 600), (230, 600)], color=ORANGE, dashed=True)
    d.text(640, 482, "唤醒", 12, ORANGE)
    d.text(280, 592, "唤醒", 12, ORANGE)
    d.arrow([(206, 388), (206, 488)], color=BLUE)
    d.arrow([(733, 490), (733, 390)], color=GREEN)
    d.arrow([(500, 388), (500, 424), (822, 424), (822, 600), (810, 600)], color=GREEN)
    d.arrow([(62, 600), (18, 600), (18, 424), (100, 424), (100, 390)], color=BLUE)
    d.tag(206, 434, "BC_TRANSACTION", BLUE)
    d.tag(733, 446, "BR_TRANSACTION", GREEN)
    d.tag(590, 424, "BC_REPLY", GREEN)
    d.tag(60, 424, "BR_REPLY", BLUE)
    d.save("binder/call-path.svg")


def sequence():
    d = Diagram(800, 560, "一次同步调用的命令时序")
    cx, kx, sx = 130, 400, 670
    for x, name, kind in ((cx, "客户端线程", "client"), (kx, "binder 驱动", "kernel"), (sx, "服务端 Binder 线程", "server")):
        d.box(x - 85, 8, 170, 36, name, "", kind, mono=False)
        d.arrow([(x, 44), (x, 552)], dashed=True, color="#b6bec9", plain=True)

    def bar(x, y1, y2, kind, sleeping=False):
        fill, border, accent = COLORS["plain" if sleeping else kind]
        dash = ' stroke-dasharray="4 3"' if sleeping else ""
        d.parts.append(f'<rect x="{x - 7}" y="{y1}" width="14" height="{y2 - y1}" rx="3" fill="{fill if sleeping else border}" stroke="{border}"{dash}/>')

    bar(sx, 84, 226, "server", True)
    bar(sx, 226, 372, "server")
    bar(sx, 470, 545, "server", True)
    bar(cx, 60, 130, "client")
    bar(cx, 146, 416, "client", True)
    bar(cx, 416, 520, "client")
    bar(kx, 118, 212, "kernel")
    bar(kx, 346, 436, "kernel")
    msgs = [(sx, kx, 84, "ioctl，等待事务", GREEN), (cx, kx, 128, "BC_TRANSACTION", BLUE), (kx, sx, 226, "BR_TRANSACTION", ORANGE),
            (sx, kx, 356, "BC_REPLY", GREEN), (kx, cx, 416, "BR_TRANSACTION_COMPLETE + BR_REPLY", ORANGE),
            (kx, sx, 436, "BR_TRANSACTION_COMPLETE", ORANGE), (sx, kx, 486, "ioctl，等待下一个事务", GREEN)]
    for a, b, y, label, color in msgs:
        s = 1 if b > a else -1
        d.arrow([(a + 8 * s, y), (b - 9 * s, y)], color=color)
        d.text((a + b) / 2, y - 7, label, 12, color, mono=label.isascii(), bold=True)
    for x, y, lines, anchor in ((kx + 16, 156, ("分配缓冲区，拷贝数据", "写入 sender_euid", "选择并唤醒线程"), "start"),
                                (sx + 16, 160, ("睡眠",), "start"), (cx - 16, 280, ("睡眠",), "end"),
                                (sx + 16, 296, ("执行 add()",), "start"), (cx - 16, 474, ("得到 5",), "end"),
                                (kx + 16, 386, ("拷贝结果，唤醒客户端",), "start")):
        for i, line in enumerate(lines):
            d.text(x, y + 18 * i, line, 12, MUTED, anchor)
    d.save("binder/sequence.svg")


def transaction_steps():
    steps = [("创建 binder_transaction", "写入 sender_euid、code、flags"),
             ("binder_get_ref_olocked", "由 handle 找到 binder_ref，再得到 node 和目标进程"),
             ("security_binder_transaction", "SELinux 检查两个进程能否通信"),
             ("binder_alloc_new_buf", "在目标进程的接收区分配缓冲区"),
             ("拷贝数据", "转换其中的 Binder 对象和文件描述符"),
             ("压入 transaction_stack", "回复时据此找回等待的线程"),
             ("binder_proc_transaction", "选择线程，事务入队并唤醒")]
    d = Diagram(800, 24 + 54 * len(steps), "binder_transaction 处理请求的步骤")
    d.arrow([(34, 36), (34, 54 * len(steps) - 14)], color="#f2b98a", plain=True)
    for i, (name, note) in enumerate(steps):
        y = 14 + 54 * i
        d.parts.append(f'<circle cx="34" cy="{y + 21}" r="14" fill="{ORANGE}"/>')
        d.text(34, y + 26, str(i + 1), 13, "#fff", bold=True)
        d.box(66, y, 270, 42, name, "", "kernel", mono=name.isascii())
        d.text(356, y + 26, note, 13.5, anchor="start")
    d.save("binder/transaction-steps.svg")


def experiment():
    layers("binder/demo-structure.svg", "示例 App 的结构", [
        ("主进程 xyz.billcong.binderdemo", "client", [("MainActivity", "四个按钮"), ("demo-client 线程", "发起调用"), ("Stub.Proxy", "IDemoService")]),
        ("Binder 驱动", "kernel", [("转交请求和结果", "")]),
        (":remote 进程", "server", [("Binder 线程", "执行接口方法"), ("DemoService", "getPid、add、fireAndForget、sendBytes、killSelf")]),
    ])
    swimlanes("binder/demo-sync.svg", "同步调用的时间关系", [("demo-client 线程", "client"), ("服务端 Binder 线程", "server")], [
        (0, "client:add 开始", "Running"),
        (0, "binder transaction", "进入 Sleeping"),
        (1, "binder reply 开始", "被唤醒", "请求"),
        (1, "server:add", "执行业务代码"),
        (0, "被唤醒，读取结果", "Running", "回复"),
        (0, "client:add 结束", "总耗时包含服务端"),
    ])
    swimlanes("binder/demo-oneway.svg", "两次 oneway 调用", [("demo-client 线程", "client"), ("服务端 Binder 线程", "server")], [
        (0, "fireAndForget#1", "驱动接收后立即返回"),
        (0, "fireAndForget#2", "立即返回，不等 #1"),
        (1, "server:fireAndForget#1", "执行约 500 ms", "请求 #1"),
        (1, "server:fireAndForget#2", "#1 完成后才开始"),
    ])


def failures():
    swimlanes("binder/error-path.svg", "错误的转换", [("驱动", "kernel"), ("libbinder", "plain"), ("Java", "client")], [
        (0, "事务失败", "目标不存在，或无法送达"),
        (1, "waitForResponse", "读取命令", "BR_*_REPLY"),
        (1, "DEAD_OBJECT", "或 FAILED_TRANSACTION"),
        (2, "signalExceptionForError", "JNI，按错误码选择异常", "status_t"),
        (2, "抛出异常", "RemoteException 的子类"),
    ])
    swimlanes("binder/death.svg", "服务端死亡", [("服务端进程", "server"), ("驱动", "kernel"), ("客户端进程", "client")], [
        (0, "进程退出", "崩溃或被杀"),
        (1, "清理 binder_node", "文件描述符关闭", "内核回收"),
        (2, "binderDied()", "Binder 线程", "BR_DEAD_BINDER"),
        (2, "再次调用旧引用", "任意线程"),
        (2, "DeadObjectException", "需要重新获取引用"),
    ])


if __name__ == "__main__":
    for draw in (framework, structures, one_copy, service_manager, call_path, sequence, transaction_steps, experiment, failures):
        draw()
