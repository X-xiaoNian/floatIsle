# -*- coding: utf-8 -*-
"""主页（正在播放 + 快捷操作 + 自定义启动器）与消息页（QQ / 微信 / 邮件提醒）。"""
from __future__ import annotations

import ctypes
import os
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.bg import launch
from ...core.config import cfg, expand
from ...services.notify import mail_preview, mail_subject
from ..anim import Spring, clamp
from ..theme import KIND_COLORS, G, W, icon_font, theme, ui_font
from ..widgets import (Card, Hoverable, IconButton, Label, LineEdit, PillButton, ScrollArea, Themed, fmt_time,
                       hbox, painter, rounded_pixmap, vbox)
from .base import Page

Qt = QtCore.Qt


# ======================================================================== 播放卡片
class Progress(QtWidgets.QWidget, Themed):
    seek = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(22)
        self.pos_ = 0.0
        self.dur = 0.0
        self.stamp = 0.0
        self.playing = False
        self.hover = 0.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hook_theme()

    def set_state(self, m: dict):
        self.pos_ = float(m.get("position") or 0)
        self.dur = float(m.get("duration") or 0)
        self.stamp = float(m.get("stamp") or time.monotonic())
        self.playing = bool(m.get("playing"))
        self.update()

    def current(self) -> float:
        p = self.pos_ + ((time.monotonic() - self.stamp) if self.playing else 0)
        return clamp(p, 0, self.dur) if self.dur else p

    def mouseReleaseEvent(self, e):
        if self.dur > 0:
            self.seek.emit(clamp(e.position().x() / max(1, self.width()), 0, 1) * self.dur)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        y = 6
        th = 4 + 3 * self.hover
        tr = QtCore.QRectF(0, y - th / 2, r.width(), th)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(tr, th / 2, th / 2)
        cur = self.current()
        if self.dur > 0:
            p.setBrush(theme.text(0.85 + 0.15 * self.hover))
            p.drawRoundedRect(QtCore.QRectF(0, y - th / 2, max(th, r.width() * cur / self.dur), th), th / 2, th / 2)
        p.setFont(ui_font(10.5, num=True))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(0, 10, 60, 12), Qt.AlignmentFlag.AlignLeft, fmt_time(cur))
        if self.dur > 0:
            p.drawText(QtCore.QRectF(r.width() - 60, 10, 60, 12), Qt.AlignmentFlag.AlignRight, fmt_time(self.dur))


class CoverView(QtWidgets.QWidget):
    """封面：悬停时轻微放大上浮，并在身后透出封面主色的柔光。"""
    def __init__(self, size: int, parent=None):
        super().__init__(parent)
        self.size_ = size
        self.pm: QtGui.QPixmap | None = None
        self.glow = QtGui.QColor(255, 255, 255, 0)
        self.h = 0.0
        self.setFixedSize(size + 12, size + 12)

    def set_pixmap(self, pm, glow: QtGui.QColor | None):
        self.pm = pm
        self.glow = glow or QtGui.QColor(255, 255, 255, 0)
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        c = QtCore.QRectF(self.rect()).center()
        s = 1.0 + 0.07 * self.h
        r = QtCore.QRectF(0, 0, self.size_ * s, self.size_ * s)
        r.moveCenter(c - QtCore.QPointF(0, 2.5 * self.h))
        if self.h > 0.01 and self.glow.alpha():
            g = QtGui.QRadialGradient(r.center() + QtCore.QPointF(0, 6), r.width() * 0.75)
            col = QtGui.QColor(self.glow)
            col.setAlpha(round(150 * self.h))
            g.setColorAt(0, col)
            col2 = QtGui.QColor(self.glow)
            col2.setAlpha(0)
            g.setColorAt(1, col2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawEllipse(r.adjusted(-8, -4, 8, 14))
        if self.pm is not None:
            p.drawPixmap(r.toRect(), self.pm)


class CoverTitle(QtWidgets.QWidget):
    """封面在上方居中（正对播放键），标题压在封面下沿、向两侧延伸，但不超出播放卡片。"""
    COVER = 58

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pm: QtGui.QPixmap | None = None
        self.glow = QtGui.QColor(255, 255, 255, 0)
        self.h = 0.0
        self.title = "未在播放"
        self.sub = ""
        self.setFixedHeight(self.COVER + 30)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
        theme.changed.connect(self.update)

    def set_pixmap(self, pm, glow):
        self.pm = pm
        self.glow = glow or QtGui.QColor(255, 255, 255, 0)
        self.update()

    def set_text(self, title, sub):
        self.title, self.sub = title, sub
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        W_ = self.width()
        s = 1.0 + 0.07 * self.h
        size = self.COVER * s
        cr = QtCore.QRectF(0, 0, size, size)
        cr.moveCenter(QtCore.QPointF(W_ / 2, 4 + self.COVER / 2 - 2.5 * self.h))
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
        if self.pm is not None:
            p.drawPixmap(cr.toRect(), self.pm)
        # 标题：压住封面下沿，左右延伸（限制在卡片内），底下垫一块半透明玻璃保证可读
        f = ui_font(13.5, W.DemiBold)
        fm = QtGui.QFontMetrics(f)
        text = self.title + (f"  ·  {self.sub}" if self.sub else "")
        maxw = W_ - 16
        text = fm.elidedText(text, Qt.TextElideMode.ElideRight, int(maxw - 20))
        tw = fm.horizontalAdvance(text) + 20
        tr = QtCore.QRectF((W_ - tw) / 2, cr.bottom() - 12, tw, fm.height() + 8)
        p.setFont(f)
        sh = QtGui.QColor(0, 0, 0, 120) if theme.dark else QtGui.QColor(255, 255, 255, 170)
        p.setPen(sh)
        for dx, dy in ((0, 1), (1, 0), (-1, 0), (0, -1)):
            p.drawText(tr.translated(dx, dy), Qt.AlignmentFlag.AlignCenter, text)
        p.setPen(theme.text())
        p.drawText(tr, Qt.AlignmentFlag.AlignCenter, text)


class MediaCard(Card):
    def __init__(self, ctx, parent=None):
        super().__init__(parent, 20)
        self.ctx = ctx
        self.cover_px: QtGui.QPixmap | None = None
        self.cover = CoverTitle(self)
        self._hov = Spring(0, 260, 0.6, 0.004)
        self._ht = QtCore.QTimer(self, interval=16, timeout=self._hover_tick)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.title = Label("未在播放", 15, W.DemiBold)
        self.artist = Label("", 12.5, level=2)
        self.app = Label("", 11, level=3)
        self.prog = Progress()
        self.prev = IconButton(G.PREV, 34, 15, "上一首")
        self.play = IconButton(G.PLAY, 40, 18, "播放 / 暂停", filled=True)
        self.next = IconButton(G.NEXT, 34, 15, "下一首")
        self.open_btn = PillButton("打开网易云", G.MUSIC, height=28)
        self.prev.clicked.connect(lambda: ctx.media.prev())
        self.next.clicked.connect(lambda: ctx.media.next())
        self.play.clicked.connect(lambda: ctx.media.play_pause())
        self.prog.seek.connect(lambda s: ctx.media.seek(s))
        self.open_btn.clicked.connect(self._open_player)
        self.open_btn.hide()
        self.title.hide()
        self.artist.hide()
        self.app.hide()
        ctrls = hbox(None, self.prev, self.play, self.next, None, spacing=8)   # 播放键正对封面
        self.setLayout(vbox(self.cover, self.prog, ctrls, None, spacing=0, margins=(10, 6, 10, 6)))
        self._tick = QtCore.QTimer(self, interval=500, timeout=self.prog.update)
        self._set_cover(None)

    # --- 悬停动画 ---
    def enterEvent(self, e):
        self._hov.to(1.0, 260, 0.6)
        self._ht.start()

    def leaveEvent(self, e):
        self._hov.to(0.0, 220, 0.8)
        self._ht.start()

    def _hover_tick(self):
        self._hov.step(0.016)
        h = max(0.0, self._hov.x)
        self.cover.h = h
        self.cover.update()
        self.prog.hover = h
        self.prog.update()
        self.update()
        if self._hov.rest:
            self._ht.stop()

    def paintEvent(self, e):
        """不画独立背景，直接嵌在灵动岛玻璃上（悬停时封面 / 进度条有动画）。"""
        return

    def _open_player(self):
        items = [i for i in launcher_rows() if i.get("path")]
        it = next((i for i in items if "cloudmusic" in str(i.get("path", "")).lower()),
                  items[0] if items else None)
        if it:
            self.ctx.windows.open_or_focus(expand(it["path"]), it.get("exe"))

    def _set_cover(self, img):
        px = rounded_pixmap(img, 58, 13) if img is not None else None
        glow = None
        if img is not None:
            q = img if isinstance(img, QtGui.QImage) else img.toImage()
            glow = q.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0)
            h, s_, v, _ = glow.getHsv()
            glow = QtGui.QColor.fromHsv(max(0, h), min(255, int(s_ * 1.4) + 40), max(170, v))
        if px is None:
            pm = QtGui.QPixmap(116, 116)
            pm.fill(Qt.GlobalColor.transparent)
            p = QtGui.QPainter(pm)
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.card(1.6))
            p.drawRoundedRect(QtCore.QRectF(0, 0, 116, 116), 26, 26)
            p.setFont(icon_font(44))
            p.setPen(theme.text(0.6))
            p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, G.MUSIC)
            p.end()
            pm.setDevicePixelRatio(2)
            px = pm
        self.cover.set_pixmap(px, glow)

    def set_cover(self, img):
        self._set_cover(img)

    def set_media(self, m: dict):
        has = bool(m.get("has_session") and m.get("title"))
        self.cover.set_text(m.get("title") or "未在播放", m.get("artist") or "")
        self.play.set_glyph(G.PAUSE if m.get("playing") else G.PLAY)
        self.prog.set_state(m)
        self.prog.setVisible(True)
        self.prog.setEnabled(has and (m.get("duration") or 0) > 0)
        # 按钮始终可用：没有媒体会话（播放器没接入系统媒体控件）时会改发键盘媒体键

        if m.get("playing"):
            self._tick.start()
        else:
            self._tick.stop()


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
    "usage": ("用量", G.PULSE),
    "settings": ("设置", G.GEAR),
}

# 直接跳到某一页的动作：键 -> 导航栏的页面 key
PAGE_ACTIONS = {"clipboard": "clip", "messages": "msg", "usage": "usage", "settings": "cfg"}


def launcher_rows() -> list[dict]:
    """配置里的启动器项（顺带过滤掉手改坏的非 dict 项）。"""
    return [dict(i) for i in (cfg.get("launcher") or []) if isinstance(i, dict)]


def launcher_name(item: dict) -> str:
    act = str(item.get("action") or "")
    if act:
        return str(item.get("name") or (ACTIONS.get(act) or ("", ""))[0] or act)
    base = os.path.basename(str(item.get("path") or ""))
    return str(item.get("name") or base or "?")


_icon_provider = None


def file_icon(path: str, size: int = 64) -> QtGui.QPixmap | None:
    global _icon_provider
    if _icon_provider is None:
        _icon_provider = QtWidgets.QFileIconProvider()
    if not path or not os.path.exists(path):
        return None
    ic = _icon_provider.icon(QtCore.QFileInfo(path))
    pm = ic.pixmap(size, size)
    return None if pm.isNull() else pm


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


class LaunchIcon(Hoverable):
    """启动器里的一格：程序（取 exe 图标）或浮屿动作（取码位图标）。右键出编辑菜单。"""

    def __init__(self, item: dict, opener=None, parent=None, index: int = -1, page=None):
        super().__init__(parent)
        self.item = item
        self.opener = opener
        self.index = index
        self.page = page
        self.path = expand(item.get("path", ""))
        self.glyph = ACTIONS.get(str(item.get("action") or ""), ("", ""))[1]
        icon_spec = item.get("icon", "")
        self.pm = None
        if self.glyph:
            pass                          # 浮屿动作：固定用码位图标
        elif str(icon_spec).startswith("appx:"):
            resolve_appx(icon_spec, self._set_icon)
        else:
            self.pm = file_icon(expand(icon_spec) or self.path)
        if not self.glyph and self.pm is None and "://" in self.path:
            self.glyph = G.GLOBE          # 网址没有文件图标，退一个地球
        self.setFixedSize(44, 44)
        self.setToolTip(f"{launcher_name(item)}\n右键：重命名 / 换图标 / 移动 / 移除")
        self.clicked.connect(self.run)
        self.right_clicked.connect(self._menu)

    def _set_icon(self, path):
        self.pm = file_icon(path)
        self.update()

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
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale() * (1 + 0.06 * self._hover.x)
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        if self._hover.x > 0.01:
            c = theme.hover()
            c.setAlphaF(c.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, 12, 12)
        if self.glyph:
            p.setFont(icon_font(20))
            p.setPen(theme.text(0.85))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.glyph)
        elif self.pm is not None:
            ir = QtCore.QRectF(r.center().x() - 14, r.center().y() - 14, 28, 28)
            p.drawPixmap(ir.toRect(), self.pm)
        else:
            p.setFont(ui_font(15, W.Bold))
            p.setPen(theme.text(0.8))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, launcher_name(self.item)[:1])


class AddTile(Hoverable):
    """虚线小格：点一下加程序或浮屿动作。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(44, 44)
        self.setToolTip("添加启动项")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5)
        s = self.press_scale() * (1 + 0.04 * self._hover.x)
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        pen = QtGui.QPen(theme.text3(0.42 + 0.4 * self._hover.x))
        pen.setWidthF(1.2)
        pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 12, 12)
        p.setFont(icon_font(15))
        p.setPen(theme.text3(0.6 + 0.4 * self._hover.x))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, G.ADD)


class PetWidget(QtWidgets.QWidget):
    """主页中间的大号小形象：眼睛跟随光标，鼠标靠近时开心。"""
    def __init__(self, parent=None, scale: float = 2.3):
        super().__init__(parent)
        from ..compact import PetFace
        self.face = PetFace()
        self.scale = scale
        self.setMinimumWidth(round(64 * scale))
        self._t = QtCore.QTimer(self, interval=16, timeout=self.update)
        self._t.setTimerType(Qt.TimerType.PreciseTimer)
        theme.changed.connect(self.update)

    def showEvent(self, e):
        self._t.start()

    def hideEvent(self, e):
        self._t.stop()

    def paintEvent(self, e):
        p = painter(self)
        c = QtCore.QRectF(self.rect()).center()
        gc = QtCore.QPointF(self.mapToGlobal(c.toPoint()))
        look = QtCore.QPointF(QtGui.QCursor.pos()) - gc
        near = self.rect().adjusted(-24, -24, 24, 24).contains(self.mapFromGlobal(QtGui.QCursor.pos()))
        self.face.paint(p, c.x(), c.y() - 4, self.scale, 1.0, look, near)


class LaunchStrip(QtWidgets.QScrollArea):
    """启动器横条：应用多到放不下时，滚轮横向平滑滚动（不显示滚动条）。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidgetResizable(True)
        self.setFixedHeight(46)
        self.viewport().setAutoFillBackground(False)
        self.setStyleSheet("QScrollArea{background:transparent;border:none}")
        self.viewport().setStyleSheet("background:transparent")
        self.inner = QtWidgets.QWidget()
        self.inner.setObjectName("stripInner")
        self.inner.setStyleSheet("#stripInner{background:transparent}")
        self.setWidget(self.inner)
        self.inner.setAutoFillBackground(False)
        self.row = QtWidgets.QHBoxLayout(self.inner)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(2)
        self._anim = QtCore.QPropertyAnimation(self.horizontalScrollBar(), b"value", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)

    def wheelEvent(self, e):
        bar = self.horizontalScrollBar()
        if bar.maximum() <= 0:
            e.ignore()
            return
        d = e.angleDelta().y() or e.angleDelta().x()
        start = self._anim.endValue() if self._anim.state() == QtCore.QAbstractAnimation.State.Running else bar.value()
        target = max(0, min(bar.maximum(), int(start) - d))
        self._anim.stop()
        self._anim.setStartValue(bar.value())
        self._anim.setEndValue(target)
        self._anim.start()
        e.accept()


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
        m.addAction("添加程序…").triggered.connect(self.pick_program)
        m.addAction("添加文件夹…").triggered.connect(self.pick_folder)
        m.addAction("添加网址…").triggered.connect(self.pick_url)
        m.addAction("添加浮屿动作…").triggered.connect(lambda: self._action_menu(self.add_tile))
        self._attach_menu_lock(m)
        m.popup(QtGui.QCursor.pos())

    def _action_menu(self, anchor):
        from .system import styled_menu
        m = styled_menu(self)
        used = {str(i.get("action") or "") for i in launcher_rows()}
        for key, (label, _glyph) in ACTIONS.items():
            a = m.addAction(label + ("   已添加" if key in used else ""))
            a.setEnabled(key not in used)
            a.triggered.connect(lambda _=False, k=key: self.add_action(k))
        self._attach_menu_lock(m)
        m.popup(anchor.mapToGlobal(QtCore.QPoint(0, anchor.height() + 4)))

    def add_action(self, key: str):
        label = (ACTIONS.get(key) or (key, ""))[0]
        rows = launcher_rows()
        rows.append({"name": label, "action": key})
        self.save_rows(rows)

    def pick_program(self):
        isl = self._hold()
        start = os.path.join(os.environ.get("ProgramData", "C:/ProgramData"),
                            "Microsoft/Windows/Start Menu/Programs")
        if not os.path.isdir(start):
            start = os.path.expanduser("~")
        try:
            dlg = QtWidgets.QFileDialog(None, "选择要加到主页的程序（可多选）", start,
                                       "程序 (*.exe *.lnk *.bat *.cmd *.url);;所有文件 (*.*)")
            dlg.setFileMode(QtWidgets.QFileDialog.FileMode.ExistingFiles)
            # 一律用 Qt 自绘对话框：原生 IFileOpenDialog 会加载 shell 命名空间扩展，
            # 和本进程的毛玻璃 / 分层窗口反复抢 DWM，实测能把进程打崩（0xC0000005）。
            dlg.setOption(QtWidgets.QFileDialog.Option.DontUseNativeDialog, True)
            dlg.setOption(QtWidgets.QFileDialog.Option.DontUseCustomDirectoryIcons, True)
            paths = dlg.selectedFiles() if dlg.exec() else []
        finally:
            self._release(isl)
        if paths:
            self.add_programs(paths)

    def pick_folder(self):
        isl = self._hold()
        try:
            dlg = QtWidgets.QFileDialog(None, "选择要加到主页的文件夹", os.path.expanduser("~"))
            dlg.setFileMode(QtWidgets.QFileDialog.FileMode.Directory)
            dlg.setOption(QtWidgets.QFileDialog.Option.ShowDirsOnly, True)
            dlg.setOption(QtWidgets.QFileDialog.Option.DontUseNativeDialog, True)
            dlg.setOption(QtWidgets.QFileDialog.Option.DontUseCustomDirectoryIcons, True)
            chosen = dlg.selectedFiles() if dlg.exec() else []
        finally:
            self._release(isl)
        if chosen:
            self.add_program(chosen[0])

    def pick_url(self):
        """网址 / 任意 URI：在条尾就地输入，回车添加。"""
        self._inline_edit(len(launcher_rows()), "https://", "回车添加到主页，Esc 取消",
                          self.add_url)

    def add_url(self, url: str) -> bool:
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
        rows.append({"name": host, "path": url})
        self.save_rows(rows)
        return True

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
        m = styled_menu(self)
        m.addAction("重命名…").triggered.connect(lambda: self.rename_row(i))
        if not rows[i].get("action"):
            m.addAction("更换图标…").triggered.connect(lambda: self.pick_icon(i))
        m.addSeparator()
        a = m.addAction("上移")
        a.setEnabled(i > 0)
        a.triggered.connect(lambda: self.move_row(i, -1))
        a = m.addAction("下移")
        a.setEnabled(i < len(rows) - 1)
        a.triggered.connect(lambda: self.move_row(i, 1))
        m.addSeparator()
        m.addAction("从主页移除").triggered.connect(lambda: self.remove_row(i))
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

    def pick_icon(self, i: int):
        isl = self._hold()
        try:
            rows = launcher_rows()
            if not (0 <= i < len(rows)):
                return
            default = expand(str(rows[i].get("icon") or rows[i].get("path") or ""))
            dlg = QtWidgets.QFileDialog(None, "选择图标", os.path.dirname(default) or os.path.expanduser("~"),
                                        "图片与程序 (*.png *.ico *.jpg *.jpeg *.exe *.lnk *.dll);;所有文件 (*.*)")
            dlg.setFileMode(QtWidgets.QFileDialog.FileMode.ExistingFile)
            dlg.setOption(QtWidgets.QFileDialog.Option.DontUseNativeDialog, True)
            dlg.setOption(QtWidgets.QFileDialog.Option.DontUseCustomDirectoryIcons, True)
            chosen = dlg.selectedFiles() if dlg.exec() else []
            path = chosen[0] if chosen else ""
        finally:
            self._release(isl)
        if not path:
            return
        rows = launcher_rows()
        if 0 <= i < len(rows):
            rows[i]["icon"] = str(path).replace("\\", "/")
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


class MessagePopup(QtWidgets.QWidget):
    """右键历史里的一条，弹出详情。只显示通知里带的那些字，不去连服务器。"""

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
        self.head.setStyleSheet(f"color:{fg};background:transparent")
        self.meta.setStyleSheet(f"color:{fg3};background:transparent")
        self.status.setStyleSheet(f"color:{fg2};background:transparent")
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
        name = r.get("name") or {"qq": "QQ", "wechat": "微信", "mail": "邮件"}.get(kind, "消息")
        col = KIND_COLORS.get(kind, KIND_COLORS["other"])
        tag = r.get("tag") or ""
        sender = r.get("sender") or ""
        when = time.strftime("%m-%d %H:%M", time.localtime(r.get("time", 0)))
        head = f'<span style="font-size:17px;font-weight:600">{name}</span>'
        if tag:
            head += f'&nbsp;&nbsp;<span style="font-size:12px;color:#ff8a3d">[{tag}]</span>'
        self.head.setText(head)
        bits = [when]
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
        super().hideEvent(e)

    def _outside_check(self):
        u = ctypes.windll.user32
        down = any(u.GetAsyncKeyState(k) & 0x8000 for k in (0x01, 0x02))
        if not self._armed:
            self._armed = not down
            return
        if down and not self.geometry().contains(QtGui.QCursor.pos()):
            self.hide()


class HistoryList(QtWidgets.QWidget, Themed):
    row_clicked = QtCore.Signal(dict)
    row_menu = QtCore.Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []
        self.privacy = False
        self._hover = -1
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMouseTracking(True)
        self._hook_theme()

    def set_rows(self, rows):
        self.rows = rows[:30]
        self.setFixedHeight(max(30, len(self.rows) * 30))
        self.update()

    def set_privacy(self, on: bool):
        self.privacy = bool(on)
        self.update()

    # ---------- 命中 ----------
    def _row_at(self, y: int) -> int:
        i = int(y) // 30
        return i if 0 <= i < len(self.rows) else -1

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

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            i = self._row_at(e.position().y())
            if i >= 0:
                self.row_clicked.emit(self.rows[i])
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e):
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
        for i, r in enumerate(self.rows):
            y = i * 30
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.hover())
                p.drawRoundedRect(QtCore.QRectF(0, y + 1, self.width(), 28), 7, 7)
            col = KIND_COLORS.get(r.get("kind"), KIND_COLORS["other"])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(QtCore.QPointF(10, y + 15), 4, 4)
            p.setFont(ui_font(12.5, W.Medium))
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(24, y, 80, 30), Qt.AlignmentFlag.AlignVCenter, r.get("name", ""))
            kind = r.get("kind")
            sender = r.get("sender") or ""
            body = r.get("body") or ""
            tag = r.get("tag") or ""
            if kind == "mail":
                # 邮件的 body 是 toast 那整段多行 blob（标题 + 发件人摘要），列表只要标题
                subj = r.get("subject") or mail_subject(body)
                desc = f"{sender}: {subj}" if sender and subj else (subj or "新邮件")
            elif body:
                desc = f"{sender}: {body}" if sender else body
            elif sender:
                desc = f"{sender} 发来消息"
            else:
                desc = "新消息"
            if self.privacy and kind in ("qq", "wechat"):
                desc = "已隐藏（隐私模式）"
            x = 100.0
            right = self.width() - 70
            p.setFont(ui_font(12.5))
            fm = QtGui.QFontMetrics(p.font())
            if tag and body and not self.privacy:
                label = f"[{tag}]"
                p.setPen(QtGui.QColor("#ff8a3d"))
                p.drawText(QtCore.QRectF(x, y, right - x, 30), Qt.AlignmentFlag.AlignVCenter, label)
                x += fm.horizontalAdvance(label) + 6
            p.setPen(theme.text2())
            room = max(10.0, right - x)
            p.drawText(QtCore.QRectF(x, y, room, 30), Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(desc, Qt.TextElideMode.ElideRight, int(room)))
            p.setFont(ui_font(11.5, num=True))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(self.width() - 64, y, 60, 30), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       time.strftime("%H:%M", time.localtime(r.get("time", 0))))


class MessagesPage(Page):
    key, glyph, title, height = "msg", G.MESSAGE, "消息", 270

    def __init__(self, ctx):
        super().__init__(ctx)
        self.tiles = {
            "qq": AppTile("qq", "QQ", G.CHAT),
            "wechat": AppTile("wechat", "微信", G.MESSAGE),
            "mail": AppTile("mail", "邮件", G.MAIL),
        }
        for k, t in self.tiles.items():
            t.clicked.connect(lambda k=k: self._open(k))
        self.hist = HistoryList()
        self.hist.row_clicked.connect(self._open_row)
        self.hist.row_menu.connect(self._show_detail)
        self.popup = MessagePopup()
        sc = ScrollArea()
        lay = QtWidgets.QVBoxLayout(sc.inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.hist)
        lay.addStretch(1)
        clear = PillButton("全部已读", G.CHECK, height=26)
        clear.clicked.connect(self._clear_all)
        head = hbox(None, clear)
        self.setLayout(vbox(hbox(*self.tiles.values(), spacing=8), head, (sc, 1), spacing=8))

    def _show_detail(self, row: dict):
        # 邮件不弹详情：通知里没有正文，弹出来只是重复一遍标题（右键也当作打开网页版）
        if not row:
            return
        if row.get("kind") == "mail":
            self._open_row(row)
            return
        self.popup.show_for(row, QtGui.QCursor.pos())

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
            t.set_count(counts.get(k, 0), time.strftime("%H:%M", time.localtime(last["time"])) if last else "")
        self.hist.set_privacy(bool(cfg.get("notify.privacy")))
        self.hist.set_rows(hist)

    def on_hide(self):
        super().on_hide()
        if self.popup.isVisible():
            self.popup.hide()

    def on_show(self):
        super().on_show()
        self.refresh()
