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
for n in ("reminder.skill.json", "dice.skill.json"):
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
    check("技能数量 = 2", len(skills) == 2, skills)
    shape_ok = all(set(s) == {"id", "name", "version", "desc", "requires",
                              "enabled", "hits", "last_error"} for s in skills)
    check("技能字段符合约定", shape_ok, [sorted(s) for s in skills])
    check("内置技能 id 正确",
          {s["id"] for s in skills} == {"reminder", "dice"}, skills)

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

    # 4. 调试 test 是 dry-run：不应产生待提醒
    state_dir = os.path.join(HOME, "aibot", "skills_data")
    reminder_store = os.path.join(state_dir, "reminder.json")
    check("test 未写技能存储", not os.path.exists(reminder_store), reminder_store)
finally:
    SERVER.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)

print("\n" + "=" * 60)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
