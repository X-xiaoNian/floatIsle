# -*- coding: utf-8 -*-
"""Agent 页的布局、筛选、刷新节流与生命周期契约。

页面跟 Service 之间只认一个 `refresh(on_done)` 接口，所以这里全部用假 Service：
不读真实用户目录、不起后台线程、不依赖 `floatisle.live` 的任何东西。

几个容易写错、写错了又不会报错的点，每个都有对应用例：

* `_refresh_gap()` 的三值语义 —— `0` 是「只手动刷」，`<0` / 非数字 / 缺失回退 60；
* `close()` 之后迟到的 `_render` 不能再碰控件（那时 C++ 对象已经不可靠）；
* 空态五种文案的优先级，尤其是「没有启用任何 Provider」要压过其它分支。
"""

from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "plugins" / "agent_page"
HAVE_PLUGIN = (PLUGIN_DIR / "__init__.py").is_file()
if HAVE_PLUGIN and str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.core.config import cfg
from floatisle.services.agent.model import (
    STATUS_ACTIVE,
    STATUS_COMPLETED,
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_UNKNOWN,
    AgentSession,
    AgentUsage,
)
from floatisle.services.agent.providers import ScanResult
from floatisle.services.agent.service import RoundResult
import plugins.agent_page.page as agent_page
from plugins.agent_page.page import AgentPage, _ROW_H, _rel_time
from floatisle.ui.pages.home import ACTIONS, PAGE_ACTIONS
from floatisle.ui.theme import G, theme


def _session(sid, *, status=STATUS_IDLE, updated=1764736200000, title="会话",
             provider="claude", tokens=None, on_disk=True):
    usage = AgentUsage(total_tokens=tokens, source="native") if tokens is not None else None
    return AgentSession(id=sid, provider_id=provider, title=title, status=status,
                        updated_at=updated, usage=usage, on_disk=on_disk)


class FakeService:
    """假 Service：只记调用次数，回调可以手动触发。"""

    def __init__(self):
        self.calls = 0
        self.closed = 0
        self.accept = True
        self.enabled_list = ["claude"]
        self.last_on_done = None

    def enabled(self):
        return list(self.enabled_list)

    def refresh(self, on_done) -> bool:
        self.calls += 1
        self.last_on_done = on_done
        return self.accept

    def close(self):
        self.closed += 1

    @staticmethod
    def sort(sessions):
        return sorted(sessions, key=lambda s: (s.status != STATUS_ACTIVE, -s.updated_at))


def _round(results, expected=None):
    return RoundResult(gen=1, expected=len(results) if expected is None else expected,
                       results=list(results), finished=True)


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self._cfg = patch.dict(cfg.data, {"agent": {"enabled": ["claude"],
                                                    "refresh_s": 60,
                                                    "max_sessions": 60}})
        self._cfg.start()
        self.addCleanup(self._cfg.stop)
        self._save = patch.object(cfg, "save")
        self._save.start()
        self.addCleanup(self._save.stop)

        self.page = AgentPage(None)
        self.svc = FakeService()
        self.page.service = self.svc
        self.addCleanup(self.page.deleteLater)

    def render(self, sessions, *, errors=None, installed=True, expected=None):
        results = [ScanResult(provider_id="claude", sessions=list(sessions),
                              installed=installed, ok=not errors,
                              error=errors or "")]
        self.page._render(_round(results, expected=expected))
        return results


# ---------------------------------------------------------------- 页面基本契约
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class BaseTests(_Base):
    def test_identity(self):
        self.assertEqual((self.page.key, self.page.glyph, self.page.title),
                         ("agent", G.CPU, "Agent"))
        self.assertEqual(self.page.height, 620)

    def test_preferred_height(self):
        self.assertEqual(self.page.preferred_height(), 620)

    def test_launcher_uses_agent_action(self):
        self.assertIn("usage", ACTIONS)
        self.assertEqual(ACTIONS["usage"][0], "Agent")
        self.assertEqual(PAGE_ACTIONS["usage"], "agent")


# ---------------------------------------------------------------- Provider 筛选
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class FilterTests(_Base):
    """筛选维度按视觉稿改成 Provider（全部 / Claude Code / DeepSeek Harness / Cursor）。

    状态不再占筛选位，改成每张卡片上的徽标 —— 五种状态在一屏里一眼可见，
    比先切筛选再看更省一次点击。
    """

    def setUp(self):
        super().setUp()
        self.render([
            _session("a", status=STATUS_ACTIVE, provider="claude"),
            _session("b", status=STATUS_IDLE, provider="dsh"),
            _session("c", status=STATUS_COMPLETED, provider="claude"),
            _session("e", status=STATUS_ERROR, provider="dsh"),
            _session("u", status=STATUS_UNKNOWN, provider="claude"),
        ])

    def _ids(self):
        return [s.id for s in self.page._visible()]

    def test_all(self):
        self.page._on_filter(0)
        self.assertEqual(sorted(self._ids()), ["a", "b", "c", "e", "u"])

    def test_claude_only(self):
        self.page._on_filter(1)
        self.assertEqual(sorted(self._ids()), ["a", "c", "u"])

    def test_dsh_only(self):
        self.page._on_filter(2)
        self.assertEqual(sorted(self._ids()), ["b", "e"])

    def test_cursor_chip_exists_and_filters(self):
        self.page._on_filter(3)              # 第四枚胶囊 = Cursor
        self.assertEqual(self.page._visible(), [])
        self.render([_session("g", status=STATUS_IDLE, provider="cursor",
                              title="Greeting conversation")])
        self.page._on_filter(3)
        self.assertEqual([s.id for s in self.page._visible()], ["g"])

    def test_same_index_is_noop(self):
        """点当前已选中的分段不该重排、不该丢选中项。"""
        self.page._on_filter(1)
        picked = self.page._selected_id
        self.page._on_filter(1)
        self.assertEqual(self.page._selected_id, picked)

    def test_empty_after_filter(self):
        self.render([_session("b", status=STATUS_IDLE, provider="claude")])
        self.page._on_filter(2)              # 只看 dsh，但一条都没有
        self.assertEqual(self.page._visible(), [])
        self.assertEqual(self.page.lst.empty, "没有符合条件的会话")


# ---------------------------------------------------------------- 搜索与排序
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class SearchSortTests(_Base):
    def setUp(self):
        super().setUp()
        self.render([
            _session("a", title="重构 Agent 页面", provider="claude"),
            _session("b", title="修复配置加载", provider="dsh"),
            _session("c", title="分析数据采集", provider="claude"),
        ])

    def _ids(self):
        return [s.id for s in self.page._visible()]

    def test_search_matches_title(self):
        self.page.search.setText("重构")
        self.assertEqual(self._ids(), ["a"])

    def test_search_is_case_insensitive(self):
        self.page._sessions[0].title = "Refactor Agent"
        self.page.search.setText("refactor")
        self.assertEqual(self._ids(), ["a"])

    def test_search_matches_project(self):
        self.page._sessions[1].project_path = "floatisle"
        self.page.search.setText("floatisle")
        self.assertEqual(self._ids(), ["b"])

    def test_search_blank_restores_all(self):
        self.page.search.setText("重构")
        self.page.search.setText("")
        self.assertEqual(len(self._ids()), 3)

    def test_sort_by_name(self):
        self.page._on_sort(1)
        # 按码位排：修(4FEE) < 分(5206) < 重(91CD)
        self.assertEqual(self._ids(), ["b", "c", "a"])

    def test_sort_back_to_recent(self):
        self.page._on_sort(1)
        self.page._on_sort(0)
        self.assertEqual(len(self._ids()), 3)


# ---------------------------------------------------------------- 选中与详情
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class SelectTests(_Base):
    def setUp(self):
        super().setUp()
        self.render([
            _session("a", title="甲", updated=2000),
            _session("b", title="乙", updated=1000),
        ])

    def test_first_row_selected_by_default(self):
        self.assertEqual(self.page._selected_id, "a")
        self.assertIsNotNone(self.page.detail.session)

    def test_pick_switches_detail(self):
        self.page._on_pick(self.page._sessions[1])
        self.assertEqual(self.page._selected_id, "b")
        self.assertEqual(self.page.detail.session.id, "b")

    def test_selection_survives_resort(self):
        self.page._on_pick(self.page._sessions[1])
        self.page._on_sort(1)
        self.assertEqual(self.page._selected_id, "b")

    def test_selection_falls_back_when_filtered_out(self):
        self.page._on_pick(self.page._sessions[1])       # 选中 dsh 那条
        self.page._sessions[1].provider_id = "dsh"
        self.page._on_filter(1)                          # 只看 claude
        self.assertEqual(self.page._selected_id, "a")

    def test_detail_blank_when_no_rows(self):
        self.render([])
        self.assertEqual(self.page._selected_id, "")
        self.assertIsNone(self.page.detail.session)


# ---------------------------------------------------------------- 详情操作
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class DetailActionTests(_Base):
    def setUp(self):
        super().setUp()
        row = _session("a", title="甲")
        row.working_directory = r"D:\wisland-src"
        row.metadata = {"raw_id": "abcdef01-2345-6789-abcd-ef0123456789"}
        self.render([row])

    def test_copy_session_id_uses_raw_id(self):
        self.page._on_action("copy_id")
        text = QtWidgets.QApplication.clipboard().text()
        self.assertEqual(text, "abcdef01-2345-6789-abcd-ef0123456789")

    def test_copy_working_directory(self):
        self.page._on_action("copy_dir")
        self.assertEqual(QtWidgets.QApplication.clipboard().text(), r"D:\wisland-src")

    def test_open_missing_directory_reports(self):
        with patch("plugins.agent_page.page.os.path.isdir", return_value=False), \
                patch("plugins.agent_page.page.bg.launch") as launch:
            self.page._on_action("open_dir")
        launch.assert_not_called()
        self.assertIn("目录不存在", self.page.status.text())

    def test_open_existing_directory_launches(self):
        with patch("plugins.agent_page.page.os.path.isdir", return_value=True), \
                patch("plugins.agent_page.page.bg.launch") as launch:
            self.page._on_action("open_dir")
        launch.assert_called_once_with(r"D:\wisland-src")

    def test_short_id_truncates(self):
        from plugins.agent_page.page import _short_id
        self.assertEqual(_short_id("abc"), "abc")
        self.assertTrue(_short_id("abcdef01-2345-6789-abcd-ef0123456789").startswith("abcdef01…"))


# ---------------------------------------------------------------- 详情折叠
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class LayoutTests(_Base):
    """详情是滑出层：默认收起；点会话展开；窄宽度下变成「一次只看一块」。

    不能用 `resize()` —— 页面里有布局，Qt 会把尺寸夹回 `minimumSizeHint`，
    在离屏环境里根本到不了 400。直接投递 resize 事件才测得到分支。
    """

    def _resize(self, width):
        self.page.resizeEvent(QtGui.QResizeEvent(QtCore.QSize(width, 570),
                                                 self.page.size()))

    def test_detail_hidden_by_default(self):
        self._resize(616)
        self.assertFalse(self.page._narrow)
        self.assertTrue(self.page.detail.isHidden())

    def test_pick_opens_detail(self):
        self._resize(616)
        self.render([_session("a"), _session("b", updated=1764736300000)])
        self.page._on_pick(self.page.lst.rows[0])
        self.assertFalse(self.page.detail.isHidden())

    def test_second_pick_closes_detail(self):
        self._resize(616)
        self.render([_session("a")])
        self.page._on_pick(self.page.lst.rows[0])
        self.page._on_pick(self.page.lst.rows[0])
        self.assertTrue(self.page.detail.isHidden())

    def test_close_action_collapses(self):
        self._resize(616)
        self.render([_session("a")])
        self.page._on_pick(self.page.lst.rows[0])
        self.page._on_action("close")
        self.assertTrue(self.page.detail.isHidden())

    def test_narrow_hides_list_while_detail_open(self):
        """窄宽度放不下双栏，所以点开会话时整块换成详情。"""
        self.render([_session("a")])
        self.page._on_pick(self.page.lst.rows[0])
        self._resize(400)
        self.assertTrue(self.page._narrow)
        self.assertFalse(self.page.detail.isHidden())
        self.assertTrue(self.page.scroll.isHidden())

    def test_narrow_shows_list_when_detail_closed(self):
        self._resize(400)
        self.assertTrue(self.page._narrow)
        self.assertTrue(self.page.detail.isHidden())
        self.assertFalse(self.page.scroll.isHidden())


# ---------------------------------------------------------------- 刷新节流
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class GapTests(_Base):
    def test_gap_default_when_missing(self):
        cfg.data["agent"].pop("refresh_s", None)
        self.assertEqual(self.page._refresh_gap(), 60)

    def test_gap_zero_means_manual_only(self):
        cfg.set("agent.refresh_s", 0, save=False)
        self.page.on_show()
        self.page.on_show()
        self.assertEqual(self.svc.calls, 0)

    def test_gap_zero_still_allows_manual(self):
        cfg.set("agent.refresh_s", 0, save=False)
        self.page.refresh()
        self.assertEqual(self.svc.calls, 1)

    def test_gap_negative_falls_back_to_60(self):
        cfg.set("agent.refresh_s", -5, save=False)
        self.assertEqual(self.page._refresh_gap(), 60)

    def test_gap_nonnumeric_falls_back_to_60(self):
        cfg.set("agent.refresh_s", "abc", save=False)
        self.assertEqual(self.page._refresh_gap(), 60)

    def test_on_show_throttles(self):
        cfg.set("agent.refresh_s", 60, save=False)
        self.page.on_show()
        self.page._render(_round([]))        # 记下 _updated
        self.page.on_show()                  # 立刻再来一次：被节流
        self.assertEqual(self.svc.calls, 1)

    def test_on_show_refreshes_after_gap(self):
        cfg.set("agent.refresh_s", 1, save=False)
        self.page.on_show()
        self.page._render(_round([]))
        self.page._updated = time.monotonic() - 5
        self.page.on_show()
        self.assertEqual(self.svc.calls, 2)

    def test_busy_blocks_refresh(self):
        self.page._busy = True
        self.page.refresh()
        self.assertEqual(self.svc.calls, 0)

    def test_rejected_refresh_keeps_ui_idle(self):
        self.svc.accept = False
        self.page.refresh()
        self.assertFalse(self.page._busy)


# ---------------------------------------------------------------- 渲染
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class RenderTests(_Base):
    def test_refresh_disables_button_until_render(self):
        self.page.refresh()
        self.assertFalse(self.page.refresh_btn.isEnabled())
        self.page._render(_round([]))
        self.assertTrue(self.page.refresh_btn.isEnabled())

    def test_max_sessions_truncates(self):
        cfg.set("agent.max_sessions", 3, save=False)
        self.render([_session("s%d" % i, updated=1000 + i) for i in range(10)])
        self.assertEqual(len(self.page._visible()), 3)

    def test_max_sessions_garbage_falls_back(self):
        cfg.set("agent.max_sessions", "x", save=False)
        self.render([_session("s%d" % i) for i in range(3)])
        self.assertEqual(len(self.page._visible()), 3)

    def test_max_sessions_zero_is_not_sixty(self):
        """0 是「只留一条」的显式意图，不能被 `or 60` 悄悄换成 60。"""
        cfg.set("agent.max_sessions", 0, save=False)
        self.render([_session("s%d" % i) for i in range(5)])
        self.assertEqual(len(self.page._visible()), 1)

    def test_truncation_keeps_each_provider(self):
        """实测坑：81 条里 79 条是 DSH，Claude 那 2 条全被切掉，
        页面上看起来像根本不支持 Claude。截断时每家至少留一条。"""
        cfg.set("agent.max_sessions", 5, save=False)
        rows = [_session("d%d" % i, provider="dsh", updated=1000 + i) for i in range(20)]
        rows.append(_session("c0", provider="claude", updated=10))
        self.render(rows)
        visible = self.page._visible()
        self.assertEqual(len(visible), 5)
        self.assertEqual({s.provider_id for s in visible}, {"claude", "dsh"})

    def test_truncation_keeps_rank_order(self):
        """保住每家一条之后，整体仍要按「运行中优先 + 最近活动」排。"""
        cfg.set("agent.max_sessions", 3, save=False)
        rows = [_session("d%d" % i, provider="dsh", updated=1000 + i) for i in range(10)]
        rows.append(_session("c0", provider="claude", updated=10))
        self.render(rows)
        visible = self.page._visible()
        self.assertEqual(visible[0].id, "d9")
        self.assertEqual(visible[1].id, "d8")
        self.assertEqual(visible[2].id, "c0")

    def test_error_line_shows_friendly_text(self):
        self.render([], errors="没有读取权限")
        self.assertEqual(self.page.status.text(), "Claude 没有读取权限")
        self.assertFalse(self.page.status.isHidden())

    def test_error_line_hidden_on_success(self):
        self.render([_session("a")])
        self.assertTrue(self.page.status.isHidden())

    def test_sorted_after_render(self):
        self.render([_session("old", updated=100), _session("new", updated=900)])
        self.assertEqual([s.id for s in self.page._sessions], ["new", "old"])

    def test_rows_height_follows_count(self):
        self.render([_session("s%d" % i) for i in range(4)])
        self.assertEqual(self.page.lst.height(), int(round(4 * _ROW_H)))

    def test_theme_switch_does_not_crash(self):
        self.render([_session("a")])
        old = theme.pal_name
        try:
            for name in ("light", "dark"):
                theme._apply(name)
                self.page.lst.repaint()
        finally:
            theme._apply(old or "dark")


# ---------------------------------------------------------------- 空态
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class EmptyStateTests(_Base):
    def test_disabled_provider_wins(self):
        self.svc.enabled_list = []
        self.render([], installed=False)
        self.assertEqual(self.page.lst.empty, "没有启用任何 Provider，请到设置页开启")

    def test_nothing_installed(self):
        self.render([], installed=False)
        self.assertEqual(self.page.lst.empty,
                         "没有检测到 Claude Code / DeepSeek Harness / Cursor")

    def test_no_sessions_yet(self):
        self.render([])
        self.assertEqual(self.page.lst.empty, "还没有会话记录")

    def test_all_failed(self):
        self.render([], errors="读取失败")
        self.assertEqual(self.page.lst.empty, "读取失败")

    def test_filter_empty_text(self):
        self.render([_session("b", status=STATUS_IDLE, provider="claude")])
        self.page._on_filter(2)                  # 只看 DeepSeek Harness
        self.assertEqual(self.page.lst.empty, "没有符合条件的会话")


# ---------------------------------------------------------------- 生命周期
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class LifecycleTests(_Base):
    def test_close_returns_true(self):
        self.assertTrue(self.page.close())

    def test_close_is_idempotent(self):
        self.assertTrue(self.page.close())
        self.assertTrue(self.page.close())
        self.assertTrue(self.page.close())
        self.assertEqual(self.svc.closed, 1)

    def test_close_closes_service(self):
        self.page.close()
        self.assertEqual(self.svc.closed, 1)

    def test_render_after_close_is_noop(self):
        self.page.close()
        self.page._render(_round([ScanResult(provider_id="claude",
                                             sessions=[_session("a")])]))
        self.assertEqual(self.page._sessions, [])

    def test_refresh_after_close_is_noop(self):
        self.page.close()
        self.page.refresh()
        self.assertEqual(self.svc.calls, 0)

    def test_destroyed_signal_closes_service(self):
        self.page.destroyed.emit()
        self.assertEqual(self.svc.closed, 1)
        self.assertFalse(self.page._alive)


# ---------------------------------------------------------------- 时间与行高
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class RelTimeTests(unittest.TestCase):
    NOW = 1764742800000

    def test_zero_is_blank(self):
        self.assertEqual(_rel_time(0, self.NOW), "")

    def test_just_now(self):
        self.assertEqual(_rel_time(self.NOW - 5_000, self.NOW), "刚刚")

    def test_minutes(self):
        self.assertEqual(_rel_time(self.NOW - 5 * 60_000, self.NOW), "5 分钟前")

    def test_hours(self):
        self.assertEqual(_rel_time(self.NOW - 3 * 3_600_000, self.NOW), "3 小时前")

    def test_days(self):
        self.assertEqual(_rel_time(self.NOW - 2 * 86_400_000, self.NOW), "2 天前")

    def test_future_is_blank(self):
        self.assertEqual(_rel_time(self.NOW + 120_000, self.NOW), "")

    def test_old_uses_month_day(self):
        self.assertRegex(_rel_time(self.NOW - 40 * 86_400_000, self.NOW), r"^\d\d-\d\d$")


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class ListHitTests(_Base):
    def test_row_at_maps_y_to_index(self):
        self.render([_session("s%d" % i) for i in range(3)])
        self.assertEqual(self.page.lst._row_at(0), 0)
        self.assertEqual(self.page.lst._row_at(_ROW_H + 6), 1)
        self.assertEqual(self.page.lst._row_at(_ROW_H * 2 + 6), 2)
        self.assertEqual(self.page.lst._row_at(-1), -1)
        self.assertEqual(self.page.lst._row_at(10_000), -1)

    def test_empty_list_has_one_row_height(self):
        self.render([])
        self.assertEqual(self.page.lst.height(), int(round(_ROW_H)))


# ---------------------------------------------------------------- G3.2 capabilities
@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class CapabilityTests(_Base):
    """G3.2：详情面板按 manifest 的 can_open 门控「打开会话」，全名走 manifest。"""

    def _meta_detail(self, meta):
        d = self.page.detail
        d.meta_of = (lambda pid: meta.get(pid)) if meta is not None else None
        return d

    def _s(self, pid):
        return _session(f"{pid}:1", provider=pid)

    def test_fallback_without_meta_keeps_claude_dsh(self):
        d = self._meta_detail(None)                # 假 Service：没有 provider_meta
        self.assertTrue(d.can_open(self._s("claude")))
        self.assertTrue(d.can_open(self._s("dsh")))
        self.assertFalse(d.can_open(self._s("cursor")))

    def test_manifest_gates_open(self):
        d = self._meta_detail({"claude": {"can_open": True, "name": "Claude Code"},
                               "cursor": {"can_open": False, "name": "Cursor"}})
        self.assertTrue(d.can_open(self._s("claude")))
        self.assertFalse(d.can_open(self._s("cursor")))

    def test_manifest_missing_pid_falls_back_to_whitelist(self):
        d = self._meta_detail({"claude": {"can_open": True, "name": "C"}})
        self.assertTrue(d.can_open(self._s("dsh")))     # manifest 查不到 → 旧白名单

    def test_provider_name_prefers_manifest(self):
        d = self._meta_detail({"cursor": {"can_open": False, "name": "Cursor"}})
        self.assertEqual(d.provider_name("cursor"), "Cursor")
        self.assertEqual(d.provider_name("zzz"), "zzz")  # 双层都未知：原样回落

    def test_page_meta_of_forwards_to_service(self):
        calls = []

        class MetaSvc(FakeService):
            def provider_meta(self, pid):
                calls.append(pid)
                return {"id": pid, "can_open": pid == "claude"}

        self.page.service = MetaSvc()
        self.assertEqual(self.page._meta_of("claude"), {"id": "claude", "can_open": True})
        self.assertEqual(calls, ["claude"])

    def test_open_action_blocked_when_not_capable(self):
        d = self.page.detail
        d.meta_of = lambda pid: {"can_open": False, "name": "Cursor"}
        self.render([self._s("cursor")])
        self.page._on_pick(self.page._sessions[0])
        with patch.object(agent_page, "_open_session",
                          return_value=(True, "不该被调")) as fake_open:
            self.page._on_action("open_session")
        fake_open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
