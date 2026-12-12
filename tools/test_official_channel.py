#!/usr/bin/env python3
"""官方 QQ 机器人通道（aibot/official_channel.py）代码级自测。

不需要 AppID、不连腾讯：token / WS 帧解析 / 事件分发 / 发送 body / 配额
全部用假对象和假响应验证。真机联调步骤见 docs/official-bot-channel.md。

    python3 tools/test_official_channel.py
"""

import json
import os
import sys
import tempfile
import time
import unittest

AIBOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aibot")
if AIBOT not in sys.path:
    sys.path.insert(0, AIBOT)

import official_channel as oc  # noqa: E402


def _cfg(**kw):
    raw = {"enabled": True, "app_id": "102000001", "client_secret": "secretsecret",
           "owner_openids": ["OWNER_OPENID_1"]}
    raw.update(kw)
    return raw


class _FakeHttp:
    """替换 official_channel._http_json，按 URL 返回假响应并记录调用。"""

    def __init__(self):
        self.calls = []
        self.token_n = 0
        self.send_bodies = []
        self.send_paths = []

    def __call__(self, method, url, body=None, token=None, timeout=20):
        self.calls.append((method, url, body, token))
        if "getAppAccessToken" in url:
            self.token_n += 1
            return {"access_token": "tok-%d" % self.token_n,
                    "expires_in": 7200, "_http_status": 200}
        if url.endswith("/gateway"):
            return {"url": "wss://example.invalid/websocket", "_http_status": 200}
        if "/messages" in url:
            self.send_paths.append(url)
            self.send_bodies.append(body)
            return {"id": "msg-sent-1", "timestamp": 1, "_http_status": 200}
        return {"_http_status": 200}


class ConfigTest(unittest.TestCase):
    def test_defaults_are_safe(self):
        cfg = oc.normalize_cfg({})
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["intents"], 1 << 25)
        self.assertEqual(cfg["owner_openids"], [])
        self.assertFalse(oc.is_configured({}))

    def test_normalize_and_mask(self):
        cfg = oc.normalize_cfg({"enabled": True, "app_id": "102", "client_secret": "x",
                                "owner_openids": "a,b c", "intents": "33554432"})
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["owner_openids"], ["a", "b", "c"])
        self.assertEqual(cfg["intents"], 33554432)
        self.assertTrue(oc.is_configured(cfg))
        self.assertEqual(oc.mask_secret("secretsecret"), "******")
        self.assertEqual(oc.mask_secret(""), "")


class TokenTest(unittest.TestCase):
    def setUp(self):
        self.fake = _FakeHttp()
        self._orig = oc._http_json
        oc._http_json = self.fake

    def tearDown(self):
        oc._http_json = self._orig

    def test_cache_and_force_refresh(self):
        ch = oc.OfficialChannel(_cfg())
        self.assertEqual(ch.get_token(), "tok-1")
        self.assertEqual(ch.get_token(), "tok-1")       # 7200s 内复用
        self.assertEqual(self.fake.token_n, 1)
        self.assertEqual(ch.get_token(force=True), "tok-2")
        self.assertEqual(self.fake.token_n, 2)

    def test_refresh_60s_before_expiry(self):
        ch = oc.OfficialChannel(_cfg())
        ch.get_token()
        ch._token_exp = time.time() + 30          # 只剩 30s -> 提前刷新
        self.assertEqual(ch.get_token(), "tok-2")
        self.assertEqual(self.fake.token_n, 2)

    def test_token_failure_raises(self):
        oc._http_json = lambda *a, **k: {"code": 100016, "message": "secret invalid",
                                         "_http_status": 200}
        ch = oc.OfficialChannel(_cfg())
        with self.assertRaises(RuntimeError):
            ch.get_token()


class EventTest(unittest.TestCase):
    def test_group_at(self):
        ev = oc.parse_event("GROUP_AT_MESSAGE_CREATE", {
            "id": "m1", "content": "/hello",
            "group_openid": "G_OPENID", "timestamp": 123,
            "author": {"member_openid": "M_OPENID"}})
        self.assertEqual(ev["kind"], "group_at")
        self.assertEqual(ev["group_openid"], "G_OPENID")
        self.assertEqual(ev["member_openid"], "M_OPENID")
        self.assertEqual(ev["msg_id"], "m1")

    def test_c2c(self):
        ev = oc.parse_event("C2C_MESSAGE_CREATE", {
            "id": "m2", "content": "hi", "timestamp": 9,
            "author": {"user_openid": "U_OPENID"}})
        self.assertEqual(ev["kind"], "c2c")
        self.assertEqual(ev["user_openid"], "U_OPENID")

    def test_unknown_ignored(self):
        self.assertIsNone(oc.parse_event("MESSAGE_CREATE", {"id": "x"}))
        self.assertIsNone(oc.parse_event("GROUP_AT_MESSAGE_CREATE", None))


class DispatchTest(unittest.TestCase):
    """模拟 WS 帧：op10 -> identify，op0 READY + 事件 -> 回调。"""

    def setUp(self):
        self.fake = _FakeHttp()
        self._orig = oc._http_json
        oc._http_json = self.fake
        self.events = []
        self.sent_ws = []
        self.tmp = tempfile.mkdtemp()
        self.ch = oc.OfficialChannel(
            _cfg(), on_message=lambda ev: self.events.append(ev),
            log=lambda m: None,
            status_path=os.path.join(self.tmp, oc.STATUS_FILE))
        self.ch._send_ws = lambda payload: self.sent_ws.append(payload) or True

    def tearDown(self):
        oc._http_json = self._orig

    def test_hello_identify_heartbeat_and_events(self):
        self.ch._on_ws_message(None, json.dumps(
            {"op": 10, "d": {"heartbeat_interval": 45000}}))
        identify = [p for p in self.sent_ws if p.get("op") == 2]
        self.assertEqual(len(identify), 1)
        self.assertEqual(identify[0]["d"]["token"], "QQBot tok-1")
        self.assertEqual(identify[0]["d"]["intents"], 1 << 25)

        self.ch._on_ws_message(None, json.dumps(
            {"op": 0, "s": 1, "t": "READY",
             "d": {"session_id": "sess", "user": {"username": "测试机器人"}}}))
        self.assertTrue(self.ch.status["connected"])
        self.assertEqual(self.ch.bot_name, "测试机器人")

        self.ch._on_ws_message(None, json.dumps(
            {"op": 0, "s": 2, "t": "GROUP_AT_MESSAGE_CREATE",
             "d": {"id": "m1", "content": " 你好", "group_openid": "G",
                   "timestamp": 1, "author": {"member_openid": "M"}}}))
        self.ch._on_ws_message(None, json.dumps(
            {"op": 0, "s": 3, "t": "C2C_MESSAGE_CREATE",
             "d": {"id": "m2", "content": "私聊", "timestamp": 2,
                   "author": {"user_openid": "U"}}}))
        self.assertEqual([e["kind"] for e in self.events], ["group_at", "c2c"])
        self.assertEqual(self.ch.status["msgs_in"], 2)

        # 状态落盘（WebUI 读）
        st = oc.read_status(os.path.join(self.tmp, oc.STATUS_FILE))
        self.assertTrue(st.get("connected"))
        self.assertEqual(st.get("bot_name"), "测试机器人")


class SendTest(unittest.TestCase):
    def setUp(self):
        self.fake = _FakeHttp()
        self._orig = oc._http_json
        oc._http_json = self.fake
        self.ch = oc.OfficialChannel(_cfg(), log=lambda m: None)

    def tearDown(self):
        oc._http_json = self._orig

    def test_group_text_and_cq_strip(self):
        ok, err = self.ch.send_text(is_group=True, target="G_OPEN",
                                    content="[CQ:at,qq=1] 在吗", msg_id="m1")
        self.assertTrue(ok, err)
        self.assertTrue(self.fake.send_paths[0].endswith("/v2/groups/G_OPEN/messages"))
        body = self.fake.send_bodies[0]
        self.assertEqual(body["msg_type"], 0)
        self.assertEqual(body["content"], "在吗")
        self.assertEqual(body["msg_id"], "m1")
        self.assertEqual(body["msg_seq"], 1)

    def test_private_path_and_seq_increment(self):
        self.ch.send_text(is_group=False, target="U_OPEN", content="a", msg_id="m2")
        self.ch.send_text(is_group=False, target="U_OPEN", content="b", msg_id="m2")
        self.assertTrue(self.fake.send_paths[0].endswith("/v2/users/U_OPEN/messages"))
        self.assertEqual([b["msg_seq"] for b in self.fake.send_bodies], [1, 2])

    def test_passive_window_limits(self):
        for i in range(5):
            ok, err = self.ch.send_text(is_group=True, target="G_OPEN",
                                        content="r%d" % i, msg_id="m3")
            self.assertTrue(ok, err)
        ok, err = self.ch.send_text(is_group=True, target="G_OPEN",
                                    content="r5", msg_id="m3")
        self.assertFalse(ok)
        self.assertIn("passive", err)
        # 单聊 4 次
        for i in range(4):
            ok, err = self.ch.send_text(is_group=False, target="U_OPEN",
                                        content="c%d" % i, msg_id="m4")
            self.assertTrue(ok, err)
        ok, err = self.ch.send_text(is_group=False, target="U_OPEN",
                                    content="c4", msg_id="m4")
        self.assertFalse(ok)

    def test_active_per_minute_quota(self):
        for i in range(20):
            ok, err = self.ch.send_text(is_group=True, target="G_X", content="x%d" % i)
            self.assertTrue(ok, err)
        ok, err = self.ch.send_text(is_group=True, target="G_X", content="x21")
        self.assertFalse(ok)
        self.assertIn("20/min", err)

    def test_api_error_returns_false(self):
        oc._http_json = lambda *a, **k: {"code": 40034100, "message": "msg limit",
                                         "_http_status": 200}
        ok, err = self.ch.send_text(is_group=True, target="G_OPEN", content="hi")
        self.assertFalse(ok)
        self.assertIn("40034100", err)
        self.assertEqual(self.ch.status["send_fail"], 1)


class ShimTest(unittest.TestCase):
    def test_send_group_and_unsupported_action(self):
        class FakeChannel:
            bot_name = "fake-bot"

            def __init__(self):
                self.sent = []

            def send_text(self, **kw):
                self.sent.append(kw)
                return True, ""

        ch = FakeChannel()
        acks = []
        shim = oc.OneBotShim(ch, True, group_openid="G_OPEN", msg_id="m1",
                             on_ack=lambda echo, ok, err, data: acks.append(
                                 (echo, ok, err, data)), log=lambda m: None)
        shim.send(json.dumps({"action": "send_group_msg", "echo": "e1",
                              "params": {"group_id": 1, "message": "hi"}}))
        self.assertEqual(acks[0][0], "e1")
        self.assertTrue(acks[0][1])
        self.assertTrue(ch.sent[0]["is_group"])
        self.assertEqual(ch.sent[0]["target"], "G_OPEN")
        self.assertEqual(ch.sent[0]["msg_id"], "m1")

        shim.send(json.dumps({"action": "get_status", "echo": "e2"}))
        self.assertTrue(acks[1][1])
        self.assertTrue(acks[1][3].get("online"))

        shim.send(json.dumps({"action": "send_group_forward_msg", "echo": "e3"}))
        self.assertFalse(acks[2][1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
