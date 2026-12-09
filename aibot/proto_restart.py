"""协议端（QQ/NapCat）彻底重启助手。

审计背景：
  · 旧重启流程只 pkill QQ，残留 dbus-run-session / dbus-daemon（父进程退出后变成
    ppid=1 的孤儿），下一次启动时 6099 迟迟不释放，出现「重启后仍连不上」；
  · 旧流程调用 /data/local/tmp/restart_nap.sh 等脚本，脚本丢失时 os.system 静默成功，
    看起来执行了其实什么都没做。

本模块只做两件事：
  1) 按「本 App uid + 协议端特征」精确杀掉 dbus-run-session / dbus-daemon / qq / exe /
     run-napcat-run.sh / Xvfb，不碰 astrbot/koishi/nonebot2/yunzai 的 proot 实例；
  2) 等 6099 真正释放，再等 App 前台服务（BotService/ProtocolHeal）自动把协议端拉起来，
     每一步失败都有明确日志，不再静默空跑。
"""

import os
import signal
import socket
import time

PORT = 6099

# 只匹配协议端进程，绝不能匹配框架 proot（/opt/astrbot 等）或 webui/qq_bot 自身
PROTO_PATTERNS = (
    "dbus-run-session",
    "dbus-daemon",
    "run-napcat-run.sh",
    "/opt/QQ",
    "qq --no-sandbox",
    "qq --type=",
    "exe --type=",
    "Xvfb :99",
    "Xvfb -screen",
)

SELF_MARKERS = ("webui.py", "qq_bot.py", "agent.py", "console.py", "prefetch.py")

_DEFAULT_LOG = None


def _log(log, msg):
    try:
        if log:
            log(msg)
        elif _DEFAULT_LOG:
            _DEFAULT_LOG(msg)
    except Exception:
        pass


def set_default_logger(fn):
    global _DEFAULT_LOG
    _DEFAULT_LOG = fn


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except Exception:
        return ""


def _proc_uid(pid):
    s = _read("/proc/%d/status" % pid)
    for line in s.splitlines():
        if line.startswith("Uid:"):
            try:
                return int(line.split()[1])
            except Exception:
                return -1
    return -1


def _proc_cmdline(pid):
    return _read("/proc/%d/cmdline" % pid).replace("\x00", " ").strip()


def _iter_procs():
    try:
        names = os.listdir("/proc")
    except Exception:
        return
    my_uid = os.getuid()
    me = os.getpid()
    for n in names:
        if not n.isdigit():
            continue
        pid = int(n)
        if pid == me:
            continue
        if _proc_uid(pid) != my_uid:
            continue
        yield pid, _proc_cmdline(pid)


def _is_proto(cmd):
    low = cmd.lower()
    if any(m in cmd for m in SELF_MARKERS):
        return False
    return any(p.lower() in low for p in PROTO_PATTERNS)


def port_open(port=PORT):
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.4)
        s.connect(("127.0.0.1", port))
        return True
    except Exception:
        return False
    finally:
        try:
            if s:
                s.close()
        except Exception:
            pass


def wait_port(port, want_open, timeout, log=None, label=""):
    """等端口变成 want_open，返回 (ok, waited_seconds, last_state)。"""
    t0 = time.time()
    while True:
        cur = port_open(port)
        waited = int(time.time() - t0)
        if cur == want_open:
            return True, waited, cur
        if waited >= timeout:
            return False, waited, cur
        time.sleep(1)


def kill_protocol(log=None):
    """杀掉本 App uid 下的协议端进程（先 TERM 再 KILL）。返回统计 dict。"""
    stat = {"matched": 0, "killed": 0, "pids": []}
    victims = []
    for pid, cmd in _iter_procs():
        if _is_proto(cmd):
            stat["matched"] += 1
            victims.append((pid, cmd))
    if not victims:
        _log(log, "[proto_restart] 没有匹配到协议端残留进程")
        return stat
    for pid, cmd in victims:
        try:
            os.kill(pid, signal.SIGTERM)
            _log(log, "[proto_restart] TERM pid=%d %s" % (pid, cmd[:90]))
        except Exception:
            pass
    # 给 QQ 一点时间把登录态写盘（硬杀容易导致下次要扫码）
    time.sleep(3)
    for pid, cmd in victims:
        try:
            if os.path.exists("/proc/%d" % pid):
                os.kill(pid, signal.SIGKILL)
                _log(log, "[proto_restart] KILL pid=%d %s" % (pid, cmd[:90]))
        except Exception:
            pass
        stat["pids"].append(pid)
    stat["killed"] = len(stat["pids"])
    return stat


def restart_protocol(log=None, release_timeout=25, boot_timeout=180):
    """彻底重启协议端。

    流程：杀干净 → 等 6099 释放（超时即失败并写明原因）→ 等 App 自愈把 6099 拉起。
    返回 (ok: bool, detail: str)。
    """
    _log(log, "[proto_restart] 开始彻底重启协议端")
    st = kill_protocol(log)
    ok, waited, _ = wait_port(PORT, False, release_timeout, log)
    if not ok:
        detail = "6099 在 %ds 内没有释放（仍被占用），重启中止；killed=%d" % (
            release_timeout, st["killed"])
        _log(log, "[proto_restart] ERROR " + detail)
        return False, detail
    _log(log, "[proto_restart] 6099 已释放（%ds），等 App 前台服务拉起协议端…" % waited)
    ok, waited, cur = wait_port(PORT, True, boot_timeout, log)
    if ok:
        detail = "重启成功：6099 已监听（%ds）" % waited
        _log(log, "[proto_restart] " + detail)
        return True, detail
    detail = "6099 在 %ds 内没起来（当前 %s）；请查看 logcat tag=botagent" % (
        boot_timeout, "listening" if cur else "closed")
    _log(log, "[proto_restart] ERROR " + detail)
    return False, detail


def ensure_napcat_scripts(log=None):
    """兼容入口：调用点先确认脚本存在再执行；返回 device_scripts.install() 结果。"""
    try:
        import device_scripts
        res = device_scripts.install(log=log)
        miss = device_scripts.missing()
        if miss:
            _log(log, "[proto_restart] WARN 仍缺脚本: " + ",".join(miss))
        return res
    except Exception as e:
        _log(log, "[proto_restart] ensure_napcat_scripts 异常: %s" % e)
        return {"ok": False, "installed": [], "errors": [str(e)]}
