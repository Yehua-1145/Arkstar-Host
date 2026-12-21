#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语音回复（CosyVoice2 TTS → QQ 语音）单测（实验版 2.2.277-exp.4 之后的实验特性）。

用法：
    D:\\py\\python.exe -X utf8 tools\\test_voice.py

不依赖 PC 端 TTS 服务、不连 NapCat/QQ：用本地 mock HTTP TTS + mock OneBot _call。
覆盖：
  1. _tts_server_url()：config.json 优先、环境变量兜底、去尾部 "/"、未配置返回 ""
  2. send_voice 工具：位于 send_file 之后；不在 GUEST_TOOLS / IMAGE_GATE_TOOLS；
     未配置 TTS 时不下发；访客/受限模式不下发（仅主人可用）
3. t_send_voice：空文本 / 超 200 字拒绝；调 POST /tts 带 text；校验 RIFF/WAVE；
     保存 AIBOT_HOME/voice_tmp/voice_<ts>.wav；调 voice 回调；异常转字符串不抛穿
  4. qq_bot._voice_sender：私聊 send_private_msg / 群聊 send_group_msg；
     message=[{"type":"record","data":{"file":...}}]；file:// → 纯路径 → base64:// 回退；
     落盘 /sdcard/Download/arkstar_voice_<ts>.wav（测试重定向目录）；失败 raise；
     7 天清理；注册到 agent.set_voice_sender
  5. 端到端（本进程内）：t_send_voice → mock TTS → mock OneBot，校验最终 record 段
"""

import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIBOT = os.path.join(ROOT, "aibot")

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


def make_wav(seconds=0.2):
    """24kHz / mono / 16bit PCM 最小合法 WAV。"""
    n = int(24000 * seconds) * 2
    data = b"\x00\x01" * (n // 2)
    hdr = (b"RIFF" + (36 + len(data)).to_bytes(4, "little") + b"WAVE"
           + b"fmt " + (16).to_bytes(4, "little") + (1).to_bytes(2, "little")
           + (1).to_bytes(2, "little") + (24000).to_bytes(4, "little")
           + (48000).to_bytes(4, "little") + (2).to_bytes(2, "little")
           + (16).to_bytes(2, "little")
           + b"data" + len(data).to_bytes(4, "little"))
    return hdr + data


WAV = make_wav()


class _TTSHandler(BaseHTTPRequestHandler):
    requests = []
    bad = False

    def do_POST(self):
        if self.path != "/tts":
            self.send_error(404)
            return
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = None
        if body is None:
            self.send_response(400)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return
        _TTSHandler.requests.append(body)
        text = body.get("text", "")
        if not text or len(text) > 200:
            data = b'{"error":"text"}'
            code = 400
        elif _TTSHandler.bad:
            data = b"this is not a wav file"
            code = 200
        else:
            data = WAV
            code = 200
        self.send_response(code)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


# ---- 隔离环境：临时 home，避免碰源码目录的 config / voice_tmp ----
TMP = tempfile.mkdtemp(prefix="arkstar_voice_test_")
HOME = os.path.join(TMP, "home")
os.makedirs(os.path.join(HOME, "aibot"), exist_ok=True)
DL = os.path.join(TMP, "Download")
os.makedirs(DL, exist_ok=True)
srv = ThreadingHTTPServer(("127.0.0.1", 0), _TTSHandler)
PORT = srv.server_address[1]
TTS_URL = "http://127.0.0.1:%d" % PORT
threading.Thread(target=srv.serve_forever, daemon=True).start()
with open(os.path.join(HOME, "aibot", "config.json"), "w", encoding="utf-8") as f:
    json.dump({"owner_uid": 12345, "tts_server_url": TTS_URL + "/"}, f)
os.environ["BOTAGENT_HOME_ROOT"] = HOME
os.environ.pop("ARKSTAR_TTS_URL", None)
os.environ.pop("PHONEAGENT_FILE_RELAY", None)
sys.path.insert(0, AIBOT)

import agent as ag  # noqa: E402
import qq_bot as qb  # noqa: E402

check("qq_bot 导入时已把 _voice_sender 注册到 agent", ag._SEND_VOICE_CB is qb._voice_sender)


def _names():
    return [t["function"]["name"] for t in ag._tools_for_session()]


def _reset_gate():
    ag.set_turn_image_gate(None)
    ag.set_restricted(False, False)


def _mock_turn(msg_type="private", uid=12345, gid=987654):
    return {"ws": object(), "msg_type": msg_type,
            "user_id": uid, "group_id": gid}


try:
    # =====================================================================
    print("\n[1] _tts_server_url 配置读取")
    check("config 优先、去尾部 /", ag._tts_server_url() == TTS_URL, ag._tts_server_url())
    orig_load = ag._load_config
    try:
        ag._load_config = lambda: {}
        os.environ["ARKSTAR_TTS_URL"] = TTS_URL + "/"
        check("环境变量兜底 + 去尾部 /", ag._tts_server_url() == TTS_URL, ag._tts_server_url())
        os.environ.pop("ARKSTAR_TTS_URL", None)
        check("都未配置返回空串", ag._tts_server_url() == "")
    finally:
        ag._load_config = orig_load
        os.environ.pop("ARKSTAR_TTS_URL", None)

    # =====================================================================
    print("\n[2] send_voice 工具注册与门控")
    names = [t["function"]["name"] for t in ag.TOOLS_SPEC]
    check("send_voice 在 TOOLS_SPEC 且紧跟 send_file",
          "send_voice" in names and names.index("send_voice") == names.index("send_file") + 1,
          names[names.index("send_file"):names.index("send_file") + 2])
    spec = [t for t in ag.TOOLS_SPEC if t["function"]["name"] == "send_voice"][0]["function"]
    check("参数 text 必填", spec["parameters"]["required"] == ["text"], spec["parameters"])
    desc = spec["description"]
    check("描述说明日富美/Hifumi 声音 + QQ 语音 + 仅明确要求时用",
          "日富美" in desc and "星野" not in desc and "QQ 语音" in desc and "明确" in desc, desc[:80])
    check("send_voice 不在 GUEST_TOOLS（仅主人）", "send_voice" not in ag.GUEST_TOOLS)
    check("send_voice 不在 IMAGE_GATE_TOOLS", "send_voice" not in ag.IMAGE_GATE_TOOLS)

    _reset_gate()
    check("已配置：主人正常聊天下发 send_voice", "send_voice" in _names())
    ag.set_turn_image_gate("来张图")  # 非搜图请求门控
    check("搜图门控不放行时 send_voice 仍可用（不属于搜图工具）", "send_voice" in _names())
    _reset_gate()
    ag.set_restricted(True, False)
    check("访客/受限模式不下发 send_voice", "send_voice" not in _names())
    _reset_gate()

    try:
        ag._load_config = lambda: {}
        check("未配置 tts_server_url 时不下发 send_voice", "send_voice" not in _names())
    finally:
        ag._load_config = orig_load

    # =====================================================================
    print("\n[3] t_send_voice 参数校验与真实合成（mock TTS）")
    got = []
    ag.set_voice_sender(lambda p: got.append(p))
    r = ag.t_send_voice("   ")
    check("空文本拒绝", "文本为空" in r, r)
    r = ag.t_send_voice("啊" * 201)
    check("超过 200 字拒绝", "太长" in r, r)
    check("200 字以内放行（不触发长度错误）", "太长" not in ag.t_send_voice("啊" * 200))
    got.clear()
    _TTSHandler.requests.clear()
    r = ag.t_send_voice("老师，今天也要一起加油哦。")
    check("t_send_voice 返回 voice sent", r.startswith("voice sent:"), r)
    check("POST /tts 收到正确 text",
          _TTSHandler.requests and _TTSHandler.requests[-1].get("text") == "老师，今天也要一起加油哦。",
          _TTSHandler.requests[-1:])
    check("回调收到 1 个文件", len(got) == 1, got)
    vp = got[0] if got else ""
    check("保存到 AIBOT_HOME/voice_tmp/voice_<ts>.wav",
          vp.startswith(os.path.join(ag.AIBOT_HOME, "voice_tmp")) and
          os.path.basename(vp).startswith("voice_") and vp.endswith(".wav"), vp)
    check("文件内容为合法 WAV", os.path.isfile(vp) and open(vp, "rb").read() == WAV)
    check("回调抛异常转字符串不抛穿", isinstance(
        (ag.set_voice_sender(lambda p: (_ for _ in ()).throw(RuntimeError("sender boom")))
         or ag.t_send_voice("测试")), str))
    check("回调异常信息进入返回串", "sender boom" in ag.t_send_voice("测试"))

    # 非 WAV 响应
    save_cb = ag._SEND_VOICE_CB
    ag.set_voice_sender(lambda p: None)
    _TTSHandler.bad = True
    r = ag.t_send_voice("坏 wav")
    _TTSHandler.bad = False
    check("非 RIFF/WAVE 响应被拒绝", "不是有效 WAV" in r, r)

    # 不可达地址
    try:
        ag._load_config = lambda: {"tts_server_url": "http://127.0.0.1:1"}
        r = ag.t_send_voice("连不上")
        check("TTS 不可达返回错误串不抛穿", "send_voice error" in r, r[:80])
    finally:
        ag._load_config = orig_load
    ag._SEND_VOICE_CB = save_cb

    # =====================================================================
    print("\n[4] qq_bot._voice_sender：record 段 / 回退 / 清理 / 注册")
    qb._VOICE_DL_DIR = DL
    calls = []
    fail_n = {"n": 0}

    def fake_call(ws, action, timeout=45):
        calls.append(action)
        if fail_n["n"] > 0:
            fail_n["n"] -= 1
            return False, "mock rejected"
        return True, {"message_id": 1}

    qb._call = fake_call
    qb._turn = lambda: _mock_turn("private")

    # 使用真实 t_send_voice 生成的文件做输入
    src_wav = vp

    calls.clear()
    r = qb._voice_sender(src_wav)
    check("私聊返回 ok", r == "ok", r)
    act = calls[0] if calls else {}
    check("私聊 action=send_private_msg", act.get("action") == "send_private_msg")
    check("私聊目标 user_id", act.get("params", {}).get("user_id") == 12345)
    msg = act.get("params", {}).get("message")
    seg = msg[0] if isinstance(msg, list) and msg else {}
    check("message=[{type:record,data:{file}}]",
          isinstance(msg, list) and len(msg) == 1 and seg.get("type") == "record"
          and set((seg.get("data") or {}).keys()) == {"file"}, msg)
    f0 = (seg.get("data") or {}).get("file", "")
    check("首选 file://<DL>/arkstar_voice_<ts>.wav",
          f0 == "file://" + os.path.join(DL, os.path.basename(f0[len("file://"):])) and
          os.path.basename(f0).startswith("arkstar_voice_") and f0.endswith(".wav"), f0)
    staged = f0[len("file://"):]
    check("wav 已落到下载目录且内容一致", os.path.isfile(staged) and open(staged, "rb").read() == WAV)
    calls.clear()
    fail_n["n"] = 1
    qb._turn = lambda: _mock_turn("group")
    r = qb._voice_sender(src_wav)
    check("群聊 file:// 失败后回退纯路径成功", r == "ok" and len(calls) == 2, (r, len(calls)))
    check("群聊 action=send_group_msg + group_id",
          all(c.get("action") == "send_group_msg" and c["params"].get("group_id") == 987654 for c in calls))
    f1 = calls[1]["params"]["message"][0]["data"]["file"] if len(calls) > 1 else ""
    check("回退 2 为纯容器路径（无 file://）",
          not f1.startswith("file://") and os.path.basename(f1).startswith("arkstar_voice_"), f1)

    calls.clear()
    fail_n["n"] = 99
    try:
        qb._voice_sender(src_wav)
        check("全部失败 raise", False)
    except RuntimeError as e:
        check("全部失败 raise RuntimeError", "voice send failed" in str(e), str(e)[:80])
    kinds = []
    for c in calls:
        f = c["params"]["message"][0]["data"]["file"]
        kinds.append("file" if f.startswith("file://") else "base64" if f.startswith("base64://") else "path")
    check("回退顺序 file → path → base64", kinds == ["file", "path", "base64"], kinds)
    if len(calls) == 3:
        b64 = calls[2]["params"]["message"][0]["data"]["file"][len("base64://"):]
        check("base64 回退内容与 wav 一致", base64.b64decode(b64) == WAV)

    # 清理 >7 天文件，保留新文件与无关文件
    old = os.path.join(DL, "arkstar_voice_old.wav")
    new = os.path.join(DL, "arkstar_voice_new.wav")
    keep = os.path.join(DL, "keep_me.wav")
    for p in (old, new, keep):
        open(p, "wb").write(b"x")
    os.utime(old, (time.time() - 8 * 86400, time.time() - 8 * 86400))
    os.utime(keep, (time.time() - 8 * 86400, time.time() - 8 * 86400))
    vt = os.path.join(ag.AIBOT_HOME, "voice_tmp")
    old_vt = os.path.join(vt, "voice_old.wav")
    open(old_vt, "wb").write(b"x")
    os.utime(old_vt, (time.time() - 8 * 86400, time.time() - 8 * 86400))
    qb._voice_cleanup()
    check("清理 >7 天 arkstar_voice_*", not os.path.exists(old))
    check("保留 7 天内 arkstar_voice_*", os.path.exists(new))
    check("清理 >7 天 voice_tmp/voice_*", not os.path.exists(old_vt))
    check("不误删其它 wav", os.path.exists(keep))

    qb._turn = lambda: {"ws": None, "msg_type": "private", "user_id": 1}
    try:
        qb._voice_sender(src_wav)
        check("无 ws 时 raise", False)
    except RuntimeError as e:
        check("无 ws 时 raise RuntimeError", "no ws" in str(e), str(e))
    try:
        qb._voice_sender(os.path.join(TMP, "nope.wav"))
        check("文件不存在时 raise", False)
    except RuntimeError as e:
        check("文件不存在时 raise RuntimeError", "not found" in str(e), str(e))

    # =====================================================================
    print("\n[5] 端到端：t_send_voice → mock TTS → _voice_sender → mock OneBot")
    calls.clear()
    fail_n["n"] = 0
    qb._turn = lambda: _mock_turn("private", uid=12345)
    ag.set_voice_sender(qb._voice_sender)
    r = ag.t_send_voice("端到端测试一下。")
    check("端到端返回 voice sent", r.startswith("voice sent:"), r)
    check("端到端恰好发 1 条 OneBot action", len(calls) == 1, len(calls))
    if calls:
        a = calls[0]
        end_f = a["params"]["message"][0]["data"]["file"]
        check("端到端 action/record 结构正确",
              a["action"] == "send_private_msg" and a["params"]["user_id"] == 12345
              and a["params"]["message"][0]["type"] == "record"
              and end_f.startswith("file://") and "arkstar_voice_" in end_f,
              "%s %s" % (a["action"], end_f[:80]))

    # =====================================================================
    print("\n[6] 语音模式 voice_mode：QQStream 自动语音 / 回退 / 门控")
    CFG_PATH = os.path.join(HOME, "aibot", "config.json")

    def _set_cfg(**kw):
        try:
            with open(CFG_PATH, encoding="utf-8") as f:
                c = json.load(f)
        except Exception:
            c = {}
        c.update(kw)
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(c, f, ensure_ascii=False)

    class _FakeWS:
        official_shim = False

        def __init__(self):
            self.sent = []

        def send(self, s):
            self.sent.append(s)

    send_texts = []
    flush_imgs = []
    orig_send_text = qb._send_text
    orig_pace = qb._pace
    orig_flush_images = qb._flush_images
    orig_tsv = ag.t_send_voice

    def fake_send_text(ws, mtype, uid, gid, text):
        send_texts.append((mtype, uid, gid, text))
        return True

    def fake_pace():
        pass

    def fake_flush_images(force=False, text=""):
        flush_imgs.append((force, text))
        return 1

    qb._send_text = fake_send_text
    qb._pace = fake_pace
    qb._flush_images = fake_flush_images

    # 配置默认值
    for _p, _nm in ((os.path.join(ROOT, "aibot", "config.default.json"), "config.default.json"),
                    (os.path.join(ROOT, "config.example.json"), "config.example.json")):
        try:
            with open(_p, encoding="utf-8") as f:
                _c = json.load(f)
        except Exception:
            _c = {}
        check("%s 默认 voice_mode=false 且有 tts_server_url" % _nm,
              _c.get("voice_mode") is False and "tts_server_url" in _c, _c.get("voice_mode"))

    def _new_stream(mtype="private", uid=12345, gid=987654, official=False):
        ws = _FakeWS()
        ws.official_shim = official
        ctx = {"ws": ws, "msg_type": mtype, "user_id": uid, "group_id": gid,
               "pending_images": []}
        qb._turn = lambda: ctx
        return qb.QQStream(ws, mtype, uid, gid), ctx, ws

    # 开/关门控
    _set_cfg(voice_mode=True, tts_server_url=TTS_URL)
    check("voice_mode=true + URL：_voice_mode() 生效",
          ag._voice_mode_raw() is True and ag._voice_mode() is True)
    check("语音模式开启：send_voice 工具不下发",
          "send_voice" not in [t["function"]["name"] for t in ag._tools_for_session()])
    check("语音模式开启：send_file 等其他工具不受影响",
          "send_file" in [t["function"]["name"] for t in ag._tools_for_session()])
    _set_cfg(voice_mode=False, tts_server_url=TTS_URL)
    check("voice_mode=false：_voice_mode() 关闭", ag._voice_mode() is False)
    check("语音模式关闭：send_voice 仍按原逻辑下发",
          "send_voice" in [t["function"]["name"] for t in ag._tools_for_session()])

    # 1) 私聊：最终回复自动语音，不发文字
    _set_cfg(voice_mode=True, tts_server_url=TTS_URL)
    calls.clear()
    send_texts.clear()
    _TTSHandler.requests.clear()
    fail_n["n"] = 0
    stream, ctx, ws = _new_stream("private")
    stream.feed("你好呀，今天也要一起加油哦。")
    check("语音模式：feed 阶段先攒着不发文字", send_texts == [] and stream.chunks == 0, send_texts)
    stream.finish("")
    check("语音模式：私聊最终回复发 1 条语音",
          len(calls) == 1 and calls[0]["action"] == "send_private_msg"
          and calls[0]["params"]["message"][0]["type"] == "record", calls[:1])
    check("语音模式：不发送文字正文", send_texts == [], send_texts)
    check("语音模式：TTS 收到清洗后的文本",
          _TTSHandler.requests and _TTSHandler.requests[-1].get("text") == "你好呀，今天也要一起加油哦。",
          _TTSHandler.requests[-1:])
    check("语音模式：发完语音后 chunks>0（心跳不再发“处理中”）", stream.chunks >= 1, stream.chunks)

    # 2) 群聊
    calls.clear()
    send_texts.clear()
    stream, ctx, ws = _new_stream("group")
    stream.feed("群里也语音一下。")
    stream.finish("")
    check("语音模式：群聊最终回复走 send_group_msg",
          len(calls) == 1 and calls[0]["action"] == "send_group_msg"
          and calls[0]["params"].get("group_id") == 987654
          and calls[0]["params"]["message"][0]["type"] == "record", calls[:1])
    check("语音模式：群聊不发文字正文", send_texts == [], send_texts)

    # 3) 关闭时行为不变：流式文字 + 不发语音
    _set_cfg(voice_mode=False, tts_server_url=TTS_URL)
    calls.clear()
    send_texts.clear()
    stream, ctx, ws = _new_stream("private")
    stream.feed("普通文字回复。")
    stream.finish("")
    check("关闭语音模式：feed 正常发文字",
          any("普通文字回复" in t[3] for t in send_texts), send_texts)
    check("关闭语音模式：不发语音 action", calls == [], calls)

    # 4) 长回复按句合并（少发几条语音）；超长单句硬切 ≤200
    _set_cfg(voice_mode=True, tts_server_url=TTS_URL)
    calls.clear()
    send_texts.clear()
    _TTSHandler.requests.clear()
    long_text = "第一句话先打个招呼。第二句话继续聊今天的安排。第三句话提醒你早点休息。第四句话说明天见！"
    stream, ctx, ws = _new_stream("private")
    stream.feed(long_text)
    stream.finish("")
    reqs = [r.get("text") for r in _TTSHandler.requests]
    check("长回复按句合并：4 句（52 字）→ 1 条语音", len(calls) == 1 and len(reqs) == 1,
          (len(calls), len(reqs)))
    check("合并后文本覆盖全部 4 句", reqs and reqs[0] == long_text, reqs)
    check("长回复每段 ≤200 字", all(len(t) <= 200 for t in reqs), [len(t) for t in reqs])
    check("长回复不发文字正文", send_texts == [], send_texts)

    calls.clear()
    send_texts.clear()
    _TTSHandler.requests.clear()
    long_one = "这是一段特别长的没有句号的句子" * 16 + "。"
    stream, ctx, ws = _new_stream("private")
    stream.feed(long_one)
    stream.finish("")
    reqs = [r.get("text") for r in _TTSHandler.requests]
    check("超长单句硬切：至少 2 段且每段 ≤200 字",
          len(calls) >= 2 and all(len(t) <= 200 for t in reqs), [len(t) for t in reqs])
    check("超长单句不丢内容（各段拼接覆盖清洗后的全文）",
          "".join(reqs).replace("，", "") == long_one.replace("，", ""), [len(t) for t in reqs])
    check("超长单句不发文字正文", send_texts == [], send_texts)

    # 4b) 省略号不再被切成“嗯…”“…”两条；多行/列表合并为一条
    calls.clear()
    send_texts.clear()
    _TTSHandler.requests.clear()
    ell_text = "嗯……我想了想，还是觉得你应该先休息一下。"
    stream, ctx, ws = _new_stream("private")
    stream.feed(ell_text)
    stream.finish("")
    reqs = [r.get("text") for r in _TTSHandler.requests]
    check("省略号不拆段：嗯……整句 → 1 条语音",
          len(calls) == 1 and len(reqs) == 1 and "……" in reqs[0], (len(calls), reqs))
    check("省略号整句内容完整", reqs and reqs[0] == ell_text, reqs)

    calls.clear()
    send_texts.clear()
    _TTSHandler.requests.clear()
    list_text = "我帮你整理了一下：\n- 记得带伞\n- 晚上早点休息"
    stream, ctx, ws = _new_stream("private")
    stream.feed(list_text)
    stream.finish("")
    reqs = [r.get("text") for r in _TTSHandler.requests]
    check("多行/列表合并为 1 条语音（不丢行）",
          len(calls) == 1 and reqs and "记得带伞" in reqs[0] and "晚上早点休息" in reqs[0],
          (len(calls), reqs))

    # 4c) 超过 200 字的长回复才拆多条
    calls.clear()
    send_texts.clear()
    _TTSHandler.requests.clear()
    huge = long_text * 6  # 6×44=264 字，超过单条 200 字上限
    stream, ctx, ws = _new_stream("private")
    stream.feed(huge)
    stream.finish("")
    reqs = [r.get("text") for r in _TTSHandler.requests]
    check("264 字长回复拆成 2 条语音且每段 ≤200 字",
          len(calls) == 2 and len(reqs) == 2 and all(len(t) <= 200 for t in reqs),
          (len(calls), [len(t) for t in reqs]))
    check("264 字长回复内容不丢",
          "".join(reqs) == huge, [len(t) for t in reqs])

    # 5) 部分失败：已发语音不重复，剩余原文按文字补发
    fail_plan = [True, False, False, False]

    def fake_call2(ws, action, timeout=45):
        calls.append(action)
        return (fail_plan.pop(0) if fail_plan else True), {"message_id": 1}

    qb._call = fake_call2
    calls.clear()
    send_texts.clear()
    stream, ctx, ws = _new_stream("private")
    fail_text = "第一句会成功。" + "这是一段很长的第二句用来验证失败后补发剩余原文。" * 12
    stream.feed(fail_text)
    stream.finish("")
    check("部分失败：第一句语音已发",
          len(calls) >= 1 and calls[0]["action"] == "send_private_msg", calls[:1])
    check("部分失败：剩余原文按文字补发",
          len(send_texts) == 1 and "这是一段很长的第二句" in send_texts[0][3]
          and "第一句会成功" not in send_texts[0][3], send_texts)
    check("部分失败：已发语音的第一句不重复补发",
          not any("第一句会成功" in t[3] for t in send_texts), send_texts)
    check("部分失败：第二句依次尝试 file/path/base64 三个候选",
          len(calls) == 4, len(calls))

    # 6) 首段全部失败 → 整段原文回落文字
    fail_plan[:] = [False, False, False, False]
    calls.clear()
    send_texts.clear()
    stream, ctx, ws = _new_stream("private")
    stream.feed("这句发不出去。")
    stream.finish("")
    check("首段失败：原文回落文字且无语音",
          len(calls) == 3 and len(send_texts) == 1 and "这句发不出去" in send_texts[0][3],
          (len(calls), send_texts))
    qb._call = fake_call

    # 7) voice_mode=true 但 URL 为空 → 回落文字
    _set_cfg(voice_mode=True, tts_server_url="")
    check("voice_mode=true 但 URL 空：不生效",
          ag._voice_mode_raw() is True and ag._voice_mode() is False)
    calls.clear()
    send_texts.clear()
    stream, ctx, ws = _new_stream("private")
    check("voice_mode=true 但 URL 空：stream 判定为文字模式", stream.voice_mode is False)
    stream.feed("地址没配，只能文字。")
    stream.finish("")
    check("URL 空：回复回落文字", any("地址没配" in t[3] for t in send_texts), send_texts)
    check("URL 空：不发语音", calls == [], calls)

    # 8) pending_images → 维持文字+图片，不自动语音
    _set_cfg(voice_mode=True, tts_server_url=TTS_URL)
    calls.clear()
    send_texts.clear()
    flush_imgs.clear()
    stream, ctx, ws = _new_stream("private")
    ctx["pending_images"] = ["/tmp/a.jpg"]
    stream.feed("配图说明。")
    stream.finish("")
    check("含 pending_images：走图片+文字，不自动语音",
          calls == [] and len(flush_imgs) == 1 and "配图说明" in (flush_imgs[0][1] or ""),
          (calls, flush_imgs))

    # 9) 代码块 / 表格 / 内部错误 → 回退文字
    for _label, _bad in (
            ("代码块", "看这个：\n```python\nprint(1)\n```"),
            ("表格", "| 名称 | 数量 |\n| --- | --- |\n| 苹果 | 2 |"),
            ("内部错误", "(本鱼卡了一下：接口超时)")):
        calls.clear()
        send_texts.clear()
        _TTSHandler.requests.clear()
        stream, ctx, ws = _new_stream("private")
        stream.feed(_bad)
        stream.finish("")
        check("语音模式回退文字：%s" % _label,
              calls == [] and len(send_texts) == 1 and _TTSHandler.requests == [],
              (calls, send_texts[:1], len(_TTSHandler.requests)))

    # 10) 官方通道 → 回退文字
    calls.clear()
    send_texts.clear()
    stream, ctx, ws = _new_stream("private", official=True)
    stream.feed("官方通道也走文字。")
    stream.finish("")
    check("官方通道：回退文字、不发语音",
          calls == [] and any("官方通道也走文字" in t[3] for t in send_texts), send_texts)

    # 11) _notify（心跳/中间提示）始终文字
    _set_cfg(voice_mode=True, tts_server_url=TTS_URL)
    ws = _FakeWS()
    voice_n = {"n": 0}

    def _counting_tsv(t):
        voice_n["n"] += 1
        return "voice sent: mock"

    ag.t_send_voice = _counting_tsv
    try:
        qb._notify(ws, "private", 12345, None, "⏳ 收到，正在处理…")
    finally:
        ag.t_send_voice = orig_tsv
    sent = [json.loads(x) for x in ws.sent]
    check("_notify 心跳提示保持文字、不触发语音",
          voice_n["n"] == 0 and len(sent) == 1
          and sent[0]["action"] == "send_private_msg"
          and sent[0]["params"]["message"] == "⏳ 收到，正在处理…", (voice_n, sent))

    # =====================================================================
    print("\n[7] 配置热加载：白名单/名单/开关无需重启 qq_bot")
    orig_log = qb.log
    orig_quiet = qb._in_quiet_hours
    orig_watch_group = qb.WATCH_GROUP
    logs = []
    qb.log = lambda m: logs.append(m)
    qb._in_quiet_hours = lambda: False
    qb.WATCH_GROUP = 0
    OWNER = 3372387921
    BASE_CFG = {
        "owner_uid": OWNER,
        "allowed_private_uids": [OWNER],
        "allowed_groups": [],
        "safe_groups": [],
        "adult_uids": [],
        "r18_allowed_uids": [],
        "r18_allowed_groups": [],
        "r18_prefetch": True,
        "tts_server_url": TTS_URL,
        "voice_mode": False,
    }
    _ut = {"n": time.time_ns()}

    def _write_full_cfg(**kw):
        c = dict(BASE_CFG)
        c.update(kw)
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(c, f, ensure_ascii=False)
        _ut["n"] += 1000000
        os.utime(CFG_PATH, ns=(_ut["n"], _ut["n"]))

    class _FakeWS2:
        official_shim = False

        def __init__(self):
            self.sent = []

        def send(self, s):
            self.sent.append(s)

    def _drain():
        try:
            while True:
                qb._Q.get_nowait()
        except Exception:
            pass

    def _gmsg(gid, uid=555, mid=1):
        return {"post_type": "message", "message_type": "group", "sub_type": "normal",
                "group_id": gid, "user_id": uid, "self_id": 999, "message_id": mid,
                "time": int(time.time()), "raw_message": "[CQ:at,qq=999] 你好",
                "message": [{"type": "at", "data": {"qq": "999"}},
                            {"type": "text", "data": {"text": " 你好"}}],
                "sender": {"user_id": uid, "nickname": "tester", "card": ""}}

    def _pmsg(uid, mid=1):
        return {"post_type": "message", "message_type": "private", "sub_type": "friend",
                "user_id": uid, "self_id": 999, "message_id": mid,
                "time": int(time.time()), "raw_message": "你好",
                "message": [{"type": "text", "data": {"text": "你好"}}],
                "sender": {"user_id": uid, "nickname": "tester"}}

    try:
        ws2 = _FakeWS2()
        _write_full_cfg(allowed_groups=[111])
        qb._maybe_reload_bot_cfg(force=True)
        check("热加载：基线配置生效",
              qb.ALLOWED_GROUPS == {111} and qb.ALLOWED_PRIVATE_UIDS == {OWNER}
              and qb.OWNER_UID == OWNER, (qb.ALLOWED_GROUPS, qb.ALLOWED_PRIVATE_UIDS))

        # 1) 群白名单：改配置后下一条消息判定即生效（无需重启）
        _drain()
        qb._on_message_inner(ws2, json.dumps(_gmsg(222), ensure_ascii=False))
        check("热加载：未加白的群 222 消息被丢弃", qb._Q.qsize() == 0, qb._Q.qsize())
        logs.clear()
        _write_full_cfg(allowed_groups=[222])
        qb._on_message_inner(ws2, json.dumps(_gmsg(222, mid=2), ensure_ascii=False))
        check("热加载：控制台加群后下一条消息即入队",
              qb._Q.qsize() == 1 and 222 in qb.ALLOWED_GROUPS, (qb._Q.qsize(), qb.ALLOWED_GROUPS))
        check("热加载：日志出现 config reloaded", any("config reloaded" in m for m in logs), logs[-2:])
        check("热加载：日志含 groups/owner 新值",
              any("config reloaded" in m and "222" in m for m in logs), logs[-1:])

        # 2) 保留运行期临时加白名单（ALLOWED_GROUPS.add）
        qb.ALLOWED_GROUPS.add(999)
        _drain()
        _write_full_cfg(allowed_groups=[333])
        qb._on_message_inner(ws2, json.dumps(_gmsg(333, mid=3), ensure_ascii=False))
        check("热加载：配置更新后群 333 入队",
              qb._Q.qsize() == 1 and 333 in qb.ALLOWED_GROUPS, (qb._Q.qsize(), qb.ALLOWED_GROUPS))
        check("热加载：运行期临时加入的群 999 保留",
              999 in qb.ALLOWED_GROUPS and 333 in qb.ALLOWED_GROUPS, qb.ALLOWED_GROUPS)
        _drain()
        qb._on_message_inner(ws2, json.dumps(_gmsg(999, mid=4), ensure_ascii=False))
        check("热加载：运行期加白的群 999 消息仍放行", qb._Q.qsize() == 1, qb._Q.qsize())

        # 3) 私聊白名单热更新
        _drain()
        _write_full_cfg(allowed_groups=[333], allowed_private_uids=[OWNER])
        qb._on_message_inner(ws2, json.dumps(_pmsg(555), ensure_ascii=False))
        check("热加载：未授权私聊 555 被丢弃", qb._Q.qsize() == 0, qb._Q.qsize())
        _write_full_cfg(allowed_groups=[333], allowed_private_uids=[OWNER, 555])
        qb._on_message_inner(ws2, json.dumps(_pmsg(555, mid=2), ensure_ascii=False))
        check("热加载：控制台加私聊白名单后下一条消息即入队",
              qb._Q.qsize() == 1 and 555 in qb.ALLOWED_PRIVATE_UIDS,
              (qb._Q.qsize(), qb.ALLOWED_PRIVATE_UIDS))

        # 4) owner_uid 热更新 + 私聊白名单为空时回落主人
        _write_full_cfg(owner_uid=3372387999, allowed_private_uids=[], allowed_groups=[333])
        qb._maybe_reload_bot_cfg()
        check("热加载：owner_uid 更新且 ALLOWED_UID 同步",
              qb.OWNER_UID == 3372387999 and qb.ALLOWED_UID == 3372387999,
              (qb.OWNER_UID, qb.ALLOWED_UID))
        check("热加载：allowed_private_uids 为空时回落新主人",
              qb.ALLOWED_PRIVATE_UIDS == {3372387999}, qb.ALLOWED_PRIVATE_UIDS)

        # 5) safe_groups / adult 名单 / r18 名单 / r18_prefetch / watch_uids / bot_uin
        _write_full_cfg(owner_uid=OWNER, allowed_groups=[333], allowed_private_uids=[OWNER],
                        safe_groups=[444], adult_uids=[777], r18_allowed_uids=[888],
                        r18_allowed_groups=[9999], r18_prefetch=True, watch_uids=[123],
                        bot_uin=3997864440)
        qb._maybe_reload_bot_cfg()
        check("热加载：safe_groups/adult_uids/r18 名单生效",
              qb.SAFE_GROUPS == {444} and qb.ADULT_UIDS == {777}
              and qb.ADULT_GROUPS == {9999} and 888 in qb._adult_uids(),
              (qb.SAFE_GROUPS, qb.ADULT_UIDS, qb.ADULT_GROUPS, qb._adult_uids()))
        check("热加载：r18_prefetch/watch_uids/bot_uin 生效",
              qb._r18_master_on() is True and qb.WATCH_UIDS == {123} and qb.BOT_UIN == 3997864440,
              (qb._r18_master_on(), qb.WATCH_UIDS, qb.BOT_UIN))
        check("热加载：_adult_uids/_adult_groups 使用新 r18 名单",
              888 in qb._adult_uids() and 9999 in qb._adult_groups(),
              (qb._adult_uids(), qb._adult_groups()))
        # 关闭深度抓图 + 换 r18 名单 → 热生效（且 _r18_whitelist 缓存失效）
        _write_full_cfg(owner_uid=OWNER, allowed_groups=[333], allowed_private_uids=[OWNER],
                        safe_groups=[444], adult_uids=[777], r18_allowed_uids=[889],
                        r18_allowed_groups=[9998], r18_prefetch=False)
        qb._maybe_reload_bot_cfg()
        check("热加载：关闭 r18_prefetch 后成人名单立即清空",
              qb._r18_master_on() is False and qb._adult_uids() == set() and qb._adult_groups() == set(),
              (qb._r18_master_on(), qb._adult_uids()))
        _write_full_cfg(owner_uid=OWNER, allowed_groups=[333], allowed_private_uids=[OWNER],
                        safe_groups=[444], adult_uids=[777], r18_allowed_uids=[889],
                        r18_allowed_groups=[9998], r18_prefetch=True)
        qb._maybe_reload_bot_cfg()
        check("热加载：重开 r18_prefetch 后新名单生效、旧名单失效",
              889 in qb._adult_uids() and 888 not in qb._adult_uids()
              and 9998 in qb._adult_groups() and 9999 not in qb._adult_groups(),
              (qb._adult_uids(), qb._adult_groups()))

        # 6) 非法/损坏 JSON：保留旧配置、不崩溃、写日志
        old_groups = set(qb.ALLOWED_GROUPS)
        old_owner = qb.OWNER_UID
        old_priv = set(qb.ALLOWED_PRIVATE_UIDS)
        logs.clear()
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            f.write("{bad json!!!")
        _ut["n"] += 1000000
        os.utime(CFG_PATH, ns=(_ut["n"], _ut["n"]))
        _drain()
        qb._on_message_inner(ws2, json.dumps(_gmsg(333, mid=5), ensure_ascii=False))
        check("坏 JSON：保留旧配置不崩溃",
              qb.ALLOWED_GROUPS == old_groups and qb.OWNER_UID == old_owner
              and qb.ALLOWED_PRIVATE_UIDS == old_priv,
              (qb.ALLOWED_GROUPS, qb.OWNER_UID))
        check("坏 JSON：写 config reload skipped 日志",
              any("config reload skipped" in m for m in logs), logs[-2:])
        check("坏 JSON：白名单判定仍按旧配置工作（群 333 入队）", qb._Q.qsize() == 1, qb._Q.qsize())
        # 非对象 JSON 同样保留旧配置
        logs.clear()
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            f.write("[1,2,3]")
        _ut["n"] += 1000000
        os.utime(CFG_PATH, ns=(_ut["n"], _ut["n"]))
        qb._maybe_reload_bot_cfg()
        check("非对象 JSON：保留旧配置并写日志",
              qb.ALLOWED_GROUPS == old_groups
              and any("not a JSON object" in m for m in logs), logs[-2:])
        # 修复 JSON 后恢复热加载
        _write_full_cfg(allowed_groups=[333], allowed_private_uids=[OWNER])
        qb._maybe_reload_bot_cfg(force=True)
        check("坏 JSON 修复后热加载恢复",
              333 in qb.ALLOWED_GROUPS and qb.OWNER_UID == OWNER, qb.ALLOWED_GROUPS)

        # 7) 配置未变化时不重复加载
        logs.clear()
        r = qb._maybe_reload_bot_cfg()
        check("配置未变：不重复重载", r is False and not any("config reloaded" in m for m in logs), logs)
    finally:
        qb.log = orig_log
        qb._in_quiet_hours = orig_quiet
        qb.WATCH_GROUP = orig_watch_group
        _drain()
finally:
    try:
        qb._send_text = orig_send_text
        qb._pace = orig_pace
        qb._flush_images = orig_flush_images
        qb._call = fake_call
        ag.t_send_voice = orig_tsv
    except Exception:
        pass
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(TMP, ignore_errors=True)

print("\n==== PASS=%d FAIL=%d ====" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
