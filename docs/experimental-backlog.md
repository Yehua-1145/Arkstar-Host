# 实验特性 backlog

> 记录「实验版 APK 先验证、再决定是否并回正式版」的特性。
> 状态：✅ = 已并入正式版（真机或构建验证通过）；🧪 = 实验版已实现、未验收；⛔ = 已回滚或放弃。
> 说明：实验版 versionCode 从 9001 起（`2.2.277-exp.x`），与正式版（444/446…）独立，
> 不发布、不进更新通道；回滚 = 装回正式版或上一实验版 APK。

| 特性 | 状态 | 实验版 | 正式版 | 文档 | 说明 |
|---|---|---|---|---|---|
| 低速快速登录重试（proto_retry） | ✅ | 2.2.277-exp.1 | 2.2.278（446，默认启用） | [proto-retry.md](proto-retry.md) | need_qr 15min 停协议端后按间隔快速登录，预算 6h/12 次；可 `enabled=false` 关闭 |
| 模式切换自动重启框架 | ✅ | 2.2.277-exp.2 | 2.2.278（446） | [mode-switch.md](mode-switch.md) | exp.2 真机验证通过（67.1s / 63.2s，无双收，桥 6198 正常）；builtin 时框架强制仅能力，修双收消息 |
| 搜图类工具前缀门控 + 能力超时 3s | ✅ | 2.2.277-exp.3 | 2.2.279（447，无 `/` 前缀版）；2.2.280（448，带 `/` 前缀版） | [image-tool-gate.md](image-tool-gate.md) | 只有消息以命令前缀开头才下发并放行搜图/发图/打包工具；能力桥/中间人默认超时 8s→3s；exp.4 起前缀改为带 `/`（`/来张图` `/搜发` `/搜车牌号`），单测 65/65；真机复验待做 |
| 能力分发只处理命令 + 框架聊天插件能力模式禁用 | ✅ | 2.2.277-exp.4（9004） | 2.2.280（448） | [image-tool-gate.md](image-tool-gate.md)、CHANGELOG exp.4 | 宿主 `caps.dispatch_prefixes`（默认 `/`）：普通聊天不再尝试能力分发；dispatch 回 DSML 工具调用原文按 miss 回退模型；nonebot2/koishi/yunzai 在 `ARKSTAR_FW_MODE=capability` 时不转发普通聊天（只保留命令），修「宿主 → 框架 → 宿主」递归；exp.4 9004 真机验证，单测 test_caps 115 / test_agent_chat 58 / test_broker 108 |
| TTS 语音回复（CosyVoice2：`send_voice` + `voice_mode` 自动语音） | ✅ | —（`2.2.277-exp.4` 之后实验源码） | 2.2.280（448） | [voice-tts.md](voice-tts.md) | 单测 `test_voice.py` 112/112；12-15 真机 `voice_mode` 自动语音 2 条送达；12-19 合并分段听感修复仅手机侧合成 + 直连 NapCat 探针（当时 QQ 离线）；需 PC 端 CosyVoice2 服务开机 |

## 待评估（还没进实验版）

| 想法 | 状态 | 说明 |
|---|---|---|
| AstrBot takeover 时自动清理 NapCat 6199 配置 | 待评估 | 现在切回 builtin 只关平台、不删 NapCat 客户端配置（无功能影响） |
| 框架重启失败自动回滚模式 | 待评估 | 当前只记日志、不回滚 bot_mode，避免来回抖动 |
