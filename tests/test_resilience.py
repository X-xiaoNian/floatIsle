# -*- coding: utf-8 -*-
"""G6 完成门第 3 项：异常注入与依赖缺失下的降级行为。

这些用例只证明「坏掉的那一块自己退场，别的东西照常」——
不测功能正确性（那是各自模块自己的测试），测的是恢复路径：

- 实时字幕的 numpy / 重依赖没装上时点「开始聆听」：出气泡，不冒异常；
- 分词器装不上：整句当一个不可点击的块，生词本照旧能开；
- Agent 会话目录读不了（不存在 / 是个文件 / 没权限）：该 Provider 标错并交回上次缓存，
  别的 Provider 与守望节奏不受影响；
- 数据目录不可写：crash 记账自己放弃，不把调用方拖下水。

全部在 tempfile 假目录上跑，不碰真实用户目录与 config.json。
"""
import builtins
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets  # noqa: E402

from floatisle.core import crash  # noqa: E402
from floatisle.learn import tokenizer  # noqa: E402
from floatisle.live.service import LiveService  # noqa: E402
from floatisle.services.agent.providers import ClaudeProvider  # noqa: E402


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


# ---------------------------------------------------------------- 实时字幕
class LiveDependencyTests(_QtCase):
    def setUp(self):
        self.svc = LiveService()
        self.errors = []
        self.svc.error.connect(self.errors.append)
        self.addCleanup(self.svc.stop, True)

    def test_missing_pipeline_dependency_reports_instead_of_raising(self):
        """numpy / sherpa-onnx 整块缺失时，`from .pipeline import Pipeline` 会抛
        ImportError。start_listen 是按钮直连的槽，抛出去就是一条未捕获异常。"""
        with patch.object(LiveService, "available", return_value=(True, "")), \
             patch.dict(sys.modules, {"floatisle.live.pipeline": None}):
            self.svc.start_listen()          # 不许抛
        self.assertTrue(self.errors, "依赖缺失必须变成一句能上屏的话")
        self.assertIn("依赖", self.errors[-1])
        self.assertFalse(self.svc.running)
        self.assertIsNone(self.svc.pipe)

    def test_missing_models_reports_and_stays_idle(self):
        with patch.object(LiveService, "available", return_value=(False, "缺少 VAD 模型")):
            self.svc.start_listen()
        self.assertEqual(self.errors[-1], "缺少 VAD 模型")
        self.assertFalse(self.svc.running)
        self.assertIsNone(self.svc.pipe)

    def test_start_listen_is_not_reentrant(self):
        self.svc.running = True
        with patch.object(LiveService, "available", return_value=(True, "")):
            self.svc.start_listen()
        self.assertEqual(self.errors, [])


# ---------------------------------------------------------------- 分词器
class TokenizerFallbackTests(unittest.TestCase):
    def setUp(self):
        self._saved = (tokenizer._tagger, tokenizer._failed)
        self.addCleanup(lambda: (setattr(tokenizer, "_tagger", self._saved[0]),
                                 setattr(tokenizer, "_failed", self._saved[1])))

    def test_failed_tagger_yields_one_unclickable_block(self):
        tokenizer._tagger = None
        tokenizer._failed = "ModuleNotFoundError: No module named 'fugashi'"
        self.assertFalse(tokenizer.available())
        toks = tokenizer.tokenize("こんにちは世界")
        self.assertEqual(len(toks), 1)
        self.assertEqual(toks[0].surface, "こんにちは世界")
        self.assertFalse(toks[0].clickable)

    def test_empty_text_yields_nothing(self):
        tokenizer._tagger = None
        tokenizer._failed = "x"
        self.assertEqual(tokenizer.tokenize(""), [])


# ---------------------------------------------------------------- Provider
class ProviderUnreadableTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_root_that_is_a_file_means_not_installed(self):
        """把会话根换成一个普通文件：`probe()` 是 `isdir` → False，按「没装」处理。
        这是设计口径（未安装不是错误），但必须确认它不会走到 scandir 抛异常。"""
        self.root = self.root / "not-a-dir"
        self.root.write_text("x", encoding="utf-8")
        sentinel = object()
        cache = {"/some/old/path": (1, 2, sentinel)}
        result = ClaudeProvider(root=self.root).scan(cache)
        self.assertTrue(result.ok)
        self.assertFalse(result.installed)
        self.assertEqual(result.error, "")
        self.assertEqual(result.sessions, [])            # 未安装不交旧数据
        self.assertEqual(cache, {"/some/old/path": (1, 2, sentinel)})   # 缓存不动

    def test_permission_denied_is_friendly_and_keeps_old_sessions(self):
        """目录存在但读不了：ok=False + 一句能上屏的话 + 上次的会话照旧挂着。"""
        self.root.mkdir(exist_ok=True)
        sentinel = object()
        cache = {"/old/a.jsonl": (1, 2, sentinel)}
        with patch("floatisle.services.agent.providers.os.scandir",
                   side_effect=PermissionError("no")):
            result = ClaudeProvider(root=self.root).scan(cache)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "没有读取权限")
        self.assertEqual(result.sessions, [sentinel])
        self.assertEqual(result.failed_paths, [])
        self.assertEqual(cache, {"/old/a.jsonl": (1, 2, sentinel)})

    def test_one_bad_project_does_not_block_the_others(self):
        good = self.root / "good"
        bad = self.root / "bad"
        for name, folder in (("s1.jsonl", good), ("s2.jsonl", bad)):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(
                '{"type":"assistant","timestamp":"2026-10-18T06:00:45Z",'
                '"message":{"id":"m","role":"assistant","stop_reason":"end_turn"}}\n',
                encoding="utf-8")
        real_scandir = os.scandir

        def fake_scandir(path):
            if os.path.basename(str(path)) == "bad":
                raise PermissionError("no")
            return real_scandir(path)

        with patch("floatisle.services.agent.providers.os.scandir",
                   side_effect=fake_scandir):
            result = ClaudeProvider(root=self.root).scan({})
        self.assertTrue(result.ok)
        self.assertEqual(len(result.sessions), 1)
        self.assertIn("bad", result.failed_paths)


# ---------------------------------------------------------------- crash 记账
class CrashLogFallbackTests(unittest.TestCase):
    """日志落在 `data/crash/`：磁盘满 / 目录被删 / 句柄坏掉时不能反过来炸调用方。"""

    class _Broken:
        def write(self, _text):
            raise OSError("disk full")

        def flush(self):
            raise OSError("disk full")

    def test_note_survives_a_dead_stream(self):
        with patch.object(crash, "_stream", self._Broken()):
            crash.note("注入：记账写不进去")      # 不许抛
            crash.warn("注入：告警也写不进去")

    def test_hooks_are_noop_without_a_stream(self):
        with patch.object(crash, "_stream", None):
            crash.note("注入：日志没开")
            crash.warn("注入：日志没开")
        self.assertIsNone(crash.path() and None)   # 只是确保没炸

    def test_thread_hook_does_not_swallow_system_exit_silently(self):
        args = type("A", (), {"exc_type": SystemExit, "exc_value": SystemExit(3),
                              "exc_traceback": None, "thread": None})()
        calls = []
        with patch("floatisle.core.crash._dump", side_effect=lambda *a: calls.append(a)):
            crash._thread_hook(args)
        self.assertEqual(calls, [], "SystemExit 不该被当成崩溃记账")


if __name__ == "__main__":
    unittest.main()
