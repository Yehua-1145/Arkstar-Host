#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Arkstar 能力注册表 + 分发器（宿主侧 Python）—— 能力桥协议 v0.1。

严格对应 docs/capability-bridge.md，宿主负责三件事：

  · 注册表：框架启动时把能力上报（framework -> [capability]），落盘到
    files/aibot/caps.json（重启后仍能看到；本次进程启动时从磁盘恢复的能力
    标记 stale，框架重新 register 后清除）。
  · 分发：一条文本按优先级（默认 astrbot -> nonebot2 -> koishi -> yunzai，
    可用 config.json 的 caps.priority 覆盖）依次问各框架的桥
    （HTTP POST 到注册时给的 endpoint，默认 3 秒超时、失败自动问下一个；
    config.json 的 caps.timeout 可覆盖）。
  · 日志 / 限流：谁命中、耗时、错误都写 files/aibot/caps.log；
    每来源每分钟最多 60 次。

API 形状（协议第 3 节，由 webui.py 暴露）：

    GET  /api/cap/registry                       -> {"ok": true, "caps": [...]}
    POST /api/cap/register  {framework,caps,endpoint} -> {"ok": true}
    POST /api/cap/unregister {framework}         -> {"ok": true}
    POST /api/cap/dispatch
        {text,user_id,group_id,is_group,at_me,prefer}
        -> {"ok": true, "handled_by": "koishi:echo", "reply": "...", "via": "koishi"}
        -> {"ok": false, "error": "没有能力命中"}

协议 v1（可选、向后兼容）：dispatch 额外接受
    sender / group / quote / attachments / bot，规整后原样放进发给桥的 JSON；
    缺省为 {} / []，v0 桥忽略未知字段即可。

线程 / 进程模型：
  · webui 进程的 HTTP handler 调 register / unregister / list_caps / dispatch；
  · qq_bot 进程直接 import 本模块调 dispatch（两个进程内存不共享），
    所以本模块按 caps.json 的 mtime 做只读增量同步，跟 skills.py 用
    _state.json 跨进程同步是同一套思路；
  · 注册表只在 register / unregister 时写盘（tmp + os.replace 原子替换，
    不会留下半截 JSON）。

任何失败路径都返回结构化 dict，绝不向外抛异常（qq_bot / webui 不能被打挂）。

作者：Arkstar。许可证同仓库（NonCommercial-1.0）。
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# ---------------------------------------------------------------------------
# 常量（协议第 6 节的默认值）
# ---------------------------------------------------------------------------
DEFAULT_PRIORITY = ["astrbot", "nonebot2", "koishi", "yunzai"]
DEFAULT_TIMEOUT = 3.0            # 单个能力 HTTP 超时（秒；2.2.277-exp.3 从 8s 下调）
DEFAULT_RATE_LIMIT = 60          # 每来源每分钟次数
DEFAULT_RATE_WINDOW = 60.0
MAX_TEXT_CHARS = 2000            # 能力输入长度上限
MAX_REPLY_CHARS = 4000           # 单条回复长度上限（超出截断）
MAX_ENDPOINT_CHARS = 500
MAX_RESPONSE_BYTES = 256 * 1024
MAX_CAPS_PER_FRAMEWORK = 100
MAX_FRAMEWORKS = 32
REGISTRY_VERSION = 1
SYNC_INTERVAL = 1.0              # caps.json mtime 检查的最小间隔
LOG_MAX_CHARS = 600
MIN_TIMEOUT = 0.2                # caps.timeout 允许范围（秒）
MAX_TIMEOUT = 60.0
MAX_PRIORITY = 16
CAPS_CONFIG_KEYS = ("enabled", "priority", "timeout")

# 协议 v1：扩展上下文（dispatch 的可选附加字段，缺省 {}/[]，非法类型一律忽略）
CTX_SENDER_ROLES = ("owner", "admin", "member")
CTX_ATTACHMENT_KINDS = ("image", "audio", "file")
MAX_CTX_STR = 64                 # sender/group/bot 名字、attachment media_id
MAX_CTX_TEXT = 500               # 被引用文本
MAX_CTX_URL = 1000               # 附件 url
MAX_ATTACHMENTS = 8              # 单条消息最多透传的附件数
MAX_CTX_INT = 2 ** 53 - 1        # 整数上限（JS 安全整数）

_FW_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_KINDS = ("command", "keyword", "tool")


def _home_root():
    """aibot 的上一级（手机 files/，Termux home，或源码树根）。"""
    env = os.environ.get("BOTAGENT_HOME_ROOT")
    if env:
        return env
    try:
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    except Exception:
        return "/data/data/com.termux/files/home"


def _now():
    return time.time()


def _touch_used(framework):
    """把框架最后使用时间写给 Java 休眠管理器（files/aibot/fw_last_used/<fw>）。"""
    fw = str(framework or "").strip().lower()
    if not fw:
        return
    try:
        d = os.path.join(_home_root(), "aibot", "fw_last_used")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, fw), "w", encoding="utf-8") as f:
            f.write(str(int(_now() * 1000)))
    except Exception:
        pass


def _request_wake(framework):
    """写唤醒请求给 Java（files/aibot/fw_wake/<fw>）。"""
    fw = str(framework or "").strip().lower()
    if not fw:
        return False
    try:
        d = os.path.join(_home_root(), "aibot", "fw_wake")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, fw), "w", encoding="utf-8") as f:
            f.write(str(int(_now() * 1000)))
        return True
    except Exception:
        return False


def _ts_text(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except Exception:
        return "?"


class CapabilityError(ValueError):
    """能力定义/注册请求不合法。只在内部抛，对外一律转成 {"ok": false}。"""


# ---------------------------------------------------------------------------
# 规范化
# ---------------------------------------------------------------------------
def _norm_list(raw, limit=12, item_limit=32):
    """把 accepts / returns / needs 规整成去重的小写短字符串列表。"""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        raise CapabilityError("必须是字符串数组")
    out = []
    for item in raw:
        s = str(item or "").strip().lower()
        if not s:
            continue
        if len(s) > item_limit:
            raise CapabilityError("单个取值过长：%s" % s[:40])
        if s not in out:
            out.append(s)
    if len(out) > limit:
        raise CapabilityError("取值太多（上限 %d 个）" % limit)
    return out


def _norm_cap(framework, raw, index=0):
    """把框架上报的一条能力规整成协议里的 capability 对象（9 个字段）。"""
    if not isinstance(raw, dict):
        raise CapabilityError("capability 必须是对象")
    name = str(raw.get("name") or "").strip()
    cap_id = str(raw.get("id") or "").strip()
    if cap_id:
        if ":" in cap_id:
            prefix, suffix = cap_id.split(":", 1)
            prefix = prefix.strip().lower()
            suffix = suffix.strip()
            if prefix != framework:
                raise CapabilityError(
                    "能力 id 的框架前缀不匹配：%s（应为 %s:<name>）" % (cap_id, framework))
            cap_id = "%s:%s" % (framework, suffix)
        else:
            suffix = cap_id.strip()
            cap_id = "%s:%s" % (framework, suffix)
    else:
        if not name:
            raise CapabilityError("缺少 id / name")
        suffix = name
        cap_id = "%s:%s" % (framework, name)
    suffix = cap_id.split(":", 1)[1]
    if not _NAME_RE.match(suffix):
        raise CapabilityError("能力 id 不合法：%s（只允许字母数字 _ . -）" % cap_id)

    if not name:
        name = suffix
    if len(name) > 64:
        raise CapabilityError("name 过长（上限 64）")

    title = str(raw.get("title") or "").strip() or name
    if len(title) > 120:
        title = title[:120]

    kind = str(raw.get("kind") or "command").strip().lower()
    if kind not in _KINDS:
        raise CapabilityError("kind 不合法：%s（只允许 %s）"
                              % (kind, " / ".join(_KINDS)))

    accepts = _norm_list(raw.get("accepts"), limit=12, item_limit=32) or ["text"]
    returns = _norm_list(raw.get("returns"), limit=12, item_limit=32) or ["text"]
    needs = _norm_list(raw.get("needs"), limit=12, item_limit=32)

    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        enabled = bool(enabled)

    # 字段顺序与协议第 2 节一致
    return {
        "id": cap_id,
        "framework": framework,
        "name": name,
        "title": title,
        "kind": kind,
        "accepts": accepts,
        "returns": returns,
        "needs": needs,
        "enabled": enabled,
    }


def _norm_endpoint(endpoint):
    """校验框架桥地址；空串表示"暂未配置"（能力可见但不可分发）。"""
    ep = str(endpoint or "").strip()
    if not ep:
        return ""
    if len(ep) > MAX_ENDPOINT_CHARS:
        raise CapabilityError("endpoint 过长（上限 %d 字）" % MAX_ENDPOINT_CHARS)
    if any(ch in ep for ch in " \t\r\n"):
        raise CapabilityError("endpoint 不能包含空白字符")
    parsed = urllib.parse.urlparse(ep)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise CapabilityError("endpoint 必须是 http:// 或 https:// 地址")
    return ep


# ---------------------------------------------------------------------------
# 协议 v1：扩展上下文（sender / group / quote / attachments / bot）
# ---------------------------------------------------------------------------
def _ctx_str(raw, limit):
    """取一个非空字符串并截断；不是字符串 / 空串 -> ""（调用方丢弃该字段）。"""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    if not s:
        return ""
    return s[:limit]


def _ctx_int(raw):
    """取一个非负整数；bool / 小数 / 非数字 / 越界 -> None（调用方丢弃）。

    接受 JSON 里常见的 123 / 123.0 / "123"，其余一律当非法类型忽略。
    """
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, float):
        if raw != raw or not raw.is_integer():
            return None
        val = int(raw)
    elif isinstance(raw, str):
        s = raw.strip()
        if not re.match(r"^\d{1,16}$", s):
            return None
        val = int(s)
    else:
        return None
    if val < 0 or val > MAX_CTX_INT:
        return None
    return int(val)


def normalize_context(sender=None, group=None, quote=None, attachments=None,
                      bot=None):
    """把协议 v1 的扩展上下文规整成原样透传给能力桥的 5 个字段。

    返回固定形状（缺省 `{}` / `[]`）：

        {"sender": {}, "group": {}, "quote": {}, "attachments": [], "bot": {}}

    非法类型 / 非法取值只丢弃对应字段（或其子字段），绝不抛异常 ——
    webui / qq_bot / 其它调用方传什么进来都能安全分发；v0 桥忽略这些
    未知字段即可，不受影响。
    """
    out = {"sender": {}, "group": {}, "quote": {}, "attachments": [], "bot": {}}
    if isinstance(sender, dict):
        name = _ctx_str(sender.get("name"), MAX_CTX_STR)
        if name:
            out["sender"]["name"] = name
        role = _ctx_str(sender.get("role"), 16).lower()
        if role in CTX_SENDER_ROLES:
            out["sender"]["role"] = role
    if isinstance(group, dict):
        name = _ctx_str(group.get("name"), MAX_CTX_STR)
        if name:
            out["group"]["name"] = name
        count = _ctx_int(group.get("member_count"))
        if count is not None:
            out["group"]["member_count"] = count
    if isinstance(quote, dict):
        text = _ctx_str(quote.get("text"), MAX_CTX_TEXT)
        if text:
            out["quote"]["text"] = text
        uid = _ctx_int(quote.get("user_id"))
        if uid is not None:
            out["quote"]["user_id"] = uid
    if isinstance(attachments, (list, tuple)):
        for index, item in enumerate(attachments):
            if (len(out["attachments"]) >= MAX_ATTACHMENTS
                    or index >= MAX_ATTACHMENTS * 2):
                break
            if not isinstance(item, dict):
                continue
            kind = _ctx_str(item.get("kind"), 16).lower()
            if kind not in CTX_ATTACHMENT_KINDS:
                continue
            att = {"kind": kind}
            media_id = _ctx_str(item.get("media_id"), MAX_CTX_STR)
            if media_id:
                att["media_id"] = media_id
            url = _ctx_str(item.get("url"), MAX_CTX_URL)
            if url:
                att["url"] = url
            out["attachments"].append(att)
    if isinstance(bot, dict):
        self_id = _ctx_int(bot.get("self_id"))
        if self_id is not None:
            out["bot"]["self_id"] = self_id
        nickname = _ctx_str(bot.get("nickname"), MAX_CTX_STR)
        if nickname:
            out["bot"]["nickname"] = nickname
    return out


def context_brief(ctx):
    """日志摘要用：只记 v1 上下文里携带了哪些字段 / 附件数量，不记内容。"""
    if not isinstance(ctx, dict):
        return "-"
    flags = []
    for key in ("sender", "group", "quote", "bot"):
        if ctx.get(key):
            flags.append(key)
    atts = ctx.get("attachments") or []
    if isinstance(atts, (list, tuple)) and atts:
        flags.append("att=%d" % len(atts))
    return ",".join(flags) or "-"


# ---------------------------------------------------------------------------
# 能力共享总开关（config.json 的 caps 段，GET/POST /api/caps/config 用）
# ---------------------------------------------------------------------------
def caps_config_view(cfg):
    """从整份 config.json 里取 caps 段的对外视图（缺省补默认值）。

    返回 {"enabled": bool, "priority": [...], "timeout": 秒}，供 GET 接口直接展示。
    """
    caps = cfg.get("caps") if isinstance(cfg, dict) else None
    if not isinstance(caps, dict):
        caps = {}
    enabled = caps.get("enabled", False)
    if not isinstance(enabled, bool):
        enabled = bool(enabled)
    raw_prio = caps.get("priority")
    prio = []
    if isinstance(raw_prio, (list, tuple)):
        for item in raw_prio:
            s = str(item or "").strip().lower()
            if s and s not in prio:
                prio.append(s)
    if not prio:
        prio = list(DEFAULT_PRIORITY)
    try:
        timeout = float(caps.get("timeout"))
        timeout = max(MIN_TIMEOUT, min(MAX_TIMEOUT, timeout))
    except Exception:
        timeout = DEFAULT_TIMEOUT
    return {"enabled": enabled, "priority": prio, "timeout": timeout}


def normalize_caps_config_update(body):
    """校验 POST /api/caps/config 的 body：只允许 enabled / priority / timeout。

    返回 (更新字段 dict, 错误字符串)；错误字符串非空表示不合法。
    """
    if not isinstance(body, dict):
        return None, "body 必须是 JSON 对象"
    unknown = [str(k) for k in body.keys() if k not in CAPS_CONFIG_KEYS]
    if unknown:
        return None, ("不支持的字段：%s（只允许 enabled / priority / timeout）"
                      % "、".join(unknown[:5]))
    out = {}
    if "enabled" in body:
        v = body.get("enabled")
        if isinstance(v, bool):
            out["enabled"] = v
        elif isinstance(v, int) and v in (0, 1):
            out["enabled"] = bool(v)
        else:
            return None, "enabled 必须是 true / false"
    if "priority" in body:
        v = body.get("priority")
        if not isinstance(v, (list, tuple)):
            return None, "priority 必须是数组"
        prio = []
        for item in v:
            s = str(item or "").strip().lower()
            if not s:
                return None, "priority 里有空项"
            if not _FW_RE.match(s):
                return None, "priority 框架名不合法：%s（小写字母/数字/_.-）" % s[:40]
            if s not in prio:
                prio.append(s)
        if not prio:
            return None, "priority 不能为空"
        if len(prio) > MAX_PRIORITY:
            return None, "priority 最多 %d 个框架" % MAX_PRIORITY
        out["priority"] = prio
    if "timeout" in body:
        try:
            num = float(body.get("timeout"))
        except Exception:
            return None, "timeout 必须是数字（秒）"
        if not (MIN_TIMEOUT <= num <= MAX_TIMEOUT):
            return None, ("timeout 超出范围（%.1f ~ %.0f 秒）"
                          % (MIN_TIMEOUT, MAX_TIMEOUT))
        out["timeout"] = round(num, 2)
    return out, ""


# ---------------------------------------------------------------------------
# 注册表 + 分发器
# ---------------------------------------------------------------------------
class CapabilityRuntime(object):
    """能力注册表与分发器。线程安全（单进程内）。"""

    def __init__(self, registry_path=None, log_path=None, config_path=None,
                 priority=None, timeout=None, rate_limit=None,
                 rate_window=None, logger=None):
        home = _home_root()
        self.registry_path = os.path.abspath(
            registry_path or os.path.join(home, "aibot", "caps.json"))
        self.log_path = os.path.abspath(
            log_path or os.path.join(home, "aibot", "caps.log"))
        self.config_path = os.path.abspath(
            config_path or os.path.join(home, "aibot", "config.json"))
        self._explicit_priority = (
            [str(x).strip().lower() for x in priority if str(x).strip()]
            if isinstance(priority, (list, tuple)) and priority else None)
        self._explicit_timeout = timeout
        self._explicit_rate_limit = rate_limit
        self._explicit_rate_window = rate_window
        self._logger = logger

        self._lock = threading.RLock()
        self._log_lock = threading.Lock()
        self._cfg_cache = {"mtime": None, "cfg": {}}
        self._frameworks = {}          # framework -> 记录（含 caps / endpoint / stale）
        self._mtime = 0.0              # 上次从 caps.json 读到的 mtime
        self._last_sync = 0.0
        self._rate = {}                # key -> [timestamp, ...]

        self._load_registry(initial=True)

    # ---------------- 基础 / 配置 ----------------
    def _default_log(self, msg):
        try:
            line = "[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                 str(msg)[:LOG_MAX_CHARS])
            with self._log_lock:
                d = os.path.dirname(self.log_path)
                if d:
                    os.makedirs(d, exist_ok=True)
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(line)
        except Exception:
            pass

    def _log(self, msg):
        self._default_log(msg)
        if self._logger is not None:
            try:
                self._logger(str(msg)[:LOG_MAX_CHARS])
            except Exception:
                pass

    def _config(self):
        """读 config.json（带 mtime 缓存）；读不到当空配置，绝不影响分发。"""
        try:
            mtime = os.stat(self.config_path).st_mtime
        except OSError:
            mtime = None
        with self._lock:
            cache = self._cfg_cache
            if mtime is not None and cache["mtime"] == mtime:
                return cache["cfg"]
            cfg = {}
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    cfg = d
            except Exception:
                cfg = {}
            self._cfg_cache = {"mtime": mtime, "cfg": cfg}
            return cfg

    def _caps_conf(self):
        c = self._config().get("caps")
        return c if isinstance(c, dict) else {}

    def priority(self):
        """框架优先级：显式构造参数 > config.json caps.priority > 协议默认值。"""
        if self._explicit_priority:
            return list(self._explicit_priority)
        raw = self._caps_conf().get("priority")
        if isinstance(raw, (list, tuple)):
            out = [str(x).strip().lower() for x in raw if str(x).strip()]
            if out:
                return out
        return list(DEFAULT_PRIORITY)

    def _timeout(self):
        if self._explicit_timeout is not None:
            try:
                return max(MIN_TIMEOUT, min(MAX_TIMEOUT, float(self._explicit_timeout)))
            except Exception:
                return DEFAULT_TIMEOUT
        raw = self._caps_conf().get("timeout")
        if raw is not None:
            try:
                return max(MIN_TIMEOUT, min(MAX_TIMEOUT, float(raw)))
            except Exception:
                pass
        return DEFAULT_TIMEOUT

    def _rate_limit(self):
        if self._explicit_rate_limit is not None:
            try:
                return max(1, int(self._explicit_rate_limit))
            except Exception:
                return DEFAULT_RATE_LIMIT
        raw = self._caps_conf().get("rate_limit")
        if raw is not None:
            try:
                return max(1, int(raw))
            except Exception:
                pass
        return DEFAULT_RATE_LIMIT

    def _rate_window(self):
        if self._explicit_rate_window is not None:
            try:
                return max(1.0, float(self._explicit_rate_window))
            except Exception:
                return DEFAULT_RATE_WINDOW
        raw = self._caps_conf().get("rate_window")
        if raw is not None:
            try:
                return max(1.0, float(raw))
            except Exception:
                pass
        return DEFAULT_RATE_WINDOW

    # ---------------- 注册表读写 ----------------
    def _load_registry(self, initial=False):
        """从 caps.json 恢复注册表。initial=True 表示进程刚启动 -> 标记 stale。"""
        try:
            mtime = os.stat(self.registry_path).st_mtime
        except OSError:
            if initial:
                with self._lock:
                    self._frameworks = {}
            return
        with self._lock:
            if not initial and mtime == self._mtime:
                return
            try:
                with open(self.registry_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                self._log("读 caps.json 失败（忽略，从空注册表开始）: %s" % e)
                if initial:
                    self._frameworks = {}
                    self._mtime = mtime
                return
            fws = data.get("frameworks") if isinstance(data, dict) else None
            if not isinstance(fws, dict):
                if initial:
                    self._frameworks = {}
                    self._mtime = mtime
                return
            loaded = {}
            for fw_raw, rec in fws.items():
                fw = str(fw_raw or "").strip().lower()
                if not _FW_RE.match(fw) or not isinstance(rec, dict):
                    continue
                caps = []
                for item in (rec.get("caps") or []):
                    if not isinstance(item, dict):
                        continue
                    try:
                        caps.append(_norm_cap(fw, item, len(caps)))
                    except Exception as e:
                        self._log("caps.json 里 %s 的能力被跳过: %s" % (fw, e))
                prev = self._frameworks.get(fw)
                if initial:
                    stale = True          # 进程重启后还没人重新上报 -> stale
                elif prev is not None:
                    stale = bool(prev.get("stale"))
                else:
                    stale = bool(rec.get("stale", False))
                try:
                    endpoint = _norm_endpoint(rec.get("endpoint") or "")
                except Exception:
                    endpoint = ""
                loaded[fw] = {
                    "framework": fw,
                    "endpoint": endpoint,
                    "caps": caps,
                    "registered_at": float(rec.get("registered_at") or 0.0),
                    "last_seen": float(rec.get("last_seen") or 0.0),
                    "stale": stale,
                }
            self._frameworks = loaded
            self._mtime = mtime
        if initial:
            self._log("caps.json loaded: %d 个框架（未重新注册前标记 stale）"
                      % len(self._frameworks))

    def _save_locked(self):
        """把注册表原子写入 caps.json；调用方需持有 self._lock。"""
        data = {
            "version": REGISTRY_VERSION,
            "updated_at": round(_now(), 3),
            "frameworks": {},
        }
        for fw, rec in self._frameworks.items():
            data["frameworks"][fw] = {
                "endpoint": rec.get("endpoint") or "",
                "caps": [dict(c) for c in (rec.get("caps") or [])],
                "registered_at": rec.get("registered_at") or 0,
                "last_seen": rec.get("last_seen") or 0,
                "stale": bool(rec.get("stale")),
            }
        try:
            d = os.path.dirname(self.registry_path)
            if d:
                os.makedirs(d, exist_ok=True)
            tmp = self.registry_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.registry_path)
            try:
                self._mtime = os.stat(self.registry_path).st_mtime
            except OSError:
                self._mtime = 0.0
            return True
        except Exception as e:
            self._log("写 caps.json 失败: %s" % e)
            return False

    def _sync(self, force=False):
        """另一个进程（webui）改了 caps.json 时，只读同步过来。"""
        now = _now()
        with self._lock:
            if not force and (now - self._last_sync) < SYNC_INTERVAL:
                return
            self._last_sync = now
        try:
            mtime = os.stat(self.registry_path).st_mtime
        except OSError:
            return
        with self._lock:
            if mtime == self._mtime:
                return
        self._load_registry(initial=False)

    # ---------------- 对外：注册 / 注销 / 列表 ----------------
    def register(self, framework, caps, endpoint=""):
        """框架启动时上报能力（整批替换该框架的旧能力）。"""
        try:
            fw = str(framework or "").strip().lower()
            if not _FW_RE.match(fw):
                return {"ok": False, "error": "框架名不合法：%s（小写字母/数字/_.-）"
                                               % (str(framework).strip() or "(空)")}
            if not isinstance(caps, (list, tuple)):
                return {"ok": False, "error": "caps 必须是数组"}
            if len(caps) > MAX_CAPS_PER_FRAMEWORK:
                return {"ok": False, "error": "能力太多（每个框架上限 %d 个）"
                                               % MAX_CAPS_PER_FRAMEWORK}
            try:
                ep = _norm_endpoint(endpoint)
            except CapabilityError as e:
                return {"ok": False, "error": "endpoint 不合法：%s" % e}
            normalized = []
            errors = []
            seen = set()
            for i, raw in enumerate(caps):
                try:
                    item = _norm_cap(fw, raw, i)
                except CapabilityError as e:
                    errors.append("caps[%d]: %s" % (i, e))
                    continue
                if item["id"] in seen:
                    errors.append("caps[%d]: 能力 id 重复 %s" % (i, item["id"]))
                    continue
                seen.add(item["id"])
                normalized.append(item)
            if errors:
                return {"ok": False, "error": "能力定义不合法", "errors": errors[:20]}

            self._sync(force=True)
            with self._lock:
                prev = self._frameworks.get(fw)
                if prev is None and len(self._frameworks) >= MAX_FRAMEWORKS:
                    return {"ok": False,
                            "error": "框架数量已达上限 %d" % MAX_FRAMEWORKS}
                if not ep and prev is not None:
                    ep = prev.get("endpoint") or ""
                now = _now()
                self._frameworks[fw] = {
                    "framework": fw,
                    "endpoint": ep,
                    "caps": normalized,
                    "registered_at": now,
                    "last_seen": now,
                    "stale": False,
                }
                persisted = self._save_locked()
                count = len(normalized)
            self._log("register framework=%s caps=%d endpoint=%s%s"
                      % (fw, count, ep or "(未配置)",
                         "" if persisted else " [落盘失败]"))
            return {"ok": True, "framework": fw, "count": count,
                    "persisted": bool(persisted)}
        except Exception as e:
            try:
                self._log("register 异常: %s" % e)
            except Exception:
                pass
            return {"ok": False, "error": "注册失败：%s" % str(e)[:200]}

    def unregister(self, framework):
        """框架停止/重启时清空自己的能力（幂等）。"""
        try:
            fw = str(framework or "").strip().lower()
            if not _FW_RE.match(fw):
                return {"ok": False, "error": "框架名不合法：%s"
                                               % (str(framework).strip() or "(空)")}
            self._sync(force=True)
            with self._lock:
                removed = self._frameworks.pop(fw, None) is not None
                if removed:
                    persisted = self._save_locked()
                else:
                    persisted = True
            self._log("unregister framework=%s removed=%s" % (fw, removed))
            return {"ok": True, "framework": fw, "removed": removed,
                    "persisted": bool(persisted)}
        except Exception as e:
            try:
                self._log("unregister 异常: %s" % e)
            except Exception:
                pass
            return {"ok": False, "error": "注销失败：%s" % str(e)[:200]}

    def _order_names(self, priority=None):
        with self._lock:
            names = list(self._frameworks.keys())
        prio = list(priority if priority is not None else self.priority())
        out = []
        for fw in prio:
            if fw in names and fw not in out:
                out.append(fw)
        for fw in sorted(names):
            if fw not in out:
                out.append(fw)
        return out

    def list_caps(self):
        """按优先级顺序返回所有能力（协议第 2 节的 9 个字段）。"""
        try:
            self._sync()
            caps = []
            with self._lock:
                names = self._order_names()
                for fw in names:
                    rec = self._frameworks.get(fw)
                    if not rec:
                        continue
                    for c in rec.get("caps") or []:
                        caps.append(dict(c))
            return caps
        except Exception as e:
            try:
                self._log("list_caps 异常: %s" % e)
            except Exception:
                pass
            return []

    def debug_info(self):
        """诊断：当前进程看到的注册表快照（给 /api/cap/dispatch?debug 用）。"""
        try:
            self._sync()
        except Exception:
            pass
        with self._lock:
            fws = {}
            checks = []
            for fw, rec in self._frameworks.items():
                caps_detail = []
                for c in (rec.get("caps") or []):
                    ok, why = self._cap_ready(rec, c, False)
                    checks.append("%s:%s ok=%s why=%s" % (fw, c.get("id"), ok, why))
                    caps_detail.append({
                        "id": c.get("id"), "accepts": c.get("accepts"),
                        "returns": c.get("returns"), "needs": c.get("needs"),
                        "enabled": c.get("enabled"), "ready": ok, "why": why,
                    })
                fws[fw] = {
                    "stale": bool(rec.get("stale")),
                    "endpoint": rec.get("endpoint") or "",
                    "caps": caps_detail,
                    "last_seen": rec.get("last_seen"),
                }
            return {
                "names": list(self._frameworks.keys()),
                "frameworks": fws,
                "checks": checks,
                "last_sync": getattr(self, "_last_sync", None),
                "mtime": getattr(self, "_mtime", None),
                "registry_path": getattr(self, "registry_path", ""),
            }

    def registry_info(self):
        """补充信息（给 WebUI 看框架在线情况）：谁注册的、端点、是否 stale。"""
        try:
            self._sync()
            out = []
            with self._lock:
                for fw in self._order_names():
                    rec = self._frameworks.get(fw)
                    if not rec:
                        continue
                    out.append({
                        "framework": fw,
                        "endpoint": rec.get("endpoint") or "",
                        "stale": bool(rec.get("stale")),
                        "registered_at": rec.get("registered_at") or 0,
                        "last_seen": rec.get("last_seen") or 0,
                        "count": len(rec.get("caps") or []),
                    })
            return out
        except Exception:
            return []

    # ---------------- 限流 ----------------
    def _rate_key(self, user_id, source):
        try:
            uid = int(user_id or 0)
        except Exception:
            uid = 0
        if uid:
            return "uid:%d" % uid
        return "src:%s" % (str(source or "?")[:40])

    def _check_rate(self, key):
        """返回 (allowed, retry_after_秒)。"""
        now = _now()
        window = self._rate_window()
        limit = self._rate_limit()
        with self._lock:
            arr = self._rate.get(key) or []
            if arr:
                cut = now - window
                if arr[0] <= cut:
                    arr = [t for t in arr if t > cut]
            if len(arr) >= limit:
                retry = int(arr[0] + window - now) + 1
                self._rate[key] = arr
                return False, max(1, retry)
            arr.append(now)
            self._rate[key] = arr
            if len(self._rate) > 2048:
                self._prune_rate(now, window)
            return True, 0

    def _prune_rate(self, now, window):
        cut = now - window
        for k in list(self._rate.keys()):
            arr = self._rate.get(k) or []
            if not arr or arr[-1] <= cut:
                self._rate.pop(k, None)

    # ---------------- 分发 ----------------
    def _needs_ok(self, cap, at_me):
        """宿主能不能提供这条能力需要的消息特性（v0 只有 text / @）。"""
        avail = {"text"}
        if at_me:
            avail.update(("@", "at"))
        for need in cap.get("needs") or []:
            n = str(need).lower()
            if n and n not in avail:
                return False, n
        return True, ""

    def _dispatch_url(self, endpoint):
        ep = str(endpoint or "").strip()
        if not ep:
            return ""
        parsed = urllib.parse.urlparse(ep)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return ""
        path = parsed.path or ""
        if path in ("", "/"):
            return ep.rstrip("/") + "/cap/dispatch"
        return ep

    def _host_token(self):
        """宿主 WebUI token：与启动框架时注入 ARKSTAR_CAP_TOKEN 用同一个来源。"""
        try:
            tok = (os.environ.get("ARKSTAR_CAP_TOKEN") or "").strip()
            if tok:
                return tok
        except Exception:
            pass
        try:
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "webui_token.txt")
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                return f.read().strip()
        except Exception:
            return ""

    def _cap_headers(self, cap):
        hs = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Arkstar-Capability": str(cap.get("id") or ""),
        }
        tok = self._host_token()
        if tok:
            hs["X-Token"] = tok
            hs["Authorization"] = "Bearer " + tok
        return hs

    def _call_cap(self, fw_rec, cap, payload):
        """问一个框架的能力。返回 (reply, error, elapsed_ms)，不抛异常。"""
        fw = fw_rec.get("framework") or "?"
        url = self._dispatch_url(fw_rec.get("endpoint"))
        if not url:
            return "", "endpoint 未配置", 0
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers=self._cap_headers(cap))
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self._timeout()) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
                status = getattr(resp, "status", 200) or 200
        except urllib.error.HTTPError as e:
            ms = int((time.monotonic() - t0) * 1000)
            try:
                e.close()
            except Exception:
                pass
            return "", "HTTP %s" % getattr(e, "code", "?"), ms
        except Exception as e:
            ms = int((time.monotonic() - t0) * 1000)
            msg = str(e).strip() or type(e).__name__
            return "", "%s: %s" % (type(e).__name__, msg[:120]), ms
        ms = int((time.monotonic() - t0) * 1000)
        if status >= 400:
            return "", "HTTP %s" % status, ms
        if len(raw) > MAX_RESPONSE_BYTES:
            return "", "响应过大（> %d KB）" % (MAX_RESPONSE_BYTES // 1024), ms
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            return "", "返回不是 JSON", ms
        if not isinstance(data, dict):
            return "", "返回格式不是对象", ms
        reply = data.get("reply")
        if reply is None:
            reply = data.get("text")
        if reply is not None:
            reply = str(reply).strip()
            if reply:
                return reply[:MAX_REPLY_CHARS], "", ms
        err = data.get("error") or data.get("err") or ""
        if data.get("ok") is False or err:
            return "", "框架返回失败: %s" % str(err)[:100], ms
        return "", "空回复", ms

    def dispatch(self, text, user_id=0, group_id=0, is_group=False, at_me=False,
                 prefer=None, source="builtin", sender=None, group=None,
                 quote=None, attachments=None, bot=None):
        """按协议分发一条文本；任何情况都返回结构化 dict，不抛异常。"""
        try:
            return self._dispatch(text, user_id=user_id, group_id=group_id,
                                  is_group=is_group, at_me=at_me,
                                  prefer=prefer, source=source,
                                  sender=sender, group=group, quote=quote,
                                  attachments=attachments, bot=bot)
        except Exception as e:
            try:
                self._log("dispatch 异常: %s" % e)
            except Exception:
                pass
            return {"ok": False, "error": "能力分发异常：%s" % str(e)[:120]}

    def _dispatch(self, text, user_id=0, group_id=0, is_group=False, at_me=False,
                  prefer=None, source="builtin", sender=None, group=None,
                  quote=None, attachments=None, bot=None):
        if not isinstance(text, str):
            text = "" if text is None else str(text)
        content = text.strip()
        if not content:
            return {"ok": False, "error": "文本为空"}
        if len(content) > MAX_TEXT_CHARS:
            return {"ok": False,
                    "error": "文本过长（上限 %d 字，当前 %d 字）"
                             % (MAX_TEXT_CHARS, len(content))}

        # 协议 v1 扩展上下文：规整一次，命中/失败日志只记"带没带"，不记内容
        ctx = normalize_context(sender=sender, group=group, quote=quote,
                                attachments=attachments, bot=bot)
        ctx_brief = context_brief(ctx)

        # 限流（每来源每分钟 N 次，默认 60）
        key = self._rate_key(user_id, source)
        allowed, retry = self._check_rate(key)
        if not allowed:
            self._log("dispatch rate_limited src=%s key=%s retry=%ds"
                      % (str(source)[:40], key, retry))
            return {"ok": False, "rate_limited": True,
                    "error": "调用太频繁（每来源每分钟 %d 次，约 %d 秒后再试）"
                             % (self._rate_limit(), retry)}

        self._sync()
        at_me = bool(at_me)
        try:
            uid = int(user_id or 0)
        except Exception:
            uid = 0
        try:
            gid = int(group_id or 0)
        except Exception:
            gid = 0
        is_group = bool(is_group)

        prefer_id = str(prefer or "").strip().lower()
        payload = {
            "text": content,
            "user_id": uid,
            "group_id": gid,
            "is_group": is_group,
            "at_me": at_me,
        }
        payload.update(ctx)          # v1：sender/group/quote/attachments/bot

        with self._lock:
            names = self._order_names()
            snapshot = {}
            for fw in names:
                rec = self._frameworks.get(fw)
                if not rec:
                    continue
                snapshot[fw] = {
                    "framework": fw,
                    "endpoint": rec.get("endpoint") or "",
                    "stale": bool(rec.get("stale")),
                    "caps": [dict(c) for c in (rec.get("caps") or [])],
                }

        candidates = []
        skipped = []
        if prefer_id and ":" not in prefer_id:
            rec = snapshot.get(prefer_id)
            if rec is not None and not self._endpoint_alive(rec):
                self._log("dispatch wake: %s 不在线，请求自动唤醒" % prefer_id)
                if self._wake_and_wait(prefer_id, 90):
                    with self._lock:
                        names = self._order_names()
                        snapshot = {}
                        for fw in names:
                            r = self._frameworks.get(fw)
                            if not r:
                                continue
                            snapshot[fw] = {
                                "framework": fw,
                                "endpoint": r.get("endpoint") or "",
                                "stale": bool(r.get("stale")),
                                "caps": [dict(c) for c in (r.get("caps") or [])],
                                "priority": r.get("priority", 100),
                                "last_seen": r.get("last_seen", 0),
                            }
        if prefer_id:
            # 指定 prefer：只问它（koishi:echo 或框架名 koishi）
            if ":" in prefer_id:
                found = False
                for fw in names:
                    for cap in snapshot.get(fw, {}).get("caps") or []:
                        if str(cap.get("id") or "").lower() == prefer_id:
                            candidates.append((snapshot[fw], cap))
                            found = True
                            break
                    if found:
                        break
                if not found:
                    skipped.append("prefer 未注册:%s" % prefer_id)
            else:
                fw_rec = snapshot.get(prefer_id)
                if fw_rec is None:
                    skipped.append("prefer 未注册:%s" % prefer_id)
                else:
                    for cap in fw_rec.get("caps") or []:
                        candidates.append((fw_rec, cap))
            if not candidates:
                self._log("dispatch miss src=%s uid=%s prefer=%s skipped=%s ctx=%s"
                          % (str(source)[:40], uid, prefer_id,
                             ",".join(skipped)[:200], ctx_brief))
                return {"ok": False, "error": "没有能力命中",
                        "debug": {"kind": "no-prefer-candidates",
                                  "names": list(snapshot.keys()),
                                  "skipped": skipped[:20]}}
            preferred = []
            for fw_rec, cap in candidates:
                ok, why = self._cap_ready(fw_rec, cap, at_me)
                if ok:
                    preferred.append((fw_rec, cap))
                else:
                    skipped.append("%s:%s" % (cap.get("id"), why))
            candidates = preferred
        else:
            for fw in names:
                fw_rec = snapshot.get(fw)
                if not fw_rec:
                    continue
                for cap in fw_rec.get("caps") or []:
                    ok, why = self._cap_ready(fw_rec, cap, at_me)
                    if ok:
                        candidates.append((fw_rec, cap))
                    else:
                        skipped.append("%s:%s" % (cap.get("id") or "?", why))

        if not candidates:
            if prefer_id and ":" not in prefer_id:
                _touch_used(prefer_id)
            self._log("dispatch miss src=%s uid=%s candidates=0 skipped=%s ctx=%s"
                      % (str(source)[:40], uid, ",".join(skipped)[:300],
                         ctx_brief))
            return {"ok": False, "error": "没有能力命中",
                    "debug": {"kind": "no-candidates",
                              "names": list(snapshot.keys()),
                              "skipped": skipped[:20]}}

        text_brief = content[:60].replace("\n", " ")
        for fw_rec, cap in candidates:
            fw = fw_rec.get("framework") or "?"
            cap_id = cap.get("id") or "?"
            call_payload = dict(payload)
            call_payload["capability"] = cap_id
            call_payload["framework"] = fw
            reply, err, ms = self._call_cap(fw_rec, cap, call_payload)
            _touch_used(fw)
            if reply:
                self._mark_hit(fw)
                self._log("dispatch hit cap=%s via=%s ms=%d src=%s uid=%s "
                          "text=%r reply_len=%d ctx=%s"
                          % (cap_id, fw, ms, str(source)[:40], uid,
                             text_brief, len(reply), ctx_brief))
                return {"ok": True, "handled_by": cap_id,
                        "reply": reply, "via": fw}
            self._log("dispatch fail cap=%s via=%s ms=%d src=%s uid=%s err=%s "
                      "ctx=%s"
                      % (cap_id, fw, ms, str(source)[:40], uid, err[:200],
                         ctx_brief))

        self._log("dispatch miss src=%s uid=%s tried=%s ctx=%s"
                  % (str(source)[:40], uid,
                     ",".join(str(c.get("id")) for _, c in candidates)[:300],
                     ctx_brief))
        return {"ok": False, "error": "没有能力命中"}

    def _endpoint_alive(self, rec):
        """桥 /health 是否可达（用于判断是否 sleeping）。"""
        try:
            import socket as _sk
            u = urllib.parse.urlparse(str(rec.get("endpoint") or ""))
            host = u.hostname or "127.0.0.1"
            port = u.port or 80
            s = _sk.create_connection((host, port), timeout=0.8)
            s.close()
            return True
        except Exception:
            return False

    def _wake_and_wait(self, framework, timeout_s):
        """写唤醒请求给 Java，轮询 registry/endpoint 最多 timeout_s 秒。"""
        if not _request_wake(framework):
            return False
        deadline = time.time() + max(5, int(timeout_s))
        while time.time() < deadline:
            time.sleep(2.0)
            try:
                self._sync()
            except Exception:
                pass
            with self._lock:
                rec = self._frameworks.get(framework)
                if rec is None:
                    continue
                snap = {"endpoint": rec.get("endpoint") or "",
                        "stale": bool(rec.get("stale"))}
            if not snap["stale"] and self._endpoint_alive(snap):
                _touch_used(framework)
                return True
        return False

    def _cap_ready(self, fw_rec, cap, at_me):
        """这条能力现在能不能转投（enabled / text 进出 / needs / endpoint）。"""
        if not cap.get("enabled", True):
            return False, "disabled"
        accepts = [str(x).lower() for x in (cap.get("accepts") or [])]
        returns = [str(x).lower() for x in (cap.get("returns") or [])]
        if "text" not in accepts:
            return False, "accepts 不含 text"
        if "text" not in returns:
            return False, "returns 不含 text"
        if not (fw_rec.get("endpoint") or "").strip():
            return False, "endpoint 未配置"
        ok, missing = self._needs_ok(cap, at_me)
        if not ok:
            return False, "缺少消息特性 %s" % missing
        return True, ""

    def _mark_hit(self, framework):
        with self._lock:
            rec = self._frameworks.get(framework)
            if rec is not None:
                rec["last_seen"] = _now()
                rec["stale"] = False


# ---------------------------------------------------------------------------
# 进程内单例 + 模块级快捷函数（webui / qq_bot 直接用）
# ---------------------------------------------------------------------------
_RUNTIME = None
_RUNTIME_LOCK = threading.Lock()


def get_runtime(logger=None):
    """进程内共享一个注册表实例（多条请求/多线程共用）。"""
    global _RUNTIME
    with _RUNTIME_LOCK:
        if _RUNTIME is None:
            _RUNTIME = CapabilityRuntime(logger=logger)
        elif logger is not None:
            _RUNTIME._logger = logger
        return _RUNTIME


def register(framework, caps, endpoint=""):
    return get_runtime().register(framework, caps, endpoint)


def unregister(framework):
    return get_runtime().unregister(framework)


def list_caps():
    return get_runtime().list_caps()


def dispatch(text, user_id=0, group_id=0, is_group=False, at_me=False,
             prefer=None, source="builtin", sender=None, group=None, quote=None,
             attachments=None, bot=None):
    return get_runtime().dispatch(text, user_id=user_id, group_id=group_id,
                                  is_group=is_group, at_me=at_me,
                                  prefer=prefer, source=source,
                                  sender=sender, group=group, quote=quote,
                                  attachments=attachments, bot=bot)
