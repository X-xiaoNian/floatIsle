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
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from floatisle.core import crash as crash_mod
from floatisle.core.config import cfg
from floatisle.core.plugin import PLUGIN_API_VERSION, PluginContext, PluginLog, PluginManager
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


class Ctx:
    def __init__(self):
        self.seen = []                       # 撞 P1 正式 API 的 log 改名避让
        self.host_marker = "host-ok"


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
        pc = PluginContext(self.ctx, "hello")
        self.assertEqual(pc.plugin_id, "hello")
        self.assertEqual(pc.api_version, PLUGIN_API_VERSION)
        self.assertIsInstance(pc.log, PluginLog)
        # 身份只读：插件代码改不了（施工单 §3.1 / 验收 §8）
        with self.assertRaises(AttributeError):
            pc.plugin_id = "forge"
        with self.assertRaises(AttributeError):
            pc.api_version = 99
        # 复审修正：槽位也封死——改身份 / 换宿主 / 换日志 / 删除统统拒写
        for name in ("_pid", "_host", "log"):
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


if __name__ == "__main__":
    unittest.main()
