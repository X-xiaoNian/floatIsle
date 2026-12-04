# -*- coding: utf-8 -*-
"""小卫星：从灵动岛吐出来的一颗活内容窗口。

和 snip/pin.py 的贴图是两件事：贴图装的是静态位图，关掉就没了；小卫星挂的是一条
活内容（消息 / 股票 / Agent 会话 / 翻译结果），由数据源推着更新，能拖到任意一块
屏幕，也能拖回岛上被吸回去。

窗口标志照抄 PinWindow（无边框 / 置顶 / 工具窗 / 不抢焦点），但**不设 owner**：
被拥有的窗口会被 Qt 绑进拥有者那一块屏的 DPI 组，拖到另一块不同缩放的屏幕上时
尺寸会按旧 DPR 重画（实测就是「突然变得很大」）。小卫星是独立顶层窗口，跨屏时
Qt 自己会改 DPR，这里只要在屏幕变化后重排一次就行。

本模块对外只有 SatelliteHost（谁要几颗、超过上限收哪颗）和 Satellite（单颗）。
尺寸按收起态高度（ui/compact.py 的 H_IDLE）的 0.6~1.2 倍取，默认 1.18 倍。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.config import DATA_DIR
from ..core.crash import warn
from .anim import Spring, clamp
from .compact import H_IDLE
from .theme import G, icon_font, theme, ui_font

Qt = QtCore.Qt

MIN_SCALE, MAX_SCALE = 0.6, 1.2      # 相对 H_IDLE 的高度倍数
STORE_PATH = DATA_DIR / "satellites.json"
RECALL_MS = 260                      # 吸回去的动画时长
MIN_VISIBLE = 0.35                   # 拖动时至少留多少比例在屏幕内

KIND_LABELS = {"message": "消息", "stock": "股票", "agent": "Agent", "text": "翻译"}


class Satellite(QtWidgets.QWidget):
    """一颗小卫星。内容由 set_data() 推进来，自己不认识任何服务。"""

    closed = QtCore.Signal(object)      # 自己消失了（拖回岛 / 点收回 / 程序关）
    recalled = QtCore.Signal(object)    # 请求回归，宿主负责从列表里摘掉
    moved = QtCore.Signal(object)       # 拖完落脚了（宿主可以记位置）

    def __init__(self, kind: str, owner: QtWidgets.QWidget | None = None):
        # owner 只为兼容旧调用保留，不再传给 QWidget：见模块 docstring 的跨屏 DPI 说明
        super().__init__(None)
        self.kind = kind if kind in KIND_LABELS else "other"
        self.title = ""
        self.value = ""
        self.sub = ""
        self.glyph = G.BELL
        self.color: QtGui.QColor | None = None
        self.key = ""                    # 宿主用来认重、定位持久化
        self._hover = False
        self._drag: QtCore.QPoint | None = None
        self._drag_from = QtCore.QPoint()
        self._recall: Spring | None = None
        self._recall_from = QtCore.QPoint()
        self._recall_to = QtCore.QPoint()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._step_recall)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._h = self._height()
        self.resize(132, self._h)
        theme.changed.connect(self.update)

    # -------------------------------------------------- 尺寸 / 内容
    def _height(self) -> int:
        return max(20, min(round(H_IDLE * MAX_SCALE), round(H_IDLE * 1.18)))

    def set_data(self, title: str, value: str, sub: str = "", glyph: str | None = None,
                 color: QtGui.QColor | None = None, key: str = ""):
        """推一条新内容。文本没变就不重排，避免数据源每轮刷新都把窗口撑一下。"""
        same = (title == self.title and value == self.value and sub == self.sub
                and glyph == (glyph or self.glyph) and key == (key or self.key))
        self.title, self.value, self.sub = title, value, sub
        if glyph:
            self.glyph = glyph
        if key:
            self.key = key
        self.color = color
        if not same:
            self._fit()
            self.update()

    def _fit(self):
        w = self._content_width()
        if w != self.width():
            self.resize(w, self._h)
            self.update()

    def _fonts(self):
        return ui_font(11.0, QtGui.QFont.Weight.Medium), ui_font(13.0, QtGui.QFont.Weight.DemiBold)

    def _content_width(self) -> int:
        ft, fv = self._fonts()
        mt, mv = QtGui.QFontMetricsF(ft), QtGui.QFontMetricsF(fv)
        w = 12 + 16 + 7                                   # 左侧留白 + 图标 + 间距
        if self.title:
            w += mt.horizontalAdvance(self.title)
        if self.title and self.value:
            w += 8
        if self.value:
            w += mv.horizontalAdvance(self.value)
        if self.sub:
            w += 7 + QtGui.QFontMetricsF(ui_font(10.0)).horizontalAdvance(self.sub)
        w += 12                                            # 右侧留白
        if self._hover:
            w += 20 + 6                                    # 收回按钮
        return int(clamp(w, 96, 280))

    # -------------------------------------------------- 绘制
    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing, True)
        p.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 0))     # 跨屏换 DPR 后别留旧像素
        p.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_SourceOver)
        r = QtCore.QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        rad = min(r.height(), r.width()) / 2
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, rad, rad)

        # 底：和岛的着色层同一套语言（卡片色 + 纵向高光 + 双向描边），不另起一套观感
        g = QtGui.QLinearGradient(0, r.top(), 0, r.bottom())
        g.setColorAt(0.0, theme.card(0.98 if self._hover else 0.92))
        g.setColorAt(1.0, theme.card(0.86 if self._hover else 0.80))
        p.fillPath(path, g)
        rim = QtGui.QLinearGradient(0, r.top(), 0, r.bottom())
        rim.setColorAt(0.0, theme.rim_top())
        rim.setColorAt(1.0, theme.rim_bottom())
        p.setPen(QtGui.QPen(QtGui.QBrush(rim), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        # 内容：图标 + 标题 + 值 +（可选）副标
        cy = r.center().y()
        ft, fv = self._fonts()
        x = r.left() + 12
        p.setFont(icon_font(13.0))
        p.setPen(self.color or theme.text2(0.95))
        p.drawText(QtCore.QRectF(x, cy - 9, 16, 18), Qt.AlignmentFlag.AlignCenter, self.glyph)
        x += 23
        limit = r.right() - (26 if self._hover else 12)
        if self.title:
            p.setFont(ft)
            p.setPen(theme.text3(1.0))
            mw = QtGui.QFontMetricsF(ft).horizontalAdvance(self.title)
            p.drawText(QtCore.QRectF(x, cy - 8, min(mw + 1, max(1.0, limit - x)), 16),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.title)
            x += mw + 8
        if self.value and x < limit:
            p.setFont(fv)
            p.setPen(self.color or theme.text(1.0))
            mw = QtGui.QFontMetricsF(fv).horizontalAdvance(self.value)
            p.drawText(QtCore.QRectF(x, cy - 9, min(mw + 1, max(1.0, limit - x)), 18),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.value)
            x += mw + 7
        if self.sub and x < limit:
            fs = ui_font(10.0)
            p.setFont(fs)
            p.setPen(theme.text3(0.9))
            mw = QtGui.QFontMetricsF(fs).horizontalAdvance(self.sub)
            p.drawText(QtCore.QRectF(x, cy - 7, min(mw + 1, max(1.0, limit - x)), 14),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.sub)

        if self._hover:
            p.setFont(icon_font(10.0))
            p.setPen(theme.text3(0.85))
            p.drawText(QtCore.QRectF(r.right() - 20, cy - 8, 14, 16),
                       Qt.AlignmentFlag.AlignCenter, G.CLOSE)

    # -------------------------------------------------- 跨屏
    def changeEvent(self, e):
        # 换屏 / 换 DPR：Qt 会重建 backing store，这里必须重排并整块重画，
        # 否则旧尺寸的像素会被按新 DPR 放大，看起来就是「突然变得很大」。
        if e.type() in (QtCore.QEvent.Type.ScreenChangeInternal,
                        QtCore.QEvent.Type.DevicePixelRatioChange,
                        QtCore.QEvent.Type.WindowStateChange):
            self._refit()
        super().changeEvent(e)

    def _refit(self):
        # 拖动途中和吸回途中都不重排：前者的坐标每帧都在变，后者正在按比例缩，
        # 这时候 resize 会把动画撕开（表现为闪一下、或者尺寸跳变）。
        if self._drag is not None or self._recall is not None:
            return
        self._h = self._height()
        self.resize(self._content_width(), self._h)
        self.move(_clamp_to_screens(self.pos(), self.size()))
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        wh = self.windowHandle()
        if wh is not None:
            try:
                wh.screenChanged.connect(lambda _s: self._refit())
            except Exception:            # noqa: BLE001
                pass
        self.raise_()

    # -------------------------------------------------- 交互
    def _recall_rect(self) -> QtCore.QRectF:
        r = QtCore.QRectF(self.rect())
        return QtCore.QRectF(r.right() - 24, r.top(), 24, r.height())

    def enterEvent(self, e):
        self._hover = True
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._fit()
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self._fit()
        self.update()

    def begin_move(self, gpos: QtCore.QPoint | None = None):
        """开始拖（也供长按拖出时由 app 直接调用，跳过按下那一步）。"""
        gp = gpos or QtGui.QCursor.pos()
        self._drag = gp - self.pos()
        self._drag_from = self.pos()
        self._hover = False
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.raise_()

    def drag_to(self, gpos: QtCore.QPoint | None = None):
        if self._drag is None:
            return
        gp = gpos or QtGui.QCursor.pos()
        self.move(_clamp_to_screens(gp - self._drag, self.size()))

    def finish_move(self):
        if self._drag is None:
            return
        self._drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        if self.pos() != self._drag_from:
            self.moved.emit(self)

    def mousePressEvent(self, e: QtGui.QMouseEvent):
        if e.button() == Qt.MouseButton.LeftButton:
            if self._hover and self._recall_rect().contains(QtCore.QPointF(e.position())):
                self.recall()
                return
            self.begin_move(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e: QtGui.QMouseEvent):
        self.drag_to(e.globalPosition().toPoint())

    def mouseReleaseEvent(self, e: QtGui.QMouseEvent):
        self.finish_move()

    def mouseDoubleClickEvent(self, e: QtGui.QMouseEvent):
        if e.button() == Qt.MouseButton.LeftButton:
            self.recall()

    def wheelEvent(self, e: QtGui.QWheelEvent):
        e.ignore()      # 卫星不吃滚轮，让底下的窗口照常滚

    def keyPressEvent(self, e: QtGui.QKeyEvent):
        if e.key() == Qt.Key.Key_Escape:
            self.recall()
            return
        super().keyPressEvent(e)

    # -------------------------------------------------- 回归
    def recall(self, to: QtCore.QPoint | None = None):
        """收回：朝目的点缩着淡出，动画结束才 close。to 不给就原地缩小。"""
        if self._recall is not None:
            return
        self._recall_from = self.pos()
        self._recall_to = to if to is not None else self.pos() + QtCore.QPoint(
            self.width() // 2, self.height() // 2)
        self._recall = Spring(1.0, 260.0, 0.9, 0.01)
        self._recall.to(0.0)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._timer.start()

    def _step_recall(self):
        if self._recall is None:
            self._timer.stop()
            return
        self._recall.step(1 / 60.0)
        k = clamp(self._recall.x, 0.0, 1.0)
        w = max(1, round(self.width() * k))
        h = max(1, round(self._h * k))
        self.resize(w, h)
        self.move(round(self._recall_to.x() + (self._recall_from.x() - self._recall_to.x()) * k),
                  round(self._recall_to.y() + (self._recall_from.y() - self._recall_to.y()) * k))
        self.setWindowOpacity(0.15 + 0.85 * k)
        if self._recall.rest or k <= 0.02:
            self._timer.stop()
            self.recall_done()

    def recall_done(self):
        self.recalled.emit(self)
        self.close()

    def closeEvent(self, e):
        self._timer.stop()
        self.closed.emit(self)
        super().closeEvent(e)


def _clamp_to_screens(pos: QtCore.QPoint, size: QtCore.QSize) -> QtCore.QPoint:
    """拖到屏幕边缘时留住一截，别让卫星整个飘到取不回来的地方（跨屏时按并集算）。"""
    union = QtCore.QRect()
    for s in QtWidgets.QApplication.screens():
        union = union.united(s.availableGeometry())
    if union.isEmpty():
        return pos
    keep_x = max(24, round(size.width() * MIN_VISIBLE))
    keep_y = max(16, round(size.height() * MIN_VISIBLE))
    x = max(union.left() - size.width() + keep_x, min(pos.x(), union.right() - keep_x))
    y = max(union.top() - size.height() + keep_y, min(pos.y(), union.bottom() - keep_y))
    return QtCore.QPoint(x, y)


class SatelliteHost(QtCore.QObject):
    """管小卫星的集合：上限、落点、持久化。

    上限独立于 snip.max_pins；超出就收最旧那颗。持久化默认关（规范 §6：重启恢复
    默认关闭），打开后落 data/satellites.json。
    """

    changed = QtCore.Signal()

    def __init__(self, owner: QtWidgets.QWidget | None = None, parent=None):
        super().__init__(parent)
        self.owner = owner
        self._items: list[Satellite] = []
        self.max_count = 3
        self.persist = False
        self._anchor = QtCore.QPoint(0, 0)      # 岛的全局锚点，吐出的默认落点
        self.is_on_island = None                # (QPoint) -> bool，装配时由 app 注入

    # -------------------------------------------------- 集合
    def items(self) -> list[Satellite]:
        return list(self._items)

    def count(self) -> int:
        return len(self._items)

    def set_anchor(self, gpos: QtCore.QPoint):
        self._anchor = gpos

    def is_full(self) -> bool:
        return len(self._items) >= max(1, int(self.max_count))

    def birth_position(self, size: QtCore.QSize, slot: int = -1,
                       near: QtCore.QPoint | None = None) -> QtCore.QPoint:
        """落点：优先贴着鼠标（长按拖出来的那颗就落在手边），否则从岛心往右下错开。

        anchor 是 (0,0) 且没有鼠标位置时退到主屏右上角 —— 绝不能落在左上角，
        那一块正是「看不见」的地方（用户实测反馈）。
        """
        if near is not None:
            p = near + QtCore.QPoint(14, 10)
            return _clamp_to_screens(p, size)
        n = slot if slot >= 0 else len(self._items)
        if self._anchor.isNull():
            scr = QtWidgets.QApplication.primaryScreen()
            avail = scr.availableGeometry() if scr is not None else QtCore.QRect(0, 0, 1280, 800)
            p = QtCore.QPoint(avail.center().x() - size.width() // 2,
                              avail.center().y() - size.height() // 2)
            return _clamp_to_screens(p, size)
        step = 10
        p = QtCore.QPoint(self._anchor.x() + 18 + n * step,
                          self._anchor.y() + 18 + n * step)
        return _clamp_to_screens(p, size)

    def spawn(self, kind: str, title: str, value: str, sub: str = "",
              glyph: str | None = None, color: QtGui.QColor | None = None,
              key: str = "", at: QtCore.QPoint | None = None) -> Satellite | None:
        """新建一颗。满了先收最旧那颗 —— 规范要求「超出最旧自动回归」。

        带 key 且已经有一颗同 key 的：就地换内容并提到前面，不再长第二颗。
        否则同一支股票 / 同一类消息被拖两次就会有两个窗口抢同一份数据，
        更新只会落到先建的那颗上（实测就是这样「新消息不刷新」的）。
        """
        if key:
            same = self.find(key)
            if same is not None:
                same.set_data(title, value, sub, glyph, color, key)
                if not same.isVisible():
                    same.move(self.birth_position(same.size(), near=at))
                    same.show()
                same.raise_()
                # 提到队列末尾：它现在是「最新」的那一颗，上限淘汰时不该先被收
                self._items.remove(same)
                self._items.append(same)
                self.changed.emit()
                return same
        if self.is_full():
            oldest = self._items[0]
            self._items.remove(oldest)
            oldest.recall(self._anchor)
            self.changed.emit()
        sat = Satellite(kind, self.owner)
        sat.set_data(title, value, sub, glyph, color, key)
        sat.recalled.connect(self._on_recalled)
        sat.closed.connect(self._on_closed)
        sat.moved.connect(self._on_moved)
        sat.move(self.birth_position(sat.size(), near=at))
        sat.show()
        sat.raise_()
        self._items.append(sat)
        self.changed.emit()
        return sat

    def find(self, key: str) -> Satellite | None:
        for s in self._items:
            if key and s.key == key:
                return s
        return None

    def recall_all(self, to: QtCore.QPoint | None = None):
        for s in list(self._items):
            s.recall(to)
        self._items.clear()
        self.changed.emit()

    def close_all(self):
        for s in list(self._items):
            s.closed.disconnect()
            s.close()
        self._items.clear()
        self.changed.emit()

    # -------------------------------------------------- 事件
    def _drop(self, sat):
        if sat in self._items:
            self._items.remove(sat)
            self.changed.emit()

    def _on_recalled(self, sat):
        self._drop(sat)

    def _on_closed(self, sat):
        self._drop(sat)

    def _on_moved(self, sat):
        # 拖回岛上就融合：命中判定由 app 注入（它拿着 island._inside）
        hit = self.is_on_island
        if hit is not None:
            try:
                if hit(self.center(sat)):
                    sat.recall(self._anchor)
                    self._save()
                    self.changed.emit()
                    return
            except Exception:        # noqa: BLE001
                pass
        self._save()
        self.changed.emit()

    def center(self, sat: Satellite) -> QtCore.QPoint:
        return sat.pos() + QtCore.QPoint(sat.width() // 2, sat.height() // 2)

    # -------------------------------------------------- 持久化
    def _save(self):
        if not self.persist:
            return
        try:
            data = [{"kind": s.kind, "key": s.key, "x": s.pos().x(), "y": s.pos().y()}
                    for s in self._items]
            tmp = STORE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(STORE_PATH)
        except Exception as e:      # noqa: BLE001
            warn(f"小卫星位置保存失败：{e}")

    def load(self) -> list[dict]:
        """读出上次的位置记录。只读不建 —— 恢复要内容源，那是调用方的事。"""
        if not self.persist:
            return []
        try:
            if not Path(STORE_PATH).exists():
                return []
            data = json.loads(Path(STORE_PATH).read_text(encoding="utf-8"))
            return [d for d in data if isinstance(d, dict) and "kind" in d]
        except Exception as e:      # noqa: BLE001
            warn(f"小卫星位置读取失败：{e}")
            return []


def now_ms() -> float:
    return time.time() * 1000.0
