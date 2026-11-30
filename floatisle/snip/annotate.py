# -*- coding: utf-8 -*-
"""截图标注：纯矢量条目，坐标统一用「虚拟桌面物理像素」。

为什么不做位图快照：一张 4K 选区快照就是 33 MB，撤销栈里放几层内存立刻翻十倍。
这里每个条目只是几个点 + 颜色 + 线宽，撤销就是 pop 列表；马赛克也不预先渲染，
绘制时才把底图对应区域缩到很小再放大（噪声方块），零额外常驻内存。
"""
from __future__ import annotations

import math

from PySide6 import QtCore, QtGui

from ..ui.theme import ui_font

Qt = QtCore.Qt
ACCENT = "#FF3B30"
TOOLS = ("rect", "ellipse", "arrow", "pen", "mosaic", "text")
FONT_PX = 15.0          # 文字标注的逻辑字号


def make(kind: str, pt: QtCore.QPointF, dpr: float) -> dict:
    """新建条目；pt 为桌面物理像素。"""
    w = max(1.6, 2.2 * dpr)
    it = {"kind": kind, "color": QtGui.QColor(ACCENT), "w": w,
          "pts": [QtCore.QPointF(pt), QtCore.QPointF(pt)]}
    if kind == "text":
        it["text"] = ""
        it["size"] = max(9.0, FONT_PX * dpr)
    return it


def grow(it: dict, pt: QtCore.QPointF):
    """拖动中更新条目：画笔追加点，其余工具只移动第二个角点。"""
    if it["kind"] == "pen":
        last = it["pts"][-1]
        if abs(last.x() - pt.x()) + abs(last.y() - pt.y()) >= 1.0:
            it["pts"].append(QtCore.QPointF(pt))
    else:
        it["pts"][1] = QtCore.QPointF(pt)


def is_big_enough(it: dict) -> bool:
    """过小的拖动（误触）直接丢弃。"""
    pts = it["pts"]
    if it["kind"] == "pen":
        return len(pts) > 2
    if it["kind"] == "text":
        return bool((it.get("text") or "").strip())
    a, b = pts[0], pts[1]
    return abs(a.x() - b.x()) >= 3 and abs(a.y() - b.y()) >= 3


def rect_of(it: dict) -> QtCore.QRectF:
    return QtCore.QRectF(it["pts"][0], it["pts"][1]).normalized()


def draw_items(p: QtGui.QPainter, items: list[dict], base: QtGui.QImage | None):
    for it in items:
        _draw(p, it, base)


def _pen(color: QtGui.QColor, w: float) -> QtGui.QPen:
    pen = QtGui.QPen(color, w)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _draw(p: QtGui.QPainter, it: dict, base: QtGui.QImage | None):
    kind = it.get("kind")
    color = it["color"]
    w = it["w"]
    if kind in ("rect", "ellipse"):
        r = rect_of(it)
        p.setPen(_pen(color, w))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r) if kind == "rect" else p.drawEllipse(r)
    elif kind == "arrow":
        _arrow(p, it["pts"][0], it["pts"][1], color, w)
    elif kind == "pen":
        pts = it["pts"]
        if len(pts) < 2:
            return
        path = QtGui.QPainterPath(pts[0])
        for q in pts[1:]:
            path.lineTo(q)
        p.setPen(_pen(color, w))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
    elif kind == "mosaic":
        _mosaic(p, it, base)
    elif kind == "text":
        text = it.get("text") or ""
        if text:
            f = ui_font(it.get("size", FONT_PX))
            p.setFont(f)
            p.setPen(color)
            fm = QtGui.QFontMetricsF(f)
            p.drawText(QtCore.QPointF(it["pts"][0].x(), it["pts"][0].y() + fm.ascent()), text)


def _arrow(p: QtGui.QPainter, a: QtCore.QPointF, b: QtCore.QPointF,
           color: QtGui.QColor, w: float):
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length = math.hypot(dx, dy)
    if length < 2:
        return
    ang = math.atan2(dy, dx)
    head = max(9.0, w * 3.4)
    half = head * 0.44
    ux, uy = math.cos(ang), math.sin(ang)
    px, py = -uy, ux
    shaft_end = QtCore.QPointF(b.x() - ux * head * 0.72, b.y() - uy * head * 0.72)
    p.setPen(_pen(color, w))
    p.drawLine(a, shaft_end)
    tip = QtCore.QPointF(b)
    left = QtCore.QPointF(b.x() - ux * head + px * half, b.y() - uy * head + py * half)
    right = QtCore.QPointF(b.x() - ux * head - px * half, b.y() - uy * head - py * half)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPolygon(QtGui.QPolygonF([tip, left, right]))


# 像素化缓存：拖动中的马赛克每次重绘都会重算，这里按 (底图, 区域, 块大小) 复用
_mosaic_cache: dict = {}


def _mosaic(p: QtGui.QPainter, it: dict, base: QtGui.QImage | None):
    if base is None or base.isNull():
        return
    r = rect_of(it)
    ri = r.toAlignedRect().intersected(QtCore.QRect(0, 0, base.width(), base.height()))
    if ri.width() < 3 or ri.height() < 3:
        return
    block = max(4, int(round(it["w"] * 3.6)))
    tw, th = max(1, ri.width() // block), max(1, ri.height() // block)
    key = (int(base.cacheKey()), ri.x(), ri.y(), ri.width(), ri.height(), block)
    small = _mosaic_cache.get(key)
    if small is None:
        if len(_mosaic_cache) > 8:          # 只留最近几个，避免拖动时无限增长
            _mosaic_cache.clear()
        small = base.copy(ri).scaled(tw, th, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.FastTransformation)
        _mosaic_cache[key] = small
    p.save()
    p.setClipRect(r)
    p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, False)
    p.drawImage(r, small)
    p.restore()
