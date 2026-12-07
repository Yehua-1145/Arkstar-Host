#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Arkstar Host - AstrBot 插件市场宿主端（纯标准库，无第三方依赖）。

依据 docs/astrbot-market-recon.md（AstrBot 4.26.7 源码实证）：
  · 市场索引：GET https://api.soulter.top/astrbot/plugins（约 3.7MB，顶层 dict，
    键 = 市场 id，`$meta` 除外），本地缓存 files/aibot/market_astrbot.json（30 分钟）。
  · 安装：POST http://127.0.0.1:6185/api/v1/plugins/install/github，
    body 带 install_method="market" + market_plugin_id，AstrBot 自己回查市场取 repo/
    download_url，下载 zip 解压到 data/plugins 并热加载（同步长请求，无 job id）。
  · 卸载：DELETE /api/v1/plugins/by-id?plugin_id=<插件 metadata 的 name>。
  · 鉴权：读 AstrBot data/cmd_config.json 的 dashboard.jwt_secret，纯标准库自签
    HS256 JWT（header {"alg":"HS256","typ":"JWT"}，
    payload {"username": <dashboard.username 或 "arkstar">, "exp": now+3600}）；
    AstrBot 用 pyjwt 以同一 secret 验签，签名通过即给 plugin scope 全权限。

本模块不做 HTTP 服务：HTTP 入口在 webui.py 的 /api/market/astrbot/*。
所有函数失败都返回结构化 dict（不抛异常）：
    {"ok": False, "code": "...", "error": "人话原因"}
成功形状见各函数 docstring。

路径推导（部署时本文件在 files/aibot/）：
    APP_DIR          = files/aibot            （BOTAGENT_HOME_ROOT 存在时 = <home>/aibot）
    ASTRBOT_DATA_DIR = files/frameworks/astrbot/data
    市场索引缓存      = files/aibot/market_astrbot.json（TTL 30 分钟）
自测/调试可用环境变量覆盖：
    BOTAGENT_ASTRBOT_DATA    AstrBot 数据目录
    BOTAGENT_ASTRBOT_BASE    AstrBot 面板地址（默认读 .state.json 端口，否则 6185）
    BOTAGENT_MARKET_CACHE    索引缓存文件路径
"""

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# ---------------------------------------------------------------- 路径与常量
_HERE = os.path.dirname(os.path.abspath(__file__))
_ENV_HOME = (os.environ.get("BOTAGENT_HOME_ROOT") or "").strip()
APP_DIR = os.path.realpath(os.path.join(_ENV_HOME, "aibot")) if _ENV_HOME else _HERE
FILES_ROOT = os.path.dirname(APP_DIR)


def _pick_astrbot_data_dir():
    """AstrBot 数据目录：显式环境变量 > 规范位置（存在则用）> 规范位置（默认）。"""
    env = (os.environ.get("BOTAGENT_ASTRBOT_DATA") or "").strip()
    if env:
        return os.path.realpath(os.path.abspath(env))
    for parts in (("frameworks", "astrbot", "data"),
                  ("frameworks", "astrbot", "root", "data")):
        cand = os.path.join(FILES_ROOT, *parts)
        if os.path.isdir(cand):
            return os.path.realpath(cand)
    return os.path.realpath(os.path.join(FILES_ROOT, "frameworks", "astrbot", "data"))


ASTRBOT_DATA_DIR = _pick_astrbot_data_dir()
CACHE_PATH = ((os.environ.get("BOTAGENT_MARKET_CACHE") or "").strip()
              or os.path.join(APP_DIR, "market_astrbot.json"))

MARKET_URL = "https://api.soulter.top/astrbot/plugins"
REGISTRY_URL = "https://api.soulter.top/astrbot/plugins"

MARKET_TIMEOUT = 20          # 市场索引请求超时（秒）
MIN_FETCH_INTERVAL = 60.0   # 合规自律：两次联网抓取至少间隔 60 秒
_LAST_ATTEMPT = [0.0]      # 上次联网抓取尝试时间（无论成功失败）
INSTALL_TIMEOUT = 180        # 安装是同步长请求（下 zip + pip 依赖），必须长超时
UNINSTALL_TIMEOUT = 60       # 卸载正常很快，给 60s 余量
CACHE_TTL = 30 * 60          # 市场索引缓存 30 分钟
DEFAULT_PAGE_SIZE = 30
MAX_PAGE_SIZE = 100
CACHE_VERSION = 1

# 搜索结果只回这 12 个精简字段（与调研文档/接口约定一致）
COMPACT_FIELDS = (
    "market_id", "name", "display_name", "author", "desc", "version",
    "stars", "download_count", "repo", "download_url", "astrbot_version",
    "category",
    # v1.1：市场卡片「已安装」状态（由 _with_installed 填充）
    "installed", "installed_version",
)


def _detect_astrbot_base():
    """AstrBot 面板地址：环境变量 > .state.json 实际端口 > 默认 6185。

    框架规范里端口冲突会 +1 递推并存进 files/frameworks/astrbot/.state.json，
    所以宿主要优先用实际端口，别死磕 6185。
    """
    env = (os.environ.get("BOTAGENT_ASTRBOT_BASE") or "").strip()
    if env:
        return env.rstrip("/")
    state_path = os.path.join(FILES_ROOT, "frameworks", "astrbot", ".state.json")
    state = {}
    try:
        with open(state_path, "r", encoding="utf-8-sig") as f:
            state = json.load(f)
    except Exception:
        state = {}
    ports = state.get("ports") if isinstance(state, dict) else None
    for cand in (
        state.get("port") if isinstance(state, dict) else None,
        ports.get("webui") if isinstance(ports, dict) else None,
        state.get("webui_port") if isinstance(state, dict) else None,
    ):
        try:
            port = int(cand or 0)
        except (TypeError, ValueError):
            port = 0
        if 0 < port < 65536:
            return "http://127.0.0.1:%d" % port
    return "http://127.0.0.1:6185"


ASTRBOT_BASE = _detect_astrbot_base()

# ---------------------------------------------------------------- 小工具
_LOCK = threading.RLock()
# 内存里只保留「解析 + 归一化后」的结果，3.7MB 原始索引只在刷新时解析一次。
_MEM = {"items": None, "by_id": None, "fetched_at": 0.0}


def _s(value):
    """任意值 -> 去首尾空白的 str（None -> ""）。"""
    if value is None:
        return ""
    return str(value).strip()


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _to_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return default


def _err(code, error, **extra):
    out = {"ok": False, "code": code, "error": error}
    out.update(extra)
    return out


def reset_cache(remove_disk=False):
    """清空内存缓存（自测/调试用）；remove_disk=True 时连磁盘缓存一起删。"""
    with _LOCK:
        _MEM["items"] = None
        _MEM["by_id"] = None
        _MEM["fetched_at"] = 0.0
        if remove_disk:
            try:
                os.remove(CACHE_PATH)
            except OSError:
                pass


# ---------------------------------------------------------------- 市场索引
def _normalize_plugin(market_id, raw):
    """把市场原始条目归一化成宿主内部结构（保存一次，后续搜索/详情复用）。"""
    name = _s(raw.get("name")) or market_id.rsplit("/", 1)[-1]
    display_name = _s(raw.get("display_name")) or name
    tags = raw.get("tags")
    if not isinstance(tags, list):
        tags = []
    return {
        "market_id": market_id,
        "name": name,
        "display_name": display_name,
        "author": _s(raw.get("author")),
        "desc": _s(raw.get("desc")) or _s(raw.get("description")),
        "version": _s(raw.get("version")),
        "stars": _to_int(raw.get("stars")),
        "download_count": _to_int(raw.get("download_count")),
        "repo": _s(raw.get("repo")),
        "download_url": _s(raw.get("download_url")),
        "astrbot_version": _s(raw.get("astrbot_version")),
        "category": _s(raw.get("category")),
        # 仅详情页用，搜索不回传（避免列表响应膨胀）
        "tags": [str(t) for t in tags if _s(t)],
        "logo": _s(raw.get("logo")),
        "updated_at": _s(raw.get("updated_at")),
        "changelog_url": _s(raw.get("changelog_url")),
    }


def _normalize_index(data):
    """顶层 dict（键=市场 id）-> 归一化条目列表；保留市场原顺序。"""
    if not isinstance(data, dict):
        raise ValueError("市场索引顶层不是 dict")
    items = []
    seen = set()
    for key, raw in data.items():
        if not isinstance(key, str) or key.startswith("$"):
            continue
        if not isinstance(raw, dict):
            continue
        market_id = key.strip()
        if not market_id or market_id in seen:
            continue
        seen.add(market_id)
        items.append(_normalize_plugin(market_id, raw))
    if not items:
        raise ValueError("市场索引里没有可用插件条目")
    return items


def _set_memory(fetched_at, items):
    _MEM["items"] = items
    _MEM["by_id"] = {it["market_id"]: it for it in items}
    _MEM["fetched_at"] = float(fetched_at or 0.0)


def _memory_items():
    items = _MEM.get("items")
    return items if isinstance(items, list) else None


def _memory_age(now=None):
    now = time.time() if now is None else now
    return now - float(_MEM.get("fetched_at") or 0.0)


def _write_cache(fetched_at, items):
    """原子写磁盘缓存；缓存失败不影响业务（下次照样联网）。"""
    payload = {
        "version": CACHE_VERSION,
        "fetched_at": float(fetched_at),
        "source": MARKET_URL,
        "count": len(items),
        "items": items,
    }
    tmp = CACHE_PATH + ".tmp"
    try:
        parent = os.path.dirname(CACHE_PATH)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        raw = json.dumps(payload, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, CACHE_PATH)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _read_cache():
    """读磁盘缓存；不存在/损坏/版本不符都返回 None。"""
    try:
        with open(CACHE_PATH, "r", encoding="utf-8-sig") as f:
            payload = json.load(f)
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("version") != CACHE_VERSION:
        return None
    fetched_at = payload.get("fetched_at")
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return None
    items = []
    seen = set()
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        market_id = _s(it.get("market_id"))
        if not market_id or market_id in seen:
            continue
        seen.add(market_id)
        items.append(it)
    if not items:
        return None
    try:
        fetched_at = float(fetched_at or 0.0)
    except (TypeError, ValueError):
        fetched_at = 0.0
    return fetched_at, items


def _net_error(exc):
    """把市场索引的异常翻译成 (code, 中文原因)。"""
    if isinstance(exc, urllib.error.HTTPError):
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        return ("http_error",
                "市场索引返回 HTTP %d：%s" % (exc.code, detail or exc.reason))
    if isinstance(exc, TimeoutError):
        return ("timeout",
                "市场索引请求超时（%ss）：%s" % (MARKET_TIMEOUT, MARKET_URL))
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, TimeoutError):
            return ("timeout",
                    "市场索引请求超时（%ss）：%s" % (MARKET_TIMEOUT, MARKET_URL))
        return ("network_error",
                "无法连接市场索引（%s）：%s" % (MARKET_URL, reason or exc))
    if isinstance(exc, (json.JSONDecodeError, ValueError)):
        return ("bad_response", "市场索引格式无法解析：%s" % (str(exc)[:200],))
    if isinstance(exc, OSError):
        return ("network_error",
                "无法连接市场索引（%s）：%s" % (MARKET_URL, exc))
    return ("unknown", "市场索引获取失败：%s: %s"
            % (type(exc).__name__, str(exc)[:200]))


def _fetch_remote():
    """联网拉市场索引并解析归一化；异常向上抛给 fetch_index 翻译。"""
    req = urllib.request.Request(
        MARKET_URL,
        headers={"Accept": "application/json",
                 "User-Agent": "ArkstarHost/1.0 (AstrBotPluginMarket)"},
        method="GET")
    with urllib.request.urlopen(req, timeout=MARKET_TIMEOUT) as resp:
        raw = resp.read()
        status = int(getattr(resp, "status", 200) or 200)
    if status != 200:
        raise urllib.error.HTTPError(MARKET_URL, status,
                                     "unexpected status", {}, None)
    data = json.loads(raw.decode("utf-8-sig"))
    items = _normalize_index(data)
    return items, time.time()


def fetch_index(force=False):
    """取市场索引（带 30 分钟缓存 + 磁盘缓存 + 失败回退）。

    force=True 忽略 TTL 强制联网（失败时仍回退旧缓存）。
    成功: {"ok": True, "items": [归一化条目...], "count": N,
           "cached": bool, "stale": bool, "fetched_at": ts}
          stale=True 表示联网刷新失败、这是旧缓存（带 "warning" 说明）。
    失败: {"ok": False, "code": "timeout|http_error|network_error|bad_response|unknown",
           "error": "...", "items": []}
    """
    with _LOCK:
        now = time.time()
        if not force:
            items = _memory_items()
            if items is not None and _memory_age(now) <= CACHE_TTL:
                return _index_result(items, cached=True)
            if items is None:
                disk = _read_cache()
                if disk is not None:
                    _set_memory(disk[0], disk[1])
                    if _memory_age() <= CACHE_TTL:
                        return _index_result(disk[1], cached=True)
        # 合规自律：距上次联网尝试不足 MIN_FETCH_INTERVAL 时，直接复用缓存
        if now - _LAST_ATTEMPT[0] < MIN_FETCH_INTERVAL:
            cached_items = _memory_items()
            if cached_items is not None:
                return _index_result(cached_items, cached=True)
        _LAST_ATTEMPT[0] = now
        try:
            items, fetched_at = _fetch_remote()
        except Exception as exc:  # noqa: BLE001 - 全部翻译成结构化错误
            code, message = _net_error(exc)
            fallback = _memory_items()
            fallback_at = float(_MEM.get("fetched_at") or 0.0)
            if fallback is None:
                disk = _read_cache()
                if disk is not None:
                    _set_memory(disk[0], disk[1])
                    fallback = disk[1]
                    fallback_at = disk[0]
            if fallback is not None:
                return _index_result(
                    fallback, cached=True, stale=True, fetched_at=fallback_at,
                    warning="市场索引刷新失败，已使用本地缓存：%s" % message)
            return _err(code, message, items=[])
        _set_memory(fetched_at, items)
        _write_cache(fetched_at, items)
        return _index_result(items, cached=False, fetched_at=fetched_at)


def _index_result(items, *, cached, stale=False, fetched_at=None, warning=""):
    if fetched_at is None:
        fetched_at = float(_MEM.get("fetched_at") or 0.0)
    out = {
        "ok": True,
        "items": items,
        "count": len(items),
        "cached": bool(cached),
        "stale": bool(stale),
        "fetched_at": fetched_at,
    }
    if warning:
        out["warning"] = warning
    return out


def _find_cached(market_id):
    """在已解析的索引里按 market_id 精确查（大小写不敏感兜底）。"""
    by_id = _MEM.get("by_id") or {}
    if market_id in by_id:
        return by_id[market_id]
    lower = market_id.lower()
    for key, item in by_id.items():
        if key.lower() == lower:
            return item
    return None


def _compact(item):
    return {key: item.get(key, "") for key in COMPACT_FIELDS}


def search(q="", page=1, page_size=DEFAULT_PAGE_SIZE):
    """在索引里按 name/display_name/author/desc 模糊搜索并分页。

    成功: {"ok": True, "total": N, "page": P, "page_size": PS,
           "items": [12 个精简字段 + installed/installed_version...],
           "cached": bool, "stale": bool,
           ["warning": "..."]}
    失败: 透传 fetch_index 的结构化错误，并补 total=0 / 空 items。
    """
    idx = fetch_index()
    if not idx.get("ok"):
        out = dict(idx)
        out.update({"total": 0, "page": 1, "page_size": DEFAULT_PAGE_SIZE,
                    "items": []})
        return out
    items = idx.get("items") or []
    keyword = _s(q).lower()
    if keyword:
        matched = [
            it for it in items
            if keyword in _s(it.get("name")).lower()
            or keyword in _s(it.get("display_name")).lower()
            or keyword in _s(it.get("author")).lower()
            or keyword in _s(it.get("desc")).lower()
        ]
    else:
        matched = items
    page = max(1, _to_int(page, 1))
    page_size = _to_int(page_size, DEFAULT_PAGE_SIZE)
    if page_size < 1:
        page_size = DEFAULT_PAGE_SIZE
    if page_size > MAX_PAGE_SIZE:
        page_size = MAX_PAGE_SIZE
    start = (page - 1) * page_size
    imap = installed_map()
    out = {
        "ok": True,
        "total": len(matched),
        "page": page,
        "page_size": page_size,
        "items": [_with_installed(_compact(it), imap)
                  for it in matched[start:start + page_size]],
        "cached": bool(idx.get("cached")),
        "stale": bool(idx.get("stale")),
    }
    if idx.get("warning"):
        out["warning"] = idx["warning"]
    return out


def detail(market_id):
    """单个插件详情（比列表多 tags/logo/updated_at/changelog_url + installed 字段）。

    成功: {"ok": True, "item": {...}, "cached": bool}
    失败: {"ok": False, "code": "bad_request|not_found|...", "error": "..."}
    """
    market_id = _s(market_id)
    if not market_id:
        return _err("bad_request", "缺 market_id")
    idx = fetch_index()
    if not idx.get("ok"):
        return idx
    item = _find_cached(market_id)
    if item is None:
        return _err("not_found", "市场索引中未找到插件：%s" % market_id)
    return {"ok": True,
            "item": _with_installed(dict(item), installed_map()),
            "cached": bool(idx.get("cached"))}


# ---------------------------------------------------------------- 已装插件
_YAML_LINE_RE = re.compile(r"^([A-Za-z0-9_]+)\s*:\s*(.*)$")


def _yaml_unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        inner = value[1:-1]
        if value[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\n", "\n")
            inner = inner.replace("\\\\", "\\")
        else:
            inner = inner.replace("''", "'")
        return inner
    cut = value.find(" #")
    if cut >= 0:
        value = value[:cut].rstrip()
    if value in ("null", "~", "None"):
        return ""
    return value


def _parse_simple_yaml(text):
    """只解析插件 metadata.yaml 的一层 key: value（标准库没有 yaml）。

    AstrBot 插件元数据就是扁平标量（name/desc/author/version/display_name/
    repo/astrbot_version...），足够用；未知嵌套结构跳过即可。
    """
    out = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = _YAML_LINE_RE.match(line)
        if not match:
            continue
        key = match.group(1)
        value = match.group(2).strip()
        if value in ("|", ">", "|-", ">-", "|+", ">+"):
            block = []
            while i < len(lines) and (not lines[i].strip()
                                      or lines[i][:1] in (" ", "\t")):
                block.append(lines[i].strip())
                i += 1
            joiner = " " if value.startswith(">") else "\n"
            out[key] = joiner.join(part for part in block if part).strip()
            continue
        out[key] = _yaml_unquote(value)
    return out


def _read_plugin_metadata(plugin_dir):
    """读插件目录的 metadata.yaml / metadata.yml（旧包兼容 metadata.json）。"""
    for fname in ("metadata.yaml", "metadata.yml"):
        path = os.path.join(plugin_dir, fname)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                text = f.read(256 * 1024)
            meta = _parse_simple_yaml(text)
            if isinstance(meta, dict):
                return {k: v for k, v in meta.items() if isinstance(v, str)}
        except Exception:
            return {}
    path = os.path.join(plugin_dir, "metadata.json")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                meta = json.load(f)
            if isinstance(meta, dict):
                return {k: _s(v) for k, v in meta.items()
                        if isinstance(v, (str, int, float))}
        except Exception:
            return {}
    return {}


_INST_CACHE = {"at": 0.0, "mtime": 0.0, "data": None, "map": None}
_INST_TTL = 30.0


def _installed_uncached():
    """读 AstrBot 数据目录的 data/plugins/ 列举已装插件（目录列举 + metadata）。

    成功: {"ok": True, "available": bool, "items": [...], "dir": "...",
           "plugins_dir": "...", ["warning": "..."]}
          available=False 表示没找到 AstrBot 数据目录/插件目录（未安装或未初始化）。
    """
    data_dir = ASTRBOT_DATA_DIR
    plugins_dir = os.path.join(data_dir, "plugins")
    out = {
        "ok": True,
        "available": os.path.isdir(plugins_dir),
        "items": [],
        "dir": data_dir,
        "plugins_dir": plugins_dir,
    }
    if not out["available"]:
        out["warning"] = ("未找到 AstrBot 插件目录（AstrBot 未安装或未初始化）：%s"
                          % plugins_dir)
        return out
    try:
        names = sorted(os.listdir(plugins_dir), key=lambda n: n.lower())
    except OSError as exc:
        out["available"] = False
        out["warning"] = "读取 AstrBot 插件目录失败：%s" % exc
        return out
    # 可共享能力预检（命令注册扫描，60 秒缓存）：只在拿到结果时补字段，
    # 扫描失败/目录不可用时静默缺省，前端据此不显示 tag（不误报「无命令」）。
    try:
        share = share_scan().get("plugins") or {}
    except Exception:
        share = {}
    if not isinstance(share, dict):
        share = {}
    items = []
    for name in names:
        if name.startswith(".") or name == "__pycache__":
            continue
        path = os.path.join(plugins_dir, name)
        if not os.path.isdir(path):
            continue
        meta = _read_plugin_metadata(path)
        plugin_name = _s(meta.get("name")) or name
        entry = {
            "plugin_id": plugin_name,
            "dir": name,
            "name": plugin_name,
            "display_name": _s(meta.get("display_name")) or plugin_name,
            "author": _s(meta.get("author")),
            "version": _s(meta.get("version")),
            "desc": _s(meta.get("desc")) or _s(meta.get("short_desc")),
            "repo": _s(meta.get("repo")),
            "astrbot_version": _s(meta.get("astrbot_version")),
            "path": path,
            "has_metadata": bool(meta),
        }
        rec = share.get(name)
        if isinstance(rec, dict):
            entry["shareable"] = bool(rec.get("shareable"))
            entry["commands"] = _to_int(rec.get("commands"), 0)
        items.append(entry)
    out["items"] = items
    return out


def installed():
    """已装插件列表（30 秒 TTL + plugins 目录 mtime 失效）。"""
    global _INST_CACHE
    plugins_dir = os.path.join(ASTRBOT_DATA_DIR, "plugins")
    try:
        mtime = os.path.getmtime(plugins_dir) if os.path.isdir(plugins_dir) else 0.0
    except OSError:
        mtime = 0.0
    now = time.time()
    with _LOCK:
        if (_INST_CACHE.get("data") is not None
                and now - _INST_CACHE.get("at", 0.0) < _INST_TTL
                and _INST_CACHE.get("mtime") == mtime):
            return _INST_CACHE["data"]
    data = _installed_uncached()
    with _LOCK:
        _INST_CACHE["at"] = now
        _INST_CACHE["mtime"] = mtime
        _INST_CACHE["data"] = data
        _INST_CACHE["map"] = None
    return data


def _norm_repo(repo):
    """URL 归一化：忽略协议/大小写 host/.git 后缀/末尾斜杠。"""
    value = _s(repo).strip().lower()
    if not value:
        return ""
    value = re.sub(r"^https?://", "", value)
    value = value.rstrip("/")
    if value.endswith(".git"):
        value = value[:-4]
    if value.startswith("www."):
        value = value[4:]
    return value.rstrip("/")


def installed_map():
    """已装插件索引：目录名 / metadata name / 归一化 repo 三种键。"""
    data = installed()
    with _LOCK:
        cached = _INST_CACHE.get("map")
    if cached is not None:
        return cached
    imap = {"by_dir": {}, "by_name": {}, "by_repo": {}, "items": []}
    for item in data.get("items") or []:
        imap["items"].append(item)
        for key in (_s(item.get("dir")), _s(item.get("plugin_id")),
                    _s(item.get("name"))):
            if key:
                imap["by_name"].setdefault(key.lower(), item)
        repo = _norm_repo(item.get("repo"))
        if repo:
            imap["by_repo"].setdefault(repo, item)
    with _LOCK:
        _INST_CACHE["map"] = imap
    return imap


def _with_installed(item, imap=None):
    """给市场条目补 installed/installed_version（按 name → 目录名 → repo）。

    已装时顺带补可共享能力（shareable/commands/installed_dir），数据来自
    installed() 的命令注册扫描；未装不补，前端显示「装后检测」。
    """
    out = dict(item)
    if imap is None:
        imap = installed_map()
    name = _s(out.get("name")).lower()
    repo = _norm_repo(out.get("repo"))
    rec = (imap["by_name"].get(name) if name else None)
    if rec is None and repo:
        rec = imap["by_repo"].get(repo)
    out["installed"] = bool(rec)
    out["installed_version"] = _s(rec.get("version")) if rec else ""
    if rec:
        out["installed_dir"] = _s(rec.get("dir"))
        if isinstance(rec.get("shareable"), bool):
            out["shareable"] = rec["shareable"]
            out["commands"] = _to_int(rec.get("commands"), 0)
    return out


# ---------------------------------------------------------------- 可共享能力检测
# 能力共享只覆盖「插件注册的消息命令」：@filter.command / filter.command_group /
# CommandFilter(...) / register_command 等文本命令，宿主才能通过 dispatch 调用。
# LLM 工具（search_memes/send_meme 等）和图片返回不在能力协议内，不计入。
# 未安装的插件本地没有代码，无法预判 → 市场里由前端标「装后检测」。
SHARE_CACHE_PATH = ((os.environ.get("BOTAGENT_PLUGIN_SHARE_CACHE") or "").strip()
                    or os.path.join(APP_DIR, "plugin_share.json"))
SHARE_TTL = 60.0                 # 结果缓存 60 秒
SHARE_MAX_FILES = 2000           # 扫描上限：防止大目录卡死
SHARE_MAX_BYTES = 256 * 1024     # 单文件最多读 256KB（大文件截断）
SHARE_SKIP_DIRS = {"__pycache__", ".venv", "venv", "env", ".git",
                   "node_modules", ".idea", ".vscode", ".mypy_cache"}
SHARE_CMD_RE = re.compile(
    r"@filter\.command|filter\.command(?:_group)?\s*\(|CommandFilter\s*\("
    r"|register_command")
_SHARE_LOCK = threading.Lock()
_SHARE_MEM = {"at": 0.0, "mtime": 0.0, "data": None}


def _plugins_dir():
    """AstrBot 已装插件目录（data/plugins），与 installed() 用同一个根。"""
    return os.path.join(ASTRBOT_DATA_DIR, "plugins")


def _plugins_dir_mtime(plugins_dir):
    try:
        return os.path.getmtime(plugins_dir) if os.path.isdir(plugins_dir) else 0.0
    except OSError:
        return 0.0


def _count_commands_in_file(path):
    """统计单个 .py 里的命令注册次数（按行去重；截断/二进制/读失败一律 0）。"""
    try:
        size = os.path.getsize(path)
        if size <= 0:
            return 0
        with open(path, "rb") as f:
            raw = f.read(min(size, SHARE_MAX_BYTES))
    except OSError:
        return 0
    if not raw or b"\x00" in raw[:4096]:      # 二进制/编码异常直接跳过
        return 0
    text = raw.decode("utf-8", "ignore")
    lines = set()
    for m in SHARE_CMD_RE.finditer(text):
        lines.add(text.count("\n", 0, m.start()))
    return len(lines)


def _scan_plugin_commands(plugins_dir):
    """扫描 plugins/*/ 下所有 .py，返回 {目录名: {shareable, commands}}。

    · 跳过 __pycache__/.venv/node_modules 等目录
    · 全局限 2000 个文件、单文件只读前 256KB（超限静默截断，不报错）
    """
    out = {}
    try:
        names = sorted(os.listdir(plugins_dir), key=lambda n: n.lower())
    except OSError:
        return out
    total_files = 0
    for name in names:
        if name.startswith(".") or name in SHARE_SKIP_DIRS:
            continue
        path = os.path.join(plugins_dir, name)
        if not os.path.isdir(path):
            continue
        if total_files >= SHARE_MAX_FILES:
            break          # 到上限：剩余插件不判断（前端不显示 tag，避免误报「无命令」）
        commands = 0
        truncated = False
        for root, dirs, files in os.walk(path):
            dirs[:] = sorted(d for d in dirs
                             if d not in SHARE_SKIP_DIRS
                             and not d.startswith("."))
            for fname in sorted(files):
                if not fname.lower().endswith(".py"):
                    continue
                if total_files >= SHARE_MAX_FILES:
                    truncated = True
                    break
                total_files += 1
                commands += _count_commands_in_file(os.path.join(root, fname))
            if truncated:
                break
        if truncated and commands == 0:
            continue       # 扫描被截断且没统计到命令：不给「无命令」的错结论
        out[name] = {"shareable": commands > 0, "commands": commands}
    return out


def _read_share_cache():
    try:
        with open(SHARE_CACHE_PATH, "r", encoding="utf-8-sig") as f:
            obj = json.load(f)
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    plugins = obj.get("plugins")
    if not isinstance(plugins, dict):
        return None
    scanned_at = obj.get("scanned_at")
    try:
        at = float(scanned_at or 0.0)
    except (TypeError, ValueError):
        at = 0.0
    if time.time() - at >= SHARE_TTL:         # 过期就重扫，不返回旧结果
        return None
    return {"ok": True, "framework": "astrbot", "plugins": plugins,
            "scanned_at": int(at)}


def _write_share_cache(result):
    """落盘 files/aibot/plugin_share.json（临时文件 + 原子替换，失败静默）。"""
    try:
        parent = os.path.dirname(SHARE_CACHE_PATH)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = SHARE_CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, SHARE_CACHE_PATH)
    except Exception:
        pass


def share_scan(framework="astrbot", force=False):
    """GET /api/plugin_share 的数据源：扫描已装插件的命令注册。

    成功: {"ok": True, "framework": "astrbot",
           "plugins": {"<plugin_dir_name>": {"shareable": bool, "commands": N}},
           "scanned_at": <ts>, ["available": False, "warning": "..."]}
    暂不支持其它框架: {"ok": False, "code": "unsupported_framework", ...}
    结果内存 + 磁盘双缓存（TTL 60 秒，force=True 跳过缓存）。
    """
    fw = _s(framework).strip().lower() or "astrbot"
    if fw != "astrbot":
        return {"ok": False, "code": "unsupported_framework",
                "error": "暂只支持 AstrBot 插件命令检测", "framework": fw,
                "plugins": {}, "scanned_at": int(time.time())}
    plugins_dir = _plugins_dir()
    mtime = _plugins_dir_mtime(plugins_dir)
    now = time.time()
    with _SHARE_LOCK:
        cached = _SHARE_MEM.get("data")
    if (not force and cached is not None
            and now - _SHARE_MEM.get("at", 0.0) < SHARE_TTL
            and _SHARE_MEM.get("mtime") == mtime):
        return cached
    if not force:
        disk = _read_share_cache()
        if disk is not None:
            with _SHARE_LOCK:
                _SHARE_MEM.update({"at": now, "mtime": mtime, "data": disk})
            return disk
    available = os.path.isdir(plugins_dir)
    result = {"ok": True, "framework": "astrbot", "plugins": {},
              "scanned_at": int(now)}
    if available:
        result["plugins"] = _scan_plugin_commands(plugins_dir)
    else:
        result["available"] = False
        result["warning"] = "未找到 AstrBot 插件目录：%s" % plugins_dir
    with _SHARE_LOCK:
        _SHARE_MEM.update({"at": now, "mtime": mtime, "data": result})
    _write_share_cache(result)
    return result


# ---------------------------------------------------------------- JWT
def _b64url_encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _jar(payload):
    return json.dumps(payload, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def encode_hs256(payload, secret):
    """纯标准库 HS256 JWT（AstrBot 的 pyjwt 用同一 secret 验签）。"""
    header = {"alg": "HS256", "typ": "JWT"}
    signing_input = (_b64url_encode(_jar(header)) + "."
                     + _b64url_encode(_jar(payload))).encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input,
                         hashlib.sha256).digest()
    return signing_input.decode("ascii") + "." + _b64url_encode(signature)


def _cmd_config_path():
    return os.path.join(ASTRBOT_DATA_DIR, "cmd_config.json")


def jwt():
    """自签 AstrBot dashboard JWT（读 cmd_config.json 的 dashboard.jwt_secret）。

    成功: {"ok": True, "token": "<JWT>", "username": "...", "exp": ts,
           "config": "<cmd_config.json 路径>"}
    失败: {"ok": False, "code": "not_installed|bad_config|no_secret", "error": "..."}
          not_installed=读不到 cmd_config.json（AstrBot 未安装/未初始化）
          bad_config=cmd_config.json 不是合法 JSON
          no_secret=dashboard.jwt_secret 为空（AstrBot 尚未初始化面板）
    """
    path = _cmd_config_path()
    if not os.path.isfile(path):
        return _err("not_installed",
                    "读不到 AstrBot 配置 %s（AstrBot 未安装或未初始化）" % path)
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except Exception as exc:
        return _err("bad_config", "解析 AstrBot 配置失败（%s）：%s"
                    % (path, str(exc)[:160]))
    dashboard = cfg.get("dashboard") if isinstance(cfg, dict) else None
    if not isinstance(dashboard, dict):
        dashboard = {}
    secret = _s(dashboard.get("jwt_secret"))
    if not secret:
        return _err("no_secret",
                    "AstrBot 未初始化 dashboard.jwt_secret（%s），"
                    "请先启动一次 AstrBot 面板" % path)
    username = _s(dashboard.get("username")) or "arkstar"
    exp = int(time.time()) + 3600
    token = encode_hs256({"username": username, "exp": exp}, secret)
    return {"ok": True, "token": token, "username": username,
            "exp": exp, "config": path}


# ---------------------------------------------------------------- AstrBot REST
def _astrbot_error(exc, timeout):
    """把调 AstrBot 的异常翻译成结构化错误（区分未启动/超时/鉴权失败）。"""
    if isinstance(exc, urllib.error.HTTPError):
        detail = ""
        try:
            raw = exc.read()
            try:
                obj = json.loads(raw.decode("utf-8-sig")) if raw else None
            except Exception:
                obj = None
            if isinstance(obj, dict):
                detail = _s(obj.get("message")) or _s(obj.get("detail"))
            if not detail and raw:
                detail = raw.decode("utf-8", "replace")[:200]
        except Exception:
            pass
        if exc.code in (401, 403):
            return _err("auth_failed",
                        "AstrBot 鉴权失败（HTTP %d）：%s（检查 dashboard.jwt_secret "
                        "是否为 AstrBot 当前配置）" % (exc.code, detail or exc.reason))
        return _err("astrbot_http_error", "AstrBot 返回 HTTP %d：%s"
                    % (exc.code, detail or exc.reason))
    if isinstance(exc, TimeoutError):
        return _err("timeout", "AstrBot 请求超时（%ss，安装/卸载可能仍在服务端进行，"
                    "稍后到 AstrBot 日志确认）" % timeout)
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, TimeoutError):
            return _err("timeout", "AstrBot 请求超时（%ss）：%s"
                        % (timeout, reason))
        return _err("astrbot_not_running",
                    "AstrBot 未启动或面板地址不可达（%s）：%s"
                    % (ASTRBOT_BASE, reason or exc))
    if isinstance(exc, OSError):
        return _err("astrbot_not_running",
                    "AstrBot 未启动或面板地址不可达（%s）：%s"
                    % (ASTRBOT_BASE, exc))
    return _err("unknown", "调用 AstrBot 失败：%s: %s"
                % (type(exc).__name__, str(exc)[:200]))


def _call_astrbot(method, path, token, body=None, timeout=None):
    """调 AstrBot /api/v1 接口（JWT 鉴权）。返回 {"ok":True,"http_status","json"} 或错误。"""
    timeout = INSTALL_TIMEOUT if timeout is None else timeout
    url = ASTRBOT_BASE.rstrip("/") + path
    data = None
    headers = {"Authorization": "Bearer %s" % token,
               "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = int(getattr(resp, "status", 200) or 200)
    except Exception as exc:  # noqa: BLE001 - 全部翻译成结构化错误
        return _astrbot_error(exc, timeout)
    try:
        obj = json.loads(raw.decode("utf-8-sig")) if raw else {}
    except Exception as exc:
        return _err("bad_response",
                    "AstrBot 返回的不是 JSON（HTTP %d）：%s"
                    % (status, str(exc)[:160]))
    return {"ok": True, "http_status": status, "json": obj}


def _slim_install_data(data):
    """AstrBot 安装结果 data 里的 readme/logo 很大，宿主 API 不回传（UI 用不到）。"""
    if not isinstance(data, dict):
        return {}
    slim = {}
    for key, value in data.items():
        if key in ("readme", "logo", "changelog"):
            continue
        if isinstance(value, str) and len(value) > 500:
            value = value[:500]
        if value is None or isinstance(value, (str, int, float, bool)):
            slim[key] = value
    return slim


def _astrbot_status(obj):
    """解析 AstrBot 统一返回 {"status":"ok|error|warning","message":..,"data":..}。"""
    status = _s(obj.get("status")).lower() if isinstance(obj, dict) else ""
    message = _s(obj.get("message")) if isinstance(obj, dict) else ""
    data = obj.get("data") if isinstance(obj, dict) else None
    if not isinstance(data, dict):
        data = {}
    if status not in ("ok", "warning"):
        status = "error"
    return status, message, data


def install(market_id, ignore_version_check=False):
    """按市场 id 安装插件（调 AstrBot /api/v1/plugins/install/github，同步长请求）。

    成功: {"ok": True, "status": "ok", "message": "...", "data": {...},
           "market_id": "..."}
          status="warning" 表示 AstrBot 版本检查拦下（"warning_type":
          "astrbot_version_unsupported"、"can_ignore": true），UI 二次确认后可用
          ignore_version_check=True 重试。
    失败: {"ok": False, "code": "...", "error": "..."}；AstrBot 业务失败时
          额外带 "status":"error"、"message"、"data"。
    """
    market_id = _s(market_id)
    if not market_id:
        return _err("bad_request", "缺 market_id")
    idx = fetch_index()
    if not idx.get("ok"):
        return idx
    entry = _find_cached(market_id)
    if entry is None:
        return _err("not_found", "市场索引中未找到插件：%s（可强制刷新索引后重试）"
                    % market_id)
    repo = _s(entry.get("repo"))
    download_url = _s(entry.get("download_url"))
    if not repo:
        return _err("market_entry_incomplete",
                    "市场记录缺少仓库地址，无法安装：%s" % market_id)
    token = jwt()
    if not token.get("ok"):
        return token
    body = {
        "url": repo,
        "download_url": download_url,
        "install_method": "market",
        "market_plugin_id": market_id,
        "registry_url": REGISTRY_URL,
        "ignore_version_check": _to_bool(ignore_version_check, False),
    }
    result = _call_astrbot("POST", "/api/v1/plugins/install/github",
                           token["token"], body, INSTALL_TIMEOUT)
    if not result.get("ok"):
        return result
    status, message, data = _astrbot_status(result.get("json"))
    if status == "ok":
        return {"ok": True, "status": "ok",
                "message": message or "安装成功。",
                "data": _slim_install_data(data),
                "market_id": market_id}
    if status == "warning":
        return {"ok": True, "status": "warning",
                "message": message or "当前 AstrBot 版本不满足插件要求",
                "warning_type": _s(data.get("warning_type")),
                "can_ignore": _to_bool(data.get("can_ignore"), False),
                "data": _slim_install_data(data),
                "market_id": market_id}
    return {"ok": False, "status": "error", "code": "astrbot_error",
            "error": message or "安装失败（AstrBot 未返回原因）",
            "message": message, "data": _slim_install_data(data),
            "market_id": market_id}


def uninstall(plugin_id):
    """按插件 id（metadata 的 name）卸载：DELETE /api/v1/plugins/by-id?plugin_id=。

    成功: {"ok": True, "status": "ok", "message": "...", "plugin_id": "..."}
    失败: {"ok": False, "code": "...", "error": "..."}（业务失败带 status/message）
    """
    plugin_id = _s(plugin_id)
    if not plugin_id:
        return _err("bad_request", "缺 plugin_id")
    token = jwt()
    if not token.get("ok"):
        return token
    path = ("/api/v1/plugins/by-id?"
            + urllib.parse.urlencode({"plugin_id": plugin_id}))
    result = _call_astrbot("DELETE", path, token["token"], None,
                           UNINSTALL_TIMEOUT)
    if not result.get("ok"):
        return result
    status, message, data = _astrbot_status(result.get("json"))
    if status == "ok":
        return {"ok": True, "status": "ok",
                "message": message or "卸载成功", "plugin_id": plugin_id}
    if status == "warning":
        return {"ok": True, "status": "warning",
                "message": message or "卸载需要确认",
                "warning_type": _s(data.get("warning_type")),
                "data": _slim_install_data(data), "plugin_id": plugin_id}
    return {"ok": False, "status": "error", "code": "astrbot_error",
            "error": message or "卸载失败（AstrBot 未返回原因）",
            "message": message, "plugin_id": plugin_id}
