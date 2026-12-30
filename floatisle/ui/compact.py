# -*- coding: utf-8 -*-
"""收起状态的内容（直接画在灵动岛上，不用子控件）。

三种内容，优先级：临时活动 > 正在播放 > 常态（时间 + 天气 + 未读小圆点）。
"""
from __future__ import annotations

import math
import random
import time

from PySide6 import QtCore, QtGui

from ..core import crash
from .anim import clamp, ease_out
from .skits import SKIT_BUILDERS, build_script
from .theme import KIND_COLORS, G, W, icon_font, theme, ui_font
from .widgets import rounded_pixmap

Qt = QtCore.Qt
H_IDLE = 34
H_MEDIA = 36
H_ACT = 40
H_SUB = 60          # 实时字幕：上源语言、下译文两行
SUB_HOLD_S = 7.0    # 最后一句字幕之后保留多久再回到原来的视图
W_TEXT = 640        # 显示歌词 / 实时字幕时的胶囊宽度（约为普通收起态的 3 倍）

# Life Leads（G2.2 T3，规范 §6.2）：消息到达先让生命察觉（脸先演一小段），
# 再把气泡从脸旁拉出来。察觉 120–220ms、拉出 220–420ms、全程 ≤0.5–0.8s。
LEADS_NOTICE_S = 0.20    # 察觉期（时钟等轻视图）：胶囊保持原视图，脸在演
LEADS_NOTICE_MEDIA_S = 0.50  # 察觉期（播放条/满横条来源）：真机反馈形变吃掉察觉，
                         # 加长让「收条探头」看得见（规范允许真机校准上调）
LEADS_REVEAL_S = 0.30    # 拉出期：标题/副标题从小脸旁滑入的时长
ACTIVITY_ANIM_S = 0.8    # 静态气泡（无脸）的入场动画预算；过后释放帧请求

# 吸入结果（拖进来的东西被吞掉之后，结果直接摊在岛上）
H_RES = 60          # 和字幕同高：上面一行原文、下面一行结果，右侧一排工具按钮
RES_HOLD_S = 14.0   # 结果自己停留多久；点关闭或再吞一次会提前结束
RES_W_MIN = 360.0
RES_W_MAX = 680.0

# 活岛（Living Island）新增的瞬态表情：吸入时的「吞噬 / 吃」，失败时的「吐出 / 困惑」。
# 它们不进 MOODS 随机池，只由 living 触发，避免鼠标靠近时随机蹦出来。
FLASH_MOODS = ("devour", "chew", "spit")

# 休息教练（docs/rest-coach/README.md）的瞬态表情：伸懒腰 / 打哈欠。
# 同样不进 MOODS 随机池，只由 ui/rest.py 在提醒时触发。
REST_MOODS = ("stretch", "yawn")

# G5 T2（2026-12-08 拍板）：靠近换表情的最短间隔——鼠标在岛上晃动不再
# 每次进入都变脸（变脸戏法）；靠近喂内核的 60s 合并窗（GATE_NEAR_S）不受影响。
NEAR_MOOD_GAP_S = 6.0

# E 系第一批（docs/设计/视觉审查与动态原型-2026-12.md §4.3，2026-12-11）：
# 双眼生命感——扫视 / 眨眼变体 / 睡意呼吸 / 凝视回报的可调常数。
SACCADE_K = 800.0        # 扫视快弹刚度（Proto A 实测 t90=121ms、零过冲）
SACCADE_Z = 0.9          # 扫视快弹阻尼比；窗后回常规 140/0.8 自然驻留
SACCADE_FLICK_S = 0.15   # 快弹窗口：窗内 activity_level 按 hard 档（50ms 采样会卡顿）
SACCADE_GAP = (0.8, 2.5) # 驻留时长区间（秒）；驻留占比 ≥60%（Proto A 判据）
SACCADE_MIN_DIST = 0.30  # 相邻注视点最小跳距（归一视线域），太近的跳看不见
GAZE_BLINK_P = 0.30      # 大扫视与眨眼联动概率（跳向新方向时先眨一下）
BLINK_DOUBLE_P = 0.12    # 双眨概率（第二拍隔 BLINK2_GAP_S）
BLINK_HALF_P = 0.06      # 半眨概率（单眼 55% 深度，读作俏皮）
BLINK2_GAP_S = 0.12      # 双眨第二拍与第一拍结束的间隔
STARE_S = 0.8            # 光标停在脸上多久算「被盯着看」（E4 凝视回报）
STARE_R = 55.0           # 凝视判定半径（px × scale）：基本落在双眼上
BREATH_HZ = 0.25         # 睡意/落座呼吸频率；量化进快照，主页静止仅 ~2Hz 桶步重绘
BREATH_BUCKETS = 8       # 呼吸量化档数（快照指纹粒度；收起态恒 60fps 不受影响）

# 飞书日历条（docs/feishu-calendar/README.md）在时钟视图里占的宽度：
# 「HH:MM 标题 · 倒计时」一段，标题超长省略。（W_ 前缀=宽度；H_* 在本文件是高度）
W_CAL = 160


class PetFace:
    """原创小形象（极简「发光双眼」风格）。

    常态：默认（东张西望）· 好奇（看向哪边那只眼变高）· 困倦（一分钟没人理）· 眨眼 · 惊讶（新消息）。
    鼠标靠近时随机换一种表情（不与上次重复）：
      原有：开心 · 眨眼 · 爱心 · 星星眼 · 害羞 · 嘟嘴 · 眯眼
      日常组与互动组：由 MOOD_SETS 分组管理，统一参与随机轮换
      G2.2 T4 补缺：期待（眼巴巴望上来）· 失落（眼神垂下）
    s 为缩放（灵动岛上 1.0，主页上更大）。"""

    BASE_MOODS = ("happy", "wink", "love", "star", "shy", "pout", "squint")
    MOOD_SETS = {
        "daily": ("curious", "cry", "laugh", "angry", "confused", "relieved", "moved", "smug", "down"),
        "interactive": ("sleep", "dizzy", "playful", "bashful", "excited", "bored", "pleading", "content", "eager"),
    }
    # 原有表情与两组新增表情共同参与随机轮换。
    MOODS = [*BASE_MOODS, *MOOD_SETS["daily"], *MOOD_SETS["interactive"]]
    # E2（2026-12-11）：可眨表情域——排除本身已闭眼 / 形变（爱心眯眼晕睡眨眼）
    # 与嘴部主导的瞬态（进食 / 伸懒腰 / 哈欠 / 吐出），其余常态表情都可眨。
    # （不用 _BLINK_EXCLUDED 名字内联：类体推导式看不到类属性，是 Python 的坑。）
    BLINK_MOODS = ("default",) + tuple(
        m for m in MOODS
        if m not in ("love", "squint", "dizzy", "sleep", "wink", "laugh",
                     "devour", "chew", "spit", "stretch", "yawn"))
    # paint 里直接读钟做动画的表情（弹跳 / 爱心脉冲 / 泪滴摆动 / 咀嚼系嘴型）
    # ——这些表情在场时画面逐帧都不同，绘制节流必须保持逐帧档（G6.0 §6.6）。
    ANIMATED_MOODS = frozenset(("laugh", "devour", "chew", "stretch", "yawn",
                                "love", "cry", "moved"))

    def __init__(self):
        from .anim import Spring
        self.ex = Spring(0, 140, 0.8, 0.01)        # 视线
        self.ey = Spring(0, 140, 0.8, 0.01)
        self.lh = Spring(0, 160, 0.75, 0.003)      # 左眼下眼睑（开心月牙）
        self.rh = Spring(0, 160, 0.75, 0.003)      # 右眼下眼睑
        self.tired = Spring(0, 60, 1.0, 0.003)     # 上眼睑（困倦）
        self.wide = Spring(0, 220, 0.45, 0.003)    # 放大（惊讶 / 星星眼）
        self.morph = Spring(0, 200, 0.7, 0.003)    # 特殊形状（爱心 / 眯眼 / 嘟嘴）出现的程度
        self.blush = Spring(0, 120, 0.9, 0.003)
        self.mood = "default"
        self._last_mood = ""
        self._near = False
        self._wander = False            # 是否处于东张西望漂移（G6.0 绘制分档用）
        self._last_pick = 0.0            # 上次靠近换表情的时刻（NEAR_MOOD_GAP_S 节流）
        self.blink_at = time.monotonic() + 2.5
        self.last_attention = time.monotonic()
        self.surprise_until = 0.0
        self.flash_mood = ""            # 瞬态表情（吞噬 / 吐出），由活岛触发
        self.flash_until = 0.0
        self.on_near = None             # 鼠标刚靠近时的回调（生命感 LifeHost 挂它喂内核）
        self.on_poke = None             # 被戳一下的回调（G5 T2 点击回应，LifeHost 挂它喂内核）
        self._t = time.monotonic()
        self.spread = 0.0          # 被按压时两眼额外分开的距离（s=1 时的像素）
        self.tilt = 0.0            # 被按压时每只眼向外倾斜的角度
        # E 系第一批状态（2026-12-11）：扫视 / 眨眼变体 / 呼吸 / 凝视回报
        self.gaze_range = 90.0     # 视线归一分母（每 scale 像素）；主页放宽到 150（E5）
        self.breath_amp = 0.0      # 落座呼吸幅度开关（主页 scale≥1.5 时=1，E5）
        self.reduce_motion = False # 减少动效门（island.living.life.reduce_motion 镜像）
        self._next_saccade = 0.0   # 下次扫视时刻（monotonic）
        self._saccade_to = (0.0, 0.0)   # 当前注视点（归一视线域）
        self._flick_until = 0.0    # 快弹窗口截止（窗内 hard 档）
        self._blink2_at = 0.0      # 双眨第二拍开始时刻（0 = 无）
        self._blink_side = 0       # 半眨侧（-1 左 / 1 右 / 0 双眼）
        self._stare_since = None   # 光标停在脸上的起始时刻（E4）
        # 表现快照（update 写、paint 读）：当前表情与眨眼系数 0..1
        self._m = "default"
        self.blink = 0.0
        self.blink_l = 0.0         # 左眼眨眼系数（半眨时与右眼不同，E2）
        self.blink_r = 0.0
        self.breath = 0.0          # 量化呼吸值 -1..1（E3/E5，桶步进快照）
        # 表情小剧场（Pet Life 2.0）：一串「步」组成的短动作，由 update() 在
        # 既有推进节奏里步进（无帧即无消耗，窗口隐藏时冻结、恢复后过期自愈）。
        # 优先级在 flash / surprise 之下：更高优先级表现一出现立即打断清场。
        self._skit_name = ""           # 当前场名（"" = 没在演）
        self._skit_steps: list = []    # [(表情, 视线覆盖|None, 结束时刻)]
        self._skit_i = 0
        self._skit_until = 0.0         # 整场兜底期限（monotonic）
        self._skit_total = 0.0         # 名义时长（宿主借视图 / 排期记账用）
        self._skit_mood = ""           # 当前步表情（update 写、m 决策读）
        self._skit_look = None         # 当前步视线覆盖 (tx, ty) 或 None

    # ---------- 事件 ----------
    def react(self, kind: str = "surprise"):
        self.last_attention = time.monotonic()
        if kind == "surprise":
            self.surprise_until = time.monotonic() + 1.4
            self.wide.v += 9.0

    def poke(self):
        """被戳一下（G5 T2 点击回应）：开心系随机短闪（happy/love/star 都在
        白名单内），到时自动回原表情；on_poke 回调喂内核「用户在互动」。
        回调坏了只记诊断，不拖垮绘制路径（与 on_near 同款隔离）。"""
        import random
        self.flash(random.choice(("happy", "love", "star")), 1.2)
        if self.on_poke is not None:
            try:
                self.on_poke()
            except Exception:              # noqa: BLE001 — 回调坏不能拖垮绘制
                crash.warn("PetFace on_poke 回调异常")

    def flash(self, mood: str, duration: float = 1.2):
        """瞬态表情：吞噬 / 吐出 / 困惑 / 伸懒腰用。到时自动回到原来的表情，不改变周围模式。"""
        if mood not in self.MOODS and mood not in FLASH_MOODS and mood not in REST_MOODS:
            return
        self.flash_mood = mood
        self.flash_until = time.monotonic() + max(0.1, duration)
        self.last_attention = time.monotonic()

    def clear_flash(self):
        self.flash_mood = ""
        self.flash_until = 0.0

    # ---------- 表情小剧场（Pet Life 2.0） ----------
    def start_skit(self, name: str, rng=None) -> bool:
        """开一场普通小剧场；已在演或名字不认识返回 False。

        剧本按区间随机抽时长（同一场每次节奏不同）；生成异常一律当没这场，
        不外抛不拖绘制路径（与 on_near / on_poke 回调同款隔离）。"""
        if self._skit_name or name not in SKIT_BUILDERS:
            return False
        try:
            steps = build_script(name, rng)
        except Exception:                      # noqa: BLE001 — 剧本坏了当没有
            crash.warn(f"小剧场 {name} 生成异常")
            return False
        if not steps:
            return False
        self._skit_name = name
        self._skit_steps = steps
        self._skit_i = 0
        self._skit_until = steps[-1][2]
        self._skit_total = max(0.0, steps[-1][2] - time.monotonic())
        self._skit_mood = ""
        self._skit_look = None
        return True

    def skit_active(self) -> bool:
        return bool(self._skit_name)

    def skit_total(self) -> float:
        """本场名义时长（秒）；没在演返回 0。宿主借视图与排期记账用。"""
        return self._skit_total

    def _end_skit(self) -> None:
        """清场：演完、被打断还是状态异常都从这里走，不留残相不漏任务。"""
        self._skit_name = ""
        self._skit_steps = []
        self._skit_i = 0
        self._skit_until = 0.0
        self._skit_total = 0.0
        self._skit_mood = ""
        self._skit_look = None

    def _skit_step(self, now: float) -> None:
        """推进一步：更高优先级表现（flash / surprise / 靠近）一出现立即让位
        （后到者赢，与既有规则一致）；超过兜底期限（含窗口隐藏冻结后恢复）
        自动清场；否则给出当前步的表情与视线。"""
        if (now < self.surprise_until or self._near
                or (self.flash_mood and now < self.flash_until)):
            self._end_skit()
            return
        if not self._skit_steps or now >= self._skit_until:
            self._end_skit()
            return
        steps = self._skit_steps
        while self._skit_i < len(steps) and now >= steps[self._skit_i][2]:
            self._skit_i += 1
        if self._skit_i >= len(steps):
            self._end_skit()
            return
        mood, look, _end = steps[self._skit_i]
        self._skit_mood = mood
        self._skit_look = look

    def _pick(self):
        import random
        choices = [m for m in self.MOODS if m != self._last_mood]
        self.mood = random.choice(choices)
        self._last_mood = self.mood

    # ---------- 状态推进 ----------
    def update(self, look: QtCore.QPointF, near: bool, s: float) -> None:
        """唯一的状态推进入口：表情决策、视线目标、八组弹簧、眨眼调度。

        dt 由单调钟自己算（限幅 0.001..0.05），推进频率不依赖绘制频率——
        谁持有这个实例，谁就按自己的帧节奏调 update；paint 只读快照。
        """
        now = time.monotonic()
        dt = min(0.05, max(0.001, now - self._t))
        self._t = now
        if near and not self._near:
            if now - self._last_pick >= NEAR_MOOD_GAP_S:
                self._pick()                   # 鼠标刚靠近：随机换表情（有最短间隔）
                self._last_pick = now
            if self.on_near is not None:       # 生命感：靠近也是用户在场的证据
                try:
                    self.on_near()
                except Exception:              # noqa: BLE001 — 回调坏不能拖垮绘制
                    crash.warn("PetFace on_near 回调异常")
        elif not near and self._near:
            self.mood = "default"
        self._near = near
        if near:
            self.last_attention = now
        # E4 凝视回报：光标停在双眼上 0.8s+ → 害羞/好奇（复用 NEAR_MOOD_GAP_S
        # 节流；「被盯着看」与「路过」是不同的社交事件）。触发后清零重新累计。
        stare = near and math.hypot(look.x(), look.y()) < STARE_R * s
        if stare:
            if self._stare_since is None:
                self._stare_since = now
            elif (not self.reduce_motion and now - self._stare_since >= STARE_S
                  and now - self._last_pick >= NEAR_MOOD_GAP_S):
                self.flash(random.choice(("bashful", "curious")), 1.2)
                self._last_pick = now
                self._stare_since = None
        else:
            self._stare_since = None
        m = self.mood if near else "default"
        if now < self.surprise_until:
            m = "surprise"
        if self.flash_mood and now < self.flash_until:
            m = self.flash_mood          # 瞬态表情优先级最高：吞噬 / 吃 / 吐出
        elif self.flash_mood:
            self.flash_mood = ""
            self.flash_until = 0.0
        # 小剧场（Pet Life 2.0）：普通短动作演在既有决策链之上、flash / surprise
        # 之下；被打断、演完或状态异常都当场清场，弹簧按常规决策链自然回位。
        if self._skit_name:
            try:
                self._skit_step(now)
            except Exception:                      # noqa: BLE001 — 剧场坏了立刻清场
                crash.warn("PetFace 小剧场步进异常")
                self._end_skit()
            if self._skit_name:
                m = self._skit_mood
        # 视线（记住是否处于东张西望漂移，供 activity_level 分档）
        self._wander = not near and abs(look.x()) > 420 * s
        if self._skit_name:
            self._wander = False                   # 剧场视线是演的，不是漂移
        if self._skit_name and self._skit_look is not None:
            tx, ty = self._skit_look               # 剧场步覆盖视线（如偷偷观察看向两侧）
        elif self._wander:
            tx, ty = self._saccade(now)            # E1：注视点间快跳 + 驻留
        else:
            tx = clamp(look.x() / (self.gaze_range * s), -1, 1)
            ty = clamp(look.y() / (self.gaze_range * 0.67 * s), -1, 1)
        if m in ("shy", "bashful"):
            tx, ty = tx * 0.3 + 0.5, 0.75          # 害羞：看向斜下方
        elif m == "curious":
            tx, ty = tx * 0.35 + 0.55, -0.35
        elif m == "pleading":
            tx, ty = tx * 0.2, 0.82
        elif m == "confused":
            tx, ty = tx * 0.45 + 0.18, -0.12
        elif m == "eager":
            tx, ty = tx * 0.2, -0.55              # 期待：眼巴巴望向上方
        elif m == "down":
            tx, ty = tx * 0.3 - 0.15, 0.6         # 失落：眼神垂下、微微避开
        elif m == "devour":
            tx, ty = tx * 0.25, -0.45         # 眼睛往上让位，把下半张脸留给嘴
        elif m == "chew":
            tx, ty = tx * 0.3, -0.10
        elif m == "stretch":
            tx, ty = tx * 0.3, -0.5          # 伸懒腰：眼睛往上，让位给两侧的伸展弧
        elif m == "yawn":
            tx, ty = tx * 0.3, 0.35          # 打哈欠：眼睛往下，眼皮交给 tired 压
        self.ex.to(tx)
        self.ey.to(ty)
        self.lh.to({"happy": 1, "laugh": 1, "shy": 0.55, "bashful": 0.4,
                    "relieved": 1, "content": 1, "wink": 1, "playful": 1,
                    "stretch": 1,
                    "devour": 0.22, "chew": 0.18}.get(m, 0) if m not in ("wink", "playful") else 0)
        self.rh.to({"happy": 1, "laugh": 1, "shy": 0.55, "bashful": 0.4,
                    "relieved": 1, "content": 1, "wink": 1, "playful": 1,
                    "stretch": 1,
                    "devour": 0.22, "chew": 0.18}.get(m, 0))
        self.tired.to({"sleep": 1.0, "bored": 0.62, "yawn": 0.85, "down": 0.45}.get(
            m, 0.55 if (now - self.last_attention > 60 and m == "default") else 0.0))
        self.wide.to({"star": 0.3, "surprise": 0.35, "curious": 0.18,
                      "excited": 0.58, "pleading": 0.24, "yawn": 0.25,
                      "eager": 0.26,
                      "devour": 0.55, "chew": 0.3, "spit": 0.3}.get(m, 0.0))
        self.morph.to(1.0 if m in ("love", "squint", "pout", "dizzy", "spit") else 0.0)
        self.blush.to({"shy": 1.0, "bashful": 1.0, "love": 0.8, "happy": 0.5,
                       "laugh": 0.6, "wink": 0.5, "moved": 0.72,
                       "pleading": 0.62, "relieved": 0.25, "eager": 0.3}.get(m, 0.0))
        for sp in (self.ex, self.ey, self.lh, self.rh, self.tired, self.wide, self.morph, self.blush):
            sp.step(dt)
        # 眨眼（特殊形表情不眨；E2 变体：双眨 / 半眨，变体只在排下一眨时抽一次）。
        # 排期只在两拍窗都结束后进行——否则双眨第二拍走到一半就被当「过期」重排清掉。
        dur = self._blink_dur()
        past1 = now >= self.blink_at + dur
        past2 = not self._blink2_at or now >= self._blink2_at + dur
        if past1 and past2:
            gap = 2.4 + (math.sin(now * 12.9898) * 0.5 + 0.5) * 3.2
            self.blink_at = now + gap * (1.6 if self.tired.x > 0.3 else 1.0)
            self._blink2_at = 0.0
            self._blink_side = 0
            if not self.reduce_motion:
                roll = random.random()
                if roll < BLINK_HALF_P:
                    self._blink_side = random.choice((-1, 1))
                elif roll < BLINK_HALF_P + BLINK_DOUBLE_P:
                    self._blink2_at = self.blink_at + dur + BLINK2_GAP_S
        b_l = b_r = 0.0
        if m in self.BLINK_MOODS:
            if self.blink_at <= now < self.blink_at + dur:
                b = math.sin((now - self.blink_at) / dur * math.pi)
                b_l = b_r = b * 0.55 if self._blink_side else b
                if self._blink_side == -1:
                    b_r = 0.0
                elif self._blink_side == 1:
                    b_l = 0.0
            if self._blink2_at and self._blink2_at <= now < self._blink2_at + dur:
                b2 = math.sin((now - self._blink2_at) / dur * math.pi)
                b_l = b_r = b2
        # 写表现快照，paint 只读（呼吸量化进快照：静止档也能按桶步重绘，G6 不破）
        self._m = m
        self.blink = max(b_l, b_r)
        self.blink_l, self.blink_r = b_l, b_r
        self.breath = self._breath_bucket(now)

    # ---------- 绘制节流（G6.0 §6.6） ----------
    def _blink_dur(self) -> float:
        return 0.16 + 0.18 * self.tired.x

    def _saccade(self, now: float) -> tuple[float, float]:
        """东张西望 = 注视点之间快速跳动 + 驻留（E1 扫视）。

        旧实现是连续正弦漂移——真实眼动从不匀速滑动，而是注视点之间 ~100ms
        的快跳加驻留。驻留期视线弹簧 rest（回到 idle 心跳档），比旧漂移省电；
        快弹窗（SACCADE_FLICK_S）内 hard 档。减少动效时退化为固定平视（终态，
        不减速——G2.2 reduce_motion 口径）。"""
        if self.reduce_motion:
            return 0.0, 0.0
        if now >= self._next_saccade:
            for _ in range(8):                    # 挑一个跳距足够的新注视点
                nt = (random.uniform(-0.8, 0.8), random.uniform(-0.35, 0.35))
                if math.hypot(nt[0] - self._saccade_to[0], nt[1] - self._saccade_to[1]) >= SACCADE_MIN_DIST:
                    self._saccade_to = nt
                    break
            self._next_saccade = now + random.uniform(*SACCADE_GAP)
            self._flick_until = now + SACCADE_FLICK_S
            if math.hypot(*self._saccade_to) > 0.4 and random.random() < GAZE_BLINK_P:
                self.blink_at = now               # 大扫视先眨一下（E2 联动）
                self._blink2_at = 0.0
                self._blink_side = 0
        # 快弹刚度只在该窗内生效；窗后回常规刚度让弹簧自然收敛驻留
        k, z = (SACCADE_K, SACCADE_Z) if now < self._flick_until else (140.0, 0.8)
        self.ex.tune(k, z)
        self.ey.tune(k, z)
        return self._saccade_to

    def _breath_bucket(self, now: float) -> float:
        """睡意眼皮 / 落座呼吸（E3/E5）：正弦量化成 8 档进快照。

        paint 不读钟（R2 契约），主页静止档的重绘只发生在换桶那拍（~2Hz）；
        收起态形象视图本来就按 busy() 恒 60fps，量化无副作用。"""
        sleepy = self.tired.x > 0.3 or self.tired.target > 0.3
        if self.reduce_motion or not (self.breath_amp > 0.0 or sleepy):
            return 0.0
        w = math.sin(now * math.tau * BREATH_HZ)
        return round(w * BREATH_BUCKETS) / BREATH_BUCKETS

    def snapshot(self) -> tuple:
        """paint 全部读数的指纹（八组弹簧位置、眨眼系数、表情、按压形变）。
        静止时 Spring.step 把 x 精确吸附到 target，指纹逐位稳定；动一下就变
        ——主页形象据此跳过「画面没变」的重绘（floatisle/ui/pages/home.py
        PetWidget._on_frame，展开主页静置实测 14.09% → ~1%）。"""
        return (self.ex.x, self.ey.x, self.lh.x, self.rh.x, self.tired.x,
                self.wide.x, self.morph.x, self.blush.x, self.blink, self._m,
                self.spread, self.tilt, self.blink_l, self.blink_r, self.breath)

    def activity_level(self, look_changed: bool = False) -> str:
        """画面还动不动（只服务绘制节流，不影响状态推进）：
        hard=逐帧；soft=东张西望慢漂移；idle=静止心跳。
        paint 直接读钟的动画项全部收敛在 ANIMATED_MOODS，这些表情在场时
        必须逐帧；眨眼窗、瞬态表情、惊讶同理。"""
        now = time.monotonic()
        if (self.flash_mood and now < self.flash_until) or now < self.surprise_until:
            return "hard"
        if now < self._flick_until:
            return "hard"                          # E1 扫视快弹窗：50ms 采样会卡顿
        if (self.blink_at <= now < self.blink_at + self._blink_dur()
                or (self._blink2_at and self._blink2_at <= now < self._blink2_at + self._blink_dur())):
            return "hard"
        if self._m in self.ANIMATED_MOODS:
            return "hard"
        moving = [sp for sp in (self.ex, self.ey, self.lh, self.rh, self.tired,
                                self.wide, self.morph, self.blush) if not sp.rest]
        if moving:
            # 东张西望只有视线弹簧在追慢漂移目标，50ms 采样与逐帧肉眼无差
            if self._wander and all(sp is self.ex or sp is self.ey or sp is self.tired
                                    for sp in moving):
                return "soft"
            return "hard"
        return "hard" if look_changed else "idle"

    # ---------- 绘制 ----------
    @staticmethod
    def _heart(cx, cy, size) -> QtGui.QPainterPath:
        p = QtGui.QPainterPath()
        w = size
        p.moveTo(cx, cy + w * 0.42)
        p.cubicTo(cx - w * 0.9, cy - w * 0.05, cx - w * 0.45, cy - w * 0.75, cx, cy - w * 0.28)
        p.cubicTo(cx + w * 0.45, cy - w * 0.75, cx + w * 0.9, cy - w * 0.05, cx, cy + w * 0.42)
        p.closeSubpath()
        return p

    @staticmethod
    def _sparkle(cx, cy, r) -> QtGui.QPainterPath:
        p = QtGui.QPainterPath()
        p.moveTo(cx, cy - r)
        p.quadTo(cx, cy, cx + r, cy)
        p.quadTo(cx, cy, cx, cy + r)
        p.quadTo(cx, cy, cx - r, cy)
        p.quadTo(cx, cy, cx, cy - r)
        return p

    def paint(self, p: QtGui.QPainter, cx: float, cy: float, s: float, a: float):
        """只读快照绘制：不推进弹簧、不选表情、不改任何期限（规范 §4.1）。"""
        m = self._m
        now = time.monotonic()
        tired = clamp(self.tired.x, 0, 1)
        if tired > 0.3:
            tired = clamp(tired + self.breath * 0.06, 0.0, 1.0)   # E3 睡意呼吸（量化值）
        wide = clamp(self.wide.x, -0.3, 1.0)
        morph = clamp(self.morph.x, 0, 1)
        lx, ly = self.ex.x, self.ey.x
        bounce = math.sin(now * 16) * 1.6 * s if m == "laugh" else 0.0
        if m == "devour":
            bounce = math.sin(now * 9.0) * 1.1 * s      # 吞咽时头跟着一点一点往下坠
        elif m == "chew":
            bounce = math.sin(now * 13.0) * 0.7 * s
        elif m == "stretch":
            bounce = math.sin(now * 3.0) * 0.9 * s      # 伸懒腰：慢慢地舒展
        elif m == "yawn":
            bounce = math.sin(now * 4.0) * 0.5 * s      # 打哈欠：随着嘴的开合轻轻晃
        if self.breath_amp > 0.0:
            bounce += self.breath * 1.2 * s             # E5 落座呼吸（主页大形象）
        base_w, base_h, gap = 11.0 * s, 15.0 * s, 15.0 * s
        eye_col = theme.text(0.95 * a)
        glow_col = QtGui.QColor(theme.on_color()) if theme.dark else QtGui.QColor(0, 0, 0, 0)
        pink = QtGui.QColor(255, 92, 138)
        centers = []
        for side in (-1, 1):
            p.save()
            try:
                # 被按压时两只眼睛各自向外倾斜（按在中间时最明显）
                _ex0 = cx + side * (gap / 2 + base_w / 2 + self.spread * s / 2) + self.ex.x * 5.0 * s
                _ey0 = cy + self.ey.x * 3.0 * s
                if abs(self.tilt) > 0.05:
                    p.translate(_ex0, _ey0)
                    p.rotate(side * self.tilt)
                    p.translate(-_ex0, -_ey0)
                hap = clamp(self.lh.x if side < 0 else self.rh.x, 0, 1)
                curious = 1.0 + 0.22 * max(0.0, lx * side)
                b = self.blink_l if side < 0 else self.blink_r   # E2 半眨：按眼独立
                w = base_w * (1 + 0.12 * wide) * (1 + 0.25 * b)
                h = base_h * curious * (1 + 0.18 * wide) * (1 - 0.88 * b)
                ex = cx + side * (gap / 2 + base_w / 2 + self.spread * s / 2) + lx * 5.0 * s
                ey = cy + ly * 3.0 * s + bounce
                if m == "confused":
                    ey += (-1.8 if side < 0 else 1.8) * s
                centers.append((ex, ey))
                if m == "confused" and side > 0:
                    w *= 0.88
                    h *= 0.82
                elif m == "angry":
                    h *= 0.68
                elif m == "bored":
                    h *= 0.72
                elif m == "excited":
                    w *= 1.08
                    h *= 1.12
                r = QtCore.QRectF(ex - w / 2, ey - h / 2, w, max(1.6 * s, h))
                # 光晕
                if glow_col.alpha() and a > 0.05:
                    g = QtGui.QRadialGradient(r.center(), max(r.width(), r.height()) * 0.85)
                    c1 = QtGui.QColor(pink if m == "love" else glow_col)
                    c1.setAlpha(round(85 * a))
                    c2 = QtGui.QColor(c1)
                    c2.setAlpha(0)
                    g.setColorAt(0.0, c1)
                    g.setColorAt(1.0, c2)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(g)
                    p.drawEllipse(r.center(), r.width() * 0.95, r.height() * 0.75 + 3 * s)
                # 特殊形状：爱心 / 眯眼 ><
                if m == "love" and morph > 0.05:
                    pulse = 1.0 + 0.08 * math.sin(now * 7)
                    p.setPen(Qt.PenStyle.NoPen)
                    hc = QtGui.QColor(pink)
                    hc.setAlphaF(a * morph)
                    p.setBrush(hc)
                    p.drawPath(self._heart(ex, ey, 15 * s * pulse * (0.6 + 0.4 * morph)))
                    continue
                if m == "squint" and morph > 0.05:
                    pen = QtGui.QPen(eye_col, 2.6 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                    p.setPen(pen)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    d = -side                               # 左眼 ">"、右眼 "<"
                    k = 5.5 * s * morph
                    path = QtGui.QPainterPath()
                    path.moveTo(ex - d * k, ey - k)
                    path.lineTo(ex + d * k, ey)
                    path.lineTo(ex - d * k, ey + k)
                    p.drawPath(path)
                    continue
                if m == "dizzy":
                    pen = QtGui.QPen(eye_col, 1.8 * s, Qt.PenStyle.SolidLine,
                                     Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                    p.setPen(pen)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    spiral = QtGui.QPainterPath()
                    spiral.moveTo(ex + 3.8 * s, ey)
                    spiral.cubicTo(ex + 4.0 * s, ey - 5.0 * s, ex - 4.0 * s, ey - 5.0 * s, ex - 3.0 * s, ey)
                    spiral.cubicTo(ex - 2.0 * s, ey + 3.8 * s, ex + 3.0 * s, ey + 3.5 * s, ex + 1.8 * s, ey)
                    spiral.cubicTo(ex + 1.2 * s, ey - 1.8 * s, ex - 1.2 * s, ey - 1.5 * s, ex - 0.8 * s, ey + 0.2 * s)
                    p.drawPath(spiral)
                    continue
                rad = min(w, r.height()) * 0.42
                eye = QtGui.QPainterPath()
                eye.addRoundedRect(r, rad, rad)
                if tired > 0.01:
                    lid = QtGui.QPainterPath()
                    lid.addRect(QtCore.QRectF(r.left() - 2, r.top() - 2, r.width() + 4, 2 + r.height() * 0.5 * tired))
                    eye = eye.subtracted(lid)
                if m == "pout" and morph > 0.05:
                    # 嘟嘴：内侧上眼角斜切出"小眉头"
                    lid = QtGui.QPainterPath()
                    lid.addRect(QtCore.QRectF(-r.width(), -r.height(), r.width() * 2.2, r.height() * 1.0))
                    tr = QtGui.QTransform()
                    tr.translate(r.center().x() - side * r.width() * 0.1, r.top() + r.height() * 0.32 * morph)
                    tr.rotate(side * -24 * morph)
                    eye = eye.subtracted(tr.map(lid))
                if hap > 0.01:
                    cut_r = r.width() * 0.9
                    cc = QtCore.QPointF(r.center().x(), r.bottom() + cut_r - r.height() * 0.62 * hap)
                    lid = QtGui.QPainterPath()
                    lid.addEllipse(cc, cut_r, cut_r)
                    eye = eye.subtracted(lid)
                if not eye.isEmpty():
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(eye_col)
                    p.drawPath(eye)
                if m in ("star", "excited") and r.height() > 6 * s:
                    sc = QtGui.QColor(20, 20, 26, round(220 * a)) if not theme.dark else QtGui.QColor(30, 30, 40, round(200 * a))
                    p.setBrush(sc)
                    p.drawPath(self._sparkle(ex + 1.4 * s, ey - 2.2 * s, 3.4 * s))
                    p.drawPath(self._sparkle(ex - 2.2 * s, ey + 3.0 * s, 1.6 * s))

            finally:
                p.restore()
        # 泪滴：用两段贝塞尔曲线绘制，随表情轻轻摆动。
        if m in ("cry", "moved"):
            tear_alpha = round((205 if m == "cry" else 145) * a)
            tear_color = QtGui.QColor(116, 190, 255, tear_alpha)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tear_color)
            for ex, ey in centers:
                drift = math.sin(now * 4.0 + ex) * 0.7 * s
                tr = QtGui.QPainterPath()
                tr.moveTo(ex, ey + 4.0 * s)
                tr.cubicTo(ex - 3.4 * s, ey + 8.0 * s, ex - 2.2 * s, ey + 10.0 * s, ex, ey + 10.5 * s)
                tr.cubicTo(ex + 2.2 * s, ey + 10.0 * s, ex + 3.4 * s, ey + 8.0 * s, ex, ey + 4.0 * s)
                tr.translate(drift, 0)
                p.drawPath(tr)
        if m == "sleep":
            # 小小的 Z 形呼吸符号，不引入贴图或字体图标。
            zpen = QtGui.QPen(theme.text(0.72 * a), 1.25 * s, Qt.PenStyle.SolidLine,
                              Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(zpen)
            for i, size in enumerate((3.0, 4.0)):
                zx, zy = cx + 13.0 * s + i * 3.5 * s, cy - 11.0 * s - i * 2.0 * s
                zp = QtGui.QPainterPath()
                zp.moveTo(zx, zy)
                zp.lineTo(zx + size * s, zy)
                zp.lineTo(zx, zy + size * s)
                zp.lineTo(zx + size * s, zy + size * s)
                p.drawPath(zp)
        # 腮红
        bl = clamp(self.blush.x, 0, 1)
        if bl > 0.02:
            for (ex, ey), side in zip(centers, (-1, 1)):
                c = QtGui.QColor(255, 124, 162, round(150 * bl * a))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(c)
                p.drawEllipse(QtCore.QPointF(ex + side * 7.5 * s, ey + base_h * 0.55), 4.4 * s, 2.4 * s)
        # 嘴
        mx = cx + lx * 5.0 * s
        my = cy + base_h * 0.66 + ly * 3.0 * s + bounce
        mc = theme.text(0.9 * a)
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QtGui.QPen(mc, 1.8 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        if m in ("happy", "wink", "love", "shy", "curious", "relieved", "bashful", "pleading", "content", "moved", "smug", "playful"):
            path = QtGui.QPainterPath()
            mw = 7.0 * s
            path.moveTo(mx - mw / 2, my)
            path.quadTo(mx, my + 4.2 * s, mx + mw / 2, my)
            p.setPen(pen)
            p.drawPath(path)
        elif m == "laugh":
            path = QtGui.QPainterPath()
            mw = 9.0 * s
            path.moveTo(mx - mw / 2, my - 0.5 * s)
            path.quadTo(mx, my + 8.5 * s, mx + mw / 2, my - 0.5 * s)
            path.closeSubpath()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(mc)
            p.drawPath(path)
        elif m in ("star", "surprise", "excited", "eager"):
            p.setPen(pen)
            p.drawEllipse(QtCore.QPointF(mx, my + 1.5 * s), 2.4 * s, 2.8 * s)
        elif m == "devour":
            self._paint_devour(p, mx, my, s, a, now, mc)
        elif m == "chew":
            self._paint_chew(p, mx, my, s, a, now, mc)
        elif m == "spit":
            # 吐出：小圆嘴 + 一口气
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QtCore.QPointF(mx, my + 1.4 * s), 2.2 * s, 2.6 * s)
            puff = QtGui.QPainterPath()
            puff.moveTo(mx + 5.0 * s, my + 1.2 * s)
            puff.quadTo(mx + 8.5 * s, my - 1.0 * s, mx + 11.0 * s, my + 0.4 * s)
            p.setPen(QtGui.QPen(mc, 1.2 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(puff)
        elif m == "stretch":
            self._paint_stretch(p, mx, my, s, a, now, mc)
        elif m == "yawn":
            self._paint_yawn(p, mx, my, s, a, now, mc)
        elif m in ("pout", "angry", "bored", "confused", "sleep", "cry", "down"):
            p.setPen(pen)
            if m == "confused":
                path = QtGui.QPainterPath()
                path.moveTo(mx - 3.0 * s, my + 1.0 * s)
                path.quadTo(mx + 0.5 * s, my + 3.0 * s, mx + 3.0 * s, my - 0.5 * s)
                p.drawPath(path)
            elif m == "angry":
                path = QtGui.QPainterPath()
                path.moveTo(mx - 3.0 * s, my + 2.0 * s)
                path.quadTo(mx, my - 1.0 * s, mx + 3.0 * s, my + 2.0 * s)
                p.drawPath(path)
            elif m == "cry":
                path = QtGui.QPainterPath()
                path.moveTo(mx - 3.0 * s, my - 0.5 * s)
                path.quadTo(mx, my + 3.5 * s, mx + 3.0 * s, my - 0.5 * s)
                p.drawPath(path)
            elif m == "down":
                # 失落：比 angry 温和的浅弧，配上垂下的眼皮（tired）读作蔫
                path = QtGui.QPainterPath()
                path.moveTo(mx - 3.0 * s, my + 1.2 * s)
                path.quadTo(mx, my - 1.0 * s, mx + 3.0 * s, my + 1.2 * s)
                p.drawPath(path)
            else:
                p.drawLine(QtCore.QPointF(mx - 3 * s, my + 1.5 * s), QtCore.QPointF(mx + 3 * s, my + 1.5 * s))
        if m == "smug":
            smirk = QtGui.QPainterPath()
            smirk.moveTo(mx - 3.5 * s, my + 1.0 * s)
            smirk.cubicTo(mx - 0.5 * s, my + 3.0 * s, mx + 2.0 * s, my - 1.5 * s, mx + 3.8 * s, my - 1.0 * s)
            p.setPen(pen)
            p.drawPath(smirk)
        elif m == "squint":
            path = QtGui.QPainterPath()
            mw = 6.0 * s
            path.moveTo(mx - mw / 2, my)
            path.quadTo(mx, my + 3.5 * s, mx + mw / 2, my)
            p.setPen(pen)
            p.drawPath(path)


    # ---------- 吞噬 / 咀嚼：两张「真的在吃东西」的嘴 ----------
    def _paint_devour(self, p: QtGui.QPainter, mx: float, my: float, s: float,
                      a: float, now: float, mc: QtGui.QColor):
        """吞噬：真的张嘴。

        早先这里就是一个 3.6×4.2 的实心小圆（s=1 时直径不到 4px），张没张嘴完全
        看不出来，所以完全没有「在吞」的感觉。现在把嘴放大到脸颊下部：黑洞 + 唇圈
        + 上排小牙 + 舌头，配一个「张开 → 咬合」的相位（0.55 秒张开、0.45 秒合上），
        合上的瞬间再往下坠一颗喉球，看起来就是一口吞下去。
        """
        ph = (now * 2.0) % 1.0
        if ph < 0.5:
            open_ = 0.35 + 0.65 * ease_out(ph / 0.5)
        else:
            open_ = max(0.12, 1.0 - ((ph - 0.5) / 0.5) ** 0.45)
        # 横着张：脸只有 34px 高，竖着张会顶到眼睛，横向铺开才看得出「大嘴」
        mw = (7.4 + 1.8 * open_) * s
        mh = (2.1 + 4.6 * open_) * s
        cx_, cy_ = mx, my + 1.0 * s
        rect = QtCore.QRectF(cx_ - mw, cy_ - mh, mw * 2.0, mh * 2.0)
        # 口腔：深色洞
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, round(168 * a)))
        p.drawEllipse(rect)
        # 舌头：贴着下唇，随吞口开合上下挪
        th = max(0.8, mh * 0.34) * s
        p.setBrush(QtGui.QColor(255, 118, 150, round(220 * a)))
        p.drawEllipse(QtCore.QPointF(cx_, cy_ + mh - th * 1.05), mw * 0.56, th)
        # 上排小牙：只在张嘴的时候露出来
        if open_ > 0.22:
            p.setBrush(mc)
            for i in (-1.6, -0.5, 0.5, 1.6):
                tw_i = 1.5 * s
                p.drawRoundedRect(QtCore.QRectF(cx_ + i * 2.3 * s - tw_i / 2.0,
                                                cy_ - mh + 0.15 * s,
                                                tw_i, max(0.4, 1.5 * s * open_)),
                                  0.35 * s, 0.35 * s)
        # 喉球：合嘴时往下坠，像把这一口咽下去
        drop = clamp((ph - 0.45) / 0.55, 0.0, 1.0)
        if drop > 0.02:
            c = QtGui.QColor(mc)
            c.setAlphaF(clamp(0.5 * (1.0 - drop) * a, 0.0, 1.0))
            p.setBrush(c)
            r = (1.7 - 0.9 * drop) * s
            p.drawEllipse(QtCore.QPointF(cx_, cy_ + mh + drop * 3.0 * s), r, r)
        # 唇圈
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(mc, (1.25 + 0.45 * open_) * s, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawEllipse(rect)

    def _paint_chew(self, p: QtGui.QPainter, mx: float, my: float, s: float,
                    a: float, now: float, mc: QtGui.QColor):
        """咀嚼：嘴一开一合（约 2 次/秒），下唇还挂着没咽完的一小块。"""
        k = 0.5 + 0.5 * math.sin(now * 13.0)
        mw = (2.9 + 0.9 * k) * s
        mh = (0.9 + 1.5 * k) * s
        rect = QtCore.QRectF(mx - mw, my + 1.6 * s - mh, mw * 2.0, mh * 2.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, round(140 * a)))
        p.drawEllipse(rect)
        lump = QtGui.QColor(mc)
        lump.setAlphaF(clamp(0.8 * a, 0.0, 1.0))
        p.setBrush(lump)
        p.drawEllipse(QtCore.QPointF(mx + (0.6 - 1.2 * k) * s,
                                    my + 1.6 * s + mh + 0.7 * s),
                      1.1 * s, 0.95 * s)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(mc, 1.3 * s, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawEllipse(rect)

    def _paint_stretch(self, p: QtGui.QPainter, mx: float, my: float, s: float,
                       a: float, now: float, mc: QtGui.QColor):
        """伸懒腰：闭眼微笑（眼睑走 springs 的月牙），身体两侧各一道向上的伸展弧。"""
        sway = math.sin(now * 3.0)
        pen = QtGui.QPen(mc, 1.4 * s, Qt.PenStyle.SolidLine,
                         Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for side in (-1, 1):
            bx = mx + side * 13.0 * s
            by = my - 2.0 * s + sway * 1.2 * s * side
            path = QtGui.QPainterPath()
            path.moveTo(bx, by + 4.0 * s)
            path.quadTo(bx + side * 3.2 * s, by, bx + side * 1.2 * s, by - 4.5 * s)
            p.drawPath(path)
        path = QtGui.QPainterPath()
        mw = 6.5 * s
        path.moveTo(mx - mw / 2, my)
        path.quadTo(mx, my + 3.6 * s, mx + mw / 2, my)
        p.drawPath(path)

    def _paint_yawn(self, p: QtGui.QPainter, mx: float, my: float, s: float,
                    a: float, now: float, mc: QtGui.QColor):
        """打哈欠：一张随呼吸开合的竖椭圆嘴（洞 + 舌头），眼睛交给 tired 压成缝。"""
        k = 0.78 + 0.22 * math.sin(now * 4.0)
        mw = 3.4 * s
        mh = 5.6 * s * k
        rect = QtCore.QRectF(mx - mw, my - mh * 0.45, mw * 2.0, mh * 2.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, round(150 * a)))
        p.drawEllipse(rect)
        p.setBrush(QtGui.QColor(255, 118, 150, round(190 * a)))
        p.drawEllipse(QtCore.QPointF(mx, rect.bottom() - 1.5 * s), mw * 0.6, 1.4 * s)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(mc, 1.3 * s, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawEllipse(rect)


class CompactView:
    def __init__(self):
        self.media: dict = {}
        self.cover: QtGui.QPixmap | None = None
        self.activity: dict | None = None
        self.badges: dict[str, int] = {}
        self.weather: tuple | None = None   # (glyph, "18°", font_family)
        self.next_event: dict | None = None  # 飞书日历的下一场会议 {"id","title","start","end"}
        self.ticker: list[tuple[str, float, float]] = []  # (name, price, pct)
        self._mode = "idle"
        self._mode_t = 0.0
        # 按压形变（island 的 tick 算好写进来，paint 只读）
        self.press = (0.0, 0.0)                # (按压强度 0..1.2, 相对位置 -1..1)
        self.squash = (1.0, 1.0)               # (宽倍数, 高倍数)
        # 收起态视图（滚轮切换）：clock = 时间天气，pet = 可爱形象，music = 音乐
        self.views = ["clock", "pet", "music"]
        self.view = "clock"
        self._view_t = -10.0
        self._peek_prev = ""      # 表情时刻：临时借形象视图之前的原视图
        self._peek_until = 0.0    # 表情时刻结束时刻（monotonic）；0 = 没在借
        self.look = QtCore.QPointF(0, 0)      # 光标相对胶囊中心的位置（形象的眼睛会看过去）
        self.near = False                      # 光标在附近（形象开心）
        self.pet = PetFace()
        self._bars = [0.0] * 4
        self._peak = 0.0
        # 歌词（由 app 设置：services.lyrics.Lyrics 或 None）
        self.lyrics = None
        self._lyr_w = 0.0
        self._lyr_idx = -2
        self._lyr_prev = ""
        self._lyr_t = 0.0
        self._lyr_cur = ""
        # 实时字幕（收起态两行：源语言 / 译文）
        self.sub_on = False
        self.sub_src = ""
        self.sub_zh = ""
        self.sub_t = -100.0
        # 收起态音乐视图右侧的播放 / 暂停键（灵动岛坐标，绘制时更新）
        self.play_rect: QtCore.QRectF | None = None
        self.play_hover = 0.0
        # 拖入结果：吞进来的东西处理完就地摊在胶囊上
        self.result: dict | None = None
        self.res_hover = ""                        # 光标停在哪个工具按钮上（copy / close）
        self.res_rects: dict[str, QtCore.QRectF] = {}   # 绘制时更新，岛用它做命中
        self.res_copied_t = 0.0                    # 「已复制」打勾的截止时刻
        # 活岛（Living Island）：运行中的 Agent 数量 + 调试角标，由 living 每次变化时推过来
        self.agent_count = 0
        self.debug_text = ""
        # Life Leads（G2.2 T3）：气泡过期时的补一帧回调（岛注入 _kick）；
        # 静态气泡释放帧之后，靠这个一次性 singleShot 保证过期时切回原视图有重绘
        self.kick = None                 # callable | None，island.__init__ 注入
        self._expiry_token = 0           # 每次 show/merge 递增，作废旧 singleShot

    # --- 数据 ---
    def set_media(self, m: dict):
        self.media = m or {}

    def set_lyrics(self, lyr):
        """设置当前歌曲的歌词；按最长一行确定胶囊宽度（避免每句都改变宽度）。"""
        self.lyrics = lyr if lyr else None
        self._lyr_idx, self._lyr_prev = -2, ""
        if self.lyrics:
            fm = QtGui.QFontMetrics(ui_font(13, W.Medium))
            widest = max(fm.horizontalAdvance(x) for x in self.lyrics.lines)
            self._lyr_w = clamp(widest + 160, W_TEXT, 760)      # 宽度按整首最长一句固定，不随每句变化
        else:
            self._lyr_w = 0.0

    def media_pos(self) -> float:
        m = self.media
        pos = float(m.get("position") or 0)
        if m.get("playing"):
            pos += time.monotonic() - float(m.get("stamp") or time.monotonic())
        dur = float(m.get("duration") or 0)
        return min(pos, dur) if dur > 0 else pos

    def lyric_now(self) -> tuple[int, str, str]:
        """-> (行号, 歌词, 翻译)；没有歌词 / 没在播放时行号为 -1。"""
        if not self.lyrics or not self.media.get("title"):
            return -1, "", ""
        return self.lyrics.at(self.media_pos())

    # --- 实时字幕 ---
    def set_sub_running(self, on: bool):
        self.sub_on = bool(on)
        if not on:
            self.sub_src = self.sub_zh = ""
            self.sub_t = -100.0

    def set_sub(self, src: str | None = None, zh: str | None = None):
        if src is not None:
            self.sub_src = src
        if zh is not None:
            self.sub_zh = zh
        self.sub_t = time.monotonic()

    def sub_active(self) -> bool:
        return self.sub_on and bool(self.sub_src or self.sub_zh) and time.monotonic() - self.sub_t < SUB_HOLD_S

    def set_cover(self, img):
        self.cover = rounded_pixmap(img, 26, 7) if img is not None else None

    def show_activity(self, act: dict, duration: float = 2.4, leads: bool = False):
        """收起态消息气泡。leads=True 走 Life Leads（G2.2 T3）：先察觉（脸借视图
        演一小段），再从脸旁拉出气泡；进行中的 leads 气泡遇到新消息走 MERGED
        （只加计数换内容，不重播察觉）。volume/brightness 与普通直显气泡的
        行为与 G2 之前完全一致。"""
        now = time.monotonic()
        a = dict(act)
        prev = self.activity
        # MERGED：同类（都无 type，即消息样式）且至少一方是 leads，才合并计数；
        # 普通气泡保持原有「直接覆盖刷新」的行为，默认路径零变化。
        merging = (prev is not None and now < prev.get("until", 0.0)
                   and not prev.get("type") and not a.get("type")
                   and (prev.get("leads") or leads))
        if merging:
            a["count"] = int(prev.get("count", 1)) + 1
            a["start"] = prev.get("start", now)
            a["leads"] = bool(prev.get("leads") or leads)
            a["notice_until"] = prev.get("notice_until", 0.0)   # 不重播察觉
        else:
            a["count"] = 1
            a["start"] = now
            a["leads"] = bool(leads)
            if leads:
                # 播放条（满横条）来源的察觉期加长：形变收条本身要 ~0.4s，
                # 太短脸还没露脸就被拉出吞掉（2026-12-08 真机反馈）
                prev_view = self.view if self.view in self.views else "clock"
                notice_s = LEADS_NOTICE_MEDIA_S if prev_view == "music" else LEADS_NOTICE_S
                a["notice_until"] = now + notice_s
                # 察觉期把形象视图借出来（原本就在 pet 视图 = noop），气泡接管后自动还
                self.peek_pet(notice_s + LEADS_REVEAL_S + 0.3)
            else:
                a["notice_until"] = 0.0
        a["until"] = now + duration
        self.activity = a
        # 联动（G4 反馈 2026-12-08）：表情时刻进行中来了一条新气泡（新弹或
        # 合并刷新），脸跟着新气泡演到最后，不在气泡中途提前退场。只延长
        # 不缩短：表情自己的最短寿命不被更短的气泡砍掉。
        if now < self._peek_until < a["until"]:
            self._peek_until = a["until"]
        self._arm_expiry_kick(a["until"])

    def _arm_expiry_kick(self, until: float):
        """气泡到期补一帧（一次性 singleShot，非常驻 timer）：静态气泡释放帧之后，
        没有它就没有下一次重绘把视图切回去。新气泡/合并会作废上一个（token）。"""
        if self.kick is None:
            return
        self._expiry_token += 1
        token = self._expiry_token
        delay_ms = max(0, int((until - time.monotonic()) * 1000) + 60)
        QtCore.QTimer.singleShot(delay_ms, lambda: self._expiry_fire(token))

    def _expiry_fire(self, token: int):
        if token == self._expiry_token and self.kick is not None:
            self.kick()

    # --- 拖入结果（就地显示） ---
    def show_result(self, info: dict, duration: float = RES_HOLD_S):
        """把吞噬处理完的结果摊在胶囊上。info 至少要有 title / value。"""
        r = dict(info or {})
        now = time.monotonic()
        r["until"] = now + max(1.0, duration)
        r["start"] = now
        self.result = r
        self.res_hover = ""
        self.res_copied_t = 0.0
        self.activity = None          # 别让上一块 activity 在结果过期后又冒出来

    def clear_result(self):
        self.result = None
        self.res_hover = ""
        self.res_rects = {}
        self.res_copied_t = 0.0

    def result_active(self) -> bool:
        return bool(self.result) and time.monotonic() < self.result["until"]

    def result_text(self) -> str:
        """当前结果里最值得复制的那段（翻译结果 / 网址 / 文件名）。"""
        if not self.result:
            return ""
        return str(self.result.get("copy") or self.result.get("value") or "")

    def hit_result_button(self, local: QtCore.QPointF) -> str:
        """-> "copy" / "open" / "close" / ""，坐标是胶囊局部坐标。"""
        for k, rc in self.res_rects.items():
            if rc.contains(local):
                return k
        return ""

    def result_open_target(self) -> str:
        """结果条上「打开」键要打开的东西；不需要打开时返回空串。

        文件 / 文件夹 / 网址这类结果才有打开的意义，翻译结果没有。
        """
        if not self.result:
            return ""
        return str(self.result.get("open") or "")

    def update_activity(self, **kw):
        """原地更新（例如连续调音量时不重新入场）。"""
        if self.activity:
            self.activity.update(kw)

    def wants_peek_from_strip(self) -> bool:
        """当前是否有需要从细边态临时探出展示的新消息气泡。"""
        act = self.activity
        return bool(act) and time.monotonic() < act.get("until", 0.0) and bool(act.get("peek_strip"))

    def activity_color(self) -> QtGui.QColor | None:
        """当前正在展示的新消息气泡的来源色（音量/亮度条与无色气泡返回 None）。"""
        act = self.activity
        if not act or time.monotonic() >= act.get("until", 0.0) or act.get("type"):
            return None
        col = act.get("color")
        if col is None:
            return None
        c = QtGui.QColor(col)
        return c if c.isValid() else None

    def set_view(self, v: str):
        if v in self.views:
            self.view = v

    def peek_pet(self, dur: float = 2.5):
        """表情时刻（生命感）：正在显示时钟 / 播放条时临时借形象视图让表情被看见，
        演完自动回原视图（实时字幕同款思路：mode() 每帧检查，不加定时器）。
        撞上直显气泡时与气泡联动（G4 反馈 2026-12-08）：脸陪气泡演完整场、
        一起退场，不各自计时中途消失。本来就在形象视图也记时刻（气泡会把
        pet 视图盖成 activity，脸要靠 _peek_until 站出来陪演）；借没借看
        _peek_prev——没借到期就不动用户自己的视图。"""
        if self.view != "pet":
            self._peek_prev = self.view if self.view in self.views else "clock"
            self.set_view("pet")
        end = time.monotonic() + max(0.8, dur)
        act = self.activity
        if act and end < act.get("until", 0.0):
            end = float(act["until"])           # 联动：陪着气泡到最后
        self._peek_until = end

    def _peek_tick(self):
        """表情时刻到期回原视图；没借过（_peek_prev 空，用户本来就在
        形象视图）到期只清时刻、不动视图；中途被滚轮转走就不拉回（尊重用户选择）。"""
        if self._peek_until and time.monotonic() >= self._peek_until:
            self._peek_until = 0.0
            if self._peek_prev and self.view == "pet":
                self.set_view(self._peek_prev)
            self._peek_prev = ""

    def cycle_view(self, d: int):
        i = self.views.index(self.view) if self.view in self.views else 0
        self.view = self.views[(i + (1 if d < 0 else -1)) % len(self.views)]
        self._view_t = time.monotonic()
        return self.view

    def playing(self) -> bool:
        return bool(self.media.get("has_session") and self.media.get("playing") and self.media.get("title"))

    def mode(self) -> str:
        self._peek_tick()
        now = time.monotonic()
        act = self.activity
        if act and now < act["until"] and now < act.get("notice_until", 0.0):
            # Life Leads 察觉期：气泡还没拉出，先让原视图的脸演（activity 保留，
            # 也不清 result/subtitle 状态——察觉只有 0.2s，让它们等一下）
            m = {"music": "media", "pet": "pet"}.get(self.view, "idle")
            if m != self._mode:
                self._mode = m
                self._mode_t = now
            return m
        if act and now < act["until"]:
            m = "activity"
        elif self.result and now < self.result["until"]:
            m = "result"              # 吞进来的结果优先于字幕：用户刚拖完，先让他看见结果
            self.activity = None
        elif self.sub_active():
            m = "subtitle"            # 有人在说话时字幕优先；安静几秒后回到原视图（音乐 / 时间 / 小形象）
            self.activity = None
        else:
            self.activity = None
            if self.result is not None:
                self.result = None    # 过期了，顺手清掉，别留着占宽度
                self.res_rects = {}
            m = {"music": "media", "pet": "pet"}.get(self.view, "idle")
        if m != self._mode:
            self._mode = m
            self._mode_t = now
        return m

    def busy(self) -> bool:
        """是否需要持续动画帧。

        leads 气泡（有脸陪伴）与音量/亮度条全程要帧；其余静态气泡只保入场
        动画预算（~0.8s），过后释放——过期重绘由 _arm_expiry_kick 的一次性
        singleShot 兜底（G2.2 D3：present 稳定期不再常驻 60fps）。"""
        act = self.activity
        now = time.monotonic()
        if act and now < act["until"]:
            if act.get("leads") or act.get("type") in ("volume", "brightness"):
                return True
            if self._peek_until > now:
                return True                # 表情陪气泡（G4 反馈修正）：脸在演，要帧
            return (now < act.get("start", 0.0) + ACTIVITY_ANIM_S
                    or now - self._view_t < 1.4)
        return self.mode() in ("media", "pet", "subtitle", "result") or now - self._view_t < 1.4

    # --- 尺寸 ---
    def size_hint(self) -> tuple[float, float]:
        m = self.mode()
        bw = self._badges_pills_w()
        aw = self._agent_w()
        if m == "activity":
            a = self.activity
            t = a.get("type")
            if t in ("volume", "brightness"):
                return 280, H_ACT
            fm = QtGui.QFontMetrics(ui_font(13, W.DemiBold))
            w = 70 + fm.horizontalAdvance(a.get("title", "")) + QtGui.QFontMetrics(ui_font(12)).horizontalAdvance(a.get("sub", ""))
            return clamp(w + 24, 220, 460), H_ACT
        if m == "result":
            return self._result_size(), H_RES
        if m == "subtitle":
            return W_TEXT + bw + aw, H_SUB                   # 固定宽度：说话时不会一直伸缩
        if m == "media":
            if not self.playing() and not self.media.get("title"):
                return 190 + bw + aw, H_MEDIA
            return max(300, self._lyr_w) + 34 + bw + aw, H_MEDIA
        if m == "pet":
            return 150 + bw + aw, H_IDLE
        w = 150 + (64 if self.weather else 0) + (W_CAL if self.next_event else 0) + bw + aw
        return w, H_IDLE

    # --- 绘制 ---
    def paint(self, p: QtGui.QPainter, r: QtCore.QRectF, alpha: float, peak: float):
        if alpha <= 0.01 or r.width() < 40:
            return
        m = self.mode()
        fade = ease_out((time.monotonic() - self._mode_t) / 0.28)
        a = alpha * fade
        self._peak = self._peak * 0.6 + peak * 0.4
        p.save()
        p.setClipRect(r.adjusted(6, 0, -6, 0), Qt.ClipOperation.IntersectClip)
        if m != "media":
            self.play_rect = None
        if m == "activity":
            self._paint_activity(p, r, a)
        elif m == "result":
            self._paint_result(p, r, a)
        elif m == "subtitle":
            self._paint_subtitle(p, r, a)
        elif m == "media":
            if not self.media.get("title"):
                self._paint_no_media(p, r, a)
            else:
                self._paint_media(p, r, a)
        elif m == "pet":
            self._paint_pet(p, r, a)
        else:
            self._paint_idle(p, r, a)
        p.restore()
        if m != "activity":
            self._paint_dots(p, r, alpha)
        self._paint_debug(p, r, alpha)

    def _paint_debug(self, p, r, alpha):
        """活岛调试角标：只在 island.living.debug 打开时非空，平时一个像素都不画。"""
        if not self.debug_text or r.height() < 24:
            return
        p.save()
        p.setFont(ui_font(9, W.Medium, num=True))
        p.setPen(theme.text3(0.75 * alpha))
        p.drawText(QtCore.QRectF(r.x() + 10, r.bottom() - 13, r.width() - 20, 12),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.debug_text)
        p.restore()

    def _paint_dots(self, p, r, alpha):
        """（已关闭）切换视图时不显示页码小圆点。"""
        return
        k = time.monotonic() - self._view_t
        if k > 1.4:
            return
        a = alpha * (1.0 if k < 0.9 else max(0.0, 1 - (k - 0.9) / 0.5))
        n = len(self.views)
        cx = r.center().x()
        y = r.bottom() - 4.5 if r.height() > 30 else r.bottom() - 3
        for i, v in enumerate(self.views):
            on = v == self.view
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.text((0.9 if on else 0.3) * a))
            w = 9 if on else 3.4
            x = cx + (i - (n - 1) / 2) * 9
            p.drawRoundedRect(QtCore.QRectF(x - w / 2, y - 1.7, w, 3.4), 1.7, 1.7)

    def _result_keys(self) -> list[str]:
        """结果条右侧要画哪几个工具键：翻译只给「复制 / 关闭」，
        文件 / 文件夹 / 网址多一个「打开」。"""
        d = self.result or {}
        return ["copy"] + (["open"] if d.get("open") else []) + ["close"]

    def _result_size(self) -> float:
        """结果条的宽度：够放下两行字 + 右侧那排工具键，太长就截断（不无限变宽）。"""
        r = self.result or {}
        fm_t = QtGui.QFontMetrics(ui_font(12))
        fm_v = QtGui.QFontMetrics(ui_font(15, W.DemiBold))
        head = str(r.get("title") or "")
        sub = str(r.get("sub") or "")
        body = str(r.get("value") or "")
        wt = fm_t.horizontalAdvance(head) + fm_t.horizontalAdvance(sub) + 14
        wv = fm_v.horizontalAdvance(body)
        n_btn = len(self._result_keys())
        btns = 26.0 * n_btn + 4.0 * (n_btn - 1)
        w = 26 + 34 + 12 + max(wt, min(wv, 460)) + 12 + btns + 10 + 16
        return clamp(w, RES_W_MIN, RES_W_MAX)

    def _paint_result(self, p, r, a):
        """结果就地显示：左边一枚图标，中间两行（上面原文、下面结果），右边工具键。

        这是「拖进来的东西处理完之后」的落点 —— 结果直接摊在胶囊上，顺手把
        复制 / 关闭放在右边。
        """
        d = self.result or {}
        sub = str(d.get("sub") or "")
        head = str(d.get("title") or "")
        body = str(d.get("value") or "")
        failed = bool(d.get("failed"))
        accent = theme.up() if failed else theme.accent
        cy = r.center().y()
        # --- 左侧图标 ---
        ic = 26.0
        cr = QtCore.QRectF(r.x() + 9, cy - ic / 2, ic, ic)
        c = QtGui.QColor(accent)
        c.setAlphaF(clamp(0.20 * a, 0.0, 1.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawEllipse(cr)
        glyph = d.get("glyph") or G.TRANSLATE
        p.setFont(icon_font(13))
        p.setPen(accent)
        p.drawText(cr, Qt.AlignmentFlag.AlignCenter, glyph)
        # --- 右侧工具键（先量出来，剩下的才是文字宽度） ---
        btn = 26.0
        gap = 4.0
        keys = self._result_keys()
        self.res_rects = {}
        right = r.right() - 10 - btn
        for key in reversed(keys):
            self.res_rects[key] = QtCore.QRectF(right, cy - btn / 2, btn, btn)
            right -= btn + gap
        copy_r = self.res_rects["copy"]
        for key in keys:
            rc = self.res_rects[key]
            on = self.res_hover == key
            if on:
                hc = QtGui.QColor(theme.text(0.10 * a))
                p.setBrush(hc)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(rc, 7, 7)
            if key == "copy":
                gl = G.CHECK if self.res_copied_t > time.monotonic() else G.COPY
            elif key == "open":
                gl = G.OPEN
            else:
                gl = G.CLOSE
            p.setFont(icon_font(12))
            p.setPen(theme.text((0.92 if on else 0.62) * a))
            p.drawText(rc, Qt.AlignmentFlag.AlignCenter, gl)
        # --- 文字：上面一行「标题 · 原文」，下面一行结果 ---
        x = cr.right() + 10
        w = copy_r.left() - 8 - x
        f_t, f_v = ui_font(12), ui_font(15, W.DemiBold)
        fm_t, fm_v = QtGui.QFontMetrics(f_t), QtGui.QFontMetrics(f_v)
        top = QtCore.QRectF(x, cy - 22, w, 18)
        bot = QtCore.QRectF(x, cy - 3, w, 24)
        label = head if not sub else f"{head} · {sub}"
        label = fm_t.elidedText(" ".join(label.split()), Qt.TextElideMode.ElideRight, int(w))
        value = fm_v.elidedText(" ".join(body.split()), Qt.TextElideMode.ElideRight, int(w))
        p.setFont(f_t)
        p.setPen(theme.text(0.62 * a))
        p.drawText(top, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        p.setFont(f_v)
        p.setPen(theme.text(a))
        p.drawText(bot, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, value)
        # --- 剩余时间：底部一条细线，走得让人知道它什么时候会自己收起来 ---
        hold = max(0.4, float(d["until"]) - float(d["start"]))
        left = clamp((float(d["until"]) - time.monotonic()) / hold, 0.0, 1.0)
        if left > 0.002:
            bw = max(1.0, (r.width() - 20) * left)
            br = QtCore.QRectF(r.x() + 10, r.bottom() - 2.2, bw, 1.6)
            p.setPen(Qt.PenStyle.NoPen)
            bc = QtGui.QColor(accent)
            bc.setAlphaF(clamp(0.45 * a, 0.0, 1.0))
            p.setBrush(bc)
            p.drawRoundedRect(br, 0.8, 0.8)

    def _paint_subtitle(self, p, r, a):
        """两行字幕：上面源语言（小字，较淡），下面译文（大字）；太长时保留结尾（最新的话）。"""
        x = r.x() + 18
        w = r.width() - 36 - (self._badges_w() if any(self.badges.values()) else 0)
        if any(self.badges.values()):
            self._badges(p, r.right() - 14, r.y() + 16, a)
        cy = r.center().y()
        f_src, f_zh = ui_font(12), ui_font(15, W.DemiBold)
        fm_src, fm_zh = QtGui.QFontMetrics(f_src), QtGui.QFontMetrics(f_zh)

        def tail(fm, text):
            text = " ".join((text or "").split())
            if fm.horizontalAdvance(text) <= w:
                return text
            return fm.elidedText(text, Qt.TextElideMode.ElideLeft, int(w))
        src = tail(fm_src, self.sub_src)
        zh = tail(fm_zh, self.sub_zh) or "…"
        top = QtCore.QRectF(x, cy - 22, w, 18)
        bot = QtCore.QRectF(x, cy - 3, w, 24)
        p.setFont(f_src)
        p.setPen(theme.text(0.62 * a))
        p.drawText(top, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter, src)
        p.setFont(f_zh)
        p.setPen(theme.text(a))
        p.drawText(bot, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter, zh)

    _BADGE_KINDS = ("feishu", "mail", "wechat", "qq", "other")

    def _badge_items(self) -> list[tuple[str, str, float]]:
        """返回 [(kind, 文案, 胶囊宽度), ...]；仅含未读 > 0 的来源。"""
        out: list[tuple[str, str, float]] = []
        for kind in self._BADGE_KINDS:
            cnt = int(self.badges.get(kind) or 0)
            if cnt <= 0:
                continue
            label = "99+" if cnt > 99 else str(cnt)
            pw = 16.0 if len(label) == 1 else (22.0 if len(label) == 2 else 26.0)
            out.append((kind, label, pw))
        return out

    def _badges_pills_w(self) -> float:
        items = self._badge_items()
        if not items:
            return 0.0
        return sum(pw for _, _, pw in items) + 5.0 * (len(items) - 1) + 6.0

    def _badges_w(self) -> float:
        pw = self._badges_pills_w()
        return (12.0 + pw if pw else 0.0) + self._agent_w()

    def _agent_w(self) -> float:
        return 30 if self.agent_count > 0 else 0

    def _paint_agent(self, p, right: float, cy: float, a: float) -> float:
        """运行中的 Agent 数量：一枚会呼吸的小圆点 + 数字（规范阶段 A 的「脉搏数字」）。"""
        if self.agent_count <= 0:
            return right
        t = time.monotonic()
        breathe = 0.5 + 0.5 * math.sin(t * 3.4)
        c = QtGui.QColor(theme.accent)
        c.setAlphaF(clamp((0.55 + 0.45 * breathe) * a, 0.0, 1.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawEllipse(QtCore.QPointF(right - 3, cy), 3.0 + 0.9 * breathe, 3.0 + 0.9 * breathe)
        p.setFont(ui_font(11, W.DemiBold, num=True))
        p.setPen(theme.text2(0.95 * a))
        txt = str(self.agent_count)
        fm = QtGui.QFontMetrics(p.font())
        tw = fm.horizontalAdvance(txt)
        p.drawText(QtCore.QRectF(right - 10 - tw, cy - 8, tw + 2, 16),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, txt)
        return right - 14 - tw

    def _paint_no_media(self, p, r, a):
        cy = r.center().y()
        p.setFont(icon_font(14))
        p.setPen(theme.text(0.75 * a))
        p.drawText(QtCore.QRectF(r.x() + 16, r.y(), 22, r.height()), Qt.AlignmentFlag.AlignCenter, G.MUSIC)
        p.setFont(ui_font(13, W.Medium))
        p.setPen(theme.text2(a))
        p.drawText(QtCore.QRectF(r.x() + 46, r.y(), r.width() - 60, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "未在播放")
        _ = cy

    def _paint_pet(self, p, r, a):
        cx, cy = r.center().x(), r.center().y()
        sx, sy = self.squash
        amount, rel = self.press
        amount = clamp(amount, 0.0, 1.2)
        side_w = abs(rel)                     # 0 = 按在中间，1 = 按在一端
        lean = -rel * min(1.0, amount * 1.6)   # 向没被按的一侧倾斜
        p.save()
        p.translate(cx, cy)
        p.translate(lean * 24.0, 0)            # 明显地偏向没被按的一侧
        p.rotate(lean * 18.0)
        p.scale(sx, sy)                       # 灵动岛被按压时表情一起被压扁
        p.translate(-cx, -cy)
        self.pet.paint(p, cx, cy - 1, 1.0, a)
        p.restore()
        x = r.right() - 14
        x = self._paint_agent(p, x, cy, a)
        self._badges(p, x - (3 if self.agent_count > 0 else 0), cy, a)

    def _badges(self, p, right: float, cy: float, a: float) -> float:
        items = self._badge_items()
        if not items:
            return right
        x = right
        p.save()
        p.setFont(ui_font(9.5, W.Bold, num=True))
        for kind, label, pw in items:
            c = QtGui.QColor(KIND_COLORS.get(kind, KIND_COLORS["other"]))
            c.setAlphaF(a)
            pr = QtCore.QRectF(x - pw, cy - 8.0, pw, 16.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(pr, 8.0, 8.0)
            p.setPen(QtGui.QColor(255, 255, 255, round(255 * a)))
            p.drawText(pr, Qt.AlignmentFlag.AlignCenter, label)
            x -= pw + 5.0
        p.restore()
        return x

    def _paint_idle(self, p, r, a):
        cy = r.center().y()
        now = time.localtime()
        # 左：时钟
        p.setFont(ui_font(15, W.DemiBold, num=True))
        p.setPen(theme.text(a))
        txt = time.strftime("%H:%M", now)
        fm = QtGui.QFontMetrics(p.font())
        clock_right = r.x() + 18 + fm.horizontalAdvance(txt)
        p.drawText(QtCore.QRectF(r.x() + 18, r.y(), 80, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)
        # 右：Agent 脉搏 + 徽标 + 天气（天气不推进光标，画完自己把 x 收回去）
        x = r.right() - 16
        x = self._paint_agent(p, x, cy, a)
        x = self._badges(p, x - (3 if self.agent_count > 0 else 0), cy, a) - 4
        if self.weather:
            glyph, temp = self.weather[0], self.weather[1]
            fam = self.weather[2] if len(self.weather) > 2 else None
            p.setFont(ui_font(13, W.Medium, num=True))
            p.setPen(theme.text2(a))
            fm = QtGui.QFontMetrics(p.font())
            tw = fm.horizontalAdvance(temp)
            p.drawText(QtCore.QRectF(x - tw, r.y(), tw + 2, r.height()), Qt.AlignmentFlag.AlignVCenter, temp)
            f = icon_font(13)
            if fam:
                f.setFamilies([fam, "Segoe Fluent Icons", "Segoe UI Symbol"])
            p.setFont(f)
            p.drawText(QtCore.QRectF(x - tw - 22, r.y(), 20, r.height()), Qt.AlignmentFlag.AlignCenter, glyph)
            x = x - tw - 22                      # 天气 glyph 是右簇最左的元素
        if self.next_event:
            # 「下一场会议」在时钟与右簇之间的空隙里居中，不再挤在天气旁边
            self._paint_event(p, clock_right + 6, x - 10, r, cy, a)

    def _paint_event(self, p, band_left, band_right, r, cy, a) -> None:
        """时钟与右簇空隙里的「下一场会议」条，水平居中：HH:MM 标题 · 倒计时。

        进入会前 5 分钟倒计时染主题强调色；放不下按空隙宽度截断；开完后这段由
        size_hint 收掉。
        """
        ev = self.next_event or {}
        now = time.time()
        start, end = float(ev.get("start") or 0), float(ev.get("end") or 0)
        head = time.strftime("%H:%M", time.localtime(start))
        if now >= end:
            label = "进行中"
        else:
            mins = max(1, int(round((start - now) / 60.0)))
            label = "进行中" if start <= now else (
                f"{mins // 60}小时{mins % 60}分" if mins >= 60 else f"{mins}分钟")
        soon = start - now <= 300 and now < end
        band = band_right - band_left
        p.setFont(ui_font(12.5, W.DemiBold, num=True))
        fm = QtGui.QFontMetrics(p.font())
        tw = fm.horizontalAdvance(head)
        if band <= tw + 30:
            return                               # 空隙太窄放不下（size_hint 正常时到不了这里）
        p.setFont(ui_font(12.5, W.Medium))
        fm2 = QtGui.QFontMetrics(p.font())
        text = f"{ev.get('title') or ''} · {label}"
        full = tw + 4 + min(fm2.horizontalAdvance(text), band - tw - 8)
        left = band_left + (band - full) / 2.0   # 居中：短的视觉落在空隙正中
        p.setPen(theme.text(a))
        p.drawText(QtCore.QRectF(left, r.y(), tw + 2, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, head)
        p.setFont(ui_font(12.5, W.Medium))
        p.setPen(QtGui.QColor(theme.accent) if soon else theme.text2(a))
        p.drawText(QtCore.QRectF(left + tw + 4, r.y(), full - tw - 4, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm2.elidedText(text, Qt.TextElideMode.ElideRight, int(full - tw - 4)))

    def set_next_event(self, ev: dict | None):
        """飞书日历的下一场会议；None / 空 dict 表示没有，宽度随之收回。"""
        self.next_event = dict(ev) if ev else None

    def _paint_media(self, p, r, a):
        cy = r.center().y()
        x = r.x() + 6
        cr = QtCore.QRectF(x + 2, cy - 13, 26, 26)
        p.setOpacity(a)
        if self.cover is not None:
            p.drawPixmap(cr.toRect(), self.cover)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.card(1.4))
            p.drawRoundedRect(cr, 7, 7)
            p.setFont(icon_font(13))
            p.setPen(theme.text(0.8))
            p.drawText(cr, Qt.AlignmentFlag.AlignCenter, G.MUSIC)
        p.setOpacity(1.0)
        # 最右侧：播放 / 暂停键（收起时也能直接点）；左边是音频律动条（跟随系统输出峰值）
        right = self._badges(p, r.right() - 14, cy, a) - 4 if any(self.badges.values()) else r.right() - 8
        pr = QtCore.QRectF(right - 28, cy - 14, 28, 28)
        self.play_rect = pr
        hov = self.play_hover
        if hov > 0.01:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.hover() if hasattr(theme, "hover") else theme.card(1.2))
            p.setOpacity(a * hov)
            p.drawEllipse(pr.adjusted(1, 1, -1, -1))
            p.setOpacity(1.0)
        p.setFont(icon_font(14))
        p.setPen(theme.text(a))
        p.drawText(pr, Qt.AlignmentFlag.AlignCenter, G.PAUSE if self.media.get("playing") else G.PLAY)
        bars_w = 26
        bx = pr.left() - 6 - bars_w
        t = time.monotonic()
        pk = clamp(self._peak * 1.6, 0, 1)
        for i in range(4):
            target = 0.18 + pk * (0.55 + 0.45 * math.sin(t * (7.3 + i * 2.1) + i * 1.7) ** 2)
            self._bars[i] += (target - self._bars[i]) * 0.35
            h = 4 + 14 * self._bars[i]
            br = QtCore.QRectF(bx + i * 7, cy - h / 2, 3.6, h)
            c = theme.text(0.85 * a)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(br, 1.8, 1.8)
        # 中间：当前歌词（有歌词时）或 标题 · 歌手，过长时滚动
        tx = cr.right() + 10
        tw = bx - 10 - tx
        title = self.media.get("title", "")
        artist = self.media.get("artist", "")
        text = f"{title}  ·  {artist}" if artist else title
        idx, line, _tr = self.lyric_now()
        if line:
            text = line
        if idx != self._lyr_idx:                      # 换行：旧行上移淡出，新行从下方淡入
            self._lyr_prev = self._lyr_cur if self._lyr_idx != -2 else ""
            self._lyr_idx, self._lyr_t = idx, t
        self._lyr_cur = text
        k = ease_out((t - self._lyr_t) / 0.32)
        p.setFont(ui_font(13, W.Medium))
        fm = QtGui.QFontMetrics(p.font())
        full = fm.horizontalAdvance(text)
        p.save()
        p.setClipRect(QtCore.QRectF(tx, r.y(), tw, r.height()))
        if k < 1 and self._lyr_prev:
            p.setPen(theme.text(a * (1 - k)))
            p.drawText(QtCore.QRectF(tx, r.y() - 9 * k, tw, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignHCenter if line else Qt.AlignmentFlag.AlignLeft),
                       fm.elidedText(self._lyr_prev, Qt.TextElideMode.ElideRight, int(tw)))
        p.translate(0, 9 * (1 - k) if self._lyr_prev else 0)
        p.setPen(theme.text(a * (k if self._lyr_prev else 1.0)))
        t = t - self._lyr_t                           # 滚动从这一行出现时开始计时
        if full <= tw:
            # 歌词居中显示；歌名 · 歌手靠左
            h_al = Qt.AlignmentFlag.AlignHCenter if line else Qt.AlignmentFlag.AlignLeft
            p.drawText(QtCore.QRectF(tx, r.y(), tw, r.height()), Qt.AlignmentFlag.AlignVCenter | h_al, text)
        else:
            gap = 40
            period = (full + gap) / 34.0      # 34 px/s
            ph = (t % (period + 2.0))
            off = 0 if ph < 2.0 else (ph - 2.0) * 34.0
            for k in (0, 1):
                p.drawText(QtCore.QRectF(tx - off + k * (full + gap), r.y(), full + 4, r.height()),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            # 两端渐隐
            for left in (True, False):
                g = QtGui.QLinearGradient(tx if left else tx + tw - 14, 0, tx + 14 if left else tx + tw, 0)
                g.setColorAt(0 if left else 1, QtGui.QColor(0, 0, 0, 255))
                g.setColorAt(1 if left else 0, QtGui.QColor(0, 0, 0, 0))
            # （渐隐需要独立图层，代价较高，这里省略，靠裁剪即可）
        p.restore()

    def _paint_activity(self, p, r, a):
        act = self.activity or {}
        cy = r.center().y()
        t = act.get("type")
        enter = ease_out((time.monotonic() - act.get("start", 0)) / 0.35)
        leads = bool(act.get("leads"))
        text_a = a
        if leads:
            # Life Leads：小脸站图标位（消息不盖脸的红线），标题/副标题从脸旁滑入。
            # 脸给到接近气泡满高（真机反馈：太挤太小），与文本留足呼吸位
            reveal_at = float(act.get("notice_until") or act.get("start") or 0.0)
            slide = ease_out(clamp((time.monotonic() - reveal_at) / LEADS_REVEAL_S, 0.0, 1.0))
            self.pet.paint(p, r.x() + 27, cy, 1.1, a)
            x = r.x() + 54 + (1.0 - slide) * 12.0
            text_a = a * (0.35 + 0.65 * slide)
        else:
            color = act.get("color")
            # G4 反馈修正（2026-12-08）：表情时刻撞上直显气泡时，脸站到图标位
            # 陪着气泡演。原本借视图的 peek 在气泡期间被 mode() 压制成 activity，
            # 表情根本看不见（决策 TTL 4s < 气泡 6s，气泡结束表情已过期）。
            # 脸的站位与 leads 一致，两种气泡的陪伴观感统一；音量/亮度条
            # 布局敏感，不参与。
            if (t not in ("volume", "brightness")
                    and self._peek_until > time.monotonic()):
                self.pet.paint(p, r.x() + 27, cy, 1.1, a)
                x = r.x() + 54
            else:
                # 左侧图标圆
                d = 26
                cr = QtCore.QRectF(r.x() + 9, cy - d / 2, d, d)
                if color is not None:
                    c = QtGui.QColor(color)
                    c.setAlphaF(a)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(c)
                    p.drawEllipse(cr)
                    p.setPen(QtGui.QColor(255, 255, 255, round(255 * a)))
                else:
                    p.setPen(theme.text(a))
                img = act.get("icon")
                if isinstance(img, QtGui.QPixmap):
                    p.setOpacity(a)
                    p.drawPixmap(cr.toRect(), img)
                    p.setOpacity(1)
                else:
                    p.setFont(icon_font(13 if color is not None else 16))
                    p.drawText(cr, Qt.AlignmentFlag.AlignCenter, act.get("glyph", G.BELL))
                x = cr.right() + 10
        if t in ("volume", "brightness"):
            v = clamp(act.get("value", 0.0), 0, 1)
            bw = r.right() - 52 - x
            track = QtCore.QRectF(x, cy - 3, bw, 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.track())
            p.drawRoundedRect(track, 3, 3)
            p.setBrush(theme.text(a))
            p.drawRoundedRect(QtCore.QRectF(x, cy - 3, max(6, bw * v * enter), 6), 3, 3)
            p.setFont(ui_font(12.5, W.DemiBold, num=True))
            p.setPen(theme.text(a))
            p.drawText(QtCore.QRectF(r.right() - 48, r.y(), 34, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       "静音" if act.get("muted") else f"{round(v * 100)}")
            return
        n = int(act.get("count", 1))
        title = act.get("title", "")
        sub = act.get("sub", "")
        p.setFont(ui_font(13, W.DemiBold))
        fm = QtGui.QFontMetrics(p.font())
        tw = fm.horizontalAdvance(title)
        right_pad = 30 if n > 1 else 14          # 右侧留出 +N 计数的位置
        avail = r.right() - right_pad - x
        tc = act.get("title_color")
        p.setPen(QtGui.QColor(tc) if tc else theme.text(text_a))
        p.drawText(QtCore.QRectF(x, r.y(), min(tw + 2, avail), r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(title, Qt.TextElideMode.ElideRight, int(avail)))
        if sub and tw + 10 < avail:
            p.setFont(ui_font(12))
            fm2 = QtGui.QFontMetrics(p.font())
            sc = act.get("sub_color")
            p.setPen(QtGui.QColor(sc) if sc else theme.text2(text_a))
            sw = avail - tw - 10
            p.drawText(QtCore.QRectF(x + tw + 10, r.y(), sw, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fm2.elidedText(sub, Qt.TextElideMode.ElideRight, int(sw)))
        if n > 1:
            # MERGED（G2.2 T3）：同一轮呈现里又到了几条，只加计数不连播
            p.setFont(ui_font(11, W.DemiBold, num=True))
            p.setPen(theme.text2(text_a))
            p.drawText(QtCore.QRectF(r.right() - 30, r.y(), 24, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       f"+{n - 1}")
