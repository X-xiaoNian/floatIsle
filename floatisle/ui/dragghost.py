# -*- coding: utf-8 -*-
"""拖拽幽灵：按住岛里的东西往外拖时，跟着鼠标走的一小块预览。

为什么不用 Qt 的 QDrag：QDrag 走的是 OLE，落点必须是注册过 IDropTarget 的窗口，
而岛是分层窗口（WA_TranslucentBackground + WS_EX_NOACTIVATE + 可穿透样式），OLE
拖放落到它上面并不可靠 —— 实际表现就是「拖过去什么都没发生」。而这件事本来也
不需要跨进程：源和落点都在浮屿自己家里，用普通鼠标事件就够（Qt 在按住期间有
隐式抓取，鼠标出了窗口也照样收得到 move / release，滑块拖出窗口就是这么工作的）。

长按分裂小卫星也是同一套动作（按住 → 跟着走 → 松手落点），只是落点之后做的事
不同，所以合成一个 DragSession：谁发起谁负责在 move / release 里转发坐标，
落点由 app 注册的 on_drop 决定去向。
"""
from __future__ import annotations

import ctypes

from PySide6 import QtCore, QtGui, QtWidgets

from .theme import G, icon_font, theme, ui_font

Qt = QtCore.Qt

# 拖动期间直接问系统「左键还按着吗」：源控件在拖动途中可能被收起（岛从展开缩成
# 胶囊）、可能被隐藏，那时 Qt 会悄悄释放隐式抓取，release 就到不了我们手里。
# 自己轮询按键状态则不受这些影响，落点也永远是最新的光标位置。
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = ctypes.c_short
_VK_LBUTTON = 0x01


def _left_down() -> bool:
    return bool(_user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000)


class _Ghost(QtWidgets.QWidget):
    """跟着鼠标的那一小条。纯装饰，绝不参与命中（鼠标事件要穿透到下面的窗口）。"""

    def __init__(self):
        super().__init__(None)
        self.text = ""
        self.glyph = G.PIN
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.resize(140, 30)

    def set_content(self, text: str, glyph: str | None = None):
        self.text = text or ""
        if glyph:
            self.glyph = glyph
        fm = QtGui.QFontMetricsF(ui_font(11.0, QtGui.QFont.Weight.Medium))
        w = 12 + 16 + 7 + fm.horizontalAdvance(self.text) + 14
        self.resize(int(max(96, min(280, round(w)))), 30)
        self.update()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = r.height() / 2
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p.fillPath(path, theme.card(0.94))
        p.setPen(QtGui.QPen(theme.accent, 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        cy = r.center().y()
        p.setFont(icon_font(12.0))
        p.setPen(theme.accent)
        p.drawText(QtCore.QRectF(r.left() + 8, cy - 8, 16, 16), Qt.AlignmentFlag.AlignCenter, self.glyph)
        p.setFont(ui_font(11.0, QtGui.QFont.Weight.Medium))
        p.setPen(theme.text(0.95))
        p.drawText(QtCore.QRectF(r.left() + 30, cy - 8, r.width() - 40, 16),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.text)


class DragSession(QtCore.QObject):
    """当前这一次拖动。同一时刻只有一次，重复 start 会先收掉上一次。"""

    ended = QtCore.Signal(bool)          # True = 落点有效并已交付，False = 取消

    def __init__(self):
        super().__init__(None)
        self.payload: dict | None = None
        self.mode = "absorb"             # "absorb" 拖去吞；"satellite" 拖去分裂
        self._ghost = _Ghost()
        self._active = False
        self._origin = QtCore.QPoint(0, 0)   # 起手位置，用来算「拖出去多远」
        self.travel = 0                      # 到目前为止离起手点的最大距离（px）
        self._carry_offset = QtCore.QPoint(0, 0)   # 拖真窗口时：窗口相对光标的位置
        self._on_drop = None             # (payload, mode, QPoint) -> bool
        self._on_begin = None            # () -> None
        self._on_finish = None           # () -> None
        self._carry = None               # 直接拖着走真窗口（长按拖出小卫星）
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
    # ---------------------------------------------------------------- 装配
    def bind(self, on_drop=None, on_begin=None, on_finish=None):
        """app 装配时调一次。on_drop 返回 True 表示这次拖动被接受了。"""
        self._on_drop = on_drop
        self._on_begin = on_begin
        self._on_finish = on_finish

    def active(self) -> bool:
        return self._active

    # ---------------------------------------------------------------- 生命周期
    def start(self, payload: dict | None, preview: str = "", mode: str = "absorb",
              glyph: str | None = None, carry=None) -> bool:
        """起手。

        carry 给一个真窗口时（长按拖出小卫星），就不显示幽灵，直接拖着那个窗口走 ——
        用户要看到的是卫星跟着手，不是一条占位提示。
        """
        if not payload:
            return False
        self.cancel()
        self.payload = dict(payload)
        self.mode = mode if mode in ("absorb", "satellite") else "absorb"
        self._active = True
        self._origin = QtGui.QCursor.pos()
        self.travel = 0
        if carry is not None:
            self._carry = carry
            self._carry_offset = carry.pos() - self._origin
            self._ghost.hide()
        else:
            self._carry = None
            self._carry_offset = QtCore.QPoint(0, 0)
            self._ghost.set_content(preview or "拖到岛上松开", glyph)
            self._ghost.move(self._origin + QtCore.QPoint(16, 14))
            self._ghost.show()
        self._timer.start()
        if self._on_begin is not None:
            try:
                self._on_begin()
            except Exception:            # noqa: BLE001
                pass
        return True

    def move(self, gpos: QtCore.QPoint | None = None):
        if not self._active:
            return
        gp = gpos or QtGui.QCursor.pos()
        self.travel = max(self.travel, (gp - self._origin).manhattanLength())
        if self._carry is not None:
            p = gp + self._carry_offset
            try:
                # 拖真窗口时要跟着屏幕边界夹住，否则能一路拖出可见区
                from .satellite import _clamp_to_screens
                p = _clamp_to_screens(p, self._carry.size())
            except Exception:            # noqa: BLE001
                pass
            self._carry.move(p)
            return
        self._ghost.move(gp + QtCore.QPoint(16, 14))

    def _tick(self):
        """兜底：源控件收起 / 隐藏时 Qt 会丢隐式抓取，release 就回不来。

        每 16ms 自己看一眼光标和左键状态；键已经松了就地结算，落点取最新光标。
        """
        if not self._active:
            self._timer.stop()
            return
        self.move()
        if not _left_down():
            self.drop()

    def drop(self, gpos: QtCore.QPoint | None = None) -> bool:
        """松手：把落点交给 app。返回 True 表示有人接了这笔账。"""
        if not self._active or self.payload is None:
            return False
        gp = gpos or QtGui.QCursor.pos()
        payload, mode = self.payload, self.mode
        ok = False
        if self._on_drop is not None:
            try:
                ok = bool(self._on_drop(payload, mode, gp))
            except Exception:            # noqa: BLE001
                ok = False
        self._close()
        self.ended.emit(ok)
        return ok

    def cancel(self):
        if not self._active:
            return
        self._close()
        self.ended.emit(False)

    def _close(self):
        self._active = False
        self.payload = None
        self._carry = None
        self._timer.stop()
        self._ghost.hide()
        if self._on_finish is not None:
            try:
                self._on_finish()
            except Exception:            # noqa: BLE001
                pass


_session: DragSession | None = None


def busy() -> bool:
    """有没有正在拖。悬停轮询每 25ms 问一次，不能顺手把 session 建出来（那会造一个窗口）。"""
    return _session is not None and _session.active()


def session() -> DragSession:
    """全局唯一的那一次拖动（没有就建）。"""
    global _session
    if _session is None:
        _session = DragSession()
    return _session


__all__ = ["DragSession", "session", "busy"]
