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
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from floatisle.core import crash as crash_mod
from floatisle.core.config import cfg
from floatisle.core.plugin import (
    PLUGIN_API_VERSION, PluginConfig, PluginConfigStore, PluginContext, PluginLog, PluginManager)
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
        pc = PluginContext(self.ctx, "hello", PluginConfigStore(Path(self._tmp.name) / "pc.json"))
        self.assertEqual(pc.plugin_id, "hello")
        self.assertEqual(pc.api_version, PLUGIN_API_VERSION)
        self.assertIsInstance(pc.log, PluginLog)
        self.assertIsInstance(pc.config, PluginConfig)
        # 身份只读：插件代码改不了（施工单 §3.1 / 验收 §8）
        with self.assertRaises(AttributeError):
            pc.plugin_id = "forge"
        with self.assertRaises(AttributeError):
            pc.api_version = 99
        # 复审修正：槽位也封死——改身份 / 换宿主 / 换日志 / 换配置视图 / 删除统统拒写
        for name in ("_pid", "_host", "log", "config"):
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
        pc = PluginContext(self.ctx, "hello", self.store())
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


if __name__ == "__main__":
    unittest.main()
