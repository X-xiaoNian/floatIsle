# -*- coding: utf-8 -*-
"""截图用的底层：整块抓屏、屏幕坐标换算、指针处窗口定位、把窗口提到前台。

为什么不用 QScreen.grabWindow：一次框选要覆盖所有显示器，用 glass.py 里已经验证过的
CreateDIBSection + BitBlt 直接按"虚拟桌面物理像素"抓一张，后续所有屏幕的覆盖层都从这一张
切片显示 —— 只有一份位图，不会按显示器重复分配。

内存：抓屏结果 = 宽 × 高 × 4 字节。1080p 约 8 MB，4K 约 33 MB；抓的瞬间 DIB 与 QImage
各存在一次（约 2 倍峰值，几十毫秒），之后就只剩 QImage 这一份。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes

from PySide6 import QtCore, QtGui

from ..ui.glass import grab_physical

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32")

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.GetSystemMetrics.restype = ctypes.c_int
_user32.GetForegroundWindow.restype = ctypes.c_void_p
_user32.GetForegroundWindow.argtypes = []
_user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
_user32.SetForegroundWindow.restype = ctypes.c_bool
_user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
_user32.BringWindowToTop.restype = ctypes.c_bool
_user32.SetFocus.argtypes = [ctypes.c_void_p]
_user32.SetFocus.restype = ctypes.c_void_p
_user32.IsWindow.argtypes = [ctypes.c_void_p]
_user32.IsWindow.restype = ctypes.c_bool
_user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
_user32.AttachThreadInput.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_bool]
_user32.AttachThreadInput.restype = ctypes.c_bool

# ---- 窗口定位（截图「点击选中窗口」用，见 window_at）----
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x20                # 穿透窗：不算「指针处的窗口」
DWMWA_CLOAKED = 14                      # UWP 挂起窗口（只剩壳，画面不可见）
DWMWA_EXTENDED_FRAME_BOUNDS = 9         # 可视边界（不含 Win10/11 隐形的拖拽边框）
_SHELL_CLASSES = {"Progman", "WorkerW"}  # 桌面：跳过，留给整屏兜底
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
_user32.GetCursorPos.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.IsIconic.argtypes = [ctypes.c_void_p]
_user32.IsIconic.restype = wintypes.BOOL
_user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
_user32.GetWindowLongPtrW.restype = ctypes.c_long
_user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
_user32.GetWindowRect.restype = wintypes.BOOL
_user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL
_kernel32.GetCurrentProcessId.restype = wintypes.DWORD
_dwm = ctypes.windll.dwmapi
_dwm.DwmGetWindowAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.c_void_p, wintypes.DWORD]
_dwm.DwmGetWindowAttribute.restype = ctypes.c_long


def virtual_desktop() -> QtCore.QRect:
    """整个虚拟桌面（物理像素，左上角可能为负）。"""
    return QtCore.QRect(
        _user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        _user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        max(1, _user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)),
        max(1, _user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)),
    )


def screen_source(screen: QtGui.QScreen, vd: QtCore.QRect) -> QtCore.QRect:
    """某块屏幕在整张桌面图里的物理像素切片。

    Qt6 在 Windows 上不缩放屏幕原点（见 glass.py 的注释）：
    物理 = 原点 + (逻辑 - 原点) * dpr。
    """
    sg = screen.geometry()
    dpr = float(screen.devicePixelRatio() or 1.0)
    return QtCore.QRect(
        round(sg.x() - vd.x()),
        round(sg.y() - vd.y()),
        max(1, round(sg.width() * dpr)),
        max(1, round(sg.height() * dpr)),
    )


def grab_desktop() -> tuple[QtCore.QRect, QtGui.QImage]:
    """抓整个虚拟桌面。失败抛 RuntimeError（调用方负责提示）。"""
    vd = virtual_desktop()
    img = grab_physical(vd.x(), vd.y(), vd.width(), vd.height())
    if img is None or img.isNull():
        raise RuntimeError("抓屏失败（可能是受保护内容或显示驱动不支持）")
    return vd, img


def foreground() -> int:
    return int(_user32.GetForegroundWindow() or 0)


def restore_foreground(hwnd: int):
    """把前台还给截图前的窗口（截图后用户多半要继续在原来的应用里输入）。"""
    if hwnd and _user32.IsWindow(hwnd):
        try:
            _user32.SetForegroundWindow(hwnd)
        except OSError:
            pass


def force_foreground(hwnd: int):
    """热键触发时本进程不是前台，直接 SetForegroundWindow 会被系统拒绝；
    临时 AttachThreadInput 到当前前台线程再抢，是唯一可靠的写法。"""
    cur = _kernel32.GetCurrentThreadId()
    fg = int(_user32.GetForegroundWindow() or 0)
    fg_tid = int(_user32.GetWindowThreadProcessId(fg, None)) if fg else 0
    attached = False
    if fg_tid and fg_tid != cur:
        attached = bool(_user32.AttachThreadInput(cur, fg_tid, True))
    try:
        _user32.BringWindowToTop(hwnd)
        _user32.SetForegroundWindow(hwnd)
        _user32.SetFocus(hwnd)
    finally:
        if attached:
            _user32.AttachThreadInput(cur, fg_tid, False)


# ---------------------------------------------------------------- 窗口定位

def cursor_physical() -> QtCore.QPoint:
    """指针位置（物理屏幕像素，与抓屏大图同一坐标系）。"""
    pt = wintypes.POINT()
    if _user32.GetCursorPos(ctypes.pointer(pt)):
        return QtCore.QPoint(pt.x, pt.y)
    return QtGui.QCursor.pos().toPoint()


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    _user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def _cloaked(hwnd: int) -> bool:
    """UWP 窗口是否被挂起（cloaked）：画面不可见，只剩一个壳窗口。"""
    val = wintypes.DWORD()
    if _dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED,
                                  ctypes.pointer(val), ctypes.sizeof(val)) != 0:
        return False
    return bool(val.value)


def window_frame(hwnd: int) -> QtCore.QRect | None:
    """窗口可视边界（物理像素）。优先 DWM，失败退 GetWindowRect（会大几像素）。"""
    r = wintypes.RECT()
    if _dwm.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS,
                                  ctypes.pointer(r), ctypes.sizeof(r)) == 0:
        rect = QtCore.QRect(r.left, r.top, r.right - r.left, r.bottom - r.top)
        if not rect.isEmpty():
            return rect
    if _user32.GetWindowRect(hwnd, ctypes.pointer(r)):
        rect = QtCore.QRect(r.left, r.top, r.right - r.left, r.bottom - r.top)
        if not rect.isEmpty():
            return rect
    return None


def window_at(pt: QtCore.QPoint) -> tuple[int, QtCore.QRect] | None:
    """指针处最上面的可见窗口：(hwnd, 物理像素矩形)；None = 在桌面上 / 无匹配。

    不能用 WindowFromPoint：它会命中我们自己的全屏覆盖层。改为按 Z 序自枚举
    （EnumWindows 最前即最顶层），跳过本进程全部窗口，从而「看穿」覆盖层、
    工具条和贴图；命中即提前结束枚举。穿透窗（WS_EX_TRANSPARENT）与挂起的
    UWP 壳不算命中，桌面（Progman/WorkerW）留给调用方做整屏兜底。
    """
    own = int(_kernel32.GetCurrentProcessId())
    found: list[tuple[int, QtCore.QRect]] = []

    def _scan(hwnd, _lparam):
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.pointer(pid))
        if pid.value == own:
            return True
        if not _user32.IsWindowVisible(hwnd) or _user32.IsIconic(hwnd):
            return True
        if _cloaked(hwnd):
            return True
        if int(_user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)) & WS_EX_TRANSPARENT:
            return True
        if _class_name(hwnd) in _SHELL_CLASSES:
            return True
        rect = window_frame(hwnd)
        if rect is not None and rect.contains(pt):
            found.append((int(hwnd), rect))
            return False
        return True

    _user32.EnumWindows(_WNDENUMPROC(_scan), 0)
    return found[0] if found else None
