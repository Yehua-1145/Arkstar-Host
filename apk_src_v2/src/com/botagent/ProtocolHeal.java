package com.botagent;

import android.content.Context;

import java.io.File;

/**
 * 协议端自愈：运行态不在时主动拉起 NapCat；60 秒节流，避免反复抢 Xvfb/QQ。
 * 启动逻辑复用 Extension 的 napcat-run.sh。
 *
 * 2.2.276 起这是「唯一」自愈路径：ProtoWatchdog 只调用 {@link #requestStart}，
 * 不再自己 restart。扫码等待（waiting_qrcode / generating_qrcode）期间静默 30 分钟，
 * 并写 files/aibot/need_qr.flag 供远程判断（禁止反复重登）。
 *
 * 2.2.277（P0）：
 *  · 掉线/需扫码时发一条高优先级 Android 通知（AlertNotifier，arkstar_alerts 通道，
 *    同一次掉线只提醒一次，恢复 online 后自动清除状态）；
 *  · 登录失败重试限制：掉线后 10 分钟内 Login 失败 ≥5 次，或 need_qr 持续 ≥15 分钟，
 *    就 TERM→3s→KILL 掉协议端进程组（napcat-run/qq/dbus/Xvfb），写 proto_guard.flag，
 *    不再自动重启，等用户点「扫码」/重启协议端时清标记再拉起；
 *  · 用户主动扫码/重启入口会先调 {@link #clearNeedQrForRestart} 清 need_qr/guard。
 */
final class ProtocolHeal {

    private ProtocolHeal() {
    }

    private static final Object LOCK = new Object();
    private static final java.util.concurrent.atomic.AtomicBoolean IN_HEAL =
            new java.util.concurrent.atomic.AtomicBoolean(false);
    private static long lastStart = 0L;
    private static boolean starting = false;
    private static volatile long cooldownUntil = 0L;

    /** 扫码等待期的自愈静默时长：30 分钟。 */
    static final long QR_SILENCE_MS = 30L * 60L * 1000L;

    /** 重试限制窗口：掉线后 10 分钟内失败次数达到阈值就停协议端。 */
    static final long RETRY_WINDOW_MS = 10L * 60L * 1000L;
    /** 重试限制阈值：10 分钟内登录失败 ≥5 次。 */
    static final int RETRY_MIN_FAILS = 5;
    /** need_qr 持续时间超过 15 分钟也停协议端（没人扫码时别空转）。 */
    static final long QR_GUARD_MS = 15L * 60L * 1000L;

    /** 需扫码/掉线状态标记（Java 写，webui 读：/api/qq?need_qr）。 */
    static File needQrFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/need_qr.flag");
    }

    /** 重试限制触发后置位：存在时不再自动拉起协议端。 */
    static File guardFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/proto_guard.flag");
    }

    /** 首次进入掉线态时记下 napcat-run.log 的字节偏移，用于统计本次掉线的登录失败次数。 */
    private static File offsetFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/need_qr.offset");
    }

    private static File napLogFile(Context ctx) {
        return new File(ctx.getFilesDir(), "ubuntu/tmp/napcat-run.log");
    }

    static boolean ready(Context ctx) {
        return ProcessJanitor.protocolReady(ctx);
    }

    /** 6099 + 进程在：协议端运行中（QQ 可能在等扫码），不要重启。 */
    static boolean runtimeReady(Context ctx) {
        return ProcessJanitor.protocolRuntimeReady(ctx);
    }

    /** 触发一次协议端启动；60 秒内重复调用直接忽略。返回是否真正发起了启动。
     *  扫码等待期不重启（静默 30 分钟），只是写 need_qr.flag。 */
    static boolean requestStart(Context ctx) {
        if (runtimeReady(ctx)) {
            return false;
        }
        // 重试限制已触发：协议端是被我们主动停掉的，等用户点扫码/重启再说
        if (guardFile(ctx).exists()) {
            return false;
        }
        // 快速节流：先做不耗网络的检查，避免每个调用方都去连 /api/qq
        synchronized (LOCK) {
            if (starting || IN_HEAL.get()
                    || System.currentTimeMillis() - lastStart < 60000L) {
                return false;
            }
        }
        long now = System.currentTimeMillis();
        if (now < cooldownUntil) {
            return false;
        }
        // 扫码等待态：协议端在，只是没登录，重启只会反复蹬掉扫码窗口
        if (qrWaiting(ctx)) {
            writeNeedQr(ctx);
            cooldownUntil = now + QR_SILENCE_MS;
            android.util.Log.i("botagent", "PROTO 扫码等待中，30 分钟内不再自愈（need_qr.flag）");
            return false;
        }
        synchronized (LOCK) {
            now = System.currentTimeMillis();
            if (starting || IN_HEAL.get() || now - lastStart < 60000L
                    || now < cooldownUntil) {
                return false;
            }
            starting = true;
            lastStart = now;
        }
        Thread t = new Thread(new StartTask(ctx), "proto-heal");
        t.setDaemon(true);
        t.start();
        return true;
    }

    /** webui 的 nap_state 是否处于扫码等待（waiting_qrcode / generating_qrcode）。 */
    static boolean qrWaiting(Context ctx) {
        String st = ProcessJanitor.napState(ctx);
        return "waiting_qrcode".equals(st) || "generating_qrcode".equals(st);
    }

    /**
     * 周期巡检（ProtoWatchdog 每 60 秒调用一次）：
     *  1) online → 清掉 need_qr / guard / 通知状态；
     *  2) 掉线态（waiting_qrcode / generating_qrcode / logged_out）→ 写 need_qr.flag
     *     + 发一次掉线通知；
     *  3) 重试限制：10 分钟内失败 ≥5 次 或 need_qr 持续 ≥15 分钟 → 停协议端进程组，
     *     写 guard，之后不再自动重启。
     */
    static void tick(Context ctx) {
        try {
            String st = ProcessJanitor.napState(ctx);
            if ("online".equals(st)) {
                clearDropState(ctx);
                return;
            }
            boolean dropped = "waiting_qrcode".equals(st) || "generating_qrcode".equals(st)
                    || "logged_out".equals(st);
            if (!dropped) {
                return;
            }
            // 掉线/需扫码：保证 need_qr.flag 在（首次写入时记录日志偏移），并发通知（去重）
            writeNeedQr(ctx);
            AlertNotifier.notifyQqOffline(ctx);
            if (guardFile(ctx).exists()) {
                return;
            }
            long age = needQrAgeMs(ctx);
            if (age < 0) {
                return;
            }
            int fails = countLoginFailuresSinceOffset(ctx);
            boolean tooMany = age <= RETRY_WINDOW_MS && fails >= RETRY_MIN_FAILS;
            boolean tooLong = age >= QR_GUARD_MS;
            if (tooMany || tooLong) {
                stopByRetryGuard(ctx, tooLong ? "need_qr_timeout" : "login_fail_burst",
                        age, fails);
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "PROTO tick 异常 " + t);
        }
    }

    /** 「需扫码」状态文件内容为 "秒级时间戳|waiting_qrcode"；首次写入后不再覆盖，保留起始时间。 */
    static void writeNeedQr(Context ctx) {
        try {
            File f = needQrFile(ctx);
            if (f.exists()) {
                return;
            }
            File d = f.getParentFile();
            if (d != null) {
                d.mkdirs();
            }
            java.io.FileWriter w = new java.io.FileWriter(f, false);
            w.write((System.currentTimeMillis() / 1000L) + "|waiting_qrcode\n");
            w.close();
            writeLogOffset(ctx);
            android.util.Log.i("botagent", "PROTO 写 need_qr.flag（掉线/需扫码起始）");
        } catch (Throwable t) {
            android.util.Log.i("botagent", "PROTO 写 need_qr.flag 失败 " + t);
        }
    }

    /** 协议端恢复到 online 后清掉「需扫码」标记（ProtoWatchdog 周期调用；无标记时不发请求）。 */
    static void clearNeedQrIfOnline(Context ctx) {
        try {
            if (!needQrFile(ctx).exists() && !guardFile(ctx).exists()) {
                return;
            }
            if ("online".equals(ProcessJanitor.napState(ctx))) {
                clearDropState(ctx);
            }
        } catch (Throwable ignored) {
        }
    }

    /** 清掉所有掉线/需扫码/重试限制状态（恢复 online 时用）。 */
    static void clearDropState(Context ctx) {
        boolean hadQr = needQrFile(ctx).exists();
        boolean hadGuard = guardFile(ctx).exists();
        deleteQuietly(needQrFile(ctx));
        deleteQuietly(offsetFile(ctx));
        deleteQuietly(guardFile(ctx));
        if (hadQr || hadGuard) {
            android.util.Log.i("botagent", "PROTO 已 online，清除 need_qr/guard 标记");
            // 通知去重标记与通知本身也一起撤掉
            AlertNotifier.clearQqOffline(ctx);
        }
    }

    /**
     * 用户主动「扫码」/重启协议端前调用：清 need_qr / guard / 日志偏移 / 通知状态，
     * 并重置启动节流，保证能重新生成二维码、App 自愈能重新拉起协议端。
     */
    static void clearNeedQrForRestart(Context ctx) {
        deleteQuietly(needQrFile(ctx));
        deleteQuietly(offsetFile(ctx));
        deleteQuietly(guardFile(ctx));
        AlertNotifier.clearQqOffline(ctx);
        synchronized (LOCK) {
            cooldownUntil = 0L;
            lastStart = 0L;
        }
        android.util.Log.i("botagent", "PROTO 用户主动扫码/重启：已清 need_qr/guard，允许重新出码");
    }

    private static boolean deleteQuietly(File f) {
        try {
            return f != null && f.exists() && f.delete();
        } catch (Throwable ignored) {
            return false;
        }
    }

    private static long needQrAgeMs(Context ctx) {
        try {
            File f = needQrFile(ctx);
            if (!f.isFile()) {
                return -1L;
            }
            String s = new String(java.nio.file.Files.readAllBytes(f.toPath()), "UTF-8").trim();
            long ts = Long.parseLong(s.split("\\|")[0].trim());
            return Math.max(0L, System.currentTimeMillis() - ts * 1000L);
        } catch (Throwable t) {
            return -1L;
        }
    }

    private static void writeLogOffset(Context ctx) {
        try {
            long len = napLogFile(ctx).length();
            java.io.FileWriter w = new java.io.FileWriter(offsetFile(ctx), false);
            w.write(String.valueOf(len));
            w.close();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "PROTO 写日志偏移失败 " + t);
        }
    }

    private static long readLogOffset(Context ctx) {
        try {
            String s = new String(java.nio.file.Files.readAllBytes(
                    offsetFile(ctx).toPath()), "UTF-8").trim();
            return Long.parseLong(s);
        } catch (Throwable t) {
            return -1L;
        }
    }

    /** 统计本次掉线后 napcat-run.log 里登录失败的行数（最多读最近 512KB）。 */
    static int countLoginFailuresSinceOffset(Context ctx) {
        try {
            File log = napLogFile(ctx);
            if (!log.isFile()) {
                return 0;
            }
            long len = log.length();
            long off = readLogOffset(ctx);
            if (off < 0 || off > len) {
                off = Math.max(0L, len - 512L * 1024L);
            }
            long from = Math.max(off, len - 512L * 1024L);
            long n = len - from;
            if (n <= 0) {
                return 0;
            }
            byte[] buf = new byte[(int) Math.min(n, 512L * 1024L)];
            java.io.RandomAccessFile raf = new java.io.RandomAccessFile(log, "r");
            try {
                raf.seek(from);
                raf.readFully(buf);
            } finally {
                raf.close();
            }
            String s = new String(buf, "UTF-8");
            int count = 0;
            for (String line : s.split("\n")) {
                if (line.contains("Login Error") || line.contains("登录失败")
                        || line.contains("登录态已失效") || line.contains("快速登录失败")
                        || line.contains("重新登录")) {
                    count++;
                }
            }
            return count;
        } catch (Throwable t) {
            return 0;
        }
    }

    /** 重试限制触发：写 guard 标记 → 通知一次 → TERM→3s→KILL 协议端进程组。 */
    private static void stopByRetryGuard(final Context ctx, String reason,
                                         long ageMs, int fails) {
        synchronized (LOCK) {
            if (guardFile(ctx).exists()) {
                return;
            }
            try {
                File d = guardFile(ctx).getParentFile();
                if (d != null) {
                    d.mkdirs();
                }
                java.io.FileWriter w = new java.io.FileWriter(guardFile(ctx), false);
                w.write((System.currentTimeMillis() / 1000L) + "|" + reason
                        + "|age=" + (ageMs / 1000L) + "s|fails=" + fails + "\n");
                w.close();
            } catch (Throwable t) {
                android.util.Log.i("botagent", "PROTO 写 guard 失败 " + t);
            }
        }
        android.util.Log.i("botagent", "PROTO 重试限制触发 reason=" + reason
                + " age=" + (ageMs / 1000L) + "s fails=" + fails
                + "：停止协议端，等待用户扫码/重启");
        // 先写 need_qr（保留给远程/通知），再发一次「已停止自动重试」通知
        writeNeedQr(ctx);
        AlertNotifier.notifyRetryStopped(ctx, reason);
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    // TERM → 3s → KILL napcat-run / qq / dbus / Xvfb（与 proto_restart.py 对齐）
                    int n = ProcessJanitor.killProtocolResidue();
                    android.util.Log.i("botagent", "PROTO 重试限制：协议端进程组已停止 matched=" + n);
                } catch (Throwable t2) {
                    android.util.Log.i("botagent", "PROTO 重试限制停进程失败 " + t2);
                }
            }
        }, "proto-guard-stop");
        t.setDaemon(true);
        t.start();
    }

    /** 等协议端完全就绪，最多 timeoutMs；期间持续触发启动。 */
    static boolean waitReady(Context ctx, long timeoutMs) {
        long deadline = System.currentTimeMillis() + timeoutMs;
        while (System.currentTimeMillis() < deadline) {
            if (ready(ctx)) {
                return true;
            }
            requestStart(ctx);
            try {
                Thread.sleep(3000L);
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
        return ready(ctx);
    }

    private static final class StartTask implements Runnable {

        private final Context ctx;

        StartTask(Context c) {
            this.ctx = c;
        }

        @Override
        public void run() {
            if (!IN_HEAL.compareAndSet(false, true)) {
                synchronized (LOCK) {
                    starting = false;
                }
                return;
            }
            try {
                android.util.Log.i("botagent", "PROTO 自愈：启动协议端");
                // P0 审计修复：先清旧实例（dbus 孤儿 / 旧 proot / qq），否则 6099 不释放
                android.util.Log.i("botagent", "PROTO 自愈前清理残留="
                        + ProcessJanitor.killProtocolResidue());
                Extension e = new Extension(ctx, Extension.QQ_ID, "QQ 协议端", "用户自备安装包");
                e.writeScripts();
                Container c = new Container(ctx);
                if (!c.ready()) {
                    android.util.Log.i("botagent", "PROTO 容器未就绪，跳过");
                    return;
                }
                c.push(new java.io.File(e.dir(), "napcat-run.sh"),
                        "run-napcat-run.sh", null);
                // timeoutSec=0：不装 RunWatchdog。协议端是长驻进程，900s 看门狗到点会
                // killTree 掉 proot+QQ+dbus，造成每 15 分钟掉线一次（2.2.275 根因）。
                c.run(new String[]{"/bin/sh", "/tmp/run-napcat-run.sh"}, 0, null);
                android.util.Log.i("botagent", "PROTO 启动脚本执行结束（进程退出，wait 返回）");
            } catch (Throwable t) {
                // 包括 StackOverflowError：记录后冷却 60 秒，禁止继续递归自愈
                cooldownUntil = System.currentTimeMillis() + 60000L;
                android.util.Log.i("botagent", "PROTO 自愈失败 " + t);
            } finally {
                IN_HEAL.set(false);
                synchronized (LOCK) {
                    starting = false;
                }
            }
        }
    }
}
