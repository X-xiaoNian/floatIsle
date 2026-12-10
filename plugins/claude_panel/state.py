# -*- coding: utf-8 -*-
"""会话状态机（设计稿 §5.5 / §19）：事件流 → 每会话的当前状态。

三类数据严格分离（§19）：
1. 原始事件历史 → store.py 的 events.jsonl（不可被状态覆盖）；
2. 会话当前状态 → 本模块产出的 per-session 记录（可被新事件迁移）；
3. 用户处理状态 → 每事件的 unread/read/ignored/handled + 提醒状态。

状态迁移规则全部来自探针实测（docs/插件/ClaudeCode控制面板-探针实测.md §2.2）：
- UserPromptSubmit 是实测可靠的「新一轮输入」信号 → 清除该会话全部等待状态；
- Stop 只记「本轮结束」，不清除任何等待状态（权限请求不因 Stop 消失）；
- idle_prompt / permission_prompt / elicitation_dialog 建立对应等待状态
  （hook_confirmed）；未知通知类型降级为普通通知，不建等待；
- transcript 扫描只给 active_recently（transcript_inferred），不覆盖 hook 状态。
"""
from __future__ import annotations

import time

from . import events as ev_mod

ST_UNKNOWN = "unknown"
ST_ACTIVE_RECENTLY = "active_recently"
ST_WAITING_INPUT = "waiting_input"
ST_WAITING_PERMISSION = "waiting_permission"
ST_WAITING_ELICITATION = "waiting_elicitation"
ST_RESPONSE_ENDED = "response_ended"

ES_UNREAD = "unread"
ES_READ = "read"
ES_IGNORED = "ignored"
ES_HANDLED = "handled"

NS_NOT_NOTIFIED = "not_notified"
NS_NOTIFIED = "notified"
NS_SNOOZED = "snoozed"

SRC_HOOK = "hook_confirmed"
SRC_TRANSCRIPT = "transcript_inferred"
SRC_UNKNOWN = "unknown"

#: 等待状态超过这个时长后，UI 把措辞降为「最近一次等待」而非实时等待
WAIT_STALE_S = 1800.0

WAITING_STATES = (ST_WAITING_INPUT, ST_WAITING_PERMISSION, ST_WAITING_ELICITATION)

_WAIT_OF_KIND = {
    "waiting_input": ST_WAITING_INPUT,
    "waiting_permission": ST_WAITING_PERMISSION,
    "waiting_elicitation": ST_WAITING_ELICITATION,
}


def new_session_state(sid: str, now_ms: int) -> dict:
    return {"session_id": sid, "state": ST_UNKNOWN, "source": SRC_UNKNOWN,
            "since_ms": now_ms, "event_id": None, "last_stop_ms": 0,
            "last_user_input_ms": 0, "last_activity_ms": 0}


def apply_event(state: dict | None, ev: dict, now_ms: int) -> tuple[dict, list[str]]:
    """把一条 hook 事件落到会话状态上。返回 (新状态, 发生了什么)。

    `state` 为 None 表示首次见到该会话。事件先于会话（session_id 为空）不进这里。
    """
    sid = ev.get("session_id") or ""
    st = dict(state) if state else new_session_state(sid, now_ms)
    notes: list[str] = []
    etype = ev.get("event_type")
    ts = ev.get("ts_ms") or now_ms

    if etype == ev_mod.EVENT_USER_INPUT:
        st["last_user_input_ms"] = ts
        st["last_activity_ms"] = ts
        if st["state"] in WAITING_STATES:
            notes.append("user_input_cleared_wait")
        st["state"] = ST_UNKNOWN
        st["source"] = SRC_HOOK
        st["since_ms"] = now_ms
        st["event_id"] = None
        return st, notes

    if etype == ev_mod.EVENT_STOP:
        st["last_stop_ms"] = ts
        st["last_activity_ms"] = ts
        if st["state"] in WAITING_STATES:
            # 关键约束：Stop 不清除等待状态（权限请求不因一轮说完而消失）
            notes.append("stop_kept_waiting")
            return st, notes
        st["state"] = ST_RESPONSE_ENDED
        st["source"] = SRC_HOOK
        st["since_ms"] = now_ms
        st["event_id"] = ev.get("event_id")
        notes.append("response_ended")
        return st, notes

    if etype == ev_mod.EVENT_NOTIFICATION:
        kind = ev_mod.waiting_kind(ev.get("notification_type"))
        if kind is None:
            # 未知类型：降级为普通通知，不建等待、不改状态
            notes.append("unknown_notification")
            return st, notes
        st["state"] = _WAIT_OF_KIND[kind]
        st["source"] = SRC_HOOK
        st["since_ms"] = now_ms
        st["event_id"] = ev.get("event_id")
        notes.append(kind)
        return st, notes

    notes.append("ignored_event_type")
    return st, notes


def apply_scan_activity(state: dict | None, updated_at_ms: int,
                        now_ms: int, window_s: float) -> tuple[dict, bool]:
    """transcript 扫描结果落到状态上（近似线索，绝不超过 hook 状态）。

    只有当前状态是 unknown / response_ended 且会话在窗口内确有更新时，
    才置 active_recently（transcript_inferred）。返回 (新状态, 是否变化)。
    """
    st = dict(state) if state else new_session_state("", now_ms)
    if st["state"] in WAITING_STATES:
        return st, False                    # hook 等待状态不被扫描覆盖
    fresh = bool(updated_at_ms) and now_ms - updated_at_ms <= window_s * 1000.0
    if st["state"] == ST_ACTIVE_RECENTLY and not fresh:
        st["state"] = ST_UNKNOWN
        st["source"] = SRC_UNKNOWN
        st["since_ms"] = now_ms
        return st, True
    if fresh and st["state"] in (ST_UNKNOWN, ST_RESPONSE_ENDED):
        st["state"] = ST_ACTIVE_RECENTLY
        st["source"] = SRC_TRANSCRIPT
        st["since_ms"] = now_ms
        st["last_activity_ms"] = max(int(st.get("last_activity_ms") or 0), updated_at_ms)
        return st, True
    return st, False


def is_wait_stale(state: dict, now_ms: int) -> bool:
    """等待状态是否已老到只能称「最近一次等待」（§5.5：缺证据不实时声称）。"""
    since = float(state.get("since_ms") or 0)
    if not since:
        return True
    return (now_ms - since) / 1000.0 > WAIT_STALE_S


def now_ms() -> int:
    return int(time.time() * 1000)
