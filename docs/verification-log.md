# 真机验证记录（Verification Log）

> 规则：每条 = 时间 + 版本 + 操作 + 预期 + 实际结果 + 证据（截图/日志摘录）。
> 设备：小米 6（Android，原 versionCode 336 系列），adb 序列号见本地记录（不入库）。

## 2026-12-19

### V-2026-12-19-001 TTS 听感修复：完整度诊断 + speed/停顿/参考音色 + 客户端合并（✅）
- 问题：QQ 语音"机械音、语速过慢、话说不全"；服务端 `E:\CosyVoice2\tts_server.py` 当时停着。
- 诊断（改前备份 `_听感测试\reply_quality_20261219\tts_server.py.bak_20261219`）：
  - 7 常规 + 7 对抗文本（121 字无标点/无句末标点/括号/引号/数字/列表）ASR 回环**覆盖率全部 1.000**，服务端 `split_text`/frontend 未丢字、未截断 → "话说不全"不在服务端。
  - 旧客户端 `_voice_split_text` 每句一条语音：3 句回复=3 条 QQ 语音，列表/省略号 5–6 条（"嗯……"拆成"嗯…"+"…"），首尾静音与重复起音累积 → 缺句/生硬。
  - 旧服务端 speed=1.0、每 120 字预切、0.18s 拼接：t2 33 字 9.52s（语音 6.60s+停顿 2.92s，最长 1.22s）、t3 61 字 14.20s、t4 147 字 37.56s；有效语音 4.5–6.0 字/s 正常，停顿占 24%–42% → 语速慢。
- 改动：服务端默认 `ref=hifumi_027`（kivo swimsuit_027，6.04s）、`speed=1.25`（模型原生，0.70–1.60）、`max_pause=0.40s`（裁首尾静音 0.04/0.10 + 长停顿压缩）、不再 120 字预切、片段间隔 0.12s、`℃/%/&/→` 中文读法；新增 refs `hifumi_016/039/gsv_ref`（保留 base_063）；请求/GET 支持 `speed`/`max_pause`/`ref`，响应头新增 `X-Speed/X-Max-Pause/X-Ref`。客户端 `VOICE_MAX_CHARS` 120→200；`_voice_split_text` 相邻句合并 ≤200 字（通常 1 条语音，>200 才拆）、省略号不拆句、列表合并不丢行；失败补发逻辑不变。
- 客观结果（`final/` vs `baseline/`）：t1 3.40→2.18s(−36%)、t2 9.52→6.88s(−28%)、t3 14.20→11.94s(−16%)、t4 37.56→28.58s(−24%)、t5 13.84→12.06s(−13%)、a1 25.46→19.70s(−23%)、a3 12.36→7.06s(−43%)；改后 14/14 ASR 覆盖率 1.000；总字/秒从 3.5–4.3 提到 4.8–6.1（含标点/停顿）。单次运行方差 ±10–15%。
- 参考 A/B（新策略 r3）：hifumi_027 9.84s / base_063 12.28s / hifumi_016 10.54s / hifumi_039 11.28s / gsv_ref 8.84s；ASR 均 1.000。
- GPT-SoVITS 微调 v4（kivo GPT e15 + SoVITS e12，只读）同文本：r1 2.72s、r2 8.20s、r3 12.60s、r4 37.20s；ASR 1.000 且替换更少（音色/自然度上限更高，但默认更慢，需要同样后处理；需常驻 API + 显存）。建议先用新 Cosy 默认试听，再由用户决定是否切 GPT-SoVITS/多引擎。
- 试听文件：`E:\CosyVoice2\_听感测试\reply_quality_20261219\listen\`（22 wav + README；含 OLD/NEW、参考 A/B、GPT-SoVITS、speed/cap）。
- 部署：服务端已重启（`/health` default_ref=hifumi_027、speed=1.25、max_pause=0.4），PC 本地 9890 运行；手机 `agent.py`(dda457fc…)/`qq_bot.py`(adb18266…) 已部署，备份 `backup_tts_quality_20261219/`，qq_bot 重启（pid 1983），`voice_mode=true`/`tts_server_url=http://127.0.0.1:9890` 未改，adb reverse 9890 已恢复；手机侧自测 4 样例均合并为 1 段并经隧道合成成功。QQ 当前离线（未动 NapCat/QQ），未做真实 QQ 语音发送。
- 单测：`tools/test_voice.py` **112 项全过**；repo2 同步 112/0（临时 `aibot/prefetch.bin` 已删）；提交 `D:\repo2\phone-botagent` `feat/tts-voice`（本地，未 push）。

### V-2026-12-19-002 CosyVoice2 日富美微调尝试（flow SFT + LLM LoRA；结论：不切默认）
- 数据：kivo 133 句/9min → 24k；campplus 声纹 + speech_tokenizer_v2 token（29 句末补 token 对齐 mel）；train 121/dev 12（seed 42）；`use_spk_embedding=True`。
- 训练：官方 libritts/cosyvoice2 流程（Windows 8GB 适配：deepspeed stub + gloo/file store + num_workers=1 + use_amp）；flow 全量 112.5M lr1e-5 8 epoch ≈3min（CV 0.656→best 0.627 e6）；LLM LoRA r8/alpha16 lr2e-5 4 epoch ≈3min（CV 3.93→3.80，acc 0.228→0.240，merge 后清洗 alias key）。新模型目录 `CosyVoice2-0.5B-hifumi-{flow,sft,llm}`（不覆盖基座）。
- A/B（base_063/speed1.25/pause0.40/seed1234；r2/r3/r4）：旧基座 8.52/9.00/25.98s，ASR 0.964/1.000/1.000，SV(base_063) 0.860/0.784/0.803；flow SFT 8.52/8.88/25.98s，ASR 0.964/1.000/1.000，SV 0.818/0.779/0.787（无增益）；LLM LoRA 9.98/8.82/26.68s，ASR 0.964/1.000/0.962（念糊变多、变慢）；flow+LLM ASR 0.929/0.963/0.962；GPT-SoVITS v4 8.20/12.60/37.20s，ASR 0.964/0.963/0.992，kivo 质心 SV **0.877/0.851/0.917**（最像日富美但更慢）。
- 结论：默认保持旧基座 + base_063 + speed1.25/pause0.40/seed1234（`/health model_dir=base`）；flow SFT 仅作听感候选（`COSY_MODEL_DIR=...-hifumi-flow`）；LLM LoRA 不推荐；GPT-SoVITS 声纹最像，是否切/双引擎待用户听后决定。试听：`tts_finetune\listen\`（19 wav + README）。
- 服务：已用基座重启并验证 `/health`、手机经 adb reverse 9890 可达；手机/QQ/NapCat 未动。
## 2026-12-15

### V-2026-12-15-001 语音回复离线单测（实验源码，2.2.277-exp.4+）
- 操作：PC `D:\py\python.exe -X utf8 tools\test_voice.py`（本地 mock TTS + mock OneBot，不连网/不连 QQ）
- 预期：`send_voice` 门控、文本校验、WAV 校验、record 段结构、回退链、清理全部通过
- 实际：PASS=46 FAIL=0 ✅
- 证据：脚本输出（配置优先/环境变量兜底、未配置不下发、访客不下发、120 字上限、file→path→base64 回退、7 天清理、端到端 record 段）

### V-2026-12-15-002 手机端 TTS 合成 + 语音落盘（实验源码，2.2.277-exp.4+）
- 设备：小米 6 `6e91d153`；部署 `agent.py`/`qq_bot.py`/`config.default.json`/`config.json`（`tts_server_url=http://192.168.0.17:9890`）到 `/data/user/0/com.botagent/files/aibot`，备份在 `aibot/backup_tts_20261215_1825/`；杀 `qq_bot.py` 进程后由 BotService 自动拉起（pid 24065→24742），astrbot/webui 未动
- 操作：以 app uid(10183)+bot 真实 PATH 运行手机端自测：真实 `t_send_voice` → `_voice_sender`（mock `_call`，不连 3001）
- 预期：手机能合成 WAV；无存储权限时经 su 兜底落盘 `/sdcard/Download`；record 段为 `file:///sdcard/Download/arkstar_voice_<ts>.wav`；清理 7 天前文件
- 实际：✅ 全部 PASS。TTS 4.3s / 224,684 字节 / 24kHz mono 16bit；直接写 `/sdcard/Download` 被拒后命中 `/system_ext/bin/su`；私聊 `send_private_msg`、群聊 `send_group_msg` 结构正确；mock 发送前 staged 文件属主 `root:everybody` 644；清理生效
- 证据：手机自测输出（PASS 行）与 `/sdcard/Download` 残留检查（已清理测试文件）

### V-2026-12-15-003 QQ 真实语音发送（✅ 2026-12-15 21:24 通过）
- 前置：21:19-21:22 用户扫码恢复 QQ/NapCat（`qq_state.json` → `online=true`、`napcat_ok=true`，WS 3001 监听，NapCat 已登录 3997864440）。
- 直连 NapCat 探针（`/data/local/tmp/send_voice_probe.py`，完整 action 含 `send_private_msg` + `record` 段数组，目标主人 3372387921）：`file://` → retcode 1200 `Failed to open input: No such file or directory`；纯路径 → retcode 1200 `文件处理失败: 识别URL失败`；`base64://` → retcode 0 成功（message_id 769936104）。
- 真实 `agent.t_send_voice` 端到端（`/data/local/tmp/voice_e2e_probe.py`：真实 HTTP → 192.168.0.17:9890，真实 WS → 127.0.0.1:3001）：TTS 9.2s、384,044 字节；`_voice_sender` 依次失败 file/path 后 base64 成功（`status=ok retcode=0`，日志 `voice sent: ... kind=base64`），主人 QQ 收到语音 ✅。
- 结论：本机 NapCat 只认 `base64://` 的 `record` 段；当前三级回退链可用（每条先失败 2 次，约多 2s）。后续可把 `base64://` 调为第一优先并更新 `tools/test_voice.py` 顺序断言。

### V-2026-12-15-004 语音模式 voice_mode：离线单测（实验源码，2.2.277-exp.4+）
- 操作：`D:\py\python.exe -X utf8 tools\test_voice.py`（mock TTS + mock OneBot；扩展原 46 项）
- 预期：voice_mode 开关门控、QQStream feed/finish 自动语音、关闭时原行为、失败/空 URL/图片/代码块/表格/内部错误/官方通道回退、长文切分、语音模式不下发 send_voice；原 46 项不回归
- 实际：PASS=83 FAIL=0 ✅；回归 `test_image_gate.py` 65 通过/0 失败、`test_agent_chat.py` 58/0
- 证据：输出 `==== PASS=83 FAIL=0 ====`；覆盖长回复 4 句→4 条语音、超长单句硬切 ≤120 且拼回全文、部分失败仅补发第二句原文、首段失败整段文字、pending_images 走图片+文字、`_notify` 心跳不触发语音

### V-2026-12-15-005 语音模式 voice_mode：真机自动语音 + 控制台（✅ 2026-12-15 21:40 通过）
- 部署：手机 `aibot/` 更新 `agent.py`/`qq_bot.py`/`webui.py`/`config.default.json`/`config.json`（`voice_mode=false`），新增 `files/web/console.html` + `.version=2.2.277-exp.4`（APK versionName 匹配）；备份 `aibot/backup_voice_mode_20261215/`；`config.default.json`、`config.example.json` 加 `voice_mode=false`；音色文案统一改为“日富美/Hifumi”。
- 重启：只杀 `qq_bot.py`(24742→14651) 与 `webui.py`(10371→14487)，BotService 自动拉起；astrbot `main.py`(5495) 未动；QQ 在线（`online=true`、`napcat_ok=true`、3001 监听）。
- 控制台 API（adb forward 18080→8080）：`GET /api/settings` 返回 `voice_mode`/`tts_server_url`；POST `voice_mode=true` 生效；POST `tts_server_url=ftp://bad` → `{"ok":false,"error":"TTS 地址需以 http:// 或 https:// 开头"}`；POST `http://192.168.0.17:9890/` 写入时去尾部 `/`。
- 真机探针（app uid 10183，真 ws 3001 + 真实 TTS + `QQStream.feed/finish`，`aibot/_vm_e2e.py` 测完已删）：`voice_mode=true` 下发 1 条 2 句回复 → 切 2 段 → 2 条 QQ 语音均送达（`voice_mode: voice 1/2 sent`、`voice 2/2 sent`，`chunks=2`），无文字正文；`file://`/纯路径失败后 `base64://` 成功（retcode 0）。
- 测完已通过控制台 API 把 `voice_mode` 设回 `false`（`GET /api/settings` → `"voice_mode": false`），留给用户自行开启；测试用 `_vm_e2e.py` 与本次生成的 `/sdcard/Download/arkstar_voice_*` 已清理。

### V-2026-12-15-006 配置热加载：控制台保存白名单无需重启 qq_bot（实验源码，2.2.277-exp.4+）
- 背景：21:39 启动的 `qq_bot` 仍持有空 `allowed_groups`；21:46 控制台把群 994114039 加白后，NapCat 日志已有 `P1 parsed`，但消息仍在白名单判断处被静默丢弃。
- 改动：`qq_bot.py` 在 `_on_message_inner` 解析 JSON 后调用 `_maybe_reload_bot_cfg()`，按 `(mtime_ns, size, ino)` 检测 `config.json` 变化，热刷新 `owner_uid` / `allowed_private_uids` / `allowed_groups` / `safe_groups` / `adult_uids` / `adult_groups` / `r18_allowed_uids` / `r18_allowed_groups` / `r18_prefetch` / `watch_uids` / `bot_uin` 及 `_BOT_CFG`；保留运行期 `ALLOWED_GROUPS.add(gid)` 等追加；坏 JSON/非对象保留旧配置；日志 `config reloaded: ...` / `config reload skipped: ...`。连接类字段仍需重启。
- 单测：`tools/test_voice.py` 扩展至 **106 项全过**（原 83 + 热加载 23：群/私聊白名单下一条消息生效、运行期加白保留、owner 更新与回落、safe/adult/r18/watch/bot_uin、r18_prefetch 开关、坏 JSON/非对象保留旧配置、修复后恢复、未变化不重复加载）。E 源码与 repo2 均 106/0。
- 手机验证（6e91d153，备份 `aibot/backup_hot_reload_20261215_2155/`）：只 push `qq_bot.py` 并重启一次（16685→17662）；`online=true`、`napcat_ok=true`、3001 监听，webui 14487 / astrbot 5495 未动。控制台 API 保存 `allowed_groups=[994114039]` → 21:55:52 `config reloaded ... groups=[994114039]`；临时加 123456789 → 21:56:52 `config reloaded ... groups=[123456789, 994114039]`；改回 `[994114039]` → 21:57:22 `config reloaded ... groups=[994114039]`。全程 `qq_bot` pid 17662 未变，最终白名单与 `voice_mode=true` 保持原值。

## 2026-12-06

### V-2026-12-06-001 全内置版内置包扫描（2.2.170）
- 操作：`adb shell am start -S -n com.botagent/.MainActivity --es fw scanimport`
- 预期：返回 4 个内置包
- 实际：`items` = astrbot/koishi/nonebot2/yunzai，含 name/version/size/source=builtin ✅
- 证据：logcat `FW[scanimport]` JSON（见下）
```
{"ok":true,"items":[{"path":"builtin:astrbot","id":"astrbot","name":"AstrBot","version":"4.26.7","size":7447211,"source":"builtin"},...4 项],"dir":"..."}
```

### V-2026-12-06-002 内置包导入（NoneBot2）
- 操作：扩展页点 NoneBot2「导入」
- 实际：00:25:03 开始 → 00:25:30 安装完成（26.2s）✅
- 证据：logcat `FW[import:nonebot2] 开始安装内置包 → 安装完成`

### V-2026-12-06-003 并发导入（缺陷复现）
- 操作：连续点击 AstrBot/Koishi/Yunzai「导入」（00:27:57~00:28:09）
- 实际：Koishi 失败 `tar: Error is not recoverable`（并发解压冲突）❌
- 结论：P0 缺陷，进入 2.2.171 修复

### V-2026-12-06-004 全量 Python 测试（2.2.170）
- 范围：tools/test_*.py 全部 10 个
- 结果：PASS=798 FAIL=0 ✅
- 证据：`docs/audit/2026-12-06/logs/test-all-2026-12-06.txt`

## 2026-12-05

### V-2026-12-05-001 框架在线状态（2.2.163）
- 场景 A：Koishi 运行中 → 顶栏「框架在线：Koishi（稳定性改造版）」绿点 ✅
- 场景 B：停止 Koishi → 顶栏「框架接管中（无框架运行）」黄点 ✅
- 证据：release/screenshots/ 及运行截图

### V-2026-12-05-002 AstrBot 聊天（2.2.159）
- 操作：框架接管 AstrBot → 私聊发消息
- 实际：正常回复（宿主 DeepSeek）✅

### V-2026-12-05-003 Koishi 聊天（2.2.161）
- 操作：框架接管 Koishi → 私聊发消息
- 实际：正常回复（arkstar-ai → /api/agent/chat）✅

### V-2026-12-05-004 NoneBot2 聊天（2.2.164）
- 操作：框架接管 NoneBot2 → 私聊发消息
- 实际：正常回复 ✅

### V-2026-12-05-005 能力共享
- `/api/cap/dispatch {"text":"/help"}` → astrbot:dispatch 返回命令列表 ✅
- `/api/broker/test {"text":"/help"}` → handled_by=astrbot, chain ok ✅
- `/api/cap/dispatch {"text":"help","prefer":"koishi"}` → koishi 帮助文本 ✅

### V-2026-12-06-005 内置框架顺序导入（2.2.171）
- 操作：扩展页依次点 AstrBot → Koishi → NoneBot2 → Yunzai「导入」（等每个完成后再点下一个）
- 实际：4/4 安装完成（astrbot 00:54:39 / koishi 00:55:10 / nonebot2 00:55:56 / yunzai 00:56:28）✅
- 证据：logcat `FW[import:<id>] 安装完成` ×4；扩展页截图显示 4 张已装卡片

### V-2026-12-06-006 并发导入防护（2.2.171）
- 操作：快速连点 AstrBot 导入 + Koishi 导入（间隔 0.8s）
- 实际：AstrBot 开始安装；Koishi 返回「正在安装 astrbot，请稍候」，未产生并发解压 ✅
- 证据：logcat `FW[import:koishi] 正在安装 astrbot，请稍候`

### V-2026-12-06-007 框架启动（受阻于未登录）
- 操作：`--es fw start:nonebot2`
- 实际：框架进程退出 `ConnectionRefused 127.0.0.1:3001`（NapCat 未运行/未登录，预期）
- 结论：框架启动与聊天验证需 QQ 扫码登录后进行（待办）

### V-2026-12-06-008 2.2.178 性能优化（真机量化）
- 基线（2.2.177）：总帧 46 / Janky 32.61% / 50th 7ms / 95th 73ms / 99th 300ms
- 优化后（2.2.178）：总帧 567 / Janky 14.81% / 50th 12ms / 95th 19ms / 99th 25ms
- 操作：控制页 12 次滑动（gfxinfo reset 后统计）
- 结论：95/99 分位大幅下降（73→19ms、300→25ms）；Janky 仍 14.8%（目标 ≤10%，待继续优化）
- 变更：去 blur/阴影/渐变、轮询合并与降频、DOM diff、content-visibility、硬件层

### V-2026-12-06-009 2.2.178 自动预装（修复后待复测）
- 已修：dpkg/apt 抢锁检测、validateRoot 误判、uv 自举
- 待复测：全新首启预装总耗时（上版 2.2.177 实测 6.5 分钟）

### V-2026-12-06-010 原生 UI 骨架（2.2.179）
- 编译：javac 20 个 Java 文件通过；preflight 通过
- 安装：2.2.179 覆盖升级成功
- 入口：设置 → 关于 →「试用原生界面（测试）」（activity exported=false，adb 无法直启）
- 截图/手感：待用户手动体验

### V-2026-12-06-011 原生对话/控制页（2.2.180）
- 安装 2.2.180 成功，经典界面启动无 FATAL
- 原生页：对话（ListView 气泡 + /api/stream 发送）、控制（状态/接管/框架启停）
- 待用户手动验证：发送消息是否正常、框架启停是否生效

### V-2026-12-06-012 扁平圆角 + 惰性渲染（2.2.183）
- 设计：卡片 20px/按钮 14px/胶囊 999px，1px 描边，无阴影/渐变/模糊（审计 0 处）
- DOM：控制页默认标签节点 205 → ~27（−87%）；市场 61、设置 68 默认移出 DOM
- 动画：tab/页面瞬切；仅按钮 :active scale(.98) 80ms
- gfxinfo：扩展分组滚动 49 帧 Janky 28.6%（95th 20ms/99th 22ms）；tab 切换 6 帧 69ms 峰值（首次挂载）
- 结论：长帧已消除（99 分位 22ms vs 历史 300ms）；小样本 Janky 比例仍偏高，持续优化项
- 回归：Python 全量 802 PASS / 0 FAIL；preflight 通过

### V-2026-12-06-013 非线性缓动动画（2.2.184）
- tab 切换（8 次）：135 帧 / Janky 7.41% / 50th 7ms / 95th 19ms / 99th 23ms ✅ ≤10%
- 控制页分组切换：动画实现完成（20ms stagger 前 8 张）；样本帧数少，待人工体感确认
- 约束：仅 transform/opacity；reduced-motion 关闭全部动画；#main 无 transition

### V-2026-12-06-014 稳定性与启动进度（2.2.192）
- 修复 StackOverflowError（RuntimeManager.log 自递归）；启动 90 秒日志无 StackOverflow/FATAL ✅
- 孤儿清理：6099/8080 恢复监听；协议端运行中（QQ 未登录 → 3001 不监听属预期）
- 框架启动进度：点启动后卡片显示「等待协议端（3s）」+ 10% 进度条，按钮变「启动中…」✅
- 底部 tab「市场」已显示为「聚合」✅
- 待办：QQ 登录后才能验证 3001/框架正式启动/能力共享 captest

### V-2026-12-06-015 登录后完整链路（2.2.192，14:12-14:22）
- QQ 登录：nap_state=online / login_state=online / 3001 监听 ✅
- 框架启动阶段（后端+前端进度条）：AstrBot 10→30→70→90→100；Koishi 30→70→90→100 ✅
- AstrBot 健康 6185=200；6199 反向连接已建立 ✅
- 能力注册：astrbot:dispatch + koishi:dispatch 同时 stale=false ✅
- 跨框架能力共享（实测）：
  /api/broker/test text="echo cross-frame"
  → chain: astrbot 失败（无能力命中）→ host_caps 成功 → koishi:dispatch → reply="cross-frame" ✅
  /api/cap/dispatch prefer=koishi → koishi:dispatch → reply="cross-frame" ✅
- 内置机器人服务：切 builtin 后 bot=1，3001 连接对恢复 ✅
- 待办：框架安装耗时（需干净容器复测）、4GB 长稳、GitHub 发布

### V-2026-12-06-016 仅能力模式（多框架共存）（2.2.197）
```
目标：两个框架同时跑不抢 QQ 消息，但能力共享可用
Koishi 仅能力：
  启动阶段 spawning 30 → waiting-port 70 → health 90 → running 100（不等待协议端）✅
  3001 连接数 = 0（不接 QQ）✅
  registry: koishi stale=false（虚拟 bot 注册）✅
  broker echo "capability-ok" → host_caps → koishi:dispatch 回复 "capability-ok" ✅
AstrBot 仅能力：
  platform aiocqhttp enable=false（日志 reason=written）✅
  6199 无 LISTEN / 无 NapCat ESTABLISHED（不接 QQ）✅
  registry: astrbot stale=false ✅
  broker /help → astrbot:dispatch 返回真实命令列表（2080ms）✅
结论：AstrBot/Koishi 支持「接管/仅能力」，NoneBot2/Yunzai 无能力桥（后续包内工作）
```

### V-2026-12-06-017 四框架能力桥 + token 修复（2.2.203）
```
NoneBot2 桥（6196）：/health ok；直连 dispatch ping -> {"ok":true,"reply":"pong"}
Yunzai 桥（6195）：/health ok；直连 dispatch #状态 -> 真实 Yunzai 状态
仅能力模式：两者启动不等待协议端，3001 连接数 = 0
宿主 broker：
  "ping"  -> host_caps -> nonebot2:dispatch -> pong ✅
  "#状态" -> host_caps -> yunzai:dispatch -> 真实状态 ✅
根因修复：宿主 _call_cap 未带 X-Token（403）-> 已补，能力调用全线恢复
```

### V-2026-12-06-018 四框架混合模式（2.2.213，真机 6GB）
```
multi:astrbot,koishi,nonebot2,yunzai -> ok=true
  astrbot  running port=6185（接管，6199 与 NapCat 建立 1 对连接）
  koishi   running port=6186（仅能力，3001 连接 0）
  nonebot2 running port=6187（仅能力，桥 /health 8s 就绪）
  yunzai   running port=6230（仅能力，桥 /health 就绪）
能力分发（全部 ok）：
  astrbot /help  -> 真实命令列表
  koishi echo    -> "four-mix"
  nonebot2 ping  -> "pong"
  yunzai #状态   -> 真实运行状态
内存：框架进程 ~433MB + QQ/NapCat ~529MB；MemAvailable 3.36GB（6GB 设备）
结论：混合模式通过；4GB 设备按 docs/4gb-test-plan.md 做保守配置测试
```

### V-2026-12-06-019 4GB 内存模拟 · 全新安装 + 四框架（2.2.219）
```
环境：MI6 LineageOS 18.1（6GB），root 后 tmpfs 占 2GB → MemAvailable ≈ 1.9~2.7GB（模拟 4GB 设备）
全新安装（pm clear com.botagent）：
  容器自动创建：✅（无需用户点按钮，setup 页显示进度）
  .ark_ready 标记：✅  rootfs 完整 1.4G
  依赖耗时：astrbot 43.5s（uv copy，修复前 308s）/ koishi 44.1s / nonebot2 7.8s / yunzai 45.4s
  全部 ok=true
四框架（仅能力）启动：multi ok=true（MemAvailable 最低 2.4GB）
能力分发：astrbot /help ✅  koishi echo ✅  nonebot2 ping ✅  yunzai #状态 ✅
升级修复：旧 files/web 被识别为旧版 → 改名 web.stale.* → 加载新 UI ✅
```

### V-2026-12-06-020 设备/CPU 探测与极限 4GB 模拟（2.2.221）
```
真机：MI6 LineageOS 18.1（root）
极限 4GB 模拟：tmpfs 占 2.6GB（可用内存最低 900MB）+ zram swap 关闭 + App cpuset 限 2 核
结果：四框架（仅能力）启动 ok=true（1.5 分钟）；四路能力分发全部成功；无 OOM 杀进程
deviceProfile()：soc=msm8998 / cpu=Qualcomm MSM8998 / cores=8(大核4) / ram=5.6GB /
                 storage=15GB / android=11 / abi=arm64-v8a(64位) / tier=S 旗舰 / maxFrameworks=4
UI：设置→关于 设备信息区 + S 徽章正常显示
```

### V-2026-12-06-021 压力测试（2.2.221，严格 4GB 环境）
```
环境：MI6 LineageOS root；tmpfs 占 2.6GB（可用 807~923MB）；zram swap 关闭；App cpuset 限 2 核
四框架（仅能力）全部 running，负载 loadavg ~5

1) 并发压力（400 请求 / 12 并发 / 4 框架轮询）：
   成功 400 / 失败 0（100%），QPS 7.39
   延迟 p50=140ms p90=1602ms p95=1893ms p99=2118ms max=2139ms
   命中分布均匀：astrbot/koishi/nonebot2/yunzai 各 100
2) 限流保护（300 请求 / 10 并发，同一来源）：
   成功 60 / 被限流 240（"每来源每分钟 60 次"）→ 限流器按设计工作
3) 冷启动循环（3 轮，每轮 force-stop + multi 启动 + 四路体检）：
   第 1 轮首次可用 71s；第 2 轮 70s；第 3 轮 80s；全部 4 框架启动成功
   yunzai 需要额外 15~60s 才能响应 dispatch（命令管线预热），宿主已能等到进程/桥就绪
4) 浸泡（10 分钟，每 20s 四路调用）：30 轮 120 次调用，失败 0
   内存 807~923MB 稳定（无泄漏趋势），无 OOM，13 个容器进程存活
结论：严格 4GB 条件下，四框架能力共享稳定；已知体验点：Yunzai capability dispatch 比桥注册晚 15~60s
```

### V-2026-12-06-022 宿主安装插件 + 市场兼容（2.2.222，真机）
```
设备：MI6 LineageOS（root），AstrBot 4.26.7
1) 市场正常安装（框架运行中）：LivingMemory 2.16.1 安装成功并加载
   已装列表：astrbot_plugin_arkstar_bridge / livingmemory
2) 版本不兼容案例：meme_manager 5.5.2 要求 AstrBot >=4.28.2 → 安装失败（预期，市场已标注禁装）
3) 宿主安装（AstrBot 停止）：proactive_chat v1.3.0-beta.2
   FW[hostinstall] {"ok":true,"dir":"astrbot_plugin_proactive_chat","files":152,"deps":true,"needs_restart":true}
   启动 AstrBot 后日志：Loaded plugin astrbot_plugin_proactive_chat（插件实例已创建）
   已装列表出现该插件 ✅
4) 能力桥：/api/cap/dispatch /help → astrbot:dispatch ✅
5) 协议端：3001/6099 正常
```

### V-2026-12-06-023 AstrBot 4.30.3 升级（2.2.223，真机）
```
设备：MI6 LineageOS root
1) 导入新 astrbot.fwpkg（144MB，1615 entries，sha 931f7e03…），安装完成
2) 启动：AstrBot v4.30.3 / WebUI ready at 6185 / arkstar-bridge registered ✅
3) 能力桥：/api/cap/dispatch /help → AstrBot v4.30.3 中文帮助 ✅
4) 模型配置迁移：provider=DeepSeek / model=deepseek-chat / key_set=true ✅
5) 之前不兼容插件：meme_manager 5.5.2（要求 >=4.28.2）安装成功并加载（17 个 Mixin 指令）✅
6) 已装插件：bridge / livingmemory / proactive_chat / meme_manager
7) 资源：容器 4.3G、AstrBot RSS 257MB、MemAvailable 3.7GB（6GB 设备）
```

### V-2026-12-06-024 市场描述与兼容提示（2.2.224，真机截图确认）
```
聚合 → AstrBot 市场：卡片显示 名称/作者/版本/星标/版本要求 + 2 行描述
  meme_manager 卡片：需 AstrBot >=4.28.2，按钮为「宿主安装（不启动框架）」（AstrBot 未运行）
顶部提示：本机 AstrBot 4.30.3 · 已过滤不兼容插件的安装按钮
共 3718 个插件可浏览
```

### V-2026-12-06-025 市场已安装状态（2.2.225，真机截图）
```
/api/market/astrbot/list?q=meme:
  anka/meme_manager          installed=true  installed_version=5.5.2
  其它搜索项 installed=false
UI（聚合 → AstrBot 市场）：
  表情包管理器卡片：绿色「已安装」徽章 + 按钮「已安装」禁用
  LivingMemory 卡片：同样显示「已安装」
共 3719 个插件可浏览
```

### V-2026-12-07-001 v1.1.0 发布验收（2.2.226）
```
1) 全量回归：10 个测试文件 802 PASS / 0 FAIL（含市场测试修正）
2) preflight：全部通过
3) 真机（MI6 LineageOS）：
   版本 2.2.226 安装成功、冷启动 90s 内 QQ online / 3001+6099 正常
   市场 installed 字段：meme_manager installed=true/5.5.2；其它 false
   AstrBot 4.30.3 运行、4 插件加载、能力桥 /help 命中
4) 发布件：全内置 545MB / 单机 359MB / 框架包 185.8MB（debug 签名）
5) 截图：4 张更新（对话内容已模糊）
6) v1.1.0 发布说明重写（功能/限制/验收/存储要求 ≥10GB）
```

### V-2026-12-07-002 v1.1.0 去敏重建（2.2.227）
```
扫描范围：release 文档/源码 assets/aibot 脚本/全内置 APK 内文本/框架包 manifest 与脚本
发现并修复：
  · qq_bot.py WATCH_GROUP 默认个人群号 -> 0（由 config/env 指定）
  · qq_sys_groups.json 个人群名映射 -> {}
  · webui.py 遗留硬编码群号/群名（3 处）
  · docs 中群号/群名引用
  · 源码残留运行时 caps.json -> 空注册表
其余数字为示例/常量/时间戳（123456789、1073741824、unix ts），非敏感
```

### V-2026-12-07-003 低配设备框架休眠 + 内存地板（2.2.228，真机）
```
设备：MI6 LineageOS 18.1（6GB，root），App 2.2.228
1) 内存地板实测（无框架 / 单框架）：
   App(Java+webui+qq_bot) PSS 62~95MB，RSS 136~172MB
   协议端容器（Linux QQ 132~142MB + NapCat node 137~250MB + network 37MB
                + zygote 70MB + Xvfb 10MB + proot/webui）RSS 430~540MB
   NoneBot2 常驻 +51MB（51.3MB）；Koishi +58MB（58.4MB，heap 192 上限）；AstrBot +257MB
   结论：3GB 设备可跑「内置机器人 + 0~1 轻框架」，4GB 舒适，2GB 不可行
2) 强制休眠：sleep:koishi -> fw_sleep/koishi marker 生成，state=status sleeping
3) 自动唤醒：/api/cap/dispatch prefer=koishi "echo wake-test"
   -> 等待 8.5s，ok=true，reply="wake-test"，marker 清除，koishi 恢复 running
4) 自动 sweep：settings.json enable + idle 1 分钟 + last_used 改为很旧
   -> 45 秒内自动休眠（marker + state sleeping）
5) 设置页 UI：显示「低配设备框架休眠」卡片
   「本机等级 S · 内存 5724MB · 高性能设备默认关闭 · 空闲 1 分钟后休眠」
6) 门控：S/A 默认关（本机 S 实测默认关）；B/C 或 ram<=4200MB 默认开
```

### V-2026-12-07-004 3GB 极限压测（2.2.228，真机模拟）
```
环境：MI6 LineageOS root；tmpfs 占 2.5GB -> MemAvailable 1.22~1.35GB；swap 关闭；cpuset 限 4 核
      四框架全部「仅能力」模式（QQ 未登录，未走接管路径）
1) 协议 + NoneBot2：容器 RSS 492MB；200 请求/8 并发 100%，QPS 31.45，p50 207ms p99 1442ms
2) + Koishi：容器 RSS 552MB；200/8 100%，QPS 78.84，p50 89ms p99 306ms
3) + AstrBot：容器 RSS 772MB，可用 988MB；200/8 100%，QPS 14.65，p50 75ms p99 3064ms
   5 分钟浸泡 93 次 0 失败，最低可用 921MB
4) + Yunzai：容器 RSS 829MB，可用 826MB；四框架 60 秒内全部 running
   200/8 100%，QPS 19.19，p50 97ms p99 2214ms；5 分钟浸泡 128 次 0 失败，最低可用 764MB
5) 空闲休眠：60s 自动休眠（释放约 78MB），dispatch 10.5s 自动唤醒成功
6) OOM：全程无 Killed process / lowmemorykiller；MemFree 最低 220MB（页缓存可回收）
结论：3GB 无 swap 设备可稳定跑内置机器人 + 1~4 个仅能力框架
注：本轮 QQ 未登录，接管（takeover）路径未在 3GB 下复测；6GB 下接管 + 四框架已于 V-018 验证
```

### V-2026-12-07-005 插件自带控制台适配 + 面板免登录（2.2.232~236，真机）
```
设备：MI6 LineageOS 18.1 root，四框架（仅能力）
1) 插件页面发现（动态）：4 插件 → 8 页面
   livingmemory dashboard / meme_manager app（AstrBot API 校正后）
2) 真机打开：
   LivingMemory → 插件页 → 显示「知识图谱」界面 ✅
   表情包管理器 → 插件页 → 显示「第一次使用/前往广场」界面 ✅
3) AstrBot 面板免登录：直接进 Dashboard（下午好/运行正常），无登录页/无改密弹窗 ✅
4) framework_panel：astrbot panel=true auth=jwt；koishi panel=true auth=none；
   nonebot2 panel=false（JSON）；yunzai panel=false（GitHub 占位页/无面板）
5) 端口冲突修复：四框架同时启动 port 分配唯一（astrbot 6185 / koishi 6189 /
   nonebot2 6187 / yunzai 6231），Koishi 不再指向 AstrBot 页面
6) 遗留：插件独立端口(4100)发现偶发为空（root 归因/socket 扫描需加固）；
   面板「无面板」置灰在部分刷新时机下需重进页面生效
```

### V-2026-12-07-006 端口发现加固与面板刷新（2.2.237~240，真机）
```
1) PortScanner 真机：root 第一步 LISTEN=1，成功发现 4100（插件控制台）
   ports_scan.json: method=root, ports=[4100]
   plugin_ui 补 title 后：{"port":4100,"hint":"主动消息管理端"}
2) 端口唯一性：四框架 astrbot 6185 / koishi 6186 / nonebot2 6187 / yunzai 6230(tcp6) 无冲突
3) framework_panel 真机：astrbot true(jwt) / koishi true / nonebot2 false / yunzai false
4) 插件页 iframe 高度注入已加入（onPageFinished + 1.5s 复修）
5) 遗留：
   · 「无面板」按钮置灰在部分旧页面/缓存下仍显示「打开面板」（Java DOM 兜底
     MutationObserver 已加但部分场景未生效，待下一轮定位）
   · 插件页高度修正未截图确认
```

### V-2026-12-07-007 UI 版本确认（2.2.241，真机）
```
logcat: chromium [INFO:CONSOLE(1)] "ARKUI=2.2.241"
→ WebView 确实加载当前版本 console（排除旧页面/缓存假设）
遗留：NoneBot2/Yunzai 卡片在真机上仍显示「打开面板」，
      尽管 console 源码与 DOM 兜底脚本均判定 panelNo=true，
      需下一轮抓取实际 DOM/渲染路径定位（该问题仅影响按钮文案，不影响功能）
```

### V-2026-12-07-008 插件页自适应尝试（2.2.241~250，真机）
```
1) 「无面板」按钮：真机已生效（Yunzai 卡片显示灰色「无面板」+ 说明）
2) 插件页高度：
   · 纯高度注入 → 只显示 1/3，下方黑
   · 宽视口模式 → 布局错位/重叠（对 dashboard 插件页有害）
   · 最终回退为白底最小干预：页面按自身布局渲染
3) PLUGPAGE 日志：vw=360 vh=616（WebView CSS 视口），插件页为桌面布局，
   窄屏下部分插件内容（如 LivingMemory 初始化态）显示不完整
4) 结论：插件自带控制台「可打开、可鉴权、多插件多页面」已达成；
   桌面型插件页在手机窄屏下的自适应需要插件自身响应式或独立窗口方案
```

### V-2026-12-07-009 插件页独立直载（2.2.251~252，真机通过）
```
1) plugin_ui 返回每页 path = /api/v1/plugins/<plugin>/views/<page>/_t/<asset_token>/
   宿主机 fetch 该路径：HTTP 200，HTML 41,682 字节
2) App 内打开 LivingMemory「知识图谱」：满屏自适应渲染
   头部/工具栏/统计卡/搜索框全部正常，无 dashboard 外壳挤压、无裁切黑边
3) 通用性：页面列表来自 /api/plugin/get（meme_manager app 同路径可用）
4) 结论：插件自带控制台体验问题解决
```

### V-2026-12-07-010 录屏前全流程回归（2.2.256，v1.1.1）
```
1) 冷启动 + 四框架同时启动：约 75 秒全部 running，端口 6185/6186/6187/6231 唯一
2) 扩展页：无「有提示」黄条；内置框架准备完成
3) 帧面卡片：
   AstrBot/Koishi 运行中显示整行「打开面板」
   NoneBot2/Yunzai 显示灰色「无面板」+ 说明
   AstrBot/Koishi 停止时不显示「无面板」（按钮隐藏）
4) AstrBot Dashboard：直接进入（晚上好/运行正常），统计卡正常显示，无「统计数据加载失败」
5) Koishi 控制台：打开正常（欢迎使用 Koishi）
6) 插件页独立直载：LivingMemory 满屏渲染（上一版已验）
7) 端到端：4100 插件控制台可发现、可打开
8) 存储：清理后 /data 可用 3.8GB（录屏前建议保持 >3GB）
```

### V-2026-12-07-011 2GB 实验性压测（2.2.257，真机通过）
```
方法：MI6 内核未启用 memory cgroup（/proc/cgroups 无 memory），无法硬限制 2GB；
     改用 tmpfs 占位把 MemAvailable 压到 ≈1.9~2.1GB，模拟 2GB 设备。
步骤与结果：
1) 压力注入：tmpfs 2.0GB，MemAvailable 2385MB（MemFree 91MB，Shmem 1.57GB）
2) App 冷启动：UI 正常，webui /api/version 返回 local=1.1.1 app=2.2.257
3) 冷启动 + 四框架（能力模式）：
   AstrBot(6185) / Koishi(6186) / NoneBot2(6187) / Yunzai(6230) 全部 running
   进程实测：main.py、koishi、bot.py、yunzai 均存活，无 OOM kill
4) 功能：AstrBot Dashboard 正常打开（运行正常/统计卡正常）；
   LivingMemory 插件页独立直载满屏渲染正常；Koishi/NoneBot2/Yunzai 端口 HTTP 200
5) 90 秒稳定性采样（每 15s）：MemAvailable 1.93~1.96GB 稳定，
   四框架 4/4 持续 running，App 进程存活，无低内存杀进程日志
6) 恢复：卸载 tmpfs 后 MemAvailable 回 3.29GB，设备正常
结论：模拟 2GB 可用内存下，四框架能力模式可启动、可打开面板/插件页、短时稳定运行。
```

### V-2026-12-07-012 手动刷新按钮（2.2.258~259，真机通过）
```
1) 概览 → 运行状态卡片右上角「刷新状态」：点击出现 toast「运行状态已刷新」，
   重新拉取 /api/qq、/api/model、/api/gallery、框架列表、面板/插件控制台
2) 扩展 → 框架卡片右上角「刷新状态」：点击重拉框架列表与运行状态
3) 两处按钮风格与「技能/能力」卡片刷新按钮一致（skrefresh 样式）
```

### V-2026-12-07-013 协议端启动失败修复（2.2.260，真机通过）
```
现象：App 顶栏长期显示「协议端未启动」，napcat-run.log 反复出现
      账号不一致（上次 3997864440，这次 3943475153），为免频繁重登已中止
根因：napcat 配置目录残留旧账号 onebot11_3943475153.json，
      启动脚本按字母序取到旧账号，与 .bot_uin=3997864440 不一致 → exit 1
修复：
1) 立即处理：把旧账号 3943475153 的 onebot11/napcat/napcat_protocol 配置改名 .stale
2) 代码修复（2.2.260）：UIN 优先取 .bot_uin；无锁时才用最新 onebot11 配置；
   不再因旧配置存在而中止
验证：重启协议端后 QQ 进程拉起、6099 正常、二维码正常显示（等待扫码登录）；
      2.2.260 冷启动后协议端可直接启动，不再出现「账号不一致」中止
```

### V-2026-12-07-014 面板跳页与滚动修复（2.2.261~262，真机通过）
`
1) 点插件「打开面板」不再跳对话页：框架未运行时 toast 提示；加载失败回「控制→扩展」
2) AstrBot Dashboard 划不动根因：Vue/Vuetify 固定视口（SCROLLDBG inner=616 bodyH=616 docH=616），
   整页无滚动容器；注入 #app/.v-main/.v-application overflow:auto + height:auto 后
   SCROLLAFTER 正常，真机滑动可浏览 活跃会话/系统状态/快速引导 等下方内容
3) 设备状态：QQ 在线、四框架 running
`

### V-2026-12-07-015 主人身份共享 + 市场可共享标签（2.2.272~273，真机通过）
```
改动：
1) qq_bot.py 能力共享协议 v1：能力桥/插件中间人 dispatch 携带 sender {role,name?} 与 bot.self_id；
   主人按 OWNER_UID 映射 owner（群管理员不升级），入队消息带昵称/机器人 uin
2) market_astrbot.py / webui.py / console.html：新增 GET /api/plugin_share?framework=astrbot[&refresh=1]，
   扫描已装插件注册的消息命令（shareable/commands，60s 内存+磁盘缓存）；
   已装/市场条目补 shareable/commands/installed_dir，console 显示「可共享·N 命令」/「无命令」/未装「装后检测」

构建：preflight 全过（1 项 console 体积告警，正常）→ bump 2.2.273(440) → full 版 → zipalign+debug 签名
产物：D:\buildtest\Arkstar-Host-2.2.273-full-debug.apk 571,527,233 B，sha256 f16a920e9775…
      包内改动文件与源码 md5 一致（qq_bot.py 747f786c… / market_astrbot.py c7ab1ce5… /
      webui.py 0d0cd2bb… / console.html a3625c01…）
安装：adb install -r 成功；设备原 2.2.271(438)，新旧包同为 debug 证书（A8:86:67…D1:62:16）

设备验证（6e91d153，MI6）：
1) dumpsys package com.botagent：versionName=2.2.273 versionCode=440；设备部署的 aibot 文件 md5 与源码一致
2) 冷启动 am start -S 成功；GET /api/version → {"local":"1.1.1","app":"2.2.273"}
3) GET /api/plugin_share?framework=astrbot → ok:true，4 个插件：livingmemory{true,1}、
   proactive_chat{true,9}、meme_manager{true,1}、arkstar_bridge{false,0}；
   refresh=1 重扫正常；framework=koishi → ok:false code=unsupported_framework（优雅降级）；
   GET /api/market/astrbot/installed 对应项含 shareable/commands/installed_dir
4) /api/qq：online=true，nap_state=online，nap_phase=ready，port3001=true，uin=3997864440，
   ports=[3001,6099,8080]；启动初期短暂 waiting_qrcode（nap_state=logged_out），
   00:08:50 NapCat 日志「二维码已被扫描，等待确认…」后登录成功（非本代理操作，未主动扫码）
5) 四框架 .state.json 均 stopped、无进程/无框架端口：astrbot(lastError=进程已退出,phase=failed)，
   koishi/nonebot2/yunzai(status=stopped，phase 残留 running)；UI 顶栏「框架接管中（无框架运行）」、
   运行状态「服务 未运行」；当前无框架运行，属正常（未手动启动）
结论：市场可共享标签（API + 已装列表字段 + 降级）真机通过；主人身份共享代码已进包并部署到设备，
因未主动发 QQ 消息，消息路径的 sender.role=owner 端到端待有消息流时复测。
```

### V-2026-12-08-016 v1.1.2 发布构建与发布资料同步（2.2.274 / versionCode 441）
```
构建：bump 2.2.274（versionCode 441）→ full 版 + single 版（both）+ 框架包（frameworks.zip），debug 签名
产物（D:\buildtest\release\upload112\）：
1) full.apk        571,527,233 B  sha256 fd515061d1b4…
2) single.apk      376,675,581 B  sha256 e1a32d7f4c7f…
3) frameworks.zip  194,847,315 B  sha256 ee357693dabd…
签名：debug 证书 CN=Botagent（SHA-256 A8:86:67:4E:E7:1B:26:50:62:A5:31:75:F3:D3:3C:3F:A3:43:5C:65:B6:E1:22:57:77:6C:C4:57:51:D1:62:16），
      与 v1.1.1 发布包同证书 → 可覆盖安装升级（441 > 上一版 440），不卸载、不清用户数据
校验：AndroidManifest versionName=2.2.274 / versionCode=441；version.json version=2.2.274 / code=441 / versionCode=441；
      SHA256SUMS-v1.1.2.txt 与三件产物一致；CHANGELOG / README / release-checklist / RELEASE-v1.1.2.md 版本口径统一
补记：更新检测分支原指向不存在的 v2 内置运行时分支，已改为远端实际存在的 main
      （aibot/webui.py:589 raw、:593 jsdelivr、:3380 hot_github 默认分支）；该改动在 APK 内，需 2.2.275 重新构建
审计：v1.1.2 发布资料一致性审计 P0 = 0（无阻断项；补齐发布说明入仓 docs/releases/、验证记录、README/检查清单升版）
```

### V-2026-12-08-017 v1.1.2 发布构建与 2.2.275 设备修复验证（2.2.275 / versionCode 442）
```
构建：build-two-editions.ps1 -Edition both -PackFrameworkZip -Version 2.2.275
      → full 版 + single 版 + 框架包（frameworks.zip）；两 APK 以 debug 签名（构建时临时移走正式签名配置，
      确保回退 debug.keystore，与已装 2.2.275 同证书）
产物（D:\buildtest\release\upload275\）：
1) full.apk        571,552,161 B  sha256 f51511bf0f80c0ec9125528c81910e8c4b554648…
2) single.apk      376,700,509 B  sha256 aeaadc6fd805a7050aace744ed0c18cd3c0bb7519…
3) frameworks.zip  194,847,315 B  sha256 a5413af2b9fd00095a7b25123274c710a83e64fd4…
校验：aapt2 dump badging → versionName=2.2.275 / versionCode=442（两 APK）；
      apksigner verify --print-certs → CN=Botagent，SHA-256 A8:86:67:4E:E7:1B:26:50:62:A5:31:75:F3:D3:3C:3F:A3:43:5C:65:B6:E1:22:57:77:6C:C4:57:51:D1:62:16
      → 与 2.2.274 / v1.1.1 发布包同证书，可覆盖升级（versionCode 442 > 441，不卸载、不清用户数据）；
      frameworks.zip 14 条目、无反斜杠条目名；SHA256SUMS-v1.1.2.txt 与三件产物一致
真机验证（设备监控中采集；本代理未执行 adb install/重启等写操作）：
      四框架 running；QQ online；qq 单组（单进程/单组会话）；6199 单监听；自愈脚本 6/6 内置自动补装；
      .state 相位回写实测（phase 与真实运行状态一致）
本轮修复：AstrBot 平台端口冲突；协议端重启彻底化（单组 QQ、清孤儿 dbus）；6 个自愈脚本内置自动补装；
          .state 相位回写；runner 路径校验；更新检查分支修复（v2-embedded-runtime → main）
发布资料：docs/releases/RELEASE-v1.1.2.md（2.2.275）、README / release-checklist 版本口径同步；
          version.json（2.2.275 / code=442 / versionCode=442）与 apk_src_v2/AndroidManifest.xml（442 / 2.2.275）一致
结论：构建 / 签名 / 版本 / 产物校验全部通过，设备侧本轮修复项验证通过；P0 = 0，无阻塞项
```

### V-2026-12-08-018 v1.1.2 最终发布构建与 2.2.276 协议端自愈死循环修复验证（2.2.276 / versionCode 443）
```
构建：build-two-editions.ps1 -Edition both -PackFrameworkZip -Version 2.2.276
      → full 版 + single 版 + 框架包（frameworks.zip）；两 APK 以 debug 签名（构建时临时移走正式签名配置，
      确保回退 debug.keystore，与已装 2.2.276 同证书）
产物（D:\buildtest\release\upload276\）：
1) full.apk        571,552,161 B  sha256 53fd42868fcec24d15ae3a00ff8439923258d23901b93718a32b83cbef0f472a
2) single.apk      376,700,509 B  sha256 c369d8fb60a77d31958fe75a5d09eab2a4dfcc60e226e4d340284c7ef8627260
3) frameworks.zip  194,847,316 B  sha256 75e8828e6f8ed94fc9e24a9b068c7e085e5b2afb6d552eaf5c1aa3f5969b001a
校验：aapt2 dump badging → versionName=2.2.276 / versionCode=443（两 APK，package=com.botagent）；
      apksigner verify → OK，--print-certs → CN=Botagent, O=Local, C=CN，
      SHA-256 A8:86:67:4E:E7:1B:26:50:62:A5:31:75:F3:D3:3C:3F:A3:43:5C:65:B6:E1:22:57:77:6C:C4:57:51:D1:62:16
      → 与 2.2.275 / v1.1.1 发布包同证书，可覆盖升级（versionCode 443 > 442，不卸载、不清用户数据）；
      full.apk 含 4 框架包（astrbot/koishi/nonebot2/yunzai，另有 demo），single.apk 不含；
      frameworks.zip 14 条目、0 条反斜杠条目名；SHA256SUMS-v1.1.2.txt 与三件产物一致
真机长稳观察（设备监控中采集；本代理未执行 adb install / 重启等写操作）：
      1000s+ 连续观察：19 次采样 3001 均在线（19/19）、0 次掉线、协议端进程未变（900s 超时点无 kill）、
      四框架 running、QQ online 且无需再次扫码；与修复前「每 15 分钟掉线」对比，掉线现象消失
本轮修复（2.2.276）：Container.run timeoutSec<=0 不装 RunWatchdog；ProtocolHeal / MainActivity 全部
      napcat-run 启动入口传 0；ProtoWatchdog 改用 ProtocolHeal.runtimeReady 判据并删除重复 restartProto
      （自愈单一路径）；扫码等待静默 30 分钟 + need_qr.flag；killProtocolResidue 改 TERM → 3s → KILL
发布资料：docs/releases/RELEASE-v1.1.2.md（2.2.276）、README / release-checklist 版本口径同步；
          version.json（2.2.276 / code=443 / versionCode=443）与 apk_src_v2/AndroidManifest.xml（443 / 2.2.276）一致；
          仓库 apk_src_v2 Java 同步到 2.2.276（Container/ProtocolHeal/BotService/ProcessJanitor/MainActivity/Frameworks/RuntimeManager）
结论：构建 / 签名 / 版本 / 产物校验全部通过；协议端 900s 自愈死循环修复经 1000s+ 长稳确认；P0 = 0，无阻塞项
```

## V-2026-12-09-019 · 2.2.277 掉线通知/远程二维码/重试限制

- 背景：12-08 夜间长稳（20:11~12-09 12:24，960 条无缺口）显示 QQ 登录态约每 2 小时被服务端作废；
  01:44~12:24 无人扫码离线 10.7h，NapCat 每 2 分钟重试（drops 429 次）。
  排除：本地 15 分钟定时杀（2.2.276 已修）、多端登录、安全提示。
- 2.2.277（444）改动：
  · AlertNotifier：掉线高优先级通知（Channel arkstar_alerts，IMPORTANCE_HIGH，qq_alert.flag 去重，online 自清）
  · ProtocolHeal.tick：need_qr 通知；10min 失败≥5 或 need_qr≥15min → TERM→3s→KILL 协议端组 + proto_guard 禁自愈
  · WebUI：GET /api/qq/qr（150s 新鲜度，404 兜底）；/api/qq 增加 need_qr/qr_url；restart 前清标记
  · console.html：概览掉线横幅 + 大图二维码 + 刷新/扫码按钮
- 构建：D:\buildtest\Arkstar-Host-2.2.277-full.apk（debug 签名，SHA256 ea171e3379cc…）已装机。
- 验证：调试通知 id=2002 channel=arkstar_alerts importance=4 已投递（MIUI 通知横幅需人工放行）；
  /api/qq/qr 新鲜→200 PNG、过期→404；在线时横幅隐藏；四框架/QQ 自愈后正常。
- 待验证：真实掉线路径端到端（等下一次 QQ 掉线观察通知可见性与重试限制生效）。

## V-2026-12-09-020 · 2.2.277 P0 端到端验证（真实掉线）

- 掉线：约 20:05 QQ 登录态失效（等待扫码）；约 22:09 用户扫码恢复，离线约 2 小时。
- 通知：用户确认看到「QQ 掉线，需要扫码」通知（勿扰关闭、横幅开启）。
- 限流：need_qr 持续 15 分钟后 proto_guard 生效、协议端进程组被停止；
  drops 计数 49→86（约 37 次重试后停止，未再无限重试）。
- 恢复：用户点扫码 → 清 need_qr/proto_guard → 重新拉起协议端 → 扫码成功 → 3001/6099/8080 恢复。
- 结论：P0 三项（通知/远程二维码/重试限制）端到端达标。
- 观察：本次会话寿命约 2.4h（17:43 恢复 → 20:05 掉线），与平均 2~2.6h 一致；
  离线时长取决于人工响应（本次 2 小时），非系统故障。
- 备份记录：设备端事件在 /sdcard/arkstar_monitor/events.log；PC 副本在 _probe/monitor/。

## V-2026-12-11-021 · 2.2.277 长稳（68.4h 采样，0 缺口）

- 设备小米 6（LineageOS 18.1/Android 11/6GB），App 2.2.277，四框架同开。
- 本地：采样 4049 条、缺口 0；四框架非全 running 仅 1 次、qq_bot 非单实例 1 次；
  内存可用 2.92~3.96GB（均值 3.23），温度 20~31℃，load1 均值 3.91。
- QQ：3001 在线率 35.4%；掉线 14 次；会话寿命中位约 2.3h；
  夜间无人扫码时离线 7~17 小时；通知/限流/扫码恢复链路实测有效。
- 结论：宿主与框架层稳定；QQ 掉线为服务端会话回收，非本地 bug；企业/工作室场景应使用官方通道或企微/Webhook 兜底。
- 报告：docs/longrun-2.2.277.md

## V-2026-12-12-022 · 2.2.278 模式切换自动重启框架真机验证（exp.2）

- 设备小米 6（LineageOS 18.1/Android 11/6GB），已安装 `2.2.277-exp.2`（versionCode 9002，
  debug 签名 CN=Botagent）验证包；本轮发布代理只做构建/同步，**未 adb install、未改动设备**。
- 切换实测（控制台「接管」卡片，四框架运行中）：
  1) `builtin → framework`：**67.1 秒**完成（运行中框架全部停 → 按 takeover 重启 → 就绪）；
  2) `framework → builtin`：**63.2 秒**完成（运行中框架全部按 capability 重启，AstrBot 关 aiocqhttp 平台）；
  3) 切回 builtin 后同一条群消息**无双收**：修复前 AstrBot takeover 仍连 3001，会和内置机器人同时回复，
     本版切回后只由内置机器人回复一次；
  4) **能力桥 6198 正常**，四框架 capability 链路可用。
- 日志：Java `MODE switch builtin<-framework restart frameworks: [...]` +
  `MODE switch ... -> done ready=[...] queued=[] failed=[] elapsed=Ns`；Python `[mode] MODE switch ...`。
- 结论：exp.2 模式切换修复合入 2.2.278 正式版；切换耗时 60~70 秒量级，无双收消息，能力桥正常。
- 基线数据：68.4h 长稳（4049 采样、0 缺口、四框架异常 1 次、内存均值 3.23GB）见 V-2026-12-11-021；
  协议端 900s 自愈死循环修复（2.2.276）见 V-2026-12-08-018。

## V-2026-12-12-023 · 2.2.279 图片工具前缀门控真机验证（exp.3）

- 设备小米 6（LineageOS 18.1 / Android 11 / 6GB），安装 `2.2.277-exp.3`（versionCode 9003，
  debug 签名 CN=Botagent）验证包；本轮发布代理只做构建/同步，**未 adb install、未改动设备**。
- 被测包与待合并源码一致性：APK 内 `assets/aibot/agent.py`（a77194a1…）、`capability.py`（9fa54f8c…）、
  `plugin_broker.py`（08d56a04…）、`config.default.json`（3bf0b3d8…）SHA256 与源码逐字节一致（共 85 个 aibot 文件）。
- 门控实测（POST /api/chat，主人身份，逐条发送；logcat 采集）：
  1) `你好` → `IMGTOOL gate deny prefix=搜发|来张图|搜车牌号 text=你好`；SSE 无 tool 事件，
     仅文本回复，**无图片上传**（本次修复目标）；
  2) `晚上好` → `IMGTOOL gate deny ... text=晚上好`，同样仅文本回复、无 tool 事件；
  3) `来张图` → `IMGTOOL gate allow prefix=来张图`，模型正常调用图片链路工具（random_local_image）；
  4) `搜车牌号 测试` → `IMGTOOL gate allow prefix=搜车牌号`，正常放行；
  5) `搜发 测试` → `IMGTOOL gate allow prefix=搜发`，正常放行。
- 时间序列（logcat）：22:38:38 deny 你好；22:48:18 deny 你好；22:48:41 allow 来张图；
  22:48:50 allow 搜车牌号；22:48:55 allow 搜发；22:49:05 deny 晚上好；22:49:19 allow 来张图；
  22:49:42 deny 你好。
- 附带观察：allow 回合图片链路已放行，但测试设备图库文件读取报 `Permission denied`
  （`gallery/safe/*.jpg`，属测试环境图库权限问题，与门控判断无关）。
- 结论：前缀门控「普通聊天 deny、图片请求 allow」在 exp.3 真机通过；合入 2.2.279 正式版
  （替换 GitHub Release v1.1.2 资产）。

## V-2026-12-12-024 · 2.2.279 IPv6 不可达 → IPv4 优先（模型调用 63.8s → 1.9s）

- 现象：设备所在网络 IPv6 不可达，Python/requests 默认按 getaddrinfo 顺序先连 IPv6，
  连接要等满默认超时才回退 IPv4；表现为软件内聊天长时间无响应（「卡死」），
  实测 `/api/agent/chat`「你好」单次 **63.8 秒**。
- 修复：`aibot/agent.py` 在 `socket.setdefaulttimeout(30)` 之后新增 `_prefer_ipv4()`：
  包装 `socket.getaddrinfo`，对 `AF_UNSPEC` 查询把 `AF_INET` 结果排到 `AF_INET6` 之前；
  异常静默（不改原有行为）。py_compile / pyflakes 通过，已随 2.2.279 重新构建进包。
- 实测（同设备同网络，修复后）：`/api/agent/chat`「你好」**1.9 秒**（63.8s → 1.9s）。
- 产物校验（重建后）：full/single APK 内 `assets/aibot/agent.py` SHA256
  `9623052a6cc640b56fd28ad23f9a46fc6c55ab54f1b3e6c1baa48ee3d32e04f3`（152,973 B）与源码一致；
  versionName=2.2.279 / versionCode=447，debug 签名 CN=Botagent。
- 结论：IPv6 不可达网络的模型调用卡顿修复，已并入 2.2.279（替换 v1.1.2 资产）。

## 2026-12-21

### V-2026-12-21-025 2.2.280 / v1.1.3 合并发布（exp.4 + TTS、7 天长稳、构建校验）（✅）

- **合并**：`D:\repo2\phone-botagent` 的 `main`（b820eee = 2.2.279）fast-forward 合并 `feat/tts-voice`（87a08b1，6 个 TTS 提交）；源码目录 `E:\Arkstar-Host个人端项目\源码` 为 exp.4 + TTS 最新状态。以源码为准同步 `aibot/*`、`apk_src_v2/*`、`tools/*`、`docs/*` 及根文件（README / CHANGELOG / version.json / config.example.json / install_phone.sh）与 `.github` 工作流；保留 feat 的 `docs/voice-tts.md` 与验证记录（SHA-256 与源码一致），新增 `docs/longrun-7d.md`、`docs/releases/RELEASE-v1.1.3.md`、`tools/test_skill_events.py`；历史 release 文档保留。
- **版本**：`version.json` → 2.2.280 / `code`=448 / `versionCode`=448，notes 更新（TTS + exp.4 + 7 天长稳）；`apk_src_v2/AndroidManifest.xml` 与 `D:\buildtest\AndroidManifest.xml` 两处 448 / 2.2.280；`preflight.py --fix` 全过。
- **7 天长稳**：`E:\Arkstar-Host个人端项目\7天在线长稳报告.md` → `docs/longrun-7d.md`（逐字）。窗口 2026-12-08 20:11 ~ 12-15 20:10；**9943 采样 / 0 缺口、在线率 43.5%、掉线 31 次、会话中位 1.85h、内存均值 3.15GB、AstrBot 10/9943、Yunzai 4/9943**；NoneBot2 自 12-14 起停用（12-21 21:19 已手动恢复监控并拉起）。
- **TTS 验证**：`tools/test_voice.py` **112/112**（本次发布前复跑）；V-2026-12-15-001~006（离线单测、合成服务、发送回退、控制台 `/api/settings`、`voice_mode` 真机自动语音 2 条送达、配置热加载）；V-2026-12-19-001/002（听感修复 + 手机侧合成 A/B）。真实 QQ 语音端到端在 12-15 通过；12-19 合并分段后的版本当时 QQ 离线，只做手机侧合成与直连 NapCat 探针。
- **exp.4 单测复跑**：`test_caps` 115、`test_broker` 108、`test_image_gate` 65、`test_agent_chat` 58、`test_skill_dispatch` 23、`test_skill_events` 66 全过；`test_mode_switch` PASS。
- **构建**：`powershell -NoProfile -ExecutionPolicy Bypass -File D:\buildtest\build-two-editions.ps1 -Edition both -PackFrameworkZip -Version 2.2.280`；构建前临时移走 `D:\buildtest\release-keystore.properties` 与 `arkstar-release.keystore`（构建后已恢复），构建日志回退 debug 签名。输出 full 572,251,101 B（SHA-256 `c37aa86cd0f0…`）、single 377,399,449 B（`e15ad16d83c3…`）、frameworks.zip 194,846,197 B（`c428babf23bf…`）。
- **校验**：`aapt dump badging`：full / single 均 `versionCode=448` / `versionName=2.2.280`；`apksigner verify --print-certs`：v1/v2/v3 通过，signer CN=**Botagent**（SHA-256 `A8:86:67…D1:62:16`）；`zipalign -c 4` 通过；full 内 `assets/aibot/{agent.py,qq_bot.py,webui.py,capability.py,config.default.json,…}`、`assets/{console.html,setup.html,runner.sh}` 与源码 SHA-256 一致；full 内 `assets/prebuilt_{astrbot,koishi,nonebot2,yunzai}.tar.gz` 与 `D:\buildtest\assets\frameworks\*.fwpkg` SHA-256 一致，nonebot2/koishi/yunzai 含 `EXCLUDED_IN_CAPABILITY` / `capability_only` / `capabilityOnly` 标记。
- **发布件**：`D:\buildtest\release\upload280\`（full.apk / single.apk / frameworks.zip / SHA256SUMS-v1.1.3.txt / RELEASE-v1.1.3.md）。
- **未做**：未 commit、未 push、未上传 GitHub、未 adb install；设备保持 exp.4 9004 不动。
