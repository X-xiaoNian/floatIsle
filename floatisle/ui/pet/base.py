# -*- coding: utf-8 -*-
"""桌宠形态抽象契约与共享绘制辅助。

定义 `PetState`（每帧只读快照）与 `PetAvatar`（所有可插拔形态的统一基类）：
`LiquidSpirit`（液态玻璃灵）、`MechaGhost`（浮游幽灵）以及预留的 `Live2DAvatar`
都实现同一套物理步进、有机轮廓构建、变形圆角、挤压缩放与分层绘制接口，由 `ui/island.py` 调度。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PySide6 import QtCore, QtGui

from ..anim import clamp
from ..theme import theme, ui_font


@dataclass
class PetState:
    """宿主（Island）每帧传给桌宠形态的只读状态快照。"""

    mood: str = "idle"
    look: QtCore.QPointF = field(default_factory=QtCore.QPointF)
    cursor_global: QtCore.QPointF = field(default_factory=QtCore.QPointF)
    near: bool = False
    dragging: bool = False
    dropping: bool = False
    agent_active: int = 0
    unread: int = 0
    pulse: float = 0.0
    pulse_color: QtGui.QColor | None = None
    audio_peak: float = 0.0
    reduce_motion: bool = False
    t: float = 0.0
    bubble_text: str = ""
    bubble_color: QtGui.QColor | None = None
    face: Any = None  # 可选：宿主传入的 CompactView.pet (PetFace)，复用 28 种原生表情与小剧场


def draw_pet_bubble(
    p: QtGui.QPainter,
    anchor_x: float,
    anchor_y: float,
    text: str,
    accent: QtGui.QColor | None = None,
    alpha: float = 1.0,
) -> None:
    """在桌宠正上方绘制带小尖角与流光边的圆角毛玻璃轻提示气泡（局部坐标）。"""
    clean = (text or "").strip()
    if not clean or alpha <= 0.02:
        return
    p.save()
    p.setOpacity(clamp(alpha, 0.0, 1.0))
    font = ui_font(10.5, 600)
    p.setFont(font)
    fm = QtGui.QFontMetricsF(font)
    tw = min(232.0, max(54.0, fm.horizontalAdvance(clean) + 24.0))
    th = 27.0
    bx = anchor_x - tw / 2.0
    by = anchor_y - th - 11.0

    dev = p.device()
    if dev is not None and dev.width() > 40:
        dpr = dev.devicePixelRatio() if hasattr(dev, "devicePixelRatio") else 1.0
        vw = dev.width() / max(1.0, float(dpr))
        bx = clamp(bx, 8.0, max(8.0, vw - tw - 8.0))
        by = max(8.0, by)

    rect = QtCore.QRectF(bx, by, tw, th)
    dark = theme.dark
    bg_top = QtGui.QColor(24, 34, 56, 232) if dark else QtGui.QColor(255, 255, 255, 242)
    bg_bot = QtGui.QColor(13, 20, 36, 238) if dark else QtGui.QColor(244, 247, 252, 244)
    fg = QtGui.QColor(244, 248, 255) if dark else QtGui.QColor(15, 23, 42)
    border = (
        QtGui.QColor(accent)
        if (accent is not None and accent.isValid())
        else QtGui.QColor(theme.accent)
    )
    border.setAlpha(178 if dark else 148)

    # 柔和底投影
    shadow_rect = rect.translated(0.0, 2.0)
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(0, 0, 0, 56 if dark else 28))
    p.drawRoundedRect(shadow_rect, th / 2.0, th / 2.0)

    # 气泡主体 + 底部指向小三角合并路径
    bubble_path = QtGui.QPainterPath()
    bubble_path.addRoundedRect(rect, th / 2.0, th / 2.0)
    tip_x = clamp(anchor_x, rect.left() + 14.0, rect.right() - 14.0)
    if anchor_y > rect.bottom() + 2.0:
        tip = QtGui.QPainterPath()
        tip.moveTo(tip_x - 5.0, rect.bottom() - 0.5)
        tip.lineTo(tip_x, rect.bottom() + 5.0)
        tip.lineTo(tip_x + 5.0, rect.bottom() - 0.5)
        tip.closeSubpath()
        bubble_path = bubble_path.united(tip)

    grad = QtGui.QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0.0, bg_top)
    grad.setColorAt(1.0, bg_bot)
    p.setBrush(grad)
    p.setPen(QtGui.QPen(border, 1.15))
    p.drawPath(bubble_path)

    elided = fm.elidedText(clean, QtCore.Qt.TextElideMode.ElideRight, tw - 20.0)
    p.setPen(fg)
    p.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, elided)
    p.restore()


class PetAvatar:
    """可插拔桌宠形态基类。"""

    form_id: str = "pet_base"
    display_name: str = "基础形态"
    uses_gravity: bool = True

    def compact_size(self) -> tuple[float, float]:
        return 84.0, 72.0

    def default_anchor(self, bounds: QtCore.QRectF) -> QtCore.QPointF:
        _, h = self.compact_size()
        return QtCore.QPointF(bounds.right() - 128.0, bounds.bottom() - h / 2.0)

    def position(self) -> QtCore.QPointF:
        return QtCore.QPointF()

    def set_position(self, x: float, y: float) -> None:
        return

    def velocity(self) -> tuple[float, float]:
        return 0.0, 0.0

    def step(self, dt: float, bounds: QtCore.QRectF, state: PetState) -> None:
        return

    def begin_drag(self, gp: QtCore.QPointF) -> None:
        return

    def drag_to(self, gp: QtCore.QPointF, dt: float) -> None:
        return

    def end_drag(self, vx: float, vy: float) -> None:
        return

    def on_poke(self) -> None:
        return

    def say(self, text: str, duration: float = 1.8, color: QtGui.QColor | None = None) -> None:
        """展示一句短促的桌宠轻提示气泡。"""
        return

    def on_collapse_land(self) -> None:
        """从展开面板收束回桌宠完成时的轻盈落座反馈。"""
        return

    def on_absorb_result(self, ok: bool, text: str = "") -> None:
        return

    def squash_factors(self) -> tuple[float, float]:
        """返回 (scale_x, scale_y)，供本体软体几何形变使用。"""
        return 1.0, 1.0

    def body_radii(self, w: float, h: float, morph_t: float) -> tuple[float, float, float, float]:
        m = min(w, h) / 2.0
        r = min(m, 30.0)
        return (r, r, r, r)

    def build_path(
        self, body: QtCore.QRectF, morph_t: float, state: PetState | None = None
    ) -> QtGui.QPainterPath | None:
        """可选：返回自定义液态连续轮廓（含融为一体的双耳/核心等）；返回 None 则退回圆角矩形。"""
        return None

    def hit_margin(self) -> float:
        return 10.0

    def is_busy(self) -> bool:
        """是否需要 60fps 全速帧推进。"""
        return False

    def paint_underlay(
        self,
        p: QtGui.QPainter,
        body: QtCore.QRectF,
        morph_t: float,
        state: PetState,
        path: QtGui.QPainterPath | None = None,
    ) -> None:
        return

    def paint_overlay(
        self,
        p: QtGui.QPainter,
        body: QtCore.QRectF,
        morph_t: float,
        state: PetState,
        path: QtGui.QPainterPath | None = None,
    ) -> None:
        return
