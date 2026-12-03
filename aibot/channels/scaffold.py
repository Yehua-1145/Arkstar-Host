"""通道插件骨架生成器：让手机上的 AI 自己写出新的通道适配器。

用法（AI 通过 channels_scaffold 工具调用，或人工）：
    from channels.scaffold import scaffold_text, write_scaffold
    print(scaffold_text("telegram"))
    write_scaffold("telegram")          # 写 channels/telegram.py
"""
import io
import os

HERE = os.path.dirname(os.path.abspath(__file__))

_TEMPLATE = '''"""%(name)s 通道适配器（AI 生成，按需补全）。

契约（来自 channels/base.py）：
  · start(handler)：开始收消息，收到后调用 handler(Message(...))
  · send(msg, reply_text)：把回复发回会话
  · Message(channel, chat_id, chat_type, sender_id, sender_name, text, raw)
    chat_type: "private" | "group"

接完以后：
  · 重启 webui / qq_bot，让注册生效
  · GET /api/channels 会看到 name="%(name)s" 且 implemented=true

注意：只调用平台官方接口；私有协议实现的风险由使用者自行承担。
"""
from %(rel)sbase import Channel, Message, registry


@registry.register
class %(cls)s(Channel):
    name = "%(name)s"
    implemented = True
    needs_callback_url = %(callback)s
    docs = "%(docs)s"

    def __init__(self, cfg=None):
        super().__init__(cfg)
        self.token = (self.cfg.get("token") or "").strip()
        self._handler = None

    def start(self, handler):
        """开始收消息；收到后 handler(Message(...))。"""
        self._handler = handler
        if not self.enabled:
            return
        if not self.token:
            raise RuntimeError("%(name)s: 缺少 token，请在 config.json 里配置")
        # TODO: 实现收消息（长轮询 / webhook / websocket）
        # 收到一条消息时：
        #   self._handler(Message(
        #       channel=self.name, chat_id=cid, chat_type="private",
        #       sender_id=uid, sender_name=uname, text=text, raw=obj))
        raise NotImplementedError("%(name)s: start() 还没实现")

    def send(self, msg, reply_text):
        """把回复发回会话。msg 是收到的 Message（含 chat_id）。"""
        if not self.enabled:
            return
        # TODO: 调平台 API 发送
        raise NotImplementedError("%(name)s: send() 还没实现")

    def validate(self):
        if not self.token:
            return (False, "缺少 token")
        return (True, "")
'''

CONTRACT = """通道契约（channels/base.py）
--------------------------------
class Channel:
    name = "xxx"                          # 通道标识
    implemented = True                    # 写完实现后置 True
    needs_callback_url = False
    def start(self, handler): ...         # 收消息 → handler(Message(...))
    def send(self, msg, reply_text): ...  # 发回复
    def validate(self) -> (ok, msg)

Message 字段：
    channel, chat_id, chat_type("private"|"group"),
    sender_id, sender_name, text, ts, raw

新增一个通道 = 在 channels/ 下建 <name>.py：
    · 用 @registry.register 装饰
    · 继承 Channel，实现 start / send
    · 不改任何主逻辑（AI/工具/图库/权限都不用动）
    · 重启 webui 后 GET /api/channels 会看到它

入口：channels/__init__.py 会自动发现目录下的模块，无需手工注册。

推荐流程（AI 生成插件时）：
  scaffold(staging=True) → sandbox 静态检查 + 试跑 → promote 安装
"""


def _class_name(name):
    parts = [p for p in name.replace("-", "_").split("_") if p]
    return "".join(p.capitalize() for p in parts) + "Channel"


def scaffold_text(name, callback=False, docs="", rel_prefix="."):
    return _TEMPLATE % {
        "name": name,
        "cls": _class_name(name),
        "callback": "True" if callback else "False",
        "docs": docs or ("%s 通道" % name),
        "rel": rel_prefix,
    }


def write_scaffold(name, callback=False, docs="", force=False, staging=False):
    """把骨架写到 channels/<name>.py（或 _staging/<name>.py），返回 (ok, 说明)。"""
    name = "".join(ch for ch in str(name) if ch.isalnum() or ch == "_")
    if not name:
        return (False, "通道名不合法")
    if staging:
        base = os.path.join(HERE, "_staging")
        try:
            os.makedirs(base, exist_ok=True)
        except Exception:
            pass
        path = os.path.join(base, name + ".py")
    else:
        path = os.path.join(HERE, name + ".py")
    if os.path.exists(path) and not force:
        return (False, "已存在: %s（要覆盖传 force=true）" % path)
    rel = ".." if staging else "."
    io.open(path, "w", encoding="utf-8", newline="\n").write(
        scaffold_text(name, callback, docs, rel_prefix=rel))
    return (True, path)
