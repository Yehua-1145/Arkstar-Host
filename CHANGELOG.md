# 变更记录（CHANGELOG）

## 2.2.280（2026-12-21，v1.1.3 正式版）

> 正式版：versionName=2.2.280 / versionCode=448，对应 Release **v1.1.3**（upload280：full.apk / single.apk / frameworks.zip / SHA256SUMS-v1.1.3.txt / RELEASE-v1.1.3.md）。
> 本版 = `feat/tts-voice` 分支 6 个 TTS 提交 + 源码目录中的 `2.2.277-exp.4` 聊天路由修复合并；`2.2.279` 全部内容保留。
> **TTS 语音为预览功能（Preview）**：默认关闭（`voice_mode=false`、`tts_server_url` 为空）；后续 TTS 新功能只在 `experimental` 分支开发，稳定线只修 bug。
> 发布包使用 debug 签名（CN=Botagent）；框架包重建为 exp.4 模板。未 adb install / 未 push / 未上传 GitHub。

### 一、TTS 语音回复（CosyVoice2 → QQ 语音）

- **`send_voice(text)`**：Agent 把回复转成 QQ 语音（≤200 字，仅主人；受限会话不下发；`tts_server_url` 为空不注册该工具）；
- **`voice_mode` 自动语音回复**：`true` 且 `tts_server_url` 非空时，对 QQ 的 AI 最终回复自动合成语音发出；命令、心跳/通知、定时推送仍走文字；代码块、Markdown 表格、含待发图片、内部错误、TTS/发送失败均自动回退文字；
- **控制台语音设置**：设置页「语音回复（CosyVoice2）」卡片（`voice_mode`、`tts_server_url`，校验 `http(s)://` 并去尾部 `/`）；`/api/settings` 新增两项；保存热生效；
- **配置热加载**：白名单、安全群、r18 名单、语音开关、TTS 地址等下一条消息/心跳即用，无需重启 `qq_bot`；
- **PC 端 CosyVoice2 本地 TTS 服务**（不随仓库/APK 分发）：`POST /tts`、`GET /tts`、`GET /health`，24kHz 单声道 WAV；默认 `base_063` 参考音色 + `speed=1.25` + 停顿 0.40s + 整段合成 + 固定 `seed=1234`；
- **发送链路**：`qq_bot._voice_sender` 依次回退 `file://` → 纯路径 → `base64://`（本机 NapCat 实测只认 `base64://`）；带成功/失败回执与临时 wav 7 天清理；
- **听感修复**（2026-12-19）：相邻句合并为 ≤200 字一段（通常整条回复只发 1 条语音）、省略号 `……` 不拆句、超长单句硬切；flow SFT / LLM LoRA 微调未切默认（可用 `COSY_MODEL_DIR` 试听，见 `docs/voice-tts.md` 第 8/9 节）；
- **验证**：`tools/test_voice.py` 112/112；V-2026-12-15-001~006（含真机 `voice_mode` 自动语音 2 条送达、控制台 API 校验、热加载）；V-2026-12-19-001/002（听感修复 + 手机侧合成 A/B）；真实 QQ 语音端到端在 12-15 通过，12-19 合并分段后的版本当时 QQ 离线，仅做手机侧合成与直连 NapCat 探针。详见 `docs/voice-tts.md`、`docs/verification-log.md`。

### 二、exp.4 聊天路由修复（`2.2.277-exp.4` / 9004 并入）

- **能力分发只处理命令消息**：`aibot/qq_bot.py` 新增 `caps.dispatch_prefixes` 门禁（默认 `["/"]`，热读取）；只有以命令前缀开头的消息才尝试 `capability.dispatch`，普通聊天继续走宿主技能/中间人/模型路径；`[]` = 关闭能力分发；`/api/agent/chat` 复用同一条 `agent_reply`；
- **框架 AI 聊天能力模式禁用**：NoneBot2 `EXCLUDED_IN_CAPABILITY = {"ai_chat"}` + `plugins/ai_chat.py` 双保险（不注册普通聊天 matcher，`decide()` 返回 None，只保留 `/ping` `/ai` 命令）；Koishi、Yunzai 的 `plugins/arkstar-ai/index.js` 在 `ARKSTAR_FW_MODE=capability` / `capability_only` 下用 `capabilityOnly()` 停用整个插件；takeover 模式不变；AstrBot 不涉及；
- **DSML 误回复兜底**：能力分发命中但框架回复含工具调用原文（`<||DSML||`、`｜｜DSML`、`<|tool▁…` 等）时视为 miss，记日志后继续走宿主模型，绝不把工具调用原文发给用户（`qq_bot.looks_like_tool_call_raw`）；
- **图片工具门控前缀带 `/`**：`image_tool_prefixes = ["/来张图", "/搜发", "/搜车牌号"]`（全角 `／` 归一为 `/`，保留开头 `/`）；不带 `/` 的「来张图」「搜发猫猫」一律拒绝；双层拦截（不下发工具 + 分发层硬拒绝）不变；
- **验证**：`test_image_gate` 65/65、`test_agent_chat` 58/58、NoneBot2 `test_capability_guard` 17/17、Koishi/Yunzai 能力模式 node 冒烟 PASS；详见 `docs/image-tool-gate.md`。

### 三、保留 2.2.279 全部内容

IPv4 优先网络修复、模式切换自动重启、掉线通知 / 远程二维码 / 重试限流、协议端自愈、官方通道默认关，以及 `2.2.278` 全部修复。

### 四、实测数据与发布校验

- **7 天长稳**（基线 2.2.279 + exp.4 源码；2026-12-08 20:11 ~ 12-15 20:10，168 小时，60 秒采样）：采样 **9943 条、0 缺口**；在线率 **43.5%**；QQ 掉线 **31 次**；会话中位 **1.85 小时**；内存可用均值 **3.15GB**；AstrBot **10/9943**、Yunzai **4/9943**；**NoneBot2 自 12-14 起停用**（窗口后半段不计入；12-21 21:19 已手动恢复监控并拉起）。完整报告：`docs/longrun-7d.md`；
- **发布前复跑**（2026-12-21）：`test_voice` 112、`test_caps` 115、`test_broker` 108、`test_image_gate` 65、`test_agent_chat` 58、`test_skill_dispatch` 23、`test_skill_events` 66 全过；`test_mode_switch` PASS；
- **构建产物**：full 572,251,101 B（SHA-256 `c37aa86cd0f0…`）、single 377,399,449 B（`e15ad16d83c3…`）、frameworks 194,846,197 B（`c428babf23bf…`）；`aapt` 确认 versionName **2.2.280** / versionCode **448**；`apksigner` v1/v2/v3 通过、CN=**Botagent**；zipalign 通过；APK 内关键文件与源码 SHA-256 一致；full 内框架包含 `EXCLUDED_IN_CAPABILITY` / `capability_only` / `capabilityOnly` 标记；
- 详见 `docs/releases/RELEASE-v1.1.3.md`、`docs/verification-log.md` V-2026-12-21-025、`docs/release-checklist.md`。


## 2.2.277-exp.4（2026-12-13，实验版 9004 · 未发布）

> 实验版：versionName=2.2.277-exp.4 / versionCode=9004，只做构建机自测，不发布、不进更新通道。
> 本版修两个「聊天被能力/框架截胡」的问题，并把图片工具门控前缀改成带 `/` 的命令形式。

### 一、能力分发只处理命令消息（修「普通聊天被能力分发截胡」）

- **问题**：`agent_reply`（`/api/agent/chat` 与 qq_bot 收消息共用）对任何文本都先问能力桥；
  `caps.enabled=true` 时普通聊天（「晚上好」）会被框架的能力分发接走，甚至答非所问。
- **改法**：`aibot/qq_bot.py` 新增 `caps.dispatch_prefixes` 门禁（默认 `["/"]`，热读取）：
  - 消息去 `[CQ:...]` / 开头 `@昵称` / 首尾空白后，**只有以命令前缀开头**才尝试 `capability.dispatch`；
  - 普通文本直接跳过能力分发，继续走宿主的技能/中间人/模型路径；
  - `caps.dispatch_prefixes=[]` = 关闭能力分发（`caps.enabled` 仍为总开关）；
  - `webui.py` 的 `/api/agent/chat` 复用同一条 `qq_bot.agent_reply`，因此自动生效。
- **DSML 脏回复防御**：dispatch 命中但框架回复里含工具调用原文
  （`<||DSML||`、`｜｜DSML`、`<|tool▁…` 等）时视为 miss，记一条日志后继续走宿主模型，
  绝不把工具调用原文发给用户（`qq_bot.looks_like_tool_call_raw`）。
- **配置**：`aibot/config.default.json`、`config.example.json` 的 `caps` 段新增
  `"dispatch_prefixes": ["/"]` 与说明。

### 二、框架侧能力模式禁用普通聊天转发（修「宿主 ↔ 框架」递归）

- **问题**：宿主以 `ARKSTAR_FW_MODE=capability` 启动框架时，框架的 AI 聊天插件仍会把
  普通聊天转回宿主 `/api/agent/chat`，与能力分发叠加形成「宿主 → 框架 → 宿主」递归/双回复。
- **改法**（能力模式不转发；正常 takeover 模式行为不变）：
  - **NoneBot2** `bot.py`：`EXCLUDED_IN_CAPABILITY = {"ai_chat"}`，能力模式不加载 `ai_chat`；
    `plugins/ai_chat.py` 双保险：`capability_mode()` 命中时**不注册普通聊天 matcher**
    （只保留 `/ping`、`/ai` 命令），`decide()` 也直接返回 None；
  - **Koishi** `plugins/arkstar-ai/index.js`：`capabilityOnly()` 命中 `ARKSTAR_FW_MODE=capability`
    或配置 `capability_only` 时整个插件禁用（不注册聊天中间件，只保留命令）；
    `index.js` 在能力模式加载该插件时自动注入 `capability_only: true`；
  - **Yunzai** `plugins/arkstar-ai/index.js`：同样的 `capabilityOnly()`；能力模式 `init()`
    返回 `"return"` 跳过插件，`decide()` 恒返回 null；takeover 模式仍正常转发聊天。
  - AstrBot 无「普通聊天转宿主」逻辑，不涉及。
- **框架包**：重打 `nonebot2.fwpkg`、`koishi.fwpkg`、`yunzai.fwpkg` 并更新
  `<构建目录>\assets\frameworks\`；`nonebot2/PATCHES.md`、`VERIFY.md`、`koishi/PATCHES.md`、
  `yunzai/PATCHES.md` 记录改法与验证；新增 `nonebot2/test_capability_guard.py`（解包校验，17/17）。

### 三、图片工具门控前缀改为带 `/` 的命令（修「自然说法误触发」）

- 默认前缀：`image_tool_prefixes = ["/来张图", "/搜发", "/搜车牌号"]`（exp.3 是不带 `/` 的三词）；
- 清洗规则：去 CQ 码/@昵称/首尾空白，全角 `／` 归一为 `/`，**保留**开头 `/`；
  放行仍要求 `startswith(前缀)`，双层拦截（不下发工具 + 分发层硬拒绝）不变；
- 拒绝文案：`当前消息不是图片请求（需以 /来张图、/搜发、/搜车牌号 开头）`；
- **不带 `/` 的「来张图」「搜发猫猫」现在一律拒绝**（单测覆盖）；
- 同步：`aibot/agent.py`、`aibot/config.default.json`、`config.example.json`、
  `tools/test_image_gate.py`（61 → **65** 条）、`docs/image-tool-gate.md`、控制台使用说明
  （webui 内置指南改成 `/来张图` 等）。

### 四、验证与产物

- 单测：`tools/test_image_gate.py` **65/65**；`tools/test_agent_chat.py` **58/58**
  （新增命令前缀门禁、`caps.dispatch_prefixes` 热配置、全角 `/`、DSML 回退用例；
  顺手修了该测试里写死的旧 `SRC` 路径与临时 HOME 隔离）；
  `nonebot2/test_capability_guard.py` **17/17**（解包 fwpkg 校验包内改动 + 行为）；
  koishi/yunzai 能力模式 `node` 冒烟 PASS；`tools/preflight.py --fix` 全过。
- 产物：`<构建目录>\exp\Arkstar-Host-2.2.277-exp.4-full.apk`（full + 内置框架包，debug 签名，
  versionCode 9004）；`<构建目录>\exp\Arkstar-Frameworks-2.2.277-exp.4.zip`（重建，含新模板）。
  未 adb install / 未动设备（设备侧 ai_chat 由用户临时禁用，装机另行安排）。

## 2.2.279（2026-12-12，v1.1.2 正式版 · 替换 v1.1.2 资产）

> 本版 = `2.2.278` 正式版 + `2.2.277-exp.3`（图片工具前缀门控 + 能力分发超时 8s→3s）真机验证后并入，
> 并追加 **IPv4 优先**网络修复（部分网络 IPv6 不可达时模型调用 63.8s → 1.9s）。
> 正式包 versionName=2.2.279 / versionCode=447。
> 发布方式：**不新开 Release**，用本版三件套**替换已发布 GitHub Release `v1.1.2` 的资产**
> （`full.apk` / `single.apk` / `frameworks.zip` / `SHA256SUMS-v1.1.2.txt` / `RELEASE-v1.1.2.md`）。

### 一、图片工具前缀门控（本版核心，修「聊天乱发图 / 打包图」）

- 现象：普通聊天（如「晚上好」）被模型误判成图片请求，自动 `send_image` / `random_local_image` 发图，
  甚至调 `zip_files` 打包图片上传；
- 规则：每个 turn 取本轮用户消息，去掉 `[CQ:at,...]`（@机器人）、开头 `@昵称`、开头 `/`（含全角）与
  首尾空白后，`startswith(前缀)` 命中任一前缀才放行：默认 `["搜发", "来张图", "搜车牌号"]`；
  `config.json` 的 `image_tool_prefixes` 可改（热读取，改配置不用重启），空列表 `[]` = 禁用全部搜图工具，
  缺省/非法值回退默认三前缀；
- 双层拦截：
  1) 能力层：未放行时 `agent._tools_for_session()` **不把**搜图/发图/打包工具加入发给模型的 tools；
  2) 分发层：模型硬调时 `agent.execute_tool()` 返回
     `{"ok": false, "error": "当前消息不是图片请求（需以 搜发/来张图/搜车牌号 开头）"}`，绝不执行；
- 门控集合：定稿 8 个 `gallery_preview / eh_search / jm_search / web_search / send_image /
  send_image_file / zip_files / send_file`，另把同一图片链路的 `safe_preview / random_local_image /
  eh_safe_search / eh_download / jm_download / find_images` 一并纳入
  （不一起拦住，普通聊天仍可能被 `safe_preview` 自动发图）；
- 放行时行为不变（NORMAL/E/J/AUTO、访客 restricted 裁剪、成人图源授权逻辑都不动）；表情包、`run_shell`、
  文件读写、`screenshot`、`send_sms`、`set_volume`、`open_app`、无障碍/OCR/UI、`remember` 等不受门控；
- 日志：每轮 `IMGTOOL gate allow prefix=<命中前缀>` /
  `IMGTOOL gate deny prefix=<前缀集合> text=<清洗后文本，截断 30 字>`；
- 新增/改动：`aibot/agent.py`（门控实现）；`aibot/config.default.json`、`config.example.json`
  （`image_tool_prefixes`）；`tools/test_image_gate.py`（新增）；`tools/preflight.py`
  （`aibot/*.json` 一并同步进 buildtest，修 APK 内默认配置长期停留在旧版）；
  `tools/test_broker.py`、`tools/test_caps.py`（超时默认值）；`docs/image-tool-gate.md`（新增）、
  `docs/README.md`、`docs/experimental-backlog.md`（🧪）。

### 二、IPv4 优先（修「IPv6 不可达时模型调用卡 60 秒」）

- 现象：部分网络 IPv6 路由不可达，但 Python/requests 默认按解析顺序先连 IPv6，
  连接要等满超时才回退 IPv4；表现为软件内聊天「卡死」，实测 `/api/agent/chat`「你好」**63.8 秒**；
- 修复：`aibot/agent.py` 在 `socket.setdefaulttimeout(30)` 之后新增 `_prefer_ipv4()`——
  包装 `socket.getaddrinfo`，对 `AF_UNSPEC` 查询把 `AF_INET` 结果排到 `AF_INET6` 之前，
  IPv6 不可达时快速回退 IPv4；异常静默、不改其它行为，IPv6 可达网络仍可正常使用；
- 实测：同设备同网络 `/api/agent/chat`「你好」**63.8s → 1.9s**（V-2026-12-12-024）；
- 影响面：所有走 Python `socket` / `urllib` / `requests` 的出站请求（模型 API、市场抓取、
  插件下载等）统一受益，各调用点无需改动。

### 三、能力分发超时 8s → 3s（闲聊不再等框架）

- `aibot/capability.py`：`DEFAULT_TIMEOUT` 8.0 → **3.0**（`caps.timeout` 可覆盖，0.2~60s）；
- `aibot/plugin_broker.py`：`DEFAULT_TIMEOUT` 8.0 → **3.0**（`broker.timeout` 可覆盖，0.1~60s）；
- `config.default.json` / `config.example.json` 补 `caps.timeout` / `broker.timeout` 默认值与注释；
- `tools/test_broker.py`、`tools/test_caps.py` 的默认值断言/注释同步为 3.0。

### 四、真机验收与自测

- exp.3 真机（小米 6 / LineageOS 18.1 / Android 11 / 6GB）门控实测：
  `你好` / `晚上好` → `IMGTOOL gate deny`，SSE 无 tool 事件、**无图片上传**（本次修复目标）；
  `来张图` / `搜车牌号` / `搜发` → `IMGTOOL gate allow`，图片链路工具正常下发（V-2026-12-12-023）；
- 被测 exp.3 APK 内 `assets/aibot/{agent,capability,plugin_broker}.py`、`config.default.json`
  SHA256 与源码逐字节一致（85 个 aibot 文件），确认真机验证的就是待合并代码；
- 网络修复实测：IPv6 不可达网络下 `/api/agent/chat`「你好」**63.8s → 1.9s**（V-2026-12-12-024）；
- 构建机自测：`tools/test_image_gate.py` **61/61**、`tools/test_broker.py` **108/108**、
  `tools/test_caps.py` **114/114**；`tools/preflight.py --fix` 全部通过（1 项 console.html 体积告警，正常）。

### 五、发布产物（<构建目录>\release\upload279\）

- 构建：`build-two-editions.ps1 -Edition both -PackFrameworkZip -Version 2.2.279`
  （构建时临时移走 `release-keystore.properties` 强制 debug 签名，构建后恢复）；
- `full.apk` 全内置版 / `single.apk` 单机版 / `frameworks.zip` 框架包：
  `full.apk` 545.7 MB（572,226,525 B）/ `single.apk` 359.9 MB（377,374,873 B）/ `frameworks.zip` 185.8 MB（194,847,317 B）；
- 签名：debug 证书 `CN=Botagent`（SHA-256 `A8:86:67…D1:62:16`），与 v1.1.1 / v1.1.2 发布包同证书，
  可覆盖升级（versionCode 447 > 446/444）；
- 校验：versionName=2.2.279 / versionCode=447；`SHA256SUMS-v1.1.2.txt` 与三件产物一致；
- **未上传 GitHub、未 push、未 adb install**。

## 2.2.277-exp.3（2026-12-12，实验版，不发布，C 级）

> 单一目的：修「普通聊天（如「晚上好」）被模型误判成图片请求、自动发图 / 打包图片」。
> 实验版 versionCode=9003，不进更新通道；真机验收通过后才考虑并回正式版。

### 一、搜图类工具前缀门控（用户定稿）

- 规则：每个 turn 取本轮用户消息，去掉 `[CQ:at,...]`（@机器人）、开头的 `@昵称`、
  开头的 `/`（含全角）与首尾空白后，`startswith(前缀)` 命中任一前缀才放行：
  默认 `["搜发", "来张图", "搜车牌号"]`；`config.json` 的 `image_tool_prefixes` 可改（热读取，
  改配置不用重启），空列表 `[]` = 禁用全部搜图工具；缺省/非法值回退默认三前缀。
- 双层拦截：
  1) 能力层：未放行时 `agent._tools_for_session()` **不把**搜图/发图/打包工具加入发给模型的 tools；
  2) 分发层：模型硬调时 `agent.execute_tool()` 返回
     `{"ok": false, "error": "当前消息不是图片请求（需以 搜发/来张图/搜车牌号 开头）"}`，绝不执行。
  放行时行为不变：NORMAL / E / J / AUTO 模式、访客（restricted）权限裁剪、成人图源授权逻辑都不动。
- 门控集合：定稿 8 个 `gallery_preview / eh_search / jm_search / web_search /
  send_image / send_image_file / zip_files / send_file`，另把同一图片链路的
  `safe_preview / random_local_image / eh_safe_search / eh_download / jm_download / find_images`
  一并纳入（否则普通聊天仍可能被 `safe_preview` 自动发图）。
- 不受门控：表情包（走 QQ 通道/插件层，不是 agent tool）、`run_shell`、文件读写、
  `screenshot`、`send_sms`、`set_volume`、`open_app`、无障碍/OCR/UI、`remember` 等。
- 日志：每轮打印 `IMGTOOL gate allow prefix=<命中前缀>` 或
  `IMGTOOL gate deny prefix=<前缀集合> text=<清洗后文本，截断 30 字>`。
- 新增/改动文件：`aibot/agent.py`（门控实现）；`aibot/config.default.json`、
  `config.example.json`（`image_tool_prefixes`）；`tools/test_image_gate.py`（新增）；
  `tools/preflight.py`（`aibot/*.json` 一并同步进 buildtest）；`tools/test_broker.py`、
  `tools/test_caps.py`（超时默认值）；`docs/image-tool-gate.md`（新增）、
  `docs/README.md`、`docs/experimental-backlog.md`（🧪）。

### 二、能力分发超时 8s → 3s（闲聊不该等框架）

- `aibot/capability.py`：`DEFAULT_TIMEOUT` 8.0 → **3.0**（`caps.timeout` 可覆盖，0.2~60s）；
- `aibot/plugin_broker.py`：`DEFAULT_TIMEOUT` 8.0 → **3.0**（`broker.timeout` 可覆盖，0.1~60s）；
- `config.default.json` / `config.example.json` 补 `caps.timeout` / `broker.timeout` 默认值与注释；
- `tools/test_broker.py` 默认值断言同步为 3.0，`tools/test_caps.py` 注释同步。

### 三、自测（构建机，未 adb install、未动设备）

- `tools/test_image_gate.py` **61/61** 通过（前缀匹配 / 去 @ 与斜杠 / 空配置 /
  工具列表过滤 / 硬校验 JSON / 非图片工具不受影响 / 热读取 / 日志格式）；
- 相邻模块回归：`tools/test_broker.py` **108/108**、`tools/test_caps.py` **114/114** 通过
  （含超时默认值改为 3.0 的断言）；
- `tools/preflight.py --fix` 全过（Python 语法+未定义名、JS、javac、密钥、assets、同步、版本）；
  同时修了 preflight 同步遗漏：`aibot/*.json`（如 `config.default.json`）之前不同步进
  buildtest，导致 APK 内默认配置长期停在旧版；现在与 `.py` 一起同步；
- 构建产物：`<构建目录>\exp\Arkstar-Host-2.2.277-exp.3-full.apk`
  - 大小 **572,226,525 B**（545.7 MB），SHA256
    `fcb18bfe5b0810a12fe73e6c1c17b12a88844ec83537881b68529c6f4bb33028`；
  - versionName=`2.2.277-exp.3` / versionCode=`9003`；APK 内框架包
    astrbot/demo/koishi/nonebot2/yunzai，`assets/aibot/` 85 个文件；
  - **debug 签名**：CN=Botagent，cert SHA-256
    `a886674ee71b265062a53175f3d33c3fa3435c65b6e12257776cc45751d16216`（与 debug.keystore 一致）；
  - APK 内 `assets/aibot/{agent,capability,plugin_broker}.py`、`config.default.json`
    解包 SHA256 与源码一致（门控代码与默认前缀已进包）；
  - 构建前临时移走 `<构建目录>\release-keystore.properties` 强制 debug 签名，构建后已恢复；
- 版本元数据：`version.json`、`apk_src_v2/AndroidManifest.xml`、
  `<构建目录>\AndroidManifest.xml` 均为 `2.2.277-exp.3` / `9003`；
- **未 push、未 adb install、未动设备**（设备保持 exp.2 验证版本）。

## 2.2.278（2026-12-12，v1.1.2 正式版）

> 本版 = `2.2.277` 基线 + `2.2.278` 官方 QQ Bot 通道（初版 12-10 构建）
> + `2.2.277-exp.1`（协议端快速登录重试）+ `2.2.277-exp.2`（模式切换自动重启框架）**两项实验特性合并入库**
> （exp.2 已真机验证通过）。正式包 versionName=2.2.278 / versionCode=446。

### 一、模式切换自动重启框架（exp.2 并入，修双收消息）

- 根因：`bot_mode.txt` 只决定内置机器人跑不跑，**不改变已运行框架的启动参数**（`ARKSTAR_FW_MODE`、
  AstrBot aiocqhttp 平台开关、是否依赖 3001）；切回 builtin 后旧 takeover 框架仍连 3001 → 双收消息；
- 修复：新增「生效模式」`Frameworks.effectiveMode`（builtin 时框架强制 capability，framework 时按单框架
  「接管/仅能力」启动）；模式**真正变化**时自动重启运行中框架（先全 stop 再全 start，总预算 180s，
  失败只记日志不阻塞）；`framework` 下单框架「接管↔仅能力」变化只重启该框架；重复同值不重启；
  控制通道只用 App 内 Java 接口，不 `am force-stop`、不重启 App、不重启协议端；
- UI：控制台「正在重启框架…（进度）」+ 完成 toast 摘要，页面重进可接续；框架卡片模式切换解析 JSON 提示自动重启；
- 新增/改动文件：`aibot/mode_switch.py`（新增）、`ModeSwitchManager.java`（新增）、`aibot/webui.py`、
  `Frameworks.java`、`MainActivity.java`、`BotService.java`、`RuntimeManager.java`（+mode_switch.py）、
  `NativeMainActivity.java`、`apk_src_v2/assets/console.html`；
- 真机验证（小米 6 / Android 11 / 6GB，exp.2 装机包）：builtin→framework **67.1s**、
  framework→builtin **63.2s**、切回后**无双收消息**、能力桥 **6198 正常**（V-2026-12-12-022）。

### 二、协议端快速登录重试（exp.1 并入，默认启用）

- need_qr 持续 ≥15 分钟或 10 分钟内登录失败 ≥5 次 → 停协议端后，**每 30 分钟快速登录一次**
  （只重启协议端，不生成/刷新二维码），预算 6h / 最多 12 次；成功即清 guard/need_qr/通知；
  用完保留 need_qr 并补一条「多次重试失败，请扫码」；
- 扫码/验证中（`qrcode_scanned`/`initializing`/`captcha`/`verification`/`new_device`）自动让路，
  用户手动扫码/重启优先；`proto_retry.enabled=false` 时与 2.2.277 行为完全一致；
- 新增/改动文件：`ProtoRetryPolicy.java`（新增）、`ProtocolHeal.java`、`AlertNotifier.java`（id=2004）、
  `ProcessJanitor.napPhase()`、`config.example.json`；单测 `tools/test_proto_retry.py` 27/27；
- 真实「掉线→guard→30 分钟重试」全流程待下一次真实掉线观察（exp.2 验证期间协议端保持在线未触发）。

### 三、腾讯官方 QQ Bot 通道（初版 2.2.278，默认关闭）

- 新增 `aibot/official_channel.py`：Token 获取（7200s，提前 60s 刷新）、WS 连接（op10 Hello → op2 Identify →
  op1 心跳/op11 ACK，指数退避重连）、群 @ / 单聊事件解析、纯文本发送、被动窗口/20 条每分钟配额；
- 配置 `official_bot = {enabled:false, app_id, client_secret, intents:33554432, owner_openids:[]}`，
  `proto_backend` 增加 `official`；**默认关闭**，只有 enabled 且 AppID/Secret 都填了才切换，否则回退 NapCat；
  官方模式不连 NapCat 3001、跳过健康检查/自愈，避免双回复；图片回复降级为纯文本；
- WebUI：`/api/official/config`（secret 打码回显）、`/api/official/status`；控制台「设置」页新增通道卡片；
- 打包：`RuntimeManager.AIBOT_FILES` 增加 `official_channel.py`；`aibot/config.default.json`、
  `config.example.json` 增加 `official_bot` 段；
- 文档 `docs/official-bot-channel.md`（注册/配置/限制/WebUI API/待验证清单）；
  单测 `tools/test_official_channel.py` 15/15；真实 AppID 联调待用户配置后完成。

### 四、实测数据（发布说明引用）

- 68.4h 长稳（V-2026-12-11-021 / `docs/longrun-2.2.277.md`）：采样 **4049 条、0 缺口**、
  四框架非全 running 仅 1 次、内存可用均值 **3.23GB**、温度均值 24.6℃；
- 模式切换 **60~70 秒**量级（67.1s / 63.2s），exp.2 真机验证通过；
- 协议端 900s 自愈死循环修复（2.2.276）：1000s+ 观察 0 掉线、900s 超时点无杀进程；
- QQ 非官方协议端会话被服务端回收约 2~3h/次（中位 2.3h），属服务端策略。

### 五、构建产物（2.2.278 / versionCode 446，debug 签名 CN=Botagent）

- 发布目录：`<构建目录>\release\upload278\`（full.apk / single.apk / frameworks.zip /
  SHA256SUMS-v1.1.2.txt / RELEASE-v1.1.2.md）；
- full.apk：572,218,188 B（545.7 MB），SHA256
  `1d062d54e02173a5940dce5e80d1790dbdd58eda7daadeeac7a309358b71a642`，APK 内框架包
  astrbot/demo/koishi/nonebot2/yunzai；
- single.apk：377,370,632 B（359.9 MB），SHA256
  `473f110f03ad88a38c0326ba475f306e567f346604d2fb7be5ad709295593a6d`，无框架包；
- frameworks.zip：194,847,316 B（185.8 MB），SHA256
  `faa07ddf19a5316e60f63259b8edc79d8601ca7447da1054ba9c0b9ec718adf8`，14 条目、无反斜杠条目；
- 校验：两 APK `versionName=2.2.278 / versionCode=446`；`apksigner` 证书 CN=Botagent，
  SHA-256 `A8:86:67:4E:E7:1B:26:50:62:A5:31:75:F3:D3:3C:3F:A3:43:5C:65:B6:E1:22:57:77:6C:C4:57:51:D1:62:16`
  （与 2.2.276 / 2.2.277 发布包同证书 → 可覆盖升级）；SHA256SUMS-v1.1.2.txt 与三件套一致；
- APK 内 `assets/aibot/{mode_switch,official_channel,webui,qq_bot}.py`、`config.default.json`、
  `assets/console.html` 与源码 SHA256 一致；dex 含 `ModeSwitchManager`/`MODE switch `/`restart frameworks`/
  `modeSwitchState`/`ProtoRetryPolicy`/`official_channel` 符号；
- 构建前临时移走 `release-keystore.properties` 强制 debug 签名，构建后已恢复；
  **未上传 GitHub、未 push、未 adb install**（设备保持 exp.2 验证版本不动）。

### 六、版本元数据与文档

- `version.json`：version=2.2.278 / code=446 / versionCode=446；
- `apk_src_v2/AndroidManifest.xml`：versionName=2.2.278 / versionCode=446；
- 新增文档：`docs/mode-switch.md`、`docs/official-bot-channel.md`、`docs/proto-retry.md`、
  `docs/experimental-backlog.md`（`docs/README.md` 索引更新）；
- `docs/releases/RELEASE-v1.1.2.md` 更新为 2.2.278；`README.md` / `docs/release-checklist.md` 版本口径同步；
- 仓库（main）：exp.1 / exp.2 / 官方通道改动与新文档已同步（逐文件 SHA256 一致）；experimental 分支未动。

## 2.2.277-exp.2（实验版，不发布，C 线）

- 模式切换自动重启框架（修 2026-12-12 发现的「切回内置机器人后 AstrBot 仍 takeover、双收消息」）：
  - 根因：`bot_mode.txt` 只决定内置机器人跑不跑，已运行框架的启动参数（`ARKSTAR_FW_MODE`、
    AstrBot aiocqhttp 平台开关、是否依赖 3001）不会变；切回 builtin 后旧 takeover 框架仍连着 3001；
  - 新增「生效模式」：`builtin` 时框架一律按 **capability** 启动（不接 OneBot、AstrBot 关平台），
    `framework` 时按单框架「接管/仅能力」配置启动（`Frameworks.effectiveMode`）；
  - 模式**真正变化**时自动重启：`builtin ↔ framework` 重启全部运行中的框架（先全 stop 再全 start）；
    `framework` 下单框架「接管↔仅能力」变化只重启该框架；重复设置相同值不重启；
    没有运行中的框架只记日志不启动；失败只记日志、不阻塞模式切换（总等待预算 180s）；
  - 控制通道只用 App 内 Java 接口（`Frameworks.stop/start`），不用 `fw_sleep/fw_wake`
    （那两个只服务空闲休眠/唤醒），不 `am force-stop`、不重启 App、不重启协议端；
    AstrBot takeover 启动的 `ensureAstrBotBridge` 在无界面上下文（模式切换路径）改为
    写配置但跳过协议端重启；
  - UI（控制台）：切换期间显示「正在重启框架…（进度）」并轮询 `modeSwitchState()`，
    完成 toast 摘要（已重启/排队/未就绪）；页面重进可接续显示；框架卡片模式切换解析 JSON 并提示自动重启；
  - 日志：Java logcat/botagent `MODE switch <to><-<from> restart frameworks: [ids]`
    + 完成行 `ready/queued/failed/elapsed`；Python webui `[mode] MODE switch ...`；
  - 状态/请求文件：`files/aibot/mode_switch_state.json` / `mode_switch_req.json`；
  - 旧值兼容：`bot_mode.txt` 的 `astrbot` 仍映射为 `framework`；`bot_mode.txt` 改为原子写。
- 新增/改动文件：`aibot/mode_switch.py`（新增，纯逻辑）、`aibot/webui.py`（/api/settings bot_mode
  分支：真正变化才写请求/日志/停内置机器人）、`ModeSwitchManager.java`（新增）、
  `Frameworks.java`（effectiveMode + 启动/等待/状态接入 + frameworkModeSet 返回 previous/running +
  桥接无界面跳过协议端重启）、`MainActivity.java`（`modeSwitchState()` 桥 + 单框架模式自动重启）、
  `BotService.java`（启动模式切换监听）、`RuntimeManager.AIBOT_FILES`（+mode_switch.py）、
  `NativeMainActivity.java`（原生控制页提示）、`console.html`（进度/轮询/toast）
- 文档：新增 `docs/mode-switch.md`（行为/边界/日志/回滚/已验证-未验证）、
  `docs/experimental-backlog.md`（本特性标 🧪）；`docs/README.md` 索引
- 自测（构建机，**未 adb install、未动设备**）：
  - `tools/test_mode_switch.py` 10/10 断言通过（归一化/astrbot 兼容/同值不切换/请求体/running id）；
  - console.html 内嵌 JS `node --check`、Python `py_compile`/pyflakes（无新增未定义名）、
    全部 Java `javac -source 8 -target 8` + android-34 编译通过；
  - `tools/preflight.py --fix` 全过（含源码→buildtest 同步）
- 版本元数据：version.json（version=2.2.277-exp.2 / versionCode=9002）；
  apk_src_v2/AndroidManifest.xml（versionName=2.2.277-exp.2 / versionCode=9002）
- 构建产物（实验版，不进发布通道）：`<构建目录>\exp\Arkstar-Host-2.2.277-exp.2-full.apk`，
  572,218,188 B（545.7 MB），SHA256
  `86e25e2f5bc6bd9b4c6f6395714d5b24f03198591453f9c30067d51afcbae97a`；
  full 版（APK 内框架包 astrbot/demo/koishi/nonebot2/yunzai），
  **debug 签名**（CN=Botagent，cert SHA256 `a886674e...` 与 `debug.keystore` 一致，非正式 key）；
  versionName=2.2.277-exp.2 / versionCode=9002；classes.dex 含
  `ModeSwitchManager`/`MODE switch `/`restart frameworks`/`modeSwitchState` 符号；
  `assets/aibot/mode_switch.py|webui.py`、`assets/console.html` 与源码 SHA256 一致
  （构建前临时移走 `release-keystore.properties` 强制 debug 签名，构建后已恢复）
- 未验证（设备正做 NapCat 长稳只读观察，本轮明确不装机）：真机 builtin↔framework 切换后是否
  消除双收消息、AstrBot 平台禁用是否生效、四框架重启耗时/低内存表现、协议端离线排队、
  单框架接管↔仅能力互换
- → 后续：设备安装 exp.2 后**真机验证通过**（builtin→framework 67.1s、framework→builtin 63.2s、
  无双收、桥 6198 正常，见 V-2026-12-12-022），已并入 `2.2.278` 正式版。

## 2.2.277-exp.1（实验版，不发布，C 线）

- 低速快速登录重试（替代「need_qr 15 分钟停协议端后死等人工扫码」）：
  - 触发：沿用 2.2.277 的 guard 条件（need_qr 持续 ≥15 分钟 或 10 分钟内登录失败 ≥5 次）
    → 记 `proto_guard.flag`、停协议端、发「已停止自动重试」通知（不变）；
  - 新增：停止后每 `interval_min`（默认 30 分钟）尝试一次**快速登录**——只走
    `ProtocolHeal.StartTask` 重启协议端（脚本里 `NAPCAT_QUICK_ACCOUNT` 用历史账号免扫码登录），
    **不生成/不刷新二维码**（不移动 `.napcat_secret`、不删 `qrcode.png`、不调用任何出码入口）；
    每次观察窗口 3 分钟（10s 轮询 nap_state / 3001）；
  - 成功 online → 立即清 `need_qr.flag`/`proto_guard.flag`/通知/重试状态，恢复正常；
  - 失败 → 记录日志（`files/aibot/proto_retry.log`：时间|attempt|result）→ 再把协议端停回去，
    保持停止态等下一个间隔；预算 = `max_hours`（默认 6 小时）且最多 12 次（6h ÷ 30min，
    两者任一先到即停），用完后保留 need_qr，并补一条「多次重试失败，请扫码」高优先级通知（只补一次）；
  - 串行保证：`IN_RETRY` + `IN_HEAL` 双保护，尝试前先清残留并等自愈线程退出，
    **不会并发重启**；协议端已 online（含 3001 已监听）或用户正在扫码/验证
    （qrcode_scanned/initializing/captcha/verification/verify/new_device）时不打断、不消耗次数；
  - 用户介入优先：`clearNeedQrForRestart`（App 扫码/重启）与 webui `_clear_need_qr`
    （restart_napcat/qr_restart/relogin）会删重试状态，正在跑的尝试检测到后放弃、不杀协议端
- 配置（`files/aibot/config.json`，缺省即实验默认）：`proto_retry = {enabled:true,
  interval_min:30, max_hours:6}`；`interval_min` 夹取 10~1440、`max_hours` 夹取 1~72，
  非法回退默认；`enabled=false` 时与 2.2.277 行为完全一致（不建状态、不重试、只等人工扫码）
- 新增/改动文件：`apk_src_v2/src/com/botagent/ProtoRetryPolicy.java`（新增，纯调度策略，
  无 Android 依赖）、`ProtocolHeal.java`（重试调度/状态/日志/清理）、`AlertNotifier.java`
  （新增「多次重试失败」通知 id=2004 + 独立去重标记 `retry_exhausted.flag`）、
  `ProcessJanitor.napPhase()`（读 webui nap_phase 用于「扫码中不打断」）
- 文档：新增 `docs/proto-retry.md`（策略/配置/状态文件/风险/回滚/已验证-未验证）；
  `config.example.json` 增加 `proto_retry` 段
- 自测（构建机，**未 adb install、未动设备**）：
  - `tools/test_proto_retry.py`：javac+java 跑 `ProtoRetryPolicyTest` 27/27 断言通过
    （默认值/夹取/12 次预算/6h 边界/时钟回拨/自定义 10min×1h）；
  - `tools/preflight.py --fix`：Python 66 文件/JS/Java 编译、密钥扫描、assets 卫生、
    源码→buildtest 同步、版本一致性**全过**；
  - APK 校验：versionName=2.2.277-exp.1 / versionCode=9001，debug 签名
    （CN=Botagent，cert SHA256 `a886674e...` 与 `debug.keystore` 一致，**非正式 key**）；
    classes.dex 含 `ProtoRetryPolicy`/`proto_retry.state`/`retry_exhausted.flag` 符号；
    `assets/aibot/qq_bot.py|webui.py|config.default.json|proto_restart.py` 与源码 SHA256 一致
    （**Python 侧零改动，NapCat 在线路径零变化**）
- 版本元数据：version.json（version=2.2.277-exp.1 / versionCode=9001）；
  apk_src_v2/AndroidManifest.xml（versionName=2.2.277-exp.1 / versionCode=9001）
- 构建产物（实验版，不进发布通道）：`<构建目录>\exp\Arkstar-Host-2.2.277-exp.1-full.apk`，
  572,205,729 B（545.7 MB），SHA256 `e4d6fb46dd6a6dce05765015ed63b8e30bab5480a8f22f54b208201ca08907f2`；
  full 版（APK 内框架包 astrbot/demo/koishi/nonebot2/yunzai），debug 签名
- 未验证（本轮明确不做，设备正做 NapCat 参数实验）：真机「掉线→guard→30 分钟一次快速登录」
  全流程、真实风控下快速登录成功率、用户扫码与重试收尾竞态；正式版是否启用需单独评审
- → 后续：已并入 `2.2.278` 正式版（默认 `enabled=true`，可用配置关闭；真实掉线重试全流程仍待长稳观察）。

## 2.2.278 初版构建（2026-12-10，未发布，versionCode 445）

- 新增腾讯官方 QQ 机器人通道（C 线，**默认关闭**）：`aibot/official_channel.py`
  - Token：`POST https://api.bot.qq.com/app/getAppAccessToken`（appId/clientSecret）→
    access_token（7200s，提前 60s 刷新），请求头 `Authorization: QQBot <token>`
  - WS：`GET /gateway` → op10 Hello → op2 Identify（token=`QQBot <token>`，
    intents=33554432 / `GROUP_AND_C2C_EVENT`）→ op1 心跳 / op11 ACK；断线 3/5/10/20/30/60s
    指数退避重连；op7/op9 主动重连（op6 Resume 未实现，断线期间事件会丢）
  - 事件：`GROUP_AT_MESSAGE_CREATE`（群 @）/ `C2C_MESSAGE_CREATE`（单聊）；
    解析 group_openid / member_openid / content / id
  - 发送：群 `POST /v2/groups/{group_openid}/messages`、单聊
    `POST /v2/users/{openid}/messages`，body `{content, msg_type:0, msg_id, msg_seq}`；
    本轮只做纯文本（图片/富媒体未接，改回文字）；CQ 码发送前清理
  - 配额：被动回复群 5 次/60min、单聊 4 次/60min；主动消息 20 条/分钟、1000 条/群/天；
    超限/接口错误只记日志并返回失败，不崩溃
  - 状态落盘 `files/aibot/official_status.json`（connected / bot_name / last_error / 计数），供 WebUI 读取
- 配置（`config.json` 新增 section，默认关闭）：`official_bot = {enabled:false, app_id:"",
  client_secret:"", intents:33554432, owner_openids:[]}`；`proto_backend` 增加 `official` 选项。
  只有 enabled 且 AppID/Secret 都填了才切换到官方通道；只开开关不填密钥会回退 NapCat（避免弄哑）
- `qq_bot.py` 集成：official 启用时启动官方通道线程，事件合成 OneBot v11 事件走现有
  技能→能力路由→模型管线，回复经官方 API 发回；openid→稳定数字 uid 映射（owner_openids 映射主人），
  group_openid→稳定 gid 并在 @ 时动态放行；official 模式下**不连 NapCat 3001**、
  跳过 NapCat 健康检查/自愈，避免双回复；默认关闭时全部为死代码，现有 NapCat 链路不变
  - 官方模式图片回复降级为纯文本（`_reply` / `QQStream.finish` / `_send_images` 加开关分支）
- WebUI：`GET/POST /api/official/config`（secret 回显打码，空/****** 表示不修改）、
  `GET /api/official/status`；控制台「设置」页新增「官方 QQ 机器人（备用通道）」卡片
  （开关 / AppID / ClientSecret / 主人 openid / 保存 / 状态 / 说明）
- 打包：`RuntimeManager.AIBOT_FILES` 增加 `official_channel.py`；
  `aibot/config.default.json` 与 `config.example.json` 增加 `official_bot` 段
- 文档：新增 `docs/official-bot-channel.md`（注册/配置/限制/与 NapCat 关系/WebUI API/测试步骤/待验证清单）；
  `docs/proto-backends.md` 补充 official 后端说明
- 自测：`tools/test_official_channel.py` 15/15 通过（配置归一化、token 缓存/提前刷新、
  WS 帧解析与事件分发、发送 path/body、被动窗口与 20/min 配额、OneBotShim 回执；
  不需要 AppID、不连腾讯）；preflight 全过
- 版本元数据：version.json（version=2.2.278 / code=445 / versionCode=445）；
  apk_src_v2/AndroidManifest.xml（versionName=2.2.278 / versionCode=445）
- 构建：full 版 debug 签名 APK（CN=Botagent，与 2.2.276/2.2.277 发布包同证书，可覆盖升级）：
  `<构建目录>\Arkstar-Host-2.2.278-full.apk`，572,201,633 B（545.7 MB），
  SHA256 `50835d2eb5ab412ac09c20e42f5a0a2ac949a0b05f1b49199856e1c7cb4f4514`；
  APK 内 `assets/aibot/official_channel.py` / `qq_bot.py` / `webui.py` / `console.html`
  与源码一致；versionCode=445 / versionName=2.2.278；**未 adb install、未动设备**
  → 该 445 初版仅内部构建，正式发布以 446 为准（同名路径已被 2.2.278/446 正式包覆盖）。
- 待验证（用户后续配置真实 AppID 后做）：真实 token / WS READY / 群 @ / 单聊收发 /
  被动窗口超限日志 / 断线重连 / 关开关回退 NapCat；真机联调时建议先保持 `proto_backend=napcat`

## 2.2.277（2026-12-09）

- P0 掉线通知（Java）：新增 `AlertNotifier`，独立 Channel `arkstar_alerts`（IMPORTANCE_HIGH）；
  `ProtocolHeal.tick` 在 `nap_state=logged_out/waiting_qrcode/generating_qrcode` 时发
  「Arkstar：QQ 掉线，需要扫码 / 点击打开 App 扫码恢复」，点击打开 MainActivity；
  `files/aibot/qq_alert.flag` 去重（同一次掉线只提醒一次），恢复 online 后清状态并撤通知
- 调试入口：`adb shell am start -n com.botagent/.MainActivity --es notify_test 1` 发测试通知；
  MainActivity 加 `launchMode=singleTop`（保证 am start 走 onNewIntent），onCreate/onNewIntent/onResume 三处消费 extra
- 远程二维码（Python+前端）：`GET /api/qq/qr` 返回当前二维码 PNG（`QR_CANDIDATES/_qr_path`，
  mtime>150s 或缺失 → 404 `{"ok":false,"error":"no_fresh_qr"}`，鉴权同其它 API）；
  `/api/qq` 新增 `need_qr`（读 `need_qr.flag`）/`need_qr_age`/`need_qr_ts`/`qr_fresh`/`qr_file_age`/`qr_url`
- 控制台概览：need_qr 时显示醒目横幅「QQ 已掉线 · 需要扫码」+ 大图二维码（img 指向 `/api/qq/qr`）
  +「刷新二维码」「打开扫码页」按钮；恢复在线后自动隐藏（真机截图验证）
- 登录失败重试限制（Java）：`ProtocolHeal.tick` 统计 napcat-run.log 本次掉线后 Login 失败行数；
  10 分钟内失败 ≥5 次 或 `need_qr` 持续 ≥15 分钟 → TERM→3s→KILL 协议端进程组
  （napcat-run/qq/dbus/Xvfb，复用 `ProcessJanitor.killProtocolResidue`），写 `files/aibot/proto_guard.flag`，
  保留 need_qr，之后不再自动重启；`requestStart` 见 guard 直接返回
- 用户在「扫码」/restart_napcat/qr_restart/relogin 时先清 need_qr/guard/日志偏移再重启：
  新增 `ProtocolHeal.clearNeedQrForRestart`（Java 扫码重启路径）+ `webui._clear_need_qr`（Python 动作/重登路径）
- 版本元数据：version.json（version=2.2.277 / code=444 / versionCode=444）；
  apk_src_v2/AndroidManifest.xml（versionName=2.2.277 / versionCode=444）
- 真机验证（<设备序列号> / Android 11 / MIUI）：安装 2.2.277(444) 后 QQ 恢复在线、四框架 running、
  长稳监控未被中断；`notify_test` 实测 `arkstar_alerts` importance=4 通知已投递；
  `/api/qq` 字段与 `/api/qq/qr` 404/200 分支、控制台横幅+二维码显示/自动隐藏均截图验证

## 2.2.276（2026-12-08）

- 协议端 900s 看门狗误杀修复：`Container.run` 新增 `timeoutSec <= 0` = 不装 `RunWatchdog`
  分支；`ProtocolHeal` 及 `MainActivity` 的 AUTO/手动/root 回退等全部 `napcat-run` 启动入口
  统一传 0（不再每 900s/24h 被 `killTree` 掉 proot+QQ+dbus）
- `ProtoWatchdog` 判据改为 `ProtocolHeal.runtimeReady`（6099/进程在、扫码/登出等待都算
  运行中，不再只看 3001）；删除重复的 `restartProto` 自愈，自愈只保留 `ProtocolHeal` 一条路径
- `killProtocolResidue` 改为 TERM → 等 3s → 仍活着再 KILL（对齐 `aibot/proto_restart.py`），
  避免 SIGKILL 丢登录态
- 扫码等待态：自愈静默 30 分钟，并写 `files/aibot/need_qr.flag` 供远程判断；online 后自动清除
- 版本元数据：version.json（version=2.2.276 / code=443 / versionCode=443）；
  apk_src_v2/AndroidManifest.xml（versionName=2.2.276 / versionCode=443）
- v1.1.2 最终发布构建：full.apk / single.apk / frameworks.zip 三件套，debug 签名（CN=Botagent），
  与 v1.1.1 发布包同证书，可覆盖升级（versionCode 443 > 442，不卸载、不清用户数据）；
  产物在 `<构建目录>\release\upload276\`（full 571,552,161 B / single 376,700,509 B / frameworks 194,847,316 B）
- 仓库 apk_src_v2 Java 源码同步到 2.2.276：Container / ProtocolHeal / BotService / ProcessJanitor /
  MainActivity / Frameworks / RuntimeManager（QqNotifyService 按 .gitignore 系统级通道不入库）
- 真机长稳验证（2.2.276）：1000s+ 连续观察，19/19 次采样 3001 在线、0 掉线、协议端进程未变、
  900s 点无 kill、四框架 running、扫码后无需再次扫码
- 发布资料：RELEASE-v1.1.2.md 升 2.2.276、verification-log 记 V-2026-12-08-018、
  README / release-checklist 版本口径同步到 2.2.276（443）

## 2.2.275（2026-12-08）

- 本轮设备修复：
  - AstrBot 平台端口冲突：修正平台端口探测与占用处理，避免端口冲突导致平台无法启动
  - 协议端重启彻底化：重启流程确保只保留单组 QQ 进程，并清理孤儿 dbus 会话，不再残留双实例
  - 6 个自愈脚本内置：自愈脚本随 APK 内置，设备上缺失/被删时启动自动补装（真机 6/6）
  - `.state` 相位回写：框架真实状态（running / stopped / failed）回写 `.state.json` 的 `phase`，
    界面不再残留旧相位
  - runner 路径校验：拉起框架前校验 runner 路径存在与可执行，路径失效时明确报错而非静默失败
  - 更新检查分支修复：更新检测 / 热更新默认分支从不存在的 `v2-embedded-runtime` 改为实际存在的 `main`
- 版本元数据：version.json（version=2.2.275 / code=442 / versionCode=442）；
  apk_src_v2/AndroidManifest.xml（versionName=2.2.275 / versionCode=442）
- v1.1.2 发布构建：full.apk / single.apk / frameworks.zip 三件套，debug 签名（CN=Botagent），
  与 v1.1.1 发布包同证书，可覆盖升级（versionCode 442 > 441，不卸载、不清用户数据）
- 发布资料：RELEASE-v1.1.2.md 升 2.2.275、verification-log 记 V-2026-12-08-017、
  README / release-checklist 版本口径同步到 2.2.275（442）
- 真机验证（2.2.275）：四框架 running、QQ online、qq 单组、6199 单监听、自愈脚本 6/6、.state 相位回写实测

## 2.2.274（2026-12-08）

- 版本元数据修正：version.json 的 `code` / `versionCode` 统一为 441（发布件 versionName=2.2.274 / versionCode=441），
  仓库副本同步（apk_src_v2/AndroidManifest.xml versionName=2.2.274 / versionCode=441），保证可复现 v1.1.2 发布构建
- v1.1.2 发布构建：full.apk / single.apk / frameworks.zip 三件套，debug 签名（CN=Botagent），
  与 v1.1.1 发布包同证书，可覆盖升级（versionCode 441，不卸载、不清用户数据）
- 发布资料补齐：RELEASE-v1.1.2.md 入仓 docs/releases/、verification-log 记 V-2026-12-08-016、
  README / release-checklist 升版 v1.1.2（2.2.274）

## 2.2.272 ~ 2.2.273（2026-12-07 ~ 12-08）

- 能力共享协议 v1「主人身份共享」（qq_bot.py）：
  - 能力桥 / 插件中间人 dispatch 携带 sender 上下文 `{role: owner|member, name?}` 与 `bot.self_id`
  - 主人按 config.json 的 owner_uid（OWNER_UID）判定：仅主人映射 owner，群管理员不自动升级，
    避免把 AstrBot 管理权放开
  - 入队消息携带发送者昵称与机器人 uin，QQ 消息里 sender 的 card/nickname 归入 `sender.name`
- 插件市场「可共享」标签（market_astrbot.py / webui.py / console.html）：
  - 新增 `GET /api/plugin_share?framework=astrbot[&refresh=1]`：扫描 AstrBot 已装插件目录，
    统计插件注册的消息命令（@filter.command / filter.command_group / CommandFilter / register_command），
    返回 `{ok, framework, plugins:{<插件目录>:{shareable, commands}}, scanned_at}`
  - 结果内存 + 磁盘双缓存（files/aibot/plugin_share.json，TTL 60s），扫描上限 2000 文件、单文件 256KB；
    只统计文本消息命令，LLM 工具与图片返回不在共享协议内
  - 已装列表与市场条目补 shareable/commands/installed_dir；console 显示「可共享 · N 命令」/「无命令」标签，
    并新增「只看可共享」筛选；接口失败静默降级（不显示 tag，不误报「无命令」）
  - 未安装插件本地无代码可预判，市场条目显示「装后检测」：安装后自动扫描出标签，不是「无命令」
- 真机 2.2.273：versionName=2.2.273 / versionCode=440；`/api/plugin_share` 实扫 4 个已装插件
  （livingmemory 1 命令、proactive_chat 9 命令、meme_manager 1 命令、arkstar_bridge 无命令）

## 2.2.269 ~ 2.2.271（2026-12-07）

- 修复「抓图机制冲突」：旧版以 root 启动的 qq_bot 残留进程（ppid=1）不会随 App 升级退出，
  两份 qq_bot 同时跑每小时抓图轮换/抢协议端连接（日志里几分钟就抓一次图）
  - ProcessJanitor 新增 root 孤儿清理：有 root 时用 su 清掉 uid=0、启动时间早于当前 App 的
    qq_bot.py / prefetch.py 残留（按启动时间比较，避免误杀当前进程）
  - 用「伪造 root 残留进程」真机验证：冷启动后被清理（JANITOR root orphan killed），
    补齐后仅保留 1 个 qq_bot 实例
- 说明：表情包插件 auto_collect/semantic 默认关闭，与宿主抓图无直接冲突；
  之前现象是宿主自身双实例导致

## 2.2.263 ~ 2.2.268（2026-12-07）

- 修复插件页「无法加载数据/资源」：
  - 插件页改走 AstrBot 官方 dashboard 路由（dashboard 上下文加载，数据接口鉴权正常）
  - iframe 高度修复：从固定 150px 撑满视口（同时设置祖先容器高度），资源广场/表情包管理可满屏显示、可滚动
- 修复面板页「划不动」：Dashboard 固定视口布局无滚动容器，注入 #app/.v-main overflow:auto 修复
- 修复「点插件打开面板跳对话页」：打开前校验框架运行状态；加载失败提示并回扩展页
- 修复 dashboard 自动登录回归：移除会干扰登录态的全局鉴权注入，token 注入后直接导航到目标页
- 说明：表情包「资源广场」远程资源目录首次加载较慢（10~30s，插件自身远程源），非宿主问题

## 2.2.261 ~ 2.2.262（2026-12-07）

- 修复「点插件打开面板跳对话页」：打开前校验框架运行状态；面板加载失败时提示并回到「控制→扩展」而不是跳回对话页
- 修复「框架面板页面划不动」：AstrBot Dashboard 为固定视口布局（body 高度=视口高、无滚动容器），
  加载后注入滚动修复（#app/.v-main 等 overflow:auto），真机验证 Dashboard 可正常上下滑动

## 2.2.260（2026-12-07）

- 修复「协议端起不来」：旧账号配置导致启动保护误判
  - 现象：napcat 配置目录残留测试账号 onebot11_*.json 时，脚本按字母序取到旧账号，
    与 .bot_uin 锁不一致 → 打印「账号不一致…已中止」并退出，协议端永远起不来
  - 修复：优先使用 .bot_uin（上次登录账号）；没有锁时才取最新的 onebot11 配置；
    不再因旧配置存在而中止启动
- 真机验证：清理旧账号配置后协议端正常拉起（QR 正常显示），新逻辑冷启动直接可用


## 2.2.258 ~ 2.2.259（2026-12-07）

- 新增「刷新状态」按钮（两处）：
  - 概览 → 运行状态卡片：手动刷新服务/QQ/协议端状态、框架列表、面板与插件控制台
    （点击后 toast「运行状态已刷新」）
  - 扩展 → 框架卡片：手动刷新框架列表、运行状态、面板信息与插件控制台
- 真机验证：两个按钮均显示在对应卡片右上角，点击后 toast 正常，状态重新拉取


## 2.2.257（2026-12-07）

- 低内存启动快路径：预装标记与依赖标记都已完成时，App 冷启动直接结束预装阶段，
  不再做任何解包/依赖检查（2GB 环境冷启动不再卡在「准备阶段」）
- 2GB 实验性压测（模拟可用内存≈1.9~2.1GB）通过：
  冷启动 + 四框架能力模式全部 running，Dashboard/插件页可打开，90 秒稳定性采样无 OOM


## 2.2.253 ~ 2.2.256（2026-12-07，v1.1.1）

- 录屏前回归修复：
  - 预装全部就绪后静默完成，不再出现「内置框架准备完成（有提示）」
  - pid 记录失真但端口在监听时（Yunzai），状态按端口可达判定 running 并清过期错误
  - AstrBot Dashboard 统计警告修复：proot 下 /proc/stat 不可读导致 psutil 抛错，
    启动前给 stat_service 打 CPU 补丁（CPU 显示 0，其余统计正常）
  - 框架卡片「打开面板」按钮改为整行宽按钮（不再被挤成两行）
  - 面板规则修正：AstrBot/Koishi 停止时隐藏按钮，不再误显示「无面板」
- 发行准备：v1.1.1 全内置版 / 单机版 / 框架包


## 2.2.251 ~ 2.2.252（2026-12-07）

- 插件页改为「独立内容页直载」，彻底解决窄屏自适应问题：
  - 不再走 dashboard 的 `/#/plugin-page/<plugin>/<page>` 外壳路由
  - 宿主用 dashboard.jwt_secret 自签 `plugin_page_asset / page_session` token，
    拼出 AstrBot 官方内容地址 `/api/v1/plugins/<plugin>/views/<page>/_t/<token>/`
  - token 在路径中，页面内 css/js/图片等相对资源自动继承，无需改写资源 URL
  - 插件页拿到整屏视口，自身响应式布局生效（真机 LivingMemory 满屏正常渲染）
  - 通用：任意插件、任意页面（来自 /api/plugin/get 动态发现）
- 回退之前的宽度/高度注入 hack；面板（dashboard 根页）仍走 JWT localStorage 注入


## 2.2.241 ~ 2.2.250（2026-12-07）

- console 兜底与诊断：`window.__ARK_UI` 版本标记、`ARKUI=` logcat 探针、DOM dump，
  确认 WebView 加载当前页面；NoneBot2/Yunzai 卡片「无面板」按钮已在真机生效
- 插件页自适应多轮尝试（高度注入 / 宽视口 / 白底）后收敛为最小干预：
  - 只把页面底色改白（避免宿主深色背景露出黑边），布局交给插件页面自身
  - 关闭宽视口模式（对 AstrBot dashboard 插件页反而破坏布局）
  - 结论：AstrBot 插件页是桌面布局，窄屏 WebView 下部分插件内容显示不完整；
    后续建议做「插件页独立窗口/外部浏览器打开」或等插件自身响应式
- 端口发现与面板探测保持 2.2.240 行为（4100 插件控制台可发现、面板 API 正确）


## 2.2.241（2026-12-07）

- console 页面载入调试：`window.__ARK_UI` 版本标记 + logcat `ARKUI=` 探针，
  确认 WebView 加载的是当前版本页面（2.2.241 已验证）
- console 末尾内联脚本再次兜底：把 NoneBot2/Yunzai 的「打开面板」替换为「无面板」
  （MutationObserver 持续生效）
- 去除触发 d8 内部错误的 ValueCallback 泛型类（改为 console.log 输出）


## 2.2.237 ~ 2.2.240（2026-12-07）

- 端口发现加固（插件自带控制台）：
  - root 扫描拆两步：先拿 LISTEN 端口（必须成功），再单独做 inode→pid 归因（失败不影响端口）
  - 真机结果：ports_scan.json = method:root，成功发现 4100；plugin_ui 再按 HTTP title 补提示
    → UI 显示「127.0.0.1:4100 · 主动消息管理端」，可直接打开
  - socket 扫描保留兜底；框架进入 running 后自动触发一次扫描
  - 新增调试动作 `--es fw 'scanports'`
- 面板能力与刷新：
  - /api/framework_panel 支持 refresh=1 跳过缓存，TTL 10s
  - 前端切到扩展分组/面板缺失时强制刷新并重试
  - 框架列表直接下发 panel/panelNote（AstrBot/Koishi 有面板，NoneBot2/Yunzai 无）
  - Java 侧 DOM 兜底（MutationObserver）把无面板框架的按钮替换为「无面板」
- 插件页高度：AstrBot Dashboard 插件页 iframe 注入 height/minHeight 修正（打开后 1.5s 再修一次）
- 修复：pid 记录失真但端口在监听时（Yunzai），列表按端口可达判定为 running 并清掉过期错误
- 修复：console 页面 URL 增加 `?v=<版本>`，避免 WebView 跨版本缓存旧界面


## 2.2.229 ~ 2.2.236（2026-12-07）

- 新增「插件自带控制台适配」（完全动态，无插件白名单）：
  - AstrBot 插件页面：优先调 `/api/plugin/get`（Bearer JWT）拿真实 pages，
    回退扫描 pages/views（任意深度 index.html、顶层 html），全部插件全部页面
  - 支持任意数量插件 × 任意数量页面：多页选择层、全局「插件控制台」列表
  - 页面直达：`/#/plugin-page/<插件>/<页面>`，WebView 内打开
- AstrBot / Koishi 面板「免登录打开」：
  - 宿主自签 dashboard JWT（cmd_config.dashboard.jwt_secret），注入 WebView localStorage['token']
  - AstrBot 启动前关闭强制改密（password_change_required=false）并写入宿主管理的 pbkdf2 密码
  - 实测：AstrBot Dashboard 直接进入；插件页（LivingMemory 知识图谱、meme_manager 表情包）正常渲染
- 框架面板能力探测 `/api/framework_panel`：
  - AstrBot/Koishi 有面板；NoneBot2（健康 JSON）/Yunzai（GitHub 占位页）显示「无面板」灰色按钮
- 端口发现（插件独立控制台）：
  - Java PortScanner：root 优先 /proc 精确扫描，无 root 时 socket 探测候选段；结果写 ports_scan.json
  - plugin_ui 优先读该文件；排除宿主/桥/redis 噪声；HTTP title 作为提示
  - 已知限制：root 归因与 socket 扫描在真机上偶发为空，待下一轮加固
- 修复：多框架同时启动端口冲突（Koishi 撞 AstrBot 6186）→ 全局唯一端口分配 + 启动后 LISTEN 校验
- 修复：框架自动安装完成后误报「安装出错」→ 预装 done 只提示完成，过期 error/failed 状态自动清理
- 节流：插件列表 30 条上限、插件控制台 20 条起步 + 展开全部


## 2.2.228（2026-12-07）

- 新增「低配设备框架休眠」（门控开启）：
  - 判定：ramTotalMB <= 4200 或 tier B/C 才默认开启（S/A 设备默认关，可在设置手动开）
  - 仅对「仅能力」框架生效：空闲 10 分钟（可调 1~120）自动 stop 释放内存，接管框架永不休眠
  - capability dispatch 命中休眠框架 → 自动唤醒（最多等 90 秒），首次调用慢几十秒属预期
  - 休眠状态用独立 marker 持久化，避免 stop 线程异步回写覆盖；UI 显示「已休眠（调用自动唤醒）」
  - 设置页新增开关与门控说明（等级 / 内存 / 阈值）
- 调试入口：`--es fw 'tier:B'`（强制等级）、`idle:<id>`（立即检查）、`sleep:<id>`（立即休眠）
- 实测内存地板（MI6 LineageOS）：
  - App（Java + webui + qq_bot）PSS 62~95MB
  - 协议端容器（Linux QQ + NapCat + Xvfb + node）RSS 430~540MB
  - NoneBot2 +51MB / Koishi +58MB（heap 192 上限）/ AstrBot +257MB
  - 结论：3GB 设备可跑「内置机器人 + 0~1 轻框架」；4GB 舒适；2GB 不可行
- 真机验证：sleep → marker/status sleeping；dispatch 8.5s 自动唤醒成功；自动 sweep 45s 内休眠


## v1.1.0 去敏重建（2.2.227）

- 去敏：移除 qq_bot.py 内置个人群号默认值、清空 qq_sys_groups.json、webui 遗留硬编码群号/群名、文档内群号
- 清理源码中残留的运行时 caps.json（发布包不再带旧注册表）
- 发布件重新打包（2.2.227），SHA256SUMS/发布说明同步


## v1.1.0 / 2.2.226（2026-12-07 发布）

- 发布 v1.1.0：全量回归 802 PASS / 0 FAIL，preflight 全过
- 市场修复：已安装状态缓存失效（Koishi 记录 mtime 参与）、版本以安装记录为准
- 市场列表条目补充 installed/installed_version 字段
- 发布说明重写为 RELEASE-v1.1.0.md；截图更新（对话内容已模糊）


## 2.2.225（2026-12-06）

- 聚合市场「已安装」状态同步：
  - 后端：AstrBot/Koishi 市场列表/详情条目新增 installed / installed_version
    （按 plugin 目录名、metadata name、归一化 repo 三路匹配；30s 缓存 + 目录 mtime 失效）
  - 前端：已安装卡片显示绿色「已安装」徽章、安装按钮禁用；版本差异显示「可更新」
  - 安装成功（含宿主安装）乐观标记，无需刷新
- 真机验证：meme_manager（已装 5.5.2）在市场显示「已安装」，LivingMemory 同样显示


## 2.2.224（2026-12-06）

- 聚合市场：插件卡片恢复描述（`item.desc`，最多 2 行省略，含 contain:content 保持性能）
- 控制→扩展：框架卡片增加固定简介（AstrBot/Koishi/NoneBot2/Yunzai 各自一句话）
- 市场兼容提示按 AstrBot 4.30.3 显示


## 2.2.223（2026-12-06）

- 内置 AstrBot 升级：4.26.7 → 4.30.3
  - 源码/PyPI sdist 重建，依赖闭包 150 pins + 151 wheels（含 uv）
  - 能力桥零改动兼容（4.30.3 pipeline/事件符号全部通过）
  - console.json 按 4.30.3 新配置结构更新；宿主 ensureAstrBotModel/Platform 适配（agent.provider_id、default id）
  - 实测：meme_manager 5.5.2（要求 >=4.28.2）安装成功并加载；3 个旧插件全部正常
  - 资源代价：fwpkg 74→144MB，容器约 2.0→4.3GB；AstrBot 进程 RSS ~257MB（与旧版相当）
- 市场兼容标注自动按 4.30.3 判断，绝大多数插件恢复可装


## 2.2.222（2026-12-06）

- 新增「宿主安装」：框架未运行时也能从聚合市场下载安装 AstrBot 插件
  （下载 → 剥顶层解压 → metadata 校验 → uv/pip 装依赖 → 重启框架生效）
  真机验证：AstrBot 停止状态下安装 proactive_chat 成功，启动后插件正常加载
- 新增市场兼容性标注：按插件 astrbot_version 对比本机 AstrBot 版本，
  不兼容显示「需升级 AstrBot」并禁装（内置 4.26.7，市场部分插件要求 4.28+）
- 修复：插件依赖安装被 PEP 668（EXTERNALLY-MANAGED）拦截
  - provisioning 自动清理 EXTERNALLY-MANAGED
  - astrbot/nonebot2/yunzai 启动环境注入 PIP_BREAK_SYSTEM_PACKAGES=1 + 清华源
- 调试：新增 `--es fw hostinstall:<marketId>|<name>|<url>|<repo>` 便于验证


## 2.2.221（2026-12-06）

- 设备/CPU 探测：新增 deviceProfile() 桥（SoC / CPU 型号 / 核心数与大核数 / 最大频率 / 内存 / 存储 / ABI / Android）
- 设备分级 S/A/B/C + maxFrameworks 建议（S=4、A=2、B=1、C=0）；阈值按真机读数校准
- 设置→关于 显示设备信息与等级徽章；扩展页顶部显示"建议最多 N 个框架（当前运行 M）"；引导页显示本机推荐
- 新增 docs/device-compat.md：硬性门槛 + 按 CPU 型号(S/A/B/C 档) + 各框架内存占用 + 推荐组合
- 实测：MI6（msm8998/8核大核4/5.6GB/arm64-v8a/Android 11）→ S 档


## 2.2.219（2026-12-06）

- 4GB 内存模拟真机验证（6GB 机 + 2GB tmpfs 压低可用内存）：
  - 全新安装（pm clear）：容器自动创建（无需点按钮）+ .ark_ready 标记，1.4G rootfs 完整解压
  - 四框架依赖：astrbot 43.5s / koishi 44.1s / nonebot2 7.8s / yunzai 45.4s，全部 ok=true
  - 四框架（仅能力）启动 ok=true；四路能力分发全部成功
- 修复：升级后旧界面（files/web 热更新加版本校验，不一致自动改名 web.stale.*）
- 修复：全新安装无人建容器（onCreate + setup 页自动 containerCreate）
- 修复：容器被并发 create 互相删目录（AtomicBoolean CREATING 互斥）
- 修复：容器解压未完成被判 ready（.ark_ready 标记 + 体积兜底）
- 修复：uv 硬链接失败回退 pip 300s（UV_LINK_MODE=copy + wrapper 默认 copy）
- 新增：setup 页容器创建进度显示


## 2.2.213（2026-12-06）

- 四框架混合模式验证通过（AstrBot 接管 + Koishi/NoneBot2/Yunzai 仅能力）：
  multi 返回 ok=true，四个能力全部 dispatch 成功
- capability 就绪判定三连修：
  1. 桥 /health 探测（不再等全量注册）
  2. 启动 20s 宽限期（进程 pid 写回前不再误判退出）
  3. queued/waiting-protocol 等过渡态持续等待（takeover 等协议端）
- Yunzai capability 超时 600s、其余 180s；multi 支持最多 4 个框架
- 新增 docs/4gb-test-plan.md（4GB 真机测试清单）


## 2.2.203（2026-12-06）

- 四框架能力桥补齐：NoneBot2（6196）/ Yunzai（6195）新增 /health + /cap/dispatch + 注册循环；
  虚拟 Bot / 合成事件驱动命令管线，capability 模式不连 OneBot
- 关键修复：宿主 _call_cap 未发送 X-Token → 框架桥返回 403 → 所有能力调用"没有能力命中"
  （补 _host_token/_cap_headers，token 与启动框架时注入的同源）
- 验证：broker "ping" → nonebot2:dispatch 回复 pong；
  broker "#状态" → yunzai:dispatch 回复真实状态；3001 连接 0（仅能力模式）
- 诊断：/api/cap/dispatch 失败时返回 debug（names/checks/skipped/module 信息）
- 磁盘：构建脚本增加自动清理旧产物（防 D 盘爆满）


## 2.2.197（2026-12-06）

- 框架「接管 / 仅能力」双模式：
  - 仅能力：框架不接 OneBot/QQ 消息（3001 连接数 0），只跑进程 + 能力桥；不等待协议端
  - 接管：行为不变（连 NapCat 处理消息）
  - AstrBot：仅能力时关闭 aiocqhttp 平台（匹配 id/type 兼容数组/字典结构，启动后复查 6199）
  - Koishi：包内新增虚拟 bot（arkstar-vcap），注册与命令分发不再依赖 OneBot adapter
- 真机验证：AstrBot 仅能力 6199 无监听、registry 正常、/help 分发成功；Koishi 仅能力 3001=0、registry 正常、broker echo 命中
- 框架启动进度条（phase/phaseText/progress/elapsedMs）
- 记录：NoneBot2 / Yunzai 暂无能力桥（能力共享仅覆盖 AstrBot + Koishi）


## 2.2.192（2026-12-06）

- 修复：`RuntimeManager.log()` 自递归导致 HEAL 阶段 StackOverflowError（改成 act.uiLog）
- 修复：自愈/自动启动协议端无限递归（IN_HEAL/STARTED 守卫 + 60s 冷却）
- 框架启动进度：frameworkStatus 增加 phase/phaseText/progress/elapsedMs/error；
  控制台卡片显示进度条（queued 10 → spawning 30 → waiting-port 70 → health 90 → running 100）
- 协议端就绪判定：6099+进程视为运行；QQ 未登录不再反复触发自愈
- UI：底部「市场」→「聚合」；左右方向切换动画 320ms/±12px；动画速度整体放慢
- 真机验证：启动 90 秒无 StackOverflow；AstrBot 启动进度条显示「等待协议端（3s）10%」


## 2.2.184（2026-12-06）

- 动效：新增非线性缓动运动系统（fast 150/base 220/slow 300ms；
  ease-standard(0.2,0,0,1)、ease-enter(0.22,1,0.36,1)、ease-exit(0.4,0,1,1)、ease-spring(0.34,1.56,0.64,1)）
- 落地：tab/页面进场（opacity+translateY 220ms）、胶囊 scaleX spring、按钮 :active、
  分组卡片 20ms stagger（前 8 张）、弹窗/Toast scale+opacity
- 性能：真机 tab 切换 Janky 7.41%（50th 7ms / 95th 19ms / 99th 23ms），达到 ≤10% 目标
- 约束：只动 transform/opacity；reduced-motion 全关；#main 不做动画


## 2.2.183（2026-12-06）

- 设计语言：扁平圆角（20px 卡片 / 14px 按钮输入 / 胶囊 999px / 1px 描边替代阴影；无渐变/模糊）
- 动画：全部过渡动画移除（tab/页面瞬切），只保留按钮 :active 微缩放
- 性能：控制页 6 分组惰性渲染（默认 DOM 205→~27 标签）、市场/设置页首次点击才挂载
- 性能数据（真机 gfxinfo，动画去掉后）：99 分位 21~24ms（历史 300ms）；滚动 Janky 小样本 10~28%
- 修复：WebView 层类型改回 NONE（整层离屏合成导致卡顿）；dpkg 抢锁、validateRoot、uv 自举


## 2.2.180（2026-12-06）

- 原生 UI（v1.2）M2/M3：对话页（ListView 气泡/发送/自动滚动/长按复制，走 `/api/stream`）
  控制页首版（状态卡、接管切换、框架列表启停直接调 Frameworks、模型入口）
- 设置页新增「试用原生界面（测试）」入口；经典界面保持默认
- 已知：无 AndroidX（ListView 替 RecyclerView）、聊天不持久化、市场/设置仍占位

## 2.2.179（2026-12-06）

- 原生 UI 骨架：NativeMainActivity（4 tab 占位）+ NativeApi（HTTP 客户端）+ 设置页入口
- 方案文档 docs/native-ui-plan.md


## 2.2.178（2026-12-06）

- 性能：去 blur/大阴影/渐变、轮询合并降频、DOM diff、content-visibility、WebView 硬件层
  - 真机 gfxinfo：Janky 32.6% → 14.8%，95 分位 73ms → 19ms，99 分位 300ms → 25ms
- 修复：dpkg/apt 抢锁导致依赖失败；validateRoot 误判删 root；uv 自举加速依赖
- 对外发布改为 debug 签名（用户要求，可直接覆盖升级）
- 已知：首启自动预装约 5-7 分钟（待 uv/锁修复复测）；Janky 未达 ≤10%；4GB 长稳未测


> 规则：每个版本一行一条，注明版本号/日期/变更/影响范围/验证方式。
> 详细审计见 `docs/audit/<日期>/`；发布件校验见 `release/SHA256SUMS.txt`。

## 2.2.171（2026-12-06）

- **P0 修复：框架安装并发冲突**
  - 现象：连续点击多个框架「导入」→ 并发解压同一容器/临时目录 → `tar: Error is not recoverable`
  - 修复：`Frameworks` 全局安装锁（第二个请求返回「正在安装 X，请稍候」）；安装前清理残留 root；运行中禁止安装；安装中禁止启动/重启协议端
  - 验证：真机顺序导入 4 个内置框架全部成功 + 全量测试
- **P0 修复：全内置版内置包不可见**
  - 根因：Android AssetManager 读不到 `assets/frameworks/` 子目录
  - 修复：框架包平铺打包到 `assets` 根；扫描根目录 + 固定候选兜底；安装根路径优先
  - 验证：`scanimport` 返回 4 项；真机导入 NoneBot2 成功
- 审查记录：`docs/audit/2026-12-06/java-audit-2026-12-06.md`

## 2.2.170（2026-12-06）

- 全内置版框架包平铺 assets 根（修复内置包不可见）
- 新增调试动作 `--es fw "scanimport"`
- 验证：真机 scanimport 返回 astrbot/koishi/nonebot2/yunzai 4 项

## 2.2.169（2026-12-06）

- assets 扫描增加固定候选兜底 + `builtinError` 诊断

## 2.2.168（2026-12-06）

- 初版 assets/frameworks 扫描（真机验证失败：子目录不可见）

## 2.2.167（2026-12-06）

- v1.1 Beta 正式签名（CN=Arkstar Host, RSA 4096, SHA-256 `71be6e45…`）
- README 重写、发布检查清单、截图脱敏
- 四框架聊天对齐（AstrBot/NoneBot2/Koishi/Yunzai）、能力共享、事件技能

## 2.2.166（2026-12-06）

- 多框架同时启动调试动作 `multi:<id1>,<id2>` + 内存保护（<300MB 拒绝）

## 2.2.165（2026-12-06）

- Yunzai AI 聊天插件 + 自动写入宿主 host/token

## 2.2.164（2026-12-06）

- NoneBot2 普通消息 AI 聊天（走宿主 Agent 接口）

## 2.2.163（2026-12-06）

- 框架在线状态真实化（livePid + cmdline/端口校验、列表去重、顶栏 10s 轮询 + 模式重读）

## 2.2.162 / 2.2.161（2026-12-06）

- 框架状态存活校验；Koishi arkstar-ai 插件配置形状修复（对象 vs 数组）

## 2.2.160（2026-12-05）

- Python `agent_reply` 统一链路 + `POST /api/agent/chat`；Koishi arkstar-ai 插件

## 2.2.159（2026-12-05）

- AstrBot 平台/模型自动注入（platform 数组为空、provider 为空两个根因）

## 2.2.158（2026-12-05）

- AstrBot platform 配置写入（6199 监听）

## 2.2.157（2026-12-05）

- NapCat 反向 ws 自动配置（AstrBot 接入）

## 2.2.156（2026-12-05）

- v1.1 Beta 初版：插件市场（AstrBot/Koishi）、能力桥 v1、中间人、事件技能、共享文件夹、4 tab 控制台
