# 能力桥协议（Capability Bridge v0.1）

> 状态：实现中 · 2026-12-05
> 目的：让**任意框架**（Python 或 JS/TS）把自己的能力注册给宿主，也能调用其它框架/宿主的能力。
> 关联：[skill-library-plan.md](skill-library-plan.md) 第 2 节 L2.5。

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
    "at_me": true, "source": "builtin", "prefer": "koishi:echo" }
  → {"ok":true, "handled_by":"koishi:echo", "reply":"🎲 3", "via":"koishi"}
  → {"ok":false, "error":"没有能力命中"}      # 交给调用方继续（如走模型）
```

分发规则（v0）：

1. 若 `prefer` 指定了能力 → 只问它；
2. 否则按宿主配置的框架优先级依次询问（内置 → AstrBot → NoneBot2 → Koishi → Yunzai）；
3. 每个能力有超时（默认 8s）与失败降级：超时/异常记日志并问下一个；
4. 命中（返回非空 reply）即停止；全未命中返回 ok:false，由调用方决定是否走模型。

## 4. 框架桥实现要点（Koishi 为例）

```
Koishi 插件（arkstar-bridge）：
  A. 注册能力：启动时把要暴露的命令列表 POST /api/cap/register
     v0 先支持"通用入口"：capability = koishi:dispatch
     （把文本交给 Koishi 的命令系统处理，取回复）
  B. 接收分发：起一个本地 HTTP（或复用宿主反代）
     POST /cap/dispatch {text,user_id,group_id,is_group,at_me}
     → 构造 Koishi session（模拟群/私聊消息）→ 交给中间件/命令系统
     → 拦截回复（监听 send / before-send）→ 返回 {"reply": "..."}
  C. 超时/异常必须返回结构化错误，不能挂住宿主
```

限制（v0）：

- 只支持文本进出；图片/语音/群管理类能力标记 `needs` 后宿主直接跳过；
- 一个能力只返回一段文本（多段合并为一行）；
- 会话状态留在各框架内，不跨框架共享。

## 5. 验收（P0.5）

```
1. Koishi 启动并注册能力 → GET /api/cap/registry 能看到 koishi:dispatch
2. POST /api/cap/dispatch {"text":"echo 测试","prefer":"koishi:dispatch"}
   → handled_by=koishi:dispatch，reply 非空
3. 内置机器人收到一条未命中自己技能的消息 → 转投 Koishi 能力 → 回复成功
4. Koishi 停止后 registry 里该能力消失，dispatch 返回 ok:false（不报错）
```

## 6. 安全

```
· token 鉴权（与 webui 同一套）
· 只监听 127.0.0.1；跨设备需 Tailscale（另议）
· 能力输入长度限制（默认 2000 字）、超时 8s、每分钟调用次数限制
· 框架桥不可执行宿主命令（只能走能力协议）
```
