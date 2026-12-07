# -*- coding: utf-8 -*-
"""ui/life_host.py 事件适配层单测（G2 T1）。

验收门（docs/ROADMAP.md G2 T1）：每类 payload→event 字段断言、合并窗节流
各一例。T1 部分不依赖 Qt，不建 QApplication。
"""
from __future__ import annotations

import unittest

from floatisle.core.life.model import (SOURCE_AGENT, SOURCE_ENVIRONMENT,
                                       SOURCE_MEDIA, SOURCE_SYSTEM, SOURCE_USER)
from floatisle.ui.life_host import (KIND_ABSORB_OK, KIND_AGENT_ERROR, KIND_AGENT_TURN,
                                    KIND_CONTEXT, KIND_MAIL, KIND_MEDIA_TRACK,
                                    KIND_NEAR, KIND_NOTIFY, KIND_STOCK_ALERT,
                                    RecentGate, evt_absorb_ok, evt_agent, evt_context,
                                    evt_mail, evt_media_track, evt_near, evt_notify,
                                    evt_stock_alert, media_key)

NOW = 1000.0


def _dict_of(evt):
    return evt.context or ()


class NotifyTests(unittest.TestCase):
    def test_fields(self):
        e = evt_notify({"app": "微信", "kind": "im", "body": "不该进来"}, "n1", NOW)
        self.assertEqual(e.source, SOURCE_SYSTEM)
        self.assertEqual(e.kind, KIND_NOTIFY)
        self.assertEqual(e.occurred_at, NOW)
        self.assertIn(("app", "微信"), _dict_of(e))
        self.assertIn(("kind", "im"), _dict_of(e))
        self.assertNotIn(("kind", "不该进来"), _dict_of(e))   # body 不进 context（隐私）

    def test_empty_payload_has_no_context(self):
        e = evt_notify({}, "n2", NOW)
        self.assertIsNone(e.context)

    def test_intensity_left_empty(self):
        self.assertIsNone(evt_notify({"app": "x"}, "n3", NOW).intensity)   # 不伪造强度


class MailTests(unittest.TestCase):
    def test_count_and_user(self):
        e = evt_mail({"count": 3, "user": "a@x.com"}, "m1", NOW)
        self.assertEqual(e.kind, KIND_MAIL)
        self.assertIn(("count", "3"), _dict_of(e))
        self.assertIn(("user", "a@x.com"), _dict_of(e))

    def test_bad_count_dropped(self):
        e = evt_mail({"count": "很多"}, "m2", NOW)
        self.assertNotIn(("count", "很多"), _dict_of(e))


class StockAlertTests(unittest.TestCase):
    def test_pct_and_confidence(self):
        e = evt_stock_alert({"code": "sh000001", "name": "上证", "pct": 3.5}, "s1", NOW)
        self.assertEqual(e.kind, KIND_STOCK_ALERT)
        self.assertEqual(e.confidence, 0.9)                # 阈值触发，可信度打折但存在
        self.assertIn(("pct", "+3.50%"), _dict_of(e))

    def test_bad_pct_dropped(self):
        e = evt_stock_alert({"code": "x", "pct": None}, "s2", NOW)
        self.assertNotIn(("pct", ""), _dict_of(e))


class MediaTests(unittest.TestCase):
    def test_key_needs_title(self):
        self.assertIsNone(media_key({"artist": "x"}))
        self.assertEqual(media_key({"title": "歌", "artist": "人"}), ("歌", "人"))

    def test_first_play_is_track_changed(self):
        e = evt_media_track(None, {"title": "歌", "artist": "人"}, "d1", NOW)
        self.assertEqual(e.kind, KIND_MEDIA_TRACK)
        self.assertEqual(e.source, SOURCE_MEDIA)
        self.assertIn(("title", "歌"), _dict_of(e))

    def test_same_track_is_not_a_fact(self):
        self.assertIsNone(evt_media_track(("歌", "人"), {"title": "歌", "artist": "人"},
                                          "d2", NOW))

    def test_track_change_is_a_fact(self):
        e = evt_media_track(("旧", "人"), {"title": "新歌", "artist": "人"}, "d3", NOW)
        self.assertEqual(e.kind, KIND_MEDIA_TRACK)

    def test_pause_resume_same_track_ignored(self):
        # playing 翻转但曲目没变：不算事实（适配层聚合原则）
        self.assertIsNone(evt_media_track(("歌", "人"),
                                          {"title": "歌", "artist": "人", "playing": False},
                                          "d4", NOW))


class AgentTests(unittest.TestCase):
    def test_turn_done_and_error(self):
        e1 = evt_agent("turn_done", {"provider": "claude"}, "a1", NOW)
        self.assertEqual((e1.source, e1.kind), (SOURCE_AGENT, KIND_AGENT_TURN))
        e2 = evt_agent("error", {"provider": "dsh"}, "a2", NOW)
        self.assertEqual(e2.kind, KIND_AGENT_ERROR)

    def test_low_trust_defaults(self):
        e = evt_agent("turn_done", {"provider": "claude"}, "a3", NOW)
        self.assertIsNone(e.intensity)
        self.assertIsNone(e.confidence)                    # 规范 §6：Agent 默认低可信

    def test_unknown_kind_ignored(self):
        self.assertIsNone(evt_agent("session_started", {}, "a4", NOW))

    def test_provider_context(self):
        e = evt_agent("turn_done", {"provider": "claude", "tokens": "12k"}, "a5", NOW)
        self.assertEqual(_dict_of(e), (("provider", "claude"),))   # tokens 不进 context


class UserEventTests(unittest.TestCase):
    def test_absorb_success_high_confidence(self):
        e = evt_absorb_ok("b1", NOW)
        self.assertEqual((e.source, e.kind), (SOURCE_USER, KIND_ABSORB_OK))
        self.assertEqual((e.intensity, e.confidence), (1.0, 1.0))

    def test_near(self):
        e = evt_near("b2", NOW)
        self.assertEqual((e.source, e.kind), (SOURCE_USER, KIND_NEAR))
        self.assertIsNone(e.intensity)

    def test_context_is_pure_context(self):
        e = evt_context("ide", "b3", NOW)
        self.assertEqual((e.source, e.kind), (SOURCE_ENVIRONMENT, KIND_CONTEXT))
        self.assertEqual(_dict_of(e), (("kind", "ide"),))


class RecentGateTests(unittest.TestCase):
    def test_allow_deny_allow(self):
        g = RecentGate()
        self.assertTrue(g.allow("k", 100.0, 8.0))
        self.assertFalse(g.allow("k", 104.0, 8.0))         # 窗口内拒绝
        self.assertTrue(g.allow("k", 108.0, 8.0))          # 到窗放行
        self.assertFalse(g.allow("k", 108.1, 8.0))

    def test_keys_independent(self):
        g = RecentGate()
        self.assertTrue(g.allow("a", 100.0, 8.0))
        self.assertTrue(g.allow("b", 100.0, 8.0))          # 不同 key 互不影响

    def test_boundary_is_inclusive(self):
        g = RecentGate()
        self.assertTrue(g.allow("k", 100.0, 8.0))
        self.assertTrue(g.allow("k", 108.0, 8.0))          # now - last == window 即过期
