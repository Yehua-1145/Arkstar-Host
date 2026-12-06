package com.botagent;

import android.content.Context;

/**
 * 协议端自愈：3001/6099 不齐时主动拉起 NapCat；60 秒节流，避免反复抢 Xvfb/QQ。
 * 启动逻辑复用 Extension 的 napcat-run.sh，与 ProtoWatchdog 同路径。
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

    static boolean ready(Context ctx) {
        return ProcessJanitor.protocolReady(ctx);
    }

    /** 6099 + 进程在：协议端运行中（QQ 可能在等扫码），不要重启。 */
    static boolean runtimeReady(Context ctx) {
        return ProcessJanitor.protocolRuntimeReady(ctx);
    }

    /** 触发一次协议端启动；60 秒内重复调用直接忽略。返回是否真正发起了启动。 */
    static boolean requestStart(Context ctx) {
        if (runtimeReady(ctx)) {
            return false;
        }
        if (System.currentTimeMillis() < cooldownUntil) {
            return false;
        }
        synchronized (LOCK) {
            long now = System.currentTimeMillis();
            if (starting || IN_HEAL.get() || now - lastStart < 60000L) {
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
                Extension e = new Extension(ctx, Extension.QQ_ID, "QQ 协议端", "用户自备安装包");
                e.writeScripts();
                Container c = new Container(ctx);
                if (!c.ready()) {
                    android.util.Log.i("botagent", "PROTO 容器未就绪，跳过");
                    return;
                }
                c.push(new java.io.File(e.dir(), "napcat-run.sh"),
                        "run-napcat-run.sh", null);
                c.run(new String[]{"/bin/sh", "/tmp/run-napcat-run.sh"}, 900, null);
                android.util.Log.i("botagent", "PROTO 启动脚本执行结束");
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
