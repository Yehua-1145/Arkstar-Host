#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""无障碍兜底通道（Plan B）：协议端不可用时，靠无障碍「主动发」QQ 消息。

能力边界：
  · 只能发，不能收 —— 收消息依赖通知（qq_system.pump）或协议端，这里不提供；
  · 需要：无障碍服务已启用（127.0.0.1:8081 在听）+ 已安装手机 QQ
    + 唤醒/点亮屏幕（发之前 qq_system 会 wake()）+ root/su（用 mqq:// 唤起会话）；
  · 失败最常见原因：无障碍被系统/省电策略杀掉、屏幕锁着、
    昵称/会话在消息列表里翻不到（多开/折叠）、QQ 被冻结或需要重新登录。

设计要点：任何 import 都延迟 + try/except，坏掉也只影响本模块，
不会把 webui / qq_bot 带崩。
"""
import json
import os
import threading
import time
import urllib.request

_AIBOT_DIR = (os.environ.get("BOTAGENT_AIBOT_DIR")
              or os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(_AIBOT_DIR, "config.json")

A11Y = "http://127.0.0.1:8081"
QQ_PKG = "com.tencent.mobileqq"
MAX_TEXT = 500

# 发送串行化：无障碍同一时刻只能操作一个界面，并发发会互相点错
_LOCK = threading.Lock()
_STATE = {"last_send": 0, "last_error": ""}

_AVAIL_TTL = 10.0
_AVAIL = {"ts": 0.0, "ok": False, "reason": "尚未检测"}
_INST = {"ts": 0.0, "val": None}
_INST_TTL = 60.0

_QQ_DIRS = (
    "/data/data/com.tencent.mobileqq",
    "/sdcard/Android/data/com.tencent.mobileqq",
    "/storage/emulated/0/Android/data/com.tencent.mobileqq",
)


# ---------------- 配置 ----------------

def proto_backend():
    """读 config.json 的 proto_backend；文件不在/字段非法都当 napcat。"""
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            d = json.load(f)
        v = str((d or {}).get("proto_backend") or "").strip().lower()
        return "a11y" if v == "a11y" else "napcat"
    except Exception:
        return "napcat"


# ---------------- 轻量探测 ----------------

def _short(e, n=120):
    try:
        return str(e)[:n]
    except Exception:
        return "未知错误"


def _a11y_alive(timeout=0.9):
    """无障碍服务在不在：只问它自己的 /ping（本机回环，1 秒内返回）。"""
    try:
        with urllib.request.urlopen(A11Y + "/ping", timeout=timeout) as r:
            return bool(json.loads(r.read().decode("utf-8", "replace")).get("ok"))
    except Exception:
        return False


def _pm_path():
    """用 pm 查一次包路径。返回文本；None 表示「查不了」（不计入未安装）。"""
    cmd = "pm path " + QQ_PKG
    try:
        import qq_system as _qs
        pr = _qs._su(cmd, timeout=2.5)
        if pr is not None:
            return (pr.stdout or "") + (pr.stderr or "")
    except Exception:
        pass
    try:
        import subprocess
        pr = subprocess.run(["sh", "-c", cmd], capture_output=True,
                            text=True, timeout=2.5)
        return (pr.stdout or "") + (pr.stderr or "")
    except Exception:
        return None


def _qq_installed_probe():
    """True=装了，False=确定没装，None=查不出来（不能据此判负）。"""
    for p in _QQ_DIRS:
        try:
            if os.path.isdir(p):
                return True
        except Exception:
            pass
    out = _pm_path()
    if out is None:
        return None
    out = out.strip()
    if "package:" in out:
        return True
    if not out:
        return False          # pm 正常执行但没输出 => 没这个包
    low = out.lower()
    if any(k in low for k in ("error", "exception", "denied",
                              "not found", "no such", "inaccessible")):
        return None           # 权限不足/命令不可用等，不下结论
    return False


def _qq_installed():
    try:
        now = time.time()
        if now - _INST["ts"] < _INST_TTL:
            return _INST["val"]
        v = _qq_installed_probe()
        _INST["ts"] = now
        _INST["val"] = v
        return v
    except Exception:
        return None


def _probe():
    # 1) qq_system 能不能用（延迟 import，缺文件/语法错都不炸 webui）
    try:
        import qq_system  # noqa: F401
    except Exception as e:
        return False, "qq_system 模块不可用: %s" % _short(e)
    # 2) 无障碍服务
    if not _a11y_alive():
        return False, "无障碍未开启（127.0.0.1:8081 无响应）"
    # 3) 手机 QQ
    inst = _qq_installed()
    if inst is False:
        return False, "手机 QQ 未安装（%s）" % QQ_PKG
    return True, ""


def available():
    """(bool, reason)：本机现在能不能用无障碍发消息。结果缓存 10 秒。"""
    try:
        now = time.time()
        if now - _AVAIL["ts"] < _AVAIL_TTL:
            return bool(_AVAIL["ok"]), _AVAIL["reason"]
        ok, reason = _probe()
        _AVAIL.update(ts=now, ok=bool(ok), reason=reason or "")
        return bool(ok), (reason or "")
    except Exception as e:
        return False, "检测异常: %s" % _short(e)


# ---------------- 发送 ----------------

def _is_uin(s):
    s = str(s or "").strip()
    return s.isdigit() and 5 <= len(s) <= 12


def _friendly(err):
    """把 qq_system 的原始报错翻成人话。"""
    e = (err or "").strip()
    if not e:
        return "发送失败（无返回信息）"
    low = e.lower()
    if "未安装" in e:
        return "手机 QQ 未安装"
    if "无障碍未开启" in e:
        return "无障碍未开启"
    if "打不开" in e or "找不到" in e or ("没有" in e and "会话" in e):
        return "找不到会话（%s）" % _short(e, 80)
    if "没到前台" in e or "foreground" in low:
        return "手机 QQ 没能到前台（可能被系统杀掉或屏幕锁着）"
    if "urlopen" in low or "timed out" in low or "connection" in low:
        return "无障碍服务无响应（可能被系统杀掉）"
    if "su" in low or "root" in low:
        return "缺少 root/su，唤不起 QQ 会话"
    if "空消息" in e:
        return "消息内容为空"
    return _short(e, 200)


def send(uin_or_nick, text):
    """通过 qq_system 发一条主动消息。返回 (ok, err)；err 为空表示成功。"""
    to = str(uin_or_nick or "").strip()
    txt = str(text or "").strip()
    if not to:
        return False, "缺少接收人（QQ 号或昵称）"
    if not txt:
        return False, "消息内容为空"
    if len(txt) > MAX_TEXT:
        return False, "文本过长（最多 %d 字，当前 %d 字）" % (MAX_TEXT, len(txt))
    if not _LOCK.acquire(False):
        return False, "上一次发送还没结束，请稍后再试"
    try:
        ok_av, reason = available()
        if not ok_av:
            _mark(False, reason)
            return False, reason
        try:
            import qq_system as _qs
        except Exception as e:
            msg = "qq_system 不可用: %s" % _short(e)
            _mark(False, msg)
            return False, msg
        try:
            if _is_uin(to):
                ok, msg = _qs.send_text(int(to), txt)
            else:
                ok, msg = _qs.send_to_nick(to, txt)
        except Exception as e:
            ok, msg = False, "发送异常: %s" % e
        if ok:
            _mark(True, "")
            return True, ""
        msg = _friendly(msg)
        _mark(False, msg)
        return False, msg
    except Exception as e:
        msg = "发送异常: %s" % _short(e)
        _mark(False, msg)
        return False, msg
    finally:
        try:
            _LOCK.release()
        except Exception:
            pass


def _mark(ok, err):
    try:
        _STATE["last_send"] = int(time.time()) if ok else _STATE.get("last_send", 0)
        _STATE["last_error"] = "" if ok else _short(err, 200)
    except Exception:
        pass


def status():
    """给 webui 暴露的状态字典。"""
    try:
        ok, reason = available()
        last_send = int(_STATE.get("last_send") or 0)
        last_error = str(_STATE.get("last_error") or "")
    except Exception as e:
        ok, reason, last_send, last_error = False, "状态读取异常: %s" % _short(e), 0, ""
    return {"available": bool(ok), "reason": reason or "", "mode": "a11y",
            "last_send": last_send, "last_error": last_error}
