#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WebUI 技能 API 冒烟测试（本机 127.0.0.1 临时端口，不启动正式控制台）。

用法：
    D:\\py\\python.exe -X utf8 tools\\test_webui_skills_api.py

验证 GET /api/skills、POST /api/skill/toggle、POST /api/skill/test 的形状。
注意：本机回环地址沿用现有规则免 token；外网访问仍要 token。
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.request

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIBOT = os.path.join(SRC, "aibot")

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s  %s" % (name, str(detail)[:300]))


TMP = tempfile.mkdtemp(prefix="arkstar_webui_skills_")
HOME = os.path.join(TMP, "home")
SKILLS = os.path.join(HOME, "aibot", "skills")
os.makedirs(SKILLS, exist_ok=True)
for n in os.listdir(os.path.join(AIBOT, "skills")):
    if n.endswith(".skill.json"):
        shutil.copy2(os.path.join(AIBOT, "skills", n), os.path.join(SKILLS, n))

# webui / skills 都按这个根找 files/aibot（测试用临时目录，不碰源码数据）
os.environ["BOTAGENT_HOME_ROOT"] = HOME
sys.path.insert(0, AIBOT)

import webui  # noqa: E402

SERVER = webui.ThreadedHTTPServer(("127.0.0.1", 0), webui.Handler)
PORT = SERVER.server_address[1]
threading.Thread(target=SERVER.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % PORT


def _request(path, method="GET", body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(BASE + path, data=data, headers=headers,
                                 method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


try:
    # 1. GET /api/skills
    d = _request("/api/skills")
    check("GET /api/skills ok=true", d.get("ok") is True, d)
    skills = d.get("skills") or []
    disk_ids = set()
    for fn in os.listdir(SKILLS):
        if fn.endswith(".skill.json"):
            with open(os.path.join(SKILLS, fn), encoding="utf-8") as f:
                disk_ids.add(json.load(f)["id"])
    check("技能数量 = 磁盘技能数", len(skills) == len(disk_ids),
          [s.get("id") for s in skills])
    shape_ok = all(set(s) == {"id", "name", "version", "desc", "requires",
                              "enabled", "hits", "last_error", "trigger_type",
                              "trigger_types", "event_kinds"} for s in skills)
    check("技能字段符合约定", shape_ok, [sorted(s) for s in skills])
    check("内置技能 id 正确",
          {s["id"] for s in skills} == disk_ids,
          [s.get("id") for s in skills])
    by_id = {s["id"]: s for s in skills}
    check("event 技能 trigger_type=event / event_kinds",
          by_id["group_welcome"]["trigger_type"] == "event"
          and by_id["group_welcome"]["event_kinds"] == ["group_increase"]
          and "send" in by_id["group_welcome"]["requires"], by_id["group_welcome"])
    check("recall 默认关闭",
          by_id["recall"]["enabled"] is False, by_id["recall"])
    check("welcome/leave/poke 默认开启",
          by_id["group_welcome"]["enabled"] is True
          and by_id["group_leave"]["enabled"] is True
          and by_id["poke"]["enabled"] is True,
          [by_id[k]["enabled"] for k in ("group_welcome", "group_leave", "poke")])

    # 2. POST /api/skill/toggle
    d = _request("/api/skill/toggle", "POST", {"id": "dice", "enabled": False})
    check("toggle 返回 ok=true", d.get("ok") is True, d)
    after = {s["id"]: s for s in _request("/api/skills")["skills"]}
    check("toggle 后 dice.enabled=False", after["dice"]["enabled"] is False, after)
    d = _request("/api/skill/toggle", "POST", {"id": "dice", "enabled": True})
    check("toggle 恢复", d.get("ok") is True, d)
    d = _request("/api/skill/toggle", "POST", {"id": "no-such", "enabled": True})
    check("未知技能 toggle 返回 ok=false", d.get("ok") is False, d)

    # 3. POST /api/skill/test
    d = _request("/api/skill/test", "POST",
                 {"id": "reminder", "text": "提醒 5分钟 喝水"})
    check("test 提醒 ok=true", d.get("ok") is True and "喝水" in d.get("reply", ""), d)
    d = _request("/api/skill/test", "POST", {"id": "dice", "text": "骰子"})
    check("test 骰子 ok=true", d.get("ok") is True and "🎲" in d.get("reply", ""), d)
    d = _request("/api/skill/test", "POST",
                 {"id": "dice", "text": "完全无关的一句话"})
    check("test 未命中 ok=false", d.get("ok") is False, d)
    d = _request("/api/skill/test", "POST", {"id": "reminder", "text": ""})
    check("test 缺 text 返回错误", d.get("ok") is False, d)

    # 3.5 POST /api/skill/test_event（事件技能 dry-run）
    d = _request("/api/skill/test_event", "POST",
                 {"id": "group_welcome", "kind": "group_increase",
                  "ctx": {"group_id": 555, "user_id": 10001,
                          "user_name": "小明", "operator_id": 0}})
    msgs = d.get("messages") or []
    check("test_event 欢迎 ok=true 且带 @",
          d.get("ok") is True and bool(msgs)
          and "小明" in msgs[0].get("text", "")
          and "[CQ:at,qq=10001]" in msgs[0].get("text", ""), d)
    d = _request("/api/skill/test_event", "POST",
                 {"id": "group_welcome", "kind": "group_decrease",
                  "ctx": {"group_id": 555, "user_id": 10001}})
    check("test_event kind 不匹配 ok=false", d.get("ok") is False, d)
    d = _request("/api/skill/test_event", "POST",
                 {"id": "recall", "kind": "recall",
                  "ctx": {"group_id": 555, "user_id": 10001,
                          "user_name": "小红"}})
    msgs = d.get("messages") or []
    check("test_event 可调试默认关闭的 recall",
          d.get("ok") is True and bool(msgs)
          and "小红" in msgs[0].get("text", ""), d)
    d = _request("/api/skill/test_event", "POST",
                 {"id": "no-such", "kind": "poke", "ctx": {}})
    check("test_event 未知技能 ok=false", d.get("ok") is False, d)
    d = _request("/api/skill/test_event", "POST", {"id": "poke"})
    check("test_event 缺 kind ok=false", d.get("ok") is False, d)

    # 4. 调试 test 是 dry-run：不应产生待提醒
    state_dir = os.path.join(HOME, "aibot", "skills_data")
    reminder_store = os.path.join(state_dir, "reminder.json")
    check("test 未写技能存储", not os.path.exists(reminder_store), reminder_store)

    # 5. POST /api/agent/chat（宿主 agent_reply 用 mock，只验 API 契约/透传）
    import qq_bot as _qb
    _seen = {}

    def _fake_agent(text, ctx=None, timeout=60, deferred=False):
        _seen.update({"text": text, "ctx": ctx, "timeout": timeout,
                      "deferred": deferred})
        if not str(text or "").strip():
            return {"ok": False, "reply": "", "handled_by": "none",
                    "via": "", "error": "text 不能为空"}
        return {"ok": True, "reply": "你好呀", "handled_by": "model",
                "via": "", "error": ""}

    _orig_agent = _qb.agent_reply
    _qb.agent_reply = _fake_agent
    try:
        d = _request("/api/agent/chat", "POST", {
            "text": "你好", "user_id": 10001, "group_id": 0,
            "is_group": False, "at_me": False,
            "sender": {"name": "张三", "role": "member"},
            "platform": "koishi"})
        check("POST /api/agent/chat ok/reply",
              d.get("ok") is True and d.get("reply") == "你好呀"
              and d.get("handled_by") == "model", d)
        check("API 透传给 qq_bot.agent_reply",
              _seen.get("text") == "你好"
              and _seen["ctx"].get("platform") == "koishi"
              and _seen["ctx"].get("user_id") == 10001
              and _seen["ctx"].get("sender", {}).get("name") == "张三"
              and _seen.get("timeout") == 60 and _seen.get("deferred") is False,
              _seen)
        d = _request("/api/agent/chat", "POST", {"text": ""})
        check("agent/chat 空文本 ok=false",
              d.get("ok") is False and "空" in d.get("error", ""), d)
        d = _request("/api/agent/chat", "POST", ["not", "an", "object"])
        check("agent/chat 非对象 ok=false",
              d.get("ok") is False and "对象" in d.get("error", ""), d)
        d = _request("/api/agent/chat", "POST",
                     {"text": "hi", "timeout": "bad"})
        check("agent/chat timeout 非法时回落 60",
              d.get("ok") is True and _seen.get("timeout") == 60, d)

        def _boom(*a, **k):
            raise RuntimeError("boom")

        _qb.agent_reply = _boom
        d = _request("/api/agent/chat", "POST", {"text": "hi"})
        check("agent 抛异常 -> 结构化失败不 500",
              d.get("ok") is False and "agent" in d.get("error", ""), d)
    finally:
        _qb.agent_reply = _orig_agent

    # 6. 页面 token 注入：远程未鉴权不泄露 token（修复 GET / 白送 token）
    fake = object.__new__(webui.Handler)
    fake.client_address = ("203.0.113.9", 40000)
    fake.headers = {}
    fake.path = "/"
    page_remote = fake._page_for()
    check("远程未授权页面不含 token",
          webui.TOKEN not in page_remote and "__TOKEN__" not in page_remote,
          page_remote[:80])
    fake.headers = {"X-Token": webui.TOKEN}
    check("远程带正确 token 时页面可注入",
          webui.TOKEN in fake._page_for())
    fake.client_address = ("127.0.0.1", 40001)
    check("本机回环页面注入 token（App 自动登录不受影响）",
          webui.TOKEN in fake._page_for())
finally:
    SERVER.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)

print("\n" + "=" * 60)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
