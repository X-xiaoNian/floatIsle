# -*- coding: utf-8 -*-
"""休息教练（ui/rest.py）的判定与提醒测试。

替身全部写在测试文件里（FakeLiving / FakeFace / FakeIsland），不给生产代码加钩子。
RestCoach 的 tick() 是唯一状态推进入口，测试直接调它，不经事件循环；
输入空闲与单调时钟经构造参数注入（docs/rest-coach/README.md §5）。
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from floatisle.core.config import cfg
from floatisle.ui.compact import REST_MOODS
from floatisle.ui.rest import RestCoach


class FakeLiving:
    def __init__(self, log):
        self.enabled = True
        self.log = log

    def bump(self):
        self.log.append("bump")

    def wants_strip(self):
        return False


class FakeFace:
    def __init__(self, log):
        self.log = log

    def flash(self, mood, duration=1.2):
        self.log.append(("face", mood))


class FakeIsland:
    def __init__(self, log):
        self.log = log

    def activity(self, act, duration=2.4):
        self.log.append(("activity", act))


def make_coach(rest_cfg, idle, clock, **kw):
    """按测试配置建一个 RestCoach：tick 0.05s，触发出手全部是替身。"""
    cfg.data["island"]["living"] = {"enabled": True, "rest": dict(rest_cfg)}
    log = []
    coach = RestCoach(living=FakeLiving(log), face=FakeFace(log),
                      island=FakeIsland(log), tick_s=0.05,
                      idle_fn=lambda: idle[0], clock=lambda: clock[0], **kw)
    return coach, log


class RestCoachTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def tearDown(self):
        cfg.data["island"] = {}

    # ------------------------------------------------------------ 提醒本身
    def test_triggers_then_snoozes_then_fires_again(self):
        clock = [1000.0]
        idle = [0.0]
        coach, log = make_coach({"work_min": 0, "afk_reset_min": 5, "snooze_min": 10},
                                idle, clock)
        coach.tick()    # work_min=0：第一个活跃 tick 就提醒
        self.assertEqual([e[0] if isinstance(e, tuple) else e for e in log],
                         ["face", "bump", "activity"])
        act = log[2][1]
        self.assertEqual(act["title"], "起来走走")
        self.assertIn("0 分钟", act["sub"])
        self.assertEqual(coach.working_s, 0.05)      # 计时不清零
        # 静默期内不重复
        clock[0] += 60.0
        coach.tick()
        self.assertEqual(len(log), 3)
        # 静默期（10 分钟）一过，仍在阈值上 → 再提一次
        clock[0] += 10 * 60.0 + 1.0
        coach.tick()
        self.assertEqual(len(log), 6)

    def test_mood_comes_from_rest_set(self):
        seen = []
        clock = [1000.0]
        cfg.data["island"]["living"] = {"enabled": True, "rest": {"work_min": 0}}
        coach = RestCoach(living=FakeLiving(seen), face=FakeFace(seen),
                          island=FakeIsland(seen), tick_s=0.05,
                          idle_fn=lambda: 0.0, clock=lambda: clock[0])
        for _ in range(12):
            clock[0] += 11 * 60.0    # 每次 11 分钟，跳过 10 分钟静默
            coach.tick()
        moods = [e[1] for e in seen if isinstance(e, tuple) and e[0] == "face"]
        self.assertTrue(moods)
        for mood in moods:
            self.assertIn(mood, REST_MOODS)

    # ------------------------------------------------------------ 计时规则
    def test_no_input_does_not_accumulate(self):
        idle = [0.05]    # 恰好等于 tick_s：整轮没动 → 不累计（严格小于才累计）
        coach, log = make_coach({"work_min": 50}, idle, [1000.0])
        coach.tick()
        self.assertEqual(coach.working_s, 0.0)
        self.assertEqual(log, [])

    def test_afk_resets_counter_and_snooze(self):
        idle = [0.0]
        clock = [1000.0]
        coach, log = make_coach({"work_min": 0, "afk_reset_min": 5, "snooze_min": 10},
                                idle, clock)
        coach.tick()                       # 先提醒一次，进入静默
        self.assertEqual(len(log), 3)
        idle[0] = 5 * 60.0                 # 离开 5 分钟 = 休息过
        coach.tick()
        self.assertEqual(coach.working_s, 0.0)
        # 静默也被解除：回来干活立即满足阈值 → 马上再提醒，不用等 10 分钟
        idle[0] = 0.0
        coach.tick()
        self.assertEqual(len(log), 6)

    def test_threshold_respected_with_default_work_min(self):
        # work_min 用默认 50：先停在阈值前一刻（差两个 tick），再逐 tick 越过阈值
        idle = [0.0]
        coach, log = make_coach({"work_min": 50, "snooze_min": 0}, idle, [1000.0])
        coach.working_s = 50 * 60.0 - 0.10
        coach.tick()                          # 2999.95 < 3000 → 不提醒
        self.assertEqual(log, [])
        coach.tick()                          # 3000.0 ≥ 3000 → 提醒
        self.assertEqual(len(log), 3)
        self.assertAlmostEqual(coach.working_s, 50 * 60.0, places=6)

    # ------------------------------------------------------------ 跳过条件
    def test_living_disabled_skips_prompt(self):
        idle = [0.0]
        coach, log = make_coach({"work_min": 0}, idle, [1000.0])
        coach.living.enabled = False
        coach.tick()
        self.assertEqual(log, [])
        self.assertGreater(coach.working_s, 0.0)     # 跳过但计时保留

    def test_fullscreen_skips_prompt(self):
        idle = [0.0]
        coach, log = make_coach({"work_min": 0}, idle, [1000.0])
        coach.living.wants_strip = lambda: True
        coach.tick()
        self.assertEqual(log, [])

    # ------------------------------------------------------------ 开关
    def test_disabled_stops_and_zeroes(self):
        idle = [0.0]
        coach, log = make_coach({"work_min": 0, "enabled": False}, idle, [1000.0])
        coach.working_s = 999.0
        coach.tick()                       # tick 里发现关着 → 自停 + 归零
        self.assertEqual(log, [])
        self.assertEqual(coach.working_s, 0.0)
        self.assertFalse(coach._timer.isActive())

    def test_reload_starts_and_stops(self):
        coach, _ = make_coach({"work_min": 50, "enabled": True}, [0.0], [1000.0])
        coach.reload()
        self.assertTrue(coach._timer.isActive())
        cfg.data["island"]["living"]["rest"]["enabled"] = False
        coach.reload()
        self.assertFalse(coach._timer.isActive())
        self.assertEqual(coach.working_s, 0.0)

    def test_bad_numbers_fall_back_to_defaults(self):
        coach, _ = make_coach({"work_min": "abc", "afk_reset_min": None,
                               "snooze_min": -3}, [0.0], [1000.0])
        # work_min 解析失败回退默认 50；afk_reset_min=None → float(None) 抛 → 回退 5
        self.assertEqual(coach._num(coach._rest_cfg(), "work_min", 50.0), 50.0)
        self.assertEqual(coach._num(coach._rest_cfg(), "afk_reset_min", 5.0), 5.0)
        self.assertEqual(coach._num(coach._rest_cfg(), "snooze_min", 10.0), 10.0)


if __name__ == "__main__":
    unittest.main()
