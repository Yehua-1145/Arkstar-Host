# Arkstar Host v1.1.3

把 AstrBot / Koishi / NoneBot2 / Yunzai 跑在旧安卓手机上，开箱即用。

本版对应 App 版本 **2.2.280（versionCode 448）**。

> 发布方式：新开 Release **v1.1.3**，三件套 + `SHA256SUMS-v1.1.3.txt` + 本文件。
> 本版 = `feat/tts-voice`（6 个 TTS 提交）+ 源码目录中的 `2.2.277-exp.4`（聊天路由修复）合并，
> 并保留 `2.2.279` 全部内容。发布包仍为 **debug 签名（CN=Botagent）**；框架包已重建为 exp.4 模板。
>
> **TTS 语音为预览功能（Preview）**：默认关闭（`voice_mode=false`、`tts_server_url` 为空，不配置不启用）；后续 TTS 新功能只在 `experimental` 分支开发，稳定线只修 bug。

## 一、TTS 语音回复（预览功能 Preview，默认关闭；CosyVoice2 → QQ 语音）

内置机器人可以把回复用 **日富美 / Hifumi** 的声音发成 QQ 语音。两种用法共用同一个 `tts_server_url`：

- **`send_voice` 工具**（`voice_mode=false`，默认）：正常文字回复；用户明确想听语音时，模型调用 `send_voice(text)`（≤200 字，仅主人可用；受限会话不下发该工具）。`tts_server_url` 为空时不注册该工具；
- **`voice_mode` 自动语音回复**（`voice_mode=true` 且 `tts_server_url` 非空）：对 QQ 的 AI 最终回复自动合成语音发出，不再发文字正文；命令、心跳/通知、定时推送仍走文字。代码块、Markdown 表格、含待发图片、内部错误、TTS 失败或语音发送失败时**自动回退文字**（发送失败不会重复发文字）；
- **控制台语音设置**：设置页「语音回复（CosyVoice2）」卡片可一键开关语音模式、填写 TTS 服务地址（校验 `http(s)://`，自动去掉尾部 `/`）；`/api/settings` 新增 `voice_mode`、`tts_server_url`；改动热生效；
- **配置热加载**：控制台保存的白名单、安全群、r18 名单、语音开关、TTS 地址等下一条消息/心跳即用新配置，**无需重启 `qq_bot`**；只有协议端连接类参数仍需重启；
- **PC 端 CosyVoice2 本地 TTS 服务**（不随仓库/APK 分发）：`POST /tts`（JSON `{"text": "..."}`）、`GET /tts?text=...`、`GET /health`，返回 24kHz 单声道 WAV。默认 `base_063` 参考音色、`speed=1.25`、过长停顿压到 0.40s、整段合成、固定 `seed=1234`；脚本与模型见 `docs/voice-tts.md` 第 3 节；
- **发送链路**：合成结果经 `qq_bot._voice_sender` 以 OneBot `record` 段发送，落盘 `/sdcard/Download/arkstar_voice_<ts>.wav`；依次尝试 `file://` → 纯路径 → `base64://`（本机 NapCat 实测只认 `base64://`，前两者失败后自动回退成功）；带成功/失败回执与临时 wav 7 天清理；
- **听感修复（2026-12-19）**：相邻句合并成 ≤200 字一段（通常整条回复只发 1 条语音）、省略号 `……` 不再拆句、超长单句硬切 ≤200；参考音色回到 `base_063`（用户偏好的日富美角色声线）、`speed=1.25`、停顿 0.40s。微调尝试（flow SFT + LLM LoRA）未切默认，保留 `COSY_MODEL_DIR` 可试听；详见 `docs/voice-tts.md` 第 8/9 节。

## 二、exp.4 聊天路由修复

修「普通聊天被能力分发 / 框架 AI 聊天截胡」和「自然说法误触发图片工具」：

- **能力分发只处理命令消息**：`aibot/qq_bot.py` 新增 `caps.dispatch_prefixes` 门禁（默认 `["/"]`，热读取）。消息去掉 `[CQ:...]`、开头 `@昵称`、首尾空白后，**只有以命令前缀开头**才尝试 `capability.dispatch`；普通文本直接走宿主技能/中间人/模型路径。`caps.dispatch_prefixes=[]` = 关闭能力分发；`/api/agent/chat` 复用同一条 `agent_reply`，自动生效；
- **框架 AI 聊天能力模式禁用**：宿主以 `ARKSTAR_FW_MODE=capability` 启动时，NoneBot2 的 `EXCLUDED_IN_CAPABILITY = {"ai_chat"}` + `plugins/ai_chat.py` 双保险（不注册普通聊天 matcher，`decide()` 返回 None，只保留 `/ping` `/ai` 命令）；Koishi、Yunzai 的 `plugins/arkstar-ai/index.js` 用 `capabilityOnly()` 在能力模式下停用整个插件（保留命令）；takeover 模式行为不变，AstrBot 不涉及；
- **DSML 脏回复兜底**：能力分发命中但框架回复含工具调用原文（`<||DSML||`、`｜｜DSML`、`<|tool▁…` 等）时视为 miss，记日志后继续走宿主模型，绝不把工具调用原文发给用户（`qq_bot.looks_like_tool_call_raw`）；
- **图片门控改为带 `/` 的命令**：`image_tool_prefixes = ["/来张图", "/搜发", "/搜车牌号"]`；全角 `／` 归一为 `/`，**保留**开头 `/`。不带 `/` 的「来张图」「搜发猫猫」一律拒绝；双层拦截（不下发工具 + 分发层硬拒绝）不变；拒绝文案：`当前消息不是图片请求（需以 /来张图、/搜发、/搜车牌号 开头）`；
- 配套：`config.default.json` / `config.example.json` 的 `caps.dispatch_prefixes` 与 `image_tool_prefixes` 默认值、控制台内置使用说明同步；框架包重建（`nonebot2` / `koishi` / `yunzai`，含 `PATCHES.md`、`VERIFY.md`）。

## 三、保留 2.2.279 全部内容

- **IPv4 优先**网络修复（IPv6 不可达网络模型调用 63.8s → 1.9s）；
- **模式切换自动重启**（控制台切换框架模式后自动拉起/重启对应服务）；
- **掉线通知 / 远程二维码 / 重试限流**：QQ 掉线或需要扫码时高优先级通知（一次掉线只提醒一次，online 后自动清除）；控制台横幅 + 大图二维码，支持远程 `GET /api/qq/qr` 取码；
- **协议端自愈**：协议端异常退出后按退避重试拉起，带限流；
- **官方通道默认关**：QQ 官方机器人通道需 AppID/AppSecret，默认关闭，不配置即走协议端；
- 以及 `2.2.278` 的全部修复与 `2.2.279` 的 `image_tool_prefixes`（现已改为带 `/` 的版本）等。

## 实测数据

- **7 天长稳**（小米 6 / LineageOS 18.1 / Android 11 / 6GB；窗口 2026-12-08 20:11 ~ 12-15 20:10，168 小时，60 秒采样；基线为 2.2.279 + exp.4 源码）：
  采样 **9943 条、0 缺口**；在线率 **43.5%**（约 72.8 小时）；QQ 掉线 **31 次**（平均约每 2.2 小时一次，非官方协议端回收）；单次会话中位 **1.85 小时**；内存可用均值 **3.15GB**；
  框架意外重启：AstrBot **10/9943**、Yunzai **4/9943**；**NoneBot2 自 12-14 起停用**（窗口后半段不计入，12-21 21:19 已手动恢复监控并拉起）。
  完整报告见 [`docs/longrun-7d.md`](../longrun-7d.md)；
- **TTS 验证**（详见 [`docs/voice-tts.md`](../voice-tts.md) 与 [`docs/verification-log.md`](../verification-log.md)）：
  - 单测 `tools/test_voice.py` **112 项全过**（mock TTS + mock OneBot，本次发布前复跑 112/112）；
  - V-2026-12-15-001~006：离线单测、合成服务、发送链路（`file://` → `base64://` 回退）、控制台 `/api/settings` 校验、`voice_mode` 真机自动语音（2 句 → 2 条语音送达）、配置热加载；
  - V-2026-12-19-001/002：听感修复（speed/停顿/参考音色/客户端合并）+ 手机侧 4 组样本合成 A/B；
  - 说明：真实 QQ 语音端到端在 12-15 通过；12-19 合并分段后的版本当时 QQ 离线，只做了手机侧合成与直连 NapCat 探针，**未做真实 QQ 语音端到端复验**，听感请以真机为准；
- **exp.4 / 路由与门控验证**（本次发布前复跑）：`test_image_gate` **65/65**、`test_agent_chat` **58/58**、`test_caps` **115/115**、`test_broker` **108/108**、`test_skill_dispatch` **23/23**、`test_skill_events` **66/66**、`test_mode_switch` PASS；此前 exp.4 的 NoneBot2 `test_capability_guard` **17/17**、Koishi/Yunzai 能力模式 node 冒烟 PASS；
- **构建校验**：`versionName=2.2.280` / `versionCode=448`（full/single 均由 `aapt dump badging` 确认）；`apksigner verify` v1/v2/v3 通过，证书 CN=**Botagent**；`zipalign -c 4` 通过；APK 内 `assets/aibot/{agent.py,qq_bot.py,webui.py,capability.py,config.default.json,…}`、`assets/{console.html,setup.html,runner.sh}` 与源码逐字节 SHA-256 一致；full 内 `assets/prebuilt_{nonebot2,koishi,yunzai}.tar.gz` 含 `EXCLUDED_IN_CAPABILITY` / `capability_only` / `capabilityOnly` 标记（与 `<构建目录>\assets\frameworks\` exp.4 模板 SHA-256 相同）；`preflight.py` 全部通过（仅 1 项预存警告：`console.html` > 160KB）。

## 已知限制

- **QQ 非官方协议端（NapCat）约每 2 小时被回收一次登录态**，需要重新扫码；7 天窗口内掉线 31 次，无法彻底规避（掉线通知/远程二维码/自动重连已做）；
- **TTS 需 PC 端 CosyVoice2/TTS 服务开机**并在局域网可访问（默认 `9890`），脚本与模型不随包分发；PC 关机时 `voice_mode` 自动回退文字、`send_voice` 返回失败，不影响普通聊天；
- **NoneBot2 能力模式不再提供 `/ping` `/ai`**：`ai_chat` 插件在能力模式整体不加载（Koishi/Yunzai 同样禁用 AI 聊天插件，仅保留命令）；要普通聊天请用宿主内置机器人或切 takeover 模式；
- **官方通道需 AppID/AppSecret**，默认关闭；不配置就走 QQ 协议端；
- **exp.4 9004 无法直接降级到 448**：Android 拒绝 versionCode 降低，请先卸载 exp.4 再安装正式版（会清空应用数据，卸载前备份 `config.json`）；v1.1.2（447）及更早 debug 签名包可被 448 直接覆盖升级；
- 7 天长稳数据为「2.2.279 + exp.4 源码」基线，不是 2.2.280 正式包的 7 天；且 NoneBot2 在窗口后半段停用；
- TTS 12-19 合并分段听感修复后未做真实 QQ 语音端到端验收（见上）。

## 下载

发布页：**https://github.com/Yehua-1145/Arkstar-Host/releases/tag/v1.1.3**

| 文件 | 说明 | 体积 | SHA-256（前 12 位） |
|---|---|---|---|
| `full.apk` | **全内置版（推荐）**：4 个框架已打进 APK，开箱即用 | 545.7 MB | `c37aa86cd0f0` |
| `single.apk` | **单机版**：内置机器人 + 控制台，不含框架包 | 359.9 MB | `e15ad16d83c3` |
| `frameworks.zip` | 框架包（2.2.280 exp.4 模板；单机版按需导入） | 185.8 MB | `c428babf23bf` |

三个文件均在本 Release 的资产里；同页还有 `SHA256SUMS-v1.1.3.txt` 与本文件 `RELEASE-v1.1.3.md`。

## 签名与升级

- 签名：**debug 签名**（`CN=Botagent`，证书 SHA-256 `A8:86:67…D1:62:16`），与 v1.1.2 发布包**同一证书**；系统提示"测试版应用"属正常；
- **v1.1.2（447）→ v1.1.3（448）可直接覆盖升级**，无需卸载，数据保留；更早的 debug 签名包（≤447）同样可直接升级；
- **从 exp.4（9004）→ 448 不能直接装**（`INSTALL_FAILED_VERSION_DOWNGRADE`）：请先卸载 exp.4，再安装正式版；卸载会清空应用数据（配置、会话、日志），请先备份 `config.json`；
- 正式签名（`CN=Arkstar Host`）变体不上传，只提供 debug 签名包。

## 文件校验

`SHA256SUMS-v1.1.3.txt` 逐项列出完整 SHA-256（格式：`<sha256>  <文件名>`），Windows 上可：

```powershell
Get-FileHash .\full.apk -Algorithm SHA256
# 或
certutil -hashfile .\full.apk SHA256
```

完整值：

```
c37aa86cd0f0ba7ba8d90afde34021f89c39a052cdc912da655747168f4a4bba  full.apk
e15ad16d83c339824b0f8f8f0f9a072376170c2cf42e2c7248d32354c0662b85  single.apk
c428babf23bff724e2fd3ca379b7f4327a9c60608b3e578b16201c30f57be755  frameworks.zip
```

## 文档与验证记录

- `CHANGELOG.md`：顶部新增 `## 2.2.280（2026-12-21，v1.1.3 正式版）`；
- `docs/voice-tts.md`：TTS 链路、配置、PC 服务、排错与微调记录；
- `docs/longrun-7d.md`：7 天在线长稳原始报告；
- `docs/verification-log.md`：`V-2026-12-21-025`（本版合并、7 天报告、构建与校验）；
- `docs/release-checklist.md`：v1.1.3 发布检查清单；
- `docs/image-tool-gate.md`：图片工具门控（带 `/` 版本）。

> 数据说明：`2.2.280` 正式包为本次在构建机（Windows）上编译并校验，**未 adb install**、未上设备、未 push、未上传 GitHub；真机验证数据来自 `2.2.279`、`2.2.277-exp.4` 与 TTS 实验源码。

## 附：7×24h 在线情况报告（2026-12-21，已脱敏）

- 摘要与完整报告见 README「7×24h 在线情况报告」章节。
- 文件：docs/online-report-2026-12-21.md / docs/online-report-2026-12-21.docx（Release 资产 Arkstar-7x24h-online-report-2026-12-21.docx）。
- 关键数据：有效观测 176.62h、在线 81.83h、在线率 46.33%、16 段在线、最长 23h25m、平均 5h07m。
