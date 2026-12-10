# -*- coding: utf-8 -*-
"""Agent 页插件（agent_page）：把 Claude Code / DeepSeek Harness 的本地会话记录汇成一个工作台。原为内建页 ui/pages/agent.py，2026-12-10 轻拆为插件（守望 services/agent/watch.py 与生命感接线留守主程序，本插件只带仪表盘页面）。

对外只有 `AgentPage`（导航第 8 项，key `agent`）。数据由
`floatisle.services.agent.service.AgentService` 提供，本模块不认任何文件格式，
也不 import `providers`（这样测试能用假 Service，不碰真实用户目录）。

版面按仪表盘组织，从上到下三块：

    概览   四张等高 KPI 卡（总会话 / 运行中 / 空闲 / 已完成，数字 26 px 放大，
           运行中绿、空闲灰、已完成蓝）+ 一张 Provider 分布卡（一条堆叠条 + 一行图例）
    工具行 搜索框 + Provider 胶囊 + 排序，压成一行，不单独占一条
    主体   会话卡片列表（紧凑两行，行高 52）；点开某条才把详情从右侧展开

尺寸是量出来的，不是拍的：岛的展开宽度固定 640、内边距各 12，所以页面拿到的
可用宽度是 **616**；高度由 `AgentPage.height`（620）决定。扣掉标题、KPI 卡、
分布卡与工具行之后，列表主体剩 **约 333**，紧凑行高下能放 6 行；详情展开后
列表收到 344，仍然够放下标题与「项目 / 末级目录」。

详情默认不展开 —— 一直挂着会把列表压到 344，一屏只剩四行，像功能列表而不是
仪表盘。点一行才滑出，右上角一个小叉收回；窄宽度（< 520）无论开没开都收起。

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

from floatisle.core import bg
from floatisle.core.config import cfg
from floatisle.services.agent.model import (STATUS_ACTIVE, STATUS_COMPLETED, STATUS_IDLE,
                                     STATUS_LABELS, AgentSession, fmt_tokens,
                                     provider_full_name, provider_label)
from floatisle.services.agent.service import AgentService, RoundResult
from floatisle.ui.theme import G, W, icon_font, theme, ui_font
from floatisle.ui.widgets import (IconButton, Label, LineEdit, ScrollArea, Themed, glyph_pixmap,
                       hbox, painter, vbox)
from floatisle.ui.pages.base import Page

Qt = QtCore.Qt
QRectF = QtCore.QRectF

# Provider 筛选。索引与 _PROVIDERS 一一对应，第二项是 provider_id（空 = 全部）。
# 胶囊是各自独立的圆角块（不像 Segmented 那样均分），全名放得下：
# 「全部 / Claude Code / DeepSeek Harness」实测 250 px，加「Cursor」后约 340 px，
# 右侧排序按钮仍有余量；新 Provider 进了 manifest 也要来这里加胶囊。
_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("全部", ""),
    ("Claude Code", "claude"),
    ("DeepSeek Harness", "dsh"),
    ("Cursor", "cursor"),
)

_SORTS = ("最近活动", "名称")

# 复制图标：`G.COPY`（\uE8C8）在 Segoe Fluent Icons 里画出来是个手机，不是复制。
# 剪贴板字形（\uE77F）语义对、形状也像，直接借 `G.CLIP`，不去动全局图标表。
_ICON_COPY = G.CLIP

# 会话卡片：紧凑两行（标题 + 徽标 / 来源 · 项目末级 + 时间），行高含卡间距。
# 早期是三行 74，一屏只放得下四条，看着像功能列表；两行 54 之后同高度能放 6 条。
_ROW_H = 54.0
_CARD_PAD = 12.0

# 概览：四张等高 KPI 卡 + 一张 Provider 分布卡。
# KPI 卡内部三行：标签 13 / 数字 28 px 占 34 / 英文副标 11，上下各留 10。
# 顶部 3 px 语义色条让四张卡一眼能分主次；78 是这三行不打架的最小高度。
_KPI_H = 78.0
_KPI_GAP = 10.0
_KPI_R = 11.0
_KPI_PAD = 11.0
# 分布卡：一行标题 + 一条 9 px 堆叠条 + 一行图例，总高 58（早期是两行进度条 140）
_DIST_H = 58.0
_DIST_R = 12.0
_DIST_PAD = 12.0
_OV_GAP = 8.0

# 详情面板：信息行 13.5，Token 网格一格 26。这组数字是量出来的：双栏主体约
# 330 高，扣掉底部两个按钮（55）与内边距后信息区剩约 250，正好够
# 「2×2 格子 + Total + 会话信息 4 行」；工作目录挂在「项目」行尾，不单独占行。
_ROW_STEP = 13.5
_CELL_H = 24.0
_CELL_GAP = 3.0
# 详情面板宽度：262 是「Input / Output 两列 + Cache Read / Cache Write 两列」
# 都不省略的下限；窄栏展开时改用整块宽度（见 AgentPage._layout_body）。
_DETAIL_W = 262.0
# 面板底部操作按钮：高度与间距。三项时 23×3 + 4×2 = 77 高（原 25/5 = 85）。
# 详情面板只有 329 高，加上「打开会话」变成三项之后，四项会话信息里的最后一行
# 被 limit 裁掉了 —— 这几像素就是从这里、格子高度和第二条分隔线上省出来的。
_ACT_H = 23.0
_ACT_GAP = 4.0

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


def _shadow(p, rect: QRectF, radius: float) -> None:
    """卡片投影：两层极淡的黑色圆角环，只落在卡片**外面**。

    岛本身是分层窗口上的毛玻璃，这里画不出真正的高斯模糊；两层错位的淡黑已经
    足够让卡片「浮」起来一点。

    关键是用奇偶填充把卡片内部挖空 —— 早先直接铺两个实心圆角块，深色主题下
    黑压黑看不出来，浅色主题上整张卡片会被糊成灰饼（白 30% 盖在 20% 黑上，
    实测卡片底色从 #f4f6f8 掉到 #d3d4d7）。
    """
    layers = ((2.5, 34, 18), (1.2, 20, 11)) if theme.dark else ((2.5, 26, 14), (1.2, 13, 8))
    p.setPen(Qt.PenStyle.NoPen)
    for dy, a1, a2 in layers:
        for off, alpha in ((dy, a1), (dy + 1.0, a2)):
            path = QtGui.QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            path.addRoundedRect(rect.translated(0, off), radius, radius)
            path.addRoundedRect(rect, radius, radius)
            p.setBrush(QtGui.QColor(0, 0, 0, alpha))
            p.drawPath(path)


def _brief_path(s: AgentSession) -> str:
    """列表卡片里的路径：只给「项目 / 末级目录」。

    616 宽里左栏只有 344，一条 `D:\\wisland-src\\floatisle\\ui\\pages` 会被省略号
    吃掉尾巴 —— 尾巴正是唯一有信息量的部分。完整路径放在详情面板和悬停提示里。
    """
    full = (s.working_directory or "").replace("\\", "/")
    parts = [p for p in full.split("/") if p and p != "~"]
    leaf = parts[-1] if parts else ""
    if not leaf:
        return s.project_path or "—"
    project = s.project_path or (parts[-2] if len(parts) > 1 else "")
    if project and project != leaf:
        return f"{project} / {leaf}"
    return leaf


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
    """Token 数值：六位数以内加千分位（设计稿写 8,200 / 12,800 而不是 8.2K），再大才转 M。

    `None` 一律破折号 —— 拿不到就是拿不到，补 0 会让人以为这轮没消耗。
    """
    if n is None:
        return "—"
    if abs(n) < 1_000_000:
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
    """数据概览：四张等高 KPI 卡 + 一张 Provider 分布卡。

    KPI 卡是本轮改版的重点：数字从 20 px 抬到 26 px、给足内边距、下面垫一层
    淡投影 —— 一屏扫过去先看到「28」而不是「28 个会话」这种脚注排版。
    四格颜色分别是 总=正文 / 运行中=绿 / 空闲=中性灰 / 已完成=强调蓝，
    一眼能把「活跃 vs 停摆」分开。

    分布卡从「每个 Provider 一行进度条」（两行共 140 高）压成「一条横向堆叠条 +
    一行图例」（58 高）。条子本身按占比切段，图例里给圆点 / 名称 / 条数 / 占比，
    信息一个不少，纵向省出 82 px 正好还给列表。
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

    def _stat_colors(self) -> tuple:
        # 运行中绿、空闲灰、已完成蓝。总不用语义色，免得四个数都彩色反而没有主次
        return (theme.text(), theme.down(), theme.text2(), theme.accent)

    def paintEvent(self, e):
        p = painter(self)
        card = QRectF(self.rect())
        room = card.width()

        # ── 四张 KPI 卡：等高、等宽、间距 10，各自一层淡投影
        gap = _KPI_GAP
        col = (room - gap * 3) / 4.0
        colors = self._stat_colors()
        sub_font = ui_font(9.5)
        for i, (val, (name, sub)) in enumerate(zip(self.counts, self._STATS)):
            box = QRectF(i * (col + gap), 0.0, col, _KPI_H)
            _shadow(p, box.adjusted(1.0, 0.0, -1.0, -2.0), _KPI_R)
            p.setPen(QtGui.QPen(theme.outline(), 1))
            # 运行中且有数据时给淡绿底，其余保持中性卡面，主次更清楚
            if i == 1 and val > 0:
                tint = QtGui.QColor(colors[i])
                tint.setAlpha(28 if theme.dark else 36)
                p.setBrush(tint)
            else:
                p.setBrush(theme.card(0.62 if theme.dark else 0.5))
            p.drawRoundedRect(box, _KPI_R, _KPI_R)
            # 顶部 3 px 语义色条（圆角卡顶部需要裁一下）
            bar_c = QtGui.QColor(colors[i])
            bar_c.setAlpha(180 if theme.dark else 210)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bar_c)
            p.drawRoundedRect(QRectF(box.left() + 1, box.top() + 1, box.width() - 2, 3.5), 2, 2)

            left = box.left() + _KPI_PAD
            right = box.right() - _KPI_PAD
            inner = right - left

            # 顶部：一个语义色小圆点 + 标签，让颜色和名字绑在一起（颜色不只在数字上）
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colors[i])
            p.drawEllipse(QRectF(left, box.top() + 11.0, 5.0, 5.0))
            p.setFont(ui_font(10))
            p.setPen(theme.text3())
            p.drawText(QRectF(left + 9.0, box.top() + 7.0, inner - 9.0, 13),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)

            # 中部：放大后的数字。单行 26 px 占 33 高，基线压在卡片中下
            p.setFont(ui_font(28, W.DemiBold, num=True))
            p.setPen(colors[i])
            p.drawText(QRectF(left, box.top() + 22.0, inner, 33),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, str(val))

            # 底部：英文副标，压在数字下面当脚注
            p.setFont(sub_font)
            p.setPen(theme.text3(0.6))
            p.drawText(QRectF(left, box.bottom() - 19.0, inner, 11),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, sub)

        # ── Provider 分布卡：标题行 + 一条堆叠条 + 一行图例
        panel = QRectF(0.0, _KPI_H + _OV_GAP, room, _DIST_H)
        _shadow(p, panel.adjusted(1.0, 0.0, -1.0, -2.0), _DIST_R)
        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.setBrush(theme.card(0.5))
        p.drawRoundedRect(panel, _DIST_R, _DIST_R)

        left = panel.left() + _DIST_PAD
        right = panel.right() - _DIST_PAD
        inner = right - left
        y = panel.top() + 9.0

        p.setFont(ui_font(10))
        p.setPen(theme.text3(0.85))
        p.drawText(QRectF(left, y, inner * 0.6, 12),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Provider 分布")
        p.setFont(ui_font(10))
        p.setPen(theme.text3(0.65))
        p.drawText(QRectF(left, y, inner, 12),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   f"{self.total} 个会话")

        # 堆叠条：一段一种 Provider 色，段与段之间留 2 px 的白缝（同色相邻时也能分开）
        bar = QRectF(left, y + 16.0, inner, 9.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(bar, 3.5, 3.5)
        if self.providers:
            share = max(1, self.total)
            x = bar.left()
            for pid, n in self.providers:
                w = max(2.0, inner * min(1.0, n / share))
                if x + w > bar.right():
                    w = max(2.0, bar.right() - x)
                p.setBrush(_provider_color(pid))
                p.drawRoundedRect(QRectF(x, bar.top(), w, bar.height()), 3.5, 3.5)
                x += w + 2.0

        # 图例：圆点 · 全名 · 条数 · 占比，横排一行；放不下就整体向右排、由外向内省略
        y = bar.bottom() + 8.0
        if not self.providers:
            p.setFont(ui_font(10))
            p.setPen(theme.text3(0.6))
            p.drawText(QRectF(left, y, inner, 12),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       "还没有可统计的会话")
            return

        x = left
        share = max(1, self.total)
        for pid, n in self.providers:
            pct = f"{100.0 * n / share:.0f}%"
            p.setFont(ui_font(10.5))
            name = provider_full_name(pid)
            name_w = float(QtGui.QFontMetrics(p.font()).horizontalAdvance(name))
            tail = f"  {n} · {pct}"
            tail_w = float(QtGui.QFontMetrics(p.font()).horizontalAdvance(tail))
            need = 9.0 + name_w + tail_w
            if x + need > right:
                break
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_provider_color(pid))
            p.drawEllipse(QRectF(x, y + 3.5, 5.0, 5.0))
            p.setPen(theme.text(0.85))
            p.drawText(QRectF(x + 9.0, y, name_w + 2.0, 12),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
            p.setPen(theme.text3(0.8))
            p.drawText(QRectF(x + 9.0 + name_w, y, tail_w + 4.0, 12),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, tail)
            x += need + 18.0


def _overview_height(provider_rows: int) -> float:
    """概览总高。分布卡的图例始终只占一行，所以高度与 Provider 条数无关。

    参数留着不删：调用方（`set_data` / 测试）按条数传，签名稳定，将来要按条数
    换行排版也不用改外部。
    """
    del provider_rows
    return _KPI_H + _OV_GAP + _DIST_H


class AgentList(QtWidgets.QWidget, Themed):
    """会话卡片列表。高度 = 卡片数 × 54，交给外层 ScrollArea 滚。

    卡片是**两行**（标题 + 徽标 / 来源 · 简路径 + 时间）。早期三行 74 高，
    在 616 宽的面板里一屏只放四条，读起来像功能列表；压到两行之后同样高度能
    放六条，路径只剩「项目 / 末级目录」，完整路径在 hover 时替换显示。
    """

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
        card = QRectF(0.6, top + 2.5, width - 1.2, _ROW_H - 5.0)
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
        p.drawRoundedRect(card, 9, 9)
        # 未选中卡补一道极淡描边：毛玻璃底上淡白填充边界本来就模糊，没这条线
        # 卡片会像糊在一起（浅色主题尤其明显）。选中卡用强调色描边，不叠这道。
        if selected:
            pen = QtGui.QPen(theme.accent)
            pen.setWidthF(1.2)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(card, 9, 9)
        else:
            pen = QtGui.QPen(theme.outline())
            pen.setWidthF(0.8)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(card, 9, 9)

        left = card.left() + _CARD_PAD
        right = card.right() - _CARD_PAD
        room = right - left

        # ── 第一行：状态小徽标（左）+ 标题。徽标放左边当「色标」，
        #    标题从统一位置起排，比贴右更容易纵向扫读。
        status_text = STATUS_LABELS.get(s.status, s.status)
        badge_font = ui_font(9.5, W.Medium)
        badge_w = float(QtGui.QFontMetrics(badge_font).horizontalAdvance(status_text)) + 13.0
        badge = QRectF(left, card.top() + 8.0, badge_w, 15.0)
        _pill(p, badge, status_text, _status_color(s.status), badge_font)

        when = _rel_time(s.updated_at, now)
        p.setFont(ui_font(10))
        when_w = float(QtGui.QFontMetrics(p.font()).horizontalAdvance(when)) if when else 0.0
        title_left = badge.right() + 8.0
        title_room = max(10.0, right - title_left - (when_w + 10.0 if when else 0.0))

        p.setFont(ui_font(12.5, W.DemiBold))
        p.setPen(theme.text())
        title = s.title or "（无标题）"
        if not s.on_disk:
            title += "  ·  文件缺失"
        p.drawText(QRectF(title_left, card.top() + 8.0, title_room, 15.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QtGui.QFontMetrics(p.font()).elidedText(
                       title, Qt.TextElideMode.ElideRight, int(title_room)))
        if when:
            p.setFont(ui_font(10))
            p.setPen(theme.text3(0.6))
            p.drawText(QRectF(right - when_w, card.top() + 8.0, when_w, 15.0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, when)

        # ── 第二行：来源圆点 + Provider 全名 · 项目/末级目录
        #    平时只给「项目 / 末级目录」（344 宽铺完整路径只会剩下省略号），
        #    悬停这一行时换成完整工作目录 —— 这就是「完整路径放在 hover 里」。
        meta_y = card.top() + 28.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_provider_color(s.provider_id))
        p.drawEllipse(QRectF(left, meta_y + 3.5, 5.0, 5.0))
        meta = provider_full_name(s.provider_id)
        hovered = index == self._hover
        if hovered and s.working_directory:
            meta += "   " + s.working_directory
        else:
            brief = _brief_path(s)
            if brief and brief != "—":
                meta += "   " + brief
        p.setFont(ui_font(10.5))
        p.setPen(theme.text2(0.85) if hovered else theme.text3(0.92))
        meta_room = max(10.0, room - 11.0)
        p.drawText(QRectF(left + 11.0, meta_y, meta_room, 13.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QtGui.QFontMetrics(p.font()).elidedText(
                       meta, Qt.TextElideMode.ElideMiddle if hovered
                       else Qt.TextElideMode.ElideRight, int(meta_room)))


class AgentDetail(QtWidgets.QWidget, Themed):
    """右侧详情：会话头 / Token 使用情况 / 会话信息 / 两个操作。

    整块自绘，避免堆几十个控件。现在它是一张**滑出式卡片**：默认不显示，点一行
    会话才展开，所以它必须自带卡面（淡底 + 描边 + 投影）才能从背景里立起来。
    早期它是常驻栏，靠左侧一条 1px 竖线分区；改成浮出层之后竖线反而是多余的。

    右上角一个小叉（`G.CLOSE`）收回面板，走 `action` 发 `"close"`，由页面收起。
    操作按钮固定在底部、按矩形命中；中间的信息区按剩余高度裁剪（`limit`），
    面板被压矮时宁少一行，也不让文字压到按钮上。
    """

    action = QtCore.Signal(str)

    _ACTIONS = (
        ("open_session", G.PLAY, "打开会话"),
        ("copy_id", _ICON_COPY, "复制 Session ID"),
        ("open_dir", G.OPEN, "打开项目目录"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.session: AgentSession | None = None
        self.meta_of = None                 # provider_id → manifest（页面注入；None = 旧回退）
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

    def can_open(self, s: AgentSession | None = None) -> bool:
        """capabilities 门控（G3.2）：manifest 的 can_open 优先；meta_of 缺席
        （假 Service）回退 claude/dsh 白名单，与历史行为一致。"""
        s = s if s is not None else self.session
        if s is None:
            return False
        if self.meta_of is not None:
            meta = self.meta_of(s.provider_id)
            if meta is not None:
                return bool(meta.get("can_open"))
        return s.provider_id in ("claude", "dsh")

    def provider_name(self, provider_id: str) -> str:
        """详情面板的 Provider 全名：manifest 优先，未知回退 model 标签表。"""
        if self.meta_of is not None:
            meta = self.meta_of(provider_id)
            if meta is not None:
                return str(meta.get("name") or provider_id)
        return provider_full_name(provider_id)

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
        card = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)

        # 浮出层：一层投影 + 一张淡底描边卡。收起时整块 `hide()`，所以这里
        # 不必考虑「半展开」的过渡态，画满即可。
        _shadow(p, card, 13.0)
        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.setBrush(theme.card(0.86 if theme.dark else 0.95))
        p.drawRoundedRect(card, 13, 13)

        pad = 12.0
        left = card.left() + pad
        right = card.right() - pad - 16.0      # 右上角给收起按钮让出位置
        room = right - left
        s = self.session
        self._acts = []

        y = card.top() + 10.0

        # ── 收起按钮：右上角一个小叉，命中区 18×18
        close_box = QRectF(card.right() - 27.0, card.top() + 8.0, 18.0, 18.0)
        self._acts.append((close_box, "close", True))
        hot_close = self._hover == len(self._acts) - 1
        if hot_close:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.hover())
            p.drawRoundedRect(close_box, 6, 6)
        p.setFont(icon_font(9))
        p.setPen(theme.text2() if hot_close else theme.text3(0.8))
        p.drawText(close_box, Qt.AlignmentFlag.AlignCenter, G.CLOSE)

        if s is None:
            p.setFont(ui_font(11.5))
            p.setPen(theme.text3())
            p.drawText(card.adjusted(pad, 18, -pad, -pad), Qt.AlignmentFlag.AlignCenter,
                       "选择左侧会话查看详情")
            return

        # ── 标题（单行省略：面板只有 ~240px，两行换行会挤掉 Token 区）
        p.setFont(ui_font(13, W.DemiBold))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(QRectF(left, y, room, 19),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(s.title or "（无标题）", Qt.TextElideMode.ElideRight,
                                 int(room)))
        y += 21.0

        # ── 状态胶囊 + Provider 胶囊（+ 右侧模型名，放得下才画）
        status_text = STATUS_LABELS.get(s.status, s.status)
        bf = ui_font(10.5, W.Medium)
        bw = float(QtGui.QFontMetrics(bf).horizontalAdvance(status_text)) + 16.0
        _pill(p, QRectF(left, y, bw, 17), status_text, _status_color(s.status), bf)

        name = self.provider_name(s.provider_id)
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
        acts_h = len(self._ACTIONS) * _ACT_H + (len(self._ACTIONS) - 1) * _ACT_GAP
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
                             glyph_pixmap(_ICON_COPY, 11,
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
            # 深色主题：格子要比卡面亮（白 70%）。浅色主题反过来 —— 白卡上再叠白
            # 等于没画（实测 #f8f8fa 底上铺 #fafbfc，肉眼分不出），必须换成淡黑。
            p.setPen(Qt.PenStyle.NoPen)
            if theme.dark:
                p.setBrush(theme.card(0.7))
            else:
                tint = QtGui.QColor(theme.text())
                tint.setAlphaF(0.075)
                p.setBrush(tint)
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
        #    按钮数量会随功能增加（现在是「打开会话 / 复制 ID / 打开目录」三项），
        #    25 高 + 5 间距在 329 的面板里已经容不下四行会话信息了，所以压到
        #    23 高、4 间距：三项正好省出 7 px，刚好够「最后活动」那一行。
        for i, (kind, glyph, text) in enumerate(self._ACTIONS):
            rect = QRectF(left, acts_top + i * (_ACT_H + _ACT_GAP), room, _ACT_H)
            enabled = (kind == "copy_id" or (kind == "open_session" and self.can_open())
                       or has_dir)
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
            label = text
            if kind == "open_session" and s is not None:
                label = "在终端打开" if s.provider_id == "claude" else "切到 Harness"
            if self._flash == kind:
                label = "已打开" if kind == "open_session" else "已复制"
            p.drawText(QRectF(rect.left() + 31, rect.top(), rect.width() - 40,
                              rect.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            p.setOpacity(1.0)



def _open_session(s: AgentSession, windows=None) -> tuple[bool, str]:
    """打开对应工具的会话。

    Claude Code：新开终端，在工作目录执行 `claude --resume <id>`。
    DeepSeek Harness：把桌面应用唤到前台（见 `_open_dsh` 的说明）。
    `windows` 是 `ctx.windows`（`WindowService`），只用来唤窗口，缺失时退化成直接启动。
    """
    raw = _session_id_of(s)
    if not raw:
        return False, "没有可用的 Session ID"
    if s.provider_id == "claude":
        return _open_claude(s, raw)
    if s.provider_id == "dsh":
        return _open_dsh(windows)
    return False, "不支持的 Provider"


def _open_claude(s: AgentSession, raw_id: str) -> tuple[bool, str]:
    """在新终端里 resume Claude 会话。优先 Windows Terminal，没有就回退 cmd。"""
    cwd = s.working_directory or ""
    if cwd and not os.path.isdir(cwd):
        cwd = ""
    cmd = f'claude --resume "{raw_id}"'
    # Windows Terminal
    wt = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WindowsApps\wt.exe")
    if os.path.isfile(wt):
        args = ["-d", cwd] if cwd else []
        args += ["--", "cmd", "/k", cmd]
        if bg.launch(wt, args):
            return True, "已在终端打开 Claude 会话"
    # 回退：普通 cmd
    start = ["cmd", "/c", "start", "cmd", "/k", cmd]
    if cwd:
        start = ["cmd", "/c", "start", "cmd", "/k", f"cd /d \"{cwd}\" && {cmd}"]
    try:
        import subprocess
        subprocess.Popen(start, creationflags=0x00000008 | 0x00000200)
        return True, "已在终端打开 Claude 会话"
    except Exception:
        return False, "打开终端失败，请确认已安装 Claude Code"


_DSH_EXE = "DeepSeek Harness.exe"
"""桌面应用的进程名，唤起窗口时按它找进程。"""

_DSH_PATHS = (
    r"%LOCALAPPDATA%\Programs\DeepSeek Harness\DeepSeek Harness.exe",
    r"%LOCALAPPDATA%\Programs\DeepSeek-Harness\DeepSeek Harness.exe",
    r"%PROGRAMFILES%\DeepSeek Harness\DeepSeek Harness.exe",
    r"%PROGRAMFILES%\DeepSeek\DeepSeek Harness.exe",
    r"D:\deepSeek\DeepSeek Harness.exe",
)
"""兜底安装位置。优先用注册表里 `dsh://` 协议登记的路径，那才是真的装在哪。"""


def _dsh_exe() -> str:
    """定位 Harness 的可执行文件：先读协议注册项，再试常见安装目录。"""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"SOFTWARE\Classes\dsh\shell\open\command") as key:
            command = str(winreg.QueryValueEx(key, "")[0] or "")
        # 形如 "D:\deepSeek\DeepSeek Harness.exe" "%1"
        if command.startswith('"'):
            end = command.find('"', 1)
            exe = command[1:end] if end > 0 else ""
            if exe and os.path.isfile(exe):
                return exe
    except Exception:  # noqa: BLE001
        pass
    for raw in _DSH_PATHS:
        exe = os.path.expandvars(raw)
        if os.path.isfile(exe):
            return exe
    return ""


def _open_dsh(windows=None) -> tuple[bool, str]:
    """把 DeepSeek Harness 唤到前台。

    桌面端没有「按会话 ID 直达」的能力：`main.js` 里的 `open-url` 只认完全相等的
    `dsh://open`（且 Windows 上根本不触发），第二实例只聚焦窗口、不解析 argv，
    前端也不从 URL 恢复会话。所以这里能做的是把应用唤出来，会话仍由用户在列表里点。

    关到托盘时窗口 `IsWindowVisible` 是 False。**不能** `ShowWindow(SW_SHOW)` 强显：
    Electron 仍以为自己在托盘里，合成器停摆 —— 画面停在旧帧、点哪都没反应。
    正确做法是替用户点一下托盘图标（`show_from_tray`），让应用自己 `show() + focus()`。
    """
    if windows is not None:
        try:
            if windows.show_from_tray(_DSH_EXE):
                return True, "已切到 DeepSeek Harness，会话请在列表中选择"
            hwnd = windows.find_app_window(_DSH_EXE)
            if hwnd and windows.activate(hwnd):
                return True, "已切到 DeepSeek Harness，会话请在列表中选择"
            if windows.find_main_window(_DSH_EXE):
                return False, "Harness 已在运行，但没能切到前台"
        except Exception:  # noqa: BLE001
            pass
    exe = _dsh_exe()
    if exe and bg.launch(exe):
        return True, "已启动 DeepSeek Harness，会话请在列表中选择"
    return False, "未找到 DeepSeek Harness"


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
        self._detail_open = False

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

        # ── 数据概览：四张 KPI 卡 + 一条分布，正好一屏宽，不需要段标题
        self.overview = _Overview()

        # ── 会话监控：搜索独占一行，筛选胶囊与排序在第二行
        #    616 的展开宽度里，搜索框 + 三个 Provider 胶囊 + 排序挤一行会把
        #    「DeepSeek Harness」压到排序控件底下（真机实测），所以拆两行。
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
        self.tools.setLayout(vbox(self.search, self.filters, spacing=8))

        self.status = Label("", 11, level=3)
        self.status.hide()

        # ── 左栏：会话卡片
        self.lst = AgentList()
        self.lst.picked.connect(self._on_pick)
        self.scroll = ScrollArea()
        self.scroll.inner.setLayout(vbox(self.lst, None))

        # ── 右栏：详情（滑出式，默认收起）
        #  262 是「Input / Output 两列 + Cache Read / Cache Write 两列」不省略的
        #  下限。收起时不占位置，列表因此拿到完整的 616 宽，标题不再被省略号吃掉。
        self.detail = AgentDetail()
        self.detail.setFixedWidth(int(_DETAIL_W))
        self.detail.meta_of = self._meta_of          # G3.2：capabilities/全名走 manifest
        self.detail.action.connect(self._on_action)
        self.detail.hide()

        self.body = QtWidgets.QWidget()
        self.body.setLayout(hbox((self.scroll, 1), self.detail, spacing=10))

        self.setLayout(vbox(self.header, self.overview, self.tools, self.status,
                            (self.body, 1), spacing=10))
        self.destroyed.connect(self._on_destroyed)

    # ------------------------------------------------------------ 尺寸适配
    def resizeEvent(self, e):
        super().resizeEvent(e)
        width = e.size().width()
        narrow = width < 520
        if narrow != self._narrow:
            self._narrow = narrow
            self._layout_body()

    def _layout_body(self) -> None:
        """按「是否窄栏 × 详情是否展开」把两块摆好。

        窄栏（<520）放不下列表和 262 宽的详情，所以改成一次只看一块：没点会话
        时全是列表，点了就整块换成详情，靠详情右上角的叉回来。这时详情要拉满
        整个宽度 —— 只占 262 会留下一条空荡荡的右半边。
        """
        open_ = self._detail_open
        if self._narrow:
            self.scroll.setVisible(not open_)
            self.detail.setVisible(open_)
            if open_:
                self.detail.setFixedWidth(max(220, self.width()))
        else:
            self.detail.setFixedWidth(int(_DETAIL_W))
            self.scroll.show()
            self.detail.setVisible(open_)

    def _set_detail_open(self, open_: bool) -> None:
        if open_ == self._detail_open:
            return
        self._detail_open = open_
        self._layout_body()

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
                return "没有检测到 Claude Code / DeepSeek Harness / Cursor"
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
        # 选中项只用来决定「点开详情时看哪一条」，所以被筛掉时静默落到第一条，
        # 不主动展开面板 —— 展开是用户的动作，不是筛选的副作用。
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
        """点一行会话：选中它并展开详情。

        再点同一行则是收起 —— 列表占满宽度时用户想「回去看列表」，最自然的
        动作就是再点一下当前这条，不用去右上角找小叉。
        """
        same = session.id == self._selected_id and self._detail_open
        self._selected_id = session.id
        self.lst.sel_id = self._selected_id
        self.lst.set_rows(self._visible(), self._empty_text())
        self.detail.set_session(session)
        self._set_detail_open(not same)

    def _meta_of(self, provider_id: str):
        """Provider manifest 查询（G3.2）：转发 service；假 Service 没有
        provider_meta 时返回 None，详情面板回退 model 标签表与旧白名单。"""
        getter = getattr(self.service, "provider_meta", None)
        return getter(provider_id) if getter else None

    def _on_action(self, kind: str):
        if kind == "close":
            self._on_pick_close()
            return
        s = self._selected()
        if s is None:
            return
        if kind == "copy_id":
            QtWidgets.QApplication.clipboard().setText(_session_id_of(s))
            self.detail.flash(kind)
            return
        if kind == "open_session":
            if not self.detail.can_open(s):
                return                      # capabilities 关掉的按钮，点击也不动作
            ok, msg = _open_session(s, getattr(self.ctx, "windows", None))
            self.detail.flash(kind)
            if msg:
                self.status.setText(msg)
                self.status.show()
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

    def _on_pick_close(self) -> None:
        self._set_detail_open(False)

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
