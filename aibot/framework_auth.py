#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""框架面板免登录：为 AstrBot dashboard 签发 7 天 JWT；其它框架无 auth。"""

import json
import os
import time

import market_astrbot

FRAMEWORKS_DIR = os.path.join(os.path.dirname(market_astrbot.APP_DIR),
                              "frameworks")
COOKIE_NAME_ASTRBOT = "astrbot_dashboard_jwt"
TTL = 7 * 24 * 3600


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


def _port(framework):
    st = _state(framework)
    try:
        p = int(st.get("port") or 0)
        if p:
            return p
    except Exception:
        pass
    for item in _manifest(framework).get("ports") or []:
        try:
            return int(item.get("default") or 0)
        except Exception:
            continue
    return 0


def _astrbot_config():
    path = os.path.join(market_astrbot.ASTRBOT_DATA_DIR, "cmd_config.json")
    if not os.path.isfile(path):
        return None, "not_installed", "读不到 %s" % path
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), "", ""
    except Exception as exc:
        return None, "bad_config", "解析 cmd_config.json 失败：%s" % str(exc)[:160]


def get(framework):
    """返回 {ok,framework,port,cookie_name,token,expires_in}；失败 {ok:false,...}。"""
    fw = str(framework or "").strip().lower()
    if not fw or not fw.replace("-", "").replace("_", "").replace(".", "").isalnum():
        return {"ok": False, "error": "非法 framework"}
    port = _port(fw)
    if fw != "astrbot":
        return {"ok": True, "framework": fw, "port": port,
                "cookie_name": "", "token": "", "expires_in": 0}
    cfg, code, err = _astrbot_config()
    if cfg is None:
        return {"ok": False, "framework": fw, "code": code, "error": err}
    dash = cfg.get("dashboard") if isinstance(cfg, dict) else None
    if not isinstance(dash, dict):
        dash = {}
    secret = str(dash.get("jwt_secret") or "").strip()
    if not secret:
        return {"ok": False, "framework": fw, "code": "no_secret",
                "error": "AstrBot dashboard.jwt_secret 为空（先启动一次面板）"}
    username = str(dash.get("username") or "").strip() or "astrbot"
    exp = int(time.time()) + TTL
    # 注意：payload 只有 username/exp；加 token_type 会被 AstrBot 判无效
    token = market_astrbot.encode_hs256(
        {"username": username, "exp": exp}, secret)
    return {"ok": True, "framework": fw, "port": port,
            "cookie_name": COOKIE_NAME_ASTRBOT, "token": token,
            "expires_in": TTL}
