# -*- coding: utf-8 -*-
"""Island 调度集成测试：真实 Island + 真实 Living 的帧循环行为
（docs/architecture/performance-animation.md §8.3 / §9.4）。

钉住的回归线：
- 展开态静止后主 timer 停表；停表状态下 bump / media_tint 必须能唤醒它，
  动画收敛后再次停表（Inactive 验收 + R1 修复的端到端链路）；
- 收起态只在形象视图推进 PetFace，时钟视图不推（不做无谓更新）；
- 全屏细边（strip）静止时停表，且表情弹簧不推进（细边不画表情）。

推帧方式：手动调 island._tick()（不经事件循环），poll 与 backdrop 在夹具里
停掉——离屏窗口坐标对不上真实光标，poll 会把展开的岛 450ms 后自动收起；
活桌面会让 backdrop 采样不停 _kick，掩盖停表判定（见 scratch/anim_baseline.py）。
"""
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtGui, QtWidgets  # noqa: E402

from floatisle.core.config import cfg  # noqa: E402
from floatisle.ui.island import AMBIENT_MS, Island  # noqa: E402
from floatisle.ui.living import KIND_FULLSCREEN, Living  # noqa: E402
from floatisle.ui.pages.base import Page  # noqa: E402


class IslandScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, {"island": {"living": {"enabled": False}},
                                               "hotkeys": {}}),
                         patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)
        page = Page()
        page.key = page.title = "home"
        stub = SimpleNamespace(
            foreground_info=lambda own=None: {"kind": "other", "exe": "", "title": "",
                                              "hwnd": 0, "fullscreen": False})
        self.living = Living(stub)          # enabled=False 建造：前台钩子不启动
        self.living.enabled = True
        self.island = Island([page], peak_fn=lambda: 0.0, living=self.living)
        self.island.show()
        self.app.processEvents()
        # 悬停轮询会把离屏展开岛当「光标已离开」自动收起；抓屏线程会随活桌面
        # 不停 _kick。两者都停，帧循环行为才可判定。
        self.island.poll.stop()
        self.island.backdrop.stop()
        self.addCleanup(self.island.timer.stop)
        self.addCleanup(self.island.poll.stop)
        self.addCleanup(self.island.backdrop.stop)
        self.addCleanup(self.island.deleteLater)
        self.pet_updates = 0
        orig_pet = self.island.compact.pet.update

        def counted(*a, **kw):
            self.pet_updates += 1
            return orig_pet(*a, **kw)

        self.island.compact.pet.update = counted

    def frames_until(self, cond, max_frames: int = 4000) -> bool:
        """手动推帧直到条件成立；超限返回 False（防写死循环）。"""
        n = 0
        while not cond():
            self.island._tick()
            n += 1
            if n > max_frames:
                return False
        return True

    def anchor(self):
        self.assertTrue(self.frames_until(lambda: self.island.mode == "anchored"),
                        "岛应吸附归位")

    # ---------- 展开态：停表 → 唤醒 → 收敛 → 再停表 ----------

    def test_expanded_wake_on_bump(self):
        isl = self.island
        self.anchor()
        isl.expand()
        self.assertTrue(self.frames_until(lambda: not isl.timer.isActive()),
                        "展开动画收敛后主 timer 应停表")
        isl.living.bump()
        self.assertTrue(isl.timer.isActive(), "停表状态下 bump 必须唤醒帧循环")
        self.assertTrue(self.frames_until(lambda: not isl.timer.isActive()),
                        "鼓起收敛后应再次停表")
        self.assertLess(abs(isl.living._bulge.x - 1.0), 0.01)

    def test_expanded_wake_on_media_tint(self):
        """R1 端到端：停表状态下只有染色一条活动，也必须唤醒并走完淡入（旧代码冻在 0）。"""
        isl = self.island
        self.anchor()
        isl.expand()
        self.assertTrue(self.frames_until(lambda: not isl.timer.isActive()))
        isl.living.media_tint(QtGui.QColor("#cc4444"))
        self.assertTrue(isl.timer.isActive(), "media_tint 必须唤醒停着的帧循环")
        self.assertTrue(self.frames_until(lambda: not isl.timer.isActive()),
                        "染色收敛后应再次停表")
        self.assertAlmostEqual(isl.living._tint.x, 0.35, places=2)

    # ---------- 收起态：表情只在形象视图推进 ----------

    def test_pet_advances_only_in_pet_view(self):
        isl = self.island
        self.anchor()
        isl.compact.set_view("clock")
        before = self.pet_updates
        for _ in range(30):
            isl._tick()
        self.assertEqual(self.pet_updates - before, 0, "时钟视图不该推进表情弹簧")
        isl.compact.set_view("pet")
        before = self.pet_updates
        for _ in range(30):
            isl._tick()
        self.assertEqual(self.pet_updates - before, 30, "形象视图每帧推进一次")

    # ---------- 全屏细边：静止停表、表情不推 ----------

    def test_strip_mode_quiet_stops_and_freezes_pet(self):
        isl = self.island
        self.anchor()
        isl.compact.set_view("pet")
        self.living.context = KIND_FULLSCREEN       # 全屏视频/会议 → 压成细边
        before = self.pet_updates
        self.assertTrue(self.frames_until(lambda: not isl.timer.isActive()),
                        "细边静止后主 timer 应停表（收起态常态动画不适用于细边）")
        self.assertEqual(self.pet_updates - before, 0, "细边不画表情，不该推进弹簧")

    # ---------- 脏标记跳帧（G6 §6.3-①）：纯常态节流、硬动画照画 ----------

    def _count_updates(self):
        """类级替换 Island.update，返回 (恢复用原方法, 计数列表)。"""
        orig = Island.update
        calls = []

        def counted(w, *a, **kw):
            calls.append(1)
            return orig(w, *a, **kw)
        return orig, calls, counted

    def test_ambient_clock_idle_skips_frames(self):
        """收起时钟静置（纯常态）：快速连推一帧不画，越过 AMBIENT_MS 心跳才落一帧。"""
        isl = self.island
        self.anchor()
        isl.compact.set_view("clock")
        self.assertTrue(self.frames_until(lambda: isl._ambient_only()),
                        "收起时钟 + 全弹簧静止应进入纯常态档")
        isl._tick()                             # 档位在该 tick 末尾的间隔块里落定
        self.assertEqual(isl.timer.interval(), AMBIENT_MS, "纯常态 tick 档位应是 AMBIENT_MS")
        _, calls, counted = self._count_updates()
        with patch.object(Island, "update", counted):
            for _ in range(15):                     # 快速连推（间隔 ≪100ms）：预算未到
                isl._tick()
            self.assertEqual(calls, [], "静置快速连推不该请求重绘")
            time.sleep(0.12)                        # 越过 100ms 心跳窗口
            isl._tick()
            self.assertEqual(len(calls), 1, "心跳窗口一过应恰好落一帧")

    def test_busy_view_paints_every_tick(self):
        """音乐视图 busy() 恒真（硬档）：每个 tick 都照画——准绳「动画请求非零就照画」。"""
        isl = self.island
        self.anchor()
        isl.compact.set_view("music")
        for _ in range(3):
            isl._tick()
        self.assertFalse(isl._ambient_only())
        _, calls, counted = self._count_updates()
        with patch.object(Island, "update", counted):
            for _ in range(10):
                isl._tick()
        self.assertEqual(len(calls), 10, "busy 视图必须每 tick 照画")
        self.assertEqual(isl.timer.interval(), 16, "busy 视图 tick 档位回到 16ms")

    def test_expanded_idle_skips_frames(self):
        """展开静置：岛层完全静止（圆角呼吸只在收起态），同样按 AMBIENT_MS 心跳节流。"""
        isl = self.island
        self.anchor()
        isl.expand()
        self.assertTrue(self.frames_until(lambda: not isl.timer.isActive()),
                        "展开动画收敛后主 timer 应停表")
        _, calls, counted = self._count_updates()
        with patch.object(Island, "update", counted):
            for _ in range(15):
                isl._tick()
            self.assertEqual(calls, [], "展开静置快速连推不该请求重绘")
            time.sleep(0.12)
            isl._tick()
        self.assertEqual(len(calls), 1, "心跳窗口一过应恰好落一帧")

    def test_browser_strip_peek_and_unread_glow(self):
        """浏览器顶边避让成细边后，新消息临时探出展示气泡；未读期间细边保持呼吸帧。"""
        from floatisle.ui.living import KIND_BROWSER

        isl = self.island
        self.anchor()
        isl.edge = "top"
        isl.living._on_foreground(KIND_BROWSER)
        self.assertTrue(isl._strip_wanted(), "顶边 + 浏览器应进入细边避让")

        isl.compact.badges = {"feishu": 2}
        isl.pulse_message("#3370ff")
        isl.activity({"title": "飞书", "sub": "你好", "color": "#3370ff", "peek_strip": True}, 4.0)
        self.assertFalse(isl._strip_wanted(), "新消息期间应从细边临时探出")
        self.assertTrue(isl._msg_pulse_active())
        self.assertFalse(isl._ambient_only(), "到达脉冲期间应走高帧率档")

        # 模拟气泡和脉冲均过期，但未读仍在：回到细边，且细边因未读保持呼吸
        isl.compact.activity["until"] = time.monotonic() - 1.0
        isl._msg_pulse_t0 = time.monotonic() - 10.0
        self.assertTrue(isl._strip_wanted(), "气泡结束后应自动缩回细边")
        self.assertTrue(isl._unread_glow_active())
        self.assertTrue(isl._needs_frames(), "有未读时细边应保持呼吸帧")

        # 清空未读后恢复静默
        isl.compact.badges = {}
        isl.set_unread_color(None)
        self.assertFalse(isl._unread_glow_active())

    def test_compact_count_badges_include_feishu(self):
        """收起态未读角标应包含飞书并格式化大数（99+），宽度随数量增长。"""
        c = self.island.compact
        c.badges = {}
        self.assertEqual(c._badge_items(), [])
        self.assertEqual(c._badges_pills_w(), 0.0)

        c.badges = {"feishu": 3, "mail": 120, "qq": 0}
        items = c._badge_items()
        self.assertEqual([(k, lbl) for k, lbl, _ in items], [("feishu", "3"), ("mail", "99+")])
        self.assertGreater(c._badges_pills_w(), 40.0)


if __name__ == "__main__":
    unittest.main()
