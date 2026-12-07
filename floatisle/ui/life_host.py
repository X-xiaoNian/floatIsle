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

本提交（T1）只含事件转换纯函数与 RecentGate；T2 表现适配器、T3 LifeHost
外壳随后在同文件补全。
"""
from __future__ import annotations

import random

from ..core.life.model import (BEHAVIOR_ACKNOWLEDGE, BEHAVIOR_CELEBRATE,
                                BEHAVIOR_COMFORT, BEHAVIOR_CURIOUS,
                                BEHAVIOR_IDLE_VARIATION, BEHAVIOR_REST, SOURCE_AGENT,
                                SOURCE_ENVIRONMENT, SOURCE_MEDIA, SOURCE_SYSTEM,
                                SOURCE_USER, BehaviorDecision, LifeEvent)

# ------------------------------------------------ 事件类型（稳定命名，"来源.名词"，规范 §3.1）
KIND_NOTIFY = "notify.arrived"          # 系统通知到达
KIND_MAIL = "mail.arrived"              # 新邮件
KIND_STOCK_ALERT = "stock.alert"        # 股票涨跌 / 阈值告警
KIND_MEDIA_TRACK = "media.track_changed"  # 切歌（同曲重复不算）
KIND_AGENT_TURN = "agent.turn_done"     # Agent 会话说完一轮
KIND_AGENT_ERROR = "agent.error"        # Agent 会话 / Provider 出错
KIND_ABSORB_OK = "absorb.success"       # 吞噬成功
KIND_NEAR = "interaction.near"          # 光标靠近形象
KIND_CONTEXT = "context.changed"        # 前台应用分类变化（只作上下文）

# ------------------------------------------------ 合并窗（秒）：窗口内同类重复直接吞掉
GATE_NOTIFY_S = 8.0     # 通知：连弹多条只喂一条
GATE_MAIL_S = 8.0       # 邮件：同账号连报只喂一条
GATE_MEDIA_S = 30.0     # 切歌：30s 内连切只认第一首
GATE_NEAR_S = 60.0      # 靠近：60s 内反复凑近不重复报
GATE_CONTEXT_S = 10.0   # 前台切换：alt-tab 抖动去重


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
         context=None) -> LifeEvent:
    """统一构造：now 即发生时刻（适配层实时转换，不做时钟换算）。"""
    return LifeEvent(event_id=event_id, source=source, kind=kind, occurred_at=now,
                     intensity=intensity, confidence=confidence, context=context)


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


def evt_agent(kind: str, payload: dict, event_id: str, now: float) -> LifeEvent | None:
    """Agent 守望事件（watch.event 的 kind payload）。未知 kind 返回 None。

    Agent 事实默认低权重、低可信（规范 §6）——强度与可信度都留空，让内核
    按保守口径处理，不因为会话跑完就表现兴奋。
    """
    if kind == "turn_done":
        agent_kind = KIND_AGENT_TURN
    elif kind == "error":
        agent_kind = KIND_AGENT_ERROR
    else:
        return None
    return _evt(event_id, SOURCE_AGENT, agent_kind, now,
                context=_pairs(_pair("provider", payload.get("provider"))))


def evt_absorb_ok(event_id: str, now: float) -> LifeEvent:
    """吞噬成功（absorb.done 信号 ok=True 时）。用户直接操作：高强度高可信。"""
    return _evt(event_id, SOURCE_USER, KIND_ABSORB_OK, now,
                intensity=1.0, confidence=1.0)


def evt_near(event_id: str, now: float) -> LifeEvent:
    """光标靠近形象。靠近本身没有可信强度，留空按保守口径。"""
    return _evt(event_id, SOURCE_USER, KIND_NEAR, now)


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


# ------------------------------------------------ 行为 → 表现（规范 §7；本提交 T2）
# 映射表只挑现有表情池里的稳态表情；yawn 在 REST_MOODS 白名单里，flash() 认。
# Living 侧只保留 celebrate→bump 一条映射（规范 §7.2：不把行为都映射成窗口变形）。
BEHAVIOR_FACES = {
    BEHAVIOR_ACKNOWLEDGE: ("wink", 1.2),      # 轻量回应：眨个眼
    BEHAVIOR_CURIOUS: ("curious", 1.6),       # 表达关注：探头看
    BEHAVIOR_CELEBRATE: ("excited", 1.4),     # 短暂积极：兴奋（另附鼓起）
    BEHAVIOR_COMFORT: ("content", 1.8),       # 柔和安抚：满足
    BEHAVIOR_REST: ("yawn", 2.0),             # 安静倾向：打哈欠
}
IDLE_FACE_S = 1.5         # 待机小变化的表情时长


def pick_idle_mood(face, rng: random.Random | None = None) -> str:
    """待机小变化：从常规池随机挑一个与当前不同的；池空回退 wink。

    rng 可注入（LifeHost 传自己的随机源）；face 只要长得像 PetFace
    （有 MOODS / flash_mood / mood 属性），测试用替身即可。
    """
    r = rng if rng is not None else random
    current = str(getattr(face, "flash_mood", "") or getattr(face, "mood", "") or "")
    pool = [m for m in getattr(face, "MOODS", ()) if m != current]
    return r.choice(pool) if pool else "wink"


def apply_decision(dec: BehaviorDecision, face=None, living=None,
                   allow_face: bool = True, rng: random.Random | None = None) -> bool:
    """把一个决策演出来，返回是否真的动了表现。

    拒绝与隔离（规范 §7.3 / §8）：
    - `allow_face=False`（细边 / 收起不可见）时跳过表情，celebrate 仍可鼓起
      （岛体动画不依赖形象可见）；
    - face / living 抛异常只让本次决策落空，不外抛——单适配器失效不影响内核。
    """
    try:
        acted = False
        if dec.kind == BEHAVIOR_CELEBRATE and living is not None:
            living.bump()
            acted = True
        if allow_face and face is not None:
            if dec.kind == BEHAVIOR_IDLE_VARIATION:
                face.flash(pick_idle_mood(face, rng), IDLE_FACE_S)
                acted = True
            else:
                mapping = BEHAVIOR_FACES.get(dec.kind)
                if mapping is not None:
                    face.flash(mapping[0], mapping[1])
                    acted = True
        return acted
    except Exception:                               # noqa: BLE001
        return False
