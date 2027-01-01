# -*- coding: utf-8 -*-
"""通用控件：全部自绘、跟随主题；背景透明，直接落在毛玻璃上。"""
from __future__ import annotations

import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from .anim import Spring, clamp
from .theme import G, W, icon_font, theme, ui_font

Qt = QtCore.Qt
AA = QtGui.QPainter.RenderHint.Antialiasing


def painter(w: QtWidgets.QWidget) -> QtGui.QPainter:
    p = QtGui.QPainter(w)
    p.setRenderHint(AA)
    p.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing)
    p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
    return p


class Themed:
    """混入：主题切换时自动重绘。"""
    def _hook_theme(self):
        theme.changed.connect(self._on_theme)

    def _on_theme(self):
        try:
            self.update()
        except RuntimeError:
            pass


class Hoverable(QtWidgets.QWidget, Themed):
    clicked = QtCore.Signal()
    right_clicked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hover = Spring(0, 420, 1.0, 0.01)
        self._press = Spring(0, 600, 0.7, 0.01)
        self._timer = QtCore.QTimer(self, interval=16, timeout=self._tick)
        self._last = time.perf_counter()
        self._hook_theme()

    def _kick(self):
        if not self._timer.isActive():
            self._last = time.perf_counter()
            self._timer.start()

    def _tick(self):
        now = time.perf_counter()
        dt = min(0.05, now - self._last)
        self._last = now
        self._hover.step(dt)
        self._press.step(dt)
        self.update()
        if self._hover.rest and self._press.rest:
            self._timer.stop()

    def enterEvent(self, e):
        self._hover.to(1)
        self._kick()

    def leaveEvent(self, e):
        self._hover.to(0)
        self._press.to(0)
        self._kick()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press.to(1)
            self._kick()
        e.accept()

    def mouseReleaseEvent(self, e):
        self._press.to(0)
        self._kick()
        if self.rect().contains(e.position().toPoint()):
            if e.button() == Qt.MouseButton.LeftButton:
                self.clicked.emit()
            elif e.button() == Qt.MouseButton.RightButton:
                self.right_clicked.emit()
        e.accept()

    def press_scale(self) -> float:
        return 1.0 - 0.06 * self._press.x


class IconButton(Hoverable):
    """圆形图标按钮：悬停时出现半透明白底。"""
    def __init__(self, glyph: str, size: int = 32, icon_px: int = 15, tip: str = "", parent=None,
                 filled: bool = False):
        super().__init__(parent)
        self.glyph = glyph
        self.icon_px = icon_px
        self.filled = filled
        self.active = False
        self.color: QtGui.QColor | None = None
        self.setFixedSize(size, size)
        if tip:
            self.setToolTip(tip)

    def set_glyph(self, g: str):
        if g != self.glyph:
            self.glyph = g
            self.update()

    def set_active(self, on: bool):
        if on != self.active:
            self.active = on
            self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        if self.active:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.color or theme.fill())
            p.drawEllipse(r)
        elif self.filled or self._hover.x > 0.01:
            bg = QtGui.QColor(theme.card() if self.filled else theme.hover())
            if not self.filled:
                bg.setAlphaF(bg.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawEllipse(r)
        p.setFont(icon_font(self.icon_px))
        fg = QtGui.QColor(20, 20, 24) if self.active else (self.color or theme.text(0.9))
        if self.active and self.color is not None:
            fg = QtGui.QColor("white")
        p.setPen(fg)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.glyph)


class PillButton(Hoverable):
    """胶囊按钮：图标 + 文字。min_width 给文字留足空间，避免被布局挤压后省略。"""
    def __init__(self, text: str, glyph: str = "", parent=None, height: int = 30, primary: bool = False,
                 min_width: int = 0):
        super().__init__(parent)
        self.text = text
        self.glyph = glyph
        self.primary = primary
        self._min_w = int(min_width)
        self.setFixedHeight(height)
        self._fit()

    def _fit(self):
        fm = QtGui.QFontMetrics(ui_font(12.5, W.Medium))
        w = fm.horizontalAdvance(self.text) + 26 + (20 if self.glyph else 0)
        self.setMinimumWidth(max(self._min_w, min(w, self.maximumWidth())))

    def set_text(self, t: str):
        self.text = t
        self._fit()
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        if not self.isEnabled():
            p.setOpacity(0.4)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        bg = theme.fill() if self.primary else theme.card(1.0 + 0.6 * self._hover.x)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        fg = QtGui.QColor(20, 20, 24) if self.primary else theme.text(0.92)
        p.setPen(fg)
        x = r.x() + 13
        if self.glyph:
            p.setFont(icon_font(13))
            p.drawText(QtCore.QRectF(x, r.y(), 16, r.height()), Qt.AlignmentFlag.AlignCenter, self.glyph)
            x += 20
        p.setFont(ui_font(12.5, W.Medium))
        tw = r.right() - x - 11
        p.drawText(QtCore.QRectF(x, r.y(), tw, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QtGui.QFontMetrics(p.font()).elidedText(self.text, Qt.TextElideMode.ElideRight, int(tw)))


class Label(QtWidgets.QWidget, Themed):
    """主题文字：level 1/2/3 = 主/次/弱。支持省略号与可选滚动(marquee)。"""
    clicked = QtCore.Signal()

    def __init__(self, text: str = "", px: float = 13, weight=W.Normal, level: int = 1, parent=None,
                 align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, num: bool = False,
                 color: QtGui.QColor | None = None, wrap: bool = False):
        super().__init__(parent)
        # 构造期就兜成 str：`horizontalAdvance` 只吃 str，数字会直接抛 TypeError
        # （`setText` 那道兜底挡不住构造参数）。
        self._text = str(text) if text else ""
        self.font_ = ui_font(px, weight, num)
        self.level = level
        self.align = align
        self.color = color
        self.wrap = wrap
        fm = QtGui.QFontMetrics(self.font_)
        if not wrap:
            self.setFixedHeight(fm.height() + 2)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred if not wrap else QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed if not wrap else QtWidgets.QSizePolicy.Policy.Minimum)
        self._hook_theme()

    def hasHeightForWidth(self) -> bool:
        return self.wrap

    def heightForWidth(self, w: int) -> int:
        fm = QtGui.QFontMetrics(self.font_)
        if not self.wrap:
            return fm.height() + 2
        box = QtCore.QRect(0, 0, max(1, w - 4), 100000)
        return max(fm.height() + 2, fm.boundingRect(box, int(Qt.TextFlag.TextWordWrap),
                                                    self._text or "").height() + 2)

    def sizeHint(self):
        fm = QtGui.QFontMetrics(self.font_)
        if self.wrap:
            w = self.width() or 320
            return QtCore.QSize(w, self.heightForWidth(w))
        return QtCore.QSize(fm.horizontalAdvance(self._text) + 4, fm.height() + 2)

    def minimumSizeHint(self):
        if self.wrap:
            return QtCore.QSize(0, QtGui.QFontMetrics(self.font_).height() + 2)
        return QtCore.QSize(0, QtGui.QFontMetrics(self.font_).height() + 2)

    def setText(self, t: str):
        # str 兜底：信号直连传进 float 时存成数字会让 sizeHint 刷 TypeError
        # （G4 滑杆 moved→setText 直连踩过），这里兜成可画文本。
        t = str(t) if t else ""
        if t != self._text:
            self._text = t
            self.updateGeometry()
            self.update()

    def text(self) -> str:
        return self._text

    def set_color(self, c: QtGui.QColor | None):
        self.color = c
        self.update()

    def mouseReleaseEvent(self, e):
        self.clicked.emit()

    def paintEvent(self, e):
        p = painter(self)
        p.setFont(self.font_)
        c = self.color or (theme.text() if self.level == 1 else theme.text2() if self.level == 2 else theme.text3())
        p.setPen(c)
        r = QtCore.QRectF(self.rect())
        if self.wrap:
            p.drawText(r, int(self.align) | int(Qt.TextFlag.TextWordWrap), self._text)
        else:
            fm = QtGui.QFontMetrics(self.font_)
            p.drawText(r, self.align, fm.elidedText(self._text, Qt.TextElideMode.ElideRight, int(r.width())))


class Slider(QtWidgets.QWidget, Themed):
    """iOS 控制中心风格的粗滑块：整条可拖，左侧图标，填充为白色。"""
    moved = QtCore.Signal(float)        # 拖动中（0..1）
    released = QtCore.Signal(float)
    icon_clicked = QtCore.Signal()

    def __init__(self, glyph: str, parent=None, height: int = 34):
        super().__init__(parent)
        self.glyph = glyph
        self.value = 0.0
        self.shown = Spring(0, 520, 1.0, 0.002)
        self.dragging = False
        self.label = ""
        self.setFixedHeight(height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._t = QtCore.QTimer(self, interval=16, timeout=self._tick)
        self._last = time.perf_counter()
        self._hook_theme()

    def set_value(self, v: float, animate: bool = True):
        if self.dragging:
            return
        self.value = clamp(v, 0, 1)
        self.shown.to(self.value)
        if not animate:
            self.shown.snap(self.value)
        self._kick()

    def _kick(self):
        if not self._t.isActive():
            self._last = time.perf_counter()
            self._t.start()

    def _tick(self):
        now = time.perf_counter()
        self.shown.step(min(0.05, now - self._last))
        self._last = now
        self.update()
        if self.shown.rest:
            self._t.stop()

    def _val_at(self, x: float) -> float:
        return clamp(x / max(1, self.width()), 0, 1)

    def mousePressEvent(self, e):
        if e.position().x() < self.height() * 0.9:
            self._icon_press = True
            return
        self._icon_press = False
        self.dragging = True
        self.value = self._val_at(e.position().x())
        self.shown.to(self.value)
        self._kick()
        self.moved.emit(self.value)

    def mouseMoveEvent(self, e):
        if self.dragging:
            self.value = self._val_at(e.position().x())
            self.shown.to(self.value)
            self._kick()
            self.moved.emit(self.value)

    def mouseReleaseEvent(self, e):
        if getattr(self, "_icon_press", False):
            self._icon_press = False
            self.icon_clicked.emit()
            return
        if self.dragging:
            self.dragging = False
            self.released.emit(self.value)

    def wheelEvent(self, e):
        """滑块不响应滚轮（只允许点击与拖动），滚轮事件交给外层。"""
        e.ignore()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = r.height() / 2
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p.fillPath(path, theme.track())
        v = clamp(self.shown.x, 0, 1)
        if v > 0:
            fw = max(r.height(), r.width() * v)
            fr = QtCore.QRectF(r.x(), r.y(), fw, r.height())
            fp = QtGui.QPainterPath()
            fp.addRoundedRect(fr, rad, rad)
            p.fillPath(fp, theme.fill())
        # 图标：在填充上用深色，在轨道上用主题色
        p.setFont(icon_font(14))
        p.setPen(QtGui.QColor(30, 30, 34) if v * r.width() > r.height() * 0.8 else theme.text(0.85))
        p.drawText(QtCore.QRectF(r.x(), r.y(), r.height() * 1.05, r.height()), Qt.AlignmentFlag.AlignCenter, self.glyph)
        txt = self.label or f"{round(v * 100)}"
        p.setFont(ui_font(11.5, W.Medium, num=True))
        p.setPen(QtGui.QColor(30, 30, 34, 170) if v > 0.9 else theme.text2())
        p.drawText(r.adjusted(0, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, txt)


class Tile(Hoverable):
    """控制中心磁贴：圆形图标 + 标题 + 副标题；on 时图标圆为蓝色。"""
    def __init__(self, glyph: str, title: str, parent=None, height: int = 52):
        super().__init__(parent)
        self.glyph = glyph
        self.title = title
        self.sub = ""
        self.on = False
        self.enabled_ = True
        self.on_spring = Spring(0, 380, 0.85, 0.005)
        self.setFixedHeight(height)
        self.setMinimumWidth(120)

    def set_state(self, on: bool, sub: str = "", enabled: bool = True):
        changed = on != self.on or sub != self.sub or enabled != self.enabled_
        self.on, self.sub, self.enabled_ = on, sub, enabled
        self.on_spring.to(1.0 if on else 0.0)
        if changed:
            self._kick()

    def _tick(self):
        self.on_spring.step(0.016)
        super()._tick()
        if not self.on_spring.rest and not self._timer.isActive():
            self._timer.start()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(1.0 + 0.5 * self._hover.x))
        p.drawRoundedRect(r, 16, 16)
        d = r.height() - 16
        cr = QtCore.QRectF(r.x() + 8, r.y() + 8, d, d)
        t = clamp(self.on_spring.x, 0.0, 1.0)
        off = theme.track()
        on = theme.on_color()
        col = QtGui.QColor(
            round(off.red() + (on.red() - off.red()) * t),
            round(off.green() + (on.green() - off.green()) * t),
            round(off.blue() + (on.blue() - off.blue()) * t),
            round(off.alpha() + (255 - off.alpha()) * t))
        p.setBrush(col)
        p.drawEllipse(cr)
        p.setFont(icon_font(15))
        p.setPen(theme.on_fg() if t > 0.5 else theme.text(0.85))
        p.drawText(cr, Qt.AlignmentFlag.AlignCenter, self.glyph)
        tx = cr.right() + 9
        tw = r.right() - tx - 6
        a = 1.0 if self.enabled_ else 0.45
        p.setFont(ui_font(12.5, W.DemiBold))
        p.setPen(theme.text(a))
        fm = QtGui.QFontMetrics(p.font())
        if self.sub:
            p.drawText(QtCore.QRectF(tx, r.y() + 7, tw, r.height() / 2 - 5),
                       Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(self.title, Qt.TextElideMode.ElideRight, int(tw)))
            p.setFont(ui_font(11))
            fm2 = QtGui.QFontMetrics(p.font())
            p.setPen(theme.text2(a))
            p.drawText(QtCore.QRectF(tx, r.center().y() + 1, tw, r.height() / 2 - 6),
                       Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                       fm2.elidedText(self.sub, Qt.TextElideMode.ElideRight, int(tw)))
        else:
            p.drawText(QtCore.QRectF(tx, r.y(), tw, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(self.title, Qt.TextElideMode.ElideRight, int(tw)))


class Segmented(QtWidgets.QWidget, Themed):
    """分段选择：选中项半透明白色圆角底，底块弹性滑动。"""
    changed = QtCore.Signal(int)

    def __init__(self, items: list[str], parent=None, height: int = 28):
        super().__init__(parent)
        self.items = items
        self.index = 0
        self.pos_ = Spring(0, 520, 0.72, 0.002)
        self.setFixedHeight(height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        fm = QtGui.QFontMetrics(ui_font(12, W.Medium))
        self.setMinimumWidth(sum(fm.horizontalAdvance(t) + 24 for t in items))
        self._t = QtCore.QTimer(self, interval=16, timeout=self._tick)
        self._hook_theme()

    def set_index(self, i: int, emit: bool = False):
        i = int(clamp(i, 0, len(self.items) - 1))
        if i != self.index:
            self.index = i
            self.pos_.to(i)
            self._t.start()
            if emit:
                self.changed.emit(i)

    def _tick(self):
        self.pos_.step(0.016)
        self.update()
        if self.pos_.rest:
            self._t.stop()

    def mouseReleaseEvent(self, e):
        n = len(self.items)
        self.set_index(int(e.position().x() / max(1, self.width()) * n), emit=True)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        n = len(self.items)
        cw = r.width() / n
        sel = QtCore.QRectF(r.x() + cw * self.pos_.x + 2, r.y() + 2, cw - 4, r.height() - 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.active_pill())
        p.drawRoundedRect(sel, sel.height() / 2, sel.height() / 2)
        p.setFont(ui_font(12, W.Medium))
        for i, t in enumerate(self.items):
            p.setPen(theme.pill_text() if i == self.index else theme.text(0.6))
            p.drawText(QtCore.QRectF(r.x() + cw * i, r.y(), cw, r.height()), Qt.AlignmentFlag.AlignCenter, t)


class Combo(QtWidgets.QWidget, Themed):
    """下拉选择：自绘圆角框，点开是主题化菜单（替代系统 QComboBox）。"""

    changed = QtCore.Signal(int)

    def __init__(self, items=(), parent=None, width: int = 240):
        super().__init__(parent)
        self.items = list(items)
        self.index = 0
        self.setFixedSize(width, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hook_theme()
        self.setToolTip(self.current())

    def set_items(self, items, index: int = 0):
        self.items = list(items)
        self.index = int(clamp(index, 0, max(0, len(self.items) - 1)))
        self.setToolTip(self.current())
        self.update()

    def set_index(self, i: int, emit: bool = False):
        i = int(clamp(i, 0, max(0, len(self.items) - 1)))
        if i != self.index:
            self.index = i
            self.setToolTip(self.current())
            self.update()
            if emit:
                self.changed.emit(i)

    def current(self) -> str:
        return self.items[self.index] if self.items else ""

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self.items:
            return
        menu = QtWidgets.QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        menu.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        menu.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint)
        bg, fg, sel = theme.menu_qss()
        menu.setStyleSheet(
            f"QMenu{{background:{bg};border-radius:12px;padding:6px;color:{fg};"
            "font-family:'HarmonyOS Sans','Microsoft YaHei UI';font-size:13px}"
            "QMenu::item{padding:6px 18px 6px 12px;border-radius:8px}"
            f"QMenu::item:selected{{background:{sel}}}"
            "QMenu::indicator{width:0}")
        for i, text in enumerate(self.items):
            act = menu.addAction(("✓ " if i == self.index else "    ") + text)
            act.setData(i)
        picked = menu.exec(self.mapToGlobal(QtCore.QPoint(0, self.height() + 4)))
        if picked is not None:
            self.set_index(int(picked.data()), emit=True)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.setBrush(theme.card(0.9))
        p.drawRoundedRect(r, 9, 9)
        p.setFont(ui_font(12, W.Medium))
        p.setPen(theme.text())
        box = r.adjusted(10, 0, -24, 0)
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(self.current(), Qt.TextElideMode.ElideRight, int(box.width())))
        p.setFont(icon_font(11))
        p.setPen(theme.text(0.55))
        p.drawText(r.adjusted(0, 0, -9, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, G.DOWN)


class Sparkline(QtWidgets.QWidget, Themed):
    def __init__(self, parent=None, color: QtGui.QColor | None = None, fixed_max: float | None = None,
                 smooth: bool = True, dot: bool = True):
        super().__init__(parent)
        self.values: list[float] = []
        self.color = color
        self.fixed_max = fixed_max
        self.baseline: float | None = None
        self.smooth = smooth
        self.dot = dot
        self._hook_theme()

    def set_values(self, vals, baseline: float | None = None):
        self.values = [float(v) for v in vals if v is not None]
        self.baseline = baseline
        self.update()

    def set_color(self, color: QtGui.QColor | None):
        if color != self.color:
            self.color = color
            self.update()

    @staticmethod
    def _build_path(pts: list[QtCore.QPointF], smooth: bool) -> QtGui.QPainterPath:
        path = QtGui.QPainterPath(pts[0])
        if not smooth or len(pts) < 3:
            for pt in pts[1:]:
                path.lineTo(pt)
            return path
        # 中点二次贝塞尔：平滑无尖角，且不会像 Catmull-Rom 那样在 0%/100% 边界处过冲
        for i in range(1, len(pts) - 1):
            mid = QtCore.QPointF((pts[i].x() + pts[i + 1].x()) * 0.5,
                                 (pts[i].y() + pts[i + 1].y()) * 0.5)
            path.quadTo(pts[i], mid)
        path.lineTo(pts[-1])
        return path

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(2, 4, -4, -3)
        if r.width() <= 2 or r.height() <= 2:
            return
        col = QtGui.QColor(self.color or theme.text(0.8))
        if self.fixed_max:
            mid_y = r.bottom() - 0.5 * r.height()
            p.setPen(QtGui.QPen(theme.text3(0.22), 1, Qt.PenStyle.DashLine))
            p.drawLine(QtCore.QPointF(r.x(), mid_y), QtCore.QPointF(r.right(), mid_y))
        if len(self.values) < 2:
            # 采样点不足时画一条极淡底线，避免卡片下半部分像空白断层
            base = QtGui.QColor(col)
            base.setAlpha(42)
            p.setPen(QtGui.QPen(base, 1.2, Qt.PenStyle.DashLine))
            p.drawLine(QtCore.QPointF(r.x(), r.bottom() - 1), QtCore.QPointF(r.right(), r.bottom() - 1))
            return
        vs = self.values
        lo = 0.0 if self.fixed_max else min(vs + ([self.baseline] if self.baseline is not None else []))
        hi = self.fixed_max or max(vs + ([self.baseline] if self.baseline is not None else []))
        if hi - lo < 1e-9:
            hi = lo + 1
        n = len(vs)
        pts = [QtCore.QPointF(r.x() + r.width() * i / (n - 1),
                              r.bottom() - max(0.0, min(1.0, (v - lo) / (hi - lo))) * r.height())
               for i, v in enumerate(vs)]
        path = self._build_path(pts, self.smooth)
        fill = QtGui.QPainterPath(path)
        fill.lineTo(pts[-1].x(), r.bottom())
        fill.lineTo(pts[0].x(), r.bottom())
        fill.closeSubpath()
        g = QtGui.QLinearGradient(0, r.top(), 0, r.bottom())
        c1, c2, c3 = QtGui.QColor(col), QtGui.QColor(col), QtGui.QColor(col)
        c1.setAlpha(82)
        c2.setAlpha(24)
        c3.setAlpha(0)
        g.setColorAt(0.0, c1)
        g.setColorAt(0.65, c2)
        g.setColorAt(1.0, c3)
        p.fillPath(fill, g)
        if self.baseline is not None:
            y = r.bottom() - (self.baseline - lo) / (hi - lo) * r.height()
            p.setPen(QtGui.QPen(theme.text3(), 1, Qt.PenStyle.DashLine))
            p.drawLine(QtCore.QPointF(r.x(), y), QtCore.QPointF(r.right(), y))
        p.setPen(QtGui.QPen(col, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
        if self.dot:
            last = pts[-1]
            halo = QtGui.QColor(col)
            halo.setAlpha(68)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(last, 4.5, 4.5)
            p.setBrush(col)
            p.drawEllipse(last, 2.3, 2.3)


class Card(QtWidgets.QFrame, Themed):
    """轻卡片：极淡的白色圆角底（无描边、无分割线）。"""
    def __init__(self, parent=None, radius: float = 18, alpha: float = 1.0):
        super().__init__(parent)
        self.radius = radius
        self.alpha = alpha
        self._hook_theme()

    def paintEvent(self, e):
        p = painter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(self.alpha))
        p.drawRoundedRect(QtCore.QRectF(self.rect()), self.radius, self.radius)


class ScrollArea(QtWidgets.QScrollArea):
    """透明滚动区，细滚动条，滚轮带弹簧阻尼。

    Qt 默认滚轮是「每档 3 行 = 60 px」的瞬移，在一屏 380 高的岛里就是一次跳掉
    六分之一，眼睛跟不上，观感是「一卡一卡」。这里把目标值交给 Spring 追，每帧
    推进一点，滚轮停下时正好停在整格位置（Spring 会收敛到 target）。
    """

    # 一格滚轮（angleDelta 120）走多少像素。60 太小要搓很多下，90 接近一屏的
    # 四分之一，等于「一格 = 一次有意义的位移」。
    WHEEL_PX = 90.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setAutoFillBackground(False)
        self.setStyleSheet("QScrollArea{background:transparent;border:none}")
        # 必须带选择器：无选择器的 QSS 会连子控件一起改，包括 QToolTip 的调色板，
        # 表现就是悬停提示变成黑底黑字（ToolTipBase 被解析成全透明）。
        self.viewport().setObjectName("scrollViewport")
        self.viewport().setStyleSheet("#scrollViewport{background:transparent}")
        self.inner = QtWidgets.QWidget()
        self.inner.setAutoFillBackground(False)
        self.inner.setObjectName("scrollInner")
        self.inner.setStyleSheet("#scrollInner{background:transparent}")
        self.setWidget(self.inner)
        self.inner.setAutoFillBackground(False)   # setWidget 会强制打开
        theme.changed.connect(self._style_bar)
        self._style_bar()

        # 平滑滚动：_pos.x 是当前实际位置，_pos.target 是滚轮累计的目标位置。
        # 只有一个弹簧：两个串联反而要各自调阻尼，收敛慢且中途会抖。
        # 参数按「一格 90px 约 150ms 到 95%、过冲 0.1px、233ms 完全静止」实测选：
        # k=540 + ratio=0.84 是唯一同时满足「够快」「几乎不过冲」「尾巴短」的一组。
        # eps 用 2.0 而不是默认 0.05——滚动是像素定位，误差 2px 眼睛看不出来，
        # 但 eps 太小会让弹簧带着 1~2px 的尾巴再走 200ms，定时器白转。
        self._pos = Spring(0.0, 540, 0.84, 2.0)
        self._st = QtCore.QTimer(self, interval=16, timeout=self._tick)
        self._last = time.perf_counter()
        self._driving = False               # _tick 正在写滚动条，别把回写当成外部改动
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(self._clamp_target)
        bar.valueChanged.connect(self._sync_from_bar)

    def _bar(self) -> QtWidgets.QScrollBar:
        return self.verticalScrollBar()

    def _clamp_target(self, *_: object):
        mx = float(self._bar().maximum())
        if self._pos.target > mx:
            self._pos.target = mx
        if self._pos.x > mx:
            self._pos.snap(mx)

    def _kick(self):
        if not self._st.isActive():
            self._last = time.perf_counter()
            self._st.start()

    def _sync_from_bar(self, *_: object):
        """拖滚动条 / 键盘翻页 / 代码 setValue 时把弹簧对齐真实值，别和它抢。

        要走 valueChanged 而不是只挂 actionTriggered：`show_group()` 里那句
        `verticalScrollBar().setValue(0)` 不产生 actionTriggered，弹簧还停在
        上一组的 353，切完组一滚轮就从 353 开始算，画面先跳一屏再动。
        """
        if self._driving:
            return                            # 自己 _tick 里写回的值，不用镜像
        v = float(self._bar().value())
        if abs(self._pos.target - v) > 1.0 or abs(self._pos.x - v) > 1.0:
            self._pos.snap(v)
            self._st.stop()

    def _tick(self):
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last))
        self._last = now
        self._pos.step(dt)
        bar = self._bar()
        v = int(round(self._pos.x))
        # 只在真的越界时才把弹簧钉住：每帧都对 int 取整回写会杀掉速度，画面反而更顿。
        if v < 0 or v > bar.maximum():
            v = max(0, min(bar.maximum(), v))
            self._pos.snap(float(v))
        if bar.value() != v:
            self._driving = True
            bar.setValue(v)
            self._driving = False
        if self._pos.rest:
            # 停的时候把位置抹平到整数目标：rest 允许 2px 误差，留着会让最后
            # 一格停在 88 而不是 90，下一次滚动的基准跟着漂。
            self._pos.snap(round(self._pos.target))
            tgt = max(0, min(bar.maximum(), int(round(self._pos.target))))
            if bar.value() != tgt:
                self._driving = True
                bar.setValue(tgt)
                self._driving = False
            self._st.stop()

    def wheelEvent(self, e):
        d = e.angleDelta().y() or e.pixelDelta().y()
        if not d:
            e.ignore()
            return
        mx = float(self._bar().maximum())
        if mx <= 0:
            e.ignore()                      # 不需要滚动时把事件交给外层（岛收滚轮切视图）
            return
        step = self.WHEEL_PX * (d / 120.0)
        nxt = clamp(self._pos.target - step, 0.0, mx)
        # 先吃掉 25% 的位移再交给弹簧：纯弹簧从零速起步，头 100ms 只挪几个像素，
        # 手感是「滚了没反应，然后突然滑过去」。留 75% 给弹簧收尾，既有即时
        # 反馈又不会瞬移。0.4 在实测里首帧跳 36px，太冲；0.25 约 22px，刚够。
        lead = (nxt - self._pos.x) * 0.25
        self._pos.x += lead
        self._pos.to(nxt)
        self._kick()
        e.accept()

    def _style_bar(self):
        c = theme.qss_color(theme.text(0.25))
        self.verticalScrollBar().setStyleSheet(
            "QScrollBar:vertical{background:transparent;width:6px;margin:4px 0 4px 0}"
            f"QScrollBar::handle:vertical{{background:{c};border-radius:3px;min-height:24px}}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0}"
            "QScrollBar::add-page,QScrollBar::sub-page{background:transparent}")


def hbox(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QtWidgets.QHBoxLayout:
    lay = QtWidgets.QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        _add(lay, it)
    return lay


def vbox(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QtWidgets.QVBoxLayout:
    lay = QtWidgets.QVBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        _add(lay, it)
    return lay


def _add(lay, it):
    if it is None:
        lay.addStretch(1)
    elif isinstance(it, int):
        lay.addSpacing(it)
    elif isinstance(it, QtWidgets.QLayout):
        lay.addLayout(it)
    elif isinstance(it, tuple):
        if isinstance(it[0], QtWidgets.QLayout):
            lay.addLayout(it[0], it[1])
        else:
            lay.addWidget(it[0], it[1])
    else:
        lay.addWidget(it)


def rounded_pixmap(img: QtGui.QImage | QtGui.QPixmap | None, size: int, radius: float,
                   dpr: float = 2.0) -> QtGui.QPixmap | None:
    if img is None:
        return None
    src = QtGui.QPixmap.fromImage(img) if isinstance(img, QtGui.QImage) else img
    if src.isNull():
        return None
    px = round(size * dpr)
    out = QtGui.QPixmap(px, px)
    out.fill(Qt.GlobalColor.transparent)
    p = QtGui.QPainter(out)
    p.setRenderHint(AA)
    p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
    path = QtGui.QPainterPath()
    path.addRoundedRect(QtCore.QRectF(0, 0, px, px), radius * dpr, radius * dpr)
    p.setClipPath(path)
    scaled = src.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    p.drawPixmap((px - scaled.width()) // 2, (px - scaled.height()) // 2, scaled)
    p.end()
    out.setDevicePixelRatio(dpr)
    return out


class LineEdit(QtWidgets.QLineEdit):
    """需要键盘焦点的输入框：点击时通知灵动岛临时接受焦点。"""
    focus_wanted = QtCore.Signal()

    def __init__(self, placeholder: str = "", parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setProperty("wants_focus", True)
        self.setFixedHeight(32)
        self.setFont(ui_font(13))
        theme.changed.connect(self._style)
        self._style()

    def _style(self):
        self.setStyleSheet(
            f"QLineEdit{{background:{theme.qss_color(theme.card())};border:none;border-radius:16px;"
            f"padding:0 14px;color:{theme.qss_color(theme.text())};"
            f"selection-background-color:rgba(79,140,255,120)}}")
        pal = self.palette()
        pal.setColor(QtGui.QPalette.ColorRole.PlaceholderText, theme.text3())
        self.setPalette(pal)

    def mousePressEvent(self, e):
        self.focus_wanted.emit()
        super().mousePressEvent(e)


class TextEdit(QtWidgets.QPlainTextEdit):
    focus_wanted = QtCore.Signal()
    submit = QtCore.Signal()

    def __init__(self, placeholder: str = "", parent=None, px: float = 14):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setProperty("wants_focus", True)
        self.setFont(ui_font(px))
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.viewport().setAutoFillBackground(False)
        theme.changed.connect(self._style)
        self._style()

    def _style(self):
        self.setStyleSheet(
            f"QPlainTextEdit{{background:{theme.qss_color(theme.card())};border:none;border-radius:16px;"
            f"padding:8px 10px;color:{theme.qss_color(theme.text())};"
            f"selection-background-color:rgba(79,140,255,120)}}"
            "QScrollBar:vertical{width:0}")
        pal = self.palette()
        pal.setColor(QtGui.QPalette.ColorRole.PlaceholderText, theme.text3())
        self.setPalette(pal)

    def mousePressEvent(self, e):
        self.focus_wanted.emit()
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.submit.emit()
            return
        super().keyPressEvent(e)


def fmt_bytes(n: float, per_s: bool = False) -> str:
    units = ["B", "K", "M", "G", "T"]
    i = 0
    n = float(n or 0)
    while n >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1
    s = f"{n:.0f}" if n >= 100 or i == 0 else f"{n:.1f}"
    return f"{s}{units[i]}" + ("/s" if per_s else "")


def fmt_time(sec: float) -> str:
    sec = max(0, int(sec or 0))
    return f"{sec // 60}:{sec % 60:02d}"


def glyph_pixmap(glyph: str, px: int, color: QtGui.QColor) -> QtGui.QPixmap:
    pm = QtGui.QPixmap(px * 2, px * 2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setFont(icon_font(px * 2 * 0.8))
    p.setPen(color)
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, glyph)
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


_ = math  # 保留导入（部分页面使用）
