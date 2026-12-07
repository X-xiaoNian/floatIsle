# -*- coding: utf-8 -*-
"""core/life/kernel.py 内核单测（G1 T2：情绪演化 + 事件管道；T3/T4 用例随后补）。

验收门（docs/ROADMAP.md G1 T2）：注入时钟下验证时间跳变封顶、衰减时间常数、
重复 / 过期 / 乱序 / 超限各一例。全部确定性：假钟手动拨针，不 sleep、不建
QApplication、不依赖真实随机数。
"""
from __future__ import annotations

import ast
import math
import unittest
from pathlib import Path
from unittest.mock import patch

from floatisle.core.life import kernel
from floatisle.core.life.kernel import LifeCore
from floatisle.core.life.model import LifeEvent, Personality


class _Clock:
    """手动拨针的假单调钟。"""

    def __init__(self, t: float = 1000.0):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float):
        self.t += dt


_SEQ = [0]


def _evt(source: str = "user", kind: str = "interaction.tap", **kw) -> LifeEvent:
    _SEQ[0] += 1
    base = dict(event_id=f"e{_SEQ[0]}", source=source, kind=kind,
                occurred_at=1000.0, intensity=1.0, confidence=1.0)
    base.update(kw)
    return LifeEvent(**base)


class _Base(unittest.TestCase):
    def setUp(self):
        self.clock = _Clock()
        self.core = LifeCore(clock=self.clock)

    def valence(self) -> float:
        return self.core.emotions.valence


class EvolutionTests(_Base):
    def test_user_event_lifts_emotions(self):
        self.core.on_event(_evt())
        # 默认人格 sociability=0.5 → valence 调制 0.6+0.8×0.5=1.0，故 valence 就是基值
        self.assertAlmostEqual(self.valence(), 0.15, places=6)
        self.assertAlmostEqual(self.core.emotions.arousal, 0.10, places=6)
        self.assertAlmostEqual(self.core.emotions.comfort, 0.05, places=6)

    def test_media_weaker_than_user(self):
        self.core.on_event(_evt(source="media", kind="media.started"))
        self.assertAlmostEqual(self.valence(), 0.06, places=6)

    def test_context_sources_never_move_emotions(self):
        for src in ("environment", "system", "time"):
            self.core.on_event(_evt(source=src, kind=f"{src}.tick"))
        self.assertEqual((self.core.emotions.valence, self.core.emotions.arousal,
                          self.core.emotions.comfort), (0.0, 0.0, 0.0))

    def test_missing_intensity_confidence_halved(self):
        # 没报强度按 0.5、没报可信度按 0.5：0.15 × 0.25
        self.core.on_event(_evt(intensity=None, confidence=None))
        self.assertAlmostEqual(self.valence(), 0.15 * 0.25, places=6)

    def test_decay_over_one_tau(self):
        self.core.on_event(_evt())
        v0 = self.valence()
        self.clock.advance(kernel.VALENCE_TAU_S)
        self.assertAlmostEqual(self.core.snapshot().valence, v0 / math.e, places=4)

    def test_neutral_deadzone_snaps_to_zero(self):
        self.core.on_event(_evt(intensity=0.03))          # valence ≈ 0.0063
        self.clock.advance(100.0)
        self.assertEqual(self.core.snapshot().valence, 0.0)   # 进死区精确归零


class BackfillTests(_Base):
    def test_sleep_backfill_capped(self):
        with patch.multiple(kernel, MAX_BACKFILL_S=50.0, VALENCE_TAU_S=1000.0):
            self.core.on_event(_evt())
            v0 = self.valence()
            self.clock.advance(7200.0)                     # 长眠 2 小时
            snap = self.core.snapshot()
            # 衰减只按 50s 窗口算一次，绝不按 7200s 算
            self.assertAlmostEqual(snap.valence, v0 * math.exp(-50.0 / 1000.0), places=5)
            self.assertAlmostEqual(snap.clock_at, 1000.0 + 7200.0, places=6)  # 时钟照常前进

    def test_short_gap_not_capped(self):
        with patch.multiple(kernel, MAX_BACKFILL_S=50.0, VALENCE_TAU_S=1000.0):
            self.core.on_event(_evt())
            v0 = self.valence()
            self.clock.advance(30.0)
            self.assertAlmostEqual(self.core.snapshot().valence,
                                   v0 * math.exp(-30.0 / 1000.0), places=5)


class PipelineTests(_Base):
    def test_duplicate_event_id_ignored(self):
        e = _evt()
        self.core.on_event(e)
        v1 = self.valence()
        self.assertEqual(self.core.on_event(e), [])        # 同一个对象再来一次
        self.assertEqual(self.valence(), v1)
        twin = LifeEvent(event_id=e.event_id, source="media", kind="media.started",
                         occurred_at=1000.0, intensity=1.0, confidence=1.0)
        self.core.on_event(twin)                           # 换了内容也只认 id
        self.assertEqual(self.valence(), v1)

    def test_dedupe_lru_capacity(self):
        with patch.object(kernel, "DEDUPE_CAPACITY", 4):
            first = _evt()
            for _ in range(5):                             # 5 个不同事件把 first 挤出表
                self.core.on_event(_evt())
            v1 = self.valence()
            self.core.on_event(first)                      # 已被遗忘 → 重新生效
            self.assertGreater(self.valence(), v1)

    def test_expired_event_dropped(self):
        self.core.on_event(_evt(expires_at=900.0))         # 已过期（时钟 1000）
        self.assertEqual(self.valence(), 0.0)
        self.core.on_event(_evt(expires_at=1010.0))        # 还没过期 → 生效
        self.assertGreater(self.valence(), 0.0)

    def test_out_of_order_arrival_is_safe(self):
        """乱序策略：occurred_at 只作记录，事件照常处理，内核时钟不倒退。"""
        self.core.on_event(_evt(occurred_at=100.0))        # 时间戳远早于内核时钟
        self.assertAlmostEqual(self.valence(), 0.15, places=6)
        snap = self.core.snapshot()
        self.assertAlmostEqual(snap.clock_at, 1000.0, places=6)
        self.clock.advance(30.0)
        self.core.on_event(_evt(occurred_at=50.0))         # 又一个更早的
        self.assertGreater(self.valence(), 0.15)           # 照常累加，没丢

    def test_merge_gain_diminishing(self):
        for _ in range(3):                                 # 同窗口同 (source, kind)：1、1/2、1/3
            self.core.on_event(_evt())
        self.assertAlmostEqual(self.valence(),
                               0.15 * (1.0 + 0.5 + 1.0 / 3.0), places=5)

    def test_window_expiry_restores_full_gain(self):
        self.core.on_event(_evt())
        self.clock.advance(kernel.RECENT_WINDOW_S + 1.0)
        self.core.on_event(_evt())                         # 窗外 → 全额；首笔衰减 31s
        self.assertAlmostEqual(self.valence(),
                               0.15 + 0.15 * math.exp(-31.0 / kernel.VALENCE_TAU_S),
                               places=4)

    def test_different_kind_keeps_full_gain(self):
        self.core.on_event(_evt(kind="interaction.tap"))
        self.core.on_event(_evt(kind="interaction.drag"))  # 不同 kind 不合并
        self.assertAlmostEqual(self.valence(), 0.15 * 2.0, places=5)

    def test_accumulation_bounded(self):
        for _ in range(100):
            self.core.on_event(_evt())                     # 合并递减 + 裁剪，涨幅有界
        self.assertLessEqual(self.valence(), 1.0)          # 永不越上界
        self.assertGreater(self.valence(), 0.5)            # 但也确实涨了
        self.assertLessEqual(self.core.emotions.arousal, 1.0)


class SnapshotAndPurityTests(unittest.TestCase):
    def test_snapshot_isolated_from_later_events(self):
        clock = _Clock()
        core = LifeCore(clock=clock)
        core.on_event(_evt(event_id="a"))
        snap = core.snapshot()
        core.on_event(_evt(event_id="b"))
        self.assertAlmostEqual(snap.valence, 0.15, places=6)   # 快照存值不存引用

    def test_on_event_rejects_foreign_objects(self):
        core = LifeCore(clock=_Clock())
        with self.assertRaises(TypeError):
            core.on_event({"event_id": "x", "source": "user"})   # 裸 dict 不是 LifeEvent

    def test_kernel_imports_are_pure(self):
        """G1 红线：kernel.py 只许标准库白名单 + 包内相对导入。"""
        allowed = {"__future__", "math", "random", "time", "collections"}
        tree = ast.parse(Path(kernel.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertIn(alias.name.split(".")[0], allowed,
                                  f"kernel.py 导入了 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.level:                     # .model 这类包内相对导入放行
                    continue
                self.assertIn((node.module or "").split(".")[0], allowed,
                              f"kernel.py 从 {node.module} 导入")

    def test_default_personality_personality_getter_snapshot(self):
        core = LifeCore(personality=Personality(sociability=1.0), clock=_Clock())
        core.on_event(_evt())                      # sociability=1 → valence 增益 1.4 全开
        self.assertAlmostEqual(core.emotions.valence, 0.15 * 1.4, places=6)
