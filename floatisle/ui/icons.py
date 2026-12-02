# -*- coding: utf-8 -*-
"""启动器图标：本地文件 / 程序图标、网络图片、网站 favicon 的统一取图入口。

`load_icon()` 是同步的：本地能拿到就直接返回 QPixmap；需要联网时先返回 None，
后台取到之后回调 `cb(本地路径)`，由调用方再 `load_image()` 一次并重绘。
下载与落盘在 `services/favicon.py`（线程池里跑），解码一律回主线程做。
"""
from __future__ import annotations

import os

from PySide6 import QtCore, QtGui, QtWidgets

from ..services.favicon import (cached_image, cached_site, fetch_image_async,
                                fetch_site_async, is_web)

_icon_provider = None
_images: dict[tuple[str, int], QtGui.QPixmap] = {}
_IMAGE_CACHE_MAX = 256
_DPR = 2.0


def program_icon(path: str, size: int = 64) -> QtGui.QPixmap | None:
    """文件 / 快捷方式 / 文件夹的系统图标；路径不存在返回 None。"""
    global _icon_provider
    raw = str(path or "")
    if not raw or not os.path.exists(raw):
        return None
    if _icon_provider is None:
        _icon_provider = QtWidgets.QFileIconProvider()
    pm = _icon_provider.icon(QtCore.QFileInfo(raw)).pixmap(size, size)
    return None if pm.isNull() else pm


def _fit(pm: QtGui.QPixmap | None, size: int) -> QtGui.QPixmap | None:
    """等比塞进 size×size 的方形里（不拉伸），并按 2 倍像素准备给高分屏。"""
    if pm is None or pm.isNull():
        return None
    box = max(1, int(round(size * _DPR)))
    out = pm.scaled(box, box, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                    QtCore.Qt.TransformationMode.SmoothTransformation)
    out.setDevicePixelRatio(_DPR)
    return out


def _render_svg(path: str, size: int) -> QtGui.QPixmap | None:
    try:
        from PySide6 import QtSvg
    except ImportError:
        return None
    r = QtSvg.QSvgRenderer(path)
    if not r.isValid():
        return None
    box = max(1, int(round(size * _DPR)))
    pm = QtGui.QPixmap(box, box)
    pm.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    r.render(p)
    p.end()
    return pm


def forget(path: str) -> None:
    """丢掉某张图的解码缓存：同一个路径重新抓到新内容后要用。"""
    key = str(path or "")
    for k in [k for k in _images if k[0] == key]:
        _images.pop(k, None)


def load_image(path: str, size: int = 28) -> QtGui.QPixmap | None:
    """读一张本地图片（ico / png / jpg / webp / gif / bmp / svg），等比缩放到 size。"""
    raw = str(path or "")
    if not raw or not os.path.exists(raw):
        return None
    key = (raw, size)
    hit = _images.get(key)
    if hit is not None:
        return hit
    pm = QtGui.QPixmap(raw)
    if pm.isNull() and raw.lower().endswith(".svg"):
        pm = _render_svg(raw, size) or QtGui.QPixmap()
    out = _fit(pm, size)
    if out is None:
        return None
    if len(_images) >= _IMAGE_CACHE_MAX:
        _images.clear()
    _images[key] = out
    return out


def any_pixmap(path: str, size: int = 28) -> QtGui.QPixmap | None:
    """一个本地路径的图标：能当图片读就读图，否则取系统图标（目录 / exe / 快捷方式）。"""
    raw = str(path or "")
    if not raw:
        return None
    return load_image(raw, size) or _fit(program_icon(raw), size)


def is_dark(pm: QtGui.QPixmap | None, threshold: float = 0.30) -> bool:
    """图标是不是整体偏暗（深色主题下会糊成一团）。

    只看不透明的像素；多数站点图标是「深色图形 + 透明底」，画在深色毛玻璃上几乎看不见，
    调用方据此垫一层浅色底片。
    """
    if pm is None or pm.isNull():
        return False
    img = pm.toImage().convertToFormat(QtGui.QImage.Format.Format_ARGB32)
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return False
    step = max(1, min(w, h) // 8)
    total = 0.0
    n = 0
    for y in range(0, h, step):
        for x in range(0, w, step):
            c = img.pixelColor(x, y)
            if c.alpha() < 96:
                continue
            total += (0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF())
            n += 1
    return bool(n) and (total / n) < threshold


def load_icon(spec: str, target: str, cb, size: int = 28) -> QtGui.QPixmap | None:
    """取一格的图标。

    - `spec` 是 http(s) 图片 → 抓那张图（落盘缓存）；
    - `spec` 是本地图片 / 程序 → 直接读它（配了图标就别再让网站图标盖掉）；
    - `spec` 为空而 `target` 是网址 → 抓该站点 favicon（落盘缓存）；
    - 其余按 `target` 的本地路径 / 程序图标处理。

    需要联网时立刻返回 None，并在取到后回调 `cb(本地路径)`。
    """
    s = str(spec or "").strip()
    t = str(target or "").strip()
    if is_web(s):
        hit = cached_image(s) or cached_site(s)
        if hit:
            pm = load_image(hit, size)
            if pm is not None:
                return pm

        def from_web(path):
            # 贴进来的多半是「网页地址」而不是图片直链；抓不到就退回本来该有的图标：
            # 程序项用它的系统图标，网址项用该站点的 favicon，别让格子一直空着。
            if path:
                cb(path)
                return
            if t and os.path.exists(t):
                cb(t)
                return
            fetch_site_async(t if is_web(t) else s, lambda p: cb(p) if p else None)

        fetch_image_async(s, from_web)
        return None
    if s and os.path.exists(s):
        return load_image(s, size) or _fit(program_icon(s), size)
    if is_web(t):
        hit = cached_site(t)
        if hit:
            pm = load_image(hit, size)
            if pm is not None:
                return pm
        fetch_site_async(t, lambda p: cb(p) if p else None)
        return None
    return _fit(program_icon(t), size)
