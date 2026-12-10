# -*- coding: utf-8 -*-
"""设置页重构（075f9cd）的搜索 / 分组 / 回滚状态机与 ScrollArea 弹簧滚轮。

钉住的行为线（这轮重构此前零自动化覆盖，最容易无声回归的就是可见性状态机）：
- show_group 互斥：一屏一组、rail 高亮跟随、组头在分区态隐藏、滚动位置归零；
- show_hits 跨组铺平：命中一行保留整卡（配套不拆残）、带组头、空命中出横幅；
- 回滚只撤回自己翻过的行：父开关藏起来的子行（影响强度）搜索期翻出来、
  退出搜索回隐藏；藏起来的自定义渐变区不参与搜索；
- Label 构造期兜 str；ScrollArea 弹簧收敛 / 外部 setValue 对齐 / 内容不满一屏让事件。
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from floatisle.core.config import cfg  # noqa: E402
from floatisle.ui.pages.settings import GROUPS, Row, SettingsPage, Switch  # noqa: E402
from floatisle.ui.theme import PALETTES, theme  # noqa: E402
from floatisle.ui.widgets import Label, ScrollArea  # noqa: E402


class _Sig:
    def __init__(self):
        self._cbs = []

    def connect(self, cb):
        self._cbs.append(cb)


class _AnyObj:
    """ctx 万能桩：方法调用返回空串，信号属性给 _Sig，其余属性懒创建。

    页面构造期真正用到的只有 feishu.state_changed.connect 与
    mailcheck.account_summary()（其余都在 apply 回调里）。
    """

    _SIGNALS = {"state_changed", "changed", "notified", "updated", "notice",
                "new_mail", "counts_changed"}

    def __getattr__(self, name):
        v = _Sig() if name in self._SIGNALS else _AnyObj()
        object.__setattr__(self, name, v)
        return v

    def __call__(self, *a, **k):
        return ""

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)


def build_page(**island_overrides):
    for k, v in island_overrides.items():
        cfg.set(f"island.{k}", v, save=False)
    return SettingsPage(_AnyObj())


def visible_wraps(page):
    return [k for k, w in page._wraps.items() if not w.isHidden()]


class SettingsGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def test_rail_ten_groups(self):
        keys = [k for k, _g, _t in GROUPS]
        self.assertEqual(len(keys), 10)
        self.assertEqual(len(set(keys)), 10)
        page = build_page()
        self.assertEqual([i[0] for i in page.rail.items], keys)
        self.assertEqual(page.rail.current, "look")

    def test_show_group_exclusive_and_reset(self):
        page = build_page()
        page.show_group("mail")
        self.assertEqual(visible_wraps(page), ["mail"])
        self.assertEqual(page.rail.current, "mail")
        self.assertTrue(all(h.isHidden() for h in page._heads.values()))
        self.assertEqual(page.scroller.verticalScrollBar().value(), 0)

    def test_group_counts_match_rows(self):
        page = build_page()
        page.show_group("sys")
        n = sum(len(page._rows_of(c)) for c in page._cards.get("sys", []))
        self.assertEqual(page._heads["sys"].count, f"{n} 项")


class SettingsSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def test_search_flattens_with_heads_and_resets_scroll(self):
        page = build_page()
        page.show_group("mail")
        page.scroller.verticalScrollBar().setValue(20)
        page.show_hits("毛玻璃")
        hits = visible_wraps(page)
        self.assertTrue(hits, "毛玻璃帧率至少命中一组")
        heads = [k for k, h in page._heads.items() if not h.isHidden()]
        self.assertEqual(heads, hits)                    # 搜索态带组头
        self.assertEqual(page.scroller.verticalScrollBar().value(), 0)

    def test_card_granularity_keeps_whole_card(self):
        page = build_page()
        page.show_hits("飞书")
        cards = [c for c in page._cards.get("feishu", []) if not c.isHidden()]
        self.assertTrue(cards, "飞书卡应命中")
        rows = list(cards[0].findChildren(Row))
        self.assertTrue(rows)
        self.assertTrue(all(not r.isHidden() for r in rows),
                        "命中的卡整卡保留，不拆残")

    def test_empty_query_returns_to_group(self):
        page = build_page()
        page.show_group("mail")
        page.show_hits("毛玻璃")
        page.show_hits("   ")                            # 空查询 → 回所在组
        self.assertEqual(visible_wraps(page), ["mail"])
        self.assertEqual(page._query, "")

    def test_no_match_shows_empty_banner(self):
        page = build_page()
        page.show_hits("不存在的设置xyz")
        self.assertEqual(visible_wraps(page), [])
        self.assertFalse(page._empty.isHidden())

    def test_rollback_restores_child_dependent_row(self):
        """agent_influence 关着时「影响强度」被父开关藏着：搜索期翻出来，
        退出搜索必须回到隐藏（回滚只动自己翻过的行）。"""
        page = build_page(agent_influence=False)
        target = [r for cs in page._cards.values() for c in cs
                  for r in c.findChildren(Row)
                  if getattr(r, "title_text", "") == "影响强度"]
        self.assertEqual(len(target), 1)
        row = target[0]
        self.assertTrue(row.isHidden())                  # 构建期就该藏着
        page.show_hits("影响强度")
        self.assertFalse(row.isHidden())                 # 搜索期翻出来
        page.show_group("look")                          # 退出搜索
        self.assertTrue(row.isHidden(), "退出搜索后子依赖行必须回到隐藏")

    def test_hidden_gradient_box_not_searchable(self):
        """非 custom 主题下自定义渐变区整块藏着：搜它里面的行不出假命中。"""
        page = build_page()
        self.assertNotEqual(cfg.get("island.theme"), "custom")
        page.show_hits("渐变起点")
        self.assertEqual(visible_wraps(page), [])
        self.assertFalse(page._empty.isHidden())

    def test_row_match_text(self):
        r = Row("标题", QtWidgets.QWidget(), note="说明文字")
        self.assertEqual(r.match_text, "标题 说明文字")
        r2 = Row("标题", QtWidgets.QWidget(), note=Label("动态", 10.5))   # 非字符串说明
        self.assertEqual(r2.note_text, "")
        self.assertEqual(r2.match_text, "标题 ")          # 尾随空格：标题+空说明的拼接


class ScrollAreaSpringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for override in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            override.start()
            self.addCleanup(override.stop)

    def _scroller(self, content_h):
        sc = ScrollArea()
        inner = QtWidgets.QWidget()
        inner.setMinimumSize(200, content_h)
        sc.setWidget(inner)
        sc.resize(200, 300)
        return sc

    def test_wheel_ignored_when_content_fits(self):
        sc = self._scroller(100)                         # 不足一屏
        e = QtGui.QWheelEvent(QtCore.QPointF(50, 50), QtCore.QPointF(50, 50),
                              QtCore.QPoint(0, 0), QtCore.QPoint(0, 120),
                              Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                              Qt.ScrollPhase.NoScrollPhase, False)
        sc.wheelEvent(e)
        self.assertFalse(e.isAccepted(), "内容不满一屏时滚轮要交给外层（岛切视图）")

    def test_wheel_spring_scrolls_and_settles(self):
        sc = self._scroller(1000)
        sc.show()
        self.addCleanup(sc.hide)
        QTest.qWait(50)                                  # 等 rangeChanged 算出滚动上限
        self.assertGreater(sc.verticalScrollBar().maximum(), 0)
        e = QtGui.QWheelEvent(QtCore.QPointF(50, 50), QtCore.QPointF(50, 50),
                              QtCore.QPoint(0, 0), QtCore.QPoint(0, -120),
                              Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                              Qt.ScrollPhase.NoScrollPhase, False)
        sc.wheelEvent(e)
        self.assertTrue(e.isAccepted())
        target = sc._pos.target
        self.assertGreater(target, 0.0, "一格滚轮要产出正的目标位置")
        for _ in range(60):                              # 弹簧 16ms 帧驱动收敛
            self.app.processEvents()
            if not sc._st.isActive():
                break
            QTest.qWait(16)
        self.assertTrue(sc._pos.rest)
        self.assertEqual(sc.verticalScrollBar().value(), int(round(target)))

    def test_external_setvalue_snaps_spring(self):
        sc = self._scroller(1000)
        sc.show()
        self.addCleanup(sc.hide)
        sc._pos.to(150)
        sc._kick()
        # 外部（拖滚动条 / 代码）写值必须把弹簧对齐并停表；值要真变化才会发 valueChanged
        sc.verticalScrollBar().setValue(60)
        self.assertEqual(sc._pos.x, 60.0, "外部改动要把弹簧对齐真实值")
        self.assertFalse(sc._st.isActive(), "对齐后定时器该停")
        sc.verticalScrollBar().setValue(0)
        self.assertEqual(sc._pos.x, 0.0)
        self.assertFalse(sc._st.isActive())


class LabelCtorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_number_text_survives_ctor(self):
        lbl = Label(123, 10)                             # 构造参数是数字
        self.assertEqual(lbl.text(), "123")
        lbl2 = Label(0, 10)                              # falsy 兜成空串
        self.assertEqual(lbl2.text(), "")


def _over(fg: QtGui.QColor, bg: QtGui.QColor) -> QtGui.QColor:
    """fg 按 alpha 合成到 bg 上，返回不透明结果色。"""
    a = fg.alphaF()
    return QtGui.QColor(round(fg.red() * a + bg.red() * (1 - a)),
                        round(fg.green() * a + bg.green() * (1 - a)),
                        round(fg.blue() * a + bg.blue() * (1 - a)))


def _ratio(a: QtGui.QColor, b: QtGui.QColor) -> float:
    """WCAG 对比度。"""
    def lum(c: QtGui.QColor) -> float:
        def ch(v: float) -> float:
            v /= 255.0
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())
    la, lb = lum(a), lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


class SwitchOffVisibilityTests(unittest.TestCase):
    """关态开关必须看得见（2026-12-10 插件卡实测回归）。

    旧实现关态轨道用 track()，八套色板里只有 ~13% alpha，与卡片混完后对比
    1.31~1.53——用户在 sky 下找不到插件开关。钉住：渲染真 Switch、把像素合成到
    「卡片 + 玻璃」底上（深色板配深玻璃、浅色板配浅玻璃，贴近真实使用面），
    八套色板轨道对比 ≥2.0、白滑块对轨道 ≥1.5（深色板轨道是浅灰，另有深色描边补轮廓）。
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self._mode = theme.pal_name

    def tearDown(self):
        theme.set_mode(self._mode)

    def _sample_avg(self, img: QtGui.QImage, xs, ys) -> QtGui.QColor:
        rs = gs = bs = n = 0
        for y in ys:
            for x in xs:
                c = img.pixelColor(x, y)
                if c.alpha() > 0:
                    rs += c.red()
                    gs += c.green()
                    bs += c.blue()
                    n += 1
        self.assertGreaterEqual(n, 12, "轨道采样点不足（圆角内透明区太多）")
        return QtGui.QColor(round(rs / n), round(gs / n), round(bs / n))

    def test_off_switch_track_visible_in_every_palette(self):
        sw = Switch(False)
        sw.resize(44, 24)
        worst_track, worst_knob = {}, {}
        for name in PALETTES:
            theme.set_mode(name)
            sw.update()
            QtWidgets.QApplication.processEvents()
            img = sw.grab().toImage()
            glass = QtGui.QColor("#343840") if theme.dark else QtGui.QColor("#f0f3f6")
            bg = _over(theme.card(), glass)                # 卡片合成到玻璃上
            track = _over(self._sample_avg(img, range(27, 41), (10, 12, 14)), bg)
            knob = _over(img.pixelColor(13, 12), track)    # 关态滑块停在左端
            worst_track[name] = _ratio(track, bg)
            worst_knob[name] = _ratio(knob, track)
            self.assertGreaterEqual(worst_track[name], 2.0,
                                    f"{name} 关态轨道对卡底只有 {worst_track[name]:.2f}")
            self.assertGreaterEqual(worst_knob[name], 1.5,
                                    f"{name} 白滑块对轨道只有 {worst_knob[name]:.2f}")
        self.assertGreaterEqual(min(worst_track.values()), 2.0)
        self.assertGreaterEqual(min(worst_knob.values()), 1.5)


if __name__ == "__main__":
    unittest.main()
