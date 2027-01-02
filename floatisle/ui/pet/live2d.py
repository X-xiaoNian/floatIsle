# -*- coding: utf-8 -*-
"""Live2D 桌宠适配预留层（契约 + 模型目录扫描 + 情绪参数映射表）。

当前版本不引入任何 OpenGL / Cubism 运行时依赖，只冻结契约与目录约定：
后续接入 `live2d-py` 或内嵌 WebView 渲染器时，只需实现 `Live2DAvatar` 的绘制与
参数下发，宿主 `Island`、`LifeHost`、`Absorb` 均无需改动。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from PySide6 import QtCore, QtGui

from ...core.config import DATA_DIR
from ..theme import theme, ui_font
from .base import PetAvatar, PetState

#: Live2D 模型存放根目录（本模块 import 时**绝不**创建目录）。
LIVE2D_MODELS_DIR = DATA_DIR / "models" / "live2d"

#: 浮屿情绪 / 交互态 → 标准 Cubism 3/4 参数与动作组映射表。
MOOD_TO_LIVE2D: dict[str, dict] = {
    "idle": {
        "motion_group": "Idle",
        "params": {"ParamEyeLSmile": 0.0, "ParamEyeRSmile": 0.0, "ParamMouthOpenY": 0.0, "ParamCheek": 0.0},
    },
    "happy": {
        "motion_group": "TapBody",
        "params": {"ParamEyeLSmile": 0.9, "ParamEyeRSmile": 0.9, "ParamMouthOpenY": 0.35, "ParamCheek": 0.7},
    },
    "poke": {
        "motion_group": "TapHead",
        "params": {"ParamEyeLSmile": 1.0, "ParamEyeRSmile": 1.0, "ParamBodyAngleZ": 6.0, "ParamCheek": 0.9},
    },
    "curious": {
        "motion_group": "Idle",
        "params": {"ParamBodyAngleZ": -8.0, "ParamMouthOpenY": 0.15},
    },
    "sleepy": {
        "motion_group": "Sleep",
        "params": {"ParamEyeLSmile": 0.2, "ParamEyeRSmile": 0.2, "ParamMouthOpenY": 0.25},
    },
    "devour": {
        "motion_group": "TapBody",
        "params": {"ParamMouthOpenY": 0.95, "ParamCheek": 0.5},
    },
    "chew": {
        "motion_group": "TapBody",
        "params": {"ParamMouthOpenY": 0.4, "ParamEyeLSmile": 0.7, "ParamEyeRSmile": 0.7},
    },
    "confused": {
        "motion_group": "Shake",
        "params": {"ParamBodyAngleZ": 10.0, "ParamMouthOpenY": 0.1},
    },
    "spit": {
        "motion_group": "Shake",
        "params": {"ParamMouthOpenY": 0.65, "ParamBodyAngleZ": -10.0},
    },
    "alert": {
        "motion_group": "TapHead",
        "params": {"ParamMouthOpenY": 0.4, "ParamBodyAngleZ": 0.0},
    },
    "working": {
        "motion_group": "Idle",
        "params": {"ParamEyeLSmile": 0.3, "ParamEyeRSmile": 0.3, "ParamMouthOpenY": 0.05},
    },
}


def scan_models(root: Path | None = None) -> list[dict]:
    """安全扫描 `*.model3.json`；目录不存在或无权读取时返回空列表。"""
    base = Path(root) if root is not None else LIVE2D_MODELS_DIR
    if not base.exists() or not base.is_dir():
        return []
    found: list[dict] = []
    try:
        for path in sorted(base.rglob("*.model3.json")):
            if path.is_file():
                found.append({"name": path.parent.name or path.stem, "path": str(path)})
    except OSError:
        return []
    return found


def live2d_runtime_available() -> bool:
    """探测当前环境是否已安装 `live2d` Python 运行时（不做实际导入）。"""
    return importlib.util.find_spec("live2d") is not None


class Live2DAvatar(PetAvatar):
    """Live2D 桌宠适配器骨架（未安装运行时时安全退化为占位徽章）。"""

    form_id = "pet_live2d"
    display_name = "Live2D（预留）"
    uses_gravity = False

    def __init__(self, model_path: str | None = None):
        self.model_path = model_path
        self._x = 0.0
        self._y = 0.0

    @staticmethod
    def available() -> bool:
        return live2d_runtime_available()

    @staticmethod
    def map_mood(mood: str) -> dict:
        key = str(mood or "idle").strip().lower()
        return dict(MOOD_TO_LIVE2D.get(key, MOOD_TO_LIVE2D["idle"]))

    def compact_size(self) -> tuple[float, float]:
        return 120.0, 140.0

    def position(self) -> QtCore.QPointF:
        return QtCore.QPointF(self._x, self._y)

    def set_position(self, x: float, y: float) -> None:
        self._x = float(x)
        self._y = float(y)

    def paint_overlay(
        self,
        p: QtGui.QPainter,
        body: QtCore.QRectF,
        morph_t: float,
        state: PetState,
        path: QtGui.QPainterPath | None = None,
    ) -> None:
        if morph_t > 0.5:
            return
        p.save()
        p.setOpacity(max(0.0, 1.0 - morph_t * 2.0))
        p.setPen(QtGui.QPen(theme.accent, 1.4, QtCore.Qt.PenStyle.DashLine))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(body.adjusted(2, 2, -2, -2), 18.0, 18.0)
        p.setFont(ui_font(10.5, 600))
        p.setPen(theme.text())
        p.drawText(body, QtCore.Qt.AlignmentFlag.AlignCenter, "Live2D\n待接入")
        p.restore()
