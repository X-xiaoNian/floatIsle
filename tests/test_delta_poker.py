# -*- coding: utf-8 -*-
"""三角洲行动 · 阿萨拉扑克牌收藏册插件测试（catalog / store / page / manifest）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "plugins" / "delta_poker"
HAVE_PLUGIN = (PLUGIN_DIR / "__init__.py").is_file()
if HAVE_PLUGIN and str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

HAVE_QT = False
if HAVE_PLUGIN:
    from floatisle.core import plugdeps
    import plugins.delta_poker as delta_poker_pkg
    from plugins.delta_poker.catalog import (
        ALL_IDS,
        CARD_BY_ID,
        CATALOG,
        DECK_NORMAL,
        DECK_PRISM,
        POKER_CARDS,
        SPECIAL_CARDS,
        TOTAL_COUNT,
        progress_stats,
        sanitize_owned,
        suit_card_ids,
    )
    from plugins.delta_poker.remote import (
        format_coins,
        format_duration,
        infer_gun_category,
        parse_gun_codes_from_text,
        parse_gunsmith_sjz,
        parse_passwords_dfapi,
        parse_passwords_hykb_html,
        parse_passwords_itapi,
        parse_workshop_dfapi,
        rank_workshop,
    )
    from plugins.delta_poker.store import CollectionStore

    try:
        from PySide6 import QtCore, QtWidgets
        from PySide6.QtTest import QTest

        from floatisle.ui.theme import theme
        from plugins.delta_poker.page import (
            FILTER_ALL,
            FILTER_MISSING,
            FILTER_OWNED,
            DeltaPokerPage,
        )
        HAVE_QT = True
    except ModuleNotFoundError:
        HAVE_QT = False


class _MemConfig:
    """模拟 ctx.config（深拷贝隔离省略，够验证读写键名与持久性）。"""

    def __init__(self, initial: dict | None = None, fail_write: bool = False):
        self.data: dict = dict(initial or {})
        self.fail_write = fail_write
        self.writes = 0

    def get(self, key: str, default=None):
        return self.data.get(key, default)

    def set(self, key: str, value) -> None:
        if self.fail_write:
            raise OSError("disk full")
        self.data[key] = value
        self.writes += 1


class _FakeLog:
    def __init__(self):
        self.warns: list[str] = []

    def warn(self, msg: str) -> None:
        self.warns.append(msg)


class _FakeIsland:
    def __init__(self):
        self.activities: list[tuple[str, str]] = []

    def activity(self, glyph: str, text: str) -> None:
        self.activities.append((glyph, text))


class _FakeCtx:
    def __init__(self, cfg=None, island=None):
        self.config = cfg
        self.log = _FakeLog()
        self.island = island


@unittest.skipUnless(HAVE_PLUGIN, "plugins/delta_poker 不存在")
class CatalogTests(unittest.TestCase):
    def test_catalog_counts_and_distributions(self):
        self.assertEqual(TOTAL_COUNT, 55)
        self.assertEqual(len(CATALOG), 55)
        self.assertEqual(len(SPECIAL_CARDS), 3)
        self.assertEqual(len(POKER_CARDS), 52)
        self.assertEqual(len(ALL_IDS), 55)

        empty = progress_stats(set())
        self.assertEqual(empty["count"], 0)
        self.assertEqual(empty["pct"], 0)
        self.assertFalse(empty["complete"])
        self.assertEqual(
            empty["rarity_total"],
            {"red": 2, "gold": 1, "purple": 4, "blue": 12, "green": 36},
        )
        self.assertEqual(
            empty["by_map_missing"],
            {"dam": 3, "layali": 4, "az3": 12, "brakkesh": 36},
        )

    def test_sanitize_owned_filters_invalid(self):
        cleaned = sanitize_owned(["box", "spade_A", "not_a_card", 123, None])
        self.assertEqual(cleaned, {"box", "spade_A"})
        self.assertEqual(sanitize_owned("bad"), set())

    def test_suit_card_ids(self):
        spades = suit_card_ids("spade")
        self.assertEqual(len(spades), 13)
        self.assertEqual(spades[0], "spade_A")
        self.assertEqual(spades[-1], "spade_K")

    def test_manifest_validates(self):
        meta, err = plugdeps.read_manifest("delta_poker", PLUGIN_DIR)
        self.assertIsNone(err)
        self.assertIsNotNone(meta)
        self.assertEqual(meta["id"], "delta_poker")
        self.assertEqual(meta["api_version"], 1)


@unittest.skipUnless(HAVE_PLUGIN, "plugins/delta_poker 不存在")
class StoreTests(unittest.TestCase):
    def test_toggle_persists_and_isolates_decks(self):
        mem = _MemConfig()
        ctx = _FakeCtx(cfg=mem)
        store = CollectionStore(ctx)

        self.assertEqual(store.deck, DECK_NORMAL)
        self.assertTrue(store.toggle("box"))
        self.assertTrue(store.has("box"))
        self.assertEqual(mem.data["owned_normal"], ["box"])

        store.set_deck(DECK_PRISM)
        self.assertFalse(store.has("box"))
        self.assertTrue(store.toggle("joker_big"))
        self.assertEqual(mem.data["owned_prism"], ["joker_big"])
        self.assertEqual(mem.data["last_deck"], DECK_PRISM)

        # 重新加载确认持久化一致
        reloaded = CollectionStore(ctx)
        self.assertEqual(reloaded.deck, DECK_PRISM)
        self.assertEqual(reloaded.owned(DECK_NORMAL), {"box"})
        self.assertEqual(reloaded.owned(DECK_PRISM), {"joker_big"})

    def test_batch_and_clear(self):
        mem = _MemConfig()
        store = CollectionStore(_FakeCtx(cfg=mem))
        spades = suit_card_ids("spade")
        self.assertTrue(store.set_many(spades, True))
        self.assertEqual(len(store.owned()), 13)
        self.assertFalse(store.set_many(spades, True))
        self.assertTrue(store.clear())
        self.assertEqual(store.owned(), set())
        self.assertFalse(store.clear())

    def test_write_error_does_not_crash(self):
        mem = _MemConfig(fail_write=True)
        ctx = _FakeCtx(cfg=mem)
        store = CollectionStore(ctx)
        self.assertTrue(store.toggle("spade_A"))
        self.assertTrue(ctx.log.warns)

    def test_visual_style_default_and_persistence(self):
        mem = _MemConfig()
        ctx = _FakeCtx(cfg=mem)
        store = CollectionStore(ctx)
        self.assertFalse(store.fancy)
        self.assertTrue(store.toggle_fancy())
        self.assertEqual(mem.data["visual_style"], "fancy")
        reloaded = CollectionStore(ctx)
        self.assertTrue(reloaded.fancy)
        self.assertFalse(reloaded.set_fancy(False))
        self.assertEqual(mem.data["visual_style"], "standard")

    def test_workshop_prefs_and_caches(self):
        mem = _MemConfig()
        ctx = _FakeCtx(cfg=mem)
        store = CollectionStore(ctx)
        self.assertEqual(store.workshop_level, 3)
        self.assertEqual(store.workshop_sort, "profit_per_hour")
        store.set_workshop_level(2)
        store.set_workshop_sort("profit")
        store.save_passwords_cache({"items": [{"name": "零号大坝", "password": "7586"}]})
        store.save_workshop_cache({"recipes": [{"place": "tech", "name": "光学瞄具", "profit": 50000}]})

        reloaded = CollectionStore(ctx)
        self.assertEqual(reloaded.workshop_level, 2)
        self.assertEqual(reloaded.workshop_sort, "profit")
        self.assertEqual(reloaded.passwords_cache["items"][0]["password"], "7586")
        self.assertEqual(reloaded.workshop_cache["recipes"][0]["name"], "光学瞄具")

    def test_gunsmith_store_crud_pin_and_dedup(self):
        mem = _MemConfig()
        ctx = _FakeCtx(cfg=mem)
        store = CollectionStore(ctx)
        item1 = {
            "weapon": "M7战斗步枪",
            "category": "步枪",
            "title": "红点满改M7",
            "code": "M7战斗步枪-烽火地带-6M0U20C03HHJQHM5DHM1M",
            "scene": "绝密",
        }
        item2 = {
            "weapon": "Vector冲锋枪",
            "category": "冲锋枪",
            "title": "腰射满改短剑",
            "code": "Vector冲锋枪-烽火地带-6M0UAAAA1111222233334",
            "scene": "机密",
        }
        self.assertTrue(store.add_my_gunsmith(item1))
        self.assertFalse(store.add_my_gunsmith(item1))  # 去重
        self.assertEqual(store.add_many_gunsmith([item1, item2]), 1)
        self.assertTrue(store.has_my_gunsmith(item1["code"]))

        # 置顶 item1 排在最前
        self.assertTrue(store.toggle_pin_gunsmith(item1["code"]))
        self.assertEqual(store.my_gunsmith()[0]["code"], item1["code"])

        # 重载持久化一致
        reloaded = CollectionStore(ctx)
        self.assertEqual(len(reloaded.my_gunsmith()), 2)
        self.assertTrue(reloaded.my_gunsmith()[0]["pinned"])
        self.assertTrue(reloaded.remove_my_gunsmith(item1["code"]))
        self.assertEqual(len(reloaded.my_gunsmith()), 1)


@unittest.skipUnless(HAVE_PLUGIN, "plugins/delta_poker 不存在")
class RemoteTests(unittest.TestCase):
    def test_parse_passwords_all_sources(self):
        itapi = parse_passwords_itapi({
            "update_date": "12月31日",
            "data": [
                {"name": "AZ3核电站", "password": "4345", "location": "海水处理区"},
                {"name": "零号大坝", "password": "7586", "location": "主变电站地下"},
            ],
        })
        self.assertEqual(itapi["update_date"], "12月31日")
        self.assertEqual([x["name"] for x in itapi["items"]], ["零号大坝", "AZ3核电站"])
        self.assertEqual(itapi["items"][0]["password"], "7586")

        hykb = parse_passwords_hykb_html(
            "<div>12月31日每日密码已更新</div><p>巴克什：7670</p><p>零号大坝：7586</p>"
        )
        self.assertEqual(hykb["update_date"], "12月31日")
        self.assertEqual([x["name"] for x in hykb["items"]], ["零号大坝", "巴克什"])

        df = parse_passwords_dfapi({"data": {"bdData": {"db": {"password": "1234"}, "bks": {"password": "5678"}}}})
        self.assertEqual(len(df["items"]), 2)
        self.assertEqual(df["items"][0]["password"], "1234")

    def test_workshop_rank_level_and_sort(self):
        data = {
            "recipes": [
                {
                    "place": "tech", "name": "高利润慢速", "profit": 200000, "cost": 80000,
                    "req_lv": 3, "base_sec": 36000, "dbl": {"3": 28800}, "mats": ["芯片×1"],
                },
                {
                    "place": "tech", "name": "高时薪快速", "profit": 60000, "cost": 20000,
                    "req_lv": 1, "base_sec": 7200, "dbl": {"1": 7200, "3": 3600}, "mats": [],
                },
            ]
        }
        # 3 级按时薪：快速 60000/h > 慢速 25000/h
        by_hr = rank_workshop(data, level=3, sort_by="profit_per_hour", top_n=3)
        self.assertEqual([x["name"] for x in by_hr["tech"]], ["高时薪快速", "高利润慢速"])
        self.assertEqual(by_hr["tech"][0]["profit_per_hour"], 60000)
        self.assertEqual(by_hr["tech"][0]["duration_text"], "1h")

        # 3 级按总利润：慢速 200000 > 快速 60000
        by_total = rank_workshop(data, level=3, sort_by="profit", top_n=3)
        self.assertEqual(by_total["tech"][0]["name"], "高利润慢速")

        # 1 级过滤掉需 3 级的配方，耗时按 1 级 2h 计算
        lv1 = rank_workshop(data, level=1, sort_by="profit_per_hour", top_n=3)
        self.assertEqual(len(lv1["tech"]), 1)
        self.assertEqual(lv1["tech"][0]["profit_per_hour"], 30000)

        # dfapi 降级解析
        df = parse_workshop_dfapi({"data": {"spData": {"workbench": {"itemName": "金弹", "profit": 120000}}}})
        self.assertEqual(df["recipes"][0]["name"], "金弹")
        self.assertEqual(format_coins(42500), "+4.2万")
        self.assertEqual(format_duration(5400), "1h30m")

    def test_parse_gunsmith_sjz_and_text_extract(self):
        parsed = parse_gunsmith_sjz({
            "success": True,
            "data": {
                "total": 2,
                "pages": 1,
                "items": [
                    {
                        "id": 1,
                        "weaponName": "M7战斗步枪",
                        "category": "步枪",
                        "title": "轻语红点满改M7",
                        "summary": "全距离作战",
                        "usageGuide": "压枪直下",
                        "buildCode": "M7战斗步枪-烽火地带-6M0U20C03HHJQHM5DHM1M",
                        "recommendedScene": "绝密",
                        "copyCount": 12,
                    },
                    {
                        "id": 2,
                        "weaponName": "Vector冲锋枪",
                        "category": "冲锋枪",
                        "title": "近战短剑",
                        "buildCode": "Vector冲锋枪-全面战场-6M0UAAAA1111222233334",
                        "recommendedScene": "机密",
                    },
                ],
            },
        })
        self.assertEqual(parsed["source"], "sjz.one")
        self.assertEqual(len(parsed["items"]), 2)
        self.assertEqual(parsed["items"][0]["weapon"], "M7战斗步枪")
        self.assertEqual(infer_gun_category("SR-3M紧凑突击步枪"), "冲锋枪")

        raw_text = (
            "满改M7：M7战斗步枪-烽火地带-6M0U20C03HHJQHM5DHM1M\n"
            "无备注重复：M7战斗步枪-烽火地带-6M0U20C03HHJQHM5DHM1M\n"
            "Vector冲锋枪-全面战场-6M0UAAAA1111222233334 性价比腰射\n"
            "这是一行无关废话"
        )
        extracted = parse_gun_codes_from_text(raw_text)
        self.assertEqual(len(extracted), 2)
        self.assertEqual(extracted[0]["title"], "满改M7")
        self.assertEqual(extracted[0]["category"], "步枪")
        self.assertEqual(extracted[1]["title"], "性价比腰射")
        self.assertEqual(extracted[1]["category"], "冲锋枪")


@unittest.skipUnless(HAVE_PLUGIN and HAVE_QT, "需要 plugins/delta_poker 与 PySide6")
class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _make_page(self, initial: dict | None = None):
        mem = _MemConfig(initial)
        island = _FakeIsland()
        ctx = _FakeCtx(cfg=mem, island=island)
        page = DeltaPokerPage(ctx)
        page.island = island
        page.resize(616, page.height)
        return page, mem, island

    def test_setup_returns_page(self):
        pages = delta_poker_pkg.setup(_FakeCtx(cfg=_MemConfig()))
        self.assertEqual(len(pages), 1)
        self.assertIsInstance(pages[0], DeltaPokerPage)
        self.assertEqual(pages[0].key, "delta_poker")
        self.assertEqual(pages[0].title, "三角洲行动")
        self.assertEqual(delta_poker_pkg.title, "三角洲行动")

    def test_custom_nav_icon_renders_in_navbar(self):
        from floatisle.ui.nav import NavBar

        page, _, _ = self._make_page()
        nav = NavBar([(page.key, page.paint_glyph, page.title), ("other", "\uE80F", "主页")])
        nav.resize(260, 36)
        pix = nav.grab()
        self.assertFalse(pix.isNull())
        self.assertEqual(pix.width(), 260)

    def test_click_card_updates_summary_and_map_pills(self):
        page, mem, _ = self._make_page()
        self.assertIn("0/55", page._summary_lbl.text())

        tile = page._poker_widgets["spade_A"]
        QTest.mouseClick(tile, QtCore.Qt.MouseButton.LeftButton)
        self.assertIn("1/55", page._summary_lbl.text())
        self.assertEqual(mem.data["owned_normal"], ["spade_A"])
        self.assertEqual(page._map_pills["layali"]._missing, 3)
        self.assertEqual(page._suit_headers["spade"]._count, 1)

        # 再点一次取消
        QTest.mouseClick(tile, QtCore.Qt.MouseButton.LeftButton)
        self.assertIn("0/55", page._summary_lbl.text())
        self.assertEqual(page._map_pills["layali"]._missing, 4)

    def test_filter_and_map_highlight_dim_without_hiding(self):
        page, _, _ = self._make_page({"owned_normal": ["box", "spade_A"]})

        # 缺牌筛选：已获得的压暗，未获得的点亮高亮，位置控件仍保持可见
        page._on_filter_changed(1)
        self.assertEqual(page._filter, FILTER_MISSING)
        self.assertTrue(page._special_widgets["box"]._dimmed)
        self.assertFalse(page._special_widgets["box"]._missing_hl)
        self.assertFalse(page._special_widgets["joker_big"]._dimmed)
        self.assertTrue(page._special_widgets["joker_big"]._missing_hl)
        self.assertTrue(page._poker_widgets["spade_A"]._dimmed)
        self.assertFalse(page._poker_widgets["heart_A"]._dimmed)
        self.assertTrue(page._poker_widgets["heart_A"]._missing_hl)

        # 已收筛选
        page._on_filter_changed(2)
        self.assertEqual(page._filter, FILTER_OWNED)
        self.assertFalse(page._special_widgets["box"]._dimmed)
        self.assertTrue(page._special_widgets["joker_big"]._dimmed)

        # 回到全部 + 地图高亮长弓溪谷（仅四张 A 不压暗）
        page._on_filter_changed(0)
        self.assertEqual(page._filter, FILTER_ALL)
        QTest.mouseClick(page._map_pills["layali"], QtCore.Qt.MouseButton.LeftButton)
        self.assertFalse(page._poker_widgets["spade_A"]._dimmed)
        self.assertTrue(page._poker_widgets["spade_2"]._dimmed)
        self.assertTrue(page._special_widgets["box"]._dimmed)

        # 再次点击取消地图高亮
        QTest.mouseClick(page._map_pills["layali"], QtCore.Qt.MouseButton.LeftButton)
        self.assertFalse(page._poker_widgets["spade_2"]._dimmed)

    def test_complete_celebration_triggers_once(self):
        almost = sorted(ALL_IDS - {"box"})
        page, _, island = self._make_page({"owned_normal": almost})
        self.assertEqual(island.activities, [])

        QTest.mouseClick(page._special_widgets["box"], QtCore.Qt.MouseButton.LeftButton)
        self.assertEqual(len(island.activities), 1)
        self.assertIn("55/55", island.activities[0][1])

    def test_offscreen_render_both_themes(self):
        page, _, _ = self._make_page({"owned_normal": ["box", "joker_big", "spade_A", "heart_K", "club_7"]})
        old_mode = theme.mode
        try:
            for mode in ("dark", "light"):
                theme.set_mode(mode)
                pix = page.grab()
                self.assertFalse(pix.isNull())
                self.assertEqual(pix.width(), 616)
                self.assertEqual(pix.height(), page.height)
            # 炫彩模式 + 精装闪卡渲染冒烟（深浅两套）
            page._on_deck_changed(1)
            page.store.toggle("joker_small")
            page.store.toggle("spade_A")
            page._on_toggle_fancy()
            self.assertTrue(page.store.fancy)
            for mode in ("dark", "light"):
                theme.set_mode(mode)
                pix_fancy = page.grab()
                self.assertFalse(pix_fancy.isNull())
        finally:
            theme.set_mode(old_mode)

    def test_fancy_hover_links_map_pill(self):
        page, _, _ = self._make_page({"owned_normal": ["spade_A"]})
        # 标准模式不联动
        page._on_card_hovered("layali")
        self.assertFalse(page._map_pills["layali"]._linked)
        # 切到精装闪卡模式后悬停联动地图胶囊
        page._on_toggle_fancy()
        page._on_card_hovered("layali")
        self.assertTrue(page._map_pills["layali"]._linked)
        self.assertFalse(page._map_pills["dam"]._linked)
        page._on_card_hovered("")
        self.assertFalse(page._map_pills["layali"]._linked)

    def test_gunsmith_view_filter_import_and_render(self):
        cache = {
            "source": "sjz.one",
            "fetched_at": 1798765432,
            "items": [
                {
                    "id": "1",
                    "weapon": "M7战斗步枪",
                    "category": "步枪",
                    "title": "轻语红点满改M7",
                    "summary": "全距离作战",
                    "guide": "压枪直下",
                    "code": "M7战斗步枪-烽火地带-6M0U20C03HHJQHM5DHM1M",
                    "scene": "绝密",
                },
                {
                    "id": "2",
                    "weapon": "Vector冲锋枪",
                    "category": "冲锋枪",
                    "title": "短剑腰射",
                    "summary": "室内爆发",
                    "guide": "",
                    "code": "Vector冲锋枪-烽火地带-6M0UAAAA1111222233334",
                    "scene": "机密",
                },
            ],
        }
        page, _, _ = self._make_page({"gunsmith_cache": cache})
        page._tab_seg.set_index(3)
        page._on_tab_changed(3)
        gv = page._gun_view
        self.assertEqual(len(gv._cards), 2)

        # 按分类过滤
        gv._on_cat_changed("冲锋枪")
        self.assertEqual(len(gv._cards), 1)
        self.assertEqual(gv._cards[0].item["weapon"], "Vector冲锋枪")

        # 恢复全部 + 关键词过滤
        gv._on_cat_changed("all")
        gv._search.setText("M7")
        self.assertEqual(len(gv._cards), 1)

        # 真实鼠标点击卡片中心 → 复制改枪码并亮起已复制反馈
        card = gv._cards[0]
        card.resize(280, 86)
        QTest.mouseClick(card, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(100, 50))
        self.assertTrue(card._copied)
        self.assertEqual(
            QtWidgets.QApplication.clipboard().text(),
            "M7战斗步枪-烽火地带-6M0U20C03HHJQHM5DHM1M",
        )

        # 真实鼠标点击右上星标热区 → 收藏到「我的」
        QTest.mouseClick(card, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(264, 16))
        self.assertTrue(page.store.has_my_gunsmith("M7战斗步枪-烽火地带-6M0U20C03HHJQHM5DHM1M"))
        gv._search.setText("")

        # 文本导入并自动切到「我的」（加上前面星标收藏的 M7，共 2 条，新导入排首位）
        added = gv.import_text("主力AK：AKM突击步枪-烽火地带-6M0UBBBB1111222233335")
        self.assertEqual(added, 1)
        self.assertEqual(gv._mode, "mine")
        self.assertEqual(len(gv._cards), 2)
        self.assertEqual(gv._cards[0].item["title"], "主力AK")

        # 双主题 + 精装闪卡离屏渲染冒烟
        old_mode = theme.mode
        try:
            for mode in ("dark", "light"):
                theme.set_mode(mode)
                pix = page.grab()
                self.assertFalse(pix.isNull())
            page._on_toggle_fancy()
            pix_fancy = page.grab()
            self.assertFalse(pix_fancy.isNull())
        finally:
            theme.set_mode(old_mode)


if __name__ == "__main__":
    unittest.main()
