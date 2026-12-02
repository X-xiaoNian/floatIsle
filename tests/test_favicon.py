import os
import tempfile
import unittest

from PySide6 import QtGui, QtWidgets

from floatisle.services import favicon
from floatisle.ui import icons
from floatisle.ui.pages import home
from floatisle.ui.theme import theme


SAMPLE_HTML = """
<html><head>
<link rel="mask-icon" href="/safari.svg" color="#000">
<link rel="icon" href="/favicon.ico">
<link rel="apple-touch-icon" sizes="180x180" href="/apple.png">
<link rel="shortcut icon" sizes="32x32" href="tiny.png">
<link rel="stylesheet" href="/main.css">
</head></html>
"""


class FaviconUrlTests(unittest.TestCase):
    def test_is_web(self):
        self.assertTrue(favicon.is_web("https://github.com"))
        self.assertTrue(favicon.is_web("HTTP://example.com/a"))
        self.assertFalse(favicon.is_web("C:/Windows/explorer.exe"))
        self.assertFalse(favicon.is_web(""))
        self.assertFalse(favicon.is_web("github.com"))

    def test_site_of(self):
        self.assertEqual(favicon.site_of("https://github.com/X-xiaoNian/floatIsle"),
                         "https://github.com")
        self.assertEqual(favicon.site_of("github.com"), "https://github.com")
        self.assertEqual(favicon.site_of("http://127.0.0.1:8080/a/b"), "http://127.0.0.1:8080")
        self.assertEqual(favicon.site_of("https://a.com:8443"), "https://a.com:8443")
        self.assertEqual(favicon.site_of(""), "")
        self.assertEqual(favicon.site_of("https://"), "")


class FaviconSniffTests(unittest.TestCase):
    def test_sniff(self):
        self.assertEqual(favicon._sniff(b"\x89PNG\r\n\x1a\n" + b"\0" * 8), "png")
        self.assertEqual(favicon._sniff(b"\x00\x00\x01\x00\x01\x00" + b"\0" * 8), "ico")
        self.assertEqual(favicon._sniff(b"\xff\xd8\xff\xe0" + b"\0" * 8), "jpg")
        self.assertEqual(favicon._sniff(b"GIF89a" + b"\0" * 8), "gif")
        self.assertEqual(favicon._sniff(b"RIFF\x10\0\0\0WEBPVP8 " + b"\0" * 4), "webp")
        self.assertEqual(favicon._sniff(b"<svg xmlns='http://www.w3.org/2000/svg'/>"), "svg")
        self.assertEqual(favicon._sniff(b""), "")
        self.assertEqual(favicon._sniff(b"hello world!!!"), "")

    def test_placeholder(self):
        # favicon.im 对查不到的域名回 257 字节的灰色圆圈占位图，不能当成真图标
        placeholder = (b"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'>"
                       b"<circle cx='50' cy='50' r='40' fill='#808080'/>"
                       b"<text x='50' y='50' text-anchor='middle'>f</text></svg>")
        self.assertLessEqual(len(placeholder), 600)
        self.assertTrue(favicon._is_placeholder(placeholder))
        real = b"\x00\x00\x01\x00" + b"\xff" * 5000
        self.assertFalse(favicon._is_placeholder(real))


class FaviconLinkTests(unittest.TestCase):
    def test_icon_links(self):
        links = favicon._icon_links(SAMPLE_HTML, "https://a.com/dir/")
        self.assertEqual(links[0], "https://a.com/apple.png")       # apple-touch-icon 优先
        self.assertIn("https://a.com/dir/tiny.png", links)          # 相对路径按页面地址补全
        self.assertIn("https://a.com/favicon.ico", links)
        self.assertNotIn("https://a.com/safari.svg", links)         # mask-icon 是遮罩图，不能当图标
        self.assertEqual(len(links), 3)

    def test_icon_links_empty(self):
        self.assertEqual(favicon._icon_links("", "https://a.com/"), [])
        self.assertEqual(favicon._icon_links("<html></html>", "https://a.com/"), [])


class IconPixmapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def make(self, color) -> QtGui.QPixmap:
        pm = QtGui.QPixmap(32, 32)
        pm.fill(color)
        return pm

    def test_is_dark(self):
        self.assertTrue(icons.is_dark(self.make(QtGui.QColor(12, 12, 12, 255))))
        self.assertFalse(icons.is_dark(self.make(QtGui.QColor(240, 240, 240, 255))))
        self.assertFalse(icons.is_dark(self.make(QtGui.QColor(0, 0, 0, 0))))   # 全透明不算深
        self.assertFalse(icons.is_dark(None))

    def test_load_image_and_any_pixmap(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "logo.png")
            pm = QtGui.QPixmap(64, 64)
            pm.fill(QtGui.QColor(200, 40, 40, 255))
            self.assertTrue(pm.save(path))
            got = icons.load_image(path, 28)
            self.assertIsNotNone(got)
            self.assertEqual(got.devicePixelRatio(), 2.0)
            self.assertIsNotNone(icons.any_pixmap(path, 28))
            self.assertIsNone(icons.load_image(os.path.join(d, "missing.png"), 28))
            self.assertIsNone(icons.any_pixmap(os.path.join(d, "missing.png"), 28))

    def test_program_icon(self):
        self.assertIsNotNone(icons.any_pixmap(os.environ.get("SystemRoot", "C:/Windows"), 28))
        self.assertIsNone(icons.any_pixmap("", 28))


class DialogQssTests(unittest.TestCase):
    """对话框底色必须是「按主题算出来的实心色」，不能掉进兜底的纯黑。

    曾经把 `theme.card(0.55)` 这个 QColor 直接喂给只认字符串的解析函数，
    `QColor(str(QColor))` 得到非法串 → 一路兜底成 (0,0,0)，浅色主题下输入框
    就变成三根黑条。这里按四种色板各渲染一次，专盯它们的底色。
    """

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def tearDown(self):
        theme.set_mode(self._was)

    def setUp(self):
        self._was = theme.mode

    def test_solid_accepts_qcolor(self):
        c = home._solid(QtGui.QColor(255, 255, 255, 26))
        self.assertEqual(c.getRgb(), (255, 255, 255, 255))   # 去 alpha，但颜色不能丢
        self.assertEqual(home._solid("rgba(10, 20, 30, 40)").getRgb(), (10, 20, 30, 255))
        self.assertEqual(home._solid("rgb(1,2,3)").getRgb(), (1, 2, 3, 255))

    def test_blend_never_keeps_alpha(self):
        out = home._blend(QtGui.QColor(255, 255, 255, 40), QtGui.QColor(30, 30, 34, 255))
        self.assertEqual(out.alpha(), 255)
        self.assertGreater(out.red(), 30)                    # 白 15% 压在深底上应该变亮

    def test_field_is_not_black(self):
        for mode in ("dark", "light", "rouge", "sky"):
            with self.subTest(mode=mode):
                theme.set_mode(mode)
                css = home.dialog_qss()
                self.assertIn("QLineEdit", css)
                self.assertNotIn("rgba(0,0,0,255)", css)
                # 输入框底色得跟窗口底色拉得开：深色主题靠提亮，浅色主题靠纯白。
                # 浅色色板底是 248，纯白 255 只差 6 级——这是有意的（macOS 也这么画），
                # 所以门槛取 6；真正要挡的是「算成纯黑」那种错。
                base = home._solid(theme.menu_qss()[0])
                field = home._solid(css.split("QLineEdit,QComboBox,QAbstractSpinBox{background:")[1]
                                    .split(";")[0])
                gap = field.lightness() - base.lightness()
                self.assertGreaterEqual(gap, 6, f"{mode}: base={base.getRgb()} field={field.getRgb()}")


if __name__ == "__main__":
    unittest.main()
