# -*- coding: utf-8 -*-
"""core/life/model.py 领域模型单测（G1 T1）。

验收门（docs/ROADMAP.md G1 T1）：边界裁剪、白名单拒绝、frozen 不可变、
模块 import 无 PySide6 / ctypes / 网络。全部纯 Python，不建 QApplication。
"""
from __future__ import annotations

import ast
import dataclasses
import math
import unittest
from pathlib import Path

from floatisle.core.life import model
from floatisle.core.life.model import (BEHAVIOR_IDLE_VARIATION, BEHAVIOR_REST,
                                       BehaviorDecision, EmotionState, LifeEvent,
                                       LifeSnapshot, Personality, PRIORITY_IDLE,
                                       PRIORITY_USER)


def _evt(**kw) -> LifeEvent:
    base = dict(event_id="e1", source="media", kind="media.started", occurred_at=100.0)
    base.update(kw)
    return LifeEvent(**base)


class EmotionStateTests(unittest.TestCase):
    def test_default_neutral(self):
        e = EmotionState()
        self.assertEqual((e.valence, e.arousal, e.comfort), (0.0, 0.0, 0.0))

    def test_clamps_to_unit_range(self):
        e = EmotionState(valence=2.0, arousal=-3.0, comfort=0.5)
        self.assertEqual((e.valence, e.arousal, e.comfort), (1.0, -1.0, 0.5))

    def test_rejects_non_numeric(self):
        with self.assertRaises(ValueError):
            EmotionState(valence="happy")
        with self.assertRaises(ValueError):
            EmotionState(arousal=float("nan"))


class PersonalityTests(unittest.TestCase):
    def test_default_fixed(self):
        p = Personality()
        self.assertEqual((p.sociability, p.curiosity, p.calmness, p.playfulness),
                         (0.5, 0.5, 0.5, 0.5))

    def test_clamps_to_unit_range(self):
        p = Personality(sociability=1.5, curiosity=-1.0)
        self.assertEqual(p.sociability, 1.0)
        self.assertEqual(p.curiosity, 0.0)

    def test_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            Personality().calmness = 0.9


class LifeEventTests(unittest.TestCase):
    def test_roundtrip_fields(self):
        e = _evt(intensity=0.8, confidence=None,
                 context=(("app", "code.exe"),), expires_at=200.0)
        self.assertEqual(e.event_id, "e1")
        self.assertEqual(e.source, "media")
        self.assertEqual(e.kind, "media.started")
        self.assertEqual(e.occurred_at, 100.0)
        self.assertEqual(e.intensity, 0.8)
        self.assertIsNone(e.confidence)
        self.assertEqual(e.context, (("app", "code.exe"),))
        self.assertEqual(e.expires_at, 200.0)

    def test_empty_identity_rejected(self):
        with self.assertRaises(ValueError):
            _evt(event_id="")
        with self.assertRaises(ValueError):
            _evt(kind="  ")

    def test_source_whitelist(self):
        _evt(source="agent")                      # 合法
        with self.assertRaises(ValueError):
            _evt(source="Media")                  # 大小写也算白名单外
        with self.assertRaises(ValueError):
            _evt(source="keyboard")

    def test_nonfinite_and_nonnumeric_time_rejected(self):
        with self.assertRaises(ValueError):
            _evt(occurred_at=float("inf"))
        with self.assertRaises(ValueError):
            _evt(occurred_at="昨天")
        with self.assertRaises(ValueError):
            _evt(occurred_at=True)

    def test_intensity_confidence_clamped_or_none(self):
        self.assertEqual(_evt(intensity=1.7).intensity, 1.0)
        self.assertEqual(_evt(confidence=-2).confidence, 0.0)
        self.assertIsNone(_evt(intensity=None).intensity)
        self.assertIsNone(_evt(confidence=None).confidence)

    def test_context_rules(self):
        self.assertIsNone(_evt().context)
        c = _evt(context=[["app", "code"], ("window", "main")]).context
        self.assertEqual(c, (("app", "code"), ("window", "main")))   # list 也收，统一转 tuple
        with self.assertRaises(ValueError):
            _evt(context=(("app",),))                # 不是二元组
        with self.assertRaises(ValueError):
            _evt(context=((3, "x"),))                # 键不是字符串
        with self.assertRaises(ValueError):
            _evt(context=(("", "x"),))               # 空键
        with self.assertRaises(ValueError):
            _evt(context=((f"k{i}", "v") for i in range(model.CONTEXT_MAX_PAIRS + 1)))

    def test_context_value_truncated(self):
        c = _evt(context=(("app", "x" * 500),)).context
        self.assertEqual(len(c[0][1]), model.CONTEXT_MAX_VALUE)

    def test_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            _evt().kind = "other"

    def test_infinite_expires_rejected(self):
        with self.assertRaises(ValueError):
            _evt(expires_at=math.inf)


class BehaviorDecisionTests(unittest.TestCase):
    def test_kind_whitelist(self):
        d = BehaviorDecision(kind=BEHAVIOR_REST, created_at=1.0)
        self.assertEqual(d.kind, BEHAVIOR_REST)
        with self.assertRaises(ValueError):
            BehaviorDecision(kind="mood:happy", created_at=1.0)   # 表情编号不许出现在输出里
        with self.assertRaises(ValueError):
            BehaviorDecision(kind="", created_at=1.0)

    def test_priority_validated(self):
        d = BehaviorDecision(kind=BEHAVIOR_REST, priority=PRIORITY_USER, created_at=1.0)
        self.assertEqual(d.priority, PRIORITY_USER)
        for bad in (0, 6, "3", True, 2.5):
            with self.assertRaises(ValueError):
                BehaviorDecision(kind=BEHAVIOR_REST, priority=bad, created_at=1.0)

    def test_intensity_clamped_and_interruptible_coerced(self):
        d = BehaviorDecision(kind=BEHAVIOR_REST, intensity=9.0, interruptible=0,
                             created_at=1.0)
        self.assertEqual(d.intensity, 1.0)
        self.assertIs(d.interruptible, False)

    def test_is_expired(self):
        d = BehaviorDecision(kind=BEHAVIOR_IDLE_VARIATION, expires_at=10.0, created_at=0.0)
        self.assertFalse(d.is_expired(9.999))
        self.assertTrue(d.is_expired(10.0))          # 到点即失效
        never = BehaviorDecision(kind=BEHAVIOR_IDLE_VARIATION, created_at=0.0)
        self.assertFalse(never.is_expired(1e12))     # 无期限永不过期

    def test_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            BehaviorDecision(kind=BEHAVIOR_REST, created_at=1.0).intensity = 0.1


class LifeSnapshotTests(unittest.TestCase):
    def test_stores_values_not_reference(self):
        e = EmotionState(valence=0.3)
        p = Personality()
        s = LifeSnapshot.from_state(e, p, clock_at=42.0)
        e.valence = 0.9                               # 快照后改情绪，快照不动
        self.assertEqual(s.valence, 0.3)
        self.assertEqual(s.clock_at, 42.0)
        self.assertEqual(s.personality, p)

    def test_frozen(self):
        s = LifeSnapshot.from_state(EmotionState(), Personality(), 0.0)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            s.valence = 1.0


class ImportPurityTests(unittest.TestCase):
    """G1 红线：model.py 只许依赖标准库白名单（AST 级审计，不看注释与字符串）。"""

    _ALLOWED_ROOTS = {"__future__", "dataclasses", "math"}

    def test_model_imports_are_pure(self):
        tree = ast.parse(Path(model.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    self.assertIn(root, self._ALLOWED_ROOTS, f"model.py 导入了 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".")[0]
                self.assertIn(root, self._ALLOWED_ROOTS, f"model.py 从 {node.module} 导入")

    def test_whitelists_are_frozen(self):
        self.assertIsInstance(model.EVENT_SOURCES, frozenset)
        self.assertIsInstance(model.BEHAVIOR_KINDS, frozenset)
        self.assertEqual(len(model.BEHAVIOR_KINDS), 6)
        self.assertIn(BEHAVIOR_REST, model.BEHAVIOR_KINDS)
