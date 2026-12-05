# 能力桥协议（Capability Bridge v1.0）

> 状态：实现中 · 2026-12-05
> 目的：让**任意框架**（Python 或 JS/TS）把自己的能力注册给宿主，也能调用其它框架/宿主的能力。
> 关联：[skill-library-plan.md](skill-library-plan.md) 第 2 节 L2.5。
> v1：新增「扩展上下文」字段（sender / group / quote / attachments / bot），
> 全部可选、向后兼容 v0；同时明确能力边界。

## 1. 角色

```
宿主能力路由（Arkstar Host 内置，本机 127.0.0.1:8080，token 鉴权）
   ├─ 能力注册表：谁注册了什么能力
   ├─ 分发：按优先级把一条消息交给某个能力处理
   └─ 日志/限流/超时：统一在这里做

框架能力桥（每个框架一个插件，约 100~300 行）
   · Python 框架（AstrBot/NoneBot2）：宿主进程内或 HTTP
   · Node 框架（Koishi/Yunzai）：插件形式，通过 HTTP 调宿主
```

## 2. 能力模型（v0 只做文本能力）

```
capability = {
  "id":        "koishi:echo",          # 唯一 id：<framework>:<name>
  "framework": "koishi",               # 来源框架
  "name":      "echo",                  # 框架内名字
  "title":     "回声",                  # 展示名
  "kind":      "command|keyword|tool",  # 触发类型
  "accepts":   ["text"],               # 输入类型（v0 只有 text）
  "returns":   ["text"],               # 输出类型（v0 只有 text）
  "needs":     ["@","image"],          # 依赖消息特性（宿主据此判断能否转投）
  "enabled":   true
}
```

## 3. API（宿主提供）

```
GET  /api/cap/registry                       → {"ok":true,"caps":[capability...]}
POST /api/cap/register   {framework,caps:[...]}  → {"ok":true}    # 框架启动时上报
POST /api/cap/unregister {framework}         → {"ok":true}        # 框架停止/重启时清空

POST /api/cap/dispatch
  { "text": "骰子", "user_id": 123, "group_id": 0, "is_group": false,
    "at_me": true, "source": "builtin", "prefer": "koishi:echo",
    # v1 可选扩展上下文（第 4 节，可整段省略）
    "sender": {...}, "group": {...}, "quote": {...},
    "attachments": [...], "bot": {...} }
  → {"ok":true, "handled_by":"koishi:echo", "reply":"🎲 3", "via":"koishi"}
  → {"ok":false, "error":"没有能力命中"}      # 交给调用方继续（如走模型）
```

分发规则（v1）：

1. 若 `prefer` 指定了能力 → 只问它；
2. 否则按宿主配置的框架优先级依次询问（内置 → AstrBot → NoneBot2 → Koishi → Yunzai）；
3. 每个能力有超时（默认 8s）与失败降级：超时/异常记日志并问下一个；
4. 命中（返回非空 reply）即停止；全未命中返回 ok:false，由调用方决定是否走模型；
5. v1 扩展上下文不参与路由决策，只原样透传给被询问的桥（v0 字段与规则不变）。

## 4. 协议 v1：扩展上下文

为了把"谁发的、在哪个群、引用了什么、带了什么附件"交给框架，v1 在
`POST /api/cap/dispatch` 的 body（以及宿主转发给框架桥的 body）里增加 5 个
**全部可选**的字段。宿主不做"必须有"校验：带就透传，不带就是空对象/空数组。

| 字段 | 类型 | 子字段 | 说明 | 缺省 |
|---|---|---|---|---|
| `sender` | object | `name`(string) / `role`(string) | 发送者；role 只取 `owner` / `admin` / `member` | `{}` |
| `group` | object | `name`(string) / `member_count`(int) | 群信息；私聊可省略 | `{}` |
| `quote` | object | `text`(string) / `user_id`(int) | 被引用的消息（只给文本与发送者） | `{}` |
| `attachments` | array | `kind`(`image`/`audio`/`file`) / `media_id` / `url` | 附件列表，最多透传 8 个 | `[]` |
| `bot` | object | `self_id`(int) / `nickname`(string) | 机器人自身身份，方便桥构造 self | `{}` |

示例请求：

```json
{
  "text": "帮我看看这张图",
  "user_id": 10001,
  "group_id": 555,
  "is_group": true,
  "at_me": true,
  "sender": {"name": "张三", "role": "member"},
  "group": {"name": "测试群", "member_count": 42},
  "quote": {"text": "被引用的内容", "user_id": 10002},
  "attachments": [
    {"kind": "image", "media_id": "m_abc123", "url": "http://127.0.0.1:8080/files/Shared/a.png"}
  ],
  "bot": {"self_id": 999, "nickname": "机器人"}
}
```

宿主转发给框架桥时，body 至少包含 v0 的
`text/user_id/group_id/is_group/at_me`，外加 v1 的 5 个字段（缺省 `{}` / `[]`）：

```json
{
  "text": "帮我看看这张图",
  "user_id": 10001, "group_id": 555, "is_group": true, "at_me": true,
  "capability": "koishi:dispatch", "framework": "koishi",
  "sender": {"name": "张三", "role": "member"},
  "group": {"name": "测试群", "member_count": 42},
  "quote": {"text": "被引用的内容", "user_id": 10002},
  "attachments": [{"kind": "image", "media_id": "m_abc123", "url": "..."}],
  "bot": {"self_id": 999, "nickname": "机器人"}
}
```

兼容说明：

- **v0 桥忽略未知字段即可**：多出来的 5 个键不影响 v0 解析，行为与现在完全一致；
- 字段都可选，缺失时宿主传 `{}` / `[]`，桥按"没有该信息"处理，不得报错；
- 宿主会做轻量规整：**非法类型整字段忽略**（例如 `sender` 不是对象、`attachments`
  不是数组）、非法子字段丢弃（未知 role、未知附件 kind）、超长文本截断，
  不会因此返回 500；规整后**原样透传**，宿主不改写内容语义；
- 日志只记这些字段"有没有 / 附件几个"（如 `ctx=quote,att=1`），**不记内容全文**。

## 5. 框架桥实现要点（Koishi 为例）

```
Koishi 插件（arkstar-bridge）：
  A. 注册能力：启动时把要暴露的命令列表 POST /api/cap/register
     v0 先支持"通用入口"：capability = koishi:dispatch
     （把文本交给 Koishi 的命令系统处理，取回复）
  B. 接收分发：起一个本地 HTTP（或复用宿主反代）
     POST /cap/dispatch {text,user_id,group_id,is_group,at_me}
     + v1 可选 {sender,group,quote,attachments,bot}
     → 构造 Koishi session（模拟群/私聊消息）→ 交给中间件/命令系统
     → 拦截回复（监听 send / before-send）→ 返回 {"reply": "..."}
  C. 超时/异常必须返回结构化错误，不能挂住宿主
```

限制（v0/v1）：

- 只支持文本进出；图片/语音/群管理类能力标记 `needs` 后宿主直接跳过；
- 一个能力只返回一段文本（多段合并为一行）；
- 会话状态留在各框架内，不跨框架共享；
- v1 桥可读取扩展上下文字段把 sender/group/quote/附件 还原进模拟消息，
  但不改变"请求-同步回复"的调用模型（见第 6 节）。

## 6. 能力边界

一句话：**能力桥复用的是"框架里同步回复的消息类插件"**，不是整个框架。

- **支持**：同步消息事件类插件（关键词 / 命令 / 聊天增强）。
  收到文本 → 当场算出回复 → 返回 `{"reply": "..."}`，这类可以安全复用。
- **部分支持**：需要 sender 角色 / 群信息 / 引用 / 图片附件的插件。
  v1 提供 `sender`、`group`、`quote`、`attachments` 字段，桥能还原大部分上下文；
  但到底能还原多少取决于框架桥实现（例如附件只是 media_id/url 描述，不代表
  桥一定能下载或转成平台消息对象）。
- **不支持**：
  - 非消息事件：进群 / 退群 / 戳一戳 / 撤回 等（能力桥只分发消息文本）；
  - 异步延迟回复（先返回、稍后再发消息的插件，宿主拿不到延迟回复）；
  - 需要真实平台权限的操作：踢人 / 禁言 / 改群名片 等（宿主不给桥平台权限）。
- **复用的前提**：框架在运行（能力桥在线、endpoint 已配置），且插件是同步回复。
  框架停止、桥超时或插件异步化时，只有"没有命中/降级"，不会有真实的消息效果。

## 7. 验收（P0.5）

```
1. Koishi 启动并注册能力 → GET /api/cap/registry 能看到 koishi:dispatch
2. POST /api/cap/dispatch {"text":"echo 测试","prefer":"koishi:dispatch"}
   → handled_by=koishi:dispatch，reply 非空
3. 内置机器人收到一条未命中自己技能的消息 → 转投 Koishi 能力 → 回复成功
4. Koishi 停止后 registry 里该能力消失，dispatch 返回 ok:false（不报错）
5. 带 sender/group/quote/attachments/bot 的 dispatch → 桥收到的 body 含这些字段；
   不带的 dispatch → 桥收到 {} / []，v0 桥行为不变
```

## 8. 安全

```
· token 鉴权（与 webui 同一套）
· 只监听 127.0.0.1；跨设备需 Tailscale（另议）
· 能力输入长度限制（默认 2000 字）、超时 8s、每分钟调用次数限制
· 框架桥不可执行宿主命令（只能走能力协议）
· 扩展上下文只透传描述性字段（昵称/群名/引用文本/附件 id+url），
  日志不记内容全文
```

## 9. 性能与资源（实测/估算）

| 组件 | 内存 | CPU | 说明 |
|---|---|---|---|
| 内置机器人 qq_bot | ~33 MB | 空闲≈0 | 实测 RSS |
| 控制台 webui | ~38 MB | 空闲≈0 | 实测 RSS |
| 技能运行时 skills.py | 进程内，忽略 | 每条消息 1 次匹配 <1 ms | 命中后不调模型，反而省 token |
| 能力路由 capability.py | 进程内，忽略 | 本地 HTTP 转发 10~30 ms | 8s 超时兜底 |
| Koishi 能力桥插件 | +5~15 MB | 每条消息一次 HTTP 回调 | Node 进程本就在跑 |
| Koishi 本体 | 150~200 MB（堆上限 192 MB） | 空闲≈0，启动 3.6 s | 真正的大头 |
| QQ 协议端（NapCat+QQ+Xvfb） | ~1.2~1.5 GB | ~1.4 核（proot 开销） | 全系统最大开销 |

结论：

`
· 只用内置机器人 + 技能：2 GB 内存 / Android 7+ / 约 1.5 GB 存储即可
· 加能力共享（无框架）：+20~40 MB，CPU 可忽略
· 再加一个框架：+300~500 MB 内存；空闲 CPU 不涨，处理消息时短暂上升
· 能力分发比进程内调用多 10~30 ms，相对模型 API 延迟可忽略
· 对算力要求是持平甚至更省（技能/能力命中后不调模型）
`
