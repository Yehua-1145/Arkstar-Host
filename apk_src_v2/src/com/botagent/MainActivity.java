package com.botagent;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.KeyEvent;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;

/**
 * Botagent 2.0：一体化控制台
 *
 * 首屏是本地 setup.html（向导 + 状态），配置写进 App 私有目录。
 * 服务起来后可以进 8080 的完整控制台；服务没起就退回向导页。
 *
 * 注意：不用匿名内部类（老版本 d8 会在 $1.class 上崩）。
 */
public class MainActivity extends Activity {

    /** 进程级启动时间；静态只初始化一次，供 perfSnapshot 的 uptime_s 用。 */
    static final long PROCESS_START_MS = System.currentTimeMillis();
    /** 框架存活校准节流（onResume 可能频繁触发）。 */
    static volatile long LAST_FW_RECONCILE = 0L;
    /** 预装只调度一次。 */
    static volatile boolean provisionScheduled = false;
    /** 孤儿进程清理节流。 */
    static volatile long LAST_JANITOR = 0L;
    /** proot 补文件自愈节流/重入。 */
    static volatile long LAST_HEAL = 0L;
    static final java.util.concurrent.atomic.AtomicBoolean HEALING =
            new java.util.concurrent.atomic.AtomicBoolean(false);

    WebView web;
    /** 当前是否停在框架 WebUI（返回键要回控制台）。 */
    boolean frameworkOpen = false;
    android.widget.FrameLayout root;
    android.widget.FrameLayout navBar;
    android.widget.TextView prevBtn;
    android.widget.TextView nextBtn;
    boolean onConsole = false;

    /** AstrBot 面板免登录：待注入到目标页 localStorage 的 token（仅一次）。 */
    volatile String pendingAuthToken = "";
    String panelAuthToken = "";
    volatile String pendingAuthUser = "";
    volatile int pendingAuthPort = 0;

    void clearPendingAuth() {
        pendingAuthToken = "";
        pendingAuthUser = "";
        pendingAuthPort = 0;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        android.util.Log.i("botagent", "ONCREATE_INTENT " + getIntent());
        handleDebExtra(getIntent());
        handleFwExtra(getIntent());
        handleNotifyTestExtra(getIntent());

        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(true);
        s.setAllowContentAccess(true);
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setSaveFormData(false);
        s.setGeolocationEnabled(false);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setUseWideViewPort(false);
        s.setLoadWithOverviewMode(false);
        try {
            s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        } catch (Throwable ignored) {
        }
        // file:// 页面要能 fetch 127.0.0.1:8080 上的本地接口，否则控制台全是"读不到"
        try {
            s.setAllowUniversalAccessFromFileURLs(true);
            s.setAllowFileAccessFromFileURLs(true);
        } catch (Throwable ignored) {
        }

        web.setBackgroundColor(0xFF0D1117);
        web.setLayerType(Extension.perfWebviewLayer(this), null);
        web.setOverScrollMode(android.view.View.OVER_SCROLL_NEVER);
        web.setWebViewClient(new PageClient(this));
        web.addJavascriptInterface(new Bridge(this), "Android");
        // 写一个 VERSION 文件，供 /api/update_check 比较版本
        try {
            String vn = getPackageManager()
                    .getPackageInfo(getPackageName(), 0).versionName;
            java.io.File vf = new java.io.File(new java.io.File(getFilesDir(), "aibot"),
                    "VERSION");
            vf.getParentFile().mkdirs();
            java.io.FileWriter vw = new java.io.FileWriter(vf);
            vw.write(vn);
            vw.close();
        } catch (Throwable ignored) {
        }

        // onCreate 里自启服务
        try {
            // 之前要求 config 里必须有 api_key 才启动，导致"全新安装后服务永远不起"
            // 现在：只要不是首次引导未完成，就启动服务（key 可以在控制台里补）
            // 无条件启动：首次安装也要把运行时/服务带起来（引导页依赖它）
            startServices();
        } catch (Throwable t2) {
            android.util.Log.i("botagent", "启动服务失败 " + t2);
        }
        try {
            IdleManager.start(this);
        } catch (Throwable ignored) {
        }
        try {
            PortScanner.start(this);
        } catch (Throwable ignored) {
        }
        // 全新安装兜底：没人点「创建容器」时 3.5 秒后自动建（只一次）
        try {
            if (!container().ready()) {
                new Handler(Looper.getMainLooper()).postDelayed(
                        new AutoContainerCreate(this), 3500L);
            }
        } catch (Throwable ignored) {
        }
        getWindow().setBackgroundDrawable(
                new android.graphics.drawable.ColorDrawable(0xFF08181b));

        // 外层 FrameLayout：WebView 铺满，底部叠一条原生导航（不依赖 HTML 定位）
        root = new android.widget.FrameLayout(this);
        root.setBackgroundColor(0xFF08181b);
        root.addView(web, new android.widget.FrameLayout.LayoutParams(
                android.widget.FrameLayout.LayoutParams.MATCH_PARENT,
                android.widget.FrameLayout.LayoutParams.MATCH_PARENT));

        navBar = buildNavBar();
        android.widget.FrameLayout.LayoutParams navLp =
                new android.widget.FrameLayout.LayoutParams(
                        android.widget.FrameLayout.LayoutParams.MATCH_PARENT,
                        android.widget.FrameLayout.LayoutParams.WRAP_CONTENT,
                        android.view.Gravity.BOTTOM);
        // 原生底部「上一步/下一步」栏已去掉（页面内自带动按钮）
        navBar.setVisibility(android.view.View.GONE);
        setContentView(root);
        // ensureProotAtStart：proot 与 loader 缺一个，容器里所有命令都会 ENOENT
        try {
            long hn = System.currentTimeMillis();
            if (hn - LAST_HEAL > 60000L && HEALING.compareAndSet(false, true)) {
                LAST_HEAL = hn;
                try {
                    new RuntimeManager(this, false).ensureProotBinPublic();
                    healProot();
                } finally {
                    HEALING.set(false);
                }
            }
        } catch (StackOverflowError so) {
            LAST_HEAL = System.currentTimeMillis();
            android.util.Log.i("botagent", "HEAL StackOverflow，冷却 60 秒 " + so);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "HEAL 启动自愈异常 " + t);
        }

        // 调试/自动化入口：am start -n com.botagent/.MainActivity --ez prep true
        try {
            if (getIntent() != null && getIntent().getBooleanExtra("prep", false)) {
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new PrepTrigger(this), 1500);
            }
            if (getIntent() != null && getIntent().getBooleanExtra("qq", false)) {
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new QqInstallTrigger(this), 2000);
            }
            if (getIntent() != null && getIntent().getBooleanExtra("prepare", false)) {
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new PrepAllTrigger(this), 1200);
            }
            if (getIntent() != null && getIntent().getBooleanExtra("svc", false)) {
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new SvcTrigger(this), 1000);
            }
            if (getIntent() != null && getIntent().getBooleanExtra("vproot", false)) {
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new VProotTrigger(this), 1200);
            }
            if (getIntent() != null && getIntent().getBooleanExtra("probe", false)) {
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new ProbeTrigger(this), 1200);
            }
            if (getIntent() != null && getIntent().getBooleanExtra("verify", false)) {
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new VerifyTrigger(this), 1200);
            }
            if (getIntent() != null && getIntent().getBooleanExtra("run", false)) {
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new RunTrigger(this), 1800);
            }
            if (getIntent() != null && getIntent().hasExtra("cmd")) {
                String cc = getIntent().getStringExtra("cmd");
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new CmdTrigger(this, cc), 1800);
            }
            if (getIntent() != null && getIntent().getBooleanExtra("nap", false)) {
                new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                        new NapTrigger(this), 2500);
            }
        } catch (Throwable t3) {
            android.util.Log.i("botagent", "TRIGGER 异常 " + t3);
        }

        // 引导只走一次：完成过（setup_done 标记）就直接进控制台，
        // 没完成过才显示引导页。这里是"关闭引导"，不是每次启动判断配置。
        if (isSetupDone()) {
            onConsole = true;
            showNav(false);
            web.loadUrl(pageUrl("console.html"));
        } else {
            web.loadUrl(pageUrl("setup.html"));
        }

        // 冷启动后自动恢复协议端（安装/重启会把 QQ 一起带走）
        new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(
                new AutoProtoKick(this), 9000);
    }


    /** App 已在运行时收到 am start：把这些 extra 也执行一遍。 */


    /** 调试：--es deb "<sdcard 路径>"，复制到 payload 目录并安装。 */
    void handleDebExtra(android.content.Intent it) {
        if (it == null || !it.hasExtra("deb")) {
            return;
        }
        String path = it.getStringExtra("deb");
        if (path == null || path.length() == 0) {
            return;
        }
        new Thread(new DebImportJob(this, path)).start();
    }

    /** 调试用：--es fw "动作:id"，方便命令行验证框架链路。 */
    void handleFwExtra(android.content.Intent it) {
        if (it == null || !it.hasExtra("fw")) {
            return;
        }
        String spec = it.getStringExtra("fw");
        if (spec == null) {
            return;
        }
        final String s = spec.trim();
        new Thread(new FwJob(this, s)).start();
    }

    /** P0 调试入口：am start -n com.botagent/.MainActivity --es notify_test 1
     *  触发一条高优先级测试通知（验证 arkstar_alerts 通道可用）。 */
    void handleNotifyTestExtra(android.content.Intent it) {
        if (it == null) {
            return;
        }
        boolean on = it.getBooleanExtra("notify_test", false);
        String v = it.getStringExtra("notify_test");
        if (v != null) {
            v = v.trim();
            on = on || "1".equals(v) || "true".equalsIgnoreCase(v)
                    || "yes".equalsIgnoreCase(v);
        }
        if (!on) {
            return;
        }
        try {
            AlertNotifier.test(this);
            android.util.Log.i("botagent", "NOTIFY 调试通知已触发");
        } catch (Throwable t) {
            android.util.Log.i("botagent", "NOTIFY 调试通知失败 " + t);
        }
        // 消费掉 extra：避免 onResume 兜底路径重复触发
        try {
            it.removeExtra("notify_test");
        } catch (Throwable ignored) {
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        // 兜底：个别 ROM 重新投递 intent 时不一定走 onNewIntent，resume 时再消费一次
        handleNotifyTestExtra(getIntent());
        // App 冷启动/恢复时校准框架状态：状态文件写 running 但进程已死的要标回 stopped
        try {
            long now = System.currentTimeMillis();
            if (now - LAST_FW_RECONCILE > 5000L) {
                LAST_FW_RECONCILE = now;
                new Thread(new FwReconcileTask(this), "fw-reconcile").start();
            }
            if (!provisionScheduled) {
                provisionScheduled = true;
                new Handler(Looper.getMainLooper())
                        .postDelayed(new ProvisionTrigger(this), 5000L);
            } else {
                // 后续 onResume 继续重试未完成的依赖（provisionAsync 内部幂等/判忙）
                Frameworks.autoProvisionBuiltin(this);
            }
            long jn = System.currentTimeMillis();
            if (jn - LAST_JANITOR > 60000L) {
                LAST_JANITOR = jn;
                new Thread(new JanitorTask(this), "janitor").start();
            }
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void onBackPressed() {
        if (frameworkOpen) {
            frameworkOpen = false;
            try {
                web.loadUrl(pageUrl("console.html"));
                return;
            } catch (Throwable ignored) {
            }
        }
        super.onBackPressed();
    }

    @Override
    protected void onNewIntent(android.content.Intent intent) {
        android.util.Log.i("botagent", "ONNEWINTENT " + intent);
        super.onNewIntent(intent);
        setIntent(intent);
        if (intent == null) {
            return;
        }
        try {
            handleDebExtra(intent);
            handleFwExtra(intent);
            handleNotifyTestExtra(intent);
            if (intent.getBooleanExtra("prepare", false)) {
                new Thread(new PrepareAllRunner(this)).start();
            }
            if (intent.getBooleanExtra("svc", false)) {
                startServices();
            }
            if (intent.getBooleanExtra("qq", false)) {
                new Thread(new ExtInstaller(this)).start();
            }
            if (intent.getBooleanExtra("nap", false)) {
                new Thread(new NapCatInstaller(this)).start();
            }
            if (intent.getBooleanExtra("run", false)) {
                new Thread(new ExtRunner2(this, "napcat-run", 0)).start();
            }
            if (intent.getBooleanExtra("verify", false)) {
                new VerifyTrigger(this).run();
            }
            if (intent.getBooleanExtra("probe", false)) {
                new ProbeTrigger(this).run();
            }
            if (intent.hasExtra("cmd")) {
                new CmdTrigger(this, intent.getStringExtra("cmd")).run();
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "onNewIntent 异常 " + t);
        }
    }

    /** 原生底部导航：左「上一步」，中间「下一步」。 */
    private android.widget.FrameLayout buildNavBar() {
        float d = getResources().getDisplayMetrics().density;

        android.widget.FrameLayout bar = new android.widget.FrameLayout(this);
        android.graphics.drawable.GradientDrawable bg =
                new android.graphics.drawable.GradientDrawable(
                        android.graphics.drawable.GradientDrawable.Orientation.TOP_BOTTOM,
                        new int[]{0xF20B2226, 0xFF071619});
        bg.setStroke((int) (1 * d), 0x14FFFFFF);
        bar.setBackground(bg);

        int padH = (int) (16 * d), padV = (int) (12 * d);
        bar.setPadding(padH, padV, padH, padV + (int) (12 * d));

        // 上一步（左下，文字按钮）
        prevBtn = new android.widget.TextView(this);
        prevBtn.setText("\u2039");          // ‹
        prevBtn.setTextSize(24f);
        prevBtn.setTextColor(0xFF8FB3B7);
        prevBtn.setGravity(android.view.Gravity.CENTER);
        prevBtn.setContentDescription("上一步");
        prevBtn.setOnClickListener(new NavPrev(this));
        android.widget.FrameLayout.LayoutParams prevLp =
                new android.widget.FrameLayout.LayoutParams(
                        (int) (44 * d), (int) (44 * d),
                        android.view.Gravity.START | android.view.Gravity.CENTER_VERTICAL);
        prevLp.leftMargin = (int) (4 * d);
        bar.addView(prevBtn, prevLp);

        // 下一步（正中，青色胶囊）
        nextBtn = new android.widget.TextView(this);
        nextBtn.setText("下一步");
        nextBtn.setTextSize(15.5f);
        nextBtn.setTypeface(null, android.graphics.Typeface.BOLD);
        nextBtn.setTextColor(0xFF04211F);
        nextBtn.setGravity(android.view.Gravity.CENTER);
        nextBtn.setPadding(0, (int) (15 * d), 0, (int) (15 * d));
        android.graphics.drawable.GradientDrawable pill =
                new android.graphics.drawable.GradientDrawable(
                        android.graphics.drawable.GradientDrawable.Orientation.LEFT_RIGHT,
                        new int[]{0xFF2EE6D6, 0xFF12B3A2});
        pill.setCornerRadius(14 * d);
        nextBtn.setBackground(pill);
        nextBtn.setOnClickListener(new NavNext(this));
        android.widget.FrameLayout.LayoutParams nextLp =
                new android.widget.FrameLayout.LayoutParams(
                        android.widget.FrameLayout.LayoutParams.MATCH_PARENT,
                        android.widget.FrameLayout.LayoutParams.WRAP_CONTENT,
                        android.view.Gravity.CENTER);
        nextLp.leftMargin = (int) (48 * d);
        nextLp.rightMargin = (int) (48 * d);
        bar.addView(nextBtn, nextLp);

        bar.setVisibility(android.view.View.GONE);
        return bar;
    }

    /** JS 告诉原生当前在第几步（1..4，5=完成页）。 */
    void syncNav(int step, int total) {
        if (navBar == null) {
            return;
        }
        runOnUiThread(new NavSync(this, step, total));
    }

    // ---------- 页面切换 ----------
    // ---------------- root（可选） ----------------

    static final String[] SU_PATHS = {
            "/system/bin/su", "/system/xbin/su", "/sbin/su",
            "/debug_ramdisk/su", "/su/bin/su", "su"
    };

    private java.io.File rootFlag() {
        java.io.File d = new java.io.File(getFilesDir(), "aibot");
        d.mkdirs();
        return new java.io.File(d, "root_mode.json");
    }

    boolean rootEnabled() {
        try {
            String t = readSmall(rootFlag());
            return t.contains("\"enabled\":true") || t.contains("\"enabled\": true");
        } catch (Throwable t) {
            return false;
        }
    }

    void rootSetEnabled(boolean on) {
        try {
            java.io.FileWriter w = new java.io.FileWriter(rootFlag());
            w.write("{\"enabled\":" + (on ? "true" : "false") + "}");
            w.close();
        } catch (Throwable ignored) {
        }
    }

    static String findSu() {
        for (String p : SU_PATHS) {
            try {
                if (p.equals("su")) {
                    // 交给 PATH 解析，能跑到就算有
                    Process t = Runtime.getRuntime().exec(new String[]{"sh", "-c", "command -v su"});
                    java.io.BufferedReader r = new java.io.BufferedReader(
                            new java.io.InputStreamReader(t.getInputStream()));
                    String line = r.readLine();
                    t.waitFor();
                    if (line != null && line.trim().length() > 0) {
                        return line.trim();
                    }
                    continue;
                }
                java.io.File f = new java.io.File(p);
                if (f.exists() && f.canExecute()) {
                    return p;
                }
            } catch (Throwable ignored) {
            }
        }
        return "";
    }

    /** 执行 su -c cmd，返回 "uid=0(root)..." 或错误字符串。timeoutMs 内没结果就算失败。 */
    static String execSu(String su, String cmd, int timeoutMs) {
        Process p = null;
        final StringBuilder out = new StringBuilder();
        try {
            p = Runtime.getRuntime().exec(new String[]{su, "-c", cmd});
            final java.io.BufferedReader r = new java.io.BufferedReader(
                    new java.io.InputStreamReader(p.getInputStream()));
            final java.io.BufferedReader e = new java.io.BufferedReader(
                    new java.io.InputStreamReader(p.getErrorStream()));
            final Process fp = p;
            Thread rd = new Thread(new Runnable() {
                public void run() {
                    try {
                        String l;
                        while ((l = r.readLine()) != null) {
                            out.append(l).append('\n');
                        }
                    } catch (Throwable ignored) {
                    }
                }
            });
            Thread re = new Thread(new Runnable() {
                public void run() {
                    try {
                        String l;
                        while ((l = e.readLine()) != null) {
                            out.append(l).append('\n');
                        }
                    } catch (Throwable ignored) {
                    }
                }
            });
            rd.start();
            re.start();
            long deadline = System.currentTimeMillis() + timeoutMs;
            while (System.currentTimeMillis() < deadline) {
                try {
                    int code = fp.exitValue();
                    rd.join(400);
                    re.join(400);
                    return out.toString().trim().isEmpty()
                            ? ("(exit " + code + ")") : out.toString().trim();
                } catch (IllegalThreadStateException alive) {
                    try {
                        Thread.sleep(120);
                    } catch (InterruptedException ignored) {
                    }
                }
            }
            try {
                fp.destroy();
            } catch (Throwable ignored) {
            }
            return out.toString().trim();
        } catch (Throwable t) {
            return "ERR " + t;
        } finally {
            try {
                if (p != null) {
                    p.destroy();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    static String readSmall(java.io.File f) {
        try {
            java.io.ByteArrayOutputStream bo = new java.io.ByteArrayOutputStream();
            java.io.FileInputStream in = new java.io.FileInputStream(f);
            byte[] buf = new byte[2048];
            int n;
            while ((n = in.read(buf)) > 0) {
                bo.write(buf, 0, n);
            }
            in.close();
            return new String(bo.toByteArray(), "UTF-8");
        } catch (Throwable t) {
            return "";
        }
    }

    /** 插件页（桌面布局）用宽视口渲染：980px 布局 + 缩放适配屏幕。 */
    void setPluginWideMode(boolean wide) {
        try {
            android.webkit.WebSettings ws = web.getSettings();
            ws.setUseWideViewPort(wide);
            ws.setLoadWithOverviewMode(wide);
        } catch (Throwable ignored) {
        }
    }

    /** 热更新：files/web 仅在版本标记与当前 APK 一致时使用，否则回退 assets。 */
    String pageUrl(String name) {
        try {
            java.io.File webDir = new java.io.File(getFilesDir(), "web");
            String apkVer = apkVersionName();
            java.io.File verFile = new java.io.File(webDir, ".version");
            String cachedVer = "";
            if (verFile.isFile()) {
                byte[] b = new byte[(int) Math.min(verFile.length(), 128)];
                java.io.FileInputStream in = new java.io.FileInputStream(verFile);
                int n = in.read(b);
                in.close();
                cachedVer = n <= 0 ? "" : new String(b, 0, n, "UTF-8").trim();
            }
            if (webDir.isDirectory() && apkVer.length() > 0 && apkVer.equals(cachedVer)) {
                java.io.File f = new java.io.File(webDir, name);
                if (f.exists() && f.length() > 512) {
                    return "file://" + f.getAbsolutePath() + "?v=" + apkVer;
                }
            } else if (webDir.isDirectory()) {
                // 旧版热更新目录：改名 .stale，避免继续加载旧界面
                java.io.File stale = new java.io.File(getFilesDir(),
                        "web.stale." + System.currentTimeMillis() / 1000);
                webDir.renameTo(stale);
                android.util.Log.i("botagent", "网页缓存版本不匹配（" + cachedVer
                        + " vs " + apkVer + "），已忽略 " + webDir);
            }
        } catch (Throwable ignored) {
        }
        String v = "";
        try {
            v = apkVersionName();
        } catch (Throwable ignored) {
        }
        return "file:///android_asset/" + name
                + (v.length() > 0 ? ("?v=" + v) : "");
    }

    String apkVersionName() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Throwable t) {
            return "";
        }
    }

    /** 离线装依赖：把 /sdcard/botagent-deps/*.deb 打进容器 /tmp/deps 再 dpkg。 */
    void offlineDeps() {
        new Thread(new OfflineDepsTask(this)).start();
    }

    /** 自检/申请 root：返回 JSON 字符串给前端。ask=true 时会真的去弹授权框。 */
    String rootStatusJson(boolean ask) {
        String su = findSu();
        boolean has = su.length() > 0;
        boolean granted = false;
        String msg = "";
        if (has) {
            String out = execSu(su, "id", ask ? 30000 : 6000);
            granted = out != null && out.contains("uid=0");
            msg = (out == null ? "" : out.replace("\n", " ").trim());
            if (msg.length() > 120) {
                msg = msg.substring(0, 120);
            }
        } else {
            msg = "设备上没有 su（未 root，或用的是隐藏 root）";
        }
        StringBuilder b = new StringBuilder();
        b.append("{\"su_found\":").append(has)
         .append(",\"granted\":").append(granted)
         .append(",\"enabled\":").append(rootEnabled())
         .append(",\"su_path\":\"").append(su.replace("\"", ""))
         .append("\",\"msg\":\"")
         .append(msg.replace("\"", "'").replace("\\", "/"))
         .append("\"}");
        return b.toString();
    }

    /** 一键启动：协议端（QQ+NapCat）→ 机器人，中间等端口就绪。 */
    void startAll() {
        new Thread(new StartAllTask(this)).start();
    }

    /** 自检：返回 JSON 数组字符串，前端直接渲染。 */
    String selfCheckJson() {
        StringBuilder sb = new StringBuilder("[");
        boolean first = true;

        Object[][] items = new Object[][]{
                {"容器", container().ready(), "点第 3 步「创建容器」"},
                {"运行时", runtimeReady(), "点第 4 步「启动机器人」"},
                {"无障碍", portOpen(8081, 300), "第 2 步打开无障碍"},
                {"协议端 6099", portOpen(6099, 400), "第 3 步点「启动协议端」"},
                {"OneBot 3001", portOpen(3001, 400), "协议端登录后自动开；没开就看 docs/onebot-port.md"},
                {"控制台 8080", portOpen(RuntimeManager.port > 0 ? RuntimeManager.port : 8080, 400),
                        "点第 4 步「启动机器人」"},
        };
        for (Object[] it : items) {
            boolean ok = Boolean.TRUE.equals(it[1]);
            if (!first) {
                sb.append(',');
            }
            first = false;
            sb.append("{\"name\":\"").append(it[0]).append("\",\"ok\":").append(ok)
              .append(",\"hint\":\"").append(ok ? "" : it[2]).append("\"}");
        }
        sb.append("]");
        return sb.toString();
    }

    static boolean portOpen(int port, int timeoutMs) {
        java.net.Socket sk = null;
        try {
            sk = new java.net.Socket();
            sk.connect(new java.net.InetSocketAddress("127.0.0.1", port), timeoutMs);
            return true;
        } catch (Exception e) {
            return false;
        } finally {
            try {
                if (sk != null) {
                    sk.close();
                }
            } catch (Exception ignored) {
            }
        }
    }

    void showNav(final boolean on) {
        runOnUiThread(new NavToggle(this, on));
    }

    void openConsole() {
        // 第一次引导成功时落一个标记：容器就绪 + QQ 安装包已放 + 协议端在跑
        if (!isSetupDone() && setupPrerequisitesOk()) {
            markSetupDone();
        }
        onConsole = true;
        showNav(false);
        // 用自己的控制台界面（不再把 webui 的网页塞进 WebView）
        web.loadUrl(pageUrl("console.html"));
    }

    void backToSetup() {
        // 引导已经完成就不允许再回去
        if (isSetupDone()) {
            openConsole();
            return;
        }
        onConsole = false;
        showNav(true);
        web.loadUrl(pageUrl("setup.html"));
    }

    // ---------- 引导完成标记 ----------
    java.io.File setupDoneFile() {
        return new java.io.File(getFilesDir(), "setup_done");
    }

    boolean isSetupDone() {
        try {
            java.io.File f = setupDoneFile();
            return f.isFile() && f.length() > 0;
        } catch (Throwable t) {
            return false;
        }
    }

    void markSetupDone() {
        try {
            java.io.File f = setupDoneFile();
            java.io.FileWriter w = new java.io.FileWriter(f);
            w.write("done " + System.currentTimeMillis() + "\n");
            w.close();
        } catch (Throwable ignored) {
        }
    }

    /** 引导是否真的装好了。

        注意：QQ 安装包（payload）在安装完成后会被消费掉，所以不能只看它。
        判定规则（任一成立即算装好）：
          a) 协议端在跑：6099 / 3001 / 控制台端口能连上
          b) 容器就绪，且（QQ 已安装 或 安装包还在）
    */
    boolean setupPrerequisitesOk() {
        // a) 协议端已经在跑 —— 最直接的"装好了"证据
        if (portAlive(6099) || portAlive(3001) || portAlive(RuntimeManager.port)) {
            return true;
        }
        // b) 容器 OK + QQ 已就位
        boolean ctn = false;
        try {
            ctn = container().ready();
        } catch (Throwable t) {
            ctn = false;
        }
        if (!ctn) {
            return false;
        }
        if (qqInstalled()) {
            return true;
        }
        try {
            Extension e = qqExt();
            return e.payload() != null;
        } catch (Throwable t) {
            return false;
        }
    }

    /** 目标机是否已安装手机 QQ。 */
    boolean qqInstalled() {
        try {
            getPackageManager().getPackageInfo("com.tencent.mobileqq", 0);
            return true;
        } catch (Throwable t) {
            return false;
        }
    }

    /** NapCat 是否真的装进容器（有目录 + 加载器）。 */
    boolean napcatInstalled() {
        try {
            java.io.File app = new java.io.File(container().dir(), "opt/QQ/resources/app");
            java.io.File nap = new java.io.File(app, "napcat");
            java.io.File loader = new java.io.File(app, "loadNapCat.cjs");
            return nap.isDirectory() && loader.exists();
        } catch (Throwable t) {
            return false;
        }
    }

    static boolean portAlive(int p) {
        java.net.Socket s = null;
        try {
            s = new java.net.Socket();
            s.connect(new java.net.InetSocketAddress("127.0.0.1", p), 300);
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

    /** 缺 loader/proot 时直接从 assets 补到 files/rt（幂等）。 */
    void healProot() {
        java.io.File rt = new java.io.File(getFilesDir(), "rt");
        String[][] map = {
            {"proot_bin", "usr/bin/proot"},
            {"proot_loader", "usr/libexec/proot/loader"},
            {"proot_loader32", "usr/libexec/proot/loader32"}
        };
        for (String[] m : map) {
            try {
                java.io.File dst = new java.io.File(rt, m[1]);
                java.io.File parent = dst.getParentFile();
                if (parent != null) {
                    parent.mkdirs();
                }
                if (!dst.exists() || dst.length() == 0) {
                    java.io.InputStream in = getAssets().open(m[0]);
                    java.io.FileOutputStream out = new java.io.FileOutputStream(dst);
                    byte[] b = new byte[1 << 16];
                    int n;
                    while ((n = in.read(b)) > 0) {
                        out.write(b, 0, n);
                    }
                    out.close();
                    in.close();
                    android.util.Log.i("botagent", "HEAL 补回 " + m[1] + " " + dst.length() + " 字节");
                }
                if (!dst.canExecute()) {
                    dst.setExecutable(true, false);
                }
            } catch (Throwable t) {
                android.util.Log.i("botagent", "HEAL 补 " + m[1] + " 失败 " + t);
            }
        }
    }

    void reloadPage() {
        // 页面已经加载过就只做软刷新：不重载整页，用户的滚动位置/输入都保留
        try {
            if (web != null) {
                String u = web.getUrl();
                if (u != null && u.contains(".html")) {
                    web.evaluateJavascript(
                            "try{window.softReload&&window.softReload();}catch(e){}", null);
                    return;
                }
            }
        } catch (Throwable ignored) {
        }
        if (onConsole) {
            web.loadUrl(pageUrl("console.html"));
        } else {
            web.loadUrl(pageUrl("setup.html"));
        }
    }

    void startServices() {
        // 直接用 App 自己的前台服务（内置运行时），不再依赖 /data/local/tmp 的老脚本
        try {
            android.content.Intent i = new android.content.Intent(this, BotService.class);
            if (android.os.Build.VERSION.SDK_INT >= 26) {
                startForegroundService(i);
            } else {
                startService(i);
            }
            android.util.Log.i("botagent", "startServices -> BotService");
        } catch (Throwable t) {
            uiLog("启动服务失败：" + t);
        }
        new Handler(Looper.getMainLooper()).postDelayed(new DelayReload(this), 6000);
    }

    // ---------- 配置读写 ----------
    File configFile() {
        return new File(new File(getFilesDir(), "aibot"), "config.json");
    }

    String readConfig() {
        try {
            File f = configFile();
            if (!f.exists()) {
                return "{}";
            }
            InputStream in = new java.io.FileInputStream(f);
            BufferedReader r = new BufferedReader(new InputStreamReader(in, "UTF-8"));
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = r.readLine()) != null) {
                sb.append(line);
            }
            r.close();
            return sb.toString();
        } catch (Exception e) {
            return "{}";
        }
    }

    /** 保存协议端地址（ws://...）和 access_token。 */
    String saveProto(String ws, String token) {
        try {
            File dir = new File(getFilesDir(), "aibot");
            dir.mkdirs();
            org.json.JSONObject o = new org.json.JSONObject();
            File f = configFile();
            if (f.exists()) {
                String raw = new String(java.nio.file.Files.readAllBytes(f.toPath()), "UTF-8");
                try {
                    o = new org.json.JSONObject(raw);
                } catch (Exception ignored) {
                }
            }
            ws = ws == null ? "" : ws.trim();
            token = token == null ? "" : token.trim();
            if (ws.length() > 0) {
                if (!ws.startsWith("ws://") && !ws.startsWith("wss://")) {
                    ws = "ws://" + ws;
                }
                o.put("proto_ws", ws);
            } else {
                o.remove("proto_ws");
            }
            if (token.length() > 0) {
                o.put("proto_token", token);
            } else {
                o.remove("proto_token");
            }
            java.io.FileWriter w = new java.io.FileWriter(f);
            w.write(o.toString(2));
            w.close();
            return "协议端已保存";
        } catch (Exception e) {
            return "保存失败：" + e.getMessage();
        }
    }

    String saveConfig(String qq, String apiKey) {
        try {
            File dir = new File(getFilesDir(), "aibot");
            dir.mkdirs();
            String owner = qq == null ? "" : qq.trim();
            if (owner.length() == 0) {
                return "QQ 号为空";
            }
            String cur = readConfig();
            org.json.JSONObject o;
            try {
                o = new org.json.JSONObject(cur.length() > 2 ? cur : "{}");
            } catch (Exception e) {
                o = new org.json.JSONObject();
            }
            // QQ 号是 10 位，超过 int 范围，必须用 long
            long uid = Long.parseLong(owner);
            o.put("owner_uid", uid);
            org.json.JSONArray arr = new org.json.JSONArray();
            arr.put(uid);
            o.put("adult_uids", arr);
            o.put("allowed_private_uids", arr);
            if (apiKey != null && apiKey.trim().length() > 0) {
                o.put("api_key", apiKey.trim());
            }
            if (!o.has("base_url")) {
                o.put("base_url", "https://api.deepseek.com/chat/completions");
            }
            if (!o.has("model")) {
                o.put("model", "deepseek-chat");
            }
            if (!o.has("napcat_ws")) {
                o.put("napcat_ws", "ws://127.0.0.1:3001");
            }
            FileOutputStream out = new FileOutputStream(configFile());
            OutputStreamWriter w = new OutputStreamWriter(out, "UTF-8");
            w.write(o.toString(2));
            w.close();
            return "ok";
        } catch (Exception e) {
            return String.valueOf(e.getMessage());
        }
    }

    // ---------- 运行时的 UI 反馈 ----------
    void uiLog(final String msg) {
        android.util.Log.i("botagent", msg);
        // 同时写一份日志文件，方便 adb 侧排查
        try {
            java.io.File f = new java.io.File(getFilesDir(), "rt.log");
            java.io.FileWriter w = new java.io.FileWriter(f, true);
            w.write(new java.text.SimpleDateFormat("HH:mm:ss")
                    .format(new java.util.Date()) + "  " + msg + "\n");
            w.close();
        } catch (Exception ignored) {
        }
        runOnUiThread(new UiEval(this, "rtlog", msg));
    }

    void uiDone(final String msg) {
        runOnUiThread(new UiEval(this, "rtdone", msg));
    }

    void uiRefresh() {
        runOnUiThread(new UiEval(this, "refresh", ""));
    }

    void startRuntime(boolean force) {
        android.content.Intent i = new android.content.Intent(this, BotService.class);
        i.putExtra("force", force);
        if (android.os.Build.VERSION.SDK_INT >= 26) {
            startForegroundService(i);
        } else {
            startService(i);
        }
    }

    boolean astrbotInstalled() {
        try {
            getPackageManager().getPackageInfo("com.astrbot.astrbot_android", 0);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    boolean termuxInstalled() {
        try {
            getPackageManager().getPackageInfo("com.termux", 0);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    void openTermux() {
        try {
            android.content.Intent i = getPackageManager()
                    .getLaunchIntentForPackage("com.termux");
            if (i != null) {
                i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(i);
            }
        } catch (Exception ignored) {
        }
    }

    boolean batteryOk() {
        try {
            android.os.PowerManager pm =
                    (android.os.PowerManager) getSystemService(POWER_SERVICE);
            return pm.isIgnoringBatteryOptimizations(getPackageName());
        } catch (Exception e) {
            return false;
        }
    }

    void requestBattery() {
        try {
            android.content.Intent i = new android.content.Intent(
                    android.provider.Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    android.net.Uri.parse("package:" + getPackageName()));
            startActivity(i);
        } catch (Exception e) {
            openAppSettings();
        }
    }

    void openAppSettings() {
        try {
            android.content.Intent i = new android.content.Intent(
                    android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    android.net.Uri.parse("package:" + getPackageName()));
            startActivity(i);
        } catch (Exception ignored) {
        }
    }

    void openAutoStart() {
        // 各家 ROM 的「自启动管理」入口，找不到就退回应用详情页
        String[] acts = {
                "com.miui.securitycenter/com.miui.permcenter.autostart.AutoStartManagementActivity",
                "com.miui.powerkeeper/com.miui.powerkeeper.ui.HiddenAppsConfigActivity",
                "com.huawei.systemmanager/.startupmgr.ui.StartupNormalAppListActivity",
                "com.coloros.safecenter/.startupapp.StartupAppListActivity",
                "com.oppo.safe/.permission.startup.StartupAppListActivity",
                "com.vivo.permissionmanager/.activity.BgStartUpManagerActivity",
        };
        for (String a : acts) {
            try {
                android.content.Intent i = new android.content.Intent();
                i.setComponent(android.content.ComponentName.unflattenFromString(a));
                i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(i);
                return;
            } catch (Exception ignored) {
            }
        }
        openAppSettings();
    }

    Container container() {
        return new Container(this);
    }

    static final int REQ_EXT = 4352;

    Extension qqExt() {
        return new Extension(this, Extension.QQ_ID, "QQ 协议端", "用户自备安装包");
    }

    /** 取用户选中文件的真实文件名（MIUI 的 lastPathSegment 常给文档 id）。 */
    String displayNameOf(android.net.Uri uri) {
        try {
            android.database.Cursor c = getContentResolver().query(uri, null, null, null, null);
            if (c != null) {
                try {
                    if (c.moveToFirst()) {
                        int i = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME);
                        if (i >= 0) {
                            String v = c.getString(i);
                            if (v != null && v.length() > 0) {
                                return v;
                            }
                        }
                    }
                } finally {
                    c.close();
                }
            }
        } catch (Exception ignored) {
        }
        try {
            String seg = uri.getLastPathSegment();
            if (seg != null) {
                String tail = seg.substring(seg.lastIndexOf('/') + 1);
                int colon = tail.lastIndexOf(':');
                if (colon >= 0) {
                    tail = tail.substring(colon + 1);
                }
                if (tail.length() > 0) {
                    return tail;
                }
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    void extImport() {
        try {
            android.content.Intent i = new android.content.Intent(
                    android.content.Intent.ACTION_OPEN_DOCUMENT);
            i.addCategory(android.content.Intent.CATEGORY_OPENABLE);
            i.setType("*/*");
            startActivityForResult(i, REQ_EXT);
        } catch (Exception e) {
            uiLog("打不开文件选择器：" + e);
        }
    }

    static final int REQ_DEB = 4351;

    void pickDeb() {
        try {
            android.content.Intent i = new android.content.Intent(
                    android.content.Intent.ACTION_OPEN_DOCUMENT);
            i.addCategory(android.content.Intent.CATEGORY_OPENABLE);
            i.setType("*/*");
            startActivityForResult(i, REQ_DEB);
        } catch (Exception e) {
            uiLog("打不开文件选择器：" + e);
        }
    }

    /** SAF 选择 .fwpkg；Android 11+ 不依赖存储权限。 */
    static final int REQ_FWPKG = 4353;

    void pickFrameworkFile() {
        try {
            android.content.Intent i = new android.content.Intent(
                    android.content.Intent.ACTION_OPEN_DOCUMENT);
            i.addCategory(android.content.Intent.CATEGORY_OPENABLE);
            i.setType("*/*");
            i.putExtra(android.content.Intent.EXTRA_MIME_TYPES, new String[]{
                    "application/gzip", "application/x-gzip", "application/octet-stream",
                    "application/zip", "*/*"});
            startActivityForResult(i, REQ_FWPKG);
        } catch (Exception e) {
            uiLog("打不开文件选择器：" + e);
        }
    }

    @Override
    protected void onActivityResult(int req, int res, android.content.Intent data) {
        super.onActivityResult(req, res, data);
        if (res != RESULT_OK || data == null || data.getData() == null) {
            return;
        }
        if (req == REQ_FWPKG) {
            final android.net.Uri u = data.getData();
            new Thread(new FrameworkImportJob(this, u)).start();
            return;
        }
        if (req == REQ_EXT) {
            final android.net.Uri u2 = data.getData();
            new Thread(new ExtImporter(this, u2)).start();
            return;
        }
        if (req != REQ_DEB) {
            return;
        }
        final android.net.Uri uri = data.getData();
        new Thread(new DebImporter(this, uri)).start();
    }

    void createContainer() {
        new Thread(new ContainerMaker(this)).start();
    }

    /** 容器里跑一条命令（调试/装包用）。 */
    void containerRun(String cmdline) {
        new Thread(new ContainerRunner(this, cmdline)).start();
    }

    boolean runtimeReady() {
        // 有 assets/runtime.zip 就算带运行时（不再依赖 lib/ 里的二进制）
        try {
            getAssets().open("runtime.zip").close();
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK) {
            if (onConsole) {
                backToSetup();
                return true;
            }
            if (web != null && web.canGoBack()) {
                web.goBack();
                return true;
            }
        }
        return super.onKeyDown(keyCode, event);
    }
}

/** 打开原生界面（v1.2 测试入口）。 */
class NativeUiOpener implements Runnable {

    private final MainActivity act;

    NativeUiOpener(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            act.startActivity(new android.content.Intent(act, NativeMainActivity.class));
        } catch (Throwable t) {
            android.util.Log.i("botagent", "打开原生界面失败 " + t);
        }
    }
}

/** UI 帧率采样：主线程 Choreographer 2 秒。 */
class FpsSampler implements android.view.Choreographer.FrameCallback {

    final java.util.concurrent.CountDownLatch latch =
            new java.util.concurrent.CountDownLatch(1);
    volatile int frames = 0;
    volatile long startNs = 0L;
    volatile long endNs = 0L;

    void start() {
        startNs = System.nanoTime();
        android.view.Choreographer.getInstance().postFrameCallback(this);
    }

    @Override
    public void doFrame(long frameTimeNanos) {
        frames++;
        if (frameTimeNanos - startNs >= 2000000000L) {
            endNs = frameTimeNanos;
            latch.countDown();
        } else {
            android.view.Choreographer.getInstance().postFrameCallback(this);
        }
    }
}

/** 把 FpsSampler.start 投递到 WebView 主线程。 */
class FpsStart implements Runnable {

    private final FpsSampler sampler;

    FpsStart(FpsSampler s) {
        this.sampler = s;
    }

    @Override
    public void run() {
        sampler.start();
    }
}

/** WebView 客户端：控制台加载失败时退回向导页。 */
class PageClient extends WebViewClient {

    private final MainActivity act;

    PageClient(MainActivity a) {
        this.act = a;
    }

    private boolean handleUrl(String url) {
        if (url == null) {
            return false;
        }
        if (url.startsWith("http://127.0.0.1") || url.startsWith("http://localhost")
                || url.startsWith("file://")) {
            return false;
        }
        try {
            android.content.Intent it = new android.content.Intent(
                    android.content.Intent.ACTION_VIEW, android.net.Uri.parse(url));
            it.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            act.startActivity(it);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    @Override
    public boolean shouldOverrideUrlLoading(WebView view, String url) {
        return handleUrl(url);
    }

    @Override
    public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        try {
            return handleUrl(request.getUrl().toString());
        } catch (Exception e) {
            return false;
        }
    }

    @Override
    public void onPageFinished(WebView view, String url) {
        try {
            String tok = act.pendingAuthToken;
            int pport = act.pendingAuthPort;
            if (tok.length() > 0 && pport > 0 && url != null
                    && (url.contains("127.0.0.1:" + pport)
                        || url.contains("localhost:" + pport))) {
                String user = act.pendingAuthUser.length() > 0
                        ? act.pendingAuthUser : "astrbot";
                // 记录 token 供数据接口使用；先清 pending，reload 后不会再次注入（防死循环）
                act.panelAuthToken = tok;
                act.clearPendingAuth();
                String js = "(function(){try{"
                        + "localStorage.setItem('token',"
                        + org.json.JSONObject.quote(tok) + ");"
                        + "localStorage.setItem('user',"
                        + org.json.JSONObject.quote(user) + ");"
                        + "var b=location.origin+'/';if(location.hash&&location.hash.indexOf('/plugin-page/')>=0)b+=location.hash;"
                        + "location.replace(b);}catch(e){}})();";
                view.evaluateJavascript(js, null);
                android.util.Log.i("botagent", "面板 token 注入 localStorage 并 reload");
                return;
            }
            view.evaluateJavascript(
                    "(function(){window.__perfFps=function(){try{"
                    + "return JSON.parse(Android.perfFps());}catch(e){"
                    + "return {fps:0,frames:0,error:String(e)};}};})();", null);
            // 控制台兜底：已知无 Web 面板的框架，强制把按钮改成「无面板」（防止旧页面/缓存）
            if (!act.frameworkOpen && url != null && url.contains("console.html")) {
                view.evaluateJavascript("console.log('ARKUI='+(window.__ARK_UI||'none'))", null);
                PanelButtonFix fix = new PanelButtonFix(view);
                act.runOnUiThread(fix);
                view.postDelayed(fix, 1800L);
                view.postDelayed(fix, 8000L);
                view.postDelayed(fix, 20000L);
                view.postDelayed(fix, 45000L);
            }
            if (act.frameworkOpen && url != null && !url.contains("/plugin-page/")) {
                // 框架面板页（Dashboard 等）：诊断滚动尺寸 + 尝试修复整页不可滚动
                String js = "(function(){try{"
                        + "console.log('SCROLLDBG inner='+window.innerHeight"
                        + "+' bodyH='+document.body.scrollHeight"
                        + "+' docH='+document.documentElement.scrollHeight);"
                        + "function fix(){try{"
                        + "document.documentElement.style.overflow='auto';"
                        + "document.body.style.overflow='auto';"
                        + "var els=document.querySelectorAll('#app,.v-application,.v-application__wrap,"
                        + ".v-main,.v-main__wrap,main');"
                        + "for(var i=0;i<els.length;i++){var e=els[i];if(!e)continue;"
                        + "e.style.overflow='auto';e.style.height='auto';}"
                        + "}catch(e){}}"
                        + "fix();setTimeout(fix,600);setTimeout(fix,1500);setTimeout(fix,3000);"
                        + "setTimeout(function(){try{console.log('SCROLLAFTER bodyH='+document.body.scrollHeight"
                        + "+' docH='+document.documentElement.scrollHeight);}catch(e){}},3500);"
                        + "}catch(e){}})();";
                view.evaluateJavascript(js, null);
            }
            if (act.frameworkOpen && url != null && url.contains("/plugin-page/")) {
                // 插件页（dashboard 内嵌 iframe）：撑满视口 + 白底
                String js = "(function(){try{"
                        + "document.documentElement.style.background='#fff';"
                        + "document.body.style.background='#fff';"
                        + "function fix(){try{"
                        + "var ih=window.innerHeight||0;var fs=document.querySelectorAll('iframe');"
                        + "var info=[];"
                        + "for(var i=0;i<fs.length;i++){var f=fs[i];var r=f.getBoundingClientRect();"
                        + "var top=Math.max(0,Math.round(r.top));var h=Math.max(320,ih-top);"
                        + "info.push((f.getAttribute('src')||'').slice(0,40)+'|top='+top+'|h='+f.clientHeight);"
                        + "try{f.style.setProperty('height',h+'px','important');"
                        + "f.style.setProperty('min-height','0px','important');}catch(e2){}"
                        + "f.style.display='block';f.style.border='0';"
                        + "var pa=f.parentElement;var k=0;"
                        + "while(pa&&k<6){try{"
                        + "pa.style.setProperty('height',h+'px','important');"
                        + "pa.style.setProperty('min-height',h+'px','important');"
                        + "pa.style.setProperty('overflow','auto','important');"
                        + "}catch(e3){}pa=pa.parentElement;k++;}"
                        + "}console.log('IFRAMEFIX ih='+ih+' n='+fs.length+' '+info.join(' , '));"
                        + "}catch(e){}}"
                        + "fix();setTimeout(fix,800);setTimeout(fix,1800);setTimeout(fix,3200);"
                        + "var n=0;var iv=setInterval(function(){fix();if(++n>6){clearInterval(iv);}},2000);"
                        + "}catch(e){}})();";
                view.evaluateJavascript(js, null);
                android.util.Log.i("botagent", "插件页白底注入");
            }
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
        if (act.onConsole && (request == null || request.isForMainFrame())) {
            if (act.frameworkOpen) {
                // 面板/插件页加载失败：提示并回到「控制 → 扩展」，不要莫名跳回对话页
                act.frameworkOpen = false;
                try {
                    android.widget.Toast.makeText(act,
                            "页面加载失败：端口未监听或页面不可用",
                            android.widget.Toast.LENGTH_SHORT).show();
                } catch (Throwable ignored) {
                }
                act.web.loadUrl(act.pageUrl("console.html") + "#ctrl");
                return;
            }
            act.backToSetup();
        }
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onReceivedError(WebView view, int errorCode, String description, String failingUrl) {
        if (act.onConsole) {
            act.backToSetup();
        }
    }
}

/** 暴露给网页的接口（window.Android.xxx）。 */
class Bridge {

    private final MainActivity act;

    Bridge(MainActivity a) {
        this.act = a;
    }

    @JavascriptInterface
    public String saveConfig(String qq, String apiKey) {
        return act.saveConfig(qq, apiKey);
    }

    @JavascriptInterface
    public String getConfig() {
        return act.readConfig();
    }

    @JavascriptInterface
    public String deviceProfile() {
        try {
            return DeviceProfile.json(act).toString();
        } catch (Throwable t) {
            return "{\"error\":\"" + t + "\"}";
        }
    }

    @JavascriptInterface
    public String marketHostInstall(String marketId, String name,
                                     String downloadUrl, String repo) {
        return HostPluginInstaller.install(act, marketId, name, downloadUrl, repo).toString();
    }

    @JavascriptInterface
    public String marketHostState() {
        return HostPluginInstaller.state().toString();
    }

    @JavascriptInterface
    public String idleSettingsGet() {
        return IdleManager.config(act).toString();
    }

    @JavascriptInterface
    public String idleSettingsSet(boolean enabled) {
        return IdleManager.setEnabled(act, enabled).toString();
    }

    @JavascriptInterface
    public String scanPortsNow() {
        return PortScanner.scanNow(act).toString();
    }

    @JavascriptInterface
    public String astrbotVersion() {
        try {
            org.json.JSONObject mf = Frameworks.readJson(
                    Frameworks.manifestFile(act, "astrbot"));
            String v = mf == null ? "" : mf.optString("version", "").trim();
            return v.length() > 0 ? v : "4.30.3";
        } catch (Throwable t) {
            return "4.30.3";
        }
    }

    @JavascriptInterface
    public String frameworkModeGet() {
        try {
            org.json.JSONObject o = new org.json.JSONObject();
            o.put("modes", Frameworks.frameworkModes(act));
            return o.toString();
        } catch (Throwable t) {
            return "{\"modes\":{},\"error\":\"" + t + "\"}";
        }
    }

    @JavascriptInterface
    public String frameworkModeSet(String id, String mode) {
        try {
            org.json.JSONObject r = Frameworks.frameworkModeSet(act, id, mode);
            if (r.optBoolean("ok", false) && r.optBoolean("changed", false)) {
                String prev = r.optString("previous", "");
                String botMode = RuntimeManager.botMode(act);
                boolean runtimeChanged = !"builtin".equals(botMode)
                        && !prev.equals(mode);
                boolean running = r.optBoolean("running", false);
                if (!runtimeChanged) {
                    r.put("message", "已保存（内置机器人接管时框架按仅能力运行，切到框架接管后生效）");
                } else if (!running) {
                    r.put("message", "已保存，下次启动生效");
                } else if (ModeSwitchManager.requestOne(act, id, prev, mode)) {
                    r.put("restarting", true);
                    r.put("message", "正在重启框架…");
                } else {
                    r.put("message", "已保存，需重启框架生效");
                }
            } else if (r.optBoolean("ok", false)) {
                r.put("message", "模式未变化");
            }
            return r.toString();
        } catch (Throwable t) {
            try {
                org.json.JSONObject e = new org.json.JSONObject();
                e.put("ok", false);
                e.put("error", String.valueOf(t));
                return e.toString();
            } catch (Throwable ignored) {
                return "{\"ok\":false}";
            }
        }
    }

    /** 模式切换后框架重启进度（控制台轮询）：{busy,phase,from,to,frameworks,ready,queued,failed,message,ts}。 */
    @JavascriptInterface
    public String modeSwitchState() {
        try {
            return ModeSwitchManager.stateJson();
        } catch (Throwable t) {
            return "{\"busy\":false,\"phase\":\"error\"}";
        }
    }

    @JavascriptInterface
    public void openNativeUi() {
        act.runOnUiThread(new NativeUiOpener(act));
    }

    @JavascriptInterface
    public boolean a11yEnabled() {
        // 先看无障碍服务端口通不通（最准）；不行再退回读设置
        java.net.Socket sk = null;
        try {
            sk = new java.net.Socket();
            sk.connect(new java.net.InetSocketAddress("127.0.0.1", 8081), 350);
            return true;
        } catch (Exception ignored) {
        } finally {
            try {
                if (sk != null) {
                    sk.close();
                }
            } catch (Exception ignored) {
            }
        }
        try {
            String cur = android.provider.Settings.Secure.getString(
                    act.getContentResolver(),
                    android.provider.Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
            if (cur == null) {
                return false;
            }
            return cur.contains("com.botagent") && cur.contains("A11yService");
        } catch (Exception e) {
            return false;
        }
    }

    @JavascriptInterface
    public void openA11y() {
        act.runOnUiThread(new A11yOpener(act, false));
    }

    @JavascriptInterface
    public boolean astrbotInstalled() {
        return act.astrbotInstalled();
    }

    @JavascriptInterface
    public void openAstrbot() {
        try {
            android.content.Intent i = act.getPackageManager()
                    .getLaunchIntentForPackage("com.astrbot.astrbot_android");
            if (i != null) {
                i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                act.startActivity(i);
            }
        } catch (Exception ignored) {
        }
    }

    @JavascriptInterface
    public boolean termuxInstalled() {
        return act.termuxInstalled();
    }

    @JavascriptInterface
    public void openTermux() {
        act.runOnUiThread(new TermuxOpener(act));
    }

    /** 复制文本到剪贴板，方便用户去 Termux 里粘贴。 */
    @JavascriptInterface
    public void copyText(String text) {
        try {
            android.content.ClipboardManager cm = (android.content.ClipboardManager)
                    act.getSystemService(act.CLIPBOARD_SERVICE);
            cm.setPrimaryClip(android.content.ClipData.newPlainText("botagent", text));
        } catch (Exception ignored) {
        }
    }

    @JavascriptInterface
    public void openSetup() {
        act.runOnUiThread(new SetupOpener(act));
    }

    @JavascriptInterface
    public void offlineDeps() {
        act.offlineDeps();
    }

    @JavascriptInterface
    public String rootStatus() {
        return act.rootStatusJson(false);
    }

    @JavascriptInterface
    public String rootRequest() {
        return act.rootStatusJson(true);
    }

    @JavascriptInterface
    public boolean rootEnabled() {
        return act.rootEnabled();
    }

    @JavascriptInterface
    public void rootSetEnabled(boolean on) {
        act.rootSetEnabled(on);
    }

    @JavascriptInterface
    public void startAll() {
        act.startAll();
    }

    @JavascriptInterface
    public String selfCheck() {
        return act.selfCheckJson();
    }

    @JavascriptInterface
    public void navStep(int step, int total) {
        act.syncNav(step, total);
    }

    @JavascriptInterface
    public void showNav(boolean on) {
        act.showNav(on);
    }

    @JavascriptInterface
    public int runPort() {
        return RuntimeManager.port;
    }

    @JavascriptInterface
    public String prepareAll() {
        new Thread(new PrepareAllRunner(act)).start();
        return "已开始准备";
    }

    @JavascriptInterface
    public String restartProtocol() {
        new Thread(new ProtocolRestarter(act)).start();
        return "正在重启协议端";
    }

    /** 重启协议端进度/结果（页面每 2 秒轮询）。 */
    @JavascriptInterface
    public String restartProtocolState() {
        try {
            return ProtocolRestarter.stateJson();
        } catch (Throwable t) {
            return "{\"busy\":false,\"ok\":false,\"err\":\"状态读取失败\"}";
        }
    }

    @JavascriptInterface
    public void openFramework(final int port) {
        act.runOnUiThread(new FrameworkOpenTask(act, port));
    }

    @JavascriptInterface
    public void openFrameworkPage(int port, String path) {
        act.runOnUiThread(new FrameworkOpenTask(act, port, path));
    }

    @JavascriptInterface
    public String openFrameworkPageAuth(int port, String path,
                                        String cookieName, String token) {
        act.runOnUiThread(new FrameworkAuthOpenTask(act, port, path,
                cookieName, token));
        return "ok";
    }

    @JavascriptInterface
    public void backToConsole() {
        act.runOnUiThread(new ConsoleBackTask(act));
    }

    @JavascriptInterface
    public String webToken() {
        try {
            java.io.File f = new java.io.File(act.getFilesDir(), "aibot/webui_token.txt");
            if (!f.exists()) {
                return "";
            }
            byte[] b = new byte[(int) Math.min(f.length(), 256)];
            java.io.FileInputStream in = new java.io.FileInputStream(f);
            int n = in.read(b);
            in.close();
            return new String(b, 0, Math.max(n, 0), "UTF-8").trim();
        } catch (Throwable t) {
            return "";
        }
    }

    @JavascriptInterface
    public String prepareState() {
        return PrepareAllRunner.state;
    }

    @JavascriptInterface
    public boolean containerReady() {
        try {
            if (!act.container().hasReadyMark()) {
                // 自愈：容器真能跑就补标记（避免历史容器一直显示未创建）
                if (act.container().hasWorkingRootfs()) {
                    act.container().writeReadyMarkPublic();
                } else {
                    return false;
                }
            }
            java.io.File root = act.container().dir();
            return new java.io.File(root, "usr/bin/env").exists()
                    && new java.io.File(root, "usr/bin/xdg-open").exists();
        } catch (Exception e) {
            return false;
        }
    }

    @JavascriptInterface
    public String containerInfo() {
        Container c = act.container();
        long mb = c.totalBytes() / 1048576;
        return c.ready() ? ("已就绪，" + mb + " MB") : "未创建";
    }

    @JavascriptInterface
    public void containerCreate() {
        act.createContainer();
    }

    @JavascriptInterface
    public void extPick() {
        act.runOnUiThread(new ExtPicker(act));
    }

    @JavascriptInterface
    public boolean extHasPayload() {
        Extension e = act.qqExt();
        return e.payload() != null;
    }

    @JavascriptInterface
    public String extInfo() {
        Extension e = act.qqExt();
        java.io.File p = e.payload();
        StringBuilder sb = new StringBuilder();
        if (p == null) {
            sb.append("没放安装包");
        } else {
            sb.append("已放 ").append(p.getName())
              .append("（").append(p.length() / 1048576).append(" MB）");
        }
        if (e.installed()) {
            sb.append(" · 已安装");
        }
        return sb.toString();
    }

    @JavascriptInterface
    public void napcatInstall() {
        new Thread(new NapCatInstaller(act)).start();
    }

    @JavascriptInterface
    public void napcatStart() {
        // 优先外部运行器（root / Shizuku），拿不到再回退 App 内子进程
        android.util.Log.i("botagent", "napcatStart 走外部运行器");
        new Thread(new RunnerStartTask(act)).start();
    }

    @JavascriptInterface
    public boolean containerHasQQ() {
        try {
            java.io.File app = new java.io.File(act.container().dir(), "opt/QQ/resources/app");
            // 只看目录会被"解包到一半"骗过去，必须看 package.json
            return new java.io.File(app, "package.json").exists();
        } catch (Exception e) {
            return false;
        }
    }

    @JavascriptInterface
    public void qqAutoDownload() {
        new Thread(new QQDownloader(act)).start();
    }

    @JavascriptInterface
    public void extInstall() {
        new Thread(new ExtInstaller(act)).start();
    }

    @JavascriptInterface
    public void extStart() {
        new Thread(new ExtRunner(act, "start")).start();
    }

    @JavascriptInterface
    public void extStop() {
        new Thread(new ExtRunner(act, "stop")).start();
    }

    @JavascriptInterface
    public void extStatus() {
        new Thread(new ExtRunner(act, "status")).start();
    }

    @JavascriptInterface
    public void containerPickDeb() {
        act.runOnUiThread(new DebPicker(act));
    }

    @JavascriptInterface
    public void containerExec(String cmd) {
        act.containerRun(cmd);
    }

    @JavascriptInterface
    public boolean batteryOk() {
        return act.batteryOk();
    }

    @JavascriptInterface
    public String requestAllPermissions() {
        // 一次把该问的都问了：root（有就弹 Magisk 授权）→ 电池 → 无障碍
        StringBuilder sb = new StringBuilder("{");

        boolean root = false;
        for (String su : new String[]{"/system_ext/bin/su", "su", "/debug_ramdisk/su"}) {
            if (root) break;
            try {
                Process p = Runtime.getRuntime().exec(new String[]{su, "-c", "id"});
                java.io.BufferedReader br = new java.io.BufferedReader(
                        new java.io.InputStreamReader(p.getInputStream()));
                String line = br.readLine();
                br.close();
                p.waitFor();
                root = line != null && line.contains("uid=0");
            } catch (Exception ignored) {
            }
        }
        sb.append("\"root\":").append(root);

        boolean batt = false;
        try {
            android.os.PowerManager pm = (android.os.PowerManager)
                    act.getSystemService(android.content.Context.POWER_SERVICE);
            batt = pm != null && pm.isIgnoringBatteryOptimizations(act.getPackageName());
        } catch (Exception ignored) {
        }
        sb.append(",\"battery\":").append(batt);

        boolean a11y = false;
        try {
            String cur = android.provider.Settings.Secure.getString(
                    act.getContentResolver(),
                    android.provider.Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
            a11y = cur != null && cur.contains("com.botagent") && cur.contains("A11yService");
        } catch (Exception ignored) {
        }
        sb.append(",\"a11y\":").append(a11y);

        sb.append("}");
        return sb.toString();
    }

    @JavascriptInterface
    public void requestBattery() {
        act.runOnUiThread(new BatteryRequester(act));
    }

    @JavascriptInterface
    public void openAppSettings() {
        act.runOnUiThread(new SettingsOpener(act, false));
    }

    @JavascriptInterface
    public void openAutoStart() {
        act.runOnUiThread(new SettingsOpener(act, true));
    }

    @JavascriptInterface
    public boolean serviceRunning() {
        return BotService.running;
    }

    @JavascriptInterface
    public String serviceState() {
        return BotService.state;
    }

    /**
     * 保活自检：唤醒锁 / 电池优化 / 子进程数 / phantom 上限。
     * 每一项都单独兜底，任何异常都不能冒出去（桥方法一抛，后面所有调用全废）。
     */
    @JavascriptInterface
    public String keepAliveStatus() {
        boolean wakeLock = false;
        boolean batteryOk = false;
        int childCount = 0;
        int phantomLimit = -1;
        try {
            wakeLock = BotService.wakeHeld;
        } catch (Throwable ignored) {
        }
        try {
            android.os.PowerManager pm = (android.os.PowerManager)
                    act.getSystemService(android.content.Context.POWER_SERVICE);
            batteryOk = pm != null && pm.isIgnoringBatteryOptimizations(act.getPackageName());
        } catch (Throwable ignored) {
            batteryOk = false;
        }
        try {
            childCount = KeepAlive.childCount();
        } catch (Throwable ignored) {
            childCount = 0;
        }
        try {
            phantomLimit = KeepAlive.phantomLimit();
        } catch (Throwable ignored) {
            phantomLimit = -1;
        }
        boolean phantomRisk = phantomLimit > 0 && childCount > phantomLimit / 2;
        StringBuilder hint = new StringBuilder();
        if (!batteryOk) {
            hint.append("建议关闭电池优化");
        }
        if (phantomRisk) {
            if (hint.length() > 0) {
                hint.append("；");
            }
            hint.append("后台子进程接近系统上限，可能被清理");
        }
        StringBuilder sb = new StringBuilder(160);
        sb.append("{\"wakeLock\":").append(wakeLock);
        sb.append(",\"batteryOk\":").append(batteryOk);
        sb.append(",\"childCount\":").append(childCount);
        sb.append(",\"phantomLimit\":").append(phantomLimit);
        sb.append(",\"phantomRisk\":").append(phantomRisk);
        sb.append(",\"hint\":\"").append(hint).append("\"}");
        return sb.toString();
    }

    @JavascriptInterface
    public void stopService() {
        act.stopService(new android.content.Intent(act, BotService.class));
    }

    /** proot 是否就位（容器能不能跑全看它）。 */
    @JavascriptInterface
    public String prootStatus() {
        try {
            java.io.File f = new java.io.File(act.getFilesDir(), "rt/usr/bin/proot");
            if (!f.exists()) {
                return "缺失";
            }
            return (f.length() / 1024) + " KB" + (f.canExecute() ? " 可执行" : " 不可执行");
        } catch (Exception e) {
            return "未知";
        }
    }

    /** 立刻从 assets 补 proot（幂等，可反复点）。 */
    @JavascriptInterface
    public String fixProot() {
        try {
            new RuntimeManager(act, false).ensureProotBinPublic();
            java.io.File f = new java.io.File(act.getFilesDir(), "rt/usr/bin/proot");
            return f.exists() ? ("已补好 " + (f.length() / 1024) + " KB") : "仍然缺失";
        } catch (Throwable t) {
            return "补失败：" + t;
        }
    }

    @JavascriptInterface
    public boolean runtimeReady() {
        return act.runtimeReady();
    }

    @JavascriptInterface
    public String startRuntime() {
        act.startRuntime(false);
        return "开始启动…";
    }

    @JavascriptInterface
    public String reinstallRuntime() {
        act.startRuntime(true);
        return "重新解压运行时…";
    }

    @JavascriptInterface
    public void openConsole() {
        act.runOnUiThread(new ConsoleOpener(act));
    }

    @JavascriptInterface
    public void reload() {
        act.runOnUiThread(new DelayReload(act));
    }

    @JavascriptInterface
    public void startServices() {
        act.startServices();
    }

    @JavascriptInterface
    public void toast(String text) {
        act.runOnUiThread(new UiToast(act, text));
    }

    @JavascriptInterface
    public void openUrl(String url) {
        act.runOnUiThread(new AppOpener(act, url, url));
    }

    @JavascriptInterface
    public void openApp(String appUrl, String webUrl) {
        act.runOnUiThread(new AppOpener(act, appUrl, webUrl));
    }

    // ---------- 外部运行器（root / Shizuku / App 内回退） ----------

    /** 状态 JSON：{"mode":"root|shizuku|app","script":true,"running":false,"pid":0,"log":"..."} */
    @JavascriptInterface
    public String runnerStatus() {
        try {
            String s = RunnerKit.statusJson(act);
            android.util.Log.i("botagent", "runnerStatus -> " + s);
            return s;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "runnerStatus 失败 " + t);
            return "{\"mode\":\"app\",\"script\":false,\"running\":false,\"pid\":0,"
                    + "\"log\":\"/sdcard/arkstar/runner.log\"}";
        }
    }

    /** 启动协议端：root / Shizuku 优先，失败回退 App 内子进程。 */
    @JavascriptInterface
    public String runnerStart() {
        try {
            String r = RunnerKit.start(act, act);
            android.util.Log.i("botagent", "runnerStart -> " + r);
            try {
                act.uiLog("外部运行器：" + r);
            } catch (Throwable ignored) {
            }
            return r;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "runnerStart 失败 " + t);
            return "启动失败：" + t;
        }
    }

    /** 停止协议端（外部脚本或 App 内进程）。 */
    @JavascriptInterface
    public String runnerStop() {
        try {
            String r = RunnerKit.stop(act);
            android.util.Log.i("botagent", "runnerStop -> " + r);
            try {
                act.uiLog("外部运行器：" + r);
            } catch (Throwable ignored) {
            }
            return r;
        } catch (Throwable t) {
            android.util.Log.i("botagent", "runnerStop 失败 " + t);
            return "停止失败：" + t;
        }
    }

    // ---------- 框架包（AstrBot 等）：全部 try/catch，绝不把异常抛回页面 ----------

    /** 已安装框架列表：[{"id","name","version","status","port","installed"}]。 */
    @JavascriptInterface
    public String frameworksList() {
        try {
            return Frameworks.list(act).toString();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "frameworksList 失败 " + t);
            return "[]";
        }
    }

    @JavascriptInterface
    public String frameworkInstall(String id) {
        try {
            return Frameworks.install(act, id, act.container());
        } catch (Throwable t) {
            return "安装失败：" + t;
        }
    }

    @JavascriptInterface
    public String frameworkStart(String id) {
        try {
            return Frameworks.start(act, id, act.container(), act);
        } catch (Throwable t) {
            return "启动失败：" + t;
        }
    }

    /** 一键修复 AstrBot 反向 ws 桥接（写 NapCat 配置 + 重启协议端）。 */
    @JavascriptInterface
    public String frameworkAstrBotBridge() {
        try {
            return Frameworks.ensureAstrBotBridge(act, act).toString();
        } catch (Throwable t) {
            return "{\"ok\":false,\"changed\":false,\"file\":\"\",\"error\":\""
                    + t + "\"}";
        }
    }

    @JavascriptInterface
    public String frameworkStop(String id) {
        try {
            return Frameworks.stop(act, id, act.container());
        } catch (Throwable t) {
            return "停止失败：" + t;
        }
    }

    @JavascriptInterface
    public String frameworkStatus(String id) {
        try {
            return Frameworks.status(act, id).toString();
        } catch (Throwable t) {
            return "{\"id\":\"" + (id == null ? "" : id)
                    + "\",\"status\":\"error\",\"port\":0,\"uptime\":0,"
                    + "\"healthy\":false,\"lastError\":\"" + t + "\"}";
        }
    }

    /** 用系统浏览器打开外部链接；只放行 http/https，其它协议忽略。 */
    @JavascriptInterface
    public void openExternal(String url) {
        try {
            if (url == null) {
                return;
            }
            String u = url.trim();
            String low = u.toLowerCase(java.util.Locale.US);
            if (!low.startsWith("http://") && !low.startsWith("https://")) {
                return;
            }
            act.runOnUiThread(new ExternalLinkOpener(act, u));
        } catch (Throwable ignored) {
        }
    }

    /**
     * 框架 WebUI 地址：只在该框架 running 时返回。
     * 端口优先取 state.ports 里 manifest.ports[0] 对应的值，再取 manifest default，
     * 最后才回退到内置默认（astrbot 6185 / koishi 6186 / nonebot2 6187 / yunzai 6230）。
     */
    @JavascriptInterface
    public String frameworkWebuiUrl(String id) {
        try {
            if (!Frameworks.safeId(id)) {
                return "";
            }
            org.json.JSONObject mf = Frameworks.readJson(Frameworks.manifestFile(act, id));
            if (mf == null) {
                return "";
            }
            org.json.JSONObject st = Frameworks.readState(act, id);
            if (!"running".equals(st.optString("status", ""))) {
                return "";
            }
            long pid = st.optLong("pid", 0);
            if (Frameworks.livePid(act, id, st) <= 0
                    && (pid > 0 || !Frameworks.startingGrace(st))) {
                return "";
            }
            int port = 0;
            int manifestPort = 0;
            org.json.JSONObject statePorts = st.optJSONObject("ports");
            org.json.JSONArray ports = mf.optJSONArray("ports");
            if (ports != null && ports.length() > 0) {
                org.json.JSONObject first = ports.optJSONObject(0);
                if (first != null) {
                    String name = first.optString("name", "");
                    if (statePorts != null) {
                        port = statePorts.optInt(name, 0);
                    }
                    manifestPort = first.optInt("default", 0);
                }
            }
            if (port <= 0) {
                port = st.optInt("port", 0);
            }
            if (port <= 0) {
                port = manifestPort;
            }
            if (port <= 0) {
                port = defaultWebuiPort(id);
            }
            if (port <= 0 || port > 65535) {
                return "";
            }
            return "http://127.0.0.1:" + port + "/";
        } catch (Throwable t) {
            return "";
        }
    }

    /** 仅在 manifest 没有 ports 时兜底；正常情况以 manifest/state 为准。 */
    private int defaultWebuiPort(String id) {
        if ("astrbot".equals(id)) {
            return 6185;
        }
        if ("koishi".equals(id)) {
            return 6186;
        }
        if ("nonebot2".equals(id)) {
            return 6187;
        }
        if ("yunzai".equals(id)) {
            return 6230;
        }
        return 0;
    }

    /** 框架配置的建议预填值；Key 只回是否已设置，不回明文。 */
    @JavascriptInterface
    public String frameworkPreset(String id) {
        try {
            return Frameworks.preset(act, id).toString();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "frameworkPreset 失败 " + t);
            return "{}";
        }
    }

    /** 配置文件元信息：console.json 的 file、mtime（秒）、是否存在。 */
    @JavascriptInterface
    public String frameworkConfigMeta(String id) {
        try {
            return Frameworks.configMeta(act, id).toString();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "frameworkConfigMeta 失败 " + t);
            return "{\"ok\":false}";
        }
    }

    /** 性能快照：load、CPU busy（200ms 两次 /proc/stat）、内存、运行中框架数、进程 uptime。 */
    @JavascriptInterface
    public String perfSnapshot() {
        try {
            return PerfKit.snapshot(act);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "perfSnapshot 失败 " + t);
            return PerfKit.fallback();
        }
    }

    @JavascriptInterface
    public String perfFps() {
        try {
            FpsSampler fs = new FpsSampler();
            act.web.post(new FpsStart(fs));
            if (!fs.latch.await(3, java.util.concurrent.TimeUnit.SECONDS)) {
                return "{\"fps\":0,\"frames\":" + fs.frames + ",\"timeout\":true}";
            }
            long elapsedNs = fs.endNs > fs.startNs ? fs.endNs - fs.startNs : 2000000000L;
            double fps = elapsedNs <= 0 ? 0d : (fs.frames * 1000000000d / elapsedNs);
            org.json.JSONObject o = new org.json.JSONObject();
            o.put("fps", Math.round(fps * 10d) / 10d);
            o.put("frames", fs.frames);
            o.put("elapsedMs", elapsedNs / 1000000L);
            android.util.Log.i("botagent", "FW[perf] fps=" + o);
            return o.toString();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "perfFps 失败 " + t);
            return "{\"fps\":0,\"frames\":0,\"error\":\"" + t + "\"}";
        }
    }

    /** 调试：dumpsys gfxinfo 摘要，失败时返回可读 error。 */
    public static String perfGfxSummary(String pkg) {
        org.json.JSONObject o = new org.json.JSONObject();
        Process p = null;
        java.io.BufferedReader br = null;
        try {
            p = Runtime.getRuntime().exec(new String[]{"dumpsys", "gfxinfo", pkg});
            boolean done = p.waitFor(8, java.util.concurrent.TimeUnit.SECONDS);
            if (!done) {
                p.destroy();
            }
            br = new java.io.BufferedReader(new java.io.InputStreamReader(p.getInputStream()));
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = br.readLine()) != null) {
                sb.append(line).append('\n');
            }
            String raw = sb.toString();
            o.put("frames", numberAfter(raw, "Total frames rendered:"));
            o.put("janky", textAfter(raw, "Janky frames:"));
            o.put("p50", textAfter(raw, "50th percentile:"));
            o.put("p90", textAfter(raw, "90th percentile:"));
            o.put("p95", textAfter(raw, "95th percentile:"));
            o.put("p99", textAfter(raw, "99th percentile:"));
            if (raw.contains("Permission Denial") || raw.contains("permission")) {
                o.put("error", "dumpsys 无权限（普通应用通常无法读取 gfxinfo）");
            }
            o.put("ok", o.optInt("frames", 0) > 0 || !o.has("error"));
        } catch (Throwable t) {
            try {
                o.put("ok", false);
                o.put("error", "dumpsys 失败：" + t);
            } catch (Throwable ignored) {
            }
        } finally {
            try {
                if (br != null) {
                    br.close();
                }
            } catch (Throwable ignored) {
            }
            try {
                if (p != null) {
                    p.destroy();
                }
            } catch (Throwable ignored) {
            }
        }
        String s = o.toString();
        android.util.Log.i("botagent", "FW[perf] " + s);
        return s;
    }

    private static int numberAfter(String raw, String key) {
        try {
            int i = raw.indexOf(key);
            if (i < 0) {
                return 0;
            }
            String s = raw.substring(i + key.length()).trim();
            StringBuilder n = new StringBuilder();
            for (int k = 0; k < s.length(); k++) {
                char c = s.charAt(k);
                if (c >= '0' && c <= '9') {
                    n.append(c);
                } else if (n.length() > 0) {
                    break;
                }
            }
            return n.length() == 0 ? 0 : Integer.parseInt(n.toString());
        } catch (Throwable t) {
            return 0;
        }
    }

    private static String textAfter(String raw, String key) {
        try {
            int i = raw.indexOf(key);
            if (i < 0) {
                return "";
            }
            int nl = raw.indexOf('\n', i);
            String s = nl > 0 ? raw.substring(i + key.length(), nl) : raw.substring(i + key.length());
            return s.trim();
        } catch (Throwable t) {
            return "";
        }
    }

    /** 扫描 Download/Arkstar（或 config.json 的 import.dir）下的 .fwpkg。 */
    @JavascriptInterface
    public String frameworkScanImport() {
        try {
            return Frameworks.scanImportDir(act).toString();
        } catch (Throwable t) {
            return "{\"ok\":false,\"items\":[],\"error\":\"" + t + "\"}";
        }
    }

    /** 异步导入本地 .fwpkg；path 为扫描返回的绝对路径（也兼容 content://、builtin:）。 */
    @JavascriptInterface
    public String frameworkImport(String path) {
        try {
            new Thread(new FrameworkImportJob(act, path)).start();
            return "开始导入…";
        } catch (Throwable t) {
            return "导入失败：" + t;
        }
    }

    /** 当前安装进度：{busy,id,phase,elapsedMs,log}。 */
    @JavascriptInterface
    public String frameworkImportState() {
        try {
            return Frameworks.importState().toString();
        } catch (Throwable t) {
            return "{\"busy\":false,\"id\":\"\",\"phase\":\"idle\",\"elapsedMs\":0,"
                    + "\"log\":\"" + t + "\"}";
        }
    }

    /** 全内置版预装/依赖准备进度：{busy,current,phase,elapsedMs,done,depsReady,error}。 */
    @JavascriptInterface
    public String frameworkProvisionState() {
        try {
            return PrebuiltProvision.state().toString();
        } catch (Throwable t) {
            return "{\"busy\":false,\"current\":\"\",\"phase\":\"idle\","
                    + "\"elapsedMs\":0,\"done\":[],\"depsReady\":[],\"error\":\""
                    + t + "\"}";
        }
    }

    /** 打开系统文件选择器（SAF），选中 .fwpkg 后复制到 cache 再导入。 */
    @JavascriptInterface
    public void frameworkPickFile() {
        try {
            act.runOnUiThread(new FrameworkPicker(act));
        } catch (Throwable ignored) {
        }
    }

    /** 框架配置表单结构：{"ok":true,"file":"data/demo.json","fields":[...]}。 */
    @JavascriptInterface
    public String frameworkConfigSchema(String id) {
        try {
            return Frameworks.configSchema(act, id).toString();
        } catch (Throwable t) {
            return Frameworks.errJson("读取配置结构失败：" + t);
        }
    }

    /** 框架配置当前值（password 只回 {"__set__":true/false}）。 */
    @JavascriptInterface
    public String frameworkConfigGet(String id) {
        try {
            return Frameworks.configGet(act, id).toString();
        } catch (Throwable t) {
            return Frameworks.errJson("读取配置失败：" + t);
        }
    }

    /** 保存框架配置；只写 manifest config.fields 里声明过的 key。 */
    @JavascriptInterface
    public String frameworkConfigSet(String id, String json) {
        try {
            return Frameworks.configSet(act, id, json).toString();
        } catch (Throwable t) {
            return Frameworks.errJson("保存配置失败：" + t);
        }
    }

    // ---------- Koishi 插件市场：npm 在容器内执行（FrameworkMarket） ----------
    // 页面流程：frameworkMarketInstall(Sized) 开始（立即返回）→ 轮询
    // frameworkMarketState() 拿最终 {"ok","log","needRestart","restarted"}；
    // 成功后可选调 Python POST /api/market/koishi/record（幂等，写同一份记录）。

    /** 已装插件记录（只读 data/market_&lt;id&gt;.json，由市场/Java 安装记录维护）。 */
    @JavascriptInterface
    public String frameworkMarketInstalled(String id) {
        try {
            return FrameworkMarket.installedJson(act, id).toString();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "frameworkMarketInstalled 失败 " + t);
            return Frameworks.errJson("读取插件市场记录失败：" + t);
        }
    }

    /**
     * 异步安装：立即返回 {"ok","busy","started","log","needRestart"}，
     * 最终结果轮询 frameworkMarketState()。version 传空 = 最新版本。
     */
    @JavascriptInterface
    public String frameworkMarketInstall(String id, String pkg, String version) {
        try {
            return FrameworkMarket.startInstall(act, id, pkg, version, 0,
                    act.container(), act).toString();
        } catch (Throwable t) {
            return Frameworks.errJson("启动安装失败：" + t);
        }
    }

    /**
     * 同 frameworkMarketInstall，带体积上限（MB，Python 市场条目的
     * install_size_mb 透传）：&gt;200 直接拒绝（4GB 设备内存约束）。
     */
    @JavascriptInterface
    public String frameworkMarketInstallSized(String id, String pkg, String version, int maxSizeMb) {
        try {
            return FrameworkMarket.startInstall(act, id, pkg, version, maxSizeMb,
                    act.container(), act).toString();
        } catch (Throwable t) {
            return Frameworks.errJson("启动安装失败：" + t);
        }
    }

    /** 同步安装（阻塞调用线程，最多几分钟）：直接返回最终 {"ok","log","needRestart"}。 */
    @JavascriptInterface
    public String frameworkMarketInstallWait(String id, String pkg, String version, int maxSizeMb) {
        try {
            return FrameworkMarket.installBlocking(act, id, pkg, version, maxSizeMb,
                    act.container(), act).toString();
        } catch (Throwable t) {
            return Frameworks.errJson("安装失败：" + t);
        }
    }

    /** 异步卸载：立即返回 started，最终结果轮询 frameworkMarketState()。 */
    @JavascriptInterface
    public String frameworkMarketUninstall(String id, String pkg) {
        try {
            return FrameworkMarket.startUninstall(act, id, pkg, act.container(), act).toString();
        } catch (Throwable t) {
            return Frameworks.errJson("启动卸载失败：" + t);
        }
    }

    /** 市场任务状态（页面每 1~2 秒轮询）：busy/done/phase/ok/log/needRestart/restarted/err。 */
    @JavascriptInterface
    public String frameworkMarketState() {
        try {
            return FrameworkMarket.stateJson().toString();
        } catch (Throwable t) {
            return "{\"busy\":false,\"done\":true,\"ok\":false,\"err\":\"状态读取失败\"}";
        }
    }
}

/**
 * 性能快照：只读 /proc，失败给 -1，不抛异常。
 * cpu_busy 用间隔 200ms 的两次 /proc/stat 计算（0~100）。
 */
class PerfKit {

    private PerfKit() {
    }

    static String snapshot(MainActivity act) {
        double load1 = -1;
        double load5 = -1;
        int appCpu = -1;
        int threads = -1;
        long memAvail = -1;
        long memTotal = -1;
        int fw = 0;

        // MIUI 可能禁止读 /proc/loadavg；读不到就是 -1，前端用 app_cpu 替代
        try {
            String la = read("/proc/loadavg");
            if (la != null) {
                String[] p = la.trim().split("\\s+");
                if (p.length >= 2) {
                    load1 = Double.parseDouble(p[0]);
                    load5 = Double.parseDouble(p[1]);
                }
            }
        } catch (Throwable ignored) {
        }

        // 自身 + webui/bot 子进程的 CPU 时间占比（整机百分比）
        try {
            long a = cpuTicks();
            long t0 = System.nanoTime();
            if (a >= 0) {
                Thread.sleep(200);
                long b = cpuTicks();
                long t1 = System.nanoTime();
                double sec = (t1 - t0) / 1e9;
                if (b >= a && sec > 0) {
                    int cores = Runtime.getRuntime().availableProcessors();
                    if (cores < 1) {
                        cores = 1;
                    }
                    double pct = 100.0 * ((b - a) / 100.0) / (sec * cores);
                    appCpu = (int) Math.round(pct);
                    if (appCpu < 0) {
                        appCpu = 0;
                    }
                    if (appCpu > 100) {
                        appCpu = 100;
                    }
                }
            }
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
        } catch (Throwable ignored) {
        }

        threads = readThreads();

        try {
            long[] m = memInfo();
            if (m != null) {
                memTotal = m[0];
                memAvail = m[1];
            }
        } catch (Throwable ignored) {
        }

        try {
            org.json.JSONArray arr = Frameworks.list(act);
            for (int i = 0; i < arr.length(); i++) {
                org.json.JSONObject o = arr.optJSONObject(i);
                if (o != null && "running".equals(o.optString("status", ""))) {
                    fw++;
                }
            }
        } catch (Throwable ignored) {
        }

        long up = (System.currentTimeMillis() - MainActivity.PROCESS_START_MS) / 1000L;
        if (up < 0) {
            up = 0;
        }
        return String.format(java.util.Locale.US,
                "{\"load1\":%.2f,\"load5\":%.2f,\"cpu_busy\":%d,\"app_cpu\":%d,"
                        + "\"threads\":%d,\"mem_avail_mb\":%d,\"mem_total_mb\":%d,"
                        + "\"framework_running\":%d,\"uptime_s\":%d}",
                load1, load5, appCpu, appCpu, threads, memAvail, memTotal, fw, up);
    }

    static String fallback() {
        long up = (System.currentTimeMillis() - MainActivity.PROCESS_START_MS) / 1000L;
        if (up < 0) {
            up = 0;
        }
        return "{\"load1\":-1,\"load5\":-1,\"cpu_busy\":-1,\"app_cpu\":-1,\"threads\":-1,"
                + "\"mem_avail_mb\":-1,\"mem_total_mb\":-1,"
                + "\"framework_running\":0,\"uptime_s\":" + up + "}";
    }

    /**
     * 自身 + RuntimeManager.webuiProc/botProc 的 utime+stime（clock ticks）。
     * 只读同 uid 的 /proc/<pid>/stat；任何一个读不到就跳过，全读不到返回 -1。
     */
    private static long cpuTicks() {
        java.util.HashSet<Integer> pids = new java.util.HashSet<Integer>();
        pids.add(android.os.Process.myPid());
        addPid(pids, RuntimeManager.webuiProc);
        addPid(pids, RuntimeManager.botProc);
        long sum = 0;
        int ok = 0;
        for (Integer pid : pids) {
            long t = statTicks(pid);
            if (t >= 0) {
                sum += t;
                ok++;
            }
        }
        return ok > 0 ? sum : -1;
    }

    private static void addPid(java.util.HashSet<Integer> set, Process p) {
        try {
            if (p == null) {
                return;
            }
            long pid = pidOf(p);
            if (pid > 0 && pid <= Integer.MAX_VALUE) {
                set.add((int) pid);
            }
        } catch (Throwable ignored) {
        }
    }

    /** Java 8 的 Process 没有 pid()；Android/Java 9+ 用反射拿，失败就跳过该子进程。 */
    private static long pidOf(Process p) {
        try {
            java.lang.reflect.Method m = Process.class.getMethod("pid");
            Object v = m.invoke(p);
            if (v instanceof Number) {
                return ((Number) v).longValue();
            }
        } catch (Throwable ignored) {
        }
        try {
            java.lang.reflect.Field f = p.getClass().getDeclaredField("pid");
            f.setAccessible(true);
            Object v = f.get(p);
            if (v instanceof Number) {
                return ((Number) v).longValue();
            }
        } catch (Throwable ignored) {
        }
        return -1;
    }

    /** /proc/<pid>/stat 的 utime+stime（字段 14/15；跳过 comm 里可能的空格/括号）。 */
    private static long statTicks(int pid) {
        try {
            String s = read("/proc/" + pid + "/stat");
            if (s == null) {
                return -1;
            }
            int r = s.lastIndexOf(')');
            if (r < 0 || r + 1 >= s.length()) {
                return -1;
            }
            String[] p = s.substring(r + 1).trim().split("\\s+");
            if (p.length < 13) {
                return -1;
            }
            return Long.parseLong(p[11]) + Long.parseLong(p[12]);
        } catch (Throwable t) {
            return -1;
        }
    }

    /** App 进程线程数：/proc/self/status 的 Threads。 */
    private static int readThreads() {
        try {
            String s = read("/proc/self/status");
            if (s == null) {
                return -1;
            }
            for (String line : s.split("\n")) {
                if (line.startsWith("Threads:")) {
                    return Integer.parseInt(line.substring(8).trim());
                }
            }
        } catch (Throwable ignored) {
        }
        return -1;
    }

    /** /proc/meminfo：{total_mb, available_mb}；没有 MemAvailable 时用 free+buffers+cached。 */
    private static long[] memInfo() {
        try {
            String s = read("/proc/meminfo");
            if (s == null) {
                return null;
            }
            long totalKb = -1;
            long availKb = -1;
            long freeKb = -1;
            long buffersKb = -1;
            long cachedKb = -1;
            for (String line : s.split("\n")) {
                int c = line.indexOf(':');
                if (c <= 0) {
                    continue;
                }
                String k = line.substring(0, c).trim();
                String v = line.substring(c + 1).trim();
                int sp = v.indexOf(' ');
                if (sp > 0) {
                    v = v.substring(0, sp);
                }
                long n;
                try {
                    n = Long.parseLong(v);
                } catch (Throwable t) {
                    continue;
                }
                if ("MemTotal".equals(k)) {
                    totalKb = n;
                } else if ("MemAvailable".equals(k)) {
                    availKb = n;
                } else if ("MemFree".equals(k)) {
                    freeKb = n;
                } else if ("Buffers".equals(k)) {
                    buffersKb = n;
                } else if ("Cached".equals(k)) {
                    cachedKb = n;
                }
            }
            if (totalKb <= 0) {
                return null;
            }
            if (availKb < 0 && freeKb >= 0) {
                availKb = freeKb + Math.max(buffersKb, 0) + Math.max(cachedKb, 0);
            }
            return new long[]{totalKb / 1024L, availKb / 1024L};
        } catch (Throwable t) {
            return null;
        }
    }

    private static String read(String path) {
        java.io.FileInputStream in = null;
        try {
            in = new java.io.FileInputStream(path);
            byte[] b = new byte[16384];
            int n = in.read(b);
            if (n <= 0) {
                return null;
            }
            return new String(b, 0, n, "UTF-8");
        } catch (Throwable t) {
            return null;
        } finally {
            try {
                if (in != null) {
                    in.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }
}

/**
 * 保活诊断小工具：数本进程的子进程、读 Android 12+ 的 phantom 进程上限。
 * 全部只读 /proc 的小文件或跑一次 getprop，失败一律返回安全默认值。
 */
class KeepAlive {

    private KeepAlive() {
    }

    /** 本进程直接子进程数：先读 /proc/self/task/<tid>/children，读不到再扫 /proc/<pid>/stat。 */
    static int childCount() {
        int n = childrenFromTaskFiles();
        if (n >= 0) {
            return n;
        }
        return childrenFromProcStat();
    }

    /** 每个线程的 children 文件里都是 pid，直接数数字块；一个子进程只属于一个线程，不会重复。 */
    private static int childrenFromTaskFiles() {
        try {
            java.io.File taskDir = new java.io.File("/proc/self/task");
            java.io.File[] tids = taskDir.listFiles();
            if (tids == null || tids.length == 0) {
                return -1;
            }
            int total = 0;
            boolean any = false;
            for (int i = 0; i < tids.length; i++) {
                String s = readSmallFile(new java.io.File(tids[i], "children"), 4096);
                if (s == null) {
                    continue;
                }
                any = true;
                total += countNumbers(s);
            }
            return any ? total : -1;
        } catch (Throwable t) {
            return -1;
        }
    }

    /** 兜底：遍历 /proc/<pid>/stat 找 ppid == 自己；只读 stat，不碰 cmdline。 */
    private static int childrenFromProcStat() {
        try {
            int self = android.os.Process.myPid();
            java.io.File[] all = new java.io.File("/proc").listFiles();
            if (all == null) {
                return 0;
            }
            int c = 0;
            for (int i = 0; i < all.length; i++) {
                String name = all[i].getName();
                if (!isAllDigits(name)) {
                    continue;
                }
                String s = readSmallFile(new java.io.File(all[i], "stat"), 512);
                if (s == null) {
                    continue;
                }
                if (ppidOf(s) == self) {
                    c++;
                }
            }
            return c;
        } catch (Throwable t) {
            return 0;
        }
    }

    /** /proc/<pid>/stat: "pid (comm) state ppid ..."，comm 里可能带空格和括号，所以从最后一个 ')' 切。 */
    private static int ppidOf(String stat) {
        int rp = stat.lastIndexOf(')');
        if (rp < 0 || rp + 1 >= stat.length()) {
            return -1;
        }
        String rest = stat.substring(rp + 1).trim();
        int sp = rest.indexOf(' ');
        if (sp < 0) {
            return -1;
        }
        String tail = rest.substring(sp + 1).trim();
        int sp2 = tail.indexOf(' ');
        if (sp2 >= 0) {
            tail = tail.substring(0, sp2);
        }
        return parseIntSafe(tail);
    }

    /** Android 12+ phantom 进程上限；读不到 / 没开启监控就 -1。 */
    static int phantomLimit() {
        // 1) 有些 ROM 会把这个上限落成属性
        int v = parseIntSafe(execOneLine("/system/bin/getprop",
                "persist.sys.phantom_process_limit"));
        if (v > 0) {
            return v;
        }
        // 2) AOSP 默认 32，全局设置里可以改
        v = parseIntSafe(execOneLine("/system/bin/settings",
                "get", "global", "settings_max_phantom_process_limit"));
        if (v > 0) {
            return v;
        }
        // 3) 监控本身被关掉的话就没有上限风险
        String mon = execOneLine("/system/bin/settings",
                "get", "global", "settings_enable_monitor_phantom_procs");
        if (mon != null && "0".equals(mon.trim())) {
            return -1;
        }
        return -1;
    }

    /** 跑个短命令取第一行，拿不到就 null；进程一定 destroy，避免攒子进程。 */
    private static String execOneLine(String... cmd) {
        java.lang.Process p = null;
        try {
            p = Runtime.getRuntime().exec(cmd);
            java.io.BufferedReader br = new java.io.BufferedReader(
                    new java.io.InputStreamReader(p.getInputStream()), 128);
            String line = br.readLine();
            br.close();
            return line;
        } catch (Throwable t) {
            return null;
        } finally {
            if (p != null) {
                try {
                    p.destroy();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static String readSmallFile(java.io.File f, int max) {
        java.io.FileInputStream in = null;
        try {
            in = new java.io.FileInputStream(f);
            byte[] buf = new byte[max];
            int n = in.read(buf);
            if (n <= 0) {
                return "";
            }
            return new String(buf, 0, n);
        } catch (Throwable t) {
            return null;
        } finally {
            if (in != null) {
                try {
                    in.close();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static int countNumbers(String s) {
        int c = 0;
        boolean inNum = false;
        for (int i = 0; i < s.length(); i++) {
            char ch = s.charAt(i);
            boolean digit = ch >= '0' && ch <= '9';
            if (digit && !inNum) {
                c++;
            }
            inNum = digit;
        }
        return c;
    }

    private static boolean isAllDigits(String s) {
        if (s == null || s.length() == 0) {
            return false;
        }
        for (int i = 0; i < s.length(); i++) {
            char ch = s.charAt(i);
            if (ch < '0' || ch > '9') {
                return false;
            }
        }
        return true;
    }

    private static int parseIntSafe(String s) {
        if (s == null) {
            return -1;
        }
        String t = s.trim();
        if (t.length() == 0) {
            return -1;
        }
        try {
            return Integer.parseInt(t);
        } catch (Throwable ignored) {
            return -1;
        }
    }
}

/** 主线程切到控制台。 */










/** 重启协议端：杀旧进程 → 等 Xvfb → 清节流 → 启 napcat-run → 等 6099 → 记录结果。 */
class ProtocolRestarter implements Runnable {

    static volatile boolean busy = false;
    static volatile long busySince = 0L;
    static volatile boolean lastOk = false;
    static volatile String lastMsg = "";
    static volatile String lastErr = "";
    static volatile long lastStartedAt = 0L;
    static volatile long lastDoneAt = 0L;
    static volatile int lastElapsed = 0;

    private final MainActivity act;

    ProtocolRestarter(MainActivity a) {
        this.act = a;
    }

    /** 给页面轮询的重启状态（不抛异常）。 */
    static String stateJson() {
        try {
            org.json.JSONObject o = new org.json.JSONObject();
            o.put("busy", busy);
            o.put("ok", lastOk);
            o.put("msg", lastMsg);
            o.put("err", lastErr);
            o.put("startedAt", lastStartedAt);
            o.put("doneAt", lastDoneAt);
            int el = lastElapsed;
            if (busy && lastStartedAt > 0) {
                el = (int) Math.max(0, (System.currentTimeMillis() - lastStartedAt) / 1000L);
            }
            o.put("elapsed", el);
            return o.toString();
        } catch (Throwable t) {
            return "{\"busy\":false,\"ok\":false,\"err\":\"状态读取失败\"}";
        }
    }

    private void killByCmdline(String needle) {
        try {
            java.io.File proc = new java.io.File("/proc");
            String[] pids = proc.list();
            if (pids == null) {
                return;
            }
            int me = android.os.Process.myPid();
            for (String pid : pids) {
                int p;
                try {
                    p = Integer.parseInt(pid);
                } catch (Exception e) {
                    continue;
                }
                if (p == me) {
                    continue;
                }
                String cmd = "";
                try {
                    byte[] b = java.nio.file.Files.readAllBytes(
                            new java.io.File(proc, pid + "/cmdline").toPath());
                    cmd = new String(b).replace('\u0000', ' ');
                } catch (Exception e) {
                    continue;
                }
                if (cmd.indexOf(needle) < 0) {
                    continue;
                }
                try {
                    Runtime.getRuntime().exec(new String[]{"/system/bin/kill", "-9", pid});
                } catch (Exception ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
    }

    /**
     * P0 审计修复：只杀「本 App uid」且 cmdline 命中 needle 的进程。
     * 旧版 restart 只杀 QQ/NapCat，dbus-run-session / dbus-daemon / Electron 子进程
     * 会变成 ppid=1 的孤儿一直占着 6099，导致重启后协议端起不来。
     * 这里按 uid 过滤，避免误杀其它应用（包括其它 uid）的 dbus 会话。
     */
    private void killOwnByCmdline(String needle) {
        try {
            java.io.File proc = new java.io.File("/proc");
            String[] pids = proc.list();
            if (pids == null) {
                return;
            }
            int me = android.os.Process.myPid();
            int myUid = android.os.Process.myUid();
            int killed = 0;
            for (String pid : pids) {
                int p;
                try {
                    p = Integer.parseInt(pid);
                } catch (Exception e) {
                    continue;
                }
                if (p == me) {
                    continue;
                }
                if (ProcessJanitor.uid(p) != myUid) {
                    continue;
                }
                String cmd;
                try {
                    byte[] b = java.nio.file.Files.readAllBytes(
                            new java.io.File(proc, pid + "/cmdline").toPath());
                    cmd = new String(b).replace('\u0000', ' ');
                } catch (Exception e) {
                    continue;
                }
                if (cmd.indexOf(needle) < 0) {
                    continue;
                }
                try {
                    Runtime.getRuntime().exec(new String[]{"/system/bin/kill", "-9", pid});
                    killed++;
                } catch (Exception ignored) {
                }
            }
            if (killed > 0) {
                android.util.Log.i("botagent",
                        "PROTO killOwnByCmdline(" + needle + ") killed=" + killed);
            }
        } catch (Throwable ignored) {
        }
    }

    /** 容器里某类进程还在不在（读 /proc/<pid>/cmdline，不依赖容器里的 ps）。 */
    private boolean hasProc(String needle) {
        try {
            java.io.File proc = new java.io.File("/proc");
            String[] pids = proc.list();
            if (pids == null) {
                return false;
            }
            int me = android.os.Process.myPid();
            for (String pid : pids) {
                int p;
                try {
                    p = Integer.parseInt(pid);
                } catch (Exception e) {
                    continue;
                }
                if (p == me) {
                    continue;
                }
                try {
                    byte[] b = java.nio.file.Files.readAllBytes(
                            new java.io.File(proc, pid + "/cmdline").toPath());
                    String cmd = new String(b).replace('\u0000', ' ');
                    if (cmd.indexOf(needle) >= 0) {
                        return true;
                    }
                } catch (Exception ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    /** 读容器内日志尾部（Java 直接读 rootfs/tmp，不用再起 proot）。 */
    private String tail(File f, int max) {
        try {
            if (f == null || !f.isFile()) {
                return "（" + (f == null ? "日志" : f.getName()) + " 不存在）";
            }
            byte[] b = java.nio.file.Files.readAllBytes(f.toPath());
            String s = new String(b, java.nio.charset.StandardCharsets.UTF_8).trim();
            if (s.length() == 0) {
                return "（日志为空）";
            }
            if (s.length() > max) {
                s = "…" + s.substring(s.length() - max);
            }
            return s;
        } catch (Throwable t) {
            return "（读日志失败：" + t + "）";
        }
    }

    private void fail(String msg, String logText) {
        lastOk = false;
        lastMsg = msg;
        lastErr = msg + (logText == null || logText.length() == 0 ? "" : "\n" + logText);
        act.uiLog("重启协议端失败：" + msg);
        if (logText != null && logText.length() > 0) {
            act.uiLog("重启协议端日志：" + logText);
        }
    }

    @Override
    public void run() {
        long now = System.currentTimeMillis();
        if (busy && (now - busySince) < 150000L) {
            act.uiLog("重启协议端：上一次还在进行，稍等");
            return;
        }
        String installing = Frameworks.installingId();
        if (installing.length() > 0) {
            fail("正在安装 " + installing + "，暂不重启协议端", "");
            return;
        }
        if (PrebuiltProvision.busy()) {
            fail("预装/依赖准备进行中，暂不重启协议端", "");
            return;
        }
        // P0：用户主动扫码/重启协议端前清 need_qr / guard / 通知状态，保证能重新出码
        try {
            ProtocolHeal.clearNeedQrForRestart(act);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "PROTO 清 need_qr 失败 " + t);
        }
        busy = true;
        busySince = now;
        lastStartedAt = now;
        lastDoneAt = 0L;
        lastElapsed = 0;
        lastOk = false;
        lastMsg = "正在重启协议端";
        lastErr = "";
        try {
            File root = act.container().dir();

            act.uiLog("重启协议端：结束旧进程");
            killByCmdline("/opt/QQ");
            killByCmdline("Xvfb");
            killByCmdline("napcat");
            killByCmdline("run-napcat-run.sh");
            // P0 审计修复：QQ 子进程（qq/exe）与 dbus 会话不会随 proot 一起退，
            // 必须按本 App uid 精确清掉，否则 6099 会被孤儿 dbus 占住。
            act.uiLog("重启协议端：清理 dbus / Electron 残留");
            killOwnByCmdline("qq --no-sandbox");
            killOwnByCmdline("qq --type=");
            killOwnByCmdline("exe --type=");
            killOwnByCmdline("dbus-run-session");
            killOwnByCmdline("dbus-daemon");

            // 等旧 Xvfb / QQ 真的退掉，避免刚杀完就被当成"已就绪"
            for (int i = 0; i < 20; i++) {
                if (!hasProc("Xvfb") && !hasProc("/opt/QQ")) {
                    break;
                }
                Thread.sleep(250);
            }

            // 节流标记真实路径：脚本里 THROT=/tmp/.napcat_last_start，
            // 对应宿主侧 <容器目录>/tmp/.napcat_last_start
            File thrott = new File(root, "tmp/.napcat_last_start");
            boolean gone = !thrott.exists() || thrott.delete();
            act.uiLog("重启协议端：清理节流 " + thrott.getAbsolutePath()
                    + (gone ? "（已删除）" : "（删不掉，继续）"));

            act.uiLog("重启协议端：拉起 Xvfb");
            new Thread(new XvfbKeeper(act, act.container()), "proto-xvfb").start();
            boolean xvfb = false;
            for (int i = 0; i < 30; i++) {
                if (hasProc("Xvfb")) {
                    xvfb = true;
                    break;
                }
                Thread.sleep(500);
            }
            if (!xvfb) {
                fail("Xvfb 15 秒内没有起来",
                        tail(new File(root, "tmp/xvfb.log"), 900));
                return;
            }
            act.uiLog("重启协议端：Xvfb 已就绪，启动 napcat-run");

            // 告诉 napcat-run.sh：这次已经由 App 拉起 Xvfb，别再 pkill 掉它
            writeMarker(new File(root, "tmp/.arkstar_keep_xvfb"));
            new Thread(new ExtRunner2(act, "napcat-run", 0),
                    "proto-napcat-run").start();

            boolean up = false;
            for (int i = 0; i < 90; i++) {
                if (MainActivity.portOpen(6099, 300)) {
                    up = true;
                    break;
                }
                Thread.sleep(1000);
            }
            lastElapsed = (int) ((System.currentTimeMillis() - lastStartedAt) / 1000L);
            if (up) {
                lastOk = true;
                lastMsg = "重启成功（6099 已监听，用时 " + lastElapsed + " 秒）";
                lastErr = "";
                act.uiLog("重启协议端：" + lastMsg);
            } else {
                fail("90 秒内 6099 没有监听",
                        tail(new File(root, "tmp/napcat-run.log"), 1200));
            }
        } catch (Throwable t) {
            fail("重启异常：" + t, "");
        } finally {
            if (lastElapsed <= 0) {
                lastElapsed = (int) Math.max(0,
                        (System.currentTimeMillis() - lastStartedAt) / 1000L);
            }
            lastDoneAt = System.currentTimeMillis();
            busy = false;
            busySince = 0L;
        }
    }

    private void writeMarker(File f) {
        try {
            File parent = f.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            java.io.FileOutputStream out = new java.io.FileOutputStream(f);
            out.write("1".getBytes("UTF-8"));
            out.close();
        } catch (Throwable ignored) {
        }
    }
}

/** 常驻 Xvfb：独立 proot 实例，线程活着 Xvfb 就活着；重启协议端前先拉起它。 */
class XvfbKeeper implements Runnable {

    private final MainActivity act;
    private final Container c;

    XvfbKeeper(MainActivity a, Container c) {
        this.act = a;
        this.c = c;
    }

    @Override
    public void run() {
        Process p = null;
        FileOutputStream log = null;
        try {
            java.util.List<String> cmd = c.prootCmd();
            cmd.add("/bin/sh");
            cmd.add("-c");
            // 与 Extension 的 napcat-run 共用 perf 配置：nice 缺失时自动退化，分辨率非法回退 720x1280x24
            String screen = Extension.perfXvfbScreen(act);
            String nice = Extension.perfNicePrefix(act);
            cmd.add("NICE='" + nice + "'; command -v nice >/dev/null 2>&1 || NICE=''; "
                    + "mkdir -p /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix 2>/dev/null; "
                    + "exec $NICE Xvfb :99 -screen 0 " + screen);
            ProcessBuilder pb = new ProcessBuilder(cmd);
            pb.redirectErrorStream(true);
            c.prootEnv(pb);
            File lf = new File(c.dir(), "tmp/xvfb.log");
            File parent = lf.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            log = new FileOutputStream(lf);
            p = pb.start();
            java.io.InputStream in = p.getInputStream();
            byte[] b = new byte[4096];
            int n;
            while ((n = in.read(b)) > 0) {
                log.write(b, 0, n);
                log.flush();
            }
            p.waitFor();
        } catch (Throwable t) {
            act.uiLog("Xvfb 异常：" + t);
        } finally {
            try {
                if (log != null) {
                    log.close();
                }
            } catch (Throwable ignored) {
            }
            try {
                if (p != null) {
                    p.destroy();
                }
            } catch (Throwable ignored) {
            }
        }
    }
}


/** 全新安装自动建容器（仅一次，容器已存在则跳过）。 */
class AutoContainerCreate implements Runnable {

    private static final java.util.concurrent.atomic.AtomicBoolean STARTED =
            new java.util.concurrent.atomic.AtomicBoolean(false);

    private final MainActivity act;

    AutoContainerCreate(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            if (act.container().ready()) {
                return;
            }
            if (Container.creating() || act.container().dir().isDirectory()) {
                return;
            }
            if (!STARTED.compareAndSet(false, true)) {
                return;
            }
            android.util.Log.i("botagent", "AUTO 容器不存在，自动创建");
            act.uiLog("未检测到容器，自动创建…");
            act.createContainer();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "AUTO 创建容器失败 " + t);
        }
    }
}

/** App 启动/恢复时清理上一会话遗留的 python/proot 孤儿。 */
class JanitorTask implements Runnable {

    private final MainActivity act;

    JanitorTask(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        ProcessJanitor.cleanupStale(act);
        ProcessJanitor.staleQqBotPid(act);
    }
}

/** App 启动 5 秒后触发全内置预装（无资产时内部直接返回）。 */
class ProvisionTrigger implements Runnable {

    private final MainActivity act;

    ProvisionTrigger(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        Frameworks.autoProvisionBuiltin(act);
    }
}

/** App 启动/恢复时后台校准框架 running 状态。 */
class FwReconcileTask implements Runnable {

    private final MainActivity act;

    FwReconcileTask(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            int n = Frameworks.reconcileAll(act);
            if (n > 0) {
                android.util.Log.i("botagent", "FW 状态校准：修正 " + n + " 个");
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW 状态校准异常 " + t);
        }
    }
}

class FwJob implements Runnable {
    private final MainActivity act;
    private final String spec;

    FwJob(MainActivity a, String s) {
        this.act = a;
        this.spec = s;
    }

    @Override
    public void run() {
        try {
            String[] parts = spec.split(":", 3);
            String action = parts[0].trim().toLowerCase();
            String id = parts.length > 1 ? parts[1].trim() : "";
            Container c = act.container();
            String out;
            if ("list".equals(action)) {
                out = Frameworks.list(act).toString();
            } else if ("install".equals(action)) {
                out = Frameworks.install(act, id, c, act);
            } else if ("start".equals(action)) {
                out = Frameworks.start(act, id, c, act);
            } else if ("astrbotbridge".equals(action)) {
                out = Frameworks.ensureAstrBotBridge(act, act).toString();
                act.uiLog("FW[astrbotbridge] " + out);
            } else if ("koishiaiconf".equals(action)) {
                out = Frameworks.ensureKoishiAiPlugin(act).toString();
                act.uiLog("FW[koishiaiconf] " + out);
            } else if ("nonebotaiconf".equals(action)) {
                out = Frameworks.ensureNoneBotAiConfig(act).toString();
                act.uiLog("FW[nonebotaiconf] " + out);
            } else if ("yunzaiaiconf".equals(action)) {
                out = Frameworks.ensureYunzaiAiConfig(act).toString();
                act.uiLog("FW[yunzaiaiconf] " + out);
            } else if ("multi".equals(action)) {
                int ci = spec.indexOf(':');
                String list = ci >= 0 ? spec.substring(ci + 1).trim() : "";
                out = Frameworks.multiStart(act, list, c, act).toString();
                act.uiLog("FW[multi] " + out);
            } else if ("scanimport".equals(action)) {
                out = Frameworks.scanImportDir(act).toString();
                act.uiLog("FW[scanimport] " + out);
            } else if ("provision".equals(action)) {
                out = PrebuiltProvision.provisionNow(act, true).toString();
                act.uiLog("FW[provision] " + out);
            } else if ("provisionstate".equals(action)) {
                out = PrebuiltProvision.state().toString();
                act.uiLog("FW[provisionstate] " + out);
            } else if ("hostinstall".equals(action)) {
                String raw = spec.indexOf(':') >= 0
                        ? spec.substring(spec.indexOf(':') + 1) : "";
                String[] ps = raw.split("\\|", -1);
                String marketId = ps.length > 0 ? ps[0].trim() : "";
                String name = ps.length > 1 ? ps[1].trim() : "";
                String url = ps.length > 2 ? ps[2].trim() : "";
                String repo = ps.length > 3 ? ps[3].trim() : "";
                out = HostPluginInstaller.install(act, marketId, name, url, repo).toString();
                android.util.Log.i("botagent", "FW[hostinstall] " + out);
                act.uiLog("FW[hostinstall] " + out);
            } else if ("tier".equals(action)) {
                String t = spec.indexOf(':') >= 0
                        ? spec.substring(spec.indexOf(':') + 1).trim() : "";
                DeviceProfile.forceTier(t);
                out = "{\"ok\":true,\"tier\":\"" + DeviceProfile.forceTierValue() + "\"}";
                act.uiLog("FW[tier] " + out);
            } else if ("idle".equals(action)) {
                String fwId = spec.indexOf(':') >= 0
                        ? spec.substring(spec.indexOf(':') + 1).trim() : "";
                out = IdleManager.checkNow(act, fwId).toString();
                act.uiLog("FW[idle] " + out);
            } else if ("sleep".equals(action)) {
                String fwId = spec.indexOf(':') >= 0
                        ? spec.substring(spec.indexOf(':') + 1).trim() : "";
                out = IdleManager.sleepNow(act, fwId).toString();
                act.uiLog("FW[sleep] " + out);
            } else if ("provisionreset".equals(action)) {
                out = PrebuiltProvision.reset(act).toString();
                act.uiLog("FW[provisionreset] " + out);
            } else if ("scanports".equals(action)) {
                out = PortScanner.scanNow(act).toString();
                android.util.Log.i("botagent", "FW[scanports] " + out);
                act.uiLog("FW[scanports] " + out);
            } else if ("perf".equals(action)) {
                out = Bridge.perfGfxSummary(act.getPackageName());
                act.uiLog("FW[perf] " + out);
            } else if ("stop".equals(action)) {
                out = Frameworks.stop(act, id, c);
            } else if ("status".equals(action)) {
                out = Frameworks.status(act, id).toString();
            } else if ("dir".equals(action)) {
                out = Frameworks.listRoot(act, id).toString();
            } else if ("bindtest".equals(action)) {
                out = Frameworks.bindTest(act, id, c);
            } else if ("cfgschema".equals(action)) {
                out = Frameworks.configSchema(act, id).toString();
            } else if ("cfgget".equals(action)) {
                out = Frameworks.configGet(act, id).toString();
            } else if ("cfgsetb64".equals(action)) {
                String b64 = parts.length > 2 ? parts[2] : "";
                String decoded;
                try {
                    decoded = new String(android.util.Base64.decode(b64,
                            android.util.Base64.NO_WRAP), "UTF-8");
                } catch (Throwable t) {
                    decoded = "{}";
                }
                out = Frameworks.configSet(act, id, decoded).toString();
            } else if ("cfgset".equals(action)) {
                String payload = parts.length > 2 ? parts[2] : "{}";
                out = Frameworks.configSet(act, id, payload).toString();
            } else if ("marketinstalled".equals(action)) {
                out = FrameworkMarket.installedJson(act, id).toString();
            } else if ("marketstate".equals(action)) {
                out = FrameworkMarket.stateJson().toString();
            } else if ("marketinstall".equals(action)) {
                // 调试：--es fw "marketinstall:koishi:koishi-plugin-chess@4.3.0[:maxSizeMb]"
                String rest = parts.length > 2 ? parts[2].trim() : "";
                int maxMb = 0;
                int colon = rest.lastIndexOf(':');
                if (colon > 0) {
                    String num = rest.substring(colon + 1).trim();
                    if (num.matches("\\d{1,5}")) {
                        maxMb = Integer.parseInt(num);
                        rest = rest.substring(0, colon).trim();
                    }
                }
                String pkg = rest;
                String ver = "";
                int at = rest.lastIndexOf('@');
                if (at > 0) {
                    pkg = rest.substring(0, at).trim();
                    ver = rest.substring(at + 1).trim();
                }
                out = FrameworkMarket.installBlocking(act, id, pkg, ver, maxMb, c, act).toString();
            } else if ("marketuninstall".equals(action)) {
                // 调试：--es fw "marketuninstall:koishi:koishi-plugin-chess"
                String pkg = parts.length > 2 ? parts[2].trim() : "";
                out = FrameworkMarket.uninstallBlocking(act, id, pkg, c, act).toString();
            } else if ("exec".equals(action)) {
                // 调试：--es fw "exec:koishi:<sh 命令>"，与框架启动同一 bind 视图
                String cmd = parts.length > 2 ? parts[2] : "";
                out = Frameworks.exec(act, id, cmd, 300, c, act).toString();
            } else if ("importpack".equals(action)) {
                // 调试：--es fw "importpack:/sdcard/Download/Arkstar/xxx.fwpkg"
                String p = spec.indexOf(':') >= 0
                        ? spec.substring(spec.indexOf(':') + 1).trim() : "";
                if (p.length() == 0) {
                    out = "importpack: 路径为空";
                    act.uiLog("FW[importpack:?] 路径为空");
                } else {
                    // FwJob 本身就在后台线程，这里同步跑，日志/错误都由 ImportJob 写 uiLog
                    new FrameworkImportJob(act, p, "importpack").run();
                    out = "importpack 已处理";
                }
            } else {
                out = "未知动作: " + action;
            }
            android.util.Log.i("botagent", "FW[" + spec + "] " + out);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "FW[" + spec + "] 异常 " + t);
        }
    }
}


/** 在 App 内打开框架 WebUI。 */
class FrameworkOpenTask implements Runnable {

    private final MainActivity act;
    private final int port;
    private final String path;

    FrameworkOpenTask(MainActivity a, int p) {
        this(a, p, "/");
    }

    FrameworkOpenTask(MainActivity a, int p, String path) {
        this.act = a;
        this.port = p;
        String s = path == null ? "" : path.trim();
        if (s.length() == 0) {
            s = "/";
        }
        if (!s.startsWith("/")) {
            s = "/" + s;
        }
        this.path = s;
    }

    @Override
    public void run() {
        try {
            if (port <= 0 || port > 65535) {
                return;
            }
            act.clearPendingAuth();
            act.frameworkOpen = true;
            act.setPluginWideMode(false);
            act.web.loadUrl("http://127.0.0.1:" + port + path);
            android.util.Log.i("botagent", "打开框架 WebUI :" + port + path);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "打开框架失败 " + t);
        }
    }
}

/** 带面板鉴权 cookie 打开框架页面（AstrBot dashboard JWT）。 */
class FrameworkAuthOpenTask implements Runnable {

    private final MainActivity act;
    private final int port;
    private final String path;
    private final String cookieName;
    private final String token;

    FrameworkAuthOpenTask(MainActivity a, int port, String path,
                          String cookieName, String token) {
        this.act = a;
        this.port = port;
        this.path = path;
        this.cookieName = cookieName == null ? "" : cookieName.trim();
        this.token = token == null ? "" : token.trim();
    }

    @Override
    public void run() {
        try {
            if (port > 0 && port <= 65535 && cookieName.length() > 0
                    && token.length() > 0) {
                String url = "http://127.0.0.1:" + port;
                android.webkit.CookieManager cm =
                        android.webkit.CookieManager.getInstance();
                cm.setCookie(url, cookieName + "=" + token + "; path=/");
                cm.flush();
                act.pendingAuthToken = token;
                act.pendingAuthUser = "astrbot";
                act.pendingAuthPort = port;
                act.frameworkOpen = true;
                act.setPluginWideMode(false);
                act.web.loadUrl(url + this.path);
                android.util.Log.i("botagent", "框架面板 token 待注入 @"
                        + url + this.path);
                return;
            }
        } catch (Throwable t) {
            android.util.Log.i("botagent", "准备面板 token 失败 " + t);
        }
        // 无 token：走普通打开，并清掉可能残留的 pending
        act.clearPendingAuth();
        new FrameworkOpenTask(act, port, path).run();
    }
}

/** 从框架 WebUI 返回控制台。 */
class ConsoleBackTask implements Runnable {

    private final MainActivity act;

    ConsoleBackTask(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            act.frameworkOpen = false;
            act.web.loadUrl(act.pageUrl("console.html"));
        } catch (Throwable t) {
            android.util.Log.i("botagent", "返回控制台失败 " + t);
        }
    }
}


class DebImportJob implements Runnable {

    private final MainActivity act;
    private final String path;

    DebImportJob(MainActivity a, String p) {
        this.act = a;
        this.path = p;
    }

    @Override
    public void run() {
        try {
            java.io.File src = new java.io.File(path);
            if (!src.isFile()) {
                act.uiLog("导入失败：找不到 " + path);
                return;
            }
            java.io.File dir = act.qqExt().dir();
            dir.mkdirs();
            // 清掉旧的包，避免 payload() 选错
            java.io.File[] old = dir.listFiles();
            if (old != null) {
                for (java.io.File f : old) {
                    String n = f.getName().toLowerCase();
                    if (f.isFile() && (n.endsWith(".deb") || n.endsWith(".zip") || n.endsWith(".tar.gz"))) {
                        f.delete();
                    }
                }
            }
            String name = src.getName();
            if (!name.toLowerCase().endsWith(".deb")) {
                name = name + ".deb";
            }
            java.io.File dst = new java.io.File(dir, name);
            act.uiLog("导入 QQ 包：" + name + "（" + (src.length() / 1048576) + " MB）");
            java.io.FileInputStream in = new java.io.FileInputStream(src);
            java.io.FileOutputStream out = new java.io.FileOutputStream(dst);
            byte[] buf = new byte[1 << 16];
            int n;
            while ((n = in.read(buf)) > 0) {
                out.write(buf, 0, n);
            }
            in.close();
            out.close();
            act.uiLog("导入完成，开始安装");
            new ExtInstaller(act).run();
        } catch (Throwable t) {
            act.uiLog("导入异常：" + t);
        }
    }
}


/** 冷启动后自动拉起协议端（6099 不在听、NapCat 已装、容器可用时）。 */

/** 自动启动的入口：只负责起后台线程，绝不在主线程跑长任务。 */
class AutoProtoKick implements Runnable {

    private final MainActivity act;

    AutoProtoKick(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            new Thread(new AutoProtocolStarter(act), "auto-proto").start();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "AUTO kick 失败 " + t);
        }
    }
}

class AutoProtocolStarter implements Runnable {

    /** 同一次 App 生命周期只允许 AUTO 自动拉起一次，防止自愈/AUTO 互相触发。 */
    private static final java.util.concurrent.atomic.AtomicBoolean STARTED =
            new java.util.concurrent.atomic.AtomicBoolean(false);

    private final MainActivity act;

    AutoProtocolStarter(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        if (!STARTED.compareAndSet(false, true)) {
            android.util.Log.i("botagent", "AUTO 已启动过，跳过重复拉起");
            return;
        }
        try {
            if (ProtocolHeal.runtimeReady(act)) {
                android.util.Log.i("botagent", "AUTO 协议端运行中（可能是等扫码），不重复启动");
                return;
            }
            if (!act.napcatInstalled()) {
                android.util.Log.i("botagent", "AUTO 未装 NapCat，跳过");
                return;
            }
            java.io.File root = act.container().dir();
            if (!new java.io.File(root, "usr/bin/env").exists()) {
                android.util.Log.i("botagent", "AUTO 容器未就绪，跳过");
                return;
            }
            android.util.Log.i("botagent", "AUTO 自动启动协议端");
            act.uiLog("自动启动协议端…");
            new ExtRunner2(act, "napcat-run", 0).run();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "AUTO 启动失败 " + t);
        }
    }
}

class PrepareAllRunner implements Runnable {

    static volatile String state = "未开始";

    private final MainActivity act;

    PrepareAllRunner(MainActivity a) {
        this.act = a;
    }

    private void set(String s) {
        state = s;
        android.util.Log.i("botagent", "PREPARE: " + s);
        act.uiLog("准备：" + s);
    }

    private boolean containerOk() {
        try {
            java.io.File root = act.container().dir();
            return new java.io.File(root, ".ark_ready").exists()
                    && new java.io.File(root, "usr/bin/env").exists();
        } catch (Throwable t) {
            return false;
        }
    }

    private boolean qqOk() {
        try {
            java.io.File app = new java.io.File(act.container().dir(), "opt/QQ/resources/app");
            return new java.io.File(app, "package.json").exists();
        } catch (Throwable t) {
            return false;
        }
    }

    /** 每 2 秒查一次，最多等 seconds 秒。 */
    private boolean waitFlag(int seconds, int what) {
        long end = System.currentTimeMillis() + seconds * 1000L;
        while (System.currentTimeMillis() < end) {
            boolean ok;
            if (what == 1) {
                ok = qqOk();
            } else if (what == 2) {
                ok = act.napcatInstalled();
            } else {
                ok = MainActivity.portAlive(6099);
            }
            if (ok) {
                return true;
            }
            try {
                Thread.sleep(2000);
            } catch (InterruptedException e) {
                return false;
            }
        }
        return false;
    }

    @Override
    public void run() {
        try {
            Container c = act.container();

            set("检查容器");
            if (!containerOk()) {
                set("创建容器（解压内置 rootfs，约 1~2 分钟）");
                String err = c.create(act);
                if (err != null && err.length() > 0 && !err.contains("已存在")) {
                    set("容器创建失败：" + err);
                    return;
                }
            }
            set("容器就绪");

            if (!qqOk()) {
                if (act.qqExt().payload() == null) {
                    set("缺少 QQ 安装包，请先本地导入 .deb");
                    return;
                }
                set("安装 QQ（约 2~4 分钟）");
                new ExtInstaller(act).run();
                if (!waitFlag(120, 1)) {
                    set("QQ 没装上，请再点一次或看日志");
                    return;
                }
            }
            set("QQ 就绪");

            set("安装 NapCat");
            new NapCatInstaller(act).run();
            try {
                Thread.sleep(2000);
            } catch (InterruptedException ignored) {
            }
            if (!act.napcatInstalled()) {
                set("NapCat 没装上，看日志");
                return;
            }
            set("NapCat 就绪");

            set("启动协议端");
            // 先试外部运行器（root/Shizuku），拿不到会在里面回退 App 内子进程
            set(RunnerKit.start(act, act));
            set(waitFlag(180, 3) ? "协议端已启动，可以去扫码" : "协议端启动超时，可再点一次");
        } catch (Throwable t) {
            set("出错：" + t);
        }
    }
}

class PrepAllTrigger implements Runnable {

    private final MainActivity act;

    PrepAllTrigger(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        new Thread(new PrepareAllRunner(act)).start();
    }
}

class SvcTrigger implements Runnable {

    private final MainActivity act;

    SvcTrigger(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        android.util.Log.i("botagent", "REQ: 启动服务");
        act.startServices();
    }
}

class VProotTrigger implements Runnable {

    private final MainActivity act;

    VProotTrigger(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            java.io.File root = act.container().dir();
            java.io.File rt = new java.io.File(act.getFilesDir(), "rt");
            java.io.File proot = new java.io.File(
                    act.getApplicationInfo().nativeLibraryDir, "libproot.so");
            java.util.List<String> cmd = new java.util.ArrayList<String>();
            cmd.add(proot.exists() ? proot.getAbsolutePath()
                                   : rt.getAbsolutePath() + "/usr/bin/proot");
            cmd.add("-v");
            cmd.add("3");
            cmd.add("-r");
            cmd.add(root.getAbsolutePath());
            cmd.add("/usr/bin/env");
            java.lang.ProcessBuilder pb = new java.lang.ProcessBuilder(cmd);
            pb.redirectErrorStream(true);
            pb.environment().put("PROOT_NO_SECCOMP", "1");
            pb.environment().put("PROOT_TMP_DIR", act.getCacheDir().getAbsolutePath());
            pb.environment().put("PROOT_LOADER", rt.getAbsolutePath() + "/usr/libexec/proot/loader");
            pb.environment().put("LD_LIBRARY_PATH",
                    act.getApplicationInfo().nativeLibraryDir + ":"
                            + rt.getAbsolutePath() + "/usr/lib");
            Process p = pb.start();
            java.io.BufferedReader br = new java.io.BufferedReader(
                    new java.io.InputStreamReader(p.getInputStream()));
            String line;
            int n = 0;
            while ((line = br.readLine()) != null && n < 40) {
                android.util.Log.i("botagent", "VPROOT " + line);
                n++;
            }
            br.close();
            p.waitFor();
            android.util.Log.i("botagent", "VPROOT exit=" + p.exitValue());
        } catch (Throwable t) {
            android.util.Log.i("botagent", "VPROOT THROW " + t);
        }
    }
}

class ProbeTrigger implements Runnable {

    private final MainActivity act;

    ProbeTrigger(MainActivity a) {
        this.act = a;
    }

    private void tryRun(String label, String[] argv) {
        try {
            String out = act.container().run(argv, 20, null);
            String flat = out == null ? "null" : out.replace('\n', ' ').trim();
            if (flat.length() > 160) {
                flat = flat.substring(0, 160);
            }
            android.util.Log.i("botagent", "PROBE " + label + " => [" + flat + "]");
        } catch (Throwable t) {
            android.util.Log.i("botagent", "PROBE " + label + " THROW " + t);
        }
    }

    @Override
    public void run() {
        tryRun("env", new String[]{"/usr/bin/env"});
        tryRun("dash-v", new String[]{"/usr/bin/dash", "-c", "echo DASH_OK"});
        tryRun("sh-c", new String[]{"/bin/sh", "-c", "echo SH_OK"});
        tryRun("ls", new String[]{"/usr/bin/ls", "/"});
    }
}

class VerifyTrigger implements Runnable {

    private final MainActivity act;

    VerifyTrigger(MainActivity a) {
        this.act = a;
    }

    private void dump(String rel) {
        java.io.File root = act.container().dir();
        java.io.File f = new java.io.File(root, rel);
        String kind = "MISSING";
        String target = "";
        long size = 0;
        try {
            java.nio.file.Path p = f.toPath();
            if (java.nio.file.Files.isSymbolicLink(p)) {
                kind = "LINK";
                target = java.nio.file.Files.readSymbolicLink(p).toString();
            } else if (f.isFile()) {
                kind = "FILE";
                size = f.length();
            } else if (f.isDirectory()) {
                kind = "DIR";
            }
            if (f.exists()) {
                kind += "[exists]";
            } else {
                kind += "[DANGLING]";
            }
        } catch (Throwable t) {
            kind = "ERR:" + t;
        }
        android.util.Log.i("botagent", "VERIFY " + rel + " => " + kind
                + (size > 0 ? (" size=" + size) : "")
                + (target.length() > 0 ? (" -> " + target) : ""));
    }

    @Override
    public void run() {
        java.io.File root = act.container().dir();
        android.util.Log.i("botagent", "VERIFY root=" + root.getAbsolutePath()
                + " exists=" + root.exists());
        dump("usr/bin/env");
        dump("usr/bin/python3");
        dump("bin/sh");
        dump("lib/ld-linux-aarch64.so.1");
        dump("lib/aarch64-linux-gnu/ld-2.35.so");
        dump("usr/bin/xdg-open");
        dump("usr/bin/Xvfb");
        dump("opt/QQ/resources/app");
        dump("usr/bin/dash");
        dump("usr/lib/ld-linux-aarch64.so.1");
        dump("usr/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1");
        dump("usr/lib/aarch64-linux-gnu/libc.so.6");
        dump("lib");
        try {
            java.io.File rt = new java.io.File(act.getFilesDir(), "rt");
            java.io.File lp = new java.io.File(rt, "usr/libexec/proot/loader");
            java.io.File pb = new java.io.File(rt, "usr/bin/proot");
            java.io.File nproot = new java.io.File(
                    act.getApplicationInfo().nativeLibraryDir, "libproot.so");
            android.util.Log.i("botagent", "VERIFY rt/loader exists=" + lp.exists()
                    + " size=" + lp.length() + " exec=" + lp.canExecute());
            android.util.Log.i("botagent", "VERIFY rt/proot exists=" + pb.exists()
                    + " size=" + pb.length());
            android.util.Log.i("botagent", "VERIFY native libproot exists=" + nproot.exists()
                    + " size=" + nproot.length());
        } catch (Throwable t2) {
            android.util.Log.i("botagent", "VERIFY rt err " + t2);
        }
    }
}

class RunTrigger implements Runnable {

    private final MainActivity act;

    RunTrigger(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        android.util.Log.i("botagent", "REQ: 启动协议端");
        act.uiLog("协议端：" + RunnerKit.start(act, act));
    }
}

class CmdTrigger implements Runnable {

    private final MainActivity act;
    private final String cmd;

    CmdTrigger(MainActivity a, String c) {
        this.act = a;
        this.cmd = c;
    }

    @Override
    public void run() {
        android.util.Log.i("botagent", "CMD: " + cmd);
        try {
            String out = act.container().run(
                    new String[]{"/bin/sh", "-c", cmd}, 60, act);
            android.util.Log.i("botagent", "CMD 结果: " + out);
        } catch (Throwable t) {
            android.util.Log.i("botagent", "CMD 失败: " + t);
        }
    }
}

class QqInstallTrigger implements Runnable {

    private final MainActivity act;

    QqInstallTrigger(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        android.util.Log.i("botagent", "REQ: 安装 QQ 到容器");
        new Thread(new ExtInstaller(act)).start();
    }
}

class NapTrigger implements Runnable {

    private final MainActivity act;

    NapTrigger(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        android.util.Log.i("botagent", "REQ: 安装 NapCat");
        new Thread(new NapCatInstaller(act)).start();
    }
}

class PrepTrigger implements Runnable {

    private final MainActivity act;

    PrepTrigger(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        android.util.Log.i("botagent", "PREP: 手动触发建容器");
        act.createContainer();
    }
}

class ConsoleOpener implements Runnable {

    private final MainActivity act;

    ConsoleOpener(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        act.openConsole();
    }
}

/** 打开外部链接：先试 app scheme，失败回退 web url。 */
class AppOpener implements Runnable {

    private final MainActivity act;
    private final String appUrl;
    private final String webUrl;

    AppOpener(MainActivity a, String appUrl, String webUrl) {
        this.act = a;
        this.appUrl = appUrl;
        this.webUrl = webUrl;
    }

    private void launch(String url) {
        android.content.Intent i = new android.content.Intent(
                android.content.Intent.ACTION_VIEW, android.net.Uri.parse(url));
        i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
        act.startActivity(i);
    }

    @Override
    public void run() {
        try {
            launch(appUrl);
        } catch (Exception e) {
            if (webUrl != null && webUrl.length() > 0) {
                try {
                    launch(webUrl);
                } catch (Exception ignored) {
                }
            }
        }
    }
}

/** 系统浏览器打开外部链接（openExternal 用）。 */
class ExternalLinkOpener implements Runnable {

    private final MainActivity act;
    private final String url;

    ExternalLinkOpener(MainActivity a, String u) {
        this.act = a;
        this.url = u;
    }

    @Override
    public void run() {
        try {
            android.content.Intent i = new android.content.Intent(
                    android.content.Intent.ACTION_VIEW, android.net.Uri.parse(url));
            i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            act.startActivity(i);
        } catch (Throwable ignored) {
        }
    }
}

/** 以 root 执行一条命令（有 root 才有用）。 */
class RootTask implements Runnable {

    private static final String[] SU_PATHS = {
            "/debug_ramdisk/su", "/system/bin/su", "/sbin/su", "/system/xbin/su", "su"
    };

    private final String cmd;

    RootTask(String cmd) {
        this.cmd = cmd;
    }

    @Override
    public void run() {
        for (String su : SU_PATHS) {
            try {
                Process p = Runtime.getRuntime().exec(new String[]{su, "-c", cmd});
                BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream()));
                BufferedReader e = new BufferedReader(new InputStreamReader(p.getErrorStream()));
                String line;
                while ((line = r.readLine()) != null) {
                }
                while ((line = e.readLine()) != null) {
                }
                if (p.waitFor() == 0) {
                    return;
                }
            } catch (Throwable ignored) {
            }
        }
    }
}

/** 延迟后重新加载。 */
class DelayReload implements Runnable {

    private final MainActivity act;

    DelayReload(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        act.reloadPage();
    }
}

/** 主线程 Toast。 */
class UiToast implements Runnable {

    private final MainActivity act;
    private final String text;

    UiToast(MainActivity a, String t) {
        this.act = a;
        this.text = t;
    }

    @Override
    public void run() {
        Toast.makeText(act, text, Toast.LENGTH_SHORT).show();
    }
}

/** 打开无障碍设置页。 */
class A11yOpener implements Runnable {

    private final MainActivity act;
    private final boolean detail;

    A11yOpener(MainActivity a, boolean detail) {
        this.act = a;
        this.detail = detail;
    }

    @Override
    public void run() {
        try {
            android.content.Intent i;
            if (detail) {
                i = new android.content.Intent(
                        android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS);
                i.putExtra(":settings:fragment_args_key",
                        "com.botagent/com.botagent.A11yService");
                i.putExtra(":settings:show_fragment_args", "");
            } else {
                i = new android.content.Intent(
                        android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS);
            }
            i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            act.startActivity(i);
        } catch (Exception e) {
            try {
                android.content.Intent i2 = new android.content.Intent(
                        android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS);
                i2.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                act.startActivity(i2);
            } catch (Exception ignored) {
            }
        }
    }
}

/** 在主线程里调 JS（webkit 只能在 UI 线程用）。 */
class UiEval implements Runnable {

    private final MainActivity act;
    private final String kind;
    private final String msg;

    UiEval(MainActivity a, String kind, String msg) {
        this.act = a;
        this.kind = kind;
        this.msg = msg;
    }

    @Override
    public void run() {
        try {
            String js;
            if ("rtlog".equals(kind)) {
                js = "window.rtLog && window.rtLog(" + jsStr(msg) + ")";
            } else if ("rtdone".equals(kind)) {
                js = "window.rtDone && window.rtDone(" + jsStr(msg) + ")";
            } else {
                js = "window.refreshAll && window.refreshAll()";
            }
            act.web.evaluateJavascript(js, null);
        } catch (Exception ignored) {
        }
    }

    private static String jsStr(String s) {
        if (s == null) {
            return "''";
        }
        StringBuilder b = new StringBuilder("'");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\' || c == '\'') {
                b.append('\\').append(c);
            } else if (c == '\n') {
                b.append("\\n");
            } else if (c == '\r') {
                b.append("");
            } else {
                b.append(c);
            }
        }
        return b.append("'").toString();
    }
}

/** 主线程打开 Termux。 */
class TermuxOpener implements Runnable {

    private final MainActivity act;

    TermuxOpener(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        act.openTermux();
    }
}

/** 主线程请求忽略电池优化。 */
class BatteryRequester implements Runnable {

    private final MainActivity act;

    BatteryRequester(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        act.requestBattery();
    }
}

/** 主线程打开系统设置页（自启动 / 应用详情）。 */
class SettingsOpener implements Runnable {

    private final MainActivity act;
    private final boolean autoStart;

    SettingsOpener(MainActivity a, boolean auto) {
        this.act = a;
        this.autoStart = auto;
    }

    @Override
    public void run() {
        if (autoStart) {
            act.openAutoStart();
        } else {
            act.openAppSettings();
        }
    }
}

/** 建容器（后台线程）。 */
class ContainerMaker implements Runnable {

    private final MainActivity act;

    ContainerMaker(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        act.uiLog("容器：开始创建");
        String err = act.container().create(act);
        if (err == null || err.length() == 0) {
            act.uiLog("容器：创建完成");
        } else {
            act.uiLog("容器：" + err);
        }
        act.uiRefresh();
    }
}

/** 在容器里跑一条命令。 */
class ContainerRunner implements Runnable {

    private final MainActivity act;
    private final String cmdline;

    ContainerRunner(MainActivity a, String cmd) {
        this.act = a;
        this.cmdline = cmd == null ? "" : cmd.trim();
    }

    @Override
    public void run() {
        if (cmdline.length() == 0) {
            act.uiLog("容器：命令为空");
            return;
        }
        act.uiLog("容器$ " + cmdline);
        act.container().run(new String[]{"/bin/sh", "-c", cmdline}, 300, act);
        act.uiRefresh();
    }
}

/** 主线程打开文件选择器（.fwpkg，SAF）。 */
class FrameworkPicker implements Runnable {

    private final MainActivity act;

    FrameworkPicker(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        act.pickFrameworkFile();
    }
}

/** 后台导入本地 .fwpkg：读包内 manifest 拿 id → 校验 → installFromFile。 */
class FrameworkImportJob implements Runnable {

    private final MainActivity act;
    private final String path;
    private final android.net.Uri uri;
    private final String tag;

    FrameworkImportJob(MainActivity a, String p) {
        this(a, p, "import");
    }

    FrameworkImportJob(MainActivity a, String p, String tag) {
        this.act = a;
        this.path = p;
        this.tag = tag == null || tag.length() == 0 ? "import" : tag;
        android.net.Uri u = null;
        if (p != null && p.startsWith("content://")) {
            try {
                u = android.net.Uri.parse(p);
            } catch (Throwable ignored) {
            }
        }
        this.uri = u;
    }

    FrameworkImportJob(MainActivity a, android.net.Uri u) {
        this(a, u, "import");
    }

    FrameworkImportJob(MainActivity a, android.net.Uri u, String tag) {
        this.act = a;
        this.path = null;
        this.uri = u;
        this.tag = tag == null || tag.length() == 0 ? "import" : tag;
    }

    private String prefix(String id) {
        return "FW[" + tag + ":" + id + "] ";
    }

    @Override
    public void run() {
        File pkg = null;
        boolean temp = false;
        try {
            if (uri != null) {
                pkg = new File(act.getCacheDir(),
                        "fw_import_" + System.currentTimeMillis() + ".fwpkg");
                temp = true;
                if (!copyUri(uri, pkg)) {
                    fail("?", "读不到选中的文件");
                    return;
                }
            } else {
                String p = path == null ? "" : path.trim();
                if (p.startsWith("file://")) {
                    try {
                        p = android.net.Uri.parse(p).getPath();
                    } catch (Throwable ignored) {
                    }
                }
                if (p.length() == 0) {
                    fail("?", "导入路径为空");
                    return;
                }
                if (p.startsWith("builtin:")) {
                    String bid = p.substring("builtin:".length()).trim();
                    if (!Frameworks.safeId(bid)) {
                        fail(bid.length() == 0 ? "?" : bid, "内置框架 id 非法");
                        return;
                    }
                    android.util.Log.i("botagent", prefix(bid) + "start builtin assets/" + bid);
                    act.uiLog(prefix(bid) + "开始安装内置包 " + bid);
                    String br = Frameworks.install(act, bid, act.container(), act);
                    android.util.Log.i("botagent", prefix(bid) + br);
                    act.uiLog(prefix(bid) + br);
                    act.uiRefresh();
                    return;
                }
                pkg = new File(p);
            }
            if (!pkg.isFile() || pkg.length() <= 0) {
                fail("?", "文件不存在或为空：" + pkg.getAbsolutePath());
                return;
            }

            org.json.JSONObject mf = Frameworks.packageManifest(pkg);
            String id = mf == null ? "" : mf.optString("id", "").trim();
            if (!Frameworks.safeId(id)) {
                fail(id.length() == 0 ? "?" : id,
                        "包内 manifest.json 缺失或 id 非法");
                return;
            }
            android.util.Log.i("botagent", prefix(id) + "start "
                    + pkg.getAbsolutePath() + " size=" + pkg.length());
            act.uiLog(prefix(id) + "开始安装 " + pkg.getName()
                    + "（" + (pkg.length() / 1048576) + " MB）");

            String r = Frameworks.installFromFile(act, id, pkg, act.container(), act);
            android.util.Log.i("botagent", prefix(id) + r);
            act.uiLog(prefix(id) + r);
            act.uiRefresh();
        } catch (Throwable t) {
            android.util.Log.i("botagent", prefix("?") + "导入异常 " + t);
            try {
                act.uiLog(prefix("?") + "导入异常 " + t);
            } catch (Throwable ignored) {
            }
        } finally {
            if (temp && pkg != null) {
                try {
                    pkg.delete();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private void fail(String id, String msg) {
        android.util.Log.i("botagent", prefix(id) + msg);
        try {
            act.uiLog(prefix(id) + msg);
        } catch (Throwable ignored) {
        }
    }

    private boolean copyUri(android.net.Uri u, File dst) {
        java.io.InputStream in = null;
        java.io.FileOutputStream out = null;
        try {
            in = act.getContentResolver().openInputStream(u);
            if (in == null) {
                return false;
            }
            out = new java.io.FileOutputStream(dst);
            byte[] b = new byte[65536];
            int n;
            long got = 0;
            while ((n = in.read(b)) > 0) {
                out.write(b, 0, n);
                got += n;
            }
            return got > 0;
        } catch (Throwable t) {
            android.util.Log.i("botagent", prefix("?") + "复制失败 " + t);
            return false;
        } finally {
            try {
                if (in != null) {
                    in.close();
                }
            } catch (Throwable ignored) {
            }
            try {
                if (out != null) {
                    out.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }
}

/** 主线程打开文件选择器。 */
class DebPicker implements Runnable {

    private final MainActivity act;

    DebPicker(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        act.pickDeb();
    }
}

/** 后台线程：把选中的文件拷进容器并安装。 */
class DebImporter implements Runnable {

    private final MainActivity act;
    private final android.net.Uri uri;

    DebImporter(MainActivity a, android.net.Uri u) {
        this.act = a;
        this.uri = u;
    }

    @Override
    public void run() {
        try {
            String name = "package.deb";
            try {
                String seg = uri.getLastPathSegment();
                if (seg != null && seg.endsWith(".deb")) {
                    name = seg.substring(seg.lastIndexOf('/') + 1);
                }
            } catch (Exception ignored) {
            }
            act.uiLog("容器：导入 " + name);
            java.io.InputStream in = act.getContentResolver().openInputStream(uri);
            if (in == null) {
                act.uiLog("容器：读不到这个文件");
                return;
            }
            String guest = act.container().importFile(in, name, act);
            if (guest == null) {
                return;
            }
            act.uiLog("容器：开始安装（可能要一两分钟）");
            act.container().installDeb(guest, act);
            act.uiLog("容器：安装流程结束");
            act.uiRefresh();
        } catch (Exception e) {
            act.uiLog("容器：导入失败 " + e);
        }
    }
}

/** 主线程打开文件选择器（扩展包）。 */
class ExtPicker implements Runnable {

    private final MainActivity act;

    ExtPicker(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        act.extImport();
    }
}

/** 导入扩展包：把用户选的文件放进扩展目录。 */
class ExtImporter implements Runnable {

    private final MainActivity act;
    private final android.net.Uri uri;

    ExtImporter(MainActivity a, android.net.Uri u) {
        this.act = a;
        this.uri = u;
    }

    @Override
    public void run() {
        try {
            Extension e = act.qqExt();
            e.dir().mkdirs();
            e.writeScripts();
            String name = act.displayNameOf(uri);
            if (name == null || name.length() == 0) {
                name = "payload.deb";
            }
            String low = name.toLowerCase();
            if (!(low.endsWith(".deb") || low.endsWith(".zip") || low.endsWith(".tar.gz"))) {
                name = name + ".deb";       // 选择器常把后缀吃掉，这里补回来
            }
            act.uiLog("扩展：导入 " + name);
            java.io.InputStream in = act.getContentResolver().openInputStream(uri);
            if (in == null) {
                act.uiLog("扩展：读不到文件");
                return;
            }
            java.io.File dst = new java.io.File(e.dir(), name);
            java.io.FileOutputStream out = new java.io.FileOutputStream(dst);
            byte[] b = new byte[1 << 16];
            int n;
            long got = 0;
            while ((n = in.read(b)) > 0) {
                out.write(b, 0, n);
                got += n;
            }
            in.close();
            out.close();
            act.uiLog("扩展：已放进扩展目录（" + (got / 1048576) + " MB）");
            act.uiRefresh();
        } catch (Exception ex) {
            act.uiLog("扩展：导入失败 " + ex);
        }
    }
}

/** 在容器里装扩展。 */
class QQDownloader implements Runnable {

    private static final String[] URLS = {
        "https://dldir1v6.qq.com/qqfile/qq/QQNT/Linux/QQ_3.2.20_251023_arm64_01.deb",
        "https://dldir1.qq.com/qqfile/qq/QQNT/94704804/linuxqq_3.2.23-44343_arm64.deb",
        "https://dldir1.qq.com/qqfile/qq/QQNT/ad5b5393/linuxqq_3.1.2-13107_arm64.deb"
    };

    private final MainActivity act;

    QQDownloader(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            Extension e = act.qqExt();
            e.dir().mkdirs();
            java.io.File old = e.payload();
            if (old != null && old.length() > 80L * 1024 * 1024) {
                act.uiLog("QQ：已有安装包 " + (old.length() / 1048576) + " MB，直接安装");
                new Thread(new ExtInstaller(act)).start();
                return;
            }

            java.io.File dst = new java.io.File(e.dir(), "QQ_linux_arm64.deb");
            for (int i = 0; i < URLS.length; i++) {
                act.uiLog("QQ：下载镜像 " + (i + 1) + "/" + URLS.length);
                boolean ok = download(URLS[i], dst);
                if (ok && dst.length() > 80L * 1024 * 1024) {
                    act.uiLog("QQ：下载完成 " + (dst.length() / 1048576) + " MB，开始安装");
                    new Thread(new ExtInstaller(act)).start();
                    return;
                }
                dst.delete();
            }
            act.uiLog("QQ：三个地址都失败。可以在电脑下好 .deb，用「本地导入」放进来");
        } catch (Throwable t) {
            act.uiLog("QQ：下载出错 " + t);
        }
    }

    private boolean download(String url, java.io.File dst) {
        java.io.File tmp = new java.io.File(dst.getAbsolutePath() + ".part");
        java.io.InputStream in = null;
        java.io.FileOutputStream out = null;
        try {
            java.net.HttpURLConnection c = (java.net.HttpURLConnection) new java.net.URL(url).openConnection();
            c.setConnectTimeout(15000);
            c.setReadTimeout(30000);
            c.setInstanceFollowRedirects(true);
            c.setRequestProperty("User-Agent", "Mozilla/5.0");
            int code = c.getResponseCode();
            if (code != 200) {
                act.uiLog("QQ：HTTP " + code);
                return false;
            }
            long total = c.getContentLength();
            in = c.getInputStream();
            out = new java.io.FileOutputStream(tmp);
            byte[] b = new byte[1 << 16];
            long got = 0;
            long lastLog = 0;
            int n;
            while ((n = in.read(b)) > 0) {
                out.write(b, 0, n);
                got += n;
                if (got - lastLog > 5L * 1024 * 1024) {
                    lastLog = got;
                    act.uiLog("QQ：已下载 " + (got / 1048576) + " / "
                            + (total > 0 ? (total / 1048576) : 0) + " MB");
                }
            }
            out.close();
            out = null;
            in.close();
            in = null;
            if (tmp.renameTo(dst)) {
                return true;
            }
            return false;
        } catch (Throwable t) {
            act.uiLog("QQ：下载失败 " + t);
            return false;
        } finally {
            try { if (out != null) out.close(); } catch (Exception ignored) {}
            try { if (in != null) in.close(); } catch (Exception ignored) {}
            if (!dst.exists()) {
                try { tmp.delete(); } catch (Exception ignored) {}
            }
        }
    }
}

class ExtInstaller implements Runnable {

    private final MainActivity act;

    ExtInstaller(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        Extension e = act.qqExt();
        e.writeScripts();
        java.io.File p = e.payload();
        if (p == null) {
            act.uiLog("扩展：还没放安装包（点「导入安装包」）");
            return;
        }
        Container c = act.container();
        if (!c.ready()) {
            act.uiLog("扩展：先建容器");
            return;
        }
        act.uiLog("扩展：放入安装包…");
        c.push(p, "payload.deb", act);
        act.uiLog("扩展：开始安装（第一次会比较久）");
        c.run(new String[]{"/bin/sh", "-c",
                "mkdir -p /tmp/ext && cp -f "
                        + "/tmp/payload.deb /tmp/ext/payload.deb 2>/dev/null || true"}, 120, null);
        c.push(e.dir() != null ? new java.io.File(e.dir(), "install.sh") : null,
                "ext-install.sh", null);
        String out = c.run(new String[]{"/bin/sh", "/tmp/ext-install.sh"}, 1800, act);
        boolean ok = out != null && out.contains("QQ_DIR_OK");
        e.markInstalled(ok);
        if (!ok && out != null) {
            String brief = out.replace('\n', ' ');
            if (brief.length() > 300) {
                brief = brief.substring(0, 300);
            }
            act.uiLog("扩展：结果 -> " + brief);
        }
        act.uiLog(ok ? "扩展：安装完成" : "扩展：安装可能没成功，看上面日志");
        act.uiRefresh();
    }
}

/** 启动/停止/状态。 */
class ExtRunner implements Runnable {

    private final MainActivity act;
    private final String what;

    ExtRunner(MainActivity a, String what) {
        this.act = a;
        this.what = what;
    }

    @Override
    public void run() {
        Extension e = act.qqExt();
        Container c = act.container();
        if (!c.ready()) {
            act.uiLog("扩展：先建容器");
            return;
        }
        try {
            java.io.File script = new java.io.File(e.dir(), what + ".sh");
            c.push(script, "ext-" + what + ".sh", null);
            act.uiLog("扩展：" + what);
            c.run(new String[]{"/bin/sh", "/tmp/ext-" + what + ".sh"}, 300, act);
            act.uiRefresh();
        } catch (Exception ex) {
            act.uiLog("扩展：" + what + " 失败 " + ex);
        }
    }
}

/** 下载 NapCat 官方包（校验 sha256）装进容器。 */
class NapCatInstaller implements Runnable {

    private static String trimErr(String msg) {
        if (msg == null) {
            return "";
        }
        String one = msg.replace('\n', ' ');
        return one.length() > 90 ? one.substring(0, 90) : one;
    }

    private final MainActivity act;

    NapCatInstaller(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            Container c = act.container();
            if (!c.ready()) {
                act.uiLog("NapCat：先建容器（⑥）");
                return;
            }
            Extension e = act.qqExt();
            e.dir().mkdirs();
            e.writeScripts();

            java.io.File zip = new java.io.File(act.getCacheDir(), "napcat.zip");
            // ① 先用 App 里自带的官方包（离线可用，最快）
            if (!zip.exists() || zip.length() < 30 * 1024 * 1024
                    || !Extension.NAPCAT_SHA256.equalsIgnoreCase(sha256(zip))) {
                try {
                    act.uiLog("NapCat：使用 App 内置的官方包 " + Extension.NAPCAT_VER);
                    java.io.InputStream in = act.getAssets().open("napcat/NapCat.Shell.zip");
                    java.io.FileOutputStream out = new java.io.FileOutputStream(zip);
                    byte[] b = new byte[1 << 16];
                    int n;
                    long got = 0;
                    while ((n = in.read(b)) > 0) {
                        out.write(b, 0, n);
                        got += n;
                    }
                    in.close();
                    out.close();
                    act.uiLog("NapCat：内置包已解出 " + (got / 1048576) + " MB");
                } catch (Exception ex0) {
                    act.uiLog("NapCat：内置包不可用（" + ex0 + "）");
                }
            }
            boolean need = true;
            if (zip.exists() && zip.length() > 30 * 1024 * 1024) {
                String h = sha256(zip);
                if (Extension.NAPCAT_SHA256.equalsIgnoreCase(h)) {
                    need = false;
                    act.uiLog("NapCat：本地已有校验通过的包");
                }
            }
            if (need) {
                act.uiLog("NapCat：下载官方包 " + Extension.NAPCAT_VER + "（约 34 MB）");
                // 直连优先，失败再走加速镜像。无论哪条路，最后都按官方 sha256 校验。
                String[] tries = {
                        Extension.NAPCAT_URL,
                        "https://ghfast.top/" + Extension.NAPCAT_URL,
                        "https://gh-proxy.com/" + Extension.NAPCAT_URL,
                        "https://ghproxy.net/" + Extension.NAPCAT_URL,
                };
                boolean got = false;
                for (int i = 0; i < tries.length && !got; i++) {
                    String label = i == 0 ? "官方直连" : "镜像 " + i;
                    act.uiLog("NapCat：尝试" + label);
                    String err = download(tries[i], zip, act);
                    if (err != null) {
                        act.uiLog("NapCat：" + label + " 失败（" + trimErr(err) + "）");
                        zip.delete();
                        continue;
                    }
                    String h = sha256(zip);
                    if (!Extension.NAPCAT_SHA256.equalsIgnoreCase(h)) {
                        act.uiLog("NapCat：" + label + " 校验不通过，已丢弃");
                        zip.delete();
                        continue;
                    }
                    act.uiLog("NapCat：" + label + " 下载并校验通过");
                    got = true;
                }
                if (!got) {
                    act.uiLog("NapCat：所有下载方式都失败了。"
                            + "可以在电脑上下好 NapCat.Shell.zip，用「导入 NapCat 包」放进来。");
                    return;
                }
            }
            // 直接在 App 这边解压到容器目录（不依赖容器里的 unzip）
            java.io.File dest = new java.io.File(c.dir(), "opt/napcat");
            dest.mkdirs();
            int files = unzipTo(zip, dest);
            act.uiLog("NapCat：已解出 " + files + " 个文件到容器");

            c.push(new java.io.File(e.dir(), "napcat-install.sh"), "napcat-install.sh", null);
            act.uiLog("NapCat：开始装运行环境");
            String out = c.run(new String[]{"/bin/sh", "/tmp/napcat-install.sh"}, 900, act);
            // 判定不看日志文本（会被截断），直接查文件真的到位没有
            String chk = c.run(new String[]{"/bin/sh", "-c",
                    "test -d /opt/QQ/resources/app/napcat && "
                    + "test -f /opt/QQ/resources/app/loadNapCat.cjs && "
                    + "grep -q loadNapCat /opt/QQ/resources/app/package.json "
                    + "&& echo NAP_INSTALLED || echo NAP_MISSING"}, 60, act);
            boolean ok = chk != null && chk.contains("NAP_INSTALLED");
            act.uiLog(ok ? "NapCat：安装完成，可以点「启动协议端」" 
                         : "NapCat：没装好，看上面日志");
            act.uiRefresh();
        } catch (Throwable t) {
            act.uiLog("NapCat：出错 " + t);
        }
    }

    /** 把 zip 解到指定目录（Java 自带解压，容器里不需要 unzip）。 */
    private static int unzipTo(java.io.File zip, java.io.File dest) throws Exception {
        int n = 0;
        java.util.zip.ZipInputStream zis =
                new java.util.zip.ZipInputStream(
                        new java.io.BufferedInputStream(new java.io.FileInputStream(zip), 1 << 16));
        byte[] buf = new byte[1 << 16];
        String rootPath = dest.getCanonicalPath();
        java.util.zip.ZipEntry en;
        while ((en = zis.getNextEntry()) != null) {
            String name = en.getName();
            if (name == null || name.length() == 0 || name.endsWith("/")) {
                continue;
            }
            java.io.File f = new java.io.File(dest, name);
            if (!f.getCanonicalPath().startsWith(rootPath)) {
                continue;
            }
            java.io.File parent = f.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            java.io.FileOutputStream out = new java.io.FileOutputStream(f);
            int r;
            while ((r = zis.read(buf)) > 0) {
                out.write(buf, 0, r);
            }
            out.close();
            f.setExecutable(true, false);
            n++;
        }
        zis.close();
        return n;
    }

    private static String sha256(java.io.File f) {
        try {
            java.security.MessageDigest md = java.security.MessageDigest.getInstance("SHA-256");
            java.io.FileInputStream in = new java.io.FileInputStream(f);
            byte[] b = new byte[1 << 16];
            int n;
            while ((n = in.read(b)) > 0) {
                md.update(b, 0, n);
            }
            in.close();
            StringBuilder sb = new StringBuilder();
            for (byte x : md.digest()) {
                sb.append(String.format("%02x", x));
            }
            return sb.toString();
        } catch (Exception e) {
            return "";
        }
    }

    private String download(String url, java.io.File dst, MainActivity ui) {
        java.net.HttpURLConnection conn = null;
        try {
            conn = (java.net.HttpURLConnection) new java.net.URL(url).openConnection();
            conn.setConnectTimeout(20000);
            conn.setReadTimeout(60000);
            conn.setInstanceFollowRedirects(true);
            conn.setRequestProperty("User-Agent", "Botagent");
            int code = conn.getResponseCode();
            if (code != 200) {
                return "下载失败 HTTP " + code;
            }
            long total = conn.getContentLengthLong();
            java.io.InputStream in = conn.getInputStream();
            java.io.FileOutputStream out = new java.io.FileOutputStream(dst);
            byte[] b = new byte[1 << 16];
            int n;
            long got = 0;
            long last = 0;
            while ((n = in.read(b)) > 0) {
                out.write(b, 0, n);
                got += n;
                long now = System.currentTimeMillis();
                if (ui != null && now - last > 2000) {
                    last = now;
                    ui.uiLog("NapCat 下载 " + (got / 1048576) + " / " + (total / 1048576) + " MB");
                }
            }
            in.close();
            out.close();
            return null;
        } catch (Exception e) {
            return "下载失败：" + e;
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }
}

/** 跑扩展目录里的任意脚本（NapCat 用）。 */
class ExtRunner2 implements Runnable {

    private final MainActivity act;
    private final String script;

    private final int timeoutSec;

    ExtRunner2(MainActivity a, String script) {
        this(a, script, 600);
    }

    ExtRunner2(MainActivity a, String script, int timeout) {
        this.act = a;
        this.script = script;
        this.timeoutSec = timeout;
    }

    @Override
    public void run() {
        try {
            android.util.Log.i("botagent", "ExtRunner2 run script=" + script);
            Extension e = act.qqExt();
            e.writeScripts();
            android.util.Log.i("botagent", "writeScripts done, dir=" + e.dir());
            Container c = act.container();
            if (!c.ready()) {
                act.uiLog("先建容器");
                return;
            }
            c.push(new java.io.File(e.dir(), script + ".sh"), "run-" + script + ".sh", null);
            act.uiLog("执行 " + script);
            c.run(new String[]{"/bin/sh", "/tmp/run-" + script + ".sh"}, timeoutSec, act);
            act.uiRefresh();
        } catch (Exception ex) {
            act.uiLog(script + " 失败：" + ex);
        }
    }
}

/** 原生导航：上一步。 */
class NavPrev implements android.view.View.OnClickListener {

    private final MainActivity act;

    NavPrev(MainActivity a) {
        this.act = a;
    }

    @Override
    public void onClick(android.view.View v) {
        try {
            act.web.evaluateJavascript("window.wzPrev && window.wzPrev()", null);
        } catch (Throwable ignored) {
        }
    }
}

/** 原生导航：下一步。 */
class NavNext implements android.view.View.OnClickListener {

    private final MainActivity act;

    NavNext(MainActivity a) {
        this.act = a;
    }

    @Override
    public void onClick(android.view.View v) {
        try {
            act.web.evaluateJavascript("window.wzNext && window.wzNext()", null);
        } catch (Throwable ignored) {
        }
    }
}

/** 同步导航状态（在主线程）。 */
class NavSync implements Runnable {

    private final MainActivity act;
    private final int step;
    private final int total;

    NavSync(MainActivity a, int s, int t) {
        this.act = a;
        this.step = s;
        this.total = t;
    }

    @Override
    public void run() {
        if (act.navBar == null) {
            return;
        }
        boolean done = step > total;
        act.navBar.setVisibility(android.view.View.VISIBLE);
        act.prevBtn.setVisibility(step <= 1 ? android.view.View.GONE : android.view.View.VISIBLE);
        act.nextBtn.setText(done ? "进入控制台" : (step >= total ? "完成" : "下一步"));
    }
}

/** 显示/隐藏导航条（在主线程）。 */
class NavToggle implements Runnable {

    private final MainActivity act;
    private final boolean on;

    NavToggle(MainActivity a, boolean on) {
        this.act = a;
        this.on = on;
    }

    @Override
    public void run() {
        if (act.navBar != null) {
            act.navBar.setVisibility(on ? android.view.View.VISIBLE : android.view.View.GONE);
        }
    }
}

/** 从控制台回到向导页。 */
class SetupOpener implements Runnable {

    private final MainActivity act;

    SetupOpener(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        act.backToSetup();
    }
}

/** 一键启动：先起协议端，等 6099 起来，再起机器人，等控制台端口起来。 */
class StartAllTask implements Runnable {

    private final MainActivity act;

    StartAllTask(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            if (!act.container().ready()) {
                act.uiLog("一键启动：还没有容器，先去第 3 步创建");
                return;
            }
            if (!ProtocolHeal.ready(act)) {
                act.uiLog("① 启动协议端（QQ + NapCat）…");
                act.uiLog("   " + RunnerKit.start(act, act));
                for (int i = 0; i < 36; i++) {
                    Thread.sleep(2500);
                    if (ProtocolHeal.ready(act)) {
                        act.uiLog("   协议端就绪（3001 + 6099）");
                        break;
                    }
                }
                if (!ProtocolHeal.ready(act)) {
                    act.uiLog("   协议端没起来：看第 3 步日志；可能是 QQ 包没导入");
                    return;
                }
            } else {
                act.uiLog("① 协议端已在运行（3001 + 6099）");
            }

            if (!BotService.running) {
                act.uiLog("② 启动机器人…");
                act.startRuntime(false);
                for (int i = 0; i < 30; i++) {
                    Thread.sleep(2000);
                    int p = RuntimeManager.port > 0 ? RuntimeManager.port : 8080;
                    if (MainActivity.portOpen(p, 400)) {
                        act.uiLog("   控制台就绪（" + p + "）");
                        break;
                    }
                }
            } else {
                act.uiLog("② 机器人已在运行");
            }

            boolean ok = MainActivity.portOpen(RuntimeManager.port > 0
                    ? RuntimeManager.port : 8080, 500);
            act.runOnUiThread(new StartAllDone(act, ok));
        } catch (Throwable t) {
            act.uiLog("一键启动出错：" + t);
        }
    }
}

/** 一键启动结束后回到 UI 线程提示。 */
class StartAllDone implements Runnable {

    private final MainActivity act;
    private final boolean ok;

    StartAllDone(MainActivity a, boolean ok) {
        this.act = a;
        this.ok = ok;
    }

    @Override
    public void run() {
        android.widget.Toast.makeText(act,
                ok ? "都起来了，去「进入控制台」" : "有东西没起来，点「自检」看看",
                android.widget.Toast.LENGTH_LONG).show();
        try {
            act.web.evaluateJavascript(
                    "window.refreshAll && window.refreshAll()", null);
        } catch (Throwable ignored) {
        }
    }
}

/** 离线装依赖：/sdcard/botagent-deps → 容器 /tmp/deps → dpkg -i */
class OfflineDepsTask implements Runnable {

    private final MainActivity act;

    OfflineDepsTask(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            java.io.File dir = new java.io.File("/sdcard/botagent-deps");
            if (!dir.isDirectory()) {
                act.uiLog("没找到 /sdcard/botagent-deps（先把这个文件夹拷进手机）");
                return;
            }
            java.io.File[] debs = dir.listFiles();
            int n = 0;
            if (debs != null) {
                for (java.io.File f : debs) {
                    if (f.isFile() && f.getName().endsWith(".deb")) {
                        n++;
                    }
                }
            }
            if (n == 0) {
                act.uiLog("/sdcard/botagent-deps 里没有 .deb");
                return;
            }
            act.uiLog("离线依赖：发现 " + n + " 个 deb，开始传进容器…");

            Container c = act.container();
            c.run(new String[]{"/bin/sh", "-c", "mkdir -p /tmp/deps"}, 60, null);

            int pushed = 0;
            for (java.io.File f : debs) {
                if (!f.isFile() || !f.getName().endsWith(".deb")) {
                    continue;
                }
                c.push(f, "deps/" + f.getName(), act);
                pushed++;
                if (pushed % 20 == 0) {
                    act.uiLog("  已传 " + pushed + "/" + n);
                }
            }
            act.uiLog("  传输完成：" + pushed + " 个");

            act.uiLog("开始 dpkg 安装（离线，不联网）…");
            c.run(new String[]{"/bin/sh", "/tmp/offline-deps.sh"}, 1800, act);
            act.uiLog("离线依赖安装结束，看上面结果");
        } catch (Throwable t) {
            act.uiLog("离线装依赖出错：" + t);
        }
    }
}

/** 用 su 在宿主机侧起 proot 跑 NapCat：Android 11 上只有 root 身份下
 *  Electron 才不会被 SIGTRAP 打死（app uid 下必崩）。 */
class RootNapcatTask implements Runnable {

    private final MainActivity act;

    RootNapcatTask(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            String su = act.findSu();
            if (su == null) {
                act.uiLog("没有 su，回退到普通方式");
                new Thread(new ExtRunner2(act, "napcat-run", 0)).start();
                return;
            }
            Extension e = act.qqExt();
            e.writeScripts();
            act.container().push(new java.io.File(e.dir(), "napcat-run.sh"),
                    "run-napcat-run.sh", null);

            String files = act.getFilesDir().getAbsolutePath();
            String rt = files + "/rt";
            String cmd = "pkill -9 -x qq; pkill -9 -x exe; pkill -9 Xvfb; "
                    + "pkill -9 -f /opt/QQ; sleep 3; mkdir -p " + files + "/ubuntu/dev/shm"
                    + " /tmp/.X11-unix; chmod 1777 " + files + "/ubuntu/dev/shm"
                    + " /tmp/.X11-unix 2>/dev/null; cd " + files
                    + " && PROOT_TMP_DIR=" + act.getCacheDir().getAbsolutePath()
                    + " PROOT_LOADER=" + rt + "/usr/libexec/proot/loader"
                    + " PROOT_NO_SECCOMP=1"
                    + " LD_LIBRARY_PATH=" + rt + "/usr/lib"
                    + " " + rt + "/usr/bin/proot --kill-on-exit --link2symlink"
                    + " -r " + files + "/ubuntu -w / -0"
                    + " -b /dev -b /proc -b /sys"
                    + " -b " + files + "/ubuntu/dev/shm:/dev/shm"
                    // 容器里要能读到相册图库，否则图片发送会 ENOENT
                    + " -b /storage/emulated/0:/sdcard"
                    // procfs 里同一路径可能是 /data/data 或 /data/user/0，两种都绑上
                    + " -b " + files + ":" + files
                    + " -b " + files.replace("/data/data/", "/data/user/0/") + ":"
                    + files.replace("/data/data/", "/data/user/0/")
                    + " /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root TMPDIR=/tmp"
                    + " /bin/sh /tmp/run-napcat-run.sh";

            String shell = su + " -c " + q(cmd);
            android.util.Log.i("botagent", "root napcat start");
            act.uiLog("以 root 身份启动协议端…");

            Process p = Runtime.getRuntime().exec(new String[]{"sh", "-c", shell});
            java.io.BufferedReader r = new java.io.BufferedReader(
                    new java.io.InputStreamReader(p.getInputStream()));
            String line;
            while ((line = r.readLine()) != null) {
                act.uiLog(line);
                android.util.Log.i("botagent", "[nap] " + line);
            }
            p.waitFor();
            act.uiLog("协议端已退出");
        } catch (Throwable t) {
            act.uiLog("root 启动失败：" + t);
        }
    }

    private static String q(String s) {
        return "'" + s.replace("'", "'\\''") + "'";
    }
}

/** 后台线程调外部运行器启动协议端（Bridge.runnerStart 是同步版）。 */
class RunnerStartTask implements Runnable {

    private final MainActivity act;

    RunnerStartTask(MainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        try {
            String r = RunnerKit.start(act, act);
            android.util.Log.i("botagent", "RunnerStartTask -> " + r);
            act.uiLog("协议端：" + r);
            act.uiRefresh();
        } catch (Throwable t) {
            android.util.Log.i("botagent", "RunnerStartTask 失败 " + t);
            act.uiLog("协议端启动失败：" + t);
        }
    }
}

/**
 * 外部运行器：把容器里的 QQ/NapCat 从 App 进程里挪出去。
 *
 * 三种模式（自动降级）：
 *   root    —— su -c 拉 /data/data/<pkg>/files/runner.sh，进程属 root，App 死了也活
 *   shizuku —— 用 /data/local/tmp/rish 拿 shell(uid 2000) 执行 /data/local/tmp/runner.sh
 *   app     —— 回退现有做法（proot 是 App 的子进程）
 *
 * 约定：script 写 App 私有 files/runner.sh；shizuku 模式再拷一份到 /data/local/tmp。
 * 所有方法都自己 try/catch，不往外抛。
 */
class RunnerKit {

    static final String TAG = "botagent";
    static final String PID_FILE = "/data/local/tmp/.arkstar_runner.pid";
    static final String TMP_SCRIPT = "/data/local/tmp/runner.sh";
    static final String LOG_PATH = "/sdcard/arkstar/runner.log";
    static final String RISH = "/data/local/tmp/rish";

    private static volatile String modeCache = null;
    private static volatile long modeAt = 0L;

    private RunnerKit() {
    }

    // ---------- 模式判定 ----------

    static String detectMode(android.content.Context ctx) {
        String cached = modeCache;
        if (cached != null && System.currentTimeMillis() - modeAt < 30000L) {
            return cached;
        }
        String mode = "app";
        String su = null;
        try {
            su = suPath();
            if (su != null) {
                String out = exec(su + " -c id", 8000);
                android.util.Log.i(TAG, "runner mode probe: su=" + su
                        + " id=" + oneLine(out));
                if (out != null && out.indexOf("uid=0") >= 0) {
                    mode = "root";
                }
            } else {
                android.util.Log.i(TAG, "runner mode probe: 没有 su");
            }
        } catch (Throwable t) {
            android.util.Log.i(TAG, "runner mode probe 失败 " + t);
        }
        if (!"root".equals(mode)) {
            try {
                if (shizukuAvailable(su == null)) {
                    mode = "shizuku";
                }
            } catch (Throwable t) {
                android.util.Log.i(TAG, "runner shizuku 探测失败 " + t);
            }
        }
        modeCache = mode;
        modeAt = System.currentTimeMillis();
        android.util.Log.i(TAG, "runner mode=" + mode);
        return mode;
    }

    private static String suPath() {
        try {
            String su = MainActivity.findSu();
            if (su != null && su.trim().length() > 0) {
                return su.trim();
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    private static boolean shizukuAvailable(boolean noSu) {
        try {
            String out = exec("pm list packages", 6000);
            if (out != null && out.indexOf("moe.shizuku") >= 0) {
                android.util.Log.i(TAG, "runner: 检测到 Shizuku 已安装");
                return true;
            }
        } catch (Throwable ignored) {
        }
        try {
            if (noSu && new java.io.File(RISH).exists()) {
                android.util.Log.i(TAG, "runner: 没有 su，但 /data/local/tmp/rish 存在");
                return true;
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    // ---------- 脚本 / 容器准备 ----------

    /** 把 assets/runner.sh 释放到 App 私有 files/runner.sh（root 能读，shizuku 读不了）。 */
    static String ensureScript(android.content.Context ctx) {
        try {
            java.io.InputStream in = ctx.getAssets().open("runner.sh");
            byte[] data = readAll(in);
            in.close();
            java.io.File f = new java.io.File(ctx.getFilesDir(), "runner.sh");
            boolean same = f.exists() && f.length() == data.length;
            if (!same) {
                java.io.FileOutputStream o = new java.io.FileOutputStream(f);
                o.write(data);
                o.flush();
                o.close();
                f.setReadable(true, false);
            }
            android.util.Log.i(TAG, "runner script: " + f.getAbsolutePath()
                    + " len=" + f.length());
            return f.getAbsolutePath();
        } catch (Throwable t) {
            android.util.Log.i(TAG, "runner script 释放失败 " + t);
            return null;
        }
    }

    /** 再放一份到 /sdcard/arkstar/（shell 身份能读，供 shizuku 复制用）。 */
    private static String sharedScript(android.content.Context ctx) {
        try {
            java.io.File d = new java.io.File("/sdcard/arkstar");
            d.mkdirs();
            java.io.File src = new java.io.File(ctx.getFilesDir(), "runner.sh");
            if (!src.exists()) {
                return null;
            }
            java.io.File dst = new java.io.File(d, "runner.sh");
            if (!dst.exists() || dst.length() != src.length()) {
                java.io.FileInputStream in = new java.io.FileInputStream(src);
                java.io.FileOutputStream out = new java.io.FileOutputStream(dst);
                copy(in, out);
                in.close();
                out.close();
                dst.setReadable(true, false);
            }
            return dst.exists() ? dst.getAbsolutePath() : null;
        } catch (Throwable t) {
            android.util.Log.i(TAG, "runner 共享脚本失败 " + t);
            return null;
        }
    }

    /** shizuku 模式：把脚本放到 /data/local/tmp（shell 才有写权限）。 */
    static boolean ensureTmpScript(android.content.Context ctx) {
        try {
            java.io.File tmp = new java.io.File(TMP_SCRIPT);
            if (tmp.exists() && tmp.length() > 0) {
                return true;
            }
        } catch (Throwable ignored) {
        }
        String rish = rishPath();
        if (rish == null) {
            return false;
        }
        String local = ensureScript(ctx);
        String shared = sharedScript(ctx);
        String[] cands = new String[]{shared, local};
        for (int i = 0; i < cands.length; i++) {
            if (cands[i] == null) {
                continue;
            }
            String cmd = "cp " + cands[i] + " " + TMP_SCRIPT + " && chmod 755 " + TMP_SCRIPT;
            String out = exec(rish + " -c " + q(cmd), 12000);
            android.util.Log.i(TAG, "shizuku cp " + cands[i] + " -> " + oneLine(out));
            try {
                if (new java.io.File(TMP_SCRIPT).exists()) {
                    return true;
                }
            } catch (Throwable ignored) {
            }
        }
        return false;
    }

    /** 把 napcat-run.sh 放进容器 /tmp（外部 proot 要跑它）。 */
    static boolean prepareContainer(android.content.Context ctx, MainActivity ui) {
        try {
            Extension e = new Extension(ctx, Extension.QQ_ID, "QQ 协议端", "用户自备安装包");
            e.writeScripts();
            java.io.File src = new java.io.File(e.dir(), "napcat-run.sh");
            if (!src.exists()) {
                android.util.Log.i(TAG, "runner: napcat-run.sh 不存在 " + src);
                return false;
            }
            Container c = new Container(ctx);
            java.io.File dst = new java.io.File(c.dir(), "tmp/run-napcat-run.sh");
            java.io.File parent = dst.getParentFile();
            if (parent != null) {
                parent.mkdirs();
            }
            java.io.FileInputStream in = new java.io.FileInputStream(src);
            java.io.FileOutputStream out = new java.io.FileOutputStream(dst);
            copy(in, out);
            in.close();
            out.close();
            dst.setReadable(true, false);
            android.util.Log.i(TAG, "runner: 放入容器 " + dst.getAbsolutePath()
                    + " len=" + dst.length());
            return true;
        } catch (Throwable t) {
            android.util.Log.i(TAG, "runner prepareContainer 失败 " + t);
            return false;
        }
    }

    // ---------- 对外三件事 ----------

    static String statusJson(android.content.Context ctx) {
        String mode = "app";
        boolean script = false;
        boolean running = false;
        int pid = 0;
        try {
            mode = detectMode(ctx);
            script = scriptExists(ctx);
            String line = statusLine(ctx, mode);
            android.util.Log.i(TAG, "runner status line=" + oneLine(line));
            String t = line == null ? "" : line.trim();
            String[] parts = t.split("\\s+");
            if (parts.length >= 1 && "running".equals(parts[0])) {
                running = true;
                if (parts.length >= 2) {
                    pid = toInt(parts[1]);
                }
            }
        } catch (Throwable t) {
            android.util.Log.i(TAG, "runner statusJson 失败 " + t);
        }
        StringBuilder sb = new StringBuilder();
        sb.append("{\"mode\":\"").append(mode).append("\"")
                .append(",\"script\":").append(script)
                .append(",\"running\":").append(running)
                .append(",\"pid\":").append(pid)
                .append(",\"log\":\"").append(LOG_PATH).append("\"}");
        String out = sb.toString();
        android.util.Log.i(TAG, "runnerStatus " + out);
        return out;
    }

    static String start(android.content.Context ctx, MainActivity ui) {
        try {
            String mode = detectMode(ctx);
            android.util.Log.i(TAG, "runnerStart mode=" + mode);
            if ("app".equals(mode)) {
                return fallback(ui, "无 root / Shizuku，回退 App 内启动");
            }
            String script = ensureScript(ctx);
            if (script == null) {
                return fallback(ui, "脚本释放失败，回退 App 内启动");
            }
            prepareContainer(ctx, ui);
            String home = ctx.getFilesDir().getAbsolutePath();

            if ("root".equals(mode)) {
                String su = suPath();
                if (su == null) {
                    return fallback(ui, "su 不见了，回退 App 内启动");
                }
                String cmd = "sh " + script + " start " + home;
                String out = exec(su + " -c " + q(cmd), 30000);
                android.util.Log.i(TAG, "root start out=" + oneLine(out));
                if (isRunning(ctx, mode)) {
                    return "已用 root 启动（" + tail(out) + "）";
                }
                return fallback(ui, "root 启动没成功（" + tail(out) + "），回退 App 内启动");
            }

            // shizuku
            String rish = rishPath();
            if (rish == null) {
                return fallback(ui, "Shizuku 已安装但 /data/local/tmp/rish 不存在，"
                        + "拿不到 shell，回退 App 内启动");
            }
            if (!ensureTmpScript(ctx)) {
                return fallback(ui, "Shizuku 无法写 /data/local/tmp，回退 App 内启动");
            }
            String cmd = rish + " -c " + q("sh " + TMP_SCRIPT + " start " + home);
            String out = exec(cmd, 30000);
            android.util.Log.i(TAG, "shizuku start out=" + oneLine(out));
            if (isRunning(ctx, mode)) {
                return "已用 Shizuku(shell) 启动";
            }
            return fallback(ui, "Shizuku 启动失败（" + tail(out) + "），回退 App 内启动");
        } catch (Throwable t) {
            android.util.Log.i(TAG, "runnerStart 异常 " + t);
            try {
                return fallback(ui, "外部启动异常（" + t + "），回退 App 内启动");
            } catch (Throwable t2) {
                return "启动失败：" + t2;
            }
        }
    }

    static String stop(android.content.Context ctx) {
        try {
            String mode = detectMode(ctx);
            android.util.Log.i(TAG, "runnerStop mode=" + mode);
            String home = ctx.getFilesDir().getAbsolutePath();
            if ("root".equals(mode)) {
                String script = ensureScript(ctx);
                String su = suPath();
                if (script != null && su != null) {
                    String out = exec(su + " -c " + q("sh " + script + " stop " + home), 20000);
                    android.util.Log.i(TAG, "root stop out=" + oneLine(out));
                    return "已用 root 停止（" + tail(out) + "）";
                }
            }
            if ("shizuku".equals(mode)) {
                String rish = rishPath();
                if (rish != null && ensureTmpScript(ctx)) {
                    String out = exec(rish + " -c " + q("sh " + TMP_SCRIPT + " stop " + home), 20000);
                    android.util.Log.i(TAG, "shizuku stop out=" + oneLine(out));
                    return "已用 Shizuku 停止（" + tail(out) + "）";
                }
            }
            String out = exec("pkill -9 -f " + q(home + "/ubuntu"), 6000);
            android.util.Log.i(TAG, "app stop out=" + oneLine(out));
            return "已停止（App 内进程）";
        } catch (Throwable t) {
            android.util.Log.i(TAG, "runnerStop 异常 " + t);
            return "停止失败：" + t;
        }
    }

    /**
     * BotService 启动时调用：只有 root/Shizuku 能拿到外部权限时才动手，
     * 没装 NapCat / 容器没好 / 6099 已通就什么都不做，绝不打扰现有流程。
     */
    static String ensureExternal(android.content.Context ctx) {
        try {
            String mode = detectMode(ctx);
            if ("app".equals(mode)) {
                return null;
            }
            Container c = new Container(ctx);
            if (!c.ready()) {
                return null;
            }
            if (!new java.io.File(c.dir(), "opt/QQ/resources/app/napcat").isDirectory()) {
                return null;
            }
            if (MainActivity.portOpen(6099, 300)) {
                return "协议端已在运行（6099 已监听）";
            }
            if (isRunning(ctx, mode)) {
                return "外部运行器已在运行";
            }
            return start(ctx, null);
        } catch (Throwable t) {
            android.util.Log.i(TAG, "ensureExternal 失败 " + t);
            return null;
        }
    }

    // ---------- 内部工具 ----------

    private static String fallback(MainActivity ui, String why) {
        android.util.Log.i(TAG, "runnerStart 回退: " + why);
        if (ui == null) {
            return why;
        }
        try {
            new Thread(new ExtRunner2(ui, "napcat-run", 0)).start();
            return why;
        } catch (Throwable t) {
            android.util.Log.i(TAG, "回退 App 内启动失败 " + t);
            return why + "（App 内启动也失败：" + t + "）";
        }
    }

    private static boolean isRunning(android.content.Context ctx, String mode) {
        try {
            String line = statusLine(ctx, mode);
            return line != null && line.trim().startsWith("running");
        } catch (Throwable t) {
            android.util.Log.i(TAG, "isRunning 失败 " + t);
            return false;
        }
    }

    private static String statusLine(android.content.Context ctx, String mode) {
        try {
            String home = ctx.getFilesDir().getAbsolutePath();
            if ("root".equals(mode)) {
                String script = ensureScript(ctx);
                String su = suPath();
                if (script != null && su != null) {
                    return exec(su + " -c " + q("sh " + script + " status " + home), 10000);
                }
            }
            if ("shizuku".equals(mode)) {
                String rish = rishPath();
                String script = null;
                try {
                    if (new java.io.File(TMP_SCRIPT).exists()) {
                        script = TMP_SCRIPT;
                    }
                } catch (Throwable ignored) {
                }
                if (script == null) {
                    script = ensureScript(ctx);
                }
                if (rish != null && script != null) {
                    return exec(rish + " -c " + q("sh " + script + " status " + home), 10000);
                }
            }
            String out = exec("pgrep -f " + q(home + "/ubuntu"), 4000);
            String num = firstNumber(out);
            if (num.length() > 0) {
                return "running " + num;
            }
        } catch (Throwable t) {
            android.util.Log.i(TAG, "statusLine 失败 " + t);
        }
        return "stopped 0";
    }

    private static boolean scriptExists(android.content.Context ctx) {
        try {
            if (new java.io.File(ctx.getFilesDir(), "runner.sh").exists()) {
                return true;
            }
        } catch (Throwable ignored) {
        }
        try {
            return new java.io.File(TMP_SCRIPT).exists();
        } catch (Throwable ignored) {
        }
        return false;
    }

    private static String rishPath() {
        try {
            java.io.File f = new java.io.File(RISH);
            return f.exists() ? f.getAbsolutePath() : null;
        } catch (Throwable ignored) {
        }
        return null;
    }

    private static String q(String s) {
        return "'" + s.replace("'", "'\\''") + "'";
    }

    private static String oneLine(String s) {
        if (s == null) {
            return "";
        }
        String one = s.replace('\n', ' ').replace('\r', ' ').trim();
        return one.length() > 160 ? one.substring(0, 160) + "…" : one;
    }

    private static String tail(String s) {
        if (s == null) {
            return "无输出";
        }
        String[] ls = s.trim().split("\n");
        String last = ls.length > 0 ? ls[ls.length - 1].trim() : "";
        if (last.length() > 120) {
            last = last.substring(0, 120);
        }
        return last.length() == 0 ? "无输出" : last;
    }

    private static String firstNumber(String s) {
        if (s == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c >= '0' && c <= '9') {
                sb.append(c);
            } else if (sb.length() > 0) {
                break;
            }
        }
        return sb.toString();
    }

    private static int toInt(String s) {
        try {
            return Integer.parseInt(s.trim());
        } catch (Throwable t) {
            return 0;
        }
    }

    private static byte[] readAll(java.io.InputStream in) throws Exception {
        java.io.ByteArrayOutputStream bo = new java.io.ByteArrayOutputStream();
        byte[] b = new byte[8192];
        int n;
        while ((n = in.read(b)) > 0) {
            bo.write(b, 0, n);
        }
        return bo.toByteArray();
    }

    private static void copy(java.io.InputStream in, java.io.OutputStream out)
            throws Exception {
        byte[] b = new byte[8192];
        int n;
        while ((n = in.read(b)) > 0) {
            out.write(b, 0, n);
        }
        out.flush();
    }

    /** 带超时的命令执行：超时就 destroy，永远返回字符串。 */
    static String exec(String cmd, int timeoutMs) {
        ShellJob job = new ShellJob(cmd);
        Thread t = new Thread(job);
        t.setDaemon(true);
        try {
            t.start();
            t.join(Math.max(500, timeoutMs));
        } catch (Throwable ignored) {
        }
        if (t.isAlive()) {
            job.kill();
            try {
                t.join(600);
            } catch (Throwable ignored) {
            }
            android.util.Log.i(TAG, "runner cmd 超时: " + oneLine(cmd));
        }
        return job.out == null ? "" : job.out;
    }

    /** 跑一条 sh 命令并收全部输出（stderr 合并到 stdout）。 */
    static class ShellJob implements Runnable {

        private final String cmd;
        private volatile Process proc;
        private volatile String out = "";

        ShellJob(String c) {
            this.cmd = c;
        }

        @Override
        public void run() {
            try {
                Process p = Runtime.getRuntime().exec(
                        new String[]{"sh", "-c", cmd + " 2>&1"});
                proc = p;
                StringBuilder sb = new StringBuilder();
                java.io.InputStream in = p.getInputStream();
                byte[] buf = new byte[4096];
                int n;
                while ((n = in.read(buf)) > 0) {
                    sb.append(new String(buf, 0, n));
                }
                in.close();
                try {
                    p.waitFor();
                } catch (Throwable ignored) {
                }
                out = sb.toString();
            } catch (Throwable t) {
                out = "" + t;
            }
        }

        void kill() {
            try {
                if (proc != null) {
                    proc.destroy();
                }
            } catch (Throwable ignored) {
            }
        }
    }
}

/** 控制台兜底：已知无 Web 面板的框架按钮替换为「无面板」。 */
/** 控制台兜底：已知无 Web 面板的框架按钮替换为「无面板」（MutationObserver 持久生效）。 */
/** 控制台兜底：无面板按钮替换 + DOM 诊断日志。 */
class PanelButtonFix implements Runnable {

    private final WebView web;

    PanelButtonFix(WebView w) {
        this.web = w;
    }

    @Override
    public void run() {
        try {
            String js = "(function(){try{"
                    + "console.log('DOMDUMP '+JSON.stringify({"
                    + "open:Array.prototype.map.call(document.querySelectorAll('button[data-fw=\"open\"]'),"
                    + "function(b){return b.getAttribute('data-id')+'@'+(b.parentNode&&b.parentNode.className||'');}),"
                    + "list:(window.FW_LIST||[]).map(function(x){return {id:x.id,status:x.status,port:x.port,panel:x.panel};}),"
                    + "panel:(window.FW_PANEL||{})"
                    + "}));"
                    + "var z=null;var all=document.querySelectorAll('*');"
                    + "for(var i=0;i<all.length;i++){var el=all[i];"
                    + "if(el.children.length===0&&/Trss-Yunzai/.test(el.textContent||'')){z=el;break;}}"
                    + "if(z){var c=z;for(var k=0;k<4&&c.parentNode;k++){c=c.parentNode;}"
                    + "console.log('CARDHTML '+(c?String(c.innerHTML).slice(0,600):''));}"
                    + "}catch(e){console.log('DOMDUMPERR '+e);}})();";
            web.evaluateJavascript(js, null);
            String js2 = "(function(){try{var ids={nonebot2:1,yunzai:1};"
                    + "var bs=document.querySelectorAll('button[data-fw=\"open\"]');"
                    + "for(var i=0;i<bs.length;i++){var b=bs[i];"
                    + "var id=String(b.getAttribute('data-id')||'').toLowerCase();"
                    + "if(ids[id]){var n=document.createElement('button');"
                    + "n.className='fwgray';n.disabled=true;n.textContent='无面板';"
                    + "b.parentNode.replaceChild(n,b);}"
                    + "}}catch(e){}})();";
            web.evaluateJavascript(js2, null);
        } catch (Throwable ignored) {
        }
    }
}
