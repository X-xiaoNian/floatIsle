# -*- coding: utf-8 -*-
"""程序化矢量小脸：QPainter 几何 + Spring 状态过渡。"""
from __future__ import annotations

import math
import random
import time

from PySide6 import QtCore, QtGui

from .anim import Spring, clamp
from .theme import theme

Qt = QtCore.Qt


class PetFace:
    """无素材、无逐帧动画的矢量表情。所有形状都由独立弹簧驱动。"""

    MOODS = ("happy", "sleepy", "shy", "pout", "squint", "love", "star", "surprise")

    def __init__(self):
        self.gaze_x = Spring(0, 150, 0.82, 0.002)
        self.gaze_y = Spring(0, 150, 0.82, 0.002)
        self.happy = Spring(0, 190, 0.78, 0.002)
        self.sleepy = Spring(0, 90, 1.0, 0.002)
        self.special = Spring(0, 210, 0.76, 0.002)
        self.wide = Spring(0, 240, 0.58, 0.002)
        self.blush = Spring(0, 130, 0.86, 0.002)
        self.mouth = Spring(0, 180, 0.82, 0.002)
        self.mood = "default"
        self._last_mood = ""
        self._near = False
        self._m = "default"
        self._t = time.monotonic()
        self.blink_at = self._t + 2.5
        self.last_attention = self._t
        self.surprise_until = 0.0
        self.spread = 0.0
        self.tilt = 0.0

    def react(self, kind: str = "surprise"):
        now = time.monotonic()
        self.last_attention = now
        if kind == "surprise":
            self.surprise_until = now + 1.4
            self.wide.v += 8.0

    def _pick(self):
        choices = [m for m in self.MOODS if m != self._last_mood]
        self.mood = random.choice(choices)
        self._last_mood = self.mood

    def _step(self, look: QtCore.QPointF, near: bool, s: float) -> float:
        now = time.monotonic()
        dt = min(0.05, max(0.001, now - self._t))
        self._t = now
        if near and not self._near:
            self._pick()
        elif self._near and not near:
            self.mood = "default"
        self._near = near
        if near:
            self.last_attention = now

        m = self.mood if near else "default"
        if now < self.surprise_until:
            m = "surprise"
        self._m = m

        if not near and abs(look.x()) > 420 * s:
            gx = math.sin(now * 0.55) * 0.8 + math.sin(now * 1.7) * 0.15
            gy = math.sin(now * 0.37) * 0.35
        else:
            gx = clamp(look.x() / max(1.0, 90.0 * s), -1.0, 1.0)
            gy = clamp(look.y() / max(1.0, 60.0 * s), -1.0, 1.0)
        if m == "shy":
            gx, gy = gx * 0.3 + 0.48, max(gy, 0.68)
        self.gaze_x.to(gx)
        self.gaze_y.to(gy)

        self.happy.to(1.0 if m == "happy" else 0.0)
        self.sleepy.to(0.52 if m == "sleepy" or
                       (now - self.last_attention > 60 and m == "default") else 0.0)
        self.special.to(1.0 if m in ("pout", "squint", "love", "star") else 0.0)
        self.wide.to(1.0 if m == "surprise" else (0.35 if m == "star" else 0.0))
        self.blush.to({"shy": 1.0, "love": 0.82, "happy": 0.55}.get(m, 0.0))
        self.mouth.to(1.0 if m == "surprise" else (0.65 if m == "pout" else 0.0))

        for spring in (self.gaze_x, self.gaze_y, self.happy, self.sleepy,
                       self.special, self.wide, self.blush, self.mouth):
            spring.step(dt)

        # 单次眨眼 0.16–0.34s；sin 包络让闭合和张开都平滑。
        dur = 0.16 + 0.18 * clamp(self.sleepy.x, 0.0, 1.0)
        if now >= self.blink_at + dur:
            gap = 2.4 + (math.sin(now * 12.9898) * 0.5 + 0.5) * 3.2
            self.blink_at = now + gap * (1.6 if self.sleepy.x > 0.3 else 1.0)
        blink = 0.0
        if self.blink_at <= now < self.blink_at + dur and m not in ("love", "squint"):
            blink = math.sin(math.pi * (now - self.blink_at) / dur)
        return blink

    @staticmethod
    def _heart(cx: float, cy: float, h: float) -> QtGui.QPainterPath:
        p = QtGui.QPainterPath()
        p.moveTo(cx, cy + h * 0.30)
        p.cubicTo(cx - h * 0.78, cy - h * 0.08,
                  cx - h * 0.46, cy - h * 0.78, cx, cy - h * 0.36)
        p.cubicTo(cx + h * 0.46, cy - h * 0.78,
                  cx + h * 0.78, cy - h * 0.08, cx, cy + h * 0.30)
        p.closeSubpath()
        return p

    @staticmethod
    def _star(cx: float, cy: float, r: float) -> QtGui.QPainterPath:
        p = QtGui.QPainterPath()
        p.moveTo(cx, cy - r)
        p.lineTo(cx + r * 0.22, cy - r * 0.22)
        p.lineTo(cx + r, cy)
        p.lineTo(cx + r * 0.22, cy + r * 0.22)
        p.lineTo(cx, cy + r)
        p.lineTo(cx - r * 0.22, cy + r * 0.22)
        p.lineTo(cx - r, cy)
        p.lineTo(cx - r * 0.22, cy - r * 0.22)
        p.closeSubpath()
        return p

    def paint(self, p: QtGui.QPainter, cx: float, cy: float, s: float, a: float,
              look: QtCore.QPointF, near: bool):
        if a <= 0.005:
            return
        blink = self._step(look, near, s)
        m = self._m
        gx, gy = self.gaze_x.x, self.gaze_y.x
        sleepy = clamp(self.sleepy.x, 0.0, 1.0)
        special = clamp(self.special.x, 0.0, 1.0)
        wide = clamp(self.wide.x, 0.0, 1.0)
        pink = QtGui.QColor("#FF7CA2")
        heart_pink = QtGui.QColor("#FF5C8A")
        eye = QtGui.QColor("#FFFFFF" if theme.dark else "#1A1A1A")
        eye.setAlpha(round(242 * a))
        centers = []
        eye_h = 15.0 * s
        eye_w = eye_h * 0.73
        inner_gap = eye_h
        center_offset = (inner_gap + eye_w) * 0.5

        p.save()
        try:
            # 按压时整体轻微压扁，双眼外移并向外倾斜。
            p.translate(cx, cy)
            p.scale(1.05 if abs(self.spread) > 0.01 or abs(self.tilt) > 0.01 else 1.0,
                    0.84 if abs(self.spread) > 0.01 or abs(self.tilt) > 0.01 else 1.0)
            p.translate(-cx, -cy)

            for side in (-1, 1):
                ex = cx + side * center_offset + gx * 3.2 * s + side * self.spread * s * 0.5
                ey = cy + gy * 2.8 * s
                centers.append((ex, ey, side))
                w = eye_w * (1.0 + 0.12 * wide) * (1.0 + 0.25 * blink)
                h = eye_h * (1.0 + 0.18 * wide) * (1.0 - 0.88 * blink)
                if m == "surprise":
                    w *= 1.08
                    h *= 1.12
                h = max(eye_h * 0.12, h)
                rect = QtCore.QRectF(ex - w / 2, ey - h / 2, w, h)

                p.save()
                if abs(self.tilt) > 0.01:
                    p.translate(ex, ey)
                    p.rotate(side * self.tilt)
                    p.translate(-ex, -ey)

                # 极淡径向光晕，只铺在眼睛后方，不加阴影和材质高光。
                halo_color = heart_pink if m == "love" else QtGui.QColor("#FFFFFF")
                halo_color.setAlpha(round((42 if theme.dark else 20) * a))
                halo = QtGui.QRadialGradient(QtCore.QPointF(ex, ey), eye_h * 1.15)
                halo.setColorAt(0.0, halo_color)
                halo_color.setAlpha(0)
                halo.setColorAt(1.0, halo_color)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QtCore.QPointF(ex, ey), eye_h * 1.15, eye_h * 1.15)

                if m == "love" and special > 0.01:
                    c = QtGui.QColor(heart_pink)
                    c.setAlpha(round(255 * a * special))
                    p.setBrush(c)
                    p.drawPath(self._heart(ex, ey, eye_h * (0.78 + 0.05 * math.sin(self._t * 7))))
                    p.restore()
                    continue

                if m == "squint" and special > 0.01:
                    pen = QtGui.QPen(eye, 2.0 * s, Qt.PenStyle.SolidLine,
                                     Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                    p.setPen(pen)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    k = eye_h * 0.34 * special
                    d = -side
                    path = QtGui.QPainterPath()
                    path.moveTo(ex - d * k, ey - k)
                    path.lineTo(ex + d * k, ey)
                    path.lineTo(ex - d * k, ey + k)
                    p.drawPath(path)
                    p.restore()
                    continue

                if m == "star":
                    p.setBrush(eye)
                    p.drawRoundedRect(rect, eye_w * 0.42, eye_w * 0.42)
                    star = QtGui.QColor("#FFCF5A")
                    star.setAlpha(round(245 * a))
                    p.setBrush(star)
                    p.drawPath(self._star(ex, ey, eye_h * 0.25))
                    p.restore()
                    continue

                shape = QtGui.QPainterPath()
                shape.addRoundedRect(rect, min(w, h) * 0.42, min(w, h) * 0.42)

                if sleepy > 0.01:
                    # 上眼皮遮住约一半眼高。
                    lid = QtGui.QPainterPath()
                    lid.addRect(QtCore.QRectF(rect.left() - 1, rect.top() - 1,
                                              rect.width() + 2, (rect.height() + 2) * 0.5 * sleepy))
                    shape = shape.subtracted(lid)

                if m == "happy" and self.happy.x > 0.01:
                    # 圆形遮挡切出眼睛底部月牙。
                    cut_r = w * 0.88
                    cut = QtGui.QPainterPath()
                    cut.addEllipse(QtCore.QPointF(ex, rect.bottom() + cut_r * 0.72),
                                   cut_r, cut_r)
                    shape = shape.subtracted(cut)

                if m == "pout" and special > 0.01:
                    # 只切掉内侧上角的一小块几何楔形，不画独立眉毛。
                    wedge = QtGui.QPainterPath()
                    if side < 0:
                        wedge.moveTo(rect.right() - w * 0.34, rect.top() - 1)
                        wedge.lineTo(rect.right() + 1, rect.top() - 1)
                        wedge.lineTo(rect.right() + 1, rect.top() + h * 0.28 * special)
                    else:
                        wedge.moveTo(rect.left() + w * 0.34, rect.top() - 1)
                        wedge.lineTo(rect.left() - 1, rect.top() - 1)
                        wedge.lineTo(rect.left() - 1, rect.top() + h * 0.28 * special)
                    wedge.closeSubpath()
                    shape = shape.subtracted(wedge)

                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(eye)
                p.drawPath(shape)
                p.restore()

            # 腮红：标准几何尺寸与相对位置。
            blush_alpha = round(170 * clamp(self.blush.x, 0.0, 1.0) * a)
            if blush_alpha:
                blush = QtGui.QColor(pink)
                blush.setAlpha(blush_alpha)
                p.setBrush(blush)
                p.setPen(Qt.PenStyle.NoPen)
                for ex, ey, side in centers:
                    p.drawEllipse(QtCore.QRectF(ex + side * eye_h * 0.5 - eye_h * 0.145,
                                                ey + eye_h * 0.55 - eye_h * 0.08,
                                                eye_h * 0.29, eye_h * 0.16))

            # 嘴巴独立形变；默认浅弧，惊讶时切换小椭圆，嘟嘴时收成短线。
            mx = cx + gx * 3.2 * s
            my = cy + eye_h * 0.66 + gy * 2.8 * s
            mouth_color = QtGui.QColor(eye)
            mouth_color.setAlpha(round(230 * a))
            if m == "surprise":
                p.setBrush(mouth_color)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QtCore.QRectF(mx - eye_h * 0.09, my - eye_h * 0.09,
                                            eye_h * 0.18, eye_h * 0.24))
            else:
                width = eye_h * 0.47 * (1.0 - 0.35 * self.mouth.x)
                depth = eye_h * 0.28 * (1.0 - 0.55 * self.mouth.x)
                path = QtGui.QPainterPath()
                path.moveTo(mx - width / 2, my)
                path.quadTo(mx, my + depth, mx + width / 2, my)
                pen = QtGui.QPen(mouth_color, 1.8 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
        finally:
            p.restore()
