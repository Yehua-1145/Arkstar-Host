#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Arkstar Host - Koishi 插件市场宿主端（纯标准库，无第三方依赖）。

依据 docs/koishi-market-recon.md（§3 数据源 / §5 配置写入 / §6 宿主 API）：

  · 数据源（无服务端搜索/分页，只能全量拉、本地过滤，5.5 MB / 4949 条 /
    3.6~13.5s，带 ETag）：
        主源  https://registry.koishi.chat/index.json
        回退  https://koishi-registry.yumetsuki.moe/index.json
    实测顶层 {"version":6,"time":...,"total":4949,"objects":[...]}；本模块
    实际取用的条目字段（2026-12 实测）：
        package.name                     包名（= 搜索/安装用的唯一标识）
        package.version                  最新版本
        package.description              npm 英文描述
        package.keywords                 -> tags
        package.links.repository|homepage -> repo（repository 优先，无则 homepage）
        package.publisher.username       作者（无则 maintainers[0].username，
        package.maintainers[].username    再退 package.author 的 name/字符串）
        package.author
        downloads.lastMonth              月下载量 -> downloads（排序依据）
        manifest.description             dict{zh,en} 或 str，中文优先
        category / verified / deprecated / insecure / installSize
    注意：verified 只表示「包名以 @koishijs/plugin- 开头」（85/4949），不是审核。

  · 索引缓存 files/aibot/market_koishi.json：TTL 6 小时（数据大、变化慢），
    只存精简字段（实测原始 5.5 MB -> 约 1.8 MB），另存 source/etag/fetched_at；
    刷新带 ETag/If-None-Match，304 时只更新 fetched_at。
    合规自律：两次联网抓取至少间隔 60 秒；force=True 也不绕过（限速命中返回
    旧缓存 + rate_limited=true）；联网失败一律回退旧缓存（stale=true）。

  · 安装记录 files/frameworks/koishi/data/market_koishi.json（Java 侧也会读）：
        {"version": 1,
         "updated_at": <unix ts>,
         "plugins": [
           {"pkg": "koishi-plugin-chess",
            "version": "4.3.0",
            "installed_at": "2026-12-05T09:30:00Z",   # ISO8601 UTC
            "installed_ts": 1796463000.0,             # 同上的 unix ts
            "size_bytes": 1234567,                    # 取市场 installSize，0=未知
            "size_mb": 1.18}
         ]}
    记录按 pkg 去重；重装（升级）就地更新版本/时间/体积。

  · 启用配置 files/frameworks/koishi/data/arkstar.json（Koishi 配置）：
        plugins.extra 数组里写 {"package": "<pkg>", "config": {}}。
    写入必须是「读-改-写」：保留其它顶层键、plugins 的其它开关、extra 里其它
    插件项（含历史的字符串形式与用户 config）；按 pkg 去重（已存在就不重复加），
    卸载时删除该 pkg 的所有形式。arkstar.json 读不出来/结构异常时宁可不写，
    返回结构化错误，绝不覆盖用户配置。

  · 已装检测：files/frameworks/koishi/root/ext/node_modules/<pkg>（scoped 包
    拆成 @scope/name，两层目录）是否存在；ext 目录本身不存在时 on_disk=null
    （不确定就不猜路径，以安装记录为准）。

  · 真正的 npm 安装由 Java 桥执行（容器内 npm install --prefix /opt/koishi/ext），
    Python 只在 Java 成功后记录。顺序：控制台调 Java 安装 -> 成功后调
    Python record；Python 不做 npm，也不改 Java。

  · 4GB 设备约束：搜索结果里 install_size（字节）随条目返回，> 200 MB 的插件
    标 blocked=true / reason="体积过大（4GB 设备不建议）"；4GB 设备建议只装
    1~2 个插件。installSize 只是 npm 包体积估算，最大条目 1.6 GB（实测）。

本模块不做 HTTP 服务：HTTP 入口在 webui.py 的 /api/market/koishi/*。
所有函数失败都返回结构化 dict（不抛异常）：
    {"ok": False, "code": "...", "error": "人话原因"}

路径推导（部署时本文件在 files/aibot/）：
    APP_DIR         = files/aibot
    FILES_ROOT      = files
    KOISHI_DATA_DIR = files/frameworks/koishi/data
    KOISHI_ROOT_DIR = files/frameworks/koishi/root
自测/调试可用环境变量覆盖：
    BOTAGENT_HOME_ROOT            files 根（默认 = 本文件父目录）
    BOTAGENT_KOISHI_DATA          Koishi 数据目录
    BOTAGENT_KOISHI_ROOT          Koishi root 目录
    BOTAGENT_KOISHI_MARKET_CACHE  索引缓存文件
    BOTAGENT_KOISHI_RECORD        安装记录文件
    BOTAGENT_KOISHI_ARKSTAR       arkstar.json
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

# ---------------------------------------------------------------- 路径与常量
_HERE = os.path.dirname(os.path.abspath(__file__))
_ENV_HOME = (os.environ.get("BOTAGENT_HOME_ROOT") or "").strip()
APP_DIR = os.path.realpath(os.path.join(_ENV_HOME, "aibot")) if _ENV_HOME else _HERE
FILES_ROOT = os.path.dirname(APP_DIR)


def _pick_koishi_data_dir():
    """Koishi 数据目录：显式环境变量 > 规范位置（存在则用）> 规范位置（默认）。"""
    env = (os.environ.get("BOTAGENT_KOISHI_DATA") or "").strip()
    if env:
        return os.path.realpath(os.path.abspath(env))
    cand = os.path.join(FILES_ROOT, "frameworks", "koishi", "data")
    return os.path.realpath(cand)


def _pick_koishi_root_dir():
    """Koishi root 目录（run 时 bind 到 /opt/koishi）：同上。"""
    env = (os.environ.get("BOTAGENT_KOISHI_ROOT") or "").strip()
    if env:
        return os.path.realpath(os.path.abspath(env))
    cand = os.path.join(FILES_ROOT, "frameworks", "koishi", "root")
    return os.path.realpath(cand)


KOISHI_DATA_DIR = _pick_koishi_data_dir()
KOISHI_ROOT_DIR = _pick_koishi_root_dir()

CACHE_PATH = ((os.environ.get("BOTAGENT_KOISHI_MARKET_CACHE") or "").strip()
              or os.path.join(APP_DIR, "market_koishi.json"))
RECORD_PATH = ((os.environ.get("BOTAGENT_KOISHI_RECORD") or "").strip()
               or os.path.join(KOISHI_DATA_DIR, "market_koishi.json"))
ARKSTAR_PATH = ((os.environ.get("BOTAGENT_KOISHI_ARKSTAR") or "").strip()
                or os.path.join(KOISHI_DATA_DIR, "arkstar.json"))

# 主源 + 回退源（同内容；实测回退源更快）。测试里可整体替换这个元组。
INDEX_URLS = (
    "https://registry.koishi.chat/index.json",
    "https://koishi-registry.yumetsuki.moe/index.json",
)
MARKET_URL = INDEX_URLS[0]
USER_AGENT = "ArkstarHost/1.0 (KoishiPluginMarket)"

MARKET_TIMEOUT = 30          # 索引请求超时（秒，Cloudflare 实测 3.6~13.5s）
MIN_FETCH_INTERVAL = 60.0    # 合规自律：两次联网抓取至少间隔 60 秒
CACHE_TTL = 6 * 3600         # 索引缓存 6 小时（数据大、变化慢）
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
CACHE_VERSION = 1
RECORD_VERSION = 1

# 4GB 设备约束：> 200 MB 的插件在 API 返回里标 blocked
BLOCK_SIZE_BYTES = 200 * 1024 * 1024
BLOCK_REASON = "体积过大（4GB 设备不建议）"

# 缓存/搜索结果只保留这 13 个精简字段（前 8 个是接口约定字段，
# category/verified/deprecated/insecure 是安全提示与 UI 分类用的小字段）
COMPACT_FIELDS = (
    "name", "shortname", "desc", "version", "author", "repo",
    "downloads", "install_size", "tags", "category",
    "verified", "deprecated", "insecure",
)

_DESC_LIMIT = 400
_MAX_TAGS = 12
_PKG_RE = re.compile(r"^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$")

# ---------------------------------------------------------------- 小工具
_LOCK = threading.RLock()
# 内存里只保留「解析 + 归一化后」的精简条目（约 1.8 MB），原始 5.5 MB 不常驻。
_MEM = {"items": None, "fetched_at": 0.0, "source": "", "etag": "", "count": 0}
_LAST_ATTEMPT = [0.0]   # 上次联网抓取尝试时间（无论成功失败）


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


def _err(code, error, **extra):
    out = {"ok": False, "code": code, "error": error}
    out.update(extra)
    return out


def _iso(ts):
    """unix ts -> ISO8601 UTC 字符串（如 2026-12-05T09:30:00Z）。"""
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(ts)))
    except (TypeError, ValueError, OSError):
        return ""


def _size_mb(size_bytes):
    try:
        return round(int(size_bytes) / 1048576.0, 2)
    except (TypeError, ValueError):
        return 0.0


def _valid_pkg_name(pkg):
    """npm 包名粗校验（小写；scoped 只允许 @scope/name 一层）。

    不为难用户，只挡明显不是包名的东西（空格/路径穿越/大写/过长），
    避免把任意字符串当目录名去拼 ext/node_modules/<pkg>。
    """
    pkg = _s(pkg)
    if not pkg or len(pkg) > 214:
        return False
    return bool(_PKG_RE.match(pkg))


def _pkg_parts(pkg):
    """包名 -> ext/node_modules 下的目录片段；非法包名返回 None。"""
    pkg = _s(pkg)
    if not _valid_pkg_name(pkg):
        return None
    if pkg.startswith("@"):
        scope, _, name = pkg.partition("/")
        return [scope, name]
    return [pkg]


def reset_cache(remove_disk=False):
    """清空内存缓存（自测/调试用）；remove_disk=True 时连磁盘缓存一起删。"""
    with _LOCK:
        _MEM["items"] = None
        _MEM["fetched_at"] = 0.0
        _MEM["source"] = ""
        _MEM["etag"] = ""
        _MEM["count"] = 0
        if remove_disk:
            try:
                os.remove(CACHE_PATH)
            except OSError:
                pass


# ---------------------------------------------------------------- 索引解析
def _manifest_desc(manifest):
    """manifest.description -> 中文优先、其次英文、再次任意语言的字符串。"""
    if not isinstance(manifest, dict):
        return ""
    value = manifest.get("description")
    if isinstance(value, dict):
        for key in ("zh", "en"):
            text = _s(value.get(key))
            if text:
                return text
        for raw in value.values():
            text = _s(raw)
            if text:
                return text
        return ""
    return _s(value)


def _package_author(pkg):
    """作者：publisher.username > maintainers[].username > author（dict/str）。"""
    publisher = pkg.get("publisher")
    if isinstance(publisher, dict):
        name = _s(publisher.get("username")) or _s(publisher.get("name"))
        if name:
            return name
    maintainers = pkg.get("maintainers")
    if isinstance(maintainers, list):
        for item in maintainers:
            if isinstance(item, dict):
                name = _s(item.get("username")) or _s(item.get("name"))
                if name:
                    return name
            else:
                name = _s(item)
                if name:
                    return name
    author = pkg.get("author")
    if isinstance(author, dict):
        return _s(author.get("name")) or _s(author.get("username"))
    return _s(author)


def _flag(value, default=False):
    """真值标记：实测 deprecated 是原因字符串（非空即已弃用），不能只认 bool。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return default


def _shortname(name):
    """包名 -> 市场短名（裸名去 koishi-plugin-/plugin- 前缀，scoped 取末段）。"""
    base = _s(name).rsplit("/", 1)[-1]
    for prefix in ("koishi-plugin-", "plugin-"):
        if base.startswith(prefix):
            return base[len(prefix):]
    return base


def _normalize_entry(raw):
    """registry objects[] 单条 -> 精简条目；没有包名的脏数据返回 None。"""
    if not isinstance(raw, dict):
        return None
    pkg = raw.get("package")
    if not isinstance(pkg, dict):
        pkg = {}
    name = _s(pkg.get("name"))
    if not name:
        return None
    links = pkg.get("links")
    if not isinstance(links, dict):
        links = {}
    downloads = raw.get("downloads")
    if not isinstance(downloads, dict):
        downloads = {}
    keywords = pkg.get("keywords")
    if not isinstance(keywords, list):
        keywords = []
    tags = []
    for keyword in keywords:
        text = _s(keyword)
        if text and len(text) <= 40:
            tags.append(text)
        if len(tags) >= _MAX_TAGS:
            break
    shortname = _s(raw.get("shortname")) or _shortname(name)
    return {
        "name": name,
        "shortname": shortname,
        "desc": (_manifest_desc(raw.get("manifest"))
                 or _s(pkg.get("description")))[:_DESC_LIMIT],
        "version": _s(pkg.get("version")),
        "author": _package_author(pkg),
        "repo": (_s(links.get("repository"))
                 or _s(links.get("homepage"))),
        "downloads": _to_int(downloads.get("lastMonth")),
        "install_size": _to_int(raw.get("installSize")),
        "tags": tags,
        "category": _s(raw.get("category")),
        "verified": _flag(raw.get("verified")),
        "deprecated": _flag(raw.get("deprecated")),
        "insecure": _flag(raw.get("insecure")),
    }


def _sanitize_cached_item(raw):
    """磁盘缓存的条目按当前字段表重新收紧（兼容旧缓存/防脏数据）。"""
    if not isinstance(raw, dict):
        return None
    name = _s(raw.get("name"))
    if not name:
        return None
    tags = raw.get("tags")
    if not isinstance(tags, list):
        tags = []
    return {
        "name": name,
        "shortname": _s(raw.get("shortname")) or _shortname(name),
        "desc": _s(raw.get("desc"))[:_DESC_LIMIT],
        "version": _s(raw.get("version")),
        "author": _s(raw.get("author")),
        "repo": _s(raw.get("repo")),
        "downloads": _to_int(raw.get("downloads")),
        "install_size": _to_int(raw.get("install_size")),
        "tags": [_s(t) for t in tags if _s(t)][:_MAX_TAGS],
        "category": _s(raw.get("category")),
        "verified": _flag(raw.get("verified")),
        "deprecated": _flag(raw.get("deprecated")),
        "insecure": _flag(raw.get("insecure")),
    }


def _normalize_index(payload):
    """顶层 {"objects":[...]}（也容忍裸数组）-> 精简条目列表。

    实测 4949 条包名全唯一；这里仍按 name 去重（先出现的获胜）。
    没有可用条目时抛 ValueError（由调用方翻译成 bad_response）。
    """
    if isinstance(payload, dict):
        objects = payload.get("objects")
        if objects is None and payload.get("total") == 0:
            objects = []
    elif isinstance(payload, list):
        objects = payload
    else:
        raise ValueError("市场索引顶层不是 dict/list")
    if not isinstance(objects, list):
        raise ValueError("市场索引缺少 objects 数组")
    items = []
    seen = set()
    for raw in objects:
        item = _normalize_entry(raw)
        if item is None:
            continue
        if item["name"] in seen:
            continue
        seen.add(item["name"])
        items.append(item)
    if not items:
        raise ValueError("市场索引里没有可用插件条目")
    return items


# ---------------------------------------------------------------- 索引缓存
def _set_memory(fetched_at, items, source="", etag=""):
    _MEM["items"] = items
    _MEM["fetched_at"] = float(fetched_at or 0.0)
    _MEM["source"] = _s(source)
    _MEM["etag"] = _s(etag)
    _MEM["count"] = len(items or [])


def _memory_items():
    items = _MEM.get("items")
    return items if isinstance(items, list) else None


def _memory_age(now=None):
    now = time.time() if now is None else now
    return now - float(_MEM.get("fetched_at") or 0.0)


def _write_cache(fetched_at, items, source, etag):
    """原子写磁盘缓存；缓存失败不影响业务（下次照样联网）。"""
    payload = {
        "version": CACHE_VERSION,
        "source": _s(source),
        "etag": _s(etag),
        "fetched_at": float(fetched_at or 0.0),
        "count": len(items or []),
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
    """读磁盘缓存；不存在/损坏/版本不符/空条目都返回 None。"""
    try:
        with open(CACHE_PATH, "r", encoding="utf-8-sig") as f:
            payload = json.load(f)
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("version") != CACHE_VERSION:
        return None
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return None
    items = []
    seen = set()
    for raw in raw_items:
        item = _sanitize_cached_item(raw)
        if item is None or item["name"] in seen:
            continue
        seen.add(item["name"])
        items.append(item)
    if not items:
        return None
    fetched_at = _to_int(payload.get("fetched_at"), 0)
    return {
        "fetched_at": float(fetched_at),
        "items": items,
        "source": _s(payload.get("source")),
        "etag": _s(payload.get("etag")),
    }


def _load_disk_into_memory():
    """磁盘缓存 -> 内存（不改 fetched_at，TTL 判断仍按上次抓取时间）。"""
    disk = _read_cache()
    if disk is None:
        return False
    _set_memory(disk["fetched_at"], disk["items"],
                disk.get("source", ""), disk.get("etag", ""))
    return True


def _index_urls():
    """主源 + 回退源（去空去重，保持顺序）。"""
    urls = []
    for url in INDEX_URLS:
        url = _s(url)
        if url and url not in urls:
            urls.append(url)
    return urls


def _net_error(exc, url):
    """把索引请求异常翻译成 (code, 中文原因)。"""
    if isinstance(exc, urllib.error.HTTPError):
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        return ("http_error",
                "市场索引返回 HTTP %d（%s）：%s"
                % (exc.code, url, detail or exc.reason))
    if isinstance(exc, TimeoutError):
        return ("timeout",
                "市场索引请求超时（%ss）：%s" % (MARKET_TIMEOUT, url))
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, TimeoutError):
            return ("timeout",
                    "市场索引请求超时（%ss）：%s" % (MARKET_TIMEOUT, url))
        return ("network_error",
                "无法连接市场索引（%s）：%s" % (url, reason or exc))
    if isinstance(exc, (json.JSONDecodeError, ValueError)):
        return ("bad_response", "市场索引格式无法解析（%s）：%s"
                % (url, str(exc)[:200]))
    if isinstance(exc, OSError):
        return ("network_error", "无法连接市场索引（%s）：%s" % (url, exc))
    return ("unknown", "市场索引获取失败（%s）：%s: %s"
            % (url, type(exc).__name__, str(exc)[:200]))


def _fetch_remote(url, etag=""):
    """联网拉一个索引源并解析。返回 {"items","etag","modified"}；304 -> modified=False。"""
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if etag:
        headers["If-None-Match"] = etag
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=MARKET_TIMEOUT) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            raw = resp.read()
            resp_etag = _s(resp.headers.get("ETag"))
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return {"items": None,
                    "etag": _s(exc.headers.get("ETag")) or etag,
                    "modified": False}
        raise
    if status != 200:
        raise urllib.error.HTTPError(url, status, "unexpected status", {}, None)
    data = json.loads(raw.decode("utf-8-sig"))
    return {"items": _normalize_index(data),
            "etag": resp_etag,
            "modified": True}


def _rate_limited(now):
    return 0 < (now - float(_LAST_ATTEMPT[0] or 0.0)) < MIN_FETCH_INTERVAL


def fetch_index(force=False):
    """取市场索引（6 小时 TTL + 磁盘缓存 + ETag + 60s 限速 + 失败回退）。

    force=True 忽略 TTL 强制刷新，但仍受 60 秒合规自限（命中时返回旧缓存 +
    rate_limited=True）；联网失败一律回退旧缓存（stale=True + warning）。

    成功: {"ok": True, "items": [精简条目...], "count": N,
           "cached": bool, "stale": bool, "rate_limited": bool,
           "not_modified": bool, "fetched_at": ts, "source": url,
           ["warning": "..."]}
    失败: {"ok": False, "code": "timeout|http_error|network_error|"
           "bad_response|rate_limited|bad_config|unknown", "error": "...",
           "items": []}
    """
    with _LOCK:
        now = time.time()
        if not force:
            items = _memory_items()
            if items is not None and _memory_age(now) <= CACHE_TTL:
                return _index_result(cached=True)
            if items is None:
                if _load_disk_into_memory() and _memory_age(now) <= CACHE_TTL:
                    return _index_result(cached=True)
        if _memory_items() is None:
            _load_disk_into_memory()   # force 刷新也先把旧缓存装进内存做回退
        fallback_items = _memory_items()
        fallback_at = float(_MEM.get("fetched_at") or 0.0)
        fallback_stale = fallback_items is None or (now - fallback_at) > CACHE_TTL
        # 合规自律：两次联网抓取至少间隔 MIN_FETCH_INTERVAL
        if _rate_limited(now):
            if fallback_items is not None:
                return _index_result(
                    cached=True, stale=fallback_stale, rate_limited=True,
                    warning="市场索引 %d 秒内只刷新一次，已使用本地缓存"
                    % int(MIN_FETCH_INTERVAL))
            return _err(
                "rate_limited",
                "市场索引刷新过于频繁（自限 %d 秒，合规限速），请稍后重试"
                % int(MIN_FETCH_INTERVAL), items=[])
        _LAST_ATTEMPT[0] = now
        errors = []
        urls = _index_urls()
        if not urls:
            return _err("bad_config", "没有配置市场索引地址（INDEX_URLS 为空）",
                        items=[])
        for url in urls:
            etag = _MEM.get("etag") if _MEM.get("source") == url else ""
            try:
                result = _fetch_remote(url, etag)
            except Exception as exc:  # noqa: BLE001 - 全部翻译成结构化错误
                errors.append(_net_error(exc, url))
                continue
            if not result.get("modified"):
                # 304 Not Modified：内容没变，只把 fetched_at 刷新，不重写大条目
                _MEM["fetched_at"] = now
                _MEM["source"] = url
                if result.get("etag"):
                    _MEM["etag"] = result["etag"]
                _write_cache(now, _memory_items() or [], url,
                             _MEM.get("etag", ""))
                return _index_result(cached=True, not_modified=True)
            items = result.get("items") or []
            _set_memory(now, items, url, result.get("etag", ""))
            _write_cache(now, items, url, result.get("etag", ""))
            return _index_result(cached=False)
        # 主源和回退源都失败：翻译成一条结构化错误，再决定是否回退旧缓存
        code, message = _combine_errors(errors)
        if fallback_items is not None:
            return _index_result(
                cached=True, stale=True,
                warning="市场索引刷新失败，已使用本地缓存：%s" % message)
        return _err(code, message, items=[])


def _combine_errors(errors):
    """多个索引源的错误 -> (code, 中文原因)；code 取第一个源的错误类型。"""
    if not errors:
        return ("unknown", "市场索引获取失败（未知原因）")
    code = errors[0][0]
    details = []
    for item_code, message in errors:
        details.append(message)
    return (code, "；".join(details))


def _index_result(cached, stale=False, rate_limited=False,
                  not_modified=False, warning=""):
    """fetch_index 的成功返回形状（items 来自内存缓存）。"""
    items = _memory_items() or []
    out = {
        "ok": True,
        "items": items,
        "count": len(items),
        "cached": bool(cached),
        "stale": bool(stale),
        "rate_limited": bool(rate_limited),
        "not_modified": bool(not_modified),
        "fetched_at": float(_MEM.get("fetched_at") or 0.0),
        "source": _s(_MEM.get("source")),
    }
    if warning:
        out["warning"] = warning
    return out


# ---------------------------------------------------------------- 搜索 / 状态
def _api_item(item):
    """精简条目 -> API 条目（补 install_size_mb / 4GB 设备的 blocked 标记）。"""
    out = dict(item)
    size = _to_int(item.get("install_size"))
    out["install_size"] = size
    out["install_size_mb"] = _size_mb(size)
    out["downloads"] = _to_int(item.get("downloads"))
    out["blocked"] = size > BLOCK_SIZE_BYTES
    out["reason"] = BLOCK_REASON if out["blocked"] else ""
    return out


def _clamp_page(page, page_size):
    page = max(1, _to_int(page, 1))
    page_size = _to_int(page_size, DEFAULT_PAGE_SIZE)
    if page_size < 1:
        page_size = DEFAULT_PAGE_SIZE
    if page_size > MAX_PAGE_SIZE:
        page_size = MAX_PAGE_SIZE
    return page, page_size


def search(q="", page=1, page_size=DEFAULT_PAGE_SIZE):
    """本地模糊搜索 + 分页（官方索引无服务端搜索/分页）。

    匹配 name/desc/author（大小写不敏感）；排序 downloads 降序、同下载量按
    包名升序（保证分页稳定）。空 q = 全部（按下载量热门排序）。

    成功: {"ok": True, "total": N, "page": P, "page_size": PS,
           "items": [API 条目...], "cached": bool, "stale": bool,
           ["rate_limited": bool, "warning": "..."]}
    失败: 透传 fetch_index 的结构化错误，并补 total=0 / 空 items。
    """
    idx = fetch_index()
    if not idx.get("ok"):
        out = dict(idx)
        out.update({"total": 0, "page": 1,
                    "page_size": DEFAULT_PAGE_SIZE, "items": []})
        return out
    items = idx.get("items") or []
    keyword = _s(q).lower()
    if keyword:
        matched = [
            it for it in items
            if keyword in _s(it.get("name")).lower()
            or keyword in _s(it.get("desc")).lower()
            or keyword in _s(it.get("author")).lower()
        ]
    else:
        matched = list(items)
    matched.sort(key=lambda it: (-_to_int(it.get("downloads")),
                                 _s(it.get("name")).lower()))
    page, page_size = _clamp_page(page, page_size)
    start = (page - 1) * page_size
    imap = installed_map()
    out = {
        "ok": True,
        "total": len(matched),
        "page": page,
        "page_size": page_size,
        "items": [_with_installed(_api_item(it), imap)
                  for it in matched[start:start + page_size]],
        "cached": bool(idx.get("cached")),
        "stale": bool(idx.get("stale")),
    }
    if idx.get("rate_limited"):
        out["rate_limited"] = True
    if idx.get("warning"):
        out["warning"] = idx["warning"]
    return out


def status():
    """市场索引状态（GET /api/market/koishi/status）：只读缓存，不联网。

    成功: {"ok": True, "index_count": N, "cached": bool, "fetched_at": ts,
           "fresh": bool, "age_seconds": s, "source": "...",
           "cache_path": "...", "record_count": n}
          index_count=0 表示本机还没成功缓存过索引（首次打开列表时才联网）。
    """
    with _LOCK:
        items = _memory_items()
        if items is None:
            _load_disk_into_memory()
            items = _memory_items()
        count = len(items or [])
        fetched_at = float(_MEM.get("fetched_at") or 0.0)
        now = time.time()
        age = (now - fetched_at) if fetched_at else 0.0
        record = install_record()
        record_count = len(record.get("items") or []) if record.get("ok") else 0
        out = {
            "ok": True,
            "index_count": count,
            "cached": count > 0,
            "fresh": count > 0 and age <= CACHE_TTL,
            "fetched_at": fetched_at,
            "fetched_at_iso": _iso(fetched_at),
            "age_seconds": int(age) if age > 0 else 0,
            "source": _s(_MEM.get("source")),
            "cache_path": CACHE_PATH,
            "record_count": record_count,
        }
        if count and age > CACHE_TTL:
            out["warning"] = "索引缓存已超过 %s 小时，下次列表/搜索会尝试刷新" \
                % (CACHE_TTL // 3600)
        return out


def _lookup_cached_entry(pkg):
    """在内存/磁盘索引缓存里按包名精确查（绝不联网）；找不到返回 None。"""
    with _LOCK:
        items = _memory_items()
        if items is None and _load_disk_into_memory():
            items = _memory_items()
        for item in items or []:
            if item.get("name") == pkg:
                return item
    return None


# ---------------------------------------------------------------- 安装记录
def _read_json_file(path):
    """读 JSON 文件 -> (obj, err)；文件不存在 obj=None err=None。"""
    if not os.path.isfile(path):
        return None, None
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            obj = json.load(f)
    except Exception as exc:  # noqa: BLE001 - 全部翻译成结构化错误
        return None, _err("bad_json", "解析 %s 失败：%s"
                          % (path, str(exc)[:200]))
    return obj, None


def _write_json_atomic(path, obj):
    """原子写 JSON（tmp + os.replace），保留 UTF-8；失败向上抛 OSError。"""
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    raw = json.dumps(obj, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8")
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _parse_iso(value):
    """"2026-12-05T09:30:00Z" -> unix ts；解析失败返回 0.0。"""
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return float(time.mktime(time.strptime(value, fmt))
                         - time.timezone)
        except (TypeError, ValueError, OverflowError):
            continue
    return 0.0


def _normalize_record_item(raw):
    """安装记录里的一条 -> 内部结构（pkg/version/installed_at/ts/size）。"""
    if isinstance(raw, str):
        raw = {"pkg": raw}
    if not isinstance(raw, dict):
        return None
    pkg = (_s(raw.get("pkg")) or _s(raw.get("name"))
           or _s(raw.get("package")))
    if not pkg:
        return None
    installed_at = _s(raw.get("installed_at"))
    if not _looks_like_iso(installed_at):
        installed_ts = _to_int(raw.get("installed_ts"), 0)
        installed_at = _iso(installed_ts) if installed_ts else installed_at
    else:
        installed_ts = _to_int(raw.get("installed_ts"), 0)
        if not installed_ts:
            installed_ts = _parse_iso(installed_at)
    size_bytes = _to_int(raw.get("size_bytes"))
    if not size_bytes:
        size_mb_raw = raw.get("size_mb")
        try:
            size_bytes = int(float(size_mb_raw or 0) * 1048576)
        except (TypeError, ValueError):
            size_bytes = 0
    return {
        "pkg": pkg,
        "version": _s(raw.get("version")),
        "installed_at": installed_at,
        "installed_ts": float(installed_ts or 0.0),
        "size_bytes": size_bytes,
        "size_mb": _size_mb(size_bytes),
    }


def _looks_like_iso(value):
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}T", _s(value)))


def install_record():
    """读安装记录文件（只读，不改任何文件）。

    成功: {"ok": True, "available": bool, "items": [记录条目...],
           "path": "...", "updated_at": ts, ["warning": "..."]}
          available=False 表示还没通过市场装过插件（记录文件不存在）。
    失败: {"ok": False, "code": "bad_json", "error": "..."}
    """
    path = RECORD_PATH
    payload, err = _read_json_file(path)
    if err is not None:
        return err
    if payload is None:
        return {"ok": True, "available": False, "items": [],
                "path": path, "updated_at": 0.0,
                "warning": "还没有安装记录（%s 不存在）" % path}
    if not isinstance(payload, dict):
        return _err("bad_json", "安装记录 %s 顶层不是 JSON 对象" % path)
    raw_items = payload.get("plugins")
    if raw_items is None:
        raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        return _err("bad_json", "安装记录 %s 的 plugins 不是数组" % path)
    items = []
    seen = set()
    for raw in raw_items:
        item = _normalize_record_item(raw)
        if item is None or item["pkg"] in seen:
            continue
        seen.add(item["pkg"])
        items.append(item)
    return {
        "ok": True,
        "available": True,
        "items": items,
        "path": path,
        "updated_at": float(_to_int(payload.get("updated_at"), 0)),
    }


def _write_record(items, now):
    """原子写安装记录（Java 侧也读这个文件，字段见模块文档）。"""
    payload = {
        "version": RECORD_VERSION,
        "updated_at": float(now),
        "plugins": items,
    }
    _write_json_atomic(RECORD_PATH, payload)


def _extra_pkg(entry):
    """arkstar.json plugins.extra 单项 -> 包名（兼容 string / {package|pkg|name}）。"""
    if isinstance(entry, str):
        return _s(entry)
    if isinstance(entry, dict):
        for key in ("package", "pkg", "name"):
            name = _s(entry.get(key))
            if name:
                return name
    return ""


def _read_arkstar():
    """读 arkstar.json -> (cfg, err)；不存在 -> ({}, None)。"""
    path = ARKSTAR_PATH
    payload, err = _read_json_file(path)
    if err is not None:
        return None, _err("bad_arkstar",
                          "读取 Koishi 配置 %s 失败（为避免破坏配置，未写入）：%s"
                          % (path, err.get("error", "")))
    if payload is None:
        return {}, None
    if not isinstance(payload, dict):
        return None, _err("bad_arkstar",
                          "%s 顶层不是 JSON 对象，未写入" % path)
    return payload, None


def _arkstar_apply(pkg, add):
    """读-改-写 arkstar.json 的 plugins.extra（保留其它键/其它插件项）。

    add=True  -> 没有该 pkg 就追加 {"package": pkg, "config": {}}（去重）
    add=False -> 删除该 pkg 的所有形式（string/object）
    返回 {"ok": True, "changed": bool, "path": ..., "extra": [...]} 或结构化错误。
    """
    cfg, err = _read_arkstar()
    if err is not None:
        return err
    path = ARKSTAR_PATH
    plugins = cfg.get("plugins")
    if plugins is None:
        plugins = {}
    if not isinstance(plugins, dict):
        return _err("bad_arkstar",
                    "%s 的 plugins 不是 JSON 对象，未写入（避免破坏配置）"
                    % path)
    extra = plugins.get("extra")
    if extra is None:
        extra = []
    if not isinstance(extra, list):
        return _err("bad_arkstar",
                    "%s 的 plugins.extra 不是数组，未写入（避免破坏配置）"
                    % path)
    names = [_extra_pkg(entry) for entry in extra]
    if add:
        if pkg in names:
            return {"ok": True, "changed": False, "path": path,
                    "extra": extra}
        new_extra = list(extra) + [{"package": pkg, "config": {}}]
    else:
        new_extra = [entry for entry, name in zip(extra, names)
                     if name != pkg]
        if len(new_extra) == len(extra):
            return {"ok": True, "changed": False, "path": path,
                    "extra": extra}
    new_cfg = dict(cfg)
    new_plugins = dict(plugins)
    new_plugins["extra"] = new_extra
    new_cfg["plugins"] = new_plugins
    try:
        _write_json_atomic(path, new_cfg)
    except Exception as exc:  # noqa: BLE001 - 写盘失败翻译成结构化错误
        return _err("io_error", "写入 %s 失败：%s"
                    % (path, str(exc)[:200]))
    return {"ok": True, "changed": True, "path": path, "extra": new_extra}


def _read_record_items():
    """install_record() 的 items；出错时返回 (None, 错误 dict)。"""
    record = install_record()
    if not record.get("ok"):
        return None, record
    return record.get("items") or [], None


def record_install(pkg, version="", size_bytes=None):
    """记录一次「市场安装成功」（真正的 npm 安装由 Java 桥先做完再调这里）。

    同时：
      1) 写 files/frameworks/koishi/data/market_koishi.json（按 pkg 去重，重装=升级）
      2) 合并写 files/frameworks/koishi/data/arkstar.json 的 plugins.extra（去重）
    version 为空时从索引缓存（不联网）补；size_bytes 为空时取市场 installSize。

    成功: {"ok": True, "action": "install", "pkg": "...", "version": "...",
           "record": {...}, "items": [...], "record_path": "...",
           "arkstar": {"changed": bool, "path": "..."}, ["warning": "..."]}
    失败: {"ok": False, "code": "bad_request|bad_pkg|bad_arkstar|io_error", ...}
          写 arkstar 失败时不会写安装记录（宁可没记录也不写坏配置）。
    """
    pkg = _s(pkg)
    if not pkg:
        return _err("bad_request", "缺 pkg（npm 包名）")
    if not _valid_pkg_name(pkg):
        return _err("bad_pkg", "包名不合法（只接受小写 npm 包名，scoped 形如 "
                    "@scope/name）：%s" % pkg)
    version = _s(version)
    now = time.time()
    with _LOCK:
        items, err = _read_record_items()
        if err is not None:
            return err
        existing = next((it for it in items if it.get("pkg") == pkg), None)
        cached = _lookup_cached_entry(pkg)   # 只读索引缓存，绝不联网
        if not version:
            version = ((_s(cached.get("version")) if cached else "")
                       or (_s(existing.get("version")) if existing else ""))
        if size_bytes is None:
            size_bytes = _to_int(cached.get("install_size")) if cached else 0
            if not size_bytes and existing is not None:
                size_bytes = _to_int(existing.get("size_bytes"))
        else:
            size_bytes = _to_int(size_bytes)
        arkstar = _arkstar_apply(pkg, add=True)
        if not arkstar.get("ok"):
            return arkstar
        item = {
            "pkg": pkg,
            "version": version,
            "installed_at": _iso(now),
            "installed_ts": float(now),
            "size_bytes": size_bytes,
            "size_mb": _size_mb(size_bytes),
        }
        updated = [
            it for it in items
            if it.get("pkg") != pkg
        ]
        updated.append(item)
        try:
            _write_record(updated, now)
        except Exception as exc:  # noqa: BLE001
            return _err("io_error", "写入安装记录 %s 失败：%s（arkstar.json "
                        "已更新，重试一次即可补齐）"
                        % (RECORD_PATH, str(exc)[:200]))
        out = {
            "ok": True,
            "action": "install",
            "pkg": pkg,
            "version": version,
            "record": item,
            "items": updated,
            "record_path": RECORD_PATH,
            "arkstar": {"changed": bool(arkstar.get("changed")),
                        "path": ARKSTAR_PATH},
        }
        if size_bytes > BLOCK_SIZE_BYTES:
            out["warning"] = ("该插件 installSize %.1f MB，%s；4GB 设备建议只装 "
                              "1~2 个插件" % (_size_mb(size_bytes), BLOCK_REASON))
        return out


def record_uninstall(pkg):
    """记录一次卸载（幂等）：删安装记录 + 从 arkstar.json 的 plugins.extra 移除。

    成功: {"ok": True, "action": "uninstall", "pkg": "...", "removed": bool,
           "items": [...], "record_path": "...",
           "arkstar": {"changed": bool, "path": "..."}}
    失败: {"ok": False, "code": "bad_request|bad_pkg|bad_arkstar|io_error", ...}
    """
    pkg = _s(pkg)
    if not pkg:
        return _err("bad_request", "缺 pkg（npm 包名）")
    if not _valid_pkg_name(pkg):
        return _err("bad_pkg", "包名不合法：%s" % pkg)
    now = time.time()
    with _LOCK:
        arkstar = _arkstar_apply(pkg, add=False)
        if not arkstar.get("ok"):
            return arkstar
        items, err = _read_record_items()
        if err is not None:
            return err
        removed = any(it.get("pkg") == pkg for it in items)
        updated = [it for it in items if it.get("pkg") != pkg]
        if removed:
            try:
                _write_record(updated, now)
            except Exception as exc:  # noqa: BLE001
                return _err("io_error", "写入安装记录 %s 失败：%s"
                            % (RECORD_PATH, str(exc)[:200]))
        return {
            "ok": True,
            "action": "uninstall",
            "pkg": pkg,
            "removed": removed,
            "items": updated,
            "record_path": RECORD_PATH,
            "arkstar": {"changed": bool(arkstar.get("changed")),
                        "path": ARKSTAR_PATH},
        }


# ---------------------------------------------------------------- 已装列表
def _ext_node_modules_dir():
    return os.path.join(KOISHI_ROOT_DIR, "ext", "node_modules")


def _pkg_on_disk(pkg, ext_dir):
    """ext/node_modules/<pkg> 是否存在；路径不合法/目录无法判断时返回 None。"""
    parts = _pkg_parts(pkg)
    if not parts:
        return None
    return os.path.isdir(os.path.join(ext_dir, *parts))


def _scan_node_modules(ext_dir):
    """扫 ext/node_modules 下的包（含 @scope），返回 pkg -> {version, dir}。"""
    out = {}
    if not os.path.isdir(ext_dir):
        return out
    try:
        names = sorted(os.listdir(ext_dir), key=lambda n: n.lower())
    except OSError:
        return out
    for name in names:
        if name.startswith("."):
            continue
        path = os.path.join(ext_dir, name)
        if not os.path.isdir(path):
            continue
        if name.startswith("@") and len(name) > 1:
            try:
                subs = sorted(os.listdir(path), key=lambda n: n.lower())
            except OSError:
                subs = []
            for sub in subs:
                if sub.startswith("."):
                    continue
                sp = os.path.join(path, sub)
                if os.path.isdir(sp):
                    out[name + "/" + sub] = {
                        "dir": name + "/" + sub,
                        "version": _pkg_version(sp),
                    }
            continue
        out[name] = {"dir": name, "version": _pkg_version(path)}
    return out


def _pkg_version(path):
    try:
        with open(os.path.join(path, "package.json"), encoding="utf-8") as f:
            data = json.load(f)
        return _s(data.get("version"))
    except Exception:
        return ""


def _installed_uncached():
    """已装插件 = 安装记录 + 检测 ext/node_modules/<pkg> 是否存在。

    以安装记录为准（框架升级会重写 root/，ext 可能整个丢失，记录另存 data/）；
    ext 目录不存在时 on_disk=None（不猜路径）。记录里没有的包不列（不扫目录）。

    成功: {"ok": True, "available": bool, "items": [
              {"pkg": "...", "version": "...", "installed_at": "...",
               "size_mb": 1.18, "size_bytes": 1234567,
               "on_disk": true|false|null}, ...],
           "record_path": "...", "ext_dir": "...",
           "on_disk_checked": bool, ["warning": "..."]}
    失败: 透传 install_record 的结构化错误。
    """
    record = install_record()
    if not record.get("ok"):
        record = {"ok": True, "available": False, "items": [],
                  "warning": record.get("error") or "安装记录读取失败"}
    items = record.get("items") or []
    ext_dir = _ext_node_modules_dir()
    checked = os.path.isdir(ext_dir)
    scanned = _scan_node_modules(ext_dir) if checked else {}
    out_items = []
    seen = set()
    for item in items:
        pkg = _s(item.get("pkg"))
        seen.add(pkg)
        disk = scanned.get(pkg) or {}
        out_items.append({
            "pkg": pkg,
            "version": _s(item.get("version")) or _s(disk.get("version")),
            "installed_at": item["installed_at"],
            "size_mb": item["size_mb"],
            "size_bytes": item["size_bytes"],
            "on_disk": (_pkg_on_disk(pkg, ext_dir) if checked else None),
        })
    # 磁盘上有但安装记录缺失的包也列出来（历史安装/外部安装）
    for pkg, info in scanned.items():
        if pkg in seen:
            continue
        out_items.append({
            "pkg": pkg,
            "version": _s(info.get("version")),
            "installed_at": "",
            "size_mb": 0,
            "size_bytes": 0,
            "on_disk": True,
        })
    out_items.sort(key=lambda it: _s(it.get("pkg")).lower())
    out = {
        "ok": True,
        "available": bool(record.get("available")) or checked,
        "items": out_items,
        "record_path": RECORD_PATH,
        "ext_dir": ext_dir,
        "on_disk_checked": checked,
    }
    if not out["available"]:
        out["warning"] = record.get("warning") or "还没有安装记录"
    elif not checked:
        out["warning"] = ("未找到 Koishi ext 目录（%s），已装状态以记录为准"
                          % ext_dir)
    return out


_KO_INST_CACHE = {"at": 0.0, "mtime": 0.0, "data": None, "map": None}
_KO_INST_TTL = 30.0


def installed():
    """已装 Koishi 插件（30 秒 TTL + ext/node_modules mtime 失效）。"""
    global _KO_INST_CACHE
    ext_dir = _ext_node_modules_dir()
    try:
        mtime = os.path.getmtime(ext_dir) if os.path.isdir(ext_dir) else 0.0
    except OSError:
        mtime = 0.0
    # 安装记录变化也必须让缓存失效（否则 record install/uninstall 后 30s 内读到旧快照）
    try:
        if os.path.isfile(RECORD_PATH):
            mtime = max(mtime, os.path.getmtime(RECORD_PATH))
    except OSError:
        pass
    now = time.time()
    with _LOCK:
        if (_KO_INST_CACHE.get("data") is not None
                and now - _KO_INST_CACHE.get("at", 0.0) < _KO_INST_TTL
                and _KO_INST_CACHE.get("mtime") == mtime):
            return _KO_INST_CACHE["data"]
    data = _installed_uncached()
    with _LOCK:
        _KO_INST_CACHE["at"] = now
        _KO_INST_CACHE["mtime"] = mtime
        _KO_INST_CACHE["data"] = data
        _KO_INST_CACHE["map"] = None
    return data


def installed_map():
    """pkg 名 -> 已装记录（按 pkg 小写匹配）。"""
    data = installed()
    with _LOCK:
        cached = _KO_INST_CACHE.get("map")
    if cached is not None:
        return cached
    imap = {}
    for item in data.get("items") or []:
        pkg = _s(item.get("pkg")).lower()
        if pkg:
            imap.setdefault(pkg, item)
    with _LOCK:
        _KO_INST_CACHE["map"] = imap
    return imap


def _with_installed(item, imap=None):
    out = dict(item)
    if imap is None:
        imap = installed_map()
    name = _s(out.get("name")).lower()
    rec = imap.get(name)
    out["installed"] = bool(rec)
    out["installed_version"] = _s(rec.get("version")) if rec else ""
    return out
