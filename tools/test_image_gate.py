#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""搜图类工具前缀门控单测（2.2.277-exp.3 引入 / exp.4 改为带 "/" 的命令前缀）。

用法：
    D:\\py\\python.exe -X utf8 tools\\test_image_gate.py

覆盖：
  1. 前缀列表匹配（默认三前缀都带 "/" / 自定义 / 空列表=全禁用 / 非法值回退默认）
  2. 去 @机器人、@昵称、首尾空白；全角 "／" 归一为 "/"；不带 "/" 自然说法拒绝
  3. 门控未放行时：搜图工具不下发、分发层硬校验返回 ok=false 的 JSON
  4. 门控放行时：搜图工具正常下发（NORMAL/E/J/AUTO 模式逻辑不变）
  5. 非图片工具（shell / 文件 / 截图 / 短信 / 音量 / 打开应用 / 聊天记忆…）不受影响
  6. 配置热读取（每次 turn 重新读 config.json，改配置不用重启）
  7. 日志格式：IMGTOOL gate allow prefix=... / IMGTOOL gate deny prefix=... text=...
"""

import contextlib
import io
import json
import sys

AIBOT = r"E:\Arkstar-Host个人端项目\源码\aibot"
if AIBOT not in sys.path:
    sys.path.insert(0, AIBOT)

import agent as ag  # noqa: E402

PASS = 0
FAIL = 0

DEFAULT_PREFIXES = ["/来张图", "/搜发", "/搜车牌号"]


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s  %s" % (name, str(detail)[:300]))


def _tools():
    return [t["function"]["name"] for t in ag._tools_for_session()]


def _gate_log(text):
    """捕获 _imgtool_log 的输出。"""
    state = ag.image_gate_state(text)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ag._imgtool_log(state)
    return state, buf.getvalue().strip()


def _cleanup():
    ag.set_turn_image_gate(None)
    ag.set_restricted(False, False)


# ===========================================================================
# 1. 前缀匹配 / 文本清洗
# ===========================================================================
print("\n[1] 前缀匹配与 @/斜杠清洗（默认前缀都带斜杠）")
check("默认前缀三个（带 /）", ag.DEFAULT_IMAGE_TOOL_PREFIXES == DEFAULT_PREFIXES,
      ag.DEFAULT_IMAGE_TOOL_PREFIXES)

cases_ok = [
    ("/搜发猫猫", "/搜发"),
    ("/搜发 猫猫", "/搜发"),
    ("/来张图", "/来张图"),
    ("/来张图 二次元", "/来张图"),
    ("/搜车牌号 ABC123", "/搜车牌号"),
]
for text, want in cases_ok:
    st = ag.image_gate_state(text)
    check("放行 %r -> %s" % (text, want),
          st["allowed"] and st["matched"] == want, st)

cases_deny = [
    "晚上好",
    "来张图",             # exp.4：不带 "/" 的自然说法一律拒绝
    "搜发猫猫",           # 同上（没有命令前缀）
    "来点图",             # 只有 "/来张图"
    "来张图 二次元",      # 前缀必须在开头且带 "/"
    "我想搜发图",         # 前缀必须在开头
    "发表情",
    "",
]
for text in cases_deny:
    st = ag.image_gate_state(text)
    check("拒绝 %r" % text, (not st["allowed"]) and st["matched"] == "", st)

norm_cases = [
    ("[CQ:at,qq=12345] /搜发猫猫", "/搜发猫猫"),
    ("[CQ:at,qq=12345][CQ:at,qq=678] /来张图 猫", "/来张图 猫"),
    ("@本鱼 /搜发猫猫", "/搜发猫猫"),
    ("@本鱼 @小助手 @群友 /搜车牌号 123", "/搜车牌号 123"),
    ("  /  搜发 猫猫  ", "/搜发 猫猫"),     # 斜杠保留，斜杠后的空格去掉
    ("／来张图", "/来张图"),                # 全角斜杠归一
    ("  晚上好  ", "晚上好"),
    (None, ""),
]
for raw, want in norm_cases:
    got = ag.strip_image_gate_text(raw)
    check("清洗 %r -> %r" % (raw, want), got == want, got)

# ===========================================================================
# 2. 配置：默认 / 自定义 / 空列表 / 非法值 / 热读取
# ===========================================================================
print("\n[2] image_tool_prefixes 配置")
check("缺省配置用默认三前缀",
      ag.image_tool_prefixes({}) == DEFAULT_PREFIXES)
check("没有该键也用默认",
      ag.image_tool_prefixes({"model": "x"}) == DEFAULT_PREFIXES)
check("自定义前缀生效",
      ag.image_tool_prefixes({"image_tool_prefixes": ["查", " 图 ", ""]}) == ["查", "图"])
check("空列表 = 禁用全部搜图工具",
      ag.image_tool_prefixes({"image_tool_prefixes": []}) == [])
check("非法类型回退默认",
      ag.image_tool_prefixes({"image_tool_prefixes": "搜"}) == DEFAULT_PREFIXES)
check("None 值回退默认",
      ag.image_tool_prefixes({"image_tool_prefixes": None}) == DEFAULT_PREFIXES)

st = ag.image_gate_state("晚上好", [])
check("空配置时任何文本都拒绝", not st["allowed"] and st["prefixes"] == [], st)
st = ag.image_gate_state("查猫猫", ["查"])
check("自定义前缀命中", st["allowed"] and st["matched"] == "查", st)

# 热读取：模拟 config.json 变化（每次 turn 重新读，不用重启）
_orig_load = ag._load_config
try:
    ag._load_config = lambda: {"image_tool_prefixes": ["查"]}
    check("热读取：改配置后立即生效", ag.image_tool_prefixes() == ["查"])
    st = ag.set_turn_image_gate("查猫猫")
    check("热读取：本 turn 用新前缀放行", st["allowed"] and st["matched"] == "查", st)

    ag._load_config = lambda: {"image_tool_prefixes": []}
    st = ag.set_turn_image_gate("搜发猫猫")
    check("热读取：[] 时搜图工具全禁", not st["allowed"], st)
finally:
    ag._load_config = _orig_load

# ===========================================================================
# 3. 未放行：工具列表不下发 + 分发层硬校验
# ===========================================================================
print("\n[3] 门控拒绝（普通聊天「晚上好」）")
_cleanup()
st = ag.set_turn_image_gate("晚上好")
check("门控状态为拒绝", st is not None and not st["allowed"], st)
names = _tools()
gated_present = [n for n in names if n in ag.IMAGE_GATE_TOOLS]
check("搜图/发图/打包工具不再下发给模型", gated_present == [], gated_present)
check("定稿 8 个工具都在门控集合里",
      {"gallery_preview", "eh_search", "jm_search", "web_search",
       "send_image", "send_image_file", "zip_files", "send_file"}
      <= set(ag.IMAGE_GATE_TOOLS), ag.IMAGE_GATE_TOOLS)

d = json.loads(ag.execute_tool("gallery_preview", {"query": "x"}))
check("硬校验：gallery_preview 返回 ok=false",
      d.get("ok") is False and "当前消息不是图片请求" in (d.get("error") or ""), d)
check("硬校验：错误文案带默认前缀（带 /、顿号分隔）",
      d.get("error") == "当前消息不是图片请求（需以 /来张图、/搜发、/搜车牌号 开头）", d)
for name in ("eh_search", "jm_search", "web_search", "send_image",
             "send_image_file", "zip_files", "send_file",
             "safe_preview", "random_local_image"):
    d = json.loads(ag.execute_tool(name, {}))
    check("硬校验：%s 被拒绝" % name, d.get("ok") is False, d)

# 线程池路径：_exec_one 要把本 turn 用户消息带进工具线程
tc = {"id": "call_1", "function": {"name": "send_image",
                                    "arguments": "{\"url\": \"http://x/y.jpg\"}"}}
res = ag._exec_one(tc, False, False, False, None, None, None, False, "晚上好")
d = json.loads(res)
check("_exec_one 线程内硬校验生效", d.get("ok") is False, res)

# 非图片工具不受影响（门控只过滤 IMAGE_GATE_TOOLS）
check("非图片工具不在门控集合",
      not ({"run_shell", "read_file", "write_file", "list_dir", "find_files",
            "screenshot", "install_apk", "send_sms", "set_volume", "open_url",
            "input_text", "tap", "open_app", "ocr_screen", "a11y_dump",
            "ui_dump", "remember", "ban_member", "channels_list"}
           & set(ag.IMAGE_GATE_TOOLS)))
check("非图片工具仍下发给模型",
      {"run_shell", "screenshot", "send_sms", "set_volume", "open_app",
       "remember"} <= set(names), names)
check("非图片工具分发不被拦截",
      ag.execute_tool("__not_a_tool__", {}) == "(unknown tool: __not_a_tool__)")
# 表情包走通道/插件层（不在 agent TOOLS_SPEC 里），门控只按名单过滤，不会误伤
check("门控集合里没有表情/贴纸类工具",
      not any(("emoji" in n or "sticker" in n or "face" in n or "mface" in n)
              for n in ag.IMAGE_GATE_TOOLS))

# ===========================================================================
# 4. 放行：工具列表与放行前一致
# ===========================================================================
print("\n[4] 门控放行（「/搜发猫猫」）")
_cleanup()
base_names = _tools()          # 未设门控（None）时的全量工具
ag.set_turn_image_gate("/搜发猫猫")
allow_names = _tools()
check("放行后工具列表 = 未门控全量",
      allow_names == base_names, (len(allow_names), len(base_names)))
check("放行后搜图工具都在",
      {"gallery_preview", "eh_search", "jm_search", "web_search",
       "send_image", "send_image_file", "zip_files", "send_file"}
      <= set(allow_names))
check("放行后硬校验不拦截（非门控工具直通）",
      ag.execute_tool("__not_a_tool__", {}) == "(unknown tool: __not_a_tool__)")
st = ag.set_turn_image_gate("／来张图 猫")
check("全角斜杠归一后放行", st["allowed"] and st["matched"] == "/来张图", st)
st = ag.set_turn_image_gate("@本鱼 /搜车牌号 粤B12345")
check("@昵称 + 命令前缀放行", st["allowed"] and st["matched"] == "/搜车牌号", st)
st = ag.set_turn_image_gate("来张图 猫")
check("不带 / 的「来张图」拒绝（exp.4 核心）",
      not st["allowed"] and st["matched"] == "", st)

# 访客权限裁剪仍然生效，且与门控叠加
_cleanup()
ag.set_restricted(True, False)
guest_names = _tools()
check("访客（无门控）只看到 GUEST_TOOLS 子集",
      "run_shell" not in guest_names and "send_image" in guest_names, guest_names)
ag.set_turn_image_gate("晚上好")
guest_chat = _tools()
check("访客普通聊天：搜图工具也被门控掉",
      not (set(guest_chat) & ag.IMAGE_GATE_TOOLS), guest_chat)
ag.set_turn_image_gate("/搜发图")
guest_img = _tools()
check("访客图片请求：搜图工具放行",
      "send_image" in guest_img and "gallery_preview" not in guest_img, guest_img)
_cleanup()

# no_tools 轻量接口优先级最高
ag._TLS.no_tools = True
try:
    check("no_tools=True 时不看门控，工具列表为空",
          ag._tools_for_session() == [])
finally:
    ag._TLS.no_tools = False

# ===========================================================================
# 5. 日志格式
# ===========================================================================
print("\n[5] 日志")
st, log = _gate_log("/搜发猫猫")
check("allow 日志：IMGTOOL gate allow prefix=/搜发",
      log == "IMGTOOL gate allow prefix=/搜发", log)
st, log = _gate_log("晚上好，" + "今天天气不错，出去走走吧，晚上一起吃个饭好吗朋友们" * 2)
check("deny 日志：IMGTOOL gate deny prefix=... text=...",
      log.startswith("IMGTOOL gate deny prefix=/来张图|/搜发|/搜车牌号 text="), log)
check("deny 日志文字截断 30 字",
      len(log.split("text=", 1)[1]) == 30, log)

_cleanup()

# ===========================================================================
print("\n" + "=" * 50)
print("结果：%d 通过 / %d 失败" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
