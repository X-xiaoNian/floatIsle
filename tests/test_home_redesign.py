# -*- coding: utf-8 -*-
"""首页重做（D 版布局）的行为测试。"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from floatisle.ui.pages.home import AddTile, LaunchIcon
from floatisle.ui.widgets import Hoverable


class Probe(Hoverable):
    pass


class SharedControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_hoverable_activates_from_keyboard(self):
        p = Probe()
        hits = []
        p.clicked.connect(lambda: hits.append(1))
        QTest.keyClick(p, Qt.Key.Key_Return)
        QTest.keyClick(p, Qt.Key.Key_Space)
        self.assertEqual(hits, [1, 1])

    def test_launch_tile_size_is_configurable(self):
        icon = LaunchIcon({"name": "截图", "action": "snip"}, size=42, visual=38)
        tile = AddTile(size=42, visual=38)
        self.assertEqual(icon.size(), QtCore.QSize(42, 42))
        self.assertEqual(tile.size(), QtCore.QSize(42, 42))
        self.assertEqual(icon.visual, 38)
        self.assertEqual(tile.visual, 38)
