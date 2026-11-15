#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Termux 里的 Python 依赖同步到内置运行时（rt）。

背景：v2 迁移只搬了 aibot/*.py，没搬 site-packages，结果 JM 直接报
`No module named 'jmcomic'`。这个脚本负责把缺的包补齐，并做一次导入自检。

用法（在手机上、root 执行）：
    sh /data/local/tmp/run_rt_python.sh /path/to/sync_deps.py          # 只检查
    sh /data/local/tmp/run_rt_python.sh /path/to/sync_deps.py --apply  # 真同步

注意：两个环境的 CPython 版本必须一致（都是 3.14），否则 _cffi_backend、
_yaml 这类编译型扩展会加载失败。
"""
import argparse
import os
import shutil
import subprocess
import sys

TERMUX_SP = "/data/data/com.termux/files/usr/lib/python3.14/site-packages"
RT_SP = "/data/data/com.botagent/files/rt/usr/lib/python3.14/site-packages"

# 必须存在的顶层包（import 名）
NEED = [
    "jmcomic", "common", "curl_cffi", "cffi", "Crypto",
    "yaml", "PIL", "certifi", "websocket", "requests", "bs4",
]


def check():
    missing = []
    for name in NEED:
        r = subprocess.run([sys.executable, "-c", "import %s" % name],
                           capture_output=True, text=True)
        if r.returncode != 0:
            missing.append(name)
    return missing


def copy(apply_changes):
    """把 Termux 的 site-packages 里缺失的顶层包复制到 rt。"""
    if not os.path.isdir(TERMUX_SP):
        print("找不到 Termux site-packages:", TERMUX_SP)
        return 1
    if not os.path.isdir(RT_SP):
        print("找不到运行时 site-packages:", RT_SP)
        return 1
    missing = check()
    if not missing:
        print("依赖齐全，无需同步")
        return 0
    print("缺少:", ", ".join(missing))
    entries = os.listdir(TERMUX_SP)
    plan = []
    for m in missing:
        hits = [e for e in entries if e == m or e.lower().startswith(m.lower() + "-")
                or e.lower().startswith(m.lower() + ".")]
        plan.extend(hits)
    plan = sorted(set(plan))
    print("计划复制 %d 项:" % len(plan))
    for p in plan[:40]:
        print("  ", p)
    if not apply_changes:
        print("\n（只检查，不动文件；加 --apply 执行复制）")
        return 0
    for p in plan:
        src = os.path.join(TERMUX_SP, p)
        dst = os.path.join(RT_SP, p)
        try:
            if os.path.isdir(src):
                if os.path.isdir(dst):
                    shutil.rmtree(dst)
                shutil.copytree(src, dst, symlinks=True)
            else:
                shutil.copy2(src, dst)
            print("  复制", p)
        except Exception as e:
            print("  失败", p, e)
    print("\n复制完成，重新自检：")
    left = check()
    print("仍然缺少:", ", ".join(left) if left else "无")
    return 0 if not left else 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真的执行复制")
    args = ap.parse_args()
    return copy(args.apply)


if __name__ == "__main__":
    sys.exit(main())
