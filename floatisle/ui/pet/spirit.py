# -*- coding: utf-8 -*-
"""液态玻璃灵（主力桌宠形态）：一体融合双耳麻薯软体 + 次表面流光玻璃 + 28 种原生表情。

几何与光学特性：
1. 双耳与圆润麻薯机身由同一条连续闭合贝塞尔轮廓 `build_path` 生成，无拼接断缝，
   真毛玻璃、阴影、次表面辉光与珠光色散边缘完整沿一体轮廓流动；
2. 运动/拖拽时具备真实的 2D 速度前倾（`lean`）与落地/戳击后的表面液波微颤（`wobble`）；
3. 直接联动浮屿原生的 `PetFace`（28 种弹簧表情、微扫视、双眨/半眨、凝视回报、吞噬咬合嘴与小剧场），
   并在互动时飘出微小的半透明液滴气泡粒子；
4. 双击展开时，双耳与软体轮廓平滑融化膨胀为完整的浮屿毛玻璃面板。
"""
from __future__ import annotations

import math
import random

from PySide6 import QtCore, QtGui

from ..anim import clamp, lerp, smooth
from ..shape import body_path, poly_path
from ..theme import theme, ui_font
from .base import PetAvatar, PetState, draw_pet_bubble
from .physics import PetPhysics

POKE_LINES = (
    "咕嘟~",
    "在呢！",
    "悬停我就展开哦",
    "今天也要加油~",
    "软乎乎的吧？",
)

_N_CONTOUR = 48
_EAR_L = -2.02   # ~ -116°（头顶偏左黄金耳位）
_EAR_R = -1.12   # ~ -64°（头顶偏右黄金耳位）
_EAR_SIGMA = 0.23


def _ang_diff(a: float, b: float) -> float:
    d = (a - b + math.pi) % math.tau - math.pi
    return d


def _ray_rounded_rect(ux: float, uy: float, hw: float, hh: float, r: float) -> tuple[float, float]:
    """从中心沿单位向量 (ux, uy) 射向圆角矩形 (2*hw, 2*hh, r) 边界的精确交点偏移。"""
    r = clamp(r, 0.0, min(hw, hh))
    ix = max(0.0, hw - r)
    iy = max(0.0, hh - r)
    ax, ay = abs(ux), abs(uy)
    # 先测四条直边
    tx = hw / ax if ax > 1e-6 else 1e9
    ty = hh / ay if ay > 1e-6 else 1e9
    if tx <= ty:
        y_hit = ay * tx
        if y_hit <= iy + 1e-4:
            return ux * tx, uy * tx
    else:
        x_hit = ax * ty
        if x_hit <= ix + 1e-4:
            return ux * ty, uy * ty
    # 落在四角圆弧上：|(t*ax - ix, t*ay - iy)| = r
    # t^2 - 2*t*(ax*ix + ay*iy) + (ix^2 + iy^2 - r^2) = 0
    b = ax * ix + ay * iy
    c = ix * ix + iy * iy - r * r
    disc = max(0.0, b * b - c)
    t = b + math.sqrt(disc)
    return ux * t, uy * t


class LiquidSpirit(PetAvatar):
    """主力形态 1：液态玻璃灵。"""

    form_id = "pet_spirit"
    display_name = "液态玻璃灵"
    uses_gravity = True

    def __init__(self):
        self._w = 84.0
        self._h = 72.0
        self.phys = PetPhysics(self._w / 2.0, self._h / 2.0, gravity_enabled=True)
        self._happy_until = 0.0
        self._confused_until = 0.0
        self._foil_t0 = -10.0
        self._say_text = ""
        self._say_until = 0.0
        self._say_color: QtGui.QColor | None = None
        self._last_t = 0.0
        self._last_bounds = QtCore.QRectF()
        self._poke_idx = 0
        self._was_grounded = True
        # 微液滴粒子：[{dx, dy, vx, vy, r, born, life, col}]
        self._droplets: list[dict] = []

    def compact_size(self) -> tuple[float, float]:
        return self._w, self._h

    def default_anchor(self, bounds: QtCore.QRectF) -> QtCore.QPointF:
        return QtCore.QPointF(bounds.right() - 128.0, bounds.bottom() - self._h / 2.0)

    def position(self) -> QtCore.QPointF:
        return QtCore.QPointF(self.phys.x, self.phys.y)

    def set_position(self, x: float, y: float) -> None:
        self.phys.set_position(x, y)

    def velocity(self) -> tuple[float, float]:
        return self.phys.vx, self.phys.vy

    def _spawn_droplets(self, count: int, color: QtGui.QColor, upward: float = 48.0) -> None:
        if len(self._droplets) > 16:
            return
        now = self._last_t
        for _ in range(count):
            ang = random.uniform(-math.pi * 0.88, -math.pi * 0.12)
            spd = random.uniform(upward * 0.55, upward * 1.15)
            self._droplets.append({
                "dx": random.uniform(-18.0, 18.0),
                "dy": random.uniform(-16.0, 4.0),
                "vx": math.cos(ang) * spd,
                "vy": math.sin(ang) * spd,
                "r": random.uniform(2.2, 4.4),
                "born": now,
                "life": random.uniform(0.55, 0.95),
                "col": QtGui.QColor(color),
            })

    def step(self, dt: float, bounds: QtCore.QRectF, state: PetState) -> None:
        self._last_t = state.t
        self._last_bounds = QtCore.QRectF(bounds)
        prev_grounded = self.phys.grounded
        chase_x = state.cursor_global.x() if state.dropping else None
        self.phys.step(
            dt,
            bounds.left(),
            bounds.top(),
            bounds.right() + 1.0,
            bounds.bottom() + 1.0,
            chase_x=chase_x,
            reduce_motion=state.reduce_motion,
        )
        # 刚落地瞬间溅起两颗微小液滴并扫过一道流光
        if (not prev_grounded) and self.phys.grounded and not state.reduce_motion:
            if self.phys.wobble > 0.28:
                self._spawn_droplets(3, QtGui.QColor("#7dd3fc"), upward=42.0)
                self._foil_t0 = state.t
        self._was_grounded = self.phys.grounded

        # 推进悬浮微液滴粒子
        if self._droplets:
            alive: list[dict] = []
            for d in self._droplets:
                age = state.t - d["born"]
                if age >= d["life"]:
                    continue
                d["dx"] += d["vx"] * dt
                d["dy"] += d["vy"] * dt
                d["vy"] -= 18.0 * dt  # 轻盈上浮
                d["vx"] *= math.exp(-2.6 * dt)
                alive.append(d)
            self._droplets = alive

    def begin_drag(self, gp: QtCore.QPointF) -> None:
        self.phys.begin_drag()

    def drag_to(self, gp: QtCore.QPointF, dt: float) -> None:
        self.phys.drag_to(gp.x(), gp.y(), dt)

    def end_drag(self, vx: float, vy: float) -> None:
        self.phys.end_drag(vx, vy)

    def on_poke(self) -> None:
        self.phys.impulse_poke()
        now = self._last_t
        self._happy_until = now + 1.7
        self._confused_until = 0.0
        self._foil_t0 = now
        text = POKE_LINES[self._poke_idx % len(POKE_LINES)]
        self._poke_idx += 1
        self.say(text, 2.2, QtGui.QColor("#7dd3fc"))
        self._spawn_droplets(4, QtGui.QColor("#f472b6"), upward=56.0)

    def say(self, text: str, duration: float = 1.8, color: QtGui.QColor | None = None) -> None:
        self._say_text = str(text or "")
        self._say_until = self._last_t + max(0.2, float(duration))
        self._say_color = color if color is not None else QtGui.QColor("#7dd3fc")

    def action_pet_head(self) -> None:
        """右键菜单「摸摸头」：软萌开心 + 轻度压扁 + 粉红液滴。"""
        self.phys.squash.v += 7.2
        self.phys.wobble = min(1.0, self.phys.wobble + 0.7)
        now = self._last_t
        self._happy_until = now + 2.4
        self._confused_until = 0.0
        self._foil_t0 = now
        self.say("呼噜~ 好舒服 ♪", 2.2, QtGui.QColor("#f472b6"))
        self._spawn_droplets(6, QtGui.QColor("#f472b6"), upward=58.0)

    def action_hop(self) -> None:
        """右键菜单「跳一跳」：原地欢快高跳 + 冰蓝液滴。"""
        self.phys.vy = -340.0
        self.phys.vx = self.phys.facing * 95.0
        self.phys.grounded = False
        self.phys.squash.v -= 6.5
        self.phys.wobble = min(1.0, self.phys.wobble + 0.75)
        now = self._last_t
        self._happy_until = now + 1.8
        self._foil_t0 = now
        self.say("咻——起飞！", 1.8, QtGui.QColor("#7dd3fc"))
        self._spawn_droplets(4, QtGui.QColor("#7dd3fc"), upward=64.0)

    def on_collapse_land(self) -> None:
        self.phys.impulse_land_soft()
        self._foil_t0 = self._last_t

    def on_absorb_result(self, ok: bool, text: str = "") -> None:
        now = self._last_t
        self._foil_t0 = now
        if ok:
            self.phys.squash.v += 10.0
            self.phys.wobble = min(1.0, self.phys.wobble + 0.75)
            self._happy_until = now + 2.2
            self._confused_until = 0.0
            self._say_text = text or "咕嘟，吞下去啦！"
            self._say_color = QtGui.QColor("#34d399")
            self._say_until = now + 2.6
            self._spawn_droplets(5, QtGui.QColor("#34d399"), upward=62.0)
        else:
            self.phys.squash.v -= 6.5
            self.phys.wobble = min(1.0, self.phys.wobble + 0.65)
            self._confused_until = now + 2.0
            self._say_text = text or "呕…这个吞不下"
            self._say_color = QtGui.QColor("#fb7185")
            self._say_until = now + 2.2

    def squash_factors(self) -> tuple[float, float]:
        sq = self.phys.squash.x
        sx = clamp(1.0 + sq * 0.38, 0.74, 1.36)
        sy = clamp(1.0 - sq * 0.33, 0.70, 1.32)
        return sx, sy

    def body_radii(self, w: float, h: float, morph_t: float) -> tuple[float, float, float, float]:
        m = min(w, h) / 2.0
        pet_r = min(w, h) * 0.46
        panel_r = 30.0
        r = min(m, lerp(pet_r, panel_r, clamp(morph_t, 0.0, 1.0)))
        return (r, r, r, r)

    def build_path(
        self, body: QtCore.QRectF, morph_t: float, state: PetState | None = None
    ) -> QtGui.QPainterPath | None:
        """生成双耳与麻薯软体无缝融合的一体液态闭合轮廓；展开过半后无缝切回低顶点圆角矩形。"""
        m = clamp(morph_t, 0.0, 1.0)
        if m >= 0.44:
            return None
        # k: 1.0(纯桌宠软体) → 0.0(平滑收敛到标准圆角矩形，切换瞬间零跳变)
        u = m / 0.44
        k = (1.0 - smooth(u))
        if k <= 0.002:
            return None

        cx, cy = body.center().x(), body.center().y()
        hw, hh = body.width() * 0.5, body.height() * 0.5
        r_panel = self.body_radii(body.width(), body.height(), m)[0]

        t = state.t if state is not None else self._last_t
        reduce = state.reduce_motion if state is not None else False
        peak = clamp(state.audio_peak * 1.4, 0.0, 1.0) if state is not None else 0.0
        lean = self.phys.lean.x
        wobble = self.phys.wobble
        w_phase = self.phys.wobble_phase

        breath = 0.0 if reduce else math.sin(t * 1.85) * 0.018
        ear_sway = -lean * 0.11 + (0.0 if reduce else math.sin(t * 2.3) * 0.025)
        ear_l_ang = _EAR_L + ear_sway
        ear_r_ang = _EAR_R + ear_sway

        pts: list[tuple[float, float]] = []
        for i in range(_N_CONTOUR):
            theta = (math.tau * i) / _N_CONTOUR
            ux = math.cos(theta)
            uy = math.sin(theta)

            # 1) 目标圆角矩形边界点
            px_rect, py_rect = _ray_rounded_rect(ux, uy, hw, hh, r_panel)

            # 2) 软体麻薯水滴基准（下腹饱满微平贴地、上顶圆润收拢）
            # 超椭圆指数 p=2.25 让底角比椭圆更敦实、比矩形更Q润
            ax, ay = abs(ux), abs(uy)
            denom = (ax ** 2.25 + ay ** 2.25) ** (1.0 / 2.25) or 1.0
            sx_base = ux / denom
            sy_base = uy / denom

            # 下半身脸颊微鼓 (+8%)、顶部圆润饱满、呼吸起伏
            cheek = 1.0 + 0.08 * uy - 0.025 * (uy * uy) + breath
            rx = hw * 0.97 * cheek
            ry = hh * (0.95 if uy > 0 else 0.94) * (1.0 - breath * 0.6)
            mx = sx_base * rx
            my = sy_base * ry + hh * 0.02

            # 3) 一体长出的两只液态小耳芽（高斯钟形沿法向自然隆起，饱满灵动且无任何接缝）
            dl = _ang_diff(theta, ear_l_ang) / _EAR_SIGMA
            dr = _ang_diff(theta, ear_r_ang) / _EAR_SIGMA
            ear_l = math.exp(-0.5 * dl * dl) * (1.0 - 0.12 * lean)
            ear_r = math.exp(-0.5 * dr * dr) * (1.0 + 0.12 * lean)
            ear_amp = 15.2 * (ear_l + ear_r)
            mx += ux * ear_amp * 0.62
            my += uy * ear_amp * 1.08

            # 4) 运动/拖拽时的上半身惯性前倾剪切
            upper = clamp((1.0 - uy) * 0.5, 0.0, 1.0)
            mx += lean * 8.5 * (upper ** 1.45)

            # 5) 落地/戳击后的果冻表面谐波微颤 + 音乐节拍律动
            if wobble > 0.005 or peak > 0.03:
                rip = wobble * 2.4 * math.sin(3.0 * theta + w_phase)
                if peak > 0.03 and not reduce:
                    rip += peak * 1.8 * math.sin(4.0 * theta - t * 8.5)
                mx += ux * rip
                my += uy * rip

            fx = cx + lerp(px_rect, mx, k)
            fy = cy + lerp(py_rect, my, k)
            pts.append((fx, fy))

        return poly_path(pts)

    def hit_margin(self) -> float:
        return 14.0

    def is_busy(self) -> bool:
        return (
            self.phys.is_moving()
            or bool(self._droplets)
            or self._happy_until > self._last_t
            or self._confused_until > self._last_t
            or self._say_until > self._last_t
            or (self._last_t - self._foil_t0) < 0.85
        )

    def _core_glow_color(self, state: PetState) -> QtGui.QColor:
        if state.pulse > 0.05 and state.pulse_color is not None:
            return QtGui.QColor(state.pulse_color)
        if self._happy_until > state.t or state.mood in ("happy", "love", "joy", "star"):
            return QtGui.QColor("#f472b6")
        if state.dropping:
            return QtGui.QColor("#c084fc")
        if state.agent_active > 0:
            return QtGui.QColor("#34d399")
        if state.unread > 0:
            return QtGui.QColor("#fbbf24")
        return QtGui.QColor(theme.accent)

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
        alt = 0.0
        if not self._last_bounds.isEmpty():
            alt = max(0.0, (self._last_bounds.bottom() + 1.0) - (self.phys.y + self._h / 2.0))
        scale = clamp(1.0 - alt / 260.0, 0.28, 1.0)
        sw = body.width() * 0.46 * scale
        sh = 5.8 * scale
        cx = body.center().x()
        cy = body.bottom() + 2.0

        p.save()
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        # 地面环境色散投影（玻璃透光落在任务栏上的柔和彩光）
        glow_c = self._core_glow_color(state)
        rg = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), max(8.0, sw * 1.25))
        c0 = QtGui.QColor(glow_c)
        c0.setAlpha(int(round((54 if theme.dark else 36) * fade * scale)))
        c1 = QtGui.QColor(glow_c)
        c1.setAlpha(0)
        rg.setColorAt(0.0, c0)
        rg.setColorAt(1.0, c1)
        p.setBrush(rg)
        p.drawEllipse(QtCore.QPointF(cx, cy), sw * 1.22, sh * 1.45)

        # 紧贴底部的接触暗影
        alpha = int(round((92 if theme.dark else 64) * fade * scale))
        p.setBrush(QtGui.QColor(0, 0, 0, alpha))
        p.drawEllipse(QtCore.QPointF(cx, cy), sw * 0.85, sh * 0.85)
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
        if path is None or path.isEmpty():
            custom = self.build_path(body, m, state)
            clip_path = custom if custom is not None else body_path(
                body, self.body_radii(body.width(), body.height(), m)
            )
        else:
            clip_path = path

        glow_col = self._core_glow_color(state)
        dark = theme.dark

        # ---- 1) 内部次表面液态光学层（严格裁剪在一体软体轮廓内） ----
        if m < 0.85:
            opt_fade = 1.0 - m / 0.85
            p.save()
            p.setClipPath(clip_path)

            # 1a) 腹部次表面体积荧光（让果冻内部像盛着发光液体，而非干瘪灰片）
            breath = 0.5 + 0.5 * (0.0 if state.reduce_motion else math.sin(state.t * 1.9))
            core_pt = QtCore.QPointF(
                body.center().x() + self.phys.lean.x * 5.0,
                body.bottom() - body.height() * 0.28,
            )
            rg = QtGui.QRadialGradient(core_pt, max(24.0, body.width() * 0.68))
            c_in = QtGui.QColor(glow_col)
            c_in.setAlpha(int(round((76 if dark else 54) * opt_fade * (0.85 + 0.25 * breath))))
            c_mid = QtGui.QColor(125, 211, 252, int(round((34 if dark else 24) * opt_fade)))
            c_out = QtGui.QColor(glow_col)
            c_out.setAlpha(0)
            rg.setColorAt(0.0, c_in)
            rg.setColorAt(0.58, c_mid)
            rg.setColorAt(1.0, c_out)
            if dark:
                p.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Plus)
            p.fillRect(body.adjusted(-20, -24, 20, 12), rg)
            p.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_SourceOver)

            # 1b) 顶部穹顶水弯月面镜面反光弧（顺着左上方曲面柔和铺开）
            spec_g = QtGui.QLinearGradient(
                QtCore.QPointF(body.left() + body.width() * 0.18, body.top() - 8.0),
                QtCore.QPointF(body.center().x() + 6.0, body.top() + body.height() * 0.52),
            )
            hi = int(round((96 if dark else 155) * opt_fade))
            spec_g.setColorAt(0.0, QtGui.QColor(255, 255, 255, hi))
            spec_g.setColorAt(0.45, QtGui.QColor(255, 255, 255, int(hi * 0.24)))
            spec_g.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(spec_g)
            p.drawEllipse(
                QtCore.QPointF(body.center().x() - body.width() * 0.10, body.top() + body.height() * 0.16),
                body.width() * 0.36,
                body.height() * 0.24,
            )

            # 1c) 互动/落地时的全息琉璃扫光带（与精装闪卡美学一脉相承）
            foil_dt = state.t - self._foil_t0
            if 0.0 <= foil_dt < 0.82 and not state.reduce_motion:
                pos = foil_dt / 0.82
                span = body.width() + body.height()
                sx = body.left() - body.height() * 0.3 + span * (-0.2 + 1.4 * pos)
                band = max(18.0, body.width() * 0.34)
                fg = QtGui.QLinearGradient(sx - band, body.top(), sx + band, body.bottom())
                strength = math.sin(pos * math.pi) * 0.36 * opt_fade
                for stop, hex_c, mul in (
                    (0.00, "#ffffff", 0.0),
                    (0.28, "#c084fc", 0.65),
                    (0.46, "#7dd3fc", 0.92),
                    (0.56, "#fef08a", 0.95),
                    (0.74, "#f472b6", 0.65),
                    (1.00, "#ffffff", 0.0),
                ):
                    cc = QtGui.QColor(hex_c)
                    cc.setAlphaF(clamp(strength * mul, 0.0, 1.0))
                    fg.setColorAt(stop, cc)
                p.fillRect(body.adjusted(-18, -22, 18, 12), fg)

            p.restore()

        # ---- 2) 双层珠光色散菲涅尔边缘（沿整个一体轮廓描边，耳芽与机身浑然一体） ----
        p.save()
        p.strokePath(clip_path, QtGui.QPen(theme.outline(), 1.5))
        rim_alpha = lerp(210.0, 88.0, m)
        angle = 45.0 if state.reduce_motion else (state.t * 24.0) % 360.0
        conic = QtGui.QConicalGradient(body.center(), angle)
        stops = (
            (0.00, (186, 230, 253)),   # 冰晶青
            (0.20, (255, 255, 255)),   # 珍珠白高光
            (0.40, (249, 168, 212)),   # 樱花粉
            (0.62, (253, 230, 138)),   # 香槟金
            (0.82, (110, 231, 183)),   # 薄荷翠
            (1.00, (186, 230, 253)),
        )
        for pos, (cr, cg, cb) in stops:
            conic.setColorAt(pos, QtGui.QColor(cr, cg, cb, round(rim_alpha)))
        p.strokePath(clip_path, QtGui.QPen(QtGui.QBrush(conic), lerp(1.75, 1.15, m)))
        p.restore()

        # ---- 3) 灵动五官（优先驱动浮屿原生 28 表情 PetFace，随果冻倾侧与挤压联动） ----
        if m < 0.46:
            face_a = clamp(1.0 - m / 0.46, 0.0, 1.0)
            if state.face is not None and hasattr(state.face, "paint"):
                self._paint_native_petface(p, body, face_a, state)
            else:
                self._paint_fallback_face(p, body, face_a, state)

        # ---- 4) 悬浮微液滴粒子 ----
        if m < 0.35 and self._droplets:
            p.save()
            base_a = 1.0 - m / 0.35
            cx, cy = body.center().x(), body.center().y()
            for d in self._droplets:
                u = clamp((state.t - d["born"]) / max(0.05, d["life"]), 0.0, 1.0)
                a = base_a * (1.0 - u) ** 1.3
                if a <= 0.02:
                    continue
                px = cx + d["dx"]
                py = cy + d["dy"]
                rr = d["r"] * (1.0 - 0.3 * u)
                col = QtGui.QColor(d["col"])
                col.setAlphaF(clamp(a * 0.65, 0.0, 1.0))
                p.setBrush(col)
                p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, round(170 * a)), 0.8))
                p.drawEllipse(QtCore.QPointF(px, py), rr, rr)
            p.restore()

        # ---- 5) 状态光珠角标（Agent 活跃 / 未读消息） ----
        if m < 0.45 and (state.agent_active > 0 or state.unread > 0):
            self._paint_badge(p, body, 1.0 - m / 0.45, state)

        # ---- 6) 悬浮轻提示气泡 ----
        if m < 0.25:
            if self._say_until > state.t and self._say_text:
                text, col = self._say_text, self._say_color
            else:
                text, col = state.bubble_text, state.bubble_color
            if text:
                draw_pet_bubble(
                    p, body.center().x(), body.top() - 12.0, text, col, 1.0 - m / 0.25
                )

    def _paint_native_petface(
        self, p: QtGui.QPainter, body: QtCore.QRectF, alpha: float, state: PetState
    ) -> None:
        """将浮屿原生 PetFace 贴合在麻薯软体偏下腹的可爱黄金比例处，并随倾侧/挤压联动。"""
        lean = self.phys.lean.x
        sq = self.phys.squash.x
        fcx = body.center().x() + lean * 4.2
        fcy = body.center().y() + 3.5 + sq * 2.5
        p.save()
        p.translate(fcx, fcy)
        if abs(lean) > 0.01:
            p.rotate(lean * 7.0)
        p.scale(1.0 + sq * 0.14, 1.0 - sq * 0.12)
        p.translate(-fcx, -fcy)
        state.face.paint(p, fcx, fcy, 1.18, alpha)
        p.restore()

    def _paint_fallback_face(
        self, p: QtGui.QPainter, body: QtCore.QRectF, alpha: float, state: PetState
    ) -> None:
        """无宿主 PetFace 时（如独立单测离屏渲染）的发光五官兜底。"""
        p.save()
        p.setOpacity(clamp(alpha, 0.0, 1.0))
        lx = clamp(state.look.x() / 42.0, -6.0, 6.0)
        ly = clamp(state.look.y() / 42.0, -4.0, 4.0)
        cx = body.center().x() + lx + self.phys.lean.x * 3.5
        cy = body.center().y() + 3.0 + ly

        is_happy = self._happy_until > state.t or state.mood in ("happy", "joy", "proud", "celebrate")
        is_confused = self._confused_until > state.t or state.mood in ("confused", "spit")
        is_sleepy = state.mood in ("sleepy", "rest", "yawn")
        is_eat = state.dropping

        fg = QtGui.QColor(248, 250, 252) if theme.dark else QtGui.QColor(15, 23, 42)
        blush = QtGui.QColor(244, 114, 182, 120)

        if is_happy or state.near or is_eat:
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(blush)
            p.drawEllipse(QtCore.QPointF(cx - 18.0, cy + 7.0), 5.8, 3.0)
            p.drawEllipse(QtCore.QPointF(cx + 18.0, cy + 7.0), 5.8, 3.0)

        if is_happy:
            pen = QtGui.QPen(fg, 2.5, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            for ex in (cx - 12.0, cx + 12.0):
                p.drawArc(QtCore.QRectF(ex - 5.5, cy - 3.0, 11.0, 9.0), 20 * 16, 140 * 16)
        elif is_confused:
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(fg)
            p.drawEllipse(QtCore.QPointF(cx - 12.0, cy - 1.0), 4.2, 5.2)
            p.drawEllipse(QtCore.QPointF(cx + 12.0, cy + 0.5), 2.8, 2.8)
        elif is_sleepy:
            pen = QtGui.QPen(fg, 2.2, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QtCore.QPointF(cx - 17.0, cy), QtCore.QPointF(cx - 7.0, cy))
            p.drawLine(QtCore.QPointF(cx + 7.0, cy), QtCore.QPointF(cx + 17.0, cy))
            if not state.reduce_motion:
                p.setFont(ui_font(9.5, 700))
                p.setPen(QtGui.QColor(186, 230, 253, 210))
                dy = (state.t * 14.0) % 14.0
                p.drawText(QtCore.QPointF(body.right() - 6.0, body.top() + 8.0 - dy), "z")
        else:
            phase = state.t % 3.8
            blinking = (not state.reduce_motion) and phase > 3.64
            eh = 2.0 if blinking else 11.5
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            for ex in (cx - 12.0, cx + 12.0):
                if theme.dark and not blinking:
                    rg = QtGui.QRadialGradient(QtCore.QPointF(ex, cy), 10.0)
                    rg.setColorAt(0.0, QtGui.QColor(125, 211, 252, 95))
                    rg.setColorAt(1.0, QtGui.QColor(125, 211, 252, 0))
                    p.setBrush(rg)
                    p.drawEllipse(QtCore.QPointF(ex, cy), 9.5, 9.5)
                p.setBrush(fg)
                p.drawRoundedRect(QtCore.QRectF(ex - 4.2, cy - eh / 2.0, 8.4, eh), 4.0, 4.0)
                if not blinking:
                    p.setBrush(QtGui.QColor(255, 255, 255, 225))
                    p.drawEllipse(QtCore.QPointF(ex - 1.4, cy - 2.6), 1.6, 1.6)

        if is_eat:
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(24, 24, 38, 215))
            p.drawEllipse(QtCore.QPointF(cx, cy + 11.0), 8.2, 6.2)
            p.setBrush(QtGui.QColor(244, 114, 182, 225))
            p.drawEllipse(QtCore.QPointF(cx, cy + 13.8), 5.0, 2.8)
        else:
            pen = QtGui.QPen(fg, 1.8, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.drawArc(QtCore.QRectF(cx - 5.0, cy + 6.5, 10.0, 7.5), 200 * 16, 140 * 16)
        p.restore()

    def _paint_badge(
        self, p: QtGui.QPainter, body: QtCore.QRectF, alpha: float, state: PetState
    ) -> None:
        p.save()
        p.setOpacity(clamp(alpha, 0.0, 1.0))
        color = (
            QtGui.QColor(state.pulse_color)
            if (state.pulse_color is not None and state.pulse > 0.05)
            else QtGui.QColor("#34d399" if state.agent_active > 0 else "#f59e0b")
        )
        pulse = 1.0 + (0.24 * math.sin(state.t * 5.8) if not state.reduce_motion else 0.0)
        bx = body.right() - 10.0
        by = body.top() + 8.0
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        glow = QtGui.QColor(color)
        glow.setAlpha(95)
        p.setBrush(glow)
        p.drawEllipse(QtCore.QPointF(bx, by), 7.8 * pulse, 7.8 * pulse)
        p.setBrush(color)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 220), 1.0))
        p.drawEllipse(QtCore.QPointF(bx, by), 4.6, 4.6)
        p.restore()
