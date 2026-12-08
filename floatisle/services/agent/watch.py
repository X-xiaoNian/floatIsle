# -*- coding: utf-8 -*-
"""Agent 守望：把 `AgentService` 的拉取式扫描变成主动的事件流。

对外暴露 `diff_rounds()`（纯函数：上一轮按 id 索引的会话 vs 这一轮列表 → 事件列表）、
`running_count()`（收起态脉搏数字的原始口径）与 `AgentWatch`（QTimer 驱动
`AgentService.refresh`，事件经 `event` 信号发出，计数经 `counted` 信号发出）。

设计依据：`docs/agent-watch/README.md`。要点：

- 首轮是基线，只记录不发事件（否则启动时把历史会话全弹一遍）；
- 新出现的会话不提醒（打开旧会话文件也会触发，噪音大）；
- 事件判定只基于 Provider 已解析出的状态与时间戳，这里不再读任何文件；
  turn_done / 在跑口径是各 Provider 的 `events()` / `is_running()` hook（G3.2），
  编排层不按 provider_id 分支；
- Claude 永不产出 `active`（架构文档修正意见 #1），它的「在跑」只能用
  「最近有更新且最后一行是 user」做脉搏近似——只改数字指示器，不给会话标状态；
- `turn_done` 要求状态**转入** completed / idle：completed 停留期间文件再被补写
  （cost-state、ai-title 之类）不该把同一轮说完结报两次。

主线程模型：QTimer 在主线程，`AgentService.refresh()` 内部走 `run_bg`，回调回主线程，
这里不碰锁与线程。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from pathlib import Path

from PySide6 import QtCore

from ...core.config import cfg
from .model import STATUS_ERROR, AgentSession, fmt_tokens
from .providers import PROVIDERS
from .service import AgentService, RoundResult

WATCH_ENABLED_DEFAULT = True
INTERVAL_DEFAULT_S = 60.0
INTERVAL_MIN_S = 30.0
RUNNING_WINDOW_DEFAULT_S = 120.0

# 匿名化密钥落 data/（不进仓库）：重启复用同一把，同一会话的哈希才跨启动稳定
_KEY_PATH = Path(__file__).resolve().parents[3] / "data" / "agent_anon.key"


def _load_key() -> bytes:
    """本机匿名化密钥（HMAC 的 key）：首次自动生成 32 字节随机数落盘，之后
    一直复用。读写失败退内存随机密钥——只影响当次进程的跨重启一致性，
    不影响匿名强度（G4 复审 2026-12-08：带本机密钥的 HMAC）。"""
    try:
        if _KEY_PATH.exists():
            key = _KEY_PATH.read_bytes().strip()
            if key:
                return key
        key = secrets.token_hex(32).encode("ascii")
        _KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
        _KEY_PATH.write_bytes(key)
        return key
    except Exception:                    # noqa: BLE001 — 匿名化不能拖垮守望
        return secrets.token_hex(32).encode("ascii")


_KEY = _load_key()


def _anon(sid: str) -> str:
    """会话 id → HMAC-SHA256 前 16 位十六进制（64-bit 摘要空间）：带本机
    密钥，知道会话 id 也无法离线撞出对应关系；内核与情绪系统接触不到会话
    内容，但能区分「同一会话又完成一轮」和「换了会话」（G4 R4 匿名化）。"""
    return hmac.new(_KEY, str(sid).encode("utf-8", "replace"),
                    hashlib.sha256).hexdigest()[:16]


def _payload(s: AgentSession) -> dict:
    """气泡要的一小把字段。token 只报 native 源（estimated 是累加近似，不上气泡）；
    session 是匿名哈希，不是原始 id（G4 拍板：必要时匿名化）。"""
    tokens = None
    usage = s.usage
    if usage is not None and usage.source == "native" and usage.total_tokens is not None:
        tokens = fmt_tokens(usage.total_tokens)
    return {"title": s.title or "会话", "provider": s.provider_id, "tokens": tokens,
            "session": _anon(s.id)}


def diff_rounds(prev: dict[str, AgentSession], cur: list[AgentSession],
                providers=PROVIDERS) -> list[tuple[str, dict]]:
    """对比上一轮与这一轮，返回 [(kind, payload), ...]。

    turn_done 的判定语义在各自 Provider 的 `events()` hook 里（G3.2：Claude 靠
    「转入 completed、updated_at 前进」，DSH 靠「active→idle、updated_at 前进」，
    Cursor 首版不发事件）——这里只做编排，不再按 provider_id 分支。两条守望
    约定保持不变：新出现的会话（prev 里没有）不发事件；状态进入 error 只在
    变坏的那一轮发一次（通用逻辑，留在编排层）。
    """
    events: list[tuple[str, dict]] = []
    by_id = {p.id: p for p in providers}
    for s in cur:
        p = by_id.get(s.provider_id)
        if p is None:
            continue                            # 未知 Provider：保守，不发事件
        before = prev.get(s.id)
        if before is None:
            continue                            # 新会话不发事件（打开旧文件也算新）
        for kind in p.events(before, s):
            events.append((kind, _payload(s)))
        if s.status == STATUS_ERROR and before.status != STATUS_ERROR:
            events.append(("error", {"title": s.title or "会话",
                                     "provider": s.provider_id, "tokens": None}))
    return events


def running_count(sessions, window_s: float, now_ms: int | None = None) -> int:
    """收起态脉搏数字的「运行中」原始计数（显示层自行做 IDE 前台 / 收起态门控）。

    口径在各自 Provider 的 `is_running()` hook 里：DSH 用严格的 `active`；
    Claude 用「最近 window_s 内有更新且最后一行是 user」近似。未知 Provider
    一律不计入。
    """
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    by_id = {p.id: p for p in PROVIDERS}
    n = 0
    for s in sessions:
        p = by_id.get(s.provider_id)
        if p is not None and p.is_running(s, now_ms, window_s):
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
