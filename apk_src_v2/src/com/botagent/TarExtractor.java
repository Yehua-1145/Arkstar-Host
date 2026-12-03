package com.botagent;

import java.io.BufferedInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.zip.GZIPInputStream;

/**
 * 纯 Java 解 tar.gz —— 替代 /system/bin/tar。
 *
 * 为什么需要它：Android 自带 tar（toybox）解 Ubuntu 底包时
 * 符号链接没有正确还原，导致 /lib/ld-linux-aarch64.so.1 这类链接缺失，
 * 于是容器里所有 ELF 都报 "No such file or directory"。
 */
public final class TarExtractor {

    private TarExtractor() {
    }

    public static int extract(File tgz, File dst, MainActivity ui) throws Exception {
        Path root = dst.toPath().toAbsolutePath().normalize();
        Files.createDirectories(root);

        int files = 0;
        int links = 0;
        String pendingLongName = null;
        String pendingPaxPath = null;

        InputStream raw = new BufferedInputStream(new FileInputStream(tgz), 1 << 16);
        GZIPInputStream gz = new GZIPInputStream(raw, 1 << 16);

        byte[] hdr = new byte[512];
        byte[] buf = new byte[1 << 16];

        while (true) {
            if (!readFully(gz, hdr, 512)) {
                break;
            }
            if (isZeroBlock(hdr)) {
                // 结束块（可能还有第二块）
                break;
            }

            String name = cstr(hdr, 0, 100);
            String prefix = cstr(hdr, 345, 155);
            if (prefix.length() > 0) {
                name = prefix + "/" + name;
            }
            long size = parseOctal(hdr, 124, 12);
            int mode = (int) parseOctal(hdr, 100, 8);
            char type = (char) (hdr[156] & 0xFF);
            String linkName = cstr(hdr, 157, 100);

            // GNU 长文件名 / pax 扩展
            if (type == 'L' || type == 'K') {
                byte[] data = new byte[(int) size];
                readFully(gz, data, (int) size);
                skipPadding(gz, size);
                if (type == 'L') {
                    pendingLongName = cstr(data, 0, data.length);
                }
                continue;
            }
            if (type == 'x' || type == 'g') {
                byte[] data = new byte[(int) size];
                readFully(gz, data, (int) size);
                skipPadding(gz, size);
                String pax = new String(data, StandardCharsets.UTF_8);
                int i = pax.indexOf("path=");
                if (i >= 0) {
                    int nl = pax.indexOf('\n', i);
                    pendingPaxPath = (nl > 0) ? pax.substring(i + 5, nl) : pax.substring(i + 5);
                }
                continue;
            }
            if (pendingLongName != null) {
                name = pendingLongName;
                pendingLongName = null;
            }
            if (pendingPaxPath != null) {
                name = pendingPaxPath;
                pendingPaxPath = null;
            }
            if (name.length() == 0) {
                skipData(gz, size);
                continue;
            }

            String clean = name.replaceFirst("^\\./", "");
            Path target = root.resolve(clean).normalize();
            if (!target.startsWith(root)) {
                skipData(gz, size);
                continue;       // 防目录穿越
            }

            if (type == '5') {                       // 目录
                Files.createDirectories(target);
            } else if (type == '2') {                // 符号链接
                Files.createDirectories(target.getParent());
                try {
                    Files.deleteIfExists(target);
                } catch (Exception ignored) {
                }
                try {
                    Files.createSymbolicLink(target, Paths.get(linkName));
                    links++;
                } catch (Exception e) {
                    // 某些文件系统不支持，退化成普通文件占位
                    try {
                        Files.write(target, new byte[0]);
                    } catch (Exception ignored) {
                    }
                }
            } else if (type == '1') {                // 硬链接
                Path src = root.resolve(linkName.replaceFirst("^\\./", "")).normalize();
                Files.createDirectories(target.getParent());
                try {
                    Files.createLink(target, src);
                } catch (Exception e) {
                    try {
                        Files.copy(src, target,
                                java.nio.file.StandardCopyOption.REPLACE_EXISTING);
                    } catch (Exception ignored) {
                    }
                }
                links++;
            } else {                                 // 普通文件
                Files.createDirectories(target.getParent());
                FileOutputStream out = new FileOutputStream(target.toFile());
                long left = size;
                while (left > 0) {
                    int want = (int) Math.min(buf.length, left);
                    int n = gz.read(buf, 0, want);
                    if (n <= 0) {
                        break;
                    }
                    out.write(buf, 0, n);
                    left -= n;
                }
                out.close();
                skipPadding(gz, size);
                files++;
                if ((mode & 0111) != 0) {
                    target.toFile().setExecutable(true, false);
                }
                continue;
            }
            skipData(gz, size);
        }
        gz.close();

        if (ui != null) {
            ui.uiLog("解包完成：文件 " + files + "，链接 " + links);
        }
        return files + links;
    }

    private static void skipData(InputStream in, long size) throws Exception {
        long left = size;
        byte[] b = new byte[8192];
        while (left > 0) {
            int n = in.read(b, 0, (int) Math.min(b.length, left));
            if (n <= 0) {
                break;
            }
            left -= n;
        }
        skipPadding(in, size);
    }

    private static void skipPadding(InputStream in, long size) throws Exception {
        long pad = (512 - (size % 512)) % 512;
        long left = pad;
        byte[] b = new byte[512];
        while (left > 0) {
            int n = in.read(b, 0, (int) Math.min(b.length, left));
            if (n <= 0) {
                break;
            }
            left -= n;
        }
    }

    private static boolean readFully(InputStream in, byte[] b, int len) throws Exception {
        int off = 0;
        while (off < len) {
            int n = in.read(b, off, len - off);
            if (n <= 0) {
                return false;
            }
            off += n;
        }
        return true;
    }

    private static boolean isZeroBlock(byte[] b) {
        for (byte v : b) {
            if (v != 0) {
                return false;
            }
        }
        return true;
    }

    private static String cstr(byte[] b, int off, int len) {
        int end = off;
        while (end < off + len && b[end] != 0) {
            end++;
        }
        return new String(b, off, end - off, StandardCharsets.UTF_8);
    }

    private static long parseOctal(byte[] b, int off, int len) {
        long v = 0;
        boolean any = false;
        for (int i = off; i < off + len; i++) {
            byte c = b[i];
            if (c == 0 || c == ' ') {
                if (any) {
                    break;
                }
                continue;
            }
            if (c < '0' || c > '7') {
                continue;
            }
            v = (v << 3) + (c - '0');
            any = true;
        }
        return v;
    }
}
