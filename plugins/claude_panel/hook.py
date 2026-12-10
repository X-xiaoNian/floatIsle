# -*- coding: utf-8 -*-
"""Claude Code Hook 独立落盘脚本（stdlib only，不 import 浮屿任何模块）。

由 Claude Code 直接调起（hook 命令形如
`& "python.exe" "hook.py" stop --data-dir "D:/.../claude_panel"`，见探针实测报告 §1：
hook 命令在本机经 Windows PowerShell 5.1 执行，必须用 `&` 调用形式 + 带引号路径）。

职责只有一个：读 stdin JSON → 最小校验 → 组装内部事件 → 原子落盘 inbox/。
绝不阻断 Claude Code：任何异常都安全退出、退出码恒为 0（探针实测 exit 2 会
阻止结轮）。插件未运行时它照常落盘，事件等插件回来消费。

容量保护（设计稿 §5.4，由写入端自行执行，不依赖插件消费端）：
- inbox 正式事件文件数达到 INBOX_MAX 时丢弃非关键事件（stop / user_input /
  未知通知），关键事件（等待类 notification）另给 RESERVE 配额；
- 只丢「本次不写的」，从不删除已有事件；受限时往 hook.log 记一行计数；
- hook.log 自身限长（超过上限截半保留尾部）。
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid

SCHEMA_VERSION = 1
SOURCE = "claude_code_hook"

MAX_STDIN_BYTES = 65536          # stdin 上限：超限截断（多半已不是合法 JSON）
MAX_MESSAGE_CHARS = 160          # message 摘要长度上限（不含对话全文）
INBOX_MAX = 200                  # inbox 正式事件文件硬上限（非关键事件在此封口）
INBOX_RESERVE = 50               # 关键事件（等待类）的额外预留，同样有硬上限

EVENT_NOTIFICATION = "notification"
EVENT_STOP = "stop"
EVENT_USER_INPUT = "user_input"

TAG_TO_EVENT = {
    "notification": EVENT_NOTIFICATION,
    "stop": EVENT_STOP,
    "user_prompt": EVENT_USER_INPUT,
}

# 等待类通知子类型：即使 inbox 逼近上限也允许写入（预留配额内）
CRITICAL_NOTIFICATION_TYPES = ("permission_prompt", "idle_prompt", "elicitation_dialog")

HOOK_LOG_MAX_BYTES = 65536       # hook.log 限长；超长截半保留尾部


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()) + \
        ".%03d" % (int(time.time() * 1000) % 1000) + time.strftime("%z")


def trim_message(text) -> str | None:
    """消息摘要：压成单行、限长；空值归 None。绝不保存完整对话。"""
    if text is None:
        return None
    flat = " ".join(str(text).split())
    if not flat:
        return None
    return flat[:MAX_MESSAGE_CHARS]


def is_critical(event_type: str, notification_type) -> bool:
    if event_type == EVENT_NOTIFICATION:
        return notification_type in CRITICAL_NOTIFICATION_TYPES
    return False                       # stop / user_input / 未知一律非关键


def _inbox_count(inbox: str) -> int:
    try:
        return sum(1 for name in os.listdir(inbox)
                   if name.endswith(".json") and not name.startswith("."))
    except OSError:
        return 0


def log_line(root: str, text: str) -> None:
    """hook.log 追加一行（限长；写失败静默放弃——日志不能反噬 Claude Code）。"""
    try:
        path = os.path.join(root, "hook.log")
        line = time.strftime("%Y-%m-%dT%H:%M:%S ") + text + "\n"
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        if size > HOOK_LOG_MAX_BYTES:
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    tail = fh.read()[-HOOK_LOG_MAX_BYTES // 2:]
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(tail)
            except OSError:
                pass
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass


def build_event(tag: str, raw: dict, oversized: bool) -> dict:
    """stdin JSON → 内部事件结构（设计稿 §5.1）。字段缺失 / 类型不符安全降级。"""
    event_type = TAG_TO_EVENT.get(tag, tag or "unknown")
    session_id = raw.get("session_id")
    cwd = raw.get("cwd")
    notification_type = None
    message = None
    if event_type == EVENT_NOTIFICATION:
        nt = raw.get("notification_type")
        notification_type = str(nt) if isinstance(nt, str) and nt else None
        message = trim_message(raw.get("message"))
    elif event_type == EVENT_STOP:
        # Stop 的摘要在 last_assistant_message（探针实测报告 §2.1），只留摘要。
        message = trim_message(raw.get("last_assistant_message"))
    elif event_type == EVENT_USER_INPUT:
        message = None                    # 用户输入原文不落盘（隐私：只当信号用）
    if oversized:
        message = None
    stamp = now_iso()
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": uuid.uuid4().hex,
        "session_id": session_id if isinstance(session_id, str) and session_id else None,
        "cwd": cwd if isinstance(cwd, str) and cwd else None,
        "event_type": event_type,
        "notification_type": notification_type,
        "message": message,
        "timestamp": stamp,
        "source": SOURCE,
        "created_at": stamp,
    }


def write_event(root: str, event: dict) -> bool:
    """原子落盘 inbox/<时间戳>-<event8>.json；目录不可用返回 False（不猜别的路径）。"""
    inbox = os.path.join(root, "inbox")
    if not os.path.isdir(inbox):
        return False
    name = "%s-%s.json" % (time.strftime("%Y%m%d-%H%M%S"),
                           event["event_id"][:8])
    tmp = os.path.join(inbox, ".tmp-" + name)
    final = os.path.join(inbox, name)
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False))
            fh.flush()
        os.replace(tmp, final)
        return True
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def main(argv: list[str]) -> int:
    """恒返回 0：hook 的失败只表现为「少一条事件 + hook.log 一行」，绝不反噬。"""
    args = list(argv)
    tag = ""
    data_dir = ""
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("notification", "stop", "user_prompt"):
            tag = a
        elif a == "--data-dir" and i + 1 < len(args):
            data_dir = args[i + 1]
            i += 1
        i += 1
    if not tag or not data_dir or not os.path.isdir(data_dir):
        # 参数缺失 / 目录不可用：按设计稿 §5.6 安全退出，不猜测另一个目录。
        log_line(data_dir or os.devnull, "hook: 参数缺失或数据目录不可用 tag=%r" % tag)
        return 0

    oversized = False
    try:
        raw_bytes = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
    except Exception:                     # noqa: BLE001 — 读不到 stdin 也要安全退出
        raw_bytes = b""
    if len(raw_bytes) > MAX_STDIN_BYTES:
        oversized = True
        raw_bytes = raw_bytes[:MAX_STDIN_BYTES]
    raw: dict = {}
    if raw_bytes:
        try:
            parsed = json.loads(raw_bytes.decode("utf-8", "replace"))
            if isinstance(parsed, dict):
                raw = parsed
        except Exception:                 # noqa: BLE001 — 非法 JSON：记一条日志后放弃
            log_line(data_dir, "hook: stdin 不是合法 JSON（%d 字节）" % len(raw_bytes))
            return 0

    event = build_event(tag, raw, oversized)
    count = _inbox_count(os.path.join(data_dir, "inbox"))
    critical = is_critical(event["event_type"], event["notification_type"])
    if count >= INBOX_MAX + (INBOX_RESERVE if critical else 0):
        log_line(data_dir, "hook: inbox 容量已满（%d），丢弃 %s/%s 事件" % (
            count, event["event_type"], event["notification_type"] or "-"))
        return 0
    if critical and count >= INBOX_MAX:
        log_line(data_dir, "hook: inbox 超基线（%d），使用预留配额写入关键事件"
                 % (count,))
    if not write_event(data_dir, event):
        log_line(data_dir, "hook: 事件落盘失败（目录不可写？）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
