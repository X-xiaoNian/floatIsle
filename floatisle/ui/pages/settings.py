# -*- coding: utf-8 -*-
"""设置页：把 config.json 里常用的项做成可视化控件。

改动立刻写回 config.json，并尽量当场生效（调用对应服务的 setter）；
需要重建定时器的那几项会标注「重启后生效」。
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ...core import langs
from ...core.bg import run_bg
from ...core.config import CONFIG_PATH, cfg
from ...live import models as live_models
from ...services.mailcheck import host_for
from ...services.notify import MAIL_ALIASES, MAIL_PROVIDERS, mail_provider
from ..anim import Spring, clamp
from ..pet import FORM_CHOICES
from ..theme import (GRADIENT_PRESETS, G, THEME_NAMES, W, custom_palette_raw, icon_font,
                     preset_gradient, reset_custom_palette, save_custom_palette, theme, ui_font)
from ..widgets import (Card, Combo, IconButton, Label, LineEdit, PillButton, ScrollArea, Segmented,
                       Slider, Themed, hbox, painter, vbox)
from .base import Page

Qt = QtCore.Qt

# 设置页右列只有 240 px，主题又越加越多，所以这一项用下拉框而不是分段条：
# 分段条每格 = 240 / 项数，10 项时只剩 24 px，任何中文标签都会溢出压字。
# 短名只用于下拉框显示；右键菜单用的是 THEME_NAMES 里的完整名。
SHORT_THEME = {
    "auto": "跟随背景", "light": "浅色毛玻璃", "dark": "深色毛玻璃",
    "rouge": "胭脂撞色", "sky": "晴空渐变",
    "twilight": "暮光流光", "aurora": "极光呼吸",
    "coral": "珊瑚渐变", "ink": "墨蓝", "custom": "自定义",
}

# 状态栏提示用，键 → 中文名（不在这里的键退回键名末段）
KEY_NAMES = {
    "island.form": "浮窗形态",
    "island.theme": "配色",
    "island.position": "位置固定",
    "island.expand_mode": "展开方式",
    "island.compact_view": "收起态",
    "island.auto_cycle_s": "自动轮换",
    "island.hide_fullscreen": "全屏时隐藏",
    "island.exclude_from_capture": "出现在截图里",
    "island.passthrough": "鼠标穿透",
    "island.edge_strip": "收起时留细边",
    "island.glow": "呼吸灯",
    "island.page_transition": "切页过渡",
    "island.living.enabled": "活岛效果",
    "island.living.morph": "形态记忆",
    "island.living.visual": "活视觉",
    "island.living.absorb": "可吞噬",
    "island.living.browser_strip": "浏览器避让",
    "island.living.debug": "调试角标",
    "island.living.rest.enabled": "休息提醒",
    "island.hover_expand_ms": "悬停延迟",
    "island.collapse_delay_ms": "收起延迟",
    "island.blur_fps": "模糊刷新率",
    "translate.provider": "翻译服务",
    "translate.api_key": "DeepSeek Key",
    "translate.model": "DeepSeek 模型",
    "translate.youdao.app_key": "有道 app_key",
    "translate.youdao.app_secret": "有道 app_secret",
    "translate.youdao.mode": "有道模式",
    "translate.youdao.llm_option": "子曰模型",
    "weather.city": "城市",
    "weather.api_key": "OpenWeather Key",
    "weather.interval_min": "刷新间隔",
    "clipboard.max": "剪贴板上限",
    "mail.provider": "邮箱类型",
    "mail.host": "IMAP 服务器",
    "mail.user": "邮件账号",
    "mail.password": "邮件授权码",
    "mail.webmail": "邮箱网址",
    "mail.interval_s": "邮件检查间隔",
    "mail.enabled": "邮件提醒",
    "feishu.enabled": "飞书提醒",
    "feishu.app_id": "飞书 App ID",
    "feishu.app_secret": "飞书 App Secret",
    "feishu.interval_s": "飞书检查间隔",
    "feishu.redirect_port": "授权回调端口",
    "feishu.skip_self": "跳过自己发的",
    "notify.open.feishu": "飞书网页版兜底",
    "hotkeys.toggle": "开关热键",
    "hotkeys.translate": "翻译热键",
    "hotkeys.clipboard": "剪贴板热键",
    "hotkeys.snip": "截图热键",
}


class Switch(QtWidgets.QWidget, Themed):
    """自绘开关：胶囊轨道 + 弹性滑块，配色跟随主题强调色。"""

    toggled = QtCore.Signal(bool)

    def __init__(self, on: bool = False, parent=None, width: int = 44, height: int = 24):
        super().__init__(parent)
        self.on = bool(on)
        self.knob = Spring(1.0 if self.on else 0.0, 460, 0.70, 0.01)
        self.setFixedSize(width, height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._t = QtCore.QTimer(self, interval=16, timeout=self._tick)
        self._hook_theme()

    def set_on(self, on: bool, emit: bool = False):
        on = bool(on)
        if on == self.on:
            return
        self.on = on
        self.knob.to(1.0 if on else 0.0)
        self._t.start()
        if emit:
            self.toggled.emit(on)

    def _tick(self):
        self.knob.step(0.016)
        self.update()
        if self.knob.rest:
            self._t.stop()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.set_on(not self.on, emit=True)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        t = clamp(self.knob.x, 0.0, 1.0)
        # 关态轨道不用 track()：八套色板里它只有 ~13% alpha，与卡片混完后对比只有
        # 1.31~1.53——关着的开关整个隐形（2026-12-10 用户在 sky 下找不到插件开关实测）。
        # 这里把 text3 预合成到「卡片 + 典型玻璃」上画成不透明色：深浅色板实测轨道
        # 对卡底 3.3~4.5、白滑块对新轨道 1.5~4.5，且渲染结果确定，回归测试可直接采样。
        glass = QtGui.QColor(60, 64, 71) if theme.dark else QtGui.QColor(246, 249, 252)
        base = theme.card()
        a = base.alphaF()
        base = QtGui.QColor(round(base.red() * a + glass.red() * (1 - a)),
                            round(base.green() * a + glass.green() * (1 - a)),
                            round(base.blue() * a + glass.blue() * (1 - a)))
        t3 = theme.text3()
        a = t3.alphaF()
        off = QtGui.QColor(round(t3.red() * a + base.red() * (1 - a)),
                           round(t3.green() * a + base.green() * (1 - a)),
                           round(t3.blue() * a + base.blue() * (1 - a)))
        on = theme.on_color()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(round(off.red() + (on.red() - off.red()) * t),
                                round(off.green() + (on.green() - off.green()) * t),
                                round(off.blue() + (on.blue() - off.blue()) * t),
                                round(off.alpha() + (255 - off.alpha()) * t)))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.x() + 3 + (r.width() - 6 - d) * t
        # 滑块描一圈深色边：深色板轨道是 text3 画出来的浅灰，白滑块靠这圈轮廓站得住
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 80), 1.0))
        p.setBrush(QtGui.QColor(255, 255, 255, 242))
        p.drawEllipse(QtCore.QRectF(x, r.y() + 3, d, d))


CTRL_W = 240      # 右列统一宽度：所有控件右边缘对齐

# 「从预设起步」下拉的第一项：当前渐变没对上任何预设时停在这里
PRESET_KEEP = "自定义"


class MailAccounts(QtWidgets.QWidget, Themed):
    """邮件账户列表：一行一个邮箱，可加可删可改，改动直接写回 config.json 的 mail.imap。

    多个账户（QQ / 163 / Gmail）会同时检查、各自维护已读水位；服务器留空按账号域名自动推。
    """

    PROVIDERS = [("QQ 邮箱", "qq"), ("163 邮箱", "163"), ("Gmail", "gmail")]

    def __init__(self, on_change=None, on_focus=None, parent=None):
        super().__init__(parent)
        self.on_change = on_change
        self.on_focus = on_focus
        self._hints: list[Label] = []
        # 卡片里给多少高度都不许撑开：行高按内容走，多出来的空白留给外层的 stretch
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                           QtWidgets.QSizePolicy.Policy.Maximum)
        self._hook_theme()
        self._rows = QtWidgets.QVBoxLayout(self)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(10)
        self.refresh()

    # ---------- 数据 ----------
    def items(self) -> list[dict]:
        raw = cfg.get("mail.imap")
        return [dict(a) for a in raw if isinstance(a, dict)] if isinstance(raw, list) else []

    def _write(self, rows: list[dict], rebuild: bool = True):
        cfg.set("mail.imap", rows)
        if rebuild:
            self.refresh()
        if self.on_change:
            self.on_change()

    def _edit(self, i: int, key: str, value: str):
        """改一个字段：写配置并就地刷新那一行的提示，不重建界面（否则输入焦点会丢）。"""
        rows = self.items()
        if not (0 <= i < len(rows)):
            return
        if rows[i].get(key) == value:
            return
        rows[i][key] = value
        self._write(rows, rebuild=False)
        if i < len(self._hints):
            self._hints[i].setText(self._hint(rows[i]))

    # ---------- 界面 ----------
    def refresh(self):
        while self._rows.count():
            it = self._rows.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._hints = []
        rows = self.items()
        if not rows:
            self._rows.addWidget(Label("还没有账户，点下面的按钮加一个", 11, level=3))
        for i, a in enumerate(rows):
            self._rows.addWidget(self._row(i, a))
        add = PillButton("添加账户", G.ADD, height=28)
        add.clicked.connect(self._add)
        wrap = hbox(add, None)
        holder = QtWidgets.QWidget()
        holder.setLayout(wrap)
        self._rows.addWidget(holder)

    def _hint(self, a: dict) -> str:
        """一行小字：服务器到底连哪儿、还缺什么。"""
        host = str(a.get("host") or "").strip() or self._auto_host(a)
        port = a.get("port") or 993
        known = {p["host"] for p in MAIL_PROVIDERS.values()}
        text = f"{host or '服务器待定'}:{port}"
        if host and host not in known:
            text += "（自定义服务器）"
        if not str(a.get("password") or "").strip():
            text += " · 待填授权码"
        return text

    def _auto_host(self, a: dict) -> str:
        """账户没写 host 时按域名推；域名认不出再退到这一行自己选的类型。"""
        return host_for(str(a.get("user") or ""), a.get("provider"))

    def _row(self, i: int, a: dict) -> QtWidgets.QWidget:
        box = QtWidgets.QWidget()
        box.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                          QtWidgets.QSizePolicy.Policy.Maximum)
        on = Switch(bool(a.get("enabled", True)), width=38, height=21)
        on.toggled.connect(lambda v, i=i: self._edit(i, "enabled", bool(v)))
        # 类型放在行首：既是标签也是开关，改完立刻按新域名重推服务器
        kinds = ["", *MAIL_PROVIDERS.keys()]
        names = ["自动识别", *[p["name"] for p in MAIL_PROVIDERS.values()]]
        kind = str(a.get("provider") or "").strip().lower()
        pick = Combo(names, width=132)
        pick.set_index(kinds.index(kind) if kind in kinds else 0)
        pick.changed.connect(lambda idx, i=i: self._edit_provider(i, kinds[idx]))
        kill = IconButton(G.TRASH, 26, 12, "删除这个账户")
        kill.clicked.connect(lambda i=i: self._remove(i))

        user = LineEdit("you@qq.com")
        user.setText(str(a.get("user") or ""))
        user.focus_wanted.connect(self._want_focus)
        user.editingFinished.connect(lambda i=i, ed=user: self._edit(i, "user", ed.text().strip()))

        pwd = LineEdit("IMAP 授权码 / 应用专用密码")
        pwd.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        pwd.setText(str(a.get("password") or ""))
        pwd.focus_wanted.connect(self._want_focus)
        pwd.editingFinished.connect(lambda i=i, ed=pwd: self._edit(i, "password", ed.text().strip()))

        note = Label(self._hint(a), 10, level=3)
        self._hints.append(note)

        box.setLayout(vbox(
            hbox(on, pick, None, kill, spacing=8),
            user,
            pwd,
            note,
            spacing=6,
        ))
        return box

    def _edit_provider(self, i: int, kind: str):
        """改账户类型：把落在已知服务器上的 host 清掉，让它按新类型重新推。"""
        rows = self.items()
        if not (0 <= i < len(rows)):
            return
        row = rows[i]
        known = {p["host"] for p in MAIL_PROVIDERS.values()}
        host = str(row.get("host") or "").strip()
        if not host or host in known:
            row["host"] = ""
        row["provider"] = kind
        self._write(rows, rebuild=False)
        if i < len(self._hints):
            self._hints[i].setText(self._hint(rows[i]))

    def _want_focus(self):
        if self.on_focus:
            self.on_focus()

    def _remove(self, i: int):
        rows = self.items()
        if not (0 <= i < len(rows)):
            return
        rows.pop(i)
        self._write(rows)

    def _add(self):
        rows = self.items()
        rows.append(self._draft())
        self._write(rows)

    def _draft(self) -> dict:
        """新增账户的初值：类型按默认邮箱类型，服务器留空（服务端按域名自动推）。"""
        kind = "qq"
        try:
            kind = mail_provider()
        except Exception:  # noqa: BLE001
            pass
        return {"user": "", "password": "", "host": "", "port": 993,
                "provider": kind, "enabled": True}


def _checker(p: QtGui.QPainter, rect: QtCore.QRectF, step: int = 7) -> None:
    """棋盘格底：两端颜色都带 alpha，没有底衬就看不出真实浓淡。"""
    p.fillRect(rect, QtGui.QColor(252, 252, 254))
    dark = QtGui.QColor(214, 214, 220)
    cols = int(rect.width() / step) + 1
    rows = int(rect.height() / step) + 1
    for j in range(rows):
        for i in range(cols):
            if (i + j) % 2:
                continue
            p.fillRect(QtCore.QRectF(rect.left() + i * step, rect.top() + j * step,
                                     step, step), dark)


def _readable_on(c: QtGui.QColor) -> QtGui.QColor:
    """按底色明暗挑黑/白字，保证叠在任意自定义颜色上都读得清。"""
    lum = (0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()) / 255.0
    return QtGui.QColor(16, 20, 26) if lum > 0.55 else QtGui.QColor(255, 255, 255)


class GradientBar(QtWidgets.QWidget):
    """渐变预览条：左右两端就是胶囊毛玻璃的那两个颜色，中间按同一条线性渐变插值。

    预览用的几何必须和 `theme.tint_brush()` 一致（右上角四分之一处到底边），
    否则用户在这里看到的和岛上看到的不是一回事。
    """

    def __init__(self, parent=None, height: int = 30):
        super().__init__(parent)
        self.c1 = QtGui.QColor(50, 171, 253, 215)
        self.c2 = QtGui.QColor(247, 239, 225, 230)
        self.setMinimumHeight(height)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)

    def set_colors(self, c1: QtGui.QColor, c2: QtGui.QColor):
        self.c1 = QtGui.QColor(c1)
        self.c2 = QtGui.QColor(c2)
        self.setToolTip(f"{self.c1.name().upper()} → {self.c2.name().upper()}")
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, 9, 9)
        p.save()
        p.setClipPath(path)
        _checker(p, r)
        p.restore()
        g = QtGui.QLinearGradient(r.left(), r.top(),
                                  r.right() * 0.25 + r.left() * 0.75, r.bottom())
        g.setColorAt(0, self.c1)
        g.setColorAt(1, self.c2)
        p.fillPath(path, QtGui.QBrush(g))
        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)


class Swatch(QtWidgets.QWidget, Themed):
    """一个可点的色块：画当前色（带棋盘底，看得出 alpha），上面写色值和透明度。"""
    clicked = QtCore.Signal()

    def __init__(self, title: str = "", parent=None, height: int = 34):
        super().__init__(parent)
        self.title = title
        self.color = QtGui.QColor(255, 255, 255)
        self.setFixedHeight(height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hook_theme()
        self.set_color(self.color)

    def set_color(self, c: QtGui.QColor):
        self.color = QtGui.QColor(c)
        self.setToolTip(f"{self.title} · 点一下改颜色")
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(
                e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, 9, 9)
        p.save()
        p.setClipPath(path)
        _checker(p, r)
        p.fillRect(r, self.color)
        p.restore()
        p.setPen(QtGui.QPen(theme.outline(), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        # 色值直接压在上面，字色按底色亮度取，深色浅色都读得清
        p.setFont(ui_font(10.5, W.Medium, num=True))
        p.setPen(_readable_on(self.color))
        p.drawText(r.adjusted(9, 0, -9, 0), Qt.AlignmentFlag.AlignVCenter,
                   f"{self.color.name().upper()} · {self.color.alpha()}")


def _own_rows(card: "Card") -> list:
    """卡片里的全部行，含嵌套区（自定义渐变编辑区）内部的。

    深度遍历而不是读 `card.layout()` 逐项取：后者只拿到直接挂的行（主题卡 4 行），
    「渐变起点 / 起点透明度 / 从预设起步」这些行在 `_custom_body` 里捞不到，
    搜「透明度」会命中 0 项还弹「没有匹配」（2026-12-08 实测）。
    顺序按对象树深度优先，与视觉顺序一致。
    """
    return list(card.findChildren(Row))


RAIL_W = 92       # 左栏分组索引宽度
# 索引每项高度。页面 380 减去搜索行 32 与间距 8 只剩 340 可用，10 项 × 32 + 4 = 324
# 才装得下；34 会溢出到 384，最后一项被切掉半行。
RAIL_H = 32


class GroupHead(QtWidgets.QWidget, Themed):
    """分组标题：图标 + 组名 + 右侧计数。

    不做吸顶：滚动容器是单个 QScrollArea，吸顶要额外挂事件过滤并在绘制时
    translate，收益不抵复杂度。定位靠左栏索引高亮跟随，已经够用。
    """

    def __init__(self, glyph: str, title: str, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.title = title
        self.count = ""
        self.setFixedHeight(28)
        self._hook_theme()

    def set_count(self, n: int):
        text = f"{n} 项" if n else ""
        if text != self.count:
            self.count = text
            self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        p.setFont(icon_font(13))
        p.setPen(theme.text(0.88))
        p.drawText(QtCore.QRectF(r.x() + 1, r.y(), 18, r.height()),
                   Qt.AlignmentFlag.AlignCenter, self.glyph)
        p.setFont(ui_font(12, W.DemiBold))
        p.setPen(theme.text(0.95))
        p.drawText(QtCore.QRectF(r.x() + 25, r.y(), max(1, r.width() - 90), r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.title)
        if self.count:
            p.setFont(ui_font(10.5))
            p.setPen(theme.text3())
            p.drawText(r.adjusted(0, 0, -3, 0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, self.count)


class GroupRail(QtWidgets.QWidget, Themed):
    """左栏分组索引：一屏列全，点一下滚到那组；右侧滚动时高亮自动跟随。

    存在的理由很直白：原来三个横向 tab 里，「服务」一页就 1967px（约 6 屏），
    73 个设置项散在 3 个桶里，找「毛玻璃帧率」得先猜它在「高级」。索引把「猜」
    换成「看」。
    """

    picked = QtCore.Signal(str)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.items = list(items)             # [(key, glyph, title)]
        self.current = self.items[0][0] if self.items else ""
        self._hover = -1
        self.setFixedWidth(RAIL_W)
        self.setFixedHeight(RAIL_H * max(1, len(self.items)) + 4)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._hook_theme()

    def set_current(self, key: str):
        if key != self.current:
            self.current = key
            self.update()

    def _index_at(self, y: float) -> int:
        return int(y // RAIL_H) if 0 <= y < RAIL_H * len(self.items) else -1

    def mouseMoveEvent(self, e):
        i = self._index_at(e.position().y())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        i = self._index_at(e.position().y())
        if 0 <= i < len(self.items):
            self.picked.emit(self.items[i][0])

    def paintEvent(self, e):
        p = painter(self)
        for i, (key, glyph, title) in enumerate(self.items):
            r = QtCore.QRectF(0, i * RAIL_H + 2, self.width() - 4, RAIL_H - 4)
            on = key == self.current
            if on or i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.active_pill() if on else theme.hover())
                p.drawRoundedRect(r, 10, 10)
            if on:                       # 左侧短竖条：选中态不只靠底色深浅
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.fill())
                p.drawRoundedRect(QtCore.QRectF(r.x() + 1, r.y() + 10, 2.5, r.height() - 20), 1.25, 1.25)
            p.setFont(icon_font(14))
            p.setPen(theme.pill_text() if on else theme.text(0.62))
            p.drawText(QtCore.QRectF(r.x() + 11, r.y(), 18, r.height()),
                       Qt.AlignmentFlag.AlignCenter, glyph)
            p.setFont(ui_font(12, W.Medium if on else W.Normal))
            p.setPen(theme.pill_text() if on else theme.text(0.72))
            p.drawText(QtCore.QRectF(r.x() + 34, r.y(), r.width() - 38, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)


class Row(QtWidgets.QWidget, Themed):
    """一行设置：左侧标题（可带说明），右侧控件（统一宽度、右对齐）。

    说明压成一行省略号 + 悬停全文。早先 wrap 成两三行，73 项里有 52 项带说明，
    光说明就吃掉近千像素（实测「服务」页 1967px）。完整文字没丢：鼠标停在说明
    上就能看全，只是不再常驻占高度。

    行高与留白是「读得下」的关键：标题 13 / 说明 10.5 之间留 3 px，行上下各 5 px
    内边距，悬停时整行浮起一层淡底（`Spring` 跟手），一行一行滑过去有落点。
    不加分隔线：卡片底色本来就淡，线一多反而像表格。
    """

    def __init__(self, title: str, control: QtWidgets.QWidget, note="", parent=None):
        super().__init__(parent)
        self.title_text = str(title or "")
        self.note_text = note if isinstance(note, str) else ""
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._hover = Spring(0, 520, 1.0, 0.02)
        self._timer = QtCore.QTimer(self, interval=16, timeout=self._tick)
        box = QtWidgets.QWidget()
        box.setFixedWidth(CTRL_W)
        box.setLayout(hbox(None, control))
        head = hbox(Label(title, 13, W.Medium) if title else None, None, box, spacing=10)
        if note:
            if isinstance(note, QtWidgets.QWidget):
                sub = note                       # 动态状态标签（账户、当前服务…）要常显
            else:
                sub = Label(note, 10.5, level=3)         # 不 wrap：单行省略
                sub.setToolTip(note)
            self.setLayout(vbox(head, sub, spacing=3))
        else:
            self.setLayout(head)
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(6, 5, 6, 5)
        self._hook_theme()

    def _tick(self):
        self._hover.step(0.016)
        self.update()
        if self._hover.rest:
            self._timer.stop()

    def enterEvent(self, e):
        self._hover.to(1.0)
        self._timer.start()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.to(0.0)
        self._timer.start()
        super().leaveEvent(e)

    def paintEvent(self, e):
        a = self._hover.x
        if a <= 0.02:
            return
        p = painter(self)
        p.setPen(Qt.PenStyle.NoPen)
        c = theme.hover()
        c.setAlphaF(min(1.0, c.alphaF() * a))
        p.setBrush(c)
        p.drawRoundedRect(QtCore.QRectF(self.rect()), 10, 10)

    @property
    def match_text(self) -> str:
        """搜索用的匹配串：标题 + 说明，小写。每行现算一次，别缓存 ——
        说明里常带动态读数（当前账户、当前服务），缓存会搜到旧内容。"""
        return f"{self.title_text} {self.note_text}".lower()


def _autostart_api():
    try:
        from ...core.autostart import autostart_enabled, set_autostart
        return autostart_enabled, set_autostart
    except Exception:  # noqa: BLE001
        return None, None


# 分组：(key, glyph, 标题)。一条目一屏，左栏就是目录。
#
# 切分的判据是「一件事」而不是「一个包」：早先把翻译、天气、邮箱、飞书、Agent、
# 插件全塞进「服务」，实测那一页 1967px（约 6 屏），找「毛玻璃帧率」得先猜它在
# 「高级」。现在收邮件的只去「邮箱」，改翻译的只去「翻译」。
# 10 项 × 32px = 324px，仍然装得进 380 高的岛。
GROUPS = [
    ("look", G.EYE, "外观"),
    ("feel", G.SLIDERS, "交互"),
    ("living", G.PULSE, "活岛"),
    ("trans", G.TRANSLATE, "翻译"),
    ("service", G.BOLT, "服务"),
    ("mail", G.MAIL, "邮箱"),
    ("feishu", G.SEND, "飞书"),
    ("msg", G.BELL, "消息"),
    ("tools", G.SNIP, "工具"),
    ("sys", G.GEAR, "系统"),
]
GROUP_TITLE = {k: t for k, _g, t in GROUPS}


class SettingsPage(Page):
    key, glyph, title, height = "cfg", G.GEAR, "设置", 380

    def __init__(self, ctx):
        super().__init__(ctx)
        self._building = True
        self.state = Label("", 10.5, level=3)
        self._flash = QtCore.QTimer(self, singleShot=True, interval=2600,
                                    timeout=lambda: self.state.setText(""))

        self._cards = {}                  # group_key → [Card]，按构建顺序
        self._wraps = {}                  # group_key → 整组容器
        self._heads = {}                  # group_key → GroupHead
        self._current = GROUPS[0][0]
        self._query = ""
        # 搜索期间被我们改过可见性的行：退出搜索要逐条回滚，不能一律 True
        self._flipped_off = set()         # 我们藏起来的
        self._flipped_on = set()          # 我们翻出来的
        for rows in (self._appearance(), self._living(), self._services(), self._advanced()):
            for gkey, card in rows:
                self._cards.setdefault(gkey, []).append(card)

        open_cfg = IconButton(G.OPEN, 28, 12, "打开 config.json")
        open_cfg.clicked.connect(self._open_file)

        self.search = LineEdit("搜索设置项")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.show_hits)
        self.search.focus_wanted.connect(self.want_focus)

        self.rail = GroupRail(GROUPS)
        self.rail.picked.connect(self.show_group)

        self.scroller = self._assemble()
        self._sync_counts()

        self._empty = Label("没有匹配的设置项", 11.5, level=3,
                            align=Qt.AlignmentFlag.AlignCenter)
        self._empty.setVisible(False)

        # 左栏是定高的窄条，塞进一个顶部对齐的容器里，否则 hbox 会把它竖直居中，
        # 一屏 7 项就吊在中间看着像漂着。
        rail_box = QtWidgets.QWidget()
        rail_box.setFixedWidth(RAIL_W)
        rail_box.setLayout(vbox(self.rail, None, spacing=0))

        top = hbox(self.search, None, self.state, open_cfg, spacing=8)
        body = hbox(rail_box, (self.scroller, 1), spacing=10)
        self.setLayout(vbox(top, body, (self._empty, 0), spacing=8))
        self._building = False
        self.show_group(GROUPS[0][0])

    # ------------------------------------------------------- 分区 / 搜索
    def show_group(self, key: str):
        """只显示一组。整页铺开有 3400 px（约 10 屏），一屏一组才是「好找」。"""
        if self._query:                      # 从搜索态点左栏 = 退出搜索
            self.search.blockSignals(True)
            self.search.setText("")
            self.search.blockSignals(False)
        self._end_search()
        self._current = key
        for gkey, wrap in self._wraps.items():
            wrap.setVisible(gkey == key)
        for head in self._heads.values():
            head.setVisible(False)          # 分区态左栏已高亮，组头是重复的信息
        self._empty.setVisible(False)
        self.scroller.verticalScrollBar().setValue(0)
        self.rail.set_current(key)
        self._sync_counts()

    def _end_search(self):
        """把搜索改动过的可见性逐条撤回。

        只回滚「自己动过的那几条」，别一律 setVisible(True)：活岛那几行本来就被
        父开关藏着（`sync_children`），一律翻出来会露一堆无效项。
        """
        self._end_search_keep()
        self._query = ""

    def _rows_of(self, card: "Card") -> list:
        """这张卡里参与「搜索 / 计数」的行。

        自定义渐变编辑区在非 custom 主题下整块藏着（`_sync_custom_box`），里面的
        「渐变起点 / 起点透明度」这时一个都看不见，所以不算可搜——否则搜「透明度」
        会给出一张主题卡，而卡里压根没有可见的命中行。
        """
        box = getattr(self, "_custom_box_widget", None)
        out = []
        for r in _own_rows(card):
            if box is not None and box.isHidden() and box.isAncestorOf(r):
                continue
            out.append(r)
        return out

    def show_hits(self, text: str):
        """搜索态：跨组铺平，命中一行就保留整张卡。

        卡片粒度而不是行粒度：一张卡里的项是配套用的（飞书那张要有 App ID、
        App Secret 和「去授权」才配得完），只留命中的那一行等于把配置拆残。
        """
        q = str(text or "").strip().lower()
        if not q:
            self.show_group(self._current)
            return
        self._end_search_keep()
        self._query = q
        hit = 0
        for cards in self._cards.values():
            for card in cards:
                rows = self._rows_of(card)
                alive = any(q in r.match_text for r in rows)
                for r in rows:
                    if alive:
                        if r.isHidden():
                            self._flipped_on.add(r)
                            r.setVisible(True)
                    elif not r.isHidden():
                        self._flipped_off.add(r)
                        r.setVisible(False)
                card.setVisible(alive)
                if alive:
                    hit += len(rows)
        for key, cards in self._cards.items():
            wrap = self._wraps.get(key)
            if wrap is None:
                continue
            alive = any(not c.isHidden() for c in cards)
            wrap.setVisible(alive)
            head = self._heads.get(key)
            if head is not None:
                head.setVisible(alive)   # 搜索结果跨组铺平，没有组头就分不清哪张是哪家的
        self.scroller.verticalScrollBar().setValue(0)
        self._empty.setVisible(hit == 0)
        self._sync_counts()
        for key, wrap in self._wraps.items():
            if not wrap.isHidden():
                self.rail.set_current(key)
                break

    def _end_search_keep(self):
        """撤回上一次搜索改过的可见性，但保留 _query 交由调用方覆写。

        卡片一律恢复可见：卡本身没有「该藏着」的语义，隐藏它的只有搜索。
        """
        for r in self._flipped_off:
            r.setVisible(True)
        for r in self._flipped_on:
            r.setVisible(False)
        self._flipped_off.clear()
        self._flipped_on.clear()
        for cards in self._cards.values():
            for card in cards:
                if card.isHidden():
                    card.setVisible(True)

    # ---------------------------------------------------------------- 工具
    def _open_file(self):
        try:
            os.startfile(str(CONFIG_PATH))  # noqa: S606
        except OSError as e:
            self.state.setText(str(e))

    def _assemble(self) -> ScrollArea:
        """把卡片按 GROUPS 顺序切成组，每组一个容器（组头 + 若干卡）。

        一屏只显示一组，所以这里不做「长列表 + 锚点跳转」那套：直接按组显隐，
        切换时滚动位置本来就是 0，不需要额外的定位逻辑。
        """
        sc = ScrollArea()
        inner = QtWidgets.QVBoxLayout(sc.inner)
        inner.setContentsMargins(0, 0, 6, 0)
        inner.setSpacing(14)
        for key, glyph, gtitle in GROUPS:
            cards = self._cards.get(key) or []
            if not cards:
                continue
            head = GroupHead(glyph, gtitle)
            self._heads[key] = head
            wrap = QtWidgets.QWidget()
            lay = QtWidgets.QVBoxLayout(wrap)
            lay.setContentsMargins(0, 2, 0, 0)
            lay.setSpacing(12)
            lay.addWidget(head)
            for card in cards:
                lay.addWidget(card)
            lay.addStretch(1)
            wrap.setProperty("group_key", key)
            self._wraps[key] = wrap
            inner.addWidget(wrap)
        return sc

    def _sync_counts(self):
        """组头右边的「N 项」按当前是否命中算。

        数的范围与搜索一致（`_rows_of`）：自定义渐变编辑区收起时嵌套区那几行不算，
        否则「外观」会显示 10 项，而屏幕上只看得见 4 项。
        不能用 `isHidden()` 数：父容器藏起来时子控件的 `isHidden()` 仍是 False。
        """
        q = self._query
        for key, head in self._heads.items():
            n = 0
            for card in self._cards.get(key) or []:
                for r in self._rows_of(card):
                    if not q or q in r.match_text:
                        n += 1
            head.set_count(n)

    def _card(self, group: str, heading: str, *rows) -> Card:
        card = Card(radius=16)
        card.setProperty("group_key", group)
        lay = QtWidgets.QVBoxLayout(card)
        lay.setContentsMargins(8, 9, 8, 11)
        lay.setSpacing(2)
        if heading:
            head = QtWidgets.QWidget()
            head.setLayout(hbox(Label(heading, 11.5, W.DemiBold, level=2), None,
                                spacing=0, margins=(6, 0, 6, 0)))
            lay.addWidget(head)
            lay.addSpacing(2)
        for r in rows:
            if r is None:
                continue
            if isinstance(r, Label):
                # 裸说明文字跟 Row 的标题对齐（Row 自己还有 6 px 内边距），
                # 否则卡片底注会比上面的标题左移 6 px，看着像没对齐。
                box = QtWidgets.QWidget()
                box.setLayout(hbox(r, None, spacing=0, margins=(6, 2, 6, 2)))
                lay.addWidget(box)
            else:
                lay.addWidget(r)
        # 嵌套卡片（自定义渐变编辑区）里的行也要认领这组，否则「N 项」和搜索都漏
        for r in card.findChildren(Row):
            r.setProperty("group_key", group)
        return card

    def _applied(self, text: str):
        if self._building:
            return
        self.state.setText(text)
        self._flash.start()

    def _name(self, key: str) -> str:
        """状态栏里显示中文名，而不是 config.json 里的键路径。"""
        return KEY_NAMES.get(key, key.split(".")[-1])

    def _choice(self, key: str, options: list, apply=None, width: int = CTRL_W) -> Segmented:
        values = [v for _, v in options]
        cur = cfg.get(key)
        seg = Segmented([t for t, _ in options])
        seg.setFixedWidth(width)
        seg.set_index(values.index(cur) if cur in values else 0)

        def on_changed(i: int):
            value = values[i]
            cfg.set(key, value)
            if apply:
                apply(value)
            self._applied(f"{self._name(key)} → {options[i][0]}")
        seg.changed.connect(on_changed)
        return seg

    def _combo(self, key: str, options: list, apply=None, width: int = CTRL_W,
               normalize=None) -> Combo:
        values = [v for _, v in options]
        raw = cfg.get(key)
        cur = normalize(raw) if normalize else raw
        if normalize and cur != raw:
            cfg.set(key, cur)       # 配置里写了别名/已废弃的值，顺手收敛成标准值
        cb = Combo([t for t, _ in options], width=width)
        cb.set_index(values.index(cur) if cur in values else 0)

        def on_changed(i: int):
            value = values[i]
            cfg.set(key, value)
            if apply:
                apply(value)
            self._applied(f"{self._name(key)} → {options[i][0]}")
        cb.changed.connect(on_changed)
        return cb

    def _sync_trans(self, _=None):
        page = (getattr(self.ctx, "pages", None) or {}).get("trans")
        if page is not None:
            if hasattr(page, "_sync_langs"):
                page._sync_langs()
            if hasattr(page, "_sync_models"):
                page._sync_models()

    def _sync_dir_ui(self):
        """把「翻译方向」两个下拉按配置回填；翻译页改了语言时由它回调。"""
        for cb, key, opts in ((getattr(self, "_dir_from", None), "translate.from",
                               [(l.name, l.code) for l in langs.LANGS]),
                              (getattr(self, "_dir_to", None), "translate.to",
                               [(l.name, l.code) for l in langs.LANGS if l.code != langs.AUTO])):
            if cb is None:
                continue
            cur = langs.normalize(cfg.get(key), langs.AUTO if key == "translate.from" else "")
            codes = [c for _, c in opts]
            cb.set_index(codes.index(cur) if cur in codes else 0)

    def _switch(self, key: str, apply=None, invert: bool = False) -> Switch:
        sw = Switch(bool(cfg.get(key)) != invert)

        def on_toggled(on: bool):
            cfg.set(key, (not on) if invert else on)
            if apply:
                apply((not on) if invert else on)
            self._applied(f"{self._name(key)}已{'开启' if on else '关闭'}")
        sw.toggled.connect(on_toggled)
        return sw

    def _text(self, key: str, placeholder: str = "", width: int = CTRL_W, secret: bool = False,
              apply=None) -> LineEdit:
        ed = LineEdit(placeholder)
        ed.setFixedWidth(width)
        ed.setText(str(cfg.get(key) or ""))
        if secret:
            ed.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        ed.focus_wanted.connect(self.want_focus)

        def commit():
            value = ed.text().strip()
            if value == str(cfg.get(key) or ""):
                return
            cfg.set(key, value)
            if apply:
                apply(value)
            self._applied(f"{self._name(key)}已保存")
        ed.editingFinished.connect(commit)
        return ed

    def _num(self, key: str, lo: int, hi: int, width: int = 72, apply=None) -> LineEdit:
        ed = LineEdit("")
        ed.setFixedWidth(width)
        ed.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cur = cfg.get(key)
        ed.setText(str(lo if cur is None else cur))
        ed.focus_wanted.connect(self.want_focus)

        def commit():
            try:
                v = int(round(float(ed.text().strip())))
            except ValueError:
                v = int(cfg.get(key, lo))
            v = int(clamp(v, lo, hi))
            ed.setText(str(v))
            if v != cfg.get(key):
                cfg.set(key, v)
                if apply:
                    apply(v)
                self._applied(f"{self._name(key)} → {v}")
        ed.editingFinished.connect(commit)
        return ed

    # ---------------------------------------------------------------- 外观
    def _set_theme(self, mode: str):
        """切换配色。选到「自定义」时多走一步：把当前那档的渐变抓过来当起点，
        否则用户看到的还是天空那套，会以为「选自定义没反应」。"""
        if cfg.get("island.theme") != mode:
            cfg.set("island.theme", mode)     # 直接从代码调过来时也保证配置一致
        if mode == "custom" and not custom_palette_raw():
            prev = theme.pal_name if theme.pal_name in [k for k, _ in THEME_NAMES] else "sky"
            if prev not in ("sky", "twilight", "aurora", "coral"):
                prev = "sky"
            tint, tint2 = preset_gradient(prev)
            save_custom_palette({"tint": tint, "tint2": tint2})
        theme.set_mode(mode)
        self._custom_box_update()
        self._custom_box_widget.setVisible(mode == "custom")
        if self.island:
            self.island.update()

    def _custom_box(self) -> QtWidgets.QWidget:
        """「自定义」渐变的编辑区：两端色块 + 透明度滑杆 + 预设起步 + 恢复默认。

        只在 island.theme == "custom" 时显示；其余档位显示出来也没法生效，
        反而让人以为改了别的配色。
        """
        self._sw1 = Swatch("渐变起点", height=34)
        self._sw2 = Swatch("渐变终点", height=34)
        self._sw1.setFixedWidth(CTRL_W)
        self._sw2.setFixedWidth(CTRL_W)
        self._sw1.clicked.connect(lambda: self._pick_custom_color("tint"))
        self._sw2.clicked.connect(lambda: self._pick_custom_color("tint2"))

        # 呼吸灯光：底边光带的颜色，默认跟渐变起点（G6.0 §6.5 用户需求）
        self._swglow = Swatch("呼吸灯光", height=30)
        self._swglow.setFixedWidth(CTRL_W)
        self._swglow.clicked.connect(self._pick_glow_color)

        self._bar = GradientBar(height=34)

        self._a1 = Slider(G.EYE, height=28)
        self._a2 = Slider(G.EYE, height=28)
        self._a1.setFixedWidth(CTRL_W)
        self._a2.setFixedWidth(CTRL_W)
        # 滑杆只要拖动就即时生效；released 再落一次盘，避免拖动过程写几百次配置
        self._a1.moved.connect(self._apply_custom_alpha)
        self._a2.moved.connect(self._apply_custom_alpha)
        self._a1.released.connect(lambda _v: self._save_custom_alpha())
        self._a2.released.connect(lambda _v: self._save_custom_alpha())

        presets = Combo([PRESET_KEEP] + [name for _key, name in GRADIENT_PRESETS],
                        width=CTRL_W)
        presets.setToolTip("把某档内置配色的渐变抓过来当起点")
        self._presets = presets
        presets.changed.connect(self._use_preset)

        reset = PillButton("恢复默认", G.UNDO, height=30)
        reset.setFixedWidth(CTRL_W)
        reset.clicked.connect(self._reset_custom)

        self._custom_body = QtWidgets.QWidget()
        self._custom_body.setLayout(vbox(
            Row("渐变起点", self._sw1, "胶囊左上是这个颜色；点色块打开取色器"),
            Row("起点透明度", self._a1),
            Row("渐变终点", self._sw2, "右下方向过渡到它"),
            Row("终点透明度", self._a2),
            Row("呼吸灯光", self._swglow, "收起时底边呼吸光带的颜色；不设置就跟渐变起点"),
            Row("从预设起步", presets),
            Row("恢复默认", reset, "清掉所有自定义值，回到内置默认渐变"),
            self._bar,
            spacing=2))

        box = QtWidgets.QWidget()
        box.setLayout(vbox(Label("自定义渐变", 11.5, W.DemiBold, level=2),
                           Label("调整的是胶囊毛玻璃的整条渐变；文字与卡片会自动按亮度配深浅", 10.5,
                                 level=3, wrap=True),
                           self._custom_body, spacing=4))
        self._custom_box_widget = box
        self._custom_box_update()
        self._sync_custom_box()
        return box

    def _sync_custom_box(self):
        """自定义编辑区只在这一档里露出来；顺手把色块刷成当前生效的值。"""
        if not hasattr(self, "_custom_box_widget"):
            return
        on = cfg.get("island.theme") == "custom"
        self._custom_box_widget.setVisible(on)
        if on:
            self._custom_box_update()

    def _custom_box_update(self):
        """把 theme 当前生效的渐变刷回控件（改主题 / 载入配置后调一次）。"""
        if not hasattr(self, "_sw1"):
            return
        c1, c2 = theme.tint(), theme.tint2()
        self._sw1.set_color(c1)
        self._sw2.set_color(c2)
        self._bar.set_colors(c1, c2)
        self._swglow.set_color(theme.glow())
        self._a1.label = f"{c1.alpha()}"
        self._a2.label = f"{c2.alpha()}"
        self._a1.set_value(c1.alpha() / 255.0, animate=False)
        self._a2.set_value(c2.alpha() / 255.0, animate=False)
        # 下拉框得跟着当前渐变走：与某一档预设完全一致就选中它，否则回到「自定义」
        self._presets.set_index(self._preset_index(c1, c2), emit=False)

    @staticmethod
    def _preset_index(c1: QtGui.QColor, c2: QtGui.QColor) -> int:
        """当前渐变匹配第几档预设；都不匹配返回 0（「自定义」那一项）。"""
        now = (c1.red(), c1.green(), c1.blue(), c1.alpha(),
               c2.red(), c2.green(), c2.blue(), c2.alpha())
        for i, (key, _label) in enumerate(GRADIENT_PRESETS, start=1):
            a, b = preset_gradient(key)
            if tuple(a) + tuple(b) == now:
                return i
        return 0

    def _pick_custom_color(self, key: str):
        """打开取色器。岛的对话框惯例：按住展开态、置顶、主题化的非原生色板。"""
        from .home import topmost

        cur = theme.tint() if key == "tint" else theme.tint2()
        dlg = QtWidgets.QColorDialog(cur, None)
        dlg.setOption(QtWidgets.QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        dlg.setOption(QtWidgets.QColorDialog.ColorDialogOption.ShowAlphaChannel, True)
        dlg.setWindowTitle("渐变起点" if key == "tint" else "渐变终点")
        topmost(dlg)
        isl = self.island
        if isl:
            isl.locks.add("dlg")
        try:
            ok = dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted
            picked = dlg.currentColor()
        finally:
            dlg.deleteLater()
            if isl:
                isl.locks.discard("dlg")
        if not ok or not picked.isValid():
            return
        c = QtGui.QColor(picked)
        self._write_gradient(key, [c.red(), c.green(), c.blue(), c.alpha()])
        self._applied(f"{'渐变起点' if key == 'tint' else '渐变终点'} → "
                      f"{c.name().upper()} · {c.alpha()}")

    def _pick_glow_color(self):
        """呼吸灯光取色器：只挑颜色不带透明度（呼吸时 alpha 由光带自己算）。"""
        from .home import topmost

        dlg = QtWidgets.QColorDialog(theme.glow(), None)
        dlg.setOption(QtWidgets.QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        dlg.setWindowTitle("呼吸灯光")
        topmost(dlg)
        isl = self.island
        if isl:
            isl.locks.add("dlg")
        try:
            ok = dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted
            picked = dlg.currentColor()
        finally:
            dlg.deleteLater()
            if isl:
                isl.locks.discard("dlg")
        if not ok or not picked.isValid():
            return
        c = QtGui.QColor(picked)
        save_custom_palette({"glow": [c.red(), c.green(), c.blue()]})
        self._custom_box_update()
        if self.island:
            self.island.update()
        self._applied(f"呼吸灯光 → {c.name().upper()}")

    def _apply_custom_alpha(self):
        """滑杆拖动中：只改内存里的色板并重绘，不写盘。

        `theme.pal` 在非自定义档上直接就是 `PALETTES` 里那个模块级字典，
        往里写会污染内置配色。编辑区只在这一档可见，但还是守住这一条。
        """
        if not hasattr(self, "_sw1") or theme.pal_name != "custom":
            return
        a1 = round(self._a1.shown.x * 255)
        a2 = round(self._a2.shown.x * 255)
        c1 = QtGui.QColor(self._sw1.color)
        c2 = QtGui.QColor(self._sw2.color)
        c1.setAlpha(a1)
        c2.setAlpha(a2)
        self._sw1.set_color(c1)
        self._sw2.set_color(c2)
        self._bar.set_colors(c1, c2)
        theme.pal["tint"] = [c1.red(), c1.green(), c1.blue(), a1]
        theme.pal["tint2"] = [c2.red(), c2.green(), c2.blue(), a2]
        theme.changed.emit()
        if self.island:
            self.island.update()

    def _save_custom_alpha(self):
        if not hasattr(self, "_sw1"):
            return
        c1 = self._sw1.color
        c2 = self._sw2.color
        save_custom_palette({"tint": [c1.red(), c1.green(), c1.blue(), c1.alpha()],
                             "tint2": [c2.red(), c2.green(), c2.blue(), c2.alpha()]})
        self._applied(f"透明度 → {c1.alpha()} / {c2.alpha()}")

    def _write_gradient(self, key: str, rgba: list):
        other = "tint2" if key == "tint" else "tint"
        c = theme.tint() if other == "tint" else theme.tint2()
        patch = {key: rgba}
        if not custom_palette_raw().get(other):
            # 只改了一端时另一端也得钉住，否则换主题后再回来会漂
            patch[other] = [c.red(), c.green(), c.blue(), c.alpha()]
        save_custom_palette(patch)
        self._custom_box_update()
        if self.island:
            self.island.update()

    def _use_preset(self, i: int):
        if i == 0:                       # 「自定义」：保持现状，只是别被下拉框改回预设
            return
        vals = [k for k, _ in GRADIENT_PRESETS]
        if not (0 <= i - 1 < len(vals)):
            return
        tint, tint2 = preset_gradient(vals[i - 1])
        save_custom_palette({"tint": tint, "tint2": tint2})
        self._custom_box_update()
        if self.island:
            self.island.update()
        self._applied(f"渐变 → {GRADIENT_PRESETS[i - 1][1]}")

    def _reset_custom(self):
        reset_custom_palette()
        self._custom_box_update()
        if self.island:
            self.island.update()
        self._applied("渐变 → 内置默认")

    def _appearance(self) -> list:
        themes = [(SHORT_THEME.get(k, k), k) for k, _ in THEME_NAMES]
        form_seg = self._choice(
            "island.form",
            FORM_CHOICES,
            lambda v: self.island and self.island.set_form(v))
        form_vals = [v for _, v in FORM_CHOICES]
        if self.island is not None and hasattr(self.island, "form_changed"):
            def _sync_form(val: str, seg=form_seg, vals=form_vals):
                if val in vals:
                    seg.set_index(vals.index(val))
            self.island.form_changed.connect(_sync_form)

        t = self._card(
            "look",
            "主题",
            Row("浮窗形态", form_seg,
                "顶边胶囊 = 经典吸附灵动岛；液态玻璃灵 = 任务栏 Q 弹桌宠，悬停展开、全屏自动贴边躲藏；浮游幽灵 = 棱镜装甲悬浮伴侣"),
            Row("配色", self._combo("island.theme", themes, self._set_theme),
                "跟随 = 按身后画面亮度自动换深浅；选「自定义」可在下方调渐变"),
            self._custom_box(),
            Row("展开方式", self._choice(
                "island.expand_mode",
                [("悬停", "hover"), ("常驻", "always"), ("长关", "never")],
                lambda v: self.island and self.island.set_expand_mode(v)),
                "长关 = 悬停与单击都不展开"),
            Row("收起态", self._choice(
                "island.compact_view",
                [("时钟", "clock"), ("形象", "pet"), ("音乐", "music")],
                lambda v: self.island and self.island.compact.set_view(v))),
            Row("切页过渡", self._choice(
                "island.page_transition",
                [("溶解", "dissolve"), ("推移", "push"), ("玻璃沉浮", "glass"), ("硬切", "cut")]),
                "溶解 = 旧页淡出新页透出；玻璃沉浮 = 旧页沉入玻璃再浮起；硬切 = 无动画"),
            Row("自动轮换", self._choice(
                "island.auto_cycle_s",
                [("不轮换", 0), ("30 秒", 30), ("60 秒", 60), ("2 分钟", 120)]),
                "时钟与形象交替；改完需重启生效"),
            Row("呼吸灯", self._switch("island.glow",
                                      lambda v: self.island and self.island.update()),
                "收起态远侧边缘的呼吸光带；颜色跟配色走，自定义档可单独改色"))

        b = self._card(
            "feel",
            "行为",
            Row("位置固定", self._choice(
                "island.position",
                [("自由", "free"), ("中上", "top"), ("中下", "bottom"),
                 ("中左", "left"), ("中右", "right")],
                lambda v: self.island and self.island.set_position_preset(v)),
                "自由 = 可以拖到任意位置；选其余四项则钉在那条边的正中，不能再拖动"),
            Row("全屏时隐藏", self._switch("island.hide_fullscreen"),
                "游戏 / 视频全屏时把它藏起来"),
            Row("出现在截图里", self._switch("island.exclude_from_capture", invert=True),
                "关掉则截图、录屏中都看不到它"),
            Row("鼠标穿透", self._switch("island.passthrough",
                                     lambda v: self.island and self.island.set_passthrough(v)),
                "开启后只有右键能点中它"),
            Row("收起时留细边", self._switch("island.edge_strip",
                                      lambda v: self.island and self.island.set_edge_strip(v)),
                "在屏幕边缘留 4 像素的窄条，方便找回"))
        return [("look", t), ("feel", b)]

    # ------------------------------------------------------------ 活岛
    def _living(self) -> QtWidgets.QWidget:
        """活岛效果。关掉总开关会立刻停掉前台分类轮询并把形变/染色归零，
        不是只把界面藏起来（规范 §6）。子开关随父开关显隐（2026-12-08 反馈）：
        「启用」是其余全部行的父；「生命感」是 Agent 影响 / 减少动态的父；
        「Agent 事件影响」是「影响强度」的父。"""
        from ..living import apply_living_cfg

        def apply(v: bool):
            living = getattr(self.ctx, "living", None)
            if living is not None:
                apply_living_cfg(living)
            rest = getattr(self.ctx, "rest", None)
            if rest is not None:
                rest.reload()
            host = getattr(self.ctx, "life_host", None)
            if host is not None:
                host.reload()
            if self.island:
                self.island.update()
            sync_children()

        row_enable = Row("启用", self._switch("island.living.enabled", apply),
                         "关掉后前台分类、形变、染色、可吞噬全部停止，占用回到原来的基线")
        row_morph = Row("形态记忆", self._switch("island.living.morph", apply),
                        "IDE / 终端前台时略变细长并显示运行中的 Agent 数量；全屏时压成细边")
        row_visual = Row("活视觉", self._switch("island.living.visual", apply),
                         "播放音乐时用专辑封面主色给毛玻璃染色（只影响底色，文字仍按主题取色）")
        row_absorb = Row("可吞噬", self._switch("island.living.absorb", apply),
                         "拖进来的文字 / 图片 / 快捷方式会被「吃掉」并转成对应动作")
        row_browser = Row("浏览器避让", self._switch("island.living.browser_strip", apply),
                          "岛贴在顶边且前台是浏览器时，自动压成 4px 细边避免遮挡页签（来消息仍会短暂探出）")
        row_rest = Row("休息提醒", self._switch("island.living.rest.enabled", apply),
                       "连续工作 50 分钟后用气泡和小形象表情提醒起来走走（离开 5 分钟自动重新计时）")
        row_life = Row("生命感", self._switch("island.living.life.enabled", apply),
                       "通知、邮件、切歌、Agent 完成等事件喂给本地内核，偶尔眨眼、好奇、打哈欠（默认关）")
        row_agent = Row("Agent 事件影响", self._switch("island.living.life.agent_influence", apply),
                        "Agent 说完一轮 / 出错等事实是否喂给生命内核（要生命感开着才生效）；关掉后守望气泡与收起态计数照常")

        # 强度滑杆（G4 完成门「开关和强度」）：只缩放 Agent 事件的情绪轻重，
        # 事实与节奏语义不变。宿主每次喂事件现读，拖完下一个事件立即生效。
        strength = Slider(G.SPEED, height=28)
        strength.setFixedWidth(150)

        def _pct(v) -> str:
            try:
                v = max(0.0, min(1.0, float(v)))
            except (TypeError, ValueError):
                v = 1.0
            return f"{round(v * 100)}%"

        cur = cfg.get("island.living.life.agent_strength", 1.0)
        try:
            cur = max(0.0, min(1.0, float(cur)))
        except (TypeError, ValueError):
            cur = 1.0
        strength.set_value(cur, animate=False)
        lbl = Label(_pct(cur), 10.5, level=3)
        strength.moved.connect(lambda v: lbl.setText(_pct(v)))
        strength.released.connect(
            lambda v: (cfg.set("island.living.life.agent_strength",
                               round(max(0.0, min(1.0, float(v))), 3)),
                       lbl.setText(_pct(v))))
        sw = QtWidgets.QWidget()
        sw.setLayout(hbox(strength, lbl, spacing=6))
        row_agent_s = Row("影响强度", sw,
                          "Agent 事件对情绪的轻重（100% 是现在的默认观感，0% 等于安静）；事实与节奏不受影响")

        row_motion = Row("减少动态", self._switch("island.living.life.reduce_motion", apply),
                         "消息到达直接显示，不播「先察觉再拉出」的牵引动画（表情与自主行为不受影响）")
        row_debug = Row("调试角标", self._switch("island.living.debug", apply),
                        "在收起态角上显示当前状态与前台分类；同时停用全屏细边，方便观察")
        rows = (row_enable, row_morph, row_visual, row_absorb, row_browser, row_rest,
                row_life, row_agent, row_agent_s, row_motion, row_debug)

        def sync_children():
            base = bool(cfg.get("island.living.enabled"))
            life = base and bool(cfg.get("island.living.life.enabled"))
            for w in (row_morph, row_visual, row_absorb, row_browser, row_rest, row_life,
                      row_debug):
                w.setVisible(base)
            row_agent.setVisible(life)
            row_motion.setVisible(life)
            row_agent_s.setVisible(life and bool(cfg.get("island.living.life.agent_influence")))

        sync_children()
        return [("living", self._card("living", "活岛效果", *rows))]

    # ---------------------------------------------------------------- 服务
    def _services(self) -> list:
        from ...services.translate import provider as current_provider

        def label_of(key: str) -> str:
            return {"deepseek": "DeepSeek", "youdao": "有道智云"}.get(key, key)

        test = PillButton("测试连接", G.BOLT, height=26)
        test.clicked.connect(self._test)
        self._prov_note = Label(f"当前：{label_of(current_provider())}", 10.5, level=3)

        # 语言方向：翻译与实时字幕共用。auto 只允许作为源语言。
        auto = langs.AUTO
        def as_code(v):
            return langs.normalize(v, auto)

        src_langs = [(l.name, l.code) for l in langs.LANGS]
        dst_langs = [(l.name, l.code) for l in langs.LANGS if l.code != auto]
        self._dir_from = self._combo("translate.from", src_langs, self._sync_trans, width=104,
                                    normalize=as_code)
        self._dir_to = self._combo("translate.to", dst_langs, self._sync_trans, width=104,
                                   normalize=as_code)
        dir_w = QtWidgets.QWidget()
        dir_w.setLayout(hbox(self._dir_from, Label("→", 12, level=3), self._dir_to, spacing=4))

        def sync_model(model_id):
            model = live_models.resolve(model_id)
            src = langs.normalize(cfg.get("translate.from"), auto)
            cover = ("全语言" if "*" in model.languages
                     else "、".join(langs.name(c) for c in model.languages))
            if live_models.supports(model, src):
                note = f"识别 {langs.name(src)}；{cover}，{model.size_mb}MB"
            else:
                note = (f"识别 {langs.name(src)}；但「{model.name}」只认 {cover}"
                        f"——请换模型，或把源语言改成它支持的语言")
            self._model_note.setText(note)
            self._sync_trans()

        self._model_note = Label("", 10.5, level=3, wrap=True)
        model_opts = [(f"{m.name}（{m.size_mb}MB）", m.id) for m in live_models.MODELS.values()]

        # 两家服务的密钥分两页，用上面的滑块切；「服务」那一项改了也一起翻页
        def page_of(*rows) -> QtWidgets.QWidget:
            pg = QtWidgets.QWidget()
            pg.setLayout(vbox(*rows, spacing=9))
            return pg

        ds_page = page_of(
            Row("DeepSeek Key", self._text("translate.api_key", "sk-…", secret=True)),
            Row("DeepSeek 模型", self._text("translate.model", "deepseek-flash")))
        yd_page = page_of(
            Row("有道 app_key", self._text("translate.youdao.app_key", "应用 ID", secret=True),
                "在 ai.youdao.com 建「API」类型应用后获得"),
            Row("有道 app_secret", self._text("translate.youdao.app_secret", "应用密钥", secret=True)),
            Row("有道模式", self._choice(
                "translate.youdao.mode", [("文本翻译", "nmt"), ("大模型", "llm")]),
                "nmt 按字符计费、更快；llm 流式、更通顺"),
            Row("子曰模型", self._choice(
                "translate.youdao.llm_option", [("pro 14B", 0), ("lite 1.5B", 3)])))
        self._prov_tab = Segmented(["DeepSeek 设置", "有道设置"])

        def show_provider_page(i: int):
            ds_page.setVisible(i == 0)
            yd_page.setVisible(i == 1)

        self._prov_tab.changed.connect(show_provider_page)
        show_provider_page(0 if current_provider() != "youdao" else 1)
        self._prov_tab.set_index(0 if current_provider() != "youdao" else 1)

        def sync_provider(_=None):
            page = (getattr(self.ctx, "pages", None) or {}).get("trans")
            if page is not None and hasattr(page, "_sync_provider"):
                page._sync_provider()
            self._prov_note.setText(f"当前：{label_of(current_provider())}")
            which = 0 if current_provider() != "youdao" else 1
            self._prov_tab.set_index(which)
            show_provider_page(which)

        tr = self._card(
            "trans",
            None,
            Row("翻译方向", dir_w, "文本翻译与实时字幕共用；源语言选「自动检测」时按文本判断"),
            Row("识别模型", self._combo("live.asr.model", model_opts, sync_model,
                                        normalize=lambda v: live_models.resolve(v).id), self._model_note),
            Row("服务", self._choice(
                "translate.provider", [("DeepSeek", "deepseek"), ("有道智云", "youdao")],
                sync_provider), self._prov_note),
            self._prov_tab,
            ds_page,
            yd_page,
            Row("", test))
        sync_model(live_models.selected().id)

        w = self._card(
            "service",
            "天气",
            Row("城市", self._text("weather.city", "上海",
                                 apply=lambda v: self.ctx.weather.refresh())),
            Row("OpenWeather Key", self._text("weather.api_key", "留空 = 用免费源", secret=True),
                "留空走 Open-Meteo，填了才用 OpenWeather"),
            Row("刷新间隔", self._num("weather.interval_min", 5, 180), "分钟"))

        mail_note = Label("", 10.5, level=3, wrap=True)

        def sync_mail(_=None):
            try:
                have = self.ctx.mailcheck.account_summary()
            except Exception:  # noqa: BLE001
                have = "未配置"
            mail_note.setText(f"当前账户：{have}")

        def apply_interval(v):
            # 周期只在 mailcheck.start() 里算过一次，改完必须重新 arm，否则要重启才生效
            try:
                self.ctx.mailcheck.rearm()
            except Exception:  # noqa: BLE001
                pass
            sync_mail()

        def norm_provider(v) -> str:
            # 配置里写的是域名 / 旧名字（foxmail、gmail.com…）时收敛成 qq / 163 / gmail
            raw = str(v or "").strip().lower()
            raw = MAIL_ALIASES.get(raw, raw)
            return raw if raw in MAIL_PROVIDERS else "qq"

        def after_accounts():
            # 账户增删改后立刻重排一次检查，不用等下一轮
            try:
                self.ctx.mailcheck.rearm()
            except Exception:  # noqa: BLE001
                pass
            sync_mail()

        accounts = MailAccounts(on_change=after_accounts, on_focus=self.want_focus)
        accounts_head = Label("账户（可同时配多个，QQ / 163 / Gmail 并存）", 12.5, W.Medium)

        mail = self._card(
            "mail",
            "邮件",
            Row("启用", self._switch("mail.enabled", apply=sync_mail),
                "关掉后不再连任何服务器"),
            accounts_head,
            accounts,
            Row("默认类型", self._combo(
                "mail.provider",
                [("QQ 邮箱", "qq"), ("163 邮箱", "163"), ("Gmail", "gmail")],
                normalize=norm_provider),
                "认不出账号域名时按它取服务器与网页版"),
            Row("检查间隔", self._num("mail.interval_s", 30, 3600, apply=apply_interval), "秒"),
            Row("邮箱网址", self._text("mail.webmail", "留空按账户域名自动"),
                "点开邮件时打开的网页，可填自己的企业邮箱"),
            Row("", mail_note))
        sync_mail()

        # ---- 飞书 ----
        fs_note = Label("", 10.5, level=3, wrap=True)

        def sync_feishu(_=None):
            try:
                fs_note.setText(self.ctx.feishu.summary())
            except Exception:  # noqa: BLE001
                fs_note.setText("未启用")

        def apply_feishu(_=None):
            # 间隔 / 开关 / 凭据改了都要重排定时器
            try:
                self.ctx.feishu.rearm()
            except Exception:  # noqa: BLE001
                pass
            sync_feishu()

        auth = PillButton("去授权", G.OPEN, height=26)
        auth.clicked.connect(lambda: (self.ctx.feishu.authorize(), sync_feishu()))

        def apply_cal(_=None):
            cal = getattr(self.ctx, "feishu_calendar", None)
            if cal is not None:
                cal.rearm()
            if self.island:
                self.island._kick()

        feishu = self._card(
            "feishu",
            "飞书",
            Row("启用", self._switch("feishu.enabled", apply=apply_feishu),
                "不装飞书客户端也能收消息；走开放平台的搜索接口，需要授权一次"),
            Row("App ID", self._text("feishu.app_id", "cli_…", apply=apply_feishu),
                "open.feishu.cn 建企业自建应用后，在「凭证与基础信息」里"),
            Row("App Secret", self._text("feishu.app_secret", "应用密钥", secret=True,
                                         apply=apply_feishu)),
            Row("授权", auth, "点开后浏览器会要求你用自己的飞书账号同意一次；"
                             "之后靠 refresh_token 自动续期"),
            Row("检查间隔", self._num("feishu.interval_s", 5, 300, apply=apply_feishu), "秒"),
            Row("跳过我发的", self._switch("feishu.skip_self", apply=apply_feishu)),
            Row("日历条", self._switch("feishu.calendar.enabled", apply=apply_cal),
                "时钟视图旁显示下一场会议与会前倒计时。要在开放平台给应用加「日历」只读权限"
                "并重新授权一次（旧令牌按旧 scope 签发，拿不到日历）"),
            Row("会前提醒", self._num("feishu.calendar.ahead_min", 0, 60, apply=apply_cal),
                "提前多少分钟岛鼓一下；0 = 只显示不提醒"),
            Row("网页版兜底", self._text("notify.open.feishu", "https://xxx.feishu.cn/next/messenger"),
                "装了客户端就打开客户端；没装才开这个网页，留空用官方网页版入口"),
            Row("", fs_note))
        sync_feishu()
        self.ctx.feishu.state_changed.connect(lambda *_: sync_feishu())

        # ---- Agent 守望 ----
        def apply_watch(_=None):
            aw = getattr(self.ctx, "agent_watch", None)
            if aw is not None:
                aw.reload()

        agent_card = self._card(
            "service",
            "Agent",
            Row("守望", self._switch("agent.watch_enabled", apply=apply_watch),
                "会话说完一轮或读取失败时用气泡提醒；收起态显示的运行中数量也来自它"),
            Row("扫描间隔", self._num("agent.watch_interval_s", 30, 3600, apply=apply_watch),
                "秒，下限 30；首轮只记基线，不会把历史会话全弹一遍"))

        # ---- 插件（重启生效；P6 外部插件体验：放哪 / 什么状态 / 为什么没起来） ----
        # plugins.enabled 是列表不是布尔，所以这里用裸 Switch 逐项写，不走 _switch。
        # 卡片结构固定（目录 + 重扫 + 动态列表 + 说明），只有中间那块随扫描重建，
        # 这样重扫不必整页重建，也不会把搜索状态机的引用搅乱。
        def plugin_card():
            pm = getattr(self.ctx, "plugins", None)
            self._plugin_mgr = pm
            rows = []
            for d in (pm.plugin_dirs() if pm is not None else []):
                btn = PillButton("打开", G.OPEN, height=24)
                btn.clicked.connect(lambda _=False, p=d["path"]: self._open_dir(p))
                tail = "" if d["exists"] else "（还没创建）"
                rows.append(Row(d["label"], btn, f"{d['path']}{tail}"))

            scan = PillButton("重新扫描", G.REFRESH, height=24)
            scan.clicked.connect(self._rescan_plugins)
            self._plugin_scan_note = Label("", 10.5, level=3)
            rows.append(Row("", hbox(scan, self._plugin_scan_note, spacing=8)))
            self._plugin_box = QtWidgets.QWidget()
            self._plugin_list = vbox(spacing=2)
            self._plugin_box.setLayout(self._plugin_list)
            rows.append(self._plugin_box)

            card = self._card(
                "service", "插件", *rows,
                Label("开关只写 config.json，不会热加载：任何加载 / 卸载都要重启浮屿。"
                      "状态是当前进程的真实结果——「已启用 · 待重启生效」表示开关已打开、"
                      "还没尝试加载；「当前仍在运行 · 重启后停用」表示开关已关掉，但插件在这个"
                      "进程里还跑着（关开关不会当场卸载）。把插件（.py 文件或带 __init__.py "
                      "的目录）丢进上面的目录，点「重新扫描」只会重新读目录，不会执行插件代码。",
                      10.5, level=3, wrap=True))
            self._fill_plugins()
            return card

        return [("trans", tr), ("service", w), ("mail", mail), ("feishu", feishu),
                ("service", agent_card), ("service", plugin_card())]

    def _test(self):
        self._flash.stop()
        self.state.setText("正在测试…")

        def done(text):
            self.state.setText(str(text))
            self._flash.start()

        def fail(exc):
            self.state.setText(str(exc))
            self._flash.start()
        run_bg(self.ctx.translate.balance, on_done=done, on_error=fail)

    # ---------------------------------------------------------------- 高级
    def _advanced(self) -> list:
        def rehotkey(_=None):
            if self.island is not None:
                self.island.register_hotkeys()
                note = self.island.hotkey_fail_note()
                self._applied("热键已重新注册" if not note
                              else f"热键已重新注册；{note}")

        hk = self._card(
            "sys",
            "热键",
            Row("展开 / 收起", self._text("hotkeys.toggle", "Ctrl+Alt+I", apply=rehotkey)),
            Row("翻译剪贴板", self._text("hotkeys.translate", "Ctrl+Alt+J", apply=rehotkey)),
            Row("剪贴板历史", self._text("hotkeys.clipboard", "Ctrl+Alt+V", apply=rehotkey)),
            Row("截图", self._text("hotkeys.snip", "F1", apply=rehotkey), "留空则关闭截图快捷键"),
            Label("写法如 Ctrl+Alt+I；留空则不注册", 10.5, level=3))

        n = self._card(
            "feel",
            "手感",
            Row("悬停展开延迟", self._num("island.hover_expand_ms", 0, 2000), "毫秒"),
            Row("收起延迟", self._num("island.collapse_delay_ms", 0, 3000), "毫秒"),
            # 「默认 12」是写死的：真默认值在 core/config.py 的 DEFAULTS 里，
            # 两处漂过一次（默认改成 12，说明还写着 30），这里改成不夸数值。
            Row("毛玻璃帧率", self._num("island.blur_fps", 2, 60,
                                   apply=lambda v: self.island and self.island._kick()),
                "越高越顺滑，也越费电"))

        def set_privacy(on: bool):
            try:
                self.ctx.notify.set_privacy(on)
            except Exception:  # noqa: BLE001
                pass

        def set_store(on: bool):
            try:
                if not on:
                    self.ctx.notify.history = []
                self.ctx.notify._save_store()
            except Exception:  # noqa: BLE001
                pass

        nz = self._card(
            "msg",
            "消息",
            Row("隐私模式", self._switch("notify.privacy", apply=set_privacy),
                "开启后不再记录、也不再显示消息正文，只留谁发的；已存的正文会在切换时清除"),
            Row("保存历史", self._switch("notify.store", apply=set_store),
                "关掉则只在内存里留到退出；默认存到 data/messages.json"),
            Row("历史上限", self._num("notify.history_max", 20, 1000), "条"),
            Label("QQ 的正文来自 Windows 通知，需要 QQ 打开「通知显示消息摘要」"
                  "（设置 → 消息通知）；关掉时只能看到谁发的。微信不接入。", 10.5, level=3, wrap=True))

        sn = self._card(
            "tools",
            "截图",
            Row("保存目录", self._text("snip.save_dir", "留空 = data/snips")),
            Row("同时贴图上限", self._num("snip.max_pins", 1, 10), "超出关最旧的"),
            Row("Enter 完成时复制", self._switch("snip.auto_copy"), "关掉则 Enter 直接贴图到屏幕"),
            Row("截完释放内存", self._switch("snip.trim_after_close"), "把工作集还给系统"),
            Label("截图快捷键在上面的「热键」里改", 10.5, level=3))

        cb = self._card(
            "tools",
            "剪贴板",
            Row("保留条数", self._num("clipboard.max", 1, 200), "超出丢最旧的"),
            Label("历史落在 data/clipboard.json；正文不会上传", 10.5, level=3))

        enabled_fn, set_fn = _autostart_api()
        auto = self._autostart_switch(enabled_fn, set_fn) if set_fn else Label("不可用", 12, level=3)
        reload_btn = PillButton("重新加载配置", G.REFRESH, height=28)
        reload_btn.clicked.connect(self._reload)
        other = self._card(
            "sys",
            "其他",
            Row("开机自启", auto, "写入 HKCU\\…\\Run，立即生效"),
            Row("", reload_btn),
            Label("「重新加载配置」会重读 config.json、重建导航与热键", 10.5, level=3))

        self._crash_note = Label("", 10.5, level=3, wrap=True)
        self._sync_crash_note()

        mk = PillButton("打标记", G.PIN, height=26)
        mk.clicked.connect(self._mark)
        open_log = PillButton("打开日志目录", G.OPEN, height=26)
        open_log.clicked.connect(self._open_crash_dir)
        dbg = self._card(
            "sys",
            "崩溃记录",
            Row("", hbox(mk, open_log, spacing=6)),
            self._crash_note,
            Label("每次启动单独一个日志。闪退后看最新那个：末尾时间就是掉线时刻；"
                  "「####」开头的段是 Python 异常栈；"
                  "「Windows fatal exception」是原生崩溃的全线程栈。", 10.5, level=3, wrap=True))
        return [("msg", nz), ("tools", sn), ("tools", cb), ("feel", n), ("sys", hk),
                ("sys", other), ("sys", dbg)]

    # ---------------------------------------------------------------- 崩溃记录
    def _sync_crash_note(self):
        from ...core import crash as _crash
        p = _crash.path()
        if p is None:
            self._crash_note.setText("崩溃记录未启用")
        else:
            self._crash_note.setText(f"本次会话：{p.name}（已运行 {_crash.uptime_text()}）")

    def _mark(self):
        from ...core import crash as _crash
        _crash.note("★ 手动标记：用户此刻看到异常（设置页按钮）")
        self._sync_crash_note()
        self._applied("已写入标记")

    def _open_crash_dir(self):
        import os as _os
        from ...core import crash as _crash
        p = _crash.path()
        target = p.parent if p is not None else (CONFIG_PATH.parent / "data" / "crash")
        try:
            target.mkdir(parents=True, exist_ok=True)
            _os.startfile(str(target))  # noqa: S606
        except OSError as e:
            self.state.setText(str(e))

    # ---------------------------------------------------------------- 插件
    def _open_dir(self, path: str):
        """打开插件目录；不存在就先建出来（`data/plugins` 首次使用是空的）。"""
        target = Path(path)
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))  # noqa: S606
        except OSError as e:
            self.state.setText(f"{target} 打不开：{e}")
            return
        if not target.is_dir():
            return
        self._fill_plugins()          # 刷新插件列表块；目录行是建卡时的静态行，「（还没创建）」要重启后才更新

    def _rescan_plugins(self):
        """只重读目录：不加载、不卸载、不 import 新插件（施工单 P6 §7）。"""
        pm = self._plugin_mgr
        if pm is None:
            return
        try:
            infos = pm.rescan()
        except OSError as e:
            self._plugin_scan_note.setText(f"扫描失败：{e}")
            return
        self._fill_plugins(infos)
        self._plugin_scan_note.setText(f"已重新扫描：发现 {len(infos)} 个插件（未加载）")
        self._applied("插件目录已重新扫描（只更新列表，不加载插件）")

    def _plugin_detail(self, name: str):
        """把单个插件的完整诊断写进本次崩溃日志，列表里只留一句话。"""
        from ...core import crash as _crash
        pm = self._plugin_mgr
        infos = pm.list_all() if pm is not None else []
        info = next((i for i in infos if i["name"] == name), None)
        if info is None:
            return
        report = (pm.reports() if pm is not None else {}).get(name) or {}
        lines = [f"插件 {name} 诊断（设置页按钮）",
                 f"状态：{info['status']} / {info['status_label']}",
                 f"阶段：{info['stage'] or '-'} / {info['stage_label'] or '-'}",
                 f"路径：{info['path']}",
                 f"启用：{info['enabled']}  已加载：{info['loaded']}",
                 f"版本：{info['version'] or '-'}  依赖模式：{info['dependency_mode'] or '-'}",
                 f"元信息问题：{info['manifest_problem'] or '-'}",
                 f"错误摘要：{info['error'] or '-'}"]
        for r in info["dependency_reasons"]:
            lines.append(f"依赖原因：{r}")
        for c in report.get("checks") or []:
            lines.append(f"检查项 {c.get('kind')}/{c.get('name')}："
                         f"{c.get('status')} {c.get('detail')}")
        _crash.note("\n".join(lines))
        self._sync_crash_note()
        self._applied(f"{name} 的诊断已写进崩溃日志（上面「崩溃记录」可打开目录）")

    def _fill_plugins(self, infos: list | None = None):
        """重建插件列表块（卡片本身不动，重扫不必整页重来）。"""
        # 建卡可能早于 ctx.plugins 就绪（页面构造顺序兜底）：填补时再取一次
        pm = self._plugin_mgr = getattr(self.ctx, "plugins", None) or self._plugin_mgr
        while self._plugin_list.count():
            it = self._plugin_list.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        if pm is None:
            self._plugin_list.addWidget(Label("插件管理器未就绪", 10.5, level=2))
            return
        if infos is None:
            infos = pm.list_all()
        if not infos:
            self._plugin_list.addWidget(
                Label("没有发现任何插件。把 .py 文件或带 __init__.py 的目录放进上面两个目录，"
                      "然后点「重新扫描」。", 10.5, level=2, wrap=True))
        for info in infos:
            self._plugin_list.addWidget(self._plugin_row(info))
        skipped = pm.skipped()
        if skipped:
            self._plugin_list.addWidget(
                Label("目录里被忽略的条目（不会当成插件加载）", 11, W.DemiBold, level=2))
            for s in skipped:
                self._plugin_list.addWidget(self._skipped_row(s))

    def _plugin_row(self, info: dict) -> "Row":
        """一行一个插件：标题 + 状态说明 + 需要的按钮 + 开关。

        说明传的是 `Label` 控件而不是字符串：`Row` 对字符串说明一律套 `level=3`，
        而八套色板实测 `text3` 对卡片底最差只有 1.70（ink）/ 1.82（dark）对比度——
        状态词是用户来这里唯一要看的东西，不能是最淡的一档。控件走 `level=2`
        （同一实测最差 2.12），同时手动补 `note_text` 让跨组搜索仍能搜到插件名。
        """
        name = info["name"]
        sw = Switch(bool(info["enabled"]))

        def on_toggled(on, _name=name):
            pm = self._plugin_mgr
            if pm is not None:
                pm.set_enabled(_name, bool(on))
            self._applied(f"插件 {_name} 已{'启用' if on else '停用'}（重启后生效）")
            # 开关只写配置，运行状态不会跟着变——但「已启用 / 当前仍在运行」这行字
            # 必须立刻跟上开关，否则用户以为点了没用。延到下一轮事件循环重建列表：
            # 此刻正站在这个 Switch 的 toggled 里，就地拆掉它自己不安全。
            QtCore.QTimer.singleShot(0, self._fill_plugins)

        sw.toggled.connect(on_toggled)
        text = self._plugin_status_text(info)
        title = f"{info['title']}（{name}）" if info["title"] != name else name
        if info["status"] in ("failed", "blocked_deps", "blocked_meta"):
            # 只有真出问题的插件才给「详情」——写进崩溃日志，列表里不堆多行堆栈。
            btn = PillButton("详情", height=22)
            btn.clicked.connect(lambda _=False, n=name: self._plugin_detail(n))
            control = QtWidgets.QWidget()
            control.setLayout(hbox(btn, sw, spacing=6))
        else:
            control = sw
        line = Label(text, 10.5, level=2, wrap=True)
        line.setToolTip(f"{info['status']}｜{info['path']}")
        row = Row(title, control, line)
        row.note_text = text          # 搜索用：Row 只在 note 是字符串时才填
        return row

    def _plugin_status_text(self, info: dict) -> str:
        """状态一句话：状态词 + 为什么会这样 + 版本 / 依赖模式 / 来源。"""
        bits = [info["status_label"]]
        if info["error"]:
            bits.append(info["error"])
        elif info["manifest_problem"]:
            bits.append(info["manifest_problem"])
        elif info["dependency_reasons"]:
            bits.append("；".join(info["dependency_reasons"]))
        meta = []
        if info["version"]:
            meta.append(f"v{info['version']}")
        if info["dependency_mode"]:
            mode = info["dependency_mode"]
            meta.append(mode if info["dependency_mode_supported"]
                        else f"{mode}（本版本不支持）")
        meta.append("内置" if info["builtin"] else "自写")
        bits.append(" · ".join(meta))
        return "｜".join(bits)

    def _skipped_row(self, entry: dict) -> "Row":
        tag = Label("已忽略", 10.5, level=2)
        return Row(entry["name"], tag, f"{entry['reason']}｜{entry['path']}")

    def _autostart_switch(self, enabled_fn, set_fn) -> Switch:
        """config 是唯一事实来源：开关读 cfg，点一下写 cfg + 注册表，失败就回弹。"""
        from ...core.config import cfg
        sw = Switch(bool(cfg.get("island.autostart", False)))

        def on_toggled(on: bool):
            ok = False
            try:
                ok = bool(set_fn(on))
            except OSError as e:
                self.state.setText(str(e))
            if not ok:
                # 注册表没写成：把开关拨回去，config 也不留脏值
                cfg.set("island.autostart", False)
                sw.set_on(False)
                self.state.setText("开机自启没写进注册表，已关闭")
                return
            cfg.set("island.autostart", on)
            self._applied("开机自启" + ("已开启" if on else "已关闭"))
        sw.toggled.connect(on_toggled)
        return sw

    def _reload(self):
        fn = getattr(self.ctx, "reload_cfg", None)
        if callable(fn):
            fn()
            self._applied("配置已重新加载")
        else:
            cfg.load()
            self._applied("配置已读回（部分项需重启）")
        theme.set_mode(cfg.get("island.theme", "auto"))
        self._sync_custom_box()

    def on_show(self):
        """每次打开设置页都对齐一次：右键菜单也能改主题，那边改完这里得跟上。"""
        super().on_show()
        self._sync_custom_box()
        self._fill_plugins()          # 插件加载状态以打开时的真实进程状态为准
