# -*- coding: utf-8 -*-
"""Agent 仪表盘插件（agent_page）：原内建页 ui/pages/agent.py 的轻拆版（2026-12-10）。

只带仪表盘页面本体；会话扫描（services/agent/{model,providers,service}）与守望
（services/agent/watch.py，生命感 / 收起态脉搏 / 设置页 Agent 卡的数据源）留守
主程序——页面经全局单例 `floatisle.services.agent.*` 取数，插件启停不影响守望。

生命周期：setup 建页返回（页面自建 AgentService，不碰宿主 ctx）；on_stop 把
页面资源收掉（AgentPage.close 幂等，插件停用 / 退出两条路都安全）。
"""
from __future__ import annotations

from .page import AgentPage

title = "Agent 仪表盘"
description = "本地 AI 会话工作台（KPI 概览 / 搜索筛选 / 会话列表与详情）"


def setup(ctx):
    """插件入口：建页返回（插件系统契约）。"""
    return [AgentPage(ctx)]


def on_stop(ctx):
    """退出收尾（shutdown 的 stop_all）：关掉页面的后台扫描资源。"""
    pages = getattr(ctx, "pages", None)
    page = pages.get("agent") if isinstance(pages, dict) else None
    if page is not None:
        page.close()
