# -*- coding: utf-8 -*-
"""三角洲助手子视图：每日密码门（3×2 电子密码槽卡片）与特勤处制造台收益（2×2 四台 Top 3）。"""
from __future__ import annotations

import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.core.bg import run_bg
from floatisle.ui.theme import G, W, icon_font, theme, ui_font
from floatisle.ui.widgets import Hoverable, IconButton, Label, Segmented, Themed, hbox, painter, vbox

from .remote import (
    PASSWORD_MAPS,
    WORKSHOP_PLACES,
    fetch_daily_passwords,
    fetch_workshop_profits,
    format_coins,
    rank_workshop,
)
from .store import CollectionStore

Qt = QtCore.Qt

_STATION_HEX: dict[str, tuple[str, str]] = {
    "tech": ("#60a5fa", "#2563eb"),
    "workbench": ("#fbbf24", "#d97706"),
    "pharmacy": ("#4ade80", "#15803d"),
    "armory": ("#c084fc", "#7e22ce"),
}

# 6 张地图的专属低饱和特征色（暗色 / 浅色）
_MAP_HEX: dict[str, tuple[str, str]] = {
    "零号大坝": ("#38bdf8", "#0284c7"),
    "长弓溪谷": ("#4ade80", "#15803d"),
    "巴克什": ("#fbbf24", "#b45309"),
    "航天基地": ("#818cf8", "#4338ca"),
    "潮汐监狱": ("#f472b6", "#be185d"),
    "AZ3核电站": ("#fb923c", "#c2410c"),
}

_MAP_TAG: dict[str, str] = {
    "零号大坝": "DAM",
    "长弓溪谷": "LAYALI",
    "巴克什": "BRAKKESH",
    "航天基地": "SPACE",
    "潮汐监狱": "PRISON",
    "AZ3核电站": "AZ3",
}


def draw_glass_specular(p: QtGui.QPainter, r: QtCore.QRectF, radius: float) -> None:
    """左上角液态玻璃反光弧（与扑克牌精装模式统一）。"""
    p.save()
    clip = QtGui.QPainterPath()
    clip.addRoundedRect(r, radius, radius)
    p.setClipPath(clip)
    g = QtGui.QLinearGradient(
        r.topLeft(),
        QtCore.QPointF(r.left() + r.width() * 0.44, r.top() + r.height() * 0.56),
    )
    hi = 0.22 if theme.dark else 0.44
    g.setColorAt(0.0, QtGui.QColor(255, 255, 255, int(255 * hi)))
    g.setColorAt(0.55, QtGui.QColor(255, 255, 255, int(255 * hi * 0.18)))
    g.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawRect(r)
    p.restore()


def draw_foil_sheen(
    p: QtGui.QPainter,
    r: QtCore.QRectF,
    radius: float,
    pos: float,
    *,
    holo: bool = False,
    strength: float = 0.34,
) -> None:
    """扑克同款斜向琉璃 / 全息折光扫光带（pos ∈ [-0.3, 1.3]）。"""
    if strength <= 0.005:
        return
    p.save()
    clip = QtGui.QPainterPath()
    clip.addRoundedRect(r, radius, radius)
    p.setClipPath(clip)

    span = r.width() + r.height()
    cx = r.left() - r.height() * 0.35 + span * pos
    band = max(20.0, r.width() * 0.38)
    g = QtGui.QLinearGradient(cx - band, r.top(), cx + band, r.bottom())

    def _c(hex_s: str, a: float) -> QtGui.QColor:
        c = QtGui.QColor(hex_s)
        c.setAlphaF(max(0.0, min(1.0, a)))
        return c

    g.setColorAt(0.0, _c("#ffffff", 0.0))
    if holo:
        g.setColorAt(0.28, _c("#c084fc", strength * 0.65))
        g.setColorAt(0.45, _c("#38bdf8", strength * 0.90))
        g.setColorAt(0.55, _c("#fef08a", strength * 0.95))
        g.setColorAt(0.72, _c("#f472b6", strength * 0.65))
    else:
        g.setColorAt(0.35, _c("#fff8e1", strength * 0.34))
        g.setColorAt(0.50, _c("#ffffff", strength))
        g.setColorAt(0.65, _c("#fff8e1", strength * 0.34))
    g.setColorAt(1.0, _c("#ffffff", 0.0))

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawRect(r)
    p.restore()


def _station_color(place: str) -> QtGui.QColor:
    d, l = _STATION_HEX.get(place, ("#94a3b8", "#475569"))
    return QtGui.QColor(d if theme.dark else l)


def _map_color(name: str) -> QtGui.QColor:
    d, l = _MAP_HEX.get(name, ("#94a3b8", "#475569"))
    return QtGui.QColor(d if theme.dark else l)


def _elide_multiline(text: str, font: QtGui.QFont, max_w: float, max_lines: int) -> str:
    """按像素宽度折行，并在超出 max_lines 行时在末行末尾加省略号，彻底杜绝溢出遮挡。"""
    s = " ".join((text or "").split())
    if not s or max_w <= 8 or max_lines <= 0:
        return ""
    fm = QtGui.QFontMetrics(font)
    lines: list[str] = []
    pos = 0
    n = len(s)
    w_lim = int(max_w)
    while pos < n and len(lines) < max_lines:
        if len(lines) == max_lines - 1:
            rest = s[pos:].strip()
            lines.append(fm.elidedText(rest, Qt.TextElideMode.ElideRight, w_lim))
            pos = n
            break
        # 逐字符累加到即将超宽为止
        end = pos
        while end < n and fm.horizontalAdvance(s[pos : end + 1]) <= w_lim:
            end += 1
        if end == pos:
            end = pos + 1
        lines.append(s[pos:end].rstrip())
        pos = end
        while pos < n and s[pos] == " ":
            pos += 1
    return "\n".join(lines)


def _age_text(ts: int | float | None) -> str:
    if not ts:
        return ""
    diff = max(0, int(time.time() - ts))
    if diff < 60:
        return "刚刚更新"
    if diff < 3600:
        return f"{diff // 60} 分钟前"
    if diff < 86400:
        return f"{diff // 3600} 小时前"
    return f"{diff // 86400} 天前"


class _PasswordCard(Hoverable):
    """单张地图密码门卡片：4 格独立电子数字槽 + 完整多行点位舱 + 扑克同款光效。"""

    def __init__(self, map_name: str, parent=None):
        super().__init__(parent)
        self.map_name = map_name
        self._password = "----"
        self._location = ""
        self._copied = False
        self._fancy = False
        self._mx = 0.5
        self._my = 0.5
        self._wave_start = 0.0
        self._wave_t = 1.0
        self._fx_timer = QtCore.QTimer(self, interval=16, timeout=self._fx_tick)
        self._reset_timer = QtCore.QTimer(self, singleShot=True, timeout=self._clear_copied)
        self.setMinimumHeight(118)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)

    def set_data(self, password: str, location: str, fancy: bool = False) -> None:
        self._password = password or "----"
        self._location = location or ""
        self._fancy = fancy
        self.setMouseTracking(fancy)
        tip = f"{self.map_name}：{self._password}（点击复制）"
        if self._location:
            tip += f"\n位置：{self._location}"
        self.setToolTip(tip)
        self.update()

    def flash_copied(self) -> None:
        self._copied = True
        self._reset_timer.start(1300)
        if self._fancy:
            self._wave_start = time.perf_counter()
            self._wave_t = 0.0
            if not self._fx_timer.isActive():
                self._fx_timer.start()
        self.update()

    def _clear_copied(self) -> None:
        self._copied = False
        self.update()

    def _fx_tick(self) -> None:
        t = (time.perf_counter() - self._wave_start) / 0.34
        if t >= 1.0:
            self._wave_t = 1.0
            self._fx_timer.stop()
        else:
            self._wave_t = t
        self.update()

    def mouseMoveEvent(self, e) -> None:
        super().mouseMoveEvent(e)
        if self._fancy:
            w = max(1, self.width())
            h = max(1, self.height())
            self._mx = max(0.0, min(1.0, e.position().x() / w))
            self._my = max(0.0, min(1.0, e.position().y() / h))
            self.update()

    @property
    def password(self) -> str:
        return self._password

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        hov = self._hover.x
        if abs(s - 1.0) > 0.001:
            p.translate(r.center())
            p.scale(s, s)
            p.translate(-r.center())

        mc = _map_color(self.map_name)
        ok_c = QtGui.QColor("#4ade80" if theme.dark else "#15803d")

        # 卡片底色（不做悬停浮起位移，保持沉稳毛玻璃质感）
        bg = QtGui.QColor(theme.card())
        bg.setAlphaF(min(1.0, bg.alphaF() + ((0.14 if theme.dark else 0.10) if self._fancy else 0.0) + 0.04 * hov))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 11, 11)

        # 精装模式：双角特征色径向光晕 + 玻璃反光弧 + 细内框
        if self._fancy:
            p.save()
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(r, 11, 11)
            p.setClipPath(clip)
            glow = QtGui.QRadialGradient(r.left() + 28, r.top() + 20, r.width() * 0.80)
            gc = QtGui.QColor(ok_c if self._copied else mc)
            gc.setAlphaF((0.24 if theme.dark else 0.15) + 0.06 * hov)
            glow.setColorAt(0.0, gc)
            glow.setColorAt(1.0, QtGui.QColor(gc.red(), gc.green(), gc.blue(), 0))
            p.setBrush(glow)
            p.drawRect(r)

            glow2 = QtGui.QRadialGradient(r.right() - 16, r.bottom() - 12, r.width() * 0.65)
            gc2 = QtGui.QColor(mc)
            gc2.setAlphaF(0.14 if theme.dark else 0.08)
            glow2.setColorAt(0.0, gc2)
            glow2.setColorAt(1.0, QtGui.QColor(mc.red(), mc.green(), mc.blue(), 0))
            p.setBrush(glow2)
            p.drawRect(r)
            p.restore()

            draw_glass_specular(p, r, 11)

        # 外框 + 精装细内框
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self._copied:
            p.setPen(QtGui.QPen(ok_c, 1.35))
        elif self._fancy:
            bd = QtGui.QColor(mc)
            bd.setAlphaF((0.55 + 0.25 * hov) if theme.dark else (0.45 + 0.25 * hov))
            p.setPen(QtGui.QPen(bd, 1.15))
        else:
            p.setPen(QtGui.QPen(theme.text(0.14 + 0.18 * hov), 1.0))
        p.drawRoundedRect(r, 11, 11)

        if self._fancy:
            in_c = QtGui.QColor(ok_c if self._copied else mc)
            in_c.setAlphaF(0.26 if theme.dark else 0.22)
            p.setPen(QtGui.QPen(in_c, 0.75))
            p.drawRoundedRect(r.adjusted(2.8, 2.8, -2.8, -2.8), 8.5, 8.5)

        # 顶行：地图色标 + 地图名 + 英文代号徽标 + 复制反馈
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ok_c if self._copied else mc)
        p.drawRoundedRect(QtCore.QRectF(r.x() + 10, r.y() + 12, 3.4, 13), 1.7, 1.7)

        name_font = ui_font(12.5, W.DemiBold)
        p.setFont(name_font)
        p.setPen(theme.text(0.95))
        name_w = QtGui.QFontMetrics(name_font).horizontalAdvance(self.map_name)
        p.drawText(
            QtCore.QRectF(r.x() + 18, r.y() + 9, name_w + 4, 19),
            Qt.AlignmentFlag.AlignVCenter,
            self.map_name,
        )

        tag = _MAP_TAG.get(self.map_name, "")
        if tag and not self._copied and r.width() > 150:
            tag_font = ui_font(8.8, W.DemiBold)
            tw = QtGui.QFontMetrics(tag_font).horizontalAdvance(tag) + 8
            tag_r = QtCore.QRectF(r.x() + 24 + name_w, r.y() + 11.5, tw, 14)
            if tag_r.right() < r.right() - 28:
                t_bg = QtGui.QColor(mc)
                t_bg.setAlphaF(0.16 if theme.dark else 0.12)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t_bg)
                p.drawRoundedRect(tag_r, 4.0, 4.0)
                p.setFont(tag_font)
                p.setPen(mc)
                p.drawText(tag_r, Qt.AlignmentFlag.AlignCenter, tag)

        if self._copied:
            pill = QtCore.QRectF(r.right() - 56, r.y() + 9.5, 46, 18)
            p_bg = QtGui.QColor(ok_c)
            p_bg.setAlphaF(0.22 if theme.dark else 0.16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(p_bg)
            p.drawRoundedRect(pill, 9, 9)
            p.setFont(ui_font(10, W.DemiBold))
            p.setPen(ok_c)
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, "已复制")
        else:
            p.setFont(icon_font(11.5))
            p.setPen(theme.text3(0.45 + 0.45 * hov))
            p.drawText(
                QtCore.QRectF(r.right() - 26, r.y() + 9.5, 16, 18),
                Qt.AlignmentFlag.AlignCenter,
                G.COPY,
            )

        # 中部：4 格独立电子密码槽
        digits = list(self._password[:4].ljust(4, "-"))
        has_pwd = self._password and self._password != "----"
        gap = 6.0
        slot_w = min(39.0, (r.width() - 22.0 - gap * 3) / 4.0)
        slot_h = 42.0
        total_w = slot_w * 4 + gap * 3
        sx = r.center().x() - total_w / 2.0
        sy = r.y() + 31.0

        slot_font = ui_font(22.5, W.Bold, num=True)
        for i, ch in enumerate(digits):
            sr = QtCore.QRectF(sx + i * (slot_w + gap), sy, slot_w, slot_h)
            s_bg = QtGui.QColor(0, 0, 0, 56 if theme.dark else 16)
            if self._copied:
                s_bd = QtGui.QColor(ok_c)
                s_bd.setAlphaF(0.75)
            elif self._fancy and has_pwd:
                s_bd = QtGui.QColor(mc)
                s_bd.setAlphaF(0.32 + 0.24 * hov)
            else:
                s_bd = theme.text(0.13 + 0.12 * hov)
            p.setBrush(s_bg)
            p.setPen(QtGui.QPen(s_bd, 0.95))
            p.drawRoundedRect(sr, 8, 8)

            if self._fancy and has_pwd:
                # 槽内顶部高光线 + 底部微特征色光条
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QtGui.QColor(255, 255, 255, 20 if theme.dark else 52))
                p.drawRoundedRect(QtCore.QRectF(sr.x() + 3, sr.y() + 1.8, sr.width() - 6, 2.2), 1.1, 1.1)
                bot_bar = QtGui.QColor(ok_c if self._copied else mc)
                bot_bar.setAlphaF(0.50 if theme.dark else 0.42)
                p.setBrush(bot_bar)
                p.drawRoundedRect(QtCore.QRectF(sr.x() + 7, sr.bottom() - 3.6, sr.width() - 14, 1.8), 0.9, 0.9)

            p.setFont(slot_font)
            p.setPen(theme.text(0.96) if has_pwd else theme.text3(0.42))
            p.drawText(sr, Qt.AlignmentFlag.AlignCenter, ch)

        # 下半区：半透明点位信息舱（按可用高度精确折行与末行省略 + 严格裁边，绝不溢出遮挡）
        loc_top = sy + slot_h + 7.0
        loc_h = max(24.0, r.bottom() - loc_top - 8.0)
        loc_box = QtCore.QRectF(r.x() + 9, loc_top, r.width() - 18, loc_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 32 if theme.dark else 10))
        p.drawRoundedRect(loc_box, 7, 7)

        loc_font = ui_font(9.8, W.Normal)
        fm = QtGui.QFontMetrics(loc_font)
        line_h = max(12.0, float(fm.lineSpacing()))
        text_r = loc_box.adjusted(16, 4, -7, -4)
        max_lines = max(1, int(text_r.height() // line_h))
        loc_raw = self._location or "点击卡片复制 4 位密码"
        shown = _elide_multiline(loc_raw, loc_font, text_r.width(), max_lines)
        n_lines = shown.count("\n") + 1

        # 左侧圆点与第一行文字中线对齐
        dot_y = text_r.center().y() - 2.2 if n_lines == 1 else text_r.top() + line_h * 0.5 - 2.2
        dot_c = QtGui.QColor(mc)
        dot_c.setAlphaF(0.78)
        p.setBrush(dot_c)
        p.drawEllipse(QtCore.QRectF(loc_box.x() + 7, dot_y, 4.2, 4.2))

        p.save()
        p.setClipRect(loc_box.adjusted(2, 2, -2, -2))
        p.setFont(loc_font)
        p.setPen(theme.text2(0.86 if self._location else 0.62))
        align = Qt.AlignmentFlag.AlignLeft | (
            Qt.AlignmentFlag.AlignVCenter if n_lines < max_lines else Qt.AlignmentFlag.AlignTop
        )
        p.drawText(text_r, align, shown)
        p.restore()

        # 精装模式：扑克同款斜向光效（复制扫光波 + 光标跟随折光）
        if self._fancy:
            if self._wave_t < 1.0:
                pos = -0.2 + 1.4 * self._wave_t
                draw_foil_sheen(p, r, 11, pos, holo=True, strength=0.46 * math.sin(math.pi * self._wave_t))
            elif hov > 0.02:
                pos = 0.10 + 0.80 * self._mx + 0.12 * (self._my - 0.5)
                draw_foil_sheen(p, r, 11, pos, holo=True, strength=0.30 * hov)


class PasswordsView(QtWidgets.QWidget):
    """每日密码门视图（3×2 六图密码网格 + 自动缓存与后台刷新）。"""

    def __init__(self, store: CollectionStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._loading = False
        self._cards: dict[str, _PasswordCard] = {}
        self._build_ui()
        self._render_cache()

    def _build_ui(self) -> None:
        root = vbox(spacing=8, margins=(0, 0, 0, 0))
        self.setLayout(root)

        bar = hbox(spacing=6)
        self._status_lbl = Label("每日密码门 · 点击卡片复制", px=11.5, weight=W.Medium, level=2)
        bar.addWidget(self._status_lbl, 1)
        self._refresh_btn = IconButton(G.REFRESH, size=24, icon_px=12, tip="刷新今日密码")
        self._refresh_btn.clicked.connect(lambda: self.refresh(force=True))
        bar.addWidget(self._refresh_btn)
        root.addLayout(bar)

        grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)
        grid.setContentsMargins(0, 0, 0, 0)
        for idx, (_, map_name) in enumerate(PASSWORD_MAPS):
            card = _PasswordCard(map_name)
            card.clicked.connect(lambda c=card: self._copy_card(c))
            self._cards[map_name] = card
            grid.addWidget(card, idx // 3, idx % 3)
        root.addLayout(grid, 1)

    def set_fancy(self, fancy: bool) -> None:
        self._render_cache()

    def ensure_fresh(self) -> None:
        cache = self.store.passwords_cache
        if not cache or (time.time() - float(cache.get("fetched_at") or 0)) > 1800:
            self.refresh(force=False)

    def refresh(self, force: bool = False) -> None:
        if self._loading:
            return
        self._loading = True
        self._status_lbl.setText("正在拉取今日密码…")
        run_bg(fetch_daily_passwords, on_done=self._on_done, on_error=self._on_error)

    def _on_done(self, data: dict) -> None:
        self._loading = False
        self.store.save_passwords_cache(data)
        self._render_cache()

    def _on_error(self, err: Exception) -> None:
        self._loading = False
        if self.store.passwords_cache:
            self._render_cache(err_note="刷新失败，显示上次缓存")
        else:
            self._status_lbl.setText(f"拉取失败：{err}")

    def _render_cache(self, err_note: str = "") -> None:
        data = self.store.passwords_cache
        fancy = self.store.fancy
        if not data:
            for card in self._cards.values():
                card.set_data("----", "", fancy=fancy)
            return
        by_name = {it.get("name"): it for it in (data.get("items") or []) if isinstance(it, dict)}
        for name, card in self._cards.items():
            row = by_name.get(name) or {}
            card.set_data(str(row.get("password") or "----"), str(row.get("location") or ""), fancy=fancy)
        ud = data.get("update_date") or ""
        age = _age_text(data.get("fetched_at"))
        parts = [p for p in (f"{ud}每日密码" if ud else "今日密码", age, err_note) if p]
        self._status_lbl.setText(" · ".join(parts))

    def _copy_card(self, card: _PasswordCard) -> None:
        if not card.password or card.password == "----":
            return
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None:
            cb.setText(card.password)
        card.flash_copied()


class _RecipeRow(Hoverable):
    """制造台卡片内的单条产物收益行：金/银/铜排名章 + 相对收益底条 + 点击复制闪烁。"""

    def __init__(self, rank_idx: int, place: str, parent=None):
        super().__init__(parent)
        self._rank = rank_idx
        self._place = place
        self._item: dict | None = None
        self._sort_by = "profit_per_hour"
        self._ratio = 0.0
        self._fancy = False
        self._copied = False
        self._copy_timer = QtCore.QTimer(self, singleShot=True, timeout=self._clear_copied)
        self.setFixedHeight(33)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)

    def set_item(self, item: dict | None, sort_by: str, ratio: float = 0.0, fancy: bool = False) -> None:
        self._item = item
        self._sort_by = sort_by
        self._ratio = max(0.0, min(1.0, ratio))
        self._fancy = fancy
        if not item:
            self.setToolTip("")
        else:
            pph = item.get("profit_per_hour")
            pph_s = f"{format_coins(pph)}/h" if pph is not None else "--"
            prof_s = format_coins(item.get("profit"))
            cost_s = format_coins(item.get("cost")) if item.get("cost") else "--"
            lines = [
                f"{item['name']}（点击复制名称）",
                f"每小时利润：{pph_s}  |  预估总利润：{prof_s}",
                f"材料成本：{cost_s}  |  耗时：{item.get('duration_text', '--')}  |  需 {item.get('req_lv', 1)} 级",
            ]
            mats = item.get("mats") or []
            if mats:
                lines.append("所需材料：" + "、".join(mats))
            self.setToolTip("\n".join(lines))
        self.update()

    def flash_copied(self) -> None:
        self._copied = True
        self._copy_timer.start(1000)
        self.update()

    def _clear_copied(self) -> None:
        self._copied = False
        self.update()

    @property
    def item_name(self) -> str:
        return str((self._item or {}).get("name") or "")

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        if self._item is None:
            if self._rank == 1:
                p.setFont(ui_font(11, W.Normal))
                p.setPen(theme.text3(0.60))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, "暂无数据")
            return

        sc = _station_color(self._place)
        ok_c = QtGui.QColor("#4ade80" if theme.dark else "#15803d")
        hov = self._hover.x
        inner = r.adjusted(2, 1.5, -2, -1.5)

        # 相对收益比例底条（一眼看出 #1 与 #2/#3 的差距）
        if self._ratio > 0.01:
            bar_w = max(14.0, inner.width() * self._ratio)
            bar_r = QtCore.QRectF(inner.x(), inner.y(), bar_w, inner.height())
            bar_c = QtGui.QColor(sc)
            base_a = (0.14 if self._rank == 1 else 0.08) if theme.dark else (0.11 if self._rank == 1 else 0.06)
            bar_c.setAlphaF(base_a + (0.04 if self._fancy else 0.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bar_c)
            p.drawRoundedRect(bar_r, 6, 6)

        if self._copied:
            p.setPen(QtGui.QPen(ok_c, 1.0))
            bg = QtGui.QColor(ok_c)
            bg.setAlphaF(0.14)
            p.setBrush(bg)
            p.drawRoundedRect(inner, 6, 6)
        elif hov > 0.01:
            bg = QtGui.QColor(theme.hover())
            bg.setAlphaF(bg.alphaF() * hov)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(inner, 6, 6)

        # 金 / 银 / 铜排名徽章
        badge_r = QtCore.QRectF(r.x() + 6, r.center().y() - 8.5, 17, 17)
        p.setPen(Qt.PenStyle.NoPen)
        if self._rank == 1:
            p.setBrush(QtGui.QColor("#fbbf24" if theme.dark else "#d97706"))
            fg_rank = QtGui.QColor("#111111" if theme.dark else "#ffffff")
        elif self._rank == 2:
            p.setBrush(QtGui.QColor("#cbd5e1" if theme.dark else "#64748b"))
            fg_rank = QtGui.QColor("#111111" if theme.dark else "#ffffff")
        else:
            p.setBrush(QtGui.QColor("#d97706" if theme.dark else "#b45309"))
            fg_rank = QtGui.QColor("#ffffff")
        p.drawEllipse(badge_r)
        p.setFont(ui_font(9.5, W.Bold, num=True))
        p.setPen(fg_rank)
        p.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, str(self._rank))

        # 右侧：耗时小胶囊 + 利润数字
        pph = self._item.get("profit_per_hour")
        if self._sort_by == "profit" or pph is None:
            val_num = self._item.get("profit")
            val_text = format_coins(val_num)
        else:
            val_num = pph
            val_text = f"{format_coins(pph)}/h"
        dur_text = self._item.get("duration_text") or ""

        val_font = ui_font(11.5, W.Bold, num=True)
        val_w = QtGui.QFontMetrics(val_font).horizontalAdvance(val_text) + 4
        dur_font = ui_font(9.2, W.Medium, num=True)
        show_dur = bool(dur_text and dur_text != "--")
        dur_w = (QtGui.QFontMetrics(dur_font).horizontalAdvance(dur_text) + 10) if show_dur else 0

        right_x = r.right() - 6
        if show_dur:
            pill = QtCore.QRectF(right_x - dur_w, r.center().y() - 8, dur_w, 16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.text(0.09 if theme.dark else 0.07))
            p.drawRoundedRect(pill, 4.5, 4.5)
            p.setFont(dur_font)
            p.setPen(theme.text3(0.85))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, dur_text)
            right_x -= dur_w + 5

        pos_profit = isinstance(val_num, (int, float)) and val_num > 0
        p.setFont(val_font)
        p.setPen(ok_c if pos_profit else theme.text2(0.85))
        p.drawText(
            QtCore.QRectF(right_x - val_w, r.y(), val_w, r.height()),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            val_text,
        )

        # 左侧产物名（自动省略）
        name_x = r.x() + 29
        name_w = max(24.0, right_x - val_w - name_x - 6)
        name_font = ui_font(11.5, W.DemiBold if self._rank == 1 else W.Normal)
        p.setFont(name_font)
        p.setPen(theme.text(0.96 if self._rank == 1 else 0.85))
        elided = QtGui.QFontMetrics(name_font).elidedText(self._item["name"], Qt.TextElideMode.ElideRight, int(name_w))
        p.drawText(QtCore.QRectF(name_x, r.y(), name_w, r.height()), Qt.AlignmentFlag.AlignVCenter, elided)


class _StationCard(QtWidgets.QWidget, Themed):
    """单个制造台卡片（彩色标题栏 + 分隔光丝 + Top 3 产物行 + 精装全息彩虹光效）。"""

    item_copied = QtCore.Signal(str)

    def __init__(self, place: str, label: str, parent=None):
        super().__init__(parent)
        self.place = place
        self.label = label
        self._fancy = False
        self._hovered = False
        self._mx = 0.5
        self._my = 0.5
        self._wave_start = 0.0
        self._wave_t = 1.0
        self._fx_timer = QtCore.QTimer(self, interval=16, timeout=self._fx_tick)
        self._rows: list[_RecipeRow] = []
        self._hook_theme()

        lay = vbox(spacing=3, margins=(6, 30, 6, 6))
        self.setLayout(lay)
        for i in range(1, 4):
            row = _RecipeRow(i, place)
            row.clicked.connect(lambda r=row: self._on_row_clicked(r))
            row.installEventFilter(self)
            self._rows.append(row)
            lay.addWidget(row)

    def set_items(self, items: list[dict], sort_by: str, fancy: bool = False) -> None:
        self._fancy = fancy
        self.setMouseTracking(fancy)
        for row in self._rows:
            row.setMouseTracking(fancy)
        vals: list[float] = []
        for it in items:
            v = it.get("profit") if sort_by == "profit" else it.get("profit_per_hour")
            if v is None:
                v = it.get("profit") or 0
            vals.append(max(0.0, float(v)))
        peak = max(vals) if vals else 0.0

        for i, row in enumerate(self._rows):
            if i < len(items):
                ratio = (vals[i] / peak) if peak > 0 else 0.0
                row.set_item(items[i], sort_by, ratio=ratio, fancy=fancy)
            else:
                row.set_item(None, sort_by, ratio=0.0, fancy=fancy)
        self.update()

    def _fx_tick(self) -> None:
        t = (time.perf_counter() - self._wave_start) / 0.36
        if t >= 1.0:
            self._wave_t = 1.0
            self._fx_timer.stop()
        else:
            self._wave_t = t
        self.update()

    def _update_cursor_pos(self, local_pt: QtCore.QPointF) -> None:
        w = max(1, self.width())
        h = max(1, self.height())
        self._mx = max(0.0, min(1.0, local_pt.x() / w))
        self._my = max(0.0, min(1.0, local_pt.y() / h))
        self._hovered = True
        self.update()

    def eventFilter(self, obj, ev) -> bool:
        if self._fancy and obj in self._rows:
            et = ev.type()
            if et == QtCore.QEvent.Type.MouseMove:
                pt = obj.mapTo(self, ev.position().toPoint())
                self._update_cursor_pos(QtCore.QPointF(pt))
            elif et == QtCore.QEvent.Type.Enter:
                self._hovered = True
                self.update()
        return super().eventFilter(obj, ev)

    def enterEvent(self, e) -> None:
        super().enterEvent(e)
        self._hovered = True
        if self._fancy:
            self.update()

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self._hovered = False
        if self._fancy:
            self.update()

    def mouseMoveEvent(self, e) -> None:
        super().mouseMoveEvent(e)
        if self._fancy:
            self._update_cursor_pos(e.position())

    def _on_row_clicked(self, row: _RecipeRow) -> None:
        name = row.item_name
        if not name:
            return
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None:
            cb.setText(name)
        row.flash_copied()
        if self._fancy:
            self._wave_start = time.perf_counter()
            self._wave_t = 0.0
            if not self._fx_timer.isActive():
                self._fx_timer.start()
            self.update()
        self.item_copied.emit(name)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        sc = _station_color(self.place)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card())
        p.drawRoundedRect(r, 11, 11)

        if self._fancy:
            p.save()
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(r, 11, 11)
            p.setClipPath(clip)
            glow = QtGui.QRadialGradient(r.left() + 36, r.top() + 14, r.width() * 0.65)
            gc = QtGui.QColor(sc)
            gc.setAlphaF(0.20 if theme.dark else 0.12)
            glow.setColorAt(0.0, gc)
            glow.setColorAt(1.0, QtGui.QColor(sc.red(), sc.green(), sc.blue(), 0))
            p.setBrush(glow)
            p.drawRect(r)
            p.restore()
            draw_glass_specular(p, r, 11)

        p.setBrush(Qt.BrushStyle.NoBrush)
        bd = QtGui.QColor(sc) if self._fancy else theme.text(0.14)
        if self._fancy:
            bd.setAlphaF(0.48 if theme.dark else 0.38)
        p.setPen(QtGui.QPen(bd, 1.05 if self._fancy else 1.0))
        p.drawRoundedRect(r, 11, 11)
        if self._fancy:
            in_c = QtGui.QColor(sc)
            in_c.setAlphaF(0.24 if theme.dark else 0.20)
            p.setPen(QtGui.QPen(in_c, 0.7))
            p.drawRoundedRect(r.adjusted(2.6, 2.6, -2.6, -2.6), 8.6, 8.6)

        # 标题栏：色条 + 台名 + 右侧 Top 3 标
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sc)
        p.drawRoundedRect(QtCore.QRectF(r.x() + 10, r.y() + 10, 3.5, 12), 1.8, 1.8)

        p.setFont(ui_font(12, W.DemiBold))
        p.setPen(theme.text(0.94))
        p.drawText(QtCore.QRectF(r.x() + 19, r.y() + 7, r.width() - 68, 18), Qt.AlignmentFlag.AlignVCenter, self.label)

        p.setFont(ui_font(9.5, W.Medium))
        p.setPen(theme.text3(0.65))
        p.drawText(
            QtCore.QRectF(r.right() - 48, r.y() + 7, 38, 18),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            "TOP 3",
        )

        # 标题栏底部分隔细线
        p.setPen(QtGui.QPen(theme.text(0.08), 0.8))
        p.drawLine(QtCore.QPointF(r.x() + 10, r.y() + 27.5), QtCore.QPointF(r.right() - 10, r.y() + 27.5))

        # 精装模式：全息彩虹折光（复制扫光波 + 光标跟随折光）
        if self._fancy:
            if self._wave_t < 1.0:
                pos = -0.2 + 1.4 * self._wave_t
                draw_foil_sheen(p, r, 11, pos, holo=True, strength=0.46 * math.sin(math.pi * self._wave_t))
            elif self._hovered:
                pos = 0.10 + 0.80 * self._mx + 0.12 * (self._my - 0.5)
                draw_foil_sheen(p, r, 11, pos, holo=True, strength=0.28)


class WorkshopView(QtWidgets.QWidget):
    """特勤处 4 台制造收益视图（2×2 卡片 + 时薪/总利润 & 1/2/3 级即时折算）。"""

    def __init__(self, store: CollectionStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._loading = False
        self._stations: dict[str, _StationCard] = {}
        self._build_ui()
        self._render_cache()

    def _build_ui(self) -> None:
        root = vbox(spacing=7, margins=(0, 0, 0, 0))
        self.setLayout(root)

        bar = hbox(spacing=6)
        self._sort_seg = Segmented(["时薪", "总利润"], height=24)
        self._sort_seg.set_index(1 if self.store.workshop_sort == "profit" else 0)
        self._sort_seg.changed.connect(self._on_sort_changed)
        bar.addWidget(self._sort_seg)

        self._lv_seg = Segmented(["3级", "2级", "1级"], height=24)
        self._lv_seg.set_index(max(0, min(2, 3 - self.store.workshop_level)))
        self._lv_seg.changed.connect(self._on_level_changed)
        bar.addWidget(self._lv_seg)

        self._status_lbl = Label("特勤处制造收益", px=11, weight=W.Normal, level=3)
        bar.addWidget(self._status_lbl, 1)

        self._refresh_btn = IconButton(G.REFRESH, size=24, icon_px=12, tip="刷新实时制造收益")
        self._refresh_btn.clicked.connect(lambda: self.refresh(force=True))
        bar.addWidget(self._refresh_btn)
        root.addLayout(bar)

        grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)
        grid.setContentsMargins(0, 0, 0, 0)
        for idx, (place, label) in enumerate(WORKSHOP_PLACES):
            card = _StationCard(place, label)
            card.item_copied.connect(self._on_item_copied)
            self._stations[place] = card
            grid.addWidget(card, idx // 2, idx % 2)
        root.addLayout(grid, 1)

    def set_fancy(self, fancy: bool) -> None:
        self._render_cache()

    def ensure_fresh(self) -> None:
        cache = self.store.workshop_cache
        if not cache or (time.time() - float(cache.get("fetched_at") or 0)) > 600:
            self.refresh(force=False)

    def refresh(self, force: bool = False) -> None:
        if self._loading:
            return
        self._loading = True
        self._status_lbl.setText("正在拉取特勤处行情…")
        run_bg(fetch_workshop_profits, on_done=self._on_done, on_error=self._on_error)

    def _on_sort_changed(self, idx: int) -> None:
        self.store.set_workshop_sort("profit" if idx == 1 else "profit_per_hour")
        self._render_cache()

    def _on_level_changed(self, idx: int) -> None:
        self.store.set_workshop_level(3 - idx)
        self._render_cache()

    def _on_item_copied(self, name: str) -> None:
        self._status_lbl.setText(f"已复制：{name}")

    def _on_done(self, data: dict) -> None:
        self._loading = False
        self.store.save_workshop_cache(data)
        self._render_cache()

    def _on_error(self, err: Exception) -> None:
        self._loading = False
        if self.store.workshop_cache:
            self._render_cache(err_note="刷新失败，显示缓存")
        else:
            self._status_lbl.setText(f"拉取失败：{err}")

    def _render_cache(self, err_note: str = "") -> None:
        data = self.store.workshop_cache
        fancy = self.store.fancy
        sort_by = self.store.workshop_sort
        if not data:
            for st in self._stations.values():
                st.set_items([], sort_by, fancy=fancy)
            return
        ranked = rank_workshop(data, level=self.store.workshop_level, sort_by=sort_by, top_n=3)
        for place, st in self._stations.items():
            st.set_items(ranked.get(place) or [], sort_by, fancy=fancy)
        src = data.get("source") or ""
        age = _age_text(data.get("fetched_at"))
        parts = [p for p in (src, age, err_note) if p]
        self._status_lbl.setText(" · ".join(parts))
