# -*- coding: utf-8 -*-
"""三角洲行动 · 阿萨拉扑克牌收藏册页面。

一屏（616 × 388）免滚动呈现全套 55 件，支持两档视觉风格（右上角星标一键切换，
默认「标准版」，状态记入插件配置）：
- 标准版：清爽直觉的毛玻璃卡片矩阵，低干扰、高可读。
- 精装闪卡版：微缩实体扑克构图（角标点数 + 中央大花色水印 + 烫金内框 + 琉璃高光）、
  顶稀三卡矢量徽标与径向光晕、点亮翻牌扫光动效、悬停跟随全息折光、悬停联动地图胶囊、
  以及整行/整图/全图鉴毕业多米诺流光波浪（全部动画按需运行，播完自动停表）。
"""
from __future__ import annotations

import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.ui.pages.base import Page
from floatisle.ui.theme import G, W, icon_font, theme, ui_font
from floatisle.ui.widgets import Hoverable, IconButton, Label, Segmented, Themed, hbox, painter, vbox

from .catalog import (
    CARD_BY_ID,
    CATALOG,
    DECK_NORMAL,
    DECK_PRISM,
    DECKS,
    MAPS,
    POKER_CARDS,
    RARITY_HEX,
    RARITY_LABEL,
    RARITY_ORDER,
    SPECIAL_CARDS,
    SUITS,
    TOTAL_COUNT,
    CardSpec,
    progress_stats,
    suit_card_ids,
)
from .gunsmith import GunsmithView
from .store import CollectionStore
from .views import PasswordsView, WorkshopView

Qt = QtCore.Qt

FILTER_ALL = "all"
FILTER_MISSING = "missing"
FILTER_OWNED = "owned"
_FILTER_KEYS = (FILTER_ALL, FILTER_MISSING, FILTER_OWNED)

# 导航栏兜底字形与视觉切换图标（Segoe Fluent Icons）
_GLYPH_GAME = "\uE7FC"
_GLYPH_STAR_OFF = "\uE734"
_GLYPH_STAR_ON = "\uE735"

# 《三角洲行动》官方标志归一化矢量顶点（单连通闭合多边形：非对称 Δ + 内部闪电）
_DELTA_EMBLEM_PTS: tuple[tuple[float, float], ...] = (
    (0.500, 0.055),
    (0.500, 0.312),
    (0.242, 0.770),
    (0.766, 0.770),
    (0.586, 0.453),
    (0.520, 0.555),
    (0.625, 0.555),
    (0.400, 0.742),
    (0.484, 0.602),
    (0.375, 0.602),
    (0.598, 0.222),
    (0.992, 0.906),
    (0.016, 0.906),
)


def draw_delta_emblem(p: QtGui.QPainter, rect: QtCore.QRectF, color: QtGui.QColor, size: float = 17.5) -> None:
    """按官方标志几何比例居中绘制《三角洲行动》矢量图标。"""
    side = min(size, rect.width() - 4.0, rect.height() - 4.0)
    if side <= 0:
        return
    ox = rect.center().x() - side / 2.0
    oy = rect.center().y() - side / 2.0 + 0.5  # 三角形重心偏下，微调视觉居中
    path = QtGui.QPainterPath()
    for i, (nx, ny) in enumerate(_DELTA_EMBLEM_PTS):
        pt = QtCore.QPointF(ox + nx * side, oy + ny * side)
        if i == 0:
            path.moveTo(pt)
        else:
            path.lineTo(pt)
    path.closeSubpath()
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPath(path)

_REVEAL_DUR_S = 0.28
_WAVE_DUR_S = 0.36


def _rarity_color(rarity: str) -> QtGui.QColor:
    dark_hex, light_hex = RARITY_HEX.get(rarity, ("#94a3b8", "#475569"))
    return QtGui.QColor(dark_hex if theme.dark else light_hex)


def _suit_color(is_red: bool, alpha: float = 1.0) -> QtGui.QColor:
    if is_red:
        c = QtGui.QColor("#ff6b6b" if theme.dark else "#d63031")
        c.setAlphaF(alpha)
        return c
    return theme.text(alpha)


def _prism_gradient(r: QtCore.QRectF) -> QtGui.QLinearGradient:
    g = QtGui.QLinearGradient(r.topLeft(), r.topRight())
    if theme.dark:
        g.setColorAt(0.0, QtGui.QColor("#c084fc"))
        g.setColorAt(0.5, QtGui.QColor("#38bdf8"))
        g.setColorAt(1.0, QtGui.QColor("#f472b6"))
    else:
        g.setColorAt(0.0, QtGui.QColor("#7e22ce"))
        g.setColorAt(0.5, QtGui.QColor("#0284c7"))
        g.setColorAt(1.0, QtGui.QColor("#db2777"))
    return g


def _card_tooltip(card: CardSpec, owned: bool, prism: bool) -> str:
    prefix = "炫彩 · " if prism else ""
    state = "已获得（左键取消）" if owned else "未获得（左键标记）"
    rlabel = RARITY_LABEL.get(card.rarity, card.rarity)
    return (
        f"{prefix}{card.name}  [{rlabel}品质]\n"
        f"状态：{state}\n"
        f"推荐地图：{card.map_name}\n"
        f"高爆容器：{card.containers}"
    )


def _draw_glass_specular(p: QtGui.QPainter, r: QtCore.QRectF, radius: float) -> None:
    """左上角细腻的液态玻璃反光弧。"""
    p.save()
    clip = QtGui.QPainterPath()
    clip.addRoundedRect(r, radius, radius)
    p.setClipPath(clip)
    g = QtGui.QLinearGradient(r.topLeft(), QtCore.QPointF(r.left() + r.width() * 0.4, r.top() + r.height() * 0.55))
    hi = 0.22 if theme.dark else 0.42
    g.setColorAt(0.0, QtGui.QColor(255, 255, 255, int(255 * hi)))
    g.setColorAt(0.55, QtGui.QColor(255, 255, 255, int(255 * hi * 0.18)))
    g.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawRect(r)
    p.restore()


def _draw_foil_sheen(
    p: QtGui.QPainter,
    r: QtCore.QRectF,
    radius: float,
    pos: float,
    *,
    holo: bool = False,
    strength: float = 0.34,
) -> None:
    """斜向金属 / 全息折光带（pos ∈ [-0.3, 1.3] 沿对角线扫过）。"""
    if strength <= 0.005:
        return
    p.save()
    clip = QtGui.QPainterPath()
    clip.addRoundedRect(r, radius, radius)
    p.setClipPath(clip)

    span = r.width() + r.height()
    cx = r.left() - r.height() * 0.35 + span * pos
    band = max(16.0, r.width() * 0.48)
    g = QtGui.QLinearGradient(cx - band, r.top(), cx + band, r.bottom())

    def _c(hex_s: str, a: float) -> QtGui.QColor:
        c = QtGui.QColor(hex_s)
        c.setAlphaF(max(0.0, min(1.0, a)))
        return c

    g.setColorAt(0.0, _c("#ffffff", 0.0))
    if holo:
        g.setColorAt(0.28, _c("#c084fc", strength * 0.65))
        g.setColorAt(0.45, _c("#38bdf8", strength * 0.90))
        g.setColorAt(0.55, _c("#fef08a", strength * 0.95))
        g.setColorAt(0.72, _c("#f472b6", strength * 0.65))
    else:
        g.setColorAt(0.35, _c("#fff8e1", strength * 0.32))
        g.setColorAt(0.50, _c("#ffffff", strength))
        g.setColorAt(0.65, _c("#fff8e1", strength * 0.32))
    g.setColorAt(1.0, _c("#ffffff", 0.0))

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawRect(r)
    p.restore()


def _draw_special_emblem(p: QtGui.QPainter, card_id: str, box: QtCore.QRectF, color: QtGui.QColor) -> None:
    """顶稀三卡的极简矢量徽标（牌盒 / 皇冠大王 / 星冠小王）。"""
    p.save()
    p.setPen(QtGui.QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    fill = QtGui.QColor(color)
    fill.setAlphaF(0.22)
    p.setBrush(fill)

    cx, cy = box.center().x(), box.center().y()
    w, h = box.width(), box.height()

    if card_id == "box":
        # 牌盒轮廓 + 顶部开口弧 + 中央小菱形
        card_r = QtCore.QRectF(cx - w * 0.34, cy - h * 0.40, w * 0.68, h * 0.80)
        p.drawRoundedRect(card_r, 3.0, 3.0)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(
            QtCore.QPointF(card_r.left() + 2, card_r.top() + h * 0.22),
            QtCore.QPointF(card_r.right() - 2, card_r.top() + h * 0.22),
        )
        dia = QtGui.QPainterPath()
        dy = cy + h * 0.10
        dr = min(w, h) * 0.15
        dia.moveTo(cx, dy - dr)
        dia.lineTo(cx + dr * 0.82, dy)
        dia.lineTo(cx, dy + dr)
        dia.lineTo(cx - dr * 0.82, dy)
        dia.closeSubpath()
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPath(dia)
    elif card_id == "joker_big":
        # 三峰皇冠
        crown = QtGui.QPainterPath()
        l, r_ = cx - w * 0.38, cx + w * 0.38
        bot, top = cy + h * 0.28, cy - h * 0.28
        mid_y = cy + h * 0.04
        crown.moveTo(l, bot)
        crown.lineTo(l - w * 0.04, top + h * 0.10)
        crown.lineTo(cx - w * 0.16, mid_y)
        crown.lineTo(cx, top)
        crown.lineTo(cx + w * 0.16, mid_y)
        crown.lineTo(r_ + w * 0.04, top + h * 0.10)
        crown.lineTo(r_, bot)
        crown.closeSubpath()
        p.drawPath(crown)
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        for px, py in ((l - w * 0.04, top + h * 0.04), (cx, top - h * 0.05), (r_ + w * 0.04, top + h * 0.04)):
            p.drawEllipse(QtCore.QPointF(px, py), 1.5, 1.5)
    else:
        # 四芒星冠（小王）
        star = QtGui.QPainterPath()
        rx, ry = w * 0.38, h * 0.38
        ix, iy = rx * 0.34, ry * 0.34
        pts = [
            (cx, cy - ry), (cx + ix, cy - iy),
            (cx + rx, cy), (cx + ix, cy + iy),
            (cx, cy + ry), (cx - ix, cy + iy),
            (cx - rx, cy), (cx - ix, cy - iy),
        ]
        star.moveTo(*pts[0])
        for x, y in pts[1:]:
            star.lineTo(x, y)
        star.closeSubpath()
        p.drawPath(star)
    p.restore()


class _CardInteractive(Hoverable):
    """卡牌基类：补充按需翻牌/波浪扫光动效、光标全息追踪与地图悬停联动。"""

    hover_changed = QtCore.Signal(str)  # 悬停进入发 card.map_id，离开为空串

    def __init__(self, card: CardSpec, parent=None):
        super().__init__(parent)
        self.card = card
        self._owned = False
        self._dimmed = False
        self._missing_hl = False
        self._prism = False
        self._fancy = False
        self._mx = 0.5
        self._my = 0.5
        self._hovered = False

        # 按需动画状态（播完自动停表，静置零开销）
        self._anim_mode = ""       # "" | "reveal" | "wave"
        self._anim_start = 0.0
        self._anim_dur = _REVEAL_DUR_S
        self._anim_t = 1.0
        self._fx_timer = QtCore.QTimer(self, interval=16, timeout=self._fx_tick)

    def set_state(
        self,
        owned: bool,
        dimmed: bool,
        prism: bool,
        fancy: bool = False,
        missing_hl: bool = False,
    ) -> None:
        self._owned = owned
        self._dimmed = dimmed
        self._missing_hl = missing_hl and not owned and not dimmed
        self._prism = prism
        self._fancy = fancy
        self.setMouseTracking(fancy)
        self.setToolTip(_card_tooltip(self.card, owned, prism))
        self.update()

    def play_reveal(self) -> None:
        """点亮单卡时的翻牌 + 扫光动效（仅精装模式生效）。"""
        if not self._fancy:
            return
        self._anim_mode = "reveal"
        self._anim_dur = _REVEAL_DUR_S
        self._anim_start = time.perf_counter()
        self._anim_t = 0.0
        if not self._fx_timer.isActive():
            self._fx_timer.start()
        self.update()

    def play_wave(self, delay_ms: int = 0) -> None:
        """毕业波浪扫光（支持按序延迟触发）。"""
        if not self._fancy:
            return
        if delay_ms <= 0:
            self._start_wave()
        else:
            QtCore.QTimer.singleShot(delay_ms, self._start_wave)

    def _start_wave(self) -> None:
        if not self._fancy or not self._owned:
            return
        self._anim_mode = "wave"
        self._anim_dur = _WAVE_DUR_S
        self._anim_start = time.perf_counter()
        self._anim_t = 0.0
        if not self._fx_timer.isActive():
            self._fx_timer.start()
        self.update()

    def _fx_tick(self) -> None:
        t = (time.perf_counter() - self._anim_start) / max(0.05, self._anim_dur)
        if t >= 1.0:
            self._anim_t = 1.0
            self._anim_mode = ""
            self._fx_timer.stop()
        else:
            self._anim_t = t
        self.update()

    def _reveal_scale_x(self) -> float:
        if self._anim_mode != "reveal" or self._anim_t >= 0.56:
            return 1.0
        # 0 → 0.56 完成一次轻快水平翻转
        phase = self._anim_t / 0.56
        return max(0.08, abs(math.cos(math.pi * phase)))

    def _active_sheen(self) -> tuple[float, float] | None:
        """返回 (pos, strength)；无动效与无悬停折光时返回 None。"""
        if self._anim_mode == "reveal":
            if self._anim_t < 0.25:
                return None
            p = (self._anim_t - 0.25) / 0.75
            return (-0.2 + 1.4 * p, 0.52 * math.sin(math.pi * p))
        if self._anim_mode == "wave":
            p = self._anim_t
            return (-0.2 + 1.4 * p, 0.48 * math.sin(math.pi * p))
        if self._fancy and self._owned and not self._dimmed and self._hover.x > 0.02:
            pos = 0.12 + 0.76 * self._mx + 0.12 * (self._my - 0.5)
            return (pos, 0.34 * self._hover.x)
        return None

    def enterEvent(self, e) -> None:
        super().enterEvent(e)
        self._hovered = True
        self.hover_changed.emit(self.card.map_id)

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self._hovered = False
        self.hover_changed.emit("")

    def mouseMoveEvent(self, e) -> None:
        super().mouseMoveEvent(e)
        if self._fancy and self._owned:
            w = max(1, self.width())
            h = max(1, self.height())
            self._mx = max(0.0, min(1.0, e.position().x() / w))
            self._my = max(0.0, min(1.0, e.position().y() / h))
            self.update()


class _RarityProgressBar(QtWidgets.QWidget, Themed):
    """按品质分段的细进度条；炫彩模式下改为流光渐变。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._by_rarity: dict[str, int] = {r: 0 for r in RARITY_ORDER}
        self._total = TOTAL_COUNT
        self._count = 0
        self._prism = False
        self.setFixedHeight(5)
        self._hook_theme()

    def set_data(self, stats: dict, prism: bool) -> None:
        self._by_rarity = dict(stats["by_rarity"])
        self._total = max(1, int(stats["total"]))
        self._count = int(stats["count"])
        self._prism = prism
        self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        rad = r.height() / 2.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(r, rad, rad)
        if self._count <= 0:
            return

        clip = QtGui.QPainterPath()
        clip.addRoundedRect(r, rad, rad)
        p.setClipPath(clip)

        if self._prism:
            w = r.width() * (self._count / self._total)
            fill = QtCore.QRectF(r.x(), r.y(), max(rad * 2, w), r.height())
            p.setBrush(_prism_gradient(r))
            p.drawRect(fill)
            return

        x = r.x()
        for rarity in RARITY_ORDER:
            n = self._by_rarity.get(rarity, 0)
            if n <= 0:
                continue
            seg_w = r.width() * (n / self._total)
            p.setBrush(_rarity_color(rarity))
            p.drawRect(QtCore.QRectF(x, r.y(), seg_w + 0.6, r.height()))
            x += seg_w


class _SpecialCard(_CardInteractive):
    """顶稀横卡（阿萨拉牌盒 / 大王 / 小王）。"""

    def __init__(self, card: CardSpec, parent=None):
        super().__init__(card, parent)
        self.setFixedHeight(46)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        sx = self._reveal_scale_x() if self._fancy else 1.0
        lift = -1.2 * self._hover.x if (self._fancy and self._owned and not self._dimmed) else 0.0
        p.translate(r.center().x(), r.center().y() + lift)
        p.scale(s * sx, s)
        p.translate(-r.center())
        if self._dimmed:
            p.setOpacity(0.24)

        if self._fancy:
            self._paint_fancy(p, r)
        else:
            self._paint_standard(p, r)

    def _paint_standard(self, p: QtGui.QPainter, r: QtCore.QRectF) -> None:
        rc = _rarity_color(self.card.rarity)
        hov = self._hover.x

        if self._owned:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() + (0.14 if theme.dark else 0.10) + 0.06 * hov))
            border = QtGui.QColor(rc)
            border.setAlphaF(0.68 if theme.dark else 0.55)
            pen = QtGui.QPen(border, 1.2)
        elif self._missing_hl:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() + (0.16 if theme.dark else 0.12) + 0.06 * hov))
            border = QtGui.QColor(rc)
            border.setAlphaF(0.85 if theme.dark else 0.72)
            pen = QtGui.QPen(border, 1.3)
        else:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(bg.alphaF() * (0.48 + 0.25 * hov))
            border = theme.text(0.18 + 0.18 * hov)
            pen = QtGui.QPen(border, 1.0, Qt.PenStyle.DashLine)

        p.setBrush(bg)
        p.setPen(pen)
        p.drawRoundedRect(r, 10, 10)

        if self._missing_hl:
            tint = QtGui.QColor(rc)
            tint.setAlphaF(0.12 if theme.dark else 0.09)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tint)
            p.drawRoundedRect(r, 10, 10)

        bar = QtCore.QRectF(r.x() + 5, r.y() + 8, 3.5, r.height() - 16)
        p.setPen(Qt.PenStyle.NoPen)
        if self._owned and self._prism:
            p.setBrush(_prism_gradient(QtCore.QRectF(r.x(), r.y(), r.width(), 4)))
        else:
            bar_c = QtGui.QColor(rc)
            if not self._owned and not self._missing_hl:
                bar_c.setAlphaF(0.45)
            p.setBrush(bar_c)
        p.drawRoundedRect(bar, 1.8, 1.8)

        lit = self._owned or self._missing_hl
        tx = r.x() + 15
        tw = r.width() - 44
        p.setFont(ui_font(12.5, W.DemiBold if lit else W.Medium))
        p.setPen(theme.text(0.96) if lit else theme.text2(0.75))
        p.drawText(QtCore.QRectF(tx, r.y() + 6, tw, 18), Qt.AlignmentFlag.AlignVCenter, self.card.name)

        sub = f"{RARITY_LABEL[self.card.rarity]} · {self.card.map_name}"
        p.setFont(ui_font(10.5, W.Normal))
        p.setPen(theme.text3(0.88 if lit else 0.7))
        p.drawText(QtCore.QRectF(tx, r.y() + 24, tw, 15), Qt.AlignmentFlag.AlignVCenter, sub)

        self._paint_badge(p, r, rc, hov)

    def _paint_fancy(self, p: QtGui.QPainter, r: QtCore.QRectF) -> None:
        rc = _rarity_color(self.card.rarity)
        hov = self._hover.x

        if self._owned:
            # 基底渐变 + 径向品质光晕
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() + (0.20 if theme.dark else 0.16) + 0.06 * hov))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, 10, 10)

            p.save()
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(r, 10, 10)
            p.setClipPath(clip)
            glow = QtGui.QRadialGradient(r.left() + 26, r.center().y(), r.width() * 0.62)
            gc = QtGui.QColor(rc)
            gc.setAlphaF((0.28 if theme.dark else 0.18) + 0.10 * hov)
            glow.setColorAt(0.0, gc)
            glow.setColorAt(1.0, QtGui.QColor(rc.red(), rc.green(), rc.blue(), 0))
            p.setBrush(glow)
            p.drawRect(r)
            p.restore()

            _draw_glass_specular(p, r, 10)

            # 外框 + 烫金细内框
            p.setBrush(Qt.BrushStyle.NoBrush)
            if self._prism:
                p.setPen(QtGui.QPen(QtGui.QBrush(_prism_gradient(r)), 1.4))
            else:
                border = QtGui.QColor(rc)
                border.setAlphaF(0.82 if theme.dark else 0.68)
                p.setPen(QtGui.QPen(border, 1.3))
            p.drawRoundedRect(r, 10, 10)

            inner = r.adjusted(2.8, 2.8, -2.8, -2.8)
            in_c = QtGui.QColor(rc)
            in_c.setAlphaF(0.32 if theme.dark else 0.28)
            p.setPen(QtGui.QPen(in_c, 0.75))
            p.drawRoundedRect(inner, 7.5, 7.5)
        elif self._missing_hl:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() + (0.20 if theme.dark else 0.16) + 0.06 * hov))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, 10, 10)

            p.save()
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(r, 10, 10)
            p.setClipPath(clip)
            glow = QtGui.QRadialGradient(r.left() + 26, r.center().y(), r.width() * 0.68)
            gc = QtGui.QColor(rc)
            gc.setAlphaF((0.26 if theme.dark else 0.18) + 0.08 * hov)
            glow.setColorAt(0.0, gc)
            glow.setColorAt(1.0, QtGui.QColor(rc.red(), rc.green(), rc.blue(), 0))
            p.setBrush(glow)
            p.drawRect(r)
            p.restore()

            _draw_glass_specular(p, r, 10)
            p.setBrush(Qt.BrushStyle.NoBrush)
            bd = QtGui.QColor(rc)
            bd.setAlphaF(0.86 if theme.dark else 0.74)
            p.setPen(QtGui.QPen(bd, 1.3))
            p.drawRoundedRect(r, 10, 10)
            in_c = QtGui.QColor(rc)
            in_c.setAlphaF(0.32 if theme.dark else 0.28)
            p.setPen(QtGui.QPen(in_c, 0.75))
            p.drawRoundedRect(r.adjusted(2.8, 2.8, -2.8, -2.8), 7.5, 7.5)
        else:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(bg.alphaF() * (0.42 + 0.26 * hov))
            p.setBrush(bg)
            p.setPen(QtGui.QPen(theme.text(0.16 + 0.18 * hov), 1.0, Qt.PenStyle.DashLine))
            p.drawRoundedRect(r, 10, 10)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(theme.text(0.08), 0.7))
            p.drawRoundedRect(r.adjusted(3, 3, -3, -3), 7.5, 7.5)

        lit = self._owned or self._missing_hl
        # 左侧矢量徽标
        emb_r = QtCore.QRectF(r.x() + 10, r.center().y() - 12, 24, 24)
        emb_c = QtGui.QColor(rc)
        if not lit:
            emb_c.setAlphaF(0.45)
        _draw_special_emblem(p, self.card.id, emb_r, emb_c)

        tx = r.x() + 38
        tw = r.width() - 66
        p.setFont(ui_font(12.5, W.Bold if lit else W.Medium))
        p.setPen(theme.text(0.96) if lit else theme.text2(0.72))
        p.drawText(QtCore.QRectF(tx, r.y() + 6, tw, 18), Qt.AlignmentFlag.AlignVCenter, self.card.name)

        sub = f"{RARITY_LABEL[self.card.rarity]} · {self.card.map_name}"
        p.setFont(ui_font(10.2, W.Normal))
        p.setPen(theme.text3(0.88 if lit else 0.68))
        p.drawText(QtCore.QRectF(tx, r.y() + 24, tw, 15), Qt.AlignmentFlag.AlignVCenter, sub)

        self._paint_badge(p, r, rc, hov)

        sheen = self._active_sheen()
        if sheen is not None:
            _draw_foil_sheen(p, r, 10, sheen[0], holo=True, strength=sheen[1])

    def _paint_badge(self, p: QtGui.QPainter, r: QtCore.QRectF, rc: QtGui.QColor, hov: float) -> None:
        badge = QtCore.QRectF(r.right() - 25, r.center().y() - 9, 18, 18)
        if self._owned:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(rc)
            p.drawEllipse(badge)
            p.setFont(icon_font(10))
            p.setPen(QtGui.QColor("#ffffff"))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, G.CHECK)
        elif self._missing_hl:
            p.setBrush(Qt.BrushStyle.NoBrush)
            ring = QtGui.QColor(rc)
            ring.setAlphaF(0.88)
            p.setPen(QtGui.QPen(ring, 1.5))
            p.drawEllipse(badge)
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(theme.text(0.24 + 0.16 * hov), 1.2))
            p.drawEllipse(badge)


class _PokerTile(_CardInteractive):
    """4×13 矩阵中的单张微缩扑克牌。"""

    def __init__(self, card: CardSpec, parent=None):
        super().__init__(card, parent)
        self.setFixedHeight(44)
        self.setMinimumWidth(36)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        s = self.press_scale()
        sx = self._reveal_scale_x() if self._fancy else 1.0
        lift = -1.4 * self._hover.x if (self._fancy and self._owned and not self._dimmed) else 0.0
        p.translate(r.center().x(), r.center().y() + lift)
        p.scale(s * sx, s)
        p.translate(-r.center())
        if self._dimmed:
            p.setOpacity(0.20)

        if self._fancy:
            self._paint_fancy(p, r)
        else:
            self._paint_standard(p, r)

    def _paint_standard(self, p: QtGui.QPainter, r: QtCore.QRectF) -> None:
        rc = _rarity_color(self.card.rarity)
        hov = self._hover.x

        if self._owned:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() + (0.16 if theme.dark else 0.12) + 0.06 * hov))
            border = QtGui.QColor(rc)
            border.setAlphaF(0.62 if theme.dark else 0.50)
            p.setBrush(bg)
            p.setPen(QtGui.QPen(border, 1.1))
            p.drawRoundedRect(r, 7, 7)

            stripe = QtCore.QRectF(r.x() + 5, r.y() + 2.5, r.width() - 10, 2.8)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_prism_gradient(stripe) if self._prism else rc)
            p.drawRoundedRect(stripe, 1.4, 1.4)

            p.setFont(icon_font(8))
            p.setPen(rc)
            p.drawText(
                QtCore.QRectF(r.right() - 12, r.y() + 5, 10, 10),
                Qt.AlignmentFlag.AlignCenter,
                G.CHECK,
            )

            p.setFont(ui_font(13, W.Bold, num=True))
            p.setPen(_suit_color(self.card.is_red_suit, 0.96))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 10, r.width(), 19),
                Qt.AlignmentFlag.AlignCenter,
                self.card.rank,
            )
            p.setFont(ui_font(9.5, W.Normal))
            p.setPen(_suit_color(self.card.is_red_suit, 0.72))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 28, r.width(), 13),
                Qt.AlignmentFlag.AlignCenter,
                self.card.suit_sym,
            )
        elif self._missing_hl:
            # 「缺牌」筛选点亮态：醒目品质色实线框 + 柔和底晕 + 高对比度点数，一眼锁定缺牌
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() + (0.18 if theme.dark else 0.14) + 0.06 * hov))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, 7, 7)

            tint = QtGui.QColor(rc)
            tint.setAlphaF(0.16 if theme.dark else 0.12)
            p.setBrush(tint)
            p.drawRoundedRect(r, 7, 7)

            bd = QtGui.QColor(rc)
            bd.setAlphaF(0.85 if theme.dark else 0.72)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(bd, 1.25))
            p.drawRoundedRect(r, 7, 7)

            stripe = QtCore.QRectF(r.x() + 6, r.y() + 2.5, r.width() - 12, 2.6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(rc)
            p.drawRoundedRect(stripe, 1.3, 1.3)

            p.setFont(ui_font(13, W.Bold, num=True))
            p.setPen(_suit_color(self.card.is_red_suit, 0.96))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 10, r.width(), 19),
                Qt.AlignmentFlag.AlignCenter,
                self.card.rank,
            )
            p.setFont(ui_font(9.5, W.Normal))
            p.setPen(_suit_color(self.card.is_red_suit, 0.78))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 28, r.width(), 13),
                Qt.AlignmentFlag.AlignCenter,
                self.card.suit_sym,
            )
        else:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(bg.alphaF() * (0.38 + 0.30 * hov))
            border = theme.text(0.15 + 0.20 * hov)
            p.setBrush(bg)
            p.setPen(QtGui.QPen(border, 0.9, Qt.PenStyle.DashLine))
            p.drawRoundedRect(r, 7, 7)

            dot = QtGui.QColor(rc)
            dot.setAlphaF(0.68 + 0.25 * hov)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot)
            p.drawEllipse(QtCore.QRectF(r.x() + 4.5, r.y() + 4.5, 4.2, 4.2))

            p.setFont(ui_font(12.5, W.Medium, num=True))
            p.setPen(theme.text3(0.75 + 0.20 * hov))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 11, r.width(), 22),
                Qt.AlignmentFlag.AlignCenter,
                self.card.rank,
            )

    def _paint_fancy(self, p: QtGui.QPainter, r: QtCore.QRectF) -> None:
        rc = _rarity_color(self.card.rarity)
        hov = self._hover.x
        high_rarity = self.card.rarity in ("purple", "blue")

        if self._owned:
            # 悬停底部品质反光
            if hov > 0.02 and not self._dimmed:
                halo = QtGui.QColor(rc)
                halo.setAlphaF(0.26 * hov)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawRoundedRect(r.adjusted(-0.8, 0.8, 0.8, 1.4), 8, 8)

            # 牌面底色（微纸感 / 琉璃渐变）
            base = QtGui.QColor(theme.card())
            base.setAlphaF(min(1.0, base.alphaF() + (0.22 if theme.dark else 0.18) + 0.06 * hov))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(base)
            p.drawRoundedRect(r, 7, 7)

            # 右下角淡淡品质色晕
            p.save()
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(r, 7, 7)
            p.setClipPath(clip)
            rg = QtGui.QRadialGradient(r.right(), r.bottom(), r.width() * 1.15)
            tint = QtGui.QColor(rc)
            tint.setAlphaF((0.22 if high_rarity else 0.14) if theme.dark else (0.14 if high_rarity else 0.09))
            rg.setColorAt(0.0, tint)
            rg.setColorAt(1.0, QtGui.QColor(rc.red(), rc.green(), rc.blue(), 0))
            p.setBrush(rg)
            p.drawRect(r)
            p.restore()

            _draw_glass_specular(p, r, 7)

            # 外边框 + 烫金细内框
            p.setBrush(Qt.BrushStyle.NoBrush)
            if self._prism:
                p.setPen(QtGui.QPen(QtGui.QBrush(_prism_gradient(r)), 1.25))
            else:
                bd = QtGui.QColor(rc)
                bd.setAlphaF((0.76 if high_rarity else 0.58) if theme.dark else 0.56)
                p.setPen(QtGui.QPen(bd, 1.15))
            p.drawRoundedRect(r, 7, 7)

            in_c = QtGui.QColor(rc)
            in_c.setAlphaF(0.32 if high_rarity else 0.20)
            p.setPen(QtGui.QPen(in_c, 0.7))
            p.drawRoundedRect(r.adjusted(2.4, 2.4, -2.4, -2.4), 5.0, 5.0)

            # 中央大花色水印（经典扑克中心剪影）
            p.setFont(ui_font(21, W.Normal))
            p.setPen(_suit_color(self.card.is_red_suit, 0.24 if theme.dark else 0.20))
            p.drawText(
                QtCore.QRectF(r.x() + 2, r.y() + 8, r.width() - 2, r.height() - 10),
                Qt.AlignmentFlag.AlignCenter,
                self.card.suit_sym,
            )

            # 左上角精致点数 + 小花色
            p.setFont(ui_font(11.5 if len(self.card.rank) == 1 else 10.2, W.Bold, num=True))
            p.setPen(_suit_color(self.card.is_red_suit, 0.96))
            p.drawText(
                QtCore.QRectF(r.x() + 4.5, r.y() + 3.5, r.width() - 9, 15),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.card.rank,
            )
            p.setFont(ui_font(8.5, W.Normal))
            p.setPen(_suit_color(self.card.is_red_suit, 0.82))
            p.drawText(
                QtCore.QRectF(r.x() + 5.0, r.y() + 16.5, 12, 11),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.card.suit_sym,
            )

            # 右下角小勾
            p.setFont(icon_font(7.5))
            p.setPen(rc)
            p.drawText(
                QtCore.QRectF(r.right() - 12.5, r.bottom() - 12.5, 10, 10),
                Qt.AlignmentFlag.AlignCenter,
                G.CHECK,
            )

            # 鼠标全息折光 / 翻牌扫光 / 毕业波浪
            sheen = self._active_sheen()
            if sheen is not None:
                use_holo = self._prism or self.card.rarity == "purple"
                _draw_foil_sheen(p, r, 7, sheen[0], holo=use_holo, strength=sheen[1])
        elif self._missing_hl:
            # 精装「缺牌」点亮态：亮卡基底 + 品质色光晕 + 玻璃反光 + 清晰点数与花色（无勾以示未收）
            base = QtGui.QColor(theme.card())
            base.setAlphaF(min(1.0, base.alphaF() + (0.22 if theme.dark else 0.18) + 0.06 * hov))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(base)
            p.drawRoundedRect(r, 7, 7)

            p.save()
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(r, 7, 7)
            p.setClipPath(clip)
            rg = QtGui.QRadialGradient(r.center().x(), r.center().y(), r.width() * 0.95)
            tint = QtGui.QColor(rc)
            tint.setAlphaF(0.24 if theme.dark else 0.16)
            rg.setColorAt(0.0, tint)
            rg.setColorAt(1.0, QtGui.QColor(rc.red(), rc.green(), rc.blue(), 0))
            p.setBrush(rg)
            p.drawRect(r)
            p.restore()

            _draw_glass_specular(p, r, 7)

            p.setBrush(Qt.BrushStyle.NoBrush)
            bd = QtGui.QColor(rc)
            bd.setAlphaF(0.86 if theme.dark else 0.74)
            p.setPen(QtGui.QPen(bd, 1.25))
            p.drawRoundedRect(r, 7, 7)

            in_c = QtGui.QColor(rc)
            in_c.setAlphaF(0.32 if theme.dark else 0.26)
            p.setPen(QtGui.QPen(in_c, 0.7))
            p.drawRoundedRect(r.adjusted(2.4, 2.4, -2.4, -2.4), 5.0, 5.0)

            p.setFont(ui_font(20, W.Normal))
            p.setPen(_suit_color(self.card.is_red_suit, 0.24 if theme.dark else 0.20))
            p.drawText(
                QtCore.QRectF(r.x() + 2, r.y() + 8, r.width() - 2, r.height() - 10),
                Qt.AlignmentFlag.AlignCenter,
                self.card.suit_sym,
            )

            p.setFont(ui_font(12 if len(self.card.rank) == 1 else 10.5, W.Bold, num=True))
            p.setPen(_suit_color(self.card.is_red_suit, 0.96))
            p.drawText(
                QtCore.QRectF(r.x() + 4.5, r.y() + 3.5, r.width() - 9, 15),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.card.rank,
            )
            p.setFont(ui_font(8.5, W.Normal))
            p.setPen(_suit_color(self.card.is_red_suit, 0.85))
            p.drawText(
                QtCore.QRectF(r.x() + 5.0, r.y() + 16.5, 12, 11),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.card.suit_sym,
            )
        else:
            # 收藏册空槽感：虚线外框 + 极淡实线内槽 + 隐约花色剪影
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(bg.alphaF() * (0.34 + 0.28 * hov))
            p.setBrush(bg)
            p.setPen(QtGui.QPen(theme.text(0.14 + 0.18 * hov), 0.9, Qt.PenStyle.DashLine))
            p.drawRoundedRect(r, 7, 7)

            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(theme.text(0.07 + 0.08 * hov), 0.65))
            p.drawRoundedRect(r.adjusted(2.6, 2.6, -2.6, -2.6), 4.8, 4.8)

            # 隐约中心花色水印
            p.setFont(ui_font(17, W.Normal))
            p.setPen(theme.text3(0.14 + 0.10 * hov))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 6, r.width(), r.height() - 6),
                Qt.AlignmentFlag.AlignCenter,
                self.card.suit_sym,
            )

            # 左上角品质色点
            dot = QtGui.QColor(rc)
            dot.setAlphaF(0.68 + 0.25 * hov)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot)
            p.drawEllipse(QtCore.QRectF(r.x() + 4.8, r.y() + 4.8, 4.0, 4.0))

            # 暗态点数
            p.setFont(ui_font(12, W.Medium, num=True))
            p.setPen(theme.text3(0.72 + 0.22 * hov))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 11, r.width(), 22),
                Qt.AlignmentFlag.AlignCenter,
                self.card.rank,
            )


class _SuitHeader(Hoverable):
    """行首花色标：显示花色与当前收集数，点击/右键可整行全选/清空。"""

    def __init__(self, suit_id: str, sym: str, cn_name: str, is_red: bool, parent=None):
        super().__init__(parent)
        self.suit_id = suit_id
        self.sym = sym
        self.cn_name = cn_name
        self.is_red = is_red
        self._count = 0
        self.setFixedSize(28, 44)
        self.setToolTip(f"{cn_name}（点击或右键可整行全选 / 清空）")

    def set_count(self, n: int) -> None:
        if n != self._count:
            self._count = n
            self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        if self._hover.x > 0.01:
            bg = QtGui.QColor(theme.hover())
            bg.setAlphaF(bg.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r.adjusted(1, 2, -1, -2), 7, 7)

        p.setFont(ui_font(15, W.DemiBold))
        p.setPen(_suit_color(self.is_red, 0.92))
        p.drawText(QtCore.QRectF(r.x(), r.y() + 5, r.width(), 20), Qt.AlignmentFlag.AlignCenter, self.sym)

        p.setFont(ui_font(9.5, W.Medium, num=True))
        done = self._count >= 13
        p.setPen(_rarity_color("green") if done else theme.text3(0.85))
        p.drawText(
            QtCore.QRectF(r.x(), r.y() + 26, r.width(), 13),
            Qt.AlignmentFlag.AlignCenter,
            f"{self._count}/13",
        )


class _MapPill(Hoverable):
    """底部「去哪刷」地图胶囊：显示该图缺牌数，点击就地高亮，支持悬停联动微亮。"""

    def __init__(self, map_id: str, map_name: str, parent=None):
        super().__init__(parent)
        self.map_id = map_id
        self.map_name = map_name
        self._missing = 0
        self._selected = False
        self._linked = False
        self.setFixedHeight(26)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)

    def set_state(self, missing: int, selected: bool) -> None:
        self._missing = missing
        self._selected = selected
        if missing == 0:
            self.setToolTip(f"{self.map_name}：推荐卡牌已全部毕业（点击仍可高亮查看）")
        else:
            self.setToolTip(f"{self.map_name}：还缺 {missing} 张推荐卡牌（点击高亮）")
        self.update()

    def set_linked(self, on: bool) -> None:
        if on != self._linked:
            self._linked = on
            self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        hov = self._hover.x

        if self._selected:
            bg = QtGui.QColor(theme.on_color())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            fg = theme.on_fg(0.98)
        elif self._linked:
            accent = QtGui.QColor(theme.on_color())
            bg = QtGui.QColor(accent)
            bg.setAlphaF(0.22 if theme.dark else 0.14)
            p.setBrush(bg)
            bd = QtGui.QColor(accent)
            bd.setAlphaF(0.85)
            p.setPen(QtGui.QPen(bd, 1.2))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            fg = theme.text(0.96)
        elif self._missing == 0:
            ok_c = QtGui.QColor("#4ade80" if theme.dark else "#15803d")
            bg = QtGui.QColor(ok_c)
            bg.setAlphaF((0.14 if theme.dark else 0.10) + 0.08 * hov)
            p.setBrush(bg)
            bd = QtGui.QColor(ok_c)
            bd.setAlphaF(0.45 + 0.25 * hov)
            p.setPen(QtGui.QPen(bd, 0.95))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            fg = ok_c
        else:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() * (0.65 + 0.35 * hov)))
            p.setBrush(bg)
            p.setPen(QtGui.QPen(theme.text(0.14 + 0.16 * hov), 0.9))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            fg = theme.text(0.88)

        suffix = "✓" if self._missing == 0 else f"缺{self._missing}"
        p.setFont(ui_font(11, W.DemiBold if (self._selected or self._linked) else W.Medium))
        p.setPen(fg)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, f"{self.map_name} {suffix}")


class _Hairline(QtWidgets.QWidget, Themed):
    """顶栏与内容区之间的 1px 渐隐分隔光丝。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)
        self._hook_theme()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        g = QtGui.QLinearGradient(r.topLeft(), r.topRight())
        edge = theme.text(0.0)
        mid = theme.text(0.14 if theme.dark else 0.12)
        g.setColorAt(0.0, edge)
        g.setColorAt(0.12, mid)
        g.setColorAt(0.88, mid)
        g.setColorAt(1.0, edge)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawRect(r)


class DeltaPokerPage(Page):
    """三角洲行动桌面小助手：阿萨拉扑克牌收藏册 · 每日密码门 · 特勤处制造台收益。"""

    key = "delta_poker"
    glyph = _GLYPH_GAME
    title = "三角洲行动"
    height = 420

    def paint_glyph(
        self,
        p: QtGui.QPainter,
        rect: QtCore.QRectF,
        color: QtGui.QColor,
        active: bool = False,
    ) -> None:
        """导航栏自定义图标绘制：使用重绘的《三角洲行动》官方矢量标志。"""
        draw_delta_emblem(p, rect, color)

    def __init__(self, ctx=None, store: CollectionStore | None = None):
        super().__init__(ctx)
        self.store = store if store is not None else CollectionStore(ctx)
        self._filter = FILTER_ALL
        self._map_filter: str | None = None
        self._hover_map: str = ""

        self._special_widgets: dict[str, _SpecialCard] = {}
        self._poker_widgets: dict[str, _PokerTile] = {}
        self._suit_headers: dict[str, _SuitHeader] = {}
        self._map_pills: dict[str, _MapPill] = {}

        self._build_ui()
        self._sync_ui()

    def _build_ui(self) -> None:
        root = vbox(spacing=6, margins=(4, 2, 4, 4))
        self.setLayout(root)

        # 顶层模块切换栏：扑克牌 / 每日密码 / 制造台 / 改枪码 + 视觉增强切换
        nav = hbox(spacing=6)
        self._tab_seg = Segmented(["扑克牌", "每日密码", "制造台", "改枪码"], height=26)
        self._tab_seg.changed.connect(self._on_tab_changed)
        nav.addWidget(self._tab_seg)
        nav.addStretch(1)

        self._fancy_btn = IconButton(_GLYPH_STAR_OFF, size=26, icon_px=13)
        self._fancy_btn.clicked.connect(self._on_toggle_fancy)
        nav.addWidget(self._fancy_btn)
        root.addLayout(nav)
        root.addWidget(_Hairline())

        # 四视图堆栈
        self._stack = QtWidgets.QStackedWidget()
        self._stack.addWidget(self._build_poker_view())
        self._pwd_view = PasswordsView(self.store)
        self._stack.addWidget(self._pwd_view)
        self._ws_view = WorkshopView(self.store)
        self._stack.addWidget(self._ws_view)
        self._gun_view = GunsmithView(self.store, on_focus=self.want_focus)
        self._stack.addWidget(self._gun_view)
        root.addWidget(self._stack, 1)

    def _build_poker_view(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        lay = vbox(spacing=7, margins=(0, 0, 0, 0))
        panel.setLayout(lay)

        # 1) 顶栏：卡组切换 + 总进度 + 筛选 + 清空
        top = hbox(spacing=6)
        self._deck_seg = Segmented([label for _, label in DECKS], height=24)
        self._deck_seg.set_index(1 if self.store.deck == DECK_PRISM else 0)
        self._deck_seg.changed.connect(self._on_deck_changed)
        top.addWidget(self._deck_seg)

        self._summary_lbl = Label("0/55 · 0%", px=12, weight=W.DemiBold, num=True)
        top.addWidget(self._summary_lbl, 1)

        self._filter_seg = Segmented(["全部", "缺牌", "已收"], height=24)
        self._filter_seg.changed.connect(self._on_filter_changed)
        top.addWidget(self._filter_seg)

        self._reset_btn = IconButton(G.TRASH, size=24, icon_px=12, tip="清空当前进度")
        self._reset_btn.clicked.connect(self._open_reset_menu)
        top.addWidget(self._reset_btn)
        lay.addLayout(top)

        # 2) 分段进度条
        self._progress = _RarityProgressBar()
        lay.addWidget(self._progress)

        # 3) 顶稀三卡（牌盒 / 大王 / 小王）
        sp_row = hbox(spacing=8)
        for card in SPECIAL_CARDS:
            w = _SpecialCard(card)
            w.clicked.connect(lambda cid=card.id: self._on_card_clicked(cid))
            w.hover_changed.connect(self._on_card_hovered)
            self._special_widgets[card.id] = w
            sp_row.addWidget(w, 1)
        lay.addLayout(sp_row)

        # 4) 4×13 扑克矩阵
        grid_box = vbox(spacing=5)
        for suit_id, sym, cn_name, is_red in SUITS:
            row = hbox(spacing=4)
            hdr = _SuitHeader(suit_id, sym, cn_name, is_red)
            hdr.right_clicked.connect(lambda s=suit_id, h=hdr: self._open_suit_menu(s, h))
            hdr.clicked.connect(lambda s=suit_id, h=hdr: self._open_suit_menu(s, h))
            self._suit_headers[suit_id] = hdr
            row.addWidget(hdr)

            for card in POKER_CARDS:
                if card.suit != suit_id:
                    continue
                tile = _PokerTile(card)
                tile.clicked.connect(lambda cid=card.id: self._on_card_clicked(cid))
                tile.hover_changed.connect(self._on_card_hovered)
                self._poker_widgets[card.id] = tile
                row.addWidget(tile, 1)
            grid_box.addLayout(row)
        lay.addLayout(grid_box)

        # 5) 底部「去哪刷」地图缺口条
        bot = hbox(spacing=6)
        bot.addWidget(Label("去哪刷", px=11, weight=W.Medium, level=3))
        for map_id, map_name in MAPS:
            pill = _MapPill(map_id, map_name)
            pill.clicked.connect(lambda mid=map_id: self._on_map_clicked(mid))
            self._map_pills[map_id] = pill
            bot.addWidget(pill, 1)
        lay.addLayout(bot)
        return panel

    # ------------------------------------------------------------ 交互槽

    def _on_tab_changed(self, idx: int) -> None:
        self._stack.setCurrentIndex(idx)
        if idx == 1:
            self._pwd_view.ensure_fresh()
        elif idx == 2:
            self._ws_view.ensure_fresh()
        elif idx == 3:
            self._gun_view.ensure_fresh()

    def _widget_for(self, card_id: str) -> _CardInteractive | None:
        return self._special_widgets.get(card_id) or self._poker_widgets.get(card_id)

    def _on_deck_changed(self, idx: int) -> None:
        deck = DECK_PRISM if idx == 1 else DECK_NORMAL
        self.store.set_deck(deck)
        self._sync_ui()

    def _on_filter_changed(self, idx: int) -> None:
        if 0 <= idx < len(_FILTER_KEYS):
            self._filter = _FILTER_KEYS[idx]
            self._sync_ui()

    def _on_toggle_fancy(self) -> None:
        on = self.store.toggle_fancy()
        self._sync_ui()
        self._pwd_view.set_fancy(on)
        self._ws_view.set_fancy(on)
        self._gun_view.set_fancy(on)
        if on and self._stack.currentIndex() == 0:
            # 切入精装闪卡时给已拥有卡牌来一波轻盈波浪预览
            owned = self.store.owned()
            self._trigger_wave([c.id for c in CATALOG if c.id in owned], step_ms=14)

    def _on_map_clicked(self, map_id: str) -> None:
        self._map_filter = None if self._map_filter == map_id else map_id
        self._sync_ui()

    def _on_card_hovered(self, map_id: str) -> None:
        self._hover_map = map_id if self.store.fancy else ""
        for mid, pill in self._map_pills.items():
            pill.set_linked(bool(self._hover_map) and mid == self._hover_map)

    def _on_card_clicked(self, card_id: str) -> None:
        before_owned = self.store.owned()
        before_stats = progress_stats(before_owned)
        present = self.store.toggle(card_id)
        after_owned = self.store.owned()
        after_stats = progress_stats(after_owned)
        self._sync_ui()

        if not present:
            return

        w = self._widget_for(card_id)
        if w is not None:
            w.play_reveal()

        card = CARD_BY_ID[card_id]
        if after_stats["complete"] and not before_stats["complete"]:
            self._trigger_wave([c.id for c in CATALOG], step_ms=14)
            self._celebrate_complete()
        elif card.suit and all(cid in after_owned for cid in suit_card_ids(card.suit)):
            if not all(cid in before_owned for cid in suit_card_ids(card.suit)):
                self._trigger_wave(suit_card_ids(card.suit), step_ms=24)
        elif after_stats["by_map_missing"].get(card.map_id) == 0 and before_stats["by_map_missing"].get(card.map_id, 0) > 0:
            self._trigger_wave([c.id for c in CATALOG if c.map_id == card.map_id], step_ms=22)

    def _trigger_wave(self, card_ids: list[str], step_ms: int = 24) -> None:
        if not self.store.fancy:
            return
        for i, cid in enumerate(card_ids):
            w = self._widget_for(cid)
            if w is not None:
                w.play_wave(delay_ms=i * step_ms)

    def _open_suit_menu(self, suit_id: str, anchor: QtWidgets.QWidget) -> None:
        cids = suit_card_ids(suit_id)
        owned = self.store.owned()
        suit_cn = next((cn for sid, _, cn, _ in SUITS if sid == suit_id), suit_id)
        all_owned = all(cid in owned for cid in cids)
        any_owned = any(cid in owned for cid in cids)

        menu = self._make_menu()
        if not all_owned:
            act_all = menu.addAction(f"全选 {suit_cn}（13 张）")
            act_all.triggered.connect(lambda: self._batch_suit(cids, True))
        if any_owned:
            act_clear = menu.addAction(f"清空 {suit_cn}")
            act_clear.triggered.connect(lambda: self._batch_suit(cids, False))
        menu.exec(anchor.mapToGlobal(QtCore.QPoint(0, anchor.height())))

    def _batch_suit(self, cids: list[str], present: bool) -> None:
        before = len(self.store.owned())
        if self.store.set_many(cids, present):
            after = len(self.store.owned())
            self._sync_ui()
            if present:
                self._trigger_wave(cids, step_ms=20)
                if before < TOTAL_COUNT and after == TOTAL_COUNT:
                    self._celebrate_complete()

    def _open_reset_menu(self) -> None:
        deck_label = "炫彩" if self.store.deck == DECK_PRISM else "阿萨拉"
        count = len(self.store.owned())
        menu = self._make_menu()
        if count == 0:
            act = menu.addAction(f"「{deck_label}」当前已为空")
            act.setEnabled(False)
        else:
            act = menu.addAction(f"确认清空「{deck_label}」全部 {count} 项标记")
            act.triggered.connect(self._clear_current)
        menu.exec(self._reset_btn.mapToGlobal(QtCore.QPoint(0, self._reset_btn.height())))

    def _clear_current(self) -> None:
        if self.store.clear():
            self._sync_ui()

    def _make_menu(self) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self)
        bg, fg, bd = theme.menu_qss()
        menu.setStyleSheet(
            f"QMenu {{ background: {bg}; color: {fg}; border: 1px solid {bd}; "
            f"border-radius: 10px; padding: 4px; }}"
            f"QMenu::item {{ padding: 6px 14px; border-radius: 6px; }}"
            f"QMenu::item:selected {{ background: rgba(128,128,128,0.22); }}"
        )
        return menu

    def _celebrate_complete(self) -> None:
        deck_label = "炫彩扑克牌" if self.store.deck == DECK_PRISM else "阿萨拉扑克牌"
        island = self.island or getattr(self.ctx, "island", None)
        if island is not None and hasattr(island, "activity"):
            try:
                island.activity(G.CHECK, f"{deck_label} 55/55 全图鉴集齐！")
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ 视图同步

    def _is_dimmed(self, card: CardSpec, owned: bool) -> bool:
        if self._filter == FILTER_MISSING and owned:
            return True
        if self._filter == FILTER_OWNED and not owned:
            return True
        if self._map_filter is not None and card.map_id != self._map_filter:
            return True
        return False

    def _sync_ui(self) -> None:
        owned = self.store.owned()
        prism = self.store.deck == DECK_PRISM
        fancy = self.store.fancy
        stats = progress_stats(owned)

        self._summary_lbl.setText(
            f"已收 {stats['count']}/{stats['total']} · {stats['pct']}%"
        )
        self._progress.set_data(stats, prism=prism)

        self._fancy_btn.set_glyph(_GLYPH_STAR_ON if fancy else _GLYPH_STAR_OFF)
        self._fancy_btn.color = QtGui.QColor("#f59e0b" if theme.dark else "#d97706") if fancy else None
        self._fancy_btn.set_active(fancy)
        self._fancy_btn.setToolTip(
            "精装闪卡：开（点击切回标准版）" if fancy else "精装闪卡：关（点击开启视觉增强）"
        )
        if not fancy and self._hover_map:
            self._hover_map = ""

        hl_missing = self._filter == FILTER_MISSING
        for cid, w in self._special_widgets.items():
            card = CARD_BY_ID[cid]
            has = cid in owned
            dim = self._is_dimmed(card, has)
            w.set_state(has, dim, prism, fancy, missing_hl=(hl_missing and not has and not dim))

        for cid, tile in self._poker_widgets.items():
            card = CARD_BY_ID[cid]
            has = cid in owned
            dim = self._is_dimmed(card, has)
            tile.set_state(has, dim, prism, fancy, missing_hl=(hl_missing and not has and not dim))

        for suit_id, hdr in self._suit_headers.items():
            hdr.set_count(sum(1 for cid in suit_card_ids(suit_id) if cid in owned))

        by_map = stats["by_map_missing"]
        for map_id, pill in self._map_pills.items():
            pill.set_state(by_map.get(map_id, 0), selected=(self._map_filter == map_id))
            pill.set_linked(fancy and bool(self._hover_map) and map_id == self._hover_map)
