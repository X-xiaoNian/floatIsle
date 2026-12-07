# -*- coding: utf-8 -*-
"""Agent 守望：把 `AgentService` 的拉取式扫描变成主动的事件流。

对外暴露 `diff_rounds()`（纯函数：上一轮按 id 索引的会话 vs 这一轮列表 → 事件列表）、
`running_count()`（收起态脉搏数字的原始口径）与 `AgentWatch`（QTimer 驱动
`AgentService.refresh`，事件经 `event` 信号发出，计数经 `counted` 信号发出）。

设计依据：`docs/agent-watch/README.md`。要点：

- 首轮是基线，只记录不发事件（否则启动时把历史会话全弹一遍）；
- 新出现的会话不提醒（打开旧会话文件也会触发，噪音大）；
- 事件判定只基于 Provider 已解析出的状态与时间戳，这里不再读任何文件；
- Claude 永不产出 `active`（架构文档修正意见 #1），它的「在跑」只能用
  「最近有更新且最后一行是 user」做脉搏近似——只改数字指示器，不给会话标状态；
- `turn_done` 要求状态**转入** completed / idle：completed 停留期间文件再被补写
  （cost-state、ai-title 之类）不该把同一轮说完结报两次。

主线程模型：QTimer 在主线程，`AgentService.refresh()` 内部走 `run_bg`，回调回主线程，
这里不碰锁与线程。
"""
from __future__ import annotations

import time

from PySide6 import QtCore

from ...core.config import cfg
from .model import (STATUS_ACTIVE, STATUS_COMPLETED, STATUS_ERROR, STATUS_IDLE,
                    AgentSession, fmt_tokens)
from .service import AgentService, RoundResult

WATCH_ENABLED_DEFAULT = True
INTERVAL_DEFAULT_S = 60.0
INTERVAL_MIN_S = 30.0
RUNNING_WINDOW_DEFAULT_S = 120.0


def _payload(s: AgentSession) -> dict:
    """气泡要的一小把字段。token 只报 native 源（estimated 是累加近似，不上气泡）。"""
    tokens = None
    usage = s.usage
    if usage is not None and usage.source == "native" and usage.total_tokens is not None:
        tokens = fmt_tokens(usage.total_tokens)
    return {"title": s.title or "会话", "provider": s.provider_id, "tokens": tokens}


def diff_rounds(prev: dict[str, AgentSession],
                cur: list[AgentSession]) -> list[tuple[str, dict]]:
    """对比上一轮与这一轮，返回 [(kind, payload), ...]。

    - Claude：`updated_at` 前进且状态**转入** completed（最后一行 assistant + end_turn）
      → `turn_done`；
    - DSH：active → idle 且 `updated_at` 前进 → `turn_done`（DSH 不产出 completed，
      active→idle 就是它说完了一轮）；
    - 状态进入 error → `error`（只在变坏的那一轮发一次）；
    - prev 里没有的 id 是新会话：不发事件。
    """
    events: list[tuple[str, dict]] = []
    for s in cur:
        p = prev.get(s.id)
        if p is None:
            continue
        advanced = s.updated_at > p.updated_at
        if advanced and s.provider_id == "claude" \
                and s.status == STATUS_COMPLETED and p.status != STATUS_COMPLETED:
            events.append(("turn_done", _payload(s)))
        elif advanced and s.provider_id == "dsh" \
                and p.status == STATUS_ACTIVE and s.status == STATUS_IDLE:
            events.append(("turn_done", _payload(s)))
        if s.status == STATUS_ERROR and p.status != STATUS_ERROR:
            events.append(("error", {"title": s.title or "会话",
                                     "provider": s.provider_id, "tokens": None}))
    return events


def running_count(sessions, window_s: float, now_ms: int | None = None) -> int:
    """收起态脉搏数字的「运行中」原始计数（显示层自行做 IDE 前台 / 收起态门控）。

    DSH 用严格的 `active`；Claude 用「最近 window_s 内有更新且最后一行是 user」近似
    ——最后一行是 assistant 说明已经说完了，哪怕就在刚才也不算在跑。
    """
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    n = 0
    for s in sessions:
        if s.provider_id == "dsh":
            if s.status == STATUS_ACTIVE:
                n += 1
        elif s.provider_id == "claude":
            if s.metadata.get("last_kind") != "user":
                continue
            if s.updated_at and now_ms - s.updated_at <= window_s * 1000.0:
                n += 1
    return n


class AgentWatch(QtCore.QObject):
    """守望外壳：定时拉一轮 → diff → 发事件。

    与 Agent 页各持一个 `AgentService` 实例互不影响（页面侧「无 QTimer、仅 on_show
    触发」是架构文档定的，不合并）。
    """

    event = QtCore.Signal(str, dict)     # ("turn_done" | "error", payload)
    counted = QtCore.Signal(int)         # 运行中原始计数（不做前台门控）

    def __init__(self, parent=None, service: AgentService | None = None):
        super().__init__(parent)
        self._service = service if service is not None else AgentService()
        self._prev: dict[str, AgentSession] = {}
        self._prev_ok: dict[str, bool] = {}
        self._baselined = False
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self.poll)
        self.reload()

    # -------------------------------------------------- 生命周期
    def enabled(self) -> bool:
        return bool(cfg.get("agent.watch_enabled", WATCH_ENABLED_DEFAULT))

    def reload(self):
        """设置改完 / 重新加载配置后调：按开关与间隔重排定时器。"""
        if not self.enabled():
            self.stop()
            return
        try:
            interval = float(cfg.get("agent.watch_interval_s"))
        except (TypeError, ValueError):
            interval = INTERVAL_DEFAULT_S
        if interval <= 0:
            interval = INTERVAL_DEFAULT_S
        interval = max(INTERVAL_MIN_S, interval)
        self._timer.setInterval(int(interval * 1000))
        if not self._timer.isActive():
            self._timer.start()

    def stop(self):
        self._timer.stop()

    def close(self):
        """shutdown 用：停表 + 关内部服务（都幂等）。"""
        self.stop()
        self._service.close()

    # -------------------------------------------------- 一轮
    def poll(self):
        if not self.enabled():
            self.stop()
            return
        self._service.refresh(self.consume_round)

    def consume_round(self, result: RoundResult):
        """一轮结果 → 事件。测试直接调它，不经定时器与线程。"""
        sessions = result.sessions()
        for r in result.results:
            was = self._prev_ok.get(r.provider_id)
            if self._baselined and was is not False and not r.ok:
                # Provider 整轮失败（目录枚举不出去之类）：只在变坏时提醒一次
                self.event.emit("error", {"title": r.provider_id, "provider": r.provider_id,
                                          "tokens": None, "detail": r.error or "读取失败"})
            self._prev_ok[r.provider_id] = r.ok
        if self._baselined:
            for kind, payload in diff_rounds(self._prev, sessions):
                self.event.emit(kind, payload)
        else:
            self._baselined = True          # 首轮只建基线
        self._prev = {s.id: s for s in sessions}
        self.counted.emit(self.last_count)

    # -------------------------------------------------- 出参
    @property
    def last_count(self) -> int:
        """最近一轮的「运行中」计数；还没扫过时为 0。"""
        try:
            window = float(cfg.get("agent.watch_running_window_s"))
        except (TypeError, ValueError):
            window = RUNNING_WINDOW_DEFAULT_S
        if window <= 0:
            window = RUNNING_WINDOW_DEFAULT_S
        return running_count(self._prev.values(), window)
