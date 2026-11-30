package com.botagent;

import android.content.Context;
import android.util.Log;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import java.util.zip.ZipInputStream;

/**
 * 热更新：只替换 aibot/ 里的 Python 代码，不动 APK 和运行时。
 *
 * 两种来源：
 *   1) 本地推送：把 update.zip 放进 files/incoming/，BotService 轮询发现后自动安装
 *   2) 远端拉取：配置文件里给 update_url（latest.json），定时检查版本
 *
 * 安全措施：
 *   · 只接受含 qq_bot.py 的包（防止空包把程序删了）
 *   · 安装前把旧 aibot 备份成 aibot.bak.<时间戳>，失败可回滚
 *   · 清掉 __pycache__，避免旧 .pyc 顶掉新代码
 *   · 全程写日志（tag: botagent），方便排查
 */
final class HotUpdate {

    static final String TAG = "botagent";
    private static final int MAX_ZIP = 32 * 1024 * 1024;

    private HotUpdate() {
    }

    /** 安装一个本地 zip。返回说明字符串。 */
    static synchronized String apply(Context ctx, File zip) {
        if (zip == null || !zip.isFile()) {
            return "包不存在";
        }
        if (zip.length() > MAX_ZIP) {
            return "包太大（>32MB）";
        }
        File files = ctx.getFilesDir();
        File aibot = new File(files, "aibot");
        File staging = new File(files, "aibot.new");
        File backup = new File(files, "aibot.bak." + System.currentTimeMillis() / 1000);

        try {
            // 1) 解到干净目录
            deleteRecursive(staging);
            if (!staging.mkdirs()) {
                return "建不了临时目录";
            }
            int n = unzip(zip, staging);
            if (n <= 0) {
                deleteRecursive(staging);
                return "包是空的";
            }
            File[] found = findEntry(staging, "qq_bot.py");
            if (found.length == 0) {
                deleteRecursive(staging);
                return "包里没有 qq_bot.py，拒绝安装";
            }
            File srcRoot = found[0].getParentFile();

            // 2) 备份旧版本
            if (aibot.isDirectory()) {
                if (!aibot.renameTo(backup)) {
                    return "备份旧版本失败";
                }
            }
            // 3) 就位
            if (!srcRoot.renameTo(aibot)) {
                // 回滚
                if (backup.isDirectory()) {
                    backup.renameTo(aibot);
                }
                deleteRecursive(staging);
                return "替换失败，已回滚";
            }
            deleteRecursive(staging);

            // 4) 清 pycache
            deleteRecursive(new File(aibot, "__pycache__"));

            Log.i(TAG, "热更新完成：解出 " + n + " 个文件，旧版备份在 " + backup.getName());
            return "ok:" + n + ":" + backup.getName();
        } catch (Throwable t) {
            Log.e(TAG, "热更新失败: " + t);
            try {
                if (!aibot.isDirectory() && backup.isDirectory()) {
                    backup.renameTo(aibot);
                }
            } catch (Throwable ignored) {
            }
            return "失败: " + t;
        }
    }

    /** 轮询本地 incoming 目录，有包就装。返回说明或 null（没包）。 */
    static String pollIncoming(Context ctx) {
        File in = new File(ctx.getFilesDir(), "incoming");
        if (!in.isDirectory() && !in.mkdirs()) {
            return null;
        }
        File[] zips = in.listFiles(new java.io.FilenameFilter() {
            @Override
            public boolean accept(File dir, String name) {
                return name.endsWith(".zip");
            }
        });
        if (zips == null || zips.length == 0) {
            return null;
        }
        // 只处理最新的一个，其余删掉（避免连装多个）
        File newest = zips[0];
        for (File f : zips) {
            if (f.lastModified() > newest.lastModified()) {
                newest = f;
            }
        }
        Log.i(TAG, "发现待安装更新包: " + newest.getName());
        String r = apply(ctx, newest);
        for (File f : zips) {
            // 成功就删包，失败留着方便排查
            if (r.startsWith("ok:") || !f.equals(newest)) {
                //noinspection ResultOfMethodCallIgnored
                f.delete();
            }
        }
        return r;
    }

    /** 从 latest.json 拉取远端更新。url 指向 {"version":"…","zip":"http…","sha256":"…"} */
    static String checkRemote(Context ctx, String latestUrl) {
        if (latestUrl == null || latestUrl.isEmpty()) {
            return null;
        }
        try {
            String body = httpGet(latestUrl, 10);
            String ver = jsonStr(body, "version");
            String zipUrl = jsonStr(body, "zip");
            String sha = jsonStr(body, "sha256");
            if (ver == null || zipUrl == null) {
                return "远端清单不完整";
            }
            String local = readVersion(ctx);
            if (ver.equals(local)) {
                return null; // 已是最新
            }
            Log.i(TAG, "发现新版本 " + ver + "（本地 " + local + "），开始下载");
            File tmp = new File(ctx.getCacheDir(), "update.zip");
            download(zipUrl, tmp, 120);
            if (sha != null && !sha.isEmpty()) {
                String got = sha256(tmp);
                if (!sha.equalsIgnoreCase(got)) {
                    tmp.delete();
                    return "校验失败（期望 " + sha.substring(0, 8) + "，实际 "
                            + (got == null ? "?" : got.substring(0, 8)) + "）";
                }
            }
            String r = apply(ctx, tmp);
            tmp.delete();
            if (r.startsWith("ok:")) {
                writeVersion(ctx, ver);
            }
            return r;
        } catch (Throwable t) {
            return "远端更新异常: " + t;
        }
    }

    static String readVersion(Context ctx) {
        try {
            File f = new File(new File(ctx.getFilesDir(), "aibot"), "VERSION");
            if (!f.isFile()) {
                return "";
            }
            try (BufferedReader r = new BufferedReader(new InputStreamReader(
                    new FileInputStream(f), "UTF-8"))) {
                String s = r.readLine();
                return s == null ? "" : s.trim();
            }
        } catch (Throwable t) {
            return "";
        }
    }

    static void writeVersion(Context ctx, String ver) {
        try {
            File f = new File(new File(ctx.getFilesDir(), "aibot"), "VERSION");
            try (FileOutputStream o = new FileOutputStream(f)) {
                o.write((ver + "\n").getBytes("UTF-8"));
            }
        } catch (Throwable ignored) {
        }
    }

    // ---------- 工具 ----------

    private static int unzip(File zip, File dest) throws Exception {
        int count = 0;
        try (ZipFile zf = new ZipFile(zip)) {
            java.util.Enumeration<? extends ZipEntry> it = zf.entries();
            byte[] buf = new byte[64 * 1024];
            while (it.hasMoreElements()) {
                ZipEntry e = it.nextElement();
                String name = e.getName();
                if (name.contains("..") || name.startsWith("/")) {
                    continue; // 防目录穿越
                }
                File out = new File(dest, name);
                if (e.isDirectory()) {
                    //noinspection ResultOfMethodCallIgnored
                    out.mkdirs();
                    continue;
                }
                File parent = out.getParentFile();
                if (parent != null && !parent.isDirectory() && !parent.mkdirs()) {
                    continue;
                }
                try (InputStream in = zf.getInputStream(e);
                     FileOutputStream os = new FileOutputStream(out)) {
                    int n;
                    while ((n = in.read(buf)) > 0) {
                        os.write(buf, 0, n);
                    }
                }
                count++;
            }
        }
        return count;
    }

    private static File[] findEntry(File dir, String fileName) {
        java.util.ArrayList<File> hits = new java.util.ArrayList<>();
        walk(dir, fileName, hits, 0);
        return hits.toArray(new File[0]);
    }

    private static void walk(File dir, String fileName, java.util.List<File> out, int depth) {
        if (dir == null || depth > 4) {
            return;
        }
        File[] kids = dir.listFiles();
        if (kids == null) {
            return;
        }
        for (File f : kids) {
            if (f.isDirectory()) {
                walk(f, fileName, out, depth + 1);
            } else if (f.getName().equals(fileName)) {
                out.add(f);
            }
        }
    }

    private static void deleteRecursive(File f) {
        if (f == null || !f.exists()) {
            return;
        }
        File[] kids = f.listFiles();
        if (kids != null) {
            for (File k : kids) {
                deleteRecursive(k);
            }
        }
        //noinspection ResultOfMethodCallIgnored
        f.delete();
    }

    private static String httpGet(String url, int timeoutSec) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(timeoutSec * 1000);
        c.setReadTimeout(timeoutSec * 1000);
        StringBuilder sb = new StringBuilder();
        try (BufferedReader r = new BufferedReader(new InputStreamReader(
                c.getInputStream(), "UTF-8"))) {
            String line;
            while ((line = r.readLine()) != null) {
                sb.append(line).append('\n');
            }
        } finally {
            c.disconnect();
        }
        return sb.toString();
    }

    private static void download(String url, File out, int timeoutSec) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(timeoutSec * 1000);
        c.setReadTimeout(timeoutSec * 1000);
        try (InputStream in = c.getInputStream();
             FileOutputStream os = new FileOutputStream(out)) {
            byte[] buf = new byte[64 * 1024];
            int n;
            while ((n = in.read(buf)) > 0) {
                os.write(buf, 0, n);
            }
        } finally {
            c.disconnect();
        }
    }

    private static String sha256(File f) {
        try (FileInputStream in = new FileInputStream(f)) {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] buf = new byte[64 * 1024];
            int n;
            while ((n = in.read(buf)) > 0) {
                md.update(buf, 0, n);
            }
            StringBuilder sb = new StringBuilder();
            for (byte b : md.digest()) {
                sb.append(String.format("%02x", b));
            }
            return sb.toString();
        } catch (Throwable t) {
            return null;
        }
    }

    private static String jsonStr(String body, String key) {
        if (body == null) {
            return null;
        }
        String pat = "\"" + key + "\"";
        int i = body.indexOf(pat);
        if (i < 0) {
            return null;
        }
        int colon = body.indexOf(':', i + pat.length());
        if (colon < 0) {
            return null;
        }
        int q1 = body.indexOf('"', colon + 1);
        if (q1 < 0) {
            return null;
        }
        int q2 = body.indexOf('"', q1 + 1);
        if (q2 < 0) {
            return null;
        }
        return body.substring(q1 + 1, q2);
    }
}
