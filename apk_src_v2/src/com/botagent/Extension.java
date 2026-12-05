package com.botagent;

import android.content.Context;

import org.json.JSONObject;

import java.io.File;

/**
 * 扩展包：用户自己提供的安装包 + 我们这边准备好的适配脚本。
 *
 * 原则：
 *   · App 不下载、不分发任何 QQ 客户端；用户把自己合法取得的包放进来，我们装进容器并运行。
 *   · NapCat 是开源的，许可证允许原样再分发（附全文 + 署名 + 非商业），所以我们内置。
 */
public class Extension {

    public static final String QQ_ID = "qq";

    /** NapCat 官方发布包（原样使用，不修改）。许可证见 assets/napcat/。 */
    public static final String NAPCAT_URL =
            "https://github.com/NapNeko/NapCatQQ/releases/download/v4.18.42/NapCat.Shell.zip";
    public static final String NAPCAT_SHA256 =
            "02e5ff0f79916c1e04c81c1b4590056406fb4293f1f1300c955e71fd08b2829d";
    public static final String NAPCAT_VER = "v4.18.42";

    public final String id;
    public final String name;
    public final String description;

    private final Context ctx;

    public Extension(Context c, String id, String name, String desc) {
        this.ctx = c;
        this.id = id;
        this.name = name;
        this.description = desc == null ? "" : desc;
    }

    public File dir() {
        return new File(new File(ctx.getFilesDir(), "ext"), id);
    }

    public File manifest() {
        return new File(dir(), "ext.json");
    }

    public boolean installed() {
        return new File(dir(), "installed.flag").exists();
    }

    public void markInstalled(boolean on) {
        try {
            File f = new File(dir(), "installed.flag");
            if (on) {
                dir().mkdirs();
                java.io.FileWriter w = new java.io.FileWriter(f);
                w.write(String.valueOf(System.currentTimeMillis()));
                w.close();
            } else {
                f.delete();
            }
        } catch (Exception ignored) {
        }
    }

    /** 用户的安装包（.deb 等），没放就是 null。 */
    public File payload() {
        File[] fs = dir().listFiles();
        if (fs == null) {
            return null;
        }
        for (File f : fs) {
            String n = f.getName().toLowerCase();
            if (f.isFile() && (n.endsWith(".deb") || n.endsWith(".tar.gz") || n.endsWith(".zip"))) {
                return f;
            }
        }
        return null;
    }

    public JSONObject readManifest() {
        try {
            File m = manifest();
            if (!m.exists()) {
                return null;
            }
            byte[] b = new byte[(int) m.length()];
            java.io.FileInputStream in = new java.io.FileInputStream(m);
            in.read(b);
            in.close();
            return new JSONObject(new String(b, "UTF-8"));
        } catch (Exception e) {
            return null;
        }
    }

    /** 写入适配脚本（幂等，每次执行前刷一遍）。 */
    public void writeScripts() {
        dir().mkdirs();
        // perf 段来自 files/aibot/config.json；读不到/非法一律回退安全默认值
        JSONObject perf = perfCfg();
        write("install.sh", QQ_INSTALL);
        write("start.sh", applyPerf(QQ_START, perf));
        write("stop.sh", QQ_STOP);
        write("status.sh", QQ_STATUS);
        write("napcat-install.sh", NAPCAT_INSTALL);
        write("napcat-start.sh", applyPerf(NAPCAT_START, perf));
        write("napcat-run.sh", applyPerf(NAPCAT_RUN, perf));
        write("offline-deps.sh", OFFLINE_DEPS);
        write("napcat-onebot-fix.sh", NAPCAT_ONEBOT_FIX);
        if (!manifest().exists()) {
            write("ext.json", QQ_MANIFEST);
        }
    }

    // ---------- perf 配置（可选，缺省即旧的安全值） ----------
    // files/aibot/config.json:
    //   "perf": {
    //     "nice": 5,                                  // 0~19，非法回退 5
    //     "xvfb_screen": "720x1280x24",               // 只接受 WxHx24，非法回退 720x1280x24
    //     "qq_flags": "--disable-gpu --disable-dev-shm-usage",  // 追加给 QQ，非法回退默认
    //     "proot_no_seccomp": false                   // 实验项，默认关
    //   }

    /** 共享入口：读 files/aibot/config.json 的 perf 段；任何异常都返回空对象。 */
    static JSONObject readPerf(android.content.Context ctx) {
        try {
            File f = new File(ctx.getFilesDir(), "aibot/config.json");
            if (!f.exists() || f.length() <= 0) {
                return new JSONObject();
            }
            java.io.FileInputStream in = new java.io.FileInputStream(f);
            byte[] b = new byte[(int) Math.min(f.length(), 65536)];
            int n = in.read(b);
            in.close();
            if (n <= 0) {
                return new JSONObject();
            }
            JSONObject cfg = new JSONObject(new String(b, 0, n, "UTF-8"));
            JSONObject p = cfg.optJSONObject("perf");
            return p == null ? new JSONObject() : p;
        } catch (Throwable t) {
            return new JSONObject();
        }
    }

    private JSONObject perfCfg() {
        return readPerf(ctx);
    }

    static int niceValue(JSONObject p) {
        try {
            int n = p.optInt("nice", 5);
            return (n >= 0 && n <= 19) ? n : 5;
        } catch (Throwable t) {
            return 5;
        }
    }

    private int perfNice(JSONObject p) {
        return niceValue(p);
    }

    static String normalizeXvfb(String s) {
        String def = "720x1280x24";
        try {
            if (s == null) {
                return def;
            }
            s = s.trim();
            if (!s.matches("\\d{3,4}x\\d{3,4}x24")) {
                return def;
            }
            String[] wh = s.split("x");
            int w = Integer.parseInt(wh[0]);
            int h = Integer.parseInt(wh[1]);
            if (w < 320 || w > 4096 || h < 240 || h > 4096) {
                return def;
            }
            return s;
        } catch (Throwable t) {
            return def;
        }
    }

    /** 给 XvfbKeeper 等宿主侧调用：与 napcat-run 用同一份分辨率配置。 */
    static String perfXvfbScreen(android.content.Context ctx) {
        return normalizeXvfb(readPerf(ctx).optString("xvfb_screen", "720x1280x24"));
    }

    /** 给 XvfbKeeper 等宿主侧调用：与 napcat-run 用同一份 nice 配置。 */
    static String perfNicePrefix(android.content.Context ctx) {
        return "nice -n " + niceValue(readPerf(ctx));
    }

    /** WebView 层类型：none（默认，避免整层离屏合成）| hardware | software。 */
    static int perfWebviewLayer(android.content.Context ctx) {
        String s;
        try {
            s = readPerf(ctx).optString("webview_layer", "none").trim().toLowerCase();
        } catch (Throwable t) {
            s = "none";
        }
        if ("hardware".equals(s)) {
            return android.view.View.LAYER_TYPE_HARDWARE;
        }
        if ("software".equals(s)) {
            return android.view.View.LAYER_TYPE_SOFTWARE;
        }
        return android.view.View.LAYER_TYPE_NONE;
    }

    /** 实验开关：perf.proot_no_seccomp，默认 false；只在 Container.prootEnv 里用。 */
    static boolean perfProotNoSeccomp(android.content.Context ctx) {
        try {
            return readPerf(ctx).optBoolean("proot_no_seccomp", false);
        } catch (Throwable t) {
            return false;
        }
    }

    private String perfXvfb(JSONObject p) {
        return normalizeXvfb(p.optString("xvfb_screen", "720x1280x24"));
    }

    private String perfQqFlags(JSONObject p) {
        String def = "--disable-gpu --disable-dev-shm-usage";
        try {
            String s = p.optString("qq_flags", def).trim();
            if (s.length() == 0 || !s.matches("[A-Za-z0-9_\\-.,:=/ ]+")) {
                return def;
            }
            return s;
        } catch (Throwable t) {
            return def;
        }
    }

    /** 把安全默认值和 perf 覆盖合并，去重；重复参数不会影响 QQ。 */
    private String qqFlagsWithPerf(JSONObject p) {
        java.util.LinkedHashSet<String> set = new java.util.LinkedHashSet<String>();
        addFlags(set, qqFlags());
        addFlags(set, perfQqFlags(p));
        StringBuilder sb = new StringBuilder();
        for (String s : set) {
            if (sb.length() > 0) {
                sb.append(' ');
            }
            sb.append(s);
        }
        return sb.toString();
    }

    private void addFlags(java.util.LinkedHashSet<String> set, String s) {
        if (s == null) {
            return;
        }
        for (String t : s.trim().split("\\s+")) {
            if (t.length() > 0) {
                set.add(t);
            }
        }
    }

    /** 注入 nice / Xvfb / QQ flags；nice 不存在时脚本自动退化为不调整优先级。 */
    private String applyPerf(String script, JSONObject p) {
        int nice = perfNice(p);
        String niceDef = "NICE='nice -n " + nice + "'\n"
                + "command -v nice >/dev/null 2>&1 || NICE=''\n";
        try {
            return script.replace("@@NICE_DEF@@", niceDef)
                    .replace("@@XVFB@@", perfXvfb(p))
                    .replace("@@QQFLAGS@@", qqFlagsWithPerf(p));
        } catch (Throwable t) {
            return script.replace("@@NICE_DEF@@", "NICE=''\n")
                    .replace("@@XVFB@@", "720x1280x24")
                    .replace("@@QQFLAGS@@", qqFlags());
        }
    }

    /** Android 11+ 的 QQ 在 proot 里必须关掉 zygote / GPU 子进程，否则起来就崩。 */
    /** Android 11+ 的 QQ 在 proot 里必须关掉 zygote / GPU 子进程，否则起来就崩。 */
    private String qqFlags() {
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            // 实测：必须彻底关掉 GPU 进程（Android 11 上 /dev/shm 被 SELinux 拦，
            // GPU 子进程一启动就 FATAL，导致 NapCat 永远走不到登录）。
            return "--disable-dev-shm-usage --disable-gpu "
                    + "--disable-gpu-compositing --disable-software-rasterizer "
                    + "--in-process-gpu --disable-features=Vulkan";
        }
        return "";
    }

    private void write(String name, String body) {
        try {
            java.io.FileWriter w = new java.io.FileWriter(new File(dir(), name));
            w.write(body);
            w.close();
        } catch (Exception ignored) {
        }
    }

    private static final String CN_SOURCES =
            "if [ -f /etc/apt/sources.list ]; then\n"
            + "  cp /etc/apt/sources.list /etc/apt/sources.list.bak 2>/dev/null || true\n"
            + "  printf 'deb http://mirrors.tuna.tsinghua.edu.cn/ubuntu-ports jammy main restricted "
            + "universe multiverse\\n"
            + "deb http://mirrors.tuna.tsinghua.edu.cn/ubuntu-ports jammy-updates main restricted "
            + "universe multiverse\\n"
            + "deb http://mirrors.tuna.tsinghua.edu.cn/ubuntu-ports jammy-security main restricted "
            + "universe multiverse\\n' > /etc/apt/sources.list\n"
            + "fi\n";

    // hostUnpackNote：QQ 的 deb 由宿主侧 python 解开（Android 硬链接受限，dpkg 会失败），
    // 这个脚本只负责装运行库、补依赖。
    static final String QQ_INSTALL = "set +e\n"
            + "export DEBIAN_FRONTEND=noninteractive\n"
            + "echo '== 清理上次残留的包管理锁 =='\n"
            + "pkill -9 -f 'apt-get' 2>/dev/null; pkill -9 -f 'dpkg' 2>/dev/null\n"
            + "sleep 2\n"
            + "echo '== 写 DNS =='\n"
            + "printf 'nameserver 223.5.5.5\\nnameserver 119.29.29.29\\n' > /etc/resolv.conf\n"
            + "chmod 644 /etc/resolv.conf\n"
            + "echo '== 清掉半装的 QQ 包 =='\n"
            + "dpkg --remove --force-remove-reinstreq linuxqq >/dev/null 2>&1 || true\n"
            + "rm -f /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock "
            + "/var/cache/apt/archives/lock /var/lib/apt/lists/lock 2>/dev/null\n"
            + "dpkg --configure -a >/dev/null 2>&1 || true\n"
            + "set -e\n"
            + "DEPS_PREINSTALLED=0\n"
            + "[ -x /usr/bin/xdg-open ] && [ -x /usr/bin/Xvfb ] && "
            + "ldconfig -p 2>/dev/null | grep -q libgtk-3 && DEPS_PREINSTALLED=1\n"
            + "echo \"[deps] preinstalled=$DEPS_PREINSTALLED\"\n"
            + "if [ \"$DEPS_PREINSTALLED\" = \"0\" ]; then\n"
            + "echo '== 换国内源 =='\n"
            + CN_SOURCES
            + "apt-get update -o Acquire::Languages=none -o Acquire::Retries=1 -o Acquire::http::Timeout=15 -o Acquire::https::Timeout=15 -o Acquire::ForceIPv4=true 2>&1 | tail -3\n"
            + "echo '== 装 QQ 需要的运行库 =='\n"
            + "apt-get install -y --fix-missing --no-install-recommends -o Acquire::Languages=none -o Acquire::Retries=1 -o Acquire::http::Timeout=15 -o Acquire::https::Timeout=15 -o Acquire::ForceIPv4=true "
            + "--no-install-recommends xvfb libgtk-3-0 libnss3 "
            + "libasound2 libxss1 libgbm1 libxkbcommon0 fonts-noto-cjk "
            + "libxcb-image0 libxcb-keysyms1 libxcb-render-util0 2>&1 | tail -4\n"
            + "fi\n"
            + "echo '== 装你提供的包 =='\n"
            + "dpkg -i /tmp/payload.deb 2>&1 | tail -15 || true\n"
            + "echo '== 补依赖 =='\n"
            + "apt-get install -fy --fix-missing -o Acquire::Languages=none -o Acquire::Retries=1 -o Acquire::http::Timeout=15 -o Acquire::https::Timeout=15 -o Acquire::ForceIPv4=true 2>&1 | tail -4\n"
            + "if [ ! -d /opt/QQ/resources/app ]; then\n"
            + "  echo '== QQ 没装上，补装依赖再试 =='\n"
            + "  apt-get install -y --no-install-recommends xdg-utils libgtk-3-0 "
            + "libnotify4 libnss3 libxss1 libxtst6 libatspi2.0-0 libuuid1 "
            + "libsecret-1-0 2>&1 | tail -3 || true\n"
            + "  dpkg -i /tmp/payload.deb 2>&1 | tail -5 || true\n"
            + "fi\n"
            + "echo '== 结果 =='\n"
            + "ls -d /opt/QQ 2>/dev/null && echo QQ_DIR_OK || echo QQ_DIR_MISSING\n";

    static final String QQ_START = "set -e\n"
            + "@@NICE_DEF@@"
            + "export DISPLAY=:99\n"
            + "pgrep Xvfb >/dev/null || (nohup $NICE Xvfb :99 -screen 0 @@XVFB@@ "
            + ">/tmp/xvfb.log 2>&1 & sleep 3)\n"
            + "QBBIN=$(ls /opt/QQ/qq 2>/dev/null || ls /opt/QQ/bin/qq 2>/dev/null || echo '')\n"
            + "if [ -z \"$QBBIN\" ]; then echo 'QQ_NOT_FOUND 先装 QQ'; exit 2; fi\n"
            + "echo \"QQ: $QBBIN\"\n"
            + "nohup $NICE \"$QBBIN\" --no-sandbox >/tmp/qq.log 2>&1 &\n"
            + "sleep 10\n"
            + "echo '== qq 日志 =='\n"
            + "tail -8 /tmp/qq.log 2>/dev/null || true\n";

    static final String QQ_STOP = "pkill -f '/opt/QQ' 2>/dev/null || true\n"
            + "pkill Xvfb 2>/dev/null || true\n"
            + "echo stopped\n";

    static final String QQ_STATUS = "echo -n 'QQ 进程: '; pgrep -fc '/opt/QQ' 2>/dev/null || echo 0\n"
            + "echo -n 'Xvfb: '; pgrep -c Xvfb 2>/dev/null || echo 0\n"
            + "echo -n 'NapCat: '; pgrep -fc napcat 2>/dev/null || echo 0\n"
            + "(netstat -tln 2>/dev/null || ss -tln 2>/dev/null) | grep -E ':3001|:6099' "
            + "|| echo '端口还没起'\n";

        static final String NAPCAT_INSTALL = "set -e\n"
            + "export DEBIAN_FRONTEND=noninteractive\n"
            + "echo '== 换国内源 =='\n"
            + CN_SOURCES
            + "apt-get update -o Acquire::Retries=2 2>&1 | tail -2\n"
            + "echo '== 基础依赖（xvfb + jq）=='\n"
            + "apt-get install -y --fix-missing --no-install-recommends -o Acquire::Languages=none -o Acquire::Retries=1 -o Acquire::http::Timeout=15 -o Acquire::https::Timeout=15 -o Acquire::ForceIPv4=true "
            + "--no-install-recommends xvfb xauth jq curl ca-certificates 2>&1 | tail -3 || true\n"
            + "QAPP=/opt/QQ/resources/app\n"
            + "test -d $QAPP || { echo 'QQ_NOT_FOUND 先把 QQ 安装包装进容器'; exit 1; }\n"
            + "echo '== 1/3 放 NapCat =='\n"
            + "rm -rf $QAPP/napcat\n"
            + "cp -a /opt/napcat $QAPP/napcat\n"
            + "ls $QAPP/napcat | head -5\n"
            + "echo '== 2/3 写加载器 =='\n"
            + "cat > $QAPP/loadNapCat.cjs <<'EOF'\n"
            + "const path = require('node:path');\n"
            + "const { pathToFileURL } = require('node:url');\n"
            + "if (process.argv.includes('--no-sandbox')) {\n"
            + "  import(pathToFileURL(path.join(__dirname, 'napcat/napcat.mjs')).href);\n"
            + "} else {\n"
            + "  const original = require('./package.napcat-original.json');\n"
            + "  require(path.resolve(__dirname, original.main));\n"
            + "  setTimeout(() => { global.launcher.installPathPkgJson.main = original.main; }, 0);\n"
            + "}\n"
            + "EOF\n"
            + "echo '== 3/3 改 QQ 入口 =='\n"
            + "if [ ! -f $QAPP/package.napcat-original.json ]; then cp -a $QAPP/package.json $QAPP/package.napcat-original.json; fi\n"
            + "if command -v jq >/dev/null 2>&1; then\n"
            + "  jq '.main = \"./loadNapCat.cjs\"' $QAPP/package.napcat-original.json > $QAPP/package.json\n"
            + "else\n"
            + "  # 没 jq 就直接改文本（QQ 的 package.json 是单行 main 字段）\n"
            + "  sed 's#\"main\": *\"[^\"]*\"#\"main\": \"./loadNapCat.cjs\"#' "
            + "$QAPP/package.napcat-original.json > $QAPP/package.json\n"
            + "fi\n"
            + "grep -o '\"main\"[^,]*' $QAPP/package.json | head -1\n"
            + "echo NAPCAT_O\n";

    
    /** NapCat 登录后才生成 onebot11 配置，默认 websocketServers 为空；
     *  后台轮询补上 ws:3001（最多 15 分钟），否则用户装完永远连不上。 */
    static final String NAPCAT_ONEBOT_FIX = "set +e\n"
            + "set +e\n"
            + "CFG_DIR=/opt/QQ/resources/app/napcat/config\n"
            + "LOG=/tmp/onebot-fix.log\n"
            + "echo '[fix] wait for onebot11 config' >> $LOG\n"
            + "for i in $(seq 1 180); do\n"
            + "  cfg=$(ls $CFG_DIR/onebot11_*.json 2>/dev/null | head -1)\n"
            + "  if [ -n \"$cfg\" ]; then\n"
            + "    if grep -q '\"port\": *3001' \"$cfg\" 2>/dev/null; then\n"
            + "      echo '[fix] already has 3001' >> $LOG; exit 0\n"
            + "    fi\n"
            + "    printf '%s' '{\"network\":{\"httpServers\":[],\"httpSseServers\":[],\"httpClients\":[],\"websocketServers\":[{\"name\":\"ws\",\"enable\":true,\"host\":\"127.0.0.1\",\"port\":3001,\"messagePostFormat\":\"array\",\"reportSelfMessage\":false,\"token\":\"\",\"enableForcePushEvent\":true,\"debug\":false,\"heartInterval\":30000}],\"websocketClients\":[],\"plugins\":[]},\"musicSignUrl\":\"\",\"enableLocalFile2Url\":false,\"parseMultMsg\":false}' > /tmp/ob.json\n"
            + "    if [ -s /tmp/ob.json ]; then cp -f /tmp/ob.json \"$cfg\"; echo \"[fix] wrote ws:3001 to $cfg\" >> $LOG; exit 0; fi\n"
            + "  fi\n"
            + "  sleep 5\n"
            + "done\n"
            + "echo '[fix] timeout' >> $LOG\n";

    /** 离线装 QQ 依赖：把 /tmp/deps/*.deb 全部 dpkg 掉，完全不联网。
     *  用于网络被墙 / VPN 拦截 / apt 解析失败的场景。 */
    static final String OFFLINE_DEPS = "set +e\n"
            + "cd /tmp/deps 2>/dev/null || { echo 'DEPS_NOT_FOUND 没找到 /tmp/deps'; exit 1; }\n"
            + "n=$(ls *.deb 2>/dev/null | wc -l)\n"
            + "echo \"== 离线依赖：$n 个包 ==\"\n"
            + "export DEBIAN_FRONTEND=noninteractive\n"
            + "dpkg -i *.deb >/tmp/deps-install.log 2>&1\n"
            + "dpkg --configure -a >>/tmp/deps-install.log 2>&1\n"
            + "echo '== 结果 =='\n"
            + "tail -6 /tmp/deps-install.log\n"
            + "missing=$(dpkg -l 2>/dev/null | grep -c '^i[^i]')\n"
            + "echo \"DEPS_UNCONFIGURED=$missing\"\n"
            + "command -v Xvfb >/dev/null && echo DEPS_OK || echo DEPS_PARTIAL\n";

    /** 常驻版：Xvfb + QQ 独占一个 proot 实例，QQ 不退出实例就不退出。
     *  Android 11 上 proot 退出会带走子进程，所以必须前台跑。 */
    static final String NAPCAT_RUN = "set +e\n"
            + "@@NICE_DEF@@"
            + "export DISPLAY=:99\n"
            + "QAPP=/opt/QQ/resources/app\n"
            + "test -d $QAPP/napcat || { echo 'NAP_NOT_INSTALLED'; exit 1; }\n"
            + "mkdir -p /tmp/.X11-unix /tmp/napcat-plugin-uploads\n"
            + "chmod 1777 /tmp/.X11-unix /dev/shm 2>/dev/null\n"
            + "chmod 777 /tmp/napcat-plugin-uploads 2>/dev/null\n"
            + "chmod -R a+rX $QAPP/napcat 2>/dev/null\n"
            + "[ -e /opt/QQ/node_modules ] || cp -a $QAPP/napcat/node_modules /opt/QQ/node_modules 2>/dev/null\n"
            + "pkill -9 -x qq 2>/dev/null; pkill -9 -x exe 2>/dev/null\n"
            // ProtocolRestarter 会先用独立 proot 常驻拉起 Xvfb，并用这个标记
            // 告诉本脚本"别再杀掉刚拉起的 Xvfb"；普通冷启动仍按老逻辑清理。
            + "if [ -f /tmp/.arkstar_keep_xvfb ]; then rm -f /tmp/.arkstar_keep_xvfb; "
            + "else pkill -9 Xvfb 2>/dev/null; fi\n"
            + "for p in $(pgrep -f '/opt/QQ' 2>/dev/null); do kill -9 $p 2>/dev/null; done\n"
            + "sleep 3\n"
            + "i=0; while (netstat -tln 2>/dev/null || ss -tln 2>/dev/null) | grep -q ':6099' && [ $i -lt 10 ]; do\n"
            + "  sleep 1; i=$((i+1))\n"
            + "done\n"
            + "if (netstat -tln 2>/dev/null || ss -tln 2>/dev/null) | grep -q ':6099'; then\n"
            + "  echo '6099 仍被占用，可能还有残留进程' | tee -a $LOG\n"
            + "fi\n"
            + "pgrep Xvfb >/dev/null || (nohup $NICE Xvfb :99 -screen 0 @@XVFB@@ >/dev/null 2>&1 &)\n"
            + "sleep 4\n"
            + "cd /opt/QQ\n"
            + "LOG=/tmp/napcat-run.log\n"
            + "UINLOCK=$QAPP/napcat/.bot_uin\n"
            + "UIN=$(ls $QAPP/napcat/config/onebot11_*.json 2>/dev/null | head -1 | "
            + "sed 's#.*onebot11_##; s#\\.json##')\n"
            + "if [ -f $UINLOCK ]; then\n"
            + "  prev=$(cat $UINLOCK 2>/dev/null)\n"
            + "  if [ -n \"$prev\" ] && [ -n \"$UIN\" ] && [ \"$prev\" != \"$UIN\" ]; then\n"
            + "    echo \"账号不一致（上次 $prev，这次 $UIN），为免频繁重登已中止\" | tee -a $LOG\n"
            + "    exit 1\n"
            + "  fi\n"
            + "fi\n"
            + "[ -n \"$UIN\" ] && echo \"$UIN\" > $UINLOCK\n"
            + "[ -n \"$UIN\" ] && export NAPCAT_QUICK_ACCOUNT=\"$UIN\" && "
            + "echo \"快速登录账号: $UIN\" >> $LOG\n"
            + "rm -f $LOG 2>/dev/null; touch $LOG 2>/dev/null; chmod 666 $LOG 2>/dev/null\n"
            + "THROT=/tmp/.napcat_last_start\n"
            + "now=$(date +%s)\n"
            + "if [ -f $THROT ]; then\n"
            + "  last=$(cat $THROT 2>/dev/null)\n"
            + "  gap=$((now - last))\n"
            + "  if [ $gap -lt 300 ] && (netstat -tln 2>/dev/null || ss -tln 2>/dev/null) | grep -q ':6099'; then\n"
            + "    echo \"刚刚启动过（${gap}s 前），协议端还在跑，跳过重启\" | tee -a $LOG\n"
            + "    exit 0\n"
            + "  fi\n"
            + "fi\n"
            + "echo $now > $THROT\n"
            + "echo '== runner v2 ==' >> $LOG\n"
            + "echo '== QQ 前台运行（proot 常驻）==' >> $LOG\n"
            // 参考 astrbot-for-android：独立 HOME/XDG、dbus 包装、关 Vulkan
            + "export HOME=/root/qq-home\n"
            + "export XDG_CONFIG_HOME=$HOME/.config XDG_DATA_HOME=$HOME/.local/share\n"
            + "export XDG_CACHE_HOME=$HOME/.cache XDG_RUNTIME_DIR=/root/qq-runtime\n"
            + "mkdir -p $XDG_CONFIG_HOME $XDG_DATA_HOME $XDG_CACHE_HOME $XDG_RUNTIME_DIR\n"
            + "chmod 700 $XDG_RUNTIME_DIR 2>/dev/null\n"
            + "if command -v dbus-run-session >/dev/null 2>&1; then\n"
            + "  DISPLAY=:99 $NICE dbus-run-session -- ./qq --no-sandbox @@QQFLAGS@@ "
            + "--disable-features=Vulkan >> $LOG 2>&1\n"
            + "else\n"
            + "  DISPLAY=:99 $NICE ./qq --no-sandbox @@QQFLAGS@@ "
            + "--disable-features=Vulkan >> $LOG 2>&1\n"
            + "fi\n"
            + "echo '== QQ 已退出 ==' >> $LOG\n";

    static final String NAPCAT_START = "set -e\n"
            + "@@NICE_DEF@@"
            + "export DISPLAY=:99\n"
            + "QAPP=/opt/QQ/resources/app\n"
            + "test -d $QAPP/napcat || { echo 'NAPCAT_NOT_INSTALLED 先点安装 NapCat'; exit 1; }\n"
            + "grep -q loadNapCat $QAPP/package.json || echo 'WARN 入口可能没改'\n"
            + "pgrep Xvfb >/dev/null || (nohup $NICE Xvfb :99 -screen 0 @@XVFB@@ >/tmp/xvfb.log 2>&1 & sleep 3)\n"
            + "if pgrep -f '/opt/QQ/qq' >/dev/null; then\n"
            + "  if (netstat -tln 2>/dev/null || ss -tln 2>/dev/null) | grep -q ':6099'; then\n"
            + "    echo 'QQ 已在跑（6099 正常）'; exit 0\n"
            + "  else\n"
            + "    echo '发现残留 QQ 但 6099 不通，重启一下'\n"
            + "    pkill -9 -f '/opt/QQ/qq' 2>/dev/null; pkill -9 Xvfb 2>/dev/null; sleep 2\n"
            + "  fi\n"
            + "fi\n"
            + "chmod -R a+rX /opt/QQ/resources/app/napcat 2>/dev/null; "
            + "chmod a+rX /opt/QQ/lib*.so /opt/QQ/*.so* 2>/dev/null; "
            + "chmod 1777 /dev/shm 2>/dev/null; "
            + "mkdir -p /tmp/napcat-plugin-uploads && chmod 777 /tmp/napcat-plugin-uploads; "
            + "mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix\n"
            + "cd /opt/QQ\n"
            + "UIN=$(ls $QAPP/napcat/config/onebot11_*.json 2>/dev/null | "
            + "sed -n 's/.*onebot11_\\([0-9][0-9]*\\)\\.json/\\1/p' | head -1)\n"
            + "if [ -n \"$UIN\" ]; then\n"
            + "  # NapCat 的快速登录看的是这个环境变量；-q 参数在容器里会被吃掉\n"
            + "  export NAPCAT_QUICK_ACCOUNT=\"$UIN\"\n"
            + "  echo \"[启动] 快速登录 uin=$UIN（免扫码，失败自动回二维码）\"\n"
            + "else\n"
            + "  echo \"[启动] 没有历史账号，用二维码登录\"\n"
            + "fi\n"
            + "nohup $NICE ./qq --no-sandbox @@QQFLAGS@@ > /tmp/napcat.log 2>&1 &\n"
            + "echo '== 等登录结果（最多 60 秒）=='\n"
            + "for i in 1 2 3 4 5 6 7 8 9 10 11 12; do\n"
            + "  sleep 5\n"
            + "  (netstat -tln 2>/dev/null || ss -tln 2>/dev/null) | grep -q ':3001' && break\n"
            + "  grep -qa '二维码解码URL' /tmp/napcat.log 2>/dev/null && break\n"
            + "done\n"
            + "if (netstat -tln 2>/dev/null || ss -tln 2>/dev/null) | grep -q ':3001'; then\n"
            + "  echo '== 登录成功（3001 已监听，免扫码）=='\n"
            + "elif grep -qa '二维码解码URL' /tmp/napcat.log 2>/dev/null; then\n"
            + "  echo '== 需要扫码：二维码已生成，去控制台点「扫码」=='\n"
            + "else\n"
            + "  echo '== 状态未知，请看下面的日志 =='\n"
            + "fi\n"
            + "echo '== 日志（含二维码 URL / WebUI）=='\n"
            + "grep -aiE 'qrcode|二维码|WebUi|6099|3001|Token' /tmp/napcat.log 2>/dev/null | tail -12 || tail -20 /tmp/napcat.log\n"
            + "echo '== 端口 =='\n"
            + "(netstat -tln 2>/dev/null || ss -tln 2>/dev/null) | grep -E ':3001|:6099' || echo '端口还没起（多半还没扫码）'\n";

    static final String QQ_MANIFEST = "{\n"
            + "  \"id\": \"qq\",\n"
            + "  \"name\": \"QQ 协议端（用户自备安装包）\",\n"
            + "  \"version\": 1,\n"
            + "  \"note\": \"本扩展不包含任何 QQ 客户端。请自行从官方渠道获取 arm64 版安装包，"
            + "用「导入安装包」放进来，再点安装。\"\n"
            + "}\n";
}
