# -*- coding: utf-8 -*-
"""系统服务：无线电（Wi-Fi / 蓝牙）、窗口列表与激活、性能监控（CPU/内存/GPU/网络/磁盘）。"""
from __future__ import annotations

import asyncio
import ctypes
import os
import re
import threading
import time
import traceback
from collections import deque
from ctypes import wintypes as W

from PySide6 import QtCore, QtGui

from floatisle.core.bg import launch, run_hidden, ui


def _decode(data: bytes) -> str:
    """netsh 等命令输出：先试 UTF-8，再按 OEM 代码页（中文系统为 cp936）。"""
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    for enc in (f"cp{ctypes.windll.kernel32.GetOEMCP()}", "mbcs", "gbk"):
        try:
            return data.decode(enc)
        except Exception:  # noqa: BLE001
            continue
    return data.decode("utf-8", "replace")


# ======================================================================
# 无线电
# ======================================================================
try:
    from winrt.windows.devices.radios import Radio as _Radio, RadioAccessStatus as _RAS, \
        RadioKind as _RK, RadioState as _RS
except Exception:  # noqa: BLE001
    traceback.print_exc()
    _Radio = None
try:
    from winrt.windows.devices.bluetooth import BluetoothAdapter as _BtAdapter
except Exception:  # noqa: BLE001
    _BtAdapter = None


class RadioService(QtCore.QObject):
    """changed(dict): {wifi_on, wifi_ssid, wifi_signal(int % 或 None), bt_on,
    wifi_available, bt_available}"""

    changed = QtCore.Signal(dict)
    # 只读开关状态（Radio API，开销很小）；控制页打开时会立即刷新一次
    POLL_S = 30.0

    def __init__(self, parent=None):
        super().__init__(parent)
        ui(lambda: None)
        self.state: dict = {"wifi_on": False, "wifi_ssid": "", "wifi_signal": None,
                            "bt_on": False, "wifi_available": False, "bt_available": False}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake: asyncio.Event | None = None
        self._access = None
        self._last_emit = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="floatisle-radio", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self.refresh()
        if self._thread:
            self._thread.join(timeout=2)
        self._thread = None

    def refresh(self):
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None:
            try:
                loop.call_soon_threadsafe(wake.set)
            except RuntimeError:
                pass

    def _run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._main())
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        finally:
            self._loop = None
            loop.close()

    async def _main(self):
        self._wake = asyncio.Event()
        while not self._stop.is_set():
            try:
                await self._poll()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            try:
                await asyncio.wait_for(self._wake.wait(), self.POLL_S)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def _radios(self):
        if _Radio is None:
            return []
        if self._access is None:
            try:
                self._access = await _Radio.request_access_async()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                self._access = _RAS.UNSPECIFIED
        radios = list(await _Radio.get_radios_async() or [])
        # 部分电脑上 Radio.GetRadiosAsync 不返回蓝牙（驱动 / 权限原因），改从默认蓝牙适配器取
        if _BtAdapter is not None and not any(int(r.kind) == int(_RK.BLUETOOTH) for r in radios):
            try:
                ad = await _BtAdapter.get_default_async()
                r = await ad.get_radio_async() if ad is not None else None
                if r is not None:
                    radios.append(r)
            except Exception:  # noqa: BLE001
                pass
        return radios

    async def _poll(self):
        st = dict(self.state)
        st.update(wifi_on=False, bt_on=False, wifi_available=False, bt_available=False)
        try:
            for r in await self._radios():
                kind = int(r.kind)
                on = int(r.state) == int(_RS.ON)
                if kind == int(_RK.WI_FI):
                    st["wifi_available"] = True
                    st["wifi_on"] = st["wifi_on"] or on
                elif kind == int(_RK.BLUETOOTH):
                    st["bt_available"] = True
                    st["bt_on"] = st["bt_on"] or on
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        # 不再调用 netsh wlan 读取 Wi-Fi 名称：Windows 11 24H2 起它算作「访问位置」，
        # 每次轮询任务栏都会闪位置图标。
        self.state = st
        if st != self._last_emit:
            self._last_emit = dict(st)
            self.changed.emit(dict(st))

    def _set(self, kind: int, on: bool):
        loop = self._loop
        if loop is None:
            return

        async def go():
            try:
                for r in await self._radios():
                    if int(r.kind) == kind:
                        await r.set_state_async(_RS.ON if on else _RS.OFF)
                await asyncio.sleep(0.5)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            if self._wake:
                self._wake.set()
        try:
            asyncio.run_coroutine_threadsafe(go(), loop)
        except RuntimeError:
            pass

    def set_wifi(self, on: bool):
        if _Radio is not None:
            self._set(int(_RK.WI_FI), bool(on))

    def set_bluetooth(self, on: bool):
        if _Radio is not None:
            self._set(int(_RK.BLUETOOTH), bool(on))


# ======================================================================
# 窗口
# ======================================================================
_u32 = ctypes.WinDLL("user32")
_k32 = ctypes.windll.kernel32
_dwm = ctypes.windll.dwmapi
_shell32 = ctypes.windll.shell32

GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_VISIBLE = 0x10000000
WS_MAXIMIZE, WS_CAPTION = 0x01000000, 0x00C00000
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x80, 0x40000, 0x08000000
GW_OWNER = 4
DWMWA_CLOAKED = 14
WM_GETICON, WM_CLOSE = 0x007F, 0x0010
ICON_SMALL, ICON_BIG, ICON_SMALL2 = 0, 1, 2
GCLP_HICON, GCLP_HICONSM = -14, -34
SMTO_ABORTIFHUNG = 0x0002
SW_RESTORE, SW_SHOW = 9, 5
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
# Electron 托盘：主进程把图标挂在 Electron_NotifyIconHostWindow 上，真正的点击回调
# 是 WM_APP+1，wParam = 图标 id，lParam = 鼠标消息。实测 DeepSeek Harness 的 id 是 3。
WM_APP = 0x8000
WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0201, 0x0202
NOTIFY_HOST_CLASS = "Electron_NotifyIconHostWindow"
VK_MENU, KEYEVENTF_KEYUP = 0x12, 0x0002
_VK = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}


def send_hotkey(spec: str) -> bool:
    """模拟按下组合键，如 "Ctrl+Alt+W"。"""
    keys = []
    for part in (spec or "").split("+"):
        k = part.strip().lower()
        if k in _VK:
            keys.append(_VK[k])
        elif len(k) == 1 and k.isalnum():
            keys.append(ord(k.upper()))
        elif k.startswith("f") and k[1:].isdigit():
            keys.append(0x70 + int(k[1:]) - 1)
    if not keys:
        return False
    try:
        for vk in keys:
            _u32.keybd_event(vk, 0, 0, 0)
        for vk in reversed(keys):
            _u32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        return True
    except Exception:  # noqa: BLE001
        return False
MONITOR_DEFAULTTONEAREST = 2

_WNDENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
_u32.EnumWindows.argtypes = [_WNDENUMPROC, W.LPARAM]
_u32.EnumChildWindows.argtypes = [W.HWND, _WNDENUMPROC, W.LPARAM]
_u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
_u32.GetWindowLongPtrW.argtypes = [W.HWND, ctypes.c_int]
_u32.GetClassLongPtrW.restype = ctypes.c_size_t
_u32.GetClassLongPtrW.argtypes = [W.HWND, ctypes.c_int]
_u32.GetWindow.restype = W.HWND
_u32.GetWindow.argtypes = [W.HWND, W.UINT]
_u32.GetWindowTextLengthW.argtypes = [W.HWND]
_u32.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
_u32.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
_u32.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
_u32.GetWindowThreadProcessId.restype = W.DWORD
_u32.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT,
                                     ctypes.POINTER(ctypes.c_size_t)]
_u32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
_u32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
_u32.SendMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
_u32.SendMessageW.restype = ctypes.c_ssize_t
_u32.IsWindowVisible.argtypes = [W.HWND]
_u32.IsWindow.argtypes = [W.HWND]
_u32.IsIconic.argtypes = [W.HWND]
_u32.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
_u32.SetForegroundWindow.argtypes = [W.HWND]
_u32.BringWindowToTop.argtypes = [W.HWND]
_u32.GetForegroundWindow.restype = W.HWND
# 前台切换事件钩子：EVENT_SYSTEM_FOREGROUND 回到安装线程的消息循环，比轮询及时
_u32.SetWinEventHook.argtypes = [W.DWORD, W.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                 W.DWORD, W.DWORD, W.DWORD]
_u32.SetWinEventHook.restype = W.HANDLE
_u32.UnhookWinEvent.argtypes = [W.HANDLE]
_u32.UnhookWinEvent.restype = W.BOOL
_u32.AttachThreadInput.argtypes = [W.DWORD, W.DWORD, W.BOOL]
_u32.GetWindowRect.argtypes = [W.HWND, ctypes.POINTER(W.RECT)]
_u32.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
_u32.MonitorFromWindow.restype = W.HMONITOR
_u32.GetShellWindow.restype = W.HWND
_u32.GetAncestor.argtypes = [W.HWND, W.UINT]
_u32.GetAncestor.restype = W.HWND
_u32.keybd_event.argtypes = [W.BYTE, W.BYTE, W.DWORD, ctypes.c_size_t]
_u32.DestroyIcon.argtypes = [W.HICON]
_dwm.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD]
_k32.OpenProcess.restype = W.HANDLE
_k32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
_k32.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
_k32.CloseHandle.argtypes = [W.HANDLE]
_shell32.ExtractIconExW.argtypes = [W.LPCWSTR, ctypes.c_int, ctypes.POINTER(W.HICON),
                                    ctypes.POINTER(W.HICON), W.UINT]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]


_u32.GetMonitorInfoW.argtypes = [W.HMONITOR, ctypes.POINTER(_MONITORINFO)]

_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}

# ---- 前台分类白名单（Living Island 的「形态记忆」用）----
# 只认 exe 名（小写）。认不出的一律归 other：猜错会让岛在无关程序上变形，
# 比什么都不做更打扰。新增条目照现有分组加，别写通配符。
FG_IDE = {
    # 编辑器 / IDE
    "code.exe", "code - insiders.exe", "cursor.exe", "windsurf.exe", "trae.exe", "zed.exe",
    "devenv.exe", "sublime_text.exe", "notepad++.exe", "gvim.exe",
    "idea64.exe", "pycharm64.exe", "goland64.exe", "webstorm64.exe", "clion64.exe",
    "rider64.exe", "rustrover64.exe", "phpstorm64.exe", "datagrip64.exe", "studio64.exe",
    # 终端
    "windowsterminal.exe", "wt.exe", "openconsole.exe", "conhost.exe",
    "powershell.exe", "pwsh.exe", "cmd.exe", "wsl.exe",
    "wezterm-gui.exe", "alacritty.exe", "mintty.exe", "tabby.exe", "hyper.exe",
}
FG_MEDIA = {
    "cloudmusic.exe", "qqmusic.exe", "spotify.exe", "foobar2000.exe", "aimp.exe",
    "music.ui.exe", "zunemusic.exe",
    "potplayer.exe", "potplayermini.exe", "potplayermini64.exe",
    "vlc.exe", "mpc-hc.exe", "mpc-hc64.exe", "mpc-be.exe", "mpc-be64.exe",
    "mpv.exe", "mpvnet.exe",
}
FG_CHAT = {
    "weixin.exe", "wechat.exe", "wechatappex.exe", "qq.exe", "qqnt.exe", "tim.exe",
    "telegram.exe", "discord.exe", "slack.exe", "feishu.exe", "lark.exe",
    "dingtalk.exe", "wework.exe", "ms-teams.exe", "teams.exe", "whatsapp.exe",
}
FG_BROWSER = {
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "vivaldi.exe",
    "opera.exe", "opera_gx.exe", "arc.exe", "waterfox.exe", "librewolf.exe",
    "zen.exe", "floorp.exe", "360chrome.exe", "360chromex.exe", "360se.exe",
    "qqbrowser.exe", "sogouexplorer.exe", "quark.exe", "centbrowser.exe",
    "yandex.exe",
}
FG_POLL_MS = 800        # 前台分类轮询间隔（规范要求 ≥800ms）


def _title(hwnd) -> str:
    n = _u32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    _u32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _u32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid(hwnd) -> int:
    pid = W.DWORD()
    _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _exe_path(pid: int) -> str:
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = W.DWORD(1024)
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
        return ""
    finally:
        _k32.CloseHandle(h)


def _cloaked(hwnd) -> bool:
    v = W.DWORD()
    if _dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v)) == 0:
        return v.value != 0
    return False


def _hicon_to_image(hicon) -> QtGui.QImage | None:
    if not hicon:
        return None
    try:
        img = QtGui.QImage.fromHICON(int(hicon))
        return None if img.isNull() else img
    except Exception:  # noqa: BLE001
        return None


class WindowService(QtCore.QObject):
    notice = QtCore.Signal(str)
    """Alt-Tab 风格窗口列表、激活、关闭、全屏检测。全部是同步的快速 Win32 调用（主线程可用）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._own_pid = os.getpid()
        self._icons: dict[int, QtGui.QImage | None] = {}
        self._exe_icons: dict[str, QtGui.QImage | None] = {}
        self._exe_cache: dict[int, str] = {}

    def start(self):
        pass

    def stop(self):
        pass

    # ---------------- 列表 ----------------
    def _is_alt_tab(self, hwnd) -> bool:
        if not _u32.IsWindowVisible(hwnd):
            return False
        ex = _u32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TOOLWINDOW and not ex & WS_EX_APPWINDOW:
            return False
        if ex & WS_EX_NOACTIVATE and not ex & WS_EX_APPWINDOW:
            return False
        if _u32.GetWindow(hwnd, GW_OWNER) and not ex & WS_EX_APPWINDOW:
            return False
        if _cloaked(hwnd):
            return False
        return True

    def _real_pid(self, hwnd, pid: int, exe: str) -> int:
        """UWP 窗口属于 ApplicationFrameHost.exe，找其子 CoreWindow 的真实进程。"""
        if exe.lower() != "applicationframehost.exe":
            return pid
        found = []

        def cb(h, lp):
            p = _pid(h)
            if p != pid:
                found.append(p)
                return False
            return True
        _u32.EnumChildWindows(hwnd, _WNDENUMPROC(cb), 0)
        return found[0] if found else pid

    def _exe_for(self, pid: int) -> str:
        p = self._exe_cache.get(pid)
        if p is None:
            p = _exe_path(pid)
            if len(self._exe_cache) > 512:
                self._exe_cache.clear()
            self._exe_cache[pid] = p
        return p

    def list_windows(self) -> list[dict]:
        hwnds: list[int] = []

        def cb(h, lp):
            hwnds.append(h)
            return True
        try:
            _u32.EnumWindows(_WNDENUMPROC(cb), 0)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return []
        fg = _u32.GetForegroundWindow() or 0
        fg_root = _u32.GetAncestor(fg, 3) if fg else 0   # GA_ROOTOWNER
        out = []
        alive = set()
        for h in hwnds:
            try:
                if not self._is_alt_tab(h):
                    continue
                title = _title(h)
                if not title.strip():
                    continue
                pid = _pid(h)
                if pid == self._own_pid:
                    continue
                path = self._exe_for(pid)
                exe = os.path.basename(path)
                rpid = self._real_pid(h, pid, exe)
                if rpid != pid:
                    pid = rpid
                    path = self._exe_for(pid) or path
                    exe = os.path.basename(path)
                alive.add(h)
                out.append({"hwnd": int(h), "title": title, "exe": exe, "pid": pid,
                            "icon": self._icon(h, path),
                            "active": h == fg or h == fg_root})
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        for h in list(self._icons):
            if h not in alive:
                del self._icons[h]
        return out

    def _icon(self, hwnd, path: str):
        if hwnd in self._icons and self._icons[hwnd] is not None:
            return self._icons[hwnd]
        img = None
        for wp in (ICON_BIG, ICON_SMALL2, ICON_SMALL):
            res = ctypes.c_size_t(0)
            if _u32.SendMessageTimeoutW(hwnd, WM_GETICON, wp, 0, SMTO_ABORTIFHUNG, 50,
                                        ctypes.byref(res)) and res.value:
                img = _hicon_to_image(res.value)
                if img is not None:
                    break
        if img is None:
            for idx in (GCLP_HICON, GCLP_HICONSM):
                hi = _u32.GetClassLongPtrW(hwnd, idx)
                if hi:
                    img = _hicon_to_image(hi)
                    if img is not None:
                        break
        if img is None and path:
            img = self._exe_icon(path)
        self._icons[hwnd] = img
        return img

    def _exe_icon(self, path: str):
        key = path.lower()
        if key in self._exe_icons:
            return self._exe_icons[key]
        img = None
        large, small = W.HICON(), W.HICON()
        try:
            if _shell32.ExtractIconExW(path, 0, ctypes.byref(large), ctypes.byref(small), 1) > 0:
                img = _hicon_to_image(large.value) or _hicon_to_image(small.value)
        except Exception:  # noqa: BLE001
            pass
        finally:
            for h in (large, small):
                if h.value:
                    _u32.DestroyIcon(h)
        self._exe_icons[key] = img
        return img

    # ---------------- 操作 ----------------
    def activate(self, hwnd: int) -> bool:
        try:
            hwnd = int(hwnd)
            if not _u32.IsWindow(hwnd):
                return False
            if _u32.IsIconic(hwnd):
                _u32.ShowWindow(hwnd, SW_RESTORE)
            # 不再模拟按 Alt（会让 QQ / 微信 进入菜单模式）。用户刚点击过灵动岛，本进程通常
            # 有权设置前台窗口；不行时再临时挂接前台线程的输入队列。
            ok = bool(_u32.SetForegroundWindow(hwnd))
            if not ok or _u32.GetForegroundWindow() != hwnd:
                fg = _u32.GetForegroundWindow()
                cur_tid = _k32.GetCurrentThreadId()
                fg_tid = _u32.GetWindowThreadProcessId(fg, None) if fg else 0
                tgt_tid = _u32.GetWindowThreadProcessId(hwnd, None)
                attached = []
                for t in {fg_tid, tgt_tid}:
                    if t and t != cur_tid and _u32.AttachThreadInput(cur_tid, t, True):
                        attached.append(t)
                try:
                    _u32.BringWindowToTop(hwnd)
                    ok = bool(_u32.SetForegroundWindow(hwnd))
                finally:
                    for t in attached:
                        _u32.AttachThreadInput(cur_tid, t, False)
            _u32.BringWindowToTop(hwnd)
            return ok or _u32.GetForegroundWindow() == hwnd
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return False

    def find_app_window(self, exe: str) -> int | None:
        """找到某个进程（按 exe 文件名）的顶层窗口，按 Z 序返回最上面的那个。"""
        exe = os.path.basename(exe or "").lower()
        if not exe:
            return None
        hwnds: list[int] = []

        def cb(h, lp):
            hwnds.append(h)
            return True
        try:
            _u32.EnumWindows(_WNDENUMPROC(cb), 0)
        except Exception:  # noqa: BLE001
            return None
        for h in hwnds:
            try:
                if not self._is_alt_tab(h) or not _title(h).strip():
                    continue
                pid = _pid(h)
                path = self._exe_for(pid)
                name = os.path.basename(path)
                rpid = self._real_pid(h, pid, name)
                if rpid != pid:
                    name = os.path.basename(self._exe_for(rpid) or path)
                if name.lower() == exe:
                    return int(h)
            except Exception:  # noqa: BLE001
                continue
        return None

    def find_main_window(self, exe: str, titles: list[str] | None = None) -> int | None:
        """找某个进程的主窗口，**包括被藏进托盘的**。

        与 `find_app_window` 的区别：那个走 `_is_alt_tab`，应用一旦把窗口藏起来就
        返回 None；这里放宽到不可见窗口，只按「无 owner + 有标题 + 够大 + exe 对得上」
        判断，用来把托盘里的应用重新叫出来。
        `titles` 给了就只认标题完全等于其中之一的窗口，否则任取面积最大的那个。
        """
        exe = os.path.basename(exe or "").lower()
        if not exe:
            return None
        want = [t.lower() for t in titles or []]
        hwnds: list[int] = []

        def cb(h, lp):
            hwnds.append(h)
            return True
        try:
            _u32.EnumWindows(_WNDENUMPROC(cb), 0)
        except Exception:  # noqa: BLE001
            return None
        best = None
        for h in hwnds:
            try:
                if _u32.GetWindow(h, GW_OWNER):       # 有 owner 的是子面板，不是主窗口
                    continue
                title = _title(h).strip()
                if not title:
                    continue
                if want and title.lower() not in want:
                    continue
                name = os.path.basename(self._exe_for(_pid(h))).lower()
                if name != exe:
                    continue
                r = W.RECT()
                _u32.GetWindowRect(h, ctypes.byref(r))
                area = (r.right - r.left) * (r.bottom - r.top)
                if area < 200 * 200:
                    continue
                if best is None or area > best[1]:
                    best = (int(h), area)
            except Exception:  # noqa: BLE001
                continue
        return best[0] if best else None

    def find_hidden_main_window(self, exe: str, titles: list[str]) -> int | None:
        """托盘里的应用：主窗口只是被隐藏了。按标题在该进程的顶层窗口里找（包括不可见的）。

        找到的 hwnd 只能用来判断「进程还在、面板还在」，**不要拿去 ShowWindow** ——
        QQ 是 Chromium 外壳，强显之后面板会失去鼠标响应。唤出一律走 `summon()`。
        """
        exe = os.path.basename(exe or "").lower()
        want = [t.lower() for t in titles or []]
        if not exe or not want:
            return None
        hwnds: list[int] = []

        def cb(h, lp):
            hwnds.append(h)
            return True
        try:
            _u32.EnumWindows(_WNDENUMPROC(cb), 0)
        except Exception:  # noqa: BLE001
            return None
        best = None
        for h in hwnds:
            try:
                if _u32.GetWindow(h, 4):              # 有 owner 的不是主窗口
                    continue
                title = _title(h).strip().lower()
                if title not in want:
                    continue
                name = os.path.basename(self._exe_for(_pid(h))).lower()
                if name != exe:
                    continue
                r = W.RECT()
                _u32.GetWindowRect(h, ctypes.byref(r))
                area = (r.right - r.left) * (r.bottom - r.top)
                if area < 200 * 200:
                    continue
                if best is None or area > best[1]:
                    best = (int(h), area)
            except Exception:  # noqa: BLE001
                continue
        return best[0] if best else None

    def _process_running(self, exe: str) -> bool:
        import psutil
        exe = exe.lower()
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() == exe:
                return True
        return False

    def _await_window(self, exe: str, hk: str = "", tries: int = 8):
        """热键发出去以后窗口是慢慢显形的：每 200 ms 再看一眼，最多约 1.6 秒。

        只等应用自己把窗口显示出来，不碰 SW_SHOW：QQ 这类 Chromium 应用被强行
        ShowWindow 后，它内部仍以为面板在托盘里，画得出像素但不吃鼠标输入。
        """
        h = self.find_app_window(exe)
        if h and self.activate(h):
            return
        if tries > 0:
            QtCore.QTimer.singleShot(200, lambda: self._await_window(exe, hk, tries - 1))
            return
        if hk:
            self.notice.emit(f"没能唤出 {exe}：请确认它的「显示窗口」快捷键是 {hk}")
        else:
            self.notice.emit(f"没能唤出 {exe} 的窗口")

    def show_hidden(self, hwnd: int) -> bool:
        """把隐藏窗口强行显形，并切到前台。

        **尽量不要用。** `ShowWindow(SW_SHOW)` 只改 Win32 的 `WS_VISIBLE`，应用自己
        还以为窗口是隐藏的：QQ / 微信这类 Chromium 外壳被强显后面板画得出来却不响应
        鼠标，Electron 应用（DeepSeek Harness、VS Code 等）实测更糟 —— 合成器直接
        停摆，输出恒定在旧帧、hover / click / wheel 全丢。它们分别走 `summon()`（热键）
        与 `show_from_tray()`（托盘回调）。

        留着它只为了少数「确实是纯 Win32、自己不管理可见状态」的程序。
        """
        try:
            _u32.ShowWindow(hwnd, SW_SHOW)
            if _u32.IsIconic(hwnd):
                _u32.ShowWindow(hwnd, SW_RESTORE)
            return self.activate(hwnd)
        except Exception:  # noqa: BLE001
            return False

    def _notify_hosts(self, exe: str) -> list[int]:
        """Electron 应用的托盘宿主窗口（类名 `Electron_NotifyIconHostWindow`）。

        每个进程一个，尺寸 0×0、永远不可见；它只是 Electron 接收托盘消息的窗口，
        真正的图标画在 explorer 那边，所以**不能**从它身上截图或取位置。
        """
        exe = os.path.basename(exe or "").lower()
        if not exe:
            return []
        out: list[int] = []

        def cb(h, lp):
            try:
                if _class(h) == NOTIFY_HOST_CLASS:
                    if os.path.basename(self._exe_for(_pid(h))).lower() == exe:
                        out.append(int(h))
            except Exception:  # noqa: BLE001
                pass
            return True
        try:
            _u32.EnumWindows(_WNDENUMPROC(cb), 0)
        except Exception:  # noqa: BLE001
            return []
        return out

    def show_from_tray(self, exe: str, main: int | None = None) -> bool:
        """让被藏进托盘的 Electron 应用**自己**把窗口显示出来（推荐做法）。

        原理：Electron 主进程用 `Tray` 建图标，点击事件由 `Electron_NotifyIconHostWindow`
        收到 `WM_APP+1`（wParam = 图标 id，lParam = 鼠标消息）后回调，应用在回调里
        调 `window.show() + window.focus()`。这里就是替用户点那一下。

        为什么必须走这条路：`ShowWindow(SW_SHOW)` 只把 Win32 的 `WS_VISIBLE` 位补回去，
        Electron/Chromium 侧仍认为窗口是隐藏的，合成器于是停摆 —— 画面停在旧帧、光标
        划过不重绘、点击与滚轮全部丢弃（实测 DeepSeek Harness：`PrintWindow` 拿到的
        每一帧像素差恒为 0，hover / click / wheel 全无效）。走托盘回调则由应用自己
        走完整的显形流程，实测 hover 重绘 18 731 px、点击重绘 18 741 px、滚轮 267 934 px。

        图标 id 无法从外部查到，按 0..15 试：id 不对时 Electron 直接忽略，无副作用。
        每次发完要**等一会儿**再回读——`show()` 由主进程转到窗口那边执行，不是同步完成；
        实测约 100~300 ms 才变可见，所以每个 id 之后小等一次，全部试完再补一次长等。
        """
        main = main if main is not None else self.find_main_window(exe)
        try:
            if main and _u32.IsWindowVisible(main):
                return self.activate(main)
        except Exception:  # noqa: BLE001
            pass

        def shown() -> bool:
            nonlocal main
            if main is None:
                main = self.find_main_window(exe)
            return bool(main) and bool(_u32.IsWindowVisible(main))

        for host in self._notify_hosts(exe):
            for icon_id in range(0, 16):
                try:
                    _u32.SendMessageW(host, WM_APP + 1, icon_id, WM_LBUTTONDOWN)
                    _u32.SendMessageW(host, WM_APP + 1, icon_id, WM_LBUTTONUP)
                except Exception:  # noqa: BLE001
                    continue
                time.sleep(0.05)
                if shown():
                    return self.activate(main)
            for _ in range(20):                   # 全部试完再等最多约 1 s
                if shown():
                    return self.activate(main)
                time.sleep(0.05)
        return False

    def reveal(self, hwnd: int) -> bool:
        """把窗口叫到前台，连藏进托盘的也算。

        **只对「可见但最小化 / 被挡住」的窗口可靠。** 窗口一旦被应用自己藏起来
        （`IsWindowVisible` 为 False，Electron 关到托盘就是这种），这里会退化成
        `ShowWindow(SW_SHOW)` 强显 —— 像素画得出来，但应用仍以为自己在托盘里，
        点哪都没反应（画面停在旧帧）。Electron 应用请改用 `show_from_tray(exe)`，
        让应用自己走显形流程。
        """
        try:
            hwnd = int(hwnd)
            if not _u32.IsWindow(hwnd):
                return False
            if not _u32.IsWindowVisible(hwnd):
                _u32.ShowWindow(hwnd, SW_SHOW)
        except Exception:  # noqa: BLE001
            pass
        return self.activate(hwnd)

    def restore_running(self, exe: str) -> bool:
        return self.summon(exe)

    def summon(self, exe: str, hk: str = "") -> bool:
        """把已在运行的托盘应用唤到前台。

        两级：任意可见窗口 → 发应用自己的「显示窗口」热键。
        热键那级只在应用确实在跑、且没有任何可见窗口时才发：QQ 的 Ctrl+Alt+Z 与微信的
        Ctrl+Alt+W 都是切换语义，对着已经开着的面板再发一次会把它收起来。

        **不用 ShowWindow 强显隐藏主窗口**：QQ 是 Chromium 外壳，被强行 SW_SHOW 之后
        面板画得出来却不响应鼠标（点哪都没反应，导航条像素一动不动），只有让它自己的
        热键走它自己的显形流程，面板才是活的。
        """
        from floatisle.core.config import cfg
        exe = os.path.basename(str(exe or "")).lower()
        if not exe:
            return False
        h = self.find_app_window(exe)
        if h:
            if not self.activate(h):
                QtCore.QTimer.singleShot(200, lambda: self._await_window(exe, "", 6))
            return True
        hk = hk or (cfg.get("apps.restore_hotkey") or {}).get(exe, "")
        if hk and self._process_running(exe) and send_hotkey(hk):
            QtCore.QTimer.singleShot(500, lambda: self._await_window(exe, hk, 8))
            return True
        return False

    def open_or_focus(self, path: str, exe: str | None = None, args=None) -> str:
        """应用已打开 -> 切到它的窗口；否则启动。返回 "focused" / "launched" / "failed"。"""
        exe = exe or (os.path.basename(path) if str(path).lower().endswith(".exe") else "")
        if exe and self.restore_running(exe):
            return "focused"
        if args and isinstance(args, str):
            args = args.split()
        return "launched" if launch(path, list(args or [])) else "failed"

    def close(self, hwnd: int) -> bool:
        try:
            return bool(_u32.PostMessageW(int(hwnd), WM_CLOSE, 0, 0))
        except Exception:  # noqa: BLE001
            return False

    def foreground_is_fullscreen(self, own_hwnd=None) -> bool:
        try:
            fg = _u32.GetForegroundWindow()
            if not fg or fg == _u32.GetShellWindow():
                return False
            if own_hwnd and int(fg) == int(own_hwnd):
                return False
            if _pid(fg) == self._own_pid:
                return False
            if _class(fg) in _SHELL_CLASSES:
                return False
            style = _u32.GetWindowLongPtrW(fg, GWL_STYLE)
            # 普通的最大化窗口（带标题栏）不算全屏；任务栏自动隐藏时它也会铺满整个显示器
            if style & WS_MAXIMIZE and (style & WS_CAPTION) == WS_CAPTION:
                return False
            r = W.RECT()
            if not _u32.GetWindowRect(fg, ctypes.byref(r)):
                return False
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            hm = _u32.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST)
            if not hm or not _u32.GetMonitorInfoW(hm, ctypes.byref(mi)):
                return False
            m = mi.rcMonitor
            return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
        except Exception:  # noqa: BLE001
            return False

    # ---------------- 前台分类（Living Island 形态记忆） ----------------
    def foreground_info(self, own_hwnd=None) -> dict:
        """当前前台窗口的结构化描述：{kind, exe, title, hwnd, fullscreen}。

        kind 只在五种里取一个，判不出就是 other。own_hwnd 是灵动岛自己的窗口，
        前台是它的时候也归 other（岛的形态不该被自己触发）。全屏判定压在最前面：
        全屏播放器同时也是 media，但形态上要按「更薄细边」处理。
        """
        info = {"kind": "other", "exe": "", "title": "", "hwnd": 0, "fullscreen": False}
        try:
            fg = _u32.GetForegroundWindow()
            if not fg or fg == _u32.GetShellWindow():
                return info
            if own_hwnd and int(fg) == int(own_hwnd):
                return info
            if _pid(fg) == self._own_pid:
                return info
            if _class(fg) in _SHELL_CLASSES:
                return info
            pid = _pid(fg)
            path = self._exe_for(pid)
            exe = os.path.basename(path).lower()
            title = _title(fg)
            full = self.foreground_is_fullscreen(own_hwnd)
            info.update(hwnd=int(fg), exe=exe, title=title, fullscreen=full)
            info["kind"] = self._kind_of(exe, full)
            return info
        except Exception:  # noqa: BLE001
            return info

    def classify_foreground(self, own_hwnd=None) -> str:
        """前台窗口分类：ide / media / fullscreen / chat / other。

        纯白名单匹配，认不出就是 other。主线程可调用（几个 Win32 只读调用，
        进程名按 pid 缓存），但别在每帧里调 —— 轮询间隔见 FG_POLL_MS。
        """
        return self.foreground_info(own_hwnd)["kind"]

    @staticmethod
    def _kind_of(exe: str, fullscreen: bool) -> str:
        """exe 名 + 全屏标志 -> 分类。全屏优先于白名单。"""
        if fullscreen:
            return "fullscreen"
        if exe in FG_IDE:
            return "ide"
        if exe in FG_MEDIA:
            return "media"
        if exe in FG_CHAT:
            return "chat"
        if exe in FG_BROWSER:
            return "browser"
        return "other"


class ForegroundWatcher(QtCore.QObject):
    """前台分类（Living Island 的「形态记忆」输入源）。

    两条路：EVENT_SYSTEM_FOREGROUND 钩子拿到切换事件后立刻算一次（正常情况几十毫秒
    就完成，满足规范「切换前台应用后 500ms 内完成」）；FG_POLL_MS 的定时器只做兜底，
    防止某些全屏切换不发事件、或钩子装不上。只在分类真的变化时才发 changed。
    由 ui/living.py 持有并负责 start/stop，本类不自己启动。
    """

    changed = QtCore.Signal(str)        # ide / media / fullscreen / chat / other
    _EVENT_SYSTEM_FOREGROUND = 0x0003
    _WINEVENT_OUTOFCONTEXT = 0x0000
    _WINEVENT_SKIPOWNPROCESS = 0x0002

    def __init__(self, windows: WindowService, own_hwnd=None, parent=None):
        super().__init__(parent)
        self.windows = windows
        self.own_hwnd = own_hwnd
        self.kind = "other"
        self.prev_kind = "other"        # 上一个不同的分类，用于「从 X 切回来」
        self.info: dict = {"kind": "other", "exe": "", "title": "", "hwnd": 0, "fullscreen": False}
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(FG_POLL_MS)
        self._timer.timeout.connect(self.poll)
        self._hook = None
        self._proc = None

    def _on_event(self, _hook, _event, _hwnd, _id_obj, _id_child, _thread, _ms):
        self.poll()

    def _install_hook(self):
        if self._hook or not hasattr(_u32, "SetWinEventHook"):
            return
        try:
            if self._proc is None:
                # WINFUNCTYPE 的第一个参数是返回类型，后面才是入参：
                # WINEVENTPROC(HWINEVENTHOOK, DWORD event, HWND, LONG, LONG, DWORD, DWORD)
                self._proc = ctypes.WINFUNCTYPE(None, W.HANDLE, W.DWORD, W.HWND, W.LONG,
                                                W.LONG, W.DWORD, W.DWORD)(self._on_event)
            self._hook = _u32.SetWinEventHook(self._EVENT_SYSTEM_FOREGROUND,
                                              self._EVENT_SYSTEM_FOREGROUND,
                                              None, self._proc, 0, 0,
                                              self._WINEVENT_OUTOFCONTEXT | self._WINEVENT_SKIPOWNPROCESS)
        except Exception:      # noqa: BLE001
            self._hook = None

    def _remove_hook(self):
        if not self._hook:
            return
        try:
            _u32.UnhookWinEvent(self._hook)
        except Exception:      # noqa: BLE001
            pass
        self._hook = None

    def start(self):
        self._install_hook()
        if not self._timer.isActive():
            self._timer.start()
            self.poll()

    def stop(self):
        self._timer.stop()
        self._remove_hook()

    def poll(self) -> str:
        info = self.windows.foreground_info(self.own_hwnd)
        self.info = info
        kind = info["kind"]
        if kind != self.kind:
            if self.kind != "other":
                self.prev_kind = self.kind
            self.kind = kind
            self.changed.emit(kind)
        return kind


# ======================================================================
# 性能
# ======================================================================
_PDH_FMT_DOUBLE = 0x00000200
_PDH_MORE_DATA = 0x800007D2
_PDH_CSTATUS_VALID_DATA, _PDH_CSTATUS_NEW_DATA = 0, 1


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", W.DWORD), ("doubleValue", ctypes.c_double)]


class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
    _fields_ = [("szName", W.LPWSTR), ("FmtValue", _PDH_FMT_COUNTERVALUE)]


class _Pdh:
    """GPU 计数器（PDH 通配实例）。只在独立的 GPU 采样线程里使用。"""

    PATHS = {
        "gpu": r"\GPU Engine(*engtype_3D)\Utilization Percentage",
        "gpu_mem": r"\GPU Adapter Memory(*)\Dedicated Usage",
    }
    READD_S = 60.0

    def __init__(self):
        try:
            self.pdh = ctypes.windll.pdh
        except OSError:
            self.pdh = None
        self.query = None
        self.counters: dict[str, ctypes.c_void_p] = {}
        self.added_at = 0.0
        self.primed = False

    def _open(self):
        p = self.pdh
        self.close()
        q = ctypes.c_void_p()
        if p.PdhOpenQueryW(None, None, ctypes.byref(q)) != 0:
            return False
        self.query = q
        for k, path in self.PATHS.items():
            c = ctypes.c_void_p()
            if p.PdhAddEnglishCounterW(q, ctypes.c_wchar_p(path), None, ctypes.byref(c)) == 0:
                self.counters[k] = c
        self.added_at = time.monotonic()
        self.primed = False
        p.PdhCollectQueryData(q)
        return bool(self.counters)

    def close(self):
        if self.query is not None and self.pdh is not None:
            try:
                self.pdh.PdhCloseQuery(self.query)
            except Exception:  # noqa: BLE001
                pass
        self.query = None
        self.counters = {}

    def _array(self, c) -> list[tuple[str, float]]:
        p = self.pdh
        size, count = W.DWORD(0), W.DWORD(0)
        r = p.PdhGetFormattedCounterArrayW(c, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if (r & 0xFFFFFFFF) != _PDH_MORE_DATA or size.value == 0:
            return []
        buf = (ctypes.c_byte * size.value)()
        r = p.PdhGetFormattedCounterArrayW(c, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf)
        if r != 0:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
        out = []
        for i in range(count.value):
            it = items[i]
            if it.FmtValue.CStatus in (_PDH_CSTATUS_VALID_DATA, _PDH_CSTATUS_NEW_DATA):
                out.append((it.szName or "", it.FmtValue.doubleValue))
        return out

    def sample(self) -> tuple[float | None, float | None]:
        """-> (gpu_3d_percent, gpu_dedicated_bytes)"""
        if self.pdh is None:
            return None, None
        try:
            if self.query is None or time.monotonic() - self.added_at > self.READD_S:
                if not self._open():
                    return None, None
                return None, None   # 刚添加的速率计数器需要两次采集
            if self.pdh.PdhCollectQueryData(self.query) != 0:
                return None, None
            gpu = mem = None
            c = self.counters.get("gpu")
            if c is not None:
                per_adapter: dict[str, float] = {}
                for name, v in self._array(c):
                    m = re.search(r"luid_(0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)", name)
                    key = m.group(1) if m else ""
                    per_adapter[key] = per_adapter.get(key, 0.0) + v
                gpu = max(0.0, min(100.0, max(per_adapter.values()))) if per_adapter else 0.0
            c = self.counters.get("gpu_mem")
            if c is not None:
                vals = self._array(c)
                mem = sum(v for _, v in vals) if vals else None
            return gpu, mem
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self.close()
            return None, None


class PerfService(QtCore.QObject):
    """updated(dict): {cpu, cpu_count, cpu_per_core:[...], mem_pct, mem_used, mem_total,
    gpu(None 可), gpu_mem(bytes|None), net_up, net_down, disk_r, disk_w (bytes/s),
    history: {cpu, mem, gpu, net_up, net_down}（各最近 60 个）}

    设计要点（消除切页卡顿与首帧慢加载）：
    - stop() 不在主线程 join，改由每次 start() 独立 stop_ev 控制旧线程自然退出；
    - 首拍先立刻推一次内存/核心数快照，250ms 后推首次真实 CPU/网络/磁盘增量；
    - 慢速 GPU PDH 通配查询拆到独立低频线程（2s），绝不拖慢主采样与切页。
    """

    updated = QtCore.Signal(dict)
    INTERVAL = 1.0
    FIRST_INTERVAL = 0.25
    GPU_INTERVAL = 2.0
    GPU_FIRST_INTERVAL = 0.35
    HISTORY = 60

    def __init__(self, parent=None, per_core: bool = False):
        super().__init__(parent)
        ui(lambda: None)   # 确保 bg 的 _Invoker 在主线程创建（run_bg 回调依赖它）
        self.per_core = per_core
        self.state: dict = {}
        self.history = {k: deque(maxlen=self.HISTORY) for k in ("cpu", "mem", "gpu", "net_up", "net_down")}
        self._thread: threading.Thread | None = None
        self._gpu_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._procs: dict[int, tuple[object, str]] = {}
        self._proc_lock = threading.Lock()
        self._last_gpu: float | None = None
        self._last_gpu_mem: float | None = None
        self._gpu_val: tuple[float | None, float | None] = (None, None)

    def start(self):
        if self._thread and self._thread.is_alive() and not self._stop.is_set():
            return
        # 每次 start 用新的 Event，避免旧线程退出与新线程启动互相踩状态
        stop_ev = threading.Event()
        self._stop = stop_ev
        self._thread = threading.Thread(target=self._run, args=(stop_ev,), name="floatisle-perf", daemon=True)
        self._thread.start()
        self._gpu_thread = threading.Thread(target=self._run_gpu, args=(stop_ev,), name="floatisle-perf-gpu", daemon=True)
        self._gpu_thread.start()

    def stop(self):
        # 绝不在主线程 join：PDH/psutil 调用可能耗时数百毫秒，join 会直接卡死切页动画
        self._stop.set()
        self._thread = None
        self._gpu_thread = None

    def _run_gpu(self, stop_ev: threading.Event):
        pdh = _Pdh()
        if pdh.pdh is None:
            return
        try:
            pdh.sample()   # 首次打开查询并建立基准
            wait_s = self.GPU_FIRST_INTERVAL
            while not stop_ev.wait(wait_s):
                wait_s = self.GPU_INTERVAL
                gpu, gpu_mem = pdh.sample()
                if gpu is None:
                    gpu = self._last_gpu
                else:
                    self._last_gpu = gpu
                if gpu_mem is None:
                    gpu_mem = self._last_gpu_mem
                else:
                    self._last_gpu_mem = gpu_mem
                if stop_ev is self._stop and not stop_ev.is_set():
                    self._gpu_val = (gpu, gpu_mem)
        finally:
            pdh.close()

    def _run(self, stop_ev: threading.Event):
        import psutil
        ncpu = psutil.cpu_count(logical=True) or 1
        if self.per_core:
            psutil.cpu_percent(None, percpu=True)
        else:
            psutil.cpu_percent(None)
        last_t = time.monotonic()
        net0 = psutil.net_io_counters()
        try:
            disk0 = psutil.disk_io_counters()
        except Exception:  # noqa: BLE001
            disk0 = None

        # 首次打开性能页时立刻推一帧内存与线程数，避免页面长时间空白
        if not self.state and not stop_ev.is_set():
            try:
                vm0 = psutil.virtual_memory()
                gpu0, gpu_mem0 = self._gpu_val
                init_st = {
                    "cpu": None, "cpu_count": ncpu, "cpu_per_core": [],
                    "mem_pct": vm0.percent, "mem_used": vm0.total - vm0.available, "mem_total": vm0.total,
                    "gpu": gpu0, "gpu_mem": gpu_mem0,
                    "net_up": 0.0, "net_down": 0.0, "disk_r": 0.0, "disk_w": 0.0,
                    "history": {k: list(v) for k, v in self.history.items()},
                }
                if stop_ev is self._stop and not stop_ev.is_set():
                    self.state = init_st
                    self.updated.emit(init_st)
            except Exception:  # noqa: BLE001
                pass

        wait_s = self.FIRST_INTERVAL
        while not stop_ev.wait(wait_s):
            wait_s = self.INTERVAL
            try:
                now = time.monotonic()
                dt = max(1e-3, now - last_t)
                last_t = now
                if self.per_core:
                    cores = psutil.cpu_percent(None, percpu=True)
                    cpu = sum(cores) / len(cores) if cores else 0.0
                else:
                    cores = []
                    cpu = psutil.cpu_percent(None)
                vm = psutil.virtual_memory()
                net = psutil.net_io_counters()
                up = max(0.0, (net.bytes_sent - net0.bytes_sent) / dt)
                down = max(0.0, (net.bytes_recv - net0.bytes_recv) / dt)
                net0 = net
                dr = dw = 0.0
                try:
                    disk = psutil.disk_io_counters()
                    if disk and disk0:
                        dr = max(0.0, (disk.read_bytes - disk0.read_bytes) / dt)
                        dw = max(0.0, (disk.write_bytes - disk0.write_bytes) / dt)
                    disk0 = disk
                except Exception:  # noqa: BLE001
                    pass
                gpu, gpu_mem = self._gpu_val
                if stop_ev is not self._stop or stop_ev.is_set():
                    break
                h = self.history
                h["cpu"].append(cpu)
                h["mem"].append(vm.percent)
                if gpu is not None:
                    h["gpu"].append(gpu)
                elif h["gpu"]:
                    h["gpu"].append(h["gpu"][-1])
                h["net_up"].append(up)
                h["net_down"].append(down)
                st = {"cpu": cpu, "cpu_count": ncpu, "cpu_per_core": cores,
                      "mem_pct": vm.percent, "mem_used": vm.total - vm.available, "mem_total": vm.total,
                      "gpu": gpu, "gpu_mem": gpu_mem, "net_up": up, "net_down": down,
                      "disk_r": dr, "disk_w": dw,
                      "history": {k: list(v) for k, v in h.items()}}
                self.state = st
                self.updated.emit(st)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def top_processes(self, n: int = 5, by: str = "cpu") -> list[dict]:
        """[{name, pid, cpu(占总 CPU 的 %), mem(bytes), primed}]；后台线程调用。

        首次冷启动时顺带采集内存并给 CPU 打基准，立即返回按内存排序的结果（避免空白等 3 秒），
        后续调用返回两次采样间的真实 CPU 占比；进程名按 pid 缓存，减少重复系统调用。
        """
        import psutil
        ncpu = psutil.cpu_count() or 1
        rows = []
        with self._proc_lock:
            cold = not self._procs
            seen = set()
            for idx, p in enumerate(psutil.process_iter()):
                if (idx & 31) == 31:
                    # 每遍历 32 个进程主动让出 GIL，避免 Windows 上数百次 OpenProcess 拖卡主线程 60fps 动画
                    time.sleep(0.001)
                pid = p.pid
                if pid == 0:
                    continue
                seen.add(pid)
                cached = self._procs.get(pid)
                if cached is None:
                    try:
                        with p.oneshot():
                            p.cpu_percent(None)
                            name = p.name()
                            mem = p.memory_info().rss if (cold or by == "mem") else 0
                        self._procs[pid] = (p, name)
                        if cold or by == "mem":
                            rows.append({"name": name, "pid": pid, "cpu": 0.0, "mem": mem, "primed": False})
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                proc, name = cached
                try:
                    with proc.oneshot():
                        c = proc.cpu_percent(None) / ncpu
                        mem = proc.memory_info().rss
                    rows.append({"name": name, "pid": pid, "cpu": c, "mem": mem, "primed": True})
                except Exception:  # noqa: BLE001
                    self._procs.pop(pid, None)
                    continue
            for pid in list(self._procs):
                if pid not in seen:
                    del self._procs[pid]
        key = "mem" if (by == "mem" or cold) else "cpu"
        rows.sort(key=lambda r: r[key], reverse=True)
        return rows[:n]
