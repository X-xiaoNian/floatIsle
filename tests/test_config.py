# -*- coding: utf-8 -*-
"""配置层：坏 config.json 不许把启动打崩，迁移不许丢用户已经改过的值。

`cfg = Config()` 在 import 期跑，它一抛就是整个岛起不来（run.pyw 里没有任何兜底）。
本文件逐个钉住「合法 JSON 但形状不对」的几种坏法，以及 _merge 的类型闸门。
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets  # noqa: E402

from floatisle.core import config as config_module  # noqa: E402
from floatisle.core.config import CONFIG_VERSION, DEFAULTS, Config, _merge  # noqa: E402


class _AppCase(unittest.TestCase):
    """Config 是 QObject，先保证有个 QApplication（其它测试文件同款做法）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class BadRootTests(_AppCase):
    """根不是对象：以前会在 `_merge` 里 AttributeError，现在按解析失败处理。"""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "config.json"
        p = patch.object(config_module, "CONFIG_PATH", self.path)
        p.start()
        self.addCleanup(p.stop)

    def _load(self, text: str) -> Config:
        self.path.write_text(text, encoding="utf-8")
        return Config()

    def test_each_non_object_root_falls_back_to_defaults(self):
        for text in ("[1,2,3]", '"hello"', "42", "null"):
            with self.subTest(root=text):
                conf = self._load(text)
                self.assertIsInstance(conf.data, dict)
                self.assertEqual(conf.get("island.blur_fps"), DEFAULTS["island"]["blur_fps"])
                self.assertEqual(conf.get("_version"), CONFIG_VERSION)

    def test_broken_file_is_rescued_before_being_overwritten(self):
        conf = self._load("[1,2,3]")
        conf  # 写回动作在 load() 里已完成

        rescued = list(self.dir.glob("config.broken-*.json"))
        self.assertEqual(len(rescued), 1, "坏文件必须先另存一份再覆盖")
        self.assertEqual(rescued[0].read_text(encoding="utf-8"), "[1,2,3]")

        # 覆盖后的文件必须是能正常读回的默认配置
        written = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(written["_version"], CONFIG_VERSION)

    def test_unparsable_text_also_gets_rescued(self):
        self._load("not json at all {{{")
        self.assertEqual(len(list(self.dir.glob("config.broken-*.json"))), 1)

    def test_good_file_is_left_alone(self):
        self._load(json.dumps({"island": {"theme": "sky", "blur_fps": 24}}))
        self.assertEqual(list(self.dir.glob("config.broken-*.json")), [])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["island"]["theme"], "sky")


class MergeTypeGateTests(unittest.TestCase):
    """默认值是对象的键只收对象，默认值是数字的键只收数字。"""

    def test_wrong_shaped_branch_keeps_default(self):
        for text in ('{"island": 5}', '{"island": null}', '{"agent": "x"}',
                     '{"island": {"blur_fps": "x"}}', '{"island": {"blur_fps": true}}',
                     '{"island": {"hidden_pages": {}}}'):
            with self.subTest(text=text):
                out = _merge(DEFAULTS, json.loads(text))
                self.assertEqual(out["island"], DEFAULTS["island"])
                self.assertEqual(out["agent"], DEFAULTS["agent"])

    def test_int_and_float_are_interchangeable(self):
        out = _merge({"pos": 0.5}, {"pos": 1})
        self.assertEqual(out["pos"], 1)

    def test_bool_does_not_pass_as_number(self):
        out = _merge({"fps": 12}, {"fps": True})
        self.assertEqual(out["fps"], 12)

    def test_none_default_accepts_anything(self):
        out = _merge({"lat": None}, {"lat": 31.2})
        self.assertEqual(out["lat"], 31.2)

    def test_unknown_key_is_kept(self):
        out = _merge({"island": {}}, {"island": {}, "my_own_field": 7})
        self.assertEqual(out["my_own_field"], 7)

    def test_alerts_is_replaced_not_merged(self):
        base = {"alerts": {"sh1": {"above": 10, "below": 1}}}
        out = _merge(base, {"alerts": {"sz2": {"above": 5}}})
        self.assertEqual(out["alerts"], {"sz2": {"above": 5}})


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "config.json"
        p = patch.object(config_module, "CONFIG_PATH", self.path)
        p.start()
        self.addCleanup(p.stop)

    def _load(self, data: dict) -> Config:
        self.path.write_text(json.dumps(data), encoding="utf-8")
        return Config()

    def test_bad_version_does_not_raise(self):
        for bad in ("abc", [1], {"a": 1}, None):
            with self.subTest(version=bad):
                conf = self._load({"_version": bad})
                self.assertEqual(conf.get("_version"), CONFIG_VERSION)

    def test_old_default_blur_is_migrated(self):
        conf = self._load({"island": {"blur_fps": 8}})
        self.assertEqual(conf.get("island.blur_fps"), 12)

    def test_user_chosen_blur_is_untouched(self):
        conf = self._load({"island": {"blur_fps": 60}})
        self.assertEqual(conf.get("island.blur_fps"), 60)

    def test_single_mail_moves_into_list_without_losing_password(self):
        conf = self._load({
            "mail": {"user": "a@qq.com", "password": "SECRET", "host": "imap.qq.com", "port": 993},
        })
        rows = conf.get("mail.imap")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["password"], "SECRET")
        # 单账户字段保留（授权码不可再生）
        self.assertEqual(conf.get("mail.password"), "SECRET")

    def test_usage_page_key_moves_to_agent(self):
        conf = self._load({"island": {"last_tab": "usage", "default_tab": "usage",
                                      "hidden_pages": ["usage", "home"]}})
        self.assertEqual(conf.get("island.last_tab"), "agent")
        self.assertEqual(conf.get("island.default_tab"), "agent")
        self.assertEqual(conf.get("island.hidden_pages"), ["agent", "home"])

    def test_agent_enabled_gets_cursor_only_at_old_default(self):
        conf = self._load({"agent": {"enabled": ["claude", "dsh"]}})
        self.assertEqual(conf.get("agent.enabled"), ["claude", "dsh", "cursor"])

        conf = self._load({"agent": {"enabled": ["claude"]}})
        self.assertEqual(conf.get("agent.enabled"), ["claude"])


if __name__ == "__main__":
    unittest.main()
