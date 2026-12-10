# -*- coding: utf-8 -*-
"""claude_panel 插件测试（设计稿 §20 质量门槛）。

插件本体在仓库 `plugins/claude_panel/`（进仓库的插件目录）；运行期主程序扫描的
`data/plugins/` 是指向它的目录联接（junction），主程序零改动。CI 没有这个目录时
整文件 skip——skip 不是失败，主程序基线不受影响；本机开发环境完整跑。

覆盖：
- hook.py 独立进程实测（subprocess）：合法/非法/超长/容量/原子性/恒 exit 0；
- 事件解析、去重键、ignore_cwds 路径匹配（纯逻辑）；
- 状态机正常/乱序/重复/跨轮/缺字段迁移（§19）；
- store 持久化：原子写、损坏抢救、历史截断与 TTL、归档清理不碰 inbox；
- ClaudeHookService 轮询消费：坏事件隔离、去重不重复提醒、用户操作幂等；
- ClaudeSessionService：fake tasks + 代次防串台；
- 终端匹配：唯一强匹配才聚焦、多候选拒绝自动选择；
- 配置片段：动态路径、PowerShell 调用形式、matcher 键、三个事件；
- 页面与浮窗：空/有事件/引导/诊断状态、8 套色板逐一渲染、
  回复失败保输入（§8.2）、按钮幂等；
- 生命周期：start/stop 清定时器、关浮窗、断信号（§12.2）。
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtWidgets

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "plugins" / "claude_panel"
HAVE_PLUGIN = (PLUGIN_DIR / "__init__.py").is_file()
if HAVE_PLUGIN and str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

HOOK_PY = str(PLUGIN_DIR / "hook.py")
VENV_PY = sys.executable


class CaptureTasks:
    """假任务设施：只登记不执行（隔离真实磁盘扫描 / 后台维护）。"""

    class _Handle:
        cancel_requested = False

        def cancel(self):
            return True

    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args):
        self.jobs.append((fn, args))

    def drain(self):
        """同步执行全部挂起任务（需要真跑扫描时用）。"""
        jobs, self.jobs = self.jobs, []
        for fn, args in jobs:
            fn(self._Handle(), *args)


def make_ctx(config_data=None, tasks=None):
    """测试用最小 ctx（门面透传的对象集合）。"""
    from types import SimpleNamespace

    data = dict(config_data or {})
    cfg = SimpleNamespace(get=lambda k, d=None: data.get(k, d),
                          set=lambda k, v: data.__setitem__(k, v))

    def log(_m):
        pass

    return SimpleNamespace(config=cfg, log=SimpleNamespace(
        info=log, warning=log, error=log, exception=log, debug=log),
        pages={}, island=None, windows=None,
        tasks=tasks if tasks is not None else CaptureTasks()), data


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class HookScriptTests(unittest.TestCase):
    """hook.py 独立进程实测：真实 python 子进程 + 真实 stdin（§20.2）。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cp_hook_"))
        (self.root / "inbox").mkdir()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def run_hook(self, tag, payload):
        args = [VENV_PY, "-I", HOOK_PY, tag, "--data-dir", str(self.root)]
        proc = subprocess.run(args, input=json.dumps(payload).encode("utf-8")
                              if payload is not None else b"",
                              capture_output=True, timeout=30)
        return proc

    def inbox_files(self):
        d = self.root / "inbox"
        return sorted(p for p in d.iterdir() if p.name.endswith(".json")
                      and not p.name.startswith("."))

    # ------------------------------------------------------------ 基本事件
    def test_stop_event_written_with_trimmed_summary(self):
        proc = self.run_hook("stop", {
            "session_id": "sid-1", "cwd": "D:/work", "hook_event_name": "Stop",
            "stop_hook_active": False, "permission_mode": "default",
            "last_assistant_message": "好" * 500,
        })
        self.assertEqual(proc.returncode, 0)
        files = self.inbox_files()
        self.assertEqual(len(files), 1)
        ev = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(ev["event_type"], "stop")
        self.assertEqual(ev["session_id"], "sid-1")
        self.assertEqual(ev["schema_version"], 1)
        self.assertEqual(ev["source"], "claude_code_hook")
        self.assertLessEqual(len(ev["message"]), 160)
        self.assertTrue(ev["event_id"])

    def test_notification_keeps_type_and_message(self):
        self.run_hook("notification", {"session_id": "s", "cwd": "c",
                                       "notification_type": "idle_prompt",
                                       "message": "Claude is waiting for your input"})
        ev = json.loads(self.inbox_files()[0].read_text(encoding="utf-8"))
        self.assertEqual(ev["event_type"], "notification")
        self.assertEqual(ev["notification_type"], "idle_prompt")
        self.assertIn("waiting", ev["message"])

    def test_user_prompt_content_not_persisted(self):
        """隐私：用户输入原文不落盘（只当信号）。"""
        self.run_hook("user_prompt", {"session_id": "s", "cwd": "c",
                                      "prompt": "秘密内容" * 100})
        text = self.inbox_files()[0].read_text(encoding="utf-8")
        ev = json.loads(text)
        self.assertIsNone(ev["message"])
        self.assertNotIn("秘密内容", text)

    def test_missing_fields_degrade(self):
        self.run_hook("stop", {})
        ev = json.loads(self.inbox_files()[0].read_text(encoding="utf-8"))
        self.assertIsNone(ev["session_id"])
        self.assertIsNone(ev["cwd"])

    # ------------------------------------------------------------ 异常输入
    def test_invalid_json_dropped_but_exit0(self):
        proc = subprocess.run([VENV_PY, "-I", HOOK_PY, "stop", "--data-dir", str(self.root)],
                              input=b"not-json{{{", capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(len(self.inbox_files()), 0)
        self.assertTrue((self.root / "hook.log").exists())

    def test_empty_stdin_exit0(self):
        self.assertEqual(self.run_hook("stop", None).returncode, 0)

    def test_oversized_input_dropped(self):
        proc = subprocess.run([VENV_PY, "-I", HOOK_PY, "stop", "--data-dir", str(self.root)],
                              input=b"x" * 70000, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(len(self.inbox_files()), 0)   # 截断后的 JSON 已不合法 → 丢弃

    def test_missing_datadir_safe_exit(self):
        proc = subprocess.run([VENV_PY, "-I", HOOK_PY, "stop"],
                              input=b"{}", capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(len(self.inbox_files()), 0)

    def test_nonexistent_datadir_no_write(self):
        """目录不可用：不猜测另一个目录（§5.6）。"""
        proc = subprocess.run([VENV_PY, "-I", HOOK_PY, "stop",
                               "--data-dir", str(self.root / "nope")],
                              input=b"{}", capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0)
        self.assertFalse((self.root / "nope").exists())

    def test_atomic_no_tmp_residue(self):
        self.run_hook("stop", {"session_id": "s"})
        leftovers = [p.name for p in (self.root / "inbox").iterdir()
                     if p.name.startswith(".tmp-")]
        self.assertEqual(leftovers, [])

    # ------------------------------------------------------------ 容量保护（§5.4）
    def _fill_inbox(self, n):
        for i in range(n):
            (self.root / "inbox" / ("%05d.json" % i)).write_text("{}", encoding="utf-8")

    def test_capacity_full_drops_noncritical(self):
        from claude_panel.hook import INBOX_MAX
        self._fill_inbox(INBOX_MAX)
        self.run_hook("stop", {"session_id": "s"})
        self.assertEqual(len(self.inbox_files()), INBOX_MAX)   # 只丢本次，不删旧事件

    def test_capacity_critical_uses_reserve(self):
        from claude_panel.hook import INBOX_MAX
        self._fill_inbox(INBOX_MAX)
        self.run_hook("notification", {"session_id": "s", "cwd": "c",
                                       "notification_type": "permission_prompt",
                                       "message": "perm"})
        self.assertEqual(len(self.inbox_files()), INBOX_MAX + 1)

    def test_capacity_hard_cap_blocks_critical_too(self):
        from claude_panel.hook import INBOX_MAX, INBOX_RESERVE
        self._fill_inbox(INBOX_MAX + INBOX_RESERVE)
        self.run_hook("notification", {"session_id": "s", "cwd": "c",
                                       "notification_type": "permission_prompt",
                                       "message": "perm"})
        self.assertEqual(len(self.inbox_files()), INBOX_MAX + INBOX_RESERVE)

    def test_hook_log_size_capped(self):
        (self.root / "hook.log").write_text("x" * 70000, encoding="utf-8")
        subprocess.run([VENV_PY, "-I", HOOK_PY, "stop", "--data-dir", str(self.root)],
                       input=b"not-json", capture_output=True, timeout=30)
        self.assertLess((self.root / "hook.log").stat().st_size, 80000)


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class EventTests(unittest.TestCase):
    """事件解析 / 去重键 / 路径过滤（纯逻辑，无 Qt）。"""

    def test_normalize_missing_event_id_rejected(self):
        from claude_panel import events
        ev, why = events.normalize_event({"event_type": "stop"})
        self.assertIsNone(ev)
        self.assertIn("event_id", why)

    def test_normalize_full_event(self):
        from claude_panel import events
        raw = {"schema_version": 1, "event_id": " e1 ", "session_id": "s",
               "cwd": "D:/x", "event_type": "notification",
               "notification_type": "permission_prompt", "message": "m",
               "timestamp": "2026-12-09T23:47:00+0800", "source": "claude_code_hook"}
        ev, why = events.normalize_event(raw)
        self.assertEqual(why, "")
        self.assertEqual(ev["event_id"], "e1")
        self.assertGreater(ev["ts_ms"], 0)

    def test_missing_notification_type_marked_unknown(self):
        from claude_panel import events
        ev, _ = events.normalize_event({"event_id": "e", "event_type": "notification"})
        self.assertEqual(ev["notification_type"], "unknown")

    def test_unlisted_type_kept_but_no_wait(self):
        from claude_panel import events
        ev, _ = events.normalize_event({"event_id": "e", "event_type": "notification",
                                        "notification_type": "auth_success"})
        self.assertEqual(ev["notification_type"], "auth_success")
        self.assertIsNone(events.waiting_kind("auth_success"))
        self.assertFalse(events.is_critical(ev))

    def test_waiting_kind_mapping(self):
        from claude_panel import events
        self.assertEqual(events.waiting_kind("idle_prompt"), "waiting_input")
        self.assertEqual(events.waiting_kind("permission_prompt"), "waiting_permission")
        self.assertEqual(events.waiting_kind("elicitation_dialog"), "waiting_elicitation")

    def test_message_clip(self):
        from claude_panel import events
        ev, _ = events.normalize_event({"event_id": "e", "event_type": "stop",
                                        "message": "x" * 500})
        self.assertEqual(len(ev["message"]), 160)

    def test_bad_timestamp_falls_back(self):
        from claude_panel import events
        ev, _ = events.normalize_event({"event_id": "e", "event_type": "stop",
                                        "timestamp": "not-a-time"})
        self.assertGreater(ev["ts_ms"], 0)          # 用接收时间兜底

    def test_dedupe_key_ignores_event_id(self):
        """hook 重试换 UUID：同会话+同类型+同摘要 → 同键（§18.4）。"""
        from claude_panel import events
        a, _ = events.normalize_event({"event_id": "1", "session_id": "s",
                                       "event_type": "stop", "message": "m"})
        b, _ = events.normalize_event({"event_id": "2", "session_id": "s",
                                       "event_type": "stop", "message": "m"})
        self.assertEqual(events.dedupe_key(a), events.dedupe_key(b))

    def test_is_critical(self):
        from claude_panel import events
        crit, _ = events.normalize_event({"event_id": "1", "event_type": "notification",
                                          "notification_type": "permission_prompt"})
        plain, _ = events.normalize_event({"event_id": "2", "event_type": "stop"})
        self.assertTrue(events.is_critical(crit))
        self.assertFalse(events.is_critical(plain))

    # ------------------------------------------------------------ ignore_cwds（§9）
    def test_ignore_exact_and_case(self):
        from claude_panel import events
        self.assertTrue(events.is_ignored("D:/Work/Proj", ["d:\\work\\proj"]))
        self.assertFalse(events.is_ignored("D:/work/project", ["d:/work/proj"]))

    def test_ignore_subdir(self):
        from claude_panel import events
        self.assertTrue(events.is_ignored("D:/work/proj/sub", ["d:/work/proj"]))
        self.assertTrue(events.is_ignored("D:/work/proj/sub/deep", ["D:/WORK/PROJ/SUB"]))

    def test_ignore_prefix_not_dir_is_noop(self):
        from claude_panel import events
        self.assertFalse(events.is_ignored("D:/work/projx", ["d:/work/proj"]))

    def test_ignore_empty_cwd_never_ignored(self):
        from claude_panel import events
        self.assertFalse(events.is_ignored("", ["d:/x"]))
        self.assertFalse(events.is_ignored("D:/x", []))


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class StateMachineTests(unittest.TestCase):
    """状态机正常 / 乱序 / 跨轮 / 缺字段迁移（§19 / 探针实测时序）。"""

    def ev(self, etype, ntype=None, sid="s1", ts=None):
        return {"event_id": "e-%s-%s" % (etype, ntype or ts), "session_id": sid,
                "event_type": etype, "notification_type": ntype,
                "message": "m", "ts_ms": ts or int(time.time() * 1000)}

    def test_waiting_states(self):
        from claude_panel import state as st
        now = st.now_ms()
        for ntype, want in (("idle_prompt", st.ST_WAITING_INPUT),
                            ("permission_prompt", st.ST_WAITING_PERMISSION),
                            ("elicitation_dialog", st.ST_WAITING_ELICITATION)):
            new, notes = st.apply_event(None, self.ev("notification", ntype), now)
            self.assertEqual(new["state"], want)
            self.assertEqual(new["source"], st.SRC_HOOK)

    def test_stop_keeps_permission_wait(self):
        """关键约束实测对齐：Stop 不清除尚未处理的权限等待（§5.5）。"""
        from claude_panel import state as st
        now = st.now_ms()
        s, _ = st.apply_event(None, self.ev("notification", "permission_prompt"), now)
        s2, notes = st.apply_event(s, self.ev("stop"), now + 2000)
        self.assertEqual(s2["state"], st.ST_WAITING_PERMISSION)
        self.assertIn("stop_kept_waiting", notes)

    def test_stop_sets_response_ended_when_free(self):
        from claude_panel import state as st
        now = st.now_ms()
        s, notes = st.apply_event(None, self.ev("stop"), now)
        self.assertEqual(s["state"], st.ST_RESPONSE_ENDED)
        self.assertIn("response_ended", notes)

    def test_user_input_clears_wait(self):
        """探针实测：新一轮 UserPromptSubmit 到达 → 等待状态结束。"""
        from claude_panel import state as st
        now = st.now_ms()
        s, _ = st.apply_event(None, self.ev("notification", "idle_prompt"), now)
        s2, notes = st.apply_event(s, self.ev("user_input"), now + 70000)
        self.assertEqual(s2["state"], st.ST_UNKNOWN)
        self.assertIn("user_input_cleared_wait", notes)

    def test_unknown_notification_does_not_create_wait(self):
        from claude_panel import state as st
        now = st.now_ms()
        s, notes = st.apply_event(None, self.ev("notification", "auth_success"), now)
        self.assertEqual(s["state"], st.ST_UNKNOWN)
        self.assertIn("unknown_notification", notes)

    def test_cross_turn_sequence(self):
        """完整时序（探针报告 §2.2）：等待 → 输入 → Stop → 再等待。"""
        from claude_panel import state as st
        now = st.now_ms()
        s, _ = st.apply_event(None, self.ev("notification", "permission_prompt", ts=now), now)
        s, _ = st.apply_event(s, self.ev("user_input", ts=now + 5000), now)
        self.assertEqual(s["state"], st.ST_UNKNOWN)
        s, _ = st.apply_event(s, self.ev("stop", ts=now + 8000), now)
        self.assertEqual(s["state"], st.ST_RESPONSE_ENDED)
        s, _ = st.apply_event(s, self.ev("notification", "idle_prompt", ts=now + 68000), now)
        self.assertEqual(s["state"], st.ST_WAITING_INPUT)

    def test_out_of_order_events_stay_coherent(self):
        """乱序：先 Stop 后 Notification——以到达为准，等待生效。"""
        from claude_panel import state as st
        now = st.now_ms()
        s, _ = st.apply_event(None, self.ev("stop", ts=now + 5000), now)
        s, _ = st.apply_event(s, self.ev("notification", "idle_prompt", ts=now), now + 100)
        self.assertEqual(s["state"], st.ST_WAITING_INPUT)

    def test_scan_activity_respects_hook_state(self):
        from claude_panel import state as st
        now = st.now_ms()
        s, _ = st.apply_event(None, self.ev("notification", "permission_prompt"), now)
        s2, changed = st.apply_scan_activity(s, now + 1000, now + 2000, 120.0)
        self.assertFalse(changed)
        self.assertEqual(s2["state"], st.ST_WAITING_PERMISSION)

    def test_scan_activity_marks_recently(self):
        from claude_panel import state as st
        now = st.now_ms()
        s, changed = st.apply_scan_activity(None, now - 30000, now, 120.0)
        self.assertTrue(changed)
        self.assertEqual(s["state"], st.ST_ACTIVE_RECENTLY)
        self.assertEqual(s["source"], st.SRC_TRANSCRIPT)

    def test_scan_activity_expires(self):
        from claude_panel import state as st
        now = st.now_ms()
        s, _ = st.apply_scan_activity(None, now - 30000, now, 120.0)
        s2, changed = st.apply_scan_activity(s, now - 30000, now + 200000, 120.0)
        self.assertTrue(changed)
        self.assertEqual(s2["state"], st.ST_UNKNOWN)

    def test_wait_stale_labeling(self):
        from claude_panel import state as st
        now = st.now_ms()
        s, _ = st.apply_event(None, self.ev("notification", "idle_prompt"), now)
        self.assertFalse(st.is_wait_stale(s, now))
        self.assertTrue(st.is_wait_stale(s, now + int(st.WAIT_STALE_S * 1000) + 1000))


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class StoreTests(unittest.TestCase):
    """store：原子写、损坏抢救、历史截断 / TTL、归档清理不碰 inbox。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cp_store_"))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def test_roundtrip(self):
        from claude_panel import paths, state as st, store
        s = store.PanelStore(self.root)
        s.sessions["s1"] = st.new_session_state("s1", st.now_ms())
        s.event_status["e1"] = {"status": "read", "arrived_ms": st.now_ms()}
        s.recent_keys[("a",)] = 1.0
        self.assertTrue(s.save())
        self.assertFalse(paths.state_path(self.root).with_name(".tmp-state.json").exists())
        s2 = store.PanelStore(self.root)
        s2.load()
        self.assertIn("s1", s2.sessions)
        self.assertEqual(s2.event_status["e1"]["status"], "read")
        self.assertEqual(s2.recent_keys[("a",)], 1.0)

    def test_corrupt_state_rescued(self):
        from claude_panel import paths, store
        paths.state_path(self.root).write_text("{broken!!!", encoding="utf-8")
        s = store.PanelStore(self.root)
        s.load()
        self.assertEqual(s.sessions, {})
        rescued = list(self.root.glob("state.broken-*.json"))
        self.assertEqual(len(rescued), 1)

    def test_history_append_and_flush(self):
        from claude_panel import store
        s = store.PanelStore(self.root)
        s.append_history({"event_id": "e1", "session_id": "s", "event_type": "stop",
                          "ts_ms": 1, "message": "m", "cwd": "c",
                          "notification_type": None, "source": "x"}, 123)
        s.flush_history()
        s2 = store.PanelStore(self.root)
        s2.load()
        self.assertEqual(len(s2.history_lines), 1)
        self.assertEqual(s2.history_lines[0]["event_id"], "e1")

    def test_history_truncated_to_cap(self):
        from claude_panel import store
        s = store.PanelStore(self.root)
        for i in range(700):
            s.append_history({"event_id": str(i), "session_id": None,
                              "event_type": "stop", "ts_ms": i, "message": None,
                              "cwd": None, "notification_type": None,
                              "source": "x"}, i)
        # 截断时机：第 601 行触发（>MAX_HISTORY）→ 保留最新 KEEP_HISTORY 行，
        # 之后又追加 99 行不再触顶 → 400 + 99 = 499
        self.assertEqual(len(s.history_lines), store.KEEP_HISTORY + 99)
        self.assertGreater(int(s.history_lines[0]["event_id"]), 100)   # 保留的是新行

    def test_prune_history_ttl(self):
        from claude_panel import store
        s = store.PanelStore(self.root)
        now = int(time.time() * 1000)
        s.append_history({"event_id": "old", "session_id": None, "event_type": "stop",
                          "ts_ms": 0, "message": None, "cwd": None,
                          "notification_type": None, "source": "x"},
                         now - 10 * 24 * 3600 * 1000)
        s.append_history({"event_id": "new", "session_id": None, "event_type": "stop",
                          "ts_ms": 0, "message": None, "cwd": None,
                          "notification_type": None, "source": "x"}, now)
        self.assertEqual(s.prune_history(now), 1)
        self.assertEqual([r["event_id"] for r in s.history_lines], ["new"])

    def test_prune_archive_never_touches_inbox(self):
        from claude_panel import store
        (self.root / "processed").mkdir(parents=True)
        (self.root / "failed").mkdir(parents=True)
        (self.root / "inbox").mkdir(parents=True)
        for i in range(210):
            (self.root / "processed" / ("%03d.json" % i)).write_text("{}", encoding="utf-8")
        for i in range(105):
            (self.root / "failed" / ("%03d.json" % i)).write_text("{}", encoding="utf-8")
        (self.root / "inbox" / "keep.json").write_text("{}", encoding="utf-8")
        info = store.prune_archive(self.root)
        self.assertEqual(info["processed_removed"], 10)
        self.assertEqual(info["failed_removed"], 5)
        self.assertTrue((self.root / "inbox" / "keep.json").exists())
        self.assertEqual(len(list((self.root / "processed").iterdir())), store.PROCESSED_MAX)

    def test_recent_keys_lru_cap(self):
        from claude_panel import store
        s = store.PanelStore(self.root)
        for i in range(300):
            s.mark_seen((i,), 100.0 + i)
        self.assertLessEqual(len(s.recent_keys), store.RECENT_KEYS_MAX)

    def test_event_status_overflow_keeps_recent(self):
        from claude_panel import store
        s = store.PanelStore(self.root)
        for i in range(1200):
            s.set_status("e%d" % i, arrived_ms=i)
        self.assertLessEqual(len(s.event_status), store.RECENT_KEYS_MAX * 4)


if HAVE_PLUGIN:
    from claude_panel import paths, state as st_mod, store as store_mod
    from claude_panel.page import ClaudePanelPage, SessionCard
    from claude_panel.popup import ClaudePopup
    from claude_panel.service import (ClaudeHookService, ClaudeSessionService,
                                      NotifyGate)
    from floatisle.ui.theme import PALETTES
    PALETTE_NAMES = tuple(PALETTES.keys())
else:  # pragma: no cover
    paths = st_mod = store_mod = SessionCard = ClaudePopup = None
    ClaudeHookService = ClaudeSessionService = NotifyGate = None
    PALETTE_NAMES = ()


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class ServiceTests(unittest.TestCase):
    """ClaudeHookService 轮询消费 / 坏事件隔离 / 去重 / 用户操作。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cp_svc_"))
        self.ctx, self.cfgdata = make_ctx()
        self.svc = ClaudeHookService(self.ctx, root=self.root)
        self.arrived = []
        self.svc.event_arrived.connect(lambda ev: self.arrived.append(ev))

    def tearDown(self):
        self.svc.stop()
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, name, node):
        d = self.root / "inbox"
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        p.write_text(json.dumps(node), encoding="utf-8")
        return p

    def ev(self, eid, etype="stop", ntype=None, sid="s1", message="m"):
        return {"schema_version": 1, "event_id": eid, "session_id": sid,
                "cwd": "D:/work/proj", "event_type": etype,
                "notification_type": ntype, "message": message,
                "timestamp": "2026-12-09T23:47:00+0800", "source": "claude_code_hook"}

    def test_poll_consumes_and_archives(self):
        self.put("a.json", self.ev("e1"))
        self.svc.start()
        self.assertEqual([e["event_id"] for e in self.arrived], ["e1"])
        self.assertTrue((self.root / "processed" / "a.json").exists())
        self.assertEqual(len(self.svc.store.history_lines), 1)
        self.assertEqual(self.svc.store.sessions["s1"]["state"], st_mod.ST_RESPONSE_ENDED)

    def test_bad_event_isolated_good_one_processed(self):
        self.put("bad.json", {"no_event_id": True})
        self.put("good.json", self.ev("e2"))
        self.svc.start()
        self.assertEqual([e["event_id"] for e in self.arrived], ["e2"])
        self.assertTrue((self.root / "failed" / "bad.json").exists())
        self.assertEqual(self.svc.diagnostics()["failed_count"], 1)

    def test_same_event_id_not_notified_twice(self):
        self.put("a.json", self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.svc.start()
        n = len(self.arrived)
        self.put("a.json", self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.svc.poll()
        self.assertEqual(len(self.arrived), n)       # event_id 幂等：不重复

    def test_same_key_retry_suppressed_short_window(self):
        """hook 重试换 UUID：同键短窗内只提醒一次，第二条记 dup 不进未读。"""
        self.put("a.json", self.ev("e1", etype="notification", ntype="permission_prompt"))
        self.svc.start()
        self.put("b.json", self.ev("e2", etype="notification", ntype="permission_prompt"))
        self.svc.poll()
        rec = self.svc.store.status_of("e2")
        self.assertIs(rec.get("dup"), True)
        self.assertEqual(rec.get("status"), st_mod.ES_HANDLED)

    def test_same_key_after_window_not_suppressed(self):
        self.put("a.json", self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.svc.start()
        self.svc.store.recent_keys.clear()           # 模拟短窗已过
        self.put("b.json", self.ev("e2", etype="notification", ntype="idle_prompt"))
        self.svc.poll()
        rec = self.svc.store.status_of("e2")
        self.assertNotEqual(rec.get("status"), st_mod.ES_HANDLED)

    def test_ignore_marks_and_leaves_history(self):
        self.put("a.json", self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.svc.start()
        self.svc.ignore("e1")
        self.assertEqual(self.svc.store.status_of("e1")["status"], st_mod.ES_IGNORED)
        self.assertEqual(len(self.svc.store.history_lines), 1)

    def test_snooze_records_until(self):
        self.put("a.json", self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.svc.start()
        self.svc.snooze("e1", 600)
        rec = self.svc.store.status_of("e1")
        self.assertEqual(rec["notify"], st_mod.NS_SNOOZED)
        self.assertGreater(rec["snooze_until_ms"], time.time() * 1000)
        self.assertGreater(self.svc.snoozed_until("s1", "idle_prompt"), 0)

    def test_mark_read(self):
        self.put("a.json", self.ev("e1"))
        self.svc.start()
        self.svc.mark_read("e1")
        self.assertEqual(self.svc.store.status_of("e1")["status"], st_mod.ES_READ)

    def test_clear_history_keeps_inbox(self):
        self.put("a.json", self.ev("e1"))
        self.svc.start()
        self.put("b.json", self.ev("e2"))            # 未消费
        self.svc.clear_history()
        self.assertEqual(self.svc.store.history_lines, [])
        self.assertTrue((self.root / "inbox" / "b.json").exists())

    def test_stop_saves_and_stops_timer(self):
        self.put("a.json", self.ev("e1"))
        self.svc.start()
        self.assertTrue(self.svc._timer.isActive())
        self.svc.stop()
        self.assertFalse(self.svc._timer.isActive())
        self.svc.stop()                              # 幂等

    def test_start_idempotent(self):
        self.svc.start()
        self.svc.start()
        self.assertTrue(self.svc._timer.isActive())
        self.svc.stop()

    def test_waiting_state_and_unread(self):
        self.put("a.json", self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.svc.start()
        self.assertIsNotNone(self.svc.session_waiting("s1"))
        self.assertEqual(self.svc.unread_count(), 1)

    def test_state_restored_across_restart(self):
        self.put("a.json", self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.svc.start()
        self.svc.stop()
        svc2 = ClaudeHookService(self.ctx, root=self.root)
        svc2.store.load()
        self.assertEqual(svc2.store.sessions["s1"]["state"], st_mod.ST_WAITING_INPUT)
        svc2.stop()

    def test_gate_popup_and_merge(self):
        self.put("a.json", self.ev("e1", etype="notification", ntype="permission_prompt"))
        self.svc.start()
        gate = NotifyGate(self.ctx)
        ev = self.arrived[0]
        self.assertEqual(gate.decide(self.svc, ev, now_s=100.0), "popup")
        self.assertEqual(gate.decide(self.svc, ev, now_s=101.0), "quiet")   # 合并窗
        self.assertEqual(gate.decide(self.svc, ev, now_s=200.0), "popup")   # 窗外再弹

    def test_gate_popup_disabled(self):
        self.put("a.json", self.ev("e1", etype="notification", ntype="permission_prompt"))
        self.svc.start()
        self.cfgdata["popup_enabled"] = False
        gate = NotifyGate(self.ctx)
        self.assertEqual(gate.decide(self.svc, self.arrived[0]), "quiet")

    def test_gate_snooze_suppresses(self):
        self.put("a.json", self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.svc.start()
        self.svc.snooze("e1", 600)
        gate = NotifyGate(self.ctx)
        self.assertEqual(gate.decide(self.svc, self.arrived[0]), "quiet")

    def test_gate_stop_is_quiet(self):
        self.put("a.json", self.ev("e1"))
        self.svc.start()
        gate = NotifyGate(self.ctx)
        self.assertEqual(gate.decide(self.svc, self.arrived[0]), "quiet")


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class SessionServiceTests(unittest.TestCase):
    """ClaudeSessionService：fake tasks + 代次防串台。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        bg_mod = __import__("floatisle.core.bg", fromlist=["init"])
        bg_mod.init()

    def setUp(self):
        self.ctx, _ = make_ctx()
        self.svc = ClaudeSessionService(self.ctx)
        self.results = []
        self.svc.sessions_updated.connect(lambda s: self.results.append(list(s)))
        self.errors = []
        self.svc.scan_failed.connect(lambda e: self.errors.append(e))

    def tearDown(self):
        self.svc.close()

    def test_refresh_submits_single_job(self):
        self.assertTrue(self.svc.refresh(force=True))
        self.assertEqual(len(self.ctx.tasks.jobs), 1)
        self.assertFalse(self.svc.refresh(force=True))      # 在飞时不再提交

    def test_busy_merge(self):
        self.svc._busy = True
        self.assertFalse(self.svc.refresh(force=True))

    def test_throttle(self):
        self.svc._last_refresh_ms = time.time()
        self.assertFalse(self.svc.refresh(force=False))
        self.assertTrue(self.svc.refresh(force=True))

    def test_stale_generation_dropped(self):
        self.svc._gen = 5
        self.svc._busy = True
        self.svc._deliver([], "", 4)                 # 旧代次：不发射
        self.assertEqual(self.results, [])
        self.assertEqual(self.svc._busy, True)       # 也没误清在飞标志

    def test_closed_drops_delivery(self):
        self.svc._gen = 5
        self.svc._busy = True
        self.svc.close()
        self.svc._deliver([], "", 5)
        self.assertEqual(self.results, [])

    def test_scan_error_reported(self):
        self.svc._gen = 1
        self.svc._deliver(None, "boom", 1)
        self.assertEqual(self.errors, ["boom"])

    def test_by_raw_id(self):
        from floatisle.services.agent.model import AgentSession
        s = AgentSession(id="claude:x", provider_id="claude", metadata={"raw_id": "x"})
        self.assertEqual(self.svc.by_raw_id([s]), {"x": s})

    def test_real_scan_roundtrip(self):
        """真 Provider + 真 scan（同步执行一次），结果经 bg.ui 回主线程。"""
        proj = Path.home() / ".claude" / "projects"
        if not proj.is_dir():
            self.skipTest("本机没有 ~/.claude/projects")
        sync = CaptureTasks()
        ctx2, _ = make_ctx(tasks=sync)
        svc = ClaudeSessionService(ctx2)
        got = []
        svc.sessions_updated.connect(lambda s: got.append(list(s)))
        try:
            self.assertTrue(svc.refresh(force=True))
            sync.drain()
            for _ in range(300):
                QtWidgets.QApplication.processEvents()
                if got or svc._closed:
                    break
                time.sleep(0.01)
            self.assertTrue(got or self.errors)
            self.assertFalse(svc._busy)
        finally:
            svc.close()


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class TerminalTests(unittest.TestCase):
    """终端匹配：唯一强匹配才聚焦；多候选不静默选择（§8.1）。"""

    def test_cwd_tail(self):
        from claude_panel.terminal import cwd_tail
        self.assertEqual(cwd_tail("D:/wisland-src"), "wisland-src")
        self.assertEqual(cwd_tail("D:\\"), "")
        self.assertEqual(cwd_tail(""), "")

    def test_unique_strong_match_focuses(self):
        from claude_panel.terminal import decide_focus
        wins = [{"hwnd": 11, "title": "wisland-src — cmd", "exe": "cmd.exe"},
                {"hwnd": 22, "title": "其他", "exe": "cmd.exe"}]
        self.assertEqual(decide_focus(wins, "D:/wisland-src"), (11, "unique_strong_match"))

    def test_two_strong_matches_refused(self):
        from claude_panel.terminal import decide_focus
        wins = [{"hwnd": 1, "title": "wisland-src", "exe": "WindowsTerminal.exe"},
                {"hwnd": 2, "title": "x wisland-src y", "exe": "cmd.exe"}]
        hwnd, why = decide_focus(wins, "D:/wisland-src")
        self.assertIsNone(hwnd)
        self.assertTrue(why.startswith("ambiguous"))

    def test_weak_only_not_chosen(self):
        from claude_panel.terminal import decide_focus
        wins = [{"hwnd": 1, "title": "claude", "exe": "cmd.exe"}]
        hwnd, why = decide_focus(wins, "D:/nowhere-matching")
        self.assertIsNone(hwnd)
        self.assertEqual(why, "weak_only:1")

    def test_no_candidate(self):
        from claude_panel.terminal import decide_focus
        hwnd, why = decide_focus([{"hwnd": 1, "title": "浏览器", "exe": "msedge.exe"}], "D:/x")
        self.assertIsNone(hwnd)
        self.assertEqual(why, "no_candidate")

    def test_non_terminal_exe_filtered(self):
        from claude_panel.terminal import find_candidates
        wins = [{"hwnd": 1, "title": "wisland-src 编辑器", "exe": "Code.exe"}]
        self.assertEqual(find_candidates(wins, "D:/wisland-src"), [])

    def test_case_insensitive_title_match(self):
        from claude_panel.terminal import decide_focus
        wins = [{"hwnd": 7, "title": "WISLAND-SRC - bash", "exe": "pwsh.exe"}]
        self.assertEqual(decide_focus(wins, "d:/WISLAND-SRC")[0], 7)

    def test_agent_host_orca_detected(self):
        """会话宿主应用（Orca）：标题恰为 Orca 时取该窗口；外部只做窗口聚焦。"""
        from claude_panel.terminal import agent_host_hwnd
        wins = [{"hwnd": 40, "title": "Orca", "exe": "C:\\apps\\orca\\Orca.exe"},
                {"hwnd": 41, "title": "Orca", "exe": "C:\\apps\\orca\\Orca.exe"}]
        self.assertEqual(agent_host_hwnd(wins), 40)
        self.assertIsNone(agent_host_hwnd([{"hwnd": 1, "title": "浏览器",
                                            "exe": "msedge.exe"}]))

    def test_agent_host_prefers_exact_title(self):
        from claude_panel.terminal import agent_host_hwnd
        wins = [{"hwnd": 50, "title": "Claude Code - Orca", "exe": "C:\\a\\Orca.exe"},
                {"hwnd": 51, "title": "Orca", "exe": "C:\\a\\Orca.exe"}]
        self.assertEqual(agent_host_hwnd(wins), 51)    # 标题全等的优先


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class HookConfigTests(unittest.TestCase):
    """配置片段：动态路径、PowerShell `&` 调用形式、matcher 键（探针报告 §1）。"""

    def test_snippet_contains_dynamic_paths(self):
        from claude_panel import hookconfig
        text = hookconfig.build_snippet("/tmp/dd", interpreter="/bin/py", script="/s/hook.py")
        self.assertIn("/tmp/dd", text)
        self.assertIn("/s/hook.py", text)
        self.assertNotIn("wisland", text)            # 不得硬编码开发机路径

    def test_snippet_plain_quoted_form(self):
        """2026-12-10 回归：cmd 与 Git Bash 都执行裸引号形式；
        `&`（语法错误）与 `cmd /c` 包装（bash 下静默挂起）都不用。"""
        from claude_panel import hookconfig
        node = json.loads(hookconfig.build_snippet("D:/x y", interpreter="D:/p python.exe",
                                                   script="D:/h k/hook.py"))
        cmd = node["hooks"]["Notification"][0]["hooks"][0]["command"]
        self.assertEqual(cmd,
                         '"D:/p python.exe" "D:/h k/hook.py" notification '
                         '--data-dir "D:/x y"')
        self.assertFalse(cmd.startswith("&"), "cmd/bash 不接受 & 调用形式")
        self.assertFalse(cmd.startswith("cmd /c"), "cmd /c 包装在 bash 下静默挂起")

    def test_snippet_three_events_with_matcher(self):
        from claude_panel import hookconfig
        node = json.loads(hookconfig.build_snippet("X"))
        self.assertEqual(set(node["hooks"]),
                         {"Notification", "Stop", "UserPromptSubmit"})
        for entries in node["hooks"].values():
            self.assertIn("matcher", entries[0])
            self.assertEqual(entries[0]["hooks"][0]["type"], "command")
            self.assertIn("timeout", entries[0]["hooks"][0])

    def test_snippet_tags_match_events(self):
        from claude_panel import hookconfig
        text = hookconfig.build_snippet("X")
        self.assertIn("notification --data-dir", text)
        self.assertIn("stop --data-dir", text)
        self.assertIn("user_prompt --data-dir", text)

    def test_interpreter_exists(self):
        from claude_panel import hookconfig
        p = hookconfig.interpreter_path()
        self.assertTrue(os.path.isfile(p))
        self.assertTrue(os.path.basename(p).lower().startswith("python"))

    def test_plugin_dir_is_plugin_home(self):
        from claude_panel import hookconfig
        self.assertEqual(hookconfig.plugin_dir(), PLUGIN_DIR)


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class PageTests(unittest.TestCase):
    """页面：空态 / 引导 / 等待 / 兜底列表 / 诊断；回复失败保输入（§8.2）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cp_page_"))
        self.ctx, self.cfgdata = make_ctx()
        # 隔离真实用户 settings.json（开发机上可能真的配了 hooks，会污染状态判定）
        o = patch("claude_panel.hookconfig.hook_config_present", return_value=False)
        o.start()
        self.addCleanup(o.stop)
        with patch("claude_panel.paths.default_root", return_value=self.root):
            from claude_panel import setup as plugin_setup
            pages = plugin_setup(self.ctx)
        self.page = pages[0]
        self.panel = self.ctx.claude_panel

    def tearDown(self):
        from claude_panel import on_stop as plugin_on_stop
        try:
            plugin_on_stop(self.ctx)
        except Exception:                            # noqa: BLE001
            pass
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, name, node):
        d = self.root / "inbox"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(json.dumps(node), encoding="utf-8")

    def ev(self, eid, etype="stop", ntype=None, sid="s1", message="m"):
        return {"schema_version": 1, "event_id": eid, "session_id": sid,
                "cwd": "D:/work/proj", "event_type": etype,
                "notification_type": ntype, "message": message,
                "timestamp": "2026-12-09T23:47:00+0800",
                "source": "claude_code_hook"}

    def consume(self, node):
        self.put("a.json", node)
        self.panel.hooks.store.load()
        self.panel.hooks.poll()
        QtWidgets.QApplication.processEvents()   # 冲掉 deleteLater 滞留的旧卡

    def cards_in(self, body):
        # deleteLater 的滞留卡要显式冲掉：processEvents 不处理 DeferredDelete
        QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        QtWidgets.QApplication.processEvents()
        return body.findChildren(SessionCard)

    def sess(self, raw_id, cwd="D:/work/proj", title="t"):
        from floatisle.services.agent.model import AgentSession
        return AgentSession(id="claude:%s" % raw_id, provider_id="claude", title=title,
                            working_directory=cwd, updated_at=st_mod.now_ms(),
                            metadata={"raw_id": raw_id})

    def test_page_registered(self):
        self.assertEqual(self.page.key, "claude_panel")
        self.assertEqual(self.page.title, "Claude Code")
        self.assertEqual(self.page.height, 620)

    def test_empty_state_shows_guidance(self):
        self.page.rebuild()
        self.assertFalse(self.page.guide.isHidden())
        self.assertIn("复制", self.page.copy_btn.text)

    def test_guidance_text_mentions_merge_and_backup(self):
        self.page.rebuild()
        text = self.page.guide_text.text()
        self.assertIn("合并", text)
        self.assertIn("备份", text)

    def test_waiting_event_shows_card_and_hides_guide(self):
        self.consume(self.ev("e1", etype="notification", ntype="permission_prompt",
                             message="permission to use Bash"))
        self.page.rebuild()
        self.assertTrue(self.page.guide.isHidden())
        self.assertEqual(self.page.kpi_wait._n, 1)
        cards = self.cards_in(self.page.wait_body)
        self.assertEqual(len(cards), 1)
        self.assertIn("权限确认", cards[0].status.text())

    def test_clear_history_keeps_guide_hidden(self):
        """清理历史 ≠ 卸载 hooks：引导不再重现（consumed 计数保留）。"""
        self.consume(self.ev("e1"))
        self.page.rebuild()
        self.assertTrue(self.page.guide.isHidden())
        self.panel.hooks.clear_history()
        self.page.rebuild()
        self.assertTrue(self.page.guide.isHidden())
        self.assertEqual(self.panel.hooks.store.history_lines, [])

    def test_scan_fallback_lists_sessions_without_hooks(self):
        """未装 hooks：会话列表仍可用（§17.5）。"""
        self.panel.hooks.store.load()
        self.page._on_sessions([self.sess("x1", "D:/repo/a", "修复登录")])
        w, a, e = self.page.build_items()
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["title"], "修复登录")
        self.assertTrue(a[0]["raw_id"])

    def test_ignore_cwds_filters_sessions_and_events(self):
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.cfgdata["ignore_cwds"] = ["d:/work/proj"]
        self.page._on_sessions([self.sess("x2", "D:/work/proj/sub")])
        w, a, e = self.page.build_items()
        self.assertEqual((len(w), len(a)), (0, 0))

    def test_unbound_waiting_event_listed(self):
        node = self.ev("e9", etype="notification", ntype="permission_prompt")
        node["session_id"] = None
        self.consume(node)
        self.page.rebuild()
        w, _a, _e = self.page.build_items()
        self.assertEqual(len(w), 1)
        self.assertIn("未关联会话", w[0]["status_line"])
        self.assertIsNone(w[0]["raw_id"])

    class _Clip:
        """内存剪贴板（offscreen 平台的真实剪贴板回读不可靠，用假件确定化）。"""

        def __init__(self, broken: bool = False):
            self._text = ""
            self._broken = broken

        def setText(self, t):
            self._text = "" if self._broken else str(t)

        def text(self):
            return self._text

    def test_reply_failure_keeps_input(self):
        """剪贴板失败：输入保留（§8.2）。"""
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.page._on_sessions([self.sess("s1")])
        cards = self.cards_in(self.page.wait_body)
        self.assertEqual(len(cards), 1)
        card = cards[0]
        card.reply_edit.setText("我的回复")
        with patch.object(QtWidgets.QApplication, "clipboard",
                          staticmethod(lambda: self._Clip(broken=True))):
            card.act.emit("reply", card.item["key"], "我的回复")
        self.assertEqual(card.reply_edit.text(), "我的回复")   # 输入未丢

    def test_reply_success_clears_input(self):
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.page._on_sessions([self.sess("s1")])
        card = self.cards_in(self.page.wait_body)[0]
        card.reply_edit.setText("回复A")
        with patch.object(QtWidgets.QApplication, "clipboard",
                          staticmethod(lambda: self._Clip())), \
                patch.object(self.page, "_terminal_action",
                             return_value=(True, "已聚焦对应终端")):
            card.act.emit("reply", card.item["key"], "回复A")
        self.assertEqual(card.reply_edit.text(), "")

    def test_go_without_raw_id_reports(self):
        node = self.ev("e9", etype="notification", ntype="idle_prompt")
        node["session_id"] = None
        self.consume(node)
        self.page.rebuild()
        card = self.cards_in(self.page.wait_body)[0]
        card.act.emit("go", card.item["key"], "")
        self.assertIn("Session ID", self.page.feedback.text())

    def test_ignore_action_marks_event(self):
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.page.rebuild()
        card = self.cards_in(self.page.wait_body)[0]
        card.act.emit("ignore", card.item["key"], "")
        self.assertEqual(self.panel.hooks.store.status_of("e1")["status"],
                         st_mod.ES_IGNORED)

    def test_read_action_keeps_waiting_semantics(self):
        """标记已读不清除会话等待语义（§18.2）。"""
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.page.rebuild()
        card = self.cards_in(self.page.wait_body)[0]
        card.act.emit("read", card.item["key"], "")
        self.assertEqual(self.panel.hooks.store.sessions["s1"]["state"],
                         st_mod.ST_WAITING_INPUT)

    def test_snooze_action_records(self):
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.page.rebuild()
        card = self.cards_in(self.page.wait_body)[0]
        card.act.emit("snooze", card.item["key"], "")
        self.assertGreater(self.panel.hooks.snoozed_until("s1", "idle_prompt"), 0)

    def test_card_expand_shows_detail(self):
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.page.rebuild()
        card = self.cards_in(self.page.wait_body)[0]
        card.toggle_expand()
        self.assertIn("事件：", card.detail.text())
        self.assertIn("notification", card.detail.text())

    def test_diag_toggle_fills_content(self):
        self.page.rebuild()
        self.page._toggle_diag()
        self.assertFalse(self.page.diag_wrap.isHidden())
        self.assertIn("inbox", self.page.diag.text())
        self.assertNotIn("last_assistant_message", self.page.diag.text())

    def test_diagnosis_never_shows_message_content(self):
        """诊断不展示完整 message（§17.6）。"""
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt",
                             message="非常私密的等待内容"))
        self.page._toggle_diag()
        self.assertNotIn("非常私密的等待内容", self.page.diag.text())

    def test_show_menu_no_import_error(self):
        """更多菜单可构建（回归：menu_qss 是 theme 单例方法，曾误当模块级函数导入）。"""
        from floatisle.ui.theme import theme
        bg, fg, sel = theme.menu_qss()           # 接口存在且返回三元组
        self.assertTrue(all(isinstance(c, str) for c in (bg, fg, sel)))
        menu = self.page._build_menu()           # 构建与弹出分离，测试不进模态 exec
        self.assertEqual(len(menu.actions()), 3)  # 复制配置 / 诊断开关 / 清理历史

    def test_unwire_stops_rebuilds(self):
        """断开后 events_changed 不再触达页面（mock 必须在接线前替换类方法）。"""
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.page.unwire()               # 先摘掉原页面的真实连接，隔离本次被测对象
        calls = []
        with patch.object(ClaudePanelPage, "rebuild",
                          side_effect=lambda *a: calls.append(1)):
            page = ClaudePanelPage(self.ctx)         # _wire 连到的就是这个 mock
            page.unwire()
            self.panel.hooks.events_changed.emit()
            self.assertEqual(calls, [])
            self.panel.hooks.poll()
            self.assertEqual(calls, [])
        # 对照组：不 unwire 的新页面会被触发（_on_event 与 events_changed 两条路径）
        calls2 = []
        with patch.object(ClaudePanelPage, "rebuild",
                          side_effect=lambda *a: calls2.append(1)):
            page2 = ClaudePanelPage(self.ctx)
            self.panel.hooks.events_changed.emit()
            self.assertGreaterEqual(len(calls2), 1)

    def test_palette_loop_render(self):
        """8 套色板逐一渲染（§17.9）：页面 + 浮窗 + 引导全部出图不炸。"""
        from floatisle.ui.theme import theme
        self.consume(self.ev("e1", etype="notification", ntype="permission_prompt",
                             message="需要权限"))
        self.page.resize(616, 620)
        was = theme.mode
        try:
            for pal in PALETTE_NAMES:
                theme.set_mode(pal)
                self.page.rebuild()
                self.assertFalse(self.page.grab().isNull(), pal)
                popup = ClaudePopup()
                popup.push({"event_id": "p1", "kind": "waiting_permission",
                            "title": "t", "cwd_tail": "c", "message": "m",
                            "priority": 3})
                self.assertFalse(popup.grab().isNull(), pal)
                popup.close()
        finally:
            theme.set_mode(was)


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class DashboardTests(unittest.TestCase):
    """仪表盘视图（§17 新版）：KPI 口径 / 趋势真实性 / 时间线脱敏 / 未知不摊入 / 视图切换。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cp_dash_"))
        self.ctx, self.cfgdata = make_ctx()
        # 隔离真实用户 settings.json（开发机上可能真的配了 hooks）
        o = patch("claude_panel.hookconfig.hook_config_present", return_value=False)
        o.start()
        self.addCleanup(o.stop)
        with patch("claude_panel.paths.default_root", return_value=self.root):
            from claude_panel import setup as plugin_setup
            pages = plugin_setup(self.ctx)
        self.page = pages[0]
        self.panel = self.ctx.claude_panel
        # 生产环境里 on_start 会建数据目录；测试直接消费事件，先补齐归档目录
        from claude_panel import paths as pl_paths
        pl_paths.ensure_dirs(self.root)

    def flush_cards(self):
        """冲掉 deleteLater 滞留的旧卡（同 cards_in 的做法）。"""
        QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        QtWidgets.QApplication.processEvents()

    def tearDown(self):
        from claude_panel import on_stop as plugin_on_stop
        try:
            plugin_on_stop(self.ctx)
        except Exception:                            # noqa: BLE001
            pass
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, name, node):
        d = self.root / "inbox"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(json.dumps(node), encoding="utf-8")

    def ev(self, eid, etype="stop", ntype=None, sid="s1", message="m"):
        return {"schema_version": 1, "event_id": eid, "session_id": sid,
                "cwd": "D:/work/proj", "event_type": etype,
                "notification_type": ntype, "message": message,
                "timestamp": "2026-12-09T23:47:00+0800",
                "source": "claude_code_hook"}

    def consume(self, node):
        self.put("a.json", node)
        self.panel.hooks.store.load()
        self.panel.hooks.poll()
        QtWidgets.QApplication.processEvents()

    def sess(self, raw_id, cwd="D:/work/proj", title="t", updated_ms=None):
        from floatisle.services.agent.model import AgentSession
        return AgentSession(id="claude:%s" % raw_id, provider_id="claude", title=title,
                            working_directory=cwd,
                            updated_at=updated_ms if updated_ms is not None
                            else st_mod.now_ms(),
                            metadata={"raw_id": raw_id})

    def test_kpi_counts_and_permission_subline(self):
        self.consume(self.ev("e1", etype="notification", ntype="permission_prompt"))
        self.consume(self.ev("e2", etype="notification", ntype="idle_prompt", sid="s2"))
        self.assertEqual(self.page.kpi_wait._n, 2)
        self.assertIn("1 项等待权限确认", self.page.kpi_wait._sub)
        self.assertEqual(self.page.kpi_end._n, 0)

    def test_stop_event_feeds_ended_kpi(self):
        node = self.ev("e1", etype="stop")
        from datetime import datetime
        node["timestamp"] = datetime.now().astimezone().isoformat()  # 须在 6h TTL 内
        self.consume(node)
        self.assertEqual(self.page.kpi_end._n, 1)
        self.assertEqual(self.page.kpi_wait._n, 0)

    def test_trend_only_draws_with_real_history(self):
        """无 Hook 历史：趋势不出图（§17.3 不伪造曲线）；有事件后画真实桶。"""
        self.page.rebuild()
        self.assertIsNone(self.page.trend_card._values)
        self.assertIn("Hooks", self.page.trend_card._empty_text)
        self.consume(self.ev("e1", etype="stop"))
        values, labels = self.page._trend_series()
        self.assertEqual(sum(values), 1)          # 刚消费的那条
        self.assertEqual(len(values), len(labels), 6)

    def test_timeline_marks_unbound_and_never_shows_message(self):
        node = self.ev("e9", etype="notification", ntype="permission_prompt",
                       message="非常私密的等待内容")
        node["session_id"] = None
        self.consume(node)
        rows = self.page._timeline_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sub"], "未关联会话")
        self.assertEqual(rows[0]["title"], "权限等待")
        self.assertNotIn("非常私密的等待内容", str(rows))

    def test_dist_unknown_not_merged(self):
        """装了 hooks 后无活动的扫描会话计为「未知」，不摊入其他状态（§17.4）。"""
        self.consume(self.ev("e1", etype="stop"))          # 已消费 1 条 = hooks 在装
        old = st_mod.now_ms() - 3600_000                   # 1 小时前，窗口外
        self.page._on_sessions([self.sess("x1", updated_ms=old)])
        c = self.page.dist_card._counts
        self.assertEqual(c["未知"], 1)
        self.assertEqual(c["等待"] + c["活动中"] + c["已结束"] + c["未知"], 1)

    def test_focus_primary_card_and_compact_rows(self):
        self.consume(self.ev("e1", etype="notification", ntype="permission_prompt"))
        self.consume(self.ev("e2", etype="notification", ntype="idle_prompt", sid="s2"))
        from claude_panel.page import SessionCard, WaitRow
        self.flush_cards()
        primary = self.page.focus_primary.findChildren(SessionCard)
        self.assertEqual(len(primary), 1)
        self.assertEqual(primary[0].item["state"], st_mod.ST_WAITING_PERMISSION)
        rows = self.page.focus_rows.findChildren(WaitRow)
        self.flush_cards()
        rows = self.page.focus_rows.findChildren(WaitRow)
        self.assertEqual(len(rows), 1)                     # idle_prompt 降级为紧凑行

    def test_view_switch_defaults_to_dashboard(self):
        from claude_panel.page import SessionCard
        self.assertEqual(self.page.stack.currentIndex(), 0)
        self.page._switch_view(1)
        self.assertEqual(self.page.stack.currentIndex(), 1)
        self.page.rebuild()                                # 换视图不重置用户选择
        self.assertEqual(self.page.stack.currentIndex(), 1)
        # 会话管理视图里三组卡仍然重建
        self.consume(self.ev("e1", etype="notification", ntype="idle_prompt"))
        self.page._switch_view(1)
        QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        self.assertEqual(len(self.page.wait_body.findChildren(SessionCard)), 1)

    def test_hooks_pill_three_states(self):
        self.page.rebuild()
        self.assertIn("未安装", self.page.hooks_pill._text)
        self.consume(self.ev("e1", etype="stop"))
        self.assertIn("已连接", self.page.hooks_pill._text)
        self.put("bad.json", "{not-json")
        self.panel.hooks.poll()
        self.page.rebuild()
        self.assertIn("异常", self.page.hooks_pill._text)

    def test_hooks_pill_configured_but_no_events(self):
        """settings.json 已登记 hook 但尚无事件：中性「已配置 · 等待首个事件」，
        不得显示「未安装」（§17.9 也不能假装已连接）。"""
        with patch("claude_panel.hookconfig.hook_config_present", return_value=True):
            self.page.rebuild()
        self.assertIn("已配置", self.page.hooks_pill._text)
        self.assertIn("等待首个事件", self.page.hooks_pill._text)
        self.assertTrue(self.page.guide.isHidden())       # 引导横幅非阻断
        self.assertFalse(self.page.dash_hint.isHidden())  # 但仍给中性提示

    def test_consumed_evidence_survives_restart(self):
        """历史/事件状态里留有消费记录也算证据：重启（含强杀没来得及 flush）后
        不倒退回「未安装」/「已配置待事件」。"""
        self.consume(self.ev("e1", etype="stop"))
        self.panel.hooks._consumed_count = 0              # 模拟重启后计数器归零
        self.panel.hooks.store.history_lines = []         # 模拟强杀：历史没落盘
        self.page.rebuild()
        self.assertIn("已连接", self.page.hooks_pill._text)

    def test_dashboard_empty_state_when_nothing(self):
        self.page.rebuild()
        self.assertFalse(self.page.dash_empty.isHidden())
        self.assertIn("没有发现", self.page.dash_empty.text())
        self.page._on_sessions([self.sess("x1", "D:/repo/a", "修复登录")])
        self.assertTrue(self.page.dash_empty.isHidden())

    def test_recent_list_prefers_waiting_and_dedupes(self):
        self.consume(self.ev("e1", etype="notification", ntype="permission_prompt"))
        self.page._on_sessions([self.sess("s1", title="项目重构")])
        rows = self.page.recent_list._rows
        self.assertTrue(rows)
        self.assertEqual(len({r["item"]["key"] for r in rows}), len(rows))
        self.assertEqual(rows[0]["state"], "等待权限")


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class PopupTests(unittest.TestCase):
    """浮窗：队列轮换 / 不重复 / 关闭≠已读 / 不抢焦点属性。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.popup = ClaudePopup()

    def tearDown(self):
        self.popup.close()

    def test_no_activate_attributes(self):
        from PySide6.QtCore import Qt
        self.assertTrue(bool(self.popup.testAttribute(
            Qt.WidgetAttribute.WA_ShowWithoutActivating)))

    def test_push_dedupes_same_event(self):
        payload = {"event_id": "x", "kind": "waiting_input", "title": "t",
                   "cwd_tail": "c", "message": "m", "priority": 1}
        self.popup.push(dict(payload))
        self.popup.push(dict(payload))
        self.assertEqual(len(self.popup._queue), 1)

    def test_queue_cap(self):
        from claude_panel.popup import POPUP_QUEUE_MAX
        for i in range(POPUP_QUEUE_MAX + 3):
            self.popup.push({"event_id": str(i), "kind": "waiting_input", "title": "t",
                             "cwd_tail": "c", "message": "m", "priority": 1})
        self.assertLessEqual(len(self.popup._queue), POPUP_QUEUE_MAX)

    def test_higher_priority_takes_over(self):
        self.popup.push({"event_id": "a", "kind": "waiting_input", "title": "t",
                         "cwd_tail": "c", "message": "m", "priority": 1})
        self.popup.push({"event_id": "b", "kind": "waiting_permission", "title": "t",
                         "cwd_tail": "c", "message": "m", "priority": 3})
        self.assertEqual(self.popup._current()["kind"], "waiting_permission")
        self.assertEqual(self.popup._kind.text(), "等待权限确认")

    def test_dismiss_not_mark_read(self):
        """关闭浮窗不改事件状态（§18.2）：popup 只发信号，不碰 store。"""
        self.popup.push({"event_id": "a", "kind": "waiting_input", "title": "t",
                         "cwd_tail": "c", "message": "m", "priority": 1})
        self.popup.dismiss()
        self.assertEqual(self.popup._queue, [])
        self.assertFalse(self.popup._hold.isActive())

    def test_cycle_badge(self):
        for i in range(3):
            self.popup.push({"event_id": str(i), "kind": "waiting_input", "title": "t",
                             "cwd_tail": "c", "message": "m", "priority": 1})
        # 同优先级入队不打断当前展示位（新条目在队列尾部）
        self.assertEqual(self.popup._badge.text(), "1/3")
        self.popup._cycle(1)
        self.assertEqual(self.popup._badge.text(), "2/3")

    def test_go_signal_carries_payload(self):
        got = []
        self.popup.go_clicked.connect(lambda p: got.append(p))
        self.popup.push({"event_id": "a", "kind": "waiting_input", "title": "t",
                         "cwd_tail": "c", "message": "m", "priority": 1})
        self.popup._go.clicked.emit()
        self.assertEqual(got[0]["event_id"], "a")


@unittest.skipUnless(HAVE_PLUGIN, "插件目录不存在（CI / 未安装）")
class LifecycleTests(unittest.TestCase):
    """插件生命周期：start/stop 清定时器、关浮窗、断信号（§12.2 / §15.9）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cp_life_"))
        self.ctx, self.cfgdata = make_ctx()
        with patch("claude_panel.paths.default_root", return_value=self.root):
            from claude_panel import setup as plugin_setup
            pages = plugin_setup(self.ctx)
        self.page = pages[0]
        self.panel = self.ctx.claude_panel

    def tearDown(self):
        from claude_panel import on_stop as plugin_on_stop
        plugin_on_stop(self.ctx)
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def test_setup_exposes_panel_and_page(self):
        self.assertIs(self.page.ctx.claude_panel, self.panel)
        self.assertIsNotNone(self.panel.hooks)
        self.assertIsNotNone(self.panel.sessions)

    def test_start_and_stop_full_cleanup(self):
        from claude_panel import on_start, on_stop
        on_start(self.ctx)
        panel = self.panel
        self.assertTrue(panel.hooks._timer.isActive())
        panel._ensure_popup()
        self.assertIsNotNone(panel.popup)
        on_stop(self.ctx)
        self.assertFalse(panel.hooks._timer.isActive())
        self.assertIsNone(panel.popup)
        self.assertFalse(panel._alive)

    def test_on_stop_idempotent(self):
        from claude_panel import on_start, on_stop
        on_start(self.ctx)
        on_stop(self.ctx)
        on_stop(self.ctx)                            # 幂等：不炸、不重复清理
        self.assertFalse(self.panel._alive)

    def test_events_after_stop_do_not_create_popup(self):
        from claude_panel import on_start, on_stop
        on_start(self.ctx)
        panel = self.panel
        on_stop(self.ctx)
        panel._on_event({"event_type": "notification",
                         "notification_type": "permission_prompt",
                         "event_id": "x", "session_id": "s", "cwd": "c"})
        self.assertIsNone(panel.popup)              # 停用后不再弹（§12.2）

    def test_page_unwired_on_stop(self):
        """on_stop 断开页面订阅：之后 hooks 发信号不再触达页面。"""
        from claude_panel import on_start, on_stop
        on_start(self.ctx)
        self.page.unwire()               # 先摘掉原页面的真实连接，隔离本次被测对象
        calls = []
        with patch.object(ClaudePanelPage, "rebuild",
                          side_effect=lambda *a: calls.append(1)):
            page = ClaudePanelPage(self.ctx)
            self.ctx.pages = {"claude_panel": page}
            on_stop(self.ctx)                        # page_unwire 断开 mock 连接
            self.panel.hooks.events_changed.emit()
            self.assertEqual(calls, [])

    def test_light_notice_survives_missing_island(self):
        from claude_panel import on_start
        on_start(self.ctx)
        panel = self.panel
        panel.ctx.island = None
        panel._on_event({"event_type": "stop", "event_id": "x", "session_id": "s",
                         "cwd": "c", "notification_type": None})

        class BadIsland:
            def activity(self, *_a):
                raise RuntimeError("island gone")

        panel.ctx.island = BadIsland()              # 假 island 抛错也不能拖垮插件
        panel._on_event({"event_type": "notification",
                         "notification_type": "idle_prompt", "event_id": "y",
                         "session_id": "s", "cwd": "c"})

    def test_plugin_manager_e2e(self):
        """真 PluginManager：manifest 检查 + 门面 setup 契约（external_dir 即真实目录）。"""
        from floatisle.core.config import cfg as real_cfg
        from floatisle.core.plugin import PluginManager
        mgr = PluginManager(self.ctx, external_dir=PLUGIN_DIR.parent,
                            config_path=self.root / "plugins_config.json")
        backup = list(real_cfg.get("plugins.enabled", []) or [])
        try:
            real_cfg.set("plugins.enabled", ["claude_panel"], save=False)
            with patch("claude_panel.paths.default_root", return_value=self.root):
                pages = mgr.load_enabled(existing_keys={"home"})
        finally:
            real_cfg.set("plugins.enabled", backup, save=False)
        self.assertEqual(mgr.states().get("claude_panel"), "loaded")
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0].key, "claude_panel")


if __name__ == "__main__":
    unittest.main()
