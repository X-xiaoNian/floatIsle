# -*- coding: utf-8 -*-
"""PetFace 表情小剧场（Pet Life 2.0 第一批）：把现有表情组合成连贯的小动作。

第一批三场：peek（偷偷观察）/ sleepy（困困了）/ joy（突然开心）。每场是一串
「步」，每步 = (表情, 视线覆盖或 None, 时长下限, 时长上限)；开演时按区间随机
抽出具体时长，同一场每次节奏都不一样。表情全部是 PetFace 既有决策链画得出的
脸，视线覆盖是弹簧目标域的 (tx, ty)，不新增任何绘制、图片或动画框架。

边界（表现层，任务书约束）：
- 不改 LifeCore、不动冷却 / 情绪 / 行为优先级规则——调度仍走内核既有门，
  这里只负责「表现升级」的排期：`SkitDirector` 是普通小剧场的唯一排期口
  （在册占用 → 同名冷却 / 全局间隔 → 概率骰子），深夜「困困了」另有独立
  冷却窗；全部状态内存态，`reset()` 归零（生命感关闭时宿主调用）。
- 剧场由 PetFace.update() 在既有推进节奏里步进，无帧即无消耗；窗口隐藏时
  冻结，恢复可见后一场 update 内过期自愈，不留后台任务。
- 优先级在既有 flash / surprise 之下：任何高优先级表现（通知、休息教练、
  吞噬、poke、靠近、后续内核决策）一出现立即打断并清场，后到者赢。
"""
from __future__ import annotations

import random
import time

# 三场的名字（life_host 的决策映射与 PetFace.start_skit 都认这几枚）
SKIT_PEEK = "peek"        # 偷偷观察
SKIT_SLEEPY = "sleepy"    # 困困了
SKIT_JOY = "joy"          # 突然开心

# 步类型：(表情, 视线覆盖 (tx, ty) 或 None, 时长下限秒, 时长上限秒)
Step = tuple[str, tuple[float, float] | None, float, float]


def _peek_script(rng: random.Random) -> list[Step]:
    """偷偷观察：看向一边 → 回中停顿 → 看向另一边 → 咦（睁大）→ 若无其事。

    先看哪边、每步时长、停顿长短都有轻微随机（任务书：不要每次完全一致）。"""
    side = rng.choice((-1.0, 1.0))
    a = side * rng.uniform(0.62, 0.85)
    b = -side * rng.uniform(0.62, 0.85)
    up = rng.uniform(-0.12, 0.08)
    return [
        ("default", (a, up), 0.70, 1.30),           # 悄悄看向一边
        ("default", (0.0, up * 0.5), 0.14, 0.30),   # 短暂停顿
        ("default", (b, up), 0.70, 1.30),           # 转向另一边
        ("default", (0.0, 0.0), 0.14, 0.30),
        ("surprise", (b * 0.6, up), 0.50, 0.90),    # 眼睛微微睁大：好像发现了什么
        ("default", (0.0, 0.0), 0.30, 0.50),        # 若无其事地回来
    ]


def _sleepy_script(rng: random.Random) -> list[Step]:
    """困困了：眼皮渐渐垂下 → 打哈欠（既有 yawn）→ 闭眼小憩（小 Z）→ 回神。

    眼皮全程由既有 tired 弹簧承担（bored→0.62 / yawn→0.85 / sleep→1.0），
    不重复造轮子。"""
    return [
        ("bored", None, 1.10, 1.90),                # 眼皮开始垂
        ("yawn", None, 1.50, 2.30),                 # 打哈欠（REST_MOODS 既有表现）
        ("sleep", None, 1.00, 1.80),                # 半闭眼休息，画小 Z
        ("default", None, 0.40, 0.70),              # 缓缓回神
    ]


def _joy_script(rng: random.Random) -> list[Step]:
    """突然开心：愣一下（睁大）→ 开心爆发（laugh/excited/star 随机一款）→ 余韵微笑。"""
    wow = rng.uniform(0.25, 0.45)
    happy = rng.choice(("laugh", "excited", "star"))
    return [
        ("surprise", None, wow, wow + 0.15),        # 咦！
        (happy, None, 1.20, 2.00),                  # 开心（laugh 会弹跳 / excited 星光）
        ("happy", None, 0.50, 0.90),                # 余韵：嘴角弯起来
    ]


SKIT_BUILDERS = {SKIT_PEEK: _peek_script, SKIT_SLEEPY: _sleepy_script, SKIT_JOY: _joy_script}

# ------------------------------------------------ 排期常数（模块级，便于真机校准）
SKIT_GLOBAL_GAP_S = 240.0    # 任意两场之间至少隔 4 分钟
SKIT_NAME_GAP_S = {SKIT_PEEK: 480.0, SKIT_SLEEPY: 1500.0, SKIT_JOY: 900.0}  # 同名冷却
NIGHT_HOURS = frozenset((23, 0, 1, 2, 3, 4, 5))   # 深夜时段（本地钟）：困困加场
NIGHT_GAP_S = 2700.0         # 深夜加场之间至少 45 分钟
BUSY_PAD_S = 2.0             # 在册记账比实际时长多留一点，防贴脸开下一场


def build_script(name: str, rng: random.Random | None = None) -> list[tuple[str, tuple[float, float] | None, float]]:
    """把一场剧生成成具体步表：[(表情, 视线覆盖, 结束时刻), ...]（绝对单调钟）。

    时长逐段从区间随机抽；rng 注入 ⇒ 同种子得到同一场（全链可复现）。
    名字不认识当场 KeyError（调用方 PetFace.start_skit 先查过表）。"""
    r = rng if rng is not None else random
    t = time.monotonic()
    steps = []
    for mood, look, lo, hi in SKIT_BUILDERS[name](r):
        t += r.uniform(lo, hi)
        steps.append((mood, look, t))
    return steps


class SkitDirector:
    """普通小剧场的排期口：同一时间至多一场在册；同名冷却 + 全局间隔 + 概率门。

    只判断「该不该开场」，不碰任何脸；概率骰子用注入的 rng（生产是 LifeHost
    与内核同种子的随机源 ⇒ 决策→抽选→开场全链可复现）。所有槽都在主线程
    访问（宿主的信号槽与 30s tick），不加锁。"""

    def __init__(self, rng: random.Random | None = None, clock=time.monotonic):
        self._rng = rng if rng is not None else random.Random()
        self._clock = clock
        self._busy_until = 0.0
        self._last: dict[str, float] = {}
        self._last_any = -1e12
        self._last_night = -1e12

    def want(self, name: str, prob: float) -> bool:
        """排期三道门：在册占用 → 冷却（同名 / 全局）→ 概率骰子。"""
        now = self._clock()
        if now < self._busy_until:
            return False
        if now - self._last.get(name, -1e12) < SKIT_NAME_GAP_S.get(name, SKIT_GLOBAL_GAP_S):
            return False
        if now - self._last_any < SKIT_GLOBAL_GAP_S:
            return False
        return self._rng.random() <= prob

    def book(self, name: str, total_s: float) -> None:
        """开场登记：记同名冷却、全局间隔与在册期限（时长 + 余量）。"""
        now = self._clock()
        self._last[name] = now
        self._last_any = now
        self._busy_until = now + max(1.0, total_s) + BUSY_PAD_S

    def night_gap_ok(self) -> bool:
        """深夜加场自己的冷却窗（独立于同名冷却，避免夜里连着犯困）。"""
        return self._clock() - self._last_night >= NIGHT_GAP_S

    def stamp_night(self) -> None:
        """深夜加场开场成功后盖时间戳。"""
        self._last_night = self._clock()

    def busy(self) -> bool:
        return self._clock() < self._busy_until

    def reset(self) -> None:
        """一切归零（生命感开关关闭即干净新生，与内核/合并窗的复位口径一致）。"""
        self._busy_until = 0.0
        self._last.clear()
        self._last_any = -1e12
        self._last_night = -1e12
