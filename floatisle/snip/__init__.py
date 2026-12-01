# -*- coding: utf-8 -*-
"""截图 + 贴图（Snipaste 风格的本机实现）。

模块划分：
- capture   整块抓屏、屏幕坐标换算、前台切换
- annotate  矢量标注（矩形 / 椭圆 / 箭头 / 画笔 / 马赛克 / 文字）
- overlay   冻结覆盖层、选区、工具条、一次截图的会话
- longshot  长截图：自己滚动 + 逐帧抓屏 + 重叠带拼接
- pin       悬浮置顶的贴图窗口
- hotkey    快捷键录制小窗
- service   对外入口（SnipService），负责交付结果并管住贴图数量

这个包只在第一次用到时导入（app.py 里是懒加载），平时不占内存。
"""
from __future__ import annotations

__all__ = ["SnipService"]


def __getattr__(name):
    if name == "SnipService":
        from .service import SnipService
        return SnipService
    raise AttributeError(name)
