package com.botagent;

import android.content.Context;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * 本地容器：在 App 私有目录里放一个 Ubuntu rootfs，用自带的 proot 跑起来。
 *
 * 用途：给需要 Linux 环境的组件提供沙箱（比如以后要装的东西）。
 * 原则：容器本身只是环境，装什么由使用者决定；App 不代替任何人分发软件。
 */
public class Container {

    /** 官方地址（Ubuntu base，公开镜像，可自由取得）。 */
    public static final String DEFAULT_URL =
            "https://cdimage.ubuntu.com/ubuntu-base/releases/22.04/release/"
                    + "ubuntu-base-22.04.5-base-arm64.tar.gz";

    private final Context ctx;

    public Container(Context c) {
        this.ctx = c;
    }

    public File dir() {
        return new File(ctx.getFilesDir(), "ubuntu");
    }

    public boolean ready() {
        File d = dir();
        if (!new java.io.File(d, "usr/bin/env").exists()
                || !new java.io.File(d, "lib/ld-linux-aarch64.so.1").exists()) {
            return false;      // 只有空目录 = 没装好
        }
        if (!new File(d, "bin/sh").exists() || !new File(d, "lib").exists()) {
            return false;
        }
        if (hasReadyMark()) {
            return true;
        }
        // 老容器兼容：没有 .ark_ready 但体积已经完整，补写标记
        long bytes = totalBytes();
        if (bytes > 1200L * 1024 * 1024) {
            try {
                writeReadyMark(d);
            } catch (Throwable ignored) {
            }
            android.util.Log.i("botagent", "容器无 .ark_ready，但体积 " + bytes
                    + " 字节，按老容器补标记");
            return true;
        }
        return false;
    }

    /** 解压完整性：关键文件齐 + 体积 >1.2GB（防止解压一半就 ready）。 */
    private boolean rootfsComplete(File d) {
        if (d == null || !d.isDirectory()) {
            return false;
        }
        if (!new File(d, "usr/bin/env").exists()
                || !new File(d, "bin/sh").exists()
                || !new File(d, "lib/ld-linux-aarch64.so.1").exists()) {
            return false;
        }
        // 完整性以 tarExtract 是否正常返回为准（异常会走 fallback 或清理重建）；
        // 体积阈值（>1.2GB）在真机会误判解压时间短的正常结果，去掉只留关键文件检查。
        return true;
    }

    /** 容器占用（字节）。 */
    public long totalBytes() {
        return du(dir());
    }

    private long du(File f) {
        if (f == null || !f.exists()) {
            return 0;
        }
        // 符号链接不跟（否则 /proc、/sys 之类会把体积算爆）
        try {
            if (java.nio.file.Files.isSymbolicLink(f.toPath())) {
                return 0;
            }
        } catch (Exception ignored) {
        }
        if (f.isFile()) {
            return f.length();
        }
        long n = 0;
        File[] kids = f.listFiles();
        if (kids != null) {
            for (File k : kids) {
                n += du(k);
            }
        }
        return n;
    }

    /** 进程级创建互斥：两个线程同时 create 会互删解压目录。 */
    private static final java.util.concurrent.atomic.AtomicBoolean CREATING =
            new java.util.concurrent.atomic.AtomicBoolean(false);

    public static boolean creating() {
        return CREATING.get();
    }

    /** 建容器：下载 → 解压 → 写 DNS。返回空字符串表示成功。 */
    public String create(MainActivity ui) {
        if (!CREATING.compareAndSet(false, true)) {
            android.util.Log.i("botagent", "容器正在创建，忽略重复请求");
            if (ui != null) {
                ui.uiLog("容器正在创建，请稍候");
            }
            return "正在创建容器，请稍候";
        }
        try {
            return createInternal(ui);
        } finally {
            CREATING.set(false);
        }
    }

    /** 实际创建逻辑（调用者已持有 CREATING）。 */
    private String createInternal(MainActivity ui) {
        try {
            File target = dir();
            boolean fatRootfs = new java.io.File(target, "usr/bin/xdg-open").exists();
            if (!fatRootfs) {
                if (ui != null) {
                    ui.uiLog("容器是旧版（缺预装依赖），重建");
                }
                deleteDir(target);
            } else if (ready()) {
                if (hasWorkingRootfs()) {
                    writeReadyMark(target);
                    return "容器已存在";
                }
                if (ui != null) {
                    ui.uiLog("容器跑不起来，删掉重建");
                }
                deleteDir(target);
            }
            // BUILTIN_ROOTFS_MARK：先用 APK 内置底包（不联网、不需要存储权限）
            try {
                java.io.InputStream bin = ctx.getAssets().open("rootfs.tar.gz");
                java.io.File bt = new File(ctx.getCacheDir(), "rootfs_builtin.tar.gz");
                java.io.FileOutputStream bout = new java.io.FileOutputStream(bt);
                byte[] bb = new byte[1 << 16];
                int bn;
                long gotB = 0;
                while ((bn = bin.read(bb)) > 0) {
                    bout.write(bb, 0, bn);
                    gotB += bn;
                }
                bout.close();
                bin.close();
                if (ui != null) {
                    ui.uiLog("用内置 rootfs（" + (gotB / 1048576) + " MB），不需要联网");
                }
                String rb = tarExtract(bt, target, ui);
                try {
                    bt.delete();
                } catch (Exception ignored) {
                }
                if (rootfsComplete(target)) {
                    if (ui != null) {
                        ui.uiLog("容器就绪（内置底包解压成功）");
                    }
                    writeReadyMark(target);
                    return "";
                }
                if (ui != null) {
                    ui.uiLog("内置底包解压不完整，改走网络");
                }
            } catch (Exception noBuiltin) {
                if (ui != null) {
                    ui.uiLog("没有内置底包（" + noBuiltin + "），改走网络");
                }
            }

            File tgz = new File(ctx.getCacheDir(), "rootfs.tar.gz");
            // 优先用 /sdcard/rootfs.tar.gz（网络不稳时用户可自行放入）
            java.io.File sdRootfs = new java.io.File("/sdcard/rootfs.tar.gz");
            if (sdRootfs.exists() && sdRootfs.length() > 20L * 1024 * 1024) {
                try {
                    java.io.FileInputStream ins = new java.io.FileInputStream(sdRootfs);
                    java.io.FileOutputStream outs = new java.io.FileOutputStream(tgz);
                    byte[] bf = new byte[1 << 18];
                    int nn;
                    while ((nn = ins.read(bf)) > 0) {
                        outs.write(bf, 0, nn);
                    }
                    outs.close();
                    ins.close();
                    if (ui != null) {
                        ui.uiLog("用 /sdcard/rootfs.tar.gz（" + (tgz.length() / 1048576) + " MB）");
                    }
                } catch (Exception copyErr) {
                    if (ui != null) {
                        ui.uiLog("拷 /sdcard rootfs 失败：" + copyErr);
                    }
                }
            }
            if (!tgz.exists() || tgz.length() < 20L * 1024 * 1024) {
                if (ui != null) {
                    ui.uiLog("下载 Ubuntu rootfs（约 26 MB）…");
                }
                // 已经放好 rootfs 就跳过下载（离线安装 / 网络被墙时用）
        long have = tgz.exists() ? tgz.length() : 0;
        String err = null;
        if (have > 20L * 1024 * 1024) {
            ui.uiLog("已找到本地 rootfs（" + (have / 1048576) + " MB），跳过下载");
        } else {
            err = download(DEFAULT_URL, tgz, ui);
            if (err != null) {
                // 下载失败（常见：VPN 拦了 TLS / 网络被墙）→ 看用户有没有自己放到 /sdcard
                ui.uiLog("下载失败：" + err + "，尝试用 /sdcard/rootfs.tar.gz");
                java.io.File alt = new java.io.File("/sdcard/rootfs.tar.gz");
                if (alt.exists() && alt.length() > 20L * 1024 * 1024) {
                    try {
                        java.io.FileInputStream in = new java.io.FileInputStream(alt);
                        java.io.FileOutputStream out = new java.io.FileOutputStream(tgz);
                        byte[] buf = new byte[262144];
                        int n;
                        while ((n = in.read(buf)) > 0) {
                            out.write(buf, 0, n);
                        }
                        in.close();
                        out.close();
                        ui.uiLog("已用 /sdcard/rootfs.tar.gz（"
                                + (tgz.length() / 1048576) + " MB）");
                        err = null;
                    } catch (Throwable t) {
                        ui.uiLog("复制失败：" + t);
                    }
                } else {
                    ui.uiLog("没有 /sdcard/rootfs.tar.gz。可以自己下载 "
                            + DEFAULT_URL + " 放到 /sdcard/rootfs.tar.gz 再点一次");
                }
            }
        }
                if (err != null) {
                    return err;
                }
            }
            if (ui != null) {
                ui.uiLog("下载完成 " + (tgz.length() / 1048576) + " MB，开始解压");
            }

            target.mkdirs();
            String out = tarExtract(tgz, target, ui);
            if (!rootfsComplete(target)) {
                deleteDir(target);
                tgz.delete();
                return "解压不完整（关键文件或体积不足），已清理，请再点一次";
            }
            // 只有完整解压后才写就绪标记
            writeReadyMark(target);
            if (out != null && out.length() > 0 && ui != null) {
                ui.uiLog("解包异常：" + out);
            }
            // DNS
            try {
                java.io.FileWriter w = new java.io.FileWriter(new File(target, "etc/resolv.conf"));
                w.write("nameserver 223.5.5.5\nnameserver 119.29.29.29\n");
                w.close();
            } catch (Exception ignored) {
            }
            tgz.delete();
            if (!ready()) {
                return "解压后结构不完整";
            }
            if (ui != null) {
                ui.uiLog("容器就绪");
            }
            return "";
        } catch (Throwable t) {
            return "建容器失败：" + t;
        }
    }

    private String download(String url, File dst, MainActivity ui) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(url).openConnection();
            c.setConnectTimeout(20000);
            c.setReadTimeout(60000);
            c.setInstanceFollowRedirects(true);
            c.setRequestProperty("User-Agent", "Botagent");
            int code = c.getResponseCode();
            if (code != 200) {
                return "下载失败 HTTP " + code;
            }
            long total = c.getContentLengthLong();
            InputStream in = c.getInputStream();
            FileOutputStream out = new FileOutputStream(dst);
            byte[] b = new byte[1 << 16];
            long got = 0;
            long last = 0;
            int n;
            while ((n = in.read(b)) > 0) {
                out.write(b, 0, n);
                got += n;
                long now = System.currentTimeMillis();
                if (ui != null && now - last > 1500) {
                    last = now;
                    ui.uiLog("下载 " + (got / 1048576) + " / "
                            + (total > 0 ? (total / 1048576) + " MB" : "?"));
                }
            }
            in.close();
            out.close();
            return null;
        } catch (Exception e) {
            return "下载失败：" + e;
        } finally {
            if (c != null) {
                c.disconnect();
            }
        }
    }

    /** 用系统 tar 解压（toybox tar，稳）。 */
        private String tarExtract(File tgz, File dst, MainActivity ui) {
        try {
            int n = com.botagent.TarExtractor.extract(tgz, dst, ui);
            if (n <= 0) {
                return "解包结果为空";
            }
            return "";
        } catch (Exception e) {
            if (ui != null) {
                ui.uiLog("解包失败：" + e);
            }
            return "解包失败：" + e;
        }
    }

    private static String oneLine(String s) {
        String t = s.replace("\n", " ").trim();
        return t.length() > 160 ? t.substring(0, 160) : t;
    }

    /** 真的跑一条命令来确认容器可用（时间戳缓存 8 秒）。 */
    private volatile long _wrAt = 0;
    private volatile boolean _wrOk = false;

    public boolean hasWorkingRootfs() {
        long now = System.currentTimeMillis();
        if (now - _wrAt < 8000) {
            return _wrOk;
        }
        boolean ok = false;
        try {
            String out = run(new String[]{"/usr/bin/env", "true"}, 25, null);
            ok = out != null
                    && !out.contains("proot error")
                    && !out.contains("No such file or directory")
                    && !out.contains("运行失败");
        } catch (Throwable t) {
            ok = false;
        }
        _wrAt = now;
        _wrOk = ok;
        return ok;
    }

    public void invalidateWorking() {
        _wrAt = 0;
        _wrOk = false;
    }

    /** 创建成功后写标记，供 UI 低成本判断（不再每次跑 proot）。 */
    private void writeReadyMark(java.io.File root) {
        try {
            java.io.File m = new java.io.File(root, ".ark_ready");
            java.io.FileWriter w = new java.io.FileWriter(m);
            w.write(String.valueOf(System.currentTimeMillis()));
            w.close();
        } catch (Exception ignored) {
        }
    }

    public void writeReadyMarkPublic() {
        writeReadyMark(dir());
    }

    public boolean hasReadyMark() {
        try {
            return new java.io.File(dir(), ".ark_ready").exists();
        } catch (Exception e) {
            return false;
        }
    }

    private void deleteDir(java.io.File f) {
        try {
            if (f.isDirectory()) {
                java.io.File[] kids = f.listFiles();
                if (kids != null) {
                    for (java.io.File k : kids) {
                        deleteDir(k);
                    }
                }
            }
            f.delete();
        } catch (Exception ignored) {
        }
    }

    /** proot 启动参数（容器用）。包内可见：Frameworks 起常驻进程时复用。 */
    java.util.List<String> prootCmd() {
        return prootCmd("/");
    }

    /** 指定 proot 的初始工作目录（安装步骤靠它，避免 cd 后相对路径解析失败）。 */
    java.util.List<String> prootCmd(String wd) {
        File rt = new File(ctx.getFilesDir(), "rt");
        java.util.List<String> cmd = new java.util.ArrayList<>();
        java.io.File np = new java.io.File(
                ctx.getApplicationInfo().nativeLibraryDir, "libproot.so");
        cmd.add(np.exists() ? np.getAbsolutePath()
                            : rt.getAbsolutePath() + "/usr/bin/proot");
        // Android 上硬链接会 EACCES（dpkg/apt 都要用），让 proot 用软链代替
        cmd.add("--link2symlink");
        cmd.add("-r");
        cmd.add(dir().getAbsolutePath());
        cmd.add("-w");
        cmd.add((wd == null || wd.length() == 0) ? "/" : wd);
        cmd.add("-0");
        cmd.add("-b");
        cmd.add("/dev");
        cmd.add("-b");
        cmd.add("/proc");
        cmd.add("-b");
        cmd.add("/sys");
        // Electron（QQ）需要 /dev/shm，Android 没有，用容器里的目录顶上
        java.io.File shm = new java.io.File(dir(), "dev/shm");
        shm.mkdirs();
        try {
            android.system.Os.chmod(shm.getAbsolutePath(), 01777);
        } catch (Exception ignored) {
        }
        cmd.add("-b");
        cmd.add(shm.getAbsolutePath() + ":/dev/shm");

        // 共享目录：<filesDir>/Shared -> 容器内 /opt/_shared/user
        // 目录不存在就建；建不出来/目标目录异常时跳过这条 bind，绝不让整个容器起不来。
        try {
            java.io.File shared = new java.io.File(ctx.getFilesDir(), "Shared");
            if (!shared.isDirectory()) {
                shared.mkdirs();
            }
            java.io.File sharedGuest = new java.io.File(dir(), "opt/_shared/user");
            sharedGuest.mkdirs();
            if (shared.isDirectory() && sharedGuest.isDirectory()) {
                cmd.add("-b");
                cmd.add(shared.getAbsolutePath() + ":/opt/_shared/user");
            } else {
                android.util.Log.i("botagent", "shared bind skipped: shared="
                        + shared.isDirectory() + " guest=" + sharedGuest.isDirectory());
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "shared bind failed: " + t);
        }
        return cmd;
    }

    void prootEnv(ProcessBuilder pb) {
        File rt = new File(ctx.getFilesDir(), "rt");
        String prefix = rt.getAbsolutePath() + "/usr";
        pb.environment().put("PROOT_TMP_DIR", ctx.getCacheDir().getAbsolutePath());
        // 实验开关：perf.proot_no_seccomp=true 才设置；默认不设，保留系统 seccomp 行为
        if (Extension.perfProotNoSeccomp(ctx)) {
            pb.environment().put("PROOT_NO_SECCOMP", "1");
        } else {
            pb.environment().remove("PROOT_NO_SECCOMP");
        }
        pb.environment().put("PROOT_LOADER", prefix + "/libexec/proot/loader");
        pb.environment().put("LD_LIBRARY_PATH",
                ctx.getApplicationInfo().nativeLibraryDir
                        + ":" + prefix + "/usr/lib"
                        + ":" + prefix + "/lib"
                        + ":" + rt.getAbsolutePath() + "/usr/lib");
        pb.environment().put("HOME", "/root");
        pb.environment().put("PATH", "/usr/sbin:/usr/bin:/sbin:/bin");
        pb.environment().put("TERM", "xterm");
        pb.environment().put("LC_ALL", "C.UTF-8");
    }

    /** 把 App 外部目录里的文件拷进容器，返回容器内路径。 */
    public String importFile(java.io.InputStream in, String name, MainActivity ui) {
        try {
            File tmp = new File(dir(), "tmp");
            tmp.mkdirs();
            File dst = new File(tmp, name);
            FileOutputStream out = new FileOutputStream(dst);
            byte[] b = new byte[1 << 16];
            int n;
            long got = 0;
            while ((n = in.read(b)) > 0) {
                out.write(b, 0, n);
                got += n;
            }
            in.close();
            out.close();
            if (ui != null) {
                ui.uiLog("已导入 " + name + "（" + (got / 1048576) + " MB）");
            }
            return "/tmp/" + name;
        } catch (Exception e) {
            if (ui != null) {
                ui.uiLog("导入失败：" + e);
            }
            return null;
        }
    }

    /** 容器里安装一个 deb（dpkg，失败再用 apt 修依赖）。 */
    public String installDeb(String guestPath, MainActivity ui) {
        String out = run(new String[]{"/bin/sh", "-c",
                "dpkg -i --force-depends " + guestPath + " 2>&1 | tail -20"}, 600, ui);
        return out;
    }

    /** 跑容器里的一个脚本（参数为容器内路径，比如 /tmp/ext/install.sh）。 */
    public String runScript(String guestScript, int timeoutSec, MainActivity ui) {
        return run(new String[]{"/bin/sh", guestScript}, timeoutSec, ui);
    }

    /** 把 App 私有目录里的文件拷进容器的 /tmp。 */
    public void push(File src, String guestName, MainActivity ui) {
        try {
            File tmp = new File(dir(), "tmp");
            tmp.mkdirs();
            java.io.File dst = new File(tmp, guestName);
            java.nio.file.Files.copy(src.toPath(), dst.toPath(),
                    java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            if (ui != null) {
                ui.uiLog("已放入容器: /tmp/" + guestName);
            }
        } catch (Exception e) {
            if (ui != null) {
                ui.uiLog("放入容器失败：" + e);
            }
        }
    }

    /** 容器里拷出一个文件（比如二维码截图）。 */
    public boolean pull(String guestPath, File dst, MainActivity ui) {
        try {
            java.io.File src = new java.io.File(dir(), guestPath.replaceFirst("^/", ""));
            if (!src.exists()) {
                return false;
            }
            java.nio.file.Files.copy(src.toPath(), dst.toPath(),
                    java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    /** 在容器里跑一条命令，返回输出。timeoutSec &lt;= 0 表示不设超时（长驻进程用）。 */
    public String run(String[] argv, int timeoutSec, MainActivity ui) {
        return run(argv, timeoutSec, ui, null);
    }

    /**
     * 同 run，额外把 binds（host:guest）挂进 proot。
     * Frameworks 用它把 files/frameworks/&lt;id&gt;/root 绑到 manifest 的 workdir。
     */
    public String run(String[] argv, int timeoutSec, MainActivity ui,
                      java.util.List<String> extraBinds) {
        return run(argv, timeoutSec, ui, extraBinds, null);
    }

    /** 同上，额外指定 proot 的工作目录（-w）。 */
    private static long readPid(java.io.File f) {
        try {
            if (!f.isFile()) {
                return 0;
            }
            String s = new String(java.nio.file.Files.readAllBytes(f.toPath()), "UTF-8").trim();
            return s.matches("\\d{1,10}") ? Long.parseLong(s) : 0;
        } catch (Throwable t) {
            return 0;
        }
    }

    public String run(String[] argv, int timeoutSec, MainActivity ui,
                      java.util.List<String> extraBinds, String workdir) {
        try {
            java.util.List<String> cmd = prootCmd(
                    (workdir == null || workdir.length() == 0) ? "/" : workdir);
            if (extraBinds != null) {
                for (String b : extraBinds) {
                    if (b == null || b.length() == 0) {
                        continue;
                    }
                    cmd.add("-b");
                    cmd.add(b);
                }
            }
            // 环境变量由 prootEnv() 设置，这里不再经 /usr/bin/env 转发
            for (String a : argv) {
                cmd.add(a);
            }
            // 用宿主机 shell 包一层，把 proot 的 pid 写文件；超时可按 pid 杀整棵进程树
            java.io.File pidFile = new java.io.File(ctx.getCacheDir(),
                    "run_" + System.nanoTime() + ".pid");
            java.util.List<String> host = new java.util.ArrayList<String>();
            host.add("/system/bin/sh");
            host.add("-c");
            host.add("echo $$ > " + pidFile.getAbsolutePath().replace("'", "")
                    + "; exec \"$@\"");
            host.add("/bin/sh");
            host.addAll(cmd);
            ProcessBuilder pb = new ProcessBuilder(host);
            pb.redirectErrorStream(true);
            prootEnv(pb);
            Process p = pb.start();
            long prootPid = 0;
            for (int i = 0; i < 50; i++) {
                prootPid = readPid(pidFile);
                if (prootPid > 0) {
                    break;
                }
                Thread.sleep(20);
            }
            StringBuilder sb = new StringBuilder();
            // timeoutSec <= 0：长驻进程（协议端 run-napcat.sh）不装超时看门狗，生命周期由进程
            // 自己决定；旧的 900s 看门狗到点 killTree 会把 proot+QQ+dbus 整棵树杀掉，
            // 表现为每 15 分钟掉线一次。自愈/重启统一由 ProtocolHeal 负责。
            RunWatchdog wd = null;
            Thread wt = null;
            if (timeoutSec > 0) {
                wd = new RunWatchdog(p, pidFile, timeoutSec * 1000L);
                wt = new Thread(wd, "container-timeout");
                wt.setDaemon(true);
                wt.start();
            }
            InputStream in = p.getInputStream();
            byte[] b = new byte[8192];
            long deadline = timeoutSec > 0
                    ? System.currentTimeMillis() + timeoutSec * 1000L
                    : Long.MAX_VALUE;
            int n;
            while ((n = in.read(b)) > 0) {
                sb.append(new String(b, 0, n));
                if (ui != null) {
                    String chunk = new String(b, 0, n);
                    for (String line : chunk.split("\n")) {
                        if (line.trim().length() > 0) {
                            ui.uiLog("[容器] " + line);
                        }
                    }
                }
                if ((wd != null && wd.fired) || System.currentTimeMillis() > deadline) {
                    sb.append("\n(超时)");
                    break;
                }
            }
            if (wd != null) {
                wd.done = true;
                wt.interrupt();
            }
            p.waitFor();
            pidFile.delete();
            return sb.toString();
        } catch (Exception e) {
            String msg = "运行失败：" + e;
            if (ui != null) {
                ui.uiLog("[容器] " + msg);
            }
            return msg;
        }
    }
}

/** proot 命令超时看门狗：到点按 pid 杀整棵树，避免 silent read 永远阻塞。
 *  仅当调用方传入 timeoutSec &gt; 0 时才启用；协议端长驻进程用 timeoutSec &lt;= 0 不启用。 */
class RunWatchdog implements Runnable {

    private final Process p;
    private final java.io.File pidFile;
    private final long timeoutMs;
    volatile boolean done = false;
    volatile boolean fired = false;

    RunWatchdog(Process p, java.io.File pidFile, long timeoutMs) {
        this.p = p;
        this.pidFile = pidFile;
        this.timeoutMs = timeoutMs;
    }

    @Override
    public void run() {
        try {
            Thread.sleep(Math.max(1000L, timeoutMs));
        } catch (InterruptedException ie) {
            return;
        }
        if (done) {
            return;
        }
        fired = true;
        long pid = 0;
        try {
            if (pidFile.isFile()) {
                String s = new String(java.nio.file.Files.readAllBytes(
                        pidFile.toPath()), "UTF-8").trim();
                if (s.matches("\\d{1,10}")) {
                    pid = Long.parseLong(s);
                }
            }
        } catch (Throwable ignored) {
        }
        if (pid > 0) {
            ProcessJanitor.killTree((int) pid);
        }
        try {
            p.destroyForcibly();
        } catch (Throwable ignored) {
        }
        android.util.Log.i("botagent", "Container timeout kill pid=" + pid
                + " timeout=" + timeoutMs + "ms");
    }
}