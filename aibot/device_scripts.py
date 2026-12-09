"""Device helper scripts (P0 audit fix).

历史背景：旧版把 run_napcat_launcher.sh / restart_nap.sh / restart_napcat.sh /
napcat_quick.sh / fix_clock.sh / arkstar_mem_guard.sh 手工放在 /data/local/tmp，
升级后经常丢失，调用点又直接 os.system("sh ...")，变成静默空跑。
这里内置脚本正文，App 启动时在拿得到 root(su) 的情况下补装到 /data/local/tmp；
拿不到 root 时 install() 返回失败，调用点必须用 exists() 先判断并写日志。
"""
import os
import subprocess

TMP_DIR = "/data/local/tmp"
SU_CANDIDATES = ("/system_ext/bin/su", "/system/bin/su", "su")

SCRIPTS = {
    'arkstar_mem_guard.sh': r'''#!/system/bin/sh
# Arkstar: resident memory / battery guard (root, started by Magisk boot hook or App).
# - protect QQ / NapCat / proot from the low-memory killer
# - when charging and memory is healthy but protocol绔?6099 is down, re-pull it
#   (throttled: at most once per 10 minutes)

HOME_DIR=${ARK_HOME_DIR:-/data/data/com.botagent/files}
LOG=/data/local/tmp/arkstar_mem.log
STAMP=/data/local/tmp/.arkstar_mem_guard.stamp
INTERVAL=90
MIN_MEM=1500
COOLDOWN=600

log() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >>"$LOG" 2>/dev/null; }

mem_avail() { awk '/^MemAvailable:/{print int($2/1024)}' /proc/meminfo 2>/dev/null; }
batt_cap() { cat /sys/class/power_supply/battery/capacity 2>/dev/null || echo 100; }
charging() {
    case "$(cat /sys/class/power_supply/battery/status 2>/dev/null)" in
        Charging|Full) echo 1 ;;
        *) echo 0 ;;
    esac
}
port_open() { (ss -tln 2>/dev/null || netstat -tln 2>/dev/null) | grep -q ":$1 "; }

APP_UID=$(stat -c %u "$HOME_DIR" 2>/dev/null)
[ -n "$APP_UID" ] || APP_UID=10183

protect_oom() {
    for f in /proc/[0-9]*/cmdline; do
        pid=${f#/proc/}
        pid=${pid%/cmdline}
        [ "$pid" = "$$" ] && continue
        uid=$(awk '/^Uid:/{print $2; exit}' "/proc/$pid/status" 2>/dev/null)
        [ "$uid" = "$APP_UID" ] || continue
        [ -r "/proc/$pid/cmdline" ] || continue
        cl=$(cat "/proc/$pid/cmdline" 2>/dev/null | tr '\0' ' ')
        case "$cl" in
            *"run-napcat-run.sh"*|*"qq --no-sandbox"*|*"qq --type="*|*"exe --type="*|*"dbus-run-session"*)
                echo -900 >"/proc/$pid/oom_score_adj" 2>/dev/null
                ;;
        esac
    done
}

log "mem_guard start (interval=${INTERVAL}s)"
while true; do
    protect_oom
    A=$(mem_avail)
    if [ -n "$A" ] && [ "$A" -lt "$MIN_MEM" ]; then
        log "low mem ${A}MB, skip protocol check"
    elif [ "$(charging)" = "1" ] && ! port_open 6099; then
        NOW=$(date +%s)
        LAST=$(cat "$STAMP" 2>/dev/null || echo 0)
        if [ $((NOW - LAST)) -ge "$COOLDOWN" ]; then
            echo "$NOW" >"$STAMP"
            log "宸叉彃鐢典笖鍐呭瓨 ${A}MB锛氶噸鎷夊崗璁"
            setsid sh /data/local/tmp/restart_nap.sh </dev/null >>"$LOG" 2>&1 &
        fi
    fi
    N=$(wc -l <"$LOG" 2>/dev/null || echo 0)
    if [ "$N" -gt 2000 ]; then
        tail -500 "$LOG" >"$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG"
    fi
    sleep $INTERVAL
done
''',
    'fix_clock.sh': r'''#!/system/bin/sh
# Arkstar: boot-time clock fix. Android has no ntpdate; use auto_time plus the
# HTTP Date header as a fallback. Always logs a result, never fails silently.

LOG=/data/local/tmp/fix_clock.log
log() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >>"$LOG" 2>/dev/null; }

settings put global auto_time 1 2>/dev/null
settings put global auto_time_zone 1 2>/dev/null

Y=$(date +%Y 2>/dev/null)
log "clock before: $(date '+%F %T')"
case "$Y" in
    20[2-9][0-9]) log "clock ok"; exit 0 ;;
esac

D=""
if command -v curl >/dev/null 2>&1; then
    D=$(curl -sI --max-time 8 https://www.baidu.com 2>/dev/null | grep -i '^date:' | head -1 | sed 's/^[Dd]ate:[[:space:]]*//' | tr -d '\r')
fi
if [ -z "$D" ] && command -v wget >/dev/null 2>&1; then
    D=$(wget -S --spider -T 8 https://www.baidu.com 2>&1 | grep -i '^[[:space:]]*Date:' | head -1 | sed 's/.*[Dd]ate:[[:space:]]*//' | tr -d '\r')
fi
if [ -z "$D" ]; then
    log "WARN clock sync skipped: cannot get HTTP date (auto_time left enabled)"
    exit 0
fi

TS=$(date -d "$D" +%s 2>/dev/null)
if [ -n "$TS" ]; then
    date "@$TS" >/dev/null 2>&1 || date -s "@$TS" >/dev/null 2>&1
    log "clock set from http date ($D) -> $(date '+%F %T')"
    exit 0
fi
log "WARN cannot parse HTTP date: $D"
exit 0
''',
    'napcat_quick.sh': r'''#!/system/bin/sh
# Arkstar: quick NapCat relaunch. Kill leftovers of this App only, then let the
# App foreground service bring proot back (no root proot here).

HOME_DIR=${ARK_HOME_DIR:-/data/data/com.botagent/files}
LOG=/data/local/tmp/proto_restart.log

log() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >>"$LOG" 2>/dev/null; }

APP_UID=$(stat -c %u "$HOME_DIR" 2>/dev/null)
[ -n "$APP_UID" ] || APP_UID=10183

kill_match() {
    pat="$1"
    for f in /proc/[0-9]*/cmdline; do
        pid=${f#/proc/}
        pid=${pid%/cmdline}
        [ "$pid" = "$$" ] && continue
        uid=$(awk '/^Uid:/{print $2; exit}' "/proc/$pid/status" 2>/dev/null)
        [ "$uid" = "$APP_UID" ] || continue
        [ -r "/proc/$pid/cmdline" ] || continue
        cl=$(cat "/proc/$pid/cmdline" 2>/dev/null | tr '\0' ' ')
        case "$cl" in
            *"$pat"*)
                kill -9 "$pid" 2>/dev/null && log "killed pid=$pid ($pat)"
                ;;
        esac
    done
}

log "napcat_quick: kill leftovers"
kill_match "qq --no-sandbox"
kill_match "qq --type="
kill_match "exe --type="
kill_match "dbus-run-session"
kill_match "dbus-daemon"
kill_match "run-napcat-run.sh"
sleep 2
if (ss -tln 2>/dev/null || netstat -tln 2>/dev/null) | grep -q ":6099 "; then
    log "WARN 6099 still listening right after kill (unexpected)"
fi
log "napcat_quick: ask launcher"
setsid sh /data/local/tmp/run_napcat_launcher.sh </dev/null >>"$LOG" 2>&1 &
exit 0
''',
    'restart_nap.sh': r'''#!/system/bin/sh
# Arkstar: thorough NapCat restart.
# 1) kill dbus-run-session / dbus-daemon / qq / exe / run-napcat-run (same app uid only)
# 2) wait until 6099 is released (timeout)
# 3) wait until the App self-heal brings 6099 back (timeout), log every step

HOME_DIR=${ARK_HOME_DIR:-/data/data/com.botagent/files}
PKG=com.botagent
LOG=/data/local/tmp/proto_restart.log

log() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >>"$LOG" 2>/dev/null; }

port_open() { (ss -tln 2>/dev/null || netstat -tln 2>/dev/null) | grep -q ":$1 "; }

APP_UID=$(stat -c %u "$HOME_DIR" 2>/dev/null)
[ -n "$APP_UID" ] || APP_UID=10183

kill_match() {
    pat="$1"
    for f in /proc/[0-9]*/cmdline; do
        pid=${f#/proc/}
        pid=${pid%/cmdline}
        [ "$pid" = "$$" ] && continue
        uid=$(awk '/^Uid:/{print $2; exit}' "/proc/$pid/status" 2>/dev/null)
        [ "$uid" = "$APP_UID" ] || continue
        [ -r "/proc/$pid/cmdline" ] || continue
        cl=$(cat "/proc/$pid/cmdline" 2>/dev/null | tr '\0' ' ')
        case "$cl" in
            *"$pat"*)
                kill -9 "$pid" 2>/dev/null && log "killed pid=$pid ($pat)"
                ;;
        esac
    done
}

log "restart_nap: start"
# children first, container wrapper last
kill_match "qq --no-sandbox"
kill_match "qq --type="
kill_match "exe --type="
kill_match "dbus-run-session"
kill_match "dbus-daemon"
kill_match "run-napcat-run.sh"
kill_match "Xvfb :99"

i=0
while [ "$i" -lt 20 ]; do
    port_open 6099 || break
    sleep 1
    i=$((i + 1))
done
if port_open 6099; then
    log "ERROR 6099 still listening after 20s; abort restart (manual check needed)"
    exit 6
fi
log "6099 released after ${i}s"

if ! pgrep -f "files/aibot/webui.py" >/dev/null 2>&1; then
    log "webui/App not alive, launching $PKG"
    am start -n "$PKG/.MainActivity" >/dev/null 2>&1 \
        || monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
fi

i=0
while [ "$i" -lt 180 ]; do
    port_open 6099 && { log "restart ok: 6099 ready after ${i}s"; exit 0; }
    sleep 1
    i=$((i + 1))
done
log "ERROR 6099 not ready in 180s; check App logcat (tag botagent)"
exit 5
''',
    'restart_napcat.sh': r'''#!/system/bin/sh
# Arkstar: alias of restart_nap.sh (legacy name kept for WebUI / console callers).
# Both do the same thorough restart.

for p in /data/local/tmp/restart_nap.sh; do
    if [ -f "$p" ]; then
        exec sh "$p" "$@"
    fi
done
echo "[$(date '+%m-%d %H:%M:%S')] ERROR restart_nap.sh missing next to restart_napcat.sh" \
    >>/data/local/tmp/proto_restart.log 2>/dev/null
exit 4
''',
    'run_napcat_launcher.sh': r'''#!/system/bin/sh
# Arkstar: start the NapCat protocol绔?if 6099 is not listening.
# New architecture: the App (foreground service) owns the proot process.
# This script only nudges the App and waits; it never starts proot by itself.

HOME_DIR=${ARK_HOME_DIR:-/data/data/com.botagent/files}
PKG=com.botagent
LOG=/data/local/tmp/launcher.log

log() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >>"$LOG" 2>/dev/null; }

port_open() { (ss -tln 2>/dev/null || netstat -tln 2>/dev/null) | grep -q ":$1 "; }

app_alive() {
    pgrep -f "$PKG" >/dev/null 2>&1 && return 0
    pgrep -f "files/aibot/webui.py" >/dev/null 2>&1 && return 0
    return 1
}

start_app() {
    log "app not running, launching $PKG"
    am start -n "$PKG/.MainActivity" >/dev/null 2>&1 \
        || monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
}

wait_6099() {
    i=0
    while [ "$i" -lt "$1" ]; do
        port_open 6099 && return 0
        sleep 1
        i=$((i + 1))
    done
    return 1
}

log "launcher start"
if port_open 6099; then
    log "6099 already listening, skip"
    exit 0
fi
if [ ! -f "$HOME_DIR/runner.sh" ]; then
    log "WARN runner.sh missing: $HOME_DIR/runner.sh (external runner mode unavailable)"
fi
if [ ! -f "$HOME_DIR/rt/usr/bin/proot" ]; then
    log "WARN proot missing: $HOME_DIR/rt/usr/bin/proot"
fi
if [ ! -f "$HOME_DIR/ubuntu/tmp/run-napcat-run.sh" ]; then
    log "WARN container /tmp/run-napcat-run.sh missing (App 杩樻病鍐欏鍣ㄨ剼鏈紝绛?App 鑷剤)"
fi
if ! app_alive; then
    start_app
fi
if wait_6099 180; then
    log "6099 ready (App self-heal)"
    exit 0
fi
log "ERROR 6099 not ready in 180s; check App logcat (tag botagent)"
exit 5
''',
}


def script_path(name):
    return os.path.join(TMP_DIR, name)


def exists(name):
    try:
        return os.path.isfile(script_path(name))
    except Exception:
        return False


def missing():
    return [n for n in SCRIPTS if not exists(n)]


def _find_su():
    for p in SU_CANDIDATES:
        if os.path.sep in p:
            if os.path.exists(p):
                return p
        else:
            return p
    return ""


def install(log=None, force=False):
    """把缺失的脚本补到 /data/local/tmp（需要 root）。返回 {"ok","installed","errors"}。"""
    out = {"ok": True, "installed": [], "errors": []}
    need = list(SCRIPTS) if force else missing()
    if not need:
        return out
    su = _find_su()
    if not su:
        out["ok"] = False
        out["errors"].append("no su found")
        if log:
            log("[device_scripts] 无 su，跳过补装: %s" % ",".join(need))
        return out
    tmpdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tmp_scripts")
    try:
        os.makedirs(tmpdir, exist_ok=True)
    except Exception as e:
        out["ok"] = False
        out["errors"].append(str(e))
        return out
    for name in need:
        try:
            local = os.path.join(tmpdir, name)
            with open(local, "w", encoding="utf-8", newline="\n") as f:
                f.write(SCRIPTS[name])
            remote = script_path(name)
            sh = "cp %s %s && chmod 755 %s" % (local, remote, remote)
            r = subprocess.run([su, "-c", sh], capture_output=True, text=True, timeout=20)
            if r.returncode == 0 and exists(name):
                out["installed"].append(name)
                if log:
                    log("[device_scripts] 已补装 " + name)
            else:
                msg = ((r.stdout or "") + (r.stderr or "")).strip()[:200] or "rc=%d" % r.returncode
                out["ok"] = False
                out["errors"].append(name + ": " + msg)
                if log:
                    log("[device_scripts] 补装失败 %s: %s" % (name, msg))
        except Exception as e:
            out["ok"] = False
            out["errors"].append(name + ": " + str(e))
            if log:
                log("[device_scripts] 补装异常 %s: %s" % (name, e))
    return out
