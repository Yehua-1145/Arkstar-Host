package com.botagent;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.util.zip.GZIPInputStream;

/**
 * 内置 Python 运行时：解压 assets/runtime.tar.gz，用 proot 起 python。
 *
 * 目录结构（首次启动生成）：
 *   files/rt/usr/bin/python3          运行时
 *   files/aibot/*.py                  我们的程序
 *   files/config.json                 配置
 */
public class RuntimeManager implements Runnable {

    private final MainActivity act;      // 可能为 null（Service 场景）
    private final android.content.Context ctx;
    private final boolean force;
    private final boolean silent;        // true = 日志打到通知栏，不弹页面

    /** 实际使用的控制台端口（8080 被占就自动换）。 */
    /** 运行时包版本戳（assets/runtime.zip 的字节数），变了就重新解压。 */
    private String runtimeStamp() {
        try {
            InputStream in = ctx.getAssets().open("runtime.zip");
            long n = 0;
            byte[] b = new byte[1 << 16];
            int r;
            while ((r = in.read(b)) > 0) {
                n += r;
            }
            in.close();
            return "v2-" + n;
        } catch (Exception e) {
            return "";
        }
    }

    private File stampFile() {
        return new File(ctx.getFilesDir(), "rt.stamp");
    }

    private String readStamp() {
        try {
            File f = stampFile();
            if (!f.exists()) {
                return "";
            }
            byte[] b = new byte[(int) f.length()];
            java.io.FileInputStream in = new java.io.FileInputStream(f);
            in.read(b);
            in.close();
            return new String(b, "UTF-8").trim();
        } catch (Exception e) {
            return "";
        }
    }

    private void writeStamp(String v) {
        try {
            java.io.FileWriter w = new java.io.FileWriter(stampFile());
            w.write(v);
            w.close();
        } catch (Exception ignored) {
        }
    }

    public static volatile int port = 8080;

    public static volatile Process webuiProc;
    public static volatile Process botProc;

    public RuntimeManager(MainActivity a, boolean force) {
        this.act = a;
        this.ctx = a;
        this.force = force;
        this.silent = false;
    }

    public RuntimeManager(android.content.Context c, boolean force, boolean silent) {
        this.act = null;
        this.ctx = c;
        this.force = force;
        this.silent = silent;
    }

    private void log(String msg) {
        if (act != null) {
            act.uiLog(msg);
        } else {
            android.util.Log.i("botagent", msg);
        }
    }

    static boolean isAlive(Process p) {
        if (p == null) {
            return false;
        }
        try {
            p.exitValue();
            return false;
        } catch (IllegalThreadStateException e) {
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    private void done(String msg) {
        if (act != null) {
            act.uiDone(msg);
            act.uiRefresh();
        } else {
            android.util.Log.i("botagent", "done: " + msg);
        }
    }

    /** 准备运行时 + 起两个进程；成功返回 true。 */
    public boolean prepare() {
        try {
            log("准备运行时…");
            ProcessJanitor.cleanupStale(ctx);
            ProcessJanitor.staleQqBotPid(ctx);
            File rt = new File(ctx.getFilesDir(), "rt");
            File py = new File(rt, "usr/bin/python3");
            File proot = new File(rt, "usr/bin/proot");
            String stamp = runtimeStamp();
            boolean stale = !stamp.equals(readStamp());
            if (!py.exists() || !proot.exists() || force || stale) {
                if (py.exists() && !proot.exists()) {
                    log("运行时缺少 proot，重新解压");
                }
                if (stale && py.exists()) {
                    log("运行时版本变了，重新解压");
                } else {
                    log("首次启动：解压运行时（约 45 MB）");
                }
                extractRuntime(rt);
                ensureProotBin(rt);
                writeStamp(stamp);
                log("运行时解压完成");
            } else {
                log("运行时已就绪");
                ensureProotBin(rt);
            }
            File aibot = new File(ctx.getFilesDir(), "aibot");
            copyAibot(aibot);
            log("程序文件就绪");
            ensureNativeLibs(rt);
            ensureConfig(aibot);

            String out = runPython(rt, "-c", "print('PY_OK')", 60);
            log("python 自检: " + oneLine(out));
            if (!out.contains("PY_OK")) {
                done("python 起不来");
                return false;
            }

            port = pickPort(8080);
            log("控制台端口: " + port);
            startService(rt, aibot, "webui.py", 1);
            Thread.sleep(4000);
            if (!ProcessJanitor.portAlive(port)) {
                log("webui 8080 未就绪，杀掉重启");
                try {
                    if (webuiProc != null) {
                        webuiProc.destroy();
                        webuiProc = null;
                    }
                } catch (Throwable ignored) {
                }
                startService(rt, aibot, "webui.py", 1);
                Thread.sleep(3000);
            }
            startService(rt, aibot, "qq_bot.py", 2);
            done("已启动");
            return true;
        } catch (Throwable t) {
            log("出错: " + t);
            done("启动失败：" + t);
            return false;
        }
    }

    /**
     * 首次运行兜底：config.json / mode.txt / perms.json 缺了就补一份可用的默认值。
     * 不做这一步的话，别人装完 APK 会发现"能连上但不会说话"（没有 API Key）。
     */
    void ensureConfig(File aibot) {
        try {
            File cfg = new File(aibot, "config.json");
            if (!cfg.exists() || cfg.length() == 0) {
                java.io.InputStream in = null;
                try {
                    in = ctx.getAssets().open("aibot/config.default.json");
                    java.io.FileOutputStream out = new java.io.FileOutputStream(cfg);
                    byte[] b = new byte[8192];
                    int r;
                    while ((r = in.read(b)) > 0) {
                        out.write(b, 0, r);
                    }
                    out.close();
                    log("已生成默认 config.json（需要在控制台填 API Key）");
                } catch (Throwable t) {
                    log("默认配置模板缺失，跳过: " + t);
                } finally {
                    try { if (in != null) in.close(); } catch (Throwable ignored) {}
                }
            }
            File mode = new File(aibot, "mode.txt");
            if (!mode.exists()) {
                java.io.FileWriter w = new java.io.FileWriter(mode);
                w.write("normal");
                w.close();
            }
            File perms = new File(aibot, "perms.json");
            if (!perms.exists()) {
                java.io.FileWriter w = new java.io.FileWriter(perms);
                w.write("{\"adult_uids\": [], \"adult_groups\": []}");
                w.close();
            }
        } catch (Throwable t) {
            log("配置兜底失败: " + t);
        }
    }

    /**
     * 补齐 PIL 等组件需要的原生库，并修正权限。
     *
     * 背景：rt 里的 PIL 依赖 libtiff/libjpeg/libwebp/libpng/lcms2/openjp2/imagequant/xcb/Xau/Xdmcp，
     * 官方运行时包不一定带全；缺一个就会 `dlopen failed: library "libXxx.so" not found`。
     * 这些 .so 随 APK 的 assets/libshim 分发，启动时缺什么补什么。
     */
    void ensureNativeLibs(File rt) {
        try {
            File libDir = new File(rt, "usr/lib");
            if (!libDir.isDirectory() && !libDir.mkdirs()) {
                log("建不了 lib 目录: " + libDir);
                return;
            }
            String[] names = ctx.getAssets().list("libshim");
            if (names == null || names.length == 0) {
                log("assets/libshim 为空，跳过原生库补齐");
                return;
            }
            int copied = 0;
            for (String name : names) {
                File dst = new File(libDir, name);
                if (dst.exists() && dst.length() > 0) {
                    continue;
                }
                java.io.InputStream in = null;
                java.io.FileOutputStream out = null;
                try {
                    in = ctx.getAssets().open("libshim/" + name);
                    out = new java.io.FileOutputStream(dst);
                    byte[] buf = new byte[64 * 1024];
                    int n;
                    while ((n = in.read(buf)) > 0) {
                        out.write(buf, 0, n);
                    }
                    copied++;
                } catch (Throwable t) {
                    log("补库失败 " + name + ": " + t);
                } finally {
                    try { if (out != null) out.close(); } catch (Throwable ignored) {}
                    try { if (in != null) in.close(); } catch (Throwable ignored) {}
                }
            }
            // 补完统一放开读+执行（应用自己拥有的文件，chmod 直接用 File API）
            File[] all = libDir.listFiles();
            int fixed = 0;
            if (all != null) {
                for (File f : all) {
                    if (f.isFile() && f.getName().endsWith(".so") && !f.canExecute()) {
                        if (f.setReadable(true, false) & f.setExecutable(true, false)) {
                            fixed++;
                        }
                    }
                }
            }
            log("原生库齐备（新补 " + copied + " 个，修权限 " + fixed + " 个）");
        } catch (Throwable t) {
            log("原生库自检异常: " + t);
        }
    }

    /** 热更新后要把子进程停掉，让 Supervisor 用新代码重新拉起。 */
    static void stopChildren() {
        try {
            if (botProc != null) {
                botProc.destroy();
                botProc = null;
            }
        } catch (Throwable ignored) {
        }
        try {
            if (webuiProc != null) {
                webuiProc.destroy();
                webuiProc = null;
            }
        } catch (Throwable ignored) {
        }
    }


    /** 当前机器人接管模式：builtin（内置，默认）| framework（任意框架接管）。 */
    public static String botMode(android.content.Context ctx) {
        try {
            java.io.File f = new java.io.File(ctx.getFilesDir(), "aibot/bot_mode.txt");
            if (!f.isFile()) {
                return "builtin";
            }
            String s = new String(java.nio.file.Files.readAllBytes(f.toPath()),
                    "UTF-8").trim().toLowerCase();
            // 旧值 astrbot 兼容映射为 framework
            if ("astrbot".equals(s) || "framework".equals(s)) {
                return "framework";
            }
            return "builtin";
        } catch (Throwable t) {
            return "builtin";
        }
    }

    /** 内置机器人是否应该运行。 */
    public static boolean builtinEnabled(android.content.Context ctx) {
        return "builtin".equals(botMode(ctx));
    }

    /** 停掉内置机器人的子进程（切到任意框架接管时用）。 */
    public static void stopBot() {
        try {
            if (botProc != null) {
                botProc.destroy();
                botProc = null;
            }
        } catch (Throwable ignored) {
        }
    }

    /** 只重启挂掉的进程。 */
    public void restartDead(boolean webAlive, boolean botAlive) {
        try {
            File rt = new File(ctx.getFilesDir(), "rt");
            File aibot = new File(ctx.getFilesDir(), "aibot");
            if (!webAlive) {
                log("webui 挂了，重启");
                startService(rt, aibot, "webui.py", 1);
            }
            if (!botAlive) {
                log("qq_bot 挂了，重启");
                startService(rt, aibot, "qq_bot.py", 2);
            }
        } catch (Throwable t) {
            log("重启失败: " + t);
        }
    }

    /** webui 进程活着但 8080 不可连：杀掉重启。 */
    void restartWebuiIfDead() {
        try {
            if (ProcessJanitor.portAlive(port)) {
                return;
            }
            log("webui 端口 " + port + " 不可连，重启");
            if (webuiProc != null) {
                webuiProc.destroy();
                webuiProc = null;
            }
            startService(new File(ctx.getFilesDir(), "rt"),
                    new File(ctx.getFilesDir(), "aibot"), "webui.py", 1);
        } catch (Throwable t) {
            log("webui 重启失败: " + t);
        }
    }

    @Override
    public void run() {
        prepare();
    }


    /** 从 preferred 开始找一个能绑的端口。 */
    static int pickPort(int preferred) {
        for (int p = preferred; p < preferred + 12; p++) {
            java.net.ServerSocket ss = null;
            try {
                ss = new java.net.ServerSocket(p, 1, java.net.InetAddress.getByName("127.0.0.1"));
                return p;
            } catch (Exception ignored) {
            } finally {
                try {
                    if (ss != null) {
                        ss.close();
                    }
                } catch (Exception ignored) {
                }
            }
        }
        return preferred;
    }

    private static String oneLine(String s) {
        if (s == null) {
            return "";
        }
        s = s.replace("\n", " ").trim();
        return s.length() > 120 ? s.substring(0, 120) : s;
    }

    /** 解压 assets/runtime.zip 到 files/rt（系统 ZipInputStream，稳）。 */
    /** 从 assets 强制补 proot（解压可能漏掉它，缺了就整个容器不可用）。 */
    /** 给 Bridge 用的公开入口。 */
    public void ensureProotBinPublic() {
        ensureProotBin(new File(ctx.getFilesDir(), "rt"));
    }

    private void ensureProotBin(File rt) {
        String[][] map = {
            {"proot_bin", "usr/bin/proot"},
            {"proot_loader", "usr/libexec/proot/loader"},
            {"proot_loader32", "usr/libexec/proot/loader32"},
            {"libtalloc_real", "usr/lib/libtalloc.so.2.5.0"},
            {"libtalloc_real", "usr/lib/libtalloc.so.2"}
        };
        for (String[] m : map) {
            try {
                File dst = new File(rt, m[1]);
                File parent = dst.getParentFile();
                if (parent != null) {
                    parent.mkdirs();
                }
                boolean forceLib = m[1].startsWith("usr/lib/");
                boolean need = forceLib || !dst.exists() || dst.length() == 0;
                if (need) {
                    java.io.InputStream in = ctx.getAssets().open(m[0]);
                    java.io.FileOutputStream out = new java.io.FileOutputStream(dst);
                    byte[] b = new byte[1 << 16];
                    int n;
                    while ((n = in.read(b)) > 0) {
                        out.write(b, 0, n);
                    }
                    out.close();
                    in.close();
                    dst.setReadable(true, false);
                    dst.setExecutable(true, false);
                    log("补回 " + m[1]);
                } else if (!dst.canExecute()) {
                    dst.setExecutable(true, false);
                }
            } catch (Exception e) {
                log("补 " + m[1] + " 失败：" + e);
            }
        }
    }

    private void extractRuntime(File rt) throws Exception {
        rt.mkdirs();
        java.util.zip.ZipInputStream zis =
                new java.util.zip.ZipInputStream(
                        new java.io.BufferedInputStream(ctx.getAssets().open("runtime.zip"), 1 << 16));
        byte[] buf = new byte[1 << 16];
        int count = 0;
        long lastLog = 0;
        String rootPath = rt.getCanonicalPath();
        java.util.zip.ZipEntry e;
        while ((e = zis.getNextEntry()) != null) {
            String nm = e.getName();
            if (nm == null || nm.length() == 0 || nm.endsWith("/")) {
                continue;
            }
            File f = new File(rt, nm);
            if (!f.getCanonicalPath().startsWith(rootPath)) {
                continue;
            }
            f.getParentFile().mkdirs();
            FileOutputStream out = new FileOutputStream(f);
            int n;
            while ((n = zis.read(buf)) > 0) {
                out.write(buf, 0, n);
            }
            out.close();
            zis.closeEntry();

            // java.util.zip.ZipEntry 拿不到 unix 权限位，按路径判断
            String lower = nm.toLowerCase();
            if (lower.startsWith("usr/bin/") || lower.startsWith("usr/libexec/")
                    || lower.endsWith(".so") || lower.contains(".so.")) {
                f.setExecutable(true, false);
            }
            count++;
            long now = System.currentTimeMillis();
            if (now - lastLog > 1200) {
                lastLog = now;
                log("解压中… " + count + " 个文件");
            }
        }
        zis.close();
        log("解压完成，共 " + count + " 个文件");
        int links = restoreSymlinks(new File(rt, "usr"));
        log("恢复符号链接 " + links + " 个");

        // 符号链接：zip 里是普通文件，内容就是目标路径，这里补成软链
        // 不修软链：直接跑 lib/ 里的 python，用不到 usr/bin 下的软链
    }

    /** zip 不保留符号链接类型，按内容重建 usr/bin 下的软链。 */
    private void fixSymlinks(File bin, File rt) {
        String[] names = bin.list();
        if (names == null) {
            return;
        }
        int fixed = 0;
        for (String n : names) {
            File f = new File(bin, n);
            if (f.isDirectory()) {
                continue;
            }
            try {
                if (f.length() > 256) {
                    continue;
                }
                byte[] body = new byte[(int) f.length()];
                java.io.FileInputStream in = new java.io.FileInputStream(f);
                in.read(body);
                in.close();
                String target = new String(body, "UTF-8").trim();
                if (target.startsWith("/") || target.contains("/")
                        || target.startsWith("python") || target.startsWith("proot")) {
                    if (target.length() < 200 && !target.contains("\n")) {
                        Runtime.getRuntime().exec(new String[]{"ln", "-sf", target,
                                f.getAbsolutePath()}).waitFor();
                        fixed++;
                    }
                }
            } catch (Exception ignored) {
            }
        }
        if (fixed > 0) {
            log("修正软链 " + fixed + " 个");
        }
    }

    /** 把 assets/aibot/ 下的程序复制到 files/aibot（写死文件名，getAssets().list 不可靠）。 */
    private static final String[] AIBOT_FILES = {
            "agent.py", "config.py", "console.py", "prefetch.py", "prefetch.bin",
            "qq_bot.py", "webui.py", "qq_system.py", "a11y_backend.py", "skills.py", "capability.py", "shared_files.py", "alerts.py", "qq_system_ai.py", "market_astrbot.py", "market_koishi.py", "plugin_broker.py", "plugin_ui.py", "framework_auth.py",
            "proto_restart.py", "device_scripts.py", "official_channel.py",
            "mode_switch.py"
    };
    private static final String[] AIBOT_ASSETS = {"bili_avatar.png", "welcome.gif"};
    /** 内置技能定义：assets/aibot/skills/ -> files/aibot/skills/（skills.py 里另有兜底副本） */
    private static final String[] AIBOT_SKILLS = {
            "reminder.skill.json", "dice.skill.json", "file_save.skill.json",
            "group_welcome.skill.json", "group_leave.skill.json",
            "poke.skill.json", "recall.skill.json"};

    private void copyAibot(File aibot) throws Exception {
        // 版本标记：APK 升级后强制重写程序文件（否则老 .py 会一直留着）
        String ver = "0";
        try {
            ver = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).versionName;
        } catch (Exception ignored) {
        }
        File verFile = new File(aibot, ".asset_version");
        String old = "";
        try {
            byte[] vb = new byte[(int) Math.min(verFile.length(), 64)];
            java.io.FileInputStream _vi = new java.io.FileInputStream(verFile);
            int _vn = _vi.read(vb);
            _vi.close();
            old = new String(vb, 0, Math.max(_vn, 0), "UTF-8");
        } catch (Exception ignored) {
        }
        boolean force = !ver.equals(old.trim());

        aibot.mkdirs();
        File imgDir = new File(aibot, "assets");
        imgDir.mkdirs();
        int ok = 0;
        for (String n : AIBOT_FILES) {
            if (copyAsset("aibot/" + n, new File(aibot, n), force)) {
                ok++;
            }
        }
        for (String n : AIBOT_ASSETS) {
            copyAsset("aibot/assets/" + n, new File(imgDir, n), force);
        }
        // 技能定义：老版本没有 skills 目录，文件不存在时 copyAsset 会自动补。
        // 优先 list("aibot/skills")（将来新增 *.skill.json 自动带上），失败/为空再回退写死清单。
        java.io.File skillDir = new java.io.File(aibot, "skills");
        skillDir.mkdirs();
        java.util.ArrayList<String> skillNames = new java.util.ArrayList<String>();
        try {
            String[] listed = ctx.getAssets().list("aibot/skills");
            if (listed != null) {
                java.util.Arrays.sort(listed);
                for (String n : listed) {
                    if (n != null && n.toLowerCase().endsWith(".skill.json")) {
                        skillNames.add(n);
                    }
                }
            }
        } catch (Throwable t) {
            log("技能目录 list 失败，回退写死清单: " + t);
        }
        if (skillNames.isEmpty()) {
            for (String n : AIBOT_SKILLS) {
                skillNames.add(n);
            }
        }
        int skillOk = 0;
        for (String n : skillNames) {
            if (copyAsset("aibot/skills/" + n, new File(skillDir, n), force)) {
                skillOk++;
            }
        }
        log("程序文件: " + ok + "/" + AIBOT_FILES.length
                + "，技能文件: " + skillOk + "/" + skillNames.size());
        try {
            java.io.FileWriter vw = new java.io.FileWriter(verFile);
            vw.write(ver);
            vw.close();
        } catch (Exception ignored) {
        }
        if (ok == 0) {
            throw new RuntimeException("assets 里的程序文件读不到");
        }
    }

    private boolean copyAsset(String assetPath, File dest, boolean force) {
        try {
            if (!force && dest.exists() && dest.length() > 0) {
                return true;      // 不是升级，就不覆盖（保住热更新）
            }
            InputStream in;
            try {
                in = ctx.getAssets().open(assetPath);
            } catch (java.io.FileNotFoundException missing) {
                // 公开分发的包会剔除系统通道代码和个人素材，缺了是正常的
                return false;
            }
            FileOutputStream out = new FileOutputStream(dest);
            byte[] b = new byte[1 << 16];
            int r;
            while ((r = in.read(b)) > 0) {
                out.write(b, 0, r);
            }
            in.close();
            out.close();
            return true;
        } catch (Exception e) {
            log("拷贝失败 " + assetPath + ": " + e);
            return false;
        }
    }


    /** zip 里软链被存成「内容是目标名的小文件」，这里还原成真正的符号链接。 */
    private int restoreSymlinks(File usr) {
        int n = 0;
        String[] dirs = {"lib", "bin", "libexec"};
        for (String d : dirs) {
            File dir = new File(usr, d);
            File[] files = dir.listFiles();
            if (files == null) {
                continue;
            }
            for (File f : files) {
                if (!f.isFile() || f.length() > 256) {
                    continue;
                }
                try {
                    byte[] b = new byte[(int) f.length()];
                    java.io.FileInputStream in = new java.io.FileInputStream(f);
                    in.read(b);
                    in.close();
                    String target = new String(b, "UTF-8").trim();
                    if (target.length() == 0 || target.contains("\n") || target.contains(" ")) {
                        continue;
                    }
                    // 目标必须是个真实文件（同目录或相对路径）
                    File t = new File(dir, target);
                    if (!t.exists()) {
                        continue;
                    }
                    if (!target.matches("[\\w./+\\-]+")) {
                        continue;
                    }
                    if (f.delete()) {
                        android.system.Os.symlink(target, f.getAbsolutePath());
                        n++;
                    }
                } catch (Exception ignored) {
                }
            }
        }
        return n;
    }

    /** 直接跑内置 python（不用 proot，靠 PYTHONHOME 找标准库）。 */
    private String runPython(File rt, String a1, String a2, int timeoutSec) throws Exception {
        java.util.List<String> cmd = new java.util.ArrayList<>();
        cmd.add(rt.getAbsolutePath() + "/usr/bin/python3");
        cmd.add(a1);
        if (a2 != null) {
            cmd.add(a2);
        }
        ProcessBuilder pb = new ProcessBuilder(cmd);
        pb.redirectErrorStream(true);
        fillEnv(pb, rt);
        Process p = pb.start();
        StringBuilder sb = new StringBuilder();
        Thread reader = new Thread(new StreamPump(p.getInputStream(), sb));
        reader.start();
        try {
            p.waitFor();
        } catch (InterruptedException ignored) {
        }
        reader.join(2000);
        return sb.toString();
    }

    /** 内置运行时的环境变量。 */
    private void fillEnv(ProcessBuilder pb, File rt) {
        String lib = ctx.getApplicationInfo().nativeLibraryDir;
        String prefix = rt.getAbsolutePath() + "/usr";
        String home = ctx.getFilesDir().getAbsolutePath();
        pb.environment().put("LD_LIBRARY_PATH", prefix + "/lib");
        pb.environment().put("PYTHONHOME", prefix);
        // HTTPS 证书：内置运行时自带 CA bundle，但 Python 不会自动找它，
        // 不设置的话请求 api.deepseek.com 会报 CERTIFICATE_VERIFY_FAILED。
        pb.environment().put("SSL_CERT_FILE", prefix + "/etc/tls/cert.pem");
        pb.environment().put("SSL_CERT_DIR", prefix + "/etc/ssl/certs");
        pb.environment().put("REQUESTS_CA_BUNDLE", prefix + "/etc/tls/cert.pem");
        pb.environment().put("PYTHONPATH", prefix + "/lib/python3.14:"
                + prefix + "/lib/python3.14/site-packages");
        pb.environment().put("BOTAGENT_HOME_ROOT", home);
        pb.environment().put("BOTAGENT_PREFIX", prefix);
        pb.environment().put("BOTAGENT_PORT", String.valueOf(port));
        pb.environment().put("HOME", home);
        pb.environment().put("TMPDIR", ctx.getCacheDir().getAbsolutePath());
        pb.environment().put("PATH", lib + ":" + prefix + "/bin:"
                + "/system/bin:/system/xbin");
    }

    private void startService(File rt, File aibot, String script, int which) throws Exception {
        if (which == 2) {
            // qq_bot 单实例：旧/孤儿 pid 先清掉，当前 App 管理的保留
            int stale = ProcessJanitor.staleQqBotPid(ctx);
            if (stale > 0) {
                log("qq_bot 旧进程已清理 pid=" + stale);
            }
        }
        String lib = ctx.getApplicationInfo().nativeLibraryDir;
        java.util.List<String> cmd = new java.util.ArrayList<>();
        cmd.add(rt.getAbsolutePath() + "/usr/bin/python3");
        cmd.add(aibot.getAbsolutePath() + "/" + script);
        ProcessBuilder pb = new ProcessBuilder(cmd);
        pb.redirectErrorStream(true);
        pb.directory(aibot);
        fillEnv(pb, rt);
        Process p = pb.start();
        if (which == 1) {
            webuiProc = p;
        } else {
            botProc = p;
        }
        Thread t = new Thread(new LogPump(p, act, script));
        t.setDaemon(true);
        t.start();
    }
}

/** 让 InputStream 读到 StringBuilder（简易泵）。 */
class StreamPump implements Runnable {

    private final InputStream in;
    private final StringBuilder sb;

    StreamPump(InputStream in, StringBuilder sb) {
        this.in = in;
        this.sb = sb;
    }

    @Override
    public void run() {
        try {
            BufferedReader r = new BufferedReader(new InputStreamReader(in));
            String line;
            while ((line = r.readLine()) != null) {
                synchronized (sb) {
                    sb.append(line).append('\n');
                }
            }
        } catch (Exception ignored) {
        }
    }
}

/** 把子进程输出打到页面上。 */
class LogPump implements Runnable {

    private final Process proc;
    private final MainActivity act;
    private final String tag;

    LogPump(Process p, MainActivity a, String tag) {
        this.proc = p;
        this.act = a;
        this.tag = tag;
    }

    @Override
    public void run() {
        try {
            BufferedReader r = new BufferedReader(
                    new InputStreamReader(proc.getInputStream()));
            String line;
            while ((line = r.readLine()) != null) {
                android.util.Log.i("botagent", "[" + tag + "] " + line);
            }
        } catch (Exception ignored) {
        }
    }
}
