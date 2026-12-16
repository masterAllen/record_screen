# 实现架构与设计说明

本文档说明当前代码库（`main.py` 与 `tray_app.py`）的核心模块、运行流程和关键容错机制。

## 1. 模块组成

```text
record_screen/
├── main.py            # 录制核心：屏幕枚举、物理标识、FFmpeg 进程编排、热插拔与重试
├── tray_app.py        # 系统托盘前端：单实例互斥、状态图标/悬停提示、菜单控制、日志接管
├── config.json        # 运行参数配置
├── start.cmd          # 命令行启动脚本
├── start_tray.cmd     # 无窗口托盘启动脚本（调用 pythonw）
├── test_recorder.py   # 录制核心单元测试（使用合成画面，不依赖真实多屏）
└── test_tray.py       # 托盘前端单元测试
```

`main.py` 与 `tray_app.py` 之间通过线程安全的 `Control` 对象通信：

- **控制信号**：托盘通过 `request_pause()` / `request_resume()` / `request_stop()` 通知录制主循环。
- **状态快照**：录制主循环通过 `publish()` 更新状态（`state`、`total`、`recording`、`failed` 等），托盘线程定时读取 `snapshot()` 刷新图标颜色和悬停提示。

## 2. 物理显示器识别（防串屏）

Windows 的逻辑编号（如 `DISPLAY1`、`DISPLAY2`）在插拔扩展坞、切换主屏或睡眠唤醒后可能发生变化。为保证同一块物理显示器始终归档到同一个目录，`main.py` 按以下流程生成物理标识：

1. 将当前线程设为 Per-Monitor V2 DPI 感知（`SetThreadDpiAwarenessContext(-4)`），调用 `EnumDisplayMonitors` 与 `GetMonitorInfoW` 获取所有活动屏幕的精确像素坐标与尺寸。
2. 调用 `EnumDisplayDevicesW(..., EDD_GET_DEVICE_INTERFACE_NAME)` 获取设备接口路径（解析出型号与实例段）。
3. 读取注册表 `HKLM\SYSTEM\CurrentControlSet\Enum\DISPLAY\<型号>\<实例>\Device Parameters\EDID`，解析其中的显示器序列号（EDID 描述块 `0xFF`）。
4. 生成目录名：
   - 优先使用 `<型号>_<序列号>`（例如 `AOC2790_PSKP5HA003501`）。
   - 若无有效序列号，则退化为 `<型号>_<EDID 或设备路径短哈希>`（例如 `LEN41E1_e2d7920f`）。
   - 若同时接入多块标识冲突的屏幕，自动追加短哈希或数字后缀去重，并过滤 Windows 保留文件名与非法字符。

## 3. 采集、编码与分段策略

- **每屏独立进程**：每块活动屏幕由一个独立的 FFmpeg 子进程负责（`gdigrab` 按屏幕偏移量与宽高区域采集，开启 `-draw_mouse 1`，无音频 `-an`）。这样单路屏幕断开或异常不会拖垮其他屏幕。
- **分辨率缩放**：通过 `scale=W:H:flags=bilinear` 保持原始宽高比，不放大小屏，宽高统一对齐为偶数像素；竖屏同样保持竖向显示。
- **编码器自动回退**：
  - `encoder: "auto"` 时，按 `nvenc-d3d11` → `nvenc` → `cpu`（`libx264`）顺序尝试；记住上次成功的模式，重启或恢复时优先复用。
  - 每次拉起进程后等待 `1.4` 秒（`START_SETTLE`）确认进程未快速失败；若退出则自动尝试下一个编码模式。
  - NVENC 使用 `h264_nvenc`（`p4` / `vbr` / `-cq` / `-zerolatency 1`），软件编码使用 `libx264`（`veryfast` / `-crf` / `-tune zerolatency` / `4` 线程）；均关闭 B 帧（`-bf 0`），GOP 设为 `2 × fps`，恒定帧率输出（`-fps_mode cfr`）。
- **无重启分段**：使用 FFmpeg `segment` 复用器直接按本地时钟整点边界切分 MKV（`-segment_atclocktime 1 -reset_timestamps 1 -strftime 1`），切段时不重启编码器。

## 4. 热插拔检测与异常恢复

### 显示器热插拔与布局变化

- 录制主循环每 `2.0` 秒（`DETECT_INTERVAL`）调用一次屏幕枚举函数。
- **防抖机制**：新的屏幕布局必须连续 `2` 次（`DETECT_CONFIRM`）检测一致才会触发变更，避免插拔瞬间或枚举抖动导致频繁重启。
- **差异更新（`update_streams`）**：
  - 已拔出的屏幕：发送 `q` 优雅关闭对应 FFmpeg 进程并移除流。
  - 新接入的屏幕：预先创建当日/次日目录并启动新进程。
  - 位置或分辨率变化的屏幕：仅重启该屏幕的采集进程，其余屏幕不受影响。
- 若枚举接口短暂失败，程序保留现有录制并记录提示，不会误杀正在运行的进程。

### 单路异常重试

- 主循环持续轮询各 FFmpeg 进程退出状态。
- 某路进程意外退出后，仅标记该路进入重试队列，按指数退避策略重试：初始等待 `3.0` 秒，每次失败乘以 `1.6`，上限 `15.0` 秒（`RETRY_MIN = 3.0`、`RETRY_MAX = 15.0`）。
- 优雅停止时向每个 FFmpeg 进程的 `stdin` 发送 `q` 并等待最多 `6` 秒，超时后才强制结束进程，以尽量保证最后一段 MKV 完整可播。

### 过期录像保护与弹窗提醒

- 程序在启动、恢复、跨日以及运行期间每 `5.0` 秒（`EXPIRED_CHECK_INTERVAL`）扫描一次 `recordings/` 下符合 `YYYY-MM-DD` 命名的日期目录，检查是否存在 `日期 <= 今天 - 7 天` 的视频文件（忽略空目录与非视频文件）。
- 一旦检测到过期视频：
  - 立即停止所有正在运行的 FFmpeg 进程，将 `Control` 状态切换为 `"blocked"`（托盘图标显示红色），禁止启动新的录制。
  - 在独立后台线程中调用 Windows `MessageBoxW`（带置顶与警告图标）弹窗提醒，不阻塞主循环与程序退出，并防止多个弹窗叠加；之后每隔 `3600` 秒（1 小时，`REMINDER_INTERVAL`）重复提醒。
- 当用户手动清理完过期视频后，下一次周期检查会自动解除限制并恢复录屏。

## 5. 托盘前端设计

`tray_app.py` 封装了完整的无窗口后台生命周期：

- **单实例互斥**：通过 Windows 命名互斥量 `Local\RecordScreenTray-<项目路径哈希>` 防止同一目录重复启动多个托盘进程。
- **日志接管**：由于 `pythonw.exe` 没有控制台窗口，程序启动时将 `sys.stdout`、`sys.stderr`、主线程与子线程未捕获异常以及 `faulthandler` 统一接管并写入 `logs/tray.log`（超过 5 MB 自动轮转）。
- **线程模型**：主线程运行 `pystray` 图标消息循环，后台守护线程分别负责录制主循环（`recorder`）和每 2 秒一次的托盘状态刷新（`tray-refresh`）。

## 6. 自动化测试

项目包含基于 `unittest` 的自动化测试，使用 FFmpeg 合成视频源验证核心逻辑，无需真实多屏环境：

```powershell
python -m unittest -v
```

- `test_recorder.py`：覆盖配置校验、物理屏标识与去重、热插拔增删与区域变更、单路异常退避重试、暂停/恢复等逻辑。
- `test_tray.py`：覆盖托盘图标颜色映射、提示文案、菜单状态切换、单实例互斥与关闭流程。
