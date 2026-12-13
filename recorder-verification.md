# Windows 多屏全天录制补充核查

2026-12-13。录制软件按官方文档核查，未在实体多屏上试录。文末另附本机纯黑视频编码测试。

## 优先试用 Recap

若目的在于回顾工作步骤，**Recap 最值得先试**。它面向交易复盘，但不连接交易平台也能选择 `Record anyway` 开始录屏。支持 Windows 10/11 64 位，提供 30 天免费试用，需要账号和联网验证许可。[产品及试用说明](https://recap.trade/) · [登录要求](https://recap.trade/docs/guides/sign-in/)

- **显示器重连**。先勾选各屏并加星。官方说明，在录制中拔出再接回显示器，或睡眠唤醒造成屏幕重编号后，软件会按原物理屏重新连接并保留空档。启动时找不到的收藏屏会跳过并提示。尚未证实单屏启动后才接入的收藏屏、从未选择过的新屏会自动加入当前录制。[录制指南](https://recap.trade/docs/guides/recording/)
- **逐屏回顾**。按日期打开 Timeline，每个来源都有一行 24 小时记录。可以用 `Ctrl+Shift+T` 标记关键步骤，事后选择时间范围和屏幕生成片段。文档说明每屏单独保存片段，成品为 MP4。遇到空档会提示并从现有素材剪辑，未承诺自动生成每屏每天一份、缺口补黑的 24 小时视频。[时间线](https://recap.trade/docs/guides/markers-and-timeline/) · [片段定义](https://recap.trade/docs/concepts/core-concepts/) · [文件位置](https://recap.trade/docs/reference/storage-and-files/)
- **保留期限**。原片默认保留 7 天或 200 GiB，先达到者为准，保存的片段不受此规则影响。多屏全天录制可能提前触及容量上限。原片和成品均未加密。[系统要求](https://recap.trade/docs/getting-started/requirements/) · [存储设置](https://recap.trade/docs/guides/settings/) · [已知限制](https://recap.trade/docs/help/limitations/)

## 其他候选

| 软件 | 官方依据与判断 |
|---|---|
| OBS + Source Record | 给每个[显示器采集源](https://obsproject.com/kb/display-capture-sources)加一个[独立录制滤镜](https://obsproject.com/forum/resources/source-record.1285/)。适合自行控制帧率、文件结构和归档。可用 [obs-websocket](https://github.com/obsproject/obs-websocket) 管理 OBS，需单独确认插件输出状态、分段与重启逻辑。 |
| Bandicam | [多屏指南](https://www.bandicam.com/how-to-record-dual-monitors/)明确每屏开一个实例可独立输出。All display 会合成一个文件。[全天录制指南](https://www.bandicam.com/how-to-record-computer-for-24-hours/)建议禁用睡眠和休眠，[自动恢复](https://www.bandicam.com/auto-pause-resume-screen-recording/)指键鼠恢复活动。适合固定屏，未证实唤醒重连。 |
| FlashBack Express | [当前官网](https://www.flashbackrecorder.com/express)确认多屏录制，[第 5 版手册第 33 页](https://www.flashbackrecorder.com/files/Flashback_5_User_Guide.pdf#page=33)写明合成一部影片。新版逐屏输出与唤醒恢复仍未核实。 |
| Actual Multiple Monitors | [功能介绍](https://www.actualtools.com/multiplemonitors/index.php)与[镜像说明](https://www.actualtools.com/multiplemonitors/features/multi_monitor_desktop_mirroring/)介绍的是窗口管理和画面复制，未找到录制视频文件的依据。 |

## 最短验收流程

1. 三屏分别显示 A、B、C 和时钟，加星后开始录制。依次切换 3→1→2→3 屏，改变主屏和连接顺序，核对各轨无串屏。
2. 实际睡眠两分钟并在睡眠期间换接外屏。唤醒解锁后无需操作录制软件，检查原屏是否产生新画面，空档是否与时钟吻合。
3. 重开软件时只连一屏，再接入已收藏的另外两屏和一块从未选过的屏，分别检查能否自动加入。取一段跨睡眠的素材逐屏导出，比较播放器时长和实际经过时间，辨别补黑、冻结或跳过。

## 存储实测与估算

Recap [官方系统要求](https://recap.trade/docs/getting-started/requirements/)提醒，空闲时也会继续录，一天原片可能达数十 GB，多屏更高。下表是单独制作黑段的成本，不能套用到 Recap 原片。

用 OpenCV 生成 10 秒纯黑 MP4，FFmpeg 6.1.1 循环输入 60 次，编码为 5 fps、H.264 libx264、veryfast、CRF 25、GOP 50、yuv420p、无音轨的 MP4。核对两份文件时长均为 600 秒。外推按文件字节数乘 96，包含样片的容器开销，使用十进制 MB。

|分辨率|10 分钟实测|每屏 16 小时外推|
|---|---:|---:|
|1280×720|163,849 字节|15.73 MB|
|1920×1080|267,418 字节|25.67 MB|

核心命令如下，输入为对应分辨率的 5 fps 黑色样片。

```powershell
ffmpeg -stream_loop 59 -i black-10s.mp4 -an -c:v libx264 -threads 4 -preset veryfast -crf 25 -g 50 -pix_fmt yuv420p black-600s.mp4
```

实际工作画面按平均 Mbps × 小时 × 0.45 估算 GB。若每屏工作 8 小时平均 1 Mbps，加上 1080p 黑段，三屏合计约 10.88 GB/天，30 天约 326 GB。试录时可把每屏典型工作的 30 分钟文件大小乘 16，再加黑段。工作画面未实测，恒定码率填充、音轨、不同编码器和关键帧间隔会改变结果。

## 严格日文件的实施建议

按物理屏建立别名，各自保存 5–15 分钟分段和起止时间。锁屏、睡眠、关机、断屏分别标记；采集故障单独告警。合盖但外屏工作时继续录外屏。[系统唤醒事件](https://learn.microsoft.com/en-us/windows/win32/power/pbt-apmresumeautomatic)不代表用户已解锁，恢复时需重新枚举、检查录制是否产生有效画面。默认不按键鼠静止判离开，以免误删阅读和看视频时段。

按本地午夜切分，次日开机后也可补做归档。例子为 `2026-12-13/内屏.mp4` 和 `2026-12-13/办公外屏.mp4`。每屏保持固定输出尺寸和帧率，离线区间插入黑段。优先复用编码好的黑段，避免每天重复编码十几个小时。仅在[流参数兼容](https://ffmpeg.org/ffmpeg-formats.html#concat)且边界准确时直接拼接，否则转码。验收时核对 86,400 秒、随机跳转和跨屏时刻一致性，再清理原片。

按一名熟悉 Windows、多媒体工具的开发者，单机自用、无音频估算：OBS 配置验证约半天；加调度和归档的原型 3–7 个工作日，稳定版约 2–3 周。如果插件输出难以监控，可用 Windows 托盘程序管理每屏一个 [FFmpeg 采集进程](https://ffmpeg.org/ffmpeg-filters.html#ddagrab)，原型约 1–2 周，稳定版约 3–6 周。主要变量是扩展坞、显卡、屏幕身份和异常恢复。
