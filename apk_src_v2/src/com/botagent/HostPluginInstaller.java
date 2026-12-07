package com.botagent;

import android.content.Context;

import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** 宿主侧安装 AstrBot 插件：下载 zip → 解压 → 容器内装依赖，不启动框架。 */
final class HostPluginInstaller {

    private HostPluginInstaller() {
    }

    private static final Object LOCK = new Object();
    private static volatile boolean busy = false;
    private static volatile String curName = "";
    private static volatile String phase = "idle";
    private static volatile String logText = "";
    private static volatile long startedAt = 0L;

    static JSONObject state() {
        JSONObject o = new JSONObject();
        try {
            synchronized (LOCK) {
                o.put("busy", busy);
                o.put("name", curName);
                o.put("phase", phase);
                o.put("elapsedMs", startedAt > 0
                        ? System.currentTimeMillis() - startedAt : 0L);
                o.put("log", logText);
            }
        } catch (Throwable ignored) {
        }
        return o;
    }

    static JSONObject install(Context ctx, String marketId, String name,
                              String downloadUrl, String repo) {
        JSONObject res = new JSONObject();
        synchronized (LOCK) {
            if (busy) {
                try {
                    res.put("ok", false);
                    res.put("error", "正在安装 " + curName + "，请稍候");
                } catch (Throwable ignored) {
                }
                return res;
            }
            busy = true;
            curName = name == null ? "" : name;
            phase = "download";
            startedAt = System.currentTimeMillis();
            logText = "";
        }
        File tmpZip = null;
        File tmpDir = null;
        File backup = null;
        try {
            if (name == null || !name.matches("[A-Za-z0-9_.-]{1,100}")) {
                return fail("插件名非法");
            }
            File data = Frameworks.dataDir(ctx, "astrbot");
            File plugins = new File(data, "plugins");
            plugins.mkdirs();

            Container c = new Container(ctx);
            if (!c.ready()) {
                return fail("容器未就绪，请先完成初始化");
            }

            tmpZip = new File(ctx.getCacheDir(), "plugin_" + name + ".zip");
            tmpZip.delete();
            String err = downloadAny(downloadUrl, repo, tmpZip);
            if (err != null) {
                return fail("下载失败：" + err);
            }
            phase = "unpack";
            note("zip 下载完成 " + tmpZip.length() + " 字节");
            tmpDir = new File(ctx.getCacheDir(), "plugin_" + name + "_unpack");
            Frameworks.deleteTree(tmpDir);
            tmpDir.mkdirs();
            int n = unzip(tmpZip, tmpDir);
            if (n <= 0) {
                return fail("zip 解压为空或不可解");
            }
            cleanJunk(tmpDir);
            File src = singleRoot(tmpDir);
            String[] meta = readMetadata(src);
            if (meta == null) {
                return fail("不是合法 AstrBot 插件：metadata.yaml 缺失或 name/desc/version/author 为空");
            }
            String dirName = meta[0];
            if (!dirName.matches("[A-Za-z_][A-Za-z0-9_]*") || isPythonKeyword(dirName)) {
                return fail("metadata.name 不是合法 Python 标识符：" + dirName);
            }
            if (!hasEntry(src, dirName) && !hasEntry(src, src.getName())) {
                return fail("插件缺少 main.py 或 " + dirName + ".py");
            }
            File target = new File(plugins, dirName);
            File backupDir = new File(data, ".plugin_backups");
            backupDir.mkdirs();
            if (target.isDirectory()) {
                backup = new File(backupDir, dirName + "."
                        + System.currentTimeMillis() / 1000);
                if (!target.renameTo(backup)) {
                    return fail("旧目录备份失败：" + target);
                }
            }
            boolean moved = src.renameTo(target);
            if (!moved) {
                try {
                    Frameworks.copyTree(src, target);
                    Frameworks.deleteTree(src);
                } catch (Throwable t) {
                    rollback(target, backup);
                    return fail("解压到插件目录失败：" + t);
                }
            }
            int files = countFiles(target);
            note("已解压 " + files + " 个文件到 " + target);

            boolean deps = false;
            String depLog = "";
            File req = new File(target, "requirements.txt");
            if (req.isFile()) {
                phase = "deps";
                note("安装依赖 requirements.txt…");
                depLog = runDeps(ctx, c, data, dirName);
                deps = depLog != null && !depLog.contains("安装依赖失败");
                if (!deps) {
                    rollback(target, backup);
                    return fail(depLog == null ? "依赖安装失败" : depLog);
                }
                note(depLog == null ? "依赖步骤无输出" : tail(depLog, 800));
            } else {
                deps = true;
            }
            phase = "done";
            IdleManager.touch(ctx, "astrbot");
            JSONObject o = new JSONObject();
            o.put("ok", true);
            o.put("dir", dirName);
            o.put("files", files);
            o.put("deps", deps);
            o.put("needs_restart", true);
            o.put("log", depLog == null ? "" : tail(depLog, 2000));
            return o;
        } catch (Throwable t) {
            return fail("安装异常：" + t);
        } finally {
            if (tmpZip != null) {
                tmpZip.delete();
            }
            if (tmpDir != null) {
                Frameworks.deleteTree(tmpDir);
            }
            synchronized (LOCK) {
                busy = false;
                phase = "idle";
            }
        }
    }

    private static JSONObject fail(String msg) {
        JSONObject o = new JSONObject();
        try {
            o.put("ok", false);
            o.put("error", msg);
            note(msg);
        } catch (Throwable ignored) {
        }
        return o;
    }

    private static void note(String s) {
        synchronized (LOCK) {
            logText = s == null ? "" : s;
            if (startedAt > 0) {
                // 保留供 state 查询
            }
        }
        android.util.Log.i("botagent", "HOSTPLUGIN " + s);
    }

    private static String downloadAny(String url, String repo, File out) {
        ArrayList<String> cands = new ArrayList<String>();
        if (url != null && url.trim().length() > 0) {
            cands.add(url.trim());
        }
        String r = repo == null ? "" : repo.trim();
        while (r.endsWith("/")) {
            r = r.substring(0, r.length() - 1);
        }
        if (r.matches("https?://github\\.com/[^/]+/[^/]+")) {
            cands.add(r + "/archive/refs/heads/main.zip");
            cands.add(r + "/archive/refs/heads/master.zip");
        }
        ArrayList<String> all = new ArrayList<String>();
        HashSet<String> seen = new HashSet<String>();
        for (String u : cands) {
            String[] variants = {u, "https://ghfast.top/" + u,
                    "https://gh-proxy.com/" + u, "https://ghproxy.net/" + u};
            for (String v : variants) {
                if (seen.add(v)) {
                    all.add(v);
                }
            }
        }
        String last = "";
        for (String u : all) {
            note("尝试下载 " + u);
            String e = download(u, out);
            if (e == null && validZip(out)) {
                note("下载成功 " + u);
                return null;
            }
            if (e != null) {
                last = e;
            }
            out.delete();
        }
        return last.length() > 0 ? last : "所有下载源均失败";
    }

    private static String download(String url, File out) {
        HttpURLConnection conn = null;
        FileOutputStream fos = null;
        try {
            conn = (HttpURLConnection) new URL(url).openConnection();
            conn.setConnectTimeout(30000);
            conn.setReadTimeout(180000);
            conn.setInstanceFollowRedirects(true);
            int code = conn.getResponseCode();
            if (code < 200 || code >= 300) {
                return "HTTP " + code;
            }
            InputStream in = new BufferedInputStream(conn.getInputStream(), 1 << 16);
            fos = new FileOutputStream(out);
            byte[] b = new byte[1 << 16];
            int n;
            while ((n = in.read(b)) > 0) {
                fos.write(b, 0, n);
            }
            in.close();
            return null;
        } catch (Throwable t) {
            return String.valueOf(t);
        } finally {
            try {
                if (fos != null) {
                    fos.close();
                }
            } catch (Throwable ignored) {
            }
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private static boolean validZip(File f) {
        ZipInputStream z = null;
        try {
            z = new ZipInputStream(new java.io.FileInputStream(f));
            return z.getNextEntry() != null;
        } catch (Throwable t) {
            return false;
        } finally {
            try {
                if (z != null) {
                    z.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    private static int unzip(File zip, File dst) throws Exception {
        ZipInputStream z = new ZipInputStream(new BufferedInputStream(
                new java.io.FileInputStream(zip), 1 << 16));
        int n = 0;
        byte[] b = new byte[1 << 16];
        ZipEntry e;
        String base = dst.getCanonicalPath() + File.separator;
        while ((e = z.getNextEntry()) != null) {
            String en = e.getName() == null ? "" : e.getName().replace('\\', '/');
            if (en.startsWith("__MACOSX/") || en.contains("/__MACOSX/")
                    || en.endsWith(".DS_Store") || en.contains("/.DS_Store")
                    || en.startsWith("__pycache__/") || en.contains("/__pycache__/")) {
                z.closeEntry();
                continue;
            }
            File out = new File(dst, en);
            String can = out.getCanonicalPath();
            if (!can.startsWith(base)) {
                continue;
            }
            if (e.isDirectory()) {
                out.mkdirs();
            } else {
                out.getParentFile().mkdirs();
                FileOutputStream fos = new FileOutputStream(out);
                int r;
                while ((r = z.read(b)) > 0) {
                    fos.write(b, 0, r);
                }
                fos.close();
                n++;
            }
            z.closeEntry();
        }
        z.close();
        return n;
    }

    /** 去掉 __MACOSX / .DS_Store / __pycache__ 等杂项，再取唯一顶层目录。 */
    private static void cleanJunk(File dir) {
        File[] fs = dir.listFiles();
        if (fs == null) {
            return;
        }
        for (File f : fs) {
            String n = f.getName();
            if ("__MACOSX".equals(n) || "__pycache__".equals(n)) {
                Frameworks.deleteTree(f);
            } else if (".DS_Store".equals(n)) {
                f.delete();
            } else if (f.isDirectory()) {
                cleanJunk(f);
            }
        }
    }

    /** 读 metadata.yaml/yml 的 name/desc/version/author；任一为空返回 null。 */
    private static String[] readMetadata(File dir) {
        File yml = new File(dir, "metadata.yaml");
        if (!yml.isFile()) {
            yml = new File(dir, "metadata.yml");
        }
        if (!yml.isFile()) {
            return null;
        }
        try {
            byte[] b = new byte[(int) Math.min(yml.length(), 65536)];
            java.io.FileInputStream in = new java.io.FileInputStream(yml);
            int n = in.read(b);
            in.close();
            String text = new String(b, 0, Math.max(n, 0), "UTF-8");
            if (text.length() > 0 && text.charAt(0) == '\uFEFF') {
                text = text.substring(1);
            }
            String name = "", desc = "", version = "", author = "";
            for (String line : text.split("\n")) {
                if (line.length() == 0 || line.charAt(0) == ' '
                        || line.charAt(0) == '\t' || line.startsWith("#")) {
                    continue;
                }
                int c = line.indexOf(':');
                if (c <= 0) {
                    continue;
                }
                String k = line.substring(0, c).trim();
                String v = line.substring(c + 1).trim();
                if (v.startsWith("\"") && v.endsWith("\"") && v.length() >= 2) {
                    v = v.substring(1, v.length() - 1);
                } else if (v.startsWith("'") && v.endsWith("'") && v.length() >= 2) {
                    v = v.substring(1, v.length() - 1);
                }
                if ("name".equals(k)) {
                    name = v;
                } else if ("desc".equals(k) || "description".equals(k)) {
                    if (desc.length() == 0) {
                        desc = v;
                    }
                } else if ("version".equals(k)) {
                    version = v;
                } else if ("author".equals(k)) {
                    author = v;
                }
            }
            if (name.length() == 0 || desc.length() == 0
                    || version.length() == 0 || author.length() == 0) {
                return null;
            }
            return new String[]{name.trim(), desc, version, author};
        } catch (Throwable t) {
            return null;
        }
    }

    private static boolean hasEntry(File dir, String name) {
        return new File(dir, "main.py").isFile()
                || (name != null && name.length() > 0
                    && new File(dir, name + ".py").isFile());
    }

    private static boolean isPythonKeyword(String s) {
        String[] kw = {"False", "None", "True", "and", "as", "assert", "async",
                "await", "break", "class", "continue", "def", "del", "elif",
                "else", "except", "finally", "for", "from", "global", "if",
                "import", "in", "is", "lambda", "nonlocal", "not", "or",
                "pass", "raise", "return", "try", "while", "with", "yield"};
        for (String k : kw) {
            if (k.equals(s)) {
                return true;
            }
        }
        return false;
    }

    private static void rollback(File target, File backup) {
        try {
            if (target != null && target.isDirectory()) {
                Frameworks.deleteTree(target);
            }
            if (backup != null && backup.isDirectory()) {
                backup.renameTo(target);
            }
        } catch (Throwable ignored) {
        }
    }

    private static File singleRoot(File dir) {
        File[] fs = dir.listFiles();
        if (fs != null && fs.length == 1 && fs[0].isDirectory()) {
            return fs[0];
        }
        return dir;
    }

    private static int countFiles(File dir) {
        int n = 0;
        File[] fs = dir.listFiles();
        if (fs == null) {
            return 0;
        }
        for (File f : fs) {
            n += f.isDirectory() ? countFiles(f) : 1;
        }
        return n;
    }

    private static String runDeps(Context ctx, Container c, File data, String name) {
        String cmd = "export PIP_BREAK_SYSTEM_PACKAGES=1"
                + " PIP_DISABLE_PIP_VERSION_CHECK=1"
                + " PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple; "
                + "cd /opt/astrbot/data/plugins/" + name
                + " && { /usr/bin/uv pip install --system --break-system-packages"
                + " --link-mode=copy"
                + " --index-url https://pypi.tuna.tsinghua.edu.cn/simple"
                + " -r requirements.txt 2>&1"
                + " || python3 -m pip install --break-system-packages --no-cache-dir"
                + " -r requirements.txt"
                + " -i https://pypi.tuna.tsinghua.edu.cn/simple 2>&1; } | tail -30";
        ArrayList<String> binds = new ArrayList<String>();
        binds.add(data.getAbsolutePath() + ":/opt/astrbot/data");
        try {
            String out = c.run(new String[]{"/bin/sh", "-c", cmd}, 600, null,
                    binds, "/opt/astrbot/data/plugins/" + name);
            if (out == null || out.contains("运行失败") || out.contains("(超时)")) {
                return "安装依赖失败：" + (out == null ? "无输出" : tail(out, 500));
            }
            return out;
        } catch (Throwable t) {
            return "安装依赖失败：" + t;
        }
    }

    private static String tail(String s, int max) {
        if (s == null) {
            return "";
        }
        return s.length() <= max ? s : s.substring(s.length() - max);
    }
}
