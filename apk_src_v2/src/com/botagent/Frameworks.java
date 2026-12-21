package com.botagent;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * 框架包管理：安装 / 启动 / 停止 / 状态。
 *
 * 目录（全部在 App 私有目录）：
 *   files/frameworks/&lt;id&gt;/manifest.json
 *   files/frameworks/&lt;id&gt;/root/
 *   files/frameworks/&lt;id&gt;/data/
 *   files/frameworks/&lt;id&gt;/logs/run.log
 *   files/frameworks/&lt;id&gt;/.state.json
 *
 * 约定：框架的 root/ 通过 proot -b 挂到 manifest.run.workdir，
 * 所以 manifest 里写的 /opt/xxx 就是容器内路径，宿主侧不拼给容器命令。
 * 所有公开方法都不抛异常。
 */
public final class Frameworks {

    private Frameworks() {
    }

    private static final Object LOCK = new Object();
    /** 全局安装串行化：同一时刻只允许一个 install / installFromFile。 */
    private static final java.util.concurrent.atomic.AtomicReference<String> INSTALLING =
            new java.util.concurrent.atomic.AtomicReference<String>();
    /** 正在启动的框架 id，防重复点启动。 */
    private static final java.util.Set<String> STARTING =
            java.util.Collections.synchronizedSet(new java.util.HashSet<String>());
    /** 等待协议端就绪的框架 id。 */
    private static final java.util.Set<String> QUEUED =
            java.util.Collections.synchronizedSet(new java.util.HashSet<String>());
    /** 每框架崩溃后自动重试次数（最多 2 次）。 */
    private static final java.util.Map<String, Integer> CRASH_RETRY =
            java.util.Collections.synchronizedMap(new java.util.HashMap<String, Integer>());
    /** 内存中的实时启动进度：{status,phase,progress,phaseText,error,startedAt}。 */
    private static final java.util.Map<String, JSONObject> PROGRESS =
            java.util.Collections.synchronizedMap(new java.util.HashMap<String, JSONObject>());
    private static final String ASSET_DIR = "frameworks";
    private static final int PORT_SPAN = 50;

    // ---------------------------------------------------------------- 路径

    static File base(Context ctx) {
        return new File(ctx.getFilesDir(), "frameworks");
    }

    static File dir(Context ctx, String id) {
        return new File(base(ctx), id);
    }

    static File manifestFile(Context ctx, String id) {
        return new File(dir(ctx, id), "manifest.json");
    }

    static File rootDir(Context ctx, String id) {
        return new File(dir(ctx, id), "root");
    }

    static File dataDir(Context ctx, String id) {
        return new File(dir(ctx, id), "data");
    }

    static File logsDir(Context ctx, String id) {
        return new File(dir(ctx, id), "logs");
    }

    static File runLog(Context ctx, String id) {
        return new File(logsDir(ctx, id), "run.log");
    }

    static File stateFile(Context ctx, String id) {
        return new File(dir(ctx, id), ".state.json");
    }

    static File runSh(Context ctx, String id) {
        return new File(dir(ctx, id), "run.sh");
    }

    static boolean safeId(String id) {
        return id != null && id.matches("[a-z0-9_-]{1,64}");
    }

    /** 进程存活校验：PID 必须存在，且 cmdline/cwd 带框架特征；否则退化为端口监听。 */
    static long livePid(Context ctx, String id, JSONObject st) {
        long pid = st == null ? 0 : st.optLong("pid", 0);
        if (pid > 0 && alive(pid)
                && (processMatches(ctx, pid, id) || frameworkPortListening(ctx, id, st))) {
            return pid;
        }
        try {
            File pf = new File(new Container(ctx).dir(), "tmp/.fw_" + id + ".pid");
            if (pf.isFile()) {
                String s = readText(pf).trim();
                if (s.matches("\\d{1,10}")) {
                    long p = Long.parseLong(s);
                    if (p > 0 && alive(p)
                            && (processMatches(ctx, p, id)
                                || frameworkPortListening(ctx, id, st))) {
                        return p;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return 0;
    }

    /** 端口是否可连（127.0.0.1:port）；用于校正 pid 记录失真的情况。 */
    static boolean portAlive(int port) {
        if (port <= 0 || port > 65535) {
            return false;
        }
        java.net.Socket s = null;
        try {
            s = new java.net.Socket();
            s.connect(new java.net.InetSocketAddress("127.0.0.1", port), 250);
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            try {
                if (s != null) {
                    s.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    /** /proc/<pid>/cmdline 或 cwd 是否带 /opt/<id>、启动脚本、run.cmd 脚本名。 */
    static boolean processMatches(Context ctx, long pid, String id) {
        try {
            String cmd = readText(new File("/proc/" + pid + "/cmdline"))
                    .replace('\0', ' ');
            String tag = "/opt/" + id;
            if (cmd.contains(tag) || cmd.contains("fw_" + id + ".sh")) {
                return true;
            }
            try {
                java.nio.file.Path cwd = java.nio.file.Files.readSymbolicLink(
                        java.nio.file.Paths.get("/proc/" + pid + "/cwd"));
                String c = cwd.toString();
                if (c.contains(tag) || c.endsWith("/" + id)) {
                    return true;
                }
            } catch (Throwable ignored) {
            }
            String script = runScriptName(ctx, id);
            return script.length() >= 3 && cmd.contains(script);
        } catch (Throwable t) {
            return false;
        }
    }

    /** manifest run.cmd 的最后一个参数（main.py/index.js/start.sh），用作进程特征。 */
    static String runScriptName(Context ctx, String id) {
        try {
            JSONObject mf = readJson(manifestFile(ctx, id));
            JSONObject run = mf == null ? null : mf.optJSONObject("run");
            String c = run == null ? "" : run.optString("cmd", "").trim();
            if (c.length() == 0) {
                return "";
            }
            String[] parts = c.split("\\s+");
            String s = parts[parts.length - 1].replace("\"", "").replace("'", "");
            if (s.indexOf('/') >= 0) {
                s = s.substring(s.lastIndexOf('/') + 1);
            }
            return s;
        } catch (Throwable t) {
            return "";
        }
    }

    /** state.port 或 manifest 第一个端口是否在 127.0.0.1 监听。 */
    static boolean frameworkPortListening(Context ctx, String id, JSONObject st) {
        int port = st == null ? 0 : st.optInt("port", 0);
        if (port <= 0) {
            try {
                JSONObject mf = readJson(manifestFile(ctx, id));
                JSONArray ports = mf == null ? null : mf.optJSONArray("ports");
                if (ports != null && ports.length() > 0) {
                    JSONObject p = ports.optJSONObject(0);
                    if (p != null) {
                        port = p.optInt("default", 0);
                    }
                }
            } catch (Throwable ignored) {
            }
        }
        if (port <= 0 || port > 65535) {
            return false;
        }
        java.net.Socket s = null;
        try {
            s = new java.net.Socket();
            s.connect(new java.net.InetSocketAddress("127.0.0.1", port), 200);
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            try {
                if (s != null) {
                    s.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    /** 刚启动 15 秒内允许 pid 尚未写回，避免误杀启动中的框架。 */
    static boolean startingGrace(JSONObject st) {
        long started = st == null ? 0 : st.optLong("startedAt", 0);
        return started > 0 && (System.currentTimeMillis() - started) < 15000L;
    }

    /** App 启动/恢复时调用：把所有 running 但进程已死的框架标回 stopped。返回修正数量。 */
    public static int reconcileAll(Context ctx) {
        int fixed = 0;
        try {
            File b = base(ctx);
            String[] names = b.list();
            if (names == null) {
                return 0;
            }
            for (String id : names) {
                try {
                    if (!safeId(id)) {
                        continue;
                    }
                    JSONObject st = readState(ctx, id);
                    if (!"running".equals(normalizeStatus(st))) {
                        continue;
                    }
                    long oldPid = st.optLong("pid", 0);
                    long live = livePid(ctx, id, st);
                    if (live > 0) {
                        boolean changed = false;
                        if (oldPid != live) {
                            st.put("pid", live);
                            changed = true;
                        }
                        // P1 审计修复：进程其实活着，但启动时端口没及时监听被误判成
                        // failed/crashed，导致 .state.json 永久卡失败。健康检查通过就回写 running。
                        String ph = st.optString("phase", "");
                        if (!"running".equals(ph) && !"installed".equals(ph)
                                && !"sleeping".equals(ph) && !"stopped".equals(ph)) {
                            JSONObject mf = readJson(manifestFile(ctx, id));
                            if (mf == null || probeHealthy(mf, st)) {
                                st.put("phase", "running");
                                st.put("phaseText", phaseText("running"));
                                st.put("progress", 100);
                                st.put("lastError", "");
                                changed = true;
                                android.util.Log.i("botagent", "FW reconcile " + id
                                        + " phase " + ph + " -> running");
                            }
                        }
                        if (changed) {
                            writeState(ctx, id, st);
                            fixed++;
                        }
                    } else if (oldPid > 0 || !startingGrace(st)) {
                        st.put("status", "stopped");
                        st.put("pid", 0);
                        st.put("startedAt", 0);
                        st.put("lastError", oldPid > 0
                                ? "进程已退出（pid " + oldPid + "）" : "进程未启动");
                        writeState(ctx, id, st);
                        fixed++;
                    }
                } catch (Throwable ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
        return fixed;
    }

    /** 清理过期安装/启动错误：已安装且无存活进程时 error/failed → stopped/installed。 */
    public static boolean clearStaleError(Context ctx, String id) {
        try {
            if (!safeId(id)) {
                return false;
            }
            JSONObject st = readState(ctx, id);
            String cur = normalizeStatus(st);
            if (!"error".equals(cur) && !"failed".equals(cur)) {
                return false;
            }
            if (livePid(ctx, id, st) > 0) {
                return false;
            }
            if (!rootDir(ctx, id).isDirectory() || !manifestFile(ctx, id).isFile()) {
                return false;
            }
            st.put("status", "stopped");
            st.put("phase", "installed");
            st.put("phaseText", "已安装");
            st.put("progress", 0);
            st.put("pid", 0);
            st.put("startedAt", 0);
            st.put("lastError", "");
            writeState(ctx, id, st);
            synchronized (PROGRESS) {
                PROGRESS.remove(id);
            }
            android.util.Log.i("botagent", "FW clear stale error " + id);
            return true;
        } catch (Throwable t) {
            return false;
        }
    }

    // ---------------------------------------------------------------- 列表

    /** 扫 files/frameworks/&lt;id&gt;/manifest.json。 */
    public static JSONArray list(Context ctx) {
        JSONArray out = new JSONArray();
        try {
            File b = base(ctx);
            String[] names = b.list();
            if (names == null) {
                return out;
            }
            Arrays.sort(names);
            HashSet<String> seen = new HashSet<String>();
            for (String id : names) {
                try {
                    if (!safeId(id)) {
                        continue;
                    }
                    JSONObject mf = readJson(manifestFile(ctx, id));
                    if (mf == null) {
                        continue;
                    }
                    String listId = mf.optString("id", id).trim();
                    if (listId.length() == 0) {
                        listId = id;
                    }
                    if (seen.contains(listId) || seen.contains(id)) {
                        continue;
                    }
                    seen.add(listId);
                    seen.add(id);
                    JSONObject st = readState(ctx, id);
                    String status = normalizeStatus(st);
                    long pid = st.optLong("pid", 0);
                    if ("running".equals(status)) {
                        long live = livePid(ctx, id, st);
                        if (live <= 0 && (pid > 0 || !startingGrace(st))) {
                            status = "stopped";
                            st.put("status", "stopped");
                            st.put("pid", 0);
                            st.put("startedAt", 0);
                            st.put("lastError", pid > 0
                                    ? "进程已退出（pid " + pid + "）" : "进程未启动");
                            writeState(ctx, id, st);
                        }
                    }
                    if (!"running".equals(status) && IdleManager.isAsleep(ctx, id)) {
                        status = "sleeping";
                    }
                    // 容错：pid 记录失真但端口在监听（proot 子进程存活）→ 视为运行并清掉过期错误
                    if (!"running".equals(status) && !"sleeping".equals(status)) {
                        int p0 = st.optInt("port", 0);
                        if (p0 > 0 && portAlive(p0)) {
                            status = "running";
                            st.put("status", "running");
                            st.put("lastError", "");
                            writeState(ctx, id, st);
                        }
                    }
                    JSONObject o = new JSONObject();
                    o.put("id", id);
                    o.put("name", mf.optString("name", id));
                    o.put("version", mf.optString("version", ""));
                    o.put("status", status);
                    o.put("sleeping", "sleeping".equals(status));
                    o.put("lastError", st.optString("lastError", ""));
                    o.put("port", st.optInt("port", 0));
                    // 面板能力（产品规则）：AstrBot/Koishi 有 Web 面板，NoneBot2/Yunzai 没有
                    boolean panelOk = ("astrbot".equals(id) || "koishi".equals(id))
                            && "running".equals(status) && st.optInt("port", 0) > 0;
                    o.put("panel", panelOk);
                    if ("nonebot2".equals(id)) {
                        o.put("panelNote", "无面板（仅能力桥入口）");
                    } else if ("yunzai".equals(id)) {
                        o.put("panelNote", "无管理面板（仅 OneBot v11 连接）");
                    }
                    o.put("installed", true);
                    o.put("hasConfig", hasConfig(ctx, id, mf));
                    out.put(o);
                } catch (Throwable ignored) {
                    // 单个坏目录不能影响整个列表
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    // ---------------------------------------------------------------- 安装




    /** 递归复制目录（安装时把 root/ 铺到容器真实路径）。 */
    static void copyTree(java.io.File src, java.io.File dst) throws java.io.IOException {
        if (src == null || !src.exists()) {
            return;
        }
        if (src.isDirectory()) {
            dst.mkdirs();
            java.io.File[] fs = src.listFiles();
            if (fs != null) {
                for (java.io.File f : fs) {
                    copyTree(f, new java.io.File(dst, f.getName()));
                }
            }
        } else {
            dst.getParentFile().mkdirs();
            java.nio.file.Files.copy(src.toPath(), dst.toPath(),
                    java.nio.file.StandardCopyOption.REPLACE_EXISTING);
        }
    }

    /** 诊断用：把框架 root 绑到 /opt/bindprobe，看容器里是否真的挂上。 */
    public static String bindTest(android.content.Context ctx, String id, Container c) {
        StringBuilder sb = new StringBuilder();
        try {
            java.io.File root = rootDir(ctx, id);
            sb.append("host=").append(root.getAbsolutePath())
              .append(" isDir=").append(root.isDirectory())
              .append(" children=");
            java.io.File[] fs = root.listFiles();
            sb.append(fs == null ? -1 : fs.length).append("\n");
            String wd = "/opt/astrbot";
            java.util.List<String> binds = bindsFor(ctx, id, c, wd);
            sb.append("binds=").append(binds).append("\n");
            String out = c.run(new String[]{"/bin/sh", "-c",
                    "echo PWD=$(pwd); ls -ld /opt/astrbot 2>&1; "
                    + "ls /opt/astrbot 2>&1 | head -5; "
                    + "ls -l /opt/astrbot/requirements-min.txt 2>&1; "
                    + "ls -ld /opt/astrbot/data 2>&1"}, 60, null, binds);
            sb.append(out);
        } catch (Throwable t) {
            sb.append("ERR ").append(t);
        }
        return sb.toString();
    }

    /** 诊断用：框架 root 目录的条目统计（不含子目录内容）。 */
    public static org.json.JSONObject listRoot(android.content.Context ctx, String id) {
        org.json.JSONObject o = new org.json.JSONObject();
        try {
            java.io.File root = rootDir(ctx, id);
            o.put("id", id);
            o.put("path", root.getAbsolutePath());
            o.put("exists", root.isDirectory());
            java.io.File[] fs = root.listFiles();
            o.put("count", fs == null ? 0 : fs.length);
            org.json.JSONArray a = new org.json.JSONArray();
            if (fs != null) {
                int n = 0;
                for (java.io.File f : fs) {
                    if (n++ >= 20) {
                        break;
                    }
                    a.put(f.getName() + (f.isDirectory() ? "/" : ""));
                }
            }
            o.put("sample", a);
            o.put("has_requirements",
                    new java.io.File(root, "requirements-min.txt").isFile());
            o.put("wheels",
                    new java.io.File(root, "wheels").isDirectory());
        } catch (Throwable t) {
            try {
                o.put("error", String.valueOf(t));
            } catch (Throwable ignored) {
            }
        }
        return o;
    }

    /** App 启动 5 秒后调用：有 prebuilt_* 资产才起后台预装。 */
    public static void autoProvisionBuiltin(Context ctx) {
        try {
            if (ctx instanceof MainActivity) {
                PrebuiltProvision.provisionAsync((MainActivity) ctx);
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW autoProvision 失败 " + t);
        }
    }

    /** capability 模式关闭 AstrBot 的 aiocqhttp 平台；takeover 模式重新打开。 */
    static JSONObject setAstrBotPlatformEnabled(Context ctx, boolean enable,
                                                MainActivity ui, boolean force) {
        JSONObject res = new JSONObject();
        try {
            res.put("ok", false);
            res.put("enable", enable);
            res.put("reason", "");
            if (!force) {
                JSONObject st = readState(ctx, "astrbot");
                if ("running".equals(normalizeStatus(st))
                        && livePid(ctx, "astrbot", st) > 0) {
                    res.put("reason", "running");
                    logPlatform(ui, enable, res);
                    return res;
                }
            }
            File f = new File(dataDir(ctx, "astrbot"), "cmd_config.json");
            f.getParentFile().mkdirs();
            JSONObject cfg = f.isFile() ? readJson(f) : new JSONObject();
            if (cfg == null) {
                res.put("reason", "cmd_config.json 不是合法 JSON");
                logPlatform(ui, enable, res);
                return res;
            }
            Object raw = cfg.opt("platform");
            boolean found = false;
            boolean changed = false;
            if (raw instanceof JSONArray) {
                JSONArray arr = (JSONArray) raw;
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject p = arr.optJSONObject(i);
                    if (p == null || !isAiocqhttpPlatform(p, "")) {
                        continue;
                    }
                    found = true;
                    if (p.optBoolean("enable", false) != enable) {
                        p.put("enable", enable);
                        changed = true;
                    }
                }
                if (!found && enable) {
                    arr.put(minimalAstrBotPlatform(enable));
                    changed = true;
                    found = true;
                }
            } else if (raw instanceof JSONObject) {
                JSONObject po = (JSONObject) raw;
                if (looksLikePlatform(po)) {
                    if (isAiocqhttpPlatform(po, "")) {
                        found = true;
                        if (po.optBoolean("enable", false) != enable) {
                            po.put("enable", enable);
                            changed = true;
                        }
                    }
                } else {
                    Iterator<String> it = po.keys();
                    while (it.hasNext()) {
                        String key = it.next();
                        Object v = po.opt(key);
                        if (!(v instanceof JSONObject)) {
                            continue;
                        }
                        JSONObject p = (JSONObject) v;
                        if (!isAiocqhttpPlatform(p, key)) {
                            continue;
                        }
                        found = true;
                        if (p.optBoolean("enable", false) != enable) {
                            p.put("enable", enable);
                            changed = true;
                        }
                    }
                    if (!found && enable) {
                        po.put("aiocqhttp", minimalAstrBotPlatform(enable));
                        changed = true;
                        found = true;
                    }
                }
            } else {
                // 文件不存在/platform 缺失：capability 也建最小配置，避免默认 enable=true
                JSONArray arr = new JSONArray();
                arr.put(minimalAstrBotPlatform(enable));
                cfg.put("platform", arr);
                changed = true;
                found = true;
            }

            res.put("ok", true);
            res.put("changed", changed);
            res.put("found", found);
            if (!changed) {
                res.put("reason", "already=" + enable);
                logPlatform(ui, enable, res);
                return res;
            }
            if (f.isFile()) {
                File bak = new File(f.getParentFile(), f.getName() + ".bak");
                java.nio.file.Files.copy(f.toPath(), bak.toPath(),
                        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
            writeText(f, cfg.toString(2));
            res.put("reason", "written");
            logPlatform(ui, enable, res);
            return res;
        } catch (Throwable t) {
            try {
                res.put("ok", false);
                res.put("reason", "异常：" + t);
                logPlatform(ui, enable, res);
            } catch (Throwable ignored) {
            }
            return res;
        }
    }

    static boolean setAstrBotPlatformEnabled(Context ctx, boolean enable) {
        return setAstrBotPlatformEnabled(ctx, enable, null, false)
                .optBoolean("ok", false);
    }

    private static boolean looksLikePlatform(JSONObject p) {
        return p.has("enable") || p.has("type") || p.has("id")
                || p.has("ws_reverse_port") || p.has("platform_adapter_type");
    }

    private static boolean isAiocqhttpPlatform(JSONObject p, String key) {
        String id = p.optString("id", "").trim().toLowerCase();
        String type = p.optString("type", "").trim().toLowerCase();
        String k = key == null ? "" : key.trim().toLowerCase();
        return "aiocqhttp".equals(id) || "onebot11".equals(id)
                || "aiocqhttp_platform".equals(id)
                || type.contains("aiocqhttp") || k.contains("aiocqhttp");
    }

    private static JSONObject minimalAstrBotPlatform(boolean enable) throws Exception {
        JSONObject p = new JSONObject();
        p.put("id", "aiocqhttp");
        p.put("type", "aiocqhttp");
        p.put("enable", enable);
        p.put("ws_reverse_host", "0.0.0.0");
        p.put("ws_reverse_port", 6199);
        p.put("ws_reverse_token", "");
        return p;
    }

    private static void logPlatform(MainActivity ui, boolean enable, JSONObject r) {
        String msg = "FW astrbot platform aiocqhttp enable=" + enable
                + " ok=" + r.optBoolean("ok", false)
                + " reason=" + r.optString("reason", "");
        android.util.Log.i("botagent", msg);
        if (ui != null) {
            try {
                ui.uiLog(msg);
            } catch (Throwable ignored) {
            }
        }
    }

    static boolean isAstrBotPlatformEnabled(Context ctx) {
        try {
            File f = new File(dataDir(ctx, "astrbot"), "cmd_config.json");
            JSONObject cfg = f.isFile() ? readJson(f) : null;
            if (cfg == null) {
                return false;
            }
            Object raw = cfg.opt("platform");
            if (raw instanceof JSONArray) {
                JSONArray arr = (JSONArray) raw;
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject p = arr.optJSONObject(i);
                    if (p != null && isAiocqhttpPlatform(p, "")
                            && p.optBoolean("enable", false)) {
                        return true;
                    }
                }
            } else if (raw instanceof JSONObject) {
                JSONObject po = (JSONObject) raw;
                if (looksLikePlatform(po) && isAiocqhttpPlatform(po, "")
                        && po.optBoolean("enable", false)) {
                    return true;
                }
                Iterator<String> it = po.keys();
                while (it.hasNext()) {
                    String k = it.next();
                    Object v = po.opt(k);
                    if (v instanceof JSONObject
                            && isAiocqhttpPlatform((JSONObject) v, k)
                            && ((JSONObject) v).optBoolean("enable", false)) {
                        return true;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    public static String installingId() {
        String s = INSTALLING.get();
        return s == null ? "" : s;
    }

    /** PEP668：清掉 EXTERNALLY-MANAGED，避免 pip/uv 被系统策略拒绝（幂等）。 */
    static void cleanPep668(Context ctx, Container c) {
        try {
            c.run(new String[]{"/bin/sh", "-c",
                    "rm -f /usr/lib/python3.12/EXTERNALLY-MANAGED"
                    + " /usr/lib/python3.13/EXTERNALLY-MANAGED 2>/dev/null; true"},
                    20, null);
            android.util.Log.i("botagent", "PEP668 清理完成");
        } catch (Throwable ignored) {
        }
    }

    /** 启动前统一注入宿主 host/token（capability/takeover 都执行）。 */
    static void ensureFrameworkHostConfig(Context ctx, String id, MainActivity ui) {
        try {
            if ("koishi".equals(id)) {
                JSONObject ai = ensureKoishiAiPlugin(ctx);
                logBridgeConfig(ui, id, ai, "koishi");
            } else if ("nonebot2".equals(id)) {
                JSONObject ai = ensureNoneBotAiConfig(ctx);
                logBridgeConfig(ui, id, ai, "nonebot2");
            } else if ("yunzai".equals(id)) {
                JSONObject ai = ensureYunzaiAiConfig(ctx);
                logBridgeConfig(ui, id, ai, "yunzai");
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW[" + id + "] 宿主配置注入异常 " + t);
        }
    }

    private static void logBridgeConfig(MainActivity ui, String id, JSONObject r, String tag) {
        try {
            String msg = "FW[bridge] " + tag + " config host="
                    + "http://127.0.0.1:" + RuntimeManager.port
                    + " token_set=" + r.optBoolean("token_set", false)
                    + " token_len=" + r.optInt("token_len", 0)
                    + " ok=" + r.optBoolean("ok", false);
            if (!r.optBoolean("ok", false)) {
                msg += " error=" + clip(r.optString("error", ""), 200);
            }
            android.util.Log.i("botagent", msg);
            if (ui != null) {
                ui.uiLog(msg);
            }
        } catch (Throwable ignored) {
        }
    }

    static final String MODE_TAKEOVER = "takeover";
    static final String MODE_CAPABILITY = "capability";

    static File frameworkModesFile(Context ctx) {
        return new File(new File(ctx.getFilesDir(), "aibot"), "framework_modes.json");
    }

    /** 读取所有框架模式；文件缺失/损坏默认 takeover。 */
    public static JSONObject frameworkModes(Context ctx) {
        JSONObject modes = new JSONObject();
        try {
            File f = frameworkModesFile(ctx);
            JSONObject all = f.isFile() ? readJson(f) : null;
            if (all != null) {
                Iterator<String> it = all.keys();
                while (it.hasNext()) {
                    String k = it.next();
                    String v = all.optString(k, "");
                    if (safeId(k) && (MODE_TAKEOVER.equals(v) || MODE_CAPABILITY.equals(v))) {
                        modes.put(k, v);
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return modes;
    }

    public static String frameworkMode(Context ctx, String id) {
        try {
            return frameworkModes(ctx).optString(id, MODE_TAKEOVER);
        } catch (Throwable t) {
            return MODE_TAKEOVER;
        }
    }

    /**
     * 运行时「生效」的框架模式：内置机器人接管时一律 capability（不接 OneBot、关平台），
     * 避免框架和内置机器人抢消息；框架接管时用单框架配置（默认 takeover）。
     * 模式切换后由 ModeSwitchManager 停/起框架来应用这个变化。
     */
    static String effectiveMode(Context ctx, String id) {
        if (RuntimeManager.builtinEnabled(ctx)) {
            return MODE_CAPABILITY;
        }
        return frameworkMode(ctx, id);
    }

    /** 设置单框架模式；运行中只写配置，是否需要重启由调用方（MainActivity）决定。 */
    public static JSONObject frameworkModeSet(Context ctx, String id, String mode) {
        JSONObject res = new JSONObject();
        try {
            res.put("ok", false);
            res.put("changed", false);
            res.put("error", "");
            if (!safeId(id)) {
                res.put("error", "无效的框架 id");
                return res;
            }
            if (!MODE_TAKEOVER.equals(mode) && !MODE_CAPABILITY.equals(mode)) {
                res.put("error", "mode 只能是 takeover 或 capability");
                return res;
            }
            File f = frameworkModesFile(ctx);
            f.getParentFile().mkdirs();
            JSONObject all = f.isFile() ? readJson(f) : new JSONObject();
            if (all == null) {
                all = new JSONObject();
            }
            String old = all.optString(id, MODE_TAKEOVER);
            res.put("previous", old);
            all.put(id, mode);
            if (!mode.equals(old) || !f.isFile()) {
                File tmp = new File(f.getParentFile(), f.getName() + ".tmp");
                writeText(tmp, all.toString(2));
                if (!tmp.renameTo(f)) {
                    writeText(f, all.toString(2));
                    tmp.delete();
                }
                res.put("changed", true);
            }
            JSONObject st = readState(ctx, id);
            boolean running = "running".equals(normalizeStatus(st))
                    && livePid(ctx, id, st) > 0;
            res.put("running", running);
            if (running) {
                res.put("needRestart", true);
                res.put("message", "已保存，需重启框架生效");
            }
            res.put("ok", true);
            return res;
        } catch (Throwable t) {
            try {
                res.put("ok", false);
                res.put("error", "保存模式失败：" + t);
            } catch (Throwable ignored) {
            }
            return res;
        }
    }

    /** 是否有框架正在 start 过程中（预装用来让路）。 */
    static boolean anyStarting() {
        return !STARTING.isEmpty();
    }

    static String phaseText(String phase) {
        if ("queued".equals(phase) || "waiting-protocol".equals(phase)) {
            return "等待 QQ 登录/协议端就绪";
        }
        if ("spawning".equals(phase)) {
            return "正在启动进程";
        }
        if ("waiting-port".equals(phase)) {
            return "等待健康端口";
        }
        if ("health".equals(phase)) {
            return "健康检查中";
        }
        if ("running".equals(phase)) {
            return "运行中";
        }
        if ("installed".equals(phase)) {
            return "已安装";
        }
        if ("sleeping".equals(phase)) {
            return "已休眠（调用自动唤醒）";
        }
        if ("crashed".equals(phase)) {
            return "已崩溃";
        }
        if ("failed".equals(phase)) {
            return "启动失败";
        }
        return "已停止";
    }

    /** 更新内存进度并同步 state 文件字段。 */
    static void setPhase(Context ctx, String id, String status, String phase,
                         int progress, String error) {
        try {
            JSONObject p;
            synchronized (PROGRESS) {
                p = PROGRESS.get(id);
                if (p == null) {
                    p = new JSONObject();
                    p.put("startedAt", System.currentTimeMillis());
                    PROGRESS.put(id, p);
                }
                p.put("status", status == null ? "" : status);
                p.put("phase", phase == null ? "" : phase);
                p.put("progress", Math.max(0, Math.min(100, progress)));
                p.put("phaseText", phaseText(phase));
                p.put("error", error == null ? "" : clip(error, 200));
            }
            if (ctx != null) {
                JSONObject st = readState(ctx, id);
                String stStatus = status == null ? "stopped" : status;
                // 内部进程状态仍用 running，进度对外用 starting，避免 Runner/看门狗判定断裂
                if ("starting".equals(stStatus)) {
                    stStatus = "running";
                } else if ("queued".equals(stStatus)) {
                    stStatus = "waiting-protocol";
                }
                if ("running".equals(stStatus) && "running".equals(st.optString("status", ""))) {
                    stStatus = "running";
                }
                st.put("status", stStatus);
                st.put("phase", phase == null ? "" : phase);
                st.put("progress", Math.max(0, Math.min(100, progress)));
                st.put("phaseText", phaseText(phase));
                if (error != null && error.length() > 0) {
                    st.put("lastError", clip(error, 200));
                }
                writeState(ctx, id, st);
            }
            android.util.Log.i("botagent", "FW[start:" + id + "] phase="
                    + phase + " progress=" + progress
                    + (error != null && error.length() > 0 ? " error=" + clip(error, 120) : ""));
        } catch (Throwable ignored) {
        }
    }

    static JSONObject progressSnapshot(Context ctx, String id, JSONObject state) {
        try {
            JSONObject p;
            synchronized (PROGRESS) {
                p = PROGRESS.get(id);
            }
            if (p != null) {
                JSONObject o = new JSONObject();
                o.put("status", p.optString("status", "starting"));
                o.put("phase", p.optString("phase", "spawning"));
                o.put("phaseText", p.optString("phaseText", phaseText(p.optString("phase"))));
                o.put("progress", p.optInt("progress", 0));
                long at = p.optLong("startedAt", 0);
                o.put("elapsedMs", at > 0 ? Math.max(0, System.currentTimeMillis() - at) : 0L);
                o.put("error", p.optString("error", ""));
                return o;
            }
            // 无内存进度：按 state 给保守值
            String status = normalizeStatus(state);
            String statePhase = state.optString("phase", "");
            JSONObject o = new JSONObject();
            if ("installed".equals(statePhase) && "stopped".equals(status)) {
                o.put("phase", "installed");
                o.put("progress", 0);
                o.put("status", "stopped");
            } else if ("running".equals(status)) {
                o.put("phase", "running");
                o.put("progress", 100);
                o.put("status", "running");
            } else if ("waiting-protocol".equals(status)) {
                o.put("phase", "waiting-protocol");
                o.put("progress", 10);
                o.put("status", "queued");
            } else if ("crashed".equals(status)) {
                o.put("phase", "crashed");
                o.put("progress", 0);
                o.put("status", "crashed");
            } else if ("sleeping".equals(status)) {
                o.put("phase", "sleeping");
                o.put("progress", 0);
                o.put("status", "sleeping");
            } else if ("error".equals(status)) {
                o.put("phase", "failed");
                o.put("progress", 0);
                o.put("status", "failed");
            } else {
                o.put("phase", "stopped");
                o.put("progress", 0);
                o.put("status", "stopped");
            }
            o.put("phaseText", phaseText(o.optString("phase")));
            o.put("elapsedMs", 0L);
            o.put("error", state.optString("lastError", ""));
            return o;
        } catch (Throwable t) {
            return new JSONObject();
        }
    }

    // ---------- 安装进度（给 frameworkImportState 桥 / uiLog 用） ----------
    private static final Object IMPORT_LOCK = new Object();
    private static volatile boolean IMP_BUSY = false;
    private static volatile String IMP_ID = "";
    private static volatile String IMP_PHASE = "idle";
    private static volatile String IMP_LOG = "";
    private static volatile long IMP_START = 0L;
    private static volatile long IMP_ELAPSED = 0L;

    static void importBegin(String id) {
        synchronized (IMPORT_LOCK) {
            IMP_BUSY = true;
            IMP_ID = id;
            IMP_PHASE = "prepare";
            IMP_LOG = "开始安装 " + id;
            IMP_START = System.currentTimeMillis();
            IMP_ELAPSED = 0L;
        }
    }

    static void importPhase(MainActivity ui, String id, String phase) {
        String line;
        synchronized (IMPORT_LOCK) {
            if (!id.equals(IMP_ID)) {
                return;
            }
            IMP_PHASE = phase;
            IMP_ELAPSED = System.currentTimeMillis() - IMP_START;
            line = phase + "（" + (IMP_ELAPSED / 1000L) + "s）";
            IMP_LOG = line;
        }
        android.util.Log.i("botagent", "FW[install:" + id + "] " + line);
        if (ui != null) {
            try {
                ui.uiLog("FW[install:" + id + "] " + line);
            } catch (Throwable ignored) {
            }
        }
    }

    static void importNote(MainActivity ui, String id, String note) {
        synchronized (IMPORT_LOCK) {
            if (!id.equals(IMP_ID)) {
                return;
            }
            IMP_ELAPSED = System.currentTimeMillis() - IMP_START;
            IMP_LOG = note + "（" + (IMP_ELAPSED / 1000L) + "s）";
        }
        if (ui != null) {
            try {
                ui.uiLog("FW[install:" + id + "] " + note);
            } catch (Throwable ignored) {
            }
        }
    }

    static void importFinish(String id, String result) {
        synchronized (IMPORT_LOCK) {
            if (!id.equals(IMP_ID)) {
                return;
            }
            IMP_BUSY = false;
            IMP_ELAPSED = IMP_START > 0 ? System.currentTimeMillis() - IMP_START : 0L;
            boolean ok = result != null && result.startsWith("安装完成");
            IMP_PHASE = ok ? "done" : "error";
            String r = result == null ? "未知错误" : result;
            if (r.length() > 300) {
                r = r.substring(r.length() - 300);
            }
            IMP_LOG = r;
        }
    }

    /** {"busy","id","phase","elapsedMs","log"}；给控制台轮询。 */
    public static JSONObject importState() {
        JSONObject o = new JSONObject();
        try {
            synchronized (IMPORT_LOCK) {
                o.put("busy", IMP_BUSY);
                o.put("id", IMP_ID);
                o.put("phase", IMP_PHASE);
                o.put("elapsedMs", IMP_BUSY && IMP_START > 0
                        ? System.currentTimeMillis() - IMP_START : IMP_ELAPSED);
                o.put("log", IMP_LOG);
            }
        } catch (Throwable ignored) {
        }
        return o;
    }

    /** 从 APK assets 安装：只负责把包复制到 cache，再走统一的 installPackage。 */
    public static String install(Context ctx, String id, Container c) {
        return install(ctx, id, c, null);
    }

    /** 同上，但把每一步的容器输出写进界面日志（排障用）。 */
    public static String install(Context ctx, String id, Container c,
                                 MainActivity ui) {
        if (!safeId(id)) {
            return "安装失败：无效的框架 id";
        }
        if (!INSTALLING.compareAndSet(null, id)) {
            return "正在安装 " + INSTALLING.get() + "，请稍候";
        }
        importBegin(id);
        String ret = null;
        try {
            ret = installAssets(ctx, id, c, ui);
            return ret;
        } finally {
            importFinish(id, ret);
            INSTALLING.set(null);
        }
    }

    /** 安装串行化后的内部实现（调用者已持有 INSTALLING）。 */
    private static String installAssets(Context ctx, String id, Container c,
                                        MainActivity ui) {
        File tmp = null;
        try {
            if (!safeId(id)) {
                return "安装失败：无效的框架 id";
            }
            tmp = new File(ctx.getCacheDir(), "fw_" + id + ".tar.gz");
            tmp.delete();
            JSONObject pre = null;
            byte[] ab = assetBytes(ctx, id + ".manifest.json");
            if (ab == null) {
                ab = assetBytes(ctx, ASSET_DIR + "/" + id + ".manifest.json");
            }
            if (ab != null) {
                pre = new JSONObject(new String(ab, StandardCharsets.UTF_8));
            }
            // 新打包：assets 根平铺 <id>.fwpkg；旧包仍在 assets/frameworks/ 下，两个都兼容
            String[] pkgNames = {id + ".fwpkg", id + ".tar.gz", id + ".tar", id + ".zip"};
            boolean hasPkg = false;
            String usedName = "";
            for (String pn : pkgNames) {
                if (copyAssetTo(ctx, pn, tmp)) {
                    hasPkg = true;
                    usedName = pn;
                    break;
                }
                if (copyAssetTo(ctx, ASSET_DIR + "/" + pn, tmp)) {
                    hasPkg = true;
                    usedName = ASSET_DIR + "/" + pn;
                    break;
                }
            }
            if (hasPkg) {
                android.util.Log.i("botagent", "FW 使用安装包 " + usedName);
            }
            if (!hasPkg) {
                tmp.delete();
                String err = "缺少安装包 assets/" + id + ".fwpkg 或 assets/"
                        + ASSET_DIR + "/" + id + ".fwpkg（把真实框架包放进去再装）";
                setErrorState(ctx, id, err);
                return "安装失败：" + err;
            }
            return installPackage(ctx, id, tmp, c, ui, pre);
        } catch (Throwable t) {
            try {
                setErrorState(ctx, id, "安装异常：" + t);
            } catch (Throwable ignored) {
            }
            return "安装失败：" + t;
        } finally {
            if (tmp != null) {
                tmp.delete();
            }
        }
    }

    /** 从外部 .fwpkg 安装（目录扫描 / SAF 复制后的文件）；不删除 pkg。 */
    public static String installFromFile(Context ctx, String id, File pkg,
                                         Container c, MainActivity ui) {
        if (!safeId(id)) {
            return "安装失败：无效的框架 id";
        }
        if (!INSTALLING.compareAndSet(null, id)) {
            return "正在安装 " + INSTALLING.get() + "，请稍候";
        }
        importBegin(id);
        String ret = null;
        try {
            ret = installFromFileInternal(ctx, id, pkg, c, ui);
            return ret;
        } finally {
            importFinish(id, ret);
            INSTALLING.set(null);
        }
    }

    /** 外部包导入的内部实现（调用者已持有 INSTALLING）。 */
    private static String installFromFileInternal(Context ctx, String id, File pkg,
                                                  Container c, MainActivity ui) {
        try {
            if (!safeId(id)) {
                return "安装失败：无效的框架 id";
            }
            if (pkg == null || !pkg.isFile() || pkg.length() <= 0) {
                return "安装失败：文件不存在或为空";
            }
            JSONObject mf = packageManifest(pkg);
            if (mf == null) {
                String err = "安装包缺少 manifest.json";
                setErrorState(ctx, id, err);
                return "安装失败：" + err;
            }
            String pid = mf.optString("id", "").trim();
            if (pid.length() > 0 && !pid.equals(id)) {
                String err = "包内 id（" + pid + "）与请求的 id（" + id + "）不一致";
                setErrorState(ctx, id, err);
                return "安装失败：" + err;
            }
            android.util.Log.i("botagent", "FW[import:" + id + "] pkg=" + pkg.getAbsolutePath()
                    + " size=" + pkg.length());
            return installPackage(ctx, id, pkg, c, ui, null);
        } catch (Throwable t) {
            try {
                setErrorState(ctx, id, "导入异常：" + t);
            } catch (Throwable ignored) {
            }
            return "安装失败：" + t;
        }
    }

    /** 只读 fwpkg 根目录的 manifest.json（不解整包）；供扫描/导入复用。 */
    static JSONObject packageManifest(File pkg) {
        try {
            byte[] b = TarExtractor.readEntry(pkg, "manifest.json");
            if (b == null || b.length == 0) {
                return null;
            }
            return new JSONObject(new String(b, StandardCharsets.UTF_8));
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW 读包内 manifest 失败 " + pkg + " : " + t);
            return null;
        }
    }

    /**
     * 扫描多个目录并合并：
     *   1) config.json 的 import.dir（配置了优先）
     *   2) getExternalFilesDir("import")（App 私有外部目录，Android 11+ 一定能读）
     *   3) Download/Arkstar（能读就列，读不到跳过）
     * items 里的 source 标记来源：config / private / download。
     */
    public static JSONObject scanImportDir(Context ctx) {
        JSONObject out = new JSONObject();
        JSONArray items = new JSONArray();
        try {
            out.put("ok", true);
            out.put("items", items);

            File cfg = configImportDir(ctx);
            File priv = null;
            try {
                priv = ctx.getExternalFilesDir("import");
            } catch (Throwable ignored) {
            }
            File dl = new File(
                    android.os.Environment.getExternalStoragePublicDirectory(
                            android.os.Environment.DIRECTORY_DOWNLOADS),
                    "Arkstar");

            List<File> dirs = new ArrayList<File>();
            List<String> sources = new ArrayList<String>();
            if (cfg != null) {
                dirs.add(cfg);
                sources.add("config");
            }
            if (priv != null) {
                dirs.add(priv);
                sources.add("private");
            }
            dirs.add(dl);
            sources.add("download");

            File primary = priv != null ? priv : (cfg != null ? cfg : dl);
            out.put("dir", primary.getAbsolutePath());
            JSONArray dirList = new JSONArray();
            for (File d : dirs) {
                dirList.put(d.getAbsolutePath());
            }
            out.put("dirs", dirList);

            // 4) APK 内置包：优先 assets 根平铺（<id>.fwpkg），兼容旧 assets/frameworks/。
            //    部分 ROM 的 list("frameworks") 不可见，根 list("") 或固定 id 探测兜底。
            try {
                java.util.ArrayList<String[]> builtin = new java.util.ArrayList<String[]>();
                HashSet<String> seenBuiltin = new HashSet<String>();

                String[] rootNames = null;
                try {
                    rootNames = ctx.getAssets().list("");
                } catch (Throwable t) {
                    android.util.Log.i("botagent", "FW assets.list(root) 失败 " + t);
                }
                if (rootNames != null) {
                    Arrays.sort(rootNames);
                    for (String n : rootNames) {
                        if (n == null || !n.toLowerCase().endsWith(".fwpkg")) {
                            continue;
                        }
                        String id = n.substring(0, n.length() - ".fwpkg".length());
                        if ("demo".equalsIgnoreCase(id) || !safeId(id)) {
                            continue;
                        }
                        if (seenBuiltin.add(id)) {
                            builtin.add(new String[]{id, n});
                        }
                    }
                }

                // 旧路径：assets/frameworks/<id>.fwpkg
                if (builtin.isEmpty()) {
                    String[] oldNames = null;
                    try {
                        oldNames = ctx.getAssets().list("frameworks");
                    } catch (Throwable ignored) {
                    }
                    if (oldNames != null) {
                        Arrays.sort(oldNames);
                        for (String n : oldNames) {
                            if (n == null || !n.toLowerCase().endsWith(".fwpkg")) {
                                continue;
                            }
                            String id = n.substring(0, n.length() - ".fwpkg".length());
                            if ("demo".equalsIgnoreCase(id) || !safeId(id)) {
                                continue;
                            }
                            if (seenBuiltin.add(id)) {
                                builtin.add(new String[]{id, "frameworks/" + n});
                            }
                        }
                    }
                }

                // list 全失败时按打包约定候选探测（根 + 旧路径）
                if (builtin.isEmpty()) {
                    String[] candidates = {"astrbot", "nonebot2", "koishi", "yunzai"};
                    for (String id : candidates) {
                        String p = id + ".fwpkg";
                        if (!assetExists(ctx, p)) {
                            p = "frameworks/" + id + ".fwpkg";
                        }
                        if (assetExists(ctx, p) && seenBuiltin.add(id)) {
                            builtin.add(new String[]{id, p});
                        }
                    }
                }

                if (builtin.isEmpty()) {
                    out.put("builtinError", "assets 根/旧 frameworks 目录都没有可用 .fwpkg");
                }
                for (String[] pair : builtin) {
                    String id = pair[0];
                    String pkgPath = pair[1];
                    JSONObject mf = null;
                    try {
                        byte[] mb = assetBytes(ctx, id + ".manifest.json");
                        if (mb == null) {
                            mb = assetBytes(ctx, ASSET_DIR + "/" + id + ".manifest.json");
                        }
                        if (mb != null && mb.length > 0) {
                            mf = new JSONObject(new String(mb, StandardCharsets.UTF_8));
                        }
                    } catch (Throwable ignored) {
                    }
                    JSONObject o = new JSONObject();
                    o.put("path", "builtin:" + id);
                    o.put("file", "builtin:" + id);
                    o.put("filename", pkgPath.substring(pkgPath.lastIndexOf('/') + 1));
                    o.put("id", id);
                    o.put("name", mf == null ? id : mf.optString("name", id));
                    o.put("version", mf == null ? "" : mf.optString("version", ""));
                    o.put("size", assetLength(ctx, pkgPath));
                    o.put("source", "builtin");
                    items.put(o);
                }
            } catch (Throwable t) {
                android.util.Log.i("botagent", "FW 扫描内置包失败 " + t);
            }

            HashSet<String> seenFiles = new HashSet<String>();
            HashSet<String> seenDirs = new HashSet<String>();
            for (int i = 0; i < dirs.size(); i++) {
                File dir = dirs.get(i);
                String src = sources.get(i);
                try {
                    String dk = dir.getCanonicalPath();
                    if (!seenDirs.add(dk)) {
                        continue;
                    }
                } catch (Throwable ignored) {
                }
                if (!dir.isDirectory()) {
                    continue;
                }
                String[] names;
                try {
                    names = dir.list();
                } catch (Throwable t) {
                    names = null;
                }
                if (names == null) {
                    android.util.Log.i("botagent", "FW 扫描目录不可读：" + dir + " (" + src + ")");
                    continue;
                }
                Arrays.sort(names);
                for (String n : names) {
                    try {
                        if (n == null || !n.toLowerCase().endsWith(".fwpkg")) {
                            continue;
                        }
                        File f = new File(dir, n);
                        if (!f.isFile() || f.length() <= 0) {
                            continue;
                        }
                        String fk;
                        try {
                            fk = f.getCanonicalPath();
                        } catch (Throwable t) {
                            fk = f.getAbsolutePath();
                        }
                        if (!seenFiles.add(fk)) {
                            continue;
                        }
                        JSONObject mf = packageManifest(f);
                        if (mf == null) {
                            android.util.Log.i("botagent", "FW 扫描跳过无 manifest：" + f);
                            continue;
                        }
                        String id = mf.optString("id", "").trim();
                        if (!safeId(id)) {
                            android.util.Log.i("botagent", "FW 扫描跳过非法 id：" + f + " id=" + id);
                            continue;
                        }
                        JSONObject o = new JSONObject();
                        o.put("file", f.getAbsolutePath());
                        o.put("path", f.getAbsolutePath());
                        o.put("filename", n);
                        o.put("id", id);
                        o.put("name", mf.optString("name", id));
                        o.put("version", mf.optString("version", ""));
                        o.put("size", f.length());
                        o.put("source", src);
                        items.put(o);
                    } catch (Throwable t) {
                        android.util.Log.i("botagent", "FW 扫描单文件失败 " + n + " : " + t);
                    }
                }
            }
            if (items.length() == 0) {
                out.put("hint", "把 .fwpkg 放进 Download/Arkstar/，"
                        + "或点『导入框架包』用文件选择器选择");
            }
        } catch (Throwable t) {
            try {
                out.put("ok", false);
                out.put("error", String.valueOf(t));
            } catch (Throwable ignored) {
            }
        }
        return out;
    }

    /** config.json 的 import.dir；没配置/为空返回 null。 */
    static File configImportDir(Context ctx) {
        try {
            JSONObject host = readJson(new File(ctx.getFilesDir(), "aibot/config.json"));
            if (host != null) {
                String p = host.optString("import.dir", "").trim();
                if (p.length() > 0) {
                    return new File(p);
                }
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    /**
     * 框架配置的建议预填值（控制台只填空字段）。
     * 未安装/无 manifest 返回 {}；模型 Key 只返回是否已设置，绝不返回明文。
     */
    public static JSONObject preset(Context ctx, String id) {
        JSONObject out = new JSONObject();
        try {
            if (!safeId(id)) {
                return out;
            }
            JSONObject mf = readJson(manifestFile(ctx, id));
            if (mf == null) {
                return out;
            }

            JSONObject onebot = new JSONObject();
            onebot.put("endpoint", "ws://127.0.0.1:3001");
            onebot.put("self_id", qqUin(ctx));
            out.put("onebot", onebot);

            JSONObject host = readJson(new File(ctx.getFilesDir(), "aibot/config.json"));
            JSONObject model = new JSONObject();
            String base = host == null ? "" : strOf(host.opt("base_url")).trim();
            String name = host == null ? "" : strOf(host.opt("model")).trim();
            String key = host == null ? "" : strOf(host.opt("api_key")).trim();
            model.put("base_url", base);
            model.put("model", name);
            model.put("api_key_set", key.length() > 0);
            out.put("model", model);

            JSONObject ports = new JSONObject();
            JSONArray arr = mf.optJSONArray("ports");
            if (arr != null) {
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject p = arr.optJSONObject(i);
                    if (p == null) {
                        continue;
                    }
                    String pn = p.optString("name", "").trim();
                    if (pn.length() == 0) {
                        pn = "port" + (i + 1);
                    }
                    ports.put(pn, p.optInt("default", 0));
                }
            }
            out.put("ports", ports);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW preset 失败 " + id + " : " + t);
            return new JSONObject();
        }
        return out;
    }

    /** 优先 qq_state.json 的 self_id/uin，再退回 NapCat 的 onebot11_<uin>.json / .bot_uin。 */
    static String qqUin(Context ctx) {
        try {
            File qs = new File(ctx.getFilesDir(), "aibot/qq_state.json");
            JSONObject st = readJson(qs);
            if (st != null) {
                String[] keys = {"self_id", "uin", "bot_uin", "qq"};
                for (String k : keys) {
                    String v = strOf(st.opt(k)).trim();
                    if (v.matches("\\d{4,12}")) {
                        return v;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        try {
            File qs = new File(ctx.getFilesDir(), "aibot/config.json");
            JSONObject cfg = readJson(qs);
            if (cfg != null) {
                String[] keys = {"self_id", "uin", "bot_uin", "qq"};
                for (String k : keys) {
                    String v = strOf(cfg.opt(k)).trim();
                    if (v.matches("\\d{4,12}")) {
                        return v;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        try {
            File dir = new File(new Container(ctx).dir(),
                    "opt/QQ/resources/app/napcat");
            File lock = new File(dir, ".bot_uin");
            if (lock.isFile()) {
                String v = readText(lock).trim();
                if (v.matches("\\d{4,12}")) {
                    return v;
                }
            }
            File cdir = new File(dir, "config");
            String[] names = cdir.list();
            if (names != null) {
                Arrays.sort(names);
                for (String n : names) {
                    if (n == null || !n.startsWith("onebot11_") || !n.endsWith(".json")) {
                        continue;
                    }
                    String v = n.substring("onebot11_".length(), n.length() - ".json".length());
                    if (v.matches("\\d{4,12}")) {
                        return v;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return "";
    }

    /**
     * 配置文件的元信息：从框架包 console.json 的 file 字段定位，返回 mtime（秒）。
     * 无 console.json / file 字段 / 文件不存在 → {"ok":false}。
     */
    public static JSONObject configMeta(Context ctx, String id) {
        JSONObject out = new JSONObject();
        try {
            out.put("ok", false);
            if (!safeId(id)) {
                return out;
            }
            File cj = new File(rootDir(ctx, id), "console.json");
            JSONObject c = readJson(cj);
            if (c == null) {
                return out;
            }
            String rel = strOf(c.opt("file")).trim();
            if (rel.length() == 0) {
                return out;
            }
            File f = resolveConfigFile(ctx, id, rel);
            if (!f.isFile()) {
                return out;
            }
            out.put("ok", true);
            out.put("file", rel);
            out.put("mtime", f.lastModified() / 1000L);
            out.put("exists", true);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW configMeta 失败 " + id + " : " + t);
            try {
                out.put("ok", false);
            } catch (Throwable ignored) {
            }
        }
        return out;
    }

    /** 统一安装流程：pkg 已就绪，pre 为 assets 骨架（外部导入传 null）。 */
    static String installPackage(Context ctx, String id, File pkg, Container c,
                                 MainActivity ui, JSONObject pre) {
        try {
            if (!safeId(id)) {
                return "安装失败：无效的框架 id";
            }
            if (pkg == null || !pkg.isFile()) {
                return "安装失败：安装包不存在";
            }
            JSONObject cur = readState(ctx, id);
            if ("running".equals(normalizeStatus(cur))
                    && livePid(ctx, id, cur) > 0) {
                return "安装失败：框架正在运行，请先停止再安装";
            }
            File d = dir(ctx, id);
            File root = rootDir(ctx, id);
            if (!d.isDirectory() && !d.mkdirs()) {
                return "安装失败：建不了目录 " + d;
            }
            logsDir(ctx, id).mkdirs();
            dataDir(ctx, id).mkdirs();
            JSONObject installing = freshState();
            installing.put("status", "installing");
            writeState(ctx, id, installing);

            // manifest：assets 骨架 > 本地旧 manifest > 包内 manifest.json（解包后覆盖）
            JSONObject mf = pre;
            if (mf != null) {
                writeText(manifestFile(ctx, id), mf.toString(2));
            } else {
                mf = readJson(manifestFile(ctx, id));
            }

            deleteTree(root);
            if (!root.mkdirs() && !root.isDirectory()) {
                setErrorState(ctx, id, "建不了 root 目录");
                return "安装失败：建不了 root 目录";
            }
            importPhase(ui, id, "unpack");
            int n;
            try {
                n = TarExtractor.extract(pkg, root, null);
            } catch (Throwable t) {
                setErrorState(ctx, id, "解包失败：" + t);
                return "安装失败：解包失败 " + t;
            }
            if (n <= 0) {
                setErrorState(ctx, id, "安装包解压结果为空");
                return "安装失败：安装包解压结果为空";
            }
            JSONObject embeddedManifest = readJson(new File(root, "manifest.json"));
            if (embeddedManifest != null) {
                mf = embeddedManifest;
            }
            if (mf == null) {
                setErrorState(ctx, id, "安装包和 assets 里都没有 manifest.json");
                return "安装失败：安装包和 assets 里都没有 manifest.json";
            }
            writeText(manifestFile(ctx, id), mf.toString(2));
            // 初始数据合并：包内 root/data/plugins/* → 宿主持久 data/plugins/*（只补不覆盖）
            mergeInitialPlugins(ctx, id, root);

            // 3) 执行 install.steps[]
            importPhase(ui, id, "deps");
            if ("python".equals(mf.optString("kind", "").trim().toLowerCase())) {
                cleanPep668(ctx, c);
            }
            String workdir = workdirOf(mf);
            if (workdir.contains("..")) {
                String err = "manifest 的 run.workdir 非法：" + workdir;
                setErrorState(ctx, id, err);
                return "安装失败：" + err;
            }
            // 先把解包结果复制到容器真实路径，安装步骤就不依赖 proot bind
            try {
                java.io.File guestWd = new java.io.File(c.dir(),
                        workdir.replaceFirst("^/", ""));
                deleteTree(guestWd);
                copyTree(root, guestWd);
                android.util.Log.i("botagent", "FW 已铺到容器路径 " + guestWd);
            } catch (Throwable t) {
                android.util.Log.i("botagent", "FW 铺到容器路径失败 " + t);
            }
            List<String> binds = new java.util.ArrayList<String>();
            JSONArray steps = installSteps(mf);
            if (steps.length() > 0 && !c.ready()) {
                String err = "容器还没创建，先创建容器再安装";
                setErrorState(ctx, id, err);
                return "安装失败：" + err;
            }
            for (int i = 0; i < steps.length(); i++) {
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
                int sec = timeout > 0 ? Math.min(timeout, 900) : 600;
                importNote(ui, id, "deps 步骤 " + (i + 1) + "/" + steps.length());
                // 外层 timeout 保证命令一定会返回；标记里带退出码，c.run 本身不给码。
                String wrapped = "timeout " + sec + " /bin/sh -c " + shq(step)
                        + "; __fwrc=$?; echo \"[FW_RC]$__fwrc\"";
                String out = c.run(new String[]{"/bin/sh", "-c", wrapped},
                        sec + 20, ui, binds, workdir);
                int rc = parseRc(out);
                boolean bad = rc != 0
                        || out == null
                        || out.contains("运行失败")
                        || out.contains("(超时)");
                if (bad) {
                    String rcText = rc == Integer.MIN_VALUE ? "未知" : String.valueOf(rc);
                    String err = "第 " + (i + 1) + " 步失败（退出码 " + rcText + "）："
                            + tail(out, 400);
                    setErrorState(ctx, id, err);
                    return "安装失败：" + err;
                }
            }

            importPhase(ui, id, "finalize");
            applyHostModel(ctx, id, mf);
            JSONObject ok = freshState();
            ok.put("status", "stopped");
            writeState(ctx, id, ok);
            importPhase(ui, id, "done");
            return "安装完成";
        } catch (Throwable t) {
            try {
                setErrorState(ctx, id, "安装异常：" + t);
            } catch (Throwable ignored) {
            }
            return "安装失败：" + t;
        }
    }

    /**
     * 把包内 root/data/plugins/* 合并到 host data/plugins/*。
     * 只补不覆盖：目标已有同名文件/目录直接跳过，避免覆盖用户配置/已装插件。
     * data 下其它内容（config 等）完全不碰；任何异常只记日志，不影响安装。
     */
    static void mergeInitialPlugins(Context ctx, String id, File root) {
        try {
            File src = new File(root, "data/plugins");
            if (!src.isDirectory()) {
                return;
            }
            File dst = new File(dataDir(ctx, id), "plugins");
            if (!dst.isDirectory() && !dst.mkdirs() && !dst.isDirectory()) {
                android.util.Log.i("botagent", "FW data/plugins 建不了目标目录 " + dst);
                return;
            }
            File[] kids = src.listFiles();
            if (kids == null) {
                return;
            }
            int copied = 0;
            int skipped = 0;
            int failed = 0;
            for (File k : kids) {
                try {
                    File target = new File(dst, k.getName());
                    if (target.exists()) {
                        skipped++;
                        continue;
                    }
                    copyPluginTree(k, target);
                    copied++;
                } catch (Throwable t) {
                    failed++;
                    android.util.Log.i("botagent", "FW data/plugins 复制失败 "
                            + k.getName() + " : " + t);
                }
            }
            android.util.Log.i("botagent", "FW data/plugins 初始合并 " + id
                    + " copied=" + copied + " skipped=" + skipped + " failed=" + failed);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW data/plugins 合并异常 " + id + " : " + t);
        }
    }

    /** 插件目录复制：不跟随符号链接（防止包内恶意链接把宿主目录拖进来）。 */
    static void copyPluginTree(File src, File dst) throws java.io.IOException {
        if (src == null || !src.exists()) {
            return;
        }
        try {
            if (java.nio.file.Files.isSymbolicLink(src.toPath())) {
                return;
            }
        } catch (Throwable ignored) {
        }
        if (src.isDirectory()) {
            dst.mkdirs();
            File[] fs = src.listFiles();
            if (fs != null) {
                for (File f : fs) {
                    copyPluginTree(f, new File(dst, f.getName()));
                }
            }
        } else {
            dst.getParentFile().mkdirs();
            java.nio.file.Files.copy(src.toPath(), dst.toPath(),
                    java.nio.file.StandardCopyOption.REPLACE_EXISTING);
        }
    }

    // ---------------------------------------------------------------- 启动

    /**
     * 给 NapCat 加一个反向连 AstrBot 的 OneBot v11 WebSocket 客户端：
     *   ws://127.0.0.1:6199/ws
     * 配置文件优先 onebot11.json / onebot11_&lt;uin&gt;.json，其次 napcat.json 里的
     * onebot11/onebot 子对象；都没有时新建 onebot11.json（NapCat 社区格式）。
     * 幂等；改前备份 .bak；改后重启协议端并等 3001 恢复（最多 120 秒）。
     */
    /** 宿主 WebUI token：环境变量 → files/aibot/webui_token.txt → config.json 兼容字段。 */
    static String hostWebToken(Context ctx) {
        try {
            String env = System.getenv("PHONEAGENT_TOKEN");
            if (env == null || env.trim().length() == 0) {
                env = System.getenv("BOTAGENT_TOKEN");
            }
            if (env != null && env.trim().length() > 0) {
                return env.trim();
            }
        } catch (Throwable ignored) {
        }
        try {
            String s = readText(new File(ctx.getFilesDir(), "aibot/webui_token.txt")).trim();
            if (s.length() > 0) {
                return s;
            }
        } catch (Throwable ignored) {
        }
        try {
            JSONObject host = readJson(new File(ctx.getFilesDir(), "aibot/config.json"));
            if (host != null) {
                String[] keys = {"webui_token", "token", "access_token"};
                for (String k : keys) {
                    String v = strOf(host.opt(k)).trim();
                    if (v.length() > 0) {
                        return v;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return "";
    }

    /**
     * 给 Yunzai 的 arkstar-ai 插件写宿主配置：data/arkstar.json 顶层 host/token。
     * 保留已有其它键；运行中拒绝写。
     */
    public static JSONObject ensureYunzaiAiConfig(Context ctx) {
        JSONObject res = new JSONObject();
        try {
            res.put("ok", false);
            res.put("changed", false);
            res.put("file", "/opt/yunzai/data/arkstar.json");
            res.put("token_set", false);
            res.put("token_len", 0);
            res.put("error", "");

            JSONObject st = readState(ctx, "yunzai");
            if ("running".equals(normalizeStatus(st))
                    && livePid(ctx, "yunzai", st) > 0) {
                res.put("error", "Yunzai 正在运行，请先停止再修改 AI 插件配置");
                return res;
            }

            File f = new File(dataDir(ctx, "yunzai"), "arkstar.json");
            File parent = f.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            JSONObject cfg;
            if (f.isFile()) {
                cfg = readJson(f);
                if (cfg == null) {
                    res.put("error", "arkstar.json 不是合法 JSON");
                    return res;
                }
            } else {
                cfg = new JSONObject();
            }

            boolean changed = !f.isFile();
            String hostUrl = "http://127.0.0.1:" + RuntimeManager.port;
            String token = hostWebToken(ctx);
            if (!hostUrl.equals(cfg.optString("host", ""))) {
                cfg.put("host", hostUrl);
                changed = true;
            }
            if (token.length() > 0) {
                if (!token.equals(cfg.optString("token", ""))) {
                    cfg.put("token", token);
                    changed = true;
                }
            } else if (!cfg.has("token")) {
                cfg.put("token", "");
                changed = true;
            }
            if (!cfg.has("enabled")) {
                cfg.put("enabled", true);
                changed = true;
            }
            if (!cfg.has("debounce_ms")) {
                cfg.put("debounce_ms", 3000);
                changed = true;
            }
            if (!cfg.has("timeout")) {
                cfg.put("timeout", 60000);
                changed = true;
            }

            res.put("token_set", token.length() > 0);
            res.put("token_len", token.length());
            res.put("changed", changed);
            res.put("ok", true);
            if (!changed) {
                return res;
            }

            if (f.isFile()) {
                File bak = new File(parent, f.getName() + ".bak");
                java.nio.file.Files.copy(f.toPath(), bak.toPath(),
                        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
            File tmp = new File(parent, f.getName() + ".tmp");
            writeText(tmp, cfg.toString(2));
            boolean written = tmp.renameTo(f);
            if (!written) {
                writeText(f, cfg.toString(2));
                tmp.delete();
            }
            if (!f.isFile()) {
                res.put("ok", false);
                res.put("error", "写入 arkstar.json 失败：" + f.getAbsolutePath());
                return res;
            }
            android.util.Log.i("botagent", "FW yunzai ai 配置已写入 " + f);
            return res;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW yunzai ai 配置异常 " + t);
            try {
                res.put("ok", false);
                res.put("error", "Yunzai AI 配置异常：" + t);
            } catch (Throwable ignored) {
            }
            return res;
        }
    }

    /**
     * 给 NoneBot2 的 ai_chat 插件写宿主配置：data/config.json 的 arkstar.host/token。
     * 保留 arkstar 下的其它子键与 config.json 其它键；运行中拒绝写。
     */
    public static JSONObject ensureNoneBotAiConfig(Context ctx) {
        JSONObject res = new JSONObject();
        try {
            res.put("ok", false);
            res.put("changed", false);
            res.put("file", "/opt/nonebot2/data/config.json");
            res.put("token_set", false);
            res.put("token_len", 0);
            res.put("error", "");

            JSONObject st = readState(ctx, "nonebot2");
            if ("running".equals(normalizeStatus(st))
                    && livePid(ctx, "nonebot2", st) > 0) {
                res.put("error", "NoneBot2 正在运行，请先停止再修改 AI 插件配置");
                return res;
            }

            File f = new File(dataDir(ctx, "nonebot2"), "config.json");
            File parent = f.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            JSONObject cfg;
            if (f.isFile()) {
                cfg = readJson(f);
                if (cfg == null) {
                    res.put("error", "config.json 不是合法 JSON");
                    return res;
                }
            } else {
                cfg = new JSONObject();
            }

            boolean changed = !f.isFile();
            JSONObject ark = cfg.optJSONObject("arkstar");
            if (ark == null) {
                ark = new JSONObject();
                cfg.put("arkstar", ark);
                changed = true;
            }

            String hostUrl = "http://127.0.0.1:" + RuntimeManager.port;
            String token = hostWebToken(ctx);
            if (!hostUrl.equals(ark.optString("host", ""))) {
                ark.put("host", hostUrl);
                changed = true;
            }
            if (token.length() > 0) {
                if (!token.equals(ark.optString("token", ""))) {
                    ark.put("token", token);
                    changed = true;
                }
            } else if (!ark.has("token")) {
                ark.put("token", "");
                changed = true;
            }
            if (!ark.has("enabled")) {
                ark.put("enabled", true);
                changed = true;
            }
            if (!ark.has("debounce_ms")) {
                ark.put("debounce_ms", 3000);
                changed = true;
            }

            res.put("token_set", token.length() > 0);
            res.put("token_len", token.length());
            res.put("changed", changed);
            res.put("ok", true);
            if (!changed) {
                return res;
            }

            if (f.isFile()) {
                File bak = new File(parent, f.getName() + ".bak");
                java.nio.file.Files.copy(f.toPath(), bak.toPath(),
                        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
            File tmp = new File(parent, f.getName() + ".tmp");
            writeText(tmp, cfg.toString(2));
            boolean written = tmp.renameTo(f);
            if (!written) {
                writeText(f, cfg.toString(2));
                tmp.delete();
            }
            if (!f.isFile()) {
                res.put("ok", false);
                res.put("error", "写入 config.json 失败：" + f.getAbsolutePath());
                return res;
            }
            android.util.Log.i("botagent", "FW nonebot ai 配置已写入 " + f);
            return res;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW nonebot ai 配置异常 " + t);
            try {
                res.put("ok", false);
                res.put("error", "NoneBot AI 配置异常：" + t);
            } catch (Throwable ignored) {
            }
            return res;
        }
    }

    /**
     * 给 Koishi 的 arkstar-ai 插件写配置：data/arkstar.json 的 plugins.extra。
     * 只补/修正 package=arkstar-ai 的 host/token，保留其它键与其它 extra 项。
     * Koishi 运行中拒绝写；备份 .bak + tmp/rename 原子写。
     */
    public static JSONObject ensureKoishiAiPlugin(Context ctx) {
        JSONObject res = new JSONObject();
        try {
            res.put("ok", false);
            res.put("changed", false);
            res.put("file", "/opt/koishi/data/arkstar.json");
            res.put("error", "");

            JSONObject st = readState(ctx, "koishi");
            if ("running".equals(normalizeStatus(st))
                    && livePid(ctx, "koishi", st) > 0) {
                res.put("error", "Koishi 正在运行，请先停止再修改 AI 插件配置");
                return res;
            }

            File f = new File(dataDir(ctx, "koishi"), "arkstar.json");
            File parent = f.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            JSONObject cfg;
            if (f.isFile()) {
                cfg = readJson(f);
                if (cfg == null) {
                    res.put("error", "arkstar.json 不是合法 JSON");
                    return res;
                }
            } else {
                cfg = new JSONObject();
            }

            boolean changed = !f.isFile();
            JSONObject plugins = cfg.optJSONObject("plugins");
            if (plugins == null) {
                plugins = new JSONObject();
                cfg.put("plugins", plugins);
                changed = true;
            }

            // arkstar-ai 读的是 plugins.extra 对象（不是数组）。
            // 老版本数组 {package,config} 统一转成 {"packages": <原数组>, ...}。
            Object extraRaw = plugins.opt("extra");
            JSONObject extra;
            int packages = 0;
            if (extraRaw instanceof JSONArray) {
                JSONArray old = (JSONArray) extraRaw;
                packages = old.length();
                extra = new JSONObject();
                extra.put("packages", old);
                plugins.put("extra", extra);
                changed = true;
            } else if (extraRaw instanceof JSONObject) {
                extra = (JSONObject) extraRaw;
                JSONArray pkg = extra.optJSONArray("packages");
                if (pkg != null) {
                    packages = pkg.length();
                }
            } else {
                extra = new JSONObject();
                plugins.put("extra", extra);
                changed = true;
            }

            String hostUrl = "http://127.0.0.1:" + RuntimeManager.port;
            String token = hostWebToken(ctx);

            if (!hostUrl.equals(extra.optString("host", ""))) {
                extra.put("host", hostUrl);
                changed = true;
            }
            if (token.length() > 0) {
                if (!token.equals(extra.optString("token", ""))) {
                    extra.put("token", token);
                    changed = true;
                }
            } else if (!extra.has("token")) {
                extra.put("token", "");
                changed = true;
            }
            if (!extra.has("enabled")) {
                extra.put("enabled", true);
                changed = true;
            }
            Object awakeRaw = extra.opt("awake_keywords");
            if (awakeRaw instanceof String) {
                JSONArray awake = new JSONArray();
                String[] parts = String.valueOf(awakeRaw).split("[,，\\n\\r]+");
                for (String p : parts) {
                    p = p.trim();
                    if (p.length() > 0) {
                        awake.put(p);
                    }
                }
                if (awake.length() == 0) {
                    awake.put("机器人");
                    awake.put("bot");
                }
                extra.put("awake_keywords", awake);
                changed = true;
            } else if (!(awakeRaw instanceof JSONArray)) {
                JSONArray awake = new JSONArray();
                awake.put("机器人");
                awake.put("bot");
                extra.put("awake_keywords", awake);
                changed = true;
            }
            if (!extra.has("group_only_at")) {
                extra.put("group_only_at", true);
                changed = true;
            }
            if (!extra.has("timeout")) {
                extra.put("timeout", 60000);
                changed = true;
            }
            if (!extra.has("debounce_ms")) {
                extra.put("debounce_ms", 3000);
                changed = true;
            }

            res.put("extra_shape", "object");
            res.put("packages", packages);
            res.put("token_set", token.length() > 0);
            res.put("token_len", token.length());
            res.put("changed", changed);
            res.put("ok", true);
            if (!changed) {
                return res;
            }

            if (f.isFile()) {
                File bak = new File(parent, f.getName() + ".bak");
                java.nio.file.Files.copy(f.toPath(), bak.toPath(),
                        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
            File tmp = new File(parent, f.getName() + ".tmp");
            writeText(tmp, cfg.toString(2));
            boolean written = tmp.renameTo(f);
            if (!written) {
                writeText(f, cfg.toString(2));
                tmp.delete();
            }
            if (!f.isFile()) {
                res.put("ok", false);
                res.put("error", "写入 arkstar.json 失败：" + f.getAbsolutePath());
                return res;
            }
            android.util.Log.i("botagent", "FW koishi ai 配置已写入 " + f);
            return res;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW koishi ai 配置异常 " + t);
            try {
                res.put("ok", false);
                res.put("error", "Koishi AI 配置异常：" + t);
            } catch (Throwable ignored) {
            }
            return res;
        }
    }

    /** proot 下 /proc/stat 不可读 → psutil.cpu_percent 抛错 → Dashboard 统计警告；
     *  补丁 stat_service：CPU 百分比直接给 0，其它统计照常。 */
    static void patchAstrBotStat(Context ctx) {
        try {
            File f = new File(new File(rootDir(ctx, "astrbot"),
                    "astrbot/dashboard/services"), "stat_service.py");
            if (!f.isFile()) {
                return;
            }
            String s = readText(f);
            if (s == null || s.indexOf("psutil.cpu_percent, 0.1") < 0) {
                return;
            }
            s = s.replace(
                    "\"cpu_percent\": await asyncio.to_thread(psutil.cpu_percent, 0.1),",
                    "\"cpu_percent\": 0.0,  # patched: proot 下 /proc/stat 不可读");
            writeText(f, s);
            android.util.Log.i("botagent", "AstrBot stat_service 已打 CPU 补丁");
        } catch (Throwable ignored) {
        }
    }

    /** AstrBot Dashboard 免首次改密：清 password_change_required，必要时生成 PBKDF2 密码。 */
    static JSONObject ensureAstrBotDashboard(Context ctx) {
        patchAstrBotStat(ctx);
        JSONObject res = new JSONObject();
        try {
            res.put("ok", false);
            res.put("changed", false);
            JSONObject st = readState(ctx, "astrbot");
            if ("running".equals(normalizeStatus(st)) && livePid(ctx, "astrbot", st) > 0) {
                res.put("error", "AstrBot 正在运行");
                return res;
            }
            File f = new File(dataDir(ctx, "astrbot"), "cmd_config.json");
            if (!f.isFile()) {
                res.put("error", "cmd_config.json 不存在");
                return res;
            }
            String raw = readText(f);
            boolean bom = raw.length() > 0 && raw.charAt(0) == '\uFEFF';
            if (bom) {
                raw = raw.substring(1);
            }
            JSONObject cfg;
            try {
                cfg = new JSONObject(raw);
            } catch (Throwable t) {
                res.put("error", "cmd_config.json 解析失败");
                return res;
            }
            JSONObject dash = cfg.optJSONObject("dashboard");
            if (dash == null) {
                dash = new JSONObject();
                cfg.put("dashboard", dash);
            }
            boolean changed = false;
            if (dash.optBoolean("password_change_required", false)) {
                dash.put("password_change_required", false);
                changed = true;
            }
            if (!dash.optBoolean("password_storage_upgraded", false)) {
                dash.put("password_storage_upgraded", true);
                changed = true;
            }
            String pb = dash.optString("pbkdf2_password", "").trim();
            if (pb.length() == 0) {
                String pwd = randomPassword(16);
                dash.put("pbkdf2_password", pbkdf2(pwd, 600000));
                dash.put("password", md5(pwd));
                dash.put("password_change_required", false);
                changed = true;
                saveDashboardPassword(ctx, dash.optString("username", "astrbot"), pwd);
            }
            res.put("changed", changed);
            res.put("ok", true);
            if (!changed) {
                return res;
            }
            File bak = new File(f.getParentFile(), f.getName() + ".bak");
            java.nio.file.Files.copy(f.toPath(), bak.toPath(),
                    java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            String json = cfg.toString(2);
            byte[] body = json.getBytes(StandardCharsets.UTF_8);
            byte[] all;
            if (bom) {
                all = new byte[body.length + 3];
                all[0] = (byte) 0xEF;
                all[1] = (byte) 0xBB;
                all[2] = (byte) 0xBF;
                System.arraycopy(body, 0, all, 3, body.length);
            } else {
                all = body;
            }
            writeBytes(f, all);
            android.util.Log.i("botagent", "FW astrbot dashboard 免改密配置已写入");
            return res;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW astrbot dashboard 配置失败 " + t);
            try {
                res.put("ok", false);
                res.put("error", String.valueOf(t));
            } catch (Throwable ignored) {
            }
            return res;
        }
    }

    private static void saveDashboardPassword(Context ctx, String user, String pwd) {
        try {
            File f = new File(new File(ctx.getFilesDir(), "aibot"), "astrbot_dash.json");
            JSONObject o = new JSONObject();
            o.put("username", user == null || user.length() == 0 ? "astrbot" : user);
            o.put("password", pwd);
            writeText(f, o.toString(2));
            f.setReadable(true, true);
            f.setWritable(true, true);
            f.setExecutable(false, false);
        } catch (Throwable ignored) {
        }
    }

    private static String randomPassword(int n) {
        String alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
        java.security.SecureRandom r = new java.security.SecureRandom();
        StringBuilder sb = new StringBuilder();
        sb.append((char) ('A' + r.nextInt(26)));
        sb.append((char) ('a' + r.nextInt(26)));
        sb.append((char) ('0' + r.nextInt(10)));
        for (int i = 3; i < n; i++) {
            sb.append(alphabet.charAt(r.nextInt(alphabet.length())));
        }
        for (int i = sb.length() - 1; i > 0; i--) {
            int j = r.nextInt(i + 1);
            char c = sb.charAt(i);
            sb.setCharAt(i, sb.charAt(j));
            sb.setCharAt(j, c);
        }
        return sb.toString();
    }

    private static String pbkdf2(String pwd, int iterations) throws Exception {
        byte[] salt = new byte[16];
        new java.security.SecureRandom().nextBytes(salt);
        javax.crypto.spec.PBEKeySpec spec = new javax.crypto.spec.PBEKeySpec(
                pwd.toCharArray(), salt, iterations, 256);
        byte[] dk = javax.crypto.SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256")
                .generateSecret(spec).getEncoded();
        return "pbkdf2_sha256$" + iterations + "$" + hex(salt) + "$" + hex(dk);
    }

    private static String hex(byte[] b) {
        StringBuilder sb = new StringBuilder();
        for (byte x : b) {
            sb.append(String.format("%02x", x & 0xff));
        }
        return sb.toString();
    }

    private static String md5(String s) throws Exception {
        byte[] d = java.security.MessageDigest.getInstance("MD5")
                .digest(s.getBytes(StandardCharsets.UTF_8));
        return hex(d);
    }

    /**
     * 把宿主模型写入 AstrBot 的 data/cmd_config.json：
     * provider_sources[arkstar_host] + provider[arkstar_host_model] + provider_settings。
     * 只在 AstrBot 停止时写；跟随时跳过；备份 .bak，tmp+rename 原子写。
     */
    public static JSONObject ensureAstrBotModel(Context ctx) {
        JSONObject res = new JSONObject();
        try {
            res.put("ok", false);
            res.put("changed", false);
            res.put("file", "/opt/astrbot/data/cmd_config.json");
            res.put("error", "");

            JSONObject ast = readState(ctx, "astrbot");
            String astStatus = normalizeStatus(ast);
            long astPid = ast.optLong("pid", 0);
            if ("running".equals(astStatus) && (astPid <= 0 || alive(astPid))) {
                res.put("error", "AstrBot 正在运行，请先停止再修改模型配置");
                return res;
            }

            File f = new File(dataDir(ctx, "astrbot"), "cmd_config.json");
            File parent = f.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            JSONObject cfg;
            if (f.isFile()) {
                cfg = readJson(f);
                if (cfg == null) {
                    res.put("error", "cmd_config.json 不是合法 JSON");
                    return res;
                }
            } else {
                cfg = new JSONObject();
            }

            JSONObject ark = cfg.optJSONObject("arkstar");
            if (ark != null && ark.has("follow_host_model")
                    && !ark.optBoolean("follow_host_model", true)) {
                res.put("ok", true);
                res.put("skipped", true);
                return res;
            }

            JSONObject host = readJson(new File(ctx.getFilesDir(), "aibot/config.json"));
            String hostBase = host == null ? "" : strOf(host.opt("base_url")).trim();
            String hostModel = host == null ? "" : strOf(host.opt("model")).trim();
            String hostKey = host == null ? "" : strOf(host.opt("api_key")).trim();
            if (hostBase.length() == 0 || hostModel.length() == 0) {
                res.put("ok", true);
                res.put("skipped", true);
                res.put("error", "宿主未配置 model/base_url，跳过");
                return res;
            }
            if (hostKey.length() == 0) {
                hostKey = "sk-local";
            }

            String apiBase = hostBase.replaceAll("/+$", "");
            if (apiBase.endsWith("/chat/completions")) {
                apiBase = apiBase.substring(0,
                        apiBase.length() - "/chat/completions".length());
            }
            apiBase = apiBase.replaceAll("/+$", "");
            if (!apiBase.endsWith("/v1")) {
                apiBase = apiBase + "/v1";
            }

            boolean changed = !f.isFile();

            JSONArray sources = cfg.optJSONArray("provider_sources");
            if (sources == null) {
                sources = new JSONArray();
                cfg.put("provider_sources", sources);
                changed = true;
            }
            JSONObject src = new JSONObject();
            src.put("id", "arkstar_host");
            src.put("type", "openai_chat_completion");
            src.put("provider_type", "chat_completion");
            src.put("provider", "openai");
            src.put("enable", true);
            src.put("key", new JSONArray().put(hostKey));
            src.put("api_base", apiBase);
            src.put("timeout", 120);
            src.put("proxy", "");
            src.put("custom_headers", new JSONObject());
            int si = -1;
            for (int i = 0; i < sources.length(); i++) {
                JSONObject s = sources.optJSONObject(i);
                if (s != null && "arkstar_host".equals(s.optString("id", ""))) {
                    si = i;
                    break;
                }
            }
            boolean srcSame = false;
            if (si >= 0) {
                JSONObject old = sources.optJSONObject(si);
                JSONArray oldKey = old == null ? null : old.optJSONArray("key");
                JSONObject oldH = old == null ? null : old.optJSONObject("custom_headers");
                srcSame = old != null
                        && "openai_chat_completion".equals(old.optString("type", ""))
                        && "chat_completion".equals(old.optString("provider_type", ""))
                        && "openai".equals(old.optString("provider", ""))
                        && old.optBoolean("enable", false)
                        && oldKey != null && oldKey.length() == 1
                        && hostKey.equals(oldKey.optString(0, ""))
                        && apiBase.equals(old.optString("api_base", ""))
                        && old.optInt("timeout", 0) == 120
                        && "".equals(old.optString("proxy", ""))
                        && (oldH == null || oldH.length() == 0);
            }
            if (si < 0) {
                sources.put(src);
                changed = true;
            } else if (!srcSame) {
                sources.put(si, src);
                changed = true;
            }

            JSONArray providers = cfg.optJSONArray("provider");
            if (providers == null) {
                providers = new JSONArray();
                cfg.put("provider", providers);
                changed = true;
            }
            JSONObject prov = new JSONObject();
            prov.put("id", "arkstar_host_model");
            prov.put("provider_source_id", "arkstar_host");
            prov.put("model", hostModel);
            prov.put("modalities", new JSONArray());
            prov.put("custom_extra_body", new JSONObject());
            prov.put("enable", true);
            int pi = -1;
            for (int i = 0; i < providers.length(); i++) {
                JSONObject p = providers.optJSONObject(i);
                if (p != null && "arkstar_host_model".equals(p.optString("id", ""))) {
                    pi = i;
                    break;
                }
            }
            boolean provSame = false;
            if (pi >= 0) {
                JSONObject old = providers.optJSONObject(pi);
                JSONArray oldM = old == null ? null : old.optJSONArray("modalities");
                JSONObject oldE = old == null ? null : old.optJSONObject("custom_extra_body");
                provSame = old != null
                        && "arkstar_host".equals(old.optString("provider_source_id", ""))
                        && hostModel.equals(old.optString("model", ""))
                        && old.optBoolean("enable", false)
                        && (oldM == null || oldM.length() == 0)
                        && (oldE == null || oldE.length() == 0);
            }
            if (pi < 0) {
                providers.put(prov);
                changed = true;
            } else if (!provSame) {
                providers.put(pi, prov);
                changed = true;
            }

            JSONObject ps = cfg.optJSONObject("provider_settings");
            if (ps == null) {
                ps = new JSONObject();
                cfg.put("provider_settings", ps);
                changed = true;
            }
            if (!ps.optBoolean("enable", false)
                    || !"arkstar_host_model".equals(ps.optString("default_provider_id", ""))) {
                ps.put("enable", true);
                ps.put("default_provider_id", "arkstar_host_model");
                changed = true;
            }

            // 4.30.3：实际生效的默认模型在 agent.config.model.provider_id
            JSONObject agent = cfg.optJSONObject("agent");
            if (agent == null) {
                agent = new JSONObject();
                cfg.put("agent", agent);
                changed = true;
            }
            if (!agent.has("runtime")) {
                agent.put("runtime", "astrbot");
                changed = true;
            }
            JSONObject agentCfg = agent.optJSONObject("config");
            if (agentCfg == null) {
                agentCfg = new JSONObject();
                agent.put("config", agentCfg);
                changed = true;
            }
            JSONObject agentModel = agentCfg.optJSONObject("model");
            if (agentModel == null) {
                agentModel = new JSONObject();
                agentCfg.put("model", agentModel);
                changed = true;
            }
            if (!"arkstar_host_model".equals(
                    agentModel.optString("provider_id", ""))) {
                agentModel.put("provider_id", "arkstar_host_model");
                changed = true;
            }

            res.put("changed", changed);
            res.put("ok", true);
            if (!changed) {
                return res;
            }

            if (f.isFile()) {
                File bak = new File(parent, f.getName() + ".bak");
                java.nio.file.Files.copy(f.toPath(), bak.toPath(),
                        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
            File tmp = new File(parent, f.getName() + ".tmp");
            writeText(tmp, cfg.toString(2));
            boolean written = tmp.renameTo(f);
            if (!written) {
                writeText(f, cfg.toString(2));
                tmp.delete();
            }
            if (!f.isFile()) {
                res.put("ok", false);
                res.put("error", "写入 cmd_config.json 失败：" + f.getAbsolutePath());
                return res;
            }
            android.util.Log.i("botagent", "FW astrbot model 已写入 " + f);
            return res;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW astrbot model 异常 " + t);
            try {
                res.put("ok", false);
                res.put("error", "模型配置异常：" + t);
            } catch (Throwable ignored) {
            }
            return res;
        }
    }

    /**
     * 确保 AstrBot 的 data/cmd_config.json 里有启用的 aiocqhttp 平台项（6199）。
     * 只在 AstrBot 停止时写；运行中写会被内存配置覆盖。
     * 只补 platform，不动其它键；备份 .bak，原子写。
     */
    public static JSONObject ensureAstrBotPlatform(Context ctx) {
        JSONObject res = new JSONObject();
        try {
            res.put("ok", false);
            res.put("changed", false);
            res.put("file", "/opt/astrbot/data/cmd_config.json");
            res.put("error", "");

            JSONObject st = readState(ctx, "astrbot");
            String cur = normalizeStatus(st);
            long pid = st.optLong("pid", 0);
            if ("running".equals(cur) && (pid <= 0 || alive(pid))) {
                res.put("error", "AstrBot 正在运行，请先停止再修改平台配置");
                return res;
            }

            File f = new File(dataDir(ctx, "astrbot"), "cmd_config.json");
            File parent = f.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            JSONObject cfg;
            if (f.isFile()) {
                cfg = readJson(f);
                if (cfg == null) {
                    res.put("error", "cmd_config.json 不是合法 JSON");
                    return res;
                }
            } else {
                cfg = new JSONObject();
            }

            boolean changed = !f.isFile();
            // AstrBot 4.26 可能把 platform 存成对象；不要用数组覆盖
            if (cfg.opt("platform") instanceof JSONObject) {
                res.put("ok", true);
                res.put("changed", false);
                res.put("error", "");
                return res;
            }
            JSONArray platform = cfg.optJSONArray("platform");
            if (platform == null) {
                platform = new JSONArray();
                cfg.put("platform", platform);
                changed = true;
            }
            boolean found = false;
            for (int i = 0; i < platform.length(); i++) {
                JSONObject p = platform.optJSONObject(i);
                if (p == null) {
                    continue;
                }
                String platId = p.optString("id", "").trim();
                String ptype = p.optString("type", "").trim().toLowerCase();
                boolean isOneBot = "onebot11".equals(platId) || "aiocqhttp".equals(platId)
                        || "default".equals(platId) || ptype.contains("aiocqhttp");
                if (!isOneBot) {
                    continue;
                }
                found = true;
                boolean same = p.optBoolean("enable", false)
                        && "aiocqhttp".equals(p.optString("type", ""))
                        && "0.0.0.0".equals(p.optString("ws_reverse_host", ""))
                        && p.optInt("ws_reverse_port", 0) == 6199
                        && "".equals(p.optString("ws_reverse_token", ""));
                if (!same) {
                    p.put("enable", true);
                    p.put("type", "aiocqhttp");
                    p.put("ws_reverse_host", "0.0.0.0");
                    p.put("ws_reverse_port", 6199);
                    p.put("ws_reverse_token", "");
                    changed = true;
                }
                break;
            }
            if (!found) {
                JSONObject p = new JSONObject();
                p.put("id", "onebot11");
                p.put("type", "aiocqhttp");
                p.put("enable", true);
                p.put("ws_reverse_host", "0.0.0.0");
                p.put("ws_reverse_port", 6199);
                p.put("ws_reverse_token", "");
                platform.put(p);
                changed = true;
            }
            res.put("changed", changed);
            res.put("ok", true);
            if (!changed) {
                return res;
            }

            if (f.isFile()) {
                File bak = new File(parent, f.getName() + ".bak");
                java.nio.file.Files.copy(f.toPath(), bak.toPath(),
                        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
            File tmp = new File(parent, f.getName() + ".tmp");
            writeText(tmp, cfg.toString(2));
            boolean written = tmp.renameTo(f);
            if (!written) {
                writeText(f, cfg.toString(2));
                tmp.delete();
            }
            if (!f.isFile()) {
                res.put("ok", false);
                res.put("error", "写入 cmd_config.json 失败：" + f.getAbsolutePath());
                return res;
            }
            android.util.Log.i("botagent", "FW astrbot platform 已写入 " + f);
            return res;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW astrbot platform 异常 " + t);
            try {
                res.put("ok", false);
                res.put("error", "平台配置异常：" + t);
            } catch (Throwable ignored) {
            }
            return res;
        }
    }

    public static JSONObject ensureAstrBotBridge(Context ctx, MainActivity ui) {
        JSONObject res = new JSONObject();
        try {
            res.put("ok", false);
            res.put("changed", false);
            res.put("file", "");
            res.put("napcatFile", "");
            res.put("astrbotConfigChanged", false);
            res.put("astrbotModelChanged", false);
            res.put("error", "");

            // 顺序：宿主模型 → AstrBot 平台 → NapCat 反向 ws
            JSONObject modelRes = ensureAstrBotModel(ctx);
            boolean modelChanged = modelRes.optBoolean("changed", false);
            res.put("astrbotModelChanged", modelChanged);
            if (!modelRes.optBoolean("ok", false)) {
                res.put("error", modelRes.optString("error", "AstrBot 模型配置失败"));
                return res;
            }

            // 再修 AstrBot 的平台配置（只在 AstrBot 停止时写），最后修 NapCat 反向 ws
            JSONObject plat = ensureAstrBotPlatform(ctx);
            boolean platformChanged = plat.optBoolean("changed", false);
            res.put("astrbotConfigChanged", platformChanged);
            if (!plat.optBoolean("ok", false)) {
                res.put("error", plat.optString("error", "AstrBot 平台配置失败"));
                return res;
            }

            final String WS_URL = "ws://127.0.0.1:6199/ws";
            File configDir = new File(new Container(ctx).dir(),
                    "opt/QQ/resources/app/napcat/config");
            if (!configDir.isDirectory()) {
                res.put("error", "找不到 NapCat 配置目录：" + configDir.getAbsolutePath());
                android.util.Log.i("botagent", "FW astrbotbridge 失败: " + res.optString("error"));
                return res;
            }

            File target = null;
            JSONObject cfg = null;
            JSONObject wrapper = null;
            String wrapKey = null;

            // 1) onebot11.json
            File one = new File(configDir, "onebot11.json");
            if (one.isFile()) {
                JSONObject j = readJson(one);
                if (j != null) {
                    target = one;
                    cfg = j;
                }
            }
            // 2) onebot11_<uin>.json（按名字排序，取第一个能解析的）
            if (target == null) {
                String[] names = configDir.list();
                if (names != null) {
                    Arrays.sort(names);
                    for (String n : names) {
                        if (n == null || !n.startsWith("onebot11_") || !n.endsWith(".json")) {
                            continue;
                        }
                        File f = new File(configDir, n);
                        JSONObject j = readJson(f);
                        if (j != null) {
                            target = f;
                            cfg = j;
                            break;
                        }
                    }
                }
            }
            // 3) napcat.json：兼容 onebot11/onebot 子对象，或顶层 network
            if (target == null) {
                File nap = new File(configDir, "napcat.json");
                JSONObject n = readJson(nap);
                if (n != null) {
                    JSONObject sub = n.optJSONObject("onebot11");
                    String key = "onebot11";
                    if (sub == null) {
                        sub = n.optJSONObject("onebot");
                        key = "onebot";
                    }
                    if (sub != null && sub.optJSONObject("network") != null) {
                        target = nap;
                        cfg = sub;
                        wrapper = n;
                        wrapKey = key;
                    } else if (n.optJSONObject("network") != null) {
                        target = nap;
                        cfg = n;
                    }
                }
            }
            // 4) 都没有：新建 onebot11.json
            if (target == null) {
                target = new File(configDir, "onebot11.json");
                cfg = new JSONObject();
                JSONObject nw = new JSONObject();
                nw.put("httpServers", new JSONArray());
                nw.put("httpSseServers", new JSONArray());
                nw.put("httpClients", new JSONArray());
                nw.put("websocketServers", new JSONArray());
                nw.put("websocketClients", new JSONArray());
                nw.put("plugins", new JSONArray());
                cfg.put("network", nw);
                cfg.put("musicSignUrl", "");
                cfg.put("enableLocalFile2Url", false);
                cfg.put("parseMultMsg", false);
            }

            if (cfg == null) {
                res.put("error", "配置无法解析");
                return res;
            }

            boolean changed = !target.isFile();
            JSONObject network = cfg.optJSONObject("network");
            if (network == null) {
                network = new JSONObject();
                cfg.put("network", network);
                changed = true;
            }
            JSONArray clients = network.optJSONArray("websocketClients");
            if (clients == null) {
                clients = new JSONArray();
                network.put("websocketClients", clients);
                changed = true;
            }

            boolean found = false;
            for (int i = 0; i < clients.length(); i++) {
                JSONObject c = clients.optJSONObject(i);
                if (c == null) {
                    continue;
                }
                String name = c.optString("name", "");
                String url = c.optString("url", "");
                boolean sameName = "astrbot".equals(name);
                boolean sameUrl = WS_URL.equals(url) || (WS_URL + "/").equals(url);
                if (sameName || sameUrl) {
                    found = true;
                    if (!c.optBoolean("enable", true)) {
                        c.put("enable", true);
                        changed = true;
                    }
                    if (sameName && !sameUrl) {
                        c.put("url", WS_URL);
                        changed = true;
                    }
                    break;
                }
            }
            if (!found) {
                JSONObject c = new JSONObject();
                c.put("enable", true);
                c.put("name", "astrbot");
                c.put("url", WS_URL);
                c.put("messagePostFormat", "array");
                c.put("token", "");
                c.put("debug", false);
                c.put("heartInterval", 30000);
                c.put("reconnectInterval", 30000);
                clients.put(c);
                changed = true;
            }

            String napcatPath = "/opt/QQ/resources/app/napcat/config/" + target.getName();
            res.put("file", napcatPath);
            res.put("napcatFile", napcatPath);
            if (!changed) {
                res.put("ok", true);
                res.put("changed", modelChanged || platformChanged);
                android.util.Log.i("botagent", "FW astrbotbridge NapCat 已存在，跳过 " + target);
                return res;
            }

            // 备份 → 原子写
            if (target.isFile()) {
                File bak = new File(target.getParentFile(), target.getName() + ".bak");
                java.nio.file.Files.copy(target.toPath(), bak.toPath(),
                        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
            JSONObject outJson = wrapper != null ? wrapper : cfg;
            if (wrapper != null && wrapKey != null) {
                wrapper.put(wrapKey, cfg);
            }
            File tmp = new File(target.getParentFile(), target.getName() + ".tmp");
            writeText(tmp, outJson.toString(2));
            boolean written = tmp.renameTo(target);
            if (!written) {
                writeText(target, outJson.toString(2));
                tmp.delete();
            }
            if (!target.isFile()) {
                res.put("error", "配置写入失败（目录不可写？）：" + target.getAbsolutePath());
                return res;
            }
            res.put("changed", true);
            android.util.Log.i("botagent", "FW astrbotbridge 已写入 " + target);

            if (ui == null) {
                // 无界面上下文（服务/后台线程/模式切换自动重启）：
                // 配置已写入但本路径不主动重启协议端，避免「切框架模式把协议端一起重启」。
                res.put("ok", true);
                res.put("reason", "no-ui-skip-protocol-restart");
                android.util.Log.i("botagent",
                        "FW astrbotbridge 配置已更新；无界面上下文，跳过协议端重启");
                return res;
            }
            try {
                new ProtocolRestarter(ui).run();
            } catch (Throwable t) {
                android.util.Log.i("botagent", "FW astrbotbridge 重启异常 " + t);
            }
            boolean up = false;
            long deadline = System.currentTimeMillis() + 120000L;
            while (System.currentTimeMillis() < deadline) {
                if (MainActivity.portOpen(3001, 300)) {
                    up = true;
                    break;
                }
                try {
                    Thread.sleep(1000);
                } catch (InterruptedException ie) {
                    Thread.currentThread().interrupt();
                    break;
                }
            }
            if (!up) {
                res.put("error", "桥接配置已写入，但 3001 在 120 秒内没有恢复");
                return res;
            }
            res.put("ok", true);
            res.put("error", "");
            return res;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW astrbotbridge 异常 " + t);
            try {
                res.put("ok", false);
                res.put("error", "桥接异常：" + t);
            } catch (Throwable ignored) {
            }
            return res;
        }
    }

    /** 调试/实用：按顺序启动 2~3 个框架，等待各自 ready；不停已运行的框架。 */
    public static JSONObject multiStart(Context ctx, String idList, Container c,
                                        MainActivity ui) {
        JSONObject out = new JSONObject();
        try {
            JSONArray started = new JSONArray();
            JSONArray failed = new JSONArray();
            JSONArray statusArr = new JSONArray();
            out.put("ok", false);
            out.put("started", started);
            out.put("failed", failed);
            out.put("status", statusArr);

            long avail = -1;
            try {
                android.app.ActivityManager am = (android.app.ActivityManager)
                        ctx.getSystemService(android.content.Context.ACTIVITY_SERVICE);
                android.app.ActivityManager.MemoryInfo mi =
                        new android.app.ActivityManager.MemoryInfo();
                am.getMemoryInfo(mi);
                avail = mi.availMem / 1048576L;
            } catch (Throwable ignored) {
            }
            if (avail >= 0 && avail < 300) {
                out.put("error", "可用内存不足：" + avail + " MB < 300 MB，已拒绝启动");
                return out;
            }

            java.util.ArrayList<String> ids = new java.util.ArrayList<String>();
            String[] raw = (idList == null ? "" : idList).split(",");
            for (String s : raw) {
                String v = s == null ? "" : s.trim();
                if (!safeId(v) || ids.contains(v)) {
                    continue;
                }
                ids.add(v);
                if (ids.size() > 4) {
                    break;
                }
            }
            if (ids.size() < 2 || ids.size() > 4) {
                out.put("error", "multi 需要 2~4 个合法框架 id（逗号分隔）");
                return out;
            }

            for (String id : ids) {
                String r;
                try {
                    r = start(ctx, id, c, ui);
                } catch (Throwable t) {
                    r = "启动失败：" + t;
                }
                if (r == null || r.contains("失败") || r.contains("正在安装")) {
                    failed.put(id);
                    continue;
                }
                boolean capMode = MODE_CAPABILITY.equals(effectiveMode(ctx, id));
                boolean ready = waitFrameworkReady(ctx, id,
                        capMode ? capabilityTimeoutMs(ctx, id) : 120000L);
                if (ready) {
                    started.put(id);
                } else {
                    failed.put(id);
                }
            }

            for (String id : ids) {
                JSONObject st = status(ctx, id);
                JSONObject one = new JSONObject();
                one.put("id", id);
                one.put("running", "running".equals(st.optString("status", "")));
                one.put("port", st.optInt("port", 0));
                statusArr.put(one);
            }
            out.put("ok", failed.length() == 0);
            out.put("error", failed.length() == 0 ? ""
                    : "部分框架未就绪：" + failed.toString());
            android.util.Log.i("botagent", "FW[multi] " + out);
            return out;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW[multi] 异常 " + t);
            try {
                out.put("ok", false);
                out.put("error", "multi 异常：" + t);
            } catch (Throwable ignored) {
            }
            return out;
        }
    }

    /** 轮询 status，直到 running 且健康端口可连（无端口则以 running 为准）。 */
    static boolean waitFrameworkReady(Context ctx, String id, long timeoutMs) {
        long deadline = System.currentTimeMillis() + timeoutMs;
        long started = System.currentTimeMillis();
        boolean capMode = MODE_CAPABILITY.equals(effectiveMode(ctx, id));
        long lastLog = 0L;
        while (System.currentTimeMillis() < deadline) {
            try {
                JSONObject raw = readState(ctx, id);
                JSONObject st = status(ctx, id);
                long startedAt = raw.optLong("startedAt", 0);
                if (startedAt <= 0) {
                    startedAt = started;
                }
                long live = livePid(ctx, id, raw);
                long elapsed = Math.max(0,
                        (System.currentTimeMillis() - startedAt) / 1000L);
                if (live <= 0) {
                    String stt = st.optString("status", "");
                    boolean terminal = "crashed".equals(stt) || "failed".equals(stt)
                            || "stopped".equals(stt) || "error".equals(stt);
                    if (terminal) {
                        logWait(ctx, id, capMode, stt, false, "", false, started,
                                "状态终止");
                        return false;
                    }
                    // queued/waiting-protocol/starting/spawning/waiting-port 等过渡态：
                    // pid 未写回不算退出，继续等到超时
                    long now = System.currentTimeMillis();
                    if (now - lastLog >= 10000L) {
                        lastLog = now;
                        logWait(ctx, id, capMode, stt, false, "", false,
                                started, "pid未就绪，继续等待");
                    }
                    Thread.sleep(2000);
                    continue;
                }
                String ep = "";
                boolean health = false;
                if (capMode) {
                    if ("running".equals(st.optString("status", ""))) {
                        return true;
                    }
                    ep = capsEndpoint(ctx, id);
                    if (ep.length() > 0) {
                        String hu = capHealthUrl(ep);
                        health = probeCapHealth(hu);
                        if (health) {
                            long sec = Math.max(0,
                                    (System.currentTimeMillis() - startedAt) / 1000L);
                            String msg = "FW[start:" + id + "] 桥 /health 就绪（"
                                    + sec + "s）";
                            android.util.Log.i("botagent", msg);
                            try {
                                if (ctx instanceof MainActivity) {
                                    ((MainActivity) ctx).uiLog(msg);
                                }
                            } catch (Throwable ignored) {
                            }
                            return true;
                        }
                    }
                    if (capsRegisteredAfter(ctx, id, startedAt)) {
                        return true;
                    }
                } else {
                    if ("running".equals(st.optString("status", ""))) {
                        JSONArray ports = null;
                        try {
                            JSONObject mf = readJson(manifestFile(ctx, id));
                            ports = mf == null ? null : mf.optJSONArray("ports");
                        } catch (Throwable ignored) {
                        }
                        if (ports == null || ports.length() == 0) {
                            return true;
                        }
                        int port = st.optInt("port", 0);
                        if (port > 0 && MainActivity.portOpen(port, 250)) {
                            return true;
                        }
                        if (st.optBoolean("healthy", false)) {
                            return true;
                        }
                    }
                }
                long now = System.currentTimeMillis();
                if (now - lastLog >= 10000L) {
                    lastLog = now;
                    logWait(ctx, id, capMode, st.optString("status", ""),
                            true, ep, health, started, "");
                }
            } catch (Throwable ignored) {
            }
            try {
                Thread.sleep(2000);
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
        return false;
    }

    private static void logWait(Context ctx, String id, boolean capMode, String status,
                                boolean pidAlive, String ep, boolean health,
                                long startedMs, String extra) {
        long sec = Math.max(0, (System.currentTimeMillis() - startedMs) / 1000L);
        String msg = "FW[start:" + id + "] 等待就绪 capMode=" + capMode
                + " status=" + status + " pidAlive=" + pidAlive
                + " ep=" + (ep == null ? "" : ep)
                + " health=" + health + " elapsed=" + sec + "s"
                + (extra == null || extra.length() == 0 ? "" : " " + extra);
        android.util.Log.i("botagent", msg);
        try {
            if (ctx instanceof MainActivity) {
                ((MainActivity) ctx).uiLog(msg);
            }
        } catch (Throwable ignored) {
        }
    }

    /** 分配端口 → 生成 run.sh → 后台 proot 启动 run.cmd，输出进 logs/run.log。 */
    public static String start(Context ctx, String id, Container c) {
        return start(ctx, id, c, null);
    }

    public static String start(Context ctx, String id, Container c, MainActivity ui) {
        if (!safeId(id)) {
            return "启动失败：无效的框架 id";
        }
        String inst = INSTALLING.get();
        if (inst != null) {
            return "正在安装 " + inst + "，请稍候";
        }
        IdleManager.touch(ctx, id);
        IdleManager.markAwake(ctx, id);
        if (PrebuiltProvision.pending(ctx, id)) {
            return "依赖准备中（约 60 秒），请稍候";
        }
        PrebuiltProvision.yieldToFramework();
        if (!STARTING.add(id)) {
            return "正在启动 " + id + "，请稍候";
        }
        try {
            return startInternal(ctx, id, c, ui);
        } finally {
            STARTING.remove(id);
        }
    }

    private static String startInternal(Context ctx, String id, Container c, MainActivity ui) {
        try {
            if (!safeId(id)) {
                return "启动失败：无效的框架 id";
            }
            JSONObject mf = readJson(manifestFile(ctx, id));
            if (mf == null) {
                return "启动失败：还没安装";
            }
            applyHostModel(ctx, id, mf);
            if ("astrbot".equals(id)) {
                ensureAstrBotDashboard(ctx);
            }
            File root = rootDir(ctx, id);
            if (!root.isDirectory()) {
                return "启动失败：还没安装（缺 root/）";
            }
            if (!c.ready()) {
                return "启动失败：容器还没创建";
            }
            JSONObject st = readState(ctx, id);
            String cur = normalizeStatus(st);
            if ("installing".equals(cur)) {
                return "正在安装，稍后再启动";
            }
            long oldPid = st.optLong("pid", 0);
            if ("running".equals(cur) && oldPid > 0 && alive(oldPid)) {
                return "已在运行（端口 " + st.optInt("port", 0) + "）";
            }
            // 协议端未就绪（3001/6099/进程任一不满足）：排队，不直接失败。
            // capability 模式不接 OneBot，不依赖 3001，直接启动进程。
            String fwMode = effectiveMode(ctx, id);
            // 无论 takeover/capability，都先把当前宿主 host/token 注入框架配置
            ensureFrameworkHostConfig(ctx, id, ui);
            if (!MODE_CAPABILITY.equals(fwMode) && !ProtocolHeal.ready(ctx)) {
                if (!QUEUED.add(id)) {
                    return "queued（已在等待协议端就绪）";
                }
                try {
                    JSONObject qs = freshState();
                    qs.put("status", "waiting-protocol");
                    qs.put("pid", 0);
                    qs.put("port", 0);
                    qs.put("startedAt", System.currentTimeMillis());
                    qs.put("lastError", "等待 QQ 登录/协议端就绪（3001），最多 180 秒");
                    writeState(ctx, id, qs);
                    setPhase(ctx, id, "queued", "waiting-protocol", 10,
                            "等待 QQ 登录/协议端就绪");
                } catch (Throwable ignored) {
                }
                ProtocolHeal.requestStart(ctx);
                new Thread(new ProtocolGate(ctx, id, c, ui), "fw-gate-" + id).start();
                return "queued（等待协议端就绪，最多 180 秒）";
            }
            // AstrBot 是反向 ws 服务端：takeover 才需要 NapCat 连 6199；
            // capability 只跑进程/能力桥，关闭 aiocqhttp 平台避免抢 QQ 消息。
            if ("astrbot".equals(id)) {
                if (MODE_CAPABILITY.equals(fwMode)) {
                    ensureAstrBotModel(ctx);
                    setAstrBotPlatformEnabled(ctx, false, ui, false);
                } else {
                    setAstrBotPlatformEnabled(ctx, true, ui, false);
                    JSONObject bridge = ensureAstrBotBridge(ctx, ui);
                    if (!bridge.optBoolean("ok", false)) {
                        return "启动失败：AstrBot 桥接失败："
                                + bridge.optString("error", "未知错误");
                    }
                }
            }
            // Koishi/NoneBot/Yunzai 的宿主张量注入已在模式分支前统一执行

            JSONObject run = mf.optJSONObject("run");
            if (run == null) {
                return "启动失败：manifest 缺少 run";
            }
            String workdir = workdirOf(mf);
            if ("/".equals(workdir)) {
                return "启动失败：run.workdir 不能是 /";
            }
            if (workdir.contains("..")) {
                return "启动失败：run.workdir 非法";
            }
            String cmd = run.optString("cmd", "");
            if (cmd == null || cmd.trim().length() == 0) {
                return "启动失败：manifest 的 run.cmd 为空";
            }

            PortPlan plan = allocPorts(ctx, id, mf, st);
            JSONArray declared = mf.optJSONArray("ports");
            if (declared != null && plan.map.length() < declared.length()) {
                return "启动失败：端口分配失败（默认端口起 " + PORT_SPAN + " 个都被占用）";
            }
            int port = plan.primary;
            String realCmd = cmd.replace("${PORT}", port > 0 ? String.valueOf(port) : "");
            // 4GB 设备把 node 堆上限下调（config.json 的 perf 段可覆盖，见 heapCapMb）
            realCmd = applyHeapCap(ctx, id, realCmd);

            // run.sh 落在框架目录；内容在容器里执行
            StringBuilder sh = new StringBuilder(256);
            sh.append("#!/bin/sh\n");
            sh.append("cd ").append(shq(workdir))
              .append(" || { echo \"[FW] workdir 不存在: ").append(workdir)
              .append("\"; exit 3; }\n");
            sh.append("export ARKSTAR_FW_MODE=").append(shq(fwMode)).append("\n");
            // 能力桥注册所需的宿主地址/令牌（takeover 与 capability 都要注入）
            if (!"astrbot".equals(id)) {
                String capHost = "http://127.0.0.1:" + RuntimeManager.port;
                String capToken = hostWebToken(ctx);
                sh.append("export ARKSTAR_CAP_HOST=").append(shq(capHost)).append("\n");
                sh.append("export ARKSTAR_CAP_TOKEN=").append(shq(capToken)).append("\n");
                if ("koishi".equals(id)) {
                    sh.append("export ARKSTAR_CAP_PORT=6197\n");
                }
                android.util.Log.i("botagent", "FW[cap] " + id
                        + " env host=" + capHost + " token_set=" + (capToken.length() > 0));
            }
            // Python 框架统一关闭 PEP668 限制，pip/uv 才能装插件依赖
            if ("astrbot".equals(id) || "nonebot2".equals(id) || "yunzai".equals(id)) {
                sh.append("export PIP_BREAK_SYSTEM_PACKAGES=1\n");
                sh.append("export PIP_DISABLE_PIP_VERSION_CHECK=1\n");
                sh.append("export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple\n");
            }
            JSONObject env = run.optJSONObject("env");
            if (env != null) {
                Iterator<String> it = env.keys();
                while (it.hasNext()) {
                    String k = it.next();
                    String v = env.optString(k, "");
                    if (k == null || k.length() == 0 || !k.matches("[A-Za-z_][A-Za-z0-9_]*")) {
                        continue;
                    }
                    v = v.replace("${PORT}", port > 0 ? String.valueOf(port) : "");
                    sh.append("export ").append(k).append("=").append(shq(v)).append("\n");
                }
            }
            sh.append("exec ").append(realCmd).append("\n");
            writeText(runSh(ctx, id), sh.toString());

            // 容器内通过 /tmp 执行它；/tmp 对应 rootfs/tmp
            File tmpDir = new File(c.dir(), "tmp");
            tmpDir.mkdirs();
            writeText(new File(tmpDir, "fw_" + id + ".sh"), sh.toString());
            new File(tmpDir, ".fw_" + id + ".pid").delete();

            long now = System.currentTimeMillis();
            JSONObject ns = freshState();
            ns.put("status", "running");
            ns.put("pid", 0);
            ns.put("port", port);
            ns.put("ports", plan.map);
            ns.put("startedAt", now);
            ns.put("lastError", "");
            ns.put("mode", fwMode);
            writeState(ctx, id, ns);
            setPhase(ctx, id, "starting", "spawning", 30, "");

            Thread t = new Thread(new Runner(ctx, id, c, workdir, port), "fw-" + id);
            t.setDaemon(true);
            t.start();
            if ("astrbot".equals(id) && MODE_CAPABILITY.equals(fwMode)) {
                Thread pw = new Thread(new AstrBotPlatformWatch(ctx, ui),
                        "astrbot-platform-check");
                pw.setDaemon(true);
                pw.start();
            }
            return "启动中…";
        } catch (Throwable t) {
            try {
                setErrorState(ctx, id, "启动异常：" + t);
                setPhase(ctx, id, "failed", "failed", 0, "启动异常：" + t);
            } catch (Throwable ignored) {
            }
            return "启动失败：" + t;
        }
    }

    // ---------------------------------------------------------------- 停止

    /** 按 .state.json 的 pid 杀进程组；pid 缺失时按启动脚本兜底。 */
    public static String stop(Context ctx, String id, Container c) {
        try {
            if (!safeId(id)) {
                return "停止失败：无效的框架 id";
            }
            JSONObject st = readState(ctx, id);
            if ("installing".equals(normalizeStatus(st))) {
                return "正在安装，不能停止";
            }
            long pid = st.optLong("pid", 0);
            if (c.ready()) {
                String kill;
                if (pid > 0) {
                    kill = "kill -TERM -" + pid + " || kill -9 " + pid;
                } else {
                    // 启动线程还没写回 pid 时的兜底
                    kill = "pkill -9 -f 'fw_" + id + ".sh' 2>/dev/null; true";
                }
                c.run(new String[]{"/bin/sh", "-c", kill}, 10, null);
            }
            st.put("status", "stopped");
            st.put("pid", 0);
            st.put("startedAt", 0);
            st.put("lastError", "");
            writeState(ctx, id, st);
            setPhase(ctx, id, "stopped", "stopped", 0, "");
            try {
                new File(c.dir(), "tmp/.fw_" + id + ".pid").delete();
            } catch (Throwable ignored) {
            }
            return pid > 0 ? "已停止" : "已停止（没有记录到 pid）";
        } catch (Throwable t) {
            return "停止失败：" + t;
        }
    }

    // ---------------------------------------------------------------- 状态

    /** {"id","status","port","uptime","healthy","lastError"}。 */
    public static JSONObject status(Context ctx, String id) {
        JSONObject out = new JSONObject();
        try {
            out.put("id", id == null ? "" : id);
            out.put("status", "stopped");
            out.put("port", 0);
            out.put("uptime", 0);
            out.put("healthy", false);
            out.put("lastError", "");
            out.put("mode", "takeover");
            if (!safeId(id)) {
                out.put("lastError", "无效的框架 id");
                return out;
            }
            JSONObject mf = readJson(manifestFile(ctx, id));
            JSONObject st = readState(ctx, id);
            out.put("mode", frameworkMode(ctx, id));
            out.put("effectiveMode", effectiveMode(ctx, id));
            out.put("capEndpoint", st.optString("capEndpoint", ""));
            String status = normalizeStatus(st);
            long pid = st.optLong("pid", 0);
            int port = st.optInt("port", 0);
            long startedAt = st.optLong("startedAt", 0);

            // App 被杀 / 进程崩溃后，状态文件可能还写着 running
            if ("running".equals(status)) {
                long live = livePid(ctx, id, st);
                if (live <= 0 && (pid > 0 || !startingGrace(st))) {
                    status = "stopped";
                    st.put("status", "stopped");
                    st.put("pid", 0);
                    st.put("startedAt", 0);
                    st.put("lastError", pid > 0
                            ? "进程已退出（pid " + pid + "）" : "进程未启动");
                    writeState(ctx, id, st);
                    startedAt = 0;
                } else if (live > 0 && pid != live) {
                    st.put("pid", live);
                    writeState(ctx, id, st);
                }
            }

            if (!"running".equals(status) && !IdleManager.isAsleep(ctx, id)
                    && port > 0 && portAlive(port)) {
                status = "running";
                st.put("status", "running");
                st.put("lastError", "");
                writeState(ctx, id, st);
            }

            if (!"running".equals(status) && IdleManager.isAsleep(ctx, id)) {
                status = "sleeping";
                st.put("status", "sleeping");
                st.put("phase", "sleeping");
                st.put("phaseText", "已休眠（调用自动唤醒）");
                st.put("pid", 0);
                st.put("startedAt", 0);
            }

            long uptime = 0;
            if ("running".equals(status) && startedAt > 0) {
                uptime = Math.max(0, (System.currentTimeMillis() - startedAt) / 1000L);
            }
            boolean healthy = false;
            if ("running".equals(status) && mf != null) {
                healthy = probeHealthy(mf, st);
            }
            out.put("status", status);
            out.put("sleeping", "sleeping".equals(status));
            out.put("port", port);
            out.put("uptime", uptime);
            out.put("healthy", healthy);
            String errTxt = st.optString("lastError", "");
            if (errTxt.length() > 0) {
                try {
                    String lg = readText(runLog(ctx, id));
                    if (lg != null && lg.length() > 0) {
                        errTxt = errTxt + " | 日志: "
                                + tail(lg, 400).replace('\n', ' ').replace('\r', ' ');
                    }
                } catch (Throwable ignored) {
                }
            }
            out.put("lastError", errTxt);
            JSONObject lp = progressSnapshot(ctx, id, st);
            out.put("phase", lp.optString("phase", "stopped"));
            out.put("phaseText", lp.optString("phaseText", phaseText(lp.optString("phase"))));
            out.put("progress", lp.optInt("progress", 0));
            out.put("elapsedMs", lp.optLong("elapsedMs", 0));
            out.put("error", lp.optString("error", ""));
            if (lp.has("status")) {
                out.put("status", lp.optString("status", out.optString("status")));
            }
            // capability 模式下，进程存活且桥 /health 通即可视为 running
            if (MODE_CAPABILITY.equals(effectiveMode(ctx, id))
                    && !"running".equals(out.optString("status", ""))
                    && livePid(ctx, id, st) > 0) {
                String ep = capsEndpoint(ctx, id);
                if (ep.length() > 0 && probeCapHealth(capHealthUrl(ep))) {
                    out.put("status", "running");
                    out.put("phase", "running");
                    out.put("phaseText", phaseText("running"));
                    out.put("progress", 100);
                    out.put("healthy", true);
                    out.put("capEndpoint", ep);
                    setPhase(ctx, id, "running", "running", 100, "");
                    try {
                        JSONObject s2 = readState(ctx, id);
                        s2.put("capEndpoint", ep);
                        s2.put("capHealthAt", System.currentTimeMillis());
                        writeState(ctx, id, s2);
                    } catch (Throwable ignored) {
                    }
                }
            }
            // P1 审计修复：takeover 模式（如 AstrBot）启动时若端口迟迟没监听会被标成 failed，
            // 但进程随后其实起来了。这里在「进程存活 + 健康检查通过」后把 phase 回写 running，
            // 否则 .state.json 会永久卡在「启动失败」，四框架检查一直不过。
            if (!MODE_CAPABILITY.equals(effectiveMode(ctx, id))
                    && "running".equals(status)) {
                String curPhase = out.optString("phase", "");
                if (!"running".equals(curPhase) && !"installed".equals(curPhase)
                        && !"sleeping".equals(curPhase) && !"stopped".equals(curPhase)) {
                    try {
                        long live = livePid(ctx, id, st);
                        if (live > 0 && (mf == null || probeHealthy(mf, st))) {
                            out.put("phase", "running");
                            out.put("phaseText", phaseText("running"));
                            out.put("progress", 100);
                            out.put("healthy", true);
                            out.put("lastError", "");
                            setPhase(ctx, id, "running", "running", 100, "");
                            JSONObject s2 = readState(ctx, id);
                            s2.put("lastError", "");
                            writeState(ctx, id, s2);
                            android.util.Log.i("botagent",
                                    "FW[health:" + id + "] phase " + curPhase
                                            + " -> running（进程存活且健康检查通过）");
                        }
                    } catch (Throwable ignored) {
                    }
                }
            }
        } catch (Throwable t) {
            try {
                out.put("lastError", "状态读取失败：" + t);
            } catch (Throwable ignored) {
            }
        }
        return out;
    }

    /** 单次 http 探测：连接 1.5s，读 3s。 */
    static boolean probeHealthy(JSONObject mf, JSONObject st) {
        HttpURLConnection conn = null;
        try {
            JSONObject h = mf.optJSONObject("health");
            if (h == null) {
                return true;      // 没定义健康检查 = 进程活着就算健康
            }
            String type = h.optString("type", "http");
            if (!"http".equalsIgnoreCase(type)) {
                return true;
            }
            int port = resolveHealthPort(mf, st, h);
            if (port <= 0 || port > 65535) {
                return false;
            }
            String path = h.optString("path", "/");
            if (!path.startsWith("/")) {
                path = "/" + path;
            }
            int expect = h.optInt("expect", 200);
            URL u = new URL("http://127.0.0.1:" + port + path);
            conn = (HttpURLConnection) u.openConnection();
            conn.setConnectTimeout(1500);
            conn.setReadTimeout(3000);
            conn.setInstanceFollowRedirects(true);
            conn.setRequestMethod("GET");
            conn.setRequestProperty("User-Agent", "Arkstar-Framework");
            int code = conn.getResponseCode();
            try {
                InputStream in = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
                if (in != null) {
                    byte[] b = new byte[1024];
                    while (in.read(b) > 0) {
                        // 只探测，不保存
                    }
                    in.close();
                }
            } catch (Throwable ignored) {
            }
            if (expect > 0) {
                return code == expect;
            }
            return code >= 200 && code < 400;
        } catch (Throwable t) {
            return false;
        } finally {
            try {
                if (conn != null) {
                    conn.disconnect();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    static int resolveHealthPort(JSONObject mf, JSONObject st, JSONObject health) {
        Object name = health.opt("port");
        if (name instanceof Number) {
            return ((Number) name).intValue();
        }
        String key = name == null ? "" : String.valueOf(name);
        JSONObject map = st.optJSONObject("ports");
        if (map != null && key.length() > 0) {
            int p = map.optInt(key, 0);
            if (p > 0) {
                return p;
            }
        }
        int p = st.optInt("port", 0);
        if (p > 0) {
            return p;
        }
        return defaultPort(mf, key);
    }

    static int defaultPort(JSONObject mf, String key) {
        try {
            JSONArray arr = mf.optJSONArray("ports");
            if (arr == null) {
                return 0;
            }
            for (int i = 0; i < arr.length(); i++) {
                JSONObject p = arr.optJSONObject(i);
                if (p == null) {
                    continue;
                }
                if (key.length() == 0 || key.equals(p.optString("name", ""))) {
                    return p.optInt("default", 0);
                }
            }
        } catch (Throwable ignored) {
        }
        return 0;
    }

    // ---------------------------------------------------------------- 端口

    static final class PortPlan {
        int primary;
        final JSONObject map = new JSONObject();
    }

    /** 先复用 .state.json 里的旧端口，再从 default 起 +1 递推（最多 +50）。 */
    static PortPlan allocPorts(Context ctx, String id, JSONObject mf, JSONObject st)
            throws Exception {
        PortPlan plan = new PortPlan();
        Set<Integer> used = new HashSet<Integer>();
        addOtherFrameworkPorts(ctx, id, used);
        JSONObject oldMap = st.optJSONObject("ports");
        JSONArray arr = mf.optJSONArray("ports");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject p = arr.optJSONObject(i);
                if (p == null) {
                    continue;
                }
                String name = p.optString("name", "port" + (i + 1));
                int def = p.optInt("default", 0);
                int old = oldMap == null ? 0 : oldMap.optInt(name, 0);
                int chosen = 0;
                if (validPort(old) && !used.contains(old) && portFree(old)) {
                    chosen = old;
                }
                if (chosen == 0 && def > 0) {
                    chosen = pickFree(def, used);
                }
                if (chosen > 0) {
                    used.add(chosen);
                    plan.map.put(name, chosen);
                    if (plan.primary == 0) {
                        plan.primary = chosen;
                    }
                }
            }
        }
        if (plan.primary == 0) {
            int old = st.optInt("port", 0);
            int chosen = 0;
            if (validPort(old) && !used.contains(old) && portFree(old)) {
                chosen = old;
            } else if (old > 0) {
                chosen = pickFree(old, used);
            }
            plan.primary = chosen;
            if (chosen > 0) {
                plan.map.put("port", chosen);
            }
        }
        return plan;
    }

    /** 其它框架 state.port/ports 与 manifest 默认端口全部加入排除集。 */
    static void addOtherFrameworkPorts(Context ctx, String selfId, Set<Integer> used) {
        try {
            File b = base(ctx);
            String[] names = b.list();
            if (names == null) {
                return;
            }
            for (String id : names) {
                if (!safeId(id) || id.equals(selfId)) {
                    continue;
                }
                JSONObject st = readState(ctx, id);
                int p = st.optInt("port", 0);
                if (validPort(p)) {
                    used.add(p);
                }
                JSONObject pm = st.optJSONObject("ports");
                if (pm != null) {
                    Iterator<String> it = pm.keys();
                    while (it.hasNext()) {
                        int x = pm.optInt(it.next(), 0);
                        if (validPort(x)) {
                            used.add(x);
                        }
                    }
                }
                JSONObject mf = readJson(manifestFile(ctx, id));
                JSONArray arr = mf == null ? null : mf.optJSONArray("ports");
                if (arr != null) {
                    for (int i = 0; i < arr.length(); i++) {
                        JSONObject q = arr.optJSONObject(i);
                        int d = q == null ? 0 : q.optInt("default", 0);
                        if (validPort(d)) {
                            used.add(d);
                        }
                    }
                }
            }
        } catch (Throwable ignored) {
        }
    }

    static boolean validPort(int p) {
        return p >= 1024 && p <= 65535;
    }

    static int pickFree(int def, Set<Integer> used) {
        for (int i = 0; i <= PORT_SPAN; i++) {
            int p = def + i;
            if (!validPort(p) || used.contains(p)) {
                continue;
            }
            if (portFree(p)) {
                return p;
            }
        }
        return 0;
    }

    /** 127.0.0.1 试绑定，带超时（bind 本身不阻塞，异常即视为占用）。 */
    static boolean portFree(int port) {
        ServerSocket ss = null;
        try {
            ss = new ServerSocket();
            ss.setReuseAddress(false);
            ss.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), port), 1);
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            try {
                if (ss != null) {
                    ss.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    // ---------------------------------------------------------------- 容器执行（插件市场用）

    /**
     * 在容器里执行一段 sh 命令（插件市场/调试用），返回
     * {"ok","rc","out","err","timeout","ms"}：
     *   · bind 表与框架启动完全一致（root/ → run.workdir，data/ → workdir/data），
     *     所以命令里的 /opt/koishi 就是宿主 frameworks/&lt;id&gt;/root；
     *   · stdout/stderr 分开落到容器 /tmp 再读回（Container.run 本身只合并输出）；
     *   · out/err 各截断到 4000 字（保留头尾），退出码用 [FW_RC] 尾标记回传；
     *   · 默认超时 300 秒，安装插件传 600。
     */
    public static JSONObject exec(Context ctx, String id, String shCommand, MainActivity ui) {
        return exec(ctx, id, shCommand, 300, null, ui);
    }

    /** 同上，可指定超时（秒）。 */
    public static JSONObject exec(Context ctx, String id, String shCommand, int timeoutSec,
                                  MainActivity ui) {
        return exec(ctx, id, shCommand, timeoutSec, null, ui);
    }

    /** argv 版本：每个参数单独 shq 后拼成一条命令（参数不经过 shell 再解析）。 */
    public static JSONObject execArgv(Context ctx, String id, String[] argv, int timeoutSec,
                                      Container c, MainActivity ui) {
        StringBuilder sb = new StringBuilder();
        if (argv != null) {
            for (int i = 0; i < argv.length; i++) {
                if (sb.length() > 0) {
                    sb.append(' ');
                }
                sb.append(shq(argv[i]));
            }
        }
        return exec(ctx, id, sb.toString(), timeoutSec, c, ui);
    }

    /** 同 exec，可传入现有 Container（null 时新建）。 */
    public static JSONObject exec(Context ctx, String id, String shCommand, int timeoutSec,
                                  Container container, MainActivity ui) {
        JSONObject r = new JSONObject();
        long t0 = System.currentTimeMillis();
        File outHost = null;
        File errHost = null;
        try {
            r.put("ok", false);
            r.put("rc", -1);
            r.put("out", "");
            r.put("err", "");
            if (!safeId(id)) {
                r.put("err", "无效的框架 id");
                return r;
            }
            JSONObject mf = readJson(manifestFile(ctx, id));
            if (mf == null) {
                r.put("err", "还没安装，读不到 manifest.json");
                return r;
            }
            Container c = container == null ? new Container(ctx) : container;
            if (!c.ready()) {
                r.put("err", "容器还没创建");
                return r;
            }
            String workdir = workdirOf(mf);
            if ("/".equals(workdir) || workdir.contains("..")) {
                r.put("err", "manifest 的 run.workdir 非法：" + workdir);
                return r;
            }
            int sec = timeoutSec <= 0 ? 300 : Math.min(timeoutSec, 3600);
            String tok = Long.toHexString(System.nanoTime()) + "_"
                    + Math.abs(Thread.currentThread().getId() % 1000);
            String outName = ".fw_exec_" + tok + ".out";
            String errName = ".fw_exec_" + tok + ".err";
            String outGuest = "/tmp/" + outName;
            String errGuest = "/tmp/" + errName;
            File tmpDir = new File(c.dir(), "tmp");
            tmpDir.mkdirs();
            outHost = new File(tmpDir, outName);
            errHost = new File(tmpDir, errName);
            String body = shCommand == null ? "" : shCommand.trim();
            if (body.length() == 0) {
                body = "true";
            }
            // 外层 timeout 兜底；内层捕获用户命令退出码；stdout/stderr 分离落盘
            String inner = "cd " + shq(workdir) + " 2>/dev/null || { echo "
                    + shq("workdir 不存在: " + workdir) + " >&2; echo \"[FW_RC]3\"; exit 3; }\n"
                    + "{ " + body + "\n} >" + shq(outGuest) + " 2>" + shq(errGuest) + "\n"
                    + "__fwrc=$?\n"
                    + "echo \"[FW_RC]$__fwrc\"\n";
            String outer = "timeout " + sec + " /bin/sh -c " + shq(inner)
                    + "; __fwto=$?; echo \"[FW_TO]$__fwto\"";
            String runOut = c.run(new String[]{"/bin/sh", "-c", outer},
                    sec + 25, ui, bindsFor(ctx, id, c, workdir), workdir);
            int rc = parseRc(runOut);
            int toRc = Integer.MIN_VALUE;
            int ti = runOut == null ? -1 : runOut.lastIndexOf("[FW_TO]");
            if (ti >= 0) {
                try {
                    toRc = Integer.parseInt(runOut.substring(ti + 7).trim());
                } catch (Throwable ignored) {
                }
            }
            boolean badRun = runOut == null || runOut.indexOf("运行失败") >= 0;
            boolean timeout = (toRc == 124) || runOut != null && runOut.indexOf("(超时)") >= 0;
            if (rc == Integer.MIN_VALUE && toRc != Integer.MIN_VALUE) {
                rc = toRc;
            }
            String outText = readClip(outHost, 4000);
            String errText = readClip(errHost, 4000);
            if (timeout) {
                String tip = "(超时：超过 " + sec + " 秒，已终止)";
                errText = errText.length() == 0 ? tip : errText + "\n" + tip;
            }
            if (badRun && errText.length() == 0) {
                errText = tail(runOut, 4000);
            }
            r.put("out", outText);
            r.put("err", errText);
            r.put("rc", rc == Integer.MIN_VALUE ? -1 : rc);
            r.put("timeout", timeout);
            r.put("ok", !badRun && !timeout && rc == 0);
            r.put("ms", System.currentTimeMillis() - t0);
            return r;
        } catch (Throwable t) {
            try {
                r.put("err", "容器执行失败：" + t);
                r.put("ok", false);
            } catch (Throwable ignored) {
            }
            return r;
        } finally {
            try {
                if (outHost != null) {
                    outHost.delete();
                }
            } catch (Throwable ignored) {
            }
            try {
                if (errHost != null) {
                    errHost.delete();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    // ---------------------------------------------------------------- 4GB 内存约束

    /** 设备总内存（MB）；读不到返回 0。 */
    static int deviceTotalMb(Context ctx) {
        try {
            android.app.ActivityManager am = (android.app.ActivityManager)
                    ctx.getSystemService(Context.ACTIVITY_SERVICE);
            if (am == null) {
                return 0;
            }
            android.app.ActivityManager.MemoryInfo mi =
                    new android.app.ActivityManager.MemoryInfo();
            am.getMemoryInfo(mi);
            return (int) (mi.totalMem / 1048576L);
        } catch (Throwable t) {
            return 0;
        }
    }

    /**
     * node 堆上限（MB）。0 = 不改 manifest 里的默认值。
     * config.json 的 perf 段可覆盖（优先级从高到低）：
     *   &lt;id&gt;_heap_mb / &lt;id&gt;HeapMb → framework_heap_mb / frameworkHeapMb
     *   → node_heap_mb / nodeHeapMb；合法范围 64~1024。
     * 没有覆盖时：4GB 机型（totalMem ≤ 4600MB）用 160，其它保持 manifest 的 192。
     */
    static int heapCapMb(Context ctx, String id) {
        try {
            JSONObject perf = Extension.readPerf(ctx);
            if (perf != null) {
                String fid = id == null ? "" : id;
                String[] keys = new String[]{
                        fid + "_heap_mb", fid + "HeapMb",
                        "framework_heap_mb", "frameworkHeapMb",
                        "node_heap_mb", "nodeHeapMb"};
                for (int i = 0; i < keys.length; i++) {
                    String k = keys[i];
                    if (k.length() == 0 || !perf.has(k)) {
                        continue;
                    }
                    int v = perf.optInt(k, 0);
                    if (v >= 64 && v <= 1024) {
                        return v;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        int total = deviceTotalMb(ctx);
        if (total > 0 && total <= 4600) {
            return 160;
        }
        return 0;
    }

    /** 把 run.cmd 里的 --max-old-space-size=N 换成按设备/配置算出的值。 */
    static String applyHeapCap(Context ctx, String id, String cmd) {
        if (cmd == null || cmd.indexOf("--max-old-space-size=") < 0) {
            return cmd;
        }
        try {
            int mb = heapCapMb(ctx, id);
            if (mb <= 0) {
                return cmd;
            }
            android.util.Log.i("botagent", "FW 堆上限调整 " + id + " -> " + mb + "MB");
            return cmd.replaceAll("--max-old-space-size=\\d+", "--max-old-space-size=" + mb);
        } catch (Throwable t) {
            return cmd;
        }
    }

    // ---------------------------------------------------------------- 后台启动线程

    /**
     * 命名线程（不用匿名内部类）：启动 proot，等脚本写回 pid，随后把输出实时写进
     * logs/run.log，进程退出时更新 .state.json。
     */
    static final class BridgeProbe implements Runnable {

        private final Context ctx;
        private final String id;

        BridgeProbe(Context ctx, String id) {
            this.ctx = ctx;
            this.id = id;
        }

        @Override
        public void run() {
            if (!MODE_CAPABILITY.equals(effectiveMode(ctx, id))) {
                return;
            }
            try {
                Thread.sleep(2500L);
            } catch (InterruptedException ie) {
                return;
            }
            JSONObject hit = null;
            String lastErr = "";
            for (int attempt = 0; attempt < 3 && hit == null; attempt++) {
                try {
                    JSONObject reg = new JSONObject(new NativeApi(ctx).get("/api/cap/registry"));
                    JSONArray arr = reg.optJSONArray("frameworks");
                    if (arr != null) {
                        for (int i = 0; i < arr.length(); i++) {
                            JSONObject o = arr.optJSONObject(i);
                            if (o != null && id.equals(o.optString("framework", ""))) {
                                hit = o;
                                break;
                            }
                        }
                    }
                } catch (Throwable t) {
                    lastErr = String.valueOf(t);
                }
                if (hit == null && attempt < 2) {
                    try {
                        Thread.sleep(2000L);
                    } catch (InterruptedException ie) {
                        return;
                    }
                }
            }
            try {
                if (hit == null) {
                    bridgeLog("register failed: registry 无 " + id
                            + (lastErr.length() > 0 ? "（" + lastErr + "）" : ""));
                } else if (hit.optBoolean("stale", false)) {
                    bridgeLog("register failed: " + id + " stale=true");
                } else {
                    bridgeLog("register ok: " + id + " caps=" + hit.optInt("count", 0));
                }
            } catch (Throwable t) {
                bridgeLog("register failed: " + t);
            }
        }

        private void bridgeLog(String msg) {
            android.util.Log.i("botagent", "FW[bridge] " + msg);
            try {
                if (ctx instanceof MainActivity) {
                    ((MainActivity) ctx).uiLog("FW[bridge] " + msg);
                }
            } catch (Throwable ignored) {
            }
        }
    }

    /** capability 启动 4 秒后复查 AstrBot 平台是否被启动流程重新打开。 */
    static final class AstrBotPlatformWatch implements Runnable {

        private final Context ctx;
        private final MainActivity ui;

        AstrBotPlatformWatch(Context ctx, MainActivity ui) {
            this.ctx = ctx;
            this.ui = ui;
        }

        @Override
        public void run() {
            try {
                Thread.sleep(4000L);
            } catch (InterruptedException ie) {
                return;
            }
            // 模式可能在 4 秒内又被切换（模式切换自动重启）：已不是 capability 就别关平台
            if (!MODE_CAPABILITY.equals(effectiveMode(ctx, "astrbot"))) {
                android.util.Log.i("botagent",
                        "FW astrbot platform watch：模式已变化，跳过 enable=false 复查");
                return;
            }
            setAstrBotPlatformEnabled(ctx, false, ui, true);
            boolean fileOn = isAstrBotPlatformEnabled(ctx);
            boolean portOn = ProcessJanitor.portAlive(6199);
            if (fileOn || portOn) {
                String msg = "FW astrbot platform aiocqhttp enable=false WARN "
                        + "file_on=" + fileOn + " port6199=" + portOn
                        + "（AstrBot 启动时重写了配置/仍加载平台，需重启生效）";
                android.util.Log.i("botagent", msg);
                if (ui != null) {
                    try {
                        ui.uiLog(msg);
                    } catch (Throwable ignored) {
                    }
                }
            }
        }
    }

    static final class StartWatcher implements Runnable {

        private final Context ctx;
        private final String id;
        private final int port;
        private final long startedAtMs;

        StartWatcher(Context ctx, String id, int port, long startedAtMs) {
            this.ctx = ctx;
            this.id = id;
            this.port = port;
            this.startedAtMs = startedAtMs;
        }

        @Override
        public void run() {
            String mode = effectiveMode(ctx, id);
            if (MODE_CAPABILITY.equals(mode)) {
                runCapability();
            } else {
                runTakeover();
            }
        }

        private void runCapability() {
            long timeoutMs = capabilityTimeoutMs(ctx, id);
            long deadline = System.currentTimeMillis() + timeoutMs;
            long lastLog = System.currentTimeMillis();
            JSONObject mf = readJson(manifestFile(ctx, id));
            while (System.currentTimeMillis() < deadline) {
                try {
                    JSONObject st = readState(ctx, id);
                    long live = livePid(ctx, id, st);
                    if (live <= 0) {
                        return;
                    }
                    // 桥 /health 先通也算就绪：不要求等 Yunzai 主流程完成注册
                    String ep = capsEndpoint(ctx, id);
                    if (ep.length() > 0) {
                        String healthUrl = capHealthUrl(ep);
                        if (probeCapHealth(healthUrl)) {
                            setPhase(ctx, id, "running", "running", 100, "");
                            try {
                                JSONObject s2 = readState(ctx, id);
                                s2.put("capEndpoint", ep);
                                s2.put("capHealthAt", System.currentTimeMillis());
                                writeState(ctx, id, s2);
                            } catch (Throwable ignored) {
                            }
                            long sec = Math.max(0,
                                    (System.currentTimeMillis() - startedAtMs) / 1000L);
                            String okMsg = "FW[start:" + id + "] 桥 /health 就绪（"
                                    + sec + "s）";
                            android.util.Log.i("botagent", okMsg);
                            try {
                                if (ctx instanceof MainActivity) {
                                    ((MainActivity) ctx).uiLog(okMsg);
                                }
                            } catch (Throwable ignored) {
                            }
                            PortScanner.scanAsync(ctx);
                            return;
                        }
                    }
                    if (capsRegisteredAfter(ctx, id, startedAtMs)) {
                        setPhase(ctx, id, "running", "running", 100, "");
                        Thread bp = new Thread(new BridgeProbe(ctx, id),
                                "fw-bridge-" + id);
                        bp.setDaemon(true);
                        bp.start();
                        PortScanner.scanAsync(ctx);
                        return;
                    }
                    long now = System.currentTimeMillis();
                    if (now - lastLog >= 30000L) {
                        lastLog = now;
                        long sec = Math.max(0, (now - startedAtMs) / 1000L);
                        String msg = "FW[start:" + id + "] 等待能力桥注册（"
                                + sec + "s / 超时 " + (timeoutMs / 1000L) + "s）";
                        android.util.Log.i("botagent", msg);
                        try {
                            if (ctx instanceof MainActivity) {
                                ((MainActivity) ctx).uiLog(msg);
                            }
                        } catch (Throwable ignored) {
                        }
                    }
                    Thread.sleep(2000L);
                } catch (InterruptedException ie) {
                    return;
                } catch (Throwable ignored) {
                }
            }
            String err = "capability 桥未在 " + (timeoutMs / 1000L) + "s 内注册";
            setPhase(ctx, id, "failed", "failed", 70, err);
            try {
                JSONObject st = readState(ctx, id);
                st.put("lastError", err);
                writeState(ctx, id, st);
            } catch (Throwable ignored) {
            }
        }

        private void runTakeover() {
            long deadline = System.currentTimeMillis() + 120000L;
            JSONObject mf = readJson(manifestFile(ctx, id));
            while (System.currentTimeMillis() < deadline) {
                try {
                    long elapsed = System.currentTimeMillis() - startedAtMs;
                    JSONObject st = readState(ctx, id);
                    if (!"running".equals(normalizeStatus(st))
                            && !"starting".equals(st.optString("status", ""))) {
                        return;
                    }
                    if (port > 0 && elapsed > 25000L
                            && !ProcessJanitor.portAlive(port)) {
                        String err = "端口 " + port + " 未监听（可能被占用）";
                        setPhase(ctx, id, "failed", "failed", 70, err);
                        try {
                            JSONObject s2 = readState(ctx, id);
                            s2.put("lastError", err);
                            writeState(ctx, id, s2);
                        } catch (Throwable ignored) {
                        }
                        return;
                    }
                    if (port > 0 && ProcessJanitor.portAlive(port)) {
                        setPhase(ctx, id, "starting", "health", 90, "");
                        if (mf == null || probeHealthy(mf, st)) {
                            setPhase(ctx, id, "running", "running", 100, "");
                            Thread bp = new Thread(new BridgeProbe(ctx, id),
                                    "fw-bridge-" + id);
                            bp.setDaemon(true);
                            bp.start();
                            PortScanner.scanAsync(ctx);
                            return;
                        }
                    }
                    Thread.sleep(1500L);
                } catch (InterruptedException ie) {
                    return;
                } catch (Throwable ignored) {
                }
            }
        }
    }

    /** capability 注册等待：manifest.capTimeout（秒）优先；Yunzai 默认 600s，其余 180s。 */
    static long capabilityTimeoutMs(Context ctx, String id) {
        try {
            JSONObject mf = readJson(manifestFile(ctx, id));
            if (mf != null) {
                int sec = mf.optInt("capTimeout", 0);
                if (sec > 0) {
                    return Math.max(30, Math.min(900, sec)) * 1000L;
                }
            }
        } catch (Throwable ignored) {
        }
        return ("yunzai".equals(id) ? 600000L : 180000L);
    }

    /** 从 caps.json 读历史 endpoint（文件半写/锁定时返回空串）。 */
    static String capsEndpoint(Context ctx, String id) {
        try {
            File f = new File(new File(ctx.getFilesDir(), "aibot"), "caps.json");
            if (!f.isFile()) {
                return "";
            }
            JSONObject cfg = readJson(f);
            if (cfg == null) {
                return "";
            }
            JSONObject fws = cfg.optJSONObject("frameworks");
            JSONObject rec = fws == null ? null : fws.optJSONObject(id);
            return rec == null ? "" : rec.optString("endpoint", "").trim();
        } catch (Throwable t) {
            return "";
        }
    }

    static String capHealthUrl(String endpoint) {
        String e = endpoint == null ? "" : endpoint.trim();
        if (e.endsWith("/cap/dispatch")) {
            return e.substring(0, e.length() - "/cap/dispatch".length()) + "/health";
        }
        if (e.endsWith("/cap")) {
            return e + "/health";
        }
        if (e.endsWith("/health")) {
            return e;
        }
        return e.endsWith("/") ? e + "health" : e + "/health";
    }

    /** GET 桥 /health，2 秒超时；200 且 JSON ok=true 视为就绪。 */
    static boolean probeCapHealth(String url) {
        java.net.HttpURLConnection c = null;
        try {
            java.net.URL u = new java.net.URL(url);
            c = (java.net.HttpURLConnection) u.openConnection();
            c.setConnectTimeout(2000);
            c.setReadTimeout(2000);
            c.setRequestMethod("GET");
            int code = c.getResponseCode();
            if (code != 200) {
                return false;
            }
            java.io.InputStream in = c.getInputStream();
            byte[] b = new byte[4096];
            int n = in.read(b);
            in.close();
            if (n <= 0) {
                return false;
            }
            String body = new String(b, 0, n, "UTF-8");
            try {
                return new JSONObject(body).optBoolean("ok", false);
            } catch (Throwable t) {
                return body.replace(" ", "").contains("\"ok\":true");
            }
        } catch (Throwable t) {
            return false;
        } finally {
            if (c != null) {
                try {
                    c.disconnect();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    /** caps.json 里该框架 last_seen 是否晚于本次启动；文件半写/锁定时返回 false。 */
    static boolean capsRegisteredAfter(Context ctx, String id, long startedAtMs) {
        try {
            File f = new File(new File(ctx.getFilesDir(), "aibot"), "caps.json");
            if (!f.isFile()) {
                return false;
            }
            JSONObject cfg = readJson(f);
            if (cfg == null) {
                return false;
            }
            JSONObject fws = cfg.optJSONObject("frameworks");
            JSONObject rec = fws == null ? null : fws.optJSONObject(id);
            if (rec == null) {
                return false;
            }
            double last = rec.optDouble("last_seen", 0d);
            return last * 1000d >= startedAtMs - 1500d;
        } catch (Throwable t) {
            return false;
        }
    }

    static final class ProtocolGate implements Runnable {

        private final Context ctx;
        private final String id;
        private final Container c;
        private final MainActivity ui;

        ProtocolGate(Context ctx, String id, Container c, MainActivity ui) {
            this.ctx = ctx;
            this.id = id;
            this.c = c;
            this.ui = ui;
        }

        @Override
        public void run() {
            try {
                boolean ok = ProtocolHeal.waitReady(ctx, 180000L);
                if (!ok) {
                    setErrorState(ctx, id, "协议端 180 秒未就绪（3001/6099）");
                    return;
                }
                android.util.Log.i("botagent", "FW queue " + id + "：协议端就绪，自动启动");
                start(ctx, id, c, ui);
            } catch (Throwable t) {
                setErrorState(ctx, id, "协议端等待异常：" + t);
            } finally {
                QUEUED.remove(id);
            }
        }
    }

    static final class CrashRetry implements Runnable {

        private final Context ctx;
        private final String id;
        private final Container c;
        private final MainActivity ui;

        CrashRetry(Context ctx, String id, Container c, MainActivity ui) {
            this.ctx = ctx;
            this.id = id;
            this.c = c;
            this.ui = ui;
        }

        @Override
        public void run() {
            try {
                if (!ProtocolHeal.waitReady(ctx, 180000L)) {
                    setErrorState(ctx, id, "崩溃后等待协议端超时");
                    return;
                }
                android.util.Log.i("botagent", "FW crash " + id + "：协议端就绪，自动重启");
                start(ctx, id, c, ui);
            } catch (Throwable t) {
                setErrorState(ctx, id, "崩溃自动重启异常：" + t);
            }
        }
    }

    static final class Runner implements Runnable {

        private final Context ctx;
        private final String id;
        private final Container c;
        private final String workdir;
        private final int port;

        Runner(Context ctx, String id, Container c, String workdir, int port) {
            this.ctx = ctx;
            this.id = id;
            this.c = c;
            this.workdir = workdir;
            this.port = port;
        }

        @Override
        public void run() {
            Process p = null;
            FileOutputStream log = null;
            long startedAt = System.currentTimeMillis();
            try {
                File root = rootDir(ctx, id);
                File guest = new File(c.dir(), workdir.replaceFirst("^/", ""));
                guest.mkdirs();

                List<String> cmd = c.prootCmd();
                cmd.add("-b");
                cmd.add(root.getAbsolutePath() + ":" + workdir);
                // data 目录单独绑：配置写在宿主侧，框架运行时能读到
                try {
                    File dData = dataDir(ctx, id);
                    dData.mkdirs();
                    new File(guest, "data").mkdirs();
                    cmd.add("-b");
                    cmd.add(dData.getAbsolutePath() + ":" + workdir + "/data");
                } catch (Throwable ignored) {
                }
                cmd.add("/bin/sh");
                cmd.add("-c");
                cmd.add("echo $$ > /tmp/.fw_" + id + ".pid; exec /bin/sh /tmp/fw_" + id + ".sh");

                ProcessBuilder pb = new ProcessBuilder(cmd);
                pb.redirectErrorStream(true);
                c.prootEnv(pb);

                File lf = runLog(ctx, id);
                lf.getParentFile().mkdirs();
                log = new FileOutputStream(lf, false);
                p = pb.start();

                long pid = waitPid(ctx, c, id, 10000);
                if (pid > 0) {
                    synchronized (LOCK) {
                        JSONObject s = readState(ctx, id);
                        if ("running".equals(s.optString("status", ""))) {
                            s.put("pid", pid);
                            s.put("port", port);
                            s.put("startedAt", startedAt);
                            s.put("lastError", "");
                            writeStateRaw(ctx, id, s);
                        }
                    }
                    Thread w = new Thread(new StartWatcher(ctx, id, port, startedAt),
                            "fw-watch-" + id);
                    w.setDaemon(true);
                    w.start();
                    setPhase(ctx, id, "starting", "waiting-port", 70, "");
                } else {
                    // 没拿到 pid 也继续跑，stop() 会用脚本名兜底
                    synchronized (LOCK) {
                        JSONObject s = readState(ctx, id);
                        if ("running".equals(s.optString("status", ""))) {
                            s.put("lastError", "启动后 10 秒没拿到 pid，停止可能不彻底");
                            writeStateRaw(ctx, id, s);
                        }
                    }
                }

                InputStream in = p.getInputStream();
                byte[] b = new byte[8192];
                int n;
                while ((n = in.read(b)) > 0) {
                    log.write(b, 0, n);
                    log.flush();
                }
                int rc = p.waitFor();
                closeQuietly(log);
                log = null;

                synchronized (LOCK) {
                    JSONObject s = readState(ctx, id);
                    if (s.optLong("pid", 0) == pid && "running".equals(s.optString("status", ""))) {
                        s.put("pid", 0);
                        s.put("startedAt", 0);
                        if (rc == 0) {
                            s.put("status", "stopped");
                        } else {
                            String lg = "";
                            try {
                                lg = tail(readText(runLog(ctx, id)), 1200);
                            } catch (Throwable ignored) {
                            }
                            boolean protoCrash = lg.contains("ConnectionRefused")
                                    || lg.contains("ECONNREFUSED")
                                    || lg.contains("127.0.0.1:3001");
                            s.put("status", protoCrash ? "crashed" : "error");
                            s.put("lastError", protoCrash
                                    ? "ConnectionRefused：" + tail(lg, 200)
                                    : "进程退出码 " + rc);
                            writeStateRaw(ctx, id, s);
                            setPhase(ctx, id,
                                    protoCrash ? "crashed" : "failed",
                                    protoCrash ? "crashed" : "failed",
                                    70, s.optString("lastError", ""));
                            if (protoCrash) {
                                int retryN = CRASH_RETRY.containsKey(id)
                                        ? CRASH_RETRY.get(id) : 0;
                                if (retryN < 2) {
                                    CRASH_RETRY.put(id, retryN + 1);
                                    android.util.Log.i("botagent", "FW crash " + id
                                            + " 自动重试 " + (retryN + 1) + "/2");
                                    Thread rt = new Thread(new CrashRetry(ctx, id, c, null),
                                            "fw-crash-" + id);
                                    rt.setDaemon(true);
                                    rt.start();
                                }
                            }
                            return;
                        }
                        writeStateRaw(ctx, id, s);
                    }
                }
            } catch (Throwable t) {
                setErrorState(ctx, id, "启动失败：" + t);
            } finally {
                closeQuietly(log);
                try {
                    if (p != null) {
                        p.destroy();
                    }
                } catch (Throwable ignored) {
                }
            }
        }
    }

    static long waitPid(Context ctx, Container c, String id, int timeoutMs) {
        File f = new File(c.dir(), "tmp/.fw_" + id + ".pid");
        long deadline = System.currentTimeMillis() + timeoutMs;
        while (System.currentTimeMillis() < deadline) {
            try {
                if (f.exists()) {
                    String s = readText(f).trim();
                    long pid = Long.parseLong(s);
                    if (pid > 0) {
                        return pid;
                    }
                }
            } catch (Throwable ignored) {
            }
            try {
                Thread.sleep(100);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return 0;
            }
        }
        return 0;
    }

    static boolean alive(long pid) {
        try {
            return pid > 0 && new File("/proc/" + pid).exists();
        } catch (Throwable t) {
            return false;
        }
    }

    // ---------------------------------------------------------------- manifest

    static JSONArray installSteps(JSONObject mf) {
        try {
            JSONObject ins = mf.optJSONObject("install");
            JSONArray a = ins == null ? null : ins.optJSONArray("steps");
            return a == null ? new JSONArray() : a;
        } catch (Throwable t) {
            return new JSONArray();
        }
    }

    static String workdirOf(JSONObject mf) {
        String w = "/";
        try {
            JSONObject run = mf.optJSONObject("run");
            if (run != null) {
                w = run.optString("workdir", "/");
            }
        } catch (Throwable ignored) {
        }
        if (w == null || w.trim().length() == 0) {
            w = "/";
        }
        w = w.trim();
        if (!w.startsWith("/")) {
            w = "/" + w;
        }
        while (w.length() > 1 && w.endsWith("/")) {
            w = w.substring(0, w.length() - 1);
        }
        return w;
    }

    /** 把 root/ 绑定到 manifest 的 workdir；workdir 为 / 时不绑（避免盖住整个 rootfs）。 */
    static List<String> bindsFor(Context ctx, String id, Container c, String workdir) {
        List<String> binds = new ArrayList<String>();
        try {
            if (workdir == null || "/".equals(workdir) || !workdir.startsWith("/")
                    || workdir.contains("..")) {
                return binds;
            }
            File root = rootDir(ctx, id);
            if (!root.isDirectory()) {
                return binds;
            }
            File guest = new File(c.dir(), workdir.replaceFirst("^/", ""));
            guest.mkdirs();      // 挂载点（容器里是 rootfs 内的空目录）
            binds.add(root.getAbsolutePath() + ":" + workdir);
            // 数据目录单独挂：升级替换 root/ 时 data 不丢
            try {
                File data = dataDir(ctx, id);
                data.mkdirs();
                File dataGuest = new File(guest, "data");
                dataGuest.mkdirs();
                binds.add(data.getAbsolutePath() + ":" + workdir + "/data");
            } catch (Throwable ignored) {
            }
        } catch (Throwable ignored) {
        }
        return binds;
    }

    // ---------------------------------------------------------------- 状态文件

    static JSONObject freshState() {
        JSONObject o = new JSONObject();
        try {
            o.put("pid", 0);
            o.put("port", 0);
            o.put("startedAt", 0);
            o.put("status", "stopped");
            o.put("lastError", "");
        } catch (Throwable ignored) {
        }
        return o;
    }

    static String normalizeStatus(JSONObject st) {
        String s = st.optString("status", "stopped");
        if ("running".equals(s) || "installing".equals(s) || "error".equals(s)
                || "stopped".equals(s) || "waiting-protocol".equals(s)
                || "crashed".equals(s) || "sleeping".equals(s)) {
            return s;
        }
        return "stopped";
    }

    static JSONObject readState(Context ctx, String id) {
        JSONObject d = freshState();
        synchronized (LOCK) {
            try {
                File f = stateFile(ctx, id);
                if (!f.exists()) {
                    return d;
                }
                String s = readText(f);
                JSONObject o = new JSONObject(s);
                if (!o.has("pid")) {
                    o.put("pid", 0);
                }
                if (!o.has("port")) {
                    o.put("port", 0);
                }
                if (!o.has("startedAt")) {
                    o.put("startedAt", 0);
                }
                if (!o.has("status")) {
                    o.put("status", "stopped");
                }
                if (!o.has("lastError")) {
                    o.put("lastError", "");
                }
                return o;
            } catch (Throwable t) {
                try {
                    d.put("status", "error");
                    d.put("lastError", "状态文件损坏：" + t);
                } catch (Throwable ignored) {
                }
                return d;
            }
        }
    }

    static void writeState(Context ctx, String id, JSONObject st) {
        synchronized (LOCK) {
            writeStateRaw(ctx, id, st);
        }
    }

    static void writeStateRaw(Context ctx, String id, JSONObject st) {
        try {
            File f = stateFile(ctx, id);
            File parent = f.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            File tmp = new File(parent, ".state.json.tmp");
            writeText(tmp, st.toString());
            if (!tmp.renameTo(f)) {
                writeText(f, st.toString());
                tmp.delete();
            }
        } catch (Throwable ignored) {
        }
    }

    static void setErrorState(Context ctx, String id, String msg) {
        try {
            JSONObject st = readState(ctx, id);
            st.put("status", "error");
            st.put("pid", 0);
            st.put("startedAt", 0);
            st.put("lastError", tail(msg, 400));
            writeState(ctx, id, st);
        } catch (Throwable ignored) {
        }
    }



    /** 把宿主的模型配置写进框架配置（框架用 inherit_model 声明映射路径）。 */
    static void applyHostModel(android.content.Context ctx, String id, JSONObject mf) {
        try {
            JSONObject cfg = configBlock(ctx, id, mf);
            if (cfg == null) {
                return;
            }
            JSONObject map = cfg.optJSONObject("inherit_model");
            if (map == null) {
                return;
            }
            String rel = strOf(cfg.opt("file")).trim();
            if (rel.length() == 0) {
                return;
            }
            File f = resolveConfigFile(ctx, id, rel);
            JSONObject target = new JSONObject();
            if (f.isFile() && f.length() > 0) {
                String old = readText(f).trim();
                if (old.length() > 0) {
                    try {
                        target = new JSONObject(old);
                    } catch (Throwable t) {
                        return;      // 配置文件坏了就别乱写，交给用户处理
                    }
                }
            }
            // 用户手动关闭"跟随宿主"时不注入
            Object follow = getPath(target, "arkstar.follow_host_model");
            if (follow instanceof Boolean && !((Boolean) follow).booleanValue()) {
                android.util.Log.i("botagent", "FW 模型：用户选择自定义，跳过注入 " + id);
                return;
            }
            JSONObject host = readJson(new File(ctx.getFilesDir(), "aibot/config.json"));
            if (host == null) {
                return;
            }
            String hBase = strOf(host.opt("base_url")).trim();
            String hKey = strOf(host.opt("api_key")).trim();
            String hModel = strOf(host.opt("model")).trim();
            if (hBase.endsWith("/chat/completions")) {
                hBase = hBase.substring(0, hBase.length() - "/chat/completions".length());
            }
            if (hBase.endsWith("/")) {
                hBase = hBase.substring(0, hBase.length() - 1);
            }
            int n = 0;
            String pBase = strOf(map.opt("base_url")).trim();
            String pKey = strOf(map.opt("api_key")).trim();
            String pModel = strOf(map.opt("model")).trim();
            if (pBase.length() > 0 && hBase.length() > 0) {
                putPath(target, pBase, hBase);
                n++;
            }
            if (pKey.length() > 0 && hKey.length() > 0) {
                putPath(target, pKey, hKey);
                n++;
            }
            if (pModel.length() > 0 && hModel.length() > 0) {
                putPath(target, pModel, hModel);
                n++;
            }
            if (n > 0) {
                writeConfigAtomic(f, target.toString(2));
                android.util.Log.i("botagent", "FW 模型已跟随宿主：" + id + "（" + n + " 项）");
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW 注入宿主模型失败 " + t);
        }
    }

    // ---------------------------------------------------------------- 路径读写

    /** 取配置块：manifest.config，或框架包内的 console.json（更灵活，随框架升级）。 */
    static JSONObject configBlock(Context ctx, String id, JSONObject mf) {
        try {
            JSONObject cfg = mf == null ? null : mf.optJSONObject("config");
            if (cfg != null && strOf(cfg.opt("file")).trim().length() > 0) {
                return cfg;
            }
            File alt = new File(rootDir(ctx, id), "console.json");
            if (alt.isFile()) {
                JSONObject altCfg = readJson(alt);
                if (altCfg != null && strOf(altCfg.opt("file")).trim().length() > 0) {
                    return altCfg;
                }
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    /** 把 groups 或 fields 统一摊平成 fields 数组（groups 优先）。 */
    static JSONArray flatFields(JSONObject cfg) {
        JSONArray out = new JSONArray();
        if (cfg == null) {
            return out;
        }
        JSONArray groups = cfg.optJSONArray("groups");
        if (groups != null && groups.length() > 0) {
            for (int i = 0; i < groups.length(); i++) {
                JSONObject g = groups.optJSONObject(i);
                JSONArray fs = g == null ? null : g.optJSONArray("fields");
                if (fs == null) {
                    continue;
                }
                for (int j = 0; j < fs.length(); j++) {
                    JSONObject f = fs.optJSONObject(j);
                    if (f != null) {
                        out.put(f);
                    }
                }
            }
            return out;
        }
        JSONArray fields = cfg.optJSONArray("fields");
        return fields == null ? out : fields;
    }

    /** 按 "a.b.0.c" 取值。 */
    static Object getPath(JSONObject root, String path) {
        try {
            Object cur = root;
            for (String seg : path.split("\\.")) {
                if (cur instanceof JSONObject) {
                    JSONObject o = (JSONObject) cur;
                    if (!o.has(seg)) {
                        return null;
                    }
                    cur = o.opt(seg);
                } else if (cur instanceof JSONArray) {
                    int idx = Integer.parseInt(seg);
                    JSONArray a = (JSONArray) cur;
                    if (idx < 0 || idx >= a.length()) {
                        return null;
                    }
                    cur = a.opt(idx);
                } else {
                    return null;
                }
            }
            return cur;
        } catch (Throwable t) {
            return null;
        }
    }

    /** 按 "a.b.0.c" 写入；中间缺失的对象/数组自动创建。 */
    static void putPath(JSONObject root, String path, Object val) throws Exception {
        String[] segs = path.split("\\.");
        Object cur = root;
        for (int i = 0; i < segs.length - 1; i++) {
            String seg = segs[i];
            boolean nextIsIndex = segs[i + 1].matches("\\d+");
            if (cur instanceof JSONObject) {
                JSONObject o = (JSONObject) cur;
                if (!o.has(seg)) {
                    o.put(seg, nextIsIndex ? new JSONArray() : new JSONObject());
                }
                Object nxt = o.opt(seg);
                if (!(nxt instanceof JSONObject) && !(nxt instanceof JSONArray)) {
                    o.put(seg, nextIsIndex ? new JSONArray() : new JSONObject());
                }
                cur = o.opt(seg);
            } else if (cur instanceof JSONArray) {
                JSONArray a = (JSONArray) cur;
                int idx = Integer.parseInt(seg);
                while (a.length() <= idx) {
                    a.put(JSONObject.NULL);
                }
                Object nxt = a.opt(idx);
                if (!(nxt instanceof JSONObject) && !(nxt instanceof JSONArray)) {
                    nxt = nextIsIndex ? new JSONArray() : new JSONObject();
                    a.put(idx, nxt);
                }
                cur = nxt;
            } else {
                throw new Exception("路径中间段不是对象/数组：" + path);
            }
        }
        String last = segs[segs.length - 1];
        if (cur instanceof JSONObject) {
            ((JSONObject) cur).put(last, val);
        } else if (cur instanceof JSONArray) {
            JSONArray a = (JSONArray) cur;
            int idx = Integer.parseInt(last);
            while (a.length() <= idx) {
                a.put(JSONObject.NULL);
            }
            a.put(idx, val);
        } else {
            throw new Exception("路径最后一段无法写入：" + path);
        }
    }

    // ---------------------------------------------------------------- 配置项

    /** manifest 里是否有可渲染的 config（file + 至少一个 field）。 */
    static boolean hasConfig(android.content.Context ctx, String id, JSONObject mf) {
        try {
            JSONObject cfg = configBlock(ctx, id, mf);
            if (cfg == null) {
                return false;
            }
            JSONArray fields = flatFields(cfg);
            return strOf(cfg.opt("file")).trim().length() > 0 && fields.length() > 0;
        } catch (Throwable t) {
            return false;
        }
    }

    /**
     * 读 manifest 的 config 节，返回给页面的表单结构：
     * {"ok":true,"file":"data/demo.json","fields":[...]}。
     * 没有 config（或 file/fields 不完整）时返回 {"ok":false,"err":"该框架没有配置项"}。
     */
    public static JSONObject configSchema(Context ctx, String id) {
        JSONObject out = new JSONObject();
        try {
            out.put("ok", false);
            if (!safeId(id)) {
                out.put("err", "无效的框架 id");
                return out;
            }
            JSONObject mf = readJson(manifestFile(ctx, id));
            if (mf == null) {
                out.put("err", "还没安装，读不到 manifest.json");
                return out;
            }
            JSONObject cfg = configBlock(ctx, id, mf);
            JSONArray fields = flatFields(cfg);
            String rel = cfg == null ? "" : strOf(cfg.opt("file")).trim();
            if (cfg == null || rel.length() == 0 || fields.length() == 0) {
                out.put("err", "该框架没有配置项");
                return out;
            }
            resolveConfigFile(ctx, id, rel);   // 只做路径校验，文件不存在也允许
            out.put("ok", true);
            out.put("file", rel);
            out.put("fields", fields);
            JSONArray groups = cfg.optJSONArray("groups");
            if (groups != null && groups.length() > 0) {
                out.put("groups", groups);
            }
        } catch (Throwable t) {
            try {
                out.put("ok", false);
                out.put("err", "读取配置结构失败：" + msgOf(t));
            } catch (Throwable ignored) {
            }
        }
        return out;
    }

    /**
     * 读 config.file；文件不存在时用 fields[].default 拼 values。
     * password 只回 {"__set__":true/false}，不回明文。
     */
    public static JSONObject configGet(Context ctx, String id) {
        JSONObject out = new JSONObject();
        try {
            out.put("ok", false);
            if (!safeId(id)) {
                out.put("err", "无效的框架 id");
                return out;
            }
            JSONObject mf = readJson(manifestFile(ctx, id));
            if (mf == null) {
                out.put("err", "还没安装，读不到 manifest.json");
                return out;
            }
            JSONObject cfg = configBlock(ctx, id, mf);
            JSONArray fields = flatFields(cfg);
            String rel = cfg == null ? "" : strOf(cfg.opt("file")).trim();
            if (cfg == null || rel.length() == 0 || fields.length() == 0) {
                out.put("err", "该框架没有配置项");
                return out;
            }
            File f = resolveConfigFile(ctx, id, rel);
            boolean exists = f.isFile();
            JSONObject saved = null;
            if (exists) {
                String txt = readText(f).trim();
                if (txt.length() > 0) {
                    try {
                        saved = new JSONObject(txt);
                    } catch (Throwable t) {
                        out.put("err", "配置文件不是合法 JSON（" + rel + "）：" + msgOf(t));
                        return out;
                    }
                }
            }
            JSONObject values = new JSONObject();
            for (int i = 0; i < fields.length(); i++) {
                JSONObject fd = fields.optJSONObject(i);
                if (fd == null) {
                    continue;
                }
                String key = strOf(fd.opt("key")).trim();
                if (key.length() == 0) {
                    continue;
                }
                String type = normType(strOf(fd.opt("type")));
                Object rawSaved = saved == null ? null : getPath(saved, key);
                boolean hasSaved = rawSaved != null;
                Object raw = hasSaved ? rawSaved : fd.opt("default");
                if ("password".equals(type)) {
                    JSONObject pv = new JSONObject();
                    // 只有配置文件里明确写了非空值才算"已设置"
                    pv.put("__set__", hasSaved && strOf(raw).length() > 0);
                    values.put(key, pv);
                } else if ("number".equals(type)) {
                    values.put(key, numberOf(raw, fd.opt("default")));
                } else if ("switch".equals(type)) {
                    values.put(key, boolOf(raw, fd.opt("default")));
                } else {
                    values.put(key, strOf(raw));
                }
            }
            out.put("ok", true);
            out.put("values", values);
            out.put("file", rel);
            out.put("exists", exists);
        } catch (Throwable t) {
            try {
                out.put("ok", false);
                out.put("err", "读取配置失败：" + msgOf(t));
            } catch (Throwable ignored) {
            }
        }
        return out;
    }

    /**
     * 只接受 schema 里声明过的 key：number 转数字、switch 转布尔、
     * 空 password 视为"不修改"；未声明的 key 直接忽略。
     */
    public static JSONObject configSet(Context ctx, String id, String json) {
        JSONObject out = new JSONObject();
        try {
            out.put("ok", false);
            if (!safeId(id)) {
                out.put("err", "无效的框架 id");
                return out;
            }
            JSONObject mf = readJson(manifestFile(ctx, id));
            if (mf == null) {
                out.put("err", "还没安装，读不到 manifest.json");
                return out;
            }
            JSONObject cfg = configBlock(ctx, id, mf);
            JSONArray fields = flatFields(cfg);
            String rel = cfg == null ? "" : strOf(cfg.opt("file")).trim();
            if (cfg == null || rel.length() == 0 || fields.length() == 0) {
                out.put("err", "该框架没有配置项");
                return out;
            }
            JSONObject input;
            try {
                input = new JSONObject(json == null ? "" : json);
            } catch (Throwable t) {
                out.put("err", "提交的配置不是合法 JSON");
                return out;
            }
            File f = resolveConfigFile(ctx, id, rel);
            JSONObject next = new JSONObject();
            if (f.isFile() && f.length() > 0) {
                String old = readText(f).trim();
                if (old.length() > 0) {
                    try {
                        next = new JSONObject(old);
                    } catch (Throwable t) {
                        out.put("err", "现有配置文件不是合法 JSON，先修好 " + rel + " 再保存");
                        return out;
                    }
                }
            }
            for (int i = 0; i < fields.length(); i++) {
                JSONObject fd = fields.optJSONObject(i);
                if (fd == null) {
                    continue;
                }
                String key = strOf(fd.opt("key")).trim();
                if (key.length() == 0 || !input.has(key)) {
                    continue;
                }
                String type = normType(strOf(fd.opt("type")));
                String label = strOf(fd.opt("label")).trim();
                if (label.length() == 0) {
                    label = key;
                }
                // 控制台提交的是扁平 map（键=点路径）；也兼容嵌套提交
                Object raw = input.has(key) ? input.opt(key) : getPath(input, key);
                if (raw == null) {
                    continue;
                }
                if ("password".equals(type)) {
                    String s = strOf(raw);
                    if (s.length() == 0) {
                        continue;      // 空 = 不修改
                    }
                    putPath(next, key, s);
                } else if ("number".equals(type)) {
                    Number n = tryNumber(raw);
                    if (n == null) {
                        out.put("err", "「" + label + "」必须是数字");
                        return out;
                    }
                    putPath(next, key, n);
                } else if ("switch".equals(type)) {
                    Boolean b = tryBool(raw);
                    if (b == null) {
                        out.put("err", "「" + label + "」必须是开关值");
                        return out;
                    }
                    putPath(next, key, b.booleanValue());
                } else if ("select".equals(type)) {
                    putPath(next, key, strOf(raw));
                } else {
                    putPath(next, key, strOf(raw));
                }
            }
            writeConfigAtomic(f, next.toString(2));
            out.put("ok", true);
            out.put("file", rel);
            out.put("msg", "已保存，重启框架后生效");
        } catch (Throwable t) {
            try {
                out.put("ok", false);
                out.put("err", "保存配置失败：" + msgOf(t));
            } catch (Throwable ignored) {
            }
        }
        return out;
    }

    /** 规范化并校验 config.file，返回落在 &lt;框架目录&gt; 内的绝对文件。 */
    static File resolveConfigFile(Context ctx, String id, String rel) throws Exception {
        String p = rel == null ? "" : rel.trim().replace('\\', '/');
        if (p.length() == 0) {
            throw new Exception("manifest 没有声明 config.file");
        }
        if (p.startsWith("/") || p.matches("^[A-Za-z]:.*")) {
            throw new Exception("config.file 不能是绝对路径");
        }
        String[] segs = p.split("/");
        for (int i = 0; i < segs.length; i++) {
            if ("..".equals(segs[i])) {
                throw new Exception("config.file 不能包含 ..");
            }
        }
        File base = dir(ctx, id).getCanonicalFile();
        File target = new File(base, p).getCanonicalFile();
        String bp = base.getPath();
        String tp = target.getPath();
        if (!tp.equals(bp) && !tp.startsWith(bp + File.separator)) {
            throw new Exception("config.file 越出了框架目录");
        }
        return target;
    }

    /** 原子写：同目录 tmp + rename，失败再直接写；任何一步失败都抛异常给调用方。 */
    static void writeConfigAtomic(File f, String text) throws Exception {
        File parent = f.getParentFile();
        if (parent != null && !parent.isDirectory() && !parent.mkdirs() && !parent.isDirectory()) {
            throw new Exception("建不了目录 " + parent.getName());
        }
        byte[] data = text == null ? new byte[0] : text.getBytes(StandardCharsets.UTF_8);
        File tmp = new File(parent, f.getName() + ".tmp");
        FileOutputStream out = null;
        try {
            out = new FileOutputStream(tmp);
            out.write(data);
            out.flush();
        } finally {
            closeQuietly(out);
        }
        if (!tmp.renameTo(f)) {
            FileOutputStream direct = null;
            try {
                direct = new FileOutputStream(f);
                direct.write(data);
                direct.flush();
            } finally {
                closeQuietly(direct);
            }
            tmp.delete();
        }
    }

    static String normType(String type) {
        String t = type == null ? "" : type.trim().toLowerCase(Locale.US);
        if ("password".equals(t) || "number".equals(t) || "switch".equals(t)
                || "select".equals(t)) {
            return t;
        }
        return "text";
    }

    static String strOf(Object v) {
        if (v == null || v == JSONObject.NULL) {
            return "";
        }
        return String.valueOf(v);
    }

    static Number tryNumber(Object v) {
        if (v == null || v == JSONObject.NULL) {
            return null;
        }
        double d;
        if (v instanceof Number) {
            d = ((Number) v).doubleValue();
        } else {
            String s = String.valueOf(v).trim();
            if (s.length() == 0) {
                return null;
            }
            try {
                d = Double.parseDouble(s);
            } catch (Throwable t) {
                return null;
            }
        }
        if (Double.isNaN(d) || Double.isInfinite(d)) {
            return null;
        }
        if (d == Math.rint(d) && Math.abs(d) <= 9007199254740992.0d) {
            return Long.valueOf((long) d);
        }
        return Double.valueOf(d);
    }

    static Number numberOf(Object v, Object def) {
        Number n = tryNumber(v);
        if (n == null) {
            n = tryNumber(def);
        }
        return n == null ? Long.valueOf(0) : n;
    }

    static Boolean tryBool(Object v) {
        if (v == null || v == JSONObject.NULL) {
            return null;
        }
        if (v instanceof Boolean) {
            return (Boolean) v;
        }
        if (v instanceof Number) {
            return Boolean.valueOf(((Number) v).doubleValue() != 0);
        }
        String s = String.valueOf(v).trim().toLowerCase(Locale.US);
        if ("true".equals(s) || "1".equals(s) || "on".equals(s) || "yes".equals(s)
                || "是".equals(s)) {
            return Boolean.TRUE;
        }
        if ("false".equals(s) || "0".equals(s) || "off".equals(s) || "no".equals(s)
                || "否".equals(s)) {
            return Boolean.FALSE;
        }
        return null;
    }

    static boolean boolOf(Object v, Object def) {
        Boolean b = tryBool(v);
        if (b == null) {
            b = tryBool(def);
        }
        return b != null && b.booleanValue();
    }

    static String msgOf(Throwable t) {
        if (t == null) {
            return "未知错误";
        }
        String m = t.getMessage();
        if (m == null || m.trim().length() == 0) {
            m = t.getClass().getSimpleName();
        }
        return m;
    }

    public static String errJson(String msg) {
        try {
            JSONObject o = new JSONObject();
            o.put("ok", false);
            o.put("err", msg == null ? "操作失败" : msg);
            return o.toString();
        } catch (Throwable t) {
            return "{\"ok\":false,\"err\":\"操作失败\"}";
        }
    }

    // ---------------------------------------------------------------- 小工具

    static String shq(String s) {
        if (s == null) {
            s = "";
        }
        return "'" + s.replace("'", "'\\''") + "'";
    }

    /** 解析命令尾部的 [FW_RC]N；没有标记返回 Integer.MIN_VALUE。 */
    static int parseRc(String out) {
        if (out == null) {
            return Integer.MIN_VALUE;
        }
        int i = out.lastIndexOf("[FW_RC]");
        if (i < 0) {
            return Integer.MIN_VALUE;
        }
        int j = i + 7;
        int k = j;
        while (k < out.length() && Character.isDigit(out.charAt(k))) {
            k++;
        }
        try {
            return Integer.parseInt(out.substring(j, k));
        } catch (Throwable t) {
            return Integer.MIN_VALUE;
        }
    }

    static String tail(String s, int maxBytes) {
        if (s == null) {
            return "";
        }
        try {
            byte[] b = s.getBytes(StandardCharsets.UTF_8);
            if (b.length <= maxBytes) {
                return s;
            }
            return new String(b, b.length - maxBytes, maxBytes, StandardCharsets.UTF_8);
        } catch (Throwable t) {
            return s.length() > maxBytes ? s.substring(s.length() - maxBytes) : s;
        }
    }

    /** 截断到 maxChars 字：保留头尾（超长输出头尾都重要，中间打省略标记）。 */
    static String clip(String s, int maxChars) {
        if (s == null) {
            return "";
        }
        if (maxChars <= 0 || s.length() <= maxChars) {
            return s;
        }
        int half = Math.max(1, maxChars / 2);
        int headLen = Math.min(half, s.length());
        int tailLen = Math.min(maxChars - headLen, s.length() - headLen);
        return s.substring(0, headLen) + "\n…(截断 "
                + (s.length() - maxChars) + " 字)…\n"
                + s.substring(s.length() - tailLen);
    }

    /** 读文件并截断；大文件只读头尾各 maxChars/4 字节，避免把超大输出读进内存。 */
    static String readClip(File f, int maxChars) {
        try {
            if (f == null || !f.isFile() || f.length() == 0) {
                return "";
            }
            long len = f.length();
            if (len <= (long) maxChars * 8L) {
                return clip(readText(f), maxChars);
            }
            int edge = Math.max(2048, maxChars / 4);
            byte[] hb = new byte[edge];
            byte[] tb = new byte[edge];
            java.io.RandomAccessFile raf = new java.io.RandomAccessFile(f, "r");
            try {
                raf.readFully(hb);
                raf.seek(len - edge);
                raf.readFully(tb);
            } finally {
                closeQuietly(raf);
            }
            String head = new String(hb, StandardCharsets.UTF_8);
            String tailText = new String(tb, StandardCharsets.UTF_8);
            return clip(head + "\n…(截断)…\n" + tailText, maxChars);
        } catch (Throwable t) {
            return "";
        }
    }

    static JSONObject readJson(File f) {
        try {
            if (f == null || !f.exists() || f.length() == 0) {
                return null;
            }
            return new JSONObject(readText(f));
        } catch (Throwable t) {
            return null;
        }
    }

    static String readText(File f) {
        InputStream in = null;
        try {
            in = new FileInputStream(f);
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            byte[] b = new byte[8192];
            int n;
            while ((n = in.read(b)) > 0) {
                bo.write(b, 0, n);
            }
            return new String(bo.toByteArray(), StandardCharsets.UTF_8);
        } catch (Throwable t) {
            return "";
        } finally {
            closeQuietly(in);
        }
    }

    static void writeText(File f, String s) {
        writeBytes(f, s == null ? new byte[0] : s.getBytes(StandardCharsets.UTF_8));
    }

    static void writeBytes(File f, byte[] b) {
        FileOutputStream out = null;
        try {
            File parent = f.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            out = new FileOutputStream(f);
            out.write(b);
        } catch (Throwable ignored) {
        } finally {
            closeQuietly(out);
        }
    }

    static boolean assetExists(Context ctx, String path) {
        android.content.res.AssetFileDescriptor fd = null;
        try {
            fd = ctx.getAssets().openFd(path);
            return true;
        } catch (Throwable ignored) {
        } finally {
            try {
                if (fd != null) {
                    fd.close();
                }
            } catch (Throwable ignored) {
            }
        }
        InputStream in = null;
        try {
            in = ctx.getAssets().open(path);
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            closeQuietly(in);
        }
    }

    static long assetLength(Context ctx, String path) {
        android.content.res.AssetFileDescriptor fd = null;
        try {
            fd = ctx.getAssets().openFd(path);
            long n = fd.getLength();
            return n > 0 ? n : 0;
        } catch (Throwable t) {
            return 0;
        } finally {
            try {
                if (fd != null) {
                    fd.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    static byte[] assetBytes(Context ctx, String path) {
        InputStream in = null;
        try {
            in = ctx.getAssets().open(path);
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            byte[] b = new byte[8192];
            int n;
            while ((n = in.read(b)) > 0) {
                bo.write(b, 0, n);
            }
            return bo.toByteArray();
        } catch (Throwable t) {
            return null;
        } finally {
            closeQuietly(in);
        }
    }



    /** 宽松查找：先精确，再按后缀匹配（防条目名前缀/编码差异）。 */
    static java.util.zip.ZipEntry findEntryLoose(java.util.zip.ZipFile zf, String name) {
        java.util.zip.ZipEntry e = zf.getEntry(name);
        if (e != null) {
            return e;
        }
        String tail = name.startsWith("assets/") ? name.substring(7) : name;
        String tailNorm = tail.replace('\\', '/');
        java.util.Enumeration<? extends java.util.zip.ZipEntry> en = zf.entries();
        while (en.hasMoreElements()) {
            java.util.zip.ZipEntry x = en.nextElement();
            String n = x.getName();
            String nn = n.replace('\\', '/');
            if (nn.endsWith("/" + tailNorm) || nn.equals(tailNorm)) {
                return x;
            }
        }
        return null;
    }

    /** 只从 APK zip 读：AssetManager 的 asset 索引对包文件不可靠。 */
    static InputStream openAsset(Context ctx, String path) throws Exception {
        try {
            java.io.File apk = new java.io.File(ctx.getApplicationInfo().sourceDir);
            java.util.zip.ZipFile zf = new java.util.zip.ZipFile(apk);
            java.util.zip.ZipEntry e = findEntryLoose(zf, "assets/" + path);
            if (e == null) {
                StringBuilder sb = new StringBuilder();
                java.util.Enumeration<? extends java.util.zip.ZipEntry> en = zf.entries();
                int shown = 0;
                while (en.hasMoreElements() && shown < 5) {
                    String nm = en.nextElement().getName();
                    if (nm.indexOf("frameworks") >= 0) {
                        sb.append(nm).append(" ");
                        shown++;
                    }
                }
                zf.close();
                throw new java.io.FileNotFoundException("APK 内没有 assets/" + path
                        + " | apk=" + apk.getAbsolutePath() + " | 相关条目: " + sb);
            }
            return new ZipStream(zf, zf.getInputStream(e));
        } catch (Throwable first) {
            android.util.Log.i("botagent", "FW zip 读取失败 " + path + " : " + first);
            throw new java.io.FileNotFoundException(String.valueOf(first));
        }
    }

    /** 老的 AssetManager 版本，保留备用。 */
    static InputStream openAssetLegacy(Context ctx, String path) throws Exception {
        try {
            return ctx.getAssets().open(path);
        } catch (Throwable first) {
            java.util.zip.ZipFile zf = new java.util.zip.ZipFile(
                    new java.io.File(ctx.getApplicationInfo().sourceDir));
            java.util.zip.ZipEntry e = zf.getEntry("assets/" + path);
            if (e == null) {
                zf.close();
                throw first;
            }
            // 注意：zip 关闭后流不可用，这里用一个包装流延迟关闭
            return new ZipStream(zf, zf.getInputStream(e));
        }
    }

    static boolean copyAssetTo(Context ctx, String path, File dst) {
        InputStream in = null;
        FileOutputStream out = null;
        try {
            in = openAsset(ctx, path);
            out = new FileOutputStream(dst);
            byte[] b = new byte[65536];
            int n;
            long got = 0;
            while ((n = in.read(b)) > 0) {
                out.write(b, 0, n);
                got += n;
            }
            return got > 0;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW 资产读取失败 " + path + " : " + t);
            try {
                dst.delete();
            } catch (Throwable ignored) {
            }
            return false;
        } finally {
            closeQuietly(in);
            closeQuietly(out);
        }
    }

    static void deleteTree(File f) {
        try {
            if (f == null || !f.exists()) {
                return;
            }
            if (f.isDirectory() && !isSymlink(f)) {
                File[] kids = f.listFiles();
                if (kids != null) {
                    for (File k : kids) {
                        deleteTree(k);
                    }
                }
            }
            f.delete();
        } catch (Throwable ignored) {
        }
    }

    static boolean isSymlink(File f) {
        try {
            return java.nio.file.Files.isSymbolicLink(f.toPath());
        } catch (Throwable t) {
            return false;
        }
    }

    static void closeQuietly(java.io.Closeable c) {
        try {
            if (c != null) {
                c.close();
            }
        } catch (Throwable ignored) {
        }
    }
}


/** 包着 zip 输入流，close 时同时关闭 ZipFile。 */
class ZipStream extends java.io.FilterInputStream {

    private final java.util.zip.ZipFile zf;

    ZipStream(java.util.zip.ZipFile z, java.io.InputStream in) {
        super(in);
        this.zf = z;
    }

    public void close() throws java.io.IOException {
        try {
            super.close();
        } catch (java.io.IOException ignored) {
        }
        try {
            zf.close();
        } catch (java.io.IOException ignored) {
        }
    }
}

