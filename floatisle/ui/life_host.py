# -*- coding: utf-8 -*-
"""LifeHost：LifeCore 内核 ↔ 浮屿界面的事件适配层与表现适配器（G2）。

内核（core/life/）只认抽象 LifeEvent 与 BehaviorDecision，不认识任何服务与
控件；本模块是它唯一的生产调用方，负责双向翻译：

    ctx.* 信号 → 适配纯函数 → LifeEvent → 内核 → BehaviorDecision → 表现

拆解依据：docs/ROADMAP.md G2 节任务清单（T1–T3 同文件，T4 在 app.py 装配）。
硬规则（规范 §3.1 / §5）：高频信号先在这里聚合，禁止逐条喂内核；适配层
产出的事件必须是事实描述，不许夹带表现命令。

事件源取舍（实施时收窄，与拆解的差异在此备案）：
- 吞噬只喂「成功」：内核没有 kind 级权重表（G1 只有来源级），失败事件走
  user 来源会被算成正情绪；且现有 UI 的吐出 / 困惑动画已充分表达失败，
  生命系统再知道也无处表达。
- 「点击形象」不接：主页形象与收起态形象都没有现成的点击事件钩子，为
  G2 给形象新增交互行为超出了「表现适配」的范围，留待产品需要时再做。
- 邮件事实只走 mailcheck.new_mail 一条路：notify.notified 里的 kind="mail"
  是 mailcheck 转发出去的同一件事，LifeHost 在那边跳过，防止同一封邮件双喂。

本模块四段：事件转换纯函数（evt_* / media_key）→ 合并窗 RecentGate →
行为→表现映射（BEHAVIOR_FACES / 情绪调制 expression_for / apply_decision，
G2.2 T1 起表情与时长按内核快照调制）→ 宿主外壳 LifeHost（接信号、喂内核、
30s 问一次自主行为、把决策演出来）。
"""
from __future__ import annotations

import random
import time

from PySide6 import QtCore

from ..core import crash
from ..core.config import cfg
from ..core.life.kernel import DEFAULT_INTENSITY, LifeCore
from .skits import NIGHT_HOURS, SKIT_JOY, SKIT_PEEK, SKIT_SLEEPY, SkitDirector
from ..core.life.model import (BEHAVIOR_ACKNOWLEDGE, BEHAVIOR_CELEBRATE,
                                BEHAVIOR_COMFORT, BEHAVIOR_CURIOUS,
                                BEHAVIOR_IDLE_VARIATION, BEHAVIOR_REST, PRIORITY_IDLE,
                                PRIORITY_SYSTEM, SOURCE_AGENT, SOURCE_ENVIRONMENT,
                                SOURCE_MEDIA, SOURCE_SYSTEM, SOURCE_USER,
                                BehaviorDecision, LifeEvent, LifeSnapshot, Personality)

# ------------------------------------------------ 事件类型（稳定命名，"来源.名词"，规范 §3.1）
KIND_NOTIFY = "notify.arrived"          # 系统通知到达
KIND_MAIL = "mail.arrived"              # 新邮件
KIND_STOCK_ALERT = "stock.alert"        # 股票涨跌 / 阈值告警
KIND_MEDIA_TRACK = "media.track_changed"  # 切歌（同曲重复不算）
KIND_AGENT_TURN = "agent.turn_done"     # Agent 会话说完一轮
KIND_AGENT_ERROR = "agent.error"        # Agent 会话 / Provider 出错
KIND_AGENT_ACTIVITY = "agent.activity"  # G4 R3：持续工作摘要（低频、有语义）
KIND_ABSORB_OK = "absorb.success"       # 吞噬成功
KIND_NEAR = "interaction.near"          # 光标靠近形象
KIND_POKE = "interaction.poke"          # G5 T2：被戳一下（点击形象，主动互动）
KIND_CONTEXT = "context.changed"        # 前台应用分类变化（只作上下文）

# ------------------------------------------------ 合并窗（秒）与语义合并键
# 键 = 类别 + 语义主体（_skey）：同一个体的重复是噪声，不同个体是各自的事实。
GATE_NOTIFY_S = 8.0     # 通知：同一应用连弹多条只喂一条（notify:微信 / notify:飞书 互不吞）
GATE_MAIL_S = 8.0       # 邮件：同一账号连报只喂一条（mail:账号）
GATE_STOCK_S = 8.0      # 股票告警：同一只 8s 内多条只喂一条（stock:代码；多只同时触发各喂）
GATE_MEDIA_S = 30.0     # 切歌：30s 内连切只认第一首（类别级：连切本身就是噪声）
GATE_NEAR_S = 60.0      # 靠近：60s 内反复凑近不重复报（类别级）
GATE_POKE_S = 15.0      # 戳（G5 T2）：连点不刷屏；内核侧同类合并还会继续递减收益（类别级）
GATE_CONTEXT_S = 10.0   # 前台切换：alt-tab 抖动去重（类别级）
GATE_AGENT_S = 10.0     # Agent：同一提供方同一事实连发只喂一条（agent:类型:提供方）
GATE_ABSORB_S = 8.0     # 吞噬：同类内容连续吸入只认第一次（absorb:类型）

# G4（2026-12-08 拍板：节奏摘要 / 匿名哈希+30s 过期 / 独立开关）：
AGENT_EVENT_TTL_S = 30.0        # R4：Agent 事实事件 30s 过期（即时消费，纯合规兜底）
AGENT_RHYTHM_WINDOW_S = 1200.0  # R3 节奏窗口：20 分钟内完成的轮次算同一「波」工作
AGENT_RHYTHM_MIN_TURNS = 3      # 一波里完成 ≥3 轮才算「持续工作」，产出摘要

TICK_S = 30.0      # 自主行为询问周期（内核内部还有 600s 级别的频率门）
NOTE_GAP_S = 60.0  # 内核丢弃事件的落盘提示最多每分钟一条

_DIAG_GAP_S = 60.0                              # 表现适配器异常的诊断限频：每侧每分钟一条
_diag_last = {"living": 0.0, "face": 0.0}       # 上次落盘时刻（模块级：纯函数外挂的最小状态）


def _skey(category: str, entity) -> str:
    """合并窗语义键：类别 + 个体；个体缺失退回纯类别（宁可多合并也别造空个体键）。"""
    text = str(entity or "").strip()
    return f"{category}:{text}" if text else category


def _diag_side(side: str, exc: Exception):
    """表现适配器异常的独立限频落盘（兑现 AGENTS「except 不许静默」；每侧每分钟最多一条）。"""
    now = time.monotonic()
    if now - _diag_last[side] < _DIAG_GAP_S:
        return
    _diag_last[side] = now
    crash.warn(f"表现适配器 {side} 异常（限频诊断）：{type(exc).__name__}: {exc}")


def _pair(key: str, value) -> tuple[str, str] | None:
    """非空字符串才进 context（模型层拒绝空键空值，这里提前滤掉）。"""
    text = str(value or "").strip()
    return (key, text[:120]) if text else None


def _pairs(*items: tuple[str, object] | None) -> tuple[tuple[str, str], ...] | None:
    """把若干 (键, 值) 收成 context 元组；全为空返回 None。"""
    pairs = [p for p in (i for i in items if i is not None) if p is not None]
    pairs = [p for p in pairs if p[1]]
    return tuple(pairs) or None


def _evt(event_id: str, source: str, kind: str, now: float,
         intensity: float | None = None, confidence: float | None = None,
         context=None, expires_at: float | None = None) -> LifeEvent:
    """统一构造：now 即发生时刻（适配层实时转换，不做时钟换算）。"""
    return LifeEvent(event_id=event_id, source=source, kind=kind, occurred_at=now,
                     intensity=intensity, confidence=confidence, context=context,
                     expires_at=expires_at)


def evt_notify(payload: dict, event_id: str, now: float) -> LifeEvent:
    """系统通知。payload 键宽松（app/title/subject/kind 都可能有），缺了就缺着。"""
    return _evt(event_id, SOURCE_SYSTEM, KIND_NOTIFY, now,
                context=_pairs(_pair("app", payload.get("app")),
                               _pair("kind", payload.get("kind"))))


def evt_mail(payload: dict, event_id: str, now: float) -> LifeEvent:
    """新邮件。count 是可信强度口径之外的事实，放 context；强度留空不伪造。"""
    count = payload.get("count")
    try:
        count_text = str(int(count))
    except (TypeError, ValueError):
        count_text = ""
    return _evt(event_id, SOURCE_SYSTEM, KIND_MAIL, now,
                context=_pairs(_pair("count", count_text),
                               _pair("user", payload.get("user"))))


def evt_stock_alert(payload: dict, event_id: str, now: float) -> LifeEvent:
    """股票告警。pct 是数值事实，可信度不打折（服务端阈值触发，非猜测）。"""
    pct = payload.get("pct")
    try:
        pct_text = f"{float(pct):+.2f}%"
    except (TypeError, ValueError):
        pct_text = ""
    return _evt(event_id, SOURCE_SYSTEM, KIND_STOCK_ALERT, now,
                confidence=0.9,
                context=_pairs(_pair("code", payload.get("code")),
                               _pair("name", payload.get("name")),
                               _pair("pct", pct_text)))


def media_key(payload: dict) -> tuple[str, str] | None:
    """曲目身份：(title, artist)。没有标题 = 没有在播事实。"""
    title = str(payload.get("title") or "").strip()
    if not title:
        return None
    return title, str(payload.get("artist") or "").strip()


def evt_media_track(prev_key: tuple[str, str] | None, payload: dict,
                    event_id: str, now: float) -> LifeEvent | None:
    """切歌转移：与上一首同曲（轮询重复 / 暂停恢复）返回 None，不喂内核。"""
    key = media_key(payload)
    if key is None or key == prev_key:
        return None
    return _evt(event_id, SOURCE_MEDIA, KIND_MEDIA_TRACK, now,
                context=_pairs(_pair("title", key[0]), _pair("artist", key[1])))


def evt_agent(kind: str, payload: dict, event_id: str, now: float,
              strength: float = 1.0) -> LifeEvent | None:
    """Agent 守望事件（watch.event 的 kind payload）。未知 kind 返回 None。

    Agent 事实默认低权重、低可信（规范 §6）——强度与可信度都留空，让内核
    按保守口径处理，不因为会话跑完就表现兴奋。G4 R4：会话标识以匿名哈希进
    context（情绪系统接触不到会话内容与标题），事件 30s 过期兜底。
    strength 是用户档（island.living.life.agent_strength）：1.0 保持 None
    原样（= 内核 DEFAULT_INTENSITY 的保守口径，零行为变化）；调低才落具体
    值（DEFAULT_INTENSITY × strength），只缩情绪轻重，不改事实语义。
    """
    if kind == "turn_done":
        agent_kind = KIND_AGENT_TURN
    elif kind == "error":
        agent_kind = KIND_AGENT_ERROR
    else:
        return None
    intensity = None if strength >= 1.0 else round(DEFAULT_INTENSITY * strength, 3)
    return _evt(event_id, SOURCE_AGENT, agent_kind, now,
                intensity=intensity,
                context=_pairs(_pair("provider", payload.get("provider")),
                               _pair("session", payload.get("session"))),
                expires_at=now + AGENT_EVENT_TTL_S)


def evt_absorb_ok(event_id: str, now: float) -> LifeEvent:
    """吞噬成功（absorb.done 信号 ok=True 时）。用户直接操作：高强度高可信。"""
    return _evt(event_id, SOURCE_USER, KIND_ABSORB_OK, now,
                intensity=1.0, confidence=1.0)


def evt_near(event_id: str, now: float) -> LifeEvent:
    """光标靠近形象。靠近本身没有可信强度，留空按保守口径。"""
    return _evt(event_id, SOURCE_USER, KIND_NEAR, now)


def evt_poke(event_id: str, now: float) -> LifeEvent:
    """被戳一下（G5 T2 点击回应）。主动互动：比靠近强（强度 0.7），
    比吞噬轻（不抢满 1.0）；来源可信（用户亲手点的）。"""
    return _evt(event_id, SOURCE_USER, KIND_POKE, now, intensity=0.7, confidence=0.9)


def evt_context(kind_str: str, event_id: str, now: float) -> LifeEvent:
    """前台分类变化（ide/media/fullscreen/chat/other）。纯上下文：不产行为不动情绪。"""
    return _evt(event_id, SOURCE_ENVIRONMENT, KIND_CONTEXT, now,
                context=_pairs(_pair("kind", kind_str)))


class RecentGate:
    """同类事件合并窗：allow() 首次放行，窗口内重复拒绝，过期自动放行。

    只在主线程用（LifeHost 的信号回调都在主线程），所以不做锁。
    """

    def __init__(self):
        self._last: dict[str, float] = {}

    def allow(self, key: str, now: float, window_s: float) -> bool:
        last = self._last.get(key)
        if last is not None and now - last < window_s:
            return False
        self._last[key] = now
        return True


class AgentRhythm:
    """G4 R3：把 Agent 轮次聚合成低频「持续工作」摘要（拍板 2026-12-08）。

    只在主线程用（LifeHost 的槽里）。按提供方分账，窗口内的轮次构成一「波」
    工作：波内第 N 轮（N = AGENT_RHYTHM_MIN_TURNS）首次达标时产出一次摘要，
    波还在延续就不重复报；整窗轮次全部老化出窗（约 20 分钟无产出）后重新
    攒够才再报——天然「一波至多一条」，不需要再叠合并窗。

    error 不进账：出错不是节奏，告警语义已经由 error 事件本身承载。
    """

    def __init__(self):
        self._turns: dict[str, list[float]] = {}

    def reset(self):
        self._turns.clear()

    def observe(self, kind: str, provider: str, now: float,
                session: str = "") -> tuple[str, int, float] | None:
        """一个守望事件进账，按「提供方 + 会话」分账（G4 复审 2026-12-08：
        Claude 的三个不同会话各完成一轮 ≠ 持续工作，同一会话连续三轮才算）。
        达到阈值的那一轮返回 (provider, 窗口内轮数, 波跨度分钟)。"""
        if kind != "turn_done" or not provider:
            return None
        key = (provider, session or "")
        turns = self._turns.setdefault(key, [])
        cutoff = now - AGENT_RHYTHM_WINDOW_S
        while turns and turns[0] < cutoff:
            turns.pop(0)                    # 老化先于入账：这一轮之前的状态
        if len(self._turns) > 64:           # 防陈账膨胀：顺手清掉已老化的空账
            stale = [k for k, v in self._turns.items() if not v and k != key]
            for k in stale:
                del self._turns[k]
        if len(turns) + 1 < AGENT_RHYTHM_MIN_TURNS:
            turns.append(now)
            return None
        turns.append(now)
        return None if len(turns) > AGENT_RHYTHM_MIN_TURNS \
            else (provider, len(turns), (turns[-1] - turns[0]) / 60.0)


# ------------------------------------------------ 行为 → 表现（规范 §7；G2.2 T1 起情绪调制）
# 映射表只挑现有表情池里的稳态表情；yawn/stretch 在 REST_MOODS 白名单里，flash() 认。
# Living 侧只保留 celebrate→bump 一条映射（规范 §7.2：不把行为都映射成窗口变形）。
# G2.2 T1：BEHAVIOR_FACES 退化为「中性情绪的基准时长 + 快照缺失时的兜底」；
# 实际表情由 mood_candidates / expression_for 按情绪快照调制（见下）。
BEHAVIOR_FACES = {
    BEHAVIOR_ACKNOWLEDGE: ("wink", 1.2),      # 轻量回应：眨个眼
    BEHAVIOR_CURIOUS: ("curious", 1.6),       # 表达关注：探头看
    BEHAVIOR_CELEBRATE: ("excited", 1.4),     # 短暂积极：兴奋（另附鼓起）
    BEHAVIOR_COMFORT: ("content", 1.8),       # 柔和安抚：满足
    BEHAVIOR_REST: ("yawn", 2.0),             # 安静倾向：打哈欠
}
IDLE_FACE_S = 1.5         # 待机小变化的表情时长
PEEK_TAIL_S = 1.0         # 表情时刻：闪完后再多留一会儿形象视图，别一闪而过

# ------------------------------------------------ 小剧场（Pet Life 2.0，表现层编排）
# 自主决策 → 小剧场的映射与概率：内核调度（节奏窗 / 冷却 / 抢占 / 概率门）原样
# 运转，命中时表现适配层把「单次表情 flash」升级成「连贯小动作」；没命中、
# 冷却中或脸不支持（测试替身）一律落回原 expression_for 路径，原表现零变化。
# 三份剧本与排期口（同名冷却 / 全局间隔）在 ui/skits.py。
SKIT_PROB_PEEK = 0.35        # 自主 curious → 偷偷观察
SKIT_PROB_SLEEPY = 0.40      # 自主 rest → 困困了
SKIT_PROB_JOY_IDLE = 0.30    # 自主 idle_variation → 突然开心（彩蛋）
SKIT_PROB_JOY_AGENT = 0.60   # G4 R3「持续工作一波」摘要 → 突然开心
NIGHT_PROB_S = 0.30          # 深夜「困困了」加场概率（另有独立 45min 冷却窗）
AUTONOMOUS_SKITS = {
    BEHAVIOR_CURIOUS: (SKIT_PEEK, SKIT_PROB_PEEK),
    BEHAVIOR_REST: (SKIT_SLEEPY, SKIT_PROB_SLEEPY),
    BEHAVIOR_IDLE_VARIATION: (SKIT_JOY, SKIT_PROB_JOY_IDLE),
}


def _night_hour() -> int:
    """本地钟小时（深夜「困困了」的时段判定；测试注入点）。"""
    return time.localtime().tm_hour


def flash_duration(dec: BehaviorDecision) -> float:
    """决策对应的表情时长（表情时刻借视图要借多久就看它）。"""
    if dec.kind == BEHAVIOR_IDLE_VARIATION:
        return IDLE_FACE_S
    return BEHAVIOR_FACES.get(dec.kind, ("", IDLE_FACE_S))[1]


def pick_idle_mood(face, rng: random.Random | None = None) -> str:
    """待机小变化：从常规池随机挑一个与当前不同的；池空回退 wink。

    rng 可注入（LifeHost 传自己的随机源）；face 只要长得像 PetFace
    （有 MOODS / flash_mood / mood 属性），测试用替身即可。
    G2.2 T1：有内核快照时走 expression_for 的加权池，本函数退化为
    「无快照时的兜底」。
    """
    r = rng if rng is not None else random
    current = str(getattr(face, "flash_mood", "") or getattr(face, "mood", "") or "")
    pool = [m for m in getattr(face, "MOODS", ()) if m != current]
    return r.choice(pool) if pool else "wink"


def _face_moods(face) -> tuple:
    """PetFace 的可闪表情池（测试替身没有 MOODS 属性时为空元组）。"""
    return tuple(getattr(face, "MOODS", ()) or ())


def _face_current(face) -> str:
    """当前瞬态/常态表情：IDLE_VARIATION 抽选要避开它（不与上次重复）。"""
    return str(getattr(face, "flash_mood", "") or getattr(face, "mood", "") or "")


# ------------------------------------------------ 情绪调制（G2.2 T1：情绪-表现映射矩阵）
# 原则（G2.2 规范 §4）：情绪只推候选权重与时长，不引入白名单外的表情、
# 不逐帧重抽（每次决策只抽一次）、不接管用户交互/吞噬等高优先级路径
# （那些仍走 react() / FLASH_MOODS，后到者赢）。基准表情在中性情绪下恒占
# 主导（≈0.5 起步）：情绪是「同一件事在不同心情下的不同表达」，不是换剧本。

_IDLE_UPBEAT = frozenset({"happy", "love", "star", "laugh", "excited",
                          "playful", "smug", "wink"})
_IDLE_CALM = frozenset({"sleep", "bored", "squint", "content", "relieved",
                        "shy", "bashful"})
_IDLE_TENSE = frozenset({"confused", "pout", "cry", "angry", "pleading", "dizzy",
                         "down"})
_IDLE_IMPISH = frozenset({"playful", "smug", "wink"})   # 顽皮人格把待机往调皮推


def mood_candidates(kind: str, snap: LifeSnapshot,
                    priority: int = PRIORITY_IDLE) -> list[tuple[str, float]]:
    """行为 × 情绪快照 × 优先级 → 候选表情权重表（纯函数，可离线穷举）。

    valence+ → 开心系；arousal+ → 活跃系、− → 安静系；comfort− → 谨慎系；
    人格四维小幅加权（curiosity 推 curious、playfulness 推 playful、
    sociability 推回应系）。全部候选都在 PetFace 可闪白名单（MOODS ∪
    REST_MOODS）内，flash() 全都认。

    G2.2 真机反馈（2026-12-08）：系统级提醒（PRIORITY_SYSTEM，通知/邮件/
    股票）走「交互感」池——探头看你、眼睛亮、来劲，不再套害羞/嘟嘴这类
    情绪脸；精确匹配 PRIORITY_SYSTEM，吞噬（PRIORITY_USER）保持情绪池。
    """
    v = max(-1.0, min(1.0, float(snap.valence)))
    a = max(-1.0, min(1.0, float(snap.arousal)))
    c = max(-1.0, min(1.0, float(snap.comfort)))
    p = snap.personality
    pos_v, neg_v = max(0.0, v), max(0.0, -v)
    hi_a, lo_a = max(0.0, a), max(0.0, -a)
    hi_c, lo_c = max(0.0, c), max(0.0, -c)
    if kind == BEHAVIOR_ACKNOWLEDGE:
        if priority == PRIORITY_SYSTEM:
            return [("curious", 0.30 + 0.12 * p.curiosity + 0.08 * hi_a),
                    ("star", 0.22 + 0.14 * pos_v),
                    ("happy", 0.15 + 0.12 * pos_v),
                    ("playful", 0.12 + 0.12 * p.playfulness),
                    ("wink", 0.12 + 0.08 * p.sociability),
                    ("love", 0.09 + 0.10 * pos_v * p.sociability)]
        return [("wink", 0.50 + 0.10 * p.sociability),
                ("happy", 0.06 + 0.22 * pos_v),
                ("love", 0.04 + 0.12 * pos_v * p.sociability),
                ("star", 0.05 + 0.12 * hi_a),
                ("shy", 0.05 + 0.15 * lo_c),
                ("relieved", 0.04 + 0.12 * hi_c),
                # 效价门：明显愉悦（v ≥ 0.6）时嘟嘴整体剔除——开心的时候不闹别扭
                ("pout", (0.03 + 0.10 * neg_v) if v < 0.6 else 0.0)]
    if kind == BEHAVIOR_CURIOUS:
        return [("curious", 0.50 + 0.18 * p.curiosity + 0.10 * hi_a),
                ("star", 0.08 + 0.14 * hi_a + 0.06 * p.curiosity),
                ("confused", 0.05 + 0.14 * lo_c),
                ("playful", 0.04 + 0.12 * p.playfulness),
                ("eager", 0.10 + 0.08 * p.curiosity + 0.06 * pos_v),
                ("squint", 0.04 + 0.08 * lo_a),
                ("shy", 0.03 + 0.08 * lo_c)]
    if kind == BEHAVIOR_CELEBRATE:
        return [("excited", 0.40 + 0.18 * hi_a),
                ("laugh", 0.10 + 0.22 * pos_v),
                ("star", 0.10 + 0.16 * pos_v + 0.06 * hi_a),
                ("love", 0.08 + 0.14 * pos_v * p.sociability),
                ("playful", 0.06 + 0.14 * p.playfulness),
                ("happy", 0.06 + 0.10 * pos_v)]
    if kind == BEHAVIOR_COMFORT:
        # 「down」是低舒适时的短暂失落（规范 §4.3：不自动演成强烈负面表情）
        return [("content", 0.50 + 0.16 * hi_c),
                ("relieved", 0.10 + 0.16 * hi_c + 0.06 * pos_v),
                ("happy", 0.08 + 0.10 * pos_v),
                ("wink", 0.06 + 0.08 * p.sociability),
                ("down", 0.05 + 0.12 * lo_c),
                ("shy", 0.04 + 0.10 * lo_c),
                ("sleep", 0.03 + 0.10 * lo_a)]
    if kind == BEHAVIOR_REST:
        return [("yawn", 0.45 + 0.20 * lo_a),
                ("sleep", 0.15 + 0.18 * lo_a),
                ("stretch", 0.12 + 0.12 * lo_a + 0.06 * p.calmness),
                ("content", 0.08 + 0.12 * hi_c),
                ("bored", 0.04 + 0.10 * neg_v * lo_a)]
    return []                       # 未知行为：无候选 → expression_for 走兜底


def _weighted_pick(pairs: list[tuple[str, float]], rng) -> str:
    """按权重挑一个；权重全非正时返回空串（调用方兜底）。"""
    total = sum(w for _, w in pairs if w > 0.0)
    if total <= 0.0:
        return ""
    x = rng.random() * total
    for mood, w in pairs:
        if w <= 0.0:
            continue
        x -= w
        if x < 0.0:
            return mood
    return pairs[-1][0]


def modulated_duration(kind: str, snap: LifeSnapshot, intensity: float = 0.5) -> float:
    """瞬态表情时长：兴奋更轻快（短）、低唤醒与平静人格更绵长、强度略拉长。

    中性快照（arousal=0, calmness=0.5, intensity=0.5）恰好回到基准时长；
    结果夹在 [0.6, 3.2] 秒。
    """
    if kind == BEHAVIOR_IDLE_VARIATION:
        base = IDLE_FACE_S
    else:
        base = BEHAVIOR_FACES.get(kind, ("", IDLE_FACE_S))[1]
    a = max(-1.0, min(1.0, float(snap.arousal)))
    k = ((1.0 - 0.22 * max(0.0, a) + 0.16 * max(0.0, -a))
         * (1.0 + 0.24 * (float(snap.personality.calmness) - 0.5))
         * (0.90 + 0.20 * max(0.0, min(1.0, float(intensity)))))
    return round(min(3.2, max(0.6, base * k)), 2)


def expression_for(dec: BehaviorDecision, snap: LifeSnapshot | None, rng=None,
                   moods: tuple = (), current_mood: str = "") -> tuple[str, float]:
    """情绪适配层主入口（G2.2 T1）：决策 × 内核快照 → (表情, 时长)。

    - 固定种子 + 相同输入 ⇒ 相同输出（rng 注入；同一次决策只抽选一次）；
    - 快照缺失（snap=None）回退 G2 固定映射，行为与 G2 完全一致；
    - IDLE_VARIATION 需要 moods（PetFace.MOODS）并避开 current_mood；
    - 快照字段异常（理论上内核已夹紧）也安全回退，不让表现路径抛异常。
    """
    r = rng if rng is not None else random
    try:
        if snap is None:
            if dec.kind == BEHAVIOR_IDLE_VARIATION:
                return "", IDLE_FACE_S
            return BEHAVIOR_FACES.get(dec.kind, ("", IDLE_FACE_S))
        if dec.kind == BEHAVIOR_IDLE_VARIATION:
            pairs = []
            for m in moods:
                if m == current_mood:
                    continue
                w = 1.0
                if m in _IDLE_UPBEAT:
                    w += 1.2 * max(0.0, float(snap.valence)) \
                        + 0.6 * max(0.0, float(snap.arousal))
                if m in _IDLE_CALM:
                    w += 1.0 * max(0.0, -float(snap.arousal)) \
                        + 0.6 * max(0.0, float(snap.comfort))
                if m in _IDLE_TENSE:
                    w += 0.9 * max(0.0, -float(snap.comfort))
                if m in _IDLE_IMPISH:
                    w += 0.9 * float(getattr(snap.personality, "playfulness", 0.5))
                pairs.append((m, w))
            mood = _weighted_pick(pairs, r)
            if not mood:
                return "wink", IDLE_FACE_S
            return mood, modulated_duration(dec.kind, snap)
        mood = _weighted_pick(mood_candidates(dec.kind, snap, int(dec.priority)), r)
        if not mood:
            base, _d = BEHAVIOR_FACES.get(dec.kind, ("", IDLE_FACE_S))
            return (base, IDLE_FACE_S) if base else ("", IDLE_FACE_S)
        return mood, modulated_duration(dec.kind, snap, float(dec.intensity))
    except Exception:                                # noqa: BLE001 — 异常快照回退 G2 映射
        if dec.kind == BEHAVIOR_IDLE_VARIATION:
            return "", IDLE_FACE_S
        return BEHAVIOR_FACES.get(dec.kind, ("", IDLE_FACE_S))


def apply_decision(dec: BehaviorDecision, face=None, living=None,
                   allow_face: bool = True, rng: random.Random | None = None,
                   snap: LifeSnapshot | None = None, moods: tuple = (),
                   current_mood: str = "") -> bool:
    """把一个决策演出来，返回是否真的动了表现。

    拒绝与隔离（规范 §7.3 / §8）：
    - `allow_face=False`（细边 / 收起不可见）时跳过表情，celebrate 仍可鼓起
      （岛体动画不依赖形象可见）；
    - living 与 face 各自独立 try：任一适配器抛异常只让「自己这一半」落空，
      另一半照常执行——单适配器失效不影响另一适配器（规范 §8）。
    - G2.2 T1：传 snap（内核快照）时表情与时长按情绪调制（expression_for）；
      不传或快照异常保持 G2 固定映射，行为不变。
    """
    acted = False
    if dec.kind == BEHAVIOR_CELEBRATE and living is not None:
        try:
            living.bump()
            acted = True
        except Exception as exc:                     # noqa: BLE001 — 鼓起失败不拖累表情
            _diag_side("living", exc)
    if allow_face and face is not None:
        try:
            mood, dur = expression_for(dec, snap, rng, moods, current_mood)
            if dec.kind == BEHAVIOR_IDLE_VARIATION and not mood:
                mood, dur = pick_idle_mood(face, rng), IDLE_FACE_S
            if mood:
                face.flash(mood, dur)
                acted = True
        except Exception as exc:                     # noqa: BLE001 — 表情失败不影响岛体
            _diag_side("face", exc)
    return acted


# A1 元气可爱型初始倾向（life-expression.md §4.2）：中等主动性——有明显自主
# 表达，也有足够安静时段。人格影响倾向与概率，不直接指定情绪或表情；内核
# 默认（全 0.5）保持不动，宿主构造处覆盖，后续校准只改这里。
A1_PERSONALITY = Personality(sociability=0.75, curiosity=0.80,
                             calmness=0.45, playfulness=0.70)


class LifeHost(QtCore.QObject):
    """LifeCore 的生产宿主：接 ctx 信号 → 喂内核 → 决策演到形象与岛体。

    生命周期：wire(ctx) 接线 → reload() 按配置起停 → close() 摘线退出。
    收起态形象（face）与主页形象（home_face）都要演——现有 on_notified
    就是两个 PetFace 一起 react 的先例；celebrate 的 living.bump 只在
    第一次调用发生（home_face 那遍不传 living，不会双鼓）。

    所有槽都在主线程执行（跨线程信号由 Qt 排队投递到宿主所在线程），
    RecentGate 因此不加锁。诊断走 crash.note / crash.warn：内核自身零
    floatisle 依赖只做静默计数（kernel.ignored_errors），这里限频落盘。
    """

    def __init__(self, living=None, face=None, home_face=None, island=None,
                 clock=time.monotonic, seed=None, personality=None,
                 skits: SkitDirector | None = None, parent=None):
        super().__init__(parent)
        self._living = living
        self._face = face
        self._home_face = home_face
        self._island = island
        self._clock = clock
        # A1 人格（G2.2 T4）：不传参时用 A1 初始倾向；显式传 Personality() 可回到中性
        self._core = LifeCore(clock=clock, seed=seed,
                              personality=personality if personality is not None
                              else A1_PERSONALITY)
        self._rng = random.Random(seed)      # 表情抽选随机源（与内核同种子 ⇒ 全链可复现）
        # 小剧场排期口（Pet Life 2.0）：默认与表情抽选共用同一随机源 ⇒ 同种子重放一致
        self._director = skits if skits is not None else SkitDirector(rng=self._rng, clock=clock)
        self._joy_reason = None              # G4 R3 摘要事件 id：对应决策到达时升级成 joy 小剧场
        self._gate = RecentGate()
        self._rhythm = AgentRhythm()
        self._seq = 0
        self._track_key: tuple[str, str] | None = None   # 上一首在播曲目
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(int(TICK_S * 1000))
        self._timer.timeout.connect(self._tick)
        self._errors_seen = 0
        self._last_note_at = 0.0
        self._wired: list = []               # (signal, slot)，unwire 时摘除

    # -------------------------------------------------- 配置
    def enabled(self) -> bool:
        node = cfg.get("island.living")
        life = node.get("life") if isinstance(node, dict) else None
        return bool(life.get("enabled", False)) if isinstance(life, dict) else False

    def agent_influence(self) -> bool:
        """G4 R5 独立开关：Agent 事实喂不喂内核。键缺失（旧配置）默认开。"""
        node = cfg.get("island.living")
        life = node.get("life") if isinstance(node, dict) else None
        val = life.get("agent_influence", True) if isinstance(life, dict) else True
        return bool(val)

    def agent_strength(self) -> float:
        """G4 完成门「开关和强度」的强度档（0~1，键缺失/非法回 1.0 默认观感）。
        每次喂事件现读：设置页拖完滑杆下一个事件立即生效，不用 reload。"""
        node = cfg.get("island.living")
        life = node.get("life") if isinstance(node, dict) else None
        try:
            v = float(life.get("agent_strength", 1.0)) if isinstance(life, dict) else 1.0
        except (TypeError, ValueError):
            return 1.0
        return max(0.0, min(1.0, v))

    def reload(self):
        """设置页改完开关调：开就确保在跑；关就停表并清全部旧账——内核复位
        （情绪 / 冷却 / 自主计时归零）、合并窗与曲目身份丢弃（规范 §8「关闭
        生命功能」）。重开时是干净的新生，不带走关前的情绪与节流状态。"""
        if self.enabled():
            if not self._timer.isActive():
                self._timer.start()
            return
        self._timer.stop()
        self._core.reset()
        self._gate = RecentGate()
        self._rhythm.reset()
        self._director.reset()
        self._joy_reason = None
        self._track_key = None
        self._errors_seen = self._core.ignored_errors   # 同步诊断基线，防旧账误报

    def start(self):
        self.reload()

    def stop(self):
        self._timer.stop()

    def close(self):
        self.stop()
        self.unwire()

    # -------------------------------------------------- 接线
    def wire(self, ctx):
        """把 ctx 上的服务信号接到槽上。靠近事件由 T4 把 pet.on_near 指过来。"""
        self.unwire()
        pairs = (
            (ctx.notify.notified, self.on_notify),
            (ctx.mailcheck.new_mail, self.on_mail),
            (ctx.stocks.alert, self.on_stock_alert),
            (ctx.media.changed, self.on_media),
            (ctx.agent_watch.event, self.on_agent),
            (ctx.absorb.done, self.on_absorb),
        )
        for sig, slot in pairs:
            sig.connect(slot)
            self._wired.append((sig, slot))
        living = getattr(ctx.island, "living", None) if ctx.island is not None else None
        if living is not None:
            living.context_changed.connect(self.on_context)
            self._wired.append((living.context_changed, self.on_context))

    def unwire(self):
        for sig, slot in self._wired:
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._wired.clear()

    # -------------------------------------------------- 事件槽（全部先过开关与合并窗）
    def on_notify(self, payload: dict):
        payload = payload or {}
        if not self.enabled() or payload.get("silent"):
            return                          # silent 是去重替换，不是新事实
        if str(payload.get("kind") or "") == "mail":
            return                          # 邮件只走 mailcheck 一条路（见模块 docstring）
        self._feed_gate(_skey("notify", payload.get("app")), GATE_NOTIFY_S,
                        evt_notify(payload, self._next_id(), self._now()))

    def on_mail(self, payload: dict):
        payload = payload or {}
        if not self.enabled():
            return
        self._feed_gate(_skey("mail", payload.get("user")), GATE_MAIL_S,
                        evt_mail(payload, self._next_id(), self._now()))

    def on_stock_alert(self, payload: dict):
        payload = payload or {}
        if not self.enabled():
            return
        self._feed_gate(_skey("stock", payload.get("code")), GATE_STOCK_S,
                        evt_stock_alert(payload, self._next_id(), self._now()))

    def on_media(self, payload: dict):
        payload = payload or {}
        if not self.enabled():
            return
        key = media_key(payload)
        evt = evt_media_track(self._track_key, payload, self._next_id(), self._now())
        if key is not None:
            self._track_key = key   # 暂停（无 title）不清曲目身份：恢复同曲不算切歌
        if evt is not None:
            self._feed_gate("media", GATE_MEDIA_S, evt)

    def on_agent(self, kind: str, payload: dict):
        payload = payload or {}
        if not self.enabled():
            return
        if not self.agent_influence():
            # G4 R5：只关 Agent 影响——清空节奏账（重开是干净的一波），守望
            # 气泡与收起态计数在 app/watch 层，不经过这里，照常工作。
            self._rhythm.reset()
            return
        strength = self.agent_strength()
        if strength <= 0.0:
            self._rhythm.reset()            # 强度归零同安静：不攒无意义的账
            return
        session = str(payload.get("session") or "").strip()
        # G4 R3：轮次节奏聚合先记账——第 3 轮（里程碑轮）要把自己「这轮的决策」
        # 升级成 joy 小剧场（Pet Life 2.0），必须在喂原始事件之前知道是不是里程碑。
        evt = evt_agent(kind, payload, self._next_id(), self._now(), strength=strength)
        summary = self._rhythm.observe(kind, str(payload.get("provider") or "").strip(),
                                       self._now(), session=session)
        if summary is not None:
            # 里程碑轮：原始事件对应的决策到达 _act 时升级成「突然开心」；
            # 排期口没放行就照旧演好奇系 flash，原表现不回退。
            self._joy_reason = evt.event_id
        # 合并键带会话（G2.1 语义键原则：同一会话 10s 内的重复是噪声，不同
        # 会话各自是事实）；节奏账同样按会话分（见 AgentRhythm.observe）。
        self._feed_gate(_skey("agent", f"{kind}:{payload.get('provider') or '?'}:{session or '?'}"),
                        GATE_AGENT_S, evt)
        if summary is not None:
            if self._joy_reason is not None:
                # 里程碑原始事件被合并窗吞了（3 轮凑得很快）：没有决策能到 _act，
                # 直接尝试开场；脸上正有 flash 时 _try_skit 自己会让位。
                self._joy_reason = None
                self._try_skit(SKIT_JOY, SKIT_PROB_JOY_AGENT)
            # 摘要不是逐条轮次的放大重播——一波至多一条，强度反映「持续工作」
            # 这一事实本身（孤立的 turn_done 仍保持保守默认）。摘要事件照旧喂
            # 内核（G4 管道零变化）；它的决策几乎总被原始轮的冷却压住（同一
            # 瞬间），表露交给上面的 joy 小剧场。
            prov, turns_n, span_min = summary
            self._feed(_evt(self._next_id(), SOURCE_AGENT, KIND_AGENT_ACTIVITY,
                            self._now(), intensity=round(0.7 * strength, 3),
                            confidence=0.6,
                            context=_pairs(_pair("provider", prov),
                                           _pair("session", session),
                                           _pair("turns", str(turns_n)),
                                           _pair("span_min", f"{span_min:.0f}")),
                            expires_at=self._now() + AGENT_EVENT_TTL_S))

    def on_absorb(self, _kind: str, ok: bool):
        if not self.enabled() or not ok:
            return                          # 失败不喂（收窄备案，见模块 docstring）
        self._feed_gate(_skey("absorb", _kind), GATE_ABSORB_S,
                        evt_absorb_ok(self._next_id(), self._now()))

    def on_near(self):
        if not self.enabled():
            return
        self._feed_gate("near", GATE_NEAR_S, evt_near(self._next_id(), self._now()))

    def on_poke(self):
        """G5 T2 点击回应：两张脸的 poke 回调都汇到这，合并窗防连点刷屏。"""
        if not self.enabled():
            return
        self._feed_gate("poke", GATE_POKE_S, evt_poke(self._next_id(), self._now()))

    def on_context(self, kind_str: str):
        if not self.enabled():
            return
        self._feed_gate("context", GATE_CONTEXT_S,
                        evt_context(kind_str, self._next_id(), self._now()))

    # -------------------------------------------------- 内部管道
    def _now(self) -> float:
        return self._clock()

    def _next_id(self) -> str:
        self._seq += 1
        return f"life{self._seq}"

    def _feed_gate(self, key: str, window_s: float, evt):
        if evt is None:
            return
        if not self._gate.allow(key, self._now(), window_s):
            return
        self._feed(evt)

    def _feed(self, evt: LifeEvent):
        try:
            decs = self._core.on_event(evt)
        except Exception:                            # noqa: BLE001 — on_event 承诺不抛，只兜底
            crash.warn(f"LifeHost 喂事件异常：{getattr(evt, 'event_id', '?')}")
            return
        for dec in decs:
            self._act(dec)
        self._note_errors()

    def _tick(self):
        """30s 一问「该不该来个自主行为」。真决策节奏由内核自己的门控制
        （按类节奏窗 + 同类冷却 + 人格概率门 + 用户抢占，G2.2 T2）。"""
        if not self.enabled():
            return
        try:
            decs = self._core.due_behaviors()
        except Exception:                            # noqa: BLE001
            crash.warn("LifeHost 自主行为询问异常")
            decs = []
        for dec in decs:
            self._act(dec)
        self._night_check()
        self._note_errors()

    def _night_check(self):
        """深夜「困困了」加场（Pet Life 2.0）：深夜时段 + 独立冷却窗 + 低概率。
        与内核自主 rest 共用同名冷却账，谁先到谁演，互不叠加。"""
        if _night_hour() not in NIGHT_HOURS:
            return
        if not self._director.night_gap_ok():
            return
        if self._try_skit(SKIT_SLEEPY, NIGHT_PROB_S):
            self._director.stamp_night()

    def _try_skit_for(self, dec: BehaviorDecision) -> bool:
        """决策 → 小剧场的分派（Pet Life 2.0）：G4 R3 摘要决策升级成 joy；
        自主类（PRIORITY_IDLE）按映射表升级。其余（事件驱动的高优先级决策）
        一律 False，照旧走 flash。"""
        if dec.reason_event_id and dec.reason_event_id == self._joy_reason:
            self._joy_reason = None
            return self._try_skit(SKIT_JOY, SKIT_PROB_JOY_AGENT)
        hit = AUTONOMOUS_SKITS.get(dec.kind)
        if hit is None or dec.priority != PRIORITY_IDLE:
            return False
        name, prob = hit
        return self._try_skit(name, prob)

    def _try_skit(self, name: str, prob: float) -> bool:
        """真正开一场：脸的当前状态 → 排期口 → 两张脸 → 借收起态视图。

        任何一关不过都安静返回 False（调用方落回原 flash 路径）；收起态形象
        不支持小剧场（测试替身 / 旧岛）时整体跳过，原表现零变化。"""
        face = self._face
        start = getattr(face, "start_skit", None)
        if not callable(start):
            return False
        # 脸上有更高优先级表现正在演（flash / surprise / 光标在旁）就不开场
        if getattr(face, "flash_mood", ""):
            return False
        if time.monotonic() < getattr(face, "surprise_until", 0.0):
            return False
        if getattr(face, "_near", False):
            return False
        if getattr(self._island, "_fs_hidden", False):
            return False                      # 岛整个隐藏：不白开（冻结会自愈，但别记账）
        if not self._director.want(name, prob):
            return False
        if not start(name, rng=self._rng):
            return False
        total_fn = getattr(face, "skit_total", None)
        total = float(total_fn()) if callable(total_fn) else 0.0
        self._director.book(name, total)
        home_start = getattr(self._home_face, "start_skit", None)
        if callable(home_start):
            try:
                home_start(name, rng=self._rng)
            except Exception:                     # noqa: BLE001 — 主页脸坏了不拖收起态
                crash.warn("主页形象小剧场开场异常")
        self._peek(total + PEEK_TAIL_S)
        return True

    def _act(self, dec: BehaviorDecision):
        """把决策演到两处形象；细边（全屏压条）时只保留 celebrate 的鼓起。

        G2.2 T1：每次决策拍一次内核快照，两张脸共用同一情绪背景（同一件事
        不该在两处演成两种心情）；快照失败回退 G2 固定映射，不拖表现。
        Pet Life 2.0：自主决策与 Agent 摘要在 flash 之前先问小剧场排期口，
        命中就整场演出（更长、有随机节奏）；没命中一律落回本路径，原表现
        零变化。"""
        allow = True
        if self._living is not None:
            try:
                allow = not self._living.wants_strip()
            except Exception:                        # noqa: BLE001
                allow = True
        if allow and self._try_skit_for(dec):
            return
        try:
            snap = self._core.snapshot()
        except Exception:                            # noqa: BLE001 — 快照失败不拖表现
            snap = None
        acted = apply_decision(dec, face=self._face, living=self._living,
                               allow_face=allow, rng=self._rng, snap=snap,
                               moods=_face_moods(self._face),
                               current_mood=_face_current(self._face))
        if allow and self._home_face is not None:
            apply_decision(dec, face=self._home_face, allow_face=True,
                           rng=self._rng, snap=snap,
                           moods=_face_moods(self._home_face),
                           current_mood=_face_current(self._home_face))
                       # 不传 living：celebrate 不双鼓
        if allow and acted:
            self._peek(flash_duration(dec) + PEEK_TAIL_S)

    def _peek(self, dur: float):
        """表情时刻：收起态正在显示播放条 / 时钟时，临时借形象视图把表情演在
        明处（CompactView.peek_pet 自带到期回视图）。展开态由主页形象直接看，
        不用借；compact 缺席（测试替身 / 旧岛）就当没这回事。"""
        island = self._island
        compact = getattr(island, "compact", None) if island is not None else None
        if compact is None or getattr(island, "expanded", False):
            return
        peek = getattr(compact, "peek_pet", None)
        if peek is not None:
            try:
                peek(dur)
            except Exception:                        # noqa: BLE001
                pass

    def _note_errors(self):
        """内核丢弃事件是静默计数，这里限频落盘（kernel docstring 的宿主义务）。"""
        total = self._core.ignored_errors
        if total <= self._errors_seen:
            return
        now = self._now()
        if now - self._last_note_at >= NOTE_GAP_S:
            crash.note(f"LifeCore 丢弃 {total - self._errors_seen} 个事件（累计 {total}）")
            self._errors_seen = total
            self._last_note_at = now
