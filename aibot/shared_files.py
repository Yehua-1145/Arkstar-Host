#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Arkstar Host 共享文件夹（files/Shared）宿主侧实现（纯标准库，无第三方依赖）。

共享目录：files/Shared（App 内部目录；之后会绑进容器成为 /opt/_shared/user）
  · 用户 / 框架都能放文件
  · 控制台可浏览、上传、下载、删除、看配额
  · 不做自动清理（是用户自己的文件），只统计占用 + 支持手动清空

模块自身不做 HTTP：HTTP 入口在 webui.py（/api/files/*）。
所有函数失败都返回结构化 dict，不抛异常：
    {"ok": False, "code": "...", "error": "人话原因"}
成功形状：
    list_files() -> {"ok": True, "sub": "", "files": [...], "dirs": [...]}
    save_upload() -> {"ok": True, "name": "x.jpg", "rel_path": "x.jpg",
                      "bytes": N, "mime": "image/jpeg"}
    read_file()   -> (bytes, mime)                    # 成功是元组（见下）
    delete()      -> {"ok": True, "rel_path": "x.jpg", "deleted_bytes": N}
    quota()       -> {"total_bytes": N, "files": N, "quota_bytes": Q}
    clear_all()   -> {"ok": True, "removed_files": N, "removed_bytes": N}

注意：read_file 为兼容设计稿签名，成功返回 (data, mime) 元组；失败返回
      {"ok": False, ...}。调用方用 isinstance(...) 区分。

目录根推导：以本文件所在目录为「App 目录」（部署时即 files/aibot），
ROOT = 归一化后的 <App 目录>/../Shared；webui.py 会调用 init(APP_DIR)
保证和它自己的 APP_DIR（可能被 BOTAGENT_HOME_ROOT 覆盖）一致；本模块在
BOTAGENT_HOME_ROOT 存在时也按 <BOTAGENT_HOME_ROOT>/aibot 推导，和 webui 对齐。
显式指定 BOTAGENT_SHARED_DIR 环境变量时以它为准（自测用临时目录）。
"""

import mimetypes
import os
import re
import shutil
import threading
import time

# ---------------------------------------------------------------- 基本配置
_HERE = os.path.dirname(os.path.abspath(__file__))
_ENV_HOME = os.environ.get("BOTAGENT_HOME_ROOT") or ""

# App 目录（= webui 的 APP_DIR / 本文件所在目录）；BOTAGENT_HOME_ROOT 覆盖时
# 跟 webui 一样走 <home>/aibot，避免日志/共享目录跑偏到源码目录
APP_DIR = os.path.join(_ENV_HOME, "aibot") if _ENV_HOME else _HERE

# 共享目录（= files/Shared）；环境变量优先，方便自测指到临时目录
_ENV_ROOT = os.environ.get("BOTAGENT_SHARED_DIR") or ""
ROOT = os.path.realpath(
    os.path.normpath(_ENV_ROOT or os.path.join(APP_DIR, "..", "Shared")))

# 日志：files/aibot/files.log
LOG_PATH = os.path.join(APP_DIR, "files.log")

# 限制
MAX_FILE_BYTES = 50 * 1024 * 1024          # 单文件 50MB
DEFAULT_QUOTA_BYTES = 1024 * 1024 * 1024   # 总配额默认 1GB（webui 可用 config 覆盖）
MAX_DEPTH = 3                              # 列表递归深度
MAX_NAME_BYTES = 120                       # 文件名最大长度
MAX_DEDUPE = 9999                          # 重名后缀最多试到 -9999

_LOCK = threading.RLock()
_LOG_LOCK = threading.Lock()

_ILLEGAL_RE = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
_SPACE_RE = re.compile(r"\s+")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_RESERVED = {
    "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5",
    "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4",
    "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}

# 常见扩展名 → mime（先查表；不同平台 mimetypes 结果不一致，比如 Windows
# 上 .js 会变成 text/plain，这里固定住常用的）
_MIME_FIX = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
    ".svg": "image/svg+xml", ".ico": "image/x-icon",
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".m4a": "audio/mp4", ".amr": "audio/amr", ".silk": "audio/silk",
    ".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
    ".txt": "text/plain", ".md": "text/markdown", ".json": "application/json",
    ".csv": "text/csv", ".html": "text/html", ".htm": "text/html",
    ".xml": "application/xml", ".yaml": "application/yaml",
    ".yml": "application/yaml", ".pdf": "application/pdf",
    ".zip": "application/zip", ".7z": "application/x-7z-compressed",
    ".gz": "application/gzip", ".tar": "application/x-tar",
    ".apk": "application/vnd.android.package-archive",
}


def _log(op, detail=""):
    """写 files/aibot/files.log；日志失败绝不影响业务。"""
    try:
        line = "[%s] %s %s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), op, str(detail)[:500])
        with _LOG_LOCK:
            d = os.path.dirname(LOG_PATH)
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


def init(app_dir=None, root=None):
    """让 webui（或自测）指定 App 目录 / 共享根，返回最终 ROOT。

    · webui 启动时调用 init(APP_DIR)，保证共享目录跟着它自己的 APP_DIR 走
      （BOTAGENT_HOME_ROOT 覆盖时也一致）；
    · root 参数 / BOTAGENT_SHARED_DIR 环境变量优先（自测指临时目录）；
    · 该函数幂等，可重复调用。
    """
    global APP_DIR, ROOT, LOG_PATH
    with _LOCK:
        if app_dir:
            APP_DIR = os.path.realpath(os.path.abspath(str(app_dir)))
        elif os.environ.get("BOTAGENT_HOME_ROOT"):
            APP_DIR = os.path.realpath(os.path.join(
                os.environ["BOTAGENT_HOME_ROOT"], "aibot"))
        else:
            APP_DIR = _HERE
        want = root or os.environ.get("BOTAGENT_SHARED_DIR") or ""
        if want:
            ROOT = os.path.realpath(os.path.abspath(str(want)))
        else:
            ROOT = os.path.realpath(
                os.path.normpath(os.path.join(APP_DIR, "..", "Shared")))
        LOG_PATH = os.path.join(APP_DIR, "files.log")
        return ROOT


def _ensure_root():
    """按需建根目录，返回归一化后的绝对路径（realpath）。"""
    root = os.path.realpath(ROOT)
    if not os.path.isdir(root):
        try:
            os.makedirs(root, exist_ok=True)
        except Exception as e:
            _log("ERR", "建共享目录失败 %s: %s" % (root, e))
    return root


def _inside(root, path):
    try:
        a = os.path.normcase(os.path.abspath(root))
        b = os.path.normcase(os.path.abspath(path))
    except Exception:
        return False
    return b == a or b.startswith(a + os.sep)


def _err(code, msg, **extra):
    d = {"ok": False, "code": str(code), "error": str(msg)}
    for k, v in extra.items():
        d[k] = v
    return d


# ---------------------------------------------------------------- 文件名/路径
def safe_name(name, default=""):
    """把用户给的文件名洗成安全名（去路径、去 ..、去非法字符、限长）。

    返回 str；洗完为空返回 ""（调用方报 bad_name）。
    这是「文件名」清洗（允许扩展名），不是路径校验。
    """
    s = str(name or "").strip()
    if not s:
        return ""
    # 路径分隔符一律拍平，防止 a/b、..\..\x 之类
    s = s.replace("/", "_").replace("\\", "_")
    s = _ILLEGAL_RE.sub("_", s)
    s = _SPACE_RE.sub(" ", s).strip()
    # Windows 不允许结尾的点/空格；开头的点会变成隐藏文件，也顺便去掉
    s = s.strip(". ")
    s = s.lstrip(".")
    # 拍平后仍残留的 ".." 一并折叠，保证返回名里绝不出现 ..
    while ".." in s:
        s = s.replace("..", ".")
    # 保留扩展名地截断
    if len(s) > MAX_NAME_BYTES:
        base, ext = os.path.splitext(s)
        ext = ext[:20]
        keep = max(1, MAX_NAME_BYTES - len(ext))
        s = (base[:keep] + ext) or s[:MAX_NAME_BYTES]
    if not s:
        return ""
    # Windows 保留设备名
    stem = os.path.splitext(s)[0].upper()
    if stem in _RESERVED:
        s = "_" + s
    return s


def _rel_parts(rel):
    """把相对路径拆成安全组件；返回 (parts, error_dict or None)。

    拒绝：绝对路径（/xxx、\\xxx、C:x、\\\\server）、任何 ".." 组件、NUL。
    "." 和空组件直接忽略（x//y == x/y）。
    """
    s = str(rel or "").strip().replace("\\", "/")
    if not s:
        return [], None
    if "\x00" in s:
        return None, _err("bad_path", "路径含非法字符")
    if s.startswith("/"):
        return None, _err("bad_path", "不允许绝对路径: %s" % s[:120])
    if _DRIVE_RE.match(s):
        return None, _err("bad_path", "不允许盘符路径: %s" % s[:120])
    parts = []
    for p in s.split("/"):
        p = p.strip()
        if not p or p == ".":
            continue
        if p == "..":
            return None, _err("bad_path", "路径不允许 ..：%s" % s[:120])
        if len(p) > MAX_NAME_BYTES:
            return None, _err("bad_path", "路径段过长: %s" % p[:60])
        parts.append(p)
    return parts, None


def _to_rel(path, root):
    """物理路径 → 相对 ROOT 的 posix 相对路径。"""
    try:
        rel = os.path.relpath(path, root)
        rel = rel.replace("\\", "/")
        return "" if rel == "." else rel
    except Exception:
        return str(path).replace("\\", "/")


def _resolve(rel, must_exist=False, want_dir=None):
    """相对路径 → (绝对 realpath, error)。

    want_dir: True 必须目录 / False 必须文件 / None 不限
    """
    parts, e = _rel_parts(rel)
    if e:
        return None, e
    root = _ensure_root()
    if not os.path.isdir(root):
        return None, _err("io_error", "共享目录不可用: %s" % root)
    p = os.path.join(root, *parts) if parts else root
    rp = os.path.realpath(p)
    if not _inside(root, rp):
        _log("DENY", "越界访问 path=%r -> %s" % (str(rel)[:120], rp))
        return None, _err("outside_root", "路径越界: %s" % str(rel)[:120])
    if must_exist:
        if not os.path.exists(rp):
            return None, _err("not_found", "文件不存在: %s" % str(rel)[:120])
        if want_dir is True and not os.path.isdir(rp):
            return None, _err("not_a_dir", "不是目录: %s" % str(rel)[:120])
        if want_dir is False and not os.path.isfile(rp):
            return None, _err("not_a_file", "不是文件: %s" % str(rel)[:120])
    return rp, None


def _safe_sub_dir(sub, create=False):
    """sub → (物理目录 realpath, sub 相对路径, error)。"""
    parts, e = _rel_parts(sub)
    if e:
        return None, "", e
    root = _ensure_root()
    d = os.path.join(root, *parts) if parts else root
    rp = os.path.realpath(d)
    if not _inside(root, rp):
        return None, "", _err("outside_root", "目录越界: %s" % str(sub)[:120])
    if rp != os.path.realpath(root):
        if os.path.exists(rp):
            if not os.path.isdir(rp):
                return None, "", _err("not_a_dir", "不是目录: %s" % str(sub)[:120])
        elif create:
            try:
                os.makedirs(rp, exist_ok=True)
            except Exception as ex:
                return None, "", _err("io_error", "建目录失败: %s" % ex)
        else:
            pass  # 不建，交给调用方决定（list 时返回空/不存在）
    rel = _to_rel(rp, os.path.realpath(root))
    return rp, rel, None


def guess_mime(name):
    """按扩展名猜 mime；未知一律 application/octet-stream。"""
    try:
        ext = os.path.splitext(str(name or ""))[1].lower()
    except Exception:
        ext = ""
    if ext in _MIME_FIX:
        return _MIME_FIX[ext]
    try:
        m = mimetypes.guess_type(str(name or ""))[0]
    except Exception:
        m = None
    return m or "application/octet-stream"


# ---------------------------------------------------------------- 列表
def list_files(sub="", max_depth=MAX_DEPTH):
    """递归列共享目录（深度上限 max_depth，默认 3）。

    返回 {"ok": True, "sub": "", "files": [...], "dirs": [...]}
      files: 递归条目（含目录，is_dir 区分），字段
             name / rel_path / size / mtime / is_dir / mime
      dirs:  当前 sub 下的直接子目录（rel_path 字符串，方便控制台导航）
    符号链接一律跳过（不跟随、不列出），防止越界。
    """
    try:
        base, rel_sub, e = _safe_sub_dir(sub, create=False)
        if e:
            return e
        root = _ensure_root()
        if not os.path.isdir(base):
            return {"ok": True, "sub": rel_sub, "files": [], "dirs": []}
        files = []
        dirs = []
        depth_limit = max(1, int(max_depth or MAX_DEPTH))

        def _walk(d, depth):
            try:
                entries = list(os.scandir(d))
            except Exception as ex:
                _log("ERR", "列目录失败 %s: %s" % (d, ex))
                return
            for ent in entries:
                try:
                    if ent.is_symlink():
                        continue
                    name = ent.name
                    if name.startswith(".upload-") and name.endswith(".tmp"):
                        continue
                    is_dir = ent.is_dir(follow_symlinks=False)
                    rel = _to_rel(ent.path, root)
                    if is_dir:
                        item = {"name": name, "rel_path": rel, "size": 0,
                                "mtime": int(ent.stat(follow_symlinks=False).st_mtime),
                                "is_dir": True, "mime": ""}
                        if depth == 1:
                            dirs.append(rel)
                    else:
                        st = ent.stat(follow_symlinks=False)
                        item = {"name": name, "rel_path": rel,
                                "size": int(st.st_size),
                                "mtime": int(st.st_mtime),
                                "is_dir": False, "mime": guess_mime(name)}
                    files.append(item)
                    if is_dir and depth < depth_limit:
                        _walk(ent.path, depth + 1)
                except Exception as ex:
                    _log("ERR", "扫描条目失败 %s: %s" % (getattr(ent, "path", "?"), ex))

        _walk(base, 1)
        files.sort(key=lambda x: (not x.get("is_dir"), str(x.get("rel_path") or "").lower()))
        dirs.sort(key=lambda s: s.lower())
        return {"ok": True, "sub": rel_sub, "files": files, "dirs": dirs}
    except Exception as e:
        _log("ERR", "list_files 异常: %s" % e)
        return _err("io_error", "列目录失败: %s" % e)


# ---------------------------------------------------------------- 配额
def quota(quota_bytes=None):
    """统计共享目录占用。

    返回 {"total_bytes": N, "files": N, "quota_bytes": Q}
    （统计出错时尽量返回已统计到的部分，并带 error 字段，不抛异常）
    """
    q = int(quota_bytes or DEFAULT_QUOTA_BYTES)
    total = 0
    count = 0
    err = ""
    try:
        root = _ensure_root()
        if not os.path.isdir(root):
            return {"total_bytes": 0, "files": 0, "quota_bytes": q,
                    "error": "共享目录不可用"}
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames
                           if not os.path.islink(os.path.join(dirpath, d))]
            for fn in filenames:
                if fn.startswith(".upload-") and fn.endswith(".tmp"):
                    continue
                p = os.path.join(dirpath, fn)
                try:
                    if os.path.islink(p):
                        continue
                    st = os.stat(p)
                    total += int(st.st_size)
                    count += 1
                except Exception:
                    continue
    except Exception as e:
        err = str(e)
        _log("ERR", "quota 异常: %s" % e)
    out = {"total_bytes": int(total), "files": int(count), "quota_bytes": q}
    if err:
        out["error"] = "统计不完整: %s" % err
    return out


# ---------------------------------------------------------------- 写：上传
def _unique_target(dir_path, name):
    """重名自动加 -1 / -2 ...；返回 (full_path, final_name) 或 (None, "")。"""
    cand = os.path.join(dir_path, name)
    if not os.path.exists(cand):
        return cand, name
    base, ext = os.path.splitext(name)
    for i in range(1, MAX_DEDUPE + 1):
        n2 = "%s-%d%s" % (base, i, ext)
        cand = os.path.join(dir_path, n2)
        if not os.path.exists(cand):
            return cand, n2
    return None, ""


def save_upload(name, data_bytes, sub="", quota_bytes=None,
                max_file_bytes=None):
    """保存一个上传/框架写入的文件到共享目录。

    · name 会被 safe_name 清洗（去 ..、路径穿越、非法字符），重名加 -1
    · 空文件允许；单文件 > max_file_bytes（默认 50MB）→ too_large
    · 总占用 + 新文件 > quota_bytes（默认 1GB）→ quota_exceeded
    成功：{"ok": True, "name", "rel_path", "bytes", "mime"}
    """
    try:
        raw_name = name
        fname = safe_name(name)
        if not fname:
            _log("DENY", "非法文件名: %r" % (str(raw_name)[:120]))
            return _err("bad_name", "文件名不合法（清洗后为空）")
        if isinstance(data_bytes, str):
            data = data_bytes.encode("utf-8")
        elif isinstance(data_bytes, (bytes, bytearray, memoryview)):
            data = bytes(data_bytes)
        else:
            return _err("bad_data", "文件内容必须是 bytes")
        limit = int(max_file_bytes or MAX_FILE_BYTES)
        if limit <= 0:
            limit = MAX_FILE_BYTES
        if len(data) > limit:
            _log("DENY", "文件过大 %s %d > %d" % (fname, len(data), limit))
            return _err("too_large",
                        "文件太大（%s，上限 %s）"
                        % (_fmt_size(len(data)), _fmt_size(limit)),
                        bytes=len(data), limit_bytes=limit)
        qlimit = int(quota_bytes or DEFAULT_QUOTA_BYTES)
        if qlimit <= 0:
            qlimit = DEFAULT_QUOTA_BYTES
        with _LOCK:
            dir_path, rel_sub, e = _safe_sub_dir(sub, create=True)
            if e:
                return e
            if not os.path.isdir(dir_path):
                return _err("io_error", "上传目录不可用: %s" % str(sub)[:120])
            q = quota(qlimit)
            used = int(q.get("total_bytes") or 0)
            if len(data) > max(0, qlimit - used):
                _log("DENY", "超配额 %s %d + %d > %d"
                     % (fname, used, len(data), qlimit))
                return _err(
                    "quota_exceeded",
                    "共享空间不够（已用 %s / 共 %s，本次 %s）"
                    % (_fmt_size(used), _fmt_size(qlimit), _fmt_size(len(data))),
                    used_bytes=used, quota_bytes=qlimit, need_bytes=len(data))
            target, final_name = _unique_target(dir_path, fname)
            if not target:
                return _err("name_conflict", "同名文件太多，换个名字吧")
            tmp = os.path.join(
                dir_path, ".upload-%d-%d.tmp" % (os.getpid(), int(time.time() * 1000) % 100000))
            try:
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, target)
            except Exception as ex:
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except Exception:
                    pass
                _log("ERR", "写文件失败 %s: %s" % (target, ex))
                return _err("io_error", "写文件失败: %s" % ex)
            mime = guess_mime(final_name)
            rel = _to_rel(os.path.realpath(target), _ensure_root())
            _log("SAVE", "%s bytes=%d sub=%r" % (rel, len(data), rel_sub or ""))
            return {"ok": True, "name": final_name, "rel_path": rel,
                    "bytes": len(data), "mime": mime, "size": len(data)}
    except Exception as e:
        _log("ERR", "save_upload 异常: %s" % e)
        return _err("io_error", "保存失败: %s" % e)


# ---------------------------------------------------------------- 读
def read_file(rel_path):
    """读共享文件。

    成功返回 (bytes, mime) 元组；失败返回 {"ok": False, "code", "error"}。
    """
    try:
        p, e = _resolve(rel_path, must_exist=True, want_dir=False)
        if e:
            return e
        try:
            st = os.stat(p)
            if st.st_size > MAX_FILE_BYTES:
                # 理论上上传就挡了；用户/框架直接塞进来的超大文件也挡一下内存
                return _err("too_large",
                            "文件太大（%s，读取上限 %s）"
                            % (_fmt_size(st.st_size), _fmt_size(MAX_FILE_BYTES)),
                            bytes=int(st.st_size))
            with open(p, "rb") as f:
                data = f.read()
        except Exception as ex:
            _log("ERR", "读文件失败 %s: %s" % (rel_path, ex))
            return _err("io_error", "读取失败: %s" % ex)
        _log("READ", "%s bytes=%d" % (rel_path, len(data)))
        return data, guess_mime(os.path.basename(p))
    except Exception as e:
        _log("ERR", "read_file 异常: %s" % e)
        return _err("io_error", "读取失败: %s" % e)


# ---------------------------------------------------------------- 删
def _tree_size(path):
    """统计要删除的字节数（文件/目录树），失败按 0。"""
    total = 0
    try:
        if os.path.isfile(path) and not os.path.islink(path):
            return int(os.path.getsize(path))
        for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
            dirnames[:] = [d for d in dirnames
                           if not os.path.islink(os.path.join(dirpath, d))]
            for fn in filenames:
                try:
                    total += int(os.path.getsize(os.path.join(dirpath, fn)))
                except Exception:
                    continue
    except Exception:
        pass
    return total


def delete(rel_path):
    """删除共享目录里的文件或子目录（目录会递归删）。不能删 ROOT 本身。

    成功：{"ok": True, "rel_path": ..., "deleted_bytes": N, "is_dir": bool}
    """
    try:
        root = _ensure_root()
        p, e = _resolve(rel_path, must_exist=True)
        if e:
            return e
        if os.path.realpath(p) == os.path.realpath(root):
            return _err("forbidden", "不能删除共享目录本身（要清空请用 clear_all）")
        is_dir = os.path.isdir(p) and not os.path.islink(p)
        size = _tree_size(p)
        try:
            if is_dir:
                shutil.rmtree(p)
            else:
                os.remove(p)
        except Exception as ex:
            _log("ERR", "删除失败 %s: %s" % (rel_path, ex))
            return _err("io_error", "删除失败: %s" % ex)
        _log("DEL", "%s is_dir=%s bytes=%d" % (rel_path, is_dir, size))
        return {"ok": True, "rel_path": _to_rel(os.path.realpath(p), root),
                "deleted_bytes": size, "is_dir": bool(is_dir)}
    except Exception as e:
        _log("ERR", "delete 异常: %s" % e)
        return _err("io_error", "删除失败: %s" % e)


def _parse_days(value):
    """older_than_days 参数 → (float 天数, 错误 dict)。"""
    if value is None or value == "":
        return None, None
    try:
        if isinstance(value, bool):
            raise ValueError
        days = float(value)
    except Exception:
        return None, _err("bad_value", "older_than_days 必须是数字")
    if days < 0 or days > 36500:
        return None, _err("bad_value", "older_than_days 超出范围（0~36500 天）")
    return days, None


def clear_all(sub="", older_than_days=None):
    """手动清理共享目录内容（保留目录本身，ROOT 永远不动）。

    · sub=""       → 清空共享根目录下的所有内容
    · sub="docs"   → 只清空 docs 子目录里的内容（docs 目录本身保留）
    · older_than_days=N → 只删 mtime 早于 N 天前的文件（空出来的目录一并清掉），
      不传 / None → 全删
    返回：{"ok": True, "sub": ..., "deleted_files": N, "deleted_bytes": N,
           "removed_files": N, "removed_bytes": N}   # 后两个是兼容别名
    """
    try:
        days, e = _parse_days(older_than_days)
        if e:
            return e
        base, rel_sub, e = _safe_sub_dir(sub, create=False)
        if e:
            return e
        if not os.path.isdir(base):
            return _err("not_found", "目录不存在: %s" % (rel_sub or "/"))
        cutoff = None if days is None else (time.time() - days * 86400.0)
        stats = {"files": 0, "bytes": 0, "errors": 0}

        def _purge(path, depth=0):
            if depth > 32:
                stats["errors"] += 1
                return
            try:
                entries = list(os.scandir(path))
            except Exception as ex:
                stats["errors"] += 1
                _log("ERR", "清理时读目录失败 %s: %s" % (path, ex))
                return
            for ent in entries:
                try:
                    p = ent.path
                    if ent.is_symlink():
                        # 只删链接本身，绝不跟随到 ROOT 外
                        if cutoff is None or ent.stat(follow_symlinks=False).st_mtime < cutoff:
                            os.remove(p)
                            stats["files"] += 1
                        continue
                    if ent.is_dir(follow_symlinks=False):
                        _purge(p, depth + 1)
                        try:
                            if not os.listdir(p):
                                os.rmdir(p)
                        except Exception:
                            pass
                        continue
                    st = ent.stat(follow_symlinks=False)
                    if cutoff is None or st.st_mtime < cutoff:
                        os.remove(p)
                        stats["files"] += 1
                        stats["bytes"] += int(st.st_size)
                except Exception as ex:
                    stats["errors"] += 1
                    _log("ERR", "清理时跳过 %s: %s"
                         % (getattr(ent, "path", "?"), ex))

        with _LOCK:
            _purge(base)
        where = rel_sub or "/"
        if stats["errors"]:
            _log("CLEAR", "sub=%r deleted=%d bytes=%d errors=%d older_than_days=%r"
                 % (where, stats["files"], stats["bytes"], stats["errors"], days))
        else:
            _log("CLEAR", "sub=%r deleted=%d bytes=%d older_than_days=%r"
                 % (where, stats["files"], stats["bytes"], days))
        return {"ok": True, "sub": rel_sub,
                "deleted_files": int(stats["files"]),
                "deleted_bytes": int(stats["bytes"]),
                "removed_files": int(stats["files"]),
                "removed_bytes": int(stats["bytes"]),
                "errors": int(stats["errors"]),
                "older_than_days": days}
    except Exception as e:
        _log("ERR", "clear_all 异常: %s" % e)
        return _err("io_error", "清空失败: %s" % e)


# ---------------------------------------------------------------- 小工具
def _fmt_size(n):
    try:
        n = float(n)
    except Exception:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            if unit == "B":
                return "%d%s" % (int(n), unit)
            return "%.1f%s" % (n, unit)
        n /= 1024.0
    return "%.1fTB" % n
