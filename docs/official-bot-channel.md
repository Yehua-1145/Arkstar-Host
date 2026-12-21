# 腾讯官方 QQ 机器人通道（C 线）

> 状态：**代码已完成，默认关闭；随 2.2.278（versionCode 446）正式版发布，需用户自行填 AppID/Secret 才启用。真机联调 / 真实 AppID 验证待用户后续配置。**
> 适用：个人版内置机器人（`qq_bot.py`）。NapCat 掉线/被风控时，可临时切到官方通道收发文本消息。

## 1. 它是什么 / 不是什么

- **是**：腾讯官方 QQ 机器人（q.qq.com 开放平台）的 WebSocket 接入，合规、免费、无需挂 QQ 客户端；
  内置机器人通过它接收 `GROUP_AT_MESSAGE_CREATE`（群 @）与 `C2C_MESSAGE_CREATE`（私聊），
  回复走官方 v2 发送接口。
- **不是**：NapCat 的替代品。官方 v2 **没有**历史消息、全量群消息、合并转发、戳一戳等能力，
  且有被动回复窗口与主动消息配额。个人版默认仍用 NapCat。
- **只影响内置机器人**：`official_bot.enabled=true` 时 `qq_bot.py` 不再连 NapCat `ws://127.0.0.1:3001`，
  避免同一句话被回复两遍；**AstrBot / NoneBot2 / Koishi / Yunzai 等框架仍走 NapCat**，
  它们不会因为本开关切换通道。

## 2. 配置结构

`files/aibot/config.json`（或 Termux 的 `~/aibot/config.json`）：

```json
{
  "proto_backend": "napcat",
  "official_bot": {
    "enabled": false,
    "app_id": "",
    "client_secret": "",
    "intents": 33554432,
    "owner_openids": []
  }
}
```

| 字段 | 说明 |
|---|---|
| `enabled` | 总开关，**默认 false**。开启 = 内置机器人改走官方 WS |
| `app_id` | q.qq.com → 机器人 → 开发设置 → AppID（纯数字） |
| `client_secret` | AppSecret（只存在本机 config.json，WebUI 回显打码） |
| `intents` | 默认 `33554432` = `1 << 25`（`GROUP_AND_C2C_EVENT`，群 @ / 单聊事件）。无权限的 intents 会导致 WS 直接断开（如 4013/4014） |
| `owner_openids` | 主人 openid 列表（逗号字符串或数组）。官方单聊**只回复**这些 openid；群消息里这些 openid 会被当成主人身份 |

可选字段（一般不用改）：`api_base`（默认 `https://api.sgroup.qq.com`）、
`token_url`（默认 `https://api.bot.qq.com/app/getAppAccessToken`）。

`proto_backend` 额外接受 `"official"`：等价于启用官方通道。
**但注意**：只有 `app_id` + `client_secret` 都填了才会真正切换；只开开关不填密钥时，
机器人会记一行日志并**回退 NapCat**（避免把机器人弄哑）。

> 改完配置需要**重启内置机器人**（`qq_bot.py`）生效；WebUI 保存后会提示。

## 3. 注册 / 接入手册（用户后续操作）

1. 打开 <https://q.qq.com> 注册主体、创建机器人（个人认证即可，暂不支持公开服务）。
2. 「开发设置」里拿 **AppID / AppSecret**，填进控制台「设置 → 官方 QQ 机器人」或 config.json。
3. 「事件订阅与回调地址」选择 **WebSocket**（不要选 Webhook，那需要公网 HTTPS）。
4. 确认机器人已获得 **群聊 + 单聊** 服务范围；把机器人拉进目标群（群主/管理员才能加）。
5. **IP 白名单**：家用/手机网络出口 IP 会漂移，建议不启用白名单；启用的话需固定出口 IP。
6. 控制台打开「启用官方通道」→ 保存 → 重启内置机器人 → 设置页状态显示「已连接（机器人昵称）」。
7. 在群里 @ 机器人 或私聊（私聊需要在 `owner_openids` 里填自己的 openid）跑通一次。

### owner_openid 从哪来

官方事件里的 openid 是**机器人维度**的 ID，不是 QQ 号。首次联通后可以看 `qq_bot.log`
里的 `[official] event ... from xxxx` 日志，把私聊发消息的人对应 openid 填进 `owner_openids`；
或在群里先用「群 @」测通，再补私聊。WebUI 只做配置保存，不自动发现 openid。
**未填 owner_openids 时：群 @ 可用，单聊会被丢弃并记日志。**

## 4. 行为与限制（当前实现）

- **Token**：`POST /app/getAppAccessToken` 拿 `access_token`（7200s），提前 60s 刷新；
  请求头 `Authorization: QQBot <token>`。业务错误（100007/100016）在 body 里，代码会记日志。
- **WS**：`GET /gateway` 取 wss → `op10 Hello` 拿心跳间隔 → `op2 Identify`
  （`token="QQBot <token>"`, `intents`, `shard:[0,1]`）→ `READY` → `op1` 心跳 / `op11` ACK。
  断线按 3/5/10/20/30/60 秒指数退避重连；op7/op9 会主动重连。
  **未实现 op6 Resume**：断线期间的事件会丢（官方允许，后续可加）。
- **事件**：`GROUP_AT_MESSAGE_CREATE`（群 @）与 `C2C_MESSAGE_CREATE`（单聊）；
  其它事件（加群/好友等）只记日志。
- **发送**：纯文本 `msg_type=0`；群 `POST /v2/groups/{group_openid}/messages`，
  单聊 `POST /v2/users/{openid}/messages`。被动回复带 `msg_id` + 递增 `msg_seq`。
  发送前会去掉 CQ 码（`[CQ:at,...]` / `[CQ:image,...]`），单条上限 1500 字。
- **图片/富媒体**：本轮**不做**。模型要发图时官方通道只回文字（并记日志），不会崩。
- **配额（硬编码，超限只记日志不崩溃）**：
  - 被动回复：群 `msg_id` 最多 5 次 / 60 分钟；单聊最多 4 次；
  - 主动消息（定时任务等无 `msg_id` 的）：20 条/分钟、1000 条/群/天。
- **主动推送**：定时任务、晚安自检等主动消息在官方模式下**不会自动发**（`_WS` 未连接，
  日志会提示 `task skipped: ws 未连接`）。这是官方配额 + 被动窗口的限制，属已知限制。
- **群白名单**：官方事件没有 QQ 群号，代码用 `group_openid` 哈希成稳定数字 gid，
  收到 @ 时**动态加入** `ALLOWED_GROUPS`（能收到 @ 说明机器人已被群主加进群）。
  想收紧请用官方平台的「服务范围 / 群管理」，不要依赖本地群号白名单。
- **昵称**：官方事件不带昵称，`sender_name` 用「官方用户」占位；能力桥/技能里看到的
  user_id 是 openid 的稳定哈希（主人 openid 会映射成 `owner_uid`）。

## 5. 与 NapCat 的关系

```
                  ┌── official_bot.enabled=false（默认）──> NapCat ws:3001（现有链路，功能全）
内置机器人 qq_bot ─┤
                  └── official_bot.enabled=true（且密钥完整）──> 官方 WS（备用，仅文本）

其它框架（AstrBot/NoneBot2/Koishi/Yunzai）──始终──> NapCat ws:3001
```

- 两通道**互斥**（同一进程只跑一条），不会双回复。
- 官方模式不启动 NapCat 健康检查/自愈/晚安自检，避免对 NapCat 掉线误告警。
- 关掉 `enabled` 重启即回到原 NapCat 行为；代码里官方部分全部在开关分支内，
  默认关闭时是死代码，不改变现有逻辑。

## 6. WebUI / API

控制台：**设置 → 官方 QQ 机器人（备用通道）** 卡片：开关、AppID、ClientSecret（打码回显）、
主人 openid、保存、状态（已连接/未连接/已关闭）、说明。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/official/config` | 读配置；`client_secret` 只回 `******` + `secret_set` |
| POST | `/api/official/config` | 保存 `{enabled, app_id, client_secret, owner_openids, intents}`；`client_secret` 为空或 `******` = 保持原值 |
| GET | `/api/official/status` | `enabled/configured/active/connected/bot_name/last_error/msgs_in/sent/send_fail/age`；状态来自 qq_bot 落盘的 `files/aibot/official_status.json`（180s 内视为在线） |

本机 WebView（127.0.0.1）免 token，与其它 API 一致；远程访问需 `?token=`。

## 7. 代码级自测（已完成）

```bash
python3 tools/test_official_channel.py
```

覆盖：配置归一化/掩码、Token 缓存与提前 60s 刷新、token 失败报错、
`GROUP_AT_MESSAGE_CREATE` / `C2C_MESSAGE_CREATE` 解析、Hello→Identify→READY→事件分发、
群/单聊发送 path+body（CQ 清理、msg_id/msg_seq）、被动窗口 5/4 次、20 条/分钟、
接口业务错误返回失败、OneBotShim 动作翻译与回执。**15/15 通过，不需要 AppID、不连腾讯。**

## 8. 真机 / 真实 AppID 待验证清单（用户后续做）

- [ ] 用真实 AppID/Secret 能拿到 token（失败看 `qq_bot.log` 里 `[official] token ...`）
- [ ] WS 能连上并收到 `READY`，WebUI 状态变「已连接」
- [ ] 群里 @ 机器人能收到并回复（1 条文本）
- [ ] 私聊（owner openid 已填）能收到并回复
- [ ] 多发几条验证被动回复窗口（第 6 条被拦、日志有 `passive reply window exhausted`）
- [ ] 断开网络/切飞行模式再恢复，确认指数退避重连
- [ ] 关掉 `enabled` 重启，确认 NapCat 恢复正常（互斥切换可回滚）

联调时建议保持 `proto_backend=napcat` 不变，只开 `official_bot.enabled`，
方便随时关掉回退。

## 9. 已知风险

- 官方接口/域名迭代较快（`api.sgroup.qq.com` → `api.bot.qq.com`），代码里做了可配置；
  真机若 404/字段变化，优先看 `[official]` 日志与官方文档。
- 没有 op6 Resume：断线期间消息丢失；对「离线补消息」有要求时需要后续实现。
- 官方主动消息配额 + 群主需开「主动在群聊内发言」，所以定时主动推送在官方模式下不可用。
- 个人认证机器人不能公开服务、进群上限 2000；群 @ 是默认触发方式。
- 内容风控：命中 40034006 / 40054010 时发送失败只记日志，回复不会发出。
