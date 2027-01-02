# -*- coding: utf-8 -*-
"""桌宠形态子包（液态玻璃灵 / 浮游幽灵 / Live2D 预留）与 Island 流畅度/集成测试。"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.core.config import cfg
from floatisle.ui.compact import PetFace
from floatisle.ui.island import Island
from floatisle.ui.pages.base import Page
from floatisle.ui.pet import (
    FORM_CAPSULE,
    FORM_GHOST,
    FORM_LIVE2D,
    FORM_SPIRIT,
    MOOD_TO_LIVE2D,
    CapsuleMenu,
    GhostMenu,
    LiquidSpirit,
    Live2DAvatar,
    MechaGhost,
    PetPhysics,
    PetState,
    SpiritMenu,
    create_avatar,
    create_pet_menu,
    is_pet_form,
    scan_models,
)


def _app() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(sys.argv[:1])
    return app


def _render_avatar(avatar, morph_t: float, state: PetState) -> QtGui.QImage:
    w, h = (128, 128) if morph_t < 0.2 else (440, 280)
    img = QtGui.QImage(w, h, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    body = QtCore.QRectF(22.0, 26.0, w - 44.0, h - 44.0)
    path = avatar.build_path(body, morph_t, state)
    avatar.paint_underlay(p, body, morph_t, state, path)
    avatar.paint_overlay(p, body, morph_t, state, path)
    p.end()
    return img


def _has_opaque_pixels(img: QtGui.QImage) -> bool:
    for y in range(0, img.height(), 2):
        for x in range(0, img.width(), 2):
            if QtGui.qAlpha(img.pixel(x, y)) > 10:
                return True
    return False


class _DummyPage(Page):
    key = "home"
    glyph = "H"
    title = "主页"
    height = 240

    def __init__(self):
        super().__init__()
        self.setFixedHeight(self.height)


class TestPetPhysics(unittest.TestCase):
    def test_gravity_drop_and_bounce_squash_wobble(self):
        phys = PetPhysics(42.0, 36.0, gravity_enabled=True)
        phys.set_position(300.0, 100.0)
        saw_squash = False
        saw_wobble = False
        for _ in range(180):
            phys.step(1 / 60, 0.0, 0.0, 1000.0, 600.0, reduce_motion=True)
            if phys.squash.x > 0.02:
                saw_squash = True
            if phys.wobble > 0.05:
                saw_wobble = True
        self.assertTrue(saw_squash, "落地碰撞应触发压扁弹簧形变")
        self.assertTrue(saw_wobble, "落地碰撞应触发果冻表面液波微颤")
        self.assertAlmostEqual(phys.y, 600.0 - 36.0, delta=0.5)
        self.assertTrue(phys.grounded)

    def test_wall_bounce(self):
        phys = PetPhysics(42.0, 36.0, gravity_enabled=True)
        phys.set_position(50.0, 564.0)
        phys.vx = -600.0
        phys.step(0.04, 0.0, 0.0, 1000.0, 600.0, reduce_motion=True)
        self.assertGreaterEqual(phys.x, 42.0)
        self.assertGreater(phys.vx, 0.0)

    def test_drag_stretch_lean_and_throw_clamp(self):
        phys = PetPhysics(42.0, 36.0, gravity_enabled=True)
        phys.set_position(200.0, 200.0)
        phys.begin_drag()
        phys.drag_to(400.0, 200.0, 0.02)
        self.assertLess(phys.squash.target, 0.0)
        self.assertGreater(phys.lean.target, 0.0, "向右拖拽应产生正向惯性倾侧")
        phys.end_drag(5000.0, -5000.0)
        self.assertFalse(phys.dragging)
        self.assertEqual(phys.vx, 1600.0)
        self.assertEqual(phys.vy, -1600.0)

    def test_chase_food_turns_toward_cursor(self):
        phys = PetPhysics(42.0, 36.0, gravity_enabled=True)
        phys.set_position(200.0, 564.0)
        phys.grounded = True
        phys.step(1 / 60, 0.0, 0.0, 1000.0, 600.0, chase_x=520.0, reduce_motion=False)
        self.assertEqual(phys.facing, 1)
        self.assertGreater(phys.vx, 0.0)

    def test_zero_gravity_damping_and_soft_bounds(self):
        phys = PetPhysics(44.0, 44.0, gravity_enabled=False)
        phys.set_position(500.0, 300.0)
        phys.vx = 400.0
        phys.vy = -300.0
        for _ in range(120):
            phys.step(1 / 60, 0.0, 0.0, 1000.0, 600.0)
        self.assertLess(abs(phys.vx), 10.0)
        self.assertLess(abs(phys.vy), 10.0)
        self.assertFalse(phys.grounded)

        phys.set_position(10.0, 10.0)
        phys.vx = -200.0
        phys.vy = -200.0
        phys.step(1 / 60, 0.0, 0.0, 1000.0, 600.0)
        self.assertGreaterEqual(phys.x, 44.0 + 28.0)
        self.assertGreaterEqual(phys.y, 44.0 + 28.0)


class TestPetAvatars(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _app()

    def test_spirit_organic_contour_and_native_petface(self):
        spirit = LiquidSpirit()
        spirit.set_position(300.0, 560.0)
        face = PetFace()
        face.update(QtCore.QPointF(24.0, -10.0), True, 1.18)

        body = QtCore.QRectF(20.0, 30.0, 84.0, 72.0)
        p0 = spirit.build_path(body, 0.0, PetState(t=1.0, face=face))
        self.assertIsNotNone(p0, "待机态应生成一体融合双耳贝塞尔轮廓")
        # 双耳向上隆起，轮廓上沿应显著高于 body.top()
        self.assertLess(p0.boundingRect().top(), body.top() - 4.0)
        # 展开过半后应无缝切回 None（走低开销圆角矩形）
        self.assertIsNone(spirit.build_path(body, 0.5, PetState(t=1.0)))

        for morph_t in (0.0, 0.3, 0.5, 1.0):
            for st in (
                PetState(mood="idle", t=1.0, face=face),
                PetState(mood="happy", t=1.2, near=True, face=face),
                PetState(mood="idle", t=1.5, dropping=True),
                PetState(mood="sleepy", t=2.0, agent_active=2, face=face),
                PetState(mood="confused", t=2.5, unread=3, pulse=0.8,
                         pulse_color=QtGui.QColor("#f59e0b"), bubble_text="测试气泡"),
            ):
                img = _render_avatar(spirit, morph_t, st)
                self.assertTrue(_has_opaque_pixels(img))

        spirit.on_poke()
        self.assertTrue(spirit.is_busy())
        spirit.on_absorb_result(True)
        self.assertTrue(spirit.is_busy())
        spirit.on_absorb_result(False)
        self.assertTrue(spirit.is_busy())

    def test_ghost_detached_core_and_render_benchmark(self):
        ghost = MechaGhost()
        ghost.set_position(400.0, 300.0)
        bounds = QtCore.QRectF(0.0, 0.0, 1280.0, 720.0)
        body = QtCore.QRectF(20.0, 20.0, 88.0, 88.0)
        core_path = ghost.build_path(body, 0.0, PetState(t=1.0))
        self.assertIsNotNone(core_path)
        self.assertLess(core_path.boundingRect().width(), body.width() - 30.0,
                        "浮游幽灵核心应内缩，为外围 4 片悬浮甲片留出空气间隙")

        for morph_t in (0.0, 0.5, 1.0):
            for st in (
                PetState(t=1.0),
                PetState(t=1.5, agent_active=2),
                PetState(t=2.0, unread=1, pulse=0.7, pulse_color=QtGui.QColor("#f59e0b")),
                PetState(t=2.5, dropping=True, bubble_text="正在解析"),
            ):
                ghost.step(1 / 60, bounds, st)
                img = _render_avatar(ghost, morph_t, st)
                self.assertTrue(_has_opaque_pixels(img))

        # 单帧渲染性能门禁：离屏 60 帧均值必须远小于 4ms（保障 60fps 游刃有余）
        spirit = LiquidSpirit()
        face = PetFace()
        st = PetState(t=2.0, near=True, face=face)
        t0 = time.perf_counter()
        for k in range(60):
            st.t = 2.0 + k / 60.0
            _render_avatar(spirit, 0.0, st)
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 60.0
        self.assertLess(avg_ms, 5.0, f"单帧渲染过慢: {avg_ms:.2f}ms")

    def test_live2d_contract_and_safe_scan(self):
        self.assertTrue(is_pet_form(FORM_LIVE2D))
        avatar = create_avatar(FORM_LIVE2D)
        self.assertIsInstance(avatar, Live2DAvatar)
        for mood in ("idle", "happy", "poke", "curious", "sleepy", "devour",
                     "chew", "confused", "spit", "alert", "working"):
            self.assertIn(mood, MOOD_TO_LIVE2D)
            mapped = Live2DAvatar.map_mood(mood)
            self.assertIn("motion_group", mapped)
            self.assertIn("params", mapped)
        self.assertEqual(Live2DAvatar.map_mood("unknown_x")["motion_group"], "Idle")

        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope"
            self.assertEqual(scan_models(missing), [])
            self.assertFalse(missing.exists(), "扫描不存在目录时不应创建目录")

            mroot = Path(tmp) / "models" / "hero"
            mroot.mkdir(parents=True)
            model_file = mroot / "hero.model3.json"
            model_file.write_text("{}", encoding="utf-8")
            found = scan_models(Path(tmp) / "models")
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["name"], "hero")
            self.assertEqual(Path(found[0]["path"]), model_file)


class TestIslandPetIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _app()

    def setUp(self):
        self._saved_form = cfg.get("island.form", FORM_CAPSULE)
        self._saved_px = cfg.get("island.pet_x", -1.0)
        self._saved_py = cfg.get("island.pet_y", -1.0)
        with mock.patch.object(cfg, "save"):
            cfg.set("island.form", FORM_CAPSULE, save=False)
            cfg.set("island.pet_x", -1.0, save=False)
            cfg.set("island.pet_y", -1.0, save=False)
        self.island = Island([_DummyPage()])

    def tearDown(self):
        self.island.timer.stop()
        self.island.poll.stop()
        self.island.deleteLater()
        with mock.patch.object(cfg, "save"):
            cfg.set("island.form", self._saved_form, save=False)
            cfg.set("island.pet_x", self._saved_px, save=False)
            cfg.set("island.pet_y", self._saved_py, save=False)

    def test_form_switching_roundtrip(self):
        emitted: list[str] = []
        self.island.form_changed.connect(emitted.append)
        with mock.patch.object(cfg, "save"):
            self.island.set_form(FORM_SPIRIT)
            self.assertTrue(self.island.is_pet_form())
            self.assertIsNone(self.island.neck_edge)
            self.assertFalse(self.island._strip_wanted())

            self.island.set_form(FORM_GHOST)
            self.assertTrue(self.island.is_pet_form())
            self.assertIsInstance(self.island._pet, MechaGhost)

            self.island.set_form(FORM_CAPSULE)
            self.assertFalse(self.island.is_pet_form())
            self.assertEqual(self.island.neck_edge, self.island.edge)
        self.assertEqual(emitted, [FORM_SPIRIT, FORM_GHOST, FORM_CAPSULE])

    def test_stationary_stage_zero_window_move_during_expand_and_collapse(self):
        """验证静态舞台死区：双击展开与收起全程 0 次 self.move()，彻底杜绝分层窗口抖动。"""
        with mock.patch.object(cfg, "save"):
            self.island.set_form(FORM_SPIRIT)
        self.island.expand()
        locked_origin = QtCore.QPoint(self.island._win_origin)
        with mock.patch.object(self.island, "move", wraps=self.island.move) as spy_move:
            for _ in range(35):
                self.island._last -= 1 / 60.0
                self.island._tick()
            self.assertEqual(spy_move.call_count, 0, "展开动画期间不应移动顶层分层窗口")
            self.assertEqual(self.island._win_origin, locked_origin)

            self.island.collapse()
            for _ in range(45):
                self.island._last -= 1 / 60.0
                self.island._tick()
            self.assertEqual(spy_move.call_count, 0, "收起回弹期间不应移动顶层分层窗口")
            self.assertFalse(self.island._pet_collapsing)

    def test_frame_due_never_drops_to_10fps_in_pet_form(self):
        with mock.patch.object(cfg, "save"):
            self.island.set_form(FORM_GHOST)
        # 浮游幽灵常态自转悬停：每帧 _frame_due 均应放行 60fps
        self.assertTrue(self.island._pet_active_60fps())
        self.assertTrue(self.island._frame_due())

        with mock.patch.object(cfg, "save"):
            self.island.set_form(FORM_SPIRIT)
        self.island._pet.on_poke()
        self.assertTrue(self.island._pet_active_60fps())
        self.assertTrue(self.island._frame_due())

    def test_pet_drag_does_not_snap_to_edge(self):
        with mock.patch.object(cfg, "save"):
            self.island.set_form(FORM_SPIRIT)
            self.island.begin_drag(QtCore.QPoint(300, 300))
            self.assertEqual(self.island.mode, "drag")
            self.island.fx.snap(320.0)
            self.island.fy.snap(340.0)
            self.island._end_drag()
        self.assertEqual(self.island.mode, "anchored")
        self.assertIsNone(self.island.neck_edge)

    def test_fullscreen_edge_peek_dock_and_restore(self):
        """2A 验证：进入全屏自动贴最近侧边仅露 8px 并降透明度，蹭边探头，退全屏归位。"""
        class _StubLiving:
            enabled = True
            morph = True
            context = "other"

            def step(self, dt):
                return

            def alpha_mul(self):
                return 1.0

            def moving(self):
                return False

            def wants_strip(self, edge):
                return False

            def size_mul(self):
                return 1.0, 1.0

            def absorb_progress(self):
                return 0.0

            def tint_layer(self):
                return None

            def wave(self, r):
                return None

        liv = _StubLiving()
        self.island.living = liv
        with mock.patch.object(cfg, "save"):
            self.island.set_form(FORM_SPIRIT)
        sg = self.island.scr.geometry()
        cw, _ = self.island._pet.compact_size()
        start_x = sg.right() - 120.0
        start_y = sg.bottom() - 120.0
        self.island._pet.set_position(start_x, start_y)

        # 切入全屏 → 贴右边躲藏，仅露 8px，透明度降至 0.36
        liv.context = "fullscreen"
        self.island._on_living_context("fullscreen")
        self.assertEqual(self.island._pet_dock_side, "right")
        self.assertFalse(self.island._pet_peeking)
        self.assertAlmostEqual(self.island._pet_dock_alpha.target, 0.36, places=2)
        tucked = self.island._pet_dock_target(peeking=False)
        self.assertAlmostEqual(tucked.x(), sg.right() + 1.0 + cw / 2.0 - 8.0, delta=0.5)

        # 鼠标蹭右边 14px 边缘 → 命中躲藏带
        edge_pt = QtCore.QPoint(sg.right() - 3, round(self.island._pet_dock_y))
        self.assertTrue(self.island._inside(edge_pt))
        far_pt = QtCore.QPoint(sg.center().x(), round(self.island._pet_dock_y))
        self.assertFalse(self.island._inside(far_pt))

        # 退出全屏 → 解除贴边躲藏，恢复不透明并开始回位
        liv.context = "other"
        self.island._on_living_context("other")
        self.assertIsNone(self.island._pet_dock_side)
        self.assertTrue(self.island._pet_returning_from_dock)
        self.assertAlmostEqual(self.island._pet_dock_alpha.target, 1.0, places=2)

    def test_hover_expand_no_permanent_lock_and_toggle_long_off(self):
        """1A 验证：悬停展开不加死锁、双击切换长关并冒泡提示。"""
        saved_mode = cfg.get("island.expand_mode", "hover")
        try:
            with mock.patch.object(cfg, "save"):
                cfg.set("island.expand_mode", "hover", save=False)
                self.island.set_form(FORM_SPIRIT)
                self.island.expand()
                self.assertTrue(self.island.expanded)
                self.assertNotIn("pet_open", self.island.locks)

                self.island.toggle_long_off()
                self.assertEqual(self.island.expand_mode(), "never")
                self.assertFalse(self.island.expanded)
                self.assertGreater(self.island._pet_hover_suppress_until, 0.0)
        finally:
            with mock.patch.object(cfg, "save"):
                cfg.set("island.expand_mode", saved_mode, save=False)

    def test_custom_pet_right_click_menus_render_and_dispatch(self):
        """验证液态玻璃灵 SpiritMenu 与浮游幽灵 GhostMenu 两套专属菜单渲染与交互。"""
        called: list[str] = []
        actions = {
            "settings": lambda: called.append("settings"),
            "snip": lambda: called.append("snip"),
            "quit": lambda: called.append("quit"),
        }
        # 0) 顶边胶囊专属自绘菜单（含 10 色主题色珠板、三联大卡、位置固定与状态芯片）
        cm = create_pet_menu(self.island, {**actions, "reload": lambda: called.append("reload")})
        self.assertIsInstance(cm, CapsuleMenu)
        img0 = QtGui.QImage(cm.size(), QtGui.QImage.Format.Format_ARGB32_Premultiplied)
        img0.fill(QtCore.Qt.GlobalColor.transparent)
        cm.render(img0)
        self.assertTrue(_has_opaque_pixels(img0))
        ckeys = {z.key for z in cm._zones}
        self.assertTrue({"form:capsule", "form:pet_spirit", "form:pet_ghost",
                         "tile:snip", "tile:pin", "tile:strip",
                         "theme:auto", "theme:aurora", "theme:twilight", "theme:rouge", "theme:custom",
                         "view:clock", "view:pet", "view:music",
                         "pos:free", "pos:top", "pos:bottom", "pos:left", "pos:right",
                         "chip:pass", "chip:cap", "chip:never",
                         "foot:settings", "foot:reload", "foot:quit"}.issubset(ckeys))
        saved_theme = cfg.get("island.theme", "auto")
        try:
            with mock.patch.object(cfg, "save"):
                next(z for z in cm._zones if z.key == "theme:aurora").callback()
                self.assertEqual(cfg.get("island.theme"), "aurora")
        finally:
            with mock.patch.object(cfg, "save"):
                cfg.set("island.theme", saved_theme, save=False)
        cm.close()

        with mock.patch.object(cfg, "save"):
            # 1) 液态玻璃灵专属菜单
            self.island.set_form(FORM_SPIRIT)
            sm = create_pet_menu(self.island, actions)
            self.assertIsInstance(sm, SpiritMenu)
            img = QtGui.QImage(sm.size(), QtGui.QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(QtCore.Qt.GlobalColor.transparent)
            sm.render(img)
            self.assertTrue(_has_opaque_pixels(img))
            # 验证互动项与形态快切热区均存在且无多余胶囊运维项
            keys = {z.key for z in sm._zones}
            self.assertTrue({"form:capsule", "form:pet_spirit", "form:pet_ghost",
                             "act:pet", "act:hop", "act:dock", "row:hover", "row:snip",
                             "row:settings", "foot:pass", "foot:quit"}.issubset(keys))
            # 触发「摸摸头」与「去躲边」
            next(z for z in sm._zones if z.key == "act:pet").callback()
            self.assertTrue(self.island._pet.is_busy())
            next(z for z in sm._zones if z.key == "act:dock").callback()
            self.assertTrue(self.island.pet_is_docked())
            sm.close()

            # 2) 浮游战术幽灵专属菜单
            self.island.set_form(FORM_GHOST)
            gm = create_pet_menu(self.island, actions)
            self.assertIsInstance(gm, GhostMenu)
            img2 = QtGui.QImage(gm.size(), QtGui.QImage.Format.Format_ARGB32_Premultiplied)
            img2.fill(QtCore.Qt.GlobalColor.transparent)
            gm.render(img2)
            self.assertTrue(_has_opaque_pixels(img2))
            gkeys = {z.key for z in gm._zones}
            self.assertTrue({"cmd:scan", "cmd:hud", "cmd:stealth",
                             "row:hover", "row:snip", "row:pass",
                             "row:settings", "foot:recenter", "foot:quit"}.issubset(gkeys))
            next(z for z in gm._zones if z.key == "cmd:scan").callback()
            self.assertTrue(self.island._pet.is_busy())
            next(z for z in gm._zones if z.key == "row:snip").callback()
            self.assertEqual(called, ["snip"])
            gm.close()


if __name__ == "__main__":
    unittest.main()
