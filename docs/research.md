# 前期调研与选型总结

本文整合了项目立项初期（2026-12-12 至 2026-12-13）的软件调研、路线对比与编码测算结果，说明本项目为什么最终选择自研「Windows 托盘程序 + FFmpeg」方案。

> 调研说明：现成软件能力均依据产品官方文档、开源仓库与源码核查，未在真实多屏休眠环境中逐一安装实测；存储实测部分基于本机 FFmpeg 纯黑样片实测与码率估算。

## 1. 核心结论

1. **没有发现开箱即用、零配置满足全部需求的现成软件**。我们同时需要：1/2/3 屏动态热插拔、按物理显示器独立保存、睡眠/合盖唤醒自动恢复、按日期归档、保留 24 小时真实时间轴（空档显示黑屏）。
2. **现成软件各有明显短板**：商业工具大多难以保证多屏热插拔与睡眠唤醒后的物理屏稳定绑定；OBS + Source Record 虽可作为采集底座，但仍需额外开发控制层管理热插拔与异常恢复。
3. **最终选型**：直接用轻量级 **Windows 托盘程序 + 每屏独立 FFmpeg 进程**。核心编码交给成熟的 FFmpeg，开发精力集中在物理屏识别、热插拔、异常恢复与后续时间线复盘上，架构更可控且零商业许可限制。

## 2. 现成软件横向对比

“未证实”表示所查官方资料不足，不能直接断言不支持，但在选型中不能作为已满足的依据。

| 软件 | 每屏独立录制 | 日期与长时分段 | 动态增减屏 / 唤醒恢复 | 24 小时轴与黑屏空档 | 综合评估 |
|---|---|---|---|---|---|
| **Recap** | 支持，每屏独立轨道与片段导出 | 支持按日时间线；默认保留 7 天或 200 GiB（先到为准） | 官方说明支持拔插重连与休眠后按原物理屏重连；未证实自动纳入全新屏幕 | 有 24 小时时间线与标记，不保证自动导出补黑日文件 | 最值得先试的现成复盘工具，但需账号联网验证许可且为付费订阅（30 天试用） |
| **OBS + Source Record** | 每屏建 Display Capture 源并加录制滤镜 | 插件支持按时间/大小分段，源码推断支持日期路径格式 | 未证实；需外接控制脚本与 obs-websocket 调度 | 未证实；需另做时间索引、回放或导出 | 可编程性较好，适合作为采集底座，但插件状态监控与故障恢复较绕 |
| **Bandicam** | 需复制安装目录并多开实例分别录各屏 | 原生支持 `YYYY-MM-DD` 子目录、定时分段与登录自启 | 未证实；官方全天指南建议禁用睡眠，自动恢复仅指键鼠闲置 | 未证实 | 适合固定双屏场景，不适合频繁插拔外屏的笔记本 |
| **Screenpipe** | 支持全屏/指定屏采集；逐屏独立导出未证实 | 持续本地历史与时间线，支持按时间范围导出 MP4 | 仓库测试清单含拔插恢复项，但未在 Windows 实测确认 | 实时时间范围导出有依据，黑屏补位策略未证实 | 产品定位最贴近个人全天历史回看，但逐屏归档与稳定性待验证 |
| **FlashBack Express** | 支持多屏，但旧版手册明确合成单文件，新版逐屏输出未证实 | 新版官网支持无时长限制与定时录制 | 未证实 | 未证实 | 逐屏与恢复能力缺少官方依据 |
| **DeskTime** | 不适用 | 活动追踪与间隔截图 | 不适用 | 官网明确不录屏 | 非录屏方案，不满足需求 |

<details>
<summary>主要参考资料链接</summary>

- Recap：[官网](https://recap.trade/) · [登录要求](https://recap.trade/docs/guides/sign-in/) · [录制指南](https://recap.trade/docs/guides/recording/) · [时间线](https://recap.trade/docs/guides/markers-and-timeline/) · [存储设置](https://recap.trade/docs/guides/settings/)
- OBS / Source Record：[Display Capture](https://obsproject.com/kb/display-capture-sources) · [Source Record 插件](https://obsproject.com/forum/resources/source-record.1285/) · [插件源码](https://github.com/exeldro/obs-source-record/blob/master/source-record.c) · [obs-websocket](https://github.com/obsproject/obs-websocket) · [MKV 输出建议](https://obsproject.com/kb/standard-recording-output-guide)
- Bandicam：[多屏教程](https://www.bandicam.com/how-to-record-dual-monitors/) · [输出设置](https://www.bandicam.com/guide/settings-general/) · [自动分段](https://www.bandicam.com/guide/auto-stop-recording/) · [全天录制指南](https://www.bandicam.com/how-to-record-computer-for-24-hours/)
- Screenpipe：[GitHub 仓库](https://github.com/screenpipe/screenpipe) · [测试清单](https://github.com/screenpipe/screenpipe/blob/main/docs/TESTING.md) · [变更记录](https://github.com/screenpipe/screenpipe/blob/main/docs/mintlify/docs-mintlify-mig-tmp/changelog.mdx) · [事件采集历史草案](https://github.com/screenpipe/screenpipe/blob/main/docs/EVENT_DRIVEN_CAPTURE_SPEC.md)
- 其他：[FlashBack Express](https://www.flashbackrecorder.com/express) · [FlashBack 5 手册](https://www.flashbackrecorder.com/files/Flashback_5_User_Guide.pdf#page=33) · [DeskTime 追踪说明](https://desktime.com/what-does-desktime-track)

</details>

## 3. 技术路线对比：连续录屏 vs. 事件截图时间线

立项初期曾评估过两种核心形态：

- **路线 A：低帧率连续录屏（第一版采用）**
  - 做法：每屏 5 FPS、1080p、H.264 质量模式，按 10 分钟分段保存 MKV。
  - 优点：完整保留操作过程、菜单弹出、滚动和等待时长，不会遗漏瞬时动作；利用视频帧间压缩，静态画面占空间小。
  - 缺点：需要管理编码进程生命周期、睡眠/热插拔恢复，以及后续的同步回放播放器。
- **路线 B：事件触发截图 + 低频兜底 + 元数据时间线（暂不作为第一版）**
  - 做法：每 3–5 秒兜底截屏，在点击、切窗、滚动停止后延迟补拍，配合图像去重与 SQLite 元数据（前台窗口、点击坐标等）。
  - 优点：单张图片天然便于 OCR 检索、界面展示简单、无视频封装损坏风险。
  - 缺点：会漏掉截图间隔内的短操作与瞬时菜单；独立图片缺少跨帧压缩，按每张 150 KB 估算，单屏 8 小时每 5 秒一张约需 `0.864 GB`，三屏全量采集空间未必优于低帧率视频。

## 4. 关键工程难点与落地要点

调研表明，编码本身不是难点，真正的复杂度在 Windows 系统状态与边界处理：

1. **物理显示器身份稳定**：不能依赖 `DISPLAY1`/`DISPLAY2` 逻辑编号，应结合 Windows 设备路径与 EDID 序列号做物理屏映射（已在当前 `main.py` 实现）。
2. **合盖、睡眠与锁屏**：
   - 传统 S1–S4 睡眠期间 CPU 不执行用户任务，不可能实时写黑帧；应记录分段起止时间，在回放或导出时补黑。
   - Windows 的 `PBT_APMRESUMEAUTOMATIC` 唤醒事件不代表用户已解锁，恢复采集前需检查桌面会话与屏幕可用性。
   - 合盖但外接显示器仍在工作时，应继续录制外接屏。
   - 参考：[Windows 睡眠状态](https://learn.microsoft.com/en-us/windows-hardware/drivers/kernel/system-sleeping-states) · [PBT_APMRESUMEAUTOMATIC](https://learn.microsoft.com/en-us/windows/win32/power/pbt-apmresumeautomatic) · [交互式服务会话隔离](https://learn.microsoft.com/en-us/windows/win32/services/interactive-services)（因此托盘程序在用户会话运行，无需做成 Windows Service）。
3. **24 小时真实时间轴与黑屏补位**：
   - 捕获阶段优先使用 MKV 防止异常退出损坏整段文件。
   - 不可简单把有效片段首尾拼接（会压缩真实时间轴），也不应只靠跳时间戳（播放器可能定格在最后一帧）。
   - 若未来需要导出整天 MP4，可利用 FFmpeg `color` 源生成参数一致的复用的黑屏段；仅当流参数完全兼容且边界准确时使用 `concat` 直接拼接，否则统一转码。
   - 必须把“采集故障缺口”与“正常睡眠/锁屏/断屏空档”在元数据中区分记录。

## 5. 存储成本估算与实测

### 有效画面估算

按质量驱动模式（CRF/CQP，不设固定高码率填充）粗略换算，公式为：**GB ≈ 平均码率(Mbps) × 小时 × 0.45**（十进制 GB）：

| 单屏平均码率 | 有效画面 8 小时 | 有效画面 24 小时 |
|---|---:|---:|
| 0.5 Mbps | 1.8 GB | 5.4 GB |
| 1.0 Mbps | 3.6 GB | 10.8 GB |
| 2.0 Mbps | 7.2 GB | 21.6 GB |

例如：三屏各工作 8 小时、平均 1 Mbps，加上 1080p 黑段，每日合计约 **10.88 GB**（7 天约 76 GB，30 天约 326 GB）。实际体积取决于编码器、质量参数与画面动态程度，建议以本人日常桌面实录 30 分钟的体积乘以 16 校准。

### 纯黑画面编码实测（本机数据）

测试条件：OpenCV 生成 10 秒纯黑样片，FFmpeg 6.1.1 循环 60 次编码为 600 秒（5 fps、`libx264`、`veryfast`、CRF 25、GOP 50、`yuv420p`、无音轨 MP4）：

```powershell
ffmpeg -stream_loop 59 -i black-10s.mp4 -an -c:v libx264 -threads 4 -preset veryfast -crf 25 -g 50 -pix_fmt yuv420p black-600s.mp4
```

| 分辨率 | 10 分钟实测大小 | 单屏 16 小时外推（×96） |
|---|---:|---:|
| 1280×720 | 163,849 字节 | 15.73 MB |
| 1920×1080 | 267,418 字节 | 25.67 MB |

说明：若未来需要补黑导出，黑段本身占用极小，真正占空间的是有效工作画面与是否同时保留分段原片和整日合并文件。
