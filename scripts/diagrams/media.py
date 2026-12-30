"""Diagrams for the "topics" stage. Run: python3 -m scripts.diagrams.media"""
from scripts.diagrams.flow import layers, swimlanes


def audio():
    layers("audio/framework.svg", "Android 音频系统框架", [
        ("App 进程", "client", [("AudioTrack", "播放"), ("AudioRecord", "录音"), ("AAudio", "低延迟")]),
        ("系统服务", "server", [("AudioService", "system_server：音量、焦点"), ("AudioPolicyService", "audioserver：选择输出"), ("AudioFlinger", "audioserver：混音与传输")]),
        ("厂商进程", "plain", [("Audio HAL", "IModule、数据流")]),
        ("内核", "kernel", [("ALSA / ASoC", "DMA、数字接口、Codec 驱动")]),
    ])
    layers("audio/policy.svg", "从用途到输出流", [
        ("输入", "client", [("AudioAttributes", "用途与内容类型"), ("格式与标志", "采样率、低延迟等")]),
        ("策略", "server", [("产品策略", "媒体、通话、闹钟等"), ("可用设备", "扬声器、耳机、蓝牙")]),
        ("选择结果", "plain", [("输出设备", "一个或多个"), ("输出流", "对应一个混音线程")]),
    ])
    layers("audio/volume.svg", "音量的各级控制", [
        ("应用", "client", [("采样数据", "本身的幅度"), ("AudioTrack 音量", "setVolume")]),
        ("系统", "server", [("流音量与音量组", "用户按音量键调节"), ("焦点压低与静音", "Ducking、策略静音")]),
        ("设备", "kernel", [("HAL / Codec 增益", "mixer 控制项"), ("功放与扬声器", "硬件增益、保护")]),
    ])
    layers("audio/playback-path.svg", "PCM 播放的数据通路", [
        ("App 进程", "client", [("AudioTrack::write", "拷贝到共享内存")]),
        ("共享内存", "plain", [("环形缓冲区", "PCM 数据"), ("控制块", "读写位置、标志")]),
        ("audioserver", "server", [("MixerThread", "混音"), ("FastMixer", "短周期输出"), ("StreamHalAidl", "HAL 封装")]),
        ("HAL 进程", "plain", [("StreamOut", "快速消息队列"), ("tinyalsa", "写 PCM 设备")]),
        ("内核与硬件", "kernel", [("DMA", "固定速度搬运"), ("Codec 与功放", "数模转换、放大")]),
    ])
    swimlanes("audio/create-track.svg", "创建音轨",
              [("App", "client"), ("AudioFlinger", "server"), ("AudioPolicy", "plain")], [
        (0, "createTrack_l", "属性、格式、标志"),
        (1, "createTrack", "检查参数", "Binder"),
        (2, "getOutputForAttr", "选择设备与输出流", "查询"),
        (1, "checkPlaybackThread_l", "找到输出线程", "outputId"),
        (1, "thread->createTrack_l", "分配共享内存"),
        (0, "映射共享内存", "得到实际参数", "返回结果"),
    ])
    layers("audio/ring-buffer.svg", "共享环形缓冲区", [
        ("写入方（App）", "client", [("obtainBuffer", "等待可写空间"), ("memcpy", "写入 PCM"), ("releaseBuffer", "推进写位置")]),
        ("共享内存", "plain", [("已播放", "可再次写入"), ("待播放", "读位置 → 写位置"), ("空闲", "写位置之后")]),
        ("读取方（混音线程）", "server", [("getNextBuffer", "取得可读数据"), ("混音", "读取 PCM"), ("releaseBuffer", "推进读位置")]),
    ], links=[((0, 1), (1, 2), "写"), ((1, 1), (2, 1), "读")])
    layers("audio/fast-mixer.svg", "普通混音与 FastMixer", [
        ("普通音轨", "client", [("音轨 A", "某个应用"), ("音轨 B", "其他应用")]),
        ("FastMixer 的输入", "server", [("MixerThread", "混音，周期 ≥ 20 ms"), ("Fast Track", "低延迟音轨")]),
        ("audioserver 高优先级线程", "server", [("FastMixer", "按 HAL 周期混音")]),
        ("输出", "plain", [("Audio HAL", "写入硬件")]),
    ], links=[((0, 0), (1, 0), ""), ((0, 1), (1, 0), ""), ((1, 0), (2, 0), "管道"), ((1, 1), (2, 0), "直接读取"), ((2, 0), (3, 0), "")])
    layers("audio/observe.svg", "观察点与工具", [
        ("App", "client", [("缓冲区、underrun、时间戳", "AudioTrack 接口")]),
        ("策略与服务", "server", [("焦点、音量", "dumpsys audio"), ("路由", "media.audio_policy"), ("线程、音轨", "media.audio_flinger")]),
        ("内核", "kernel", [("硬件参数", "/proc/asound"), ("通路控制项", "tinymix")]),
        ("时序", "plain", [("线程调度与写入耗时", "Perfetto")]),
    ])
    swimlanes("audio/troubleshoot.svg", "分层排查顺序",
              [("应用", "client"), ("audioserver", "server"), ("HAL 与内核", "kernel")], [
        (0, "是否在写入", "状态、焦点、数据内容"),
        (1, "音轨是否存在", "格式、音量、underrun", "有数据"),
        (1, "线程是否运行", "Total writes 是否增加"),
        (1, "输出设备是否正确", "策略与路由"),
        (2, "DMA 是否运行", "hw_params、status", "写入正常"),
        (2, "通路与硬件", "mixer、功放、扬声器"),
    ])


def camera():
    layers("camera/framework.svg", "Camera 框架", [
        ("App 进程", "client", [("Camera2 API", "请求与结果"), ("Surface", "作为输出目标传入")]),
        ("cameraserver", "server", [("CameraService", "权限与仲裁"), ("Camera3Device", "流、请求、结果")]),
        ("厂商进程与显示", "plain", [("Camera HAL", "ICameraDeviceSession"), ("SurfaceFlinger", "合成预览图像")]),
        ("内核与硬件", "kernel", [("Sensor、ISP", "曝光与图像处理")]),
    ], links=[((0, 0), (1, 0), "Binder"), ((1, 1), (2, 0), "请求"), ((1, 1), (2, 1), "图像缓冲区"), ((2, 0), (3, 0), "")])
    swimlanes("camera/request-flow.svg", "一个请求的完整过程",
              [("App", "client"), ("cameraserver", "server"), ("Camera HAL", "plain")], [
        (0, "setRepeatingRequest", "只提交一次"),
        (1, "RequestThread", "取出重复请求", "Binder"),
        (1, "prepareHalRequests", "取得空缓冲区"),
        (2, "processCaptureRequest", "曝光与处理", "Binder"),
        (1, "notify / 结果", "按帧号对应", "回调"),
        (1, "queueBufferToConsumer", "图像送入 Surface"),
        (0, "onCaptureCompleted", "元数据", "回调"),
    ])
    layers("camera/pipeline.svg", "请求在流水线中重叠", [
        ("周期 1", "plain", [("曝光", "请求 3"), ("读出与 ISP", "请求 2"), ("返回结果", "请求 1")]),
        ("周期 2", "plain", [("曝光", "请求 4"), ("读出与 ISP", "请求 3"), ("返回结果", "请求 2")]),
        ("周期 3", "plain", [("曝光", "请求 5"), ("读出与 ISP", "请求 4"), ("返回结果", "请求 3")]),
    ], links=[((0, 0), (1, 1), "请求 3"), ((1, 1), (2, 2), "请求 3")])


def codec2():
    layers("codec2/framework.svg", "MediaCodec 与 Codec2 分层", [
        ("App 进程（API）", "client", [("MediaCodec", "Java 与 Native 接口")]),
        ("App 进程（框架）", "client", [("CCodec", "控制与参数"), ("CCodecBufferChannel", "缓冲区管理")]),
        ("Codec2 接口", "plain", [("IComponent", "AIDL / HIDL 跨进程接口")]),
        ("组件进程", "server", [("软件组件", "c2.android.*"), ("厂商组件", "独立的厂商服务")]),
        ("内核", "kernel", [("视频编解码驱动", "仅硬件组件使用")]),
    ])
    swimlanes("codec2/buffer-loop.svg", "两组缓冲区的循环",
              [("App", "client"), ("MediaCodec", "server")], [
        (0, "dequeueInputBuffer", "取得空的输入缓冲区"),
        (1, "queueInputBuffer", "提交压缩数据", "填充后提交"),
        (1, "解码", "输入缓冲区重新可用"),
        (0, "dequeueOutputBuffer", "取得解码结果", "输出可用"),
        (1, "releaseOutputBuffer", "显示或丢弃，归还", "使用后归还"),
    ])
    swimlanes("codec2/work-flow.svg", "一帧数据的解码过程",
              [("App 进程", "client"), ("组件进程", "server"), ("Surface", "plain")], [
        (0, "queueInputBuffer", "MediaCodec"),
        (0, "创建 C2Work", "CCodecBufferChannel"),
        (1, "queue", "放入工作队列", "IComponent"),
        (1, "process", "解码，填写输出"),
        (0, "onWorkDone", "整理输出顺序", "监听回调"),
        (0, "releaseOutputBuffer", "要求显示"),
        (2, "queueToOutputSurface", "送入显示队列", "缓冲区引用"),
    ])


if __name__ == "__main__":
    audio()
    camera()
    codec2()
