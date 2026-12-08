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
                                       PRIORITY_SYSTEM, BehaviorDecision,
                                       EmotionState, LifeSnapshot, Personality,
                                       SOURCE_AGENT, SOURCE_ENVIRONMENT,
                                       SOURCE_MEDIA, SOURCE_SYSTEM, SOURCE_USER)
from floatisle.ui.life_host import (BEHAVIOR_FACES, IDLE_FACE_S, KIND_ABSORB_OK,
                                    KIND_AGENT_ERROR,
                                    KIND_AGENT_TURN, KIND_CONTEXT, KIND_MAIL,
                                    KIND_MEDIA_TRACK, KIND_NEAR, KIND_NOTIFY,
                                    KIND_POKE, KIND_STOCK_ALERT, RecentGate,
                                    apply_decision, evt_absorb_ok, evt_agent,
                                    evt_context, evt_mail, evt_media_track,
                                    evt_near, evt_notify, evt_poke,
                                    evt_stock_alert, expression_for, media_key,
                                    modulated_duration, mood_candidates, pick_idle_mood)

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

    def test_strength_scales_intensity(self):
        # G4 完成门「强度」：档位只缩放强度。1.0 保持 None（内核保守口径，
        # 零行为变化）；调低才落具体值 = DEFAULT_INTENSITY(0.5) × strength。
        full = evt_agent("turn_done", {"provider": "c"}, "as1", NOW, strength=1.0)
        self.assertIsNone(full.intensity)
        half = evt_agent("turn_done", {"provider": "c"}, "as2", NOW, strength=0.5)
        self.assertEqual(half.intensity, 0.25)
        zero = evt_agent("turn_done", {"provider": "c"}, "as3", NOW, strength=0.0)
        self.assertEqual(zero.intensity, 0.0)

    def test_unknown_kind_ignored(self):
        self.assertIsNone(evt_agent("session_started", {}, "a4", NOW))

    def test_provider_context(self):
        e = evt_agent("turn_done", {"provider": "claude", "tokens": "12k"}, "a5", NOW)
        self.assertEqual(_dict_of(e), (("provider", "claude"),))   # tokens 不进 context

    # ---------------- G4 R4：匿名会话标识 + 30s 过期 ----------------
    def test_session_hash_and_ttl(self):
        e = evt_agent("turn_done", {"provider": "cursor", "session": "ab12cd34",
                                    "title": "不该进来的标题"}, "a6", NOW)
        self.assertIn(("session", "ab12cd34"), _dict_of(e))
        self.assertNotIn("title", dict(_dict_of(e)))               # 标题不进情绪系统
        self.assertEqual(e.expires_at, NOW + 30.0)

    def test_error_without_session_still_has_ttl(self):
        e = evt_agent("error", {"provider": "dsh"}, "a7", NOW)
        self.assertEqual(_dict_of(e), (("provider", "dsh"),))      # 无 session 就不带
        self.assertEqual(e.expires_at, NOW + 30.0)

    def test_ttl_only_carries_when_positive(self):
        # expires_at=None 路径不受影响：其它事件源不因为这次签名扩展而改变
        e = evt_notify({"app": "微信", "kind": "im"}, "a8", NOW)
        self.assertIsNone(e.expires_at)


class AgentRhythmTests(unittest.TestCase):
    """G4 R3：轮次 → 「持续工作」摘要的聚合口径（拍板 2026-12-08）。"""

    def setUp(self):
        from floatisle.ui.life_host import AgentRhythm
        self.r = AgentRhythm()

    def _turn(self, provider="cursor", t=None, session=""):
        return self.r.observe("turn_done", provider, 1000.0 + t if t is not None
                              else 1000.0, session=session)

    def test_below_threshold_no_summary(self):
        self.assertIsNone(self._turn(t=0))
        self.assertIsNone(self._turn(t=60))

    def test_third_turn_reports_once_per_burst(self):
        self.assertIsNone(self._turn(t=0))
        self.assertIsNone(self._turn(t=60))
        self.assertEqual(self._turn(t=120), ("cursor", 3, 2.0))
        self.assertIsNone(self._turn(t=180))                 # 波延续：不重报
        self.assertIsNone(self._turn(t=240))

    def test_providers_accounted_separately(self):
        self.assertIsNone(self._turn("claude", t=0))
        self.assertIsNone(self._turn("cursor", t=10))
        self.assertIsNone(self._turn("claude", t=20))
        self.assertIsNone(self._turn("cursor", t=30))
        self.assertEqual(self._turn("claude", t=40), ("claude", 3, 40 / 60.0))
        self.assertEqual(self._turn("cursor", t=50), ("cursor", 3, 40 / 60.0))

    def test_sessions_accounted_separately(self):
        # G4 复审（2026-12-08）：Claude 三个不同会话各完成一轮 ≠ 持续工作，
        # 同一会话连续三轮才算——分账键是「提供方 + 会话」
        self.assertIsNone(self._turn(t=0, session="s1"))
        self.assertIsNone(self._turn(t=10, session="s2"))
        self.assertIsNone(self._turn(t=20, session="s3"))
        self.assertIsNone(self._turn(t=30, session="s1"))
        self.assertIsNone(self._turn(t=40, session="s2"))      # s2 第 2 轮
        self.assertEqual(self._turn(t=50, session="s1"), ("cursor", 3, 50 / 60.0))
        self.assertIsNone(self._turn(t=60, session="s3"))      # s3 才第 2 轮：不报
        self.assertEqual(self._turn(t=70, session="s2"),
                         ("cursor", 3, 60 / 60.0))             # s2 自己攒出独立一波

    def test_full_window_aging_rearms(self):
        for t in (0, 60, 120):
            self._turn(t=t)
        # 20 分钟无产出：整窗老化，新的一波重新攒
        self.assertIsNone(self._turn(t=1300))
        self.assertIsNone(self._turn(t=1360))
        self.assertEqual(self._turn(t=1420), ("cursor", 3, 2.0))

    def test_partial_aging_does_not_double_report(self):
        for t in (0, 10, 20, 30):
            self._turn(t=t)                                  # 第 3 轮已报过
        # 最老一条老化出去后仍是同一波延续：不重报
        self.assertIsNone(self._turn(t=1210))

    def test_error_and_empty_provider_ignored(self):
        self.assertIsNone(self.r.observe("error", "cursor", 1000.0))
        self.assertIsNone(self.r.observe("turn_done", "", 1000.0))
        self.assertIsNone(self.r.observe("turn_done", "cursor", 1000.0))
        self.assertIsNone(self.r.observe("turn_done", "cursor", 1000.0))
        # error 不进账：再多的 error 也补不齐阈值，第 3 轮真轮次才报
        self.assertIsNone(self.r.observe("error", "cursor", 1000.0))
        self.assertEqual(self.r.observe("turn_done", "cursor", 1060.0),
                         ("cursor", 3, 1.0))

    def test_reset_clears_accounts(self):
        self._turn(t=0)
        self._turn(t=60)
        self.r.reset()
        self.assertIsNone(self._turn(t=120))                 # 只剩 1 轮，不够阈值


class UserEventTests(unittest.TestCase):
    def test_absorb_success_high_confidence(self):
        e = evt_absorb_ok("b1", NOW)
        self.assertEqual((e.source, e.kind), (SOURCE_USER, KIND_ABSORB_OK))
        self.assertEqual((e.intensity, e.confidence), (1.0, 1.0))

    def test_near(self):
        e = evt_near("b2", NOW)
        self.assertEqual((e.source, e.kind), (SOURCE_USER, KIND_NEAR))
        self.assertIsNone(e.intensity)

    def test_poke_fields(self):
        # G5 T2：主动互动比靠近强（0.7/0.9），比吞噬（1.0/1.0）轻
        e = evt_poke("b4", NOW)
        self.assertEqual((e.source, e.kind), (SOURCE_USER, KIND_POKE))
        self.assertEqual((e.intensity, e.confidence), (0.7, 0.9))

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


def _snap(v=0.0, a=0.0, c=0.0, soc=0.5, cur=0.5, calm=0.5, play=0.5) -> LifeSnapshot:
    """情绪快照构造器：默认全中性（人格 0.5）。"""
    return LifeSnapshot.from_state(EmotionState(v, a, c),
                                   Personality(sociability=soc, curiosity=cur,
                                               calmness=calm, playfulness=play), 0.0)


def _mood_tally(kind: str, snap: LifeSnapshot, rounds: int = 200) -> dict:
    """固定种子序列穷举：统计候选表情出现次数（分布断言用）。"""
    tally: dict = {}
    for seed in range(rounds):
        mood, _dur = expression_for(_dec(kind), snap, random.Random(seed))
        tally[mood] = tally.get(mood, 0) + 1
    return tally


class EmotionExpressionTests(unittest.TestCase):
    """G2.2 T1：情绪调制——同一行为在不同情绪背景下有不同但合理的表达。

    全部走 expression_for / mood_candidates / modulated_duration 纯函数，
    固定种子穷举 ⇒ 结果逐运行可复现（规范 T1 验收第 2 条）。
    """

    def test_system_ack_uses_interaction_pool(self):
        """G2.2 真机反馈：系统提醒（PRIORITY_SYSTEM）走「交互感」池，不套情绪脸。"""
        snap = _snap()
        self.assertTrue({m for m, _ in mood_candidates(BEHAVIOR_ACKNOWLEDGE, snap,
                                                       PRIORITY_SYSTEM)} <= LEADS_POOL)
        for seed in range(40):
            mood, dur = expression_for(
                _dec(BEHAVIOR_ACKNOWLEDGE, priority=PRIORITY_SYSTEM),
                snap, random.Random(seed))
            self.assertIn(mood, LEADS_POOL)
            self.assertGreaterEqual(dur, 0.6)
            self.assertLessEqual(dur, 3.2)

    def test_user_ack_keeps_emotion_pool(self):
        """吞噬（PRIORITY_USER）不吃到交互池：情绪池语义保持不变。"""
        moods = {m for m, _ in mood_candidates(BEHAVIOR_ACKNOWLEDGE, _snap(), 1)}
        self.assertIn("shy", moods)
        self.assertIn("pout", moods)
        mood, _d = expression_for(_dec(BEHAVIOR_ACKNOWLEDGE, priority=1),
                                  _snap(), random.Random(5))
        self.assertIn(mood, ACK_POOL)

    def test_t4_gaps_eager_and_down_in_pools(self):
        """T4 补缺：期待进好奇池、失落进安抚池与待机紧张组（白名单测试兜底 flash）。"""
        self.assertIn("eager", {m for m, _ in mood_candidates(BEHAVIOR_CURIOUS, _snap())})
        self.assertIn("down", {m for m, _ in mood_candidates(BEHAVIOR_COMFORT, _snap())})
        from floatisle.ui.life_host import _IDLE_TENSE
        self.assertIn("down", _IDLE_TENSE)

    def test_neutral_majority_base_mood(self):
        """中性快照下基准表情仍占主导（情绪是变奏，不是换剧本）。"""
        tally = _mood_tally(BEHAVIOR_ACKNOWLEDGE, _snap())
        self.assertGreater(tally.get("wink", 0), 120)          # 200 局中 ≥60%

    def test_valence_shifts_acknowledge(self):
        """愉悦背景推向开心系，不悦背景才会出现嘟嘴。"""
        up = _mood_tally(BEHAVIOR_ACKNOWLEDGE, _snap(v=0.9))
        down = _mood_tally(BEHAVIOR_ACKNOWLEDGE, _snap(v=-0.9))
        pos_up = up.get("happy", 0) + up.get("love", 0) + up.get("star", 0)
        pos_down = down.get("happy", 0) + down.get("love", 0) + down.get("star", 0)
        self.assertGreater(pos_up, pos_down)
        self.assertEqual(down.get("pout", 0) > 0, True)        # 负效价才见嘟嘴
        self.assertEqual(up.get("pout", 0), 0)                 # 正效价权重为 0，不该出现

    def test_low_comfort_biases_shy(self):
        """紧张（低舒适）时回应里混入谨慎的害羞。"""
        tally = _mood_tally(BEHAVIOR_ACKNOWLEDGE, _snap(c=-0.9))
        self.assertGreater(tally.get("shy", 0), 15)

    def test_curiosity_boosts_curious_weight(self):
        weights_hi = dict(mood_candidates(BEHAVIOR_CURIOUS, _snap(cur=1.0)))
        weights_lo = dict(mood_candidates(BEHAVIOR_CURIOUS, _snap(cur=0.0)))
        self.assertGreater(weights_hi["curious"], weights_lo["curious"])

    def test_playfulness_boosts_playful_weight(self):
        hi = dict(mood_candidates(BEHAVIOR_CELEBRATE, _snap(play=1.0)))["playful"]
        lo = dict(mood_candidates(BEHAVIOR_CELEBRATE, _snap(play=0.0)))["playful"]
        self.assertGreater(hi, lo)

    def test_rest_low_arousal_sleepy(self):
        """低唤醒的休息倾向 → 打哈欠 / 睡 / 伸懒腰占绝对主导。"""
        tally = _mood_tally(BEHAVIOR_REST, _snap(a=-0.9))
        sleepy = tally.get("yawn", 0) + tally.get("sleep", 0) + tally.get("stretch", 0)
        self.assertGreater(sleepy, 170)                        # 200 局中 ≥85%

    def test_duration_neutral_equals_base(self):
        for kind, (_m, base) in BEHAVIOR_FACES.items():
            self.assertEqual(modulated_duration(kind, _snap(), 0.5), base)

    def test_duration_arousal_and_calmness(self):
        base = BEHAVIOR_FACES[BEHAVIOR_ACKNOWLEDGE][1]
        self.assertLess(modulated_duration(BEHAVIOR_ACKNOWLEDGE, _snap(a=0.9)), base)
        rest_base = BEHAVIOR_FACES[BEHAVIOR_REST][1]
        long = modulated_duration(BEHAVIOR_REST, _snap(a=-0.9, calm=1.0), 1.0)
        self.assertGreater(long, rest_base)

    def test_duration_clamped_all_kinds(self):
        """边界输入（±1 / 人格 0 与 1 / 强度 0 与 1）不越 [0.6, 3.2] 界。"""
        for kind in BEHAVIOR_FACES:
            for calm in (0.0, 1.0):
                for inten in (0.0, 1.0):
                    for a in (-1.0, 1.0):
                        d = modulated_duration(kind, _snap(a=a, calm=calm), inten)
                        self.assertGreaterEqual(d, 0.6, f"{kind}/{a}/{calm}/{inten}")
                        self.assertLessEqual(d, 3.2, f"{kind}/{a}/{calm}/{inten}")

    def test_deterministic_same_seed_same_pick(self):
        for kind in BEHAVIOR_FACES:
            for snap in (_snap(v=0.8), _snap(a=-0.8), _snap(c=-0.8)):
                first = expression_for(_dec(kind), snap, random.Random(7))
                second = expression_for(_dec(kind), snap, random.Random(7))
                self.assertEqual(first, second, kind)

    def test_snap_none_falls_back_to_g2_mapping(self):
        for kind, (mood, dur) in BEHAVIOR_FACES.items():
            self.assertEqual(expression_for(_dec(kind), None), (mood, dur))
        self.assertEqual(expression_for(_dec(BEHAVIOR_IDLE_VARIATION), None),
                         ("", IDLE_FACE_S))                    # 待机由调用方 pick_idle_mood 兜底

    def test_idle_variation_uses_moods_and_avoids_current(self):
        moods = ("happy", "wink", "sleep")
        for seed in range(50):
            mood, _d = expression_for(_dec(BEHAVIOR_IDLE_VARIATION), _snap(v=0.9),
                                      random.Random(seed), moods=moods,
                                      current_mood="wink")
            self.assertIn(mood, ("happy", "sleep"))
            self.assertNotEqual(mood, "wink")                  # 避开当前表情
        up = sum(expression_for(_dec(BEHAVIOR_IDLE_VARIATION), _snap(v=0.9),
                                random.Random(s), moods=moods,
                                current_mood="wink")[0] == "happy" for s in range(200))
        self.assertGreater(up, 120)                            # 正效价待机偏向开心系

    def test_idle_pool_playfulness_boosts_impish(self):
        """G2.2 T2：顽皮人格把待机轮换往调皮系（playful/smug/wink）推。"""
        moods = ("playful", "sleep", "curious", "content")
        up = sum(expression_for(_dec(BEHAVIOR_IDLE_VARIATION), _snap(play=1.0),
                                random.Random(s), moods=moods,
                                current_mood="")[0] == "playful" for s in range(200))
        down = sum(expression_for(_dec(BEHAVIOR_IDLE_VARIATION), _snap(play=0.0),
                                  random.Random(s), moods=moods,
                                  current_mood="")[0] == "playful" for s in range(200))
        self.assertGreater(up, down)
        self.assertGreater(up, 60)                         # 顽皮拉满时过半偏调皮

    def test_apply_decision_with_snapshot_and_without(self):
        face = _FakeFace()
        apply_decision(_dec(BEHAVIOR_ACKNOWLEDGE), face, snap=_snap(), rng=random.Random(3))
        self.assertEqual(len(face.flashed), 1)
        self.assertIn(face.flashed[0][0], ACK_POOL)
        legacy = _FakeFace()
        apply_decision(_dec(BEHAVIOR_ACKNOWLEDGE), legacy)     # 无快照 = G2 固定映射
        self.assertEqual(legacy.flashed, [("wink", 1.2)])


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

    def test_all_emotion_candidates_are_flashable(self):
        """G2.2 T1：情绪候选池在任何情绪角落挑出的表情都必须能被 flash() 接受。"""
        from floatisle.ui.compact import FLASH_MOODS, REST_MOODS, PetFace
        allowed = set(PetFace.MOODS) | set(FLASH_MOODS) | set(REST_MOODS)
        kinds = [BEHAVIOR_ACKNOWLEDGE, BEHAVIOR_CURIOUS, BEHAVIOR_CELEBRATE,
                 BEHAVIOR_COMFORT, BEHAVIOR_REST]
        for kind in kinds:
            for v in (-1.0, -0.3, 0.0, 0.3, 1.0):
                for a in (-1.0, 0.0, 1.0):
                    for c in (-1.0, 0.0, 1.0):
                        snap = _snap(v=v, a=a, c=c)
                        for mood, w in mood_candidates(kind, snap):
                            self.assertGreaterEqual(w, 0.0, f"{kind}/{mood} 权重为负")
                            self.assertIn(mood, allowed,
                                          f"{kind} 候选 {mood!r} 在白名单外")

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
                                    GATE_POKE_S, LifeHost)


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


# G2.2 T1：宿主路径的表情按内核情绪快照加权抽选（expression_for），不再是
# BEHAVIOR_FACES 一对一——宿主路径断言「表情 ∈ 该行为候选池、时长在夹紧区间」；
# 精确 (mood, dur) 断言只属于无快照的 apply_decision 直调路径（ApplyDecisionTests）。
ACK_POOL = frozenset({"wink", "happy", "love", "star", "shy", "relieved", "pout"})
CURIOUS_POOL = frozenset({"curious", "star", "confused", "playful", "eager",
                          "squint", "shy"})
# 系统提醒（PRIORITY_SYSTEM）的「交互感」池（G2.2 真机反馈）：探头看/亮眼/来劲，
# 不再套害羞/嘟嘴这类情绪脸；吞噬（PRIORITY_USER）保持 ACK_POOL 不变
LEADS_POOL = frozenset({"curious", "star", "happy", "playful", "wink", "love"})


def _pool_flash(case, face, pool, times=1):
    """宿主路径断言：次数、每个表情都在候选池里、时长被夹在 [0.6, 3.2] 秒。"""
    case.assertEqual(len(face.flashed), times)
    for mood, dur in face.flashed:
        case.assertIn(mood, pool)
        case.assertGreaterEqual(dur, 0.6)
        case.assertLessEqual(dur, 3.2)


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
        # 固定种子：表情抽选随机源与内核同种子 ⇒ 断言逐运行可复现
        kw.setdefault("seed", 2026)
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

    def test_a1_personality_is_host_default(self):
        """T4：宿主不传人格时用 A1 初始倾向（内核默认全 0.5 不动）。"""
        p = self._host()._core.snapshot().personality
        self.assertAlmostEqual(p.sociability, 0.75)
        self.assertAlmostEqual(p.curiosity, 0.80)
        self.assertAlmostEqual(p.calmness, 0.45)
        self.assertAlmostEqual(p.playfulness, 0.70)

    def test_personality_param_overrides_default(self):
        """显式传 Personality() 可回到中性内核默认（校准入口生效）。"""
        p = self._host(personality=Personality())._core.snapshot().personality
        self.assertAlmostEqual(p.sociability, 0.5)
        self.assertAlmostEqual(p.curiosity, 0.5)

    # ---------------- 事件槽 ----------------
    def test_notify_flashes_both_faces_no_bump(self):
        host = self._host()
        host.on_notify({"app": "微信", "kind": "im"})
        _pool_flash(self, self.face, LEADS_POOL)
        _pool_flash(self, self.home, LEADS_POOL)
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
        _pool_flash(self, self.face, LEADS_POOL)

    def test_stock_alert_flashes(self):
        host = self._host()
        host.on_stock_alert({"code": "sh000001", "name": "上证", "pct": 3.5})
        _pool_flash(self, self.face, LEADS_POOL)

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
        _pool_flash(self, self.face, CURIOUS_POOL)

    def test_absorb_failure_skipped_success_acknowledges(self):
        host = self._host()
        host.on_absorb("clip", False)
        self.assertEqual((self.face.flashed, self.living.bumps), ([], 0))
        self.clk.advance(1)
        host.on_absorb("clip", True)
        _pool_flash(self, self.face, ACK_POOL)                 # user 来源 → acknowledge
        _pool_flash(self, self.home, ACK_POOL)
        self.assertEqual(self.living.bumps, 0)                 # celebrate 才鼓，acknowledge 不鼓

    def test_near_gate(self):
        host = self._host()
        host.on_near()
        host.on_near()                                     # 60s 内反复凑近只认第一次
        self.assertEqual(len(self.face.flashed), 1)
        self.clk.advance(GATE_NEAR_S + 1)
        host.on_near()
        self.assertEqual(len(self.face.flashed), 2)

    def test_poke_gate_and_disabled(self):
        # G5 T2：戳合并窗防连点刷屏；总开关关掉整条安静
        host = self._host()
        with patch.object(host, "_feed") as feed:
            host.on_poke()
            host.on_poke()                                 # 15s 窗内连点：吞
            self.assertEqual(feed.call_count, 1)
            self.clk.advance(GATE_POKE_S + 1)
            host.on_poke()
            self.assertEqual(feed.call_count, 2)
            evt = feed.call_args_list[0].args[0]
            self.assertEqual((evt.source, evt.kind), (SOURCE_USER, "interaction.poke"))
        cfg.data["island"]["living"]["life"]["enabled"] = False
        with patch.object(host, "_feed") as feed:
            host.on_poke()
            self.assertEqual(feed.call_count, 0)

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
        self.assertEqual(len(self.face.flashed), 2)
        self.assertIn(self.face.flashed[0][0], LEADS_POOL)    # notify → 交互感候选池
        self.assertIn(self.face.flashed[1][0], CURIOUS_POOL)   # agent turn_done → curious 候选池
        for _mood, dur in self.face.flashed:
            self.assertGreaterEqual(dur, 0.6)
            self.assertLessEqual(dur, 3.2)

    def test_strip_blocks_face_until_revealed(self):
        """集成（规范 §9）：细边时表情不演，出细边后下一次照常（无排队回放）。"""
        self.living._strip = True
        host = self._host()
        host.on_notify({"app": "a", "kind": "im"})
        self.assertEqual(self.face.flashed, [])
        self.clk.advance(GATE_NOTIFY_S + 1)
        self.living._strip = False
        host.on_notify({"app": "b", "kind": "im"})
        _pool_flash(self, self.face, LEADS_POOL)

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
        _pool_flash(self, self.face, LEADS_POOL)               # 表情照演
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

    def test_agent_gate_key_includes_session(self):
        # G4 复审（2026-12-08）：同一会话 10s 内的重复是噪声，不同会话各自是
        # 事实（G2.1 语义键原则延伸到会话粒度）
        host = self._host()
        with patch.object(host, "_feed") as feed:
            host.on_agent("turn_done", {"provider": "claude", "session": "a"})
            host.on_agent("turn_done", {"provider": "claude", "session": "a"})  # 同会话：吞
            host.on_agent("turn_done", {"provider": "claude", "session": "b"})  # 不同会话：放行
            self.assertEqual(feed.call_count, 2)

    def test_agent_summary_context_carries_session(self):
        host = self._host()
        with patch.object(host, "_feed") as feed:
            for _ in range(3):
                host.on_agent("turn_done", {"provider": "cursor", "session": "ab12"})
            evt = next(c.args[0] for c in feed.call_args_list
                       if c.args[0].kind == "agent.activity")
            ctx = dict(evt.context or ())
            self.assertEqual(ctx["session"], "ab12")
            self.assertEqual(ctx["turns"], "3")

    # ---------------- G4：节奏摘要（R3）与独立开关（R5） ----------------
    def test_agent_influence_defaults_on(self):
        # fixture 的 life 节点没有 agent_influence 键：旧配置默认开
        self.assertTrue(self._host().agent_influence())

    def test_agent_rhythm_summary_fed_on_third_turn(self):
        host = self._host()
        with patch.object(host, "_feed") as feed:
            for _ in range(3):
                host.on_agent("turn_done", {"provider": "cursor"})
            kinds = [c.args[0].kind for c in feed.call_args_list]
            self.assertEqual(kinds.count("agent.turn_done"), 1)   # 同窗吞掉两条
            self.assertEqual(kinds.count("agent.activity"), 1)    # 一波至多一条
            evt = next(c.args[0] for c in feed.call_args_list
                       if c.args[0].kind == "agent.activity")
            self.assertEqual(dict(evt.context or ())["turns"], "3")
            self.assertEqual(evt.intensity, 0.7)                  # 持续工作 ≠ 孤立一轮

    def test_agent_influence_off_blocks_and_resets(self):
        host = self._host()
        life = cfg.data["island"]["living"]["life"]
        with patch.object(host, "_feed") as feed:
            host.on_agent("turn_done", {"provider": "cursor"})
            host.on_agent("turn_done", {"provider": "cursor"})
            life["agent_influence"] = False
            host.on_agent("turn_done", {"provider": "cursor"})    # 开关关：不喂 + 清账
            self.assertEqual(feed.call_count, 1)
            # 重开后旧账已清：从零攒不够阈值，不出摘要
            life["agent_influence"] = True
            host.on_agent("turn_done", {"provider": "cursor"})
            host.on_agent("turn_done", {"provider": "cursor"})
            kinds = [c.args[0].kind for c in feed.call_args_list]
            self.assertNotIn("agent.activity", kinds)

    def test_agent_strength_scales_summary_and_events(self):
        # 强度档（G4 完成门）：摘要 0.7×s、原始事件 0.5×s，事实与节奏不变
        host = self._host()
        life = cfg.data["island"]["living"]["life"]
        life["agent_strength"] = 0.5
        self.assertEqual(host.agent_strength(), 0.5)
        with patch.object(host, "_feed") as feed:
            for _ in range(3):
                host.on_agent("turn_done", {"provider": "cursor"})
            evt = next(c.args[0] for c in feed.call_args_list
                       if c.args[0].kind == "agent.activity")
            self.assertEqual(evt.intensity, 0.35)          # 0.7 × 0.5
            raw = next(c.args[0] for c in feed.call_args_list
                       if c.args[0].kind == "agent.turn_done")
            self.assertEqual(raw.intensity, 0.25)          # 0.5 × 0.5

    def test_agent_strength_zero_silences_and_clears(self):
        host = self._host()
        life = cfg.data["island"]["living"]["life"]
        with patch.object(host, "_feed") as feed:
            host.on_agent("turn_done", {"provider": "cursor"})
            host.on_agent("turn_done", {"provider": "cursor"})
            life["agent_strength"] = 0.0
            host.on_agent("turn_done", {"provider": "cursor"})   # 强度归零：不喂 + 清账
            self.assertEqual(feed.call_count, 1)
            life["agent_strength"] = 1.0
            host.on_agent("turn_done", {"provider": "cursor"})
            host.on_agent("turn_done", {"provider": "cursor"})
            kinds = [c.args[0].kind for c in feed.call_args_list]
            self.assertNotIn("agent.activity", kinds)            # 旧账没带回来

    def test_agent_strength_clamped(self):
        host = self._host()
        life = cfg.data["island"]["living"]["life"]
        life["agent_strength"] = 2.0
        self.assertEqual(host.agent_strength(), 1.0)
        life["agent_strength"] = -0.5
        self.assertEqual(host.agent_strength(), 0.0)
        life["agent_strength"] = "垃圾"
        self.assertEqual(host.agent_strength(), 1.0)             # 非法值回默认观感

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
        _pool_flash(self, self.face, LEADS_POOL)
        self._set_enabled(False)
        host.reload()
        self.assertAlmostEqual(host._core.emotions.valence, 0.0)   # 内核复位
        self.assertFalse(host._timer.isActive())
        self.assertIsNone(host._track_key)                          # 曲目身份丢弃
        self._set_enabled(True)
        host.reload()
        self.assertTrue(host._timer.isActive())
        host.on_notify({"app": "a", "kind": "im"})                  # 新窗新内核：立刻再演
        _pool_flash(self, self.face, LEADS_POOL, times=2)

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

    def test_pet_view_marks_moment_without_borrow(self):
        # G4 反馈修正：本来就在形象视图也记下时刻——直显气泡会盖住 pet 视图，
        # 脸要靠 _peek_until 在气泡图标位陪演；但没借就不拉走用户自己的视图。
        cv = self._cv("pet")
        cv.peek_pet(2.5)
        self.assertEqual(cv.view, "pet")                       # 不切视图
        self.assertEqual(cv._peek_prev, "")                    # 没借：到期不动视图
        self.assertGreater(cv._peek_until, 0.0)                # 时刻记下了
        cv._peek_until -= 10.0
        cv.mode()
        self.assertEqual((cv.view, cv._peek_until), ("pet", 0.0))   # 只清时刻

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

    def test_face_accompanies_plain_bubble_during_peek(self):
        # G4 反馈修正：直显气泡期间表情时刻照样看得见——脸画在气泡图标位
        # （mode() 仍是 activity，气泡不被打断；busy() 因脸在演而要帧）
        cv = self._cv("clock")
        cv.show_activity({"title": "标题", "sub": "副标题", "glyph": "!"}, 6.0)
        cv._view_t -= 10.0                        # 拨过入场动画预算
        cv.activity["start"] -= 10.0
        self.assertFalse(cv.busy())               # 静态气泡稳定期不要帧
        cv.peek_pet(2.5)                          # 表情时刻撞上气泡
        self.assertEqual(cv.mode(), "activity")   # 气泡照常显示
        self.assertEqual(cv._peek_until, cv.activity["until"])   # 联动：陪完整场
        self.assertTrue(cv.busy())                # 脸在演：要帧
        cv._peek_until -= 10.0                    # 表情演完
        cv.mode()
        self.assertFalse(cv.busy())               # 回到静态气泡

    def test_face_accompanies_bubble_in_pet_view(self):
        # 用户停在形象视图时 peek_pet 只记时刻不借视图（G4 反馈修正）：
        # 气泡照样弹，脸照样陪演，到期视图仍是用户选的 pet。
        cv = self._cv("pet")
        cv.show_activity({"title": "标题", "sub": "副标题", "glyph": "!"}, 6.0)
        cv._view_t -= 10.0
        cv.activity["start"] -= 10.0
        self.assertFalse(cv.busy())
        cv.peek_pet(2.5)
        self.assertEqual(cv.mode(), "activity")   # 气泡照常显示
        self.assertEqual(cv._peek_until, cv.activity["until"])   # 联动：陪完整场
        self.assertTrue(cv.busy())                # 脸在演：要帧
        cv._peek_until -= 10.0
        cv.mode()
        self.assertEqual(cv.view, "pet")          # 用户视图没被拉走
        self.assertFalse(cv.busy())

    def test_new_bubble_extends_running_face_moment(self):
        # 联动（G4 反馈 2026-12-08）：表情时刻先起、气泡后弹（或合并刷新），
        # 脸跟着新气泡演到最后；更短的替换气泡不反过来砍表情寿命。
        cv = self._cv("clock")
        cv.peek_pet(2.5)                          # 先有表情时刻
        until0 = cv._peek_until
        cv.show_activity({"title": "标题", "glyph": "!"}, 6.0)
        self.assertEqual(cv._peek_until, cv.activity["until"])
        self.assertGreater(cv._peek_until, until0)
        until1 = cv._peek_until
        cv.show_activity({"title": "换一条", "glyph": "!"}, 1.0)
        self.assertEqual(cv._peek_until, until1)  # 只延长不缩短


class RealPipelineTests(unittest.TestCase):
    """集成（规范 §9）：内核输出可被真 PetFace Adapter 消费（离屏全链路）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_notify_ends_in_interaction_pool_on_real_petface(self):
        from floatisle.ui.compact import PetFace
        p = patch.dict(cfg.data["island"]["living"], {"life": {"enabled": True}})
        p.start()
        self.addCleanup(p.stop)
        pet = PetFace()
        host = LifeHost(face=pet, clock=_Clock(), seed=2026)
        host.on_notify({"app": "微信", "kind": "im"})
        self.assertIn(pet.flash_mood, LEADS_POOL)          # 事件 → 内核 → 交互感表情
        self.assertGreater(pet.flash_until, 0.0)
