# -*- coding: utf-8 -*-
"""快捷键录制小窗：点菜单「设置截图快捷键」后弹出，按一次组合键就写回 config。

为什么要一个独立窗口：灵动岛自己是 WS_EX_NOACTIVATE + 分层窗口，键盘事件进不来；
这里开一个临时的小号前台窗口接键，录完即关。
"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ..ui.theme import ui_font
from . import capture

Qt = QtCore.Qt
CARD = QtGui.QColor(24, 24, 28, 244)


def key_name(k: int) -> str:
    if int(Qt.Key.Key_A) <= k <= int(Qt.Key.Key_Z):
        return chr(k)
    if int(Qt.Key.Key_0) <= k <= int(Qt.Key.Key_9):
        return chr(k)
    if int(Qt.Key.Key_F1) <= k <= int(Qt.Key.Key_F12):
        return f"F{k - int(Qt.Key.Key_F1) + 1}"
    if k == int(Qt.Key.Key_Space):
        return "Space"
    return ""


def combo_text(k: int, mods: QtCore.Qt.KeyboardModifier) -> str:
    name = key_name(k)
    if not name:
        return ""
    parts = []
    if mods & Qt.KeyboardModifier.ControlModifier:
        parts.append("Ctrl")
    if mods & Qt.KeyboardModifier.AltModifier:
        parts.append("Alt")
    if mods & Qt.KeyboardModifier.ShiftModifier:
        parts.append("Shift")
    if mods & Qt.KeyboardModifier.MetaModifier:
        parts.append("Win")
    if not parts and not name.startswith("F"):
        return ""          # 裸字母会挡住正常打字，不接受
    parts.append(name)
    return "+".join(parts)


class HotkeyGrab(QtWidgets.QWidget):
    captured = QtCore.Signal(str)

    def __init__(self, current: str = ""):
        super().__init__(None)
        self.current = current or "未设置"
        self.hint = "按一次组合键 · Esc 取消 · Backspace 关闭截图快捷键"
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(380, 138)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def showEvent(self, e):
        super().showEvent(e)
        scr = QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos()) or QtGui.QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.geometry()
            self.move(g.center() - self.rect().center())
        try:
            capture.force_foreground(int(self.winId()))
        except Exception:      # noqa: BLE001
            pass
        self.activateWindow()
        self.setFocus()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 32), 1))
        p.setBrush(CARD)
        p.drawRoundedRect(r, 16, 16)
        p.setFont(ui_font(13, QtGui.QFont.Weight.DemiBold))
        p.setPen(QtGui.QColor(255, 255, 255, 240))
        p.drawText(QtCore.QRectF(0, 22, r.width(), 24), Qt.AlignmentFlag.AlignCenter, "设置截图快捷键")
        # 当前 / 待按的位置
        chip = QtCore.QRectF(70, 56, r.width() - 140, 34)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(255, 255, 255, 26))
        p.drawRoundedRect(chip, 9, 9)
        p.setFont(ui_font(14, QtGui.QFont.Weight.Medium, num=True))
        p.setPen(QtGui.QColor(255, 255, 255, 235))
        p.drawText(chip, Qt.AlignmentFlag.AlignCenter, "请按键…")
        p.setFont(ui_font(10.5))
        p.setPen(QtGui.QColor(255, 255, 255, 130))
        p.drawText(QtCore.QRectF(12, 98, r.width() - 24, 30),
                   Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                   f"当前：{self.current}    {self.hint}")

    def keyPressEvent(self, e: QtGui.QKeyEvent):
        k = e.key()
        if k == Qt.Key.Key_Escape:
            self.close()
            return
        if k == Qt.Key.Key_Backspace:
            self._done("")
            return
        if k in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            return
        spec = combo_text(k, e.modifiers())
        if spec:
            self._done(spec)

    def _done(self, spec: str):
        self.captured.emit(spec)
        self.close()

    def mousePressEvent(self, e: QtGui.QMouseEvent):
        self.close()
