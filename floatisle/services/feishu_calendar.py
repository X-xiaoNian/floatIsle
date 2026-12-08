# -*- coding: utf-8 -*-
"""飞书日历条：只读主日历，把「下一场会议」摊在收起态时钟视图上。

对外暴露 `FeishuCalendar`。令牌完全复用 `FeishuService`（OAuth、续期、
`data/feishu_token.json` 都归它管），这里只调 `ensure_token()`，不碰授权流程。
日历需要额外的只读 scope（`feishu.CALENDAR_SCENES`，开了 `feishu.calendar.enabled`
才追加进授权 URL），**加过 scope 后必须重新授权一次**——refresh_token 是按旧
scope 签发的，拿不到日历数据；权限错误单独映射成 need_auth（消息通道不受影响）。

每 interval_s（默认 300 s，下限 60）一轮：

    ensure_token()
    → GET /calendar/v4/calendars/primary           取主日历（calendar_id 直接在 data 上）
    → GET /calendar/v4/calendars/:id/events        时间窗 [now, now + 24h]，参数是 Unix 秒
    → 选「现在还没结束的最早一场」→ updated 信号

事件只取 summary 与起止时间（隐私最小化，与消息通道「只投正文摘要」同一口径）；
全天事件（start_time 只有 date，没有「倒计时」语义）与已取消 / 已删除的跳过。
API 路径已经无 scope 令牌实测（2026-12-07）：命名空间 `/calendar/v4/`，主日历走
`/calendars/primary`；权限缺失返回 JSON 99991679（映射 need_auth，消息通道不受影响）。
事件对象的字段形态已按真账号响应核实（2026-12-07）：`start_time`/`end_time` 是
`{timestamp: "Unix 秒", timezone}`（与公开文档写的 `{datetime}` 不一致，以实测为准），
只有 `summary` 与起止时间（隐私最小化，与消息通道「只投正文摘要」同一口径）；
全天事件（date 形态，不是「倒计时」语义）与已取消 / 已删除的跳过；意外形态丢弃该条
并记 crash.warn，不整轮失败。`scratch/probe_feishu_calendar.py` 可随时复验。
"""
from __future__ import annotations

import time

import httpx
from PySide6 import QtCore

from floatisle.core import crash
from floatisle.core.bg import run_bg
from floatisle.core.config import cfg
from .feishu import API, STATE_ERROR, STATE_NEED_AUTH, STATE_OFF, STATE_OK

# 路径与形态经 2026-12-07 真账号实测（探针 scratch/probe_feishu_calendar.py）：
# 命名空间 /calendar/v4/；主日历端点 /calendars/primary 的 calendar_id **直接挂在 data 上**
# （不是 items[0] 也不是 calendar 包裹）；events 的 start_time / end_time 要 Unix 秒字符串，
# 传 ISO 串报 190014 invalid request parameters。
CAL4 = f"{API}/calendar/v4"
EVENTS_WINDOW_S = 86400        # 一轮最多往前看 24 小时
PAGE_MAX = 3                   # 事件翻页上限（50 条/页，个人日历足够）
REMIND_CHECK_S = 5.0           # 会前提醒的检查粒度

_PERMISSION_CODES = (403, 99991679)
_PERMISSION_HINTS = ("权限", "unauthorized", "forbidden", "denied", "scope", "permission")


def _primary_id(data) -> str:
    """/calendars/primary 响应里的主日历 id。实测（2026-12-07）calendar_id 直接在 data 上。"""
    if not isinstance(data, dict):
        return ""
    return str(data.get("calendar_id") or "")


def _epoch(raw) -> float | None:
    """事件的 timestamp 字段（Unix 秒字符串）→ float；非法一律 None。"""
    try:
        v = float(str(raw))
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _parse_event(ev) -> dict | None:
    """开放平台事件 → {"id", "title", "start", "end"}；不认识的形态一律丢弃。

    真实形态（2026-12-07 探针实测，与公开文档不一致——文档写 {datetime: ISO 串}，
    真实响应是 {timestamp: "Unix 秒", timezone}）：status="confirmed"、
    start_time/end_time 为 {timestamp, timezone}；全天事件按文档是 {date} 形态
    （有 date 即跳过，真实样本还没见过）。timestamp 已是绝对时刻，timezone 不参与换算。
    """
    if not isinstance(ev, dict) or ev.get("is_deleted"):
        return None
    if str(ev.get("status") or "confirmed") != "confirmed":
        return None
    st, et = ev.get("start_time") or {}, ev.get("end_time") or {}
    if not isinstance(st, dict) or not isinstance(et, dict):
        return None
    if st.get("date"):         # 全天事件不是「倒计时」语义
        return None
    start = _epoch(st.get("timestamp"))
    end = _epoch(et.get("timestamp"))
    if not start or not end or end <= start:
        crash.warn(f"飞书日历：丢弃形态异常的事件 {ev.get('event_id')!r}")
        return None
    return {"id": str(ev.get("event_id") or ""),
            "title": str(ev.get("summary") or "").strip() or "（无标题）",
            "start": start, "end": end}


def pick_next(events: list[dict], now: float) -> dict | None:
    """还没结束的最早一场。排序键用开始时间，同开始时间先结束的在前。"""
    alive = [e for e in events if e.get("end", 0) > now]
    if not alive:
        return None
    alive.sort(key=lambda e: (e.get("start", 0), e.get("end", 0)))
    return alive[0]


class CalendarError(RuntimeError):
    """飞书返回 code != 0。`permission` 标记是否像权限问题（映射 need_auth）。"""

    def __init__(self, code, msg: str):
        text = f"{msg} (code={code})"
        low = text.lower()
        self.permission = code in _PERMISSION_CODES or any(h in low for h in _PERMISSION_HINTS)
        super().__init__(text)


class FeishuCalendar(QtCore.QObject):
    """日历轮询 + 会前提醒。展示全部交给收起态（compact.next_event）。"""

    updated = QtCore.Signal(dict)     # 下一场会议 dict（无会议时空 dict）
    remind = QtCore.Signal(dict)      # 进入会前 ahead_min 窗口，每个事件只发一次
    state_changed = QtCore.Signal(str, str)

    def __init__(self, feishu, parent=None, now_fn=time.time):
        super().__init__(parent)
        self.feishu = feishu
        self.state = STATE_OFF
        self.note = ""
        self.next_event: dict | None = None
        self._reminded_id = ""
        self._busy = False
        self._running = False
        self._now = now_fn
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self.tick)
        self._remind_timer = QtCore.QTimer(self)
        self._remind_timer.setInterval(int(REMIND_CHECK_S * 1000))
        self._remind_timer.timeout.connect(self._check_remind)
        self._client: httpx.Client | None = None

    # -------------------------------------------------- 生命周期
    def start(self):
        self._running = True
        self.reload()

    def stop(self):
        self._running = False
        self._timer.stop()
        self._remind_timer.stop()
        self._publish(None)            # 胶囊上的会议条一并收掉，不留过期数据
        c, self._client = self._client, None
        if c is not None:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass

    def _http(self) -> httpx.Client:
        """共享长连接客户端（G6 T2：原先每请求新建，SSL 证书每次重载 ~0.16s）。

        _fetch 由 `self._busy` 单飞，不并发，惰性创建无需加锁。stop() 关闭。
        """
        if self._client is None:
            self._client = httpx.Client(timeout=20.0, follow_redirects=True)
        return self._client

    def rearm(self):
        """设置改完调：按开关与令牌现状重排。"""
        if self._running:
            self.reload()
        else:
            self._apply_off()

    # -------------------------------------------------- 配置
    def _cfg(self) -> dict:
        node = cfg.get("feishu.calendar")
        return node if isinstance(node, dict) else {}

    def _ahead_s(self) -> float:
        try:
            ahead = float(self._cfg().get("ahead_min", 5))
        except (TypeError, ValueError):
            ahead = 5.0
        return max(0.0, ahead) * 60.0

    # -------------------------------------------------- 轮询
    def reload(self):
        if not self._running or not self._cfg().get("enabled", False):
            self._apply_off()
            return
        try:
            interval = float(self._cfg().get("interval_s", 300))
        except (TypeError, ValueError):
            interval = 300.0
        interval = max(60.0, interval)
        self._timer.setInterval(int(interval * 1000))
        if not self._timer.isActive():
            self._timer.start()
        if not self._remind_timer.isActive():
            self._remind_timer.start()
        self.tick()

    def _apply_off(self):
        self._timer.stop()
        self._remind_timer.stop()
        self._busy = False
        self._set_state(STATE_OFF, "日历未启用")
        self._publish(None)

    def tick(self):
        if not self._running:
            return
        if not self._cfg().get("enabled", False):
            self._apply_off()
            return
        if not self.feishu.has_token():
            self._set_state(STATE_NEED_AUTH, "先完成飞书授权，日历才有令牌")
            return
        if self._busy:
            return
        self._busy = True
        run_bg(self._fetch, on_done=self._on_fetch, on_error=self._on_error)

    def _fetch(self) -> dict:
        """后台线程：两跳 API（主日历 → 拉事件窗）。"""
        token = self.feishu.ensure_token()
        h = {"Authorization": f"Bearer {token}"}
        now = self._now()
        c = self._http()
        r = c.get(f"{CAL4}/calendars/primary", headers=h)
        d = r.json()
        if d.get("code") != 0:
            raise CalendarError(d.get("code"), d.get("msg") or "查主日历失败")
        data = d.get("data") or {}
        primary = _primary_id(data)
        if not primary:
            crash.warn(f"飞书日历：主日历响应里没有 calendar_id，data 键：{sorted(data)}")
            return {"events": [], "until": now}

        events: list[dict] = []
        page_token = ""
        for _ in range(PAGE_MAX):
            # events 的时间窗是 Unix 秒字符串（实测传 ISO 串报 190014）
            params = {"start_time": str(int(now)), "end_time": str(int(now + EVENTS_WINDOW_S)),
                      "page_size": 50}
            if page_token:
                params["page_token"] = page_token
            r = c.get(f"{CAL4}/calendars/{primary}/events", headers=h, params=params)
            d = r.json()
            if d.get("code") != 0:
                raise CalendarError(d.get("code"), d.get("msg") or "拉事件失败")
            data = d.get("data") or {}
            page_token = str(data.get("page_token") or "")
            for ev in data.get("items") or []:
                e = _parse_event(ev)
                if e:
                    events.append(e)
            if not page_token:
                break
        return {"events": events, "until": now}

    def _on_fetch(self, res: dict):
        self._busy = False
        if not self._running:
            return
        now = float(res.get("until") or self._now())
        nxt = pick_next(res.get("events") or [], now)
        brief = self._brief(nxt)
        self._set_state(STATE_OK, f"已连接 · {brief}" if brief else "已连接 · 24 小时内没有会议")
        self._publish(nxt)

    def _on_error(self, e: Exception):
        self._busy = False
        if isinstance(e, CalendarError) and e.permission:
            self._set_state(STATE_NEED_AUTH, "日历需要重新授权（scope 变了）")
            return
        if isinstance(e, PermissionError):
            # refresh_token 失效：让 feishu 主服务的状态条引导重新授权
            self._set_state(STATE_NEED_AUTH, f"{e}，去设置页重新授权")
            return
        crash.warn(f"飞书日历轮询失败：{e}")
        self._set_state(STATE_ERROR, str(e)[:120])

    # -------------------------------------------------- 会前提醒
    def _check_remind(self):
        ev = self.next_event
        if not ev:
            return
        ahead = self._ahead_s()
        if ahead <= 0:
            return                     # 0 = 只在时钟视图显示，不提醒
        eid = ev.get("id") or ""
        if not eid or eid == self._reminded_id:
            return
        now = self._now()
        if ev["start"] - now <= ahead and now < ev["end"]:
            self._reminded_id = eid
            self.remind.emit(ev)

    # -------------------------------------------------- 内部
    @staticmethod
    def _brief(ev: dict | None) -> str:
        if not ev:
            return ""
        return f"{time.strftime('%H:%M', time.localtime(ev['start']))} {ev['title']}"

    def _publish(self, ev: dict | None):
        pub = dict(ev) if ev else None
        self.next_event = pub
        self.updated.emit(pub or {})

    def _set_state(self, state: str, note: str):
        self.state = state
        self.note = note
        self.state_changed.emit(state, note)

    def status_text(self) -> str:
        return self.note or "未启用"
