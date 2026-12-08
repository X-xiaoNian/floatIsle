# -*- coding: utf-8 -*-
"""LifeCore 内核：情绪演化 + 事件管道 + 行为决策 + 门面（G1 T2–T4）。

纯标准库，禁止 import PySide6 / UI / Windows API / 网络 / 任何 floatisle 模块
（验收门 docs/ROADMAP.md G1；tests/test_life_kernel.py 用 AST 审计）。
设计依据：docs/架构/life-core.md §3–§6。本模块敲定的策略：

- **惰性演化**：情绪只在事件到达、快照或询问到期行为时补算衰减，内核自身
  零 timer 零线程（规范 §1.1 / §4）；宿主注入单调钟（clock，time.monotonic 语义）。
- **时钟**：内核时钟 = max(旧时钟, 宿主时钟)，永不倒退；事件按到达顺序处理，
  occurred_at 仅作记录与诊断，不参与衰减计算（乱序策略，规范 §3.1）。
- **休眠封顶**：两次推进间隔超过 MAX_BACKFILL_S 时只按窗口上限衰减一次，
  时钟照常前进——长眠醒来不许情绪巨大跳变（规范 §4）。
- **合并收益**：RECENT_WINDOW_S 内同 (source, kind) 重复事件按 1/n 递减，
  连续消息推不高情绪（规范 §4「同类事件合并或递减收益」）。
- **来源权重**（规范 §6 首期策略）：user / media / agent / system·提醒 有轻微
  正影响，environment / time 只作上下文、完全不动情绪；内置表没有任何
  负项——「负面事件不自动等于负面情绪」。具体事件类型的细分权重
  由 G2 适配层决定，G1 内核只认来源。
- **行为映射**（规范 §5/§6）：source → 抽象行为与优先级；environment
  不产行为（只作上下文）。生命周期事实（启动/恢复/关闭）按修订后的
  规范 §6 不喂内核（宿主自管），因此 system 来源对应「提醒」档
  （G2 修订备案见 life-core.md §6）。同类行为独立冷却；用户事件后
  USER_PREEMPT_WINDOW_S 内自主行为让路；自主行为有全局最小间隔 + 抖动 +
  可复现的概率门（规范 §5「冷却 / 打断 / 频率上限 / 随机可测试」）。
- **无队列**：行为过期即失效，不做窗口隐藏期的排队回放（规范 §5），
  因此内核不保存待播列表；自主行为靠宿主低频调 `due_behaviors()` 现场生成。
- **诊断**：异常只累加 `ignored_errors` 计数并回滚本次调用的全部状态变更
  （情绪、时钟、合并与冷却计时，见 `_capture/_restore`），不落盘、不抛出。
  这是对 AGENTS.md §2.5「except 后跟 crash.warn」的显式豁免：内核保持零
  floatisle 依赖，诊断落盘由宿主承担——G2 装配层应监视 `ignored_errors`
  的增长并写 `crash.note`，别让管道静默坏着。
- **去重豁免**：处理失败的事件 id 不回滚去重表（下次不重试），比反复炸安全。
"""
from __future__ import annotations

import math
import random
import time
from collections import OrderedDict
from collections.abc import Callable

from .model import (BEHAVIOR_ACKNOWLEDGE, BEHAVIOR_CELEBRATE, BEHAVIOR_COMFORT,
                    BEHAVIOR_CURIOUS, BEHAVIOR_IDLE_VARIATION, BEHAVIOR_REST,
                    PRIORITY_AMBIENT, PRIORITY_CONTEXT, PRIORITY_IDLE,
                    PRIORITY_SYSTEM, PRIORITY_USER, SOURCE_AGENT,
                    SOURCE_ENVIRONMENT, SOURCE_MEDIA, SOURCE_SYSTEM, SOURCE_TIME,
                    SOURCE_USER, BehaviorDecision, EmotionState, LifeEvent,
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
    SOURCE_SYSTEM: (0.04, 0.02, 0.0),       # 系统·提醒（通知/邮件/告警，G2 修订）：轻微正影响
    SOURCE_ENVIRONMENT: (0.0, 0.0, 0.0),    # 上下文：不直接等于情绪
    SOURCE_TIME: (0.0, 0.0, 0.0),           # 时间事实：低频触发，不动情绪
}

# 来源 → (抽象行为, 优先级)，规范 §5 的优先级表。None = 只记录上下文，不产行为。
# 生命周期类事实（启动/恢复/关闭）按修订后的规范 §6 不喂内核，宿主自管，
# 所以 system 来源在这里安全地对应「提醒」档（G2 修订备案见 life-core.md §6）。
SOURCE_BEHAVIORS = {
    SOURCE_USER: (BEHAVIOR_ACKNOWLEDGE, PRIORITY_USER),      # 1 用户即时回应
    SOURCE_SYSTEM: (BEHAVIOR_ACKNOWLEDGE, PRIORITY_SYSTEM),  # 2 重要系统 / 提醒事件
    SOURCE_MEDIA: (BEHAVIOR_ACKNOWLEDGE, PRIORITY_AMBIENT),  # 4 普通媒体变化
    SOURCE_AGENT: (BEHAVIOR_CURIOUS, PRIORITY_CONTEXT),      # 3 工作上下文变化
    SOURCE_TIME: (BEHAVIOR_IDLE_VARIATION, PRIORITY_IDLE),   # 5 自主待机
    SOURCE_ENVIRONMENT: None,
}

# 同类行为独立冷却（秒）：冷却内同类不再产出（情绪影响不受冷却影响）。
# G2.2 T2：rest / idle_variation 的冷却下调到各自节奏窗口下限（它们没有高频
# 事件来源，该冷却只约束自主路径），让按类窗口（见下）真正主导节奏。
BEHAVIOR_COOLDOWN_S = {
    BEHAVIOR_ACKNOWLEDGE: 8.0,
    BEHAVIOR_CURIOUS: 30.0,
    BEHAVIOR_REST: 120.0,
    BEHAVIOR_CELEBRATE: 20.0,
    BEHAVIOR_COMFORT: 60.0,
    BEHAVIOR_IDLE_VARIATION: 180.0,
}

# 行为有效期（秒）：过期自动失效，不排队回放（规范 §5）。
BEHAVIOR_TTL_S = {
    BEHAVIOR_ACKNOWLEDGE: 4.0,
    BEHAVIOR_CURIOUS: 6.0,
    BEHAVIOR_REST: 30.0,
    BEHAVIOR_CELEBRATE: 4.0,
    BEHAVIOR_COMFORT: 8.0,
    BEHAVIOR_IDLE_VARIATION: 6.0,
}

USER_PREEMPT_WINDOW_S = 10.0   # 用户互动后的压制窗：自主行为让路（规范 §5）
IDLE_PROBABILITY_BASE = 0.3    # 到点出自主行为的基准概率，再按人格放大

# 自主行为按类分档节奏（G2.2 T2 修订，life-core.md §5 备案）：(下限, 上限) 秒。
# 窗口是候选下限不是到点必播，出演还要过人格概率门；取代原「全局 300s±20%、
# 下限 60s」一条间隔（全局常量已退役）。eyes 10–30s 的眼神变化由 PetFace
# 自然动画管理，不经调度（规范 G2.2 §5.2）。
AUTONOMOUS_WINDOWS_S = {
    BEHAVIOR_CURIOUS: (30.0, 90.0),            # 好奇观察
    BEHAVIOR_REST: (120.0, 300.0),             # 放松：伸懒腰 / 打哈欠
    BEHAVIOR_IDLE_VARIATION: (180.0, 480.0),   # 稀有调皮 / 待机变化
}
# 概率人格系数：窗口到了出不出场看人格倾向（字段名，经 getattr 取值）
AUTONOMOUS_TRAIT = {
    BEHAVIOR_CURIOUS: "curiosity",
    BEHAVIOR_REST: "calmness",
    BEHAVIOR_IDLE_VARIATION: "playfulness",
}


def _relax(value: float, dt: float, tau: float) -> float:
    """向 0 指数回归一步：v * exp(-dt/tau)，幅值进死区直接归零。"""
    v = value * math.exp(-dt / tau)
    return 0.0 if abs(v) < NEUTRAL_EPS else v


class LifeCore:
    """数字生命领域内核。宿主逐事件调用 on_event，同步拿决策；不持有任何线程。"""

    def __init__(self, personality: Personality | None = None,
                 clock: Callable[[], float] | None = None,
                 seed: int | None = None):
        self._personality = personality if personality is not None else Personality()
        self._clock = clock if clock is not None else time.monotonic
        self._seed = seed                        # reset() 重建 rng 用，保证复位即 newborn
        self._rng = random.Random(seed)
        self._emotions = EmotionState()
        self._now = float(self._clock())         # 内核时钟（单调，秒）
        self._dedupe: OrderedDict[str, bool] = OrderedDict()   # event_id -> True（LRU）
        self._recent: OrderedDict[tuple, list] = OrderedDict()  # (src,kind) -> [at, n]
        self._last_fired: dict[str, float] = {}   # behavior_kind -> 上次产出的时钟
        self._last_user_at: float | None = None   # 最近一次用户事件的时钟（抢占基准）
        self._next_autonomous_at: dict[str, float] = {}  # 每类自主行为的下一个允许时刻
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

    # -------------------------------------------------- 行为决策（T3）
    def _jittered_gap(self, bkind: str) -> float:
        """该类自主行为的下一次允许间隔：在节奏窗口内均匀抽一个（rng 注入可复现）。"""
        lo, hi = AUTONOMOUS_WINDOWS_S.get(bkind, (180.0, 480.0))
        return self._rng.uniform(lo, hi)

    def _cooled_down(self, bkind: str) -> bool:
        last = self._last_fired.get(bkind)
        return last is None or self._now - last >= BEHAVIOR_COOLDOWN_S[bkind]

    def _fire(self, bkind: str, priority: int, intensity: float,
              reason_event_id: str | None) -> BehaviorDecision:
        """产出并登记一个决策：记冷却、记自主间隔。"""
        dec = BehaviorDecision(kind=bkind, intensity=intensity,
                               reason_event_id=reason_event_id,
                               expires_at=self._now + BEHAVIOR_TTL_S[bkind],
                               priority=priority, interruptible=True,
                               created_at=self._now)
        self._last_fired[bkind] = self._now
        if priority >= PRIORITY_IDLE:
            self._next_autonomous_at[bkind] = self._now + self._jittered_gap(bkind)
        return dec

    def _decide(self, event: LifeEvent, bkind: str, priority: int) -> list:
        """事件 → 0 或 1 个决策。冷却 / 抢占 / 频率门全在这里。"""
        if not self._cooled_down(bkind):
            return []
        if priority >= PRIORITY_IDLE:                   # 自主类：抢占 + 频率 + 概率
            return self._autonomous(bkind, event)
        intensity = DEFAULT_INTENSITY if event.intensity is None else event.intensity
        if bkind == BEHAVIOR_CURIOUS:                   # 好奇心人格放大关注强度
            intensity = min(1.0, intensity * (0.7 + 0.6 * self._personality.curiosity))
        return [self._fire(bkind, priority, intensity, event.event_id)]

    def _autonomous(self, bkind: str, event: LifeEvent | None = None) -> list:
        """自主行为的三道门：用户抢占 → 该类节奏窗口 → 概率门（人格倾向）。"""
        now = self._now
        if self._last_user_at is not None \
                and now - self._last_user_at < USER_PREEMPT_WINDOW_S:
            return []                                   # 用户刚互动过：自主让路
        nxt = self._next_autonomous_at.get(bkind)
        if nxt is not None and now < nxt:
            return []                                   # 该类窗口未到
        trait = getattr(self._personality,
                        AUTONOMOUS_TRAIT.get(bkind, "playfulness"), 0.5)
        p = min(IDLE_PROBABILITY_BASE * (0.5 + trait), 1.0)
        if p < 1.0 and self._rng.random() > p:
            self._next_autonomous_at[bkind] = now + self._jittered_gap(bkind)
            return []                                   # 这次没掷中，顺延一个窗口
        # p >= 1.0 时不掷骰子：宿主/测试注入确定概率时路径完全确定
        return [self._fire(bkind, PRIORITY_IDLE, 0.3,
                           event.event_id if event is not None else None)]

    # -------------------------------------------------- 事件入口（T4 门面）
    def on_event(self, event: LifeEvent) -> list:
        """处理一个事件，返回本次产出的行为决策列表（0 或 1 个）。

        异常兜底（规范 §8）：处理段任何异常都整批回滚本次调用改过的状态
        （情绪 + 时钟 + 合并/冷却计时，`_capture`/`_restore`），累加
        `ignored_errors`，绝不抛出拖垮宿主。去重记录不回滚——一个处理
        失败的事件 id 不再重试，比反复炸更安全（见模块 docstring 豁免）。
        """
        if not isinstance(event, LifeEvent):
            raise TypeError(f"on_event 只收 LifeEvent，得到 {type(event).__name__}")
        pre = self._capture()
        try:
            self._advance_to(max(self._now, float(self._clock())))
            if self._seen(event.event_id):
                return []
            if event.expires_at is not None and event.expires_at <= self._now:
                return []
            if event.source == SOURCE_USER:
                self._last_user_at = self._now          # 抢占基准：用户在场
            self._apply_impression(event)
            mapping = SOURCE_BEHAVIORS.get(event.source)
            if mapping is None:
                return []
            bkind, priority = mapping
            return self._decide(event, bkind, priority)
        except Exception:                               # noqa: BLE001
            self._restore(pre)
            self.ignored_errors += 1
            return []

    def _capture(self) -> dict:
        """事务快照：on_event 失败时整批回滚，不留「情绪旧了时钟新了」的半态。"""
        return {
            "emotions": (self._emotions.valence, self._emotions.arousal,
                         self._emotions.comfort),
            "now": self._now,
            "last_user_at": self._last_user_at,
            "recent": dict(self._recent),
            "last_fired": dict(self._last_fired),
            "next_autonomous_at": dict(self._next_autonomous_at),
        }

    def _restore(self, pre: dict):
        (self._emotions.valence, self._emotions.arousal,
         self._emotions.comfort) = pre["emotions"]
        self._now = pre["now"]
        self._last_user_at = pre["last_user_at"]
        self._recent = OrderedDict(pre["recent"])
        self._last_fired = dict(pre["last_fired"])
        self._next_autonomous_at = dict(pre["next_autonomous_at"])

    def due_behaviors(self, now: float | None = None) -> list:
        """宿主低频询问「现在该不该来一个自主行为」。纯查询；不调它就永不产出。

        G2.2 T2 修订：按类分档节奏（好奇 30–90s / 放松 2–5min / 调皮 3–8min），
        每类独立计时，一次询问最多产出一个决策，最欠账的类先出场；首次询问
        只排班不出场（启动先自然待机，真机矩阵第 1 条）。与 on_event 路径走
        同一套同类冷却——复核钉子保留：节奏窗与冷却两类门取与。
        """
        self._advance_to(float(now) if now is not None else float(self._clock()))
        due = []
        for bkind in AUTONOMOUS_WINDOWS_S:
            if not self._cooled_down(bkind):
                continue
            nxt = self._next_autonomous_at.get(bkind)
            if nxt is None:
                # 首次见到该类：只排一个窗口，本轮不出场
                self._next_autonomous_at[bkind] = self._now + self._jittered_gap(bkind)
                continue
            if nxt <= self._now:
                due.append((nxt, bkind))
        if not due:
            return []
        due.sort()                                      # 最欠账的先来
        return self._autonomous(due[0][1])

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

    def reset(self) -> None:
        """一切归零（规范 §8「关闭 / 重启 / 异常复位」）：情绪、去重、合并、
        冷却、抢占与自主计时全部清空，rng 按原种子重建（复位即 newborn，
        同种子重放与全新实例一致）；人格与时钟注入保留。"""
        self._emotions = EmotionState()
        self._dedupe.clear()
        self._recent.clear()
        self._last_fired.clear()
        self._last_user_at = None
        self._next_autonomous_at.clear()
        self._rng = random.Random(self._seed)
        self._now = float(self._clock())

    @property
    def emotions(self) -> EmotionState:
        """只读视图：每次返回情绪三维的拷贝（构造期校验顺带兜住越界写入），
        宿主改它改不到内核内部；内部演化走 self._emotions，不经这里。"""
        return EmotionState(self._emotions.valence, self._emotions.arousal,
                            self._emotions.comfort)
