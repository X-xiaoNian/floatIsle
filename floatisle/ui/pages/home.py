# -*- coding: utf-8 -*-
"""主页（正在播放 + 快捷操作 + 自定义启动器）与消息页（QQ / 微信 / 邮件提醒）。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import datetime
import os
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.bg import launch
from ...core.config import cfg, expand
from ...services.favicon import (cached_image, cached_site, fetch_image_async, fetch_site_async,
                                 is_web, site_of)
from ...services.notify import mail_preview, mail_subject
from ..anim import Spring, clamp
from ..icons import any_pixmap, is_dark, load_icon, load_image
from ..theme import KIND_COLORS, G, W, icon_font, theme, ui_font
from ..widgets import (Card, Hoverable, IconButton, Label, LineEdit, PillButton, ScrollArea, Segmented,
                       Themed, draw_focus_ring, fmt_bytes, fmt_time, glyph_pixmap, hbox, painter,
                       rounded_pixmap, vbox)
from .base import Page

Qt = QtCore.Qt

# 主页形象的绘制节流三档（G6.0 §6.6：展开主页静置实测 14.09% → ~1%）
PET_FRAME_MS = 16      # 逐帧档：交互 / 表情动画 / 弹簧运动
PET_DRIFT_MS = 50      # 东张西望档：视线慢漂移 ≤8 px/s，50ms 采样肉眼无差
PET_IDLE_MS = 100      # 静止心跳档：只负责眨眼 / 困倦这类低频推进


# ======================================================================== 播放卡片
def scrub_seconds(x: float, width: float, duration: float) -> float:
    if width <= 0 or duration <= 0:
        return 0.0
    return clamp(x / width, 0.0, 1.0) * duration


class Progress(QtWidgets.QWidget, Themed):
    """线性进度：3px 细线 + 上下共 12px 可拖命中带。"""
    seek = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(20)
        self.pos_ = 0.0
        self.dur = 0.0
        self.stamp = 0.0
        self.playing = False
        self.hover = 0.0
        self.accent: QtGui.QColor | None = None
        self.dragging = False
        self.drag_x = 0.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hook_theme()

    def set_state(self, m: dict):
        self.pos_ = float(m.get("position") or 0)
        self.dur = float(m.get("duration") or 0)
        self.stamp = float(m.get("stamp") or time.monotonic())
        self.playing = bool(m.get("playing"))
        self.update()

    def set_accent(self, c: QtGui.QColor | None):
        self.accent = c
        self.update()

    def current(self) -> float:
        p = self.pos_ + ((time.monotonic() - self.stamp) if self.playing else 0)
        return clamp(p, 0, self.dur) if self.dur else p

    def mousePressEvent(self, e):
        if self.dur > 0:
            self.dragging = True
            self.drag_x = e.position().x()
            self.update()
            e.accept()
            return
        e.ignore()

    def mouseMoveEvent(self, e):
        if self.dragging:
            self.drag_x = e.position().x()
            self.update()
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if not self.dragging:
            return
        self.dragging = False
        self.seek.emit(scrub_seconds(self.drag_x, self.width(), self.dur))
        self.update()
        e.accept()

    def enterEvent(self, e):
        self.hover = 1.0
        self.update()

    def leaveEvent(self, e):
        self.hover = 0.0
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        y = 5.0
        th = 3.0 + 2.0 * self.hover
        tr = QtCore.QRectF(0, y - th / 2, r.width(), th)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(tr, th / 2, th / 2)
        if self.dragging:
            cur = scrub_seconds(self.drag_x, r.width(), self.dur)
        else:
            cur = self.current()
        if self.dur > 0:
            col = QtGui.QColor(self.accent or theme.text(0.9))
            p.setBrush(col)
            p.drawRoundedRect(QtCore.QRectF(0, y - th / 2, max(th, r.width() * cur / self.dur), th),
                              th / 2, th / 2)
            if self.hover > 0.01 or self.dragging:
                x = r.width() * cur / self.dur
                p.drawEllipse(QtCore.QPointF(x, y), 3.5, 3.5)
        p.setFont(ui_font(10.5, num=True))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(0, 8, 60, 12), Qt.AlignmentFlag.AlignLeft, fmt_time(cur))
        if self.dur > 0:
            p.drawText(QtCore.QRectF(r.width() - 60, 8, 60, 12), Qt.AlignmentFlag.AlignRight,
                       fmt_time(self.dur))
        draw_focus_ring(self, p, r.adjusted(0, 0, 0, -1), 6)


class AlbumView(QtWidgets.QWidget, Themed):
    """封面 + 身后探出的静态黑胶；仅切歌时淡化、播放/暂停时落位一次。"""
    COVER = 76

    def __init__(self, size: int = COVER, parent=None):
        super().__init__(parent)
        self.size_ = size
        self.setFixedSize(size + 12, size + 12)
        self.pm: QtGui.QPixmap | None = None
        self.old_pm: QtGui.QPixmap | None = None
        self.glow = QtGui.QColor(255, 255, 255, 0)
        self.playing = False
        self.h = 0.0
        self.fade = Spring(1.0, 650, 0.9, 0.01)
        self.settle = Spring(1.0, 600, 0.8, 0.01)
        self.fade_timer = QtCore.QTimer(self, interval=16, timeout=self._fade_tick)
        self.settle_timer = QtCore.QTimer(self, interval=16, timeout=self._settle_tick)
        self._hook_theme()

    def _reduce(self) -> bool:
        return bool(cfg.get("island.living.life.reduce_motion"))

    def set_pixmap(self, pm, glow: QtGui.QColor | None):
        self.glow = glow or QtGui.QColor(255, 255, 255, 0)
        if pm is None:
            self.pm = self.old_pm = None
            self.fade_timer.stop()
            self.fade.snap(1.0)
            self.update()
            return
        if pm is not self.pm:
            if self.pm is not None and not self._reduce():
                self.old_pm = self.pm
                self.fade.snap(0.0)
                self.fade.to(1.0, 650, 0.9)
                self.fade_timer.start()
            else:
                self.old_pm = None
                self.fade.snap(1.0)
                self.fade_timer.stop()
            self.pm = pm
        self.update()

    def _fade_tick(self):
        self.fade.step(0.016)
        self.update()
        if self.fade.rest:
            self.old_pm = None
            self.fade_timer.stop()

    def set_playing(self, on: bool):
        on = bool(on)
        if on == self.playing:
            return
        self.playing = on
        if self._reduce():
            self.settle_timer.stop()
            self.settle.snap(1.0)
        else:
            self.settle.snap(0.0)
            self.settle.to(1.0, 600, 0.8)
            self.settle_timer.start()
        self.update()

    def _settle_tick(self):
        self.settle.step(0.016)
        self.update()
        if self.settle.rest:
            self.settle_timer.stop()

    def _cover_rect(self) -> QtCore.QRectF:
        s = 1.0 + 0.035 * self.h
        w = self.size_ * s
        r = QtCore.QRectF(0, 0, w, w)
        r.moveCenter(QtCore.QPointF(self.width() / 2 - 2, self.height() / 2 - 2.5 * self.h))
        return r

    def paintEvent(self, e):
        p = painter(self)
        cr = self._cover_rect()
        # 黑胶：静态，只有播放/暂停切换时落位一次
        vc = QtCore.QPointF(cr.center().x() + cr.width() * 0.12 + 3 * (1 - self.settle.x),
                            cr.center().y() - 1)
        vr = self.size_ / 2 - 2
        p.save()
        p.translate(vc)
        p.rotate((1 - self.settle.x) * -8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#141416"))
        p.drawEllipse(QtCore.QPointF(0, 0), vr, vr)
        for k, a in ((0.82, 24), (0.6, 18), (0.38, 12)):
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, a), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QtCore.QPointF(0, 0), vr * k, vr * k)
        label = QtGui.QColor(self.glow if self.glow.isValid() else theme.text(0.4))
        label.setAlpha(190)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(label)
        p.drawEllipse(QtCore.QPointF(0, 0), 7, 7)
        p.setBrush(QtGui.QColor("#141416"))
        p.drawEllipse(QtCore.QPointF(0, 0), 1.6, 1.6)
        p.restore()
        # 封面柔光
        if self.h > 0.01 and self.glow.alpha():
            g = QtGui.QRadialGradient(cr.center() + QtCore.QPointF(0, 6), cr.width() * 0.8)
            c1 = QtGui.QColor(self.glow)
            c1.setAlpha(round(150 * self.h))
            c2 = QtGui.QColor(self.glow)
            c2.setAlpha(0)
            g.setColorAt(0, c1)
            g.setColorAt(1, c2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawEllipse(cr.adjusted(-10, -6, 10, 14))
        if self.pm is None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.card(1.6))
            p.drawRoundedRect(cr, 18, 18)
            p.setFont(icon_font(30))
            p.setPen(theme.text(0.6))
            p.drawText(cr, Qt.AlignmentFlag.AlignCenter, G.MUSIC)
            return
        if self.old_pm is not None:
            p.setOpacity(1.0 - clamp(self.fade.x, 0.0, 1.0))
            p.drawPixmap(cr.toRect(), self.old_pm)
        p.setOpacity(clamp(self.fade.x, 0.0, 1.0))
        p.drawPixmap(cr.toRect(), self.pm)
        p.setOpacity(1.0)


class MediaCard(Card):
    accent_changed = QtCore.Signal(QtGui.QColor)

    def __init__(self, ctx, parent=None):
        super().__init__(parent, 20)
        self.ctx = ctx
        self.accent = theme.accent
        self.album = AlbumView()
        self._hov = Spring(0, 420, 1.0, 0.004)
        self._ht = QtCore.QTimer(self, interval=16, timeout=self._hover_tick)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.title = Label("未在播放", 15, W.DemiBold)
        self.artist = Label("", 12, level=2)
        self.prog = Progress()
        self.prev = IconButton(G.PREV, 30, 13, "上一首")
        self.play = IconButton(G.PLAY, 34, 16, "播放 / 暂停", filled=True, morph=True)
        self.next = IconButton(G.NEXT, 30, 13, "下一首")
        self.play.color = self.accent
        self.play.active = True
        self.prev.clicked.connect(lambda: ctx.media.prev())
        self.next.clicked.connect(lambda: ctx.media.next())
        self.play.clicked.connect(lambda: ctx.media.play_pause())
        self.prog.seek.connect(lambda s: ctx.media.seek(s))
        meta = vbox(None, self.title, self.artist, None, spacing=2)
        self.setLayout(vbox(hbox(self.album, meta, spacing=8), self.prog,
                            hbox(None, self.prev, self.play, self.next, None, spacing=8),
                            spacing=2, margins=(10, 5, 10, 5)))
        self._tick = QtCore.QTimer(self, interval=500, timeout=self.prog.update)
        self._set_cover(None)

    # --- 悬停动画 ---
    def enterEvent(self, e):
        self._hov.to(1.0, 420, 0.9)
        self._ht.start()

    def leaveEvent(self, e):
        self._hov.to(0.0, 260, 1.0)
        self._ht.start()

    def _hover_tick(self):
        self._hov.step(0.016)
        h = max(0.0, self._hov.x)
        self.album.h = h
        self.album.update()
        self.prog.hover = h
        self.prog.update()
        self.update()
        if self._hov.rest:
            self._ht.stop()

    def paintEvent(self, e):
        """不画独立背景，直接嵌在灵动岛玻璃上。"""
        return

    def _set_cover(self, img):
        px = None
        glow = QtGui.QColor(255, 255, 255, 0)
        accent = theme.accent
        if img is not None:
            q = img if isinstance(img, QtGui.QImage) else img.toImage()
            sample = q.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio,
                              Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0)
            h, s_, v, _ = sample.getHsv()
            glow = QtGui.QColor.fromHsv(max(0, h), min(255, int(s_ * 1.4) + 40), max(170, v))
            accent = QtGui.QColor.fromHsv(max(0, h), min(255, max(90, int(s_ * 1.15))),
                                          max(175, v))
            px = rounded_pixmap(img, self.album.size_, 14)
        self.accent = accent
        self.prog.set_accent(accent)
        self.play.color = accent
        self.play.update()
        self.album.set_pixmap(px, glow)
        self.accent_changed.emit(accent)

    def set_cover(self, img):
        self._set_cover(img)

    def set_media(self, m: dict):
        has = bool(m.get("has_session") and m.get("title"))
        self.title.setText(m.get("title") or "未在播放")
        self.artist.setText(m.get("artist") or "")
        self.play.set_glyph(G.PAUSE if m.get("playing") else G.PLAY)
        self.album.set_playing(bool(m.get("playing")))
        self.prog.set_state(m)
        self.prog.setVisible(True)
        self.prog.setEnabled(has and (m.get("duration") or 0) > 0)
        if m.get("playing"):
            self._tick.start()
        else:
            self._tick.stop()


# ======================================================================== 系统状态栏
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def fmt_clock(ts=None) -> str:
    return time.strftime("%H:%M", time.localtime(ts) if ts is not None else time.localtime())


def fmt_weekday(ts=None) -> str:
    t = time.localtime(ts) if ts is not None else time.localtime()
    return WEEKDAYS[t.tm_wday]


def fmt_cpu(v) -> str:
    return f"CPU {round(float(v))}%"


def fmt_mem(v) -> str:
    return f"内存 {round(float(v))}%"


def fmt_net(up, down) -> str:
    return f"↑{fmt_bytes(up or 0, per_s=True)} ↓{fmt_bytes(down or 0, per_s=True)}"


class StatusToggle(Hoverable):
    """状态栏紧凑开关：视觉 30、命中 36。"""

    def __init__(self, glyph: str, tip: str, parent=None, size: int = 36, visual: int = 30):
        super().__init__(parent)
        self.glyph = glyph
        self.on = False
        self.accent: QtGui.QColor | None = None
        self.size_ = size
        self.visual = visual
        self.setFixedSize(size, size)
        self.setToolTip(tip)

    def set_on(self, on: bool, glyph: str | None = None, title: str | None = None):
        self.on = bool(on)
        if glyph:
            self.glyph = glyph
        if title:
            self.setToolTip(title)
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        pad = (self.size_ - self.visual) / 2
        r = QtCore.QRectF(self.rect()).adjusted(pad, pad, -pad, -pad)
        if self.on:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.accent or theme.on_color())
            p.drawRoundedRect(r, 9, 9)
        elif self._hover.x > 0.01:
            c = theme.hover()
            c.setAlphaF(c.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, 9, 9)
        p.setFont(icon_font(self.visual * 0.5))
        p.setPen(QtGui.QColor("white") if self.on else theme.text(0.85))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.glyph)
        if self.on:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(255, 255, 255, 210))
            p.drawEllipse(r.right() - 5, r.bottom() - 5, 3.5, 3.5)
        draw_focus_ring(self, p, r, 9)


class ClockView(QtWidgets.QWidget, Themed):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ts: float | None = None
        self.setFixedSize(96, 44)
        self._hook_theme()

    def set_time(self, ts: float | None = None):
        self.ts = ts
        self.update()

    def clock_text(self) -> str:
        return f"{fmt_clock(self.ts)} {fmt_weekday(self.ts)}"

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        t = fmt_clock(self.ts)
        p.setFont(ui_font(14, W.DemiBold, num=True))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, t)
        x = fm.horizontalAdvance(t) + 6
        p.setFont(ui_font(12))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(x, 0, r.width() - x, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, fmt_weekday(self.ts))


class MetricsView(QtWidgets.QWidget, Themed):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.perf: dict = {}
        self._hook_theme()

    def set_perf(self, d: dict):
        if isinstance(d, dict):
            self.perf.update(d)
            self.update()

    def cpu_text(self) -> str:
        return fmt_cpu(self.perf["cpu"]) if "cpu" in self.perf else "CPU --"

    def mem_text(self) -> str:
        return fmt_mem(self.perf["mem_pct"]) if "mem_pct" in self.perf else "内存 --"

    def net_text(self) -> str:
        if "net_up" not in self.perf or "net_down" not in self.perf:
            return "↑-- ↓--"
        return fmt_net(self.perf["net_up"], self.perf["net_down"])

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        x = 0.0
        for glyph, text in ((G.CPU, self.cpu_text()), (G.PULSE, self.mem_text()),
                            (G.SPEED, self.net_text())):
            p.setFont(icon_font(11))
            p.setPen(theme.text3(0.85))
            p.drawText(QtCore.QRectF(x, 0, 14, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, glyph)
            x += 15
            p.setFont(ui_font(12, W.Medium, num=True))
            p.setPen(theme.text(0.9))
            p.drawText(QtCore.QRectF(x, 0, 200, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            x += QtGui.QFontMetrics(p.font()).horizontalAdvance(text) + 18


class Separator(QtWidgets.QWidget, Themed):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(1, 44)
        self._hook_theme()

    def paintEvent(self, e):
        p = painter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.text(0.16))
        p.drawRect(QtCore.QRectF(0, 11, 1, 22))


class StatusBar(QtWidgets.QWidget):
    """底部 44px：时钟 / CPU / 内存 / 网络 + 快捷开关。"""

    def __init__(self, toggles, parent=None):
        super().__init__(parent)
        self.setFixedHeight(44)
        self.accent: QtGui.QColor | None = None
        self.toggles = list(toggles)
        self.clock = ClockView(self)
        self.metrics = MetricsView(self)
        self.toggle_row = QtWidgets.QWidget(self)
        self.toggle_row.setLayout(hbox(*self.toggles, spacing=6, margins=(0, 4, 0, 4)))
        self.toggle_row.setFixedSize(len(self.toggles) * 36 + max(0, len(self.toggles) - 1) * 6, 44)
        self.setLayout(hbox(self.clock, Separator(self), (self.metrics, 1), Separator(self),
                            self.toggle_row, spacing=8, margins=(2, 0, 4, 0)))
        self._clock = QtCore.QTimer(self, interval=1000, timeout=self._tick)

    def start(self):
        self.set_time()
        self._clock.start()

    def stop(self):
        self._clock.stop()

    def showEvent(self, e):
        self.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self.stop()
        super().hideEvent(e)

    def _tick(self):
        self.set_time()

    def set_time(self, ts: float | None = None):
        self.clock.set_time(ts)

    def set_perf(self, d: dict):
        self.metrics.set_perf(d)

    def set_accent(self, c: QtGui.QColor | None):
        self.accent = c
        for t in self.toggles:
            t.accent = c
            t.update()
        self.update()

    def clock_text(self) -> str:
        return self.clock.clock_text()

    def cpu_text(self) -> str:
        return self.metrics.cpu_text()

    def mem_text(self) -> str:
        return self.metrics.mem_text()

    def net_text(self) -> str:
        return self.metrics.net_text()


# ======================================================================== 快捷操作 / 启动器
class Action(Hoverable):
    def __init__(self, glyph: str, title: str, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.title = title
        self.on = False
        self.setFixedHeight(58)

    def set_on(self, on: bool, glyph: str | None = None, title: str | None = None):
        self.on = on
        if glyph:
            self.glyph = glyph
        if title:
            self.title = title
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        sc = self.press_scale()
        p.translate(r.center())
        p.scale(sc, sc)
        p.translate(-r.center())
        if self._hover.x > 0.01:
            c = theme.hover()
            c.setAlphaF(c.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, 16, 16)
        col = theme.on_color() if self.on else theme.text(0.9)
        p.setFont(icon_font(18))
        p.setPen(col)
        p.drawText(QtCore.QRectF(r.x(), r.y() + 6, r.width(), 26), Qt.AlignmentFlag.AlignCenter, self.glyph)
        p.setFont(ui_font(11.5, W.DemiBold if self.on else W.Medium))
        p.setPen(theme.on_color() if self.on else theme.text2())
        p.drawText(QtCore.QRectF(r.x(), r.y() + 32, r.width(), 18), Qt.AlignmentFlag.AlignCenter, self.title)


# ======================================================================== 启动器
# 配置里 launcher 是一个列表，每项要么 {"name","path"[,"icon","args","exe"]} 指向一个程序，
# 要么 {"name","action"} 直接执行浮屿自己的动作 —— 后者不依赖任何 exe，换机器也能用。
ACTIONS: dict[str, tuple[str, str]] = {
    "translate": ("翻译剪贴板", G.TRANSLATE),
    "snip": ("截图", G.SNIP),
    "clipboard": ("剪贴板", G.CLIP),
    "messages": ("消息", G.MESSAGE),
    "usage": ("Agent", G.CPU),
    "settings": ("设置", G.GEAR),
}

# 直接跳到某一页的动作：键 -> 导航栏的页面 key
PAGE_ACTIONS = {"clipboard": "clip", "messages": "msg", "usage": "agent", "settings": "cfg"}


def launcher_rows() -> list[dict]:
    """配置里的启动器项（顺带过滤掉手改坏的非 dict 项）。"""
    return [dict(i) for i in (cfg.get("launcher") or []) if isinstance(i, dict)]


def launcher_name(item: dict) -> str:
    act = str(item.get("action") or "")
    if act:
        return str(item.get("name") or (ACTIONS.get(act) or ("", ""))[0] or act)
    base = os.path.basename(str(item.get("path") or ""))
    return str(item.get("name") or base or "?")


_appx_cache: dict[str, str] = {}


def resolve_appx(spec: str, cb):
    """"appx:包名/相对路径" -> 安装目录下的文件路径（后台查询，结果缓存）。"""
    from ...core.bg import run_bg, run_hidden
    name, _, rel = spec[5:].partition("/")
    if name in _appx_cache:
        cb(os.path.join(_appx_cache[name], rel))
        return

    def q():
        r = run_hidden(["powershell", "-NoProfile", "-Command", f"(Get-AppxPackage -Name '{name}').InstallLocation"])
        return (r.stdout or b"").decode("utf-8", "ignore").strip().splitlines()[0] if r.stdout else ""

    def done(loc):
        if loc:
            _appx_cache[name] = loc
            cb(os.path.join(loc, rel))
    run_bg(q, on_done=done)


# ======================================================================== 弹窗公用
# 岛是 顶置 + 分层 的 Tool 窗口，任何「父窗口为 None 且自身不置顶」的对话框都会沉到它下面，
# 看起来就是「点了没反应 / 窗口被浮窗挡住」。所有自己的对话框统一走这里加置顶 + 主题化。
def _parse(css) -> QtGui.QColor:
    """把调色板给的东西（rgba() 串或 QColor）解析成 QColor，**保留 alpha**。

    调色板里两种写法混着来：`text()` 返回 QColor，`menu_qss()` 返回 "rgba(...)" 串。
    早先 `_solid()` 只认字符串，拿 QColor 去 `QColor(str(c))` 会得到
    `PySide6.QtGui.QColor.fromRgbF(1, 1, 1, 0.05)` 这种非法串，一路掉进兜底值——
    浅色主题下输入框因此变成纯黑条（同一个坑踩过一次，见 commit 说明）。
    """
    if isinstance(css, QtGui.QColor):
        return QtGui.QColor(css)
    s = str(css or "").strip()
    c = QtGui.QColor()
    try:
        if s.startswith("rgba("):
            p = s[5:-1].split(",")
            c = QtGui.QColor(int(float(p[0])), int(float(p[1])), int(float(p[2])),
                             int(float(p[3])))
        elif s.startswith("rgb("):
            p = s[4:-1].split(",")
            c = QtGui.QColor(int(float(p[0])), int(float(p[1])), int(float(p[2])))
        else:
            c = QtGui.QColor(s)
    except (ValueError, IndexError):
        c = QtGui.QColor(0, 0, 0, 0)
    if not c.isValid():
        c = QtGui.QColor(24, 24, 28, 255)
    return c


def _solid(css) -> QtGui.QColor:
    """解析并去掉 alpha：对话框 / 菜单都是不透明实心窗，半透明底会漏出后面的东西。"""
    c = _parse(css)
    c.setAlpha(255)
    return c


def _blend(fg, bg) -> QtGui.QColor:
    """把带 alpha 的前景色压在实心底色上，得到不透明结果。

    对话框里的输入框 / 按钮底色在调色板里都是半透明（white/26、black/14 这种），
    而 QSS 不会替我们跟父窗口底色合成（部分子控件会直接画成透明再漏白），
    所以先在 Python 里算好。
    """
    f = _parse(fg)
    b = _solid(bg)
    a = max(0.0, min(1.0, f.alphaF()))
    out = QtGui.QColor(
        round(f.red() * a + b.red() * (1 - a)),
        round(f.green() * a + b.green() * (1 - a)),
        round(f.blue() * a + b.blue() * (1 - a)),
    )
    out.setAlpha(255)
    return out


def dialog_qss() -> str:
    """文件选择框 / 输入框的统一外观：跟着主题走，别让系统灰皮跳出来。

    对话框是不透明实心窗，所有颜色都得先跟底色合成为不透明再交给 QSS。调色板里的
    `card()` / `hover()` / `rim_top()` 都带 alpha，而 alpha 是相对「岛上的毛玻璃」调的：
    深色下 `card()` 是白色 10% 左右，浅色下是白色 90%，直接拼进 QSS 会出两种毛病——
    深色主题里输入框黑成一条、浅色主题里按钮和底完全同色。
    这里改成按明暗各取一个固定的对比度台阶，不依赖调色板的 alpha 值。
    """
    base = _solid(theme.menu_qss()[0])
    white = QtGui.QColor(255, 255, 255)
    black = QtGui.QColor(0, 0, 0)
    if theme.dark:
        field = _blend(QtGui.QColor(255, 255, 255, 40), base)
        btn = _blend(QtGui.QColor(255, 255, 255, 58), base)
        hot = _blend(QtGui.QColor(255, 255, 255, 82), base)
        line = _blend(QtGui.QColor(255, 255, 255, 46), base)
        bar = _blend(QtGui.QColor(255, 255, 255, 110), base)
    else:
        field = _blend(white, base)
        btn = _blend(QtGui.QColor(0, 0, 0, 22), base)
        hot = _blend(QtGui.QColor(0, 0, 0, 36), base)
        line = _blend(QtGui.QColor(0, 0, 0, 46), base)
        bar = _blend(QtGui.QColor(0, 0, 0, 90), base)
    bg = theme.qss_color(base)
    fg = theme.qss_color(theme.text())
    fg3 = theme.qss_color(theme.text3(0.85))
    sel = theme.menu_qss()[2]
    accent = theme.qss_color(theme.accent)
    q_field = theme.qss_color(field)
    q_btn = theme.qss_color(btn)
    q_hot = theme.qss_color(hot)
    q_line = theme.qss_color(line)
    q_bar = theme.qss_color(bar)
    font = "'HarmonyOS Sans','Microsoft YaHei UI'"
    return (
        f"QDialog{{background:{bg};}}"
        f"QWidget{{font-family:{font};font-size:13px;color:{fg};}}"
        f"QLabel{{color:{fg};background:transparent;}}"
        f"QLabel#hint{{color:{fg3};font-size:12px;}}"
        f"QLineEdit,QComboBox,QAbstractSpinBox{{background:{q_field};color:{fg};"
        f"border:1px solid {q_line};border-radius:9px;padding:5px 9px;min-height:20px;"
        f"selection-background-color:{sel};}}"
        f"QLineEdit:focus,QComboBox:focus{{border-color:{accent};}}"
        "QComboBox::drop-down{border:none;width:18px;}"
        f"QComboBox QAbstractItemView{{background:{q_field};color:{fg};border:1px solid {q_line};"
        f"selection-background-color:{sel};outline:none;}}"
        f"QPushButton{{background:{q_btn};color:{fg};border:none;border-radius:9px;"
        "padding:6px 16px;min-width:66px;min-height:20px;}"
        f"QPushButton:hover{{background:{q_hot};}}"
        f"QPushButton:disabled{{color:{fg3};}}"
        f"QToolButton{{background:transparent;border:none;border-radius:8px;padding:4px;color:{fg};}}"
        f"QToolButton:hover{{background:{q_hot};}}"
        f"QListView,QTreeView{{background:{bg};color:{fg};border:1px solid {q_line};"
        "border-radius:10px;outline:none;padding:4px;}"
        # 列表 / 树的可视区是 QAbstractScrollArea 的 viewport，它自己不去取上面的 background，
        # 不显式指定就会留下一块系统白底（透明背景更糟，直接漏出白底）。
        f"QWidget#qt_scrollarea_viewport{{background:{bg};}}"
        "QListView::item,QTreeView::item{padding:4px 6px;border-radius:6px;}"
        f"QListView::item:selected,QTreeView::item:selected{{background:{sel};color:{fg};}}"
        f"QListView::item:hover,QTreeView::item:hover{{background:{q_hot};}}"
        f"QHeaderView{{background:{bg};border:none;}}"
        f"QHeaderView::section{{background:{bg};color:{fg3};border:none;"
        f"border-bottom:1px solid {q_line};padding:5px 6px;}}"
        f"QTableCornerButton::section{{background:{bg};border:none;}}"
        "QSplitter::handle{background:transparent;}"
        "QScrollBar:vertical{width:8px;background:transparent;margin:2px;}"
        f"QScrollBar::handle:vertical{{background:{q_bar};border-radius:4px;min-height:24px;}}"
        "QScrollBar:horizontal{height:8px;background:transparent;margin:2px;}"
        f"QScrollBar::handle:horizontal{{background:{q_bar};border-radius:4px;min-width:24px;}}"
        "QScrollBar::add-line,QScrollBar::sub-line{width:0;height:0;}"
        "QScrollBar::add-page,QScrollBar::sub-page{background:transparent;}"
    )


def _menu_icon(glyph: str) -> QtGui.QIcon:
    """菜单项前面的 Fluent 码位图标（QMenu 只吃 QIcon）。"""
    return QtGui.QIcon(glyph_pixmap(glyph, 14, theme.text(0.85)))


def topmost(dlg: QtWidgets.QDialog) -> QtWidgets.QDialog:
    """让对话框压过岛：置顶标志 + 打开后立刻抢一次前台。"""
    dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
    dlg.setStyleSheet(dialog_qss())
    _front_later(dlg, center=True)
    return dlg


_LAST_DIR: dict[str, str] = {}      # 上一次在「添加程序 / 添加文件夹 / 换图标」里停过的目录


def _dark_title(widget: QtWidgets.QWidget) -> None:
    """让系统标题栏跟着主题走：深色主题下白标题栏配黑对话框，看着像两块拼的。

    DWMWA_USE_IMMERSIVE_DARK_MODE 在 20H1 之前是 19，之后是 20，两边都试一次；
    调用失败（老系统、无 DWM）就算了，标题栏保持系统默认。
    """
    flag = 1 if theme.dark else 0
    try:
        hwnd = ctypes.wintypes.HWND(int(widget.winId()))
    except (RuntimeError, ValueError):
        return
    value = ctypes.c_int(flag)
    try:
        dwm = ctypes.windll.dwmapi
        # 不声明 argtypes 的话 64 位下 HWND 会被当成 int 截成 32 位，属性写不进去。
        dwm.DwmSetWindowAttribute.argtypes = (ctypes.wintypes.HWND, ctypes.wintypes.DWORD,
                                             ctypes.c_void_p, ctypes.wintypes.DWORD)
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
    except (AttributeError, OSError):
        return
    for attr in (20, 19):
        try:
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value),
                                         ctypes.sizeof(value)) == 0:
                return
        except Exception:  # noqa: BLE001
            return


def _front_later(widget: QtWidgets.QWidget, center: bool = False) -> None:
    """等窗口真正建出来再抢前台。

    岛是 WS_EX_NOACTIVATE 的分层窗口，系统默认不肯把焦点交给同进程的第二个顶层窗，
    于是输入框拿不到键盘、还会被岛压在下面。这里照 `Island.request_focus()` 的原生
    调用链自己顶一次：临时 AttachThreadInput 到当前前台线程再 SetForegroundWindow。
    """
    def bump():
        try:
            hwnd = int(widget.winId())
        except RuntimeError:
            return
        if not hwnd:
            return
        if center:
            _center_on_cursor(widget)
        _dark_title(widget)
        widget.raise_()
        widget.activateWindow()
        try:
            u = ctypes.windll.user32
            k = ctypes.windll.kernel32
            fg = u.GetForegroundWindow()
            cur = k.GetCurrentThreadId()
            fg_tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
            joined = bool(fg_tid and fg_tid != cur)
            if joined:
                u.AttachThreadInput(cur, fg_tid, True)
            u.SetForegroundWindow(hwnd)
            u.SetFocus(hwnd)
            if joined:
                u.AttachThreadInput(cur, fg_tid, False)
        except Exception:  # noqa: BLE001
            widget.activateWindow()      # 拿不到原生调用就退回 Qt 这一层

    QtCore.QTimer.singleShot(0, bump)


def _center_on_cursor(widget: QtWidgets.QWidget) -> None:
    """把窗口摆到鼠标所在屏幕的中间：岛常贴在屏幕边缘，对话框跟着岛会露出屏幕外。"""
    screen = QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos()) or widget.screen()
    if screen is None:
        return
    g = screen.availableGeometry()
    w, h = widget.width() or 780, widget.height() or 520
    x = g.center().x() - w // 2
    y = g.center().y() - h // 2
    widget.move(max(g.left() + 8, min(x, g.right() - w - 8)),
                max(g.top() + 8, min(y, g.bottom() - h - 8)))


class _Preview(QtWidgets.QWidget):
    """对话框左侧的方形预览：抓到图就画图，没抓到画码位。"""

    def __init__(self, glyph: str = G.GLOBE, size: int = 44, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.pm = None
        self.setFixedSize(size, size)

    def set_pixmap(self, pm: QtGui.QPixmap | None):
        self.pm = pm
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QtGui.QPen(theme.rim_top(), 1))
        p.setBrush(theme.card(0.55))
        p.drawRoundedRect(r, 14, 14)
        if self.pm is not None and not self.pm.isNull():
            box = QtCore.QRectF(r.center().x() - r.width() / 2 + 7, r.center().y() - r.height() / 2 + 7,
                                r.width() - 14, r.height() - 14)
            p.drawPixmap(box.toRect(), self.pm)
        else:
            p.setFont(icon_font(18))
            p.setPen(theme.text3(0.7))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.glyph)


class LinkDialog(QtWidgets.QDialog):
    """网址 / 网络图片地址的输入框：左边实时预览，回车即添加。

    岛是置顶窗口，所以这里必须自带 WindowStaysOnTopHint，否则会被压在浮窗下面。
    """

    def __init__(self, title: str, hint: str, initial: str = "", with_name: bool = False,
                 kind: str = "site", parent=None):
        super().__init__(parent)
        self.kind = kind if kind in ("site", "image") else "site"
        self._token = 0
        self._value: tuple[str, str] = ("", "")
        self.setWindowTitle(title)
        self.setMinimumWidth(430)
        topmost(self)

        self._preview = _Preview(G.GLOBE if self.kind == "site" else G.IMAGE)
        self.addr = LineEdit("", self)
        self.addr.setText(initial)
        self.addr.setFixedHeight(32)
        self.addr.setMinimumWidth(340)
        self.name = None
        if with_name:
            self.name = LineEdit("", self)
            self.name.setFixedHeight(32)
        self._tip = QtWidgets.QLabel(hint)
        self._tip.setObjectName("hint")
        self.cancel_btn = PillButton("取消", "", self, height=30, min_width=66)
        self.ok_btn = PillButton("添加", "", self, height=30, primary=True, min_width=66)
        self.cancel_btn.clicked.connect(self.reject)
        self.ok_btn.clicked.connect(self._accept)

        rows = QtWidgets.QVBoxLayout()
        rows.setContentsMargins(16, 14, 16, 14)
        rows.setSpacing(10)
        head = hbox(self._preview, self.addr, spacing=10)
        rows.addLayout(head)
        if self.name is not None:
            rows.addWidget(self.name)
        rows.addWidget(self._tip)
        rows.addLayout(hbox(None, self.cancel_btn, self.ok_btn, spacing=8))
        self.setLayout(rows)

        self._deb = QtCore.QTimer(self, singleShot=True, interval=360, timeout=self._refresh)
        self.addr.textChanged.connect(lambda _t: self._deb.start())
        self.addr.returnPressed.connect(self._accept)
        if self.name is not None:
            self.name.returnPressed.connect(self._accept)
        self._refresh()

    # ---------- 预览 ----------
    def _url(self) -> str:
        text = self.addr.text().strip()
        if self.kind == "image":
            return text if is_web(text) else ""
        if text and "://" not in text:
            text = "https://" + text
        return text if is_web(text) else ""

    def _refresh(self):
        url = self._url()
        if not url:
            self._preview.set_pixmap(None)
            return
        self._token += 1
        tok = self._token

        def got(path):
            if tok != self._token or not path:
                return
            try:
                pm = load_image(path, 32)
                if pm is not None:
                    self._preview.set_pixmap(pm)
            except RuntimeError:
                return

        if self.kind == "image":
            hit = cached_image(url)
            if hit:
                got(hit)
                return

            def as_page(path):
                # 贴的是网页地址而不是图片直链：退回该站点的图标，别让预览一直空着
                if path:
                    got(path)
                else:
                    fetch_site_async(url, got)

            fetch_image_async(url, as_page)
            return
        hit = cached_site(url)
        if hit:
            got(hit)
            return
        fetch_site_async(url, got)

    # ---------- 收尾 ----------
    def _accept(self):
        url = self._url()
        if not url:
            self._tip.setText("填一个 http / https 地址，例：https://github.com")
            return
        name = self.name.text().strip() if self.name is not None else ""
        if not name and self.kind == "site":
            name = site_of(url).split("://", 1)[-1]
        self._value = (url, name)
        self.accept()

    def value(self) -> tuple[str, str]:
        return self._value


class LaunchIcon(Hoverable):
    """启动器里的一格：程序（取 exe 图标）或浮屿动作（取码位图标）。右键出编辑菜单。"""

    def __init__(self, item: dict, opener=None, parent=None, index: int = -1, page=None,
                 size: int = 44, visual: int | None = None):
        super().__init__(parent)
        self.item = item
        self.opener = opener
        self.index = index
        self.page = page
        self.size_ = size
        self.visual = int(visual or size - 2)
        self.path = expand(item.get("path", ""))
        self.glyph = ACTIONS.get(str(item.get("action") or ""), ("", ""))[1]
        icon_spec = str(item.get("icon", "") or "")
        self.pm = None
        self._dark_cache: tuple[int, bool] | None = None
        if self.glyph:
            pass                          # 浮屿动作：固定用码位图标
        elif icon_spec.startswith("appx:"):
            resolve_appx(icon_spec, self._set_icon)
        else:
            # 网址项没配 icon 时，这里会顺带后台抓一次站点图标，抓到了回调自己重绘
            self.pm = load_icon(expand(icon_spec) if icon_spec and not is_web(icon_spec) else icon_spec,
                                self.path, self._set_icon)
            if self.pm is None and is_web(self.path):
                self.glyph = G.GLOBE      # 抓取期间先顶一个地球，别让格子空着
        self.setFixedSize(size, size)
        self.setToolTip(launcher_name(item))
        self.clicked.connect(self.run)
        self.right_clicked.connect(self._menu)

    def _set_icon(self, path):
        pm = any_pixmap(path, 28)
        if pm is None:
            return
        self.glyph = ""
        self.pm = pm
        self._dark_cache = None
        try:
            self.update()
        except RuntimeError:
            pass

    def _needs_plate(self) -> bool:
        """深色主题里的深色图标要垫一层浅底片，否则黑图形糊在深毛玻璃上几乎看不见。"""
        pm = self.pm
        if pm is None or not theme.dark:
            return False
        key = (id(pm), bool(theme.dark))
        if self._dark_cache is not None and self._dark_cache[0] == key:
            return self._dark_cache[1]
        dark = is_dark(pm, 0.42)
        self._dark_cache = (key, dark)
        return dark

    def _menu(self):
        if self.page is not None:
            self.page.icon_menu(self)

    def run(self):
        args = self.item.get("args") or []
        if isinstance(args, str):
            args = args.split()
        act = str(self.item.get("action") or "")
        if self.opener is not None:
            self.opener(self.path, self.item.get("exe"), args, act)
        elif not act:
            launch(self.path, args)

    def paintEvent(self, e):
        p = painter(self)
        pad = (self.size_ - self.visual) / 2
        r = QtCore.QRectF(self.rect()).adjusted(pad, pad, -pad, -pad)
        rad = self.visual * 0.29
        s = self.press_scale() * (1 + 0.06 * self._hover.x)
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        if self._hover.x > 0.01:
            c = theme.hover()
            c.setAlphaF(c.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, rad, rad)
        if self.glyph:
            p.setFont(icon_font(self.visual * 0.5))
            p.setPen(theme.text(0.85))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.glyph)
        elif self.pm is not None:
            side = round(self.visual * 0.68)
            ir = QtCore.QRectF(r.center().x() - side / 2, r.center().y() - side / 2, side, side)
            if self._needs_plate():
                plate = ir.adjusted(-1.5, -1.5, 1.5, 1.5)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QtGui.QColor(255, 255, 255, 236))
                p.drawRoundedRect(plate, 7, 7)
            p.drawPixmap(ir.toRect(), self.pm)
        else:
            p.setFont(ui_font(self.visual * 0.36, W.Bold))
            p.setPen(theme.text(0.8))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, launcher_name(self.item)[:1])
        draw_focus_ring(self, p, r, rad)


class AddTile(Hoverable):
    """虚线小格：点一下加程序或浮屿动作。"""

    def __init__(self, parent=None, size: int = 44, visual: int | None = None):
        super().__init__(parent)
        self.size_ = size
        self.visual = int(visual or size - 2)
        self.setFixedSize(size, size)
        self.setToolTip("添加启动项")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, e):
        p = painter(self)
        pad = (self.size_ - self.visual) / 2 + 1.5
        r = QtCore.QRectF(self.rect()).adjusted(pad, pad, -pad, -pad)
        rad = self.visual * 0.29
        s = self.press_scale() * (1 + 0.04 * self._hover.x)
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        pen = QtGui.QPen(theme.text3(0.42 + 0.4 * self._hover.x))
        pen.setWidthF(1.2)
        pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, rad, rad)
        p.setFont(icon_font(self.visual * 0.4))
        p.setPen(theme.text3(0.6 + 0.4 * self._hover.x))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, G.ADD)
        draw_focus_ring(self, p, r, rad)


class PetWidget(QtWidgets.QWidget):
    """主页中间的大号小形象：眼睛跟随光标，鼠标靠近时开心。"""
    def __init__(self, parent=None, scale: float = 2.3):
        super().__init__(parent)
        from ..compact import PetFace
        self.face = PetFace()
        self.face.gaze_range = 150.0    # E5：主页面板宽（640px），旧分母 90*s 在 ±207px 就饱和
        self.scale = scale
        self.setMinimumWidth(round(64 * scale))
        self._t = QtCore.QTimer(self, interval=16, timeout=self._on_frame)
        self._t.setTimerType(Qt.TimerType.PreciseTimer)
        self._look: QtCore.QPointF | None = None   # G6.0：光标没动就不算「在看」
        theme.changed.connect(self.update)

    def showEvent(self, e):
        self._t.start()

    def hideEvent(self, e):
        self._t.stop()

    def _on_frame(self):
        # 状态推进与绘制分离（规范 §4.2）：这个定时器是主页形象的唯一推进驱动，
        # paintEvent 只读快照。G6.0 §6.6：推进后比对画面指纹（snapshot），
        # 没变就不重绘；计时器三档随 activity_level 切换——动（PET_FRAME_MS）/
        # 东张西望（PET_DRIFT_MS）/ 静止（PET_IDLE_MS 心跳，眨眼 onset 至多
        # 晚一拍，不可感知）。展开主页静置实测 14.09% → ~1%。
        c = QtCore.QRectF(self.rect()).center()
        gc = QtCore.QPointF(self.mapToGlobal(c.toPoint()))
        pos = QtGui.QCursor.pos()
        look = QtCore.QPointF(pos) - gc
        look_changed = self._look is None or look != self._look
        self._look = look
        near = self.rect().adjusted(-24, -24, 24, 24).contains(self.mapFromGlobal(pos))
        # E5/E3：落座呼吸（scale≥1.5 才有）与减少动效门——每帧同步一次开关状态
        rm = bool(cfg.get("island.living.life.reduce_motion"))
        self.face.reduce_motion = rm
        self.face.breath_amp = 0.0 if (rm or self.scale < 1.5) else 1.0
        before = self.face.snapshot()
        self.face.update(look, near, self.scale)
        lvl = self.face.activity_level(look_changed)
        if lvl != "idle" or self.face.snapshot() != before:
            self.update()
        ms = PET_FRAME_MS if lvl == "hard" else (PET_DRIFT_MS if lvl == "soft" else PET_IDLE_MS)
        if self._t.interval() != ms:
            self._t.setInterval(ms)

    def mousePressEvent(self, e):
        # G5 T2 点击回应：左键戳一下大形象——开心系短闪 + 喂内核「用户在互动」。
        # 事件 ignore 掉继续往上走（岛拿去拖动 / 右键菜单），交互不受影响。
        if e.button() == Qt.MouseButton.LeftButton:
            self.face.poke()
        e.ignore()

    def paintEvent(self, e):
        p = painter(self)
        c = QtCore.QRectF(self.rect()).center()
        if self.face.breath_amp > 0.0:
            # E5 落座软影：给悬浮的脸一个物理落点；脸随呼吸抬起时影子略小（与 bob 反相）
            sq = 1.0 + 0.05 * self.face.breath
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(40, 32, 24, max(10, 16 + 3 * self.face.breath)))
            p.drawEllipse(QtCore.QPointF(c.x(), c.y() - 4 + 30 * self.scale * 0.72 + 8),
                          16 * self.scale * sq, 3.0 * self.scale)
        self.face.paint(p, c.x(), c.y() - 4, self.scale, 1.0)


DOCK_COLS, DOCK_ROWS = 3, 3
DOCK_PER_PAGE = DOCK_COLS * DOCK_ROWS
DOCK_CELL, DOCK_GAP = 42, 7
DOCK_GRID = DOCK_COLS * DOCK_CELL + (DOCK_COLS - 1) * DOCK_GAP    # 140


def dock_page_count(n_items: int, per_page: int = DOCK_PER_PAGE) -> int:
    """启动项 + 一个添加格决定页数；空启动器也保留一页。"""
    total = max(0, int(n_items)) + 1
    return max(1, (total + per_page - 1) // per_page)


def dock_page_of(index: int) -> int:
    return max(0, int(index)) // DOCK_PER_PAGE


class PageDots(QtWidgets.QWidget, Themed):
    """页码 + 左右箭头：点常驻可点，箭头只是辅助。"""
    go = QtCore.Signal(int)

    ARROW_W = 18

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pages = 1
        self.page = 0
        self.setFixedHeight(16)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hook_theme()

    def set_pages(self, n: int):
        self.pages = max(1, int(n))
        self.page = min(self.page, self.pages - 1)
        self.update()

    def set_page(self, i: int):
        self.page = int(clamp(i, 0, self.pages - 1))
        self.update()

    def _dot_rects(self) -> list[QtCore.QRectF]:
        n = self.pages
        gap = 6.0
        total = n * 5 + (n - 1) * gap
        x = (self.width() - total) / 2
        y = (self.height() - 5) / 2
        return [QtCore.QRectF(x + i * (5 + gap), y, 5, 5) for i in range(n)]

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        x = e.position().x()
        if x < self.ARROW_W:
            self.go.emit(self.page - 1)
            return
        if x > self.width() - self.ARROW_W:
            self.go.emit(self.page + 1)
            return
        for i, r in enumerate(self._dot_rects()):
            if r.adjusted(-4, -5, 4, 5).contains(e.position()):
                self.go.emit(i)
                return

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.go.emit(self.page - 1)
            e.accept()
            return
        if e.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.go.emit(self.page + 1)
            e.accept()
            return
        super().keyPressEvent(e)

    def paintEvent(self, e):
        p = painter(self)
        p.setFont(icon_font(8))
        for i, glyph in ((0, G.UP), (1, G.UP)):
            r = (QtCore.QRectF(0, 0, self.ARROW_W, self.height()) if i == 0
                 else QtCore.QRectF(self.width() - self.ARROW_W, 0, self.ARROW_W, self.height()))
            enabled = (self.page > 0) if i == 0 else (self.page < self.pages - 1)
            p.setPen(theme.text3(0.65 if enabled else 0.22))
            p.save()
            p.translate(r.center())
            p.rotate(-90 if i == 0 else 90)
            p.translate(-r.center())
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, glyph)
            p.restore()
        p.setPen(Qt.PenStyle.NoPen)
        for i, r in enumerate(self._dot_rects()):
            p.setBrush(theme.accent if i == self.page else theme.text3(0.45))
            p.drawEllipse(r)
        draw_focus_ring(self, p, QtCore.QRectF(self.rect()), 5)


class LauncherDock(QtWidgets.QWidget):
    """右侧 3×3 启动器：滚轮 / 箭头 / 页码翻页。"""
    page_changed = QtCore.Signal(int)

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.owner = page
        self._page = 0
        self._views: list[QtWidgets.QWidget] = []
        self.icons: list[LaunchIcon] = []
        self.add_tile: AddTile | None = None
        self.setFixedSize(DOCK_GRID, 156)
        self.viewport = QtWidgets.QWidget(self)
        self.viewport.setFixedSize(DOCK_GRID, DOCK_GRID)
        self.inner = QtWidgets.QWidget(self.viewport)
        self.inner.setFixedSize(DOCK_GRID, DOCK_GRID)
        self.dots = PageDots(self)
        self.dots.go.connect(self.set_page)
        self.setLayout(vbox(self.viewport, self.dots, spacing=0))
        self._slide = Spring(0.0, 520, 0.95, 0.5)
        self._st = QtCore.QTimer(self, interval=16, timeout=self._tick)

    # ---------------- 内容 ----------------
    def set_items(self, rows: list[dict]):
        self._st.stop()
        old, self.inner = self.inner, QtWidgets.QWidget(self.viewport)
        old.hide()
        old.deleteLater()
        self.inner.show()
        self._views, self.icons, self.add_tile = [], [], None
        rows = list(rows)
        n = len(rows)
        pages = dock_page_count(n)
        grids: list[QtWidgets.QGridLayout] = []
        for _ in range(pages):
            view = QtWidgets.QWidget(self.inner)
            view.setFixedSize(DOCK_GRID, DOCK_GRID)
            grid = QtWidgets.QGridLayout(view)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(DOCK_GAP)
            grids.append(grid)
            self._views.append(view)
        opener = getattr(self.owner, "open_item", None)
        for i, item in enumerate(rows):
            icon = LaunchIcon(item, opener, self, index=i, page=self.owner,
                              size=DOCK_CELL, visual=38)
            grid = grids[dock_page_of(i)]
            grid.addWidget(icon, (i % DOCK_PER_PAGE) // DOCK_COLS, i % DOCK_COLS)
            self.icons.append(icon)
        self.add_tile = AddTile(self, size=DOCK_CELL, visual=38)
        fn = getattr(self.owner, "add_menu", None)
        if fn is not None:
            self.add_tile.clicked.connect(fn)
        page_of_add = dock_page_of(n)
        grids[page_of_add].addWidget(self.add_tile, (n % DOCK_PER_PAGE) // DOCK_COLS,
                                     n % DOCK_COLS)
        for p, view in enumerate(self._views):
            view.setGeometry(p * DOCK_GRID, 0, DOCK_GRID, DOCK_GRID)
        self.inner.setFixedSize(pages * DOCK_GRID, DOCK_GRID)
        self._page = int(clamp(self._page, 0, pages - 1))
        self._slide.snap(-self._page * DOCK_GRID)
        self.inner.move(round(self._slide.x), 0)
        self.dots.set_pages(pages)
        self.dots.set_page(self._page)

    # ---------------- 翻页 ----------------
    def page(self) -> int:
        return self._page

    def page_count(self) -> int:
        return len(self._views)

    def set_page(self, i: int, animate: bool = True):
        if not self._views:
            return
        i = int(clamp(i, 0, len(self._views) - 1))
        changed = i != self._page
        self._page = i
        self.dots.set_page(i)
        self._apply_page(animate)
        if changed:
            self.page_changed.emit(i)

    def next_page(self):
        self.set_page(self._page + 1)

    def prev_page(self):
        self.set_page(self._page - 1)

    def step(self, delta: int) -> bool:
        if not self._views:
            return False
        i = int(clamp(self._page + (1 if delta > 0 else -1), 0, len(self._views) - 1))
        if i == self._page:
            return False
        self.set_page(i)
        return True

    def wheelEvent(self, e):
        d = e.angleDelta().y() or e.angleDelta().x()
        if not d:
            e.ignore()
            return
        if self.step(1 if d < 0 else -1):
            e.accept()
        else:
            e.ignore()

    def _apply_page(self, animate: bool):
        x = -self._page * DOCK_GRID
        if not animate or cfg.get("island.living.life.reduce_motion"):
            self._st.stop()
            self._slide.snap(x)
            self.inner.move(round(x), 0)
            return
        self._slide.to(x, 520, 0.95)
        self._st.start()

    def _tick(self):
        self._slide.step(0.016)
        self.inner.move(round(self._slide.x), 0)
        if self._slide.rest:
            self._slide.snap(self._slide.target)
            self.inner.move(round(self._slide.target), 0)
            self._st.stop()

    # ---------------- 编辑定位 ----------------
    def cell_widget(self, index: int) -> QtWidgets.QWidget | None:
        if index < 0:
            return None
        page = dock_page_of(index)
        if page >= len(self._views):
            return None
        item = self._views[page].layout().itemAt(index % DOCK_PER_PAGE)
        return item.widget() if item is not None else None

    def place_editor(self, index: int, edit: QtWidgets.QWidget):
        """把行内输入框盖在目标格所在整行，避免 140 宽被格子裁掉。"""
        if not self._views:
            return
        self.set_page(dock_page_of(index), animate=False)
        row = (index % DOCK_PER_PAGE) // DOCK_COLS
        edit.setParent(self)
        edit.setFixedWidth(DOCK_GRID)
        edit.setGeometry(0, row * (DOCK_CELL + DOCK_GAP), DOCK_GRID, 30)
        edit.show()
        edit.raise_()
        edit.setFocus()


class HomePage(Page):
    key, glyph, title, height = "home", G.HOME, "主页", 240

    def __init__(self, ctx):
        super().__init__(ctx)
        self.media = MediaCard(ctx)
        self.media.setFixedHeight(156)
        self.a_pin = Action(G.UNPIN, "保持展开")
        self.a_pt = Action(G.POINTER, "可穿透")
        self.a_mute = Action(G.VOLUME, "静音")
        self.a_live = Action(G.LIVE, "实时字幕")
        self.a_mute.clicked.connect(lambda: ctx.audio.toggle_mute())
        self.a_live.clicked.connect(self._toggle_live)
        ctx.live.running_changed.connect(lambda on: self.a_live.set_on(on, None, "聆听中" if on else "实时字幕"))
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)
        grid.addWidget(self.a_pin, 0, 0)
        grid.addWidget(self.a_pt, 0, 1)
        grid.addWidget(self.a_mute, 1, 0)
        grid.addWidget(self.a_live, 1, 1)
        gw = QtWidgets.QWidget()
        gw.setLayout(grid)
        gw.setFixedWidth(150)
        self.strip = LaunchStrip()
        self.launch_row = self.strip.row
        self.rename_edit = None
        self._rename_finish = None
        self._excl_saved = False
        self._excl_was = False
        self.build_launcher()
        self.pet = PetWidget()
        # 播放卡贴左、四个按钮贴右，各自收窄；中间整块留给小形象
        self.media.setFixedWidth(200)
        lay = vbox(hbox(self.media, (self.pet, 1), gw, spacing=12), self.strip, spacing=8)
        self.setLayout(lay)

    def build_launcher(self):
        while self.launch_row.count():
            it = self.launch_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        rows = launcher_rows()
        for i, item in enumerate(rows):
            self.launch_row.addWidget(LaunchIcon(item, self.open_item, self, index=i, page=self))
        self.add_tile = AddTile()
        self.add_tile.clicked.connect(self.add_menu)
        self.launch_row.addWidget(self.add_tile)
        self.launch_row.addStretch(1)

    # ---------------- 启动器编辑 ----------------
    def save_rows(self, rows: list[dict]):
        cfg.set("launcher", rows)
        self.build_launcher()
        if self.island:
            self.island.page_size_changed()

    def _hold(self):
        """弹出对话框 / 行内输入框期间按住展开态。

        用独立的 "dlg" 锁：菜单那边会在 aboutToHide 之后 400ms 清掉 "menu"，
        不能让它把还在填的输入框 / 还在选的对话框一起算进去。
        """
        isl = self.island
        if isl:
            isl.locks.add("dlg")
            # 毛玻璃每帧都在 SetWindowDisplayAffinity 同一个 hwnd，和系统对话框抢 DWM 时容易出事；
            # 对话框期间先摘掉这层自我排除，松手时按原值还回去。
            bd = getattr(isl, "backdrop", None)
            if bd is not None and not self._excl_saved:
                self._excl_was = bool(bd.self_exclude)
                self._excl_saved = True
                bd.self_exclude = False
        return isl

    def _attach_menu_lock(self, m):
        """菜单可能连着弹（添加菜单里再弹动作菜单）：最后一个关掉前都别松手。

        锁在 aboutToShow 里才加，菜单要是没弹起来（异常 / 被取消）也不会把岛卡在展开态。
        """
        isl = self.island
        if not isl:
            return

        def later():
            alive = any(isinstance(w, QtWidgets.QMenu) and w.isVisible()
                        for w in QtWidgets.QApplication.topLevelWidgets())
            if not alive:
                isl.locks.discard("menu")

        m.aboutToShow.connect(lambda: isl.locks.add("menu"))
        m.aboutToHide.connect(lambda: QtCore.QTimer.singleShot(400, later))

    def _release(self, isl):
        if isl:
            isl.locks.discard("dlg")
            if self._excl_saved:
                bd = getattr(isl, "backdrop", None)
                if bd is not None:
                    bd.self_exclude = self._excl_was
                self._excl_saved = False

    def open_item(self, path, exe=None, args=None, action=""):
        if action:
            self.run_action(action)
            return
        res = self.ctx.windows.open_or_focus(path, exe, args)
        if res == "focused" and self.island:
            self.island.collapse()

    def run_action(self, key: str):
        """启动器里的「浮屿动作」项：直接调内部能力，不依赖外部程序。"""
        if key == "translate":
            self.ctx.actions.translate_clipboard()
        elif key == "snip":
            self.ctx.actions.snip()
        elif key and key in PAGE_ACTIONS and self.island:
            self.island.expand(PAGE_ACTIONS[key])

    def add_menu(self):
        from .system import styled_menu
        m = styled_menu(self)
        for label, glyph, fn in (("添加程序…", G.APPS, self.pick_program),
                                 ("添加文件夹…", G.OPEN, self.pick_folder),
                                 ("添加网址…", G.GLOBE, self.pick_url)):
            m.addAction(_menu_icon(glyph), label).triggered.connect(fn)
        a = m.addAction(_menu_icon(G.ADD), "添加浮屿动作…")
        a.triggered.connect(lambda: self._action_menu(self.add_tile))
        self._attach_menu_lock(m)
        m.popup(QtGui.QCursor.pos())

    def _action_menu(self, anchor):
        from .system import styled_menu
        m = styled_menu(self)
        used = {str(i.get("action") or "") for i in launcher_rows()}
        for key, (label, glyph) in ACTIONS.items():
            a = m.addAction(_menu_icon(glyph), label + ("   已添加" if key in used else ""))
            a.setEnabled(key not in used)
            a.triggered.connect(lambda _=False, k=key: self.add_action(k))
        self._attach_menu_lock(m)
        m.popup(anchor.mapToGlobal(QtCore.QPoint(0, anchor.height() + 4)))

    def add_action(self, key: str):
        label = (ACTIONS.get(key) or (key, ""))[0]
        rows = launcher_rows()
        rows.append({"name": label, "action": key})
        self.save_rows(rows)

    def _file_dialog(self, title: str, start: str, filters: str, mode,
                     kind: str = "") -> list[str]:
        """自己的文件选择框：非原生 + 置顶 + 主题化 + 记住上次目录。

        原生 IFileOpenDialog 会加载 shell 命名空间扩展，和本进程的毛玻璃 / 分层窗口
        反复抢 DWM，实测能把进程打崩（0xC0000005）；再叠加岛是顶置 Tool 窗口这一点，
        对话框不给 WindowStaysOnTopHint 就会被压在浮窗下面。
        """
        if kind and _LAST_DIR.get(kind):
            start = _LAST_DIR[kind]
        dlg = QtWidgets.QFileDialog(None, title, start, filters)
        dlg.setFileMode(mode)
        dlg.setOption(QtWidgets.QFileDialog.Option.DontUseNativeDialog, True)
        dlg.setOption(QtWidgets.QFileDialog.Option.DontUseCustomDirectoryIcons, True)
        dlg.setStyleSheet(dialog_qss())
        dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        # 默认尺寸是「能塞下按钮就行」，列表只露三四行；给个像样的窗口再居中。
        dlg.resize(780, 520)
        _front_later(dlg, center=True)
        picked: list = []
        here = ""
        try:
            picked = [p for p in (dlg.selectedFiles() if dlg.exec() else []) if p]
            here = dlg.directory().absolutePath() if dlg.directory() else ""
        finally:
            dlg.deleteLater()
        if kind:
            near = os.path.dirname(picked[0]) if picked else ""
            keep = near if near and os.path.isdir(near) else here
            if keep and os.path.isdir(keep):
                _LAST_DIR[kind] = keep
        return picked

    def pick_program(self):
        isl = self._hold()
        start = os.path.join(os.environ.get("ProgramData", "C:/ProgramData"),
                             "Microsoft/Windows/Start Menu/Programs")
        if not os.path.isdir(start):
            start = os.path.expanduser("~")
        try:
            paths = self._file_dialog("选择要加到主页的程序（可多选）", start,
                                      "程序 (*.exe *.lnk *.bat *.cmd *.url);;所有文件 (*.*)",
                                      QtWidgets.QFileDialog.FileMode.ExistingFiles, kind="program")
        finally:
            self._release(isl)
        if paths:
            self.add_programs(paths)

    def pick_folder(self):
        isl = self._hold()
        try:
            chosen = self._file_dialog("选择要加到主页的文件夹", os.path.expanduser("~"),
                                       "文件夹", QtWidgets.QFileDialog.FileMode.Directory,
                                       kind="folder")
        finally:
            self._release(isl)
        if chosen:
            self.add_program(chosen[0])

    def pick_url(self):
        """网址：小弹窗里输入，左边实时预览站点图标。"""
        self._link_dialog("添加网址", "回车添加；图标会自动从网站抓取", "https://",
                          with_name=True, kind="site", commit=self.add_url)

    def add_url(self, url: str, name: str = "") -> bool:
        url = url.strip()
        if not url or url == "https://":
            return False
        if "://" not in url:
            url = "https://" + url
        rows = launcher_rows()
        key = self._path_key(url)
        if any(self._path_key(r.get("path") or "") == key for r in rows if r.get("path")):
            if self.island:
                self.island.activity({"glyph": G.CHECK, "title": "这个网址已经在主页了"}, 2.0)
            return False
        host = url.split("://", 1)[1].split("/")[0] or url
        rows.append({"name": (name or "").strip() or host, "path": url})
        self.save_rows(rows)
        return True

    def _link_dialog(self, title: str, hint: str, initial: str, with_name: bool, kind: str, commit):
        isl = self._hold()
        dlg = LinkDialog(title, hint, initial, with_name=with_name, kind=kind, parent=self)
        try:
            ok = dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted
            url, name = dlg.value()
        finally:
            dlg.deleteLater()
            self._release(isl)
        if ok and url:
            commit(url, name)

    def _inline_edit(self, at: int, text: str, tip: str, commit):
        """在启动器条里就地插入一个输入框：回车 / 失焦把内容交给 commit，Esc 放弃。

        岛屿是 WS_EX_NOACTIVATE 的分层窗口，输入期间要临时要焦点（want_focus），
        同时用 locks 按住展开态；收尾一律 build_launcher() 重建，别手工维护下标。
        commit 自己写过配置就返回 True，省掉这里的一次重复重建。
        """
        prev = self._rename_finish          # 上一个还没收尾的输入框先取消，别让它被覆盖
        if prev is not None:
            prev()
            self.rename_edit = None
        isl = self._hold()
        edit = LineEdit(text)
        edit.setText(text)
        edit.setFixedWidth(150 if len(text) < 10 else 190)
        edit.setToolTip(tip)
        edit.focus_wanted.connect(self.want_focus)
        edit.installEventFilter(self)
        self.rename_edit = edit
        at = max(0, min(at, self.launch_row.count()))
        self.launch_row.insertWidget(at, edit)
        done = {"v": False}

        def finish(apply_text: bool):
            if done["v"]:
                return
            done["v"] = True
            value = edit.text().strip()
            try:
                self.rename_edit = None
                self._rename_finish = None
                edit.deleteLater()
                self._release(isl)
                changed = bool(apply_text and value and commit(value))
                if not changed:
                    self.build_launcher()
                    if self.island:
                        self.island.page_size_changed()
            except RuntimeError:
                # 页面已经随窗口一起销毁（退出程序时编辑框还会发一次 editingFinished）
                return

        edit.editingFinished.connect(lambda: finish(True))
        self._rename_finish = lambda: finish(False)
        edit.setFocus(Qt.FocusReason.MouseFocusReason)
        self.want_focus()

    def rename_row(self, i: int):
        """右键「重命名」：编辑框插在被改那格右边，格子先藏起来。"""
        rows = launcher_rows()
        if not (0 <= i < len(rows)):
            return
        holder = self.launch_row.itemAt(i)

        def apply(text: str) -> bool:
            cur = launcher_rows()
            if 0 <= i < len(cur) and cur[i].get("name") != text:
                cur[i]["name"] = text
                self.save_rows(cur)
                return True
            return False

        if holder is not None and holder.widget() is not None:
            holder.widget().hide()
        self._inline_edit(i + 1, launcher_name(rows[i]), "回车确认，Esc 取消", apply)

    @staticmethod
    def _norm_path(path: str) -> str:
        """统一成 / 分隔、去尾部斜杠，好存也好看；盘符根（C:/）保持原样。"""
        raw = str(path)
        norm = raw.replace("\\", "/").rstrip("/")
        if not norm:
            return raw
        return norm + "/" if norm.endswith(":") else norm

    @classmethod
    def _path_key(cls, path: str) -> str:
        """去重用的键：Windows 路径不分大小写，网址的协议与域名同样不分。"""
        return cls._norm_path(path).lower()

    def add_program(self, path: str, name: str = "") -> bool:
        path = self._norm_path(path)
        key = path.lower()
        rows = launcher_rows()
        if any(self._path_key(r.get("path") or "") == key for r in rows if r.get("path")):
            if self.island:
                self.island.activity({"glyph": G.CHECK, "title": "这个已经在主页了"}, 2.0)
            return False
        stem = os.path.splitext(os.path.basename(path))[0] or os.path.basename(path)
        rows.append({"name": name or stem, "path": path})
        self.save_rows(rows)
        return True

    def add_programs(self, paths: list[str]):
        """一次选多个：合并成一次写配置 + 一次重建，别一个个刷。"""
        rows = launcher_rows()
        have = {self._path_key(r.get("path") or "") for r in rows if r.get("path")}
        added = 0
        for raw in paths:
            path = self._norm_path(raw)
            key = path.lower()
            if not path or key in have:
                continue
            have.add(key)
            stem = os.path.splitext(os.path.basename(path))[0] or os.path.basename(path)
            rows.append({"name": stem, "path": path})
            added += 1
        if not added:
            if self.island:
                self.island.activity({"glyph": G.CHECK, "title": "这些都已经在主页了"}, 2.0)
            return
        self.save_rows(rows)
        if self.island and added > 1:
            self.island.activity({"glyph": G.CHECK, "title": f"已添加 {added} 项"}, 1.8)

    def icon_menu(self, tile: LaunchIcon):
        from .system import styled_menu
        i = tile.index
        rows = launcher_rows()
        if not (0 <= i < len(rows)):
            return

        def act(label: str, glyph: str, fn):
            a = m.addAction(_menu_icon(glyph), label)
            a.triggered.connect(fn)
            return a

        m = styled_menu(self)
        act("重命名…", G.IMAGE, lambda: self.rename_row(i))
        if not rows[i].get("action"):
            act("本地图标…", G.IMAGE, lambda: self._icon_from_file(i))
            act("网络图标…", G.GLOBE, lambda: self._icon_from_url(i))
            if rows[i].get("icon"):
                act("恢复默认图标", G.REFRESH, lambda: self._icon_reset(i))
        m.addSeparator()
        a = act("上移", G.UP, lambda: self.move_row(i, -1))
        a.setEnabled(i > 0)
        a = act("下移", G.DOWN, lambda: self.move_row(i, 1))
        a.setEnabled(i < len(rows) - 1)
        m.addSeparator()
        act("从主页移除", G.TRASH, lambda: self.remove_row(i))
        self._attach_menu_lock(m)
        m.popup(QtGui.QCursor.pos())

    def move_row(self, i: int, delta: int):
        rows = launcher_rows()
        j = i + delta
        if not (0 <= i < len(rows) and 0 <= j < len(rows)):
            return
        rows[i], rows[j] = rows[j], rows[i]
        self.save_rows(rows)

    def remove_row(self, i: int):
        rows = launcher_rows()
        if 0 <= i < len(rows):
            rows.pop(i)
            self.save_rows(rows)

    def _icon_from_file(self, i: int):
        rows = launcher_rows()
        if not (0 <= i < len(rows)):
            return
        default = expand(str(rows[i].get("icon") or rows[i].get("path") or ""))
        isl = self._hold()
        try:
            chosen = self._file_dialog(
                "选择图标", os.path.dirname(default) or os.path.expanduser("~"),
                "图片与程序 (*.png *.ico *.jpg *.jpeg *.bmp *.svg *.exe *.lnk *.dll)"
                ";;所有文件 (*.*)",
                QtWidgets.QFileDialog.FileMode.ExistingFile, kind="icon")
        finally:
            self._release(isl)
        if chosen:
            self._set_icon_spec(i, chosen[0])

    def _icon_from_url(self, i: int):
        self._link_dialog("使用网络图标", "贴图片直链或网页地址（https://…/logo.png）；只有网页地址时会取该站图标",
                          "https://", with_name=False, kind="image",
                          commit=lambda url, _name: self._set_icon_spec(i, url))

    def _icon_reset(self, i: int):
        self._set_icon_spec(i, "")

    def _set_icon_spec(self, i: int, spec: str):
        rows = launcher_rows()
        if not (0 <= i < len(rows)):
            return
        spec = str(spec or "").strip()
        if spec:
            rows[i]["icon"] = spec.replace("\\", "/")
        else:
            rows[i].pop("icon", None)
        self.save_rows(rows)

    def eventFilter(self, obj, ev):
        if obj is getattr(self, "rename_edit", None) and ev.type() == QtCore.QEvent.Type.KeyPress:
            if ev.key() == Qt.Key.Key_Escape:
                fn = getattr(self, "_rename_finish", None)
                if fn is not None:
                    fn()
                return True
        return super().eventFilter(obj, ev)

    def _toggle_live(self):
        self.ctx.live.toggle()
        if self.ctx.live.running and self.island:
            self.ctx.pages["trans"].show_live()
            self.island.show_page("trans")

    def set_muted(self, muted: bool):
        self.a_mute.set_on(muted, G.MUTE if muted else G.VOLUME, "已静音" if muted else "静音")


def cfg_path():
    from ...core.config import CONFIG_PATH
    return CONFIG_PATH


# ======================================================================== 消息
class AppTile(Hoverable):
    def __init__(self, kind: str, name: str, glyph: str, parent=None):
        super().__init__(parent)
        self.kind, self.name, self.glyph = kind, name, glyph
        self.count = 0
        self.last = ""
        self.setFixedHeight(84)

    def set_count(self, n: int, last: str = ""):
        self.count, self.last = n, last
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(1.0 + 0.6 * self._hover.x))
        p.drawRoundedRect(r, 18, 18)
        col = KIND_COLORS.get(self.kind, KIND_COLORS["other"])
        cr = QtCore.QRectF(r.x() + 12, r.y() + 12, 30, 30)
        p.setBrush(col)
        p.drawEllipse(cr)
        p.setFont(icon_font(14))
        p.setPen(QtGui.QColor("white"))
        p.drawText(cr, Qt.AlignmentFlag.AlignCenter, self.glyph)
        p.setFont(ui_font(13, W.DemiBold))
        p.setPen(theme.text())
        p.drawText(QtCore.QRectF(cr.right() + 8, cr.y(), 120, 30), Qt.AlignmentFlag.AlignVCenter, self.name)
        p.setFont(ui_font(22, W.Bold, num=True))
        p.setPen(col if self.count else theme.text3())
        p.drawText(QtCore.QRectF(r.x() + 14, r.y() + 46, r.width() - 28, 30), Qt.AlignmentFlag.AlignVCenter,
                   str(self.count) if self.count else "0")
        p.setFont(ui_font(11))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(r.x() + 14, r.y() + 46, r.width() - 26, 30),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   self.last or "")


def fmt_when(ts, compact: bool = False) -> str:
    """消息时间：当天只给时分，昨天写「昨天」，更早补月日，跨年补年份。

    历史存在 data/messages.json 里会跨天，只画 %H:%M 的话第二天打开分不出
    这条是今天的还是昨天的。compact 给磁贴用（格子窄），不带时分。

    抽成模块级函数是为了让探针脚本能复用同一份逻辑，别另抄一份。
    """
    try:
        stamp = float(ts)
    except (TypeError, ValueError):
        return ""
    if stamp <= 0:
        return ""
    try:
        t = time.localtime(stamp)
    except (OverflowError, OSError):
        return ""
    now = time.localtime()
    hm = time.strftime("%H:%M", t)
    if (t.tm_year, t.tm_yday) == (now.tm_year, now.tm_yday):
        return hm
    try:
        days = (datetime.date(now.tm_year, now.tm_mon, now.tm_mday)
                - datetime.date(t.tm_year, t.tm_mon, t.tm_mday)).days
    except ValueError:
        days = 0
    if days == 1:
        return "昨天" if compact else f"昨天 {hm}"
    if t.tm_year == now.tm_year:
        md = time.strftime("%m-%d", t)
        return md if compact else f"{md} {hm}"
    # 跨年只留日期：再带时分就撑出时间列了，完整时间在详情小窗里
    return time.strftime("%Y-%m-%d", t)


class MessagePopup(QtWidgets.QWidget):
    """右键历史里的一条，弹出详情。只显示通知里带的那些字，不去连服务器。"""

    closed = QtCore.Signal()      # 收起时通知外面松掉「别收起岛」的锁

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(420, 300)
        self._armed = False
        self._row: dict = {}

        self.head = QtWidgets.QLabel()
        self.head.setTextFormat(Qt.TextFormat.RichText)
        self.meta = QtWidgets.QLabel()
        self.meta.setFont(ui_font(11))
        self.body = QtWidgets.QTextBrowser()
        self.body.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.body.setOpenLinks(False)
        self.body.viewport().setAutoFillBackground(False)
        close = IconButton(G.CLOSE, 28, 11, "关闭")
        close.clicked.connect(self.hide)
        self.status = QtWidgets.QLabel()
        self.status.setFont(ui_font(11))
        self.setLayout(vbox(hbox((self.head, 1), close), self.meta, (self.body, 1),
                            hbox(None, self.status), spacing=6, margins=(16, 12, 12, 12)))
        self._watch = QtCore.QTimer(self, interval=25, timeout=self._outside_check)
        theme.changed.connect(self._style)
        self._style()

    def _style(self):
        fg = theme.qss_color(theme.text())
        fg2 = theme.qss_color(theme.text2())
        fg3 = theme.qss_color(theme.text3())
        # 带选择器：无选择器的 QSS 会连子控件一起改，QToolTip 的调色板会被解析成全透明
        self.head.setStyleSheet(f"QLabel{{color:{fg};background:transparent}}")
        self.meta.setStyleSheet(f"QLabel{{color:{fg3};background:transparent}}")
        self.status.setStyleSheet(f"QLabel{{color:{fg2};background:transparent}}")
        self.body.setStyleSheet(
            f"QTextBrowser{{background:transparent;color:{fg};border:none;"
            f"font-family:'HarmonyOS Sans','Microsoft YaHei UI';font-size:13px}}"
            "QScrollBar:vertical{width:6px;background:transparent}"
            f"QScrollBar::handle:vertical{{background:{theme.qss_color(theme.text(0.25))};border-radius:3px}}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0}")
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        bg, _fg, _sel = theme.menu_qss()
        c = QtGui.QColor(0, 0, 0)
        try:
            parts = bg.replace("rgba(", "").replace(")", "").split(",")
            c = QtGui.QColor(int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]))
        except Exception:  # noqa: BLE001
            pass
        p.setPen(QtGui.QPen(theme.rim_top(), 1))
        p.setBrush(c)
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1), 18, 18)

    # ---------- 显示 ----------
    def show_for(self, row: dict, anchor: QtCore.QPoint | None = None):
        self._row = dict(row or {})
        self._armed = False
        r = self._row
        kind = r.get("kind", "")
        name = r.get("name") or {"qq": "QQ", "wechat": "微信", "mail": "邮件",
                                 "feishu": "飞书"}.get(kind, "消息")
        col = KIND_COLORS.get(kind, KIND_COLORS["other"])
        tag = r.get("tag") or ""
        sender = r.get("sender") or ""
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(r.get("time", 0)))
        head = f'<span style="font-size:17px;font-weight:600">{name}</span>'
        if tag:
            head += f'&nbsp;&nbsp;<span style="font-size:12px;color:#ff8a3d">[{tag}]</span>'
        self.head.setText(head)
        bits = [when]
        if kind == "feishu":
            where = r.get("chat_name") or ("单聊" if r.get("p2p") else "")
            # 单聊的会话名就是对方，和 sender 重复时只留一个
            if where and where != sender:
                bits.append(where)
        if sender:
            bits.append(sender)
        if r.get("count"):
            bits.append(f"{r['count']} 封")
        self.meta.setText(f'<span style="color:{theme.qss_color(col)}">●</span> ' + " · ".join(bits))
        if kind == "mail":
            # 标题 + 摘要分两段显示，别把 toast 的多行 blob 原样倒进详情
            body = r.get("body") or ""
            subj = r.get("subject") or mail_subject(body)
            prev = mail_preview(body)
            self.body.setPlainText("\n\n".join(x for x in (subj, prev) if x) or "（无内容）")
        else:
            self.body.setPlainText(r.get("body") or "（无内容）")
        self.status.setText("")
        self._place(anchor)
        self.show()
        self.raise_()
        self._watch.start()

    def _place(self, anchor):
        p = anchor if anchor is not None else QtGui.QCursor.pos()
        scr = QtGui.QGuiApplication.screenAt(p) or QtGui.QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        x = min(max(g.left() + 8, p.x() - self.width() // 2), g.right() - self.width() - 8)
        y = p.y() + 18 if p.y() + 18 + self.height() < g.bottom() else p.y() - self.height() - 18
        self.move(x, max(g.top() + 8, y))

    def hideEvent(self, e):
        self._watch.stop()
        self.closed.emit()
        super().hideEvent(e)

    def _outside_check(self):
        u = ctypes.windll.user32
        down = any(u.GetAsyncKeyState(k) & 0x8000 for k in (0x01, 0x02))
        if not self._armed:
            self._armed = not down
            return
        if down and not self.geometry().contains(QtGui.QCursor.pos()):
            self.hide()


def row_desc(r: dict) -> str:
    """一条通知在列表里显示的那行描述（不含最左列的分类名与右侧时间）。

    抽成模块级函数是为了让探针脚本能复用同一份逻辑——探针里另抄一份的话，
    改了一边另一边还是老的，看起来像没修好。
    """
    kind = r.get("kind") or ""
    sender = r.get("sender") or ""
    body = r.get("body") or ""
    if kind == "mail":
        # 邮件的 body 是 toast 那整段多行 blob（标题 + 发件人摘要），列表只要标题
        subj = r.get("subject") or mail_subject(body)
        return f"{sender}: {subj}" if sender and subj else (subj or "新邮件")
    if kind == "feishu":
        # 最左列是分类「飞书」，群名 / 单聊对象就放在描述里，
        # 否则一排「飞书」看不出这条是哪个会话来的。
        # 单聊的 chat_name 就是对方名字，和 sender 一模一样，别重复成「X · X: …」
        where = r.get("chat_name") or ("单聊" if r.get("p2p") else "")
        if where == sender:
            where = ""
        if sender and body:
            return f"{where} · {sender}: {body}" if where else f"{sender}: {body}"
        if body:
            return f"{where} · {body}" if where else body
        return f"{where} 有新消息" if where else "新消息"
    if body:
        return f"{sender}: {body}" if sender else body
    if sender:
        return f"{sender} 发来消息"
    return "新消息"


class HistoryList(QtWidgets.QWidget, Themed):
    row_clicked = QtCore.Signal(dict)
    row_menu = QtCore.Signal(dict)

    ROW_H = 30.0        # 固定行高，每条消息只占一行
    TEXT_X = 100.0      # 描述列左边界（分类名列之后）
    NAME_X = 24.0
    NAME_W = 80.0
    TIME_W = 92.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []
        self.privacy = False
        self._hover = -1
        self._press_row = -1
        self._tops: list[float] = []
        self._total = self.ROW_H
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMouseTracking(True)
        self._hook_theme()

    # ---------- 排版 ----------
    def _desc_of(self, r: dict) -> str:
        kind = r.get("kind")
        if self.privacy and kind in ("qq", "wechat", "feishu"):
            return "已隐藏（隐私模式）"
        return row_desc(r)

    def _relayout(self):
        # 每条消息固定占一行，行高恒为 ROW_H；放不下的正文在绘制时省略，
        # 整页高度因此只跟条数有关，不会因为某条消息变长而突然蹿高。
        self._tops = [i * self.ROW_H for i in range(len(self.rows))]
        self._total = self.ROW_H * len(self.rows) if self.rows else self.ROW_H
        want = int(round(max(self.ROW_H, self._total)))
        if self.height() != want:      # 高度没变就别动，免得 resizeEvent 自我递归
            self.setFixedHeight(want)
        self.update()

    def set_rows(self, rows):
        self.rows = rows[:30]
        self._relayout()
        self.update()

    def set_privacy(self, on: bool):
        self.privacy = bool(on)
        self._relayout()
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()

    # ---------- 命中 ----------
    def _row_at(self, y: float) -> int:
        for i, top in enumerate(self._tops):
            if top <= y < top + self.ROW_H:
                return i
        return -1

    def mouseMoveEvent(self, e):
        i = self._row_at(e.position().y())
        if i != self._hover:
            self._hover = i
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        if self._hover != -1:
            self._hover = -1
            self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        # 必须 accept：QWidget 默认 ignore，ignore 的 press 会冒泡到岛，岛一接就
        # 拿到了隐式 grab，之后的 release 只送给岛 —— 本控件的 mouseReleaseEvent
        # 从头到尾不会被调用，点行就永远不跳转（QTest 直接投递看不出这个问题）。
        i = self._row_at(e.position().y())
        if i < 0:
            super().mousePressEvent(e)     # 行外：让岛去处理拖动 / 右键菜单
            return
        self._press_row = i if e.button() == Qt.MouseButton.LeftButton else -1
        e.accept()

    def mouseReleaseEvent(self, e):
        row, self._press_row = self._press_row, -1
        # 按下与抬起之间列表可能被刷新（新消息进来 / 清空），row 要重新校验
        if e.button() == Qt.MouseButton.LeftButton and 0 <= row < len(self.rows) \
                and self._row_at(e.position().y()) == row:
            self.row_clicked.emit(self.rows[row])
        e.accept()

    def contextMenuEvent(self, e):
        # 右键落在某条消息上：弹详情，并吃掉事件 —— 不吃会继续冒泡到岛，
        # 岛的主菜单（第一项就是「设置…」）跟着一起弹出来。
        i = self._row_at(e.pos().y())
        if i >= 0:
            self.row_menu.emit(self.rows[i])
            e.accept()
            return
        super().contextMenuEvent(e)

    def paintEvent(self, e):
        p = painter(self)
        if not self.rows:
            p.setFont(ui_font(12))
            p.setPen(theme.text3())
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "暂无")
            return
        row_h = self.ROW_H
        right = self.width() - (self.TIME_W + 6)
        for i, r in enumerate(self.rows):
            y = self._tops[i]
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.hover())
                p.drawRoundedRect(QtCore.QRectF(0, y + 1, self.width(), row_h - 2), 7, 7)
            col = KIND_COLORS.get(r.get("kind"), KIND_COLORS["other"])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(QtCore.QPointF(10, y + row_h / 2), 4, 4)
            p.setFont(ui_font(12.5, W.Medium))
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(self.NAME_X, y, self.NAME_W, row_h),
                       Qt.AlignmentFlag.AlignVCenter, r.get("name", ""))
            body = r.get("body") or ""
            tag = r.get("tag") or ""
            x = self.TEXT_X
            p.setFont(ui_font(12.5))
            fm = QtGui.QFontMetrics(p.font())
            if tag and body and not self.privacy:
                label = f"[{tag}]"
                p.setPen(QtGui.QColor("#ff8a3d"))
                p.drawText(QtCore.QRectF(x, y, right - x, row_h), Qt.AlignmentFlag.AlignVCenter, label)
                x += fm.horizontalAdvance(label) + 6
            p.setPen(theme.text2())
            room = max(10.0, right - x)
            # 单行：整段正文压成一行，放不下的部分在行尾省略
            text = fm.elidedText(self._desc_of(r), Qt.TextElideMode.ElideRight, int(room))
            p.drawText(QtCore.QRectF(x, y, room, row_h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            p.setFont(ui_font(11.5, num=True))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(self.width() - self.TIME_W, y, self.TIME_W - 4, row_h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       fmt_when(r.get("time", 0)))


class MessagesPage(Page):
    key, glyph, title, height = "msg", G.MESSAGE, "消息", 270

    def __init__(self, ctx):
        super().__init__(ctx)
        self.tiles = {
            "qq": AppTile("qq", "QQ", G.CHAT),
            "wechat": AppTile("wechat", "微信", G.MESSAGE),
            "mail": AppTile("mail", "邮件", G.MAIL),
            "feishu": AppTile("feishu", "飞书", G.SEND),
        }
        for k, t in self.tiles.items():
            t.clicked.connect(lambda k=k: self._open(k))
        self.hist = HistoryList()
        self.hist.row_clicked.connect(self._open_row)
        self.hist.row_menu.connect(self._show_detail)
        self.popup = MessagePopup()
        self.popup.closed.connect(self._popup_closed)
        sc = ScrollArea()
        lay = QtWidgets.QVBoxLayout(sc.inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.hist)
        lay.addStretch(1)
        clear = PillButton("全部已读", G.CHECK, height=26)
        clear.clicked.connect(self._clear_all)
        # 历史一多就只能往下翻：给一个按应用筛选 + 正文搜索
        self.filter = Segmented(["全部", "QQ", "微信", "邮件", "飞书"])
        self.filter.setFixedWidth(260)
        self.filter.changed.connect(lambda _: self._apply())
        self.search = LineEdit("搜索消息")
        self.search.textChanged.connect(lambda _: self._apply())
        self.search.focus_wanted.connect(self.want_focus)
        head = hbox(self.filter, (self.search, 1), clear, spacing=8)
        self.setLayout(vbox(hbox(*self.tiles.values(), spacing=8), head, (sc, 1), spacing=8))
        self._all: list[dict] = []

    _FILTER_KINDS = ["", "qq", "wechat", "mail", "feishu"]

    def _apply(self):
        """按筛选分段 + 搜索词过滤历史，再交给列表绘制。"""
        kind = self._FILTER_KINDS[self.filter.index] if self.filter.index < len(self._FILTER_KINDS) else ""
        q = self.search.text().strip().lower()
        rows = self._all
        if kind:
            rows = [r for r in rows if r.get("kind") == kind]
        if q:
            # 隐私模式下正文是空的，只剩发送者与标题可搜，这里自然就退化成按人搜
            rows = [r for r in rows
                    if q in " ".join(str(r.get(k) or "") for k in
                                     ("name", "sender", "body", "subject", "tag", "chat_name")).lower()]
        self.hist.set_rows(rows)

    def _show_detail(self, row: dict):
        # 邮件不弹详情：通知里没有正文，弹出来只是重复一遍标题（右键也当作打开网页版）
        if not row:
            return
        if row.get("kind") == "mail":
            self._open_row(row)
            return
        self.popup.show_for(row, QtGui.QCursor.pos())
        # 详情是独立小窗，鼠标一移进去岛就判定「离开了」并在 450ms 后收起，
        # 而 on_hide 又会顺手把详情关掉 —— 看起来就是「右键什么都没发生」。
        # 拿岛上的锁按住它，等详情关掉再松开（closed 由 hideEvent 发出）。
        if self.island:
            self.island.locks.add("popup")

    def _popup_closed(self):
        if self.island:
            self.island.locks.discard("popup")

    def _open_row(self, row: dict):
        """点一条消息：直接打开它所属的应用（QQ / 微信唤出面板，邮件开对应网页版）。"""
        if not row:
            return
        kind = row.get("kind") or ""
        try:
            self.ctx.notify.open(kind, row)
        except TypeError:      # 老接口只有 kind
            self.ctx.notify.open(kind)
        if self.island:
            self.island.collapse()

    def _open(self, kind):
        self.ctx.notify.open(kind)
        if self.island:
            self.island.collapse()

    def _clear_all(self):
        # 只清计数。历史是「记录」，不是「未读」——删掉就再也拿不回来了。
        for k in list(self.ctx.notify.counts):
            self.ctx.notify.clear(k)
        self.refresh()

    def refresh(self):
        counts = self.ctx.notify.counts
        hist = list(self.ctx.notify.history)
        for k, t in self.tiles.items():
            last = next((h for h in hist if h.get("kind") == k), None)
            t.set_count(counts.get(k, 0), fmt_when(last["time"], compact=True) if last else "")
        self.hist.set_privacy(bool(cfg.get("notify.privacy")))
        self._all = hist
        self._apply()

    def on_hide(self):
        super().on_hide()
        if self.popup.isVisible():
            self.popup.hide()

    def on_show(self):
        super().on_show()
        self.refresh()
