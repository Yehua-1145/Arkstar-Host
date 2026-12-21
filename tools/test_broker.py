#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""plugin_broker.py（插件中间人）+ WebUI 4 个 broker API + qq_bot 接入自测。

用法：
    D:\\py\\python.exe -X utf8 tools\\test_broker.py

覆盖：
  · 配置默认值（enabled=false / 三节点链 / 3s / 3 次 / 60s）与非法更新校验
  · 协议 v1 扩展上下文：dispatch/test 透传 sender/group/quote/attachments/bot
    给 astrbot 桥、缺省 {} / []、非法类型忽略；审计只记存在性
  · 链路顺序 + 降级（astrbot HTTP 500 / 连不上 / 超时 -> host_caps -> skills）
  · 全失败返回结构化 {"ok": false, "error": "所有节点失败"}
  · 熔断：连续 failure_threshold 次失败后跳过（skipped）、冷却后半开恢复、
    成功清零；熔断状态落盘 broker_state.json 且能被另一个进程实例读到
  · 审计 broker.log：文本摘要截断 100 字、换行压平、各节点结果/耗时/降级原因
  · 配置热更新：chain / timeout / enabled 改完不重启立即生效
  · 与真实 capability / skills 集成（本地假桥 + 内置 dice 技能，
    skills 节点 dry-run：只匹配执行、不写 skills_data/_state.json）
  · 节点异常/坏输入不抛异常（全部结构化返回）
  · WebUI：GET /api/broker/status、POST /api/broker/{config,dispatch,test}
  · qq_bot 接入：技能 -> broker -> 旧能力路由 -> 模型的顺序；broker 关闭时
    旧 caps 路径照常工作
"""

import inspect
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
SKILLS_SRC = os.path.join(AIBOT, "skills")

TMP = tempfile.mkdtemp(prefix="arkstar_broker_test_")
HOME = os.path.join(TMP, "home")
AIDIR = os.path.join(HOME, "aibot")
os.makedirs(os.path.join(AIDIR, "skills"), exist_ok=True)
# 真实技能数据：内置骰子（skills 节点集成测试用）
for _name in ("dice.skill.json", "reminder.skill.json"):
    shutil.copy2(os.path.join(SKILLS_SRC, _name),
                 os.path.join(AIDIR, "skills", _name))
# plugin_broker / capability / skills 都按这个根找 files/aibot
os.environ["BOTAGENT_HOME_ROOT"] = HOME

sys.path.insert(0, AIBOT)

import plugin_broker as pb  # noqa: E402

PASS = 0
FAIL = 0
LOGS = []
BRIDGES = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s  %s" % (name, str(detail)[:300]))


def path_of(name):
    return os.path.join(AIDIR, name)


CONFIG_MAIN = path_of("config.json")


def write_cfg(path, cfg):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def write_broker_cfg(path, broker, extra=None):
    """写一份 config.json（broker 段 + 可选其它段），保留已有其它字段。"""
    cfg = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
            if isinstance(old, dict):
                cfg = old
        except Exception:
            cfg = {}
    if extra:
        for key, value in extra.items():
            if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                merged = dict(cfg[key])
                merged.update(value)
                cfg[key] = merged
            else:
                cfg[key] = value
    cfg["broker"] = broker
    write_cfg(path, cfg)
    return cfg


def new_rt(tag, broker=None, extra=None, **kwargs):
    """每个小节独立 config/审计/熔断文件，互不干扰。"""
    cfg_path = path_of("config_%s.json" % tag)
    if broker is not None:
        write_broker_cfg(cfg_path, broker, extra)
    return pb.BrokerRuntime(
        config_path=cfg_path,
        log_path=path_of("broker_%s.log" % tag),
        state_path=path_of("state_%s.json" % tag),
        logger=lambda m: LOGS.append(str(m)),
        **kwargs)


def node_ok(reply="node-reply", handled_by="fake:id"):
    return lambda: {"ok": True, "reply": reply, "handled_by": handled_by}


def node_miss(error="没有命中"):
    return lambda: {"ok": False, "error": error}


class MockBridge(object):
    """本地假 AstrBot 能力桥：POST /cap/dispatch -> {"ok": true, "reply": ...}。"""

    def __init__(self, reply="astrbot-reply", delay=0.0, status=200, body=None):
        self.reply = reply
        self.delay = delay
        self.status = status
        self.body = body
        self.calls = []
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                try:
                    payload = json.loads(raw.decode("utf-8") or "{}")
                except Exception:
                    payload = {}
                bridge.calls.append({"path": self.path, "body": payload})
                if bridge.delay:
                    time.sleep(bridge.delay)
                if bridge.status != 200:
                    try:
                        self.send_response(bridge.status)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    except Exception:
                        pass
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
                    pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.url = "http://127.0.0.1:%d/cap/dispatch" % self.port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        BRIDGES.append(self)

    def close(self):
        try:
            self.httpd.shutdown()
        except Exception:
            pass
        try:
            self.httpd.server_close()
        except Exception:
            pass


# ===========================================================================
# 1. 配置：默认值 / 脏配置容错 / 更新校验
# ===========================================================================
view = pb.broker_config_view({})
check("默认配置 enabled=false", view.get("enabled") is False, view)
check("默认配置 chain 三节点", view.get("chain") == pb.DEFAULT_CHAIN, view)
check("默认配置 3s / 3 次 / 60s",
      view.get("timeout") == 3.0 and view.get("failure_threshold") == 3
      and view.get("cooldown") == 60.0, view)

dirty = pb.broker_config_view({"broker": {
    "enabled": True, "chain": ["skills", "bogus", "skills"],
    "timeout": 1.5, "failure_threshold": 2, "cooldown": 3}})
check("配置视图：脏字段容错（去重/丢未知/夹紧）",
      dirty == {"enabled": True, "chain": ["skills"], "timeout": 1.5,
                "failure_threshold": 2, "cooldown": 3.0}, dirty)

for bad in ({"foo": 1}, {"chain": "astrbot"}, {"chain": []},
            {"chain": ["nope"]}, {"chain": ["astrbot", "astrbot"]},
            {"timeout": 0.01}, {"timeout": 99}, {"failure_threshold": 0},
            {"failure_threshold": True}, {"cooldown": 0}, {"enabled": "yes"}):
    upd, err = pb.normalize_broker_config_update(bad)
    check("非法配置被拒绝 %s" % str(bad)[:26],
          upd is None and bool(err), err)

upd, err = pb.normalize_broker_config_update(
    {"enabled": True, "chain": ["skills", "astrbot"], "timeout": 2.5,
     "failure_threshold": 2, "cooldown": 0.5})
check("合法配置更新通过",
      err == "" and upd == {"enabled": True, "chain": ["skills", "astrbot"],
                            "timeout": 2.5, "failure_threshold": 2,
                            "cooldown": 0.5}, (upd, err))

# ===========================================================================
# 2. 默认关闭：不影响现有行为
# ===========================================================================
rt_off = new_rt("default_off", {})
res = rt_off.dispatch("你好")
check("默认关闭时 dispatch 结构化返回未启用",
      res.get("ok") is False and res.get("error") == "插件中间人未启用"
      and res.get("disabled") is True and res.get("chain") == [], res)
check("默认关闭时 status.enabled=False",
      rt_off.status().get("enabled") is False, rt_off.status())

# ===========================================================================
# 3. astrbot 节点成功
# ===========================================================================
bridge = MockBridge(reply="astrbot 收到")
rt = new_rt("astr_ok", {"enabled": True, "chain": list(pb.DEFAULT_CHAIN),
                        "timeout": 2}, astrbot_url=bridge.url)
res = rt.dispatch("你好呀", user_id=10001, group_id=555,
                  is_group=True, at_me=True)
check("astrbot 成功：ok/handled_by/via/reply",
      res.get("ok") is True and res.get("handled_by") == "astrbot"
      and res.get("via") == "astrbot:dispatch"
      and res.get("reply") == "astrbot 收到", res)
check("astrbot 成功不算降级", res.get("degraded") is False, res)
chain = res.get("chain") or []
check("chain 只到第一个命中节点",
      len(chain) == 1 and chain[0].get("node") == "astrbot"
      and chain[0].get("ok") is True and chain[0].get("ms") >= 0, chain)
check("假桥收到标准 dispatch payload",
      len(bridge.calls) == 1 and bridge.calls[0]["path"] == "/cap/dispatch"
      and bridge.calls[0]["body"].get("text") == "你好呀"
      and bridge.calls[0]["body"].get("user_id") == 10001
      and bridge.calls[0]["body"].get("group_id") == 555
      and bridge.calls[0]["body"].get("is_group") is True
      and bridge.calls[0]["body"].get("at_me") is True,
      bridge.calls)
check("v1：不带扩展上下文时桥收到空对象/空数组",
      bridge.calls[0]["body"].get("sender") == {}
      and bridge.calls[0]["body"].get("group") == {}
      and bridge.calls[0]["body"].get("quote") == {}
      and bridge.calls[0]["body"].get("attachments") == []
      and bridge.calls[0]["body"].get("bot") == {}, bridge.calls)

# 协议 v1：dispatch 把扩展上下文原样带给 astrbot 桥
_v1_sender = {"name": "张三", "role": "owner"}
_v1_group = {"name": "测试群", "member_count": 42}
_v1_quote = {"text": "被引用的内容", "user_id": 123}
_v1_atts = [{"kind": "image", "media_id": "m_xxx",
             "url": "http://127.0.0.1:1/a.png"}]
_v1_bot = {"self_id": 999, "nickname": "机器人"}
res = rt.dispatch("v1 转发", user_id=10002, group_id=555, is_group=True,
                  sender=_v1_sender, group=_v1_group, quote=_v1_quote,
                  attachments=_v1_atts, bot=_v1_bot)
check("v1：broker dispatch 带扩展上下文命中",
      res.get("ok") is True and res.get("handled_by") == "astrbot", res)
v1_body = bridge.calls[-1]["body"] if bridge.calls else {}
check("v1：sender/group/quote/attachments/bot 透传给 astrbot 桥",
      v1_body.get("sender") == _v1_sender
      and v1_body.get("group") == _v1_group
      and v1_body.get("quote") == _v1_quote
      and v1_body.get("attachments") == _v1_atts
      and v1_body.get("bot") == _v1_bot, v1_body)
check("v1：v0 字段仍然齐全（text/user_id/source）",
      v1_body.get("text") == "v1 转发" and v1_body.get("user_id") == 10002
      and v1_body.get("source") == "broker", v1_body)
res = rt.dispatch("v1 脏数据", user_id=10003, sender="不是对象", group=123,
                  quote=[], attachments={"kind": "image"}, bot=["x"])
check("v1：非法类型字段被忽略且仍命中（不抛异常）",
      res.get("ok") is True, res)
v1_body = bridge.calls[-1]["body"] if bridge.calls else {}
check("v1：非法类型字段按缺省空值透传",
      v1_body.get("sender") == {} and v1_body.get("group") == {}
      and v1_body.get("quote") == {} and v1_body.get("attachments") == []
      and v1_body.get("bot") == {}, v1_body)
audit_v1 = open(path_of("broker_astr_ok.log"), encoding="utf-8").read()
check("v1：审计日志记录扩展字段存在性 / 附件数（不记内容全文）",
      "ctx=sender,group,quote,bot,att=1" in audit_v1
      and "被引用的内容" not in audit_v1, audit_v1[-500:])
st = rt.status()
nodes = st.get("nodes") or []
check("status 形状：enabled/chain/nodes",
      set(st) == {"enabled", "chain", "nodes"} and len(nodes) == 3, st)
check("status 节点形状",
      nodes and set(nodes[0]) == {"node", "healthy", "consecutive_failures",
                                  "circuit_open", "last_ok", "last_error"}, nodes)
check("status：astrbot 健康 / last_ok 有值",
      nodes[0]["healthy"] is True and nodes[0]["circuit_open"] is False
      and nodes[0]["consecutive_failures"] == 0
      and nodes[0]["last_ok"] > 0, nodes[0])

# ===========================================================================
# 4. 降级：astrbot 失败 -> host_caps 命中
# ===========================================================================
bridge = MockBridge(status=500)
rt = new_rt("degrade", {"enabled": True, "chain": list(pb.DEFAULT_CHAIN),
                        "timeout": 2}, astrbot_url=bridge.url,
            host_caps_fn=node_ok("caps-reply", "koishi:echo"),
            skills_fn=node_miss())
res = rt.dispatch("降级测试", user_id=10001)
chain = res.get("chain") or []
check("降级到 host_caps：ok/handled_by",
      res.get("ok") is True and res.get("handled_by") == "host_caps"
      and res.get("reply") == "caps-reply", res)
check("降级标记 degraded=True", res.get("degraded") is True, res)
check("chain 记录 astrbot 失败原因",
      len(chain) == 2 and chain[0].get("node") == "astrbot"
      and chain[0].get("ok") is False and "HTTP 500" in str(chain[0].get("error")),
      chain)
check("chain 记录 host_caps 成功与 inner handled_by",
      chain[1].get("node") == "host_caps" and chain[1].get("ok") is True
      and chain[1].get("handled_by") == "koishi:echo", chain)
st = rt.status()
by_name = {n["node"]: n for n in st["nodes"]}
check("status：astrbot 记一次连续失败",
      by_name["astrbot"]["consecutive_failures"] == 1
      and "500" in by_name["astrbot"]["last_error"], by_name["astrbot"])
check("status：host_caps 健康且 last_ok 有值",
      by_name["host_caps"]["healthy"] is True
      and by_name["host_caps"]["last_ok"] > 0, by_name["host_caps"])

# ===========================================================================
# 5. 全失败 + 可配置链路顺序
# ===========================================================================
bridge = MockBridge(status=500)
rt = new_rt("allfail", {"enabled": True, "chain": list(pb.DEFAULT_CHAIN),
                        "timeout": 2}, astrbot_url=bridge.url,
            host_caps_fn=node_miss("没有能力命中"),
            skills_fn=node_miss("没有技能命中"))
res = rt.dispatch("全失败测试")
check("全失败：ok=False / error=所有节点失败",
      res.get("ok") is False and res.get("error") == "所有节点失败", res)
check("全失败：degraded=True 且 chain 三个节点都失败",
      res.get("degraded") is True and len(res.get("chain") or []) == 3
      and all(not c.get("ok") for c in res["chain"]), res.get("chain"))

bridge2 = MockBridge(reply="不该被调用")
rt = new_rt("order", {"enabled": True, "chain": ["skills", "astrbot"],
                      "timeout": 2}, astrbot_url=bridge2.url,
            skills_fn=node_ok("skill-reply", "dice"))
res = rt.dispatch("顺序测试")
check("链路顺序可配置：skills 排第一就只走 skills",
      res.get("handled_by") == "skills"
      and res.get("reply") == "skill-reply"
      and len(bridge2.calls) == 0, (res, bridge2.calls))

# ===========================================================================
# 6. astrbot 超时 / 连不上：算失败、不抛异常
# ===========================================================================
bridge = MockBridge(delay=1.0)
t0 = time.time()
rt = new_rt("timeout_node", {"enabled": True, "chain": ["astrbot"],
                             "timeout": 0.3, "failure_threshold": 9},
            astrbot_url=bridge.url)
res = rt.dispatch("超时测试")
elapsed = time.time() - t0
chain = res.get("chain") or []
check("astrbot 超时：结构化失败且错误含「超时」",
      res.get("ok") is False and chain and "超时" in str(chain[0].get("error")), res)
check("astrbot 超时：按 timeout 及时返回（<1s）",
      250 <= (chain[0].get("ms") or 0) <= 1000 and elapsed < 1.0,
      (chain, round(elapsed, 2)))

bridge = MockBridge()
bridge.close()
rt = new_rt("refused", {"enabled": True, "chain": ["astrbot"], "timeout": 1},
            astrbot_url=bridge.url)
res = rt.dispatch("连不上")
chain = res.get("chain") or []
check("astrbot 连不上：结构化失败（不抛异常）",
      res.get("ok") is False and chain and bool(chain[0].get("error")), res)

# ===========================================================================
# 7. 熔断：连续 3 次失败 -> 跳过；冷却后恢复；成功清零
# ===========================================================================
bridge = MockBridge(status=500)
rt = new_rt("circuit", {"enabled": True, "chain": ["astrbot"], "timeout": 1,
                        "failure_threshold": 3, "cooldown": 0.5},
            astrbot_url=bridge.url)
for i in range(3):
    rt.dispatch("失败%d" % i, user_id=10001)
check("熔断前：3 次都真实调用假桥", len(bridge.calls) == 3, len(bridge.calls))
res = rt.dispatch("熔断后", user_id=10001)
chain = res.get("chain") or []
check("熔断期间：节点 skipped 且不再发请求",
      len(bridge.calls) == 3 and chain
      and chain[0].get("skipped") is True
      and chain[0].get("circuit_open") is True, (chain, len(bridge.calls)))
check("熔断期间仍返回「所有节点失败」",
      res.get("ok") is False and res.get("error") == "所有节点失败", res)
st = rt.status()
by_name = {n["node"]: n for n in st["nodes"]}
check("status：circuit_open=True / healthy=False / 失败次数>=3",
      by_name["astrbot"]["circuit_open"] is True
      and by_name["astrbot"]["healthy"] is False
      and by_name["astrbot"]["consecutive_failures"] >= 3, by_name["astrbot"])
check("熔断状态落盘 broker_state.json",
      os.path.exists(path_of("state_circuit.json")))

# test() 是调试接口：绕过熔断真实试一次，但不改熔断状态
calls_before = len(bridge.calls)
res_t = rt.test("调试")
check("test 绕过熔断真实尝试（调试用）",
      len(bridge.calls) == calls_before + 1 and res_t.get("test") is True, res_t)
st = rt.status()
check("test 不改熔断状态", st["nodes"][0]["circuit_open"] is True, st["nodes"][0])

# 熔断节点被跳过、后面节点命中：degraded=True 且 chain 标记 skipped
bridge_fb = MockBridge(status=500)
fb_mode = {"ok": True}


def fb_caps():
    if fb_mode["ok"]:
        return {"ok": True, "reply": "fallback-caps",
                "handled_by": "koishi:echo"}
    return {"ok": False, "error": "没有能力命中"}


rt_fb = new_rt("circuit_fallback",
               {"enabled": True, "chain": ["astrbot", "host_caps"],
                "timeout": 1, "failure_threshold": 2, "cooldown": 30},
               astrbot_url=bridge_fb.url, host_caps_fn=fb_caps)
# 前两次：astrbot 失败 -> host_caps 兜底成功；astrbot 连续失败 2 次后熔断
for i in range(2):
    rt_fb.dispatch("熔断%d" % i)
res = rt_fb.dispatch("跳过第一节点")
chain = res.get("chain") or []
check("熔断节点 skipped + 后续节点命中（degraded=True）",
      res.get("ok") is True and res.get("handled_by") == "host_caps"
      and res.get("degraded") is True
      and chain[0].get("skipped") is True
      and chain[1].get("node") == "host_caps", res)

time.sleep(0.7)
bridge.status = 200
bridge.reply = "恢复回复"
res = rt.dispatch("冷却后", user_id=10001)
check("冷却后恢复：主节点重新命中",
      res.get("ok") is True and res.get("handled_by") == "astrbot"
      and res.get("reply") == "恢复回复", res)
check("冷却后恢复：又真实调用了 1 次", len(bridge.calls) == 5, len(bridge.calls))
st = rt.status()
by_name = {n["node"]: n for n in st["nodes"]}
check("成功后熔断信息清零",
      by_name["astrbot"]["circuit_open"] is False
      and by_name["astrbot"]["healthy"] is True
      and by_name["astrbot"]["consecutive_failures"] == 0
      and by_name["astrbot"]["last_error"] == "", by_name["astrbot"])

# ===========================================================================
# 8. 审计日志：时间 / 文本摘要 100 字 / 换行压平 / 节点结果 / 耗时 / 降级原因
# ===========================================================================
bridge = MockBridge(status=500)
rt = new_rt("audit", {"enabled": True, "chain": list(pb.DEFAULT_CHAIN),
                      "timeout": 2, "failure_threshold": 9},
            astrbot_url=bridge.url,
            host_caps_fn=node_ok("审计回复", "koishi:echo"),
            skills_fn=node_miss())
rt.dispatch("长" * 300, user_id=10002)
rt.dispatch("第一行\n第二行", user_id=10003)
with open(path_of("broker_audit.log"), encoding="utf-8") as f:
    audit_text = f.read()
lines = [ln for ln in audit_text.splitlines() if "uid=10002" in ln]
check("审计日志有 dispatch 记录", len(lines) == 1, audit_text[-500:])
line = lines[0] if lines else ""
check("审计日志含时间/uid/gid/at_me/耗时/降级原因",
      line.startswith("[") and "uid=10002" in line and "total=" in line
      and "reason=" in line and "degraded=" in line, line)
check("审计日志含各节点结果",
      "astrbot:fail(" in line and "host_caps:ok(" in line, line)
check("审计文本摘要截断到 100 字",
      ("长" * 100) in line and ("长" * 101) not in line, line[:200])
line2 = ""
for ln in audit_text.splitlines():
    if "uid=10003" in ln:
        line2 = ln
        break
check("审计文本换行被压平成空格",
      "第一行 第二行" in line2 and "\\n" not in line2, line2)

# ===========================================================================
# 9. 配置热更新：chain / timeout / enabled 改完不重启立即生效
# ===========================================================================
bridge = MockBridge(reply="hot-astrbot")
hot_cfg = path_of("config_hot.json")
write_broker_cfg(hot_cfg, {"enabled": True, "chain": ["astrbot"],
                           "timeout": 2})
rt = pb.BrokerRuntime(config_path=hot_cfg,
                      log_path=path_of("broker_hot.log"),
                      state_path=path_of("state_hot.json"),
                      logger=lambda m: LOGS.append(str(m)),
                      astrbot_url=bridge.url,
                      skills_fn=node_ok("hot-skill", "dice"))
res = rt.dispatch("hot 1")
check("热更新前：走 astrbot", res.get("handled_by") == "astrbot", res)
write_broker_cfg(hot_cfg, {"enabled": True, "chain": ["skills"],
                           "timeout": 2})
res = rt.dispatch("hot 2")
check("改 chain 后不重启立即走 skills",
      res.get("handled_by") == "skills"
      and res.get("reply") == "hot-skill", res)
write_broker_cfg(hot_cfg, {"enabled": True, "chain": ["astrbot"],
                           "timeout": 0.2})
bridge.delay = 0.6
res = rt.dispatch("hot 3")
check("改 timeout 后立即生效（0.2s 超时）",
      res.get("ok") is False and "超时" in str(res["chain"][0].get("error")), res)
bridge.delay = 0.0
res = rt.update_config({"chain": ["astrbot", "bogus"]})
check("update_config 拒绝非法 chain", res.get("ok") is False, res)
res = rt.update_config({"enabled": True, "chain": ["skills"], "timeout": 2})
check("update_config 写盘并返回新视图",
      res.get("ok") is True and res.get("enabled") is True
      and res.get("chain") == ["skills"], res)
with open(hot_cfg, encoding="utf-8") as f:
    hot_written = json.load(f)
check("config.json broker 段已写入",
      hot_written.get("broker", {}).get("chain") == ["skills"], hot_written)
write_broker_cfg(hot_cfg, {"enabled": False, "chain": ["astrbot"]})
res = rt.dispatch("hot 4")
check("关闭后立即停用",
      res.get("ok") is False and res.get("error") == "插件中间人未启用", res)
check("status 反映热更新（enabled=False）",
      rt.status().get("enabled") is False, rt.status())

# ===========================================================================
# 10. 与真实 skills 集成：dry-run 命中 dice、不落库；skills.enabled=false 跳过
# ===========================================================================
write_broker_cfg(CONFIG_MAIN, {"enabled": True, "chain": ["skills"],
                               "timeout": 3}, extra={"skills": {"enabled": True}})
pb.reset_runtime()
rt = pb.get_runtime()
skills_state = os.path.join(AIDIR, "skills_data", "_state.json")
try:
    os.remove(skills_state)
except OSError:
    pass
res = rt.dispatch("骰子", user_id=10001)
check("真实 skills 节点命中 dice",
      res.get("ok") is True and res.get("handled_by") == "skills"
      and res.get("via") == "skills:dice"
      and bool(res.get("reply")), res)
check("skills 节点 dry-run：不写 skills_data/_state.json",
      not os.path.exists(skills_state), skills_state)
write_broker_cfg(CONFIG_MAIN, {"enabled": True, "chain": ["skills"],
                               "timeout": 3}, extra={"skills": {"enabled": False}})
res = rt.dispatch("骰子", user_id=10001)
check("skills.enabled=false 时 skills 节点不执行",
      res.get("ok") is False
      and "skills 已关闭" in str(res["chain"][0].get("error")), res)

# ===========================================================================
# 11. 熔断状态跨实例（模拟 qq_bot / webui 两个进程）
# ===========================================================================
bridge = MockBridge(status=500)
xcfg = path_of("config_xproc.json")
write_broker_cfg(xcfg, {"enabled": True, "chain": ["astrbot"], "timeout": 1,
                        "failure_threshold": 3, "cooldown": 30})
xstate = path_of("state_xproc.json")
rt_a = pb.BrokerRuntime(config_path=xcfg, log_path=path_of("broker_xa.log"),
                        state_path=xstate, astrbot_url=bridge.url,
                        logger=lambda m: LOGS.append(str(m)))
for i in range(3):
    rt_a.dispatch("xproc %d" % i)
rt_b = pb.BrokerRuntime(config_path=xcfg, log_path=path_of("broker_xb.log"),
                        state_path=xstate, astrbot_url=bridge.url,
                        logger=lambda m: LOGS.append(str(m)))
st_b = rt_b.status()
node_b = st_b["nodes"][0]
check("跨实例：新进程读到熔断状态",
      node_b["circuit_open"] is True
      and node_b["consecutive_failures"] >= 3, node_b)
res = rt_b.dispatch("xproc after")
check("跨实例：熔断期间不重复打节点",
      res["chain"][0].get("skipped") is True and len(bridge.calls) == 3,
      (res, len(bridge.calls)))

# ===========================================================================
# 12. 坏输入 / 节点抛异常：全部结构化返回，不向外抛
# ===========================================================================
bridge = MockBridge()
bridge.close()


def _boom():
    raise RuntimeError("boom")


rt_n = new_rt("garbage", {"enabled": True, "chain": list(pb.DEFAULT_CHAIN),
                          "timeout": 0.5}, astrbot_url=bridge.url,
              host_caps_fn=_boom, skills_fn=_boom)
res = rt_n.dispatch("", user_id=1)
check("空文本结构化返回", res.get("ok") is False and res.get("error") == "文本为空", res)
res = rt_n.dispatch(None, user_id=1)
check("None 文本结构化返回（不抛）",
      res.get("ok") is False and isinstance(res.get("chain"), list), res)
res = rt_n.dispatch(12345, user_id=1)
check("非字符串文本结构化返回（不抛）",
      res.get("ok") is False and res.get("error") == "所有节点失败", res)
res = rt_n.dispatch("x", user_id=1)
check("节点抛异常：整链失败但不向外抛",
      res.get("ok") is False and res.get("error") == "所有节点失败"
      and all("boom" in str(c.get("error"))
              for c in (res.get("chain") or [])[1:]), res)

# ===========================================================================
# 13. WebUI 4 个 broker API
# ===========================================================================
import webui  # noqa: E402

write_broker_cfg(CONFIG_MAIN, {"enabled": False,
                               "chain": list(pb.DEFAULT_CHAIN), "timeout": 2},
                 extra={"skills": {"enabled": True}})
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
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


try:
    res = request("/api/broker/status")
    check("GET /api/broker/status 默认关闭 + 三节点链",
          res.get("ok") is True and res.get("enabled") is False
          and res.get("chain") == pb.DEFAULT_CHAIN
          and len(res.get("nodes") or []) == 3, res)

    res = request("/api/broker/config", "POST", {
        "enabled": True, "chain": ["skills"], "timeout": 2,
        "failure_threshold": 3, "cooldown": 60})
    check("POST /api/broker/config 写入并回显",
          res.get("ok") is True and res.get("enabled") is True
          and res.get("chain") == ["skills"]
          and res.get("failure_threshold") == 3, res)
    with open(CONFIG_MAIN, encoding="utf-8") as f:
        cfg_now = json.load(f)
    check("POST config 真写了 config.json 的 broker 段",
          cfg_now.get("broker", {}).get("chain") == ["skills"]
          and cfg_now.get("broker", {}).get("enabled") is True, cfg_now.get("broker"))

    res = request("/api/broker/status")
    check("GET status 反映新配置（热生效）",
          res.get("enabled") is True and res.get("chain") == ["skills"]
          and (res.get("nodes") or [{}])[0].get("node") == "skills", res)

    res = request("/api/broker/dispatch", "POST",
                  {"text": "骰子", "user_id": 10001})
    check("POST /api/broker/dispatch 走真实 skills 命中",
          res.get("ok") is True and res.get("handled_by") == "skills"
          and res.get("via") == "skills:dice", res)

    res = request("/api/broker/test", "POST", {"text": "骰子"})
    check("POST /api/broker/test 返回 chain 明细",
          res.get("ok") is True and res.get("test") is True
          and isinstance(res.get("chain"), list)
          and len(res.get("chain") or []) == 1, res)

    res = request("/api/broker/config", "POST", {"enabled": False})
    check("POST config 只改 enabled 时保留其它字段",
          res.get("ok") is True and res.get("enabled") is False
          and res.get("chain") == ["skills"]
          and res.get("timeout") == 2, res)
    res = request("/api/broker/dispatch", "POST", {"text": "骰子"})
    check("关闭后 dispatch 返回未启用",
          res.get("ok") is False and res.get("error") == "插件中间人未启用", res)

    for bad in ({"chain": "skills"}, {"chain": ["bogus"]},
                {"timeout": 99}, {"enabled": "yes"}, {"foo": 1},
                {"failure_threshold": 0}):
        res = request("/api/broker/config", "POST", bad)
        check("POST config 拒绝非法配置 %s" % str(bad)[:22],
              res.get("ok") is False, res)

    # 协议 v1：/api/broker/dispatch|test 解析并透传扩展上下文；
    # 非法类型整字段忽略、不 500。这里把链切到本地 astrbot 假桥验证 body。
    v1_bridge = MockBridge(reply="v1-api-reply")
    write_broker_cfg(CONFIG_MAIN, {"enabled": True, "chain": ["astrbot"],
                                   "timeout": 2,
                                   "astrbot_url": v1_bridge.url},
                     extra={"skills": {"enabled": True}})
    _v1 = {"sender": {"name": "张三", "role": "member"},
           "group": {"name": "测试群", "member_count": 42},
           "quote": {"text": "被引用的内容", "user_id": 123},
           "attachments": [{"kind": "image", "media_id": "m_api"}],
           "bot": {"self_id": 999, "nickname": "机器人"}}
    res = request("/api/broker/dispatch", "POST",
                  dict({"text": "v1 api", "user_id": 10001}, **_v1))
    check("v1 API：broker dispatch 命中",
          res.get("ok") is True and res.get("handled_by") == "astrbot", res)
    v1_call = (v1_bridge.calls[-1]["body"] if v1_bridge.calls else {})
    check("v1 API：扩展上下文透传到 astrbot 桥",
          all(v1_call.get(k) == v for k, v in _v1.items()), v1_call)
    res = request("/api/broker/dispatch", "POST", {
        "text": "v1 api dirty", "user_id": 10002,
        "sender": "不是对象", "group": 123, "quote": [],
        "attachments": {"kind": "image"}, "bot": ["x"],
    })
    check("v1 API：非法类型字段被忽略且不 500", res.get("ok") is True, res)
    v1_call = (v1_bridge.calls[-1]["body"] if v1_bridge.calls else {})
    check("v1 API：非法类型字段按缺省空值透传",
          v1_call.get("sender") == {} and v1_call.get("group") == {}
          and v1_call.get("quote") == {} and v1_call.get("attachments") == []
          and v1_call.get("bot") == {}, v1_call)
    res = request("/api/broker/test", "POST",
                  dict({"text": "v1 api test"}, **_v1))
    check("v1 API：/api/broker/test 也透传扩展上下文",
          res.get("ok") is True and res.get("test") is True
          and v1_bridge.calls
          and v1_bridge.calls[-1]["body"].get("sender") == _v1["sender"],
          (res, v1_bridge.calls[-1] if v1_bridge.calls else None))
    audit_api = open(path_of("broker.log"), encoding="utf-8").read()
    check("v1 API：审计日志记录扩展字段存在性（不记内容全文）",
          "ctx=sender,group,quote,bot,att=1" in audit_api
          and "被引用的内容" not in audit_api, audit_api[-500:])
finally:
    try:
        SERVER.shutdown()
    except Exception:
        pass
    try:
        SERVER.server_close()
    except Exception:
        pass

# ===========================================================================
# 14. qq_bot 接入：技能 -> broker -> 旧能力路由 -> 模型；旧路径保留
# ===========================================================================
import qq_bot as qb  # noqa: E402

src = inspect.getsource(qb._process_one)
src_chain = inspect.getsource(qb.agent_reply)
i_skill = src_chain.find("_skill_reply(")
i_broker = src_chain.find("_broker_reply(")
i_caps_guard = src_chain.find("caps_dispatch_allowed(")
i_caps = src_chain.find("_caps_reply(")
i_model = src_chain.find("_agent_model_reply(")
check("_process_one 走共用 agent_reply 链路", "agent_reply(" in src)
check("agent_reply 顺序：技能 -> broker -> 旧能力路由 -> 模型",
      0 < i_skill < i_broker < i_caps < i_model,
      (i_skill, i_broker, i_caps, i_model))
check("旧能力路由只在 broker 关闭且是命令消息时走（exp.4 门禁）",
      0 < i_caps_guard < i_caps, (i_caps_guard, i_caps))
check("qq_bot 成功导入 plugin_broker",
      qb._broker_lib is not None)

QQ_REPLIES = []


def fake_reply(ws, mtype, uid, group_id, text):
    QQ_REPLIES.append({"mtype": mtype, "uid": uid,
                       "group_id": group_id, "text": text})
    return True


qb._reply = fake_reply

# broker 默认关：不拦截，返回 False（继续走旧逻辑）
write_broker_cfg(CONFIG_MAIN, {"enabled": False},
                 extra={"skills": {"enabled": True}})
qb._BROKER_RT["tried"] = False
qb._BROKER_RT["rt"] = None
check("qq_bot：broker 关时 _broker_enabled=False", qb._broker_enabled() is False)
check("qq_bot：broker 关时 _broker_dispatch=False（继续）",
      qb._broker_dispatch(None, "private", 10001, None, "你好", True) is False)

# broker 打开（热生效）：命中就回复
write_broker_cfg(CONFIG_MAIN, {"enabled": True, "chain": ["skills"],
                               "timeout": 3}, extra={"skills": {"enabled": True}})
qb._BROKER_RT["tried"] = True
qb._BROKER_RT["rt"] = pb.get_runtime()
check("qq_bot：改配置后 broker 不重启即启用",
      qb._broker_enabled() is True)
QQ_REPLIES.clear()
handled = qb._broker_dispatch(None, "private", 10001, None, "骰子", True)
check("qq_bot：broker 命中并回复",
      handled is True and len(QQ_REPLIES) == 1
      and bool(QQ_REPLIES[0]["text"]), QQ_REPLIES)

# broker 开但全链失败：返回 False（后续才走模型），不抛异常
closed = MockBridge()
closed.close()
fail_cfg = path_of("config_qbfail.json")
write_broker_cfg(fail_cfg, {"enabled": True, "chain": ["astrbot"],
                            "timeout": 1})
rt_fail = pb.BrokerRuntime(config_path=fail_cfg,
                           log_path=path_of("broker_qbfail.log"),
                           state_path=path_of("state_qbfail.json"),
                           astrbot_url=closed.url,
                           logger=lambda m: LOGS.append(str(m)))
qb._BROKER_RT["rt"] = rt_fail
QQ_REPLIES.clear()
check("qq_bot：broker 全失败返回 False（继续模型）",
      qb._broker_dispatch(None, "private", 10001, None, "无技能", True) is False
      and not QQ_REPLIES)

# broker 关闭时，旧 caps.enabled 路径照常工作（端到端 _process_one）
import capability as cap  # noqa: E402

cap_bridge = MockBridge(reply="caps-legacy")
cap_rt = cap.get_runtime(logger=lambda m: None)
cap_rt.register("koishi", [{"id": "koishi:dispatch", "name": "dispatch",
                            "title": "通用入口", "kind": "tool",
                            "accepts": ["text"], "returns": ["text"],
                            "needs": [], "enabled": True}],
                endpoint=cap_bridge.url)
write_broker_cfg(CONFIG_MAIN, {"enabled": False},
                 extra={"caps": {"enabled": True},
                        "skills": {"enabled": True}})
qb._BROKER_RT["tried"] = True
qb._BROKER_RT["rt"] = pb.get_runtime()
qb._CAPS_RT["tried"] = True
qb._CAPS_RT["rt"] = cap_rt
qb._BOT_CFG = {}
QQ_REPLIES.clear()
qb._process_one({"ws": type("_WS", (), {"send": lambda self, *a: None})(),
                 "uid": 10001, "mtype": "private",
                 "raw": "/caps e2e 测试", "group_id": None,
                 "watched": False, "at_me": True})
check("broker 关闭时旧能力路由端到端照常工作（命令消息）",
      len(QQ_REPLIES) == 1 and QQ_REPLIES[0]["text"] == "caps-legacy",
      QQ_REPLIES)
cap_rt.unregister("koishi")

# broker 打开时，_process_one 命中 broker 就回复、不进模型
hit_cfg = path_of("config_qbhit.json")
write_broker_cfg(hit_cfg, {"enabled": True, "chain": ["host_caps"],
                           "timeout": 2})
rt_hit = pb.BrokerRuntime(
    config_path=hit_cfg, log_path=path_of("broker_qbhit.log"),
    state_path=path_of("state_qbhit.json"),
    logger=lambda m: LOGS.append(str(m)),
    host_caps_fn=node_ok("broker-e2e", "koishi:echo"),
    skills_fn=node_miss())
qb._BROKER_RT["rt"] = rt_hit
QQ_REPLIES.clear()
qb._process_one({"ws": type("_WS", (), {"send": lambda self, *a: None})(),
                 "uid": 10001, "mtype": "private",
                 "raw": "broker e2e 测试", "group_id": None,
                 "watched": False, "at_me": True})
check("_process_one 端到端：技能未命中 -> broker 命中 -> 直接回复",
      len(QQ_REPLIES) == 1 and QQ_REPLIES[0]["text"] == "broker-e2e",
      QQ_REPLIES)

# 收尾：恢复默认关闭，避免影响后续其它自测
write_broker_cfg(CONFIG_MAIN, {"enabled": False},
                 extra={"skills": {"enabled": True}})

# ===========================================================================
# 收尾
# ===========================================================================
for _bridge in BRIDGES:
    _bridge.close()
shutil.rmtree(TMP, ignore_errors=True)

print("\n" + "=" * 60)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
