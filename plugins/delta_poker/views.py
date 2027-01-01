# -*- coding: utf-8 -*-
"""三角洲助手子视图：每日密码门（3×2 电子密码槽卡片）与特勤处制造台收益（2×2 四台 Top 3）。"""
from __future__ import annotations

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


def _station_color(place: str) -> QtGui.QColor:
    d, l = _STATION_HEX.get(place, ("#94a3b8", "#475569"))
    return QtGui.QColor(d if theme.dark else l)


def _map_color(name: str) -> QtGui.QColor:
    d, l = _MAP_HEX.get(name, ("#94a3b8", "#475569"))
    return QtGui.QColor(d if theme.dark else l)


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
    """单张地图密码门卡片：4 格独立电子数字槽，左键单击复制 4 位密码。"""

    def __init__(self, map_name: str, parent=None):
        super().__init__(parent)
        self.map_name = map_name
        self._password = "----"
        self._location = ""
        self._copied = False
        self._fancy = False
        self._reset_timer = QtCore.QTimer(self, singleShot=True, timeout=self._clear_copied)
        self.setMinimumHeight(112)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)

    def set_data(self, password: str, location: str, fancy: bool = False) -> None:
        self._password = password or "----"
        self._location = location or ""
        self._fancy = fancy
        tip = f"{self.map_name}：{self._password}（点击复制）"
        if self._location:
            tip += f"\n位置：{self._location}"
        self.setToolTip(tip)
        self.update()

    def flash_copied(self) -> None:
        self._copied = True
        self._reset_timer.start(1300)
        self.update()

    def _clear_copied(self) -> None:
        self._copied = False
        self.update()

    @property
    def password(self) -> str:
        return self._password

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        hov = self._hover.x
        lift = -1.4 * hov if self._fancy else 0.0
        p.translate(r.center().x(), r.center().y() + lift)
        p.scale(s, s)
        p.translate(-r.center())

        mc = _map_color(self.map_name)
        ok_c = QtGui.QColor("#4ade80" if theme.dark else "#15803d")

        # 卡片底色
        bg = QtGui.QColor(theme.card())
        bg.setAlphaF(min(1.0, bg.alphaF() * (0.96 + 0.24 * hov)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 11, 11)

        # 精装模式：左上角特征色径向微光 + 玻璃反光弧
        if self._fancy:
            p.save()
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(r, 11, 11)
            p.setClipPath(clip)
            glow = QtGui.QRadialGradient(r.left() + 24, r.top() + 18, r.width() * 0.72)
            gc = QtGui.QColor(ok_c if self._copied else mc)
            gc.setAlphaF((0.20 if theme.dark else 0.12) + 0.08 * hov)
            glow.setColorAt(0.0, gc)
            glow.setColorAt(1.0, QtGui.QColor(gc.red(), gc.green(), gc.blue(), 0))
            p.setBrush(glow)
            p.drawRect(r)

            spec = QtGui.QLinearGradient(
                r.topLeft(), QtCore.QPointF(r.left() + r.width() * 0.42, r.top() + r.height() * 0.50)
            )
            hi = 0.16 if theme.dark else 0.34
            spec.setColorAt(0.0, QtGui.QColor(255, 255, 255, int(255 * hi)))
            spec.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
            p.setBrush(spec)
            p.drawRect(r)
            p.restore()

        # 外框
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self._copied:
            p.setPen(QtGui.QPen(ok_c, 1.35))
        elif self._fancy:
            bd = QtGui.QColor(mc)
            bd.setAlphaF((0.42 + 0.35 * hov) if theme.dark else (0.34 + 0.32 * hov))
            p.setPen(QtGui.QPen(bd, 1.1))
        else:
            p.setPen(QtGui.QPen(theme.text(0.14 + 0.22 * hov), 1.0))
        p.drawRoundedRect(r, 11, 11)

        # 顶行：地图色标 + 地图名 + 复制反馈胶囊
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ok_c if self._copied else mc)
        p.drawRoundedRect(QtCore.QRectF(r.x() + 10, r.y() + 12, 3.2, 12), 1.6, 1.6)

        p.setFont(ui_font(12, W.DemiBold))
        p.setPen(theme.text(0.92))
        p.drawText(
            QtCore.QRectF(r.x() + 18, r.y() + 9, r.width() - 68, 18),
            Qt.AlignmentFlag.AlignVCenter,
            self.map_name,
        )

        if self._copied:
            pill = QtCore.QRectF(r.right() - 56, r.y() + 9, 46, 18)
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
            p.setPen(theme.text3(0.42 + 0.48 * hov))
            p.drawText(
                QtCore.QRectF(r.right() - 26, r.y() + 9, 16, 18),
                Qt.AlignmentFlag.AlignCenter,
                G.COPY,
            )

        # 中央：4 格独立电子密码槽（Keypad Digits）
        digits = list(self._password[:4].ljust(4, "-"))
        has_pwd = self._password and self._password != "----"
        gap = 6.0
        slot_w = min(36.0, (r.width() - 24.0 - gap * 3) / 4.0)
        slot_h = 40.0
        total_w = slot_w * 4 + gap * 3
        sx = r.center().x() - total_w / 2.0
        sy = r.y() + 34.0

        slot_font = ui_font(22, W.Bold, num=True)
        for i, ch in enumerate(digits):
            sr = QtCore.QRectF(sx + i * (slot_w + gap), sy, slot_w, slot_h)
            s_bg = QtGui.QColor(0, 0, 0, 52 if theme.dark else 16)
            if self._copied:
                s_bd = QtGui.QColor(ok_c)
                s_bd.setAlphaF(0.70)
            elif self._fancy and has_pwd:
                s_bd = QtGui.QColor(mc)
                s_bd.setAlphaF(0.26 + 0.28 * hov)
            else:
                s_bd = theme.text(0.12 + 0.14 * hov)
            p.setBrush(s_bg)
            p.setPen(QtGui.QPen(s_bd, 0.9))
            p.drawRoundedRect(sr, 7, 7)

            # 槽内顶部极淡反光
            if self._fancy and has_pwd:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QtGui.QColor(255, 255, 255, 16 if theme.dark else 40))
                p.drawRoundedRect(QtCore.QRectF(sr.x() + 2, sr.y() + 1.5, sr.width() - 4, 2.2), 1.1, 1.1)

            p.setFont(slot_font)
            p.setPen(theme.text(0.96) if has_pwd else theme.text3(0.42))
            p.drawText(sr, Qt.AlignmentFlag.AlignCenter, ch)

        # 底部位置说明（单行省略）
        loc_rect = QtCore.QRectF(r.x() + 12, r.bottom() - 25, r.width() - 24, 17)
        loc_font = ui_font(10.2, W.Normal)
        p.setFont(loc_font)
        p.setPen(theme.text3(0.76))
        loc_text = self._location or "点击卡片复制 4 位密码"
        elided = QtGui.QFontMetrics(loc_font).elidedText(loc_text, Qt.TextElideMode.ElideRight, int(loc_rect.width()))
        p.drawText(loc_rect, Qt.AlignmentFlag.AlignCenter, elided)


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
    """单个制造台卡片（彩色标题栏 + 分隔光丝 + Top 3 产物行）。"""

    item_copied = QtCore.Signal(str)

    def __init__(self, place: str, label: str, parent=None):
        super().__init__(parent)
        self.place = place
        self.label = label
        self._fancy = False
        self._rows: list[_RecipeRow] = []
        self._hook_theme()

        lay = vbox(spacing=3, margins=(6, 30, 6, 6))
        self.setLayout(lay)
        for i in range(1, 4):
            row = _RecipeRow(i, place)
            row.clicked.connect(lambda r=row: self._on_row_clicked(r))
            self._rows.append(row)
            lay.addWidget(row)

    def set_items(self, items: list[dict], sort_by: str, fancy: bool = False) -> None:
        self._fancy = fancy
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

    def _on_row_clicked(self, row: _RecipeRow) -> None:
        name = row.item_name
        if not name:
            return
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None:
            cb.setText(name)
        row.flash_copied()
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
            glow = QtGui.QRadialGradient(r.left() + 36, r.top() + 14, r.width() * 0.60)
            gc = QtGui.QColor(sc)
            gc.setAlphaF(0.18 if theme.dark else 0.11)
            glow.setColorAt(0.0, gc)
            glow.setColorAt(1.0, QtGui.QColor(sc.red(), sc.green(), sc.blue(), 0))
            p.setBrush(glow)
            p.drawRect(r)
            p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        bd = QtGui.QColor(sc) if self._fancy else theme.text(0.14)
        if self._fancy:
            bd.setAlphaF(0.42 if theme.dark else 0.34)
        p.setPen(QtGui.QPen(bd, 1.0))
        p.drawRoundedRect(r, 11, 11)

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
