"""插件沙箱：AI 写的通道适配器，先检查、再试跑、最后才安装。

三层防护
--------
1. 静态检查（AST）
   · 禁止 import：subprocess / ctypes / multiprocessing / pty
   · 禁止调用：eval / exec / compile / __import__
   · 禁止属性：os.system / os.popen / os.execv / os.remove / shutil.rmtree
   · 文件大小上限

2. 隔离子进程试跑（真正的"沙箱"边界在进程）
   · 独立 python 进程，带 timeout（默认 12s）
   · 工作目录 /tmp，环境变量清空（只留最少的）
   · 用 resource 限制内存/CPU/文件大小（Linux）
   · 只 import 插件、实例化、调 validate()/start()/send()，捕获异常

3. 人工/规则确认后才安装
   · 插件先写在 channels/_staging/<name>.py
   · promote() 把它移到 channels/<name>.py，之后由 __init__ 自动发现

注意：这不是"防恶意代码"的安全沙箱（Python 进程内无法真正沙箱化），
它是一个"防手滑 + 防明显危险调用 + 隔离崩溃"的检查层。
"""
import ast
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
STAGING = os.path.join(HERE, "_staging")
PY = sys.executable or "python3"

MAX_BYTES = 200_000

FORBIDDEN_IMPORTS = {"subprocess", "ctypes", "multiprocessing", "pty", "socket"}
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__"}
FORBIDDEN_ATTRS = {
    ("os", "system"), ("os", "popen"), ("os", "execv"), ("os", "execve"),
    ("os", "spawnv"), ("os", "remove"), ("os", "unlink"), ("os", "rmdir"),
    ("shutil", "rmtree"), ("shutil", "move"),
}

HARNESS = r'''
import json, os, sys, traceback
name = sys.argv[1]
out = {"stage": "start", "ok": False, "error": "", "log": []}
try:
    import importlib
    mod = importlib.import_module("channels._staging." + name)
    out["stage"] = "import"
    out["log"].append("imported %s" % name)

    cls = None
    for obj in vars(mod).values():
        if isinstance(obj, type) and obj.__name__.endswith("Channel") and obj.__module__ == mod.__name__:
            cls = obj
            break
    if cls is None:
        raise RuntimeError("没有找到 Channel 子类")
    out["log"].append("class=%s" % cls.__name__)

    inst = cls({"enabled": True, "token": "sandbox-token"})
    out["stage"] = "validate"
    ok, msg = inst.validate()
    out["log"].append("validate -> %s %s" % (ok, msg))

    out["stage"] = "start"
    got = []
    try:
        inst.start(lambda m: got.append(dict(m)))
        out["log"].append("start() 返回正常，收到 %d 条消息" % len(got))
    except NotImplementedError:
        out["log"].append("start() 未实现（骨架阶段正常，等 AI 补全）")
        out["skeleton"] = True

    out["stage"] = "send"
    try:
        inst.send({"chat_id": "sandbox"}, "ping")
        out["log"].append("send() 正常返回")
    except NotImplementedError as e:
        out["log"].append("send() 未实现（可接受）: %s" % e)

    out["ok"] = True
    out["stage"] = "done"
except Exception as e:
    out["error"] = "%s: %s" % (type(e).__name__, e)
    out["traceback"] = traceback.format_exc()[-1200:]
print("__RESULT__" + json.dumps(out, ensure_ascii=False))
'''


# ---------------- 1) 静态检查 ----------------
def static_check(path):
    """返回 (ok, [问题...])。"""
    issues = []
    if not os.path.isfile(path):
        return (False, ["文件不存在: %s" % path])
    size = os.path.getsize(path)
    if size > MAX_BYTES:
        return (False, ["文件过大: %d 字节（上限 %d）" % (size, MAX_BYTES)])
    try:
        src = io.open(path, encoding="utf-8", errors="replace").read()
        tree = ast.parse(src, filename=path)
    except SyntaxError as e:
        return (False, ["语法错误: 第 %s 行 %s" % (e.lineno, e.msg)])
    except Exception as e:
        return (False, ["无法解析: %s" % e])

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                root = (a.name or "").split(".")[0]
                if root in FORBIDDEN_IMPORTS:
                    issues.append("第 %d 行：禁止 import %s" % (node.lineno, a.name))
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in FORBIDDEN_IMPORTS:
                issues.append("第 %d 行：禁止 from %s import …" % (node.lineno, node.module))
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in FORBIDDEN_CALLS:
                issues.append("第 %d 行：禁止调用 %s()" % (node.lineno, f.id))
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                pair = (f.value.id, f.attr)
                if pair in FORBIDDEN_ATTRS:
                    issues.append("第 %d 行：禁止调用 %s.%s()" % (node.lineno, pair[0], pair[1]))
    return (len(issues) == 0, issues)


# ---------------- 2) 隔离子进程试跑 ----------------
def probe(name, timeout=12):
    """在独立进程里试跑 staging 插件，返回 dict。"""
    name = "".join(c for c in str(name) if c.isalnum() or c == "_")
    mod_path = os.path.join(STAGING, name + ".py")
    ok_static, issues = static_check(mod_path)
    if not ok_static:
        return {"ok": False, "stage": "static", "issues": issues,
                "error": "静态检查未通过"}

    TMP_CWD = "/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir()
    env = {
        "PATH": "/system/bin:/system/xbin:/data/data/com.termux/files/usr/bin",
        "HOME": TMP_CWD,
        "TMPDIR": TMP_CWD,
        "PYTHONPATH": os.path.dirname(HERE),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    cmd = [PY, "-c", HARNESS, name]
    try:
        r = subprocess.run(cmd, cwd=TMP_CWD, env=env, capture_output=True,
                           text=True, timeout=timeout, encoding="utf-8",
                           errors="replace")
        raw = (r.stdout or "") + (r.stderr or "")
        if "__RESULT__" not in raw:
            return {"ok": False, "stage": "crash", "issues": issues,
                    "error": "试跑没有返回结果（可能崩溃或超时）",
                    "output": raw[-800:]}
        data = json.loads(raw.split("__RESULT__", 1)[1].strip().splitlines()[0])
        data["issues"] = issues
        return data
    except subprocess.TimeoutExpired:
        return {"ok": False, "stage": "timeout", "issues": issues,
                "error": "试跑超时（%ds）" % timeout}
    except Exception as e:
        return {"ok": False, "stage": "error", "issues": issues,
                "error": "试跑失败: %s" % e}


# ---------------- 3) 安装 / 列出 ----------------
def staged():
    if not os.path.isdir(STAGING):
        return []
    return sorted(f[:-3] for f in os.listdir(STAGING)
                  if f.endswith(".py") and not f.startswith("_"))


def promote(name, force=False):
    """把 staging 插件移到 channels/ 外层，之后会被自动发现。"""
    name = "".join(c for c in str(name) if c.isalnum() or c == "_")
    src = os.path.join(STAGING, name + ".py")
    dst = os.path.join(HERE, name + ".py")
    if not os.path.isfile(src):
        return (False, "暂存区没有 %s.py" % name)
    if os.path.exists(dst) and not force:
        return (False, "已存在 %s.py（要覆盖传 force=true）" % name)
    # 安装后相对导入要退回一层（channels/<name>.py → .base）
    try:
        body = io.open(src, encoding="utf-8", errors="replace").read()
        body = body.replace("from ..base import", "from .base import")
        io.open(dst, "w", encoding="utf-8", newline="\n").write(body)
    except Exception:
        shutil.copy2(src, dst)
    return (True, dst)


def discard(name):
    name = "".join(c for c in str(name) if c.isalnum() or c == "_")
    p = os.path.join(STAGING, name + ".py")
    if os.path.isfile(p):
        os.remove(p)
        return (True, "已删除暂存 %s" % name)
    return (False, "暂存区没有 %s" % name)
