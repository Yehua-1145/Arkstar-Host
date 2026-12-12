package com.botagent;

import android.content.Context;

import java.io.File;
import java.util.ArrayList;

/**
 * 启动自愈：清理上一会话遗留的 python/proot 孤儿，检查端口与 qq_bot 单实例。
 * 只处理本应用 uid 的进程，且只杀 ppid==1 且启动时间早于当前 App 进程的旧进程。
 */
final class ProcessJanitor {

    private ProcessJanitor() {
    }

    static boolean portAlive(int port) {
        java.net.Socket s = null;
        try {
            s = new java.net.Socket();
            s.connect(new java.net.InetSocketAddress("127.0.0.1", port), 400);
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            try {
                if (s != null) {
                    s.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    /** 协议端完整就绪：3001 + 6099 都可连，且还有 napcat/proot 进程。 */
    static boolean protocolReady(Context ctx) {
        if (!portAlive(3001)) {
            return false;
        }
        return protocolRuntimeReady(ctx);
    }

    /**
     * 协议端运行时是否在跑：6099 + napcat/proot 进程即可。
     * QQ 未登录时 NapCat 处于 waiting_qrcode，3001 本来就不监听，不能据此重启协议端。
     */
    static boolean protocolRuntimeReady(Context ctx) {
        if (portAlive(6099) && napcatProcessAlive()) {
            return true;
        }
        // 6099 还没监听时，用 webui 的 nap_state 判断：扫码/登出/在线都算协议端在运行
        if (napcatProcessAlive()) {
            String st = napState(ctx);
            if ("waiting_qrcode".equals(st) || "generating_qrcode".equals(st)
                    || "logged_out".equals(st) || "online".equals(st)) {
                return true;
            }
        }
        return false;
    }

    /** webui /api/qq 的 nap_state（online / waiting_qrcode / generating_qrcode / logged_out），
     *  取不到返回空串。只在 6099 不可连时用来判断协议端是否在扫码等待。 */
    static String napState(Context ctx) {
        try {
            org.json.JSONObject q = new org.json.JSONObject(
                    new NativeApi(ctx).get("/api/qq"));
            return q.optString("nap_state", "");
        } catch (Throwable t) {
            return "";
        }
    }

    /** webui /api/qq 的 nap_phase（qrcode_scanned / initializing / captcha / verification /
     *  new_device ...），取不到返回空串。低速重试用它判断「用户正在扫码，别打断」。 */
    static String napPhase(Context ctx) {
        try {
            org.json.JSONObject q = new org.json.JSONObject(
                    new NativeApi(ctx).get("/api/qq"));
            return q.optString("nap_phase", "");
        } catch (Throwable t) {
            return "";
        }
    }

    private static boolean napcatProcessAlive() {
        try {
            File[] ps = new File("/proc").listFiles();
            if (ps == null) {
                return false;
            }
            for (File d : ps) {
                if (!d.getName().matches("\\d+")) {
                    continue;
                }
                String c = cmdline(Integer.parseInt(d.getName()));
                if (c.contains("napcat") || c.contains("run-napcat-run")) {
                    return true;
                }
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    static String cmdline(int pid) {
        try {
            byte[] b = new byte[4096];
            java.io.FileInputStream in = new java.io.FileInputStream(
                    "/proc/" + pid + "/cmdline");
            int n = in.read(b);
            in.close();
            if (n <= 0) {
                return "";
            }
            return new String(b, 0, n, "UTF-8").replace('\0', ' ').trim();
        } catch (Throwable t) {
            return "";
        }
    }

    private static String status(int pid) {
        try {
            byte[] b = new byte[4096];
            java.io.FileInputStream in = new java.io.FileInputStream(
                    "/proc/" + pid + "/status");
            int n = in.read(b);
            in.close();
            return n <= 0 ? "" : new String(b, 0, n, "UTF-8");
        } catch (Throwable t) {
            return "";
        }
    }

    static int ppid(int pid) {
        String s = status(pid);
        for (String line : s.split("\n")) {
            if (line.startsWith("PPid:")) {
                try {
                    return Integer.parseInt(line.substring(5).trim());
                } catch (Throwable ignored) {
                    return -1;
                }
            }
        }
        return -1;
    }

    static int uid(int pid) {
        String s = status(pid);
        for (String line : s.split("\n")) {
            if (line.startsWith("Uid:")) {
                String[] a = line.substring(4).trim().split("\\s+");
                try {
                    return Integer.parseInt(a[0]);
                } catch (Throwable ignored) {
                    return -1;
                }
            }
        }
        return -1;
    }

    /** /proc/pid/stat 第 22 列（starttime）。 */
    static long startTime(int pid) {
        try {
            String s = new String(java.nio.file.Files.readAllBytes(
                    java.nio.file.Paths.get("/proc/" + pid + "/stat")), "UTF-8");
            int r = s.lastIndexOf(')');
            if (r < 0) {
                return -1;
            }
            String[] f = s.substring(r + 2).trim().split("\\s+");
            if (f.length < 20) {
                return -1;
            }
            return Long.parseLong(f[19]);
        } catch (Throwable t) {
            return -1;
        }
    }

    /** 当前 App 进程的启动时间，用于区分旧会话。 */
    static long selfStartTime() {
        return startTime(android.os.Process.myPid());
    }

    static boolean isAlivePid(int pid) {
        return pid > 0 && new File("/proc/" + pid).exists();
    }

    static void kill(int pid) {
        if (pid <= 0 || pid == android.os.Process.myPid()) {
            return;
        }
        try {
            android.os.Process.killProcess(pid);
        } catch (Throwable ignored) {
        }
        try {
            Runtime.getRuntime().exec(new String[]{"kill", "-9", String.valueOf(pid)});
        } catch (Throwable ignored) {
        }
    }

    /** 杀掉 pid 及其全部后代（用于 proot 超时）。 */
    static void killTree(int root) {
        if (root <= 0) {
            return;
        }
        ArrayList<Integer> all = new ArrayList<Integer>();
        collect(root, all, 0);
        for (int i = all.size() - 1; i >= 0; i--) {
            kill(all.get(i));
        }
    }

    private static void collect(int pid, ArrayList<Integer> out, int depth) {
        if (depth > 8 || out.contains(pid)) {
            return;
        }
        out.add(pid);
        try {
            File[] ps = new File("/proc").listFiles();
            if (ps == null) {
                return;
            }
            for (File d : ps) {
                if (!d.getName().matches("\\d+")) {
                    continue;
                }
                int c = Integer.parseInt(d.getName());
                if (ppid(c) == pid) {
                    collect(c, out, depth + 1);
                }
            }
        } catch (Throwable ignored) {
        }
    }

    /** 清理上一会话遗留的 qq_bot/webui/proot 安装/协议端孤儿。 */
    static int cleanupStale(Context ctx) {
        int killed = 0;
        try {
            long selfStart = selfStartTime();
            int myUid = android.os.Process.myUid();
            int myPid = android.os.Process.myPid();
            File[] ps = new File("/proc").listFiles();
            if (ps == null) {
                return 0;
            }
            for (File d : ps) {
                if (!d.getName().matches("\\d+")) {
                    continue;
                }
                int pid = Integer.parseInt(d.getName());
                if (pid == myPid || uid(pid) != myUid || ppid(pid) != 1) {
                    continue;
                }
                long st = startTime(pid);
                if (st <= 0 || selfStart <= 0 || st >= selfStart) {
                    continue;
                }
                String c = cmdline(pid);
                boolean bot = c.contains("qq_bot.py");
                boolean web = c.contains("webui.py");
                boolean inst = c.contains("proot") && (c.contains("install-")
                        || c.contains("run-napcat-run") || c.contains("fw_"));
                // P0 审计修复：旧重启只杀 QQ，dbus-run-session/dbus-daemon/Electron 子进程
                // 会残留成 ppid=1 的孤儿占着 6099。这里连同协议端残留一起清。
                boolean protoResidue = c.contains("dbus-run-session")
                        || c.contains("dbus-daemon")
                        || c.contains("run-napcat-run.sh")
                        || c.contains("qq --no-sandbox")
                        || c.contains("qq --type=")
                        || c.contains("exe --type=")
                        || c.contains("Xvfb");
                if (!bot && !web && !inst && !protoResidue) {
                    continue;
                }
                killTree(pid);
                killed++;
                android.util.Log.i("botagent", "JANITOR kill stale pid=" + pid
                        + " ppid=1 cmd=" + c);
                if (protoResidue) {
                    android.util.Log.i("botagent", "JANITOR 清理协议端残留 pid=" + pid);
                }
                if (bot) {
                    new File(ctx.getFilesDir(), "aibot/qq_bot.pid").delete();
                }
                if (web) {
                    new File(ctx.getFilesDir(), "aibot/webui.pid").delete();
                }
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "JANITOR 清理失败 " + t);
        }
        android.util.Log.i("botagent", "JANITOR 清理孤儿完成 killed=" + killed);
        int rootKilled = killRootOrphanBot();
        if (rootKilled > 0) {
            android.util.Log.i("botagent", "JANITOR root orphan killed=" + rootKilled);
        }
        return killed + rootKilled;
    }

    /** root 启动的旧版 qq_bot/prefetch 孤儿（uid=0、ppid=1）不会随 App 升级退出，
     *  两份进程会同时跑图库轮换/抢协议端连接；有 root 时用 su 清掉。 */
    static int killRootOrphanBot() {
        try {
            String su = MainActivity.findSu();
            if (su == null || su.length() == 0) {
                return 0;
            }
            long self = selfStartTime();
            String cmd = "APP_ST=" + (self > 0 ? self : 0) + "; n=0; "
                    + "for f in $(grep -l -a qq_bot.py /proc/[0-9]*/cmdline 2>/dev/null; "
                    + "grep -l -a prefetch.py /proc/[0-9]*/cmdline 2>/dev/null); do "
                    + "pid=${f#/proc/}; pid=${pid%/cmdline}; "
                    + "[ \"$pid\" = \"$$\" ] && continue; "
                    + "uid=$(awk '/^Uid:/{print $2}' /proc/$pid/status 2>/dev/null); "
                    + "[ \"$uid\" = \"0\" ] || continue; "
                    + "st=$(awk '{print $22}' /proc/$pid/stat 2>/dev/null); "
                    + "if [ -n \"$st\" ] && [ \"$APP_ST\" -gt 0 ] "
                    + "&& [ \"$st\" -lt \"$APP_ST\" ]; then "
                    + "kill -9 $pid 2>/dev/null && n=$((n+1)); fi; done; echo N=$n";
            String out = MainActivity.execSu(su, cmd, 12000);
            if (out == null) {
                return 0;
            }
            int i = out.lastIndexOf("N=");
            if (i < 0) {
                return 0;
            }
            String tail = out.substring(i + 2).trim();
            int end = 0;
            while (end < tail.length() && Character.isDigit(tail.charAt(end))) {
                end++;
            }
            return end > 0 ? Integer.parseInt(tail.substring(0, end)) : 0;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "JANITOR root 清理失败 " + t);
            return 0;
        }
    }

    /** P0 审计修复：按本 App uid 精确清掉协议端残留（dbus-run-session/dbus-daemon/
     *  qq/exe/run-napcat-run/Xvfb）。自愈拉起新实例前先调用，避免旧 proot 与 dbus
     *  孤儿占着 6099，出现「重启后两个协议端实例」。返回清理个数。
     *
     *  P0 修复（2.2.276）：改成 TERM → 等 3s → 仍活着的再 KILL，对齐 aibot/proto_restart.py
     *  的 kill_protocol()。旧的直接 SIGKILL 会跳过 QQ 退出时的登录态落盘，下次要重新扫码。 */
    static int killProtocolResidue() {
        java.util.ArrayList<Integer> victims = new java.util.ArrayList<Integer>();
        java.util.ArrayList<String> cmds = new java.util.ArrayList<String>();
        try {
            int myUid = android.os.Process.myUid();
            int myPid = android.os.Process.myPid();
            File[] ps = new File("/proc").listFiles();
            if (ps == null) {
                return 0;
            }
            for (File d : ps) {
                if (!d.getName().matches("\\d+")) {
                    continue;
                }
                int pid = Integer.parseInt(d.getName());
                if (pid == myPid || uid(pid) != myUid) {
                    continue;
                }
                String c = cmdline(pid);
                if (c.contains("qq_bot.py") || c.contains("webui.py")
                        || c.contains("agent.py")) {
                    continue;
                }
                boolean proto = c.contains("dbus-run-session")
                        || c.contains("dbus-daemon")
                        || c.contains("run-napcat-run.sh")
                        || c.contains("/opt/QQ")
                        || c.contains("qq --no-sandbox")
                        || c.contains("qq --type=")
                        || c.contains("exe --type=")
                        || c.contains("Xvfb");
                if (!proto) {
                    continue;
                }
                victims.add(pid);
                cmds.add(c);
            }
        } catch (Throwable ignored) {
            return 0;
        }
        if (victims.isEmpty()) {
            return 0;
        }
        // 1) 先 TERM，给 QQ/NapCat 时间把登录态写盘
        for (int i = 0; i < victims.size(); i++) {
            try {
                Runtime.getRuntime().exec(new String[]{
                        "kill", "-15", String.valueOf(victims.get(i))});
                android.util.Log.i("botagent", "PROTO TERM 残留 pid=" + victims.get(i)
                        + " cmd=" + cmds.get(i));
            } catch (Throwable ignored) {
            }
        }
        // 2) 等 3 秒（对齐 proto_restart.py）
        try {
            Thread.sleep(3000L);
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
        }
        // 3) 还活着的再 KILL
        int killed = 0;
        for (int i = 0; i < victims.size(); i++) {
            int pid = victims.get(i);
            if (!isAlivePid(pid)) {
                continue;
            }
            kill(pid);
            killed++;
            android.util.Log.i("botagent", "PROTO KILL 残留 pid=" + pid
                    + " cmd=" + cmds.get(i));
        }
        android.util.Log.i("botagent", "PROTO 残留清理完成 matched=" + victims.size()
                + " term=" + victims.size() + " kill=" + killed);
        return victims.size();
    }

    /** qq_bot.pid 指向的进程若不属于当前 App 且不是孤儿，也算旧进程。 */
    static int staleQqBotPid(Context ctx) {
        try {
            File f = new File(ctx.getFilesDir(), "aibot/qq_bot.pid");
            if (!f.isFile()) {
                return 0;
            }
            int pid = Integer.parseInt(new String(java.nio.file.Files.readAllBytes(
                    f.toPath()), "UTF-8").trim());
            if (!isAlivePid(pid)) {
                f.delete();
                return 0;
            }
            if (!cmdline(pid).contains("qq_bot.py")) {
                f.delete();
                return 0;
            }
            if (ppid(pid) == android.os.Process.myPid()) {
                return 0; // 当前 App 管理，保留
            }
            killTree(pid);
            f.delete();
            return pid;
        } catch (Throwable t) {
            return 0;
        }
    }
}
