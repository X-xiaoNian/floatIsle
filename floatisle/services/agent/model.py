# -*- coding: utf-8 -*-
"""Agent 会话的公共数据结构。

对外暴露 `AgentSession` / `AgentUsage` 两个 dataclass、五种状态常量与标签表、
以及两个纯函数 `fmt_tokens()` / `total_of()`。

这个模块**不含任何 IO**：Provider 负责把磁盘上的记录读成这里的结构，页面负责
把它们画出来。任何一处 new 出 `AgentSession` 的地方都必须先算好时间戳（int 毫秒），
不要在这里做时区换算。
"""
from __future__ import annotations

from dataclasses import dataclass, field

STATUS_ACTIVE = "active"
STATUS_IDLE = "idle"
STATUS_COMPLETED = "completed"
STATUS_ERROR = "error"
STATUS_UNKNOWN = "unknown"

STATUSES = (STATUS_ACTIVE, STATUS_IDLE, STATUS_COMPLETED, STATUS_ERROR, STATUS_UNKNOWN)

STATUS_LABELS = {
    STATUS_ACTIVE: "运行中",
    STATUS_IDLE: "空闲",
    STATUS_COMPLETED: "已完成",
    STATUS_ERROR: "异常",
    STATUS_UNKNOWN: "未知",
}

# 回退表：manifest（providers.py 的 BaseProvider.manifest，经
# service.provider_meta 转发）才是权威来源；这里只为假 Service / 直调显示兜底，
# 未知 id 原样回落，不抛。
_PROVIDER_LABELS = {
    "claude": "Claude",
    "dsh": "DSH",
    "cursor": "Cursor",
}

_PROVIDER_NAMES = {
    "claude": "Claude Code",
    "dsh": "DeepSeek Harness",
    "cursor": "Cursor",
}


@dataclass
class AgentUsage:
    """一次会话的 token 用量。

    六项里前四项是原始计数，`total_tokens` 是它们之和（`total_of()` 算），
    `source` 说明这份数字从哪来：

    - `native`：Provider 自己记录的权威聚合（DSH 的 `tokenUsage.totals`、
      Claude 的 `cost-state.modelUsage`）
    - `estimated`：从逐条消息累加出来的近似值（Claude 没有 `cost-state` 时的兜底）
    - `unknown`：一个字段都没拿到

    缺失一律是 `None`，**绝不补 0**：0 是「确实是零」，None 是「不知道」，
    页面上分别显示 "0" 和 "—"。
    """

    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    total_tokens: int | None = None
    source: str = "unknown"


@dataclass
class AgentSession:
    """列表里的一行。

    `id` 带 Provider 前缀（`claude:<uuid>` / `dsh:<session-id>`），跨 Provider 唯一。
    `metadata` 只放内部诊断信息（原始 id、文件大小、源路径），**不上屏**，
    也不许放凭据、消息正文或 cwd 之外的路径。
    """

    id: str
    provider_id: str
    title: str = ""
    project_path: str = ""
    working_directory: str = ""
    model: str = ""
    status: str = STATUS_UNKNOWN
    started_at: int = 0
    updated_at: int = 0
    message_count: int | None = None
    usage: AgentUsage | None = None
    on_disk: bool = True
    metadata: dict = field(default_factory=dict)


def provider_label(provider_id: str) -> str:
    """Provider 的短名，给列表徽标用。未知的回落原样，不抛。"""
    return _PROVIDER_LABELS.get(str(provider_id or ""), str(provider_id or ""))


def provider_full_name(provider_id: str) -> str:
    """Provider 的全名，给筛选胶囊与详情面板用。未知的回落原样，不抛。"""
    return _PROVIDER_NAMES.get(str(provider_id or ""), str(provider_id or ""))


def fmt_tokens(n: int | None) -> str:
    """token 数转人读的短串。

    None 是「不知道」，显示破折号；0 是「确实是零」，必须显示 "0"。
    判空用 `is None` 不用真假值 —— 旧实现的 `if not n` 会把 0 显示成破折号，
    看起来像数据没读出来。
    """
    if n is None:
        return "—"
    try:
        v = int(n)
    except (TypeError, ValueError):
        return "—"
    if v < 10_000:
        return str(v)
    if v < 1_000_000:
        return f"{v / 1000:.1f}K"
    return f"{v / 1_000_000:.1f}M"


def total_of(*parts: int | None) -> int | None:
    """几项都齐全才算总和，任一项缺失就返回 None。

    跨 Provider 的用量不可相加（DSH 的 input 不含缓存、Claude 的含），所以这里
    只用来算**单个会话内部**的四项之和，别拿它拼跨来源的合计。
    """
    if any(p is None for p in parts):
        return None
    total = 0
    for p in parts:
        try:
            total += int(p)
        except (TypeError, ValueError):
            return None
    return total
