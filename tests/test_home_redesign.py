# -*- coding: utf-8 -*-
"""首页重做（D 版布局）的行为测试。"""
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from floatisle.core.config import cfg
from floatisle.ui.pages.home import (DOCK_CELL, DOCK_GRID, AddTile, HomePage, LauncherDock,
                                     LaunchIcon, MediaCard, Progress, StatusBar, StatusToggle,
                                     dock_page_count, dock_page_of, fmt_clock, fmt_cpu,
                                     fmt_mem, fmt_net, fmt_weekday, scrub_seconds)
from floatisle.ui.theme import G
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


def solid(color):
    img = QtGui.QImage(8, 8, QtGui.QImage.Format.Format_ARGB32)
    img.fill(QtGui.QColor(color))
    return img


class MediaCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def card(self):
        c = MediaCard(object())
        self.addCleanup(c.deleteLater)
        self.addCleanup(c.album.fade_timer.stop)
        self.addCleanup(c.album.settle_timer.stop)
        self.addCleanup(c._tick.stop)
        return c

    def test_scrub_seconds_maps_and_clamps(self):
        self.assertEqual(scrub_seconds(25, 100, 200), 50.0)
        self.assertEqual(scrub_seconds(-5, 100, 200), 0.0)
        self.assertEqual(scrub_seconds(150, 100, 200), 200.0)
        self.assertEqual(scrub_seconds(50, 100, 0), 0.0)

    def test_progress_click_emits_seek(self):
        p = Progress()
        p.setFixedWidth(100)
        p.dur = 200.0
        got = []
        p.seek.connect(got.append)
        QTest.mouseClick(p, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(75, 10))
        self.assertEqual(got, [150.0])

    def test_progress_press_is_accepted(self):
        p = Progress()
        p.setFixedWidth(100)
        p.dur = 200.0
        e = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseButtonPress, QtCore.QPointF(10, 8),
                              Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier)
        p.mousePressEvent(e)
        self.assertTrue(e.isAccepted())

    def test_card_height_and_public_state(self):
        c = self.card()
        c.resize(200, 156)
        c.set_media({"has_session": True, "title": "晴天", "artist": "周杰伦",
                     "playing": True, "position": 10.0, "duration": 200.0})
        self.assertEqual(c.size(), QtCore.QSize(200, 156))
        self.assertEqual(c.play.glyph, G.PAUSE)
        self.assertTrue(c.prog.isEnabled())

    def test_cover_sets_accent_and_progress_color(self):
        c = self.card()
        got = []
        c.accent_changed.connect(got.append)
        c.set_cover(solid("#c03030"))
        self.assertTrue(c.accent.isValid())
        self.assertEqual(c.prog.accent, c.accent)
        self.assertEqual(len(got), 1)

    def test_cover_crossfades_and_reduced_motion_cuts(self):
        c = self.card()
        c.set_cover(solid("#204080"))
        self.assertIsNone(c.album.old_pm)
        c.set_cover(solid("#804020"))
        self.assertIsNotNone(c.album.old_pm)

        cfg.set("island.living.life.reduce_motion", True, save=False)
        self.addCleanup(cfg.set, "island.living.life.reduce_motion", False, save=False)
        c.set_cover(solid("#208040"))
        self.assertIsNone(c.album.old_pm)
        self.assertFalse(c.album.fade_timer.isActive())

    def test_play_pause_settle_is_reduced_motion_aware(self):
        c = self.card()
        c.set_media({"has_session": True, "title": "x", "playing": True, "duration": 1})
        c.set_media({"has_session": True, "title": "x", "playing": False, "duration": 1})
        cfg.set("island.living.life.reduce_motion", True, save=False)
        self.addCleanup(cfg.set, "island.living.life.reduce_motion", False, save=False)
        c.set_media({"has_session": True, "title": "x", "playing": True, "duration": 1})
        self.assertEqual(c.album.settle.x, 1.0)
        self.assertFalse(c.album.settle_timer.isActive())


def ts_of(y, m, d, hh, mm):
    return time.mktime((y, m, d, hh, mm, 0, 0, 0, -1))


class StatusBarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def bar(self):
        toggles = [StatusToggle("x", "保持展开"), StatusToggle("y", "可穿透"),
                   StatusToggle("z", "静音"), StatusToggle("w", "实时字幕")]
        b = StatusBar(toggles)
        self.addCleanup(b.stop)
        return b

    def test_formatters(self):
        ts = ts_of(2026, 12, 11, 9, 41)
        self.assertEqual(fmt_clock(ts), "09:41")
        self.assertEqual(fmt_weekday(ts), "周五")
        self.assertEqual(fmt_net(1536, 512), "↑1.5K/s ↓512B/s")
        self.assertEqual(fmt_cpu(12.6), "CPU 13%")
        self.assertEqual(fmt_mem(47.2), "内存 47%")

    def test_perf_placeholders_before_first_sample(self):
        b = self.bar()
        self.assertEqual(b.cpu_text(), "CPU --")
        self.assertEqual(b.mem_text(), "内存 --")
        self.assertEqual(b.net_text(), "↑-- ↓--")

    def test_perf_values_update_readouts(self):
        b = self.bar()
        b.set_perf({"cpu": 12.6, "mem_pct": 47.2, "net_up": 2048, "net_down": 1024})
        self.assertEqual(b.cpu_text(), "CPU 13%")
        self.assertEqual(b.mem_text(), "内存 47%")
        self.assertEqual(b.net_text(), "↑2.0K/s ↓1.0K/s")

    def test_clock_and_timer(self):
        b = self.bar()
        b.set_time(ts_of(2026, 12, 11, 9, 41))
        self.assertEqual(b.clock_text(), "09:41 周五")
        b.start()
        self.assertTrue(b._clock.isActive())
        b.stop()
        self.assertFalse(b._clock.isActive())

    def test_toggle_state_and_tooltip(self):
        t = StatusToggle("x", "保持展开")
        hits = []
        t.clicked.connect(lambda: hits.append(1))
        QTest.keyClick(t, Qt.Key.Key_Space)
        t.set_on(True, "p", "常驻展开")
        self.assertEqual(hits, [1])
        self.assertTrue(t.on)
        self.assertEqual(t.toolTip(), "常驻展开")

    def test_accent_propagates_to_toggles(self):
        b = self.bar()
        c = QtGui.QColor("#ff5500")
        b.set_accent(c)
        self.assertEqual(b.accent, c)
        self.assertTrue(all(t.accent == c for t in b.toggles))


class _Sig:
    def __init__(self):
        self._cbs = []

    def connect(self, cb):
        self._cbs.append(cb)

    def emit(self, *a):
        for cb in list(self._cbs):
            cb(*a)


class _AnyObj:
    _SIGNALS = {"running_changed", "updated", "changed"}

    def __getattr__(self, name):
        v = _Sig() if name in self._SIGNALS else _AnyObj()
        object.__setattr__(self, name, v)
        return v

    def __call__(self, *a, **k):
        return ""


class HomePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def page(self, rows=None):
        cfg.set("launcher", rows or [], save=False)
        p = HomePage(_AnyObj())
        p.resize(616, 240)
        self.addCleanup(p.deleteLater)
        return p

    def test_layout_matches_design(self):
        p = self.page()
        self.assertEqual(p.media.size(), QtCore.QSize(200, 156))
        self.assertEqual(p.dock.width(), 140)
        self.assertEqual(p.status.height(), 44)
        self.assertIsNotNone(p.pet)

    def test_launcher_rows_build_dock_pages(self):
        rows = [{"name": f"项{i}", "action": "snip"} for i in range(10)]
        p = self.page(rows)
        self.assertEqual(len(p.dock.icons), 10)
        self.assertEqual(p.dock.page_count(), 2)

    def test_mute_sync(self):
        p = self.page()
        p.set_muted(True)
        self.assertTrue(p.a_mute.on)
        self.assertEqual(p.a_mute.glyph, G.MUTE)
        p.set_muted(False)
        self.assertFalse(p.a_mute.on)

    def test_live_state_sync(self):
        ctx = _AnyObj()
        p = HomePage(ctx)
        self.addCleanup(p.deleteLater)
        ctx.live.running_changed.emit(True)
        self.assertTrue(p.a_live.on)
        self.assertEqual(p.a_live.toolTip(), "聆听中")

    def test_perf_and_cover_feed_status_bar(self):
        p = self.page()
        p.ctx.perf.updated.emit({"cpu": 12.6, "mem_pct": 47.2,
                                 "net_up": 2048, "net_down": 1024})
        self.assertEqual(p.status.cpu_text(), "CPU 13%")
        img = QtGui.QImage(8, 8, QtGui.QImage.Format.Format_ARGB32)
        img.fill(QtGui.QColor("#c03030"))
        p.media.set_cover(img)
        self.assertTrue(p.status.accent.isValid())
        self.assertTrue(all(t.accent == p.status.accent for t in p.status.toggles))

    def test_show_hide_controls_clock(self):
        p = self.page()
        p.on_show()
        self.assertTrue(p.status._clock.isActive())
        p.on_hide()
        self.assertFalse(p.status._clock.isActive())

    def test_perf_sampling_follows_visibility(self):
        ctx = _AnyObj()
        calls = []
        ctx.perf.start = lambda: calls.append("start")
        ctx.perf.stop = lambda: calls.append("stop")
        p = HomePage(ctx)
        self.addCleanup(p.deleteLater)
        self.assertEqual(calls, [])
        p.on_show()
        p.on_hide()
        self.assertEqual(calls, ["start", "stop"])

    def test_rename_opens_editor_inside_dock(self):
        p = self.page([{"name": "截图", "action": "snip"}])
        p.rename_row(0)
        self.assertIsNotNone(p.rename_edit)
        self.assertIs(p.rename_edit.parent(), p.dock)
        QTest.keyClick(p.rename_edit, Qt.Key.Key_Escape)
        self.assertIsNone(p.rename_edit)
