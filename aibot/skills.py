#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Arkstar 技能（Skill）运行时 —— P0 第一版。

对应 docs/skill-library-plan.md 第 2/3/4 节，只做声明式技能，不做脚本沙箱：

  · 技能文件：files/aibot/skills/*.skill.json（v0 用 JSON，不引第三方依赖）
  · 触发类型：regex（命名组）/ keyword（包含词）/ command（前缀+命令名）/
              timer（P0 只做简单 interval，由 qq_bot 定时线程 tick）
  · 动作类型：http（urllib，GET/POST，模板变量 {{name}}，超时/失败走 on_error）/
              builtin（time / dice / echo / reminder_set / reminder_check）/
              template（直接回模板文本）
  · 能力声明：requires 只能是 llm / http / storage；动作要用的能力没声明 -> 直接拒绝
  · 权限：permissions.roles；限流：rate_limit.per_user 次 / window 秒
  · 每技能独立存储：files/aibot/skills_data/<id>.json
  · 运行状态（enabled / hits / last_error）：files/aibot/skills_data/_state.json
  · 任何异常只写日志 + last_error，绝不向外抛，搞崩机器人

线程模型：QQ worker 线程里调 handle_text()；定时线程里调 tick()；WebUI 进程里
也 new 一个 Runtime 读同一个目录做列表/开关/调试（两个进程通过 _state.json 同步
enabled，定时读取 mtime，最多滞后 2 秒）。

作者：Arkstar。许可证同仓库（NonCommercial-1.0）。
"""

import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
SKILL_FILE_SUFFIX = ".skill.json"
STATE_FILE_NAME = "_state.json"
STATE_SAVE_INTERVAL = 10.0      # 运行中 hits 最多每 10 秒落盘一次（出错立即落盘）
STATE_SYNC_INTERVAL = 2.0       # 最多每 2 秒看一眼别的进程是否改了 enabled

ALLOWED_CAPABILITIES = ("llm", "http", "storage", "send")
# 宿主目前真实提供的能力：llm 还没接进 skill（P1 再说），没声明的调用一律拒绝。
# send = 允许技能发消息（事件技能的 template/builtin 回包要用）。
RUNTIME_CAPABILITIES = {"llm": False, "http": True, "storage": True, "send": True}

DEFAULT_HTTP_TIMEOUT = 8
MAX_HTTP_TIMEOUT = 20
MAX_HTTP_BODY = 512 * 1024
MAX_REPLY_CHARS = 4000

DEFAULT_RATE_REPLY = "🫧 这个技能用得太频繁了，缓一会儿再试"
DEFAULT_ERROR_REPLY = "技能执行失败了，稍后再试"
DEFAULT_ROLE = "member"
ALL_ROLES = ("owner", "admin", "member")
ALL_SCOPES = ("private", "group")
# 事件类技能（P1）：宿主把 OneBot notice 归一化成这些 kind 再匹配
EVENT_KINDS = ("group_increase", "group_decrease", "group_admin", "poke", "recall")
# OneBot 细分撤回事件统一归到 recall，技能里写 recall / group_recall 都能匹配
EVENT_KIND_ALIASES = {"group_recall": "recall", "friend_recall": "recall"}

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_VAR_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")


class SkillError(ValueError):
    """技能定义不合法（加载时被抓住，只记日志，不影响其它技能）。"""


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------
def render(template, variables):
    """把 {{name}} 换成变量值；找不到的变量渲染成空串。"""
    if not isinstance(template, str):
        return ""
    if not template:
        return ""

    def _sub(m):
        v = variables.get(m.group(1))
        return "" if v is None else str(v)

    return _VAR_RE.sub(_sub, template)[:MAX_REPLY_CHARS]


def _fmt_ts(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))
    except Exception:
        return "?"


# ---------------------------------------------------------------------------
# 时长解析（提醒用）：5秒 / 5分钟 / 1小时 / 2天 / 30s / 5m / 2h / 1d
# ---------------------------------------------------------------------------
_DUR_RE = re.compile(r"(\d{1,6})\s*(秒钟?|秒|分钟|分|小时|时|天|s|m|h|d)", re.I)
_DUR_MULT = {"秒": 1, "秒钟": 1, "s": 1,
             "分钟": 60, "分": 60, "m": 60,
             "小时": 3600, "时": 3600, "h": 3600,
             "天": 86400, "d": 86400}
DURATION_MIN = 5
DURATION_MAX = 7 * 86400


def parse_duration(text):
    """返回秒数（int）或 None。"""
    m = _DUR_RE.search(str(text or ""))
    if not m:
        return None
    unit = m.group(2).lower()
    mult = _DUR_MULT.get(unit)
    if not mult:
        return None
    try:
        secs = int(m.group(1)) * mult
    except Exception:
        return None
    if secs < DURATION_MIN or secs > DURATION_MAX:
        return None
    return secs


# ---------------------------------------------------------------------------
# 内置动作注册表：name -> {fn, requires, desc}
# fn(runtime, skill, ctx, action) 返回：str（最终回复）或 dict：
#   {"reply": 最终回复} / {"vars": {...}}（用技能 reply 模板再渲染）/ {"messages": [...]}
#   {"error": "原因"} 表示失败
# ---------------------------------------------------------------------------
_FORTUNES = (
    "上上签：今天适合早睡，梦里什么都有。",
    "上签：想做的事先做五分钟，剩下的会自己跟上。",
    "中签：慢一点也没关系，饭要一口一口吃。",
    "小吉：今天会有人夸你，记得大方收下。",
    "平签：宜喝水，忌熬夜，其余随缘。",
    "上签：想联系的人，今天就发消息。",
    "中签：计划赶不上变化，那就先吃饭。",
    "小吉：耳机里会随机到一首对味的歌。",
    "上上签：你惦记的那件事，八成有回音。",
    "平签：出门看看天，心情会自己好起来。",
    "小吉：今天适合整理桌面，也适合整理心情。",
    "中签：别跟睡意较劲，它赢定了。",
    "上签：慢慢来，比较快。",
    "平签：少刷五分钟手机，多喝两口水。",
    "小吉：被人记住了一个小细节，是今天的好运。",
    "上上签：你比昨天更靠谱了一点点。",
)


def _builtin_time(runtime, skill, ctx, action):
    lt = time.localtime(float(ctx.get("now") or time.time()))
    return {"reply": "🕐 现在是 %s" % time.strftime("%Y-%m-%d %H:%M:%S", lt)}


def _builtin_echo(runtime, skill, ctx, action):
    text = str(ctx.get("text") or "").strip()
    args = str((ctx.get("match") or {}).get("args") or "").strip()
    body = args or text
    return {"reply": ("你说：%s" % body[:200]) if body else "你说啥？"}


def _builtin_dice(runtime, skill, ctx, action):
    trig_name = str((ctx.get("trigger") or {}).get("name") or "")
    text = str(ctx.get("text") or "")
    if trig_name == "fortune" or ("抽签" in text) or ("求签" in text):
        return {"reply": "🔮 今日签文：%s" % random.choice(_FORTUNES)}
    return {"reply": "🎲 你掷出了 **%d** 点（离线随机）" % random.randint(1, 6)}


def _builtin_reminder_set(runtime, skill, ctx, action):
    match = ctx.get("match") or {}
    duration = str(match.get("duration") or "").strip()
    content = str(match.get("content") or "").strip()
    secs = parse_duration(duration)
    if not secs:
        return {"error": "看不懂提醒时长（示例：5分钟 / 1小时 / 30秒，范围 5 秒~7 天）"}
    if not content:
        return {"error": "提醒内容为空"}
    content = content[:200]
    now = float(ctx.get("now") or time.time())
    due = now + secs
    rec = {"uid": int(ctx.get("uid") or 0),
           "mtype": "group" if ctx.get("mtype") == "group" else "private",
           "group_id": ctx.get("group_id"),
           "text": content,
           "due": due,
           "created": now}
    variables = {"at": _fmt_ts(due), "content": content, "duration": duration}
    if ctx.get("dry_run"):
        # WebUI 调试：只演练，不落库（避免控制台测试真的给主人塞一条提醒）
        return {"vars": variables}
    data = runtime.store_load(skill["id"])
    items = [x for x in (data.get("items") or []) if isinstance(x, dict) and x.get("due")]
    mine = [x for x in items
            if x.get("uid") == rec["uid"] and x.get("mtype") == rec["mtype"]
            and x.get("group_id") == rec["group_id"]]
    if len(mine) >= 20:
        return {"error": "提醒太多了（同一会话最多 20 条），先等几条到点"}
    items.append(rec)
    data["items"] = items[-200:]
    if not runtime.store_save(skill["id"], data):
        return {"error": "提醒没存上（存储写入失败）"}
    return {"vars": variables}


def _builtin_reminder_check(runtime, skill, ctx, action):
    now = float(ctx.get("now") or time.time())
    data = runtime.store_load(skill["id"])
    items = [x for x in (data.get("items") or []) if isinstance(x, dict)]
    due, keep = [], []
    for rec in items:
        try:
            when = float(rec.get("due") or 0)
        except Exception:
            continue
        if when and when <= now:
            due.append(rec)
        else:
            keep.append(rec)
    if not due:
        if len(keep) != len(items):
            data["items"] = keep[-200:]
            runtime.store_save(skill["id"], data)
        return {"messages": []}
    # 一次最多发 50 条；超出的留在库里，下一轮 tick 再发（避免直接丢）
    fire, backlog = due[:50], due[50:]
    data["items"] = (keep[-200:] + backlog)[-200:]
    runtime.store_save(skill["id"], data)
    messages = []
    for rec in fire:
        mtype = "group" if rec.get("mtype") == "group" and rec.get("group_id") else "private"
        uid = int(rec.get("uid") or 0)
        text = "⏰ 提醒：%s" % (rec.get("text") or "")
        if mtype == "group":
            text = "[CQ:at,qq=%d] %s" % (uid, text) if uid else text
        messages.append({"mtype": mtype, "uid": uid,
                         "group_id": int(rec["group_id"]) if mtype == "group" else None,
                         "text": text})
    return {"messages": messages}


def _builtin_file_save(runtime, skill, ctx, action):
    """把用户发来的文本存成文件到共享目录（files/Shared），见 shared_files.py。

    触发示例：「存文件 notes.txt 今天要做的事」。dry_run（WebUI 调试）只校验不落盘。
    """
    try:
        import shared_files as _shared
    except Exception as e:
        return {"error": "共享文件夹模块不可用: %s" % str(e)[:120]}
    match = ctx.get("match") or {}
    name = str(match.get("name") or "").strip()
    content = str(match.get("content") or "")
    if not name:
        return {"error": "没给文件名（写法：存文件 名字.txt 内容）"}
    if not content.strip():
        return {"error": "内容为空"}
    data = content.encode("utf-8")
    if ctx.get("dry_run"):
        safe = _shared.safe_name(name)
        if not safe:
            return {"error": "文件名不合法"}
        return {"vars": {"name": safe, "rel_path": safe, "bytes": len(data)}}
    out = _shared.save_upload(name, data)
    if not isinstance(out, dict) or not out.get("ok"):
        err = out.get("error") if isinstance(out, dict) else "保存失败"
        return {"error": str(err or "保存失败")[:200]}
    return {"vars": {"name": out.get("name") or "",
                     "rel_path": out.get("rel_path") or "",
                     "bytes": int(out.get("bytes") or 0)}}


def _action_text(action, variables, key="text"):
    return render(str(action.get(key) or ""), variables).strip()


def _int_or_none(value):
    try:
        return int(str(value).strip())
    except Exception:
        return None


def _builtin_send_group(runtime, skill, ctx, action):
    """主动发群消息：{"text": "...", "group_id": "{{group_id}}"(可选), "at_user": "{{user_id}}"(可选)}"""
    variables = runtime._base_vars(ctx)
    text = _action_text(action, variables)
    if not text:
        return {"error": "send_group 缺少 text"}
    gid = action.get("group_id")
    gid = _int_or_none(render(str(gid), variables)) if gid not in (None, "") else _int_or_none(
        ctx.get("group_id"))
    if not gid:
        return {"error": "send_group 缺少 group_id"}
    at_user = action.get("at_user")
    at_uid = _int_or_none(render(str(at_user), variables)) if at_user not in (None, "", False) else None
    if at_uid:
        text = "[CQ:at,qq=%d] %s" % (at_uid, text)
    return {"messages": [{"mtype": "group", "uid": 0, "group_id": gid,
                          "text": text[:MAX_REPLY_CHARS]}]}


def _builtin_at_user(runtime, skill, ctx, action):
    """群里 @ 某人并附一句话：{"user_id": "{{user_id}}", "text": "..."}"""
    variables = runtime._base_vars(ctx)
    uid = action.get("user_id")
    uid = _int_or_none(render(str(uid), variables)) if uid not in (None, "") else _int_or_none(
        variables.get("user_id") or variables.get("uid"))
    if not uid:
        return {"error": "at_user 缺少 user_id"}
    gid = action.get("group_id")
    gid = _int_or_none(render(str(gid), variables)) if gid not in (None, "") else _int_or_none(
        ctx.get("group_id"))
    if not gid:
        return {"error": "at_user 缺少 group_id（私聊里不能 @）"}
    text = _action_text(action, variables)
    message = "[CQ:at,qq=%d]" % uid
    if text:
        message += " " + text
    return {"messages": [{"mtype": "group", "uid": uid, "group_id": gid,
                          "text": message[:MAX_REPLY_CHARS]}]}


def _builtin_send_text(runtime, skill, ctx, action):
    """通用发文本：{"text": "...", "mtype": "group/private/auto"(可选), "target"(可选)}"""
    variables = runtime._base_vars(ctx)
    text = _action_text(action, variables)
    if not text:
        return {"error": "send_text 缺少 text"}
    mode = str(action.get("mtype") or action.get("mode") or "auto").strip().lower()
    if mode not in ("group", "private", "auto"):
        return {"error": "send_text 的 mtype 只能是 group/private/auto"}
    if mode == "auto":
        mode = "group" if ctx.get("group_id") else "private"
    if mode == "group":
        target = action.get("target") or action.get("group_id") or ctx.get("group_id")
        gid = _int_or_none(render(str(target), variables)) if target not in (None, "") else None
        if not gid:
            return {"error": "send_text(group) 缺少 target/group_id"}
        return {"messages": [{"mtype": "group", "uid": 0, "group_id": gid,
                              "text": text[:MAX_REPLY_CHARS]}]}
    target = (action.get("target") or action.get("user_id")
              or ctx.get("uid") or (ctx.get("event") or {}).get("user_id"))
    uid = _int_or_none(render(str(target), variables)) if target not in (None, "") else None
    if not uid:
        return {"error": "send_text(private) 缺少 target/user_id"}
    return {"messages": [{"mtype": "private", "uid": uid, "group_id": None,
                          "text": text[:MAX_REPLY_CHARS]}]}


_POKE_LINES_LOCAL = (
    "在的在的，别戳啦 🐋",
    "戳一下长一斤（假的）",
    "本鱼在，有事说事",
    "再戳就变成鱼丸了 🍡",
    "嗯？找本鱼？",
)


def _builtin_poke_reply(runtime, skill, ctx, action):
    """被戳时随机回一句（完全离线）；action.lines 可覆盖。"""
    lines = action.get("lines") if isinstance(action.get("lines"), list) else []
    lines = [str(x) for x in lines if str(x).strip()][:20] or list(_POKE_LINES_LOCAL)
    return {"reply": random.choice(lines)}


def _builtin_recall_log(runtime, skill, ctx, action):
    """撤回事件：写技能日志（默认只记录；技能 reply 模板可再发一条群提示）。"""
    ev = ctx.get("event") or {}
    runtime._log("事件 recall: group_id=%s user_id=%s operator_id=%s message_id=%s"
                 % (ev.get("group_id"), ev.get("user_id"),
                    ev.get("operator_id"), ev.get("message_id")))
    name = str(ev.get("user_name") or "").strip()
    if not name and ev.get("user_id"):
        name = "用户%s" % ev.get("user_id")
    return {"vars": {"user_name": name or "有人"}}


BUILTINS = {
    "time": {"fn": _builtin_time, "requires": (), "desc": "当前时间"},
    "echo": {"fn": _builtin_echo, "requires": (), "desc": "原样回显"},
    "dice": {"fn": _builtin_dice, "requires": (), "desc": "掷骰子 / 抽签（离线）"},
    "reminder_set": {"fn": _builtin_reminder_set, "requires": ("storage",),
                     "desc": "创建提醒"},
    "reminder_check": {"fn": _builtin_reminder_check, "requires": ("storage",),
                       "desc": "检查到期提醒（timer 用）"},
    "file_save": {"fn": _builtin_file_save, "requires": (),
                  "desc": "把文本存成文件到共享目录 files/Shared"},
    "send_group": {"fn": _builtin_send_group, "requires": ("send",),
                   "desc": "发群消息（可用 {{变量}}）"},
    "at_user": {"fn": _builtin_at_user, "requires": ("send",),
                "desc": "群内 @ 某人并附一句话"},
    "send_text": {"fn": _builtin_send_text, "requires": ("send",),
                  "desc": "通用发文本（群/私聊）"},
    "poke_reply": {"fn": _builtin_poke_reply, "requires": ("send",),
                   "desc": "被戳时随机回一句（离线）"},
    "recall_log": {"fn": _builtin_recall_log, "requires": (),
                   "desc": "记录撤回事件（不主动发消息）"},
}


# ---------------------------------------------------------------------------
# 规范化 / 校验
# ---------------------------------------------------------------------------
def _norm_scopes(raw):
    if raw is None:
        return list(ALL_SCOPES)
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        raise SkillError("scopes 必须是数组")
    out = []
    for s in raw:
        s = str(s).strip().lower()
        if s not in ALL_SCOPES:
            raise SkillError("未知 scope: %s（可用 private/group）" % s)
        if s not in out:
            out.append(s)
    return out or list(ALL_SCOPES)


def _norm_trigger(raw):
    if not isinstance(raw, dict):
        raise SkillError("trigger 必须是对象")
    typ = str(raw.get("type") or "").strip().lower()
    out = {"type": typ, "name": str(raw.get("name") or "")[:64],
           "scopes": _norm_scopes(raw.get("scopes"))}
    if typ == "regex":
        pattern = str(raw.get("pattern") or "")
        if not pattern:
            raise SkillError("regex trigger 缺少 pattern")
        try:
            out["_re"] = re.compile(pattern)
        except re.error as e:
            raise SkillError("regex 编译失败: %s" % e)
        out["pattern"] = pattern
    elif typ == "keyword":
        kws = raw.get("keywords")
        if isinstance(kws, str):
            kws = [kws]
        if not isinstance(kws, (list, tuple)) or not kws:
            raise SkillError("keyword trigger 缺少 keywords")
        out["keywords"] = [str(k) for k in kws if str(k).strip()][:20]
        if not out["keywords"]:
            raise SkillError("keyword trigger 的 keywords 全是空的")
    elif typ == "command":
        out["prefix"] = str(raw.get("prefix") or "")
        command = str(raw.get("command") or "").strip()
        if not command:
            raise SkillError("command trigger 缺少 command")
        out["command"] = command
    elif typ == "timer":
        try:
            interval = int(raw.get("interval") or 0)
        except Exception:
            interval = 0
        if interval <= 0:
            raise SkillError("timer trigger 需要 interval（秒）")
        out["interval"] = max(5, min(interval, 86400))
        out["scopes"] = ["timer"]
    elif typ == "event":
        kinds = raw.get("kinds")
        if isinstance(kinds, str):
            kinds = [kinds]
        if not isinstance(kinds, (list, tuple)) or not kinds:
            raise SkillError("event trigger 缺少 kinds")
        out["kinds"] = []
        for k in kinds:
            k = str(k).strip().lower()
            k = EVENT_KIND_ALIASES.get(k, k)
            if not k:
                continue
            if k not in EVENT_KINDS:
                raise SkillError("未知事件 kind: %s（可用: %s）"
                                 % (k, ", ".join(EVENT_KINDS)))
            if k not in out["kinds"]:
                out["kinds"].append(k)
        if not out["kinds"]:
            raise SkillError("event trigger 的 kinds 全是空的")
        # 事件不是按消息文本/scope 触发的，置一个占位避免被当消息 trigger 扫到
        out["scopes"] = ["event"]
    else:
        raise SkillError("不支持的 trigger 类型: %s" % typ)
    if raw.get("action") is not None:
        out["action"] = _norm_action(raw.get("action"))
    return out


def _norm_action(raw):
    if not isinstance(raw, dict):
        raise SkillError("action 必须是对象")
    typ = str(raw.get("type") or "").strip().lower()
    out = {"type": typ}
    if typ == "http":
        method = str(raw.get("method") or "GET").strip().upper()
        if method not in ("GET", "POST"):
            raise SkillError("http action 只支持 GET/POST")
        url = str(raw.get("url") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            raise SkillError("http action 的 url 必须以 http:// 或 https:// 开头")
        try:
            timeout = float(raw.get("timeout") or DEFAULT_HTTP_TIMEOUT)
        except Exception:
            timeout = DEFAULT_HTTP_TIMEOUT
        out.update({
            "method": method,
            "url": url,
            "query": raw.get("query") if isinstance(raw.get("query"), dict) else {},
            "headers": raw.get("headers") if isinstance(raw.get("headers"), dict) else {},
            "json": raw.get("json") if isinstance(raw.get("json"), dict) else None,
            "body": str(raw.get("body") or ""),
            "timeout": max(1.0, min(timeout, MAX_HTTP_TIMEOUT)),
            "reply": str(raw.get("reply") or "")[:2000],
        })
    elif typ == "builtin":
        name = str(raw.get("name") or "").strip()
        if name not in BUILTINS:
            raise SkillError("未知内置动作: %s（可用: %s）"
                             % (name, ", ".join(sorted(BUILTINS))))
        out["name"] = name
        # 发送类内置动作需要参数（text/at_user/target/lines…），原样保留
        for key in ("text", "group_id", "user_id", "at_user", "target",
                    "mtype", "mode", "lines"):
            if key in raw:
                out[key] = raw[key]
    elif typ == "template":
        text = str(raw.get("text") or raw.get("template") or "")
        if not text:
            raise SkillError("template action 缺少 text")
        out["text"] = text[:2000]
    else:
        raise SkillError("不支持的 action 类型: %s（第一版只支持 http/builtin/template）"
                         % typ)
    return out


def _norm_skill(raw, source="<memory>"):
    if not isinstance(raw, dict):
        raise SkillError("技能文件顶层必须是 JSON 对象")
    sid = str(raw.get("id") or "").strip()
    if not _ID_RE.match(sid):
        raise SkillError("技能 id 不合法（小写字母/数字/-_.，1~64 位）: %r" % sid)

    requires = raw.get("requires")
    if requires is None:
        requires = []
    if not isinstance(requires, (list, tuple)):
        raise SkillError("requires 必须是数组")
    req = []
    for cap in requires:
        cap = str(cap).strip().lower()
        if cap not in ALLOWED_CAPABILITIES:
            raise SkillError("未知能力: %s（可用: %s）"
                             % (cap, ", ".join(ALLOWED_CAPABILITIES)))
        if cap not in req:
            req.append(cap)

    trig_raw = raw.get("trigger")
    if isinstance(trig_raw, dict):
        trig_raw = [trig_raw]
    if not isinstance(trig_raw, (list, tuple)) or not trig_raw:
        raise SkillError("缺少 trigger（数组，至少一条）")
    triggers = [_norm_trigger(t) for t in trig_raw[:10]]

    action_raw = raw.get("action")
    action = _norm_action(action_raw) if action_raw is not None else None
    if action is None:
        for trig in triggers:
            if not trig.get("action"):
                raise SkillError("trigger 没有可用 action（顶层 action 也没配）")

    permissions = raw.get("permissions")
    roles = list(ALL_ROLES)
    default_role = DEFAULT_ROLE
    if isinstance(permissions, dict):
        r = permissions.get("roles")
        if isinstance(r, (list, tuple)):
            roles = [str(x).strip() for x in r
                     if str(x).strip() in ALL_ROLES]
            if not roles:
                raise SkillError("permissions.roles 不能为空")
        dr = str(permissions.get("default_role") or "").strip()
        if dr in ALL_ROLES:
            default_role = dr

    rate = None
    rate_raw = raw.get("rate_limit")
    if isinstance(rate_raw, dict):
        try:
            per_user = int(rate_raw.get("per_user") or 0)
            window = int(rate_raw.get("window") or 0)
        except Exception:
            raise SkillError("rate_limit 的 per_user/window 必须是整数")
        if per_user > 0 and window > 0:
            rate = {"per_user": min(per_user, 1000),
                    "window": max(1, min(window, 86400)),
                    "reply": str(rate_raw.get("reply") or "")[:200]}

    return {
        "id": sid,
        "name": str(raw.get("name") or sid)[:64],
        "version": str(raw.get("version") or "0.0.0")[:32],
        "description": str(raw.get("description") or raw.get("desc") or "")[:500],
        "author": str(raw.get("author") or "")[:64],
        "requires": req,
        "triggers": triggers,
        "permissions": {"roles": roles, "default_role": default_role},
        "rate_limit": rate,
        "action": action,
        "reply": str(raw.get("reply") or "")[:2000],
        "on_error": str(raw.get("on_error") or "")[:500],
        "enabled": bool(raw.get("enabled", True)),
        "source": source,
    }


# ---------------------------------------------------------------------------
# 内置技能（兜底）：即使 skills/*.json 没被拷进手机也能用。
# 与 aibot/skills/*.skill.json 保持一致；磁盘上的同名 id 会覆盖这里。
# ---------------------------------------------------------------------------
BUILTIN_SKILLS = [
    {
        "id": "reminder",
        "name": "定时提醒",
        "version": "0.1.0",
        "description": "发「提醒 5分钟 喝水」，到点由机器人发回提醒（离线可用，最长 7 天）",
        "author": "arkstar",
        "requires": ["storage"],
        "trigger": [
            {
                "type": "regex",
                "name": "set",
                "pattern": "^\\s*提醒\\s*(?P<duration>\\d{1,6}\\s*(?:秒钟?|秒|分钟|小时|天|s|m|h|d))\\s*(?P<content>.{1,200})\\s*$",
                "scopes": ["private", "group"],
            },
            {
                "type": "timer",
                "name": "check",
                "interval": 20,
                "action": {"type": "builtin", "name": "reminder_check"},
            },
        ],
        "permissions": {"roles": ["owner", "admin", "member"], "default_role": "member"},
        "rate_limit": {"per_user": 5, "window": 60},
        "action": {"type": "builtin", "name": "reminder_set"},
        "reply": "⏰ 记下了：{{at}} 提醒你「{{content}}」",
        "on_error": "提醒没设上（时长写法如「5分钟」「1小时」，范围 5 秒~7 天）",
    },
    {
        "id": "dice",
        "name": "骰子 / 抽签",
        "version": "0.1.0",
        "description": "发「骰子」掷骰子，发「抽签」求今日签文（完全离线）",
        "author": "arkstar",
        "requires": [],
        "trigger": [
            {"type": "keyword", "name": "dice",
             "keywords": ["骰子", "掷骰", "roll", "DICE"],
             "scopes": ["private", "group"]},
            {"type": "command", "name": "dice_cmd", "prefix": "/", "command": "dice",
             "scopes": ["private", "group"]},
            {"type": "keyword", "name": "fortune",
             "keywords": ["抽签", "求签", "今日运势"],
             "scopes": ["private", "group"]},
        ],
        "permissions": {"roles": ["owner", "admin", "member"], "default_role": "member"},
        "rate_limit": {"per_user": 15, "window": 60},
        "action": {"type": "builtin", "name": "dice"},
        "on_error": "骰子卡住了，再丢一次试试",
    },
    # ---- 事件类技能（P1）：qq_bot 收到 OneBot notice 时交给它们 ----
    {
        "id": "group_welcome",
        "name": "入群欢迎",
        "version": "0.1.0",
        "description": "有人入群时自动发欢迎语（改本文件 action.text 即可换欢迎语）",
        "author": "arkstar",
        "requires": ["send"],
        "enabled": True,
        "trigger": [{"type": "event", "name": "welcome",
                     "kinds": ["group_increase"]}],
        "permissions": {"roles": ["owner", "admin", "member"], "default_role": "member"},
        "rate_limit": {"per_user": 3, "window": 60},
        "action": {"type": "template",
                   "text": "欢迎 {{user_name}} 加入本群！[CQ:at,qq={{user_id}}]"},
        "on_error": "",
    },
    {
        "id": "group_leave",
        "name": "退群播报",
        "version": "0.1.0",
        "description": "有人退群时在群里说一声",
        "author": "arkstar",
        "requires": ["send"],
        "enabled": True,
        "trigger": [{"type": "event", "name": "leave",
                     "kinds": ["group_decrease"]}],
        "permissions": {"roles": ["owner", "admin", "member"], "default_role": "member"},
        "rate_limit": {"per_user": 10, "window": 60},
        "action": {"type": "template", "text": "{{user_name}} 离开了群 🐟"},
        "on_error": "",
    },
    {
        "id": "poke",
        "name": "被戳回应",
        "version": "0.1.0",
        "description": "有人戳机器人时随机回一句（离线，不需要模型）",
        "author": "arkstar",
        "requires": ["send"],
        "enabled": True,
        "trigger": [{"type": "event", "name": "poke", "kinds": ["poke"]}],
        "permissions": {"roles": ["owner", "admin", "member"], "default_role": "member"},
        "rate_limit": {"per_user": 5, "window": 60},
        "action": {"type": "builtin", "name": "poke_reply"},
        "on_error": "",
    },
    {
        "id": "recall",
        "name": "撤回记录",
        "version": "0.1.0",
        "description": "记录消息撤回事件；默认关闭，启用后会在群里提示一句",
        "author": "arkstar",
        "requires": ["send"],
        "enabled": False,
        "trigger": [{"type": "event", "name": "recall",
                     "kinds": ["recall", "group_recall", "friend_recall"]}],
        "permissions": {"roles": ["owner", "admin", "member"], "default_role": "member"},
        "rate_limit": {"per_user": 20, "window": 60},
        "action": {"type": "builtin", "name": "recall_log"},
        "reply": "⚠️ {{user_name}} 撤回了一条消息",
        "on_error": "",
    },
]


def _home_root():
    """aibot 的上一级（手机 files/，Termux home，或源码树根）。"""
    env = os.environ.get("BOTAGENT_HOME_ROOT")
    if env:
        return env
    try:
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    except Exception:
        return "/data/data/com.termux/files/home"


# ---------------------------------------------------------------------------
# 运行时
# ---------------------------------------------------------------------------
class SkillRuntime(object):
    """技能运行时：加载、匹配、执行、定时、状态。线程安全（单进程内）。"""

    def __init__(self, skills_dir=None, data_dir=None, logger=None):
        home = _home_root()
        self.skills_dir = os.path.abspath(
            skills_dir or os.path.join(home, "aibot", "skills"))
        self.data_dir = os.path.abspath(
            data_dir or os.path.join(home, "aibot", "skills_data"))
        self._log_dir = os.path.dirname(self.skills_dir)
        self._logger = logger or self._default_log

        self._lock = threading.RLock()
        self._file_lock = threading.Lock()
        self._skills = {}
        self._load_errors = []
        self._state = {"enabled": {}, "stats": {}}
        self._state_mtime = 0.0
        self._state_last_save = 0.0
        self._last_sync = 0.0
        # 本进程改过的内容（跨进程合并用）：启停与统计分开记
        self._state_enabled_touched = set()
        self._state_stats_touched = set()
        self._rate = {}
        self._timer_last = {}

        self._ensure_dirs()
        self._load_state()
        self.reload()

    # ---------------- 基础 ----------------
    @property
    def load_errors(self):
        with self._lock:
            return list(self._load_errors)

    def _default_log(self, msg):
        try:
            line = "[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), str(msg)[:600])
            with self._file_lock:
                with open(os.path.join(self._log_dir, "skills.log"), "a",
                          encoding="utf-8") as f:
                    f.write(line)
        except Exception:
            pass

    def _log(self, msg):
        try:
            self._logger(msg)
        except Exception:
            pass

    def _ensure_dirs(self):
        for d in (self.skills_dir, self.data_dir):
            try:
                os.makedirs(d, exist_ok=True)
            except Exception as e:
                self._log("建目录失败 %s: %s" % (d, e))

    def _state_path(self):
        return os.path.join(self.data_dir, STATE_FILE_NAME)

    def _store_path(self, skill_id):
        sid = str(skill_id or "")
        if not _ID_RE.match(sid):
            return ""
        return os.path.join(self.data_dir, sid + ".json")

    # ---------------- 加载 ----------------
    def reload(self):
        skills = {}
        for raw in BUILTIN_SKILLS:
            try:
                s = _norm_skill(raw, "<builtin>")
                skills[s["id"]] = s
            except Exception as e:
                self._log("内置技能不合法（代码 bug）: %s" % e)
        errors = []
        names = []
        try:
            names = sorted(os.listdir(self.skills_dir))
        except Exception as e:
            self._log("技能目录读不到 %s: %s" % (self.skills_dir, e))
        for name in names:
            if not name.endswith(SKILL_FILE_SUFFIX) or name.startswith((".", "_")):
                continue
            path = os.path.join(self.skills_dir, name)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                skill = _norm_skill(raw, path)
                if skill["id"] in skills and skills[skill["id"]]["source"] != "<builtin>":
                    self._log("技能 id 重复，后者覆盖前者: %s (%s)" % (skill["id"], name))
                skills[skill["id"]] = skill
            except Exception as e:
                msg = "加载技能失败 %s: %s" % (name, e)
                errors.append(msg)
                self._log(msg)
        with self._lock:
            self._skills = skills
            self._load_errors = errors
        # 正常加载不写日志（WebUI 每个请求都会 new 一个 Runtime，避免刷 log）；
        # qq_bot 启动时会自己打一行「skills runtime ready」。加载失败已在上面逐条记过。

    def get_skill(self, skill_id):
        with self._lock:
            return self._skills.get(str(skill_id or "").strip())

    # ---------------- 状态：enabled / hits / last_error ----------------
    def _load_state(self):
        path = self._state_path()
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = None
        if isinstance(data, dict):
            enabled = data.get("enabled")
            stats = data.get("stats")
            with self._lock:
                if isinstance(enabled, dict):
                    self._state["enabled"] = {str(k): bool(v) for k, v in enabled.items()}
                if isinstance(stats, dict):
                    self._state["stats"] = {
                        str(k): {"hits": int((v or {}).get("hits") or 0),
                                 "last_error": str((v or {}).get("last_error") or "")[:300]}
                        for k, v in stats.items() if isinstance(v, dict)}
        try:
            self._state_mtime = os.path.getmtime(path)
        except Exception:
            self._state_mtime = 0.0

    def _save_state(self, force=False):
        """落盘运行状态（原子替换 + 节流）。

        跨进程合并：_state.json 同时被 qq_bot（统计）和 webui（启停）读写。
        本进程只覆盖自己改过的技能，其它技能以磁盘为准 —— 否则"统计落盘"会把
        另一端刚 toggle 的 enabled 覆盖回去（反之亦然）。
        """
        now = time.time()
        with self._lock:
            if not force and (now - self._state_last_save) < STATE_SAVE_INTERVAL:
                return
            self._state_last_save = now
            touched_enabled = set(self._state_enabled_touched)
            touched_stats = set(self._state_stats_touched)
            self._state_enabled_touched.clear()
            self._state_stats_touched.clear()
            enabled = dict(self._state["enabled"])
            stats = {k: dict(v) for k, v in self._state["stats"].items()}
        path = self._state_path()
        if not path:
            return
        # 先读磁盘做合并（读失败就按内存写，不影响主流程）：
        #   本进程改过的 enabled / stats 以内存为准，其余以磁盘为准。
        try:
            with open(path, "r", encoding="utf-8") as f:
                disk = json.load(f)
            if isinstance(disk, dict):
                disk_enabled = disk.get("enabled")
                if isinstance(disk_enabled, dict):
                    for k, v in disk_enabled.items():
                        k = str(k)
                        if k not in touched_enabled:
                            enabled[k] = bool(v)
                disk_stats = disk.get("stats")
                if isinstance(disk_stats, dict):
                    for k, v in disk_stats.items():
                        k = str(k)
                        if k in touched_stats or not isinstance(v, dict):
                            continue
                        stats[k] = {"hits": int(v.get("hits") or 0),
                                    "last_error": str(v.get("last_error") or "")[:300]}
        except Exception:
            pass
        payload = json.dumps({"enabled": enabled, "stats": stats},
                             ensure_ascii=False, indent=2)
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
            os.replace(tmp, path)
            try:
                with self._lock:
                    self._state_mtime = os.path.getmtime(path)
            except Exception:
                pass
        except Exception as e:
            self._log("技能状态保存失败: %s" % e)

    def _sync_state(self):
        """别的进程（WebUI）改了 enabled？最多每 2 秒同步一次。"""
        now = time.time()
        with self._lock:
            if now - self._last_sync < STATE_SYNC_INTERVAL:
                return
            self._last_sync = now
        path = self._state_path()
        if not path:
            return
        try:
            mtime = os.path.getmtime(path)
        except Exception:
            return
        with self._lock:
            if mtime <= self._state_mtime:
                return
            self._state_mtime = mtime
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        enabled = data.get("enabled")
        if not isinstance(enabled, dict):
            return
        with self._lock:
            for k, v in enabled.items():
                self._state["enabled"][str(k)] = bool(v)

    def _state_record(self, skill_id, hit=False, error=None):
        with self._lock:
            st = self._state["stats"].setdefault(skill_id, {"hits": 0, "last_error": ""})
            if hit:
                st["hits"] = int(st.get("hits") or 0) + 1
            if error:
                st["last_error"] = str(error)[:300]
            self._state_stats_touched.add(skill_id)
        self._save_state(force=bool(error))

    def _enabled(self, skill):
        with self._lock:
            if skill["id"] in self._state["enabled"]:
                return bool(self._state["enabled"][skill["id"]])
        return bool(skill.get("enabled", True))

    def set_enabled(self, skill_id, enabled):
        """返回 False 表示没有这个技能。会立即落盘（WebUI 和机器人是两个进程）。"""
        sid = str(skill_id or "").strip()
        with self._lock:
            if sid not in self._skills:
                return False
            self._state["enabled"][sid] = bool(enabled)
            self._state_enabled_touched.add(sid)
        self._save_state(force=True)
        self._log("技能 %s -> %s" % (sid, "enabled" if enabled else "disabled"))
        return True

    def list_skills(self):
        self._sync_state()
        with self._lock:
            items = sorted(self._skills.values(), key=lambda s: s["id"])
            result = []
            for skill in items:
                st = self._state["stats"].get(skill["id"]) or {}
                trigger_types = []
                event_kinds = []
                for trig in skill["triggers"]:
                    typ = trig.get("type") or ""
                    if typ and typ not in trigger_types:
                        trigger_types.append(typ)
                    if typ == "event":
                        for k in trig.get("kinds") or []:
                            if k not in event_kinds:
                                event_kinds.append(k)
                result.append({
                    "id": skill["id"],
                    "name": skill["name"],
                    "version": skill["version"],
                    "desc": skill["description"],
                    "requires": list(skill["requires"]),
                    "enabled": bool(self._state["enabled"].get(
                        skill["id"], skill.get("enabled", True))),
                    "hits": int(st.get("hits") or 0),
                    "last_error": str(st.get("last_error") or ""),
                    # P1：插件库页/控制台用（旧客户端忽略新字段即可）
                    "trigger_type": trigger_types[0] if trigger_types else "",
                    "trigger_types": trigger_types,
                    "event_kinds": event_kinds,
                })
            return result

    # ---------------- 每技能独立存储 ----------------
    def store_load(self, skill_id):
        path = self._store_path(skill_id)
        if not path:
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except Exception as e:
            self._log("技能存储读取失败 %s: %s" % (skill_id, e))
            return {}

    def store_save(self, skill_id, data):
        path = self._store_path(skill_id)
        if not path or not isinstance(data, dict):
            return False
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
            return True
        except Exception as e:
            self._log("技能存储写入失败 %s: %s" % (skill_id, e))
            return False

    # ---------------- 匹配 ----------------
    def _match_trigger(self, trig, text):
        if trig["type"] == "regex":
            try:
                mo = trig["_re"].search(text)
            except Exception:
                return None
            if not mo:
                return None
            variables = {k: (v or "") for k, v in (mo.groupdict() or {}).items()}
            variables["text"] = text
            if mo.group(0):
                variables["matched"] = mo.group(0)
            return variables
        if trig["type"] == "keyword":
            low = text.lower()
            for kw in trig["keywords"]:
                if kw.lower() in low:
                    return {"text": text, "keyword": kw, "matched": kw}
            return None
        if trig["type"] == "command":
            head = (trig["prefix"] + trig["command"])
            if not text.lower().startswith(head.lower()):
                return None
            args = text[len(head):].strip()
            tokens = args.split()
            return {"text": text, "args": args,
                    "arg1": tokens[0] if tokens else "",
                    "matched": text[:len(head)]}
        return None

    def _match_text(self, skill, text, mtype):
        for trig in skill["triggers"]:
            if trig["type"] in ("timer", "event"):
                continue
            if mtype not in trig["scopes"]:
                continue
            variables = self._match_trigger(trig, text)
            if variables is not None:
                return trig, variables
        return None

    # ---------------- 匹配：事件 ----------------
    @staticmethod
    def _norm_event_kind(kind):
        kind = str(kind or "").strip().lower()
        return EVENT_KIND_ALIASES.get(kind, kind)

    def _match_event_trigger(self, trig, kind, ctx):
        if trig.get("type") != "event":
            return None
        if kind not in (trig.get("kinds") or []):
            return None
        variables = dict(ctx.get("event") or {})
        variables["event_kind"] = kind
        return variables

    def _iter_event_matches(self, kind, ctx):
        role = str(ctx.get("role") or DEFAULT_ROLE)
        with self._lock:
            skills = list(self._skills.values())
        matches = []
        for skill in skills:
            if not self._enabled(skill):
                continue
            if role not in skill["permissions"]["roles"]:
                continue
            for trig in skill["triggers"]:
                variables = self._match_event_trigger(trig, kind, ctx)
                if variables is not None:
                    matches.append((skill, trig, variables))
                    break
        return matches

    def match_event(self, kind, event_ctx=None):
        """返回命中该事件的技能列表（只看匹配，不执行）。"""
        self._sync_state()
        kind = self._norm_event_kind(kind)
        ctx = dict(event_ctx or {})
        ctx.setdefault("now", time.time())
        out = []
        for skill, trig, _variables in self._iter_event_matches(kind, ctx):
            out.append({"id": skill["id"], "name": skill["name"],
                        "kinds": list(trig.get("kinds") or [])})
        return out

    def has_event(self, kind, event_ctx=None):
        return bool(self.match_event(kind, event_ctx))

    # ---------------- 执行 ----------------
    def _base_vars(self, ctx):
        now = float(ctx.get("now") or time.time())
        lt = time.localtime(now)
        variables = {
            "uid": ctx.get("uid") or "",
            "mtype": ctx.get("mtype") or "",
            "group_id": ctx.get("group_id") or "",
            "role": ctx.get("role") or DEFAULT_ROLE,
            "text": ctx.get("text") or "",
            "date": time.strftime("%Y-%m-%d", lt),
            "time": time.strftime("%H:%M:%S", lt),
            "now": time.strftime("%Y-%m-%d %H:%M:%S", lt),
        }
        for k, v in (ctx.get("match") or {}).items():
            if k != "text":
                variables[k] = v
        # 事件类技能：{{group_id}}/{{user_id}}/{{user_name}}/{{operator_id}}/{{text}}/{{time}}
        for k, v in (ctx.get("event") or {}).items():
            variables[str(k)] = "" if v is None else v
        return variables

    def _cap_denied(self, skill, cap):
        if cap not in skill["requires"]:
            return "技能未声明能力：%s（动作被拒绝）" % cap
        if not RUNTIME_CAPABILITIES.get(cap):
            return "能力当前不可用：%s" % cap
        return ""

    def _do_builtin(self, skill, action, ctx, base_vars):
        name = action.get("name") or ""
        entry = BUILTINS.get(name)
        if not entry:
            return {"ok": False, "error": "未知内置动作: %s" % name}
        for cap in entry.get("requires") or ():
            denied = self._cap_denied(skill, cap)
            if denied:
                return {"ok": False, "error": denied, "denied": True}
        try:
            out = entry["fn"](self, skill, ctx, action)
        except Exception as e:
            return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
        if isinstance(out, str):
            return {"ok": True, "reply": out[:MAX_REPLY_CHARS]}
        if not isinstance(out, dict):
            return {"ok": True, "reply": str(out)[:MAX_REPLY_CHARS]}
        if out.get("error"):
            return {"ok": False, "error": str(out["error"])[:300]}
        result = {"ok": True,
                  "reply": str(out.get("reply") or "")[:MAX_REPLY_CHARS],
                  "messages": list(out.get("messages") or [])}
        if not result["reply"] and not result["messages"]:
            # 内置动作只回变量 -> 用技能自己的 reply 模板渲染
            if isinstance(out.get("vars"), dict):
                variables = dict(base_vars)
                variables.update(out["vars"])
                template = action.get("reply") or skill.get("reply") or ""
                result["reply"] = render(template, variables)
        return result

    def _do_http(self, skill, action, ctx, base_vars):
        denied = self._cap_denied(skill, "http")
        if denied:
            return {"ok": False, "error": denied, "denied": True}
        if ctx.get("dry_run"):
            # WebUI 调试：不真的发外部请求（避免测试按钮变成外呼/计费）
            return {"ok": True, "reply": "[dry-run] 未发起真实 HTTP 请求"}
        url = render(action.get("url") or "", base_vars).strip()
        if not url.lower().startswith(("http://", "https://")):
            return {"ok": False, "error": "url 渲染后不合法: %r" % url[:120]}
        method = action.get("method") or "GET"
        query = action.get("query") or {}
        if isinstance(query, dict) and query:
            pairs = [(str(k), render(v, base_vars) if isinstance(v, str) else str(v))
                     for k, v in query.items()]
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(pairs)
        headers = {"User-Agent": "Arkstar-Skill/0.1 (urllib)"}
        for k, v in (action.get("headers") or {}).items():
            if not str(k).strip():
                continue
            headers[str(k).strip()] = (render(v, base_vars)
                                       if isinstance(v, str) else str(v))
        data = None
        if method == "POST":
            json_body = action.get("json")
            body_tpl = action.get("body")
            if isinstance(json_body, dict) and json_body:
                rendered = {}
                for k, v in json_body.items():
                    rendered[k] = render(v, base_vars) if isinstance(v, str) else v
                try:
                    data = json.dumps(rendered, ensure_ascii=False).encode("utf-8")
                except Exception as e:
                    return {"ok": False, "error": "请求体编码失败: %s" % e}
                headers.setdefault("Content-Type", "application/json; charset=utf-8")
            elif body_tpl:
                data = render(str(body_tpl), base_vars).encode("utf-8")
        timeout = float(action.get("timeout") or DEFAULT_HTTP_TIMEOUT)
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                raw = resp.read(MAX_HTTP_BODY)
                charset = "utf-8"
                try:
                    charset = resp.headers.get_content_charset() or "utf-8"
                except Exception:
                    pass
        except urllib.error.HTTPError as e:
            try:
                code = int(getattr(e, "code", 0) or 0)
            except Exception:
                code = 0
            return {"ok": False, "error": "HTTP %s" % code}
        except Exception as e:
            return {"ok": False, "error": "HTTP 请求失败: %s" % e}
        body_text = raw.decode(charset, "replace")
        variables = dict(base_vars)
        variables.update({"status": status, "http_status": status,
                          "body": body_text[:4000]})
        try:
            payload = json.loads(body_text)
        except Exception:
            payload = None
        if isinstance(payload, dict):
            for k, v in payload.items():
                if isinstance(v, (str, int, float)) or v is None:
                    variables[str(k)] = "" if v is None else v
                else:
                    variables[str(k)] = json.dumps(v, ensure_ascii=False)[:2000]
        template = action.get("reply") or skill.get("reply") or "{{body}}"
        reply = render(template, variables).strip()
        if not reply:
            reply = "（技能返回为空）"
        return {"ok": True, "reply": reply}

    def _run_action(self, skill, action, ctx):
        if not isinstance(action, dict):
            return {"ok": False, "error": "动作缺失"}
        base_vars = self._base_vars(ctx)
        typ = action.get("type")
        try:
            if typ == "http":
                return self._do_http(skill, action, ctx, base_vars)
            if typ == "template":
                return {"ok": True,
                        "reply": render(action.get("text") or "", base_vars) or "（空模板）"}
            if typ == "builtin":
                return self._do_builtin(skill, action, ctx, base_vars)
            return {"ok": False, "error": "不支持的动作类型: %s" % typ}
        except Exception as e:
            return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}

    def _rate_take(self, skill_id, uid_key, rate, now):
        per_user = int(rate["per_user"])
        window = float(rate["window"])
        with self._lock:
            bucket = self._rate.setdefault(skill_id, {})
            stamps = [t for t in (bucket.get(uid_key) or []) if now - t < window]
            if len(stamps) >= per_user:
                retry = window - (now - stamps[0]) if stamps else window
                bucket[uid_key] = stamps
                return False, max(1.0, retry)
            stamps.append(now)
            bucket[uid_key] = stamps
            # 防止无限增长：人多了就清最老的一半
            if len(bucket) > 2000:
                bucket.clear()
            return True, 0.0

    def _execute_matched(self, skill, trig, match_vars, ctx, text, bypass=False):
        now = float(ctx.get("now") or time.time())
        run_ctx = dict(ctx)
        run_ctx.update({"text": text, "match": match_vars, "trigger": trig,
                        "now": now, "skill_id": skill["id"]})
        action = trig.get("action") or skill.get("action")
        rate = skill.get("rate_limit")
        if rate and not bypass:
            uid_key = str(ctx.get("uid") or "")
            ok, retry = self._rate_take(skill["id"], uid_key, rate, now)
            if not ok:
                self._log("技能 %s 限流 uid=%s（%.0fs 后可再试）"
                          % (skill["id"], uid_key, retry))
                return {"skill_id": skill["id"], "matched": True, "rate_limited": True,
                        "reply": rate.get("reply") or DEFAULT_RATE_REPLY, "error": ""}
        if not bypass:
            self._state_record(skill["id"], hit=True)
        result = self._run_action(skill, action, run_ctx)
        if not result.get("ok"):
            err = str(result.get("error") or "unknown error")[:300]
            self._log("技能 %s 执行失败: %s" % (skill["id"], err))
            self._state_record(skill["id"], error=err)
            return {"skill_id": skill["id"], "matched": True, "rate_limited": False,
                    "reply": skill.get("on_error") or DEFAULT_ERROR_REPLY, "error": err}
        reply = str(result.get("reply") or "").strip()
        if not reply:
            reply = skill.get("on_error") or DEFAULT_ERROR_REPLY
        return {"skill_id": skill["id"], "matched": True, "rate_limited": False,
                "reply": reply, "error": "",
                "messages": result.get("messages") or []}

    # ---------------- 执行：事件 ----------------
    def _event_route(self, ctx):
        event = ctx.get("event") or {}
        gid = _int_or_none(event.get("group_id") or ctx.get("group_id"))
        uid = _int_or_none(event.get("user_id") or ctx.get("uid"))
        if gid:
            return {"mtype": "group", "uid": uid or 0, "group_id": gid}
        if uid:
            return {"mtype": "private", "uid": uid, "group_id": None}
        return None

    def _normalize_event_messages(self, skill, result, ctx):
        messages = []
        for msg in (result.get("messages") or []):
            if not isinstance(msg, dict) or not msg.get("text"):
                continue
            mtype = "group" if msg.get("mtype") == "group" else "private"
            gid = _int_or_none(msg.get("group_id"))
            uid = _int_or_none(msg.get("uid"))
            if mtype == "group" and not gid:
                continue
            if mtype == "private" and not uid:
                continue
            messages.append({"mtype": mtype, "uid": uid or 0,
                             "group_id": gid if mtype == "group" else None,
                             "text": str(msg.get("text"))[:MAX_REPLY_CHARS]})
            if len(messages) >= 5:
                break
        reply = str(result.get("reply") or "").strip()
        if reply and not messages:
            route = self._event_route(ctx)
            if route:
                route["text"] = reply[:MAX_REPLY_CHARS]
                messages.append(route)
        return messages

    def _execute_event(self, skill, trig, variables, ctx, kind, bypass=False):
        now = float(ctx.get("now") or time.time())
        run_ctx = dict(ctx)
        run_ctx["text"] = str(ctx.get("text") or "")
        run_ctx["match"] = dict(variables)
        run_ctx["trigger"] = trig
        run_ctx["now"] = now
        run_ctx["skill_id"] = skill["id"]
        run_ctx["event_kind"] = kind
        action = trig.get("action") or skill.get("action")
        rate = skill.get("rate_limit")
        if rate and not bypass:
            event = ctx.get("event") or {}
            uid_key = str(event.get("user_id") or ctx.get("uid") or "")
            ok, retry = self._rate_take(skill["id"], uid_key, rate, now)
            if not ok:
                self._log("技能 %s 事件限流 kind=%s uid=%s（%.0fs 后可再试）"
                          % (skill["id"], kind, uid_key, retry))
                return {"skill_id": skill["id"], "kind": kind, "ok": True,
                        "rate_limited": True, "messages": [], "reply": "",
                        "error": ""}
        if not bypass:
            self._state_record(skill["id"], hit=True)
        result = self._run_action(skill, action, run_ctx)
        if not result.get("ok"):
            err = str(result.get("error") or "unknown error")[:300]
            self._log("技能 %s 事件执行失败 kind=%s: %s" % (skill["id"], kind, err))
            self._state_record(skill["id"], error=err)
            return {"skill_id": skill["id"], "kind": kind, "ok": False,
                    "rate_limited": False, "messages": [], "reply": "",
                    "error": err}
        messages = self._normalize_event_messages(skill, result, ctx)
        if messages:
            denied = self._cap_denied(skill, "send")
            if denied:
                self._log("技能 %s 被拒绝：%s" % (skill["id"], denied))
                self._state_record(skill["id"], error=denied)
                return {"skill_id": skill["id"], "kind": kind, "ok": False,
                        "rate_limited": False, "messages": [], "reply": "",
                        "error": denied}
        return {"skill_id": skill["id"], "kind": kind, "ok": True,
                "rate_limited": False, "messages": messages, "reply": "",
                "error": ""}

    def handle_event(self, kind, event_ctx=None):
        """执行命中该事件的技能；返回结果列表（每项含待发送的 messages）。"""
        self._sync_state()
        kind = self._norm_event_kind(kind)
        if not kind:
            return []
        ctx = dict(event_ctx or {})
        ctx.setdefault("now", time.time())
        results = []
        for skill, trig, variables in self._iter_event_matches(kind, ctx):
            try:
                results.append(self._execute_event(skill, trig, variables,
                                                   ctx, kind))
            except Exception as e:
                self._log("技能 %s 事件执行异常: %s" % (skill["id"], e))
                self._state_record(skill["id"], error=str(e)[:300])
        return results

    # ---------------- 对消息入口 ----------------
    def handle_text(self, text, ctx=None):
        """消息文本入口。命中返回 dict（含 reply），没命中返回 None。"""
        text = str(text or "").strip()
        if not text:
            return None
        self._sync_state()
        ctx = dict(ctx or {})
        mtype = str(ctx.get("mtype") or "private")
        role = str(ctx.get("role") or DEFAULT_ROLE)
        with self._lock:
            skills = list(self._skills.values())
        for skill in skills:
            if not self._enabled(skill):
                continue
            if role not in skill["permissions"]["roles"]:
                continue
            hit = self._match_text(skill, text, mtype)
            if not hit:
                continue
            trig, variables = hit
            return self._execute_matched(skill, trig, variables, ctx, text)
        return None

    # ---------------- 定时器 ----------------
    def tick(self, now=None):
        """执行 timer 触发（P0 就是简单 interval）；返回要主动发出的消息列表。

        每项：{"mtype": "private"/"group", "uid": int, "group_id": int|None,
                "text": str}
        """
        now = float(now if now is not None else time.time())
        out = []
        with self._lock:
            skills = list(self._skills.values())
        for skill in skills:
            if not self._enabled(skill):
                continue
            for trig in skill["triggers"]:
                if trig["type"] != "timer":
                    continue
                interval = max(5, min(int(trig.get("interval") or 60), 86400))
                key = "%s:%s" % (skill["id"], trig.get("name") or "timer")
                with self._lock:
                    last = self._timer_last.get(key, 0.0)
                    if now - last < interval:
                        continue
                    self._timer_last[key] = now
                action = trig.get("action") or skill.get("action")
                ctx = {"text": "", "uid": 0, "mtype": "timer", "group_id": None,
                       "role": "system", "match": {}, "trigger": trig,
                       "now": now, "skill_id": skill["id"]}
                result = self._run_action(skill, action, ctx)
                if not result.get("ok"):
                    err = str(result.get("error") or "unknown error")[:300]
                    self._log("技能 %s 定时执行失败: %s" % (skill["id"], err))
                    self._state_record(skill["id"], error=err)
                    continue
                for msg in (result.get("messages") or []):
                    if not isinstance(msg, dict) or not msg.get("text"):
                        continue
                    out.append({"mtype": "group" if msg.get("mtype") == "group"
                                else "private",
                                "uid": int(msg.get("uid") or 0),
                                "group_id": msg.get("group_id"),
                                "text": str(msg["text"])[:MAX_REPLY_CHARS]})
        return out

    # ---------------- WebUI 调试 ----------------
    def test(self, skill_id, text, ctx=None):
        """控制台调试：绕过 enabled/限流，dry_run 不写技能存储、不发真实 http。"""
        sid = str(skill_id or "").strip()
        text = str(text or "").strip()
        skill = self.get_skill(sid)
        if not skill:
            return {"ok": False, "error": "没有这个技能: %s" % sid, "reply": ""}
        ctx = dict(ctx or {})
        ctx.setdefault("mtype", "private")
        ctx.setdefault("role", "owner")
        ctx["dry_run"] = True
        hit = self._match_text(skill, text, str(ctx.get("mtype") or "private"))
        if not hit:
            return {"ok": False,
                    "error": "没有命中该技能的触发条件（检查文本/命令前缀）",
                    "reply": ""}
        trig, variables = hit
        result = self._execute_matched(skill, trig, variables, ctx, text, bypass=True)
        out = {"ok": not result.get("error"),
               "reply": result.get("reply") or "",
               "skill_id": sid}
        if result.get("error"):
            out["error"] = result["error"]
        return out

    def test_event(self, skill_id, kind, ctx=None):
        """控制台调试事件技能：dry-run（不写存储、不发真实 http、不真的发消息）。

        返回 {"ok","skill_id","kind","messages":[...],"reply","error"?}。
        """
        sid = str(skill_id or "").strip()
        kind = self._norm_event_kind(kind)
        skill = self.get_skill(sid)
        if not skill:
            return {"ok": False, "error": "没有这个技能: %s" % sid,
                    "skill_id": sid, "kind": kind, "messages": [], "reply": ""}
        ctx = dict(ctx or {})
        ctx.setdefault("role", "owner")
        ctx.setdefault("event", {})
        if not isinstance(ctx.get("event"), dict):
            ctx["event"] = {}
        ctx["event"].setdefault("event_kind", kind)
        ctx["dry_run"] = True
        trig = None
        variables = None
        for candidate in skill["triggers"]:
            variables = self._match_event_trigger(candidate, kind, ctx)
            if variables is not None:
                trig = candidate
                break
        if trig is None:
            return {"ok": False,
                    "error": "该技能没有匹配此事件 kind 的 trigger（kinds 不包含 %s）"
                             % kind,
                    "skill_id": sid, "kind": kind, "messages": [], "reply": ""}
        result = self._execute_event(skill, trig, variables, ctx, kind,
                                     bypass=True)
        out = {"ok": bool(result.get("ok")), "skill_id": sid, "kind": kind,
               "messages": result.get("messages") or [],
               "reply": result.get("reply") or ""}
        if result.get("error"):
            out["error"] = result["error"]
        return out
