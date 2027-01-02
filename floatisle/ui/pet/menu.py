# -*- coding: utf-8 -*-
"""浮屿全形态专属自绘右键菜单：
- `CapsuleMenu`（顶边胶囊）：原生液态毛玻璃浮卡 + 形态/收起视图/展开方式直达快切
- `SpiritMenu`（液态玻璃灵）：珠光色散圆角玻璃 + 宠物互动三联
- `GhostMenu`（浮游战术幽灵）：45° 斜切角棱镜 HUD + 战术指令矩阵

系统托盘图标右键仍保留完整的工程运维 `QMenu`（config.json / 崩溃日志 / 数据目录等）。
"""
from __future__ import annotations

import ctypes
import math
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.config import cfg
from ..anim import clamp, ease_out
from ..theme import PALETTES, THEME_NAMES, theme, ui_font

Qt = QtCore.Qt
_user32 = ctypes.WinDLL("user32")
_user32.SetWindowPos.restype = wintypes.BOOL
_user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
_HWND_TOPMOST = -1
_SWP_TOPMOST = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE


@dataclass
class _HitZone:
    """菜单内一个可点击交互热区。"""

    key: str
    rect: QtCore.QRectF
    callback: Callable[[], None]
    keep_open: bool = False


def _chamfer_path(r: QtCore.QRectF, c: float) -> QtGui.QPainterPath:
    """八边形 45° 斜切角矩形路径（浮游幽灵战术 HUD 轮廓）。"""
    c = min(c, r.width() * 0.35, r.height() * 0.35)
    x0, y0, x1, y1 = r.left(), r.top(), r.right(), r.bottom()
    p = QtGui.QPainterPath()
    p.moveTo(x0 + c, y0)
    p.lineTo(x1 - c, y0)
    p.lineTo(x1, y0 + c)
    p.lineTo(x1, y1 - c)
    p.lineTo(x1 - c, y1)
    p.lineTo(x0 + c, y1)
    p.lineTo(x0, y1 - c)
    p.lineTo(x0, y0 + c)
    p.closeSubpath()
    return p


class _PetPopupBase(QtWidgets.QWidget):
    """桌宠自绘右键弹层基类：透明分层、轻盈入场动画、防出屏定位、统一锁关闭信号。"""

    closed = QtCore.Signal()

    PANEL_W = 252
    PANEL_H = 326
    SHADOW_PAD = 12

    def __init__(self, island, actions: dict[str, Callable], parent=None):
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.island = island
        self.actions = actions
        self._zones: list[_HitZone] = []
        self._hover_key: str = ""
        self._hover_pt: QtCore.QPointF | None = None
        self._pressed_key: str = ""
        self._closed_emitted = False
        self._t0 = time.perf_counter()
        self._reduce_motion = bool(cfg.get("island.living.life.reduce_motion"))
        self._anim = 1.0
        self._timer = QtCore.QTimer(self, interval=16, timeout=self._on_tick)

        self.resize(self.PANEL_W + self.SHADOW_PAD * 2, self.PANEL_H + self.SHADOW_PAD * 2)
        self._rebuild_zones()

    def _panel_rect(self) -> QtCore.QRectF:
        p = float(self.SHADOW_PAD)
        return QtCore.QRectF(p, p, float(self.PANEL_W), float(self.PANEL_H))

    def _rebuild_zones(self) -> None:
        self._zones.clear()

    def _add_zone(
        self, key: str, rect: QtCore.QRectF, cb: Callable[[], None], *, keep_open: bool = False
    ) -> None:
        self._zones.append(_HitZone(key=key, rect=rect, callback=cb, keep_open=keep_open))

    def _zone_at(self, pt: QtCore.QPointF) -> _HitZone | None:
        for z in self._zones:
            if z.rect.contains(pt):
                return z
        return None

    def popup_at(self, global_pos: QtCore.QPoint) -> None:
        """在右键点附近智能弹出（优先避开任务栏与屏幕边缘）。"""
        scr = QtGui.QGuiApplication.screenAt(global_pos) or QtGui.QGuiApplication.primaryScreen()
        avail = scr.availableGeometry() if scr is not None else QtCore.QRect(0, 0, 1920, 1040)
        w, h = self.width(), self.height()
        pad = self.SHADOW_PAD

        # 右下区域（如任务栏上方）默认向左上方舒展，其余默认向右下展开
        if global_pos.x() + w - pad > avail.right() - 8:
            x = global_pos.x() - w + pad + 6
        else:
            x = global_pos.x() - pad - 6
        if global_pos.y() + h - pad > avail.bottom() - 8:
            y = global_pos.y() - h + pad + 6
        else:
            y = global_pos.y() - pad - 6

        x = int(clamp(x, avail.left() - pad + 8, max(avail.left() - pad + 8, avail.right() - w + pad - 8)))
        y = int(clamp(y, avail.top() - pad + 8, max(avail.top() - pad + 8, avail.bottom() - h + pad - 8)))
        self.move(x, y)
        self._t0 = time.perf_counter()
        if not self._reduce_motion:
            self._anim = 0.22
            self._timer.start()
        else:
            self._anim = 1.0
        self.show()
        self._raise_topmost()

    def _raise_topmost(self) -> None:
        """强制把弹出菜单压到 Win32 HWND_TOPMOST 带首，确保永远浮在置顶的浮屿面板之上。"""
        self.raise_()
        try:
            _user32.SetWindowPos(int(self.winId()), _HWND_TOPMOST, 0, 0, 0, 0, _SWP_TOPMOST)
        except Exception:  # noqa: BLE001
            pass

    def _on_tick(self) -> None:
        dt = time.perf_counter() - self._t0
        self._anim = 0.22 + 0.78 * ease_out(clamp(dt / 0.16, 0.0, 1.0))
        self.update()
        if self._anim >= 0.999 and not self._continuous_anim():
            self._anim = 1.0
            self._timer.stop()

    def _continuous_anim(self) -> bool:
        return False

    def _emit_closed_once(self) -> None:
        if not self._closed_emitted:
            self._closed_emitted = True
            self._timer.stop()
            self.closed.emit()

    def hideEvent(self, e) -> None:
        self._emit_closed_once()
        super().hideEvent(e)

    def closeEvent(self, e) -> None:
        self._emit_closed_once()
        super().closeEvent(e)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.close()
            e.accept()
            return
        super().keyPressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        self._hover_pt = e.position()
        z = self._zone_at(e.position())
        key = z.key if z is not None else ""
        if key != self._hover_key:
            self._hover_key = key
            self.setCursor(Qt.CursorShape.PointingHandCursor if key else Qt.CursorShape.ArrowCursor)
            self.update()
        elif self._tracks_cursor_glow():
            self.update()

    def _tracks_cursor_glow(self) -> bool:
        return False

    def leaveEvent(self, e) -> None:
        self._hover_pt = None
        if self._hover_key or self._tracks_cursor_glow():
            self._hover_key = ""
            self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            if not self._panel_rect().contains(e.position()):
                self.close()
            return
        z = self._zone_at(e.position())
        if z is None:
            if not self._panel_rect().contains(e.position()):
                self.close()
            return
        self._pressed_key = z.key
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return
        z = self._zone_at(e.position())
        pressed = self._pressed_key
        self._pressed_key = ""
        if z is not None and z.key == pressed:
            keep = z.keep_open
            if not keep:
                self.close()
            try:
                z.callback()
            finally:
                if keep and self.isVisible():
                    self._rebuild_zones()
                    self._raise_topmost()
                    self.update()
        else:
            self.update()

    # ---- 通用动作调用 ----
    def _call(self, name: str, *args) -> None:
        fn = self.actions.get(name)
        if callable(fn):
            fn(*args)

    def _snip_spec(self) -> str:
        return str(cfg.get("hotkeys.snip") or "未设")

    def _hover_enabled(self) -> bool:
        return self.island.expand_mode() != "never"

    def _toggle_hover_expand(self) -> None:
        self.island.set_expand_mode("never" if self._hover_enabled() else "hover")

    def _toggle_passthrough(self) -> None:
        self.island.set_passthrough(not self.island.passthrough())

    def _toggle_dock(self) -> None:
        self.island.set_pet_manual_dock(not self.island.pet_is_docked())

    def _toggle_expand(self) -> None:
        if self.island.expanded:
            self.island.collapse()
        else:
            self.island.expand()
            self.island.locks.add("pin")
            QtCore.QTimer.singleShot(600, lambda: self.island.locks.discard("pin"))


# ==============================================================================
# 1. 液态玻璃灵专属右键菜单（圆润珠光液态浮卡）
# ==============================================================================
class SpiritMenu(_PetPopupBase):
    """液态玻璃灵专属右键菜单：珠光色散圆角玻璃 + 宠物互动三联 + 高频极简列表。"""

    PANEL_W = 252
    PANEL_H = 334

    def _rebuild_zones(self) -> None:
        self._zones.clear()
        r = self._panel_rect()
        pad = 14.0
        inner_w = r.width() - pad * 2.0

        # 形态快切三段条（y = top + 46, h = 28）
        seg_y = r.top() + 46.0
        seg_w = inner_w / 3.0
        for i, (_, fkey) in enumerate((("胶囊", "capsule"), ("玻璃灵", "pet_spirit"), ("幽灵", "pet_ghost"))):
            rect = QtCore.QRectF(r.left() + pad + i * seg_w, seg_y, seg_w, 28.0)
            self._add_zone(f"form:{fkey}", rect, lambda k=fkey: self.island.set_form(k))

        # 宠物专属互动三联（y = top + 86, h = 54）
        tile_y = r.top() + 86.0
        gap = 8.0
        tw = (inner_w - gap * 2.0) / 3.0

        def do_pet_head():
            pet = getattr(self.island, "_pet", None)
            if pet is not None and hasattr(pet, "action_pet_head"):
                pet.action_pet_head()
            self.island.compact.pet.flash("love", 2.0)
            self.island._kick()

        def do_hop():
            pet = getattr(self.island, "_pet", None)
            if pet is not None and hasattr(pet, "action_hop"):
                pet.action_hop()
            self.island.compact.pet.flash("happy", 1.8)
            self.island._kick()

        self._add_zone("act:pet", QtCore.QRectF(r.left() + pad, tile_y, tw, 54.0), do_pet_head)
        self._add_zone("act:hop", QtCore.QRectF(r.left() + pad + tw + gap, tile_y, tw, 54.0), do_hop)
        self._add_zone(
            "act:dock",
            QtCore.QRectF(r.left() + pad + (tw + gap) * 2.0, tile_y, tw, 54.0),
            self._toggle_dock,
        )

        # 中部 4 项高频功能行（y = top + 152, row_h = 33）
        row_y = r.top() + 152.0
        row_h = 33.0
        rows = [
            ("row:expand", self._toggle_expand, False),
            ("row:hover", self._toggle_hover_expand, True),
            ("row:snip", lambda: self._call("snip"), False),
            ("row:settings", lambda: self._call("settings"), False),
        ]
        for idx, (k, cb, keep) in enumerate(rows):
            self._add_zone(k, QtCore.QRectF(r.left() + 10.0, row_y + idx * row_h, r.width() - 20.0, row_h - 2.0),
                           cb, keep_open=keep)

        # 底部双键脚栏（y = bottom - 40, h = 28）
        fy = r.bottom() - 40.0
        fw = (inner_w - 8.0) / 2.0
        self._add_zone("foot:pass", QtCore.QRectF(r.left() + pad, fy, fw, 28.0),
                       self._toggle_passthrough, keep_open=True)
        self._add_zone("foot:quit", QtCore.QRectF(r.left() + pad + fw + 8.0, fy, fw, 28.0),
                       lambda: self._call("quit"))

    def paintEvent(self, e) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = self._panel_rect()
        rad = 22.0
        dark = theme.dark

        # 轻盈 Q 弹入场缩放与渐显
        if self._anim < 1.0:
            p.setOpacity(self._anim)
            sc = 0.94 + 0.06 * self._anim
            c = r.center()
            p.translate(c)
            p.scale(sc, sc)
            p.translate(-c)

        card_path = QtGui.QPainterPath()
        card_path.addRoundedRect(r, rad, rad)

        # 1) 柔和多层投影
        sp = card_path.translated(0.0, 2.5)
        for wdt, a in ((14, 14 if dark else 8), (8, 22 if dark else 12), (3, 30 if dark else 16)):
            p.strokePath(sp, QtGui.QPen(QtGui.QColor(0, 0, 0, a), wdt))

        # 2) 液态毛玻璃渐变底 + 顶穹反光
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        if dark:
            bg.setColorAt(0.0, QtGui.QColor(26, 36, 58, 240))
            bg.setColorAt(0.55, QtGui.QColor(17, 24, 42, 244))
            bg.setColorAt(1.0, QtGui.QColor(24, 28, 52, 242))
        else:
            bg.setColorAt(0.0, QtGui.QColor(255, 255, 255, 246))
            bg.setColorAt(1.0, QtGui.QColor(242, 246, 254, 246))
        p.fillPath(card_path, bg)

        p.save()
        p.setClipPath(card_path)
        sheen = QtGui.QLinearGradient(r.topLeft(), QtCore.QPointF(r.left(), r.top() + 72.0))
        sheen.setColorAt(0.0, QtGui.QColor(255, 255, 255, 26 if dark else 120))
        sheen.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
        p.fillRect(QtCore.QRectF(r.left(), r.top(), r.width(), 72.0), sheen)
        p.restore()

        # 3) 珠光色散菲涅尔边框（与液态玻璃灵同源）
        rim = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        ra = 178 if dark else 140
        rim.setColorAt(0.00, QtGui.QColor(186, 230, 253, ra))
        rim.setColorAt(0.35, QtGui.QColor(249, 168, 212, ra))
        rim.setColorAt(0.70, QtGui.QColor(253, 230, 138, ra))
        rim.setColorAt(1.00, QtGui.QColor(110, 231, 183, ra))
        p.strokePath(card_path, QtGui.QPen(QtGui.QBrush(rim), 1.45))

        fg = QtGui.QColor(244, 248, 255) if dark else QtGui.QColor(15, 23, 42)
        fg2 = QtGui.QColor(156, 172, 198) if dark else QtGui.QColor(100, 116, 139)
        pad = 14.0
        inner_w = r.width() - pad * 2.0

        # 4) 头部身份条
        dot_c = QtCore.QPointF(r.left() + pad + 7.0, r.top() + 24.0)
        dg = QtGui.QRadialGradient(dot_c, 9.0)
        dg.setColorAt(0.0, QtGui.QColor(125, 211, 252, 235))
        dg.setColorAt(1.0, QtGui.QColor(244, 114, 182, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dg)
        p.drawEllipse(dot_c, 9.0, 9.0)
        p.setBrush(QtGui.QColor("#7dd3fc"))
        p.drawEllipse(dot_c, 4.2, 4.2)

        p.setFont(ui_font(12.5, 700))
        p.setPen(fg)
        p.drawText(QtCore.QRectF(r.left() + pad + 18.0, r.top() + 12.0, 110.0, 24.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "液态玻璃灵")

        status = "躲边中" if self.island.pet_is_docked() else ("纯桌宠" if not self._hover_enabled() else "悬停可展")
        st_col = QtGui.QColor("#fbbf24" if self.island.pet_is_docked() else "#34d399")
        pill_r = QtCore.QRectF(r.right() - pad - 64.0, r.top() + 15.0, 64.0, 19.0)
        bg_p = QtGui.QColor(st_col)
        bg_p.setAlpha(34 if dark else 28)
        p.setBrush(bg_p)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(pill_r, 9.5, 9.5)
        p.setFont(ui_font(9.5, 600))
        p.setPen(st_col)
        p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, status)

        # 5) 三段形态快切胶囊条
        seg_rect = QtCore.QRectF(r.left() + pad, r.top() + 46.0, inner_w, 28.0)
        p.setBrush(QtGui.QColor(255, 255, 255, 14 if dark else 140))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 22 if dark else 180), 1.0))
        p.drawRoundedRect(seg_rect, 14.0, 14.0)
        cur_form = self.island.form()
        seg_w = inner_w / 3.0
        for i, (lbl, fkey) in enumerate((("胶囊", "capsule"), ("玻璃灵", "pet_spirit"), ("幽灵", "pet_ghost"))):
            sr = QtCore.QRectF(seg_rect.left() + i * seg_w + 2.0, seg_rect.top() + 2.0, seg_w - 4.0, 24.0)
            active = cur_form == fkey
            hov = self._hover_key == f"form:{fkey}"
            if active:
                ag = QtGui.QLinearGradient(sr.topLeft(), sr.bottomRight())
                ag.setColorAt(0.0, QtGui.QColor(56, 189, 248, 195))
                ag.setColorAt(1.0, QtGui.QColor(168, 85, 247, 185))
                p.setBrush(ag)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(sr, 12.0, 12.0)
                p.setPen(QtGui.QColor(255, 255, 255))
            else:
                if hov:
                    p.setBrush(QtGui.QColor(255, 255, 255, 22 if dark else 180))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(sr, 12.0, 12.0)
                p.setPen(fg if hov else fg2)
            p.setFont(ui_font(10.5, 600 if active else 500))
            p.drawText(sr, Qt.AlignmentFlag.AlignCenter, lbl)

        # 6) 宠物专属互动三联卡
        docked = self.island.pet_is_docked()
        tiles = [
            ("act:pet", "♡", "摸摸头", QtGui.QColor("#f472b6")),
            ("act:hop", "✦", "跳一跳", QtGui.QColor("#38bdf8")),
            ("act:dock", "☀" if docked else "◐", "回桌面" if docked else "去躲边",
             QtGui.QColor("#34d399" if docked else "#fbbf24")),
        ]
        tile_y = r.top() + 86.0
        gap = 8.0
        tw = (inner_w - gap * 2.0) / 3.0
        for i, (key, icon, lbl, col) in enumerate(tiles):
            tr = QtCore.QRectF(r.left() + pad + i * (tw + gap), tile_y, tw, 54.0)
            hov = self._hover_key == key
            c_bg = QtGui.QColor(col)
            c_bg.setAlpha((52 if hov else 22) if dark else (38 if hov else 18))
            c_bd = QtGui.QColor(col)
            c_bd.setAlpha(190 if hov else 68)
            p.setBrush(c_bg)
            p.setPen(QtGui.QPen(c_bd, 1.2 if hov else 0.9))
            p.drawRoundedRect(tr, 14.0, 14.0)

            p.setFont(ui_font(14.0, 700))
            p.setPen(col)
            p.drawText(QtCore.QRectF(tr.left(), tr.top() + 7.0, tr.width(), 22.0),
                       Qt.AlignmentFlag.AlignCenter, icon)
            p.setFont(ui_font(10.5, 600))
            p.setPen(fg)
            p.drawText(QtCore.QRectF(tr.left(), tr.top() + 30.0, tr.width(), 18.0),
                       Qt.AlignmentFlag.AlignCenter, lbl)

        # 7) 中部精简功能列表
        row_y = r.top() + 152.0
        row_h = 33.0
        hover_on = self._hover_enabled()
        items = [
            ("row:expand", "收起面板" if self.island.expanded else "展开面板", "面板", None),
            ("row:hover", "悬停自动展开", None, hover_on),
            ("row:snip", "快捷截图", self._snip_spec(), None),
            ("row:settings", "更多设置…", "›", None),
        ]
        for idx, (key, lbl, badge, toggle_val) in enumerate(items):
            rr = QtCore.QRectF(r.left() + 10.0, row_y + idx * row_h, r.width() - 20.0, row_h - 2.0)
            hov = self._hover_key == key
            if hov:
                p.setBrush(QtGui.QColor(255, 255, 255, 22 if dark else 190))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(rr, 10.0, 10.0)
            p.setFont(ui_font(11.5, 500))
            p.setPen(fg)
            p.drawText(rr.adjusted(10.0, 0.0, -56.0, 0.0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, lbl)
            if toggle_val is not None:
                self._draw_switch(p, rr.right() - 40.0, rr.center().y(), toggle_val, dark)
            elif badge:
                p.setFont(ui_font(10.0, 600))
                p.setPen(fg2)
                p.drawText(rr.adjusted(0.0, 0.0, -10.0, 0.0),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, badge)

        # 分隔微线
        sep_y = r.bottom() - 48.0
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 20 if dark else 26), 1.0))
        p.drawLine(QtCore.QPointF(r.left() + pad, sep_y), QtCore.QPointF(r.right() - pad, sep_y))

        # 8) 底部双键脚栏
        fy = r.bottom() - 40.0
        fw = (inner_w - 8.0) / 2.0
        pass_on = self.island.passthrough()
        foot = [
            ("foot:pass", "穿透：开" if pass_on else "鼠标穿透",
             QtGui.QColor("#38bdf8") if pass_on else fg2, pass_on),
            ("foot:quit", "退出浮屿", QtGui.QColor("#fb7185"), False),
        ]
        for i, (key, lbl, col, active) in enumerate(foot):
            fr = QtCore.QRectF(r.left() + pad + i * (fw + 8.0), fy, fw, 28.0)
            hov = self._hover_key == key
            if hov or active:
                bc = QtGui.QColor(col)
                bc.setAlpha((44 if hov else 28) if dark else (30 if hov else 20))
                p.setBrush(bc)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(fr, 10.0, 10.0)
            p.setFont(ui_font(10.5, 600 if (hov or active) else 500))
            p.setPen(col)
            p.drawText(fr, Qt.AlignmentFlag.AlignCenter, lbl)
        p.end()

    @staticmethod
    def _draw_switch(p: QtGui.QPainter, x: float, cy: float, on: bool, dark: bool) -> None:
        sr = QtCore.QRectF(x, cy - 8.5, 30.0, 17.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#38bdf8") if on else QtGui.QColor(255, 255, 255, 36 if dark else 65))
        p.drawRoundedRect(sr, 8.5, 8.5)
        kx = sr.right() - 8.5 if on else sr.left() + 8.5
        p.setBrush(QtGui.QColor(255, 255, 255))
        p.drawEllipse(QtCore.QPointF(kx, cy), 6.2, 6.2)


# ==============================================================================
# 2. 浮游战术幽灵专属右键菜单（斜切角棱镜 HUD 指令舱）
# ==============================================================================
class GhostMenu(_PetPopupBase):
    """浮游战术幽灵专属右键菜单：45° 斜切棱镜 HUD + 四角光学准星 + 战术指令矩阵。"""

    PANEL_W = 260
    PANEL_H = 340

    def _accent(self) -> QtGui.QColor:
        agent_n = int(getattr(self.island.compact, "agent_count", 0) or 0)
        unread = sum(v for v in self.island.compact.badges.values() if isinstance(v, (int, float)))
        if unread > 0:
            return QtGui.QColor("#f59e0b")
        if agent_n > 0:
            return QtGui.QColor("#34d399")
        return QtGui.QColor("#38bdf8")

    def _rebuild_zones(self) -> None:
        self._zones.clear()
        r = self._panel_rect()
        pad = 14.0
        inner_w = r.width() - pad * 2.0

        # 形态快切条（y = top + 44, h = 26）
        seg_y = r.top() + 44.0
        seg_w = inner_w / 3.0
        for i, fkey in enumerate(("capsule", "pet_spirit", "pet_ghost")):
            self._add_zone(
                f"form:{fkey}",
                QtCore.QRectF(r.left() + pad + i * seg_w, seg_y, seg_w, 26.0),
                lambda k=fkey: self.island.set_form(k),
            )

        # 战术指令三联（y = top + 82, h = 56）
        tile_y = r.top() + 82.0
        gap = 7.0
        tw = (inner_w - gap * 2.0) / 3.0

        def do_scan():
            pet = getattr(self.island, "_pet", None)
            if pet is not None and hasattr(pet, "action_pulse_scan"):
                agent_n = int(getattr(self.island.compact, "agent_count", 0) or 0)
                unread = int(sum(v for v in self.island.compact.badges.values()
                                 if isinstance(v, (int, float))))
                pet.action_pulse_scan(agent_n, unread)
            self.island._kick()

        self._add_zone("cmd:scan", QtCore.QRectF(r.left() + pad, tile_y, tw, 56.0), do_scan)
        self._add_zone("cmd:hud", QtCore.QRectF(r.left() + pad + tw + gap, tile_y, tw, 56.0),
                       self._toggle_expand)
        self._add_zone("cmd:stealth", QtCore.QRectF(r.left() + pad + (tw + gap) * 2.0, tile_y, tw, 56.0),
                       self._toggle_dock)

        # 战术高频行（y = top + 150, row_h = 34）
        row_y = r.top() + 150.0
        row_h = 34.0
        rows = [
            ("row:hover", self._toggle_hover_expand, True),
            ("row:snip", lambda: self._call("snip"), False),
            ("row:pass", self._toggle_passthrough, True),
            ("row:settings", lambda: self._call("settings"), False),
        ]
        for idx, (k, cb, keep) in enumerate(rows):
            self._add_zone(
                k,
                QtCore.QRectF(r.left() + 12.0, row_y + idx * row_h, r.width() - 24.0, row_h - 3.0),
                cb,
                keep_open=keep,
            )

        # 底部指令条（y = bottom - 38, h = 26）
        fy = r.bottom() - 38.0
        fw = (inner_w - 8.0) / 2.0
        self._add_zone("foot:recenter", QtCore.QRectF(r.left() + pad, fy, fw, 26.0),
                       self.island.pet_recenter)
        self._add_zone("foot:quit", QtCore.QRectF(r.left() + pad + fw + 8.0, fy, fw, 26.0),
                       lambda: self._call("quit"))

    def paintEvent(self, e) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = self._panel_rect()
        dark = theme.dark
        accent = self._accent()

        if self._anim < 1.0:
            p.setOpacity(self._anim)
            sc = 0.95 + 0.05 * self._anim
            c = r.center()
            p.translate(c)
            p.scale(sc, sc)
            p.translate(-c)

        chassis = _chamfer_path(r, 12.0)

        # 1) 外投影 + 战术底板
        sp = chassis.translated(0.0, 2.5)
        for wdt, a in ((12, 18 if dark else 10), (6, 26 if dark else 14)):
            p.strokePath(sp, QtGui.QPen(QtGui.QColor(0, 0, 0, a), wdt))

        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        if dark:
            bg.setColorAt(0.0, QtGui.QColor(13, 21, 38, 244))
            bg.setColorAt(1.0, QtGui.QColor(8, 13, 26, 248))
        else:
            bg.setColorAt(0.0, QtGui.QColor(246, 250, 255, 246))
            bg.setColorAt(1.0, QtGui.QColor(232, 240, 250, 246))
        p.fillPath(chassis, bg)

        # 细微全息扫描线纹理
        p.save()
        p.setClipPath(chassis)
        scan = QtGui.QColor(accent)
        scan.setAlpha(11 if dark else 10)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(scan)
        y = r.top() + 4.0
        while y < r.bottom():
            p.drawRect(QtCore.QRectF(r.left(), y, r.width(), 1.0))
            y += 6.0
        p.restore()

        # 2) 外框与四角 L 型战术准星角标
        bd = QtGui.QColor(accent)
        bd.setAlpha(145 if dark else 135)
        p.strokePath(chassis, QtGui.QPen(bd, 1.2))
        self._draw_corner_brackets(p, r, accent)

        fg = QtGui.QColor(236, 244, 255) if dark else QtGui.QColor(15, 23, 42)
        fg2 = QtGui.QColor(142, 162, 192) if dark else QtGui.QColor(71, 85, 105)
        pad = 14.0
        inner_w = r.width() - pad * 2.0

        # 3) 顶部 HUD 抬头
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawPolygon(QtGui.QPolygonF([
            QtCore.QPointF(r.left() + pad + 5.0, r.top() + 18.0),
            QtCore.QPointF(r.left() + pad + 10.0, r.top() + 23.0),
            QtCore.QPointF(r.left() + pad + 5.0, r.top() + 28.0),
            QtCore.QPointF(r.left() + pad, r.top() + 23.0),
        ]))
        mono = QtGui.QFont("Consolas", 9)
        mono.setBold(True)
        p.setFont(mono)
        p.setPen(accent)
        p.drawText(QtCore.QRectF(r.left() + pad + 16.0, r.top() + 13.0, 125.0, 20.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "GHOST // CORE")

        agent_n = int(getattr(self.island.compact, "agent_count", 0) or 0)
        unread = int(sum(v for v in self.island.compact.badges.values() if isinstance(v, (int, float))))
        tag = f"AGT:{agent_n}" if agent_n > 0 else (f"MSG:{unread}" if unread > 0 else "STANDBY")
        p.setPen(fg2)
        p.drawText(QtCore.QRectF(r.right() - pad - 80.0, r.top() + 13.0, 80.0, 20.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, tag)

        # 4) 形态快切条
        seg_rect = QtCore.QRectF(r.left() + pad, r.top() + 44.0, inner_w, 26.0)
        seg_path = _chamfer_path(seg_rect, 5.0)
        p.fillPath(seg_path, QtGui.QColor(255, 255, 255, 10 if dark else 130))
        p.strokePath(seg_path, QtGui.QPen(QtGui.QColor(accent.red(), accent.green(), accent.blue(), 60), 1.0))
        cur_form = self.island.form()
        seg_w = inner_w / 3.0
        for i, (lbl, fkey) in enumerate((("胶囊", "capsule"), ("玻璃灵", "pet_spirit"), ("幽灵", "pet_ghost"))):
            sr = QtCore.QRectF(seg_rect.left() + i * seg_w + 2.0, seg_rect.top() + 2.0, seg_w - 4.0, 22.0)
            active = cur_form == fkey
            hov = self._hover_key == f"form:{fkey}"
            if active or hov:
                ac = QtGui.QColor(accent)
                ac.setAlpha((195 if active else 45) if dark else (210 if active else 35))
                p.fillPath(_chamfer_path(sr, 4.0), ac)
            p.setFont(ui_font(10.0, 700 if active else 500))
            p.setPen(QtGui.QColor(9, 14, 26) if (active and dark) else (QtGui.QColor(255, 255, 255) if active else fg2))
            p.drawText(sr, Qt.AlignmentFlag.AlignCenter, lbl)

        # 5) 战术三联指令矩阵
        docked = self.island.pet_is_docked()
        cmds = [
            ("cmd:scan", "◎", "脉冲扫描"),
            ("cmd:hud", "◫", "收拢装甲" if self.island.expanded else "展开 HUD"),
            ("cmd:stealth", "◨" if docked else "◧", "解除隐匿" if docked else "隐匿边缘"),
        ]
        tile_y = r.top() + 82.0
        gap = 7.0
        tw = (inner_w - gap * 2.0) / 3.0
        for i, (key, icon, lbl) in enumerate(cmds):
            tr = QtCore.QRectF(r.left() + pad + i * (tw + gap), tile_y, tw, 56.0)
            tp = _chamfer_path(tr, 6.0)
            hov = self._hover_key == key
            bg_t = QtGui.QColor(accent)
            bg_t.setAlpha((46 if hov else 18) if dark else (34 if hov else 14))
            bd_t = QtGui.QColor(accent)
            bd_t.setAlpha(215 if hov else 82)
            p.fillPath(tp, bg_t)
            p.strokePath(tp, QtGui.QPen(bd_t, 1.25 if hov else 0.9))

            p.setFont(ui_font(14.5, 700))
            p.setPen(accent)
            p.drawText(QtCore.QRectF(tr.left(), tr.top() + 7.0, tr.width(), 24.0),
                       Qt.AlignmentFlag.AlignCenter, icon)
            p.setFont(ui_font(10.0, 600))
            p.setPen(fg)
            p.drawText(QtCore.QRectF(tr.left(), tr.top() + 32.0, tr.width(), 18.0),
                       Qt.AlignmentFlag.AlignCenter, lbl)

        # 6) 战术高频列表行
        row_y = r.top() + 150.0
        row_h = 34.0
        hover_on = self._hover_enabled()
        pass_on = self.island.passthrough()
        rows = [
            ("row:hover", "悬停展开 HUD", "ON" if hover_on else "OFF", hover_on),
            ("row:snip", "战术截屏", self._snip_spec(), False),
            ("row:pass", "穿透叠加", "PASS" if pass_on else "OFF", pass_on),
            ("row:settings", "系统配置…", "CFG ›", False),
        ]
        for idx, (key, lbl, tag_txt, lit) in enumerate(rows):
            rr = QtCore.QRectF(r.left() + 12.0, row_y + idx * row_h, r.width() - 24.0, row_h - 3.0)
            hov = self._hover_key == key
            if hov:
                hc = QtGui.QColor(accent)
                hc.setAlpha(30 if dark else 24)
                p.fillPath(_chamfer_path(rr, 4.0), hc)
                # 左侧战术亮条
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(accent)
                p.drawRect(QtCore.QRectF(rr.left(), rr.top() + 5.0, 2.5, rr.height() - 10.0))

            p.setFont(ui_font(11.0, 500))
            p.setPen(fg)
            p.drawText(rr.adjusted(10.0, 0.0, -58.0, 0.0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, lbl)

            chip_r = QtCore.QRectF(rr.right() - 52.0, rr.center().y() - 9.0, 44.0, 18.0)
            if lit:
                cc = QtGui.QColor(accent)
                cc.setAlpha(45 if dark else 34)
                p.fillPath(_chamfer_path(chip_r, 3.0), cc)
                p.setPen(accent)
            else:
                p.setPen(fg2)
            p.setFont(mono)
            p.drawText(chip_r, Qt.AlignmentFlag.AlignCenter, tag_txt)

        # 底部分隔线
        sep_y = r.bottom() - 46.0
        p.setPen(QtGui.QPen(QtGui.QColor(accent.red(), accent.green(), accent.blue(), 55), 1.0))
        p.drawLine(QtCore.QPointF(r.left() + pad, sep_y), QtCore.QPointF(r.right() - pad, sep_y))

        # 7) 底部双指令键
        fy = r.bottom() - 38.0
        fw = (inner_w - 8.0) / 2.0
        foot = [
            ("foot:recenter", "召回巡航点", accent),
            ("foot:quit", "关闭浮屿", QtGui.QColor("#fb7185")),
        ]
        for i, (key, lbl, col) in enumerate(foot):
            fr = QtCore.QRectF(r.left() + pad + i * (fw + 8.0), fy, fw, 26.0)
            hov = self._hover_key == key
            if hov:
                bc = QtGui.QColor(col)
                bc.setAlpha(42 if dark else 28)
                p.fillPath(_chamfer_path(fr, 4.0), bc)
            p.setFont(ui_font(10.5, 600 if hov else 500))
            p.setPen(col if hov else (fg2 if i == 0 else col))
            p.drawText(fr, Qt.AlignmentFlag.AlignCenter, lbl)
        p.end()

    @staticmethod
    def _draw_corner_brackets(p: QtGui.QPainter, r: QtCore.QRectF, col: QtGui.QColor) -> None:
        p.save()
        p.setPen(QtGui.QPen(col, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap))
        L = 10.0
        c = 12.0
        # 沿着 45° 斜切角外缘的光学亮棱
        segs = (
            (r.left() + c, r.top(), r.left() + c + L, r.top()),
            (r.left(), r.top() + c, r.left(), r.top() + c + L),
            (r.right() - c - L, r.top(), r.right() - c, r.top()),
            (r.right(), r.top() + c, r.right(), r.top() + c + L),
            (r.left() + c, r.bottom(), r.left() + c + L, r.bottom()),
            (r.left(), r.bottom() - c - L, r.left(), r.bottom() - c),
            (r.right() - c - L, r.bottom(), r.right() - c, r.bottom()),
            (r.right(), r.bottom() - c - L, r.right(), r.bottom() - c),
        )
        for x0, y0, x1, y1 in segs:
            p.drawLine(QtCore.QPointF(x0, y0), QtCore.QPointF(x1, y1))
        p.restore()


# ==============================================================================
# 3. 顶边胶囊专属右键菜单（流光液态玻璃 + 10 色主题色珠板 + 高频实用矩阵）
# ==============================================================================
_THEME_SWATCH_COLORS: dict[str, tuple[str, str]] = {
    "auto": ("#f8fafc", "#1e293b"),
    "light": ("#ffffff", "#cbd5e1"),
    "dark": ("#334155", "#0f172a"),
    "rouge": ("#ff7ca2", "#111116"),
    "sky": ("#32abfd", "#f7efe1"),
    "twilight": ("#6d38a8", "#d96548"),
    "aurora": ("#40c8b4", "#b4a0e6"),
    "coral": ("#ff8c78", "#ffdcb4"),
    "ink": ("#3b82f6", "#0f1c33"),
    "custom": ("#38bdf8", "#f472b6"),
}

_THEME_LABEL_MAP = dict(THEME_NAMES)


class CapsuleMenu(_PetPopupBase):
    """顶边胶囊专属右键菜单：鼠标微光跟随 + 真实渐变主题色珠板 + 高频快捷矩阵。"""

    PANEL_W = 286
    PANEL_H = 404

    def _tracks_cursor_glow(self) -> bool:
        return not self._reduce_motion

    def _apply_theme(self, mode: str) -> None:
        cfg.set("island.theme", mode)
        theme.set_mode(mode)
        self.island.update()
        self.update()

    def _rebuild_zones(self) -> None:
        self._zones.clear()
        r = self._panel_rect()
        pad = 14.0
        inner_w = r.width() - pad * 2.0

        # 1) 顶部三段形态快切（y = top + 44, h = 28）
        seg_w = inner_w / 3.0
        for i, fkey in enumerate(("capsule", "pet_spirit", "pet_ghost")):
            self._add_zone(
                f"form:{fkey}",
                QtCore.QRectF(r.left() + pad + i * seg_w, r.top() + 44.0, seg_w, 28.0),
                lambda k=fkey: self.island.set_form(k),
            )

        # 2) 三联彩色高频操作卡（y = top + 82, h = 56）：快捷截图 / 常驻展开 / 极简细边
        tile_y = r.top() + 82.0
        gap = 8.0
        tw = (inner_w - gap * 2.0) / 3.0

        def toggle_pin_mode():
            nxt = "hover" if self.island.expand_mode() == "always" else "always"
            self.island.set_expand_mode(nxt)

        self._add_zone("tile:snip", QtCore.QRectF(r.left() + pad, tile_y, tw, 56.0),
                       lambda: self._call("snip"))
        self._add_zone("tile:pin", QtCore.QRectF(r.left() + pad + tw + gap, tile_y, tw, 56.0),
                       toggle_pin_mode, keep_open=True)
        self._add_zone(
            "tile:strip",
            QtCore.QRectF(r.left() + pad + (tw + gap) * 2.0, tile_y, tw, 56.0),
            lambda: self.island.set_edge_strip(not self.island.edge_strip),
            keep_open=True,
        )

        # 3) 10 颗实时主题色珠板（y = top + 166, h = 28，一排 10 颗圆润琉璃色珠）
        sw_y = r.top() + 166.0
        n_sw = len(THEME_NAMES)
        step = inner_w / max(1, n_sw)
        for i, (tkey, _) in enumerate(THEME_NAMES):
            cx = r.left() + pad + step * (i + 0.5)
            self._add_zone(
                f"theme:{tkey}",
                QtCore.QRectF(cx - step * 0.5, sw_y - 2.0, step, 28.0),
                lambda m=tkey: self._apply_theme(m),
                keep_open=True,
            )

        # 4) 收起态视图（y = top + 220, h = 26）
        def set_view(v: str):
            cfg.set("island.compact_view", v)
            self.island.compact.set_view(v)
            self.island._kick()

        for i, vkey in enumerate(("clock", "pet", "music")):
            self._add_zone(
                f"view:{vkey}",
                QtCore.QRectF(r.left() + pad + i * seg_w, r.top() + 220.0, seg_w, 26.0),
                lambda v=vkey: set_view(v),
                keep_open=True,
            )

        # 5) 停靠位置固定（y = top + 270, h = 26）：自由 / 上 / 下 / 左 / 右
        pos_w = inner_w / 5.0
        for i, pkey in enumerate(("free", "top", "bottom", "left", "right")):
            self._add_zone(
                f"pos:{pkey}",
                QtCore.QRectF(r.left() + pad + i * pos_w, r.top() + 270.0, pos_w, 26.0),
                lambda pv=pkey: self.island.set_position_preset(pv),
                keep_open=True,
            )

        # 6) 实用状态开关三芯片（y = top + 308, h = 30）：鼠标穿透 / 参与截图 / 长关锁
        chip_y = r.top() + 308.0
        cw = (inner_w - 12.0) / 3.0
        self._add_zone("chip:pass", QtCore.QRectF(r.left() + pad, chip_y, cw, 30.0),
                       self._toggle_passthrough, keep_open=True)
        self._add_zone(
            "chip:cap",
            QtCore.QRectF(r.left() + pad + cw + 6.0, chip_y, cw, 30.0),
            lambda: self.island.set_capture_visible(not self.island.capture_visible()),
            keep_open=True,
        )
        self._add_zone(
            "chip:never",
            QtCore.QRectF(r.left() + pad + (cw + 6.0) * 2.0, chip_y, cw, 30.0),
            lambda: self.island.set_expand_mode("hover" if self.island.expand_mode() == "never" else "never"),
            keep_open=True,
        )

        # 7) 底部三键脚栏（y = bottom - 40, h = 28）：更多设置 / 重载配置 / 退出浮屿
        fy = r.bottom() - 40.0
        fw = (inner_w - 12.0) / 3.0
        self._add_zone("foot:settings", QtCore.QRectF(r.left() + pad, fy, fw, 28.0),
                       lambda: self._call("settings"))
        self._add_zone("foot:reload", QtCore.QRectF(r.left() + pad + fw + 6.0, fy, fw, 28.0),
                       lambda: self._call("reload"))
        self._add_zone("foot:quit", QtCore.QRectF(r.left() + pad + (fw + 6.0) * 2.0, fy, fw, 28.0),
                       lambda: self._call("quit"))

    def paintEvent(self, e) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = self._panel_rect()
        rad = 22.0
        dark = theme.dark
        accent = QtGui.QColor(theme.on_color())
        glow_c = QtGui.QColor(theme.glow())

        if self._anim < 1.0:
            p.setOpacity(self._anim)
            sc = 0.94 + 0.06 * self._anim
            c = r.center()
            p.translate(c)
            p.scale(sc, sc)
            p.translate(-c)

        card_path = QtGui.QPainterPath()
        card_path.addRoundedRect(r, rad, rad)

        # 1) 柔和多层投影
        sp = card_path.translated(0.0, 3.0)
        for wdt, a in ((16, 14 if dark else 8), (9, 22 if dark else 12), (3, 30 if dark else 16)):
            p.strokePath(sp, QtGui.QPen(QtGui.QColor(0, 0, 0, a), wdt))

        # 2) 主题实时联动的液态玻璃底（切主题瞬间菜单材质同步换肤）
        base_bg = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        if dark:
            base_bg.setColorAt(0.0, QtGui.QColor(22, 26, 38, 242))
            base_bg.setColorAt(1.0, QtGui.QColor(13, 16, 26, 246))
        else:
            base_bg.setColorAt(0.0, QtGui.QColor(255, 255, 255, 246))
            base_bg.setColorAt(1.0, QtGui.QColor(244, 247, 253, 246))
        p.fillPath(card_path, base_bg)

        p.save()
        p.setClipPath(card_path)

        # 叠加当前主题的柔和氛围染色（让晴空/极光/暮光/胭脂/珊瑚各有鲜明气场）
        p.setOpacity(0.32 if dark else 0.24)
        p.fillRect(r, theme.tint_brush(r))
        p.setOpacity(1.0)

        # 顶部液态玻璃弯月面高光
        top_sheen = QtGui.QLinearGradient(r.topLeft(), QtCore.QPointF(r.left(), r.top() + 74.0))
        top_sheen.setColorAt(0.0, QtGui.QColor(255, 255, 255, 36 if dark else 145))
        top_sheen.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
        p.fillRect(QtCore.QRectF(r.left(), r.top(), r.width(), 74.0), top_sheen)

        # 鼠标跟随漫反射微光（光标划过玻璃时真实泛光）
        if self._hover_pt is not None and r.contains(self._hover_pt):
            mg = QtGui.QRadialGradient(self._hover_pt, 110.0)
            m0 = QtGui.QColor(accent)
            m0.setAlpha(46 if dark else 28)
            m1 = QtGui.QColor(accent)
            m1.setAlpha(0)
            mg.setColorAt(0.0, m0)
            mg.setColorAt(1.0, m1)
            if dark:
                p.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Plus)
            p.fillRect(r, mg)
            p.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_SourceOver)

        # 底部标志性胶囊呼吸光带（与胶囊远侧呼吸灯遥相呼应）
        bot_g = QtGui.QLinearGradient(QtCore.QPointF(r.left(), r.bottom()), QtCore.QPointF(r.left(), r.bottom() - 44.0))
        bg0 = QtGui.QColor(glow_c)
        bg0.setAlpha(68 if dark else 54)
        bg1 = QtGui.QColor(glow_c)
        bg1.setAlpha(0)
        bot_g.setColorAt(0.0, bg0)
        bot_g.setColorAt(1.0, bg1)
        if dark:
            p.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Plus)
        p.fillRect(QtCore.QRectF(r.left(), r.bottom() - 44.0, r.width(), 44.0), bot_g)
        p.restore()

        # 3) 双层玻璃菲涅尔高光轮廓（外暗线 + 主题渐变亮边）
        p.strokePath(card_path, QtGui.QPen(theme.outline(), 1.4))
        rim = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        c_r1 = QtGui.QColor(theme.rim_top())
        c_r1.setAlpha(max(c_r1.alpha(), 150 if dark else 190))
        c_r2 = QtGui.QColor(accent)
        c_r2.setAlpha(145 if dark else 115)
        rim.setColorAt(0.0, c_r1)
        rim.setColorAt(0.55, c_r2)
        rim.setColorAt(1.0, QtGui.QColor(glow_c.red(), glow_c.green(), glow_c.blue(), 135))
        p.strokePath(card_path, QtGui.QPen(QtGui.QBrush(rim), 1.35))

        fg = theme.text(0.96)
        fg2 = theme.text2()
        pad = 14.0
        inner_w = r.width() - pad * 2.0

        # 4) 顶部身份栏（带外发光的迷你液态胶囊标 + 标题 + 停靠边胶囊）
        cap_c = QtCore.QPointF(r.left() + pad + 10.0, r.top() + 23.0)
        cg = QtGui.QRadialGradient(cap_c, 13.0)
        cg0 = QtGui.QColor(accent)
        cg0.setAlpha(145)
        cg1 = QtGui.QColor(accent)
        cg1.setAlpha(0)
        cg.setColorAt(0.0, cg0)
        cg.setColorAt(1.0, cg1)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(cg)
        p.drawEllipse(cap_c, 13.0, 9.0)
        p.setBrush(accent)
        p.drawRoundedRect(QtCore.QRectF(r.left() + pad, r.top() + 18.5, 20.0, 9.0), 4.5, 4.5)

        p.setFont(ui_font(12.5, 700))
        p.setPen(fg)
        p.drawText(QtCore.QRectF(r.left() + pad + 26.0, r.top() + 11.0, 128.0, 24.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "浮屿 FloatIsle")

        edge_cn = {"top": "顶边", "bottom": "底边", "left": "左边", "right": "右边"}.get(
            getattr(self.island, "edge", "top"), "顶边"
        )
        badge_txt = f"{edge_cn}·细边" if self.island.edge_strip else f"{edge_cn}胶囊"
        pill_r = QtCore.QRectF(r.right() - pad - 66.0, r.top() + 14.0, 66.0, 19.0)
        bp = QtGui.QColor(accent)
        bp.setAlpha(38 if dark else 28)
        p.setBrush(bp)
        p.drawRoundedRect(pill_r, 9.5, 9.5)
        p.setFont(ui_font(9.5, 600))
        p.setPen(accent)
        p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, badge_txt)

        # 5) 三段形态快切
        self._draw_seg(
            p, QtCore.QRectF(r.left() + pad, r.top() + 44.0, inner_w, 28.0),
            [("胶囊", "capsule"), ("玻璃灵", "pet_spirit"), ("幽灵", "pet_ghost")],
            self.island.form(), "form", accent, fg, fg2, dark,
        )

        # 6) 三联彩色发光快捷大卡：快捷截图 / 常驻展开 / 极简细边
        tile_y = r.top() + 82.0
        gap = 8.0
        tw = (inner_w - gap * 2.0) / 3.0
        pin_on = self.island.expand_mode() == "always"
        strip_on = bool(self.island.edge_strip)
        tiles = [
            ("tile:snip", "✂", f"截图 {self._snip_spec()}", QtGui.QColor("#38bdf8"), False),
            ("tile:pin", "📌" if pin_on else "◎", "常驻展开" if pin_on else "悬停展开",
             QtGui.QColor("#a78bfa"), pin_on),
            ("tile:strip", "◧", "细边：开" if strip_on else "极简细边",
             QtGui.QColor("#34d399"), strip_on),
        ]
        for i, (key, icon, lbl, col, active) in enumerate(tiles):
            tr = QtCore.QRectF(r.left() + pad + i * (tw + gap), tile_y, tw, 56.0)
            hov = self._hover_key == key
            c_bg = QtGui.QColor(col)
            c_bg.setAlpha((64 if active else (48 if hov else 22)) if dark else (46 if active else (34 if hov else 18)))
            c_bd = QtGui.QColor(col)
            c_bd.setAlpha(225 if (active or hov) else 72)
            p.setBrush(c_bg)
            p.setPen(QtGui.QPen(c_bd, 1.35 if (active or hov) else 0.9))
            p.drawRoundedRect(tr, 14.0, 14.0)

            p.setFont(ui_font(14.5, 700))
            p.setPen(col)
            p.drawText(QtCore.QRectF(tr.left(), tr.top() + 7.0, tr.width(), 22.0),
                       Qt.AlignmentFlag.AlignCenter, icon)
            p.setFont(ui_font(10.0, 600))
            p.setPen(fg)
            p.drawText(QtCore.QRectF(tr.left(), tr.top() + 31.0, tr.width(), 18.0),
                       Qt.AlignmentFlag.AlignCenter, lbl)

        # 7) 10 颗实时主题琉璃色珠板（悬停预告名称，点击原地即时换肤）
        cur_theme = str(cfg.get("island.theme", "auto") or "auto")
        hov_theme = self._hover_key.split(":", 1)[1] if self._hover_key.startswith("theme:") else ""
        show_theme_lbl = _THEME_LABEL_MAP.get(hov_theme or cur_theme, cur_theme)

        p.setFont(ui_font(10.0, 600))
        p.setPen(fg2)
        p.drawText(QtCore.QRectF(r.left() + pad + 2.0, r.top() + 148.0, 80.0, 15.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "主题配色")
        p.setPen(accent)
        p.drawText(QtCore.QRectF(r.right() - pad - 110.0, r.top() + 148.0, 110.0, 15.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, show_theme_lbl)

        sw_y = r.top() + 178.0
        n_sw = len(THEME_NAMES)
        step = inner_w / max(1, n_sw)
        for i, (tkey, _) in enumerate(THEME_NAMES):
            cx = r.left() + pad + step * (i + 0.5)
            is_cur = cur_theme == tkey
            is_hov = hov_theme == tkey
            rad_sw = 9.4 if is_hov else (8.6 if is_cur else 7.6)
            c1, c2 = _THEME_SWATCH_COLORS.get(tkey, ("#38bdf8", "#a78bfa"))

            if is_cur or is_hov:
                ring_c = QtGui.QColor(accent if is_cur else c1)
                ring_c.setAlpha(235 if is_cur else 180)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QtGui.QPen(ring_c, 1.6))
                p.drawEllipse(QtCore.QPointF(cx, sw_y), rad_sw + 2.6, rad_sw + 2.6)

            if tkey == "custom":
                sg = QtGui.QConicalGradient(QtCore.QPointF(cx, sw_y), 30.0)
                sg.setColorAt(0.0, QtGui.QColor("#38bdf8"))
                sg.setColorAt(0.33, QtGui.QColor("#f472b6"))
                sg.setColorAt(0.66, QtGui.QColor("#facc15"))
                sg.setColorAt(1.0, QtGui.QColor("#38bdf8"))
                p.setBrush(sg)
            elif tkey == "auto":
                sg = QtGui.QLinearGradient(cx - rad_sw, sw_y - rad_sw, cx + rad_sw, sw_y + rad_sw)
                sg.setColorAt(0.0, QtGui.QColor(c1))
                sg.setColorAt(0.49, QtGui.QColor(c1))
                sg.setColorAt(0.51, QtGui.QColor(c2))
                sg.setColorAt(1.0, QtGui.QColor(c2))
                p.setBrush(sg)
            else:
                sg = QtGui.QLinearGradient(cx - rad_sw, sw_y - rad_sw, cx + rad_sw, sw_y + rad_sw)
                sg.setColorAt(0.0, QtGui.QColor(c1))
                sg.setColorAt(1.0, QtGui.QColor(c2))
                p.setBrush(sg)

            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 145 if dark else 210), 0.9))
            p.drawEllipse(QtCore.QPointF(cx, sw_y), rad_sw, rad_sw)

        # 8) 收起态视图 + 停靠位置固定（两排紧凑快控）
        p.setFont(ui_font(10.0, 600))
        p.setPen(fg2)
        p.drawText(QtCore.QRectF(r.left() + pad + 2.0, r.top() + 202.0, 90.0, 15.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "收起态视图")
        cur_view = str(getattr(self.island.compact, "view", "clock") or "clock")
        self._draw_seg(
            p, QtCore.QRectF(r.left() + pad, r.top() + 220.0, inner_w, 26.0),
            [("时钟", "clock"), ("小形象", "pet"), ("音乐", "music")],
            cur_view, "view", accent, fg, fg2, dark,
        )

        p.setFont(ui_font(10.0, 600))
        p.setPen(fg2)
        p.drawText(QtCore.QRectF(r.left() + pad + 2.0, r.top() + 252.0, 90.0, 15.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "停靠位置")
        self._draw_seg(
            p, QtCore.QRectF(r.left() + pad, r.top() + 270.0, inner_w, 26.0),
            [("自由", "free"), ("上", "top"), ("下", "bottom"), ("左", "left"), ("右", "right")],
            self.island.position_preset, "pos", accent, fg, fg2, dark,
        )

        # 9) 实用三开关芯片：鼠标穿透 / 参与截图 / 长关锁
        chip_y = r.top() + 308.0
        cw = (inner_w - 12.0) / 3.0
        pass_on = self.island.passthrough()
        cap_on = self.island.capture_visible()
        never_on = self.island.expand_mode() == "never"
        chips = [
            ("chip:pass", "穿透·开" if pass_on else "鼠标穿透", pass_on, QtGui.QColor("#38bdf8")),
            ("chip:cap", "截图·显" if cap_on else "截图·隐", cap_on, QtGui.QColor("#34d399")),
            ("chip:never", "已长关" if never_on else "长关锁", never_on, QtGui.QColor("#f59e0b")),
        ]
        for i, (key, lbl, active, col) in enumerate(chips):
            cr = QtCore.QRectF(r.left() + pad + i * (cw + 6.0), chip_y, cw, 30.0)
            hov = self._hover_key == key
            bg_c = QtGui.QColor(col) if (active or hov) else QtGui.QColor(255, 255, 255)
            bg_c.setAlpha((52 if active else (30 if hov else 12)) if dark else (38 if active else (24 if hov else 140)))
            bd_c = QtGui.QColor(col) if (active or hov) else QtGui.QColor(255, 255, 255)
            bd_c.setAlpha(185 if active else (115 if hov else (22 if dark else 180)))
            p.setBrush(bg_c)
            p.setPen(QtGui.QPen(bd_c, 1.1 if active else 0.9))
            p.drawRoundedRect(cr, 10.0, 10.0)
            p.setFont(ui_font(10.0, 600 if active else 500))
            p.setPen(col if active else (fg if hov else fg2))
            p.drawText(cr, Qt.AlignmentFlag.AlignCenter, lbl)

        # 底部分隔微线
        sep_y = r.bottom() - 48.0
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 22 if dark else 30), 1.0))
        p.drawLine(QtCore.QPointF(r.left() + pad, sep_y), QtCore.QPointF(r.right() - pad, sep_y))

        # 10) 底部三键脚栏：更多设置 / 重载配置 / 退出浮屿
        fy = r.bottom() - 40.0
        fw = (inner_w - 12.0) / 3.0
        foot = [
            ("foot:settings", "更多设置", fg),
            ("foot:reload", "重载配置", fg2),
            ("foot:quit", "退出浮屿", QtGui.QColor("#fb7185")),
        ]
        for i, (key, lbl, col) in enumerate(foot):
            fr = QtCore.QRectF(r.left() + pad + i * (fw + 6.0), fy, fw, 28.0)
            hov = self._hover_key == key
            if hov:
                bc = QtGui.QColor(col)
                bc.setAlpha(38 if dark else 26)
                p.setBrush(bc)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(fr, 10.0, 10.0)
            p.setFont(ui_font(10.5, 600 if hov else 500))
            p.setPen(fg if (hov and i == 1) else col)
            p.drawText(fr, Qt.AlignmentFlag.AlignCenter, lbl)
        p.end()

    def _draw_seg(
        self,
        p: QtGui.QPainter,
        rect: QtCore.QRectF,
        options: list[tuple[str, str]],
        current: str,
        prefix: str,
        accent: QtGui.QColor,
        fg: QtGui.QColor,
        fg2: QtGui.QColor,
        dark: bool,
    ) -> None:
        rad = rect.height() / 2.0
        p.setBrush(QtGui.QColor(255, 255, 255, 13 if dark else 145))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 22 if dark else 185), 1.0))
        p.drawRoundedRect(rect, rad, rad)
        seg_w = rect.width() / max(1, len(options))
        for i, (lbl, val) in enumerate(options):
            sr = QtCore.QRectF(rect.left() + i * seg_w + 2.0, rect.top() + 2.0, seg_w - 4.0, rect.height() - 4.0)
            active = current == val
            hov = self._hover_key == f"{prefix}:{val}"
            if active:
                ac = QtGui.QColor(accent)
                ac.setAlpha(215 if dark else 225)
                p.setBrush(ac)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(sr, sr.height() / 2.0, sr.height() / 2.0)
                p.setPen(QtGui.QColor(theme.on_fg()))
            else:
                if hov:
                    p.setBrush(QtGui.QColor(255, 255, 255, 22 if dark else 185))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(sr, sr.height() / 2.0, sr.height() / 2.0)
                p.setPen(fg if hov else fg2)
            p.setFont(ui_font(10.5, 600 if active else 500))
            p.drawText(sr, Qt.AlignmentFlag.AlignCenter, lbl)


def create_pet_menu(island, actions: dict[str, Callable], parent=None) -> _PetPopupBase | None:
    """按当前浮窗形态构造专属自绘右键菜单（胶囊 / 液态玻璃灵 / 浮游幽灵全覆盖）。"""
    form = island.form()
    if form == "pet_spirit":
        return SpiritMenu(island, actions, parent)
    if form == "pet_ghost":
        return GhostMenu(island, actions, parent)
    if form == "capsule":
        return CapsuleMenu(island, actions, parent)
    return None
