# -*- coding: utf-8 -*-
"""截图用的底层：整块抓屏、屏幕坐标换算、把窗口提到前台。

为什么不用 QScreen.grabWindow：一次框选要覆盖所有显示器，用 glass.py 里已经验证过的
CreateDIBSection + BitBlt 直接按"虚拟桌面物理像素"抓一张，后续所有屏幕的覆盖层都从这一张
切片显示 —— 只有一份位图，不会按显示器重复分配。

内存：抓屏结果 = 宽 × 高 × 4 字节。1080p 约 8 MB，4K 约 33 MB；抓的瞬间 DIB 与 QImage
各存在一次（约 2 倍峰值，几十毫秒），之后就只剩 QImage 这一份。
"""
from __future__ import annotations

import ctypes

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
