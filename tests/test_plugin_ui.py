# -*- coding: utf-8 -*-
"""P6 外部插件体验：发现 / 元信息回退 / 四层状态区分 / 诊断 / 重扫 / 主题可读。

施工单 §9 的十一条测试全在这里（`docs/插件系统/施工单-P6-外部插件体验.md`）：
1. 外部单文件插件显示；2. 包目录插件显示；3. 无 manifest 时回退；
4. manifest 错误时列表仍可用；5. 未启用插件的元信息展示不 import；
6. 启用状态与加载状态区分；7. 重启生效提示；8. 依赖 / 导入 / setup 失败诊断；
9. 手动重扫只更新列表、不执行代码；10. 八套色板下状态行可读；
11. 现有插件开关无回归。

状态全部由真实簿记推出，所以这里一律走**真 `PluginManager`**（不用万能桩）——
`test_settings_page.py` 的 `_AnyObj` 会把 `plugin_dirs()` 变成不可迭代的桩对象。
"""
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtGui, QtWidgets  # noqa: E402

from floatisle.core import plugdeps  # noqa: E402
from floatisle.core.config import cfg  # noqa: E402
from floatisle.core.plugin import (  # noqa: E402
    STAGE_DEPS, STAGE_IMPORT, STAGE_METADATA, STAGE_SETUP, STAGE_START,
    UI_BLOCKED_DEPS, UI_BLOCKED_META, UI_DISABLED, UI_FAILED, UI_LOADED,
    UI_PENDING, UI_RUNNING_DISABLED, UI_STARTED, UI_STATUS_LABELS, UI_STOPPED, plugin_status,
)
from floatisle.core.plugin import PluginManager  # noqa: E402
from floatisle.ui.pages.settings import SettingsPage, Switch  # noqa: E402
from floatisle.ui.theme import PALETTES, theme  # noqa: E402
from floatisle.ui.widgets import Label, PillButton  # noqa: E402

# 落一个 flag 文件当「入口代码执行过」的 sentinel：读目录不会碰它。
PLAIN = '''
from pathlib import Path

Path(__file__).with_suffix(".flag").write_text("ran", encoding="utf-8")
title = "示例插件"
description = "外部目录里的最小插件"


def setup(ctx):
    return []
'''

BROKEN = '''
raise RuntimeError("模块级就炸了")
'''

BAD_SETUP = '''
def setup(ctx):
    raise RuntimeError("setup 炸了")
'''

# setup 成功（页面留在了列表里）、on_start 抛错：本进程仍持有已加载资源。
BAD_START = '''
from pathlib import Path

from floatisle.ui.pages.base import Page


class KeptPage(Page):
    key = "kept"
    glyph = "K"
    title = "留下的页面"
    height = 80


def setup(ctx):
    return [KeptPage(ctx)]


def on_start(ctx):
    raise RuntimeError("on_start 炸了")
'''

DIR_INIT = '''
from pathlib import Path

Path(__file__).with_name("entry.flag").write_text("ran", encoding="utf-8")
title = "包目录插件"


def setup(ctx):
    return []
'''


class _Ctx:
    """插件管理器要的最小宿主：`log`（P1 门面）、事件与任务总线都按需懒建。"""

    def __init__(self):
        self.seen = []
        self.host_marker = "host-ok"
        self.hook_log = []


class _PageCtx(_Ctx):
    """设置页的 ctx：除 `plugins` 之外一律返回空桩（同 test_settings_page）。"""

    def __getattr__(self, name):
        v = _Noop()
        object.__setattr__(self, name, v)
        return v

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)


class _Noop:
    def __getattr__(self, name):
        v = _Noop()
        object.__setattr__(self, name, v)
        return v

    def __call__(self, *a, **k):
        return ""

    def __bool__(self):
        return False


class PluginListTests(unittest.TestCase):
    """§9 1–4：发现结果怎么显示，元信息坏了列表也不能塌。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, plugins={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.builtin = Path(self._tmp.name) / "builtin"
        self.external = Path(self._tmp.name) / "data_plugins"
        self.builtin.mkdir()

    # ---------------------------------------------------------------- 工具
    def mgr(self):
        pm = PluginManager(_Ctx(), builtin_dir=self.builtin, external_dir=self.external,
                           env=plugdeps.Env("3.12.10", {}))
        self.addCleanup(pm.stop_all)
        return pm

    @staticmethod
    def _put(base: Path, name: str, src: str):
        base.mkdir(parents=True, exist_ok=True)
        (base / f"{name}.py").write_text(src, encoding="utf-8")

    @staticmethod
    def _meta(base: Path, name: str, meta: dict):
        base.mkdir(parents=True, exist_ok=True)
        (base / f"{name}.json").write_text(json.dumps(meta, ensure_ascii=False),
                                           encoding="utf-8")

    @staticmethod
    def _put_dir(base: Path, name: str, src: str, meta: dict | None = None):
        pkg = base / name
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text(src, encoding="utf-8")
        if meta is not None:
            (pkg / "plugin.json").write_text(json.dumps(meta, ensure_ascii=False),
                                             encoding="utf-8")

    def _flag(self, base: Path, name: str) -> Path:
        return base / f"{name}.flag"

    def _one(self, pm, name):
        infos = [i for i in pm.list_all() if i["name"] == name]
        self.assertEqual(len(infos), 1, f"{name} 应该只出现一次")
        return infos[0]

    # ---------------------------------------------------------------- 1
    def test_external_single_file_is_listed(self):
        self._put(self.external, "hello", PLAIN)
        info = self._one(self.mgr(), "hello")
        self.assertEqual(info["kind"], "file")
        self.assertFalse(info["builtin"], "外部目录的插件不是内置")
        self.assertTrue(info["path"].endswith("hello.py"))
        self.assertFalse(info["enabled"])
        self.assertEqual(info["status"], UI_DISABLED)          # 开关没开就不参与加载
        self.assertEqual(info["status_label"], "未启用")
        # 未启用不 import，标题只能回退文件名（元信息展示不得靠导入）
        self.assertEqual(info["title"], "hello")
        self.assertEqual(info["description"], "")
        self.assertFalse(self._flag(self.external, "hello").exists())

    def test_external_package_directory_is_listed(self):
        self._put_dir(self.external, "pkgplug", DIR_INIT)
        info = self._one(self.mgr(), "pkgplug")
        self.assertEqual(info["kind"], "dir")
        self.assertTrue(info["path"].endswith("pkgplug"))
        self.assertFalse(self._flag(self.external, "pkgplug").exists())

    def test_builtin_and_external_both_listed(self):
        self._put(self.builtin, "inner", PLAIN)
        self._put(self.external, "outer", PLAIN)
        pm = self.mgr()
        names = [i["name"] for i in pm.list_all()]
        self.assertEqual(names, ["inner", "outer"])           # 按名排序
        self.assertTrue(self._one(pm, "inner")["builtin"])
        self.assertFalse(self._one(pm, "outer")["builtin"])

    def test_plugin_dirs_external_first_with_labels(self):
        dirs = self.mgr().plugin_dirs()
        self.assertEqual([d["label"] for d in dirs], ["自写插件", "内置插件"])
        self.assertEqual(Path(dirs[0]["path"]), self.external)
        self.assertEqual(Path(dirs[1]["path"]), self.builtin)
        self.assertFalse(dirs[0]["exists"], "外部目录还没建，界面要标「还没创建」")

    # ---------------------------------------------------------------- 3
    def test_missing_manifest_falls_back_quietly(self):
        self._put(self.external, "hello", PLAIN)
        info = self._one(self.mgr(), "hello")
        self.assertEqual(info["manifest_problem"], "", "没有 plugin.json 不是错误")
        self.assertEqual(info["dependency_mode"], "")
        self.assertEqual(info["dependency_status"], "")
        self.assertEqual(info["version"], "")

    def test_manifest_supplies_title_and_version_without_import(self):
        self._put(self.external, "hello", PLAIN)
        self._meta(self.external, "hello", {"name": "声明里的名字", "version": "1.4.2",
                                            "dependency_mode": "shared"})
        info = self._one(self.mgr(), "hello")
        self.assertEqual(info["title"], "声明里的名字")
        self.assertEqual(info["version"], "1.4.2")
        self.assertEqual(info["dependency_mode"], "shared")
        self.assertTrue(info["dependency_mode_supported"])
        self.assertFalse(self._flag(self.external, "hello").exists())   # 仍然零执行

    # ---------------------------------------------------------------- 4
    def test_broken_manifest_does_not_break_the_list(self):
        self._put(self.external, "broken", PLAIN)
        (self.external / "broken.json").write_text("{不是 JSON", encoding="utf-8")
        self._put(self.external, "good", PLAIN)
        pm = self.mgr()
        bad = self._one(pm, "broken")
        self.assertEqual(bad["status"], UI_BLOCKED_META)
        self.assertEqual(bad["status_label"], "元信息错误")
        self.assertIn("不是合法 JSON", bad["manifest_problem"])
        self.assertEqual(bad["stage"], "")                    # 没参与加载，无生命周期阶段
        # 同目录的另一个插件照常列出，列表没有整体崩掉
        good = self._one(pm, "good")
        self.assertEqual(good["status"], UI_DISABLED)
        self.assertEqual(good["manifest_problem"], "")
        self.assertEqual(len(pm.list_all()), 2)
        self.assertFalse(self._flag(self.external, "broken").exists())

    def test_bad_field_reports_first_problem_only(self):
        self._put(self.external, "hello", PLAIN)
        self._meta(self.external, "hello", {"id": "other", "version": "x"})
        info = self._one(self.mgr(), "hello")
        self.assertEqual(info["status"], UI_BLOCKED_META)
        self.assertIn("必须与插件名", info["manifest_problem"])
        self.assertEqual(info["version"], "x")                # meta 仍带出来供展示


class PluginLoadStateTests(unittest.TestCase):
    """§9 5–8：开关、加载结果、失败阶段三者不能互相冒充。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, plugins={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.builtin = Path(self._tmp.name) / "builtin"
        self.external = Path(self._tmp.name) / "data_plugins"
        self.builtin.mkdir()
        self.ctx = _Ctx()

    def mgr(self):
        pm = PluginManager(self.ctx, builtin_dir=self.builtin, external_dir=self.external,
                           env=plugdeps.Env("3.12.10", {}))
        self.addCleanup(pm.stop_all)
        return pm

    @staticmethod
    def _put(base: Path, name: str, src: str):
        base.mkdir(parents=True, exist_ok=True)
        (base / f"{name}.py").write_text(src, encoding="utf-8")

    @staticmethod
    def _meta(base: Path, name: str, meta: dict):
        base.mkdir(parents=True, exist_ok=True)
        (base / f"{name}.json").write_text(json.dumps(meta, ensure_ascii=False),
                                           encoding="utf-8")

    def _flag(self, base: Path, name: str) -> Path:
        return base / f"{name}.flag"

    def _one(self, pm, name):
        infos = [i for i in pm.list_all() if i["name"] == name]
        self.assertEqual(len(infos), 1)
        return infos[0]

    # ---------------------------------------------------------------- 5
    def test_disabled_plugins_are_never_imported(self):
        self._put(self.external, "hello", PLAIN)
        self._put(self.external, "other", PLAIN)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        self.assertTrue(self._flag(self.external, "hello").exists())
        self.assertFalse(self._flag(self.external, "other").exists(),
                         "只启用 hello 时 other 一个字节都不执行")
        info = self._one(pm, "other")
        self.assertEqual(info["status"], UI_DISABLED)
        self.assertEqual(info["title"], "other")

    # ---------------------------------------------------------------- 6
    def test_enabled_is_not_loaded(self):
        self._put(self.external, "late", PLAIN)
        cfg.data["plugins"] = {"enabled": ["late"]}
        pm = self.mgr()
        # 先扫一次目录（不加载），此时开关已开但本次进程没尝试加载
        pm.rescan()
        info = self._one(pm, "late")
        self.assertTrue(info["enabled"])
        self.assertFalse(info["loaded"])
        self.assertEqual(info["status"], UI_PENDING)
        self.assertEqual(info["status_label"], "已启用 · 待重启生效")
        self.assertFalse(self._flag(self.external, "late").exists())
        # 真加载之后才允许说「已加载」
        pm.load_enabled({"home"})
        info = self._one(pm, "late")
        self.assertTrue(info["loaded"])
        self.assertEqual(info["status"], UI_LOADED)
        self.assertEqual(info["status_label"], "已加载")
        self.assertEqual(info["stage"], "")
        self.assertEqual(info["error"], "")

    def test_start_hook_moves_to_started(self):
        self._put(self.external, "hello", PLAIN)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        pm.start_all()
        self.assertEqual(self._one(pm, "hello")["status"], UI_STARTED)
        pm.stop_all()
        self.assertEqual(self._one(pm, "hello")["status"], UI_STOPPED)

    # ---------------------------------------------------------------- 7
    def test_pending_status_is_explained_as_restart(self):
        """「已启用 · 待重启生效」这句话必须同时出现在标签和设置页行文里。"""
        self._put(self.external, "late", PLAIN)
        cfg.data["plugins"] = {"enabled": ["late"]}
        pm = self.mgr()
        pm.rescan()
        code, label = plugin_status(enabled=True, state="", manifest_problem="")
        self.assertEqual((code, label), (UI_PENDING, "已启用 · 待重启生效"))
        self.assertEqual(self._one(pm, "late")["status_label"], label)

    def test_toggle_writes_config_only(self):
        self._put(self.external, "hello", PLAIN)
        pm = self.mgr()
        pm.rescan()
        pm.set_enabled("hello", True)
        self.assertEqual(cfg.get("plugins.enabled"), ["hello"])
        self.assertFalse(self._flag(self.external, "hello").exists(),
                         "写配置不等于加载")
        pm.set_enabled("hello", False)
        self.assertEqual(cfg.get("plugins.enabled"), [])
        pm.set_enabled("hello", True)
        pm.set_enabled("hello", True)                       # 幂等
        self.assertEqual(cfg.get("plugins.enabled"), ["hello"])

    # ------------------------------------------------- 复审单（2026-12-09）
    def test_disabling_a_running_plugin_keeps_it_running(self):
        """插件跑着的时候关开关：生命周期不动，界面说「重启后停用」。

        开关只写 `plugins.enabled`，卸载要等重启——这是 P6 的既有契约。界面若
        跟着开关显示「未启用」，用户就以为它已经停了，而它其实还在发事件、还占
        着页面。所以这两个状态必须分开说。
        """
        self._put(self.external, "hello", PLAIN)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        pm.start_all()
        self.assertEqual(pm.states()["hello"], "started")

        pm.set_enabled("hello", False)                    # 只是写配置
        info = self._one(pm, "hello")
        self.assertEqual(pm.states()["hello"], "started",
                         "关开关不许改生命周期簿记——它确实还在跑")
        self.assertFalse(info["enabled"])
        self.assertTrue(info["loaded"])
        self.assertEqual(info["state"], "started")
        self.assertEqual(info["status"], UI_RUNNING_DISABLED)
        self.assertEqual(info["status_label"], "当前仍在运行 · 重启后停用")

    def test_never_enabled_plugin_still_reads_disabled(self):
        """从没启用过的插件不能因为新增了一档就改口。"""
        self._put(self.external, "idle", PLAIN)
        cfg.data["plugins"] = {"enabled": ["other"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        info = self._one(pm, "idle")
        self.assertEqual(info["state"], "disabled")       # load_enabled 记的「没参与」
        self.assertEqual(info["status"], UI_DISABLED)
        self.assertEqual(info["status_label"], "未启用")
        self.assertFalse(self._flag(self.external, "idle").exists())

    def test_enabled_but_unloaded_still_says_restart(self):
        """开关开了但本次进程没加载过：不能被新分支吞成「仍在运行」。"""
        self._put(self.external, "late", PLAIN)
        cfg.data["plugins"] = {"enabled": ["late"]}
        pm = self.mgr()
        pm.rescan()
        info = self._one(pm, "late")
        self.assertEqual(info["state"], "")
        self.assertEqual(info["status"], UI_PENDING)
        self.assertEqual(info["status_label"], "已启用 · 待重启生效")

    def test_reenabling_restores_the_real_running_label(self):
        """关了又开：状态跟着开关回到当前真实运行状态，而不是卡在停用文案上。"""
        self._put(self.external, "hello", PLAIN)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        pm.start_all()

        pm.set_enabled("hello", False)
        self.assertEqual(self._one(pm, "hello")["status"], UI_RUNNING_DISABLED)
        pm.set_enabled("hello", True)
        info = self._one(pm, "hello")
        self.assertEqual(info["status"], UI_STARTED)
        self.assertEqual(info["status_label"], "已启动")
        self.assertEqual(pm.states()["hello"], "started")

    def test_disabled_before_stopping_reads_running_then_disabled(self):
        """关开关后停掉进程：`stop_all()` 之后才允许说「未启用」。"""
        self._put(self.external, "hello", PLAIN)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        pm.start_all()
        pm.set_enabled("hello", False)
        self.assertEqual(self._one(pm, "hello")["status"], UI_RUNNING_DISABLED)
        pm.stop_all()
        self.assertEqual(pm.states()["hello"], "stopped")
        info = self._one(pm, "hello")
        # 已经退出钩子跑完、不在跑：这时说「当前仍在运行」就是谎报，退回未启用。
        self.assertFalse(info["enabled"])
        self.assertEqual(info["status"], UI_DISABLED)
        self.assertEqual(info["status_label"], "未启用")

    def test_disabling_a_failed_plugin_does_not_claim_it_runs(self):
        """setup 就炸的插件关开关：`setup()` 没跑完，进程里没留下东西。

        导入 / setup 失败都没有页面、没有门面，所以关掉开关后如实说「未启用」，
        不能借「当前仍在运行」来粉饰一个从未建立起来的插件实例。
        """
        self._put(self.external, "bad", BAD_SETUP)
        cfg.data["plugins"] = {"enabled": ["bad"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        info = self._one(pm, "bad")
        self.assertEqual(info["status"], UI_FAILED)
        self.assertEqual(info["stage"], STAGE_SETUP)
        pm.set_enabled("bad", False)
        info = self._one(pm, "bad")
        self.assertEqual(info["state"], "failed")         # 簿记照旧
        self.assertEqual(info["stage"], STAGE_SETUP)
        self.assertEqual(info["status"], UI_DISABLED)
        self.assertEqual(info["status_label"], "未启用")

    def test_import_failure_disabled_still_reads_disabled(self):
        """导入就炸的插件同理：模块都没进 `_all`，关开关后仍是「未启用」。"""
        self._put(self.external, "boom", BROKEN)
        cfg.data["plugins"] = {"enabled": ["boom"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        self.assertEqual(self._one(pm, "boom")["stage"], STAGE_IMPORT)
        pm.set_enabled("boom", False)
        info = self._one(pm, "boom")
        self.assertEqual(info["status"], UI_DISABLED)
        self.assertEqual(info["status_label"], "未启用")

    def test_disabling_a_failed_start_plugin_still_holds_its_page(self):
        """`setup()` 成功、`on_start` 炸：页面还在，关开关只能说「重启后停用」。

        `setup()` 返回的页面已经挂进 `self.pages` 交给 app.py，门面也记在
        `_loaded` 里——这个插件在本进程里确实占着资源，只是启动钩子没跑完。
        把它和「setup 就炸」混成一句话，用户会以为页面已经被撤掉了
        （复审单 2026-12-09 第二轮）。
        """
        self._put(self.external, "kept", BAD_START)
        cfg.data["plugins"] = {"enabled": ["kept"]}
        pm = self.mgr()
        pages = pm.load_enabled({"home"})
        self.assertEqual([p.key for p in pages], ["kept"], "setup 的页面要交出来")
        pm.start_all()
        info = self._one(pm, "kept")
        self.assertEqual(info["state"], "failed")
        self.assertEqual(info["stage"], STAGE_START)
        self.assertEqual(info["stage_label"], "启动钩子")
        self.assertEqual(info["status"], UI_FAILED)
        self.assertTrue(info["loaded"], "页面留在列表里，加载事实不能抹掉")

        pm.set_enabled("kept", False)
        info = self._one(pm, "kept")
        self.assertEqual(pm.states()["kept"], "failed", "关开关不动生命周期簿记")
        self.assertFalse(info["enabled"])
        self.assertTrue(info["loaded"], "关开关不卸载页面")
        self.assertEqual(info["status"], UI_RUNNING_DISABLED)
        self.assertEqual(info["status_label"], "当前仍在运行 · 重启后停用")

        # 再打开：回到「启动失败」，而不是卡在停用文案上
        pm.set_enabled("kept", True)
        info = self._one(pm, "kept")
        self.assertEqual(info["status"], UI_FAILED)
        self.assertEqual(info["status_label"], "启动失败")

    def test_stop_after_failed_start_reads_disabled(self):
        """`stop_all()` 跑过之后页面已经撤了，再关开关必须回到「未启用」。"""
        self._put(self.external, "kept", BAD_START)
        cfg.data["plugins"] = {"enabled": ["kept"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        pm.start_all()
        pm.set_enabled("kept", False)
        self.assertEqual(self._one(pm, "kept")["status"], UI_RUNNING_DISABLED)
        pm.stop_all()
        info = self._one(pm, "kept")
        self.assertEqual(info["state"], "stopped")
        self.assertEqual(info["status"], UI_DISABLED)
        self.assertEqual(info["status_label"], "未启用")

    def test_status_of_failed_start_without_toggle_is_failed(self):
        """开关还开着：`on_start` 失败照旧显示「启动失败」，新分支不许吞掉它。"""
        self._put(self.external, "kept", BAD_START)
        cfg.data["plugins"] = {"enabled": ["kept"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        pm.start_all()
        code, label = plugin_status(enabled=True, state="failed", stage=STAGE_START)
        self.assertEqual((code, label), (UI_FAILED, "启动失败"))
        self.assertEqual(self._one(pm, "kept")["status"], code)
        # 关掉开关：同一份簿记换一种说法，仍不许说「未启用」
        code, label = plugin_status(enabled=False, state="failed", stage=STAGE_START)
        self.assertEqual((code, label), (UI_RUNNING_DISABLED, "当前仍在运行 · 重启后停用"))
        for stage in (STAGE_IMPORT, STAGE_SETUP):
            self.assertEqual(plugin_status(enabled=False, state="failed", stage=stage),
                             (UI_DISABLED, "未启用"))


    # ---------------------------------------------------------------- 8
    def test_dependency_failure_is_diagnosed(self):
        self._put(self.external, "needy", PLAIN)
        self._meta(self.external, "needy",
                   {"dependencies": {"packages": {"definitely-not-installed-xyz": ">=1.0"}}})
        cfg.data["plugins"] = {"enabled": ["needy"]}
        pm = self.mgr()
        self.assertEqual(pm.load_enabled({"home"}), [])
        info = self._one(pm, "needy")
        self.assertEqual(info["status"], UI_BLOCKED_DEPS)
        self.assertEqual(info["stage"], STAGE_DEPS)
        self.assertEqual(info["stage_label"], "依赖检查")
        self.assertTrue(info["error"], "错误摘要不能空")
        self.assertTrue(info["dependency_reasons"])
        self.assertFalse(self._flag(self.external, "needy").exists(),
                         "依赖检查在 import 之前，入口不该执行")

    def test_python_version_mismatch_is_diagnosed(self):
        self._put(self.external, "needy", PLAIN)
        self._meta(self.external, "needy", {"dependencies": {"python": ">=9.0"}})
        cfg.data["plugins"] = {"enabled": ["needy"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        info = self._one(pm, "needy")
        self.assertEqual(info["status"], UI_BLOCKED_DEPS)
        self.assertIn("Python", info["error"])

    def test_import_failure_is_diagnosed(self):
        self._put(self.external, "boom", BROKEN)
        cfg.data["plugins"] = {"enabled": ["boom"]}
        pm = self.mgr()
        self.assertEqual(pm.load_enabled({"home"}), [])
        info = self._one(pm, "boom")
        self.assertEqual(info["status"], UI_FAILED)
        self.assertEqual(info["stage"], STAGE_IMPORT)
        self.assertEqual(info["stage_label"], "导入")
        self.assertIn("加载失败（导入）", info["error"])
        self.assertIn("模块级就炸了", info["error"])

    def test_setup_failure_is_diagnosed(self):
        self._put(self.external, "bad", BAD_SETUP)
        cfg.data["plugins"] = {"enabled": ["bad"]}
        pm = self.mgr()
        self.assertEqual(pm.load_enabled({"home"}), [])
        info = self._one(pm, "bad")
        self.assertEqual(info["status"], UI_FAILED)
        self.assertEqual(info["stage"], STAGE_SETUP)
        self.assertEqual(info["stage_label"], "setup")
        self.assertIn("加载失败（setup）", info["error"])
        self.assertFalse(hasattr(self.ctx, "bad"), "setup 失败不往宿主 ctx 留痕")

    def test_dependency_chain_keeps_root_cause(self):
        self._put(self.external, "root", PLAIN)
        self._put(self.external, "child", PLAIN)
        self._meta(self.external, "root",
                   {"dependencies": {"packages": {"definitely-not-installed-xyz": ">=1.0"}}})
        self._meta(self.external, "child", {"dependencies": {"plugins": ["root"]}})
        cfg.data["plugins"] = {"enabled": ["child", "root"]}
        pm = self.mgr()
        self.assertEqual(pm.load_enabled({"home"}), [])
        child = self._one(pm, "child")
        self.assertEqual(child["status"], UI_BLOCKED_DEPS)
        self.assertIn("root", child["error"])
        self.assertFalse(self._flag(self.external, "child").exists())

    def test_metadata_problem_uses_metadata_stage(self):
        self._put(self.external, "hello", PLAIN)
        (self.external / "hello.json").write_text("[1, 2]", encoding="utf-8")
        cfg.data["plugins"] = {"enabled": ["hello"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        info = self._one(pm, "hello")
        self.assertEqual(info["status"], UI_BLOCKED_META)
        self.assertEqual(info["stage"], STAGE_METADATA)
        self.assertEqual(info["stage_label"], "元信息")
        self.assertIn("顶层必须是对象", info["error"])

    # ---------------------------------------------------------------- 9
    def test_rescan_updates_list_without_running_code(self):
        self._put(self.external, "old", PLAIN)
        cfg.data["plugins"] = {"enabled": ["old"]}
        pm = self.mgr()
        pm.load_enabled({"home"})
        self.assertTrue(self._flag(self.external, "old").exists())
        before = {i["name"]: i["status"] for i in pm.list_all()}
        # 加载后再丢一个新插件进来：重扫只更新发现列表
        self._put(self.external, "fresh", PLAIN)
        cfg.data["plugins"] = {"enabled": ["old", "fresh"]}
        infos = pm.rescan()
        names = [i["name"] for i in infos]
        self.assertIn("fresh", names)
        self.assertFalse(self._flag(self.external, "fresh").exists(),
                         "重扫不许执行插件代码")
        after = {i["name"]: i["status"] for i in infos}
        self.assertEqual(after["old"], before["old"], "已加载的插件状态不因重扫变化")
        self.assertEqual(after["fresh"], UI_PENDING)
        self.assertEqual(cfg.get("plugins.enabled"), ["old", "fresh"], "重扫不改启用配置")
        # 重扫是幂等的，重复调用不重复计数
        n = pm._scans
        pm.rescan()
        self.assertEqual(pm._scans, n + 1)

    def test_skipped_entries_are_explained(self):
        self.external.mkdir(parents=True, exist_ok=True)
        (self.external / "_private.py").write_text("x = 1\n", encoding="utf-8")
        (self.external / "notes.txt").write_text("hi\n", encoding="utf-8")
        (self.external / "nopkg").mkdir()
        (self.external / "nopkg" / "readme.md").write_text("x\n", encoding="utf-8")
        self._put(self.external, "real", PLAIN)
        pm = self.mgr()
        reasons = {s["name"]: s["reason"] for s in pm.skipped()}
        self.assertIn("_private.py", reasons)
        self.assertIn(".py", reasons["_private.py"])
        self.assertIn("notes.txt", reasons)
        self.assertIn("__init__.py", reasons["nopkg"])
        self.assertEqual([i["name"] for i in pm.list_all()], ["real"])


class PluginSettingsCardTests(unittest.TestCase):
    """§9 7 / 10 / 11：设置页插件卡的真实渲染与开关行为。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, plugins={}), patch.object(cfg, "save"),
                  patch.dict(cfg.data, island={})):
            o.start()
            self.addCleanup(o.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.builtin = Path(self._tmp.name) / "builtin"
        self.external = Path(self._tmp.name) / "data_plugins"
        self.builtin.mkdir()
        self._mode = theme.mode
        self.addCleanup(theme.set_mode, self._mode)

    @staticmethod
    def _put(base: Path, name: str, src: str):
        base.mkdir(parents=True, exist_ok=True)
        (base / f"{name}.py").write_text(src, encoding="utf-8")

    def page(self):
        ctx = _PageCtx()
        mgr = PluginManager(_Ctx(), builtin_dir=self.builtin,
                            external_dir=self.external,
                            env=plugdeps.Env("3.12.10", {}))
        self.addCleanup(mgr.stop_all)
        ctx.plugins = mgr
        page = SettingsPage(ctx)
        self.addCleanup(page.deleteLater)
        return page, mgr

    def _plugin_rows(self, page, mgr):
        names = {i["name"] for i in mgr.list_all()}
        out = {}
        # 按标题精确度加权：插件行标题是「名字」或「标题（名字）」；忽略行标题是
        # 「hello.flag」这种带后缀的文件名，也会包含插件名，不能让它抢走真行。
        for r in page.findChildren(QtWidgets.QWidget):
            if not (hasattr(r, "note_text") and hasattr(r, "title_text")):
                continue
            text = r.title_text
            for name in names:
                if name not in text:
                    continue
                rank = 2 if text == name else 1 if text.endswith(f"（{name}）") else 0
                if name not in out or rank > out[name][0]:
                    out[name] = (rank, r)
        return {k: v[1] for k, v in out.items()}

    # ---------------------------------------------------------------- 11
    def test_switch_toggles_config_and_says_restart(self):
        self._put(self.external, "hello", PLAIN)
        page, mgr = self.page()
        rows = self._plugin_rows(page, mgr)
        self.assertIn("hello", rows)
        sw = rows["hello"].findChildren(Switch)
        self.assertEqual(len(sw), 1, "每行恰好一个开关")
        self.assertFalse(sw[0].on)
        sw[0].set_on(True, emit=True)
        self.assertEqual(cfg.get("plugins.enabled"), ["hello"])
        self.assertIn("重启后生效", page.state.text())
        sw[0].set_on(False, emit=True)
        self.assertEqual(cfg.get("plugins.enabled"), [])
        self.assertIn("停用", page.state.text())

    def test_switch_state_follows_config(self):
        self._put(self.external, "hello", PLAIN)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        page, mgr = self.page()
        rows = self._plugin_rows(page, mgr)
        sw = rows["hello"].findChildren(Switch)
        self.assertTrue(sw[0].on, "配置里启用的插件，开关要开着")

    # ------------------------------------------------- 复审单（2026-12-09）
    def test_switch_off_a_running_plugin_says_restart_to_stop(self):
        """设置页上关掉已启动插件：行文立刻改成「当前仍在运行」，不谎报已停用。"""
        self._put(self.external, "hello", PLAIN)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        page, mgr = self.page()
        mgr.load_enabled({"home"})
        mgr.start_all()
        page._fill_plugins()
        rows = self._plugin_rows(page, mgr)
        self.assertIn("已启动", rows["hello"].note_text)

        sw = rows["hello"].findChildren(Switch)[0]
        sw.set_on(False, emit=True)
        self.assertEqual(cfg.get("plugins.enabled"), [])
        self.assertEqual(mgr.states()["hello"], "started", "关开关不动生命周期")
        # 列表重建被延到下一轮事件循环（不能就地拆掉正在发信号的开关）
        QtWidgets.QApplication.processEvents()
        rows = self._plugin_rows(page, mgr)
        self.assertIn("当前仍在运行", rows["hello"].note_text)
        self.assertIn("重启后停用", rows["hello"].note_text)

        # 再打开：回到真实运行状态，不卡在停用文案上
        sw = rows["hello"].findChildren(Switch)[0]
        sw.set_on(True, emit=True)
        QtWidgets.QApplication.processEvents()
        rows = self._plugin_rows(page, mgr)
        self.assertIn("已启动", rows["hello"].note_text)
        self.assertNotIn("重启后停用", rows["hello"].note_text)

    def test_switch_off_a_never_enabled_plugin_still_says_disabled(self):
        """没启用过的插件开关还是 off：行文仍是「未启用」，不能被新状态吞掉。"""
        self._put(self.external, "idle", PLAIN)
        page, mgr = self.page()
        rows = self._plugin_rows(page, mgr)
        self.assertIn("未启用", rows["idle"].note_text)
        self.assertNotIn("当前仍在运行", rows["idle"].note_text)

    def test_switch_off_a_failed_start_plugin_keeps_its_page_and_says_restart(self):
        """设置页上：`on_start` 失败的插件关掉开关，页面留着、行文说「重启后停用」。"""
        self._put(self.external, "kept", BAD_START)
        cfg.data["plugins"] = {"enabled": ["kept"]}
        page, mgr = self.page()
        pages = mgr.load_enabled({"home"})
        mgr.start_all()
        page._fill_plugins()
        self.assertEqual([p.key for p in pages], ["kept"])
        rows = self._plugin_rows(page, mgr)
        self.assertIn("启动失败", rows["kept"].note_text)
        self.assertIn("on_start", rows["kept"].note_text)

        sw = rows["kept"].findChildren(Switch)[0]
        sw.set_on(False, emit=True)
        self.assertEqual(cfg.get("plugins.enabled"), [])
        QtWidgets.QApplication.processEvents()
        rows = self._plugin_rows(page, mgr)
        self.assertIn("当前仍在运行", rows["kept"].note_text)
        self.assertIn("重启后停用", rows["kept"].note_text)
        self.assertNotIn("未启用", rows["kept"].note_text)
        self.assertTrue([i for i in mgr.list_all() if i["name"] == "kept"][0]["loaded"],
                        "页面留在 mgr.pages 里，关开关不卸载")
        self.assertEqual(mgr.states()["kept"], "failed")

        # 再打开：回到真实失败态
        sw = rows["kept"].findChildren(Switch)[0]
        sw.set_on(True, emit=True)
        QtWidgets.QApplication.processEvents()
        rows = self._plugin_rows(page, mgr)
        self.assertIn("启动失败", rows["kept"].note_text)
        self.assertNotIn("重启后停用", rows["kept"].note_text)

    def test_switch_off_a_setup_failed_plugin_still_says_disabled(self):
        """设置页上：`setup` 就炸的插件关掉开关仍说「未启用」，不借停用文案。"""
        self._put(self.external, "bad", BAD_SETUP)
        cfg.data["plugins"] = {"enabled": ["bad"]}
        page, mgr = self.page()
        self.assertEqual(mgr.load_enabled({"home"}), [])
        page._fill_plugins()
        rows = self._plugin_rows(page, mgr)
        sw = rows["bad"].findChildren(Switch)[0]
        sw.set_on(False, emit=True)
        QtWidgets.QApplication.processEvents()
        rows = self._plugin_rows(page, mgr)
        self.assertIn("未启用", rows["bad"].note_text)
        self.assertNotIn("当前仍在运行", rows["bad"].note_text)

    # ---------------------------------------------------------------- 10
    def test_status_line_is_readable_in_every_palette(self):
        """八套色板：状态行必须走 `level=2`，且 text2 对卡片底的对比度足够。"""
        self._put(self.external, "bad", BAD_SETUP)
        cfg.data["plugins"] = {"enabled": ["bad"]}
        page, mgr = self.page()
        mgr.load_enabled({"home"})
        page._fill_plugins()
        rows = self._plugin_rows(page, mgr)
        self.assertIn("bad", rows)
        row = rows["bad"]
        labels = [w for w in row.findChildren(Label) if w.text().startswith("启动失败")]
        self.assertEqual(len(labels), 1, "状态行要用 Label 承载")
        self.assertEqual(labels[0].level, 2,
                         "状态行不能是最淡的 level=3（实测最差 1.70）")
        self.assertIn("setup", labels[0].text())
        worst = {}
        for name in PALETTES:
            theme.set_mode(name)
            bg = _over(theme.card(), QtGui.QColor("#808080"))
            worst[name] = _ratio(_over(theme.text2(), bg), bg)
            self.assertGreaterEqual(worst[name], 2.0,
                                    f"{name} 下 text2 对卡片底只有 {worst[name]:.2f}")
        self.assertGreaterEqual(min(worst.values()), 2.0)
        theme.set_mode(self._mode)

    def test_status_text_mentions_why(self):
        self._put(self.external, "bad", BAD_SETUP)
        cfg.data["plugins"] = {"enabled": ["bad"]}
        page, mgr = self.page()
        mgr.load_enabled({"home"})
        info = next(i for i in mgr.list_all() if i["name"] == "bad")
        text = page._plugin_status_text(info)
        self.assertIn("启动失败", text)
        self.assertIn("setup 炸了", text)
        self.assertIn("自写", text)

    # ---------------------------------------------------------------- 7
    def test_rescan_button_updates_list_and_notice(self):
        self._put(self.external, "hello", PLAIN)
        page, mgr = self.page()
        self._put(self.external, "fresh", PLAIN)
        page._rescan_plugins()
        self.assertIn("发现 2 个插件", page._plugin_scan_note.text())
        self.assertIn("不加载插件", page.state.text())
        names = set(self._plugin_rows(page, mgr))
        self.assertEqual(names, {"hello", "fresh"})
        self.assertEqual(list(cfg.get("plugins.enabled") or []), [],
                         "重扫不改启用配置")

    def test_empty_dir_shows_how_to_add(self):
        page, _mgr = self.page()
        texts = [w.text() for w in page._plugin_list.parentWidget().findChildren(Label)]
        self.assertTrue(any("没有发现任何插件" in t for t in texts), texts)

    def test_detail_button_only_for_problem_states(self):
        self._put(self.external, "bad", BAD_SETUP)
        self._put(self.external, "fine", PLAIN)
        cfg.data["plugins"] = {"enabled": ["bad"]}
        page, mgr = self.page()
        mgr.load_enabled({"home"})
        page._fill_plugins()
        rows = self._plugin_rows(page, mgr)
        bad_btns = [b for b in rows["bad"].findChildren(PillButton)
                    if b.text == "详情"]
        fine_btns = [b for b in rows["fine"].findChildren(PillButton)
                     if b.text == "详情"]
        self.assertEqual(len(bad_btns), 1, "失败插件要有详情入口")
        self.assertEqual(fine_btns, [], "正常插件不堆按钮")


class ExamplePluginTests(unittest.TestCase):
    """仓库里的 `examples/plugins/` 必须真的能跑 —— 它是对外的最小样本。

    样本一旦写坏（引用了不存在的主题码位、声明了装不上的发行名），用户复制
    过去只会看到「启动失败」，比没有样本更糟。所以这里把它当生产代码钉住。
    """

    EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "plugins"

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, plugins={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.builtin = Path(self._tmp.name) / "builtin"
        self.external = Path(self._tmp.name) / "data_plugins"
        self.builtin.mkdir()
        self.external.mkdir()
        for item in sorted(self.EXAMPLES.iterdir()):
            if item.name == "README.md":
                continue
            if item.is_dir():
                shutil.copytree(item, self.external / item.name)
            else:
                shutil.copy2(item, self.external / item.name)

    def test_examples_exist(self):
        self.assertTrue((self.EXAMPLES / "hello_world.py").is_file(), "单文件样本缺失")
        self.assertTrue((self.EXAMPLES / "clock_card" / "__init__.py").is_file(), "目录样本缺失")
        self.assertTrue((self.EXAMPLES / "clock_card" / "plugin.json").is_file(), "样本元信息缺失")

    def test_examples_load_for_real(self):
        cfg.data["plugins"] = {"enabled": ["clock_card", "hello_world"]}
        ctx = _Ctx()
        mgr = PluginManager(ctx, builtin_dir=self.builtin, external_dir=self.external)
        self.addCleanup(mgr.stop_all)
        pages = mgr.load_enabled({"home"})
        self.assertEqual(sorted(type(p).__name__ for p in pages),
                         ["ClockCardPage", "HelloPage"],
                         [f"{i['name']}={i['status']} {i['error']}" for i in mgr.list_all()])
        for info in mgr.list_all():
            self.assertEqual(info["status"], UI_LOADED, f"{info['name']}: {info['error']}")
            self.assertEqual(info["dependency_status"], "ok", info["dependency_reasons"])
        # 目录样本声明了起停钩子：走一遍确认它们没写坏。
        # （没有 on_start 的插件按契约视作已启动，所以两个都是 started。）
        mgr.start_all()
        self.assertEqual({i["name"]: i["status"] for i in mgr.list_all()},
                         {"clock_card": UI_STARTED, "hello_world": UI_STARTED})
        mgr.stop_all()
        self.assertEqual({i["name"]: i["status"] for i in mgr.list_all()},
                         {"clock_card": UI_STOPPED, "hello_world": UI_STOPPED})

    def test_example_glyphs_really_exist(self):
        """样本用的是 `theme.G` 里的码位，写错一个字母就画成空白。"""
        from floatisle.ui.theme import G

        for rel in ("hello_world.py", "clock_card/__init__.py"):
            src = (self.EXAMPLES / rel).read_text(encoding="utf-8")
            used = {n for n in re.findall(r"\bG\.([A-Z][A-Z0-9_]*)\b", src)}
            missing = sorted(n for n in used if not hasattr(G, n))
            self.assertEqual(missing, [], f"{rel} 引用了不存在的码位：{missing}")

    def test_example_manifest_is_valid(self):
        meta, problem = plugdeps.read_manifest(
            "clock_card", self.external / "clock_card")
        self.assertIsNone(problem, problem)
        self.assertEqual(meta["id"], "clock_card")
        # 声明里写的发行名必须真的装着，否则用户复制过去就被依赖检查挡下。
        env = plugdeps.Env.from_runtime()
        report = plugdeps.check("clock_card", meta, env, {"clock_card"}, {"clock_card"}, 1)
        self.assertTrue(report.ok, report.reasons)


def _lum(c: QtGui.QColor) -> float:
    def ch(v: int) -> float:
        v = v / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


def _ratio(fg: QtGui.QColor, bg: QtGui.QColor) -> float:
    a, b = _lum(fg), _lum(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def _over(fg: QtGui.QColor, bg: QtGui.QColor) -> QtGui.QColor:
    a = fg.alphaF()
    return QtGui.QColor(
        round(fg.red() * a + bg.red() * (1 - a)),
        round(fg.green() * a + bg.green() * (1 - a)),
        round(fg.blue() * a + bg.blue() * (1 - a)),
        255,
    )


if __name__ == "__main__":
    unittest.main()
