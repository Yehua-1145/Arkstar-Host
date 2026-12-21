#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模拟 QQ 机器人消息分发，验证 qq_bot.py 里的技能挂载点（不启动真容器）。

用法：
    D:\\py\\python.exe -X utf8 tools\\test_skill_dispatch.py

验证内容：
  1. _process_one 里技能分发在 agent.run_agent 之前（源码顺序）
  2. 私聊「提醒 5分钟 喝水」命中 -> _reply 被调用且内容正确，不再走模型
  3. 普通聊天不命中 -> 返回 False（继续走模型）
  4. 群聊未 @ 机器人 -> 不入队（沿用现有群规则）；@ 了才入队
  5. config.json 的 skills.enabled=false -> 技能整体关闭
  6. main() 里启动了技能定时线程
"""

import inspect
import json
import os
import queue
import shutil
import sys
import tempfile

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIBOT = os.path.join(SRC, "aibot")
sys.path.insert(0, AIBOT)

import qq_bot as qb  # noqa: E402
import skills as sk  # noqa: E402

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


TMP = tempfile.mkdtemp(prefix="arkstar_dispatch_test_")
REPLIES = []


def _fake_reply(ws, mtype, uid, group_id, text):
    REPLIES.append({"mtype": mtype, "uid": uid, "group_id": group_id,
                    "text": text})
    return True


class _WS(object):
    def send(self, *args, **kwargs):
        return None


def _drain_queue():
    while True:
        try:
            qb._Q.get_nowait()
        except queue.Empty:
            return


def _feed_group(raw, uid=10001, gid=555, self_id=999):
    data = {"post_type": "message", "message_type": "group",
            "group_id": gid, "user_id": uid, "self_id": self_id,
            "raw_message": raw, "message": []}
    qb.on_message(_WS(), json.dumps(data, ensure_ascii=False))


# ---- 0. 测试环境 ----
qb.OWNER_UID = 424242                        # 让测试 uid 不是主人
qb.ALLOWED_PRIVATE_UIDS = {424242}
qb.ALLOWED_GROUPS = {555}
qb.BOT_UIN = 999
qb._in_quiet_hours = lambda hour=None: False  # 避免测试恰好落在免打扰时段
qb._reply = _fake_reply
_drain_queue()

rt = sk.SkillRuntime(data_dir=os.path.join(TMP, "data"),
                     logger=lambda m: None)
qb._SKILL_RT["tried"] = True
qb._SKILL_RT["rt"] = rt

print("已加载技能:", [s["id"] for s in rt.list_skills()])
check("技能加载成功", {s["id"] for s in rt.list_skills()} >= {"reminder", "dice"})

# ---- 1. 挂载顺序：共用 agent_reply 链路先于模型 ----
src_proc = inspect.getsource(qb._process_one)
i_chain = src_proc.find("agent_reply(")
i_agent = src_proc.find("agent.run_agent(")
check("_process_one 调用共用链路 agent_reply", i_chain > 0, i_chain)
check("共用链路在模型调用之前",
      i_chain > 0 and i_agent > 0 and i_chain < i_agent,
      (i_chain, i_agent))
check("_process_one 不再自己重复技能/中间人/能力分发",
      "_skill_dispatch(" not in src_proc
      and "_broker_dispatch(" not in src_proc
      and "_caps_dispatch(" not in src_proc,
      src_proc.count("_dispatch("))
src_chain = inspect.getsource(qb.agent_reply)
i_sk = src_chain.find("_skill_reply(")
i_br = src_chain.find("_broker_reply(")
i_cp = src_chain.find("_caps_reply(")
i_md = src_chain.find("_agent_model_reply(")
check("agent_reply 链路顺序：技能→中间人→能力→模型",
      0 < i_sk < i_br < i_cp < i_md, (i_sk, i_br, i_cp, i_md))
src_main = inspect.getsource(qb.main)
check("main() 启动技能定时线程", "_skill_timer_loop" in src_main)
check("技能定时函数存在", callable(getattr(qb, "_skill_timer_loop", None)))

# ---- 2. 私聊提醒命中 ----
REPLIES.clear()
handled = qb._skill_dispatch(None, "private", 10001, None, "提醒 5分钟 喝水")
check("私聊提醒返回已处理 True", handled is True, handled)
check("命中后只回一条", len(REPLIES) == 1, REPLIES)
check("回复内容含提醒与喝水",
      bool(REPLIES) and "喝水" in REPLIES[0]["text"]
      and "提醒" in REPLIES[0]["text"], REPLIES)
check("回复发到私聊对应用户",
      bool(REPLIES) and REPLIES[0]["mtype"] == "private"
      and REPLIES[0]["uid"] == 10001, REPLIES)

# ---- 3. 普通聊天不命中 ----
REPLIES.clear()
handled = qb._skill_dispatch(None, "private", 10001, None,
                             "今天有什么好吃的推荐吗")
check("普通聊天返回 False（继续走模型）", handled is False, handled)
check("普通聊天不产生技能回复", REPLIES == [], REPLIES)

# ---- 4. 群聊规则：默认要 @ ----
REPLIES.clear()
_drain_queue()
_feed_group("提醒 5分钟 喝水")                 # 没 @
check("群聊未 @ 机器人 -> 不入队", qb._Q.qsize() == 0, qb._Q.qsize())
_feed_group("[CQ:at,qq=999] 提醒 5分钟 喝水")  # @ 了
check("群聊 @ 机器人 -> 入队", qb._Q.qsize() == 1, qb._Q.qsize())
item = qb._Q.get_nowait()
qb._Q.task_done()
check("入队的是技能消息", "提醒" in (item.get("raw") or ""), item)
# 消费端：入队项交给技能分发
REPLIES.clear()
handled = qb._skill_dispatch(item.get("ws"), item.get("mtype"),
                             item.get("uid"), item.get("group_id"),
                             qb.re.sub(r"\[CQ:[^\]]+\]", "",
                                       item.get("raw") or "").strip())
check("入队消息命中技能并回群",
      handled is True and bool(REPLIES) and REPLIES[0]["mtype"] == "group"
      and REPLIES[0]["group_id"] == 555, REPLIES)

# ---- 5. 群聊技能回复发回群 ----
REPLIES.clear()
handled = qb._skill_dispatch(None, "group", 10002, 555, "骰子")
check("群聊骰子命中", handled is True and bool(REPLIES), REPLIES)
check("群聊回复目标是群",
      bool(REPLIES) and REPLIES[0]["mtype"] == "group"
      and REPLIES[0]["group_id"] == 555, REPLIES)

# ---- 6. config 开关 skills.enabled ----
old_cfg = qb._BOT_CFG
qb._BOT_CFG = {"skills": {"enabled": False}}
check("skills.enabled=false 时开关关闭", qb._skills_enabled() is False)
check("skills.enabled=false 时不加载运行时", qb._skills_runtime() is None)
REPLIES.clear()
check("skills.enabled=false 时不分发",
      qb._skill_dispatch(None, "private", 10001, None, "骰子") is False)
qb._BOT_CFG = old_cfg
qb._BOT_CFG = {"skills": {"enabled": True}}
check("skills.enabled=true 时开关打开", qb._skills_enabled() is True)
qb._BOT_CFG = old_cfg
qb._SKILL_RT["tried"] = True
qb._SKILL_RT["rt"] = rt

# ---- 收尾 ----
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + "=" * 60)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
