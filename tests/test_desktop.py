import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.core.config import cfg
from floatisle.ui.island import Island
from floatisle.ui.pages.base import Page


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def make_island(self):
        pages = []
        for key in ("home", "stock", "weather", "trans"):
            page = Page()
            page.key = page.title = key
            pages.append(page)
        island = Island(pages)
        cfg.set("island.page_transition", "dissolve", save=False)
        # ↑ patch.dict(cfg.data, island={}) 清空了 island 子树，cfg.get 拿不到 DEFAULTS
        #   深合并的默认值，切页过渡会按「未知值=硬切」处理；显式设档保证用例打到幽灵路径
        self.addCleanup(island.deleteLater)
        self.addCleanup(island.timer.stop)

        def _stop_glass():
            island.backdrop.stop()
            if island.backdrop._started:         # show 过的岛在离屏也拉起 glass 采集线程；
                island.backdrop._thread.join(1.0)  # 不停+join 则岛销毁后线程 emit 打在已删除的 C++ 源上

        self.addCleanup(_stop_glass)
        return island

    def test_filtered_navigation_selects_the_matching_stack_widget(self):
        cfg.set("island.last_tab", "stock")
        cfg.set("island.hidden_pages", ["stock"])
        island = self.make_island()
        self.assertEqual(island.nav.keys(), ["home", "weather", "trans"])
        self.assertEqual(island.stack.currentWidget().key, "home")

        island.nav.set_current("trans", emit=True)
        self.assertEqual(island.stack.currentWidget().key, "trans")
        island.toggle("stock")
        self.assertFalse(island.expanded)
        self.assertEqual(island.stack.currentWidget().key, "trans")

        cfg.set("island.hidden_pages", ["stock", "trans"])
        island.refresh_pages()
        self.assertEqual(island.nav.current(), "home")
        self.assertEqual(island.stack.currentWidget().key, "home")
        cfg.set("island.hidden_pages", [])
        island.refresh_pages()
        island.nav.set_current("stock", emit=True)
        self.assertEqual(island.stack.currentWidget().key, "stock")

    def test_page_order_applied_from_config(self):
        """拖拽排序持久化后，刷新页面按 island.page_order 重排（home 固定第一位）。"""
        cfg.set("island.page_order", ["trans", "weather"])
        island = self.make_island()
        self.assertEqual(island.nav.keys(), ["home", "trans", "weather", "stock"])

    def test_nav_reorder_persists_order(self):
        island = self.make_island()
        island._on_nav_reordered(["home", "trans", "weather", "stock"])
        self.assertEqual(cfg.get("island.page_order"), ["trans", "weather", "stock"])
        self.assertEqual(island.nav.keys(), ["home", "trans", "weather", "stock"])

    def test_nav_drag_moves_item(self):
        island = self.make_island()
        nav = island.nav
        nav._drag_key = "trans"
        nav._reorder_to(0)                       # 拖到最左
        self.assertEqual(nav.keys()[0], "trans")
        self.assertEqual(nav.current(), "trans")  # 高亮跟随拖动物

    def test_nav_rects_fit_when_many_items(self):
        """页面很多时整排不得溢出窗口右侧（用户反馈：菜单多了挤出屏幕）。"""
        from floatisle.ui.nav import NavBar
        items = [("p%d" % i, "x", "第%d页" % i) for i in range(14)]
        nav = NavBar(items)
        nav.resize(616, 36)
        rects = nav._rects()
        self.assertEqual(len(rects), 14)
        self.assertLessEqual(rects[-1].right(), 616.0)
        self.assertGreaterEqual(rects[0].left(), 0.0)

    def test_nav_selected_last_item_not_covered_by_right_buttons(self):
        """选中最后一项（胶囊展开）时不得压到右侧按钮区（用户反馈）。"""
        from floatisle.ui.nav import NavBar
        items = [("p%d" % i, "x", "页%d" % i) for i in range(12)]
        nav = NavBar(items)
        nav.add_right_button("x", "刷新", lambda: None)
        nav.add_right_button("x", "设置", lambda: None)
        nav.resize(616, 36)
        reserved = sum(b.width() + 2 for b in nav.right_buttons)
        nav.set_items(items, items[-1][0])       # 最后一项选中并展开
        rects = nav._rects()
        self.assertLessEqual(rects[-1].right(), 616 - reserved - 6 + 0.5)

    def test_page_handoff_survives_ghost_self_destruct(self):
        """M1 回归（2026-12-11 切页失效事故）：快照到点自毁走 deleteLater，C++ 控件
        连同 timer 一起销毁，但 Python 包装仍被 island._page_ghost 持有——下一次
        切页 dismiss() 若没有 _dead 早退，timer.stop() 打在已删除的 C++ 对象上抛
        RuntimeError，show_page 整个中断，setCurrentIndex 永远走不到。"""
        island = self.make_island()
        island.timer.stop()                      # 离屏不让 poll 收起展开岛
        island.show()
        island.content.setGeometry(QtCore.QRect(0, 0, 664, 420))
        island.content.show()                    # 收起态 content 是 hide 的（collapse 备案），手动点亮
        island.expanded = True
        island.stack.setGeometry(QtCore.QRect(12, 54, 600, 300))
        self.app.processEvents()                 # 布局生效，page.grab() 才有内容

        island.show_page("stock")                # home → stock：创建快照覆叠层
        ghost = island._page_ghost
        self.assertIsNotNone(ghost)
        self.assertFalse(ghost._dead)
        ghost.t0 -= 1.0                          # 快进越过 140ms 生命期
        ghost._tick()                            # 到点自毁 → dismiss → deleteLater
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

        island.show_page("weather")              # 自毁后的下一次切页必须照常完成
        self.assertEqual(island.stack.currentWidget().key, "weather")
        self.assertIsNotNone(island._page_ghost)          # 新快照已就位
        self.assertFalse(island._page_ghost._dead)

    def test_page_transition_modes(self):
        """island.page_transition 四档：cut 不建幽灵，dissolve/push/glass 都建。"""
        island = self.make_island()
        island.timer.stop()
        island.show()
        island.content.setGeometry(QtCore.QRect(0, 0, 664, 420))
        island.content.show()
        island.expanded = True
        island.stack.setGeometry(QtCore.QRect(12, 54, 600, 300))
        self.app.processEvents()

        keys = iter(["stock", "weather", "trans", "stock"])
        for mode, want_ghost in (("cut", False), ("dissolve", True),
                                 ("push", True), ("glass", True)):
            cfg.set("island.page_transition", mode, save=False)
            island.show_page(next(keys))
            if want_ghost:
                self.assertIsNotNone(island._page_ghost, mode)
                self.assertFalse(island._page_ghost._dead, mode)
                self.assertEqual(island._page_ghost.mode, mode)
            else:
                self.assertIsNone(island._page_ghost, mode)

        cfg.set("island.page_transition", "dissolve", save=False)

    def test_drag_to_left_monitor_and_restore_after_display_reorder(self):
        island = self.make_island()
        primary = QtGui.QGuiApplication.primaryScreen()
        secondary = Mock(spec=QtGui.QScreen)
        secondary.name.return_value = "test-secondary"
        secondary.geometry.return_value = QtCore.QRect(-2560, 0, 1707, 960)
        secondary.availableGeometry.return_value = QtCore.QRect(-2560, 0, 1707, 930)
        secondary.devicePixelRatio.return_value = 1.5
        cursor = QtCore.QPoint(-1900, 9)
        with patch.object(QtGui.QCursor, "pos", return_value=cursor), \
                patch.object(QtGui.QGuiApplication, "screenAt", return_value=secondary), \
                patch.object(QtGui.QGuiApplication, "screens", return_value=[primary, secondary]):
            start = island.body.center().toPoint() + island._win_origin
            island.begin_drag(start)
            target = island._drag_target()
            self.assertIs(island.scr, secondary)
            self.assertEqual(island.fx.x, target.x())
            island._end_drag()
            self.assertEqual(island.edge, "top")
            island.along.snap(island.along.target)
            island.gap.snap(0)
            island._tick()
            self.assertEqual(island.mode, "anchored")
            self.assertEqual(cfg.get("island.screen_name"), "test-secondary")
            self.assertEqual(cfg.get("island.screen"), 1)
            self.assertAlmostEqual(cfg.get("island.pos"), (target.x() + 2560) / 1707, places=3)

        with patch.object(QtGui.QGuiApplication, "screens", return_value=[secondary, primary]):
            self.assertIs(island._pick_screen(), secondary)
        island._screen_removed(secondary)
        self.assertIs(island.scr, primary)
        self.assertIs(island._pick_screen(), primary)

    # ---------- 拖动触发条件 ----------
    def _mouse(self, island, typ, local, button, buttons):
        gp = QtCore.QPointF(local.x() + island._win_origin.x(),
                            local.y() + island._win_origin.y())
        ev = QtGui.QMouseEvent(typ, local, gp, button, buttons,
                               QtCore.Qt.KeyboardModifier.NoModifier)
        QtWidgets.QApplication.sendEvent(island, ev)

    def _drag_ready_island(self):
        island = self.make_island()
        island.timer.stop()
        island._win_origin = QtCore.QPoint(100, 100)
        island.body = QtCore.QRectF(0, 0, 600, 300)
        island.path = QtGui.QPainterPath()
        return island, QtCore.QPointF(300, 150)

    def test_expanded_panel_press_drag_does_not_move_island(self):
        """展开面板里的按下（页面控件 ignore 冒泡）不能变成拖岛：
        长按拖动由导航栏负责，普通点击 / 小幅移动不该把面板拖走。"""
        island, pos = self._drag_ready_island()
        island.expanded = True
        L = QtCore.Qt.MouseButton.LeftButton
        self._mouse(island, QtCore.QEvent.Type.MouseButtonPress, pos, L, L)
        self._mouse(island, QtCore.QEvent.Type.MouseMove, pos + QtCore.QPointF(20, 0),
                    QtCore.Qt.MouseButton.NoButton, L)
        self.assertEqual(island.mode, "anchored")

    def test_stale_press_does_not_drag_on_plain_hover(self):
        """release 丢失时残留的 _press 不能让「只移动鼠标」也拖岛。"""
        island, pos = self._drag_ready_island()
        island._press = pos
        self._mouse(island, QtCore.QEvent.Type.MouseMove, pos + QtCore.QPointF(20, 0),
                    QtCore.Qt.MouseButton.NoButton, QtCore.Qt.MouseButton.NoButton)
        self.assertEqual(island.mode, "anchored")

    def test_compact_press_drag_still_moves_island(self):
        """收起态按住并移动仍是拖岛主入口，别被上面的收紧误伤。"""
        island, pos = self._drag_ready_island()
        L = QtCore.Qt.MouseButton.LeftButton
        self._mouse(island, QtCore.QEvent.Type.MouseButtonPress, pos, L, L)
        self._mouse(island, QtCore.QEvent.Type.MouseMove, pos + QtCore.QPointF(20, 0),
                    QtCore.Qt.MouseButton.NoButton, L)
        self.assertEqual(island.mode, "drag")
        island._end_drag()
        island.timer.stop()

    def test_position_preset_pins_island_to_edge_center_and_blocks_drag(self):
        island = self.make_island()
        self.assertEqual(island.position_preset, "free")
        self.assertFalse(island.pinned_position())

        island.set_position_preset("left")
        self.assertEqual(cfg.get("island.position"), "left")
        self.assertEqual(island.edge, "left")
        self.assertEqual(island.pos_frac, 0.5)
        self.assertTrue(island.pinned_position())
        # 锚点落在可用区竖直中线
        R = island._avail()
        a = island._anchor_along(*island.compact.size_hint())
        self.assertAlmostEqual(a, (R.top() + R.bottom() + 1) / 2, places=0)

        # 固定后拖动不生效
        start = island.body.center().toPoint() + island._win_origin
        island.begin_drag(start)
        self.assertEqual(island.mode, "anchored")

        # 换到中下：换边并仍居中
        island.set_position_preset("bottom")
        self.assertEqual(island.edge, "bottom")
        self.assertEqual(island.pos_frac, 0.5)

        # 回到自由后可以拖动
        island.set_position_preset("free")
        self.assertFalse(island.pinned_position())
        island.begin_drag(start)
        self.assertEqual(island.mode, "drag")
        island._end_drag()
        island.along.snap(island.along.target)
        island.gap.snap(0)
        island._tick()
        self.assertEqual(island.mode, "anchored")

    def test_pinned_position_survives_snap_and_rejects_bad_values(self):
        cfg.set("island.position", "right")
        island = self.make_island()
        self.assertEqual(island.edge, "right")
        self.assertEqual(island.pos_frac, 0.5)

        # 吸附收尾时不被拖动残留的 along 改写偏移
        island.mode = "snap"
        island.edge = "top"
        island.along.snap(island._avail().left() + 40)
        island.gap.snap(0)
        island._tick()
        self.assertEqual(island.edge, "right")
        self.assertEqual(island.pos_frac, 0.5)

        # 非法值一律收敛成自由
        island.set_position_preset("middle")
        self.assertEqual(cfg.get("island.position"), "free")
        self.assertEqual(island.position_preset, "free")
        island.set_position_preset(None)
        self.assertEqual(island.position_preset, "free")

    def test_hotkey_failures_tracked(self):
        cfg.set("hotkeys", {"toggle": "Ctrl+Alt+I", "translate": "Ctrl+Alt+J",
                            "clipboard": "", "snip": "foo+bar"})
        island = self.make_island()
        u32 = Mock()
        # 只让 toggle（0xB000）被占用；translate（0xB001）正常注册上
        u32.RegisterHotKey.side_effect = lambda hwnd, hid, mods, vk: hid != 0xB000
        with patch("floatisle.ui.island.user32", u32):
            island.register_hotkeys()
        # toggle 被占用记失败；snip 填了但解析不动也记失败；clipboard 留空是主动关闭，不算失败
        self.assertEqual(island.hotkey_failures(),
                         {"toggle": "Ctrl+Alt+I", "snip": "foo+bar"})
        note = island.hotkey_fail_note()
        self.assertIn("Ctrl+Alt+I", note)
        self.assertIn("foo+bar", note)
        self.assertIn("被其它程序占用", note)

    def test_hotkey_failures_clear_on_reregister(self):
        cfg.set("hotkeys", {"toggle": "Ctrl+Alt+I"})
        island = self.make_island()
        u32 = Mock()
        u32.RegisterHotKey.return_value = 0
        with patch("floatisle.ui.island.user32", u32):
            island.register_hotkeys()
        self.assertEqual(island.hotkey_failures(), {"toggle": "Ctrl+Alt+I"})
        u32.RegisterHotKey.return_value = 1            # 占用者退出后再注册
        with patch("floatisle.ui.island.user32", u32):
            island.register_hotkeys()
        self.assertEqual(island.hotkey_failures(), {})
        self.assertEqual(island.hotkey_fail_note(), "")
        self.assertEqual(list(island._registered_hotkeys.values()), ["toggle"])
