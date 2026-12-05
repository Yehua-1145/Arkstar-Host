package com.botagent;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Koishi 插件市场（Java 侧，容器内唯一执行者）。
 *
 * 依据 docs/koishi-market-recon.md §4/§5/§6：
 *   · 容器里没有 npm（install-node.sh 删掉了），安装前先把 npm 11.21.3 自举到
 *     /opt/node24/lib/node_modules/npm（rootfs 内，容器重建会丢，所以每次装前探测）；
 *   · 插件装到 /opt/koishi/ext（= 宿主 frameworks/&lt;id&gt;/root/ext，随 root/ 升级丢失，
 *     安装记录另存 data/，升级后重装一个插件会把记录里的其它插件一起补装）；
 *   · index.js 的 plugins.extra 由本类写 data/arkstar.json 维护，装完重启生效。
 *
 * 与 Python 侧 aibot/market_koishi.py 的分工（同一份数据格式）：
 *   · Java：npm 自举 → npm install/uninstall → 写 data/market_&lt;id&gt;.json（version 1）
 *     → 合并写 data/arkstar.json 的 plugins.extra → stop/start 重启；
 *   · Python：市场索引/搜索/详情（/api/market/koishi/list|installed|record），
 *     页面在 Java 成功后调 /record 是幂等的（同 pkg 去重、同版本覆盖）。
 *   记录字段与 Python 完全一致：
 *     {"version":1,"updated_at":<float>,"plugins":[
 *        {"pkg","version","installed_at":"ISO8601Z","installed_ts":<float>,
 *         "size_bytes":<int>,"size_mb":<float>}]}
 *
 * 4GB 内存约束：
 *   · maxSizeMb（Python 市场 installSize/1MB，页面透传）> 200 直接拒绝；
 *   · npm 进程限堆 NPM_HEAP_MB，安装前先停框架腾内存；
 *   · 重启走 Frameworks.start()，那里把 manifest 的 --max-old-space-size=192
 *     按设备内存降到 160MB（config.json 的 perf 段可覆盖）。
 */
final class FrameworkMarket {

    private FrameworkMarket() {
    }

    /** 4GB 设备可接受的单插件体积上限（MB）。 */
    static final int MAX_PLUGIN_MB = 200;
    /** npm 子进程堆上限（MB），防止 4GB 设备装插件时 OOM。 */
    static final int NPM_HEAP_MB = 320;
    static final int INSTALL_TIMEOUT_SEC = 600;
    static final int UNINSTALL_TIMEOUT_SEC = 120;
    static final int PROBE_TIMEOUT_SEC = 60;
    static final int CLIP_CHARS = 4000;

    static final String REGISTRY = "https://registry.npmmirror.com";
    static final String NPM_VERSION = "11.21.3";

    /** npm tgz 来源（npmmirror CDN 实测 3,023,371 B；后两个是回退）。 */
    private static final String[] NPM_URLS = {
            "https://cdn.npmmirror.com/packages/npm/" + NPM_VERSION
                    + "/npm-" + NPM_VERSION + ".tgz",
            "https://registry.npmmirror.com/npm/-/npm-" + NPM_VERSION + ".tgz",
            "https://registry.npmjs.org/npm/-/npm-" + NPM_VERSION + ".tgz",
    };

    /** 小写 npm 包名；scoped 形如 @scope/name。 */
    private static final String PKG_RE =
            "^(@[a-z0-9][a-z0-9._-]{0,213}/)?[a-z0-9][a-z0-9._-]{0,213}$";
    /** 版本号：精确版本 / 预发布；空 = 最新。 */
    private static final String VER_RE = "^[0-9][0-9A-Za-z.+_-]{0,63}$";

    private static final Object LOCK = new Object();

    // ---------- 后台任务状态（桥方法异步开始，页面轮询 frameworkMarketState） ----------
    private static boolean sBusy = false;
    private static boolean sDone = true;
    private static boolean sOk = false;
    private static boolean sNeedRestart = false;
    private static boolean sRestarted = false;
    private static String sAction = "";
    private static String sId = "";
    private static String sPkg = "";
    private static String sVersion = "";
    private static String sPhase = "";
    private static String sLog = "";
    private static String sErr = "";
    private static long sStartedAt = 0;
    private static long sFinishedAt = 0;

    // ---------------------------------------------------------------- 对桥暴露的入口

    /** 已装插件记录（只读）：data/market_&lt;id&gt;.json + 可选 ext 实际目录。 */
    static JSONObject installedJson(Context ctx, String id) {
        JSONObject out = new JSONObject();
        try {
            out.put("ok", true);
            if (!Frameworks.safeId(id)) {
                out.put("ok", false);
                out.put("err", "无效的框架 id");
                return out;
            }
            File f = recordFile(ctx, id);
            boolean exists = f.isFile() && f.length() > 0;
            out.put("id", id);
            out.put("file", f.getAbsolutePath());
            out.put("exists", exists);
            JSONObject rec = exists ? Frameworks.readJson(f) : null;
            if (exists && rec == null) {
                out.put("ok", false);
                out.put("err", "安装记录不是合法 JSON：" + f.getName());
                return out;
            }
            JSONArray items = recordItems(rec);
            out.put("plugins", items);
            out.put("installed", items);      // 别名
            out.put("items", items);          // 与 Python /api/market/koishi/installed 同名
            out.put("available", exists);
            out.put("record_path", f.getAbsolutePath());
            out.put("ext_dir", new File(extHostDir(ctx, id), "node_modules").getAbsolutePath());
            out.put("on_disk_checked", new File(extHostDir(ctx, id), "node_modules").isDirectory());
            if (rec != null) {
                Object ver = rec.opt("version");
                if (ver != null) {
                    out.put("record_version", ver);
                }
                Object updated = rec.opt("updated_at");
                if (updated != null) {
                    out.put("updated_at", updated);
                }
            }
            if (exists) {
                out.put("mtime", f.lastModified() / 1000L);
            }
            try {
                out.put("ext", scanExt(ctx, id));
            } catch (Throwable ignored) {
            }
            return out;
        } catch (Throwable t) {
            return failJson(out, "读取插件市场记录失败：" + t);
        }
    }

    /**
     * 异步开始安装。立即返回 {"ok","busy","started","log","needRestart"}，
     * 最终结果用 stateJson() 轮询（{"ok","log","needRestart","restarted",...}）。
     * maxSizeMb 由 Python 市场条目 install_size_mb 透传；>200 直接拒绝。
     */
    static JSONObject startInstall(Context ctx, String id, String pkg, String version,
                                   int maxSizeMb, Container c, MainActivity ui) {
        JSONObject out = new JSONObject();
        try {
            String err = checkIdAndPkg(id, pkg, version);
            if (err != null) {
                return failJson(out, err);
            }
            if (maxSizeMb > MAX_PLUGIN_MB) {
                String msg = tooLargeMsg(maxSizeMb);
                out.put("ok", false);
                out.put("busy", false);
                out.put("started", false);
                out.put("needRestart", false);
                out.put("code", "too_large");
                out.put("err", msg);
                out.put("log", msg);
                uiLog(ui, "[市场] " + msg);
                return out;
            }
            synchronized (LOCK) {
                if (sBusy && !sDone) {
                    out.put("ok", true);
                    out.put("busy", true);
                    out.put("started", false);
                    out.put("needRestart", false);
                    out.put("log", "已有市场任务在进行：" + sAction + " " + sPkg);
                    return out;
                }
                beginState("install", id, pkg, version);
            }
            String spec = version == null || version.length() == 0 ? pkg : pkg + "@" + version;
            String msg = "已开始安装 " + spec + "（后台进行，npm 可能较久）";
            uiLog(ui, "[市场] " + msg);
            out.put("ok", true);
            out.put("busy", true);
            out.put("started", true);
            out.put("needRestart", false);
            out.put("action", "install");
            out.put("package", pkg);
            out.put("version", version == null ? "" : version);
            out.put("log", msg);
            Thread t = new Thread(new MarketJob(true, ctx, id, pkg, version, maxSizeMb, c, ui),
                    "fw-market-install");
            t.setDaemon(true);
            t.start();
            return out;
        } catch (Throwable t) {
            endState(null);
            return failJson(out, "启动安装失败：" + t);
        }
    }

    /** 异步开始卸载（同 install 的轮询方式）。 */
    static JSONObject startUninstall(Context ctx, String id, String pkg,
                                     Container c, MainActivity ui) {
        JSONObject out = new JSONObject();
        try {
            String err = checkIdAndPkg(id, pkg, "");
            if (err != null) {
                return failJson(out, err);
            }
            synchronized (LOCK) {
                if (sBusy && !sDone) {
                    out.put("ok", true);
                    out.put("busy", true);
                    out.put("started", false);
                    out.put("needRestart", false);
                    out.put("log", "已有市场任务在进行：" + sAction + " " + sPkg);
                    return out;
                }
                beginState("uninstall", id, pkg, "");
            }
            String msg = "已开始卸载 " + pkg;
            uiLog(ui, "[市场] " + msg);
            out.put("ok", true);
            out.put("busy", true);
            out.put("started", true);
            out.put("needRestart", false);
            out.put("action", "uninstall");
            out.put("package", pkg);
            out.put("log", msg);
            Thread t = new Thread(new MarketJob(false, ctx, id, pkg, "", 0, c, ui),
                    "fw-market-uninstall");
            t.setDaemon(true);
            t.start();
            return out;
        } catch (Throwable t) {
            endState(null);
            return failJson(out, "启动卸载失败：" + t);
        }
    }

    /** 同步安装（会阻塞调用线程，给 FwJob 调试/桌面用）：直接返回最终结果。 */
    static JSONObject installBlocking(Context ctx, String id, String pkg, String version,
                                      int maxSizeMb, Container c, MainActivity ui) {
        synchronized (LOCK) {
            if (sBusy && !sDone) {
                JSONObject out = new JSONObject();
                try {
                    out.put("ok", false);
                    out.put("busy", true);
                    out.put("err", "已有市场任务在进行：" + sAction + " " + sPkg);
                    out.put("log", out.optString("err"));
                    out.put("needRestart", false);
                } catch (Throwable ignored) {
                }
                return out;
            }
            beginState("install", id, pkg, version);
        }
        JSONObject r = null;
        try {
            r = doInstall(ctx, id, pkg, version, maxSizeMb,
                    c != null ? c : new Container(ctx), ui);
        } catch (Throwable t) {
            r = failJson(new JSONObject(), "安装异常：" + t);
        } finally {
            endState(r);
        }
        return r;
    }

    /** 同步卸载（FwJob 调试用）。 */
    static JSONObject uninstallBlocking(Context ctx, String id, String pkg,
                                        Container c, MainActivity ui) {
        synchronized (LOCK) {
            if (sBusy && !sDone) {
                JSONObject out = new JSONObject();
                try {
                    out.put("ok", false);
                    out.put("busy", true);
                    out.put("err", "已有市场任务在进行：" + sAction + " " + sPkg);
                    out.put("log", out.optString("err"));
                    out.put("needRestart", false);
                } catch (Throwable ignored) {
                }
                return out;
            }
            beginState("uninstall", id, pkg, "");
        }
        JSONObject r = null;
        try {
            r = doUninstall(ctx, id, pkg, c != null ? c : new Container(ctx), ui);
        } catch (Throwable t) {
            r = failJson(new JSONObject(), "卸载异常：" + t);
        } finally {
            endState(r);
        }
        return r;
    }

    /** 市场任务状态（页面每 1~2 秒轮询）。 */
    static JSONObject stateJson() {
        JSONObject o = new JSONObject();
        try {
            synchronized (LOCK) {
                o.put("busy", sBusy);
                o.put("done", sDone);
                o.put("ok", sOk);
                o.put("action", sAction);
                o.put("id", sId);
                o.put("package", sPkg);
                o.put("version", sVersion);
                o.put("phase", sPhase);
                o.put("log", sLog);
                o.put("needRestart", sNeedRestart);
                o.put("restarted", sRestarted);
                o.put("err", sErr);
                o.put("startedAt", sStartedAt);
                o.put("finishedAt", sFinishedAt);
            }
        } catch (Throwable t) {
            try {
                o.put("busy", false);
                o.put("done", true);
                o.put("ok", false);
                o.put("err", "状态读取失败：" + t);
            } catch (Throwable ignored) {
            }
        }
        return o;
    }

    // ---------------------------------------------------------------- 后台任务

    static final class MarketJob implements Runnable {

        private final boolean install;
        private final Context ctx;
        private final String id;
        private final String pkg;
        private final String version;
        private final int maxSizeMb;
        private final Container c;
        private final MainActivity ui;

        MarketJob(boolean install, Context ctx, String id, String pkg, String version,
                  int maxSizeMb, Container c, MainActivity ui) {
            this.install = install;
            this.ctx = ctx;
            this.id = id;
            this.pkg = pkg;
            this.version = version;
            this.maxSizeMb = maxSizeMb;
            this.c = c;
            this.ui = ui;
        }

        @Override
        public void run() {
            JSONObject r = null;
            try {
                Container cc = c != null ? c : new Container(ctx);
                if (install) {
                    r = doInstall(ctx, id, pkg, version, maxSizeMb, cc, ui);
                } else {
                    r = doUninstall(ctx, id, pkg, cc, ui);
                }
            } catch (Throwable t) {
                r = failJson(new JSONObject(), (install ? "安装" : "卸载") + "异常：" + t);
            } finally {
                endState(r);
            }
        }
    }

    // ---------------------------------------------------------------- 安装实现

    static JSONObject doInstall(Context ctx, String id, String pkg, String version,
                                int maxSizeMb, Container c, MainActivity ui) {
        JSONObject out = new JSONObject();
        boolean wasRunning = false;
        boolean started = false;
        try {
            out.put("ok", false);
            out.put("needRestart", false);
            out.put("restarted", false);
            out.put("action", "install");
            out.put("package", pkg);
            out.put("version", version == null ? "" : version);
            String err = checkIdAndPkg(id, pkg, version);
            if (err != null) {
                return fail(out, err, ui);
            }
            if (maxSizeMb > MAX_PLUGIN_MB) {
                return fail(out, tooLargeMsg(maxSizeMb), ui);
            }
            JSONObject mf = Frameworks.readJson(Frameworks.manifestFile(ctx, id));
            if (mf == null) {
                return fail(out, "还没安装该框架（读不到 manifest.json）", ui);
            }
            String kind = Frameworks.strOf(mf.opt("kind")).trim().toLowerCase(Locale.US);
            if (!"node".equals(kind)) {
                return fail(out, "该框架不是 Node 框架（kind=" + kind + "），不能走 npm 插件市场", ui);
            }
            if (c == null) {
                c = new Container(ctx);
            }
            if (!c.ready()) {
                return fail(out, "容器还没创建（先完成框架安装）", ui);
            }
            String workdir = Frameworks.workdirOf(mf);
            if ("/".equals(workdir) || workdir.contains("..")) {
                return fail(out, "manifest 的 run.workdir 非法：" + workdir, ui);
            }
            String extDir = workdir + "/ext";

            // 已装且磁盘上有同版本 → 幂等成功（顺手补 plugins.extra）
            JSONObject rec = findRecordItem(ctx, id, pkg);
            JSONObject meta = extMeta(ctx, id, pkg);
            String have = meta == null ? "" : Frameworks.strOf(meta.opt("version")).trim();
            boolean sameVer = version.length() == 0 || version.equals(have)
                    || (rec != null && version.equals(Frameworks.strOf(rec.opt("version")).trim()));
            if (meta != null && sameVer) {
                boolean changed = false;
                try {
                    JSONObject ar0 = extraApply(ctx, id, pkg, true);
                    changed = ar0.optBoolean("changed");
                } catch (Throwable ignored) {
                }
                ensureExtraLoader(ctx, id, c, nodeFromManifest(ctx, id), ui, out);
                boolean patchedNow = out.optBoolean("index_js_patched", false);
                out.put("ok", true);
                out.put("already", true);
                out.put("version", have);
                out.put("log", pkg + " 已安装（" + have + "），跳过 npm");
                out.put("needRestart", changed || patchedNow);
                if ((changed || patchedNow) && isRunning(ctx, id)) {
                    out.put("restarted", restartKoishi(ctx, id, c, ui, out));
                }
                uiLog(ui, "[市场] " + out.optString("log"));
                return out;
            }

            // 4GB：先停框架释放内存
            wasRunning = isRunning(ctx, id);
            if (wasRunning) {
                phase(ui, "停止", "先停止 Koishi 释放内存");
                try {
                    Frameworks.stop(ctx, id, c);
                } catch (Throwable t) {
                    android.util.Log.i("botagent", "市场安装前停止框架失败 " + t);
                }
                sleepMs(800);
            }

            // 1) npm 自举
            NpmEnv env = new NpmEnv();
            String npmErr = ensureNpm(ctx, id, c, workdir, ui, env);
            if (npmErr != null) {
                restoreStart(wasRunning, ctx, id, c, ui, out);
                return fail(out, npmErr, ui);
            }
            out.put("npm", env.summary());

            // 2) ext/package.json 兜底：npm 11 会把不在 package.json 里的包当
            //    extraneous 剪掉，不写它就会「装一个丢一个」（实测 11.16 必现）。
            ensureExtPackageJson(ctx, id);

            // 3) npm install
            String spec = version.length() == 0 ? pkg : pkg + "@" + version;
            phase(ui, "安装", "npm install " + spec);
            String cmd = npmBase(env, workdir)
                    + " install --prefix " + Frameworks.shq(extDir) + " " + Frameworks.shq(spec)
                    + " --registry=" + REGISTRY
                    + " --no-save --no-audit --no-fund --package-lock=false"
                    + " --legacy-peer-deps --progress=false --no-update-notifier"
                    + " --cache=" + Frameworks.shq(extDir + "/.npm-cache");
            JSONObject npm = runStream(ctx, id, c, cmd, INSTALL_TIMEOUT_SEC, workdir, ui);
            if (npm.optString("log", "").length() > 0) {
                attachLog(npm.optString("log"));
            }
            out.put("rc", npm.optInt("rc", -1));
            if (!npm.optBoolean("ok")) {
                out.put("log", npm.optString("log"));
                restoreStart(wasRunning, ctx, id, c, ui, out);
                return fail(out, "npm 安装失败（退出码 " + npm.optInt("rc", -1) + "），"
                        + "看 log 尾部", ui);
            }

            // 4) 校验包目录 + 读实际版本
            phase(ui, "校验", "确认 ext/node_modules/" + pkg);
            String pkgGuest = extDir + "/node_modules/" + pkg + "/package.json";
            JSONObject newMeta = extMeta(ctx, id, pkg);
            if (newMeta == null) {
                JSONObject v = Frameworks.exec(ctx, id,
                        "test -f " + Frameworks.shq(pkgGuest)
                                + " && echo FW_PKG_OK || echo FW_PKG_MISS",
                        30, c, null);
                if (v.optString("out", "").indexOf("FW_PKG_OK") < 0) {
                    out.put("log", npm.optString("log"));
                    restoreStart(wasRunning, ctx, id, c, ui, out);
                    return fail(out, "npm 返回成功，但 ext/node_modules/" + pkg
                            + "/package.json 不存在", ui);
                }
            }
            String realVer = newMeta != null && Frameworks.strOf(newMeta.opt("version")).length() > 0
                    ? Frameworks.strOf(newMeta.opt("version")) : version;
            out.put("version", realVer);

            // 5) 写 arkstar.json plugins.extra（启用），失败就不写记录
            phase(ui, "写配置", "合并 data/arkstar.json 的 plugins.extra");
            JSONObject ar = extraApply(ctx, id, pkg, true);
            if (!ar.optBoolean("ok")) {
                out.put("installed", true);
                out.put("log", npm.optString("log"));
                restoreStart(wasRunning, ctx, id, c, ui, out);
                return fail(out, "插件已装到 ext，但写 data/arkstar.json 失败（未启用）："
                        + ar.optString("err"), ui);
            }
            out.put("enabled", true);
            out.put("arkstar_changed", ar.optBoolean("changed"));

            // 6) 安装记录（字段与 Python market_koishi.py 完全一致，JS 再调 /record 幂等）
            try {
                long sizeBytes = maxSizeMb > 0 ? (long) maxSizeMb * 1048576L : 0L;
                writeRecord(ctx, id, pkg, realVer, sizeBytes);
                extDepAdd(ctx, id, pkg, realVer, sizeBytes);
            } catch (Throwable t) {
                addWarning(out, "安装记录写入失败（不影响已装插件）：" + t);
            }

            // 生效前提：index.js 支持 plugins.extra 动态加载；框架包没带就在停止态自动补
            //（docs/koishi-market-recon.md §2，补完 node --check 校验，失败回滚）
            ensureExtraLoader(ctx, id, c, env.node, ui, out);

            // 7) 重启生效：调现有 stop/start 流程（装前已 stop 的这里会直接 start）
            phase(ui, "重启", "重启 Koishi 使插件生效");
            started = restartKoishi(ctx, id, c, ui, out);
            out.put("restarted", started);
            out.put("needRestart", !started);
            if (!started) {
                addWarning(out, "插件已写入配置，但 Koishi 启动失败，需要手动重启并看 logs/run.log");
            }
            out.put("ok", true);
            out.put("already", false);
            String msg = spec + " 安装完成" + (started ? "，已重启 Koishi 生效" : "，重启失败待手动处理");
            out.put("msg", msg);
            uiLog(ui, "[市场] " + msg);
            return out;
        } catch (Throwable t) {
            restoreStart(wasRunning && !started, ctx, id, c, ui, out);
            return fail(out, "安装异常：" + t, ui);
        }
    }

    // ---------------------------------------------------------------- 卸载实现

    static JSONObject doUninstall(Context ctx, String id, String pkg, Container c, MainActivity ui) {
        JSONObject out = new JSONObject();
        boolean wasRunning = false;
        boolean started = false;
        boolean npmOk = false;
        String npmLog = "";
        NpmEnv env = new NpmEnv();
        String workdir = "/";
        try {
            out.put("ok", false);
            out.put("needRestart", false);
            out.put("restarted", false);
            out.put("action", "uninstall");
            out.put("package", pkg);
            String err = checkIdAndPkg(id, pkg, "");
            if (err != null) {
                return fail(out, err, ui);
            }
            JSONObject mf = Frameworks.readJson(Frameworks.manifestFile(ctx, id));
            if (mf == null) {
                return fail(out, "还没安装该框架（读不到 manifest.json）", ui);
            }
            if (!"node".equals(Frameworks.strOf(mf.opt("kind")).trim().toLowerCase(Locale.US))) {
                return fail(out, "该框架不是 Node 框架，不能走 npm 插件市场", ui);
            }
            if (c == null) {
                c = new Container(ctx);
            }
            workdir = Frameworks.workdirOf(mf);
            if ("/".equals(workdir) || workdir.contains("..")) {
                return fail(out, "manifest 的 run.workdir 非法：" + workdir, ui);
            }
            String extDir = workdir + "/ext";

            wasRunning = isRunning(ctx, id);
            if (wasRunning) {
                phase(ui, "停止", "先停止 Koishi 释放内存");
                try {
                    Frameworks.stop(ctx, id, c);
                } catch (Throwable t) {
                    android.util.Log.i("botagent", "市场卸载前停止框架失败 " + t);
                }
                sleepMs(800);
            }

            if (c.ready()) {
                String npmErr = ensureNpm(ctx, id, c, workdir, ui, env);
                if (npmErr != null) {
                    out.put("warning", "npm 不可用（" + npmErr + "），改为直接删目录");
                } else {
                    ensureExtPackageJson(ctx, id);
                    phase(ui, "卸载", "npm uninstall " + pkg);
                    String cmd = npmBase(env, workdir)
                            + " uninstall --prefix " + Frameworks.shq(extDir) + " "
                            + Frameworks.shq(pkg)
                            + " --registry=" + REGISTRY + " --no-save --no-audit --no-fund"
                            + " --package-lock=false --no-update-notifier";
                    JSONObject r = runStream(ctx, id, c, cmd, UNINSTALL_TIMEOUT_SEC, workdir, ui);
                    npmLog = r.optString("log", "");
                    npmOk = r.optBoolean("ok");
                    out.put("rc", r.optInt("rc", -1));
                    if (npmLog.length() > 0) {
                        attachLog(npmLog);
                    }
                }
            } else {
                out.put("warning", "容器还没创建，改为直接删目录");
            }

            // npm 不在/失败 → 直接删 ext/node_modules/<pkg>（recon §5 的兜底）
            if (!npmOk) {
                phase(ui, "卸载", "直接删 ext/node_modules/" + pkg);
                File target = new File(new File(Frameworks.rootDir(ctx, id), "ext"),
                        "node_modules/" + pkg);
                boolean deleted = false;
                try {
                    if (target.exists()) {
                        Frameworks.deleteTree(target);
                        deleted = true;
                        out.put("removedDir", true);
                    }
                } catch (Throwable t) {
                    android.util.Log.i("botagent", "市场卸载删目录失败 " + t);
                }
                if (!deleted && findRecordItem(ctx, id, pkg) == null) {
                    restoreStart(wasRunning, ctx, id, c, ui, out);
                    out.put("log", npmLog);
                    return fail(out, "卸载失败：ext 里没有 " + pkg + " 且没有安装记录", ui);
                }
            }

            // 配置：删 plugins.extra + 安装记录 + ext/package.json 依赖
            phase(ui, "写配置", "从 plugins.extra 移除 " + pkg);
            JSONObject ar = extraApply(ctx, id, pkg, false);
            if (!ar.optBoolean("ok")) {
                out.put("log", npmLog);
                restoreStart(wasRunning, ctx, id, c, ui, out);
                return fail(out, "npm 已卸载，但写 data/arkstar.json 失败：" + ar.optString("err"), ui);
            }
            out.put("arkstar_changed", ar.optBoolean("changed"));
            boolean removedRec = false;
            try {
                removedRec = removeRecord(ctx, id, pkg);
                extDepRemove(ctx, id, pkg);
            } catch (Throwable t) {
                addWarning(out, "安装记录删除失败：" + t);
            }
            out.put("removedRecord", removedRec);
            // 兜底：npm uninstall 之后目录还在就删掉（不影响别的插件）
            try {
                File target = new File(new File(Frameworks.rootDir(ctx, id), "ext"),
                        "node_modules/" + pkg);
                if (target.exists()) {
                    Frameworks.deleteTree(target);
                    out.put("removedDir", true);
                }
            } catch (Throwable ignored) {
            }

            // 重启生效（与安装一致，调现有 stop/start 流程）
            phase(ui, "重启", "重启 Koishi 使插件卸载生效");
            started = restartKoishi(ctx, id, c, ui, out);
            out.put("restarted", started);
            out.put("needRestart", !started);
            if (!started) {
                addWarning(out, "配置已更新，但 Koishi 启动失败，需要手动重启并看 logs/run.log");
            }
            out.put("ok", true);
            out.put("log", npmLog);
            String msg = pkg + " 已卸载" + (started ? "，已重启 Koishi" : "，重启失败待手动处理");
            out.put("msg", msg);
            uiLog(ui, "[市场] " + msg);
            return out;
        } catch (Throwable t) {
            restoreStart(wasRunning && !started, ctx, id, c, ui, out);
            return fail(out, "卸载异常：" + t, ui);
        }
    }

    // ---------------------------------------------------------------- npm 自举

    static final class NpmEnv {
        String node = "/opt/node24/bin/node";
        String cli = "";
        String boot = "";

        JSONObject summary() {
            JSONObject o = new JSONObject();
            try {
                o.put("node", node);
                o.put("cli", cli);
                o.put("boot", boot);
            } catch (Throwable ignored) {
            }
            return o;
        }
    }

    /**
     * 确保容器里有 npm。返回 null 成功，否则返回人话错误。
     * 顺序：容器内探测（/opt/node24 自带 npm → 旧版 ext 里的 npm 搬回去）
     *   → 宿主下载 npm tgz（缓存复用，Android 网络比容器稳）→ TarExtractor 解到
     *   rootfs/opt/node24/lib/node_modules/npm → 容器内 curl+tar 兜底。
     */
    static String ensureNpm(Context ctx, String id, Container c, String workdir,
                            MainActivity ui, NpmEnv env) {
        try {
            env.node = nodeFromManifest(ctx, id);
            String nodeRoot = nodeRootOf(env.node);
            final String nodeCli = nodeRoot + "/lib/node_modules/npm/bin/npm-cli.js";
            phase(ui, "npm", "探测容器内 npm");

            JSONObject pr = Frameworks.exec(ctx, id, npmProbeCmd(env.node, nodeCli, workdir),
                    PROBE_TIMEOUT_SEC, c, null);
            String pout = pr.optString("out", "") + "\n" + pr.optString("err", "");
            if (pout.indexOf("FW_NPM_CLI ") >= 0) {
                env.cli = lineAfter(pout, "FW_NPM_CLI ");
                env.boot = "present";
                uiLog(ui, "[市场] 容器里已有 npm：" + env.cli);
                return null;
            }
            if (pout.indexOf("FW_NPM_NONODE") >= 0) {
                return "容器里没有 Node（" + env.node + "），先把 Koishi 框架装好再装插件";
            }
            if (pout.indexOf("FW_NPM_EXT ") >= 0) {
                // 早期版本可能把 npm 装在 ext/node_modules：搬到 node24，避免被
                // 「npm install --prefix ext」当成 extraneous 剪掉
                phase(ui, "npm", "把 ext 里的 npm 搬到 /opt/node24");
                try {
                    File src = new File(new File(Frameworks.rootDir(ctx, id), "ext"),
                            "node_modules/npm");
                    File dst = new File(new File(c.dir(),
                            nodeRoot.replaceFirst("^/", "") + "/lib/node_modules"), "npm");
                    Frameworks.deleteTree(dst);
                    Frameworks.copyTree(src, dst);
                    Frameworks.deleteTree(src);
                } catch (Throwable t) {
                    return "迁移 ext 里的 npm 失败：" + t;
                }
                JSONObject pr2 = Frameworks.exec(ctx, id,
                        npmProbeCmd(env.node, nodeCli, workdir), PROBE_TIMEOUT_SEC, c, null);
                String pout2 = pr2.optString("out", "");
                if (pout2.indexOf("FW_NPM_CLI ") >= 0) {
                    env.cli = lineAfter(pout2, "FW_NPM_CLI ");
                    env.boot = "moved";
                    return null;
                }
                return "npm 迁移后探测失败";
            }

            // 宿主下载（带缓存）→ Java 解压拷贝
            phase(ui, "npm", "下载 npm " + NPM_VERSION + " 自举包（约 3MB）");
            File tgz = downloadNpm(ctx, ui);
            if (tgz != null) {
                String exErr = installNpmHost(ctx, c, nodeRoot, tgz, ui);
                if (exErr == null) {
                    JSONObject pr2 = Frameworks.exec(ctx, id,
                            npmProbeCmd(env.node, nodeCli, workdir), PROBE_TIMEOUT_SEC, c, null);
                    String pout2 = pr2.optString("out", "");
                    if (pout2.indexOf("FW_NPM_CLI ") >= 0) {
                        env.cli = lineAfter(pout2, "FW_NPM_CLI ");
                        env.boot = "host-download";
                        uiLog(ui, "[市场] npm 自举完成：" + env.cli);
                        return null;
                    }
                    uiLog(ui, "[市场] 宿主解压后探测失败，改走容器内下载：" + pout2);
                } else {
                    uiLog(ui, "[市场] 宿主解压 npm 失败（" + exErr + "），改走容器内下载");
                }
            }

            // 容器内 curl/wget + tar 兜底
            phase(ui, "npm", "容器内下载并解压 npm（兜底）");
            String bootCmd = npmCurlBootstrapCmd(nodeRoot);
            JSONObject br = Frameworks.exec(ctx, id, bootCmd,
                    INSTALL_TIMEOUT_SEC, c, ui);
            String bout = br.optString("out", "") + "\n" + br.optString("err", "");
            JSONObject pr3 = Frameworks.exec(ctx, id,
                    npmProbeCmd(env.node, nodeCli, workdir), PROBE_TIMEOUT_SEC, c, null);
            String pout3 = pr3.optString("out", "");
            if (pout3.indexOf("FW_NPM_CLI ") >= 0) {
                env.cli = lineAfter(pout3, "FW_NPM_CLI ");
                env.boot = "container-download";
                uiLog(ui, "[市场] npm 自举完成（容器内下载）：" + env.cli);
                return null;
            }
            return "npm 自举失败：宿主和容器内都没能装上 npm。" + Frameworks.clip(bout, 600);
        } catch (Throwable t) {
            return "npm 自举异常：" + t;
        }
    }

    /** 从 manifest 的 run.cmd 里找 node 绝对路径；找不到用 /opt/node24/bin/node。 */
    static String nodeFromManifest(Context ctx, String id) {
        try {
            JSONObject mf = Frameworks.readJson(Frameworks.manifestFile(ctx, id));
            if (mf == null) {
                return "/opt/node24/bin/node";
            }
            JSONObject run = mf.optJSONObject("run");
            String cmd = run == null ? "" : Frameworks.strOf(run.opt("cmd")).trim();
            if (cmd.length() > 0) {
                String[] toks = cmd.split("\\s+");
                for (int i = 0; i < toks.length; i++) {
                    String t = toks[i].replace("\"", "").replace("'", "");
                    if (t.startsWith("/") && (t.endsWith("/node") || t.endsWith("/node.exe"))) {
                        return t;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return "/opt/node24/bin/node";
    }

    /** /opt/node24/bin/node -> /opt/node24；无法识别时用 /opt/node24。 */
    static String nodeRootOf(String node) {
        if (node == null || node.length() == 0) {
            return "/opt/node24";
        }
        int i = node.lastIndexOf("/bin/");
        if (i > 0) {
            return node.substring(0, i);
        }
        return "/opt/node24";
    }

    /** 容器内探测脚本：输出 FW_NPM_CLI <path> / FW_NPM_EXT <path> / FW_NPM_NONODE / FW_NPM_MISS。 */
    static String npmProbeCmd(String node, String nodeCli, String workdir) {
        return "NODE=" + Frameworks.shq(node) + "; CLI=" + Frameworks.shq(nodeCli) + "; "
                + "if [ ! -x \"$NODE\" ]; then echo FW_NPM_NONODE; exit 0; fi; "
                + "if [ -f \"$CLI\" ]; then echo \"FW_NPM_CLI $CLI\"; exit 0; fi; "
                + "EXTCLI=" + Frameworks.shq(workdir + "/ext/node_modules/npm/bin/npm-cli.js") + "; "
                + "if [ -f \"$EXTCLI\" ]; then echo \"FW_NPM_EXT $EXTCLI\"; exit 0; fi; "
                + "echo FW_NPM_MISS";
    }

    /** npm 调用前缀：PATH 加 node 目录、HOME 落框架 workdir（可写）、限堆。 */
    static String npmBase(NpmEnv env, String workdir) {
        String nodeDir = "/opt/node24/bin";
        try {
            int i = env.node.lastIndexOf('/');
            if (i > 0) {
                nodeDir = env.node.substring(0, i);
            }
        } catch (Throwable ignored) {
        }
        String home = workdir == null || workdir.length() == 0 ? "/opt/koishi" : workdir;
        return "export PATH=" + Frameworks.shq(nodeDir) + ":\"$PATH\"; "
                + "export HOME=" + Frameworks.shq(home) + "; "
                + "export NODE_OPTIONS=\"--max-old-space-size=" + NPM_HEAP_MB + "\"; "
                + Frameworks.shq(env.node) + " " + Frameworks.shq(env.cli) + " ";
    }

    /** 宿主下载 npm tgz（缓存 files/npm/npm-11.21.3.tgz）。返回文件或 null。 */
    static File downloadNpm(Context ctx, MainActivity ui) {
        try {
            File dir = new File(ctx.getFilesDir(), "npm");
            if (!dir.isDirectory() && !dir.mkdirs() && !dir.isDirectory()) {
                return null;
            }
            File tgz = new File(dir, "npm-" + NPM_VERSION + ".tgz");
            if (tgz.isFile() && tgz.length() > 1024 * 1024) {
                return tgz;
            }
            for (int i = 0; i < NPM_URLS.length; i++) {
                String url = NPM_URLS[i];
                File part = new File(dir, ".npm-part.tgz");
                try {
                    if (part.exists()) {
                        part.delete();
                    }
                } catch (Throwable ignored) {
                }
                String err = httpDownload(url, part, ui);
                if (err == null && part.length() > 1024 * 1024) {
                    try {
                        if (part.renameTo(tgz)) {
                            uiLog(ui, "[市场] npm 自举包已缓存 "
                                    + (tgz.length() / 1048576) + " MB（源 " + (i + 1) + "/3）");
                            return tgz;
                        }
                    } catch (Throwable ignored) {
                    }
                }
                try {
                    part.delete();
                } catch (Throwable ignored) {
                }
                uiLog(ui, "[市场] npm 下载失败（源 " + (i + 1) + "/3）："
                        + (err == null ? "文件过小" : err));
            }
            return null;
        } catch (Throwable t) {
            return null;
        }
    }

    /** 极简 HTTP 下载（只 https，跟随重定向，超时 20s/60s）。成功返回 null。 */
    static String httpDownload(String url, File dst, MainActivity ui) {
        HttpURLConnection conn = null;
        InputStream in = null;
        FileOutputStream out = null;
        try {
            conn = (HttpURLConnection) new URL(url).openConnection();
            conn.setConnectTimeout(20000);
            conn.setReadTimeout(60000);
            conn.setInstanceFollowRedirects(true);
            conn.setRequestProperty("User-Agent", "Arkstar-Framework-Market");
            int code = conn.getResponseCode();
            if (code != 200) {
                return "HTTP " + code;
            }
            in = conn.getInputStream();
            out = new FileOutputStream(dst);
            byte[] buf = new byte[1 << 16];
            int n;
            long got = 0;
            long last = 0;
            while ((n = in.read(buf)) > 0) {
                out.write(buf, 0, n);
                got += n;
                long now = System.currentTimeMillis();
                if (ui != null && now - last > 2000) {
                    last = now;
                    ui.uiLog("[市场] 下载 npm " + (got / 1048576) + " MB…");
                }
            }
            out.flush();
            out.close();
            out = null;
            in.close();
            in = null;
            return null;
        } catch (Throwable t) {
            return "下载失败：" + t;
        } finally {
            try {
                if (out != null) {
                    out.close();
                }
            } catch (Throwable ignored) {
            }
            try {
                if (in != null) {
                    in.close();
                }
            } catch (Throwable ignored) {
            }
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    /**
     * 把 npm tgz 解到 rootfs 的 /opt/node24/lib/node_modules/npm。
     * 返回 null 成功；否则人话错误。用 TarExtractor（Android toybox tar 不可靠）。
     */
    static String installNpmHost(Context ctx, Container c, String nodeRoot, File tgz,
                                 MainActivity ui) {
        File tmp = new File(ctx.getCacheDir(), "npmboot");
        try {
            try {
                Frameworks.deleteTree(tmp);
            } catch (Throwable ignored) {
            }
            tmp.mkdirs();
            try {
                TarExtractor.extract(tgz, tmp, null);
            } catch (Throwable t) {
                return "解压失败：" + t;
            }
            File pkgDir = findNpmDir(tmp);
            if (pkgDir == null) {
                return "解压后找不到 bin/npm-cli.js";
            }
            File dst = new File(new File(c.dir(),
                    nodeRoot.replaceFirst("^/", "") + "/lib/node_modules"), "npm");
            try {
                Frameworks.deleteTree(dst);
                Frameworks.copyTree(pkgDir, dst);
            } catch (Throwable t) {
                return "拷贝 npm 到 node 目录失败：" + t;
            }
            if (!new File(dst, "bin/npm-cli.js").isFile()) {
                return "拷贝后缺 bin/npm-cli.js";
            }
            return null;
        } finally {
            try {
                Frameworks.deleteTree(tmp);
            } catch (Throwable ignored) {
            }
        }
    }

    /** 在解压目录里找 npm 包根（兼容 package/ 前缀、平铺、多一层目录）。 */
    static File findNpmDir(File root) {
        if (root == null) {
            return null;
        }
        if (new File(root, "bin/npm-cli.js").isFile()) {
            return root;
        }
        File a = new File(root, "package");
        if (new File(a, "bin/npm-cli.js").isFile()) {
            return a;
        }
        File[] kids = root.listFiles();
        if (kids != null) {
            for (int i = 0; i < kids.length; i++) {
                File k = kids[i];
                if (!k.isDirectory()) {
                    continue;
                }
                if (new File(k, "bin/npm-cli.js").isFile()) {
                    return k;
                }
                File p = new File(k, "package");
                if (new File(p, "bin/npm-cli.js").isFile()) {
                    return p;
                }
            }
        }
        return null;
    }

    /** 容器内 curl/wget + tar 自举（宿主下载失败时兜底）。 */
    static String npmCurlBootstrapCmd(String nodeRoot) {
        StringBuilder sb = new StringBuilder();
        sb.append("rm -rf /tmp/npmboot; mkdir -p /tmp/npmboot || exit 2\n");
        sb.append("OK=0\n");
        for (int i = 0; i < NPM_URLS.length; i++) {
            sb.append("if [ \"$OK\" = 0 ]; then\n");
            sb.append("  if command -v curl >/dev/null 2>&1; then ")
              .append("curl -fL --retry 2 --retry-delay 2 --connect-timeout 20 --max-time 300 ")
              .append("-o /tmp/npmboot/npm.tgz ")
              .append(Frameworks.shq(NPM_URLS[i]))
              .append(" && OK=1; fi\n");
            sb.append("  if [ \"$OK\" = 0 ] && command -v wget >/dev/null 2>&1; then ")
              .append("wget -q -O /tmp/npmboot/npm.tgz ")
              .append(Frameworks.shq(NPM_URLS[i]))
              .append(" && OK=1; fi\n");
            sb.append("fi\n");
        }
        sb.append("[ \"$OK\" = 1 ] || { echo FW_NPM_NODL; exit 1; }\n");
        sb.append("mkdir -p /tmp/npmboot/x ")
          .append(Frameworks.shq(nodeRoot + "/lib/node_modules"))
          .append("\n");
        sb.append("rm -rf ").append(Frameworks.shq(nodeRoot + "/lib/node_modules/npm")).append("\n");
        sb.append("tar -xzf /tmp/npmboot/npm.tgz -C /tmp/npmboot/x || { echo FW_NPM_NOTAR; exit 1; }\n");
        sb.append("if [ -d /tmp/npmboot/x/package ]; then mv /tmp/npmboot/x/package ")
          .append(Frameworks.shq(nodeRoot + "/lib/node_modules/npm")).append("; else mv /tmp/npmboot/x ")
          .append(Frameworks.shq(nodeRoot + "/lib/node_modules/npm")).append("; fi\n");
        sb.append("test -f ").append(Frameworks.shq(nodeRoot + "/lib/node_modules/npm/bin/npm-cli.js"))
          .append(" && echo FW_NPM_OK\n");
        return sb.toString();
    }

    // ---------------------------------------------------------------- 配置 / 记录

    static File recordFile(Context ctx, String id) {
        return new File(Frameworks.dataDir(ctx, id), "market_" + id + ".json");
    }

    /** 安装记录里取已装条目；不存在返回 null。 */
    static JSONObject findRecordItem(Context ctx, String id, String pkg) {
        JSONArray arr = recordItems(Frameworks.readJson(recordFile(ctx, id)));
        for (int i = 0; i < arr.length(); i++) {
            JSONObject it = arr.optJSONObject(i);
            if (it == null) {
                continue;
            }
            if (pkg.equals(recordPkg(it))) {
                return it;
            }
        }
        return null;
    }

    /** 记录条目里的包名（Python 写 pkg；兼容 package/name）。 */
    static String recordPkg(JSONObject it) {
        if (it == null) {
            return "";
        }
        String p = Frameworks.strOf(it.opt("pkg")).trim();
        if (p.length() == 0) {
            p = Frameworks.strOf(it.opt("package")).trim();
        }
        if (p.length() == 0) {
            p = Frameworks.strOf(it.opt("name")).trim();
        }
        return p;
    }

    /** 兼容 Python 的 plugins[] 与本类历史可能的 items[]。 */
    static JSONArray recordItems(JSONObject root) {
        if (root == null) {
            return new JSONArray();
        }
        JSONArray a = root.optJSONArray("plugins");
        if (a == null) {
            a = root.optJSONArray("items");
        }
        return a == null ? new JSONArray() : a;
    }

    /**
     * 写安装记录（字段与 Python market_koishi.py 完全一致，同 pkg 覆盖）。
     * 记录文件坏了也照写（这是「已装」的唯一权威文件；arkstar 才是用户配置，
     * 那个坏了不能碰）。
     */
    static void writeRecord(Context ctx, String id, String pkg, String version,
                            long sizeBytes) throws Exception {
        File f = recordFile(ctx, id);
        JSONObject root = Frameworks.readJson(f);
        JSONArray old = recordItems(root);
        double ts = System.currentTimeMillis() / 1000.0;
        JSONObject item = new JSONObject();
        item.put("pkg", pkg);
        item.put("version", version == null ? "" : version);
        item.put("installed_at", isoUtc(ts));
        item.put("installed_ts", ts);
        item.put("size_bytes", sizeBytes);
        item.put("size_mb", Math.round(sizeBytes / 1048576.0 * 100.0) / 100.0);
        JSONArray next = new JSONArray();
        boolean found = false;
        for (int i = 0; i < old.length(); i++) {
            JSONObject it = old.optJSONObject(i);
            if (it == null) {
                continue;
            }
            if (pkg.equals(recordPkg(it))) {
                next.put(item);
                found = true;
            } else {
                next.put(it);
            }
        }
        if (!found) {
            next.put(item);
        }
        if (root == null) {
            root = new JSONObject();
        }
        root.put("version", 1);
        root.put("updated_at", ts);
        root.put("plugins", next);
        Frameworks.writeConfigAtomic(f, root.toString(2));
    }

    /** 删安装记录；返回是否真的删了。 */
    static boolean removeRecord(Context ctx, String id, String pkg) throws Exception {
        File f = recordFile(ctx, id);
        if (!f.isFile()) {
            return false;
        }
        JSONObject root = Frameworks.readJson(f);
        if (root == null) {
            return false;
        }
        JSONArray old = recordItems(root);
        JSONArray next = new JSONArray();
        boolean removed = false;
        for (int i = 0; i < old.length(); i++) {
            JSONObject it = old.optJSONObject(i);
            if (it == null) {
                continue;
            }
            if (pkg.equals(recordPkg(it))) {
                removed = true;
            } else {
                next.put(it);
            }
        }
        if (!removed) {
            return false;
        }
        root.put("version", 1);
        root.put("updated_at", System.currentTimeMillis() / 1000.0);
        root.put("plugins", next);
        Frameworks.writeConfigAtomic(f, root.toString(2));
        return true;
    }

    /** arkstar.json 位置：优先 console.json 声明的 config.file（通常 data/arkstar.json）。 */
    static File arkstarFile(Context ctx, String id) {
        try {
            JSONObject mf = Frameworks.readJson(Frameworks.manifestFile(ctx, id));
            JSONObject cfg = Frameworks.configBlock(ctx, id, mf);
            String rel = cfg == null ? "" : Frameworks.strOf(cfg.opt("file")).trim();
            if (rel.length() > 0) {
                return Frameworks.resolveConfigFile(ctx, id, rel);
            }
        } catch (Throwable ignored) {
        }
        return new File(Frameworks.dataDir(ctx, id), "arkstar.json");
    }

    /** plugins.extra 单项 -> 包名（兼容 string / {package|pkg|name}）。 */
    static String extraPkgName(Object entry) {
        if (entry == null || entry == JSONObject.NULL) {
            return "";
        }
        if (entry instanceof JSONObject) {
            JSONObject o = (JSONObject) entry;
            String v = Frameworks.strOf(o.opt("package")).trim();
            if (v.length() == 0) {
                v = Frameworks.strOf(o.opt("pkg")).trim();
            }
            if (v.length() == 0) {
                v = Frameworks.strOf(o.opt("name")).trim();
            }
            return v;
        }
        return Frameworks.strOf(entry).trim();
    }

    /**
     * 读-改-写 arkstar.json 的 plugins.extra（保留其它键/其它插件项）。
     * 与 Python _arkstar_apply 同样的保守策略：文件读不出来/结构不对就不写，
     * 返回结构化错误，绝不覆盖用户配置。
     */
    static JSONObject extraApply(Context ctx, String id, String pkg, boolean add) {
        JSONObject out = new JSONObject();
        try {
            out.put("ok", false);
            File f = arkstarFile(ctx, id);
            JSONObject cfg = null;
            if (f.isFile() && f.length() > 0) {
                String txt = Frameworks.readText(f).trim();
                if (txt.length() > 0) {
                    try {
                        cfg = new JSONObject(txt);
                    } catch (Throwable t) {
                        return extraErr(out, "读取 Koishi 配置失败（为避免破坏配置，未写入）：" + t);
                    }
                }
            }
            if (cfg == null) {
                cfg = new JSONObject();
            }
            JSONObject plugins;
            Object rawPlugins = cfg.opt("plugins");
            if (rawPlugins == null || rawPlugins == JSONObject.NULL) {
                plugins = new JSONObject();
            } else if (rawPlugins instanceof JSONObject) {
                plugins = (JSONObject) rawPlugins;
            } else {
                return extraErr(out, "arkstar.json 的 plugins 不是对象，未写入（避免破坏配置）");
            }
            JSONArray extra;
            Object rawExtra = plugins.opt("extra");
            if (rawExtra == null || rawExtra == JSONObject.NULL) {
                extra = new JSONArray();
            } else if (rawExtra instanceof JSONArray) {
                extra = (JSONArray) rawExtra;
            } else {
                return extraErr(out, "arkstar.json 的 plugins.extra 不是数组，未写入（避免破坏配置）");
            }
            List<Object> keep = new ArrayList<Object>();
            boolean found = false;
            boolean changed = false;
            for (int i = 0; i < extra.length(); i++) {
                Object it = extra.opt(i);
                String name = extraPkgName(it);
                if (pkg.equals(name)) {
                    found = true;
                    if (add) {
                        JSONObject e = it instanceof JSONObject
                                ? (JSONObject) it : new JSONObject();
                        e.put("package", pkg);
                        if (!e.has("config")) {
                            e.put("config", new JSONObject());
                        }
                        keep.add(e);
                    } else {
                        changed = true;
                    }
                } else {
                    keep.add(it);
                }
            }
            if (add && !found) {
                JSONObject e = new JSONObject();
                e.put("package", pkg);
                e.put("config", new JSONObject());
                keep.add(e);
                changed = true;
            }
            if (!changed) {
                out.put("ok", true);
                out.put("changed", false);
                out.put("path", f.getAbsolutePath());
                return out;
            }
            JSONArray next = new JSONArray();
            for (int i = 0; i < keep.size(); i++) {
                next.put(keep.get(i));
            }
            plugins.put("extra", next);
            cfg.put("plugins", plugins);
            Frameworks.writeConfigAtomic(f, cfg.toString(2));
            out.put("ok", true);
            out.put("changed", true);
            out.put("path", f.getAbsolutePath());
            out.put("extra", next);
            return out;
        } catch (Throwable t) {
            return extraErr(out, "写 arkstar.json 失败：" + t);
        }
    }

    // ---------------------------------------------------------------- ext 目录 / 包管理

    static File extHostDir(Context ctx, String id) {
        return new File(Frameworks.rootDir(ctx, id), "ext");
    }

    static File extPkgJson(Context ctx, String id) {
        return new File(extHostDir(ctx, id), "package.json");
    }

    /**
     * 维护 ext/package.json：npm 11 会把不在 dependencies 里的包当 extraneous
     * 剪掉（实测：先装 A 再装 B，A 直接被删）。所以把安装记录里的包都写进
     * dependencies，--no-save 不会改它，历次安装互相不丢。
     */
    static void ensureExtPackageJson(Context ctx, String id) {
        try {
            File f = extPkgJson(ctx, id);
            JSONObject pkg = Frameworks.readJson(f);
            if (pkg == null) {
                pkg = new JSONObject();
            }
            pkg.put("name", "koishi-ext");
            if (Frameworks.strOf(pkg.opt("version")).length() == 0) {
                pkg.put("version", "1.0.0");
            }
            pkg.put("private", true);
            JSONObject deps = pkg.optJSONObject("dependencies");
            if (deps == null) {
                deps = new JSONObject();
            }
            JSONArray items = recordItems(Frameworks.readJson(recordFile(ctx, id)));
            for (int i = 0; i < items.length(); i++) {
                JSONObject it = items.optJSONObject(i);
                if (it == null) {
                    continue;
                }
                String p = recordPkg(it);
                if (p.length() == 0 || deps.has(p)) {
                    continue;
                }
                String v = Frameworks.strOf(it.opt("version")).trim();
                deps.put(p, v.length() > 0 ? v : "*");
            }
            pkg.put("dependencies", deps);
            Frameworks.writeConfigAtomic(f, pkg.toString(2));
        } catch (Throwable t) {
            android.util.Log.i("botagent", "市场 ext/package.json 写入失败 " + t);
        }
    }

    static void extDepAdd(Context ctx, String id, String pkg, String version, long sizeBytes) {
        try {
            File f = extPkgJson(ctx, id);
            JSONObject j = Frameworks.readJson(f);
            if (j == null) {
                ensureExtPackageJson(ctx, id);
                j = Frameworks.readJson(f);
            }
            if (j == null) {
                return;
            }
            JSONObject deps = j.optJSONObject("dependencies");
            if (deps == null) {
                deps = new JSONObject();
            }
            deps.put(pkg, version == null || version.length() == 0 ? "*" : version);
            j.put("dependencies", deps);
            Frameworks.writeConfigAtomic(f, j.toString(2));
        } catch (Throwable t) {
            android.util.Log.i("botagent", "市场 ext/package.json 加依赖失败 " + t);
        }
    }

    static void extDepRemove(Context ctx, String id, String pkg) {
        try {
            File f = extPkgJson(ctx, id);
            JSONObject j = Frameworks.readJson(f);
            if (j == null) {
                return;
            }
            JSONObject deps = j.optJSONObject("dependencies");
            if (deps == null || !deps.has(pkg)) {
                return;
            }
            deps.remove(pkg);
            j.put("dependencies", deps);
            Frameworks.writeConfigAtomic(f, j.toString(2));
        } catch (Throwable t) {
            android.util.Log.i("botagent", "市场 ext/package.json 删依赖失败 " + t);
        }
    }

    /** ext 里实际 package.json（宿主侧读，不含容器）；没有返回 null。 */
    static JSONObject extMeta(Context ctx, String id, String pkg) {
        try {
            File f = new File(extHostDir(ctx, id), "node_modules/" + pkg + "/package.json");
            return Frameworks.readJson(f);
        } catch (Throwable t) {
            return null;
        }
    }

    /** 扫 ext/node_modules 列出实际已装包（含 scoped），返回 pkg/version/description。 */
    static JSONArray scanExt(Context ctx, String id) {
        JSONArray out = new JSONArray();
        try {
            File nm = new File(extHostDir(ctx, id), "node_modules");
            File[] kids = nm.listFiles();
            if (kids == null) {
                return out;
            }
            for (int i = 0; i < kids.length; i++) {
                File k = kids[i];
                if (!k.isDirectory()) {
                    continue;
                }
                if (k.getName().startsWith("@")) {
                    File[] subs = k.listFiles();
                    if (subs == null) {
                        continue;
                    }
                    for (int j = 0; j < subs.length; j++) {
                        if (subs[j].isDirectory()) {
                            JSONObject m = extMetaOf(subs[j]);
                            if (m != null) {
                                out.put(m);
                            }
                        }
                    }
                } else {
                    JSONObject m = extMetaOf(k);
                    if (m != null) {
                        out.put(m);
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    static JSONObject extMetaOf(File dir) {
        try {
            JSONObject pj = Frameworks.readJson(new File(dir, "package.json"));
            if (pj == null) {
                return null;
            }
            JSONObject o = new JSONObject();
            o.put("package", Frameworks.strOf(pj.opt("name")).length() > 0
                    ? Frameworks.strOf(pj.opt("name")) : dir.getName());
            o.put("version", Frameworks.strOf(pj.opt("version")));
            o.put("description", Frameworks.strOf(pj.opt("description")));
            return o;
        } catch (Throwable t) {
            return null;
        }
    }

    // ---------------------------------------------------------------- 容器执行

    /**
     * 流式执行（输出实时进 uiLog，返回 {"ok","rc","log"}）：
     * 给 npm install/uninstall 用，失败时 log 是输出尾部（截断 4000 字）。
     */
    static JSONObject runStream(Context ctx, String id, Container c, String shCmd,
                                int timeoutSec, String workdir, MainActivity ui) {
        JSONObject r = new JSONObject();
        try {
            r.put("ok", false);
            r.put("rc", -1);
            r.put("log", "");
            int sec = timeoutSec <= 0 ? 300 : Math.min(timeoutSec, 3600);
            String wrapped = "timeout " + sec + " /bin/sh -c " + Frameworks.shq(shCmd)
                    + "; __fwto=$?; echo \"[FW_RC]$__fwto\"";
            String out = c.run(new String[]{"/bin/sh", "-c", wrapped}, sec + 30, ui,
                    Frameworks.bindsFor(ctx, id, c, workdir), workdir);
            int rc = Frameworks.parseRc(out);
            boolean bad = out == null || out.indexOf("运行失败") >= 0
                    || out.indexOf("(超时)") >= 0;
            r.put("rc", rc == Integer.MIN_VALUE ? -1 : rc);
            r.put("log", Frameworks.clip(stripMarkers(out), CLIP_CHARS));
            r.put("ok", !bad && rc == 0);
            return r;
        } catch (Throwable t) {
            try {
                r.put("log", "执行失败：" + t);
            } catch (Throwable ignored) {
            }
            return r;
        }
    }

    static String stripMarkers(String s) {
        if (s == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder(s.length());
        String[] lines = s.split("\n");
        for (int i = 0; i < lines.length; i++) {
            if (lines[i].startsWith("[FW_RC]")) {
                continue;
            }
            sb.append(lines[i]).append('\n');
        }
        return sb.toString().trim();
    }

    // ---------------------------------------------------------------- 状态小工具

    static boolean isRunning(Context ctx, String id) {
        try {
            JSONObject st = Frameworks.readState(ctx, id);
            if (!"running".equals(Frameworks.normalizeStatus(st))) {
                return false;
            }
            long pid = st.optLong("pid", 0);
            return pid <= 0 || Frameworks.alive(pid);
        } catch (Throwable t) {
            return false;
        }
    }

    static void restoreStart(boolean need, Context ctx, String id, Container c,
                             MainActivity ui, JSONObject out) {
        if (!need) {
            return;
        }
        try {
            String s = Frameworks.start(ctx, id, c != null ? c : new Container(ctx), ui);
            boolean ok = s == null || s.indexOf("失败") < 0;
            if (out != null) {
                out.put("restarted", ok);
                out.put("restoreStart", s);
            }
            uiLog(ui, "[市场] 失败后恢复启动：" + s);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "市场失败后恢复启动异常 " + t);
        }
    }

    /**
     * 调现有 stop/start 流程重启 Koishi（安装/卸载后让配置生效）。
     * 返回是否启动成功；失败只记日志不抛异常。
     */
    static boolean restartKoishi(Context ctx, String id, Container c, MainActivity ui,
                                 JSONObject out) {
        try {
            try {
                Frameworks.stop(ctx, id, c != null ? c : new Container(ctx));
            } catch (Throwable t) {
                android.util.Log.i("botagent", "市场重启前停止失败 " + t);
            }
            sleepMs(600);
            String s = Frameworks.start(ctx, id, c != null ? c : new Container(ctx), ui);
            boolean ok = s == null || s.indexOf("失败") < 0;
            if (out != null) {
                out.put("startMsg", s);
            }
            uiLog(ui, "[市场] 重启 Koishi：" + s);
            return ok;
        } catch (Throwable t) {
            uiLog(ui, "[市场] 重启异常：" + t);
            return false;
        }
    }

    static void sleepMs(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    static String checkIdAndPkg(String id, String pkg, String version) {
        if (!Frameworks.safeId(id)) {
            return "无效的框架 id";
        }
        String p = pkg == null ? "" : pkg.trim();
        if (p.length() == 0) {
            return "缺 npm 包名（pkg）";
        }
        if (!p.toLowerCase(Locale.US).equals(p) || !p.matches(PKG_RE)) {
            return "包名不合法（只接受小写 npm 包名，scoped 形如 @scope/name）：" + p;
        }
        String v = version == null ? "" : version.trim();
        if (v.length() > 0 && !"latest".equals(v) && !v.matches(VER_RE)) {
            return "版本号不合法（只接受精确版本，如 4.3.0）：" + v;
        }
        return null;
    }

    static String tooLargeMsg(int maxSizeMb) {
        return "插件 installSize 约 " + maxSizeMb + "MB，超过 4GB 设备上限 " + MAX_PLUGIN_MB
                + "MB，已拒绝安装（内存不足会拖垮 Koishi/协议端）";
    }

    static JSONObject fail(JSONObject out, String msg, MainActivity ui) {
        try {
            out.put("ok", false);
            out.put("err", msg == null ? "操作失败" : msg);
            if (out.optString("log", "").length() == 0) {
                out.put("log", msg);
            }
            if (!out.has("needRestart")) {
                out.put("needRestart", false);
            }
        } catch (Throwable ignored) {
        }
        uiLog(ui, "[市场] 失败：" + msg);
        return out;
    }

    static JSONObject failJson(JSONObject out, String msg) {
        return fail(out, msg, null);
    }

    static JSONObject extraErr(JSONObject out, String msg) {
        try {
            out.put("ok", false);
            out.put("code", "bad_arkstar");
            out.put("err", msg);
        } catch (Throwable ignored) {
        }
        return out;
    }

    /** 追加 warning（多条用「；」连接，不覆盖已有）。 */
    static void addWarning(JSONObject out, String msg) {
        if (out == null || msg == null || msg.length() == 0) {
            return;
        }
        try {
            String old = out.optString("warning", "");
            out.put("warning", old.length() == 0 ? msg : old + "；" + msg);
        } catch (Throwable ignored) {
        }
    }

    /**
     * 生效前提：框架包 root/index.js 支持 data/arkstar.json 的 plugins.extra
     * 动态加载（recon §2 的 10 行补丁）。包还没带这段时，这里在框架停止状态下
     * 自动补一段 loader（备份 index.js.arkstar-bak，用 node --check 校验，
     * 失败立刻回滚），保证「装完即生效」，不依赖重新打包 fwpkg。
     * 返回 true 表示 index.js 已具备 plugins.extra 加载逻辑。
     */
    static boolean ensureExtraLoader(Context ctx, String id, Container c, String node,
                                     MainActivity ui, JSONObject out) {
        try {
            File f = new File(Frameworks.rootDir(ctx, id), "index.js");
            if (!f.isFile()) {
                addWarning(out, "找不到 root/index.js，跳过 plugins.extra 加载器检查");
                return false;
            }
            String js = Frameworks.readText(f);
            if (js.length() == 0) {
                addWarning(out, "root/index.js 是空文件，跳过 plugins.extra 加载器检查");
                return false;
            }
            if (js.indexOf("plugins.extra") >= 0 || js.indexOf("plugins?.extra") >= 0) {
                return true;      // 包已带补丁（或之前补过）
            }
            String anchor = "app.plugin(require('./arkstar-guard'), cfg.guard)";
            int at = js.indexOf(anchor);
            if (at < 0) {
                anchor = "app.plugin(require(\"./arkstar-guard\"), cfg.guard)";
                at = js.indexOf(anchor);
            }
            if (at < 0) {
                addWarning(out, "root/index.js 结构不认识（找不到 arkstar-guard 锚点），"
                        + "没有自动补 plugins.extra 加载器；插件已装好但要更新框架包后才会加载");
                return false;
            }
            String block = "  // [ARKSTAR-MARKET] 市场插件动态加载：data/arkstar.json 的 plugins.extra\n"
                    + "  const EXT_DIR = path.join(ROOT, 'ext', 'node_modules')\n"
                    + "  for (const it of (plugins.extra || [])) {\n"
                    + "    const name = typeof it === 'string' ? it : (it && (it.package || it.pkg || it.name))\n"
                    + "    if (!name) continue\n"
                    + "    const conf = (it && it.config) || {}\n"
                    + "    try { app.plugin(load(require(path.join(EXT_DIR, name))), conf); log('market plugin loaded:', name) }\n"
                    + "    catch (e) { log('market plugin load failed:', name, e.message) }\n"
                    + "  }\n\n";
            String patched = js.substring(0, at) + block + js.substring(at);
            File bak = new File(f.getParentFile(), "index.js.arkstar-bak");
            try {
                if (!bak.isFile()) {
                    Frameworks.writeText(bak, js);
                }
            } catch (Throwable ignored) {
            }
            Frameworks.writeConfigAtomic(f, patched);
            // 容器里 node --check 校验补丁；失败回滚，避免框架起不来
            String checkPath = Frameworks.workdirOf(
                    Frameworks.readJson(Frameworks.manifestFile(ctx, id))) + "/index.js";
            JSONObject chk = Frameworks.exec(ctx, id,
                    Frameworks.shq(node) + " --check " + Frameworks.shq(checkPath),
                    60, c, null);
            if (!chk.optBoolean("ok")) {
                String orig = Frameworks.readText(bak);
                if (orig.length() > 0) {
                    Frameworks.writeConfigAtomic(f, orig);
                }
                addWarning(out, "自动补 plugins.extra 加载器后 node --check 失败，已回滚"
                        + "（需要更新框架包）");
                return false;
            }
            try {
                out.put("index_js_patched", true);
            } catch (Throwable ignored) {
            }
            uiLog(ui, "[市场] 已给 root/index.js 补 plugins.extra 动态加载"
                    + "（原文件备份 index.js.arkstar-bak）");
            return true;
        } catch (Throwable t) {
            addWarning(out, "自动补 plugins.extra 加载器失败：" + t);
            return false;
        }
    }

    static void uiLog(MainActivity ui, String msg) {
        try {
            if (ui != null) {
                ui.uiLog(msg);
            }
        } catch (Throwable ignored) {
        }
    }

    /** 记阶段 + 追加到状态 log（页面轮询能看到进度）。 */
    static void phase(MainActivity ui, String p, String msg) {
        synchronized (LOCK) {
            sPhase = p == null ? "" : p;
            if (msg != null && msg.length() > 0) {
                sLog = sLog + "[" + sPhase + "] " + msg + "\n";
            }
        }
        if (msg != null && msg.length() > 0) {
            uiLog(ui, "[市场][" + p + "] " + msg);
        }
    }

    static void attachLog(String extra) {
        if (extra == null || extra.length() == 0) {
            return;
        }
        synchronized (LOCK) {
            sLog = sLog + "\n--- 输出尾部 ---\n" + extra;
            if (sLog.length() > 16000) {
                sLog = sLog.substring(sLog.length() - 16000);
            }
        }
    }

    static void beginState(String action, String id, String pkg, String version) {
        synchronized (LOCK) {
            sBusy = true;
            sDone = false;
            sOk = false;
            sNeedRestart = false;
            sRestarted = false;
            sAction = action == null ? "" : action;
            sId = id == null ? "" : id;
            sPkg = pkg == null ? "" : pkg;
            sVersion = version == null ? "" : version;
            sPhase = "排队";
            sLog = "";
            sErr = "";
            sStartedAt = System.currentTimeMillis();
            sFinishedAt = 0;
        }
    }

    static void endState(JSONObject r) {
        synchronized (LOCK) {
            sBusy = false;
            sDone = true;
            sOk = r != null && r.optBoolean("ok");
            sNeedRestart = r != null && r.optBoolean("needRestart");
            sRestarted = r != null && r.optBoolean("restarted");
            sErr = r == null ? "任务异常" : r.optString("err", "");
            if (r != null && r.optString("warning", "").length() > 0) {
                sLog = sLog + "[warning] " + r.optString("warning", "") + "\n";
            }
            sPhase = sOk ? "完成" : "失败";
            sFinishedAt = System.currentTimeMillis();
        }
    }

    static String lineAfter(String text, String marker) {
        if (text == null || marker == null) {
            return "";
        }
        int i = text.indexOf(marker);
        if (i < 0) {
            return "";
        }
        int start = i + marker.length();
        int end = text.indexOf('\n', start);
        String v = end < 0 ? text.substring(start) : text.substring(start, end);
        return v.trim();
    }

    static String isoUtc(double ts) {
        try {
            java.text.SimpleDateFormat f = new java.text.SimpleDateFormat(
                    "yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US);
            f.setTimeZone(java.util.TimeZone.getTimeZone("UTC"));
            return f.format(new java.util.Date((long) (ts * 1000.0)));
        } catch (Throwable t) {
            return "";
        }
    }
}
