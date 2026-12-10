# -*- coding: utf-8 -*-
"""插件服务层：inbox 轮询消费（ClaudeHookService）与会话扫描（ClaudeSessionService）。

线程模型（设计稿 §12.3 / AGENTS §5）：QTimer 在主线程，每 tick 只扫 inbox 的
小事件文件（单事件单文件，量级 KB）；历史截断与归档清理走 ctx.tasks 后台池
（快照式投递，不在主线程做批量重写）；会话扫描复用主程序 ClaudeProvider
（scan 绝不抛、probe 是一次 stat，只能在池线程调），结果经 core.bg.ui 回主线程。

生命周期（§12.2）：start() 起表、stop() 停表（幂等）；后台任务由 ctx.tasks
托管，插件停用时管理器先关闸再调 on_stop——这里只需保证 stop 后不再有
新的主线程回调写 UI。
"""
from __future__ import annotations

import time
from pathlib import Path

from PySide6 import QtCore

from floatisle.core import bg as _bg
from floatisle.services.agent.providers import ClaudeProvider

from . import events as ev_mod
from . import paths, state as st_mod, store as store_mod

POLL_DEFAULT_S = 2.0
RUNNING_WINDOW_DEFAULT_S = 120.0
SNOOZE_DEFAULT_S = 600.0
#: 同会话同类提醒的合并窗（§18.4）：窗内重复只进页面、不重复弹
MERGE_WINDOW_S = 8.0
#: Hook 事件触发的补充刷新节流（§18.1）
EVENT_REFRESH_THROTTLE_S = 5.0
#: 「近期活动」分组里响应结束的保留时长（之后只留状态不进组）
ENDED_GROUP_TTL_S = 6 * 3600.0


class ClaudeHookService(QtCore.QObject):
    """通道 A：hook 落盘事件的消费、状态迁移、历史与诊断。"""

    events_changed = QtCore.Signal()
    event_arrived = QtCore.Signal(dict)          # 规范化事件（已入库、已去重）
    diagnostics_changed = QtCore.Signal()

    def __init__(self, ctx, root=None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.root = paths.default_root() if root is None else Path(root)
        self.store = store_mod.PanelStore(self.root)
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self.poll)
        self._running = False
        self._dirty = False
        self._maintaining = False
        self._last_scan_ms = 0
        self._last_consume_ms = 0
        self._last_error = ""
        self._failed_count = 0
        self._consumed_count = 0

    # ------------------------------------------------------------ 生命周期
    def start(self) -> None:
        """起表 + 恢复：建目录、载状态、立刻消费一次 inbox 遗留。"""
        if self._running:
            return
        self._running = True
        if not paths.ensure_dirs(self.root):
            self._last_error = "数据目录不可用（无法创建/写入）"
        self.store.load()
        self._reschedule()
        self.poll()                              # 启动即消费停用期间积压的事件
        self._request_maintenance()

    def stop(self) -> None:
        """停表（幂等）。状态与历史立即落盘一次；后台任务由管理器统一收。"""
        if not self._running:
            return
        self._running = False
        self._timer.stop()
        if self._dirty:
            self.store.save()
            self._dirty = False
        self.store.flush_history()               # 退出前把运行期累积的历史刷回盘

    def _reschedule(self) -> None:
        interval = self._cfg_float("poll_interval_s", POLL_DEFAULT_S)
        if interval < 0.5:
            interval = 0.5                       # 下限：不鼓励高频空转
        self._timer.setInterval(int(interval * 1000))
        if self._running and not self._timer.isActive():
            self._timer.start()

    def reload_config(self) -> None:
        """配置改后安全重设定时器（不重复创建，§18.3）。"""
        self._reschedule()

    def _cfg_float(self, key, default):
        try:
            v = float(self.ctx.config.get(key, default))
        except (TypeError, ValueError):
            return default
        return v if v == v and 0 < v < 86400 else default

    # ------------------------------------------------------------ 轮询消费
    def poll(self) -> None:
        """扫 inbox → 逐条解析消费 → 归档。单条坏事件不阻塞其他事件。"""
        self._last_scan_ms = int(time.time() * 1000)
        inbox = paths.inbox_dir(self.root)
        moved_any = False
        for path in paths.event_files(inbox):
            ev, reason = ev_mod.parse_event_file(path)
            if ev is None:
                self._to_failed(path, reason)
                continue
            self._consume(ev)
            self._to_processed(path)
            moved_any = True
        if moved_any:
            self._last_consume_ms = int(time.time() * 1000)
        if self._dirty:
            self.store.save()
            self._dirty = False
            self.events_changed.emit()
        self.diagnostics_changed.emit()

    def _consume(self, ev: dict) -> None:
        now_s = time.time()
        key = ev_mod.dedupe_key(ev)
        if self.store.seen_recently(key, now_s, ev_mod.SUPPRESS_WINDOW_S):
            self._record_status(ev, status=st_mod.ES_HANDLED, dup=True)
            return                              # 短窗重复：入库但不重复提醒
        self.store.mark_seen(key, now_s)
        arrived = int(time.time() * 1000)
        self._record_status(ev, status=st_mod.ES_UNREAD, arrived_ms=arrived)
        sid = ev.get("session_id") or ""
        if sid:
            prev = self.store.sessions.get(sid)
            new_state, _notes = st_mod.apply_event(prev, ev, arrived)
            new_state["cwd"] = ev.get("cwd") or (prev or {}).get("cwd") or ""
            new_state["last_event"] = {"event_id": ev.get("event_id"),
                                       "message": ev.get("message"),
                                       "event_type": ev.get("event_type"),
                                       "notification_type": ev.get("notification_type"),
                                       "ts_ms": ev.get("ts_ms")}
            self.store.sessions[sid] = new_state
        self.store.append_history(ev, arrived)
        self._consumed_count += 1
        self._dirty = True
        self.event_arrived.emit(dict(ev))

    def _record_status(self, ev: dict, status: str, arrived_ms: int = 0, dup: bool = False) -> None:
        rec = self.store.status_of(ev.get("event_id") or "")
        self.store.set_status(ev.get("event_id") or "", arrived_ms or int(time.time() * 1000),
                              status=status, notify=rec.get("notify") or st_mod.NS_NOT_NOTIFIED,
                              dup=dup, event_type=ev.get("event_type"),
                              notification_type=ev.get("notification_type"),
                              session_id=ev.get("session_id"), cwd=ev.get("cwd"),
                              message=ev.get("message"), ts_ms=ev.get("ts_ms"))

    def _to_processed(self, path) -> None:
        try:
            path.replace(paths.processed_dir(self.root) / path.name)
        except OSError as e:
            self._last_error = "归档失败 %r" % e

    def _to_failed(self, path, reason: str) -> None:
        self._failed_count += 1
        self._last_error = (reason or "未知错误")[:160]
        try:
            path.replace(paths.failed_dir(self.root) / path.name)
        except OSError:
            pass                                # 移不动就留在原地，下轮再试
        try:
            self.ctx.log.warning("claude_panel 坏事件 %s：%s" % (path.name, self._last_error))
        except Exception:                     # noqa: BLE001 — 日志失败不影响消费
            pass

    # ------------------------------------------------------------ 维护（后台）
    def _request_maintenance(self) -> None:
        if self._maintaining:
            return
        try:
            self.ctx.tasks.submit(self._maintenance_task, self.root)
            self._maintaining = True
        except RuntimeError:
            pass                              # 关闸期（stop_all 中）：放弃本次维护

    def _maintenance_task(self, task, root) -> None:
        """后台：历史截断回盘、过期行清理、归档超量清理。不动 inbox。"""
        try:
            removed_old = self.store.prune_history(st_mod.now_ms())
            lines = list(self.store.history_lines)
            info = store_mod.prune_archive(root)
            self.store.flush_history()
            self._maintaining = False
            _bg.ui(lambda: self._maintenance_done(removed_old, info, len(lines)))
        except Exception as e:                # noqa: BLE001
            self._maintaining = False
            _bg.ui(lambda: self._maintenance_failed(repr(e)))

    def _maintenance_done(self, removed_old: int, info: dict, lines: int) -> None:
        if removed_old:
            self.ctx.log.info("claude_panel 历史清理：%d 行过期" % removed_old)
        if info.get("processed_removed") or info.get("failed_removed"):
            self.ctx.log.info("claude_panel 归档清理：%s" % info)
        self._history_len = lines
        self.diagnostics_changed.emit()

    def _maintenance_failed(self, err: str) -> None:
        self._last_error = err[:160]
        self.diagnostics_changed.emit()

    # ------------------------------------------------------------ 用户操作（§18.2）
    def mark_read(self, event_id: str) -> None:
        self.store.set_status(event_id, int(time.time() * 1000), status=st_mod.ES_READ)
        self._dirty = True
        self.events_changed.emit()

    def ignore(self, event_id: str) -> None:
        """忽略：事件标记 ignored，移出有效待处理计数；历史保留；不伪造会话恢复。"""
        rec = self.store.status_of(event_id)
        sid = rec.get("session_id") or ""
        kind = rec.get("notification_type") or ""
        self.store.set_status(event_id, int(time.time() * 1000), status=st_mod.ES_IGNORED)
        sess = self.store.sessions.get(sid)
        if sess and sess.get("event_id") == event_id:
            sess["ignored"] = True
        if sess:
            self._clear_snooze(sess)
        self._dirty = True
        self.events_changed.emit()

    def snooze(self, event_id: str, seconds: float) -> None:
        """稍后提醒：只延迟提醒，不删事件、不改会话状态（§18.2）。"""
        rec = self.store.status_of(event_id)
        until = time.time() * 1000 + max(30.0, float(seconds)) * 1000.0
        self.store.set_status(event_id, int(time.time() * 1000),
                              notify=st_mod.NS_SNOOZED, snooze_until_ms=until)
        sid = rec.get("session_id") or ""
        sess = self.store.sessions.get(sid)
        if sess is not None:
            self._clear_snooze(sess)
            snooze = sess.setdefault("snooze", {})
            snooze[rec.get("notification_type") or ""] = until
        self._dirty = True
        self.events_changed.emit()

    @staticmethod
    def _clear_snooze(sess: dict) -> None:
        snooze = sess.get("snooze")
        if isinstance(snooze, dict):
            snooze.clear()

    def clear_history(self) -> None:
        """清理本地历史（§9）：只清历史与归档，绝不碰 inbox 里的待消费事件。"""
        self.store.history_lines = []
        self.store.event_status = {}
        self.store.flush_history()
        self.store.save()
        for sub in ("processed", "failed"):
            d = self.root / sub
            for p in paths.event_files(d):
                try:
                    p.unlink()
                except OSError:
                    pass
        self._failed_count = 0
        self.events_changed.emit()
        self.diagnostics_changed.emit()

    # ------------------------------------------------------------ 出参
    def waiting_events(self) -> list[dict]:
        """有效待处理事件（unread 且未忽略；忽略/已处理不进计数，§17.4）。"""
        out = []
        for eid, rec in self.store.event_status.items():
            if rec.get("status") == st_mod.ES_UNREAD and not rec.get("dup"):
                out.append(rec)
        return out

    def unread_count(self) -> int:
        n = 0
        for eid, rec in self.store.event_status.items():
            if rec.get("status") == st_mod.ES_UNREAD and not rec.get("dup") \
                    and rec.get("status") != st_mod.ES_IGNORED:
                n += 1
        return n

    def session_waiting(self, sid: str) -> dict | None:
        """该会话当前是否处于等待状态（含 snooze 检查交给展示层）。"""
        sess = self.store.sessions.get(sid)
        if sess and sess.get("state") in st_mod.WAITING_STATES and not sess.get("ignored"):
            return sess
        return None

    def snoozed_until(self, sid: str, kind: str) -> float:
        sess = self.store.sessions.get(sid)
        if not sess:
            return 0.0
        snooze = sess.get("snooze")
        if isinstance(snooze, dict):
            return float(snooze.get(kind) or 0.0)
        return 0.0

    def diagnostics(self) -> dict:
        inbox = paths.event_files(paths.inbox_dir(self.root))
        try:
            failed_n = len(list((self.root / "failed").glob("*.json")))
        except OSError:
            failed_n = self._failed_count
        return {
            "last_scan_ms": self._last_scan_ms,
            "last_consume_ms": self._last_consume_ms,
            "inbox_count": len(inbox),
            "failed_count": failed_n,
            "last_error": self._last_error,
            "consumed_count": self._consumed_count,
        }


class NotifyGate:
    """提醒决策（§7.2 / §18.4）：事件 → "popup" | "quiet"。

    - 权限等待最高优先；idle/elicitation 普通；Stop 只轻提示；
    - 同会话同类型在合并窗内 → quiet（不重复弹）；
    - snooze 未到期 → quiet（不删事件，页面照常更新）；
    - 浮窗开关关闭 → quiet（仍记事件 + 页面未读）。
    """

    def __init__(self, ctx):
        self.ctx = ctx
        self.last_popup_key: tuple | None = None
        self.last_popup_s = 0.0

    def decide(self, svc: ClaudeHookService, ev: dict, now_s: float | None = None) -> str:
        now_s = time.time() if now_s is None else now_s
        try:
            popup_on = bool(self.ctx.config.get("popup_enabled", True))
        except Exception:                     # noqa: BLE001 — 配置坏了按关处理
            popup_on = False
        etype = ev.get("event_type")
        ntype = ev.get("notification_type") or ""
        sid = ev.get("session_id") or ""
        if not popup_on:
            return "quiet"
        if etype == ev_mod.EVENT_NOTIFICATION and ntype in (
                ev_mod.WAITING_PERMISSION, ev_mod.WAITING_INPUT,
                ev_mod.WAITING_ELICITATION):
            if svc.snoozed_until(sid, ntype) > now_s * 1000.0:
                return "quiet"
            key = (sid, ntype)
            if self.last_popup_key == key and now_s - self.last_popup_s < MERGE_WINDOW_S:
                return "quiet"
            self.last_popup_key = key
            self.last_popup_s = now_s
            return "popup"
        return "quiet"                        # Stop / user_input / 未知：只轻提示


class ClaudeSessionService(QtCore.QObject):
    """通道 B：自建 ClaudeProvider 扫描（设计稿 §3.2）。节流 + 代次防串台。"""

    sessions_updated = QtCore.Signal(list)       # list[AgentSession]
    scan_failed = QtCore.Signal(str)
    scan_state_changed = QtCore.Signal(bool)     # True=扫描中

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._provider = ClaudeProvider()
        self._cache: dict = {}
        self._busy = False
        self._gen = 0
        self._last_refresh_ms = 0.0
        self._closed = False

    def refresh(self, force: bool = False) -> bool:
        """发起一轮扫描。已有轮次在飞或节流窗内（非强制）时返回 False。"""
        if self._closed or self._busy:
            return False
        now = time.time()
        if not force and now - self._last_refresh_ms < EVENT_REFRESH_THROTTLE_S:
            return False
        self._last_refresh_ms = now
        self._busy = True
        self._gen += 1
        gen = self._gen
        self.scan_state_changed.emit(True)
        try:
            self.ctx.tasks.submit(self._scan_task, self._provider, self._cache, gen)
        except RuntimeError:
            self._busy = False
            self.scan_state_changed.emit(False)
            return False
        return True

    def _scan_task(self, task, provider, cache, gen) -> None:
        """池线程：probe + scan（scan 绝不抛）。取消靠代次，结果仍回主线程裁决。"""
        result = None
        err = ""
        try:
            result = provider.scan(cache)
        except Exception as e:                # noqa: BLE001 — 理论不达，兜住不让池线程炸
            err = repr(e)
        _bg.ui(lambda: self._deliver(result, err, gen))

    def _deliver(self, result, err: str, gen: int) -> None:
        if self._closed or gen != self._gen:
            return
        self._busy = False
        self.scan_state_changed.emit(False)
        if err:
            self.scan_failed.emit(err)
            return
        sessions = list(result.sessions) if result is not None else []
        if result is not None and not result.ok:
            self.scan_failed.emit(result.error or "读取失败")
        self.sessions_updated.emit(sessions)

    def by_raw_id(self, sessions: list) -> dict:
        out = {}
        for s in sessions or []:
            raw = (s.metadata or {}).get("raw_id")
            if raw:
                out[raw] = s
        return out

    def close(self) -> None:
        self._closed = True
        self._busy = False
        self._cache.clear()
