# 语音回复：CosyVoice2 TTS → QQ 语音（2.2.280 / v1.1.3 起随正式版）

> 状态：**2.2.280 / v1.1.3 起随正式版发布**（原为 `2.2.277-exp.4` 之后的实验源码；`experimental` 分支未动）。
> 音色：**日富美 / Hifumi（阿慈谷日富美）**；kivo 数据 manifest 已确认（文件名 hifumi）。**服务端默认参考音色为 `base_063`**（用户听感：有日富美角色声线；`hifumi_027` 自然但像通用短剧声线）；可选 `base_063_norm` / `base_063_064` / `base_062_063` / `base_056_057` / `base_063_071` / `hifumi_016` / `hifumi_027` / `hifumi_039` / `gsv_ref`。默认 speed 1.25、max_pause 0.40s、seed 1234。
> 两种用法（`config.json` 独立开关，实时生效）：
> - **语音模式 `voice_mode=true`**：机器人每轮 AI 最终回复自动转成 QQ 语音发送，不再发文字正文（失败才回落文字）；模型工具里不再下发 `send_voice`。
> - **按需 `voice_mode=false`（默认）**：正常文字回复；用户明确想听语音/想听你说话时，模型调用 `send_voice(text)`（仅主人可用，≤200 字）发一条语音。
>
> 前提：`tts_server_url` 配好且 PC 的 CosyVoice2 服务在线、QQ 在线。`voice_mode=true` 但 `tts_server_url` 为空时自动回落文字并写日志（`voice_mode: enabled but tts_server_url missing -> text fallback`）。

## 1. 链路

```
QQ 消息 → agent 决策 → send_voice(text)
  → POST {tts_server_url}/tts  {"text": "..."}
  → 校验响应是合法 RIFF/WAVE
  → 存 AIBOT_HOME/voice_tmp/voice_<毫秒时间戳>.wav
  → qq_bot._voice_sender(path)
      → 落到 /sdcard/Download/arkstar_voice_<秒时间戳>.wav（无存储权限时用 su 兜底）
      → OneBot action: send_private_msg / send_group_msg
        params: {user_id|group_id, message: [{"type": "record", "data": {"file": "file:///sdcard/Download/arkstar_voice_<ts>.wav"}}]}
  → 成功返回 "ok"；失败 raise，agent 转成错误字符串返回给模型
```

- **回退顺序**（`_voice_sender`）：`file:///sdcard/Download/...` → 纯容器路径 `/sdcard/Download/...` → `base64://`（wav ≤ 4MB 时）。任一成功即返回 `"ok"`。**2026-12-15 真机实测：当前手机 NapCat 只接受 `base64://`**（`file://` 与纯路径均返回 retcode 1200）；每条语音会先失败两次再 base64 成功，比直接 base64 多约 2 秒。
- **FILE_RELAY**：若设置了 `PHONEAGENT_FILE_RELAY`（环境变量），先用 `_relay_upload(path)` 把 wav 传到协议端主机，再用返回的远端路径构造 `file://` / 纯路径；base64 回退仍用本地文件字节。
- **清理**：每次成功发送后 best-effort 清理超过 7 天的 `/sdcard/Download/arkstar_voice_*.wav` 与 `AIBOT_HOME/voice_tmp/voice_*.wav`（应用无存储权限时用 `su find -delete`）。
- **工具约束**：文本 ≤ 200 字（与 2026-12-19 起服务端上限一致）；描述里明确要求“仅在用户明确想听语音/想听你说话/要求发语音时使用”，日常聊天不主动发；不在 `GUEST_TOOLS`，受限会话不下发也不可执行。

## 2. 配置

（先看第 2.5 节的语音模式开关；下面 `tts_server_url` 是两种用法共同依赖的 TTS 地址。）

手机 `AIBOT_HOME/config.json`（`/data/user/0/com.botagent/files/aibot/config.json`）：

```json
{
  "tts_server_url": "http://192.168.0.17:9890"
}
```

- 留空 / 不写 = 关闭：`_tools_for_session()` 不会把 `send_voice` 下发给模型，`execute_tool` 也不会调到它；自动语音同样不生效（回落文字）。
- 环境变量 `ARKSTAR_TTS_URL` 可作兜底（config 优先；`config.json` 里的地址优先于环境变量）。
- 尾部 `/` 会被去掉；每次调用都会重新读 `config.json`，改完**不需要重启**机器人。
- 手机与 PC 必须在同一局域网；PC 的局域网 IP 变了（DHCP）要同步改这里。
- `aibot/config.default.json` 与根目录 `config.example.json` 已加入 `"tts_server_url": ""`、`"voice_mode": false` 默认值。

### 2.5 语音模式（`voice_mode`，自动语音回复）

```json
{
  "tts_server_url": "http://192.168.0.17:9890",
  "voice_mode": false
}
```

- **开关**：`voice_mode`（bool，默认 `false`）。`true` 且 `tts_server_url` 非空才自动语音；`false` = 正常文字回复 + 模型按需 `send_voice`。改 `config.json` 或在控制台点一下即可，**无需重启 bot**（`QQStream` 每个回复创建时实时读 config）。
- **作用范围**：只作用于内置机器人对 QQ 的 **AI 最终回复**（`QQStream` 的 `feed/finish` 路径，私聊 + 群聊都生效，主人/访客都按同一规则）。命令回复、`_notify` / 心跳等中间提示、定时推送不走 `QQStream`，始终文字。
- **语音模式下**：
  - `feed()` 阶段先攒文本、不发文字气泡；`finish()` 时统一处理。
  - 文本清洗（去 markdown 标记、链接、裸 URL、标题/列表符号等）后，**相邻句子合并成 ≤200 字的一段**再调 `agent.t_send_voice` → `_voice_sender` 发出；超长单句硬切 ≤200；省略号 `……` 不再当句末拆段（2026-12-19 起）。通常一条普通回复只发 **1 条** QQ 语音，避免"一句一条语音"造成的缺句/重复起音/停顿累积。
  - 全部成功：不发任何文字正文；`chunks` 自增，心跳不再发“正在处理”。
  - 某条失败：从该条原文起始位置起，把剩余未发原文用普通文字补发（不丢内容；已成功发出的语音段不重复；超长单句中途失败时会从该句开头重复一部分，换取不丢内容）；日志 `voice_mode: voice i/n failed (...) -> text fallback (N chars remaining)`。
  - 回退文字的情况：`tts_server_url` 为空、TTS/发送失败、代码块（```` ``` ```` / `~~~`）、Markdown 表格、明显内部错误（`_looks_like_error` / `(本鱼卡了一下` / `(收尾失败` 等）、官方通道（`official_shim`，发不了 `record`）、清洗后为空。
  - **含 `pending_images`**：维持现有“文字+图片”行为，不自动语音（图片分支先于语音分支）。
  - 模型工具列表：语音模式下 `_tools_for_session()` 不再下发 `send_voice`（避免重复语音）；`send_file` 等其它工具不受影响。关闭后恢复原有 `send_voice` 门控。
- **控制台**：设置页「语音回复（CosyVoice2）」卡片——语音模式状态 + 开关按钮、TTS 服务地址输入框 + 保存按钮（校验 `http(s)://` 或空）。`webui.py` 的 `/api/settings` GET 增加 `voice_mode`、`tts_server_url`，POST 接受并写 `config.json`。设置页打开时即可切换，下一次回复生效。
- **控制台热加载**：`MainActivity.pageUrl` 仅当 `files/web/.version` 等于当前 APK `versionName`（本版 `2.2.280`）时才加载 `files/web/console.html`。部署时把新 `console.html` 放 `files/web/` 并写 `.version=2.2.280`（`apk_src_v2/assets/console.html` 同步更新，供无热更新时兜底）；重开控制台页面即可看到新卡片。

## 3. PC 端 TTS 服务（CosyVoice2-0.5B）

服务脚本与模型**不在本仓库**，位于 PC：

- 脚本：`E:\CosyVoice2\tts_server.py`
- 运行环境：复用 `E:\GPT-SoVITS\runtime\python.exe`，依赖在 `E:\CosyVoice2\pydeps39`（脚本内已 `sys.path.insert`）
- 参考音色：`base_063`（默认；可选 `base_063_norm` / `base_063_064` / `base_062_063` / `base_056_057` / `base_063_071` / `hifumi_016` / `hifumi_027` / `hifumi_039` / `gsv_ref`，`ref` 参数或环境变量 `COSY_REF` 切换）
- 语速：`speed` 默认 **1.25**（模型原生 mel 插值，0.70–1.60 可调；环境变量 `COSY_SPEED`）
- 停顿：超过 **0.40s** 的静音停顿压缩到 0.40s（`max_pause` 可覆盖，0.15–0.80；环境变量 `COSY_MAX_PAUSE`）；首尾静音裁到 0.04s / 0.10s
- 合成方式（2026-12-19）：**不再按 120 字预切**，整段交给 CosyVoice2 `frontend` 按 60–80 token 自动切；片段间 0.12s 间隔（`COSY_PIECE_GAP`）
- 输出：24kHz 单声道 16bit PCM WAV

启动（PowerShell，前台运行，关掉窗口即停）：

```powershell
& "E:\GPT-SoVITS\runtime\python.exe" -u "E:\CosyVoice2\tts_server.py"
```

- 默认监听 `0.0.0.0:9890`（环境变量 `COSY_HOST` / `COSY_PORT` 可改）；日志默认 `E:\CosyVoice2\tts_server.log`。
- 首次启动要加载模型 + 预热，约 20–50 秒；`GET /health` 里 `status` 变 `ok` 才可用。
- 接口：
  - `GET /health`
- `POST /tts`，JSON `{"text": "老师，今天也要一起加油哦。"}`（可选 `"ref"`、`"speed"`、`"max_pause"`），返回 WAV 字节流
  - `GET /tts?text=...` 也支持
  - 单次 `text` 上限默认 200 字（超长 400）
- 无鉴权，只应在本机/局域网使用；PC 需保持开机且不休眠。
- **响应头**：`X-Audio-Seconds`、`X-Gen-Seconds`、`X-Speed`、`X-Max-Pause`、`X-Ref`（便于 A/B 与排错）。
- **语音风格**：默认参考 `base_063` + speed 1.25 + 停顿压缩 + 固定 seed 1234；服务端不再按 120 字预切，长度由 CosyVoice2 frontend 自动分块；手机端按 ≤200 字合并。

自检（PC 上）：

```powershell
Invoke-WebRequest http://192.168.0.17:9890/health -UseBasicParsing | Select-Object -Expand Content
```

## 4. 手机端改动与部署

改动文件（实验版源码 `aibot/`）：

| 文件 | 改动 |
|---|---|
| `agent.py` | `_tts_server_url()`、`_voice_mode_raw()`/`_voice_mode()`、`_SEND_VOICE_CB`/`set_voice_sender()`、`t_send_voice(text)`、`TOOLS_SPEC` 的 `send_voice`（日富美/Hifumi 音色文案）、`execute_tool` 分发、`_tools_for_session()`（未配置或语音模式时过滤 `send_voice`）、`SYSTEM_PROMPT` 提示 |
| `qq_bot.py` | `_voice_sender(path)`、`_voice_cleanup()`、`_voice_su()`、`_voice_speakable()`/`_voice_clean_text()`/`_voice_chunk_text()`/`_voice_split_text()`、`QQStream`（`feed` 语音模式缓冲、`finish`/`_voice_reply` 自动语音与失败补发文字）、`agent.set_voice_sender(_voice_sender)` 注册 |
| `webui.py` | `/api/settings` GET 返回 `voice_mode`、`tts_server_url`；POST 接受并校验 `tts_server_url`（`http(s)://` 或空）、写 `config.json` |
| `apk_src_v2/assets/console.html` | 设置页新增「语音回复（CosyVoice2）」卡片：状态 + 开关 + TTS 地址输入/保存；同步部署到手机 `files/web/console.html` + `.version` |
| `config.default.json` / `config.example.json` | 新增 `"tts_server_url": ""`、`"voice_mode": false`（及说明） |
| `tools/test_voice.py` | 离线单测（本地 mock TTS + mock OneBot，不连网/不连 QQ；含 voice_mode 的 QQStream feed/finish 自动语音、回退、切分、门控） |
| `docs/voice-tts.md` | 本文档 |

手机实际运行目录：`/data/user/0/com.botagent/files/aibot`（即 `/data/data/com.botagent/files/aibot`），属主 `u0_a183:u0_a183`，文件权限 `600`。

重启方式：只杀 `qq_bot.py` 进程，`BotService` 会在约 8–16 秒内自动拉起（`/proc/<pid>/cmdline`、`qq_bot.pid` 可确认）；`webui.py` 改动同样只杀 `webui.py` 进程让 BotService 自动拉起（本机 webui 曾从 10371 重启到 14487，约 10 秒；别动 `astrbot` 的 proot 进程，`main.py` 全程未重启）。`qq_bot.py` 与 `webui.py` 可以一起杀，Supervisor 会分别拉起。

> 本次语音模式部署（2026-12-15 21:38）：手机备份 `aibot/backup_voice_mode_20261215/`（`agent.py` / `qq_bot.py` / `webui.py` / `config.json` / `config.default.json`）；`files/web/console.html` + `.version=2.2.277-exp.4` 已写入；`config.json` 增加 `"voice_mode": false`（用户可自己在控制台开）。

> 手机注意：本机 Android 11 下 `com.botagent` 没有 `READ/WRITE_EXTERNAL_STORAGE`（restricted），应用进程直接写 `/sdcard/Download` 会 `Permission denied`。`_voice_sender` 因此沿用 `_file_sender` 的兜底思路，但把 `su` 查找换成 `agent._find_su()`（bot 的 `PATH` 里没有 `su`，实际命中 `/system_ext/bin/su`；Magisk 已对 uid 10183 授权）。落盘后文件属主 `root:everybody`、权限 `644`，NapCat 容器按 `/sdcard` 路径读取。

## 5. 验证记录（2026-12-15）

- **PC 离线单测**：`D:\py\python.exe -X utf8 tools\test_voice.py` → **112 项全部 PASS**（2026-12-19：原 106 项 + 200 字上限/相邻句合并/省略号不拆段/列表合并不丢行/超 200 字才拆多条/超长单句硬切 ≤200 共 6 项；106 = 原 46 + voice_mode 37 + 配置热加载 23）。回归：`test_image_gate.py` 65/0、`test_agent_chat.py` 58/0。
- **PC → 真实 TTS**：`E:\CosyVoice2\tts_server.py` `/health` 正常；PC 侧 `t_send_voice("老师，今天也要一起加油哦。")` 约 3–4s 返回 24kHz WAV（约 195KB）。
- **手机 → 真实 TTS**：手机（app uid 10183）POST `/tts` 成功，耗时约 4.3s，得到 224,684 字节、24kHz/单声道/16bit WAV。
- **手机端自测（app uid + bot 真实 PATH）**：真实 `t_send_voice` → `voice_tmp` WAV；`_voice_sender` 在无存储权限下经 `/system_ext/bin/su` 成功落到 `/sdcard/Download/arkstar_voice_<ts>.wav`；mock OneBot 捕获到 `send_private_msg` / `send_group_msg` 与 `[{"type":"record","data":{"file":"file:///sdcard/Download/..."}}]`；7 天清理生效；全部 PASS。
- **真实 QQ 发送：通过（2026-12-15 21:24）**。用户扫码恢复 QQ 后（`online=true`，`napcat_ok=true`，3001 监听）：
  - 直连 NapCat 探针 `/data/local/tmp/send_voice_probe.py`：`file://` → retcode 1200 `Failed to open input: No such file or directory`；纯路径 → retcode 1200 `文件处理失败: 识别URL失败`；`base64://` → retcode 0 成功（message_id 769936104）。
  - 真实 `agent.t_send_voice` 端到端（真实 TTS 服务 + 真实 NapCat，`/data/local/tmp/voice_e2e_probe.py`）：TTS 9.2s / 384,044 字节；`_voice_sender` 依次尝试 file/path 失败后 base64 成功 `status=ok retcode=0`，日志 `voice sent: ... kind=base64`，私聊收到语音 ✅。
- **语音模式真机验证：通过（2026-12-15 21:40）**。QQ 在线（`online=true`、`napcat_ok=true`、3001 监听），`config.json` 临时 `voice_mode=true`，以 app uid 10183 运行探针 `aibot/_vm_e2e.py`（真 ws 连 3001 + 真实 TTS + `QQStream.feed/finish`，发完已删）：
  - 1 条 2 句回复 → 切 2 段 → 2 条 QQ 语音均送达（`voice_mode: voice 1/2 sent`、`voice 2/2 sent`），`chunks=2`，**没有发文字正文**；`file://`/纯路径按预期失败后 `base64://` 成功。
  - 验证完已把 `voice_mode` 经控制台 API 设回 `false`（`POST /api/settings {"voice_mode":false}` → `{"ok":true,...,"voice_mode":false}`），用户可自行在控制台开启。
  - 控制台 API：`GET /api/settings` 返回 `voice_mode`/`tts_server_url`；POST `ftp://bad` 被拒（`{"ok":false,"error":"TTS 地址需以 http:// 或 https:// 开头"}`），合法地址去尾部 `/` 后写入。
  - 重启记录：`qq_bot.py`（24742→14651）与 `webui.py`（10371→14487）均由 BotService 自动拉起；astrbot `main.py`（pid 5495）未重启；NapCat 3001 在线。
- 备份：手机 `aibot/backup_tts_20261215_1825/`（首次 send_voice 改动前）与 `aibot/backup_voice_mode_20261215/`（语音模式改动前）；PC 侧也有同内容备份。

### 真机复测步骤（已执行）

1. 控制台扫码恢复协议端，确认 `qq_state.json` 的 `online=true`、`napcat_ok=true`（WS 3001 监听）。
2. 真实 `t_send_voice` 链路已经跑通（见上）；若再需要单独验证 NapCat，可用 `/data/local/tmp/send_voice_probe.py`。
3. 若以后 NapCat 版本变化导致失败，看日志 `voice send failed` / `voice sent` 的 `kind=`，确认回退链是否仍有效；三种都失败则需改 `_voice_sender` 的 `record` 参数（如先转 silk/amr）。
4. 当前结论：`base64://` 在这台设备上被 NapCat 接受并成功转成 QQ 语音，WAV 24kHz mono 16bit 可直接用。

## 6. 排错

- **手机 SELF TEST / 单测**：

  ```powershell
  D:\py\python.exe -X utf8 tools\test_voice.py
  adb -s 6e91d153 shell "curl -s -m 5 http://192.168.0.17:9890/health"
  ```

- **手机发 TTS 请求**（注意中文 JSON 要 UTF-8 文件，别用 adb shell 里转义的中文）：

  ```powershell
  adb -s 6e91d153 push req.json /sdcard/Download/tts_req.json
  adb -s 6e91d153 shell "curl -s -m 40 -X POST http://192.168.0.17:9890/tts -H 'Content-Type: application/json' --data-binary @/sdcard/Download/tts_req.json -o /sdcard/Download/out.wav -w '%{http_code} %{time_total}s %{size_download}\n'"
  ```

- **`send_voice` 不出现在工具列表**：检查 `config.json` 的 `tts_server_url` 是否为空、当前会话是否被 `set_restricted(True)` 判为访客、是否在搜图门控下（`send_voice` 不属于搜图工具，门控不影响它）。
- **TTS 返回 400**：`{"error":"bad json..."}` 多为发送端没按 UTF-8 JSON 发送；`text too long` 是超过服务端 200 字；`tts_server_url` 配了但服务没启动会返回 `send_voice error: ...`。
- **返回“不是有效 WAV”**：PC 服务异常/被代理改写；先在 PC 上 `Invoke-WebRequest` 确认。
- **`su` 不可用**：`_voice_su()` 会沿 `agent._find_su()` 依次试 `su`、`/system_ext/bin/su`、`/debug_ramdisk/su`；都失败时会报 `voice stage failed` / `root copy failed`，检查 Magisk 是否仍对 `com.botagent` 授权。

## 7. 已知限制 / 后续

- **NapCat 的 `record` 只认 `base64://`（本机实测）**：`file://` 与纯路径均被拒绝；当前靠回退链兜底，每条语音多约 2 秒。后续可把 `base64://` 提到第一优先并同步改 `tools/test_voice.py` 的顺序断言。
- `/sdcard` 在 NapCat 容器中的可见性实测不成立（record 路径打不开）；`_file_sender` 的 `upload_*` 路径仍正常。
- 按需 `send_voice` 每次只发一条 ≤200 字语音；语音模式把相邻句子合并到 ≤200 字一条，只有超过 200 字才会拆成多条语音（生成耗时约 4–10s/条，长回复 20–30s）。
- 音色为日富美/Hifumi；参考音色可在服务端 `ref` 参数 / `COSY_REF` 切换（`base_063` 默认、`hifumi_027`、`hifumi_016`、`hifumi_039`、`gsv_ref` 及 base_063 拼接候选），但音色本身仍是同一个日富美模型。
- 数字/英文/文件名（如 `26`、`Download`、`arkstar_voice_test`）读法仍不如中文稳定（CosyVoice2-0.5B 限制）；服务端已把 `℃`/`%`/`&`/`→` 转成中文读法；极端数字句子可能需要客户端再规范化。
- 语音模式对群聊/访客同样生效（只要 QQStream 走了 AI 最终回复）；若只想主人用语音，需要再按 uid 限（当前未加，需求为“私聊+群聊都生效”）。
- PC TTS 服务需手动启动、无鉴权、不随手机开机自启；PC 睡眠/换 IP 会断。

## 8. 2026-12-19 听感修复（语速 / 完整度 / 机械音）

### 8.1 诊断结论（改前，`tts_server.py.bak_20261219`）

- **没有丢文本**：7 条常规 + 7 条对抗文本（长无标点、括号/引号、数字、末尾无标点、列表）用 faster-whisper-large-v3 做 ASR 回环，**字符覆盖率全部 1.000**（差异均为同音/数字/英文识别误差）。服务端 `split_text`、`remove_bracket`、`text_frontend` 均未删内容；`inference_zero_shot` 对 120 字块也没截断。
- **"话说不全"的主因在客户端与交付链路**：旧 `_voice_split_text` 把**每个句子**当成独立语音段，3 句回复 = 3 条 QQ 语音，列表/省略号甚至 5–6 条（"嗯……" 被拆成"嗯…"+"…"）。多段短语音各自带首尾静音、重复起音、合成/发送抖动，且任何一条丢失/没听清就表现为"缺句"；服务器本身没丢字。
- **"语速过慢"主因是长停顿 + 无 speed**：改前 `t2` 33 字 9.52s（语音 6.60s + 停顿 2.92s，最长单次停顿 1.22s）、`t3` 61 字 14.20s、`t4` 147 字 37.56s；有效语音段速率 4.5–6.0 字/s 正常，但停顿占 24%–42%。服务端 `split_text` 每 120 字预切 + `frontend` 再切 + 0.18s 间隔进一步增加停顿；`speed` 未启用。
- **"机械音"**：CosyVoice2-0.5B 零样本上限 + 短参考 `base_063`（4.85s，语气平）+ 每句重新推理/拼接；不是单一 bug。可改善项：换更长/更自然的 kivo 参考、整段合成（减少重新起音）、压缩过长停顿、speed 1.25；模型上限与 GPT-SoVITS 微调对比见 8.4。

### 8.2 已改（`E:\CosyVoice2\tts_server.py`，备份 `tts_server.py.bak_20261219`）

- 新增 `speed`（默认 **1.25**，请求/`COSY_SPEED` 可覆盖，0.70–1.60），透传 `inference_zero_shot(..., speed=spd)`。
- 新增 `max_pause`（默认 **0.40s**）：合成后统一裁首尾静音（0.04s/0.10s），把长于 0.40s 的停顿压到 0.40s（`_trim_and_compress`），保留短停顿与语音原样；`max_pause` 可覆盖。
- 不再按 120 字预切：整段交给 CosyVoice2 `frontend`（60–80 token）自动切；片段间隔 0.12s（原 0.18s）。
- （历史）当轮曾把默认参考切到 `hifumi_027`（kivo `swimsuit_027.ogg` → `E:\CosyVoice2\ref\hifumi_027.wav`，6.04s），并新增 `hifumi_016`、`hifumi_039`、`gsv_ref`；**后因用户反馈"像通用短剧声线"已切回 `base_063` 默认**（仍可 `ref` 指定 `hifumi_027`）。
- 轻量符号规范化：`8℃`→`8摄氏度`、`65%`→`百分之65`、`&`→`和`、`→`→`到`；`/health` 增 `speed`/`max_pause`，响应头增 `X-Speed`/`X-Max-Pause`/`X-Ref`。
- 请求参数：`text`（≤200，必需）、`ref`、`speed`、`max_pause`；GET `/tts?text=...&speed=...` 同样支持；旧调用（只传 `text`/`ref`）完全兼容。

客户端（`E:\Arkstar-Host个人端项目\源码\aibot\`）：

- `agent.VOICE_MAX_CHARS` **120 → 200**；`send_voice` 工具描述改为 200 字。
- `qq_bot._voice_split_text`：**相邻句子合并**成 ≤200 字一段（通常一条回复只发 1 条语音；>200 字才拆多条；超长单句硬切 ≤200）；省略号 `……` 不再作为句末；多行/列表用"，“衔接，不丢行；失败补发剩余原文的逻辑不变。

### 8.3 客观数据（同一组文本，PC 本机；2026-12-19）

| 文本 | 改前（base_063, speed1.0, 0.18s, 120预切） | 改后（hifumi_027, speed1.25, pause≤0.40s, 整段） | 时长变化 | 改后字/秒（总） |
|---|---|---|---|---|
| t1 13 字 | 3.40s | 2.18s | −36% | 5.96 |
| t2 33 字 3 句 | 9.52s | 6.88s | −28% | 4.80 |
| t3 61 字 4 句 | 14.20s | 11.94s | −16% | 5.11 |
| t4 147 字 8 句 | 37.56s | 28.58s | −24% | 5.14 |
| t5 60 字无句末标点 | 13.84s | 12.06s | −13% | 4.98 |
| a1 121 字无标点 | 25.46s | 19.70s | −23% | 6.14 |
| a3 引号 42 字 | 12.36s | 7.06s | −43% | 5.95 |
| a5 末尾无标点 | 7.60s | 4.98s | −35% | 4.82 |
| a6 括号句 | 8.52s | 6.76s | −21% | 5.33 |

> 例外：`a4_mixed`（含 `2026 年 12 月 19 日`、`8℃`、`65%`）从 10.48s → 12.74s（+22%），因为把 `℃`/`%` 转成中文读法后文本变长；ASR 相似度从 0.675 → 0.875（数字/符号读法变清楚，但仍不如纯中文稳定）。服务端把 `℃`/`%`/`&`/`→` 转成中文读法；其余数字/英文交给 CosyVoice frontend。

- 改后 ASR 覆盖率 **14/14 全部 1.000**（含长无标点、末尾无标点、括号/引号/数字）；未发现丢字/截断。改前也是 1.000，说明**丢内容不在服务端 TTS**。
- 停顿占比从 24%–42% 降到约 22%–33%；最长停顿从 1.22–1.58s 压到 ≤0.40s。
- 单次运行方差约 ±10–15%（LLM 采样非确定）：例如 t3 在 speed1.25 下多次为 9.4–11.9s；speed 曲线（hifumi_027, r3）：1.0→13.56s、1.15→11.12s、1.25→9.84–11.66s、1.35→10.12s。默认取 1.25（自然且稳定；1.35 更快但更赶）。
- 参考音色 A/B（新策略，r3）：`hifumi_027` 9.84s / `base_063` 12.28s / `hifumi_016` 10.54s / `hifumi_039` 11.28s / `gsv_ref` 8.84s（gsv_ref 最接近 GPT-SoVITS 参考，语气更兴奋、音高更高；`hifumi_016` 更轻更稳）。ASR 均 1.000。

### 8.4 GPT-SoVITS 微调 v4 对照（只读复用，未训练/未改环境）

- 模型：`GPT_weights_v4/hifumi_kivo_v4-e15.ckpt` + `SoVITS_weights_v4/hifumi_kivo_v4_e12_s1488_l32.pth`；参考 `E:\GPT-SoVITS\output\slicer_opt_hifumi_zh\voice_zh_full.wav_0000937280_0001077440.wav`（4.38s，"耶，真的非常感谢嘿呀，请交给我吧。"），`cut5 / temperature 0.7 / seed 1234`。
- 时长（未做 trim/停顿压缩、无 speed 参数）：r1 2.72s、r2 8.20s、r3 12.60s、r4 37.20s；ASR 覆盖率 1.000，识别替换更少（r3 全对）。
- 结论：GPT-SoVITS 微调版**音色/自然度上限更高**（同角色 kivo 微调，r3 通过 ASR 更干净），但**默认更慢**（需同样的 trim/停顿压缩或变速后处理），且需常驻 API + 额外 2–3GB 显存；CosyVoice2 新版在"更快 + 参考可换"上更好，机械感仍受 0.5B 零样本限制。
- **建议（已按用户反馈调整）**：默认参考回到 `base_063`（保角色声线）+ speed1.25 + pause≤0.40 + 客户端合并；`hifumi_027` 仅作"更自然但偏通用"的可选参考。GPT-SoVITS v4 的 kivo 声纹相似度最高（见第 9 节），是否切/双引擎待用户听后决定。

### 8.5 试听文件（纯文本路径）

目录：`E:\CosyVoice2\_听感测试\reply_quality_20261219\listen\`（22 个 wav + `README.txt` 说明；完整实验在上一级 `baseline/`、`final/`、`ab2_refs/`、`ab2_speed/`、`ab2_cap/`、`gsv/`）。

- OLD vs NEW：`r2_OLD_cosy_base063.wav` vs `r2_NEW_cosy_hifumi027.wav`；`r3_…`、`r4_…` 同理。
- 参考音色：`r3_REF_base063 / hifumi027 / hifumi016 / hifumi039 / gsvref.wav`（全部新策略，只换参考）。
- 引擎：`r3_GPTSoVITS_v4.wav`、`r4_GPTSoVITS_v4.wav`、`r2_GPTSoVITS_v4.wav` vs `r*_NEW_cosy_hifumi027.wav`；`r3_GPTSoVITS_v4_seed42.wav` 为不同 seed。
- speed / 停顿：`ab2_speed/`、`ab2_cap/`（见 README）。

### 8.6 部署与回滚

- 服务端：`E:\CosyVoice2\tts_server.py` 已修改并重启（`/health` 显示 `default_ref=hifumi_027`、`speed=1.25`、`max_pause=0.4`；`/tts` 正常）；备份 `E:\CosyVoice2\_听感测试\reply_quality_20261219\tts_server.py.bak_20261219`（回滚：拷回后重启服务）。新参考 wav 在 `E:\CosyVoice2\ref\`。
- 手机客户端：`agent.py`/`qq_bot.py` 已部署（md5 `dda457fc…`/`adb18266…`），备份 `aibot/backup_tts_quality_20261219/`；`qq_bot` 已重启（pid 1983）；`voice_mode=true` 与 `tts_server_url=http://127.0.0.1:9890` 未改；adb reverse 9890 隧道已恢复。手机侧自测：4 条样例分别合并为 1 段（旧为 3/4/6/5 段）；经隧道调用新服务合成成功。
- 注意：QQ 当前离线（`online=null`，未动 NapCat/QQ），本次未做真实 QQ 语音发送；链路在 2026-12-15 已真机验证。PC TTS 服务当前在运行（未设开机自启/守护），PC 重启后需重新启动；`adb reverse` 断开后需重连。

## 9. 2026-12-19 CosyVoice2 日富美微调训练尝试（已训练；默认仍用基座，结论：SFT 未胜出）

> 用户反馈：`hifumi_027` 参考自然但像"通用短剧声线"，`base_063` 有日富美感但不自然。本轮尝试用 kivo 日富美数据（133 句/约 9 分钟）微调 CosyVoice2：flow 全量 SFT + LLM LoRA。**未改引擎、未动 RVC/GPT-SoVITS 训练**。

### 9.1 方案与数据
- 基座 `E:\CosyVoice2\models\CosyVoice2-0.5B`（未覆盖）；官方训练代码 `examples/libritts/cosyvoice2`（run.sh/conf），Python 用 `E:\GPT-SoVITS\runtime\python.exe`，依赖隔离在 `E:\CosyVoice2\train_deps`（只有 deepspeed 极简 stub，不改 `pydeps39`/推理环境）。
- 8GB 显存/Windows：官方 `torch_ddp` 走 torchrun 在此 torch 构建（无 libuv/nccl）不可用，改为**单卡 gloo + file store**（`train_hifumi.py` 里 monkeypatch `init_process_group`，`torch.distributed.run` 不需要）；`--num_workers 1`（torch 2.7 下 0 与 prefetch 冲突）；`--use_amp`。
- 数据：kivo `hifumi_kivo.list` 133 句 → 24k wav；campplus 声纹（CPU）+ whisper log-mel + `speech_tokenizer_v2.onnx` 提 speech token；133 句中 29 句 token 数比 mel 帧少 1，末尾补 1 个 token 对齐；按固定 seed 42 划 **train 121 / dev 12**；`use_spk_embedding=True`（SFT 要求）。
- 数据/脚本/日志：
  - `E:\CosyVoice2\train_data\prepare_hifumi.py`（数据构造）、`E:\CosyVoice2\train_data\train_hifumi.py`（训练入口，含 LoRA/Windows 适配）
  - `E:\CosyVoice2\train_data\conf\cosyvoice2_hifumi_{flow,llm}.yaml`
  - `E:\CosyVoice2\train_data\exp\flow.log`、`llm_lora.log`、checkpoint 在 `exp\flow\`、`exp\llm_lora\`
- 训练配置与耗时：
  - **flow 全量 SFT**（112.5M 参数）：lr 1e-5、accum 1、max_frames 1500、**8 epoch**、约 **3 分钟**（20 step/epoch；CV loss 0.656→best epoch6 **0.627**→epoch7 0.646，选 epoch6 作最佳）。
  - **LLM LoRA**（Qwen2 0.5B：r=8/alpha=16，target q/k/v/o/gate/up/down + 保留 llm_embedding/speech_embedding/llm_decoder 可训；可训 16.17M/510.2M）：lr 2e-5、accum 2、max_frames 1000、**4 epoch**、约 **3 分钟**；CV loss 3.93→**3.80**、acc 0.228→**0.240**；训练结束 `merge_and_unload` 保存 `llm_merged.pt`，清洗多余 alias key 后作为新 `llm.pt`。
- 新模型目录（独立、不覆盖原模型）：
  - `E:\CosyVoice2\models\CosyVoice2-0.5B-hifumi-flow\` = 基座 LLM + 新 flow（**听感候选**）
  - `E:\CosyVoice2\models\CosyVoice2-0.5B-hifumi-sft\` = 新 flow + LLM LoRA（不推荐）
  - `E:\CosyVoice2\models\CosyVoice2-0.5B-hifumi-llm\` = LLM LoRA + 基座 flow（不推荐）
  - 切换方式：`COSY_MODEL_DIR=<目录>` 启动 `tts_server.py`；**默认仍为基座**（`tts_server.py` 已支持该 env，`/health` 显示 `model_dir`）。

### 9.2 A/B 结果（r1-r4，固定 base_063 参考 / speed1.25 / max_pause0.40 / seed1234）

| 版本 | r2 时长/ASR | r3 时长/ASR | r4 时长/ASR | SV(base_063) r2/r3/r4 | SV(kivo 质心) r2/r3/r4 |
|---|---|---|---|---|---|
| 旧基座（当前默认） | 8.52s / 0.964 | 9.00s / 1.000 | 25.98s / 1.000 | 0.860 / 0.784 / 0.803 | 0.830 / 0.746 / 0.780 |
| **flow SFT**（epoch6） | 8.52s / 0.964 | 8.88s / 1.000 | 25.98s / 1.000 | 0.818 / 0.779 / 0.787 | 0.828 / 0.762 / 0.782 |
| LLM LoRA（旧 flow） | 9.98s / 0.964 | 8.82s / 1.000 | 26.68s / **0.962** | 0.806 / 0.778 / 0.809 | 0.776 / 0.756 / 0.817 |
| flow+LLM LoRA | 10.10s / **0.929** | 8.82s / **0.963** | 26.72s / **0.962** | 0.785 / 0.755 / 0.804 | 0.774 / 0.765 / 0.831 |
| GPT-SoVITS v4（对照） | 8.20s / 0.964 | 12.60s / 0.963 | 37.20s / 0.992 | 0.790 / 0.727 / 0.799 | **0.877 / 0.851 / 0.917** |

- SV = CosyVoice2 自带 campplus 声纹余弦相似度（`spk_sim.py`，锚点：base_063 参考 wav、kivo base 质心、kivo 全量质心）。所有版本 ASR **字符覆盖率 1.000**（无丢字）；上表 ASR 是识别相似度，LLM LoRA 版本出现"作业写完→洗完""顺路→车楼""聊聊天→燃了天"等**念糊/误识**，语音清晰度下降、语速也变慢（r1 2.54→3.30–3.42s、r2 8.52→9.98–10.10s）。
- flow SFT 与旧基座：时长/停顿/ASR 持平，SV 略降或持平，**没有可测出的日富美/自然度增益**；用户听感上可能只有细微音色差异（试听确认）。
- GPT-SoVITS v4：**kivo 日富美相似度明显最高（0.85–0.92）**、ASR 干净，但时长明显更长（r3 12.6s / r4 37.2s，未做 trim/pause/speed 后处理）、需常驻 API + 显存。

### 9.3 结论与默认
- **默认保持旧基座 + `base_063` 参考 + speed1.25 / max_pause0.40 / seed1234 + 客户端合并**（即此前用户认可的"有日富美感"声线，且当前最快、ASR 最干净）。`/health`：`model_dir=base`，`default_ref=base_063`，`speed=1.25`，`max_pause=0.4`。
- **flow SFT 仅作为听感候选**：想试可 `COSY_MODEL_DIR=E:\CosyVoice2\models\CosyVoice2-0.5B-hifumi-flow` 启服务；用户听后若更喜欢再切默认。
- **LLM LoRA 不推荐**：9 分钟游戏台词数据 + 0.5B，LoRA 让清晰度/节奏变差；若要继续，方向应是更多同角色数据（或降低 lr/更少 epoch 重试）+ 更谨慎的 flow/LLM 配比，不建议直接上默认。
- **若用户想更"日富美"**：GPT-SoVITS v4 现有模型在 SV 上最像 kivo 日富美，可考虑切引擎/双引擎（`tts_engine=cosy|gsv`），但需接受更慢 & 常驻 API；本轮未改引擎。
- **试听目录**：`E:\CosyVoice2\_听感测试\reply_quality_20261219\tts_finetune\listen\`（19 wav + README：r1-r4 × 旧基座/flow SFT/LLM LoRA/flow+LLM/GPT-SoVITS）。
- 手机/QQ 未动；TTS 服务已用基座恢复运行并验证 `/health`（手机经 `adb reverse 9890` 可访问）。
