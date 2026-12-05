#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""market_astrbot.py + webui /api/market/astrbot/* 自测（本机 mock，不需要真 AstrBot）。

用法：
    python -X utf8 tools\\test_market_astrbot.py

覆盖：
  · 路径/默认值：缓存 files/aibot/market_astrbot.json、AstrBot data 目录、.state.json 端口
  · installed()：假 AstrBot data/plugins + metadata.yaml/yml 解析、缺目录降级
  · jwt()：纯标准库 HS256，mock 用同一 secret 验签；jwt_secret 缺失/未安装结构化错误
  · fetch_index/search：索引解析、TTL 缓存、force 刷新、磁盘缓存复用、分页、模糊匹配
  · 市场失败：超时 / HTTP 500 / 非 JSON / 失败回退旧缓存 / 无缓存结构化错误
  · install()：请求 body 字段与调研文档一致、Bearer JWT 可验签、ignore_version_check
    透传、ok/warning/error 三种返回、缺仓库地址、市场 id 找不到、AstrBot 未启动、
    鉴权失败、安装超时、JWT secret 缺失
  · uninstall()：DELETE 路径/query/鉴权、ok/error、AstrBot 未启动
  · webui 5 个 HTTP 接口（list/installed/detail/install/uninstall）
"""

import hashlib
import hmac
import base64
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
# 临时 HOME + 假 AstrBot 数据目录
# =====================================================================
TMP = tempfile.mkdtemp(prefix="arkstar_market_test_")
HOME = os.path.join(TMP, "home")
DATA = os.path.join(HOME, "frameworks", "astrbot", "data")
PLUGINS = os.path.join(DATA, "plugins")
CMD_CFG = os.path.join(DATA, "cmd_config.json")
os.makedirs(PLUGINS)
os.makedirs(os.path.join(PLUGINS, "__pycache__"))  # 必须被跳过

HELLO_DIR = os.path.join(PLUGINS, "hello_world")
os.makedirs(HELLO_DIR)
with open(os.path.join(HELLO_DIR, "metadata.yaml"), "w", encoding="utf-8") as f:
    f.write(
        "name: hello_world\n"
        "display_name: 你好世界\n"
        "author: alice\n"
        'version: "1.2.3"\n'
        "desc: |\n"
        "  示例插件\n"
        "  第二行\n"
        "repo: https://github.com/alice/astrbot_plugin_hello_world\n"
        'astrbot_version: ">=4.0.0"\n')

SILENT_DIR = os.path.join(PLUGINS, "silent_one")
os.makedirs(SILENT_DIR)
with open(os.path.join(SILENT_DIR, "metadata.yml"), "w", encoding="utf-8") as f:
    f.write("name: silent_one\nauthor: bob\nversion: 0.1.0\n"
            "desc: 无 display_name 的插件\n")
with open(os.path.join(PLUGINS, "README.txt"), "w", encoding="utf-8") as f:
    f.write("not a plugin dir")

SECRET = "test_secret_0123456789abcdef"


def write_cmd_config(obj):
    with open(CMD_CFG, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


write_cmd_config({"dashboard": {"username": "astrbot", "jwt_secret": SECRET}})

os.environ["BOTAGENT_HOME_ROOT"] = HOME
for _k in ("BOTAGENT_ASTRBOT_DATA", "BOTAGENT_ASTRBOT_BASE",
           "BOTAGENT_MARKET_CACHE"):
    os.environ.pop(_k, None)
sys.path.insert(0, AIBOT)

import market_astrbot as mk  # noqa: E402

# =====================================================================
# 市场索引：37 个插件（35 个 demo + 2 个特殊）
# =====================================================================
INDEX = {
    "$meta": {"schema_version": 1, "name": "AstrBot Official Plugin Market",
              "categories": [{"id": "utility", "display_name": "实用工具"}]},
    "alice/weather": {
        "author": "alice", "name": "weather", "version": "2.1.0",
        "repo": "https://github.com/alice/astrbot_plugin_weather",
        "desc": "查询天气和湿度", "display_name": "天气预报",
        "download_url": "https://example.invalid/weather.zip",
        "tags": ["天气", "生活"], "category": "utility",
        "astrbot_version": ">=4.2.0", "updated_at": "2026-12-01T00:00:00Z",
        "stars": 12, "download_count": 3456,
    },
    "bob/minimal": {
        "name": "minimal", "author": "bob", "desc": "极简插件",
        # 故意缺 display_name / repo / download_url / stars / category
    },
}
for _i in range(35):
    INDEX["demo/plugin%02d" % _i] = {
        "name": "plugin%02d" % _i,
        "display_name": "演示插件%02d" % _i,
        "author": "demo",
        "desc": "第 %d 个演示插件" % _i,
        "version": "1.0.%d" % _i,
        "stars": _i,
        "download_count": 1000 - _i,
        "repo": "https://github.com/demo/plugin%02d" % _i,
        "download_url": "https://example.invalid/plugin%02d.zip" % _i,
        "category": "utility",
        "astrbot_version": "",
    }
INDEX_COUNT = len(INDEX) - 1  # 去掉 $meta

MOCK = {
    "market_calls": 0,
    "market_mode": "ok",
    "install_calls": 0,
    "install_body": None,
    "install_auth": "",
    "install_auth_ok": False,
    "install_payload": None,
    "install_reply": {"status": "ok", "message": "安装成功。",
                      "data": {"name": "weather",
                               "repo": "https://github.com/alice/astrbot_plugin_weather",
                               "readme": "R" * 4000}},
    "install_slow": False,
    "force_401": False,
    "uninstall": None,
    "uninstall_reply": {"status": "ok", "message": "卸载成功", "data": {}},
}


def _b64url_decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def verify_jwt(token, secret):
    """mock 侧独立验签：header {"alg":"HS256","typ":"JWT"} + HMAC-SHA256 + exp。"""
    try:
        head_b64, payload_b64, sig_b64 = token.split(".")
        expected = hmac.new(secret.encode("utf-8"),
                            (head_b64 + "." + payload_b64).encode("ascii"),
                            hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64url_decode(sig_b64)):
            return None
        header = json.loads(_b64url_decode(head_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if header.get("alg") != "HS256" or header.get("typ") != "JWT":
            return None
        username = payload.get("username")
        if not isinstance(username, str) or not username.strip():
            return None
        if int(payload.get("exp") or 0) <= time.time():
            return None
        return payload
    except Exception:
        return None


class MockHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):  # noqa: A003 - 安静
        pass

    def _send_json(self, obj, status=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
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

    def _bearer_payload(self):
        auth = self.headers.get("Authorization") or ""
        token = auth[7:].strip() if auth.startswith("Bearer ") else ""
        MOCK["install_auth"] = token
        payload = verify_jwt(token, SECRET) if token else None
        MOCK["install_auth_ok"] = payload is not None
        MOCK["install_payload"] = payload
        return payload

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/astrbot/plugins":
            MOCK["market_calls"] += 1
            mode = MOCK["market_mode"]
            if mode == "slow":
                time.sleep(0.8)
                self._send_json(INDEX)
            elif mode == "500":
                self._send_json({"error": "boom"}, status=500)
            elif mode == "badjson":
                self._send_raw(b"<html>not json</html>")
            else:
                self._send_json(INDEX)
            return
        self._send_json({"error": "not found"}, status=404)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path != "/api/v1/plugins/install/github":
            self._send_json({"error": "not found"}, status=404)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        raw = self.rfile.read(n) if n > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body = {}
        MOCK["install_calls"] += 1
        MOCK["install_body"] = body
        payload = self._bearer_payload()
        if MOCK["force_401"] or payload is None:
            self._send_json({"status": "error", "message": "Invalid token"},
                            status=401)
            return
        if MOCK["install_slow"]:
            time.sleep(0.8)
        self._send_json(MOCK["install_reply"])

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/v1/plugins/by-id":
            self._send_json({"error": "not found"}, status=404)
            return
        payload = self._bearer_payload()
        MOCK["uninstall"] = {
            "path": parsed.path,
            "query": urllib.parse.parse_qs(parsed.query,
                                           keep_blank_values=True),
            "auth_ok": payload is not None,
        }
        if MOCK["force_401"] or payload is None:
            self._send_json({"status": "error", "message": "Invalid token"},
                            status=401)
            return
        self._send_json(MOCK["uninstall_reply"])


SERVER = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
BASE = "http://127.0.0.1:%d" % SERVER.server_address[1]
threading.Thread(target=SERVER.serve_forever, daemon=True).start()

WEBUI_SERVER = None

try:
    # =================================================================
    # 一、路径 / 默认值
    # =================================================================
    print("=" * 72)
    print("[路径/默认值]")
    check("APP_DIR 跟随 BOTAGENT_HOME_ROOT",
          mk.APP_DIR == os.path.realpath(os.path.join(HOME, "aibot")), mk.APP_DIR)
    check("索引缓存 = files/aibot/market_astrbot.json",
          os.path.normcase(mk.CACHE_PATH) == os.path.normcase(
              os.path.join(HOME, "aibot", "market_astrbot.json")), mk.CACHE_PATH)
    check("AstrBot 数据目录 = files/frameworks/astrbot/data",
          os.path.normcase(mk.ASTRBOT_DATA_DIR) == os.path.normcase(
              os.path.realpath(DATA)), mk.ASTRBOT_DATA_DIR)
    check("市场源 = api.soulter.top",
          mk.MARKET_URL == "https://api.soulter.top/astrbot/plugins"
          and mk.REGISTRY_URL == "https://api.soulter.top/astrbot/plugins",
          (mk.MARKET_URL, mk.REGISTRY_URL))
    check("默认面板 6185 / 超时 20s / 缓存 30 分钟",
          mk.ASTRBOT_BASE == "http://127.0.0.1:6185"
          and mk.CACHE_TTL == 30 * 60 and mk.MARKET_TIMEOUT == 20
          and mk.INSTALL_TIMEOUT == 180, (mk.ASTRBOT_BASE, mk.CACHE_TTL))
    # .state.json 实际端口优先（框架端口冲突 +1 递推的场景）
    state_dir = os.path.join(HOME, "frameworks", "astrbot")
    state_path = os.path.join(state_dir, ".state.json")
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump({"pid": 123, "ports": {"webui": 6199}}, f)
    check(".state.json 端口优先",
          mk._detect_astrbot_base() == "http://127.0.0.1:6199",
          mk._detect_astrbot_base())
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump({"port": 6201}, f)
    check(".state.json 顶层 port 优先",
          mk._detect_astrbot_base() == "http://127.0.0.1:6201",
          mk._detect_astrbot_base())
    os.remove(state_path)
    # 后续测试统一指向 mock
    mk.MARKET_URL = BASE + "/astrbot/plugins"
    mk.ASTRBOT_BASE = BASE

    # =================================================================
    # 二、installed()
    # =================================================================
    print("=" * 72)
    print("[installed]")
    d = mk.installed()
    items = {it["plugin_id"]: it for it in (d.get("items") or [])}
    check("installed ok=true / available=true",
          d.get("ok") is True and d.get("available") is True, d)
    check("installed 列出 2 个插件（跳过 __pycache__/文件）",
          len(items) == 2 and set(items) == {"hello_world", "silent_one"}, items)
    hello = items.get("hello_world") or {}
    check("installed 解析 metadata.yaml（name/display_name/author/version）",
          hello.get("name") == "hello_world"
          and hello.get("display_name") == "你好世界"
          and hello.get("author") == "alice"
          and hello.get("version") == "1.2.3", hello)
    check("installed 解析 metadata.yaml 多行 desc",
          hello.get("desc") == "示例插件\n第二行", hello.get("desc"))
    check("installed 解析 metadata.yml 且 display_name 回退 name",
          (items.get("silent_one") or {}).get("display_name") == "silent_one",
          items.get("silent_one"))
    _old_data = mk.ASTRBOT_DATA_DIR
    mk.ASTRBOT_DATA_DIR = os.path.join(TMP, "no_such_data")
    d = mk.installed()
    check("AstrBot 数据目录缺失 -> ok=true/available=false/items=[]",
          d.get("ok") is True and d.get("available") is False
          and d.get("items") == [] and d.get("warning"), d)
    mk.ASTRBOT_DATA_DIR = _old_data

    # =================================================================
    # 三、jwt()
    # =================================================================
    print("=" * 72)
    print("[jwt]")
    now = int(time.time())
    jt = mk.jwt()
    check("jwt ok=true 且带 token", jt.get("ok") is True and jt.get("token"), jt)
    payload = verify_jwt(jt.get("token") or "", SECRET)
    check("jwt 用 cmd_config 的 secret 验签通过（mock 独立验签）",
          payload is not None, payload)
    check("jwt payload.username = dashboard.username",
          (payload or {}).get("username") == "astrbot", payload)
    check("jwt exp = now+3600",
          now + 3500 <= int((payload or {}).get("exp") or 0) <= now + 3700,
          (payload or {}).get("exp"))
    _head = json.loads(_b64url_decode((jt.get("token") or "").split(".")[0]))
    check('jwt header = {"alg":"HS256","typ":"JWT"}',
          _head == {"alg": "HS256", "typ": "JWT"}, _head)

    write_cmd_config({"dashboard": {"jwt_secret": SECRET}})  # 无 username
    jt = mk.jwt()
    check("dashboard.username 缺失 -> 回退 arkstar",
          jt.get("ok") is True and jt.get("username") == "arkstar", jt)
    write_cmd_config({"dashboard": {"username": "astrbot", "jwt_secret": ""}})
    jt = mk.jwt()
    check("jwt_secret 为空 -> ok=false/code=no_secret",
          jt.get("ok") is False and jt.get("code") == "no_secret"
          and "jwt_secret" in jt.get("error", ""), jt)
    os.remove(CMD_CFG)
    jt = mk.jwt()
    check("cmd_config.json 缺失 -> ok=false/code=not_installed",
          jt.get("ok") is False and jt.get("code") == "not_installed", jt)
    with open(CMD_CFG, "w", encoding="utf-8") as f:
        f.write("{bad json")
    jt = mk.jwt()
    check("cmd_config.json 坏 JSON -> ok=false/code=bad_config",
          jt.get("ok") is False and jt.get("code") == "bad_config", jt)
    write_cmd_config({"dashboard": {"username": "astrbot", "jwt_secret": SECRET}})

    # =================================================================
    # 四、fetch_index：缓存 / force / 磁盘复用
    # =================================================================
    print("=" * 72)
    print("[fetch_index 缓存]")
    mk.reset_cache(remove_disk=True)
    d = mk.fetch_index()
    check("首次联网 ok=true / cached=false",
          d.get("ok") is True and d.get("cached") is False, d)
    check("索引条目数正确（跳过 $meta）",
          d.get("count") == INDEX_COUNT, (d.get("count"), INDEX_COUNT))
    check("市场请求次数 = 1", MOCK["market_calls"] == 1, MOCK["market_calls"])
    first_items = d.get("items") or []
    first = first_items[0]
    check("归一化字段：market_id/name/display_name/version/stars/download_count",
          first.get("market_id") == "alice/weather"
          and first.get("name") == "weather"
          and first.get("display_name") == "天气预报"
          and first.get("version") == "2.1.0"
          and first.get("stars") == 12
          and first.get("download_count") == 3456, first)
    check("缺省字段兜底（display_name 回退 name / 数值 0 / 空串）",
          any(it["market_id"] == "bob/minimal"
              and it["display_name"] == "minimal"
              and it["stars"] == 0 and it["repo"] == ""
              for it in first_items),
          [it for it in first_items if it["market_id"] == "bob/minimal"])
    d2 = mk.fetch_index()
    check("TTL 内第二次 cached=true 且复用同一解析结果",
          d2.get("cached") is True and d2.get("items") is first_items
          and MOCK["market_calls"] == 1,
          (d2.get("cached"), MOCK["market_calls"]))
    check("磁盘缓存已写入 files/aibot/market_astrbot.json",
          os.path.isfile(mk.CACHE_PATH), mk.CACHE_PATH)
    with open(mk.CACHE_PATH, "r", encoding="utf-8") as f:
        disk = json.load(f)
    check("磁盘缓存结构 version/items/fetched_at",
          disk.get("version") == 1 and len(disk.get("items") or []) == INDEX_COUNT
          and disk.get("fetched_at", 0) > 0, list(disk)[:6])
    mk.reset_cache(remove_disk=False)  # 只清内存，模拟宿主重启
    d3 = mk.fetch_index()
    check("重启后从磁盘缓存恢复（不再联网）",
          d3.get("cached") is True and MOCK["market_calls"] == 1,
          (d3.get("cached"), MOCK["market_calls"]))
    d4 = mk.fetch_index(force=True)
    check("force=true 仍受 60s 合规限速约束（短间隔内复用缓存）",
          d4.get("cached") is True and MOCK["market_calls"] == 1,
          (d4.get("cached"), MOCK["market_calls"]))
    # 模拟限速窗口已过，再 force 应真正联网
    try:
        mk._LAST_ATTEMPT[0] = 0.0
    except Exception:
        pass
    d5 = mk.fetch_index(force=True)
    check("限速窗口过后 force=true 重新联网",
          d5.get("cached") is False and MOCK["market_calls"] == 2,
          (d5.get("cached"), MOCK["market_calls"]))

    # =================================================================
    # 五、search / detail
    # =================================================================
    print("=" * 72)
    print("[search/detail]")
    s = mk.search("")
    check("空关键词 total=全部 / 默认 page_size=30",
          s.get("ok") is True and s.get("total") == INDEX_COUNT
          and s.get("page_size") == 30 and len(s.get("items") or []) == 30, s)
    check("列表只回 12 个精简字段",
          set((s.get("items") or [{}])[0]) == set(mk.COMPACT_FIELDS),
          sorted((s.get("items") or [{}])[0]))
    check("列表 cached 标志透传", isinstance(s.get("cached"), bool), s.get("cached"))
    s2 = mk.search("", page=2)
    check("第 2 页 7 条", len(s2.get("items") or []) == INDEX_COUNT - 30
          and s2.get("total") == INDEX_COUNT, s2.get("items"))
    s = mk.search("plugin", page=2, page_size=10)
    check("关键词 name 匹配 + 分页",
          s.get("total") == 35 and len(s.get("items") or []) == 10
          and s["items"][0]["market_id"] == "demo/plugin10", s.get("items"))
    s = mk.search("天气")
    check("关键词 display_name/desc 匹配",
          s.get("total") == 1
          and s["items"][0]["market_id"] == "alice/weather", s.get("items"))
    check("关键词 author 匹配", mk.search("alice").get("total") == 1)
    check("关键词 desc 匹配", mk.search("湿度").get("total") == 1)
    check("无命中 total=0/items=[]",
          mk.search("不存在的关键词").get("total") == 0
          and mk.search("不存在的关键词").get("items") == [])
    s = mk.search("", page=0, page_size=999)
    check("page_size 上限 100 / page 下限 1",
          s.get("page") == 1 and s.get("page_size") == 100
          and len(s.get("items") or []) == INDEX_COUNT, s.get("page_size"))
    dd = mk.detail("alice/weather")
    check("detail ok=true 且带 tags/updated_at",
          dd.get("ok") is True and dd["item"]["name"] == "weather"
          and dd["item"]["tags"] == ["天气", "生活"]
          and dd["item"]["updated_at"].startswith("2026-12-01"), dd.get("item"))
    dd = mk.detail("no/such")
    check("detail 未知 id -> ok=false/code=not_found",
          dd.get("ok") is False and dd.get("code") == "not_found", dd)
    check("detail 缺 market_id -> bad_request",
          mk.detail("").get("code") == "bad_request")

    # =================================================================
    # 六、市场失败：超时 / 500 / 非 JSON / 回退缓存 / 无缓存错误
    # =================================================================
    print("=" * 72)
    print("[市场失败]")
    mk.MARKET_TIMEOUT = 0.4
    MOCK["market_mode"] = "slow"
    mk.reset_cache(remove_disk=False)  # 保留磁盘缓存做回退
    d = mk.fetch_index(force=True)
    check("市场超时 -> 回退旧缓存 ok=true/stale=true",
          d.get("ok") is True and d.get("stale") is True
          and d.get("cached") is True and "缓存" in d.get("warning", ""), d)
    mk.reset_cache(remove_disk=True)
    d = mk.fetch_index(force=True)
    check("市场超时且无缓存 -> ok=false/code=timeout",
          d.get("ok") is False and d.get("code") == "timeout"
          and "超时" in d.get("error", ""), d)
    check("市场不可用时 search 也返回结构化错误",
          mk.search("").get("ok") is False
          and mk.search("").get("total") == 0
          and mk.search("").get("items") == [], mk.search(""))
    mk.MARKET_URL = BASE + "/astrbot/plugins"
    MOCK["market_mode"] = "500"
    d = mk.fetch_index(force=True)
    check("市场 HTTP 500 -> ok=false/code=http_error",
          d.get("ok") is False and d.get("code") == "http_error", d)
    MOCK["market_mode"] = "badjson"
    d = mk.fetch_index(force=True)
    check("市场返回非 JSON -> ok=false/code=bad_response",
          d.get("ok") is False and d.get("code") == "bad_response", d)
    MOCK["market_mode"] = "ok"
    mk.MARKET_TIMEOUT = 20
    d = mk.fetch_index(force=True)
    check("恢复后重新联网成功", d.get("ok") is True and d.get("cached") is False, d)

    # =================================================================
    # 七、install()
    # =================================================================
    print("=" * 72)
    print("[install]")
    MOCK["install_reply"] = {
        "status": "ok", "message": "安装成功。",
        "data": {"name": "weather",
                 "repo": "https://github.com/alice/astrbot_plugin_weather",
                 "readme": "R" * 4000}}
    d = mk.install("alice/weather")
    check("install ok=true/status=ok/message",
          d.get("ok") is True and d.get("status") == "ok"
          and d.get("message") == "安装成功。", d)
    check("install data 不带巨大 readme",
          "readme" not in (d.get("data") or {})
          and d["data"].get("name") == "weather", d.get("data"))
    body = MOCK["install_body"] or {}
    check("安装请求 body 字段与调研文档一致",
          set(body) == {"url", "download_url", "install_method",
                        "market_plugin_id", "registry_url",
                        "ignore_version_check"}, sorted(body))
    check("body.url=repo / body.download_url=市场 download_url",
          body.get("url") == "https://github.com/alice/astrbot_plugin_weather"
          and body.get("download_url") == "https://example.invalid/weather.zip",
          body)
    check('body.install_method="market" / market_plugin_id 正确',
          body.get("install_method") == "market"
          and body.get("market_plugin_id") == "alice/weather", body)
    check("body.registry_url 为官方市场源",
          body.get("registry_url") == "https://api.soulter.top/astrbot/plugins",
          body.get("registry_url"))
    check("默认 ignore_version_check=false",
          body.get("ignore_version_check") is False, body)
    check("安装带 Authorization: Bearer <JWT> 且 mock 验签通过",
          MOCK["install_auth_ok"] is True
          and MOCK["install_auth"].count(".") == 2, MOCK["install_auth"][:40])
    check("安装 JWT payload.username=dashboard.username",
          (MOCK["install_payload"] or {}).get("username") == "astrbot",
          MOCK["install_payload"])
    d = mk.install("alice/weather", True)
    check("ignore_version_check=true 透传",
          d.get("ok") is True
          and (MOCK["install_body"] or {}).get("ignore_version_check") is True,
          MOCK["install_body"])
    d = mk.install("alice/weather", "true")
    check("ignore_version_check 字符串 true 也识别为 True",
          (MOCK["install_body"] or {}).get("ignore_version_check") is True,
          MOCK["install_body"])
    MOCK["install_reply"] = {
        "status": "warning", "message": "当前 AstrBot 版本不满足插件要求",
        "data": {"warning_type": "astrbot_version_unsupported",
                 "can_ignore": True}}
    d = mk.install("alice/weather")
    check("版本不兼容 -> ok=true/status=warning/can_ignore=true",
          d.get("ok") is True and d.get("status") == "warning"
          and d.get("warning_type") == "astrbot_version_unsupported"
          and d.get("can_ignore") is True, d)
    MOCK["install_reply"] = {
        "status": "error", "message": "插件源中未找到该插件，无法安装。",
        "data": {}}
    d = mk.install("alice/weather")
    check("AstrBot 业务失败 -> ok=false/status=error/code=astrbot_error",
          d.get("ok") is False and d.get("status") == "error"
          and d.get("code") == "astrbot_error"
          and "未找到该插件" in d.get("error", ""), d)
    calls_before = MOCK["install_calls"]
    d = mk.install("no/such")
    check("市场 id 不存在 -> ok=false/code=not_found 且不调 AstrBot",
          d.get("ok") is False and d.get("code") == "not_found"
          and MOCK["install_calls"] == calls_before, d)
    d = mk.install("bob/minimal")
    check("市场记录缺仓库地址 -> market_entry_incomplete",
          d.get("ok") is False and d.get("code") == "market_entry_incomplete", d)
    check("缺 market_id -> bad_request",
          mk.install("").get("code") == "bad_request")
    check("安装返回业务 JSON 前，market_calls 有计数（索引复用）",
          MOCK["market_calls"] >= 1, MOCK["market_calls"])

    # AstrBot 未启动：连接一个已关闭端口
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    closed_port = sock.getsockname()[1]
    sock.close()
    mk.ASTRBOT_BASE = "http://127.0.0.1:%d" % closed_port
    d = mk.install("alice/weather")
    check("AstrBot 未启动 -> ok=false/code=astrbot_not_running",
          d.get("ok") is False and d.get("code") == "astrbot_not_running"
          and "未启动" in d.get("error", ""), d)
    mk.ASTRBOT_BASE = BASE

    MOCK["force_401"] = True
    d = mk.install("alice/weather")
    check("AstrBot 401 -> ok=false/code=auth_failed",
          d.get("ok") is False and d.get("code") == "auth_failed", d)
    MOCK["force_401"] = False

    mk.INSTALL_TIMEOUT = 0.3
    MOCK["install_slow"] = True
    d = mk.install("alice/weather")
    check("安装长请求超时 -> ok=false/code=timeout",
          d.get("ok") is False and d.get("code") == "timeout", d)
    MOCK["install_slow"] = False
    mk.INSTALL_TIMEOUT = 180

    os.remove(CMD_CFG)
    calls_before = MOCK["install_calls"]
    d = mk.install("alice/weather")
    check("JWT secret 缺失时安装 -> 透传 not_installed 且不调 AstrBot",
          d.get("ok") is False and d.get("code") == "not_installed"
          and MOCK["install_calls"] == calls_before, d)
    write_cmd_config({"dashboard": {"username": "astrbot", "jwt_secret": SECRET}})

    # =================================================================
    # 八、uninstall()
    # =================================================================
    print("=" * 72)
    print("[uninstall]")
    MOCK["uninstall_reply"] = {"status": "ok", "message": "卸载成功", "data": {}}
    d = mk.uninstall("hello_world")
    check("uninstall ok=true/status=ok/message",
          d.get("ok") is True and d.get("status") == "ok"
          and d.get("message") == "卸载成功", d)
    rec = MOCK["uninstall"] or {}
    check("uninstall 走 DELETE /api/v1/plugins/by-id",
          rec.get("path") == "/api/v1/plugins/by-id", rec.get("path"))
    check("uninstall query.plugin_id 正确",
          (rec.get("query") or {}).get("plugin_id") == ["hello_world"],
          rec.get("query"))
    check("uninstall 鉴权头 JWT 验签通过", rec.get("auth_ok") is True)
    MOCK["uninstall_reply"] = {"status": "error", "message": "插件不存在。",
                               "data": {}}
    d = mk.uninstall("hello_world")
    check("卸载业务失败 -> ok=false/status=error/code=astrbot_error",
          d.get("ok") is False and d.get("status") == "error"
          and d.get("code") == "astrbot_error"
          and "插件不存在" in d.get("error", ""), d)
    check("缺 plugin_id -> bad_request",
          mk.uninstall("").get("code") == "bad_request")
    mk.ASTRBOT_BASE = "http://127.0.0.1:%d" % closed_port
    d = mk.uninstall("hello_world")
    check("AstrBot 未启动时卸载 -> astrbot_not_running",
          d.get("ok") is False and d.get("code") == "astrbot_not_running", d)
    mk.ASTRBOT_BASE = BASE

    # =================================================================
    # 九、webui HTTP 接口
    # =================================================================
    print("=" * 72)
    print("[webui /api/market/astrbot/*]")
    MOCK["install_reply"] = {"status": "ok", "message": "安装成功。",
                             "data": {"name": "weather"}}
    MOCK["uninstall_reply"] = {"status": "ok", "message": "卸载成功", "data": {}}
    import webui  # noqa: E402 - 复用测试 HOME 与已 patch 的 market_astrbot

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
        with urllib.request.urlopen(request, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    d = req("/api/market/astrbot/list?" + urllib.parse.urlencode({"q": "天气"}))
    check("GET list q=天气 -> ok/total=1/items",
          d.get("ok") is True and d.get("total") == 1
          and d["items"][0]["market_id"] == "alice/weather"
          and isinstance(d.get("cached"), bool), d)
    d = req("/api/market/astrbot/list?page=2&page_size=10")
    check("GET list 分页 -> total=37/items=10",
          d.get("ok") is True and d.get("total") == INDEX_COUNT
          and len(d.get("items") or []) == 10, (d.get("total"), len(d.get("items") or [])))
    d = req("/api/market/astrbot/installed")
    check("GET installed -> ok/items=2",
          d.get("ok") is True and len(d.get("items") or []) == 2, d)
    d = req("/api/market/astrbot/detail?" + urllib.parse.urlencode(
        {"market_id": "alice/weather"}))
    check("GET detail -> ok/item.name=weather",
          d.get("ok") is True and d["item"]["name"] == "weather", d)
    d = req("/api/market/astrbot/detail?market_id=no/such")
    check("GET detail 未知 -> ok=false", d.get("ok") is False, d)
    d = req("/api/market/astrbot/install", "POST",
            {"market_id": "alice/weather", "ignore_version_check": False})
    check("POST install -> ok=true/status=ok",
          d.get("ok") is True and d.get("status") == "ok", d)
    check("POST install 请求体透传到 AstrBot",
          (MOCK["install_body"] or {}).get("market_plugin_id") == "alice/weather",
          MOCK["install_body"])
    d = req("/api/market/astrbot/uninstall", "POST",
            {"plugin_id": "hello_world"})
    check("POST uninstall -> ok=true",
          d.get("ok") is True, d)
    check("POST uninstall 透传 plugin_id",
          ((MOCK["uninstall"] or {}).get("query") or {}).get("plugin_id")
          == ["hello_world"], MOCK["uninstall"])
    d = req("/api/market/astrbot/install", "POST", {"market_id": ""})
    check("POST install 缺 market_id -> ok=false", d.get("ok") is False, d)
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
