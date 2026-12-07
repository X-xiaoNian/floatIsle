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
        self._strip = False

    def bump(self):
        self.bumps += 1

    def wants_strip(self):
        return self._strip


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
        self.assertTrue(apply_decision(_dec(BEHAVIOR_CELEBRATE), face, living))
        self.assertEqual(living.bumps, 1)                  # face 坏，living 那半照常
        self.assertEqual(face.flashed, [])                 # 表情故障被吞，不外抛

    def test_living_exception_isolated(self):
        """规范 §8：单适配器失败隔离该适配器，另一半照常。"""
        face, living = _FakeFace(), _FakeLiving()
        living.bump = lambda: (_ for _ in ()).throw(RuntimeError("鼓起故障"))
        self.assertTrue(apply_decision(_dec(BEHAVIOR_CELEBRATE), face, living))
        self.assertEqual(face.flashed, [("excited", 1.4)])  # living 坏，表情照演

    def test_no_face_no_living_is_quiet_noop(self):
        self.assertFalse(apply_decision(_dec(BEHAVIOR_ACKNOWLEDGE), None, None))

    def test_adapter_failures_warn_rate_limited_independently(self):
        """G2.1：两侧异常各自独立记账落盘，限频窗内不刷屏（兑现 except 不静默）。"""
        from floatisle.ui import life_host
        life_host._diag_last.update({"living": 0.0, "face": 0.0})
        face, living = _FakeFace(fail=True), _FakeLiving()

        def boom():
            raise RuntimeError("鼓起故障")

        living.bump = boom
        with patch.object(life_host.crash, "warn") as warn:
            apply_decision(_dec(BEHAVIOR_ACKNOWLEDGE), face)       # face 坏 → 记 1
            apply_decision(_dec(BEHAVIOR_ACKNOWLEDGE), face)       # 限频窗内不重复
            self.assertEqual(warn.call_count, 1)
            self.assertIn("face", warn.call_args_list[0].args[0])
            good = _FakeFace()
            apply_decision(_dec(BEHAVIOR_CELEBRATE), good, living)  # living 坏 → 独立记账
            self.assertEqual(warn.call_count, 2)
            self.assertIn("living", warn.call_args_list[1].args[0])
            self.assertEqual(good.flashed, [("excited", 1.4)])      # 鼓起坏了表情照演
            life_host._diag_last["face"] = 0.0                      # 过窗后再坏再记
            apply_decision(_dec(BEHAVIOR_ACKNOWLEDGE), face)
            self.assertEqual(warn.call_count, 3)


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


# ================================================== T3：LifeHost 外壳
from types import SimpleNamespace                                    # noqa: E402
from unittest.mock import patch                                      # noqa: E402

from floatisle.core.config import cfg                                # noqa: E402
from floatisle.ui.life_host import (GATE_NEAR_S, GATE_NOTIFY_S,      # noqa: E402
                                    LifeHost)


class _Clock:
    """手动拨针的钟：合并窗与内核共用同一时间源。"""

    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


class _FakeSignal:
    def __init__(self):
        self._slots = []

    def connect(self, slot):
        self._slots.append(slot)

    def disconnect(self, slot):
        self._slots.remove(slot)

    def emit(self, *args):
        for s in list(self._slots):
            s(*args)


class _FakeSvc:
    def __init__(self, *names):
        for n in names:
            setattr(self, n, _FakeSignal())


class _FakeLivingNode:
    def __init__(self):
        self.context_changed = _FakeSignal()


class _FakeCompact:
    def __init__(self):
        self.view = "music"
        self.peeks = []

    def peek_pet(self, dur):
        self.peeks.append(dur)


class _FakeIsland:
    def __init__(self):
        self.living = _FakeLivingNode()
        self.compact = _FakeCompact()
        self.expanded = False


def _fake_ctx(island=None):
    return SimpleNamespace(notify=_FakeSvc("notified"), mailcheck=_FakeSvc("new_mail"),
                           stocks=_FakeSvc("alert"), media=_FakeSvc("changed"),
                           agent_watch=_FakeSvc("event"), absorb=_FakeSvc("done"),
                           island=island)


class LifeHostTests(unittest.TestCase):
    """外壳行为：开关门、合并窗、双形象演出、接线摘线、诊断限频。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.clk = _Clock()
        self.living = _FakeLiving()
        self.face = _FakeFace()
        self.home = _FakeFace()
        p = patch.dict(cfg.data["island"]["living"], {"life": {"enabled": True}})
        p.start()
        self.addCleanup(p.stop)

    def _host(self, **kw):
        return LifeHost(living=self.living, face=self.face, home_face=self.home,
                        clock=self.clk, **kw)

    def _set_enabled(self, on):
        cfg.data["island"]["living"]["life"]["enabled"] = bool(on)

    # ---------------- 开关门 ----------------
    def test_disabled_blocks_slots_and_tick(self):
        self._set_enabled(False)
        host = self._host()
        host.on_notify({"app": "微信", "kind": "im"})
        host.on_near()
        host._tick()
        self.assertEqual(self.face.flashed, [])

    def test_reload_follows_switch(self):
        host = self._host()
        host.reload()
        self.assertTrue(host._timer.isActive())
        self._set_enabled(False)
        host.reload()
        self.assertFalse(host._timer.isActive())

    # ---------------- 事件槽 ----------------
    def test_notify_flashes_both_faces_no_bump(self):
        host = self._host()
        host.on_notify({"app": "微信", "kind": "im"})
        self.assertEqual(self.face.flashed, [("wink", 1.2)])
        self.assertEqual(self.home.flashed, [("wink", 1.2)])
        self.assertEqual(self.living.bumps, 0)

    def test_notify_gate_swallows_burst(self):
        host = self._host()
        host.on_notify({"app": "a"})
        host.on_notify({"app": "b"})                       # 同窗第二条
        self.assertEqual(len(self.face.flashed), 1)

    def test_silent_and_mail_kind_skipped_in_notify(self):
        host = self._host()
        host.on_notify({"kind": "mail", "subject": "x"})   # 邮件只走 mailcheck
        host.on_notify({"app": "a", "silent": True})       # 去重替换不是事实
        self.assertEqual(self.face.flashed, [])

    def test_mail_via_mailcheck_flashes(self):
        host = self._host()
        host.on_mail({"count": 2, "user": "a@x.com"})
        self.assertEqual(self.face.flashed, [("wink", 1.2)])

    def test_stock_alert_flashes(self):
        host = self._host()
        host.on_stock_alert({"code": "sh000001", "name": "上证", "pct": 3.5})
        self.assertEqual(self.face.flashed, [("wink", 1.2)])

    def test_media_track_change_and_gate(self):
        host = self._host()
        host.on_media({"title": "一", "artist": "人"})     # 首播：喂
        self.assertEqual(len(self.face.flashed), 1)
        host.on_media({"title": "一", "artist": "人"})     # 轮询重复：不喂
        self.assertEqual(len(self.face.flashed), 1)
        self.clk.advance(5)
        host.on_media({"title": "二", "artist": "人"})     # 30s 窗内切歌：不喂
        self.assertEqual(len(self.face.flashed), 1)
        self.clk.advance(26)                               # 31s 后再切：喂（ack 冷却也已过）
        host.on_media({"title": "三", "artist": "人"})
        self.assertEqual(len(self.face.flashed), 2)

    def test_pause_keeps_track_identity(self):
        host = self._host()
        host.on_media({"title": "歌", "artist": "人"})
        self.assertEqual(len(self.face.flashed), 1)
        host.on_media({"playing": False, "artist": "人"})  # 暂停：没有在播事实
        self.clk.advance(31)
        host.on_media({"title": "歌", "artist": "人"})     # 恢复同曲：不是切歌
        self.assertEqual(len(self.face.flashed), 1)

    def test_agent_turn_done_curious_unknown_noop(self):
        host = self._host()
        host.on_agent("session_started", {})
        self.assertEqual(self.face.flashed, [])
        host.on_agent("turn_done", {"provider": "claude"})
        self.assertEqual(self.face.flashed, [("curious", 1.6)])

    def test_absorb_failure_skipped_success_acknowledges(self):
        host = self._host()
        host.on_absorb("clip", False)
        self.assertEqual((self.face.flashed, self.living.bumps), ([], 0))
        self.clk.advance(1)
        host.on_absorb("clip", True)
        self.assertEqual(self.face.flashed, [("wink", 1.2)])   # user 来源 → acknowledge
        self.assertEqual(self.home.flashed, [("wink", 1.2)])
        self.assertEqual(self.living.bumps, 0)                 # celebrate 才鼓，acknowledge 不鼓

    def test_near_gate(self):
        host = self._host()
        host.on_near()
        host.on_near()                                     # 60s 内反复凑近只认第一次
        self.assertEqual(len(self.face.flashed), 1)
        self.clk.advance(GATE_NEAR_S + 1)
        host.on_near()
        self.assertEqual(len(self.face.flashed), 2)

    def test_context_is_silent(self):
        host = self._host()
        host.on_context("ide")
        self.assertEqual(self.face.flashed, [])

    def test_none_payloads_are_safe(self):
        """集成（规范 §8）：上游发空 payload 不许炸槽。"""
        host = self._host()
        host.on_notify(None)
        host.on_mail(None)
        host.on_stock_alert(None)
        host.on_media(None)
        host.on_agent("turn_done", None)
        self.assertEqual(self.face.flashed, [("wink", 1.2), ("curious", 1.6)])

    def test_strip_blocks_face_until_revealed(self):
        """集成（规范 §9）：细边时表情不演，出细边后下一次照常（无排队回放）。"""
        self.living._strip = True
        host = self._host()
        host.on_notify({"app": "a", "kind": "im"})
        self.assertEqual(self.face.flashed, [])
        self.clk.advance(GATE_NOTIFY_S + 1)
        self.living._strip = False
        host.on_notify({"app": "b", "kind": "im"})
        self.assertEqual(self.face.flashed, [("wink", 1.2)])

    # ---------------- 表情时刻（收起态借形象视图） ----------------
    def test_flash_peeks_compact_when_playing_view(self):
        island = _FakeIsland()
        island.compact.view = "music"
        host = self._host(island=island)
        host.on_notify({"app": "a", "kind": "im"})
        self.assertEqual(len(island.compact.peeks), 1)
        self.assertAlmostEqual(island.compact.peeks[0], 2.2)   # wink 1.2s + 1s 余量

    def test_no_peek_when_expanded(self):
        island = _FakeIsland()
        island.expanded = True
        host = self._host(island=island)
        host.on_notify({"app": "a", "kind": "im"})
        self.assertEqual(self.face.flashed, [("wink", 1.2)])   # 表情照演
        self.assertEqual(island.compact.peeks, [])             # 展开态不借视图

    # ---------------- G2.1：语义合并键 ----------------
    def test_gate_key_is_semantic_per_entity(self):
        """同一个体的重复是噪声（吞），不同个体是各自的事实（各喂）。"""
        host = self._host()
        with patch.object(host, "_feed") as feed:
            host.on_notify({"app": "微信"})
            host.on_notify({"app": "微信"})               # 同应用同窗：吞
            host.on_notify({"app": "飞书"})               # 不同应用：放行
            self.assertEqual(feed.call_count, 2)
            host.on_mail({"user": "a@x.com"})
            host.on_mail({"user": "a@x.com"})             # 同账号：吞
            host.on_mail({"user": "b@y.com"})             # 不同账号：放行
            self.assertEqual(feed.call_count, 4)
            host.on_stock_alert({"code": "sh000001"})
            host.on_stock_alert({"code": "sh000001"})     # 同一只：吞
            host.on_stock_alert({"code": "sz399001"})     # 多只同时告警：各喂（修正前会全吞）
            self.assertEqual(feed.call_count, 6)

    def test_agent_gate_key_is_provider_and_kind(self):
        host = self._host()
        with patch.object(host, "_feed") as feed:
            host.on_agent("turn_done", {"provider": "claude"})
            host.on_agent("turn_done", {"provider": "claude"})   # 同体同窗：吞
            host.on_agent("turn_done", {"provider": "dsh"})      # 不同提供方：放行
            host.on_agent("error", {"provider": "claude"})       # 同提供方不同事实：放行
            self.assertEqual(feed.call_count, 3)

    def test_absorb_gate_key_is_kind_and_empty_entity_falls_back(self):
        host = self._host()
        with patch.object(host, "_feed") as feed:
            host.on_absorb("clip", True)
            host.on_absorb("clip", True)                 # 同类同窗：吞
            host.on_absorb("pic", True)                  # 不同类：放行
            self.assertEqual(feed.call_count, 2)
            host.on_notify({})                           # 无个体退回纯类别键
            host.on_notify({})
            self.assertEqual(feed.call_count, 3)

    # ---------------- G2.1：开关状态清理 ----------------
    def test_disable_resets_state_for_clean_reenable(self):
        host = self._host()
        host.on_notify({"app": "a", "kind": "im"})
        self.assertGreater(host._core.emotions.valence, 0.0)
        self.assertEqual(self.face.flashed, [("wink", 1.2)])
        self._set_enabled(False)
        host.reload()
        self.assertAlmostEqual(host._core.emotions.valence, 0.0)   # 内核复位
        self.assertFalse(host._timer.isActive())
        self.assertIsNone(host._track_key)                          # 曲目身份丢弃
        self._set_enabled(True)
        host.reload()
        self.assertTrue(host._timer.isActive())
        host.on_notify({"app": "a", "kind": "im"})                  # 新窗新内核：立刻再演
        self.assertEqual(self.face.flashed, [("wink", 1.2), ("wink", 1.2)])

    # ---------------- 自主行为与诊断 ----------------
    def test_tick_dispatches_due_behaviors(self):
        host = self._host()
        with patch.object(host._core, "due_behaviors",
                          return_value=[_dec(BEHAVIOR_IDLE_VARIATION)]) as m:
            host._tick()
            m.assert_called_once()
        self.assertEqual(len(self.face.flashed), 1)        # 待机小变化演出来了

    def test_tick_skipped_when_disabled(self):
        self._set_enabled(False)
        host = self._host()
        with patch.object(host._core, "due_behaviors") as m:
            host._tick()
            m.assert_not_called()

    def test_error_note_rate_limited(self):
        from floatisle.ui import life_host
        host = self._host()
        with patch.object(life_host.crash, "note") as note:
            host._core.ignored_errors = 2
            host._note_errors()
            host._note_errors()                            # 一分钟内不再报
            self.assertEqual(note.call_count, 1)
            self.clk.advance(61)
            host._core.ignored_errors = 3
            host._note_errors()
            self.assertEqual(note.call_count, 2)

    # ---------------- 接线 ----------------
    def test_wire_unwire_and_close(self):
        host = self._host()
        island = _FakeIsland()
        ctx = _fake_ctx(island=island)
        host.wire(ctx)
        ctx.notify.notified.emit({"app": "a", "kind": "im"})
        island.living.context_changed.emit("ide")          # 接了线，喂了也不炸
        self.assertEqual(len(self.face.flashed), 1)
        host.unwire()
        ctx.notify.notified.emit({"app": "a", "kind": "im"})
        self.assertEqual(len(self.face.flashed), 1)        # 摘线后不再喂
        host.unwire()                                      # 重复摘线安全
        self.assertEqual(host._wired, [])
        host.wire(ctx)
        host.close()
        self.assertEqual((host._wired, host._timer.isActive()), ([], False))


class CompactViewPeekTests(unittest.TestCase):
    """CompactView 表情时刻：借形象视图 → 到期回原视图；不打扰用户选择。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        import time as _t
        cls._t = _t

    def _cv(self, view="music"):
        from floatisle.ui.compact import CompactView
        cv = CompactView()
        cv.view = view
        return cv

    def test_peek_borrows_and_returns(self):
        cv = self._cv("music")
        cv.peek_pet(2.5)
        self.assertEqual((cv.view, cv._peek_prev), ("pet", "music"))
        cv._peek_until -= 10.0                     # 快进：拨到过去
        cv.mode()                                  # mode() 每帧触发归还
        self.assertEqual((cv.view, cv._peek_until), ("music", 0.0))

    def test_already_pet_view_is_noop(self):
        cv = self._cv("pet")
        cv.peek_pet(2.5)
        self.assertEqual((cv.view, cv._peek_until), ("pet", 0.0))  # 本来就看得见，不借

    def test_wheel_away_mid_peek_not_yanked_back(self):
        cv = self._cv("clock")
        cv.peek_pet(2.5)
        self.assertEqual(cv.view, "pet")
        cv.set_view("music")                       # 用户中途滚轮转走
        cv._peek_until -= 10.0
        cv.mode()
        self.assertEqual(cv.view, "music")         # 不拉回

    def test_peek_min_duration(self):
        cv = self._cv("clock")
        before = self._t.monotonic()
        cv.peek_pet(0.1)
        self.assertEqual(cv.view, "pet")
        self.assertGreaterEqual(cv._peek_until - before, 0.79)   # 最短借 0.8s


class RealPipelineTests(unittest.TestCase):
    """集成（规范 §9）：内核输出可被真 PetFace Adapter 消费（离屏全链路）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_notify_ends_as_wink_on_real_petface(self):
        from floatisle.ui.compact import PetFace
        p = patch.dict(cfg.data["island"]["living"], {"life": {"enabled": True}})
        p.start()
        self.addCleanup(p.stop)
        pet = PetFace()
        host = LifeHost(face=pet, clock=_Clock())
        host.on_notify({"app": "微信", "kind": "im"})
        self.assertEqual(pet.flash_mood, "wink")           # 事件 → 内核 → 真表情
        self.assertGreater(pet.flash_until, 0.0)
