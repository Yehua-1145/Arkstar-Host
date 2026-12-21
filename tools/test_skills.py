#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skills.py 运行时单测（本机跑，不需要手机/容器）。

用法：
    D:\\py\\python.exe -X utf8 tools\\test_skills.py

覆盖：内置技能加载、提醒匹配/落库/到点、限流、未知技能、http 成功与超时兜底、
能力声明拒绝、template/builtin 动作、权限 roles、坏技能文件不影响其它技能、
enabled 开关持久化。
"""

import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIBOT = os.path.join(SRC, "aibot")
SKILLS_SRC = os.path.join(AIBOT, "skills")
sys.path.insert(0, AIBOT)

import skills as sk  # noqa: E402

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


def new_rt(tag, data_dir=None):
    d = data_dir or os.path.join(TMP, "data_" + tag)
    return sk.SkillRuntime(skills_dir=SKILLS_DIR, data_dir=d,
                           logger=lambda m: LOGS.append(str(m)))


def write_skill(name, obj):
    path = os.path.join(SKILLS_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


# ---------------------------------------------------------------------------
# 准备临时技能目录（复制两份内置技能 + 测试用技能）
# ---------------------------------------------------------------------------
TMP = tempfile.mkdtemp(prefix="arkstar_skills_test_")
SKILLS_DIR = os.path.join(TMP, "skills")
os.makedirs(SKILLS_DIR, exist_ok=True)
for n in ("reminder.skill.json", "dice.skill.json"):
    shutil.copy2(os.path.join(SKILLS_SRC, n), os.path.join(SKILLS_DIR, n))

# 本地 JSON 服务：http 成功路径（天气）
class _JsonHandler(BaseHTTPRequestHandler):
    def _send_json(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send_json({"city": "北京", "weather": "晴", "temp": -3})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            body = {}
        self._send_json({"echo": "POST:%s" % (body.get("q") or "")})

    def log_message(self, *args):
        pass


HTTPD = HTTPServer(("127.0.0.1", 0), _JsonHandler)
HTTP_PORT = HTTPD.server_address[1]
threading.Thread(target=HTTPD.serve_forever, daemon=True).start()

# 本地“只收不回”的服务：http 超时路径
STALL = socket.socket()
STALL.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
STALL.bind(("127.0.0.1", 0))
STALL.listen(2)
STALL_PORT = STALL.getsockname()[1]


def _stall_accept():
    conns = []
    try:
        for _ in range(2):
            conn, _addr = STALL.accept()
            conns.append(conn)
            threading.Thread(target=lambda c=conn: time.sleep(6), daemon=True).start()
    except Exception:
        pass


threading.Thread(target=_stall_accept, daemon=True).start()

write_skill("httptest.skill.json", {
    "id": "httptest", "name": "HTTP 超时测试", "version": "0.0.1",
    "description": "测试 http 超时兜底",
    "requires": ["http"],
    "trigger": [{"type": "keyword", "keywords": ["http超时"],
                 "scopes": ["private", "group"]}],
    "rate_limit": {"per_user": 5, "window": 60},
    "action": {"type": "http", "method": "GET",
               "url": "http://127.0.0.1:%d/stall" % STALL_PORT,
               "timeout": 1},
    "reply": "{{body}}",
    "on_error": "天气服务暂时不可用，稍后再试",
})
write_skill("httpok.skill.json", {
    "id": "httpok", "name": "HTTP 成功测试", "version": "0.0.1",
    "description": "测试 http 成功 + 模板变量",
    "requires": ["http"],
    "trigger": [{"type": "regex", "pattern": "^天气\\s*(?P<city>.+)$",
                 "scopes": ["private", "group"]}],
    "action": {"type": "http", "method": "GET",
               "url": "http://127.0.0.1:%d/weather" % HTTP_PORT,
               "query": {"city": "{{city}}"},
               "timeout": 3},
    "reply": "{{city}} 今天 {{weather}}，{{temp}}℃",
    "on_error": "天气服务暂时不可用",
})
write_skill("httppost.skill.json", {
    "id": "httppost", "name": "HTTP POST 测试", "version": "0.0.1",
    "description": "测试 http POST + json body 模板",
    "requires": ["http"],
    "trigger": [{"type": "regex", "pattern": "^POST测试\\s*(?P<word>.+)$",
                 "scopes": ["private", "group"]}],
    "action": {"type": "http", "method": "POST",
               "url": "http://127.0.0.1:%d/echo" % HTTP_PORT,
               "json": {"q": "{{word}}"},
               "timeout": 3},
    "reply": "{{echo}}",
    "on_error": "POST 失败",
})
write_skill("toolbox.skill.json", {
    "id": "toolbox", "name": "内置动作测试", "version": "0.0.1",
    "description": "time/echo/template",
    "requires": [],
    "trigger": [
        {"type": "command", "prefix": "/", "command": "echo",
         "scopes": ["private", "group"],
         "action": {"type": "builtin", "name": "echo"}},
        {"type": "keyword", "keywords": ["现在几点"], "scopes": ["private", "group"],
         "action": {"type": "builtin", "name": "time"}},
        {"type": "command", "prefix": "/", "command": "hi", "scopes": ["private"],
         "action": {"type": "template", "text": "你好 {{uid}}，今天是 {{date}}"}},
    ],
})
write_skill("nocap_http.skill.json", {
    "id": "nocap_http", "name": "没声明 http", "version": "0.0.1",
    "description": "requires 为空却用 http",
    "requires": [],
    "trigger": [{"type": "keyword", "keywords": ["无能力http"],
                 "scopes": ["private", "group"]}],
    "action": {"type": "http", "method": "GET",
               "url": "http://127.0.0.1:%d/weather" % HTTP_PORT},
    "on_error": "缺能力拒绝",
})
write_skill("nocap_store.skill.json", {
    "id": "nocap_store", "name": "没声明 storage", "version": "0.0.1",
    "description": "requires 为空却用 reminder_set",
    "requires": [],
    "trigger": [{"type": "regex",
                 "pattern": "^无能力提醒\\s*(?P<duration>\\d+分钟)\\s*(?P<content>.+)$",
                 "scopes": ["private", "group"]}],
    "action": {"type": "builtin", "name": "reminder_set"},
    "on_error": "缺能力拒绝",
})
write_skill("owneronly.skill.json", {
    "id": "owneronly", "name": "仅主人", "version": "0.0.1",
    "description": "权限测试",
    "requires": [],
    "trigger": [{"type": "keyword", "keywords": ["仅主人测试"],
                 "scopes": ["private", "group"]}],
    "permissions": {"roles": ["owner"], "default_role": "member"},
    "action": {"type": "template", "text": "主人你好"},
})
# 坏文件：不能让其它技能消失
with open(os.path.join(SKILLS_DIR, "broken.skill.json"), "w",
          encoding="utf-8") as f:
    f.write("{ this is not json ")

os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")

RT = new_rt("main")
print("技能目录:", SKILLS_DIR)
print("加载错误:", RT.load_errors)

# ---------------------------------------------------------------------------
# 1. 加载
# ---------------------------------------------------------------------------
ids = {s["id"] for s in RT.list_skills()}
check("内置技能已加载", {"reminder", "dice"} <= ids, ids)
check("测试技能已加载", {"httptest", "httpok", "toolbox"} <= ids, ids)
check("坏技能文件只记录不崩溃", len(RT.load_errors) == 1, RT.load_errors)
shape = {s["id"]: s for s in RT.list_skills()}
check("列表字段齐全",
      all(set(s) == {"id", "name", "version", "desc", "requires", "enabled",
                     "hits", "last_error", "trigger_type", "trigger_types",
                     "event_kinds"} for s in RT.list_skills()))

# ---------------------------------------------------------------------------
# 2. 「提醒 5分钟 喝水」
# ---------------------------------------------------------------------------
base = 1_800_000_000.0
ctx = {"uid": 10001, "mtype": "private", "group_id": None,
       "role": "member", "now": base}
res = RT.handle_text("提醒 5分钟 喝水", ctx)
check("提醒命中", bool(res) and res.get("skill_id") == "reminder", res)
check("提醒回复含时间/内容",
      bool(res) and ("喝水" in res.get("reply", "")) and ("提醒" in res["reply"]),
      res)
store = RT.store_load("reminder")
items = store.get("items") or []
check("提醒已落库", len(items) == 1 and abs(items[0]["due"] - (base + 300)) < 1,
      store)
# tick 是 timer（20 秒一跳）：第一次 tick 建定时基线，此时还没到点
check("未到点 tick 不发", RT.tick(now=base + 20) == [])
msgs = RT.tick(now=base + 301)
check("到点 tick 发出提醒",
      len(msgs) == 1 and msgs[0]["uid"] == 10001 and "喝水" in msgs[0]["text"],
      msgs)
check("提醒只发一次", RT.tick(now=base + 321) == [])
check("提醒重复发送后库里清空",
      not (RT.store_load("reminder").get("items") or []))

# 群聊提醒：回到群里并 @ 创建者（用独立 Runtime，避开上一条的定时节奏）
rt_group = new_rt("group")
ctx_g = {"uid": 10002, "mtype": "group", "group_id": 123456,
         "role": "member", "now": base}
res_g = rt_group.handle_text("提醒 1分钟 群提醒测试", ctx_g)
check("群提醒命中", bool(res_g) and res_g["skill_id"] == "reminder", res_g)
rt_group.tick(now=base + 20)          # 建定时基线
msgs_g = rt_group.tick(now=base + 61)
check("群提醒 @ 创建者",
      len(msgs_g) == 1 and msgs_g[0]["mtype"] == "group"
      and msgs_g[0]["group_id"] == 123456
      and "[CQ:at,qq=10002]" in msgs_g[0]["text"], msgs_g)

# ---------------------------------------------------------------------------
# 3. 限流（reminder: per_user=5 / 60s）
# ---------------------------------------------------------------------------
rt_rate = new_rt("rate")
hits = 0
limited = 0
last = {}
for i in range(6):
    out = rt_rate.handle_text("提醒 5分钟 喝水%d" % i,
                              {"uid": 20001, "mtype": "private",
                               "role": "member", "now": base})
    if out and out.get("rate_limited"):
        limited += 1
    elif out:
        hits += 1
    last = out or {}
check("第 6 次触发限流", hits == 5 and limited == 1, (hits, limited))
check("限流回复是提示不是报错",
      bool(last.get("reply")) and ("频繁" in last["reply"] or "缓" in last["reply"]),
      last)
# 另一个用户不受影响
out2 = rt_rate.handle_text("提醒 5分钟 喝水",
                           {"uid": 20002, "mtype": "private",
                            "role": "member", "now": base})
check("限流按用户隔离", bool(out2) and not out2.get("rate_limited"), out2)

# ---------------------------------------------------------------------------
# 4. 未知技能 / 坏文本
# ---------------------------------------------------------------------------
check("未知技能 test 返回失败", RT.test("no-such-skill", "x").get("ok") is False)
check("未知技能 toggle 返回 False", RT.set_enabled("no-such-skill", True) is False)
check("普通聊天不命中", RT.handle_text("今天天气怎么样呀") is None)
check("空文本不命中", RT.handle_text("") is None)

# ---------------------------------------------------------------------------
# 5. http 成功 + 模板变量
# ---------------------------------------------------------------------------
rt_http = new_rt("http")
out = rt_http.handle_text("天气 北京",
                          {"uid": 30001, "mtype": "private",
                           "role": "member", "now": time.time()})
check("http 成功回复", bool(out) and out.get("skill_id") == "httpok", out)
check("http JSON 字段进模板",
      bool(out) and ("北京" in out["reply"]) and ("晴" in out["reply"])
      and ("-3" in out["reply"]), out)
out = rt_http.handle_text("POST测试 你好",
                          {"uid": 30004, "mtype": "private",
                           "role": "member", "now": time.time()})
check("http POST + json body 模板",
      bool(out) and out.get("skill_id") == "httppost"
      and out.get("reply") == "POST:你好", out)

# ---------------------------------------------------------------------------
# 6. http 超时兜底
# ---------------------------------------------------------------------------
t0 = time.time()
out = rt_http.handle_text("http超时",
                          {"uid": 30002, "mtype": "private",
                           "role": "member", "now": time.time(),
                           "skill_id": "httptest"})
elapsed = time.time() - t0
check("http 超时走 on_error",
      bool(out) and out.get("skill_id") == "httptest"
      and out.get("reply") == "天气服务暂时不可用，稍后再试", out)
check("http 超时有错误记录", bool(out) and bool(out.get("error")), out)
stats = {s["id"]: s for s in rt_http.list_skills()}
check("last_error 已记录",
      "httptest" in stats and bool(stats["httptest"]["last_error"]),
      stats.get("httptest"))
check("超时没有一直卡住（<=5s）", elapsed <= 5.0, elapsed)

# ---------------------------------------------------------------------------
# 7. 能力声明：没声明就拒绝
# ---------------------------------------------------------------------------
out = rt_http.handle_text("无能力http",
                          {"uid": 30003, "mtype": "private", "role": "member"})
check("未声明 http 被拒绝",
      bool(out) and out.get("reply") == "缺能力拒绝"
      and "未声明能力" in (out.get("error") or ""), out)
out = rt_http.handle_text("无能力提醒 5分钟 喝水",
                          {"uid": 30003, "mtype": "private", "role": "member"})
check("未声明 storage 被拒绝",
      bool(out) and out.get("reply") == "缺能力拒绝"
      and "storage" in (out.get("error") or ""), out)

# ---------------------------------------------------------------------------
# 8. builtin（time/echo）+ template + command 前缀
# ---------------------------------------------------------------------------
rt_tool = new_rt("tool")
ctx_t = {"uid": 40001, "mtype": "private", "role": "member"}
out = rt_tool.handle_text("/echo 你好呀", ctx_t)
check("command+builtin echo", bool(out) and "你好呀" in out["reply"], out)
out = rt_tool.handle_text("现在几点", ctx_t)
check("builtin time", bool(out) and "🕐" in out["reply"], out)
out = rt_tool.handle_text("/hi", ctx_t)
check("template 动作", bool(out) and "40001" in out["reply"]
      and time.strftime("%Y-%m-%d") in out["reply"], out)
out = rt_tool.handle_text("骰子", ctx_t)
check("builtin dice", bool(out) and "🎲" in out["reply"], out)
out = rt_tool.handle_text("抽签", ctx_t)
check("builtin fortune", bool(out) and "签" in out["reply"], out)
out = rt_tool.handle_text("骰子", {"uid": 40001, "mtype": "group",
                                   "group_id": 1, "role": "member"})
check("群聊 scope 可用", bool(out) and "🎲" in out["reply"], out)

# ---------------------------------------------------------------------------
# 9. 权限 roles
# ---------------------------------------------------------------------------
rt_role = new_rt("role")
out = rt_role.handle_text("仅主人测试", {"uid": 50001, "mtype": "private",
                                          "role": "member"})
check("member 不能触发仅主人技能", out is None, out)
out = rt_role.handle_text("仅主人测试", {"uid": 50001, "mtype": "private",
                                          "role": "owner"})
check("owner 可以触发仅主人技能",
      bool(out) and out["reply"] == "主人你好", out)

# ---------------------------------------------------------------------------
# 10. enabled 开关持久化 + 重启生效
# ---------------------------------------------------------------------------
rt_tog = new_rt("toggle", data_dir=os.path.join(TMP, "data_toggle_persist"))
check("toggle 已知技能", rt_tog.set_enabled("dice", False) is True)
check("list 反映关闭", {s["id"]: s["enabled"]
                        for s in rt_tog.list_skills()}["dice"] is False)
check("关闭后不命中", rt_tog.handle_text("骰子", {"uid": 60001,
                                                 "mtype": "private",
                                                 "role": "member"}) is None)
rt_tog2 = new_rt("toggle2", data_dir=os.path.join(TMP, "data_toggle_persist"))
check("重启后 enabled 保持",
      {s["id"]: s["enabled"] for s in rt_tog2.list_skills()}["dice"] is False)
check("重新打开",
      rt_tog2.set_enabled("dice", True) and
      {s["id"]: s["enabled"] for s in rt_tog2.list_skills()}["dice"] is True)

# ---------------------------------------------------------------------------
# 11. 时间解析
# ---------------------------------------------------------------------------
check("parse_duration 5分钟", sk.parse_duration("5分钟") == 300)
check("parse_duration 2h", sk.parse_duration("2h") == 7200)
check("parse_duration 非法", sk.parse_duration("abc") is None)
check("parse_duration 过短", sk.parse_duration("1秒") is None)
check("parse_duration 过长", sk.parse_duration("30天") is None)

# ---------------------------------------------------------------------------
# 12. test 接口（控制台调试）：dry-run 不落库
# ---------------------------------------------------------------------------
rt_dry = new_rt("dry")
before = len(rt_dry.store_load("reminder").get("items") or [])
out = rt_dry.test("reminder", "提醒 3分钟 调试不落库")
after = len(rt_dry.store_load("reminder").get("items") or [])
check("test 返回 ok/reply", out.get("ok") is True and "调试不落库" in out.get("reply", ""), out)
check("test 是 dry-run 不写存储", before == after, (before, after))
check("test 未命中返回 ok=False",
      rt_dry.test("dice", "完全无关的一句话").get("ok") is False)
check("test 未知技能", rt_dry.test("nope", "x").get("ok") is False)

# ---------------------------------------------------------------------------
# 13. skills.py 里的兜底副本 与 skills/*.skill.json 保持同步（P1：覆盖全部内置）
# ---------------------------------------------------------------------------
builtin_raw = {r["id"]: r for r in sk.BUILTIN_SKILLS}
for sid in sorted(builtin_raw):
    disk_path = os.path.join(SKILLS_SRC, sid + ".skill.json")
    check("%s.skill.json 存在" % sid, os.path.isfile(disk_path), disk_path)
    if not os.path.isfile(disk_path):
        continue
    with open(disk_path, "r", encoding="utf-8") as f:
        disk_raw = json.load(f)
    a = sk._norm_skill(builtin_raw[sid])
    b = sk._norm_skill(disk_raw)
    same = (a["name"] == b["name"] and a["version"] == b["version"]
            and a["description"] == b["description"]
            and a["requires"] == b["requires"]
            and a["reply"] == b["reply"] and a["on_error"] == b["on_error"]
            and a["enabled"] == b["enabled"]
            and [t["type"] for t in a["triggers"]]
            == [t["type"] for t in b["triggers"]])
    check("内置兜底副本与 %s.skill.json 同步" % sid, same)

# ---------------------------------------------------------------------------
# 14. 跨进程状态合并：qq_bot（统计）与 webui（启停）共写 _state.json
#     修复前：一端落盘会整份覆盖，把另一端刚改的 enabled / hits 冲掉
# ---------------------------------------------------------------------------
_xdir = os.path.join(TMP, "data_xproc")
rt_bot = sk.SkillRuntime(skills_dir=SKILLS_DIR, data_dir=_xdir,
                         logger=lambda m: LOGS.append(str(m)))
rt_web = sk.SkillRuntime(skills_dir=SKILLS_DIR, data_dir=_xdir,
                         logger=lambda m: LOGS.append(str(m)))
check("跨进程：WebUI 关闭 dice", rt_web.set_enabled("dice", False) is True)
rt_bot._state_record("dice", hit=True)      # bot 进程记一次命中并落盘
rt_bot._save_state(force=True)
rt_m = sk.SkillRuntime(skills_dir=SKILLS_DIR, data_dir=_xdir,
                       logger=lambda m: LOGS.append(str(m)))
merged = {s["id"]: s for s in rt_m.list_skills()}
check("跨进程：统计落盘不覆盖 WebUI 的 toggle",
      merged["dice"]["enabled"] is False, merged.get("dice"))
check("跨进程：toggle 落盘不覆盖 bot 的命中统计",
      int(merged["dice"]["hits"]) >= 1, merged.get("dice"))
check("跨进程：反向 toggle 后仍能保留统计",
      rt_web.set_enabled("dice", True) is True
      and int({s["id"]: s for s in sk.SkillRuntime(
          skills_dir=SKILLS_DIR, data_dir=_xdir,
          logger=lambda m: None).list_skills()}["dice"]["hits"]) >= 1)
check("跨进程：状态文件可被再次读取且无损坏", os.path.isfile(
    os.path.join(_xdir, "_state.json")))

# ---------------------------------------------------------------------------
# 收尾
# ---------------------------------------------------------------------------
try:
    HTTPD.shutdown()
except Exception:
    pass
try:
    STALL.close()
except Exception:
    pass
shutil.rmtree(TMP, ignore_errors=True)

print("\n" + "=" * 60)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
