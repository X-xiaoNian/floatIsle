# -*- coding: utf-8 -*-
"""桌宠纯数值物理引擎（无 QWidget 依赖，便于单元测试）。

支持两种物理模式：
- `gravity_enabled=True`（液态玻璃灵）：重力下落、任务栏地面碰撞反弹 + Q 弹压扁弹簧、
  2D 速度倾侧 `lean`、果冻表面谐波震颤 `wobble`、左右墙弹性碰撞、自主巡逻小跳、拖放追食；
- `gravity_enabled=False`（浮游幽灵）：零重力惯性阻尼滑行、姿态倾角、四边软反弹、正弦悬停。
"""
from __future__ import annotations

import math
import random

from ..anim import Spring, clamp

GRAVITY = 1180.0
MAX_THROW_SPEED = 1600.0
GND_RESTITUTION = 0.28
WALL_RESTITUTION = 0.46
FLOAT_MARGIN = 28.0


class PetPhysics:
    """桌宠 2D 质点与软体挤压/倾侧/震颤物理状态。"""

    def __init__(
        self,
        half_w: float = 42.0,
        half_h: float = 36.0,
        *,
        gravity_enabled: bool = True,
    ):
        self.x = 0.0
        self.y = 0.0
        self.vx = 0.0
        self.vy = 0.0
        self.half_w = float(half_w)
        self.half_h = float(half_h)
        self.gravity_enabled = bool(gravity_enabled)
        self.dragging = False
        self.grounded = False
        self.facing = 1
        self.hover_phase = random.uniform(0.0, math.tau)
        self.hop_cd = random.uniform(4.2, 8.0)
        # squash > 0 表示压扁（宽↑ 高↓），< 0 表示拉长（宽↓ 高↑）
        self.squash = Spring(0.0, 290.0, 0.28, 0.003)
        self.squash.to(0.0)
        # lean ∈ [-1, 1]：水平运动/拖拽带来的身体前倾与果冻惯性摇摆
        self.lean = Spring(0.0, 240.0, 0.36, 0.003)
        self.lean.to(0.0)
        # wobble：落地/被戳后液态表面的高频微颤包络（指数衰减）
        self.wobble = 0.0
        self.wobble_phase = 0.0

    def set_position(self, x: float, y: float) -> None:
        self.x = float(x)
        self.y = float(y)

    def begin_drag(self) -> None:
        self.dragging = True
        self.grounded = False
        self.wobble = max(self.wobble, 0.35)

    def drag_to(self, tx: float, ty: float, dt: float) -> None:
        dt = max(1e-3, min(0.05, float(dt)))
        dx = float(tx) - self.x
        dy = float(ty) - self.y
        inst_vx = clamp(dx / dt, -MAX_THROW_SPEED, MAX_THROW_SPEED)
        inst_vy = clamp(dy / dt, -MAX_THROW_SPEED, MAX_THROW_SPEED)
        # 指数平滑瞬时速度，避免离散鼠标采样噪点导致拖拽变形抖动
        alpha = clamp(dt * 26.0, 0.15, 0.75)
        self.vx += (inst_vx - self.vx) * alpha
        self.vy += (inst_vy - self.vy) * alpha
        self.x = float(tx)
        self.y = float(ty)
        if abs(self.vx) > 20.0:
            self.facing = 1 if self.vx > 0 else -1
        speed = math.hypot(self.vx, self.vy)
        stretch = -clamp(speed / 1700.0, 0.0, 0.34)
        self.squash.to(stretch, 250.0, 0.52)
        self.squash.step(dt)
        lean_t = clamp(self.vx / 900.0, -0.85, 0.85)
        self.lean.to(lean_t, 260.0, 0.55)
        self.lean.step(dt)
        self.wobble = max(0.0, self.wobble * math.exp(-3.5 * dt))
        self.wobble_phase += dt * 22.0

    def end_drag(self, vx: float, vy: float) -> None:
        self.dragging = False
        self.vx = clamp(float(vx), -MAX_THROW_SPEED, MAX_THROW_SPEED)
        self.vy = clamp(float(vy), -MAX_THROW_SPEED, MAX_THROW_SPEED)
        if abs(self.vx) > 15.0:
            self.facing = 1 if self.vx > 0 else -1
        self.squash.to(0.0, 290.0, 0.28)
        self.lean.to(0.0, 240.0, 0.36)
        self.wobble = max(self.wobble, 0.45)

    def impulse_poke(self) -> None:
        """被戳一戳时的 Q 弹果冻震颤反馈。"""
        self.squash.v += 9.5
        self.lean.v += random.choice((-1.0, 1.0)) * 5.2
        self.wobble = min(1.0, self.wobble + 0.85)
        if self.gravity_enabled and self.grounded:
            self.vy = -155.0
            self.grounded = False

    def impulse_land_soft(self) -> None:
        """从面板收束回桌宠时的轻柔果冻抖动。"""
        self.squash.v += 5.5
        self.wobble = min(1.0, self.wobble + 0.55)

    def hover_offset(self, t: float) -> float:
        """零重力浮游形态的正弦呼吸偏移（不改写物理位置）。"""
        if self.gravity_enabled:
            return 0.0
        return math.sin(t * 2.1 + self.hover_phase) * 4.5

    def is_moving(self) -> bool:
        return (
            self.dragging
            or (self.gravity_enabled and not self.grounded)
            or math.hypot(self.vx, self.vy) > 3.5
            or not self.squash.rest
            or not self.lean.rest
            or self.wobble > 0.02
        )

    def step(
        self,
        dt: float,
        left: float,
        top: float,
        right: float,
        bottom: float,
        *,
        chase_x: float | None = None,
        reduce_motion: bool = False,
    ) -> None:
        dt = max(1.0 / 240.0, min(1.0 / 20.0, float(dt)))
        self.squash.to(0.0, 290.0, 0.28)
        self.squash.step(dt)

        if not self.dragging:
            lean_target = clamp(self.vx / 750.0, -0.65, 0.65)
            self.lean.to(lean_target, 240.0, 0.36)
            self.lean.step(dt)
            self.wobble *= math.exp(-4.2 * dt)
            if self.wobble < 0.008:
                self.wobble = 0.0
            else:
                self.wobble_phase += dt * 25.0

        if self.dragging:
            return

        if self.gravity_enabled:
            self._step_gravity(dt, left, top, right, bottom, chase_x, reduce_motion)
        else:
            self._step_float(dt, left, top, right, bottom)

    def _step_gravity(
        self,
        dt: float,
        left: float,
        top: float,
        right: float,
        bottom: float,
        chase_x: float | None,
        reduce_motion: bool,
    ) -> None:
        min_x = left + self.half_w
        max_x = right - self.half_w
        min_y = top + self.half_h
        max_y = bottom - self.half_h

        # 追食（外部或内部拖放靠近时）
        if chase_x is not None:
            dx = float(chase_x) - self.x
            if abs(dx) > 6.0:
                self.facing = 1 if dx > 0 else -1
                accel = clamp(dx * 7.0, -560.0, 560.0)
                self.vx += accel * dt
            if self.grounded and abs(dx) > 36.0 and not reduce_motion:
                self.vy = -220.0
                self.grounded = False
                self.squash.v -= 4.5
                self.wobble = max(self.wobble, 0.4)
        elif self.grounded and not reduce_motion:
            # 自主巡逻小跳
            self.hop_cd -= dt
            if self.hop_cd <= 0.0:
                self.hop_cd = random.uniform(4.2, 8.0)
                if self.x < min_x + 96.0:
                    self.facing = 1
                elif self.x > max_x - 96.0:
                    self.facing = -1
                else:
                    self.facing = random.choice((-1, 1))
                self.vy = -random.uniform(245.0, 325.0)
                self.vx = self.facing * random.uniform(70.0, 125.0)
                self.grounded = False
                self.squash.v -= 5.4
                self.wobble = max(self.wobble, 0.45)

        # 重力与水平阻尼
        self.vy += GRAVITY * dt
        drag = math.exp(-3.4 * dt) if self.grounded else math.exp(-0.55 * dt)
        self.vx *= drag

        self.x += self.vx * dt
        self.y += self.vy * dt

        # 左右墙反弹
        if self.x < min_x:
            self.x = min_x
            if self.vx < 0:
                self.vx = -self.vx * WALL_RESTITUTION
                self.facing = 1
                self.lean.v += 5.0
                self.wobble = max(self.wobble, 0.5)
        elif self.x > max_x:
            self.x = max_x
            if self.vx > 0:
                self.vx = -self.vx * WALL_RESTITUTION
                self.facing = -1
                self.lean.v -= 5.0
                self.wobble = max(self.wobble, 0.5)

        # 顶边夹紧
        if self.y < min_y:
            self.y = min_y
            if self.vy < 0:
                self.vy = -self.vy * 0.25

        # 任务栏地面碰撞 + Q 弹压扁 + 表面液波震颤
        if self.y >= max_y:
            impact = self.vy
            self.y = max_y
            if impact > 85.0:
                self.squash.v += min(12.0, impact / 50.0)
                self.wobble = min(1.0, self.wobble + clamp(impact / 420.0, 0.22, 0.92))
                self.vy = -impact * GND_RESTITUTION
                self.grounded = False
            else:
                self.vy = 0.0
                self.grounded = True
                if abs(self.vx) < 4.0:
                    self.vx = 0.0
        else:
            self.grounded = False

    def _step_float(
        self,
        dt: float,
        left: float,
        top: float,
        right: float,
        bottom: float,
    ) -> None:
        damp = math.exp(-3.8 * dt)
        self.vx *= damp
        self.vy *= damp
        if math.hypot(self.vx, self.vy) < 1.5:
            self.vx = 0.0
            self.vy = 0.0
        self.x += self.vx * dt
        self.y += self.vy * dt

        min_x = left + self.half_w + FLOAT_MARGIN
        max_x = right - self.half_w - FLOAT_MARGIN
        min_y = top + self.half_h + FLOAT_MARGIN
        max_y = bottom - self.half_h - FLOAT_MARGIN
        if min_x <= max_x:
            if self.x < min_x:
                self.x = min_x
                self.vx = abs(self.vx) * 0.45
            elif self.x > max_x:
                self.x = max_x
                self.vx = -abs(self.vx) * 0.45
        if min_y <= max_y:
            if self.y < min_y:
                self.y = min_y
                self.vy = abs(self.vy) * 0.45
            elif self.y > max_y:
                self.y = max_y
                self.vy = -abs(self.vy) * 0.45
        self.grounded = False
