# -*- coding: utf-8 -*-
"""事件解析与规范化（设计稿 §5.1 / §5.2）：inbox 文件 → 内部事件 dict。

纯逻辑、不依赖 Qt。单条异常事件返回 (None, 原因)，由调用方送 failed/，
绝不中断整个 inbox 扫描。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

SCHEMA_VERSION = 1
SOURCE = "claude_code_hook"

EVENT_NOTIFICATION = "notification"
EVENT_STOP = "stop"
EVENT_USER_INPUT = "user_input"
KNOWN_EVENTS = (EVENT_NOTIFICATION, EVENT_STOP, EVENT_USER_INPUT)

# 等待类通知子类型 → 会话等待状态（设计稿 §4.2 的语义表）
WAITING_INPUT = "idle_prompt"
WAITING_PERMISSION = "permission_prompt"
WAITING_ELICITATION = "elicitation_dialog"

MAX_MESSAGE_CHARS = 160
MAX_SESSION_CHARS = 128
MAX_CWD_CHARS = 260
SUPPRESS_WINDOW_S = 3.0        # 同键重复事件的短窗抑制（hook 重试生成不同 UUID 时）


def waiting_kind(notification_type) -> str | None:
    """通知子类型 → 等待语义；未知类型返回 None（降级为普通通知）。"""
    if notification_type == WAITING_INPUT:
        return "waiting_input"
    if notification_type == WAITING_PERMISSION:
        return "waiting_permission"
    if notification_type == WAITING_ELICITATION:
        return "waiting_elicitation"
    return None


def is_critical(event: dict) -> bool:
    return event.get("event_type") == EVENT_NOTIFICATION and \
        waiting_kind(event.get("notification_type")) is not None


def _iso_to_ms(text) -> int:
    s = str(text or "").strip()
    if not s:
        return 0
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        from datetime import datetime
        moment = datetime.fromisoformat(s)
    except ValueError:
        return 0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    try:
        return int(moment.timestamp() * 1000)
    except (OverflowError, OSError, ValueError):
        return 0


def _clip(text, limit: int) -> str | None:
    if not isinstance(text, str):
        return None
    flat = " ".join(text.split())
    return flat[:limit] if flat else None


def parse_event_file(path: Path) -> tuple[dict | None, str]:
    """读一个 inbox 文件 → (事件, "")；失败 → (None, 原因摘要)。"""
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return None, "读取失败 %r" % e
    try:
        node = json.loads(raw)
    except ValueError as e:
        return None, "JSON 解析失败 %r" % e
    return normalize_event(node)


def normalize_event(node) -> tuple[dict | None, str]:
    """校验 / 规范化：字段缺失降级补默认，类型不符降级；event_id 缺失判死。"""
    if not isinstance(node, dict):
        return None, "事件根不是对象"
    event_id = node.get("event_id")
    if not isinstance(event_id, str) or not event_id.strip():
        return None, "缺少 event_id"
    event_type = node.get("event_type")
    if not isinstance(event_type, str) or not event_type.strip():
        return None, "缺少 event_type"
    ev = {
        "schema_version": node.get("schema_version")
        if isinstance(node.get("schema_version"), int) else SCHEMA_VERSION,
        "event_id": event_id.strip()[:64],
        "session_id": _clip(node.get("session_id"), MAX_SESSION_CHARS),
        "cwd": _clip(node.get("cwd"), MAX_CWD_CHARS),
        "event_type": event_type.strip()[:32],
        "notification_type": _clip(node.get("notification_type"), 64),
        "message": _clip(node.get("message"), MAX_MESSAGE_CHARS),
        "timestamp": node.get("timestamp"),
        "source": _clip(node.get("source"), 32) or SOURCE,
        "created_at": node.get("created_at"),
    }
    ev["ts_ms"] = _iso_to_ms(ev["timestamp"]) or int(time.time() * 1000)
    if ev["event_type"] == EVENT_NOTIFICATION and ev["notification_type"] is None:
        # 未知 / 缺失的通知类型：保留事件、类型记空，由状态机降级为普通通知
        ev["notification_type"] = "unknown"
    return ev, ""


def dedupe_key(ev: dict) -> tuple:
    """短窗重复抑制的键：同会话 + 同类型 + 同摘要（hook 重试换 UUID 也压得住）。"""
    msg = ev.get("message") or ""
    return (ev.get("session_id") or "", ev.get("event_type"),
            ev.get("notification_type") or "", hash(msg))


def secondary_key(ev: dict) -> tuple:
    """缺 session_id 时的次级关联键：规范化 cwd + 事件类型（设计稿 §19）。"""
    cwd = (ev.get("cwd") or "").replace("\\", "/").rstrip("/").lower()
    return (cwd, ev.get("event_type"))


# ---------------------------------------------------------------- 路径过滤
def norm_path(p) -> str:
    """路径规范化：统一分隔符、去尾分隔符、小写（Windows 大小写不敏感）。"""
    return str(p or "").replace("\\", "/").rstrip("/").lower()


def is_ignored(cwd, ignore_list) -> bool:
    """ignore_cwds 匹配（设计稿 §9）：相等或为其子目录才算忽略。

    目录比较处理分隔符 / 大小写 / 子目录关系；空 cwd 不算忽略。
    """
    nc = norm_path(cwd)
    if not nc:
        return False
    for item in ignore_list or ():
        ni = norm_path(item)
        if not ni:
            continue
        if nc == ni or nc.startswith(ni + "/"):
            return True
    return False
