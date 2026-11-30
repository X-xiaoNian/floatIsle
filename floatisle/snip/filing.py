# -*- coding: utf-8 -*-
"""落盘小工具：PNG 保存 + 不重名的文件名。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6 import QtGui


def save_png(img: QtGui.QImage, path: str) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not img.save(str(p), "PNG"):
        raise OSError(f"无法写入 {p}")
    return str(p)


def unique_path(directory: Path, prefix: str = "截图") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    p = directory / f"{prefix}_{stamp}.png"
    n = 1
    while p.exists():
        p = directory / f"{prefix}_{stamp}_{n}.png"
        n += 1
    return p
