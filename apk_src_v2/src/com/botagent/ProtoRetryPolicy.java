package com.botagent;

/**
 * 「低速快速登录重试」的纯调度策略（2.2.277-exp.1，C 线实验）。
 *
 * 设计目的：把「每隔 N 分钟试一次、最多 M 小时/K 次」的判断逻辑从 ProtocolHeal 里
 * 抽出来，做成不依赖 Android 的纯 Java，方便在桌面 JVM 上单测
 * （见 tools/ProtoRetryPolicyTest.java / tools/test_proto_retry.py）。
 *
 * 语义：
 *  · startMs       = 协议端被 proto_guard 停止、进入停止态的时间；
 *  · lastAttemptMs = 上一次「真正重启协议端尝试快速登录」的时间（0 = 还没试过）；
 *  · attempts      = 已经真正发起的尝试次数；
 *  · 第一次尝试发生在 startMs + interval，之后每 interval 一次；
 *  · 次数到 maxAttempts 或时间到 maxHours 即 EXHAUSTED（彻底停止，不再重试）。
 *
 * 非法配置一律回退默认值（与 Extension.perf 的处理一致）：
 *  interval_min 默认 30（允许 10~1440），max_hours 默认 6（允许 1~72）。
 */
final class ProtoRetryPolicy {

    private ProtoRetryPolicy() {
    }

    static final int DEFAULT_INTERVAL_MIN = 30;
    static final int DEFAULT_MAX_HOURS = 6;
    static final int MIN_INTERVAL_MIN = 10;
    static final int MAX_INTERVAL_MIN = 1440;
    static final int MIN_MAX_HOURS = 1;
    static final int MAX_MAX_HOURS = 72;
    static final int MIN_ATTEMPTS = 1;
    static final int MAX_ATTEMPTS = 100;

    /** 还没到下一次尝试时间。 */
    static final int DECISION_WAIT = 0;
    /** 到点了，可以发起一次尝试。 */
    static final int DECISION_ATTEMPT = 1;
    /** 次数/时间预算用完，彻底停止。 */
    static final int DECISION_EXHAUSTED = 2;

    static final long MINUTE_MS = 60L * 1000L;
    static final long HOUR_MS = 60L * MINUTE_MS;

    /** 允许的尝试间隔（分钟）；<=0 视为未配置 → 默认 30。 */
    static int intervalMin(int raw) {
        if (raw <= 0) {
            return DEFAULT_INTERVAL_MIN;
        }
        return Math.max(MIN_INTERVAL_MIN, Math.min(MAX_INTERVAL_MIN, raw));
    }

    static long intervalMs(int rawIntervalMin) {
        return (long) intervalMin(rawIntervalMin) * MINUTE_MS;
    }

    /** 允许的最长重试时长（小时）；<=0 视为未配置 → 默认 6。 */
    static int maxHours(int raw) {
        if (raw <= 0) {
            return DEFAULT_MAX_HOURS;
        }
        return Math.max(MIN_MAX_HOURS, Math.min(MAX_MAX_HOURS, raw));
    }

    static long maxDurationMs(int rawMaxHours) {
        return (long) maxHours(rawMaxHours) * HOUR_MS;
    }

    /** 由「时长 / 间隔」推出尝试次数上限（30 分钟 × 6 小时 = 12 次）。 */
    static int maxAttempts(int rawIntervalMin, int rawMaxHours) {
        long n = maxDurationMs(rawMaxHours) / intervalMs(rawIntervalMin);
        return (int) Math.max(MIN_ATTEMPTS, Math.min(MAX_ATTEMPTS, n));
    }

    /**
     * 调度决策。
     *
     * @param startMs       停止态开始时间（毫秒时间戳）
     * @param attempts      已尝试次数
     * @param lastAttemptMs 上次尝试时间；0/负数表示还没试过（以 startMs 为基准）
     * @param nowMs         当前时间
     * @return DECISION_WAIT / DECISION_ATTEMPT / DECISION_EXHAUSTED
     */
    static int decide(long startMs, int attempts, long lastAttemptMs, long nowMs,
                      int rawIntervalMin, int rawMaxHours) {
        if (attempts >= maxAttempts(rawIntervalMin, rawMaxHours)) {
            return DECISION_EXHAUSTED;
        }
        if (startMs <= 0L || nowMs < startMs) {
            // 状态损坏 / 时钟回拨：不动手，等下一轮巡检修复
            return DECISION_WAIT;
        }
        if (nowMs - startMs >= maxDurationMs(rawMaxHours)) {
            return DECISION_EXHAUSTED;
        }
        long base = lastAttemptMs > 0L ? lastAttemptMs : startMs;
        if (nowMs - base >= intervalMs(rawIntervalMin)) {
            return DECISION_ATTEMPT;
        }
        return DECISION_WAIT;
    }

    /** 供日志/文档展示的「最多 N 次」文本。 */
    static String describe(int rawIntervalMin, int rawMaxHours) {
        return "每 " + intervalMin(rawIntervalMin) + " 分钟一次，最多 "
                + maxHours(rawMaxHours) + " 小时/" + maxAttempts(rawIntervalMin, rawMaxHours) + " 次";
    }
}
