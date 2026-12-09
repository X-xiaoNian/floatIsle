# -*- coding: utf-8 -*-
"""目录型示例插件（带 plugin.json 声明 + 生命周期钩子 + 插件私有配置）。

放法：把整个 `clock_card/` 目录复制进 `data/plugins/`，重启浮屿，在
设置 → 服务 → 插件里打开开关，再重启一次。

它演示目录型插件的完整骨架：
- `plugin.json` 声明版本与依赖，在插件代码执行之前就被读取；
- `setup(ctx)` 返回页面对象；
- `on_start(ctx)` / `on_stop(ctx)` 是可选钩子，按加载顺序启动、逆序退出；
- `ctx.config` 是这个插件独占的配置命名空间，落在 `data/plugins_config.json`，
  与主程序 `config.json` 物理隔离，禁用或移除本插件都不会删它。
"""
from __future__ import annotations

from floatisle.ui.pages.base import Page
from floatisle.ui.theme import G

title = "时钟卡示例"
description = "目录型插件的完整骨架：plugin.json + 页面 + 起停钩子 + 私有配置"

_STATE_KEY = "open_count"


class ClockCardPage(Page):
    """显示时间，并记录这个页面被打开过几次（次数存在插件私有配置里）。"""

    key = "clock_card"
    glyph = G.SUN
    title = "时钟卡"
    height = 160

    def __init__(self, ctx):
        super().__init__(ctx)
        from floatisle.ui.widgets import Label, vbox

        self._time = Label("--:--:--", 22.0)
        self._hint = Label("", 10.5, level=2, wrap=True)
        self.setLayout(vbox(self._time, self._hint, None, spacing=8, margins=(10, 10, 10, 10)))

    def on_show(self):
        from PySide6 import QtCore

        self._time.setText(QtCore.QTime.currentTime().toString("HH:mm:ss"))
        try:
            count = int(self.ctx.config.get(_STATE_KEY, 0)) + 1
            self.ctx.config.set(_STATE_KEY, count)
        except (TypeError, ValueError, OSError) as e:
            self._hint.setText(f"私有配置不可用：{e}")
            return
        self._hint.setText(f"这个页面被打开过 {count} 次（计数存在插件私有配置里，不在 config.json）")


def setup(ctx):
    ctx.log.info("时钟卡插件已加载")
    return [ClockCardPage(ctx)]


def on_start(ctx):
    ctx.log.info("时钟卡插件已启动")


def on_stop(ctx):
    ctx.log.info("时钟卡插件已停止")
