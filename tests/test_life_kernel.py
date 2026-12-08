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
from floatisle.core.life.kernel import BEHAVIOR_TTL_S, LifeCore
from floatisle.core.life.model import (BEHAVIOR_ACKNOWLEDGE, BEHAVIOR_CURIOUS,
                                       BEHAVIOR_IDLE_VARIATION, BEHAVIOR_REST,
                                       LifeEvent,
                                       PRIORITY_AMBIENT, PRIORITY_CONTEXT,
                                       PRIORITY_IDLE, PRIORITY_SYSTEM,
                                       Personality, PRIORITY_USER)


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
        self.core = LifeCore(clock=self.clock, seed=0)     # rng 固定种子，全程可复现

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
        for src in ("environment", "time"):
            self.core.on_event(_evt(source=src, kind=f"{src}.tick"))
        self.assertEqual((self.core.emotions.valence, self.core.emotions.arousal,
                          self.core.emotions.comfort), (0.0, 0.0, 0.0))

    def test_system_alert_has_gentle_impact_and_acknowledges(self):
        """G2 修订（life-core.md §6 备案）：系统·提醒有轻微正影响 + 优先级 2 轻回应。"""
        decs = self.core.on_event(_evt(source="system", kind="notify.arrived"))
        self.assertAlmostEqual(self.valence(), 0.04, places=6)
        self.assertEqual(len(decs), 1)
        self.assertEqual(decs[0].kind, BEHAVIOR_ACKNOWLEDGE)
        self.assertEqual(decs[0].priority, PRIORITY_SYSTEM)
        decs2 = self.core.on_event(_evt(source="system", kind="notify.arrived"))
        self.assertAlmostEqual(self.valence(), 0.04 + 0.04 / 2.0, places=5)  # 同源同类合并 1/2
        self.assertEqual(decs2, [])                        # ack 冷却压住第二条轻回应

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


def _always_fire():
    """注入确定概率：p 钉到 1.0，自主行为必定命中，测试不再看运气。"""
    return patch.object(kernel, "IDLE_PROBABILITY_BASE", 5.0)


class DecisionTests(_Base):
    """T3：来源 → 行为映射、冷却、用户抢占、频率与概率门。"""

    def test_user_event_yields_acknowledge(self):
        e = _evt(source="user")
        decs = self.core.on_event(e)
        self.assertEqual(len(decs), 1)
        d = decs[0]
        self.assertEqual(d.kind, BEHAVIOR_ACKNOWLEDGE)
        self.assertEqual(d.priority, PRIORITY_USER)
        self.assertEqual(d.reason_event_id, e.event_id)
        self.assertTrue(d.interruptible)
        self.assertAlmostEqual(d.created_at, 1000.0, places=6)

    def test_media_yields_ambient_acknowledge(self):
        e = _evt(source="media", kind="media.started")
        d, = self.core.on_event(e)
        self.assertEqual(d.priority, PRIORITY_AMBIENT)

    def test_agent_yields_curious_scaled_by_curiosity(self):
        e = _evt(source="agent", kind="agent.turn_done")
        hi = LifeCore(clock=self.clock, personality=Personality(curiosity=1.0), seed=0)
        lo = LifeCore(clock=self.clock, personality=Personality(curiosity=0.0), seed=0)
        d_hi, = hi.on_event(e)                     # intensity 1×(0.7+0.6)=1.3 → 裁到 1.0
        d_lo, = lo.on_event(e)                     # 1×0.7
        self.assertEqual(d_hi.kind, BEHAVIOR_CURIOUS)
        self.assertEqual(d_hi.priority, PRIORITY_CONTEXT)
        self.assertAlmostEqual(d_hi.intensity, 1.0, places=6)
        self.assertAlmostEqual(d_lo.intensity, 0.7, places=6)

    def test_env_yields_no_decision(self):
        # environment 仍是无行为无情绪的纯上下文；system 已按 G2 修订改为提醒档
        self.assertEqual(self.core.on_event(_evt(source="environment",
                                                 kind="env.fullscreen")), [])

    def test_acknowledge_cooldown_shared_across_sources(self):
        self.core.on_event(_evt(source="user"))            # ack 冷却开表
        self.assertEqual(self.core.on_event(_evt(source="media", kind="media.started")),
                         [])                               # 1s 内媒体 ack 被同一冷却压住
        self.clock.advance(kernel.BEHAVIOR_COOLDOWN_S[BEHAVIOR_ACKNOWLEDGE])
        d, = self.core.on_event(_evt(source="media", kind="media.paused"))
        self.assertEqual(d.kind, BEHAVIOR_ACKNOWLEDGE)     # 冷却过了 → 恢复

    def test_different_kinds_cool_down_independently(self):
        self.core.on_event(_evt(source="user"))            # acknowledge
        d, = self.core.on_event(_evt(source="agent", kind="agent.turn_done"))
        self.assertEqual(d.kind, BEHAVIOR_CURIOUS)         # 不同 kind 不互压

    def test_ttl_and_expiry(self):
        d, = self.core.on_event(_evt(source="user"))
        self.assertAlmostEqual(d.expires_at, d.created_at + BEHAVIOR_TTL_S[d.kind],
                               places=6)
        self.clock.advance(BEHAVIOR_TTL_S[d.kind])
        self.assertTrue(d.is_expired(self.clock.t))        # 到点失效
        self.assertFalse(d.is_expired(self.clock.t - 0.001))

    def test_user_event_suppresses_autonomous(self):
        with _always_fire():
            self.core.on_event(_evt(source="user"))        # 用户刚互动
            self.assertEqual(self.core.on_event(_evt(source="time", kind="time.idle",
                                                     intensity=None)), [])
            self.clock.advance(kernel.USER_PREEMPT_WINDOW_S + 1.0)
            d, = self.core.on_event(_evt(source="time", kind="time.idle", intensity=None))
            self.assertEqual(d.kind, BEHAVIOR_IDLE_VARIATION)   # 压制窗过了才轮到自主
            self.assertEqual(d.priority, PRIORITY_IDLE)

    def test_autonomous_global_gap(self):
        """同类两次自主产出之间至少隔一个节奏窗口（G2.2 T2：按类窗口）。"""
        with _always_fire():
            lo, hi = kernel.AUTONOMOUS_WINDOWS_S[BEHAVIOR_IDLE_VARIATION]
            d1, = self.core.on_event(_evt(source="time", kind="time.idle", intensity=None))
            self.assertEqual(d1.kind, BEHAVIOR_IDLE_VARIATION)
            self.assertEqual(self.core.on_event(_evt(source="time", kind="time.idle",
                                                     intensity=None)), [])   # 立刻再来被压
            self.clock.advance(hi + 1.0)               # 窗口上限都过了：冷却与窗口必都放行
            d2, = self.core.on_event(_evt(source="time", kind="time.idle", intensity=None))
            self.assertEqual(d2.kind, BEHAVIOR_IDLE_VARIATION)
            self.assertGreaterEqual(d2.created_at - d1.created_at, lo)

    def test_no_two_autonomous_within_min_window(self):
        """长时静默模拟：每类自主行为受自身节奏窗约束，绝不高频刷（规范 §5/§9）。

        G2.2 T2 修订钉子：按类窗口替代原全局间隔；一次询问最多一个决策；
        事件路径与询问路径共用同类冷却。
        """
        fired: dict = {}
        total = 0
        for _ in range(int(10 * 3600 / 30)):               # 10 小时，每 30s 问一次
            self.clock.advance(30.0)
            decs = self.core.due_behaviors()
            self.assertLessEqual(len(decs), 1)             # 一次最多一个
            for d in decs:
                fired.setdefault(d.kind, []).append(d.created_at)
                total += 1
        self.assertGreater(total, 0)                       # 十小时里总会来几个
        self.assertEqual(set(fired), set(kernel.AUTONOMOUS_WINDOWS_S))  # 三档都会出场
        for kind, ats in fired.items():
            lo = kernel.AUTONOMOUS_WINDOWS_S[kind][0]
            for a, b in zip(ats, ats[1:]):
                self.assertGreaterEqual(b - a, lo, kind)   # 同类间隔 ≥ 窗口下限
        self.assertLessEqual(total / 10.0, 120.0)          # 合计 ≤120 次/时（好奇档上限）

    def test_first_due_ask_schedules_without_firing(self):
        """首次询问只排班不出场：启动后先自然待机一个窗口（真机矩阵第 1 条）。"""
        with _always_fire():
            self.assertEqual(self.core.due_behaviors(), [])
            scheduled = dict(self.core._next_autonomous_at)
            self.assertEqual(set(scheduled), set(kernel.AUTONOMOUS_WINDOWS_S))
            for kind, at in scheduled.items():
                lo, hi = kernel.AUTONOMOUS_WINDOWS_S[kind]
                self.assertGreaterEqual(at - self.clock.t, lo, kind)
                self.assertLessEqual(at - self.clock.t, hi, kind)

    def test_each_tier_fires_within_window(self):
        """三档自主行为都在自己的窗口（+询问粒度容差）内首次出场，不互相饿死。"""
        with _always_fire():
            self.assertEqual(self.core.due_behaviors(), [])    # 首问只排班
            seen: dict = {}
            t0 = self.clock.t
            for _ in range(200):                               # 最多 100 分钟
                self.clock.advance(30.0)
                for d in self.core.due_behaviors():
                    seen.setdefault(d.kind, d.created_at - t0)
                if len(seen) == len(kernel.AUTONOMOUS_WINDOWS_S):
                    break
            self.assertEqual(len(seen), len(kernel.AUTONOMOUS_WINDOWS_S))
            for kind, at in seen.items():
                lo, hi = kernel.AUTONOMOUS_WINDOWS_S[kind]
                self.assertGreaterEqual(at, lo - 30.0, kind)   # 询问粒度 30s 容差
                self.assertLessEqual(at, hi + 90.0, kind)      # 每轮至多让位给两个欠账类

    def test_due_respects_same_kind_cooldown_after_event(self):
        """事件路径刚出过 curious，询问路径的同类冷却照旧压住（两类门取与）。"""
        with _always_fire():
            self.assertEqual(self.core.due_behaviors(), [])    # 先排班
            self.core.on_event(_evt(source="agent", kind="agent.turn"))
            self.clock.advance(1.0)
            self.assertEqual(self.core.due_behaviors(), [])    # curious 冷却 30s 内不出

    def test_seed_reproducibility(self):
        """同种子 + 同事件序列 + 同时间步 → 逐字段相同的决策序列（规范 §9）。"""
        def run(core: LifeCore, clock: _Clock) -> list:
            out = []
            for step in range(20):
                clock.advance(400.0)
                e = _evt(source="time", kind="time.idle", intensity=None,
                         event_id=f"rep{step}")
                out.extend((d.kind, d.intensity, d.priority, d.expires_at)
                           for d in core.on_event(e))
                out.extend((d.kind, d.intensity) for d in core.due_behaviors())
            return out
        self.assertEqual(run(LifeCore(clock=_Clock(), seed=42), _Clock()),
                         run(LifeCore(clock=_Clock(), seed=42), _Clock()))


class FacadeTests(_Base):
    """T4：异常兜底、快照、复位。"""

    def test_exception_rolls_back_and_counts(self):
        e = _evt()
        self.core.on_event(e)                              # 先有真实状态
        pre = (self.core.emotions.valence, self.core.emotions.arousal,
               self.core.emotions.comfort)

        def boom(self_core, event):
            raise RuntimeError("注入的故障")

        with patch.object(LifeCore, "_apply_impression", boom):
            self.assertEqual(self.core.on_event(_evt()), [])
            self.assertEqual(self.core.ignored_errors, 1)
            self.assertAlmostEqual(self.core.emotions.valence, pre[0], places=9)
        self.clock.advance(kernel.BEHAVIOR_COOLDOWN_S[BEHAVIOR_ACKNOWLEDGE] + 1.0)
        d, = self.core.on_event(_evt())                    # 之后照常工作
        self.assertEqual(d.kind, BEHAVIOR_ACKNOWLEDGE)

    def test_reset_restores_newborn_state(self):
        self.core.on_event(_evt(source="user"))
        self.core.on_event(_evt(source="time", kind="time.idle", intensity=None))
        self.core.reset()
        fresh = LifeCore(clock=self.clock, seed=0)
        self.assertEqual(self.core.snapshot(), fresh.snapshot())   # 与新实例等价
        self.assertEqual(self.core.ignored_errors, 0)

    def test_reset_clears_dedupe_and_cooldowns(self):
        e = _evt(source="user")
        self.core.on_event(e)
        self.clock.advance(kernel.BEHAVIOR_COOLDOWN_S[BEHAVIOR_ACKNOWLEDGE])
        self.core.reset()
        d, = self.core.on_event(e)                         # 同 id 重新生效（去重表已清）
        self.assertEqual(d.kind, BEHAVIOR_ACKNOWLEDGE)

    def test_reset_rebuilds_rng_for_replay(self):
        """复位重建 rng：同种子复位后，与全新实例对未来序列给出相同决策
        （否则抖动抽取错位，「随机可复现」在复位场景失效）。"""
        with _always_fire():
            def future(core: LifeCore, clock: _Clock) -> list:
                out = []
                for step in range(6):
                    clock.advance(700.0)
                    out.extend((d.kind, d.expires_at) for d in core.due_behaviors())
                    e = _evt(source="time", kind="time.idle", intensity=None,
                             event_id=f"rp{step}")
                    out.extend((d.kind,) for d in core.on_event(e))
                return out

            ca, cb = _Clock(), _Clock()
            a = LifeCore(clock=ca, seed=9)
            a.on_event(_evt(source="user", event_id="warmup"))   # 先消耗一段状态与 rng
            a.reset()
            b = LifeCore(clock=cb, seed=9)
            self.assertEqual(future(a, ca), future(b, cb))

    def test_probability_zero_never_fires(self):
        with patch.object(kernel, "IDLE_PROBABILITY_BASE", 0.0):
            for _ in range(50):                            # 概率门为 0：永不产出
                self.clock.advance(600.0)
                self.assertEqual(self.core.due_behaviors(), [])

    def test_due_behaviors_keeps_emotions_untouched(self):
        self.core.on_event(_evt(source="user"))
        before = (self.core.emotions.valence, self.core.emotions.arousal,
                  self.core.emotions.comfort)
        with patch.object(kernel, "IDLE_PROBABILITY_BASE", 0.0):
            self.core.due_behaviors()
        self.assertEqual((self.core.emotions.valence, self.core.emotions.arousal,
                          self.core.emotions.comfort), before)   # 纯查询不动状态


class MatrixTests(_Base):
    """T5：life-core.md §9 清单查漏补全。"""

    def test_life_without_agent_scenario(self):
        """无 Agent 的完整工作场景：只有用户 / 媒体 / 时间的 5 分钟会话。"""
        personality_before = self.core._personality
        kinds = set()
        with _always_fire():
            for step in range(30):                          # 5 分钟，每 10s 一个事实
                self.clock.advance(10.0)
                if step % 3 == 0:
                    e = _evt(source="user", kind="interaction.tap",
                             event_id=f"ua{step}")
                elif step % 3 == 1:
                    e = _evt(source="media", kind="media.started",
                             event_id=f"ma{step}", intensity=None, confidence=None)
                else:
                    e = _evt(source="time", kind="time.idle",
                             event_id=f"ta{step}", intensity=None, confidence=None)
                for d in self.core.on_event(e):
                    kinds.add(d.kind)
                for d in self.core.due_behaviors():
                    kinds.add(d.kind)
        self.assertTrue(kinds <= {BEHAVIOR_ACKNOWLEDGE, BEHAVIOR_IDLE_VARIATION,
                                  BEHAVIOR_CURIOUS, BEHAVIOR_REST},
                        f"出现了预期外的行为：{kinds}")   # G2.2 T2：自主好奇/放松也属预期
        for v in (self.core.emotions.valence, self.core.emotions.arousal,
                  self.core.emotions.comfort):
            self.assertGreaterEqual(v, -1.0)
            self.assertLessEqual(v, 1.0)                    # 全程有界
        self.assertEqual(self.core._personality, personality_before)   # 人格没被事件改写
        self.assertEqual(self.core.ignored_errors, 0)       # 零异常

    def test_extreme_personalities_stay_in_bounds(self):
        for p in (Personality(sociability=0.0, calmness=0.0, playfulness=0.0),
                  Personality(sociability=1.0, calmness=1.0, playfulness=1.0)):
            core = LifeCore(personality=p, clock=self.clock, seed=0)
            for step in range(20):
                self.clock.advance(60.0)
                core.on_event(_evt(source="user", event_id=f"xp{step}"))
            for v in (core.emotions.valence, core.emotions.arousal,
                      core.emotions.comfort):
                self.assertGreaterEqual(v, -1.0)
                self.assertLessEqual(v, 1.0)


class LifePackagePurityTests(unittest.TestCase):
    """T5/T6：core/life 全包 import 纯净审计——只许标准库白名单 + 包内相对导入，
    未来新增模块自动纳入（规范 §11 第一条）。"""

    _ALLOWED_ROOTS = {"__future__", "math", "random", "time", "collections", "dataclasses"}

    def test_every_module_in_package_is_pure(self):
        pkg_dir = Path(kernel.__file__).resolve().parent
        modules = sorted(pkg_dir.glob("*.py"))
        self.assertGreaterEqual(len(modules), 3)            # __init__ + model + kernel
        for path in modules:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        root = alias.name.split(".")[0]
                        self.assertIn(root, self._ALLOWED_ROOTS,
                                      f"{path.name} 导入了 {alias.name}")
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    root = (node.module or "").split(".")[0]
                    self.assertIn(root, self._ALLOWED_ROOTS,
                                  f"{path.name} 从 {node.module} 导入")
