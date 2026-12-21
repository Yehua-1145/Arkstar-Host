#!/usr/bin/env python3
"""Arkstar 打包前自检（preflight）。

目的：把"改完就打包"变成"自检通过才打包"。今晚踩过的坑都应该在这里被拦住：
  · python 里用了没 import 的名字（random / _json / _log / _os_path）
  · 函数定义顺序错（定义在调用点之后）
  · JS 语法错
  · Java 编译错
  · 源码与 buildtest 不同步（改了源码忘了同步）
  · 密钥泄漏进仓库
  · assets 里混进临时文件

用法：
    python tools/preflight.py            # 只检查
    python tools/preflight.py --fix      # 检查 + 自动同步 源码 → buildtest

退出码：0 = 全过；1 = 有失败项。
"""
import argparse
import io
import os
import re
import shutil
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")

SRC = r"E:\Arkstar-Host个人端项目\源码"
BUILD = r"D:\buildtest"
PY = sys.executable
ANDROID_JAR = r"D:\sdkshim\platforms\android-34\android.jar"

FAILS = []
WARNS = []


def run(cmd, cwd=None, timeout=300):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return 1, str(e)


def fail(msg):
    FAILS.append(msg)
    print("  [FAIL] " + msg)


def warn(msg):
    WARNS.append(msg)
    print("  [WARN] " + msg)


def ok(msg):
    print("  [ OK ] " + msg)


# ---------------------------------------------------------------- A. Python
def check_python():
    print("\n[A] Python 语法 + 未定义名字")
    files = []
    for base in (os.path.join(SRC, "aibot"), os.path.join(BUILD, "aibot_assets"),
                 os.path.join(SRC, "tools")):
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            if name.endswith(".py"):
                files.append(os.path.join(base, name))

    for f in files:
        rc, out = run([PY, "-X", "utf8", "-m", "py_compile", f])
        if rc != 0:
            fail("py_compile 失败: %s\n%s" % (f, out.strip()[:300]))

    seen = set()
    for f in files:
        key = os.path.basename(f)
        if key in seen:      # 源码/buildtest 同名只查一次
            continue
        seen.add(key)
        rc, out = run([PY, "-X", "utf8", "-m", "pyflakes", f])
        bad = [l for l in out.splitlines() if "undefined name" in l]
        if bad:
            for b in bad[:6]:
                fail("未定义名字: " + b.replace(BUILD, "buildtest"))
        elif rc == 0 or out.strip():
            pass
    if not FAILS:
        ok("%d 个 python 文件通过" % len(files))


# ---------------------------------------------------------------- B. JS
def check_js():
    print("\n[B] 内嵌 JS 语法")
    htmls = [os.path.join(BUILD, "assets", "console.html"),
             os.path.join(BUILD, "assets", "setup.html")]
    tmp = os.path.join(os.environ.get("TEMP", "."), "_preflight_chk.js")
    for h in htmls:
        if not os.path.exists(h):
            warn("缺少 " + h)
            continue
        s = io.open(h, encoding="utf-8", errors="replace").read()
        blocks = re.findall(r"<script[^>]*>(.*?)</script>", s, re.S)
        js = "\n;\n".join(blocks)
        io.open(tmp, "w", encoding="utf-8", newline="\n").write(js)
        rc, out = run(["node", "--check", tmp])
        if rc != 0:
            fail("JS 语法错 %s:\n%s" % (os.path.basename(h), out[:300]))
        else:
            kb = len(s.encode()) / 1024.0
            ok("%s（%.1f KB，%d 个 script 块）" % (os.path.basename(h), kb, len(blocks)))
            if kb > 160:
                warn("%s 超过 160 KB，注意 WebView 加载速度" % os.path.basename(h))


# ---------------------------------------------------------------- C. Java
def check_java():
    print("\n[C] Java 编译")
    src_dir = os.path.join(BUILD, "src", "com", "botagent")
    files = [os.path.join(src_dir, n) for n in sorted(os.listdir(src_dir))
             if n.endswith(".java")] if os.path.isdir(src_dir) else []
    if not files:
        fail("找不到 Java 源码")
        return
    out_dir = os.path.join(os.environ.get("TEMP", "."), "_preflight_classes")
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    cmd = ["javac", "-encoding", "UTF-8", "-source", "8", "-target", "8",
           "-bootclasspath", ANDROID_JAR, "-classpath", ANDROID_JAR,
           "-d", out_dir] + files
    rc, out = run(cmd, timeout=600)
    if rc != 0:
        for line in out.splitlines():
            if "error" in line or "错误" in line:
                fail("javac: " + line.strip()[:200])
                break
    else:
        ok("%d 个 java 文件编译通过" % len(files))


# ---------------------------------------------------------------- D. 密钥/隐私
def check_secrets():
    print("\n[D] 密钥与隐私扫描")
    patterns = [
        ("API Key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
        ("GitHub Token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
        ("私钥", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ]
    hits = 0
    for root, dirs, fs in os.walk(SRC):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules")]
        for n in fs:
            if not n.lower().endswith((".md", ".json", ".py", ".html", ".txt", ".java", ".ps1")):
                continue
            p = os.path.join(root, n)
            try:
                s = io.open(p, encoding="utf-8", errors="replace").read()
            except Exception:
                continue
            for label, pat in patterns:
                for m in pat.finditer(s):
                    fail("%s 疑似泄漏: %s" % (label, p.replace(SRC, "源码")))
                    hits += 1
    if not hits:
        ok("未发现明文密钥")


# ---------------------------------------------------------------- E. assets 卫生
def check_assets():
    print("\n[E] assets 目录卫生")
    fw = os.path.join(BUILD, "assets", "frameworks")
    if not os.path.isdir(fw):
        fail("缺少 assets/frameworks")
        return
    bad = []
    for root, dirs, fs in os.walk(fw):
        for n in fs:
            if n.endswith((".pyc", ".tmp", ".log")) or n.startswith("_"):
                bad.append(os.path.join(root, n))
    if bad:
        for b in bad[:8]:
            fail("assets 里有临时文件: " + b.replace(BUILD, "buildtest"))
    else:
        entries = sorted(os.listdir(fw))
        ok("frameworks 目录干净（%d 项）" % len(entries))


# ---------------------------------------------------------------- F. 同步
def check_sync(fix=False):
    print("\n[F] 源码 → buildtest 同步")
    pairs = [
        # aibot 的 .py + .json（config.default.json 之类也要进 APK，否则默认配置会停在旧版）
        (os.path.join(SRC, "aibot"), os.path.join(BUILD, "aibot_assets"), [".py", ".json"]),
        # 技能定义（JSON）也要进 assets/aibot/skills；skills.py 里有同样的内置兜底，
        # 但磁盘版才是可编辑/可替换的那份。
        (os.path.join(SRC, "aibot", "skills"),
         os.path.join(BUILD, "aibot_assets", "skills"), [".json"]),
        (os.path.join(SRC, "apk_src_v2", "assets"), os.path.join(BUILD, "assets"),
         [".html", ".json", ".sh"]),
        (os.path.join(SRC, "apk_src_v2", "src"), os.path.join(BUILD, "src"), [".java"]),
    ]
    drifted = []
    for src_dir, dst_dir, exts in pairs:
        for root, dirs, fs in os.walk(src_dir):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "frameworks", "tools")]
            for n in fs:
                if not any(n.endswith(e) for e in exts):
                    continue
                # 构建产物不需要的源文件：不进 buildtest
                if n in ("setup_old.html",) or n.startswith("_"):
                    continue
                sp = os.path.join(root, n)
                rel = os.path.relpath(sp, src_dir)
                dp = os.path.join(dst_dir, rel)
                if not os.path.exists(dp):
                    drifted.append((sp, dp, "buildtest 缺失"))
                    continue
                a = io.open(sp, encoding="utf-8", errors="replace").read()
                b = io.open(dp, encoding="utf-8", errors="replace").read()
                if a != b:
                    drifted.append((sp, dp, "内容不同"))
    if not drifted:
        ok("三组目录完全同步")
    else:
        for sp, dp, why in drifted:
            msg = "%s ← %s" % (dp.replace(BUILD, "buildtest"), sp.replace(SRC, "源码"))
            if fix:
                os.makedirs(os.path.dirname(dp), exist_ok=True)
                shutil.copy2(sp, dp)
                warn("已同步(%s): %s" % (why, msg))
            else:
                fail("不同步(%s): %s" % (why, msg))


# ---------------------------------------------------------------- G. 版本
def check_aibot_manifest():
    """检查 源码/aibot/*.py 是否都列进 RuntimeManager 的 AIBOT_FILES（漏了就会像 shared_files 那样装不上）。"""
    rm = os.path.join(SRC, "apk_src_v2", "src", "com", "botagent", "RuntimeManager.java")
    aibot = os.path.join(SRC, "aibot")
    if not (os.path.isfile(rm) and os.path.isdir(aibot)):
        return
    txt = io.open(rm, encoding="utf-8", errors="replace").read()
    m = re.search(r"AIBOT_FILES\s*=\s*\{(.*?)\};", txt, re.S)
    if not m:
        warn("无法解析 RuntimeManager.AIBOT_FILES，跳过 aibot 清单检查")
        return
    listed = set(re.findall(r'"([^"]+\.py)"', m.group(1)))
    # prefetch.bin 之类非 .py 不在此检查范围
    UNUSED = {"extdeb.py", "v3_bridge.py"}  # 历史遗留，未被引用，不打进 APK
    missing = sorted(
        f for f in os.listdir(aibot)
        if f.endswith(".py") and os.path.isfile(os.path.join(aibot, f))
        and f not in listed and f not in UNUSED
    )
    if missing:
        fail("aibot/*.py 未列进 RuntimeManager.AIBOT_FILES（APK 会缺文件）: " + ", ".join(missing))
    else:
        ok("aibot/*.py 均已列入 RuntimeManager.AIBOT_FILES（%d 个）" % len(listed))


def check_version():
    print("\n[G] 版本一致性")
    try:
        import json
        v = json.load(io.open(os.path.join(SRC, "version.json"), encoding="utf-8"))
        vname, vcode = str(v.get("version")), int(v.get("versionCode") or 0)
    except Exception as e:
        fail("读 version.json 失败: %s" % e)
        return
    man = os.path.join(BUILD, "AndroidManifest.xml")
    if os.path.exists(man):
        s = io.open(man, encoding="utf-8", errors="replace").read()
        m1 = re.search(r'android:versionName="([^"]+)"', s)
        m2 = re.search(r'android:versionCode="(\d+)"', s)
        if not m1 or m1.group(1) != vname:
            fail("versionName 不一致：version.json=%s / Manifest=%s"
                 % (vname, m1.group(1) if m1 else "?"))
        elif not m2 or int(m2.group(1)) != vcode:
            fail("versionCode 不一致：%s / %s" % (vcode, m2.group(1) if m2 else "?"))
        else:
            ok("版本一致：%s (%s)" % (vname, vcode))
    else:
        warn("没有 AndroidManifest.xml，跳过")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true", help="自动同步 源码 → buildtest")
    args = ap.parse_args()

    print("=" * 60)
    print("Arkstar preflight   源码=%s\n                    buildtest=%s" % (SRC, BUILD))
    print("=" * 60)

    check_python()
    check_js()
    check_java()
    check_secrets()
    check_assets()
    check_aibot_manifest()
    check_sync(args.fix)
    check_version()

    print("\n" + "=" * 60)
    if FAILS:
        print("结果：%d 项失败，%d 项警告 —— 不许打包" % (len(FAILS), len(WARNS)))
        return 1
    print("结果：全部通过（%d 项警告）—— 可以打包" % len(WARNS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
