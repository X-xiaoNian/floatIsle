# -*- coding: utf-8 -*-
"""插件系统（core/plugin.py）的加载规则与 P1 上下文门面测试。

插件源码由测试写入临时目录（sentinel 用「导入/ setup 时写 .flag 文件」实现，
进程内不留全局状态），PluginManager 的目录经构造参数注入 —— 不给生产代码加钩子。
页面合法性用真 `Page` 子类与鸭子对象两种都验。

P1（docs/插件系统/施工单-P1-上下文接口.md）：setup 收到的是 PluginContext 门面
（只读 plugin_id / api_version + ctx.log，其余属性透传宿主）；假宿主上的 `log`
属性因撞 P1 正式 API 改名 `seen`。日志断言用 patch.object(crash, ...) 记参，
不真写 data/crash/。
"""
import json
import os
import tempfile
import threading
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtWidgets

from floatisle.core import bg as bg_mod
from floatisle.core import crash as crash_mod
from floatisle.core import plugin as plugin_mod
from floatisle.core.config import cfg
from floatisle.core.plugin import (
    PLUGIN_API_VERSION, _EVENT_RECURSION_MAX, _TASK_ACTIVE_MAX, PluginConfig,
    PluginConfigStore, PluginContext, PluginEventHub, PluginEventsView,
    PluginLog, PluginManager, PluginTask, PluginTasksHub, PluginTasksView)
from floatisle.ui.pages.base import Page

GOOD = '''
from pathlib import Path
Path(__file__).with_suffix(".flag").write_text("imported", encoding="utf-8")
name = "hello"
title = "你好"
description = "测试插件"


def _page(key):
    return type("P", (), {"key": key, "glyph": "G", "title": key, "height": 120})()


def setup(ctx):
    ctx.seen.append("setup:" + name)
    return [_page("hello"), _page("hello2")]
'''

REAL_PAGE = '''
from pathlib import Path
from floatisle.ui.pages.base import Page
Path(__file__).with_suffix(".flag").write_text("imported", encoding="utf-8")


class RealPage(Page):
    key = "real"
    glyph = "R"
    title = "真页面"
    height = 90


def setup(ctx):
    return [RealPage(ctx)]
'''

BAD = '''
from pathlib import Path
Path(__file__).with_suffix(".flag").write_text("imported", encoding="utf-8")


def setup(ctx):
    raise RuntimeError("setup 炸了")
'''

NO_SETUP = 'x = 1\n'

OFF = '''
from pathlib import Path
Path(__file__).with_suffix(".flag").write_text("imported", encoding="utf-8")
'''

IDENT = '''
from pathlib import Path


def setup(ctx):
    Path(__file__).with_suffix(".flag").write_text(
        f"{ctx.plugin_id}|{ctx.api_version}", encoding="utf-8")
    return []
'''

LOGGER = '''
from pathlib import Path


def setup(ctx):
    ctx.log.info("信息一")
    ctx.log.warning("警告一")
    ctx.log.error("错误一")
    try:
        1 / 0
    except ZeroDivisionError:
        ctx.log.exception("炸了")
    Path(__file__).with_suffix(".flag").write_text("logged", encoding="utf-8")
    return []
'''

HOSTPAGE = '''
from floatisle.ui.pages.base import Page


class HostPage(Page):
    key = "host"
    glyph = "H"
    title = "宿主"
    height = 60


def setup(ctx):
    page = HostPage(ctx)
    page.host_marker = ctx.host_marker      # setup 时经门面透传读宿主属性
    return [page]
'''

PACK_INIT = '''
from pathlib import Path


def setup(ctx):
    Path(__file__).with_name("pack.flag").write_text(ctx.plugin_id, encoding="utf-8")
    return []
'''

BADCTX = '''
def setup(ctx):
    ctx.no_such_attribute_anywhere          # 宿主上不存在的属性：AttributeError
    return []
'''

NOTE_PAGE = '''
from floatisle.ui.pages.base import Page


class NotePage(Page):
    key = "note"
    glyph = "N"
    title = "便签"
    height = 40


def setup(ctx):
    ctx.plugin_note = "setup 写入"          # 非身份属性：写透传宿主
    page = NotePage(ctx)
    page.note_seen = ctx.plugin_note        # 页面经同一门面读回
    return [page]
'''

CFGUSER = '''
def setup(ctx):
    before = ctx.config.get("interval", 60)
    ctx.config.set("interval", 120)
    ctx.seen.append("cfg:%s->%s" % (before, ctx.config.get("interval")))
    return []
'''

HOOKED = '''
def setup(ctx):
    ctx.hook_log.append("setup:" + ctx.plugin_id)
    return []


def on_start(ctx):
    ctx.hook_log.append("start:" + ctx.plugin_id)


def on_stop(ctx):
    ctx.hook_log.append("stop:" + ctx.plugin_id)
'''

BADSTART = '''
def setup(ctx):
    ctx.hook_log.append("setup:" + ctx.plugin_id)
    return []


def on_start(ctx):
    ctx.hook_log.append("start:" + ctx.plugin_id)
    raise RuntimeError("start 炸了")


def on_stop(ctx):
    ctx.hook_log.append("stop:" + ctx.plugin_id)
'''

BADSTOP = '''
def setup(ctx):
    ctx.hook_log.append("setup:" + ctx.plugin_id)
    return []


def on_stop(ctx):
    ctx.hook_log.append("stop:" + ctx.plugin_id)
    raise RuntimeError("stop 炸了")
'''

SETUP_FAIL_HOOKS = '''
def setup(ctx):
    raise RuntimeError("setup 炸了")


def on_start(ctx):
    ctx.hook_log.append("start:" + ctx.plugin_id)


def on_stop(ctx):
    ctx.hook_log.append("stop:" + ctx.plugin_id)
'''

SLOWSTOP = '''
import time


def setup(ctx):
    return []


def on_stop(ctx):
    time.sleep(0.05)
    ctx.hook_log.append("stop:" + ctx.plugin_id)
'''


class Ctx:
    def __init__(self):
        self.seen = []                       # 撞 P1 正式 API 的 log 改名避让
        self.host_marker = "host-ok"
        self.hook_log = []                   # P3 钩子经写透传记录时序


class PluginTests(unittest.TestCase):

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
        self.ctx = Ctx()

    def mgr(self):
        return PluginManager(self.ctx, builtin_dir=self.builtin, external_dir=self.external)

    @staticmethod
    def _put(base: Path, name: str, src: str):
        base.mkdir(parents=True, exist_ok=True)
        (base / f"{name}.py").write_text(src, encoding="utf-8")

    def _flag(self, base: Path, name: str) -> Path:
        return base / f"{name}.flag"

    # ------------------------------------------------------------ 基础
    def test_empty_dirs_load_nothing(self):
        self.assertEqual(self.mgr().load_enabled({"home"}), [])
        self.assertEqual(self.mgr().list_all(), [])

    def test_enabled_plugin_loads_pages_and_gets_ctx(self):
        self._put(self.builtin, "hello", GOOD)
        mgr = self.mgr()
        cfg.data["plugins"] = {"enabled": ["hello"]}
        pages = mgr.load_enabled({"home", "msg"})
        self.assertEqual([p.key for p in pages], ["hello", "hello2"])
        self.assertEqual(self.ctx.seen, ["setup:hello"])
        self.assertTrue(self._flag(self.builtin, "hello").exists())
        info = mgr.list_all()
        self.assertEqual(len(info), 1)
        self.assertEqual(info[0]["title"], "你好")
        self.assertEqual(info[0]["description"], "测试插件")
        self.assertTrue(info[0]["builtin"] and info[0]["loaded"] and info[0]["enabled"])

    def test_disabled_plugin_never_imports(self):
        self._put(self.builtin, "hello", GOOD)
        self._put(self.builtin, "quiet", OFF)
        pages = self.mgr().load_enabled({"home"})          # enabled 为空
        self.assertEqual(pages, [])
        self.assertFalse(self._flag(self.builtin, "hello").exists())
        self.assertFalse(self._flag(self.builtin, "quiet").exists())
        # 只启用 hello 时，quiet 依旧一个字节都不执行
        cfg.data["plugins"] = {"enabled": ["hello"]}
        self.mgr().load_enabled({"home"})
        self.assertFalse(self._flag(self.builtin, "quiet").exists())

    def test_enabled_residue_of_removed_plugin_is_ignored(self):
        """P7 矩阵：插件被移除但 enabled 残留——启动照常，不存在项被忽略。"""
        self._put(self.builtin, "hello", GOOD)
        cfg.data["plugins"] = {"enabled": ["hello", "ghost"]}
        mgr = self.mgr()
        pages = mgr.load_enabled({"home"})
        self.assertEqual([p.key for p in pages], ["hello", "hello2"])   # 其余插件照常加载
        infos = mgr.list_all()
        self.assertEqual([i["name"] for i in infos], ["hello"])         # ghost 不进列表
        self.assertNotIn("ghost", mgr.states())                         # 也没有它的簿记

    def test_non_page_object_returned_is_dropped(self):
        """P7 矩阵：缺页面字段的返回对象被丢弃，同插件其余页面保留。"""
        mixed = '''
from floatisle.ui.pages.base import Page


class OkPage(Page):
    key = "okpage"
    glyph = "O"
    title = "合法页"
    height = 40


def setup(ctx):
    return [object(), OkPage(ctx)]
'''
        self._put(self.builtin, "mixed", mixed)
        cfg.data["plugins"] = {"enabled": ["mixed"]}
        pages = self.mgr().load_enabled({"home"})
        self.assertEqual([p.key for p in pages], ["okpage"])

    # ------------------------------------------------------------ 错误隔离
    def test_setup_failure_does_not_poison_others(self):
        self._put(self.builtin, "bad", BAD)
        self._put(self.builtin, "hello", GOOD)
        cfg.data["plugins"] = {"enabled": ["bad", "hello"]}
        pages = self.mgr().load_enabled({"home"})
        self.assertEqual([p.key for p in pages], ["hello", "hello2"])
        self.assertTrue(self._flag(self.builtin, "bad").exists())      # import 到了
        self.assertFalse(hasattr(self.ctx, "bad"))                     # setup 失败被吞

    def test_plugin_without_setup_is_skipped(self):
        self._put(self.builtin, "nos", NO_SETUP)
        cfg.data["plugins"] = {"enabled": ["nos"]}
        self.assertEqual(self.mgr().load_enabled({"home"}), [])

    def test_key_collision_drops_page_not_plugin(self):
        # hello 与原生页撞 key：该页丢弃，hello2 照常进
        self._put(self.builtin, "hello", GOOD)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        pages = self.mgr().load_enabled({"home", "hello"})
        self.assertEqual([p.key for p in pages], ["hello2"])
        # 两个插件互撞（一次 load_enabled 内先来后到）：discover 按名排序，
        # copy 排在 hello 前面先占住 hello/hello2，hello 的两页全被丢 —— 最终只留一份
        self._put(self.builtin, "copy", GOOD.replace('name = "hello"', 'name = "copy"'))
        cfg.data["plugins"] = {"enabled": ["hello", "copy"]}
        pages = self.mgr().load_enabled({"home"})
        self.assertEqual([p.key for p in pages], ["hello", "hello2"])
        self.assertTrue(self._flag(self.builtin, "hello").exists())   # 两个都 import 了
        self.assertTrue(self._flag(self.builtin, "copy").exists())

    def test_external_loses_to_builtin_on_same_name(self):
        self._put(self.builtin, "hello", GOOD)
        self.external.mkdir(parents=True)
        (self.external / "hello.py").write_text(GOOD.replace('"你好"', '"外部"'), encoding="utf-8")
        cfg.data["plugins"] = {"enabled": ["hello"]}
        mgr = self.mgr()
        mgr.load_enabled({"home"})
        info = mgr.list_all()
        self.assertEqual(len(info), 1)                  # 同名只出现一次
        self.assertEqual(info[0]["title"], "你好")      # 内置胜出

    # ------------------------------------------------------------ 与真 Page 的集成
    def test_real_page_subclass_passes(self):
        self._put(self.builtin, "real", REAL_PAGE)
        cfg.data["plugins"] = {"enabled": ["real"]}
        pages = self.mgr().load_enabled({"home"})
        self.assertEqual(len(pages), 1)
        self.assertIsInstance(pages[0], Page)
        self.assertIsInstance(pages[0].ctx, PluginContext)   # P1：门面而非裸宿主
        self.assertEqual(pages[0].ctx.plugin_id, "real")

    # ------------------------------------------------------------ 配置
    def test_set_enabled_toggles_membership(self):
        mgr = self.mgr()
        mgr.set_enabled("hello", True)
        self.assertEqual(cfg.data["plugins"]["enabled"], ["hello"])
        mgr.set_enabled("hello2", True)
        mgr.set_enabled("hello", False)
        self.assertEqual(cfg.data["plugins"]["enabled"], ["hello2"])
        mgr.set_enabled("hello2", False)                # 关到空
        self.assertEqual(cfg.data["plugins"]["enabled"], [])

    # ------------------------------------------------------------ P1 上下文门面
    def test_plugin_context_identity_readonly_and_passthrough(self):
        pc = PluginContext(self.ctx, "hello", PluginConfigStore(Path(self._tmp.name) / "pc.json"),
                           PluginEventHub(self.ctx), PluginTasksHub())
        self.assertEqual(pc.plugin_id, "hello")
        self.assertEqual(pc.api_version, PLUGIN_API_VERSION)
        self.assertIsInstance(pc.log, PluginLog)
        self.assertIsInstance(pc.config, PluginConfig)
        self.assertIsInstance(pc.events, PluginEventsView)
        self.assertIsInstance(pc.tasks, PluginTasksView)
        # 身份只读：插件代码改不了（施工单 §3.1 / 验收 §8）
        with self.assertRaises(AttributeError):
            pc.plugin_id = "forge"
        with self.assertRaises(AttributeError):
            pc.api_version = 99
        # 复审修正：槽位也封死——改身份 / 换宿主 / 换日志 / 换配置视图 / 删除统统拒写
        for name in ("_pid", "_host", "log", "config", "events", "tasks"):
            with self.assertRaises(AttributeError):
                setattr(pc, name, None)
            with self.assertRaises(AttributeError):
                delattr(pc, name)
        self.assertEqual(pc.plugin_id, "hello")       # 折腾一轮后身份未动
        # 复审二次修正：其余属性写 / 删恢复旧宿主行为——写进门面落到宿主命名空间
        pc.plugin_note = "hi"
        self.assertEqual(self.ctx.plugin_note, "hi")           # 宿主可见（共享）
        self.assertEqual(pc.plugin_note, "hi")                 # 门面读回
        delattr(pc, "plugin_note")
        self.assertFalse(hasattr(self.ctx, "plugin_note"))
        with self.assertRaises(AttributeError):
            delattr(pc, "plugin_note")                         # 宿主上也没了
        # 宿主属性透传：读得到、宿主缺失时 AttributeError
        self.assertEqual(pc.host_marker, "host-ok")
        with self.assertRaises(AttributeError):
            pc.no_such_attribute_anywhere

    def test_plugin_log_prefix_immutable(self):
        log = PluginLog("hello")
        with self.assertRaises(AttributeError):
            log._prefix = "plugin/forged"
        with self.assertRaises(AttributeError):
            delattr(log, "_prefix")
        with patch.object(crash_mod, "note") as note:
            log.info("still-hello")
        self.assertIn("plugin/hello still-hello", note.call_args.args[0])

    def test_setup_receives_context_with_identity(self):
        self._put(self.builtin, "hello", IDENT)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        self.mgr().load_enabled({"home"})
        self.assertEqual(self._flag(self.builtin, "hello").read_text(encoding="utf-8"),
                         f"hello|{PLUGIN_API_VERSION}")

    def test_package_plugin_gets_context(self):
        (self.external / "pack").mkdir(parents=True)
        (self.external / "pack" / "__init__.py").write_text(PACK_INIT, encoding="utf-8")
        cfg.data["plugins"] = {"enabled": ["pack"]}
        self.mgr().load_enabled({"home"})
        flag = self.external / "pack" / "pack.flag"
        self.assertEqual(flag.read_text(encoding="utf-8"), "pack")

    def test_log_lines_carry_plugin_id(self):
        self._put(self.builtin, "hello", LOGGER)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        with patch.object(crash_mod, "note") as note, \
                patch.object(crash_mod, "warn") as warn:
            self.mgr().load_enabled({"home"})
        notes = [c.args[0] for c in note.call_args_list]
        warns = [c.args[0] for c in warn.call_args_list]
        self.assertTrue(any("plugin/hello 信息一" in t for t in notes))
        self.assertTrue(any("plugin/hello 警告一" in t for t in warns))
        self.assertTrue(any("plugin/hello 错误一" in t for t in warns))
        self.assertTrue(any("plugin/hello 炸了" in t and "ZeroDivisionError" in t
                            for t in warns))
        self.assertTrue(self._flag(self.builtin, "hello").exists())

    def test_log_failure_does_not_break_loading(self):
        self._put(self.builtin, "hello", LOGGER)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        with patch.object(crash_mod, "note", side_effect=RuntimeError("盘炸了")), \
                patch.object(crash_mod, "warn", side_effect=RuntimeError("盘炸了")):
            self.mgr().load_enabled({"home"})           # 日志全炸：插件照常 setup 完
        self.assertTrue(self._flag(self.builtin, "hello").exists())

    def test_old_page_keeps_host_context_access(self):
        self._put(self.builtin, "hostpg", HOSTPAGE)
        cfg.data["plugins"] = {"enabled": ["hostpg"]}
        pages = self.mgr().load_enabled({"home"})
        self.assertEqual(len(pages), 1)
        page = pages[0]
        self.assertEqual(page.host_marker, "host-ok")        # setup 时透传读宿主
        self.assertIsInstance(page.ctx, PluginContext)
        self.assertEqual(page.ctx.host_marker, "host-ok")    # 页面持有门面后仍透传
        self.ctx.island = "late-bound"                       # 宿主后挂属性也能看到
        self.assertEqual(page.ctx.island, "late-bound")

    def test_setup_write_reaches_host_and_page_reads_back(self):
        # 复审二次修正：setup 里写自定义属性，页面经同一个门面仍能读取
        self._put(self.builtin, "notepg", NOTE_PAGE)
        cfg.data["plugins"] = {"enabled": ["notepg"]}
        pages = self.mgr().load_enabled({"home"})
        self.assertEqual(len(pages), 1)
        page = pages[0]
        self.assertEqual(page.note_seen, "setup 写入")          # setup 期读回
        self.assertEqual(page.ctx.plugin_note, "setup 写入")    # 页面持有门面再读
        self.assertEqual(self.ctx.plugin_note, "setup 写入")    # 落到宿主（共享可见）

    def test_disabled_plugin_creates_no_context(self):
        self._put(self.builtin, "hello", IDENT)              # 身份写在 setup 里
        self._put(self.builtin, "quiet", LOGGER)
        pages = self.mgr().load_enabled({"home"})            # enabled 为空
        self.assertEqual(pages, [])
        self.assertFalse(self._flag(self.builtin, "hello").exists())
        self.assertFalse(self._flag(self.builtin, "quiet").exists())

    def test_context_error_isolated_per_plugin(self):
        self._put(self.builtin, "badctx", BADCTX)            # 读不存在的宿主属性
        self._put(self.builtin, "hello", GOOD)
        cfg.data["plugins"] = {"enabled": ["badctx", "hello"]}
        pages = self.mgr().load_enabled({"home"})
        self.assertEqual([p.key for p in pages], ["hello", "hello2"])
        self.assertTrue(self._flag(self.builtin, "hello").exists())


class PluginConfigTests(unittest.TestCase):
    """P2 插件独立配置（施工单-P2 §7 的 11 项）。配置文件路径经构造参数注入
    临时目录，绝不碰真实 data/；cfg 照例 patch.dict + patch save。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, plugins={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.cfg_path = self.base / "plugins_config.json"
        self.builtin = self.base / "builtin"
        self.builtin.mkdir()
        self.ctx = Ctx()

    # ---- 帮手
    def store(self) -> PluginConfigStore:
        return PluginConfigStore(self.cfg_path)

    def handle(self, pid: str, store=None) -> PluginConfig:
        return PluginConfig(store if store is not None else self.store(), pid)

    def mgr(self) -> PluginManager:
        return PluginManager(self.ctx, builtin_dir=self.builtin,
                             external_dir=self.base / "data_plugins",
                             config_path=self.cfg_path)

    @staticmethod
    def _put(base: Path, name: str, src: str):
        base.mkdir(parents=True, exist_ok=True)
        (base / f"{name}.py").write_text(src, encoding="utf-8")

    # ---- 1 缺键默认值；只读不建文件（惰性零 IO）
    def test_get_missing_returns_default_without_io(self):
        h = self.handle("hello")
        self.assertIsNone(h.get("nope"))
        self.assertEqual(h.get("nope", 60), 60)
        self.assertFalse(self.cfg_path.exists())

    # ---- 2 写后可读、立即落盘、新实例从盘上读回
    def test_set_then_get_and_persist(self):
        self.handle("hello").set("interval", 120)
        self.assertEqual(self.handle("hello").get("interval"), 120)
        self.assertEqual(self.handle("hello", self.store()).get("interval"), 120)
        self.assertEqual(json.loads(self.cfg_path.read_text(encoding="utf-8")),
                         {"hello": {"interval": 120}})

    # ---- 3 同键互不影响；4 无任何途径窥视 / 指定别的命名空间
    def test_namespaces_isolated_and_unreachable(self):
        a, b = self.handle("alpha"), self.handle("beta")
        a.set("interval", 1)
        b.set("interval", 2)
        b.set("secret", "beta 专属")
        self.assertEqual(a.get("interval"), 1)
        self.assertEqual(b.get("interval"), 2)
        self.assertIsNone(a.get("secret"))            # 他家键对我是缺键
        self.assertEqual(self.handle("alpha", self.store()).get("interval"), 1)
        # API 面：PluginConfig 的方法没有一个参数能指定 plugin_id——句柄生而绑定
        import inspect
        for m in ("get", "set", "delete"):
            self.assertNotIn("pid", inspect.signature(getattr(PluginConfig, m)).parameters)

    # ---- 5 插件配置不落主程序配置键空间（setup 里真用 ctx.config）
    def test_setup_uses_config_and_main_cfg_untouched(self):
        self._put(self.builtin, "hello", CFGUSER)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        before = deepcopy(cfg.data)
        self.mgr().load_enabled({"home"})
        self.assertEqual(self.ctx.seen, ["cfg:60->120"])
        self.assertEqual(cfg.data, before)            # cfg 一尘不染
        self.assertEqual(json.loads(self.cfg_path.read_text(encoding="utf-8")),
                         {"hello": {"interval": 120}})

    # ---- 6 禁用插件后配置保留
    def test_disabled_plugin_keeps_config(self):
        self.handle("hello").set("interval", 120)
        self.mgr().set_enabled("hello", False)
        self.assertEqual(cfg.data["plugins"]["enabled"], [])
        self.assertEqual(self.handle("hello").get("interval"), 120)

    # ---- 7 插件目录被移除后配置保留（重装可恢复）
    def test_removed_plugin_keeps_config(self):
        self._put(self.builtin, "hello", OFF)
        self.handle("hello").set("interval", 120)
        (self.builtin / "hello.py").unlink()
        self.assertNotIn("hello", [n for n, _ in self.mgr().discover()])
        self.assertEqual(self.handle("hello").get("interval"), 120)

    # ---- 8 文件缺失 / 损坏 / 写失败：不拖累主程序，留诊断
    def test_missing_and_broken_file_rescued(self):
        self.assertEqual(self.handle("a").get("k", "d"), "d")     # 缺失 → 空配置
        self.assertFalse(self.cfg_path.exists())
        self.cfg_path.write_text("{oops", encoding="utf-8")
        with patch.object(crash_mod, "warn") as warn:
            h = self.handle("hello")
            self.assertEqual(h.get("anything", "d"), "d")          # 损坏 → 按空继续
            h.set("k", 1)                                          # 且立即可正常写
        self.assertTrue(any("plugin-config" in c.args[0] for c in warn.call_args_list))
        broken = list(self.base.glob("plugins_config.broken-*.json"))
        self.assertEqual(len(broken), 1)
        self.assertEqual(broken[0].read_text(encoding="utf-8"), "{oops")
        self.cfg_path.write_text("[1, 2]", encoding="utf-8")       # 根非对象同样抢救
        self.assertEqual(self.handle("world").get("k", "d"), "d")
        self.assertEqual(len(list(self.base.glob("plugins_config.broken-*.json"))), 2)

    def test_write_failure_raises_and_diagnosed(self):
        h = self.handle("hello")
        h.set("k", 1)
        with patch.object(crash_mod, "warn") as warn, \
                patch.object(PluginConfigStore, "_flush_data", side_effect=OSError("盘满")):
            with self.assertRaises(OSError):
                h.set("k2", 2)                                     # 明确报错，不假成功
        self.assertTrue(any("配置写入失败" in c.args[0] for c in warn.call_args_list))
        self.assertEqual(self.handle("hello").get("k"), 1)         # 原值仍在，进程活着

    # ---- 复审修正 2：写入失败磁盘与内存都停在旧值（覆盖已有键 / 删除）
    def test_overwrite_write_failure_keeps_old_value(self):
        h = self.handle("hello")
        h.set("k", 1)
        with patch.object(PluginConfigStore, "_flush_data", side_effect=OSError("盘满")):
            with self.assertRaises(OSError):
                h.set("k", 2)
        self.assertEqual(h.get("k"), 1)                            # 内存回滚
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk["hello"]["k"], 1)                    # 磁盘原值
        self.assertNotIn("k2", disk["hello"])

    def test_delete_write_failure_keeps_value(self):
        h = self.handle("hello")
        h.set("k", 1)
        with patch.object(PluginConfigStore, "_flush_data", side_effect=OSError("盘满")):
            with self.assertRaises(OSError):
                h.delete("k")
        self.assertEqual(h.get("k"), 1)                            # 内存没删
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk["hello"]["k"], 1)                    # 磁盘也没删

    # ---- 复审修正 1：存取双方独立副本，嵌套结构一并隔离
    def test_get_returns_independent_copy(self):
        h = self.handle("hello")
        h.set("conf", {"a": [1, 2]})
        got = h.get("conf")
        got["a"].append(999)
        got["new"] = "x"
        self.assertEqual(h.get("conf"), {"a": [1, 2]})             # 内存存储未被改
        self.assertEqual(self.handle("hello", self.store()).get("conf"), {"a": [1, 2]})
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk["hello"]["conf"], {"a": [1, 2]})     # 磁盘未被改

    def test_set_stores_independent_copy(self):
        h = self.handle("hello")
        original = {"a": [1, 2]}
        h.set("conf", original)
        original["a"].append(999)                                  # 写入后改原对象
        original["b"] = "later"
        self.assertEqual(h.get("conf"), {"a": [1, 2]})
        self.assertEqual(self.handle("hello", self.store()).get("conf"), {"a": [1, 2]})
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk["hello"]["conf"], {"a": [1, 2]})

    # ---- 复审修正 3：混合正常与损坏命名空间——原文件留档、好的保留、盘上自愈
    def test_partial_corruption_saves_original_and_keeps_good(self):
        raw = json.dumps({"good": {"k": 1}, "bad": "文本", "bad2": [1, 2]},
                         ensure_ascii=False)
        self.cfg_path.write_text(raw, encoding="utf-8")
        with patch.object(crash_mod, "warn") as warn:
            self.assertEqual(self.handle("good").get("k"), 1)      # 正常命名空间保留
            self.assertIsNone(self.handle("bad").get("anything"))  # 坏命名空间按空
            self.assertIsNone(self.handle("bad2").get("anything"))
        warns = [c.args[0] for c in warn.call_args_list]
        self.assertTrue(any("部分命名空间损坏" in t and "另存" in t for t in warns))
        self.assertTrue(any("'bad'" in t and "'bad2'" in t for t in warns))
        broken = list(self.base.glob("plugins_config.broken-*.json"))
        self.assertEqual(len(broken), 1)
        self.assertEqual(broken[0].read_text(encoding="utf-8"), raw)   # 原始损坏文件留档
        data = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(data, {"good": {"k": 1}})                     # 盘上自愈为清洗态

    # ---- 9 类型闸门：不支持类型明确报错，不悄悄转换
    def test_unsupported_types_rejected_cleanly(self):
        h = self.handle("hello")
        for bad in (object(), ("t",), {1: "x"}, {"deep": {"k": set()}}, float("nan")):
            with self.assertRaises((TypeError, ValueError)):
                h.set("bad", bad)
        with self.assertRaises(TypeError):
            h.set("", 1)
        with self.assertRaises(TypeError):
            h.set(3, 1)
        self.assertFalse(self.cfg_path.exists())                   # 全被拒，零落盘
        h.set("nested", {"a": [1, "x", {"b": None}], "c": True, "d": 1.5})
        self.assertEqual(self.handle("hello").get("nested")["a"][2]["b"], None)

    # ---- 10 并发连续写：锁内逐次落盘，终态完整一致
    def test_concurrent_writes_consistent(self):
        store = self.store()
        hs = [PluginConfig(store, "p1"), PluginConfig(store, "p2")]

        def worker(h, tag):
            for i in range(50):
                h.set(f"{tag}_{i}", {"i": i})

        threads = [threading.Thread(target=worker, args=(hs[0], "a")),
                   threading.Thread(target=worker, args=(hs[1], "b"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        data = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(len(data["p1"]), 50)
        self.assertEqual(len(data["p2"]), 50)
        self.assertEqual(data["p1"]["a_49"], {"i": 49})

    # ---- 11 delete：存在则删并落盘，不存在则静默不动文件
    def test_delete_semantics(self):
        h = self.handle("hello")
        h.set("a", 1)
        h.delete("a")
        self.assertIsNone(h.get("a"))
        h.delete("never-existed")                     # 幂等不报错
        mtime1 = self.cfg_path.stat().st_mtime_ns
        h.delete("still-not-there")
        self.assertEqual(self.cfg_path.stat().st_mtime_ns, mtime1)   # 没动文件

    # ---- P1 门面上的 config 入口锁定（施工单验收：不能指定别的命名空间）
    def test_facade_config_locked(self):
        pc = PluginContext(self.ctx, "hello", self.store(), PluginEventHub(self.ctx), PluginTasksHub())
        with self.assertRaises(AttributeError):
            pc.config = PluginConfig(self.store(), "other")
        with self.assertRaises(AttributeError):
            delattr(pc, "config")
        self.assertEqual(pc.config._pid, "hello")


class PluginLifecycleTests(unittest.TestCase):
    """P3 生命周期（施工单-P3 §7 的 11 项）。钩子经宿主写透传把时序记进
    ctx.hook_log，状态断言用 mgr.states()（真实簿记，非 UI 文案）。"""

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
        self.builtin.mkdir()
        self.ctx = Ctx()

    def mgr(self) -> PluginManager:
        return PluginManager(self.ctx, builtin_dir=self.builtin,
                             external_dir=Path(self._tmp.name) / "data_plugins")

    def _put(self, name: str, src: str):
        self.builtin.mkdir(parents=True, exist_ok=True)
        (self.builtin / f"{name}.py").write_text(src, encoding="utf-8")

    # ---- 1 + 4：setup 后按约定时机 on_start；on_stop 按加载逆序
    def test_lifecycle_order(self):
        self._put("a", HOOKED)
        self._put("b", HOOKED)
        cfg.data["plugins"] = {"enabled": ["a", "b"]}
        m = self.mgr()
        m.load_enabled({"home"})
        self.assertEqual(self.ctx.hook_log, ["setup:a", "setup:b"])
        m.start_all()
        self.assertEqual(self.ctx.hook_log[-2:], ["start:a", "start:b"])
        m.stop_all()
        self.assertEqual(self.ctx.hook_log[-2:], ["stop:b", "stop:a"])   # 逆序清理
        self.assertEqual(m.states(), {"a": "stopped", "b": "stopped"})

    # ---- 2：无钩子的旧插件照常工作
    def test_legacy_plugin_without_hooks(self):
        self._put("hello", GOOD)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        m = self.mgr()
        pages = m.load_enabled({"home"})
        self.assertEqual([p.key for p in pages], ["hello", "hello2"])
        m.start_all()
        m.stop_all()                                   # 无钩子：两次调用都无异常
        self.assertEqual(m.states(), {"hello": "stopped"})
        self.assertEqual(self.ctx.seen, ["setup:hello"])   # setup 照常跑（GOOD 记 seen）
        self.assertEqual(self.ctx.hook_log, [])            # 没有任何钩子日志

    # ---- 3：on_start 抛错不牵连其他插件
    def test_on_start_failure_isolated(self):
        self._put("a", BADSTART)
        self._put("b", HOOKED)
        cfg.data["plugins"] = {"enabled": ["a", "b"]}
        m = self.mgr()
        m.load_enabled({"home"})
        m.start_all()                                  # a 的 on_start 抛错被吞
        self.assertEqual(m.states()["a"], "failed")
        self.assertEqual(m.states()["b"], "started")
        self.assertIn("start:b", self.ctx.hook_log)    # b 照常启动

    # ---- 4b（§3 语义固定）：on_start 失败的插件退出时照样拿到 on_stop
    def test_on_start_failed_still_gets_on_stop(self):
        self._put("a", BADSTART)
        cfg.data["plugins"] = {"enabled": ["a"]}
        m = self.mgr()
        m.load_enabled({"home"})
        m.start_all()
        self.assertEqual(m.states()["a"], "failed")
        m.stop_all()
        self.assertIn("stop:a", self.ctx.hook_log)     # setup 期资源也要清理
        self.assertEqual(m.states()["a"], "stopped")

    # ---- 5：on_stop 抛错不阻止其他插件清理
    def test_on_stop_failure_isolated(self):
        self._put("a", BADSTOP)
        self._put("b", HOOKED)
        cfg.data["plugins"] = {"enabled": ["a", "b"]}
        m = self.mgr()
        m.load_enabled({"home"})
        m.start_all()
        m.stop_all()                                   # a 的 on_stop 抛错被吞
        self.assertIn("stop:b", self.ctx.hook_log)     # b 清理到位
        self.assertIn("stop:a", self.ctx.hook_log)     # a 也拿到了清理机会
        self.assertEqual(m.states(), {"a": "stopped", "b": "stopped"})

    # ---- 6 + 9：重复触发退出只做一次有效清理
    def test_stop_idempotent_single_effective_pass(self):
        self._put("a", HOOKED)
        cfg.data["plugins"] = {"enabled": ["a"]}
        m = self.mgr()
        m.load_enabled({"home"})
        m.start_all()
        m.stop_all()
        stops = [l for l in self.ctx.hook_log if l.startswith("stop:")]
        self.assertEqual(stops, ["stop:a"])
        m.stop_all()                                   # 二次触发：直接返回
        m.start_all()                                  # 退出后再启动：无钩子再跑
        stops = [l for l in self.ctx.hook_log if l.startswith("stop:")]
        starts = [l for l in self.ctx.hook_log if l.startswith("start:")]
        self.assertEqual(stops, ["stop:a"])            # 仍然只有一次
        self.assertEqual(starts, ["start:a"])

    # ---- 7：setup 失败的插件不进启动钩子、也不进清理
    def test_setup_failed_never_enters_lifecycle(self):
        self._put("a", SETUP_FAIL_HOOKS)
        self._put("b", HOOKED)
        cfg.data["plugins"] = {"enabled": ["a", "b"]}
        m = self.mgr()
        m.load_enabled({"home"})
        self.assertEqual(m.states()["a"], "failed")
        m.start_all()
        self.assertNotIn("start:a", self.ctx.hook_log)
        self.assertIn("start:b", self.ctx.hook_log)
        m.stop_all()
        self.assertNotIn("stop:a", self.ctx.hook_log)  # 没到过 loaded：不在清理范围
        self.assertIn("stop:b", self.ctx.hook_log)

    # ---- 8：未启用插件没有生命周期调用
    def test_disabled_plugin_no_lifecycle(self):
        self._put("quiet", HOOKED)
        self._put("hello", HOOKED)
        cfg.data["plugins"] = {"enabled": ["hello"]}
        m = self.mgr()
        m.load_enabled({"home"})
        m.start_all()
        m.stop_all()
        self.assertNotIn(":quiet", "".join(self.ctx.hook_log))
        self.assertEqual(m.states()["quiet"], "disabled")

    # ---- 10：有限慢钩子全部执行完、按逆序清理。注意口径：本测试只证明
    #      「有限工作量的钩子会被完整执行」；管理器**不能**限制任意插件的
    #      执行时长——阻塞限制是契约约束（on_stop 必须快速返回，违约仍可能
    #      阻塞退出），见 stop_all docstring 与接口规范 §4.2。
    def test_stop_runs_all_slow_hooks_in_reverse(self):
        self._put("a", SLOWSTOP)
        self._put("b", SLOWSTOP)
        cfg.data["plugins"] = {"enabled": ["a", "b"]}
        m = self.mgr()
        m.load_enabled({"home"})
        m.start_all()
        m.stop_all()
        self.assertEqual([l for l in self.ctx.hook_log if l.startswith("stop:")],
                         ["stop:b", "stop:a"])         # 慢钩子全执行 + 逆序清理
        self.assertEqual(m.states(), {"a": "stopped", "b": "stopped"})

    # ---- 簿记卫生：states() 是副本；list_all 的 loaded / state 字段与真实一致
    def test_states_snapshot_and_list_all_fields(self):
        self._put("a", HOOKED)
        self._put("quiet", HOOKED)
        cfg.data["plugins"] = {"enabled": ["a"]}
        m = self.mgr()
        m.load_enabled({"home"})
        m.start_all()
        snap = m.states()
        snap["a"] = "tampered"
        self.assertEqual(m.states()["a"], "started")   # 快照改动不回写
        info = {x["name"]: x for x in m.list_all()}
        self.assertTrue(info["a"]["loaded"] and info["a"]["state"] == "started")
        self.assertFalse(info["quiet"]["loaded"])
        self.assertEqual(info["quiet"]["state"], "disabled")


# ---- P4 夹具 ----------------------------------------------------------------
EVT_SUB = '''
def setup(ctx):
    ctx.got = []
    ctx.sub = ctx.events.subscribe("media.changed", lambda d: ctx.got.append(d))
    return []
'''

TASKER = '''
import time


def setup(ctx):
    def runner(task):
        while not task.cancel_requested:
            time.sleep(0.01)
        return "cooperative"

    ctx.task = ctx.tasks.submit(runner)

    def followup(task):
        return "queued-done"

    ctx.task2 = ctx.tasks.submit(followup)
    return []


def on_stop(ctx):
    ctx.hook_log.append(("stop", ctx.task.cancel_requested, ctx.task2.state))
'''


class FakeSvc(QtCore.QObject):
    """四路目录事件的假源：信号名与真实服务一致（PluginEventHub 按
    _PLUGIN_EVENTS 目录查「服务名 / 信号名」接线）。"""


    changed = QtCore.Signal(dict)
    notified = QtCore.Signal(dict)
    new_mail = QtCore.Signal(dict)
    alert = QtCore.Signal(dict)


class PluginEventsTests(unittest.TestCase):
    """P4 事件接口（施工单-P4 §7 的 1–5、10 + 递归防护 / 去重 / 退出退订）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.main_tid = threading.get_ident()

    def setUp(self):
        for o in (patch.dict(cfg.data, plugins={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.builtin = Path(self._tmp.name) / "builtin"
        self.builtin.mkdir()
        self.ctx = Ctx()
        self.ctx.media = FakeSvc()
        self.ctx.notify = FakeSvc()
        self.ctx.mailcheck = FakeSvc()
        self.ctx.stocks = FakeSvc()
        self.hub = PluginEventHub(self.ctx)

    def view(self, pid: str = "a") -> PluginEventsView:
        return PluginEventsView(self.hub, pid)

    def _put(self, name: str, src: str):
        (self.builtin / f"{name}.py").write_text(src, encoding="utf-8")

    def mgr(self) -> PluginManager:
        return PluginManager(self.ctx, builtin_dir=self.builtin,
                             external_dir=Path(self._tmp.name) / "data_plugins")

    # ---- 1：订阅指定事件后收到正确载荷（主线程发射 = 同步分发）
    def test_subscribe_receives_payload_on_main_thread(self):
        got = []
        self.view().subscribe("media.changed",
                              lambda d: got.append((threading.get_ident(), d)))
        payload = {"title": "曲一", "playing": True, "has_session": True}
        self.ctx.media.changed.emit(payload)
        self.assertEqual([t for t, _ in got], [self.main_tid])   # 回调在 Qt 主线程
        self.assertEqual(got[0][1], payload)

    # ---- 10：跨线程发射（media.changed 真实场景是 floatisle-media 线程）
    def test_cross_thread_signal_delivered_on_main_thread(self):
        got = []
        self.view().subscribe("notify.notified", lambda d: got.append((threading.get_ident(), d)))
        t = threading.Thread(target=lambda: self.ctx.notify.notified.emit({"app": "x"}))
        t.start()
        t.join(5)
        deadline = time.time() + 5
        while not got and time.time() < deadline:
            QtWidgets.QApplication.processEvents()
        self.assertTrue(got)
        self.assertEqual(got[0][0], self.main_tid)               # 投递回主线程
        self.assertEqual(got[0][1], {"app": "x"})

    # ---- 2：取消订阅后不再收到事件（cancel 幂等）
    def test_unsubscribe_stops_delivery(self):
        got = []
        sub = self.view().subscribe("stocks.alert", lambda d: got.append(d))
        self.ctx.stocks.alert.emit({"code": "sh000001"})
        self.assertEqual(len(got), 1)
        sub.cancel()
        sub.cancel()                                   # 幂等：二次取消不炸
        self.ctx.stocks.alert.emit({"code": "sz399001"})
        self.assertEqual(len(got), 1)

    # ---- 载荷契约：订阅者之间、订阅者与发布方之间互不能通过载荷互通修改
    def test_payload_isolated_between_subscribers_and_publisher(self):
        got1, got2 = [], []

        def second(d):
            got2.append(d)
            d["title"] = "篡改"                        # 订阅者改自己的副本

        self.view("a").subscribe("media.changed", lambda d: got1.append(d))
        self.view("b").subscribe("media.changed", second)
        payload = {"title": "曲一"}
        self.ctx.media.changed.emit(payload)
        payload["title"] = "发布后改"                  # 发布方事后改原件
        self.assertEqual(got1[0]["title"], "曲一")     # a 的副本不受 b 篡改 / 原件改动影响
        self.assertEqual(got2[0]["title"], "篡改")     # b 改的只是自己的副本

    # ---- 4：回调异常不影响其他订阅者，诊断带插件 ID 与事件名
    def test_callback_exception_isolated_and_diagnosed(self):
        got = []

        def boom(d):
            raise RuntimeError("回调炸了")

        self.view("a").subscribe("notify.notified", boom)
        self.view("b").subscribe("notify.notified", lambda d: got.append(d))
        with patch.object(crash_mod, "warn") as warn:
            self.ctx.notify.notified.emit({"app": "x"})
        self.assertEqual(got, [{"app": "x"}])          # b 不受 a 炸影响
        texts = [c.args[0] for c in warn.call_args_list]
        self.assertTrue(any("plugin/a" in t and "notify.notified" in t for t in texts))

    # ---- 5：未登记事件不能冒充主程序事件；保留事件不得发布；命名空间强制
    def test_name_rules(self):
        with self.assertRaises(ValueError):
            self.view().subscribe("app.ready", lambda d: None)     # 未登记名字
        with self.assertRaises(ValueError):
            self.view().subscribe("random_thing", lambda d: None)  # 非 plugin. 前缀
        with self.assertRaises(ValueError):
            self.view("a").publish("media.changed", {})            # 保留事件
        with self.assertRaises(ValueError):
            self.view("a").publish("plugin.other.x", {})           # 别人的命名空间
        with self.assertRaises(TypeError):
            self.view().subscribe("plugin.a.x", "not-callable")    # 回调必须可调用
        hub = PluginEventHub(Ctx())                    # 来源服务缺失：明确报错
        with self.assertRaises(RuntimeError):
            PluginEventsView(hub, "a").subscribe("media.changed", lambda d: None)

    def test_plugin_namespace_subscribe_and_publish(self):
        got = []
        self.view("b").subscribe("plugin.a.tick", lambda d: got.append(d))
        self.view("a").publish("plugin.a.tick", {"n": 3})
        self.assertEqual(got, [{"n": 3}])

    # ---- 重复订阅去重：同一 (插件, 事件, 回调) 返回既有句柄，只投递一份
    def test_duplicate_subscribe_deduped(self):
        got = []

        def cb(d):
            got.append(d)

        s1 = self.view().subscribe("plugin.a.tick", cb)
        s2 = self.view().subscribe("plugin.a.tick", cb)
        self.assertIs(s1, s2)
        self.view("a").publish("plugin.a.tick", {"n": 1})
        self.assertEqual(got, [{"n": 1}])

    # ---- 递归防护：回调内再发布同一事件被拒，不形成事件循环
    def test_same_event_recursion_rejected(self):
        got = []
        view = self.view("a")

        def cb(d):
            got.append(d)
            view.publish("plugin.a.loop", {"n": d["n"]})

        view.subscribe("plugin.a.loop", cb)
        with patch.object(crash_mod, "warn") as warn:
            view.publish("plugin.a.loop", {"n": 1})
        self.assertEqual(got, [{"n": 1}])              # 没有自我循环
        self.assertTrue(any("递归" in c.args[0] for c in warn.call_args_list))

    # ---- 递归防护：不同事件链式嵌套到深度上限即拒绝
    def test_nested_publish_depth_capped(self):
        got = []
        n_events = _EVENT_RECURSION_MAX + 4

        def make_cb(i):
            def cb(d):
                got.append(i)
                self.view("a").publish(f"plugin.a.ev{i + 1}", None)
            return cb

        for i in range(n_events):
            self.view("a").subscribe(f"plugin.a.ev{i}", make_cb(i))
        with patch.object(crash_mod, "warn") as warn:
            self.view("a").publish("plugin.a.ev0", None)
        self.assertEqual(got, list(range(_EVENT_RECURSION_MAX)))   # 8 层后拒绝
        self.assertTrue(any("嵌套" in c.args[0] for c in warn.call_args_list))

    # ---- 复审修正 3：接线失败（来源服务缺失）整体回滚，修复后重新订阅成功
    def test_subscribe_wire_failure_rollback_recovers(self):
        bare = Ctx()
        hub = PluginEventHub(bare)                     # 没有任何来源服务
        view = PluginEventsView(hub, "a")
        with self.assertRaises(RuntimeError):
            view.subscribe("media.changed", lambda d: None)
        self.assertEqual(hub._subs, {})                # 不留无效订阅
        self.assertEqual(hub._slots, {})               # 不留错误接线记录
        bare.media = FakeSvc()                         # 修复：补上来源服务
        got = []
        sub = view.subscribe("media.changed", lambda d: got.append(d))
        bare.media.changed.emit({"title": "曲一"})
        self.assertEqual(got, [{"title": "曲一"}])     # 重新订阅可用
        sub.cancel()

    # ---- 复审修正 3：connect 抛错回滚，不残留 _slots；其他事件既有订阅不受影响
    def test_subscribe_connect_failure_rolls_back_and_others_unaffected(self):
        class BoomSig:
            def connect(self, slot):
                raise RuntimeError("connect 炸了")

            def disconnect(self, slot):
                pass

        class BoomSvc:
            changed = BoomSig()

        self.ctx.media = BoomSvc()                     # 接线必炸的假服务
        got_other = []
        self.view("b").subscribe("notify.notified", lambda d: got_other.append(d))
        with self.assertRaises(RuntimeError):
            self.view("a").subscribe("media.changed", lambda d: None)
        self.assertIsNone(self.hub._subs.get("media.changed"))    # 无效订阅已回滚
        self.assertNotIn("media.changed", self.hub._slots)        # 无残留 _slots
        self.ctx.media = FakeSvc()                     # 修复后重新订阅成功
        got = []
        self.view("a").subscribe("media.changed", lambda d: got.append(d))
        self.ctx.media.changed.emit({"title": "曲一"})
        self.assertEqual(got, [{"title": "曲一"}])
        self.ctx.notify.notified.emit({"app": "x"})    # b 的既有订阅不受影响
        self.assertEqual(got_other, [{"app": "x"}])

    # ---- 3：stop_all 自动退订并关闸（插件没手动取消也清干净）
    def test_stop_all_cancels_subscriptions_and_closes_facilities(self):
        self._put("a", EVT_SUB)
        cfg.data["plugins"] = {"enabled": ["a"]}
        m = self.mgr()
        m.load_enabled({"home"})
        m.start_all()
        self.ctx.media.changed.emit({"title": "曲一"})
        self.assertEqual(self.ctx.got, [{"title": "曲一"}])
        m.stop_all()                                   # 插件没有手动退订
        self.ctx.media.changed.emit({"title": "曲二"})
        self.assertEqual(self.ctx.got, [{"title": "曲一"}])        # 退订生效
        facade = m._facades["a"]
        with self.assertRaises(RuntimeError):
            facade.events.subscribe("media.changed", lambda d: None)
        with self.assertRaises(RuntimeError):
            facade.events.publish("plugin.a.x", {})
        with self.assertRaises(RuntimeError):
            facade.tasks.submit(lambda task: None)
        self.assertEqual(m.states(), {"a": "stopped"})


class PluginTasksTests(unittest.TestCase):
    """P4 后台任务（施工单-P4 §7 的 6–9、11–13）。共享池占位任务一律
    gate.wait(10) 兜底 + addCleanup 放行，绝不把线程池堵死留给后续用例。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, plugins={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ctx = Ctx()
        self.hub = PluginTasksHub()
        self.view = PluginTasksView(self.hub, "a")
        self._gates = []

    def _block_pool(self, n: int) -> threading.Event:
        """占住共享线程池 n 个 worker；闸门登记到 cleanup，用例结束统一放行。"""
        gate = threading.Event()
        for _ in range(n):
            bg_mod.submit_bg(lambda: gate.wait(10))
        self.addCleanup(gate.set)
        return gate

    def _wait_state(self, task: PluginTask, state: str, timeout: float = 5.0):
        deadline = time.monotonic() + timeout
        while task.state != state and time.monotonic() < deadline:
            time.sleep(0.005)
        return task.state

    # ---- 6：执行、完成、结果读取（工作函数签名 fn(task, *args)）
    def test_submit_result_and_state(self):
        t = self.view.submit(lambda task, x, y: x + y, 1, 2)
        self.assertEqual(t.result(10), 3)
        self.assertEqual(t.state, "done")
        self.assertTrue(t.done)
        self.assertFalse(t.cancel_requested)
        self.assertFalse(t.cancel())                   # 已结束：取消无效

    # ---- 7（排队）：取消排队任务 → 真取消，工作函数不再执行
    def test_cancel_queued_never_runs(self):
        gate = self._block_pool(8)                     # 8 个 worker 全占住
        ran = []
        t = self.view.submit(lambda task: ran.append(1))
        self.assertEqual(self._wait_state(t, "queued"), "queued")
        self.assertTrue(t.cancel())                    # 排队中：真取消
        self.assertEqual(t.state, "cancelled")
        self.assertTrue(t.done)
        self.assertFalse(t.cancel())                   # 已取消：再取消无效
        gate.set()
        time.sleep(0.2)                                # worker 释放后也不会跑它
        self.assertEqual(ran, [])

    # ---- 7（运行中）+ 复审修正：协作式取消——句柄经第一个参数传入，工作函数
    #      从第一条指令就能读取消状态（不依赖 submit 返回后才赋值的闭包变量）
    def test_cancel_running_requests_cooperation(self):
        seen = []

        def worker(task):
            seen.append((isinstance(task, PluginTask), task.cancel_requested))
            deadline = time.monotonic() + 10
            while not task.cancel_requested and time.monotonic() < deadline:
                time.sleep(0.01)
            return "stopped"

        t = self.view.submit(worker)
        self.assertEqual(self._wait_state(t, "running"), "running")
        self.assertFalse(t.cancel())                   # 运行中：只记请求
        self.assertTrue(t.cancel_requested)
        self.assertEqual(t.result(10), "stopped")      # 工作函数自行响应退出
        self.assertEqual(t.state, "done")
        self.assertEqual(seen, [(True, False)])        # 开局即拿到句柄、开局未请求取消

    # ---- 8：任务异常被隔离并记录，其他任务不受影响
    def test_task_failure_isolated_and_diagnosed(self):
        def boom(task):
            raise RuntimeError("任务炸了")

        with patch.object(crash_mod, "warn") as warn:
            t = self.view.submit(boom)
            with self.assertRaises(RuntimeError):
                t.result(10)
        self.assertEqual(t.state, "failed")
        self.assertIsInstance(t.exception(), RuntimeError)
        self.assertTrue(t.done)
        texts = [c.args[0] for c in warn.call_args_list]
        self.assertTrue(any("plugin/a" in x and "RuntimeError" in x for x in texts))
        t2 = self.view.submit(lambda task: "ok")       # 别的任务照常
        self.assertEqual(t2.result(10), "ok")

    # ---- 11：在册（排队+运行）超上限 → 当场拒绝，可观测；插件间上限互相独立
    def test_per_plugin_cap_rejects_and_isolates(self):
        gate = self._block_pool(8)                     # 池全占住：提交即排队
        tasks = [self.view.submit(lambda task: None) for _ in range(_TASK_ACTIVE_MAX)]
        self.assertTrue(all(x.state == "queued" for x in tasks))
        with self.assertRaises(RuntimeError):
            self.view.submit(lambda task: None)        # 第 17 个被拒
        other = PluginTasksView(self.hub, "b").submit(lambda task: None)   # b 不受 a 上限牵连
        self.assertEqual(other.state, "queued")
        gate.set()
        for x in tasks:
            x.result(10)                               # 放行后排队的全部跑完
        other.result(10)
        t = self.view.submit(lambda task: "again")     # 在册清空后可再提交
        self.assertEqual(t.result(10), "again")

    # ---- 9 + 12：stop_all 请求取消（queued 真取消 / running 协作请求）、
    #      拒绝新提交、钩子照常执行且不等待任务
    def test_stop_all_cancels_tasks_rejects_submit_and_hooks_run(self):
        builtin = Path(self._tmp.name) / "builtin"
        builtin.mkdir()
        (builtin / "a.py").write_text(TASKER, encoding="utf-8")
        cfg.data["plugins"] = {"enabled": ["a"]}
        m = PluginManager(self.ctx, builtin_dir=builtin,
                          external_dir=Path(self._tmp.name) / "data_plugins")
        gate = self._block_pool(7)                     # 7 个占住，留 1 个给 runner
        m.load_enabled({"home"})                       # setup：runner 上 worker，followup 排队
        self.assertEqual(self._wait_state(self.ctx.task, "running"), "running")
        self.assertEqual(self.ctx.task2.state, "queued")
        m.stop_all()                                   # 关闸 + 请求取消 + 跑钩子，不 join
        self.assertEqual(self.ctx.hook_log[-1], ("stop", True, "cancelled"))
        self.assertEqual(self.ctx.task2.state, "cancelled")
        with self.assertRaises(RuntimeError):          # 退出后拒绝新任务
            m._facades["a"].tasks.submit(lambda task: None)
        self.assertEqual(self.ctx.task.result(10), "cooperative")  # 协作退出后取值
        gate.set()

    # ---- 12：退出不等待卡住的任务（不 join，立即返回）
    def test_exit_does_not_wait_for_stuck_task(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        t = self.view.submit(lambda task: gate.wait(10))   # 卡住的任务
        self.assertEqual(self._wait_state(t, "running"), "running")
        t0 = time.monotonic()
        self.hub.close()                               # stop_all 内的同一逻辑
        self.assertLess(time.monotonic() - t0, 1.0)    # 不 join：立即返回
        self.assertTrue(t.cancel_requested)
        self.assertEqual(t.state, "running")           # 无强杀：仍在跑
        gate.set()
        t.result(10)                                   # 放行后自然完成

    # ---- 复审修正 1：submit 与 close 并发——close 后必拒新任务、已接受的
    #      任务全部可取消（排队真取消）、无遗留在册、无重复登记
    def test_submit_close_race_no_leak(self):
        gate = self._block_pool(8)                     # 池占住：任务全部排队，状态可断言
        accepted, refused = [], []
        stop_flag = threading.Event()

        def hammer():
            for _ in range(60):
                if stop_flag.is_set():
                    break
                try:
                    accepted.append(self.view.submit(lambda task: None))
                except RuntimeError:
                    refused.append(1)

        th = threading.Thread(target=hammer)
        th.start()
        time.sleep(0.05)                               # 让提交先跑一小段
        self.hub.close()                               # 与提交并发关闸
        stop_flag.set()
        th.join(5)
        with self.assertRaises(RuntimeError):          # close 之后必然拒绝
            self.view.submit(lambda task: None)
        self.assertGreaterEqual(len(refused), 1)       # 上限或关闸至少拒了一个
        self.assertLessEqual(len(accepted), _TASK_ACTIVE_MAX)
        ids = [id(t) for t in accepted]
        self.assertEqual(len(ids), len(set(ids)))      # 无重复登记
        for t in accepted:                             # 池被占住：close 时全在排队 → 真取消
            self.assertEqual(t.state, "cancelled")
            self.assertTrue(t.done)
        self.assertFalse(self.hub._active.get("a"))    # 无遗留在册名额
        gate.set()

    # ---- 复审修正 1：提交失败（池拒绝）不遗留占名额的在册登记
    def test_submit_failure_rolls_back_registration(self):
        with patch.object(plugin_mod, "submit_bg", side_effect=RuntimeError("池炸了")):
            with self.assertRaises(RuntimeError):
                self.view.submit(lambda task: None)
        self.assertEqual(self.hub._active, {})         # 登记已回滚
        t = self.view.submit(lambda task: "ok")        # 恢复后正常提交
        self.assertEqual(t.result(10), "ok")
        self.assertEqual(self.hub._active, {})         # 跑完即在册清零

    # ---- 13：空插件系统不新增线程或定时器
    def test_empty_plugin_system_no_new_threads(self):
        builtin = Path(self._tmp.name) / "builtin"
        builtin.mkdir()
        before = threading.active_count()
        m = PluginManager(self.ctx, builtin_dir=builtin,
                          external_dir=Path(self._tmp.name) / "data_plugins")
        self.assertEqual(m.load_enabled({}), [])       # 空启用列表：零扫描零设施
        m.start_all()
        m.stop_all()
        self.assertEqual(threading.active_count(), before)   # 纯 Python 设施：无线程


if __name__ == "__main__":
    unittest.main()
