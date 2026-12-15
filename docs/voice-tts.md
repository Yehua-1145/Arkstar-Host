# 语音回复：CosyVoice2 TTS → QQ 语音（实验 🧪）

> 状态：实验版源码新增（`2.2.277-exp.4` 之后，尚未随 APK 发版）。
> 音色：**日富美 / Hifumi（阿慈谷日富美）**；kivo 数据 manifest 已确认（文件名 hifumi），服务端参考音色 `base_063`。
> 两种用法（`config.json` 独立开关，实时生效）：
> - **语音模式 `voice_mode=true`**：机器人每轮 AI 最终回复自动转成 QQ 语音发送，不再发文字正文（失败才回落文字）；模型工具里不再下发 `send_voice`。
> - **按需 `voice_mode=false`（默认）**：正常文字回复；用户明确想听语音/想听你说话时，模型调用 `send_voice(text)`（仅主人可用，≤120 字）发一条语音。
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
- **工具约束**：文本 ≤ 120 字（服务端上限 200 字）；描述里明确要求“仅在用户明确想听语音/想听你说话/要求发语音时使用”，日常聊天不主动发；不在 `GUEST_TOOLS`，受限会话不下发也不可执行。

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
  - 文本清洗（去 markdown 标记、链接、裸 URL、标题/列表符号等）后，按句切分 ≤120 字逐条调 `agent.t_send_voice` → `_voice_sender` 发出；超长单句硬切 ≤120。
  - 全部成功：不发任何文字正文；`chunks` 自增，心跳不再发“正在处理”。
  - 某条失败：从该条原文起始位置起，把剩余未发原文用普通文字补发（不丢内容；已成功发出的语音段不重复；超长单句中途失败时会从该句开头重复一部分，换取不丢内容）；日志 `voice_mode: voice i/n failed (...) -> text fallback (N chars remaining)`。
  - 回退文字的情况：`tts_server_url` 为空、TTS/发送失败、代码块（```` ``` ```` / `~~~`）、Markdown 表格、明显内部错误（`_looks_like_error` / `(本鱼卡了一下` / `(收尾失败` 等）、官方通道（`official_shim`，发不了 `record`）、清洗后为空。
  - **含 `pending_images`**：维持现有“文字+图片”行为，不自动语音（图片分支先于语音分支）。
  - 模型工具列表：语音模式下 `_tools_for_session()` 不再下发 `send_voice`（避免重复语音）；`send_file` 等其它工具不受影响。关闭后恢复原有 `send_voice` 门控。
- **控制台**：设置页「语音回复（CosyVoice2）」卡片——语音模式状态 + 开关按钮、TTS 服务地址输入框 + 保存按钮（校验 `http(s)://` 或空）。`webui.py` 的 `/api/settings` GET 增加 `voice_mode`、`tts_server_url`，POST 接受并写 `config.json`。设置页打开时即可切换，下一次回复生效。
- **控制台热加载**：`MainActivity.pageUrl` 仅当 `files/web/.version` 等于当前 APK `versionName`（本机 `2.2.277-exp.4`）时才加载 `files/web/console.html`。部署时把新 `console.html` 放 `files/web/` 并写 `.version=2.2.277-exp.4`（`apk_src_v2/assets/console.html` 同步更新，供无热更新时兜底）；重开控制台页面即可看到新卡片。

## 3. PC 端 TTS 服务（CosyVoice2-0.5B）

服务脚本与模型**不在本仓库**，位于 PC：

- 脚本：`E:\CosyVoice2\tts_server.py`
- 运行环境：复用 `E:\GPT-SoVITS\runtime\python.exe`，依赖在 `E:\CosyVoice2\pydeps39`（脚本内已 `sys.path.insert`）
- 参考音色：`base_063`（默认，`ref` 可选）
- 输出：24kHz 单声道 16bit PCM WAV

启动（PowerShell，前台运行，关掉窗口即停）：

```powershell
& "E:\GPT-SoVITS\runtime\python.exe" -u "E:\CosyVoice2\tts_server.py"
```

- 默认监听 `0.0.0.0:9890`（环境变量 `COSY_HOST` / `COSY_PORT` 可改）；日志默认 `E:\CosyVoice2\tts_server.log`。
- 首次启动要加载模型 + 预热，约 20–50 秒；`GET /health` 里 `status` 变 `ok` 才可用。
- 接口：
  - `GET /health`
  - `POST /tts`，JSON `{"text": "老师，今天也要一起加油哦。"}`（可选 `"ref": "base_063"`），返回 WAV 字节流
  - `GET /tts?text=...` 也支持
  - 单次 `text` 上限默认 200 字（超长 400）
- 无鉴权，只应在本机/局域网使用；PC 需保持开机且不休眠。
- **语音风格**：服务端按句切分（≤120 字一段）并带 0.18s 间隔；手机端工具限制 120 字，正好一段。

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

- **PC 离线单测**：`D:\py\python.exe -X utf8 tools\test_voice.py` → **83 项全部 PASS**（原 46 项 + voice_mode 37 项：开关门控、`QQStream.feed/finish` 私聊/群聊自动语音、关闭时原行为、长回复按句切分、超长单句硬切 ≤120、部分失败补发剩余文字、首段失败回落、空 URL 回落、pending_images 走文字+图片、代码块/表格/内部错误/官方通道回退文字、`_notify` 心跳保持文字）。回归：`test_image_gate.py` 65/0、`test_agent_chat.py` 58/0。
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
- 按需 `send_voice` 每次只发一条 ≤120 字语音；语音模式会把长回复按句切成多条（无总条数上限，长回复会连续发多条语音，耗时约 3–6s/条）。
- 音色固定为日富美/Hifumi（服务端当前只开放参考音色 `base_063`），暂不支持切换。
- 语音模式对群聊/访客同样生效（只要 QQStream 走了 AI 最终回复）；若只想主人用语音，需要再按 uid 限（当前未加，需求为“私聊+群聊都生效”）。
- PC TTS 服务需手动启动、无鉴权、不随手机开机自启；PC 睡眠/换 IP 会断。
