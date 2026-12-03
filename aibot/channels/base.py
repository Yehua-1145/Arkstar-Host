"""通信通道适配器骨架（只预留接口，不实现具体平台）。

设计目标
--------
把"收消息 / 发消息"抽象成统一的 Channel 接口，任何平台接进来只要实现
两个方法即可，机器人主逻辑（AI、工具、权限、图库）完全不用改。

    class Channel:
        name          # 通道标识，如 "telegram"
        implemented   # 是否已实现（False = 只占位）
        def start(handler)  # 开始收消息；收到后调用 handler(msg)
        def send(msg, reply)  # 把回复发回去

统一消息结构
-----------
    Message {
        channel: str      # 哪个通道
        chat_id: str      # 会话 id（私聊=用户id，群=群id）
        chat_type: str    # "private" | "group"
        sender_id: int    # 发送者账号（能转 int 就用 int）
        sender_name: str
        text: str
        raw: object       # 平台原始消息，适配器自己用
    }

合规约定
--------
· 只接入"平台官方开放的接口"
· 微信个人号（网页版协议、Hook、padlocal 之类）明确**不提供**：
  违反平台协议、封号风险高、且可能牵连使用者账号
"""
import time


class Message(dict):
    """统一消息体（dict 子类，方便直接 json 化）。"""

    def __init__(self, channel, chat_id, chat_type, sender_id, sender_name,
                 text, raw=None):
        super().__init__(channel=channel, chat_id=str(chat_id),
                         chat_type=chat_type, sender_id=sender_id,
                         sender_name=sender_name, text=text, ts=int(time.time()))
        self.raw = raw

    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k)


class Channel:
    """所有通道的基类。子类实现 start/send 即可。"""

    name = "base"
    implemented = False          # 只占位时为 False
    needs_callback_url = False   # 是否需要公网回调地址
    docs = ""

    def __init__(self, cfg=None):
        self.cfg = cfg or {}
        self.enabled = bool(self.cfg.get("enabled"))

    # ---- 需要子类实现 ----
    def start(self, handler):
        """开始收消息。handler(Message) 会被调用。"""
        raise NotImplementedError("%s 通道尚未实现" % self.name)

    def send(self, msg, reply_text):
        """把回复发回对应会话。"""
        raise NotImplementedError("%s 通道尚未实现" % self.name)

    # ---- 通用 ----
    def status(self):
        return {
            "name": self.name,
            "enabled": self.enabled,
            "implemented": self.implemented,
            "needs_callback_url": self.needs_callback_url,
            "docs": self.docs,
        }

    def validate(self):
        """配置是否齐全（子类可覆盖）。返回 (ok, 提示)。"""
        if not self.implemented:
            return (False, "该通道尚未实现，仅预留接口")
        return (True, "")


class Registry:
    """通道注册表：按名字找到适配器。"""

    def __init__(self):
        self._ch = {}

    def register(self, cls):
        self._ch[cls.name] = cls
        return cls

    def get(self, name, cfg=None):
        cls = self._ch.get(name)
        return cls(cfg) if cls else None

    def names(self):
        return sorted(self._ch.keys())

    def statuses(self, channels_cfg=None):
        channels_cfg = channels_cfg or {}
        out = []
        for n in self.names():
            ch = self.get(n, channels_cfg.get(n) or {})
            if ch:
                out.append(ch.status())
        return out


registry = Registry()
