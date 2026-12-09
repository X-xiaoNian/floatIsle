# -*- coding: utf-8 -*-
"""最小可运行示例插件（单文件形态，不声明任何依赖）。

放法：把这个文件复制进 `data/plugins/`，重启浮屿，在设置 → 服务 → 插件里
打开它的开关，再重启一次。页面会出现在左侧导航栏。

它同时演示三件事：
- `title` / `description` 两个模块级字符串就是插件列表里显示的元信息；
  想写版本号和依赖，就在同目录放一份同名的 `hello_world.json`（格式见
  本目录的 `README.md`），那份声明在插件代码执行之前就被读取；
- `setup(ctx)` 是唯一必需入口，返回页面对象列表，没有页面就返回空列表；
- `ctx.log` 是插件作用域日志，落到 `data/crash/` 当次会话日志里。
"""
from __future__ import annotations

from floatisle.ui.pages.base import Page
from floatisle.ui.theme import G

title = "示例插件"
description = "一个最小的单文件插件：只加一个页面，点按钮加一"


class HelloPage(Page):
    """一个页面只做一件事：点一下，「点了 N 次」加一。"""

    key = "hello_world"
    glyph = G.SUN
    title = "示例"
    height = 150

    def __init__(self, ctx):
        super().__init__(ctx)
        from floatisle.ui.widgets import Label, PillButton, vbox

        self.count = 0
        self.note = Label("点了 0 次", 11.5, level=2)
        btn = PillButton("点我", G.ADD, height=28)
        btn.clicked.connect(self._bump)
        self.setLayout(vbox(self.note, btn, None, spacing=10, margins=(10, 10, 10, 10)))

    def _bump(self):
        self.count += 1
        self.note.setText(f"点了 {self.count} 次")


def setup(ctx):
    ctx.log.info("示例插件已加载")
    return [HelloPage(ctx)]
