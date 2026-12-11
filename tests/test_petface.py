# -*- coding: utf-8 -*-
"""PetFace 状态更新与绘制的边界（docs/architecture/performance-animation.md §4.2）。

钉住的回归线（R2）：
- paint() 只读快照：画完之后弹簧、眨眼期限、表情、瞬态表情都不得变化
  （旧实现在 paint 里调 _step()，状态推进跟着绘制频率走）；
- update() 是唯一推进入口：所有弹簧能收敛到 rest，瞬态表情按期限结束；
- 全部表情（常态 + 互动 + 瞬态 + 休息）都能画出来不崩；
- CompactView 不挂 island 也能画 pet 视图（press/squash 有默认值）。
"""
import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from floatisle.core.config import cfg  # noqa: E402
from floatisle.ui.compact import (FLASH_MOODS, REST_MOODS, BLINK2_GAP_S, BREATH_BUCKETS,  # noqa: E402
                                  SACCADE_K, CompactView, PetFace)

SPRINGS = ("ex", "ey", "lh", "rh", "tired", "wide", "morph", "blush")


class _Clock:
    """可控单调钟（floatisle.ui.compact.time.monotonic 打桩），确定性步进。

    Windows 单调钟有 ~15ms 粒度（见 memory/offscreen 坑），凡是断言时间步进的
    用例一律打桩，不做真实钟的步进断言。"""

    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float):
        self.t += dt


def paint_pet(face: PetFace, w: int = 120, h: int = 60) -> None:
    img = QtGui.QImage(w, h, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QtGui.QColor(0, 0, 0, 255))
    p = QtGui.QPainter(img)
    try:
        face.paint(p, w / 2, h / 2, 1.0, 1.0)
    finally:
        p.end()


class PetFaceBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def test_paint_does_not_advance_state(self):
        """R2 主钉：paint 前后所有状态字段逐位不变。"""
        face = PetFace()
        look = QtCore.QPointF(60.0, 10.0)
        for _ in range(20):                       # 预热：随机表情已选、弹簧在半路
            face.update(look, True, 1.0)
        before = [(getattr(face, s).x, getattr(face, s).v, getattr(face, s).target)
                  for s in SPRINGS]
        state = (face.mood, face._m, face.blink, face.blink_at,
                 face.flash_mood, face.flash_until, face.surprise_until)
        paint_pet(face)
        paint_pet(face)
        after = [(getattr(face, s).x, getattr(face, s).v, getattr(face, s).target)
                 for s in SPRINGS]
        self.assertEqual(after, before, "paint 不得推进弹簧")
        self.assertEqual((face.mood, face._m, face.blink, face.blink_at,
                          face.flash_mood, face.flash_until, face.surprise_until),
                         state, "paint 不得改表情 / 期限 / 眨眼调度")

    def test_update_converges_every_spring(self):
        """update 是唯一推进入口：连吃表情带视线，八组弹簧都该收敛到 rest。

        update 的 dt 由真实间隔算、下限 1ms，而测试循环每圈只耗微秒，所以
        圈数要给足（4000 圈 ≈ 4 秒模拟时间，够最欠阻尼的 wide 收敛）。
        """
        face = PetFace()
        face.flash("devour", 30.0)                # 长瞬态：目标固定，方便收敛
        for _ in range(4000):
            face.update(QtCore.QPointF(30.0, -5.0), True, 1.0)
            if all(getattr(face, s).rest for s in SPRINGS):
                break
        for s in SPRINGS:
            self.assertTrue(getattr(face, s).rest, f"{s} 未收敛")

    def test_flash_expires_by_wall_clock(self):
        """瞬态表情按真实时间过期，过期后自动回原表情。"""
        face = PetFace()
        face.flash("spit", 0.05)
        face.update(QtCore.QPointF(0, 0), False, 1.0)
        self.assertEqual(face._m, "spit")
        face.flash_until = time.monotonic() - 1.0   # 直接把期限拨到过去
        face.update(QtCore.QPointF(0, 0), False, 1.0)
        self.assertEqual(face.flash_mood, "")
        self.assertNotEqual(face._m, "spit")

    def test_every_mood_paints(self):
        """全部表情（常态池 + 瞬态 + 休息 + default/surprise）逐个渲染不崩。"""
        face = PetFace()
        moods = [*PetFace.MOODS, *FLASH_MOODS, *REST_MOODS, "default", "surprise"]
        for m in moods:
            with self.subTest(mood=m):
                face.mood = m
                face._m = m
                face.blink = 0.4
                paint_pet(face)

    def test_devour_mouth_phases_paint(self):
        """吞噬嘴有两相位（张开 / 咬合），各自渲染一次。"""
        face = PetFace()
        face._m = "devour"
        paint_pet(face)
        face2 = PetFace()
        face2._m = "chew"
        paint_pet(face2)


class CompactPetViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def test_pet_view_paints_without_island(self):
        """CompactView 独立可用：pet 视图直接画，press/squash 用默认值。"""
        cv = CompactView()
        cv.set_view("pet")
        self.assertEqual(cv.mode(), "pet")
        w, h = cv.size_hint()
        img = QtGui.QImage(int(w), int(h), QtGui.QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QtGui.QColor(0, 0, 0, 255))
        p = QtGui.QPainter(img)
        try:
            cv.paint(p, QtCore.QRectF(0, 0, w, h), 1.0, 0.0)
        finally:
            p.end()
        self.assertEqual(cv.press, (0.0, 0.0))
        self.assertEqual(cv.squash, (1.0, 1.0))

    def test_petwidget_frame_drives_update_not_paint(self):
        """主页形象的定时器回调推进状态；paintEvent 只读快照。"""
        from floatisle.ui.pages.home import PetWidget
        w = PetWidget()
        w.resize(80, 80)
        w.show()
        self.addCleanup(w.hide)
        self.addCleanup(w._t.stop)
        face = w.face
        calls = []
        orig = face.update

        def _rec(*a):
            calls.append(a)
            orig(*a)

        face.update = _rec
        w._on_frame()
        self.assertEqual(len(calls), 1, "定时器回调必须恰好推进一次 face.update")
        face.update = orig
        w._on_frame()
        state = (face._t, face._m, face.blink, face.ex.x, face.ex.v)
        paint_pet(face)                     # 同一个实例直接画：状态不许变
        self.assertEqual((face._t, face._m, face.blink, face.ex.x, face.ex.v), state)


class PetPokeTests(unittest.TestCase):
    """G5 T2（2026-12-08 拍板）：戳一下点击回应 + 靠近换表情节流。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def test_poke_flashes_happy_family(self):
        face = PetFace()
        moods = []
        for _ in range(12):
            face.poke()
            self.assertIn(face.flash_mood, ("happy", "love", "star"))
            moods.append(face.flash_mood)
            face.flash_mood = ""               # 清掉再戳，逼下一次重新抽
        self.assertTrue(any(m != moods[0] for m in moods), "随机池没在轮换")

    def test_poke_calls_callback_once(self):
        face = PetFace()
        calls = []

        def _cb():                             # 回调协议无参（同 on_near）
            calls.append(1)

        face.on_poke = _cb
        face.poke()
        self.assertEqual(len(calls), 1)        # 恰好一次

    def test_poke_callback_exception_isolated(self):
        face = PetFace()

        def _boom():
            raise RuntimeError("回调坏了")

        face.on_poke = _boom
        face.poke()                            # 不外抛；flash 照常设上
        self.assertIn(face.flash_mood, ("happy", "love", "star"))

    def test_near_repick_throttled(self):
        """6s 内反复靠近不换脸；拨过间隔后恢复换脸（G5 T2 D2 拍板）。"""
        face = PetFace()
        look = QtCore.QPointF(0, 0)
        face.update(look, False, 1.0)          # 初始：不在近旁
        face.update(look, True, 1.0)           # 第一次靠近：换表情
        self.assertNotEqual(face.mood, "default")
        face.update(look, False, 1.0)          # 离开 → default
        self.assertEqual(face.mood, "default")
        face._last_pick -= 1.0                 # 假装刚换过 1s
        face.update(look, True, 1.0)           # 间隔内再靠近：不换
        self.assertEqual(face.mood, "default", "NEAR_MOOD_GAP_S 内不该再换脸")
        face._last_pick -= 10.0                # 拨过 6s 间隔
        face.update(look, False, 1.0)
        face.update(look, True, 1.0)
        self.assertNotEqual(face.mood, "default")


class GatedRepaintTests(unittest.TestCase):
    """G6.0 §6.6：主页形象按画面指纹跳帧——静止的脸不许再 60fps 白画。

    实测动因：展开主页静置 14.09% 单核，而设置页只有 ~0.8%——一个基本
    不动的脸在无条件重绘。判定收敛在 PetFace（snapshot + activity_level），
    PetWidget 只负责执行（跳重绘 + 计时器三档）。
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    @staticmethod
    def _quiet(face: PetFace):
        """关掉眨眼 / 瞬态 / 困倦，让脸能真正静止下来。"""
        face.blink_at = time.monotonic() + 3600.0
        face.surprise_until = 0.0
        face.flash_mood, face.flash_until = "", 0.0
        face.last_attention = time.monotonic()      # fresh：tired 目标恒 0

    def test_snapshot_stable_when_settled(self):
        face = PetFace()
        look = QtCore.QPointF(120.0, 20.0)          # 跟随模式（< 420*s），不在近旁
        self._quiet(face)
        prev = face.snapshot()
        for _ in range(8000):
            face.update(look, False, 1.0)
            cur = face.snapshot()
            if cur == prev and face.activity_level() == "idle":
                break
            prev = cur
        self.assertEqual(face.activity_level(), "idle", "弹簧收敛后应判定静止")
        # rest 有容差：判 idle 后还可能有最后一帧 ≤eps 的 snap 补画，等它落定
        face.update(look, False, 1.0)
        s1 = face.snapshot()
        face.update(look, False, 1.0)
        self.assertEqual(face.snapshot(), s1, "静止的脸指纹必须逐位稳定")

    def test_levels_follow_motion_and_time(self):
        face = PetFace()
        self._quiet(face)
        face._wander = True                          # 东张西望 + 只有视线弹簧在动
        face.ex.x = face.ex.target + 0.5
        self.assertEqual(face.activity_level(), "soft")
        face.rh.x = face.rh.target + 0.5             # 眼睑也动了：逐帧
        self.assertEqual(face.activity_level(), "hard")
        face.rh.x = face.rh.target
        face._wander = False
        face.ex.x = face.ex.target
        face.mood = face._m = "laugh"
        self.assertEqual(face.activity_level(), "hard", "弹跳表情必须逐帧")
        face._m = "love"
        self.assertEqual(face.activity_level(), "hard", "爱心脉冲必须逐帧")
        face._m = "default"
        face.blink_at = time.monotonic()             # 眨眼窗此刻开着
        self.assertEqual(face.activity_level(), "hard")
        face.blink_at = time.monotonic() + 3600.0
        face.flash("happy", 5.0)
        self.assertEqual(face.activity_level(), "hard", "瞬态表情必须逐帧")
        face.flash_mood, face.flash_until = "", 0.0
        self.assertEqual(face.activity_level(), "idle")
        self.assertEqual(face.activity_level(True), "hard", "视线目标变了必须逐帧")

    def test_petwidget_skips_paint_when_static(self):
        from floatisle.ui.pages.home import PetWidget
        w = PetWidget(scale=1.0)          # scale<1.5：落座呼吸关（E5），静止契约可测
        w.resize(120, 120)
        w.show()
        self.addCleanup(w.hide)
        self.addCleanup(w._t.stop)
        self._quiet(w.face)
        paints = []
        orig_update = w.update

        def _rec(*a, **kw):
            paints.append(1)
            return orig_update(*a, **kw)

        w.update = _rec
        # 光标钉在跟随模式的位置（< 420*s，不在近旁）：收敛后不再重绘。
        # 判据用「快照连续两拍稳定 + 心跳档」，level==idle 时可能还差最后一帧 snap
        with patch("floatisle.ui.pages.home.QtGui.QCursor.pos",
                   return_value=QtCore.QPoint(400, 100)):
            prev = w.face.snapshot()
            for _ in range(8000):
                w._on_frame()
                cur = w.face.snapshot()
                if cur == prev and w._t.interval() == 100:
                    break
                prev = cur
        self.assertEqual(w._t.interval(), 100, "静止后计时器应是心跳档")
        n_static = len(paints)
        self.assertGreater(n_static, 0, "收敛过程中至少画过一次")
        with patch("floatisle.ui.pages.home.QtGui.QCursor.pos",
                   return_value=QtCore.QPoint(400, 100)):
            for _ in range(10):
                w._on_frame()
        self.assertEqual(len(paints), n_static, "静止后不该再重绘")
        # 光标一动：立刻重绘；跳得远（>420*s）进东张西望 → E1 扫视：快弹窗 16ms，
        # 驻留弹簧收敛后回心跳档 100ms（旧连续漂移的 50ms 档随正弦一起退役，
        # 驻留比旧实现省电——设计审查 §4.3 E1）。
        clock = _Clock()
        with patch("floatisle.ui.pages.home.QtGui.QCursor.pos",
                   return_value=QtCore.QPoint(3000, 100)), \
             patch("floatisle.ui.compact.time.monotonic", clock):
            w._on_frame()
        self.assertEqual(len(paints), n_static + 1)
        self.assertEqual(w._t.interval(), 16, "扫视快弹窗应逐帧档")
        with patch("floatisle.ui.pages.home.QtGui.QCursor.pos",
                   return_value=QtCore.QPoint(3000, 100)), \
             patch("floatisle.ui.compact.time.monotonic", clock):
            for _ in range(300):
                clock.advance(0.016)
                w._on_frame()
                if w._t.interval() == 100:
                    break
        self.assertEqual(w._t.interval(), 100, "驻留期应回心跳档")


class SaccadeTests(unittest.TestCase):
    """E1 扫视（2026-12-11）：注视点间快跳 + 驻留；快弹窗 hard、窗后常规刚度、
    驻留 idle；reduce_motion 退化为固定平视（终态不减速）。时钟打桩确定性步进。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    @staticmethod
    def _quiet(face: PetFace):
        """关掉眨眼 / 瞬态，让扫视行为单独可测。"""
        face.blink_at = 1.0e12
        face.surprise_until = 0.0
        face.flash_mood, face.flash_until = "", 0.0

    def test_targets_change_over_time(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            self._quiet(face)
            look = QtCore.QPointF(2000.0, 0.0)          # >420*s → 东张西望
            targets = set()
            for _ in range(400):                         # 400×50ms = 20s 模拟
                clock.advance(0.05)
                face.update(look, False, 1.0)
                targets.add((round(face.ex.target, 2), round(face.ey.target, 2)))
            self.assertGreater(len(targets), 3, "20s 内应换过多个注视点")

    def test_flick_hard_then_fixation_idle(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            self._quiet(face)
            look = QtCore.QPointF(2000.0, 0.0)
            clock.advance(2.5)
            face.update(look, False, 1.0)                # 越过初始调度：立刻扫视
            self.assertEqual(face.activity_level(), "hard", "快弹窗内应 hard 档")
            for _ in range(200):
                clock.advance(0.016)
                face.update(look, False, 1.0)
                if face.activity_level() == "idle" and face.ex.rest and face.ey.rest:
                    break          # 驻留必然先于下一次扫视（SACCADE_GAP 下限 0.8s）
            self.assertEqual(face.activity_level(), "idle", "驻留期应回心跳档")
            self.assertTrue(face.ex.rest and face.ey.rest, "驻留时视线弹簧应收敛")

    def test_spring_boost_limited_to_window(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            self._quiet(face)
            look = QtCore.QPointF(2000.0, 0.0)
            clock.advance(2.5)
            face.update(look, False, 1.0)
            self.assertAlmostEqual(face.ex.k, SACCADE_K, places=1,
                                   msg="快弹窗内视线弹簧刚度应提升")
            for _ in range(40):
                clock.advance(0.016)
                face.update(look, False, 1.0)
            self.assertAlmostEqual(face.ex.k, 140.0, places=1, msg="窗后应回常规刚度")

    def test_reduce_motion_static_gaze(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            self._quiet(face)
            face.reduce_motion = True
            look = QtCore.QPointF(2000.0, 0.0)
            targets = set()
            for _ in range(200):
                clock.advance(0.05)
                face.update(look, False, 1.0)
                targets.add((round(face.ex.target, 2), round(face.ey.target, 2)))
            self.assertEqual(targets, {(0.0, 0.0)}, "减少动效应固定平视（终态不减速）")
            self.assertEqual(face._flick_until, 0.0)


class BlinkVariantTests(unittest.TestCase):
    """E2 眨眼变体（2026-12-11）：可眨域扩展、双眨两拍窗、半眨按眼、
    reduce_motion 退单眨。骰子用 patch(random.random) 定死。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def test_blink_domain(self):
        for m in ("default", "curious", "content", "eager", "down", "bored", "happy"):
            self.assertIn(m, PetFace.BLINK_MOODS)
        for m in ("love", "squint", "dizzy", "sleep", "wink", "laugh",
                  "devour", "chew", "spit", "stretch", "yawn"):
            self.assertNotIn(m, PetFace.BLINK_MOODS)

    def test_double_blink_plays_second_beat(self):
        clock = _Clock(5000.0)
        look = QtCore.QPointF(0.0, 0.0)
        with patch("floatisle.ui.compact.time.monotonic", clock), \
             patch("floatisle.ui.compact.random.random", return_value=0.10):
            face = PetFace()
            face.blink_at = clock.t - 0.2                 # 当前眨眼窗已结束 → 排下一眨
            face.update(look, False, 1.0)
            self.assertGreater(face._blink2_at, 0.0, "roll=0.10 应命中双眨（区间 0.06..0.18）")
            self.assertAlmostEqual(face._blink2_at,
                                   face.blink_at + face._blink_dur() + BLINK2_GAP_S, places=2)
            clock.advance(face._blink2_at - clock.t + 0.05)
            face.update(look, False, 1.0)                 # 第二拍窗内
            self.assertGreater(face.blink, 0.0, "双眨第二拍应有系数")
            self.assertEqual(face.activity_level(), "hard")

    def test_half_blink_one_eye(self):
        clock = _Clock(5000.0)
        look = QtCore.QPointF(0.0, 0.0)
        with patch("floatisle.ui.compact.time.monotonic", clock), \
             patch("floatisle.ui.compact.random.random", return_value=0.02):
            face = PetFace()
            face.blink_at = clock.t - 0.2
            face.update(look, False, 1.0)
            self.assertIn(face._blink_side, (-1, 1), "roll=0.02 应命中半眨")
            side = face._blink_side
            clock.advance(face.blink_at - clock.t + 0.08)  # 眨眼窗中段
            face.update(look, False, 1.0)
            self.assertGreater(face.blink, 0.0)
            if side == -1:
                self.assertGreater(face.blink_l, 0.0)
                self.assertEqual(face.blink_r, 0.0)
            else:
                self.assertGreater(face.blink_r, 0.0)
                self.assertEqual(face.blink_l, 0.0)

    def test_reduce_motion_no_variants(self):
        clock = _Clock(5000.0)
        look = QtCore.QPointF(0.0, 0.0)
        with patch("floatisle.ui.compact.time.monotonic", clock), \
             patch("floatisle.ui.compact.random.random",
                   side_effect=AssertionError("减少动效不应抽变体骰子")):
            face = PetFace()
            face.reduce_motion = True
            face.blink_at = clock.t - 0.2
            face.update(look, False, 1.0)                 # 排期不抽骰子
            self.assertEqual(face._blink2_at, 0.0)
            clock.advance(face.blink_at - clock.t + 0.08)
            face.update(look, False, 1.0)
            self.assertGreater(face.blink, 0.0, "单眨照常")


class StareTests(unittest.TestCase):
    """E4 凝视回报（2026-12-11）：光标停在双眼上 0.8s+ → bashful/curious，
    复用 NEAR_MOOD_GAP_S 节流；「路过」不触发。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def test_stare_fires_after_delay_and_throttle(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            look = QtCore.QPointF(0.0, 0.0)               # 基本落在双眼上
            face.update(look, True, 1.0)                  # 靠近（顺带 _pick 占掉节流）
            self.assertEqual(face._stare_since, clock.t)
            for _ in range(100):                          # 5s：够 STARE_S 但不够节流窗
                clock.advance(0.05)
                face.update(look, True, 1.0)
            self.assertEqual(face.flash_mood, "", "NEAR_MOOD_GAP_S 内不该触发凝视回报")
            for _ in range(40):                           # 再 2s：越过 6s 节流
                clock.advance(0.05)
                face.update(look, True, 1.0)
            self.assertIn(face.flash_mood, ("bashful", "curious"), "盯着看应触发回报")
            fired_at = face._last_pick
            clock.advance(0.9)                            # 触发后立刻再看：仍在节流窗
            face.update(look, True, 1.0)
            self.assertEqual(face._last_pick, fired_at, "凝视回报同样受 6s 节流")

    def test_gaze_off_face_not_stare(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            look = QtCore.QPointF(80.0, 0.0)              # 在 near 外圈内但不在脸上
            face.update(look, True, 1.0)
            for _ in range(200):
                clock.advance(0.05)
                face.update(look, True, 1.0)
            self.assertIsNone(face._stare_since, "路过不该累计凝视")
            self.assertEqual(face.flash_mood, "")

    def test_reduce_motion_no_stare(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            face.reduce_motion = True
            look = QtCore.QPointF(0.0, 0.0)
            for _ in range(300):
                clock.advance(0.05)
                face.update(look, True, 1.0)
            self.assertEqual(face.flash_mood, "", "减少动效不应触发凝视回报")


class BreathTests(unittest.TestCase):
    """E3/E5 呼吸（2026-12-11）：困倦眼皮量化进快照；清醒静止恒 0（指纹稳定）；
    reduce_motion 关闭。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def test_sleepy_breath_steps_buckets(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            face.flash("sleep", 30.0)                     # tired 目标 1.0 → 困倦
            seen = set()
            for _ in range(600):                          # 6s 模拟
                clock.advance(0.016)
                face.update(QtCore.QPointF(0, 0), False, 1.0)
                seen.add(face.breath)
            self.assertTrue(any(v != 0.0 for v in seen), "困倦应有呼吸起伏")
            for v in seen:
                self.assertAlmostEqual(v * BREATH_BUCKETS, round(v * BREATH_BUCKETS),
                                       places=6, msg="呼吸值必须是 1/8 档的整数倍")

    def test_awake_breath_zero_and_snapshot_stable(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            face.blink_at = clock.t + 3600.0
            look = QtCore.QPointF(120.0, 20.0)
            for _ in range(3000):                         # 48s < 60s 无关注阈值
                clock.advance(0.016)
                face.update(look, False, 1.0)
            self.assertEqual(face.breath, 0.0, "清醒且无落座开关时呼吸恒 0")
            s1 = face.snapshot()
            clock.advance(0.016)
            face.update(look, False, 1.0)
            self.assertEqual(face.snapshot(), s1, "清醒静止指纹必须逐位稳定")

    def test_reduce_motion_disables_breath(self):
        clock = _Clock()
        with patch("floatisle.ui.compact.time.monotonic", clock):
            face = PetFace()
            face.reduce_motion = True
            face.breath_amp = 1.0
            face.flash("sleep", 30.0)
            for _ in range(200):
                clock.advance(0.016)
                face.update(QtCore.QPointF(0, 0), False, 1.0)
            self.assertEqual(face.breath, 0.0, "减少动效应无呼吸")


if __name__ == "__main__":
    unittest.main()
