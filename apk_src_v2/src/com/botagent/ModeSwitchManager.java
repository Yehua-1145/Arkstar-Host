package com.botagent;

import android.content.Context;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.LinkedList;

/**
 * 机器人接管模式切换后的框架重启协调器（2.2.277-exp.2，实验版）。
 *
 * 背景（2026-12-12 发现的冲突）：bot_mode 从 framework（框架接管）切回 builtin
 * （内置机器人）后，之前按 takeover 启动的框架仍然连着 NapCat 的 OneBot（3001），
 * 和内置机器人双收消息。修法：
 *   · Python 写 bot_mode.txt 后，同时落一个 mode_switch_req.json 请求；
 *   · 本类轮询到请求（或发现 bot_mode 真正变化）后：
 *       1) 先停全部运行中的框架（Java 接口 Frameworks.stop，不 am force-stop App）；
 *       2) 再按「新模式」的启动参数全部拉起（Frameworks.start 内部按 effectiveMode
 *          选 capability/takeover：builtin 时强制 capability = 关平台、不接 OneBot）；
 *       3) 等待框架就绪，有超时；失败只记日志，不阻塞模式切换；
 *   · 不重启 App、不重启协议端（NapCat）；fw_sleep/fw_wake 文件信号只用于空闲休眠/
 *     唤醒，本类不使用；framework_modes.json 的单框架模式切换也会复用这里的单框架重启。
 *
 * 日志（logcat/botagent）：
 *   MODE switch <to><-<from> restart frameworks: [id...]
 */
final class ModeSwitchManager {

    private static final String TAG = "botagent";
    private static final String REQ_FILE = "mode_switch_req.json";
    private static final String STATE_FILE = "mode_switch_state.json";
    private static final long POLL_MS = 2000L;
    private static final long STOP_WAIT_MS = 10000L;
    private static final long READY_BUDGET_MS = 180000L;

    private static final Object LOCK = new Object();
    private static final LinkedList<Job> QUEUE = new LinkedList<Job>();
    private static volatile boolean workerAlive = false;
    private static volatile boolean started = false;
    private static volatile String lastMode = null;
    private static volatile String pendingMode = null;
    private static volatile JSONObject snapshot = null;
    private static volatile Context app = null;

    private ModeSwitchManager() {
    }

    /** 一次重启任务；ids == null 表示「当前运行中的全部框架」。 */
    private static final class Job {
        final String from;
        final String to;
        final ArrayList<String> ids;
        /** 日志用标签（例如 astrbot:capability<-takeover）；空则用 to<-from。 */
        final String label;

        Job(String from, String to, ArrayList<String> ids, String label) {
            this.from = from;
            this.to = to;
            this.ids = ids;
            this.label = label == null ? "" : label;
        }
    }

    // ---------------------------------------------------------------- 启动/轮询

    /** BotService 启动时调用一次（后台轮询 bot_mode 变化）。 */
    static void start(Context ctx) {
        if (ctx == null) {
            return;
        }
        synchronized (LOCK) {
            if (started) {
                return;
            }
            started = true;
            app = ctx.getApplicationContext();
            lastMode = RuntimeManager.botMode(app);
        }
        Thread t = new Thread(new Poller(), "mode-switch-poll");
        t.setDaemon(true);
        t.start();
        Log.i(TAG, "MODE switch watcher started mode=" + lastMode);
    }

    private static final class Poller implements Runnable {

        @Override
        public void run() {
            while (true) {
                try {
                    Thread.sleep(POLL_MS);
                } catch (InterruptedException ie) {
                    return;
                }
                Context ctx = app;
                if (ctx == null) {
                    continue;
                }
                try {
                    tick(ctx);
                } catch (Throwable t) {
                    Log.i(TAG, "MODE switch poll 异常 " + t);
                }
            }
        }
    }

    private static void tick(Context ctx) {
        JSONObject req = Frameworks.readJson(requestFile(ctx));
        if (req != null) {
            requestFile(ctx).delete();
            String cur = RuntimeManager.botMode(ctx);
            String to = normalizeMode(req.optString("to", ""));
            String from = req.optString("from", "");
            if (!cur.equals(to)) {
                // 请求已过期（处理前模式又被改过）：以 bot_mode.txt 当前值为准
                from = lastMode == null ? cur : lastMode;
                to = cur;
            } else if (from.length() == 0) {
                from = lastMode == null ? cur : lastMode;
            }
            pendingMode = null;
            lastMode = cur;
            enqueue(ctx, new Job(from, to, null, ""));
            return;
        }
        if (isBusy()) {
            return;
        }
        String cur = RuntimeManager.botMode(ctx);
        if (cur.equals(lastMode)) {
            pendingMode = null;
            return;
        }
        // 等一个轮询周期：Python 先写 bot_mode.txt 再写请求文件，
        // 多等一次让请求文件先被上面的分支消费，避免重复重启。
        if (cur.equals(pendingMode)) {
            pendingMode = null;
            String from = lastMode == null ? cur : lastMode;
            lastMode = cur;
            Log.i(TAG, "MODE switch 检测到 bot_mode 变化（无请求文件）：" + from + " -> " + cur);
            enqueue(ctx, new Job(from, cur, null, ""));
            return;
        }
        pendingMode = cur;
    }

    private static boolean isBusy() {
        synchronized (LOCK) {
            return workerAlive || !QUEUE.isEmpty();
        }
    }

    // ---------------------------------------------------------------- 对外入口

    /** 控制台读取的进度（JSON 字符串）：{busy,phase,from,to,frameworks,ready,queued,failed,message,ts}。 */
    static String stateJson() {
        JSONObject o = snapshot;
        if (o == null) {
            o = new JSONObject();
            try {
                o.put("busy", false);
                o.put("phase", "idle");
                o.put("message", "");
                o.put("ts", 0L);
            } catch (Throwable ignored) {
            }
        }
        return o.toString();
    }

    /** 单框架模式（接管/仅能力）变化：异步停/起该框架，返回是否已入队。 */
    static boolean requestOne(Context ctx, String id, String fromMode, String toMode) {
        if (ctx == null || !Frameworks.safeId(id)) {
            return false;
        }
        ArrayList<String> ids = new ArrayList<String>();
        ids.add(id);
        String label = id + ":" + normalizeFwMode(toMode) + "<-" + normalizeFwMode(fromMode);
        enqueue(ctx, new Job(normalizeFwMode(fromMode), normalizeFwMode(toMode), ids, label));
        return true;
    }

    private static String normalizeMode(String mode) {
        String s = mode == null ? "" : mode.trim().toLowerCase();
        if ("framework".equals(s) || "astrbot".equals(s)) {
            return "framework";
        }
        return "builtin";
    }

    private static String normalizeFwMode(String mode) {
        String s = mode == null ? "" : mode.trim().toLowerCase();
        return "capability".equals(s) ? "capability" : "takeover";
    }

    private static void enqueue(Context ctx, Job job) {
        if (ctx == null) {
            return;
        }
        synchronized (LOCK) {
            QUEUE.add(job);
            if (!workerAlive) {
                workerAlive = true;
                Thread t = new Thread(new Worker(ctx.getApplicationContext()),
                        "mode-switch-worker");
                t.setDaemon(true);
                t.start();
            }
        }
    }

    // ---------------------------------------------------------------- 执行

    private static final class Worker implements Runnable {

        private final Context ctx;

        Worker(Context c) {
            this.ctx = c;
        }

        @Override
        public void run() {
            while (true) {
                Job job;
                synchronized (LOCK) {
                    job = QUEUE.poll();
                    if (job == null) {
                        workerAlive = false;
                        return;
                    }
                    workerAlive = true;
                }
                try {
                    execute(ctx, job);
                } catch (Throwable t) {
                    Log.i(TAG, "MODE switch 重启异常 " + t);
                }
            }
        }
    }

    private static void execute(Context ctx, Job job) {
        long t0 = System.currentTimeMillis();
        ArrayList<String> ids = new ArrayList<String>();
        if (job.ids == null) {
            ids = runningFrameworkIds(ctx);
        } else {
            for (String id : job.ids) {
                if (!Frameworks.safeId(id)) {
                    continue;
                }
                // 只重启「当时确实在跑」的框架：避免把用户没开的框架顺带拉起来
                try {
                    JSONObject st = Frameworks.readState(ctx, id);
                    if (Frameworks.livePid(ctx, id, st) > 0
                            || "running".equals(Frameworks.normalizeStatus(st))) {
                        ids.add(id);
                    }
                } catch (Throwable ignored) {
                }
            }
        }
        String head = job.label.length() > 0 ? job.label : (job.to + "<-" + job.from);
        String label = "MODE switch " + head + " restart frameworks: "
                + listText(ids);
        Log.i(TAG, label);

        ArrayList<String> ready = new ArrayList<String>();
        ArrayList<String> queued = new ArrayList<String>();
        ArrayList<String> failed = new ArrayList<String>();

        if (ids.isEmpty()) {
            publish(ctx, job, t0, "done", ids, ready, queued, failed,
                    "没有运行中的框架，未重启");
            Log.i(TAG, label + " -> done（没有运行中的框架，跳过重启）");
            return;
        }

        // 1) 先全部停掉
        ArrayList<String> stopped = new ArrayList<String>();
        publish(ctx, job, t0, "stopping", ids, ready, queued, failed,
                "正在停止框架…");
        for (String id : ids) {
            String r;
            try {
                r = Frameworks.stop(ctx, id, new Container(ctx));
            } catch (Throwable t) {
                r = "停止失败：" + t;
            }
            Log.i(TAG, "MODE switch stop " + id + " -> " + r);
            if (r != null && r.startsWith("停止失败")) {
                failed.add(id);
            } else {
                stopped.add(id);
            }
            publish(ctx, job, t0, "stopping", ids, ready, queued, failed,
                    "正在停止框架 " + id + "…");
        }
        for (String id : stopped) {
            waitDead(ctx, id, STOP_WAIT_MS);
        }

        // 2) 按新模式的启动参数全部拉起
        publish(ctx, job, t0, "starting", ids, ready, queued, failed,
                "正在启动框架…");
        ArrayList<String> launched = new ArrayList<String>();
        for (String id : stopped) {
            String r;
            try {
                r = Frameworks.start(ctx, id, new Container(ctx));
            } catch (Throwable t) {
                r = "启动失败：" + t;
            }
            Log.i(TAG, "MODE switch start " + id + " mode="
                    + Frameworks.effectiveMode(ctx, id) + " -> " + r);
            if (r == null || r.contains("失败") || r.contains("正在安装")
                    || r.contains("依赖准备中")) {
                failed.add(id);
            } else {
                launched.add(id);
                if (r.startsWith("queued") || r.startsWith("等待")) {
                    queued.add(id);
                    Log.i(TAG, "MODE switch " + id + " 协议端未就绪，排队等待（不阻塞切换）");
                }
            }
            publish(ctx, job, t0, "starting", ids, ready, queued, failed,
                    "正在启动框架 " + id + "…");
        }

        // 3) 等待就绪（总预算 180s；queued 的不等，失败只记日志）
        long deadline = System.currentTimeMillis() + READY_BUDGET_MS;
        for (String id : launched) {
            if (queued.contains(id)) {
                continue;
            }
            long remain = deadline - System.currentTimeMillis();
            if (remain < 3000L) {
                failed.add(id);
                Log.i(TAG, "MODE switch 等待 " + id + " 就绪超时（总预算用尽）");
                continue;
            }
            boolean cap = Frameworks.MODE_CAPABILITY.equals(Frameworks.effectiveMode(ctx, id));
            long fwTimeout = Math.min(remain,
                    cap ? Frameworks.capabilityTimeoutMs(ctx, id) : 120000L);
            publish(ctx, job, t0, "waiting", ids, ready, queued, failed,
                    "等待框架 " + id + " 就绪…");
            boolean ok;
            try {
                ok = Frameworks.waitFrameworkReady(ctx, id, fwTimeout);
            } catch (Throwable t) {
                ok = false;
            }
            if (ok) {
                ready.add(id);
            } else {
                failed.add(id);
            }
            publish(ctx, job, t0, "waiting", ids, ready, queued, failed,
                    "等待框架 " + id + " 就绪…");
        }

        String message;
        if (failed.isEmpty()) {
            message = queued.isEmpty()
                    ? "框架已重启：" + listText(ready)
                    : "框架已重启" + listText(ready) + "；等待协议端就绪：" + listText(queued);
        } else {
            message = "框架重启完成，未就绪：" + listText(failed)
                    + (ready.isEmpty() ? "" : "；已就绪：" + listText(ready));
        }
        publish(ctx, job, t0, "done", ids, ready, queued, failed, message);
        long cost = System.currentTimeMillis() - t0;
        Log.i(TAG, label + " -> done ready=" + listText(ready)
                + " queued=" + listText(queued) + " failed=" + listText(failed)
                + " elapsed=" + (cost / 1000L) + "s");
    }

    private static ArrayList<String> runningFrameworkIds(Context ctx) {
        ArrayList<String> ids = new ArrayList<String>();
        try {
            JSONArray list = Frameworks.list(ctx);
            for (int i = 0; i < list.length(); i++) {
                JSONObject o = list.optJSONObject(i);
                if (o == null) {
                    continue;
                }
                String id = o.optString("id", "");
                if (!Frameworks.safeId(id)) {
                    continue;
                }
                if ("running".equals(o.optString("status", "")) && !ids.contains(id)) {
                    ids.add(id);
                }
            }
        } catch (Throwable t) {
            Log.i(TAG, "MODE switch 读取运行框架失败 " + t);
        }
        return ids;
    }

    private static void waitDead(Context ctx, String id, long timeoutMs) {
        long deadline = System.currentTimeMillis() + timeoutMs;
        while (System.currentTimeMillis() < deadline) {
            try {
                JSONObject st = Frameworks.readState(ctx, id);
                if (Frameworks.livePid(ctx, id, st) <= 0) {
                    return;
                }
            } catch (Throwable ignored) {
            }
            try {
                Thread.sleep(500L);
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                return;
            }
        }
    }

    private static void publish(Context ctx, Job job, long t0, String phase,
                                ArrayList<String> ids, ArrayList<String> ready,
                                ArrayList<String> queued, ArrayList<String> failed,
                                String message) {
        JSONObject o = new JSONObject();
        try {
            o.put("busy", !"done".equals(phase) && !"error".equals(phase));
            o.put("phase", phase);
            o.put("from", job.from);
            o.put("to", job.to);
            o.put("frameworks", toArray(ids));
            o.put("ready", toArray(ready));
            o.put("queued", toArray(queued));
            o.put("failed", toArray(failed));
            o.put("message", message == null ? "" : message);
            o.put("ts", System.currentTimeMillis());
            o.put("elapsedMs", System.currentTimeMillis() - t0);
        } catch (Throwable ignored) {
        }
        snapshot = o;
        try {
            File f = stateFile(ctx);
            File d = f.getParentFile();
            if (d != null) {
                d.mkdirs();
            }
            Frameworks.writeText(f, o.toString());
        } catch (Throwable ignored) {
        }
    }

    private static JSONArray toArray(ArrayList<String> ids) {
        JSONArray arr = new JSONArray();
        if (ids != null) {
            for (String id : ids) {
                arr.put(id);
            }
        }
        return arr;
    }

    private static String listText(ArrayList<String> ids) {
        if (ids == null || ids.isEmpty()) {
            return "[]";
        }
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < ids.size(); i++) {
            if (i > 0) {
                sb.append(',');
            }
            sb.append(ids.get(i));
        }
        return sb.append(']').toString();
    }

    // ---------------------------------------------------------------- 路径

    private static File aibotDir(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot");
    }

    static File requestFile(Context ctx) {
        return new File(aibotDir(ctx), REQ_FILE);
    }

    static File stateFile(Context ctx) {
        return new File(aibotDir(ctx), STATE_FILE);
    }
}
