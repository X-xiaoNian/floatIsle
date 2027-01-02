# -*- coding: utf-8 -*-
"""浮游战术幽灵（备选桌宠形态）：悬空双切面棱镜甲片 + 能量束连桥 + 精密光学虹膜核。

视觉与几何特性：
1. 待机时中央毛玻璃核内缩为紧凑的 `48×48` 光学球仓，4 片双切面立体棱镜装甲真正悬停在
   核心**外侧**的空气间隙中（带微弱能量牵引束与飞行姿态倾角），彻底告别贴在圆饼里的平面感；
2. 随 Agent 活跃（翠绿涡轮高速自转）/ 未读与告警（琥珀金脉冲外扩）/ 待机（冰蓝巡航）实时切态；
3. 双击展开时，中央光学核平滑膨胀为 `640×H` HUD 面板，4 片立体甲片沿对角线飞向四角锁定为战术角标。
"""
from __future__ import annotations

import math

from PySide6 import QtCore, QtGui

from ..anim import clamp, lerp, smooth
from ..shape import body_path
from ..theme import theme
from .base import PetAvatar, PetState, draw_pet_bubble
from .physics import PetPhysics

GHOST_POKE_LINES = (
    "光学核心在线。",
    "随时待命，悬停展开战术 HUD",
    "四象限棱镜校准完毕",
)


class MechaGhost(PetAvatar):
    """备选形态 2：浮游战术幽灵。"""

    form_id = "pet_ghost"
    display_name = "浮游幽灵"
    uses_gravity = False

    def __init__(self):
        self._size = 88.0
        self.phys = PetPhysics(self._size / 2.0, self._size / 2.0, gravity_enabled=False)
        self._rot = 0.0
        self._ring_rot = 0.0
        self._boost_until = 0.0
        self._say_text = ""
        self._say_until = 0.0
        self._say_color: QtGui.QColor | None = None
        self._last_t = 0.0
        self._reduce_motion = False
        self._poke_idx = 0

    def compact_size(self) -> tuple[float, float]:
        return self._size, self._size

    def default_anchor(self, bounds: QtCore.QRectF) -> QtCore.QPointF:
        return QtCore.QPointF(bounds.right() - 128.0, bounds.top() + bounds.height() * 0.68)

    def position(self) -> QtCore.QPointF:
        off = 0.0 if self._reduce_motion else self.phys.hover_offset(self._last_t)
        return QtCore.QPointF(self.phys.x, self.phys.y + off)

    def set_position(self, x: float, y: float) -> None:
        self.phys.set_position(x, y)

    def velocity(self) -> tuple[float, float]:
        return self.phys.vx, self.phys.vy

    def step(self, dt: float, bounds: QtCore.QRectF, state: PetState) -> None:
        self._last_t = state.t
        self._reduce_motion = state.reduce_motion
        self.phys.step(
            dt,
            bounds.left(),
            bounds.top(),
            bounds.right() + 1.0,
            bounds.bottom() + 1.0,
            reduce_motion=state.reduce_motion,
        )
        if not state.reduce_motion:
            speed = 0.88
            if state.agent_active > 0:
                speed = 3.6
            elif state.pulse > 0.05 or state.unread > 0:
                speed = 2.2
            if self._boost_until > state.t:
                speed += 3.4
            self._rot = (self._rot + speed * dt) % math.tau
            self._ring_rot = (self._ring_rot - speed * 0.65 * dt) % math.tau

    def begin_drag(self, gp: QtCore.QPointF) -> None:
        self.phys.begin_drag()

    def drag_to(self, gp: QtCore.QPointF, dt: float) -> None:
        self.phys.drag_to(gp.x(), gp.y(), dt)

    def end_drag(self, vx: float, vy: float) -> None:
        self.phys.end_drag(vx, vy)

    def on_poke(self) -> None:
        self.phys.impulse_poke()
        now = self._last_t
        self._boost_until = now + 1.25
        text = GHOST_POKE_LINES[self._poke_idx % len(GHOST_POKE_LINES)]
        self._poke_idx += 1
        self.say(text, 2.1, QtGui.QColor("#38bdf8"))

    def say(self, text: str, duration: float = 1.8, color: QtGui.QColor | None = None) -> None:
        self._say_text = str(text or "")
        self._say_until = self._last_t + max(0.2, float(duration))
        self._say_color = color if color is not None else QtGui.QColor("#38bdf8")

    def action_pulse_scan(self, agent_count: int = 0, unread: int = 0) -> None:
        """右键菜单「脉冲扫描」：涡轮爆发自转 + 实时战报。"""
        self.phys.impulse_poke()
        self._boost_until = self._last_t + 2.2
        if agent_count > 0:
            msg = f"扫描完成：{agent_count} 个 Agent 活跃中"
            col = QtGui.QColor("#34d399")
        elif unread > 0:
            msg = f"扫描完成：{unread} 条待阅讯息"
            col = QtGui.QColor("#f59e0b")
        else:
            msg = "全频段扫描完成：状态静默"
            col = QtGui.QColor("#38bdf8")
        self.say(msg, 2.4, col)

    def on_collapse_land(self) -> None:
        self._boost_until = self._last_t + 0.55

    def on_absorb_result(self, ok: bool, text: str = "") -> None:
        now = self._last_t
        self._boost_until = now + 1.4
        if ok:
            self._say_text = text or "数据载荷已解析接入。"
            self._say_color = QtGui.QColor("#34d399")
        else:
            self._say_text = text or "无法解析该目标载荷。"
            self._say_color = QtGui.QColor("#fb7185")
        self._say_until = now + 2.2

    def _core_rect(self, body: QtCore.QRectF, morph_t: float) -> QtCore.QRectF:
        """待机时把毛玻璃主体收束为中央 46×46 核心，留出四周空气间隙给悬浮棱镜翼。"""
        k = 1.0 - smooth(clamp(morph_t / 0.52, 0.0, 1.0))
        inset_x = min(body.width() * 0.24, 21.0) * k
        inset_y = min(body.height() * 0.24, 21.0) * k
        return body.adjusted(inset_x, inset_y, -inset_x, -inset_y)

    def body_radii(self, w: float, h: float, morph_t: float) -> tuple[float, float, float, float]:
        m = min(w, h) / 2.0
        r = min(m, lerp(m, 22.0, clamp(morph_t, 0.0, 1.0)))
        return (r, r, r, r)

    def build_path(
        self, body: QtCore.QRectF, morph_t: float, state: PetState | None = None
    ) -> QtGui.QPainterPath | None:
        core = self._core_rect(body, clamp(morph_t, 0.0, 1.0))
        radii = self.body_radii(core.width(), core.height(), morph_t)
        return body_path(core, radii)

    def hit_margin(self) -> float:
        return 12.0

    def is_busy(self) -> bool:
        # 浮游幽灵在未开启减少动效时持续自转与正弦悬停，保持全速丝滑帧率
        return (
            (not self._reduce_motion)
            or self.phys.is_moving()
            or self._boost_until > self._last_t
            or self._say_until > self._last_t
        )

    def _state_color(self, state: PetState) -> QtGui.QColor:
        if state.pulse > 0.05 and state.pulse_color is not None:
            return QtGui.QColor(state.pulse_color)
        if state.pulse > 0.05 or state.unread > 0:
            return QtGui.QColor("#f59e0b")
        if state.agent_active > 0:
            return QtGui.QColor("#34d399")
        if state.dropping:
            return QtGui.QColor("#a78bfa")
        return QtGui.QColor("#38bdf8")

    def paint_underlay(
        self,
        p: QtGui.QPainter,
        body: QtCore.QRectF,
        morph_t: float,
        state: PetState,
        path: QtGui.QPainterPath | None = None,
    ) -> None:
        if morph_t >= 0.55:
            return
        fade = 1.0 - morph_t / 0.55
        accent = self._state_color(state)
        cx, cy = body.center().x(), body.center().y()
        p.save()
        rg = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), 42.0)
        c0 = QtGui.QColor(accent)
        c0.setAlpha(int(round((72 if theme.dark else 42) * fade)))
        c1 = QtGui.QColor(accent)
        c1.setAlpha(0)
        rg.setColorAt(0.0, c0)
        rg.setColorAt(1.0, c1)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(rg)
        p.drawEllipse(QtCore.QPointF(cx, cy), 42.0, 42.0)
        p.restore()

    def paint_overlay(
        self,
        p: QtGui.QPainter,
        body: QtCore.QRectF,
        morph_t: float,
        state: PetState,
        path: QtGui.QPainterPath | None = None,
    ) -> None:
        m = clamp(morph_t, 0.0, 1.0)
        accent = self._state_color(state)
        core = self._core_rect(body, m)
        r = self.body_radii(core.width(), core.height(), m)[0]

        # 1) 核心 / 面板光学边框
        p.save()
        edge_col = QtGui.QColor(accent)
        edge_col.setAlpha(round(lerp(220.0, 132.0, m)))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(edge_col, lerp(1.7, 1.2, m)))
        p.drawRoundedRect(core, r, r)
        p.restore()

        # 2) 中央精密光学虹膜眼（展开时平滑隐去）
        if m < 0.56:
            self._paint_eye(p, core, 1.0 - m / 0.56, accent, state)

        # 3) 4 片双切面 3D 悬浮棱镜甲片 + 能量牵引丝（展开时飞向面板四角锁定）
        self._paint_shards(p, body, core, m, accent, state)

        # 4) 轻提示气泡
        if m < 0.25:
            if self._say_until > state.t and self._say_text:
                text, col = self._say_text, self._say_color
            else:
                text, col = state.bubble_text, state.bubble_color
            if text:
                draw_pet_bubble(
                    p, body.center().x(), body.top() - 8.0, text, col, 1.0 - m / 0.25
                )

    def _paint_eye(
        self,
        p: QtGui.QPainter,
        core: QtCore.QRectF,
        alpha: float,
        accent: QtGui.QColor,
        state: PetState,
    ) -> None:
        cx, cy = core.center().x(), core.center().y()
        p.save()
        p.setOpacity(clamp(alpha, 0.0, 1.0))

        # 反向旋转的战术刻度外环
        p.save()
        p.translate(cx, cy)
        p.rotate(math.degrees(self._ring_rot))
        ring_col = QtGui.QColor(accent)
        ring_col.setAlpha(145)
        pen = QtGui.QPen(ring_col, 1.2)
        pen.setDashPattern([4.0, 4.0])
        p.setPen(pen)
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawEllipse(QtCore.QPointF(0.0, 0.0), 19.5, 19.5)
        p.restore()

        # 深黑曜石光学球腔
        cav = QtGui.QRadialGradient(QtCore.QPointF(cx - 3.0, cy - 3.0), 17.0)
        cav.setColorAt(0.0, QtGui.QColor(22, 32, 54, 236))
        cav.setColorAt(1.0, QtGui.QColor(7, 11, 22, 246))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 55), 1.0))
        p.setBrush(cav)
        p.drawEllipse(QtCore.QPointF(cx, cy), 15.2, 15.2)

        # 追踪光标的双层发光虹膜 + 瞳孔 + 水平镜头眩光丝
        dist = math.hypot(state.look.x(), state.look.y())
        ang = math.atan2(state.look.y(), state.look.x()) if dist > 0.5 else 0.0
        off = min(5.4, dist / 28.0)
        px = cx + math.cos(ang) * off
        py = cy + math.sin(ang) * off
        pupil_r = 6.8 if state.dropping else 5.6
        if self._boost_until > state.t and not state.reduce_motion:
            pupil_r += math.sin(state.t * 18.0) * 0.9

        glow = QtGui.QRadialGradient(QtCore.QPointF(px, py), pupil_r * 2.1)
        g0 = QtGui.QColor(accent)
        g0.setAlpha(155)
        g1 = QtGui.QColor(accent)
        g1.setAlpha(0)
        glow.setColorAt(0.0, g0)
        glow.setColorAt(1.0, g1)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QtCore.QPointF(px, py), pupil_r * 2.0, pupil_r * 2.0)

        # 外虹膜圈 + 亮白核芯
        p.setBrush(accent)
        p.drawEllipse(QtCore.QPointF(px, py), pupil_r, pupil_r)
        p.setBrush(QtGui.QColor(240, 249, 255, 235))
        p.drawEllipse(QtCore.QPointF(px, py), pupil_r * 0.42, pupil_r * 0.42)

        # 镜头变形宽银幕横耀斑 + 高光点
        flare = QtGui.QColor(accent)
        flare.setAlpha(135)
        p.setPen(QtGui.QPen(flare, 1.1, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.drawLine(QtCore.QPointF(px - 10.5, py), QtCore.QPointF(px + 10.5, py))
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(255, 255, 255, 230))
        p.drawEllipse(QtCore.QPointF(px - 2.2, py - 2.2), 1.6, 1.6)
        p.restore()

    def _paint_shards(
        self,
        p: QtGui.QPainter,
        body: QtCore.QRectF,
        core: QtCore.QRectF,
        morph_t: float,
        accent: QtGui.QColor,
        state: PetState,
    ) -> None:
        # 飞行倾侧偏移：拖拽或滑行时甲片呈现立体透视错位
        lean_x = clamp(self.phys.vx / 900.0, -4.5, 4.5) * (1.0 - morph_t)
        lean_y = clamp(self.phys.vy / 900.0, -4.5, 4.5) * (1.0 - morph_t)
        cx = core.center().x() + lean_x * 0.5
        cy = core.center().y() + lean_y * 0.5

        breath = 0.0 if state.reduce_motion else math.sin(state.t * 2.8) * 1.6
        orbit_r = 35.0 + breath
        if state.unread > 0 and not state.reduce_motion:
            orbit_r += math.sin(state.t * 7.0) * 2.5
        if self._boost_until > state.t:
            orbit_r += 5.0
        if state.dropping:
            orbit_r += 3.5

        corners = (
            (body.left() + 5.0, body.top() + 5.0, -135.0),
            (body.right() - 5.0, body.top() + 5.0, -45.0),
            (body.right() - 5.0, body.bottom() - 5.0, 45.0),
            (body.left() + 5.0, body.bottom() - 5.0, 135.0),
        )
        dark = theme.dark
        lit_facet = QtGui.QColor(46, 62, 92, 238) if dark else QtGui.QColor(255, 255, 255, 242)
        shade_facet = QtGui.QColor(18, 27, 46, 242) if dark else QtGui.QColor(226, 232, 240, 238)

        # 双切面立体棱镜翼几何（外尖 +14，内凹 -7，两侧 ±11.5）
        upper_half = QtGui.QPolygonF([
            QtCore.QPointF(14.0, 0.0),
            QtCore.QPointF(-2.5, -11.5),
            QtCore.QPointF(-7.5, 0.0),
        ])
        lower_half = QtGui.QPolygonF([
            QtCore.QPointF(14.0, 0.0),
            QtCore.QPointF(-7.5, 0.0),
            QtCore.QPointF(-2.5, 11.5),
        ])
        full_outline = QtGui.QPolygonF([
            QtCore.QPointF(14.0, 0.0),
            QtCore.QPointF(-2.5, -11.5),
            QtCore.QPointF(-7.5, 0.0),
            QtCore.QPointF(-2.5, 11.5),
        ])

        tether_a = clamp(1.0 - morph_t / 0.38, 0.0, 1.0)

        for i, (tx, ty, t_deg) in enumerate(corners):
            base_rad = self._rot + i * (math.pi / 2.0)
            ux, uy = math.cos(base_rad), math.sin(base_rad)
            ox = cx + ux * orbit_r + lean_x * 0.6
            oy = cy + uy * orbit_r + lean_y * 0.6

            # 待机态：核心与悬浮翼之间的等离子能量牵引束
            if tether_a > 0.02:
                p.save()
                tc = QtGui.QColor(accent)
                tc.setAlpha(round((115 if dark else 85) * tether_a))
                p.setPen(QtGui.QPen(tc, 1.6, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
                p.drawLine(
                    QtCore.QPointF(cx + ux * 22.5, cy + uy * 22.5),
                    QtCore.QPointF(ox - ux * 8.0, oy - uy * 8.0),
                )
                p.restore()

            px = lerp(ox, tx, morph_t)
            py = lerp(oy, ty, morph_t)
            # 最短角度插值，避免从 350° 绕远路转到 -135°
            cur_deg = math.degrees(base_rad)
            diff = (t_deg - cur_deg + 180.0) % 360.0 - 180.0
            ang_deg = cur_deg + diff * smooth(morph_t)
            sc = lerp(1.0, 0.68, morph_t)

            p.save()
            p.translate(px, py)
            p.rotate(ang_deg)
            p.scale(sc, sc)

            # 双面明暗折光切面
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(lit_facet)
            p.drawPolygon(upper_half)
            p.setBrush(shade_facet)
            p.drawPolygon(lower_half)

            # 中脊发光能量芯线
            ridge = QtGui.QColor(accent)
            ridge.setAlpha(210)
            p.setPen(QtGui.QPen(ridge, 1.2))
            p.drawLine(QtCore.QPointF(-6.5, 0.0), QtCore.QPointF(12.5, 0.0))

            # 外轮廓锐利高光描边
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(accent, 1.35, QtCore.Qt.PenStyle.SolidLine,
                                QtCore.Qt.PenCapStyle.RoundCap, QtCore.Qt.PenJoinStyle.RoundJoin))
            p.drawPolygon(full_outline)
            p.restore()
