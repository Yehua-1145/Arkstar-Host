#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1 事件类技能测试：skills.py 的 event 触发 + qq_bot 的 OneBot notice 接入。

用法：
    D:\\py\\python.exe -X utf8 tools\\test_skill_events.py

覆盖：
  1. 4 个内置事件技能加载、默认 enabled、requires/event_kinds/trigger_type
  2. 事件匹配 / 不匹配 / recall 别名 / qq_bot kind 映射
  3. 模板变量替换（group_id/user_id/user_name/operator_id/text/time）
  4. 群白名单过滤（qq_bot：不在 allowed_groups 不发；私聊白名单）
  5. 限流（per_user）
  6. dry-run（test_event 不写存储、http 不发真实请求）
  7. 没声明 send / 无群权限 -> 不发送
  8. builtin send_group / at_user / send_text / poke_reply / recall_log
  9. 事件执行失败只记 last_error、不崩溃
 10. qq_bot 完整链路：notice -> 技能 -> 复用 _send_text 发送；旧版欢迎逻辑被跳过
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time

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


TMP = tempfile.mkdtemp(prefix="arkstar_skill_events_")
SKILLS_DIR = os.path.join(TMP, "skills")
os.makedirs(SKILLS_DIR, exist_ok=True)
for n in os.listdir(SKILLS_SRC):
    if n.endswith(".skill.json"):
        shutil.copy2(os.path.join(SKILLS_SRC, n), os.path.join(SKILLS_DIR, n))


def write_skill(name, obj):
    with open(os.path.join(SKILLS_DIR, name), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def new_rt(tag, skills_dir=None):
    return sk.SkillRuntime(skills_dir=skills_dir or SKILLS_DIR,
                           data_dir=os.path.join(TMP, "data_" + tag),
                           logger=lambda m: LOGS.append(str(m)))


def ev(group_id=555, user_id=10001, user_name="小明", operator_id=0,
       target_id=0, message_id="", text=""):
    return {"group_id": group_id, "user_id": user_id,
            "user_name": user_name, "operator_id": operator_id,
            "target_id": target_id, "message_id": message_id,
            "time": "2026-12-05 18:00:00", "text": text}


def ev_ctx(event, role="member", now=1_800_000_000.0):
    return {"event": event, "group_id": event.get("group_id"),
            "uid": event.get("user_id"),
            "mtype": "group" if event.get("group_id") else "private",
            "role": role, "text": event.get("text") or "", "now": now}


# ---------------------------------------------------------------------------
# 额外测试技能（触发 kind 用 group_admin，避免和内置技能撞车）
# ---------------------------------------------------------------------------
write_skill("event_vars.skill.json", {
    "id": "event_vars", "name": "变量测试", "version": "0.0.1",
    "description": "事件变量替换",
    "requires": ["send"],
    "trigger": [{"type": "event", "kinds": ["group_admin"]}],
    "action": {"type": "template",
               "text": "G={{group_id}} U={{user_id}} N={{user_name}} "
                       "O={{operator_id}} T={{text}} TIME={{time}}"},
})
write_skill("event_nosend.skill.json", {
    "id": "event_nosend", "name": "没声明 send", "version": "0.0.1",
    "description": "requires 为空却要发消息",
    "requires": [],
    "trigger": [{"type": "event", "kinds": ["group_admin"]}],
    "action": {"type": "template", "text": "这条不该发出去"},
})
write_skill("event_http.skill.json", {
    "id": "event_http", "name": "事件 http", "version": "0.0.1",
    "description": "事件动作 http（dry-run 不真请求）",
    "requires": ["http", "send"],
    "trigger": [{"type": "event", "kinds": ["group_admin"]}],
    "action": {"type": "http", "method": "GET",
               "url": "http://127.0.0.1:1/never", "timeout": 1},
    "reply": "{{body}}",
    "on_error": "http 失败兜底",
})
write_skill("event_send_group.skill.json", {
    "id": "event_send_group", "name": "send_group", "version": "0.0.1",
    "description": "内置动作 send_group",
    "requires": ["send"],
    "trigger": [{"type": "event", "kinds": ["group_admin"]}],
    "action": {"type": "builtin", "name": "send_group",
               "text": "播报 {{user_name}}", "at_user": "{{user_id}}"},
})
write_skill("event_at_user.skill.json", {
    "id": "event_at_user", "name": "at_user", "version": "0.0.1",
    "description": "内置动作 at_user",
    "requires": ["send"],
    "trigger": [{"type": "event", "kinds": ["group_admin"]}],
    "action": {"type": "builtin", "name": "at_user",
               "text": "请查收", "user_id": "{{user_id}}"},
})
write_skill("event_send_text.skill.json", {
    "id": "event_send_text", "name": "send_text", "version": "0.0.1",
    "description": "内置动作 send_text（私聊）",
    "requires": ["send"],
    "trigger": [{"type": "event", "kinds": ["group_admin"]}],
    "action": {"type": "builtin", "name": "send_text", "mtype": "private",
               "target": "{{user_id}}", "text": "私聊你一下"},
})
write_skill("event_rate.skill.json", {
    "id": "event_rate", "name": "事件限流", "version": "0.0.1",
    "description": "per_user 限流",
    "requires": ["send"],
    "rate_limit": {"per_user": 2, "window": 60},
    "trigger": [{"type": "event", "kinds": ["group_admin"]}],
    "action": {"type": "template", "text": "限流测试"},
})
write_skill("event_owner.skill.json", {
    "id": "event_owner", "name": "仅主人", "version": "0.0.1",
    "description": "事件权限 roles",
    "requires": ["send"],
    "permissions": {"roles": ["owner"], "default_role": "member"},
    "trigger": [{"type": "event", "kinds": ["group_admin"]}],
    "action": {"type": "template", "text": "主人好"},
})
write_skill("event_recall_alias.skill.json", {
    "id": "event_recall_alias", "name": "撤回别名", "version": "0.0.1",
    "description": "kind 写 group_recall 也应命中 recall",
    "requires": ["send"],
    "trigger": [{"type": "event", "kinds": ["group_recall"]}],
    "action": {"type": "template", "text": "别名命中"},
})

print("技能目录:", SKILLS_DIR)
RT = new_rt("main")

# ---------------------------------------------------------------------------
# 1. 加载 & 默认值
# ---------------------------------------------------------------------------
by_id = {s["id"]: s for s in RT.list_skills()}
check("4 个内置事件技能已加载",
      {"group_welcome", "group_leave", "poke", "recall"} <= set(by_id), sorted(by_id))
check("welcome/leave/poke 默认 enabled=True",
      all(by_id[x]["enabled"] is True
          for x in ("group_welcome", "group_leave", "poke")),
      [by_id[x]["enabled"] for x in ("group_welcome", "group_leave", "poke")])
check("recall 默认 enabled=False", by_id["recall"]["enabled"] is False,
      by_id["recall"]["enabled"])
check("事件技能 requires 含 send",
      all("send" in by_id[x]["requires"]
          for x in ("group_welcome", "group_leave", "poke", "recall")))
check("事件技能 trigger_type=event",
      all(by_id[x]["trigger_type"] == "event"
          for x in ("group_welcome", "group_leave", "poke", "recall")))
check("event_kinds 字段正确",
      by_id["group_welcome"]["event_kinds"] == ["group_increase"]
      and by_id["group_leave"]["event_kinds"] == ["group_decrease"]
      and by_id["poke"]["event_kinds"] == ["poke"]
      and by_id["recall"]["event_kinds"] == ["recall"],
      {x: by_id[x]["event_kinds"]
       for x in ("group_welcome", "group_leave", "poke", "recall")})

# ---------------------------------------------------------------------------
# 2. 匹配 / 不匹配
# ---------------------------------------------------------------------------
ctx = ev_ctx(ev())
matched = RT.match_event("group_increase", ctx)
check("group_increase 命中 welcome",
      [m["id"] for m in matched] == ["group_welcome"], matched)
check("group_decrease 不命中 welcome",
      all(m["id"] != "group_welcome" for m in RT.match_event("group_decrease", ctx)))
check("has_event 布尔接口",
      RT.has_event("group_increase", ctx) is True
      and RT.has_event("no_such_kind", ctx) is False)
check("group_decrease 命中 leave",
      [m["id"] for m in RT.match_event("group_decrease", ctx)] == ["group_leave"])
check("未知 kind 返回空", RT.match_event("no_such_kind", ctx) == [])
# recall 默认关闭 -> recall 技能不匹配（但别名测试技能默认启用，会命中）
check("recall 默认关闭不匹配",
      "recall" not in [m["id"] for m in RT.match_event("recall", ctx)])
check("group_recall 别名命中 event_recall_alias 但不命中默认关闭的 recall",
      "event_recall_alias" in [m["id"] for m in RT.match_event("group_recall", ctx)]
      and "recall" not in [m["id"] for m in RT.match_event("group_recall", ctx)],
      RT.match_event("group_recall", ctx))
RT.set_enabled("recall", True)
check("开启后 recall 命中",
      "recall" in [m["id"] for m in RT.match_event("recall", ctx)],
      RT.match_event("recall", ctx))
check("开启后 group_recall 别名归一到 recall",
      "recall" in [m["id"] for m in RT.match_event("group_recall", ctx)])
RT.set_enabled("recall", False)
# 自定义技能 kind 匹配
check("event_vars 命中 group_admin",
      "event_vars" in [m["id"] for m in RT.match_event("group_admin", ctx)])

# ---------------------------------------------------------------------------
# 3. 模板变量替换
# ---------------------------------------------------------------------------
evv = ev(user_id=10001, user_name="小明", operator_id=10002, text="附言")
res = RT.handle_event("group_admin", ev_ctx(evv, now=1_800_000_000.0))
by_skill = {r["skill_id"]: r for r in res}
msg = (by_skill["event_vars"]["messages"] or [{}])[0]
want = ("G=555 U=10001 N=小明 O=10002 T=附言 "
        "TIME=2026-12-05 18:00:00")
check("事件模板变量全部替换", msg.get("text") == want, msg)
check("事件消息路由到群", msg.get("mtype") == "group"
      and msg.get("group_id") == 555, msg)
# 无 group_id -> 路由到私聊（hmm 事件都是群的，这里直接构造私聊 ctx）
private_ctx = {"event": ev(group_id=None, user_id=10001, user_name="小明"),
               "group_id": None, "uid": 10001, "mtype": "private",
               "role": "member", "now": 1_800_000_000.0}
pres = RT.test_event("group_welcome", "group_increase", private_ctx)
check("无群 id 时 template 事件不崩",
      "ok" in pres and isinstance(pres.get("messages"), list), pres)

# ---------------------------------------------------------------------------
# 4. 内置发送动作
# ---------------------------------------------------------------------------
ban_ctx = ev_ctx(ev(user_id=10001, user_name="小明", text=""))
res = {r["skill_id"]: r for r in RT.handle_event("group_admin", ban_ctx)}
sg = (res["event_send_group"]["messages"] or [{}])[0]
check("builtin send_group + at_user",
      sg.get("mtype") == "group" and sg.get("group_id") == 555
      and "[CQ:at,qq=10001]" in sg.get("text", "")
      and "播报 小明" in sg.get("text", ""), sg)
at = (res["event_at_user"]["messages"] or [{}])[0]
check("builtin at_user",
      at.get("mtype") == "group" and at.get("text", "").startswith(
          "[CQ:at,qq=10001] 请查收"), at)
st = (res["event_send_text"]["messages"] or [{}])[0]
check("builtin send_text 私聊",
      st.get("mtype") == "private" and st.get("uid") == 10001
      and st.get("text") == "私聊你一下", st)
# poke 随机回一句
pctx = ev_ctx(ev(user_id=999, user_name="", target_id=999))
pres = RT.handle_event("poke", pctx)
check("builtin poke_reply 有回复",
      len(pres) == 1 and bool(pres[0]["messages"])
      and pres[0]["messages"][0]["mtype"] == "group", pres)
# recall_log：默认关闭，走 test_event（绕过 enabled）验证 log+提示
RT.set_enabled("recall", True)
rres = {r["skill_id"]: r for r in RT.handle_event(
    "recall", ev_ctx(ev(user_name="小红", operator_id=10002)))}
rmsg = (rres["recall"]["messages"] or [{}])[0]
check("builtin recall_log 记录并提示",
      "小红" in rmsg.get("text", "") and "撤回" in rmsg.get("text", ""), rmsg)
check("recall_log 写了技能日志",
      any("事件 recall" in log for log in LOGS), LOGS[-3:])
RT.set_enabled("recall", False)

# ---------------------------------------------------------------------------
# 5. 限流
# ---------------------------------------------------------------------------
rt_rate = new_rt("rate")
outs = []
for _ in range(3):
    outs.extend(rt_rate.handle_event("group_admin", ev_ctx(
        ev(user_id=20001), now=1_800_000_000.0)))
limited = [r for r in outs if r["skill_id"] == "event_rate"]
check("事件限流：第 3 次被限且不发消息",
      len(limited) == 3 and limited[2]["rate_limited"] is True
      and limited[2]["messages"] == [], limited[-1])
other = [r for r in rt_rate.handle_event("group_admin", ev_ctx(
    ev(user_id=20002), now=1_800_000_000.0)) if r["skill_id"] == "event_rate"]
check("事件限流按用户隔离", other and not other[0]["rate_limited"], other)

# ---------------------------------------------------------------------------
# 6. 权限 / 无 send 能力 / 失败兜底
# ---------------------------------------------------------------------------
member = RT.handle_event("group_admin", ev_ctx(ev(), role="member"))
owner = RT.handle_event("group_admin", ev_ctx(ev(), role="owner"))
check("事件权限：member 不命中仅主人技能",
      all(r["skill_id"] != "event_owner" for r in member),
      [r["skill_id"] for r in member])
check("事件权限：owner 命中仅主人技能",
      "event_owner" in [r["skill_id"] for r in owner],
      [r["skill_id"] for r in owner])
nosend = {r["skill_id"]: r for r in RT.handle_event(
    "group_admin", ev_ctx(ev()))}
check("没声明 send -> 拒绝发送",
      nosend["event_nosend"]["ok"] is False
      and "未声明能力" in (nosend["event_nosend"]["error"] or "")
      and nosend["event_nosend"]["messages"] == [], nosend.get("event_nosend"))

rt_fail = new_rt("fail")
fails = {r["skill_id"]: r for r in rt_fail.handle_event(
    "group_admin", ev_ctx(ev()))}
check("事件 http 失败走兜底不抛异常",
      fails["event_http"]["ok"] is False
      and bool(fails["event_http"]["error"])
      and fails["event_http"]["messages"] == [], fails.get("event_http"))
stats = {s["id"]: s for s in rt_fail.list_skills()}
check("事件失败写入 last_error",
      bool(stats["event_http"]["last_error"]), stats.get("event_http"))

# ---------------------------------------------------------------------------
# 7. dry-run：test_event 不写存储、http 不发真实请求
# ---------------------------------------------------------------------------
rt_dry = new_rt("dry")
before_hits = {s["id"]: s["hits"] for s in rt_dry.list_skills()}
out = rt_dry.test_event("group_welcome", "group_increase",
                        {"event": ev(user_name="小明")})
check("test_event 返回待发消息（dry-run 不发送）",
      out.get("ok") is True and bool(out.get("messages"))
      and "欢迎 小明" in out["messages"][0]["text"], out)
out_http = rt_dry.test_event("event_http", "group_admin", {"event": ev()})
check("test_event http 是 dry-run 不真请求",
      out_http.get("ok") is True
      and "dry-run" in (out_http.get("messages") or [{}])[0].get("text", ""),
      out_http)
after_hits = {s["id"]: s["hits"] for s in rt_dry.list_skills()}
check("test_event 不计入 hits", before_hits == after_hits,
      (before_hits.get("group_welcome"), after_hits.get("group_welcome")))
check("test_event 未命中 kind 返回 ok=false",
      rt_dry.test_event("group_welcome", "poke", {"event": ev()}).get("ok") is False)
check("test_event 未知技能 ok=false",
      rt_dry.test_event("nope", "poke", {}).get("ok") is False)

# ---------------------------------------------------------------------------
# 8. qq_bot 集成用「干净技能目录」：只放源码自带 JSON，不含本测试的自定义技能
CLEAN_SKILLS = os.path.join(TMP, "clean_skills")
os.makedirs(CLEAN_SKILLS, exist_ok=True)
for n in os.listdir(SKILLS_SRC):
    if n.endswith(".skill.json"):
        shutil.copy2(os.path.join(SKILLS_SRC, n),
                     os.path.join(CLEAN_SKILLS, n))

import qq_bot as qb  # noqa: E402

qb.OWNER_UID = 424242
qb.ALLOWED_PRIVATE_UIDS = {424242}
qb.ALLOWED_GROUPS = {555}
qb.BOT_UIN = 999
qb._BOT_CFG = {"skills": {"enabled": True}}

# 8.1 kind 映射
check("kind: group_increase",
      qb._event_kind({"notice_type": "group_increase"}) == "group_increase")
check("kind: group_decrease",
      qb._event_kind({"notice_type": "group_decrease"}) == "group_decrease")
check("kind: group_admin",
      qb._event_kind({"notice_type": "group_admin"}) == "group_admin")
check("kind: poke",
      qb._event_kind({"notice_type": "notify", "sub_type": "poke"}) == "poke")
check("kind: recall",
      qb._event_kind({"notice_type": "group_recall"}) == "recall"
      and qb._event_kind({"notice_type": "friend_recall"}) == "recall")
check("kind: 普通消息/未知 notice 返回空",
      qb._event_kind({"post_type": "message"}) == ""
      and qb._event_kind({"notice_type": "group_upload"}) == "")

# 8.2 字段映射
inc = {"notice_type": "group_increase", "group_id": 555, "user_id": 10001,
       "operator_id": 10002, "self_id": 999}
ev_inc = qb._event_ctx_from_notice(inc, "group_increase")
check("映射 group_increase: user_id/group_id/operator_id",
      ev_inc["user_id"] == 10001 and ev_inc["group_id"] == 555
      and ev_inc["operator_id"] == 10002, ev_inc)
pk = {"notice_type": "notify", "sub_type": "poke", "group_id": 555,
      "user_id": 10001, "target_id": 999, "self_id": 999}
ev_pk = qb._event_ctx_from_notice(pk, "poke")
check("映射 poke: user_id=被戳，operator_id=戳的人",
      ev_pk["user_id"] == 999 and ev_pk["target_id"] == 999
      and ev_pk["operator_id"] == 10001, ev_pk)
rec = {"notice_type": "group_recall", "group_id": 555, "user_id": 10001,
       "operator_id": 10002, "message_id": 777}
ev_rec = qb._event_ctx_from_notice(rec, "recall")
check("映射 recall: operator_id/message_id",
      ev_rec["user_id"] == 10001 and ev_rec["operator_id"] == 10002
      and ev_rec["message_id"] == "777", ev_rec)

# 8.3 白名单
check("群白名单：allowed_groups 内允许",
      qb._event_allowed({"group_id": 555, "user_id": 1}) is True)
check("群白名单：不认识的群拒绝",
      qb._event_allowed({"group_id": 666, "user_id": 1}) is False)
check("私聊白名单：主人允许 / 陌生人拒绝",
      qb._event_allowed({"group_id": None, "user_id": 424242}) is True
      and qb._event_allowed({"group_id": None, "user_id": 12345}) is False)

# 8.4 预检：命中/不命中/白名单/戳的人不是机器人
RT2 = new_rt("qqbot", skills_dir=CLEAN_SKILLS)
qb._SKILL_RT["tried"] = True
qb._SKILL_RT["rt"] = RT2
pre = qb._skill_event_precheck({"notice_type": "group_increase",
                                "group_id": 555, "user_id": 10001,
                                "operator_id": 0, "self_id": 999})
check("预检命中 group_increase",
      pre is not None and pre[0] == "group_increase"
      and pre[1]["event"]["user_id"] == 10001, pre)
check("预检：不在白名单的群不处理",
      qb._skill_event_precheck({"notice_type": "group_increase",
                                "group_id": 666, "user_id": 10001,
                                "self_id": 999}) is None)
check("预检：戳的不是机器人不处理",
      qb._skill_event_precheck({"notice_type": "notify", "sub_type": "poke",
                                "group_id": 555, "user_id": 10001,
                                "target_id": 888, "self_id": 999}) is None)
check("预检：戳机器人自己 -> poke",
      (qb._skill_event_precheck({"notice_type": "notify", "sub_type": "poke",
                                 "group_id": 555, "user_id": 10001,
                                 "target_id": 999, "self_id": 999}) or [None])[0]
      == "poke")
check("预检：recall 默认关闭不处理",
      qb._skill_event_precheck({"notice_type": "group_recall",
                                "group_id": 555, "user_id": 10001,
                                "self_id": 999}) is None)
check("预检：机器人自己入群不播报",
      qb._skill_event_precheck({"notice_type": "group_increase",
                                "group_id": 555, "user_id": 999,
                                "self_id": 999}) is None)
RT2.set_enabled("recall", True)
check("预检：开启 recall 后处理",
      qb._skill_event_precheck({"notice_type": "group_recall",
                                "group_id": 555, "user_id": 10001,
                                "self_id": 999}) is not None)
RT2.set_enabled("recall", False)

# 8.5 完整链路：notice -> 技能 -> _send_text（旧版欢迎被跳过）
SENT = []


def _fake_send(ws, mtype, uid, group_id, text, timeout=15):
    SENT.append({"mtype": mtype, "uid": uid, "group_id": group_id,
                 "text": text})
    return True


def _fake_call_full(ws, action, timeout=45):
    return True, "", {"card": "小明", "nickname": "小明"}


_orig_send = qb._send_text
_orig_call_full = qb._call_full
qb._send_text = _fake_send
qb._call_full = _fake_call_full
try:
    handled = qb._skill_event_handle({"notice_type": "group_increase",
                                      "group_id": 555, "user_id": 10001,
                                      "operator_id": 0, "self_id": 999})
    check("notice 交给事件技能（True）", handled is True, handled)
    deadline = time.time() + 5
    while time.time() < deadline and not SENT:
        time.sleep(0.05)
    check("技能通过 _send_text 发出欢迎",
          len(SENT) == 1 and SENT[0]["mtype"] == "group"
          and SENT[0]["group_id"] == 555
          and "欢迎" in SENT[0]["text"] and "小明" in SENT[0]["text"],
          SENT)
    # 旧版硬编码欢迎不会重复发（_skill_event_handle 返回 True 时 notice 分支直接 return）
    time.sleep(1.0)
    check("旧版欢迎逻辑被跳过（没有第二条）", len(SENT) == 1, SENT)
finally:
    qb._send_text = _orig_send
    qb._call_full = _orig_call_full

# 8.6 白名单外的群：预检返回 None -> 走旧逻辑（这里只验证不会被技能处理）
check("白名单外的群不会被技能处理",
      qb._skill_event_handle({"notice_type": "group_increase",
                              "group_id": 666, "user_id": 10001,
                              "operator_id": 0, "self_id": 999}) is False)

# 8.7 戳机器人自己：完整链路发到群
SENT.clear()
qb._send_text = _fake_send
try:
    handled = qb._skill_event_handle({"notice_type": "notify",
                                      "sub_type": "poke", "group_id": 555,
                                      "user_id": 10001, "target_id": 999,
                                      "self_id": 999})
    deadline = time.time() + 5
    while time.time() < deadline and not SENT:
        time.sleep(0.05)
    check("poke 事件完整链路回一句",
          handled is True and len(SENT) == 1
          and SENT[0]["group_id"] == 555 and bool(SENT[0]["text"]), SENT)
finally:
    qb._send_text = _orig_send

# 8.8 friend_recall：启用后私聊提醒主人（不是私聊撤回者）
qb.ALLOWED_PRIVATE_UIDS = {424242, 10003}
RT2.set_enabled("recall", True)
SENT.clear()
qb._send_text = _fake_send
try:
    handled = qb._skill_event_handle({"notice_type": "friend_recall",
                                      "user_id": 10003, "self_id": 999})
    deadline = time.time() + 5
    while time.time() < deadline and not SENT:
        time.sleep(0.05)
    check("friend_recall 私聊提醒主人",
          handled is True and len(SENT) == 1
          and SENT[0]["mtype"] == "private"
          and SENT[0]["uid"] == 424242
          and "撤回" in SENT[0]["text"], SENT)
finally:
    qb._send_text = _orig_send
    RT2.set_enabled("recall", False)
    qb.ALLOWED_PRIVATE_UIDS = {424242}

# 8.9 skills.enabled=false：事件全部不处理（回落旧逻辑）
qb._BOT_CFG = {"skills": {"enabled": False}}
qb._SKILL_RT["tried"] = False
qb._SKILL_RT["rt"] = None
check("skills.enabled=false 时事件不处理",
      qb._skill_event_handle({"notice_type": "group_increase",
                              "group_id": 555, "user_id": 10001,
                              "self_id": 999}) is False)
qb._BOT_CFG = {"skills": {"enabled": True}}

# 8.10 事件线程并发上限（防戳一戳刷屏导致线程堆积）
_orig_run = qb._skill_event_run
qb._skill_event_run = lambda kind, ctx: time.sleep(0.3)
try:
    qb._EVENT_INFLIGHT[0] = qb._EVENT_INFLIGHT_MAX
    check("事件并发上限：满了直接丢弃",
          qb._skill_event_spawn("poke", {}) is False)
    qb._EVENT_INFLIGHT[0] = 0
    check("事件并发上限：未满可入队",
          qb._skill_event_spawn("poke", {}) is True)
    time.sleep(0.6)
    check("事件并发计数会回落", qb._EVENT_INFLIGHT[0] == 0,
          qb._EVENT_INFLIGHT[0])
finally:
    qb._skill_event_run = _orig_run
    qb._EVENT_INFLIGHT[0] = 0

# ---------------------------------------------------------------------------
# 收尾
# ---------------------------------------------------------------------------
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + "=" * 60)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
