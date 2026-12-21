#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""market_koishi.py + webui /api/market/koishi/* 自测（本机 mock，不联网/不碰设备）。

用法：
    python -X utf8 tools\\test_market_koishi.py

覆盖：
  · 路径/默认值：缓存 files/aibot/market_koishi.json、Koishi data/root、
    ext/node_modules、6 小时 TTL、60 秒合规限速、User-Agent、两个索引源
  · fetch_index：真实索引字段解析（package.* / downloads.lastMonth /
    manifest.description / installSize / verified/deprecated/insecure）、
    精简字段（不含原始 package/manifest）、TTL 内存+磁盘缓存、force 刷新、
    ETag/304、60s 自限（force 也不绕过）、失败回退旧缓存、超时/HTTP 500/
    非 JSON/空索引/连不上 的结构化错误
  · search：name/desc/author 模糊匹配、下载量降序、分页边界、install_size
    透传、>200MB blocked+reason、错误透传
  · 记录：market_koishi.json 写入/去重/升级、arkstar.json 读-改-写保留其它键、
    plugins.extra 去重与 string 形式兼容、损坏配置不覆盖、卸载幂等、
    installed() 的 ext/node_modules 检测与 on_disk=null 降级
  · webui 4 个 HTTP 接口（list/installed/record/status）
"""

import http.server
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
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


# =====================================================================
# 临时 HOME（files/ 根）+ 假 Koishi 目录
# =====================================================================
TMP = tempfile.mkdtemp(prefix="arkstar_market_koishi_")
HOME = os.path.join(TMP, "home")
AIBOT_DIR = os.path.join(HOME, "aibot")
DATA = os.path.join(HOME, "frameworks", "koishi", "data")
ROOT = os.path.join(HOME, "frameworks", "koishi", "root")
EXT = os.path.join(ROOT, "ext", "node_modules")
os.makedirs(DATA)
os.makedirs(EXT)

os.environ["BOTAGENT_HOME_ROOT"] = HOME
for _k in ("BOTAGENT_KOISHI_DATA", "BOTAGENT_KOISHI_ROOT",
           "BOTAGENT_KOISHI_MARKET_CACHE", "BOTAGENT_KOISHI_RECORD",
           "BOTAGENT_KOISHI_ARKSTAR"):
    os.environ.pop(_k, None)
sys.path.insert(0, AIBOT)

import market_koishi as mk  # noqa: E402

# =====================================================================
# 假 registry 索引（字段形状对齐 2026-12 实测的真实 index.json）
# =====================================================================
MB = 1024 * 1024


def _shortname(name):
    base = name.rsplit("/", 1)[-1]
    for prefix in ("koishi-plugin-", "plugin-"):
        if base.startswith(prefix):
            return base[len(prefix):]
    return base


def _entry(name, *, version="1.0.0", pkgdesc="", manifest_desc=None,
           keywords=None, links=None, publisher="alice", maintainers=None,
           author=None, downloads=0, install_size=None, category="other",
           verified=False, deprecated=False, insecure=False):
    pkg = {"name": name, "version": version,
           "description": pkgdesc, "keywords": list(keywords or [])}
    if links is not None:
        pkg["links"] = links
    if publisher:
        pkg["publisher"] = {"username": publisher}
    if maintainers is not None:
        pkg["maintainers"] = maintainers
    if author is not None:
        pkg["author"] = author
    obj = {
        "package": pkg,
        "shortname": _shortname(name),
        "downloads": {"lastMonth": downloads},
        "category": category,
        "verified": verified,
        "manifest": ({"description": manifest_desc}
                     if manifest_desc is not None else {}),
    }
    if install_size is not None:
        obj["installSize"] = install_size
    if deprecated:
        obj["deprecated"] = "deprecated for test"   # 实测是原因字符串
    if insecure:
        obj["insecure"] = True
    return obj


OBJECTS = [
    _entry("koishi-plugin-weather", version="2.1.0",
           pkgdesc="Weather query plugin",
           manifest_desc={"en": "Weather EN", "zh": "天气预报"},
           keywords=["koishi", "plugin", "weather"],
           links={"repository":
                  "https://github.com/alice/koishi-plugin-weather"},
           publisher="alice", downloads=3456, install_size=1234567,
           category="tool", verified=True),
    _entry("koishi-plugin-chess", version="4.3.0",
           manifest_desc="Chess game plugin",
           keywords=["koishi", "chess"],
           links={"homepage": "https://example.invalid/chess"},
           publisher="bob", downloads=120, install_size=300000,
           category="game"),
    _entry("@koishijs/plugin-console", version="5.30.11",
           publisher="shigma", downloads=1957, install_size=2468314,
           category="webui", verified=True),
    _entry("koishi-plugin-huge", pkgdesc="Huge plugin", downloads=50,
           install_size=300 * MB),
    _entry("koishi-plugin-exact200", pkgdesc="At 200MB boundary",
           downloads=10, install_size=200 * MB),
    _entry("koishi-plugin-over200", pkgdesc="Just over 200MB",
           downloads=9, install_size=200 * MB + 1),
    _entry("koishi-plugin-nosize", version="9.9.9",
           pkgdesc="No installSize field", downloads=5000),
    _entry("koishi-plugin-legacy", version="0.1.0",
           pkgdesc="Deprecated & insecure plugin", downloads=7,
           install_size=1000, deprecated=True, insecure=True),
    _entry("koishi-plugin-norepo", pkgdesc="No repo link", downloads=6,
           install_size=1000),
    _entry("koishi-plugin-team", pkgdesc="Team maintained plugin",
           downloads=5, install_size=1000, publisher=None,
           maintainers=[{"username": "teamlead"}]),
    _entry("koishi-plugin-authordict", pkgdesc="Author given as object",
           downloads=4, install_size=1000, publisher=None, maintainers=[],
           author={"name": "dictname"}),
]
for _i in range(30):
    OBJECTS.append(_entry(
        "koishi-plugin-demo%02d" % _i, version="1.0.%d" % _i,
        pkgdesc="第 %d 个演示插件" % _i, keywords=["koishi", "demo"],
        publisher="demo", downloads=1000 - _i, install_size=100000 + _i,
        category="demo"))
INDEX = {"version": 6, "time": "Sat, 05 Dec 2026 09:34:49 GMT",
         "total": len(OBJECTS), "objects": OBJECTS}
COUNT = len(OBJECTS)


def entry_of(name):
    for obj in OBJECTS:
        if obj["package"]["name"] == name:
            return obj
    return None


def expected_order():
    rows = []
    for obj in OBJECTS:
        rows.append((obj["package"]["name"],
                     obj["downloads"]["lastMonth"]))
    rows.sort(key=lambda row: (-row[1], row[0].lower()))
    return [name for name, _ in rows]


EXPECTED_ORDER = expected_order()

# =====================================================================
# mock HTTP 服务器（两个索引源）
# =====================================================================
MOCK = {
    "index_calls": 0,
    "fallback_calls": 0,
    "index_mode": "ok",
    "fallback_mode": "ok",
    "index_headers": [],
    "fallback_headers": [],
    "etag": '"mock-etag-1"',
}


class MockHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):  # noqa: A003 - 安静
        pass

    def _send_json(self, obj, status=200, etag=None):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            if etag:
                self.send_header("ETag", etag)
            self.end_headers()
            self.wfile.write(raw)
        except Exception:
            pass

    def _send_raw(self, raw, status=200, mime="text/html"):
        try:
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except Exception:
            pass

    def _send_304(self, etag):
        try:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
        except Exception:
            pass

    def _serve(self, mode, counter_key, headers_key):
        MOCK[counter_key] += 1
        headers = {k.lower(): v for k, v in self.headers.items()}
        MOCK[headers_key].append(headers)
        if mode == "slow":
            time.sleep(1.2)
        if mode == "500":
            self._send_json({"error": "boom"}, status=500)
        elif mode == "badjson":
            self._send_raw(b"<html>not json</html>")
        elif mode == "empty":
            self._send_json({"version": 6, "total": 0, "objects": []})
        elif mode == "etag":
            if headers.get("if-none-match") == MOCK["etag"]:
                self._send_304(MOCK["etag"])
            else:
                self._send_json(INDEX, etag=MOCK["etag"])
        else:
            self._send_json(INDEX)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/index.json":
            self._serve(MOCK["index_mode"], "index_calls", "index_headers")
        elif path == "/fallback/index.json":
            self._serve(MOCK["fallback_mode"], "fallback_calls",
                        "fallback_headers")
        else:
            self._send_json({"error": "not found"}, status=404)


SERVER = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
BASE = "http://127.0.0.1:%d" % SERVER.server_address[1]
threading.Thread(target=SERVER.serve_forever, daemon=True).start()
GOOD_URLS = (BASE + "/index.json", BASE + "/fallback/index.json")

WEBUI_SERVER = None


def _closed_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def fresh_network(force=True):
    """清掉 60s 自限时间戳后再请求（模拟“上次抓取已超过 60 秒”）。"""
    mk._LAST_ATTEMPT[0] = 0.0
    return mk.fetch_index(force=force)


def items_by_name(result):
    return {it.get("name"): it for it in (result.get("items") or [])}


try:
    # =================================================================
    # 一、路径 / 默认值
    # =================================================================
    print("=" * 72)
    print("[路径/默认值]")
    check("APP_DIR 跟随 BOTAGENT_HOME_ROOT",
          mk.APP_DIR == os.path.realpath(os.path.join(HOME, "aibot")),
          mk.APP_DIR)
    check("FILES_ROOT = files 根", mk.FILES_ROOT == HOME, mk.FILES_ROOT)
    check("索引缓存 = files/aibot/market_koishi.json",
          os.path.normcase(mk.CACHE_PATH) == os.path.normcase(
              os.path.join(HOME, "aibot", "market_koishi.json")),
          mk.CACHE_PATH)
    check("数据目录 = files/frameworks/koishi/data",
          os.path.normcase(mk.KOISHI_DATA_DIR) == os.path.normcase(
              os.path.realpath(DATA)), mk.KOISHI_DATA_DIR)
    check("root 目录 = files/frameworks/koishi/root",
          os.path.normcase(mk.KOISHI_ROOT_DIR) == os.path.normcase(
              os.path.realpath(ROOT)), mk.KOISHI_ROOT_DIR)
    check("安装记录 = <data>/market_koishi.json",
          os.path.normcase(mk.RECORD_PATH) == os.path.normcase(
              os.path.join(os.path.realpath(DATA), "market_koishi.json")),
          mk.RECORD_PATH)
    check("arkstar.json = <data>/arkstar.json",
          os.path.normcase(mk.ARKSTAR_PATH) == os.path.normcase(
              os.path.join(os.path.realpath(DATA), "arkstar.json")),
          mk.ARKSTAR_PATH)
    check("ext 目录 = <root>/ext/node_modules",
          os.path.normcase(mk._ext_node_modules_dir()) == os.path.normcase(
              os.path.join(os.path.realpath(ROOT), "ext", "node_modules")),
          mk._ext_node_modules_dir())
    check("主源 = registry.koishi.chat / 回退 = yumetsuki",
          mk.INDEX_URLS == (
              "https://registry.koishi.chat/index.json",
              "https://koishi-registry.yumetsuki.moe/index.json")
          and mk.MARKET_URL == mk.INDEX_URLS[0], mk.INDEX_URLS)
    check("User-Agent = ArkstarHost/1.0 (KoishiPluginMarket)",
          mk.USER_AGENT == "ArkstarHost/1.0 (KoishiPluginMarket)",
          mk.USER_AGENT)
    check("TTL 6 小时 / 60s 限速 / 超时 30s",
          mk.CACHE_TTL == 6 * 3600 and mk.MIN_FETCH_INTERVAL == 60.0
          and mk.MARKET_TIMEOUT == 30,
          (mk.CACHE_TTL, mk.MIN_FETCH_INTERVAL, mk.MARKET_TIMEOUT))
    check("分页默认 20 / 上限 100",
          mk.DEFAULT_PAGE_SIZE == 20 and mk.MAX_PAGE_SIZE == 100,
          (mk.DEFAULT_PAGE_SIZE, mk.MAX_PAGE_SIZE))
    check("4GB 约束阈值 200MB",
          mk.BLOCK_SIZE_BYTES == 200 * MB
          and "4GB 设备不建议" in mk.BLOCK_REASON, mk.BLOCK_REASON)
    check("精简字段表 = 13 个（8 个约定字段 + 4 个提示字段）",
          len(mk.COMPACT_FIELDS) == 13
          and set(("name", "desc", "version", "author", "repo",
                   "downloads", "install_size", "tags"))
          <= set(mk.COMPACT_FIELDS), mk.COMPACT_FIELDS)

    _alt = os.path.join(TMP, "alt_data")
    os.environ["BOTAGENT_KOISHI_DATA"] = _alt
    check("BOTAGENT_KOISHI_DATA 覆盖数据目录",
          mk._pick_koishi_data_dir() == os.path.realpath(_alt),
          mk._pick_koishi_data_dir())
    os.environ.pop("BOTAGENT_KOISHI_DATA", None)
    _alt_root = os.path.join(TMP, "alt_root")
    os.environ["BOTAGENT_KOISHI_ROOT"] = _alt_root
    check("BOTAGENT_KOISHI_ROOT 覆盖 root 目录",
          mk._pick_koishi_root_dir() == os.path.realpath(_alt_root),
          mk._pick_koishi_root_dir())
    os.environ.pop("BOTAGENT_KOISHI_ROOT", None)

    check("包名校验：合法（含 scoped）/ 非法",
          mk._valid_pkg_name("koishi-plugin-chess")
          and mk._valid_pkg_name("@koishijs/plugin-console")
          and not mk._valid_pkg_name("Bad Name")
          and not mk._valid_pkg_name("../evil")
          and not mk._valid_pkg_name("@scope/")
          and not mk._valid_pkg_name(""), "")
    check("_pkg_parts scoped 拆两层 / 非法包 None",
          mk._pkg_parts("@koishijs/plugin-console")
          == ["@koishijs", "plugin-console"]
          and mk._pkg_parts("koishi-plugin-x") == ["koishi-plugin-x"]
          and mk._pkg_parts("../x") is None, mk._pkg_parts("../x"))
    check("_size_mb(1234567) = 1.18", mk._size_mb(1234567) == 1.18,
          mk._size_mb(1234567))
    check("_iso 输出 UTC ISO8601", mk._iso(1796463000).endswith("Z")
          and len(mk._iso(1796463000)) == 20, mk._iso(1796463000))

    mk.INDEX_URLS = GOOD_URLS
    mk.MARKET_URL = GOOD_URLS[0]

    # =================================================================
    # 二、fetch_index：解析 / 缓存 / TTL / force / ETag
    # =================================================================
    print("=" * 72)
    print("[fetch_index 缓存]")
    mk.reset_cache(remove_disk=True)
    st = mk.status()
    check("无缓存时 status：index_count=0 / cached=false",
          st.get("ok") is True and st.get("index_count") == 0
          and st.get("cached") is False and st.get("fetched_at") == 0,
          st)

    d = mk.fetch_index()
    check("首次联网 ok=true / cached=false / 条数正确",
          d.get("ok") is True and d.get("cached") is False
          and d.get("count") == COUNT and d.get("stale") is False, d)
    check("市场请求次数 = 1", MOCK["index_calls"] == 1, MOCK["index_calls"])
    first_hdr = MOCK["index_headers"][0] if MOCK["index_headers"] else {}
    check("请求带指定 User-Agent",
          first_hdr.get("user-agent") == "ArkstarHost/1.0 (KoishiPluginMarket)",
          first_hdr.get("user-agent"))
    check("请求 Accept: application/json",
          first_hdr.get("accept") == "application/json",
          first_hdr.get("accept"))
    check("首次请求不带 If-None-Match",
          "if-none-match" not in first_hdr, first_hdr)
    by_name = items_by_name(d)
    weather = by_name.get("koishi-plugin-weather") or {}
    check("解析 name/version/author/downloads/install_size",
          weather.get("name") == "koishi-plugin-weather"
          and weather.get("version") == "2.1.0"
          and weather.get("author") == "alice"
          and weather.get("downloads") == 3456
          and weather.get("install_size") == 1234567
          and weather.get("shortname") == "weather", weather)
    check("manifest.description 中文优先（zh 描述）",
          weather.get("desc") == "天气预报", weather.get("desc"))
    check("repo 取 links.repository / tags 取 keywords",
          weather.get("repo") == "https://github.com/alice/koishi-plugin-weather"
          and weather.get("tags") == ["koishi", "plugin", "weather"], weather)
    check("category/verified 透传",
          weather.get("category") == "tool"
          and weather.get("verified") is True, weather)
    chess = by_name.get("koishi-plugin-chess") or {}
    check("manifest.description 为字符串时直接用",
          chess.get("desc") == "Chess game plugin", chess.get("desc"))
    check("repo 无 repository 时回退 homepage",
          chess.get("repo") == "https://example.invalid/chess", chess)
    console = by_name.get("@koishijs/plugin-console") or {}
    check("无描述/无链接时 desc/repo 空串（不报错）",
          console.get("desc") == "" and console.get("repo") == ""
          and console.get("author") == "shigma", console)
    check("无 installSize 时 install_size=0",
          (by_name.get("koishi-plugin-nosize") or {}).get("install_size")
          == 0, by_name.get("koishi-plugin-nosize"))
    legacy = by_name.get("koishi-plugin-legacy") or {}
    check("deprecated/insecure 标记透传",
          legacy.get("deprecated") is True
          and legacy.get("insecure") is True, legacy)
    check("作者回退 maintainers[0].username",
          (by_name.get("koishi-plugin-team") or {}).get("author")
          == "teamlead", by_name.get("koishi-plugin-team"))
    check("作者回退 package.author.name（dict）",
          (by_name.get("koishi-plugin-authordict") or {}).get("author")
          == "dictname", by_name.get("koishi-plugin-authordict"))
    check("index 条目不回传原始 package/manifest（精简字段）",
          set(weather) == set(mk.COMPACT_FIELDS), sorted(weather))

    d2 = mk.fetch_index()
    check("TTL 内第二次 cached=true 且复用同一解析结果",
          d2.get("cached") is True and d2.get("items") is d.get("items")
          and MOCK["index_calls"] == 1,
          (d2.get("cached"), MOCK["index_calls"]))
    check("磁盘缓存已写入 files/aibot/market_koishi.json",
          os.path.isfile(mk.CACHE_PATH), mk.CACHE_PATH)
    disk = read_json(mk.CACHE_PATH)
    check("磁盘缓存结构 version/source/etag/fetched_at/count/items",
          disk.get("version") == 1
          and disk.get("source") == GOOD_URLS[0]
          and len(disk.get("items") or []) == COUNT
          and disk.get("fetched_at", 0) > 0, list(disk))
    check("磁盘缓存只存精简字段（体积可控）",
          set((disk.get("items") or [{}])[0]) == set(mk.COMPACT_FIELDS)
          and os.path.getsize(mk.CACHE_PATH) < 200 * 1024,
          os.path.getsize(mk.CACHE_PATH))
    mk.reset_cache(remove_disk=False)   # 只清内存，模拟宿主重启
    d3 = mk.fetch_index()
    check("重启后从磁盘缓存恢复（不再联网）",
          d3.get("cached") is True and MOCK["index_calls"] == 1,
          (d3.get("cached"), MOCK["index_calls"]))

    d4 = mk.fetch_index(force=True)     # 距上次联网 < 60s
    check("60s 自限：force 也不联网，返回旧缓存 + rate_limited",
          d4.get("ok") is True and d4.get("cached") is True
          and d4.get("rate_limited") is True and d4.get("warning")
          and MOCK["index_calls"] == 1,
          (d4.get("cached"), d4.get("rate_limited"),
           MOCK["index_calls"]))
    d5 = fresh_network(force=True)
    check("超过 60s 后 force=true 重新联网（忽略 TTL）",
          d5.get("cached") is False and MOCK["index_calls"] == 2
          and d5.get("rate_limited") is False, (d5, MOCK["index_calls"]))

    # ETag / 304
    MOCK["index_mode"] = "etag"
    d6 = fresh_network(force=True)
    check("ETag 模式首次联网拿到完整条目并保存 etag",
          d6.get("cached") is False and MOCK["index_calls"] == 3
          and read_json(mk.CACHE_PATH).get("etag") == MOCK["etag"],
          read_json(mk.CACHE_PATH).get("etag"))
    fetched_before = read_json(mk.CACHE_PATH).get("fetched_at")
    time.sleep(0.02)
    d7 = fresh_network(force=True)
    hdr7 = MOCK["index_headers"][-1] if MOCK["index_headers"] else {}
    check("304 请求带 If-None-Match",
          hdr7.get("if-none-match") == MOCK["etag"],
          hdr7.get("if-none-match"))
    check("304 Not Modified：ok/cached/not_modified，且不重复下发大条目",
          d7.get("ok") is True and d7.get("cached") is True
          and d7.get("not_modified") is True
          and d7.get("count") == COUNT, d7)
    check("304 后 fetched_at 刷新",
          read_json(mk.CACHE_PATH).get("fetched_at") >= fetched_before,
          (fetched_before,
           read_json(mk.CACHE_PATH).get("fetched_at")))
    MOCK["index_mode"] = "ok"

    # TTL 过期（把 fetched_at 往回拨 7 小时）
    mk._MEM["fetched_at"] = time.time() - (mk.CACHE_TTL + 60)
    mk._LAST_ATTEMPT[0] = 0.0
    d8 = mk.fetch_index()
    check("TTL 过期后自动重新联网",
          d8.get("cached") is False and MOCK["index_calls"] == 5,
          (d8.get("cached"), MOCK["index_calls"]))

    # =================================================================
    # 三、主源/回退源与失败处理
    # =================================================================
    print("=" * 72)
    print("[回退/失败]")
    mk.reset_cache(remove_disk=True)
    MOCK["index_mode"] = "500"
    MOCK["fallback_mode"] = "ok"
    d = fresh_network()
    check("主源 HTTP 500 -> 自动回退第二个源",
          d.get("ok") is True and d.get("cached") is False
          and d.get("source") == GOOD_URLS[1]
          and MOCK["fallback_calls"] == 1, (d.get("source"), d))

    MOCK["index_mode"] = "500"
    MOCK["fallback_mode"] = "500"
    d = fresh_network()
    check("两个源都失败 + 有旧缓存 -> ok/stale/warning",
          d.get("ok") is True and d.get("cached") is True
          and d.get("stale") is True and d.get("warning")
          and "缓存" in d.get("warning", ""), d)
    check("回退后仍保留原索引条数",
          d.get("count") == COUNT, d.get("count"))

    mk.reset_cache(remove_disk=True)
    d = fresh_network()
    check("两个源都失败 + 无缓存 -> ok=false/code=http_error",
          d.get("ok") is False and d.get("code") == "http_error"
          and d.get("items") == [], d)

    mk.MARKET_TIMEOUT = 0.4
    MOCK["index_mode"] = "slow"
    MOCK["fallback_mode"] = "slow"
    mk.reset_cache(remove_disk=True)
    d = fresh_network()
    check("超时 -> ok=false/code=timeout",
          d.get("ok") is False and d.get("code") == "timeout"
          and "超时" in d.get("error", ""), d)
    mk.MARKET_TIMEOUT = 30
    MOCK["index_mode"] = "badjson"
    MOCK["fallback_mode"] = "badjson"
    d = fresh_network()
    check("非 JSON -> ok=false/code=bad_response",
          d.get("ok") is False and d.get("code") == "bad_response", d)
    MOCK["index_mode"] = "empty"
    MOCK["fallback_mode"] = "empty"
    d = fresh_network()
    check("空 objects 索引 -> ok=false/code=bad_response",
          d.get("ok") is False and d.get("code") == "bad_response", d)

    _good = mk.INDEX_URLS
    _port = _closed_port()
    mk.INDEX_URLS = ("http://127.0.0.1:%d/index.json" % _port,
                     "http://127.0.0.1:%d/fb.json" % _port)
    mk.reset_cache(remove_disk=True)
    d = fresh_network()
    check("源地址连不上 -> ok=false/code=network_error",
          d.get("ok") is False and d.get("code") == "network_error", d)
    mk.INDEX_URLS = _good

    mk.reset_cache(remove_disk=True)
    mk._LAST_ATTEMPT[0] = time.time()   # 1 秒前刚失败过
    d = mk.fetch_index(force=True)
    check("无缓存 + 60s 内重试 -> ok=false/code=rate_limited",
          d.get("ok") is False and d.get("code") == "rate_limited"
          and d.get("items") == [], d)

    MOCK["index_mode"] = "ok"
    MOCK["fallback_mode"] = "ok"
    mk.reset_cache(remove_disk=True)
    d = fresh_network()
    check("恢复后重新联网成功", d.get("ok") is True
          and d.get("cached") is False and d.get("count") == COUNT, d)

    # =================================================================
    # 四、search
    # =================================================================
    print("=" * 72)
    print("[search]")
    s = mk.search("")
    names = [it.get("name") for it in (s.get("items") or [])]
    check("空关键词 total=全部 / 默认 page_size=20",
          s.get("ok") is True and s.get("total") == COUNT
          and s.get("page_size") == 20 and s.get("page") == 1
          and len(names) == 20, (s.get("total"), s.get("page_size")))
    check("按 downloads 降序、同量按包名（首页顺序正确）",
          names == EXPECTED_ORDER[:20],
          (names[:5], EXPECTED_ORDER[:5]))
    s2 = mk.search("", page=2, page_size=10)
    n2 = [it.get("name") for it in (s2.get("items") or [])]
    check("分页第 2 页 page_size=10 正确",
          s2.get("page") == 2 and s2.get("total") == COUNT
          and n2 == EXPECTED_ORDER[10:20], n2)
    s3 = mk.search("", page=0, page_size=999)
    check("page 下限 1 / page_size 上限 100",
          s3.get("page") == 1 and s3.get("page_size") == 100, s3)
    s4 = mk.search("", page_size=0)
    check("page_size=0 回退默认 20", s4.get("page_size") == 20, s4)
    check("列表条目带 install_size / install_size_mb / blocked",
          isinstance(s["items"][0].get("install_size"), int)
          and "install_size_mb" in s["items"][0]
          and s["items"][0].get("blocked") is False
          and s["items"][0].get("reason") == "", s["items"][0])
    check("列表 cached 标志透传", s.get("cached") is True, s.get("cached"))

    check("q=天气 命中中文描述",
          mk.search("天气").get("total") == 1
          and mk.search("天气")["items"][0]["name"]
          == "koishi-plugin-weather", mk.search("天气")["items"])
    check("q=WEATHER 大小写不敏感命中 name",
          mk.search("WEATHER").get("total") >= 1
          and any(it["name"] == "koishi-plugin-weather"
                  for it in mk.search("WEATHER")["items"]), "")
    check("q=chess 命中 manifest 字符串描述",
          mk.search("chess").get("total") == 1
          and mk.search("chess")["items"][0]["name"]
          == "koishi-plugin-chess", mk.search("chess")["items"])
    check("q=teamlead 命中 author",
          mk.search("teamlead").get("total") == 1
          and mk.search("teamlead")["items"][0]["name"]
          == "koishi-plugin-team", mk.search("teamlead")["items"])
    check("q=第 7 个 命中 desc 且只命中 1 条",
          mk.search("第 7 个").get("total") == 1
          and mk.search("第 7 个")["items"][0]["name"]
          == "koishi-plugin-demo07", "")
    demo1 = mk.search("demo1", page_size=100)
    check("q=demo1 命中 demo10~demo19 共 10 条",
          demo1.get("total") == 10
          and all(it["name"].startswith("koishi-plugin-demo1")
                  for it in demo1["items"]), demo1.get("total"))
    nohit = mk.search("不存在的关键词xyz")
    check("无命中 total=0 / items=[]",
          nohit.get("total") == 0 and nohit.get("items") == [], nohit)

    huge = mk.search("huge")["items"][0]
    check("install_size > 200MB -> blocked=true + reason",
          huge.get("blocked") is True
          and huge.get("reason") == mk.BLOCK_REASON
          and huge.get("install_size") == 300 * MB
          and huge.get("install_size_mb") == 300.0, huge)
    exact = mk.search("exact200")["items"][0]
    check("恰好 200MB 不阻断（阈值是 >200MB）",
          exact.get("blocked") is False
          and exact.get("install_size") == 200 * MB, exact)
    over = mk.search("over200")["items"][0]
    check("200MB+1 -> blocked=true",
          over.get("blocked") is True, over)
    check("tags 为数组透传",
          (mk.search("weather")["items"][0].get("tags")
           == ["koishi", "plugin", "weather"]), "")

    # 索引不可用时 search 结构化返回
    mk.reset_cache(remove_disk=True)
    mk.INDEX_URLS = ("http://127.0.0.1:%d/x.json" % _port,)
    mk._LAST_ATTEMPT[0] = 0.0
    bad = mk.search("")
    check("索引不可用时 search 结构化错误（total=0/items=[]）",
          bad.get("ok") is False and bad.get("code") == "network_error"
          and bad.get("total") == 0 and bad.get("items") == [], bad)
    mk.INDEX_URLS = _good
    mk.reset_cache(remove_disk=True)
    fresh_network()

    # =================================================================
    # 五、安装记录 + arkstar.json 合并
    # =================================================================
    print("=" * 72)
    print("[记录/arkstar]")
    ARKSTAR_INIT = {
        "port": 6186,
        "plugins": {
            "help": True, "admin": False, "echo": True,
            "extra": [
                {"package": "koishi-plugin-manual", "config": {"foo": 1}},
                "koishi-plugin-string-form",
                {"package": "koishi-plugin-weather",
                 "config": {"legacy": True}},
            ],
        },
        "custom": {"keep": ["me"]},
    }
    write_json(mk.ARKSTAR_PATH, ARKSTAR_INIT)

    rec = mk.install_record()
    check("记录不存在时 install_record：ok/available=false/items=[]",
          rec.get("ok") is True and rec.get("available") is False
          and rec.get("items") == [], rec)

    r = mk.record_install("koishi-plugin-weather", "2.1.0")
    check("record_install ok=true / action=install",
          r.get("ok") is True and r.get("action") == "install"
          and r.get("version") == "2.1.0", r)
    item = r.get("record") or {}
    check("记录条目字段完整（pkg/version/installed_at/ts/size）",
          item.get("pkg") == "koishi-plugin-weather"
          and item.get("version") == "2.1.0"
          and item.get("installed_at", "").endswith("Z")
          and item.get("installed_ts", 0) > 0
          and item.get("size_bytes") == 1234567
          and item.get("size_mb") == 1.18, item)
    rec = mk.install_record()
    check("market_koishi.json 写入成功（version=1 / plugins 数组）",
          os.path.isfile(mk.RECORD_PATH)
          and read_json(mk.RECORD_PATH).get("version") == 1
          and len(read_json(mk.RECORD_PATH).get("plugins") or []) == 1,
          read_json(mk.RECORD_PATH))
    ark = read_json(mk.ARKSTAR_PATH)
    check("arkstar.json 已有同包不重复追加（去重）",
          r["arkstar"]["changed"] is False
          and len(ark["plugins"]["extra"]) == 3
          and [e for e in ark["plugins"]["extra"]
               if isinstance(e, dict)
               and e.get("package") == "koishi-plugin-weather"] 
          == [{"package": "koishi-plugin-weather",
               "config": {"legacy": True}}], ark["plugins"]["extra"])
    check("arkstar.json 其它顶层键/plugins 开关保留",
          ark.get("port") == 6186 and ark.get("custom") == {"keep": ["me"]}
          and ark["plugins"].get("help") is True
          and ark["plugins"].get("admin") is False
          and ark["plugins"].get("echo") is True, ark)
    check("arkstar.json 其它 extra 项（dict 配置 / string 形式）保留",
          ark["plugins"]["extra"][0]
          == {"package": "koishi-plugin-manual", "config": {"foo": 1}}
          and ark["plugins"]["extra"][1] == "koishi-plugin-string-form", ark)

    r2 = mk.record_install("koishi-plugin-chess")
    check("record_install 缺版本时从索引缓存补（不联网）",
          r2.get("ok") is True and r2.get("version") == "4.3.0"
          and r2["record"].get("size_bytes") == 300000, r2)
    check("新包追加到 plugins.extra（canonical {package,config}）",
          r2["arkstar"]["changed"] is True
          and read_json(mk.ARKSTAR_PATH)["plugins"]["extra"][-1]
          == {"package": "koishi-plugin-chess", "config": {}},
          read_json(mk.ARKSTAR_PATH)["plugins"]["extra"])
    ts_first = r2["record"]["installed_ts"]
    r3 = mk.record_install("koishi-plugin-chess")
    extras = read_json(mk.ARKSTAR_PATH)["plugins"]["extra"]
    check("重复记录同包：安装记录去重（升级不新增条目）",
          len(r3.get("items") or []) == 2
          and sum(1 for e in extras
                  if (e.get("package") if isinstance(e, dict) else e)
                  == "koishi-plugin-chess") == 1, (r3.get("items"), extras))
    check("重复安装只更新记录时间（不重复写 arkstar）",
          r3["arkstar"]["changed"] is False
          and r3["record"]["installed_ts"] >= ts_first, r3["record"])
    check("arkstar.json plugins 其它键仍在",
          read_json(mk.ARKSTAR_PATH)["plugins"].get("help") is True, "")

    r4 = mk.record_install("koishi-plugin-huge")
    check("超大插件记录带 4GB 设备提示",
          r4.get("ok") is True and "体积过大" in r4.get("warning", "")
          and "1~2 个插件" in r4.get("warning", ""), r4.get("warning"))
    r5 = mk.record_install("koishi-plugin-nosize")
    check("无 installSize 的插件记录 size_mb=0",
          r5.get("ok") is True and r5["record"]["size_mb"] == 0
          and r5.get("version") == "9.9.9", r5)
    # 索引里没有的包：显式版本 + size_bytes 透传；再次记录缺版本时保留原版本
    r6a = mk.record_install("koishi-plugin-not-in-index", "1.2.3",
                            size_bytes=1048576)
    r6b = mk.record_install("koishi-plugin-not-in-index")
    check("显式 size_bytes 透传 / 缺版本时保留已有记录版本",
          r6a.get("ok") is True and r6a["record"]["size_mb"] == 1.0
          and r6b.get("ok") is True and r6b.get("version") == "1.2.3", r6b)
    mk.record_uninstall("koishi-plugin-not-in-index")
    check("缺 pkg -> bad_request", mk.record_install("").get("code")
          == "bad_request")
    check("非法包名 -> bad_pkg", mk.record_install("Bad Name").get("code")
          == "bad_pkg")
    check("路径穿越包名 -> bad_pkg", mk.record_install("../evil").get("code")
          == "bad_pkg")

    # 损坏的 arkstar.json：不写坏配置
    with open(mk.ARKSTAR_PATH, "w", encoding="utf-8") as f:
        f.write("{bad json")
    record_before = read_json(mk.RECORD_PATH)
    bad = mk.record_install("koishi-plugin-demo01")
    check("arkstar.json 损坏 -> ok=false/code=bad_arkstar",
          bad.get("ok") is False and bad.get("code") == "bad_arkstar", bad)
    with open(mk.ARKSTAR_PATH, "r", encoding="utf-8") as f:
        raw_after = f.read()
    check("arkstar.json 损坏时原文件不被覆盖 / 记录不写",
          raw_after == "{bad json"
          and read_json(mk.RECORD_PATH) == record_before, raw_after)

    # arkstar.json 不存在：创建并写 canonical extra
    os.remove(mk.ARKSTAR_PATH)
    r6 = mk.record_install("koishi-plugin-demo02")
    check("arkstar.json 缺失时自动创建",
          r6.get("ok") is True
          and read_json(mk.ARKSTAR_PATH) == {
              "plugins": {"extra": [{"package": "koishi-plugin-demo02",
                                     "config": {}}]}},
          read_json(mk.ARKSTAR_PATH))
    mu = mk.record_uninstall("koishi-plugin-demo02")
    check("卸载后从记录与 arkstar.json 同步移除",
          mu.get("ok") is True and mu.get("removed") is True
          and read_json(mk.ARKSTAR_PATH)["plugins"]["extra"] == [], mu)

    # 重新写一份完整 arkstar 供卸载保留测试
    write_json(mk.ARKSTAR_PATH, ARKSTAR_INIT)
    mk.record_install("@koishijs/plugin-console", "5.30.11")
    mu = mk.record_uninstall("koishi-plugin-weather")
    ark = read_json(mk.ARKSTAR_PATH)
    check("record_uninstall 删除 dict 形式 extra 项",
          mu.get("ok") is True and mu.get("removed") is True
          and all(
              (e.get("package") if isinstance(e, dict) else e)
              != "koishi-plugin-weather"
              for e in ark["plugins"]["extra"]), ark["plugins"]["extra"])
    check("record_uninstall 保留其它 arkstar 键与 extra 项",
          ark["plugins"].get("help") is True and ark.get("port") == 6186
          and ark["plugins"]["extra"][0]
          == {"package": "koishi-plugin-manual", "config": {"foo": 1}}
          and ark["plugins"]["extra"][1] == "koishi-plugin-string-form",
          ark)
    mu2 = mk.record_uninstall("koishi-plugin-weather")
    check("重复卸载幂等（removed=false）",
          mu2.get("ok") is True and mu2.get("removed") is False, mu2)
    # string 形式也删
    ark = read_json(mk.ARKSTAR_PATH)
    ark["plugins"]["extra"].append("koishi-plugin-nosize")
    write_json(mk.ARKSTAR_PATH, ark)
    mu3 = mk.record_uninstall("koishi-plugin-nosize")
    check("record_uninstall 兼容删除 string 形式 extra 项",
          mu3.get("ok") is True
          and "koishi-plugin-nosize"
          not in read_json(mk.ARKSTAR_PATH)["plugins"]["extra"], mu3)
    check("卸载非法包名 -> bad_pkg",
          mk.record_uninstall("Bad Name").get("code") == "bad_pkg")
    check("卸载缺 pkg -> bad_request",
          mk.record_uninstall("").get("code") == "bad_request")
    os.remove(mk.ARKSTAR_PATH)
    mu4 = mk.record_uninstall("koishi-plugin-chess")
    check("arkstar.json 缺失时卸载：ok 且不创建文件",
          mu4.get("ok") is True and mu4.get("removed") is True
          and not os.path.isfile(mk.ARKSTAR_PATH), mu4)

    # =================================================================
    # 六、installed()
    # =================================================================
    print("=" * 72)
    print("[installed]")
    # 前面的卸载测试把 weather/chess 从记录里删了，这里补回来做“已装列表”验证
    mk.record_install("koishi-plugin-weather", "2.1.0")
    mk.record_install("koishi-plugin-chess")
    # ext/node_modules 里造包（weather 的 package.json 版本故意不同）
    weather_dir = os.path.join(EXT, "koishi-plugin-weather")
    os.makedirs(weather_dir)
    write_json(os.path.join(weather_dir, "package.json"),
               {"name": "koishi-plugin-weather", "version": "9.9.9"})
    console_dir = os.path.join(EXT, "@koishijs", "plugin-console")
    os.makedirs(console_dir)
    write_json(os.path.join(console_dir, "package.json"),
               {"name": "@koishijs/plugin-console", "version": "5.30.11"})

    d = mk.installed()
    check("installed ok=true / available=true",
          d.get("ok") is True and d.get("available") is True, d)
    by = {it["pkg"]: it for it in (d.get("items") or [])}
    check("installed 列出记录条目（weather/chess/huge/console）",
          set(by) == {"koishi-plugin-weather", "koishi-plugin-chess",
                      "koishi-plugin-huge", "@koishijs/plugin-console"}, by)
    check("installed 条目含 pkg/version/installed_at/size_mb/on_disk",
          {"pkg", "version", "installed_at", "size_mb", "on_disk"}
          <= set(by.get("koishi-plugin-weather") or {}),
          by.get("koishi-plugin-weather"))
    check("版本以安装记录为准（不被 ext 里的 9.9.9 覆盖）",
          by["koishi-plugin-weather"]["version"] == "2.1.0",
          by["koishi-plugin-weather"])
    check("ext/node_modules 存在 -> on_disk=true",
          by["koishi-plugin-weather"]["on_disk"] is True, "")
    check("ext/node_modules 不存在 -> on_disk=false",
          by["koishi-plugin-chess"]["on_disk"] is False, "")
    check("scoped 包路径 @scope/name 检测",
          by["@koishijs/plugin-console"]["on_disk"] is True, "")
    check("size_mb 来自市场 installSize",
          by["koishi-plugin-weather"]["size_mb"] == 1.18
          and by["koishi-plugin-huge"]["size_mb"] == 300.0,
          by["koishi-plugin-weather"])

    bak_ext = EXT + ".bak"
    os.rename(EXT, bak_ext)
    d = mk.installed()
    on_disk_vals = [it.get("on_disk") for it in (d.get("items") or [])]
    check("ext 目录不存在 -> on_disk=null（不猜路径）",
          d.get("on_disk_checked") is False
          and all(v is None for v in on_disk_vals)
          and d.get("warning"), (d.get("on_disk_checked"), on_disk_vals))
    os.rename(bak_ext, EXT)

    os.remove(mk.RECORD_PATH)
    d = mk.installed()
    check("无安装记录 -> 仍列出磁盘上存在的包（v1.1 语义）",
          d.get("ok") is True and d.get("available") is True
          and {it["pkg"] for it in (d.get("items") or [])}
          == {"koishi-plugin-weather", "@koishijs/plugin-console"},
          d)

    # =================================================================
    # 七、webui HTTP 接口
    # =================================================================
    print("=" * 72)
    print("[webui /api/market/koishi/*]")
    import webui  # noqa: E402 - 复用测试 HOME

    WEBUI_SERVER = webui.ThreadedHTTPServer(("127.0.0.1", 0), webui.Handler)
    webui_port = WEBUI_SERVER.server_address[1]
    threading.Thread(target=WEBUI_SERVER.serve_forever, daemon=True).start()
    WEBUI = "http://127.0.0.1:%d" % webui_port

    def req(path, method="GET", body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = urllib.request.Request(WEBUI + path, data=data,
                                         headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    fresh_network()
    d = req("/api/market/koishi/list?" + urllib.parse.urlencode(
        {"q": "天气"}))
    check("GET list q=天气 -> ok/total=1/install_size/blocked",
          d.get("ok") is True and d.get("total") == 1
          and d["items"][0]["name"] == "koishi-plugin-weather"
          and d["items"][0]["install_size"] == 1234567
          and d["items"][0]["blocked"] is False
          and isinstance(d.get("cached"), bool), d)
    d = req("/api/market/koishi/list?page=2&page_size=10")
    check("GET list 分页 -> total=41/items=10/page=2",
          d.get("ok") is True and d.get("total") == COUNT
          and len(d.get("items") or []) == 10 and d.get("page") == 2, d)
    d = req("/api/market/koishi/list?" + urllib.parse.urlencode(
        {"q": "huge"}))
    check("GET list 大插件 blocked=true/reason",
          d["items"][0]["blocked"] is True
          and d["items"][0]["reason"] == mk.BLOCK_REASON, d)
    d = req("/api/market/koishi/status")
    check("GET status -> index_count/cached/fetched_at",
          d.get("ok") is True and d.get("index_count") == COUNT
          and d.get("cached") is True and d.get("fetched_at", 0) > 0,
          d)
    d = req("/api/market/koishi/installed")
    check("GET installed（无记录）-> 仍返回磁盘上存在的包",
          d.get("ok") is True
          and {it["pkg"] for it in (d.get("items") or [])}
          == {"koishi-plugin-weather", "@koishijs/plugin-console"}, d)

    d = req("/api/market/koishi/record", "POST",
            {"pkg": "koishi-plugin-weather", "version": "2.1.0",
             "action": "install"})
    check("POST record install -> ok/action=install/record",
          d.get("ok") is True and d.get("action") == "install"
          and d.get("record", {}).get("pkg")
          == "koishi-plugin-weather", d)
    d = req("/api/market/koishi/installed")
    by2 = {it["pkg"]: it for it in (d.get("items") or [])}
    check("GET installed 反映记录（含 size_mb/installed_at）",
          d.get("ok") is True and "koishi-plugin-weather" in by2
          and by2["koishi-plugin-weather"]["size_mb"] == 1.18
          and by2["koishi-plugin-weather"]["installed_at"].endswith("Z"), d)
    req("/api/market/koishi/record", "POST",
        {"pkg": "@koishijs/plugin-console", "version": "5.30.11"})
    d = req("/api/market/koishi/record", "POST",
            {"pkg": "@koishijs/plugin-console", "action": "uninstall"})
    check("POST record uninstall -> ok/removed",
          d.get("ok") is True and d.get("removed") is True, d)
    d = req("/api/market/koishi/installed")
    after = [it["pkg"] for it in (d.get("items") or [])]
    check("卸载后 installed 记录不再包含该包（磁盘遗留仍会列出）",
          "koishi-plugin-weather" in after, d)
    d = req("/api/market/koishi/status")
    check("GET status record_count 反映安装记录",
          d.get("ok") is True and d.get("record_count") == 1, d)
    d = req("/api/market/koishi/record", "POST",
            {"pkg": "koishi-plugin-weather", "action": "bogus"})
    check("POST record 非法 action -> ok=false/bad_request",
          d.get("ok") is False and d.get("code") == "bad_request", d)
    d = req("/api/market/koishi/record", "POST", {"action": "install"})
    check("POST record 缺 pkg -> ok=false/bad_request",
          d.get("ok") is False and d.get("code") == "bad_request", d)
    d = req("/api/market/koishi/record", "POST",
            {"pkg": "Bad Name", "action": "install"})
    check("POST record 非法包名 -> ok=false/bad_pkg",
          d.get("ok") is False and d.get("code") == "bad_pkg", d)
    d = req("/api/market/koishi/list?" + urllib.parse.urlencode(
        {"q": "no-such-plugin-xyz"}))
    check("GET list 无命中 -> ok/total=0/items=[]",
          d.get("ok") is True and d.get("total") == 0
          and d.get("items") == [], d)

finally:
    if WEBUI_SERVER is not None:
        WEBUI_SERVER.shutdown()
        WEBUI_SERVER.server_close()
    SERVER.shutdown()
    SERVER.server_close()
    shutil.rmtree(TMP, ignore_errors=True)

print("\n" + "=" * 60)
print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
