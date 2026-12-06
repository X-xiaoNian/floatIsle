# -*- coding: utf-8 -*-
"""可吞噬：外部拖放（OLE）的落点判定、表情与 payload 解析。

这里的重点是几条「拖进来会没反应 / 显示禁止」的回归线：
- 从窗口透明区（900×680 的大部分）进入时必须 accept，否则 OLE 判死整次拖拽；
- 只有落在胶囊本体（含 10px 余量）上才算吞；
- 拖到本体上要切「吞噬」表情，拖走要收回；
- 网页文字 / 图片 / 文件 / 网址都要能认出来。
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from floatisle.core.config import cfg  # noqa: E402
from floatisle.ui.absorb import (clean_text, is_image_url, payload_for_text,  # noqa: E402
                                 payload_for_url, payload_from_mime)
from floatisle.ui.compact import H_RES, RES_W_MAX, RES_W_MIN, CompactView  # noqa: E402
from floatisle.ui.island import Island  # noqa: E402
from floatisle.ui.pages.base import Page  # noqa: E402


class _FakeLiving(QtCore.QObject):
    """Island 只读这些方法，返回「什么都不做」的基线。"""

    effects_changed = QtCore.Signal()

    enabled = True
    absorb = True
    satellites = True
    morph = True
    visual = False
    debug = False
    max_satellites = 3

    def __init__(self):
        super().__init__()
        self._absorbing = False

    def absorbing(self):
        return self._absorbing

    def start_absorb(self, duration=0.28, on_done=None):
        self._absorbing = True
        self._on_done = on_done
        return True

    def finish_absorb(self, ok=True):
        self._absorbing = False

    def bump(self):
        pass

    def moving(self):
        return False

    def wants_strip(self):
        return False

    def size_mul(self):
        return 1.0, 1.0

    def step(self, dt):
        pass

    def wave(self, r):
        return lambda px, py, nx, ny: 0.0

    def alpha_mul(self):
        return 1.0

    def tint_layer(self):
        return None

    def absorb_progress(self):
        return 0.0

    def enter_satellite(self, *a, **k):
        pass

    def leave_satellite(self, *a, **k):
        pass


class _FakeAbsorb:
    """只记调用，不跑真活。"""

    def __init__(self):
        self.payloads = []
        self.peek_n = 0
        self.clear_n = 0

    def enabled(self):
        return True

    def peek(self):
        self.peek_n += 1

    def clear_peek(self):
        self.clear_n += 1

    def absorb(self, payload):
        self.payloads.append(payload)
        return True


def _mime(text=None, urls=None, html=None, image=None) -> QtCore.QMimeData:
    m = QtCore.QMimeData()
    if text is not None:
        m.setText(text)
    if html is not None:
        m.setHtml(html)
    if urls:
        m.setUrls([QtCore.QUrl(u) for u in urls])
    if image is not None:
        m.setImageData(image)
    return m


class PayloadTests(unittest.TestCase):
    """纯函数：不建窗口，跑得飞快。"""

    def test_clean_text_strips_html_and_entities(self):
        self.assertEqual(clean_text("<b>foo</b><br>bar &amp; baz"), "foo bar & baz")
        self.assertEqual(clean_text("  多   个\n空 白 "), "多 个 空 白")
        self.assertEqual(clean_text(""), "")

    def test_text_payload_rejects_blank(self):
        self.assertIsNone(payload_for_text("   \n "))
        self.assertEqual(payload_for_text("<p>hi</p>"), {"kind": "text", "text": "hi"})

    def test_image_url_by_extension(self):
        self.assertTrue(is_image_url("https://a.test/x.PNG?w=1"))
        self.assertFalse(is_image_url("https://a.test/x.png.txt"))
        self.assertFalse(is_image_url("https://a.test/page"))
        self.assertEqual(payload_for_url("https://a.test/p.png"),
                         {"kind": "image_url", "url": "https://a.test/p.png"})
        self.assertEqual(payload_for_url("https://a.test/page"),
                         {"kind": "url", "url": "https://a.test/page"})
        # 图床地址没有后缀，但来源明确是 <img>：按图片算
        self.assertEqual(payload_for_url("https://a.test/photo?id=1", force_image=True),
                         {"kind": "image_url", "url": "https://a.test/photo?id=1"})

    def test_mime_plain_text(self):
        plug = payload_from_mime(_mime(text="网页上选中的一段话"))
        self.assertEqual(plug, {"kind": "text", "text": "网页上选中的一段话"})

    def test_mime_html_text(self):
        plug = payload_from_mime(_mime(html="<span>第一行</span><br>第二行"))
        self.assertEqual(plug["kind"], "text")
        self.assertIn("第一行", plug["text"])
        self.assertIn("第二行", plug["text"])

    def test_mime_local_file(self):
        plug = payload_from_mime(_mime(urls=["file:///C:/Windows/notepad.exe"]))
        self.assertEqual(plug["kind"], "path")
        self.assertTrue(plug["path"].lower().endswith("notepad.exe"))

    def test_mime_multiple_local_files(self):
        plug = payload_from_mime(_mime(urls=["file:///C:/Windows/notepad.exe",
                                             "file:///C:/Windows/explorer.exe"]))
        self.assertEqual(plug["kind"], "paths")
        self.assertEqual(len(plug["paths"]), 2)

    def test_mime_remote_image_url(self):
        plug = payload_from_mime(_mime(urls=["https://a.test/pic.jpg"]))
        self.assertEqual(plug["kind"], "image_url")

    def test_mime_remote_page_url(self):
        plug = payload_from_mime(_mime(urls=["https://a.test/article"]))
        self.assertEqual(plug["kind"], "url")

    def test_mime_html_only_image(self):
        plug = payload_from_mime(_mime(html='<img src="https://a.test/photo?id=7">'))
        self.assertEqual(plug["kind"], "image_url")
        self.assertEqual(plug["url"], "https://a.test/photo?id=7")

    def test_mime_real_image_data(self):
        img = QtGui.QImage(20, 10, QtGui.QImage.Format.Format_ARGB32)
        img.fill(QtGui.QColor("white"))
        plug = payload_from_mime(_mime(image=img))
        self.assertEqual(plug["kind"], "image")
        self.assertIsInstance(plug["image"], QtGui.QImage)

    def test_mime_unknown_is_none(self):
        self.assertIsNone(payload_from_mime(QtCore.QMimeData()))


class DropRoutingTests(unittest.TestCase):
    """岛的拖放事件：enter 必收、落点按胶囊算、表情跟着起落。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def make_island(self):
        page = Page()
        page.key = page.title = "home"
        self.living = _FakeLiving()
        island = Island([page], living=self.living)
        self.addCleanup(island.deleteLater)
        self.addCleanup(island.timer.stop)
        self.addCleanup(island.poll.stop)
        self.addCleanup(island.backdrop.stop)   # 抓屏线程是 daemon，不停会在解释器收尾时炸
        island.show()
        self.app.processEvents()
        island._update_geometry(force=True)
        self.app.processEvents()
        self.absorb = _FakeAbsorb()
        island.absorb = self.absorb
        return island

    def send(self, island, kind, gp, mime):
        local = island.mapFromGlobal(gp)
        if kind == "enter":
            ev = QtGui.QDragEnterEvent(local, QtCore.Qt.DropAction.CopyAction, mime,
                                       QtCore.Qt.MouseButton.LeftButton,
                                       QtCore.Qt.KeyboardModifier.NoModifier)
        elif kind == "move":
            ev = QtGui.QDragMoveEvent(local, QtCore.Qt.DropAction.CopyAction, mime,
                                      QtCore.Qt.MouseButton.LeftButton,
                                      QtCore.Qt.KeyboardModifier.NoModifier)
        elif kind == "leave":
            ev = QtGui.QDragLeaveEvent()
        else:
            ev = QtGui.QDropEvent(QtCore.QPointF(local), QtCore.Qt.DropAction.CopyAction,
                                  mime, QtCore.Qt.MouseButton.LeftButton,
                                  QtCore.Qt.KeyboardModifier.NoModifier)
        ev.setAccepted(False)
        QtWidgets.QApplication.sendEvent(island.windowHandle(), ev)
        return ev.isAccepted()

    def center(self, island) -> QtCore.QPoint:
        return island.body.center().toPoint() + island._win_origin

    def test_window_accepts_drops(self):
        """没这一行，Windows 连 DragEnter 都不发，光标直接禁止。"""
        self.assertTrue(self.make_island().acceptDrops())

    def test_enter_over_transparent_area_is_accepted(self):
        """从 900×680 的透明区进入也要 accept：否则 OLE 判死，移到胶囊上也不恢复。"""
        island = self.make_island()
        far = self.center(island) + QtCore.QPoint(0, 260)
        mime = _mime(text="hello")
        self.assertTrue(self.send(island, "enter", far, mime))
        self.assertFalse(island._dropping)          # 还没到胶囊上：不算落点
        self.assertEqual(self.absorb.peek_n, 0)

    def test_enter_with_nothing_usable_is_rejected(self):
        island = self.make_island()
        self.assertFalse(self.send(island, "enter", self.center(island), QtCore.QMimeData()))

    def test_move_onto_body_triggers_eat_face(self):
        island = self.make_island()
        mime = _mime(text="hello")
        self.send(island, "enter", self.center(island) + QtCore.QPoint(0, 260), mime)
        self.assertTrue(self.send(island, "move", self.center(island), mime))
        self.assertTrue(island._dropping)
        self.assertGreaterEqual(self.absorb.peek_n, 1)

    def test_move_outside_body_does_not_trigger_eat_face(self):
        island = self.make_island()
        mime = _mime(text="hello")
        self.send(island, "enter", self.center(island) + QtCore.QPoint(0, 260), mime)
        self.assertFalse(self.send(island, "move", self.center(island) + QtCore.QPoint(0, 260),
                                   mime))
        self.assertFalse(island._dropping)
        self.assertEqual(self.absorb.peek_n, 0)

    def test_drop_on_body_absorbs(self):
        island = self.make_island()
        mime = _mime(text="hello")
        self.send(island, "enter", self.center(island), mime)
        self.assertTrue(self.send(island, "drop", self.center(island), mime))
        self.assertEqual([p["kind"] for p in self.absorb.payloads], ["text"])

    def test_drop_outside_body_is_ignored(self):
        island = self.make_island()
        mime = _mime(text="hello")
        far = self.center(island) + QtCore.QPoint(0, 260)
        self.send(island, "enter", far, mime)
        self.assertFalse(self.send(island, "drop", far, mime))
        self.assertEqual(self.absorb.payloads, [])

    def test_leave_clears_eat_face(self):
        island = self.make_island()
        mime = _mime(text="hello")
        self.send(island, "enter", self.center(island), mime)
        self.send(island, "leave", self.center(island) + QtCore.QPoint(0, 260), mime)
        self.assertFalse(island._dropping)
        self.assertEqual(self.absorb.clear_n, 1)

    def test_drop_zone_has_slack_around_body(self):
        """贴着胶囊边松手也算吞，不用像素级对准。"""
        island = self.make_island()
        mime = _mime(text="hello")
        self.send(island, "enter", self.center(island), mime)   # 先定下命中区
        edge = self.center(island) + QtCore.QPoint(0, int(island.body.height() / 2) + 6)
        self.assertTrue(island.accepts_drop(edge))
        self.assertFalse(island.accepts_drop(edge + QtCore.QPoint(0, 40)))

    def test_accepts_drop_off_when_absorb_disabled(self):
        island = self.make_island()
        island.absorb = None
        self.assertFalse(island.accepts_drop(self.center(island)))


class ResultStripTests(unittest.TestCase):
    """吞下东西之后的结果条：就地摊在胶囊上，右侧一排工具键。

    覆盖的是「不再吐小卫星」那条改动：结果要有自己的 mode、高度、能宽到放下文字，
    以及工具键的命中区（复制 / 打开 / 关闭）跟结果类型对应。
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def paint(self, cv, width, height):
        img = QtGui.QImage(int(width), int(height), QtGui.QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QtGui.QColor(0, 0, 0, 255))
        p = QtGui.QPainter(img)
        try:
            cv.paint(p, QtCore.QRectF(0, 0, width, height), 1.0, 0.0)
        finally:
            p.end()
        return cv.res_rects

    def test_result_mode_and_height(self):
        cv = CompactView()
        cv.show_result({"title": "翻译", "value": "你好世界", "sub": "Hello world"})
        self.assertEqual(cv.mode(), "result")
        w, h = cv.size_hint()
        self.assertEqual(h, H_RES)
        self.assertGreaterEqual(w, RES_W_MIN)
        self.assertLessEqual(w, RES_W_MAX)

    def test_text_result_has_copy_and_close_only(self):
        cv = CompactView()
        cv.show_result({"title": "翻译", "value": "你好世界", "sub": "Hello world"})
        rects = self.paint(cv, *cv.size_hint())
        self.assertEqual(sorted(rects), ["close", "copy"])   # 翻译没有「打开」的意义
        self.assertEqual(cv.result_text(), "你好世界")

    def test_file_result_gets_open_key(self):
        cv = CompactView()
        cv.show_result({"title": "已加入主页", "value": "报告", "sub": "启动器",
                        "open": "D:/tmp/报告.docx"})
        rects = self.paint(cv, *cv.size_hint())
        self.assertEqual(sorted(rects), ["close", "copy", "open"])
        self.assertEqual(cv.result_open_target(), "D:/tmp/报告.docx")

    def test_keys_sit_right_of_text_and_do_not_overlap(self):
        cv = CompactView()
        cv.show_result({"title": "已加入主页", "value": "github.com", "sub": "网址",
                        "open": "https://github.com"})
        rects = self.paint(cv, *cv.size_hint())
        self.assertGreater(rects["open"].left(), rects["copy"].right())
        self.assertGreater(rects["close"].left(), rects["open"].right())
        self.assertLessEqual(rects["close"].right(), cv.size_hint()[0])

    def test_hit_button_by_rect_center(self):
        cv = CompactView()
        cv.show_result({"title": "翻译", "value": "你好世界", "sub": "Hello world"})
        rects = self.paint(cv, *cv.size_hint())
        self.assertEqual(cv.hit_result_button(rects["copy"].center()), "copy")
        self.assertEqual(cv.hit_result_button(rects["close"].center()), "close")
        self.assertEqual(cv.hit_result_button(QtCore.QPointF(2, 2)), "")

    def test_clear_result_returns_to_previous_view(self):
        cv = CompactView()
        cv.show_result({"title": "翻译", "value": "你好世界"})
        self.assertEqual(cv.mode(), "result")
        cv.clear_result()
        self.assertNotEqual(cv.mode(), "result")
        self.assertEqual(cv.res_rects, {})

    def test_longer_text_widens_card_but_clamps(self):
        cv = CompactView()
        cv.show_result({"title": "翻译", "value": "短"})
        narrow = cv.size_hint()[0]
        cv.show_result({"title": "翻译", "value": "长" * 300})
        wide = cv.size_hint()[0]
        self.assertGreater(wide, narrow)
        self.assertLessEqual(wide, RES_W_MAX)


if __name__ == "__main__":
    unittest.main()
