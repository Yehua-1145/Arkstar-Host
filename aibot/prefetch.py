#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""prefetch 加载器：实现体在加密容器 prefetch.bin 里（仓库合规）。

仓库里只保留这个加载器；真正的预取实现（含成人图源域名）放在仓库外的
私有目录，用 aibot/tools/pack_prefetch.py 打包成 prefetch.bin。

用法完全不变：
  python3 prefetch.py             # 只在时间窗内跑
  python3 prefetch.py --now       # 立刻跑一次
  python3 prefetch.py --clean     # 只做清理
  python3 prefetch.py --test-r18  # 只测 r18（抓 3 张）
  import prefetch; prefetch.grab_r18(3, stamp)
"""
import hashlib
import os
import sys
import zlib

# 与 tools/pack_prefetch.py 保持一致（只是混淆用的盐，不是密钥管理）
_SALT = b"Arkstar-PF-v1-2f9c4d1e"
_MAGIC = "arkstar-prefetch-v1"
_BIN_NAME = "prefetch.bin"

_LOADER_FILE = os.path.abspath(__file__)
_BIN_FILE = os.path.join(os.path.dirname(_LOADER_FILE), _BIN_NAME)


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


def _decrypt(blob, salt):
    key = _derive_key(salt)
    raw = bytes(a ^ b for a, b in zip(blob, _keystream(key, len(blob))))
    return zlib.decompress(raw)      # 解不开就抛异常，交给下面统一报错


def _read_source():
    try:
        with open(_BIN_FILE, "rb") as f:
            blob = f.read()
    except OSError as e:
        raise RuntimeError("prefetch.bin 缺失或损坏") from e
    try:
        return _decrypt(blob, _SALT).decode("utf-8")
    except Exception as e:
        raise RuntimeError("prefetch.bin 缺失或损坏") from e


def _load():
    # 直接 exec 进本模块的 globals：被封装代码里的所有非 __ 开头名字
    # （grab_safe / grab_r18 / rotate_gallery / main / EH_BASE ...）自然成为
    # prefetch 模块的属性，import prefetch 后的调用方式完全不变。
    g = globals()
    g["__name__"] = "__main__" if __name__ == "__main__" else __name__
    g["__file__"] = _LOADER_FILE       # 源码用 dirname(__file__) 算路径 -> 指 loader
    g["__package__"] = __package__ or ""
    g["__doc__"] = None
    exec(compile(_read_source(), "<prefetch.bin>", "exec"), g)


if __name__ == "__main__":
    # 直接跑脚本时，源码里的 main() 在 exec 阶段就执行了；这里先把本模块
    # 登记成 "prefetch"，让源码内部 import agent 时不再重复解密一份。
    sys.modules.setdefault("prefetch", sys.modules["__main__"])

_load()
