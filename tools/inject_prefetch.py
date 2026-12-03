"""把私有明文打成 prefetch.bin 并注入源码树（仓库里不保留 .bin）。

用法：
  python -X utf8 tools/inject_prefetch.py            # 从 ../private/prefetch_src.py 生成
  python -X utf8 tools/inject_prefetch.py --check    # 只检查现状

规则：
  · 仓库里 aibot/prefetch.bin 被 .gitignore 排除（clone 后不存在）
  · 本地/CI 打包前跑这个脚本，把 bin 注入 aibot/ 与构建副本
"""
import hashlib
import os
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_ROOT = os.path.dirname(HERE)                       # ...\源码
PRIV = os.path.join(os.path.dirname(SRC_ROOT), "private")
PLAIN = os.path.join(PRIV, "prefetch_src.py")
OUT_AIBOT = os.path.join(SRC_ROOT, "aibot", "prefetch.bin")
BUILD_ASSETS = r"D:\buildtest\aibot_assets\prefetch.bin"
SALT = b"arkstar-prefetch-v1"


def keystream(n):
    out = b""
    i = 0
    while len(out) < n:
        out += hashlib.sha256(SALT + str(i).encode()).digest()
        i += 1
    return out[:n]


def build_blob(src_bytes):
    comp = zlib.compress(src_bytes, 9)
    ks = keystream(len(comp))
    return bytes(a ^ b for a, b in zip(comp, ks))


def main():
    check = "--check" in sys.argv
    if check:
        print("明文存在:", os.path.exists(PLAIN), PLAIN)
        print("aibot bin 存在:", os.path.exists(OUT_AIBOT))
        print("构建副本 bin 存在:", os.path.exists(BUILD_ASSETS))
        return

    if not os.path.exists(PLAIN):
        print("缺少私有明文:", PLAIN)
        print("请把 prefetch 明文放到 private/prefetch_src.py（该目录不入仓库）")
        sys.exit(1)

    raw = open(PLAIN, "rb").read()
    blob = build_blob(raw)
    for dst in (OUT_AIBOT, BUILD_ASSETS):
        d = os.path.dirname(dst)
        if not os.path.isdir(d):
            print("跳过（目录不存在）:", dst)
            continue
        with open(dst, "wb") as f:
            f.write(blob)
        print("注入 %-52s %d B -> %d B" % (dst, len(raw), len(blob)))

    print("sha256:", hashlib.sha256(blob).hexdigest()[:16])


if __name__ == "__main__":
    main()
