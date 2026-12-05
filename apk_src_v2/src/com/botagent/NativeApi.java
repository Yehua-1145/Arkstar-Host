package com.botagent;

import android.content.Context;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;

/**
 * 原生 UI 的最小 HTTP 客户端：只访问宿主本机 /api/*，token 走 ?token= 查询参数。
 * 无第三方依赖，GET/POST JSON，连接 8s / 读取 20s。
 */
public final class NativeApi {

    private final Context ctx;
    private String base;

    public NativeApi(Context ctx) {
        this.ctx = ctx.getApplicationContext();
        this.base = "http://127.0.0.1:8080";
    }

    public void setBase(String base) {
        if (base != null && base.length() > 0) {
            this.base = base.endsWith("/") ? base.substring(0, base.length() - 1) : base;
        }
    }

    public String get(String path) throws Exception {
        return request("GET", path, null, null, 20000);
    }

    public String post(String path, String json) throws Exception {
        return request("POST", path, json == null ? "{}" : json,
                "application/json; charset=utf-8", 20000);
    }

    /** 普通文本 POST（/api/stream 的对话入口）；对话可能较慢，读超时放宽。 */
    public String postText(String path, String text) throws Exception {
        return request("POST", path, text == null ? "" : text,
                "text/plain; charset=utf-8", 120000);
    }

    private String request(String method, String path, String body,
                           String contentType, int readTimeout) throws Exception {
        HttpURLConnection c = null;
        try {
            String p = path == null ? "/" : path;
            String tok = token();
            if (tok.length() > 0) {
                p += (p.indexOf('?') >= 0 ? "&" : "?") + "token="
                        + URLEncoder.encode(tok, "UTF-8");
            }
            URL u = new URL(base + p);
            c = (HttpURLConnection) u.openConnection();
            c.setConnectTimeout(8000);
            c.setReadTimeout(readTimeout > 0 ? readTimeout : 20000);
            c.setRequestMethod(method);
            c.setRequestProperty("Accept", "application/json");
            if ("POST".equals(method)) {
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type",
                        contentType == null ? "application/json; charset=utf-8" : contentType);
                byte[] b = body.getBytes("UTF-8");
                OutputStream out = c.getOutputStream();
                out.write(b);
                out.close();
            }
            int code = c.getResponseCode();
            InputStream in = code >= 400 ? c.getErrorStream() : c.getInputStream();
            String text = readAll(in);
            if (code >= 400) {
                throw new Exception("HTTP " + code + "：" + clip(text));
            }
            return text;
        } finally {
            if (c != null) {
                try {
                    c.disconnect();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    /** 宿主 token：环境变量 → files/aibot/webui_token.txt（与 Frameworks 同源）。 */
    public String token() {
        try {
            String env = System.getenv("PHONEAGENT_TOKEN");
            if (env == null || env.length() == 0) {
                env = System.getenv("BOTAGENT_TOKEN");
            }
            if (env != null && env.length() > 0) {
                return env.trim();
            }
        } catch (Throwable ignored) {
        }
        FileInputStream in = null;
        try {
            File f = new File(ctx.getFilesDir(), "aibot/webui_token.txt");
            if (!f.isFile()) {
                return "";
            }
            byte[] b = new byte[(int) Math.min(f.length(), 256)];
            in = new FileInputStream(f);
            int n = in.read(b);
            return n <= 0 ? "" : new String(b, 0, n, "UTF-8").trim();
        } catch (Throwable t) {
            return "";
        } finally {
            try {
                if (in != null) {
                    in.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    private static String readAll(InputStream in) throws Exception {
        if (in == null) {
            return "";
        }
        BufferedReader br = new BufferedReader(new InputStreamReader(in, "UTF-8"));
        StringBuilder sb = new StringBuilder();
        String line;
        while ((line = br.readLine()) != null) {
            sb.append(line).append('\n');
        }
        br.close();
        return sb.toString();
    }

    private static String clip(String s) {
        if (s == null) {
            return "";
        }
        s = s.replace('\n', ' ').trim();
        return s.length() > 300 ? s.substring(0, 300) : s;
    }
}
