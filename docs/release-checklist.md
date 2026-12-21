# v1.1.3 发布检查清单（2026-12-21，APK 2.2.280）

> APK 2.2.280（versionCode 448）· 发布包使用 debug 签名（CN=Botagent）· 单机版 / 全内置版 / 框架包
> 全新 Release **v1.1.3**（upload280，三件套 + `SHA256SUMS-v1.1.3.txt` + `RELEASE-v1.1.3.md`）。
> 功能基线 = 2.2.279 全部内容（继承 v1.1.2 验收）+ `feat/tts-voice` 的 TTS 语音 + `2.2.277-exp.4` 聊天路由修复。
> 状态：**本地构建与校验完成**；未上传 GitHub、未 push、未 adb install（按指示，留给发布负责人）。

## 一、功能验收

| 项目 | 结果 | 证据 |
|---|---|---|
| 继承 2.2.279 全部功能 | ✅ | 以 v1.1.2 清单与真机验收为基线；本版仅在 `agent.py` / `qq_bot.py` / `webui.py` / `config.default.json` 上叠加 TTS 与 exp.4，未回退（`git merge` 为 ff，源码 diff 仅 exp.4 增量） |
| TTS：`send_voice` + `voice_mode` 自动语音 | ✅ 源码/单测/真机(12-15) | `tools/test_voice.py` **112/112**（本次复跑）；V-2026-12-15-001~006：真机 `voice_mode` 自动语音 2 句 → 2 条送达、控制台 `/api/settings` 校验、配置热加载；V-2026-12-19-001/002 听感修复 |
| TTS：12-19 合并分段听感修复 | ⚠️ 未真实 QQ 语音复验 | 当时 QQ 离线，仅手机侧 4 组样本合成 A/B + 直连 NapCat 探针；单测 112/112；真机听感待用户确认 |
| TTS：控制台语音设置 / 配置热加载 | ✅ | 设置页「语音回复（CosyVoice2）」卡片；`voice_mode` / `tts_server_url` 保存即生效，无需重启 `qq_bot`（V-2026-12-15-006） |
| exp.4：能力分发只处理命令 | ✅ 单测 | `test_caps` **115/115**、`test_agent_chat` **58/58**、`test_broker` **108/108**、`test_skill_dispatch` **23/23**；exp.4 9004 真机已装验证 |
| exp.4：框架 AI 聊天能力模式禁用 | ✅ | NoneBot2 `test_capability_guard` **17/17**；Koishi/Yunzai 能力模式 node 冒烟 PASS（此前 exp.4 验证记录）；AstrBot 不涉及 |
| exp.4：DSML 误回复兜底 | ✅ 单测 | `test_agent_chat` 58/58；`looks_like_tool_call_raw` 命中按 miss 继续宿主模型 |
| exp.4：图片门控 `/来张图` `/搜发` `/搜车牌号` | ✅ 单测 + 继承 exp.3 真机 | `test_image_gate` **65/65**；exp.3 真机 V-2026-12-12-023（无前缀版）；exp.4 改为带 `/` 前缀，真机复验待做 |
| 技能 / 事件 | ✅ | `test_skill_events` **66/66**；`test_mode_switch` PASS（本次复跑） |
| 7 天长稳（基线 2.2.279 + exp.4） | ✅ 报告已归档 | 9943 采样 0 缺口、在线率 43.5%、掉线 31 次、会话中位 1.85h、内存均值 3.15GB、AstrBot 10/9943、Yunzai 4/9943；NoneBot2 12-14 起停用；`docs/longrun-7d.md` |
| 安全/脱敏 | ✅ | 新增 TTS/exp.4 代码未引入真实 token/QQ；示例配置无敏感值；框架包无密钥 |

## 二、发布件检查

| 项目 | 结果 |
|---|---|
| 全内置版 | ✅ `full.apk` **572,251,101 B / 545.7 MB** / SHA-256 `c37aa86cd0f0…`（`…f4a4bba`） |
| 单机版 | ✅ `single.apk` **377,399,449 B / 359.9 MB** / SHA-256 `e15ad16d83c3…`（`…c0662b85`） |
| 框架包 | ✅ `frameworks.zip` **194,846,197 B / 185.8 MB** / SHA-256 `c428babf23bf…`（`…f57be755`）；2.2.280 exp.4 模板（astrbot/koishi/nonebot2/yunzai + manifests + README + SHA256SUMS） |
| 版本 | ✅ `aapt dump badging`：full / single 均 `versionCode=448`、`versionName=2.2.280`；`AndroidManifest.xml` 两处、`version.json`（`code=versionCode=448`）一致 |
| 签名 | ✅ debug 签名（CN=Botagent，SHA-256 `A8:86:67…D1:62:16`）；`apksigner verify` v1/v2/v3 通过；与 v1.1.2 同证书 |
| 签名密钥备份 | ⚠️ 正式签名 keystore 仍在构建机：`D:\buildtest\arkstar-release.keystore` + `release-keystore.properties`；构建时临时移走强制 debug，构建后已恢复，本期发布包未使用 |
| 对齐 | ✅ `zipalign -c 4` full / single 通过 |
| 版本一致性 | ✅ source/repo `version.json`、`apk_src_v2/AndroidManifest.xml`、`D:\buildtest\AndroidManifest.xml` 均为 2.2.280 / 448；preflight `--fix` 全过 |
| APK 内容一致性 | ✅ `assets/aibot/{agent.py,qq_bot.py,webui.py,capability.py,config.default.json,…}`、`assets/{console.html,setup.html,runner.sh}` 与源码逐字节 SHA-256 一致；full 85 个 aibot 文件 |
| 框架包内容 | ✅ full 内 `assets/prebuilt_{astrbot,koishi,nonebot2,yunzai}.tar.gz` 与 `D:\buildtest\assets\frameworks\*.fwpkg` SHA-256 一致；nonebot2/koishi/yunzai 含 `EXCLUDED_IN_CAPABILITY` / `capability_only` / `capabilityOnly`；astrbot 不涉及 |
| CHANGELOG | ✅ 顶部 `## 2.2.280（2026-12-21，v1.1.3 正式版）` |
| 验证记录 | ✅ `docs/verification-log.md` 追加 `V-2026-12-21-025` |
| 7 天报告 | ✅ `docs/longrun-7d.md`（与 `E:\Arkstar-Host个人端项目\7天在线长稳报告.md` 逐字） |
| 发布说明 | ✅ `docs/releases/RELEASE-v1.1.3.md`，与 `upload280/RELEASE-v1.1.3.md` 一致 |
| SHA256SUMS | ✅ `upload280/SHA256SUMS-v1.1.3.txt` 三件套 + 完整 64 位 SHA-256 |
| README | ✅ 下载/版本/签名/已知限制更新到 v1.1.3（2.2.280）；TTS 章节改为「2.2.280 起随正式版」 |
| 仓库同步 | ✅ 源码 → `main`：aibot / apk_src_v2 / tools / docs / 根文件 / .github 逐文件 SHA 对比一致；保留 `docs/voice-tts.md`、验证记录与历史 release 文档；新增 `docs/longrun-7d.md`、`docs/releases/RELEASE-v1.1.3.md`、`tools/test_skill_events.py` |
| Git 状态 | ⚠️ `main` 已 ff 合并 `feat/tts-voice`（87a08b1）；同步产物为工作区改动，**未 commit / 未 push** |
| 未执行动作 | ✅ 未上传 GitHub、未 push git、未 adb install（设备保持 exp.4 9004 不动） |

## 三、已知问题（发布说明已列）

```
1. QQ 非官方协议端（NapCat）约 2 小时被回收登录态，需重新扫码；7 天窗口掉线 31 次
2. TTS 需 PC 端 CosyVoice2/TTS 服务开机并在局域网可访问；脚本/模型不随包分发
3. NoneBot2 能力模式不再提供 /ping /ai（ai_chat 插件不加载）；Koishi/Yunzai 能力模式同样禁用 AI 聊天
4. 官方 QQ Bot 通道默认关闭，需 AppID/AppSecret；群消息需 @、被动回复配额、仅纯文本
5. exp.4 9004 无法直接降级到 448：需卸载重装（versionCode 448 < 9004），会清应用数据
6. TTS 12-19 合并分段听感修复未做真实 QQ 语音端到端验收；7 天数据是 2.2.279 + exp.4 基线
7. exp.4 带 `/` 的图片门控真机复验未做（单测 65/65 通过）
8. 微信/其他协议端不在本版范围
```

## 四、分发

```
GitHub Release：v1.1.3（2.2.280）—— 待发布负责人上传（本代理按要求不上传、不 push）
本期发布件：D:\buildtest\release\upload280\
  full.apk / single.apk / frameworks.zip / SHA256SUMS-v1.1.3.txt / RELEASE-v1.1.3.md
  SHA-256：full c37aa86cd0f0… / single e15ad16d83c3… / frameworks c428babf23bf…
仓库副本：docs/releases/RELEASE-v1.1.3.md
构建日志：D:\buildtest\release\_build280.log；单测日志：_tests280.log；校验脚本：_verify280.py
```

## 五、发布后待办

```
1. 上传 v1.1.3 三件套 + SHA256SUMS-v1.1.3.txt + RELEASE-v1.1.3.md 到 GitHub Release
2. 通知 exp.4（9004）用户先卸载再装 v1.1.3，并提醒备份 config.json
3. 真机复验：TTS（voice_mode 自动语音 / 合并分段听感 / 控制台语音设置）、exp.4 `/来张图` 等带斜杠门控
4. 7 天长稳改跑 2.2.280 正式包；NoneBot2 恢复后观察能力模式
5. 视需要把 exp.4 框架模板二进制同步进仓库（当前仓库 apk_src_v2/assets/frameworks 仍为历史占位，框架包以 frameworks.zip 为准）
6. 后续：协议端可插拔（transport）+ 深度重启 + 多框架接力回归
```
