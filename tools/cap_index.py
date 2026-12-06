#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Arkstar Host · 宿主端能力索引原型（cap_index）

从一个框架 fwpkg（纯 tar.gz）里 **静态** 解析插件命令清单，输出 JSON 能力索引。
不 import、不 exec 任何插件代码；只做 tar 解包 + ast/regex 文本分析。

用法：
    python tools/cap_index.py D:\\buildtest\\fw_pkgs\\astrbot\\astrbot.fwpkg -o files/caps/astrbot.json
    python tools/cap_index.py <pkg> --framework koishi --include-deps -o out.json

输出结构（协议见 docs/capability-index.md）：
    {"framework": "...", "generated_at": "...",
     "plugins": [{"name","desc","path","kind",
                  "commands": [{"name","aliases","desc","source","kind"}],
                  "triggers": [...], "tools": [...]}],
     "total_plugins": N, "total_commands": N, "total_triggers": N,
     "parse_errors": M, "warnings": [...], "errors": [...], "stats": {...}}

设计约定：
  · AstrBot / NoneBot2（Python）用 ast 解析装饰器/赋值，不做动态求值；
  · Koishi（JS）用带字符串字面量约束的正则扫 `ctx.command('name', 'desc')`，
    默认只扫包内 plugins/，跳过 node_modules；`--include-deps` 才额外扫
    node_modules/@koishijs/plugin-*（用于对照实验，不进默认索引）；
  · Yunzai（JS）只做 best-effort：class 插件取 name/dsc/rule.reg，命令名无法从
    正则还原，故只输出 rule 触发器（进 triggers，不进 total_commands）；
  · 解析失败计入 parse_errors，不影响其它插件；任何异常都不让工具崩。

作者：Arkstar。许可证同仓库（NonCommercial-1.0）。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import time

INDEX_VERSION = 1
FRAMEWORKS = ("astrbot", "koishi", "nonebot2", "yunzai")

# 每个框架要落盘的插件目录（按需解压，避免把 node_modules/证书等整包展开）
PLUGIN_ROOTS = {
    "astrbot": ["data/plugins", "astrbot/builtin_stars"],
    "koishi": ["plugins"],
    "nonebot2": ["plugins"],
    "yunzai": ["plugins"],
}
# node_modules 永远不进默认扫描；Koishi 只有显式 --include-deps 才加这个前缀
KOISHI_DEPS_PREFIX = "node_modules/@koishijs/plugin-"
# 顶层元数据文件（只读，不参与扫描）
EXTRA_FILES = ("manifest.json", "console.json", "package.json")
SKIP_DIR_PARTS = {"node_modules", "__pycache__", ".git", ".pytest_cache", "dist", "wheels"}
MAX_FILE_BYTES = 4 * 1024 * 1024       # 单文件上限，防超大文件拖死解析
MAX_PATH_LEN = 240                     # Windows 路径长度保护

# 宽松正则：独立统计"候选点"，与 AST/正则解析结果对比算召回率（见 count_raw_sites）
RAW_PATTERNS = {
    "astrbot": re.compile(r"@(?:[A-Za-z_][\w]*\.)?(?:command|command_group)\("),
    "nonebot2": re.compile(r"\bon_command\("),
    "koishi": re.compile(r"\bctx\.command\(\s*['\"`]"),
    "yunzai_trigger": re.compile(r"\breg\s*:"),
    "yunzai_miao": re.compile(r"\brule\s*:\s*/"),
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _norm(name: str) -> str:
    """tar 成员名 → 统一 posix 相对路径（去掉 ./ 前缀）。"""
    n = name.replace("\\", "/")
    while n.startswith("./"):
        n = n[2:]
    return n


def _rel(path: str, base: str) -> str:
    return os.path.relpath(path, base).replace("\\", "/")


def _read_text(path: str) -> str:
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "replace")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _skip_path(rel: str) -> bool:
    parts = set(rel.split("/")[:-1])          # 只有目录段参与判断
    return bool(parts & SKIP_DIR_PARTS)


def _bad_member(rel: str) -> bool:
    if not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:/", rel):
        return True
    return ".." in rel.split("/")


def _first_line(text: str, limit: int = 200) -> str:
    for line in (text or "").splitlines():
        line = line.strip().strip("/").strip("*").strip()
        if line:
            return line[:limit]
    return ""


# ---------------------------------------------------------------------------
# 解包：按需解压到临时目录
# ---------------------------------------------------------------------------

def read_manifest(tar: tarfile.TarFile) -> dict:
    for m in tar.getmembers():
        if m.isfile() and _norm(m.name) == "manifest.json":
            try:
                data = tar.extractfile(m).read().decode("utf-8", "replace")
                obj = json.loads(data)
                return obj if isinstance(obj, dict) else {}
            except Exception:
                return {}
    return {}


def detect_framework(names: list, manifest: dict) -> str:
    fid = str((manifest or {}).get("id") or "").strip().lower()
    if fid in FRAMEWORKS:
        return fid
    joined = "\n".join(names[:4000])
    if "astrbot/builtin_stars" in joined or "astrbot/core/star" in joined:
        return "astrbot"
    if any(n.startswith("node_modules/@koishijs") for n in names):
        return "koishi"
    if any(n == "lib/plugins/plugin.js" for n in names):
        return "yunzai"
    if any(n.startswith("plugins/") and n.endswith(".py") for n in names):
        return "nonebot2"
    return ""


def extract_plugin_tree(pkg_path: str, framework: str, include_deps: bool) -> tuple:
    """只把需要的插件子树解压到临时目录，返回 (tmpdir, manifest, stats)。"""
    tar = tarfile.open(pkg_path, "r:*")
    try:
        members = tar.getmembers()
        manifest = read_manifest(tar)
        if not framework:
            framework = detect_framework([_norm(m.name) for m in members], manifest)
        roots = list(PLUGIN_ROOTS.get(framework, []))
        extracted, failed = 0, []
        tmpdir = tempfile.mkdtemp(prefix="arkcap-%s-" % (framework or "unknown"))
        for m in members:
            if not m.isfile():
                continue
            rel = _norm(m.name)
            if _bad_member(rel):
                continue
            deps_hit = bool(include_deps and framework == "koishi"
                            and rel.startswith(KOISHI_DEPS_PREFIX))
            hit = any(rel == r or rel.startswith(r + "/") for r in roots)
            if not hit and rel in EXTRA_FILES:
                hit = True
            if not hit and not deps_hit:
                continue
            if not deps_hit and _skip_path(rel):
                continue
            dest = os.path.join(tmpdir, rel.replace("/", os.sep))
            if len(dest) > MAX_PATH_LEN:
                failed.append({"source": rel, "error": "path too long"})
                continue
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                src = tar.extractfile(m)
                if src is None:
                    continue
                with src, open(dest, "wb") as f:
                    shutil.copyfileobj(src, f)
                extracted += 1
            except Exception as exc:  # noqa: BLE001  损坏成员不能拖垮整包
                failed.append({"source": rel, "error": str(exc)[:200]})
        return tmpdir, manifest, {"framework": framework, "roots": roots,
                                  "extracted_files": extracted, "extract_errors": failed}
    finally:
        tar.close()


# ---------------------------------------------------------------------------
# Python：通用 ast 小工具
# ---------------------------------------------------------------------------

def _const_str(node) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _literal_strs(node) -> list:
    """Set/List/Tuple 里的字符串字面量；单个 str 也接受。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    out = []
    if isinstance(node, (ast.Set, ast.List, ast.Tuple)):
        for e in node.elts:
            if isinstance(e, ast.Constant) and isinstance(e.value, str):
                out.append(e.value)
    return out


def _kw(call: ast.Call, name: str):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _doc_line(node) -> str:
    doc = ast.get_docstring(node) or ""
    return _first_line(doc)


# ---------------------------------------------------------------------------
# AstrBot 解析器
# ---------------------------------------------------------------------------

def _astrbot_decorator(dec):
    """解析一个装饰器节点 → dict(cat, recv, name, aliases, desc, line)。"""
    if not isinstance(dec, ast.Call):
        return None
    func = dec.func
    if not isinstance(func, ast.Attribute):
        return None
    attr = func.attr
    # 注册根：filter.command / filter.command_group / filter.regex / filter.llm_tool / filter.on_xxx
    if isinstance(func.value, ast.Name) and func.value.id == "filter":
        if attr in ("command", "command_group"):
            name = _const_str(dec.args[0]) if dec.args else ""
            alias = _literal_strs(_kw(dec, "alias")) if _kw(dec, "alias") is not None else []
            if not alias and len(dec.args) > 2:
                alias = _literal_strs(dec.args[2])
            desc = _const_str(_kw(dec, "desc"))
            return {"cat": attr, "recv": None, "name": name,
                    "aliases": alias, "desc": desc, "line": dec.lineno}
        if attr == "regex":
            pat = _const_str(dec.args[0]) if dec.args else ""
            return {"cat": "regex", "recv": None, "name": pat,
                    "aliases": [], "desc": "", "line": dec.lineno}
        if attr == "llm_tool":
            kw_name = _kw(dec, "name")
            name = _const_str(kw_name) if kw_name is not None else ""
            return {"cat": "llm_tool", "recv": None, "name": name,
                    "aliases": [], "desc": "", "line": dec.lineno}
        if attr.startswith("on_") or attr in ("after_message_sent", "event_message_type"):
            return {"cat": "trigger", "recv": None, "name": attr,
                    "aliases": [], "desc": "", "line": dec.lineno}
        return None
    # 指令组成员：@group.command(...) / @group.group(...)
    if attr in ("command", "group") and isinstance(func.value, ast.Name):
        name = _const_str(dec.args[0]) if dec.args else ""
        alias = _literal_strs(_kw(dec, "alias")) if _kw(dec, "alias") is not None else []
        desc = _const_str(_kw(dec, "desc"))
        return {"cat": "command_group" if attr == "group" else "sub_command",
                "recv": func.value.id, "name": name,
                "aliases": alias, "desc": desc, "line": dec.lineno}
    return None


def parse_astrbot(plugin_dir: str, rel_plugin: str, plugin_kind: str,
                  errors: list, warnings: list, root_dir: str = None,
                  only_files: list = None) -> dict:
    meta = {}
    for name in ("metadata.yaml", "metadata.yml"):
        path = os.path.join(plugin_dir, name)
        if os.path.isfile(path):
            for line in _read_text(path).splitlines():
                m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
                if m and m.group(2).strip():
                    meta[m.group(1)] = m.group(2).strip().strip('"').strip("'")
            break
    pname = meta.get("name") or os.path.basename(plugin_dir)
    pdesc = meta.get("desc") or ""

    py_files = []
    if only_files is not None:
        py_files = list(only_files)
    else:
        for root, dirs, files in os.walk(plugin_dir):
            dirs[:] = [d for d in dirs if d not in SKIP_DIR_PARTS and not d.startswith(".")]
            for f in files:
                if f.endswith(".py"):
                    py_files.append(os.path.join(root, f))
    py_files.sort()

    groups = {}        # 函数名 -> (原始组名, 父组函数名, 行号, 描述)
    file_trees = []
    rel_base = root_dir if root_dir else os.path.dirname(plugin_dir)
    for path in py_files:
        rel = _rel(path, rel_base)

        try:
            text = _read_text(path)
            if len(text) > MAX_FILE_BYTES:
                warnings.append({"kind": "skip_large_file", "source": rel})
                continue
            tree = ast.parse(text, filename=rel)
        except SyntaxError as exc:
            errors.append({"source": rel, "error": "SyntaxError: %s (line %s)" % (exc.msg, exc.lineno)})
            continue
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": rel, "error": str(exc)[:200]})
            continue
        file_trees.append((rel, tree))

    # 第一遍：收集指令组定义（AST 里装饰器在 FunctionDef.decorator_list）
    for _rel_file, tree in file_trees:
        nodes = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in nodes:
            for dec in node.decorator_list:
                info = _astrbot_decorator(dec)
                if info and info["cat"] == "command_group":
                    groups[node.name] = (info["name"], info["recv"], info["line"], _doc_line(node))

    def resolve_group(fn_name: str, depth: int = 0) -> str:
        if depth > 8 or fn_name not in groups:
            return ""
        raw, parent, _line, _desc = groups[fn_name]
        if not parent:
            return raw
        p = resolve_group(parent, depth + 1)
        return (p + " " + raw) if p else ""

    # 第二遍：收集命令 / 子命令 / 触发器 / 工具
    commands, triggers, tools = [], [], []
    for rel, tree in file_trees:
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            doc = _doc_line(node)
            for dec in node.decorator_list:
                info = _astrbot_decorator(dec)
                if not info:
                    continue
                src = "%s:%d" % (rel, info["line"])
                if info["cat"] in ("command", "sub_command"):
                    parent = ""
                    kind = "command"
                    if info["cat"] == "sub_command":
                        parent = resolve_group(info["recv"])
                        if not parent:
                            warnings.append({"kind": "unresolved_group",
                                             "source": src, "group_func": info["recv"]})
                        kind = "sub_command"
                    commands.append({
                        "name": info["name"], "aliases": info["aliases"],
                        "desc": info["desc"] or doc, "source": src, "kind": kind,
                        **({"parent": parent} if parent else {}),
                    })
                elif info["cat"] == "trigger":
                    triggers.append({"kind": info["name"], "source": src})
                elif info["cat"] == "regex":
                    triggers.append({"kind": "regex", "pattern": info["name"], "source": src})
                elif info["cat"] == "llm_tool":
                    tools.append({"name": info["name"] or node.name,
                                  "desc": info["desc"] or doc, "source": src})
    # 指令组自身也是可触发能力（裸组名会打印子指令）
    for fn_name, (raw, parent, line, desc) in groups.items():
        full = resolve_group(fn_name)
        src = ""
        for rel, tree in file_trees:
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == fn_name:
                    src = "%s:%d" % (rel, line)
                    break
        if src:
            commands.append({"name": full or raw, "aliases": [], "desc": desc,
                             "source": src, "kind": "command_group"})

    commands.sort(key=lambda c: (c["source"], c["name"]))
    plugin = {"name": pname, "desc": pdesc, "path": rel_plugin,
              "kind": plugin_kind, "commands": commands}
    if triggers:
        plugin["triggers"] = triggers
    if tools:
        plugin["tools"] = tools
    return plugin


# ---------------------------------------------------------------------------
# NoneBot2 解析器
# ---------------------------------------------------------------------------

NB_EVENT_CALLS = {
    "on_message": "on_message", "on_notice": "on_notice",
    "on_request": "on_request", "on_regex": "on_regex",
    "on_startswith": "on_startswith", "on_keyword": "on_keyword",
    "on_endswith": "on_endswith", "on_fullmatch": "on_fullmatch",
}


def parse_nonebot_plugin(path: str, rel: str, is_pkg: bool,
                         errors: list, warnings: list) -> dict:
    files = []
    if is_pkg:
        for root, dirs, names in os.walk(path):
            dirs[:] = [d for d in dirs if d not in SKIP_DIR_PARTS and not d.startswith(".")]
            for f in names:
                if f.endswith(".py"):
                    files.append(os.path.join(root, f))
    else:
        files = [path]
    files.sort()
    pname = os.path.basename(path.rstrip("/\\"))
    if not is_pkg:
        pname = os.path.splitext(pname)[0]
    pdesc = ""
    commands, triggers = [], []
    handler_docs = {}
    trees = []
    for fp in files:
        if is_pkg:
            r = rel + "/" + _rel(fp, path)
        else:
            r = rel
        try:
            text = _read_text(fp)
            tree = ast.parse(text, filename=r)
        except SyntaxError as exc:
            errors.append({"source": r, "error": "SyntaxError: %s (line %s)" % (exc.msg, exc.lineno)})
            continue
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": r, "error": str(exc)[:200]})
            continue
        if len(text) > MAX_FILE_BYTES:
            warnings.append({"kind": "skip_large_file", "source": r})
            continue
        trees.append((r, tree))
        if not pdesc:
            pdesc = _first_line(ast.get_docstring(tree) or "")

    # 第一遍：matcher 变量 → 处理函数 docstring（@var.handle()）
    for r, tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) \
                        and dec.func.attr == "handle" and isinstance(dec.func.value, ast.Name):
                    handler_docs[dec.func.value.id] = _doc_line(node)

    # 第二遍：模块级赋值 `x = on_command(...)`
    for r, tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            call = node.value
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                continue
            fname = call.func.id
            var = None
            if node.targets and isinstance(node.targets[0], ast.Name):
                var = node.targets[0].id
            src = "%s:%d" % (r, call.lineno)
            if fname == "on_command":
                names, aliases = [], []
                if call.args:
                    a0 = call.args[0]
                    if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
                        names = [a0.value]
                    elif isinstance(a0, (ast.Tuple, ast.List)):
                        vals = _literal_strs(a0)
                        if vals:
                            names, aliases = [vals[0]], vals[1:]
                kw_alias = _kw(call, "aliases")
                if kw_alias is not None:
                    aliases += _literal_strs(kw_alias)
                if names:
                    commands.append({
                        "name": names[0], "aliases": sorted(set(aliases)),
                        "desc": handler_docs.get(var, ""),
                        "source": src, "kind": "command",
                    })
                else:
                    warnings.append({"kind": "dynamic_command", "source": src})
            elif fname in NB_EVENT_CALLS:
                triggers.append({"kind": NB_EVENT_CALLS[fname], "source": src})
    commands.sort(key=lambda c: (c["source"], c["name"]))
    plugin = {"name": pname, "desc": pdesc, "path": rel, "kind": "local", "commands": commands}
    if triggers:
        plugin["triggers"] = triggers
    return plugin


# ---------------------------------------------------------------------------
# Koishi 解析器（正则 + 字面量约束）
# ---------------------------------------------------------------------------

KOISHI_CMD_RE = re.compile(
    r"(?<![\w$.])((?:this\.)?\$?ctx)\.command\(\s*(['\"`])([^'\"`]*?)\2")
KOISHI_ARG_DESC_RE = re.compile(r"^\s*,\s*(['\"`])([^'\"`]*)\1")
KOISHI_ALIAS_RE = re.compile(r"\.alias\(\s*(['\"`])([^'\"`]*?)\1")
KOISHI_DESC_RE = re.compile(r"\.desc\(\s*(['\"`])([^'\"`]*?)\1")


def _koishi_cmd_name(raw: str) -> str:
    raw = raw.strip()
    if not raw:
        return ""
    token = raw.split()[0]
    token = re.split(r"[<\[]", token)[0].strip()
    return token


def _js_leading_comment(text: str) -> str:
    m = re.match(r"\s*/\*\*?(.*?)\*/", text, re.S)
    if not m:
        return ""
    lines = []
    for line in m.group(1).splitlines():
        line = line.strip().lstrip("*").strip()
        if line:
            lines.append(line)
    return lines[0][:200] if lines else ""


def _koishi_js_files(plugin_dir: str, only_files: list = None) -> list:
    """列出插件目录里的 JS/TS 文件；lib/ 与 src/ 同时存在时只取编译产物。"""
    if only_files is not None:
        return sorted(only_files)
    files = []
    for root, dirs, names in os.walk(plugin_dir):
        dirs[:] = [d for d in dirs if d not in SKIP_DIR_PARTS and not d.startswith(".")]
        for f in names:
            if f.endswith((".js", ".cjs", ".mjs", ".ts")):
                files.append(os.path.join(root, f))
    files.sort()
    posix = [f.replace("\\", "/") for f in files]
    if any("/lib/" in f or "/dist/" in f for f in posix):
        files = [f for f, p in zip(files, posix) if "/src/" not in p]
    return files


def parse_koishi_plugin(plugin_dir: str, rel_plugin: str, errors: list,
                        warnings: list, root_dir: str = None,
                        only_files: list = None) -> dict:
    js_files = _koishi_js_files(plugin_dir, only_files)
    pname = os.path.basename(plugin_dir)
    pdesc = ""
    commands = []
    rel_base = root_dir if root_dir else os.path.dirname(plugin_dir)
    for fp in js_files:
        rel = _rel(fp, rel_base)
        try:
            text = _read_text(fp)
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": rel, "error": str(exc)[:200]})
            continue
        if len(text) > MAX_FILE_BYTES:
            warnings.append({"kind": "skip_large_file", "source": rel})
            continue
        if not pdesc:
            pdesc = _js_leading_comment(text)
        matches = list(KOISHI_CMD_RE.finditer(text))
        for idx, m in enumerate(matches):
            raw, quote = m.group(3), m.group(2)
            if quote == "`" and "${" in raw:
                warnings.append({"kind": "dynamic_command", "source": "%s:%d" % (rel, text.count("\n", 0, m.start()) + 1)})
                continue
            name = _koishi_cmd_name(raw)
            if not name:
                continue
            line = text.count("\n", 0, m.start()) + 1
            src = "%s:%d" % (rel, line)
            # 链式别名/描述只属于本条命令：到下一个 ctx.command( 为止
            tail_end = matches[idx + 1].start() if idx + 1 < len(matches) else min(len(text), m.end() + 600)
            tail = text[m.end():tail_end]
            desc = ""
            arg_desc = KOISHI_ARG_DESC_RE.match(tail)
            if arg_desc:
                desc = arg_desc.group(2)
            if KOISHI_DESC_RE.search(tail):
                desc = KOISHI_DESC_RE.search(tail).group(2)
            aliases = sorted({a.group(2) for a in KOISHI_ALIAS_RE.finditer(tail)})
            commands.append({"name": name, "aliases": aliases, "desc": desc,
                             "source": src, "kind": "command"})
    if not pdesc:
        pkg_path = os.path.join(plugin_dir, "package.json")
        if os.path.isfile(pkg_path):
            try:
                pdesc = str(json.loads(_read_text(pkg_path)).get("description") or "")
            except Exception:  # noqa: BLE001  package.json 损坏不影响索引
                pdesc = ""
    commands.sort(key=lambda c: (c["source"], c["name"]))
    return {"name": pname, "desc": pdesc, "path": rel_plugin,
            "kind": "local", "commands": commands}


# ---------------------------------------------------------------------------
# Yunzai 解析器（best effort：只出插件元数据 + rule 触发器）
# ---------------------------------------------------------------------------

class JSScanError(Exception):
    pass


def _regex_allowed(s: str, i: int) -> bool:
    j = i - 1
    while j >= 0 and s[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    return s[j] in "(,=:[!&|?{};>+-*%~^<>"


def _scan_balanced(s: str, start: int, open_ch: str = "{", close_ch: str = "}") -> tuple:
    """从 s[start] == open_ch 开始扫描配平的括号，返回 (inner_start, inner_end)。"""
    depth = 0
    i = start
    n = len(s)
    state = "code"
    while i < n:
        c = s[i]
        nxt = s[i + 1] if i + 1 < n else ""
        if state == "code":
            if c == "/" and nxt == "/":
                state = "line"; i += 2; continue
            if c == "/" and nxt == "*":
                state = "block"; i += 2; continue
            if c in "'\"`":
                state = c; i += 1; continue
            if c == "/" and _regex_allowed(s, i):
                state = "regex"; i += 1; continue
            if c == open_ch:
                depth += 1
            elif c == close_ch:
                depth -= 1
                if depth == 0:
                    return start + 1, i
            i += 1
            continue
        if state == "line":
            if c == "\n":
                state = "code"
            i += 1
            continue
        if state == "block":
            if c == "*" and nxt == "/":
                state = "code"; i += 2; continue
            i += 1
            continue
        if state in "'\"":
            if c == "\\":
                i += 2; continue
            if c == state:
                state = "code"
            i += 1
            continue
        if state == "`":
            if c == "\\":
                i += 2; continue
            if c == "`":
                state = "code"
            i += 1
            continue
        if state == "regex":
            if c == "\\":
                i += 2; continue
            if c == "[":
                state = "regex_class"
            elif c == "/":
                state = "code"; i += 1
                while i < n and s[i].isalpha():
                    i += 1
                continue
            i += 1
            continue
        if state == "regex_class":
            if c == "\\":
                i += 2; continue
            if c == "]":
                state = "regex"
            i += 1
            continue
        i += 1
    raise JSScanError("unbalanced %s at offset %d" % (open_ch, start))


def _obj_str(obj: str, key: str, default: str = "") -> str:
    m = re.search(r"(?:^|[,{\n])\s*%s\s*:\s*([\"'])((?:\\.|(?!\1).)*?)\1" % re.escape(key),
                  obj, re.S)
    return m.group(2) if m else default


def _split_top_objects(arr_inner: str, arr_abs_start: int) -> list:
    """把 `[ {..}, {..} ]` 的内部切成顶层对象原文列表：[(对象内文绝对偏移, 内文)]。"""
    out = []
    i = 0
    while True:
        j = arr_inner.find("{", i)
        if j < 0:
            break
        try:
            inner_start, inner_end = _scan_balanced(arr_inner, j)
        except JSScanError:
            break
        out.append((arr_abs_start + j + 1, arr_inner[inner_start:inner_end]))
        i = inner_end + 1
    return out


YZ_REG_RE = re.compile(
    r"\breg\s*:\s*(?:/((?:\\.|[^/\\])*)/[a-z]*|(['\"`])((?:\\.|(?!\2).)*)\2)")


def _regex_hints(pattern: str) -> list:
    """把简单字面量正则近似还原成候选触发词，仅供帮助展示，不作为命令名。"""
    p = pattern
    if p.startswith("^"):
        p = p[1:]
    if p.endswith("$"):
        p = p[:-1]
    if not p or re.search(r"[\[\]\\+*?{}^$|()]", p):
        return []
    return [p]


def _yz_trigger_from_obj(obj_text: str, obj_abs_start: int, text: str, rel: str) -> dict:
    m = YZ_REG_RE.search(obj_text)
    if not m:
        return {}
    if m.group(1) is not None:
        pattern, is_re = m.group(1), True
    else:
        pattern, is_re = m.group(3), False
    fnc = _obj_str(obj_text, "fnc")
    line = text.count("\n", 0, obj_abs_start + m.start()) + 1
    item = {"kind": "rule", "reg": pattern, "is_regex": is_re,
            "handler": fnc, "source": "%s:%d" % (rel, line)}
    if not is_re and "${" in pattern:
        item["dynamic"] = True          # 模板字符串插值：正则由运行时拼出，无法静态还原
        return item
    hints = _regex_hints(pattern)
    if hints:
        item["hints"] = hints
    return item


def parse_yunzai_plugin(path: str, rel: str, errors: list, warnings: list) -> list:
    try:
        text = _read_text(path)
    except Exception as exc:  # noqa: BLE001
        errors.append({"source": rel, "error": str(exc)[:200]})
        return []
    if len(text) > MAX_FILE_BYTES:
        warnings.append({"kind": "skip_large_file", "source": rel})
        return []
    plugins = []
    # --- 风格 A：class X extends plugin { super({...}) } ---
    class_matches = list(re.finditer(r"class\s+(\w+)\s+extends\s+plugin\b", text))
    for idx, cm in enumerate(class_matches):
        seg_end = class_matches[idx + 1].start() if idx + 1 < len(class_matches) else len(text)
        seg = text[cm.start():seg_end]
        super_m = re.search(r"super\(\s*\{", seg)
        body = ""
        if super_m:
            try:
                _is, ie = _scan_balanced(text, cm.start() + super_m.end() - 1)
                body = text[_is:ie]
            except JSScanError as exc:
                errors.append({"source": "%s:%d" % (rel, text.count("\n", 0, cm.start()) + 1),
                               "error": "JS scan: %s" % exc})
        name = _obj_str(body, "name")
        desc = _obj_str(body, "dsc")
        rules = []
        if body:
            rm = re.search(r"\brule\s*:\s*\[", body)
            if rm:
                lb = _is + rm.end() - 1
                try:
                    _rs, re_end = _scan_balanced(text, lb, "[", "]")
                except JSScanError as exc:
                    errors.append({"source": "%s:%d" % (rel, text.count("\n", 0, lb) + 1),
                                   "error": "JS scan: %s" % exc})
                    _rs = re_end = None
                if _rs is not None:
                    arr_inner = text[_rs:re_end]
                    for obj_abs, obj in _split_top_objects(arr_inner, _rs):
                        item = _yz_trigger_from_obj(obj, obj_abs, text, rel)
                        if not item:
                            continue
                        if item.pop("dynamic", False):
                            warnings.append({"kind": "dynamic_rule",
                                             "source": item["source"],
                                             "reg": item["reg"][:120]})
                            continue
                        rules.append(item)
        plugins.append({
            "name": name or cm.group(1), "desc": desc, "path": rel,
            "kind": "local", "style": "class", "rules": rules, "commands": [],
        })
    # --- 风格 B：#miao App.init()/app.reg() 动态注册 ---
    if not plugins and ("App.init(" in text or "app.reg(" in text):
        init = ""
        im = re.search(r"App\.init\(\s*\{", text)
        if im:
            try:
                _is, ie = _scan_balanced(text, im.end() - 1)
                init = text[_is:ie]
            except JSScanError:
                init = ""
        name = _obj_str(init, "name") or _obj_str(init, "id")
        desc = _obj_str(init, "desc")
        rules = []
        for m in re.finditer(r"\brule\s*:\s*/((?:\\.|[^/\\])*)/[a-z]*", text):
            line = text.count("\n", 0, m.start()) + 1
            pattern = m.group(1)
            item = {"kind": "rule", "reg": pattern, "is_regex": True,
                    "handler": "", "source": "%s:%d" % (rel, line)}
            hints = _regex_hints(pattern)
            if hints:
                item["hints"] = hints
            rules.append(item)
        plugins.append({"name": name or "miao-app", "desc": desc, "path": rel,
                        "kind": "local", "style": "miao-app", "rules": rules,
                        "commands": []})
        warnings.append({"kind": "dynamic_plugin_style", "source": rel,
                         "note": "#miao App.init/app.reg 动态注册，只能近似提取 rule 正则"})
    if not plugins:
        warnings.append({"kind": "no_plugin_def", "source": rel})
    return plugins


# ---------------------------------------------------------------------------
# 框架插件发现 + 解析调度
# ---------------------------------------------------------------------------

def collect_plugins(root_dir: str, framework: str, include_deps: bool,
                    errors: list, warnings: list) -> dict:
    plugins = []
    files_scanned = 0

    def count_files(path):
        n = 0
        for r, dirs, fs in os.walk(path):
            dirs[:] = [d for d in dirs if d not in SKIP_DIR_PARTS and not d.startswith(".")]
            n += len(fs)
        return n

    if framework == "astrbot":
        for root_name, kind in (("astrbot/builtin_stars", "builtin"),
                                ("data/plugins", "installed")):
            base = os.path.join(root_dir, root_name.replace("/", os.sep))
            if not os.path.isdir(base):
                continue
            for entry in sorted(os.listdir(base)):
                full = os.path.join(base, entry)
                rel = _rel(full, root_dir)
                if os.path.isdir(full):
                    plugins.append(parse_astrbot(full, rel, kind, errors, warnings, root_dir=root_dir))
                    files_scanned += count_files(full)
                elif entry.endswith(".py"):
                    plugins.append(parse_astrbot_file(full, rel, kind, errors, warnings, root_dir))
                    files_scanned += 1
    elif framework == "nonebot2":
        base = os.path.join(root_dir, "plugins")
        if os.path.isdir(base):
            for entry in sorted(os.listdir(base)):
                full = os.path.join(base, entry)
                rel = _rel(full, root_dir)
                if os.path.isdir(full):
                    if entry.startswith(("_", ".")):
                        continue
                    plugins.append(parse_nonebot_plugin(full, rel, True, errors, warnings))
                    files_scanned += count_files(full)
                elif entry.endswith(".py") and not entry.startswith("_"):
                    plugins.append(parse_nonebot_plugin(full, rel, False, errors, warnings))
                    files_scanned += 1
    elif framework == "koishi":
        base = os.path.join(root_dir, "plugins")
        if os.path.isdir(base):
            for entry in sorted(os.listdir(base)):
                full = os.path.join(base, entry)
                rel = _rel(full, root_dir)
                if os.path.isdir(full):
                    plugins.append(parse_koishi_plugin(full, rel, errors, warnings, root_dir=root_dir))
                    files_scanned += count_files(full)
                elif entry.endswith((".js", ".cjs", ".mjs", ".ts")):
                    plugins.append(parse_koishi_file(full, rel, errors, warnings, root_dir))
                    files_scanned += 1
        if include_deps:
            nm = os.path.join(root_dir, "node_modules", "@koishijs")
            if os.path.isdir(nm):
                for entry in sorted(os.listdir(nm)):
                    if not entry.startswith("plugin-"):
                        continue
                    full = os.path.join(nm, entry)
                    if not os.path.isdir(full):
                        continue
                    rel = _rel(full, root_dir)
                    plugins.append(parse_koishi_plugin(full, rel, errors, warnings, root_dir=root_dir))
                    files_scanned += count_files(full)
    elif framework == "yunzai":
        base = os.path.join(root_dir, "plugins")
        if os.path.isdir(base):
            for root, dirs, fs in os.walk(base):
                dirs[:] = sorted(d for d in dirs
                                 if d not in SKIP_DIR_PARTS and not d.startswith("."))
                rel_dir = _rel(root, base)
                top = rel_dir.split("/")[0] if rel_dir not in (".", "") else ""
                if top == "adapter":
                    continue                      # 适配器不是能力插件
                for f in sorted(fs):
                    if not f.endswith((".js", ".cjs", ".mjs", ".ts")):
                        continue
                    full = os.path.join(root, f)
                    rel = _rel(full, root_dir)
                    got = parse_yunzai_plugin(full, rel, errors, warnings)
                    plugins.extend(got)
                    files_scanned += 1
    return {"plugins": plugins, "files_scanned": files_scanned}


def parse_astrbot_file(path: str, rel: str, kind: str, errors: list,
                       warnings: list, root_dir: str = None) -> dict:
    """单文件 AstrBot 插件（少见）：只解析该文件，不解析同目录其它插件。"""
    plugin = parse_astrbot(os.path.dirname(path), rel, kind, errors, warnings,
                           root_dir=root_dir, only_files=[path])
    plugin["name"] = os.path.splitext(os.path.basename(path))[0]
    return plugin


def parse_koishi_file(path: str, rel: str, errors: list,
                      warnings: list, root_dir: str = None) -> dict:
    tmp = parse_koishi_plugin(os.path.dirname(path), os.path.dirname(rel), errors,
                              warnings, root_dir=root_dir, only_files=[path])
    tmp["name"] = os.path.splitext(os.path.basename(path))[0]
    tmp["path"] = rel
    return tmp


# ---------------------------------------------------------------------------
# 汇总 + CLI
# ---------------------------------------------------------------------------

def count_raw_sites(root_dir: str, framework: str, include_deps: bool) -> dict:
    """用宽松正则独立数"候选点"，和解析结果对比可估召回率（只读文本，不执行）。"""
    cmd_sites = trig_sites = 0
    bases = []
    if framework == "astrbot":
        bases = [os.path.join(root_dir, "data", "plugins"),
                 os.path.join(root_dir, "astrbot", "builtin_stars")]
        exts, pat = (".py",), RAW_PATTERNS["astrbot"]
    elif framework == "nonebot2":
        bases = [os.path.join(root_dir, "plugins")]
        exts, pat = (".py",), RAW_PATTERNS["nonebot2"]
    elif framework == "koishi":
        groups = []      # [(插件目录, 是否单文件)]
        pbase = os.path.join(root_dir, "plugins")
        if os.path.isdir(pbase):
            for entry in sorted(os.listdir(pbase)):
                full = os.path.join(pbase, entry)
                if os.path.isdir(full):
                    groups.append(full)
                elif entry.endswith((".js", ".cjs", ".mjs", ".ts")):
                    groups.append(full)
        if include_deps:
            nm = os.path.join(root_dir, "node_modules", "@koishijs")
            if os.path.isdir(nm):
                groups += [os.path.join(nm, e) for e in sorted(os.listdir(nm))
                           if e.startswith("plugin-") and os.path.isdir(os.path.join(nm, e))]
        for g in groups:
            files = _koishi_js_files(g) if os.path.isdir(g) else [g]
            for fp in files:
                cmd_sites += len(RAW_PATTERNS["koishi"].findall(_read_text(fp)))
        return {"raw_command_sites": cmd_sites, "raw_trigger_sites": 0}
    elif framework == "yunzai":
        base = os.path.join(root_dir, "plugins")
        adapter = os.path.join(base, "adapter") + os.sep
        if os.path.isdir(base):
            for root, dirs, files in os.walk(base):
                dirs[:] = [d for d in dirs if d not in SKIP_DIR_PARTS and not d.startswith(".")]
                if root == adapter or root.startswith(adapter):
                    continue
                for f in files:
                    if not f.endswith((".js", ".cjs", ".mjs", ".ts")):
                        continue
                    text = _read_text(os.path.join(root, f))
                    trig_sites += len(RAW_PATTERNS["yunzai_trigger"].findall(text))
                    trig_sites += len(RAW_PATTERNS["yunzai_miao"].findall(text))
        return {"raw_command_sites": 0, "raw_trigger_sites": trig_sites}
    for base in bases:
        if not os.path.isdir(base):
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in SKIP_DIR_PARTS and not d.startswith(".")]
            for f in files:
                if not f.endswith(exts):
                    continue
                cmd_sites += len(pat.findall(_read_text(os.path.join(root, f))))
    return {"raw_command_sites": cmd_sites, "raw_trigger_sites": trig_sites}


def build_index(pkg_path: str, framework: str = "", include_deps: bool = False,
                keep_extract: bool = False) -> dict:
    started = time.time()
    if not os.path.isfile(pkg_path):
        raise FileNotFoundError("fwpkg 不存在：%s" % pkg_path)
    tmpdir, manifest, ex = extract_plugin_tree(pkg_path, framework, include_deps)
    fw = ex["framework"]
    if not fw:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise ValueError("无法识别框架，请用 --framework 指定：%s" % ", ".join(FRAMEWORKS))

    errors = list(ex.get("extract_errors") or [])
    warnings = []
    try:
        data = collect_plugins(tmpdir, fw, include_deps, errors, warnings)
        raw = count_raw_sites(tmpdir, fw, include_deps)
    finally:
        if not keep_extract:
            shutil.rmtree(tmpdir, ignore_errors=True)
        else:
            sys.stderr.write("[cap_index] 解包目录保留：%s\n" % tmpdir)

    plugins = []
    for p in data["plugins"]:
        p = {k: v for k, v in p.items() if v not in (None, "", [])}
        p.setdefault("commands", [])
        p["desc"] = p.get("desc", "")
        plugins.append(p)
    plugins.sort(key=lambda p: (p.get("path", ""), p.get("name", "")))

    total_commands = sum(len(p.get("commands", [])) for p in plugins)
    total_triggers = sum(len(p.get("triggers", [])) for p in plugins)
    total_tools = sum(len(p.get("tools", [])) for p in plugins)
    total_rules = sum(len(p.get("rules", [])) for p in plugins)

    stats = {
        "files_scanned": data["files_scanned"],
        "command_sites": total_commands,
        "trigger_sites": total_triggers,
        "rule_sites": total_rules,
        "raw_command_sites": raw["raw_command_sites"],
        "raw_trigger_sites": raw["raw_trigger_sites"],
        "include_deps": bool(include_deps),
        "index_version": INDEX_VERSION,
    }
    return {
        "framework": fw,
        "generated_at": _now_iso(),
        "source": {
            "path": os.path.abspath(pkg_path),
            "size": os.path.getsize(pkg_path),
            "sha256": _sha256(pkg_path),
            "manifest": {k: manifest.get(k) for k in ("id", "name", "version", "kind") if manifest.get(k)},
        },
        "plugins": plugins,
        "total_plugins": len(plugins),
        "total_commands": total_commands,
        "total_triggers": total_triggers,
        "total_tools": total_tools,
        "total_rules": total_rules,
        "parse_errors": len(errors),
        "errors": errors,
        "warnings": warnings,
        "stats": stats,
        "elapsed_ms": int((time.time() - started) * 1000),
    }


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001  老 Python / 特殊管道忽略
        pass
    ap = argparse.ArgumentParser(
        description="静态解析框架 fwpkg，生成宿主端能力索引 JSON（不执行任何插件代码）")
    ap.add_argument("pkg", help="fwpkg 路径（tar.gz）")
    ap.add_argument("-o", "--output", help="输出 JSON 路径；缺省打印到 stdout")
    ap.add_argument("--framework", choices=FRAMEWORKS, default="",
                    help="强制指定框架，缺省读 manifest.json 的 id")
    ap.add_argument("--include-deps", action="store_true",
                    help="Koishi 额外扫描 node_modules/@koishijs/plugin-*（对照实验用，默认关）")
    ap.add_argument("--keep", action="store_true", help="保留临时解包目录")
    ap.add_argument("--indent", type=int, default=2, help="JSON 缩进，默认 2")
    args = ap.parse_args(argv)

    try:
        index = build_index(args.pkg, args.framework, args.include_deps, args.keep)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write("[cap_index] 失败：%s\n" % exc)
        return 2
    text = json.dumps(index, ensure_ascii=False, indent=args.indent)
    if args.output:
        out = os.path.abspath(args.output)
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text + "\n")
        summary = ("[cap_index] %-8s plugins=%d commands=%d triggers=%d "
                   "parse_errors=%d elapsed=%dms -> %s") % (
            index["framework"], index["total_plugins"], index["total_commands"],
            index["total_triggers"], index["parse_errors"],
            index["elapsed_ms"], out)
        print(summary)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
