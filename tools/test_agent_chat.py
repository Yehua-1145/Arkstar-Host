#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轻量 Agent 接口测试（POST /api/agent/chat 的宿主侧逻辑）。

用法：
    D:\\py\\python.exe -X utf8 tools\\test_agent_chat.py

覆盖：
  1. 技能命中（skills，不调模型）
  2. 插件中间人命中（broker）
  3. 能力路由命中（capability，仅命令消息）
  4. exp.4：能力分发只处理命令消息（默认 "/" 开头 / caps.dispatch_prefixes 可配），
     普通聊天跳过 dispatch 直接走模型；框架返回 DSML 工具调用原文按 miss 回退模型
  5. 模型命中（model，纯文本、无工具、无历史）
  6. 全失败 / 模型不可用 / 模型超时 -> 结构化失败，不抛异常
  7. 非法参数（空文本/超长/is_group 无 group_id/ctx 非 dict）
  8. 全程不发 QQ 消息、不写 QQ 历史
  9. qq_bot 收消息路径与 API 共用 agent_reply（源码顺序 + 不重复分发）
"""

import inspect
import os
import sys
import tempfile
import time

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIBOT = os.path.join(SRC, "aibot")
# 隔离宿主配置目录：不让测试读写真实 config.json（能力分发前缀走默认值 "/"）
os.environ.setdefault("BOTAGENT_HOME_ROOT", tempfile.mkdtemp(prefix="arkstar_agent_test_"))
sys.path.insert(0, AIBOT)

import qq_bot as qb  # noqa: E402
import agent as ag  # noqa: E402

PASS = 0
FAIL = 0
COUNTS = {"skill": 0, "broker": 0, "caps": 0, "reply": 0, "send": 0, "hist": 0}
CAPTURED = {}


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s  %s" % (name, str(detail)[:300]))


def _reset():
    for k in COUNTS:
        COUNTS[k] = 0
    CAPTURED.clear()


def _patch(skill=None, broker=None, caps=None, broker_enabled=False, model=None):
    _reset()

    def _skill(text, mtype, uid, group_id, role=None):
        COUNTS["skill"] += 1
        CAPTURED["skill"] = {"text": text, "mtype": mtype, "uid": uid,
                             "group_id": group_id, "role": role}
        return skill

    def _broker(text, mtype, uid, group_id, at_me, **kw):
        COUNTS["broker"] += 1
        CAPTURED["broker"] = {"at_me": at_me, "group_id": group_id, "ctx": kw}
        return broker

    def _caps(text, mtype, uid, group_id, at_me, source="builtin", **kw):
        COUNTS["caps"] += 1
        CAPTURED["caps"] = {"at_me": at_me, "source": source, "ctx": kw}
        return caps

    def _model_fn(task=None, **kw):
        COUNTS.setdefault("model", 0)
        COUNTS["model"] += 1
        CAPTURED["model"] = {"task": task, "kwargs": kw}
        if model is None:
            return "模型回复"
        return model(task, **kw) if callable(model) else model

    qb._skill_reply = _skill
    qb._broker_reply = _broker
    qb._caps_reply = _caps
    qb._broker_enabled = lambda: broker_enabled
    qb.agent.run_agent = _model_fn


_ORIG = (qb._skill_reply, qb._broker_reply, qb._caps_reply,
         qb._broker_enabled, qb.agent.run_agent)
_ORIG_REPLY, _ORIG_SEND, _ORIG_HIST = qb._reply, qb._send_text, qb._hist_push


def _install_quiet_senders():
    def _no_reply(*a, **k):
        COUNTS["reply"] += 1

    def _no_send(*a, **k):
        COUNTS["send"] += 1

    def _no_hist(*a, **k):
        COUNTS["hist"] += 1

    qb._reply = _no_reply
    qb._send_text = _no_send
    qb._hist_push = _no_hist


def _restore():
    (qb._skill_reply, qb._broker_reply, qb._caps_reply,
     qb._broker_enabled, qb.agent.run_agent) = _ORIG
    qb._reply, qb._send_text, qb._hist_push = _ORIG_REPLY, _ORIG_SEND, _ORIG_HIST


RESULT_KEYS = {"ok", "reply", "handled_by", "via", "error"}
CTX = {"user_id": 10001, "group_id": 0, "is_group": False, "at_me": False,
       "sender": {"name": "张三", "role": "member"}, "platform": "koishi"}

try:
    _install_quiet_senders()

    # ------------------------------------------------------------------
    # 1. 非法参数：结构化失败，不抛异常
    # ------------------------------------------------------------------
    _patch()
    for bad in (None, "", "   "):
        out = qb.agent_reply(bad, CTX)
        check("非法参数 text=%r -> ok=false" % (bad,),
              out.get("ok") is False and RESULT_KEYS <= set(out), out)
    check("空文本不触发任何阶段",
          COUNTS["skill"] == 0 and COUNTS["broker"] == 0
          and COUNTS["caps"] == 0, COUNTS)
    out = qb.agent_reply("x" * 4001, CTX)
    check("超长文本被拒", out.get("ok") is False
          and "太长" in out.get("error", ""), out)
    out = qb.agent_reply("你好", {"is_group": True, "group_id": 0})
    check("is_group=true 缺 group_id 被拒",
          out.get("ok") is False and "group_id" in out.get("error", ""), out)
    out = qb.agent_reply("你好", "not-a-dict-context")
    check("ctx 非 dict 不崩", isinstance(out, dict) and out.get("ok") is True, out)

    # ------------------------------------------------------------------
    # 2. 技能命中：不调模型，handled_by=skills
    # ------------------------------------------------------------------
    _patch(skill={"skill_id": "dice", "reply": "🎲 你掷出了 4 点", "error": ""})
    out = qb.agent_reply("骰子", CTX)
    check("技能命中 ok=true", out.get("ok") is True, out)
    check("技能命中 handled_by=skills / via=dice",
          out.get("handled_by") == "skills" and out.get("via") == "dice", out)
    check("技能命中不再调 broker/caps/模型",
          COUNTS["broker"] == 0 and COUNTS["caps"] == 0
          and COUNTS.get("model", 0) == 0, COUNTS)
    check("技能命中上下文正确",
          CAPTURED["skill"]["uid"] == 10001
          and CAPTURED["skill"]["mtype"] == "private"
          and CAPTURED["skill"]["group_id"] is None, CAPTURED.get("skill"))

    # ------------------------------------------------------------------
    # 3. 插件中间人命中
    # ------------------------------------------------------------------
    _patch(broker={"reply": "来自 AstrBot 的回复", "via": "astrbot",
                   "handled_by": "astrbot"})
    out = qb.agent_reply("查一下天气", CTX)
    check("broker 命中 handled_by=broker / via=astrbot",
          out.get("ok") is True and out.get("handled_by") == "broker"
          and out.get("via") == "astrbot", out)
    check("broker 命中不再调 caps/模型",
          COUNTS["caps"] == 0 and COUNTS.get("model", 0) == 0, COUNTS)
    check("broker 收到 at_me 参数", CAPTURED["broker"]["at_me"] is False,
          CAPTURED.get("broker"))
    check("broker 收到 v1 sender（name/role=member）",
          CAPTURED["broker"]["ctx"].get("sender")
          == {"name": "张三", "role": "member"}, CAPTURED.get("broker"))

    # ------------------------------------------------------------------
    # 4. 能力路由命中（broker 关闭时才走；exp.4 起只有命令消息才会尝试）
    # ------------------------------------------------------------------
    _patch(caps={"reply": "来自 NoneBot2 的能力", "via": "nonebot2",
                 "handled_by": "nonebot2"}, broker_enabled=False)
    out = qb.agent_reply("/执行某个能力", CTX)
    check("命令消息 caps 命中 handled_by=capability / via=nonebot2",
          out.get("ok") is True and out.get("handled_by") == "capability"
          and out.get("via") == "nonebot2", out)
    check("caps 命中不再调模型", COUNTS.get("model", 0) == 0, COUNTS)
    check("caps 收到 source=agent_api",
          CAPTURED["caps"].get("source") == "agent_api", CAPTURED.get("caps"))

    _patch(caps={"reply": "不该被调用", "via": "x"}, broker_enabled=True,
           model="模型兜底")
    out = qb.agent_reply("/某能力", CTX)
    check("broker 开启时不走 caps（与 qq_bot 一致）",
          COUNTS["caps"] == 0 and out.get("handled_by") == "model", (COUNTS, out))

    # ------------------------------------------------------------------
    # 4b. exp.4：能力分发只处理命令消息 + DSML 脏回复回退
    # ------------------------------------------------------------------
    _patch(caps={"reply": "不该被调用", "via": "nonebot2"},
           broker_enabled=False, model="普通聊天走模型")
    out = qb.agent_reply("晚上好呀", CTX)
    check("普通聊天（无命令前缀）不触发能力分发",
          COUNTS["caps"] == 0 and out.get("handled_by") == "model"
          and out.get("reply") == "普通聊天走模型", (COUNTS, out))
    check("默认命令前缀是 '/'",
          qb.DEFAULT_CAPS_DISPATCH_PREFIXES == ["/"]
          and qb.caps_dispatch_prefixes() == ["/"], qb.caps_dispatch_prefixes())
    check("caps_dispatch_allowed：/ 开头命中", qb.caps_dispatch_allowed("/帮助"))
    check("caps_dispatch_allowed：@机器人 + / 开头命中",
          qb.caps_dispatch_allowed("[CQ:at,qq=1] /帮助"))
    check("caps_dispatch_allowed：全角 ／ 开头命中",
          qb.caps_dispatch_allowed("／帮助"))
    check("caps_dispatch_allowed：普通聊天不命中",
          not qb.caps_dispatch_allowed("晚上好呀"))
    check("caps_dispatch_allowed：skill 文本不命中",
          not qb.caps_dispatch_allowed("来张图"))

    _orig_live = qb._caps_live_conf
    try:
        qb._caps_live_conf = lambda: {"enabled": True,
                                      "dispatch_prefixes": ["!", "＃"]}
        check("caps.dispatch_prefixes 可自定义（! 开头）",
              qb.caps_dispatch_prefixes() == ["!", "＃"]
              and qb.caps_dispatch_allowed("!ping")
              and not qb.caps_dispatch_allowed("/help"),
              qb.caps_dispatch_prefixes())
        qb._caps_live_conf = lambda: {"enabled": True, "dispatch_prefixes": []}
        check("caps.dispatch_prefixes=[] 关闭能力分发",
              qb.caps_dispatch_prefixes() == []
              and not qb.caps_dispatch_allowed("/help"), qb.caps_dispatch_prefixes())
    finally:
        qb._caps_live_conf = _orig_live
    check("前缀配置非法值回退默认 /",
          qb.caps_dispatch_prefixes() == ["/"], qb.caps_dispatch_prefixes())

    # DSML：dispatch 命中但框架把工具调用原文当回复 -> 视为 miss，继续走模型
    for marker in ("<||DSML||>tool_calls", "｜｜DSML｜｜参数", "<|DSML|>x"):
        check("looks_like_tool_call_raw 识别 %r" % marker,
              qb.looks_like_tool_call_raw(marker))
    check("正常中文回复不是工具调用原文",
          not qb.looks_like_tool_call_raw("今天天气不错，出去走走吧"))
    _patch(caps={"reply": "<||DSML||>调用工具 send_image", "via": "nonebot2"},
           broker_enabled=False, model="模型兜底回复")
    out = qb.agent_reply("/来张图 猫", CTX)
    check("DSML 脏回复按 miss 继续走模型",
          COUNTS["caps"] == 1 and out.get("handled_by") == "model"
          and out.get("reply") == "模型兜底回复", (COUNTS, out))

    # ------------------------------------------------------------------
    # 5. 模型命中：纯文本、无工具、无历史
    # ------------------------------------------------------------------
    _patch(model="你好呀，我是本鱼")
    out = qb.agent_reply("你好", CTX)
    check("模型命中 ok=true / handled_by=model",
          out.get("ok") is True and out.get("handled_by") == "model"
          and out.get("reply") == "你好呀，我是本鱼", out)
    kw = CAPTURED["model"]["kwargs"]
    check("模型阶段 no_tools=True（不发 QQ 消息/不调工具）",
          kw.get("no_tools") is True, kw)
    check("模型阶段 mode=normal / restricted=True(member)",
          kw.get("mode") == "normal" and kw.get("restricted") is True, kw)
    check("模型阶段不传历史（群聊最小上下文）",
          "history" not in kw or kw.get("history") is None, kw)
    check("模型阶段 turn_ctx 标记 agent_api",
          isinstance(kw.get("turn_ctx"), dict)
          and kw["turn_ctx"].get("agent_api") is True, kw.get("turn_ctx"))

    _patch(model="ok")
    out = qb.agent_reply("你好", {"user_id": 424242, "sender": {"role": "owner"}})
    check("主人角色 restricted=False",
          CAPTURED["model"]["kwargs"].get("restricted") is False,
          CAPTURED["model"]["kwargs"])

    _patch(broker={"reply": "主人命令", "via": "astrbot",
                   "handled_by": "astrbot"})
    qb.agent_reply("管理命令", {"user_id": 424242,
                               "sender": {"role": "owner"}})
    check("主人角色 owner 透传给 broker（AstrBot 桥据此给管理员权限）",
          CAPTURED["broker"]["ctx"].get("sender", {}).get("role") == "owner",
          CAPTURED.get("broker"))

    # ------------------------------------------------------------------
    # 6. 全失败 / 模型不可用 / 超时
    # ------------------------------------------------------------------
    def _raise(task=None, **kw):
        raise RuntimeError("没有 API Key")

    _patch(model=_raise)
    out = qb.agent_reply("你好", CTX)
    check("模型异常 -> ok=false 且 error 有摘要",
          out.get("ok") is False and "模型不可用" in out.get("error", ""), out)

    _patch(model="(本鱼卡了一下：接口鉴权出问题了（key 失效？）)")
    out = qb.agent_reply("你好", CTX)
    check("模型返回错误文本 -> ok=false",
          out.get("ok") is False and "本鱼卡了一下" in out.get("error", ""), out)

    def _slow(task=None, **kw):
        time.sleep(2.0)
        return "慢回复"

    _patch(model=_slow)
    t0 = time.time()
    out = qb.agent_reply("你好", CTX, timeout=1)
    elapsed = time.time() - t0
    check("模型超时 -> ok=false 且 error 含超时",
          out.get("ok") is False and "超时" in out.get("error", ""), out)
    check("超时按 timeout 返回（未一直阻塞）", elapsed < 1.9, elapsed)
    check("超时结果结构完整", RESULT_KEYS <= set(out), out)

    # ------------------------------------------------------------------
    # 7. 全程不发 QQ 消息、不写 QQ 历史
    # ------------------------------------------------------------------
    COUNTS["reply"] = COUNTS["send"] = COUNTS["hist"] = 0
    _patch(skill={"skill_id": "dice", "reply": "🎲", "error": ""})
    qb.agent_reply("骰子", CTX)
    _patch(model="聊两句")
    qb.agent_reply("你好", CTX)
    check("技能/模型命中都不发 QQ 消息",
          COUNTS["reply"] == 0 and COUNTS["send"] == 0, COUNTS)
    check("不写 QQ 对话历史", COUNTS["hist"] == 0, COUNTS)

    # ------------------------------------------------------------------
    # 8. 与 qq_bot 收消息路径共用（源码检查）
    # ------------------------------------------------------------------
    src_proc = inspect.getsource(qb._process_one)
    check("_process_one 调用 agent_reply",
          "agent_reply(" in src_proc)
    check("_process_one 不再重复技能/中间人/能力分发",
          "_skill_dispatch(" not in src_proc
          and "_broker_dispatch(" not in src_proc
          and "_caps_dispatch(" not in src_proc)
    src_chain = inspect.getsource(qb.agent_reply)
    idx = [src_chain.find(x) for x in ("_skill_reply(", "_broker_reply(",
                                       "_caps_reply(", "_agent_model_reply(")]
    check("agent_reply 链路顺序：技能→中间人→能力→模型",
          all(i > 0 for i in idx) and idx == sorted(idx), idx)
    out = qb.agent_reply("骰子", CTX, deferred=True)
    check("deferred=True 未命中时告知由调用方调模型",
          out.get("handled_by") == "model" and out.get("deferred") is True, out)

    # ------------------------------------------------------------------
    # 9. agent.py：no_tools 真正关掉工具下发
    # ------------------------------------------------------------------
    ag.set_restricted(False, False)
    ag._TLS.no_tools = False
    check("默认会下发工具", len(ag._tools_for_session()) > 0)
    ag._TLS.no_tools = True
    check("no_tools=True 时工具列表为空", ag._tools_for_session() == [])
    check("no_tools=True 时工具执行被拒",
          "不开放工具" in ag.execute_tool("run_shell", {"cmd": "id"}))
    ag._TLS.no_tools = False

    # ------------------------------------------------------------------
    # 10. 模型并发上限：满了快速失败（防止超时后线程堆积）
    # ------------------------------------------------------------------
    _patch(model="并发测试")
    qb._AGENT_MODEL_INFLIGHT[0] = qb._AGENT_MODEL_MAX
    try:
        out = qb.agent_reply("你好", CTX)
        check("模型并发满了 -> ok=false 且提示繁忙",
              out.get("ok") is False and "繁忙" in out.get("error", ""), out)
    finally:
        qb._AGENT_MODEL_INFLIGHT[0] = 0
    out = qb.agent_reply("你好", CTX)
    check("并发空位恢复后正常返回",
          out.get("ok") is True and out.get("handled_by") == "model", out)
    deadline = time.time() + 2
    while time.time() < deadline and qb._AGENT_MODEL_INFLIGHT[0] != 0:
        time.sleep(0.02)
    check("模型返回后并发计数回落", qb._AGENT_MODEL_INFLIGHT[0] == 0,
          qb._AGENT_MODEL_INFLIGHT[0])

finally:
    _restore()

print("\n" + "=" * 60)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
