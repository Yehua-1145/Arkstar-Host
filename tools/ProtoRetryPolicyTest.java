package com.botagent;

/**
 * ProtoRetryPolicy 的桌面单测（不依赖 Android，不需要设备/App）。
 *
 * 由 tools/test_proto_retry.py 编译并执行；覆盖：
 *  · proto_retry 配置的默认值/非法值回退/上下限夹取；
 *  · 30 分钟 × 6 小时 = 12 次的尝试次数预算；
 *  · 首次尝试必须等满 interval（不会在停止后立刻又重启）；
 *  · 到点才尝试、失败后重新计时；
 *  · 次数用尽 / 时长用尽 → 彻底停止（EXHAUSTED）；
 *  · 时钟回拨 / 状态损坏时不误触发。
 */
public final class ProtoRetryPolicyTest {

    private static int passed = 0;
    private static int failed = 0;

    private ProtoRetryPolicyTest() {
    }

    public static void main(String[] args) {
        // ---- 配置归一化 ----
        eqInt("interval 未配置(0)默认30", 30, ProtoRetryPolicy.intervalMin(0));
        eqInt("interval 负数默认30", 30, ProtoRetryPolicy.intervalMin(-5));
        eqInt("interval 太小夹到10", 10, ProtoRetryPolicy.intervalMin(5));
        eqInt("interval 正常30", 30, ProtoRetryPolicy.intervalMin(30));
        eqInt("interval 太大夹到1440", 1440, ProtoRetryPolicy.intervalMin(9999));
        eqInt("max_hours 未配置默认6", 6, ProtoRetryPolicy.maxHours(0));
        eqInt("max_hours 负数默认6", 6, ProtoRetryPolicy.maxHours(-1));
        eqInt("max_hours 正常1", 1, ProtoRetryPolicy.maxHours(1));
        eqInt("max_hours 太大夹到72", 72, ProtoRetryPolicy.maxHours(999));
        eqInt("默认预算 12 次", 12, ProtoRetryPolicy.maxAttempts(30, 6));
        eqInt("10分钟×1小时=6次", 6, ProtoRetryPolicy.maxAttempts(10, 1));
        eqInt("24小时×1天=1次(下限)", 1, ProtoRetryPolicy.maxAttempts(1440, 6));
        eqInt("非法 interval 回退默认30", 12,
                ProtoRetryPolicy.maxAttempts(0, 0));

        long now = 1700000000000L;
        long min = ProtoRetryPolicy.MINUTE_MS;
        long hour = ProtoRetryPolicy.HOUR_MS;

        // ---- 首次尝试：必须等满一个 interval ----
        eqInt("停止瞬间不尝试", ProtoRetryPolicy.DECISION_WAIT,
                ProtoRetryPolicy.decide(now, 0, 0L, now, 30, 6));
        eqInt("未满30分钟不尝试", ProtoRetryPolicy.DECISION_WAIT,
                ProtoRetryPolicy.decide(now, 0, 0L, now + 30 * min - 1000L, 30, 6));
        eqInt("满30分钟尝试第1次", ProtoRetryPolicy.DECISION_ATTEMPT,
                ProtoRetryPolicy.decide(now, 0, 0L, now + 30 * min, 30, 6));

        // ---- 失败后重新计时 ----
        eqInt("上次尝试后未满间隔", ProtoRetryPolicy.DECISION_WAIT,
                ProtoRetryPolicy.decide(now, 1, now + 30 * min, now + 59 * min, 30, 6));
        eqInt("上次尝试后满间隔", ProtoRetryPolicy.DECISION_ATTEMPT,
                ProtoRetryPolicy.decide(now, 1, now + 30 * min, now + 60 * min, 30, 6));

        // ---- 12 次预算 ----
        eqInt("第12次(11次已用、未满6h)仍可尝试", ProtoRetryPolicy.DECISION_ATTEMPT,
                ProtoRetryPolicy.decide(now, 11, now + 5 * hour + 29 * min,
                        now + 5 * hour + 59 * min, 30, 6));
        eqInt("用满12次彻底停止", ProtoRetryPolicy.DECISION_EXHAUSTED,
                ProtoRetryPolicy.decide(now, 12, now + 12 * 30 * min, now + 12 * 30 * min, 30, 6));

        // ---- 6 小时时长预算（次数没用完也停）----
        eqInt("5h29m 尝试第12次", ProtoRetryPolicy.DECISION_ATTEMPT,
                ProtoRetryPolicy.decide(now, 11, now + 5 * hour + 29 * min,
                        now + 5 * hour + 59 * min, 30, 6));
        eqInt("满6小时彻底停止", ProtoRetryPolicy.DECISION_EXHAUSTED,
                ProtoRetryPolicy.decide(now, 3, now + 90 * min, now + 6 * hour, 30, 6));
        eqInt("第12次拖到6小时整被6h边界截断", ProtoRetryPolicy.DECISION_EXHAUSTED,
                ProtoRetryPolicy.decide(now, 11, now + 5 * hour + 30 * min,
                        now + 6 * hour, 30, 6));

        // ---- 自定义配置 ----
        eqInt("10分钟/1小时：9分钟不试", ProtoRetryPolicy.DECISION_WAIT,
                ProtoRetryPolicy.decide(now, 0, 0L, now + 9 * min, 10, 1));
        eqInt("10分钟/1小时：10分钟试", ProtoRetryPolicy.DECISION_ATTEMPT,
                ProtoRetryPolicy.decide(now, 0, 0L, now + 10 * min, 10, 1));

        // ---- 异常状态不误触发 ----
        eqInt("时钟回拨不尝试", ProtoRetryPolicy.DECISION_WAIT,
                ProtoRetryPolicy.decide(now, 0, 0L, now - hour, 30, 6));
        eqInt("start 非法(0)不尝试", ProtoRetryPolicy.DECISION_WAIT,
                ProtoRetryPolicy.decide(0L, 0, 0L, now, 30, 6));

        System.out.println("ProtoRetryPolicyTest: passed=" + passed + " failed=" + failed);
        if (failed > 0) {
            System.exit(1);
        }
    }

    private static void eqInt(String name, int expect, int actual) {
        if (expect == actual) {
            passed++;
        } else {
            failed++;
            System.out.println("[FAIL] " + name + " expect=" + expect + " actual=" + actual);
        }
    }
}
