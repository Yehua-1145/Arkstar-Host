# 通信通道：接口与现状

> 定位：**本项目只提供接口，接不接、接哪个由使用者决定。**
> 我们不附带任何平台的私有协议实现，也不对使用者选择的第三方实现负责。

---

## 一、通道清单（15 个占位，1 个在用）

| 通道 | 标识 | 需公网回调 | 说明 |
|---|---|---|---|
| QQ（OneBot/NapCat） | `qq_onebot` | 否 | **当前在用**，非官方协议，有风控风险 |
| Telegram | `telegram` | 否 | 官方 Bot API，接入最简单 |
| 企业微信 | `wecom` | 是 | 官方应用消息，手机体验最接近微信 |
| 微信公众号 | `wechat_mp` | 是 | 服务号，5 秒回复限制 |
| 飞书 | `feishu` | 是 | 事件订阅 + 消息 API |
| 钉钉 | `dingtalk` | 是 | 群 webhook 只能发，收消息需企业应用 |
| Discord | `discord` | 否 | Bot Gateway |
| Slack | `slack` | 是 | Events API + chat.postMessage |
| WhatsApp | `whatsapp` | 是 | Business Cloud API |
| LINE | `line` | 是 | Messaging API |
| Matrix | `matrix` | 否 | 客户端 API，自带 E2EE |
| IRC | `irc` | 否 | 裸 socket，适合调试 |
| 邮件 | `email` | 否 | IMAP 收 / SMTP 发，已有 SMTP 配置可复用 |
| 短信 | `sms` | 否 | 安卓本机短信，适合兜底 |
| 微信个人号 | `wechat_personal` | 否 | **仅占位**：无官方接口，实现由使用者自选 |

---

## 二、代码结构

```
aibot/channels/
├── base.py        Channel / Message / Registry
├── im_stub.py     以上 15 个通道的占位类
└── __init__.py    自动发现：channels/ 下新增 .py 会被自动注册
```

统一接口：

```python
class Channel:
    name = "telegram"
    implemented = False
    needs_callback_url = False

    def start(self, handler): ...      # 收消息 → handler(Message)
    def send(self, msg, reply_text): ...  # 发回复
    def status(self): ...
    def validate(self): ...
```

统一消息：

```python
Message(channel, chat_id, chat_type, sender_id, sender_name, text, raw)
#  chat_type: "private" | "group"
```

新增一个平台（例如 `channels/telegram.py`）：

```python
from .base import Channel, registry, Message

@registry.register
class TelegramChannel(Channel):
    name = "telegram"
    implemented = True

    def start(self, handler):
        ...  # 收到消息后 handler(Message("telegram", chat_id, "private", uid, name, text))

    def send(self, msg, reply_text):
        ...  # 调 Bot API 发回去
```

**不用改任何主逻辑**（AI、工具、图库、权限都不动），重启后 `/api/channels` 自动出现。

---

## 三、接口

```
GET /api/channels
{
  "ok": true,
  "channels": [
    {"name": "telegram", "enabled": false, "implemented": false,
     "needs_callback_url": false, "docs": "官方 Bot API（long polling 或 webhook）…"}
  ],
  "available": ["qq_onebot"],
  "reserved": ["telegram", "wecom", ...]
}
```

---

## 四、关于微信个人号（说清但不设限）

```
· 微信没有开放个人号接口
· 常见第三方方案（itchat / padlocal / Hook / 模拟协议）都由使用者自行选择
· 本仓库只保留 wechat_personal 这个占位名，不附带实现
· 使用第三方协议的风险（封号、协议违规、账号牵连）由使用者自行承担
```

如果要在微信里用，官方路径是企业微信（`wecom`）：

```
个人可注册小微企业主体 → 建自用应用 → 手机装企业微信
体验上和个人微信几乎一样，且合规稳定
```

---

## 五、"自然语言许愿"现在就能用

不必等外部 IM 接通：

```
控制台 App → 对话页 → 直接说人话
  "帮我查下明天天气"
  "9 点提醒我开会"
  "把这张图发到群里"
```

走的是同一个 agent（工具、权限、图库都可用）。

外部 IM 的价值是**触达**（不用打开这个 App），能力本身已经有了。

---

## 六、建议的接入顺序（供参考）

```
1. Telegram   —— 技术最简单，先跑通适配器骨架
2. 企业微信   —— 合规 + 手机体验最好
3. 飞书/钉钉  —— 团队有人在用再上
4. 邮件/短信  —— 兜底通道（已有 SMTP 配置）
5. 其它       —— 按需
```
