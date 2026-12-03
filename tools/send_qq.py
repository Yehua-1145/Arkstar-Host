#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用手机 QQ 自己发一条消息（走 UI + ADBKeyboard，中文没问题）。

用法（root）：
    python3 send_qq.py --to 10003 --text "在吗"
    python3 send_qq.py --to "基沃托斯核电站" --text "来了" --type group
    python3 send_qq.py --to 10003 --text "..." --dry-run

行为尽量像人：
  · 打开会话后随机停顿
  · 输入后随机 0.6~2.2 秒才点发送
  · 文本过长时按标点拆成两条，中间有间隔
"""
import argparse
import os
import random
import re
import subprocess
import sys
import time

UI = "/sdcard/qq_send_ui.xml"

# su 的绝对路径（Magisk 在 /debug_ramdisk/su，不一定在 PATH 里）
SU = "/debug_ramdisk/su" if os.path.exists("/debug_ramdisk/su") else "su"


def sh(cmd, timeout=60):
    """执行 shell 命令：已经是 root 就直接跑，否则套一层 su。"""
    try:
        if os.geteuid() == 0:
            r = subprocess.run(["sh", "-c", cmd], capture_output=True,
                               text=True, timeout=timeout)
        else:
            r = subprocess.run([SU, "-c", cmd], capture_output=True,
                               text=True, timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        return "sh error: %s" % e


def dump():
    sh("uiautomator dump %s >/dev/null 2>&1" % UI)
    xml = ""
    try:
        with open(UI.replace("/sdcard", "/sdcard"), encoding="utf-8", errors="replace") as f:
            xml = f.read()
    except Exception:
        pass
    return xml


def nodes(xml):
    out = []
    for m in re.finditer(r"<node[^>]*>", xml):
        s = m.group(0)
        t = re.search(r'text="([^"]*)"', s)
        d = re.search(r'content-desc="([^"]*)"', s)
        c = re.search(r'class="([^"]*)"', s)
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', s)
        if not b:
            continue
        out.append({
            "text": (t.group(1) if t else ""),
            "desc": (d.group(1) if d else ""),
            "cls": (c.group(1) if c else ""),
            "x": (int(b.group(1)) + int(b.group(3))) // 2,
            "y": (int(b.group(2)) + int(b.group(4))) // 2,
        })
    return out


def tap(x, y):
    sh("input tap %d %d" % (x, y))


def wake_screen():
    """点亮屏幕并解锁。

    注意：只能用 KEYCODE_WAKEUP（唤醒键），不能用 POWER —— POWER 是开关，
    息屏时按一下会开，亮屏时按一下会关，会把情况弄得更糟（踩过）。
    """
    for attempt in range(3):
        out = sh("dumpsys power | grep -m1 mWakefulness")
        if "Awake" in out:
            break
        sh("input keyevent KEYCODE_WAKEUP")
        time.sleep(0.7)
    sh("wm dismiss-keyguard")
    time.sleep(0.4)
    out = sh("dumpsys power | grep -m1 mWakefulness")
    return "Awake" in out


def reset_to_list():
    """确保回到会话列表（QQ 可能停在任何页面：资料卡、聊天页、通知页…）。"""
    for _ in range(5):
        ns = nodes(dump())
        in_chat = any(n["cls"].endswith("EditText") for n in ns)
        has_search = any((n["text"] or "") in ("搜索", "搜索栏") for n in ns)
        # 列表页特征：有搜索框、没有输入框
        if (not in_chat) and has_search:
            return True
        # 退回上一层
        sh("input keyevent 4")
        time.sleep(1.2)
    ns = nodes(dump())
    return not any(n["cls"].endswith("EditText") for n in ns)


def open_chat(target, title=""):
    """
    回到会话列表 → 按标题找到目标 → 打开。

    规则（血泪教训）：
      · 先退到列表（否则可能还在别的会话里，直接以为"已经在聊天页"）
      · 只认标题文字匹配，绝不"点第一行"
      · 找不到就失败，不做任何兜底
    """
    want = title or target

    reset_to_list()

    # 0) 如果当前已经在这个会话里，直接用
    ns0 = nodes(dump())
    if any(n["cls"].endswith("EditText") for n in ns0):
        if any(want in (n["text"] or n["desc"] or "") for n in ns0 if n["y"] < 220):
            return True

    # 1) 退回列表：列表页没有输入框
    for _ in range(4):
        ns = nodes(dump())
        if not any(n["cls"].endswith("EditText") for n in ns):
            break
        sh("input keyevent 4")
        time.sleep(1.5)

    # 2) 在列表里按标题找
    for _ in range(2):
        sh("am start -n com.tencent.mobileqq/.activity.SplashActivity >/dev/null 2>&1")
        time.sleep(2.0)
        ns = nodes(dump())
        for n in ns:
            label = n["desc"] or n["text"]
            if label and want in label and n["y"] > 250:
                tap(n["x"], n["y"])
                time.sleep(2.5)
                return any(x["cls"].endswith("EditText") for x in nodes(dump()))
        sh("input keyevent 4")
        time.sleep(1.2)
    return False


ADB_IME = "com.android.adbkeyboard/.AdbIME"
USER_IME = "com.sohu.inputmethod.sogou/.SogouIME"


def ensure_adb_ime():
    """发送前切到 ADBKeyboard（不然中文发不出去）。"""
    sh("ime enable %s >/dev/null 2>&1" % ADB_IME)
    sh("ime set %s >/dev/null 2>&1" % ADB_IME)
    time.sleep(0.5)


def restore_ime():
    """发完切回你平时用的输入法，别影响自己打字。"""
    sh("ime set %s >/dev/null 2>&1" % USER_IME)


def clear_input():
    """清掉输入框里残留的草稿（ADBKeyboard 支持 ADB_CLEAR_TEXT）。"""
    sh("am broadcast -a ADB_CLEAR_TEXT >/dev/null 2>&1")
    time.sleep(0.4)


def input_text_of():
    """读当前输入框的文字（用于确认是否真的发出去了）。"""
    for n in nodes(dump()):
        if n["cls"].endswith("EditText"):
            return n.get("text") or ""
    return ""


def type_text(text):
    sh("am broadcast -a ADB_INPUT_TEXT --es msg '%s' >/dev/null 2>&1"
       % text.replace("'", "\u2019"))
    time.sleep(random.uniform(0.5, 1.4))


def chat_contains(text):
    """聊天页里是否真的出现了这段文字（用它判断发没发出去，比看输入框可靠）。"""
    probe = (text or "").strip()[:10]
    if not probe:
        return False
    for n in nodes(dump()):
        if probe in (n["text"] or ""):
            return True
    return False


def press_send(text=""):
    """点发送，并用"聊天记录里出现了这条"来判定成功；最多试 3 次。"""
    for attempt in range(3):
        ns = nodes(dump())
        send = next((n for n in ns if n["text"] == "发送" or n["desc"] == "发送"), None)
        if send is None:
            edit = next((n for n in ns if n["cls"].endswith("EditText")), None)
            if edit is None:
                return False
            send = {"x": min(edit["x"] + 470, 1000), "y": edit["y"]}
        time.sleep(random.uniform(0.7, 1.8))
        tap(send["x"], send["y"])
        time.sleep(2.0)
        if chat_contains(text):
            return True
        print("  第 %d 次没发出去（聊天记录里没有）" % (attempt + 1))
        # 可能还留在输入框，清掉再来
        if input_text_of():
            clear_input()
            time.sleep(0.5)
            type_text(text)
            time.sleep(0.8)
    return False


def split_text(text):
    if len(text) <= 42:
        return [text]
    parts = re.split(r"(?<=[。！？~…])", text)
    parts = [p.strip() for p in parts if p.strip()]
    if len(parts) <= 1:
        mid = len(text) // 2
        return [text[:mid], text[mid:]]
    out, cur = [], ""
    for p in parts:
        if len(cur) + len(p) <= 42:
            cur += p
        else:
            if cur:
                out.append(cur)
            cur = p
    if cur:
        out.append(cur)
    return out[:3]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True, help="QQ 号或会话名")
    ap.add_argument("--text", required=True)
    ap.add_argument("--type", default="private")
    ap.add_argument("--title", default="", help="会话标题（用于校验，防止发错群）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    pieces = split_text(args.text)
    print("目标: %s (%s)，共 %d 段" % (args.to, args.type, len(pieces)))
    if args.dry_run:
        for p in pieces:
            print("  [dry] %s" % p)
        return 0

    ensure_adb_ime()
    if not wake_screen():
        print("屏幕没能点亮，放弃发送")
        restore_ime()
        return 6

    if not open_chat(args.to, args.title):
        print("打开会话失败")
        return 2

    # 关键校验：确认打开的就是目标会话，否则一个字都不输入
    if args.title:
        ns = nodes(dump())
        title_ok = any(args.title in (n["text"] or n["desc"] or "")
                       for n in ns if n["y"] < 220)
        if not title_ok:
            print("会话标题不匹配（期望「%s」），已中止，未发送任何内容" % args.title)
            return 5
        print("标题校验通过:", args.title)

    ns = nodes(dump())
    edit = next((n for n in ns if n["cls"].endswith("EditText")), None)
    if edit is None:
        print("没找到输入框")
        restore_ime()
        return 3
    tap(edit["x"], edit["y"])
    time.sleep(random.uniform(0.6, 1.2))

    clear_input()
    for i, piece in enumerate(pieces):
        if i > 0:
            time.sleep(random.uniform(1.2, 2.8))
        type_text(piece)
        if not press_send(piece):
            print("发送失败（第 %d 段）" % (i + 1))
            restore_ime()
            return 4
        print("已发送第 %d 段: %s" % (i + 1, piece[:24]))

    restore_ime()
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
