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
            for (String id : names) {
                try {
                    if (!safeId(id)) {
                        continue;
                    }
                    JSONObject mf = readJson(manifestFile(ctx, id));
                    if (mf == null) {
                        continue;
                    }
                    JSONObject st = readState(ctx, id);
                    String status = normalizeStatus(st);
                    long pid = st.optLong("pid", 0);
                    if ("running".equals(status) && pid > 0 && !alive(pid)) {
                        status = "stopped";
                    }
                    JSONObject o = new JSONObject();
                    o.put("id", id);
                    o.put("name", mf.optString("name", id));
                    o.put("version", mf.optString("version", ""));
                    o.put("status", status);
                    o.put("port", st.optInt("port", 0));
                    o.put("installed", true);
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

    /** 解包 assets/frameworks/&lt;id&gt;.tar.gz → root/，再执行 manifest.install.steps[]。 */
    public static String install(Context ctx, String id, Container c) {
        try {
            if (!safeId(id)) {
                return "安装失败：无效的框架 id";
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

            // 1) manifest：assets 骨架 > 本地旧 manifest > 包内 manifest.json（解包后覆盖）
            JSONObject mf = null;
            byte[] ab = assetBytes(ctx, ASSET_DIR + "/" + id + ".manifest.json");
            if (ab != null) {
                mf = new JSONObject(new String(ab, StandardCharsets.UTF_8));
                writeBytes(manifestFile(ctx, id), ab);
            }
            if (mf == null) {
                mf = readJson(manifestFile(ctx, id));
            }

            // 2) 解包
            File tmp = new File(ctx.getCacheDir(), "fw_" + id + ".tar.gz");
            tmp.delete();
            String[] pkgNames = {id + ".tar.gz", id + ".fwpkg", id + ".tar", id + ".zip"};
            boolean hasPkg = false;
            String usedName = "";
            for (String pn : pkgNames) {
                if (copyAssetTo(ctx, ASSET_DIR + "/" + pn, tmp)) {
                    hasPkg = true;
                    usedName = pn;
                    break;
                }
            }
            if (hasPkg) {
                android.util.Log.i("botagent", "FW 使用安装包 " + usedName);
            }
            if (!hasPkg) {
                tmp.delete();
                String err = "缺少安装包 assets/" + ASSET_DIR + "/" + id
                        + ".tar.gz（把真实框架包放进去再装）";
                setErrorState(ctx, id, err);
                return "安装失败：" + err;
            }
            deleteTree(root);
            if (!root.mkdirs() && !root.isDirectory()) {
                tmp.delete();
                setErrorState(ctx, id, "建不了 root 目录");
                return "安装失败：建不了 root 目录";
            }
            int n;
            try {
                n = TarExtractor.extract(tmp, root, null);
            } catch (Throwable t) {
                tmp.delete();
                setErrorState(ctx, id, "解包失败：" + t);
                return "安装失败：解包失败 " + t;
            }
            tmp.delete();
            if (n <= 0) {
                setErrorState(ctx, id, "安装包解压结果为空");
                return "安装失败：安装包解压结果为空";
            }
            if (mf == null) {
                mf = readJson(new File(root, "manifest.json"));
            }
            if (mf == null) {
                setErrorState(ctx, id, "安装包和 assets 里都没有 manifest.json");
                return "安装失败：安装包和 assets 里都没有 manifest.json";
            }
            // 包内 manifest 优先于 assets 里的骨架；装完统一写一份到框架目录
            JSONObject embeddedManifest = readJson(new File(root, "manifest.json"));
            if (embeddedManifest != null) {
                mf = embeddedManifest;
            }
            writeText(manifestFile(ctx, id), mf.toString(2));

            // 3) 执行 install.steps[]
            String workdir = workdirOf(mf);
            if (workdir.contains("..")) {
                String err = "manifest 的 run.workdir 非法：" + workdir;
                setErrorState(ctx, id, err);
                return "安装失败：" + err;
            }
            List<String> binds = bindsFor(ctx, id, c, workdir);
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
                int sec = timeout > 0 ? Math.min(timeout, 3600) : 600;
                // 外层 timeout 保证命令一定会返回；标记里带退出码，c.run 本身不给码。
                String wrapped = "timeout " + sec + " /bin/sh -c " + shq(step)
                        + "; __fwrc=$?; echo \"[FW_RC]$__fwrc\"";
                String out = c.run(new String[]{"/bin/sh", "-c", wrapped}, sec + 20, null, binds);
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

            JSONObject ok = freshState();
            ok.put("status", "stopped");
            writeState(ctx, id, ok);
            return "安装完成";
        } catch (Throwable t) {
            try {
                setErrorState(ctx, id, "安装异常：" + t);
            } catch (Throwable ignored) {
            }
            return "安装失败：" + t;
        }
    }

    // ---------------------------------------------------------------- 启动

    /** 分配端口 → 生成 run.sh → 后台 proot 启动 run.cmd，输出进 logs/run.log。 */
    public static String start(Context ctx, String id, Container c) {
        try {
            if (!safeId(id)) {
                return "启动失败：无效的框架 id";
            }
            JSONObject mf = readJson(manifestFile(ctx, id));
            if (mf == null) {
                return "启动失败：还没安装";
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

            PortPlan plan = allocPorts(mf, st);
            JSONArray declared = mf.optJSONArray("ports");
            if (declared != null && plan.map.length() < declared.length()) {
                return "启动失败：端口分配失败（默认端口起 " + PORT_SPAN + " 个都被占用）";
            }
            int port = plan.primary;
            String realCmd = cmd.replace("${PORT}", port > 0 ? String.valueOf(port) : "");

            // run.sh 落在框架目录；内容在容器里执行
            StringBuilder sh = new StringBuilder(256);
            sh.append("#!/bin/sh\n");
            sh.append("cd ").append(shq(workdir))
              .append(" || { echo \"[FW] workdir 不存在: ").append(workdir)
              .append("\"; exit 3; }\n");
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
            writeState(ctx, id, ns);

            Thread t = new Thread(new Runner(ctx, id, c, workdir, port), "fw-" + id);
            t.setDaemon(true);
            t.start();
            return "启动中…";
        } catch (Throwable t) {
            try {
                setErrorState(ctx, id, "启动异常：" + t);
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
            if (!safeId(id)) {
                out.put("lastError", "无效的框架 id");
                return out;
            }
            JSONObject mf = readJson(manifestFile(ctx, id));
            JSONObject st = readState(ctx, id);
            String status = normalizeStatus(st);
            long pid = st.optLong("pid", 0);
            int port = st.optInt("port", 0);
            long startedAt = st.optLong("startedAt", 0);

            // App 被杀 / 进程崩溃后，状态文件可能还写着 running
            if ("running".equals(status) && pid > 0 && !alive(pid)) {
                status = "stopped";
                st.put("status", "stopped");
                st.put("pid", 0);
                st.put("startedAt", 0);
                st.put("lastError", "进程已退出（pid " + pid + "）");
                writeState(ctx, id, st);
                startedAt = 0;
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
    static PortPlan allocPorts(JSONObject mf, JSONObject st) throws Exception {
        PortPlan plan = new PortPlan();
        Set<Integer> used = new HashSet<Integer>();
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

    // ---------------------------------------------------------------- 后台启动线程

    /**
     * 命名线程（不用匿名内部类）：启动 proot，等脚本写回 pid，随后把输出实时写进
     * logs/run.log，进程退出时更新 .state.json。
     */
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
                            s.put("status", "error");
                            s.put("lastError", "进程退出码 " + rc);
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
                || "stopped".equals(s)) {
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

