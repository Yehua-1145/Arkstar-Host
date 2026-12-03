#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3 骨架：收走系统通道，发走协议端。

当前只实现"能跑通的最小闭环"，图片/群聊/补偿留了明确的 TODO。
设计说明见 docs/v3-design.md。

用法（手机上，root）：
    python3 v3_bridge.py --once        # 处理一批通知就退出（调试用）
    python3 v3_bridge.py               # 常驻

注意：这是骨架，默认 dry-run，不会真的发消息。加 --send 才发。
"""
import argparse
import hashlib
import json
import os
import re
import shlex
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
AIBOT_DIR = HERE

NOTIFY_QUEUE = "/data/user/0/com.botagent/files/aibot/qq_notify.jsonl"
STATE = os.path.join(AIBOT_DIR, "v3_state.json")
OUTBOX = os.path.join(AIBOT_DIR, "v3_outbox.jsonl")
LOG_FILE = os.path.join(AIBOT_DIR, "v3_bridge.log")

DEDUP_WINDOW = 10          # 同一 key 10 秒内只处理一次
STALE_SECONDS = 180        # 默认超过 3 分钟的通知不处理（可在 config 里改）


def _stale_seconds():
    try:
        with open(os.path.join(AIBOT_DIR, "config.json"), encoding="utf-8") as f:
            v = json.load(f).get("v3_stale_seconds")
        if v:
            return int(v)
    except Exception:
        pass
    return STALE_SECONDS


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"last_post": 0, "recent": {}}


def save_state(st):
    try:
        recent = st.get("recent") or {}
        now = time.time()
        st["recent"] = {k: v for k, v in recent.items() if now - v < 300}
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
    except Exception as e:
        log("保存状态失败: %s" % e)


def load_config():
    try:
        with open(os.path.join(AIBOT_DIR, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


_GROUP_CACHE = {"ts": 0, "names": set()}


def _group_names():
    """读群名白名单（qq_sys_groups.json），用于准确识别群通知。"""
    now = time.time()
    if now - _GROUP_CACHE["ts"] < 60 and _GROUP_CACHE["names"]:
        return _GROUP_CACHE["names"]
    names = set()
    try:
        p = os.path.join(AIBOT_DIR, "qq_sys_groups.json")
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for v in data.values():
                if isinstance(v, str) and v.strip():
                    names.add(v.strip())
    except Exception:
        pass
    _GROUP_CACHE["ts"] = now
    _GROUP_CACHE["names"] = names
    return names


def normalize(item, cfg):
    """通知 → 统一消息结构。返回 None 表示跳过。

    只处理私聊：群消息的通知标题常带"(N条新消息)"，但有时不带，
    所以再用正文特征兜底判断（"昵称: 内容" 中间带冒号多为群播报）。
    """
    title = (item.get("title") or "").strip()
    text = (item.get("text") or "").strip()
    post = int(item.get("post") or 0)
    if not title or not text or not post:
        return None

    if (time.time() * 1000 - post) > _stale_seconds() * 1000:
        return None

    skip_titles = ("下线通知", "登录", "安全", "腾讯", "QQ安全中心")
    if any(title.startswith(x) for x in skip_titles):
        return None

    # 群聊判定（三重）：标题带"(N条新消息)" / 标题带括号 / 正文里出现"某人: "
    is_group = False
    if "条新消息" in title or title.endswith(")"):
        is_group = True
    gnames = _group_names()
    if not is_group:
        base = title.split("(")[0].strip()
        if base in gnames:
            is_group = True
    if not is_group and re.match(r"^[^\s:：]{1,16}[:：]\s*\S", text) and "" == (item.get("sub") or ""):
        # 正文形如 "昵称: 内容" 且是群播报的常见格式
        if ":" in text or "：" in text:
            is_group = True
    if not is_group:
        m = re.match(r"^[^:：]{1,20}[:：]\s*\S", text)
        # 私聊正文一般不会有"昵称: xxx"这种前缀（我们自己的通知里带 ticker 才有）
        if m and (item.get("sub") == ""):
            pass  # 无法仅凭此判定，保持私聊
    if is_group:
        log("跳过群消息: %s" % title[:20])
        return None

    # 只处理私聊
    if not str(cfg.get("v3_private_only", True)):
        pass

    name = title
    if "条新消息" in name:
        name = name.split("(")[0]

    msg = {
        "id": "notif-%d" % post,
        "from_name": name,
        "to": "private",
        "text": text,
        "ts": post,
        "source": "system",
    }
    return msg


def dedup(st, msg):
    key = hashlib.md5((str(msg["from_name"]) + "|" + msg["text"]).encode("utf-8")).hexdigest()
    now = time.time()
    recent = st.get("recent") or {}
    if key in recent and now - recent[key] < DEDUP_WINDOW:
        return True
    recent[key] = now
    st["recent"] = recent
    return False


def read_new(st):
    if not os.path.exists(NOTIFY_QUEUE):
        return []
    items = []
    try:
        with open(NOTIFY_QUEUE, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    it = json.loads(line)
                except Exception:
                    continue
                post = int(it.get("post") or 0)
                if post > st.get("last_post", 0):
                    items.append(it)
    except Exception as e:
        log("读通知失败: %s" % e)
    return items


def _looks_like_error(text):
    """判断模型返回的是不是错误信息（这种绝对不能发出去）。"""
    t = (text or "").strip()
    if not t:
        return True
    bad_markers = ("HTTP 4", "HTTP 5", "error", "Error", "Traceback",
                   "本鱼卡了一下", "api_error", "invalid_request")
    if t.startswith("(") or t.startswith("【"):
        for m in bad_markers:
            if m in t:
                return True
    for m in ("HTTP 422", "HTTP 400", "HTTP 401", "HTTP 429", "HTTP 500"):
        if m in t:
            return True
    return False


def reply_text(msg, cfg):
    """调模型生成回复（复用 agent.run_agent，和主机器人同一套人设/工具）。"""
    try:
        import agent
        mode = "normal"
        try:
            with open(os.path.join(AIBOT_DIR, "mode.txt"), encoding="utf-8") as f:
                m = f.read().strip()
            if m:
                mode = m
        except Exception:
            pass

        out = agent.run_agent(msg["text"], verbose=False, mode=mode,
                              turn_ctx={"kind": "private",
                                        "nick": msg["from_name"]})
        out = (out or "").strip()
        if _looks_like_error(out):
            log("模型返回异常内容，已丢弃: %s" % out[:80])
            return ""
        return out
    except Exception as e:
        log("生成回复失败: %s" % e)
        return ""


def push_outbox(rec):
    try:
        with open(OUTBOX, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as e:
        log("写 outbox 失败: %s" % e)


def _su_path():
    """找 su 的真实路径（Magisk 在 /debug_ramdisk/su，不在 PATH 里）。"""
    for p in ("/debug_ramdisk/su", "/system/xbin/su", "/system/bin/su", "su"):
        if os.path.exists(p) or p == "su":
            return p
    return "su"


SU = _su_path()


def send_via_ui(rec):
    """用手机 QQ 自己把消息发出去（UI + ADBKeyboard，带标题校验）。"""
    import subprocess as _sp
    script = "/data/local/tmp/send_qq.py"
    pybin = "/data/data/com.termux/files/usr/bin/python3"
    if not os.path.isfile(script):
        log("缺少发送脚本: %s" % script)
        return False
    title = rec.get("to_title") or rec.get("to_name") or ""
    cmd = "%s %s --to %s --title %s --text %s" % (
        pybin, script, shlex.quote(str(rec.get("to_name") or "")),
        shlex.quote(title), shlex.quote(rec.get("text") or ""))
    try:
        if os.geteuid() == 0:
            pr = _sp.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=120)
        else:
            pr = _sp.run([SU, "-c", cmd], capture_output=True, text=True, timeout=120)
        out = ((pr.stdout or "") + (pr.stderr or "")).strip()
        log("发送结果: %s" % out.replace("\n", " | ")[-160:])
        return "完成" in out or "已发送" in out
    except Exception as e:
        log("发送异常: %s" % e)
        return False


def send_via_onebot(rec, cfg):
    """保留接口：以后接协议端就实现这里。"""
    return send_via_ui(rec)


def one_round(send=False):
    cfg = load_config()
    st = load_state()
    items = read_new(st)
    handled = 0
    for it in items:
        post = int(it.get("post") or 0)
        st["last_post"] = max(st.get("last_post", 0), post)
        msg = normalize(it, cfg)
        if not msg:
            continue
        if dedup(st, msg):
            continue
        handled += 1
        log("收到 %s/%s: %s" % (msg["to"], msg["from_name"], msg["text"][:50]))
        text = reply_text(msg, cfg)
        if not text:
            log("没有可用回复，本条跳过")
            continue
        rec = {
            "to": msg["to"],
            "to_name": msg["from_name"],
            "to_title": msg["from_name"],   # 发送时校验会话标题，防发错群
            "text": text,
            "ts": int(time.time()),
        }
        push_outbox(rec)
        if send:
            send_via_onebot(rec, cfg)
        else:
            log("dry-run，未发送")
    save_state(st)
    return handled


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--send", action="store_true", help="真的发送（默认干跑）")
    ap.add_argument("--interval", type=float, default=3.0)
    args = ap.parse_args()

    log("v3 bridge 启动（send=%s）" % args.send)
    if args.once:
        n = one_round(args.send)
        log("本轮处理 %d 条" % n)
        return 0
    while True:
        try:
            one_round(args.send)
        except KeyboardInterrupt:
            return 0
        except Exception as e:
            log("轮询异常: %s" % e)
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
