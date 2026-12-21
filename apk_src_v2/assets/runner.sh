#!/system/bin/sh
# Arkstar 外部运行器（纯 sh，不依赖 bash）
#
# 作用：把容器里的 QQ/NapCat（proot）从 App 进程里挪出去。App 被系统冻结/回收时，
#       协议端仍然活着。
#
# 用法：
#   sh runner.sh start  <HOME_DIR>
#   sh runner.sh stop   [HOME_DIR]
#   sh runner.sh status
#
#   HOME_DIR     App 私有 files 目录，例如 /data/data/com.botagent/files
#   容器 rootfs  $HOME_DIR/ubuntu
#   proot        $HOME_DIR/rt/usr/bin/proot（可用环境变量 PROOT_BIN 覆盖）
#   PROOT_LOADER $HOME_DIR/rt/usr/libexec/proot/loader
#   日志         /sdcard/arkstar/runner.log（写不进去就退到 /data/local/tmp/runner.log）
#   pid 文件     /data/local/tmp/.arkstar_runner.pid
#
# 退出码：0 正常 / 2 参数错 / 3 容器或 proot 缺失 / 4 容器里没有 napcat-run 脚本 / 5 启动失败

set +e

ACTION="$1"
HOME_DIR="$2"
if [ -z "$HOME_DIR" ]; then
    HOME_DIR="$ARK_HOME_DIR"
fi

PID_FILE="/data/local/tmp/.arkstar_runner.pid"
LOG="/sdcard/arkstar/runner.log"

mkdir -p /sdcard/arkstar 2>/dev/null
if [ ! -w /sdcard/arkstar ]; then
    LOG="/data/local/tmp/runner.log"
fi
touch "$LOG" 2>/dev/null

log() {
    echo "[$(date '+%m-%d %H:%M:%S')] $*" >> "$LOG" 2>/dev/null
}

read_pid() {
    if [ -f "$PID_FILE" ]; then
        head -1 "$PID_FILE" 2>/dev/null | tr -dc '0-9'
    fi
}

pid_alive() {
    [ -n "$1" ] || return 1
    kill -0 "$1" 2>/dev/null
}

do_status() {
    p=$(read_pid)
    if pid_alive "$p"; then
        echo "running $p"
        log "status: running pid=$p"
    else
        echo "stopped 0"
    fi
}

do_start() {
    if [ -z "$HOME_DIR" ]; then
        echo "ERROR 缺少 HOME_DIR 参数"
        log "start: missing HOME_DIR"
        exit 2
    fi

    # 已监听 6099 时直接返回，避免重复拉 proot / 抢 Xvfb（App 正常模式下并不依赖本脚本）
    if (ss -tln 2>/dev/null || netstat -tln 2>/dev/null) | grep -q ':6099 '; then
        echo "already running (6099 listening)"
        log "start: 6099 already listening, skip"
        return 0
    fi

    ROOTFS="$HOME_DIR/ubuntu"
    RT="$HOME_DIR/rt"
    PROOT="${PROOT_BIN:-$RT/usr/bin/proot}"
    LOADER="$RT/usr/libexec/proot/loader"
    CACHE="$HOME_DIR/../cache"
    NAP_SCRIPT="$ROOTFS/tmp/run-napcat-run.sh"

    p=$(read_pid)
    if pid_alive "$p"; then
        echo "already running pid=$p"
        log "start: already running pid=$p"
        return 0
    fi
    rm -f "$PID_FILE" 2>/dev/null

    if [ ! -d "$ROOTFS" ]; then
        echo "ERROR 容器不存在: $ROOTFS"
        log "start: rootfs missing $ROOTFS"
        exit 3
    fi
    if [ ! -f "$PROOT" ]; then
        echo "ERROR 找不到 proot: $PROOT"
        log "start: proot missing $PROOT"
        exit 3
    fi
    if [ ! -f "$LOADER" ]; then
        echo "ERROR 找不到 proot loader: $LOADER"
        log "start: proot loader missing $LOADER"
        exit 3
    fi
    if [ ! -f "$NAP_SCRIPT" ]; then
        echo "ERROR 容器里没有 /tmp/run-napcat-run.sh（App 没把它放进去？）"
        log "start: napcat-run script missing $NAP_SCRIPT"
        exit 4
    fi

    # procfs 里同一路径可能是 /data/data 或 /data/user/0，两种都绑上
    ALT="$HOME_DIR"
    case "$HOME_DIR" in
        /data/data/*) ALT="/data/user/0/${HOME_DIR#/data/data/}" ;;
        /data/user/0/*) ALT="/data/data/${HOME_DIR#/data/user/0/}" ;;
    esac

    mkdir -p "$ROOTFS/dev/shm" "$ROOTFS/tmp/.X11-unix" \
             "$ROOTFS/tmp/napcat-plugin-uploads" "$CACHE" 2>/dev/null
    chmod 1777 "$ROOTFS/dev/shm" "$ROOTFS/tmp/.X11-unix" 2>/dev/null
    chmod 777 "$ROOTFS/tmp/napcat-plugin-uploads" 2>/dev/null

    # 容器里要能读到相册图库，否则图片发送会 ENOENT
    SD_BIND=""
    if [ -d /storage/emulated/0 ]; then
        SD_BIND="-b /storage/emulated/0:/sdcard"
    fi

    CMD="env PROOT_TMP_DIR=$CACHE PROOT_LOADER=$LOADER PROOT_NO_SECCOMP=1 LD_LIBRARY_PATH=$RT/usr/lib:$RT/usr/lib64 $PROOT --kill-on-exit --link2symlink -r $ROOTFS -w / -0 -b /dev -b /proc -b /sys -b $ROOTFS/dev/shm:/dev/shm $SD_BIND -b $HOME_DIR:$HOME_DIR -b $ALT:$ALT /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root TMPDIR=/tmp /bin/sh /tmp/run-napcat-run.sh"

    echo "== runner.sh start $(date) ==" >> "$LOG"
    log "start home=$HOME_DIR proot=$PROOT"

    # 让内层 sh 自己写 pid：setsid/exec 之后这个 pid 就是 proot 的 pid，
    # 不依赖 setsid 是否 fork。
    if command -v setsid >/dev/null 2>&1; then
        setsid sh -c "echo \$\$ > '$PID_FILE'; exec $CMD" >> "$LOG" 2>&1 &
    else
        sh -c "echo \$\$ > '$PID_FILE'; exec $CMD" >> "$LOG" 2>&1 &
    fi
    chmod 644 "$PID_FILE" 2>/dev/null

    sleep 2
    pid=$(read_pid)
    if ! pid_alive "$pid"; then
        # 兜底：按命令行找一下刚起来的 proot
        if command -v pgrep >/dev/null 2>&1; then
            real=$(pgrep -f "$ROOTFS" 2>/dev/null | head -1)
            if [ -n "$real" ]; then
                echo "$real" > "$PID_FILE"
                pid="$real"
            fi
        fi
    fi

    if pid_alive "$pid"; then
        echo "started pid=$pid"
        log "start: started pid=$pid"
        return 0
    fi

    rm -f "$PID_FILE" 2>/dev/null
    echo "ERROR 启动失败，看日志 $LOG"
    log "start: failed"
    exit 5
}

do_stop() {
    p=$(read_pid)
    log "stop: pid=$p"

    if [ -n "$p" ]; then
        # 先按进程组杀（setsid 下 pid 就是组长），再按 pid 补刀
        kill -TERM -"$p" 2>/dev/null
        kill -TERM "$p" 2>/dev/null
        i=0
        while pid_alive "$p" && [ "$i" -lt 10 ]; do
            sleep 1
            i=$((i + 1))
        done
        kill -9 -"$p" 2>/dev/null
        kill -9 "$p" 2>/dev/null
    fi
    rm -f "$PID_FILE" 2>/dev/null

    # 兜底：容器里残留的 proot / QQ
    if [ -n "$HOME_DIR" ]; then
        if command -v pkill >/dev/null 2>&1; then
            pkill -9 -f "$HOME_DIR/ubuntu" 2>/dev/null
        fi
    fi
    echo "stopped"
}

case "$ACTION" in
    start)
        do_start
        ;;
    stop)
        do_stop
        ;;
    status)
        do_status
        ;;
    *)
        echo "用法: sh runner.sh start|stop|status [HOME_DIR]"
        exit 2
        ;;
esac

exit 0
