import os
import unittest

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from floatisle.snip import longshot as ls  # noqa: E402


def page(h: int, w: int, seed: int = 7) -> np.ndarray:
    """一段「内容」：随机噪声是最坏情况，任何错位都会被匹配抓到。"""
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, (h, w), dtype=np.uint8)


def view(content: np.ndarray, y: int, vh: int, top: int = 0, bot: int = 0) -> np.ndarray:
    """模拟可视区：可选固定顶栏 / 固定底栏（都是不跟着滚的区域）。"""
    h, w = content.shape
    out = np.zeros((vh, w), dtype=np.uint8)
    body = vh - top - bot
    out[top:top + body] = content[y:y + body]
    out[:top] = 9
    out[vh - bot:] = 200 if bot else out[vh - bot:]
    if h - y < body:                       # 到底了就重复最后一行，模拟滚不动
        out[top + (h - y):top + body] = content[-1]
    return out


class ShiftTests(unittest.TestCase):
    def setUp(self):
        self.vh = 300
        self.c = page(1200, 240)

    def test_exact_offsets(self):
        prev = view(self.c, 0, self.vh)
        for step in (1, 17, 100, 150):
            cur = view(self.c, step, self.vh)
            self.assertEqual(ls._shift(prev, cur), step, f"step {step}")

    def test_jump_larger_than_viewport_is_refused(self):
        """一步滚过一屏就没法接了，宁可报 None 也不能瞎拼。"""
        prev = view(self.c, 0, self.vh)
        cur = view(self.c, 280, self.vh)
        self.assertIsNone(ls._shift(prev, cur))

    def test_same_position_is_zero(self):
        prev = view(self.c, 120, self.vh)
        self.assertEqual(ls._shift(prev, prev.copy()), 0)

    def test_unrelated_frames_do_not_stitch(self):
        a = view(self.c, 0, self.vh)
        b = page(self.vh, 240, seed=99)
        self.assertIsNone(ls._shift(a, b))

    def test_sticky_top_and_bottom_do_not_skew(self):
        prev = view(self.c, 0, self.vh, top=40, bot=50)
        for step in (37, 120):
            cur = view(self.c, step, self.vh, top=40, bot=50)
            self.assertEqual(ls._shift(prev, cur), step, f"step {step} with sticky bars")


class FrozenBottomTests(unittest.TestCase):
    def setUp(self):
        self.vh = 300
        self.c = page(1200, 240)

    def test_detects_uniform_bottom_strip(self):
        prev = view(self.c, 0, self.vh, bot=40)
        cur = view(self.c, 90, self.vh, bot=40)
        self.assertEqual(ls._frozen_bottom(prev, cur, int(self.vh * ls.FROZEN_LIMIT)), 40)

    def test_no_strip_reports_zero(self):
        prev = view(self.c, 0, self.vh)
        cur = view(self.c, 90, self.vh)
        self.assertEqual(ls._frozen_bottom(prev, cur, int(self.vh * ls.FROZEN_LIMIT)), 0)

    def test_short_strip_is_ignored(self):
        prev = view(self.c, 0, self.vh, bot=4)
        cur = view(self.c, 90, self.vh, bot=4)
        self.assertEqual(ls._frozen_bottom(prev, cur, int(self.vh * ls.FROZEN_LIMIT)), 0)


class ToolbarOrderTests(unittest.TestCase):
    """确认键必须在最右（关闭之后），且旧的「复制」按钮不再出现。"""

    def test_actions_order(self):
        names = [n for n, _ in ls_toolbar_actions()]
        self.assertEqual(names[-1], "confirm")
        self.assertEqual(names[-2], "close")
        self.assertNotIn("copy", names)
        self.assertIn("longshot", names)

    def test_every_action_has_hint(self):
        from floatisle.snip.overlay import Toolbar
        for name, _ in Toolbar.ACTIONS:
            self.assertIn(name, Toolbar.HINTS, f"{name} 缺 HINTS")


def ls_toolbar_actions():
    from floatisle.snip.overlay import Toolbar
    return Toolbar.ACTIONS


if __name__ == "__main__":
    unittest.main()
