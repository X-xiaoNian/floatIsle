# -*- coding: utf-8 -*-
"""截图覆盖层：冻结画面 + 框选 + 标注 + 浮动工具条。

结构：每块显示器一个无边框全屏窗口，共用 session 里唯一那份桌面位图（按屏幕切片绘制），
所以「抓一次屏 = 一份内存」，与显示器数量无关。

交互（对齐 Snipaste / 微信的手感）：
- 悬停高亮指针处的窗口，单击 = 选中整个窗口（在桌面上选整屏）；
- 按下拖动 = 自由框选；松手后出现工具条，可以直接标注；
- 选区内拖动 = 移动选区，边缘 / 角点拖动 = 改大小；
- Enter / 确认 = 交付（默认复制，config: snip.auto_copy），Ctrl+S = 保存，Ctrl+T = 贴图，
  Ctrl+L = 长截图，Ctrl+Z = 撤销一笔，Esc / 右键 = 退出；
- 工具条上：左端显示当前功能名，然后是选择、矩形、椭圆、箭头、画笔、马赛克、文字、
  撤销、贴图、保存、长截图、关闭、确认。

内存约定：会话结束把桌面位图引用置空并销毁窗口，后台不留任何缓存；标注全是矢量。
"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.config import cfg
from ..ui.theme import G, W, icon_font, ui_font
from . import annotate, capture

Qt = QtCore.Qt
HANDLE = 8.0             # 控制点热区（逻辑像素）
CLICK_PX = 3.0           # 拖出的选区两边都不超过它算「点击」→ 选中指针处窗口
BADGE_BG = QtGui.QColor(15, 15, 18, 225)
# 工具条固定走浅色：它浮在别人的界面截图上，深色块在浅色网页里像一块补丁；
# 浅色毛玻璃跟系统截图工具一致，也不受岛自身主题影响
TOOLBAR_BG = QtGui.QColor(250, 250, 253, 240)
TOOLBAR_LINE = QtGui.QColor(18, 20, 26, 34)      # 外描边
TOOLBAR_INK = QtGui.QColor(26, 28, 34, 236)      # 图标 / 主文案
TOOLBAR_INK2 = QtGui.QColor(26, 28, 34, 132)     # 次要文案
TOOLBAR_HOT = QtGui.QColor(18, 20, 26, 26)       # 悬停底色
TOOLBAR_SEP = QtGui.QColor(18, 20, 26, 40)       # 分隔线
ACCENT = QtGui.QColor(annotate.ACCENT)


# ====================================================================== 覆盖层
class Overlay(QtWidgets.QWidget):
    """一块显示器的冻结画面。选区、标注草稿、放大镜都在这里画。"""

    def __init__(self, session: "SnipSession", screen: QtGui.QScreen):
        super().__init__(None)
        self.session = session
        self.scr = screen
        self.dpr = float(screen.devicePixelRatio() or 1.0)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setGeometry(screen.geometry())
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.src = capture.screen_source(screen, session.vd)
        self.sel = QtCore.QRectF()              # 窗口逻辑坐标
        self.hover: str | None = None
        self.cursor = QtCore.QPointF(-100, -100)
        self.draft: dict | None = None
        self.edit: QtWidgets.QLineEdit | None = None
        self._drag: tuple | None = None

    # -------------------------------------------------- 基础
    def activate(self):
        self.show()
        self.raise_()
        try:
            capture.force_foreground(int(self.winId()))
        except Exception:      # noqa: BLE001
            pass
        self.activateWindow()
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.dpr = float(self.scr.devicePixelRatio() or 1.0)

    def sel_rect(self) -> QtCore.QRectF:
        r = self.sel.normalized()
        return r if r.width() >= 1 and r.height() >= 1 else QtCore.QRectF()

    def to_desk(self, pt: QtCore.QPointF) -> QtCore.QPointF:
        """窗口逻辑坐标 -> 桌面物理像素。"""
        return QtCore.QPointF(self.src.x() + pt.x() * self.dpr, self.src.y() + pt.y() * self.dpr)

    def from_desk_rect(self, r: QtCore.QRect) -> QtCore.QRectF:
        """桌面物理像素矩形 -> 窗口逻辑坐标（to_desk 的逆变换）。"""
        return QtCore.QRectF((r.x() - self.src.x()) / self.dpr,
                             (r.y() - self.src.y()) / self.dpr,
                             r.width() / self.dpr, r.height() / self.dpr)

    def _hover_rect(self) -> QtCore.QRectF | None:
        """「指针处窗口」高亮落在本屏的一段；还没有选区时才显示。"""
        if not self.sel_rect().isEmpty() or self._drag is not None:
            return None
        if self.session.hover is None:
            return None
        r = self.from_desk_rect(self.session.hover).intersected(QtCore.QRectF(self.rect()))
        return r if r.width() >= 1 and r.height() >= 1 else None

    # -------------------------------------------------- 绘制
    def paintEvent(self, e):
        desk = self.session.desk
        if desk is None:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, False)
        p.drawImage(self.rect(), desk, self.src)
        p.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 105))
        hov = self._hover_rect()
        if hov is not None:
            p.save()
            p.setClipRect(hov)
            p.drawImage(self.rect(), desk, self.src)
            p.restore()
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, False)
            p.setPen(QtGui.QPen(ACCENT, 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(hov.adjusted(-0.5, -0.5, 0.5, 0.5))
            self._paint_size_badge(p, hov)
        sel = self.sel_rect()
        if not sel.isEmpty():
            p.save()
            p.setClipRect(sel)
            p.drawImage(self.rect(), desk, self.src)
            self._paint_items(p)
            p.restore()
            self._paint_frame(p, sel)
        self._paint_hint(p)
        if self.edit is None:
            self._paint_magnifier(p)

    def _paint_items(self, p: QtGui.QPainter):
        p.save()
        p.scale(1.0 / self.dpr, 1.0 / self.dpr)
        p.translate(-self.src.x(), -self.src.y())
        annotate.draw_items(p, self.session.items, self.session.desk)
        if self.draft is not None:
            annotate.draw_items(p, [self.draft], self.session.desk)
        p.restore()

    def _paint_frame(self, p: QtGui.QPainter, sel: QtCore.QRectF):
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, False)
        p.setPen(QtGui.QPen(ACCENT, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(sel.adjusted(-0.5, -0.5, 0.5, 0.5))
        # 八个控制点
        p.setPen(QtGui.QPen(ACCENT, 1.0))
        p.setBrush(QtGui.QColor(255, 255, 255))
        for pt in self._handle_centers(sel):
            p.drawRect(QtCore.QRectF(pt.x() - 3, pt.y() - 3, 6, 6))
        self._paint_size_badge(p, sel)

    def _paint_size_badge(self, p: QtGui.QPainter, sel: QtCore.QRectF):
        """尺寸角标：物理像素，贴在矩形上边（贴不下就放里面）。"""
        w = int(round(sel.width() * self.dpr))
        h = int(round(sel.height() * self.dpr))
        txt = f"{w} × {h}"
        f = ui_font(11, num=True)
        fm = QtGui.QFontMetrics(f)
        tw = fm.horizontalAdvance(txt) + 14
        above = sel.top() > 26
        y = sel.top() - 24 if above else sel.top() + 4
        box = QtCore.QRectF(sel.left(), y, tw, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BADGE_BG)
        p.drawRoundedRect(box, 6, 6)
        p.setFont(f)
        p.setPen(QtGui.QColor(255, 255, 255, 235))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, txt)

    def _paint_hint(self, p: QtGui.QPainter):
        if not self.sel_rect().isEmpty() or self.session.active is not self:
            return
        txt = "点击选中窗口 · 拖动框选 · Esc 取消"
        f = ui_font(12)
        fm = QtGui.QFontMetrics(f)
        tw = fm.horizontalAdvance(txt) + 26
        g = self.rect()
        box = QtCore.QRectF(g.center().x() - tw / 2, g.top() + 54, tw, 30)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BADGE_BG)
        p.drawRoundedRect(box, 8, 8)
        p.setFont(f)
        p.setPen(QtGui.QColor(255, 255, 255, 225))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, txt)

    def _paint_magnifier(self, p: QtGui.QPainter):
        desk = self.session.desk
        if desk is None or self.sel_rect().height() > 1:
            return
        pos = self.cursor
        if not self.rect().contains(pos.toPoint()):
            return
        side = 132.0
        px = 15                         # 采样 15x15 物理像素
        src = QtCore.QRectF(self.src.x() + pos.x() * self.dpr - px / 2,
                            self.src.y() + pos.y() * self.dpr - px / 2, px, px)
        g = self.rect()
        x = pos.x() + 22
        y = pos.y() + 22
        if x + side > g.right() - 8:
            x = pos.x() - side - 22
        if y + side + 22 > g.bottom() - 8:
            y = pos.y() - side - 22
        box = QtCore.QRectF(x, y, side, side)
        p.save()
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(box, 10, 10)
        p.setClipPath(clip)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, False)
        p.drawImage(box, desk, src)
        # 像素网格
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 40), 0.5))
        step = side / px
        for i in range(1, px):
            p.drawLine(QtCore.QPointF(box.left() + i * step, box.top()),
                       QtCore.QPointF(box.left() + i * step, box.bottom()))
            p.drawLine(QtCore.QPointF(box.left(), box.top() + i * step),
                       QtCore.QPointF(box.right(), box.top() + i * step))
        c = QtGui.QColor(255, 255, 255, 170)
        p.setPen(QtGui.QPen(c, 1.0))
        p.drawRect(box.adjusted(0.5, 0.5, -0.5, -0.5))
        mid = QtCore.QRectF(box.left() + 7 * step, box.top() + 7 * step, step, step)
        p.setPen(QtGui.QPen(ACCENT, 1.2))
        p.drawRect(mid)
        p.restore()

    # -------------------------------------------------- 控制点
    def _handle_centers(self, sel: QtCore.QRectF) -> list[QtCore.QPointF]:
        cx, cy = sel.center().x(), sel.center().y()
        return [QtCore.QPointF(sel.left(), sel.top()), QtCore.QPointF(cx, sel.top()),
                QtCore.QPointF(sel.right(), sel.top()), QtCore.QPointF(sel.right(), cy),
                QtCore.QPointF(sel.right(), sel.bottom()), QtCore.QPointF(cx, sel.bottom()),
                QtCore.QPointF(sel.left(), sel.bottom()), QtCore.QPointF(sel.left(), cy)]

    def _hit(self, pos: QtCore.QPointF) -> str | None:
        sel = self.sel_rect()
        if sel.isEmpty():
            return None
        names = ["tl", "t", "tr", "r", "br", "b", "bl", "l"]
        for name, pt in zip(names, self._handle_centers(sel)):
            if abs(pos.x() - pt.x()) <= HANDLE and abs(pos.y() - pt.y()) <= HANDLE:
                return name
        return None

    def _cursor_for(self, name: str | None) -> QtCore.Qt.CursorShape:
        return {
            "tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
            "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
            "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
            "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
        }.get(name or "", Qt.CursorShape.CrossCursor)

    def _clamp(self, pos: QtCore.QPointF) -> QtCore.QPointF:
        g = QtCore.QRectF(self.rect())
        return QtCore.QPointF(min(max(pos.x(), g.left()), g.right()),
                              min(max(pos.y(), g.top()), g.bottom()))

    # -------------------------------------------------- 鼠标
    def mousePressEvent(self, e: QtGui.QMouseEvent):
        if e.button() == Qt.MouseButton.RightButton:
            self.session.close()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self.session.focus(self)
        pos = self._clamp(e.position())
        tool = self.session.tool
        sel = self.sel_rect()
        if tool == "text" and sel.contains(pos):
            self._start_text(pos)
            return
        if tool not in ("select", "text") and sel.contains(pos):
            self._drag = ("draw", pos)
            dp = self.to_desk(pos)
            self.draft = annotate.make(tool, dp, self.dpr)
            self.update()
            return
        hit = self._hit(pos)
        if hit:
            self._drag = ("resize", hit, sel, pos)
            return
        if tool == "select" and sel.contains(pos):
            self._drag = ("move", sel, pos - sel.topLeft())
            self.setCursor(Qt.CursorShape.SizeAllCursor)
            return
        # 新选区
        self.session.new_selection()
        self.session.set_hover(None)
        self.sel = QtCore.QRectF(pos, pos)
        self._drag = ("new", pos)
        self.session.selection_changed()
        self.update()

    def mouseMoveEvent(self, e: QtGui.QMouseEvent):
        pos = self._clamp(e.position())
        self.cursor = pos
        if not self._drag:
            if self.sel_rect().isEmpty():
                self.session.set_hover(capture.window_at(self.to_desk(pos).toPoint()))
            elif self.session.hover is not None:
                self.session.set_hover(None)
            hit = self._hit(pos)
            if hit != self.hover:
                self.hover = hit
                self.setCursor(self._cursor_for(hit))
            elif hit is None and self.session.tool == "select":
                self.setCursor(Qt.CursorShape.SizeAllCursor
                               if self.sel_rect().contains(pos) else Qt.CursorShape.CrossCursor)
            if self.sel_rect().height() <= 1:
                self.update()
            return
        kind = self._drag[0]
        if kind == "new":
            self.sel = QtCore.QRectF(self._drag[1], pos).normalized()
        elif kind == "move":
            sel, off = self._drag[1], self._drag[2]
            g = QtCore.QRectF(self.rect())
            x = min(max(pos.x() - off.x(), g.left()), g.right() - sel.width())
            y = min(max(pos.y() - off.y(), g.top()), g.bottom() - sel.height())
            self.sel = QtCore.QRectF(x, y, sel.width(), sel.height())
        elif kind == "resize":
            self.sel = self._resize(self._drag[1], self._drag[2], pos)
        elif kind == "draw" and self.draft is not None:
            annotate.grow(self.draft, self.to_desk(pos))
        if kind in ("new", "move", "resize"):
            self.session.selection_changed()
        self.update()

    def mouseReleaseEvent(self, e: QtGui.QMouseEvent):
        if e.button() != Qt.MouseButton.LeftButton or not self._drag:
            return
        kind = self._drag[0]
        self._drag = None
        if kind == "draw":
            if self.draft is not None and annotate.is_big_enough(self.draft):
                self.session.items.append(self.draft)
            self.draft = None
        elif kind == "new":
            sel = self.sel_rect()
            if sel.isEmpty() or (sel.width() <= CLICK_PX and sel.height() <= CLICK_PX):
                self._select_window(self._clamp(e.position()))
        self.setCursor(self._cursor_for(self._hit(self._clamp(e.position()))))
        self.session.selection_changed()
        self.update()

    def _select_window(self, pos: QtCore.QPointF):
        """点击 = 选中指针处的整个窗口（对齐微信/QQ）；在桌面上就选整屏。"""
        hit = capture.window_at(self.to_desk(pos).toPoint())
        if hit is not None:
            self.sel = self.from_desk_rect(hit[1])
        else:
            self.sel = QtCore.QRectF(self.rect())
        self.session.selection_changed()
        self.update()

    def mouseDoubleClickEvent(self, e: QtGui.QMouseEvent):
        if e.button() == Qt.MouseButton.LeftButton and self.sel_rect().contains(e.position()):
            self.session.act("confirm")

    def _resize(self, name: str, origin: QtCore.QRectF, pos: QtCore.QPointF) -> QtCore.QRectF:
        r = QtCore.QRectF(origin)
        if "l" in name:
            r.setLeft(pos.x())
        if "r" in name:
            r.setRight(pos.x())
        if "t" in name:
            r.setTop(pos.y())
        if "b" in name:
            r.setBottom(pos.y())
        g = QtCore.QRectF(self.rect())
        r = r.intersected(g)
        if r.width() < 2:
            r.setWidth(2)
        if r.height() < 2:
            r.setHeight(2)
        return r.normalized()

    # -------------------------------------------------- 文字
    def _start_text(self, pos: QtCore.QPointF):
        self._close_edit()
        ed = QtWidgets.QLineEdit(self)
        ed.setStyleSheet(
            "QLineEdit{background:rgba(15,15,18,200);color:#fff;border:1px solid #FF3B30;"
            "border-radius:4px;padding:2px 4px;selection-background-color:#FF3B30}")
        ed.setFont(ui_font(annotate.FONT_PX))
        ed.move(round(pos.x()), round(pos.y()))
        ed.resize(max(120, round(self.sel_rect().right() - pos.x())), round(annotate.FONT_PX * 1.8))
        ed.setProperty("desk_pt", self.to_desk(pos))
        ed.show()
        ed.setFocus()
        ed.returnPressed.connect(self._commit_text)
        ed.installEventFilter(self)
        self.edit = ed
        self.update()

    def eventFilter(self, obj, e):
        if obj is self.edit:
            if e.type() == QtCore.QEvent.Type.KeyPress and e.key() == Qt.Key.Key_Escape:
                self._close_edit()
                return True
            if e.type() == QtCore.QEvent.Type.FocusOut:
                self._commit_text()
                return False
        return super().eventFilter(obj, e)

    def _commit_text(self):
        ed = self.edit
        if ed is None:
            return
        text = ed.text().strip()
        origin = ed.property("desk_pt")
        self.edit = None
        ed.hide()
        ed.deleteLater()
        if text:
            it = annotate.make("text", origin, self.dpr)
            it["text"] = text
            self.session.items.append(it)
        self.setFocus()
        self.update()

    def _close_edit(self):
        ed = self.edit
        self.edit = None
        if ed is not None:
            ed.hide()
            ed.deleteLater()

    # -------------------------------------------------- 键盘
    def keyPressEvent(self, e: QtGui.QKeyEvent):
        if self.session.active is not self:
            return
        k, m = e.key(), e.modifiers()
        ctrl = bool(m & Qt.KeyboardModifier.ControlModifier)
        if k == Qt.Key.Key_Escape:
            self.session.close()
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.session.act("confirm")
        elif ctrl and k == Qt.Key.Key_C:
            self.session.act("copy")
        elif ctrl and k == Qt.Key.Key_S:
            self.session.act("save")
        elif ctrl and k == Qt.Key.Key_T:
            self.session.act("pin")
        elif ctrl and k == Qt.Key.Key_L:
            self.session.act("longshot")
        elif ctrl and k == Qt.Key.Key_Z:
            self.session.act("undo")
        else:
            super().keyPressEvent(e)

    def wheelEvent(self, e: QtGui.QWheelEvent):
        e.ignore()


# ====================================================================== 工具条
class _Btn(QtWidgets.QWidget):
    """工具条按钮：自绘图标（图形工具用矢量画，动作按钮用 Fluent 图标字体）。"""
    clicked = QtCore.Signal()

    def __init__(self, kind: str, tip: str, primary: bool = False):
        super().__init__(None)
        self.kind = kind
        self.tip = tip
        self.primary = primary
        self.hover = False
        self.on = False
        self.on_hover = None
        self.setFixedSize(30, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tip)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def enterEvent(self, e):
        self.hover = True
        if self.on_hover is not None:
            self.on_hover(self.kind)
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        if self.on_hover is not None:
            self.on_hover(None)
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.primary:
            # 确认是主按钮：一直是实心红，悬停只是亮一点，别把「这里是主操作」的信号弄丢
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ACCENT.lighter(112) if self.hover else ACCENT)
            p.drawRoundedRect(r, 8, 8)
            paint_icon(p, self.kind, r.center(), QtGui.QColor(255, 255, 255, 240))
            return
        if self.on:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ACCENT)
            p.drawRoundedRect(r, 8, 8)
            paint_icon(p, self.kind, r.center(), QtGui.QColor(255, 255, 255, 240))
            return
        if self.hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(TOOLBAR_HOT)
            p.drawRoundedRect(r, 8, 8)
        paint_icon(p, self.kind, r.center(), TOOLBAR_INK)


GLYPHS = {"undo": G.UNDO, "pin": G.PIN, "confirm": G.CHECK, "save": G.SAVE, "close": G.CLOSE,
          "ocr": G.IMAGE}


def paint_icon(p: QtGui.QPainter, kind: str, c: QtCore.QPointF,
               ink: QtGui.QColor | None = None):
    white = ink or TOOLBAR_INK
    if kind in GLYPHS:
        p.setFont(icon_font(14))
        p.setPen(white)
        box = QtCore.QRectF(c.x() - 9, c.y() - 9, 18, 18)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, GLYPHS[kind])
        return
    p.setPen(QtGui.QPen(white, 2.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "select":
        p.setBrush(white)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QtGui.QPolygonF([
            QtCore.QPointF(c.x() - 4, c.y() - 6), QtCore.QPointF(c.x() + 5, c.y() + 1),
            QtCore.QPointF(c.x() + 0.5, c.y() + 1.6), QtCore.QPointF(c.x() + 3, c.y() + 7),
            QtCore.QPointF(c.x() + 0.6, c.y() + 8), QtCore.QPointF(c.x() - 1.6, c.y() + 2.6),
            QtCore.QPointF(c.x() - 4, c.y() + 5.5)]))
    elif kind == "rect":
        p.drawRect(QtCore.QRectF(c.x() - 6, c.y() - 4.5, 12, 9))
    elif kind == "ellipse":
        p.drawEllipse(QtCore.QRectF(c.x() - 6, c.y() - 4.5, 12, 9))
    elif kind == "arrow":
        p.drawLine(QtCore.QPointF(c.x() - 6, c.y() + 5), QtCore.QPointF(c.x() + 5, c.y() - 5))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(white)
        p.drawPolygon(QtGui.QPolygonF([
            QtCore.QPointF(c.x() + 6.5, c.y() - 6.5), QtCore.QPointF(c.x() + 1.2, c.y() - 5),
            QtCore.QPointF(c.x() + 5, c.y() - 1.2)]))
    elif kind == "pen":
        path = QtGui.QPainterPath(QtCore.QPointF(c.x() - 6, c.y() + 4))
        path.cubicTo(QtCore.QPointF(c.x() - 2, c.y() - 8), QtCore.QPointF(c.x() + 2, c.y() + 8),
                     QtCore.QPointF(c.x() + 6, c.y() - 4))
        p.drawPath(path)
    elif kind == "mosaic":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(white)
        for i in range(3):
            for j in range(2):
                if (i + j) % 2 == 0:
                    p.drawRect(QtCore.QRectF(c.x() - 6 + i * 4, c.y() - 4 + j * 4, 3.4, 3.4))
        p.setBrush(QtGui.QColor(white.red(), white.green(), white.blue(), 90))
        for i in range(3):
            for j in range(2):
                if (i + j) % 2 == 1:
                    p.drawRect(QtCore.QRectF(c.x() - 6 + i * 4, c.y() - 4 + j * 4, 3.4, 3.4))
    elif kind == "text":
        f = ui_font(15, W.DemiBold)
        p.setFont(f)
        p.setPen(white)
        p.drawText(QtCore.QRectF(c.x() - 9, c.y() - 9, 18, 18), Qt.AlignmentFlag.AlignCenter, "A")
    elif kind == "longshot":
        # 一条竖线 + 向下的箭头，示意「往下接长」
        p.setPen(QtGui.QPen(white, 2.0))
        p.drawLine(QtCore.QPointF(c.x() - 5, c.y() - 7), QtCore.QPointF(c.x() - 5, c.y() + 7))
        p.drawLine(QtCore.QPointF(c.x() + 1, c.y() - 7), QtCore.QPointF(c.x() + 1, c.y() + 1))
        p.setPen(QtGui.QPen(white, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QtCore.QPointF(c.x() + 1, c.y() - 3), QtCore.QPointF(c.x() + 1, c.y() + 7))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(white)
        p.drawPolygon(QtGui.QPolygonF([
            QtCore.QPointF(c.x() + 1, c.y() + 8), QtCore.QPointF(c.x() - 2.6, c.y() + 3.4),
            QtCore.QPointF(c.x() + 4.6, c.y() + 3.4)]))


class _Sep(QtWidgets.QWidget):
    def __init__(self):
        super().__init__(None)
        self.setFixedSize(9, 20)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setPen(QtGui.QPen(TOOLBAR_SEP, 1))
        p.drawLine(4, 3, 4, 17)


class _Title(QtWidgets.QWidget):
    """工具条左端的功能名：告诉用户「现在这一排是在干什么」。"""

    def __init__(self):
        super().__init__(None)
        self.text = ""
        self.hint = ""
        self._w = 0
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def measure(self, text: str, hint: str = "") -> int:
        f = ui_font(11)
        fm = QtGui.QFontMetrics(f)
        return fm.horizontalAdvance(text) + (fm.horizontalAdvance(hint) + 6 if hint else 0) + 10

    def reserve(self, width: int):
        """固定宽度：悬停换文案时工具条不会左右跳。"""
        self._w = max(0, int(width))
        self.setFixedSize(max(28, self._w), 22)

    def set_text(self, text: str, hint: str = ""):
        if text == self.text and hint == self.hint:
            return
        self.text, self.hint = text, hint
        if not self._w:
            self.setFixedSize(max(28, self.measure(text, hint)), 22)
        self.update()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        f = ui_font(11)
        p.setFont(f)
        fm = QtGui.QFontMetrics(f)
        r = QtCore.QRectF(self.rect())
        p.setPen(TOOLBAR_INK)
        p.drawText(QtCore.QRectF(r.left() + 4, r.top(), fm.horizontalAdvance(self.text) + 2, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text)
        if self.hint:
            p.setPen(TOOLBAR_INK2)
            x = r.left() + 4 + fm.horizontalAdvance(self.text) + 6
            p.drawText(QtCore.QRectF(x, r.top(), r.right() - x, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.hint)


class Toolbar(QtWidgets.QWidget):
    """浮在选区旁边的工具条。不抢焦点（WindowDoesNotAcceptFocus），键盘始终留给覆盖层。"""

    TOOLS = (("select", "选择"), ("rect", "矩形"), ("ellipse", "椭圆"), ("arrow", "箭头"),
             ("pen", "画笔"), ("mosaic", "马赛克"), ("text", "文字"))
    ACTIONS = (("undo", "撤销 (Ctrl+Z)"), ("pin", "贴图 (Ctrl+T)"), ("save", "保存 (Ctrl+S)"),
               ("longshot", "长截图 (Ctrl+L)"), ("ocr", "识别并翻译"),
               ("close", "关闭 (Esc)"), ("confirm", "确认 (Enter)"))
    HINTS = {"select": "整屏", "rect": "拖出矩形", "ellipse": "拖出椭圆", "arrow": "拖出箭头",
             "pen": "按住画线", "mosaic": "涂掉隐私", "text": "点一下输入",
             "longshot": "滚动拼接", "pin": "钉在屏幕上", "save": "存成 PNG",
             "ocr": "认字后送去翻译",
             "close": "放弃这次截图", "undo": "", "confirm": "交付并退出"}

    def __init__(self, session: "SnipSession"):
        super().__init__(None)
        self.session = session
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.buttons: dict[str, _Btn] = {}
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(9, 5, 7, 5)
        lay.setSpacing(1)
        self.title = _Title()
        lay.addWidget(self.title)
        lay.addWidget(_Sep())
        for name, tip in self.TOOLS:
            b = _Btn(name, tip)
            b.clicked.connect(lambda n=name: self.session.set_tool(n))
            b.on_hover = self._hover_tip
            lay.addWidget(b)
            self.buttons[name] = b
        lay.addWidget(_Sep())
        for name, tip in self.ACTIONS:
            b = _Btn(name, tip, primary=name == "confirm")
            b.clicked.connect(lambda n=name: self.session.act(n))
            b.on_hover = self._hover_tip
            lay.addWidget(b)
            self.buttons[name] = b
        # 功能名区域按最宽的一对「名字 + 提示」留够位置，悬停切换时不带着整条工具条抖
        widest = max(self.title.measure(self._label(n), self.HINTS.get(n, ""))
                     for n, _ in self.TOOLS + self.ACTIONS)
        self.title.reserve(widest)
        self.adjustSize()
        self.set_tool("select")

    def _hover_tip(self, kind: str | None):
        name = kind or self.session.tool
        self.title.set_text(self._label(name), self.HINTS.get(name, ""))

    @classmethod
    def _label(cls, name: str) -> str:
        for key, tip in cls.TOOLS + cls.ACTIONS:
            if key == name:
                return tip.split(" ")[0]
        return "选择"

    def set_tool(self, name: str):
        for key, b in self.buttons.items():
            b.on = key == name and key in {n for n, _ in self.TOOLS}
            b.update()
        self.title.set_text(self._label(name), self.HINTS.get(name, ""))
        self.adjustSize()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QtGui.QPen(TOOLBAR_LINE, 1))
        p.setBrush(TOOLBAR_BG)
        p.drawRoundedRect(r, 13, 13)

    def place(self, grect: QtCore.QRectF, screen: QtGui.QScreen):
        w, h = self.sizeHint().width(), self.sizeHint().height()
        g = screen.geometry()
        x = grect.right() - w + 1
        y = grect.bottom() + 8
        if y + h > g.bottom() - 4:
            y = grect.top() - h - 8
        if y < g.top() + 4:
            y = min(grect.bottom() - h - 8, g.bottom() - h - 4)
        x = min(max(x, g.left() + 4), g.right() - w - 3)
        self.move(int(round(x)), int(round(y)))
        self.show()
        self.raise_()


# ====================================================================== 会话
class SnipSession:
    """一次截图：抓一张桌面 -> 每屏一个覆盖层 -> 选区 / 标注 -> 交付（复制 / 保存 / 贴图）。"""

    def __init__(self, service):
        self.service = service
        self.ctx = service.ctx
        self._closed = False
        annotate._mosaic_cache.clear()
        self.desk: QtGui.QImage | None = None
        self.vd, self.desk = capture.grab_desktop()
        self.items: list[dict] = []
        self.tool = "select"
        self.hover: QtCore.QRect | None = None    # 指针处窗口，桌面物理坐标；None = 在桌面
        self.toolbar = Toolbar(self)
        self.overlays: list[Overlay] = []
        self.active: Overlay | None = None
        self._prev_fg = capture.foreground()
        for scr in QtGui.QGuiApplication.screens():
            g = scr.geometry()
            if g.width() < 8 or g.height() < 8:
                continue
            self.overlays.append(Overlay(self, scr))
        if not self.overlays:
            raise RuntimeError("没有可用显示器")
        pos = QtGui.QCursor.pos()
        scr = QtGui.QGuiApplication.screenAt(pos) or QtGui.QGuiApplication.primaryScreen()
        for ov in self.overlays:
            ov.show()
        self.active = next((o for o in self.overlays if o.scr is scr), self.overlays[0])
        self.active.activate()
        self.set_hover(capture.window_at(capture.cursor_physical()))

    # -------------------------------------------------- 状态
    def set_hover(self, hit: tuple[int, QtCore.QRect] | None):
        """更新「指针处窗口」高亮（桌面物理坐标）；变化时广播所有屏各自画自己那段。"""
        rect = hit[1] if hit else None
        if rect == self.hover:
            return
        self.hover = rect
        for ov in self.overlays:
            ov.update()

    def focus(self, ov: Overlay):
        if ov is self.active:
            return
        if self.active is not None:
            self.active.sel = QtCore.QRectF()
            self.active.update()
        self.active = ov
        self.items.clear()
        self.tool = "select"
        self.toolbar.hide()
        ov.activate()
        ov.update()

    def new_selection(self):
        self.items.clear()
        for ov in self.overlays:
            if ov is not self.active:
                ov.sel = QtCore.QRectF()

    def selection_changed(self):
        ov = self.active
        sel = ov.sel_rect() if ov is not None else QtCore.QRectF()
        if ov is None or sel.isEmpty():
            self.toolbar.hide()
            return
        self.toolbar.place(self.selection_global(), ov.scr)

    def selection_global(self) -> QtCore.QRectF:
        ov = self.active
        if ov is None:
            return QtCore.QRectF()
        return ov.sel_rect().translated(QtCore.QPointF(ov.geometry().topLeft()))

    def set_tool(self, name: str):
        self.tool = name
        self.toolbar.set_tool(name)
        if self.active is not None:
            self.active.setFocus()
            self.active.update()

    # -------------------------------------------------- 交付
    def crop_rect(self) -> QtCore.QRect:
        ov = self.active
        s = ov.sel_rect()
        return QtCore.QRect(
            round(ov.src.x() + s.x() * ov.dpr),
            round(ov.src.y() + s.y() * ov.dpr),
            max(1, round(s.width() * ov.dpr)),
            max(1, round(s.height() * ov.dpr)),
        )

    def render(self) -> QtGui.QImage:
        img = self.desk.copy(self.crop_rect())
        r = self.crop_rect()
        p = QtGui.QPainter(img)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.translate(-r.x(), -r.y())
        annotate.draw_items(p, self.items, self.desk)
        p.end()
        return img

    def act(self, name: str):
        if name == "undo":
            if self.items:
                self.items.pop()
            for ov in self.overlays:
                ov.update()
            return
        if name == "close":
            self.close()
            return
        if name == "confirm":
            # 确认 = 按 config 交付：默认复制，关掉 snip.auto_copy 就贴图（和老的 Enter 一致）
            name = "copy" if cfg.get("snip.auto_copy", True) else "pin"
        ov = self.active
        if ov is None or ov.sel_rect().isEmpty():
            if name in ("copy", "save", "pin", "ocr"):
                if ov is not None:
                    ov.update()
            return
        r = ov.sel_rect()
        need = 16 if name == "longshot" else 2
        if r.width() * ov.dpr < need or r.height() * ov.dpr < need:
            if name == "longshot":
                self.service.toast("长截图需要更大的选区")
            return
        if name == "longshot":
            # 长截图要在覆盖层关掉、前台窗口回来之后才能开始滚
            rect = self.crop_rect()
            geo = self.selection_global()
            dpr = ov.dpr
            self.close()
            self.service.start_longshot(rect, geo, dpr)
            return
        img = self.render()
        geo = self.selection_global()
        dpr = ov.dpr
        self.close()
        self.service.deliver(img, name, geo, dpr)
    def close(self):
        if self._closed:
            return
        self._closed = True
        for ov in self.overlays:
            ov.hide()
        self.toolbar.hide()
        self.items.clear()
        self.desk = None
        for ov in self.overlays:
            ov.deleteLater()
        self.toolbar.deleteLater()
        self.overlays = []
        self.active = None
        if self.service._session is self:
            self.service._session = None
        capture.restore_foreground(self._prev_fg)
        self.service.schedule_trim()
