# -*- coding: utf-8 -*-
"""ui/life_host.py 事件适配层与表现适配器单测（G2 T1+T2）。

验收门（docs/ROADMAP.md G2 T1/T2）：每类 payload→event 字段断言、合并窗
节流、六类行为的表现映射、拒绝逻辑与异常隔离各一例；表情白名单对真
PetFace 校验（离屏）。
"""
from __future__ import annotations

import os
import random
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from floatisle.core.life.model import (BEHAVIOR_ACKNOWLEDGE, BEHAVIOR_CELEBRATE,
                                       BEHAVIOR_COMFORT, BEHAVIOR_CURIOUS,
                                       BEHAVIOR_IDLE_VARIATION, BEHAVIOR_REST,
                                       BehaviorDecision, SOURCE_AGENT,
                                       SOURCE_ENVIRONMENT, SOURCE_MEDIA,
                                       SOURCE_SYSTEM, SOURCE_USER)
from floatisle.ui.life_host import (BEHAVIOR_FACES, KIND_ABSORB_OK, KIND_AGENT_ERROR,
                                    KIND_AGENT_TURN, KIND_CONTEXT, KIND_MAIL,
                                    KIND_MEDIA_TRACK, KIND_NEAR, KIND_NOTIFY,
                                    KIND_STOCK_ALERT, RecentGate, apply_decision,
                                    evt_absorb_ok, evt_agent, evt_context, evt_mail,
                                    evt_media_track, evt_near, evt_notify,
                                    evt_stock_alert, media_key, pick_idle_mood)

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


class _FakeFace:
    """长得像 PetFace 的替身：有 MOODS / flash_mood / mood / flash()。"""

    MOODS = ("happy", "wink", "curious", "excited", "content")

    def __init__(self, fail: bool = False):
        self.flash_mood = ""
        self.mood = "default"
        self.flashed = []
        self._fail = fail

    def flash(self, mood, duration=1.2):
        if self._fail:
            raise RuntimeError("注入的表情故障")
        self.flashed.append((mood, duration))


class _FakeLiving:
    def __init__(self):
        self.bumps = 0

    def bump(self):
        self.bumps += 1


def _dec(kind, **kw):
    """按 kind 造最小决策。"""
    return BehaviorDecision(kind=kind, created_at=1.0, **kw)


class ApplyDecisionTests(unittest.TestCase):
    """T2：行为 → 表现映射、拒绝逻辑、异常隔离。"""

    def test_mapping_covers_five_kinds(self):
        for kind, (mood, dur) in BEHAVIOR_FACES.items():
            f = _FakeFace()
            self.assertTrue(apply_decision(_dec(kind), f))
            self.assertEqual(f.flashed, [(mood, dur)], kind)

    def test_celebrate_also_bumps_living(self):
        face, living = _FakeFace(), _FakeLiving()
        self.assertTrue(apply_decision(_dec(BEHAVIOR_CELEBRATE), face, living))
        self.assertEqual(living.bumps, 1)
        self.assertEqual(face.flashed, [("excited", 1.4)])

    def test_only_celebrate_touches_living(self):
        living = _FakeLiving()
        for kind in (BEHAVIOR_ACKNOWLEDGE, BEHAVIOR_CURIOUS, BEHAVIOR_COMFORT,
                     BEHAVIOR_REST, BEHAVIOR_IDLE_VARIATION):
            apply_decision(_dec(kind), _FakeFace(), living)
        self.assertEqual(living.bumps, 0)                  # 规范 §7.2：不乱映射形变

    def test_hidden_face_still_bumps_on_celebrate(self):
        face, living = _FakeFace(), _FakeLiving()
        self.assertTrue(apply_decision(_dec(BEHAVIOR_CELEBRATE), face, living,
                                       allow_face=False))
        self.assertEqual(living.bumps, 1)
        self.assertEqual(face.flashed, [])                 # 不可见就不演表情

    def test_hidden_face_suppresses_flash(self):
        self.assertFalse(apply_decision(_dec(BEHAVIOR_ACKNOWLEDGE), _FakeFace(),
                                        allow_face=False))

    def test_idle_variation_picks_from_pool_avoiding_current(self):
        face = _FakeFace()
        face.flash_mood = "curious"
        mood = pick_idle_mood(face, random.Random(7))
        self.assertIn(mood, face.MOODS)
        self.assertNotEqual(mood, "curious")
        self.assertTrue(apply_decision(_dec(BEHAVIOR_IDLE_VARIATION), face,
                                       rng=random.Random(7)))
        self.assertEqual(len(face.flashed), 1)

    def test_face_exception_isolated(self):
        face, living = _FakeFace(fail=True), _FakeLiving()
        self.assertFalse(apply_decision(_dec(BEHAVIOR_ACKNOWLEDGE), face))
        self.assertFalse(apply_decision(_dec(BEHAVIOR_CELEBRATE), face, living))
        self.assertEqual(living.bumps, 1)                  # 鼓起在表情之前已发生
        self.assertEqual(face.flashed, [])                 # 故障被吞，不外抛

    def test_no_face_no_living_is_quiet_noop(self):
        self.assertFalse(apply_decision(_dec(BEHAVIOR_ACKNOWLEDGE), None, None))


class PetFaceWhitelistTests(unittest.TestCase):
    """映射表里的表情必须全在真 PetFace 的 flash() 白名单内（离屏校验）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_all_mapped_moods_are_flashable(self):
        from floatisle.ui.compact import FLASH_MOODS, REST_MOODS, PetFace
        allowed = set(PetFace.MOODS) | set(FLASH_MOODS) | set(REST_MOODS)
        for kind, (mood, _dur) in BEHAVIOR_FACES.items():
            self.assertIn(mood, allowed, f"{kind} 映射到白名单外表情 {mood!r}")

    def test_real_petface_accepts_every_mapping(self):
        from floatisle.ui.compact import PetFace
        face = PetFace()
        for kind in BEHAVIOR_FACES:
            face.flash_mood = ""
            self.assertTrue(apply_decision(_dec(kind), face))
        face.flash_mood = ""
        self.assertTrue(apply_decision(_dec(BEHAVIOR_IDLE_VARIATION), face,
                                       rng=random.Random(3)))
        self.assertNotEqual(face.flash_mood, "")           # 真 PetFace 也吃这套映射
