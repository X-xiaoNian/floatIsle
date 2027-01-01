# -*- coding: utf-8 -*-
"""股票（腾讯财经公开行情）与天气（Open-Meteo / OpenWeather）。"""
from __future__ import annotations

import datetime as dt
import functools
import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.config import cfg
from ..anim import clamp
from ..theme import G, W, theme, ui_font
from ..widgets import (Card, Hoverable, IconButton, Label, LineEdit, PillButton, ScrollArea, Segmented,
                       Sparkline, Themed, hbox, painter, vbox)
from .base import Page

Qt = QtCore.Qt
MARKETS = [("a", "A股"), ("hk", "港股"), ("us", "美股")]


def _pct_color(pct):
    if pct is None or abs(pct) < 1e-9:
        return theme.text2()
    return theme.up() if pct > 0 else theme.down()


class StockList(QtWidgets.QWidget, Themed):
    picked = QtCore.Signal(dict)
    menu_requested = QtCore.Signal(dict)
    ROW = 36

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []
        self.sel = None
        self.hover = -1
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hook_theme()

    def set_rows(self, rows):
        self.rows = rows
        self.setFixedHeight(max(40, len(rows) * self.ROW))
        self.update()

    def mouseMoveEvent(self, e):
        i = int(e.position().y() // self.ROW)
        if i != self.hover:
            self.hover = i
            self.update()

    def leaveEvent(self, e):
        self.hover = -1
        self.update()

    def mousePressEvent(self, e):
        # 行内按下必须 accept：不接的话 press 冒泡到岛，岛拿到隐式 grab，
        # 这里的 release 就永远收不到（点击会失效）。
        i = int(e.position().y() // self.ROW)
        if not (0 <= i < len(self.rows)) or e.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(e)
            return
        e.accept()

    def mouseReleaseEvent(self, e):
        i = int(e.position().y() // self.ROW)
        if e.button() == Qt.MouseButton.RightButton:
            if 0 <= i < len(self.rows):
                self.menu_requested.emit(self.rows[i])
            return
        if 0 <= i < len(self.rows):
            self.sel = self.rows[i].get("code")
            self.picked.emit(self.rows[i])
            self.update()

    def paintEvent(self, e):
        p = painter(self)
        if not self.rows:
            p.setFont(ui_font(12))
            p.setPen(theme.text3())
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "自选为空，点右上角 + 添加")
            return
        w = self.width()
        for i, s in enumerate(self.rows):
            y = i * self.ROW
            r = QtCore.QRectF(0, y + 1, w, self.ROW - 2)
            if i == self.hover or s.get("code") == self.sel:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.hover() if i == self.hover else theme.card(0.8))
                p.drawRoundedRect(r, 12, 12)
            p.setFont(ui_font(13, W.Medium))
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(12, y, 150, self.ROW), Qt.AlignmentFlag.AlignVCenter, s.get("name") or s.get("code"))
            p.setFont(ui_font(10.5, num=True))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(150, y, 120, self.ROW), Qt.AlignmentFlag.AlignVCenter, s.get("code", ""))
            price, pct = s.get("price"), s.get("pct")
            p.setFont(ui_font(13.5, W.DemiBold, num=True))
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(w - 210, y, 110, self.ROW), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       "--" if price is None else (f"{price:.3f}" if price < 10 else f"{price:.2f}"))
            # 涨跌幅胶囊
            pr = QtCore.QRectF(w - 88, y + 7, 78, self.ROW - 14)
            col = _pct_color(pct)
            bg = QtGui.QColor(col)
            bg.setAlpha(46)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(pr, pr.height() / 2, pr.height() / 2)
            p.setPen(col)
            p.setFont(ui_font(12.5, W.DemiBold, num=True))
            p.drawText(pr, Qt.AlignmentFlag.AlignCenter, "--" if pct is None else f"{pct:+.2f}%")


class StocksPage(Page):
    key, glyph, title, height = "stock", G.STOCK, "股票", 330

    def __init__(self, ctx):
        super().__init__(ctx)
        self.data: dict = {}
        self.market = "a"
        self.seg = Segmented([n for _, n in MARKETS])
        self.seg.setFixedWidth(180)
        self.seg.changed.connect(self._market)
        self.status = Label("", 11.5, level=3, align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.add_btn = IconButton(G.ADD, 28, 12, "添加自选（代码 / 名称 / 拼音）")
        self.add_btn.clicked.connect(self._start_add)
        self.add_edit = LineEdit("代码 / 名称 / 拼音，回车搜索")
        self.add_edit.setFixedWidth(220)
        self.add_edit.setFixedHeight(30)
        self.add_edit.hide()
        self.add_edit.focus_wanted.connect(self.want_focus)
        self.add_edit.returnPressed.connect(self._do_search)
        self.add_edit.installEventFilter(self)
        # 分时卡片
        self.detail = Card(radius=16)
        self.d_name = Label("", 13, W.DemiBold)
        self.d_price = Label("", 13, W.DemiBold, num=True, align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.spark = Sparkline()
        self.spark.setFixedHeight(56)
        self.detail.setLayout(vbox(hbox(self.d_name, self.d_price), self.spark, spacing=2, margins=(12, 8, 12, 8)))
        self.detail.hide()
        self.list = StockList()
        self.list.picked.connect(self._pick)
        self.list.menu_requested.connect(self._row_menu)
        sc = ScrollArea()
        lay = QtWidgets.QVBoxLayout(sc.inner)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.addWidget(self.list)
        lay.addStretch(1)
        self.err = Label("", 12, level=2, align=Qt.AlignmentFlag.AlignCenter)
        self.err.hide()
        self.setLayout(vbox(hbox(self.seg, None, self.add_edit, self.status, self.add_btn, spacing=6),
                            self.detail, self.err, (sc, 1), spacing=8))

    def _market(self, i):
        self.market = MARKETS[i][0]
        self.detail.hide()
        self.list.sel = None
        self._render()

    def _pick(self, s):
        self.d_name.setText(s.get("name") or s.get("code"))
        pct = s.get("pct")
        self.d_price.setText(f"{s.get('price') or '--'}   {pct:+.2f}%" if pct is not None else "--")
        self.d_price.set_color(_pct_color(pct))
        self.detail.show()
        code = s.get("code")
        prev = s.get("prev_close")
        self.ctx.stocks.minute(code, lambda pts, prev=prev: self._minute(code, pts, prev))

    # ---------- 添加 / 删除自选 ----------
    def _start_add(self):
        self.add_btn.hide()
        self.status.hide()
        self.add_edit.clear()
        self.add_edit.show()
        self.want_focus()
        self.add_edit.setFocus()

    def _end_add(self):
        self.add_edit.hide()
        self.add_btn.show()
        self.status.show()
        if self.island is not None:
            self.island.release_focus()

    def _do_search(self):
        q = self.add_edit.text().strip()
        if not q:
            self._end_add()
            return
        self.ctx.stocks.search(q, self._results)

    def _results(self, items):
        from .system import styled_menu
        self._end_add()
        m = styled_menu(self)
        if not items:
            m.addAction("没有找到匹配的股票").setEnabled(False)
        for it in items[:10]:
            a = m.addAction(f"{it['name']}    {it['code']}")
            a.triggered.connect(lambda _=False, c=it["code"]: self._add(c))
        if self.island:
            self.island.locks.add("menu")
            m.aboutToHide.connect(lambda: self.island.locks.discard("menu"))
        m.popup(QtGui.QCursor.pos())

    def _add(self, code):
        from ...services.stocks import market_of
        self.ctx.stocks.add(code)
        i = [k for k, _ in MARKETS].index(market_of(code))
        self.seg.set_index(i)
        self._market(i)

    def _row_menu(self, row):
        from .system import styled_menu
        m = styled_menu(self)
        m.addAction(f"从自选删除 {row.get('name') or row.get('code')}").triggered.connect(
            lambda: self.ctx.stocks.remove(row.get("code", "")))
        if self.island:
            self.island.locks.add("menu")
            m.aboutToHide.connect(lambda: self.island.locks.discard("menu"))
        m.popup(QtGui.QCursor.pos())

    def eventFilter(self, obj, ev):
        if obj is self.add_edit and ev.type() == QtCore.QEvent.Type.KeyPress and ev.key() == Qt.Key.Key_Escape:
            self._end_add()
            return True
        if obj is self.add_edit and ev.type() == QtCore.QEvent.Type.FocusOut and not self.add_edit.text().strip():
            self._end_add()
        return False

    def _minute(self, code, pts, prev):
        if self.list.sel != code:
            return
        col = _pct_color((pts[-1] - prev) if pts and prev else 0)
        self.spark.color = col
        self.spark.set_values(pts, baseline=prev)

    def set_data(self, d: dict):
        self.data = d
        if self.active:
            self._render()

    def _render(self):
        d = self.data or {}
        rows = (d.get("markets") or {}).get(self.market) or []
        st = (d.get("status") or {}).get(self.market, "")
        t = d.get("time")
        ts = dt.datetime.fromtimestamp(t).strftime("%H:%M:%S") if isinstance(t, (int, float)) else (t or "")
        self.status.setText(f"{st}  {ts}".strip())
        if not d.get("ok") and d.get("error"):
            self.err.setText(d["error"])
            self.err.show()
        else:
            self.err.hide()
        self.list.set_rows(rows)

    def on_show(self):
        super().on_show()
        self._render()


# ======================================================================== 天气
class GlyphLabel(QtWidgets.QWidget, Themed):
    def __init__(self, px: int, parent=None):
        super().__init__(parent)
        self.px = px
        self.glyph = ("", "Segoe Fluent Icons")
        self.setFixedSize(px + 10, px + 10)
        self._hook_theme()

    def set_glyph(self, g):
        self.glyph = g
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        f = QtGui.QFont()
        f.setFamilies([self.glyph[1], "Segoe Fluent Icons", "Segoe UI Symbol"])
        f.setPixelSize(self.px)
        p.setFont(f)
        p.setPen(theme.text(0.9))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.glyph[0])


class Hourly(QtWidgets.QWidget, Themed):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = []
        self.tz = None
        self.setFixedHeight(78)
        self._hook_theme()

    def set_items(self, items):
        self.items = items[:8]
        self.update()

    def paintEvent(self, e):
        from ...services.weather import weather_glyph
        p = painter(self)
        n = max(1, len(self.items))
        cw = self.width() / n
        for i, it in enumerate(self.items):
            x = i * cw
            p.setFont(ui_font(11, num=True))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(x, 0, cw, 16), Qt.AlignmentFlag.AlignCenter,
                       (dt.datetime.fromtimestamp(it.get("time", 0) + self.tz, dt.timezone.utc) if self.tz is not None
                        else dt.datetime.fromtimestamp(it.get("time", 0))).strftime("%H时"))
            g, fam = weather_glyph(it.get("icon"))
            f = QtGui.QFont()
            f.setFamilies([fam, "Segoe Fluent Icons", "Segoe UI Symbol"])
            f.setPixelSize(19)
            p.setFont(f)
            p.setPen(theme.text(0.9))
            p.drawText(QtCore.QRectF(x, 18, cw, 28), Qt.AlignmentFlag.AlignCenter, g)
            p.setFont(ui_font(13, W.DemiBold, num=True))
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(x, 46, cw, 16), Qt.AlignmentFlag.AlignCenter, f"{round(it.get('temp', 0))}°")
            pop = it.get("pop") or 0
            if pop >= 0.2:
                p.setFont(ui_font(10, num=True))
                p.setPen(QtGui.QColor("#4f9cff"))
                p.drawText(QtCore.QRectF(x, 62, cw, 14), Qt.AlignmentFlag.AlignCenter, f"{round(pop * 100)}%")


@functools.lru_cache(maxsize=16)
def _weather_icon_font(fam: str, px: int) -> QtGui.QFont:
    f = QtGui.QFont()
    f.setFamilies([fam, "Segoe Fluent Icons", "Segoe UI Symbol"])
    f.setPixelSize(px)
    return f


@functools.lru_cache(maxsize=8)
def _glow_sprite(r: int, g: int, b: int, mid_stop: float, mid_scale: float,
                 edge_r: int, edge_g: int, edge_b: int) -> QtGui.QPixmap:
    """预渲染柔边径向光晕贴图（64x64 DPR=2），替代每帧大量 QRadialGradient 构造。"""
    sz = 64
    pm = QtGui.QPixmap(sz, sz)
    pm.fill(Qt.GlobalColor.transparent)
    pt = QtGui.QPainter(pm)
    pt.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    half = sz / 2.0
    grad = QtGui.QRadialGradient(half, half, half)
    grad.setColorAt(0.0, QtGui.QColor(r, g, b, 255))
    if mid_stop > 0.0:
        grad.setColorAt(mid_stop, QtGui.QColor(edge_r, edge_g, edge_b, round(255 * mid_scale)))
    grad.setColorAt(1.0, QtGui.QColor(edge_r, edge_g, edge_b, 0))
    pt.setPen(Qt.PenStyle.NoPen)
    pt.setBrush(grad)
    pt.drawEllipse(QtCore.QRectF(0.0, 0.0, sz, sz))
    pt.end()
    pm.setDevicePixelRatio(2.0)
    return pm


class Daily(QtWidgets.QWidget, Themed):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = []
        self.cur_temp: float | None = None
        self._hook_theme()

    def set_items(self, items, cur_temp: float | None = None):
        self.items = items[:5]
        self.cur_temp = cur_temp
        self.update()

    def paintEvent(self, e):
        from ...services.weather import weather_glyph
        if not self.items:
            return
        p = painter(self)
        lo = min(i["min"] for i in self.items)
        hi = max(i["max"] for i in self.items)
        rh = self.height() / len(self.items)
        wk = "一二三四五六日"
        for k, it in enumerate(self.items):
            y = k * rh
            d = it.get("date")
            is_today = False
            try:
                day = dt.date.fromisoformat(str(d))
                is_today = day == dt.date.today()
                name = "今天" if is_today else "周" + wk[day.weekday()]
            except Exception:  # noqa: BLE001
                name = str(d)
            p.setFont(ui_font(12.5, W.DemiBold if is_today else W.Medium))
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(0, y, 44, rh), Qt.AlignmentFlag.AlignVCenter, name)
            g, fam = weather_glyph(it.get("icon"))
            p.setFont(_weather_icon_font(fam, 16))
            p.drawText(QtCore.QRectF(44, y, 26, rh), Qt.AlignmentFlag.AlignCenter, g)
            p.setFont(ui_font(12, num=True))
            p.setPen(theme.text2())
            p.drawText(QtCore.QRectF(74, y, 30, rh), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{round(it['min'])}°")
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(self.width() - 32, y, 32, rh), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       f"{round(it['max'])}°")
            bx, bw = 112, self.width() - 112 - 40
            span = max(1e-6, hi - lo)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.track())
            p.drawRoundedRect(QtCore.QRectF(bx, y + rh / 2 - 2.5, bw, 5), 2.5, 2.5)
            x0 = bx + bw * (it["min"] - lo) / span
            x1 = bx + bw * (it["max"] - lo) / span
            g2 = QtGui.QLinearGradient(bx, 0, bx + bw, 0)
            g2.setColorAt(0, QtGui.QColor("#5ac8fa"))
            g2.setColorAt(1, QtGui.QColor("#ff9f0a"))
            p.setBrush(g2)
            p.drawRoundedRect(QtCore.QRectF(x0, y + rh / 2 - 2.5, max(5, x1 - x0), 5), 2.5, 2.5)
            if is_today and self.cur_temp is not None:
                cx = bx + bw * clamp((self.cur_temp - lo) / span, 0.0, 1.0)
                cy = y + rh / 2
                p.setBrush(QtGui.QColor(255, 255, 255, 235) if theme.dark else QtGui.QColor(24, 28, 36, 235))
                p.drawEllipse(QtCore.QPointF(cx, cy), 3.2, 3.2)


class CityChip(Hoverable):
    """城市胶囊：名称 + 当前温度；选中时半透明白底。"""
    def __init__(self, idx: int, name: str, parent=None):
        super().__init__(parent)
        self.idx, self.name = idx, name
        self.temp = ""
        self.glyph = ("", "Segoe Fluent Icons")
        self.selected = False
        self.default = idx == 0
        self.setFixedHeight(30)
        self._fit()

    def _fit(self):
        fm = QtGui.QFontMetrics(ui_font(12.5, W.DemiBold))
        self.setFixedWidth(fm.horizontalAdvance(self.name) + fm.horizontalAdvance(self.temp or "--°") + 50)

    def set_info(self, temp: str, glyph):
        self.temp, self.glyph = temp, glyph
        self._fit()
        self.update()

    def paintEvent(self, e):
        from ..widgets import painter as _p
        p = _p(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.active_pill())
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        elif self._hover.x > 0.01:
            c = theme.hover()
            c.setAlphaF(c.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        f = QtGui.QFont()
        f.setFamilies([self.glyph[1], "Segoe Fluent Icons", "Segoe UI Symbol"])
        f.setPixelSize(14)
        p.setFont(f)
        p.setPen(theme.text(0.9))
        p.drawText(QtCore.QRectF(r.x() + 8, r.y(), 18, r.height()), Qt.AlignmentFlag.AlignCenter, self.glyph[0])
        p.setFont(ui_font(12.5, W.DemiBold))
        p.setPen(theme.pill_text() if self.selected else theme.text(0.75))
        fm = QtGui.QFontMetrics(p.font())
        x = r.x() + 30
        p.drawText(QtCore.QRectF(x, r.y(), 200, r.height()), Qt.AlignmentFlag.AlignVCenter, self.name)
        x += fm.horizontalAdvance(self.name) + 6
        p.setFont(ui_font(12, W.Medium, num=True))
        p.setPen(theme.text2())
        p.drawText(QtCore.QRectF(x, r.y(), 60, r.height()), Qt.AlignmentFlag.AlignVCenter, self.temp or "--°")
        if self.default:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.on_color())
            p.drawEllipse(QtCore.QPointF(r.right() - 6, r.y() + 6), 2.5, 2.5)


def _fmt_clock(ts, tz_off):
    if not ts:
        return "--"
    return dt.datetime.fromtimestamp(int(ts) + int(tz_off or 0), dt.timezone.utc).strftime("%H:%M")


def _wind_dir(deg):
    if deg is None:
        return ""
    return ["北", "东北", "东", "东南", "南", "西南", "西", "西北"][int(((deg + 22.5) % 360) // 45)] + "风"


class CandidateList(QtWidgets.QWidget, Themed):
    """城市候选下拉：一行一个地点，右侧给上级行政区（省 / 地级市），供用户认清同名地。

    键盘可用（↑↓ 移动、Enter 选中、Esc 取消），鼠标也行。空列表时显示一句话。
    """
    picked = QtCore.Signal(dict)
    cancelled = QtCore.Signal()
    ROW = 34

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.items: list[dict] = []
        self.hover = -1
        self.hint = ""
        self._hook_theme()

    def set_items(self, items: list[dict], hint: str = ""):
        self.items = list(items or [])
        self.hint = hint
        self.hover = 0 if self.items else -1
        rows = max(1, len(self.items))
        self.setFixedHeight(min(rows, 8) * self.ROW + 10)
        self.setFixedWidth(330)
        self.update()

    def _row_at(self, y: int) -> int:
        if not self.items:
            return -1
        i = int((y - 5) // self.ROW)
        return i if 0 <= i < len(self.items) else -1

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        bg = theme.menu_bg()
        p.setPen(QtGui.QPen(theme.rim_top(), 1))
        p.setBrush(bg)
        p.drawRoundedRect(r, 12, 12)
        if not self.items:
            p.setFont(ui_font(12))
            p.setPen(theme.text3())
            p.drawText(r.adjusted(12, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter,
                       self.hint or "没有匹配的地点")
            return
        for i, it in enumerate(self.items):
            y = 5 + i * self.ROW
            row = QtCore.QRectF(r.x() + 4, y, r.width() - 8, self.ROW)
            if i == self.hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.hover())
                p.drawRoundedRect(row, 9, 9)
            p.setFont(ui_font(13, W.DemiBold))
            p.setPen(theme.pill_text() if i == self.hover else theme.text())
            label = it.get("label") or it.get("name") or "?"
            p.drawText(QtCore.QRectF(row.x() + 10, row.y(), row.width() - 20, self.ROW),
                       Qt.AlignmentFlag.AlignVCenter, label)
            region = it.get("region") or ""
            if region:
                p.setFont(ui_font(11))
                p.setPen(theme.pill_text(0.7) if i == self.hover else theme.text3())
                fm = QtGui.QFontMetrics(ui_font(11))
                w = min(fm.horizontalAdvance(region), row.width() * 0.5)
                p.drawText(QtCore.QRectF(row.right() - w - 10, row.y(), w, self.ROW),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                           fm.elidedText(region, Qt.TextElideMode.ElideLeft, int(w)))
            if it.get("approx"):
                p.setFont(ui_font(10))
                p.setPen(theme.text3(0.8))
                p.drawText(QtCore.QRectF(row.x() + 10, row.y() + self.ROW - 13, 40, 12),
                           Qt.AlignmentFlag.AlignLeft, "小地名")

    def mouseMoveEvent(self, e):
        i = self._row_at(int(e.position().y()))
        if i != self.hover:
            self.hover = i
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        i = self._row_at(int(e.position().y()))
        if 0 <= i < len(self.items):
            self.picked.emit(self.items[i])

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.items:
            step = 1 if k == Qt.Key.Key_Down else -1
            self.hover = (self.hover + step) % len(self.items)
            self.update()
            return
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and 0 <= self.hover < len(self.items):
            self.picked.emit(self.items[self.hover])
            return
        if k == Qt.Key.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(e)


def _weather_scene_kind(icon: str) -> str:
    """将 OpenWeather/Open-Meteo icon 码归类为 7 种背景动效场景。"""
    s = str(icon or "").strip().lower()
    if s.startswith("11"):
        return "thunder"
    if s.startswith(("09", "10")):
        return "rain"
    if s.startswith("13"):
        return "snow"
    if s.startswith("50"):
        return "fog"
    if s.startswith(("01", "02")):
        return "night" if s.endswith("n") else "sunny"
    return "cloudy"


def paint_weather_atmosphere(p: QtGui.QPainter, path: QtGui.QPainterPath, r: QtCore.QRectF,
                             kind: str, t: float) -> None:
    """铺满整个液态毛玻璃岛体的柔和氛围动效（由 Island._paint_glass 调用，严格裁在 path 内）。

    所有光晕/云团/雪花均用径向渐变柔边绘制，无硬边几何块，与毛玻璃自然融合。
    """
    if r.width() < 20 or r.height() < 20:
        return
    p.save()
    p.setClipPath(path)
    dark = theme.dark
    w, h = r.width(), r.height()
    x0, y0 = r.x(), r.y()

    if kind == "sunny":
        # 1) 右上角极柔暖阳核心光晕 + 广域暖光漫反射（无硬边三角光线）
        cx, cy = x0 + w * 0.82, y0 + h * 0.10
        breath = 1.0 + 0.05 * math.sin(t * 0.9)
        g1 = QtGui.QRadialGradient(cx, cy, max(w, h) * 0.72 * breath)
        g1.setColorAt(0.0, QtGui.QColor(255, 226, 150, 72 if dark else 92))
        g1.setColorAt(0.28, QtGui.QColor(255, 192, 96, 38 if dark else 52))
        g1.setColorAt(0.65, QtGui.QColor(255, 170, 72, 12 if dark else 18))
        g1.setColorAt(1.0, QtGui.QColor(255, 170, 72, 0))
        p.fillRect(r, g1)
        # 2) 左上轻暖补光
        g2 = QtGui.QRadialGradient(x0 + w * 0.16, y0 + h * 0.24, max(w, h) * 0.42)
        g2.setColorAt(0.0, QtGui.QColor(255, 214, 130, 34 if dark else 44))
        g2.setColorAt(1.0, QtGui.QColor(255, 214, 130, 0))
        p.fillRect(r, g2)
        # 3) 极淡漂浮柔焦光斑（复用预渲染径向贴图，模拟空气中的阳光散景）
        bokeh = _glow_sprite(255, 238, 190, 0.55, 0.35, 255, 215, 135)
        bokeh_src = QtCore.QRectF(bokeh.rect())
        base_op = p.opacity()
        for i in range(7):
            bx = x0 + ((i * 89 + 23) % 95) / 95.0 * w + math.sin(t * (0.35 + i * 0.07) + i) * 14.0
            by = y0 + ((i * 53 + 17) % 80) / 80.0 * h + math.cos(t * (0.28 + i * 0.06) + i * 1.4) * 10.0
            rad = 18.0 + (i % 3) * 12.0
            a = ((20 if dark else 28) * (0.55 + 0.45 * math.sin(t * 0.7 + i * 1.9))) / 255.0
            p.setOpacity(base_op * a)
            p.drawPixmap(QtCore.QRectF(bx - rad, by - rad, rad * 2.0, rad * 2.0), bokeh, bokeh_src)
        p.setOpacity(base_op)
    elif kind == "night":
        # 静谧深靛夜空渐变 + 呼吸星光 + 偶发细流星
        g = QtGui.QLinearGradient(x0, y0, x0, y0 + h)
        g.setColorAt(0.0, QtGui.QColor(28, 42, 108, 72 if dark else 54))
        g.setColorAt(0.55, QtGui.QColor(42, 62, 136, 26 if dark else 20))
        g.setColorAt(1.0, QtGui.QColor(20, 30, 74, 0))
        p.fillRect(r, g)
        p.setPen(Qt.PenStyle.NoPen)
        sr, sg, sb = (232, 242, 255) if dark else (70, 96, 200)
        star_halo = _glow_sprite(sr, sg, sb, 0.0, 0.0, sr, sg, sb)
        star_src = QtCore.QRectF(star_halo.rect())
        base_op = p.opacity()
        col = QtGui.QColor(sr, sg, sb)
        for i in range(22):
            sx = x0 + ((i * 73 + 19) % 97) / 97.0 * w
            sy = y0 + ((i * 41 + 11) % 62) / 62.0 * (h * 0.58)
            tw = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(t * (1.2 + (i % 5) * 0.32) + i * 1.7))
            alpha_f = ((155 if dark else 110) * tw) / 255.0
            rad = 1.0 + (i % 3) * 0.45
            hr = rad * 3.2
            p.setOpacity(base_op * alpha_f * 0.42)
            p.drawPixmap(QtCore.QRectF(sx - hr, sy - hr, hr * 2.0, hr * 2.0), star_halo, star_src)
            p.setOpacity(base_op)
            col.setAlpha(round(255 * alpha_f))
            p.setBrush(col)
            p.drawEllipse(QtCore.QPointF(sx, sy), rad, rad)
        # 每 7.5s 划过一道极淡流星
        m_t = t % 7.5
        if 0.0 <= m_t < 0.65:
            mp = m_t / 0.65
            mx = x0 + w * (0.78 - mp * 0.32)
            my = y0 + h * (0.08 + mp * 0.24)
            mg = QtGui.QLinearGradient(mx, my, mx + 44, my - 22)
            ma = round(140 * math.sin(mp * math.pi))
            mg.setColorAt(0.0, QtGui.QColor(240, 248, 255, ma if dark else round(ma * 0.7)))
            mg.setColorAt(1.0, QtGui.QColor(240, 248, 255, 0))
            p.setPen(QtGui.QPen(QtGui.QBrush(mg), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QtCore.QPointF(mx, my), QtCore.QPointF(mx + 44, my - 22))
    elif kind in ("rain", "thunder"):
        # 铺满的冷蓝雨天氛围 + 双景深渐变雨丝（雷暴叠加柔光闪电）
        g = QtGui.QLinearGradient(x0, y0, x0, y0 + h)
        g.setColorAt(0.0, QtGui.QColor(60, 108, 178, 62 if dark else 50))
        g.setColorAt(0.6, QtGui.QColor(46, 86, 148, 22 if dark else 18))
        g.setColorAt(1.0, QtGui.QColor(36, 68, 120, 0))
        p.fillRect(r, g)
        if kind == "thunder":
            cyc = t % 5.2
            if 0.0 <= cyc < 0.14 or 0.22 <= cyc < 0.32:
                lg = QtGui.QRadialGradient(x0 + w * 0.65, y0 + h * 0.15, max(w, h) * 0.75)
                fa = 58 if cyc < 0.14 else 36
                lg.setColorAt(0.0, QtGui.QColor(225, 238, 255, fa if dark else round(fa * 0.8)))
                lg.setColorAt(1.0, QtGui.QColor(225, 238, 255, 0))
                p.fillRect(r, lg)
        for i in range(28):
            far = i < 14
            spd = (105.0 if far else 175.0) + (i % 4) * 22.0
            rx = x0 + ((i * 59 + t * (16.0 if far else 30.0)) % (w + 50.0)) - 25.0
            ry = y0 + ((i * 43 + t * spd) % (h + 40.0)) - 25.0
            ln = (12.0 if far else 19.0) + (i % 3) * 3.0
            dx = -ln * 0.24
            rg = QtGui.QLinearGradient(rx, ry, rx + dx, ry + ln)
            a_tip = (65 if far else 125) if dark else (55 if far else 105)
            rg.setColorAt(0.0, QtGui.QColor(175, 218, 255, 0))
            rg.setColorAt(1.0, QtGui.QColor(175, 218, 255, a_tip))
            p.setPen(QtGui.QPen(QtGui.QBrush(rg), 0.9 if far else 1.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QtCore.QPointF(rx, ry), QtCore.QPointF(rx + dx, ry + ln))
    elif kind == "snow":
        # 冰蓝冬日天光 + 双景深柔边飘雪
        g = QtGui.QLinearGradient(x0, y0, x0, y0 + h)
        g.setColorAt(0.0, QtGui.QColor(135, 192, 248, 52 if dark else 44))
        g.setColorAt(1.0, QtGui.QColor(135, 192, 248, 0))
        p.fillRect(r, g)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(24):
            far = i < 12
            spd = (18.0 if far else 32.0) + (i % 4) * 6.0
            bx = x0 + ((i * 67 + 13) % 100) / 100.0 * w
            sx = bx + math.sin(t * (0.7 + (i % 3) * 0.25) + i) * (10.0 if far else 16.0)
            sy = y0 + ((i * 31 + t * spd) % (h + 24.0)) - 12.0
            rad = (2.2 if far else 3.8) + (i % 3) * 0.7
            a = (90 if far else 155) if dark else (70 if far else 120)
            fg = QtGui.QRadialGradient(sx, sy, rad)
            c = QtGui.QColor(248, 252, 255) if dark else QtGui.QColor(115, 168, 235)
            fg.setColorAt(0.0, QtGui.QColor(c.red(), c.green(), c.blue(), a))
            fg.setColorAt(0.55, QtGui.QColor(c.red(), c.green(), c.blue(), round(a * 0.4)))
            fg.setColorAt(1.0, QtGui.QColor(c.red(), c.green(), c.blue(), 0))
            p.setBrush(fg)
            p.drawEllipse(QtCore.QPointF(sx, sy), rad, rad)
    elif kind == "fog":
        # 铺满的柔雾分层慢流（径向/线性柔边）
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(4):
            fy = y0 + h * (0.12 + i * 0.22)
            shift = math.sin(t * (0.22 + i * 0.06) + i * 1.5) * 36.0
            fg = QtGui.QRadialGradient(x0 + w * 0.5 + shift, fy, w * 0.65)
            a = (36 if dark else 46) - i * 5
            fg.setColorAt(0.0, QtGui.QColor(225, 232, 242, max(10, a)))
            fg.setColorAt(1.0, QtGui.QColor(225, 232, 242, 0))
            p.setBrush(fg)
            p.fillRect(QtCore.QRectF(x0, fy - 42, w, 84), fg)
    else:
        # 多云 / 阴：体积感径向渐变云雾团缓慢飘移（绝无硬边椭圆）
        g = QtGui.QLinearGradient(x0, y0, x0, y0 + h * 0.75)
        g.setColorAt(0.0, QtGui.QColor(135, 172, 218, 42 if dark else 36))
        g.setColorAt(1.0, QtGui.QColor(135, 172, 218, 0))
        p.fillRect(r, g)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(5):
            rad = 85.0 + (i % 3) * 32.0
            cx = x0 + ((i * 155 + t * (7.0 + i * 1.8)) % (w + rad * 2.0)) - rad
            cy = y0 + 18.0 + (i % 3) * 28.0
            cg = QtGui.QRadialGradient(cx, cy, rad)
            a = 30 if dark else 54
            cg.setColorAt(0.0, QtGui.QColor(255, 255, 255, a))
            cg.setColorAt(0.5, QtGui.QColor(255, 255, 255, round(a * 0.35)))
            cg.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
            p.setBrush(cg)
            p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad * 0.52)
    p.restore()


class WeatherPage(Page):
    key, glyph, title, height = "weather", G.CLOUD, "天气", 318

    def __init__(self, ctx):
        super().__init__(ctx)
        self.sel = 0
        self.data: list[dict] = []
        self.chips: list[CityChip] = []
        self._pending_add = False
        self._scene = "cloudy"
        self._cand = CandidateList()
        self._cand.picked.connect(self._pick)
        self._cand.cancelled.connect(self._end_add)
        self._cand_q = ""                       # 当前在等的查询词，用来丢弃过期结果
        self._cand_timer = QtCore.QTimer(self, singleShot=True, interval=320)
        self._cand_timer.timeout.connect(self._query_candidates)
        self._cand_wait = QtCore.QTimer(self, singleShot=True, interval=10000)
        self._cand_wait.timeout.connect(self._cand_timeout)
        self._add_watch = None                  # 添加框的「点外面就收起」监听，首次展开时建
        self._add_armed = False
        # 顶部：城市胶囊 + 添加
        self.chip_row = QtWidgets.QHBoxLayout()
        self.chip_row.setSpacing(4)
        self.chip_row.setContentsMargins(0, 0, 0, 0)
        self.add_btn = IconButton(G.ADD, 28, 12, "添加城市")
        self.add_btn.clicked.connect(self._start_add)
        self.add_edit = LineEdit("城市名")
        self.add_edit.setFixedWidth(220)
        self.add_edit.setFixedHeight(30)
        self.add_edit.hide()
        self.add_edit.focus_wanted.connect(self.want_focus)
        self.add_edit.returnPressed.connect(self._do_add)
        self.add_edit.textChanged.connect(self._text_changed)
        self.add_edit.installEventFilter(self)
        refresh = IconButton(G.REFRESH, 28, 12, "刷新")
        refresh.clicked.connect(lambda: ctx.weather.refresh())
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(6)
        head.setContentsMargins(0, 0, 0, 0)
        head.addLayout(self.chip_row)
        head.addWidget(self.add_btn)
        head.addWidget(self.add_edit)
        head.addStretch(1)
        self.msg = Label("", 11.5, level=3)
        head.addWidget(self.msg)
        head.addWidget(refresh)

        # 详情
        self.icon = GlyphLabel(44)
        self.temp = Label("--°", 44, W.Light, num=True)
        self.temp.setFixedHeight(56)
        self.desc = Label("", 14, W.Medium)
        self.city = Label("", 12, level=2)
        self.hourly = Hourly()
        self.daily = Daily()
        self.daily.setFixedWidth(250)
        self.facts = Facts()
        left = vbox(hbox(self.icon, self.temp, None, spacing=6), self.desc, self.city, None, spacing=2)
        self.body = QtWidgets.QWidget()
        self.body.setLayout(vbox(hbox((left, 1), self.daily, spacing=16), self.facts, self.hourly, spacing=6))
        self.err = Label("", 13, level=2, align=Qt.AlignmentFlag.AlignCenter, wrap=True)
        self.err.hide()
        self.setLayout(vbox(head, (self.body, 1), self.err, spacing=8))
        ctx.weather.cities_updated.connect(self.set_cities)
        ctx.weather.city_added.connect(self._added)
        ctx.weather.candidates.connect(self._candidates)

    # ---------- 城市 ----------
    def set_data(self, d: dict):
        """兼容：第一个城市的数据 / 错误。"""
        if not d.get("ok") and not self.data:
            self.err.setText(d.get("error") or "暂无天气数据")
            self.err.show()
            self.body.hide()

    def set_cities(self, data: list):
        from ...services.weather import weather_glyph
        self.data = data
        names = [d.get("name", "?") for d in data]
        if [c.name for c in self.chips] != names:
            for c in self.chips:
                c.deleteLater()
            self.chips = []
            for i, n in enumerate(names):
                c = CityChip(i, n)
                c.clicked.connect(lambda i=i: self.select(i))
                c.right_clicked.connect(lambda i=i: self._menu(i))
                self.chip_row.addWidget(c)
                self.chips.append(c)
        for c, d in zip(self.chips, data):
            c.default = c.idx == 0
            c.set_info(f"{round(d['temp'])}°" if d.get("temp") is not None else "--°", weather_glyph(d.get("icon")))
        self.sel = min(self.sel, max(0, len(data) - 1))
        self.select(self.sel)

    def select(self, i: int):
        self.sel = i
        for c in self.chips:
            c.selected = c.idx == i
            c.update()
        if not self.data:
            return
        self._show(self.data[i])

    def _show(self, d: dict):
        from ...services.weather import weather_glyph
        if d.get("temp") is None:
            self.err.setText(d.get("error") or "暂无数据")
            self.err.show()
            self.body.hide()
            return
        self.err.hide()
        self.body.show()
        self.msg.setText(d.get("error") or "")
        self._scene = _weather_scene_kind(d.get("icon"))
        self.icon.set_glyph(weather_glyph(d.get("icon")))
        self.temp.setText(f"{round(d.get('temp', 0))}°")
        self.desc.setText(d.get("desc", ""))
        lo, hi = d.get("temp_min"), d.get("temp_max")
        rng = f"   最低 {round(lo)}° 最高 {round(hi)}°" if lo is not None and hi is not None else ""
        self.city.setText(f"{d.get('name', '')}{rng}")
        tz = d.get("tz_offset", 0)
        vis = d.get("visibility")
        self.facts.set_items([
            ("体感", f"{round(d.get('feels_like', 0))}°"),
            ("湿度", f"{d.get('humidity', '--')}%"),
            ("风", f"{_wind_dir(d.get('wind_deg'))} {d.get('wind', '--')}m/s"),
            ("气压", f"{d.get('pressure', '--')}hPa"),
            ("能见度", f"{vis / 1000:.0f}km" if vis else "--"),
            ("云量", f"{d.get('clouds', '--')}%"),
            ("日出", _fmt_clock(d.get("sunrise"), tz)),
            ("日落", _fmt_clock(d.get("sunset"), tz)),
        ])
        self.hourly.tz = tz
        self.hourly.set_items(d.get("hourly") or [])
        self.daily.set_items(d.get("daily") or [], cur_temp=d.get("temp"))
        self.update()

    def _menu(self, i: int):
        from .system import styled_menu
        m = styled_menu(self)
        if i > 0:
            m.addAction("设为默认").triggered.connect(lambda: self._default(i))
        m.addAction("重新定位该城市").triggered.connect(lambda: self._relocate(i))
        a = m.addAction("删除该城市")
        a.setEnabled(len(self.data) > 1)
        a.triggered.connect(lambda: self._remove(i))
        if self.island:
            self.island.locks.add("menu")
            m.aboutToHide.connect(lambda: self.island.locks.discard("menu"))
        m.popup(QtGui.QCursor.pos())

    def _default(self, i):
        self.sel = 0
        self.ctx.weather.make_default(i)

    def _remove(self, i):
        if self.sel >= i and self.sel > 0:
            self.sel -= 1
        self.ctx.weather.remove_city(i)

    def _relocate(self, i):
        """按城市名重新定位：修掉旧版本把「昆山」定位到福建昆山村的坐标。"""
        cs = self.ctx.weather.cities()
        if not (0 <= i < len(cs)):
            return
        self.msg.setText(f"正在重新定位 {cs[i].get('name', '')}…")
        self.ctx.weather.relocate(i)

    def _start_add(self):
        self.add_btn.hide()
        self.add_edit.clear()
        self.add_edit.show()
        self.want_focus()
        self.add_edit.setFocus()
        # 点到输入框（和候选列表）以外的任何地方就取消（灵动岛内外都算）
        import ctypes
        u32 = ctypes.WinDLL("user32")
        self._add_armed = False
        if getattr(self, "_add_watch", None) is None:
            # 只连一次。反复 connect/disconnect 会让 PySide 每次打出
            # 「Failed to disconnect (None) from signal timeout()」污染日志。
            self._add_watch = QtCore.QTimer(self, interval=25)
            self._add_watch.timeout.connect(lambda: self._add_tick(u32))
        self._add_watch.start()

    def _add_tick(self, u32):
        """每 25 ms 瞄一眼：鼠标按在输入框和候选列表之外，就收起添加框。"""
        if not self.add_edit.isVisible():
            self._add_watch.stop()
            return
        down = any(u32.GetAsyncKeyState(k) & 0x8000 for k in (0x01, 0x02))
        if not self._add_armed:
            self._add_armed = not down      # 先等按键松手，避免识别到「点开按钮」那一下
            return
        if not down:
            return
        r = QtCore.QRect(self.add_edit.mapToGlobal(QtCore.QPoint(0, 0)), self.add_edit.size())
        pos = QtGui.QCursor.pos()
        if r.contains(pos):
            return
        if self._cand.isVisible() and self._cand.geometry().contains(pos):
            return                          # 点在候选条目上：交给 CandidateList 处理
        self._end_add()

    def _end_add(self):
        self.add_edit.hide()
        self.add_btn.show()
        self._cand.hide()
        self._cand_timer.stop()
        self._cand_wait.stop()
        self._cand_q = ""                       # 作废正在飞的查询
        if getattr(self, "_add_watch", None) is not None:
            self._add_watch.stop()
        if self.island is not None:
            self.island.release_focus()

    def _text_changed(self, text: str):
        """输入停顿 320 ms 后再查，避免每敲一个字发一次请求。"""
        self._cand_q = ""                       # 文字变了，之前那次查询作废
        self._cand_wait.stop()
        q = (text or "").strip()
        if len(q) < 2:
            self._cand.hide()
            return
        self._cand_timer.start()

    def _query_candidates(self):
        q = self.add_edit.text().strip()
        if not q:
            return
        self._cand_q = q
        self.msg.setText(f"正在查找 {q}…")
        self._cand_wait.start()                 # 兜底：10 s 还没回话就别一直挂着
        self.ctx.weather.search_candidates(q)

    def _cand_timeout(self):
        if not self._cand_q:
            return
        self._cand_q = ""
        self.msg.setText("")
        self._cand.set_items([], hint="查询没有响应，按回车重试或换个写法")
        self._place_cand()

    def _place_cand(self):
        """把候选面板贴到输入框正下方；贴近屏幕底部时翻到上方。"""
        g = self.add_edit.mapToGlobal(QtCore.QPoint(0, self.add_edit.height() + 4))
        scr = self.screen().availableGeometry() if self.screen() else None
        h = self._cand.sizeHint().height()
        if scr and g.y() + h > scr.bottom():
            g = self.add_edit.mapToGlobal(QtCore.QPoint(0, -h - 4))
        self._cand.move(g)
        self._cand.show()
        self._cand.raise_()
        self.want_focus()
        self.add_edit.setFocus()

    def _candidates(self, seq: int, query: str, rows: list, err: str = ""):
        # 按「查询词」判断是不是当前这次的结果。service 的 seq 是它自己的计数器，
        # 和页面上的序号永远不会相等——早先按 seq 比会把所有结果都丢掉，
        # 界面就永远停在「正在查找」。
        if query != self._cand_q or not self.add_edit.isVisible():
            return
        self._cand_q = ""
        self._cand_wait.stop()
        self.msg.setText("")
        if err:
            # 限流 / 网络问题时列表是空的，但**不能说「找不到」**——用户会以为名字写错了。
            why = "查询太频繁被地图服务限流，等一两秒再试" if err == "限流" else "网络不通，稍后再试"
            self._cand.set_items([], hint=why)
        else:
            self._cand.set_items(rows, hint=f"找不到「{query}」，换个写法试试（如「昆山 江苏」）")
        self._place_cand()

    def _pick(self, item: dict):
        """用户在候选列表里点中了某一条：把它落库，不再走「按名字猜」那条路。"""
        self._cand.hide()
        name = str(item.get("name") or "").strip()
        region = str(item.get("region") or "").strip()
        shown = f"{name}（{region}）" if region else name
        self.msg.setText(f"正在添加 {shown}…")
        self._pending_add = True
        self.ctx.weather.add_place(name, item.get("lat"), item.get("lon"), item.get("country", ""))
        self._end_add()

    def _do_add(self):
        """回车：列表里已经有候选就直接选中，否则立刻查一次。"""
        if self._cand.isVisible() and self._cand.items:
            i = self._cand.hover if self._cand.hover >= 0 else 0
            self._pick(self._cand.items[i])
            return
        q = self.add_edit.text().strip()
        if not q:
            return
        self._cand_q = q
        self.msg.setText(f"正在查找 {q}…")
        self._cand_wait.start()
        self.ctx.weather.search_candidates(q)

    def _added(self, ok: bool, text: str):
        self.msg.setText(text)
        adding = getattr(self, "_pending_add", False)
        self._pending_add = False
        if ok and adding:
            self.sel = len(self.data)       # 新城市在末尾，刷新后选中它
        QtCore.QTimer.singleShot(4000, lambda: self.msg.setText(""))

    def eventFilter(self, obj, ev):
        if obj is self.add_edit and ev.type() == QtCore.QEvent.Type.KeyPress:
            k = ev.key()
            if k == Qt.Key.Key_Escape:
                self._end_add()
                return True
            # 候选列表开着时，方向键由它接管，输入框别动光标
            if self._cand.isVisible() and k in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self._cand.items:
                step = 1 if k == Qt.Key.Key_Down else -1
                self._cand.hover = (self._cand.hover + step) % len(self._cand.items)
                self._cand.update()
                return True
        if obj is self.add_edit and ev.type() == QtCore.QEvent.Type.FocusOut and not self.add_edit.text().strip():
            self._end_add()
        return False

    def weather_scene(self) -> str:
        """当前选中城市的背景动效场景名，供 Island._paint_glass 全幅铺满绘制。"""
        return self._scene

    def on_show(self):
        super().on_show()
        if self.data:
            self.select(self.sel)
        if self.island is not None:
            self.island._kick()


class Facts(QtWidgets.QWidget, Themed):
    """详情网格：两行四列的小标签。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[tuple[str, str]] = []
        self.setFixedHeight(44)
        self._hook_theme()

    def set_items(self, items):
        self.items = items
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        cols = 4
        cw = self.width() / cols
        rh = self.height() / 2
        for i, (k, v) in enumerate(self.items[:8]):
            x, y = (i % cols) * cw, (i // cols) * rh
            p.setFont(ui_font(11))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(x, y, 48, rh), Qt.AlignmentFlag.AlignVCenter, k)
            p.setFont(ui_font(12, W.Medium, num=True))
            p.setPen(theme.text())
            p.drawText(QtCore.QRectF(x + 48, y, cw - 50, rh), Qt.AlignmentFlag.AlignVCenter, v)


_ = (cfg, clamp)
