#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 /sdcard 的图库同步到内置运行时的私有目录。

背景：Android 11 的 FUSE 存储要求 app 在安装时就声明并带入 sdcard_rw 组。
我们是"升级安装"补的权限，组没更新，App 直接读 /sdcard 会 Permission denied。
绕法：把图库复制进 files/gallery，agent.py 的 IMG_CACHE 优先读私有目录。

用法（root）：
    python3 sync_gallery.py            # 增量复制
    python3 sync_gallery.py --dry-run  # 只看要复制多少
"""
import argparse
import os
import shutil

SRC = "/sdcard/Pictures/大肥鱼图库"
DST = "/data/data/com.botagent/files/gallery"
SUB = ("safe", "r18")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not os.path.isdir(SRC):
        print("源目录不存在:", SRC)
        return 1

    total = copied = 0
    for sub in SUB:
        s_dir = os.path.join(SRC, sub)
        d_dir = os.path.join(DST, sub)
        if not os.path.isdir(s_dir):
            continue
        if not args.dry_run:
            os.makedirs(d_dir, exist_ok=True)
        for name in sorted(os.listdir(s_dir)):
            s = os.path.join(s_dir, name)
            d = os.path.join(d_dir, name)
            if not os.path.isfile(s):
                continue
            total += 1
            if os.path.exists(d) and os.path.getsize(d) == os.path.getsize(s):
                continue
            copied += 1
            if not args.dry_run:
                try:
                    shutil.copy2(s, d)
                except Exception as e:
                    print("复制失败", name, e)
        print("%-5s 源 %3d 张" % (sub, len([n for n in os.listdir(s_dir)
                                           if os.path.isfile(os.path.join(s_dir, n))])))

    print("\n共 %d 张，需要复制 %d 张%s"
          % (total, copied, "（dry-run，未动文件）" if args.dry_run else "，已复制"))
    if not args.dry_run:
        for sub in SUB:
            d_dir = os.path.join(DST, sub)
            if os.path.isdir(d_dir):
                print("  %-5s 目标 %3d 张" % (sub, len(os.listdir(d_dir))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
