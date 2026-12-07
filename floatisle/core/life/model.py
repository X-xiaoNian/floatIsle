# -*- coding: utf-8 -*-
"""LifeCore 领域模型：事件、情绪、人格、行为决策与快照的数据契约。

LifeCore 是数字生命的领域决策内核。本模块只定义数据形状与边界，
不含任何演化或决策逻辑（那是 kernel.py 的事）。纯标准库实现：
禁止 import PySide6、Qt、UI、Windows API、网络库与任何 floatisle 模块
（验收门 docs/ROADMAP.md G1 T1；tests/test_life_model.py 用 AST 审计 import）。

设计依据：docs/架构/life-core.md §3——语义契约，不是照抄类名。
本模块敲定的契约：

- 时间一律单调钟秒（宿主注入时钟，通常 time.monotonic() 语义），
  不与 wall clock 混用；「内核时钟不倒退」由 kernel 负责，模型不管。
- 数值上下界：情绪三维 [-1, 1]，强度 / 可信度 / 人格 / 行为强度 [0, 1]。
  超界值在构造期裁剪（边界裁剪是规范 §1.1 的硬要求）；类型错误与
  白名单外的取值直接抛 ValueError。
- 可信度未知一律存 None，不伪造 1（规范 §3.1）。
- context 是小型受限结构（键值对元组，数量与长度有上限），
  不承载任意原始文件或用户内容；「哪些键算白名单」由 G2 适配层把关，
  模型层只负责大小与类型封顶。
"""
from __future__ import annotations

import dataclasses
import math

# --------------------------------------------------------------- 事件来源（规范 §6）
SOURCE_USER = "user"                # 靠近、点击、拖动、吞噬成败
SOURCE_SYSTEM = "system"            # 启动、恢复、关闭
SOURCE_ENVIRONMENT = "environment"  # 前台分类、全屏、工作 / 休息时段
SOURCE_MEDIA = "media"              # 播放、暂停、切歌
SOURCE_AGENT = "agent"              # 会话完成、失败、数量变化
SOURCE_TIME = "time"                # 长时间无互动等低频时间事实
EVENT_SOURCES = frozenset({
    SOURCE_USER, SOURCE_SYSTEM, SOURCE_ENVIRONMENT,
    SOURCE_MEDIA, SOURCE_AGENT, SOURCE_TIME,
})

# --------------------------------------------------------------- 行为决策（规范 §3.4 / §5）
BEHAVIOR_ACKNOWLEDGE = "acknowledge"    # 轻量回应
BEHAVIOR_CURIOUS = "curious"            # 表达关注
BEHAVIOR_REST = "rest"                  # 进入安静 / 休息倾向
BEHAVIOR_CELEBRATE = "celebrate"        # 短暂积极反馈
BEHAVIOR_COMFORT = "comfort"            # 柔和安抚
BEHAVIOR_IDLE_VARIATION = "idle_variation"  # 低频待机变化
BEHAVIOR_KINDS = frozenset({
    BEHAVIOR_ACKNOWLEDGE, BEHAVIOR_CURIOUS, BEHAVIOR_REST,
    BEHAVIOR_CELEBRATE, BEHAVIOR_COMFORT, BEHAVIOR_IDLE_VARIATION,
})

# 优先级从高到低（规范 §5，数值小 = 优先）。
PRIORITY_USER = 1      # 用户直接互动的即时回应
PRIORITY_SYSTEM = 2    # 重要系统 / 提醒事件
PRIORITY_CONTEXT = 3   # 高可信的工作上下文变化
PRIORITY_AMBIENT = 4   # 普通媒体 / 环境变化
PRIORITY_IDLE = 5      # 自主待机行为

# context 上限：最多 8 对键值，单值不超过 120 字符（只封顶，不管语义）。
CONTEXT_MAX_PAIRS = 8
CONTEXT_MAX_VALUE = 120


def _text(name: str, value: str) -> str:
    """要求非空且非纯空白的字符串，否则 ValueError。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 必须是非空字符串，得到 {value!r}")
    return value


def _finite(name: str, value) -> float:
    """要求有限数值（int/float 均可，bool 不算），统一转 float，否则 ValueError。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必须是数值，得到 {value!r}")
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"{name} 必须是有限数值，得到 {value!r}")
    return v


def _bounded(name: str, value, lo: float, hi: float) -> float:
    """有限数值 + 区间裁剪。None 直接返回 None（强度 / 可信度 / 期限可缺省）。"""
    if value is None:
        return None
    v = _finite(name, value)
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


@dataclasses.dataclass(frozen=True)
class LifeEvent:
    """发生在生命之外的事实（规范 §3.1）。描述发生了什么，不要求生命做什么。"""

    event_id: str                        # 唯一标识，内核按它去重
    source: str                          # EVENT_SOURCES 之一
    kind: str                            # 稳定事件类型，如 "media.started"（开放词表）
    occurred_at: float                   # 单调钟秒
    intensity: float | None = None       # [0,1]；没有可信强度就留 None
    confidence: float | None = None      # [0,1]；未知留 None，不伪造 1
    context: tuple[tuple[str, str], ...] | None = None   # 受限键值对，见模块 docstring
    expires_at: float | None = None      # 单调钟秒；过期事件内核直接丢弃

    def __post_init__(self):
        object.__setattr__(self, "event_id", _text("event_id", self.event_id))
        if self.source not in EVENT_SOURCES:
            raise ValueError(f"source {self.source!r} 不在 EVENT_SOURCES 白名单里")
        object.__setattr__(self, "kind", _text("kind", self.kind))
        object.__setattr__(self, "occurred_at", _finite("occurred_at", self.occurred_at))
        object.__setattr__(self, "intensity", _bounded("intensity", self.intensity, 0.0, 1.0))
        object.__setattr__(self, "confidence", _bounded("confidence", self.confidence, 0.0, 1.0))
        object.__setattr__(self, "context", _context(self.context))
        object.__setattr__(self, "expires_at", _bounded("expires_at", self.expires_at,
                                                        0.0, math.inf))


def _context(value) -> tuple[tuple[str, str], ...] | None:
    """校验并规格化 context：None / (键, 值) 二元组的序列，键值均为非空 str。"""
    if value is None:
        return None
    pairs = []
    for i, pair in enumerate(value):
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError(f"context 第 {i} 项必须是 (键, 值) 二元组，得到 {pair!r}")
        key, val = pair
        pairs.append((_text(f"context[{i}] 键", key),
                      _text(f"context[{i}] 值", val)[:CONTEXT_MAX_VALUE]))
    if len(pairs) > CONTEXT_MAX_PAIRS:
        raise ValueError(f"context 最多 {CONTEXT_MAX_PAIRS} 对，得到 {len(pairs)} 对")
    return tuple(pairs)


@dataclasses.dataclass
class EmotionState:
    """情绪三维连续值（规范 §3.2）。可变：内核是唯一合法写入方。

    统一取 [-1, 1]，0 为中性，正负方向的语义按轴定义：

    - valence：愉悦（+）— 不悦（-）
    - arousal：兴奋（+）— 低落 / 困倦（-），0 为平静
    - comfort：舒适（+）— 紧张（-）
    """

    valence: float = 0.0
    arousal: float = 0.0
    comfort: float = 0.0

    def __post_init__(self):
        self.valence = _bounded("valence", self.valence, -1.0, 1.0)
        self.arousal = _bounded("arousal", self.arousal, -1.0, 1.0)
        self.comfort = _bounded("comfort", self.comfort, -1.0, 1.0)


@dataclasses.dataclass(frozen=True)
class Personality:
    """人格四参数（规范 §3.3）：长期稳定倾向，取 [0, 1]，默认人格固定。

    G1 不提供用户设置人格的入口（那是后续产品决策），内核只读不写。
    """

    sociability: float = 0.5   # 对互动的主动倾向
    curiosity: float = 0.5     # 对新事件的关注倾向
    calmness: float = 0.5      # 行为节奏与刺激敏感度（越高越不容易被惊动）
    playfulness: float = 0.5   # 轻松 / 俏皮行为倾向

    def __post_init__(self):
        for f in dataclasses.fields(self):
            object.__setattr__(self, f.name, _bounded(f.name, getattr(self, f.name), 0.0, 1.0))


@dataclasses.dataclass(frozen=True)
class BehaviorDecision:
    """抽象行为意图（规范 §3.4）：内核唯一的输出形态。

    只许携带抽象语义（行为类型 / 强度 / 期限 / 优先级），不许出现表情编号、
    颜色、像素、窗口动作或任何 Qt 对象——翻译成表现是 G2 适配器的事。
    """

    kind: str                                  # BEHAVIOR_KINDS 白名单之一
    intensity: float = 0.5                     # [0,1]
    reason_event_id: str | None = None         # 触发事件引用；自主行为可空
    expires_at: float | None = None            # 单调钟秒；过期自动失效
    priority: int = PRIORITY_AMBIENT           # 1..5，数值小 = 优先
    interruptible: bool = True                 # 能否被更高优先级行为打断
    created_at: float = 0.0                    # 决策产生的内核时钟

    def __post_init__(self):
        if self.kind not in BEHAVIOR_KINDS:
            raise ValueError(f"kind {self.kind!r} 不在 BEHAVIOR_KINDS 白名单里")
        object.__setattr__(self, "intensity", _bounded("intensity", self.intensity, 0.0, 1.0))
        if isinstance(self.priority, bool) or not isinstance(self.priority, int) \
                or not (PRIORITY_USER <= self.priority <= PRIORITY_IDLE):
            raise ValueError(f"priority 必须是 {PRIORITY_USER}..{PRIORITY_IDLE} 的整数，"
                             f"得到 {self.priority!r}")
        object.__setattr__(self, "reason_event_id",
                           None if self.reason_event_id is None
                           else _text("reason_event_id", self.reason_event_id))
        object.__setattr__(self, "expires_at", _bounded("expires_at", self.expires_at,
                                                        0.0, math.inf))
        object.__setattr__(self, "interruptible", bool(self.interruptible))
        object.__setattr__(self, "created_at", _finite("created_at", self.created_at))

    def is_expired(self, now: float) -> bool:
        """在内核时钟 now 是否已失效。无期限的行为不会过期。"""
        return self.expires_at is not None and now >= self.expires_at


@dataclasses.dataclass(frozen=True)
class LifeSnapshot:
    """内核状态快照（规范 §1.1：可快照、可测试、可重置）。"""

    valence: float
    arousal: float
    comfort: float
    personality: Personality
    clock_at: float                      # 快照对应的内核时钟

    @classmethod
    def from_state(cls, emotions: EmotionState, personality: Personality,
                   clock_at: float) -> "LifeSnapshot":
        """按当前情绪状态拍快照。存值而非引用，快照后情绪再变不影响它。"""
        return cls(valence=emotions.valence, arousal=emotions.arousal,
                   comfort=emotions.comfort, personality=personality,
                   clock_at=_finite("clock_at", clock_at))


__all__ = [
    "SOURCE_USER", "SOURCE_SYSTEM", "SOURCE_ENVIRONMENT", "SOURCE_MEDIA",
    "SOURCE_AGENT", "SOURCE_TIME", "EVENT_SOURCES",
    "BEHAVIOR_ACKNOWLEDGE", "BEHAVIOR_CURIOUS", "BEHAVIOR_REST",
    "BEHAVIOR_CELEBRATE", "BEHAVIOR_COMFORT", "BEHAVIOR_IDLE_VARIATION",
    "BEHAVIOR_KINDS",
    "PRIORITY_USER", "PRIORITY_SYSTEM", "PRIORITY_CONTEXT",
    "PRIORITY_AMBIENT", "PRIORITY_IDLE",
    "CONTEXT_MAX_PAIRS", "CONTEXT_MAX_VALUE",
    "LifeEvent", "EmotionState", "Personality", "BehaviorDecision", "LifeSnapshot",
]
