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
行为→表现映射（BEHAVIOR_FACES / pick_idle_mood / apply_decision）→
宿主外壳 LifeHost（接信号、喂内核、30s 问一次自主行为、把决策演出来）。
"""
from __future__ import annotations

import random
import time

from PySide6 import QtCore

from ..core import crash
from ..core.config import cfg
from ..core.life.kernel import LifeCore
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

# ------------------------------------------------ 合并窗（秒）与语义合并键
# 键 = 类别 + 语义主体（_skey）：同一个体的重复是噪声，不同个体是各自的事实。
GATE_NOTIFY_S = 8.0     # 通知：同一应用连弹多条只喂一条（notify:微信 / notify:飞书 互不吞）
GATE_MAIL_S = 8.0       # 邮件：同一账号连报只喂一条（mail:账号）
GATE_STOCK_S = 8.0      # 股票告警：同一只 8s 内多条只喂一条（stock:代码；多只同时触发各喂）
GATE_MEDIA_S = 30.0     # 切歌：30s 内连切只认第一首（类别级：连切本身就是噪声）
GATE_NEAR_S = 60.0      # 靠近：60s 内反复凑近不重复报（类别级）
GATE_CONTEXT_S = 10.0   # 前台切换：alt-tab 抖动去重（类别级）
GATE_AGENT_S = 10.0     # Agent：同一提供方同一事实连发只喂一条（agent:类型:提供方）
GATE_ABSORB_S = 8.0     # 吞噬：同类内容连续吸入只认第一次（absorb:类型）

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
PEEK_TAIL_S = 1.0         # 表情时刻：闪完后再多留一会儿形象视图，别一闪而过


def flash_duration(dec: BehaviorDecision) -> float:
    """决策对应的表情时长（表情时刻借视图要借多久就看它）。"""
    if dec.kind == BEHAVIOR_IDLE_VARIATION:
        return IDLE_FACE_S
    return BEHAVIOR_FACES.get(dec.kind, ("", IDLE_FACE_S))[1]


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
    - living 与 face 各自独立 try：任一适配器抛异常只让「自己这一半」落空，
      另一半照常执行——单适配器失效不影响另一适配器（规范 §8）。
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
            if dec.kind == BEHAVIOR_IDLE_VARIATION:
                face.flash(pick_idle_mood(face, rng), IDLE_FACE_S)
                acted = True
            else:
                mapping = BEHAVIOR_FACES.get(dec.kind)
                if mapping is not None:
                    face.flash(mapping[0], mapping[1])
                    acted = True
        except Exception as exc:                     # noqa: BLE001 — 表情失败不影响岛体
            _diag_side("face", exc)
    return acted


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
                 clock=time.monotonic, seed=None, parent=None):
        super().__init__(parent)
        self._living = living
        self._face = face
        self._home_face = home_face
        self._island = island
        self._clock = clock
        self._core = LifeCore(clock=clock, seed=seed)
        self._rng = random.Random()          # 只挑待机表情，不进内核决策路径
        self._gate = RecentGate()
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
        self._feed_gate(_skey("agent", f"{kind}:{payload.get('provider') or '?'}"),
                        GATE_AGENT_S,
                        evt_agent(kind, payload, self._next_id(), self._now()))

    def on_absorb(self, _kind: str, ok: bool):
        if not self.enabled() or not ok:
            return                          # 失败不喂（收窄备案，见模块 docstring）
        self._feed_gate(_skey("absorb", _kind), GATE_ABSORB_S,
                        evt_absorb_ok(self._next_id(), self._now()))

    def on_near(self):
        if not self.enabled():
            return
        self._feed_gate("near", GATE_NEAR_S, evt_near(self._next_id(), self._now()))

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
        """30s 一问「该不该来个自主行为」。真决策节奏由内核自己的门控制。"""
        if not self.enabled():
            return
        try:
            decs = self._core.due_behaviors()
        except Exception:                            # noqa: BLE001
            crash.warn("LifeHost 自主行为询问异常")
            decs = []
        for dec in decs:
            self._act(dec)
        self._note_errors()

    def _act(self, dec: BehaviorDecision):
        """把决策演到两处形象；细边（全屏压条）时只保留 celebrate 的鼓起。"""
        allow = True
        if self._living is not None:
            try:
                allow = not self._living.wants_strip()
            except Exception:                        # noqa: BLE001
                allow = True
        acted = apply_decision(dec, face=self._face, living=self._living,
                               allow_face=allow, rng=self._rng)
        if allow and self._home_face is not None:
            apply_decision(dec, face=self._home_face, allow_face=True,
                           rng=self._rng)            # 不传 living：celebrate 不双鼓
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
