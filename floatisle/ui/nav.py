# -*- coding: utf-8 -*-
"""顶部导航：透明顶栏 + 图标组。

- 标签没有背景色和分割线，图标/文字直接落在玻璃上；
- 当前项展开显示文字，并加半透明白色圆角底；其余只留图标；
- 切换时每项宽度都由弹簧驱动（欠阻尼 -> 弹性缓动），底块跟着宽度一起流动；
- 长按空白处 -> drag_requested，用来拖动整个灵动岛。
"""
from __future__ import annotations

import time

from PySide6 import QtCore, QtGui, QtWidgets

from .anim import Spring, clamp
from .theme import W, icon_font, theme, ui_font
from .widgets import IconButton, painter

Qt = QtCore.Qt

ICON_W = 34.0
GAP = 16.0
LONG_PRESS_MS = 380


class NavBar(QtWidgets.QWidget):
    changed = QtCore.Signal(str)
    drag_requested = QtCore.Signal(QtCore.QPoint)
    reordered = QtCore.Signal(list)      # 拖拽排序后的 key 顺序（第一位通常是 home）

    def __init__(self, items: list[tuple[str, str, str]], parent=None, height: int = 36):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.setMouseTracking(True)
        self.font_ = ui_font(12.5, W.DemiBold)
        self.anchor_fn = None          # 返回第一个标签（主页）中心应对齐的 x（导航栏坐标），None = 整组居中
        self.badges: dict[str, int] = {}
        self.set_items(items, items[0][0])
        self._press_pos: QtCore.QPoint | None = None
        self._press_index = -1         # 长按命中的图标下标（→ 进入拖拽排序）
        self._drag_key: str | None = None
        self._lp = QtCore.QTimer(self, singleShot=True, interval=LONG_PRESS_MS, timeout=self._long_press)
        self._t = QtCore.QTimer(self, interval=16, timeout=self._tick)
        self._last = time.perf_counter()
        theme.changed.connect(self.update)

        # 右侧按钮（不属于图标组）
        self.extra = QtWidgets.QHBoxLayout()
        self.right_buttons: list[IconButton] = []

    def add_right_button(self, glyph: str, tip: str, cb) -> IconButton:
        b = IconButton(glyph, 30, 13, tip, self)
        b.clicked.connect(cb)
        self.right_buttons.append(b)
        self._place_right()
        return b

    def resizeEvent(self, e):
        self._place_right()

    def _place_right(self):
        x = self.width()
        for b in reversed(self.right_buttons):
            x -= b.width()
            b.move(x, (self.height() - b.height()) // 2)
            x -= 2

    # --- 状态 ---
    def keys(self) -> list[str]:
        return [k for k, _, _ in self.items]

    def set_items(self, items, current):
        self.items = items
        self.index = self.keys().index(current)
        fm = QtGui.QFontMetrics(self.font_)
        self.full_w = [ICON_W + fm.horizontalAdvance(label) + 46 for _, _, label in items]
        self.w = [Spring(ICON_W, 260, 0.56, 0.05) for _ in items]
        self.hover = [Spring(0, 400, 1.0, 0.01) for _ in items]
        self.w[self.index].snap(self.full_w[self.index])
        self._hover_i = -1
        self.update()

    def set_current(self, key: str, emit: bool = False):
        keys = self.keys()
        if key not in keys:
            return
        i = keys.index(key)
        if i == self.index:
            return
        self.index = i
        for j, s in enumerate(self.w):
            s.to(self.full_w[j] if j == i else ICON_W)
        self._kick()
        if emit:
            self.changed.emit(key)

    def current(self) -> str:
        return self.items[self.index][0]

    def set_badge(self, key: str, n: int):
        if self.badges.get(key, 0) != n:
            self.badges[key] = n
            self.update()

    def _kick(self):
        if not self._t.isActive():
            self._last = time.perf_counter()
            self._t.start()

    def _tick(self):
        now = time.perf_counter()
        dt = min(0.05, now - self._last)
        self._last = now
        rest = True
        for s in self.w + self.hover:
            s.step(dt)
            rest = rest and s.rest
        self.update()
        if rest:
            self._t.stop()

    def _rects(self) -> list[QtCore.QRectF]:
        """「主页」标签固定在播放器封面正上方；最后一个标签放在与之对称的位置，
        中间的标签按比例均分间距，整排左右居中。没有锚点时整组居中。

        溢出保护：间距先压到 2px；仍放不下就整体等比缩窄图标宽度——
        页面多了以后绝不把整排挤出窗口（用户反馈：菜单多了右侧顶出屏幕）。
        """
        widths = [max(ICON_W * 0.7, s.x) for s in self.w]
        n = len(widths)
        right = sum(b.width() + 2 for b in self.right_buttons)
        h = self.height()
        ax = None
        if self.anchor_fn is not None:
            try:
                ax = self.anchor_fn()
            except Exception:  # noqa: BLE001
                ax = None
        if ax is not None and n > 1:
            left = ax - widths[0] / 2
            end = self.width() - ax + widths[-1] / 2          # 与主页标签对称
            end = min(end, self.width() - right - 6)
            gap = (end - left - sum(widths)) / (n - 1)
            gap = max(GAP * 0.5, gap)
        else:
            gap = GAP
            left = (self.width() - right - (sum(widths) + gap * (n - 1))) / 2
        avail = self.width() - right - 6
        if n > 1:
            need = sum(widths) + gap * (n - 1)
            if need > avail:                     # 第一档：压缩间距
                gap = max(2.0, (avail - sum(widths)) / (n - 1))
                need = sum(widths) + gap * (n - 1)
            if need > avail and sum(widths) > 0:  # 第二档：整体等比缩窄
                scale = max(0.5, (avail - 2.0 * (n - 1)) / sum(widths))
                widths = [w * scale for w in widths]
                gap = 2.0
                if ax is not None:
                    left = ax - widths[0] / 2
                else:
                    left = (self.width() - right - (sum(widths) + gap * (n - 1))) / 2
        x = max(2.0, left)
        out = []
        for w in widths:
            out.append(QtCore.QRectF(x, 2, w, h - 4))
            x += w + gap
        # 最终右侧钳制：锚点模式 left 钉在主页中心，最后一项展开时仍可能越过
        # 右侧按钮区（用户反馈「选中最后一个时胶囊被遮住」）。先整体左移，
        # 左移不够再等比缩窄，保证最后一个矩形不压到右侧按钮。
        limit = self.width() - right - 6
        if out and out[-1].right() > limit:
            shift = min(out[-1].right() - limit, max(0.0, out[0].left() - 2.0))
            if shift:
                out = [r.translated(-shift, 0) for r in out]
        if out and out[-1].right() > limit and sum(widths) > 0:
            room = max(40.0, limit - 2.0 - gap * (n - 1))
            scale = max(0.4, room / sum(widths))
            x = max(2.0, limit - (sum(widths) * scale + gap * (n - 1)))
            out = []
            for w in widths:
                out.append(QtCore.QRectF(x, 2, w * scale, h - 4))
                x += w * scale + gap
        return out

    def _hit(self, pos: QtCore.QPointF) -> int:
        for i, r in enumerate(self._rects()):
            if r.contains(pos):
                return i
        return -1

    # --- 交互 ---
    def mouseMoveEvent(self, e):
        if self._drag_key is not None:       # 排序模式：拖到哪就换到哪
            self._reorder_to(e.position().x())
            return
        i = self._hit(e.position())
        if i != self._hover_i:
            if self._hover_i >= 0:
                self.hover[self._hover_i].to(0)
            if i >= 0:
                self.hover[i].to(1)
            self._hover_i = i
            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            self._kick()
        if self._press_pos is not None and (e.position().toPoint() - self._press_pos).manhattanLength() > 4:
            # 在空白处按住并移动 -> 立即拖动灵动岛
            self._press_pos = None
            self._lp.stop()
            self.drag_requested.emit(QtGui.QCursor.pos())

    def leaveEvent(self, e):
        if self._hover_i >= 0:
            self.hover[self._hover_i].to(0)
            self._hover_i = -1
            self._kick()

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        i = self._hit(e.position())
        if i >= 0:
            self.set_current(self.items[i][0], emit=True)
            self._press_pos = None
            self._press_index = i            # 长按图标 -> 拖拽排序
        else:
            self._press_pos = e.position().toPoint()
            self._press_index = -1
        self._lp.start()

    def mouseReleaseEvent(self, e):
        self._lp.stop()
        if self._drag_key is not None:
            self._drag_key = None
            self._press_index = -1
            self._press_pos = None
            self.setCursor(Qt.CursorShape.PointingHandCursor if self._hover_i >= 0
                           else Qt.CursorShape.ArrowCursor)
            self.reordered.emit(self.keys())  # 顺序交给 island 持久化
            return
        self._press_pos = None
        self._press_index = -1

    def _long_press(self):
        if self._press_index >= 0 and self._press_index < len(self.items):
            self._drag_key = self.items[self._press_index][0]
            self._press_pos = None
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            self._kick()
            return
        if self._press_pos is not None:
            self._press_pos = None
            self.drag_requested.emit(QtGui.QCursor.pos())

    def _reorder_to(self, x: float) -> None:
        """把拖动中的标签移到鼠标所在位置（跨过多项时逐项交换）。"""
        if self._drag_key is None:
            return
        rects = self._rects()
        target = 0
        for i, r in enumerate(rects):
            if x >= r.center().x():
                target = i
        keys = self.keys()
        if self._drag_key not in keys:
            return
        src = keys.index(self._drag_key)
        if target == src:
            return
        for lst in (self.items, self.full_w, self.w, self.hover):
            lst.insert(target, lst.pop(src))
        self.index = self.keys().index(self._drag_key)
        self._kick()

    def wheelEvent(self, e):
        d = -1 if e.angleDelta().y() > 0 else 1
        self.set_current(self.items[int(clamp(self.index + d, 0, len(self.items) - 1))][0], emit=True)

    # --- 绘制 ---
    def paintEvent(self, e):
        p = painter(self)
        rects = self._rects()
        # 当前项底块：半透明白色圆角
        ar = rects[self.index]
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.active_pill())
        p.drawRoundedRect(ar, ar.height() / 2, ar.height() / 2)
        for i, (key, glyph, label) in enumerate(self.items):
            r = rects[i]
            active = i == self.index
            # 悬停：极淡的圆
            if not active and self.hover[i].x > 0.01:
                c = theme.hover()
                c.setAlphaF(c.alphaF() * self.hover[i].x * 0.8)
                p.setBrush(c)
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            a = 1.0 if active else 0.55 + 0.4 * self.hover[i].x
            fg = theme.pill_text() if active else theme.text(a)
            icon_r = QtCore.QRectF(r.x(), r.y(), ICON_W, r.height())
            if callable(glyph):
                p.save()
                glyph(p, icon_r, fg, active)
                p.restore()
            else:
                p.setFont(icon_font(15))
                p.setPen(fg)
                p.drawText(icon_r, Qt.AlignmentFlag.AlignCenter, glyph)
            # 文字：随宽度展开渐显，裁剪在本项矩形内
            extra = self.full_w[i] - ICON_W
            prog = clamp((r.width() - ICON_W) / extra, 0, 1) if extra > 0 else 0
            if prog > 0.02:
                p.save()
                p.setClipRect(r.adjusted(0, 0, -4, 0))
                p.setFont(self.font_)
                p.setPen(theme.pill_text(prog))
                p.drawText(QtCore.QRectF(r.x() + ICON_W - 4, r.y(), extra + 8, r.height()),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
                p.restore()
            n = self.badges.get(key, 0)
            if n:
                p.setBrush(QtGui.QColor("#ff453a"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QtCore.QPointF(r.x() + ICON_W / 2 + 7, r.y() + 8), 3.2, 3.2)
