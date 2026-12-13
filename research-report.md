# 全天多屏录制方案调研

调研日期：2026-12-12。以 Windows 笔记本、本人桌面记录、不录音为默认条件。本文是文档调研与工程评估，未在实际显示器/休眠环境中验证。

## 目标澄清后的推荐：截图与操作时间线

用户补充用途是回顾一天，找出可优化的操作步骤，而非保留流畅视频。因此推荐改为“事件触发截图 + 低频定时兜底 + 元数据时间线”，视频可作为可选导出，或对重点操作临时提高记录密度。后文的全天视频方案仍作为原始输出要求下的备选。

建议第一版每 3–5 秒采集各屏一次，窗口切换、鼠标点击和滚动停止后追加截图；追加截图要延迟和限频，避免连续操作产生大量近似图，不能认为点击后固定等待几百毫秒就一定是最终界面。用图像变化检测减少重复保存，同时记录最后确认时间；应忽略光标、小范围动画等噪声，并保留周期锚点。窗口切换等有意义事件即使图像相同也保留事件记录。

图像可存 JPEG/WebP，元数据用 SQLite 保存绝对时间、屏幕身份、前台应用、窗口标题、触发类型、点击位置及可选文本。Windows GetForegroundWindow 能获取当前前台窗口，UI Automation 可进一步读取多数桌面界面元素的信息，但不保证所有应用都暴露完整语义。[前台窗口 API](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getforegroundwindow)、[UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-uiautomationoverview)

低帧率通常比过低分辨率更适合流程回顾：按钮名称、文件名、菜单项需要清楚。建议先按每屏长边 1600–1920 测试，预览使用缩略图，原图点开查看。此为设计建议，实际以原屏大小/DPI/内容为准。

截图的优势是直接展示、OCR/检索方便、不需要持续维护视频封装，睡眠后也易于按独立任务恢复。缺点是漏掉截图间的瞬时菜单和短步骤；点击坐标/窗口事件能补充部分信息，但只有截图不能可靠知道键盘快捷键、完整输入或操作意图。若要求精确复现动作，还要另外设计事件记录；第一版无需收集输入文本和剪贴板内容。

截图不保证更省空间：独立图片没有普通视频的跨帧压缩。条件换算：假设每张压缩图 150 KB，8 小时每秒一张为 4.32 GB/屏，每 5 秒一张为 0.864 GB/屏，每 10 秒一张为 0.432 GB/屏，未计索引、缩略图等。三屏全量采集近似乘三；事件追加会增加数量，去重则降低数量，具体需要实测。

回顾器应按真实时间显示空档：锁屏、睡眠和关机不存黑图片，只存状态区间，界面显示空白/黑色。长时间静态画面可引用同一图像，但不能把“最后已知画面”误当成后续时间均被观察到；采集故障应作为未知缺口。回放可选择保留真实时间或跳过空档。这样不再必须每天生成 24 小时视频文件；需要分享时再导出。

事件截图 MVP 工程估算：单屏定时截图约 1–3 天；多屏、去重、时间线浏览和唤醒恢复约 1–2 周；再加入事件补拍、文本搜索、资源限制与实际设备稳定性回归约 3–6 周。以上为熟悉相关工具的开发者的评估，不包含完整流程智能分析功能。

Screenpipe 官方历史架构草案也提出事件后截图与文本同步保存的路线，可作为设计参考。该文档明确标为 Historical/Draft，不能将其中阈值、性能数字或功能当作当前软件保证。[历史架构草案](https://github.com/screenpipe/screenpipe/blob/main/docs/EVENT_DRIVEN_CAPTURE_SPEC.md)

## 结论

优先试用现有 OBS + Source Record；同时可试用更偏全天记录的 Screenpipe。严格满足“显示器动态增减、每物理屏每日单独文件、唤醒自动恢复、24 小时真实时间轴补黑”，在本次核查的软件中没有找到可以直接保证全部满足的零配置产品。现成采集器 + 自动化控制 + 日终导出是可行路线，无须先自行开发编码器。

Source Record 作者明确提供按 source 录制功能。每屏一个 Display Capture，再为每个 source 加录制过滤器，是其功能的直接应用；热插拔自动增删 source 和休眠恢复仍须验证或加控制程序。[作者说明](https://obsproject.com/forum/resources/source-record.1285/)

商业软件与更多官方证据见同目录 `software-options-research.md`。

Screenpipe 官方 README 声明支持 Windows 与同时采集全部显示器；测试清单涉及全屏幕选择、显示器断开和重连，变更记录涉及按时间范围实时 MP4 导出。这使其值得先试用，但本次没有确认 Windows 已发布版本中逐物理屏日文件导出、24 小时长度限制及空档补黑行为。验收清单不是实测通过证据，也不能把源代码功能当作已发布功能。[README](https://github.com/screenpipe/screenpipe)、[测试清单](https://github.com/screenpipe/screenpipe/blob/main/docs/TESTING.md)、[变更记录](https://github.com/screenpipe/screenpipe/blob/main/docs/mintlify/docs-mintlify-mig-tmp/changelog.mdx)

## 需求应如何落地

### 每天每屏一个视频

建议内部按每屏 5–15 分钟一个分段存储，最终按本地自然日导出，每屏一个 `00:00–24:00` 文件。分段录制和最终单文件并不冲突。每天实际出现过的物理显示器各有一条时间线，不连接期间补黑；一天换过的显示器总数可能多于最大同时连接数。

内部记录每段的实际开始/结束时间、物理屏映射、视频参数和文件路径，不能仅依赖文件名推算精确时长。时区、校时、跨午夜、崩溃和长时间关机需要明确处理。Windows 可用 QueryDisplayConfig 枚举活动路径，DisplayConfigGetDeviceInfo 获取显示设备信息；物理身份映射是上层程序需要完成的工作，不能假设 DISPLAY1 永远指向同一屏。设备路径/EDID 可作为映射线索，同型号、无序列号和换扩展坞时需要别名或人工校准。[微软文档](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-querydisplayconfig)

### 合盖及唤醒

传统 S1–S4 睡眠状态不执行计算任务，无法实时写黑帧。应记录已有片段时间，唤醒后恢复采集，导出时生成休眠区间的黑色画面。Modern Standby 是不同电源模型，也不应将其当作普通桌面程序可持续录制的保证。[睡眠状态](https://learn.microsoft.com/en-us/windows-hardware/drivers/kernel/system-sleeping-states)、[电源状态](https://learn.microsoft.com/en-us/windows/win32/power/system-power-states)

Windows 提供 PBT_APMRESUMEAUTOMATIC 唤醒通知。该通知不代表用户已经到场，因此还应检查桌面会话、解锁和显示器可用性，然后重建采集；必要时重启失败的录制进程。[唤醒通知](https://learn.microsoft.com/en-us/windows/win32/power/pbt-apmresumeautomatic)

合盖但外接屏继续工作的情况下，可继续录外屏，内屏不可用时留空。只关显示器、锁屏和睡眠须分别处理。“没有新帧”不能直接判为离开，静态文档也可能长期不更新。

实现时不能只判断“进程还在”：采集句柄可能已失效。Desktop Duplication 在桌面切换/显示模式变化等情况下可返回 ACCESS_LOST，微软要求释放并重新创建接口。[采集失效与重建](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_2/nf-dxgi1_2-idxgioutputduplication-acquirenextframe)

### 无人使用时补黑

建议第一版将锁屏、睡眠、关机和显示器断开算作空白；键鼠无操作 5–10 分钟可做可选策略，因为看视频/阅读时也可能完全无输入。GetLastInputInfo 提供本会话最后输入时间，但不判断是否有人在看屏幕。[输入空闲检测](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getlastinputinfo)

实际捕获失败也可以在导出中补黑，但 manifest 必须记录为故障缺口，不能与主动闲置混淆。

## 推荐组合

### 现有软件优先：OBS + Source Record + 自动化 + FFmpeg

OBS 负责采集与编码，Source Record 负责每屏独立输出，控制程序负责动态发现屏幕、维护映射、唤醒恢复、分段时间和每日归档；FFmpeg 补黑并生成最终日文件。OBS 从 28 起内置 obs-websocket，可控制录制和输入；Source Record 的过滤器参数/版本兼容需要单独确认，OBS 主录制接口不能直接等同于插件接口。[OBS WebSocket](https://github.com/obsproject/obs-websocket)、[Source Record](https://github.com/exeldro/obs-source-record)

捕获阶段优先使用 MKV，降低异常停止损坏整段文件的风险；日文件可输出 MP4。OBS 官方推荐 MKV 并提供 remux。[OBS 输出文档](https://obsproject.com/kb/standard-recording-output-guide)

### 严格自动化：小型 Windows 托盘程序 + FFmpeg

用户会话中的程序枚举屏幕、监听电源和会话变化，管理每屏录制进程和 manifest，重试故障，再驱动日终导出。FFmpeg 已有 ddagrab/GDI 等采集能力；当前文档另有 gfxcapture，但本地二进制支持情况需检查。不要认为一条固定 FFmpeg 命令就能完成热插拔调度。gfxcapture 文档明确源屏幕断开时返回 EOF。[FFmpeg 采集过滤器](https://ffmpeg.org/ffmpeg-filters.html#ddagrab)

以托盘/登录自启程序实现最直接，后台运行不要求做成 Windows Service。Windows 服务与交互桌面会话隔离，若引入服务，也应另设用户会话中的采集进程。[微软服务会话说明](https://learn.microsoft.com/en-us/windows/win32/services/interactive-services)

## 24 小时文件的技术细节

FFmpeg 的 color 源可生成指定长度黑色视频，再与有效片段组成一天。不能仅把有效片段拼起来，那会压缩时间轴；不能仅跳过时间戳，那不保证播放器显示黑色，可能停留在最后一帧。[color 源](https://ffmpeg.org/ffmpeg-filters.html#color)

尽量在录制开始时固定每条输出的分辨率、像素格式、帧率和编码参数，横竖屏/分辨率变化通过缩放及黑边归一。concat demuxer 要求各文件流参数兼容，stream copy 并非任意录屏片段都能直接拼接。黑段也需匹配码流；参数不兼容时需转码，影响导出时间。[concat 要求](https://ffmpeg.org/ffmpeg-formats.html#concat)

可以仅对黑段编码、其余片段尽量直接复制封装，但需验证编码参数、关键帧和边界精度；稳定性优先时统一转码更简单，却要读取并处理全天内容。日终电脑若休眠或关机，等下次唤醒再补齐上一天，不必为导出持续开机。

低采集帧率应保留真实时间戳，例如 5 fps 下录制 8 小时仍为 8 小时，不做强制 30 fps 加速播放。

## 空间与参数

建议测试起点（工程建议，非官方针对全天录制的保证）：每屏保持比例、长边 1280–1920，5 fps；需要看滚动操作时提高到 10 fps。文字可读性不足应先提高分辨率。使用 H.264 和硬件编码作为兼容性起点，不录音；HEVC 可作为后续空间优化选项。

选择 CRF/CQP 等质量驱动模式，黑屏和静态内容通常比运动画面省空间。固定码率或填充策略可能抵消黑屏节省的空间；不要设置高码率填充。OBS 官方录制指南列出 CRF/CQP 设置，但具体质量值需在目标设备和内容上试录。[OBS 编码设置](https://obsproject.com/kb/advanced-recording-settings-guide)

以下为纯码率换算，十进制 GB，不是实测：

| 单屏有效画面平均码率 | 有效画面 8 小时 | 有效画面 24 小时 |
|---|---:|---:|
| 0.5 Mbps | 1.8 GB | 5.4 GB |
| 1 Mbps | 3.6 GB | 10.8 GB |
| 2 Mbps | 7.2 GB | 21.6 GB |

公式：GB ≈ Mbps × 小时 × 0.45。多屏按每屏实际码率与录制时间求和。

16 小时黑屏若实际平均 10 kbps，净视频数据约 72 MB；若为 50 kbps，则约 360 MB。这些只是条件算例，不承诺某编码器达到该水平，还需加封装、索引和音轨。固定 1 Mbps 写满 24 小时则约 10.8 GB，即便画面全黑。录音若固定 128 kbps，24 小时约额外 1.38 GB。

建议用自己的桌面测试 30–60 分钟及纯黑测试后估算；录制阶段与导出阶段都要看 CPU/GPU、功耗和磁盘增长，不能只看成品大小。保留分段和日文件会临时或长期占用两份容量。

## 工程量估算

以下为一位熟悉 Windows/视频工具的开发者、单机个人使用、不含音频的判断，非软件厂商承诺：

| 路线 | 初步可用 | 比较可靠 |
|---|---|---|
| OBS + Source Record 手工设置验证 | 半天–1 天 | 仍缺完整自动化 |
| OBS 控制脚本 + 唤醒/多屏调度 + 日导出 | 3–7 个工作日 | 约 2–3 周，含实际机器回归 |
| Windows 托盘管理器 + FFmpeg | 1–2 周 | 约 3–6 周 |
| 自己实现 Windows 采集/GPU 编码管线 | 数周起 | 约 1–3 个月或更多 |

编码不是主要难点；主要工作在设备身份、热插拔、睡眠/休眠/锁屏、采集卡死检测、时钟和异常收尾。后续如果要多机器分发、安装升级或长期支持，时间还需增加。

## 建议验证顺序

1. 先以 OBS + Source Record 验证双屏独立文件和 5 fps 的可读性、资源消耗与容量。
2. 再测试拔插扩展坞、从 3 屏变 1 屏、切换主屏、横竖屏和不同 DPI。
3. 测试合盖睡眠、休眠、跨夜、锁屏、解锁、重启与异常终止；确认恢复后确有新画面，且没有串屏/冻结帧。
4. 用一段可控测试：10 分钟录屏 + 10 分钟休眠 + 10 分钟录屏，验证导出 30 分钟且中间准确补黑。再验证日文件时长 86400 秒、午夜切割和不同屏的真实时刻对齐。

用户当前仅要求调研；未安装软件、修改电源策略或启动任何录制。
