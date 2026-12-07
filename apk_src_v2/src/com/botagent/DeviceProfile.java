package com.botagent;

import android.app.ActivityManager;
import android.content.Context;
import android.os.Build;
import android.os.StatFs;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;

/** 设备/CPU 探测与能力分级；所有字段失败给默认值，不抛异常。 */
final class DeviceProfile {

    private DeviceProfile() {
    }

    /** 调试强制 tier（仅本进程有效，重启失效）。 */
    private static volatile String forcedTier = "";

    static void forceTier(String tier) {
        String t = tier == null ? "" : tier.trim().toUpperCase();
        forcedTier = ("S".equals(t) || "A".equals(t) || "B".equals(t) || "C".equals(t))
                ? t : "";
    }

    static String forceTierValue() {
        return forcedTier;
    }

    static JSONObject json(Context ctx) {
        JSONObject o = new JSONObject();
        try {
            String soc = "";
            String vendor = "";
            if (Build.VERSION.SDK_INT >= 31) {
                soc = reflectField("SOC_MODEL");
                vendor = reflectField("SOC_MANUFACTURER");
            }
            if (soc.length() == 0) {
                soc = getprop("ro.board.platform");
            }
            if (soc.length() == 0) {
                soc = getprop("ro.hardware");
            }
            String cpuModel = cpuModel();
            if (soc.length() == 0) {
                soc = cpuModel;
            }
            if (vendor.length() == 0) {
                vendor = vendorOf(soc);
            }

            int cores = cores();
            int[] freqs = coreMaxFreqs(cores);
            int maxFreq = 0;
            for (int f : freqs) {
                maxFreq = Math.max(maxFreq, f);
            }
            int big = 0;
            if (maxFreq > 0) {
                for (int f : freqs) {
                    if (f >= maxFreq - 100000) {
                        big++;
                    }
                }
            }
            if (big <= 0) {
                big = cores;
            }

            String abi = "";
            boolean abi64 = false;
            try {
                String[] a = Build.SUPPORTED_ABIS;
                if (a != null && a.length > 0) {
                    abi = a[0];
                }
                String[] a64 = Build.SUPPORTED_64_BIT_ABIS;
                if (a64 != null) {
                    for (String s : a64) {
                        if ("arm64-v8a".equals(s)) {
                            abi64 = true;
                        }
                    }
                }
            } catch (Throwable ignored) {
            }

            long ramTotal = 0L;
            long ramAvail = 0L;
            try {
                ActivityManager am = (ActivityManager)
                        ctx.getSystemService(Context.ACTIVITY_SERVICE);
                ActivityManager.MemoryInfo mi = new ActivityManager.MemoryInfo();
                am.getMemoryInfo(mi);
                ramTotal = mi.totalMem / 1048576L;
                ramAvail = mi.availMem / 1048576L;
            } catch (Throwable ignored) {
            }

            double freeGb = 0d;
            try {
                StatFs sf = new StatFs(ctx.getFilesDir().getAbsolutePath());
                freeGb = Math.round(sf.getAvailableBytes() / 107374182.4d) / 10d;
            } catch (Throwable ignored) {
            }

            int androidVer = 0;
            try {
                androidVer = Integer.parseInt(Build.VERSION.RELEASE.replaceAll("\\..*$", ""));
            } catch (Throwable ignored) {
            }

            String tier;
            String label;
            int maxFw;
            String advice;
            if (!abi64 || ramTotal < 2800L || androidVer < 8) {
                tier = "C";
                label = "不推荐";
                maxFw = 0;
                advice = "设备过旧/纯32位，不建议运行框架";
            } else if (ramTotal >= 5600L && cores >= 8) {
                tier = "S";
                label = "旗舰";
                maxFw = 4;
                advice = "可同时运行 2~3 个框架；4 个仅能力需 6GB+";
            } else if (ramTotal >= 3600L && cores >= 6) {
                tier = "A";
                label = "流畅";
                maxFw = 2;
                advice = "建议同时接管 1 个 + 仅能力 1 个";
            } else {
                tier = "B";
                label = "可用";
                maxFw = 1;
                advice = "建议只接管一个框架，避免内存不足";
            }

            o.put("soc", soc);
            o.put("socVendor", vendor);
            o.put("cpuModel", cpuModel);
            o.put("cores", cores);
            o.put("bigCores", big);
            o.put("maxFreqMHz", maxFreq / 1000);
            o.put("abi", abi);
            o.put("abi64", abi64);
            o.put("ramTotalMB", ramTotal);
            o.put("ramTotalGB", Math.round(ramTotal / 102.4d) / 10d);
            o.put("ramAvailMB", ramAvail);
            o.put("storageFreeGB", freeGb);
            o.put("android", Build.VERSION.RELEASE);
            o.put("tier", tier);
            o.put("tierLabel", label);
            o.put("maxFrameworks", maxFw);
            o.put("advice", advice);
            String ft = forcedTier;
            if (ft.length() > 0) {
                o.put("tier", ft);
                o.put("tierLabel", "调试强制");
                o.put("maxFrameworks", "S".equals(ft) ? 4 : ("A".equals(ft) ? 2 : 1));
                o.put("forced", true);
            }
        } catch (Throwable t) {
            try {
                o.put("error", String.valueOf(t));
            } catch (Throwable ignored) {
            }
        }
        return o;
    }

    private static String reflectField(String name) {
        try {
            Object v = Build.class.getField(name).get(null);
            return v == null ? "" : String.valueOf(v).trim();
        } catch (Throwable t) {
            return "";
        }
    }

    private static String getprop(String key) {
        Process p = null;
        try {
            p = Runtime.getRuntime().exec(new String[]{"getprop", key});
            BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream()));
            String s = r.readLine();
            r.close();
            return s == null ? "" : s.trim();
        } catch (Throwable t) {
            return "";
        } finally {
            try {
                if (p != null) {
                    p.destroy();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    private static String cpuModel() {
        FileInputStream in = null;
        try {
            in = new FileInputStream("/proc/cpuinfo");
            BufferedReader r = new BufferedReader(new InputStreamReader(in));
            String line;
            String hardware = "";
            String model = "";
            while ((line = r.readLine()) != null) {
                int c = line.indexOf(':');
                if (c < 0) {
                    continue;
                }
                String k = line.substring(0, c).trim();
                String v = line.substring(c + 1).trim();
                if ("Hardware".equalsIgnoreCase(k) && hardware.length() == 0) {
                    hardware = v;
                } else if ("model name".equalsIgnoreCase(k) && model.length() == 0) {
                    model = v;
                }
            }
            r.close();
            return hardware.length() > 0 ? hardware : model;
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

    private static int cores() {
        int n = 0;
        try {
            n = Runtime.getRuntime().availableProcessors();
        } catch (Throwable ignored) {
        }
        try {
            String s = readText(new File("/sys/devices/system/cpu/present")).trim();
            if (s.length() > 0) {
                int max = 0;
                for (String part : s.split(",")) {
                    String[] se = part.split("-");
                    int hi = Integer.parseInt(se[se.length - 1].trim());
                    max = Math.max(max, hi);
                }
                n = Math.max(n, max + 1);
            }
        } catch (Throwable ignored) {
        }
        return Math.max(1, n);
    }

    private static int[] coreMaxFreqs(int cores) {
        int[] out = new int[cores];
        for (int i = 0; i < cores; i++) {
            try {
                File f = new File("/sys/devices/system/cpu/cpu" + i
                        + "/cpufreq/cpuinfo_max_freq");
                String s = readText(f).trim();
                out[i] = s.length() == 0 ? 0 : Integer.parseInt(s);
            } catch (Throwable t) {
                out[i] = 0;
            }
        }
        return out;
    }

    private static String readText(File f) {
        FileInputStream in = null;
        try {
            if (f == null || !f.isFile()) {
                return "";
            }
            byte[] b = new byte[128];
            in = new FileInputStream(f);
            int n = in.read(b);
            return n <= 0 ? "" : new String(b, 0, n, "UTF-8");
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

    private static String vendorOf(String soc) {
        String s = soc == null ? "" : soc.toLowerCase();
        if (s.contains("msm") || s.contains("sdm") || s.contains("sm-")
                || s.contains("qcom") || s.contains("qualcomm") || s.contains("kona")) {
            return "Qualcomm";
        }
        if (s.contains("mt") || s.contains("mediatek") || s.contains("dimensity")) {
            return "MediaTek";
        }
        if (s.contains("exynos") || s.contains("samsung")) {
            return "Samsung";
        }
        if (s.contains("kirin") || s.contains("hi3")) {
            return "HiSilicon";
        }
        if (s.contains("rk3") || s.contains("rockchip")) {
            return "Rockchip";
        }
        return "";
    }
}
