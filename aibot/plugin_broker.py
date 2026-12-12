#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Arkstar 插件中间人（plugin broker）—— 宿主侧统一编排 + 熔断 + 审计。

所有「插件调用」都从这里过，按可配置的链依次尝试，出问题按顺序降级：

    astrbot     -> HTTP POST http://127.0.0.1:6198/cap/dispatch
                   （AstrBot 能力桥；框架侧由另一个模块实现）
    host_caps   -> capability.py 的 dispatch（其它框架通过能力桥注册的能力）
    skills      -> skills.py 的本地技能（dry-run：只跑匹配/执行，不落库）

它不是替代 capability / skills，而是把它们串起来：

  · 每个节点独立超时（默认 3 秒，config.json 的 broker.timeout 可调；2.2.277-exp.3 起由 8s 下调，闲聊不必久等框架）；
  · 连续失败 failure_threshold 次 -> 熔断 cooldown 秒，冷却期内该节点直接
    跳过并在 chain 里标 skipped；成功一次就清零；
  · 审计写 files/aibot/broker.log：时间 / 文本摘要（≤100 字）/ 各节点结果 /
    总耗时 / 降级原因；文本换行压成空格，避免日志被撑爆；
  · 熔断/最近结果落盘 broker_state.json，qq_bot 与 webui 两个进程按 mtime
    增量同步（跟 capability.py 用 caps.json、skills.py 用 _state.json 是同一
    套跨进程思路）。

配置（files/aibot/config.json 的 broker 段，热读；改完下一次调用即生效）：

    {"enabled": false,
     "chain": ["astrbot", "host_caps", "skills"],
     "timeout": 3, "failure_threshold": 3, "cooldown": 60}

可选键：astrbot_url 覆盖默认能力桥地址（也可用环境变量
BOTAGENT_ASTRBOT_CAP_URL，测试里可以指向本地假桥）。

WebUI API（webui.py 暴露）：

    GET  /api/broker/status                    -> {enabled, chain, nodes:[...]}
    POST /api/broker/config  {enabled,chain,timeout,failure_threshold,cooldown}
    POST /api/broker/dispatch {text,user_id,group_id,is_group,at_me}
    POST /api/broker/test {text}               -> 强制跑一次链（调试用）

协议 v1（可选、向后兼容）：dispatch / test 额外接受 sender / group / quote /
attachments / bot；播发给 astrbot 节点时原样带上，转发 host_caps 节点时交给
capability.dispatch；审计日志只记这些字段"有无/个数"，不记内容。

dispatch 成功形状：
    {"ok": true, "handled_by": "astrbot", "via": "astrbot:dispatch",
     "reply": "...", "degraded": false,
     "chain": [{"node": "astrbot", "ok": true, "ms": 123}]}

全部失败形状：
    {"ok": false, "error": "所有节点失败", "degraded": true, "chain": [...]}

默认 broker.enabled=false，行为与旧版一致；任何失败路径都返回结构化 dict，
绝不向外抛异常（qq_bot / webui 不能被打挂）。

作者：Arkstar。许可证同仓库（NonCommercial-1.0）。
"""

import json
import os
import threading
import time
import urllib.error
import urllib.request

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
DEFAULT_CHAIN = ["astrbot", "host_caps", "skills"]
NODE_KINDS = ("astrbot", "host_caps", "skills")
DEFAULT_TIMEOUT = 3.0            # 单节点超时（秒；2.2.277-exp.3 从 8s 下调）
DEFAULT_FAILURE_THRESHOLD = 3    # 连续失败几次熔断
DEFAULT_COOLDOWN = 60.0          # 熔断冷却（秒）
DEFAULT_ASTRBOT_URL = "http://127.0.0.1:6198/cap/dispatch"
MIN_TIMEOUT = 0.1
MAX_TIMEOUT = 60.0
MIN_FAILURE_THRESHOLD = 1
MAX_FAILURE_THRESHOLD = 100
MIN_COOLDOWN = 0.2
MAX_COOLDOWN = 86400.0
MAX_CHAIN = len(NODE_KINDS)
MAX_TEXT_CHARS = 2000            # 送进节点的文本上限（与能力桥一致）
MAX_REPLY_CHARS = 4000           # 回复上限（超出截断）
MAX_RESPONSE_BYTES = 256 * 1024  # astrbot 桥响应上限
TEXT_BRIEF = 100                 # 审计日志里的文本摘要长度（脱敏）
MAX_ERROR_CHARS = 300
STATE_SAVE_INTERVAL = 1.0        # 熔断状态落盘节流（秒）

BROKER_LOG_NAME = "broker.log"
BROKER_STATE_NAME = "broker_state.json"
CONFIG_KEYS = ("enabled", "chain", "timeout", "failure_threshold", "cooldown")


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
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


def _ts_text(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except Exception:
        return "?"


def _as_float(raw, default, low, high):
    """容错取浮点并夹到 [low, high]；坏值回默认值。"""
    try:
        val = float(raw)
    except Exception:
        return default
    if val != val:  # NaN
        return default
    return round(max(float(low), min(float(high), val)), 2)


def _as_int(raw, default, low, high):
    """容错取整数并夹到 [low, high]；坏值回默认值。"""
    try:
        val = int(raw)
    except Exception:
        try:
            val = int(float(raw))
        except Exception:
            return default
    return max(int(low), min(int(high), val))


def _to_int(raw, default=0):
    """用户传进来的 user_id / group_id：能转就转，转不了回 0。"""
    try:
        return int(raw)
    except Exception:
        try:
            return int(float(raw))
        except Exception:
            return default


def _fmt_secs(val):
    try:
        return ("%.2f" % float(val)).rstrip("0").rstrip(".")
    except Exception:
        return "?"


def _exc_text(exc):
    """异常 -> 一句短错误（超时统一写成「超时」，方便熔断/审计识别）。"""
    try:
        name = type(exc).__name__
    except Exception:
        name = "Error"
    try:
        msg = str(exc).strip()
    except Exception:
        msg = ""
    low = msg.lower()
    if (isinstance(exc, TimeoutError)
            or "timed out" in low or "timeout" in low):
        return "超时"
    if not msg:
        msg = name
    return ("%s: %s" % (name, msg))[:160]


def _call_with_timeout(fn, timeout):
    """在守护线程里跑 fn，最多等 timeout 秒；超时返回结构化失败，不抛异常。"""
    box = {}

    def _run():
        try:
            box["value"] = fn()
        except Exception as exc:
            box["error"] = _exc_text(exc)

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    try:
        worker.join(max(0.05, float(timeout)))
    except Exception:
        pass
    if worker.is_alive():
        return {"ok": False, "timeout": True,
                "error": "超时（>%s 秒）" % _fmt_secs(timeout)}
    if "error" in box:
        return {"ok": False, "error": box.get("error") or "节点异常"}
    value = box.get("value")
    if value is None:
        return {"ok": False, "error": "节点没有结果"}
    return value


def _ctx_brief(ctx):
    """审计用：v1 上下文里带了哪些字段 / 附件几个（不记内容，v0 调用为 "-"）。"""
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
# 配置视图 / 校验（webui 的 GET/POST /api/broker/config 直接用）
# ---------------------------------------------------------------------------
def broker_config_view(cfg):
    """从整份 config.json 里取 broker 段的对外视图（缺省补默认值）。

    返回 {"enabled", "chain", "timeout", "failure_threshold", "cooldown"}。
    这是「读」路径：脏字段尽量容错（丢掉不认识的节点、夹紧数值），不报错。
    """
    broker = cfg.get("broker") if isinstance(cfg, dict) else None
    if not isinstance(broker, dict):
        broker = {}
    enabled = broker.get("enabled", False)
    if not isinstance(enabled, bool):
        enabled = bool(enabled)
    chain = []
    raw_chain = broker.get("chain")
    if isinstance(raw_chain, (list, tuple)):
        for item in raw_chain:
            name = str(item or "").strip().lower()
            if name in NODE_KINDS and name not in chain:
                chain.append(name)
    if not chain:
        chain = list(DEFAULT_CHAIN)
    timeout = _as_float(broker.get("timeout"), DEFAULT_TIMEOUT,
                        MIN_TIMEOUT, MAX_TIMEOUT)
    threshold = _as_int(broker.get("failure_threshold"),
                        DEFAULT_FAILURE_THRESHOLD,
                        MIN_FAILURE_THRESHOLD, MAX_FAILURE_THRESHOLD)
    cooldown = _as_float(broker.get("cooldown"), DEFAULT_COOLDOWN,
                         MIN_COOLDOWN, MAX_COOLDOWN)
    return {"enabled": enabled, "chain": chain, "timeout": timeout,
            "failure_threshold": threshold, "cooldown": cooldown}


def normalize_broker_config_update(body):
    """校验 POST /api/broker/config 的 body：只允许 5 个配置键。

    返回 (更新字段 dict, 错误字符串)；错误字符串非空表示不合法。
    """
    if not isinstance(body, dict):
        return None, "body 必须是 JSON 对象"
    unknown = [str(k) for k in body.keys() if k not in CONFIG_KEYS]
    if unknown:
        return None, ("不支持的字段：%s（只允许 enabled / chain / timeout / "
                      "failure_threshold / cooldown）" % "、".join(unknown[:5]))
    out = {}
    if "enabled" in body:
        val = body.get("enabled")
        if isinstance(val, bool):
            out["enabled"] = val
        elif isinstance(val, int) and val in (0, 1):
            out["enabled"] = bool(val)
        else:
            return None, "enabled 必须是 true / false"
    if "chain" in body:
        val = body.get("chain")
        if not isinstance(val, (list, tuple)):
            return None, "chain 必须是数组（节点名 astrbot / host_caps / skills）"
        chain = []
        for item in val:
            name = str(item or "").strip().lower()
            if not name:
                return None, "chain 里有空项"
            if name not in NODE_KINDS:
                return None, ("chain 不认识的节点：%s（只允许 astrbot / "
                              "host_caps / skills）" % name[:40])
            if name in chain:
                return None, "chain 里节点重复：%s" % name
            chain.append(name)
        if not chain:
            return None, "chain 不能为空"
        if len(chain) > MAX_CHAIN:
            return None, "chain 最多 %d 个节点" % MAX_CHAIN
        out["chain"] = chain
    if "timeout" in body:
        try:
            num = float(body.get("timeout"))
        except Exception:
            return None, "timeout 必须是数字（秒）"
        if not (MIN_TIMEOUT <= num <= MAX_TIMEOUT):
            return None, ("timeout 超出范围（%s ~ %s 秒）"
                          % (_fmt_secs(MIN_TIMEOUT), _fmt_secs(MAX_TIMEOUT)))
        out["timeout"] = round(num, 2)
    if "failure_threshold" in body:
        val = body.get("failure_threshold")
        if isinstance(val, bool):
            return None, "failure_threshold 必须是正整数"
        try:
            num = int(val)
        except Exception:
            return None, "failure_threshold 必须是正整数"
        if not (MIN_FAILURE_THRESHOLD <= num <= MAX_FAILURE_THRESHOLD):
            return None, ("failure_threshold 超出范围（%d ~ %d）"
                          % (MIN_FAILURE_THRESHOLD, MAX_FAILURE_THRESHOLD))
        out["failure_threshold"] = num
    if "cooldown" in body:
        try:
            num = float(body.get("cooldown"))
        except Exception:
            return None, "cooldown 必须是数字（秒）"
        if not (MIN_COOLDOWN <= num <= MAX_COOLDOWN):
            return None, ("cooldown 超出范围（%s ~ %s 秒）"
                          % (_fmt_secs(MIN_COOLDOWN), _fmt_secs(MAX_COOLDOWN)))
        out["cooldown"] = round(num, 2)
    return out, ""


# ---------------------------------------------------------------------------
# skills 节点的 dry-run 支持（不改 skills.py）
# ---------------------------------------------------------------------------
_SKILLS_DRY_LOCK = threading.RLock()


def _skills_noop_save(*args, **kwargs):
    return None


def _skills_dry_run(runtime, text, ctx):
    """跑一次 skills 匹配/执行，但把 _save_state 换成空操作（不落库）。

    skills.py 的 handle_text 命中后会把 hits/last_error 写进 skills_data/
    _state.json；中间人只做"这一次分发"，不该改技能统计。这里在调用期间
    临时屏蔽落盘（进程内锁串行化，避免多线程互相覆盖方法），调用完恢复。
    """
    with _SKILLS_DRY_LOCK:
        origin = getattr(runtime, "_save_state", None)
        patched = origin is not None
        if patched:
            try:
                runtime._save_state = _skills_noop_save
            except Exception:
                patched = False
        try:
            return runtime.handle_text(text, ctx)
        finally:
            if patched:
                try:
                    runtime._save_state = origin
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# 运行时
# ---------------------------------------------------------------------------
class BrokerRuntime(object):
    """插件中间人：编排 / 熔断 / 审计。线程安全（单进程内）。"""

    def __init__(self, config_path=None, log_path=None, state_path=None,
                 logger=None, astrbot_url=None,
                 host_caps_fn=None, skills_fn=None):
        home = _home_root()
        self._config_path = os.path.abspath(
            config_path or os.path.join(home, "aibot", "config.json"))
        self._log_path = os.path.abspath(
            log_path or os.path.join(home, "aibot", BROKER_LOG_NAME))
        self._state_path = os.path.abspath(
            state_path or os.path.join(home, "aibot", BROKER_STATE_NAME))
        self._logger = logger
        # 测试/自定义注入：astrbot_url 指向假桥；host_caps_fn / skills_fn 是
        # 零参可调用，返回对应节点形状的 dict；不传就走真实模块。
        self._astrbot_url = str(astrbot_url).strip() if astrbot_url else ""
        self._host_caps_fn = host_caps_fn
        self._skills_fn = skills_fn

        self._lock = threading.RLock()
        self._log_lock = threading.Lock()
        self._log_dir_ready = False

        self._nodes = {}            # node -> {consecutive_failures, open_until, ...}
        self._touched = set()       # 本进程改过的节点（跨进程合并用）
        self._state_mtime = None
        self._last_state_save = 0.0

        self._skills_rt = None
        self._skills_rt_failed = False
        self._skills_init_lock = threading.Lock()

    # ---------------- 日志 / 配置 ----------------
    def _log(self, msg):
        if self._logger is None:
            return
        try:
            self._logger(msg)
        except Exception:
            pass

    def _load_config(self):
        """读整个 config.json；返回 (dict, 错误字符串)。

        文件不存在不算错（新装机还没生成）；JSON 坏了返回错误，避免热写时
        把用户的配置冲掉。
        """
        try:
            with open(self._config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return {}, ""
        except Exception as exc:
            return {}, str(exc)[:160]
        if not isinstance(data, dict):
            return {}, "config.json 顶层不是 JSON 对象"
        return data, ""

    def _read_config(self):
        return self._load_config()[0]

    def config_view(self):
        """当前 broker 配置（热读；任何异常都回默认值，不打断调用方）。"""
        try:
            return broker_config_view(self._read_config())
        except Exception:
            return broker_config_view({})

    def update_config(self, body):
        """合并写入 broker 段（保留 config.json 其它字段与 broker 未知键）。

        返回 {"ok": true, ...新视图} 或 {"ok": false, "error": ...}。热生效由
        「每次调用都重新读文件」保证，不需要重启。
        """
        update, err = normalize_broker_config_update(body)
        if err:
            return {"ok": False, "error": err}
        cfg, read_err = self._load_config()
        if read_err:
            return {"ok": False,
                    "error": "读取 config.json 失败，未写入：%s" % read_err}
        broker = cfg.get("broker")
        broker = dict(broker) if isinstance(broker, dict) else {}
        broker.update(update)
        cfg = dict(cfg)
        cfg["broker"] = broker
        try:
            self._write_config(cfg)
        except Exception as exc:
            return {"ok": False,
                    "error": "写入 config.json 失败：%s" % str(exc)[:160]}
        view = broker_config_view(cfg)
        out = {"ok": True}
        out.update(view)
        return out

    def _write_config(self, cfg):
        path = self._config_path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass

    # ---------------- 协议 v1 扩展上下文 ----------------
    def _ctx_payload(self, sender=None, group=None, quote=None,
                     attachments=None, bot=None):
        """规整 v1 上下文（复用 capability.normalize_context）。

        规整失败只记日志并回空上下文 —— 不能因为多带了几个字段就把分发打挂。
        """
        try:
            import capability as _cap
            return _cap.normalize_context(sender=sender, group=group,
                                          quote=quote,
                                          attachments=attachments, bot=bot)
        except Exception as exc:
            self._log("broker v1 上下文规整失败（按空上下文继续）: %s" % exc)
            return {"sender": {}, "group": {}, "quote": {},
                    "attachments": [], "bot": {}}

    # ---------------- 审计日志 ----------------
    def _audit(self, text, uid, gid, is_group, at_me, out, total_ms, mode,
               ctx=None):
        """写一行审计：时间 / 文本摘要 / 各节点结果 / 耗时 / 降级原因。"""
        try:
            brief = " ".join(str(text or "").split())[:TEXT_BRIEF]
            parts = []
            reason = ""
            for entry in out.get("chain") or []:
                node = str(entry.get("node") or "?")
                node_ms = _to_int(entry.get("ms") or 0)
                if entry.get("skipped"):
                    parts.append("%s:skip(熔断)" % node)
                    if not reason:
                        reason = "%s 熔断冷却中" % node
                elif entry.get("ok"):
                    parts.append("%s:ok(%dms)" % (node, node_ms))
                else:
                    err = " ".join(str(entry.get("error") or "").split())[:80]
                    parts.append("%s:fail(%dms,%s)" % (node, node_ms, err))
                    if not reason:
                        reason = "%s 失败" % node
            if not out.get("ok"):
                reason = "所有节点失败"
            line = ("[%s] %s uid=%s gid=%s group=%d at_me=%d ctx=%s text=%r -> "
                    "ok=%d handled_by=%s via=%s total=%dms degraded=%d "
                    "reason=%r chain=%s\n"
                    % (_ts_text(_now()), mode, uid, gid, 1 if is_group else 0,
                       1 if at_me else 0, _ctx_brief(ctx), brief,
                       1 if out.get("ok") else 0,
                       out.get("handled_by") or "-", out.get("via") or "-",
                       _to_int(total_ms), 1 if out.get("degraded") else 0,
                       reason or "-", "|".join(parts) or "-"))
            self._write_log(line)
        except Exception as exc:
            self._log("broker 审计日志失败: %s" % exc)

    def _write_log(self, line):
        try:
            if not self._log_dir_ready:
                parent = os.path.dirname(self._log_path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                self._log_dir_ready = True
            with self._log_lock:
                with open(self._log_path, "a", encoding="utf-8") as f:
                    f.write(line)
        except Exception as exc:
            self._log("broker 写日志失败: %s" % exc)

    # ---------------- 熔断状态：内存 + 跨进程落盘 ----------------
    def _node_state_locked(self, node):
        state = self._nodes.get(node)
        if state is None:
            state = {"consecutive_failures": 0, "open_until": 0.0,
                     "last_ok": 0.0, "last_error": "", "last_ms": 0,
                     "updated": 0.0}
            self._nodes[node] = state
        return state

    def _state_snapshot_locked(self):
        return {node: dict(state) for node, state in self._nodes.items()}

    def _sync_state(self):
        """别的进程（qq_bot 或 webui）改过熔断状态？按 mtime 增量同步一次。"""
        path = self._state_path
        if not path:
            return
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return
        if self._state_mtime is not None and mtime <= self._state_mtime:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        nodes = data.get("nodes") if isinstance(data, dict) else None
        if not isinstance(nodes, dict):
            return
        with self._lock:
            for node, record in nodes.items():
                if node not in NODE_KINDS or not isinstance(record, dict):
                    continue
                try:
                    rec_updated = float(record.get("updated") or 0)
                except Exception:
                    rec_updated = 0.0
                current = self._nodes.get(node)
                if (current is not None and node in self._touched
                        and float(current.get("updated") or 0) >= rec_updated):
                    continue
                self._nodes[node] = {
                    "consecutive_failures": max(0, _to_int(
                        record.get("consecutive_failures") or 0)),
                    "open_until": _as_float(record.get("open_until"), 0.0,
                                            0.0, 1e12),
                    "last_ok": _as_float(record.get("last_ok"), 0.0, 0.0, 1e12),
                    "last_error": str(record.get("last_error") or "")[:MAX_ERROR_CHARS],
                    "last_ms": max(0, _to_int(record.get("last_ms") or 0)),
                    "updated": rec_updated,
                }
            self._state_mtime = mtime

    def _save_state(self, force=False):
        """把本进程改过的节点合并进 broker_state.json（原子替换 + 节流）。"""
        path = self._state_path
        if not path:
            return
        now = _now()
        with self._lock:
            if not force and (now - self._last_state_save) < STATE_SAVE_INTERVAL:
                return
            self._last_state_save = now
            if not self._touched:
                return
            changed = {node: dict(self._nodes.get(node) or {})
                       for node in self._touched}
            self._touched.clear()
        merged = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                old = json.load(f)
            old_nodes = old.get("nodes") if isinstance(old, dict) else None
            if isinstance(old_nodes, dict):
                for node, record in old_nodes.items():
                    if isinstance(record, dict):
                        merged[node] = record
        except Exception:
            pass
        merged.update(changed)
        payload = {"version": 1, "updated": now, "nodes": merged}
        try:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
            try:
                with self._lock:
                    self._state_mtime = os.path.getmtime(path)
            except Exception:
                pass
        except Exception as exc:
            self._log("broker 熔断状态保存失败: %s" % exc)

    def _circuit_open(self, node):
        self._sync_state()
        now = _now()
        with self._lock:
            state = self._nodes.get(node) or {}
            try:
                return now < float(state.get("open_until") or 0)
            except Exception:
                return False

    def _record_success(self, node, ms):
        now = _now()
        with self._lock:
            state = self._node_state_locked(node)
            state.update({"consecutive_failures": 0, "open_until": 0.0,
                          "last_ok": now, "last_error": "",
                          "last_ms": max(0, _to_int(ms or 0)),
                          "updated": now})
            self._touched.add(node)
        self._save_state(force=True)

    def _record_failure(self, node, err, ms, threshold, cooldown):
        now = _now()
        opened = False
        failures = 0
        with self._lock:
            state = self._node_state_locked(node)
            state["consecutive_failures"] = int(
                state.get("consecutive_failures") or 0) + 1
            state["last_error"] = str(err or "")[:MAX_ERROR_CHARS]
            state["last_ms"] = max(0, _to_int(ms or 0))
            state["updated"] = now
            failures = state["consecutive_failures"]
            if failures >= max(MIN_FAILURE_THRESHOLD, _to_int(threshold, 1)):
                state["open_until"] = now + max(0.0, float(cooldown))
                opened = True
            self._touched.add(node)
        if opened:
            self._log("broker 熔断节点 %s（连续失败 %d 次，冷却 %s 秒）"
                      % (node, failures, _fmt_secs(cooldown)))
        self._save_state(force=opened)

    # ---------------- 节点实现 ----------------
    def _astrbot_endpoint(self, cfg):
        """astrbot 桥地址：构造参数 > config.json broker.astrbot_url > 环境变量 > 默认。"""
        raw = self._astrbot_url
        if not raw:
            broker = cfg.get("broker") if isinstance(cfg, dict) else None
            if isinstance(broker, dict):
                raw = str(broker.get("astrbot_url") or "").strip()
        if not raw:
            raw = str(os.environ.get("BOTAGENT_ASTRBOT_CAP_URL") or "").strip()
        if not raw:
            raw = DEFAULT_ASTRBOT_URL
        if not raw.lower().startswith(("http://", "https://")):
            raw = DEFAULT_ASTRBOT_URL
        if raw.lower().endswith("/cap/dispatch"):
            return raw
        return raw.rstrip("/") + "/cap/dispatch"

    def _call_astrbot(self, cfg, text, uid, gid, is_group, at_me, timeout,
                      ctx=None):
        """HTTP 调 AstrBot 能力桥。连不上 / 超时 / 非 JSON 都算失败，不抛异常。"""
        url = self._astrbot_endpoint(cfg)
        payload = {"text": text, "user_id": uid, "group_id": gid,
                   "is_group": bool(is_group), "at_me": bool(at_me),
                   "source": "broker"}
        payload.update(ctx or {})   # v1：sender/group/quote/attachments/bot
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except Exception as exc:
            return {"ok": False, "error": "请求体编码失败：%s" % str(exc)[:120],
                    "ms": 0}
        request = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json; charset=utf-8",
                     "X-Arkstar-Broker": "plugin_broker"})
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            ms = int((time.monotonic() - t0) * 1000)
            try:
                exc.close()
            except Exception:
                pass
            return {"ok": False, "error": "HTTP %s" % getattr(exc, "code", "?"),
                    "ms": ms}
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            return {"ok": False, "error": _exc_text(exc), "ms": ms}
        ms = int((time.monotonic() - t0) * 1000)
        if status >= 400:
            return {"ok": False, "error": "HTTP %s" % status, "ms": ms}
        if len(raw) > MAX_RESPONSE_BYTES:
            return {"ok": False,
                    "error": "响应过大（> %d KB）" % (MAX_RESPONSE_BYTES // 1024),
                    "ms": ms}
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            return {"ok": False, "error": "返回不是 JSON", "ms": ms}
        if not isinstance(data, dict):
            return {"ok": False, "error": "返回格式不是对象", "ms": ms}
        reply = data.get("reply")
        if reply is None:
            reply = data.get("text")
        if reply is None and isinstance(data.get("data"), dict):
            # 兼容能力桥把结果包在 data 里的写法
            reply = data["data"].get("reply")
            if reply is None:
                reply = data["data"].get("text")
        if isinstance(reply, str) and reply.strip():
            return {"ok": True, "reply": reply.strip()[:MAX_REPLY_CHARS],
                    "ms": ms, "via": "astrbot:dispatch",
                    "handled_by": str(data.get("handled_by") or "")[:80]}
        err = data.get("error") or data.get("err") or ""
        if data.get("ok") is False or err:
            return {"ok": False, "ms": ms,
                    "error": "astrbot 返回失败：%s" % str(err)[:120]}
        return {"ok": False, "error": "空回复", "ms": ms}

    def _call_host_caps(self, cfg, text, uid, gid, is_group, at_me, timeout,
                        ctx=None):
        """问其它框架注册的能力（capability.dispatch），带超时兜底。"""
        t0 = time.monotonic()
        fn = self._host_caps_fn
        if fn is None:
            fn = lambda: self._default_host_caps(cfg, text, uid, gid,
                                                 is_group, at_me, ctx)
        result = _call_with_timeout(fn, timeout)
        ms = int((time.monotonic() - t0) * 1000)
        if not isinstance(result, dict):
            return {"ok": False, "error": "host_caps 返回格式错误", "ms": ms}
        if result.get("timeout"):
            return {"ok": False, "error": result.get("error") or "超时", "ms": ms}
        if not result.get("ok"):
            return {"ok": False, "ms": ms,
                    "error": str(result.get("error") or "没有能力命中")[:MAX_ERROR_CHARS]}
        reply = str(result.get("reply") or "").strip()
        if not reply:
            return {"ok": False, "error": "空回复", "ms": ms}
        return {"ok": True, "reply": reply[:MAX_REPLY_CHARS], "ms": ms,
                "via": "host_caps:dispatch",
                "handled_by": str(result.get("handled_by") or "")[:80]}

    def _default_host_caps(self, cfg, text, uid, gid, is_group, at_me,
                           ctx=None):
        try:
            import capability as _cap
        except Exception as exc:
            return {"ok": False, "error": "capability 不可用：%s" % str(exc)[:120]}
        ctx = ctx if isinstance(ctx, dict) else {}
        try:
            if self._logger is not None:
                cap_rt = _cap.get_runtime(logger=self._logger)
            else:
                cap_rt = _cap.get_runtime()
            result = cap_rt.dispatch(text, user_id=uid, group_id=gid,
                                     is_group=bool(is_group),
                                     at_me=bool(at_me), source="broker",
                                     sender=ctx.get("sender") or None,
                                     group=ctx.get("group") or None,
                                     quote=ctx.get("quote") or None,
                                     attachments=ctx.get("attachments") or None,
                                     bot=ctx.get("bot") or None)
        except Exception as exc:
            return {"ok": False, "error": "capability 异常：%s" % str(exc)[:120]}
        if not isinstance(result, dict):
            return {"ok": False, "error": "capability 返回格式错误"}
        if not result.get("ok"):
            return {"ok": False,
                    "error": str(result.get("error") or "没有能力命中")[:200]}
        reply = str(result.get("reply") or "").strip()
        if not reply:
            return {"ok": False, "error": "空回复"}
        return {"ok": True, "reply": reply,
                "handled_by": str(result.get("handled_by") or "")[:80]}

    def _skills_runtime(self):
        """懒加载本地技能运行时（dry-run 用；初始化失败只记日志）。"""
        with self._skills_init_lock:
            if self._skills_rt is not None or self._skills_rt_failed:
                return self._skills_rt
            try:
                import skills as _skills
                self._skills_rt = _skills.SkillRuntime(
                    logger=self._logger if self._logger is not None else None)
                loaded = 0
                try:
                    loaded = len(self._skills_rt.list_skills())
                except Exception:
                    loaded = 0
                self._log("broker skills runtime ready: %d skills" % loaded)
            except Exception as exc:
                self._skills_rt_failed = True
                self._skills_rt = None
                self._log("broker skills runtime init failed: %s" % exc)
            return self._skills_rt

    def _call_skills(self, cfg, text, uid, gid, is_group, at_me, timeout):
        """跑一次本地技能：dry-run（不落库），命中返回 reply。"""
        t0 = time.monotonic()
        fn = self._skills_fn
        if fn is None:
            fn = lambda: self._default_skills(cfg, text, uid, gid,
                                              is_group, at_me)
        result = _call_with_timeout(fn, timeout)
        ms = int((time.monotonic() - t0) * 1000)
        if not isinstance(result, dict):
            return {"ok": False, "error": "skills 返回格式错误", "ms": ms}
        if result.get("timeout"):
            return {"ok": False, "error": result.get("error") or "超时", "ms": ms}
        if not result.get("ok"):
            return {"ok": False, "ms": ms,
                    "error": str(result.get("error") or "没有技能命中")[:MAX_ERROR_CHARS]}
        reply = str(result.get("reply") or "").strip()
        if not reply:
            return {"ok": False, "error": "空回复", "ms": ms}
        skill_id = str(result.get("handled_by") or "")[:80]
        return {"ok": True, "reply": reply[:MAX_REPLY_CHARS], "ms": ms,
                "via": "skills:%s" % (skill_id or "match"),
                "handled_by": skill_id}

    def _default_skills(self, cfg, text, uid, gid, is_group, at_me):
        skills_cfg = cfg.get("skills") if isinstance(cfg, dict) else None
        if isinstance(skills_cfg, dict) and skills_cfg.get("enabled") is False:
            return {"ok": False, "error": "skills 已关闭"}
        runtime = self._skills_runtime()
        if runtime is None:
            return {"ok": False, "error": "skills 运行时不可用"}
        role = "member"
        owner_uid = 0
        if isinstance(cfg, dict):
            try:
                owner_uid = int(cfg.get("owner_uid") or 0)
            except Exception:
                owner_uid = 0
        if owner_uid and _to_int(uid) == owner_uid:
            role = "owner"
        ctx = {"uid": _to_int(uid),
               "mtype": "group" if is_group else "private",
               "group_id": gid,
               "role": role,
               "now": _now(),
               "dry_run": True}
        result = _skills_dry_run(runtime, text, ctx)
        if not result:
            return {"ok": False, "error": "没有技能命中"}
        if not isinstance(result, dict):
            return {"ok": False, "error": "技能返回格式错误"}
        reply = str(result.get("reply") or "").strip()
        if not reply:
            return {"ok": False, "error": "技能没有回复"}
        return {"ok": True, "reply": reply,
                "handled_by": str(result.get("skill_id") or "")[:80]}

    def _call_node(self, node, cfg, text, uid, gid, is_group, at_me, timeout,
                   ctx=None):
        if node == "astrbot":
            return self._call_astrbot(cfg, text, uid, gid, is_group, at_me,
                                      timeout, ctx)
        if node == "host_caps":
            return self._call_host_caps(cfg, text, uid, gid, is_group, at_me,
                                        timeout, ctx)
        if node == "skills":
            return self._call_skills(cfg, text, uid, gid, is_group, at_me,
                                     timeout)
        return {"ok": False, "error": "未知节点：%s" % node, "ms": 0}

    # ---------------- 对外：分发 / 状态 ----------------
    def dispatch(self, text, user_id=0, group_id=0, is_group=False, at_me=False,
                 sender=None, group=None, quote=None, attachments=None,
                 bot=None):
        """按 broker.chain 分发一条文本；任何情况都返回结构化 dict。"""
        try:
            return self._run_chain(text, user_id, group_id, is_group, at_me,
                                   force=False, mode="dispatch",
                                   sender=sender, group=group, quote=quote,
                                   attachments=attachments, bot=bot)
        except Exception as exc:
            self._log("broker dispatch 异常: %s" % exc)
            return {"ok": False,
                    "error": "插件中间人异常：%s" % str(exc)[:120],
                    "degraded": True, "chain": []}

    def test(self, text, user_id=0, group_id=0, is_group=False, at_me=False,
             sender=None, group=None, quote=None, attachments=None, bot=None):
        """调试：忽略 enabled 与熔断，强制跑一次链（不改熔断状态、不落库）。"""
        try:
            out = self._run_chain(text, user_id, group_id, is_group, at_me,
                                  force=True, mode="test",
                                  sender=sender, group=group, quote=quote,
                                  attachments=attachments, bot=bot)
            out["test"] = True
            return out
        except Exception as exc:
            self._log("broker test 异常: %s" % exc)
            return {"ok": False,
                    "error": "插件中间人异常：%s" % str(exc)[:120],
                    "degraded": True, "chain": [], "test": True}

    def _run_chain(self, text, user_id, group_id, is_group, at_me, force, mode,
                   sender=None, group=None, quote=None, attachments=None,
                   bot=None):
        cfg = self._read_config()
        conf = broker_config_view(cfg)
        if not isinstance(text, str):
            text = "" if text is None else str(text)
        content = text.strip()
        if not content:
            return {"ok": False, "error": "文本为空", "degraded": False,
                    "chain": []}
        if len(content) > MAX_TEXT_CHARS:
            content = content[:MAX_TEXT_CHARS]
        if not force and not conf["enabled"]:
            return {"ok": False, "error": "插件中间人未启用", "disabled": True,
                    "degraded": False, "chain": []}

        uid = _to_int(user_id)
        gid = _to_int(group_id)
        is_group = bool(is_group)
        at_me = bool(at_me)
        ctx = self._ctx_payload(sender=sender, group=group, quote=quote,
                                attachments=attachments, bot=bot)
        timeout = float(conf["timeout"])
        chain = []
        t_start = time.monotonic()
        for node in conf["chain"]:
            if not force and self._circuit_open(node):
                chain.append({"node": node, "ok": False, "skipped": True,
                              "circuit_open": True, "ms": 0,
                              "error": "熔断冷却中，跳过"})
                continue
            result = self._call_node(node, cfg, content, uid, gid, is_group,
                                     at_me, timeout, ctx)
            if not isinstance(result, dict):
                result = {"ok": False, "error": "节点返回格式错误", "ms": 0}
            node_ms = max(0, _to_int(result.get("ms") or 0))
            reply = str(result.get("reply") or "").strip()
            if result.get("ok") and reply:
                via = str(result.get("via") or (node + ":dispatch"))
                if not force:
                    self._record_success(node, node_ms)
                entry = {"node": node, "ok": True, "ms": node_ms, "via": via}
                inner = str(result.get("handled_by") or "").strip()
                if inner:
                    entry["handled_by"] = inner[:80]
                chain.append(entry)
                out = {"ok": True, "handled_by": node, "via": via,
                       "reply": reply[:MAX_REPLY_CHARS],
                       "degraded": len(chain) > 1, "chain": chain}
                self._audit(content, uid, gid, is_group, at_me, out,
                            int((time.monotonic() - t_start) * 1000), mode, ctx)
                return out
            err = str(result.get("error") or "节点失败")[:MAX_ERROR_CHARS]
            if not force:
                self._record_failure(node, err, node_ms,
                                     conf["failure_threshold"],
                                     conf["cooldown"])
            chain.append({"node": node, "ok": False, "ms": node_ms,
                          "error": err})

        out = {"ok": False, "error": "所有节点失败", "degraded": True,
               "chain": chain}
        self._audit(content, uid, gid, is_group, at_me, out,
                    int((time.monotonic() - t_start) * 1000), mode, ctx)
        return out

    def status(self):
        """中间人状态：总开关 / 链 / 各节点健康度与熔断信息。"""
        try:
            cfg = self._read_config()
            conf = broker_config_view(cfg)
            self._sync_state()
            now = _now()
            nodes = []
            with self._lock:
                for node in conf["chain"]:
                    state = self._nodes.get(node) or {}
                    try:
                        open_until = float(state.get("open_until") or 0)
                    except Exception:
                        open_until = 0.0
                    opened = now < open_until
                    nodes.append({
                        "node": node,
                        "healthy": not opened,
                        "consecutive_failures": max(0, _to_int(
                            state.get("consecutive_failures") or 0)),
                        "circuit_open": opened,
                        "last_ok": _as_float(state.get("last_ok"), 0.0,
                                             0.0, 1e12),
                        "last_error": str(state.get("last_error") or "")[:MAX_ERROR_CHARS],
                    })
            return {"enabled": conf["enabled"], "chain": list(conf["chain"]),
                    "nodes": nodes}
        except Exception as exc:
            self._log("broker status 异常: %s" % exc)
            return {"enabled": False, "chain": list(DEFAULT_CHAIN),
                    "nodes": []}


# ---------------------------------------------------------------------------
# 进程内单例 + 模块级快捷函数（qq_bot / webui 直接用）
# ---------------------------------------------------------------------------
_RUNTIME = None
_RUNTIME_LOCK = threading.Lock()


def get_runtime(logger=None):
    """进程内共享一个中间人实例（qq_bot 与 webui 同进程时共用）。"""
    global _RUNTIME
    with _RUNTIME_LOCK:
        if _RUNTIME is None:
            _RUNTIME = BrokerRuntime(logger=logger)
        elif logger is not None:
            _RUNTIME._logger = logger
        return _RUNTIME


def reset_runtime():
    """重建单例（测试/改 home 根后用；正常运行不需要）。"""
    global _RUNTIME
    with _RUNTIME_LOCK:
        _RUNTIME = None


def status():
    return get_runtime().status()


def config_view():
    return get_runtime().config_view()


def dispatch(text, user_id=0, group_id=0, is_group=False, at_me=False,
             sender=None, group=None, quote=None, attachments=None, bot=None):
    return get_runtime().dispatch(text, user_id=user_id, group_id=group_id,
                                  is_group=is_group, at_me=at_me,
                                  sender=sender, group=group, quote=quote,
                                  attachments=attachments, bot=bot)


def test(text, user_id=0, group_id=0, is_group=False, at_me=False,
         sender=None, group=None, quote=None, attachments=None, bot=None):
    return get_runtime().test(text, user_id=user_id, group_id=group_id,
                              is_group=is_group, at_me=at_me,
                              sender=sender, group=group, quote=quote,
                              attachments=attachments, bot=bot)


def update_config(body):
    return get_runtime().update_config(body)
