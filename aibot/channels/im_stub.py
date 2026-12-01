"""各平台通道的占位实现（只声明能力，不含网络逻辑）。

原则：**只提供接口，实现由使用者自行决定**。
每个类只声明：通道名、是否需要公网回调、注意事项。
真正要接某个平台时，新建同名模块（如 channels/telegram.py）实现 start/send 即可，
__init__.py 会自动发现并注册。
"""
from .base import Channel, registry


class _Stub(Channel):
    implemented = False

    def start(self, handler):
        raise NotImplementedError(
            "%s 通道尚未实现。接口已预留，见 docs/communication-channels.md" % self.name)

    def send(self, msg, reply_text):
        raise NotImplementedError("%s 通道尚未实现（只预留接口）" % self.name)


# ---------------- 已有/常用 ----------------

@registry.register
class QQOneBotChannel(_Stub):
    """QQ（OneBot / NapCat）—— 项目当前实际使用的通道。"""
    name = "qq_onebot"
    implemented = True
    docs = "OneBot v11 over WebSocket（NapCat）。当前版本走这条；属于非官方协议，存在风控风险。"

    def validate(self):
        return (True, "走协议端（NapCat），见 docs/v3-design.md")


@registry.register
class TelegramChannel(_Stub):
    name = "telegram"
    docs = "官方 Bot API（long polling 或 webhook）。接入最简单，适合先跑通适配器骨架。"


@registry.register
class WeComChannel(_Stub):
    name = "wecom"
    needs_callback_url = True
    docs = "企业微信应用消息 + 回调 URL。需要企业主体（个人可注册小微企业）。手机体验最接近微信。"


@registry.register
class WeChatMPChannel(_Stub):
    name = "wechat_mp"
    needs_callback_url = True
    docs = "微信公众号（服务号）。被动回复有 5 秒限制，通常先回 200 再走客服消息异步推送。"


@registry.register
class FeishuChannel(_Stub):
    name = "feishu"
    needs_callback_url = True
    docs = "飞书自建应用：事件订阅 im.message.receive_v1，回复用 im/v1/messages。"


@registry.register
class DingTalkChannel(_Stub):
    name = "dingtalk"
    needs_callback_url = True
    docs = "钉钉：群机器人 webhook 只能发；要收消息需企业内部应用 + 回调。"


@registry.register
class DiscordChannel(_Stub):
    name = "discord"
    docs = "Discord Bot Gateway（websocket）。需要 Bot Token。"


@registry.register
class SlackChannel(_Stub):
    name = "slack"
    needs_callback_url = True
    docs = "Slack App：Events API 收，chat.postMessage 发。"


# ---------------- 其他主流工具 ----------------

@registry.register
class WhatsAppChannel(_Stub):
    name = "whatsapp"
    needs_callback_url = True
    docs = "WhatsApp Business Cloud API（官方）。需要 Meta 商业账号 + 模板消息审批。"


@registry.register
class LineChannel(_Stub):
    name = "line"
    needs_callback_url = True
    docs = "LINE Messaging API：webhook 收，reply/push 发。"


@registry.register
class MatrixChannel(_Stub):
    name = "matrix"
    docs = "Matrix 客户端 API：/sync 收，/rooms/{id}/send 发。自带端到端加密，需要额外处理。"


@registry.register
class IrcChannel(_Stub):
    name = "irc"
    docs = "IRC 裸协议（socket）。最简单也最古老，适合做调试通道。"


@registry.register
class EmailChannel(_Stub):
    name = "email"
    docs = ("邮件通道：IMAP 收 / SMTP 发。项目里已有 SMTP 配置（见 alerts.py），"
            "实现收发时可以直接复用。")


@registry.register
class SmsChannel(_Stub):
    name = "sms"
    docs = ("短信通道（安卓本机）：收发走系统短信 API，需要 App 侧权限配合。"
            "手机常驻，适合作为无网络时的兜底。")


# ---------------- 微信个人号（仅占位） ----------------

@registry.register
class WeChatPersonalChannel(_Stub):
    name = "wechat_personal"
    docs = ("微信个人号。平台没有开放官方接口；第三方协议实现（itchat / padlocal / Hook 等）"
            "属于使用者自行选择，本仓库只保留接口占位，不附带实现，也不对其后果负责。")
