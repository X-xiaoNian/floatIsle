# -*- coding: utf-8 -*-
"""三角洲行动 · 改枪码库视图（在线热门 sjz.one + 本地收藏 + 剪贴板智能粘贴导入）。"""
from __future__ import annotations

import math
import time
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.core.bg import run_bg
from floatisle.ui.theme import G, W, icon_font, theme, ui_font
from floatisle.ui.widgets import (
    Hoverable,
    IconButton,
    Label,
    LineEdit,
    PillButton,
    ScrollArea,
    Segmented,
    hbox,
    painter,
    vbox,
)

from .remote import (
    GUNSMITH_CATEGORIES,
    fetch_gunsmith_catalog,
    parse_gun_codes_from_text,
)
from .store import CollectionStore
from .views import draw_foil_sheen, draw_glass_specular

Qt = QtCore.Qt

_GLYPH_STAR_OFF = "\uE734"
_GLYPH_STAR_ON = "\uE735"

_CAT_HEX: dict[str, tuple[str, str]] = {
    "步枪": ("#38bdf8", "#0284c7"),
    "冲锋枪": ("#4ade80", "#15803d"),
    "精准射手步枪": ("#c084fc", "#7e22ce"),
    "狙击步枪": ("#f87171", "#dc2626"),
    "霰弹枪": ("#fb923c", "#c2410c"),
    "其他": ("#94a3b8", "#475569"),
}


def _cat_color(cat: str) -> QtGui.QColor:
    d, l = _CAT_HEX.get(cat, ("#94a3b8", "#475569"))
    return QtGui.QColor(d if theme.dark else l)


def _scene_color(scene: str) -> QtGui.QColor:
    if "绝密" in scene:
        return QtGui.QColor("#fbbf24" if theme.dark else "#b45309")
    if "机密" in scene:
        return QtGui.QColor("#60a5fa" if theme.dark else "#2563eb")
    return QtGui.QColor("#34d399" if theme.dark else "#059669")


def _short_token(code: str) -> str:
    """提取改枪码末尾编码段用于卡片底部紧凑展示。"""
    parts = (code or "").rsplit("-", 1)
    return parts[-1] if parts else code


class _CatChip(Hoverable):
    """顶部紧凑分类筛选胶囊。"""

    def __init__(self, cat_id: str, label: str, parent=None):
        super().__init__(parent)
        self.cat_id = cat_id
        self.label = label
        self._selected = False
        self.setFixedHeight(22)
        fm = QtGui.QFontMetrics(ui_font(10.5, W.DemiBold))
        self.setFixedWidth(fm.horizontalAdvance(label) + 16)

    def set_selected(self, on: bool) -> None:
        if on != self._selected:
            self._selected = on
            self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        hov = self._hover.x
        if self._selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.on_color())
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            fg = theme.on_fg(0.98)
        else:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() * (0.55 + 0.45 * hov)))
            p.setBrush(bg)
            p.setPen(QtGui.QPen(theme.text(0.12 + 0.16 * hov), 0.85))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            fg = theme.text(0.86)
        p.setFont(ui_font(10.5, W.DemiBold if self._selected else W.Medium))
        p.setPen(fg)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.label)


class _GunsmithCard(Hoverable):
    """单套改枪方案卡片：单击复制完整改枪码，右上角内置收藏 / 置顶 / 删除热区。"""

    copy_clicked = QtCore.Signal(dict)
    fav_clicked = QtCore.Signal(dict)
    pin_clicked = QtCore.Signal(dict)
    del_clicked = QtCore.Signal(dict)

    def __init__(
        self,
        item: dict,
        *,
        mine_mode: bool,
        saved: bool,
        fancy: bool,
        parent=None,
    ):
        super().__init__(parent)
        self.item = dict(item)
        self._mine = mine_mode
        self._saved = saved
        self._fancy = fancy
        self._copied = False
        self._mx = 0.5
        self._my = 0.5
        self._wave_start = 0.0
        self._wave_t = 1.0
        self._fx_timer = QtCore.QTimer(self, interval=16, timeout=self._fx_tick)
        self._reset_timer = QtCore.QTimer(self, singleShot=True, timeout=self._clear_copied)
        self.setMouseTracking(fancy)
        self.setFixedHeight(86)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self._update_tooltip()

    def _update_tooltip(self) -> None:
        it = self.item
        lines = [f"{it.get('weapon', '')} · {it.get('title', '')}"]
        if it.get("scene"):
            lines.append(f"推荐战局：{it['scene']}")
        if it.get("summary"):
            lines.append(f"定位：{it['summary']}")
        if it.get("guide"):
            lines.append(f"压枪 / 用法：{it['guide']}")
        lines.append(f"改枪码：{it.get('code', '')}")
        lines.append("左键点击卡片一键复制改枪码")
        self.setToolTip("\n".join(lines))

    def flash_copied(self) -> None:
        self._copied = True
        self._reset_timer.start(1200)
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

    def _action_rects(self) -> list[tuple[str, QtCore.QRectF]]:
        r = QtCore.QRectF(self.rect())
        if self._mine:
            r_del = QtCore.QRectF(r.right() - 26, r.y() + 6, 20, 20)
            r_pin = QtCore.QRectF(r.right() - 48, r.y() + 6, 20, 20)
            return [("pin", r_pin), ("del", r_del)]
        r_fav = QtCore.QRectF(r.right() - 26, r.y() + 6, 20, 20)
        return [("fav", r_fav)]

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self._pressed:
            pos = e.position()
            for kind, ar in self._action_rects():
                if ar.contains(pos):
                    self._pressed = False
                    self._scale.to(1.0)
                    self._kick()
                    if kind == "fav":
                        self.fav_clicked.emit(self.item)
                    elif kind == "pin":
                        self.pin_clicked.emit(self.item)
                    elif kind == "del":
                        self.del_clicked.emit(self.item)
                    return
            if self.rect().contains(pos.toPoint()):
                self._pressed = False
                self._scale.to(1.0)
                self._kick()
                self.copy_clicked.emit(self.item)
                return
        super().mouseReleaseEvent(e)

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        s = self.press_scale()
        hov = self._hover.x
        if abs(s - 1.0) > 0.001:
            p.translate(r.center())
            p.scale(s, s)
            p.translate(-r.center())

        cat = str(self.item.get("category") or "其他")
        cc = _cat_color(cat)
        ok_c = QtGui.QColor("#4ade80" if theme.dark else "#15803d")
        amber = QtGui.QColor("#fbbf24" if theme.dark else "#d97706")

        # 底色（不做悬停上浮位移，保持通透稳重）
        bg = QtGui.QColor(theme.card())
        bg.setAlphaF(min(1.0, bg.alphaF() + ((0.12 if theme.dark else 0.08) if self._fancy else 0.0) + 0.04 * hov))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 10, 10)

        # 精装模式：分类色微光 + 玻璃反光弧
        if self._fancy:
            p.save()
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(r, 10, 10)
            p.setClipPath(clip)
            glow = QtGui.QRadialGradient(r.left() + 24, r.top() + 14, r.width() * 0.65)
            gc = QtGui.QColor(ok_c if self._copied else cc)
            gc.setAlphaF((0.20 if theme.dark else 0.12) + 0.06 * hov)
            glow.setColorAt(0.0, gc)
            glow.setColorAt(1.0, QtGui.QColor(gc.red(), gc.green(), gc.blue(), 0))
            p.setBrush(glow)
            p.drawRect(r)
            p.restore()
            draw_glass_specular(p, r, 10)

        # 边框 + 精装细内框
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self._copied:
            p.setPen(QtGui.QPen(ok_c, 1.3))
        elif self._fancy:
            bd = QtGui.QColor(cc)
            bd.setAlphaF((0.46 + 0.28 * hov) if theme.dark else (0.38 + 0.26 * hov))
            p.setPen(QtGui.QPen(bd, 1.05))
        else:
            p.setPen(QtGui.QPen(theme.text(0.14 + 0.18 * hov), 0.95))
        p.drawRoundedRect(r, 10, 10)
        if self._fancy:
            in_c = QtGui.QColor(ok_c if self._copied else cc)
            in_c.setAlphaF(0.24 if theme.dark else 0.20)
            p.setPen(QtGui.QPen(in_c, 0.7))
            p.drawRoundedRect(r.adjusted(2.5, 2.5, -2.5, -2.5), 7.8, 7.8)

        # 第一行：分类色条 + 武器名 + 战局标签 + 右上操作按钮
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ok_c if self._copied else cc)
        p.drawRoundedRect(QtCore.QRectF(r.x() + 9, r.y() + 10, 3.0, 12), 1.5, 1.5)

        weapon = str(self.item.get("weapon") or "")
        scene = str(self.item.get("scene") or "")
        right_pad = 54 if self._mine else 32
        if self._copied:
            right_pad = max(right_pad, 58)

        w_font = ui_font(11.5, W.DemiBold)
        w_fm = QtGui.QFontMetrics(w_font)
        scene_w = 0
        if scene:
            s_font = ui_font(9.2, W.DemiBold)
            scene_w = QtGui.QFontMetrics(s_font).horizontalAdvance(scene) + 12
        max_w = max(40.0, r.width() - 18 - right_pad - (scene_w + 6 if scene_w else 0))
        w_elided = w_fm.elidedText(weapon, Qt.TextElideMode.ElideRight, int(max_w))
        w_draw_w = min(max_w, float(w_fm.horizontalAdvance(w_elided)) + 2)

        p.setFont(w_font)
        p.setPen(theme.text(0.95))
        p.drawText(
            QtCore.QRectF(r.x() + 16, r.y() + 7, w_draw_w, 18),
            Qt.AlignmentFlag.AlignVCenter,
            w_elided,
        )

        if scene:
            sc = _scene_color(scene)
            sr = QtCore.QRectF(r.x() + 16 + w_draw_w + 5, r.y() + 8.5, scene_w, 15)
            s_bg = QtGui.QColor(sc)
            s_bg.setAlphaF(0.18 if theme.dark else 0.13)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(s_bg)
            p.drawRoundedRect(sr, 4.5, 4.5)
            p.setFont(ui_font(9.2, W.DemiBold))
            p.setPen(sc)
            p.drawText(sr, Qt.AlignmentFlag.AlignCenter, scene)

        # 右上角：已复制胶囊 或 操作小图标
        if self._copied:
            pill = QtCore.QRectF(r.right() - 52, r.y() + 7.5, 44, 17)
            p_bg = QtGui.QColor(ok_c)
            p_bg.setAlphaF(0.22 if theme.dark else 0.16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(p_bg)
            p.drawRoundedRect(pill, 8.5, 8.5)
            p.setFont(ui_font(9.5, W.DemiBold))
            p.setPen(ok_c)
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, "已复制")
        else:
            for kind, ar in self._action_rects():
                p.setFont(icon_font(11.5))
                if kind == "fav":
                    p.setPen(amber if self._saved else theme.text3(0.45 + 0.45 * hov))
                    p.drawText(ar, Qt.AlignmentFlag.AlignCenter, _GLYPH_STAR_ON if self._saved else _GLYPH_STAR_OFF)
                elif kind == "pin":
                    pinned = bool(self.item.get("pinned"))
                    p.setPen(amber if pinned else theme.text3(0.42 + 0.45 * hov))
                    p.drawText(ar, Qt.AlignmentFlag.AlignCenter, G.PIN)
                elif kind == "del":
                    p.setPen(theme.text3(0.40 + 0.48 * hov))
                    p.drawText(ar, Qt.AlignmentFlag.AlignCenter, G.TRASH)

        # 第二行：方案标题
        title_r = QtCore.QRectF(r.x() + 10, r.y() + 28, r.width() - 20, 17)
        t_font = ui_font(11.8, W.DemiBold)
        p.setFont(t_font)
        p.setPen(theme.text(0.92))
        t_text = QtGui.QFontMetrics(t_font).elidedText(
            str(self.item.get("title") or ""), Qt.TextElideMode.ElideRight, int(title_r.width())
        )
        p.drawText(title_r, Qt.AlignmentFlag.AlignVCenter, t_text)

        # 第三行：简介 / 压枪提示
        sub_text = str(self.item.get("summary") or self.item.get("guide") or "点击卡片一键复制改枪码")
        sub_r = QtCore.QRectF(r.x() + 10, r.y() + 46, r.width() - 20, 15)
        sub_font = ui_font(10.0, W.Normal)
        p.setFont(sub_font)
        p.setPen(theme.text3(0.80))
        sub_elided = QtGui.QFontMetrics(sub_font).elidedText(
            sub_text, Qt.TextElideMode.ElideRight, int(sub_r.width())
        )
        p.drawText(sub_r, Qt.AlignmentFlag.AlignVCenter, sub_elided)

        # 底行：改枪码编码胶囊 + 复制小图标
        code_r = QtCore.QRectF(r.x() + 10, r.bottom() - 21, r.width() - 20, 15)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 38 if theme.dark else 14))
        p.drawRoundedRect(code_r, 4.5, 4.5)
        p.setFont(ui_font(9.5, W.Medium, num=True))
        p.setPen(theme.text2(0.82))
        token_text = _short_token(str(self.item.get("code") or ""))
        p.drawText(
            code_r.adjusted(6, 0, -20, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            token_text,
        )
        p.setFont(icon_font(9.5))
        p.setPen(theme.text3(0.55 + 0.40 * hov))
        p.drawText(
            QtCore.QRectF(code_r.right() - 18, code_r.y(), 16, code_r.height()),
            Qt.AlignmentFlag.AlignCenter,
            G.COPY,
        )

        # 精装模式：扑克同款斜向光效（复制扫光波 + 光标跟随折光）
        if self._fancy:
            if self._wave_t < 1.0:
                pos = -0.2 + 1.4 * self._wave_t
                draw_foil_sheen(p, r, 10, pos, holo=True, strength=0.46 * math.sin(math.pi * self._wave_t))
            elif hov > 0.02:
                pos = 0.10 + 0.80 * self._mx + 0.12 * (self._my - 0.5)
                draw_foil_sheen(p, r, 10, pos, holo=True, strength=0.28 * hov)


class GunsmithView(QtWidgets.QWidget):
    """改枪码库视图：在线热门（sjz.one）+ 个人收藏 + 剪贴板智能粘贴导入。"""

    def __init__(
        self,
        store: CollectionStore,
        on_focus: Callable[[], None] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.store = store
        self._on_focus = on_focus
        self._mode = "hot"      # "hot" | "mine"
        self._cat = "all"
        self._query = ""
        self._loading = False
        self._chips: dict[str, _CatChip] = {}
        self._cards: list[_GunsmithCard] = []
        self._build_ui()
        self._render()

    def _build_ui(self) -> None:
        root = vbox(spacing=6, margins=(0, 0, 0, 0))
        self.setLayout(root)

        # 1) 顶栏：热门 / 我的 + 搜索框 + 粘贴导入 + 刷新
        top = hbox(spacing=6)
        self._mode_seg = Segmented(["热门", "我的"], height=24)
        self._mode_seg.changed.connect(self._on_mode_changed)
        top.addWidget(self._mode_seg)

        self._search = LineEdit("搜枪名 / 方案 / 绝密…")
        self._search.setFixedHeight(24)
        self._search.textChanged.connect(self._on_search_changed)
        self._search.installEventFilter(self)
        top.addWidget(self._search, 1)

        self._paste_btn = PillButton("粘贴导入", G.CLIP, height=24)
        self._paste_btn.setToolTip("读取剪贴板中的改枪码（支持批量多行）并收入「我的」")
        self._paste_btn.clicked.connect(self.import_from_clipboard)
        top.addWidget(self._paste_btn)

        self._refresh_btn = IconButton(G.REFRESH, size=24, icon_px=12, tip="刷新在线热门改枪码")
        self._refresh_btn.clicked.connect(lambda: self.refresh(force=True))
        top.addWidget(self._refresh_btn)
        root.addLayout(top)

        # 2) 分类胶囊条 + 状态提示
        cat_bar = hbox(spacing=4)
        for cat_id, label in GUNSMITH_CATEGORIES:
            chip = _CatChip(cat_id, label)
            chip.clicked.connect(lambda c=cat_id: self._on_cat_changed(c))
            self._chips[cat_id] = chip
            cat_bar.addWidget(chip)
        cat_bar.addStretch(1)
        self._status_lbl = Label("改枪码库", px=10.5, weight=W.Normal, level=3)
        cat_bar.addWidget(self._status_lbl)
        root.addLayout(cat_bar)

        # 3) 双列滚动卡片网格（直接挂在 ScrollArea.inner 透明容器上，避免白底）
        self._scroll = ScrollArea()
        self._grid = QtWidgets.QGridLayout(self._scroll.inner)
        self._grid.setContentsMargins(0, 2, 4, 4)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(7)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)
        root.addWidget(self._scroll, 1)

    def eventFilter(self, obj, ev) -> bool:
        if obj is self._search and ev.type() == QtCore.QEvent.Type.MouseButtonPress:
            if self._on_focus is not None:
                self._on_focus()
        return super().eventFilter(obj, ev)

    def set_fancy(self, fancy: bool) -> None:
        self._render()

    def ensure_fresh(self) -> None:
        cache = self.store.gunsmith_cache
        if not cache or (time.time() - float(cache.get("fetched_at") or 0)) > 1800:
            self.refresh(force=False)

    def refresh(self, force: bool = False) -> None:
        if self._loading:
            return
        self._loading = True
        self._status_lbl.setText("正在拉取热门改枪码…")
        run_bg(fetch_gunsmith_catalog, on_done=self._on_done, on_error=self._on_error)

    def _on_done(self, data: dict) -> None:
        self._loading = False
        self.store.save_gunsmith_cache(data)
        self._render()

    def _on_error(self, err: Exception) -> None:
        self._loading = False
        if self.store.gunsmith_cache:
            self._render(status_note="刷新失败，显示缓存")
        else:
            self._status_lbl.setText(f"拉取失败：{err}")

    def _on_mode_changed(self, idx: int) -> None:
        self._mode = "mine" if idx == 1 else "hot"
        self._render()

    def _on_cat_changed(self, cat_id: str) -> None:
        self._cat = cat_id
        self._render()

    def _on_search_changed(self, text: str) -> None:
        self._query = (text or "").strip().lower()
        self._render()

    def import_from_clipboard(self) -> int:
        """从系统剪贴板智能解析改枪码并批量导入「我的」。"""
        cb = QtWidgets.QApplication.clipboard()
        raw = cb.text() if cb is not None else ""
        return self.import_text(raw)

    def import_text(self, text: str) -> int:
        """从给定文本解析改枪码并批量导入「我的」，返回新增条数。"""
        parsed = parse_gun_codes_from_text(text)
        if not parsed:
            self._status_lbl.setText("剪贴板未识别到改枪码")
            return 0
        added = self.store.add_many_gunsmith(parsed)
        self._mode = "mine"
        self._mode_seg.set_index(1)
        if added > 0:
            note = f"已导入 {added} 套改枪码"
        else:
            note = f"识别到 {len(parsed)} 套（均已收藏）"
        self._render(status_note=note)
        return added

    def _filtered_items(self) -> list[dict]:
        if self._mode == "mine":
            source = self.store.my_gunsmith()
        else:
            cache = self.store.gunsmith_cache
            source = list((cache or {}).get("items") or [])

        out: list[dict] = []
        q = self._query
        for it in source:
            if self._cat != "all" and it.get("category") != self._cat:
                continue
            if q:
                hay = " ".join(
                    str(it.get(k) or "") for k in ("weapon", "title", "summary", "guide", "scene", "code", "category")
                ).lower()
                if q not in hay:
                    continue
            out.append(it)
        return out

    def _clear_grid(self) -> None:
        self._cards.clear()
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _render(self, status_note: str = "") -> None:
        for cid, chip in self._chips.items():
            chip.set_selected(cid == self._cat)

        self._clear_grid()
        items = self._filtered_items()
        fancy = self.store.fancy
        mine_mode = self._mode == "mine"

        if not items:
            if mine_mode and not self.store.my_gunsmith():
                msg = "暂无自建收藏 · 在「热门」点星标收藏，或复制改枪码后点「粘贴导入」"
            elif not mine_mode and not self.store.gunsmith_cache:
                msg = "正在等待拉取在线改枪码，点击右上角刷新重试"
            else:
                msg = "没有匹配的改枪方案，换个分类或关键词试试"
            empty = Label(msg, px=11.5, weight=W.Normal, level=3, wrap=True, align=Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(140)
            self._grid.addWidget(empty, 0, 0, 1, 2)
        else:
            for idx, it in enumerate(items):
                saved = self.store.has_my_gunsmith(str(it.get("code") or ""))
                card = _GunsmithCard(it, mine_mode=mine_mode, saved=saved, fancy=fancy)
                card.copy_clicked.connect(lambda data, c=card: self._copy_item(data, c))
                card.fav_clicked.connect(self._toggle_fav)
                card.pin_clicked.connect(self._toggle_pin)
                card.del_clicked.connect(self._delete_mine)
                self._cards.append(card)
                self._grid.addWidget(card, idx // 2, idx % 2)
            # 底部占位避免卡片被拉伸散开
            spacer = QtWidgets.QWidget()
            spacer.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
            self._grid.addWidget(spacer, (len(items) + 1) // 2, 0, 1, 2)

        if status_note:
            self._status_lbl.setText(status_note)
        elif mine_mode:
            self._status_lbl.setText(f"共 {len(items)} 套收藏")
        else:
            cache = self.store.gunsmith_cache
            src = (cache or {}).get("source") or "在线"
            self._status_lbl.setText(f"{src} · {len(items)} 套")

    def _copy_item(self, item: dict, card: _GunsmithCard) -> None:
        code = str(item.get("code") or "").strip()
        if not code:
            return
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None:
            cb.setText(code)
        card.flash_copied()
        self._status_lbl.setText(f"已复制：{item.get('title') or item.get('weapon')}")

    def _toggle_fav(self, item: dict) -> None:
        code = str(item.get("code") or "")
        if self.store.has_my_gunsmith(code):
            self.store.remove_my_gunsmith(code)
            self._render(status_note="已移出「我的」")
        else:
            self.store.add_my_gunsmith(item)
            self._render(status_note="已收藏到「我的」")

    def _toggle_pin(self, item: dict) -> None:
        pinned = self.store.toggle_pin_gunsmith(str(item.get("code") or ""))
        self._render(status_note="已置顶" if pinned else "已取消置顶")

    def _delete_mine(self, item: dict) -> None:
        if self.store.remove_my_gunsmith(str(item.get("code") or "")):
            self._render(status_note="已删除方案")
