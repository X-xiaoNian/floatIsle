# -*- coding: utf-8 -*-
"""Living 活动判定：moving() 与 step() 推进集合的一致性（docs/architecture/performance-animation.md §4.3）。

钉住的回归线（R1）：
- 五组弹簧任一未静止，moving() 都必须为 True——否则 island._needs_frames() 会在
  展开态把主 timer 停掉，动画（染色淡入 / 细长形变 / 吸入）冻在半路；
- 鼓起两段与吸入期限这些非 Spring 的时间状态也要计入；
- 全部静止后 moving() 必须为 False，且 step() 不再发 effects_changed（不空转）；
- media_tint / _on_foreground 改目标时要发唤醒信号（timer 停着时唯一的拉起路径），
  目标没变时不发（不做无效通知）。

构造用 enabled=False 建 Living（不启动前台钩子线程），再手动打开 enabled——
动画推进路径不经过 watcher，测试不碰真实窗口枚举。
"""
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui  # noqa: E402

from floatisle.core.config import cfg  # noqa: E402
from floatisle.ui.living import KIND_IDE, KIND_MEDIA, Living  # noqa: E402


def make_living() -> Living:
    living = Living(SimpleNamespace())       # enabled=False：watcher 不会启动
    living.enabled = True                    # 动画路径不碰 watcher，直接打开
    return living


def settle(living: Living, dt: float = 1 / 60, max_frames: int = 600) -> int:
    """一直 step 到 moving() 变 False；返回用了几帧（超限抛错，别写死循环）。"""
    n = 0
    while living.moving():
        living.step(dt)
        n += 1
        if n > max_frames:
            raise AssertionError(f"moving() 超过 {max_frames} 帧仍不停")
    return n


class LivingMovingTests(unittest.TestCase):
    def setUp(self):
        for override in (patch.dict(cfg.data, island={"living": {"enabled": False}}),
                         patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)
        self.living = make_living()
        self.events: list = []
        self.living.effects_changed.connect(lambda: self.events.append(1))

    def test_fresh_living_is_quiet(self):
        """什么都没发生：moving() 为 False，step 不发信号。"""
        self.assertFalse(self.living.moving())
        self.living.step(1 / 60)
        self.living.step(1 / 60)
        self.assertEqual(self.events, [])

    def test_tint_alone_counts_as_moving(self):
        """R1 主钉：只有染色在动时 moving() 必须为 True（旧实现返回 False → 展开态冻帧）。"""
        self.living.media_tint(QtGui.QColor("#cc4444"))
        self.assertTrue(self.living.moving())
        settle(self.living)
        self.assertFalse(self.living.moving())
        self.assertAlmostEqual(self.living._tint.x, 0.35, places=2)

    def test_tint_fade_out_reaches_zero(self):
        """染色淡出也要走完：不是发个目标就完事。"""
        self.living.media_tint(QtGui.QColor("#cc4444"))
        settle(self.living)
        self.living.media_tint(None)
        self.assertTrue(self.living.moving())
        settle(self.living)
        self.assertAlmostEqual(self.living._tint.x, 0.0, places=3)

    def test_proportion_alone_counts_as_moving(self):
        """细长形变单独活动也不许丢帧（直接推弹簧验证；公开入口 _on_foreground 只动这一根）。"""
        self.living._proportion.to(1.0, 220.0, 0.8)
        self.assertTrue(self.living.moving())
        settle(self.living)
        self.assertTrue(self.living._proportion.rest)
        self.assertFalse(self.living.moving())

    def test_absorb_deadline_finishes(self):
        """吸入：期限由 step 在帧里处理；停帧的话 finish_absorb 永远不触发。

        期限走真实单调钟，测试里用模拟 dt 快跑追不上它，所以推几帧弹簧后把
        期限直接拨到已到期，验证下一帧 step 就会收尾。
        """
        done = []
        self.assertTrue(self.living.start_absorb(0.12, on_done=lambda ok: done.append(ok)))
        self.assertTrue(self.living.moving())
        for _ in range(5):                        # 正常帧：吸入弹簧在推进
            self.living.step(1 / 60)
        self.assertEqual(done, [], "期限未到不该提前收尾")
        self.living._absorb_until = time.monotonic() - 1.0
        self.living.step(1 / 60)
        self.assertEqual(done, [True])
        self.assertFalse(self.living.absorbing())
        self.assertAlmostEqual(self.living._absorb.x, 0.0, places=3)
        self.assertFalse(self.living.moving())

    def test_bump_two_stage_settles(self):
        """鼓起两段（先鼓 1.15 再弹回 1.0）走完要归于安静（收敛判定按弹簧 eps 0.002）。"""
        self.living.bump()
        self.assertTrue(self.living.moving())
        settle(self.living)
        self.assertLess(abs(self.living._bulge.x - 1.0), 0.002)
        self.assertFalse(self.living.moving())

    def test_every_spring_pins_moving_until_rest(self):
        """四组弹簧逐个验证：离靶即活动，收敛即安静（判定与 step 集合一一对应）。"""
        cases = (
            (self.living._bulge, 1.15, 240.0, 0.62),
            (self.living._tint, 0.35, 450.0, 0.9),
            (self.living._proportion, 1.0, 220.0, 0.8),
            (self.living._absorb, 1.0, 300.0, 0.95),
        )
        for spring, target, k, r in cases:
            with self.subTest(spring=spring):
                spring.snap(0.0)
                spring.to(target, k, r)
                self.assertTrue(self.living.moving(), "弹簧离靶时 moving() 必须为 True")
                settle(self.living)
                self.assertTrue(spring.rest, "收敛后弹簧必须 rest")
                self.assertFalse(self.living.moving(), "全部静止后 moving() 必须为 False")

    def test_no_effect_signal_after_rest(self):
        """静止后 step 不再发 effects_changed（不做无效重绘通知）。"""
        self.living.bump()
        settle(self.living)
        self.events.clear()
        for _ in range(10):
            self.living.step(1 / 60)
        self.assertEqual(self.events, [])

    def test_no_effect_signal_while_moving(self):
        """进行中也不逐帧发：信号只负责开始时的唤醒，主循环自己会推进（规范 §4.3）。"""
        self.living.bump()
        self.assertGreaterEqual(len(self.events), 1, "动画开始必须发唤醒信号")
        self.events.clear()
        settle(self.living)
        self.assertEqual(self.events, [], "动画进行中不得逐帧发信号")

    def test_media_tint_wakes_and_dedupes(self):
        """改目标 → 唤醒信号；同色重复设置 / 无变化 → 不发（§4.3 只在需要重绘时发）。"""
        settle(self.living)                      # 先安静
        self.events.clear()
        self.living.media_tint(QtGui.QColor("#cc4444"))
        self.assertGreaterEqual(len(self.events), 1, "淡入开始必须发唤醒信号")
        n = len(self.events)
        self.living.media_tint(QtGui.QColor("#cc4444"))   # 同色同目标：不发
        self.assertEqual(len(self.events), n)
        settle(self.living)
        self.events.clear()
        self.living.media_tint(QtGui.QColor("#4466cc"))   # 强度已到位、只换颜色：也要发
        self.assertGreaterEqual(len(self.events), 1, "换主色必须发信号，否则染色停在旧颜色")
        self.events.clear()
        self.living.media_tint(None)                      # 淡出开始：发
        self.assertGreaterEqual(len(self.events), 1)

    def test_foreground_wakes_and_finally_quiets(self):
        """IDE 上下文：目标推进期间有帧；全部收敛后即使 context 还是 ide 也归于安静
        （旧实现按 pulse 位置判活动，1.4 永远 > 0.05，展开态会永久 60fps 空转）。
        另钉：IDE 前台只做细长尺寸记忆，不再产生任何边框形变波（2026-12-10 撤）。"""
        self.living._on_foreground(KIND_IDE)
        self.assertTrue(self.living.moving())
        settle(self.living)
        self.assertEqual(self.living.context, KIND_IDE)
        self.assertFalse(self.living.moving(), "IDE 细长形变收敛后应停帧")
        self.assertIsNone(self.living.wave(100.0),
                          "IDE 前台不得再返回形变波（呼吸波已撤）")
        # ide → media：mode 不变（都是 context），但弹簧目标变了，仍要唤醒
        self.events.clear()
        self.living._on_foreground(KIND_MEDIA)
        self.assertGreaterEqual(len(self.events), 1)
        self.assertTrue(self.living.moving())
        settle(self.living)
        self.assertFalse(self.living.moving())

    def test_disabled_living_stays_flat(self):
        """总开关关掉：media_tint 不动弹簧、不发信号；step 是空操作。"""
        self.living.enabled = False
        self.living.media_tint(QtGui.QColor("#cc4444"))
        self.assertEqual(self.events, [])
        self.assertAlmostEqual(self.living._tint.x, 0.0, places=6)
        self.living.step(1 / 60)
        self.assertFalse(self.living.moving())

    def test_browser_strip_only_on_top_edge(self):
        """浏览器前台分类与顶边自动避让：仅顶边压细边、不降透明度、开关可关。"""
        from floatisle.services.system import WindowService
        from floatisle.ui.living import KIND_BROWSER

        self.assertEqual(WindowService._kind_of("chrome.exe", False), KIND_BROWSER)
        self.assertEqual(WindowService._kind_of("msedge.exe", False), KIND_BROWSER)
        self.assertEqual(WindowService._kind_of("chrome.exe", True), "fullscreen")

        self.events.clear()
        self.living._on_foreground(KIND_BROWSER)
        self.assertGreaterEqual(len(self.events), 1, "切进浏览器应发唤醒信号")
        self.assertTrue(self.living.wants_strip("top"))
        self.assertFalse(self.living.wants_strip("bottom"))
        self.assertFalse(self.living.wants_strip("left"))
        self.assertAlmostEqual(self.living.alpha_mul(), 1.0, places=3,
                               msg="浏览器避让不该像全屏那样变淡")
        self.living.browser_strip = False
        self.assertFalse(self.living.wants_strip("top"))


if __name__ == "__main__":
    unittest.main()
