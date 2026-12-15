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
  3. t_send_voice：空文本 / 超 120 字拒绝；调 POST /tts 带 text；校验 RIFF/WAVE；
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
    check("描述说明星野/Hifumi 声音 + QQ 语音 + 仅明确要求时用",
          "星野" in desc and "QQ 语音" in desc and "明确" in desc, desc[:80])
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
    r = ag.t_send_voice("啊" * 121)
    check("超过 120 字拒绝", "太长" in r, r)
    check("120 字以内放行（不触发长度错误）", "太长" not in ag.t_send_voice("啊" * 120))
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
finally:
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(TMP, ignore_errors=True)

print("\n==== PASS=%d FAIL=%d ====" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
