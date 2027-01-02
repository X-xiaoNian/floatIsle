# -*- coding: utf-8 -*-
"""可插拔桌宠形态子包：液态玻璃灵（主力）、浮游幽灵（备选）、Live2D（预留）。"""
from __future__ import annotations

from .base import PetAvatar, PetState, draw_pet_bubble
from .ghost import MechaGhost
from .live2d import LIVE2D_MODELS_DIR, MOOD_TO_LIVE2D, Live2DAvatar, scan_models
from .menu import CapsuleMenu, GhostMenu, SpiritMenu, create_pet_menu
from .physics import PetPhysics
from .spirit import LiquidSpirit

FORM_CAPSULE = "capsule"
FORM_SPIRIT = "pet_spirit"
FORM_GHOST = "pet_ghost"
FORM_LIVE2D = "pet_live2d"

#: UI 下拉 / 分段选择 / 右键菜单共用的形态列表（Live2D 运行时未接入前不暴露给常规切换）。
FORM_CHOICES: list[tuple[str, str]] = [
    ("顶边胶囊", FORM_CAPSULE),
    ("液态玻璃灵", FORM_SPIRIT),
    ("浮游幽灵", FORM_GHOST),
]

VALID_FORMS: tuple[str, ...] = (FORM_CAPSULE, FORM_SPIRIT, FORM_GHOST, FORM_LIVE2D)


def is_pet_form(form: str | None) -> bool:
    return str(form or "") in (FORM_SPIRIT, FORM_GHOST, FORM_LIVE2D)


def create_avatar(form: str | None) -> PetAvatar | None:
    f = str(form or FORM_CAPSULE)
    if f == FORM_SPIRIT:
        return LiquidSpirit()
    if f == FORM_GHOST:
        return MechaGhost()
    if f == FORM_LIVE2D:
        return Live2DAvatar()
    return None


__all__ = [
    "FORM_CAPSULE",
    "FORM_SPIRIT",
    "FORM_GHOST",
    "FORM_LIVE2D",
    "FORM_CHOICES",
    "VALID_FORMS",
    "is_pet_form",
    "create_avatar",
    "PetAvatar",
    "PetState",
    "PetPhysics",
    "LiquidSpirit",
    "MechaGhost",
    "Live2DAvatar",
    "CapsuleMenu",
    "SpiritMenu",
    "GhostMenu",
    "create_pet_menu",
    "LIVE2D_MODELS_DIR",
    "MOOD_TO_LIVE2D",
    "scan_models",
    "draw_pet_bubble",
]
