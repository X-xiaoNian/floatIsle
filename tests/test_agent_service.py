# -*- coding: utf-8 -*-
"""AgentService 的并发、生命周期与缓存契约。

这里测的都不是「功能对不对」，而是几条一旦写错就会静默坏掉的约定：

* 一轮刷新的 `on_done` 恰好一次，且只在最后一个 Provider 回来时发；
* 一个 Provider 都没跑（未安装 / 未启用）时 `expected == 0` 也要发布，
  并且必须放掉 `_busy` —— 忘了放，页面就再也刷不动；
* 代次（`_gen`）让迟到的结果被丢弃，`close()` 之后一切回调都不改状态；
* 缓存淘汰要区分「完整成功」与「有失败」，失败时宁可留着旧数据。
"""

from __future__ import annotations

import os
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets
from PySide6.QtTest import QTest

from floatisle.core import bg
from floatisle.core.config import cfg
from floatisle.services.agent import service as agent_service
from floatisle.services.agent.model import (
    STATUS_ACTIVE,
    STATUS_IDLE,
    AgentSession,
)
from floatisle.services.agent.providers import (
    PROVIDERS,
    ClaudeProvider,
    DshProvider,
    ScanResult,
)
from floatisle.services.agent.service import AgentService, RoundResult


# ---------------------------------------------------------------- 假 Provider
class FakeProvider:
    """最小替身：只实现服务用到的那三个成员。"""

    def __init__(self, pid, *, installed=True, delay=0.0, sessions=None,
                 error="", ok=True, failed=None, probe_raises=None, scan_raises=None):
        self.id = pid
        self.name = pid
        self.root = Path(".")
        self.installed = installed
        self.delay = delay
        self.sessions = sessions or []
        self.error = error
        self.ok = ok
        self.failed = failed or []
        self.probe_raises = probe_raises
        self.scan_raises = scan_raises
        self.probe_count = 0
        self.probe_thread = ""
        self.scan_thread = ""

    def probe(self) -> bool:
        self.probe_count += 1
        self.probe_thread = threading.current_thread().name
        if self.probe_raises is not None:
            raise self.probe_raises
        return self.installed

    def scan(self, cache: dict) -> ScanResult:
        self.scan_thread = threading.current_thread().name
        if self.delay:
            time.sleep(self.delay)
        if self.scan_raises is not None:
            raise self.scan_raises
        return ScanResult(provider_id=self.id, sessions=list(self.sessions),
                          error=self.error, ok=self.ok, installed=self.installed,
                          failed_paths=list(self.failed))


def _session(sid, *, status=STATUS_IDLE, updated=0, title=""):
    return AgentSession(id=sid, provider_id="fake", status=status,
                        updated_at=updated, title=title)


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        bg.init()

    def setUp(self):
        # 每个用例都从一份干净的配置出发，绝不写真实 config.json
        self._patch = patch.dict(cfg.data, {"agent": {"enabled": ["a", "b"]}})
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self._save = patch.object(cfg, "save")
        self._save.start()
        self.addCleanup(self._save.stop)
        self.svc = AgentService()
        self.addCleanup(self.svc.close)

    # ---------- 工具 ----------
    def run_round(self, providers, timeout=3000):
        """用给定的假 Provider 跑完一整轮，返回 RoundResult。"""
        self.svc._providers = tuple(providers)
        cfg.set("agent.enabled", [p.id for p in providers], save=False)
        box = []
        self.assertTrue(self.svc.refresh(lambda r: box.append(r)))
        self._wait(lambda: box, timeout)
        self.assertEqual(len(box), 1, "on_done 必须恰好一次")
        return box[0]

    @staticmethod
    def _wait(predicate, timeout=3000):
        deadline = time.monotonic() + timeout / 1000.0
        while time.monotonic() < deadline:
            if predicate():
                return True
            QTest.qWait(5)
        return False


# ---------------------------------------------------------------- 结果汇总
class RoundTests(_Base):
    def test_result_carries_provider_id(self):
        result = self.run_round([FakeProvider("a", sessions=[_session("a1")])])
        self.assertEqual([r.provider_id for r in result.results], ["a"])

    def test_failure_keeps_provider_id_and_friendly_text(self):
        result = self.run_round([FakeProvider("a", ok=False, error="没有读取权限")])
        self.assertEqual(result.results[0].provider_id, "a")
        self.assertFalse(result.results[0].ok)
        self.assertEqual(result.errors(), {"a": "没有读取权限"})

    def test_two_success_publishes_once(self):
        result = self.run_round([FakeProvider("a", sessions=[_session("a1")]),
                                 FakeProvider("b", sessions=[_session("b1")])])
        self.assertTrue(result.finished)
        self.assertEqual(result.expected, 2)
        self.assertEqual(len(result.sessions()), 2)

    def test_one_ok_one_failed_keeps_ok_sessions(self):
        result = self.run_round([FakeProvider("a", sessions=[_session("a1")]),
                                 FakeProvider("b", ok=False, error="读取失败")])
        self.assertEqual([s.id for s in result.sessions()], ["a1"])
        self.assertEqual(result.errors(), {"b": "读取失败"})

    def test_both_failed_has_no_sessions(self):
        result = self.run_round([FakeProvider("a", ok=False, error="读取失败"),
                                 FakeProvider("b", ok=False, error="读取失败")])
        self.assertEqual(result.sessions(), [])
        self.assertEqual(len(result.errors()), 2)


# ---------------------------------------------------------------- 空 Provider
class EmptyProviderTests(_Base):
    def test_no_provider_publishes_empty_round(self):
        result = self.run_round([FakeProvider("a", installed=False)])
        self.assertTrue(result.finished)
        self.assertEqual(result.expected, 0)
        self.assertEqual(result.results, [])

    def test_pending_stays_zero_and_next_round_starts(self):
        self.run_round([FakeProvider("a", installed=False)])
        self.assertEqual(self.svc._pending, 0)
        self.assertEqual(self.svc.refresh(lambda r: None), True)
        self._wait(lambda: not self.svc.busy())
        self.assertFalse(self.svc.busy())

    def test_no_blank_provider_id_appears(self):
        result = self.run_round([FakeProvider("a", installed=False)])
        self.assertEqual(result.errors(), {})
        self.assertEqual(result.results, [])

    def test_disabled_provider_is_not_probed(self):
        fake = FakeProvider("a")
        self.svc._providers = (fake,)
        cfg.set("agent.enabled", [], save=False)
        box = []
        self.assertTrue(self.svc.refresh(lambda r: box.append(r)))
        self._wait(lambda: box)
        self.assertEqual(fake.probe_count, 0)
        self.assertEqual(box[0].results, [])


# ---------------------------------------------------------------- 探测阶段
class DiscoverTests(_Base):
    def test_probe_runs_off_main_thread(self):
        fake = FakeProvider("a")
        self.svc._providers = (fake,)
        cfg.set("agent.enabled", ["a"], save=False)
        box = []
        self.assertTrue(self.svc.refresh(lambda r: box.append(r)))
        # refresh() 返回时主线程一次 probe 都没做
        self.assertEqual(fake.probe_count, 0)
        self._wait(lambda: box)
        self.assertEqual(fake.probe_count, 1)
        self.assertNotEqual(fake.probe_thread, threading.main_thread().name)
        self.assertTrue(fake.probe_thread.startswith("floatisle"))

    def test_busy_blocks_second_refresh(self):
        fake = FakeProvider("a", delay=0.2)
        self.svc._providers = (fake,)
        cfg.set("agent.enabled", ["a"], save=False)
        self.assertTrue(self.svc.refresh(lambda r: None))
        self.assertTrue(self.svc.busy())
        self.assertFalse(self.svc.refresh(lambda r: None))

    def test_probe_exception_skips_one_provider_only(self):
        bad = FakeProvider("a", probe_raises=PermissionError("no"))
        good = FakeProvider("b", sessions=[_session("b1")])
        result = self.run_round([bad, good])
        self.assertEqual([r.provider_id for r in result.results], ["b"])
        self.assertEqual(result.errors(), {})

    def test_fail_discover_publishes_empty_round(self):
        fake = FakeProvider("a")

        def boom(ids):
            raise OSError("枚举炸了")

        self.svc._providers = (fake,)
        cfg.set("agent.enabled", ["a"], save=False)
        box = []
        with patch.object(self.svc, "_discover", boom):
            self.assertTrue(self.svc.refresh(lambda r: box.append(r)))
            self._wait(lambda: box)
        self.assertEqual(len(box), 1)
        self.assertTrue(box[0].finished)
        self.assertEqual(box[0].expected, 0)
        self.assertFalse(self.svc.busy())


# ---------------------------------------------------------------- 计数与代次
class CounterTests(_Base):
    def test_reversed_completion_publishes_last(self):
        slow = FakeProvider("a", delay=0.15, sessions=[_session("a1")])
        fast = FakeProvider("b", sessions=[_session("b1")])
        result = self.run_round([slow, fast])
        self.assertEqual(len(result.sessions()), 2)
        self.assertEqual(self.svc._pending, 0)

    def test_pending_blocks_refresh_midway(self):
        slow = FakeProvider("a", delay=0.2)
        self.svc._providers = (slow,)
        cfg.set("agent.enabled", ["a"], save=False)
        self.assertTrue(self.svc.refresh(lambda r: None))
        self.svc._pending = 1
        self.assertFalse(self.svc.refresh(lambda r: None))

    def test_stale_generation_is_discarded(self):
        box = []
        self.svc._gen = 7
        stale = RoundResult(gen=6, expected=1)
        self.svc._round = stale
        self.svc._pending = 1
        self.svc._finish(ScanResult(provider_id="a"), 6, lambda r: box.append(r))
        self.assertEqual(box, [])
        self.assertEqual(self.svc._pending, 1)

    def test_close_discards_late_callback(self):
        box = []
        self.svc._gen = 3
        self.svc._round = RoundResult(gen=3, expected=1)
        self.svc._pending = 1
        self.svc.close()
        self.svc._finish(ScanResult(provider_id="a"), 3, lambda r: box.append(r))
        self.assertEqual(box, [])
        self.assertTrue(self.svc._closed)


# ---------------------------------------------------------------- 生命周期
class LifecycleTests(_Base):
    def test_close_is_idempotent(self):
        self.svc.close()
        self.svc.close()
        self.svc.close()
        self.assertTrue(self.svc._closed)
        # 缓存键从注册表派生（G3.4）：内置 Provider 各占一键
        expected = {p.id: {} for p in PROVIDERS}
        self.assertEqual(self.svc._cache, expected)

    def test_close_blocks_refresh_and_run_bg(self):
        self.svc.close()
        with patch.object(agent_service, "run_bg") as fake_bg:
            self.assertFalse(self.svc.refresh(lambda r: None))
            self.assertEqual(fake_bg.call_count, 0)


# ---------------------------------------------------------------- 缓存淘汰
class CacheTests(_Base):
    def _claude_root(self) -> Path:
        root = Path(self.tmp.name) / "claude"
        (root / "proj").mkdir(parents=True)
        return root

    def setUp(self):
        super().setUp()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _write(self, path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8")

    def test_success_evicts_missing_files(self):
        root = self._claude_root()
        first = root / "proj" / "a.jsonl"
        self._write(first, '{"type":"user","timestamp":"2026-10-18T05:50:08Z"}\n')
        provider = ClaudeProvider(root=root)
        cache = {}
        provider.scan(cache)
        self.assertEqual(len(cache), 1)
        first.unlink()
        provider.scan(cache)
        self.assertEqual(cache, {})

    def test_failed_paths_block_eviction(self):
        root = self._claude_root()
        keep = root / "proj" / "a.jsonl"
        self._write(keep, '{"type":"user","timestamp":"2026-10-18T05:50:08Z"}\n')
        provider = ClaudeProvider(root=root)
        cache = {}
        provider.scan(cache)
        self.assertEqual(len(cache), 1)
        # 改了内容让缓存失效，并让读取失败：这一轮有 failed_paths，不许淘汰任何项
        self._write(keep, '{"type":"user","timestamp":"2026-10-18T05:50:08Z"}\n\n\n')
        with patch.object(ClaudeProvider, "_read_one", side_effect=OSError("卡住")):
            result = provider.scan(cache)
        self.assertTrue(result.failed_paths)
        self.assertEqual(len(cache), 1)

    def test_total_failure_keeps_cache_untouched(self):
        root = self._claude_root()
        self._write(root / "proj" / "a.jsonl",
                    '{"type":"user","timestamp":"2026-10-18T05:50:08Z"}\n')
        provider = ClaudeProvider(root=root)
        cache = {}
        provider.scan(cache)
        keep = dict(cache)
        with patch("floatisle.services.agent.providers.os.scandir",
                   side_effect=PermissionError("no")):
            result = provider.scan(cache)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "没有读取权限")
        self.assertEqual(cache, keep)
        self.assertEqual(len(result.sessions), 1)

    def test_single_failure_keeps_old_value_and_marks_stale(self):
        root = self._claude_root()
        path = root / "proj" / "a.jsonl"
        self._write(path, '{"type":"user","timestamp":"2026-10-18T05:50:08Z"}\n')
        provider = ClaudeProvider(root=root)
        cache = {}
        good = provider.scan(cache).sessions[0]
        self.assertFalse(good.metadata.get("stale", False))
        # 改文件大小让缓存失效，再让读取失败
        self._write(path, '{"type":"user","timestamp":"2026-10-18T05:50:08Z"}\n\n\n')
        with patch.object(ClaudeProvider, "_read_one", side_effect=OSError("卡住")):
            result = provider.scan(cache)
        self.assertEqual(len(result.sessions), 1)
        self.assertIs(result.sessions[0], good)
        self.assertTrue(result.sessions[0].metadata["stale"])

    def test_recovered_read_clears_stale(self):
        root = self._claude_root()
        path = root / "proj" / "a.jsonl"
        self._write(path, '{"type":"user","timestamp":"2026-10-18T05:50:08Z"}\n')
        provider = ClaudeProvider(root=root)
        cache = {}
        good = provider.scan(cache).sessions[0]
        self._write(path, '{"type":"user","timestamp":"2026-10-18T05:50:08Z"}\n\n\n')
        with patch.object(ClaudeProvider, "_read_one", side_effect=OSError("卡住")):
            provider.scan(cache)
        self.assertTrue(good.metadata["stale"])
        fresh = provider.scan(cache).sessions[0]
        self.assertFalse(fresh.metadata.get("stale", False))

    def test_empty_and_failed_are_distinguishable(self):
        root = self._claude_root()
        provider = ClaudeProvider(root=root)
        empty = provider.scan({})
        self.assertTrue(empty.ok)
        self.assertEqual(empty.sessions, [])
        self.assertEqual(empty.error, "")
        with patch("floatisle.services.agent.providers.os.scandir",
                   side_effect=OSError("炸")):
            failed = provider.scan({})
        self.assertFalse(failed.ok)
        self.assertTrue(failed.error)

    def test_ghost_session_is_kept(self):
        root = Path(self.tmp.name) / "dsh"
        root.mkdir()
        (root / "session-ghost.json").write_text(
            '{"version":1,"record":{"identity":{"cwd":"C:\\\\a","createdAt":123},'
            '"rows":{"turnBoundary":{"ver":1,"val":{"openTurnStartSeq":null}},'
            '"approvalState":{"ver":1,"val":{"turnOpen":false}}}}}', encoding="utf-8")
        provider = DshProvider(root=root, sessions_root=Path(self.tmp.name) / "sessions")
        cache = {}
        first = provider.scan(cache)
        self.assertEqual(len(first.sessions), 1)
        self.assertFalse(first.sessions[0].on_disk)
        second = provider.scan(cache)
        self.assertEqual(len(second.sessions), 1)
        self.assertFalse(second.sessions[0].on_disk)


# ---------------------------------------------------------------- 排序
class SortTests(unittest.TestCase):
    def test_rank_order(self):
        sessions = [
            _session("idle-old", updated=100, title="b"),
            _session("active-late", status=STATUS_ACTIVE, updated=50, title="z"),
            _session("idle-new", updated=900, title="c"),
            _session("active-early", status=STATUS_ACTIVE, updated=800, title="a"),
            _session("no-time", updated=0, title="d"),
            _session("idle-mid", updated=500, title="a"),
            _session("idle-mid2", updated=500, title="b"),
        ]
        ordered = [s.id for s in AgentService.sort(sessions)]
        self.assertEqual(ordered, [
            "active-early", "active-late",
            "idle-new", "idle-mid", "idle-mid2", "idle-old", "no-time",
        ])


if __name__ == "__main__":
    unittest.main()
