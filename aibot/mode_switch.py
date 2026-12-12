#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""机器人接管模式切换的纯逻辑（无 Android / 无文件副作用，方便单测）。

链路：控制台 console.html → 宿主 /api/settings（webui.py）→ 写
``files/aibot/bot_mode.txt`` + ``files/aibot/mode_switch_req.json``；
Java 侧 ``ModeSwitchManager`` 轮询到请求后，按新模式的启动参数停/起运行中的框架。

本模块只放「判断」和「请求体」这类纯函数：
  · normalize()  旧值 astrbot 兼容映射为 framework；
  · changed()    归一化后比较，重复写相同值不算切换；
  · switch_label()/request_payload()  写请求文件 / 日志用的统一格式；
  · running_ids()  从各框架 .state.json 内容里挑出 running 的 id（仅用于日志）。
"""

VALID_MODES = ("builtin", "framework")
_LEGACY_FRAMEWORK = ("astrbot", "framework")


def normalize(mode):
    """把任意输入归一化为 builtin | framework（默认 builtin）。"""
    s = str(mode or "").strip().lower()
    return "framework" if s in _LEGACY_FRAMEWORK else "builtin"


def changed(old, new):
    """模式值是否真正发生变化（内置 ↔ 框架；同值重设返回 False）。"""
    return normalize(old) != normalize(new)


def switch_label(old, new):
    """日志用标签：new<-old，例如 builtin<-framework。"""
    return "%s<-%s" % (normalize(new), normalize(old))


def request_payload(old, new, now_ms=0):
    """写给 Java 的请求体；now_ms<=0 时不带时间戳（Java 侧会用自己的时钟）。"""
    out = {"from": normalize(old), "to": normalize(new)}
    try:
        ts = int(now_ms or 0)
    except Exception:
        ts = 0
    if ts > 0:
        out["ts"] = ts
    return out


def parse_request(raw):
    """解析请求体；非法返回 None。用于 Java 侧逻辑的 Python 镜像自测。"""
    if not isinstance(raw, dict):
        return None
    if "to" not in raw:
        return None
    return request_payload(raw.get("from", ""), raw.get("to", ""),
                           raw.get("ts", 0) or 0)


def running_ids(states):
    """从 {id: state_dict} 里挑出 status == running 的 id（排序）。"""
    out = []
    if not isinstance(states, dict):
        return out
    for fid in sorted(states.keys()):
        st = states.get(fid)
        if not isinstance(st, dict):
            continue
        if str(st.get("status") or "").strip().lower() == "running":
            out.append(str(fid))
    return out


def request_needed(old, new):
    """是否需要触发框架重启：模式真正变化才需要。"""
    return changed(old, new)
