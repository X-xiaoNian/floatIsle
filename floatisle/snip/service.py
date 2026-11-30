# -*- coding: utf-8 -*-
"""截图服务：入口 + 交付（复制 / 保存 / 贴图）+ 贴图窗口的生命周期。

按需导入：app 只在第一次按截图键 / 点菜单时才 import 这个包，所以平时不用的用户
不会为它付出任何常驻内存；用过之后 SnipService 只留几个空列表，不缓存位图。
"""
from __future__ import annotations

import ctypes
import traceback
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.bg import run_bg
from ..core.config import DATA_DIR, cfg, expand
from ..ui.theme import G
from .filing import save_png, unique_path

Qt = QtCore.Qt

# 截图是「一次抓一块几十 MB 的位图，然后立刻丢掉」的典型临时负载：Qt / 内核都愿意把这块
# 内存留在自己的分配器里不还给系统，于是看起来"截过图之后内存就下不来了"。
# EmptyWorkingSet 把工作集交还系统（私有字节还在，但任务管理器看的那一栏立刻掉回去），
# 代价只是下次重绘时多几次缺页，几毫秒级别。默认打开，可关。
_psapi = None
_kernel32 = None


def empty_working_set() -> bool:
    global _psapi, _kernel32
    try:
        if _psapi is None:
            _psapi = ctypes.WinDLL("psapi", use_last_error=True)
            _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            _kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            _psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
            _psapi.EmptyWorkingSet.restype = ctypes.c_bool
        return bool(_psapi.EmptyWorkingSet(_kernel32.GetCurrentProcess()))
    except (OSError, AttributeError):
        return False


class SnipService(QtCore.QObject):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._session = None
        self._pins: list = []
        self._grab = None

    # -------------------------------------------------- 入口
    def start(self):
        if self._session is not None:
            try:
                self._session.close()
            except RuntimeError:
                pass
            self._session = None
        try:
            from .overlay import SnipSession
            self._session = SnipSession(self)
        except Exception as e:      # noqa: BLE001
            traceback.print_exc()
            self._session = None
            self.toast("截图失败", str(e))
            return None
        return self._session

    # -------------------------------------------------- 交付
    def deliver(self, img: QtGui.QImage, action: str, geo: QtCore.QRectF, dpr: float):
        if img is None or img.isNull():
            return
        if action == "copy":
            QtWidgets.QApplication.clipboard().setImage(img)
            self.toast("已复制截图")
        elif action == "pin":
            self.add_pin(img, geo, dpr)
        elif action == "save":
            path = self.next_path()
            run_bg(save_png, img, str(path),
                   on_done=lambda p: self.toast(f"已保存 {Path(p).name}"),
                   on_error=lambda ex: self.toast("保存失败", str(ex)))

    # -------------------------------------------------- 保存
    def save_dir(self) -> Path:
        raw = str(cfg.get("snip.save_dir") or "").strip()
        d = Path(expand(raw)) if raw else DATA_DIR / "snips"
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            d = DATA_DIR / "snips"
            d.mkdir(parents=True, exist_ok=True)
        return d

    def next_path(self) -> Path:
        return unique_path(self.save_dir())

    # -------------------------------------------------- 贴图
    def add_pin(self, img: QtGui.QImage, geo: QtCore.QRectF, dpr: float):
        from .pin import PinWindow
        pm = QtGui.QPixmap.fromImage(img)
        if pm.isNull():
            return
        pin = PinWindow(pm, geo, dpr, self, owner=getattr(self.ctx, "island", None))
        pin.closed.connect(self._on_pin_closed)
        self._pins.append(pin)
        pin.show()
        pin.raise_()
        self._trim_pins()
        self.toast("已贴图 · 右键菜单关闭")
        # 灵动岛收到 activity 会把自己抬到最前（它的窗口覆盖了大片透明区域），
        # 贴图必须再压回去一次，否则鼠标点不到贴图。
        QtCore.QTimer.singleShot(150, self._raise_pins)

    def _raise_pins(self):
        for pin in self._pins:
            try:
                pin.raise_()
            except RuntimeError:
                pass

    def _trim_pins(self):
        try:
            mx = max(1, int(cfg.get("snip.max_pins") or 3))
        except (TypeError, ValueError):
            mx = 3
        while len(self._pins) > mx:
            old = self._pins.pop(0)
            try:
                old.close()
            except RuntimeError:
                pass

    def _on_pin_closed(self, pin):
        if pin in self._pins:
            self._pins.remove(pin)
        try:
            pin.deleteLater()
        except RuntimeError:
            pass
        self.schedule_trim(600)

    def close_pins(self):
        pins = list(self._pins)
        self._pins.clear()
        for pin in pins:
            try:
                pin.close()
            except RuntimeError:
                pass
        self.schedule_trim(600)

    # -------------------------------------------------- 内存回收
    def schedule_trim(self, delay_ms: int = 1500):
        """截图结束后延迟一次工作集回收：等贴图/提示画完再交还，避免刚显示就缺页。"""
        if cfg.get("snip.trim_after_close", True):
            QtCore.QTimer.singleShot(int(delay_ms), self._trim)

    def _trim(self):
        if cfg.get("snip.trim_after_close", True):
            empty_working_set()

    # -------------------------------------------------- 快捷键
    def ask_hotkey(self):
        from .hotkey import HotkeyGrab
        grab = HotkeyGrab(str(cfg.get("hotkeys.snip") or ""))
        grab.captured.connect(self._set_hotkey)
        self._grab = grab        # 防止被 GC
        grab.show()

    def _set_hotkey(self, spec: str):
        cfg.set("hotkeys.snip", spec or "")
        isl = getattr(self.ctx, "island", None)
        if isl is not None:
            try:
                isl.register_hotkeys()
            except RuntimeError:
                pass
        self.toast(f"截图快捷键：{spec}" if spec else "截图快捷键已关闭")

    # -------------------------------------------------- 提示
    def toast(self, title: str, sub: str = ""):
        isl = getattr(self.ctx, "island", None)
        if isl is None:
            return
        try:
            isl.activity({"glyph": G.SNIP, "title": title, "sub": sub}, 2.4)
        except (RuntimeError, AttributeError):
            pass
