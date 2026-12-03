#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""热更新推送：把当前 aibot 代码打包，推给手机上的 App 并让它自动安装。

流程：
  1. 打包 aibot/*.py（+ assets、VERSION）
  2. adb push 到 /data/user/0/<pkg>/files/incoming/update.zip
  3. App 的 BotService 每 ~16 秒轮询一次，发现包就换掉 aibot/ 并重启 Python
  4. 本脚本轮询 VERSION，确认真的应用了

用法：
    python push_update.py                 # 默认推 com.botagent
    python push_update.py --pkg com.botagent.demo
    python push_update.py --version 2.0.16-g1
    python push_update.py --dry-run       # 只打包，不推
"""
import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
import time
import zipfile

ADB = r"D:\platform-tools\adb.exe"
SER = "6e91d153"
SRC = r"C:\Users\Administrator\Desktop\qq机器人工程\源码\aibot"


def sh(cmd, timeout=300):
    r = subprocess.run([ADB, "-s", SER, "shell", cmd], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return ((r.stdout or "") + (r.stderr or "")).strip()


def build_zip(version):
    tmp = tempfile.mkdtemp(prefix="hu_")
    out = os.path.join(tmp, "update.zip")
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(SRC)):
            path = os.path.join(SRC, name)
            if os.path.isfile(path) and (name.endswith(".py") or name in ("VERSION",)):
                z.write(path, "aibot/" + name)
                n += 1
        assets = os.path.join(SRC, "assets")
        if os.path.isdir(assets):
            for root, _dirs, files in os.walk(assets):
                for f in files:
                    p = os.path.join(root, f)
                    rel = os.path.relpath(p, SRC).replace("\\", "/")
                    z.write(p, "aibot/" + rel)
                    n += 1
        z.writestr("aibot/VERSION", version + "\n")
        n += 1
    size = os.path.getsize(out)
    sha = hashlib.sha256(open(out, "rb").read()).hexdigest()
    return out, n, size, sha


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", default="com.botagent")
    ap.add_argument("--version", default=time.strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args()

    zip_path, n, size, sha = build_zip(args.version)
    print("打包完成: %d 个文件, %.1f KB" % (n, size / 1024))
    print("  sha256:", sha[:16], "…")
    print("  版本  :", args.version)

    if args.dry_run:
        print("dry-run，未推送。包在:", zip_path)
        return 0

    files_dir = "/data/user/0/%s/files" % args.pkg
    incoming = files_dir + "/incoming"
    print("\n准备目录:", incoming)
    print(sh("su -c 'mkdir -p %s && chown 10183:10183 %s'" % (incoming, incoming)))

    # adb push 只能写 /sdcard，真正落到应用私有目录要靠 root 再拷一次
    stage = "/sdcard/_hotupdate_upload.zip"
    r = subprocess.run([ADB, "-s", SER, "push", zip_path, stage],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print("推送失败:", (r.stderr or r.stdout)[-200:])
        return 1
    print(sh("su -c 'cp -f %s %s/.uploading.zip && chown 10183:10183 %s/.uploading.zip && "
             "mv -f %s/.uploading.zip %s/update.zip && chown 10183:10183 %s/update.zip && "
             "chmod 644 %s/update.zip && rm -f %s && ls -l %s/update.zip'"
             % (stage, incoming, incoming, incoming, incoming, incoming, incoming,
                stage, incoming)))

    print("\n等待 App 应用（最多 %d 秒）…" % args.timeout)
    ver_file = files_dir + "/aibot/VERSION"
    t0 = time.time()
    while time.time() - t0 < args.timeout:
        time.sleep(4)
        cur = sh("su -c 'cat %s 2>/dev/null'" % ver_file).strip()
        left = sh("su -c 'ls %s/update.zip 2>/dev/null'" % incoming)
        print("  %3ds  VERSION=%s  包还在:%s" % (int(time.time() - t0), cur or "?", "是" if left else "已处理"))
        if cur == args.version:
            print("\n热更新已生效，版本:", cur)
            return 0
    print("\n超时：App 可能没在跑，或没装到 %s" % args.pkg)
    return 2


if __name__ == "__main__":
    sys.exit(main())
