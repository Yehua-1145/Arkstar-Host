#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""shared_files.py（files/Shared 宿主侧）+ WebUI /api/files/* 自测（本机跑，不需要手机）。

用法：
    python -X utf8 tools\\test_files.py

覆盖：
  · shared_files 函数层：上传/列表/读取/删除/配额/清空、重名 -1、路径穿越
    （../etc/passwd、绝对路径）、非法字符、空文件、大文件拒绝、超配额、深度 3
  · webui HTTP 层：GET list / POST upload / GET raw / POST delete / GET quota
    + 手动清空、结构化错误、Content-Disposition 下载、files.log 落盘
"""

import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIBOT = os.path.join(SRC, "aibot")

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s  %s" % (name, str(detail)[:400]))


def inside(root, path):
    try:
        a = os.path.normcase(os.path.realpath(root))
        b = os.path.normcase(os.path.realpath(path))
    except Exception:
        return False
    return b == a or b.startswith(a + os.sep)


TMP = tempfile.mkdtemp(prefix="arkstar_files_test_")
HOME = os.path.join(TMP, "home")
ROOT_A = os.path.join(TMP, "SharedA")   # 函数层测试用共享目录
os.makedirs(os.path.join(HOME, "aibot"), exist_ok=True)
os.makedirs(ROOT_A, exist_ok=True)

os.environ["BOTAGENT_HOME_ROOT"] = HOME
os.environ["BOTAGENT_SHARED_DIR"] = ROOT_A
os.environ.pop("BOTAGENT_FILES_QUOTA_BYTES", None)
os.environ.pop("BOTAGENT_FILES_MAX_FILE_BYTES", None)
sys.path.insert(0, AIBOT)

import shared_files as sf  # noqa: E402


# =====================================================================
# 一、函数层
# =====================================================================
print("=" * 72)
print("[函数层] ROOT =", sf.ROOT)
check("ROOT 归一化在预期位置", inside(TMP, sf.ROOT) and sf.ROOT == os.path.realpath(ROOT_A),
      sf.ROOT)

d = sf.list_files()
check("空目录 list ok=true 且 files/dirs 为空",
      d.get("ok") is True and d.get("files") == [] and d.get("dirs") == [], d)

# 1. 上传 + 列表 + 读取 + mime
d = sf.save_upload("hello.txt", b"hello")
check("save_upload ok", d.get("ok") is True, d)
check("save_upload 返回 rel_path/bytes", d.get("rel_path") == "hello.txt"
      and d.get("bytes") == 5, d)
check("save_upload 落在 ROOT 内",
      inside(sf.ROOT, os.path.join(sf.ROOT, "hello.txt")), d)
d = sf.save_upload("pic.JPG", b"\xff\xd8\xff\xe0fakejpeg")
check("mime 按扩展名猜（jpg -> image/jpeg）",
      d.get("ok") and d.get("mime") == "image/jpeg", d)
d = sf.save_upload("noext", b"x")
check("未知扩展名 -> application/octet-stream",
      d.get("ok") and d.get("mime") == "application/octet-stream", d)

lst = sf.list_files()
check("list_files ok 且有 hello.txt", lst.get("ok") and any(
    f.get("rel_path") == "hello.txt" for f in lst.get("files") or []), lst)
fields = set()
for f in (lst.get("files") or []):
    fields |= set(f)
check("列表字段齐全（name/rel_path/size/mtime/is_dir/mime）",
      {"name", "rel_path", "size", "mtime", "is_dir", "mime"} <= fields, sorted(fields))

r = sf.read_file("hello.txt")
check("read_file 返回 (bytes, mime)",
      isinstance(r, tuple) and len(r) == 2 and r[0] == b"hello" and r[1] == "text/plain", r)

# 2. 重名自动加 -1
d1 = sf.save_upload("dup.txt", b"one")
d2 = sf.save_upload("dup.txt", b"two")
d3 = sf.save_upload("dup.txt", b"three")
check("重名自动 -1", d1.get("rel_path") == "dup.txt"
      and d2.get("rel_path") == "dup-1.txt"
      and d3.get("rel_path") == "dup-2.txt", [d1, d2, d3])
check("重名文件内容各自独立",
      sf.read_file("dup-2.txt")[0] == b"three", sf.read_file("dup-2.txt"))

# 3. 路径穿越：上传名 / 读取 / 删除
d = sf.save_upload("../etc/passwd", b"evil")
check("上传名 ../etc/passwd 被拍平且不越界",
      d.get("ok") is True and ".." not in d.get("rel_path", "")
      and "/" not in d.get("rel_path", "")
      and inside(sf.ROOT, os.path.join(sf.ROOT, d.get("rel_path", "x"))), d)
check("穿越名没有写到 Shared 之外",
      not os.path.exists(os.path.join(TMP, "etc", "passwd")), "")

d = sf.save_upload("..\\..\\windows\\evil.exe", b"evil")
check("上传名 ..\\..\\windows 被拍平",
      d.get("ok") is True and ".." not in d.get("rel_path", "")
      and "\\" not in d.get("rel_path", ""), d)

for name in ("../etc/passwd", "..\\..\\etc\\passwd", "/etc/passwd",
             "C:\\Windows\\win.ini", "\\\\server\\share\\x"):
    out = sf.read_file(name)
    check("read_file 拒绝越界 %r" % name,
          isinstance(out, dict) and out.get("ok") is False
          and out.get("code") in ("bad_path", "outside_root"), out)

for name in ("../etc", "/etc", "C:\\Windows", "..\\.."):
    out = sf.delete(name)
    check("delete 拒绝越界 %r" % name,
          isinstance(out, dict) and out.get("ok") is False
          and out.get("code") in ("bad_path", "outside_root"), out)

# 4. 非法字符
d = sf.save_upload('a<>:"|?*b.txt', b"badname")
rel = d.get("rel_path") or ""
check("非法字符被清洗", d.get("ok") is True
      and not any(ch in rel for ch in '<>:"|?*'), d)
check("清洗后文件可读", d.get("ok") and sf.read_file(rel)[0] == b"badname", rel)
d = sf.save_upload("...", b"dots")
check("纯点文件名不合法 -> 结构化错误",
      isinstance(d, dict) and d.get("ok") is False and d.get("code") == "bad_name", d)
d = sf.save_upload("", b"empty-name")
check("空文件名 -> bad_name",
      isinstance(d, dict) and d.get("ok") is False and d.get("code") == "bad_name", d)
d = sf.save_upload("tab\tname\n.txt", b"ctrl")
check("控制字符被清洗", d.get("ok") is True and "\t" not in d.get("rel_path", "")
      and "\n" not in d.get("rel_path", ""), d)

# 5. 空文件 / 大文件拒绝
d = sf.save_upload("empty.bin", b"")
check("空文件允许保存", d.get("ok") is True and d.get("bytes") == 0, d)
check("空文件可读且为 b''", sf.read_file("empty.bin")[0] == b"", "")
d = sf.save_upload("big.bin", b"x" * 11, max_file_bytes=10)
check("超过单文件上限 -> too_large",
      isinstance(d, dict) and d.get("ok") is False
      and d.get("code") == "too_large", d)
d = sf.save_upload("ok.bin", b"x" * 10, max_file_bytes=10)
check("刚好等于上限允许", d.get("ok") is True, d)

# 6. 配额
q0 = sf.quota()
check("quota 字段 shape",
      set(q0) >= {"total_bytes", "files", "quota_bytes"}
      and q0["quota_bytes"] == sf.DEFAULT_QUOTA_BYTES
      and q0["total_bytes"] > 0 and q0["files"] > 0, q0)
used = q0["total_bytes"]
d = sf.save_upload("overq.bin", b"y" * 10, quota_bytes=used + 5)
check("超总配额 -> quota_exceeded",
      isinstance(d, dict) and d.get("ok") is False
      and d.get("code") == "quota_exceeded", d)
check("超配额错误带 used/quota/need", "used_bytes" in (d or {})
      and "quota_bytes" in (d or {}) and "need_bytes" in (d or {}), d)
d = sf.save_upload("fitq.bin", b"y" * 5, quota_bytes=used + 5)
check("配额内允许写入", d.get("ok") is True, d)

# 7. 子目录 + 深度 3
d = sf.save_upload("f.txt", b"deep", sub="d1/d2/d3")
check("sub 子目录上传 ok", d.get("ok") is True and d.get("rel_path") == "d1/d2/d3/f.txt", d)
lst = sf.list_files()
rels = {f.get("rel_path") for f in lst.get("files") or []}
check("列表包含深度 3 的目录 d1/d2/d3", {"d1", "d1/d2", "d1/d2/d3"} <= rels, rels)
check("深度 4 的文件不在根列表", "d1/d2/d3/f.txt" not in rels, rels)
lst2 = sf.list_files("d1/d2")
rels2 = {f.get("rel_path") for f in lst2.get("files") or []}
check("sub 列表相对 ROOT 且看到 d3/f.txt", lst2.get("ok") and "d1/d2/d3/f.txt" in rels2, rels2)
check("根列表 dirs 只列直接子目录",
      "d1" in (lst.get("dirs") or []) and "d1/d2" not in (lst.get("dirs") or []),
      lst.get("dirs"))
d = sf.list_files("../")
check("list sub 穿越 -> 结构化错误",
      isinstance(d, dict) and d.get("ok") is False, d)

# 8. 读取不存在 / 删除文件 / 删除目录
out = sf.read_file("no-such-file.txt")
check("读取不存在 -> not_found",
      isinstance(out, dict) and out.get("ok") is False
      and out.get("code") == "not_found", out)
out = sf.delete("hello.txt")
check("delete 文件 ok 且返回字节数",
      out.get("ok") is True and out.get("deleted_bytes") == 5, out)
check("删除后读不到", sf.read_file("hello.txt").get("code") == "not_found", "")
out = sf.delete("d1")
check("delete 目录递归 ok（is_dir=True）",
      out.get("ok") is True and out.get("is_dir") is True, out)
check("目录已消失", not os.path.exists(os.path.join(sf.ROOT, "d1")), "")
out = sf.delete("")
check("不能删 ROOT 本身 -> 结构化错误",
      isinstance(out, dict) and out.get("ok") is False, out)

# 9. 清空
out = sf.clear_all()
check("clear_all ok 且报数量/字节", out.get("ok") is True
      and out.get("removed_files", 0) > 0
      and out.get("removed_bytes", 0) > 0, out)
q = sf.quota()
check("清空后占用为 0", q.get("total_bytes") == 0 and q.get("files") == 0, q)
check("清空保留 ROOT 目录自身", os.path.isdir(sf.ROOT), sf.ROOT)

# 10. 日志
check("files.log 已写入", os.path.isfile(sf.LOG_PATH)
      and os.path.getsize(sf.LOG_PATH) > 0, sf.LOG_PATH)


# =====================================================================
# 二、HTTP 层（webui /api/files/*）
# =====================================================================
print("=" * 72)
# 切回 webui 自己的 APP_DIR 推导（HOME/Shared），不再用 BOTAGENT_SHARED_DIR
os.environ.pop("BOTAGENT_SHARED_DIR", None)
os.environ["BOTAGENT_TOKEN"] = "test-token"
import webui  # noqa: E402

check("webui 共享根跟着 APP_DIR", webui._SHARED_ROOT == os.path.realpath(
    os.path.join(HOME, "Shared")), webui._SHARED_ROOT)
check("shared_files 根已被 webui 重置", sf.ROOT == webui._SHARED_ROOT,
      (sf.ROOT, webui._SHARED_ROOT))
HFILES = webui._SHARED_ROOT

SERVER = webui.ThreadedHTTPServer(("127.0.0.1", 0), webui.Handler)
PORT = SERVER.server_address[1]
threading.Thread(target=SERVER.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % PORT


def _req(path, method="GET", body=None, timeout=60):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(BASE + path, data=data, headers=headers,
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()), e.read()


def jget(path):
    st, h, b = _req(path)
    try:
        return st, json.loads(b.decode("utf-8"))
    except Exception:
        return st, {"_raw": b[:200]}


def upload(name, data, sub=""):
    return _post_json("/api/files/upload",
                      {"name": name,
                       "data_b64": base64.b64encode(data).decode("ascii"),
                       "sub": sub})


def _post_json(path, body):
    st, h, b = _req(path, "POST", body)
    try:
        return st, json.loads(b.decode("utf-8"))
    except Exception:
        return st, {"_raw": b[:200]}


try:
    # 1. GET /api/files/list（空）
    st, d = jget("/api/files/list")
    check("GET /api/files/list ok",
          st == 200 and d.get("ok") is True and d.get("files") == []
          and d.get("dirs") == [], d)
    check("list 带 quota 字段",
          isinstance(d.get("quota"), dict)
          and {"total_bytes", "files", "quota_bytes"} <= set(d.get("quota") or {}), d)

    # 2. POST /api/files/upload
    st, d = upload("hello.txt", b"hello")
    check("POST /api/files/upload ok", st == 200 and d.get("ok") is True, d)
    check("upload 返回 rel_path/bytes",
          d.get("rel_path") == "hello.txt" and d.get("bytes") == 5, d)
    check("上传文件真的在 Shared 目录", os.path.isfile(os.path.join(HFILES, "hello.txt")), HFILES)

    st, d = upload("hello.txt", b"hello2")
    check("HTTP 重名自动 -1", d.get("rel_path") == "hello-1.txt", d)

    st, d = upload("pic.jpg", b"\xff\xd8\xff\xe0jpegdata")
    check("HTTP 上传图片 mime", d.get("ok") and d.get("mime") == "image/jpeg", d)

    # 3. GET /api/files/list（有文件）
    st, d = jget("/api/files/list")
    rels = {f.get("rel_path") for f in d.get("files") or []}
    check("list 看到上传的文件", {"hello.txt", "hello-1.txt", "pic.jpg"} <= rels, rels)
    check("list 配额有增长", (d.get("quota") or {}).get("files", 0) >= 3, d.get("quota"))

    # 4. GET /api/files/raw（下载）
    st, h, b = _req("/api/files/raw?path=hello.txt")
    check("GET raw 原始字节", st == 200 and b == b"hello", (st, b[:50]))
    check("raw Content-Type 按 mime", h.get("Content-Type", "").startswith("text/plain"), h)
    check("raw 可下载（Content-Disposition）",
          "attachment" in h.get("Content-Disposition", "")
          and "hello.txt" in h.get("Content-Disposition", ""), h)
    st, h, b = _req("/api/files/raw?path=pic.jpg")
    check("raw 图片 Content-Type=image/jpeg",
          st == 200 and h.get("Content-Type", "").startswith("image/jpeg"), h)
    st, d = jget("/api/files/raw?path=no-such.txt")
    check("raw 不存在 -> 404 + 结构化错误",
          st == 404 and d.get("ok") is False and d.get("code") == "not_found", (st, d))

    # 5. 路径穿越（HTTP）
    st, d = jget("/api/files/raw?path=" + urllib.parse.quote("../etc/passwd"))
    check("raw ../etc/passwd -> 拒绝",
          st in (400, 403) and d.get("ok") is False, (st, d))
    st, d = jget("/api/files/raw?path=" + urllib.parse.quote("C:\\Windows\\win.ini"))
    check("raw 绝对路径 -> 拒绝",
          st in (400, 403) and d.get("ok") is False, (st, d))
    st, d = upload("../etc/passwd", b"evil")
    check("HTTP 上传 ../etc/passwd 被拍平在 ROOT 内",
          d.get("ok") is True and ".." not in d.get("rel_path", "")
          and "\\" not in d.get("rel_path", "")
          and inside(HFILES, os.path.join(HFILES, d.get("rel_path", "x"))), d)
    st, d = upload("x.txt", b"x", sub="../..")
    check("HTTP upload sub 穿越 -> 结构化错误",
          st == 200 and d.get("ok") is False
          and d.get("code") in ("bad_path", "outside_root"), d)
    st, d = _post_json("/api/files/delete", {"path": "../etc/passwd"})
    check("delete ../etc/passwd -> 拒绝",
          d.get("ok") is False and d.get("code") in ("bad_path", "outside_root"), d)
    st, d = _post_json("/api/files/delete", {"path": "C:\\Windows\\win.ini"})
    check("delete 绝对路径 -> 拒绝", d.get("ok") is False, d)

    # 6. 非法字符（HTTP）
    st, d = upload('bad<>:"|?*name.txt', b"bad")
    check("HTTP 非法字符被清洗",
          d.get("ok") is True and not any(
              ch in (d.get("rel_path") or "") for ch in '<>:"|?*'), d)

    # 7. 空文件 / 大文件
    st, d = upload("empty.bin", b"")
    check("HTTP 空文件可上传", d.get("ok") is True and d.get("bytes") == 0, d)
    os.environ["BOTAGENT_FILES_MAX_FILE_BYTES"] = "1024"
    try:
        st, d = upload("big.bin", b"z" * 2048)
        check("HTTP 超单文件上限 -> too_large",
              d.get("ok") is False and d.get("code") == "too_large", d)
        check("too_large 带 limit_bytes",
              isinstance(d.get("limit_bytes"), int) and d["limit_bytes"] == 1024, d)
    finally:
        os.environ.pop("BOTAGENT_FILES_MAX_FILE_BYTES", None)

    # 8. 超配额（HTTP，把总配额压到 1MB）
    st, d = _post_json("/api/files/clear", {})
    check("POST /api/files/clear ok", d.get("ok") is True, d)
    os.environ["BOTAGENT_FILES_QUOTA_BYTES"] = str(1024 * 1024)
    try:
        st, d = upload("huge1.bin", b"q" * (900 * 1024))
        check("配额内 900KB 可上传", d.get("ok") is True, d)
        st, d = upload("huge2.bin", b"q" * (300 * 1024))
        check("HTTP 超总配额 -> quota_exceeded",
              d.get("ok") is False and d.get("code") == "quota_exceeded", d)
        check("quota_exceeded 带 used/quota_bytes",
              isinstance(d.get("used_bytes"), int)
              and d.get("quota_bytes") == 1024 * 1024, d)
        st, d = jget("/api/files/quota")
        check("GET /api/files/quota ok 且反映小配额",
              st == 200 and d.get("ok") is True
              and d.get("quota_bytes") == 1024 * 1024
              and d.get("total_bytes", 0) >= 900 * 1024, d)
    finally:
        os.environ.pop("BOTAGENT_FILES_QUOTA_BYTES", None)

    # 9. 配额接口默认值
    st, d = jget("/api/files/quota")
    check("GET /api/files/quota 默认 1GB",
          st == 200 and d.get("ok") is True
          and d.get("quota_bytes") == sf.DEFAULT_QUOTA_BYTES
          and d.get("max_file_bytes") == sf.MAX_FILE_BYTES, d)

    # 9.5 配额可自定义（POST /api/files/quota，写完立即生效）
    # 直接 truncate 造一个 100MB 占位文件，模拟「框架/用户往 Shared 里放了文件」
    pad = os.path.join(HFILES, "pad-100mb.bin")
    with open(pad, "wb") as _pf:
        _pf.truncate(100 * 1024 * 1024)
    st, d = _post_json("/api/files/quota", {"quota_bytes": 100 * 1024 * 1024})
    check("POST quota_bytes=100MB ok",
          st == 200 and d.get("ok") is True
          and d.get("quota_bytes") == 100 * 1024 * 1024, d)
    st, d = jget("/api/files/quota")
    check("GET quota 立即反映新配额（无需重启）",
          d.get("ok") is True
          and d.get("quota_bytes") == 100 * 1024 * 1024
          and d.get("total_bytes", 0) >= 100 * 1024 * 1024, d)
    st, d = upload("after-shrink.txt", b"x" * 1024)
    check("配额改小后上传超额被拒",
          d.get("ok") is False and d.get("code") == "quota_exceeded", d)
    st, d = _post_json("/api/files/quota", {"quota_mb": 200})
    check("POST quota_mb=200 ok",
          st == 200 and d.get("ok") is True
          and d.get("quota_bytes") == 200 * 1024 * 1024, d)
    st, d = upload("after-grow.txt", b"x" * 1024)
    check("配额改大后可上传", d.get("ok") is True, d)
    for _bad, _label in (({"quota_bytes": 50 * 1024 * 1024}, "50MB 低于下限"),
                         ({"quota_mb": 60000}, "60GB 高于上限"),
                         ({"quota_bytes": "abc"}, "非数字"),
                         ({}, "缺字段")):
        st, _bd = _post_json("/api/files/quota", _bad)
        check("配额非法值拒绝（%s）" % _label,
              _bd.get("ok") is False and bool(_bd.get("error")), _bd)
    st, d = jget("/api/files/quota")
    check("非法值不改动配额", d.get("quota_bytes") == 200 * 1024 * 1024, d)
    st, d = _post_json("/api/files/quota",
                       {"quota_bytes": sf.DEFAULT_QUOTA_BYTES})
    check("配额恢复默认 1GB",
          d.get("ok") is True and d.get("quota_bytes") == sf.DEFAULT_QUOTA_BYTES, d)

    # 10. 上传到子目录 + 列表导航
    st, d = upload("in-sub.txt", b"sub", sub="docs/2026")
    check("HTTP 上传到子目录", d.get("ok") is True
          and d.get("rel_path") == "docs/2026/in-sub.txt", d)
    st, d = jget("/api/files/list?sub=docs")
    check("GET list?sub=docs 可用",
          d.get("ok") is True and any(
              f.get("rel_path") == "docs/2026/in-sub.txt"
              for f in d.get("files") or []), d)
    st, d = jget("/api/files/list?sub=" + urllib.parse.quote("../"))
    check("GET list?sub=../ -> 结构化错误", d.get("ok") is False, d)

    # 11. 删除文件 / 目录
    st, d = upload("delme.txt", b"bye")
    check("删除前准备文件", d.get("ok") is True, d)
    st, d = _post_json("/api/files/delete", {"path": "delme.txt"})
    check("POST /api/files/delete 文件 ok", st == 200 and d.get("ok") is True, d)
    check("delete 返回 deleted_bytes", d.get("deleted_bytes") == 3, d)
    st, d = jget("/api/files/raw?path=delme.txt")
    check("删除后 raw 404", st == 404, (st, d))
    st, d = _post_json("/api/files/delete", {"path": "docs"})
    check("POST /api/files/delete 目录 ok（递归）",
          d.get("ok") is True and d.get("is_dir") is True, d)
    st, d = jget("/api/files/list")
    check("删除目录后列表无 docs",
          "docs" not in {f.get("rel_path") for f in d.get("files") or []}, d)
    st, d = _post_json("/api/files/delete", {"path": ""})
    check("delete 缺 path -> 结构化错误", d.get("ok") is False, d)

    # 12. 坏请求体
    st, d = _post_json("/api/files/upload", {"name": "x.txt",
                                             "data_b64": "@@@not-base64@@@"})
    check("坏 base64 -> 结构化错误", d.get("ok") is False
          and d.get("code") == "bad_base64", d)
    st, d = _post_json("/api/files/upload", {"name": "x.txt"})
    check("缺 data_b64 -> 结构化错误", d.get("ok") is False, d)

    # 13. 清理：默认全清（保留目录本身）+ 计数正确
    st, d = _post_json("/api/files/clear", {})
    check("clear 空 body 清空根目录 ok", d.get("ok") is True, d)
    check("clear 返回 deleted_files/deleted_bytes 且计数>0",
          isinstance(d.get("deleted_files"), int) and d["deleted_files"] > 0
          and isinstance(d.get("deleted_bytes"), int)
          and d["deleted_bytes"] > 0, d)
    st, d = jget("/api/files/quota")
    check("清空后配额归零", d.get("ok") is True and d.get("total_bytes") == 0
          and d.get("files") == 0, d)
    check("清空后 Shared 目录仍在", os.path.isdir(HFILES), HFILES)

    # 13.1 精确计数：3 个文件(5+7+9) + 子目录 1 个(11) = 4 个 / 32 字节
    upload("c1.txt", b"a" * 5)
    upload("c2.txt", b"b" * 7)
    upload("c3.txt", b"c" * 9)
    upload("deep.txt", b"d" * 11, sub="subdir")
    st, d = _post_json("/api/files/clear", {})
    check("clear 计数正确（4 个 / 32 字节）",
          d.get("deleted_files") == 4 and d.get("deleted_bytes") == 32, d)
    check("clear 后根目录保留且已空",
          os.path.isdir(HFILES) and os.listdir(HFILES) == [],
          (HFILES, os.listdir(HFILES) if os.path.isdir(HFILES) else None))

    # 13.2 older_than_days：只删 7 天前的文件（含子目录），新文件保留
    now = time.time()
    upload("old10.txt", b"o" * 3)
    upload("fresh0.txt", b"f" * 4)
    upload("old8.txt", b"e" * 5, sub="sub2")
    os.utime(os.path.join(HFILES, "old10.txt"),
             (now - 10 * 86400, now - 10 * 86400))
    os.utime(os.path.join(HFILES, "sub2", "old8.txt"),
             (now - 8 * 86400, now - 8 * 86400))
    st, d = _post_json("/api/files/clear", {"older_than_days": 7})
    check("older_than_days=7 删除计数正确（2 个 / 8 字节）",
          d.get("ok") is True and d.get("deleted_files") == 2
          and d.get("deleted_bytes") == 8, d)
    st, d = jget("/api/files/list")
    rels = {f.get("rel_path") for f in d.get("files") or []}
    check("older_than_days 保留新文件、删掉旧文件",
          rels == {"fresh0.txt"}, rels)
    st, d = _post_json("/api/files/clear", {"older_than_days": "abc"})
    check("older_than_days 非法值 -> 结构化错误", d.get("ok") is False, d)
    st, d = _post_json("/api/files/clear", {})
    check("再次全清删掉剩余 1 个（4 字节）",
          d.get("deleted_files") == 1 and d.get("deleted_bytes") == 4, d)

    # 13.3 sub 范围清理：只清子目录内容，保留子目录与根文件
    upload("keep.txt", b"keep", sub="s1")
    upload("root.txt", b"root")
    st, d = _post_json("/api/files/clear", {"sub": "s1"})
    check("clear sub=s1 只清子目录（1 个 / 4 字节）",
          d.get("ok") is True and d.get("deleted_files") == 1
          and d.get("deleted_bytes") == 4, d)
    check("clear sub 保留根文件",
          os.path.isfile(os.path.join(HFILES, "root.txt")), "")
    check("clear sub 保留子目录本身",
          os.path.isdir(os.path.join(HFILES, "s1")), "")
    st, d = _post_json("/api/files/clear", {})
    check("最后全清剩余 1 个", d.get("deleted_files") == 1, d)
    st, d = jget("/api/files/quota")
    check("最终配额归零", d.get("total_bytes") == 0 and d.get("files") == 0, d)

    # 14. 日志确实落在 aibot/files.log
    check("HTTP 操作也写了 files.log", os.path.isfile(sf.LOG_PATH)
          and os.path.getsize(sf.LOG_PATH) > 0, sf.LOG_PATH)
finally:
    SERVER.shutdown()
    SERVER.server_close()


# =====================================================================
# 三、内置技能 file_save.skill.json（文本 → Shared 文件）
# =====================================================================
print("=" * 72)
print("[技能层] file_save.skill.json")
SKILLS_SRC = os.path.join(AIBOT, "skills")
SKILL_DATA = os.path.join(TMP, "skills_data")
os.makedirs(SKILL_DATA, exist_ok=True)
try:
    import skills as sk  # noqa: E402
    rt = sk.SkillRuntime(skills_dir=SKILLS_SRC, data_dir=SKILL_DATA)
    ids = {s["id"] for s in rt.list_skills()}
    check("file_save 技能能加载（无加载错误）",
          "file_save" in ids and not rt.load_errors, (sorted(ids), rt.load_errors))
    d = rt.test("file_save", "存文件 note.txt 你好世界")
    check("技能 dry_run 成功但不落盘",
          d.get("ok") is True
          and not os.path.exists(os.path.join(HFILES, "note.txt")), d)
    r = rt.handle_text("存文件 note.txt 你好世界",
                       {"uid": 10001, "mtype": "private", "role": "owner"})
    check("技能真实落盘到 Shared 并回复 rel_path",
          r.get("skill_id") == "file_save" and r.get("reply")
          and "note.txt" in r.get("reply", ""), r)
    npath = os.path.join(HFILES, "note.txt")
    check("技能写入内容 UTF-8 正确", os.path.isfile(npath)
          and open(npath, "rb").read().decode("utf-8") == "你好世界", npath)
    d = rt.test("file_save", "存文件 ... 内容")
    check("技能非法文件名 -> 结构化失败", d.get("ok") is False, d)
    d = rt.test("file_save", "完全不相关的一句话")
    check("技能未命中 -> ok=false", d.get("ok") is False, d)
except Exception as e:
    check("技能层自测未抛异常", False, "%s: %s" % (type(e).__name__, e))


# =====================================================================
print("\n" + "=" * 72)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
print("临时目录：", TMP)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if FAIL == 0 else 1)
