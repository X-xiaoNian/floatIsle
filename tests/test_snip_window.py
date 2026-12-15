# -*- coding: utf-8 -*-
"""截图「点击选中窗口」：capture.window_at 的窗口定位与覆盖层交互。

window_at 的过滤规则（Z 序、本进程、cloaked、最小化、穿透窗、桌面、DWM 边界回退）
不该依赖真实桌面状态：用假窗口表驱动 capture._user32 / capture._dwm 的各 API
（与 test_edge_strip patch 模块级 user32 同一手法）。覆盖层交互用 offscreen 真
Overlay + QTest 模拟点击与拖拽，会话层用最小替身。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from floatisle.snip import capture  # noqa: E402
from floatisle.snip import overlay as snip_overlay  # noqa: E402

QT = QtCore.Qt
OWN_PID = 4242


class FakeWin:
    """假窗口：hwnd + window_at 会查询的全部属性。"""

    def __init__(self, hwnd, rect, *, pid=OWN_PID + 1, visible=True, iconic=False,
                 cloaked=0, ex=0, cls="Notepad", dwm="unset"):
        self.hwnd = hwnd
        self.rect = rect              # GetWindowRect 回退；None = 调用失败
        self.pid = pid
        self.visible = visible
        self.iconic = iconic
        self.cloaked = cloaked        # DWMWA_CLOAKED 输出
        self.ex = ex                  # GWL_EXSTYLE
        self.cls = cls
        self.dwm = rect if dwm == "unset" else dwm   # DWM 边界；None = DWM 失败


def to_win_rect(qr: QtCore.QRect) -> wintypes.RECT:
    return wintypes.RECT(qr.x(), qr.y(), qr.x() + qr.width(), qr.y() + qr.height())


def fake_api(table: dict[int, FakeWin], zorder: list[int]):
    """按假窗口表替换 capture._user32 / capture._dwm 的被查询 API。"""

    def enum_windows(cb, _lparam):
        for hwnd in zorder:
            if not cb(hwnd, 0):
                break
        return 1

    def thread_pid(hwnd, out):
        out[0] = table[hwnd].pid
        return 100 + hwnd

    def visible(hwnd):
        return table[hwnd].visible

    def iconic(hwnd):
        return table[hwnd].iconic

    def long_ptr(hwnd, _idx):
        return table[hwnd].ex

    def class_name(hwnd, buf, _n):
        buf.value = table[hwnd].cls
        return len(buf.value)

    def get_window_rect(hwnd, out):
        w = table[hwnd]
        if w.rect is None:
            return 0
        out[0] = to_win_rect(w.rect)
        return 1

    def dwm_attr(hwnd, attr, out, _size):
        w = table[hwnd]
        if attr == capture.DWMWA_CLOAKED:
            out[0] = w.cloaked
            return 0
        if attr == capture.DWMWA_EXTENDED_FRAME_BOUNDS:
            if w.dwm is None:
                return 1  # HRESULT 失败 → 走 GetWindowRect 回退
            out[0] = to_win_rect(w.dwm)
            return 0
        return -2147467259  # E_FAIL

    return [
        patch.object(capture._user32, "EnumWindows", enum_windows),
        patch.object(capture._user32, "GetWindowThreadProcessId", thread_pid),
        patch.object(capture._user32, "IsWindowVisible", visible),
        patch.object(capture._user32, "IsIconic", iconic),
        patch.object(capture._user32, "GetWindowLongPtrW", long_ptr),
        patch.object(capture._user32, "GetClassNameW", class_name),
        patch.object(capture._user32, "GetWindowRect", get_window_rect),
        patch.object(capture._dwm, "DwmGetWindowAttribute", dwm_attr),
        patch.object(capture._kernel32, "GetCurrentProcessId", lambda: OWN_PID),
    ]


# ====================================================================== 窗口定位
class WindowAtTests(unittest.TestCase):

    def _hit(self, table, zorder, pt: QtCore.QPoint):
        for p in fake_api(table, zorder):
            p.start()
            self.addCleanup(p.stop)
        return capture.window_at(pt)

    def test_topmost_window_wins(self):
        table = {
            0x11: FakeWin(0x11, QtCore.QRect(0, 0, 400, 300)),
            0x22: FakeWin(0x22, QtCore.QRect(0, 0, 800, 600)),
        }
        hit = self._hit(table, [0x11, 0x22], QtCore.QPoint(100, 100))
        self.assertEqual(hit[0], 0x11)
        self.assertEqual(hit[1], QtCore.QRect(0, 0, 400, 300))

    def test_skips_own_process(self):
        table = {
            0x11: FakeWin(0x11, QtCore.QRect(0, 0, 800, 600), pid=OWN_PID),
            0x22: FakeWin(0x22, QtCore.QRect(100, 100, 200, 150)),
        }
        hit = self._hit(table, [0x11, 0x22], QtCore.QPoint(150, 150))
        self.assertEqual(hit[0], 0x22)

    def test_skips_cloaked(self):
        table = {
            0x11: FakeWin(0x11, QtCore.QRect(0, 0, 800, 600), cloaked=1),
            0x22: FakeWin(0x22, QtCore.QRect(100, 100, 200, 150)),
        }
        hit = self._hit(table, [0x11, 0x22], QtCore.QPoint(150, 150))
        self.assertEqual(hit[0], 0x22)

    def test_skips_hidden_and_minimized(self):
        table = {
            0x11: FakeWin(0x11, QtCore.QRect(0, 0, 800, 600), visible=False),
            0x22: FakeWin(0x22, QtCore.QRect(0, 0, 800, 600), iconic=True),
            0x33: FakeWin(0x33, QtCore.QRect(50, 50, 300, 200)),
        }
        hit = self._hit(table, [0x11, 0x22, 0x33], QtCore.QPoint(150, 150))
        self.assertEqual(hit[0], 0x33)

    def test_skips_clickthrough(self):
        table = {
            0x11: FakeWin(0x11, QtCore.QRect(0, 0, 800, 600), ex=capture.WS_EX_TRANSPARENT),
            0x22: FakeWin(0x22, QtCore.QRect(100, 100, 200, 150)),
        }
        hit = self._hit(table, [0x11, 0x22], QtCore.QPoint(150, 150))
        self.assertEqual(hit[0], 0x22)

    def test_desktop_returns_none(self):
        # 指针下只剩桌面（Progman / WorkerW）→ None，由覆盖层兜底成整屏选区
        table = {
            0x11: FakeWin(0x11, QtCore.QRect(0, 0, 1920, 1080), cls="Progman"),
            0x22: FakeWin(0x22, QtCore.QRect(0, 0, 1920, 1080), cls="WorkerW"),
        }
        self.assertIsNone(self._hit(table, [0x11, 0x22], QtCore.QPoint(500, 400)))

    def test_dwm_frame_bounds_preferred(self):
        # GetWindowRect 0..800 含 7px 隐形边框；DWM 边界是 7..793
        table = {0x11: FakeWin(0x11, QtCore.QRect(0, 0, 800, 600),
                               dwm=QtCore.QRect(7, 7, 786, 586))}
        # 点落在隐形边框里：DWM 边界不含它 → 不算命中
        self.assertIsNone(self._hit(table, [0x11], QtCore.QPoint(3, 300)))
        hit = self._hit(table, [0x11], QtCore.QPoint(785, 300))
        self.assertEqual(hit[1], QtCore.QRect(7, 7, 786, 586))

    def test_fallback_to_getwindowrect(self):
        table = {0x11: FakeWin(0x11, QtCore.QRect(0, 0, 800, 600), dwm=None)}
        hit = self._hit(table, [0x11], QtCore.QPoint(3, 300))
        self.assertEqual(hit[1], QtCore.QRect(0, 0, 800, 600))

    def test_no_window_contains_point(self):
        table = {0x11: FakeWin(0x11, QtCore.QRect(0, 0, 100, 100))}
        self.assertIsNone(self._hit(table, [0x11], QtCore.QPoint(500, 500)))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_real_api_smoke(self):
        # 真机冒烟：不预设桌面状态，只保证调用不打崩、结果自洽
        pt = capture.cursor_physical()
        hit = capture.window_at(pt)
        if hit is not None:
            hwnd, rect = hit
            self.assertIsInstance(hwnd, int)
            self.assertGreaterEqual(rect.width(), 1)
            self.assertGreaterEqual(rect.height(), 1)
            self.assertTrue(rect.contains(pt))


# ====================================================================== 覆盖层
class FakeSession:
    """Overlay 需要的最小会话替身（真 SnipSession 会抓屏）。"""

    def __init__(self, vd: QtCore.QRect):
        self.vd = vd
        self.desk = None
        self.tool = "select"
        self.items: list = []
        self.hover: QtCore.QRect | None = None
        self.active = None
        self.select_calls = 0

    def focus(self, ov):
        self.active = ov

    def new_selection(self):
        self.items.clear()

    def selection_changed(self):
        self.select_calls += 1

    def set_hover(self, hit):
        self.hover = hit[1] if hit else None


class OverlayInteractionTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.screen = QtGui.QGuiApplication.primaryScreen()
        cls.geo = cls.screen.geometry()

    def _overlay(self) -> tuple[snip_overlay.Overlay, FakeSession]:
        session = FakeSession(QtCore.QRect(self.geo))
        ov = snip_overlay.Overlay(session, self.screen)
        ov.show()
        self.addCleanup(ov.hide)
        return ov, session

    @staticmethod
    def _move(ov: snip_overlay.Overlay, pos: QtCore.QPointF):
        # QTest.mouseMove 走平台光标，offscreen 下不保证派发；直接喂 move 事件
        ev = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, pos, QT.MouseButton.NoButton,
                               QT.MouseButton.LeftButton, QT.KeyboardModifier.NoModifier)
        ov.mouseMoveEvent(ev)

    def test_click_selects_window_under_cursor(self):
        ov, session = self._overlay()
        want = QtCore.QRect(40, 30, 320, 240)
        pt = QtCore.QPoint(100, 80)
        with patch.object(capture, "window_at", return_value=(0x7, want)) as m:
            QTest.mouseClick(ov, QT.MouseButton.LeftButton, pos=pt)
        m.assert_called_once_with(ov.to_desk(QtCore.QPointF(pt)).toPoint())
        self.assertEqual(ov.sel, QtCore.QRectF(want))
        self.assertGreater(session.select_calls, 0)
        self.assertTrue(ov.sel_rect().contains(QtCore.QPointF(pt)))

    def test_click_on_desktop_selects_whole_screen(self):
        ov, _ = self._overlay()
        with patch.object(capture, "window_at", return_value=None):
            QTest.mouseClick(ov, QT.MouseButton.LeftButton, pos=QtCore.QPoint(120, 90))
        self.assertEqual(ov.sel, QtCore.QRectF(ov.rect()))
        self.assertFalse(ov.sel_rect().isEmpty())

    def test_drag_stays_free_selection(self):
        ov, session = self._overlay()
        with patch.object(capture, "window_at") as m:
            QTest.mousePress(ov, QT.MouseButton.LeftButton, pos=QtCore.QPoint(50, 60))
            self._move(ov, QtCore.QPointF(200, 160))
            QTest.mouseRelease(ov, QT.MouseButton.LeftButton, pos=QtCore.QPoint(200, 160))
        m.assert_not_called()          # 拖拽不查窗口，不受「点击选窗」影响
        self.assertEqual(ov.sel, QtCore.QRectF(50, 60, 150, 100))
        self.assertIsNone(session.hover)

    def test_hover_tracks_window_while_no_selection(self):
        ov, session = self._overlay()
        want = QtCore.QRect(10, 10, 100, 100)
        with patch.object(capture, "window_at", return_value=(0x9, want)) as m:
            self._move(ov, QtCore.QPointF(50, 50))
        m.assert_called_once()
        self.assertEqual(session.hover, want)
        # 出现选区后悬停不再跟踪，并清掉旧高亮
        ov.sel = QtCore.QRectF(20, 20, 200, 150)
        with patch.object(capture, "window_at") as m:
            self._move(ov, QtCore.QPointF(30, 30))
        m.assert_not_called()
        self.assertIsNone(session.hover)

    def test_press_clears_hover(self):
        ov, session = self._overlay()
        session.hover = QtCore.QRect(0, 0, 50, 50)
        QTest.mousePress(ov, QT.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
        self.assertIsNone(session.hover)

    def test_from_desk_rect_roundtrip(self):
        ov, _ = self._overlay()
        r = QtCore.QRect(ov.src.x() + 30, ov.src.y() + 20, 240, 120)
        lf = ov.from_desk_rect(r)
        self.assertEqual(ov.to_desk(lf.topLeft()), QtCore.QPointF(r.topLeft()))
        self.assertAlmostEqual(lf.width() * ov.dpr, float(r.width()))


# ====================================================================== 会话层
class SessionHoverTests(unittest.TestCase):
    """set_hover 的去重与置空（真 SnipSession 要抓屏，用骨架实例验证该方法）。"""

    def test_set_hover_dedupes_and_clears(self):
        s = snip_overlay.SnipSession.__new__(snip_overlay.SnipSession)
        s.hover = None
        s.overlays = []
        r = QtCore.QRect(1, 2, 3, 4)
        s.set_hover((9, r))
        self.assertEqual(s.hover, r)
        s.set_hover((8, QtCore.QRect(1, 2, 3, 4)))   # 同矩形：不去动任何屏
        self.assertEqual(s.hover, r)
        s.set_hover(None)
        self.assertIsNone(s.hover)


if __name__ == "__main__":
    unittest.main()
