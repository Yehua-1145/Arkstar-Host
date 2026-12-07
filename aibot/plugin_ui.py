#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""插件自带控制台发现：AstrBot 插件 pages/views 页面 + 额外监听端口。

完全动态：每次请求扫描当前已装插件目录，无白名单/硬编码；结果缓存 20 秒，
插件目录 mtime 变化即失效。HTTP 入口：webui.py GET /api/plugin_ui。
"""

import json
import os
import re
import time
import urllib.request

import market_astrbot

FRAMEWORKS_DIR = os.path.join(os.path.dirname(market_astrbot.APP_DIR),
                              "frameworks")

# 仅宿主自己的端口固定排除；各框架端口从 state/manifest 动态收集
HOST_PORTS = {8080, 8081, 3001, 5037, 6099}
for _p in range(6195, 6200):
    HOST_PORTS.add(_p)
SCAN_BUDGET_S = 2.0
CACHE_TTL_S = 20.0
_CACHE = {"key": "", "at": 0.0, "mtime": 0.0, "data": None}

_SKIP_DIRS = {"node_modules", "__pycache__", ".git"}


def _state(framework):
    try:
        with open(os.path.join(FRAMEWORKS_DIR, framework, ".state.json"),
                  encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _manifest(framework):
    try:
        with open(os.path.join(FRAMEWORKS_DIR, framework, "manifest.json"),
                  encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _pid_alive(pid):
    try:
        return int(pid) > 0 and os.path.exists("/proc/%d" % int(pid))
    except Exception:
        return False


def _pid_cmdline(pid):
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as f:
            return f.read(2048).decode("utf-8", "replace").replace("\0", " ")
    except Exception:
        return ""


def _pid_framework(pid):
    """按 cmdline/cwd 里的 /opt/<id> 归属框架。"""
    try:
        names = [n for n in os.listdir(FRAMEWORKS_DIR)
                 if os.path.isdir(os.path.join(FRAMEWORKS_DIR, n))]
    except Exception:
        names = []
    cmd = _pid_cmdline(pid)
    for fw in names:
        if "/opt/" + fw in cmd:
            return fw
    try:
        cwd = os.readlink("/proc/%d/cwd" % int(pid))
        for fw in names:
            if "/opt/" + fw in cwd:
                return fw
    except Exception:
        pass
    for fw in names:
        if fw and fw in cmd:
            return fw
    return "unknown"


def _socket_owners(inodes, deadline):
    """socket inode -> pid；遍历 /proc/*/fd 的 socket:[inode] 链接。"""
    owners = {}
    if not inodes:
        return owners
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except Exception:
        return owners
    for pid in pids:
        if time.time() > deadline:
            break
        try:
            fds = os.listdir("/proc/%s/fd" % pid)
        except Exception:
            continue
        for fd in fds:
            try:
                link = os.readlink("/proc/%s/fd/%s" % (pid, fd))
            except Exception:
                continue
            if not link.startswith("socket:["):
                continue
            ino = link[8:-1]
            if ino in inodes and ino not in owners:
                owners[ino] = int(pid)
                if len(owners) >= len(inodes):
                    return owners
    return owners


def _known_port_map():
    out = {}
    try:
        names = os.listdir(FRAMEWORKS_DIR)
    except Exception:
        return out
    for fw in names:
        st = _state(fw)
        try:
            p = int(st.get("port") or 0)
            if p:
                out[p] = fw
        except Exception:
            pass
        for item in _manifest(fw).get("ports") or []:
            try:
                p = int(item.get("default") or 0)
                if p:
                    out.setdefault(p, fw)
            except Exception:
                pass
    return out


def _ports_scan(exclude, deadline, known_map):
    entries = []
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name, encoding="utf-8") as f:
                next(f, None)
                for line in f:
                    parts = line.split()
                    if len(parts) < 10 or parts[3] != "0A":
                        continue
                    try:
                        port = int(parts[1].rsplit(":", 1)[1], 16)
                        inode = str(parts[9])
                    except Exception:
                        continue
                    if port > 0 and port not in exclude:
                        entries.append((port, inode))
        except Exception:
            continue
    inodes = {ino for _, ino in entries if ino and ino != "0"}
    owners = _socket_owners(inodes, deadline)
    seen = set()
    out = []
    for port, inode in entries:
        if port in seen:
            continue
        seen.add(port)
        pid = owners.get(inode) or 0
        fw = known_map.get(port) or (_pid_framework(pid) if pid else "unknown")
        if port == 6379:
            if fw != "yunzai":
                continue
            out.append({"port": port, "framework": "yunzai", "pid": pid,
                        "role": "service", "hint": "Redis（框架依赖）"})
            continue
        if port in known_map:
            role = "main"
            hint = "框架主端口"
        elif fw != "unknown":
            role = "plugin"
            hint = "疑似插件/框架额外端口"
        else:
            role = "unknown"
            hint = "疑似插件/框架额外端口"
        out.append({"port": port, "framework": fw, "pid": pid,
                    "role": role, "hint": hint})
    out.sort(key=lambda x: x["port"])
    return out


def _display_names():
    names = {}
    try:
        for item in market_astrbot.installed().get("items") or []:
            d = str(item.get("dir") or item.get("plugin_id") or "")
            if d:
                names[d.lower()] = str(item.get("display_name")
                                       or item.get("name") or d)
    except Exception:
        pass
    return names


def _find_roots(plugin_path):
    """大小写不敏感查找 pages/views 目录。"""
    out = []
    try:
        for name in os.listdir(plugin_path):
            if name.lower() in ("pages", "views"):
                p = os.path.join(plugin_path, name)
                if os.path.isdir(p):
                    out.append(p)
    except Exception:
        pass
    return out


ASSET_TTL = 7 * 24 * 60 * 60


def _plugin_page_content_path(plugin, name):
    """AstrBot 插件页独立内容路径（路径 token，页面内相对资源自动继承 token）。"""
    try:
        import urllib.parse
        import framework_auth
        import market_astrbot
        cfg, _code, _err = framework_auth._astrbot_config()
        dash = cfg.get("dashboard") if isinstance(cfg, dict) else None
        if not isinstance(dash, dict):
            dash = {}
        secret = str(dash.get("jwt_secret") or "").strip()
        if not secret:
            return ""
        user = str(dash.get("username") or "").strip() or "astrbot"
        now = int(time.time())
        tok = market_astrbot.encode_hs256({
            "username": user,
            "token_type": "plugin_page_asset",
            "purpose": "page_session",
            "plugin_name": plugin,
            "page_name": name,
            "locale": "zh-CN",
            "iat": now,
            "exp": now + ASSET_TTL,
        }, secret)
        q = urllib.parse.quote
        return "/api/v1/plugins/%s/views/%s/_t/%s/" % (
            q(plugin, safe=""), q(name, safe=""), q(tok, safe=""))
    except Exception:
        return ""


def _page_entry(plugin, title, name, real_view=False):
    path = ""
    if real_view and name:
        path = _plugin_page_content_path(plugin, name)
    if not path:
        path = "/#/plugin-page/%s" % plugin
        if name:
            path += "/" + name
    return {"plugin": plugin, "title": title, "name": name, "path": path}


def _scan_plugin(path, plugin, title, pages, seen, deadline):
    for root in _find_roots(path):
        for dirpath, dirnames, filenames in os.walk(root):
            if time.time() > deadline:
                return pages
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".") and d not in _SKIP_DIRS]
            rel = os.path.relpath(dirpath, root).replace("\\", "/")
            if rel == ".":
                rel = ""
            try:
                for fn in filenames:
                    low = fn.lower()
                    if low == "index.html":
                        name = rel  # 根 index.html -> ""；子目录 -> 相对路径
                        if name in seen:
                            continue
                        seen.add(name)
                        pages.append(_page_entry(plugin, title, name))
                    elif not rel and low.endswith(".html"):
                        name = fn
                        if name in seen:
                            continue
                        seen.add(name)
                        pages.append(_page_entry(plugin, title, name))
            except Exception:
                continue
    return pages


def _astrbot_pages_api(port):
    """优先用 AstrBot /api/plugin/get（Bearer JWT）拿真实 pages 名。"""
    try:
        import framework_auth
        auth = framework_auth.get("astrbot")
        if not auth.get("ok") or not auth.get("token"):
            return None, 0
        req = urllib.request.Request(
            "http://127.0.0.1:%d/api/plugin/get" % port,
            headers={"Authorization": "Bearer " + auth["token"],
                     "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None, 0
    data = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(data, dict):
        data = data.get("plugins") or data.get("items") or []
    if not isinstance(data, list):
        return None, 0
    display = _display_names()
    pages = []
    seen = set()
    for p in data:
        if not isinstance(p, dict):
            continue
        plugin = str(p.get("name") or p.get("plugin_id") or "").strip()
        if not plugin:
            continue
        title = str(p.get("display_name") or display.get(plugin.lower())
                    or plugin)
        for page in p.get("pages") or []:
            if not isinstance(page, str) or not page.strip():
                continue
            name = page.strip().strip("/")
            key = (plugin, name)
            if key in seen:
                continue
            seen.add(key)
            pages.append(_page_entry(plugin, title, name, real_view=True))
    pages.sort(key=lambda x: (x["plugin"].lower(), x["name"].lower()))
    return pages, len(data)


def _astrbot_pages_fs(deadline):
    """目录回退：只取 pages/views 第一层目录名或第一层 .html。"""
    pages = []
    seen = set()
    plugins_dir = os.path.join(FRAMEWORKS_DIR, "astrbot", "data", "plugins")
    display = _display_names()
    plugin_count = 0
    try:
        names = sorted(os.listdir(plugins_dir), key=lambda s: s.lower())
    except Exception:
        names = []
    for name in names:
        if name.startswith(".") or name in _SKIP_DIRS:
            continue
        path = os.path.join(plugins_dir, name)
        if not os.path.isdir(path):
            continue
        plugin_count += 1
        title = display.get(name.lower(), name)
        try:
            for root in _find_roots(path):
                for entry in sorted(os.listdir(root), key=lambda s: s.lower()):
                    if entry.startswith(".") or entry in _SKIP_DIRS:
                        continue
                    full = os.path.join(root, entry)
                    if time.time() > deadline:
                        return pages, plugin_count
                    page_name = None
                    if os.path.isdir(full):
                        # 第一层目录里任意层有 index.html 即可
                        for _dp, _dn, fns in os.walk(full):
                            if any(fn.lower() == "index.html" for fn in fns):
                                page_name = entry
                                break
                    elif entry.lower().endswith(".html"):
                        page_name = "" if entry.lower() == "index.html" else entry
                    if page_name is None:
                        continue
                    key = (name, page_name)
                    if key in seen:
                        continue
                    seen.add(key)
                    pages.append(_page_entry(name, title, page_name))
        except Exception:
            continue
    pages.sort(key=lambda p: (p["plugin"].lower(), p["name"].lower()))
    return pages, plugin_count


def _astrbot_pages(deadline, port):
    if port > 0:
        pages, count = _astrbot_pages_api(port)
        if pages is not None:
            return pages, count
    return _astrbot_pages_fs(deadline)


def _cache_mtime():
    plugins_dir = os.path.join(FRAMEWORKS_DIR, "astrbot", "data", "plugins")
    try:
        return os.path.getmtime(plugins_dir) if os.path.isdir(plugins_dir) else 0.0
    except Exception:
        return 0.0


def _port_claimants():
    """port -> set(framework)，来自所有框架 state/manifest。"""
    out = {}
    try:
        names = os.listdir(FRAMEWORKS_DIR)
    except Exception:
        return out
    for fw in names:
        st = _state(fw)
        ports = []
        try:
            p = int(st.get("port") or 0)
            if p:
                ports.append(p)
        except Exception:
            pass
        for item in _manifest(fw).get("ports") or []:
            try:
                p = int(item.get("default") or 0)
                if p:
                    ports.append(p)
            except Exception:
                pass
        for p in ports:
            out.setdefault(p, set()).add(fw)
    return out


_LAST_TITLE = ""


def _probe_root(port):
    """返回 (panel, note)；根路径 HTML（非 JSON）才算面板。"""
    import urllib.request
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/" % port,
                                     headers={"User-Agent": "arkstar"})
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            code = getattr(resp, "status", 200) or 200
            ctype = (resp.headers.get("Content-Type") or "").lower()
            server = (resp.headers.get("Server") or "").lower()
            raw = resp.read(65536)
    except Exception as exc:
        return False, "根路径不可达：%s" % str(exc)[:120]
    if code < 200 or code >= 400:
        return False, "根路径 HTTP %s" % code
    if "json" in ctype:
        return False, "根路径是 JSON（无面板）"
    if "github" in server:
        return False, "根路径是 GitHub 页面（无管理面板）"
    body = raw.decode("utf-8", "replace").lstrip().lower()
    if body.startswith("{") or body.startswith("["):
        return False, "根路径是 JSON（无面板）"
    if "<html" not in body and "<!doctype" not in body:
        return False, "根路径不是 HTML（无面板）"
    # 只按 <title> 判断 GitHub 占位页，避免正文提到 astrbot 误判
    mt = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    title = mt.group(1).strip() if mt else ""
    global _LAST_TITLE
    _LAST_TITLE = title
    if "github" in title:
        return False, "根路径是 GitHub 页面（无管理面板）"
    return True, ""


_PANEL_CACHE = {"key": "", "at": 0.0, "data": None}


def panel(framework, refresh=False):
    """面板探测：state.port 是否 LISTEN + 根路径 HTML；缓存 10s，refresh=1 跳过。"""
    fw = str(framework or "").strip().lower()
    if not fw or not fw.replace("-", "").replace("_", "").replace(".", "").isalnum():
        return {"ok": False, "error": "非法 framework"}
    now = time.time()
    if (not refresh and _PANEL_CACHE.get("data") is not None
            and _PANEL_CACHE.get("key") == fw
            and now - _PANEL_CACHE.get("at", 0.0) < 10.0):
        return _PANEL_CACHE["data"]
    st = _state(fw)
    running = (str(st.get("status") or "") == "running"
               or str(st.get("phase") or "") == "running") and _pid_alive(st.get("pid"))
    try:
        port = int(st.get("port") or 0)
    except Exception:
        port = 0
    if port <= 0:
        mf = _manifest(fw)
        for item in mf.get("ports") or []:
            try:
                port = int(item.get("default") or 0)
                if port:
                    break
            except Exception:
                continue
    has = False
    note = "框架未运行"
    claimants = _port_claimants().get(port, set())
    if len(claimants) > 1 and fw in claimants:
        has = False
        note = "端口冲突，未监听"
    elif running and port > 0:
        has, why = _probe_root(port)
        if has:
            title = (_LAST_TITLE or "").lower()
            keys = {"astrbot": "astrbot", "koishi": "koishi",
                    "nonebot2": "nonebot", "yunzai": "yunzai"}
            own = keys.get(fw, fw)
            others = [v for k, v in keys.items() if k != fw and v in title]
            if others and own not in title:
                has = False
                note = "端口指向其它框架（%s），未监听" % others[0]
            elif fw == "astrbot":
                note = "AstrBot Dashboard"
            elif fw == "koishi":
                note = "Koishi 控制台"
            else:
                note = "框架面板"
        else:
            note = why or "无管理面板"
    # 已知无管理面板的框架：直接按产品规则判定，避免上游占位页误判
    if fw == "yunzai":
        has = False
        note = "无管理面板（仅 OneBot v11 连接）"
    elif fw == "nonebot2":
        has = False
        note = "无面板（仅能力桥入口）"
    data = {"ok": True, "framework": fw, "panel": bool(has),
            "port": port, "auth": "jwt" if fw == "astrbot" else "none",
            "note": note}
    _PANEL_CACHE["key"] = fw
    _PANEL_CACHE["at"] = now
    _PANEL_CACHE["data"] = data
    return data


def _cached_ports():
    """读 Java PortScanner 结果；<5 分钟且非空才用。"""
    path = os.path.join(os.path.dirname(FRAMEWORKS_DIR), "aibot",
                        "ports_scan.json")
    try:
        if not os.path.isfile(path):
            return None
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        at = float(data.get("at") or 0)
        if time.time() - at > 300:
            return None
        ports = data.get("ports")
        if not isinstance(ports, list) or not ports:
            return None
        return ports
    except Exception:
        return None


def _running_frameworks():
    out = []
    try:
        for fw in sorted(os.listdir(FRAMEWORKS_DIR)):
            st = _state(fw)
            if (str(st.get("status") or "") == "running"
                    or str(st.get("phase") or "") == "running") and _pid_alive(st.get("pid")):
                out.append(fw)
    except Exception:
        pass
    return out


def _enrich_ports(ports):
    """给端口补 hint/title 与归属：HTTP 根路径 <title>；仅一个框架在跑时归属它。"""
    if not isinstance(ports, list) or not ports:
        return ports
    running = _running_frameworks()
    single = running[0] if len(running) == 1 else ""
    for item in ports:
        if not isinstance(item, dict):
            continue
        try:
            p = int(item.get("port") or 0)
        except Exception:
            continue
        if p <= 0:
            continue
        if single and (not item.get("framework") or item.get("framework") == "unknown"):
            item["framework"] = single
            if item.get("role") in (None, "", "unknown"):
                item["role"] = "plugin"
            item["hint"] = "疑似插件控制台"
        if item.get("hint") in (None, "", "疑似插件/框架额外端口"):
            title = _http_title(p)
            if title:
                item["hint"] = title
                item["title"] = title
    return ports


def _http_title(port):
    import urllib.request
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/" % int(port),
                                     headers={"User-Agent": "arkstar"})
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            raw = resp.read(4096)
    except Exception:
        return ""
    body = raw.decode("utf-8", "replace")
    import re as _re
    mt = _re.search(r"<title[^>]*>(.*?)</title>", body, _re.I | _re.S)
    return mt.group(1).strip()[:60] if mt else ""


def get(framework):
    """返回 {ok,framework,port,running,pages,ports,note,
             scanned_at,plugin_count,page_count}；不抛异常。"""
    fw = str(framework or "").strip().lower()
    if not fw or not fw.replace("-", "").replace("_", "").replace(".", "").isalnum():
        return {"ok": False, "error": "非法 framework"}
    now = time.time()
    mtime = _cache_mtime()
    with_lock = _CACHE
    if (with_lock.get("data") is not None and with_lock.get("key") == fw
            and now - with_lock.get("at", 0.0) < CACHE_TTL_S
            and with_lock.get("mtime") == mtime):
        return with_lock["data"]
    state = _state(fw)
    running = (str(state.get("status") or "") == "running"
               or str(state.get("phase") or "") == "running") and _pid_alive(state.get("pid"))
    try:
        port = int(state.get("port") or 0)
    except Exception:
        port = 0
    known = _known_port_map()
    target_known = set()
    st_port = 0
    try:
        st_port = int(state.get("port") or 0)
    except Exception:
        st_port = 0
    if st_port:
        target_known.add(st_port)
    for item in _manifest(fw).get("ports") or []:
        try:
            p = int(item.get("default") or 0)
            if p:
                target_known.add(p)
        except Exception:
            pass
    if port <= 0:
        for p, owner in sorted(known.items()):
            if owner == fw:
                port = p
                break
    pages = []
    plugin_count = 0
    if fw == "astrbot" and running:
        pages, plugin_count = _astrbot_pages(now + SCAN_BUDGET_S, port)
    note = ""
    if not running:
        note = "框架未运行，仅返回已发现端口"
    elif fw == "astrbot" and not pages:
        note = "未发现 pages/ 或 views/ 页面"
    ports = _cached_ports()
    port_method = "java" if ports is not None else ""
    if ports is None:
        ports = _ports_scan(HOST_PORTS | target_known, now + SCAN_BUDGET_S, known)
        port_method = "proc"
    try:
        ports = _enrich_ports(ports)
    except Exception:
        pass
    if not ports:
        note = (note + "；" if note else "") + "系统限制，无法枚举端口"

    data = {"ok": True, "framework": fw, "port": port,
            "running": bool(running), "pages": pages, "ports": ports,
            "note": note, "scanned_at": int(now),
            "plugin_count": plugin_count, "page_count": len(pages)}
    with_lock["key"] = fw
    with_lock["at"] = now
    with_lock["mtime"] = mtime
    with_lock["data"] = data
    return data
