# 语音回复：CosyVoice2 TTS → QQ 语音（实验 🧪）

> 状态：实验版源码新增（`2.2.277-exp.4` 之后，尚未随 APK 发版）。
> 一句话：用户明确想听语音/想听你说话时，模型调用 `send_voice(text)`，由 PC 上的 CosyVoice2 合成中文语音，再以 QQ 语音（OneBot `record` 段）发到当前会话。
> 结论：`config.json` 配好 `tts_server_url` 且 PC 的 TTS 服务在线、QQ 在线时可用；未配置时工具不下发给模型；访客 / 受限会话不可用。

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

手机 `AIBOT_HOME/config.json`（`/data/user/0/com.botagent/files/aibot/config.json`）：

```json
{
  "tts_server_url": "http://192.168.0.17:9890"
}
```

- 留空 / 不写 = 关闭：`_tools_for_session()` 不会把 `send_voice` 下发给模型，`execute_tool` 也不会调到它。
- 环境变量 `ARKSTAR_TTS_URL` 可作兜底（config 优先；`config.json` 里的地址优先于环境变量）。
- 尾部 `/` 会被去掉；每次调用都会重新读 `config.json`，改完**不需要重启**机器人。
- 手机与 PC 必须在同一局域网；PC 的局域网 IP 变了（DHCP）要同步改这里。
- `aibot/config.default.json` 与根目录 `config.example.json` 已加入 `"tts_server_url": ""` 默认值。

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
| `agent.py` | `_tts_server_url()`、`_SEND_VOICE_CB`/`set_voice_sender()`、`t_send_voice(text)`、`TOOLS_SPEC` 的 `send_voice`、`execute_tool` 分发、`_tools_for_session()` 未配置时过滤、`SYSTEM_PROMPT` 提示 |
| `qq_bot.py` | `_voice_sender(path)`、`_voice_cleanup()`、`_voice_su()`、`agent.set_voice_sender(_voice_sender)` 注册 |
| `config.default.json` | 新增 `"tts_server_url": ""` |
| `tools/test_voice.py` | 离线单测（本地 mock TTS + mock OneBot，不连网/不连 QQ） |
| `docs/voice-tts.md` | 本文档 |

手机实际运行目录：`/data/user/0/com.botagent/files/aibot`（即 `/data/data/com.botagent/files/aibot`），属主 `u0_a183:u0_a183`，文件权限 `600`。

重启方式：只杀 `qq_bot.py` 进程，`BotService` 会在约 8–16 秒内自动拉起（`/proc/<pid>/cmdline`、`qq_bot.pid` 可确认）；**不要**动 `webui.py` 和 `frameworks/astrbot` 的 proot 进程。

> 手机注意：本机 Android 11 下 `com.botagent` 没有 `READ/WRITE_EXTERNAL_STORAGE`（restricted），应用进程直接写 `/sdcard/Download` 会 `Permission denied`。`_voice_sender` 因此沿用 `_file_sender` 的兜底思路，但把 `su` 查找换成 `agent._find_su()`（bot 的 `PATH` 里没有 `su`，实际命中 `/system_ext/bin/su`；Magisk 已对 uid 10183 授权）。落盘后文件属主 `root:everybody`、权限 `644`，NapCat 容器按 `/sdcard` 路径读取。

## 5. 验证记录（2026-12-15）

- **PC 离线单测**：`D:\py\python.exe -X utf8 tools\test_voice.py` → 46 项全部 PASS（配置/门控/校验/回退/清理/端到端 record 段）。
- **PC → 真实 TTS**：`E:\CosyVoice2\tts_server.py` `/health` 正常；PC 侧 `t_send_voice("老师，今天也要一起加油哦。")` 约 3–4s 返回 24kHz WAV（约 195KB）。
- **手机 → 真实 TTS**：手机（app uid 10183）POST `/tts` 成功，耗时约 4.3s，得到 224,684 字节、24kHz/单声道/16bit WAV。
- **手机端自测（app uid + bot 真实 PATH）**：真实 `t_send_voice` → `voice_tmp` WAV；`_voice_sender` 在无存储权限下经 `/system_ext/bin/su` 成功落到 `/sdcard/Download/arkstar_voice_<ts>.wav`；mock OneBot 捕获到 `send_private_msg` / `send_group_msg` 与 `[{"type":"record","data":{"file":"file:///sdcard/Download/..."}}]`；7 天清理生效；全部 PASS。
- **真实 QQ 发送：通过（2026-12-15 21:24）**。用户扫码恢复 QQ 后（`online=true`，`napcat_ok=true`，3001 监听）：
  - 直连 NapCat 探针 `/data/local/tmp/send_voice_probe.py`：`file://` → retcode 1200 `Failed to open input: No such file or directory`；纯路径 → retcode 1200 `文件处理失败: 识别URL失败`；`base64://` → retcode 0 成功（message_id 769936104）。
  - 真实 `agent.t_send_voice` 端到端（真实 TTS 服务 + 真实 NapCat，`/data/local/tmp/voice_e2e_probe.py`）：TTS 9.2s / 384,044 字节；`_voice_sender` 依次尝试 file/path 失败后 base64 成功 `status=ok retcode=0`，日志 `voice sent: ... kind=base64`，私聊收到语音 ✅。
- 备份：手机 `aibot/backup_tts_20261215_1825/`（改动前的 `agent.py` / `qq_bot.py` / `config.json`）；PC 侧也有同内容备份。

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
- 语音回复只在当前会话发一条语音；不能自定义音色（服务端当前只开放 `base_063`）。
- PC TTS 服务需手动启动、无鉴权、不随手机开机自启；PC 睡眠/换 IP 会断。
