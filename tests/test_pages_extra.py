# -*- coding: utf-8 -*-
"""新增/改造页面的回归：剪贴板搜索、翻译历史、消息筛选、截图画廊、性能页接线。

这些页面都靠 ctx 上的服务，替身写在本文件里（不给生产代码加钩子）。
"""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.core.config import cfg


class FakeClipboard(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, items=None):
        super().__init__()
        self._items = list(items or [])
        self.pinned = {}

    def items(self):
        return list(self._items)

    def pin(self, iid, on=True):
        self.pinned[iid] = on

    def remove(self, iid):
        self._items = [i for i in self._items if i["id"] != iid]

    def clear(self):
        self._items = []

    def copy(self, iid):
        return True


class FakeTranslate(QtCore.QObject):
    delta = QtCore.Signal(int, str)
    finished = QtCore.Signal(int, str)
    failed = QtCore.Signal(int, str)

    def __init__(self, history=None):
        super().__init__()
        self.history = list(history or [])
        self.cleared = 0

    def clear_history(self):
        self.cleared += 1
        self.history = []


class FakeNotify(QtCore.QObject):
    notified = QtCore.Signal(dict)
    counts_changed = QtCore.Signal(dict)

    def __init__(self, history=None):
        super().__init__()
        self.counts = {}
        self.history = list(history or [])
        self.opened = []

    def open(self, kind, row=None):
        self.opened.append(kind)

    def clear(self, kind):
        self.counts.pop(kind, None)


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}, snip={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    # ---------------- 剪贴板 ----------------
    def test_clipboard_search_filters_text_items_only(self):
        from floatisle.ui.pages.tools import ClipboardPage

        clip = FakeClipboard([
            {"id": 1, "kind": "text", "text": "hello world", "pinned": True},
            {"id": 2, "kind": "text", "text": "第二条 中文", "pinned": False},
            {"id": 3, "kind": "image", "text": "", "image_path": "x.png"},
        ])
        ctx = SimpleNamespace(clipboard=clip, actions=SimpleNamespace(snip=lambda: None))
        page = ClipboardPage(ctx)
        self.addCleanup(page.deleteLater)

        page.refresh()
        self.assertEqual(page.list.count(), 3)
        self.assertIn("3", page.count.text())

        page.search.setText("hello")
        page.refresh()
        self.assertEqual(page.list.count(), 1)       # 只有一条文本命中
        self.assertIn("1 / 3", page.count.text())

        # 图片条目没有正文，搜索时不该被当成命中（只剩那句「没有匹配的条目」占位）
        page.search.setText("png")
        page.refresh()
        self.assertTrue(page.count.text().startswith("0 / 3"))
        self.assertIsNone(page.list.itemAt(0).widget().path if hasattr(page.list.itemAt(0).widget(), "path") else None)

        page.search.setText("")
        page.refresh()
        self.assertEqual(page.list.count(), 3)

    def test_clipboard_empty_hides_search_and_shrinks(self):
        from floatisle.ui.pages.tools import ClipboardPage

        ctx = SimpleNamespace(clipboard=FakeClipboard(), actions=SimpleNamespace(snip=lambda: None))
        page = ClipboardPage(ctx)
        self.addCleanup(page.deleteLater)
        page.refresh()
        self.assertFalse(page.search.isVisibleTo(page))
        self.assertEqual(page.height, 150)

    # ---------------- 翻译历史 ----------------
    def test_translation_history_filters_and_clears(self):
        from floatisle.ui.pages.tools import TranslationHistoryView

        trans = FakeTranslate([
            {"src": "おはよう", "dst": "早上好", "time": 2},
            {"src": "ありがとう", "dst": "谢谢", "time": 1},
        ])
        ctx = SimpleNamespace(translate=trans)
        view = TranslationHistoryView(ctx, lambda rec: None)
        self.addCleanup(view.deleteLater)

        view.refresh()
        self.assertIn("2", view.count.text())

        view.search.setText("ありがとう")       # 命中源文
        view.refresh()
        self.assertIn("1 / 2", view.count.text())

        view.search.setText("早上好")           # 命中译文
        view.refresh()
        self.assertIn("1 / 2", view.count.text())

        view._clear()
        self.assertEqual(trans.cleared, 1)
        self.assertIn("0", view.count.text())

    def test_history_row_click_restores_without_new_request(self):
        from floatisle.ui.pages.tools import TranslatePage

        # TranslatePage 构造需要一整套服务，这里只验证回填逻辑本身
        page = TranslatePage.__new__(TranslatePage)
        QtWidgets.QWidget.__init__(page)
        self.addCleanup(page.deleteLater)
        page.input = QtWidgets.QPlainTextEdit()
        page.out = QtWidgets.QLabel()
        page.state = QtWidgets.QLabel()
        page.mode = SimpleNamespace(set_index=lambda i: setattr(page, "_mode_i", i))
        page.modes = QtWidgets.QStackedWidget()
        page.modes.addWidget(QtWidgets.QWidget())
        page.req = 7
        page._buf = ""

        TranslatePage._restore_history(page, {"src": "こんにちは", "dst": "你好"})
        self.assertEqual(page.input.toPlainText(), "こんにちは")
        self.assertEqual(page.out.text(), "你好")
        self.assertEqual(page.req, -1)          # 置为无效请求号，迟到的流式分片不会覆盖
        self.assertEqual(page._buf, "你好")
        self.assertEqual(page._mode_i, 0)       # 切回「文本」页

    # ---------------- 消息筛选 ----------------
    def test_messages_filter_by_kind_and_text(self):
        from floatisle.ui.pages.home import MessagesPage

        notify = FakeNotify([
            {"kind": "qq", "name": "QQ", "body": "在吗", "time": 3},
            {"kind": "mail", "name": "邮件", "body": "发票", "subject": "发票", "time": 2},
            {"kind": "feishu", "name": "飞书", "body": "周会", "chat_name": "研发", "time": 1},
        ])
        ctx = SimpleNamespace(notify=notify)
        page = MessagesPage(ctx)
        self.addCleanup(page.deleteLater)

        page.refresh()
        self.assertEqual(len(page.hist.rows), 3)

        page.filter.set_index(2, emit=True)     # 微信
        self.assertEqual(len(page.hist.rows), 0)
        page.filter.set_index(3, emit=True)     # 邮件
        self.assertEqual([r["kind"] for r in page.hist.rows], ["mail"])

        page.filter.set_index(0, emit=True)     # 回到全部
        self.assertEqual(len(page.hist.rows), 3)
        page.search.setText("研发")             # 命中会话名
        self.assertEqual(len(page.hist.rows), 1)
        page.search.setText("发票")             # 命中标题
        self.assertEqual([r["kind"] for r in page.hist.rows], ["mail"])

    # ---------------- 截图画廊（剪贴板页的第二个分类） ----------------
    def test_shot_gallery_lists_pngs_newest_first(self):
        from floatisle.ui.pages.shots import ShotGallery

        tmp = Path(tempfile.mkdtemp(prefix="floatisle-shots-"))
        for i, name in enumerate(("截图_20260101_000000.png", "截图_20260102_000000.png")):
            img = QtGui.QImage(40, 30, QtGui.QImage.Format.Format_RGB32)
            img.fill(QtGui.QColor("#4f8cff" if i else "#30d158"))
            img.save(str(tmp / name), "PNG")
        (tmp / "note.txt").write_text("x", encoding="utf-8")

        ctx = SimpleNamespace(snip=SimpleNamespace(save_dir=lambda: tmp))
        gallery = ShotGallery(ctx)
        self.addCleanup(gallery.deleteLater)
        gallery.resize(640, 380)
        gallery.refresh()

        self.assertEqual(gallery.grid.count(), 2)          # 只认 .png
        self.assertEqual(gallery.total(), 2)
        self.assertIn("2", gallery.label())
        names = [gallery.grid.itemAt(i).widget().path.name for i in range(gallery.grid.count())]
        self.assertEqual(names[0], "截图_20260102_000000.png")   # 新的在前

        # 删除后重新扫描
        gallery._delete(tmp / names[0])
        self.assertEqual(gallery.grid.count(), 1)

    def test_clipboard_page_switches_to_shot_gallery(self):
        from floatisle.ui.pages.tools import ClipboardPage

        tmp = Path(tempfile.mkdtemp(prefix="floatisle-shots-tab-"))
        img = QtGui.QImage(40, 30, QtGui.QImage.Format.Format_RGB32)
        img.fill(QtGui.QColor("#4f8cff"))
        img.save(str(tmp / "截图_20260103_000000.png"), "PNG")

        clip = FakeClipboard([{"id": 1, "kind": "text", "text": "hello", "pinned": False}])
        ctx = SimpleNamespace(clipboard=clip, actions=SimpleNamespace(snip=lambda: None),
                              snip=SimpleNamespace(save_dir=lambda: tmp))
        page = ClipboardPage(ctx)
        self.addCleanup(page.deleteLater)

        self.assertEqual(page.mode.items, ["剪贴板", "截图"])
        self.assertEqual(page.stack.currentIndex(), 0)

        page.mode.set_index(1, emit=True)                  # 切到截图分类
        self.assertEqual(page.stack.currentIndex(), 1)
        self.assertEqual(page.count.text(), "1 张")
        self.assertFalse(page.clear_btn.isVisibleTo(page))
        self.assertTrue(page.scan_btn.isVisibleTo(page))
        self.assertTrue(page.folder_btn.isVisibleTo(page))
        self.assertFalse(page.search.isVisibleTo(page))

    # ---------------- 性能页 ----------------
    def test_perf_page_starts_and_stops_sampling(self):
        from floatisle.ui.pages.system import PerfPage

        calls = []

        class FakePerf(QtCore.QObject):
            updated = QtCore.Signal(dict)
            state = {}

            def start(self):
                calls.append("start")

            def stop(self):
                calls.append("stop")

            def top_processes(self, n=5, by="cpu"):
                return []

        ctx = SimpleNamespace(perf=FakePerf())
        page = PerfPage(ctx)
        page.HIDE_STOP_MS = 0
        self.addCleanup(page.deleteLater)
        page.on_show()
        page._start_perf()
        self.assertIn("start", calls)
        page.set_data({
            "cpu": 82.0, "cpu_count": 16, "mem_pct": 64.0,
            "mem_used": 16 * 1024**3, "mem_total": 32 * 1024**3,
            "gpu": 12.0, "gpu_mem": 2 * 1024**3,
            "net_up": 1024.0, "net_down": 2048.0,
            "disk_r": 4096.0, "disk_w": 512.0,
            "history": {"cpu": [20, 82], "mem": [60, 64], "gpu": [10, 12],
                        "net_up": [0, 1024], "net_down": [0, 2048]},
        })
        self.assertEqual(page.cpu.v.text(), "82%")
        self.assertEqual(page.cpu.sub.text(), "16 线程")
        self.assertEqual(page.gpu.v.text(), "12%")
        self.assertEqual(page.mem.v.text(), "64%")
        page.top_mode.set_index(1, emit=True)
        self.assertEqual(page._top_sort, "mem")
        page.on_hide()
        self.assertIn("stop", calls)
        page.ttimer.stop()

    # ---------------- 控制页 ----------------
    def test_controls_page_layout_and_clash_height(self):
        from floatisle.ui.pages.system import ControlsPage

        ctx = SimpleNamespace(
            audio=SimpleNamespace(toggle_mute=lambda: None, set_volume=lambda v: None,
                                  muted=lambda: False, set_muted=lambda b: None),
            brightness=SimpleNamespace(set=lambda m, v: None, refresh=lambda: None),
            radio=SimpleNamespace(refresh=lambda: None, set_wifi=lambda b: None, set_bluetooth=lambda b: None),
            clash=SimpleNamespace(set_mode=lambda m: None, set_sysproxy=lambda: None,
                                  set_tun=lambda b: None, open_app=lambda: None),
            actions=SimpleNamespace(snip=lambda: None),
        )
        page = ControlsPage(ctx)
        self.addCleanup(page.deleteLater)

        # 未运行代理时保持紧凑高度且隐藏中间行
        self.assertEqual(page.height, ControlsPage.HEIGHT_BASE)
        self.assertFalse(page.mid_row.isVisibleTo(page))

        # 检测到 Clash 运行时满宽展开卡片，不显示右半系统工具卡
        page.set_clash({"ok": True, "mode": "rule", "sysproxy": True, "tun": False,
                        "up": 1024, "down": 2048, "node": "a@hk01.test", "delay": 42})
        self.assertTrue(page.card.isVisibleTo(page))
        self.assertFalse(page.v2_side_card.isVisibleTo(page))
        self.assertEqual(page.height, ControlsPage.HEIGHT_CLASH)

        # 检测到 v2rayN 运行时 50/50 拆分（左 v2rayN + 右系统工具），隐藏 Clash 专属控件
        page.set_clash({"ok": True, "backend": "v2rayn", "sysproxy": True, "tun": False,
                        "port": 10808, "node": "日本东京 01", "delay": 68})
        self.assertTrue(page.card.isVisibleTo(page))
        self.assertTrue(page.v2_side_card.isVisibleTo(page))
        self.assertEqual(page.height, ControlsPage.HEIGHT_CLASH)
        self.assertEqual(page.clash_state.text(), "v2rayN")
        self.assertFalse(page.mode.isVisibleTo(page))
        self.assertFalse(page.tun.isVisibleTo(page))

        # 代理退出后自动收回，避免空旷
        page.set_clash({"ok": False})
        self.assertFalse(page.mid_row.isVisibleTo(page))
        self.assertEqual(page.height, ControlsPage.HEIGHT_BASE)

        # 保持唤醒开关状态切换
        with patch("floatisle.ui.pages.system._set_keep_awake", return_value=True):
            page._toggle_awake()
            self.assertTrue(page._awake_on)
            self.assertTrue(page.awake.on)
            page._toggle_awake()
            self.assertFalse(page._awake_on)
            self.assertFalse(page.awake.on)


if __name__ == "__main__":
    unittest.main()
