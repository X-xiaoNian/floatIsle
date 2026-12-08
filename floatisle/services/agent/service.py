# -*- coding: utf-8 -*-
"""Agent 会话汇总服务：把多个 Provider 的扫描结果合成一轮可渲染的数据。

对外暴露 `AgentService` 与 `RoundResult`。

并发模型（架构文档 §7）：主线程**只**读写几个纯内存字段、投递后台任务、渲染。
所有 `stat` / `scandir` / `open` / `json.load`（包括 `probe()` 里的 `os.path.isdir`）
都发生在 `run_bg` 的工作线程里。

一轮刷新分两阶段：

1. `_discover()`（后台）逐个 `probe()`，返回装了的 Provider 列表；
2. `_on_discovered()`（主线程）按这个列表扇出 `_scan_one()`，回来的结果进
   `RoundResult`，最后一个到齐时把整轮交给 `on_done`。

用「代次 + 两个计数」而不是取消任务：`Future.cancel()` 对已经在跑的任务无效，
代次是零成本的逻辑取消。`_busy` 管整轮在飞（含探测段），`_pending` 管本轮还剩几个。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from ...core import crash
from ...core.bg import run_bg
from ...core.config import cfg
from .model import STATUS_ACTIVE, STATUS_UNKNOWN, AgentSession
from .providers import PROVIDERS, BaseProvider, ScanResult, friendly_error


@dataclass
class RoundResult:
    """一轮刷新的汇总。`expected == 0` 表示一个 Provider 都没跑（未启用或都没装）。"""

    gen: int
    expected: int
    results: list[ScanResult] = field(default_factory=list)
    finished: bool = False

    def sessions(self) -> list[AgentSession]:
        out: list[AgentSession] = []
        for result in self.results:
            out.extend(result.sessions)
        return out

    def errors(self) -> dict[str, str]:
        """provider_id → 友好文案。只有整体失败（ok=False）才进这张表。"""
        return {r.provider_id: (r.error or "读取失败") for r in self.results if not r.ok}

    def installed_any(self) -> bool:
        return any(r.installed for r in self.results)

    def all_uninstalled(self) -> bool:
        """所有跑过的 Provider 都装不了 —— 空态 A 的判据。"""
        return bool(self.results) and not self.installed_any()


class AgentService:
    """会话扫描门面。页面只认这个类，不知道 Provider 的存在。"""

    def __init__(self) -> None:
        self._providers: tuple[BaseProvider, ...] = PROVIDERS
        self._gen = 0
        self._busy = False
        self._pending = 0
        self._round: RoundResult | None = None
        self._closed = False
        # path -> (size, mtime_ns, session)；dsh/cursor 的第二位恒 0（只按 mtime 判有效）。
        # 缓存键从注册表派生（G3.4）：新增内置 Provider 自动获得独立缓存，不改这里。
        self._cache: dict[str, dict[str, tuple[int, int, AgentSession]]] = {
            provider.id: {} for provider in self._providers
        }

    # ------------------------------------------------------------ 对外
    def enabled(self) -> list[str]:
        raw = cfg.get("agent.enabled")
        if not isinstance(raw, (list, tuple)):
            return []
        return [str(x) for x in raw if isinstance(x, str) and x]

    def provider_meta(self, provider_id: str) -> dict | None:
        """Provider manifest（id / name / label / can_open / token_source）。

        页面经这里取，不 import providers。未知 id 返回 None——页面回退
        `model.py` 的标签表与原样显示，配置里出现没装的 Provider 也不炸。
        """
        for provider in self._providers:
            if provider.id == provider_id:
                return provider.manifest()
        return None

    def refresh(self, on_done) -> bool:
        """开始一轮刷新。已有轮次在飞或已关闭时返回 False。"""
        if self._closed:
            return False
        if self._busy:
            return False
        self._gen += 1
        gen = self._gen
        self._busy = True
        self._round = None
        self._pending = 0
        ids = self.enabled()
        run_bg(self._discover, ids,
               on_done=lambda found, g=gen: self._on_discovered(found, g, on_done),
               on_error=lambda exc, g=gen: self._fail_discover(exc, g, on_done))
        return True

    def busy(self) -> bool:
        return self._busy

    def close(self) -> None:
        """幂等收尾。不 cancel 不 join：在飞的任务靠代次自己丢弃结果。"""
        if self._closed:
            return
        self._closed = True
        self._busy = False
        self._pending = 0
        self._round = None
        for cache in self._cache.values():
            cache.clear()

    # ------------------------------------------------------------ 后台
    def _discover(self, ids: list[str]) -> list[BaseProvider]:
        """后台线程：唯一允许调 `probe()` 的地方。"""
        found: list[BaseProvider] = []
        for provider in self._providers:
            if provider.id not in ids:
                continue
            try:
                if provider.probe():
                    found.append(provider)
            except Exception as exc:  # noqa: BLE001
                crash.warn("agent/%s probe 失败: %r" % (provider.id, exc))
        return found

    def _scan_one(self, provider: BaseProvider) -> ScanResult:
        """后台线程：扫一个 Provider。`scan()` 本身不抛，这里再兜一层。"""
        cache = self._cache.setdefault(provider.id, {})
        try:
            return provider.scan(cache)
        except Exception as exc:  # noqa: BLE001
            crash.warn("agent/%s 扫描异常: %r" % (provider.id, exc))
            return ScanResult(provider_id=provider.id, error=friendly_error(exc), ok=False)

    # ------------------------------------------------------------ 主线程回调
    def _fail_discover(self, exc, gen: int, on_done) -> None:
        if self._closed or gen != self._gen:
            return
        crash.warn("agent 探测阶段失败: %r" % (exc,))
        self._busy = False
        round_ = RoundResult(gen=gen, expected=0, finished=True)
        self._round = round_
        on_done(round_)

    def _on_discovered(self, providers: list[BaseProvider], gen: int, on_done) -> None:
        if self._closed or gen != self._gen:
            return
        if not providers:
            # 一个都没装 / 一个都没启用：立刻交一轮空结果，并把 _busy 放掉。
            # 忘了放 _busy 会让页面永远刷不动 —— 这是最容易犯的错。
            self._busy = False
            round_ = RoundResult(gen=gen, expected=0, finished=True)
            self._round = round_
            on_done(round_)
            return
        round_ = RoundResult(gen=gen, expected=len(providers))
        self._round = round_
        self._pending = len(providers)
        for provider in providers:
            run_bg(self._scan_one, provider,
                   on_done=lambda result, g=gen: self._finish(result, g, on_done),
                   on_error=lambda exc, p=provider, g=gen: self._finish(
                       ScanResult(provider_id=p.id, error=friendly_error(exc), ok=False),
                       g, on_done))

    def _finish(self, result: ScanResult, gen: int, on_done) -> None:
        if self._closed or gen != self._gen:
            return
        if self._pending <= 0:
            # 迟到的重复回调 / 计数被提前清零：不能再减，否则会变成负数，之后
            # 每一轮 `if self._pending:` 都判真，页面永久拒绝刷新。
            return
        self._pending -= 1
        crash.note("agent/%s 扫描完成：%d 条%s" % (
            result.provider_id, len(result.sessions),
            "" if result.ok else "（%s）" % (result.error or "失败",)))
        for name in result.failed_paths:
            crash.warn("agent/%s 读取失败: %s" % (result.provider_id, name))
        if self._round is not None:
            self._round.results.append(result)
        if self._pending > 0:
            return
        self._busy = False
        if self._round is not None:
            self._round.finished = True
            on_done(self._round)

    # ------------------------------------------------------------ 排序
    @staticmethod
    def sort(sessions: list[AgentSession]) -> list[AgentSession]:
        """运行中优先 → 最近活动倒序 → 无时间戳靠后 → 标题字典序。"""
        def rank(s: AgentSession):
            return (
                0 if s.status == STATUS_ACTIVE else 1,
                -(s.updated_at or 0),
                0 if s.updated_at else 1,
                s.title or "",
                s.id,
            )
        return sorted(sessions, key=rank)


def now_ms() -> int:
    """给测试与页面共用的当前时间（毫秒）。"""
    return int(time.time() * 1000)


__all__ = ["AgentService", "RoundResult", "STATUS_UNKNOWN", "now_ms"]
