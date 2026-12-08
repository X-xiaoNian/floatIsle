# -*- coding: utf-8 -*-
"""Agent 守望（services/agent/watch.py）的 diff、计数与外壳测试。

`diff_rounds` / `running_count` 是纯函数直接测；`AgentWatch` 只测 `consume_round`
（首轮基线、事件发射、Provider 整轮失败转 error、开关启停），定时器与线程不经手。
会话全部手写，不读任何真实文件（docs/agent-watch/README.md §4）。
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from floatisle.core.config import cfg
from floatisle.services.agent.model import (
    STATUS_ACTIVE, STATUS_COMPLETED, STATUS_ERROR, STATUS_IDLE, STATUS_UNKNOWN,
    AgentSession, AgentUsage)
from floatisle.services.agent.providers import ScanResult
from floatisle.services.agent.service import RoundResult
from floatisle.services.agent.watch import AgentWatch, _anon, _load_key, \
    diff_rounds, running_count

NOW = 1_800_000_000_000        # 毫秒，比下面所有手写时间戳都晚


def sess(sid, provider, status, updated=NOW - 1000, title="会话", last_kind=None, usage=None):
    return AgentSession(id=f"{provider}:{sid}", provider_id=provider, title=title,
                        status=status, updated_at=updated, usage=usage,
                        metadata={"last_kind": last_kind} if last_kind else {})


def native(total):
    return AgentUsage(total_tokens=total, source="native")


class DiffTests(unittest.TestCase):

    def test_claude_idle_to_completed_fires(self):
        prev = {sess("1", "claude", STATUS_IDLE, updated=NOW - 60000).id: sess("1", "claude", STATUS_IDLE, updated=NOW - 60000)}
        cur = [sess("1", "claude", STATUS_COMPLETED, updated=NOW)]
        self.assertEqual([k for k, _ in diff_rounds(prev, cur)], ["turn_done"])

    def test_claude_completed_staying_completed_is_quiet(self):
        # 说完之后文件又被补写（cost-state 之类）：不该把同一轮再报一次
        prev = {sess("1", "claude", STATUS_COMPLETED, updated=NOW - 60000).id: sess("1", "claude", STATUS_COMPLETED, updated=NOW - 60000)}
        cur = [sess("1", "claude", STATUS_COMPLETED, updated=NOW)]
        self.assertEqual(diff_rounds(prev, cur), [])

    def test_claude_working_is_quiet(self):
        # 用户刚发了消息（最后一行 user）：在跑，不是说完
        prev = {sess("1", "claude", STATUS_IDLE, updated=NOW - 60000).id: sess("1", "claude", STATUS_IDLE, updated=NOW - 60000)}
        cur = [sess("1", "claude", STATUS_IDLE, updated=NOW, last_kind="user")]
        self.assertEqual(diff_rounds(prev, cur), [])

    def test_dsh_active_to_idle_fires_only_with_advance(self):
        prev = {sess("1", "dsh", STATUS_ACTIVE, updated=NOW - 60000).id: sess("1", "dsh", STATUS_ACTIVE, updated=NOW - 60000)}
        cur = [sess("1", "dsh", STATUS_IDLE, updated=NOW)]
        self.assertEqual([k for k, _ in diff_rounds(prev, cur)], ["turn_done"])
        # 时间戳没动：不算说完一轮
        same = [sess("1", "dsh", STATUS_IDLE, updated=NOW - 60000)]
        self.assertEqual(diff_rounds(prev, same), [])

    def test_new_session_is_quiet(self):
        # 新出现的会话（含打开旧会话文件）不提醒
        self.assertEqual(diff_rounds({}, [sess("1", "claude", STATUS_COMPLETED)]), [])

    def test_error_fires_once_on_transition(self):
        prev = {sess("1", "claude", STATUS_IDLE).id: sess("1", "claude", STATUS_IDLE)}
        cur = [sess("1", "claude", STATUS_ERROR)]
        self.assertEqual([k for k, _ in diff_rounds(prev, cur)], ["error"])
        self.assertEqual(diff_rounds({cur[0].id: cur[0]}, [sess("1", "claude", STATUS_ERROR)]), [])

    def test_payload_tokens_native_only(self):
        prev = {sess(str(i), "claude", STATUS_IDLE, updated=NOW - 60000).id:
                sess(str(i), "claude", STATUS_IDLE, updated=NOW - 60000)
                for i in (1, 2, 3)}
        cur = [
            sess("1", "claude", STATUS_COMPLETED, updated=NOW, usage=native(12345)),
            sess("2", "claude", STATUS_COMPLETED, updated=NOW,
                 usage=AgentUsage(total_tokens=999, source="estimated")),
            sess("3", "claude", STATUS_COMPLETED, updated=NOW),
        ]
        events = diff_rounds(prev, cur)
        self.assertEqual([p.get("tokens") for _, p in events], ["12.3K", None, None])


class CountTests(unittest.TestCase):

    def test_mixed_sessions(self):
        sessions = [
            sess("d1", "dsh", STATUS_ACTIVE),                            # 算
            sess("d2", "dsh", STATUS_IDLE),                              # 不算
            sess("c1", "claude", STATUS_IDLE, updated=NOW, last_kind="user"),       # 算
            sess("c2", "claude", STATUS_IDLE, updated=NOW, last_kind="assistant"),  # 说完了不算
            sess("c3", "claude", STATUS_IDLE, updated=NOW - 300_000, last_kind="user"),  # 窗口外
            sess("c4", "claude", STATUS_UNKNOWN, updated=0, last_kind="user"),       # 无时间戳
        ]
        self.assertEqual(running_count(sessions, 120.0, now_ms=NOW), 2)

    def test_window_edge_inclusive(self):
        s = [sess("c1", "claude", STATUS_IDLE, updated=NOW - 120_000, last_kind="user")]
        self.assertEqual(running_count(s, 120.0, now_ms=NOW), 1)      # 恰好 120s：算


class AnonTests(unittest.TestCase):
    """G4 复审（2026-12-08）：匿名 = 本机密钥 HMAC-SHA256 前 16 位（64-bit）。"""

    def test_stable_and_discriminating(self):
        self.assertEqual(_anon("sess-1"), _anon("sess-1"))            # 同 id 稳定
        self.assertNotEqual(_anon("sess-1"), _anon("sess-2"))         # 不同 id 可分
        self.assertEqual(len(_anon("sess-1")), 16)                    # 64-bit 空间
        self.assertTrue(all(c in "0123456789abcdef" for c in _anon("x")))

    def test_key_file_roundtrip(self):
        # 密钥落盘 → 下次复用同一把（哈希跨重启稳定）；缺目录自动建
        import tempfile
        from pathlib import Path
        import floatisle.services.agent.watch as watch
        with tempfile.TemporaryDirectory() as td:
            kp = Path(td) / "sub" / "agent_anon.key"
            with patch.object(watch, "_KEY_PATH", kp):
                k1 = watch._load_key()
                self.assertTrue(kp.exists())
                self.assertEqual(k1, watch._load_key())               # 复用
            with patch.object(watch, "_KEY_PATH", Path(td) / "b.key"):
                self.assertNotEqual(watch._load_key(), k1)            # 不同文件各生成


class WatchTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, agent={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def _watch(self):
        w = AgentWatch()
        seen = []
        w.event.connect(lambda k, p: seen.append((k, p)))
        counts = []
        w.counted.connect(counts.append)
        return w, seen, counts

    @staticmethod
    def _round(sessions, provider="claude", ok=True, error=""):
        return RoundResult(gen=1, expected=1, finished=True, results=[
            ScanResult(provider_id=provider, sessions=sessions, ok=ok, error=error)])

    def test_baseline_then_turn_done(self):
        w, seen, counts = self._watch()
        w.consume_round(self._round([sess("1", "claude", STATUS_IDLE, updated=NOW - 60000)]))
        self.assertEqual(seen, [])                      # 首轮只建基线
        w.consume_round(self._round([sess("1", "claude", STATUS_COMPLETED, updated=NOW)]))
        self.assertEqual([k for k, _ in seen], ["turn_done"])
        self.assertEqual(counts, [0, 0])

    def test_provider_error_transition(self):
        w, seen, _ = self._watch()
        w.consume_round(self._round([], ok=False, error="枚举失败"))     # 基线轮就坏：不提醒
        w.consume_round(self._round([], ok=False, error="枚举失败"))     # 上一轮也坏：不重复
        self.assertEqual(seen, [])
        w.consume_round(self._round([], ok=True))                        # 恢复
        w.consume_round(self._round([], ok=False, error="又坏了"))
        self.assertEqual([k for k, _ in seen], ["error"])

    def test_reload_and_disabled(self):
        w, _, _ = self._watch()
        self.assertTrue(w._timer.isActive())            # 默认 watch_enabled=true
        cfg.data["agent"]["watch_enabled"] = False
        w.reload()
        self.assertFalse(w._timer.isActive())
        w.poll()                                        # poll 发现关着：自停
        self.assertFalse(w._timer.isActive())


if __name__ == "__main__":
    unittest.main()
