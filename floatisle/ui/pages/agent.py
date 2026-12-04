# -*- coding: utf-8 -*-
"""Agent 页：把 Claude Code / DeepSeek Harness 的本地会话记录汇成一个工作台。

对外只有 `AgentPage`（导航第 8 项，key `agent`）。数据由
`floatisle.services.agent.service.AgentService` 提供，本模块不认任何文件格式，
也不 import `providers`（这样测试能用假 Service，不碰真实用户目录）。

版面分两段：

    数据概览   四格统计（总会话 / 运行中 / 空闲 / 已完成，各带英文副标）+ Provider 分布条形图
    会话监控   搜索 + Provider 胶囊 + 排序，下面是「列表 ⇄ 详情」双栏

尺寸是量出来的，不是拍的：岛的展开宽度固定 640、内边距各 12，所以页面拿到的
可用宽度是 **616**；高度由 `AgentPage.height`（620）决定，扣掉两段标题、
概览卡和工具行之后，双栏主体剩 **约 290**。详情面板的纵向预算按 290 排的，
更窄时（窗口变矮 / 出现错误行）靠 `limit` 裁剪，宁可少显示一行也不重叠。

四块视觉单元（`_StatusPill` / `_Chips` / `_Overview` / `AgentList` / `AgentDetail`）
都继承 `Themed`，颜色一律走 `theme` 的取色 API，五套主题自动跟随，没有一处硬编码色值。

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
from ...services.agent.model import (STATUS_ACTIVE, STATUS_COMPLETED, STATUS_IDLE,
                                     STATUS_LABELS, AgentSession, fmt_tokens,
                                     provider_full_name, provider_label)
from ...services.agent.service import AgentService, RoundResult
from ..theme import G, W, icon_font, theme, ui_font
from ..widgets import (IconButton, Label, LineEdit, ScrollArea, Themed, glyph_pixmap,
                       hbox, painter, vbox)
from .base import Page

Qt = QtCore.Qt
QRectF = QtCore.QRectF

# Provider 筛选。索引与 _PROVIDERS 一一对应，第二项是 provider_id（空 = 全部）。
# 胶囊是各自独立的圆角块（不像 Segmented 那样均分），所以全名放得下：
# 「全部」+「Claude Code」+「DeepSeek Harness」实测 250 px，右侧排序还剩 340 的余量。
_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("全部", ""),
    ("Claude Code", "claude"),
    ("DeepSeek Harness", "dsh"),
)

_SORTS = ("最近活动", "名称")

# 会话卡片：一张卡三行（标题 / 来源 · 项目 / 目录 + 时间），行高含卡间距
_ROW_H = 74.0
_CARD_PAD = 12.0

# 数据概览：四格统计裸放在背景上（中文标签 / 数值 / 英文副标三行，整格居中），
# 只有 Provider 分布包一张描边卡（照设计稿）。
# 三行文字占 47；一条分布 = 14 文字 + 5 间隙 + 5 进度条，行距 32 → 两种颜色
# 之间隔 8（早期行距 26，进度条几乎贴着下一行名称，看着很挤）。
_OV_TILE = 44.0
_OV_GAP = 10.0
_OV_CARD_PAD = 6.0
_OV_HEAD = 13.0
_OV_ROW = 30.0
_OV_BAR = 5.0
_OV_R = 12.0

# 详情面板：信息行 12，Token 网格一格 23。这组数字是量出来的：双栏主体只有
# 约 289 高，扣掉底部两个按钮（55）与内边距后信息区剩约 217，正好够
# 「2×2 格子 + Total + 会话信息 4 行」；工作目录挂在「项目」行尾，不单独占行。
_ROW_STEP = 12.0
_CELL_H = 23.0
_CELL_GAP = 3.0

# 卡片选中态：强调色淡底（透明 30/255 ≈ 设计稿的 8% 蓝），配 1.2 px 描边
_SEL_ALPHA = 30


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
    """压成 `前8…后4`。详情面板只有 ~240px，放不下整串 uuid。

    DSH 的原始 id 形如 `session-7fb799b9-...-bffd`，前 8 位全是 `session-`，
    照搬规则会显示成毫无信息量的 `session-…bffd`，所以先摘掉这层前缀再压。
    """
    text = str(raw or "")
    if text.startswith("session-"):
        text = text[len("session-"):]
    return text if len(text) <= 16 else text[:8] + "…" + text[-4:]


def _status_color(status: str) -> QtGui.QColor:
    if status == STATUS_ACTIVE:
        return theme.down()                     # 运行中 = 绿，和设计稿的 Active 胶囊一致
    if status == STATUS_IDLE:
        return theme.text2()                    # 空闲 = 中性亮灰，能看清但不抢眼
    if status == STATUS_COMPLETED:
        return theme.text3()                    # 已完成 = 暗灰，收进背景里
    if status == "error":
        return theme.up()
    if status == "unknown":
        return theme.text3(0.5)
    return theme.text3()


def _provider_color(provider_id: str) -> QtGui.QColor:
    """Provider 的标识色。只借用现有色板：Claude = 强调色，DSH = 跌绿。

    五套主题里 `accent` 与 `down()` 都存在且对比度够，所以条形图、列表圆点、
    详情胶囊共用这一组映射，不再新增色值。
    """
    if provider_id == "claude":
        return theme.accent
    if provider_id == "dsh":
        return theme.down()
    return theme.text3()


def _pill(p, rect: QRectF, text: str, color: QtGui.QColor, font, alpha: int = 38) -> None:
    tint = QtGui.QColor(color)
    tint.setAlpha(alpha)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(tint)
    p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
    p.setFont(font)
    p.setPen(color)
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


def _haystack(s: AgentSession) -> str:
    return " ".join((s.title, s.project_path, s.working_directory, s.model)).lower()


def _session_id_of(s: AgentSession) -> str:
    """详情面板显示的 Session ID：优先 Provider 读到的原始 id。

    `session.id` 带 `claude:` / `dsh:` 前缀，是给内部去重用的，不该拿去复制。
    """
    raw = s.metadata.get("raw_id") if isinstance(s.metadata, dict) else ""
    return str(raw or s.id)


def _project_of(s: AgentSession) -> str:
    """「项目」一行显示什么：优先团队看的项目名，退到工作目录的末级。"""
    if s.project_path:
        return s.project_path
    base = os.path.basename((s.working_directory or "").rstrip("\\/"))
    return base or "—"


def _usage_text(n: int | None) -> str:
    """Token 数值：五位数以下加千分位（设计稿写 8,200 而不是 8200），再大才转 K/M。

    `None` 一律破折号 —— 拿不到就是拿不到，补 0 会让人以为这轮没消耗。
    """
    if n is None:
        return "—"
    if abs(n) < 10_000:
        return f"{n:,}"
    return fmt_tokens(n)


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
        _pill(painter(self), QRectF(self.rect()), self.text, self._color(),
              ui_font(11, W.Medium), 40)


class _Chips(QtWidgets.QWidget, Themed):
    """Provider 筛选胶囊：各自独立的圆角块，选中项用强调色实心（白字）。

    不用 `Segmented` 是因为它把整行均分成等宽格：三个名称长短差一倍，
    等宽会把「Claude Code」撑得很空、又把「DeepSeek Harness」压得刚好贴边。
    """

    changed = QtCore.Signal(int)

    _GAP = 6.0
    _PAD = 11.0

    def __init__(self, items, parent=None, height: int = 26):
        super().__init__(parent)
        self.items = list(items)
        self.index = 0
        self._hover = -1
        self._press = -1
        self._rects: list[QRectF] = []
        self.setFixedHeight(height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._relayout()
        self._hook_theme()

    # ------------------------------------------------------------ 布局
    def _relayout(self):
        fm = QtGui.QFontMetrics(ui_font(11.5, W.Medium))
        rects: list[QRectF] = []
        x = 0.0
        for name in self.items:
            w = float(fm.horizontalAdvance(name)) + self._PAD * 2
            rects.append(QRectF(x, 1.0, w, self.height() - 2.0))
            x += w + self._GAP
        self._rects = rects
        self.setFixedWidth(int(x - self._GAP) if rects else 0)
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if abs(e.size().height() - self.height()) == 0 and self._rects:
            return
        self._relayout()

    # ------------------------------------------------------------ 数据
    def set_index(self, i: int, emit: bool = False):
        i = max(0, min(len(self.items) - 1, int(i))) if self.items else 0
        if i != self.index:
            self.index = i
            self.update()
            if emit:
                self.changed.emit(i)

    def _at(self, pos: QtCore.QPointF) -> int:
        for i, r in enumerate(self._rects):
            if r.contains(QtCore.QPointF(pos.x(), r.center().y())) and \
                    r.top() <= pos.y() <= r.bottom():
                return i
        return -1

    # ------------------------------------------------------------ 事件
    def mouseMoveEvent(self, e):
        hit = self._at(e.position())
        if hit != self._hover:
            self._hover = hit
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        if self._hover != -1 or self._press != -1:
            self._hover = -1
            self._press = -1
            self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        self._press = self._at(e.position())
        e.accept()

    def mouseReleaseEvent(self, e):
        hit = self._at(e.position())
        press, self._press = self._press, -1
        if hit >= 0 and hit == press:
            self.set_index(hit, emit=True)
        self.update()
        e.accept()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, e):
        p = painter(self)
        font = ui_font(11.5, W.Medium)
        for i, r in enumerate(self._rects):
            if i == self.index:
                fill = QtGui.QColor(theme.accent)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
                p.setFont(font)
                p.setPen(theme.on_fg())
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.hover() if i == self._hover else theme.card())
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
                p.setFont(font)
                p.setPen(theme.text(0.9) if i == self._hover else theme.text(0.7))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.items[i])


class _SortButton(QtWidgets.QWidget, Themed):
    """排序：一行小字 + 下箭头，点一下换下一种（设计稿里就是文本按钮）。"""

    changed = QtCore.Signal(int)

    def __init__(self, items, parent=None, height: int = 22):
        super().__init__(parent)
        self.items = list(items)
        self.index = 0
        self._hover = False
        self.setFixedHeight(height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._widths = [QtGui.QFontMetrics(ui_font(11)).horizontalAdvance(t) for t in self.items]
        self.setFixedWidth(int(max(self._widths)) + 26)
        self._hook_theme()

    def set_index(self, i: int, emit: bool = False):
        i = max(0, min(len(self.items) - 1, int(i)))
        if i != self.index:
            self.index = i
            self.update()
            if emit:
                self.changed.emit(i)

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.items:
            self.set_index((self.index + 1) % len(self.items), emit=True)
        e.accept()

    def paintEvent(self, e):
        p = painter(self)
        r = QRectF(self.rect())
        if self._hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.hover())
            p.drawRoundedRect(r, 7, 7)
        p.setFont(ui_font(11))
        p.setPen(theme.text(0.8))
        p.drawText(r.adjusted(6, 0, -16, 0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   self.items[self.index] if self.items else "")
        p.setFont(icon_font(9))
        p.setPen(theme.text(0.5))
        p.drawText(r.adjusted(0, 0, -7, 0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, G.DOWN)


class _Overview(QtWidgets.QWidget, Themed):
    """数据概览：四格统计 + Provider 分布条形图。

    四格统计裸放在背景上（设计稿就是这么排的），一格三行「中文标签 / 数值 /
    英文副标」，三行都按格子中线居中；只有分布图包一张描边卡。
    高度随 Provider 条数变（1 条 128 / 2 条 158），由 `set_data` 自己算好再
    `setFixedHeight`。不这样做的话，两条分布和零条分布会占一样高，中间白一块。
    """

    _STATS = (("总会话", "全部会话"), ("运行中", "Active"),
              ("空闲", "Idle"), ("已完成", "Completed"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.total = 0
        self.counts = (0, 0, 0, 0)          # 总 / 运行中 / 空闲 / 已完成
        self.providers: list[tuple[str, int]] = []
        self.setFixedHeight(int(_overview_height(0)))
        self._hook_theme()

    def set_data(self, total: int, active: int, idle: int, done: int,
                 providers: list[tuple[str, int]]) -> None:
        self.total = int(total)
        self.counts = (int(total), int(active), int(idle), int(done))
        # 只留有条目的 Provider：装了两家但只用一家时，零条那行是噪音
        self.providers = [(pid, int(n)) for pid, n in providers if n > 0]
        want = int(_overview_height(len(self.providers)))
        if want != self.height():
            self.setFixedHeight(want)
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        card = QRectF(self.rect())

        left = 0.0
        right = card.width() - 1.0
        room = right - left
        y = card.top()

        # ── 四格统计：标签 / 数值 / 英文副标，整格水平居中。
        #    设计稿里这四格是裸在背景上的，只有下面的分布图才包卡片，照抄。
        col = room / 4.0
        # 「运行中」用绿：和列表 / 详情里 Active 胶囊同一套语义色，扫一眼就能对上
        colors = (theme.text(), theme.down(), theme.text(), theme.text())
        label_font = ui_font(10.5)
        value_font = ui_font(20, W.DemiBold, num=True)
        for i, (val, (name, sub)) in enumerate(zip(self.counts, self._STATS)):
            x = left + i * col
            p.setFont(label_font)
            p.setPen(theme.text3())
            p.drawText(QRectF(x, y, col, 13),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, name)
            p.setFont(value_font)
            p.setPen(colors[i])
            p.drawText(QRectF(x, y + 11.0, col, 23),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, str(val))
            p.setFont(label_font)
            p.setPen(theme.text3(0.72))
            p.drawText(QRectF(x, y + 34.0, col, 12),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, sub)
        y += _OV_TILE

        # ── Provider 分布：一张描边卡，里面「名称 · 条数 · 占比」+ 一条进度条
        panel = QRectF(0.5, y + _OV_GAP - 0.5, card.width() - 1.0,
                       card.height() - y - _OV_GAP - 0.5)
        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.setBrush(theme.card(0.45))
        p.drawRoundedRect(panel, _OV_R, _OV_R)

        left = panel.left() + 12.0
        right = panel.right() - 12.0
        room = right - left
        y = panel.top() + _OV_CARD_PAD

        p.setFont(ui_font(11))
        p.setPen(theme.text3(0.9))
        p.drawText(QRectF(left, y, room * 0.6, 14),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Provider 分布")
        p.setFont(ui_font(10.5))
        p.setPen(theme.text3(0.7))
        p.drawText(QRectF(left, y, room, 14),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   f"{self.total} 个会话")
        y += _OV_HEAD

        if not self.providers:
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3(0.7))
            p.drawText(QRectF(left, y, room, _OV_ROW),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       "还没有可统计的会话")
            return

        share_of = max(1, self.total)
        name_font = ui_font(11.5)
        num_font = ui_font(12, W.DemiBold, num=True)
        pct_font = ui_font(10.5)
        for pid, n in self.providers:
            color = _provider_color(pid)
            text_y = y
            # 行首圆点
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(QRectF(left, text_y + 4.5, 6.5, 6.5))
            p.setFont(name_font)
            p.setPen(theme.text(0.9))
            p.drawText(QRectF(left + 14.0, text_y, room - 14.0, 15),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       provider_full_name(pid))
            pct = 100.0 * n / share_of
            pct_text = f"{pct:.1f}%"
            pct_w = float(QtGui.QFontMetrics(pct_font).horizontalAdvance(pct_text))
            p.setFont(pct_font)
            p.setPen(theme.text3(0.75))
            p.drawText(QRectF(right - pct_w, text_y, pct_w, 15),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, pct_text)
            p.setFont(num_font)
            p.setPen(theme.text(0.9))
            p.drawText(QRectF(right - pct_w - 54.0, text_y, 44.0, 15),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(n))

            # 进度条：文字下方留 4px，条高 5，整行 32 使两种颜色之间空出 8px
            bar = QRectF(left, text_y + 19.0, room, _OV_BAR)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.track())
            p.drawRoundedRect(bar, _OV_BAR / 2, _OV_BAR / 2)
            width = max(_OV_BAR, room * min(1.0, n / share_of))
            p.setBrush(color)
            p.drawRoundedRect(QRectF(left, bar.top(), width, _OV_BAR),
                              _OV_BAR / 2, _OV_BAR / 2)
            y += _OV_ROW


def _overview_height(provider_rows: int) -> float:
    return (_OV_TILE + _OV_GAP + 1.0 + 2 * _OV_CARD_PAD + _OV_HEAD
            + _OV_ROW * max(1, provider_rows))


class AgentList(QtWidgets.QWidget, Themed):
    """会话卡片列表。高度 = 卡片数 × 74，交给外层 ScrollArea 滚。"""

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
        card = QRectF(0.6, top + 3.0, width - 1.2, _ROW_H - 6.0)
        selected = index == self.sel
        p.setPen(Qt.PenStyle.NoPen)
        if selected:
            # 选中：强调色淡底。比纯 hover 底更容易扫到，又不像整块实心那么吵
            fill = QtGui.QColor(theme.accent)
            fill.setAlpha(_SEL_ALPHA + 14 if theme.dark else _SEL_ALPHA)
            p.setBrush(fill)
        elif index == self._hover:
            p.setBrush(theme.hover())
        else:
            p.setBrush(theme.card())
        p.drawRoundedRect(card, 10, 10)
        if selected:
            pen = QtGui.QPen(theme.accent)
            pen.setWidthF(1.2)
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
        badge = QRectF(right - badge_w, card.top() + 9.0, badge_w, 17)
        _pill(p, badge, status_text, _status_color(s.status), badge_font)

        p.setFont(ui_font(12.5, W.DemiBold))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        title = s.title or "（无标题）"
        if not s.on_disk:
            title += "  ·  本地文件缺失"
        title_room = max(10.0, badge.left() - left - 8.0)
        p.drawText(QRectF(left, card.top() + 9.0, title_room, 18),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(title, Qt.TextElideMode.ElideRight, int(title_room)))

        # ── 第二行：来源圆点 + Provider 全名 · 项目
        meta_y = card.top() + 30.0
        dot = _provider_color(s.provider_id)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot)
        p.drawEllipse(QRectF(left, meta_y + 5.0, 5.0, 5.0))
        meta = provider_full_name(s.provider_id)
        if s.project_path:
            meta += "  ·  " + s.project_path
        p.setFont(ui_font(11))
        p.setPen(theme.text3())
        p.drawText(QRectF(left + 11.0, meta_y, max(10.0, room - 11.0), 15),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QtGui.QFontMetrics(p.font()).elidedText(
                       meta, Qt.TextElideMode.ElideRight, int(max(10.0, room - 11.0))))

        # ── 第三行：工作目录（左）+ 相对时间（右）
        when = _rel_time(s.updated_at, now)
        line_y = card.top() + 47.0
        p.setFont(ui_font(10.5))
        p.setPen(theme.text3(0.7))
        when_w = float(QtGui.QFontMetrics(p.font()).horizontalAdvance(when)) if when else 0.0
        dir_room = max(10.0, room - when_w - 10.0)
        path = s.working_directory or s.project_path or "—"
        p.drawText(QRectF(left, line_y, dir_room, 14),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QtGui.QFontMetrics(p.font()).elidedText(
                       path, Qt.TextElideMode.ElideMiddle, int(dir_room)))
        if when:
            p.drawText(QRectF(right - when_w, line_y, when_w, 14),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, when)


class AgentDetail(QtWidgets.QWidget, Themed):
    """右侧详情：会话头 / Token 使用情况 / 会话信息 / 两个操作。

    整块自绘，避免堆几十个控件。**不画外框**：设计稿里详情就是直接落在毛玻璃
    上的，只有 Token 格子与操作按钮各有一层淡底。早期版本套了一整张描边卡，
    在深色主题下和左侧卡片叠成两层边框，看着很脏。

    操作按钮固定在底部、按矩形命中；中间的信息区按剩余高度裁剪（`limit`），
    面板被压矮时宁少一行，也不让文字压到按钮上。
    """

    action = QtCore.Signal(str)

    _ACTIONS = (
        ("copy_id", G.COPY, "复制 Session ID"),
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
        idx = self._act_at(e.position())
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

    def _act_at(self, pos: QtCore.QPointF) -> int:
        for i, (rect, _kind, enabled) in enumerate(self._acts):
            if enabled and rect.contains(pos):
                return i
        return -1

    def mousePressEvent(self, e):
        self._press = self._act_at(e.position())
        e.accept()

    def mouseReleaseEvent(self, e):
        idx = self._act_at(e.position())
        press, self._press = self._press, -1
        if idx >= 0 and idx == press:
            self.action.emit(self._acts[idx][1])
        e.accept()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, e):
        p = painter(self)
        card = QRectF(self.rect())

        # 不画外框：详情是直接落在毛玻璃上的。左侧一条 1px 竖线把两栏分开，
        # 这比在右栏外面再套一层描边卡干净得多（深色主题下尤其明显）。
        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.drawLine(QtCore.QPointF(card.left() + 0.5, card.top() + 2.0),
                   QtCore.QPointF(card.left() + 0.5, card.bottom() - 2.0))

        pad = 12.0
        left = card.left() + pad
        right = card.right() - pad
        room = right - left
        s = self.session
        self._acts = []

        y = card.top() + 1.0

        if s is None:
            p.setFont(ui_font(11.5))
            p.setPen(theme.text3())
            p.drawText(card.adjusted(pad, 18, -pad, -pad), Qt.AlignmentFlag.AlignCenter,
                       "选择左侧会话查看详情")
            return

        # ── 标题（单行省略：面板只有 ~240px，两行换行会挤掉 Token 区）
        p.setFont(ui_font(13.5, W.DemiBold))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(QRectF(left, y, room, 19),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(s.title or "（无标题）", Qt.TextElideMode.ElideRight,
                                 int(room)))
        y += 20.0

        # ── 状态胶囊 + Provider 胶囊（+ 右侧模型名，放得下才画）
        status_text = STATUS_LABELS.get(s.status, s.status)
        bf = ui_font(10.5, W.Medium)
        bw = float(QtGui.QFontMetrics(bf).horizontalAdvance(status_text)) + 16.0
        _pill(p, QRectF(left, y, bw, 17), status_text, _status_color(s.status), bf)

        name = provider_full_name(s.provider_id)
        pw = float(QtGui.QFontMetrics(bf).horizontalAdvance(name)) + 16.0
        chip = QRectF(left + bw + 6.0, y, pw, 17)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(chip, 8.5, 8.5)
        p.setFont(bf)
        p.setPen(theme.text2())
        p.drawText(chip, Qt.AlignmentFlag.AlignCenter, name)

        if s.model:
            mx = chip.right() + 8.0
            mroom = right - mx
            if mroom > 30:
                p.setFont(ui_font(10))
                p.setPen(theme.text3(0.75))
                p.drawText(QRectF(mx, y, mroom, 17),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                           QtGui.QFontMetrics(p.font()).elidedText(
                               s.model, Qt.TextElideMode.ElideRight, int(mroom)))
        y += 22.0

        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(right, y))
        y += 5.0

        # ── 操作按钮固定在底部，中间的信息区按剩余高度裁剪
        acts_h = len(self._ACTIONS) * 25.0 + (len(self._ACTIONS) - 1) * 5.0
        acts_top = card.bottom() - pad - acts_h
        limit = acts_top - 5.0
        has_dir = bool(s.working_directory)
        half = (room - 6.0) / 2.0

        def section(title: str, y0: float) -> float:
            if y0 + 17.0 > limit:
                return y0
            p.setFont(ui_font(11.5, W.DemiBold))
            p.setPen(theme.text(0.92))
            p.drawText(QRectF(left, y0, room, 15),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
            return y0 + 18.0

        # ── 会话信息：四行「标签 + 值」，项目行尾挂一个只复制目录的小图标
        #    （面板高度紧张，工作目录不再单独占一行 —— 它和项目本来就同源）
        def row(label: str, value: str, y0: float, copy_dir: bool = False) -> float:
            if y0 + _ROW_STEP > limit:
                return y0
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3())
            p.drawText(QRectF(left, y0, room * 0.42, _ROW_STEP),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            tail = 0.0
            vroom = max(10.0, room * 0.58)
            if copy_dir and has_dir:
                tail = 17.0
                vroom = max(10.0, room * 0.58 - tail)
            p.setFont(ui_font(11))
            p.setPen(theme.text(0.88))
            p.drawText(QRectF(right - tail - vroom, y0, vroom, _ROW_STEP),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       QtGui.QFontMetrics(p.font()).elidedText(
                           value, Qt.TextElideMode.ElideRight, int(vroom)))
            if tail:
                icon_box = QRectF(right - 12.0, y0 + (_ROW_STEP - 11.0) / 2.0, 11.0, 11.0)
                self._acts.append((icon_box, "copy_dir", True))
                hot = self._hover == len(self._acts) - 1
                p.drawPixmap(icon_box.topLeft().toPoint(),
                             glyph_pixmap(G.COPY, 11,
                                          theme.text2() if hot else theme.text3(0.7)))
            return y0 + _ROW_STEP

        # ── Token 使用情况：2×2 淡底格子，与设计稿一致（两列比一行四列好读）
        y = section("Token 使用情况", y)
        usage = s.usage

        def val(name: str) -> str:
            return _usage_text(None if usage is None else getattr(usage, name))

        def cell(label: str, value: str, x0: float, y0: float) -> None:
            if y0 + _CELL_H > limit:
                return
            box = QRectF(x0, y0, half, _CELL_H)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.card(0.7))
            p.drawRoundedRect(box, 7, 7)
            p.setFont(ui_font(9.0))
            p.setPen(theme.text3(0.8))
            p.drawText(QRectF(box.left() + 7.0, box.top() + 1.0, half - 14.0, 9.0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            p.setFont(ui_font(11.5, W.Medium, num=True))
            p.setPen(theme.text(0.9))
            p.drawText(QRectF(box.left() + 7.0, box.top() + 10.0, half - 14.0, 12.0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       value)

        step = _CELL_H + _CELL_GAP
        if y + step * 2 <= limit:
            cell("Input", val("input_tokens"), left, y)
            cell("Output", val("output_tokens"), left + half + 6.0, y)
            cell("Cache Read", val("cache_read_tokens"), left, y + step)
            cell("Cache Write", val("cache_write_tokens"), left + half + 6.0, y + step)
            y += step * 2

        # ── Total：左标签右数值，字重与数值字号都抬一档
        if y + 17.0 <= limit:
            y += 2.0
            p.setFont(ui_font(10.5, W.DemiBold))
            p.setPen(theme.text2())
            p.drawText(QRectF(left, y, room * 0.4, 16),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Total")
            p.setFont(ui_font(12.5, W.DemiBold, num=True))
            p.setPen(theme.text())
            p.drawText(QRectF(left + room * 0.4, y, room * 0.6, 16),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       val("total_tokens"))
            y += 17.0

        # ── Token 区与信息区之间也画一条分隔线（设计稿里两段是分开的）
        if y + 11.0 <= limit:
            y += 5.0
            p.setPen(QtGui.QPen(theme.outline(), 1))
            p.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(right, y))
            y += 6.0

        y = section("会话信息", y)
        y = row("项目", _project_of(s), y, copy_dir=True)
        y = row("Session ID", _short_id(_session_id_of(s)), y)
        y = row("创建时间", _abs_time(s.started_at), y)
        y = row("最后活动", _rel_time(s.updated_at, int(time.time() * 1000)) or "—", y)

        # ── 操作按钮（固定在底部，位置与上面裁剪用的 limit 一致）
        for i, (kind, glyph, text) in enumerate(self._ACTIONS):
            rect = QRectF(left, acts_top + i * 30.0, room, 25.0)
            enabled = has_dir or kind == "copy_id"
            self._acts.append((rect, kind, enabled))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.hover() if (enabled and i == self._hover) else theme.track())
            p.drawRoundedRect(rect, 8, 8)
            if not enabled:
                p.setOpacity(0.4)
            p.setFont(icon_font(11))
            p.setPen(theme.text2())
            p.drawText(QRectF(rect.left() + 9, rect.top(), 16, rect.height()),
                       Qt.AlignmentFlag.AlignCenter, glyph)
            p.setFont(ui_font(11.5))
            p.setPen(theme.text(0.9))
            label = "已复制" if self._flash == kind else text
            p.drawText(QRectF(rect.left() + 31, rect.top(), rect.width() - 40,
                              rect.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            p.setOpacity(1.0)


def _section(text: str) -> QtWidgets.QWidget:
    """段标题：一行加粗小标题，下面带一点呼吸空间。

    设计稿里标题前有「01」「02」编号，落地时去掉了 —— 浮屿的页面本身就是
    一屏到底，编号除了占位没有导航价值，反而让标题看起来像目录条目。
    """
    box = QtWidgets.QWidget()
    box.setLayout(hbox(Label(text, 12.5, W.DemiBold), None))
    return box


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

        # ── 标题行：标题 + 状态胶囊 + 刷新（副标题说明这个页面是干什么的）
        self.pill = _StatusPill()
        self.refresh_btn = IconButton(G.REFRESH, 28, 12, "刷新会话")
        self.refresh_btn.clicked.connect(self.refresh)
        self.title_row = QtWidgets.QWidget()
        self.title_row.setLayout(hbox(Label("Agent", 15, W.DemiBold), self.pill, None,
                                     self.refresh_btn))
        self.subtitle = Label("AI Coding Sessions · 会话管理与运行概览", 10.5, level=3)
        self.header = QtWidgets.QWidget()
        self.header.setLayout(vbox(self.title_row, self.subtitle, spacing=1))

        # ── 数据概览
        self.sec_overview = _section("数据概览")
        self.overview = _Overview()

        # ── 会话监控：搜索独占一行，筛选胶囊与排序在第二行
        #    616 的展开宽度里，搜索框 + 三个 Provider 胶囊 + 排序挤一行会把
        #    「DeepSeek Harness」压到排序控件底下（真机实测），所以拆两行。
        self.sec_monitor = _section("会话监控")
        self.search = LineEdit("搜索会话、项目或工作目录…")
        self.search.focus_wanted.connect(self._want_focus)
        self.search.textChanged.connect(self._on_search)
        self.providers = _Chips([name for name, _ in _PROVIDERS])
        self.providers.changed.connect(self._on_filter)
        self.sort = _SortButton(_SORTS)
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
        #  262 是「Input / Output 两列 + Cache Read / Cache Write 两列」不省略的
        #  下限：616 的内容宽里，列表留 344 仍能放下三行文字，所以取 262。
        self.detail = AgentDetail()
        self.detail.setFixedWidth(262)
        self.detail.action.connect(self._on_action)

        self.body = QtWidgets.QWidget()
        self.body.setLayout(hbox((self.scroll, 1), self.detail, spacing=10))

        # 岛窗口是写死的 680 高（island.WIN_H），而内容区高度取
        # `66 + page.height`；620 对应的内容区是 686，比窗口高 6 —— 溢出发生在
        # 底部，详情面板最后一颗按钮会被切掉半行。底部留 6px，让 620 的内容
        # 真正落在窗口里，页面的 height 契约保持 620 不动。
        self.setLayout(vbox(self.header, self.sec_overview, self.overview,
                            self.sec_monitor, self.tools, self.status, (self.body, 1),
                            margins=(0, 0, 0, 6)))
        self.destroyed.connect(self._on_destroyed)

    # ------------------------------------------------------------ 尺寸适配
    def resizeEvent(self, e):
        super().resizeEvent(e)
        width = e.size().width()
        # 双栏在 616 的展开宽度里刚好；再窄就把详情整栏收起来，只留列表 ——
        # 反过来压列表宽度会让标题和目录全被省略号吃掉。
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
        """顶部的状态胶囊、错误行与概览卡。"""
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

        active = idle = done = 0
        per_provider: dict[str, int] = {}
        for s in self._sessions:
            if s.status == STATUS_ACTIVE:
                active += 1
            elif s.status == STATUS_IDLE:
                idle += 1
            elif s.status == STATUS_COMPLETED:
                done += 1
            per_provider[s.provider_id] = per_provider.get(s.provider_id, 0) + 1
        # 条数多的在前；同条数按 provider_id 排，避免两次刷新顺序来回跳
        rows = sorted(per_provider.items(), key=lambda kv: (-kv[1], kv[0]))
        self.overview.set_data(len(self._sessions), active, idle, done, rows)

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
