# -*- coding: utf-8 -*-
"""首页重做（D 版布局）的行为测试。"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from floatisle.core.config import cfg
from floatisle.ui.pages.home import (DOCK_CELL, DOCK_GRID, AddTile, LauncherDock, LaunchIcon,
                                     dock_page_count, dock_page_of)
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


class DockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def rows(self, n):
        return [{"name": f"项{i}", "action": "snip"} for i in range(n)]

    def test_page_count_includes_add_tile(self):
        self.assertEqual(dock_page_count(0), 1)
        self.assertEqual(dock_page_count(8), 1)
        self.assertEqual(dock_page_count(9), 2)
        self.assertEqual(dock_page_count(18), 3)
        self.assertEqual(dock_page_of(8), 0)
        self.assertEqual(dock_page_of(9), 1)

    def test_empty_launcher_has_one_page_with_add_tile(self):
        dock = LauncherDock(object())
        dock.set_items([])
        self.assertEqual(dock.page_count(), 1)
        self.assertIsInstance(dock.cell_widget(0), AddTile)

    def test_add_tile_follows_last_item_onto_second_page(self):
        dock = LauncherDock(object())
        dock.set_items(self.rows(10))
        self.assertEqual(dock.page_count(), 2)
        self.assertIsInstance(dock.cell_widget(10), AddTile)
        self.assertEqual(len(dock.icons), 10)

    def test_page_switch_clamps_and_emits(self):
        dock = LauncherDock(object())
        dock.set_items(self.rows(10))
        got = []
        dock.page_changed.connect(got.append)
        dock.set_page(1, animate=False)
        dock.next_page()
        self.assertEqual(dock.page(), 1)
        self.assertEqual(got, [1])
        dock.prev_page()
        self.assertEqual(dock.page(), 0)

    def test_step_reports_whether_it_moved(self):
        dock = LauncherDock(object())
        dock.set_items(self.rows(10))
        self.assertTrue(dock.step(1))
        self.assertFalse(dock.step(1))
        self.assertTrue(dock.step(-1))

    def test_page_flip_respects_reduce_motion(self):
        cfg.set("island.living.life.reduce_motion", True, save=False)
        self.addCleanup(cfg.set, "island.living.life.reduce_motion", False, save=False)
        dock = LauncherDock(object())
        dock.set_items(self.rows(10))
        dock.set_page(1)
        self.assertFalse(dock._st.isActive())
        self.assertEqual(dock.inner.x(), -DOCK_GRID)

    def test_dock_geometry_matches_design(self):
        dock = LauncherDock(object())
        dock.set_items([])
        self.assertEqual(dock.width(), DOCK_GRID)
        self.assertEqual(DOCK_GRID, 3 * DOCK_CELL + 2 * 7)
