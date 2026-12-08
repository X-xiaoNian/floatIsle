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
from floatisle.ui.compact import FLASH_MOODS, REST_MOODS, CompactView, PetFace

SPRINGS = ("ex", "ey", "lh", "rh", "tired", "wide", "morph", "blush")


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
        w = PetWidget()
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
        # 光标一动：立刻重绘；跳得远（>420*s）进东张西望 → 漂移档 50ms
        with patch("floatisle.ui.pages.home.QtGui.QCursor.pos",
                   return_value=QtCore.QPoint(3000, 100)):
            w._on_frame()
        self.assertEqual(len(paints), n_static + 1)
        self.assertEqual(w._t.interval(), 50)


if __name__ == "__main__":
    unittest.main()
