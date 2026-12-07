package com.botagent;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URL;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/** 端口扫描：root /proc 优先；无 root 用本地 socket 探测候选端口。 */
final class PortScanner {

    private PortScanner() {
    }

    private static final Set<Integer> HOST_PORTS = new HashSet<Integer>();
    static {
        HOST_PORTS.add(8080);
        HOST_PORTS.add(8081);
        HOST_PORTS.add(3001);
        HOST_PORTS.add(5037);
        HOST_PORTS.add(6099);
        for (int p = 6195; p <= 6199; p++) {
            HOST_PORTS.add(p);
        }
    }
    private static final AtomicBoolean STARTED = new AtomicBoolean(false);

    static File outFile(Context ctx) {
        return new File(new File(ctx.getFilesDir(), "aibot"), "ports_scan.json");
    }

    static void start(final Context ctx) {
        if (!STARTED.compareAndSet(false, true)) {
            return;
        }
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                while (true) {
                    try {
                        scan(ctx);
                        Thread.sleep(300000L);
                    } catch (InterruptedException ie) {
                        return;
                    } catch (Throwable ignored) {
                    }
                }
            }
        }, "port-scan");
        t.setDaemon(true);
        t.start();
    }

    static JSONObject scanNow(Context ctx) {
        try {
            return scan(ctx);
        } catch (Throwable t) {
            JSONObject r = new JSONObject();
            try {
                r.put("ok", false);
                r.put("error", String.valueOf(t));
            } catch (Throwable ignored) {
            }
            return r;
        }
    }

    static JSONObject scan(Context ctx) {
        JSONObject out = new JSONObject();
        try {
            HashMap<Integer, String> known = knownPorts(ctx);
            JSONArray ports = rootScan(ctx, known);
            String method = "root";
            if (ports == null || ports.length() == 0) {
                ports = socketScan(known);
                method = "socket";
            }
            JSONObject o = new JSONObject();
            o.put("at", System.currentTimeMillis() / 1000L);
            o.put("method", method);
            o.put("ports", ports == null ? new JSONArray() : ports);
            File f = outFile(ctx);
            f.getParentFile().mkdirs();
            File tmp = new File(f.getParentFile(), f.getName() + ".tmp");
            Frameworks.writeText(tmp, o.toString(2));
            if (!tmp.renameTo(f)) {
                Frameworks.writeText(f, o.toString(2));
                tmp.delete();
            }
            out.put("ok", true);
            out.put("method", method);
            out.put("ports", o.opt("ports"));
            return out;
        } catch (Throwable t) {
            try {
                out.put("ok", false);
                out.put("error", String.valueOf(t));
            } catch (Throwable ignored) {
            }
            return out;
        }
    }

    private static HashMap<Integer, String> knownPorts(Context ctx) {
        HashMap<Integer, String> m = new HashMap<Integer, String>();
        try {
            JSONArray list = Frameworks.list(ctx);
            for (int i = 0; i < list.length(); i++) {
                JSONObject f = list.optJSONObject(i);
                if (f == null) {
                    continue;
                }
                int p = f.optInt("port", 0);
                if (p > 0) {
                    m.put(p, f.optString("id", ""));
                }
            }
        } catch (Throwable ignored) {
        }
        for (Integer p : HOST_PORTS) {
            m.put(p, "host");
        }
        return m;
    }

    private static JSONArray rootScan(Context ctx, HashMap<Integer, String> known) {
        String su = MainActivity.findSu();
        if (su == null || su.length() == 0) {
            return null;
        }
        String cmd = "cat /proc/net/tcp /proc/net/tcp6 2>/dev/null; echo __FDS__; "
                + "for p in /proc/[0-9]*; do for f in $p/fd/*; do "
                + "l=$(readlink \"$f\" 2>/dev/null); "
                + "case \"$l\" in socket:*) echo \"$p $l\";; esac; "
                + "done; done";
        String out = MainActivity.execSu(su, cmd, 15000);
        if (out == null || out.indexOf("__FDS__") < 0) {
            return null;
        }
        String tcp = out.substring(0, out.indexOf("__FDS__"));
        String fds = out.substring(out.indexOf("__FDS__") + 7);
        HashMap<String, Integer> owners = new HashMap<String, Integer>();
        for (String line : fds.split("\n")) {
            try {
                line = line.trim();
                if (line.startsWith("/proc/")) {
                    int sp = line.indexOf(' ');
                    if (sp > 0) {
                        String pid = line.substring("/proc/".length(), sp).trim();
                        int si = line.indexOf("socket:[");
                        int close = line.indexOf(']', si);
                        if (si > 0 && close > si) {
                            owners.put(line.substring(si + 8, close),
                                    Integer.parseInt(pid));
                        }
                    }
                    continue;
                }
                int pi = line.indexOf("/proc/");
                int fi = line.indexOf("/fd/");
                int si = line.indexOf("socket:[");
                if (pi < 0 || fi < 0 || si < 0) {
                    continue;
                }
                int slash = line.indexOf('/', pi + 6);
                if (slash < 0) {
                    continue;
                }
                String pid = line.substring(pi + 6, slash);
                int close = line.indexOf(']', si);
                String ino = line.substring(si + 8, close);
                owners.put(ino, Integer.parseInt(pid));
            } catch (Throwable ignored) {
            }
        }
        JSONArray arr = new JSONArray();
        HashSet<Integer> seen = new HashSet<Integer>();
        for (String line : tcp.split("\n")) {
            try {
                String[] p = line.trim().split("\\s+");
                if (p.length < 10 || !"0A".equals(p[3])) {
                    continue;
                }
                int port = Integer.parseInt(p[1].substring(
                        p[1].lastIndexOf(':') + 1), 16);
                if (port <= 0 || known.containsKey(port) || !seen.add(port)) {
                    continue;
                }
                String ino = p[9];
                Integer pid = owners.get(ino);
                String fw = pid == null ? "unknown" : frameworkOf(ctx, pid);
                if (port == 6379) {
                    if (!"yunzai".equals(fw)) {
                        continue;
                    }
                    JSONObject o = new JSONObject();
                    o.put("port", port);
                    o.put("pid", pid == null ? 0 : pid);
                    o.put("framework", "yunzai");
                    o.put("role", "service");
                    o.put("hint", "Redis（框架依赖）");
                    arr.put(o);
                    continue;
                }
                JSONObject o = new JSONObject();
                o.put("port", port);
                o.put("pid", pid == null ? 0 : pid);
                o.put("framework", fw);
                o.put("role", "plugin");
                o.put("hint", "疑似插件/框架额外端口");
                arr.put(o);
            } catch (Throwable ignored) {
            }
        }
        return arr;
    }

    private static JSONArray socketScan(HashMap<Integer, String> known) {
        JSONArray arr = new JSONArray();
        Set<Integer> candidates = new HashSet<Integer>();
        int[][] ranges = {{3000, 7000}, {8000, 8200}, {5000, 5300},
                {1800, 2000}, {20000, 20100}};
        for (int[] r : ranges) {
            for (int p = r[0]; p <= r[1]; p++) {
                if (!known.containsKey(p)) {
                    if (p == 6379) {
                        continue;  // redis 无 pid 归属时不展示
                    }
                    candidates.add(p);
                }
            }
        }
        ExecutorService pool = Executors.newFixedThreadPool(16);
        final ArrayList<Integer> hits = new ArrayList<Integer>();
        for (final Integer p : candidates) {
            pool.execute(new Runnable() {
                @Override
                public void run() {
                    Socket s = null;
                    try {
                        s = new Socket();
                        s.connect(new InetSocketAddress("127.0.0.1", p), 50);
                        synchronized (hits) {
                            hits.add(p);
                        }
                    } catch (Throwable ignored) {
                    } finally {
                        try {
                            if (s != null) {
                                s.close();
                            }
                        } catch (Throwable ignored) {
                        }
                    }
                }
            });
        }
        pool.shutdown();
        try {
            pool.awaitTermination(25, TimeUnit.SECONDS);
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
        }
        ArrayList<Integer> sorted = new ArrayList<Integer>(hits);
        java.util.Collections.sort(sorted);
        for (Integer p : sorted) {
            try {
                JSONObject o = new JSONObject();
                o.put("port", p);
                o.put("pid", 0);
                o.put("framework", "unknown");
                o.put("role", "plugin");
                String title = httpTitle(p);
                o.put("hint", title.length() > 0 ? "插件控制台" : "疑似插件/框架额外端口");
                o.put("title", title);
                arr.put(o);
            } catch (Throwable ignored) {
            }
        }
        return arr;
    }

    private static String httpTitle(int port) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL("http://127.0.0.1:" + port + "/")
                    .openConnection();
            c.setConnectTimeout(800);
            c.setReadTimeout(800);
            int code = c.getResponseCode();
            if (code < 200 || code >= 400) {
                return "";
            }
            BufferedReader r = new BufferedReader(
                    new InputStreamReader(c.getInputStream(), "UTF-8"));
            String line;
            int n = 0;
            while ((line = r.readLine()) != null && n++ < 40) {
                int a = line.toLowerCase().indexOf("<title>");
                if (a >= 0) {
                    int b = line.toLowerCase().indexOf("</title>", a);
                    if (b > a) {
                        String t = line.substring(a + 7, b).trim();
                        r.close();
                        return t.length() > 80 ? t.substring(0, 80) : t;
                    }
                }
            }
            r.close();
        } catch (Throwable ignored) {
        } finally {
            if (c != null) {
                c.disconnect();
            }
        }
        return "";
    }

    private static String frameworkOf(Context ctx, int pid) {
        try {
            byte[] b = new byte[2048];
            java.io.FileInputStream in = new java.io.FileInputStream(
                    "/proc/" + pid + "/cmdline");
            int n = in.read(b);
            in.close();
            String cmd = new String(b, 0, Math.max(n, 0), "UTF-8")
                    .replace('\0', ' ');
            JSONArray list = Frameworks.list(ctx);
            for (int i = 0; i < list.length(); i++) {
                JSONObject f = list.optJSONObject(i);
                if (f != null && cmd.contains("/opt/" + f.optString("id", ""))) {
                    return f.optString("id", "");
                }
            }
        } catch (Throwable ignored) {
        }
        return "unknown";
    }
}
