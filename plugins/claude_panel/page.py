# -*- coding: utf-8 -*-
"""ClaudePanelPage：导航页「Claude Code」（设计稿 §17 仪表盘规格，双视图）。

**仪表盘**（默认入口）：KPI 三卡（等待处理是锚点卡）→ 运行态势（状态分布 +
活动趋势图，趋势只画真实 Hook 历史的分时桶，样本不足不出图）→ 重点关注
（权限等待是唯一主卡，其余等待降级为紧凑行）→ 正在工作 + 活动时间线双列 →
最近会话摘要（「查看全部」跳会话管理）。**会话管理**：原三组会话卡列表完整
保留（在等你 / 近期活动 / 本轮已结束 + 引导横幅 + 诊断卡），全部既有能力不
降级。两视图共享同一次 rebuild() 数据快照（§17.8：不复制两套状态、不重复起
扫描）。

全部颜色走 floatisle.ui.theme 的 8 套色板 token，不自造色；状态色映射：权限
等待 = theme.up()（沿用本页既有约定），等待输入/补充信息 = theme.accent，
本轮结束 = text2，未知/未关联 = text3。卡片四层（§17.4）不变：状态图标 +
标题 + 相对时间 / cwd 尾段 / 状态说明 / 操作区；等待卡带回复行（§8.2：失败
必保输入）。点击卡片主体展开事件详情（§17.7 就地展开）。
"""
from __future__ import annotations

import os
import time

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.ui.pages.base import Page
from floatisle.ui.theme import G, W, icon_font, theme, ui_font
from floatisle.ui.widgets import (Hoverable, IconButton, Label, LineEdit, PillButton,
                                  ScrollArea, Segmented, painter)

from . import events as ev_mod
from . import hookconfig, paths, state as st_mod, terminal
from .service import ENDED_GROUP_TTL_S

Qt = QtCore.Qt

PAGE_HEIGHT = 620
FALLBACK_SESSIONS = 12          # 未装 hooks 时「近期活动」兜底展示的会话数
NO_TITLE = "未命名会话"
UNKNOWN_CWD = "工作目录未知"
TREND_HOURS = 6                 # 活动趋势图覆盖的窗口（小时）
TIMELINE_MAX = 8                # 活动时间线最多展示的事件条数
FOCUS_ROW_MAX = 6               # 重点关注区除主卡外最多几行紧凑等待
RECENT_MAX = 5                  # 最近会话摘要条数
UNKNOWN_WINDOW_S = 24 * 3600.0  # 「未知」统计只看 24h 内更新过的会话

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
#: 紧凑行 / 摘要行用的短状态词（§17.7）
STATE_SHORT = {
    st_mod.ST_WAITING_PERMISSION: "等待权限",
    st_mod.ST_WAITING_INPUT: "等待输入",
    st_mod.ST_WAITING_ELICITATION: "补充信息",
    st_mod.ST_RESPONSE_ENDED: "本轮结束",
    st_mod.ST_ACTIVE_RECENTLY: "活动中",
    st_mod.ST_UNKNOWN: "会话",
}
#: 状态 → 语义色键（theme token 映射，见模块 docstring）
STATE_COLOR = {
    st_mod.ST_WAITING_PERMISSION: "perm",
    st_mod.ST_WAITING_INPUT: "input",
    st_mod.ST_WAITING_ELICITATION: "input",
    st_mod.ST_RESPONSE_ENDED: "ended",
    st_mod.ST_ACTIVE_RECENTLY: "input",
    st_mod.ST_UNKNOWN: "other",
}

PRIORITY = {
    st_mod.ST_WAITING_PERMISSION: 3,
    st_mod.ST_WAITING_ELICITATION: 2,
    st_mod.ST_WAITING_INPUT: 1,
}

#: 历史事件 → 时间线条目（文案, 色键）；未列出的类型归「其他通知」
TIMELINE_LABEL = {
    ("notification", ev_mod.WAITING_PERMISSION): ("权限等待", "perm"),
    ("notification", ev_mod.WAITING_INPUT): ("等待输入", "input"),
    ("notification", ev_mod.WAITING_ELICITATION): ("补充信息", "input"),
    ("stop", ""): ("本轮结束", "ended"),
    ("user_input", ""): ("新一轮活动", "input"),
}


def semantic_color(key: str) -> QtGui.QColor:
    """色键 → 主题 token 色。只在插件内做映射，不扩张主题体系（§17.10）。"""
    if key == "perm":
        return theme.up()
    if key in ("input",):
        return theme.accent
    if key == "ended":
        return theme.text2()
    return theme.text3()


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


def _elided(text: str, px: float, width: float, weight=W.Normal) -> str:
    """paintEvent 里没有 layout 帮忙，长文本自己截断（§17.11）。"""
    fm = QtGui.QFontMetrics(ui_font(px, weight))
    return fm.elidedText(str(text or ""), Qt.TextElideMode.ElideRight,
                         max(10.0, width))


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


class KpiCard(Hoverable):
    """KPI 指标卡（§17.3）：数字是视觉焦点，标签与口径注释次之。

    `anchor=True` 的卡（等待处理）做视觉锚点：语义色描边 + 淡色底，子行显示
    重点细分（如「其中 1 项等待权限确认」）。`spark` 只画真实历史分时计数，
    没有可靠样本就不画（§17.3：不伪造趋势）。
    """

    def __init__(self, caption: str, anchor: bool = False, parent=None):
        super().__init__(parent)
        self._caption = caption
        self._n = 0
        self._sub = ""
        self._hint = ""
        self._anchor = anchor
        self._spark: list[int] | None = None
        self.setMinimumHeight(88)
        self.setMinimumWidth(150)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)

    def set_count(self, n: int) -> None:
        n = int(n)
        if n != self._n:
            self._n = n
            self.update()

    def set_sub(self, text: str) -> None:
        if text != self._sub:
            self._sub = text
            self.update()

    def set_hint(self, text: str) -> None:
        if text != self._hint:
            self._hint = text
            self.update()

    def set_spark(self, values: list[int] | None) -> None:
        """真实分时事件计数（旧→新）。None 或全零都不画。"""
        v = list(values or [])
        self._spark = v if v and any(x for x in v) else None
        self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        ink = semantic_color("perm") if self._anchor else theme.text()
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.72 + 0.4 * self._hover.x))
        p.drawRoundedRect(r, 12, 12)
        if self._anchor:
            c = semantic_color("perm")
            c.setAlphaF(0.10)
            p.setBrush(c)
            p.drawRoundedRect(r, 12, 12)
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            pen = QtGui.QPen(semantic_color("perm"), 1.3)
            p.setPen(pen)
            p.drawRoundedRect(r, 12, 12)
            # 左侧强调条（对齐已确认原型的「锚点卡」气质）
            bar = QtCore.QRectF(r.x() + 6, r.y() + 12, 3, r.height() - 24)
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(semantic_color("perm"))
            p.drawRoundedRect(bar, 1.5, 1.5)
        # 标签
        p.setFont(ui_font(11))
        p.setPen(theme.text2())
        p.drawText(QtCore.QRectF(r.x() + 16, r.y() + 8, r.width() - 28, 16),
                   QtCore.Qt.AlignmentFlag.AlignLeft, self._caption)
        # 数字（视觉焦点）
        p.setFont(ui_font(26, W.DemiBold, num=True))
        p.setPen(ink if self._n else theme.text2())
        p.drawText(QtCore.QRectF(r.x() + 16, r.y() + 24, r.width() - 28, 34),
                   QtCore.Qt.AlignmentFlag.AlignLeft, str(self._n))
        # 子行（锚点卡的细分）
        y = r.y() + 58
        if self._sub:
            p.setFont(ui_font(10, W.Medium))
            p.setPen(semantic_color("perm") if self._anchor else theme.text2())
            p.drawText(QtCore.QRectF(r.x() + 16, y, r.width() - 28, 14),
                       QtCore.Qt.AlignmentFlag.AlignLeft,
                       _elided(self._sub, 10, r.width() - 30, W.Medium))
            y += 14
        # 口径注释
        if self._hint:
            p.setFont(ui_font(9.5))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(r.x() + 16, y, r.width() - 28, 13),
                       QtCore.Qt.AlignmentFlag.AlignLeft,
                       _elided(self._hint, 9.5, r.width() - 30))
        # 迷你趋势线（数字行右侧，真实数据；别压到下面的口径注释）
        if self._spark:
            vals = self._spark[-8:]
            w, h = 64.0, 16.0
            x0, y0 = r.right() - w - 14, r.y() + 30
            mx = max(vals) or 1
            pts = []
            n = len(vals)
            for i, v in enumerate(vals):
                px = x0 + (w * i / max(1, n - 1))
                py = y0 + h - (h - 2) * (v / mx) - 1
                pts.append(QtCore.QPointF(px, py))
            pen = QtGui.QPen(semantic_color("input"), 1.5)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawPolyline(QtGui.QPolygonF(pts))


class DistCard(Hoverable):
    """会话状态分布卡（§17.4A）：圆角水平分布条 + 图例 + 口径说明。

    分类来自真实会话状态，未知不摊入其他状态；总数与参与统计的会话集合一致。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._counts = {"等待": 0, "活动中": 0, "已结束": 0, "未知": 0}
        self._perm_n = 0
        self._total = 0
        self.setFixedHeight(64)
        # 纵向必须是 Fixed：Expanding 会让布局把整页剩余高度都塞给这张卡，
        # 空态时变成一大条白板（用户反馈）。
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)

    def set_counts(self, waiting: int, perm_n: int, active: int,
                   ended: int, unknown: int) -> None:
        self._counts = {"等待": int(waiting), "活动中": int(active),
                        "已结束": int(ended), "未知": int(unknown)}
        self._perm_n = int(perm_n)
        self._total = int(waiting) + int(active) + int(ended) + int(unknown)
        self.setFixedHeight(118 if self._total else 64)
        self.update()

    def _seg_color(self, label: str) -> QtGui.QColor:
        if label == "等待":
            return semantic_color("perm")
        if label == "活动中":
            return semantic_color("input")
        if label == "已结束":
            return semantic_color("ended")
        return theme.text3(0.8)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.72 + 0.4 * self._hover.x))
        p.drawRoundedRect(r, 12, 12)
        p.setFont(ui_font(12.5, W.DemiBold))
        p.setPen(theme.text())
        p.drawText(QtCore.QRectF(r.x() + 14, r.y() + 10, r.width() - 28, 18),
                   QtCore.Qt.AlignmentFlag.AlignLeft, "运行态势")
        if self._total == 0:
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(r.x() + 14, r.y() + 32, r.width() - 28, 20),
                       QtCore.Qt.AlignmentFlag.AlignLeft,
                       _elided("暂无会话数据：有会话或 Hooks 事件后展示分布",
                               10.5, r.width() - 30))
            return
        # 分布条
        bar = QtCore.QRectF(r.x() + 14, r.y() + 36, r.width() - 28, 10)
        p.setBrush(theme.track())
        p.drawRoundedRect(bar, 5, 5)
        x = bar.x()
        total = max(1, self._total)
        for label, n in self._counts.items():
            w = bar.width() * n / total
            if n and w > 0.5:
                seg = QtCore.QRectF(x, bar.y(), w, bar.height())
                p.setBrush(self._seg_color(label))
                p.drawRoundedRect(seg, 5, 5)
            x += w
        # 图例（两列）
        p.setFont(ui_font(10.5))
        lx, ly = r.x() + 14, r.y() + 56
        col_w = (r.width() - 28) / 2.0
        for i, (label, n) in enumerate(self._counts.items()):
            cx = lx + col_w * (i % 2)
            cy = ly + 17 * (i // 2)
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(self._seg_color(label))
            p.drawRoundedRect(QtCore.QRectF(cx, cy + 3, 8, 8), 2, 2)
            p.setFont(ui_font(10.5))
            p.setPen(theme.text2())
            p.drawText(QtCore.QRectF(cx + 13, cy, col_w - 13, 14),
                       QtCore.Qt.AlignmentFlag.AlignLeft,
                       "%s %d" % (label, n))
        # 口径说明
        p.setFont(ui_font(9.5))
        p.setPen(theme.text3())
        note = "「未知」= 无近期活动且无 Hook 关联，不摊入其他状态"
        if self._perm_n:
            note = "等待中 %d 项为权限确认 · " % self._perm_n + note
        p.drawText(QtCore.QRectF(r.x() + 14, r.bottom() - 22, r.width() - 28, 14),
                   QtCore.Qt.AlignmentFlag.AlignLeft,
                   _elided(note, 9.5, r.width() - 30))


class TrendCard(Hoverable):
    """活动趋势卡（§17.4B）：真实 Hook 事件量的分时折线/面积图。

    样本不足或 Hooks 未安装时显示空态说明，不补零伪造完整曲线。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._values: list[int] | None = None
        self._labels: list[str] = []
        self._empty_text = ""
        self.setFixedHeight(64)
        # 同 DistCard：纵向 Fixed，避免空态被布局撑成大白条
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)

    def set_series(self, values: list[int] | None, labels: list[str]) -> None:
        self._values = list(values) if values is not None else None
        self._labels = list(labels)
        self.setFixedHeight(118 if self._values is not None else 64)
        self.update()

    def set_empty(self, text: str) -> None:
        if text != self._empty_text:
            self._empty_text = text
            self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.72 + 0.4 * self._hover.x))
        p.drawRoundedRect(r, 12, 12)
        p.setFont(ui_font(12.5, W.DemiBold))
        p.setPen(theme.text())
        p.drawText(QtCore.QRectF(r.x() + 14, r.y() + 10, r.width() - 28, 18),
                   QtCore.Qt.AlignmentFlag.AlignLeft, "活动趋势")
        if self._values is None:
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(r.x() + 14, r.y() + 32, r.width() - 28, 20),
                       QtCore.Qt.AlignmentFlag.AlignLeft,
                       _elided(self._empty_text or "积累更多活动后将在这里显示趋势",
                               10.5, r.width() - 30))
            return
        plot = QtCore.QRectF(r.x() + 14, r.y() + 34, r.width() - 28,
                             r.height() - 62)
        # 网格
        p.setPen(QtGui.QPen(theme.track(), 1.0))
        for fy in (0.25, 0.55, 0.85):
            y = plot.y() + plot.height() * fy
            p.drawLine(QtCore.QPointF(plot.x(), y),
                       QtCore.QPointF(plot.right(), y))
        vals = self._values
        n = len(vals)
        mx = max(vals) or 1
        # 均匀落在横轴上；全零时线贴底（真实零，不是伪造曲线）
        pts = []
        for i, v in enumerate(vals):
            px = plot.x() + plot.width() * (i / max(1, n - 1))
            py = plot.bottom() - (plot.height() - 4) * (v / mx)
            pts.append(QtCore.QPointF(px, py))
        accent = semantic_color("input")
        # 面积
        area = QtGui.QPolygonF(pts)
        area.append(QtCore.QPointF(plot.right(), plot.bottom()))
        area.append(QtCore.QPointF(plot.x(), plot.bottom()))
        g = QtGui.QLinearGradient(plot.x(), plot.y(), plot.x(), plot.bottom())
        gc = QtGui.QColor(accent)
        gc.setAlphaF(0.20)
        g.setColorAt(0.0, gc)
        gc2 = QtGui.QColor(accent)
        gc2.setAlphaF(0.0)
        g.setColorAt(1.0, gc2)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawPolygon(area)
        # 折线 + 末点
        pen = QtGui.QPen(accent, 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawPolyline(QtGui.QPolygonF(pts))
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawEllipse(pts[-1], 3.0, 3.0)
        # 时间轴标签（首/中/尾）
        p.setFont(ui_font(9))
        p.setPen(theme.text3())
        if self._labels:
            for idx, align in ((0, QtCore.Qt.AlignmentFlag.AlignLeft),
                               (n // 2, QtCore.Qt.AlignmentFlag.AlignCenter),
                               (n - 1, QtCore.Qt.AlignmentFlag.AlignRight)):
                if 0 <= idx < len(self._labels):
                    p.drawText(QtCore.QRectF(plot.x(), plot.bottom() + 4,
                                             plot.width(), 13), align,
                               self._labels[idx])


class HooksPill(QtWidgets.QWidget):
    """Hooks 连接状态胶囊（§17.9）：文案必须区分已安装/未安装/检测异常。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = "Hooks 未安装"
        self._color: QtGui.QColor = theme.text3()
        self.setFixedHeight(22)
        self.setMinimumWidth(96)

    def set_state(self, text: str, color: QtGui.QColor) -> None:
        self._text = text
        self._color = QtGui.QColor(color)
        fm = QtGui.QFontMetrics(ui_font(10.5))
        self.setFixedWidth(fm.horizontalAdvance(text) + 34)
        self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(r, 11, 11)
        p.setBrush(self._color)
        p.drawEllipse(QtCore.QRectF(r.x() + 10, r.center().y() - 3, 6, 6))
        p.setFont(ui_font(10.5))
        p.setPen(theme.text2())
        p.drawText(QtCore.QRectF(r.x() + 20, r.y(), r.width() - 24, r.height()),
                   QtCore.Qt.AlignmentFlag.AlignVCenter, self._text)


class TagPill(QtWidgets.QWidget):
    """紧凑等待行的状态小胶囊（不只靠颜色表达，§17.11）。"""

    def __init__(self, text: str, color_key: str, parent=None):
        super().__init__(parent)
        self._text = text
        self._color = semantic_color(color_key)
        fm = QtGui.QFontMetrics(ui_font(9.5, W.Medium))
        self.setFixedSize(fm.horizontalAdvance(text) + 16, 17)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        c = QtGui.QColor(self._color)
        c.setAlphaF(0.16)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(r, 8, 8)
        p.setFont(ui_font(9.5, W.Medium))
        p.setPen(self._color)
        p.drawText(r, QtCore.Qt.AlignmentFlag.AlignCenter, self._text)


class WaitRow(Hoverable):
    """重点关注区的紧凑等待行（§17.5）：主操作「去处理」，次级弱化。"""

    act = QtCore.Signal(str, str, str)      # (action, key, reply_text)

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        self.item = item
        color_key = STATE_COLOR.get(item.get("state") or "", "other")
        self.tag = TagPill(STATE_SHORT.get(item.get("state") or "", "等待"),
                           color_key)
        self.title = Label(item.get("title") or NO_TITLE, 12, W.DemiBold)
        # 行内只放短信息：长 status_line 挤占按钮宽度（§17.5 行高有限）
        self.rel = Label(fmt_rel(item.get("updated_ms") or 0), 10, level=3, num=True)
        self.go_btn = PillButton("去处理", height=24)
        self.go_btn.clicked.connect(lambda: self.act.emit("go", self.item["key"], ""))
        self.later_btn = PillButton("稍后", height=24)
        self.later_btn.clicked.connect(
            lambda: self.act.emit("snooze", self.item["key"], ""))
        self.setLayout(_hbox(self.tag, self.title, self.rel, None,
                             self.go_btn, self.later_btn,
                             spacing=8, margins=(10, 4, 8, 4)))
        self.setFixedHeight(40)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 0, -1, -1)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.55 + 0.5 * self._hover.x))
        p.drawRoundedRect(r, 10, 10)


class CompactList(QtWidgets.QWidget):
    """「正在工作」/「最近会话」的紧凑摘要列表（§17.7，paint 自绘）。

    `rows` 每项：title / path / state / rel / color_key / item；行可点，
    row_clicked(item) 供「去处理」直达。空列表由父级显示空态。
    """

    row_clicked = QtCore.Signal(dict)

    ROW_H = 30

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []

    def set_rows(self, rows: list[dict]) -> None:
        self._rows = list(rows)
        self.setFixedHeight(6 + self.ROW_H * max(1, len(self._rows)))
        self.update()

    def _row_at(self, y: int) -> int:
        i = int((y - 3) // self.ROW_H)
        return i if 0 <= i < len(self._rows) else -1

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            i = self._row_at(int(e.position().y()))
            if i >= 0:
                self.row_clicked.emit(self._rows[i]["item"])
                return
        super().mouseReleaseEvent(e)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = self.rect()
        if not self._rows:
            return
        col_t = r.width() * 0.42              # 路径列起点
        col_s = r.width() - 132               # 状态列起点
        p.setFont(ui_font(9.5))
        for i, row in enumerate(self._rows):
            y = 3 + i * self.ROW_H
            cy = y + self.ROW_H / 2
            # 状态点
            c = semantic_color(row.get("color_key") or "other")
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawEllipse(QtCore.QRectF(r.x() + 4, cy - 3, 6, 6))
            # 标题
            p.setFont(ui_font(11.5, W.DemiBold))
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(r.x() + 16, y, col_t - 20, self.ROW_H),
                       QtCore.Qt.AlignmentFlag.AlignVCenter,
                       _elided(row.get("title") or NO_TITLE, 11.5,
                               col_t - 24, W.DemiBold))
            # 路径尾段
            p.setFont(ui_font(10))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(col_t, y, col_s - col_t - 6, self.ROW_H),
                       QtCore.Qt.AlignmentFlag.AlignVCenter,
                       _elided(row.get("path") or "", 10, col_s - col_t - 10))
            # 状态词 + 相对时间
            p.setFont(ui_font(10))
            p.setPen(theme.text2())
            p.drawText(QtCore.QRectF(col_s, y, 60, self.ROW_H),
                       QtCore.Qt.AlignmentFlag.AlignVCenter,
                       _elided(row.get("state") or "", 10, 58))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(r.right() - 68, y, 64, self.ROW_H),
                       QtCore.Qt.AlignmentFlag.AlignRight
                       | QtCore.Qt.AlignmentFlag.AlignVCenter,
                       _elided(row.get("rel") or "", 10, 62))
            if i < len(self._rows) - 1:
                p.setPen(QtGui.QPen(theme.track(), 1.0))
                p.drawLine(QtCore.QPointF(r.x() + 16, y + self.ROW_H),
                           QtCore.QPointF(r.right() - 4, y + self.ROW_H))


class TimelineCard(QtWidgets.QWidget):
    """活动时间线（§17.6）：真实 Hook 事件流，竖轴圆点，只读不改状态机。"""

    ROW_H = 34

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []

    def set_rows(self, rows: list[dict]) -> None:
        self._rows = list(rows)[:TIMELINE_MAX]
        self.setFixedHeight(10 + self.ROW_H * max(1, len(self._rows)))
        self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = self.rect()
        if not self._rows:
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3())
            p.drawText(r.adjusted(14, 8, -10, -4),
                       QtCore.Qt.AlignmentFlag.AlignLeft
                       | QtCore.Qt.AlignmentFlag.AlignVCenter,
                       "暂无 Hook 事件")
            return
        dot_x = r.x() + 16
        # 贯穿竖线
        p.setPen(QtGui.QPen(theme.track(), 2.0))
        p.drawLine(QtCore.QPointF(dot_x, r.y() + 12),
                   QtCore.QPointF(dot_x, 3 + len(self._rows) * self.ROW_H))
        for i, row in enumerate(self._rows):
            y = 3 + i * self.ROW_H
            cy = y + self.ROW_H / 2
            c = semantic_color(row.get("color_key") or "other")
            # 空心圆点（未关联用灰色，§17.6）
            p.setBrush(theme.card(0.9))
            p.setPen(QtGui.QPen(c, 2.2))
            p.drawEllipse(QtCore.QPointF(dot_x, cy), 4.0, 4.0)
            # 事件文案 + 会话标识
            p.setFont(ui_font(11, W.Medium))
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(dot_x + 14, y + 2, r.width() - 130, 16),
                       QtCore.Qt.AlignmentFlag.AlignVCenter,
                       _elided(row.get("title") or "", 11, r.width() - 146,
                               W.Medium))
            p.setFont(ui_font(9.5))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(dot_x + 14, y + 17, r.width() - 130, 13),
                       QtCore.Qt.AlignmentFlag.AlignVCenter,
                       _elided(row.get("sub") or "", 9.5, r.width() - 146))
            # 时间
            p.setFont(ui_font(9.5))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(r.right() - 58, y, 54, self.ROW_H),
                       QtCore.Qt.AlignmentFlag.AlignRight
                       | QtCore.Qt.AlignmentFlag.AlignVCenter,
                       row.get("when") or "")


class SessionCard(Hoverable):
    """会话卡（§17.4，重点关注的权限主卡 + 会话管理列表共用）。`item` 是页面 view-model 的 dict。"""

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
    """导航页：Claude Code 会话与等待事件（仪表盘 + 会话管理双视图）。"""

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

        # ------------------------------------------------------------ 头部
        self.hooks_pill = HooksPill()
        self.sync_label = Label("本机会话", 10.5, level=3)
        self.refresh_btn = IconButton(G.REFRESH, 28, 12, "刷新会话")
        self.refresh_btn.clicked.connect(self._on_refresh)
        self.more_btn = IconButton(G.GEAR, 28, 12, "更多")
        self.more_btn.clicked.connect(self._show_menu)
        title_row = QtWidgets.QWidget()
        title_row.setLayout(_hbox(Label("Claude Code", 15, W.DemiBold),
                                  self.hooks_pill, None,
                                  self.sync_label, self.refresh_btn, self.more_btn,
                                  spacing=8, margins=(0, 0, 0, 0)))
        subtitle = Label("会话与等待事件 · Hooks 实时 + transcript 兜底", 10.5, level=3)
        header = QtWidgets.QWidget()
        header.setLayout(_vbox(title_row, subtitle, spacing=1))

        self.view_seg = Segmented(["仪表盘", "会话管理"], height=26)
        self.view_seg.changed.connect(self._switch_view)
        self.feedback = Label("", 11, level=2)
        self.feedback.hide()

        # ------------------------------------------------------------ 仪表盘
        self.kpi_wait = KpiCard("等待处理", anchor=True)
        self.kpi_act = KpiCard("运行中 / 近期活动")
        self.kpi_end = KpiCard("近期响应结束")
        kpis = QtWidgets.QWidget()
        kpis.setLayout(_hbox(self.kpi_wait, self.kpi_act, self.kpi_end,
                             spacing=8, margins=(0, 0, 0, 0)))
        kpis.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                           QtWidgets.QSizePolicy.Policy.Maximum)

        # 运行态势：两张卡并排；只一张有数据时独占整行；都没数据整段隐藏
        self.dist_card = DistCard()
        self.trend_card = TrendCard()
        self.dist_box = _CardBox(self.dist_card)
        self.trend_box = _CardBox(self.trend_card)
        situation = QtWidgets.QWidget()
        situation.setLayout(_hbox(self.dist_box, self.trend_box,
                                  spacing=8, margins=(0, 0, 0, 0)))
        situation.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                                QtWidgets.QSizePolicy.Policy.Maximum)
        self.situation_row = situation

        # 重点关注：主卡（权限）+ 紧凑等待行 + 空态
        self.focus_head = self._section_head("重点关注",
                                             "按优先级：权限 > 等待输入 > 其他")
        self.focus_primary = QtWidgets.QWidget()     # 权限等待主卡（SessionCard）
        self.focus_rows = QtWidgets.QWidget()        # 其余等待：紧凑行
        self.focus_empty = Label("当前没有需要处理的会话", 11, level=3)
        self.focus_empty.hide()
        focus_section = QtWidgets.QWidget()
        focus_section.setLayout(_vbox(self.focus_head, self.focus_primary,
                                      self.focus_rows, self.focus_empty,
                                      spacing=8, margins=(0, 0, 0, 0)))
        focus_section.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                                    QtWidgets.QSizePolicy.Policy.Maximum)
        self.focus_section = focus_section

        # 正在工作 + 活动时间线：各自空则整卡隐藏，双空整段隐藏
        self.work_list = CompactList()
        self.work_list.row_clicked.connect(self._go)
        self.timeline_card = TimelineCard()
        self.work_box = _CardBox(_section_in_card("正在工作", self.work_list))
        self.timeline_box = _CardBox(self.timeline_card)
        two_col = QtWidgets.QWidget()
        two_col.setLayout(_hbox(self.work_box, self.timeline_box,
                                spacing=8, margins=(0, 0, 0, 0)))
        two_col.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                              QtWidgets.QSizePolicy.Policy.Maximum)
        self.two_col = two_col

        # 最近会话摘要（空则整段隐藏）
        self.view_all_btn = PillButton("查看全部", height=22)
        self.view_all_btn.clicked.connect(lambda: self._switch_view(1))
        self.recent_head = QtWidgets.QWidget()
        self.recent_head.setLayout(_hbox(self._section_head("最近会话", ""), None,
                                         self.view_all_btn, spacing=8,
                                         margins=(0, 0, 0, 0)))
        self.recent_list = CompactList()
        self.recent_list.row_clicked.connect(self._recent_go)
        recent_section = QtWidgets.QWidget()
        recent_section.setLayout(_vbox(self.recent_head, self.recent_list,
                                       spacing=6, margins=(0, 0, 0, 0)))
        recent_section.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                                     QtWidgets.QSizePolicy.Policy.Maximum)
        self.recent_section = recent_section

        self.dash_hint = Label("", 10.5, level=3, wrap=True)
        self.dash_hint.hide()
        self.dash_empty = Label("", 11.5, level=2, wrap=True)

        dash = QtWidgets.QWidget()
        # 末尾 stretch 兜住剩余高度：行与行之间不再被布局塞出空带
        dash.setLayout(_vbox(kpis, self.situation_row, self.focus_section,
                             self.two_col, self.recent_section,
                             self.dash_empty, self.dash_hint, None,
                             spacing=10, margins=(0, 0, 12, 0)))

        # ------------------------------------------------------------ 会话管理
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

        manage = QtWidgets.QWidget()
        manage.setLayout(_vbox(self.guide, self.wait_head, self.wait_body,
                               self.act_head, self.act_body, self.end_head,
                               self.end_body, self.diag_wrap, self.empty, None,
                               spacing=6, margins=(0, 0, 12, 0)))

        # ------------------------------------------------------------ 组装
        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(dash)               # index 0：仪表盘（默认）
        self.stack.addWidget(manage)             # index 1：会话管理
        scroll = ScrollArea()
        scroll.inner.setLayout(_vbox(self.stack, None, spacing=0, margins=(0, 0, 0, 0)))
        self.scroll = scroll

        self.setLayout(_vbox(header, self.view_seg, self.feedback, scroll, spacing=8,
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

    def _switch_view(self, index: int) -> None:
        self.stack.setCurrentIndex(1 if int(index) else 0)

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

    # ------------------------------------------------------------ 仪表盘数据
    def _trend_series(self) -> tuple[list[int] | None, list[str]]:
        """真实 Hook 历史的分时事件计数（§17.3：只用本地真实历史）。

        → (values 旧→新, labels)。Hooks 未消费过任何事件时 values 为 None
        （不绘制），样本不足由调用方以空态呈现。
        """
        panel = self._panel
        if panel is None:
            return None, []
        hist = panel.hooks.store.history_lines
        now = st_mod.now_ms()
        buckets = [0] * TREND_HOURS
        for row in hist:
            try:
                ts = int(row.get("arrived_ms") or row.get("ts_ms") or 0)
            except (TypeError, ValueError):
                continue
            if ts <= 0:
                continue
            age_h = (now - ts) / 3600000.0
            if age_h < 0 or age_h >= TREND_HOURS:
                continue
            buckets[TREND_HOURS - 1 - int(age_h)] += 1
        labels = []
        for i in range(TREND_HOURS):
            offset_min = (TREND_HOURS - 1 - i) * 60
            try:
                labels.append(time.strftime("%H:%M", time.localtime(
                    now / 1000 - offset_min * 60)))
            except (OSError, ValueError, OverflowError):
                labels.append("")
        return buckets, labels

    def _timeline_rows(self) -> list[dict]:
        """最近 Hook 事件 → 时间线行（不含 message，§17.6 只读呈现）。"""
        panel = self._panel
        if panel is None:
            return []
        store = panel.hooks.store
        rows = []
        for rec in reversed(store.history_lines[-TIMELINE_MAX:]):
            etype = rec.get("event_type") or ""
            ntype = rec.get("notification_type") or ""
            label, color_key = TIMELINE_LABEL.get((etype, ntype)) \
                or TIMELINE_LABEL.get((etype, ""), ("通知", "other"))
            sid = rec.get("session_id") or ""
            sub = ""
            if not sid:
                sub = "未关联会话"
            else:
                meta = self._session_meta(sid)
                if meta is not None and meta.title:
                    sub = meta.title
                else:
                    sess = store.sessions.get(sid) or {}
                    cwd = sess.get("cwd") or rec.get("cwd") or ""
                    sub = os.path.basename(str(cwd).rstrip("\\/")) or sid[:10]
            try:
                ts = int(rec.get("arrived_ms") or rec.get("ts_ms") or 0)
                when = time.strftime("%H:%M", time.localtime(ts / 1000)) if ts else "—"
            except (OSError, ValueError, OverflowError):
                when = "—"
            rows.append({"title": label, "sub": sub, "when": when,
                         "color_key": color_key})
        return rows

    def _unknown_count(self, listed_raw: set) -> int:
        """参与统计的「未知/未关联」会话数（不摊入其他状态，§17.4）。

        `listed_raw` 是已进入 waiting/active/ended 三组的 raw_id 集合；装了
        hooks 后仍无近期活动、也没被任何 hook 事件关联的扫描会话记为未知。
        只统计 24 小时内更新过的 transcript——更早的历史会话不参与本次统计，
        否则「未知」会被几百条陈年 transcript 淹没、失去意义。
        """
        panel = self._panel
        if panel is None:
            return 0
        consumed = panel.hooks.diagnostics().get("consumed_count", 0)
        if consumed == 0:
            return 0                        # 未装 hooks：兜底列表已展示全部
        window_s = self._window_s()
        now = st_mod.now_ms()
        n = 0
        for s in self._sessions:
            raw = (s.metadata or {}).get("raw_id")
            if raw and raw in listed_raw:
                continue
            cwd = s.working_directory or ""
            if self._ignored(cwd):
                continue
            updated = int(s.updated_at or 0)
            if not updated or now - updated > UNKNOWN_WINDOW_S * 1000.0:
                continue                    # 24 小时外的历史会话不计入统计
            fresh = now - updated <= window_s * 1000.0
            if not fresh:
                n += 1
        return n

    def _compact_row(self, item: dict) -> dict:
        return {"title": item.get("title") or NO_TITLE,
                "path": item.get("cwd_tail") or UNKNOWN_CWD,
                "state": STATE_SHORT.get(item.get("state") or "", "会话"),
                "rel": fmt_rel(item.get("updated_ms") or 0),
                "color_key": STATE_COLOR.get(item.get("state") or "", "other"),
                "item": item}

    # ------------------------------------------------------------ 渲染
    def _section_head(self, title: str, hint: str) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        w.setLayout(_hbox(Label(title, 13, W.DemiBold), Label(hint, 10, level=3),
                          None, margins=(2, 6, 0, 2), spacing=8))
        return w

    def rebuild(self) -> None:
        waiting, active, ended = self.build_items()
        self._cards.clear()
        # 事件证据：本次运行消费过，或持久化状态里留有消费痕迹（重启/强杀后不掉档）
        panel = self._panel
        consumed = panel.hooks.diagnostics().get("consumed_count", 0) if panel else 0
        store = panel.hooks.store if panel else None
        history = (store.history_lines if store else []) or []
        status_recs = (store.event_status if store else {}) or {}
        hook_sessions = bool(store) and any(
            (v or {}).get("source") == st_mod.SRC_HOOK
            for v in store.sessions.values())
        has_evidence = bool(consumed) or bool(history) or bool(status_recs) \
            or hook_sessions
        configured = False if has_evidence else hookconfig.hook_config_present()
        self._fill_dashboard(waiting, active, ended, consumed,
                             has_evidence, configured)
        self._fill_groups(waiting, active, ended)

        # 空态 / 引导 / 诊断（§17.5 / §17.6 / §17.9）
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
        if not has_evidence and not configured:
            data_dir = str(paths.default_root())
            self.guide_status.setText("未检测到 Hook 事件（未安装 hooks，或会话都只在后台跑）")
            self.guide_text.setText(hookconfig.guidance_text(data_dir))
            self.guide.show()
            self.dash_hint.setText(
                "Hooks 未安装：仪表盘先展示会话扫描结果；安装 Hooks 后这里会显示"
                "实时等待与活动趋势。可在「会话管理」页复制配置片段。")
            self.dash_hint.show()
        else:
            self.guide.hide()
            self.dash_hint.hide()
            if configured and not has_evidence:
                # 已配置但尚未验证：诚实告知在等首个事件，不假装已连接（§17.9）
                self.dash_hint.setText(
                    "Hooks 已配置，等待首个事件：重启 Claude Code 会话并在里面"
                    "发一句话，事件到达后这里会自动刷新。")
                self.dash_hint.show()
        if self._show_diag:
            self._update_diag()
        self._update_hooks_pill(consumed, has_evidence, configured)
        if self._sync_ms:
            try:
                stamp = time.strftime("%H:%M", time.localtime(self._sync_ms / 1000))
            except (OSError, ValueError, OverflowError):
                stamp = ""
            self.sync_label.setText(("同步于 " + stamp) if stamp else "本机会话")
        else:
            self.sync_label.setText("本机会话")

    def _update_hooks_pill(self, consumed: int, has_evidence: bool,
                           configured: bool) -> None:
        """Hooks 状态四态（§17.9）：检测异常 / 已连接有事件 / 已配置待事件 / 未安装。

        - 「检测异常」只由消费失败（failed_count）触发；瞬时归档错误不算。
        - 「已连接」需要事件证据（本次消费过或历史里有消费记录）——重启不倒退。
        - 「已配置 · 等待首个事件」是只读检测 settings.json 得出的中性状态，
          不代表 Hook 已验证成功。
        """
        panel = self._panel
        if panel is None:
            self.hooks_pill.set_state("Hooks 未安装", theme.text3())
            return
        d = panel.hooks.diagnostics()
        if d.get("failed_count"):
            self.hooks_pill.set_state(
                "Hooks 检测异常 · %d 条事件消费失败" % d["failed_count"],
                theme.down())
        elif has_evidence:
            last = d.get("last_consume_ms") or 0
            if not last:
                store = panel.hooks.store
                hist = store.history_lines or []
                if hist:
                    last = int(hist[-1].get("arrived_ms")
                               or hist[-1].get("ts_ms") or 0)
                if not last and store.event_status:
                    last = max((int(r.get("arrived_ms") or 0)
                                for r in store.event_status.values()), default=0)
            text = ("Hooks 已连接 · %s" % fmt_rel(last)) if last else "Hooks 已连接"
            self.hooks_pill.set_state(text, theme.up())
        elif configured:
            self.hooks_pill.set_state("Hooks 已配置 · 等待首个事件", theme.text2())
        else:
            self.hooks_pill.set_state("Hooks 未安装", theme.text3())

    def _fill_dashboard(self, waiting: list, active: list, ended: list,
                        consumed: int = 0, has_evidence: bool = False,
                        configured: bool = False) -> None:
        """仪表盘全部模块（§17.2）：一次 rebuild 形成统一快照供各模块。"""
        panel = self._panel
        perm_n = sum(1 for it in waiting
                     if it.get("state") == st_mod.ST_WAITING_PERMISSION)
        listed_raw = {it["raw_id"] for it in waiting + active + ended
                      if it.get("raw_id")}
        unknown_n = self._unknown_count(listed_raw)

        # KPI 三卡（§17.3：口径与状态机一致）
        self.kpi_wait.set_count(len(waiting))
        self.kpi_wait.set_sub("其中 %d 项等待权限确认" % perm_n if perm_n
                              else "没有等待权限的请求")
        self.kpi_wait.set_hint("有效等待事件 · 已忽略/已处理不计数")
        buckets, labels = self._trend_series()
        self.kpi_act.set_spark(buckets)
        self.kpi_act.set_count(len(active))
        self.kpi_act.set_hint("transcript 近期有更新 · 非进程级判定")
        self.kpi_end.set_count(len(ended))
        self.kpi_end.set_hint("近期 Stop 事件 · 仅代表本轮结束")

        # 运行态势：有数据才显示对应卡；单卡独占整行；全空整段隐藏
        self.dist_card.set_counts(len(waiting), perm_n, len(active), len(ended),
                                  unknown_n)
        trend_has = bool(buckets) and any(buckets)
        if not has_evidence and not configured:
            self.trend_card.set_series(None, labels)
            self.trend_card.set_empty("Hooks 未安装：安装并收到事件后，"
                                      "这里会显示真实活动趋势")
        elif not trend_has:
            self.trend_card.set_series(None, labels)
            self.trend_card.set_empty("近 %d 小时内还没有 Hook 事件；"
                                      "积累更多活动后将在这里显示趋势" % TREND_HOURS)
        else:
            self.trend_card.set_series(buckets, labels)
        dist_has = (len(waiting) + len(active) + len(ended) + unknown_n) > 0
        self.dist_box.setVisible(dist_has)
        self.trend_box.setVisible(trend_has)
        self.situation_row.setVisible(dist_has or trend_has)

        # 重点关注（§17.5）：权限主卡 + 紧凑行
        primary_lay = self.focus_primary.layout()
        if primary_lay is not None:
            while primary_lay.count():
                itw = primary_lay.takeAt(0).widget()
                if itw is not None:
                    itw.deleteLater()
            QtWidgets.QWidget().setLayout(primary_lay)
        rows_lay = self.focus_rows.layout()
        if rows_lay is not None:
            while rows_lay.count():
                itw = rows_lay.takeAt(0).widget()
                if itw is not None:
                    itw.deleteLater()
            QtWidgets.QWidget().setLayout(rows_lay)
        if waiting:
            self.focus_empty.hide()
            primary = SessionCard(waiting[0])
            primary.act.connect(self._on_action)
            if primary.reply_edit is not None:
                primary.reply_edit.focus_wanted.connect(self.want_focus)
            self._cards[waiting[0]["key"]] = primary
            self.focus_primary.setLayout(_vbox(primary, spacing=0, margins=(0, 0, 0, 0)))
            rows = []
            for it in waiting[1:FOCUS_ROW_MAX]:
                row = WaitRow(it)
                row.act.connect(self._on_action)
                self._cards[it["key"]] = row
                rows.append(row)
            if waiting[FOCUS_ROW_MAX:]:
                more = Label("还有 %d 项等待 · 见「会话管理」"
                             % len(waiting[FOCUS_ROW_MAX:]), 10, level=3)
                rows.append(more)
            self.focus_rows.setLayout(_vbox(*rows, spacing=4, margins=(0, 0, 0, 0)))
        else:
            self.focus_empty.setText("当前没有需要处理的会话")
            self.focus_empty.show()

        # 正在工作 + 活动时间线：空模块整卡隐藏，双空整段隐藏
        active_rows = [self._compact_row(it) for it in active[:RECENT_MAX]]
        self.work_list.set_rows(active_rows)
        timeline_rows = self._timeline_rows()
        self.timeline_card.set_rows(timeline_rows)
        self.work_box.setVisible(bool(active_rows))
        self.timeline_box.setVisible(bool(timeline_rows))
        self.two_col.setVisible(bool(active_rows or timeline_rows))

        # 最近会话摘要（§17.7）：等待优先，其余按时间混排去重；空则整段隐藏
        merged, seen = [], set()
        for it in sorted(waiting + active + ended,
                         key=lambda it: -(it.get("updated_ms") or 0)):
            if it["key"] in seen:
                continue
            seen.add(it["key"])
            merged.append(it)
            if len(merged) >= RECENT_MAX:
                break
        self.recent_list.set_rows([self._compact_row(it) for it in merged])
        self.recent_section.setVisible(bool(merged))

        # 仪表盘整体空态（与扫描失败区分，§17.12）
        if not waiting and not active and not ended and consumed == 0 \
                and not self._sessions:
            self.dash_empty.setText("没有发现本机 Claude Code 会话。"
                                    "确认已安装 Claude Code 并开过会话，然后刷新。")
            self.dash_empty.show()
        else:
            self.dash_empty.hide()

    def _recent_go(self, item: dict) -> None:
        raw = item.get("raw_id")
        if raw:
            self._go(item)
        else:
            self.feedback.setText("该会话没有可用的 Session ID，无法定位终端")

    def _fill_groups(self, waiting: list, active: list, ended: list) -> None:
        """会话管理视图：原三组卡片列表，能力与交互不变（§17.8）。"""
        self._fill_group(self.wait_body, waiting, allow_reply=True)
        self._fill_group(self.act_body, active)
        self._fill_group(self.end_body, ended)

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
        """聚焦或新开终端。只有拿到成功结果才算送达（§8.2）。

        优先顺序：强匹配的终端窗口 → 会话宿主应用（Orca 等，聚焦主窗口，
        用户自行切标签；外部无法选中应用内标签页）→ 新开终端兜底。
        """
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
            host = terminal.agent_host_hwnd(wins)
            if host:
                try:
                    if self.ctx.windows and self.ctx.windows.activate(host):
                        return True, ("已聚焦 Orca，请在其中切换到对应会话"
                                      "（应用内标签页无法从外部选中）")
                except Exception:             # noqa: BLE001
                    pass
            if why.startswith("ambiguous"):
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


class _section_in_card(QtWidgets.QWidget):
    """卡内小节：标题 + 内容（「正在工作」用）。"""

    def __init__(self, title: str, content: QtWidgets.QWidget, parent=None):
        super().__init__(parent)
        self.setLayout(_vbox(Label(title, 12.5, W.DemiBold), content,
                             spacing=4, margins=(10, 8, 10, 8)))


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
