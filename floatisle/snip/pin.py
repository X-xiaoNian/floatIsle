# -*- coding: utf-8 -*-
"""贴图：把截图变成一张悬浮置顶的图片，像 Snipaste 一样随手贴在屏幕上对照。

内存：每张贴图就是一张 QPixmap（= 宽 × 高 × 4 字节），所以同时存在的数量有上限
（config: snip.max_pins，默认 3），超出就关掉最旧的一张；关掉时立刻释放。
贴图窗口默认不抢焦点，Esc 关不了它，用右键菜单 / 中键关闭。
"""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.bg import run_bg
from ..ui.pages.system import styled_menu
from .filing import save_png

Qt = QtCore.Qt
MIN_SCALE, MAX_SCALE = 0.1, 6.0


class PinWindow(QtWidgets.QWidget):
    closed = QtCore.Signal(object)

    def __init__(self, pm: QtGui.QPixmap, geo: QtCore.QRectF, dpr: float, service,
                 owner: QtWidgets.QWidget | None = None):
        # owner 传灵动岛窗口：Windows 里「被拥有的窗口」永远压在拥有者之上，
        # 这样灵动岛自己 raise_() 也不会盖住贴图（它的窗口覆盖了大片透明区域）。
        super().__init__(owner)
        self.pm = pm
        self.dpr = max(0.5, float(dpr or 1.0))
        self.service = service
        self.scale = 1.0
        self._drag: QtCore.QPoint | None = None
        self._hover = False
        self._menu: QtWidgets.QMenu | None = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        # 注意：这里不能加 WA_TranslucentBackground。贴图本身是不透明矩形，一旦变成
        # 逐像素 alpha 的分层窗口，实测会出现「表面拿不到内容 → 整块透明 → 鼠标穿透」，
        # 贴图既看不见也点不动（exstyle LAYERED）。不透明窗口命中测试稳定，且少一层合成。
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.base_w = geo.width()
        self.base_h = geo.height()
        self._apply_size()
        self.move(round(geo.x()), round(geo.y()))

    # -------------------------------------------------- 尺寸 / 绘制
    def _apply_size(self):
        self.resize(max(16, round(self.base_w * self.scale)), max(16, round(self.base_h * self.scale)))

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        # 两参数重载：整张 pixmap 铺满窗口，dpr 由 Qt 处理
        p.drawPixmap(self.rect(), self.pm)
        r = QtCore.QRectF(self.rect())
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 90 if self._hover else 40), 1))
        p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))

    # -------------------------------------------------- 鼠标
    def showEvent(self, e):
        super().showEvent(e)
        self.raise_()          # 永远压在其他置顶窗口（灵动岛等）之上

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mousePressEvent(self, e: QtGui.QMouseEvent):
        if e.button() == Qt.MouseButton.MiddleButton:
            self.close()
            return
        if e.button() == Qt.MouseButton.RightButton:
            self._popup(e.globalPosition().toPoint())
            return
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.raise_()

    def mouseMoveEvent(self, e: QtGui.QMouseEvent):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e: QtGui.QMouseEvent):
        self._drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseDoubleClickEvent(self, e: QtGui.QMouseEvent):
        if e.button() == Qt.MouseButton.LeftButton:
            self.zoom_to(1.0 if abs(self.scale - 1.0) > 0.02 else 2.0)

    def wheelEvent(self, e: QtGui.QWheelEvent):
        step = 1.1 if e.angleDelta().y() > 0 else 1 / 1.1
        self._zoom(self.scale * step, e.position())

    # -------------------------------------------------- 缩放（以光标为锚点）
    def zoom_to(self, scale: float):
        self._zoom(scale, None)

    def _zoom(self, scale: float, anchor: QtCore.QPointF | None):
        new = max(MIN_SCALE, min(MAX_SCALE, scale))
        if abs(new - self.scale) < 1e-4:
            return
        ratio = new / self.scale
        gpos = self.pos()
        if anchor is None:
            anchor = QtCore.QPointF(self.width() / 2, self.height() / 2)
        self.scale = new
        self._apply_size()
        self.move(round(gpos.x() - anchor.x() * (ratio - 1)), round(gpos.y() - anchor.y() * (ratio - 1)))

    # -------------------------------------------------- 菜单
    def _popup(self, gpos: QtCore.QPoint):
        m = styled_menu(self)
        act = m.addAction("复制图片")
        act.triggered.connect(self.copy)
        act = m.addAction("另存为…")
        act.triggered.connect(self.save_as)
        sm = m.addMenu("缩放")
        for label, s in (("适应原图 100%", 1.0), ("放大 200%", 2.0), ("缩小 50%", 0.5)):
            a = sm.addAction(("✓  " if abs(self.scale - s) < 0.02 else "    ") + label)
            a.triggered.connect(lambda _=False, v=s: self.zoom_to(v))
        om = m.addMenu("不透明度")
        for pct in (100, 90, 75, 50, 30):
            a = om.addAction(f"{pct}%")
            a.triggered.connect(lambda _=False, v=pct: self.setWindowOpacity(v / 100))
        m.addSeparator()
        act = m.addAction("关闭这张贴图（中键）")
        act.triggered.connect(self.close)
        act = m.addAction("关闭全部贴图")
        act.triggered.connect(self.service.close_pins)
        self._menu = m       # 防止被 GC 掉
        m.popup(gpos)

    def copy(self):
        QtWidgets.QApplication.clipboard().setImage(self.pm.toImage())
        self.service.toast("已复制贴图")

    def save_as(self):
        default = self.service.next_path()
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            None, "保存贴图", str(default), "PNG 图片 (*.png);;JPEG 图片 (*.jpg)")
        if path:
            run_bg(save_png, self.pm.toImage(), path,
                   on_done=lambda p: self.service.toast(f"已保存 {Path(p).name}"),
                   on_error=lambda ex: self.service.toast("保存失败", str(ex)))

    def closeEvent(self, e):
        self.closed.emit(self)
        super().closeEvent(e)
