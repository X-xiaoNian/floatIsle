# -*- coding: utf-8 -*-
"""表情小剧场（Pet Life 2.0 第一批）：剧本、PetFace 生命周期、排期口与宿主分派。

钉住任务书验收点：
- 三场小剧场能正常启动与结束，表情序列按剧本推进；
- 同一张脸同一时间至多一场；
- flash / surprise / 靠近等更高优先级表现能打断，打断后立即恢复普通决策链；
- 窗口不可见（无帧）时剧场冻结不空转，恢复可见后过期自愈，不留后台任务；
- 异常（剧本损坏 / 步进异常）当场清场，不留残相；
- 排期口（同名冷却 / 全局间隔 / 概率 / 深夜窗）逐门可测；
- 宿主分派只升级自主决策与 G4 R3 摘要，替身脸与高优先级事件路径零变化。
"""
import os
import random
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from floatisle.core.config import cfg  # noqa: E402
from floatisle.core.life.model import (BEHAVIOR_CURIOUS, BEHAVIOR_IDLE_VARIATION,  # noqa: E402
                                       BEHAVIOR_REST, BehaviorDecision,
                                       PRIORITY_IDLE)
from floatisle.ui.compact import PetFace  # noqa: E402
from floatisle.ui.life_host import LifeHost, _night_hour  # noqa: E402
from floatisle.ui.skits import (BUSY_PAD_S, NIGHT_GAP_S, SKIT_BUILDERS,  # noqa: E402
                                SKIT_GLOBAL_GAP_S, SKIT_JOY, SKIT_NAME_GAP_S,
                                SKIT_PEEK, SKIT_SLEEPY, SkitDirector,
                                _joy_script, _peek_script, build_script)

# 与 tests/test_life_host.py 的 CURIOUS_POOL 同口径（内核 agent→curious 候选池）
CURIOUS_POOL = frozenset({"curious", "star", "confused", "playful", "eager",
                          "squint", "shy"})
SCRIPT_MOODS = frozenset({"default", "surprise", "bored", "yawn", "sleep",
                          "laugh", "excited", "star", "happy"})


def paint_pet(face: PetFace, w: int = 120, h: int = 60) -> None:
    img = QtGui.QImage(w, h, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QtGui.QColor(0, 0, 0, 255))
    p = QtGui.QPainter(img)
    try:
        face.paint(p, w / 2, h / 2, 1.0, 1.0)
    finally:
        p.end()


def _dec(kind: str, priority: int = PRIORITY_IDLE) -> BehaviorDecision:
    return BehaviorDecision(kind=kind, priority=priority, created_at=100.0)


class ScriptTests(unittest.TestCase):
    """剧本生成：表情可画、时长在区间内、同种子可复现、节奏有随机性。"""

    def test_registry_covers_three_skits(self):
        self.assertEqual(set(SKIT_BUILDERS), {SKIT_PEEK, SKIT_SLEEPY, SKIT_JOY})

    def test_duration_bounds_and_paintable_moods(self):
        for name in SKIT_BUILDERS:
            for seed in range(8):
                raw = SKIT_BUILDERS[name](random.Random(seed))
                concrete = build_script(name, random.Random(seed))
                self.assertGreaterEqual(len(raw), 3, name)
                self.assertEqual(len(raw), len(concrete), name)
                for (mood, look, lo, hi), (mood2, look2, end) in zip(raw, concrete):
                    self.assertEqual(mood, mood2)
                    self.assertIn(mood, SCRIPT_MOODS, name)
                    self.assertLessEqual(lo, hi)
                    if look is not None:
                        self.assertEqual(len(look), 2)
                for i in range(1, len(concrete)):
                    d = concrete[i][2] - concrete[i - 1][2]
                    self.assertGreaterEqual(d, raw[i][2] - 1e-6, (name, i))
                    self.assertLessEqual(d, raw[i][3] + 1e-6, (name, i))

    def test_same_seed_same_schedule(self):
        a = build_script(SKIT_PEEK, random.Random(11))
        b = build_script(SKIT_PEEK, random.Random(11))
        self.assertEqual([s[0] for s in a], [s[0] for s in b])
        da = [y[2] - x[2] for x, y in zip(a, a[1:])]
        db = [y[2] - x[2] for x, y in zip(b, b[1:])]
        self.assertEqual(da, db)

    def test_rhythm_varies_between_runs(self):
        signs = set()
        joy_picks = set()
        for seed in range(24):
            signs.add("l" if _peek_script(random.Random(seed))[0][1][0] < 0 else "r")
            joy_picks.add(_joy_script(random.Random(seed))[1][0])
        self.assertEqual(signs, {"l", "r"}, "偷偷观察该有时先看左、有时先看右")
        self.assertGreaterEqual(len(joy_picks), 2, "突然开心的开心款该有轮换")


class PetFaceSkitTests(unittest.TestCase):
    """PetFace 生命周期：启动 / 推进 / 结束 / 打断 / 冻结自愈 / 清场。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def test_start_reject_second_and_unknown(self):
        face = PetFace()
        self.assertTrue(face.start_skit(SKIT_PEEK, rng=random.Random(3)))
        self.assertFalse(face.start_skit(SKIT_JOY, rng=random.Random(3)),
                         "同刻至多一场")
        self.assertEqual(face._skit_name, SKIT_PEEK)
        self.assertFalse(face.start_skit("不存在的剧", rng=random.Random(3)))

    def test_peek_plays_moods_in_order_then_ends(self):
        face = PetFace()
        self.assertTrue(face.start_skit(SKIT_PEEK, rng=random.Random(7)))
        raw = SKIT_BUILDERS[SKIT_PEEK](random.Random(7))     # 同种子 → 同剧本
        steps = face._skit_steps
        self.assertEqual([s[0] for s in steps], [r[0] for r in raw])
        look = QtCore.QPointF(0.0, 0.0)
        face.update(look, False, 1.0)
        self.assertEqual(face._m, steps[0][0])
        now = time.monotonic()
        for k in range(1, len(steps)):
            for j in range(k):                    # 已演过的步拨到过去 → 推进到第 k 步
                m, l, _e = steps[j]
                steps[j] = (m, l, now - 1.0)
            face.update(look, False, 1.0)
            self.assertEqual(face._m, steps[k][0], (k, steps))
        face._skit_until = now - 1.0              # 整场到期 → 清场
        face.update(look, False, 1.0)
        self.assertFalse(face.skit_active())
        self.assertIsNone(face._skit_look)
        self.assertEqual(face._m, "default")      # 回到普通待机

    def test_interrupt_by_flash(self):
        face = PetFace()
        face.start_skit(SKIT_PEEK, rng=random.Random(1))
        face.flash("happy", 5.0)                  # 高优先级瞬态（通知 / 休息 / poke 同类）
        face.update(QtCore.QPointF(0, 0), False, 1.0)
        self.assertFalse(face.skit_active(), "flash 必须打断小剧场")
        self.assertEqual((face._m, face.flash_mood), ("happy", "happy"))

    def test_interrupt_by_surprise(self):
        face = PetFace()
        face.start_skit(SKIT_PEEK, rng=random.Random(1))
        face.react()                              # 通知到达的惊讶
        face.update(QtCore.QPointF(0, 0), False, 1.0)
        self.assertFalse(face.skit_active())
        self.assertEqual(face._m, "surprise")

    def test_interrupt_by_near(self):
        face = PetFace()
        face.start_skit(SKIT_PEEK, rng=random.Random(1))
        face.update(QtCore.QPointF(0, 0), True, 1.0)   # 光标靠近
        self.assertFalse(face.skit_active(), "靠近（用户在场）必须打断小剧场")

    def test_look_override_drives_eyes(self):
        face = PetFace()
        self.assertTrue(face.start_skit(SKIT_PEEK, rng=random.Random(7)))
        raw0 = SKIT_BUILDERS[SKIT_PEEK](random.Random(7))[0]
        face.update(QtCore.QPointF(500.0, 0.0), False, 1.0)   # 光标甩远也不跟
        self.assertAlmostEqual(face.ex.target, raw0[1][0], msg="剧场步应覆盖视线目标")
        self.assertFalse(face._wander, "剧场视线不是东张西望漂移")

    def test_sleepy_has_no_look_override(self):
        face = PetFace()
        face.start_skit(SKIT_SLEEPY, rng=random.Random(3))
        face.update(QtCore.QPointF(0, 0), False, 1.0)
        self.assertTrue(face.skit_active())
        self.assertIsNone(face._skit_look)        # 视线交给各表情既有偏置（yawn 低头等）

    def test_stale_skit_heals_after_freeze(self):
        """窗口隐藏（无人调 update）剧场冻结；恢复可见一场 update 内过期自愈。"""
        face = PetFace()
        face.start_skit(SKIT_SLEEPY, rng=random.Random(3))
        face._skit_until = time.monotonic() - 3600.0   # 假装冻结了一小时
        face.update(QtCore.QPointF(0, 0), False, 1.0)
        self.assertFalse(face.skit_active())
        self.assertEqual((face._skit_mood, face._skit_look), ("", None))
        face.update(QtCore.QPointF(0, 0), False, 1.0)  # 随后完全回到常规状态
        self.assertEqual(face._m, "default")

    def test_paint_during_each_skit(self):
        for name in SKIT_BUILDERS:
            face = PetFace()
            self.assertTrue(face.start_skit(name, rng=random.Random(5)))
            face.update(QtCore.QPointF(0, 0), False, 1.0)
            paint_pet(face)                        # 演出中逐帧照画不崩

    def test_same_rng_same_performance(self):
        f1, f2 = PetFace(), PetFace()
        f1.start_skit(SKIT_JOY, rng=random.Random(9))
        f2.start_skit(SKIT_JOY, rng=random.Random(9))
        self.assertEqual([s[0] for s in f1._skit_steps], [s[0] for s in f2._skit_steps])
        d1 = [y[2] - x[2] for x, y in zip(f1._skit_steps, f1._skit_steps[1:])]
        d2 = [y[2] - x[2] for x, y in zip(f2._skit_steps, f2._skit_steps[1:])]
        self.assertEqual(d1, d2)
        self.assertGreater(f1.skit_total(), 0.0)


class _Tick:
    """排期口用的假单调钟。"""

    def __init__(self, t: float = 1000.0):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float):
        self.t += float(s)


class SkitDirectorTests(unittest.TestCase):
    """排期口：在册占用 → 同名冷却 / 全局间隔 → 概率骰子 → 深夜窗 / 复位。"""

    def test_want_probability_and_gates(self):
        clk = _Tick()
        d = SkitDirector(rng=random.Random(5), clock=clk)
        self.assertFalse(d.want(SKIT_PEEK, 0.0), "概率 0 不开")
        self.assertTrue(d.want(SKIT_PEEK, 1.0))
        d.book(SKIT_PEEK, 5.0)
        self.assertTrue(d.busy())
        self.assertFalse(d.want(SKIT_PEEK, 1.0), "在册期间不开下一场")
        clk.advance(BUSY_PAD_S + 6.0)
        self.assertFalse(d.busy())
        self.assertFalse(d.want(SKIT_SLEEPY, 1.0), "全局间隔未过不开别的场")
        clk.advance(SKIT_GLOBAL_GAP_S)
        self.assertTrue(d.want(SKIT_SLEEPY, 1.0))
        self.assertFalse(d.want(SKIT_PEEK, 1.0), "peek 同名冷却 480s 未过")
        clk.advance(SKIT_NAME_GAP_S[SKIT_PEEK])
        self.assertTrue(d.want(SKIT_PEEK, 1.0))

    def test_night_window_and_reset(self):
        clk = _Tick()
        d = SkitDirector(rng=random.Random(1), clock=clk)
        self.assertTrue(d.night_gap_ok())
        d.stamp_night()
        self.assertFalse(d.night_gap_ok(), "深夜加场冷却窗内不再加场")
        clk.advance(NIGHT_GAP_S)
        self.assertTrue(d.night_gap_ok())
        d.book(SKIT_JOY, 3.0)
        d.reset()
        self.assertFalse(d.busy())
        self.assertTrue(d.want(SKIT_JOY, 1.0), "复位后同名冷却清空")
        self.assertTrue(d.night_gap_ok())


class _FakeLiving:
    def __init__(self):
        self.bumps = 0
        self._strip = False

    def bump(self):
        self.bumps += 1

    def wants_strip(self):
        return self._strip

    def moving(self):
        return False


class _StubDirector:
    """宿主分派测试用的排期口替身：want 可钉、记账可见。"""

    def __init__(self, want: bool = True, night_ok: bool = True):
        self._want = want
        self._night_ok = night_ok
        self.booked = []
        self.stamped = 0
        self.resets = 0

    def want(self, name, prob):
        return self._want

    def book(self, name, total_s):
        self.booked.append((name, round(total_s, 2)))

    def night_gap_ok(self):
        return self._night_ok

    def stamp_night(self):
        self.stamped += 1

    def busy(self):
        return False

    def reset(self):
        self.resets += 1


class _FlashOnlyFace:
    """只有 flash 的替身脸：钉住「不支持小剧场就走原 flash 路径」的回退契约。"""

    MOODS = PetFace.MOODS

    def __init__(self):
        self.flash_mood = ""
        self.mood = ""
        self.flashed = []

    def flash(self, mood, duration=1.2):
        self.flash_mood = mood
        self.flashed.append((mood, duration))


class LifeHostSkitTests(unittest.TestCase):
    """宿主分派：自主决策 / G4 摘要升级成小剧场；其余路径零变化。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.clk = _Tick()
        self.living = _FakeLiving()
        self.face = PetFace()
        self.home = PetFace()
        p = patch.dict(cfg.data["island"]["living"], {"life": {"enabled": True}})
        p.start()
        self.addCleanup(p.stop)

    def _host(self, director=None, **kw):
        kw.setdefault("seed", 2026)
        return LifeHost(living=self.living, face=self.face, home_face=self.home,
                        clock=self.clk, skits=director, **kw)

    def _clear_flash(self):
        """真实 flash 挂的是真钟，测试里的虚拟钟推不动它——手动当作已过期。"""
        for f in (self.face, self.home):
            f.flash_mood, f.flash_until = "", 0.0

    def test_autonomous_curious_becomes_peek(self):
        stub = _StubDirector()
        host = self._host(director=stub)
        host._act(_dec(BEHAVIOR_CURIOUS))
        self.assertEqual(self.face._skit_name, SKIT_PEEK)
        self.assertEqual(self.home._skit_name, SKIT_PEEK, "双脸同演一场")
        self.assertEqual(self.face.flash_mood, "", "升级成小剧场就不再单发 flash")
        self.assertEqual(stub.booked[0][0], SKIT_PEEK)
        self.assertGreater(stub.booked[0][1], 0.0)

    def test_rest_to_sleepy_and_idle_to_joy(self):
        host = self._host(director=_StubDirector())
        host._act(_dec(BEHAVIOR_REST))
        self.assertEqual(self.face._skit_name, SKIT_SLEEPY)
        host._act(_dec(BEHAVIOR_IDLE_VARIATION))
        self.assertEqual(self.face._skit_name, SKIT_SLEEPY, "同刻至多一场（脸上拒演第二场）")

    def test_fallthrough_keeps_flash_when_refused(self):
        host = self._host(director=_StubDirector(want=False))
        host._act(_dec(BEHAVIOR_CURIOUS))
        self.assertEqual(self.face._skit_name, "")
        self.assertNotEqual(self.face.flash_mood, "", "排期口拒绝 → 原表情路径")

    def test_event_priority_not_intercepted(self):
        stub = _StubDirector()
        host = self._host(director=stub)
        host.on_notify({"app": "微信", "kind": "im"})
        self.assertEqual(self.face._skit_name, "", "事件驱动的高优先级决策不升级小剧场")
        self.assertNotEqual(self.face.flash_mood, "")
        self.assertEqual(stub.booked, [])

    def test_agent_summary_upgrades_to_joy(self):
        stub = _StubDirector()
        host = self._host(director=stub)
        host.on_agent("turn_done", {"provider": "cursor", "session": "a"})
        self.assertNotEqual(self.face.flash_mood, "")      # 前两轮照旧好奇系
        self._clear_flash()
        self.clk.advance(31)                               # 过 Agent 10s 合并窗与内核 30s 冷却
        host.on_agent("turn_done", {"provider": "cursor", "session": "a"})
        self._clear_flash()
        self.clk.advance(31)
        host.on_agent("turn_done", {"provider": "cursor", "session": "a"})
        self.assertEqual(self.face._skit_name, SKIT_JOY, "G4「持续工作一波」→ 突然开心")
        self.assertEqual(self.home._skit_name, SKIT_JOY)
        self.assertIsNone(host._joy_reason, "摘要事件只消费一次")

    def test_agent_summary_fallthrough_keeps_curious(self):
        host = self._host(director=_StubDirector(want=False))
        host.on_agent("turn_done", {"provider": "cursor", "session": "a"})
        self.clk.advance(31)
        host.on_agent("turn_done", {"provider": "cursor", "session": "a"})
        self.clk.advance(31)
        self._clear_flash()
        host.on_agent("turn_done", {"provider": "cursor", "session": "a"})
        self.assertEqual(self.face._skit_name, "")
        self.assertIn(self.face.flash_mood, CURIOUS_POOL, "拒绝时原好奇表现不回退")
        self.assertIsNone(host._joy_reason)

    def _ticked(self, hour, director):
        host = self._host(director=director)
        with patch("floatisle.ui.life_host._night_hour", return_value=hour), \
                patch.object(host._core, "due_behaviors", return_value=[]):
            host._tick()
        return host

    def test_night_skit_fires_and_daytime_silent(self):
        stub = _StubDirector()
        host = self._ticked(2, stub)                       # 凌晨 2 点
        self.assertEqual(self.face._skit_name, SKIT_SLEEPY, "深夜时段加演困困了")
        self.assertEqual(stub.stamped, 1)
        self.face._end_skit()                              # 演完清场，准备下一问
        self._ticked(14, stub)                             # 下午 2 点
        self.assertEqual((self.face._skit_name, stub.stamped), ("", 1), "白天不加场")

    def test_night_gap_closed_blocks(self):
        stub = _StubDirector(night_ok=False)
        self._ticked(2, stub)
        self.assertEqual((self.face._skit_name, stub.stamped), ("", 0),
                         "深夜冷却窗未到不开场")

    def test_strip_blocks_skit(self):
        self.living._strip = True
        stub = _StubDirector()
        host = self._host(director=stub)
        host._act(_dec(BEHAVIOR_CURIOUS))
        self.assertEqual((self.face._skit_name, self.face.flash_mood, stub.booked),
                         ("", "", []), "细边（全屏压条）时脸不可见：不演也不记账")

    def test_fake_face_falls_through(self):
        fake = _FlashOnlyFace()
        stub = _StubDirector()
        host = LifeHost(living=self.living, face=fake, home_face=None,
                        clock=self.clk, seed=1, skits=stub)
        host._act(_dec(BEHAVIOR_REST))
        self.assertEqual((len(fake.flashed), stub.booked), (1, []),
                         "替身脸没有 start_skit：原 flash 路径零变化")

    def test_disable_resets_director(self):
        stub = _StubDirector()
        host = self._host(director=stub)
        cfg.data["island"]["living"]["life"]["enabled"] = False
        host.reload()
        self.assertEqual(stub.resets, 1, "关闭生命感：排期口一并归零（干净新生）")
        self.assertIsNone(host._joy_reason)

    def test_peek_borrowed_on_skit(self):
        peeks = []
        island = SimpleNamespace(expanded=False,
                                 compact=SimpleNamespace(peek_pet=lambda d: peeks.append(d)))
        host = LifeHost(living=self.living, face=self.face, home_face=self.home,
                        island=island, clock=self.clk, seed=2026,
                        skits=_StubDirector())
        host._act(_dec(BEHAVIOR_CURIOUS))
        self.assertEqual(len(peeks), 1, "收起态要借形象视图让小剧场被看见")
        self.assertGreaterEqual(peeks[0], self.face.skit_total() + 0.99)

    def test_night_hour_is_local_wall_clock(self):
        self.assertIsInstance(_night_hour(), int)
        self.assertTrue(0 <= _night_hour() <= 23)


if __name__ == "__main__":
    unittest.main()
