# -*- coding: utf-8 -*-
"""自定义配色：色值解析、明暗推断、覆盖合并，以及「只存用户改过的那几项」。

这一组守住的是「选了自定义没反应」那个坑的根：默认自定义色板曾经是天空的复制品，
而设置页没有任何编辑入口。现在两端渐变由 island.custom_palette 驱动，所以解析和
合并的边界都要有断言，别让手改 config.json 的人一写错就整个界面起不来。
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from floatisle.core.config import cfg
from floatisle.ui import theme as T


class RgbaTests(unittest.TestCase):
    def test_list_with_alpha(self):
        self.assertEqual(T._rgba([1, 2, 3, 4], [9, 9, 9, 9]), [1, 2, 3, 4])

    def test_list_without_alpha_keeps_fallback_alpha(self):
        self.assertEqual(T._rgba([10, 20, 30], [0, 0, 0, 128]), [10, 20, 30, 128])

    def test_short_hex(self):
        self.assertEqual(T._rgba("#abc", [0, 0, 0, 255])[:3], [170, 187, 204])

    def test_long_hex(self):
        self.assertEqual(T._rgba("#ff8c78", [0, 0, 0, 255])[:3], [255, 140, 120])

    def test_hex_with_alpha(self):
        self.assertEqual(T._rgba("#20ff8c78", [0, 0, 0, 0]), [32, 255, 140, 120])

    def test_values_clamped(self):
        self.assertEqual(T._rgba([300, -5, 128, 999], [0, 0, 0, 0]), [255, 0, 128, 255])

    def test_garbage_falls_back(self):
        fallback = [7, 7, 7, 7]
        for bad in ("nope", "#zzzzzz", None, {}, [], 42, "12"):
            with self.subTest(bad=bad):
                self.assertEqual(T._rgba(bad, fallback), fallback)

    def test_broken_numbers_fall_back(self):
        self.assertEqual(T._rgba(["a", "b", "c"], [1, 2, 3, 4]), [1, 2, 3, 4])


class LuminanceTests(unittest.TestCase):
    def test_opaque_dark_and_light(self):
        self.assertTrue(T.gradient_is_dark([0, 0, 0, 255], [10, 10, 10, 255]))
        self.assertFalse(T.gradient_is_dark([255, 255, 255, 255], [240, 240, 240, 255]))

    def test_transparent_is_treated_as_midway(self):
        # 全透明的色值本身不提供亮度信息，按「身后中灰」折中，不该判成纯黑
        self.assertFalse(T.gradient_is_dark([0, 0, 0, 0], [0, 0, 0, 0]))

    def test_one_medium_dark_end_keeps_light_drape(self):
        # 只有一端偏暗、另一端很亮时整体仍算浅色 —— 这是「只改起点」时的预期
        self.assertFalse(T.gradient_is_dark([100, 100, 100, 255], [247, 239, 225, 230]))

    def test_extreme_contrast_degrades_to_dark_text_fallback(self):
        # 一端纯黑一端近白：这种渐变两端不可能同时读清，按平均亮度归到深色一档
        self.assertTrue(T.gradient_is_dark([0, 0, 0, 255], [252, 250, 245, 250]))

    def test_builtin_presets(self):
        self.assertFalse(T.gradient_is_dark(*T.preset_gradient("sky")))
        self.assertFalse(T.gradient_is_dark(*T.preset_gradient("coral")))
        self.assertFalse(T.gradient_is_dark(*T.preset_gradient("aurora")))
        self.assertTrue(T.gradient_is_dark(*T.preset_gradient("twilight")))


class PresetTests(unittest.TestCase):
    def test_presets_match_their_palette(self):
        for name, _label in T.GRADIENT_PRESETS:
            with self.subTest(name=name):
                tint, tint2 = T.preset_gradient(name)
                self.assertEqual(tint, list(T.PALETTES[name]["tint"]))
                self.assertEqual(tint2, list(T.PALETTES[name]["tint2"]))

    def test_unknown_preset_falls_back_to_sky(self):
        self.assertEqual(T.preset_gradient("no-such-theme"),
                         T.preset_gradient("sky"))

    def test_every_preset_actually_has_a_gradient(self):
        for name, _label in T.GRADIENT_PRESETS:
            with self.subTest(name=name):
                self.assertIn("tint2", T.PALETTES[name])


class PresetComboTests(unittest.TestCase):
    """「从预设起步」下拉要跟着当前渐变回填 —— 只建项不回填会一直显示第一项。"""

    def setUp(self):
        from PySide6 import QtGui
        self.QtGui = QtGui

    def _index(self, tint, tint2) -> int:
        from floatisle.ui.pages.settings import SettingsPage
        c1 = self.QtGui.QColor(*tint)
        c2 = self.QtGui.QColor(*tint2)
        return SettingsPage._preset_index(c1, c2)

    def test_each_preset_maps_to_its_own_row(self):
        from floatisle.ui.pages.settings import PRESET_KEEP
        from floatisle.ui import theme as TH

        self.assertEqual(PRESET_KEEP, "自定义")
        for i, (key, _label) in enumerate(TH.GRADIENT_PRESETS, start=1):
            with self.subTest(key=key):
                self.assertEqual(self._index(*TH.preset_gradient(key)), i)

    def test_hand_edited_gradient_falls_back_to_first_row(self):
        self.assertEqual(self._index([12, 34, 56, 200], [78, 90, 123, 210]), 0)

    def test_one_end_matching_is_not_enough(self):
        from floatisle.ui import theme as TH
        tint, _tint2 = TH.preset_gradient("sky")
        self.assertEqual(self._index(tint, [1, 2, 3, 4]), 0)

    def test_alpha_difference_breaks_the_match(self):
        from floatisle.ui import theme as TH
        tint, tint2 = TH.preset_gradient("coral")
        odd = list(tint2)
        odd[3] = max(0, odd[3] - 1)
        self.assertEqual(self._index(tint, odd), 0)


class CustomPaletteTests(unittest.TestCase):
    def test_default_is_a_real_gradient(self):
        pal = T.default_custom_palette()
        self.assertIn("tint2", pal)
        self.assertNotEqual(pal["tint"], pal["tint2"])

    def test_light_gradient_gets_dark_text(self):
        pal = T._custom_from({"tint": [255, 220, 200, 220], "tint2": [250, 240, 230, 220]})
        self.assertFalse(pal["dark"])
        self.assertEqual(pal["text"], T._DRAPE_LIGHT["text"])

    def test_dark_gradient_gets_white_text(self):
        pal = T._custom_from({"tint": [10, 14, 24, 240], "tint2": [20, 20, 30, 240]})
        self.assertTrue(pal["dark"])
        self.assertEqual(pal["text"], T._DRAPE_DARK["text"])

    def test_explicit_dark_flag_wins(self):
        pal = T._custom_from({"tint": [255, 255, 255, 255], "dark": True})
        self.assertTrue(pal["dark"])

    def test_user_keys_are_kept(self):
        pal = T._custom_from({"card": [1, 2, 3, 4], "on": "#123456"})
        self.assertEqual(pal["card"], [1, 2, 3, 4])
        self.assertEqual(pal["on"], "#123456")

    def test_user_menu_triple_wins(self):
        pal = T._custom_from({"menu": ["#111", "#222", "#333"]})
        self.assertEqual(pal["menu"], ("#111", "#222", "#333"))

    def test_drape_constants_are_not_mutated(self):
        before = list(T._DRAPE_LIGHT["card"])
        T._custom_from({"tint": [255, 240, 230, 230], "card": [9, 9, 9, 9]})
        self.assertEqual(T._DRAPE_LIGHT["card"], before)

    def test_menu_selection_follows_tint(self):
        pal = T._custom_from({"tint": [18, 44, 92, 226], "tint2": [10, 16, 30, 210]})
        self.assertIn("18,44,92", pal["menu"][2])


class SaveTests(unittest.TestCase):
    def setUp(self):
        self._orig = cfg.get("island.custom_palette")
        for o in (patch.dict(cfg.data, {"island": dict(cfg.data.get("island") or {})}),
                  patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)
        cfg.set("island.custom_palette", {}, save=False)

    def tearDown(self):
        cfg.set("island.custom_palette", self._orig, save=False)

    def test_save_only_stores_what_changed(self):
        T.save_custom_palette({"tint": [1, 2, 3, 4]})
        self.assertEqual(cfg.get("island.custom_palette"),
                         {"tint": [1, 2, 3, 4]})

    def test_save_merges_instead_of_replacing(self):
        T.save_custom_palette({"tint": [1, 2, 3, 4]})
        T.save_custom_palette({"tint2": [5, 6, 7, 8]})
        self.assertEqual(cfg.get("island.custom_palette"),
                         {"tint": [1, 2, 3, 4], "tint2": [5, 6, 7, 8]})

    def test_none_removes_a_key(self):
        T.save_custom_palette({"tint": [1, 2, 3, 4], "tint2": [5, 6, 7, 8]})
        T.save_custom_palette({"tint2": None})
        self.assertEqual(cfg.get("island.custom_palette"), {"tint": [1, 2, 3, 4]})

    def test_reset_clears_everything(self):
        T.save_custom_palette({"tint": [1, 2, 3, 4]})
        T.reset_custom_palette()
        self.assertEqual(cfg.get("island.custom_palette"), {})

    def test_raw_ignores_defaults(self):
        self.assertEqual(T.custom_palette_raw(), {})
        T.save_custom_palette({"tint": [1, 2, 3, 4]})
        self.assertEqual(T.custom_palette_raw(), {"tint": [1, 2, 3, 4]})

    def test_non_dict_config_is_ignored(self):
        cfg.set("island.custom_palette", "oops", save=False)
        self.assertEqual(T.custom_palette_raw(), {})
        self.assertEqual(T.load_custom_palette(), T.default_custom_palette())

    def test_load_uses_saved_gradient(self):
        T.save_custom_palette({"tint": [18, 44, 92, 226], "tint2": [10, 16, 30, 210]})
        pal = T.load_custom_palette()
        self.assertEqual(pal["tint"], [18, 44, 92, 226])
        self.assertEqual(pal["tint2"], [10, 16, 30, 210])
        self.assertTrue(pal["dark"])


class ThemeGradientTests(unittest.TestCase):
    def setUp(self):
        for o in (patch.dict(cfg.data, {"island": dict(cfg.data.get("island") or {})}),
                  patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)
        self._mode = T.theme.mode
        self.addCleanup(T.theme.set_mode, self._mode)

    def test_tint2_equals_tint_for_solid_themes(self):
        T.theme.set_mode("dark")
        self.assertEqual(T.theme.tint2(), T.theme.tint())

    def test_solid_theme_brush_is_not_a_gradient(self):
        from PySide6 import QtCore, QtGui
        T.theme.set_mode("rouge")
        brush = T.theme.tint_brush(QtCore.QRectF(0, 0, 100, 50))
        self.assertNotIsInstance(brush.gradient(), QtGui.QLinearGradient)

    def test_gradient_themes_use_the_same_geometry_as_the_island(self):
        from PySide6 import QtCore, QtGui
        T.theme.set_mode("sky")
        rect = QtCore.QRectF(0, 0, 400, 200)
        grad = T.theme.tint_brush(rect).gradient()
        self.assertIsInstance(grad, QtGui.QLinearGradient)
        self.assertEqual((grad.start().x(), grad.start().y()), (0.0, 0.0))
        self.assertAlmostEqual(grad.finalStop().x(), 400 * 0.25)
        self.assertAlmostEqual(grad.finalStop().y(), 200.0)

    def test_custom_theme_follows_saved_values(self):
        T.save_custom_palette({"tint": [18, 44, 92, 226], "tint2": [10, 16, 30, 210]})
        T.theme.set_mode("custom")
        c = T.theme.tint()
        self.assertEqual((c.red(), c.green(), c.blue(), c.alpha()), (18, 44, 92, 226))
        self.assertTrue(T.theme.dark)


class GlowTests(unittest.TestCase):
    """呼吸灯光带颜色（G6.0 §6.5）：内置色板各带 glow；自定义默认跟渐变起点，
    island.custom_palette 写 "glow" 键可单独覆盖，坏值退白。"""

    def test_every_builtin_palette_has_valid_glow(self):
        for name, pal in T.PALETTES.items():
            g = pal.get("glow")
            self.assertIsInstance(g, tuple, name)
            self.assertEqual(len(g), 3, name)
            for v in g:
                self.assertTrue(0 <= v <= 255, name)

    def test_light_palettes_glow_is_not_white(self):
        # 浅色玻璃上白光不可见——这正是流光被换掉的原因（用户实测）
        for name in ("light", "sky", "aurora", "coral"):
            self.assertNotEqual(tuple(T.PALETTES[name]["glow"]), (255, 255, 255), name)

    def test_glow_reads_rgb_list(self):
        from PySide6 import QtGui
        with patch.object(T.theme, "pal", {"glow": [50, 171, 253]}):
            self.assertEqual(T.theme.glow(), QtGui.QColor(50, 171, 253))

    def test_glow_reads_hex_string(self):
        from PySide6 import QtGui
        with patch.object(T.theme, "pal", {"glow": "#ff8800"}):
            self.assertEqual(T.theme.glow(), QtGui.QColor("#ff8800"))

    def test_glow_garbage_falls_back_to_white(self):
        from PySide6 import QtGui
        for bad in (None, "junk", [1, 2]):
            with patch.object(T.theme, "pal", {"glow": bad}):
                self.assertEqual(T.theme.glow(), QtGui.QColor(255, 255, 255), repr(bad))

    def test_glow_clamps_out_of_range_like_rgba(self):
        # 与 _rgba 同一哲学：越界钳制不丢弃（tests 数 RgbaTests.test_values_clamped）
        from PySide6 import QtGui
        with patch.object(T.theme, "pal", {"glow": [300, -4, 12]}):
            self.assertEqual(T.theme.glow(), QtGui.QColor(255, 0, 12))

    def test_glow_missing_defaults_white(self):
        from PySide6 import QtGui
        with patch.object(T.theme, "pal", {}):
            self.assertEqual(T.theme.glow(), QtGui.QColor(255, 255, 255))

    def test_custom_glow_defaults_to_tint(self):
        pal = T._custom_from({"tint": [18, 44, 92, 226]})
        self.assertEqual(pal["glow"], [18, 44, 92])

    def test_custom_glow_override_wins(self):
        pal = T._custom_from({"tint": [18, 44, 92, 226], "glow": [250, 120, 60]})
        self.assertEqual(pal["glow"], [250, 120, 60])

    def test_set_mode_switches_glow(self):
        self._mode = T.theme.mode
        self.addCleanup(T.theme.set_mode, self._mode)
        T.theme.set_mode("sky")
        self.assertEqual((T.theme.glow().red(), T.theme.glow().green(), T.theme.glow().blue()),
                         (156, 202, 235))
        T.theme.set_mode("rouge")
        self.assertEqual((T.theme.glow().red(), T.theme.glow().green(), T.theme.glow().blue()),
                         (240, 191, 209))

    def test_glow_is_high_key_light_not_accent_raw(self):
        """呼吸灯是「光」不是色块（2026-12-10 调色）：除 dark 保持纯白外，
        内置色板的 glow 必须是高明度（L≥72%）、中低饱和（S≤70%）的白掺色相——
        旧值直接搬 accent 原色，在 tint 玻璃上像颜料，呼吸起伏时更明显。"""
        from PySide6 import QtGui
        for name, pal in T.PALETTES.items():
            if name == "dark":
                self.assertEqual(tuple(pal["glow"]), (255, 255, 255))
                continue
            c = QtGui.QColor(*pal["glow"])
            h, s, v, _ = c.getHslF()
            self.assertGreaterEqual(v, 0.72, f"{name}: 明度 {v:.2f} 太低，会变回颜料色块")
            self.assertLessEqual(s, 0.70, f"{name}: 饱和度 {s:.2f} 太高，会变回颜料色块")
            self.assertGreater(s, 0.10, f"{name}: 饱和度 {s:.2f} 太低，色相身份没了")


if __name__ == "__main__":
    unittest.main()
