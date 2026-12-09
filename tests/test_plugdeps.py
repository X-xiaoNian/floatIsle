# -*- coding: utf-8 -*-
"""插件依赖声明与检查（core/plugdeps.py，P5）的测试。

覆盖施工单 §7 的十二项：Python 版本、包存在/缺失/不符、导入名→发行名映射、
元信息缺失与格式错误、插件间依赖（存在/缺失/环/不可用）、检查失败的插件不被
导入、未启用插件不执行入口代码、检查过程不改环境、单插件失败不牵连他人、
以及旧插件加载测试仍通过（由 test_plugins.py 保证）。

全部用例只碰临时目录与注入的 `Env` 快照，不读真实 data/、不写 config.json；
`PluginManager(env=...)` 是构造参数注入（生产路径默认 `Env.from_runtime()`）。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from floatisle.core import plugdeps
from floatisle.core.config import cfg
from floatisle.core.plugin import PluginManager

PLUGIN = '''
from pathlib import Path
Path(__file__).with_suffix(".flag").write_text("imported", encoding="utf-8")


def setup(ctx):
    ctx.seen.append("setup:" + Path(__file__).stem)
    return []
'''

CYCLE_A = '''
from pathlib import Path
Path(__file__).with_suffix(".flag").write_text("imported", encoding="utf-8")


def setup(ctx):
    ctx.seen.append("setup:a")
    return []
'''

CYCLE_B = '''
from pathlib import Path
Path(__file__).with_suffix(".flag").write_text("imported", encoding="utf-8")


def setup(ctx):
    ctx.seen.append("setup:b")
    return []
'''

#: import 阶段就炸：flag 不会落地（证明入口代码一个字节都没执行）
IMPORT_FAILS = '''
from pathlib import Path
raise RuntimeError("boom at import")


def setup(ctx):
    ctx.seen.append("setup:boom")
    return []
'''

#: import 成功、setup 里炸：flag 落地但 setup 记录不到，状态必须是 failed
SETUP_FAILS = '''
from pathlib import Path
Path(__file__).with_suffix(".flag").write_text("imported", encoding="utf-8")


def setup(ctx):
    raise RuntimeError("boom at setup")
'''


class Ctx:
    def __init__(self):
        self.seen = []


# ---------------------------------------------------------------- 版本与约束


class VersionTests(unittest.TestCase):

    def test_parse_and_compare(self):
        self.assertEqual(plugdeps.compare_versions("1.0", "1.0.0"), 0)
        self.assertEqual(plugdeps.compare_versions("1.2", "1.10"), -1)   # 数字比较，不是字典序
        self.assertEqual(plugdeps.compare_versions("2.0", "1.9.9"), 1)
        self.assertIsNone(plugdeps.compare_versions("1.0", "latest"))
        self.assertIsNone(plugdeps.parse_version(""))

    def test_prerelease_ordering(self):
        chain = ["1.0.dev1", "1.0a1", "1.0b2", "1.0rc1", "1.0", "1.0.post1"]
        keys = [plugdeps.parse_version(v) for v in chain]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(set(keys)), len(keys))

    def test_local_version_sorts_after_release(self):
        self.assertEqual(plugdeps.compare_versions("1.0+abc", "1.0"), 1)
        self.assertEqual(plugdeps.compare_versions("1.0+1", "1.0+2"), -1)

    def test_operators(self):
        cases = [
            ("1.2.3", ">=1.2", True),
            ("1.2.3", ">=1.3", False),
            ("1.2.3", "<2", True),
            ("1.2.3", "==1.2.3", True),
            ("1.2.3", "==1.2", False),
            ("1.2.3", "!=1.2", True),
            ("1.2.3", ">=1.0,<2.0", True),
            ("2.0.1", ">=1.0,<2.0", False),
            ("1.4.9", "~=1.4", True),
            ("1.5.0", "~=1.4", True),        # PEP 440：~=1.4 == >=1.4, ==1.*
            ("2.0.0", "~=1.4", False),
            ("1.4.9", "~=1.4.5", True),
            ("1.5.0", "~=1.4.5", False),     # ~=1.4.5 == >=1.4.5, ==1.4.*
            ("1.2.7", "==1.2.*", True),
            ("1.3.0", "==1.2.*", False),
            ("1.3.0", "!=1.2.*", True),
            ("1.2.3", "", True),
            ("1.2.3", "*", True),
            ("1.2.3", "===1.2.3", True),
        ]
        for version, spec, want in cases:
            with self.subTest(version=version, spec=spec):
                self.assertIs(want, plugdeps.matches(version, spec))

    def test_spec_problem(self):
        self.assertIsNone(plugdeps.spec_problem(">=1.0"))
        self.assertIsNone(plugdeps.spec_problem(""))
        self.assertIsNone(plugdeps.spec_problem("*"))
        self.assertIsNotNone(plugdeps.spec_problem(None))
        self.assertIsNotNone(plugdeps.spec_problem(1.0))
        self.assertIsNotNone(plugdeps.spec_problem(">=1.0,<"))   # 子句不完整
        self.assertIsNone(plugdeps.spec_problem(">=1.0,"))       # 末尾逗号容忍
        self.assertIsNotNone(plugdeps.spec_problem(">=oops"))
        self.assertIsNotNone(plugdeps.spec_problem(">=1.2.*"))   # 通配只配 == / !=

    def test_unparseable_version_never_matches(self):
        # 「无法判断」绝不能变成「满足」
        self.assertFalse(plugdeps.matches("garbage", ">=1.0"))


# ---------------------------------------------------------------- 环境与结果


class EnvTests(unittest.TestCase):

    def test_normalize_name(self):
        self.assertEqual(plugdeps.normalize_name("PySide6-Essentials"), "pyside6-essentials")
        self.assertEqual(plugdeps.normalize_name("zope__interface"), "zope-interface")
        self.assertEqual(plugdeps.normalize_name("A.B_C"), "a-b-c")

    def test_env_lookup_and_alias(self):
        env = plugdeps.Env("3.12.10", {"PyYAML": "6.0.1", "pillow": "10.2.0"})
        self.assertEqual(env.version_of("pyyaml"), "6.0.1")
        self.assertEqual(env.version_of("yaml"), "6.0.1")        # 导入名 → 发行名
        self.assertEqual(env.version_of("PIL"), "10.2.0")
        self.assertIsNone(env.version_of("not-installed"))
        self.assertIsNone(env.version_of(""))
        self.assertIn("3.12.10", env.describe())

    def test_runtime_env_shape(self):
        plugdeps.reset_cache()
        env = plugdeps.Env.from_runtime()
        self.assertEqual(env.python_version, plugdeps.runtime_python_version())
        self.assertTrue(env.packages)
        for key in env.packages:
            self.assertEqual(key, plugdeps.normalize_name(key))


# ---------------------------------------------------------------- 元信息


class ManifestTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.dir = self.base / "pkg"
        self.dir.mkdir()

    def _write(self, name, payload, fmt="json"):
        target = self.dir / name
        text = payload if fmt != "json" else json.dumps(payload, ensure_ascii=False)
        target.write_text(text, encoding="utf-8")

    def test_manifest_path_rules(self):
        self.assertEqual(plugdeps.manifest_path("pkg", self.dir).name, "plugin.json")
        single = self.base / "single.py"
        single.write_text("", encoding="utf-8")
        self.assertEqual(plugdeps.manifest_path("single", single).name, "single.json")

    def test_missing_manifest_is_legal(self):
        self.assertEqual(plugdeps.read_manifest("pkg", self.dir), (None, None))

    def test_broken_json(self):
        self._write("plugin.json", "{oops", fmt="raw")
        meta, problem = plugdeps.read_manifest("pkg", self.dir)
        self.assertIsNone(meta)
        self.assertIn("JSON", problem)

    def test_top_level_not_object(self):
        self._write("plugin.json", [1, 2])
        meta, problem = plugdeps.read_manifest("pkg", self.dir)
        self.assertIsNone(meta)
        self.assertIn("对象", problem)

    def test_id_must_match_plugin_name(self):
        self._write("plugin.json", {"id": "other"})
        meta, problem = plugdeps.read_manifest("pkg", self.dir)
        self.assertIsNotNone(meta)
        self.assertIn("一致", problem)

    def test_field_type_errors(self):
        bad = [
            {"name": 1},
            {"version": "not-a-version"},
            {"api_version": 0},
            {"api_version": True},
            {"dependency_mode": "quantum"},
            {"dependencies": []},
            {"dependencies": {"python": 3.12}},
            {"dependencies": {"packages": []}},
            {"dependencies": {"packages": {"httpx": 1}}},
            {"dependencies": {"plugins": "other"}},
            {"dependencies": {"plugins": [""]}},
        ]
        for payload in bad:
            with self.subTest(payload=payload):
                self.assertIsNotNone(plugdeps.validate(payload, "pkg"))

    def test_clean_manifest_passes(self):
        payload = {"id": "pkg", "name": "示例", "version": "1.0.0", "api_version": 1,
                   "dependency_mode": "shared",
                   "dependencies": {"python": ">=3.11", "packages": {"httpx": None},
                                    "plugins": []}}
        self._write("plugin.json", payload)
        meta, problem = plugdeps.read_manifest("pkg", self.dir)
        self.assertIsNone(problem)
        self.assertEqual(meta["id"], "pkg")


# ---------------------------------------------------------------- 检查本体


class CheckTests(unittest.TestCase):

    def _meta(self, **deps):
        return {"id": "p", "api_version": 1, "dependencies": deps}

    def test_no_declaration_passes(self):
        report = plugdeps.check("p", None, plugdeps.Env("3.12.0", {}), {"p"}, {"p"}, 1)
        self.assertTrue(report.ok)
        self.assertEqual(report.status, plugdeps.STATUS_OK)
        self.assertEqual(report.summary(), "依赖满足")

    def test_python_satisfied_and_not(self):
        meta = self._meta(python=">=3.11")
        good = plugdeps.check("p", meta, plugdeps.Env("3.12.10", {}), {"p"}, {"p"}, 1)
        bad = plugdeps.check("p", meta, plugdeps.Env("3.10.4", {}), {"p"}, {"p"}, 1)
        self.assertTrue(good.ok)
        self.assertEqual(bad.status, plugdeps.STATUS_MISMATCH)
        self.assertIn("3.10.4", bad.summary())

    def test_python_unknown_version_is_not_satisfied(self):
        meta = self._meta(python=">=3.11")
        report = plugdeps.check("p", meta, plugdeps.Env(None, {}), {"p"}, {"p"}, 1)
        self.assertEqual(report.status, plugdeps.STATUS_UNSUPPORTED)

    def test_package_present(self):
        meta = self._meta(packages={"httpx": ">=0.27,<1.0"})
        env = plugdeps.Env("3.12.10", {"httpx": "0.28.1"})
        self.assertTrue(plugdeps.check("p", meta, env, {"p"}, {"p"}, 1).ok)

    def test_package_missing(self):
        meta = self._meta(packages={"httpx": ">=0.27"})
        report = plugdeps.check("p", meta, plugdeps.Env("3.12.10", {}), {"p"}, {"p"}, 1)
        self.assertEqual(report.status, plugdeps.STATUS_MISSING)
        self.assertIn("httpx", report.summary())
        self.assertEqual(report.checks[0]["found"], None)

    def test_package_version_mismatch(self):
        meta = self._meta(packages={"httpx": ">=0.27,<1.0"})
        env = plugdeps.Env("3.12.10", {"httpx": "0.20.0"})
        report = plugdeps.check("p", meta, env, {"p"}, {"p"}, 1)
        self.assertEqual(report.status, plugdeps.STATUS_MISMATCH)
        self.assertEqual(report.checks[0]["found"], "0.20.0")

    def test_package_import_name_maps_to_distribution(self):
        meta = self._meta(packages={"yaml": ">=6"})
        env = plugdeps.Env("3.12.10", {"pyyaml": "6.0.1"})
        report = plugdeps.check("p", meta, env, {"p"}, {"p"}, 1)
        self.assertTrue(report.ok)
        self.assertEqual(report.checks[0]["found"], "6.0.1")

    def test_package_unparseable_installed_version(self):
        meta = self._meta(packages={"weird": ">=1"})
        env = plugdeps.Env("3.12.10", {"weird": "nightly-build"})
        report = plugdeps.check("p", meta, env, {"p"}, {"p"}, 1)
        self.assertEqual(report.status, plugdeps.STATUS_UNSUPPORTED)

    def test_isolated_mode_reported_unsupported(self):
        meta = {"id": "p", "dependency_mode": "isolated"}
        report = plugdeps.check("p", meta, plugdeps.Env("3.12.10", {}), {"p"}, {"p"}, 1)
        self.assertFalse(report.mode_supported)
        self.assertEqual(report.status, plugdeps.STATUS_UNSUPPORTED)
        self.assertIn("尚未支持", report.summary())
        self.assertFalse(report.ok)

    def test_shared_and_hybrid_are_supported(self):
        for mode in ("shared", "hybrid"):
            with self.subTest(mode=mode):
                report = plugdeps.check("p", {"dependency_mode": mode},
                                        plugdeps.Env("3.12.10", {}), {"p"}, {"p"}, 1)
                self.assertTrue(report.mode_supported)
                self.assertTrue(report.ok)

    def test_api_version_mismatch(self):
        report = plugdeps.check("p", {"api_version": 2}, plugdeps.Env("3.12.10", {}),
                                {"p"}, {"p"}, 1)
        self.assertEqual(report.status, plugdeps.STATUS_UNSUPPORTED)

    def test_plugin_dependency_present_missing_and_disabled(self):
        meta = self._meta(plugins=["base"])
        env = plugdeps.Env("3.12.10", {})
        ok = plugdeps.check("p", meta, env, {"p", "base"}, {"p", "base"}, 1)
        missing = plugdeps.check("p", meta, env, {"p"}, {"p"}, 1)
        disabled = plugdeps.check("p", meta, env, {"p", "base"}, {"p"}, 1)
        self.assertTrue(ok.ok)
        self.assertEqual(missing.status, plugdeps.STATUS_MISSING)
        self.assertEqual(disabled.status, plugdeps.STATUS_UNAVAILABLE)
        self.assertIn("不会自动启用", disabled.summary())

    def test_report_serialization_and_first_status_wins(self):
        meta = self._meta(python=">=99", packages={"nope": ">=1"})
        report = plugdeps.check("p", meta, plugdeps.Env("3.12.10", {}), {"p"}, {"p"}, 1)
        self.assertEqual(report.status, plugdeps.STATUS_MISMATCH)   # 先到先得
        self.assertEqual(len(report.reasons), 2)                    # 明细全留
        data = report.to_dict()
        self.assertEqual(data["plugin_id"], "p")
        self.assertFalse(data["ok"])
        self.assertEqual(len(data["checks"]), 2)
        data["reasons"].append("x")
        self.assertEqual(len(report.reasons), 2)                    # 出参是副本

    def test_invalid_report_and_mark_unavailable(self):
        report = plugdeps.invalid_report("p", "plugin.json 不是合法 JSON")
        self.assertEqual(report.status, plugdeps.STATUS_INVALID)
        plugdeps.mark_unavailable(report, "导入失败")
        self.assertEqual(report.status, plugdeps.STATUS_INVALID)    # 首个状态不变
        self.assertIn("导入失败", report.reasons)


# ---------------------------------------------------------------- 加载顺序


class PlanLoadTests(unittest.TestCase):

    def test_no_dependencies_keeps_name_order(self):
        order, blocked = plugdeps.plan_load({"b": [], "a": [], "c": []})
        self.assertEqual(order, ["a", "b", "c"])
        self.assertEqual(blocked, {})

    def test_dependency_comes_first(self):
        order, blocked = plugdeps.plan_load({"app": ["base"], "base": []})
        self.assertEqual(order, ["base", "app"])
        self.assertEqual(blocked, {})

    def test_cycle_blocks_members_and_downstream(self):
        edges = {"a": ["b"], "b": ["a"], "cee": ["a"], "free": []}
        order, blocked = plugdeps.plan_load(edges)
        self.assertEqual(order, ["free"])
        self.assertEqual(set(blocked), {"a", "b", "cee"})
        self.assertIn("循环依赖", blocked["a"])
        self.assertIn("→", blocked["a"])
        self.assertIn("循环依赖", blocked["cee"])

    def test_self_dependency(self):
        order, blocked = plugdeps.plan_load({"solo": ["solo"]})
        self.assertEqual(order, [])
        self.assertIn("依赖了自己", blocked["solo"])

    def test_edge_outside_set_is_ignored(self):
        # 集合外的依赖在检查阶段已被判 blocked，这里不构成边
        order, blocked = plugdeps.plan_load({"only": ["ghost"]})
        self.assertEqual(order, ["only"])
        self.assertEqual(blocked, {})

    def test_unavailable_dependency_blocks_dependent(self):
        order, blocked = plugdeps.plan_load({"a": ["b"], "b": []}, {"b": "缺少依赖包 mcp"})
        self.assertEqual(order, [])
        self.assertNotIn("b", blocked)                 # 根插件的报告由调用方填
        self.assertIn("b", blocked["a"])
        self.assertIn("缺少依赖包 mcp", blocked["a"])    # 原始原因被带出来

    def test_unavailable_propagates_through_chain(self):
        edges = {"a": [], "b": ["a"], "cee": ["b"], "free": []}
        order, blocked = plugdeps.plan_load(edges, {"a": "isolated 模式不支持"})
        self.assertEqual(order, ["free"])              # 无关插件不受牵连
        self.assertEqual(set(blocked), {"b", "cee"})    # 多层传播
        self.assertIn("a", blocked["b"])
        self.assertIn("b", blocked["cee"])             # 指出直接依赖的故障插件

    def test_unavailable_and_cycle_both_block_downstream(self):
        edges = {"a": ["b"], "b": ["a"], "cee": ["a"], "solo": []}
        order, blocked = plugdeps.plan_load(edges, {"solo": "缺包"})
        self.assertEqual(order, [])
        self.assertEqual(set(blocked), {"a", "b", "cee"})
        self.assertIn("循环依赖", blocked["a"])


# ---------------------------------------------------------------- 管理器集成


class ManagerDependencyTests(unittest.TestCase):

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

    def mgr(self, env=None):
        return PluginManager(self.ctx, builtin_dir=self.builtin,
                             external_dir=self.external, env=env)

    def _put(self, name: str, src: str, meta=None):
        (self.builtin / f"{name}.py").write_text(src, encoding="utf-8")
        if meta is not None:
            (self.builtin / f"{name}.json").write_text(
                json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    def _flag(self, name: str) -> Path:
        return self.builtin / f"{name}.flag"

    def test_blocked_plugin_is_not_imported_and_others_load(self):
        meta = {"id": "needy", "dependencies": {"packages": {"httpx": ">=99"}}}
        self._put("needy", PLUGIN, meta)
        self._put("fine", PLUGIN)
        cfg.data["plugins"] = {"enabled": ["fine", "needy"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {"httpx": "0.28.1"}))
        pages = mgr.load_enabled({"home"})
        self.assertEqual(pages, [])
        self.assertFalse(self._flag("needy").exists())          # 一个字节都没执行
        self.assertTrue(self._flag("fine").exists())
        self.assertEqual(self.ctx.seen, ["setup:fine"])
        self.assertEqual(mgr.states()["needy"], "blocked")
        self.assertEqual(mgr.states()["fine"], "loaded")
        report = mgr.reports()["needy"]
        self.assertEqual(report["status"], plugdeps.STATUS_MISMATCH)
        self.assertTrue(any("httpx" in r for r in report["reasons"]))

    def test_python_version_mismatch_blocks(self):
        meta = {"id": "old", "dependencies": {"python": ">=4.0"}}
        self._put("old", PLUGIN, meta)
        cfg.data["plugins"] = {"enabled": ["old"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        self.assertEqual(mgr.load_enabled({"home"}), [])
        self.assertFalse(self._flag("old").exists())
        self.assertEqual(mgr.states()["old"], "blocked")

    def test_isolated_mode_blocks_without_import(self):
        meta = {"id": "iso", "dependency_mode": "isolated"}
        self._put("iso", PLUGIN, meta)
        cfg.data["plugins"] = {"enabled": ["iso"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        mgr.load_enabled({"home"})
        self.assertFalse(self._flag("iso").exists())
        report = mgr.reports()["iso"]
        self.assertFalse(report["mode_supported"])
        self.assertEqual(report["status"], plugdeps.STATUS_UNSUPPORTED)

    def test_broken_manifest_blocks_without_import(self):
        (self.builtin / "bad.py").write_text(PLUGIN, encoding="utf-8")
        (self.builtin / "bad.json").write_text("{not json", encoding="utf-8")
        cfg.data["plugins"] = {"enabled": ["bad"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        mgr.load_enabled({"home"})
        self.assertFalse(self._flag("bad").exists())
        self.assertEqual(mgr.reports()["bad"]["status"], plugdeps.STATUS_INVALID)

    def test_plugin_dependency_orders_setup_calls(self):
        self._put("base", PLUGIN)
        self._put("app", PLUGIN, {"id": "app", "dependencies": {"plugins": ["base"]}})
        cfg.data["plugins"] = {"enabled": ["app", "base"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        mgr.load_enabled({"home"})
        self.assertEqual(self.ctx.seen, ["setup:base", "setup:app"])
        self.assertTrue(self._flag("app").exists())

    def test_plugin_dependency_not_enabled_blocks(self):
        self._put("base", PLUGIN)
        self._put("app", PLUGIN, {"id": "app", "dependencies": {"plugins": ["base"]}})
        cfg.data["plugins"] = {"enabled": ["app"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        mgr.load_enabled({"home"})
        self.assertFalse(self._flag("app").exists())            # 不会自动启用 base
        self.assertEqual(mgr.states()["app"], "blocked")
        self.assertEqual(mgr.states()["base"], "disabled")

    def test_cycle_blocks_both(self):
        self._put("a", CYCLE_A, {"id": "a", "dependencies": {"plugins": ["b"]}})
        self._put("b", CYCLE_B, {"id": "b", "dependencies": {"plugins": ["a"]}})
        cfg.data["plugins"] = {"enabled": ["a", "b"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        self.assertEqual(mgr.load_enabled({"home"}), [])
        self.assertFalse(self._flag("a").exists())
        self.assertFalse(self._flag("b").exists())
        self.assertEqual(mgr.states(), {"a": "blocked", "b": "blocked"})
        self.assertIn("循环依赖", mgr.reports()["a"]["reasons"][-1])

    def test_blocked_dependency_blocks_dependent(self):
        # 复审修正单 1：B 缺包被 blocked，A 声明依赖 B → A 不得执行入口代码
        self._put("base", PLUGIN, {"id": "base",
                                   "dependencies": {"packages": {"httpx": ">=99"}}})
        self._put("app", PLUGIN, {"id": "app", "dependencies": {"plugins": ["base"]}})
        cfg.data["plugins"] = {"enabled": ["app", "base"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {"httpx": "0.28.1"}))
        self.assertEqual(mgr.load_enabled({"home"}), [])
        self.assertFalse(self._flag("base").exists())
        self.assertFalse(self._flag("app").exists())           # 入口代码没执行
        self.assertEqual(mgr.states(), {"app": "blocked", "base": "blocked"})
        report = mgr.reports()["app"]
        self.assertEqual(report["status"], plugdeps.STATUS_UNAVAILABLE)
        reason = report["reasons"][-1]
        self.assertIn("base", reason)                          # 指出是哪个依赖
        self.assertIn("httpx", reason)                         # 带出第一现场原因
        # 第一现场的报告仍然是完整的静态结论
        self.assertEqual(mgr.reports()["base"]["status"], plugdeps.STATUS_MISMATCH)

    def test_isolated_dependency_blocks_dependent(self):
        # 复审修正单 2：B 的 isolated 模式不支持，A 也不得加载
        self._put("iso", PLUGIN, {"id": "iso", "dependency_mode": "isolated"})
        self._put("app", PLUGIN, {"id": "app", "dependencies": {"plugins": ["iso"]}})
        cfg.data["plugins"] = {"enabled": ["app", "iso"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        self.assertEqual(mgr.load_enabled({"home"}), [])
        self.assertFalse(self._flag("iso").exists())
        self.assertFalse(self._flag("app").exists())
        self.assertEqual(mgr.states()["app"], "blocked")
        report = mgr.reports()["app"]
        self.assertEqual(report["status"], plugdeps.STATUS_UNAVAILABLE)
        self.assertIn("iso", report["reasons"][-1])
        self.assertIn("isolated", " ".join(report["reasons"]))

    def test_import_failure_blocks_dependent(self):
        # 复审修正单 3：B 静态通过但 import 阶段炸，A 不得执行入口代码
        self._put("boom", IMPORT_FAILS)
        self._put("app", PLUGIN, {"id": "app", "dependencies": {"plugins": ["boom"]}})
        cfg.data["plugins"] = {"enabled": ["app", "boom"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        self.assertEqual(mgr.load_enabled({"home"}), [])
        self.assertFalse(self._flag("boom").exists())
        self.assertFalse(self._flag("app").exists())
        self.assertEqual(mgr.states(), {"app": "blocked", "boom": "failed"})
        report = mgr.reports()["app"]
        self.assertEqual(report["status"], plugdeps.STATUS_UNAVAILABLE)
        self.assertIn("boom", report["reasons"][-1])
        self.assertIn("加载失败", report["reasons"][-1])

    def test_setup_failure_blocks_dependent(self):
        # 复审修正单 4：B 静态与 import 都过、setup 里炸，A 同样不得执行
        self._put("boom", SETUP_FAILS)
        self._put("app", PLUGIN, {"id": "app", "dependencies": {"plugins": ["boom"]}})
        cfg.data["plugins"] = {"enabled": ["app", "boom"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        self.assertEqual(mgr.load_enabled({"home"}), [])
        self.assertTrue(self._flag("boom").exists())           # import 过了
        self.assertFalse(self._flag("app").exists())           # 但依赖者没执行
        self.assertEqual(self.ctx.seen, [])                    # A 的 setup 没跑
        self.assertEqual(mgr.states(), {"app": "blocked", "boom": "failed"})

    def test_failure_propagates_through_chain(self):
        # 复审修正单 5：cee → base → app，app 运行时炸，base 与 cee 都被阻断
        self._put("app", IMPORT_FAILS)
        self._put("base", PLUGIN, {"id": "base", "dependencies": {"plugins": ["app"]}})
        self._put("cee", PLUGIN, {"id": "cee", "dependencies": {"plugins": ["base"]}})
        self._put("free", PLUGIN)
        cfg.data["plugins"] = {"enabled": ["app", "base", "cee", "free"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        mgr.load_enabled({"home"})
        self.assertEqual(mgr.states(), {"app": "failed", "base": "blocked",
                                       "cee": "blocked", "free": "loaded"})
        self.assertEqual(self.ctx.seen, ["setup:free"])        # 无关插件照常
        self.assertFalse(self._flag("base").exists())
        self.assertFalse(self._flag("cee").exists())
        for name in ("base", "cee"):
            self.assertEqual(mgr.reports()[name]["status"], plugdeps.STATUS_UNAVAILABLE)
        self.assertIn("base", mgr.reports()["cee"]["reasons"][-1])

    def test_static_failure_propagates_through_chain(self):
        # 复审修正单 1 的多层版：app 静态检查就死，base 与 cee 都不加载
        self._put("app", PLUGIN, {"id": "app",
                                  "dependencies": {"packages": {"httpx": ">=99"}}})
        self._put("base", PLUGIN, {"id": "base", "dependencies": {"plugins": ["app"]}})
        self._put("cee", PLUGIN, {"id": "cee", "dependencies": {"plugins": ["base"]}})
        self._put("free", PLUGIN)
        cfg.data["plugins"] = {"enabled": ["app", "base", "cee", "free"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {"httpx": "0.28.1"}))
        mgr.load_enabled({"home"})
        self.assertEqual(mgr.states(), {"app": "blocked", "base": "blocked",
                                       "cee": "blocked", "free": "loaded"})
        self.assertEqual(self.ctx.seen, ["setup:free"])
        for name in ("app", "base", "cee"):                    # 三个都没执行入口代码
            self.assertFalse(self._flag(name).exists(), name)
        self.assertEqual(mgr.reports()["app"]["status"], plugdeps.STATUS_MISMATCH)
        self.assertIn("app", mgr.reports()["base"]["reasons"][-1])
        self.assertIn("base", mgr.reports()["cee"]["reasons"][-1])

    def test_blocked_state_report_and_listing_agree(self):
        # 复审修正单 7：state / reports / list_all 三处对同一插件口径一致
        # （根插件保留自己的静态结论，依赖者才是 unavailable）
        self._put("base", PLUGIN, {"id": "base",
                                   "dependencies": {"packages": {"httpx": ">=99"}}})
        self._put("app", PLUGIN, {"id": "app", "dependencies": {"plugins": ["base"]}})
        cfg.data["plugins"] = {"enabled": ["app", "base"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {"httpx": "0.28.1"}))
        mgr.load_enabled({"home"})
        rows = {row["name"]: row for row in mgr.list_all()}
        reports = mgr.reports()
        expected = {"base": plugdeps.STATUS_MISMATCH,
                    "app": plugdeps.STATUS_UNAVAILABLE}
        for name, status in expected.items():
            self.assertEqual(mgr.states()[name], "blocked")
            self.assertEqual(rows[name]["state"], "blocked")
            self.assertFalse(rows[name]["loaded"])
            self.assertTrue(rows[name]["enabled"])
            self.assertEqual(rows[name]["dependency_status"], status)
            self.assertEqual(rows[name]["dependency_reasons"], reports[name]["reasons"])
        self.assertIn("base", rows["app"]["dependency_reasons"][-1])

    def test_check_leaves_environment_untouched(self):
        meta = {"id": "p", "dependencies": {"packages": {"not-installed": ">=1"}}}
        self._put("p", PLUGIN, meta)
        cfg.data["plugins"] = {"enabled": ["p"]}
        before_path = list(sys.path)
        before_mods = set(sys.modules)
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        with patch("subprocess.run") as run, patch("subprocess.Popen") as popen:
            mgr.load_enabled({"home"})
        run.assert_not_called()
        popen.assert_not_called()
        self.assertEqual(list(sys.path), before_path)
        self.assertEqual(set(sys.modules) - before_mods, set())   # 连模块都没塞
        self.assertFalse(hasattr(plugdeps, "subprocess"))          # 模块本身没有安装通道

    def test_disabled_plugin_not_checked_and_not_executed(self):
        self._put("quiet", PLUGIN, {"id": "quiet", "dependencies": {"python": ">=99"}})
        self._put("on", PLUGIN)
        cfg.data["plugins"] = {"enabled": ["on"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        mgr.load_enabled({"home"})
        self.assertFalse(self._flag("quiet").exists())
        self.assertEqual(mgr.states()["quiet"], "disabled")
        self.assertNotIn("quiet", mgr.reports())               # 未启用：不做检查

    def test_list_all_exposes_manifest_of_unloaded_plugin(self):
        self._put("idle", PLUGIN, {"id": "idle", "name": "空闲插件",
                                   "description": "声明了元信息", "version": "1.2.3",
                                   "dependency_mode": "shared"})
        info = self.mgr(env=plugdeps.Env("3.12.10", {})).list_all()
        self.assertEqual(len(info), 1)
        row = info[0]
        self.assertEqual(row["title"], "空闲插件")
        self.assertEqual(row["description"], "声明了元信息")
        self.assertEqual(row["version"], "1.2.3")
        self.assertEqual(row["dependency_mode"], "shared")
        self.assertFalse(row["enabled"] or row["loaded"])

    def test_plugin_without_manifest_still_loads(self):
        self._put("plain", PLUGIN)
        cfg.data["plugins"] = {"enabled": ["plain"]}
        mgr = self.mgr(env=plugdeps.Env("3.12.10", {}))
        mgr.load_enabled({"home"})
        self.assertEqual(mgr.states()["plain"], "loaded")
        self.assertTrue(mgr.reports()["plain"]["ok"])
        self.assertEqual(mgr.reports()["plain"]["status"], plugdeps.STATUS_OK)


if __name__ == "__main__":
    unittest.main()
