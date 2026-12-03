#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把私有目录里的 prefetch 明文源码打包成加密容器 aibot/prefetch.bin。

格式： zlib.compress(source) -> 用 sha256(b"arkstar-prefetch-v1" + salt)
派生的密钥流做 XOR。只是混淆，目的是让仓库里看不到明文域名/关键词。

用法：
  python -X utf8 tools/pack_prefetch.py                # 用默认私有路径
  python -X utf8 tools/pack_prefetch.py <源文件>       # 指定明文源码
默认源：<仓库根>/../private/prefetch_src.py（仓库外，绝不进 git）
"""
import hashlib
import os
import sys
import zlib

# 必须与 aibot/prefetch.py（加载器）里的常量完全一致
_MAGIC = "arkstar-prefetch-v1"
_SALT = b"Arkstar-PF-v1-2f9c4d1e"

_HERE = os.path.dirname(os.path.abspath(__file__))
_AIBOT = os.path.dirname(_HERE)                 # .../源码/aibot
_REPO = os.path.dirname(_AIBOT)                 # .../源码
_PROJECT = os.path.dirname(_REPO)               # .../qq机器人工程
_DEFAULT_SRC = os.path.join(_PROJECT, "private", "prefetch_src.py")
_OUT = os.path.join(_AIBOT, "prefetch.bin")


def _derive_key(salt):
    """key = sha256(b"arkstar-prefetch-v1" + salt)"""
    return hashlib.sha256(_MAGIC.encode("ascii") + salt).digest()


def _keystream(key, size):
    """由 key 派生 size 字节的密钥流（sha256(key + counter) 依次串接）。"""
    out = bytearray()
    i = 0
    while len(out) < size:
        out += hashlib.sha256(key + i.to_bytes(4, "big")).digest()
        i += 1
    return bytes(out[:size])


def encrypt(source, salt=_SALT):
    """源码 bytes -> 加密容器 bytes（zlib 压缩后 XOR 密钥流）。"""
    packed = zlib.compress(source, 9)
    key = _derive_key(salt)
    return bytes(a ^ b for a, b in zip(packed, _keystream(key, len(packed))))


def pack(src_path, out_path=_OUT):
    with open(src_path, "rb") as f:
        source = f.read()
    blob = encrypt(source)
    with open(out_path, "wb") as f:
        f.write(blob)
    return len(source), len(blob)


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else _DEFAULT_SRC
    src = os.path.abspath(src)
    if not os.path.isfile(src):
        print("[pack] 找不到明文源码：%s" % src)
        print("[pack] 它应该在仓库外的私有目录，先放好再打包")
        return 1
    raw, out = pack(src)
    print("[pack] 源文件 : %s (%d bytes)" % (src, raw))
    print("[pack] 压缩后 : %d bytes" % len(zlib.compress(open(src, "rb").read(), 9)))
    print("[pack] 输出   : %s (%d bytes, %.1f%% of source)"
          % (_OUT, out, out * 100.0 / max(1, raw)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
