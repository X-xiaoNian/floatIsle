# -*- coding: utf-8 -*-
"""Claude Code 控制面板插件（自用外部插件，放 data/plugins/claude_panel/）。

设计依据：`docs/插件/ClaudeCode控制面板-设计.md`（22 章修订版）+ 探针实测
`docs/插件/ClaudeCode控制面板-探针实测.md`。

- 通道 A：Claude Code hooks 落盘（hook.py 独立进程写 inbox，ClaudeHookService 轮询消费）；
- 通道 B：自建 ClaudeProvider 会话扫描（ClaudeSessionService，列表与兜底）；
- 页面 ClaudePanelPage（导航页 claude_panel）+ 可开关的顶层提醒浮窗 ClaudePopup；
- 终端回复走「剪贴板 + 聚焦」，不做跨进程注入（设计稿 §5 的诚实边界）。

生命周期：setup 建服务与页面；on_start（island 与服务就绪后）起表接线；
on_stop 停表、关浮窗、断信号——不留定时器、窗口或监听（§12.2）。
"""
from __future__ import annotations

from floatisle.ui.theme import G

from .page import ClaudePanelPage
from .popup import ClaudePopup
from .service import ClaudeHookService, ClaudeSessionService, NotifyGate

title = "Claude Code 面板"
description = "会话状态、等待事件与快速回到终端（Claude Code hooks + 会话扫描）"


class Panel:
    """插件运行时：两个服务 + 浮窗 + 轻提示接线。生命周期由 setup/on_start/on_stop 驱动。"""

    def __init__(self, ctx):
        self.ctx = ctx
        self.hooks = ClaudeHookService(ctx)
        self.sessions = ClaudeSessionService(ctx)
        self.gate = NotifyGate(ctx)
        self.popup: ClaudePopup | None = None
        self._wired = False
        self._alive = False
        self._last_sessions: list = []

    # ------------------------------------------------------------ 生命周期
    def start(self) -> None:
        if self._alive:
            return
        self._alive = True
        self.hooks.start()                       # 起表 + 恢复 inbox（§12.2）
        self.hooks.event_arrived.connect(self._on_event)
        self.sessions.sessions_updated.connect(self._on_sessions)
        self._wired = True
        self.sessions.refresh(force=True)        # 启动一次轻量恢复扫描（§3.2）

    def stop(self) -> None:
        if not self._alive:
            return
        self._alive = False
        if self._wired:
            try:
                self.hooks.event_arrived.disconnect(self._on_event)
                self.sessions.sessions_updated.disconnect(self._on_sessions)
            except (RuntimeError, TypeError):
                pass
            self._wired = False
        if self.popup is not None:
            try:
                self.popup.close()
            except RuntimeError:
                pass
            self.popup = None
        self.hooks.stop()
        self.sessions.close()

    # ------------------------------------------------------------ 服务回调
    def _on_sessions(self, sessions: list) -> None:
        """扫描结果落状态机（transcript 推断，绝不覆盖 hook 状态，§19）。"""
        self._last_sessions = list(sessions or [])
        try:
            window = float(self.ctx.config.get("running_window_s", 120))
        except (TypeError, ValueError):
            window = 120.0
        if not 5 <= window <= 86400:
            window = 120.0
        from . import state as st_mod
        for s in self._last_sessions:
            raw = (s.metadata or {}).get("raw_id")
            if not raw:
                continue
            prev = self.hooks.store.sessions.get(raw)
            new_state, changed = st_mod.apply_scan_activity(
                prev, int(s.updated_at or 0), st_mod.now_ms(), window)
            if prev is not None and new_state.get("cwd") == "" and prev.get("cwd"):
                new_state["cwd"] = prev["cwd"]
            if changed or prev is None:
                self.hooks.store.sessions[raw] = new_state
                self.hooks._dirty = True

    def _on_event(self, ev: dict) -> None:
        """事件到达：轻提示（透传逃生舱，失败静默）+ 按闸门决定是否弹浮窗。"""
        if not self._alive:
            return                                # 停用中：不再弹窗、不再打扰（§12.2）
        decision = self.gate.decide(self.hooks, ev)
        self._light_notice(ev)
        if decision == "popup":
            popup = self._ensure_popup()
            if popup is not None:
                popup.push(self.popup_payload(ev))

    def _light_notice(self, ev: dict) -> None:
        island = getattr(self.ctx, "island", None)
        if island is None:
            return
        try:
            etype = ev.get("event_type")
            ntype = ev.get("notification_type") or ""
            title = self._title_of(ev)
            if etype == "notification" and ntype == "permission_prompt":
                island.activity({"glyph": G.BOLT, "title": "Claude 等待权限确认",
                                 "sub": title}, 4.0)
            elif etype == "notification" and ntype == "idle_prompt":
                island.activity({"glyph": G.BOLT, "title": "Claude 等待你输入",
                                 "sub": title}, 2.6)
            elif etype == "stop":
                island.activity({"glyph": G.CHECK, "title": "本轮已完成",
                                 "sub": title}, 2.0)
            # user_input / 未知通知：不值得打断，静默入库
        except Exception:                     # noqa: BLE001 — 轻提示失败不影响核心链路
            pass

    def _title_of(self, ev: dict) -> str:
        sid = ev.get("session_id") or ""
        cwd = ev.get("cwd") or ""
        for s in self._last_sessions:
            if (s.metadata or {}).get("raw_id") == sid:
                return s.title or cwd
        import os
        tail = os.path.basename(cwd.rstrip("\\/")) if cwd else ""
        return (tail + " 会话") if tail else "会话"

    def popup_payload(self, ev: dict) -> dict:
        sid = ev.get("session_id") or ""
        cwd = ev.get("cwd") or ""
        for s in self._last_sessions:
            if (s.metadata or {}).get("raw_id") == sid:
                cwd = s.working_directory or cwd
                break
        import os
        tail = os.path.basename(str(cwd).rstrip("\\/")) if cwd else ""
        ntype = ev.get("notification_type") or ""
        kind = ("waiting_permission" if ntype == "permission_prompt"
                else "waiting_elicitation" if ntype == "elicitation_dialog"
                else "waiting_input")
        return {"event_id": ev.get("event_id"), "session_id": sid or None,
                "raw_id": sid or None, "kind": kind,
                "title": self._title_of(ev), "cwd": cwd, "cwd_tail": tail,
                "message": ev.get("message") or "",
                "priority": 3 if kind == "waiting_permission" else 1}

    # ------------------------------------------------------------ 浮窗动作
    def _ensure_popup(self) -> ClaudePopup | None:
        """仅在需要显示时创建（§12.3）。"""
        if self.popup is not None:
            return self.popup
        popup = ClaudePopup()
        popup.go_clicked.connect(self._popup_go)
        popup.snooze_clicked.connect(self._popup_snooze)
        popup.ignore_clicked.connect(self._popup_ignore)
        self.popup = popup
        return popup

    def _terminal_action(self, raw_id: str | None, cwd: str) -> tuple[bool, str]:
        if raw_id:
            wins = []
            try:
                wins = self.ctx.windows.list_windows() if self.ctx.windows else []
            except Exception:                 # noqa: BLE001
                wins = []
            from . import terminal
            hwnd, _why = terminal.decide_focus(wins, cwd)
            if hwnd:
                try:
                    if self.ctx.windows.activate(hwnd):
                        return True, "已聚焦对应终端"
                except Exception:             # noqa: BLE001
                    pass
        from . import terminal
        return terminal.open_new_terminal(raw_id or "", cwd)

    def _popup_feedback(self, text: str) -> None:
        island = getattr(self.ctx, "island", None)
        if island is not None:
            try:
                island.activity({"glyph": G.BOLT, "title": text}, 2.5)
            except Exception:                 # noqa: BLE001
                pass

    def _popup_go(self, payload: dict) -> None:
        ok, msg = self._terminal_action(payload.get("raw_id"), payload.get("cwd") or "")
        self._popup_feedback(msg)
        if self.popup is not None:
            self.popup.dismiss()

    def _popup_snooze(self, payload: dict) -> None:
        eid = payload.get("event_id")
        if eid:
            try:
                secs = float(self.ctx.config.get("snooze_s", 600))
            except (TypeError, ValueError):
                secs = 600.0
            self.hooks.snooze(eid, secs)
        if self.popup is not None:
            self.popup.dismiss()

    def _popup_ignore(self, payload: dict) -> None:
        eid = payload.get("event_id")
        if eid:
            self.hooks.ignore(eid)
        if self.popup is not None:
            self.popup.dismiss()


def setup(ctx):
    """插件入口：建运行时并返回页面（插件系统契约）。"""
    panel = Panel(ctx)
    ctx.claude_panel = panel
    panel.hooks.store.load()                 # setup 期就载入历史，页面首帧有数据
    return [ClaudePanelPage(ctx)]


def on_start(ctx):
    """island 与服务就绪后调用（app.py start_all）：起表、接线、恢复扫描。"""
    panel = getattr(ctx, "claude_panel", None)
    if panel is not None:
        panel.start()


def on_stop(ctx):
    """退出收尾（app.py shutdown 最先调 stop_all）：全量清理，不留残留（§12.2）。"""
    panel = getattr(ctx, "claude_panel", None)
    if panel is not None:
        page_unwire(ctx)
        panel.stop()


def page_unwire(ctx) -> None:
    """断开页面订阅（页面对象随窗口销毁，但信号连接要在插件停用时先摘掉）。"""
    panel = getattr(ctx, "claude_panel", None)
    pages = getattr(ctx, "pages", None)
    if panel is None or not isinstance(pages, dict):
        return
    page = pages.get("claude_panel")
    if page is not None and hasattr(page, "unwire"):
        page.unwire()
