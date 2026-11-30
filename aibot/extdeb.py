"""在宿主侧解 .deb（ar 归档 + data.tar.*）到指定目录。

用法: python extdeb.py <deb> <dest>
"""
import io
import os
import sys
import tarfile

sys.stdout.reconfigure(encoding="utf-8")


def read_ar(path):
    data = open(path, "rb").read()
    if not data.startswith(b"!<arch>"):
        raise SystemExit("不是 ar 归档")
    pos = 8
    out = {}
    while pos + 60 <= len(data):
        hdr = data[pos:pos + 60]
        name = hdr[:16].decode("utf-8", "replace").strip().rstrip("/")
        size = int(hdr[48:58].decode("utf-8", "replace").strip() or 0)
        body = data[pos + 60:pos + 60 + size]
        out[name] = body
        pos += 60 + size + (size % 2)
    return out


def main():
    deb, dest = sys.argv[1], sys.argv[2]
    parts = read_ar(deb)
    print("ar 成员:", ", ".join(parts.keys()))
    payload = None
    kind = ""
    for k in parts:
        if k.startswith("data.tar"):
            payload = parts[k]
            kind = k.split(".", 2)[-1]
            break
    if payload is None:
        raise SystemExit("没找到 data.tar")

    if kind == "xz":
        import lzma
        payload = lzma.decompress(payload)
    elif kind == "gz":
        import gzip
        payload = gzip.decompress(payload)
    elif kind == "zst":
        try:
            import zstandard
            payload = zstandard.ZstdDecompressor().decompress(payload)
        except ImportError:
            raise SystemExit("需要 zstandard 才能解 .zst")
    elif kind == "tar":
        pass
    else:
        raise SystemExit("不认识的压缩: " + kind)

    n = 0
    os.makedirs(dest, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(payload)) as tf:
        for m in tf:
            name = m.name
            if name.startswith("./"):
                name = name[2:]
            if not name or name in (".",):
                continue
            target = os.path.join(dest, name)
            if m.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if m.issym():
                if os.path.lexists(target):
                    os.remove(target)
                try:
                    os.symlink(m.linkname, target)
                except OSError:
                    pass
                n += 1
                continue
            if not m.isfile():
                continue
            with tf.extractfile(m) as src, open(target, "wb") as out:
                out.write(src.read())
            try:
                os.chmod(target, m.mode & 0o777)
            except OSError:
                pass
            n += 1
    print("解出 %d 个文件 -> %s" % (n, dest))


if __name__ == "__main__":
    main()
