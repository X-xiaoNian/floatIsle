# -*- coding: utf-8 -*-
"""ClaudePanelPage：导航页「Claude Code」（设计稿 §17 视觉与布局规格）。

单列纵向：顶部（标题 + 同步时间 + 刷新 + 更多）→ 三计数概览 → 引导横幅（未检测到
Hook 事件时）→ 三组卡片列表（在等你 / 近期活动 / 本轮已结束，滚动承载）→ 诊断卡
（更多菜单开关）。全部颜色走 floatisle.ui.theme 的 8 套色板 token，不自造色。

卡片四层（§17.4）：状态图标 + 标题 + 相对时间 / cwd 尾段 / 状态说明 / 操作区；
等待卡带回复行（复制剪贴板 + 聚焦终端，§8.2：失败必保输入）。点击卡片主体展开
事件详情（§17.7 轻量实现：就地展开，不弹层）。
"""
from __future__ import annotations

import os
import time

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.ui.pages.base import Page
from floatisle.ui.theme import G, W, icon_font, theme, ui_font
from floatisle.ui.widgets import (Hoverable, IconButton, Label, LineEdit, PillButton,
                                  ScrollArea, painter)

from . import events as ev_mod
from . import hookconfig, paths, state as st_mod, terminal
from .service import ENDED_GROUP_TTL_S

Qt = QtCore.Qt

PAGE_HEIGHT = 620
FALLBACK_SESSIONS = 12          # 未装 hooks 时「近期活动」兜底展示的会话数
NO_TITLE = "未命名会话"
UNKNOWN_CWD = "工作目录未知"

STATE_GLYPH = {
    st_mod.ST_WAITING_PERMISSION: G.BOLT,
    st_mod.ST_WAITING_INPUT: G.CHAT,
    st_mod.ST_WAITING_ELICITATION: G.CHAT,
    st_mod.ST_RESPONSE_ENDED: G.CHECK,
    st_mod.ST_ACTIVE_RECENTLY: G.PULSE,
    st_mod.ST_UNKNOWN: G.CHAT,
}
STATE_TEXT = {
    st_mod.ST_WAITING_PERMISSION: "Claude Code 正在等待权限确认",
    st_mod.ST_WAITING_INPUT: "Claude Code 正在等待你输入",
    st_mod.ST_WAITING_ELICITATION: "Claude Code 等待你补充信息",
    st_mod.ST_RESPONSE_ENDED: "本轮已完成（不代表整个任务完成）",
    st_mod.ST_ACTIVE_RECENTLY: "近期有活动（transcript 推断）",
    st_mod.ST_UNKNOWN: "近期会话",
}

PRIORITY = {
    st_mod.ST_WAITING_PERMISSION: 3,
    st_mod.ST_WAITING_ELICITATION: 2,
    st_mod.ST_WAITING_INPUT: 1,
}


def fmt_rel(ms: int, now_ms: int | None = None) -> str:
    """相对时间统一格式化；未来时间 / 无效时间安全降级（§17.4）。"""
    now = st_mod.now_ms() if now_ms is None else now_ms
    try:
        delta = (now - int(ms)) / 1000.0
    except (TypeError, ValueError):
        return "—"
    if ms <= 0:
        return "时间未知"
    if delta < 0:
        return "刚刚"
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return "%d 分钟前" % (delta // 60)
    if delta < 86400:
        return "%d 小时前" % (delta // 3600)
    return "%d 天前" % (delta // 86400)


def _hbox(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QtWidgets.QHBoxLayout:
    lay = QtWidgets.QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        if it is None:
            lay.addStretch(1)
        else:
            lay.addWidget(it)
    return lay


def _vbox(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QtWidgets.QVBoxLayout:
    lay = QtWidgets.QVBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        if it is None:
            lay.addStretch(1)
        else:
            lay.addWidget(it)
    return lay


class Chip(Hoverable):
    """概览计数胶囊（§17.3）：数字 + 说明，点击滚动到对应分组。"""

    def __init__(self, caption: str, parent=None):
        super().__init__(parent)
        self._caption = caption
        self._n = 0
        self._hot = False
        self.setFixedHeight(52)
        self.setFixedWidth(96)

    def set_count(self, n: int) -> None:
        if n != self._n:
            self._n = int(n)
            self.update()

    def enterEvent(self, e):
        self._hot = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hot = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.8 + (0.5 if self._hot else 0.0)))
        p.drawRoundedRect(r, 12, 12)
        p.setFont(ui_font(17, W.DemiBold, num=True))
        p.setPen(theme.text() if self._n else theme.text2())
        p.drawText(QtCore.QRectF(r.x(), r.y() + 6, r.width(), 20),
                   QtCore.Qt.AlignmentFlag.AlignCenter, str(self._n))
        p.setFont(ui_font(10))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(r.x(), r.bottom() - 20, r.width(), 14),
                   QtCore.Qt.AlignmentFlag.AlignCenter, self._caption)


class SessionCard(Hoverable):
    """会话卡（§17.4）。`item` 是页面 view-model 的 dict。"""

    act = QtCore.Signal(str, str, str)      # (action, key, reply_text)

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        self.item = item
        self.expanded = False
        waiting = item.get("state") in st_mod.WAITING_STATES

        self.title = Label(item.get("title") or NO_TITLE, 12.5, W.DemiBold)
        self.rel = Label(fmt_rel(item.get("updated_ms") or 0), 10.5, level=3, num=True)
        self.cwd = Label(item.get("cwd_tail") or UNKNOWN_CWD, 10.5, level=3)
        self.status = Label(item.get("status_line") or "", 11.5, level=2)

        self.go_btn = PillButton("去处理", G.OPEN, primary=True, height=26)
        self.go_btn.clicked.connect(lambda: self.act.emit("go", self.item["key"], ""))
        row = _hbox(self.go_btn, spacing=6, margins=(0, 0, 0, 0))
        if waiting:
            self.later_btn = PillButton("稍后提醒", height=26)
            self.later_btn.clicked.connect(
                lambda: self.act.emit("snooze", self.item["key"], ""))
            self.ignore_btn = PillButton("忽略", height=26)
            self.ignore_btn.clicked.connect(
                lambda: self.act.emit("ignore", self.item["key"], ""))
            for b in (self.later_btn, self.ignore_btn):
                row.addWidget(b)
        self.actions = QtWidgets.QWidget()
        self.actions.setLayout(row)

        self.reply_edit: LineEdit | None = None
        if waiting and item.get("raw_id"):
            self.reply_edit = LineEdit("回复内容…（复制并聚焦终端，你粘贴后回车）")
            send = PillButton("送去终端", G.SEND, height=26)
            send.clicked.connect(self._send_reply)
            self.reply_row = QtWidgets.QWidget()
            self.reply_row.setLayout(_hbox(self.reply_edit, send, spacing=6,
                                           margins=(0, 0, 0, 0)))

        self.detail = Label("", 10.5, level=3, wrap=True)
        self.read_btn = PillButton("标记已读", height=24)
        self.read_btn.clicked.connect(lambda: self.act.emit("read", self.item["key"], ""))

        self._layout()

    def _send_reply(self) -> None:
        if self.reply_edit is not None:
            self.act.emit("reply", self.item["key"], self.reply_edit.text())

    def set_reply_text(self, text: str) -> None:
        if self.reply_edit is not None:
            self.reply_edit.setText(text)

    def _layout(self) -> None:
        it = self.item
        top = QtWidgets.QWidget()
        top.setLayout(_hbox(self.title, None, self.rel, spacing=6, margins=(0, 0, 0, 0)))
        rows = [top, self.cwd, self.status, self.actions]
        if self.reply_edit is not None:
            rows.append(self.reply_row)
        if self.expanded:
            self.detail.setText(it.get("detail") or "")
            rows.append(self.detail)
            rows.append(self.read_btn)
        inner = _vbox(*rows, spacing=5, margins=(30, 8, 10, 10))
        old = self.layout()
        if old is not None:
            QtWidgets.QWidget().setLayout(old)
        self.setLayout(inner)
        self._fit_height()

    def _fit_height(self) -> None:
        waiting = self.item.get("state") in st_mod.WAITING_STATES
        h = 108 + (34 if waiting else 0) + (52 if self.expanded else 0)
        self.setFixedHeight(h)

    def toggle_expand(self) -> None:
        self.expanded = not self.expanded
        self._layout()

    def paintEvent(self, e) -> None:
        p = painter(self)
        it = self.item
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.72 + 0.5 * self._hover.x))
        p.drawRoundedRect(r, 14, 14)
        perm = it.get("state") == st_mod.ST_WAITING_PERMISSION
        if perm:                             # 权限等待：强调色描边（不整卡红底，§17.4）
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(theme.up(), 1.4))
            p.drawRoundedRect(r, 14, 14)
            p.setPen(QtCore.Qt.PenStyle.NoPen)
        elif it.get("unread"):
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(theme.accent, 1.0))
            p.drawRoundedRect(r, 14, 14)
            p.setPen(QtCore.Qt.PenStyle.NoPen)
        # 左侧状态图标（不只靠颜色表达状态，§17.1）
        glyph = STATE_GLYPH.get(it.get("state") or "", G.CHAT)
        ink = theme.up() if perm else theme.accent if it.get("unread") else theme.text2()
        gr = QtCore.QRectF(r.x() + 8, r.y() + 8, 18, 18)
        p.setFont(icon_font(11))
        p.setPen(ink)
        p.drawText(gr, QtCore.Qt.AlignmentFlag.AlignCenter, glyph)
        if it.get("stale"):
            p.setFont(ui_font(8.5))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(r.x() + 6, r.bottom() - 16, 26, 12),
                       QtCore.Qt.AlignmentFlag.AlignCenter, "最近")

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and e.position().x() < 30:
            self.toggle_expand()             # 左缘图标列点击 = 展开/收起详情
            return
        super().mouseReleaseEvent(e)


class ClaudePanelPage(Page):
    """导航页：Claude Code 会话与等待事件。"""

    key, glyph, title, height = "claude_panel", G.BOLT, "Claude Code", PAGE_HEIGHT

    def __init__(self, ctx):
        super().__init__(ctx)
        self._panel = getattr(ctx, "claude_panel", None)
        self._sessions: list = []            # 最近一轮扫描的 AgentSession
        self._sync_ms = 0
        self._scan_err = ""
        self._refreshing = False
        self._show_diag = False
        self._cards: dict[str, SessionCard] = {}

        self.sync_label = Label("本机会话", 10.5, level=3)
        self.refresh_btn = IconButton(G.REFRESH, 28, 12, "刷新会话")
        self.refresh_btn.clicked.connect(self._on_refresh)
        self.more_btn = IconButton(G.GEAR, 28, 12, "更多")
        self.more_btn.clicked.connect(self._show_menu)
        title_row = QtWidgets.QWidget()
        title_row.setLayout(_hbox(Label("Claude Code", 15, W.DemiBold), None,
                                  self.sync_label, self.refresh_btn, self.more_btn,
                                  margins=(0, 0, 0, 0)))
        subtitle = Label("会话与等待事件 · Hooks 实时 + transcript 兜底", 10.5, level=3)
        header = QtWidgets.QWidget()
        header.setLayout(_vbox(title_row, subtitle, spacing=1))

        self.chip_wait = Chip("等待处理")
        self.chip_act = Chip("近期活动")
        self.chip_end = Chip("本轮结束")
        self.chip_wait.clicked.connect(lambda: self._scroll_to(self.chip_wait))
        self.chip_act.clicked.connect(lambda: self._scroll_to(self.chip_act))
        self.chip_end.clicked.connect(lambda: self._scroll_to(self.chip_end))
        chips = QtWidgets.QWidget()
        chips.setLayout(_hbox(self.chip_wait, self.chip_act, self.chip_end, None,
                              margins=(0, 0, 0, 0)))

        self.feedback = Label("", 11, level=2)
        self.feedback.hide()

        # 引导横幅（未检测到 Hook 事件时）
        self.guide_status = Label("", 11.5, W.Medium, level=2, wrap=True)
        self.guide_text = Label("", 10.5, level=3, wrap=True)
        self.copy_btn = PillButton("复制 Hooks 配置", G.COPY, height=26)
        self.copy_btn.clicked.connect(self._copy_config)
        guide_row = QtWidgets.QWidget()
        guide_row.setLayout(_vbox(self.guide_status, self.guide_text, self.copy_btn,
                                  spacing=4, margins=(12, 8, 12, 10)))
        self.guide = _CardBox(guide_row)
        self.guide.hide()

        # 三组列表（滚动承载）
        self.wait_body = QtWidgets.QWidget()
        self.act_body = QtWidgets.QWidget()
        self.end_body = QtWidgets.QWidget()
        self.wait_head = self._section_head("在等你", "需要你处理的会话优先显示")
        self.act_head = self._section_head("近期活动", "transcript 近似判断，不代表正在运行")
        self.end_head = self._section_head("本轮已结束", "Stop 只表示一轮结束")
        self.diag = Label("", 10.5, level=3, wrap=True)
        self.diag_wrap = _CardBox(self.diag)
        self.diag_wrap.hide()
        self.empty = Label("", 11.5, level=2, wrap=True)

        inner = _vbox(self.guide, self.wait_head, self.wait_body, self.act_head,
                      self.act_body, self.end_head, self.end_body, self.diag_wrap,
                      self.empty, None, spacing=6, margins=(0, 0, 12, 0))
        scroll = ScrollArea()
        scroll.inner.setLayout(inner)
        self.scroll = scroll

        self.setLayout(_vbox(header, chips, self.feedback, scroll, spacing=8,
                             margins=(12, 8, 12, 8)))

        self._wire()

    # ------------------------------------------------------------ 接线
    def _wire(self) -> None:
        panel = self._panel
        if panel is None:
            return
        panel.hooks.events_changed.connect(self.rebuild)
        panel.hooks.event_arrived.connect(self._on_event)
        panel.hooks.diagnostics_changed.connect(self._on_diag)
        panel.sessions.sessions_updated.connect(self._on_sessions)
        panel.sessions.scan_failed.connect(self._on_scan_failed)

    def unwire(self) -> None:
        """插件停用时由 on_stop 调：断开全部服务信号（§12.2）。"""
        panel = self._panel
        if panel is None:
            return
        try:
            panel.hooks.events_changed.disconnect(self.rebuild)
            panel.hooks.event_arrived.disconnect(self._on_event)
            panel.hooks.diagnostics_changed.disconnect(self._on_diag)
            panel.sessions.sessions_updated.disconnect(self._on_sessions)
            panel.sessions.scan_failed.disconnect(self._on_scan_failed)
        except (RuntimeError, TypeError):
            pass

    # ------------------------------------------------------------ 服务回调
    def on_show(self) -> None:
        super().on_show()
        if self._panel is not None:
            self._panel.sessions.refresh(force=False)
            self._panel.hooks.poll()
            self.rebuild()

    def _on_refresh(self) -> None:
        if self._panel is None:
            return
        if self._panel.sessions.refresh(force=True):
            self._refreshing = True
            self.empty.setText("扫描中…")
            self.empty.show()
        else:
            self.feedback.setText("已有扫描在进行，或距上次刷新太近")

    def _on_sessions(self, sessions: list) -> None:
        self._sessions = list(sessions or [])
        self._sync_ms = st_mod.now_ms()
        self._scan_err = ""
        self._refreshing = False
        self.empty.hide()
        self.rebuild()

    def _on_scan_failed(self, err: str) -> None:
        self._scan_err = str(err or "")
        self._refreshing = False
        self.feedback.setText("会话扫描失败：%s（保留上次数据）" % self._scan_err)

    def _on_event(self, ev: dict) -> None:
        if self._panel is not None:
            try:
                self._panel.sessions.refresh(force=False)     # 节流版补充刷新
            except (RuntimeError, AttributeError):
                pass                                          # 停用中 / 设施缺失：页面仍会经 events_changed 刷新
        self.rebuild()

    def _on_diag(self) -> None:
        if self._show_diag:
            self._update_diag()

    # ------------------------------------------------------------ view-model
    def _cfg_list(self, key) -> list:
        if self._panel is None:
            return []
        try:
            v = self._panel.ctx.config.get(key, [])
        except Exception:                     # noqa: BLE001
            return []
        return v if isinstance(v, list) else []

    def _window_s(self) -> float:
        if self._panel is None:
            return 120.0
        try:
            v = float(self._panel.ctx.config.get("running_window_s", 120))
        except (TypeError, ValueError):
            return 120.0
        return v if 5 <= v <= 86400 else 120.0

    def _ignored(self, cwd: str) -> bool:
        return ev_mod.is_ignored(cwd, self._cfg_list("ignore_cwds"))

    def _session_meta(self, raw_id: str):
        for s in self._sessions:
            if (s.metadata or {}).get("raw_id") == raw_id:
                return s
        return None

    def _base_item(self, key, title, cwd) -> dict:
        tail = os.path.basename(str(cwd or "").rstrip("\\/"))
        return {"key": key, "title": title or NO_TITLE, "cwd": cwd or "",
                "cwd_tail": tail or UNKNOWN_CWD, "raw_id": None, "event": None,
                "unread": False, "stale": False, "detail": "", "priority": 0,
                "state": st_mod.ST_UNKNOWN, "updated_ms": 0, "status_line": ""}

    def build_items(self) -> tuple[list, list, list]:
        """→ (waiting, active, ended)。三组各自排序；ignore_cwds 过滤（§9）。"""
        now = st_mod.now_ms()
        window_s = self._window_s()
        waiting, active, ended = [], [], []
        taken: set[str] = set()
        panel = self._panel
        if panel is None:
            return waiting, active, ended
        store = panel.hooks.store
        consumed = panel.hooks.diagnostics().get("consumed_count", 0)

        # 1) hook 会话状态（waiting / ended）
        for sid, sess in store.sessions.items():
            st = sess.get("state")
            cwd = sess.get("cwd") or ""
            if self._ignored(cwd):
                continue
            meta = self._session_meta(sid)
            if meta is not None:
                cwd = meta.working_directory or cwd
            if self._ignored(cwd):
                continue
            item = self._base_item("sess:%s" % sid,
                                   meta.title if meta is not None else "", cwd)
            item["raw_id"] = sid
            last = sess.get("last_event") or {}
            item["updated_ms"] = int(last.get("ts_ms") or sess.get("since_ms") or 0)
            ev_rec = None
            if last.get("event_id"):
                ev_rec = store.status_of(last["event_id"])
                item["unread"] = ev_rec.get("status") == st_mod.ES_UNREAD
            if st in st_mod.WAITING_STATES and not sess.get("ignored"):
                item["state"] = st
                item["priority"] = PRIORITY.get(st, 0)
                stale = st_mod.is_wait_stale(sess, now)
                item["stale"] = stale
                item["status_line"] = STATE_TEXT.get(st, "")
                if stale:
                    item["status_line"] = "最近一次等待：" + item["status_line"]
                    item["updated_ms"] = int(sess.get("since_ms") or item["updated_ms"])
                item["event"] = {"event_id": last.get("event_id"),
                                 "message": last.get("message"),
                                 "event_type": last.get("event_type"),
                                 "notification_type": last.get("notification_type")}
                item["detail"] = self._detail_text(item, ev_rec)
                waiting.append(item)
                taken.add(sid)
            elif st == st_mod.ST_RESPONSE_ENDED:
                ended_ms = int(sess.get("last_stop_ms") or 0)
                if ended_ms and now - ended_ms <= ENDED_GROUP_TTL_S * 1000.0:
                    item["state"] = st
                    item["updated_ms"] = ended_ms
                    item["status_line"] = STATE_TEXT.get(st, "")
                    item["detail"] = self._detail_text(item, ev_rec)
                    ended.append(item)
                    taken.add(sid)

        # 2) 未关联的等待事件（缺 session_id；唯一 cwd 匹配时补元数据 §19）
        for eid, rec in store.event_status.items():
            if rec.get("status") != st_mod.ES_UNREAD or rec.get("dup"):
                continue
            kind = ev_mod.waiting_kind(rec.get("notification_type"))
            if kind is None or rec.get("session_id"):
                continue
            cwd = rec.get("cwd") or ""
            if self._ignored(cwd):
                continue
            item = self._base_item("ev:%s" % eid, NO_TITLE, cwd)
            item["state"] = st_mod.ST_WAITING_INPUT if kind == "waiting_input" else \
                st_mod.ST_WAITING_PERMISSION if kind == "waiting_permission" \
                else st_mod.ST_WAITING_ELICITATION
            item["priority"] = PRIORITY.get(item["state"], 0)
            item["unread"] = True
            item["updated_ms"] = int(rec.get("ts_ms") or rec.get("arrived_ms") or 0)
            item["event"] = {"event_id": eid, "message": rec.get("message"),
                             "event_type": rec.get("event_type"),
                             "notification_type": rec.get("notification_type")}
            item["status_line"] = "未关联会话 · " + STATE_TEXT.get(item["state"], "")
            item["detail"] = self._detail_text(item, rec)
            waiting.append(item)

        # 3) transcript 扫描 → 近期活动 / 兜底列表
        fallback = consumed == 0                 # 未装 hooks：展示最近会话（§17.5）
        for s in self._sessions:
            raw = (s.metadata or {}).get("raw_id")
            if raw and raw in taken:
                continue
            cwd = s.working_directory or ""
            if self._ignored(cwd):
                continue
            fresh = bool(s.updated_at) and now - s.updated_at <= window_s * 1000.0
            if not fresh and not fallback:
                continue
            item = self._base_item("scan:%s" % (raw or s.id), s.title, cwd)
            item["raw_id"] = raw
            item["updated_ms"] = int(s.updated_at or 0)
            item["state"] = st_mod.ST_ACTIVE_RECENTLY if fresh else st_mod.ST_UNKNOWN
            item["status_line"] = STATE_TEXT.get(item["state"], "")
            active.append(item)
        # 排序：优先级 → 时间
        keyf = lambda it: (-it.get("priority", 0), -(it.get("updated_ms") or 0))
        waiting.sort(key=keyf)
        active.sort(key=lambda it: -(it.get("updated_ms") or 0))
        ended.sort(key=lambda it: -(it.get("updated_ms") or 0))
        if fallback:
            active = active[:FALLBACK_SESSIONS]
        return waiting, active, ended

    def _detail_text(self, item: dict, rec: dict | None) -> str:
        ev = item.get("event") or {}
        lines = ["事件：%s%s" % (ev.get("event_type") or "?",
                                (" / " + str(ev.get("notification_type")))
                                if ev.get("notification_type") else ""),
                 "时间：" + fmt_rel(item.get("updated_ms") or 0),
                 "状态：" + ("未读" if item.get("unread") else "已读")]
        if rec and rec.get("notify") == st_mod.NS_SNOOZED:
            lines.append("提醒：稍后提醒中")
        if item.get("cwd"):
            lines.append("路径：" + item["cwd"])
        return "\n".join(lines)

    # ------------------------------------------------------------ 渲染
    def _section_head(self, title: str, hint: str) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        w.setLayout(_hbox(Label(title, 12.5, W.DemiBold), Label(hint, 10, level=3),
                          None, margins=(2, 4, 0, 0), spacing=8))
        return w

    def rebuild(self) -> None:
        self._cards.clear()
        waiting, active, ended = self.build_items()
        self.chip_wait.set_count(len(waiting))
        self.chip_act.set_count(len(active))
        self.chip_end.set_count(len(ended))
        self._fill_group(self.wait_body, waiting, allow_reply=True)
        self._fill_group(self.act_body, active)
        self._fill_group(self.end_body, ended)

        # 空态 / 引导 / 诊断（§17.5 / §17.6）
        panel = self._panel
        consumed = panel.hooks.diagnostics().get("consumed_count", 0) if panel else 0
        if self._refreshing:
            self.empty.setText("扫描中…")
            self.empty.show()
        elif not waiting and not active and not ended and consumed == 0 \
                and not self._sessions:
            self.empty.setText("没有发现本机 Claude Code 会话。"
                               "确认已安装 Claude Code 并开过会话，然后刷新。")
            self.empty.show()
        else:
            self.empty.hide()
        if consumed == 0:
            data_dir = str(paths.default_root())
            self.guide_status.setText("未检测到 Hook 事件（未安装 hooks，或会话都只在后台跑）")
            self.guide_text.setText(hookconfig.guidance_text(data_dir))
            self.guide.show()
        else:
            self.guide.hide()
        if self._show_diag:
            self._update_diag()
        if self._sync_ms:
            try:
                stamp = time.strftime("%H:%M", time.localtime(self._sync_ms / 1000))
            except (OSError, ValueError, OverflowError):
                stamp = ""
            self.sync_label.setText(("同步于 " + stamp) if stamp else "本机会话")
        else:
            self.sync_label.setText("本机会话")

    def _fill_group(self, body: QtWidgets.QWidget, items: list,
                    allow_reply: bool = False) -> None:
        lay = body.layout()
        if lay is not None:
            while lay.count():
                item = lay.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()
            QtWidgets.QWidget().setLayout(lay)    # 旧布局连根摘除——不清它 setLayout 会被拒
        if not items:
            body.hide()
            return
        body.show()
        rows = []
        for it in items:
            card = SessionCard(it)
            card.act.connect(self._on_action)
            if card.reply_edit is not None:
                card.reply_edit.focus_wanted.connect(self.want_focus)
            self._cards[it["key"]] = card
            rows.append(card)
        body.setLayout(_vbox(*rows, None, spacing=6, margins=(0, 0, 0, 0)))

    def _scroll_to(self, chip) -> None:
        target = {id(self.chip_wait): self.wait_head,
                  id(self.chip_act): self.act_head,
                  id(self.chip_end): self.end_head}.get(id(chip))
        if target is None:
            return
        y = target.mapTo(self.scroll.inner, QtCore.QPoint(0, 0)).y() \
            if hasattr(target, "mapTo") else target.geometry().y()
        self.scroll.verticalScrollBar().setValue(max(0, y))

    # ------------------------------------------------------------ 动作（§18.2 幂等）
    def _on_action(self, action: str, key: str, reply_text: str) -> None:
        panel = self._panel
        if panel is None:
            return
        card = self._cards.get(key)
        item = card.item if card else None
        if item is None:
            return
        if action == "go":
            self._go(item)
        elif action == "reply":
            self._reply(item, card, reply_text)
        elif action == "ignore":
            eid = (item.get("event") or {}).get("event_id")
            if eid:
                panel.hooks.ignore(eid)
                self.feedback.setText("已忽略该事件（会话状态未改动）")
        elif action == "snooze":
            eid = (item.get("event") or {}).get("event_id")
            if eid:
                try:
                    secs = float(panel.ctx.config.get("snooze_s", 600))
                except (TypeError, ValueError):
                    secs = 600.0
                panel.hooks.snooze(eid, secs)
                self.feedback.setText("%d 分钟内不再提醒该会话" % int(secs / 60))
        elif action == "read":
            eid = (item.get("event") or {}).get("event_id")
            if eid:
                panel.hooks.mark_read(eid)
                self.feedback.setText("已标记已读（等待状态未改动）")

    def _go(self, item: dict) -> None:
        raw = item.get("raw_id")
        if not raw:
            self.feedback.setText("该会话没有可用的 Session ID，无法定位终端")
            return
        ok, msg = self._terminal_action(raw, item.get("cwd") or "")
        self.feedback.setText(msg)

    def _reply(self, item: dict, card: SessionCard, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        from PySide6.QtWidgets import QApplication
        cb = QApplication.clipboard()
        cb.setText(text)
        if cb.text() != text:
            self.feedback.setText("剪贴板写入失败，输入已保留，可手动复制")
            return
        ok, msg = self._terminal_action(item.get("raw_id"), item.get("cwd") or "")
        if ok:
            card.set_reply_text("")
            self.feedback.setText(msg + "；回复已复制，粘贴后回车发送")
        else:
            self.feedback.setText(msg + "；输入已保留（剪贴板里已有回复）")

    def _terminal_action(self, raw_id: str | None, cwd: str) -> tuple[bool, str]:
        """聚焦或新开终端。只有拿到成功结果才算送达（§8.2）。"""
        if raw_id:
            wins = []
            try:
                wins = self.ctx.windows.list_windows() if self.ctx.windows else []
            except Exception:                 # noqa: BLE001
                wins = []
            hwnd, why = terminal.decide_focus(wins, cwd)
            if hwnd:
                try:
                    if self.ctx.windows.activate(hwnd):
                        return True, "已聚焦对应终端"
                except Exception:             # noqa: BLE001
                    pass
                self.feedback.setText("聚焦失败，改用新开终端…")
            elif why.startswith("ambiguous"):
                self.feedback.setText("候选终端不唯一，不自动选择；改用新开终端…")
        ok, msg = terminal.open_new_terminal(raw_id or "", cwd)
        return ok, msg

    # ------------------------------------------------------------ 引导与诊断
    def _copy_config(self) -> None:
        snippet = hookconfig.build_snippet(str(paths.default_root()))
        from PySide6.QtWidgets import QApplication
        cb = QApplication.clipboard()
        cb.setText(snippet)
        if cb.text() == snippet:
            self.feedback.setText("Hooks 配置片段已复制，请自行合并进 ~/.claude/settings.json")
        else:
            self.feedback.setText("复制失败（剪贴板不可用）；片段见 hookconfig.build_snippet()")

    def _update_diag(self) -> None:
        panel = self._panel
        if panel is None:
            return
        d = panel.hooks.diagnostics()
        interp = hookconfig.interpreter_path()
        lines = [
            "最近扫描 inbox：%s" % (time.strftime("%H:%M:%S", time.localtime(
                d["last_scan_ms"] / 1000)) if d["last_scan_ms"] else "—"),
            "最近成功消费：%s" % (time.strftime("%H:%M:%S", time.localtime(
                d["last_consume_ms"] / 1000)) if d["last_consume_ms"] else "—"),
            "inbox 待处理：%d · failed：%d · 已消费：%d" % (
                d["inbox_count"], d["failed_count"], d["consumed_count"]),
            "最近错误：%s" % (d["last_error"] or "无"),
            "数据目录：%s" % paths.default_root(),
            "Hook 脚本：%s" % (hookconfig.plugin_dir() / "hook.py"),
            "解释器：%s" % interp,
        ]
        self.diag.setText("\n".join(lines))

    def _build_menu(self) -> QtWidgets.QMenu:
        """构建「更多」菜单（构建与弹出分离：测试可直接调这里，不必 exec）。"""
        menu = QtWidgets.QMenu(self)
        bg, fg, sel = theme.menu_qss()       # theme 单例的方法，不是模块级函数
        menu.setStyleSheet(
            f"QMenu{{background:{bg};color:{fg};border:1px solid rgba(0,0,0,40);"
            f"padding:6px 2px;border-radius:10px}}"
            f"QMenu::item{{padding:5px 18px 5px 12px;border-radius:6px}}"
            f"QMenu::item:selected{{background:{sel}}}")
        menu.addAction("复制 Hooks 配置", self._copy_config)
        menu.addAction(("隐藏诊断信息" if self._show_diag else "查看诊断信息"),
                       self._toggle_diag)
        menu.addAction("清理事件历史…", self._clear_history)
        return menu

    def _show_menu(self) -> None:
        self._build_menu().exec(QtGui.QCursor.pos())

    def _toggle_diag(self) -> None:
        self._show_diag = not self._show_diag
        self.diag_wrap.setVisible(self._show_diag)
        if self._show_diag:
            self._update_diag()

    def _clear_history(self) -> None:
        self.want_focus()
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("清理事件历史")
        box.setText("清空事件历史、归档与处理状态？\n"
                    "inbox 里尚未消费的事件会保留，不受影响。")
        box.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Yes
                               | QtWidgets.QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        if box.exec() == QtWidgets.QMessageBox.StandardButton.Yes:
            if self._panel is not None:
                self._panel.hooks.clear_history()
            self.feedback.setText("已清理事件历史（inbox 保留）")

    def _on_destroyed(self, *_) -> None:
        self.unwire()


class _CardBox(QtWidgets.QFrame):
    """极淡卡片容器（复用 Card 视觉，不引入新样式体系）。"""

    def __init__(self, content: QtWidgets.QWidget, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(content)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.55))
        p.drawRoundedRect(r, 14, 14)
