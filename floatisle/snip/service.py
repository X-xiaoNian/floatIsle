# -*- coding: utf-8 -*-
"""截图服务：入口 + 交付（确认 / 复制 / 保存 / 贴图 / 长截图）+ 贴图窗口的生命周期。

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
from ..ui.theme import G, ui_font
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


def clip_image(item: dict, width: int = 520, max_lines: int = 24) -> QtGui.QImage | None:
    """把一条剪贴板记录变成一张可以贴到屏幕上的图（图片走原文件，文本画成卡片）。"""
    if not isinstance(item, dict):
        return None
    path = str(item.get("image_path") or "")
    if item.get("kind") == "image" and path:
        img = QtGui.QImage(path)
        if not img.isNull():
            return img
    th = item.get("thumb")
    if isinstance(th, QtGui.QImage) and not th.isNull():
        return th
    text = " ".join(str(item.get("text") or "").split())
    if not text:
        return None
    pad, rad = 18, 14
    f = ui_font(12.5)
    fm = QtGui.QFontMetrics(f)
    body_w = max(80, int(width) - pad * 2)
    lines: list[str] = []
    cur = ""
    for ch in text:
        if fm.horizontalAdvance(cur + ch) > body_w:
            lines.append(cur)
            cur = ch
            if len(lines) >= max_lines:
                break
        else:
            cur += ch
    if len(lines) < max_lines and cur:
        lines.append(cur)
    if len(lines) >= max_lines and len("".join(lines)) < len(text):
        lines[-1] = fm.elidedText(lines[-1] + "…", Qt.TextElideMode.ElideRight, body_w)
    lh = fm.lineSpacing()
    h = pad * 2 + lh * max(1, len(lines))
    img = QtGui.QImage(int(width), int(h), QtGui.QImage.Format.Format_RGB32)
    img.fill(QtGui.QColor(252, 252, 254))
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    p.setPen(QtGui.QPen(QtGui.QColor(18, 20, 26, 30), 1))
    p.setBrush(QtGui.QColor(252, 252, 254))
    p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, width - 1, h - 1), rad, rad)
    p.setFont(f)
    p.setPen(QtGui.QColor(26, 28, 34, 236))
    for i, line in enumerate(lines[:max_lines]):
        p.drawText(QtCore.QRectF(pad, pad + i * lh, body_w, lh),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
    p.end()
    return img


class SnipService(QtCore.QObject):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._session = None
        self._pins: list = []
        self._grab = None
        self._long = None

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
        elif action == "ocr":
            # 与拖入图片走同一条路（app.Actions.ocr_translate）
            actions = getattr(self.ctx, "actions", None)
            if actions is not None:
                actions.ocr_translate(img)

    # -------------------------------------------------- 长截图
    def start_longshot(self, rect: QtCore.QRect, geo: QtCore.QRectF, dpr: float) -> bool:
        """选区确认后进入滚动拼接：覆盖层已经关掉，前台窗口也回来了，这里只管滚。"""
        if self._long is not None:
            self.toast("已有一次长截图在进行")
            return False
        try:
            from .longshot import LongShot
            job = LongShot(self, rect, geo, dpr)
        except Exception as e:      # noqa: BLE001
            traceback.print_exc()
            self.toast("长截图失败", str(e))
            return False
        self._long = job
        job.start()
        return True

    def longshot_finished(self, job):
        if self._long is job:
            self._long = None
        self.schedule_trim()

    def stop_longshot(self):
        """程序退出 / 关贴图时把还在滚的长截图收掉，别留一个孤立的 HUD。"""
        job = self._long
        self._long = None
        if job is not None:
            try:
                job.stop()
            except RuntimeError:
                pass

    def deliver_long(self, img: QtGui.QImage):
        from .longshot import deliver
        deliver(self, img)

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

    # -------------------------------------------------- 剪贴板 → 钉到屏幕上
    def pin_clip(self, item: dict) -> bool:
        """把剪贴板里的一条内容钉到屏幕上（图片直接用，文本渲染成一张卡片图）。"""
        if not item:
            return False
        img = clip_image(item)
        if img is None or img.isNull():
            self.toast("没法钉到屏幕上", "这条内容已经被清理掉了")
            return False
        dpr = 1.0
        scr = QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos()) or QtGui.QGuiApplication.primaryScreen()
        if scr is not None:
            dpr = float(scr.devicePixelRatio() or 1.0)
        # 逻辑尺寸 = 物理像素 / dpr；钉之前按「不超过屏幕 2/3」再收一次
        w = max(60.0, img.width() / dpr)
        h = max(40.0, img.height() / dpr)
        if scr is not None:
            g = scr.availableGeometry()
            cap = min(g.width() * 0.66, g.height() * 0.8)
            if max(w, h) > cap:
                k = cap / max(w, h)
                w, h = max(60.0, w * k), max(40.0, h * k)
        pos = QtGui.QCursor.pos()
        geo = QtCore.QRectF(pos.x() - w / 2, pos.y() - h / 2, w, h)
        if scr is not None:
            g = scr.availableGeometry()
            x = min(max(geo.x(), g.left() + 8), g.right() - w - 8)
            y = min(max(geo.y(), g.top() + 8), g.bottom() - h - 8)
            geo.moveTo(x, y)
        self.add_pin(img, geo, dpr)
        return True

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
