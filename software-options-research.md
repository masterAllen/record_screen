# Windows 全天多屏录制：现成软件核查

核查日期：2026-12-12。仅使用产品官方文档、作者仓库及官方源码；未安装实测。工作目录原为空，无已有笔记约定。

目标：1/2/3 个显示器动态变化；每个物理显示器分别保存；睡眠、合盖后唤醒自动继续；按日期归档；回看时保留 00:00–24:00 的真实时间轴，缺失时段显示黑屏。

## 结论

**尚未核实有一个软件开箱即用满足全部条件。** 如果先解决“每屏单独视频＋日期目录＋全天分段”，Bandicam 的官方操作说明最直接；如果需要可控、可扩展的采集底座，OBS＋Source Record 更适合进一步集成。两者都不能仅凭“支持多屏／支持自动开始”推导出动态物理屏识别、睡眠恢复和全天黑屏补位。

Screenpipe 更接近“个人全天历史＋时间线”的产品目标，应列为试用候选；但“每块物理屏每天一条 24 小时视频”的输出语义仍未被本轮资料证实。

## 能力比较

“未证实”表示所查官方资料不足，不能当作确定不支持。

| 软件 | 每屏分别录制 | 日期与长录制 | 动态增减屏、唤醒恢复 | 24 小时轴及黑屏缺口 |
|---|---|---|---|---|
| Bandicam | 官方支持；每屏运行一个实例 | 原生日期子目录、每小时新文件、登录自启 | 未证实；官方建议禁止睡眠 | 未证实 |
| OBS＋Source Record | 每屏一个 Display Capture 源并加滤镜，可各自输出 | 插件支持路径、文件名格式、按时间／大小分段；日期子目录可由源码推断 | 未证实，须额外协调并实测 | 未证实，需另做时间索引／回放或导出 |
| FlashBack | 支持多屏；5 版手册明确合成一个 movie，未证实新版逐屏独立文件 | 新版官网支持无时长限制及定时录制 | 未证实 | 未证实 |
| Screenpipe | 官方测试说明支持全屏幕采集和指定 monitor；逐屏最终导出未证实 | 持续本地历史、时间线；有时间范围 MP4 导出 | 官方验收清单涉及拔插恢复，不能替代 Windows 实测 | 实时时间范围导出有依据；黑屏策略未证实 |
| DeskTime | 不适用 | 活动追踪及间隔截图 | 不适用 | 官网明确不录屏视频 |

## Bandicam：最接近直接可操作的传统录制方案

- 官方逐屏独立视频教程要求复制 Bandicam 安装目录，从原目录和副本分别运行 `bdcam.exe`，每个实例选择不同 Display。官方“All display”则是所有屏合并成一个视频，不能混同。[多屏教程](https://www.bandicam.com/how-to-record-dual-monitors/)
- Output 设置支持 `YYYY-MM-DD` 日期子目录，文件名可带自定义前缀和时间；各实例可配置不同输出位置或前缀。[General / Output 设置](https://www.bandicam.com/guide/settings-general/)
- Auto Complete 可按时长或大小结束当前文件并立刻开始新录制，官方示例是一小时一个文件。[自动分段](https://www.bandicam.com/guide/auto-stop-recording/)
- 官方全天录制教程同时介绍登录自启和 `/record /nosplash` 配合任务计划程序；但建议关闭 Windows 睡眠／休眠，并提醒关闭显示器在某些电脑上可能中断录制。这些说明**没有承诺睡眠后自恢复或拔插后按物理屏重新绑定**。[全天录制](https://www.bandicam.com/how-to-record-computer-for-24-hours/)
- 命令行支持开始、停止、暂停、继续录制，公开列表中没有指定物理显示器身份、监测拓扑变化或补齐休眠黑屏的参数。[命令行](https://www.bandicam.com/how-to/how-to-use-command-line-parameters/)
- “Auto-Pause/Resume”指鼠标键盘闲置后暂停、检测输入后继续，不能当作系统睡眠／显示器拔插恢复的证据。[闲置自动暂停](https://www.bandicam.com/auto-pause-resume-screen-recording/)

实践判断：固定双屏、多实例长录制值得先试；经常在 1/2/3 屏间切换的笔记本场景，不能宣称无配置即可可靠工作。

## OBS＋Source Record：更合适的可编程采集底座

- OBS 官方 Display Capture 用于整块显示器采集；每块屏分别创建一个源。[Display Capture](https://obsproject.com/kb/display-capture-sources)
- Source Record 是作者 Exeldro 提供的插件，可给源添加录制滤镜，作者资源页列出 Windows 支持；因此给每个屏幕源加一个滤镜可实现独立输出。这是由两项能力组合得出的配置方案，不是 OBS 原生多个视频轨道。[作者插件说明](https://obsproject.com/forum/resources/source-record.1285/)、[作者仓库](https://github.com/exeldro/obs-source-record)
- 插件源码含 `path`、`filename_formatting`、`split_file`、`max_time_sec`、`max_size_mb`。`start_file_output()` 使用格式化文件名、拼接输出路径，并调用 `ensure_directory()` 创建父目录。因此可以尝试在文件名格式中放置日期目录，例如 `%CCYY-%MM-%DD/screen-A-%hh-%mm-%ss`；这是源码推断，实际安装版本和跨午夜分段行为需验证。[插件源码](https://github.com/exeldro/obs-source-record/blob/master/source-record.c)
- OBS 官方支持 `--startrecording`、指定 profile/collection、最小化托盘、多个实例；计划任务运行时需把工作目录设为 `obs64.exe` 所在目录。[启动参数](https://obsproject.com/kb/launch-parameters)
- 本轮没有找到插件作者承诺“新接入显示器自动创建录制源”“EDID／物理屏身份稳定归档”“系统唤醒必定恢复”或“缺失时间黑屏补齐”的文档。

实践判断：如果后续允许写一层控制器，可用 OBS 或其他采集引擎处理编码；屏幕身份、拓扑、唤醒、文件切段边界、真实时间元数据和回放仍是独立工作。仅安装滤镜不能算完成。

## FlashBack、DeskTime 与 Screenpipe

FlashBack 新官网支持 Windows 10/11、多个显示器、定时录制、无录制时长上限。[Express 产品页](https://www.flashbackrecorder.com/express)。但 5 版官方手册第 31、33 页明确多屏录到一个 movie；这是旧版本证据，不能据此断言新版绝无逐屏导出，只能说未找到新版独立文件证据。[官方 5 版手册](https://www.flashbackrecorder.com/files/Flashback_5_User_Guide.pdf#page=33)

DeskTime 官网明确说不录制或串流屏幕视频；它的截图与活动统计不能替代连续录屏。[DeskTime 实际追踪内容](https://desktime.com/what-does-desktime-track)

Screenpipe 官网提供 Windows 支持、持续本地屏幕及音频历史和按时间回看，产品方向与个人全天回顾更接近。[官网](https://screenpipe.com/)、[官方文档](https://docs.screenpipe.com/home)。官方仓库测试清单写明新安装默认启用全部显示器、`--use-all-monitors` 和 `--monitor-id`，并包含断开／重新连接显示器的测试项；测试条目说明项目有考虑该场景，并不等于已在用户机器通过。[官方测试清单](https://github.com/screenpipe/screenpipe/blob/main/docs/TESTING.md)。官方变更记录还描述 `screenpipe export --start/--end`、`POST /export` 产生按真实时间的 MP4，代替加速帧序列。[官方变更记录](https://github.com/screenpipe/screenpipe/blob/main/docs/mintlify/docs-mintlify-mig-tmp/changelog.mdx)。本轮未核实按物理屏独立导出、完整 24 小时导出限制、缺失画面究竟补黑还是沿用最后一帧，也未核实日期目录格式。因此适合列为优先试用候选，尚不能作为完全匹配的结论。

## 最小验收场景

1. 三屏同时录制，确认生成三路且各路内容、分辨率和身份正确。
2. 按 `3→1→2→3` 拔插并改变主屏和排列；同一物理屏前后文件应归入同一身份，屏幕编号变化不能串屏。
3. 合盖触发睡眠、唤醒、锁屏解锁；确认无需点击就恢复且输出文件可播放。
4. 跨午夜与长时间睡眠；查看第二天目录、绝对开始／结束时间及缺失原因。
5. 导出或回放整天：10:00 的画面确实位于 10:00，未录到的时段显示黑屏而不压缩时间、不冻结上一帧。

以上为验证要求，未在本轮执行。
