# -*- coding: utf-8 -*-
"""Agent 页：把 Claude Code / DeepSeek Harness 的本地会话记录汇成一个工作台。

对外只有 `AgentPage`（导航第 8 项，key `agent`）。数据由
`floatisle.services.agent.service.AgentService` 提供，本模块不认任何文件格式，
也不 import `providers`（这样测试能用假 Service，不碰真实用户目录）。

布局是「概览 → 工具行 → 双栏」：左栏会话卡片（主体），右栏详情（辅助）。
宽度不足时右栏整体收起，左栏不受影响 —— 岛的展开宽度是全局常量，页面改不了它，
只能在自己拿到的宽度里做适配。

三块自绘控件（`_StatusPill` / `_Overview` / `AgentList` / `AgentDetail`）都继承
`Themed`，颜色一律走 `theme` 的取色 API，所以五套主题自动跟随，没有一处硬编码色值。

生命周期双保险：`AgentService.close()` 与 `AgentPage.close()` 各自幂等。页面侧
用纯 Python 的 `_alive` 标志，`_render()` 首行检查；`destroyed` 只兜底改标志，
不在回调里读任何 Qt 属性（那时 C++ 对象已经不可靠）。
"""
from __future__ import annotations

import os
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ...core import bg
from ...core.config import cfg
from ...services.agent.model import (STATUS_ACTIVE, STATUS_LABELS, AgentSession,
                                     fmt_tokens, provider_full_name, provider_label)
from ...services.agent.service import AgentService, RoundResult
from ..theme import G, W, icon_font, theme, ui_font
from ..widgets import (Combo, IconButton, Label, LineEdit, ScrollArea, Segmented,
                       Themed, hbox, painter, vbox)
from .base import Page

Qt = QtCore.Qt
QRectF = QtCore.QRectF

# Provider 筛选。索引与 _PROVIDERS 一一对应，第二项是 provider_id（空 = 全部）。
# 胶囊上用短名（"DeepSeek" 而不是 "DeepSeek Harness"）—— 616 的展开宽度里
# 三个全名加排序下拉放不下，真机会被截成 "eepSeek Harnes"。
# 详情面板与卡片副行仍用 provider_full_name() 的全名。
_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("全部", ""),
    ("Claude Code", "claude"),
    ("DeepSeek", "dsh"),
)

_SORTS = ("最近活动", "名称")

# 会话卡片：一张卡三行（标题 / Provider·项目 / 目录 + 时间），行高含卡间距
_ROW_H = 74.0
_CARD_PAD = 12.0
# 详情面板的行距：信息行 17、Token 网格一格 28
_ROW_STEP = 17.0
_GRID_STEP = 28.0


def _rel_time(stamp_ms: int, now_ms: int) -> str:
    """毫秒时间戳 → 相对时间。0 或未来值返回空串（没人知道那是什么时候）。"""
    if not stamp_ms or stamp_ms <= 0 or now_ms <= 0:
        return ""
    delta = now_ms - stamp_ms
    if delta < -60_000:          # 时钟回拨 / 未来时间：宁可不显示
        return ""
    if delta < 60_000:
        return "刚刚"
    if delta < 3_600_000:
        return f"{delta // 60_000} 分钟前"
    if delta < 86_400_000:
        return f"{delta // 3_600_000} 小时前"
    if delta < 7 * 86_400_000:
        return f"{delta // 86_400_000} 天前"
    moment = time.localtime(stamp_ms / 1000.0)
    today = time.localtime(now_ms / 1000.0)
    if moment.tm_year == today.tm_year:
        return time.strftime("%m-%d", moment)
    return time.strftime("%Y-%m-%d", moment)


def _abs_time(stamp_ms: int) -> str:
    """毫秒时间戳 → 月-日 时:分。0 / 非法值给破折号。"""
    if not stamp_ms or stamp_ms <= 0:
        return "—"
    try:
        moment = time.localtime(stamp_ms / 1000.0)
    except (OSError, OverflowError, ValueError):
        return "—"
    return time.strftime("%m-%d %H:%M", moment)


def _short_id(raw: str) -> str:
    """压成 `前8…后4`。详情面板只有 ~220px，放不下整串 uuid。

    DSH 的原始 id 形如 `session-7fb799b9-...-bffd`，前 8 位全是 `session-`，
    照搬规则会显示成毫无信息量的 `session-…bffd`，所以先摘掉这层前缀再压。
    """
    text = str(raw or "")
    if text.startswith("session-"):
        text = text[len("session-"):]
    return text if len(text) <= 16 else text[:8] + "…" + text[-4:]


def _status_color(status: str) -> QtGui.QColor:
    if status == STATUS_ACTIVE:
        return theme.accent                     # accent 是 property，不能加括号
    if status == "completed":
        return theme.text2()
    if status == "error":
        return theme.up()
    if status == "unknown":
        return theme.text3(0.5)
    return theme.text3()


def _haystack(s: AgentSession) -> str:
    return " ".join((s.title, s.project_path, s.working_directory, s.model)).lower()


def _session_id_of(s: AgentSession) -> str:
    """详情面板显示的 Session ID：优先 Provider 读到的原始 id。

    `session.id` 带 `claude:` / `dsh:` 前缀，是给内部去重用的，不该拿去复制。
    """
    raw = s.metadata.get("raw_id") if isinstance(s.metadata, dict) else ""
    return str(raw or s.id)


class _StatusPill(QtWidgets.QWidget, Themed):
    """标题右侧的运行状态胶囊：淡底 + 同色字，颜色跟随主题。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.text = ""
        self.kind = "warn"                  # ok / warn / bad
        self.setFixedHeight(20)
        self.set_state("检测中", "warn")

    def _color(self) -> QtGui.QColor:
        if self.kind == "bad":
            return theme.up()
        if self.kind == "warn":
            return theme.text3()
        return theme.down()

    def set_state(self, text: str, kind: str):
        self.text = text
        self.kind = kind
        fm = QtGui.QFontMetrics(ui_font(11, W.Medium))
        self.setFixedWidth(max(30, fm.horizontalAdvance(text) + 20))
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QRectF(self.rect())
        c = self._color()
        fill = QtGui.QColor(c)
        fill.setAlpha(40)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setFont(ui_font(11, W.Medium))
        p.setPen(c)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text)


class _Overview(QtWidgets.QWidget, Themed):
    """三个指标横排：活跃会话 / 总会话 / Provider。高度刻意压到 44，不抢列表的地方。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.values = ("0", "0", "0")
        self.setFixedHeight(48)

    def set_counts(self, active: int, total: int, providers: int):
        self.values = (str(active), str(total), str(providers))
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        col = self.width() / 3.0
        names = ("活跃会话", "总会话", "Provider")
        for i, (val, name) in enumerate(zip(self.values, names)):
            x = i * col
            # 数值与标签在各自那一列里水平居中。原来锚在列左边缘，三列各自左对齐，
            # 中间那列的 "81" 会紧贴左侧看起来像没对齐 —— 居中是这一行的视觉重心。
            # 层级只靠字号和明度，不加背景块，避免变成后台管理系统那种统计卡。
            p.setFont(ui_font(19, W.DemiBold, num=True))
            p.setPen(theme.text())
            p.drawText(QRectF(x, 4, col, 26),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, val)
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3())
            p.drawText(QRectF(x, 29, col, 15),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, name)


class AgentList(QtWidgets.QWidget, Themed):
    """会话卡片列表。高度 = 卡片数 × 68，交给外层 ScrollArea 滚。"""

    picked = QtCore.Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[AgentSession] = []
        self.empty = ""
        self.sel_id = ""
        self.sel = -1
        self._hover = -1
        self._hit = -1
        self._now = 0
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMouseTracking(True)
        self.setFixedHeight(int(_ROW_H))
        self._hook_theme()

    # ------------------------------------------------------------ 数据
    def set_rows(self, rows: list[AgentSession], empty: str = "") -> None:
        self.rows = list(rows)
        self.empty = empty
        self._hover = -1
        self._hit = -1
        self._now = int(time.time() * 1000)
        self.sel = -1
        if self.sel_id:
            for i, s in enumerate(self.rows):
                if s.id == self.sel_id:
                    self.sel = i
                    break
        want = int(round(max(_ROW_H, _ROW_H * len(self.rows))))
        if self.height() != want:
            self.setFixedHeight(want)
        self.update()

    def _row_at(self, y: float) -> int:
        if not self.rows or y < 0:
            return -1
        index = int(y // _ROW_H)
        return index if 0 <= index < len(self.rows) else -1

    # ------------------------------------------------------------ 事件
    def mouseMoveEvent(self, e):
        row = self._row_at(e.position().y())
        if row != self._hover:
            self._hover = row
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        if self._hover != -1 or self._hit != -1:
            self._hover = -1
            self._hit = -1
            self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        row = self._row_at(e.position().y())
        if row < 0:
            super().mousePressEvent(e)
            return
        # 必须 accept：QWidget 默认 ignore，ignore 的 press 会冒泡到岛，岛接住后
        # 拿到隐式 grab，之后的 release 只送给岛，行就永远响应不了。
        if e.button() == Qt.MouseButton.LeftButton:
            self._hit = row
            self.update()
        e.accept()

    def mouseReleaseEvent(self, e):
        row = self._row_at(e.position().y())
        hit, self._hit = self._hit, -1
        if row >= 0 and row == hit and 0 <= row < len(self.rows):
            self.picked.emit(self.rows[row])
        self.update()
        e.accept()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, e):
        p = painter(self)
        if not self.rows:
            p.setFont(ui_font(12))
            p.setPen(theme.text3())
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty or "暂无")
            return
        now = self._now or int(time.time() * 1000)
        width = float(self.width())
        # 只画落在本次重绘区里的卡：上限放宽到 200 条以后，全量走一遍会白烧帧
        clip = e.rect()
        first = max(0, int(clip.top() // _ROW_H) - 1)
        last = min(len(self.rows), int(clip.bottom() // _ROW_H) + 2)
        for i in range(first, last):
            self._paint_card(p, i, self.rows[i], width, now)

    def _paint_card(self, p, index: int, s: AgentSession, width: float, now: int) -> None:
        top = index * _ROW_H
        card = QRectF(0.6, top + 4.0, width - 1.2, _ROW_H - 8.0)
        selected = index == self.sel
        p.setPen(Qt.PenStyle.NoPen)
        if selected:
            p.setBrush(theme.track())
        elif index == self._hover:
            p.setBrush(theme.hover())
        else:
            p.setBrush(theme.card())
        p.drawRoundedRect(card, 10, 10)
        if selected:                      # 选中态：细 accent 描边，克制但有反馈
            pen = QtGui.QPen(theme.accent)
            pen.setWidthF(1.4)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(card, 10, 10)

        left = card.left() + _CARD_PAD
        right = card.right() - _CARD_PAD
        room = right - left

        # ── 第一行：标题 + 状态徽标（徽标贴右）
        status_text = STATUS_LABELS.get(s.status, s.status)
        badge_font = ui_font(10.5, W.Medium)
        badge_w = float(QtGui.QFontMetrics(badge_font).horizontalAdvance(status_text)) + 16.0
        badge = QRectF(right - badge_w, card.top() + 10, badge_w, 17)
        c = _status_color(s.status)
        tint = QtGui.QColor(c)
        tint.setAlpha(38)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(tint)
        p.drawRoundedRect(badge, 8.5, 8.5)
        p.setFont(badge_font)
        p.setPen(c)
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, status_text)

        p.setFont(ui_font(12.5, W.DemiBold))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        title = s.title or "（无标题）"
        if not s.on_disk:
            title += "  ·  本地文件缺失"
        title_room = max(10.0, badge.left() - left - 8.0)
        p.drawText(QRectF(left, card.top() + 9, title_room, 19),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(title, Qt.TextElideMode.ElideRight, int(title_room)))

        # ── 第二行：Provider 全名 · 项目
        p.setFont(ui_font(11))
        p.setPen(theme.text3())
        meta = provider_full_name(s.provider_id)
        if s.project_path:
            meta += "  ·  " + s.project_path
        fm2 = QtGui.QFontMetrics(p.font())
        p.drawText(QRectF(left, card.top() + 31, room, 15),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm2.elidedText(meta, Qt.TextElideMode.ElideRight, int(room)))

        # ── 第三行：工作目录（左）+ 相对时间（右）
        when = _rel_time(s.updated_at, now)
        p.setFont(ui_font(10.5))
        p.setPen(theme.text3(0.7))
        when_w = float(QtGui.QFontMetrics(p.font()).horizontalAdvance(when)) if when else 0.0
        dir_room = max(10.0, room - when_w - 10.0)
        path = s.working_directory or s.project_path or "—"
        p.drawText(QRectF(left, card.top() + 47, dir_room, 14),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QtGui.QFontMetrics(p.font()).elidedText(
                       path, Qt.TextElideMode.ElideMiddle, int(dir_room)))
        if when:
            p.drawText(QRectF(right - when_w, card.top() + 47, when_w, 14),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, when)


class AgentDetail(QtWidgets.QWidget, Themed):
    """右侧详情：基本信息 / Token / 时间 / 三个操作。整块自绘，避免堆几十个控件。"""

    action = QtCore.Signal(str)

    _ACTIONS = (
        ("copy_id", G.COPY, "复制 Session ID"),
        ("copy_dir", G.COPY, "复制工作目录"),
        ("open_dir", G.OPEN, "打开项目目录"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.session: AgentSession | None = None
        self._flash = ""
        self._acts: list[tuple[QRectF, str, bool]] = []
        self._hover = -1
        self._press = -1
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMouseTracking(True)
        self._hook_theme()

    # ------------------------------------------------------------ 数据
    def set_session(self, s: AgentSession | None):
        self.session = s
        self._flash = ""
        self._hover = -1
        self.update()

    def flash(self, kind: str):
        self._flash = kind
        self.update()

    # ------------------------------------------------------------ 事件
    def mouseMoveEvent(self, e):
        idx = self._act_at(e.position().y())
        if idx != self._hover:
            self._hover = idx
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        if self._hover != -1 or self._press != -1:
            self._hover = -1
            self._press = -1
            self.update()
        super().leaveEvent(e)

    def _act_at(self, y: float) -> int:
        for i, (rect, _kind, enabled) in enumerate(self._acts):
            if enabled and rect.top() <= y <= rect.bottom():
                return i
        return -1

    def mousePressEvent(self, e):
        idx = self._act_at(e.position().y())
        self._press = idx
        e.accept()

    def mouseReleaseEvent(self, e):
        idx = self._act_at(e.position().y())
        press, self._press = self._press, -1
        if idx >= 0 and idx == press:
            self.action.emit(self._acts[idx][1])
        e.accept()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, e):
        p = painter(self)
        card = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.setBrush(theme.card(0.55))
        p.drawRoundedRect(card, 12, 12)

        pad = 12.0
        left = card.left() + pad
        right = card.right() - pad
        room = right - left
        s = self.session

        y = card.top() + 10.0
        p.setFont(ui_font(10.5))
        p.setPen(theme.text3(0.85))
        p.drawText(QRectF(left, y, room, 14),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "会话详情")
        y += 20.0

        self._acts = []
        if s is None:
            p.setFont(ui_font(11.5))
            p.setPen(theme.text3())
            p.drawText(card.adjusted(12, 20, -12, -12), Qt.AlignmentFlag.AlignCenter,
                       "选择左侧会话查看详情")
            return

        # 标题（单行省略：面板只有 ~220px，两行换行会挤掉 Token 区）
        p.setFont(ui_font(13.5, W.DemiBold))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(QRectF(left, y, room, 20),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(s.title or "（无标题）", Qt.TextElideMode.ElideRight, int(room)))
        y += 23.0

        # 状态徽标 + Provider
        status_text = STATUS_LABELS.get(s.status, s.status)
        bf = ui_font(10.5, W.Medium)
        bw = float(QtGui.QFontMetrics(bf).horizontalAdvance(status_text)) + 16.0
        c = _status_color(s.status)
        tint = QtGui.QColor(c)
        tint.setAlpha(38)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(tint)
        p.drawRoundedRect(QRectF(left, y + 1, bw, 17), 8.5, 8.5)
        p.setFont(bf)
        p.setPen(c)
        p.drawText(QRectF(left, y + 1, bw, 17), Qt.AlignmentFlag.AlignCenter, status_text)
        p.setFont(ui_font(11))
        p.setPen(theme.text3())
        p.drawText(QRectF(left + bw + 8, y, max(10.0, room - bw - 8), 19),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   provider_full_name(s.provider_id))
        y += 25.0

        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(right, y))
        y += 9.0

        # 操作按钮固定在底部，中间的信息区按剩余高度裁剪
        acts_h = len(self._ACTIONS) * 26.0 + (len(self._ACTIONS) - 1) * 6.0
        acts_top = card.bottom() - pad - acts_h
        limit = acts_top - 6.0
        has_dir = bool(s.working_directory)

        def section(title: str, y0: float) -> float:
            if y0 + 15.0 > limit:
                return y0
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3(0.75))
            p.drawText(QRectF(left, y0, room, 14),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
            return y0 + 16.0

        def row(label: str, value: str, y0: float, strong: bool = False) -> float:
            if y0 + _ROW_STEP > limit:
                return y0
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3())
            p.drawText(QRectF(left, y0, room * 0.45, _ROW_STEP),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            p.setFont(ui_font(12 if strong else 11, W.DemiBold if strong else W.Normal,
                              num=not label))
            p.setPen(theme.text() if strong else theme.text(0.85))
            vroom = max(10.0, room * 0.55)
            p.drawText(QRectF(right - vroom, y0, vroom, _ROW_STEP),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       QtGui.QFontMetrics(p.font()).elidedText(
                           value, Qt.TextElideMode.ElideRight, int(vroom)))
            return y0 + _ROW_STEP

        def cell(label: str, value: str, x0: float, width: float, y0: float,
                 strong: bool = False) -> None:
            """两列网格里的一格：标签在上、数值在下，比单列窄一半但省一行。"""
            if y0 + _GRID_STEP > limit:
                return
            p.setFont(ui_font(9.5))
            p.setPen(theme.text3(0.8))
            p.drawText(QRectF(x0, y0, width, 11),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            p.setFont(ui_font(13 if strong else 11.5,
                              W.DemiBold if strong else W.Medium, num=True))
            p.setPen(theme.text() if strong else theme.text(0.88))
            p.drawText(QRectF(x0, y0 + 11, width, 15),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       QtGui.QFontMetrics(p.font()).elidedText(
                           value, Qt.TextElideMode.ElideRight, int(width)))

        y = section("基本信息", y)
        y = row("Provider", provider_full_name(s.provider_id), y)
        y = row("项目", s.project_path or "—", y)
        y = row("Session ID", _short_id(_session_id_of(s)), y)
        y = row("模型", s.model or "—", y)
        y = row("创建", _abs_time(s.started_at), y)
        y = row("最后活动", _abs_time(s.updated_at), y)

        # 工作目录单独一行：它最长，和标签挤在一行只能显示成 "D:\w…c"
        if y + 16.0 <= limit:
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3())
            p.drawText(QRectF(left, y, room, 14),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "目录")
            p.setFont(ui_font(10))
            p.setPen(theme.text3(0.85))
            p.drawText(QRectF(left, y + 14, room, 13),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       QtGui.QFontMetrics(p.font()).elidedText(
                           s.working_directory or "—", Qt.TextElideMode.ElideMiddle,
                           int(room)))
            y += 29.0

        y += 6.0
        y = section("Token 使用", y)
        usage = s.usage
        half = (room - 10.0) / 2.0

        def val(name: str):
            return fmt_tokens(None if usage is None else getattr(usage, name))

        if y + _GRID_STEP * 2 <= limit:
            cell("Input", val("input_tokens"), left, half, y)
            cell("Output", val("output_tokens"), left + half + 10.0, half, y)
            y += _GRID_STEP
        if y + _GRID_STEP <= limit:
            cell("Cache Read", val("cache_read_tokens"), left, half, y)
            cell("Cache Write", val("cache_write_tokens"), left + half + 10.0, half, y)
            y += _GRID_STEP
        y = row("Total", val("total_tokens"), y, strong=True)

        # ── 操作
        for i, (kind, glyph, text) in enumerate(self._ACTIONS):
            rect = QRectF(left, acts_top + i * 32.0, room, 26.0)
            enabled = has_dir or kind == "copy_id"
            self._acts.append((rect, kind, enabled))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.hover() if (enabled and i == self._hover) else theme.track())
            p.drawRoundedRect(rect, 8, 8)
            if not enabled:
                p.setOpacity(0.4)
            p.setFont(icon_font(12))
            p.setPen(theme.text2())
            p.drawText(QRectF(rect.left() + 9, rect.top(), 16, rect.height()),
                       Qt.AlignmentFlag.AlignCenter, glyph)
            p.setFont(ui_font(11.5))
            p.setPen(theme.text(0.9))
            label = "已复制" if self._flash == kind else text
            p.drawText(QRectF(rect.left() + 31, rect.top(), rect.width() - 40, rect.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            p.setOpacity(1.0)


class AgentPage(Page):
    key, glyph, title, height = "agent", G.CPU, "Agent", 620

    def __init__(self, ctx):
        super().__init__(ctx)
        self.service = AgentService()
        self._alive = True
        self._busy = False
        self._updated = 0.0
        self._round: RoundResult | None = None
        self._filter = 0
        self._sort_mode = 0
        self._sessions: list[AgentSession] = []
        self._selected_id = ""
        self._narrow = False

        # ── 标题行
        self.pill = _StatusPill()
        self.refresh_btn = IconButton(G.REFRESH, 28, 12, "刷新会话")
        self.refresh_btn.clicked.connect(self.refresh)
        self.header = QtWidgets.QWidget()
        self.header.setLayout(hbox(Label("Agent", 15, W.DemiBold), self.pill, None,
                                   self.refresh_btn))

        # ── 概览
        self.overview = _Overview()

        # ── 工具区：搜索独占一行，筛选与排序在第二行
        #    616 的展开宽度里，搜索框 + 三个 Provider 胶囊 + 排序挤在一行会把
        #    「DeepSeek Harness」压到排序控件底下（真机实测），所以拆两行。
        self.search = LineEdit("搜索会话、项目或目录")
        self.search.focus_wanted.connect(self._want_focus)
        self.search.textChanged.connect(self._on_search)
        self.providers = Segmented([name for name, _ in _PROVIDERS], height=26)
        self.providers.changed.connect(self._on_filter)
        self.sort = Combo(list(_SORTS), width=96)
        self.sort.changed.connect(self._on_sort)
        self.filters = QtWidgets.QWidget()
        self.filters.setLayout(hbox(self.providers, None, self.sort))
        self.tools = QtWidgets.QWidget()
        self.tools.setLayout(vbox(self.search, self.filters, spacing=6))

        self.status = Label("", 11, level=3)
        self.status.hide()

        # ── 左栏：会话卡片
        self.lst = AgentList()
        self.lst.picked.connect(self._on_pick)
        self.scroll = ScrollArea()
        self.scroll.inner.setLayout(vbox(self.lst, None))

        # ── 右栏：详情
        #  262 是「Input / Output 两列 + Cache Read / Cache Write 两列」不省略的下限：
        #  616 的内容宽里，列表留 344 仍能放下三行文字，所以这里取 262 而不是更宽。
        self.detail = AgentDetail()
        self.detail.setFixedWidth(262)
        self.detail.action.connect(self._on_action)

        self.body = QtWidgets.QWidget()
        self.body.setLayout(hbox((self.scroll, 1), self.detail, spacing=10))

        self.setLayout(vbox(self.header, self.overview, self.tools, self.status,
                            (self.body, 1)))
        self.destroyed.connect(self._on_destroyed)

    # ------------------------------------------------------------ 尺寸适配
    def resizeEvent(self, e):
        super().resizeEvent(e)
        width = e.size().width()
        # 双栏在 616 的展开宽度里刚好；再窄就把详情整栏收起来，
        # 只留列表 —— 反过来压列表宽度会让标题和目录全被省略号吃掉。
        narrow = width < 520
        if narrow != self._narrow:
            self._narrow = narrow
            self.detail.setVisible(not narrow)

    def _want_focus(self):
        # 岛可能是 None（测试里直接构造页面），不能无条件转发
        if self.island is not None:
            self.island.request_focus()

    # ------------------------------------------------------------ 刷新节流
    def _refresh_gap(self) -> int:
        """读 agent.refresh_s。< 0、非法、缺失一律回退 60；0 原样返回（只手动刷）。"""
        raw = cfg.get("agent.refresh_s")
        if raw is None:
            return 60
        try:
            gap = int(raw)
        except (TypeError, ValueError):
            return 60
        return gap if gap >= 0 else 60

    def on_show(self):
        super().on_show()
        gap = self._refresh_gap()
        if gap > 0 and (not self._updated or time.monotonic() - self._updated > gap):
            self.refresh()

    # ------------------------------------------------------------ 刷新
    def refresh(self):
        if not self._alive or self._busy:
            return
        if not self.service.refresh(self._render):
            return
        self._busy = True
        self.refresh_btn.setEnabled(False)

    def _on_filter(self, index: int):
        if index == self._filter:
            return
        self._filter = index
        self._paint()

    def _on_sort(self, index: int):
        self._sort_mode = index
        self._paint()

    def _on_search(self, _text: str):
        self._paint()

    # ------------------------------------------------------------ 渲染
    def _render(self, result: RoundResult) -> None:
        if not self._alive:
            return
        self._busy = False
        self._updated = time.monotonic()
        self.refresh_btn.setEnabled(True)
        self._round = result
        self._sessions = self.service.sort(result.sessions())
        self._sync_top(result)
        self._paint()

    def _sync_top(self, result: RoundResult) -> None:
        """顶部的状态胶囊与错误行。"""
        errors = result.errors()
        if errors:
            text = "、".join(f"{provider_label(k)} {v}" for k, v in errors.items())
            self.status.setText(text)
            self.status.show()
        else:
            self.status.hide()

        if result.all_uninstalled():
            self.pill.set_state("未检测到", "warn")
        elif errors and len(errors) >= max(1, result.expected):
            self.pill.set_state("读取失败", "bad")
        elif errors:
            self.pill.set_state("部分异常", "warn")
        else:
            self.pill.set_state("运行正常", "ok")

        active = sum(1 for s in self._sessions if s.status == STATUS_ACTIVE)
        providers = len({s.provider_id for s in self._sessions})
        self.overview.set_counts(active, len(self._sessions), providers)

    def _visible(self) -> list[AgentSession]:
        rows = self._sessions
        pid = _PROVIDERS[self._filter][1]
        if pid:
            rows = [s for s in rows if s.provider_id == pid]
        query = self.search.text().strip().lower()
        if query:
            rows = [s for s in rows if query in _haystack(s)]
        if self._sort_mode == 1:
            rows = sorted(rows, key=lambda s: (s.title or "").lower())
        return self._truncate(rows)

    def _truncate(self, rows: list[AgentSession]) -> list[AgentSession]:
        # 不能用 `or 60`：那样配置写成 0 会被悄悄换成 60，跟「显式关掉」的语义打架
        raw = cfg.get("agent.max_sessions")
        try:
            limit = int(raw) if raw is not None else 60
        except (TypeError, ValueError):
            limit = 60
        limit = max(1, limit)
        if len(rows) <= limit:
            return rows
        head = rows[:limit]
        # 截断时每个还有会话的 Provider 至少留一条。否则用得多的那家会把另一家整块
        # 挤到上限之外 —— 实测 81 条里 79 条是 DSH，Claude 那 2 条全被切掉，
        # 页面上看起来就像根本不支持 Claude。
        covered = {s.provider_id for s in head}
        promoted = []
        for s in rows:                      # 已排序，每家第一条就是它最近的一条
            if s.provider_id in covered:
                continue
            covered.add(s.provider_id)
            promoted.append(s)
        if not promoted:
            return head
        keep = {id(s) for s in promoted}
        budget = max(0, limit - len(promoted))
        out = []
        taken = 0
        for s in rows:                      # 再走一遍，保住「运行中优先 + 最近活动」的顺序
            if id(s) in keep:
                out.append(s)
            elif taken < budget:
                out.append(s)
                taken += 1
        return out

    def _empty_text(self) -> str:
        """空态文案。几种情形互斥，按优先级第一个命中者胜。"""
        if not self.service.enabled():
            return "没有启用任何 Provider，请到设置页开启"
        result = self._round
        if result is not None:
            errors = result.errors()
            if result.all_uninstalled():
                return "没有检测到 Claude Code 或 DeepSeek Harness"
            if errors and len(errors) >= max(1, result.expected):
                return "读取失败"
            if not errors and result.installed_any() and not result.sessions():
                return "还没有会话记录"
        if self._sessions:
            return "没有符合条件的会话"
        return "还没有会话记录"

    def _selected(self) -> AgentSession | None:
        if not self._selected_id:
            return None
        for s in self._sessions:
            if s.id == self._selected_id:
                return s
        return None

    def _paint(self) -> None:
        if not self._alive:
            return
        rows = self._visible()
        # 选中项被筛掉 / 刷新后消失时，落到第一条可见会话上（详情栏不留空）
        if rows:
            if not self._selected_id or not any(s.id == self._selected_id for s in rows):
                self._selected_id = rows[0].id
        else:
            self._selected_id = ""
        self.lst.sel_id = self._selected_id
        self.lst.set_rows(rows, self._empty_text())
        self.detail.set_session(self._selected())

    # ------------------------------------------------------------ 交互
    def _on_pick(self, session: AgentSession):
        self._selected_id = session.id
        self.lst.sel_id = self._selected_id
        self.lst.set_rows(self._visible(), self._empty_text())
        self.detail.set_session(session)

    def _on_action(self, kind: str):
        s = self._selected()
        if s is None:
            return
        if kind == "copy_id":
            QtWidgets.QApplication.clipboard().setText(_session_id_of(s))
            self.detail.flash(kind)
            return
        path = s.working_directory or ""
        if not path:
            return
        if kind == "copy_dir":
            QtWidgets.QApplication.clipboard().setText(path)
            self.detail.flash(kind)
            return
        if kind == "open_dir":
            if os.path.isdir(path):
                bg.launch(path)
            else:
                self.status.setText("目录不存在：" + path)
                self.status.show()

    # ------------------------------------------------------------ 生命周期
    def close(self) -> bool:
        if not self._alive:
            return True
        self._alive = False
        self.service.close()
        return True

    def _on_destroyed(self, *_obj) -> None:
        """destroyed 兜底：只改标志、只关服务，不读任何 Qt 属性。"""
        self._alive = False
        self.service.close()
