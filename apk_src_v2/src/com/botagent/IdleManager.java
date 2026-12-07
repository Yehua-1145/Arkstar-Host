package com.botagent;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;

/** 低配设备空闲休眠：仅 capability 框架；唤醒请求由 Python 写文件、Java 轮询启动。 */
final class IdleManager {

    private IdleManager() {
    }

    private static final Object LOCK = new Object();
    private static volatile boolean started = false;
    private static final java.util.concurrent.atomic.AtomicBoolean WAKING =
            new java.util.concurrent.atomic.AtomicBoolean(false);

    static File aibot(Context ctx) {
        return new File(ctx.getFilesDir(), "aibot");
    }

    static File settingsFile(Context ctx) {
        return new File(aibot(ctx), "settings.json");
    }

    static File lastUsedFile(Context ctx, String id) {
        return new File(new File(aibot(ctx), "fw_last_used"), id);
    }

    static File wakeDir(Context ctx) {
        return new File(aibot(ctx), "fw_wake");
    }

    /** 休眠标记：stop 线程可能异步写回 stopped，用独立标记保证 UI 状态稳定。 */
    static File sleepFile(Context ctx, String id) {
        return new File(new File(aibot(ctx), "fw_sleep"), id);
    }

    static void markAsleep(Context ctx, String id) {
        try {
            File f = sleepFile(ctx, id);
            File d = f.getParentFile();
            if (d != null) {
                d.mkdirs();
            }
            Frameworks.writeText(f, "1");
        } catch (Throwable ignored) {
        }
    }

    static void markAwake(Context ctx, String id) {
        try {
            sleepFile(ctx, id).delete();
        } catch (Throwable ignored) {
        }
    }

    static boolean isAsleep(Context ctx, String id) {
        try {
            return sleepFile(ctx, id).isFile();
        } catch (Throwable t) {
            return false;
        }
    }

    /** 地板级设备：ram<=4200 或 tier B/C。 */
    static boolean lowDevice(Context ctx) {
        try {
            JSONObject p = DeviceProfile.json(ctx);
            int ram = p.optInt("ramTotalMB", 0);
            String tier = p.optString("tier", "");
            return ram <= 4200 || "B".equals(tier) || "C".equals(tier);
        } catch (Throwable t) {
            return false;
        }
    }

    /** 设置页开关；未配置时默认 = 门控结果。 */
    static boolean enabled(Context ctx) {
        try {
            File f = settingsFile(ctx);
            if (f.isFile()) {
                JSONObject o = Frameworks.readJson(f);
                if (o != null && o.has("idle_sleep_enabled")) {
                    return o.optBoolean("idle_sleep_enabled", lowDevice(ctx));
                }
            }
        } catch (Throwable ignored) {
        }
        return lowDevice(ctx);
    }

    static int idleMinutes(Context ctx) {
        try {
            File f = settingsFile(ctx);
            if (f.isFile()) {
                JSONObject o = Frameworks.readJson(f);
                if (o != null && o.has("idle_sleep_minutes")) {
                    return Math.max(1, Math.min(120, o.optInt("idle_sleep_minutes", 10)));
                }
            }
        } catch (Throwable ignored) {
        }
        return 10;
    }

    static JSONObject config(Context ctx) {
        JSONObject o = new JSONObject();
        try {
            o.put("enabled", enabled(ctx));
            o.put("defaultEnabled", lowDevice(ctx));
            o.put("minutes", idleMinutes(ctx));
            JSONObject p = DeviceProfile.json(ctx);
            o.put("tier", p.optString("tier", ""));
            o.put("ramTotalMB", p.optInt("ramTotalMB", 0));
        } catch (Throwable ignored) {
        }
        return o;
    }

    static JSONObject setEnabled(Context ctx, boolean on) {
        JSONObject r = new JSONObject();
        try {
            File f = settingsFile(ctx);
            f.getParentFile().mkdirs();
            JSONObject o = f.isFile() ? Frameworks.readJson(f) : new JSONObject();
            if (o == null) {
                o = new JSONObject();
            }
            o.put("idle_sleep_enabled", on);
            if (!o.has("idle_sleep_minutes")) {
                o.put("idle_sleep_minutes", 10);
            }
            Frameworks.writeText(f, o.toString(2));
            r.put("ok", true);
            r.put("enabled", on);
        } catch (Throwable t) {
            try {
                r.put("ok", false);
                r.put("error", String.valueOf(t));
            } catch (Throwable ignored) {
            }
        }
        return r;
    }

    static void touch(Context ctx, String id) {
        try {
            File d = new File(aibot(ctx), "fw_last_used");
            d.mkdirs();
            Frameworks.writeText(new File(d, id), String.valueOf(System.currentTimeMillis()));
        } catch (Throwable ignored) {
        }
    }

    static long lastUsed(Context ctx, String id) {
        try {
            File f = lastUsedFile(ctx, id);
            if (f.isFile()) {
                String s = Frameworks.readText(f).trim();
                if (s.matches("\\d{10,16}")) {
                    return Long.parseLong(s);
                }
            }
        } catch (Throwable ignored) {
        }
        try {
            JSONObject st = Frameworks.readState(ctx, id);
            long t = st.optLong("startedAt", 0);
            if (t > 0) {
                return t;
            }
        } catch (Throwable ignored) {
        }
        return System.currentTimeMillis();
    }

    /** 真正休眠：只处理 capability 且 running 的框架。 */
    static JSONObject sleepNow(Context ctx, String id) {
        JSONObject r = new JSONObject();
        try {
            r.put("ok", false);
            if (!Frameworks.safeId(id)) {
                r.put("error", "无效框架 id");
                return r;
            }
            if (!Frameworks.MODE_CAPABILITY.equals(Frameworks.frameworkMode(ctx, id))) {
                r.put("error", "接管框架不能休眠");
                return r;
            }
            JSONObject st = Frameworks.readState(ctx, id);
            if (!"running".equals(Frameworks.normalizeStatus(st))) {
                r.put("error", "框架未在运行");
                r.put("status", Frameworks.normalizeStatus(st));
                return r;
            }
            String out = Frameworks.stop(ctx, id, new Container(ctx));
            JSONObject s = Frameworks.readState(ctx, id);
            s.put("status", "sleeping");
            s.put("phase", "sleeping");
            s.put("phaseText", "已休眠（调用自动唤醒）");
            s.put("progress", 0);
            s.put("lastError", "");
            Frameworks.writeState(ctx, id, s);
            Frameworks.setPhase(ctx, id, "sleeping", "sleeping", 0, "");
            markAsleep(ctx, id);
            r.put("ok", true);
            r.put("id", id);
            r.put("stop", out);
            android.util.Log.i("botagent", "IDLE sleep " + id + " " + out);
        } catch (Throwable t) {
            try {
                r.put("ok", false);
                r.put("error", String.valueOf(t));
            } catch (Throwable ignored) {
            }
        }
        return r;
    }

    static JSONObject checkNow(Context ctx, String id) {
        JSONObject r = new JSONObject();
        try {
            JSONObject st = Frameworks.readState(ctx, id);
            if (!"running".equals(Frameworks.normalizeStatus(st))) {
                r.put("ok", false);
                r.put("error", "未在运行");
                return r;
            }
            if (!Frameworks.MODE_CAPABILITY.equals(Frameworks.frameworkMode(ctx, id))) {
                r.put("ok", false);
                r.put("error", "接管框架不休眠");
                return r;
            }
            long idle = System.currentTimeMillis() - lastUsed(ctx, id);
            boolean due = idle >= idleMinutes(ctx) * 60000L;
            r.put("ok", true);
            r.put("due", due);
            r.put("idleMs", idle);
            if (due) {
                r.put("result", sleepNow(ctx, id));
            }
            return r;
        } catch (Throwable t) {
            try {
                r.put("ok", false);
                r.put("error", String.valueOf(t));
            } catch (Throwable ignored) {
            }
            return r;
        }
    }

    static int sweep(Context ctx) {
        int slept = 0;
        if (!enabled(ctx)) {
            return 0;
        }
        try {
            JSONArray list = Frameworks.list(ctx);
            for (int i = 0; i < list.length(); i++) {
                JSONObject f = list.optJSONObject(i);
                if (f == null) {
                    continue;
                }
                String id = f.optString("id", "");
                if (!Frameworks.MODE_CAPABILITY.equals(Frameworks.frameworkMode(ctx, id))) {
                    continue;
                }
                if (!"running".equals(f.optString("status", ""))) {
                    continue;
                }
                long idle = System.currentTimeMillis() - lastUsed(ctx, id);
                if (idle >= idleMinutes(ctx) * 60000L) {
                    JSONObject r = sleepNow(ctx, id);
                    if (r.optBoolean("ok", false)) {
                        slept++;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return slept;
    }

    /** 后台线程：60s 扫空闲 + 2s 轮询唤醒请求。 */
    static void start(Context ctx) {
        synchronized (LOCK) {
            if (started) {
                return;
            }
            started = true;
        }
        Thread t = new Thread(new Looper(ctx.getApplicationContext()), "fw-idle");
        t.setDaemon(true);
        t.start();
    }

    static final class Looper implements Runnable {

        private final Context ctx;

        Looper(Context c) {
            this.ctx = c;
        }

        @Override
        public void run() {
            long lastSweep = 0L;
            while (true) {
                try {
                    long now = System.currentTimeMillis();
                    if (now - lastSweep >= 60000L) {
                        lastSweep = now;
                        sweep(ctx);
                    }
                    pollWake(ctx);
                    Thread.sleep(2000L);
                } catch (InterruptedException ie) {
                    return;
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static void pollWake(Context ctx) {
        try {
            if (WAKING.get()) {
                return;
            }
            File d = wakeDir(ctx);
            File[] fs = d.listFiles();
            if (fs == null) {
                return;
            }
            for (File f : fs) {
                String id = f.getName();
                if (!Frameworks.safeId(id)) {
                    f.delete();
                    continue;
                }
                if (!WAKING.compareAndSet(false, true)) {
                    return;
                }
                f.delete();
                touch(ctx, id);
                Thread t = new Thread(new WakeTask(ctx, id), "fw-wake-" + id);
                t.setDaemon(true);
                t.start();
                return;  // 一次只处理一个，其余留到下一轮
            }
        } catch (Throwable ignored) {
        }
    }

    static final class WakeTask implements Runnable {

        private final Context ctx;
        private final String id;

        WakeTask(Context c, String id) {
            this.ctx = c;
            this.id = id;
        }

        @Override
        public void run() {
            try {
                android.util.Log.i("botagent", "IDLE wake " + id);
                Frameworks.start(ctx, id, new Container(ctx));
                touch(ctx, id);
            } catch (Throwable t) {
                android.util.Log.i("botagent", "IDLE wake 失败 " + id + " " + t);
            } finally {
                WAKING.set(false);
            }
        }
    }
}
