#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""capability.py（能力桥宿主侧）+ WebUI 4 个 cap API 自测（本机跑，不需要手机）。

用法：
    D:\\py\\python.exe -X utf8 tools\\test_caps.py

覆盖：
  · 注册 -> 落盘 caps.json -> dispatch 拿到 reply（本地假框架 HTTP 桥）
  · 协议 v1 扩展上下文：sender/group/quote/attachments/bot 原样透传、
    缺省 {} / []、非法类型忽略；日志只记存在性不记内容
  · 优先级（默认 astrbot -> nonebot2 -> koishi -> yunzai + config 覆盖）
  · 失败降级（HTTP 500 / 连不上自动问下一个）
  · 超时降级（3s 默认，测试用 0.3s；慢桥超时后问下一个）
  · prefer 只问指定能力
  · unregister 后 dispatch 返回 ok:false（不抛异常）
  · 限流（每来源每分钟 60 次，测试用 3 次）
  · 重启后注册表保留 + stale 标记、坏 caps.json 不影响启动
  · needs 判断（需要 @ 的能力在没 @ 时跳过）
  · WebUI：GET /api/cap/registry、POST /api/cap/{register,unregister,dispatch}
  · 能力共享总开关：GET/POST /api/caps/config（只允许 enabled/priority/timeout）
    + 改完不重启热生效（qq_bot 按 config.json mtime 重读）
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIBOT = os.path.join(SRC, "aibot")

TMP = tempfile.mkdtemp(prefix="arkstar_caps_test_")
HOME = os.path.join(TMP, "home")
CAP_DIR = os.path.join(HOME, "aibot")
os.makedirs(CAP_DIR, exist_ok=True)
# webui / capability 都按这个根找 files/aibot（测试用临时目录，不碰源码数据）
os.environ["BOTAGENT_HOME_ROOT"] = HOME

sys.path.insert(0, AIBOT)

import capability as cap  # noqa: E402

PASS = 0
FAIL = 0
LOGS = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s  %s" % (name, str(detail)[:300]))


def path_of(name):
    return os.path.join(CAP_DIR, name)


def new_rt(tag, **kw):
    """每个小节用独立注册表文件，互不干扰。"""
    return cap.CapabilityRuntime(
        registry_path=path_of("caps_%s.json" % tag),
        log_path=path_of("caps_%s.log" % tag),
        config_path=kw.pop("config_path", path_of("config_%s.json" % tag)),
        logger=lambda m: LOGS.append(str(m)), **kw)


def mk_cap(framework, name="dispatch", **kw):
    d = {"id": "%s:%s" % (framework, name), "name": name,
         "title": "通用入口", "kind": "tool",
         "accepts": ["text"], "returns": ["text"], "needs": [],
         "enabled": True}
    d.update(kw)
    return d


class FakeBridge(object):
    """30 行假框架桥：POST /cap/dispatch -> {"reply": ...}。"""

    def __init__(self, reply="🎲 3", delay=0.0, status=200, body=None):
        self.reply = reply
        self.delay = delay
        self.status = status
        self.body = body
        self.calls = []
        bridge = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                try:
                    body = json.loads(raw.decode("utf-8") or "{}")
                except Exception:
                    body = {}
                bridge.calls.append({"path": self.path, "body": body})
                if bridge.delay:
                    time.sleep(bridge.delay)
                if bridge.status != 200:
                    self.send_response(bridge.status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                out = (bridge.body if bridge.body is not None
                       else {"ok": True, "reply": bridge.reply})
                data = json.dumps(out, ensure_ascii=False).encode("utf-8")
                try:
                    self.send_response(200)
                    self.send_header("Content-Type",
                                     "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except Exception:
                    pass        # 宿主已超时断开，正常现象

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


BRIDGES = []


def bridge(**kw):
    b = FakeBridge(**kw)
    BRIDGES.append(b)
    return b


# ---------------------------------------------------------------------------
# 1. 注册 / 落盘 / 分发（协议第 2、3 节形状）
# ---------------------------------------------------------------------------
b1 = bridge(reply="🎲 3")
rt1 = new_rt("basic")
r = rt1.register("koishi", [mk_cap("koishi")], endpoint=b1.url)
check("register ok=True", r.get("ok") is True, r)
check("register 返回 count=1", r.get("count") == 1, r)
check("register 落盘成功", r.get("persisted") is True, r)
check("caps.json 已生成", os.path.exists(path_of("caps_basic.json")),
      path_of("caps_basic.json"))
with open(path_of("caps_basic.json"), "r", encoding="utf-8") as f:
    reg = json.load(f)
check("caps.json 结构 frameworks.koishi.caps[0].id",
      reg.get("frameworks", {}).get("koishi", {}).get("caps", [{}])[0]
      .get("id") == "koishi:dispatch", reg)
check("caps.json 记录 endpoint",
      reg.get("frameworks", {}).get("koishi", {}).get("endpoint") == b1.url, reg)

caps = rt1.list_caps()
check("list_caps 长度 1", len(caps) == 1, caps)
one = caps[0] if caps else {}
check("capability 字段严格符合协议第 2 节",
      set(one) == {"id", "framework", "name", "title", "kind", "accepts",
                   "returns", "needs", "enabled"}, sorted(one))
check("capability 内容正确",
      one.get("id") == "koishi:dispatch" and one.get("framework") == "koishi"
      and one.get("kind") == "tool" and one.get("enabled") is True, one)

d = rt1.dispatch("echo 测试", user_id=123, group_id=0,
                 is_group=False, at_me=True)
check("dispatch 命中 ok=True", d.get("ok") is True, d)
check("dispatch handled_by=koishi:dispatch",
      d.get("handled_by") == "koishi:dispatch", d)
check("dispatch via=koishi", d.get("via") == "koishi", d)
check("dispatch 拿到 reply", d.get("reply") == "🎲 3", d)
check("假桥收到 1 次请求", len(b1.calls) == 1, b1.calls)
call = b1.calls[0] if b1.calls else {}
check("桥请求路径=/cap/dispatch", call.get("path") == "/cap/dispatch", call)
body = call.get("body") or {}
check("桥能收到 text/user_id/is_group/at_me",
      body.get("text") == "echo 测试" and body.get("user_id") == 123
      and body.get("is_group") is False and body.get("at_me") is True, body)
check("桥能收到 capability=koishi:dispatch",
      body.get("capability") == "koishi:dispatch", body)
check("caps.log 记录了命中", os.path.exists(path_of("caps_basic.log"))
      and "dispatch hit cap=koishi:dispatch via=koishi"
      in open(path_of("caps_basic.log"), encoding="utf-8").read(),
      path_of("caps_basic.log"))

# endpoint 直接带 /cap/dispatch 也要能用
rt1.register("koishi", [mk_cap("koishi")], endpoint=b1.url + "/cap/dispatch")
d = rt1.dispatch("第二次", user_id=124)
check("endpoint 带 /cap/dispatch 也能命中", d.get("ok") is True, d)
check("带路径 endpoint 路径不变",
      (b1.calls[-1].get("path") if b1.calls else "") == "/cap/dispatch",
      b1.calls[-1] if b1.calls else None)

# ---------------------------------------------------------------------------
# 1b. 协议 v1：扩展上下文（sender/group/quote/attachments/bot）原样透传
# ---------------------------------------------------------------------------
b_v1 = bridge(reply="v1-reply")
rt_v1 = new_rt("v1")
rt_v1.register("koishi", [mk_cap("koishi")], endpoint=b_v1.url)

# 不带 v1 字段：桥收到的仍是空对象/空数组（v0 桥不受影响）
d = rt_v1.dispatch("v1 默认", user_id=7001)
check("v1：不带扩展上下文也能命中", d.get("ok") is True, d)
body_v1 = (b_v1.calls[0].get("body") if b_v1.calls else {}) or {}
check("v1：桥收到缺省空对象/空数组",
      body_v1.get("sender") == {} and body_v1.get("group") == {}
      and body_v1.get("quote") == {} and body_v1.get("attachments") == []
      and body_v1.get("bot") == {}, body_v1)

sender = {"name": "张三", "role": "admin"}
group = {"name": "测试群", "member_count": 42}
quote = {"text": "被引用的内容", "user_id": 123}
attachments = [{"kind": "image", "media_id": "m_xxx",
                "url": "http://127.0.0.1:1/a.png"}]
bot = {"self_id": 999, "nickname": "机器人"}
d = rt_v1.dispatch("v1 全量", user_id=7002, sender=sender, group=group,
                   quote=quote, attachments=attachments, bot=bot)
check("v1：带扩展上下文能命中", d.get("ok") is True, d)
body_v1 = (b_v1.calls[-1].get("body") if b_v1.calls else {}) or {}
check("v1：sender/group/quote/attachments/bot 原样透传给桥",
      body_v1.get("sender") == sender and body_v1.get("group") == group
      and body_v1.get("quote") == quote
      and body_v1.get("attachments") == attachments
      and body_v1.get("bot") == bot, body_v1)
check("v1：v0 字段仍然齐全",
      body_v1.get("text") == "v1 全量" and body_v1.get("user_id") == 7002
      and body_v1.get("capability") == "koishi:dispatch", body_v1)

# 非法类型 / 非法取值：只丢字段，不影响分发（webui 也不会 500）
d = rt_v1.dispatch("v1 脏数据", user_id=7003, sender="不是对象", group=123,
                   quote=[], attachments={"kind": "image"}, bot="机器人")
check("v1：非法类型被忽略且仍命中（不抛异常）", d.get("ok") is True, d)
body_v1 = (b_v1.calls[-1].get("body") if b_v1.calls else {}) or {}
check("v1：非法类型字段按缺省空值透传",
      body_v1.get("sender") == {} and body_v1.get("group") == {}
      and body_v1.get("quote") == {} and body_v1.get("attachments") == []
      and body_v1.get("bot") == {}, body_v1)

d = rt_v1.dispatch("v1 子字段", user_id=7004,
                   sender={"name": "李四", "role": "root"},
                   group={"name": "群", "member_count": "42"},
                   quote={"text": "引用", "user_id": "123"},
                   attachments=[{"kind": "video", "media_id": "m-bad"},
                                {"kind": "audio", "media_id": "m-ok"}])
check("v1：子字段非法值被丢弃 / 合法值保留（仍命中）",
      d.get("ok") is True, d)
body_v1 = (b_v1.calls[-1].get("body") if b_v1.calls else {}) or {}
check("v1：未知 role 丢弃、数字字符串转整数、未知附件类型丢弃",
      body_v1.get("sender") == {"name": "李四"}
      and body_v1.get("group") == {"name": "群", "member_count": 42}
      and body_v1.get("quote") == {"text": "引用", "user_id": 123}
      and body_v1.get("attachments") == [{"kind": "audio", "media_id": "m-ok"}],
      body_v1)

log_v1 = open(path_of("caps_v1.log"), encoding="utf-8").read()
check("v1：日志摘要记录字段存在性与附件数（不记内容全文）",
      "ctx=sender,group,quote,bot,att=1" in log_v1
      and "被引用的内容" not in log_v1, log_v1[-400:])

# ---------------------------------------------------------------------------
# 2. 优先级 + 失败降级
# ---------------------------------------------------------------------------
b_bad = bridge(status=500)
b_nb = bridge(reply="nb-get")
b_k = bridge(reply="koishi-get")
rt2 = new_rt("prio")
rt2.register("astrbot", [mk_cap("astrbot")], endpoint=b_bad.url)
rt2.register("nonebot2", [mk_cap("nonebot2")], endpoint=b_nb.url)
rt2.register("koishi", [mk_cap("koishi")], endpoint=b_k.url)
check("注册表按默认优先级排序",
      [c["id"] for c in rt2.list_caps()]
      == ["astrbot:dispatch", "nonebot2:dispatch", "koishi:dispatch"],
      [c["id"] for c in rt2.list_caps()])
d = rt2.dispatch("hello", user_id=2001)
check("astrbot 500 自动降级到 nonebot2",
      d.get("ok") is True and d.get("handled_by") == "nonebot2:dispatch"
      and d.get("reply") == "nb-get", d)
check("降级时 astrbot 被问过", len(b_bad.calls) == 1, b_bad.calls)
check("降级命中后 koishi 没被问", len(b_k.calls) == 0, b_k.calls)
check("失败也写日志（谁/错误）",
      "dispatch fail cap=astrbot:dispatch" in
      open(path_of("caps_prio.log"), encoding="utf-8").read())

# 连不上（端口已关）也要降级
b_closed = bridge()
closed_url = b_closed.url
b_closed.close()
rt2b = new_rt("closed")
rt2b.register("astrbot", [mk_cap("astrbot")], endpoint=closed_url)
rt2b.register("koishi", [mk_cap("koishi")], endpoint=b_k.url)
d = rt2b.dispatch("hi", user_id=2002)
check("连不上自动问下一个", d.get("ok") is True
      and d.get("handled_by") == "koishi:dispatch", d)

# ---------------------------------------------------------------------------
# 3. prefer：只问指定能力
# ---------------------------------------------------------------------------
before_k = len(b_k.calls)
d = rt2.dispatch("hello", user_id=2003, prefer="astrbot:dispatch")
check("prefer 只问指定能力（它 500 -> 不命中，不降级）",
      d.get("ok") is False and d.get("error") == "没有能力命中", d)
check("prefer 失败时其它框架没被问", len(b_k.calls) == before_k, b_k.calls)
d = rt2.dispatch("hello", user_id=2003, prefer="koishi:dispatch")
check("prefer 指定 koishi 命中",
      d.get("ok") is True and d.get("handled_by") == "koishi:dispatch", d)
d = rt2.dispatch("hello", user_id=2003, prefer="koishi")
check("prefer 可以只给框架名（koishi）",
      d.get("ok") is True and d.get("via") == "koishi", d)
d = rt2.dispatch("hello", user_id=2003, prefer="nope:dispatch")
check("prefer 未注册 -> ok:false", d.get("ok") is False, d)

# ---------------------------------------------------------------------------
# 4. 超时降级
# ---------------------------------------------------------------------------
b_slow = bridge(reply="slow", delay=1.5)
b_fast = bridge(reply="fast")
rt4 = new_rt("timeout", timeout=0.3)
rt4.register("astrbot", [mk_cap("astrbot")], endpoint=b_slow.url)
rt4.register("koishi", [mk_cap("koishi")], endpoint=b_fast.url)
t0 = time.monotonic()
d = rt4.dispatch("慢桥测试", user_id=3001)
elapsed = time.monotonic() - t0
check("超时后降级到下一个", d.get("ok") is True
      and d.get("handled_by") == "koishi:dispatch"
      and d.get("reply") == "fast", d)
check("超时没有拖满慢桥（<1.2s）", elapsed < 1.2, elapsed)
log_txt = open(path_of("caps_timeout.log"), encoding="utf-8").read()
check("超时错误写日志", "dispatch fail cap=astrbot:dispatch" in log_txt, log_txt[-300:])

# ---------------------------------------------------------------------------
# 5. unregister / 全失败 / 非法输入（结构化返回，不抛异常）
# ---------------------------------------------------------------------------
rt5 = new_rt("unreg")
rt5.register("koishi", [mk_cap("koishi")], endpoint=b_k.url)
r = rt5.unregister("koishi")
check("unregister ok=True removed=True",
      r.get("ok") is True and r.get("removed") is True, r)
check("unregister 后 registry 为空", rt5.list_caps() == [], rt5.list_caps())
d = rt5.dispatch("还有吗", user_id=4001)
check("unregister 后 dispatch 返回 ok:false 且不抛异常",
      d.get("ok") is False and d.get("error") == "没有能力命中", d)
r = rt5.unregister("koishi")
check("重复 unregister 幂等", r.get("ok") is True and r.get("removed") is False, r)

check("非法框架名结构化报错",
      rt5.register("Bad Name", [], endpoint=b_k.url).get("ok") is False)
check("caps 不是数组结构化报错",
      rt5.register("koishi", "not-list", endpoint=b_k.url).get("ok") is False)
check("非法 endpoint 结构化报错",
      rt5.register("koishi", [], endpoint="ftp://x").get("ok") is False)
r = rt5.register("koishi", [mk_cap("koishi", name="中文")], endpoint=b_k.url)
check("非法能力 id 结构化报错", r.get("ok") is False and r.get("errors"), r)
d = rt5.dispatch("", user_id=4002)
check("空文本 ok:false", d.get("ok") is False, d)
d = rt5.dispatch("x" * 2001, user_id=4002)
check("超长文本 ok:false", d.get("ok") is False and "过长" in d.get("error", ""), d)

# needs：需要 @ 的能力，没 @ 时跳过
b_at = bridge(reply="at-only")
rt5b = new_rt("needs")
rt5b.register("yunzai", [mk_cap("yunzai", needs=["@"])], endpoint=b_at.url)
d = rt5b.dispatch("没at我", user_id=4003, is_group=True, at_me=False)
check("needs=[@] 且 at_me=False -> 跳过（不命中、不请求）",
      d.get("ok") is False and len(b_at.calls) == 0, (d, b_at.calls))
d = rt5b.dispatch("at我了", user_id=4003, is_group=True, at_me=True)
check("needs=[@] 且 at_me=True -> 命中", d.get("ok") is True, d)

# ---------------------------------------------------------------------------
# 6. 限流（每来源每分钟，默认 60）
# ---------------------------------------------------------------------------
b6 = bridge(reply="rl")
rt6 = new_rt("rate", rate_limit=3, rate_window=60.0)
rt6.register("koishi", [mk_cap("koishi")], endpoint=b6.url)
oks = [rt6.dispatch("限流测试", user_id=5001).get("ok") for _ in range(3)]
check("限流前 3 次都命中", oks == [True, True, True], oks)
d = rt6.dispatch("限流测试", user_id=5001)
check("第 4 次被限流（结构化，不抛异常）",
      d.get("ok") is False and d.get("rate_limited") is True, d)
check("限流档位写日志",
      "rate_limited" in open(path_of("caps_rate.log"), encoding="utf-8").read())
d = rt6.dispatch("限流测试", user_id=5002)
check("限流按来源区分（另一个用户不受影响）", d.get("ok") is True, d)
check("默认限流值=60", cap.DEFAULT_RATE_LIMIT == 60, cap.DEFAULT_RATE_LIMIT)
check("默认运行时读到的限流=60", new_rt("rate_default")._rate_limit() == 60)

# ---------------------------------------------------------------------------
# 7. config caps.priority 覆盖 + 重启保留/stale + 坏文件
# ---------------------------------------------------------------------------
cfg7 = path_of("config_prio.json")
with open(cfg7, "w", encoding="utf-8") as f:
    json.dump({"caps": {"enabled": False,
                        "priority": ["koishi", "astrbot"]}}, f, ensure_ascii=False)
b7k = bridge(reply="k")
b7a = bridge(reply="a")
rt7 = new_rt("cfg", config_path=cfg7)
rt7.register("astrbot", [mk_cap("astrbot")], endpoint=b7a.url)
rt7.register("koishi", [mk_cap("koishi")], endpoint=b7k.url)
check("config caps.priority 生效（koishi 排最前）",
      [c["id"] for c in rt7.list_caps()]
      == ["koishi:dispatch", "astrbot:dispatch"],
      [c["id"] for c in rt7.list_caps()])
d = rt7.dispatch("priority", user_id=6001)
check("按 config 优先级命中 koishi", d.get("via") == "koishi", d)

# 模拟宿主重启：新 Runtime 读同一份 caps.json -> 能力还在、标记 stale
rt8 = new_rt("cfg", config_path=cfg7)
caps8 = rt8.list_caps()
check("重启后注册表保留（2 个能力）", len(caps8) == 2, caps8)
info8 = {x["framework"]: x for x in rt8.registry_info()}
check("重启后框架标记 stale",
      info8.get("koishi", {}).get("stale") is True
      and info8.get("astrbot", {}).get("stale") is True, info8)
d = rt8.dispatch("重启后", user_id=6002)
check("stale 框架仍会尝试（能命中）", d.get("ok") is True, d)
info8 = {x["framework"]: x for x in rt8.registry_info()}
check("命中后 stale 清除", info8.get("koishi", {}).get("stale") is False, info8)

# 跨进程语义：另一个 runtime（模拟 webui 进程）unregister，本 runtime 靠
# caps.json mtime 只读同步就能刷掉（qq_bot 进程就是这样拿注册表的）
rt7.unregister("astrbot")
time.sleep(1.05)     # 超过 SYNC_INTERVAL=1s
ids_after = [c["id"] for c in rt8.list_caps()]
check("跨 runtime 同步：unregister 后本进程也能刷掉",
      ids_after == ["koishi:dispatch"], ids_after)

bad_path = path_of("caps_bad.json")
with open(bad_path, "w", encoding="utf-8") as f:
    f.write("{ 这不是 JSON")
rt_bad = cap.CapabilityRuntime(registry_path=bad_path,
                               log_path=path_of("caps_bad.log"),
                               config_path=path_of("config_bad.json"),
                               logger=lambda m: LOGS.append(str(m)))
check("坏 caps.json 不影响启动（从空注册表开始）", rt_bad.list_caps() == [],
      rt_bad.list_caps())
r = rt_bad.register("koishi", [mk_cap("koishi")], endpoint=b6.url)
check("坏文件后还能正常注册", r.get("ok") is True, r)

# ---------------------------------------------------------------------------
# 8. WebUI 4 个 API（协议第 3 节形状）
# ---------------------------------------------------------------------------
import webui  # noqa: E402

b8 = bridge(reply="api-reply")
SERVER = webui.ThreadedHTTPServer(("127.0.0.1", 0), webui.Handler)
PORT = SERVER.server_address[1]
threading.Thread(target=SERVER.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % PORT


def request(path, method="GET", body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(BASE + path, data=data, headers=headers,
                                 method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


try:
    d = request("/api/cap/register", "POST", {
        "framework": "koishi",
        "caps": [{"id": "koishi:dispatch", "name": "dispatch",
                  "title": "通用入口", "kind": "tool",
                  "accepts": ["text"], "returns": ["text"],
                  "needs": [], "enabled": True}],
        "endpoint": b8.url,
    })
    check("POST /api/cap/register ok=True", d.get("ok") is True, d)

    d = request("/api/cap/registry")
    check("GET /api/cap/registry ok=True", d.get("ok") is True, d)
    caps = d.get("caps") or []
    check("registry 能看到 koishi:dispatch",
          len(caps) == 1 and caps[0].get("id") == "koishi:dispatch", caps)
    check("registry capability 形状正确",
          caps and set(caps[0]) == {"id", "framework", "name", "title", "kind",
                                    "accepts", "returns", "needs", "enabled"},
          caps)

    d = request("/api/cap/dispatch", "POST", {
        "text": "echo 测试", "user_id": 123, "group_id": 0,
        "is_group": False, "at_me": True, "prefer": "koishi:dispatch",
    })
    check("POST /api/cap/dispatch ok=True", d.get("ok") is True, d)
    check("dispatch 响应形状 ok/handled_by/reply/via",
          d.get("handled_by") == "koishi:dispatch"
          and d.get("reply") == "api-reply" and d.get("via") == "koishi", d)
    check("API dispatch 也走假桥", len(b8.calls) == 1, b8.calls)
    check("API dispatch 的桥请求带 capability",
          (b8.calls[0].get("body") or {}).get("capability") == "koishi:dispatch",
          b8.calls)

    # 协议 v1：WebUI 解析扩展上下文并透传；非法类型整字段忽略、不 500
    _v1 = {"sender": {"name": "张三", "role": "member"},
           "group": {"name": "测试群", "member_count": 42},
           "quote": {"text": "被引用的内容", "user_id": 123},
           "attachments": [{"kind": "image", "media_id": "m_api"}],
           "bot": {"self_id": 999, "nickname": "机器人"}}
    d = request("/api/cap/dispatch", "POST", dict(
        {"text": "v1 api", "user_id": 125, "prefer": "koishi:dispatch"}, **_v1))
    check("v1 API：带扩展上下文命中", d.get("ok") is True, d)
    body = (b8.calls[-1].get("body") if b8.calls else {}) or {}
    check("v1 API：扩展上下文透传到桥",
          all(body.get(k) == v for k, v in _v1.items()), body)
    d = request("/api/cap/dispatch", "POST", {
        "text": "v1 api dirty", "user_id": 126, "prefer": "koishi:dispatch",
        "sender": "不是对象", "group": 123, "quote": [],
        "attachments": {"kind": "image"}, "bot": ["x"],
    })
    check("v1 API：非法类型字段被忽略且不 500", d.get("ok") is True, d)
    body = (b8.calls[-1].get("body") if b8.calls else {}) or {}
    check("v1 API：非法类型字段按缺省空值透传",
          body.get("sender") == {} and body.get("group") == {}
          and body.get("quote") == {} and body.get("attachments") == []
          and body.get("bot") == {}, body)

    d = request("/api/cap/unregister", "POST", {"framework": "koishi"})
    check("POST /api/cap/unregister ok=True", d.get("ok") is True, d)
    d = request("/api/cap/registry")
    check("unregister 后 registry 为空", d.get("caps") == [], d)
    d = request("/api/cap/dispatch", "POST", {"text": "还有吗", "user_id": 123})
    check("unregister 后 dispatch 返回 ok:false（不报错）",
          d.get("ok") is False and d.get("error") == "没有能力命中", d)

    d = request("/api/cap/register", "POST", {"framework": "koishi",
                                              "caps": "not-list",
                                              "endpoint": b8.url})
    check("register 非法 caps 返回结构化错误", d.get("ok") is False, d)
    d = request("/api/cap/dispatch", "POST", {})
    check("dispatch 空 body 返回结构化错误", d.get("ok") is False, d)
    d = request("/api/cap/unregister", "POST", {"framework": "yunzai"})
    check("unregister 未知框架幂等 ok=True",
          d.get("ok") is True and d.get("removed") is False, d)
finally:
    SERVER.shutdown()
    try:
        SERVER.server_close()
    except Exception:
        pass

# ---------------------------------------------------------------------------
# 9. 内置机器人接入（qq_bot.py）：技能之后、模型之前；caps.enabled 默认关
# ---------------------------------------------------------------------------
import inspect  # noqa: E402
import qq_bot as qb  # noqa: E402

src_proc = inspect.getsource(qb._process_one)
src_chain = inspect.getsource(qb.agent_reply)
i_skill = src_chain.find("_skill_reply(")
i_caps = src_chain.find("_caps_reply(")
i_model = src_chain.find("_agent_model_reply(")
check("_process_one 走共用 agent_reply 链路", "agent_reply(" in src_proc)
check("agent_reply 里技能 -> 能力路由 -> 模型",
      i_skill > 0 and i_caps > 0 and i_model > 0
      and i_skill < i_caps < i_model, (i_skill, i_caps, i_model))
check("caps 默认关（没有 config 时 _caps_enabled=False）",
      qb._BOT_CFG.get("caps") is None and qb._caps_enabled() is False,
      qb._BOT_CFG)

# 队列里带 at_me（能力桥判断能不能转投需要）
qb._in_quiet_hours = lambda hour=None: False
qb.OWNER_UID = 424242
qb.ALLOWED_PRIVATE_UIDS = {10001}
qb.ALLOWED_GROUPS = {555}
qb.BOT_UIN = 999
qb.WATCH_GROUP = 0
qb._Q.queue.clear()
_ws = type("_WS", (), {"send": lambda self, *a, **k: None})()
qb.on_message(_ws, json.dumps({"post_type": "message",
                               "message_type": "private",
                               "user_id": 10001,
                               "raw_message": "echo 测试",
                               "message": []}, ensure_ascii=False))
item = qb._Q.get_nowait() if qb._Q.qsize() else {}
check("私聊入队项 at_me=True", item.get("at_me") is True, item)
qb._Q.queue.clear()
qb.on_message(_ws, json.dumps({"post_type": "message",
                               "message_type": "group",
                               "group_id": 555, "user_id": 10002,
                               "self_id": 999,
                               "raw_message": "[CQ:at,qq=999] 骰子",
                               "message": []}, ensure_ascii=False))
item = qb._Q.get_nowait() if qb._Q.qsize() else {}
check("群聊 @ 机器人入队项 at_me=True", item.get("at_me") is True, item)
qb._Q.queue.clear()

# caps.enabled=true 时，能力路由命中就回复并 return（这里直接测分发函数）
b9 = bridge(reply="qq-caps-reply")
rt9 = new_rt("qqbot")
rt9.register("koishi", [mk_cap("koishi")], endpoint=b9.url)
QQ_REPLIES = []


def _fake_qq_reply(ws, mtype, uid, group_id, text):
    QQ_REPLIES.append({"mtype": mtype, "uid": uid,
                       "group_id": group_id, "text": text})
    return True


qb._reply = _fake_qq_reply
qb._BOT_CFG = {"caps": {"enabled": True}}
qb._CAPS_RT["tried"] = True
qb._CAPS_RT["rt"] = rt9
handled = qb._caps_dispatch(None, "private", 10001, None, "echo 测试", True)
check("qq_bot：caps.enabled=true 命中并回复",
      handled is True and len(QQ_REPLIES) == 1
      and QQ_REPLIES[0]["text"] == "qq-caps-reply", QQ_REPLIES)
rt9.unregister("koishi")
handled = qb._caps_dispatch(None, "private", 10001, None, "没注册的能力", True)
check("qq_bot：没命中返回 False（继续走模型）", handled is False, handled)

# 端到端：_process_one（真实挂载点）技能没命中 -> 能力命中 -> 直接回复 return
rt9.register("koishi", [mk_cap("koishi")], endpoint=b9.url)
QQ_REPLIES.clear()
qb._BOT_CFG = {"caps": {"enabled": True}}
qb._CAPS_RT["tried"] = True
qb._CAPS_RT["rt"] = rt9
qb._process_one({"ws": _ws, "uid": 10001, "mtype": "private",
                 "raw": "/echo 测试", "group_id": None,
                 "watched": False, "at_me": True})
check("_process_one 端到端：技能未命中 -> 能力路由命中（命令消息）-> 直接回复",
      len(QQ_REPLIES) == 1
      and QQ_REPLIES[0]["text"] == "qq-caps-reply", QQ_REPLIES)
# exp.4：能力分发只处理命令消息（agent_reply 里先过 caps_dispatch_allowed 门禁）
check("agent_reply 能力分发前有命令前缀门禁",
      "caps_dispatch_allowed(" in src_chain)
qb._BOT_CFG = {"caps": {"enabled": False}}
qb._CAPS_RT["tried"] = False
qb._CAPS_RT["rt"] = None
check("qq_bot：caps.enabled=false 时不调用能力路由",
      qb._caps_dispatch(None, "private", 10001, None, "echo 测试", True) is False)
qb._BOT_CFG = {}

# ---------------------------------------------------------------------------
# 10. 能力共享总开关 API（GET/POST /api/caps/config）+ 改完不用重启
# ---------------------------------------------------------------------------
cfg_path = os.path.join(CAP_DIR, "config.json")
if os.path.exists(cfg_path):
    os.remove(cfg_path)

SERVER2 = webui.ThreadedHTTPServer(("127.0.0.1", 0), webui.Handler)
PORT2 = SERVER2.server_address[1]
threading.Thread(target=SERVER2.serve_forever, daemon=True).start()
BASE2 = "http://127.0.0.1:%d" % PORT2


def request2(path, method="GET", body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(BASE2 + path, data=data, headers=headers,
                                 method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


try:
    d = request2("/api/caps/config")
    check("GET /api/caps/config 默认值",
          d.get("ok") is True and d.get("enabled") is False
          and d.get("priority") == cap.DEFAULT_PRIORITY
          and d.get("timeout") == cap.DEFAULT_TIMEOUT, d)

    d = request2("/api/caps/config", "POST",
                 {"enabled": True, "priority": ["koishi", "astrbot"],
                  "timeout": 3})
    check("POST /api/caps/config ok=True", d.get("ok") is True, d)
    with open(cfg_path, encoding="utf-8") as f:
        written = json.load(f)
    check("写入 config.json 的 caps 段",
          written.get("caps") == {"enabled": True,
                                  "priority": ["koishi", "astrbot"],
                                  "timeout": 3}, written.get("caps"))
    d = request2("/api/caps/config")
    check("GET 反映新值", d.get("enabled") is True
          and d.get("priority") == ["koishi", "astrbot"]
          and d.get("timeout") == 3, d)

    # 热生效：qq_bot / 能力路由都不重启，按 config.json mtime 重读
    check("qq_bot 无需重启读到 enabled=true", qb._caps_enabled() is True)
    rt_live = cap.get_runtime()
    check("能力路由 timeout 热生效（3s）", rt_live._timeout() == 3.0,
          rt_live._timeout())
    check("能力路由 priority 热生效", rt_live.priority() == ["koishi", "astrbot"],
          rt_live.priority())

    qb._CAPS_RT["tried"] = True
    qb._CAPS_RT["rt"] = rt9
    QQ_REPLIES.clear()
    check("打开开关后 qq_bot 立即分发命中",
          qb._caps_dispatch(None, "private", 10001, None, "echo 测试", True)
          is True and len(QQ_REPLIES) == 1, QQ_REPLIES)

    d = request2("/api/caps/config", "POST", {"enabled": False})
    check("只改 enabled 时保留 priority/timeout",
          d.get("ok") is True and d.get("enabled") is False
          and d.get("priority") == ["koishi", "astrbot"]
          and d.get("timeout") == 3, d)
    check("关闭开关后 qq_bot 无需重启立即停用",
          qb._caps_dispatch(None, "private", 10001, None, "echo 测试", True)
          is False)

    for bad in ({"foo": 1}, {"priority": "koishi"}, {"timeout": 999},
                {"enabled": "yes"}, {"priority": []}):
        d = request2("/api/caps/config", "POST", bad)
        check("非法配置被拒绝 %s" % str(bad)[:20], d.get("ok") is False, d)
    d = request2("/api/caps/config", "POST", {"enabled": False})
    check("收尾恢复关闭", d.get("ok") is True and d.get("enabled") is False, d)
finally:
    SERVER2.shutdown()
    try:
        SERVER2.server_close()
    except Exception:
        pass

# ---------------------------------------------------------------------------
# 收尾
# ---------------------------------------------------------------------------
for b in BRIDGES:
    b.close()
shutil.rmtree(TMP, ignore_errors=True)

print("\n" + "=" * 60)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
