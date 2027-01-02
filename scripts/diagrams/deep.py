"""Diagrams for the in-depth chapters. Run: python3 -m scripts.diagrams.deep"""
from scripts.diagrams.flow import layers, swimlanes
from scripts.diagrams.svg import COLORS, MUTED, Diagram

BLUE, ORANGE, GREEN = (COLORS[k][2] for k in ("client", "kernel", "server"))


def block(d, x, y, w, h, text, kind, note=""):
    fill, border, accent = COLORS[kind]
    d.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{border}" stroke-width="1.3"/>')
    d.text(x + w / 2, y + h / 2 + (-2 if note else 5), text, 12.5, accent, bold=True)
    if note:
        d.text(x + w / 2, y + h / 2 + 15, note, 11.5, MUTED)


def binder():
    # 3 pages, 1 byte = 240/4096 px; A is 6000 bytes, B is 3000.
    d = Diagram(800, 400, "缓冲区释放与物理页回收")
    x0, page = 60, 240
    px = lambda n: x0 + n * page / 4096
    rows = [("初始：A、B 都在使用", [(0, 6000, "A", "client"), (6000, 9000, "B", "server"), (9000, 12288, "空闲", "plain")],
             ["使用中", "使用中", "使用中（B）"]),
            ("释放 A", [(0, 6000, "空闲", "plain"), (6000, 9000, "B", "server"), (9000, 12288, "空闲", "plain")],
             ["可回收", "使用中（B）", "使用中（B）"]),
            ("再释放 B，三段合并", [(0, 12288, "空闲", "plain")], ["可回收", "可回收", "可回收"])]
    for r, (title, parts, pages) in enumerate(rows):
        y = 10 + r * 130
        d.text(x0, y + 14, title, 13, anchor="start", bold=True)
        for a, b, name, kind in parts:
            block(d, px(a), y + 24, px(b) - px(a), 36, name, kind)
        for i, state in enumerate(pages):
            block(d, x0 + i * page, y + 68, page, 34, f"页 {i}：{state}", "server" if state == "可回收" else "kernel")
    d.save("binder/buffer-pages.svg")

    layers("binder/priority.svg", "目标线程优先级的计算", [
        ("事务携带的优先级", "client", [("同步调用", "调用线程当前的策略与优先级"), ("oneway", "目标进程的默认优先级")]),
        ("按服务节点修正", "kernel", [("inherit_rt", "未设置时，实时策略降为普通"), ("min_priority", "低于下限时，提升到下限")]),
        ("按线程权限限制", "kernel", [("CAP_SYS_NICE 与 rlimit", "无权限时，限制在允许范围内")]),
        ("应用与恢复", "server", [("执行事务", "先保存原优先级"), ("发送回复后", "恢复保存的优先级")]),
    ])
    swimlanes("binder/refcount.svg", "服务对象的引用计数",
              [("服务进程", "server"), ("驱动", "kernel"), ("客户端进程", "client")], [
        (0, "把 BBinder 写入 Parcel", "发起事务"),
        (1, "binder_translate_binder", "创建 node 与 ref", "ioctl"),
        (0, "BR_INCREFS、BR_ACQUIRE", "BBinder 强引用加一", "加入 todo"),
        (1, "事务交给客户端", "flat_binder_object 中是 handle"),
        (2, "BC_ACQUIRE", "BpBinder 持有 handle", "BR_TRANSACTION"),
        (2, "BC_RELEASE", "BpBinder 不再被使用"),
        (1, "强引用计数归零", "node 加入 proc->todo", "ioctl"),
        (0, "BR_RELEASE", "BBinder 强引用减一", "唤醒线程"),
    ])


def audio():
    d = Diagram(800, 330, "环形缓冲区的下标计算")
    d.text(20, 24, "frameCount = 3000，mFrameCountP2 = 4096，mFront = 3500，mRear = 5000", 13, anchor="start", bold=True)
    x0, scale = 40, 720 / 4096
    px = lambda n: x0 + n * scale
    block(d, px(0), 74, px(904) - px(0), 54, "待播放", "client", "904 帧")
    block(d, px(904), 74, px(2404) - px(904), 54, "可写", "server", "1500 帧")
    block(d, px(2404), 74, px(3500) - px(2404), 54, "不可写", "plain", "超出 frameCount")
    block(d, px(3500), 74, px(4096) - px(3500), 54, "待播放", "client", "596 帧")
    for n in (0, 904, 2404, 3500, 4096):
        d.text(px(n), 146, str(n), 11.5, MUTED, mono=True)
    d.arrow([(px(904), 50), (px(904), 72)], color=BLUE)
    d.text(px(904), 45, "写位置 5000 & 4095", 12, BLUE)
    d.arrow([(px(3500), 50), (px(3500), 72)], color=GREEN)
    d.text(px(3500), 45, "读位置 3500 & 4095", 12, GREEN)
    d.box(40, 170, 350, 56, "已用 = mRear - mFront = 1500", "位置只增不减，直接相减", "client", mono=False)
    d.box(410, 170, 350, 56, "可写 = 3000 - 1500 = 1500", "按 frameCount 限制，不按 4096", "server", mono=False)
    d.box(40, 246, 350, 56, "读取方第一次得到 596 帧", "到数组末尾为止", "client", mono=False)
    d.box(410, 246, 350, 56, "第二次得到 904 帧", "从下标 0 继续", "client", mono=False)
    d.arrow([(390, 274), (408, 274)], color=BLUE)
    d.save("audio/ring-index.svg")

    swimlanes("audio/futex.svg", "缓冲区已满时的等待与唤醒",
              [("客户端（写入方）", "client"), ("共享内存", "plain"), ("服务端（读取方）", "server")], [
        (0, "没有可写空间", "obtainBuffer"),
        (1, "清除 WAKE 位", "原来已置位则不睡眠", "原子与"),
        (0, "FUTEX_WAIT", "期望值：WAKE 位为 0", "进入内核"),
        (2, "releaseBuffer", "推进 mFront"),
        (1, "设置 WAKE 位", "原来未置位才需要唤醒", "原子或"),
        (2, "FUTEX_WAKE", "空闲空间达到 minimum"),
        (0, "重新检查位置", "循环回到开头", "唤醒"),
    ])
    layers("audio/track-recovery.svg", "两种恢复路径", [
        ("AudioFlinger 设置标志", "server", [("CBLK_DISABLED", "长时间没有数据"), ("CBLK_INVALID", "输出失效，需要换线程")]),
        ("obtainBuffer 返回", "client", [("NOT_ENOUGH_DATA", "音轨仍然可用"), ("DEAD_OBJECT", "音轨不能再用")]),
        ("AudioTrack 的处理", "client", [("restartIfDisabled", "重新调用 start"), ("restoreTrack_l", "重新创建音轨")]),
        ("结果", "plain", [("沿用原来的共享内存", "一次 Binder 调用"), ("新的共享内存与线程", "未播放的数据丢失")]),
    ], links=[((r, c), (r + 1, c), "") for r in range(3) for c in range(2)])

    layers("audio/fast-structure.svg", "MixerThread 与 FastMixer 之间的连接", [
        ("MixerThread", "client", [("混音结果", "每 20 ms 一块"), ("prepareTracks_l", "修改音轨集合")]),
        ("无锁通道", "plain", [("MonoPipe", "音频数据"), ("StateQueue", "配置状态"), ("DumpState", "运行统计")]),
        ("FastMixer", "server", [("音轨 0", "读取管道"), ("onStateChange", "应用新配置"), ("onWork", "混音并写 HAL")]),
    ], links=[((0, 0), (1, 0), "写入"), ((0, 1), (1, 1), "push"), ((1, 0), (2, 0), "读取"), ((1, 1), (2, 1), "poll"), ((2, 2), (1, 2), "更新")])
    swimlanes("audio/fast-states.svg", "FastMixer 从待机到输出",
              [("MixerThread", "client"), ("FastMixer", "server")], [
        (0, "push(COLD_IDLE)", "进入待机"),
        (1, "FUTEX_WAIT", "线程睡眠", "BLOCK_UNTIL_ACKED"),
        (0, "futex 加一，FUTEX_WAKE", "有音轨开始播放"),
        (0, "push(MIX_WRITE)", "发布新命令"),
        (1, "预热：写入静音", "测量写入周期", "poll"),
        (1, "mIsWarm = true", "连续 2 次正常，或满 10 次"),
        (1, "MIX_WRITE 循环", "读取音轨，混音，写 HAL"),
    ])


def graphics():
    swimlanes("surfaceflinger/slot-cycle.svg", "缓冲区与 fence 的一次循环",
              [("RenderThread", "client"), ("BLASTBufferQueue", "plain"), ("SurfaceFlinger", "server")], [
        (0, "dequeueBuffer", "FREE → DEQUEUED"),
        (0, "GPU 等待 release fence", "然后开始绘制"),
        (1, "queueBuffer", "→ QUEUED，带 acquire fence", "提交"),
        (1, "acquireBuffer", "→ ACQUIRED"),
        (2, "检查 acquire fence", "完成后才应用", "Transaction"),
        (2, "新的一帧替换它", "取得 release fence"),
        (1, "releaseBuffer", "→ FREE，保存 release fence", "socket"),
        (0, "唤醒 dequeueBuffer", "取得空闲缓冲区"),
    ])
    layers("surfaceflinger/buffer-count.svg", "缓冲区总数的来源", [
        ("两侧各自的需求", "client", [("maxAcquired", "SurfaceFlinger：流水线深度 - 1"), ("maxDequeued", "HWUI：固定为 2")]),
        ("BufferQueue", "plain", [("缓冲区上限", "两者相加，异步模式再加 1")]),
    ])


if __name__ == "__main__":
    binder()
    audio()
    graphics()
