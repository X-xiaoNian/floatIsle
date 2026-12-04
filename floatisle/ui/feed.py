# -*- coding: utf-8 -*-
"""小卫星的数据绑定（阶段 C）。

一颗小卫星不是一个静态截图，它挂在一个「数据源」上：消息挂未读数、股票挂行情、
Agent 挂会话状态、翻译挂当时那一段译文。更新一律来自**现有服务信号**，
这里不新开任何轮询 —— `ui/living.py` 管状态，`ui/satellite.py` 管窗口，
这个模块只回答「这颗卫星该显示什么、什么时候该换字」。
"""
from __future__ import annotations

import time

from PySide6 import QtCore

from ..core.crash import warn
from .satellite import SatelliteHost
from .theme import G, theme

KIND_MSG = "message"
KIND_STOCK = "stock"
KIND_AGENT = "agent"
KIND_TEXT = "text"

_MSG_LABELS = {"qq": "QQ", "wechat": "微信", "mail": "邮件", "feishu": "飞书"}


def _short(text: str, n: int = 30) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


class SatelliteFeed(QtCore.QObject):
    """把各服务的更新推给已经存在的小卫星。"""

    def __init__(self, ctx, host: SatelliteHost, island, parent: QtCore.QObject | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.host = host
        self.island = island
        self._msg_rows: dict[str, dict] = {}
        self._stock_codes: dict[str, str] = {}
        self._agent_rows: dict[str, object] = {}

    # ------------------------------------------------------------ 订阅
    def attach(self):
        """接上现有信号。只在 app 装配时调一次。

        `notified` 是「又来了一条」的实时信号（带正文），`counts_changed` 只带数字。
        消息卫星两个都要：前者换正文与来源，后者只改未读数。
        """
        ctx = self.ctx
        for svc, sig, slot in (
            (getattr(ctx, "stocks", None), "updated", self._on_stocks),
            (getattr(ctx, "notify", None), "counts_changed", self._on_counts),
            (getattr(ctx, "notify", None), "notified", self._on_notified),
        ):
            if svc is None:
                continue
            try:
                getattr(svc, sig).connect(slot)
            except Exception as e:      # noqa: BLE001
                warn(f"小卫星订阅 {sig} 失败：{e}")

    # ------------------------------------------------------------ 派生
    def spawn_message(self, row: dict, at: QtCore.QPoint | None = None):
        kind = str(row.get("kind") or "other")
        key = f"msg:{kind}"
        counts = getattr(getattr(self.ctx, "notify", None), "counts", {}) or {}
        n = int(counts.get(kind, 0) or 0)
        self._msg_rows[key] = dict(row)
        return self.host.spawn(
            KIND_MSG, _MSG_LABELS.get(kind, "消息"), f"{n} 条未读",
            sub=_short(row.get("body") or row.get("subject") or ""),
            glyph=G.BELL, color=theme.accent, key=key, at=at)

    def spawn_stock(self, row: dict, at: QtCore.QPoint | None = None):
        code = str(row.get("code") or "")
        if not code:
            return None
        key = f"stock:{code}"
        self._stock_codes[key] = code
        price, pct = row.get("price"), row.get("pct")
        return self.host.spawn(
            KIND_STOCK, _short(row.get("name") or code, 8), self._price_text(price),
            sub="--" if pct is None else f"{pct:+.2f}%",
            glyph=G.STOCK, color=self._pct_color(pct), key=key, at=at)

    def spawn_agent(self, session, at: QtCore.QPoint | None = None):
        sid = str(getattr(session, "id", "") or "")
        if not sid:
            return None
        from ..services.agent.model import STATUS_LABELS
        key = f"agent:{sid}"
        self._agent_rows[key] = session
        return self.host.spawn(
            KIND_AGENT, _short(getattr(session, "title", "") or sid, 10),
            STATUS_LABELS.get(getattr(session, "status", ""), "未知"),
            sub=_short(getattr(session, "model", "") or "", 12),
            glyph=G.CPU, color=self._status_color(getattr(session, "status", "")), key=key, at=at)

    def spawn_translation(self, src: str, out: str, at: QtCore.QPoint | None = None):
        first = _short(out, 40)
        if not first:
            return None
        return self.host.spawn(
            KIND_TEXT, "翻译", first, sub=_short(src, 24),
            glyph=G.TRANSLATE, color=theme.accent, key=f"trans:{int(time.time())}", at=at)

    # ------------------------------------------------------------ 更新
    def _on_stocks(self, data: dict):
        markets = (data or {}).get("markets") or {}
        for key, code in list(self._stock_codes.items()):
            sat = self.host.find(key)
            if sat is None:
                self._stock_codes.pop(key, None)
                continue
            row = None
            for rows in markets.values():
                for r in rows:
                    if str(r.get("code") or "").lower() == code.lower():
                        row = r
                        break
                if row is not None:
                    break
            if row is None:
                continue
            price, pct = row.get("price"), row.get("pct")
            sat.set_data(_short(row.get("name") or code, 8), self._price_text(price),
                         "--" if pct is None else f"{pct:+.2f}%",
                         glyph=G.STOCK, color=self._pct_color(pct))

    def _on_counts(self, counts: dict):
        for key, row in list(self._msg_rows.items()):
            sat = self.host.find(key)
            if sat is None:
                self._msg_rows.pop(key, None)
                continue
            kind = key.split(":", 1)[-1]
            n = int((counts or {}).get(kind, 0) or 0)
            sat.set_data(_MSG_LABELS.get(kind, "消息"), f"{n} 条未读",
                         _short(row.get("body") or row.get("subject") or ""),
                         glyph=G.BELL, color=theme.accent)

    def _on_notified(self, note: dict):
        """又来了一条通知：挂着的同类卫星换正文与来源。

        只订阅 counts_changed 是不够的 —— 那一路只带数字，正文永远停在分裂那一刻，
        用户看到的还是旧消息。
        """
        note = note or {}
        kind = str(note.get("kind") or "other")
        key = f"msg:{kind}"
        row = self._msg_rows.get(key)
        if row is None:
            return                      # 这一类没被拖出来过，别凭空造一颗
        sat = self.host.find(key)
        if sat is None:
            self._msg_rows.pop(key, None)
            return
        fresh = dict(note)
        self._msg_rows[key] = fresh
        counts = getattr(getattr(self.ctx, "notify", None), "counts", {}) or {}
        n = int((counts or {}).get(kind, 0) or 0)
        sat.set_data(_MSG_LABELS.get(kind, "消息"), f"{n} 条未读",
                     _short(fresh.get("body") or fresh.get("subject") or fresh.get("sender") or ""),
                     glyph=G.BELL, color=theme.accent)

    def update_agents(self, sessions) -> None:
        """由 app 里那个已有的 Agent 刷新回调顺带调用，不额外起线程。"""
        from ..services.agent.model import STATUS_LABELS
        by_id = {str(getattr(s, "id", "")): s for s in (sessions or [])}
        for key in list(self._agent_rows):
            sat = self.host.find(key)
            if sat is None:
                self._agent_rows.pop(key, None)
                continue
            sid = key.split(":", 1)[-1]
            s = by_id.get(sid)
            if s is None:
                sat.set_data(sat.title, "已结束", "会话不在了", glyph=G.CPU, color=theme.text3(1.0))
                continue
            self._agent_rows[key] = s
            sat.set_data(_short(getattr(s, "title", "") or sid, 10),
                         STATUS_LABELS.get(getattr(s, "status", ""), "未知"),
                         _short(getattr(s, "model", "") or "", 12),
                         glyph=G.CPU, color=self._status_color(getattr(s, "status", "")))

    def wanted_agents(self) -> bool:
        return bool(self._agent_rows) and self.host.find(next(iter(self._agent_rows))) is not None

    # ------------------------------------------------------------ 小工具
    @staticmethod
    def _price_text(price) -> str:
        if price is None:
            return "--"
        try:
            v = float(price)
        except (TypeError, ValueError):
            return "--"
        return f"{v:.3f}" if v < 10 else f"{v:.2f}"

    @staticmethod
    def _pct_color(pct):
        if pct is None:
            return theme.text2(1.0)
        try:
            v = float(pct)
        except (TypeError, ValueError):
            return theme.text2(1.0)
        return theme.up() if v >= 0 else theme.down()

    @staticmethod
    def _status_color(status: str):
        from ..services.agent.model import (STATUS_ACTIVE, STATUS_COMPLETED, STATUS_ERROR,
                                            STATUS_IDLE)
        return {STATUS_ACTIVE: theme.accent,
                STATUS_IDLE: theme.text2(1.0),
                STATUS_COMPLETED: theme.text3(1.0),
                STATUS_ERROR: theme.down()}.get(status, theme.text3(1.0))


__all__ = ["SatelliteFeed", "KIND_MSG", "KIND_STOCK", "KIND_AGENT", "KIND_TEXT"]
