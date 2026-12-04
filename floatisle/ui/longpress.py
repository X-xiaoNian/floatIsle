# -*- coding: utf-8 -*-
"""长按识别（阶段 C 的触发口）。

列表行（消息 / 自选股 / Agent 会话）与翻译结果都用这一份：按下起 400 ms 计时，
中途拖动超过容差或松开就取消。只负责「判定长按」，长按之后做什么交给持有者。

为什么不做成 QWidget 子类：这些行本来就有自己的 mousePress/Move/Release，
继承会逼着每个类都改基类；组合一个 QObject 只加三行调用。
"""
from __future__ import annotations

import math

from PySide6 import QtCore

HOLD_MS = 400
MOVE_TOL = 6.0


class LongPress(QtCore.QObject):
    fired = QtCore.Signal()

    def __init__(self, parent: QtCore.QObject | None = None, hold_ms: int = HOLD_MS):
        super().__init__(parent)
        self._origin: QtCore.QPointF | None = None
        self._armed = False
        self._fired = False
        self._timer = QtCore.QTimer(self, singleShot=True, interval=max(80, int(hold_ms)))
        self._timer.timeout.connect(self._fire)

    def press(self, pos: QtCore.QPointF):
        """按下时调用。pos 用控件局部坐标。"""
        self._origin = QtCore.QPointF(pos)
        self._armed = True
        self._fired = False
        self._timer.start()

    def move(self, pos: QtCore.QPointF) -> bool:
        """移动时调用；返回 True 表示这次移动已取消长按（调用方可以开始拖拽）。"""
        if not self._armed or self._origin is None:
            return False
        d = pos - self._origin
        if math.hypot(d.x(), d.y()) > MOVE_TOL:
            self.cancel()
            return True
        return False

    def release(self) -> bool:
        """松开时调用；返回 True 表示这次按下已被长按消费（调用方不要再当点击处理）。"""
        fired = self._fired
        self.cancel()
        self._fired = False
        return fired

    def cancel(self):
        self._origin = None
        self._armed = False
        self._timer.stop()

    def pending(self) -> bool:
        return self._armed

    # ------------------------------------------------------------ 内部
    def _fire(self):
        if not self._armed:
            return
        self._armed = False
        self._fired = True
        self.fired.emit()
