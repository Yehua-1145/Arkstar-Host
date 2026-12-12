package com.botagent;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;

/**
 * 前台服务：持有内置运行时的两个子进程，App 切后台也不会被杀。
 *
 * 启动顺序：解压（如需要）→ python 自检 → webui → qq_bot
 * 任何一步挂掉都会隔 5 秒重试，最多连续 5 次。
 */

/** 电池采样：每 5 分钟把电量/充电状态写到 files/aibot/battery.txt（/sys 在 MIUI 上读不到）。 */
class BatterySampler implements Runnable {

    private final android.content.Context ctx;

    BatterySampler(android.content.Context c) {
        this.ctx = c;
    }

    @Override
    public void run() {
        for (;;) {
            try {
                writeOnce();
            } catch (Throwable t) {
                Log.i("botagent", "BAT 采样失败 " + t);
            }
            try {
                Thread.sleep(300000L);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    private void writeOnce() {
        try {
            android.os.BatteryManager bm = (android.os.BatteryManager)
                    ctx.getSystemService(android.content.Context.BATTERY_SERVICE);
            int cap = bm.getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY);
            android.content.IntentFilter f =
                    new android.content.IntentFilter(android.content.Intent.ACTION_BATTERY_CHANGED);
            android.content.Intent it = ctx.registerReceiver(null, f);
            int status = it == null ? -1 : it.getIntExtra(android.os.BatteryManager.EXTRA_STATUS, -1);
            boolean charging = (status == android.os.BatteryManager.BATTERY_STATUS_CHARGING
                    || status == android.os.BatteryManager.BATTERY_STATUS_FULL);
            int temp = it == null ? -1 : it.getIntExtra(android.os.BatteryManager.EXTRA_TEMPERATURE, -1);
            String line = (System.currentTimeMillis() / 1000L) + "|" + cap + "|"
                    + (charging ? "1" : "0") + "|" + temp;
            java.io.File f2 = new java.io.File(ctx.getFilesDir(), "aibot/battery.txt");
            java.io.FileWriter w = new java.io.FileWriter(f2, false);
            w.write(line);
            w.close();
            Log.i("botagent", "BAT " + line);
        } catch (Throwable t) {
            Log.i("botagent", "BAT 写失败 " + t);
        }
    }
}


/** 协议端看门狗：只做「运行态」判定，自愈统一交给 ProtocolHeal（唯一路径）。
 *
 *  2.2.276 修复：
 *   · 判据从「3001 是否监听」改成 ProtocolHeal.runtimeReady(ctx)——6099+进程在，
 *     或扫码/生成二维码/登出等待态都算协议端在运行，3001 通不通不再算掉线；
 *   · 删除与 ProtocolHeal 重复的 restartProto()（它用 Container.run(...,900) 起协议端，
 *     900s 后被 RunWatchdog killTree，是每 15 分钟掉线的根因之一）；
 *   · 真正需要自愈时只调用 ProtocolHeal.requestStart(ctx)，保证「自愈只有一条路径」。 */
class ProtoWatchdog implements Runnable {

    private final android.content.Context ctx;
    /** 连续「运行态不在」次数；到 4 次才触发统一自愈 */
    private int miss = 0;
    /** 上次触发统一自愈的时间；5 分钟节流（ProtocolHeal 内部另有 60s 节流） */
    private long lastNudge = 0L;

    ProtoWatchdog(android.content.Context c) {
        this.ctx = c;
    }

    @Override
    public void run() {
        Log.i("botagent", "WD 启动（每 60s 检查运行态，自愈统一走 ProtocolHeal）");
        long t0 = System.currentTimeMillis();
        for (;;) {
            try {
                Thread.sleep(60000L);
            } catch (InterruptedException ie) {
                return;
            }
            try {
                // P0：掉线/需扫码巡检 + 登录失败重试限制（在线时清状态，掉线时发通知）
                ProtocolHeal.tick(ctx);
                // 冷启动前 4 分钟是"自动拉起协议端"的窗口，只观察不计数
                if (System.currentTimeMillis() - t0 < 240000L) {
                    continue;
                }
                // 扫码等待 / 生成二维码 / 登出等待都算运行中，不能据此重启
                if (ProtocolHeal.runtimeReady(ctx)) {
                    if (miss > 0) {
                        Log.i("botagent", "WD 协议端运行态恢复（此前连续 " + miss + " 次不在）");
                    }
                    miss = 0;
                    lastNudge = 0L;
                    ProtocolHeal.clearNeedQrIfOnline(ctx);
                    continue;
                }
                miss++;
                Log.i("botagent", "WD 协议端运行态不在，连续 " + miss + " 次");
                if (miss < 4) {
                    continue;
                }
                long now = System.currentTimeMillis();
                if (lastNudge > 0 && now - lastNudge < 300000L) {
                    continue;
                }
                lastNudge = now;
                boolean fired = ProtocolHeal.requestStart(ctx);
                Log.i("botagent", "WD 触发统一自愈（requestStart=" + fired + "）");
            } catch (Throwable t) {
                Log.i("botagent", "WD 循环异常 " + t);
            }
        }
    }
}

public class BotService extends Service {

    public static final String CHANNEL_ID = "botagent_run";
    public static final int NOTI_ID = 1001;

    public static volatile boolean running = false;
    public static volatile String state = "未启动";
    /** 唤醒锁是否真拿到了，给页面自检用（keepAliveStatus）。 */
    public static volatile boolean wakeHeld = false;

    private Thread worker;
    private android.os.PowerManager.WakeLock wakeLock;

    @Override
    public void onCreate() {
        super.onCreate();
        try {
            new Thread(new ProtoWatchdog(getApplicationContext()), "proto-wd").start();
        } catch (Throwable t) {
            Log.i("botagent", "WD 线程启动失败 " + t);
        }
        try {
            new Thread(new BatterySampler(getApplicationContext()), "bat-sampler").start();
        } catch (Throwable t) {
            Log.i("botagent", "BAT 线程启动失败 " + t);
        }
        // 前台服务活多久就持多久：不设超时，靠 onDestroy 释放
        wakeLock = acquireWakeLock();
    }

    /** 拿 PARTIAL_WAKE_LOCK（CPU 不休眠），失败只记日志不影响服务本身。 */
    private android.os.PowerManager.WakeLock acquireWakeLock() {
        try {
            android.os.PowerManager pm = (android.os.PowerManager) getSystemService(POWER_SERVICE);
            if (pm == null) {
                wakeHeld = false;
                Log.i("botagent", "唤醒锁获取失败：PowerManager 为空");
                return null;
            }
            android.os.PowerManager.WakeLock wl =
                    pm.newWakeLock(android.os.PowerManager.PARTIAL_WAKE_LOCK, "arkstar:bot");
            wl.setReferenceCounted(false);
            wl.acquire();
            wakeHeld = wl.isHeld();
            Log.i("botagent", "唤醒锁已获取 tag=arkstar:bot held=" + wakeHeld);
            return wl;
        } catch (Throwable t) {
            wakeHeld = false;
            Log.i("botagent", "唤醒锁获取失败：" + t);
            return null;
        }
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startForegroundSafely();
        if (worker == null || !worker.isAlive()) {
            worker = new Thread(new Supervisor(this));
            worker.setDaemon(true);
            worker.start();
        }
        return START_STICKY;
    }

    private void startForegroundSafely() {
        try {
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
                NotificationChannel ch = new NotificationChannel(
                        CHANNEL_ID, "机器人运行状态", NotificationManager.IMPORTANCE_LOW);
                ch.setShowBadge(false);
                nm.createNotificationChannel(ch);
            }
            Intent i = new Intent(this, MainActivity.class);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            PendingIntent pi = PendingIntent.getActivity(this, 0, i,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

            Notification.Builder b;
            if (Build.VERSION.SDK_INT >= 26) {
                b = new Notification.Builder(this, CHANNEL_ID);
            } else {
                b = new Notification.Builder(this);
            }
            b.setContentTitle("Botagent 正在运行")
                    .setContentText("点开可看控制台")
                    .setSmallIcon(android.R.drawable.stat_sys_download_done)
                    .setContentIntent(pi)
                    .setOngoing(true);
            startForeground(NOTI_ID, b.build());
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void onDestroy() {
        running = false;
        state = "已停止";
        try {
            if (wakeLock != null && wakeLock.isHeld()) {
                wakeLock.release();
                Log.i("botagent", "唤醒锁已释放");
            }
        } catch (Throwable t) {
            Log.i("botagent", "唤醒锁释放失败：" + t);
        }
        wakeLock = null;
        wakeHeld = false;
        try {
            if (RuntimeManager.webuiProc != null) {
                RuntimeManager.webuiProc.destroy();
            }
            if (RuntimeManager.botProc != null) {
                RuntimeManager.botProc.destroy();
            }
        } catch (Exception ignored) {
        }
        super.onDestroy();
    }

    /** 状态文案同步到通知。 */
    void updateState(String s) {
        state = s;
        try {
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            Notification.Builder b;
            if (Build.VERSION.SDK_INT >= 26) {
                b = new Notification.Builder(this, CHANNEL_ID);
            } else {
                b = new Notification.Builder(this);
            }
            Intent i = new Intent(this, MainActivity.class);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            PendingIntent pi = PendingIntent.getActivity(this, 0, i,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            b.setContentTitle("Botagent " + s)
                    .setContentText("点开可看控制台")
                    .setSmallIcon(android.R.drawable.stat_sys_download_done)
                    .setContentIntent(pi)
                    .setOngoing(true);
            nm.notify(NOTI_ID, b.build());
        } catch (Throwable ignored) {
        }
    }
}

/** 守护线程：看住两个子进程，挂了就重启。 */
class Supervisor implements Runnable {

    private final BotService svc;

    Supervisor(BotService s) {
        this.svc = s;
    }

    @Override
    public void run() {
        BotService.running = true;
        try {
            svc.updateState("启动中…");
            ProcessJanitor.cleanupStale(svc);
            ProcessJanitor.staleQqBotPid(svc);
            IdleManager.start(svc);
            // 2.2.277-exp.2：接管模式真正变化时自动停/起运行中的框架（builtin 时按仅能力跑）
            ModeSwitchManager.start(svc);
            // 协议端优先挂到外部运行器（root / Shizuku），这样 App 被冻结/回收也不影响 QQ
            try {
                String ext = RunnerKit.ensureExternal(svc);
                if (ext != null) {
                    Log.i("botagent", "BotService 外部运行器：" + ext);
                }
            } catch (Throwable t) {
                Log.i("botagent", "BotService 外部运行器失败：" + t);
            }
            RuntimeManager mgr = new RuntimeManager(svc, false, true);
            boolean ok = mgr.prepare();
            if (!ok) {
                svc.updateState("启动失败");
                return;
            }
            svc.updateState("运行中");

            int fails = 0;
            int tick = 0;
            while (fails < 5) {
                try {
                    Thread.sleep(8000);
                } catch (InterruptedException e) {
                    return;
                }
                tick++;
                // v1 模式：App 里放一个 STOP_BOT 标记，BotService 自己退场，
                // 把 3001 让给 Termux 的 v1.1（无障碍/通知服务不受影响）
                if (new java.io.File(svc.getFilesDir(), "STOP_BOT").exists()) {
                    Log.i(HotUpdate.TAG, "检测到 STOP_BOT，停掉内置机器人让位给 v1.1");
                    RuntimeManager.stopChildren();
                    svc.updateState("已停（v1.1 接管）");
                    svc.stopSelf();
                    return;
                }
                // 每 ~16 秒看一次有没有推送过来的更新包
                if (tick % 2 == 0) {
                    try {
                        String r = HotUpdate.pollIncoming(svc);
                        if (r != null) {
                            Log.i(HotUpdate.TAG, "热更新: " + r);
                            if (r.startsWith("ok:")) {
                                svc.updateState("已应用热更新，重启中");
                                // 杀掉子进程，下一轮循环会按新代码拉起
                                RuntimeManager.stopChildren();
                                fails = 0;
                                continue;
                            }
                        }
                    } catch (Throwable t) {
                        Log.e(HotUpdate.TAG, "热更新检查失败: " + t);
                    }
                }
                // 每 ~5 分钟检查一次远端清单（没配置就跳过）
                if (tick % 40 == 0) {
                    try {
                        String url = svc.getSharedPreferences("botagent", 0)
                                .getString("update_url", "");
                        String r = HotUpdate.checkRemote(svc, url);
                        if (r != null && r.startsWith("ok:")) {
                            Log.i(HotUpdate.TAG, "远端热更新: " + r);
                            svc.updateState("已应用远端更新，重启中");
                            RuntimeManager.stopChildren();
                            fails = 0;
                            continue;
                        }
                    } catch (Throwable t) {
                        Log.e(HotUpdate.TAG, "远端检查失败: " + t);
                    }
                }
                boolean webOk = RuntimeManager.webuiProc != null
                        && RuntimeManager.isAlive(RuntimeManager.webuiProc);
                boolean builtinOn = RuntimeManager.builtinEnabled(svc);
                if (webOk && !ProcessJanitor.portAlive(RuntimeManager.port)) {
                    Log.i("botagent", "WEBUI 进程在但 8080 不可连，重启");
                    mgr.restartWebuiIfDead();
                }
                if (builtinOn && !ProtocolHeal.runtimeReady(svc)) {
                    if (ProtocolHeal.requestStart(svc)) {
                        Log.i("botagent", "协议端运行态不在（6099/进程），已触发自愈");
                    }
                }
                if (!builtinOn && RuntimeManager.botProc != null) {
                    Log.i("botagent", "模式=" + RuntimeManager.botMode(svc) + "：停掉内置机器人");
                    RuntimeManager.stopBot();
                }
                boolean botOk = !builtinOn || (RuntimeManager.botProc != null
                        && RuntimeManager.isAlive(RuntimeManager.botProc));
                if (!webOk || !botOk) {
                    fails++;
                    svc.updateState("重启中（" + fails + "/5）");
                    mgr.restartDead(webOk, botOk);
                } else {
                    fails = 0;
                }
            }
            svc.updateState("反复退出，已停");
        } catch (Throwable t) {
            svc.updateState("异常：" + t);
        }
    }
}
