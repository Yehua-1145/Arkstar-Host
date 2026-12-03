#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""让模型实时看界面、自己决定点哪里。

思路：无障碍的 /dump 就是一棵带文字的 UI 树。与其在代码里硬编码
"点第几个坐标"，不如每一步都把当前界面交给模型，让它输出一个动作。

动作协议（模型只输出 JSON）：
  {"action":"tap_text","text":"大号"}     点包含该文字的节点
  {"action":"tap_xy","x":540,"y":900}     按坐标点（兜底）
  {"action":"type","text":"内容"}          往当前焦点输入
  {"action":"key","key":"back|home"}      按键
  {"action":"done"}                       目标达成
  {"action":"fail","reason":"..."}         放弃

安全约束：不做滑动；每步强制间隔；最多 max_steps 步。
"""
import json
import os
import time
import urllib.request

A11Y = "http://127.0.0.1:8081"
MAX_STEPS = 8
STEP_GAP = 1.6


def _log(m):
    try:
        print("[sys-ai] " + str(m), flush=True)
    except Exception:
        pass


def _cfg():
    d = {}
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "config.json"), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        pass
    return {
        "key": d.get("api_key") or "",
        "url": d.get("base_url") or "https://api.deepseek.com/chat/completions",
        "model": d.get("model") or "deepseek-chat",
    }


def _post(path, payload, timeout=12):
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(A11Y + path, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        return {"ok": False, "err": str(e)}


def snapshot(limit=40):
    try:
        with urllib.request.urlopen(A11Y + "/dump?limit=%d" % limit, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        return {"pkg": "", "items": [], "err": str(e)}
    items = []
    for n in (d.get("nodes") or []):
        t = (n.get("text") or "").strip()
        desc = (n.get("desc") or "").strip()
        cls = n.get("cls") or ""
        nid = n.get("id") or ""
        label = t or desc
        is_input = (cls == "EditText") or ("input" in nid.lower())
        if not label:
            if not is_input:
                continue
            label = "[输入框]"          # 输入框通常没有文字，得让模型看得见
        # 顶部 260px 内是状态栏/聊天标题/头像，点了会打开资料卡——直接不给模型看
        if (n.get("y") or 0) < 260:
            continue
        items.append({
            "label": label[:40],
            "cls": n.get("cls") or "",
            "id": n.get("id") or "",
            "input": bool(is_input),
            "x": n.get("x"), "y": n.get("y"),
            "clickable": bool(n.get("clickable")),
        })
    return {"pkg": d.get("pkg") or "", "items": items[:limit]}


SYSTEM = (
    "你是一个安卓手机操作助手。给你当前界面的元素列表，你要完成用户给的目标。\n"
    "每一步只能输出一个 JSON 动作，不要输出任何解释。\n"
    "动作格式：\n"
    '  {"action":"focus_input"}\n'
    '  {"action":"tap_text","text":"要点的文字片段"}\n'
    '  {"action":"tap_xy","x":540,"y":900}\n'
    '  {"action":"type","text":"要输入的内容"}\n'
    '  {"action":"key","key":"back"}\n'
    '  {"action":"done"}\n'
    '  {"action":"fail","reason":"原因"}\n'
    "规则：\n"
    "1. 能用 tap_text 就不要用 tap_xy；文字只需给能唯一匹配的一小段。\n"
    "2. 不允许输出滑动/拖拽类动作。\n"
    "3. 已经在目标聊天页时：先 focus_input 聚焦输入框，再 type 输入内容，最后 tap_text 点「发送」。\n"
    "   输入框在列表里显示为 [输入框]。\n"
    "4. 找不到目标元素就 fail，不要瞎点；不要点顶部标题栏或头像。\n"
    "5. 点会话时选「消息列表里的那一行」（通常带最后一条消息预览）。\n"
    "6. 如果界面是桌面（launcher），输出 fail，让程序自己把 QQ 拉起来。\n"
    "7. 最后必须输出 done 或 fail。"
)


def ask(goal, snap, history):
    c = _cfg()
    if not c["key"]:
        return {"action": "fail", "reason": "没有 API Key"}
    lines = ["包名: %s" % snap.get("pkg"), "元素列表:"]
    for i, it in enumerate(snap.get("items") or []):
        lines.append("%2d. %-28s class=%s clickable=%s pos=(%s,%s)"
                     % (i, it["label"], it["cls"], it["clickable"], it["x"], it["y"]))
    if history:
        lines.append("")
        lines.append("已经做过的动作:")
        lines.extend("  " + h for h in history[-6:])
    body = {
        "model": c["model"],
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": "目标：%s\n\n%s" % (goal, "\n".join(lines))},
        ],
        "temperature": 0.2,
        "max_tokens": 200,
    }
    req = urllib.request.Request(
        c["url"], data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + c["key"]})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        text = d["choices"][0]["message"]["content"]
    except Exception as e:
        return {"action": "fail", "reason": "模型调用失败: %s" % e}
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {"action": "fail", "reason": "模型没给 JSON: %s" % text[:60]}
    try:
        return json.loads(text[start:end + 1])
    except Exception as e:
        return {"action": "fail", "reason": "JSON 解析失败: %s" % e}


def ime_shown():
    """输入法有没有弹出来（键盘没起来时 /type 会报 no focused input）。"""
    try:
        import subprocess as _sp
        pr = _sp.run(["sh", "-c", "dumpsys input_method | grep -m1 mInputShown"],
                     capture_output=True, text=True, timeout=6)
        return "mInputShown=true" in ((pr.stdout or "") + (pr.stderr or ""))
    except Exception:
        return False


def focus_input(wait=3.0):
    """点输入框，并等键盘弹出。返回 (ok, 说明)"""
    edit = None
    for n in snapshot(40).get("items") or []:
        if n.get("input") or (n.get("cls") == "EditText") or \
                ("input" in (n.get("id") or "").lower()):
            edit = n
            break
    if not edit:
        return False, "界面上没有输入框"
    r = _post("/tap", {"x": edit["x"], "y": edit["y"]})
    if not (r or {}).get("ok"):
        return False, "点输入框失败: %s" % r
    t0 = time.time()
    while time.time() - t0 < wait:
        if ime_shown():
            return True, "输入框已聚焦（键盘已弹）"
        time.sleep(0.4)
    return False, "点了输入框但键盘没弹"


def _do(act, fallback_text):
    a = (act.get("action") or "").lower()
    if a == "tap_text":
        t = act.get("text") or ""
        if not t:
            return False, "tap_text 缺文字"
        r = _post("/tap", {"text": t})
        return bool((r or {}).get("ok")), "tap_text %r -> %s" % (t, r)
    if a == "tap_xy":
        r = _post("/tap", {"x": int(act.get("x") or 0), "y": int(act.get("y") or 0)})
        return bool((r or {}).get("ok")), "tap_xy -> %s" % r
    if a == "focus_input":
        ok, msg = focus_input()
        return ok, msg
    if a == "type":
        t = act.get("text") or fallback_text
        r = _post("/type", {"text": t})
        if not (r or {}).get("ok"):
            # 键盘没弹时先聚焦再试一次
            ok0, msg0 = focus_input()
            _log("type 失败，重新聚焦: %s" % msg0)
            time.sleep(0.6)
            r = _post("/type", {"text": t})
        return bool((r or {}).get("ok")), "type -> %s" % r
    if a == "key":
        r = _post("/key", {"key": act.get("key") or "back"})
        return bool((r or {}).get("ok")), "key -> %s" % r
    return False, "未知动作 %s" % a


def run_goal(goal, max_steps=MAX_STEPS):
    """模型一步步操作，直到 done / fail / 步数用尽。返回 (ok, 说明)"""
    # 先把 QQ 拉到前台，否则模型只会看到桌面
    try:
        import qq_system as _qs
        if not _qs._qq_foreground():
            _qs._launch_qq()
            time.sleep(1.5)
    except Exception as e:
        _log("拉起 QQ 失败: %s" % e)

    history = []
    for step in range(max_steps):
        snap = snapshot()
        act = ask(goal, snap, history)
        a = (act.get("action") or "").lower()
        _log("step%d %s" % (step + 1, json.dumps(act, ensure_ascii=False)[:120]))
        if a == "done":
            return True, "完成（%d 步）" % (step + 1)
        if a == "fail":
            return False, act.get("reason") or "模型放弃"
        ok, msg = _do(act, goal)
        history.append(msg[:80])
        if not ok:
            _log("动作失败: %s" % msg)
        time.sleep(STEP_GAP)
    return False, "超过 %d 步仍未完成" % max_steps


if __name__ == "__main__":
    import sys
    g = " ".join(sys.argv[1:]) or "打开与「大号」的聊天"
    print(run_goal(g))
