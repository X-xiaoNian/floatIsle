# -*- coding: utf-8 -*-
"""消息列表（HistoryList）的行内点击契约。

`QWidget` 的默认 `mousePressEvent` 是 ignore，ignore 的 press 会沿父链冒泡到
`Island`，岛一接（它用 press 记录拖动起点）就拿到了隐式鼠标 grab，之后的
release 只送给岛 —— `HistoryList.mouseReleaseEvent` 从头到尾不被调用，点行
不跳转、右键也等不到。`QTest.mouseClick` 直接投递 press+release、绕过分发与
grab，所以光靠它测不出这个问题；这里按「accept 与否」断言。
"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from floatisle.ui.pages.home import HistoryList

ROWS = [
    {"kind": "feishu", "name": "飞书", "body": "转正汇报材料", "time": 1764736200},
    {"kind": "qq", "name": "QQ", "body": "张三：在吗", "time": 1764735900},
]


class HistoryListClickTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.w = HistoryList()
        self.w.resize(400, 60)
        self.w.set_rows([dict(r) for r in ROWS])

    def tearDown(self):
        self.w.deleteLater()

    # ---------- 工具 ----------
    def _press(self, y, button=Qt.MouseButton.LeftButton) -> QtGui.QMouseEvent:
        pos = QtCore.QPointF(40.0, float(y))
        ev = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseButtonPress, pos, pos, button, button,
                               Qt.KeyboardModifier.NoModifier)
        QtWidgets.QApplication.sendEvent(self.w, ev)
        return ev

    def _release(self, y, button=Qt.MouseButton.LeftButton) -> QtGui.QMouseEvent:
        pos = QtCore.QPointF(40.0, float(y))
        ev = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseButtonRelease, pos, pos, button,
                               Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QtWidgets.QApplication.sendEvent(self.w, ev)
        return ev

    # ---------- 用例 ----------
    def test_rows_are_single_line(self):
        # 每条消息固定一行，页高只跟条数有关
        self.assertEqual(self.w.height(), int(self.w.ROW_H) * len(ROWS))
        self.assertEqual(self.w._tops, [0.0, self.w.ROW_H])

    def test_press_inside_row_is_accepted(self):
        # 不 accept 就会冒泡到岛并丢掉 release —— 点行不跳转的根因
        self.assertTrue(self._press(15).isAccepted())

    def test_press_outside_row_falls_through(self):
        # 行外必须放行，否则岛在列表下方区域拖不动、也弹不出主菜单
        self.assertFalse(self._press(self.w.height() + 20).isAccepted())

    def test_click_row_emits_row_clicked(self):
        got: list[dict] = []
        self.w.row_clicked.connect(got.append)
        self._press(15)
        self._release(15)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["body"], "转正汇报材料")

    def test_press_one_row_release_another_does_not_click(self):
        got: list[dict] = []
        self.w.row_clicked.connect(got.append)
        self._press(15)
        self._release(45)          # 按下后滑到第二行再松手：不算点击
        self.assertEqual(got, [])

    def test_right_press_on_row_is_accepted_without_clicking(self):
        got: list[dict] = []
        self.w.row_clicked.connect(got.append)
        self.assertTrue(self._press(15, Qt.MouseButton.RightButton).isAccepted())
        self._release(15, Qt.MouseButton.RightButton)
        self.assertEqual(got, [])

    def test_context_menu_on_row_emits_row_menu(self):
        got: list[dict] = []
        self.w.row_menu.connect(got.append)
        ev = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse,
                                     QtCore.QPoint(40, 45), QtCore.QPoint(400, 500))
        QtWidgets.QApplication.sendEvent(self.w, ev)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["body"], "张三：在吗")
        self.assertTrue(ev.isAccepted())

    def test_context_menu_outside_row_is_left_to_island(self):
        got: list[dict] = []
        self.w.row_menu.connect(got.append)
        ev = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse,
                                     QtCore.QPoint(40, self.w.height() + 20),
                                     QtCore.QPoint(400, 500))
        QtWidgets.QApplication.sendEvent(self.w, ev)
        self.assertEqual(got, [])
        self.assertFalse(ev.isAccepted())


if __name__ == "__main__":
    unittest.main()
