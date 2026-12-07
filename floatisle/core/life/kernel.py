# -*- coding: utf-8 -*-
"""LifeCore 内核：情绪演化 + 事件管道（G1 T2），行为决策与门面在 T3/T4 补全。

纯标准库，禁止 import PySide6 / UI / Windows API / 网络 / 任何 floatisle 模块
（验收门 docs/ROADMAP.md G1；tests/test_life_kernel.py 用 AST 审计）。
设计依据：docs/架构/life-core.md §3.1 / §4 / §6。本模块敲定的策略：

- **惰性演化**：情绪只在事件到达或快照时补算衰减，内核自身零 timer 零线程
  （规范 §1.1 / §4）；宿主注入单调钟（clock 可调用对象，time.monotonic 语义）。
- **时钟**：内核时钟 = max(旧时钟, 宿主时钟)，永不倒退；事件按到达顺序处理，
  occurred_at 仅作记录与诊断，不参与衰减计算（乱序策略，规范 §3.1）。
- **休眠封顶**：两次推进间隔超过 MAX_BACKFILL_S 时只按窗口上限衰减一次，
  时钟照常前进——长眠醒来不许情绪巨大跳变（规范 §4）。
- **合并收益**：RECENT_WINDOW_S 内同 (source, kind) 重复事件按 1/n 递减，
  连续消息推不高情绪（规范 §4「同类事件合并或递减收益」）。
- **来源权重**（规范 §6 首期策略）：user / media / agent 有轻微正影响，
  environment / system / time 只作上下文、完全不动情绪；内置表没有任何
  负项——「负面事件不自动等于负面情绪」。具体事件类型的细分权重
  由 G2 适配层决定，G1 内核只认来源。
- **诊断**：异常与丢弃只累加 `ignored_errors` 计数，不落盘、不抛出；
  要不要写日志由宿主决定（内核保持零依赖，模块可独立失效）。
"""
from __future__ import annotations

import math
import random
import time
from collections import OrderedDict

from .model import (SOURCE_AGENT, SOURCE_ENVIRONMENT, SOURCE_MEDIA, SOURCE_SYSTEM,
                    SOURCE_TIME, SOURCE_USER, EmotionState, LifeEvent,
                    LifeSnapshot, Personality)

# 无事件时向中性基线指数回归的时间常数（秒）。数值越小忘得越快。
VALENCE_TAU_S = 120.0
AROUSAL_TAU_S = 45.0
COMFORT_TAU_S = 90.0

MAX_BACKFILL_S = 600.0   # 休眠补算窗口：一次最多按 10 分钟衰减，防巨大跳变
NEUTRAL_EPS = 0.004      # 衰减死区：幅值小于它直接归零，避免留无限尾数
DEDUPE_CAPACITY = 512    # event_id 去重表的 LRU 上限
RECENT_WINDOW_S = 30.0   # 同类事件合并收益窗口
RECENT_CAPACITY = 64     # 合并计数表的容量上限（防未知来源刷表）
DEFAULT_INTENSITY = 0.5    # 事件没报强度时按中性强度计，不夸大
DEFAULT_CONFIDENCE = 0.5   # 事件没报可信度时保守打半折
MAX_IMPULSE = 0.25         # 单事件单轴最大变化量（来源表G1用不到顶，防 G2 注册大值）

# 来源级默认情绪影响 (d_valence, d_arousal, d_comfort)，规范 §6 首期策略。
SOURCE_IMPRESSIONS = {
    SOURCE_USER: (0.15, 0.10, 0.05),        # 互动：轻微愉悦 + 激活
    SOURCE_MEDIA: (0.06, 0.04, 0.0),        # 媒体：低到中权重
    SOURCE_AGENT: (0.04, 0.02, 0.0),        # Agent：默认低权重
    SOURCE_ENVIRONMENT: (0.0, 0.0, 0.0),    # 上下文：不直接等于情绪
    SOURCE_SYSTEM: (0.0, 0.0, 0.0),         # 生命周期恢复：不作情绪刺激
    SOURCE_TIME: (0.0, 0.0, 0.0),           # 时间事实：低频触发，不动情绪
}


def _relax(value: float, dt: float, tau: float) -> float:
    """向 0 指数回归一步：v * exp(-dt/tau)，幅值进死区直接归零。"""
    v = value * math.exp(-dt / tau)
    return 0.0 if abs(v) < NEUTRAL_EPS else v


class LifeCore:
    """数字生命领域内核。宿主逐事件调用 on_event，同步拿决策；不持有任何线程。"""

    def __init__(self, personality: Personality | None = None,
                 clock=None, seed: int | None = None):
        self._personality = personality if personality is not None else Personality()
        self._clock = clock if clock is not None else time.monotonic
        self._rng = random.Random(seed)
        self._emotions = EmotionState()
        self._now = float(self._clock())          # 内核时钟（单调，秒）
        self._last_event_at: float | None = None  # 最近一次真实事件到达的内核时钟
        self._dedupe: OrderedDict[str, bool] = OrderedDict()   # event_id -> True（LRU）
        self._recent: OrderedDict[tuple, list] = OrderedDict()  # (src,kind) -> [at, n]
        self.ignored_errors = 0                   # 诊断计数；宿主决定要不要落盘

    # -------------------------------------------------- 时间演化（惰性）
    def _advance_to(self, now: float):
        """把内核时钟推进到 now 并补算衰减。时钟只前进不倒退；补算量有封顶。"""
        now = float(now)
        if now <= self._now:
            return
        dt = now - self._now
        if dt > MAX_BACKFILL_S:
            dt = MAX_BACKFILL_S          # 休眠封顶：时钟照常前进，衰减只算一窗
        e = self._emotions
        e.valence = _relax(e.valence, dt, VALENCE_TAU_S)
        e.arousal = _relax(e.arousal, dt, AROUSAL_TAU_S)
        e.comfort = _relax(e.comfort, dt, COMFORT_TAU_S)
        self._now = now

    def _merge_gain(self, event: LifeEvent) -> float:
        """同 (source, kind) 在窗口内第 n 次 → 1/n，首次恒为 1。"""
        key = (event.source, event.kind)
        now = self._now
        while self._recent:
            first = next(iter(self._recent))
            if now - self._recent[first][0] <= RECENT_WINDOW_S:
                break
            del self._recent[first]                     # 窗外旧记录惰性清理
        entry = self._recent.get(key)
        if entry is not None and now - entry[0] <= RECENT_WINDOW_S:
            entry[0] = now
            entry[1] += 1
            return 1.0 / entry[1]
        if len(self._recent) >= RECENT_CAPACITY:
            self._recent.popitem(last=False)
        self._recent[key] = [now, 1]
        return 1.0

    def _apply_impression(self, event: LifeEvent):
        """把一个事件的情绪影响落进状态：校验已在模型层做过，这里调制 + 裁剪。"""
        dv, da, dc = SOURCE_IMPRESSIONS[event.source]
        if dv == 0.0 and da == 0.0 and dc == 0.0:
            return                                      # 上下文类来源不动情绪
        intensity = DEFAULT_INTENSITY if event.intensity is None else event.intensity
        confidence = DEFAULT_CONFIDENCE if event.confidence is None else event.confidence
        gain = intensity * confidence * self._merge_gain(event)
        # 人格调制（规范 §4「按人格调制」）：G1 只调制两轴，comfort 直通——
        # 社交性强的人互动更愉悦，沉稳的人不容易被事件激活。
        dv *= 0.6 + 0.8 * self._personality.sociability
        da *= 1.25 - 0.5 * self._personality.calmness
        self._nudge("valence", dv * gain)
        self._nudge("arousal", da * gain)
        self._nudge("comfort", dc * gain)

    def _nudge(self, axis: str, delta: float):
        """单轴加一个裁剪过的增量：单事件不超过 MAX_IMPULSE，状态不越 [-1,1]。"""
        if delta == 0.0:
            return
        delta = max(-MAX_IMPULSE, min(MAX_IMPULSE, delta))
        cur = getattr(self._emotions, axis)
        setattr(self._emotions, axis, max(-1.0, min(1.0, cur + delta)))

    # -------------------------------------------------- 事件入口（T2：管道；T3 起产出决策）
    def on_event(self, event: LifeEvent) -> list:
        """处理一个事件，返回本次产出的行为决策列表（T2 阶段恒为空）。"""
        if not isinstance(event, LifeEvent):
            raise TypeError(f"on_event 只收 LifeEvent，得到 {type(event).__name__}")
        self._advance_to(max(self._now, float(self._clock())))
        if self._seen(event.event_id):
            return []                                   # 重复事件：去过重表但不动情绪
        if event.expires_at is not None and event.expires_at <= self._now:
            return []                                   # 过期事件直接丢弃（规范 §3.1）
        self._apply_impression(event)
        self._last_event_at = self._now
        return []                                       # T3：在这里做决策

    def _seen(self, event_id: str) -> bool:
        """event_id 去重（LRU）。"""
        if event_id in self._dedupe:
            self._dedupe.move_to_end(event_id)
            return True
        self._dedupe[event_id] = True
        if len(self._dedupe) > DEDUPE_CAPACITY:
            self._dedupe.popitem(last=False)
        return False

    # -------------------------------------------------- 出参与生命周期
    def snapshot(self) -> LifeSnapshot:
        """拍快照：先补算衰减，再存值（快照后情绪再变不影响它）。"""
        self._advance_to(float(self._clock()))
        return LifeSnapshot.from_state(self._emotions, self._personality, self._now)

    @property
    def emotions(self) -> EmotionState:
        """只读视图语义：测试与宿主看状态用；写只许内核自己。"""
        return self._emotions
