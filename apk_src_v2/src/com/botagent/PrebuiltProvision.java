package com.botagent;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.HashSet;

/**
 * 全内置版首次启动预装：assets/prebuilt_<id>.tar.gz -> files/frameworks/<id>/root，
 * 然后后台跑 manifest.install.steps 准备依赖。单机版无 prebuilt_* 资产时完全空操作。
 */
public final class PrebuiltProvision {

    private PrebuiltProvision() {
    }

    private static final String[] IDS = {"astrbot", "nonebot2", "koishi", "yunzai"};
    private static final Object LOCK = new Object();
    private static volatile boolean running = false;
    private static volatile boolean busy = false;
    private static volatile String curId = "";
    private static volatile String phase = "idle";
    private static volatile String logText = "";
    private static volatile String errorText = "";
    private static volatile long startedAt = 0L;
    private static volatile long elapsed = 0L;
    private static volatile boolean yieldFlag = false;
    private static volatile boolean noPrebuilt = false;
    private static final HashSet<String> rootDone = new HashSet<String>();
    private static final HashSet<String> depsReady = new HashSet<String>();

    /** 有框架要启动时让预装尽快收手（只影响后续步骤，不中断当前解压）。 */
    public static void yieldToFramework() {
        yieldFlag = true;
    }

    public static boolean busy() {
        if (!busy) {
            return false;
        }
        // 卡死超过 15 分钟视为失效，不能再无限阻塞协议端重启
        if (startedAt > 0 && System.currentTimeMillis() - startedAt > 15L * 60L * 1000L) {
            synchronized (LOCK) {
                busy = false;
                running = false;
                phase = "deferred";
                errorText = "预装超时 15 分钟，已强制释放";
                logText = errorText;
            }
            return false;
        }
        return true;
    }

    /** 控制台桥：{busy,current,phase,elapsedMs,done:[ids],depsReady:[ids],error}。 */
    public static JSONObject state() {
        JSONObject o = new JSONObject();
        try {
            synchronized (LOCK) {
                o.put("busy", busy);
                o.put("current", curId);
                o.put("phase", phase);
                o.put("elapsedMs", busy && startedAt > 0
                        ? System.currentTimeMillis() - startedAt : elapsed);
                o.put("log", logText);
                o.put("error", errorText);
                JSONArray done = new JSONArray();
                for (String id : rootDone) {
                    done.put(id);
                }
                o.put("done", done);
                JSONArray ready = new JSONArray();
                for (String id : depsReady) {
                    ready.put(id);
                }
                o.put("depsReady", ready);
            }
        } catch (Throwable ignored) {
        }
        return o;
    }

    /** 启动/恢复时调用；有资产且未完成才起后台线程，绝不阻塞 UI。 */
    public static void provisionAsync(MainActivity ui) {
        synchronized (LOCK) {
            if (running && startedAt > 0
                    && System.currentTimeMillis() - startedAt > 15L * 60L * 1000L) {
                running = false;
                busy = false;
                phase = "deferred";
                errorText = "预装超时 15 分钟，已强制释放";
                logText = errorText;
            }
            if (running || noPrebuilt) {
                return;
            }
            yieldFlag = false;
            running = true;
        }
        Thread t = new Thread(new Runner(ui, false), "prebuilt-provision");
        t.setDaemon(true);
        t.start();
    }

    /** 调试动作：强制触发一次（保留 root，重跑缺失的依赖步骤）。 */
    public static JSONObject provisionNow(MainActivity ui, boolean force) {
        synchronized (LOCK) {
            if (running) {
                return state();
            }
            if (force) {
                noPrebuilt = false;
                try {
                    File ab = new File(ui.getFilesDir(), "aibot");
                    new File(ab, "prebuilt.done").delete();
                    new File(ab, "prebuilt_deps.done").delete();
                } catch (Throwable ignored) {
                }
                synchronized (LOCK) {
                    rootDone.clear();
                    depsReady.clear();
                    errorText = "";
                }
            }
            running = true;
        }
        new Thread(new Runner(ui, force), "prebuilt-provision").start();
        return state();
    }

    /** 调试：只清 prebuilt 标记与进度，保留已解压 root，便于反复测试依赖阶段。 */
    public static JSONObject reset(MainActivity ui) {
        synchronized (LOCK) {
            if (busy) {
                return state();
            }
            try {
                File ab = new File(ui.getFilesDir(), "aibot");
                new File(ab, "prebuilt.done").delete();
                new File(ab, "prebuilt_deps.done").delete();
            } catch (Throwable ignored) {
            }
            rootDone.clear();
            depsReady.clear();
            errorText = "";
            phase = "idle";
            logText = "prebuilt 标记已清除（root 保留）";
            elapsed = 0L;
        }
        return state();
    }

    /** 框架启动前：预装依赖未完成则返回 true。 */
    public static boolean pending(Context ctx, String id) {
        try {
            if (!hasPrebuilt(ctx, id)) {
                return false;
            }
            if (!Frameworks.rootDir(ctx, id).isDirectory()) {
                return true;
            }
            return !depsMarkerHas(ctx, id);
        } catch (Throwable t) {
            return false;
        }
    }

    static File depsMarker(Context ctx) {
        return new File(new File(ctx.getFilesDir(), "aibot"), "prebuilt_deps.done");
    }

    static boolean depsMarkerHas(Context ctx, String id) {
        try {
            String s = Frameworks.readText(depsMarker(ctx));
            for (String line : s.split("\n")) {
                if (id.equals(line.trim())) {
                    return true;
                }
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    static void writeDepsMarker(Context ctx) {
        StringBuilder sb = new StringBuilder();
        synchronized (LOCK) {
            for (String id : depsReady) {
                sb.append(id).append('\n');
            }
        }
        Frameworks.writeText(depsMarker(ctx), sb.toString());
    }

    static boolean hasPrebuilt(Context ctx, String id) {
        return Frameworks.assetExists(ctx, "prebuilt_" + id + ".tar.gz")
                || Frameworks.assetExists(ctx, "frameworks/prebuilt_" + id + ".tar.gz");
    }

    static boolean hasAnyAsset(Context ctx) {
        for (String id : IDS) {
            if (hasPrebuilt(ctx, id)) {
                return true;
            }
        }
        return false;
    }

    static boolean allReady(Context ctx) {
        try {
            if (!new File(new File(ctx.getFilesDir(), "aibot"), "prebuilt.done").isFile()) {
                return false;
            }
            for (String id : IDS) {
                if (hasPrebuilt(ctx, id)
                        && (!Frameworks.rootDir(ctx, id).isDirectory()
                            || !depsMarkerHas(ctx, id))) {
                    return false;
                }
            }
            return true;
        } catch (Throwable t) {
            return false;
        }
    }

    static final class Runner implements Runnable {

        private final MainActivity ui;
        private final boolean force;
        private boolean lastDepsDeferred = false;

        Runner(MainActivity ui, boolean force) {
            this.ui = ui;
            this.force = force;
        }

        @Override
        public void run() {
            Context ctx = ui;
            try {
                begin("prepare");
                File aibot = new File(ctx.getFilesDir(), "aibot");
                aibot.mkdirs();
                File doneMark = new File(aibot, "prebuilt.done");

                // 低内存/二次启动快路径：预装与依赖都已完成时立刻结束，
                // 不再做任何解包/依赖检查（2GB 压力下避免卡在准备阶段）
                File depsMark = depsMarker(ctx);
                if (!force && doneMark.isFile() && depsMark.isFile()) {
                    phase = "done";
                    logText = "预装已就绪";
                    return;
                }

                ArrayList<String> ids = new ArrayList<String>();
                for (String id : IDS) {
                    if (hasPrebuilt(ctx, id)) {
                        ids.add(id);
                    }
                }
                if (ids.isEmpty()) {
                    noPrebuilt = true;
                    phase = "done";
                    logText = "没有 prebuilt_* 资产，跳过预装";
                    return;
                }

                // 已全部就绪（root 有效 + 依赖标记齐全）→ 静默完成，不打扰用户
                boolean allProvisioned = true;
                for (String id : ids) {
                    if (!depsMarkerHas(ctx, id)) {
                        allProvisioned = false;
                        break;
                    }
                    try {
                        if (!validateRoot(Frameworks.rootDir(ctx, id),
                                Frameworks.readJson(Frameworks.manifestFile(ctx, id)))) {
                            allProvisioned = false;
                            break;
                        }
                    } catch (Throwable t) {
                        allProvisioned = false;
                        break;
                    }
                }
                if (allProvisioned && doneMark.isFile()) {
                    phase = "done";
                    logText = "预装已就绪";
                    return;
                }

                int rootFail = 0;
                boolean deferred = false;
                Container c = new Container(ctx);
                java.util.HashMap<String, Long> unpackMs = new java.util.HashMap<String, Long>();
                java.util.HashMap<String, Boolean> rootOkMap = new java.util.HashMap<String, Boolean>();
                java.util.ArrayList<String> okIds = new java.util.ArrayList<String>();
                for (String id : ids) {
                    if (yieldFlag || Frameworks.anyStarting() || anyFrameworkRunning(ctx)) {
                        deferred = true;
                        errorText = "有框架正在启动/运行，预装已让路，下次继续";
                        note("deferred：框架优先，预装暂停");
                        break;
                    }
                    if (!ensureMemory(ctx)) {
                        deferred = true;
                        errorText = "内存不足 350MB，预装 deferred，下次继续";
                        note("deferred：内存不足，等待 60s 后仍不足");
                        break;
                    }
                    long t0 = System.currentTimeMillis();
                    boolean rootOk = false;
                    try {
                        rootOk = prepareRoot(ctx, id);
                        if (rootOk && !validateRoot(Frameworks.rootDir(ctx, id),
                                Frameworks.readJson(Frameworks.manifestFile(ctx, id)))) {
                            rootOk = false;
                            note("入口缺失 " + id + "，删除 root 以便下次重解");
                            Frameworks.deleteTree(Frameworks.rootDir(ctx, id));
                        }
                    } catch (Throwable t) {
                        note("unpack " + id + " 失败：" + t);
                    }
                    long t1 = System.currentTimeMillis();
                    unpackMs.put(id, t1 - t0);
                    rootOkMap.put(id, rootOk);
                    if (rootOk) {
                        okIds.add(id);
                    } else {
                        rootFail++;
                        errorText = (errorText.length() == 0 ? "" : errorText + "；")
                                + "unpack失败:" + id;
                    }
                    android.util.Log.i("botagent", "FW[provision] " + id
                            + " unpack=" + (t1 - t0) + "ms root=" + rootOk);
                }
                // 解压完成即写 roots 标记，控制台马上能看到已安装卡片；依赖可以稍后继续
                if (!deferred && rootFail == 0 && okIds.size() == ids.size()) {
                    try {
                        Frameworks.writeText(doneMark, "1");
                    } catch (Throwable ignored) {
                    }
                } else if (rootFail >= ids.size()) {
                    errorText = "预装失败：所有预装包都解包失败";
                }

                boolean depsReadyAll = false;
                boolean containerOk = c.ready();
                if (!containerOk && okIds.size() > 0) {
                    phase("deps", "");
                    note("等待容器就绪（最多 10 分钟）…");
                    containerOk = waitContainerReady(ctx, c);
                    if (!containerOk) {
                        deferred = true;
                        errorText = (errorText.length() == 0 ? "" : errorText + "；")
                                + "容器未就绪，依赖 deferred";
                    }
                }
                if (containerOk) {
                    Frameworks.cleanPep668(ctx, c);
                }
                for (String id : ids) {
                    boolean rootOk = Boolean.TRUE.equals(rootOkMap.get(id));
                    long unpack = unpackMs.containsKey(id) ? unpackMs.get(id) : 0L;
                    long t2 = System.currentTimeMillis();
                    boolean depsOk = depsMarkerHas(ctx, id);
                    if (rootOk && !depsOk && containerOk && !deferred) {
                        if (yieldFlag || Frameworks.anyStarting()) {
                            deferred = true;
                            errorText = appendErr(errorText, "框架优先，deps deferred:" + id);
                        } else if (!ensureMemory(ctx)) {
                            deferred = true;
                            errorText = appendErr(errorText, "内存不足，deps deferred:" + id);
                        } else {
                            JSONObject mf = Frameworks.readJson(Frameworks.manifestFile(ctx, id));
                            lastDepsDeferred = false;
                            depsOk = runSteps(ctx, c, id, mf);
                            if (!depsOk && lastDepsDeferred) {
                                deferred = true;
                                errorText = appendErr(errorText, "deps deferred:" + id);
                            }
                        }
                    }
                    if (depsOk) {
                        synchronized (LOCK) {
                            depsReady.add(id);
                        }
                    } else if (rootOk) {
                        errorText = appendErr(errorText, "deps未完成:" + id);
                    }
                    long t3 = System.currentTimeMillis();
                    android.util.Log.i("botagent", "FW[provision] " + id
                            + " unpack=" + unpack + "ms deps=" + (t3 - t2)
                            + "ms total=" + (t3 - (t2 - unpack)) + "ms ok=" + (rootOk && depsOk));
                }
                depsReadyAll = depsReady.size() >= okIds.size();
                writeDepsMarker(ctx);
                if (rootFail >= ids.size()) {
                    phase = "error";
                } else {
                    phase = deferred ? "deferred" : "done";
                }
                logText = deferred ? "预装 deferred，下次启动继续"
                        : (rootFail >= ids.size() ? "预装失败"
                        : (depsReadyAll ? "预装与依赖全部完成" : "预装完成，依赖待重试"));
                // 预装/依赖结束后清掉上次遗留的安装错误，避免一直显示「出错」
                for (String id : ids) {
                    Frameworks.clearStaleError(ctx, id);
                }
            } catch (Throwable t) {
                phase = "error";
                logText = "预装异常：" + t;
                android.util.Log.i("botagent", "FW[provision] " + logText);
            } finally {
                synchronized (LOCK) {
                    busy = false;
                    running = false;
                    elapsed = startedAt > 0 ? System.currentTimeMillis() - startedAt : 0L;
                }
            }
        }

        private void begin(String p) {
            synchronized (LOCK) {
                busy = true;
                phase = p;
                curId = "";
                logText = "开始预装";
                startedAt = System.currentTimeMillis();
            }
            android.util.Log.i("botagent", "FW[provision] " + p);
        }

        private void note(String msg) {
            synchronized (LOCK) {
                logText = msg;
                elapsed = startedAt > 0 ? System.currentTimeMillis() - startedAt : 0L;
            }
            android.util.Log.i("botagent", "FW[provision] " + msg + "（" + (elapsed / 1000) + "s）");
            if (ui != null) {
                try {
                    ui.uiLog("FW[provision] " + msg + "（" + (elapsed / 1000) + "s）");
                } catch (Throwable ignored) {
                }
            }
        }

        private void phase(String p, String id) {
            synchronized (LOCK) {
                phase = p;
                curId = id == null ? "" : id;
            }
            note(p + (id == null || id.length() == 0 ? "" : " " + id));
        }

        private long availMemMb(Context ctx) {
            try {
                android.app.ActivityManager am = (android.app.ActivityManager)
                        ctx.getSystemService(Context.ACTIVITY_SERVICE);
                android.app.ActivityManager.MemoryInfo mi =
                        new android.app.ActivityManager.MemoryInfo();
                am.getMemoryInfo(mi);
                return mi.availMem / 1048576L;
            } catch (Throwable t) {
                return -1;
            }
        }

        /** 低于 350MB 时最多等 60 秒；仍不足返回 false（调用方标记 deferred）。 */
        private boolean ensureMemory(Context ctx) {
            long deadline = System.currentTimeMillis() + 60000L;
            while (true) {
                long mb = availMemMb(ctx);
                if (mb < 0 || mb >= 350) {
                    return true;
                }
                if (System.currentTimeMillis() >= deadline) {
                    return false;
                }
                note("内存不足（" + mb + "MB），等待中…");
                try {
                    Thread.sleep(5000);
                } catch (InterruptedException ie) {
                    Thread.currentThread().interrupt();
                    return false;
                }
            }
        }

        private boolean waitContainerReady(Context ctx, Container c) {
            long deadline = System.currentTimeMillis() + 600000L;
            while (System.currentTimeMillis() < deadline) {
                if (c.ready()) {
                    note("容器已就绪，开始依赖");
                    return true;
                }
                if (yieldFlag || Frameworks.anyStarting()) {
                    return false;
                }
                note("等待容器就绪…");
                try {
                    Thread.sleep(5000);
                } catch (InterruptedException ie) {
                    Thread.currentThread().interrupt();
                    return false;
                }
            }
            return false;
        }

        /** 等容器自身 apt-get/dpkg 释放锁，最多 10 分钟；超时返回 false（deps deferred）。 */
        private boolean waitDpkgFree(Context ctx, Container c, String id) {
            long deadline = System.currentTimeMillis() + 600000L;
            String cmd = "LOCKED=0; "
                    + "if command -v fuser >/dev/null 2>&1; then "
                    + "fuser /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock"
                    + " >/dev/null 2>&1 && LOCKED=1; fi; "
                    + "pgrep -x apt-get >/dev/null 2>&1 && LOCKED=1; "
                    + "pgrep -x dpkg >/dev/null 2>&1 && LOCKED=1; "
                    + "[ \"$LOCKED\" = 1 ] && echo DP_LOCKED || echo DP_FREE";
            while (System.currentTimeMillis() < deadline) {
                String out = null;
                try {
                    out = c.run(new String[]{"/bin/sh", "-c", cmd}, 30,
                            ui, new ArrayList<String>(), "/");
                } catch (Throwable ignored) {
                }
                if (out == null) {
                    note("dpkg 锁检测失败，稍后重试 " + id);
                } else if (!out.contains("DP_LOCKED")) {
                    note("dpkg/apt 锁已释放，继续 " + id);
                    return true;
                } else {
                    note("等待 dpkg/apt 锁释放… " + id);
                }
                if (yieldFlag || Frameworks.anyStarting()) {
                    return false;
                }
                try {
                    Thread.sleep(5000);
                } catch (InterruptedException ie) {
                    Thread.currentThread().interrupt();
                    return false;
                }
            }
            note("dpkg/apt 锁等待超时，deps deferred " + id);
            return false;
        }

        private String appendErr(String cur, String add) {
            return cur == null || cur.length() == 0 ? add : cur + "；" + add;
        }

        private boolean validateRoot(File root, JSONObject mf) {
            try {
                if (root == null || !root.isDirectory()) {
                    return false;
                }
                String cmd = "";
                JSONObject run = mf == null ? null : mf.optJSONObject("run");
                if (run != null) {
                    cmd = run.optString("cmd", "").trim();
                }
                if (cmd.length() > 0) {
                    String[] toks = cmd.split("\\s+");
                    for (int i = toks.length - 1; i >= 0; i--) {
                        String t = toks[i].replace("\"", "").replace("'", "");
                        if (t.length() == 0 || t.startsWith("-")) {
                            continue;
                        }
                        // run.cmd 可能是 sh /opt/yunzai/start.sh 或 node ... index.js
                        String base = new File(t).getName();
                        if (base.length() > 0 && new File(root, base).isFile()) {
                            return true;
                        }
                    }
                }
                // 单文件缺失不轻易判失败：root 文件足够多也视为完整
                if (countFiles(root, 0) > 20) {
                    return true;
                }
                note("root 缺少入口脚本且文件过少（" + cmd + "）");
                return false;
            } catch (Throwable t) {
                return false;
            }
        }

        /** 递归数文件，最多数 64 个；用于 validateRoot 的保守兜底。 */
        private int countFiles(File dir, int depth) {
            if (dir == null || depth > 6) {
                return 0;
            }
            int n = 0;
            File[] fs = dir.listFiles();
            if (fs == null) {
                return 0;
            }
            for (File f : fs) {
                if (f.isFile()) {
                    n++;
                } else if (f.isDirectory()) {
                    n += countFiles(f, depth + 1);
                }
                if (n > 64) {
                    return n;
                }
            }
            return n;
        }

        private boolean anyFrameworkRunning(Context ctx) {
            try {
                JSONArray arr = Frameworks.list(ctx);
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject o = arr.optJSONObject(i);
                    if (o != null && "running".equals(o.optString("status", ""))) {
                        return true;
                    }
                }
            } catch (Throwable ignored) {
            }
            return false;
        }

        /** 解包 + manifest + state；root 已存在则跳过解包。失败返回 false。 */
        private boolean prepareRoot(Context ctx, String id) throws Exception {
            phase("unpack", id);
            File root = Frameworks.rootDir(ctx, id);
            if (!root.isDirectory()) {
                File tmpAsset = new File(ctx.getCacheDir(), "prebuilt_" + id + ".tar.gz");
                tmpAsset.delete();
                boolean copied = Frameworks.copyAssetTo(ctx, "prebuilt_" + id + ".tar.gz", tmpAsset);
                if (!copied) {
                    copied = Frameworks.copyAssetTo(ctx,
                            "frameworks/prebuilt_" + id + ".tar.gz", tmpAsset);
                }
                if (!copied) {
                    note("读不到 prebuilt_" + id + ".tar.gz");
                    return false;
                }
                File tempDir = new File(ctx.getCacheDir(), "prebuilt_" + id + "_unpack");
                Frameworks.deleteTree(tempDir);
                tempDir.mkdirs();
                int n;
                try {
                    n = TarExtractor.extract(tmpAsset, tempDir, null);
                } catch (Throwable t) {
                    tmpAsset.delete();
                    Frameworks.deleteTree(tempDir);
                    note("解包失败 " + id + "：" + t);
                    return false;
                }
                tmpAsset.delete();
                if (n <= 0) {
                    Frameworks.deleteTree(tempDir);
                    note("解包为空 " + id);
                    return false;
                }
                root.getParentFile().mkdirs();
                Frameworks.deleteTree(root);
                boolean moved = tempDir.renameTo(root);
                if (!moved) {
                    note("rename 失败，降级为拷贝 " + id);
                    try {
                        Frameworks.copyTree(tempDir, root);
                        Frameworks.deleteTree(tempDir);
                    } catch (Throwable t) {
                        note("移动到 root 失败 " + id + "：" + t);
                        return false;
                    }
                }
                Frameworks.deleteTree(tempDir);
            }

            JSONObject mf = manifestFor(ctx, id);
            if (mf == null) {
                note("预装包缺少 manifest " + id);
                return false;
            }
            Frameworks.writeText(Frameworks.manifestFile(ctx, id), mf.toString(2));
            Frameworks.logsDir(ctx, id).mkdirs();
            Frameworks.dataDir(ctx, id).mkdirs();
            // 预装包 root/data/plugins 也要补到宿主 data/plugins，否则运行期被数据目录覆盖
            Frameworks.mergeInitialPlugins(ctx, id, root);

            JSONObject st = Frameworks.readState(ctx, id);
            if (!"running".equals(Frameworks.normalizeStatus(st))
                    || Frameworks.livePid(ctx, id, st) <= 0) {
                JSONObject stopped = Frameworks.freshState();
                stopped.put("status", "stopped");
                stopped.put("installed", true);
                stopped.put("version", mf.optString("version", ""));
                Frameworks.writeState(ctx, id, stopped);
            }
            synchronized (LOCK) {
                rootDone.add(id);
            }
            return true;
        }

        private JSONObject manifestFor(Context ctx, String id) {
            try {
                byte[] b = Frameworks.assetBytes(ctx, id + ".manifest.json");
                if (b == null) {
                    b = Frameworks.assetBytes(ctx, "frameworks/" + id + ".manifest.json");
                }
                if (b != null && b.length > 0) {
                    return new JSONObject(new String(b, "UTF-8"));
                }
            } catch (Throwable ignored) {
            }
            JSONObject existing = Frameworks.readJson(Frameworks.manifestFile(ctx, id));
            if (existing != null) {
                return existing;
            }
            File tmp = new File(ctx.getCacheDir(), "prebuilt_mf_" + id + ".fwpkg");
            tmp.delete();
            try {
                boolean copied = Frameworks.copyAssetTo(ctx, id + ".fwpkg", tmp);
                if (!copied) {
                    copied = Frameworks.copyAssetTo(ctx, "frameworks/" + id + ".fwpkg", tmp);
                }
                if (copied) {
                    JSONObject mf = Frameworks.packageManifest(tmp);
                    tmp.delete();
                    return mf;
                }
            } catch (Throwable ignored) {
            }
            tmp.delete();
            return null;
        }

        private boolean runSteps(Context ctx, Container c, String id, JSONObject mf) {
            phase("deps", id);
            try {
                String workdir = Frameworks.workdirOf(mf);
                if (workdir.contains("..")) {
                    note("workdir 非法 " + id);
                    return false;
                }
                File guestWd = new File(c.dir(), workdir.replaceFirst("^/", ""));
                Frameworks.deleteTree(guestWd);
                Frameworks.copyTree(Frameworks.rootDir(ctx, id), guestWd);
                JSONArray steps = Frameworks.installSteps(mf);
                boolean useUv = false;
                if ("astrbot".equals(id)) {
                    try {
                        String probeCmd = "P=$(command -v uv 2>/dev/null || true); "
                                + "V=$(uv --version 2>/dev/null || true); "
                                + "echo \"uv_probe:path=$P ver=$V\"; "
                                + "[ -n \"$P\" ] && echo UV_OK || echo UV_NO";
                        String probe = c.run(new String[]{"/bin/sh", "-c", probeCmd},
                                30, ui, new ArrayList<String>(), workdir);
                        if (probe != null) {
                            for (String line : probe.split("\n")) {
                                if (line.contains("uv_probe:")) {
                                    note(line.trim());
                                }
                            }
                        }
                        useUv = probe != null && probe.contains("UV_OK");
                    } catch (Throwable ignored) {
                    }
                    note("deps astrbot uv=" + useUv);
                }
                for (int i = 0; i < steps.length(); i++) {
                    if (yieldFlag || Frameworks.anyStarting()) {
                        lastDepsDeferred = true;
                        note("deferred：框架优先，暂停依赖 " + id);
                        return false;
                    }
                    if (!ensureMemory(ctx)) {
                        lastDepsDeferred = true;
                        note("deferred：内存不足，暂停依赖 " + id);
                        return false;
                    }
                    String step = null;
                    int timeout = 600;
                    Object o = steps.opt(i);
                    if (o instanceof JSONObject) {
                        JSONObject so = (JSONObject) o;
                        step = so.optString("run", "");
                        timeout = so.optInt("timeout", 600);
                    } else if (o != null) {
                        step = String.valueOf(o);
                    }
                    if (step == null || step.trim().length() == 0) {
                        continue;
                    }
                    if (!waitDpkgFree(ctx, c, id)) {
                        lastDepsDeferred = true;
                        note("deps deferred：dpkg/apt 锁等待超时 " + id);
                        return false;
                    }
                    int sec = timeout > 0 ? Math.min(timeout, 900) : 600;
                    note("deps " + id + " 步骤 " + (i + 1) + "/" + steps.length());
                    boolean thisUv = false;
                    if (useUv && step.contains("pip install")) {
                        // AstrBot 优先 uv 装本地 wheels；失败自动回退原 pip 命令
                        String uv = "uv pip install --no-index --find-links /opt/astrbot/wheels"
                                + " --system -r requirements-min.txt";
                        step = "( echo UV_TRY; " + uv + " && echo UV_OK_STEP )"
                                + " || ( echo UV_FALLBACK; " + step + " )";
                        thisUv = true;
                    } else if (id.equals("astrbot") && step.contains("pip install")) {
                        note("deps astrbot 步骤 " + (i + 1) + " used_uv=false");
                    }
                    // nice 降低 pip 对前台的影响；nice 不存在时自动退化
                    String wrapped = "NICE='nice -n 5'; command -v nice >/dev/null 2>&1"
                            + " || NICE=''; $NICE timeout " + sec + " /bin/sh -c "
                            + Frameworks.shq(step) + "; __fwrc=$?; echo \"[FW_RC]$__fwrc\"";
                    String out;
                    out = c.run(new String[]{"/bin/sh", "-c", wrapped},
                            sec + 20, ui, new ArrayList<String>(), workdir);
                    if (thisUv) {
                        boolean usedUv = out != null && out.contains("UV_OK_STEP");
                        note("deps astrbot 步骤 " + (i + 1) + " used_uv=" + usedUv);
                    }
                    int rc = Frameworks.parseRc(out);
                    boolean bad = rc != 0 || out == null
                            || out.contains("运行失败") || out.contains("(超时)");
                    if (bad) {
                        note("deps 失败 " + id + " 第 " + (i + 1) + " 步 rc="
                                + rc + "：" + Frameworks.tail(out, 200));
                        return false;
                    }
                }
                synchronized (LOCK) {
                    depsReady.add(id);
                }
                writeDepsMarker(ctx);
                note("deps 完成 " + id);
                return true;
            } catch (Throwable t) {
                note("deps 异常 " + id + "：" + t);
                return false;
            }
        }

    }
}
