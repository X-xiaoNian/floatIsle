# -*- coding: utf-8 -*-
"""三角洲行动 · 阿萨拉扑克牌收藏册插件（delta_poker）。

纯插件实现、零主程序改动：
- 进度通过 `ctx.config` 隔离落盘到 `data/plugins_config.json`
- 支持「阿萨拉」普通版与「炫彩」版两套独立进度
- 4×13 固定坐标扑克矩阵 + 顶稀三卡 + 缺牌/已收筛选 + 推荐地图高亮
"""
from __future__ import annotations

title = "三角洲行动"
description = "阿萨拉扑克牌收藏册 · 每日密码门 · 特勤处制造收益 · 改枪码库"


def setup(ctx):
    """插件入口：返回收藏册页面。"""
    from .page import DeltaPokerPage
    return [DeltaPokerPage(ctx)]
