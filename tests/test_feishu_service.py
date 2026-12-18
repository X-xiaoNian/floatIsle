# -*- coding: utf-8 -*-
"""飞书消息服务（services/feishu.py）的配额与限流退避测试。

只测纯逻辑与状态机，不碰网络：
- `_pages_for_interval`：单轮翻页数必须把 search 调用压在 100 次/分钟以内
  （实测 5 秒间隔 × 10 页 = 120 次/分钟会触发 9499）；
- `_is_rate_limited`：9499 / 99991400 / "too many request" / 频率 都算限流；
- `FeishuService._on_poll_error`：限流指数退避、成功复位、普通错误不进退避；
- `_tick` 退避期间不发请求；`_set_state` 相同状态不重复发信号；
- 水位：truncated 轮不推进 `_since`（下一轮续拉、不丢消息），完整轮才推进；
  truncated 警告与其它错误共用 `_warn` 的 60 秒节流；
- `_save_token`：.tmp 中转 + 原子换名，中间文件不留尸。
"""
import json
import os
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from floatisle.core.config import cfg
from floatisle.services import feishu


class PageBudgetTests(unittest.TestCase):
    """翻页预算 × 轮询频率不能超过 search 配额。"""

    def test_short_interval_gets_fewer_pages(self):
        self.assertEqual(feishu._pages_for_interval(5), 6)     # 12 轮 × 6 = 72 次/分钟
        self.assertEqual(feishu._pages_for_interval(10), 10)   # 6 轮 × 10 = 60
        self.assertEqual(feishu._pages_for_interval(20), 10)   # 下限 1 页、上限 PAGE_MAX

    def test_quota_never_exceeded_across_intervals(self):
        for interval in (5, 6, 8, 10, 15, 20, 30, 60, 300):
            pages = feishu._pages_for_interval(interval)
            per_min = (60.0 / interval) * pages
            self.assertLessEqual(per_min, feishu.SEARCH_QUOTA_PER_MIN,
                                 f"interval={interval}s pages={pages} -> {per_min}/min")

    def test_bad_interval_falls_back_to_default(self):
        self.assertEqual(feishu._pages_for_interval("x"), feishu._pages_for_interval(20))
        self.assertEqual(feishu._pages_for_interval(0), 1)
        self.assertEqual(feishu._pages_for_interval(None), feishu._pages_for_interval(20))


class RateLimitDetectTests(unittest.TestCase):

    def test_rate_limit_signatures(self):
        for text in ("search 失败 9499: too many request",
                     "99991400 frequency limit",
                     "Too Many Requests",
                     "频率限制"):
            self.assertTrue(feishu._is_rate_limited(RuntimeError(text)), text)

    def test_other_errors_are_not_rate_limit(self):
        for text in ("search 失败 99991663: invalid token", "timed out", ""):
            self.assertFalse(feishu._is_rate_limited(RuntimeError(text)), text)


class ServiceBackoffTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch.object(feishu, "TOKEN_FILE", Path(tmp.name) / "token.json")
        p.start()
        self.addCleanup(p.stop)
        cfg_patch = patch.dict(cfg.data, {"feishu": {
            "enabled": True, "interval_s": 5, "app_id": "cli_test",
            "app_secret": "secret", "redirect_port": 8917,
            "skip_self": True, "mute_chats": [], "calendar": {"enabled": False},
        }}, clear=False)
        cfg_patch.start()
        self.addCleanup(cfg_patch.stop)
        self.svc = feishu.FeishuService(types.SimpleNamespace())
        self.svc._running = True

    def test_rate_limit_backs_off_exponentially_and_caps(self):
        with patch.object(feishu.crash, "warn") as warn:
            self.svc._on_poll_error(RuntimeError("search 失败 9499: too many request"))
            self.assertEqual(self.svc.state, feishu.STATE_WAIT)
            self.assertEqual(self.svc._backoff_s, feishu.BACKOFF_START_S)
            self.assertGreater(self.svc._retry_at, time.monotonic())
            for expected in (360.0, 720.0, 1440.0, 1800.0, 1800.0):
                self.svc._on_poll_error(RuntimeError("9499 too many request"))
                self.assertEqual(self.svc._backoff_s, expected)
            self.assertEqual(warn.call_count, 1)      # 60s 内只记一条

    def test_success_resets_backoff(self):
        self.svc._on_poll_error(RuntimeError("9499 too many request"))
        self.assertGreater(self.svc._backoff_s, 0)
        self.svc._on_poll({"items": [], "bodies": {}, "until": time.time(),
                           "me": "", "truncated": False})
        self.assertEqual(self.svc._backoff_s, 0.0)
        self.assertEqual(self.svc._retry_at, 0.0)
        self.assertEqual(self.svc.state, feishu.STATE_OK)

    def test_truncated_round_keeps_watermark(self):
        old = time.time() - 100
        self.svc._since = old
        self.svc._on_poll({"items": [], "bodies": {}, "until": time.time(),
                           "me": "", "truncated": True})
        self.assertEqual(self.svc._since, old)      # 推到 now 会把没翻到的消息留在窗外

    def test_full_round_advances_watermark(self):
        self.svc._since = time.time() - 100
        now = time.time()
        self.svc._on_poll({"items": [], "bodies": {}, "until": now,
                           "me": "", "truncated": False})
        self.assertAlmostEqual(self.svc._since, now - 5, delta=1.0)

    def test_truncated_warn_is_throttled(self):
        with patch.object(feishu.crash, "warn") as warn:
            for _ in range(2):
                self.svc._on_poll({"items": [], "bodies": {}, "until": time.time(),
                                   "me": "", "truncated": True})
        self.assertEqual(warn.call_count, 1)        # 60 秒内重复触顶只记一条

    def test_save_token_writes_atomically(self):
        self.svc._save_token({"access_token": "at", "refresh_token": "rt"})
        tf = feishu.TOKEN_FILE
        self.assertEqual(json.loads(tf.read_text(encoding="utf-8"))["access_token"], "at")
        self.assertFalse(tf.with_suffix(".tmp").exists())   # 中间文件不留尸

    def test_tick_skips_while_backing_off(self):
        self.svc._retry_at = time.monotonic() + 100
        with patch.object(feishu, "run_bg") as run:
            self.svc._tick()
        run.assert_not_called()

    def test_tick_runs_when_due(self):
        self.svc._retry_at = 0.0
        with patch.object(feishu, "run_bg") as run:
            self.svc._tick()
        run.assert_called_once()

    def test_rolling_minute_gate_blocks_after_limit(self):
        now = time.monotonic()
        for _ in range(feishu.SEARCH_LIMIT_PER_MIN):
            self.assertTrue(self.svc._take_search_slot(now))
        self.assertFalse(self.svc._take_search_slot(now))
        # 60 秒后旧时间戳全部过期，配额恢复
        self.assertTrue(self.svc._take_search_slot(now + 60.0))

    def test_rolling_minute_gate_prunes_old_entries(self):
        now = time.monotonic()
        self.svc._search_times.extend([now - 61.0] * 200)
        self.assertTrue(self.svc._take_search_slot(now))
        self.assertEqual(len(self.svc._search_times), 1)

    def test_pace_enforces_minimum_gap(self):
        with patch.object(feishu.time, "sleep") as sleep, \
                patch.object(feishu.time, "monotonic", return_value=100.0):
            self.svc._next_call_at = 100.5
            self.svc._pace()
        sleep.assert_called_once_with(0.5)
        self.assertEqual(self.svc._next_call_at, 100.5 + feishu.API_MIN_GAP_S)

    def test_plain_error_does_not_back_off(self):
        with patch.object(feishu.crash, "warn"):
            self.svc._on_poll_error(RuntimeError("boom"))
        self.assertEqual(self.svc.state, feishu.STATE_ERROR)
        self.assertEqual(self.svc._backoff_s, 0.0)
        self.assertEqual(self.svc._retry_at, 0.0)

    def test_permission_error_requests_auth(self):
        with patch.object(feishu.crash, "warn"):
            self.svc._on_poll_error(PermissionError("没有 refresh_token"))
        self.assertEqual(self.svc.state, feishu.STATE_NEED_AUTH)
        self.assertEqual(self.svc._backoff_s, 0.0)

    def test_same_state_not_emitted_twice(self):
        seen = []
        self.svc.state_changed.connect(lambda s, n: seen.append((s, n)))
        self.svc._set_state(feishu.STATE_OK, "已连接")
        self.svc._set_state(feishu.STATE_OK, "已连接")
        self.svc._set_state(feishu.STATE_WAIT, "飞书限流，60 秒后重试")
        self.assertEqual(seen, [(feishu.STATE_OK, "已连接"),
                                (feishu.STATE_WAIT, "飞书限流，60 秒后重试")])

    def test_summary_shows_wait_note(self):
        self.svc._token = "token"
        self.svc._set_state(feishu.STATE_WAIT, "飞书限流，60 秒后重试")
        self.assertEqual(self.svc.summary(), "飞书限流，60 秒后重试")

    def test_interval_floor_is_five_seconds(self):
        cfg.set("feishu.interval_s", 1, save=False)
        self.assertEqual(self.svc._interval_s(), 5.0)


if __name__ == "__main__":
    unittest.main()
