"""通道包入口：自动发现并注册 channels/ 下所有模块。

只要在 channels/ 里新增一个 .py，实现 Channel 子类并用 @registry.register 装饰，
重启后就会自动出现在 /api/channels 里，不用改这个文件。
"""
import importlib
import os
import pkgutil

from .base import Channel, Message, registry      # noqa: F401

_PKG_DIR = os.path.dirname(os.path.abspath(__file__))
_loaded = []

for _m in pkgutil.iter_modules([_PKG_DIR]):
    if _m.name.startswith("_") or _m.name == "base":
        continue
    try:
        importlib.import_module("." + _m.name, __name__)
        _loaded.append(_m.name)
    except Exception as _e:      # 单个适配器坏了不影响其它
        print("[channels] 加载 %s 失败: %s" % (_m.name, _e))


def statuses(channels_cfg=None):
    return registry.statuses(channels_cfg or {})


def available():
    """已实现、可以真正接的通道。"""
    return [s["name"] for s in statuses() if s["implemented"]]


def reserved():
    """只预留了接口的通道。"""
    return [s["name"] for s in statuses() if not s["implemented"]]


def loaded_modules():
    return sorted(_loaded)
