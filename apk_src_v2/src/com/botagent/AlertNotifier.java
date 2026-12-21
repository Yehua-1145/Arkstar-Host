package com.botagent;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.Build;

import java.io.File;

/**
 * P0：QQ 掉线 / 需要扫码的高优先级提醒（独立 Channel：arkstar_alerts，IMPORTANCE_HIGH）。
 *
 * 去重：同一次掉线只发一条 —— files/aibot/qq_alert.flag 存在就直接返回；
 * 协议端恢复 online 后由 ProtocolHeal 调 {@link #clearQqOffline(Context)} 删除标记并撤掉通知。
 */
final class AlertNotifier {

    private static final String TAG = "botagent";
    static final String CHANNEL_ID = "arkstar_alerts";
    static final String CHANNEL_NAME = "QQ 掉线提醒";

    /** 掉线提醒通知 id（固定，重复 notify 只更新同一条）。 */
    static final int ID_OFFLINE = 2001;
    /** 调试测试通知 id。 */
    static final int ID_TEST = 2002;
    /** 协议端被重试限制停掉后的提醒 id（另立一条，便于和普通掉线区分）。 */
    static final int ID_RETRY_STOP = 2003;
    /** 低速重试预算用完（6 小时/12 次仍失败）后的「请扫码」提醒 id。 */
    static final int ID_RETRY_EXHAUSTED = 2004;

    private AlertNotifier() {
    }

    private static File flagFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/qq_alert.flag");
    }

    /** 「多次重试仍失败」通知的去重标记（与首次掉线/停止重试各自独立）。 */
    private static File exhaustedFlagFile(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot/retry_exhausted.flag");
    }

    private static void ensureChannel(Context ctx) {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        try {
            NotificationManager nm = (NotificationManager)
                    ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) {
                return;
            }
            NotificationChannel ch = new NotificationChannel(CHANNEL_ID, CHANNEL_NAME,
                    NotificationManager.IMPORTANCE_HIGH);
            ch.setDescription("QQ 掉线、需要扫码登录时提醒");
            ch.enableVibration(true);
            ch.setShowBadge(true);
            ch.setLockscreenVisibility(Notification.VISIBILITY_PRIVATE);
            nm.createNotificationChannel(ch);
        } catch (Throwable t) {
            android.util.Log.i(TAG, "ALERT 建通知通道失败 " + t);
        }
    }

    /** QQ 掉线/需扫码：同一次掉线只提醒一次（qq_alert.flag 去重）。 */
    static void notifyQqOffline(Context ctx) {
        try {
            File f = flagFile(ctx);
            if (f.exists()) {
                return;
            }
            post(ctx, ID_OFFLINE, "Arkstar：QQ 掉线，需要扫码",
                    "点击打开 App 扫码恢复", true);
            File d = f.getParentFile();
            if (d != null) {
                d.mkdirs();
            }
            java.io.FileWriter w = new java.io.FileWriter(f, false);
            w.write((System.currentTimeMillis() / 1000L) + "|offline\n");
            w.close();
            android.util.Log.i(TAG, "ALERT 已发 QQ 掉线通知（本次掉线只提醒一次）");
        } catch (Throwable t) {
            android.util.Log.i(TAG, "ALERT 发掉线通知失败 " + t);
        }
    }

    /** 重试限制触发、协议端被停掉：同样只提醒一次（复用 qq_alert 去重标记）。 */
    static void notifyRetryStopped(Context ctx, String detail) {
        try {
            File f = flagFile(ctx);
            if (f.exists()) {
                return;
            }
            post(ctx, ID_RETRY_STOP, "Arkstar：QQ 掉线，已停止自动重试",
                    "点击打开 App 扫码恢复（协议端已停止，避免反复失败）", true);
            File d = f.getParentFile();
            if (d != null) {
                d.mkdirs();
            }
            java.io.FileWriter w = new java.io.FileWriter(f, false);
            w.write((System.currentTimeMillis() / 1000L) + "|retry_stop|"
                    + (detail == null ? "" : detail) + "\n");
            w.close();
            android.util.Log.i(TAG, "ALERT 已发「停止自动重试」通知 " + detail);
        } catch (Throwable t) {
            android.util.Log.i(TAG, "ALERT 发停止重试通知失败 " + t);
        }
    }

    /** 调试入口：am start ... --es notify_test 1 触发一条高优先级测试通知。 */
    static void test(Context ctx) {
        post(ctx, ID_TEST, "Arkstar：通知测试",
                "收到这条说明掉线提醒通道（" + CHANNEL_ID + "）正常", false);
        android.util.Log.i(TAG, "ALERT 已发测试通知 id=" + ID_TEST);
    }

    /**
     * 2.2.277-exp.1：低速快速登录重试的 6 小时/12 次预算用完，仍没恢复 online ——
     * 补一条「多次重试失败，请扫码」通知（单独去重标记，同一次掉线只补一次）。
     */
    static void notifyRetryExhausted(Context ctx, String detail) {
        try {
            File f = exhaustedFlagFile(ctx);
            if (f.exists()) {
                return;
            }
            post(ctx, ID_RETRY_EXHAUSTED, "Arkstar：QQ 多次重试仍掉线",
                    "已多次自动重试仍失败，请打开 App 扫码恢复（已停止自动重试）", true);
            File d = f.getParentFile();
            if (d != null) {
                d.mkdirs();
            }
            java.io.FileWriter w = new java.io.FileWriter(f, false);
            w.write((System.currentTimeMillis() / 1000L) + "|retry_exhausted|"
                    + (detail == null ? "" : detail) + "\n");
            w.close();
            android.util.Log.i(TAG, "ALERT 已发「多次重试失败」通知 " + detail);
        } catch (Throwable t) {
            android.util.Log.i(TAG, "ALERT 发多次重试失败通知失败 " + t);
        }
    }

    /** 恢复 online / 用户点了扫码重启：撤掉通知并清掉去重标记。 */
    static void clearQqOffline(Context ctx) {
        try {
            File f = flagFile(ctx);
            if (f.exists()) {
                //noinspection ResultOfMethodCallIgnored
                f.delete();
            }
            File ex = exhaustedFlagFile(ctx);
            if (ex.exists()) {
                //noinspection ResultOfMethodCallIgnored
                ex.delete();
            }
            NotificationManager nm = (NotificationManager)
                    ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) {
                nm.cancel(ID_OFFLINE);
                nm.cancel(ID_RETRY_STOP);
                nm.cancel(ID_RETRY_EXHAUSTED);
            }
            android.util.Log.i(TAG, "ALERT 已清除掉线提醒状态");
        } catch (Throwable t) {
            android.util.Log.i(TAG, "ALERT 清除提醒状态失败 " + t);
        }
    }

    private static void post(Context ctx, int id, String title, String text,
                             boolean highPriority) {
        try {
            ensureChannel(ctx);
            NotificationManager nm = (NotificationManager)
                    ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) {
                return;
            }
            Intent i = new Intent(ctx, MainActivity.class);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK
                    | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            PendingIntent pi = PendingIntent.getActivity(ctx, id, i,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

            Notification.Builder b;
            if (Build.VERSION.SDK_INT >= 26) {
                b = new Notification.Builder(ctx, CHANNEL_ID);
            } else {
                b = new Notification.Builder(ctx);
            }
            b.setContentTitle(title)
                    .setContentText(text)
                    .setSmallIcon(android.R.drawable.stat_notify_error)
                    .setContentIntent(pi)
                    .setAutoCancel(true);
            if (highPriority) {
                b.setPriority(Notification.PRIORITY_HIGH);
                b.setDefaults(Notification.DEFAULT_VIBRATE);
                try {
                    b.setCategory(Notification.CATEGORY_ALARM);
                } catch (Throwable ignored) {
                }
            }
            b.setWhen(System.currentTimeMillis());
            nm.notify(id, b.build());
        } catch (Throwable t) {
            android.util.Log.i(TAG, "ALERT 发通知失败 id=" + id + " " + t);
        }
    }
}
