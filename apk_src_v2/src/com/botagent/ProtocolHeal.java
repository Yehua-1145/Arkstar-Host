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

    /** 「需扫码」状态文件（files/aibot/need_qr.flag），内容为 "秒级时间戳|waiting_qrcode"。 */
    static File needQrFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/need_qr.flag");
    }

    static void writeNeedQr(Context ctx) {
        try {
            File f = needQrFile(ctx);
            File d = f.getParentFile();
            if (d != null) {
                d.mkdirs();
            }
            java.io.FileWriter w = new java.io.FileWriter(f, false);
            w.write((System.currentTimeMillis() / 1000L) + "|waiting_qrcode\n");
            w.close();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "PROTO 写 need_qr.flag 失败 " + t);
        }
    }

    /** 协议端恢复到 online 后清掉「需扫码」标记（ProtoWatchdog 周期调用；无标记时不发请求）。 */
    static void clearNeedQrIfOnline(Context ctx) {
        try {
            File f = needQrFile(ctx);
            if (!f.exists()) {
                return;
            }
            if ("online".equals(ProcessJanitor.napState(ctx))) {
                //noinspection ResultOfMethodCallIgnored
                f.delete();
                android.util.Log.i("botagent", "PROTO 已 online，清除 need_qr.flag");
            }
        } catch (Throwable ignored) {
        }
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
