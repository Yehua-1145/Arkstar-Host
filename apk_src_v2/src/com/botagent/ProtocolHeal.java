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
 *
 * 2.2.277-exp.1（C 线实验，不进正式发布）——「低速快速登录重试」：
 *  · need_qr ≥15 分钟停协议端（proto_guard）后，不再一直干等人工扫码；
 *  · 若 config.json 的 proto_retry.enabled 为 true（缺省/非法均为 true，实验版默认开）：
 *    停止后每 interval_min（默认 30）分钟只重启一次协议端，走脚本里既有的
 *    NAPCAT_QUICK_ACCOUNT 快速登录（不生成/不刷新二维码，不碰 .napcat_secret/qrcode.png），
 *    最多 max_hours（默认 6）小时 / 12 次；任一次 online 立即清 need_qr/proto_guard/通知；
 *    全部失败则彻底停止，保留 need_qr 并补一条「多次重试失败，请扫码」通知；
 *  · 尝试串行（IN_RETRY），协议端在线或用户正在扫码/验证（qrcode_scanned/initializing/
 *    captcha/verification/verify）时不打断、不消耗次数；
 *  · enabled=false 时与 2.2.277 行为完全一致（不建重试状态、不重启、只等人工扫码）。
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

    /** 低速重试是否正在跑：保证同一时刻只有一次尝试（不并发重启协议端）。 */
    private static final java.util.concurrent.atomic.AtomicBoolean IN_RETRY =
            new java.util.concurrent.atomic.AtomicBoolean(false);

    /** 一次低速重试的观察窗口：只重启协议端，等快速登录结果 3 分钟。 */
    static final long RETRY_ATTEMPT_WINDOW_MS = 3L * 60L * 1000L;
    /** 发起重启前等「唯一自愈启动线程」退出（IN_HEAL=false）的上限，保证串行。 */
    static final long RETRY_HEAL_IDLE_TIMEOUT_MS = 15L * 1000L;
    /** 重试时的轮询间隔。 */
    static final long RETRY_POLL_MS = 10L * 1000L;

    /** 低速重试配置（来自 files/aibot/config.json 的 proto_retry 段）。 */
    private static final class RetryCfg {
        boolean enabled = true;
        int intervalMin = ProtoRetryPolicy.DEFAULT_INTERVAL_MIN;
        int maxHours = ProtoRetryPolicy.DEFAULT_MAX_HOURS;
        int maxAttempts = ProtoRetryPolicy.maxAttempts(
                ProtoRetryPolicy.DEFAULT_INTERVAL_MIN, ProtoRetryPolicy.DEFAULT_MAX_HOURS);
    }

    /** files/aibot/proto_retry.state 的内容：开始时间/次数/上次尝试/结果（秒级时间戳）。 */
    private static final class RetryState {
        long startMs;
        int attempts;
        long lastAttemptMs;
        String result = "";
    }

    /** 需扫码/掉线状态标记（Java 写，webui 读：/api/qq?need_qr）。 */
    static File needQrFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/need_qr.flag");
    }

    /** 重试限制触发后置位：存在时不再自动拉起协议端。 */
    static File guardFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/proto_guard.flag");
    }

    /** 低速重试调度状态（Java 写；内容 "开始秒|次数|上次尝试秒|结果"）。 */
    static File retryStateFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/proto_retry.state");
    }

    /** 低速重试流水日志（时间|结果），最多保留 128KB，故障时可 `adb pull` 取证。 */
    static File retryLogFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/proto_retry.log");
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
            // 停止态（proto_guard）：协议端已被主动停掉，进入「低速快速登录重试」调度。
            // 保留 2.2.277 的「保证 need_qr/掉线通知存在」行为；开启重试时才额外做尝试。
            if (guardFile(ctx).exists()) {
                if (dropped) {
                    writeNeedQr(ctx);
                    AlertNotifier.notifyQqOffline(ctx);
                }
                tickRetry(ctx, st);
                return;
            }
            if (!dropped) {
                return;
            }
            // 掉线/需扫码：保证 need_qr.flag 在（首次写入时记录日志偏移），并发通知（去重）
            writeNeedQr(ctx);
            AlertNotifier.notifyQqOffline(ctx);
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

    // ---------------- 低速快速登录重试（2.2.277-exp.1 实验） ----------------

    /** 读 files/aibot/config.json（最多 128KB）；读不到/非法返回空对象。 */
    private static org.json.JSONObject readHostConfig(Context ctx) {
        try {
            File f = new File(ctx.getFilesDir(), "aibot/config.json");
            if (!f.isFile() || f.length() <= 0) {
                return new org.json.JSONObject();
            }
            byte[] b = new byte[(int) Math.min(f.length(), 128L * 1024L)];
            java.io.FileInputStream in = new java.io.FileInputStream(f);
            int n;
            try {
                n = in.read(b);
            } finally {
                in.close();
            }
            if (n <= 0) {
                return new org.json.JSONObject();
            }
            return new org.json.JSONObject(new String(b, 0, n, "UTF-8"));
        } catch (Throwable t) {
            return new org.json.JSONObject();
        }
    }

    /** 读 proto_retry 配置；缺省/非法回退实验默认（enabled=true / 30 分钟 / 6 小时）。 */
    private static RetryCfg retryCfg(Context ctx) {
        RetryCfg c = new RetryCfg();
        try {
            org.json.JSONObject root = readHostConfig(ctx);
            org.json.JSONObject o = root.optJSONObject("proto_retry");
            if (o == null) {
                return c;
            }
            c.enabled = o.optBoolean("enabled", true);
            c.intervalMin = ProtoRetryPolicy.intervalMin(o.optInt("interval_min", 0));
            c.maxHours = ProtoRetryPolicy.maxHours(o.optInt("max_hours", 0));
            c.maxAttempts = ProtoRetryPolicy.maxAttempts(c.intervalMin, c.maxHours);
        } catch (Throwable t) {
            // 配置损坏：回退实验默认，不影响 NapCat 在线时的既有行为
        }
        return c;
    }

    /** 协议端是否已在线（nap_state=online 或 OneBot 3001 已监听）。 */
    private static boolean isOnline(Context ctx, String napState) {
        if ("online".equals(napState)) {
            return true;
        }
        try {
            return ProcessJanitor.portAlive(3001);
        } catch (Throwable t) {
            return false;
        }
    }

    /**
     * 用户是否正在扫码/验证：这些阶段（qrcode_scanned/initializing/captcha/verification/
     * verify/new_device）绝不打断，也不消耗重试次数。
     */
    private static boolean scanInProgress(Context ctx, String napState) {
        if ("verify".equals(napState)) {
            return true;
        }
        String phase = ProcessJanitor.napPhase(ctx);
        return "qrcode_scanned".equals(phase) || "initializing".equals(phase)
                || "captcha".equals(phase) || "verification".equals(phase)
                || "new_device".equals(phase) || "verify".equals(phase);
    }

    /**
     * 停止态（proto_guard 存在）下的低速重试调度，由 ProtoWatchdog 每 60 秒调一次：
     *  1) 配置关闭 → 删状态、什么都不做（与 2.2.277 一致）；
     *  2) 已在线 → 视为重试成功，清 need_qr/guard/通知；
     *  3) 用户正在扫码/验证 → 不打断；
     *  4) 首次进入 → 建状态，30 分钟后开始第一次尝试；
     *  5) 到点 → 起 proto-retry 线程做一次串行重启；预算用完 → 彻底停止 + 补通知。
     */
    private static void tickRetry(Context ctx, String napState) {
        RetryCfg cfg = retryCfg(ctx);
        if (!cfg.enabled) {
            // 关闭时与 2.2.277 完全一致：不建状态、不重试，安静等人工扫码
            if (retryStateFile(ctx).exists()) {
                deleteQuietly(retryStateFile(ctx));
            }
            return;
        }
        // guard 在时 need_qr 必须还在（供 WebUI/远程判断「仍需扫码」）
        writeNeedQr(ctx);
        RetryState s = readRetryState(ctx);
        long now = System.currentTimeMillis();
        // 预算已用完：彻底停止，不再探测扫码、不再重启（保留 need_qr 等人工扫码）
        if (s != null && "exhausted".equals(s.result)) {
            if (isOnline(ctx, napState)) {
                retrySucceeded(ctx, s, "online");
            }
            return;
        }
        if (IN_RETRY.get()) {
            return;
        }
        if (isOnline(ctx, napState)) {
            retrySucceeded(ctx, s, "online");
            return;
        }
        if (scanInProgress(ctx, napState)) {
            return;
        }
        if (s == null) {
            s = new RetryState();
            s.startMs = now;
            s.attempts = 0;
            s.lastAttemptMs = 0L;
            s.result = "scheduled";
            writeRetryState(ctx, s);
            android.util.Log.i("botagent", "PROTO 低速重试已排程：" + ProtoRetryPolicy.describe(
                    cfg.intervalMin, cfg.maxHours) + "（只重启协议端走快速登录，不生成/刷新二维码）");
            appendRetryLog(ctx, "scheduled|interval=" + cfg.intervalMin + "min|max="
                    + cfg.maxHours + "h/" + cfg.maxAttempts + "attempts");
            return;
        }
        int decision = ProtoRetryPolicy.decide(s.startMs, s.attempts, s.lastAttemptMs,
                now, cfg.intervalMin, cfg.maxHours);
        if (decision == ProtoRetryPolicy.DECISION_EXHAUSTED) {
            markRetryExhausted(ctx, s, cfg);
            return;
        }
        if (decision != ProtoRetryPolicy.DECISION_ATTEMPT) {
            return;
        }
        Thread t = new Thread(new RetryTask(ctx, cfg), "proto-retry");
        t.setDaemon(true);
        t.start();
    }

    /** 预算（次数或时长）用完：彻底停止，保留 need_qr，补一条「多次重试失败」通知（只一次）。 */
    private static void markRetryExhausted(Context ctx, RetryState s, RetryCfg cfg) {
        if ("exhausted".equals(s.result)) {
            return;
        }
        s.result = "exhausted";
        writeRetryState(ctx, s);
        long elapsedSec = Math.max(0L, (System.currentTimeMillis() - s.startMs) / 1000L);
        android.util.Log.i("botagent", "PROTO 低速重试结束：已尝试 " + s.attempts + "/"
                + cfg.maxAttempts + " 次、约 " + (elapsedSec / 3600L)
                + " 小时仍失败；彻底停止自动重试，保留 need_qr 等人工扫码");
        appendRetryLog(ctx, "exhausted|attempts=" + s.attempts + "/" + cfg.maxAttempts
                + "|elapsed=" + elapsedSec + "s");
        AlertNotifier.notifyRetryExhausted(ctx,
                "已自动重试 " + s.attempts + " 次（" + cfg.maxHours + " 小时内）仍失败");
    }

    /** 重试成功：写流水 → 清 need_qr/guard/offset/通知/重试状态。 */
    private static void retrySucceeded(Context ctx, RetryState s, String how) {
        int attempts = s == null ? 0 : s.attempts;
        long elapsedSec = s == null || s.startMs <= 0L ? -1L
                : Math.max(0L, (System.currentTimeMillis() - s.startMs) / 1000L);
        appendRetryLog(ctx, "success|attempts=" + attempts + "|elapsed=" + elapsedSec
                + "s|how=" + how);
        android.util.Log.i("botagent", "PROTO 低速重试成功（attempts=" + attempts + "，elapsed="
                + elapsedSec + "s，how=" + how + "）：恢复 online，清除 need_qr/guard/通知");
        deleteQuietly(retryStateFile(ctx));
        clearDropState(ctx);
    }

    /** 串行的一次低速重试：只重启协议端（复用唯一自愈启动路径）→ 等快速登录 → 失败再停回去。 */
    private static final class RetryTask implements Runnable {

        private final Context ctx;
        private final RetryCfg cfg;

        RetryTask(Context c, RetryCfg cfg) {
            this.ctx = c;
            this.cfg = cfg;
        }

        @Override
        public void run() {
            if (!IN_RETRY.compareAndSet(false, true)) {
                return;
            }
            try {
                runAttempt();
            } catch (Throwable t) {
                android.util.Log.i("botagent", "PROTO 低速重试异常 " + t);
                record("error", "exception=" + t);
            } finally {
                IN_RETRY.set(false);
            }
        }

        private void runAttempt() {
            if (!retryCfg(ctx).enabled) {
                log("配置已关闭，放弃本次");
                return;
            }
            if (!guardFile(ctx).exists()) {
                log("guard 已被清除（用户介入），放弃本次");
                return;
            }
            String st = ProcessJanitor.napState(ctx);
            if (isOnline(ctx, st)) {
                retrySucceeded(ctx, readRetryState(ctx), "online");
                return;
            }
            if (scanInProgress(ctx, st)) {
                log("检测到用户正在扫码/验证，不打断");
                return;
            }
            // 串行保证①：先清掉可能残留的协议端进程（普通停止态通常没有）
            int residue = ProcessJanitor.killProtocolResidue();
            if (residue > 0) {
                log("重启前清理协议端残留 matched=" + residue);
            }
            // 串行保证②：等上一个自愈启动线程退出（IN_HEAL=false），避免并发重启
            if (!waitHealIdle(RETRY_HEAL_IDLE_TIMEOUT_MS)) {
                recordBusy();
                return;
            }
            RetryState s = readRetryState(ctx);
            if (s == null) {
                log("重试状态已被清除（用户介入），放弃本次");
                return;
            }
            s.attempts++;
            s.lastAttemptMs = System.currentTimeMillis();
            s.result = "running";
            writeRetryState(ctx, s);
            log("第 " + s.attempts + "/" + cfg.maxAttempts + " 次开始：只重启协议端走快速登录"
                    + "（不生成/刷新二维码）");
            appendRetryLog(ctx, "attempt=" + s.attempts + "/" + cfg.maxAttempts + "|start");
            // 清启动节流；直接复用 StartTask（killProtocolResidue → napcat-run.sh，
            // 脚本里 NAPCAT_QUICK_ACCOUNT 会尝试快速登录）
            synchronized (LOCK) {
                cooldownUntil = 0L;
                lastStart = 0L;
            }
            Thread starter = new Thread(new StartTask(ctx), "proto-retry-start");
            starter.setDaemon(true);
            starter.start();
            long t0 = System.currentTimeMillis();
            long deadline = t0 + RETRY_ATTEMPT_WINDOW_MS;
            String finalState = "timeout";
            for (;;) {
                sleepQuietly(RETRY_POLL_MS);
                long now = System.currentTimeMillis();
                st = ProcessJanitor.napState(ctx);
                if (isOnline(ctx, st)) {
                    retrySucceeded(ctx, s, "online");
                    return;
                }
                if (!guardFile(ctx).exists() || !retryStateFile(ctx).exists()) {
                    log("重试期间用户已介入（guard/state 被清），放弃本次，不停止协议端");
                    return;
                }
                if (scanInProgress(ctx, st)) {
                    record("user_scan", "nap_state=" + sanitize(st));
                    log("检测到用户正在扫码/验证，不打断；本次重试交给用户完成");
                    return;
                }
                if (!IN_HEAL.get() && now - t0 >= 20000L && !runtimeReady(ctx)) {
                    finalState = st == null || st.length() == 0 ? "not_running" : st;
                    break;
                }
                if (now >= deadline) {
                    finalState = st == null || st.length() == 0 ? "not_running" : st;
                    break;
                }
            }
            // 收尾前再确认一次：可能刚好登录成功 / 用户开始扫码 / 用户主动重启
            st = ProcessJanitor.napState(ctx);
            if (isOnline(ctx, st)) {
                retrySucceeded(ctx, s, "online_late");
                return;
            }
            if (scanInProgress(ctx, st)) {
                record("user_scan", "nap_state=" + sanitize(st));
                log("检测到用户正在扫码/验证，不打断；本次重试交给用户完成");
                return;
            }
            if (!guardFile(ctx).exists() || !retryStateFile(ctx).exists()) {
                log("重试期间用户已介入（guard/state 被清），放弃本次，不停止协议端");
                return;
            }
            log("第 " + s.attempts + "/" + cfg.maxAttempts + " 次失败 result=" + finalState
                    + "：停止协议端，保持停止态，等下一个间隔再试");
            int killed = ProcessJanitor.killProtocolResidue();
            record(sanitize(finalState), "nap_state=" + sanitize(st) + "|killed=" + killed);
        }

        private void record(String result, String extra) {
            RetryState s = readRetryState(ctx);
            if (s != null) {
                s.lastAttemptMs = System.currentTimeMillis();
                s.result = sanitize(result);
                writeRetryState(ctx, s);
            }
            appendRetryLog(ctx, "attempt=" + (s == null ? "?" : String.valueOf(s.attempts))
                    + "|result=" + sanitize(result) + "|" + extra);
        }

        /** 自愈启动线程没退出（极少见）：跳过本次，下个间隔再来，避免并发重启。 */
        private void recordBusy() {
            RetryState s = readRetryState(ctx);
            if (s != null) {
                s.lastAttemptMs = System.currentTimeMillis();
                s.result = "busy";
                writeRetryState(ctx, s);
            }
            appendRetryLog(ctx, "result=busy|自愈启动线程未退出，跳过本次");
            log("自愈启动线程未退出（串行保护），跳过本次，等下一个间隔");
        }

        private void log(String msg) {
            android.util.Log.i("botagent", "PROTO 低速重试 " + msg);
        }
    }

    /** 等 IN_HEAL 清空（唯一自愈启动线程退出）；超时返回 false。 */
    private static boolean waitHealIdle(long timeoutMs) {
        long deadline = System.currentTimeMillis() + timeoutMs;
        while (IN_HEAL.get()) {
            if (System.currentTimeMillis() >= deadline) {
                return false;
            }
            sleepQuietly(500L);
        }
        return true;
    }

    private static void sleepQuietly(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
        }
    }

    /** 结果/状态串里不允许出现分隔符或换行，避免状态文件被写坏。 */
    private static String sanitize(String s) {
        if (s == null) {
            return "";
        }
        String out = s.replace('|', '_').replace('\n', '_').replace('\r', '_')
                .replace(' ', '_').trim();
        return out.length() > 40 ? out.substring(0, 40) : out;
    }

    private static RetryState readRetryState(Context ctx) {
        try {
            File f = retryStateFile(ctx);
            if (!f.isFile()) {
                return null;
            }
            String s = new String(java.nio.file.Files.readAllBytes(f.toPath()), "UTF-8").trim();
            String[] a = s.split("\\|", -1);
            if (a.length < 4) {
                return null;
            }
            RetryState st = new RetryState();
            st.startMs = Long.parseLong(a[0].trim()) * 1000L;
            st.attempts = Integer.parseInt(a[1].trim());
            st.lastAttemptMs = Long.parseLong(a[2].trim()) * 1000L;
            st.result = a[3].trim();
            return st;
        } catch (Throwable t) {
            return null;
        }
    }

    private static void writeRetryState(Context ctx, RetryState s) {
        try {
            File f = retryStateFile(ctx);
            File d = f.getParentFile();
            if (d != null) {
                d.mkdirs();
            }
            java.io.FileWriter w = new java.io.FileWriter(f, false);
            w.write((s.startMs / 1000L) + "|" + s.attempts + "|"
                    + (s.lastAttemptMs / 1000L) + "|" + sanitize(s.result) + "\n");
            w.close();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "PROTO 写重试状态失败 " + t);
        }
    }

    /** 追加一行重试流水（时间|结果）；超过 128KB 先清空，避免无限增长。 */
    private static void appendRetryLog(Context ctx, String msg) {
        try {
            File f = retryLogFile(ctx);
            File d = f.getParentFile();
            if (d != null) {
                d.mkdirs();
            }
            if (f.length() > 128L * 1024L) {
                deleteQuietly(f);
            }
            java.io.FileWriter w = new java.io.FileWriter(f, true);
            w.write(nowText() + "|" + msg + "\n");
            w.close();
        } catch (Throwable ignored) {
        }
    }

    private static String nowText() {
        try {
            return new java.text.SimpleDateFormat("yyyy-MM-dd HH:mm:ss")
                    .format(new java.util.Date());
        } catch (Throwable t) {
            return String.valueOf(System.currentTimeMillis() / 1000L);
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
        // 低速重试状态一并清掉（成功/恢复 online/用户重启都会走到这里或 clearNeedQrForRestart）
        deleteQuietly(retryStateFile(ctx));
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
        // 用户介入：取消后续低速重试，避免和手动扫码/重启打架
        deleteQuietly(retryStateFile(ctx));
        AlertNotifier.clearQqOffline(ctx);
        synchronized (LOCK) {
            cooldownUntil = 0L;
            lastStart = 0L;
        }
        android.util.Log.i("botagent", "PROTO 用户主动扫码/重启：已清 need_qr/guard/重试状态，允许重新出码");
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
        // 实验版：按 proto_retry 配置排程低速快速登录重试；关闭时与 2.2.277 完全一致
        try {
            RetryCfg rcfg = retryCfg(ctx);
            if (rcfg.enabled) {
                RetryState rs = new RetryState();
                rs.startMs = System.currentTimeMillis();
                rs.attempts = 0;
                rs.lastAttemptMs = 0L;
                rs.result = "guard_stopped";
                writeRetryState(ctx, rs);
                appendRetryLog(ctx, "guard_stopped|reason=" + sanitize(reason)
                        + "|age=" + (ageMs / 1000L) + "s|fails=" + fails + "|"
                        + ProtoRetryPolicy.describe(rcfg.intervalMin, rcfg.maxHours));
                android.util.Log.i("botagent", "PROTO 低速重试已排程：" + ProtoRetryPolicy.describe(
                        rcfg.intervalMin, rcfg.maxHours)
                        + "（只重启协议端走快速登录，不生成/刷新二维码）");
            } else {
                deleteQuietly(retryStateFile(ctx));
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "PROTO 排程低速重试失败 " + t);
        }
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
