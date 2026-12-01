import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtGui, QtWidgets  # noqa: E402

from floatisle.snip import overlay, service  # noqa: E402


class ClipImageTests(unittest.TestCase):
    """剪贴板内容 → 可贴到屏幕上的图。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_text_becomes_card(self):
        img = service.clip_image({"kind": "text", "text": "浮屿 FloatIsle 剪贴板钉屏"})
        self.assertIsNotNone(img)
        self.assertEqual(img.width(), 520)
        self.assertGreater(img.height(), 40)

    def test_long_text_is_capped(self):
        img = service.clip_image({"kind": "text", "text": "长文本 " * 400}, width=300, max_lines=6)
        self.assertIsNotNone(img)
        self.assertEqual(img.width(), 300)
        self.assertLessEqual(img.height(), 18 * 2 + 30 * 6)

    def test_empty_item_has_no_image(self):
        self.assertIsNone(service.clip_image({"kind": "text", "text": "   "}))
        self.assertIsNone(service.clip_image({}))

    def test_image_file_is_used_as_is(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "shot.png")
            src = QtGui.QImage(64, 48, QtGui.QImage.Format.Format_RGB32)
            src.fill(QtGui.QColor(10, 120, 200))
            self.assertTrue(src.save(path))
            img = service.clip_image({"kind": "image", "image_path": path})
            self.assertIsNotNone(img)
            self.assertEqual((img.width(), img.height()), (64, 48))


class PinClipTests(unittest.TestCase):
    """pin_clip：算出落点后交给 add_pin，不真的建窗口。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def make(self):
        svc = service.SnipService(object())
        calls = []
        svc.add_pin = lambda img, geo, dpr: calls.append((img, geo, dpr))
        return svc, calls

    def test_pins_image_at_cursor(self):
        svc, calls = self.make()
        with patch.object(service.QtGui.QGuiApplication, "primaryScreen", return_value=None), \
                patch.object(service.QtGui.QGuiApplication, "screenAt", return_value=None):
            self.assertTrue(svc.pin_clip({"kind": "text", "text": "钉一下"}))
        self.assertEqual(len(calls), 1)
        img, geo, dpr = calls[0]
        self.assertEqual(img.width(), 520)
        self.assertGreater(geo.width(), 0)
        self.assertGreater(geo.height(), 0)
        self.assertGreater(dpr, 0)

    def test_nothing_to_pin(self):
        svc, calls = self.make()
        self.assertFalse(svc.pin_clip({"kind": "text", "text": ""}))
        self.assertEqual(calls, [])


class ToolbarStyleTests(unittest.TestCase):
    """工具条固定浅色：深色底在浅色网页截图上太扎眼。"""

    def test_toolbar_is_light(self):
        bg = overlay.TOOLBAR_BG
        self.assertGreater(bg.red() + bg.green() + bg.blue(), 3 * 200,
                           "工具条底色必须是浅色")
        self.assertLess(bg.alpha(), 256)

    def test_ink_is_dark(self):
        ink = overlay.TOOLBAR_INK
        self.assertLess(ink.red() + ink.green() + ink.blue(), 3 * 80,
                        "浅色底上必须用深色图标")


if __name__ == "__main__":
    unittest.main()
