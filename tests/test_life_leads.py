# -*- coding: utf-8 -*-
"""G2.2 T3 Life Leads：消息呈现状态机的 CompactView 级测试（离屏）。

察觉期先演脸（借形象视图）、气泡从脸旁拉出、多条合并计数、静态气泡帧释放、
过期补帧 singleShot——全部用时间快进（直接改 dict 里的时刻）与注入回调，
不依赖真实 sleep / 真随机。
"""
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.core.config import cfg
from floatisle.ui.compact import ACTIVITY_ANIM_S, CompactView


def _act(title="微信", sub="你好"):
    return {"glyph": "BELL", "title": title, "sub": sub}


def _paint_smoke(cv):
    img = QtGui.QImage(360, 40, QtGui.QImage.Format.Format_ARGB32)
    img.fill(0)
    p = QtGui.QPainter(img)
    cv.paint(p, QtCore.QRectF(0, 0, 360, 40), 1.0, 0.0)
    p.end()
    return not img.isNull()


class LifeLeadsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _cv(self, view="music"):
        cv = CompactView()
        cv.view = view
        return cv

    # ---------------- NOTICE：察觉期先演脸，气泡不出现 ----------------
    def test_notice_phase_borrows_pet_view(self):
        cv = self._cv("music")
        cv.show_activity(_act(), 4.0, leads=True)
        self.assertEqual(cv.view, "pet")                    # 察觉期借形象视图
        self.assertEqual(cv.mode(), "pet")                  # 脸就是主视图（气泡未出）
        cv.activity["notice_until"] -= 10.0                 # 快进过察觉期
        self.assertEqual(cv.mode(), "activity")             # 气泡接管

    def test_notice_duration_by_origin(self):
        """察觉时长按来源分档（真机反馈）：播放条形变收条 ~0.4s，满横条加长。"""
        from floatisle.ui.compact import LEADS_NOTICE_MEDIA_S, LEADS_NOTICE_S
        t0 = time.monotonic()
        cv = self._cv("music")                              # 播放条（满横条）来源
        cv.show_activity(_act(), 4.0, leads=True)
        self.assertAlmostEqual(cv.activity["notice_until"] - t0,
                               LEADS_NOTICE_MEDIA_S, delta=0.05)
        t1 = time.monotonic()
        cv2 = self._cv("clock")                             # 时钟等轻视图来源
        cv2.show_activity(_act(), 4.0, leads=True)
        self.assertAlmostEqual(cv2.activity["notice_until"] - t1,
                               LEADS_NOTICE_S, delta=0.03)

    def test_immediate_without_leads(self):
        cv = self._cv("clock")
        cv.show_activity(_act(), 4.0, leads=False)
        self.assertEqual(cv.mode(), "activity")             # 直显：无察觉期
        self.assertEqual(cv.activity["notice_until"], 0.0)
        self.assertEqual(cv.view, "clock")                  # 不借视图（默认路径零变化）

    def test_notice_snapshot_preserves_result_and_subtitle(self):
        cv = self._cv("clock")
        cv.result = {"until": time.monotonic() + 5.0, "start": time.monotonic()}
        cv.show_activity(_act(), 4.0, leads=True)
        cv.mode()                                           # 察觉期不动 result 状态
        self.assertIsNotNone(cv.result)                     # 吞噬结果没被察觉期清掉
        self.assertIsNotNone(cv.activity)

    # ---------------- REVEAL / 绘制 ----------------
    def test_paint_leads_bubble_smoke(self):
        cv = self._cv("clock")
        cv.show_activity(_act(), 4.0, leads=True)
        cv.activity["notice_until"] -= 10.0                 # 直达 present（脸+滑入文本）
        self.assertTrue(_paint_smoke(cv))

    def test_paint_plain_bubble_smoke(self):
        cv = self._cv("clock")
        cv.show_activity(_act(), 4.0, leads=False)          # 原图标圆样式
        self.assertTrue(_paint_smoke(cv))

    def test_paint_merged_count_smoke(self):
        cv = self._cv("clock")
        cv.show_activity(_act(), 4.0, leads=True)
        cv.show_activity(_act(title="B"), 4.0, leads=True)  # +1 计数角标
        cv.activity["notice_until"] -= 10.0
        self.assertTrue(_paint_smoke(cv))

    # ---------------- MERGED：合并计数，不连播 ----------------
    def test_merge_counts_and_keeps_notice_timing(self):
        cv = self._cv("clock")
        cv.show_activity(_act(title="A", sub="1"), 4.0, leads=True)
        first_notice, first_start = cv.activity["notice_until"], cv.activity["start"]
        cv.show_activity(_act(title="B", sub="2"), 4.0, leads=True)
        self.assertEqual(cv.activity["count"], 2)
        self.assertEqual(cv.activity["title"], "B")         # 内容换新
        self.assertEqual(cv.activity["notice_until"], first_notice)  # 不重播察觉
        self.assertEqual(cv.activity["start"], first_start)
        self.assertEqual(cv.mode(), "pet")                  # 察觉期不被合并打断

    def test_plain_bubbles_replace_not_merge(self):
        cv = self._cv("clock")
        cv.show_activity(_act(title="A"), 4.0, leads=False)
        cv.show_activity(_act(title="B"), 4.0, leads=False)
        self.assertEqual((cv.activity["count"], cv.activity["title"]), (1, "B"))

    def test_volume_never_merges_with_message(self):
        cv = self._cv("clock")
        cv.show_activity(_act(title="A"), 4.0, leads=True)
        cv.show_activity({"type": "volume", "value": 0.5}, 2.4)
        self.assertEqual((cv.activity["count"], cv.activity.get("type")), (1, "volume"))

    # ---------------- busy：D3 帧释放 ----------------
    def test_leads_busy_through_whole_bubble(self):
        cv = self._cv("clock")
        cv.show_activity(_act(), 4.0, leads=True)
        self.assertTrue(cv.busy())                          # 察觉期要帧
        cv.activity["notice_until"] -= 10.0
        cv.activity["start"] -= 10.0                        # 入场动画早过了
        self.assertTrue(cv.busy())                          # 脸还在陪伴：不释放

    def test_static_bubble_releases_frames_after_entrance(self):
        cv = self._cv("clock")
        cv.show_activity(_act(), 4.0, leads=False)
        self.assertTrue(cv.busy())                          # 入场期要帧
        cv.activity["start"] -= (ACTIVITY_ANIM_S + 1.0)
        cv._view_t = -10.0
        self.assertFalse(cv.busy())                         # 静态气泡：释放（D3）

    # ---------------- 过期补帧（一次性 singleShot，非常驻 timer） ----------------
    def test_expiry_kick_armed_replaced_and_fires(self):
        from PySide6 import QtCore as QtC
        cv = self._cv("clock")
        calls = []
        with patch.object(QtC.QTimer, "singleShot", lambda ms, cb: calls.append((ms, cb))):
            fired = []
            cv.kick = lambda: fired.append(1)
            cv.show_activity(_act(), 4.0, leads=False)
            self.assertEqual(len(calls), 1)
            self.assertGreaterEqual(calls[0][0], 4000)      # ≈ 时长 + 60ms 余量
            old_cb = calls[0][1]
            cv.show_activity(_act(title="B"), 2.0, leads=False)   # 新气泡作废旧 token
            self.assertEqual(len(calls), 2)
            old_cb()                                        # 旧 token：不 kick
            self.assertEqual(fired, [])
            calls[1][1]()                                   # 新 token：补一帧
            self.assertEqual(fired, [1])

    def test_no_kick_callback_no_crash(self):
        cv = self._cv("clock")
        cv.kick = None                                      # 未接线的替身 / 旧岛
        cv.show_activity(_act(), 4.0, leads=True)           # 不 arm 也不炸
        self.assertEqual(cv.activity["count"], 1)


class LeadsAvailabilityTests(unittest.TestCase):
    """island.leads_available 的判定链：替身 self 直调未绑定方法（不建真窗口）。"""

    def setUp(self):
        self._snap = dict(cfg.data["island"]["living"]["life"])
        self.addCleanup(self._restore)

    def _restore(self):
        cfg.data["island"]["living"]["life"] = self._snap

    def _stub(self, expanded=False, edge_strip=False, mode="anchored", visible=True):
        s = SimpleNamespace(expanded=expanded, edge_strip=edge_strip, mode=mode,
                            isVisible=lambda: visible)
        from floatisle.ui.island import Island
        return Island.leads_available(s)

    def test_life_off_means_plain_bubble(self):
        cfg.data["island"]["living"]["life"]["enabled"] = False
        self.assertFalse(self._stub())

    def test_enabled_and_visible_leads(self):
        cfg.data["island"]["living"]["life"]["enabled"] = True
        self.assertTrue(self._stub())

    def test_reduce_motion_disables_leads(self):
        cfg.data["island"]["living"]["life"]["enabled"] = True
        cfg.data["island"]["living"]["life"]["reduce_motion"] = True
        self.assertFalse(self._stub())                      # D2：减少动态 → 直显

    def test_busy_states_disables_leads(self):
        cfg.data["island"]["living"]["life"]["enabled"] = True
        self.assertFalse(self._stub(expanded=True))
        self.assertFalse(self._stub(edge_strip=True))
        self.assertFalse(self._stub(mode="drag"))
        self.assertFalse(self._stub(visible=False))
