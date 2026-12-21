#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模式切换判断逻辑单测（aibot/mode_switch.py，纯 Python，不需要设备）。

用法（源码根目录）：
    & D:\\py\\python.exe tools\\test_mode_switch.py

覆盖：旧值 astrbot 兼容、同值重设不触发重启、builtin↔framework 触发、
请求体格式、.state.json → running id 提取。退出码 0 = 全部通过。
"""
import os
import sys
import unittest

AIBOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aibot")
if AIBOT not in sys.path:
    sys.path.insert(0, AIBOT)

import mode_switch as ms  # noqa: E402


class TestNormalize(unittest.TestCase):
    def test_builtin_default(self):
        self.assertEqual(ms.normalize(""), "builtin")
        self.assertEqual(ms.normalize(None), "builtin")
        self.assertEqual(ms.normalize("builtin"), "builtin")
        self.assertEqual(ms.normalize("BUILTIN"), "builtin")
        self.assertEqual(ms.normalize("junk"), "builtin")

    def test_framework_and_legacy_astrbot(self):
        self.assertEqual(ms.normalize("framework"), "framework")
        self.assertEqual(ms.normalize("Framework "), "framework")
        self.assertEqual(ms.normalize("astrbot"), "framework")
        self.assertEqual(ms.normalize("AstrBot"), "framework")


class TestChanged(unittest.TestCase):
    def test_same_mode_no_change(self):
        self.assertFalse(ms.changed("builtin", "builtin"))
        self.assertFalse(ms.changed("framework", "framework"))
        self.assertFalse(ms.changed("astrbot", "framework"))  # 旧值 = 新值
        self.assertFalse(ms.changed("", "builtin"))
        self.assertFalse(ms.request_needed("framework", "ASTRBOT"))

    def test_real_change(self):
        self.assertTrue(ms.changed("builtin", "framework"))
        self.assertTrue(ms.changed("framework", "builtin"))
        self.assertTrue(ms.changed("astrbot", "builtin"))
        self.assertTrue(ms.request_needed("builtin", "framework"))

    def test_switch_label(self):
        self.assertEqual(ms.switch_label("framework", "builtin"), "builtin<-framework")
        self.assertEqual(ms.switch_label("builtin", "astrbot"), "framework<-builtin")


class TestRequestPayload(unittest.TestCase):
    def test_payload_normalized(self):
        p = ms.request_payload("astrbot", "builtin", 1234567890000)
        self.assertEqual(p["from"], "framework")
        self.assertEqual(p["to"], "builtin")
        self.assertEqual(p["ts"], 1234567890000)

    def test_payload_without_ts(self):
        p = ms.request_payload("builtin", "framework")
        self.assertEqual(p["from"], "builtin")
        self.assertEqual(p["to"], "framework")
        self.assertNotIn("ts", p)

    def test_parse_request(self):
        self.assertIsNone(ms.parse_request(None))
        self.assertIsNone(ms.parse_request("x"))
        self.assertIsNone(ms.parse_request({"from": "builtin"}))
        p = ms.parse_request({"from": "framework", "to": "builtin", "ts": 1})
        self.assertEqual(p, {"from": "framework", "to": "builtin", "ts": 1})
        p2 = ms.parse_request({"to": "AstrBot", "from": "builtin"})
        self.assertEqual(p2["to"], "framework")


class TestRunningIds(unittest.TestCase):
    def test_running_only_and_sorted(self):
        states = {
            "koishi": {"status": "running"},
            "astrbot": {"status": "RUNNING"},
            "nonebot2": {"status": "stopped"},
            "yunzai": {"status": "sleeping"},
            "bad": None,
        }
        self.assertEqual(ms.running_ids(states), ["astrbot", "koishi"])

    def test_empty(self):
        self.assertEqual(ms.running_ids({}), [])
        self.assertEqual(ms.running_ids(None), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
