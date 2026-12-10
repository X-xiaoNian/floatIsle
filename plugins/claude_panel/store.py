# -*- coding: utf-8 -*-
"""持久化层：state.json 快照 + events.jsonl 追加历史 + 归档清理。

- state.json：会话当前状态 + 每事件处理状态 + 去重键短窗表。原子写（.tmp +
  os.replace）；损坏时原文另存 broken-<ts>.json 后按空继续（对齐主配置抢救策略）；
- events.jsonl：只追加，上限 MAX_HISTORY 行，超限由维护任务截到 KEEP_HISTORY 行；
  存的是事件原文 + 到达时刻，供恢复与诊断，不长期积累完整 message；
- processed/failed 归档：超量时删最旧的（只动归档，绝不碰 inbox）。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import paths

MAX_HISTORY = 600          # events.jsonl 行数上限，超过触发截断
KEEP_HISTORY = 400         # 截断后保留的行数
PROCESSED_MAX = 200        # processed/ 归档文件上限
FAILED_MAX = 100           # failed/ 归档文件上限
RECENT_KEYS_MAX = 240      # 去重键表容量（LRU 淘汰最旧）
HISTORY_TTL_S = 7 * 24 * 3600   # 历史保留期限：清理任务删 7 天前的行


class PanelStore:
    """状态仓。所有读写都在主线程（事件量级小），维护任务除外。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.sessions: dict[str, dict] = {}       # session_id → 状态记录
        self.event_status: dict[str, dict] = {}   # event_id → 处理状态记录
        self.recent_keys: dict[tuple, float] = {} # 去重键 → 上次到达时刻（秒）
        self.history_lines: list[dict] = []       # 恢复用：最近一段历史
        self._loaded = False

    # ------------------------------------------------------------ 加载
    def load(self) -> None:
        """启动恢复：state.json + events.jsonl 尾部。损坏安全降级。"""
        if self._loaded:
            return
        self._loaded = True
        sp = paths.state_path(self.root)
        try:
            raw = sp.read_text(encoding="utf-8")
        except FileNotFoundError:
            raw = ""
        except OSError:
            raw = ""
        if raw:
            try:
                node = json.loads(raw)
            except ValueError:
                self._rescue(sp, raw)
                node = None
            if isinstance(node, dict):
                sess = node.get("sessions")
                if isinstance(sess, dict):
                    self.sessions = {k: v for k, v in sess.items() if isinstance(v, dict)}
                est = node.get("event_status")
                if isinstance(est, dict):
                    self.event_status = {k: v for k, v in est.items()
                                         if isinstance(k, str) and isinstance(v, dict)}
                rk = node.get("recent_keys")
                if isinstance(rk, list):
                    for item in rk:
                        if (isinstance(item, list) and len(item) == 2
                                and isinstance(item[1], (int, float))):
                            try:
                                key = tuple(item[0]) if isinstance(item[0], list) else None
                            except Exception:  # noqa: BLE001
                                key = None
                            if key is not None:
                                self.recent_keys[key] = float(item[1])
        self._load_history()
        # 过期事件状态随手清（恢复时裁剪，不让 event_status 无界增长）
        cutoff = (time.time() - HISTORY_TTL_S) * 1000
        stale = [eid for eid, rec in self.event_status.items()
                 if int(rec.get("arrived_ms") or 0) < cutoff]
        for eid in stale:
            self.event_status.pop(eid, None)

    def _rescue(self, path: Path, text: str) -> None:
        try:
            broken = path.with_name("state.broken-%s.json" % time.strftime("%Y%m%d-%H%M%S"))
            broken.write_text(text, encoding="utf-8")
        except OSError:
            pass                        # 抢救失败也只能按空继续

    def _load_history(self) -> None:
        ep = paths.events_path(self.root)
        try:
            lines = ep.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        out = []
        for line in lines[-KEEP_HISTORY:]:
            try:
                node = json.loads(line)
                if isinstance(node, dict):
                    out.append(node)
            except ValueError:
                continue
        self.history_lines = out

    # ------------------------------------------------------------ 保存
    def save(self) -> bool:
        """原子写 state.json；写失败返回 False（内存态保留，下轮再试）。"""
        node = {
            "sessions": self.sessions,
            "event_status": self.event_status,
            "recent_keys": [[list(k), v] for k, v in list(self.recent_keys.items())[-RECENT_KEYS_MAX:]],
        }
        try:
            paths.atomic_write_json(paths.state_path(self.root), node)
            return True
        except OSError:
            return False

    def append_history(self, ev: dict, arrived_ms: int) -> None:
        """事件历史追加一行（事件原文摘要 + 到达时刻）。"""
        row = {
            "event_id": ev.get("event_id"), "session_id": ev.get("session_id"),
            "cwd": ev.get("cwd"), "event_type": ev.get("event_type"),
            "notification_type": ev.get("notification_type"),
            "message": ev.get("message"), "ts_ms": ev.get("ts_ms"),
            "arrived_ms": arrived_ms, "source": ev.get("source"),
        }
        self.history_lines.append(row)
        if len(self.history_lines) > MAX_HISTORY:
            self.history_lines = self.history_lines[-KEEP_HISTORY:]

    def flush_history(self) -> None:
        """history_lines 重写回盘（截断 / 清理后调用；维护任务里跑）。"""
        try:
            ep = paths.events_path(self.root)
            tmp = ep.with_name(".tmp-events.jsonl")
            with open(tmp, "w", encoding="utf-8") as fh:
                for row in self.history_lines:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            os.replace(tmp, ep)
        except OSError:
            pass

    # ------------------------------------------------------------ 去重
    def seen_recently(self, key: tuple, now_s: float, window_s: float) -> bool:
        last = self.recent_keys.get(key)
        return last is not None and (now_s - last) <= window_s

    def mark_seen(self, key: tuple, now_s: float) -> None:
        self.recent_keys[key] = now_s
        if len(self.recent_keys) > RECENT_KEYS_MAX:
            for k in sorted(self.recent_keys, key=lambda k: self.recent_keys[k])[:-RECENT_KEYS_MAX]:
                self.recent_keys.pop(k, None)

    # ------------------------------------------------------------ 事件处理状态
    def status_of(self, event_id: str) -> dict:
        return self.event_status.get(event_id) or {
            "status": "unread", "notify": "not_notified",
            "notified_ms": 0, "snooze_until_ms": 0, "arrived_ms": 0}

    def set_status(self, event_id: str, arrived_ms: int, **fields) -> None:
        rec = self.status_of(event_id)
        rec["arrived_ms"] = rec.get("arrived_ms") or arrived_ms
        rec.update(fields)
        self.event_status[event_id] = rec
        if len(self.event_status) > RECENT_KEYS_MAX * 4:
            for eid in sorted(self.event_status,
                              key=lambda e: int(self.event_status[e].get("arrived_ms") or 0)
                              )[:RECENT_KEYS_MAX]:
                self.event_status.pop(eid, None)

    # ------------------------------------------------------------ 维护
    def prune_history(self, now_ms: int) -> int:
        """删 HISTORY_TTL 之前的旧行；返回删掉的条数（维护任务里调）。"""
        cutoff = now_ms - HISTORY_TTL_S * 1000
        keep = [r for r in self.history_lines if int(r.get("arrived_ms") or 0) >= cutoff]
        removed = len(self.history_lines) - len(keep)
        self.history_lines = keep
        return removed


def prune_archive(root: Path) -> dict:
    """归档清理：processed / failed 超量删最旧；只动归档，绝不碰 inbox。"""
    out = {"processed_removed": 0, "failed_removed": 0}
    for name, cap in (("processed", PROCESSED_MAX), ("failed", FAILED_MAX)):
        d = Path(root) / name
        try:
            files = sorted(p for p in d.iterdir() if p.name.endswith(".json"))
        except OSError:
            continue
        extra = len(files) - cap
        if extra <= 0:
            continue
        for p in files[:extra]:
            try:
                p.unlink()
                out[name + "_removed"] += 1
            except OSError:
                continue
    return out
