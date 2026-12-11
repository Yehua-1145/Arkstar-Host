#!/usr/bin/env python3
"""腾讯官方 QQ 机器人通道（C 线）—— NapCat 掉线时的备用收发通道。

只依赖标准库 + websocket-client（aibot 已有依赖）。默认关闭，由
config.json 的 ``official_bot`` 段控制，不影响现有 NapCat 链路：

    "official_bot": {
      "enabled": false,            # 总开关，默认关闭
      "app_id": "",                # q.qq.com 开放平台 AppID
      "client_secret": "",         # AppSecret（只存在本机 config.json）
      "intents": 33554432,         # 1<<25 GROUP_AND_C2C_EVENT
      "owner_openids": [],         # 主人 openid（私聊只回这些人；群里映射主人）
      "api_base": "https://api.sgroup.qq.com",
      "token_url": "https://api.bot.qq.com/app/getAppAccessToken"
    }

约定（与腾讯官方文档对齐）：
  · Token：POST token_url {appId, clientSecret} -> access_token（7200s，提前 60s 刷新）；
    请求头 ``Authorization: QQBot <token>``。
  · WS：GET /gateway 取 wss url → op10 Hello(heartbeat_interval) → op2 Identify
    (token="QQBot <token>", intents) → READY → op1 心跳 / op11 ACK。断线指数退避重连。
  · 事件：GROUP_AT_MESSAGE_CREATE（群 @）、C2C_MESSAGE_CREATE（私聊），
    解析 group_openid / member_openid / content / id。
  · 发送：群 POST /v2/groups/{group_openid}/messages，
    私聊 POST /v2/users/{openid}/messages，
    body {content, msg_type:0, msg_id, msg_seq}（被动回复带 msg_id/msg_seq）。
  · 配额：被动回复 群 5 次/60 分钟、单聊 4 次/60 分钟；主动消息 20 条/分钟、
    1000 条/群/天。超限只记日志并返回失败，不抛异常、不崩溃。
  · 本轮只做纯文本；图片/富媒体（msg_type=7 需先上传）留待后续。

单独自测（不打真机、不需要 AppID）：
    python3 tools/test_official_channel.py
"""

import collections
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:  # websocket-client（aibot/requirements.txt 已声明）
    import websocket
except Exception:  # pragma: no cover - 运行时应当存在
    websocket = None

# 默认端点（可在 config 里覆盖）
TOKEN_URL = "https://api.bot.qq.com/app/getAppAccessToken"
API_BASE = "https://api.sgroup.qq.com"
WS_FALLBACK = "wss://api.sgroup.qq.com/websocket"
# 1<<25 GROUP_AND_C2C_EVENT：群 @ / 单聊 / 加群等事件（需在开放平台申请权限）
INTENTS_GROUP_AND_C2C = 1 << 25
# 与 qq_bot.py 同一目录里的运行状态文件（WebUI 读它展示连接状态）
STATUS_FILE = "official_status.json"
# 单条文本上限（官方 content 限制约 2000，这里留余量）
TEXT_LIMIT = 1500
# CQ 码（[CQ:at,qq=...] / [CQ:image,...] 等）在官方通道里没有意义，发送前去掉
_CQ_RE = re.compile(r"\[CQ:[^\]]*\]")
_WS_RE = re.compile(r"\s+")


# ---------------------------------------------------------------- 配置
def normalize_cfg(raw):
    """把 config.json 的 official_bot 段归一化成稳定结构（缺省值安全）。"""
    raw = raw if isinstance(raw, dict) else {}
    try:
        intents = int(raw.get("intents") or INTENTS_GROUP_AND_C2C)
    except Exception:
        intents = INTENTS_GROUP_AND_C2C
    owners = raw.get("owner_openids")
    if isinstance(owners, str):
        owners = [x for x in re.split(r"[,\s]+", owners) if x]
    elif not isinstance(owners, (list, tuple)):
        owners = []
    return {
        "enabled": bool(raw.get("enabled")),
        "app_id": str(raw.get("app_id") or "").strip(),
        "client_secret": str(raw.get("client_secret") or "").strip(),
        "intents": intents,
        "owner_openids": [str(x).strip() for x in owners if str(x).strip()],
        "api_base": str(raw.get("api_base") or API_BASE).rstrip("/"),
        "token_url": str(raw.get("token_url") or TOKEN_URL),
    }


def is_configured(cfg):
    """enabled 且 AppID/Secret 都填了，才算真的能连。"""
    cfg = normalize_cfg(cfg)
    return bool(cfg["enabled"] and cfg["app_id"] and cfg["client_secret"])


def mask_secret(secret):
    """WebUI 回显用：已设置就只回掩码，不回明文。"""
    return "******" if (secret or "").strip() else ""


def _short(text, n=8):
    text = str(text or "")
    return text if len(text) <= n * 2 else (text[:n] + "..." + text[-4:])


# ---------------------------------------------------------------- HTTP
def _http_json(method, url, body=None, token=None, timeout=20):
    """发一个 JSON 请求，返回解析后的 dict（HTTP 错误也尽量解析 body 里的 code/message）。"""
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Arkstar-Host official-channel",
    }
    if token:
        headers["Authorization"] = "QQBot " + str(token)
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            raw = e.read()
        except Exception:
            raw = b""
    except Exception as e:
        raise RuntimeError("network error: %s" % e)
    text = raw.decode("utf-8", "replace") if raw else ""
    try:
        obj = json.loads(text) if text.strip() else {}
    except Exception:
        obj = {"message": text[:200]}
    if not isinstance(obj, dict):
        obj = {"data": obj}
    obj.setdefault("_http_status", status)
    return obj


def _err_text(data):
    """从接口返回里提炼错误信息（QQ 业务错误 HTTP 200，错误在 body.code/message）。"""
    if not isinstance(data, dict):
        return str(data)[:160]
    code = data.get("code")
    msg = data.get("message") or data.get("msg") or ""
    http_status = data.get("_http_status")
    if code in (None, 0) and (http_status in (None, 200)):
        return ""
    parts = []
    if code not in (None, 0):
        parts.append("code=%s" % code)
    if http_status not in (None, 200):
        parts.append("http=%s" % http_status)
    if msg:
        parts.append(str(msg)[:120])
    return " ".join(parts) or "unknown error"


# ---------------------------------------------------------------- 事件解析
def parse_event(t, d):
    """把官方 DISPATCH 事件翻译成统一事件 dict；不认识的返回 None。

    GROUP_AT_MESSAGE_CREATE:
        {"kind":"group_at","group_openid":..,"member_openid":..,"content":..,"msg_id":..,"ts":..}
    C2C_MESSAGE_CREATE:
        {"kind":"c2c","user_openid":..,"content":..,"msg_id":..,"ts":..}
    """
    if not isinstance(d, dict):
        return None
    t = str(t or "")
    if t == "GROUP_AT_MESSAGE_CREATE":
        author = d.get("author") if isinstance(d.get("author"), dict) else {}
        return {
            "kind": "group_at",
            "group_openid": str(d.get("group_openid") or ""),
            "member_openid": str(author.get("member_openid") or author.get("id") or ""),
            "content": str(d.get("content") or ""),
            "msg_id": str(d.get("id") or ""),
            "ts": int(d.get("timestamp") or 0),
        }
    if t == "C2C_MESSAGE_CREATE":
        author = d.get("author") if isinstance(d.get("author"), dict) else {}
        return {
            "kind": "c2c",
            "user_openid": str(author.get("user_openid") or author.get("id") or ""),
            "content": str(d.get("content") or ""),
            "msg_id": str(d.get("id") or ""),
            "ts": int(d.get("timestamp") or 0),
        }
    return None


def clean_text(text):
    """发送前清理：去 CQ 码、压缩空白、截断。"""
    text = _CQ_RE.sub("", str(text or ""))
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > TEXT_LIMIT:
        text = text[:TEXT_LIMIT] + "…"
    return text


# ---------------------------------------------------------------- 配额
class RateLimiter:
    """被动回复窗口 + 主动消息配额。超限返回 (False, reason, 0)，从不抛异常。"""

    ACTIVE_PER_MIN = 20
    ACTIVE_PER_DAY = 1000
    PASSIVE_GROUP = 5
    PASSIVE_C2C = 4

    def __init__(self):
        self._lock = threading.Lock()
        self._minute = collections.deque()
        self._passive = {}   # msg_id -> [count, last_ts]
        self._day = {}       # (is_group, target, yyyymmdd) -> count

    def take(self, is_group, target, msg_id=None):
        now = time.time()
        with self._lock:
            while self._minute and (now - self._minute[0]) >= 60:
                self._minute.popleft()
            if len(self._minute) >= self.ACTIVE_PER_MIN:
                return False, "outgoing 20/min quota", 0
            seq = 0
            if msg_id:
                key = str(msg_id)
                ent = self._passive.get(key) or [0, now]
                limit = self.PASSIVE_GROUP if is_group else self.PASSIVE_C2C
                if ent[0] >= limit:
                    return False, "passive reply window exhausted (%d)" % limit, 0
                ent[0] += 1
                ent[1] = now
                self._passive[key] = ent
                seq = ent[0]
                if len(self._passive) > 500:
                    for k in [k for k, v in self._passive.items()
                              if (now - v[1]) > 3600]:
                        self._passive.pop(k, None)
            else:
                day = time.strftime("%Y%m%d", time.localtime(now))
                key = (bool(is_group), str(target), day)
                if self._day.get(key, 0) >= self.ACTIVE_PER_DAY:
                    return False, "active 1000/day quota", 0
                self._day[key] = self._day.get(key, 0) + 1
            self._minute.append(now)
            return True, "", seq


# ---------------------------------------------------------------- OneBot 垫片
class OneBotShim:
    """把官方通道包装成 qq_bot 认识的 OneBot v11 ``ws`` 对象。

    qq_bot 的发送路径都是 ``ws.send(json({"action":...,"echo":...}))``，
    这里把 send_group_msg / send_private_msg 翻译成官方发送 API，并用
    on_ack(echo, ok, err, data) 把 echo 回执塞回 qq_bot 的 _UPLOADS 机制。
    """

    official_shim = True

    def __init__(self, channel, is_group, group_openid="", user_openid="",
                 msg_id="", on_ack=None, log=None):
        self.channel = channel
        self.is_group = bool(is_group)
        self.group_openid = str(group_openid or "")
        self.user_openid = str(user_openid or "")
        self.msg_id = str(msg_id or "")
        self.on_ack = on_ack
        self.log = log or (lambda m: None)

    # qq_bot 里 _notify 也会直接调 send，而不是 _call
    def send(self, raw):
        try:
            obj = json.loads(raw) if isinstance(raw, (str, bytes)) else dict(raw or {})
        except Exception:
            return
        if not isinstance(obj, dict):
            return
        action = str(obj.get("action") or "")
        params = obj.get("params")
        params = params if isinstance(params, dict) else {}
        echo = obj.get("echo")
        ok, err, data = True, "", {}
        if action in ("send_group_msg", "send_private_msg", "send_msg"):
            if action == "send_group_msg":
                is_group = True
            elif action == "send_private_msg":
                is_group = False
            else:
                is_group = bool(params.get("group_id"))
            target = self.group_openid if is_group else self.user_openid
            content = _extract_message(params.get("message"))
            ok, err = self.channel.send_text(
                is_group=is_group, target=target, content=content,
                msg_id=self.msg_id or None)
        elif action == "get_status":
            data = {"online": True, "good": True, "app_enabled": True}
        elif action == "get_login_info":
            data = {"user_id": 0,
                    "nickname": getattr(self.channel, "bot_name", "") or "official-bot"}
        elif action == "get_version_info":
            data = {"app_name": "arkstar-official", "app_version": "1", "protocol_version": "v11"}
        else:
            ok, err = False, "official channel unsupported action: %s" % (action or "?")
        if not ok:
            self.log("official shim %s -> fail: %s" % (action, str(err)[:120]))
        if echo and callable(self.on_ack):
            try:
                self.on_ack(echo, bool(ok), str(err or ""), data if isinstance(data, dict) else {})
            except Exception as e:
                self.log("official ack failed: %s" % e)


def _extract_message(message):
    """OneBot message 可能是字符串或消息段数组；统一抽成纯文本（保留换行）。"""
    if isinstance(message, str):
        return message
    if not isinstance(message, (list, tuple)):
        return ""
    parts = []
    for seg in message:
        if not isinstance(seg, dict):
            continue
        typ = seg.get("type")
        data = seg.get("data") if isinstance(seg.get("data"), dict) else {}
        if typ == "text":
            parts.append(str(data.get("text") or ""))
        elif typ == "at":
            parts.append("@%s " % (data.get("qq") or ""))
    return "".join(parts)


# ---------------------------------------------------------------- 通道主体
class OfficialChannel:
    """官方 QQ 机器人通道：Token 刷新 + WS 长连接 + 事件回调 + 文本发送 + 配额 + 状态落盘。"""

    def __init__(self, cfg, on_message=None, log=None, status_path="", api_base=None,
                 token_url=None):
        self.cfg = normalize_cfg(cfg)
        if api_base:
            self.cfg["api_base"] = str(api_base).rstrip("/")
        if token_url:
            self.cfg["token_url"] = str(token_url)
        self.on_message = on_message or (lambda ev: None)
        self._log = log or (lambda m: None)
        self.status_path = status_path or ""
        self.bot_name = ""
        self.session_id = ""
        self._seq = 0
        self._token = ""
        self._token_exp = 0.0
        self._token_lock = threading.Lock()
        self._ws = None
        self._ws_lock = threading.Lock()
        self._hb_thread = None
        self._hb_stop = threading.Event()
        self._heartbeat_interval = 45.0
        self._last_hb_ack = 0.0
        self._stop = threading.Event()
        self._backoff_i = 0
        self._status_lock = threading.Lock()
        self._rate = RateLimiter()
        self.status = {
            "enabled": True,
            "configured": bool(self.cfg["app_id"] and self.cfg["client_secret"]),
            "connected": False,
            "bot_name": "",
            "last_error": "",
            "last_event_ts": 0,
            "sent": 0,
            "send_fail": 0,
            "msgs_in": 0,
            "started_ts": int(time.time()),
        }

    # ---------- 日志 / 状态 ----------
    def log(self, msg):
        try:
            self._log("[official] %s" % msg)
        except Exception:
            pass

    def _bump(self, key, n=1):
        with self._status_lock:
            try:
                self.status[key] = int(self.status.get(key) or 0) + n
            except Exception:
                self.status[key] = n

    def _publish(self, **kw):
        with self._status_lock:
            self.status.update(kw)
            self.status["ts"] = int(time.time())
            snapshot = dict(self.status)
        self._write_status(snapshot)

    def _write_status(self, snapshot=None):
        if not self.status_path:
            return
        try:
            if snapshot is None:
                with self._status_lock:
                    snapshot = dict(self.status)
            snapshot["ts"] = snapshot.get("ts") or int(time.time())
            tmp = self.status_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.status_path)
        except Exception as e:
            self.log("status write failed: %s" % e)

    def status_dict(self):
        with self._status_lock:
            d = dict(self.status)
        d["ts"] = int(time.time())
        d["bot_name"] = self.bot_name or d.get("bot_name") or ""
        return d

    # ---------- Token ----------
    def get_token(self, force=False):
        """取 access_token；7200s 有效，提前 60s 刷新。失败抛 RuntimeError。"""
        with self._token_lock:
            now = time.time()
            if (not force) and self._token and now < (self._token_exp - 60):
                return self._token
            body = {"appId": self.cfg["app_id"],
                    "clientSecret": self.cfg["client_secret"]}
            data = _http_json("POST", self.cfg["token_url"], body, timeout=20)
            token = str(data.get("access_token") or "")
            if not token:
                raise RuntimeError("getAppAccessToken failed: %s" % _err_text(data))
            try:
                expires = int(data.get("expires_in") or 7200)
            except Exception:
                expires = 7200
            self._token = token
            self._token_exp = time.time() + max(120, expires)
            self.log("token refreshed (expires_in=%ss)" % expires)
            return token

    def _drop_token(self):
        with self._token_lock:
            self._token = ""
            self._token_exp = 0.0

    def _api_call(self, method, path, body=None, timeout=20):
        """带自动换 token 的 API 调用；返回解析后的 dict。"""
        last = {}
        for attempt in (0, 1):
            token = self.get_token(force=(attempt == 1))
            data = _http_json(method, self.cfg["api_base"] + path, body,
                              token=token, timeout=timeout)
            last = data
            if data.get("_http_status") == 401:
                self._drop_token()
                continue
            return data
        return last

    # ---------- 发送 ----------
    def send_text(self, *, is_group, target, content, msg_id=None):
        """发一条纯文本。返回 (ok, err)。配额/接口错误只返回失败，不抛异常。"""
        content = clean_text(content)
        target = str(target or "")
        if not content:
            return False, "empty content"
        if not target:
            return False, "missing target openid"
        ok, reason, seq = self._rate.take(bool(is_group), target, msg_id)
        if not ok:
            self.log("send blocked: %s (target=%s)" % (reason, _short(target)))
            self._bump("send_fail")
            self._publish(last_error="quota: %s" % reason)
            return False, reason
        body = {"content": content, "msg_type": 0}
        if msg_id:
            body["msg_id"] = str(msg_id)
            body["msg_seq"] = int(seq or 1)
        if is_group:
            path = "/v2/groups/%s/messages" % urllib.parse.quote(target, safe="")
        else:
            path = "/v2/users/%s/messages" % urllib.parse.quote(target, safe="")
        try:
            data = self._api_call("POST", path, body, timeout=20)
        except Exception as e:
            err = str(e)[:160]
            self.log("send error: %s" % err)
            self._bump("send_fail")
            self._publish(last_error="send: %s" % err)
            return False, err
        err = _err_text(data)
        if err:
            self.log("send rejected: %s (target=%s, msg_id=%s)"
                     % (err, _short(target), _short(str(msg_id or ""), 6)))
            self._bump("send_fail")
            self._publish(last_error="send: %s" % err)
            return False, err
        self._bump("sent")
        self.log("sent %d chars -> %s%s" % (len(content), "group " if is_group else "user ",
                                            _short(target)))
        return True, ""

    # ---------- WS ----------
    def _send_ws(self, payload):
        with self._ws_lock:
            ws = self._ws
        if ws is None:
            return False
        try:
            ws.send(json.dumps(payload, ensure_ascii=False))
            return True
        except Exception as e:
            self.log("ws send failed: %s" % e)
            return False

    def _close_ws(self):
        with self._ws_lock:
            ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def _on_ws_open(self, ws):
        self.log("WS connected, waiting hello")

    def _on_ws_error(self, ws, error):
        self.log("WS error: %s" % error)

    def _on_ws_close(self, ws, code, msg):
        self._hb_stop.set()
        self._publish(connected=False)
        self.log("WS closed code=%s reason=%s" % (code, str(msg)[:120]))

    def _on_ws_message(self, ws, message):
        try:
            payload = json.loads(message)
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        op = payload.get("op")
        d = payload.get("d") if isinstance(payload.get("d"), dict) else {}
        if op == 10:  # Hello
            try:
                interval = float(d.get("heartbeat_interval") or 45000) / 1000.0
            except Exception:
                interval = 45.0
            self._heartbeat_interval = max(5.0, min(interval, 120.0))
            self.log("hello: heartbeat=%ss" % self._heartbeat_interval)
            self._send_identify()
            self._start_heartbeat()
        elif op == 11:  # Heartbeat ACK
            self._last_hb_ack = time.time()
        elif op == 1:   # Server asks heartbeat
            self._send_ws({"op": 1, "d": self._seq or 0})
        elif op == 7:   # Reconnect
            self.log("server requested reconnect (op7)")
            self._close_ws()
        elif op == 9:   # Invalid session
            self.log("invalid session (op9), will re-identify")
            self.session_id = ""
            self._seq = 0
            self._close_ws()
        elif op == 0:   # Dispatch
            self._dispatch(payload)

    def _send_identify(self):
        try:
            token = self.get_token()
        except Exception as e:
            self.log("identify delayed, token error: %s" % e)
            self._close_ws()
            return
        payload = {
            "op": 2,
            "d": {
                "token": "QQBot " + token,
                "intents": int(self.cfg["intents"]),
                "shard": [0, 1],
                "properties": {"$os": "android", "$browser": "arkstar",
                               "$device": "arkstar-host"},
            },
        }
        if self._send_ws(payload):
            self.log("identify sent (intents=%s)" % self.cfg["intents"])
        else:
            self._close_ws()

    def _start_heartbeat(self):
        self._hb_stop = threading.Event()
        stop = self._hb_stop

        def _loop():
            while not stop.wait(self._heartbeat_interval):
                if not self._send_ws({"op": 1, "d": self._seq or 0}):
                    break
                if self._last_hb_ack and (time.time() - self._last_hb_ack) > 180:
                    self.log("heartbeat ack timeout -> reconnect")
                    self._close_ws()
                    break
        th = threading.Thread(target=_loop, name="official-heartbeat", daemon=True)
        th.start()
        self._hb_thread = th

    def _dispatch(self, payload):
        t = str(payload.get("t") or "")
        d = payload.get("d") if isinstance(payload.get("d"), dict) else {}
        s = payload.get("s")
        if isinstance(s, int):
            self._seq = s
        if t == "READY":
            user = d.get("user") if isinstance(d.get("user"), dict) else {}
            self.bot_name = str(user.get("username") or "")
            self.session_id = str(d.get("session_id") or "")
            self._publish(connected=True, bot_name=self.bot_name, last_error="")
            self._backoff_i = 0
            self.log("READY bot=%s session=%s" % (self.bot_name,
                                                  _short(self.session_id, 6)))
            return
        if t == "RESUMED":
            self._publish(connected=True, last_error="")
            self.log("session resumed")
            return
        ev = parse_event(t, d)
        if ev is None:
            if t:
                self.log("event ignored: %s" % t)
            return
        self._bump("msgs_in")
        self._publish(last_event_ts=int(time.time()))
        self.log("event %s from %s: %s" % (
            t, _short(ev.get("member_openid") or ev.get("user_openid") or ""),
            (ev.get("content") or "")[:80]))
        try:
            self.on_message(ev)
        except Exception as e:
            self.log("event callback error: %s" % e)

    def _connect_once(self):
        if websocket is None:
            raise RuntimeError("websocket-client 未安装")
        gateway = self._api_call("GET", "/gateway", timeout=15)
        err = _err_text(gateway)
        url = str(gateway.get("url") or "")
        if err or not url:
            raise RuntimeError("GET /gateway failed: %s" % (err or "empty url"))
        self.log("gateway: %s" % url)
        token = self.get_token()
        app = websocket.WebSocketApp(
            url,
            header=["Authorization: QQBot " + token],
            on_open=self._on_ws_open,
            on_message=self._on_ws_message,
            on_error=self._on_ws_error,
            on_close=self._on_ws_close,
        )
        with self._ws_lock:
            self._ws = app
        try:
            app.run_forever(ping_interval=None)
        finally:
            self._hb_stop.set()
            with self._ws_lock:
                self._ws = None
            self._publish(connected=False)

    def run_forever(self):
        """后台线程入口：连接 → 断线指数退避重连，直到 stop()。"""
        self._stop.clear()
        if not (self.cfg["app_id"] and self.cfg["client_secret"]):
            self._publish(connected=False, last_error="app_id/client_secret 未配置")
            self.log("未配置 app_id/client_secret，通道空转（不连接）")
            while not self._stop.wait(60):
                pass
            return
        self._publish(connected=False)
        while not self._stop.is_set():
            try:
                self._connect_once()
            except Exception as e:
                self._publish(connected=False, last_error=str(e)[:200])
                self.log("connect failed: %s" % e)
            if self._stop.is_set():
                break
            base = [3, 5, 10, 20, 30, 60][min(self._backoff_i, 5)]
            self._backoff_i += 1
            delay = max(3, int(base * random.uniform(0.8, 1.0)))
            self.log("reconnect in %ss" % delay)
            self._stop.wait(delay)

    def stop(self):
        self._stop.set()
        self._close_ws()
        self._publish(connected=False)


def read_status(status_path):
    """读状态文件（WebUI 用）；文件不存在/损坏返回 {}。"""
    try:
        with open(status_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}
