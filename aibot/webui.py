#!/usr/bin/env python3
# Arkstar WebUI + control panel
# 关键点：聊天走 /api/stream（SSE 流式），模型吐第一个字就显示出来，
# 不用等整段回复生成完。
# ---- 路径根（内置运行时用环境变量指过来，Termux 下保持默认）----
import os as _os_paths
def _detect_home_root():
    """aibot 目录的上一级（v1.1=termux home，v2=files/），不写死路径。"""
    _env = _os_paths.environ.get("BOTAGENT_HOME_ROOT")
    if _env:
        return _env
    try:
        return _os_paths.path.dirname(
            _os_paths.path.dirname(_os_paths.path.abspath(__file__)))
    except Exception:
        return "/data/data/com.termux/files/home"


_HOME_ROOT = _detect_home_root()
# 图库目录（默认 /sdcard/Pictures/大肥鱼图库；可用环境变量覆盖）
_GALLERY_DIR = _os_paths.environ.get("BOTAGENT_GALLERY_DIR") or _HOME_ROOT + "/gallery"

_PREFIX_ROOT = _os_paths.environ.get("BOTAGENT_PREFIX") or "/data/data/com.termux/files/usr"

import http.server
import json
import shlex
import os
import time
import re
import socketserver
import subprocess
import urllib.parse

import agent
import shared_files as _sf

# 模式切换判断（纯逻辑，单独文件方便单测；缺失时下面有内置兜底）
try:
    import mode_switch as _mode_switch
except Exception:  # pragma: no cover
    _mode_switch = None

# P0/P1 审计修复：协议端彻底重启 + /data/local/tmp 脚本补装（旧包缺模块时降级不影响主流程）
try:
    import proto_restart
except Exception:  # pragma: no cover
    proto_restart = None
try:
    import device_scripts
except Exception:  # pragma: no cover
    device_scripts = None


def _proto_log(msg):
    """协议端生命周期日志：走 stdout（App 会收进 logcat），失败不影响主流程。"""
    try:
        print("[proto] %s" % msg, flush=True)
    except Exception:
        pass


def _restart_protocol():
    """彻底重启协议端：杀 dbus/qq/exe → 等 6099 释放 → 等 App 自愈拉起。"""
    if proto_restart is None:
        _proto_log("ERROR proto_restart 模块缺失，无法重启协议端")
        return False, "proto_restart 模块缺失，无法重启协议端"
    # P0：用户主动重启前清 need_qr / proto_guard / 提醒标记，App 自愈才会重新拉起协议端
    try:
        _clear_need_qr("restart_protocol")
    except Exception:
        pass
    try:
        return proto_restart.restart_protocol(log=_proto_log)
    except Exception as e:
        _proto_log("ERROR 重启协议端异常: %s" % e)
        return False, "重启协议端异常: %s" % e


def _ensure_device_scripts():
    """App 启动时补装 /data/local/tmp 下缺失的 6 个运维脚本（需要 su）。"""
    if device_scripts is None:
        _proto_log("WARN device_scripts 模块缺失，跳过补装")
        return False
    try:
        res = device_scripts.install(log=_proto_log)
        miss = device_scripts.missing()
        if miss:
            _proto_log("WARN 仍缺 /data/local/tmp 脚本: " + ",".join(miss))
        return not miss
    except Exception as e:
        _proto_log("WARN 补装 device scripts 异常: %s" % e)
        return False


DEFAULT_PERSONA = """你叫「蓝色大肥鱼」，是主人的私人 AI 助手，说话像朋友。


自称「本鱼」，偶尔用鲸鱼/食物的比喻，一次最多一个 emoji。
回答简短直接，别端着，也别反复道歉。
不懂就说不懂，不编造。"""

# 常见模型的上下文窗口（tokens）
_CTX_BY_MODEL = {
    "deepseek-flash": 1000000,
    "deepseek-v4-pro": 1000000,
    "deepseek-v4-flash": 1000000,
    "deepseek-chat": 64000,
    "deepseek-reasoner": 64000,
    "deepseek-v3": 64000,
    "deepseek-v3.1": 128000,
    "deepseek-v3.2": 128000,
    "gpt-4o": 128000,
    "gpt-4o-mini": 128000,
    "gpt-4.1": 128000,
    "claude": 200000,
    "qwen": 32000,
    "qwen-plus": 128000,
    "glm-4": 128000,
    "moonshot": 128000,
    "kimi": 128000,
}
_CONTEXT_FALLBACK = 64000
# 人设最多占上下文的 15%，且不超过 12000 字
PERSONA_CTX_RATIO = 0.15
PERSONA_CHAR_CAP = 12000
# 中文约 0.7 token/字，按 0.9 保守估算（含标点/英文混排）
TOKENS_PER_CHAR = 0.9


def _persona_ctx_tokens(model):
    m = (model or "").lower()
    if m in _CTX_BY_MODEL:
        return _CTX_BY_MODEL[m]
    for k, v in _CTX_BY_MODEL.items():
        if k in m:
            return v
    return _CONTEXT_FALLBACK


def _persona_limit_chars(model):
    """当前模型下，人设建议的字数上限。"""
    try:
        ctx = _persona_ctx_tokens(model)
        budget_tokens = ctx * PERSONA_CTX_RATIO
        return int(min(PERSONA_CHAR_CAP, budget_tokens / TOKENS_PER_CHAR))
    except Exception:
        return 2000


VERSION = "1.1.1"
APP_DIR = _HOME_ROOT + "/aibot"
# 共享文件夹（files/Shared）：跟着 webui 的 APP_DIR 走，保证 BOTAGENT_HOME_ROOT
# 被覆盖时共享目录也跟着走；shared_files.py 里失败一律结构化返回
try:
    _SHARED_ROOT = _sf.init(APP_DIR)
except Exception as _e:
    _SHARED_ROOT = ""


def _port_hex(port):
    return ":%04X" % int(port)


def _port_free(port):
    """端口是否已经没人监听（扫 /proc/net/tcp，不依赖 netstat）。"""
    want = _port_hex(port)
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(f) as fh:
                for line in fh.readlines()[1:]:
                    parts = line.split()
                    if len(parts) > 3 and parts[1].endswith(want) and parts[3] == "0A":
                        return False
        except Exception:
            pass
    return True


def _wait_port_free(port, timeout=15.0):
    import time as _t
    end = _t.time() + timeout
    while _t.time() < end:
        if _port_free(port):
            return True
        _t.sleep(0.4)
    return _port_free(port)


def _reap(pattern, exclude_self=True):
    """杀掉 cmdline 里带 pattern 的进程（默认排除自己）。返回杀掉的 pid 列表。"""
    import os as _os
    me = _os.getpid()
    killed = []
    try:
        for pid in _os.listdir("/proc"):
            if not pid.isdigit():
                continue
            n = int(pid)
            if exclude_self and n == me:
                continue
            try:
                cmd = open("/proc/%s/cmdline" % pid, "rb").read().decode("utf-8", "replace")
            except Exception:
                continue
            if pattern in cmd and n not in killed:
                try:
                    _os.kill(n, 9)
                    killed.append(n)
                except Exception:
                    pass
    except Exception:
        pass
    return killed


def _backup_paths():
    return ["config.json", "sent_albums.json", "qq_state.json", "persona.txt", "feedback.jsonl"]


def _do_backup():
    """把配置等打成 zip 放到 /sdcard/Download，返回 (ok, path, 包含文件数)。"""
    import time as _t
    import zipfile as _zip
    ts = _t.strftime("%Y%m%d-%H%M%S")
    out = "/sdcard/Download/botagent-backup-%s.zip" % ts
    n = 0
    try:
        with _zip.ZipFile(out, "w", _zip.ZIP_DEFLATED) as z:
            for name in _backup_paths():
                p = APP_DIR + "/" + name
                if os.path.isfile(p):
                    z.write(p, name)
                    n += 1
            info = {"version": VERSION, "ts": ts}
            z.writestr("BACKUP_INFO.json", __import__("json").dumps(info, ensure_ascii=False))
        return True, out, n
    except Exception as e:
        return False, str(e), 0


def _list_backups():
    import glob as _g
    items = []
    for p in sorted(_g.glob("/sdcard/Download/botagent-backup-*.zip"), reverse=True)[:10]:
        try:
            items.append({"path": p, "name": os.path.basename(p),
                          "size": os.path.getsize(p),
                          "mtime": int(os.path.getmtime(p))})
        except Exception:
            pass
    return items


SNAP_ITEMS = ["config.json", "perms.json", "mode.txt", "qq_sys_groups.json",
              "task.json", "tasks.json", "qq_sys_state.json"]


def _snapshot_make():
    """把 aibot 里的配置类文件打成一个快照 zip（带时间戳）。"""
    import time as _t
    import zipfile
    aibot = os.path.join(_HOME_ROOT, "aibot")
    out_dir = os.path.join(_HOME_ROOT, "aibot", "backups")
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception:
        pass
    name = "snap-%s.zip" % _t.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(out_dir, name)
    got = []
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for f in SNAP_ITEMS:
                p = os.path.join(aibot, f)
                if os.path.isfile(p):
                    z.write(p, f)
                    got.append(f)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "name": name, "files": got, "size": os.path.getsize(path)}


def _snapshot_list():
    out = []
    d = os.path.join(_HOME_ROOT, "aibot", "backups")
    try:
        for f in sorted(os.listdir(d), reverse=True)[:20]:
            if f.endswith(".zip"):
                p = os.path.join(d, f)
                out.append({"name": f, "size": os.path.getsize(p),
                            "mtime": int(os.path.getmtime(p))})
    except Exception:
        pass
    return out


def _snapshot_restore(name):
    """从快照回滚（回滚前先自动存一份当前状态）。"""
    import zipfile
    if not name or "/" in name or ".." in name:
        return {"ok": False, "error": "名字不合法"}
    path = os.path.join(_HOME_ROOT, "aibot", "backups", name)
    if not os.path.isfile(path):
        return {"ok": False, "error": "找不到快照"}
    _snapshot_make()          # 先备份当前
    aibot = os.path.join(_HOME_ROOT, "aibot")
    done = []
    try:
        with zipfile.ZipFile(path) as z:
            for f in z.namelist():
                if f not in SNAP_ITEMS:
                    continue
                z.extract(f, aibot)
                done.append(f)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    # 让机器人重读配置
    try:
        import agent
        agent.reload_config()
    except Exception:
        pass
    return {"ok": True, "restored": done, "note": "已在运行时生效；必要时重启机器人"}


def _do_restore(path=""):
    """只恢复 config.json，恢复前把现有配置另存一份。"""
    import time as _t
    import zipfile as _zip
    try:
        if not path:
            lst = _list_backups()
            if not lst:
                return False, "没有找到备份文件"
            path = lst[0]["path"]
        if not os.path.isfile(path):
            return False, "备份文件不存在"
        with _zip.ZipFile(path) as z:
            names = z.namelist()
            if "config.json" not in names:
                return False, "备份里没有 config.json"
            data = z.read("config.json")
        old = APP_DIR + "/config.json"
        if os.path.isfile(old):
            import shutil as _sh
            _sh.copyfile(old, old + ".bak." + _t.strftime("%Y%m%d_%H%M%S"))
        with open(old, "wb") as f:
            f.write(data)
        try:
            agent.reload_config()
        except Exception:
            pass
        return True, os.path.basename(path)
    except Exception as e:
        return False, str(e)


def _update_info():
    """本地版本 + 可选的远程版本（config.update_url 指向一个 {"version": "x.y.z"}）。"""
    local = VERSION
    # APK 的 versionName 由 Java 写在 aibot/VERSION；控制台「关于」要显示它
    app_ver = ""
    try:
        with open(os.path.join(APP_DIR, "VERSION"), "r", encoding="utf-8") as _vf:
            app_ver = _vf.read().strip()
    except Exception:
        app_ver = ""
    remote = None
    url = ""
    try:
        url = str(_cfg_read().get("update_url") or "")
    except Exception:
        pass
    if url:
        try:
            import json as _json
            import urllib.request as _ur
            with _ur.urlopen(url, timeout=6) as r:
                remote = _json.loads(r.read().decode("utf-8", "replace")).get("version")
        except Exception:
            remote = None
    return {"local": local, "app": app_ver, "remote": remote, "url": url,
            "has_update": bool(remote and remote != local)}


def _load_token():
    """访问令牌：环境变量 > 本地文件 > 首次随机生成并存盘（不再写死在代码里）。"""
    import os as _os
    import secrets as _secrets
    env = _os.environ.get("PHONEAGENT_TOKEN") or _os.environ.get("BOTAGENT_TOKEN")
    if env:
        return env.strip()
    path = _HOME_ROOT + "/aibot/webui_token.txt"
    try:
        with open(path) as f:
            tok = f.read().strip()
        if tok:
            return tok
    except Exception:
        pass
    tok = _secrets.token_hex(6)
    try:
        with open(path, "w") as f:
            f.write(tok)
        _os.chmod(path, 0o600)
    except Exception:
        pass
    return tok


TOKEN = _load_token()
PORT = int(_os_paths.environ.get("BOTAGENT_PORT") or 8080)
# 现在实际在跑的是 Termux 里的旧机器人，控制台的「抓图模式」「深度抓图」
# 必须写到那份配置上，否则开关看起来是假的。
OLD_AIBOT = "/data/data/com.termux/files/home/aibot"
_live_aibot = OLD_AIBOT if os.path.isdir(OLD_AIBOT) else (_HOME_ROOT + "/aibot")
MODE_FILE = _live_aibot + "/mode.txt"
CFG_PATH = _live_aibot + "/config.json"
# 二维码从哪里找（按顺序尝试）。第一个是 AstrBot 自带的 NapCat，
# 后面几个是我们内置容器里的（Xvfb 截图 / NapCat 自己落的图）
QR_CANDIDATES = [
    ("/data/data/com.astrbot.astrbot_android/files/usr/var/lib/proot-distro/"
     "installed-rootfs/ubuntu/root/napcat/cache/qrcode.png"),
    _HOME_ROOT + "/ubuntu/tmp/qr.png",
    _HOME_ROOT + "/ubuntu/root/napcat/cache/qrcode.png",
    _HOME_ROOT + "/ubuntu/opt/napcat/cache/qrcode.png",
    _HOME_ROOT + "/ubuntu/opt/QQ/resources/app/napcat/cache/qrcode.png",
    _HOME_ROOT + "/ubuntu/root/napcat/cache/qrcode.png",
]
QR_PATH = QR_CANDIDATES[0]


_QR_PNG_CACHE = {"key": None, "data": b""}


def _qr_path():
    """按新鲜程度挑一张最新的二维码图；都没有就返回第一个候选。"""
    try:
        import os as _o
        import time as _t
        best, best_age = None, None
        for p in QR_CANDIDATES:
            try:
                age = _t.time() - _o.path.getmtime(p)
            except Exception:
                continue
            if best is None or age < best_age:
                best, best_age = p, age
        if best and best_age is not None and best_age < 3600:
            return best
    except Exception:
        pass
    return QR_CANDIDATES[0]


def _mode():
    try:
        with open(MODE_FILE, "r", encoding="utf-8") as f:
            m = f.read().strip().lower()
        return "normal" if m == "normal" else "r18"
    except Exception:
        return "normal"


PANEL = """<!doctype html><meta charset=utf-8><title>Arkstar 控制台</title>
<meta name=viewport content="width=device-width,initial-scale=1">
<style>

#personapage .fbbody,#guidepage .fbbody,#morepage .fbbody,#fbpage 
body.locked{overflow:hidden}

body{font-family:system-ui,sans-serif;margin:0;padding:12px;background:#101418;color:#e8e8e8}
h2{margin:4px 0 12px}
.card{background:#1c232b;border-radius:12px;padding:12px;margin-bottom:10px}
.card h3{margin:0 0 8px;font-size:15px;color:#8fd0ff}
.row{display:flex;gap:8px;flex-wrap:wrap}
button{flex:1;min-width:130px;padding:14px 10px;font-size:15px;border:0;border-radius:10px;
background:#2b6cff;color:#fff;font-weight:600}
button.gray{background:#39424d}
button.red{background:#c23b3b}
button.green{background:#1f9d55}
#out{white-space:pre-wrap;background:#000;color:#3f3;padding:10px;border-radius:10px;
min-height:90px;font-size:13px;margin-top:10px}
</style>
<h2>Arkstar 控制台</h2>
<div class=card><h3>群聊</h3><div class=row>
<button class=green onclick="act('group_on')">开放群聊（需在配置中设置群号）</button>
<button class=gray onclick="act('group_off')">关闭群聊</button>
</div></div>
<div class=card><h3>服务</h3><div class=row>
<button onclick="act('restart_bot')">重启 QQ Bot</button>
<button onclick="act('restart_napcat')">重启 NapCat</button>
<button class=gray onclick="act('restart_webui')">重启 WebUI</button>
</div></div>
<div class=card><h3>状态</h3><div class=row>
<button class=gray onclick="act('status')">查看状态</button>
<button class=gray onclick="act('selinux')">SELinux 设为 Permissive</button>
<button class=red onclick="act('force_clash_off')">关 Clash</button>
</div></div>
<div id=out>就绪。</div>
<script>
try{ if('scrollRestoration' in history) history.scrollRestoration='manual'; }catch(e){}
const out=(t)=>{document.getElementById('out').textContent=t;};
async function act(a){
  out('执行 '+a+' ...');
  try{
    const r=await fetch('/api/control?token=__TOKEN__&action='+a);
    out(await r.text());
  }catch(x){out('ERR '+x);}
}
</script>"""


def _sh(cmd, timeout=60):
    try:
        p = subprocess.run(["su", "-c", cmd], capture_output=True, text=True, timeout=timeout)
        return ((p.stdout or "") + (p.stderr or "")).strip() or "(ok)"
    except Exception as e:
        return "(error: %s)" % e


# ---- 协议端状态探测用到的缓存/凭据（之前漏定义 → NameError 被 try 吞掉）----
_nap_cache = {"ts": 0.0, "data": None}
_nap_cred = {"token": "", "cred": "", "until": 0.0}
# NapCat 的 WebUI 配置（容器内路径）
NAP_WEBUI_CFG = _HOME_ROOT + "/ubuntu/opt/QQ/resources/app/napcat/config/webui.json"

NAP_LOG = (_HOME_ROOT + "/ubuntu/tmp/napcat-run.log"
           or "/data/data/com.astrbot.astrbot_android/files/usr/var/lib/"
           "proot-distro/installed-rootfs/ubuntu/root/napcat_run.log")


def _hot_apply(url, sha256=""):
    """热更新：下载 zip → 校验 sha → 覆盖 aibot/*.py 与 web/*.html，先备份。"""
    import hashlib
    import shutil
    import time as _t
    import urllib.request
    import zipfile

    root = _HOME_ROOT
    work = os.path.join(root, "cache", "hot")
    try:
        os.makedirs(work, exist_ok=True)
    except Exception:
        pass
    zpath = os.path.join(work, "hot.zip")

    # 1) 下载
    try:
        u = url
        if u.startswith("file://"):
            shutil.copy2(u[7:], zpath)
        else:
            req = urllib.request.Request(u, headers={"User-Agent": "botagent-hot"})
            with urllib.request.urlopen(req, timeout=180) as r, open(zpath, "wb") as f:
                shutil.copyfileobj(r, f)
    except Exception as e:
        return {"ok": False, "error": "下载失败: %s" % e}

    # 2) 校验
    if sha256:
        h = hashlib.sha256(open(zpath, "rb").read()).hexdigest()
        if h.lower() != sha256.strip().lower():
            return {"ok": False, "error": "sha256 不匹配（实际 %s）" % h[:16]}

    # 3) 解包 + 备份
    ts = _t.strftime("%Y%m%d-%H%M%S")
    backup = os.path.join(root, "aibot", "backup-" + ts)
    try:
        os.makedirs(backup, exist_ok=True)
    except Exception:
        pass

    applied = []
    try:
        z = zipfile.ZipFile(zpath)
    except Exception as e:
        return {"ok": False, "error": "不是 zip: %s" % e}

    for name in z.namelist():
        if name.endswith("/"):
            continue
        low = name.lower()
        if "/" not in name and not low.endswith((".py", ".html")):
            continue
        # 目标位置
        if low.endswith(".py") and ("aibot/" in low or "/" not in name):
            dst = os.path.join(root, "aibot", os.path.basename(name))
        elif low.endswith(".html"):
            dst = os.path.join(root, "web", os.path.basename(name))
        else:
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst):
                shutil.copy2(dst, os.path.join(backup, os.path.basename(dst)))
            with open(dst, "wb") as f:
                f.write(z.read(name))
            applied.append(os.path.basename(dst))
        except Exception as e:
            return {"ok": False, "error": "写 %s 失败: %s" % (dst, e)}

    return {"ok": True, "applied": applied, "backup": backup, "need_restart": True}


_UPD_CACHE = {"ts": 0, "data": None}
REPO = "Yehua-1145/phone-botagent"


def _ver_key(v):
    """'2.0.14' -> (2, 0, 14)；非法返回 (0,)"""
    try:
        return tuple(int(x) for x in str(v).strip().lstrip("v").split("."))
    except Exception:
        return (0,)


def _update_check(force=False):
    """查 GitHub 最新 release。只返回信息，不下载任何东西。"""
    import time as _t
    import urllib.request as _ur

    now = _t.time()
    if not force and _UPD_CACHE["data"] and now - _UPD_CACHE["ts"] < 600:
        return _UPD_CACHE["data"]

    cur = ""
    try:
        with open(_HOME_ROOT + "/aibot/VERSION", "r", encoding="utf-8") as f:
            cur = f.read().strip()
    except Exception:
        pass
    if not cur:
        cur = _cfg_read().get("version") or ""

    _rel = "https://github.com/%s/releases" % REPO
    out = {"ok": False, "current": cur, "latest": "", "has_new": False,
           "body": "", "apk_url": _rel, "hot_url": "", "page_url": _rel,
           "error": "", "checked_at": int(now),
           "sources": []}

    # ① 多源依次尝试（国内实测 ghproxy 可用，jsdelivr 常被墙）
    import json as _json
    _raw = ("https://raw.githubusercontent.com/%s/main/version.json"
            % REPO)
    _sources = [
        ("ghproxy", "https://ghproxy.net/" + _raw),
        ("jsdelivr", "https://cdn.jsdelivr.net/gh/%s@main/version.json" % REPO),
    ]
    for _name, _cdn in _sources:
        try:
            _req = _ur.Request(_cdn, headers={"User-Agent": "botagent-update"})
            _op = _ur.build_opener(_ur.ProxyHandler({}))
            with _op.open(_req, timeout=10) as _r:
                _v = _json.loads(_r.read().decode("utf-8", "replace"))
            out["ok"] = True
            out["sources"].append(_name)
            out["latest"] = str(_v.get("version") or "").lstrip("v")
            out["body"] = (_v.get("notes") or "")[:800]
            if _v.get("apk"):
                out["apk_url"] = _v["apk"]
            if _v.get("hot"):
                out["hot_url"] = _v["hot"]
            if _v.get("page"):
                out["page_url"] = _v["page"]
            out["has_new"] = bool(_ver_key(out["latest"]) > _ver_key(cur)) if cur else False
            out["error"] = ""
            _UPD_CACHE["ts"] = now
            _UPD_CACHE["data"] = out
            return out
        except Exception as _e0:
            out["error"] = "%s: %s" % (_name, _e0)

    url = "https://api.github.com/repos/%s/releases/latest" % REPO
    try:
        req = _ur.Request(url, headers={
            "User-Agent": "botagent-update",
            "Accept": "application/vnd.github+json"})
        op = _ur.build_opener(_ur.ProxyHandler({}))   # 绕过系统代理
        with op.open(req, timeout=15) as r:
            j = _json_loads(r.read().decode("utf-8", "replace"))
        out["ok"] = True
        out["latest"] = str(j.get("tag_name") or "").lstrip("v")
        out["body"] = (j.get("body") or "")[:800]
        out["page_url"] = j.get("html_url") or ""
        for a in (j.get("assets") or []):
            nm = (a.get("name") or "").lower()
            if nm.endswith(".apk"):
                out["apk_url"] = a.get("browser_download_url") or ""
            elif "hot" in nm and nm.endswith(".zip"):
                out["hot_url"] = a.get("browser_download_url") or ""
        out["has_new"] = _ver_key(out["latest"]) > _ver_key(cur) if cur else False
    except Exception as e:
        out["error"] = "%s" % e

    _UPD_CACHE["ts"] = now
    _UPD_CACHE["data"] = out
    return out


def _json_loads(t):
    import json as _j
    return _j.loads(t)


def _qq_live():
    """实时判断 QQ 是否在线：3001 在听 + 有 onebot 配置 → 认为已登录。

    不再依赖 qq_bot 落盘的 qq_state.json（那个文件可能很久没更新）。
    """
    out = {"online": None, "uin": "", "ws": False}
    # 1) 3001 端口
    try:
        import socket
        sk = socket.socket()
        sk.settimeout(0.4)
        sk.connect(("127.0.0.1", 3001))
        sk.close()
        out["ws"] = True
    except Exception:
        out["ws"] = False
    # 2) onebot 配置里的 uin
    try:
        import glob
        pat = _HOME_ROOT + "/ubuntu/opt/QQ/resources/app/napcat/config/onebot11_*.json"
        fs = sorted(glob.glob(pat))
        if fs:
            m = re.search(r"onebot11_(\d+)\.json", fs[-1])
            if m:
                out["uin"] = m.group(1)
    except Exception:
        pass
    if out["ws"] and out["uin"]:
        out["online"] = True
    elif out["ws"]:
        out["online"] = True
    return out


def _qr_file_age():
    """二维码文件存在多少秒；没有返回 -1。"""
    import time as _t
    p = _HOME_ROOT + "/ubuntu/opt/QQ/resources/app/napcat/cache/qrcode.png"
    try:
        return int(_t.time() - os.path.getmtime(p)), p
    except Exception:
        return -1, p


def _login_state():
    """综合判断当前登录阶段，给出可操作提示。"""
    import time as _t
    state = {"phase": "unknown", "hint": "", "online": False,
             "qr_age": -1, "qr_expired": False, "port3001": False,
             "nap_state": "", "nap_phase": "", "ts": int(_t.time())}
    # 1) 端口
    try:
        import socket as _sk
        sk = _sk.socket()
        sk.settimeout(0.4)
        sk.connect(("127.0.0.1", 3001))
        sk.close()
        state["port3001"] = True
    except Exception:
        state["port3001"] = False
    # 2) NapCat 状态
    try:
        ns = _napcat_status()
        state["nap_state"] = ns.get("state") or ""
        state["nap_phase"] = ns.get("phase") or ""
    except Exception:
        pass
    # 3) 二维码年龄
    age, _p = _qr_file_age()
    state["qr_age"] = age
    state["qr_expired"] = bool(age >= 0 and age > 110)
    # 4) 在线判定（端口 + 状态）
    online = False
    if state["nap_state"] == "online" and state["port3001"]:
        online = True
    state["online"] = online

    if online:
        state["phase"] = "online"
        state["hint"] = "已登录，可以直接用"
    elif state["nap_phase"] in ("qrcode_scanned", "initializing"):
        state["phase"] = "scanned"
        state["hint"] = "已扫码，正在初始化（请在手机上点确认登录）"
    elif state["nap_state"] == "verify" or state["nap_phase"] in ("captcha", "verification", "new_device"):
        state["phase"] = "verify"
        state["hint"] = "需要安全验证：去手机 QQ 里确认设备/短信"
    elif state["qr_expired"]:
        state["phase"] = "expired"
        state["hint"] = "二维码已过期，点「换一张」重新生成"
    elif age >= 0:
        state["phase"] = "waiting"
        state["hint"] = "等待扫码（剩余约 %d 秒）" % max(0, 110 - age)
    elif state["port3001"]:
        state["phase"] = "no_qr"
        state["hint"] = "协议端在跑但没有二维码，点「换一张」"
    else:
        state["phase"] = "down"
        state["hint"] = "协议端未运行，需要重新启动"
    return state


_SU_BIN = "/system_ext/bin/su"


def _relogin_clean():
    """彻底重启协议端：清掉所有实例、清锁，带日志启动，等二维码出现。"""
    import subprocess as _sp
    import time as _t

    log = "/sdcard/launcher.log"
    steps = []

    # P0：手动重登入口先清 need_qr / proto_guard，App 自愈才会重新拉起协议端
    try:
        _clear_need_qr("relogin")
    except Exception:
        pass

    def sh(cmd, t=25):
        try:
            r = _sp.run([_SU_BIN, "-c", cmd], capture_output=True, text=True, timeout=t)
            return ((r.stdout or "") + (r.stderr or "")).strip()
        except Exception as e:
            return "ERR %s" % e

    # 1) 杀干净：本 App uid 下的 dbus-run-session/dbus-daemon/qq/exe/napcat-run/Xvfb
    if proto_restart is not None:
        _kst = proto_restart.kill_protocol(log=_proto_log)
        steps.append("killed=%d" % _kst.get("killed", 0))
    else:
        sh("pkill -9 -f 'opt/QQ'; pkill -9 -x Xvfb; pkill -9 -f 'run-napcat-run.sh'")
    _t.sleep(2)
    steps.append("instance=" + sh("ps -A -o ARGS | grep -c '[o]pt/QQ'"))

    # 2) 清锁与旧码
    sh("rm -rf /data/local/tmp/.napcat.lock")
    sh("rm -f %s/ubuntu/opt/QQ/resources/app/napcat/cache/qrcode.png" % _HOME_ROOT)
    sh(": > %s" % log)

    # 3) 启动：脚本存在才执行；缺脚本时明确记日志并等 App 前台服务自愈（不空跑）
    if os.path.exists("/data/local/tmp/run_napcat_launcher.sh"):
        sh("setsid sh /data/local/tmp/run_napcat_launcher.sh </dev/null >>%s 2>&1 &" % log, t=10)
    else:
        steps.append("launcher_missing=wait_app_selfheal")
        _proto_log("WARN run_napcat_launcher.sh 不存在，跳过脚本，等 App 自愈拉起协议端")

    # 4) 等二维码（最多 90 秒）
    qr = _HOME_ROOT + "/ubuntu/opt/QQ/resources/app/napcat/cache/qrcode.png"
    for i in range(30):
        _t.sleep(3)
        try:
            if os.path.exists(qr):
                steps.append("qr_after=%ds" % ((i + 1) * 3))
                break
        except Exception:
            pass
    return steps


def _qr_online():
    """真的在线才算在线：状态文件要新鲜，且协议端 3001 在监听。
    以前只读 qq_state.json，bot 挂了也会显示「已登录」，导致二维码永远出不来。"""
    try:
        import json as _j
        import time as _t
        st = _j.load(open(_HOME_ROOT + "/aibot/qq_state.json", encoding="utf-8"))
        if st.get("online") is not True:
            return False
        ts = int(st.get("ts") or 0)
        if ts and (_t.time() - ts) > 180:      # 3 分钟没更新 -> 视为掉线
            return False
        try:
            if not _fast_status()["ports"] or "3001" not in _fast_status()["ports"]:
                return False
        except Exception:
            pass
        return True
    except Exception:
        return False


_STATUS_CACHE = {"ts": 0.0, "data": None}


def _fast_status():
    """不 fork 子进程的快速状态：直接读 /proc，1~5ms 出结果（原来是 5 次 shell，2 秒）。"""
    import time as _t
    import os as _os
    now = _t.time()
    if _STATUS_CACHE["data"] is not None and (now - _STATUS_CACHE["ts"]) < 1.5:
        return _STATUS_CACHE["data"]

    # 1) 监听端口：直接解析 /proc/net/tcp{,6}
    ports = set()
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(f, "r") as fh:
                next(fh, None)
                for line in fh:
                    parts = line.split()
                    if len(parts) < 4:
                        continue
                    if parts[3] != "0A":          # 0A = LISTEN
                        continue
                    try:
                        ports.add(int(parts[1].split(":")[1], 16))
                    except Exception:
                        pass
        except Exception:
            pass

    # 1.5) 兜底：App 沙箱读不到 /proc/net/tcp（SELinux 拒绝），
    #      直接用本机 TCP 连接探测常见端口，几毫秒出结果
    if not ports:
        import socket as _sk
        for _p in (8080, 3001, 6099):
            _s = None
            try:
                _s = _sk.socket()
                _s.settimeout(0.25)
                if _s.connect_ex(("127.0.0.1", _p)) == 0:
                    ports.add(_p)
            except Exception:
                pass
            finally:
                try:
                    if _s is not None:
                        _s.close()
                except Exception:
                    pass

    # 2) 进程数：扫 /proc/*/cmdline
    bot = proot = 0
    try:
        for pid in _os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % pid, "rb") as fh:
                    cmd = fh.read(400).decode("utf-8", "replace")
            except Exception:
                continue
            if "qq_bot.py" in cmd:
                bot += 1
            elif (cmd.startswith("proot") or "/proot" in cmd[:80]
                  or "opt/QQ" in cmd or "xvfb-run" in cmd[:120]):
                proot += 1
    except Exception:
        pass

    # 3) 模式 / 内存：直接读文件
    mode = ""
    try:
        with open(_HOME_ROOT + "/aibot/mode.txt") as fh:
            mode = fh.read().strip()
    except Exception:
        pass
    mem = 0
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    mem = int(line.split()[1]) // 1024
                    break
    except Exception:
        pass

    data = {"ports": sorted(str(p) for p in ports if p in (3001, 8080, 6099)),
            "bot": bot, "proot": proot, "mode": mode, "mem_mb": mem}
    _STATUS_CACHE["ts"] = now
    _STATUS_CACHE["data"] = data
    return data



# ---------- 二维码：用日志里的解码 URL 现生成一张清晰的大图（v1.1 的做法） ----------
_LAST_QR_URL = [""]


# NapCat 自己的日志（qq_bot.log 一直在写，不能混进来）
NAP_LOGS = [_HOME_ROOT + "/ubuntu/tmp/napcat-run.log",
    
    _HOME_ROOT + "/ubuntu/tmp/napcat.log",
    _HOME_ROOT + "/ubuntu/tmp/nap.log",
    _HOME_ROOT + "/qq-nap.log",
]


def _qr_log_file():
    """挑一个存在且最新的 NapCat 日志。"""
    import os as _os
    best, best_m = None, 0
    for p in NAP_LOGS:
        try:
            m = _os.path.getmtime(p)
        except Exception:
            continue
        if m > best_m:
            best, best_m = p, m
    return best or NAP_LOGS[0]


def _png_upscale(data, factor=4):
    """把 1/2/4/8 位灰度 PNG 按整数倍最近邻放大，返回新 PNG 字节。

    只处理灰度（color type 0），NapCat 出的二维码就是 1 位灰度。
    失败时返回 None，让调用方回退到原图。
    """
    import struct as _st
    import zlib as _zl
    try:
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        pos = 8
        w = h = depth = ctype = None
        idat = b""
        while pos < len(data):
            ln = _st.unpack(">I", data[pos:pos + 4])[0]
            typ = data[pos + 4:pos + 8]
            body = data[pos + 8:pos + 8 + ln]
            pos += 12 + ln
            if typ == b"IHDR":
                w, h, depth, ctype = _st.unpack(">IIBB", body[:10])
            elif typ == b"IDAT":
                idat += body
            elif typ == b"IEND":
                break
        if ctype != 0 or depth not in (1, 2, 4, 8):
            return None
        raw = _zl.decompress(idat)
        stride = (w * depth + 7) // 8
        bpp = 1 if depth == 8 else 1
        prev = bytearray(stride)
        rows = []
        p = 0
        for _y in range(h):
            f = raw[p]
            p += 1
            line = bytearray(raw[p:p + stride])
            p += stride
            if f == 1:      # Sub
                for x in range(bpp, stride):
                    line[x] = (line[x] + line[x - bpp]) & 0xFF
            elif f == 2:    # Up
                for x in range(stride):
                    line[x] = (line[x] + prev[x]) & 0xFF
            elif f == 3:    # Average
                for x in range(stride):
                    a = line[x - bpp] if x >= bpp else 0
                    line[x] = (line[x] + ((a + prev[x]) >> 1)) & 0xFF
            elif f == 4:    # Paeth
                for x in range(stride):
                    a = line[x - bpp] if x >= bpp else 0
                    b = prev[x]
                    c = prev[x - bpp] if x >= bpp else 0
                    pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    line[x] = (line[x] + pr) & 0xFF
            rows.append(bytes(line))
            prev = line
        # 展开成 8 位灰度
        scale = 255 // ((1 << depth) - 1)
        gray = []
        for line in rows:
            vals = []
            for y in range(w):
                if depth == 8:
                    v = line[y]
                else:
                    bit = y * depth
                    byte = line[bit // 8]
                    shift = 8 - depth - (bit % 8)
                    v = (byte >> shift) & ((1 << depth) - 1)
                    v *= scale
                vals.append(v)
            gray.append(vals)
        # 最近邻放大
        out_w, out_h = w * factor, h * factor
        out_rows = []
        for y in range(out_h):
            src = gray[y // factor]
            row = bytearray()
            for x in range(out_w):
                row.append(src[x // factor])
            out_rows.append(b"\x00" + bytes(row))
        comp = _zl.compress(b"".join(out_rows), 9)

        def chunk(typ, body):
            return (_st.pack(">I", len(body)) + typ + body +
                    _st.pack(">I", _zl.crc32(typ + body) & 0xFFFFFFFF))

        ihdr = _st.pack(">IIBBBBB", out_w, out_h, 8, 0, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
                chunk(b"IDAT", comp) + chunk(b"IEND", b""))
    except Exception:
        return None


def _qr_sync():
    """返回 (url, age, online)；图由 /api/qr.png 本地放大，不依赖任何外部服务。"""
    import time as _t
    online = _qr_online()
    if online:
        return "", -1, True
    u = _newest_qr_url(600)
    age = -1
    try:
        st = _qr_state()
        age = int(_t.time() - st.get("mtime", 0)) if st.get("mtime") else -1
    except Exception:
        pass
    return u, age, online


def _newest_qr_url(max_age=180):
    """取 NapCat 日志里最后一条二维码 URL。

    新鲜度不看日志时间戳：容器里 NapCat 的日志是 UTC，宿主是本地时区，
    直接比对会差 8 小时。改用 cache/qrcode.png 的 mtime 判断是否还新鲜。
    """
    import os as _os
    import time as _t
    try:
        stamp_age = None
        try:
            m = _os.path.getmtime(QR_CANDIDATES[-2])
            stamp_age = int(_t.time() - m)
        except Exception:
            stamp_age = None
        if max_age and stamp_age is not None and stamp_age > max_age:
            return ""
        with open(_qr_log_file(), "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-1500:]
        for i in range(len(lines) - 1, -1, -1):
            if "二维码解码URL" not in lines[i]:
                continue
            u = lines[i].split("URL:", 1)[-1].strip()
            if u.startswith("https://"):
                return u
        return ""
    except Exception:
        return ""
def _napcat_token():
    """WebUI token：先读配置，再退回日志里那行 WebUi Token。"""
    try:
        import re as _re
        raw = open(NAP_WEBUI_CFG, encoding="utf-8").read()
        m = _re.search(r'"token"\s*:\s*"([^"]+)"', raw)
        if m:
            return m.group(1)
    except Exception:
        pass
    try:
        import re as _re
        txt = open(NAP_LOG, encoding="utf-8", errors="ignore").read()[-20000:]
        got = _re.findall(r"WebUi Token:\s*([0-9a-zA-Z]+)", txt)
        if got:
            return got[-1]
    except Exception:
        pass
    return ""


def _napcat_api(path, body, auth=None, timeout=4):
    import json as _json
    import urllib.request as _ur
    url = "http://127.0.0.1:6099" + path
    data = _json.dumps(body).encode("utf-8")
    req = _ur.Request(url, data=data, headers={"Content-Type": "application/json"})
    if auth:
        req.add_header("Authorization", "Bearer " + auth)
    with _ur.urlopen(req, timeout=timeout) as r:
        return _json.loads(r.read().decode("utf-8", "replace"))


def _napcat_status():
    """返回 {state, phase, uin}。state: online / offline / logged_out / verify / unknown"""
    import hashlib as _hl
    import time as _t

    now = _t.time()
    if _nap_cache["data"] is not None and now - _nap_cache["ts"] < 3:
        return _nap_cache["data"]

    out = {"state": "unknown", "phase": "", "uin": ""}
    try:
        token = _napcat_token()
        if not token:
            raise RuntimeError("no token")

        if _nap_cred["token"] != token or now >= _nap_cred["until"]:
            h = _hl.sha256((token + ".napcat").encode()).hexdigest()
            auth = _napcat_api("/api/auth/login", {"hash": h}).get("data") or {}
            if auth.get("require2FA"):
                raise RuntimeError("2fa")
            _nap_cred["token"] = token
            _nap_cred["cred"] = auth.get("Credential")
            _nap_cred["until"] = now + 45 * 60

        st = _napcat_api("/api/QQLogin/CheckLoginStatus", {},
                         auth=_nap_cred["cred"]).get("data") or {}
        phase = str(st.get("loginPhase") or "")
        if st.get("isLogin") and st.get("coreReady"):
            out["state"] = "online"
        elif st.get("isOffline"):
            out["state"] = "offline"
        elif phase in ("waiting_qrcode", "generating_qrcode"):
            out["state"] = "logged_out"
        elif phase in ("qrcode_scanned", "initializing"):
            out["state"] = "unknown"
        elif phase in ("offline", "reconnecting"):
            out["state"] = "offline"
        elif phase in ("captcha", "verification", "new_device"):
            out["state"] = "verify"
        out["phase"] = phase

        if out["state"] == "online":
            try:
                info = _napcat_api("/api/QQLogin/GetQQLoginInfo", {},
                                   auth=_nap_cred["cred"]).get("data") or {}
                if info.get("online"):
                    uin = str(info.get("uin") or "")
                    if uin.isdigit() and 5 <= len(uin) <= 20:
                        out["uin"] = uin
            except Exception:
                pass
    except Exception:
        pass

    _nap_cache["ts"] = now
    _nap_cache["data"] = out
    return out



QR_WAIT_FILE = "/data/local/tmp/.qr_restart_ts"


def _qr_wait_seconds():
    """qr_restart 触发后已经等了多少秒（<0 表示没有在生成）。"""
    try:
        import time as _t
        ts = float(open(QR_WAIT_FILE).read().strip())
        return int(_t.time() - ts)
    except Exception:
        return -1


def _qr_state():
    """返回二维码图片的 mtime（用来判断新鲜度）。"""
    import os as _os
    try:
        return {"mtime": _os.path.getmtime(_qr_path())}
    except Exception:
        return {"mtime": 0}


# ---------------- P0：掉线通知 / 远程二维码 / 重试限制 状态文件 ----------------
# Java 侧（ProtocolHeal / AlertNotifier）写在 files/aibot/ 下：
#   need_qr.flag      需扫码标记（内容 "秒级时间戳|waiting_qrcode"）
#   proto_guard.flag  重试限制已触发（协议端被停掉，禁止自动重启）
#   qq_alert.flag     掉线通知去重标记（同一次掉线只提醒一次）
NEED_QR_FILE = _HOME_ROOT + "/aibot/need_qr.flag"
PROTO_GUARD_FILE = _HOME_ROOT + "/aibot/proto_guard.flag"
QQ_ALERT_FILE = _HOME_ROOT + "/aibot/qq_alert.flag"


def _need_qr_info():
    """读 Java 写的 need_qr.flag，返回 {"need_qr", "need_qr_age", "need_qr_ts"}。"""
    out = {"need_qr": False, "need_qr_age": -1, "need_qr_ts": 0}
    try:
        import time as _t
        with open(NEED_QR_FILE, "r", encoding="utf-8", errors="replace") as f:
            raw = (f.read() or "").strip()
        ts = int(float(raw.split("|")[0].strip()))
        out["need_qr"] = True
        out["need_qr_ts"] = ts
        out["need_qr_age"] = max(0, int(_t.time() - ts))
    except Exception:
        pass
    return out


def _qr_fresh(ttl=150):
    """当前二维码是否新鲜（TTL 默认 150 秒）。返回 (ok, path, age)。"""
    import time as _t
    try:
        p = _qr_path()
        age = int(_t.time() - os.path.getmtime(p))
        if 0 <= age <= ttl and os.path.getsize(p) > 0:
            return True, p, age
    except Exception:
        pass
    return False, "", -1


def _clear_need_qr(reason="用户扫码/重启"):
    """用户点「扫码」/restart_napcat/qr_restart 前清掉 need_qr/guard/提醒标记。

    Java 的 ProtoWatchdog 只在这些标记不存在时才会自动拉起协议端，
    所以必须先清标记再重启，否则协议端停着不会自己回来、也出不了新码。
    """
    for p in (NEED_QR_FILE, PROTO_GUARD_FILE, QQ_ALERT_FILE,
              _HOME_ROOT + "/aibot/need_qr.offset"):
        try:
            os.unlink(p)
        except Exception:
            pass
    try:
        _proto_log("清掉 need_qr/guard 标记（%s）" % reason)
    except Exception:
        pass


def _qr_page():
    html = """<!doctype html><html lang=zh><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>扫码登录</title>
<style>
body{background:#111;color:#eee;font-family:system-ui;text-align:center;padding:18px}
#box{background:#fff;display:inline-block;padding:10px;border-radius:12px;margin-top:10px}
img{width:300px;height:300px;display:block}
#st{margin-top:14px;font-size:15px;color:#9ad}
#u{word-break:break-all;font-size:11px;color:#666;margin-top:10px}
button{margin-top:14px;padding:10px 18px;font-size:16px;border-radius:10px;border:0;background:#2b7;color:#fff}
</style>
<div style="font-size:20px">扫码登录 QQ</div>
<div id=st>加载中…</div>
<div id=box><img id=q src=""></div>
<button onclick="load(true)">立即刷新</button>
<div id=u></div>
<script>
let last="";
async function load(force){
  try{
    const r=await fetch('/api/qr_url?token=TOKEN',{cache:'no-store'});
    const d=await r.json();
    if(d.online && !d.generating){document.getElementById('st').textContent='已登录，无需扫码';return;}
    if(d.generating){document.getElementById('st').textContent='正在重启协议端并生成二维码… 已等待 '+(d.waited>=0?d.waited:0)+' 秒（约 40~70 秒）';}
    if(!d.url){document.getElementById('st').textContent='暂时没有可用二维码，正在等 NapCat 出码…';return;}
    if(force||d.url!==last){
      last=d.url;
      document.getElementById('q').src='/api/qr.png?token=TOKEN&t='+Date.now();
      document.getElementById('u').textContent=d.url;
    }
    const age=d.age>=0?d.age:0;
    document.getElementById('st').textContent = age<90 ? ('有效（'+age+' 秒前生成）') : ('可能已过期（'+age+' 秒前），点下面的按钮刷新');
  }catch(e){document.getElementById('st').textContent='读取失败：'+e;}
}
load(true);
setInterval(load, 4000);
</script>
"""
    return html.replace("TOKEN", TOKEN)


def _remote_html():
    """把当前状态直接渲染进远程面板（不用等 JS 才看到数据）。"""
    online = None
    ts = 0
    try:
        import json as _json
        with open(_HOME_ROOT + "/aibot/qq_state.json",
                  "r", encoding="utf-8") as f:
            st = _json.load(f)
        online = st.get("online")
        ts = int(st.get("ts") or 0)
    except Exception:
        pass
    raw = _sh("netstat -tln 2>/dev/null | grep LISTEN")
    ports = [pt for pt in ("3001", "8080", "6099") if re.search(r":%s\b" % pt, raw)]
    try:
        bot = int(_sh("pgrep -f 'qq_bot[.]py' | wc -l").strip() or 0)
    except Exception:
        bot = 0
    try:
        proot = int(_sh("pgrep -x proot | wc -l").strip() or 0)
    except Exception:
        proot = 0
    try:
        with open(MODE_FILE, "r", encoding="utf-8") as f:
            mode = f.read().strip() or "?"
    except Exception:
        mode = "?"

    if online is True:
        qq, qqc = "在线", "on"
    elif online is False:
        import time as _t
        age = ""
        if ts:
            d = max(0, int(_t.time()) - ts)
            age = "（%s前）" % ("%d 分钟" % (d // 60) if d >= 60 else "%d 秒" % d)
        qq, qqc = "离线" + age, "off"
    else:
        qq, qqc = "未知", "warn"

    html = (REMOTE.replace("__TOKEN__", TOKEN)
            .replace("__QQCLS__", qqc).replace("__QQ__", qq)
            .replace("__BOTCLS__", "on" if bot > 0 else "off")
            .replace("__BOT__", ("运行中 (%d)" % bot) if bot > 0 else "未运行")
            .replace("__NPCLS__", "on" if proot > 0 else "off")
            .replace("__NP__", "运行中" if proot > 0 else "未运行")
            .replace("__PORTS__", " · ".join(ports) if ports else "无")
            .replace("__MODE__", mode))
    return html


REMOTE = """<!doctype html><html lang=zh><meta charset=utf-8>
<title>Arkstar 远程</title>
<meta name=viewport content="width=device-width,initial-scale=1,maximum-scale=1">
<style>
*{box-sizing:border-box}
body{margin:0;padding:14px;font-family:system-ui,-apple-system,"PingFang SC",sans-serif;
background:#0e1116;color:#e6edf3;-webkit-text-size-adjust:100%;overflow-x:hidden;max-width:100%}
h1{font-size:19px;margin:2px 0 14px;font-weight:700}
.card{background:#171c23;border:1px solid #232b35;border-radius:14px;padding:14px;margin-bottom:12px}
.row{display:flex;gap:10px;flex-wrap:wrap;width:100%}
button{flex:1 1 calc(50% - 5px);min-width:0;min-height:52px;font-size:15px;font-weight:600;border:0;
border-radius:12px;background:#2f6df6;color:#fff;padding:12px 8px;white-space:nowrap;
overflow:hidden;text-overflow:ellipsis}
button.gray{background:#2a323c}button.red{background:#c0392b}button.green{background:#1f9d55}
button:active{opacity:.75}
.stat{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:8px 0;
font-size:15px;border-bottom:1px solid #202833;width:100%}
.stat:last-child{border-bottom:0}
.k{color:#8b98a8;flex:0 0 auto}
.v{font-weight:700;text-align:right;margin-left:auto;min-width:0;overflow:hidden;
text-overflow:ellipsis;white-space:nowrap;max-width:62%}
.on{color:#3fb950}.off{color:#f85149}.warn{color:#d29922}
#qrbox{display:none;text-align:center}
#qr{width:100%;max-width:340px;border-radius:12px;background:#fff;padding:8px}
#qrurl{word-break:break-all;font-size:11px;color:#8b98a8;margin-top:8px}
#msg{white-space:pre-wrap;font-size:13px;color:#9aa7b6;margin-top:10px;min-height:18px}
#hint{font-size:12px;color:#8b98a8;margin-top:6px}
</style>
<h1>📱 Arkstar 远程</h1>

<div class=card>
  <div class=stat><span class=k>QQ 账号</span><span id=s-qq class="v __QQCLS__">__QQ__</span></div>
  <div class=stat><span class=k>机器人</span><span id=s-bot class="v __BOTCLS__">__BOT__</span></div>
  <div class=stat><span class=k>NapCat 容器</span><span id=s-np class="v __NPCLS__">__NP__</span></div>
  <div class=stat><span class=k>端口</span><span id=s-port class=v>__PORTS__</span></div>
  <div class=stat><span class=k>模式</span><span id=s-mode class=v>__MODE__</span></div>
</div>

<div id=qrbox class=card>
  <div style="font-weight:700;margin-bottom:10px">扫码登录 QQ</div>
  <img id=qr alt="二维码">
  <div id=qrurl></div>
  <div id=hint>每 8 秒自动刷新；用要登录的那个 QQ 扫</div>
</div>

<div class=card>
  <div class=row style="margin-bottom:10px">
    <button onclick="act('restart_bot')">🔄 重启机器人</button>
    <button class=gray onclick="act('restart_napcat')">📡 重启协议</button>
  </div>
  <div class=row style="margin-bottom:10px">
    <button class=green onclick="act('qr')">📷 重新出码</button>
    <button class=gray onclick="act('restart_webui')">♻️ 重启面板</button>
  </div>
  <div class=row>
    <button class=gray onclick="setMode('r18')">R18</button>
    <button class=gray onclick="setMode('normal')">正常</button>
  </div>
  <div id=msg></div>
</div>

<script>
const T="__TOKEN__";
const $=id=>document.getElementById(id);
function say(t){$('msg').textContent=t;}
async function act(a){
  say('执行 '+a+' …');
  try{
    const r=await fetch('/api/control?token='+T+'&action='+a);
    say(await r.text()); refresh();
  }catch(e){say('错误 '+e);}
}
async function setMode(m){
  try{
    const r=await fetch('/api/control?token='+T+'&action=mode&value='+m);
    say(await r.text()); refresh();
  }catch(e){say('错误 '+e);}
}
function fmtAge(sec){
  if(!sec||sec<0) return '';
  if(sec<60) return sec+' 秒前';
  if(sec<3600) return Math.floor(sec/60)+' 分钟前';
  return Math.floor(sec/3600)+' 小时前';
}
async function refresh(){
  try{
    const r=await fetch('/api/qq?token='+T,{cache:'no-store'});
    const d=await r.json();
    const qq=$('s-qq');
    if(d.online===true){qq.textContent='在线';qq.className='v on';}
    else if(d.online===false){qq.textContent='离线';qq.className='v off';}
    else {qq.textContent='未知';qq.className='v warn';}
    $('s-bot').textContent = d.bot>0 ? ('运行中 ('+d.bot+')') : '未运行';
    $('s-bot').className='v '+(d.bot>0?'on':'off');
    $('s-np').textContent = d.proot>0 ? '运行中' : '未运行';
    $('s-np').className='v '+(d.proot>0?'on':'off');
    $('s-port').textContent = (d.ports&&d.ports.length?d.ports.join(' · '):'无');
    $('s-port').className='v '+(d.ports&&d.ports.length>1?'on':'warn');
    $('s-mode').textContent = d.mode||'?';
    const ts=d.ts?Math.floor(Date.now()/1000)-d.ts:0;
    if(d.online===false){
      $('qrbox').style.display='block';
      const bust=Date.now();
      $('qr').src='/api/qr.png?token='+T+'&t='+bust;
      $('qrurl').textContent = d.qr_url ? ('备用链接：'+d.qr_url) : '';
      $('hint').textContent = '离线'+(ts?'（'+fmtAge(ts)+'）':'')+'；每 8 秒自动刷新，用要登录的 QQ 扫';
    } else {
      $('qrbox').style.display = 'none';
    }
  }catch(e){ $('s-qq').textContent='面板连不上'; $('s-qq').className='v off'; }
}
refresh(); setInterval(refresh, 5000);
</script></html>"""


def _act(action, value=""):
    if action == "ping":
        return "pong"
    if action == "mode":
        m = (value or "").strip().lower()
        if m not in ("normal", "r18", "auto", "e", "j"):
            return "(mode must be normal/r18)"
        try:
            with open(MODE_FILE, "w", encoding="utf-8") as f:
                f.write("r18" if m in ("auto", "e", "j") else m)
            return "mode -> %s" % m
        except Exception as e:
            return "(mode error: %s)" % e
    if action == "qr":
        # 用日志里"最新"的解码 URL 现生成图片（qrcode.png 可能还是旧的）
        dst = _HOME_ROOT + "/ubuntu/tmp/qr.png"
        if _qr_online():
            return "QQ 现在是登录状态，不需要二维码。"
        u = _newest_qr_url(180)
        if not u:
            return ("二维码已过期（NapCat 每次只更新日志里的 URL）。\n"
                    "需要新码的话：点「重启协议」重启 NapCat，或说一声我来拉一张。")
        if u:
            try:
                import urllib.parse as _up
                link = ("https://api.qrserver.com/v1/create-qr-code/"
                        "?size=640x640&margin=12&data=" + _up.quote(u, safe=""))
                _sh("curl -s -m 25 -o '%s' '%s' && chmod 666 '%s'" % (dst, link, dst))
                if _sh("test -s '%s' && echo YES" % dst).endswith("YES"):
                    return "二维码已是最新（来自日志 URL）-> " + dst
            except Exception:
                pass
        src = ("/data/data/com.astrbot.astrbot_android/files/usr/var/lib/proot-distro/"
               "installed-rootfs/ubuntu/root/napcat/cache/qrcode.png")
        _sh("test -f '%s' && cp '%s' '%s' && chmod 666 '%s'" % (src, src, dst, dst))
        ok = _sh("test -s '%s' && echo YES" % dst).endswith("YES")
        return ("二维码已导出（旧图兜底）: " + dst) if ok else "没找到二维码（NapCat 可能还没启动）"
    if action == "group_on":
        return _sh("grep -q 'ALLOWED_GROUPS' /data/data/com.termux/files/home/aibot/qq_bot.py && echo '群聊已启用（@bot 才会回复）'")
    if action == "group_off":
        return _sh("sed -i 's/ALLOWED_GROUPS = {[0-9]*}/ALLOWED_GROUPS = set()/' /data/data/com.termux/files/home/aibot/qq_bot.py && echo '群聊已关闭'")
    if action == "restart_bot":
        _sh("sh /data/local/tmp/start_bot.sh")
        tail = _sh("sleep 6; tail -3 /data/data/com.termux/files/home/aibot/qq_bot.log")
        return "Bot 重启中（root）\n" + tail
    if action == "restart_napcat":
        _ok, _detail = _restart_protocol()
        return _detail
    if action == "restart_webui":
        _sh("sh /data/local/tmp/start_webui.sh")
        return "WebUI 重启中"
    if action == "selinux":
        return _sh("setenforce 0; getenforce")
    if action == "force_clash_off":
        return _sh("am force-stop com.github.metacubex.clash.meta; echo 'Clash 已关闭'")
    if action == "status":
        _st = _fast_status()
        up = _st["ports"]
        bot = str(_st["bot"])
        proot = str(_st["proot"])
        mode = _st["mode"]
        mem = str(_st["mem_mb"])
        lines = [
            "模式: " + (mode or "?"),
            "在线端口: " + (" ".join(up) if up else "无"),
            "qq_bot: %s 个    proot: %s 个" % (bot or "0", proot or "0"),
            "可用内存: %s MB" % (mem or "?"),
        ]
        return "\n".join(lines)
    return "(unknown action)"



FEEDBACK_LOG = _HOME_ROOT + "/aibot/feedback.jsonl"


def _feedback_send(text):
    """反馈：有 SMTP 配置就发邮件，没有就落盘排队（不丢）。"""
    import json as _j
    import time as _t
    rec = {"ts": int(_t.time()), "text": text[:4000], "sent": False}
    cfg = _cfg_read()
    smtp = cfg.get("smtp") or {}
    host = smtp.get("host") or ""
    user = smtp.get("user") or ""
    pwd = smtp.get("pass") or ""
    to = smtp.get("to") or _cfg_read().get("feedback_email") or ""
    err = ""
    if host and user and pwd:
        try:
            import smtplib
            from email.mime.text import MIMEText
            from email.header import Header
            port = int(smtp.get("port") or 465)
            msg = MIMEText(text, "plain", "utf-8")
            msg["Subject"] = Header("Arkstar 反馈", "utf-8")
            msg["From"] = user
            msg["To"] = to
            srv = smtplib.SMTP_SSL(host, port, timeout=20)
            srv.login(user, pwd)
            srv.sendmail(user, [to], msg.as_string())
            srv.quit()
            rec["sent"] = True
        except Exception as e:
            err = str(e)[:200]
    try:
        with open(FEEDBACK_LOG, "a", encoding="utf-8") as f:
            f.write(_j.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
    if rec["sent"]:
        return {"ok": True, "sent": True, "to": to}
    return {"ok": True, "sent": False, "queued": True, "error": err,
            "hint": "已保存到本地队列（未配置 SMTP，或发送失败）"}


# ================= 控制台后端（配置 / 模型 / 日志 / 操作） =================
# CFG_PATH 见文件开头
GALLERY_DIR = "/sdcard/Pictures/大肥鱼图库"   # 旧机器人也读这里


def _live_cfg_paths():
    """所有可能正在跑机器人的 aibot 目录（Termux 版 + App 内置版）。

    哪个在跑就写哪个；两个都在就都写，保证控制台开关对"当下运行的那个"生效。
    """
    dirs = []
    for d in ("/data/data/com.termux/files/home/aibot",
              "/data/user/0/com.botagent/files/aibot",
              "/data/data/com.botagent/files/aibot"):
        if os.path.isdir(d):
            dirs.append(os.path.join(d, "config.json"))
    if not dirs:
        dirs.append(CFG_PATH)
    return dirs




def _api_root(base):
    """把用户填的地址归一化成 API 根：去掉 /chat/completions、尾斜杠。"""
    u = str(base or "").strip()
    if not u:
        u = "https://api.deepseek.com"
    for suf in ("/chat/completions", "/completions", "/responses"):
        if u.endswith(suf):
            u = u[: -len(suf)]
    return u.rstrip("/")


def _models_probe(base, key, timeout=12):
    """GET {root}/models，返回 (ok, 明细 dict)。"""
    import json as _j
    import ssl as _ssl
    import time as _t
    import urllib.request as _rq
    import urllib.error as _re

    root = _api_root(base)
    url = root + "/models"
    detail = {"request_url": url, "root": root, "status": 0, "ms": 0,
              "models": [], "error": ""}
    if not key:
        detail["error"] = "没有 API Key"
        return (False, detail)
    req = _rq.Request(url, headers={
        "Authorization": "Bearer " + key,
        "Accept": "application/json",
    })
    t0 = _t.time()
    try:
        ctx = _ssl.create_default_context()
        with _rq.urlopen(req, timeout=timeout, context=ctx) as r:
            raw = r.read(200000).decode("utf-8", "replace")
            detail["status"] = r.status
    except _re.HTTPError as e:
        detail["status"] = e.code
        try:
            detail["error"] = e.read(400).decode("utf-8", "replace")[:300]
        except Exception:
            detail["error"] = str(e)[:200]
        detail["ms"] = int((_t.time() - t0) * 1000)
        return (False, detail)
    except Exception as e:
        detail["ms"] = int((_t.time() - t0) * 1000)
        detail["error"] = "%s: %s" % (type(e).__name__, str(e)[:200])
        return (False, detail)

    detail["ms"] = int((_t.time() - t0) * 1000)
    try:
        data = _j.loads(raw)
    except Exception:
        detail["error"] = "返回不是 JSON：%s" % raw[:200]
        return (False, detail)

    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        detail["error"] = "返回里没有 data 数组"
        return (False, detail)

    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        mid = str(it.get("id") or "").strip()
        if not mid:
            continue
        ctx = _persona_ctx_tokens(mid)
        low = mid.lower()
        vision = bool(it.get("vision")) or any(k in low for k in (
            "flash", "vision", "vl", "omni", "4o", "gemini"))
        out.append({
            "id": mid,
            "owner": str(it.get("owned_by") or it.get("owner") or ""),
            "context": ctx,
            "context_text": ("%dM" % round(ctx / 1000000)) if ctx >= 1000000
                            else ("%dK" % round(ctx / 1000)),
            "vision": vision,
            "known": mid.lower() in _CTX_BY_MODEL,
        })
    out.sort(key=lambda x: (not x["known"], x["id"]))
    detail["models"] = out
    detail["count"] = len(out)
    return (True, detail)


def _model_chain_summary():
    """当前配置的模型顺序 + 上次成功的模型，供控制台展示。"""
    out = []
    try:
        for it in (_cfg_read().get("models") or []):
            if isinstance(it, dict) and it.get("model"):
                out.append(str(it["model"]).strip())
    except Exception:
        pass
    if not out:
        try:
            out = [str(_cfg_read().get("model") or "deepseek-chat")]
        except Exception:
            out = ["deepseek-chat"]
    try:
        import agent as _ag
        last = (_ag._LAST_GOOD or {}).get("model") or ""
    except Exception:
        last = ""
    return {"chain": out, "last_good": last}


def _cfg_read():
    """优先读正在运行的那份（用 r18_prefetch 判断），读不到再用默认路径。"""
    cands = _live_cfg_paths()
    best = None
    for p in cands:
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                if best is None:
                    best = d
                # 谁显式打开过深度抓图，就以谁为准
                if d.get("r18_prefetch"):
                    return d
        except Exception:
            continue
    return best or {}


def _cfg_write(d):
    """写到所有存在的配置里，避免"开关只对一半机器人生效"。"""
    ok = 0
    for p in _live_cfg_paths():
        try:
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
            os.replace(tmp, p)
            try:
                os.chmod(p, 0o600)
            except Exception:
                pass
            ok += 1
        except Exception:
            continue
    if not ok:
        raise RuntimeError("没有可写的配置文件")


# ---------------- 腾讯官方 QQ 机器人（/api/official/*，C 线，默认关闭） ----------------
OFFICIAL_INTENTS_DEFAULT = 1 << 25


def _official_raw_cfg():
    """读 config.json 的 official_bot 段（永远返回 dict）。"""
    cfg = _cfg_read()
    raw = cfg.get("official_bot") if isinstance(cfg, dict) else None
    return dict(raw) if isinstance(raw, dict) else {}


def _official_cfg_view():
    """配置回显：client_secret 永远打码，只回 secret_set。"""
    raw = _official_raw_cfg()
    try:
        intents = int(raw.get("intents") or OFFICIAL_INTENTS_DEFAULT)
    except Exception:
        intents = OFFICIAL_INTENTS_DEFAULT
    owners = raw.get("owner_openids")
    if isinstance(owners, str):
        owners = [x for x in re.split(r"[,\s]+", owners) if x]
    elif not isinstance(owners, (list, tuple)):
        owners = []
    secret = str(raw.get("client_secret") or "").strip()
    return {
        "enabled": bool(raw.get("enabled")),
        "app_id": str(raw.get("app_id") or ""),
        "client_secret": "******" if secret else "",
        "secret_set": bool(secret),
        "intents": intents,
        "owner_openids": [str(x) for x in owners],
    }


def _official_status_paths():
    """qq_bot 把连接状态写在本机 aibot 目录；这里找最新的一份。"""
    paths = []
    for p in _live_cfg_paths():
        d = os.path.dirname(p)
        sp = os.path.join(d, "official_status.json")
        if sp not in paths:
            paths.append(sp)
    return paths


def _official_status_view():
    cfg = _official_raw_cfg()
    enabled = bool(cfg.get("enabled"))
    configured = bool(str(cfg.get("app_id") or "").strip()
                      and str(cfg.get("client_secret") or "").strip())
    status = {}
    for sp in _official_status_paths():
        try:
            with open(sp, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and int(d.get("ts") or 0) >= int(status.get("ts") or 0):
                status = d
        except Exception:
            continue
    now = int(time.time())
    ts = int(status.get("ts") or 0)
    age = (now - ts) if ts else None
    connected = bool(status.get("connected")) and age is not None and age < 180
    return {
        "ok": True,
        "enabled": enabled,
        "configured": configured,
        "active": bool(enabled and configured),
        "connected": connected,
        "bot_name": str(status.get("bot_name") or ""),
        "last_error": str(status.get("last_error") or ""),
        "ts": ts,
        "age": age,
        "sent": int(status.get("sent") or 0),
        "send_fail": int(status.get("send_fail") or 0),
        "msgs_in": int(status.get("msgs_in") or 0),
        "note": "保存后需重启内置机器人（qq_bot）生效；默认关闭不影响 NapCat",
    }


# ---------------- 邮件通知（/api/mail：读写 config.json 的 alert_email 段） ----------------
def _mail_state():
    """alerts 模块记录的发送状态（last_ok / last_error），读不到就当空。"""
    try:
        import alerts as _al
        st = _al._load_state()
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


def _mail_state_touch(ok, err=""):
    """把最近一次发送结果记进 alerts 的状态文件，GET /api/mail 时给前端看。"""
    try:
        import alerts as _al
        st = _al._load_state()
        if not isinstance(st, dict):
            st = {}
        now = int(time.time())
        if ok:
            st["last_ok"] = now
        else:
            st["last_error"] = str(err)[:200]
            st["last_error_ts"] = now
        _al._save_state(st)
    except Exception:
        pass


def _mail_to_list(v):
    if isinstance(v, (list, tuple)):
        items = [str(x).strip() for x in v]
    else:
        items = [x.strip() for x in str(v or "").replace(";", ",").split(",")]
    return [x for x in items if x]


def _mail_get():
    """GET /api/mail：密码只给 pass_set，永不回显明文。"""
    try:
        import alerts as _al
        c = _al.load_cfg()
    except Exception:
        c = dict(_cfg_read().get("alert_email") or {})
    try:
        port = int(c.get("smtp_port") or 465)
    except Exception:
        port = 465
    st = _mail_state()
    return {
        "ok": True,
        "enabled": bool(c.get("enabled")),
        "host": str(c.get("smtp_host") or ""),
        "port": port,
        "user": str(c.get("user") or ""),
        "pass_set": bool(c.get("pass")),
        "to": ",".join(_mail_to_list(c.get("to"))),
        "tls": bool(c.get("smtp_ssl", True)),
        "last_error": str(st.get("last_error") or "")[:200],
        "last_sent": int(st.get("last_ok") or 0),
    }


def _mail_bool(v):
    if isinstance(v, str):
        return v.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(v)


def _mail_save(body):
    """把表单字段写进 config.json 的 alert_email（字段名沿用 alerts 模块）。"""
    cfg = _cfg_read()
    cur = dict(cfg.get("alert_email") or {})
    if "enabled" in body:
        cur["enabled"] = _mail_bool(body.get("enabled"))
    if "host" in body:
        cur["smtp_host"] = str(body.get("host") or "").strip()
    if "port" in body:
        try:
            cur["smtp_port"] = int(str(body.get("port") or "465").strip() or 465)
        except Exception:
            cur["smtp_port"] = 465
    if "user" in body:
        cur["user"] = str(body.get("user") or "").strip()
    if "pass" in body:
        # 留空 = 不修改：避免前端不回显密码时把已存的授权码冲掉
        p = str(body.get("pass") or "")
        if p:
            cur["pass"] = p
    if "to" in body:
        cur["to"] = _mail_to_list(body.get("to"))
    if "tls" in body:
        cur["smtp_ssl"] = _mail_bool(body.get("tls"))
    cfg["alert_email"] = cur
    _cfg_write(cfg)
    return cur


def _mail_send_test():
    """实际发一封测试邮件（不看 enabled，方便先配好再打开开关）。返回 (ok, err)。"""
    import smtplib
    import ssl as _ssl
    from email.mime.text import MIMEText
    from email.header import Header
    try:
        import alerts as _al
        c = _al.load_cfg()
    except Exception:
        c = dict(_cfg_read().get("alert_email") or {})
    host = str(c.get("smtp_host") or "").strip()
    user = str(c.get("user") or "").strip()
    pwd = str(c.get("pass") or "").strip()
    to = _mail_to_list(c.get("to"))
    if not host or not user or not pwd or not to:
        return (False, "配置不完整（服务器/账号/密码/收件人）")
    try:
        port = int(c.get("smtp_port") or 465)
    except Exception:
        port = 465
    text = ("这是一封来自 Arkstar 的测试邮件。\n"
            "时间：%s\n"
            "收到说明 SMTP 配置可用，掉线/恢复通知会发到这个邮箱。"
            % time.strftime("%Y-%m-%d %H:%M:%S"))
    msg = MIMEText(text, "plain", "utf-8")
    msg["Subject"] = Header("[Arkstar] 测试邮件", "utf-8")
    msg["From"] = user
    msg["To"] = ", ".join(to)
    try:
        if c.get("smtp_ssl", True):
            with smtplib.SMTP_SSL(host, port, timeout=20,
                                  context=_ssl.create_default_context()) as s:
                s.login(user, pwd)
                s.sendmail(user, to, msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=20) as s:
                s.ehlo()
                try:
                    s.starttls(context=_ssl.create_default_context())
                    s.ehlo()
                except Exception:
                    pass
                s.login(user, pwd)
                s.sendmail(user, to, msg.as_string())
    except Exception as e:
        err = str(e)[:200]
        _mail_state_touch(False, err)
        return (False, err)
    _mail_state_touch(True)
    return (True, "")


def _mask(k):
    if not k:
        return ""
    return k[:5] + "****" + k[-4:] if len(k) > 12 else "****"


def _gallery_stats():
    import os as _os
    import subprocess as _sp
    out = {"cos": 0, "set": 0, "manga": 0, "total": 0, "safe": 0}
    try:
        for f in _os.listdir(_GALLERY_DIR + "/r18"):
            if f.startswith("p_"):
                out["cos"] += 1
            elif f.startswith("s_"):
                out["set"] += 1
            elif f.startswith("m_"):
                out["manga"] += 1
            out["total"] += 1
    except Exception:
        pass
    try:
        out["safe"] = len(_os.listdir(_GALLERY_DIR + "/safe"))
    except Exception:
        pass
    if out["total"] == 0:
        try:
            cmd = ("cd '%s/r18' 2>/dev/null && "
                   "echo cos=$(ls | grep -c '^p_') set=$(ls | grep -c '^s_') "
                   "manga=$(ls | grep -c '^m_') total=$(ls | wc -l); "
                   "echo safe=$(ls '%s/safe' 2>/dev/null | wc -l)" % (GALLERY_DIR, GALLERY_DIR))
            o = _sp.run(["su", "-c", cmd], capture_output=True, timeout=10).stdout.decode("utf-8", "replace")
            for part in o.replace("\n", " ").split():
                if "=" in part:
                    k, v = part.split("=", 1)
                    if k in out:
                        try:
                            out[k] = int(v)
                        except Exception:
                            pass
        except Exception:
            pass
    out["mem_mb"] = _fast_status()["mem_mb"]
    return out



def _restart_qq_bot_process():
    """杀掉 qq_bot.py，让前台服务自动拉起（模型参数改动后立即生效）。"""
    killed = []
    try:
        import subprocess as _sp
        out = _sp.run(["/system/bin/sh", "-c",
                       "ps -A -o PID,ARGS | grep '[q]q_bot.py'"],
                      capture_output=True, text=True, timeout=6).stdout
        for line in out.splitlines():
            parts = line.split(None, 1)
            if len(parts) != 2 or not parts[0].isdigit():
                continue
            pid = int(parts[0])
            if pid == _os.getpid():
                continue
            try:
                _os.kill(pid, 15)
                killed.append(pid)
            except Exception:
                pass
    except Exception:
        pass
    return killed



def _bot_mode_normalize(mode):
    """builtin | framework（旧值 astrbot 兼容映射为 framework）。"""
    if _mode_switch is not None:
        return _mode_switch.normalize(mode)
    v = str(mode or "").strip().lower()
    return "framework" if v in ("astrbot", "framework") else "builtin"


def _bot_mode_read():
    """当前机器人接管模式：builtin（内置，默认）| framework（任意框架）。
    旧值 astrbot 兼容映射为 framework。"""
    try:
        p = _HOME_ROOT + "/aibot/bot_mode.txt"
        with open(p, encoding="utf-8") as f:
            v = f.read().strip().lower()
        return _bot_mode_normalize(v)
    except Exception:
        return "builtin"


def _bot_mode_write(mode):
    mode = _bot_mode_normalize(mode)
    # 原子写：Java 侧每 2 秒读这个文件，避免读到半截内容
    p = _HOME_ROOT + "/aibot/bot_mode.txt"
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(mode)
        f.flush()
        try:
            _os_paths.fsync(f.fileno())
        except Exception:
            pass
    _os_paths.replace(tmp, p)
    return mode


def _mode_log(msg):
    """模式切换日志：走 stdout（App 会收进 logcat），失败不影响主流程。"""
    try:
        print("[mode] %s" % msg, flush=True)
    except Exception:
        pass


def _mode_framework_states():
    """读 files/frameworks/<id>/.state.json → {id: state}；只看已安装框架的落盘状态。"""
    out = {}
    try:
        base = _os_paths.path.join(_HOME_ROOT, "frameworks")
        for name in sorted(_os_paths.listdir(base)):
            try:
                p = _os_paths.path.join(base, name, ".state.json")
                with open(p, encoding="utf-8") as f:
                    st = json.load(f)
                if isinstance(st, dict):
                    out[name] = st
            except Exception:
                continue
    except Exception:
        pass
    return out


def _mode_running_frameworks():
    """运行中的框架 id（仅用于日志；真正重启由 Java 侧决定）。"""
    if _mode_switch is not None:
        return _mode_switch.running_ids(_mode_framework_states())
    return [k for k, v in _mode_framework_states().items()
            if isinstance(v, dict) and str(v.get("status") or "") == "running"]


def _mode_switch_request(old, new):
    """写模式切换请求给 Java（files/aibot/mode_switch_req.json），返回请求时间戳(ms)。

    Java 侧 ModeSwitchManager 轮询到后：先停全部运行中的框架，再按新模式的启动参数
    全部拉起，等待就绪（有超时）。这里只写请求，不阻塞 HTTP 响应。
    """
    try:
        ts = int(time.time() * 1000)
        payload = ({"from": _bot_mode_normalize(old), "to": _bot_mode_normalize(new),
                    "ts": ts}
                   if _mode_switch is None
                   else _mode_switch.request_payload(old, new, ts))
        d = _os_paths.path.join(_HOME_ROOT, "aibot")
        _os_paths.makedirs(d, exist_ok=True)
        p = _os_paths.path.join(d, "mode_switch_req.json")
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        _os_paths.replace(tmp, p)
        return ts
    except Exception as e:
        _mode_log("ERROR 写 mode_switch_req 失败: %s" % e)
        return 0


def _model_status():
    """读取 agent 的运行期状态；agent 未加载时给出配置文件里的值。"""
    cfg = _cfg_read()
    info = {"provider": "", "model": "", "base_url": "", "key_set": False,
            "key_hint": "", "last_latency": 0, "last_error": "",
            "cooldown": 0, "max_steps": 0, "max_tokens": 0}
    try:
        import sys as _sys
        _sys.path.insert(0, _HOME_ROOT + "/aibot")
        import agent as _a
        url = getattr(_a, "API_URL", "") or ""
        info["base_url"] = url
        info["model"] = getattr(_a, "MODEL", "") or ""
        info["max_steps"] = getattr(_a, "MAX_STEPS", 0)
        info["max_tokens"] = getattr(_a, "MAX_TOKENS", 0)
        key = getattr(_a, "DEEPSEEK_KEY", "") or ""
        info["key_set"] = bool(key)
        info["key_hint"] = _mask(key)
        info["last_latency"] = round(getattr(_a, "LAST_LATENCY", [0.0])[0], 2)
        info["last_error"] = (getattr(_a, "LAST_ERROR_TEXT", [""])[0] or "")[:120]
        if "deepseek" in url:
            info["provider"] = "DeepSeek"
        elif "openai" in url:
            info["provider"] = "OpenAI"
        elif "moonshot" in url:
            info["provider"] = "Moonshot"
        elif "dashscope" in url or "aliyun" in url:
            info["provider"] = "通义"
        else:
            info["provider"] = "自定义" if url else "—"
    except Exception:
        key = cfg.get("api_key", "")
        info["key_set"] = bool(key)
        info["key_hint"] = _mask(key)
        info["base_url"] = cfg.get("base_url", "")
        info["model"] = cfg.get("model", "")
        info["max_steps"] = cfg.get("max_steps", 0)
        info["max_tokens"] = cfg.get("max_tokens", 0)
    # 冷却：读取 bot 进程内的降温度（用文件共享）
    try:
        import time as _t
        with open(_HOME_ROOT + "/aibot/api_cooldown.txt") as f:
            until = float(f.read().strip() or 0)
        info["cooldown"] = max(0, int(until - _t.time()))
    except Exception:
        pass
    return info


_SECRET_PATTERNS = [
    (r"sk-[A-Za-z0-9_\-]{8,}", "sk-***"),
    (r"(?i)(token|password|passwd|credential|secret)\s*[=:]\s*\S+", r"\1=***"),
    (r"(?i)authorization\s*:\s*Bearer\s+\S+", "authorization: Bearer ***"),
    (r"qrcode[^\s]*://\S+", "<二维码链接已隐藏>"),
    (r"(?i)api[_-]?key\s*[=:]\s*\S+", "api_key=***"),
]


def _redact(text):
    """把日志里的 key / token / 二维码链接抹掉，避免截图外泄。"""
    try:
        import re as _re
        for pat, rep in _SECRET_PATTERNS:
            text = _re.sub(pat, rep, text)
    except Exception:
        pass
    return text



def _tail(path, n=60):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 64 * 1024))
            data = f.read().decode("utf-8", "replace")
        return [_redact(x) for x in data.splitlines()[-n:]]
    except Exception:
        return []


def _console_action(action):
    """控制台的按钮实现。全部走 shell，返回 (ok, msg, data)。"""
    import subprocess as _sp
    A = _HOME_ROOT + "/aibot"
    PY = _PREFIX_ROOT + "/bin/python3"

    def run(cmd, timeout=90):
        try:
            p = _sp.run(["su", "-c", cmd], capture_output=True, timeout=timeout)
            return p.returncode, (p.stdout or b"").decode("utf-8", "replace"), (p.stderr or b"").decode("utf-8", "replace")
        except Exception as e:
            return 1, "", str(e)

    if action == "restart_bot":
        killed = _reap("qq_bot.py")
        _wait_port_free(3001, 3)
        rc, o, e = run("sh /data/local/tmp/hard_restart_bot.sh", 120)
        return (rc == 0), "bot 已重启（清理 %d 个旧进程）" % len(killed), {"out": o[-400:], "err": e[-200:]}

    if action == "restart_webui":
        killed = _reap("webui.py")
        freed = _wait_port_free(8080, 12)
        run("cd %s && setsid sh run_webui.sh </dev/null >>webui.log 2>&1 &" % A, 15)
        return True, "webui 已重启（端口%s）" % ("已释放" if freed else "仍占用"), {"killed": killed}

    if action == "rotate":
        rc, o, e = run("cd %s && ulimit -v 900000; PF_ANYTIME=1 PF_MAX_PAR=3 nice -n 15 %s prefetch.py --rotate "
                       ">>/sdcard/aux/pf_console.log 2>&1" % (A, PY), 240)
        return (rc == 0), "已换新一批图（旧的删掉，配额重新计算）", {}

    if action == "backup":
        ok, info, n = _do_backup()
        return ok, ("已备份 %d 个文件：%s" % (n, info)) if ok else info, {"count": n}

    if action == "restore":
        ok, info = _do_restore()
        return ok, ("已从 %s 恢复配置" % info) if ok else info, {}

    if action == "list_backups":
        return True, "ok", {"backups": _list_backups()}

    if action == "restart_napcat":
        ok, detail = _restart_protocol()
        return ok, detail, {}

    if action == "qr_restart":
        # 已经在线就别动：重启会掉线，用户等半天也看不到码
        if _qr_online():
            return False, "现在已经在线，不需要二维码。真要重新登录，请先点「重启 NapCat」", {}
        # P0：清 need_qr / proto_guard，否则 App 不会自动拉起协议端（重试限制停掉的）
        _clear_need_qr("qr_restart")
        # 快速登录/密码登录都失败时，强制走扫码：临时停用凭据文件再重启
        run("if [ -f /data/local/tmp/.napcat_secret ]; then "
            "mv -f /data/local/tmp/.napcat_secret /data/local/tmp/.napcat_secret.off; fi", 20)
        # 清掉可能存在的重启锁，否则 NapCat 会拒绝重启
        run("rm -f /data/local/tmp/.napcat.lock /data/local/tmp/.qr_restart_ts", 20)
        run("date +%s > /data/local/tmp/.qr_restart_ts", 20)
        run("rm -f " + _qr_path() + " 2>/dev/null", 20)
        # 后台彻底重启（杀 dbus-run-session/dbus-daemon/qq/exe → 等 6099 释放 → 等 App 自愈），立刻返回
        import threading as _th
        if proto_restart is not None:
            _th.Thread(target=proto_restart.restart_protocol,
                       kwargs={"log": _proto_log}, daemon=True).start()
        elif os.path.exists("/data/local/tmp/restart_nap.sh"):
            run("setsid sh /data/local/tmp/restart_nap.sh "
                ">/data/local/tmp/qr_restart.log 2>&1 < /dev/null &", 15)
        else:
            _proto_log("ERROR qr_restart: proto_restart 缺失且 restart_nap.sh 不存在，拒绝空跑")
            return False, "重启组件缺失（proto_restart / restart_nap.sh 都不存在）", {}
        # 给 6 秒观察窗：能立刻起来最好，起不来交给 App 前台服务自愈，不再误报失败
        import time as _t
        _t.sleep(6)
        alive = False
        try:
            rc2, ports, _ = run("netstat -tln 2>/dev/null | grep -c ':6099'", 10)
            alive = (ports or "").strip() not in ("", "0")
        except Exception:
            pass
        if alive:
            return True, "正在重启协议端并生成二维码（约 40~70 秒，别离开这一页）", {}
        return True, "协议端重启中（App 自愈拉起，约 60~120 秒；二维码状态会自动刷新）", {}

    if action == "prefetch":
        rc, o, e = run("cd %s && ulimit -v 900000; PF_ANYTIME=1 PF_MAX_PAR=3 PF_FORCE_JM=1 setsid nice -n 15 %s prefetch.py --now "
                       ">/sdcard/aux/pf_console.log 2>&1 < /dev/null &" % (A, PY), 20)
        return True, "已触发抓图（后台）", {}

    if action == "clean":
        rc, o, e = run("rm -rf %s/jm/* /sdcard/Pictures/.thumbnails 2>/dev/null; "
                       "sync; echo 3 > /proc/sys/vm/drop_caches 2>/dev/null; echo ok" % A, 60)
        return (rc == 0), "缓存已清理", {}

    if action == "stats":
        return True, "ok", {"gallery": _gallery_stats(), "model": _model_status(),
                            "proc": _fast_status()}

    if action == "reboot_bot":
        # 重载配置：改完 config.json 后重启 bot 生效
        rc, o, e = run("sh /data/local/tmp/hard_restart_bot.sh", 120)
        return (rc == 0), "配置已重载（bot 已重启）", {}

    return False, "未知操作", {}


# ---------------- 共享文件夹（files/Shared）宿主侧：配置 / 包装 ----------------
# 总配额可调范围（POST /api/files/quota 校验；单文件上限不变）
FILES_QUOTA_MIN = 100 * 1024 * 1024          # 100MB
FILES_QUOTA_MAX = 50 * 1024 * 1024 * 1024    # 50GB


def _files_limits():
    """返回 (总配额 bytes, 单文件上限 bytes)；config.json 可覆盖。
    配置项：files_quota_bytes / files_max_file_bytes（也认环境变量）。"""
    q = _sf.DEFAULT_QUOTA_BYTES
    m = _sf.MAX_FILE_BYTES
    try:
        v = os.environ.get("BOTAGENT_FILES_QUOTA_BYTES")
        if v:
            q = max(1 << 20, int(v))
        v = os.environ.get("BOTAGENT_FILES_MAX_FILE_BYTES")
        if v:
            m = max(1 << 10, int(v))
    except Exception:
        pass
    try:
        cfg = _cfg_read()
        v = cfg.get("files_quota_bytes")
        if v:
            q = max(1 << 20, int(v))
        v = cfg.get("files_max_file_bytes")
        if v:
            m = max(1 << 10, int(v))
    except Exception:
        pass
    return q, m


def _files_quota_parse(body):
    """解析配额请求体（quota_bytes 或 quota_mb 二者都接受）。

    返回 (quota_bytes, error_dict)；校验 100MB~50GB。
    """
    body = body if isinstance(body, dict) else {}
    try:
        if "quota_bytes" in body:
            v = body.get("quota_bytes")
            if isinstance(v, bool) or v is None:
                raise ValueError
            q = int(float(v))
        elif "quota_mb" in body:
            v = body.get("quota_mb")
            if isinstance(v, bool) or v is None:
                raise ValueError
            q = int(round(float(v) * 1024 * 1024))
        else:
            return None, {"ok": False, "code": "bad_quota",
                          "error": "缺少 quota_bytes 或 quota_mb"}
    except Exception:
        return None, {"ok": False, "code": "bad_quota",
                      "error": "quota_bytes/quota_mb 必须是数字"}
    if q < FILES_QUOTA_MIN:
        return None, {"ok": False, "code": "bad_quota",
                      "error": "配额太小（最小 %s）"
                      % _sf._fmt_size(FILES_QUOTA_MIN),
                      "min_bytes": FILES_QUOTA_MIN,
                      "max_bytes": FILES_QUOTA_MAX}
    if q > FILES_QUOTA_MAX:
        return None, {"ok": False, "code": "bad_quota",
                      "error": "配额太大（最大 %s）"
                      % _sf._fmt_size(FILES_QUOTA_MAX),
                      "min_bytes": FILES_QUOTA_MIN,
                      "max_bytes": FILES_QUOTA_MAX}
    return q, None


def _files_set_quota(q):
    """把 files_quota_bytes 写进 config.json（沿用 _cfg_read/_cfg_write）。

    写完读回校验；_files_limits() 每次都现读 config，所以下一次 upload 立即生效。
    """
    q = int(q)
    try:
        cfg = _cfg_read()
        if not isinstance(cfg, dict):
            cfg = {}
        cfg = dict(cfg)
        cfg["files_quota_bytes"] = q
        saved = False
        try:
            _cfg_write(cfg)
            saved = True
        except Exception:
            saved = False
        if not saved:
            # 没有可写配置文件（首次运行/配置目录缺失）时兜底写 APP_DIR/config.json
            path = os.path.join(APP_DIR, "config.json")
            tmp = path + ".tmp"
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
                os.replace(tmp, path)
                saved = True
            except Exception as ex:
                return {"ok": False, "code": "io_error",
                        "error": "写配置失败: %s" % str(ex)[:160]}
        got = 0
        try:
            got = int(_cfg_read().get("files_quota_bytes") or 0)
        except Exception:
            got = 0
        if got != q:
            return {"ok": False, "code": "io_error",
                    "error": "配置已写但读回不一致（期望 %d，实际 %d）" % (q, got)}
        return {"ok": True, "quota_bytes": q, "total_bytes": _sf.quota(
            q).get("total_bytes", 0), "saved": True}
    except Exception as e:
        return {"ok": False, "code": "io_error",
                "error": "设置配额失败: %s" % str(e)[:160]}


def _files_list(sub=""):
    """GET /api/files/list 的返回值：列表 + 配额。"""
    try:
        q, _m = _files_limits()
        out = _sf.list_files(sub=sub)
        if out.get("ok"):
            out["quota"] = _sf.quota(q)
        return out
    except Exception as e:
        return {"ok": False, "code": "io_error",
                "error": "共享目录不可用: %s" % str(e)[:200]}


def _files_upload(name, data_b64, sub=""):
    """POST /api/files/upload 的包装：base64 解码 + 配额检查 + 落盘。"""
    import base64
    if not isinstance(data_b64, str):
        return {"ok": False, "code": "bad_data", "error": "缺少 data_b64"}
    s = data_b64.strip()
    if not s:
        # 空文件：b64encode(b"") == ""，属于合法输入
        raw = b""
    else:
        # 兼容 data:image/png;base64,xxxx 这种写法
        if s[:200].lower().startswith("data:") and "," in s[:200]:
            s = s.split(",", 1)[1].strip()
        try:
            raw = base64.b64decode(s, validate=True)
        except Exception:
            try:
                raw = base64.b64decode("".join(s.split()), validate=False)
            except Exception:
                return {"ok": False, "code": "bad_base64",
                        "error": "data_b64 不是合法 base64"}
    try:
        q, m = _files_limits()
        return _sf.save_upload(name, raw, sub=sub, quota_bytes=q,
                               max_file_bytes=m)
    except Exception as e:
        return {"ok": False, "code": "io_error", "error": str(e)[:200]}


def _files_raw_status(code):
    """raw 下载失败时用哪个 HTTP 状态码（失败体仍是结构化 JSON）。"""
    return {"not_found": 404, "not_a_file": 404, "is_dir": 400,
            "bad_path": 400, "outside_root": 403, "forbidden": 403,
            "too_large": 413, "io_error": 500}.get(str(code or ""), 400)


def _ctx_from_body(body):
    """能力桥协议 v1 扩展上下文：从 dispatch body 里挑类型合法的字段。

    sender / group / quote / bot 必须是小对象，attachments 必须是数组；
    类型不对就整字段忽略（不报错、不 500），细项校验交给 capability 侧。
    返回可直接 **kwargs 展开给 capability.dispatch / plugin_broker.dispatch。
    """
    ctx = {}
    if not isinstance(body, dict):
        return ctx
    for key in ("sender", "group", "quote", "bot"):
        value = body.get(key)
        if isinstance(value, dict):
            ctx[key] = value
    attachments = body.get("attachments")
    if isinstance(attachments, list):
        ctx["attachments"] = attachments
    return ctx


class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """单线程服务器会让一个长请求把 ping/控制按钮全堵死，这里改成多线程。"""
    daemon_threads = True
    allow_reuse_address = True


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        pass

    def _authorized(self):
        # 本机（回环地址）请求免 token：手机上的 App 直接访问 127.0.0.1 就能用，
        # 局域网/外部访问仍然需要 token。
        try:
            if self.client_address and self.client_address[0] in ("127.0.0.1", "::1", "localhost"):
                return True
        except Exception:
            pass
        qs = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(qs)
        return params.get("token", [""])[0] == TOKEN or self.headers.get("X-Token") == TOKEN

    def _json(self, obj):
        import json as _j
        data = _j.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json_status(self, obj, status=200):
        """带指定 HTTP 状态码的 JSON 响应（结构化错误用）。"""
        import json as _j
        data = _j.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self, limit=1024 * 1024):
        """读 JSON 请求体；读不到/超限/坏 JSON 都返回 {}（不抛异常）。"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except Exception:
            n = 0
        if n <= 0 or n > limit:
            return {}
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8", "replace") or "{}")
            return body if isinstance(body, dict) else {}
        except Exception:
            return {}

    def _file_download(self, data, mime, filename):
        """原始字节下载：Content-Type 按 mime，附件名 UTF-8 编码。"""
        fname = urllib.parse.quote(str(filename or "file"), safe="")
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition",
                         "attachment; filename*=UTF-8''%s" % fname)
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _is_local(self):
        try:
            return self.client_address[0] in ("127.0.0.1", "::1", "localhost")
        except Exception:
            return False

    def _remote_allowed(self):
        """config.json 里 allow_remote=true 才允许外网访问危险接口。默认关。"""
        try:
            return bool(_cfg_read().get("allow_remote"))
        except Exception:
            return False

    def _guard_dangerous(self):
        """返回 True 表示放行。"""
        if self._is_local():
            return True
        if self._remote_allowed():
            return True
        self._json({"ok": False, "error": "只允许本机访问（如需远程请设置 allow_remote）"})
        return False

    def _html(self, data, cache=False):
        data = data.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache" if not cache else "max-age=60")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        _channels_get = urllib.parse.urlparse(self.path).path
        if _channels_get == "/api/channels":
            try:
                import channels as _ch
                _c2 = _cfg_read()
                self._json({
                    "ok": True,
                    "channels": _ch.statuses(_c2.get("channels") or {}),
                    "available": _ch.available(),
                    "reserved": _ch.reserved(),
                    "modules": _ch.loaded_modules(),
                })
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return

        _alert_email_get = urllib.parse.urlparse(self.path).path
        if _alert_email_get == "/api/alert_email":
            try:
                import alerts as _a
                c = _a.load_cfg()
                if c.get("pass"):
                    c["pass"] = "******"
                self._json({"ok": True, "cfg": c})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return

        _mail_get_path = urllib.parse.urlparse(self.path).path
        if _mail_get_path == "/api/mail":
            # 邮件通知配置（扁平字段，密码只回 pass_set）
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                self._json(_mail_get())
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        _official_get_path = urllib.parse.urlparse(self.path).path
        if _official_get_path == "/api/official/config":
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                self._json({"ok": True, "cfg": _official_cfg_view()})
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if _official_get_path == "/api/official/status":
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                self._json(_official_status_view())
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        _a11y_get = urllib.parse.urlparse(self.path).path
        if _a11y_get == "/api/a11y":
            # 无障碍兜底通道状态（协议端不可用时能不能主动发）
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                import a11y_backend as _ab
                self._json(_ab.status())
            except Exception as e:
                self._json({"available": False,
                            "reason": "a11y 模块不可用: %s" % str(e)[:120],
                            "mode": "a11y", "last_send": 0,
                            "last_error": str(e)[:120]})
            return

        path = urllib.parse.urlparse(self.path).path
        if path in ("/remote", "/r"):
            # 手机远程面板（小米12S Pro 等）：状态 + 重启 + 二维码
            if not self._authorized():
                self._html("<meta charset=utf-8><h3>需要 token</h3>"
                           "<p>请在网址后面加 <code>?token=你的token</code></p>")
                return
            self._html(_remote_html())
            return
        if path == "/api/update_check":
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            force = (q.get("force") or ["0"])[0] in ("1", "true", "yes")
            self._json(_update_check(force))
            return

        if path == "/api/qq":
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            import json as _json
            out = {"online": None, "ts": 0, "bot": 0, "proot": 0,
                   "ports": [], "mode": "", "qr_mtime": 0, "qr_url": "",
                   "nap_state": "unknown", "nap_phase": "", "uin": "",
                   "port3001": False, "qr_age": -1,
                   "drops": 0, "last_drop": None,
                   "need_qr": False, "need_qr_age": -1, "need_qr_ts": 0,
                   "qr_fresh": False, "qr_file_age": -1}
            # 3001 端口：本次请求内探测（0.3 秒），让前端能立刻判断登录状态
            try:
                import socket as _psk
                _ps = _psk.socket()
                _ps.settimeout(0.3)
                _ps.connect(("127.0.0.1", 3001))
                _ps.close()
                out["port3001"] = True
            except Exception:
                out["port3001"] = False
            # 二维码文件年龄：沿用 _qr_file_age()，没有图时为 -1
            try:
                _qage, _qp = _qr_file_age()
                out["qr_age"] = int(_qage)
            except Exception:
                out["qr_age"] = -1
            try:
                with open(_HOME_ROOT + "/aibot/qq_state.json",
                          "r", encoding="utf-8") as f:
                    st = _json.load(f)
                out["online"] = st.get("online")
                out["ts"] = st.get("ts", 0)
                out["drops"] = int(st.get("drops") or 0)
                out["last_drop"] = st.get("last_drop") or None
            except Exception:
                pass
            # 在线判定优先级（端口在听 ≠ 账号登录）：
            #   1) 机器人自己写的 qq_state.json（新鲜时最可信）
            #   2) NapCat WebUI CheckLoginStatus
            #   3) 3001 端口探测（最后兜底）
            _live = _qq_live()
            _state_authoritative = False
            try:
                _sts = int(out.get("ts") or 0)
                if _sts and (time.time() - _sts) < 15:
                    out["online"] = bool(out.get("online"))
                    out["nap_state"] = "online" if out["online"] else "offline"
                    _state_authoritative = True
            except Exception:
                pass

            _nap_authoritative = _state_authoritative
            try:
                _ns = _napcat_status() if not _nap_authoritative else {"state": "unknown"}
                _stt = _ns.get("state")
                _phase = _ns.get("phase") or ""
                if _stt == "online":
                    out["online"] = True
                    out["nap_state"] = "online"
                    _nap_authoritative = True
                elif _stt in ("offline", "logged_out", "verify"):
                    out["online"] = False
                    out["nap_state"] = "logged_out" if _stt == "logged_out" else "offline"
                    _nap_authoritative = True
                out["nap_phase"] = _phase
                if _ns.get("uin"):
                    out["uin"] = _ns["uin"]
            except Exception:
                pass

            # _LIVE_FAST：3001 在听 = 已登录（端口探测 0.4s，老机型也够快）
            try:
                if _live.get("ws"):
                    out["online"] = True
                    out["nap_state"] = "online"
                    out["bot"] = 1 if out.get("bot") else 0
                    if _live.get("uin"):
                        out["uin"] = _live["uin"]
                    _nap_authoritative = True
            except Exception:
                pass

            if not _nap_authoritative:
                # NapCat 状态拿不到时才退回旧逻辑
                if _live["online"] is not None:
                    out["online"] = _live["online"]
                if _live["online"] is not None:
                    out["nap_state"] = "online" if _live["online"] else "offline"
            if not out.get("uin") and _live["uin"]:
                out["uin"] = _live["uin"]
            _st = _fast_status()
            out["ports"] = _st["ports"]
            # 协议端是否在跑：6099（NapCat WebUI）或 3001（OneBot）在听就算
            try:
                _ps = _st.get("ports") or []
                out["proot"] = 1 if ("6099" in _ps or "3001" in _ps) else 0
            except Exception:
                out["proot"] = 0
            out["bot"] = _st["bot"]
            # 系统通道（通知收 + 无障碍发）状态
            try:
                with open(_HOME_ROOT + "/aibot/qq_sys_status.json",
                          "r", encoding="utf-8") as _fh:
                    _ss = _json.load(_fh)
                out["sys"] = {
                    "enabled": bool(_ss.get("enabled")),
                    "recv": int(_ss.get("recv_count") or 0),
                    "send": int(_ss.get("send_count") or 0),
                    "last_recv_ts": int(_ss.get("last_recv_ts") or 0),
                    "last_recv_from": _ss.get("last_recv_from") or "",
                    "last_recv_text": _ss.get("last_recv_text") or "",
                    "last_send_ok": _ss.get("last_send_ok"),
                    "last_error": _ss.get("last_error") or "",
                }
            except Exception:
                out["sys"] = {"enabled": False}
            # 保留上面按端口算出来的 proot，_fast_status 的那个经常是 0
            if not out.get("proot"):
                out["proot"] = _st.get("proot") or 0
            try:
                with open(MODE_FILE, "r", encoding="utf-8") as f:
                    out["mode"] = f.read().strip()
                # 深度抓图关着时，模式文件里即使写着 r18 也不生效
                try:
                    if not _cfg_read().get("r18_prefetch"):
                        out["mode"] = "normal"
                except Exception:
                    pass
            except Exception:
                pass
            try:
                import os as _os
                try:
                    _c = _cfg_read()
                    out["r18_prefetch"] = bool(_c.get("r18_prefetch"))
                    out["r18_uids"] = len(_c.get("r18_allowed_uids") or [])
                    out["r18_groups"] = len(_c.get("r18_allowed_groups") or [])
                except Exception:
                    out["r18_prefetch"] = False
                try:
                    _rs = "/sdcard/Pictures/大肥鱼图库/rotate_state.json"
                    if _os.path.isfile(_rs):
                        import json as _j2
                        _rst = _j2.load(open(_rs, encoding="utf-8"))
                        out["rotate_last"] = int(_rst.get("last") or 0)
                        out["rotate_total"] = int(_rst.get("total") or 0)
                        out["rotate_removed"] = _rst.get("removed") or {}
                except Exception:
                    pass
                try:
                    _nap = _napcat_status()
                    _ns = _nap.get("state") or "unknown"
                    if _ns == "unknown" and out.get("online"):
                        _ns = "online"
                    out["nap_state"] = _ns
                    out["nap_phase"] = _nap.get("phase") or ""
                    if _nap["uin"]:
                        out["uin"] = _nap["uin"]
                except Exception:
                    # 拿不到 NapCat WebUI token 时不要报 unknown：
                    # 只要 3001 在听并且有 onebot 配置，就是已登录
                    out["nap_state"] = "online" if out.get("online") else "unknown"
                    out["nap_phase"] = ""
                try:
                    out["qr_mtime"] = int(_os.path.getmtime(_qr_path()))
                except Exception:
                    out["qr_mtime"] = 0
            except Exception:
                pass
            # P0：掉线/需扫码状态（读 Java 写的 need_qr.flag）+ 远程二维码地址。
            # qr_url 只在二维码新鲜（mtime ≤150 秒）时给，前端据此显示大图。
            try:
                _nq = _need_qr_info()
                out["need_qr"] = bool(_nq.get("need_qr"))
                out["need_qr_age"] = int(_nq.get("need_qr_age") or -1)
                out["need_qr_ts"] = int(_nq.get("need_qr_ts") or 0)
                # flag 还没写进磁盘时用 nap_state 兜底（logged_out = 登录失效等扫码）
                if not out["need_qr"] and out.get("nap_state") in (
                        "logged_out", "waiting_qrcode", "generating_qrcode"):
                    out["need_qr"] = True
                if out["need_qr"]:
                    out["qr_url"] = "/api/qq/qr?token=" + urllib.parse.quote(
                        TOKEN or "", safe="")
                _nfresh, _npath, _nage = _qr_fresh(150)
                out["qr_fresh"] = bool(_nfresh)
                out["qr_file_age"] = int(_nage)
                if _nfresh and not out["need_qr"]:
                    out["qr_url"] = "/api/qq/qr?token=" + urllib.parse.quote(
                        TOKEN or "", safe="")
            except Exception:
                pass
            # 从 napcat 日志里捞最新的二维码解码 URL（PNG 没生成时也能用）
            try:
                _log = ("/data/data/com.astrbot.astrbot_android/files/usr/var/lib/"
                        "proot-distro/installed-rootfs/ubuntu/root/napcat_run.log")
                with open(_log, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()[-400:]
                for ln in reversed(lines):
                    if "二维码解码URL" in ln:
                        out["qr_url"] = ln.split("URL:", 1)[-1].strip()
                        break
            except Exception:
                pass
            data = _json.dumps(out).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/qq/qr":
            # P0 远程二维码：返回当前二维码 PNG；文件不存在或 mtime 超过 150 秒 → 404 JSON。
            # 鉴权与其它 API 一致（本机回环免 token，远程必须带 token）。
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            _ok, _p, _age = _qr_fresh(150)
            _raw = b""
            if _ok:
                try:
                    with open(_p, "rb") as _f:
                        _raw = _f.read()
                except Exception:
                    _raw = b""
            if not _raw:
                self._json_status({"ok": False, "error": "no_fresh_qr"}, 404)
                return
            _big = _png_upscale(_raw, 4) or _raw
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(_big)))
            self.end_headers()
            try:
                self.wfile.write(_big)
            except Exception:
                pass
            return
        if path == "/panel":
            self._html(PANEL.replace("__TOKEN__", self._token_for_page()))
            return
        if path.startswith("/assets/"):
            import os as _os
            name = _os.path.basename(path)
            fpath = _HOME_ROOT + "/aibot/assets/" + name
            # 原图放 /sdcard/Download/welcome.gif 就优先用它（真·动图）
            if name.endswith(".gif"):
                for cand in ("/sdcard/Download/welcome.gif",
                             "/sdcard/Pictures/welcome.gif",
                             _HOME_ROOT + "/aibot/assets/welcome.gif"):
                    if _os.path.isfile(cand):
                        fpath = cand
                        break
            if not _os.path.isfile(fpath):
                self.send_response(404)
                self.end_headers()
                return
            ctype = "image/webp" if name.endswith(".webp") else (
                "image/gif" if name.endswith(".gif") else (
                "image/png" if name.endswith(".png") else "application/octet-stream"))
            with open(fpath, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "max-age=86400")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/config" and self.command == "GET":
            # 控制台「接入」卡片读这个。以前没有 GET，请求落到面板 HTML，
            # 前端 JSON 解析失败 -> 永远显示「接入 读不到」。
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            cfg = _cfg_read() or {}
            key = str(cfg.get("api_key") or "")
            hint = (key[:5] + "****" + key[-4:]) if len(key) > 12 else ("已配置" if key else "")
            self._json({
                "model": cfg.get("model") or "",
                "base_url": cfg.get("base_url") or "",
                "key_set": bool(key and not key.startswith("sk-test")),
                "key_hint": hint,
                "max_steps": cfg.get("max_steps") or "",
                "max_tokens": cfg.get("max_tokens") or "",
            })
            return

        if path in ("/app", "/app/"):
            _cfg_ui = _cfg_read()
            _bili = str(_cfg_ui.get("bili_url") or "https://space.bilibili.com/")
            _fem = str(_cfg_ui.get("feedback_email") or "you@example.com")
            _page = (APP2.replace("__TOKEN__", self._token_for_page())
                          .replace("__BILI_URL__", _bili)
                          .replace("__FB_EMAIL__", _fem))
            self._html(_page)
            return
        if path == "/qr":
            html = _qr_page()
            if not self._authorized():
                html = html.replace(TOKEN, "")   # 未鉴权远程不给扫码页塞 token
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/qr_url":
            # 二维码 URL 等于登录凭据：必须鉴权（本机回环免 token，远程要 token）
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            _waited = _qr_wait_seconds()
            import json as _j
            u, age, _online = _qr_sync()
            _gen = bool(_waited >= 0 and _waited < 150 and not u)
            body = _j.dumps({"url": u, "age": age, "online": _online,
                             "generating": _gen, "waited": _waited},
                            ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/qr.png":
            # 登录二维码同样属于敏感信息：远程必须带 token
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            # 本机直接读 NapCat 缓存，1 位灰度 PNG 放大 4 倍再返回（无需外部服务）
            # 加缓存：二维码没换就不重复放大/编码（MI 6 上这一步很吃 CPU，
            # 以前控制台每次轮询都重算一遍，扫码页面就会明显卡）
            import os as _os
            p = _qr_path()
            try:
                st = _os.stat(p)
                key = (p, int(st.st_mtime), int(st.st_size))
            except Exception:
                key = None
            if key is not None and _QR_PNG_CACHE.get("key") == key:
                big = _QR_PNG_CACHE.get("data") or b""
                if big:
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(big)))
                    self.end_headers()
                    self.wfile.write(big)
                    return
            try:
                raw = open(p, "rb").read()
            except Exception:
                raw = b""
            if not raw:
                self.send_response(404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                body = "还没有二维码".encode("utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            big = _png_upscale(raw, 4) or raw
            try:
                if key is not None:
                    _QR_PNG_CACHE["key"] = key
                    _QR_PNG_CACHE["data"] = big
            except Exception:
                pass
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(big)))
            self.end_headers()
            self.wfile.write(big)
            return

        # ---------- 共享文件夹（files/Shared）：浏览 / 下载 / 配额 ----------
        if path == "/api/files/list":
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                _fq = urllib.parse.parse_qs(
                    urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                sub = str((_fq.get("sub") or [""])[0] or "")
                self._json(_files_list(sub))
            except Exception as e:
                self._json({"ok": False, "code": "io_error",
                            "error": str(e)[:200], "files": [], "dirs": []})
            return

        if path == "/api/files/quota":
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                _q, _m = _files_limits()
                out = _sf.quota(_q)
                out["ok"] = True
                out["max_file_bytes"] = _m
                out["min_quota_bytes"] = FILES_QUOTA_MIN
                out["max_quota_bytes"] = FILES_QUOTA_MAX
                self._json(out)
            except Exception as e:
                self._json({"ok": False, "code": "io_error",
                            "error": str(e)[:200]})
            return

        if path == "/api/files/raw":
            # 原始字节下载：GET /api/files/raw?path=<相对路径>&token=...
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                _fq = urllib.parse.parse_qs(
                    urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                rel = str((_fq.get("path") or [""])[0] or "")
                out = _sf.read_file(rel)
                if isinstance(out, tuple) and len(out) == 2:
                    data, mime = out
                    self._file_download(data, mime, os.path.basename(rel))
                else:
                    err = out if isinstance(out, dict) else {"ok": False,
                                                            "code": "io_error",
                                                            "error": "读取失败"}
                    self._json_status(err, _files_raw_status(err.get("code")))
            except Exception as e:
                self._json_status({"ok": False, "code": "io_error",
                                   "error": str(e)[:200]}, 500)
            return

        if path == "/api/version":
            self._json(_update_info())
            return

        if path == "/api/tasks":
            cfg = _cfg_read()
            st = cfg.get("task_state") or {}
            return self._json({"tasks": cfg.get("tasks") or [],
                               "state": st,
                               "owner": cfg.get("owner_uid") or 0})

        if path == "/api/skills":
            # 技能列表（插件库页）：读 aibot/skills/*.skill.json + skills_data/_state.json
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                import skills as _sk
                rt = _sk.SkillRuntime()
                self._json({"ok": True, "skills": rt.list_skills()})
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200], "skills": []})
            return

        if path == "/api/framework_panel":
            # 框架面板探测：state.port LISTEN + 根路径 HTML
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                import urllib.parse as _up
                _pq = _up.parse_qs(_up.urlparse(self.path).query,
                                   keep_blank_values=True)
                import plugin_ui as _pui
                _refresh = str((_pq.get("refresh") or [""])[0] or "").lower()
                self._json(_pui.panel(
                    str((_pq.get("framework") or [""])[0] or ""),
                    refresh=_refresh in ("1", "true", "yes")))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/framework_auth":
            # 面板免登录：AstrBot 签 7 天 dashboard JWT
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                import urllib.parse as _up
                _aq = _up.parse_qs(_up.urlparse(self.path).query,
                                   keep_blank_values=True)
                import framework_auth as _fa
                self._json(_fa.get(str((_aq.get("framework") or [""])[0] or "")))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/plugin_ui":            # 插件自带控制台发现：AstrBot pages/views + 额外监听端口
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                import urllib.parse as _up
                _pq = _up.parse_qs(_up.urlparse(self.path).query,
                                   keep_blank_values=True)
                import plugin_ui as _pui
                self._json(_pui.get(str((_pq.get("framework") or [""])[0] or "")))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/plugin_share":         # 可共享能力预检：扫描 AstrBot 已装插件的命令注册
            #   ?framework=astrbot（暂只支持 AstrBot）&refresh=1 强制重扫
            #   返回 {"ok":true,"framework":"astrbot",
            #         "plugins":{"<plugin_dir_name>":{"shareable":bool,"commands":N}},
            #         "scanned_at":ts}
            #   扫描结果由 market_astrbot.share_scan 缓存（files/aibot/plugin_share.json，TTL 60s）
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                import urllib.parse as _up
                _qq = _up.parse_qs(_up.urlparse(self.path).query,
                                   keep_blank_values=True)
                import market_astrbot as _mk
                _refresh = str((_qq.get("refresh") or [""])[0] or "").lower()
                self._json(_mk.share_scan(
                    str((_qq.get("framework") or ["astrbot"])[0] or "astrbot"),
                    force=_refresh in ("1", "true", "yes")))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path in ("/api/market/astrbot/list", "/api/market/astrbot/detail",
                    "/api/market/astrbot/installed"):            # AstrBot 插件市场（宿主端代理，逻辑见 market_astrbot.py）：
            #   list      ?q=&page=&page_size=  搜索/分页（索引 30 分钟缓存）
            #   detail    ?market_id=...        单个插件详情
            #   installed                       已装插件（读 AstrBot data/plugins）
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            _mq = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query,
                                        keep_blank_values=True)

            def _mint(_name, _default):
                try:
                    return int((_mq.get(_name) or [_default])[0] or _default)
                except Exception:
                    return _default

            try:
                import market_astrbot as _mk
                if path == "/api/market/astrbot/list":
                    self._json(_mk.search(
                        q=str((_mq.get("q") or [""])[0] or ""),
                        page=_mint("page", 1),
                        page_size=_mint("page_size", 30)))
                elif path == "/api/market/astrbot/detail":
                    self._json(_mk.detail(
                        str((_mq.get("market_id") or [""])[0] or "")))
                else:
                    self._json(_mk.installed())
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path in ("/api/market/koishi/list", "/api/market/koishi/installed",
                    "/api/market/koishi/status"):
            # Koishi 插件市场（宿主端索引/搜索/记录，逻辑见 market_koishi.py）：
            #   list      ?q=&page=&page_size=  本地过滤+分页（索引 6 小时缓存，
            #                                    · >200MB 的插件带 blocked/reason）
            #   installed                       安装记录 + ext/node_modules 存在性
            #   status                          索引条数/是否缓存/抓取时间（不联网）
            # 真正的 npm 安装由 Java 桥执行，成功后调 POST /record 落记录。
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            _kq = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query,
                                        keep_blank_values=True)

            def _kint(_name, _default):
                try:
                    return int((_kq.get(_name) or [_default])[0] or _default)
                except Exception:
                    return _default

            try:
                import market_koishi as _mk
                if path == "/api/market/koishi/list":
                    self._json(_mk.search(
                        q=str((_kq.get("q") or [""])[0] or ""),
                        page=_kint("page", 1),
                        page_size=_kint("page_size", 20)))
                elif path == "/api/market/koishi/installed":
                    self._json(_mk.installed())
                else:
                    self._json(_mk.status())
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/cap/registry":
            # 能力注册表（能力桥协议第 3 节）：谁注册了什么能力、端点、是否 stale
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                import capability as _cap
                rt = _cap.get_runtime()
                self._json({"ok": True, "caps": rt.list_caps(),
                            "frameworks": rt.registry_info()})
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200], "caps": []})
            return

        if path == "/api/caps/config":
            # 能力共享总开关（GET）：enabled / priority / timeout
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                import capability as _cap
                view = _cap.caps_config_view(_cfg_read())
                self._json({"ok": True, "enabled": view["enabled"],
                            "priority": view["priority"],
                            "timeout": view["timeout"]})
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/broker/status":
            # 插件中间人状态（GET）：总开关 / 链 / 各节点健康度、熔断、最近结果
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            try:
                import plugin_broker as _pb
                st = _pb.status()
                out = {"ok": True}
                if isinstance(st, dict):
                    out.update(st)
                self._json(out)
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200],
                            "enabled": False, "chain": [], "nodes": []})
            return

        if path == "/api/backups":
            if not self._guard_dangerous():
                return
            self._json({"backups": _list_backups(), "snapshots": _snapshot_list(), "local": VERSION})
            return

        if path == "/api/persona":
            cfg = _cfg_read()
            _pm = str(cfg.get("model") or "deepseek-chat")
            self._json({"persona": str(cfg.get("persona") or ""),
                        "default": DEFAULT_PERSONA,
                        "model": _pm,
                        "context_tokens": _persona_ctx_tokens(_pm),
                        "persona_limit": _persona_limit_chars(_pm)})
            return


        if path == "/api/settings":
            cfg = _cfg_read()
            _mode_val = "normal"
            try:
                with open(MODE_FILE, "r", encoding="utf-8") as _mf:
                    _m = _mf.read().strip().lower()
                _mode_val = "normal" if _m == "normal" else "r18"
            except Exception:
                pass
            self._json({
                "mode": _mode_val,
                "r18_prefetch": bool(cfg.get("r18_prefetch")),
                "r18_allowed_uids": list(cfg.get("r18_allowed_uids") or []),
                "r18_allowed_groups": list(cfg.get("r18_allowed_groups") or []),
                "rotate_enabled": bool(cfg.get("rotate_enabled", True)),
                "rotate_hours": int(cfg.get("rotate_hours") or 24),
                "rotate_count": int(cfg.get("rotate_count") or 40),
                "allowed_groups": list(cfg.get("allowed_groups") or []),
                "safe_groups": list(cfg.get("safe_groups") or []),
                "bot_mode": _bot_mode_read(),
                "tts_server_url": str(cfg.get("tts_server_url") or ""),
                "voice_mode": bool(cfg.get("voice_mode")),
            })
            return


        if path == "/api/stability":
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            self._json({"ok": True,
                        "lines": _tail(_HOME_ROOT + "/aibot/stability.log", 200)})
            return

        if path == "/api/login_state":
            try:
                self._json({"ok": True, "state": _login_state()})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return

        if path == "/api/models":
            _q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            _base = (_q.get("base_url") or [""])[0]
            _key = (_q.get("api_key") or [""])[0]
            if not _base or not _key:
                _cfg0 = _cfg_read()
                _base = _base or str(_cfg0.get("base_url") or "")
                _key = _key or str(_cfg0.get("api_key") or "")
            ok, detail = _models_probe(_base, _key)
            self._json({"ok": ok, "detail": detail})
            return

        if path == "/api/model":
            _st = _model_status()
            try:
                import json as _jj
                _scfg = _cfg_read() or {}
                _saved_steps = int(_scfg.get("max_steps") or 0)
                _saved_tokens = int(_scfg.get("max_tokens") or 0)
                _applied = {}
                try:
                    with open(_HOME_ROOT + "/aibot/qq_state.json", encoding="utf-8") as _qf:
                        _applied = _jj.load(_qf) or {}
                except Exception:
                    _applied = {}
                _run_steps = int(_applied.get("applied_max_steps") or 0)
                _run_tokens = int(_applied.get("applied_max_tokens") or 0)
                _st["running_max_steps"] = _run_steps or _st.get("max_steps")
                _st["running_max_tokens"] = _run_tokens or _st.get("max_tokens")
                if _saved_steps:
                    _st["max_steps"] = _saved_steps
                if _saved_tokens:
                    _st["max_tokens"] = _saved_tokens
                _st["restart_required"] = bool(
                    (_saved_steps and _run_steps and _saved_steps != _run_steps)
                    or (_saved_tokens and _run_tokens and _saved_tokens != _run_tokens))
            except Exception:
                pass
            try:
                import json as _j
                with open(_HOME_ROOT + "/aibot/config.json", "r", encoding="utf-8") as _f:
                    _cfg = _j.load(_f)
                _k = (_cfg.get("api_key") or "").strip()
                _st["configured"] = bool(_k)
                _st["key_hint"] = ("" if not _k
                                   else (_k[:6] + "…" + _k[-4:] if len(_k) > 12 else "已设置"))
            except Exception:
                _st["configured"] = False
            try:
                _st["model_chain"] = _model_chain_summary()
            except Exception:
                pass
            self._json(_st)
            return

        if path == "/api/gallery":
            self._json(_gallery_stats())
            return

        if path == "/api/log":
            if not self._guard_dangerous():
                return
            _q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            n = 60
            try:
                n = max(10, min(400, int((_q.get("lines") or ["60"])[0])))
            except Exception:
                pass
            self._json({"lines": _tail(_HOME_ROOT + "/aibot/qq_bot.log", n)})
            return

        if path == "/api/control":
            if not self._authorized():
                self.send_response(401)
                self.end_headers()
                return
            params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            out = _act(params.get("action", [""])[0], params.get("value", [""])[0])
            data = out.encode("utf-8", "replace")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        # default: agent chat page
        self._html(self._page_for())

    def _page_for(self):
        """默认聊天页 HTML：只对本机/已鉴权请求注入 token。

        远程未带 token 时注入空串（页面照常打开但 API 全部 401），
        避免"GET / 白送 token"。
        """
        return PAGE.replace("__TOKEN__", self._token_for_page())

    def _token_for_page(self):
        """页面里嵌入的 token：只给本机/已带正确 token 的请求，否则空串。"""
        try:
            return TOKEN if self._authorized() else ""
        except Exception:
            return ""


    # ---------- 流式聊天 ----------
    def _sse_start(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _sse(self, event, obj):
        try:
            payload = "event: %s\ndata: %s\n\n" % (
                event, json.dumps(obj, ensure_ascii=False))
            self.wfile.write(payload.encode("utf-8"))
            self.wfile.flush()
        except Exception:
            pass

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if not (path == "/api" or path.startswith("/api/")):
            self.send_response(404)
            self.end_headers()
            return
        if not self._authorized():
            self.send_response(401)
            self.end_headers()
            return
        if path == "/api/qq_send" and self.command == "POST":
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception:
                body = {}
            to = str(body.get("to") or "").strip()
            title = str(body.get("title") or "").strip()
            text = str(body.get("text") or "").strip()
            if not to or not text:
                self._json({"ok": False, "err": "need to/text"})
                return
            try:
                out = _qq_send_via_ui(to, title, text)
                self._json({"ok": True, "out": out[-800:]})
            except Exception as e:
                self._json({"ok": False, "err": str(e)[:200]})
            return
        if path == "/api/a11y_send" and self.command == "POST":
            # 无障碍兜底发送：POST /api/a11y_send?to=<uin或昵称>&text=<文本>
            # 也兼容 JSON body {"to":..,"text":..}；最多等 3 秒，超时就返回超时。
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query,
                                      keep_blank_values=True)
            to = str((q.get("to") or [""])[0] or "").strip()
            text = str((q.get("text") or [""])[0] or "")
            if not to or not text.strip():
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except Exception:
                    n = 0
                if 0 < n <= 65536:
                    try:
                        body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                        if isinstance(body, dict):
                            to = str(body.get("to") or to).strip()
                            text = str(body.get("text") or text)
                    except Exception:
                        pass
            if not to or not text.strip():
                self._json({"ok": False, "err": "need to/text"})
                return
            if len(text) > 500:
                self._json({"ok": False,
                            "err": "文本过长（最多 500 字，当前 %d 字）" % len(text)})
                return
            try:
                import a11y_backend as _ab
            except Exception as e:
                self._json({"ok": False, "err": "a11y 模块不可用: %s" % str(e)[:120]})
                return
            import threading as _th
            box = {}

            def _a11y_run():
                try:
                    box["ok"], box["err"] = _ab.send(to, text)
                except Exception as e:
                    box["ok"], box["err"] = False, str(e)[:200]

            _t = _th.Thread(target=_a11y_run, daemon=True)
            _t.start()
            _t.join(3.0)
            if _t.is_alive():
                self._json({"ok": False,
                            "err": "发送超时（>3 秒），无障碍操作可能仍在后台进行"})
            else:
                self._json({"ok": bool(box.get("ok")),
                            "err": str(box.get("err") or "")})
            return
        if path == "/api/hot" and self.command == "POST":
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            url = str(body.get("url") or "").strip()
            if not url:
                self._json({"ok": False, "error": "缺 url"})
                return
            self._json(_hot_apply(url, str(body.get("sha256") or "")))
            return

        if path == "/api/hot_github" and self.command == "POST":
            # 一键：从仓库拉最新 aibot 覆盖（不用手动准备 zip）
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception:
                body = {}
            branch = str(body.get("branch") or "main").strip()
            url = ("https://codeload.github.com/Yehua-1145/Arkstar-Host/"
                   "zip/refs/heads/%s" % branch)
            self._json(_hot_apply(url))
            return

        if path == "/api/channels":
            try:
                import channels as _ch
                _cfg = _cfg_read()
                self._json({
                    "ok": True,
                    "channels": _ch.statuses(_cfg.get("channels") or {}),
                    "available": _ch.available(),
                    "reserved": _ch.reserved(),
                })
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return

        if path == "/api/market/astrbot/install":
            # 安装市场插件：{market_id, ignore_version_check}；同步长请求（最长 180s）
            body = self._read_json()
            try:
                import market_astrbot as _mk
                self._json(_mk.install(
                    str(body.get("market_id") or ""),
                    body.get("ignore_version_check", False)))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/market/astrbot/uninstall":
            # 卸载插件：{plugin_id}（AstrBot metadata 的 name）
            body = self._read_json()
            try:
                import market_astrbot as _mk
                self._json(_mk.uninstall(str(body.get("plugin_id") or "")))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/market/koishi/record":
            # 记录 Koishi 市场插件安装/卸载（真正的 npm 安装由 Java 桥先做完）：
            #   {pkg, version, action:"install|uninstall"}
            # install: 写 data/market_koishi.json + 合并 arkstar.json 的
            #          plugins.extra（读-改-写，保留其它键，按 pkg 去重）
            # uninstall: 删记录 + 从 plugins.extra 移除该 pkg（幂等）
            body = self._read_json()
            try:
                import market_koishi as _mk
                action = str(body.get("action") or "install").strip().lower()
                pkg = str(body.get("pkg") or body.get("name") or "")
                if action == "install":
                    self._json(_mk.record_install(
                        pkg, str(body.get("version") or ""),
                        body.get("size_bytes")))
                elif action == "uninstall":
                    self._json(_mk.record_uninstall(pkg))
                else:
                    self._json({"ok": False, "code": "bad_request",
                                "error": "action 只能是 install 或 uninstall"})
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/alert_email":
            # 邮件告警配置（GET 读，POST 存）
            try:
                import alerts as _alerts
            except Exception as e:
                self._json({"ok": False, "error": "alerts 模块不可用: %s" % e})
                return
            if self.command == "POST":
                import json as _j
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
                except Exception as e:
                    self._json({"ok": False, "error": "解析失败: %s" % e})
                    return
                cfg = _cfg_read()
                cur = dict(cfg.get("alert_email") or {})
                for k in ("enabled", "smtp_host", "smtp_port", "smtp_ssl",
                          "user", "pass", "min_interval", "subject_prefix"):
                    if k in body:
                        cur[k] = body[k]
                if "to" in body:
                    v = body["to"]
                    if isinstance(v, str):
                        v = [x.strip() for x in v.replace(";", ",").split(",") if x.strip()]
                    cur["to"] = v
                cfg["alert_email"] = cur
                try:
                    _cfg_write(cfg)
                except Exception as e:
                    self._json({"ok": False, "error": str(e)})
                    return
                self._json({"ok": True})
                return
            # GET：返回配置，密码打码
            c = _alerts.load_cfg()
            if c.get("pass"):
                c["pass"] = "******"
            self._json({"ok": True, "cfg": c})
            return

        if path == "/api/mail":
            # 邮件通知配置：JSON body 或 query 都收；test=1/true 时实际发一封测试邮件
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query,
                                      keep_blank_values=True)
            body = {}
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except Exception:
                n = 0
            if 0 < n <= 65536:
                try:
                    _b = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                except Exception as e:
                    self._json({"ok": False, "err": "解析失败: %s" % str(e)[:120]})
                    return
                if isinstance(_b, dict):
                    body = _b
            for k in ("enabled", "host", "port", "user", "pass", "to", "tls", "test"):
                if k not in body and q.get(k):
                    body[k] = q[k][0]
            try:
                _mail_save(body)
            except Exception as e:
                self._json({"ok": False, "err": str(e)[:200]})
                return
            if _mail_bool(body.get("test")):
                ok, err = _mail_send_test()
                self._json({"ok": bool(ok), "err": err})
                return
            self._json({"ok": True})
            return

        if path == "/api/official/config" and self.command == "POST":
            # 官方 QQ 机器人配置：{enabled, app_id, client_secret, owner_openids, intents}
            # client_secret 回显是掩码；提交空/****** 表示保持原值不变。
            if not self._guard_dangerous():
                return
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            if not isinstance(body, dict):
                self._json({"ok": False, "error": "body 必须是 JSON 对象"})
                return
            upd = {}
            try:
                if "enabled" in body:
                    upd["enabled"] = bool(body.get("enabled"))
                if "app_id" in body:
                    app_id = str(body.get("app_id") or "").strip()
                    if app_id and not app_id.isdigit():
                        self._json({"ok": False, "error": "AppID 必须是数字"})
                        return
                    upd["app_id"] = app_id
                if "client_secret" in body:
                    secret = str(body.get("client_secret") or "").strip()
                    if secret and secret != "******":
                        if len(secret) < 8:
                            self._json({"ok": False, "error": "ClientSecret 长度不足"})
                            return
                        upd["client_secret"] = secret
                if "owner_openids" in body:
                    owners = body.get("owner_openids")
                    if isinstance(owners, str):
                        owners = [x for x in re.split(r"[,\s]+", owners) if x]
                    elif not isinstance(owners, (list, tuple)):
                        self._json({"ok": False, "error": "owner_openids 必须是数组"})
                        return
                    upd["owner_openids"] = [str(x).strip() for x in owners
                                            if str(x).strip()]
                if "intents" in body:
                    try:
                        intents = int(body.get("intents"))
                    except Exception:
                        self._json({"ok": False, "error": "intents 必须是整数"})
                        return
                    if intents <= 0:
                        self._json({"ok": False, "error": "intents 必须大于 0"})
                        return
                    upd["intents"] = intents
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
                return
            try:
                cfg = dict(_cfg_read())
                sec = cfg.get("official_bot")
                sec = dict(sec) if isinstance(sec, dict) else {}
                sec.update(upd)
                cfg["official_bot"] = sec
                _cfg_write(cfg)
            except Exception as e:
                self._json({"ok": False, "error": "保存失败: %s" % str(e)[:200]})
                return
            view = _official_cfg_view()
            self._json({"ok": True, "cfg": view,
                        "note": "已保存；重启内置机器人（qq_bot）后生效"})
            return

        if path == "/api/alert_test" and self.command == "POST":
            try:
                import alerts as _alerts
                ok, msg = _alerts.send("测试邮件",
                                       "这是一封来自 Arkstar 的测试邮件。\n时间：%s"
                                       % time.strftime("%Y-%m-%d %H:%M:%S"),
                                       key="manual", force=True)
                self._json({"ok": bool(ok), "msg": msg})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)})
            return

        if path == "/api/backup" and self.command == "POST":
            self._json(_snapshot_make())
            return

        if path == "/api/restore" and self.command == "POST":
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception:
                body = {}
            self._json(_snapshot_restore(str(body.get("name") or "")))
            return

        if path == "/api/task_run":
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            tid = str(body.get("id") or "")
            if not tid:
                self._json({"ok": False, "msg": "缺少任务 id"})
                return
            try:
                import json as _j2
                with open(_HOME_ROOT + "/aibot/task_force.json", "w",
                          encoding="utf-8") as f:
                    _j2.dump({"id": tid}, f)
                self._json({"ok": True, "msg": "已排队，20 秒内执行"})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return

        if path == "/api/tasks":
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            tasks = body.get("tasks")
            if not isinstance(tasks, list):
                self._json({"ok": False, "msg": "tasks 必须是数组"})
                return
            clean = []
            for i, t in enumerate(tasks[:20]):
                if not isinstance(t, dict):
                    continue
                typ = "interval" if t.get("type") == "interval" else "daily"
                act = "shell" if t.get("action") == "shell" else "prompt"
                at = str(t.get("at") or "08:00")[:5]
                try:
                    every = max(5, min(int(t.get("every") or 60), 1440))
                except Exception:
                    every = 60
                clean.append({
                    "id": str(t.get("id") or ("t%d" % i)),
                    "on": bool(t.get("on", True)),
                    "type": typ,
                    "at": at,
                    "every": every,
                    "action": act,
                    "is_group": bool(t.get("is_group")),
                    "target": str(t.get("target") or ""),
                    "content": str(t.get("content") or "")[:2000],
                })
            cfg = _cfg_read()
            old_state = cfg.get("task_state") or {}
            now_ts = __import__("time").time()
            new_state = {}
            for t in clean:
                tid = t["id"]
                # 已存在就沿用上次时间；新任务播种为「现在」，避免一保存就触发
                new_state[tid] = old_state.get(tid, now_ts)
            cfg["tasks"] = clean
            cfg["task_state"] = new_state
            try:
                _cfg_write(cfg)
                self._json({"ok": True, "tasks": clean})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return

        if path == "/api/feedback":
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            txt = str(body.get("text") or "").strip()
            if not txt:
                self._json({"ok": False, "error": "内容为空"})
                return
            self._json(_feedback_send(txt))
            return

        if path == "/api/skill/toggle":
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            sid = str(body.get("id") or "").strip()
            enabled = bool(body.get("enabled", True))
            if not sid:
                self._json({"ok": False, "error": "缺少技能 id"})
                return
            try:
                import skills as _sk
                rt = _sk.SkillRuntime()
                if not rt.set_enabled(sid, enabled):
                    self._json({"ok": False, "error": "没有这个技能: %s" % sid})
                    return
                self._json({"ok": True})
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/skill/test":
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            sid = str(body.get("id") or "").strip()
            text = str(body.get("text") or "").strip()
            if not sid or not text:
                self._json({"ok": False, "error": "缺少 id/text"})
                return
            try:
                import skills as _sk
                rt = _sk.SkillRuntime()
                try:
                    owner = int((_cfg_read().get("owner_uid") or 0))
                except Exception:
                    owner = 0
                out = rt.test(sid, text, {"uid": owner, "mtype": "private",
                                          "group_id": None, "role": "owner"})
                self._json(out)
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200], "reply": ""})
            return

        if path == "/api/skill/test_event":
            # 事件技能调试（dry-run：不写存储、不发真实 http、不真的发消息）
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e,
                            "messages": []})
                return
            sid = str(body.get("id") or "").strip()
            kind = str(body.get("kind") or "").strip()
            ev_ctx = body.get("ctx")
            if not sid or not kind:
                self._json({"ok": False, "error": "缺少 id/kind", "messages": []})
                return
            if not isinstance(ev_ctx, dict):
                ev_ctx = {}
            try:
                import skills as _sk
                rt = _sk.SkillRuntime()
                try:
                    owner = int((_cfg_read().get("owner_uid") or 0))
                except Exception:
                    owner = 0
                ev = {}
                for key in ("group_id", "user_id", "user_name", "operator_id",
                            "target_id", "message_id", "text"):
                    if key in ev_ctx:
                        ev[key] = ev_ctx.get(key)
                ev.setdefault("time", time.strftime("%Y-%m-%d %H:%M:%S"))
                out = rt.test_event(sid, kind, {
                    "event": ev,
                    "group_id": ev.get("group_id"),
                    "uid": ev.get("user_id") or owner,
                    "role": "owner",
                })
                self._json(out)
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200],
                            "messages": [], "reply": ""})
            return

        if path == "/api/agent/chat":
            # 轻量 Agent 接口：给各框架插件（Koishi/NoneBot2…）做 AI 聊天用。
            # 复用 qq_bot.agent_reply（技能→broker→能力路由→宿主模型），不发 QQ 消息。
            # exp.4：能力路由只处理命令消息（caps.dispatch_prefixes，默认 "/" 开头），
            # 普通聊天跳过 dispatch 直接走宿主的技能/模型；门禁在 agent_reply 里。
            if not self._guard_dangerous():
                return
            import json as _j
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except Exception:
                n = 0
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "reply": "", "handled_by": "none",
                            "via": "", "error": "解析失败: %s" % e})
                return
            if not isinstance(body, dict):
                self._json({"ok": False, "reply": "", "handled_by": "none",
                            "via": "", "error": "请求体必须是 JSON 对象"})
                return
            try:
                timeout = int(body.get("timeout") or 60)
            except Exception:
                timeout = 60
            timeout = max(5, min(timeout, 300))
            try:
                import qq_bot as _qb
            except Exception as e:
                self._json({"ok": False, "reply": "", "handled_by": "none",
                            "via": "", "error": "宿主 Agent 不可用: %s" % str(e)[:160]})
                return
            sender = body.get("sender")
            try:
                out = _qb.agent_reply(body.get("text"), {
                    "user_id": body.get("user_id"),
                    "group_id": body.get("group_id"),
                    "is_group": bool(body.get("is_group")),
                    "at_me": bool(body.get("at_me")),
                    "sender": sender if isinstance(sender, dict) else {},
                    "platform": str(body.get("platform") or ""),
                }, timeout=timeout)
            except Exception as e:
                # 绝不把异常抛给框架适配器：结构化失败
                self._json({"ok": False, "reply": "", "handled_by": "none",
                            "via": "", "error": "agent 异常: %s" % str(e)[:160]})
                return
            self._json(out)
            return

        if path == "/api/persona":
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            text = str(body.get("persona") or "").strip()
            if len(text) > 4000:
                self._json({"ok": False, "error": "太长了（上限 4000 字）"})
                return
            cfg = _cfg_read()
            cfg["persona"] = text
            try:
                _cfg_write(cfg)
                try:
                    agent.reload_config()
                except Exception:
                    pass
                self._json({"ok": True, "persona": text})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return

        if path == "/api/settings":
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            cfg = _cfg_read()
            _mode_extra = {}
            if "mode" in body:
                _mv = str(body.get("mode") or "").strip().lower()
                if _mv in ("normal", "r18", "j", "e", "auto"):
                    try:
                        with open(MODE_FILE, "w", encoding="utf-8") as _mf:
                            _mf.write("r18" if _mv in ("r18", "j", "e", "auto") else "normal")
                    except Exception as e:
                        self._json({"ok": False, "error": str(e)})
                        return
            if "bot_mode" in body:
                try:
                    _old_mode = _bot_mode_read()
                    _mv = _bot_mode_write(body.get("bot_mode"))
                    cfg["bot_mode"] = _mv
                    _changed = (_old_mode != _mv)
                    _mode_extra = {"bot_mode": _mv, "bot_mode_changed": _changed}
                    if _changed:
                        # 模式真正变化才触发：默认值/同值重设都不重启框架
                        _running = _mode_running_frameworks()
                        _mode_log("MODE switch %s<-%s restart frameworks: %s"
                                  % (_mv, _old_mode, _running))
                        _ts = _mode_switch_request(_old_mode, _mv)
                        _mode_extra["bot_mode_switch_ts"] = _ts
                        _mode_extra["bot_mode_switch_frameworks"] = _running
                        if _mv != "builtin":
                            # framework（含旧值 astrbot）：立刻停掉内置机器人，避免双回复
                            _restart_qq_bot_process()
                except Exception as e:
                    self._json({"ok": False, "error": "写 bot_mode 失败: %s" % e})
                    return
            if "r18_prefetch" in body:
                cfg["r18_prefetch"] = bool(body["r18_prefetch"])
                # 关闭时立刻把模式降回 normal，避免界面显示 r18 但其实不可用
                if not cfg["r18_prefetch"]:
                    try:
                        with open(MODE_FILE, "w", encoding="utf-8") as _mf:
                            _mf.write("normal")
                    except Exception:
                        pass
            if "r18_allowed_uids" in body:
                raw = body["r18_allowed_uids"]
                uids = []
                for x in (raw if isinstance(raw, list) else str(raw).replace("，", ",").split(",")):
                    t = str(x).strip()
                    if t.isdigit():
                        uids.append(int(t))
                cfg["r18_allowed_uids"] = uids
            if "r18_allowed_groups" in body:
                raw = body["r18_allowed_groups"]
                gids = []
                for x in (raw if isinstance(raw, list) else str(raw).replace("，", ",").split(",")):
                    t = str(x).strip()
                    if t.isdigit():
                        gids.append(int(t))
                cfg["r18_allowed_groups"] = gids
            for key in ("allowed_groups", "safe_groups"):
                if key in body:
                    raw = body[key]
                    vals = []
                    for x in (raw if isinstance(raw, list) else
                              str(raw).replace("，", ",").replace("\n", ",")
                              .replace(" ", ",").split(",")):
                        t = str(x).strip()
                        if t.isdigit():
                            vals.append(int(t))
                    cfg[key] = vals
            if "rotate_enabled" in body:
                cfg["rotate_enabled"] = bool(body["rotate_enabled"])
            if "rotate_hours" in body:
                cfg["rotate_hours"] = max(1, int(body["rotate_hours"]))
            if "rotate_count" in body:
                cfg["rotate_count"] = max(0, int(body["rotate_count"]))
            if "voice_mode" in body:
                cfg["voice_mode"] = bool(body["voice_mode"])
            if "tts_server_url" in body:
                _tu = str(body["tts_server_url"] or "").strip().rstrip("/")
                if _tu and not re.match(r"^https?://[^\s/]+", _tu):
                    self._json({"ok": False, "error": "TTS 地址需以 http:// 或 https:// 开头"})
                    return
                cfg["tts_server_url"] = _tu
            try:
                _cfg_write(cfg)
                _resp = {"ok": True, "r18_prefetch": bool(cfg.get("r18_prefetch")),
                         "voice_mode": bool(cfg.get("voice_mode")),
                         "tts_server_url": str(cfg.get("tts_server_url") or "")}
                _resp.update(_mode_extra)
                self._json(_resp)
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return

        if path == "/api/relogin" and self.command == "POST":
            try:
                steps = _relogin_clean()
                self._json({"ok": True, "steps": steps, "state": _login_state()})
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:300]})
            return

        if path == "/api/model_test" and self.command == "POST":
            # 用当前配置发一句最短请求，验证地址/Key/模型是否真的可用
            try:
                import agent as _ag
                import time as _t
                t0 = _t.time()
                msg = _ag.stream_chat(
                    [{"role": "user", "content": "回复两个字：可用"}],
                    max_tokens=16, timeout=40, use_tools=False)
                cost = int((_t.time() - t0) * 1000)
                text = (msg or {}).get("content") or ""
                self._json({"ok": bool(text.strip()),
                            "ms": cost,
                            "model": getattr(_ag, "MODEL", ""),
                            "reply": text[:80],
                            "reasoning_len": (msg or {}).get("_reasoning_len", 0)})
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:300]})
            return

        if path == "/api/model" and self.command == "POST":
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            cfg = _cfg_read()
            changed = []
            if "model" in body:
                m = str(body["model"] or "").strip()
                if m:
                    cfg["model"] = m
                    changed.append("model")
            if "base_url" in body:
                u = str(body["base_url"] or "").strip()
                if u:
                    cfg["base_url"] = u
                    changed.append("base_url")
            if "api_key" in body:
                k = str(body["api_key"] or "").strip()
                if k and k != "******":
                    cfg["api_key"] = k
                    changed.append("api_key")
            for key, lo, hi in (("max_tokens", 200, 8000), ("max_steps", 2, 20)):
                if key in body:
                    try:
                        cfg[key] = max(lo, min(hi, int(body[key])))
                        changed.append(key)
                    except Exception:
                        pass
            if "models" in body:
                v = body["models"]
                if isinstance(v, str):
                    v = [x.strip() for x in v.replace("，", ",").split(",") if x.strip()]
                chain = []
                for it in (v or []):
                    if isinstance(it, dict) and it.get("model"):
                        chain.append({"model": str(it["model"]).strip()})
                    elif isinstance(it, str) and it.strip():
                        chain.append({"model": it.strip()})
                if chain:
                    cfg["models"] = chain
                    changed.append("models")
            if not changed:
                self._json({"ok": False, "error": "没有可保存的字段"})
                return
            try:
                _cfg_write(cfg)
            except Exception as e:
                self._json({"ok": False, "error": "写入失败: %s" % e})
                return
            _need = [c for c in changed
                     if c in ("model", "base_url", "api_key", "max_steps",
                              "max_tokens", "models")]
            _note = "已保存"
            if _need:
                _killed = _restart_qq_bot_process()
                _note = ("已保存，机器人正在重启（%d 个进程）以生效" % len(_killed)
                         if _killed else "已保存，重启机器人后生效")
            self._json({"ok": True, "changed": changed, "note": _note})
            return

        if path == "/api/console":
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            ok, msg, data = _console_action(str(body.get("action") or ""))
            self._json({"ok": ok, "msg": msg, "data": data})
            return

        # ==================== 能力桥（Capability Bridge，协议见 docs/capability-bridge.md）====================
        if path == "/api/caps/config" and self.command == "POST":
            # 能力共享总开关：{enabled, priority, timeout} -> 写 config.json 的 caps 段
            # 只接受这三个键；改完不需要重启（qq_bot 每次分发前按 mtime 重读配置）。
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            if not isinstance(body, dict):
                self._json({"ok": False, "error": "body 必须是 JSON 对象"})
                return
            try:
                import capability as _cap
                upd, err = _cap.normalize_caps_config_update(body)
                if err:
                    self._json({"ok": False, "error": err})
                    return
                cfg = dict(_cfg_read())
                caps = cfg.get("caps")
                caps = dict(caps) if isinstance(caps, dict) else {}
                caps.update(upd)          # 已有未知字段保留，不破坏用户配置
                cfg["caps"] = caps
                _cfg_write(cfg)
                view = _cap.caps_config_view(cfg)
                self._json({"ok": True, "enabled": view["enabled"],
                            "priority": view["priority"],
                            "timeout": view["timeout"]})
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/cap/register" and self.command == "POST":
            # 框架启动时上报能力：{framework, caps:[capability...], endpoint}
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            if not isinstance(body, dict):
                self._json({"ok": False, "error": "body 必须是 JSON 对象"})
                return
            try:
                import capability as _cap
                self._json(_cap.get_runtime().register(
                    body.get("framework"), body.get("caps"),
                    body.get("endpoint") or ""))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/cap/unregister" and self.command == "POST":
            # 框架停止/重启时清空自己的能力：{framework}
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            if not isinstance(body, dict):
                self._json({"ok": False, "error": "body 必须是 JSON 对象"})
                return
            try:
                import capability as _cap
                self._json(_cap.get_runtime().unregister(body.get("framework")))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path == "/api/cap/dispatch" and self.command == "POST":
            # 分发一条文本给能力桥：
            # {text,user_id,group_id,is_group,at_me,prefer,source} + 协议 v1
            # 可选 {sender,group,quote,attachments,bot}（非法类型忽略，不报错）
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            if not isinstance(body, dict):
                self._json({"ok": False, "error": "body 必须是 JSON 对象"})
                return
            try:
                _uid = int(body.get("user_id") or 0)
            except Exception:
                _uid = 0
            try:
                _gid = int(body.get("group_id") or 0)
            except Exception:
                _gid = 0
            try:
                import capability as _cap
                _rt = _cap.get_runtime()
                _res = _rt.dispatch(
                    body.get("text") or "", user_id=_uid, group_id=_gid,
                    is_group=bool(body.get("is_group")),
                    at_me=bool(body.get("at_me")),
                    prefer=body.get("prefer") or None,
                    source=str(body.get("source") or "webui"),
                    **_ctx_from_body(body))
                if body.get("debug") and not _res.get("ok"):
                    try:
                        _res["debug"] = _rt.debug_info()
                    except Exception as _e:
                        _res["debug"] = {"error": str(_e)[:200]}
                    try:
                        import os as _os
                        _f = getattr(_cap, "__file__", "")
                        _res["debug"]["capability_module"] = {
                            "file": _f,
                            "size": _os.path.getsize(_f) if _f and _os.path.exists(_f) else 0,
                            "mtime": _os.path.getmtime(_f) if _f and _os.path.exists(_f) else 0,
                            "has_debug_info": hasattr(_rt, "debug_info"),
                        }
                    except Exception as _e2:
                        _res["debug"]["capability_module"] = {"error": str(_e2)[:200]}
                self._json(_res)
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        # ==================== 插件中间人（Plugin Broker）====================
        # 所有插件调用统一在这里编排：astrbot -> host_caps -> skills + 熔断 + 审计。
        if path == "/api/broker/config" and self.command == "POST":
            # 写 config.json 的 broker 段：
            # {enabled, chain, timeout, failure_threshold, cooldown}
            # 只接受这 5 个键；改完下一次分发就生效（中间人每次调用都热读配置）。
            if not self._guard_dangerous():
                return
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            if not isinstance(body, dict):
                self._json({"ok": False, "error": "body 必须是 JSON 对象"})
                return
            try:
                import plugin_broker as _pb
                self._json(_pb.get_runtime().update_config(body))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        if path in ("/api/broker/dispatch", "/api/broker/test") \
                and self.command == "POST":
            # 分发一条文本 / 调试跑一次链：
            # {text,user_id,group_id,is_group,at_me} + 协议 v1 可选
            # {sender,group,quote,attachments,bot}（非法类型忽略，不报错）
            # test 忽略 enabled 与熔断、返回完整 chain 明细（只调试，不改状态）。
            if not self._guard_dangerous():
                return
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            if not isinstance(body, dict):
                self._json({"ok": False, "error": "body 必须是 JSON 对象"})
                return
            try:
                _uid = int(body.get("user_id") or 0)
            except Exception:
                _uid = 0
            try:
                _gid = int(body.get("group_id") or 0)
            except Exception:
                _gid = 0
            try:
                import plugin_broker as _pb
                _text = body.get("text") or ""
                _ctx = _ctx_from_body(body)
                if path == "/api/broker/test":
                    self._json(_pb.test(
                        _text, user_id=_uid, group_id=_gid,
                        is_group=bool(body.get("is_group")),
                        at_me=bool(body.get("at_me")), **_ctx))
                else:
                    self._json(_pb.dispatch(
                        _text, user_id=_uid, group_id=_gid,
                        is_group=bool(body.get("is_group")),
                        at_me=bool(body.get("at_me")), **_ctx))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:200]})
            return

        # ---------- 共享文件夹（files/Shared）：上传 / 删除 / 清空 ----------
        if path == "/api/files/upload":
            if not self._guard_dangerous():
                return
            try:
                _n = int(self.headers.get("Content-Length") or 0)
            except Exception:
                _n = 0
            # base64 后体积约 ×4/3；单文件上限 50MB → 请求体上限放宽到 72MB
            _hard = 72 * 1024 * 1024
            if _n <= 0:
                self._json({"ok": False, "code": "bad_request",
                            "error": "请求体为空（需要 JSON: name/data_b64/sub）"})
                return
            if _n > _hard:
                self.close_connection = True
                self._json_status({"ok": False, "code": "too_large",
                                   "error": "请求体太大（上限 %d 字节）" % _hard}, 413)
                return
            try:
                _raw = self.rfile.read(_n)
            except Exception as e:
                self._json({"ok": False, "code": "bad_request",
                            "error": "读取请求体失败: %s" % str(e)[:120]})
                return
            try:
                _body = json.loads(_raw.decode("utf-8", "replace") or "{}")
            except Exception:
                _body = None
            if not isinstance(_body, dict):
                self._json({"ok": False, "code": "bad_json",
                            "error": "请求体必须是 JSON 对象"})
                return
            out = _files_upload(_body.get("name"), _body.get("data_b64"),
                                _body.get("sub") or "")
            self._json(out)
            return

        if path == "/api/files/delete":
            if not self._guard_dangerous():
                return
            try:
                _fq = urllib.parse.parse_qs(
                    urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                _rel = str((_fq.get("path") or [""])[0] or "")
                _body = self._read_json()
                if not _rel:
                    _rel = str(_body.get("path") or _body.get("rel_path") or "")
                if not _rel:
                    self._json({"ok": False, "code": "bad_path",
                                "error": "缺少 path"})
                    return
                self._json(_sf.delete(_rel))
            except Exception as e:
                self._json({"ok": False, "code": "io_error",
                            "error": str(e)[:200]})
            return

        if path == "/api/files/clear":
            # 手动清理共享目录（保留目录本身）：不做自动清理，给个按钮
            # body 可选 {"sub": "...", "older_than_days": 7}
            if not self._guard_dangerous():
                return
            try:
                _body = self._read_json()
                _sub = str(_body.get("sub") or "")
                _days = _body.get("older_than_days")
                self._json(_sf.clear_all(sub=_sub, older_than_days=_days))
            except Exception as e:
                self._json({"ok": False, "code": "io_error",
                            "error": str(e)[:200]})
            return

        if path == "/api/files/quota" and self.command == "POST":
            # 改总配额：{"quota_bytes": N} 或 {"quota_mb": N}，100MB~50GB
            # 写 files/aibot/config.json 的 files_quota_bytes，写完立即生效
            if not self._guard_dangerous():
                return
            try:
                _q, _e = _files_quota_parse(self._read_json())
                if _e:
                    self._json(_e)
                    return
                self._json(_files_set_quota(_q))
            except Exception as e:
                self._json({"ok": False, "code": "io_error",
                            "error": str(e)[:200]})
            return

        n = int(self.headers.get("Content-Length", "0") or 0)
        msg = self.rfile.read(n).decode("utf-8", "replace").strip() if n else ""
        if not msg:
            self.send_response(400)
            self.end_headers()
            return

        if path == "/api/stream" and not self._guard_dangerous():
            return
        streaming = path == "/api/stream"
        chunks = []

        def on_text(piece):
            chunks.append(piece)
            if streaming:
                self._sse("text", {"t": piece})

        def on_tool(name, args):
            if streaming:
                brief = json.dumps(args, ensure_ascii=False)
                self._sse("tool", {"name": name, "args": brief[:160]})

        if streaming:
            self._sse_start()
            self._sse("start", {"mode": _mode()})
        try:
            out = agent.run_agent(msg, verbose=False, mode=_mode(),
                                  on_text=on_text, on_tool=on_tool)
        except Exception as e:
            out = "".join(chunks)
            if streaming:
                self._sse("err", {"e": str(e)[:300]})
            else:
                out = "(agent error: %s)" % e
        if streaming:
            self._sse("done", {"text": out, "chars": len(out or "")})
            return
        data = (out or "").encode("utf-8", "replace")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


PAGE = """<!doctype html><meta charset=utf-8><title>Arkstar</title>
<meta name=viewport content="width=device-width,initial-scale=1">
<style>
body{font-family:system-ui,sans-serif;max-width:860px;margin:16px auto;padding:0 12px;background:#f5f5f5}
#log{white-space:pre-wrap;background:#111;color:#2f2;padding:12px;height:64vh;overflow:auto;border-radius:8px;font-size:14px;line-height:1.45}
#in{width:100%;padding:12px;font-size:16px;margin-top:8px;border-radius:8px;border:1px solid #ccc}
.hint{color:#666;font-size:13px;margin-top:6px}
</style>
<h2>Arkstar <a href="/panel" style="font-size:13px">控制台 &rarr;</a></h2>
<div id=log></div>
<input id=in placeholder="告诉 AI 你想做什么" autofocus>
<div class=hint>AI 会自己调用工具（root shell、文件、截图、安装、短信等）；回复是流式显示的</div>
<script>
const log=(t)=>{const el=document.getElementById('log');el.textContent+=t;el.scrollTop=el.scrollHeight;};
const logln=(t)=>{log(t+"\\n");};
async function send(m){
  logln('> '+m);
  let cur='';
  try{
    const r=await fetch('/api/stream?token=__TOKEN__',{method:'POST',body:m});
    if(!r.ok){logln('HTTP '+r.status);return;}
    const rd=r.body.getReader(), dec=new TextDecoder(); let acc='';
    for(;;){
      const {value,done}=await rd.read(); if(done)break;
      acc+=dec.decode(value,{stream:true});
      let i;
      while((i=acc.indexOf('\\n\\n'))>=0){
        const frame=acc.slice(0,i); acc=acc.slice(i+2);
        const ev=/^event: (.*)$/m.exec(frame), dt=/^data: (.*)$/m.exec(frame);
        if(!dt)continue;
        let o={}; try{o=JSON.parse(dt[1]);}catch(e){continue;}
        const k=ev?ev[1].trim():'text';
        if(k==='text'){cur+=o.t;log(o.t);}
        else if(k==='tool'){logln('');logln('  ⚙ '+o.name+' '+o.args);logln('');}
        else if(k==='err'){logln('');logln('  ⚠ '+o.e);}
      }
    }
    logln('');
  }catch(x){logln('ERR '+x);}
}
document.getElementById('in').onkeydown=async e=>{
  if(e.key!=='Enter')return;
  const m=e.target.value.trim(); if(!m)return; e.target.value='';
  await send(m);
};
logln('Arkstar ready.');
</script>"""

APP2 = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Arkstar</title>
<style>

/* 去掉滑动时的白色边缘（回弹/光晕） */
html{background:var(--bg);overscroll-behavior:none;overflow-x:hidden}
body{background:var(--bg);overscroll-behavior-y:none;-webkit-tap-highlight-color:transparent}
#splash{background:var(--bg) !important}
:root{--bg:#0d1117;--card:#161b22;--line:#26303d;--fg:#e6edf3;--dim:#8b949e;
      --acc:#2ea043;--blue:#1f6feb;--warn:#d29922;--err:#f85149;
      --hdr:rgba(13,17,23,.97);--nav:rgba(16,22,29,.99);--input:#070a0e;--log:#050809}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:var(--bg);color:var(--fg);max-width:100%;transition:background .25s,color .25s;font:15px/1.5 system-ui,-apple-system,"PingFang SC",sans-serif}

/* 启动页 */
#splash{position:fixed;inset:0;z-index:100;background:#0d1117;display:flex;flex-direction:column;
  align-items:center;justify-content:center;gap:26px;transition:opacity .45s}
#splash.hide{opacity:0;pointer-events:none}
#splash img{width:210px;height:210px;border-radius:22px;object-fit:cover;
  box-shadow:0 10px 40px rgba(31,111,235,.28);animation:spfloat 2.6s ease-in-out infinite}
@keyframes spfloat{0%,100%{transform:translateY(0) scale(1)}50%{transform:translateY(-9px) scale(1.035)}}
#splash .sptitle{font-size:19px;color:#c9d1d9;letter-spacing:.5px}
#splash .sptitle b{color:#58a6ff;font-weight:600}

/* 顶栏 */
header{position:sticky;top:0;z-index:20;background:var(--hdr);border-bottom:1px solid var(--line);
  padding-top:11px;padding-right:14px;padding-bottom:11px;padding-left:14px;display:flex;align-items:center;gap:10px;backdrop-filter:blur(8px)}
.dot{width:9px;height:9px;border-radius:50%;background:#555;flex:0 0 auto}
.dot.on{background:var(--acc);box-shadow:0 0 8px var(--acc)}
.dot.off{background:var(--err)}
h1{font-size:16px;margin:0;font-weight:600;flex:1}
.mini{font-size:12px;color:var(--dim)}

/* 页签 */
.tab{display:none;padding-bottom:150px}
.tab.active{display:block}
#t-chat{padding-bottom:0}

/* 卡片 */
section.pad{padding:14px 14px calc(160px + env(safe-area-inset-bottom))}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding-top:14px;padding-right:14px;padding-bottom:14px;padding-left:14px;margin-bottom:12px}
.card h2{font-size:13px;margin:0 0 10px;color:var(--dim);font-weight:600;letter-spacing:.4px}
.row{display:flex;justify-content:space-between;gap:10px;padding-top:7px;padding-right:0;padding-bottom:7px;padding-left:0;border-bottom:1px dashed #1e2631;font-size:14px}
.row:last-child{border-bottom:0}
.row span:first-child{color:var(--dim)}
.row span:last-child{text-align:right;word-break:break-all}

/* 表单 */
label{display:block;font-size:13px;color:var(--dim);margin:10px 0 5px}
input,select{width:100%;background:var(--input);border:1px solid var(--line);color:var(--fg);
  border-radius:9px;padding-top:10px;padding-right:12px;padding-bottom:10px;padding-left:12px;font-size:14px;font-family:inherit}
input:focus{outline:0;border-color:var(--blue)}
.btns{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
button{flex:1;min-width:96px;padding-top:11px;padding-right:14px;padding-bottom:11px;padding-left:14px;border-radius:10px;border:1px solid var(--line);
  background:var(--card);color:var(--fg);font-size:14px;font-weight:500;font-family:inherit}
button:active{transform:scale(.98)}
button.primary{background:var(--acc);border-color:var(--acc);color:#fff}
button.blue{background:var(--blue);border-color:var(--blue);color:#fff}
button.danger{background:#3d1b1b;border-color:#5c2626;color:#ffb4b4}
button:disabled{opacity:.45}
pre{background:var(--log);border:1px solid var(--line);border-radius:10px;padding-top:10px;padding-right:10px;padding-bottom:10px;padding-left:10px;font-size:11px;
  line-height:1.45;max-height:38vh;overflow:auto;white-space:pre-wrap;word-break:break-all;margin:8px 0 0;color:var(--dim)}
.tag{display:inline-block;padding-top:2px;padding-right:8px;padding-bottom:2px;padding-left:8px;border-radius:999px;font-size:11px;border:1px solid var(--line);color:var(--dim)}
.tag.ok{color:#7ee787;border-color:#2ea04355;background:#0f2a17}
.tag.warn{color:#f2cc60;border-color:#d2992255;background:#2b2413}
.tag.err{color:#ffa198;border-color:#f8514955;background:#2d1416}
.themes{display:flex;gap:10px;margin:4px 0 2px}
.themes .th{display:flex;align-items:center;gap:8px;justify-content:center;padding-top:12px;padding-right:10px;padding-bottom:12px;padding-left:10px;
  font-size:14px;background:var(--card);color:var(--fg);border:1px solid var(--line)}
.themes .th i{width:22px;height:22px;border-radius:7px;border:1px solid var(--line);display:block}
.themes .th.on{border-color:var(--blue);box-shadow:0 0 0 2px rgba(31,111,235,.30)}

/* B站卡片 */
.card.bili{display:flex;flex-direction:column;align-items:center;gap:12px;padding-top:26px;padding-right:14px;padding-bottom:22px;padding-left:14px;
  background:transparent;border:0;box-shadow:none}
.card.bili .avatar{width:132px;height:132px;border-radius:50%;object-fit:cover;
  border:0;box-shadow:0 10px 30px rgba(251,114,153,.25)}
.card.bili .bbtn{padding-top:10px;padding-right:26px;padding-bottom:10px;padding-left:26px;border-radius:12px;background:#fb7299;color:#fff;
  font-size:14px;font-weight:600;text-decoration:none;
  box-shadow:0 4px 14px rgba(251,114,153,.30)}
.card.bili .bname{font-size:17px;font-weight:600;margin-top:2px}
.card.bili .buid{font-size:12px;color:var(--dim);word-break:break-all;text-align:center}

#splash .spalt{display:none;align-items:center;justify-content:center;
  width:210px;height:210px;border-radius:50%;font-size:92px;font-weight:700;color:#eafaff;
  background:radial-gradient(circle at 50% 40%,#3ca0be 0%,#0f2b3a 78%);
  box-shadow:0 10px 30px rgba(31,111,235,.25)}
.avatarbox{width:132px;height:132px;position:relative;display:flex;
  align-items:center;justify-content:center}
.avatarbox .avph{display:none;width:132px;height:132px;border-radius:50%;
  align-items:center;justify-content:center;font-size:56px;font-weight:700;color:#eafaff;
  background:radial-gradient(circle at 50% 40%,#3ca0be 0%,#0f2b3a 78%);
  box-shadow:0 10px 30px rgba(251,114,153,.20)}
.avatarbox.ph .avph{display:flex}

/* R18 确认弹窗 */
#r18modal{position:fixed;inset:0;z-index:90;background:rgba(0,0,0,.72);display:none;
  align-items:center;justify-content:center;padding:20px}
#r18modal.open{display:flex}
.r18box{background:var(--card);border:1px solid var(--line);border-radius:16px;
  padding:20px;max-width:420px;width:100%;max-height:86vh;overflow:auto}
.r18box h3{margin:0 0 12px;font-size:17px;color:#f85149}
.r18box .risk{font-size:13px;line-height:1.75;color:var(--fg)}
.r18box .risk b{color:#f85149}

#btn-refresh{flex:0 0 auto;background:none;border:1px solid var(--line);color:var(--fg);
  border-radius:8px;width:30px;height:30px;font-size:16px;line-height:1;
  margin-left:8px;padding:0;cursor:pointer}
#btn-refresh:active{background:var(--line)}
#btn-refresh.spin{animation:spin .7s linear infinite}
@keyframes spin{from{transform:rotate(0)}to{transform:rotate(360deg)}}
.wl{width:100%;box-sizing:border-box;min-height:64px;padding:10px;border-radius:10px;
  background:var(--input);border:1px solid var(--line);color:var(--fg);font:14px/1.5 inherit;
  resize:vertical}
#r18white.off{opacity:.55}
img.qr{width:230px;height:230px;background:#fff;border-radius:10px;display:block;margin:10px auto}

/* 聊天 */
/* 聊天：固定可用高度，消息区内部滚动，避免长对话被输入框盖住 */
#t-chat{display:none;flex-direction:column;height:calc(100vh - 110px);overflow:hidden;max-width:100%}
#t-chat.active{display:flex}
#chat{flex:1;min-height:0;display:flex;flex-direction:column;overflow:hidden}
#msgs{flex:1;min-height:0;overflow-y:auto;-webkit-overflow-scrolling:touch;overscroll-behavior:contain;
  padding-top:14px;padding-right:12px;padding-bottom:calc(84px + env(safe-area-inset-bottom));padding-left:12px;
  display:flex;flex-direction:column;gap:10px}
.msg{max-width:86%;padding-top:10px;padding-right:13px;padding-bottom:10px;padding-left:13px;border-radius:14px;font-size:15px;line-height:1.55;
  white-space:pre-wrap;word-break:break-word;overflow-wrap:anywhere;animation:fin .18s ease-out}
@keyframes fin{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.msg.me{align-self:flex-end;background:var(--blue);color:#fff;border-bottom-right-radius:5px}
.msg.ai{align-self:flex-start;background:var(--card);border:1px solid var(--line);border-bottom-left-radius:5px}
.msg.sys{align-self:center;background:transparent;color:var(--dim);font-size:12px;padding:4px}
.tool{display:inline-block;margin:2px 6px 2px 0;padding-top:2px;padding-right:8px;padding-bottom:2px;padding-left:8px;border-radius:999px;font-size:11px;
  background:#13221a;color:#7ee787;border:1px solid #2ea04344}
.cursor::after{content:"▍";animation:blink 1s steps(1) infinite;color:var(--blue)}
@keyframes blink{50%{opacity:0}}
#composer{position:fixed;left:0;right:0;bottom:64px;max-width:100%;box-sizing:border-box;padding-top:8px;padding-right:10px;padding-bottom:8px;padding-left:10px;background:var(--na;v);
  border-top:1px solid var(--line);display:flex;gap:8px;align-items:flex-end}
#inp{flex:1 1 auto;min-width:0;resize:none;max-height:120px;min-height:44px;line-height:22px;padding-top:11px;padding-right:13px;padding-bottom:11px;padding-left:13px;border-radius:12px;
  background:var(--card);border:1px solid var(--line);color:var(--fg);font:15px/1.45 inherit}
#send{flex:0 0 auto;width:auto;min-width:64px;padding-top:11px;padding-right:16px;padding-bottom:11px;padding-left:16px;border-radius:12px;
  background:var(--acc);border:0;color:#fff;font-weight:600}
#send:disabled{background:var(--input);color:var(--dim)}


/* 反馈独立页 */
#personapage,#guidepage{position:fixed;inset:0;z-index:80;background:var(--bg);display:none;flex-direction:column;transform:translateX(100%);transition:transform .25s ease}
#personapage.open,#guidepage.open{display:flex;transform:translateX(0)}
#personapage textarea,#guidepage textarea{width:100%;box-sizing:border-box;min-height:200px;padding:12px;border-radius:10px;background:var(--input);border:1px solid var(--line);color:var(--fg);font-size:15px;line-height:1.6;font-family:inherit;resize:vertical}
#taskpage{position:fixed;inset:0;z-index:80;background:var(--bg);display:none;
  flex-direction:column;transform:translateX(100%);transition:transform .25s ease}
#taskpage.open{display:flex;transform:translateX(0)}
#morepage{position:fixed;inset:0;z-index:80;background:var(--bg);display:none;
  flex-direction:column;transform:translateX(100%);transition:transform .25s ease}
#morepage.open{display:flex;transform:translateX(0)}
#fbpage{position:fixed;inset:0;z-index:80;background:var(--bg);display:none;
  flex-direction:column;transform:translateX(100%);transition:transform .25s ease}
#fbpage.open{display:flex;transform:translateX(0)}
.fbhead{display:flex;align-items:center;justify-content:space-between;padding-top:12px;padding-right:12px;padding-bottom:12px;padding-left:12px;
  border-bottom:1px solid var(--line);background:var(--hdr);position:sticky;top:0}
.fbhead b{font-size:16px;font-weight:600}
.fbhead .back{flex:0 0 auto;width:auto;min-width:64px;padding-top:8px;padding-right:12px;padding-bottom:8px;padding-left:12px;border-radius:9px;
  background:transparent;border:0;color:var(--fg);font-size:15px}
.fbbody{flex:1 1 auto;min-height:0;padding-top:16px;padding-right:14px;padding-bottom:16px;padding-left:14px;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain;-webkit-overflow-scrolling:touch}
#fbpage textarea{width:100%;background:var(--input);border:1px solid var(--line);color:var(--fg);
  border-radius:12px;padding-top:13px;padding-right:13px;padding-bottom:13px;padding-left:13px;font:15px/1.55 inherit;resize:vertical;min-height:200px;margin-top:12px}
#fbpage textarea:focus{outline:0;border-color:var(--blue)}
nav{position:fixed;left:0;right:0;bottom:0;z-index:30;display:flex;background:var(--nav);
  border-top:1px solid var(--line);padding-top:6px;padding-right:4px;padding-bottom:calc(6px + env(safe-area-inset-bottom));padding-left:4px}
nav div{flex:1;text-align:center;padding-top:8px;padding-right:2px;padding-bottom:8px;padding-left:2px;font-size:12px;color:var(--dim);border-radius:9px;transition:.2s}
nav div.on{color:var(--fg);background:var(--input);border-radius:9px}
nav div b{display:block;font-size:17px;font-weight:400;margin-bottom:2px}
.toast{position:fixed;left:50%;bottom:150px;transform:translateX(-50%);background:var(--blue);color:#fff;
  padding-top:10px;padding-right:16px;padding-bottom:10px;padding-left:16px;border-radius:10px;font-size:13px;opacity:0;transition:.25s;pointer-events:none;z-index:60}
.toast.on{opacity:1}
</style>
</head>
<body>

<div id="splash">
  <img src="/assets/welcome.gif" alt="" id="spimg"
       onerror="if(this.dataset.f){this.style.display='none';document.getElementById('spalt').style.display='flex'}else{this.dataset.f=1;this.src='/assets/bili_avatar.png'}">
  <div id="spalt" class="spalt">鱼</div>
  <div class="sptitle">欢迎使用 <b>Arkstar</b></div>
</div>
<script>
(function(){
  var s0=document.getElementById('splash');
  function hideSplash(){
    var s=document.getElementById('splash');
    if(!s||s.dataset.gone) return;
    s.dataset.gone=1;
    s.classList.add('hide');
    setTimeout(function(){ if(s&&s.parentNode) s.remove(); },400);
  }
  /* 最快 0.55 秒消失；页面 ready 后立刻消失 */
  var t0=Date.now();
  setTimeout(hideSplash,550);
  if(document.readyState==='complete'){ setTimeout(hideSplash,1); }
  else { window.addEventListener('load', function(){
    var wait=Math.max(0, 550-(Date.now()-t0));
    setTimeout(hideSplash, wait);
  }); }
  setTimeout(hideSplash, 1200);   /* 兜底：最多 1.2 秒 */
})();
</script>

<header>
  <i class="dot" id="dot"></i>
  <h1>Arkstar</h1>
  <span class="mini" id="hdr"></span>
  <button id="btn-refresh" onclick="refreshNow()" title="立即刷新状态" style="flex:0 0 auto;width:32px;height:32px;min-width:32px;padding:0;margin:0 2px 0 0;border-radius:50%;font-size:17px;line-height:1;background:transparent;color:var(--fg);border:1px solid var(--line)">⟳</button>
</header>

<!-- 对话 -->
<section id="t-chat" class="tab active">
  <div id="chat">
    <div id="msgs">
      <div class="msg sys">和手机上的机器人对话（跟 QQ 里是同一套能力）</div>
    </div>
  </div>
  <div id="composer">
    <textarea id="inp" rows="1" placeholder="发指令…"></textarea>
    <button id="send" onclick="sendMsg()">发送</button>
  </div>
</section>

<!-- 状态 -->
<section id="t-status" class="tab pad">
  <div class="card">
    <h2>运行状态</h2>
    <div class="row"><span>QQ</span><span id="s-qq">—</span></div>
    <div class="row"><span>端口</span><span id="s-ports">—</span></div>
    <div class="row"><span>bot / proot</span><span id="s-proc">—</span></div>
    <div class="row"><span>模式</span><span id="s-mode">—</span></div>
    <div class="row"><span>可用内存</span><span id="s-mem">—</span></div>
    <div class="row"><span>最后刷新</span><span id="s-ts">—</span></div>
  </div>
  <div class="card">
    <h2>图库</h2>
    <div class="row"><span>r18</span><span id="s-r18">—</span></div>
    <div class="row"><span>safe</span><span id="s-safe">—</span></div>
  </div>
  <div class="btns"><button onclick="refreshNow()">刷新</button></div>
</section>

<!-- 模型 -->
<section id="t-model" class="tab pad">
  <div class="card">
    <h2>模型状态</h2>
    <div class="row"><span>服务商</span><span id="m-prov">—</span></div>
    <div class="row"><span>模型</span><span id="m-model">—</span></div>
    <div class="row"><span>Key</span><span id="m-key">—</span></div>
    <div class="row"><span>最近延迟</span><span id="m-lat">—</span></div>
    <div class="row"><span>最近错误</span><span id="m-err">—</span></div>
    <div class="row"><span>冷却</span><span id="m-cool">—</span></div>
  </div>
  <div class="card">
    <h2>接入配置</h2>
    <div class="mini" style="margin-bottom:6px">兼容所有 OpenAI 格式的接口（DeepSeek / OpenAI / 通义 / 本地 Ollama…）</div>
    <div class="btns" style="margin:0 0 6px 0">
      <button onclick="preset('deepseek')">DeepSeek</button>
      <button onclick="preset('openai')">OpenAI</button>
      <button onclick="preset('qwen')">通义</button>
      <button onclick="preset('ollama')">本地</button>
    </div>
    <label>API 地址</label><input id="c-url" placeholder="https://api.deepseek.com 或 https://api.openai.com/v1">
    <label>模型名</label><input id="c-model" placeholder="deepseek-chat">
    <label>API Key</label><input id="c-key" type="password" placeholder="sk-...（留空则不修改）" autocomplete="off">
    <label>最大步数</label><input id="c-steps" type="number" min="1" max="30">
    <label>单次最大 token</label><input id="c-tokens" type="number" min="128" max="8000">
    <div class="btns">
      <button class="primary" onclick="saveCfg()">保存配置</button>
      <button onclick="toggleKey()">显示/隐藏</button>
    </div>
    <div class="mini" style="margin-top:10px">保存后点「重载配置」生效</div>
  </div>
</section>

<!-- 控制台 -->
<section id="t-console" class="tab pad">
  <div class="card">
    <h2>操作</h2>
    <div class="btns">
      <button onclick="act('restart_bot')">重启 Bot</button>
      <button class="danger" onclick="act('qr_restart')">重新生成二维码</button>
      <button onclick="act('restart_napcat')">重启 NapCat</button>
      <button onclick="act('prefetch')">抓一批图</button>
    </div>
    <div class="btns">
      <button onclick="act('clean')">清理缓存</button>
      <button onclick="act('stats')">看详细状态</button>
      <button class="danger" onclick="act('reboot_bot')">重载配置</button>
    </div>
  </div>
  <div class="card">
    <h2>扫码登录</h2>
    <div class="mini" id="qrstat">—</div>
    <img class="qr" id="qrimg" alt="QR" style="width:200px;height:200px">
    <div class="btns"><button onclick="loadQR(true)">刷新二维码</button></div>
  </div>
  <div class="card">
    <h2>日志</h2>
    <div class="btns"><button onclick="loadLog()">刷新日志</button></div>
    <pre id="log">点击刷新读取…</pre>
  </div>
</section>

<!-- 设置 -->
<section id="t-settings" class="tab pad">
  <div class="card bili">
    <div class="avatarbox">
      <img class="avatar" src="/assets/bili_avatar.png" alt=""
           onerror="this.style.display='none';this.parentNode.classList.add('ph')">
      <span class="avph">鱼</span>
    </div>
    <a class="bbtn" href="__BILI_URL__" target="_blank">看主页 →</a>
    <b class="bname">Arkstar</b>
  </div>

  <div class="card">
    <h2>主题背景色</h2>
    <div class="themes" id="themes">
      <button data-t="dark"  class="th on"><i style="background:#0d1117"></i>深色</button>
      <button data-t="light" class="th"><i style="background:#f5f7fa"></i>浅色</button>
      <button data-t="cyan"  class="th"><i style="background:#07212a"></i>青色</button>
    </div>
    <div class="mini" style="margin-top:8px">选择后立即生效，下次打开仍是这个主题</div>
  </div>
  <div class="card">
    <h2>人设</h2>
    <div class="mini">决定机器人的性格、说话方式。改完下一句对话就生效。</div>
    <div class="btns"><button onclick="openPersona()">编辑人设 →</button></div>
  </div>

  <div class="card">
    <h2>使用说明</h2>
    <div class="mini">第一次用先看这个：怎么登录、怎么换模型、怎么发图</div>
    <div class="btns"><button onclick="openGuide()">打开使用说明 →</button></div>
  </div>

  <div class="card">
    <h2>让 AI 操作手机（无需 root）</h2>
    <div class="mini">开启无障碍后，AI 能读界面、点屏幕、截图，不用 root。</div>
    <div class="mini" id="a11ystate" style="margin:8px 0">状态：检查中…</div>
    <div class="btns">
      <button onclick="openA11y()">打开无障碍设置</button>
      <button onclick="checkA11y()">重新检查</button>
    </div>
  </div>

  <div class="card">
    <h2>自动任务</h2>
    <div class="mini">定时让机器人自己干活：每天几点提醒、每隔多久查一次</div>
    <div class="btns"><button onclick="openTasks()">进入自动任务 →</button></div>
  </div>

  <div class="card">
    <h2>更多设置</h2>
    <div class="mini">抓图模式、抓取范围等高级选项</div>
    <div class="btns"><button onclick="openMore()">进入更多设置 →</button></div>
  </div>

  <div class="card">
    <h2>反馈</h2>
    <div class="mini">意见 / BUG 反馈请戳这，会直接发给我</div>
    <div class="btns"><button class="blue" onclick="openFb()">戳这里 →</button></div>
  </div>
</section>

<!-- 二维码 -->
<section id="t-qr" class="tab pad">
  <div class="card">
    <h2>扫码登录</h2>
    <div class="mini" id="qrstat">加载中…</div>
    <img class="qr" id="qrimg2" alt="">
    <div class="btns"><button onclick="loadQR(true)">立即刷新</button></div>
  </div>
</section>

<nav>
  <div class="on" data-t="chat"><b>◍</b>对话</div>
  <div data-t="status"><b>◉</b>状态</div>
  <div data-t="model"><b>⚙</b>模型</div>
  <div data-t="console"><b>▶</b>控制台</div>
  <div data-t="settings"><b>⚒</b>设置</div>
</nav>


<!-- 独立反馈页 -->
<div id="fbpage">
  <div class="fbhead">
    <button class="back" onclick="closeFb()">‹ 返回</button>
    <b>意见反馈</b>
    <span style="width:64px"></span>
  </div>
  <div class="fbbody">
    <div class="mini">内容会**直接发给我**，可以写问题、建议、想要的功能。<br>看到后会回复，谢谢你的反馈 🙏</div>
    <textarea id="fb" rows="9" placeholder="想说什么都可以…"></textarea>
    <div class="btns">
      <button class="blue" onclick="sendFeedback()">提交反馈</button>
    </div>
    <div class="mini" id="fbst" style="margin-top:10px"></div>
  </div>
</div>


<!-- R18 风险确认弹窗 -->
<div id="r18modal">
  <div class="r18box">
    <h3>⚠️ 开启深度抓图</h3>
    <div class="risk">
      开启后机器人会扩大抓取范围，从更多图源自动下载图片并保存到手机相册。
      <br><br>
      <b>该模式抓取的内容可能包含 R18 内容</b>，包括但不限于：
      <br>· 成人向写真 / 图集
      <br>· 成人向漫画
      <br><br>
      <b>风险提示：</b>
      <br>1. 这些内容仅限你本人设备使用，转发或传播可能违反法律法规
      <br>2. 图库会占用更多存储空间
      <br>3. 若手机被他人使用，相册里的内容会被看到
      <br>4. 部分图源需要代理才能访问
      <br><br>
      确认你已年满 18 周岁，并自行承担以上风险。
    </div>
    <div class="btns">
      <button class="danger" onclick="setR18(true)">我已了解，开启</button>
      <button onclick="closeR18()">取消</button>
    </div>
  </div>
</div>


<!-- 更多设置（独立页） -->
<div id="morepage">
  <div class="fbhead">
    <button class="back" onclick="closeMore()">‹ 返回</button>
    <b>更多设置</b>
    <span style="width:64px"></span>
  </div>
  <div class="fbbody">
    <div class="card" style="margin:0 0 12px">
      <h2>抓图模式</h2>
      <div class="row"><span>深度抓图</span><span id="s-r18sw">—</span></div>
      <div class="mini" style="margin-top:10px">
        默认关闭，只抓普通图源。开启后会扩大抓取范围，可能包含 R18 内容。
      </div>
      <div class="btns">
        <button id="btn-r18" onclick="askR18()">开启深度抓图</button>
      </div>
      <div class="mini" id="morehint" style="margin-top:10px"></div>
    </div>

    <div class="card" style="margin:0 0 12px" id="r18white">
      <h2>深度抓图白名单</h2>
      <div class="mini" style="margin-bottom:10px">
        深度抓图打开后，<b>只有下面这些账号和群</b>能用成人图源。留空 = 谁都不能用（包括主人）。
      </div>
      <div class="mini" style="margin-bottom:4px">允许的 QQ 号（逗号或换行分隔）</div>
      <textarea id="wuids" placeholder="1000001, 1000002" class="wl"></textarea>
      <div class="mini" style="margin:10px 0 4px">允许的群号（群里仍需 @机器人）</div>
      <textarea id="wgroups" placeholder="123456789" class="wl"></textarea>
      <div class="btns"><button onclick="saveWhitelist()">保存白名单</button></div>
      <div class="mini" id="whint" style="margin-top:10px"></div>
    </div>
    <div class="card" style="margin:0 0 12px">
      <h2>图库自动换新</h2>
      <div class="row"><span>每 24 小时换一批</span><span id="s-rotsw">—</span></div>
      <div class="mini" style="margin-top:8px">
        到点后自动删掉最旧的一批图，再抓新的补上，图库不会一直满仓。
      </div>
      <div class="row"><span>上次换新</span><span id="rot-last">—</span></div>
      <div class="row"><span>累计换掉</span><span id="rot-total">—</span></div>
      <div class="btns">
        <button id="btn-rot" onclick="toggleRotate()">关闭自动换新</button>
        <button class="danger" onclick="rotateNow()">立即换新</button>
      </div>
    </div>

    <div class="card" style="margin:0 0 12px">
      <h2>备份与恢复</h2>
      <div class="mini">把配置、图库索引、反馈记录打包到手机「下载」目录。</div>
      <div class="btns">
        <button onclick="doBackup()">立即备份</button>
        <button class="danger" onclick="doRestore()">从最新备份恢复</button>
      </div>
      <div class="mini" id="bkinfo" style="margin-top:10px"></div>
    </div>

    <div class="card" style="margin:0 0 12px">
      <h2>关于</h2>
      <div class="row"><span>版本</span><span id="ver">—</span></div>
      <div class="row"><span>最新版本</span><span id="vernew">—</span></div>
      <div class="btns"><button onclick="checkUpdate()">检查更新</button></div>
    </div>

    <div class="card" style="margin:0">
      <h2>说明</h2>
      <div class="mini">
        · 关闭状态下只抓普通图源，占用更少空间<br>
        · 开启后抓取范围更大，图库增长更快<br>
        · 随时可以关闭，已下载的图片不会自动删除
      </div>
    </div>
  </div>
</div>


<!-- 人设编辑（独立页） -->
<div id="personapage">
  <div class="fbhead">
    <button class="back" onclick="closePersona()">‹ 返回</button>
    <b>人设</b>
    <span style="width:64px"></span>
  </div>
  <div class="fbbody">
    <div class="card" style="margin:0 0 12px">
      <h2>机器人的人设</h2>
      <div class="mini">写它叫什么、什么性格、怎么说话。留空就用默认风格。</div>
      <textarea id="personaText" placeholder="例如：你叫「蓝色大肥鱼」，自称本鱼，说话像朋友，一次最多一个 emoji"></textarea>
      <div class="mini" id="personaHint" style="margin-top:8px"></div>
      <div class="btns">
        <button onclick="savePersona()">保存</button>
        <button class="danger" onclick="fillDefaultPersona()">填入示例</button>
      </div>
      <div class="btns">
        <button class="danger" onclick="clearPersona()">清空（用默认风格）</button>
      </div>
    </div>
    <div class="card" style="margin:0">
      <h2>写法建议</h2>
      <div class="mini">
        · 先说身份：你是谁、叫什么<br>
        · 再说性格：冷淡/热情/毒舌/温柔<br>
        · 再说说话习惯：句子长短、用不用 emoji、怎么称呼对方<br>
        · 最后写禁忌：不要做什么<br><br>
        例：<br>
        「你叫阿七，是主人的助手。说话简短、直接，不用敬语。
        偶尔吐槽但不刻薄。称呼对方为『你』。不要写长篇大论。」
      </div>
    </div>
  </div>
</div>

<!-- 自动任务 -->
<div id="taskpage">
  <div class="fbhead">
    <button class="back" onclick="closeTasks()">‹ 返回</button>
    <b>自动任务</b>
    <span style="width:64px"></span>
  </div>
  <div class="fbbody">
    <div class="card" style="margin:0 0 12px">
      <h2>现有任务</h2>
      <div class="mini" style="margin-bottom:8px">关掉开关就暂停，删掉就没了。</div>
      <div id="tasklist"><div class="mini">加载中…</div></div>
    </div>

    <div class="card" style="margin:0 0 12px">
      <h2>新建任务</h2>
      <div class="mini" style="margin-bottom:6px">什么时候</div>
      <select id="ts-type" class="wl" style="min-height:44px">
        <option value="daily">每天固定时间</option>
        <option value="interval">每隔一段时间</option>
      </select>
      <div class="mini" style="margin:10px 0 4px">具体时间（每天，24 小时制）</div>
      <input id="ts-at" class="wl" style="min-height:44px" placeholder="08:30"
             inputmode="numeric" maxlength="5" autocomplete="off">
      <div class="mini" style="margin:10px 0 4px">间隔分钟数（每隔）</div>
      <input id="ts-every" class="wl" style="min-height:44px" placeholder="60" inputmode="numeric">

      <div class="mini" style="margin:12px 0 4px">让它做什么</div>
      <select id="ts-action" class="wl" style="min-height:44px">
        <option value="prompt">让 AI 去做 / 说一句（会调用模型）</option>
        <option value="shell">执行一条命令（有 root 才有效）</option>
      </select>

      <div class="mini" style="margin:12px 0 4px">发到哪（QQ 号或群号，留空=发给你自己）</div>
      <input id="ts-target" class="wl" style="min-height:44px" placeholder="123456789" inputmode="numeric">
      <label class="mini" style="display:flex;align-items:center;gap:8px;margin-top:8px">
        <input type="checkbox" id="ts-group"> 这是群号（需要 @ 才发）
      </label>
      <label class="mini" style="display:flex;align-items:center;gap:8px;margin-top:6px">
        <input type="checkbox" id="ts-sendout"> 命令类任务：把输出发给我
      </label>

      <div class="mini" style="margin:12px 0 4px">具体内容</div>
      <textarea id="ts-content" class="wl" placeholder="例：今天有什么值得关注的科技新闻，挑一条说说 / 或 /system/bin/df -h"></textarea>

      <div class="btns"><button id="ts-submit" onclick="addTask()">添加任务</button></div>
      <div class="mini" id="tshint" style="margin-top:8px"></div>
    </div>

    <div class="card" style="margin:0">
      <h2>说明</h2>
      <div class="mini">
        · 任务由机器人进程执行，手机重启后要等机器人自己起来<br>
        · 「每天」在同一天只会跑一次；「每隔」按上次执行时间算<br>
        · 命令类任务出错不会通知，建议先用「让 AI 去做」试<br>
        · 最多保存 20 个任务
      </div>
    </div>
  </div>
</div>

<!-- 使用说明（首次启动弹窗 + 设置里可再打开） -->
<div id="guidepage">
  <div class="fbhead">
    <button class="back" onclick="closeGuide()">‹ 关闭</button>
    <b>使用说明</b>
    <span style="width:64px"></span>
  </div>
  <div class="fbbody">
    <div class="card" style="margin:0 0 12px">
      <h2>第一次用</h2>
      <div class="mini">
        1. 手机打开这个 App，就是控制台<br>
        2. 点下面「控制台」→ 看「扫码登录」，用要当机器人的 QQ 扫<br>
        3. 扫完状态变「在线」，就可以在 QQ 里跟它说话了
      </div>
    </div>
    <div class="card" style="margin:0 0 12px">
      <h2>怎么跟它说话（触发方式）</h2>
      <div class="mini">
        <b>私聊</b> —— 直接发消息就行，但它只理「主人」和白名单里的人，陌生人发什么都不回。<br><br>
        <b>群聊</b> —— 必须 <b>@它</b> 才会说话，普通聊天它不插嘴；而且只在你配置过的群里生效。<br><br>
        <b>关注的人</b> —— 在指定群里，你标记的那几个人说话它会自动接（有 10~15 秒冷却，避免刷屏）。<br><br>
        <b>夜间免打扰</b> —— 默认 03:00–07:00 只有主人能用，其他人会被礼貌拒绝。
      </div>
    </div>

    <div class="card" style="margin:0 0 12px">
      <h2>怎么让它发图</h2>
      <div class="mini">
        图片工具要用<b>命令形式</b>才触发（消息以这些前缀开头）：<br>
        「/来张图」「/搜发」「/搜车牌号」<br><br>
        例子：<br>
        · @它 /来张图 cos<br>
        · @它 /搜发 二次元 插画<br>
        · @它 /搜车牌号 粤B12345<br><br>
        <b>不带 / 的普通聊天不会发图</b>（防止聊天被误判成要图）。<br>
        <b>访客有冷却</b>：非主人每 10~15 秒才能要一次图，主人不受限。<br>
        <b>来源</b>：优先用手机里预抓的图库；没有合适的才去网上搜。<br>
        <b>成人图源</b>：需要主人单独授权，默认关闭。
      </div>
    </div>

    <div class="card" style="margin:0 0 12px">
      <h2>让它动手操作手机（新）</h2>
      <div class="mini">
        有 root 时，它不只会聊天，还能真的去点屏幕、填字、翻页。<br>
        用法就是直接说人话：<br>
        · 「打开哔哩哔哩，搜 安卓」<br>
        · 「把设置里那个护眼模式关掉」<br>
        · 「帮我在微信里回一句马上到」<br><br>

        <b>它是怎么做的</b><br>
        ① 先读界面（拿到按钮文字和坐标）→ ② 按文字点 → ③ 等结果出现再下一步。<br>
        界面读不到控件（网页 / 游戏 / 图片）时，会自动改用 <b>OCR 读屏</b>。<br>
        纯图标按钮（返回、齿轮）可以「教」一次：在控制台里存成模板，以后一直能用。<br><br>

        <b>能做什么</b><br>
        · 打开 App、点按、输入文字、滑动列表、返回<br>
        · 装应用、截图、发短信、调音量、执行命令<br><br>

        <b>做不到什么</b><br>
        · 无 root 完全不行（只能聊天发图）<br>
        · 认不出的图标要你自己裁一次模板<br>
        · 纯图形界面（游戏画面）需要配视觉模型才行<br><br>

        <b>安全提醒</b><br>
        涉及 <b>付款、删除、给别人发消息</b> 时它会先问你确认。<br>
        这组功能只有主人能用，访客看不到。
      </div>
    </div>

    <div class="card" style="margin:0 0 12px">
      <h2>谁能用（主人 / 访客）</h2>
      <div class="mini">
        <b>主人</b>（你在安装时填的那个 QQ 号）<br>
        · 全功能：聊天、发图不限制、能执行命令、装 App、改配置<br>
        · 夜间也能用<br>
        · 可以给别人发权限：私聊发「看权限」查看名单，发「给 123456 r18 权限」/「收回 123456 r18」增减<br><br>
        <b>访客</b>（白名单私聊 / 群里 @它）<br>
        · 纯聊天 + 安全图<br>
        · 要图有冷却（10~15 秒一次）<br>
        · 不能执行命令、不能改配置、看不到日志<br>
        · 夜间不可用<br><br>
        <b>不在名单里的人</b>：私聊不回，群里 @ 也不回（除非在那个群的白名单里）。
      </div>
    </div>

    <div class="card" style="margin:0 0 12px">
      <h2>五个页签</h2>
      <div class="mini">
        <b>对话</b> —— 直接在手机上跟它聊，跟 QQ 里是同一套能力<br>
        <b>状态</b> —— QQ 在线状态、端口、图库数量，每 2 秒自动刷新<br>
        <b>模型</b> —— 填 API Key、换服务商（DeepSeek / OpenAI / 通义 / 本地）<br>
        <b>控制台</b> —— 重启、二维码、抓图、日志<br>
        <b>设置</b> —— 主题、人设、反馈、更多设置
      </div>
    </div>
    <div class="card" style="margin:0 0 12px">
      <h2>换模型 / 填 Key</h2>
      <div class="mini">
        进「模型」页 → 点一个服务商预设 → 填 API Key → 保存<br>
        支持任何 OpenAI 兼容接口，也可以填本地 Ollama 地址。
      </div>
    </div>
    <div class="card" style="margin:0 0 12px">
      <h2>让人设像你想的样子</h2>
      <div class="mini">
        设置 → 人设 → 写它的名字、性格、说话方式 → 保存。<br>
        下一句对话就按新人格回复，不用重启。
      </div>
    </div>
    <div class="card" style="margin:0 0 12px">
      <h2>图库</h2>
      <div class="mini">
        默认只抓普通图源。「深度抓图」可能包含 R18 内容，需要手动开启并确认风险。<br>
        图库每 24 小时自动换一批（删最旧的、抓新的），可在更多设置里调整。
      </div>
    </div>
    <div class="card" style="margin:0">
      <h2>出问题怎么办</h2>
      <div class="mini">
        · 显示离线 → 控制台点「重新生成二维码」再扫<br>
        · 提示需要验证 → 去 NapCat 后台完成短信验证<br>
        · 消息不回 → 看控制台日志尾部，一般是 Key 或网络问题<br>
        · 实在不行 → 设置 → 反馈，写给我
      </div>
      <div class="btns"><button onclick="closeGuide()">知道了</button></div>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
const T="__TOKEN__";
const $=id=>document.getElementById(id);
function toast(m){const t=$("toast");t.textContent=m;t.classList.add("on");setTimeout(()=>t.classList.remove("on"),1800)}

document.querySelectorAll("nav div").forEach(d=>{
  d.onclick=()=>{
    document.querySelectorAll("nav div").forEach(x=>x.classList.remove("on"));
    document.querySelectorAll(".tab").forEach(x=>x.classList.remove("active"));
    d.classList.add("on");
    if(d.dataset.t === "settings" && typeof checkA11y === "function"){ try{ checkA11y(); }catch(e){} }
    $("t-"+d.dataset.t).classList.add("active");
    if(d.dataset.t==="chat"){ setTimeout(function(){ var m=$("msgs"); if(m) m.scrollTop=m.scrollHeight; }, 30); }
    if(d.dataset.t==="status") loadStatus();
    if(d.dataset.t==="model") loadModel();
    if(d.dataset.t==="console"){ loadLog(); loadQR(); }
    if(d.dataset.t==="settings"){ loadSettings(); }
    /* 切页签回到顶部（window / html / body / 各页签都要复位） */
    resetScrollTop();
    document.querySelectorAll(".tab").forEach(function(sec){
      try{ sec.scrollTop = 0; }catch(e){}
    });
  };
});

async function jget(u){
  const ctl = new AbortController();
  const to = setTimeout(function(){ ctl.abort(); }, 8000);
  try{
    const r = await fetch(u+(u.includes("?")?"&":"?")+"token="+T,
                           {cache:"no-store", signal: ctl.signal});
    return await r.json();
  } finally { clearTimeout(to); }
}
async function jpost(u,b){
  const ctl = new AbortController();
  const to = setTimeout(function(){ ctl.abort(); }, 20000);
  try{
    const r = await fetch(u+"?token="+T,{method:"POST",
      headers:{"Content-Type":"application/json", "X-Token": T},
      body:JSON.stringify(b||{}), signal: ctl.signal});
    return await r.json();
  } finally { clearTimeout(to); }
}

/* ---------------- 聊天 ---------------- */
let busy=false;
function addMsg(role, text){
  const d=document.createElement("div");
  d.className="msg "+role;
  d.textContent=text||"";
  $("msgs").appendChild(d);
  $("msgs").scrollTop=$("msgs").scrollHeight;
  return d;
}
function addTool(name){
  const d=document.createElement("div");
  d.className="msg sys";
  d.innerHTML='<span class="tool">🔧 '+name+'</span>';
  $("msgs").appendChild(d);
  $("msgs").scrollTop=$("msgs").scrollHeight;
}
async function sendMsg(){
  const inp=$("inp");
  const t=inp.value.trim();
  if(!t||busy) return;
  inp.value=""; inp.style.height="44px";
  addMsg("me", t);
  const bubble=addMsg("ai","");
  bubble.classList.add("cursor");
  busy=true; $("send").disabled=true;
  let acc="", buf="";
  try{
    const r=await fetch("/api/stream?token="+T,{method:"POST",body:t});
    if(!r.ok || !r.body) throw new Error("HTTP "+r.status);
    const reader=r.body.getReader();
    const dec=new TextDecoder();
    while(true){
      const {value,done}=await reader.read();
      if(done) break;
      buf+=dec.decode(value,{stream:true});
      let idx;
      while((idx=buf.indexOf("\n\n"))>=0){
        const raw=buf.slice(0,idx); buf=buf.slice(idx+2);
        let ev="message", data="";
        raw.split("\n").forEach(line=>{
          if(line.startsWith("event: ")) ev=line.slice(7).trim();
          else if(line.startsWith("data: ")) data+=line.slice(6);
        });
        if(!data) continue;
        let obj={}; try{obj=JSON.parse(data)}catch(e){}
        if(ev==="text" && obj.t){ acc+=obj.t; bubble.textContent=acc;
          $("msgs").scrollTop=$("msgs").scrollHeight; }
        else if(ev==="tool" && obj.name){ addTool(obj.name); }
        else if(ev==="err"){ addMsg("sys","出错："+(obj.e||"")); }
        else if(ev==="done" && obj.text && !acc){ acc=obj.text; bubble.textContent=acc; }
      }
    }
    if(!acc) bubble.textContent="（没有返回内容）";
  }catch(e){
    bubble.textContent="连接失败："+e.message;
  }finally{
    bubble.classList.remove("cursor");
    busy=false; $("send").disabled=false;
    $("msgs").scrollTop=$("msgs").scrollHeight;
  }
}
$("inp").addEventListener("keydown",e=>{
  if(e.key==="Enter" && !e.shiftKey){ e.preventDefault(); sendMsg(); }
});
$("inp").addEventListener("input",e=>{
  const el=e.target; el.style.height="44px"; el.style.height=Math.min(el.scrollHeight,120)+"px";
});

/* ---------------- 状态 ---------------- */
let _gal = {ts:0};

/* 顶部状态：每 2 秒刷一次，不管在哪个页签都更新 */
async function pollQQ(){
  if(document.hidden) return;
  try{
    const d=await jget("/api/qq");
    const on=d.online===true;
    $("dot").className="dot "+(on?"on":"off");
    $("hdr").textContent=on?"在线":"离线";
    $("hdr").style.color=on?"#3fb950":"#f85149";
    if($("t-status").classList.contains("active")) fillStatus(d);
    else window._lastQQ = d;
  }catch(e){
    $("dot").className="dot off";
    $("hdr").textContent="连接失败";
    $("hdr").style.color="#f85149";
  }
}


/* 手动刷新：在线状态 + 图库，立即生效 */
async function refreshNow(){
  const b = document.getElementById("btn-refresh");
  if(b) b.classList.add("spin");
  try{
    _gal.ts = 0;
    await pollQQ();
    await loadGallery();
    if($("t-status") && $("t-status").classList.contains("active")) fillStatus(window._lastQQ);
    toast("已刷新");
  }catch(e){
    toast("刷新失败");
  }finally{
    setTimeout(function(){ if(b) b.classList.remove("spin"); }, 500);
  }
}

function fillStatus(d){
  if(!d) return;
  const on=d.online===true;
  const PHASE = {
    "": "",
    waiting_qrcode: "等待扫码",
    generating_qrcode: "生成二维码中",
    qrcode_scanned: "已扫码，初始化中",
    initializing: "初始化中",
    offline: "离线",
    reconnecting: "重连中",
    captcha: "需要短信验证（去 NapCat 后台）",
    verification: "需要安全验证（去 NapCat 后台）",
    new_device: "新设备验证（去 NapCat 后台）"
  };
  let txt = on ? "已登录" : "未登录";
  const ph = PHASE[d.nap_phase] || "";
  if(!on && ph) txt = ph;
  $("s-qq").textContent = txt;
  $("s-qq").style.color = on ? "#3fb950" : (d.nap_state === "verify" ? "#d29922" : "#f85149");
  $("s-ports").textContent=(d.ports||[]).join(" / ")||"无";
  $("s-proc").textContent=(d.bot??"?")+" / "+(d.proot??"?");
  $("s-mode").textContent=(d.mode||"—").toUpperCase();
  const t=document.getElementById("s-ts");
  if(t) t.textContent=new Date().toLocaleTimeString("zh-CN",{hour12:false});
}

/* 图库数字不用刷太勤 */
async function loadGallery(){
  if(document.hidden) return;
  if(Date.now()-_gal.ts < 10000) return;
  _gal.ts=Date.now();
  try{
    const m=await jget("/api/gallery");
    $("s-r18").textContent="cos "+(m.cos??0)+" · set "+(m.set??0)+" · manga "+(m.manga??0)+"（共 "+(m.total??0)+"）";
    $("s-safe").textContent=(m.safe??0)+" 张";
    $("s-mem").textContent=(m.mem_mb??"?")+" MB 可用";
  }catch(e){}
}

async function loadStatus(){
  await pollQQ();
  fillStatus(window._lastQQ);
  await loadGallery();
}

/* ---------------- 模型 ---------------- */
async function loadModel(){
  try{
    const d=await jget("/api/model");
    $("m-prov").textContent=d.provider||"—";
    $("m-model").textContent=d.model||"—";
    $("m-key").innerHTML=d.key_set?('<span class="tag ok">已配置 '+d.key_hint+'</span>'):'<span class="tag err">未配置</span>';
    $("m-lat").textContent=d.last_latency?d.last_latency+" s":'—';
    $("m-err").innerHTML=d.last_error?('<span class="tag err">'+String(d.last_error).slice(0,60)+'</span>'):'<span class="tag ok">无</span>';
    $("m-cool").innerHTML=d.cooldown>0?('<span class="tag warn">冷却 '+d.cooldown+'s</span>'):'<span class="tag ok">正常</span>';
    if(!$("c-url").value) $("c-url").value=d.base_url||"";
    if(!$("c-model").value) $("c-model").value=d.model||"";
    if(!$("c-steps").value) $("c-steps").value=d.max_steps||"";
    if(!$("c-tokens").value) $("c-tokens").value=d.max_tokens||"";
  }catch(e){}
}
const PRESETS={
  deepseek:{url:"https://api.deepseek.com",model:"deepseek-chat"},
  openai:{url:"https://api.openai.com/v1",model:"gpt-4o-mini"},
  qwen:{url:"https://dashscope.aliyuncs.com/compatible-mode/v1",model:"qwen-plus"},
  ollama:{url:"http://127.0.0.1:11434/v1",model:"qwen2.5:7b"}
};
function preset(k){
  const p=PRESETS[k]; if(!p) return;
  $("c-url").value=p.url; $("c-model").value=p.model;
  toast("已填入"+k+"的地址，记得保存");
}
function toggleKey(){const k=$("c-key");k.type=k.type==="password"?"text":"password"}
async function saveCfg(){
  const body={base_url:$("c-url").value.trim(),model:$("c-model").value.trim(),
              max_steps:Number($("c-steps").value||0),max_tokens:Number($("c-tokens").value||0)};
  const k=$("c-key").value.trim(); if(k) body.api_key=k;
  const d=await jpost("/api/config",body);
  if(d.ok){toast("已保存");$("c-key").value="";loadModel()}else toast("保存失败："+(d.error||""))
}

/* ---------------- 控制台 ---------------- */
async function act(a){
  toast("执行中…");
  const d=await jpost("/api/console",{action:a});
  toast(d.ok?("完成："+(d.msg||a)):("失败："+(d.error||a)));
  if(a==="restart_bot"||a==="reboot_bot") setTimeout(loadStatus,3000);
  if(a==="stats") $("log").textContent=JSON.stringify(d.data,null,2);
}
async function loadLog(){
  try{
    const d=await jget("/api/log?lines=60");
    $("log").textContent=(d.lines||[]).join("\n")||"(空)";
  }catch(e){$("log").textContent="读取失败"}
}

/* ---------------- 二维码 ---------------- */
let qlast="";
async function loadQR(force){
  const hint=$("qrhint"), qimg=$("qrimg"), st=$("qrstat");
  try{
    const d=await jget("/api/qr_url");
    if(d.online && !d.generating){
      if(st) st.textContent="\u2705 已登录，无需扫码";
      if(hint) hint.textContent="QQ 已在线，不需要二维码";
      window._qrGenerating = false;
      if(qimg){ qimg.removeAttribute("src"); qimg.style.display="none"; }
      return;
    }
    window._qrGenerating = !!d.generating;
    let msg="等协议端出码…";
    if(d.generating){
      const w = d.waited >= 0 ? d.waited : 0;
      msg = "正在重启协议端并生成二维码… 已等待 " + w + " 秒（约需 40~70 秒，别离开这一页）";
    }
    else if(d.nap_state==="verify") msg="QQ 要求短信/安全验证，请在 NapCat 后台完成，再点「重新生成二维码」";
    else if(d.nap_phase==="qrcode_scanned") msg="已扫码，正在初始化…";
    else if(!d.url) msg="还没生成二维码 —— 点「重新生成二维码」";
    if(hint) hint.textContent=msg;
    if(!d.url){ if(st) st.textContent=msg; if(qimg) qimg.style.display="none"; return; }
    if(force || d.url!==qlast){
      qlast=d.url;
      if(qimg){ qimg.style.display=""; qimg.src="/api/qr.png?token="+T+"&t="+Date.now(); }
    }
    const age=d.age>=0?d.age:0;
    if(st) st.textContent = age<90 ? ("有效（"+age+" 秒前生成）") : ("可能过期（"+age+" 秒），请点刷新");
  }catch(e){}
}


/* ---------------- R18 抓图开关 ---------------- */
async function loadSettings(){
  try{
    const d=await jget("/api/settings");
    const on=!!d.r18_prefetch;
    const sw=$("s-r18sw"), btn=$("btn-r18");
    if(sw){
      sw.innerHTML=on?'<span class="tag err">已开启</span>':'<span class="tag ok">已关闭</span>';
      const hint=document.getElementById("morehint");
      if(hint) hint.textContent = on ? "当前：深度抓图（可能包含 R18 内容）" : "当前：普通抓图";
    }
    if(btn){
      btn.textContent = on ? "关闭深度抓图" : "开启深度抓图";
      btn.className = on ? "danger" : "";
    }
  }catch(e){}
}

/* ---------------- 图库自动换新 ---------------- */
let _rotOn = true;
async function loadRotate(){
  try{
    const d = await jget("/api/settings");
    _rotOn = !!d.rotate_enabled;
    const sw = $("s-rotsw"), btn = $("btn-rot");
    if(sw) sw.innerHTML = _rotOn ? '<span class="tag ok">已开启</span>'
                                 : '<span class="tag err">已关闭</span>';
    if(btn){ btn.textContent = _rotOn ? "关闭自动换新" : "开启自动换新";
             btn.className = _rotOn ? "danger" : ""; }
    const q = await jget("/api/qq");
    const fmt = t => t ? new Date(t*1000).toLocaleString("zh-CN",{hour12:false}) : "还没换过";
    if($("rot-last")) $("rot-last").textContent = fmt(q.rotate_last);
    if($("rot-total")) $("rot-total").textContent = (q.rotate_total||0) + " 张";
  }catch(e){}
}
async function toggleRotate(){
  const d = await jpost("/api/settings", {rotate_enabled: !_rotOn});
  if(d.ok){ toast(_rotOn ? "已关闭自动换新" : "已开启自动换新"); loadRotate(); }
  else toast("保存失败");
}
async function rotateNow(){
  if(!confirm("现在就换一批？\n会删掉最旧的一批图，再抓新的补上")) return;
  toast("换新中，稍等…");
  const r = await jpost("/api/console", {action:"rotate"});
  toast(r.ok ? "已换新" : ("失败：" + (r.error||"")));
  loadRotate();
}


/* ---------------- 人设 ---------------- */
let _defPersona = "";
async function openPersona(){
  openOverlay("personapage");
  try{
    const d = await jget("/api/persona");
    _defPersona = d.default || "";
    $("personaText").value = d.persona || "";
    $("personaHint").textContent = d.persona ? "当前：自定义人设" : "当前：默认风格（没填）";
  }catch(e){}
}
function closePersona(){ closeOverlay("personapage"); }
function fillDefaultPersona(){ $("personaText").value = _defPersona; }
async function savePersona(){
  const t = ($("personaText").value || "").trim();
  const d = await jpost("/api/persona", {persona: t});
  if(d.ok){
    $("personaHint").textContent = t ? "已保存，下一句对话生效" : "已清空，回到默认风格";
    toast(t ? "人设已保存" : "已恢复默认风格");
  }else{ toast("保存失败：" + (d.error||"")); }
}
async function clearPersona(){
  if(!confirm("清空人设，回到默认风格？")) return;
  $("personaText").value = "";
  await savePersona();
}

/* ---------------- 使用说明（首次弹窗） ---------------- */
const GUIDE_KEY = "guide_seen_v1";
function openGuide(){ openOverlay("guidepage"); }
function closeGuide(){
  closeOverlay("guidepage");
  try{ localStorage.setItem(GUIDE_KEY, "1"); }catch(e){}
}
function maybeShowGuide(){
  let seen = null;
  try{ seen = localStorage.getItem(GUIDE_KEY); }catch(e){}
  if(!seen){ setTimeout(openGuide, 900); }
}

/* ---------------- 备份 / 恢复 / 更新 ---------------- */
async function doBackup(){
  const r = await jpost("/api/console", {action:"backup"});
  toast(r.ok ? ("已备份：" + (r.msg||"")) : ("备份失败：" + (r.error||"")));
  loadBackups();
}
async function doRestore(){
  if(!confirm("用最新备份覆盖当前配置？\n当前配置会另存一份 .bak")) return;
  const r = await jpost("/api/console", {action:"restore"});
  toast(r.ok ? ("已恢复：" + (r.msg||"")) : ("恢复失败：" + (r.error||"")));
}
async function loadBackups(){
  try{
    const d = await jget("/api/backups");
    const n = (d.backups||[]).length;
    const el = $("bkinfo");
    if(!el) return;
    if(!n){ el.textContent = "还没有备份"; return; }
    const b = d.backups[0];
    el.textContent = "已有 " + n + " 个备份，最新：" + b.name +
      "（" + Math.round(b.size/1024) + " KB）";
  }catch(e){}
}
async function checkUpdate(){
  try{
    const d = await jget("/api/version");
    $("ver").textContent = d.local || "—";
    $("vernew").textContent = d.remote ? d.remote : (d.url ? "读取失败" : "未配置更新地址");
    toast(d.has_update ? ("有新版本：" + d.remote) : "已是最新");
  }catch(e){ toast("检查失败"); }
}


/* 打开覆盖页时锁住底层页面滚动，避免「滑一下页面跟着跑」 */

/* 把「所有可能的滚动容器」都拉回顶部。
   只调 window.scrollTo 不够：body 一旦有 overflow 就会自己变成滚动容器，
   它的 scrollTop 是独立保存的，切页签时会残留。 */
function resetScrollTop(){
  try{
    var els = [document.scrollingElement, document.documentElement, document.body];
    for(var i=0;i<els.length;i++){
      var e = els[i];
      if(e){ e.scrollTop = 0; e.scrollLeft = 0; }
    }
    window.scrollTo(0, 0);
  }catch(e){}
}

function lockBody(on){
  try{
    if(on){ window._scrollY = window.scrollY || 0; document.body.style.overflow = "hidden"; }
    else { document.body.style.overflow = ""; window.scrollTo(0, window._scrollY || 0); }
  }catch(e){}
}
let _ovStack = [];
function openOverlay(id){
  var el = typeof id === "string" ? $(id) : id;
  if(!el) return;
  var name = (typeof id === "string") ? id : (el.id || "");
  if(el.classList.contains("open")) return;
  el.classList.add("open");
  lockBody(true);
  var body = el.querySelector(".fbbody");
  if(body) body.scrollTop = 0;
  _ovStack.push(name);
  try{ history.pushState({ov: name}, ""); }catch(e){}
}

function _closeTopOverlay(){
  var name = _ovStack.pop();
  if(!name) return false;
  var el = $(name);
  if(el) el.classList.remove("open");
  if(!_ovStack.length) lockBody(false);
  resetScrollTop();
  return true;
}

// 安卓返回键 / 侧滑返回：优先关浮层，而不是退出 App
window.addEventListener("popstate", function(){
  if(_ovStack.length){
    _closeTopOverlay();
  }
});
function closeOverlay(id){
  var el = typeof id === "string" ? $(id) : id;
  if(el){ el.classList.remove("open"); }
  var name = (typeof id === "string") ? id : (el ? el.id : "");
  _ovStack = _ovStack.filter(function(x){ return x !== name; });
  if(!_ovStack.length) lockBody(false);
  resetScrollTop();
}


/* ---------------- 深度抓图白名单 ---------------- */
async function loadWhitelist(){
  try{
    const d = await jget("/api/settings");
    const u = $("wuids"), g = $("wgroups");
    if(u) u.value = (d.r18_allowed_uids||[]).join(", ");
    if(g) g.value = (d.r18_allowed_groups||[]).join(", ");
    const box = $("r18white");
    if(box) box.classList.toggle("off", !d.r18_prefetch);
    const h = $("whint");
    if(h) h.textContent = d.r18_prefetch
      ? ( (d.r18_allowed_uids||[]).length + (d.r18_allowed_groups||[]).length
          ? "当前已配置白名单" : "⚠️ 白名单为空：打开深度抓图后谁都不能用" )
      : "深度抓图关闭中，白名单暂不生效";
  }catch(e){}
}
async function saveWhitelist(){
  const u = ($("wuids").value||"").replace(/\n/g, ",");
  const g = ($("wgroups").value||"").replace(/\n/g, ",");
  const d = await jpost("/api/settings", {
    r18_allowed_uids: u.split(",").map(x=>x.trim()).filter(Boolean),
    r18_allowed_groups: g.split(",").map(x=>x.trim()).filter(Boolean)
  });
  if(d.ok){ toast("白名单已保存"); loadWhitelist(); }
  else toast("保存失败");
}

/* ---------------- 自动任务 ---------------- */
let _tasks = [];
let _taskState = {};

function a11yBridge(){
  return (typeof Android !== "undefined" && Android) ? Android : null;
}
function checkA11y(){
  const el = $("a11ystate");
  const br = a11yBridge();
  if(!br || typeof br.a11yEnabled !== "function"){
    if(el) el.textContent = "状态：需要在手机 App 里打开（浏览器看不到）";
    return;
  }
  let on = false;
  try{ on = br.a11yEnabled(); }catch(e){}
  if(el){
    el.textContent = on ? "状态：已开启 ✅" : "状态：没开 ❌ 点下面按钮去开";
    el.style.color = on ? "#3fb950" : "#f0883e";
  }
}
function openA11y(){
  const br = a11yBridge();
  if(br && typeof br.openA11y === "function"){
    br.openA11y();
    toast("去「已下载的服务」里找到 Arkstar 打开");
  }else{
    toast("请在手机设置 → 无障碍 手动打开 Arkstar");
  }
}

function openTasks(){
  openOverlay("taskpage");
  loadTasks();
}
function closeTasks(){ closeOverlay("taskpage"); }

function _fmtEvery(m){
  m = parseInt(m || 60, 10) || 60;
  if(m % 1440 === 0) return "每 " + (m / 1440) + " 天";
  if(m % 60 === 0) return "每 " + (m / 60) + " 小时";
  if(m > 90) return "每 " + (m / 60).toFixed(1) + " 小时";
  return "每 " + m + " 分钟";
}

function _taskDesc(t){
  const when = (t.type === "interval") ? _fmtEvery(t.every) : ("每天 " + (t.at || "08:00"));
  const what = (t.action === "shell") ? "执行命令" : "让 AI 去做";
  if(t.action === "shell") return when + " · " + what + " · 不回消息";
  let to = t.target ? (t.is_group ? ("群 " + t.target) : ("QQ " + t.target)) : "发给我";
  return when + " · " + what + " · " + to;
}

function _nextRun(t){
  const ts = _taskState[t.id];
  if(!ts) return "";
  const now = Date.now() / 1000;
  if(t.type === "interval"){
    const next = ts + (parseInt(t.every || 60, 10) * 60);
    const left = Math.max(0, next - now);
    if(left < 60) return "下次 " + Math.ceil(left) + " 秒后";
    if(left < 3600) return "下次 " + Math.ceil(left / 60) + " 分钟后";
    return "下次 " + (left / 3600).toFixed(1) + " 小时后";
  }
  // 每天：算到今天的 HH:MM
  const parts = (t.at || "08:00").split(":");
  const d = new Date();
  d.setHours(parseInt(parts[0] || 8, 10), parseInt(parts[1] || 0, 10), 0, 0);
  let diff = d.getTime() / 1000 - now;
  if(diff < 0) diff += 86400;
  if(diff < 3600) return "下次 " + Math.ceil(diff / 60) + " 分钟后";
  return "下次 " + (diff / 3600).toFixed(1) + " 小时后";
}

function renderTasks(){
  const box = $("tasklist");
  if(!box) return;
  if(!_tasks.length){
    box.innerHTML = '<div class="mini">还没有任务，下面新建一个。</div>';
    return;
  }
  box.innerHTML = _tasks.map(function(t, i){
    const on = t.on !== false;
    const tag = on ? '<span class="tag ok">开着</span>' : '<span class="tag err">暂停</span>';
    const txt = (t.content || "").replace(/[<>&]/g, function(c){
      return {"<":"&lt;", ">":"&gt;", "&":"&amp;"}[c];
    }).slice(0, 60);
    const last = _taskState[t.id] ? new Date(_taskState[t.id] * 1000) : null;
    const lastTxt = last
      ? ("上次 " + (last.getMonth() + 1) + "/" + last.getDate() + " " +
         String(last.getHours()).padStart(2, "0") + ":" +
         String(last.getMinutes()).padStart(2, "0"))
      : "还没跑过";
    return '<div class="card" style="margin:0 0 10px">' +
      '<div class="row"><span>' + tag + ' ' + _taskDesc(t) + '</span></div>' +
      '<div class="mini" style="margin:8px 0 6px">' + txt + '</div>' +
      '<div class="mini" style="margin:0 0 10px;color:#6e7781">' + lastTxt +
        (on ? ("　·　" + _nextRun(t)) : "") + '</div>' +
            '<div style="display:grid;grid-template-columns:1fr 1fr 1fr 1fr;gap:8px">' +
        '<button style="width:100%;height:46px;padding:0;font-size:13px;box-sizing:border-box;line-height:1" onclick="runTask(' + i + ')">执行</button>' +
        '<button style="width:100%;height:46px;padding:0;font-size:13px;box-sizing:border-box;line-height:1" onclick="editTask(' + i + ')">编辑</button>' +
        '<button style="width:100%;height:46px;padding:0;font-size:13px;box-sizing:border-box;line-height:1" onclick="toggleTask(' + i + ')">' + (on ? "暂停" : "启用") + '</button>' +
        '<button style="width:100%;height:46px;padding:0;font-size:13px;box-sizing:border-box;line-height:1;background:#3d1b1b;color:#ffb4b4" onclick="delTask(' + i + ')">删除</button>' +
      '</div></div>';
  }).join("");
}

async function runTask(i){
  const t = _tasks[i];
  if(!t) return;
  if(!confirm("现在就跑一次？\n\n" + ((t.content || "").slice(0, 40)))){
    return;
  }
  try{
    const d = await jpost("/api/task_run", { id: t.id });
    toast(d.ok ? (d.msg || "已排队") : (d.msg || d.error || "失败"));
    if(d.ok){
      setTimeout(loadTasks, 3000);
    }
  }catch(e){ toast("请求失败"); }
}

async function loadTasks(){
  try{
    const d = await jget("/api/tasks");
    _tasks = d.tasks || [];
    _taskState = d.state || {};
    renderTasks();
  }catch(e){
    const box = $("tasklist");
    if(box) box.innerHTML =
      '<div class="mini">读取失败（' + e + '）</div>' +
      '<div class="btns" style="margin-top:10px">' +
        '<button onclick="loadTasks()">重试</button>' +
      '</div>';
  }
}

async function saveTasks(list){
  try{
    const d = await jpost("/api/tasks", { tasks: list });
    if(d.ok){ _tasks = d.tasks || []; renderTasks(); return true; }
    toast(d.msg || "保存失败");
  }catch(e){ toast("保存失败"); }
  return false;
}

function toggleTask(i){
  const t = _tasks[i];
  if(!t) return;
  const list = _tasks.slice();
  list[i] = Object.assign({}, t, { on: !(t.on !== false) });
  saveTasks(list);
}

function delTask(i){
  if(!confirm("删掉这个任务？")) return;
  const list = _tasks.slice();
  list.splice(i, 1);
  saveTasks(list);
}

let _editId = null;

function editTask(i){
  const t = _tasks[i];
  if(!t) return;
  _editId = t.id;
  const set = function(id, v){ const el = $(id); if(el) el.value = v; };
  set("ts-type", t.type || "daily");
  set("ts-at", t.at || "08:30");
  set("ts-every", t.every || 60);
  set("ts-action", t.action || "prompt");
  set("ts-target", t.target || "");
  set("ts-content", t.content || "");
  const g = $("ts-group"); if(g) g.checked = !!t.is_group;
  const out = $("ts-sendout"); if(out) out.checked = !!t.send_out;
  const b = $("ts-submit"); if(b) b.textContent = "保存修改";
  const h = $("tshint"); if(h) h.textContent = "正在编辑已有任务，改完点「保存修改」";
  toast("已载入，往下看表单");
}

function _resetForm(){
  _editId = null;
  const b = $("ts-submit"); if(b) b.textContent = "添加任务";
  const h = $("tshint"); if(h) h.textContent = "";
  const c = $("ts-content"); if(c) c.value = "";
}

async function addTask(){
  const type = ($("ts-type") && $("ts-type").value) || "daily";
  const at = (($("ts-at") && $("ts-at").value) || "").trim() || "08:00";
  const every = parseInt((($("ts-every") && $("ts-every").value) || "60"), 10) || 60;
  const action = ($("ts-action") && $("ts-action").value) || "prompt";
  const target = (($("ts-target") && $("ts-target").value) || "").trim();
  const isGroup = !!($("ts-group") && $("ts-group").checked);
  const content = (($("ts-content") && $("ts-content").value) || "").trim();
  const hint = $("tshint");

  if(!content){ if(hint) hint.textContent = "内容不能为空"; return; }
  if(_tasks.length >= 20){ if(hint) hint.textContent = "最多 20 个任务"; return; }
  if(target && !/^\d{5,12}$/.test(target)){
    if(hint) hint.textContent = "QQ 号/群号要纯数字"; return;
  }

  const sendOut = !!($("ts-sendout") && $("ts-sendout").checked);
  const item = {
    id: _editId || ("t" + Date.now()), on: true, type: type, at: at, every: every,
    action: action, is_group: isGroup, target: target, content: content,
    send_out: sendOut
  };
  let list;
  if(_editId){
    list = _tasks.map(function(t){ return t.id === _editId ? item : t; });
  }else{
    list = _tasks.slice();
    list.push(item);
  }
  const editing = !!_editId;
  const ok = await saveTasks(list);
  if(ok){
    if(hint) hint.textContent = editing ? "已保存修改" : "已添加";
    _resetForm();
    toast(editing ? "已保存修改" : "任务已添加");
  }
}

function openMore(){
  openOverlay("morepage");
  loadSettings();
  loadBackups();
  loadRotate();
  jget("/api/version").then(function(d){
    if($("ver")) $("ver").textContent = d.local || "—";
    if($("vernew")) $("vernew").textContent = d.remote || (d.url ? "读取失败" : "—");
  }).catch(function(){});
}
function closeMore(){ closeOverlay("morepage"); }

function askR18(){
  const on = $("btn-r18") && $("btn-r18").className === "danger";
  if(on){ setR18(false); return; }        // 已开启 -> 直接关
  $("r18modal").classList.add("open");    // 未开启 -> 先弹风险
}
function closeR18(){ $("r18modal").classList.remove("open"); }
async function setR18(v){
  const d=await jpost("/api/settings",{r18_prefetch:!!v});
  closeR18();
  if(d.ok){
    toast(v ? "已开启深度抓图（可能含 R18 内容）" : "已关闭深度抓图");
    loadSettings();
    loadWhitelist();
  }else{
    toast("保存失败：" + (d.error||""));
  }
}

/* ---------------- 主题 / 反馈 ---------------- */
const THEMES={
  dark:{bg:"#0d1117",card:"#161b22",line:"#26303d",fg:"#e6edf3",dim:"#8b949e",
        hdr:"rgba(13,17,23,.97)",nav:"rgba(16,22,29,.99)",input:"#070a0e",log:"#050809"},
  light:{bg:"#f5f7fa",card:"#ffffff",line:"#dfe4ea",fg:"#1b2430",dim:"#6b7684",
        hdr:"rgba(245,247,250,.97)",nav:"rgba(255,255,255,.99)",input:"#e7ebf0",log:"#d9e0e8"},
  cyan:{bg:"#1b4f5d",card:"#25606f",line:"#3a7d90",fg:"#f2fdff",dim:"#c3e2e8",
        hdr:"rgba(27,79,93,.97)",nav:"rgba(31,88,103,.99)",input:"#154350",log:"#113b47"}
};
function applyTheme(name, quiet){
  const t=THEMES[name]; if(!t) return;
  const r=document.documentElement.style;
  r.setProperty("--bg",t.bg); r.setProperty("--card",t.card); r.setProperty("--line",t.line);
  r.setProperty("--fg",t.fg); r.setProperty("--dim",t.dim);
  r.setProperty("--hdr",t.hdr); r.setProperty("--nav",t.nav);
  r.setProperty("--input",t.input); r.setProperty("--log",t.log);
  document.body.style.background=t.bg; document.body.style.color=t.fg;
  localStorage.setItem("theme",name);
  document.querySelectorAll("#themes .th").forEach(b=>b.classList.toggle("on",b.dataset.t===name));
  if(!quiet) toast("已切换到"+({dark:"深色",light:"浅色",cyan:"青色"}[name])+"主题");
}
document.querySelectorAll("#themes .th").forEach(b=>{
  b.onclick=()=>applyTheme(b.dataset.t);
});
(function(){ applyTheme(localStorage.getItem("theme")||"dark", true); })();


/* 看主页：优先用 B 站 App 打开，没装再退回网页 */
function openBili(ev){
  var web = "__BILI_URL__";
  var m = web.match(/(\d{5,})/);
  var uid = m ? m[1] : "";
  if (window.Android && Android.openApp) {
    if (ev) ev.preventDefault();
    var appUrl = uid ? ("bilibili://space/" + uid) : "bilibili://";
    Android.openApp(appUrl, web);
    return false;
  }
  return true;   // 电脑浏览器里保持普通链接
}

function openFb(){
  openOverlay("fbpage"); $("fbst").textContent="";
  setTimeout(()=>$("fb").focus(),260);
}
function closeFb(){ $("fbpage").classList.remove("open"); }

async function sendFeedback(){
  const t=$("fb").value.trim();
  if(!t){ toast("先写点内容"); return; }
  $("fbst").textContent="提交中…";
  try{
    const d=await jpost("/api/feedback",{text:t});
    if(d.ok && d.sent){ $("fbst").innerHTML="✅ 已发给我了，谢谢你的反馈！<br><span class=\"mini\">问题会尽快看，可以点左上角返回</span>"; $("fb").value=""; }
    else if(d.ok){ $("fbst").innerHTML="⚠️ 已保存，稍后会自动发给我"+(d.error?("<br><span class=\"mini\">"+d.error+"</span>"):""); $("fb").value=""; }
    else { $("fbst").textContent="❌ "+(d.error||"失败"); }
  }catch(e){ $("fbst").textContent="❌ "+e.message; }
}

loadStatus();
loadSettings();
maybeShowGuide();
setInterval(pollQQ, 2000);
setInterval(loadGallery, 15000);
document.addEventListener("visibilitychange", ()=>{ if(!document.hidden) { pollQQ(); loadGallery(); } });
let _qrTick=0;
setInterval(()=>{
  if(!$("t-console").classList.contains("active")) return;
  _qrTick++;
  var fast = window._qrGenerating ? 1 : 2;   // 生成中每 2 秒查一次
  if(_qrTick % fast === 0) loadQR();
},2000);
</script>
</body>
</html>
"""

APP = """<!doctype html><html lang=zh><meta charset=utf-8>
<title>Arkstar</title>
<meta name=viewport content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name=theme-color content="#0d1117">
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%;margin:0;background:#0d1117;color:#e6edf3;
  font-family:system-ui,-apple-system,"PingFang SC","Noto Sans CJK SC",sans-serif}
#wrap{display:flex;flex-direction:column;height:100%}
header{padding:12px 14px;background:#161b22;border-bottom:1px solid #21262d;
  display:flex;align-items:center;gap:10px;position:sticky;top:0;z-index:5}
#title{font-weight:700;font-size:16px}
#dot{width:9px;height:9px;border-radius:50%;background:#f85149;transition:.3s}
#dot.on{background:#3fb950;box-shadow:0 0 8px #3fb950}
#stat{margin-left:auto;font-size:12px;color:#8b949e;max-width:46%;text-align:right;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#chips{display:flex;gap:8px;overflow-x:auto;padding:10px 12px;background:#0d1117;
  border-bottom:1px solid #21262d;scrollbar-width:none}
#chips::-webkit-scrollbar{display:none}
.chip{flex:0 0 auto;padding:9px 14px;border-radius:999px;background:#21262d;color:#c9d1d9;
  font-size:13px;border:1px solid #30363d;user-select:none}
.chip:active{background:#30363d}
#chat{flex:1;overflow-y:auto;padding:12px 12px 4px;display:flex;flex-direction:column;gap:10px}
.msg{max-width:88%;padding:10px 13px;border-radius:14px;font-size:14.5px;line-height:1.55;
  white-space:pre-wrap;word-break:break-word;animation:in .18s ease}
@keyframes in{from{opacity:0;transform:translateY(4px)}to{opacity:1}}
.me{align-self:flex-end;background:#1f6feb;color:#fff;border-bottom-right-radius:4px}
.ai{align-self:flex-start;background:#161b22;border:1px solid #21262d;border-bottom-left-radius:4px}
.sys{align-self:center;background:transparent;color:#8b949e;font-size:12.5px;
  border:1px dashed #30363d;padding:8px 12px;border-radius:12px;max-width:94%;
  white-space:pre-wrap;text-align:left}
.tool{align-self:flex-start;color:#8b949e;font-size:12.5px;font-family:ui-monospace,monospace;
  background:#0f141b;border-left:2px solid #1f6feb;padding:6px 10px;border-radius:6px;
  max-width:92%;white-space:pre-wrap;word-break:break-all}
#bar{display:flex;gap:8px;padding:10px 12px;background:#161b22;border-top:1px solid #21262d;
  padding-bottom:calc(10px + env(safe-area-inset-bottom))}
#in{flex:1;resize:none;height:44px;max-height:120px;padding:11px 13px;border-radius:12px;
  border:1px solid #30363d;background:#0d1117;color:#e6edf3;font-size:15px;outline:none}
#in:focus{border-color:#1f6feb}
#send{width:64px;border:0;border-radius:12px;background:#238636;color:#fff;font-size:15px;font-weight:600}
#send:disabled{background:#30363d;color:#8b949e}
.spin{display:inline-block;width:12px;height:12px;border:2px solid #8b949e;
  border-top-color:#1f6feb;border-radius:50%;animation:sp .7s linear infinite;vertical-align:-1px}
@keyframes sp{to{transform:rotate(360deg)}}
</style>
<div id=wrap>
  <header>
    <span id=dot></span><span id=title>Arkstar</span>
    <span id=stat>连接中…</span>
  </header>
  <div id=chips>
    <div class=chip data-a=status>状态</div>
    <div class=chip data-a=shot>截图</div>
    <div class=chip data-a=qr>二维码</div>
    <div class=chip data-a=restart_bot>重启 Bot</div>
    <div class=chip data-a=restart_napcat>重启 NapCat</div>
    <div class=chip data-a=selinux>修 SELinux</div>
    <div class=chip data-a=mode_j>切 J 模式</div>
    <div class=chip data-a=mode_e>切 E 模式</div>
    <div class=chip data-a=mode_normal>正常</div>
    <div class=chip data-a=clear>清屏</div>
  </div>
  <div id=chat></div>
  <div id=bar>
    <textarea id=in placeholder="让 AI 做什么…" rows=1></textarea>
    <button id=send>发送</button>
  </div>
</div>
<script>
const T="__TOKEN__";
const chat=document.getElementById('chat'), send=document.getElementById('send'),
      inp=document.getElementById('in'), dot=document.getElementById('dot'),
      stat=document.getElementById('stat');
let busy=false;
function add(cls,text){const d=document.createElement('div');d.className='msg '+cls;
  d.textContent=text||'';chat.appendChild(d);chat.scrollTop=chat.scrollHeight;return d;}
function sys(t){add('sys',t)}
function setOn(ok,txt){dot.className=ok?'on':'';stat.textContent=txt||''}
let lastPing=0;
async function ping(){
  const t0=Date.now();
  try{
    const r=await fetch('/api/control?token='+T+'&action=ping',{cache:'no-store'});
    if(r.ok){setOn(true,'已连接 · '+((Date.now()-t0))+'ms');return true}
  }catch(e){}
  setOn(false,'未连接（服务未启动？）');return false;
}
async function act(a){
  if(a==='clear'){chat.innerHTML='';sys('已清屏');return;}
  if(a==='qr'){showQR();return;}
  if(a==='mode_j'){await ctl('mode','j');return;}
  if(a==='mode_e'){await ctl('mode','e');return;}
  if(a==='mode_normal'){await ctl('mode','normal');return;}
  const d=add('sys','· '+a+' …');
  try{
    const r=await fetch('/api/control?token='+T+'&action='+a);
    d.textContent=await r.text();
  }catch(e){d.textContent='失败: '+e}
  chat.scrollTop=chat.scrollHeight;
}
async function ctl(action,val){
  try{await fetch('/api/control?token='+T+'&action='+action+'&value='+encodeURIComponent(val));
    sys('已切换到 '+val.toUpperCase()+' 模式')}catch(e){sys('切换失败: '+e)}
}

// QQ 掉登录时，直接把 NapCat 的登录二维码显示在聊天里（扫码即可，不用连电脑）
let qrTimer=null, qrLast='';
function showQR(force){
  let d=document.getElementById('qrbox');
  if(!d){
    d=document.createElement('div');
    d.id='qrbox'; d.className='msg tool';
    d.innerHTML='📷 拿要当机器人的那个 QQ 扫码（每 4 秒自动换最新码）<br>'+
      '<div class="mini" id="qrhint" style="margin:8px 0"></div>
<img id="qrimg" alt="QR" style="width:250px;height:250px;background:#fff;border-radius:8px;margin-top:6px;image-rendering:pixelated">'+
      '<div id="qrstat" style="margin-top:6px;color:#8b949e;font-size:12px">加载中…</div>'+
      '<button onclick="showQR(true)" style="margin-top:6px;padding:6px 12px;border-radius:8px;border:0;background:#2b7;color:#fff">立即刷新</button>';
    chat.appendChild(d);
  }
  if(qrTimer){ clearInterval(qrTimer); qrTimer=null; }
  const tick=async()=>{
    try{
      const r=await fetch('/api/qr_url?token='+T,{cache:'no-store'});
      const j=await r.json();
      const st=document.getElementById('qrstat');
      if(!st) return;
      if(j.online){ st.textContent='✅ 已登录，不用扫码了'; if(qrTimer){clearInterval(qrTimer);qrTimer=null;} return; }
      if(!j.url){ st.textContent='等 NapCat 出码…'; return; }
      if(force || j.url!==qrLast){
        qrLast=j.url;
        document.getElementById('qrimg').src =
          '/api/qr.png?token='+T+'&t='+Date.now();
        force=false;
      }
      const age=j.age>=0?j.age:0;
      st.textContent = age<90 ? ('有效（'+age+' 秒前生成）') : ('可能过期（'+age+' 秒），点下面刷新');
    }catch(e){}
  };
  tick();
  qrTimer=setInterval(tick,4000);
  chat.scrollTop=chat.scrollHeight;
  fetch('/api/control?token='+T+'&action=qr').catch(()=>{});
}
document.querySelectorAll('.chip').forEach(c=>c.onclick=()=>act(c.dataset.a));

// 流式渲染：event: text / tool / done / err
async function submit(){
  const t=inp.value.trim(); if(!t||busy)return;
  inp.value=''; inp.style.height='44px';
  add('me',t);
  busy=true; send.disabled=true;
  const bubble=add('ai','');
  bubble.innerHTML='<span class=spin></span> <span style="color:#8b949e">思考中</span>';
  const t0=Date.now();
  let acc='', firstAt=0, toolCount=0;
  const toolBox=document.createElement('div'); // 工具行插在气泡前面
  try{
    const r=await fetch('/api/stream?token='+T,{method:'POST',body:t});
    if(!r.ok){bubble.textContent='HTTP '+r.status;return;}
    const rd=r.body.getReader(), dec=new TextDecoder(); let buf='';
    for(;;){
      const {value,done}=await rd.read(); if(done)break;
      buf+=dec.decode(value,{stream:true});
      let i;
      while((i=buf.indexOf('\\n\\n'))>=0){
        const frame=buf.slice(0,i); buf=buf.slice(i+2);
        const ev=/^event: (.*)$/m.exec(frame), dt=/^data: (.*)$/m.exec(frame);
        if(!dt)continue;
        let o={}; try{o=JSON.parse(dt[1]);}catch(e){continue;}
        const k=ev?ev[1].trim():'text';
        if(k==='text'){
          if(!firstAt){firstAt=Date.now()-t0; bubble.textContent='';}
          acc+=o.t; bubble.textContent=acc;
        }else if(k==='tool'){
          toolCount++;
          const line=document.createElement('div');
          line.className='msg tool';
          line.textContent='⚙ '+o.name+(o.args&&o.args!=='{}'?'  '+o.args:'');
          chat.insertBefore(line,bubble);
          stat.textContent='工具 '+toolCount;
        }else if(k==='err'){
          const e=document.createElement('div'); e.className='msg tool';
          e.textContent='⚠ '+o.e; chat.insertBefore(e,bubble);
        }else if(k==='done'){
          if(!acc && o.text){bubble.textContent=o.text; acc=o.text; firstAt=firstAt||1;}
        }
        chat.scrollTop=chat.scrollHeight;
      }
    }
  }catch(e){
    bubble.textContent=(acc||'')+ (acc?'\\n':'') +'请求失败: '+e;
  }finally{
    busy=false; send.disabled=false;
    if(!acc && !bubble.textContent.trim()){bubble.textContent='(空回复)';}
    const dt=((Date.now()-t0)/1000).toFixed(1);
    stat.textContent='首字 '+(firstAt?firstAt+'ms':'-')+' · 共 '+dt+'s';
    chat.scrollTop=chat.scrollHeight;
  }
}
send.onclick=submit;
inp.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();submit();}});
inp.addEventListener('input',()=>{inp.style.height='44px';inp.style.height=Math.min(120,inp.scrollHeight)+'px';});
ping(); setInterval(()=>{if(!busy)ping()},15000);
sys('Arkstar 就绪');
// 深链：/app?q=你好 打开就直接问（也方便自动化测试）
try{
  const q=new URLSearchParams(location.search).get('q');
  if(q){inp.value=q;setTimeout(submit,150);}
}catch(e){}
</script></html>"""


# ---------------------------------------------------------------- 稳定性采样
def _stability_sample():
    """每 5 分钟一行：online / bot / 3001 / 进程数 / 掉线累计 / 可用内存。"""
    import json as _j
    import time as _t
    import subprocess as _sp
    path = _HOME_ROOT + "/aibot/stability.log"
    while True:
        try:
            st = {}
            try:
                with open(_HOME_ROOT + "/aibot/qq_state.json", encoding="utf-8") as f:
                    st = _j.load(f)
            except Exception:
                st = {}

            def _cnt(pat):
                try:
                    return (_sp.run(["/system/bin/sh", "-c",
                                     "ps -A -o ARGS | grep -c '%s'" % pat],
                                    capture_output=True, text=True, timeout=8
                                    ).stdout.strip() or "0")
                except Exception:
                    return "?"

            try:
                import socket as _s
                sk = _s.socket()
                sk.settimeout(0.4)
                sk.connect(("127.0.0.1", 3001))
                sk.close()
                p3001 = "1"
            except Exception:
                p3001 = "0"

            try:
                with open("/proc/meminfo", encoding="utf-8") as f:
                    avail = [l for l in f if l.startswith("MemAvailable")][0].split()[1]
                mem_mb = int(avail) // 1024
            except Exception:
                mem_mb = -1

            # Java 侧电池采样文件：epoch|capacity|charging|temp_tenth_c
            def _bat_from_java():
                try:
                    with open(_HOME_ROOT + "/aibot/battery.txt", encoding="utf-8") as bf:
                        raw = bf.read().strip()
                    _ts, _cap, _chg, _temp = raw.split("|")
                    return ("%s%%" % _cap, "充电" if _chg == "1" else "放电",
                            "%.1fC" % (int(_temp) / 10.0) if _temp.isdigit() else "?")
                except Exception:
                    return ("?", "?", "?")

            def _sysval(name):
                for base in ("/sys/class/power_supply/battery",
                             "/sys/class/power_supply/bms"):
                    try:
                        with open(base + "/" + name, encoding="utf-8") as f:
                            return f.read().strip()
                    except Exception:
                        continue
                return "?"

            bat, chg, cur = _bat_from_java()
            if bat == "?":
                bat = _sysval("capacity")
                chg = _sysval("status")
                cur = _sysval("current_now")

            row = ("%s online=%s bot=%s p3001=%s qq=%s webui=%s drops=%s mem_mb=%s "
                   "bat=%s%% chg=%s cur=%s"
                   % (_t.strftime("%Y-%m-%d %H:%M:%S"), st.get("online"),
                      st.get("bot"), p3001, _cnt("[q]q --no-sandbox"),
                      _cnt("[w]ebui.py"), st.get("drops"), mem_mb,
                      bat, chg, cur))
            with open(path, "a", encoding="utf-8") as f:
                f.write(row + "\n")
            try:
                with open(path, encoding="utf-8") as f:
                    lines = f.readlines()
                if len(lines) > 3000:
                    with open(path, "w", encoding="utf-8") as f:
                        f.writelines(lines[-2000:])
            except Exception:
                pass
        except Exception as _e:
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write("SAMPLE ERROR %r\n" % (_e,))
            except Exception:
                pass
        _t.sleep(300)


def _start_stability_sampler():
    try:
        import threading as _th
        _th.Thread(target=_stability_sample, daemon=True).start()
    except Exception:
        pass


if __name__ == "__main__":
    # 单实例：端口占用就说明已有一个在跑，别再起第二个
    _pidf = _HOME_ROOT + "/aibot/webui.pid"
    try:
        import os as _os
        if _os.path.exists(_pidf):
            try:
                _old = int((open(_pidf).read() or "0").strip())
            except Exception:
                _old = 0
            if _old and _old != _os.getpid():
                try:
                    _os.kill(_old, 0)
                    print("another webui already running (pid %d), exit" % _old, flush=True)
                    raise SystemExit(0)
                except OSError:
                    pass
        open(_pidf, "w").write(str(_os.getpid()))
    except SystemExit:
        raise
    except Exception:
        pass
    print("Arkstar WebUI on 127.0.0.1:%d  token=%s  (streaming)" % (PORT, TOKEN), flush=True)
    _start_stability_sampler()
    # P0 审计修复：升级后 /data/local/tmp 里的 6 个运维脚本经常丢失，启动时补装一次
    _ensure_device_scripts()
    print("panel: http://127.0.0.1:%d/panel" % PORT, flush=True)
    # 安全：只监听回环。控制台能下指令、能看屏幕，不能暴露到局域网。
    srv = ThreadedHTTPServer(("127.0.0.1", PORT), Handler)
    srv.daemon_threads = True
    srv.serve_forever()


def _qq_send_via_ui(to, title, text):
    """用手机 QQ 自己发消息（UI + ADBKeyboard，中文可用，带标题校验防发错群）。"""
    import subprocess as _sp
    script = "/data/local/tmp/send_qq.py"
    pybin = "/data/data/com.termux/files/usr/bin/python3"
    cmd = "%s %s --to %s --title %s --text %s" % (
        pybin, script, shlex.quote(to), shlex.quote(title), shlex.quote(text))
    pr = _sp.run(["su", "-c", cmd], capture_output=True, text=True, timeout=120)
    return ((pr.stdout or "") + (pr.stderr or "")).strip()
