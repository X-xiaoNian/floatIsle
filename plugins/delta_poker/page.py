# -*- coding: utf-8 -*-
"""三角洲行动 · 阿萨拉扑克牌收藏册页面。

一屏（616 × 388）免滚动呈现全套 55 件：
- 顶栏：普通「阿萨拉」/「炫彩」切换 + 总进度 + 「全部 / 缺牌 / 已收」筛选 + 清空确认
- 品质分段进度条
- 顶稀区：阿萨拉牌盒 / 大王 / 小王
- 4 花色 × 13 点数固定坐标扑克矩阵（筛选与地图高亮均不打乱牌位）
- 底部「去哪刷」地图缺口条（点击就地高亮该地图推荐刷取的卡牌）
"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.ui.pages.base import Page
from floatisle.ui.theme import G, W, icon_font, theme, ui_font
from floatisle.ui.widgets import Hoverable, IconButton, Label, Segmented, Themed, hbox, painter, vbox

from .catalog import (
    CARD_BY_ID,
    DECK_NORMAL,
    DECK_PRISM,
    DECKS,
    MAPS,
    POKER_CARDS,
    RARITY_HEX,
    RARITY_LABEL,
    RARITY_ORDER,
    SPECIAL_CARDS,
    SUITS,
    TOTAL_COUNT,
    CardSpec,
    progress_stats,
    suit_card_ids,
)
from .store import CollectionStore

Qt = QtCore.Qt

FILTER_ALL = "all"
FILTER_MISSING = "missing"
FILTER_OWNED = "owned"
_FILTER_KEYS = (FILTER_ALL, FILTER_MISSING, FILTER_OWNED)

# 导航栏图标：Segoe Fluent Icons Game 图标
_GLYPH_GAME = "\uE7FC"


def _rarity_color(rarity: str) -> QtGui.QColor:
    dark_hex, light_hex = RARITY_HEX.get(rarity, ("#94a3b8", "#475569"))
    return QtGui.QColor(dark_hex if theme.dark else light_hex)


def _suit_color(is_red: bool, alpha: float = 1.0) -> QtGui.QColor:
    if is_red:
        c = QtGui.QColor("#ff6b6b" if theme.dark else "#d63031")
        c.setAlphaF(alpha)
        return c
    return theme.text(alpha)


def _prism_gradient(r: QtCore.QRectF) -> QtGui.QLinearGradient:
    g = QtGui.QLinearGradient(r.topLeft(), r.topRight())
    if theme.dark:
        g.setColorAt(0.0, QtGui.QColor("#c084fc"))
        g.setColorAt(0.5, QtGui.QColor("#38bdf8"))
        g.setColorAt(1.0, QtGui.QColor("#f472b6"))
    else:
        g.setColorAt(0.0, QtGui.QColor("#7e22ce"))
        g.setColorAt(0.5, QtGui.QColor("#0284c7"))
        g.setColorAt(1.0, QtGui.QColor("#db2777"))
    return g


def _card_tooltip(card: CardSpec, owned: bool, prism: bool) -> str:
    prefix = "炫彩 · " if prism else ""
    state = "已获得（左键取消）" if owned else "未获得（左键标记）"
    rlabel = RARITY_LABEL.get(card.rarity, card.rarity)
    return (
        f"{prefix}{card.name}  [{rlabel}品质]\n"
        f"状态：{state}\n"
        f"推荐地图：{card.map_name}\n"
        f"高爆容器：{card.containers}"
    )


class _RarityProgressBar(QtWidgets.QWidget, Themed):
    """按品质分段的细进度条；炫彩模式下改为流光渐变。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._by_rarity: dict[str, int] = {r: 0 for r in RARITY_ORDER}
        self._total = TOTAL_COUNT
        self._count = 0
        self._prism = False
        self.setFixedHeight(5)
        self._hook_theme()

    def set_data(self, stats: dict, prism: bool) -> None:
        self._by_rarity = dict(stats["by_rarity"])
        self._total = max(1, int(stats["total"]))
        self._count = int(stats["count"])
        self._prism = prism
        self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        rad = r.height() / 2.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(r, rad, rad)
        if self._count <= 0:
            return

        clip = QtGui.QPainterPath()
        clip.addRoundedRect(r, rad, rad)
        p.setClipPath(clip)

        if self._prism:
            w = r.width() * (self._count / self._total)
            fill = QtCore.QRectF(r.x(), r.y(), max(rad * 2, w), r.height())
            p.setBrush(_prism_gradient(r))
            p.drawRect(fill)
            return

        x = r.x()
        for rarity in RARITY_ORDER:
            n = self._by_rarity.get(rarity, 0)
            if n <= 0:
                continue
            seg_w = r.width() * (n / self._total)
            p.setBrush(_rarity_color(rarity))
            p.drawRect(QtCore.QRectF(x, r.y(), seg_w + 0.6, r.height()))
            x += seg_w


class _SpecialCard(Hoverable):
    """顶稀横卡（阿萨拉牌盒 / 大王 / 小王）。"""

    def __init__(self, card: CardSpec, parent=None):
        super().__init__(parent)
        self.card = card
        self._owned = False
        self._dimmed = False
        self._prism = False
        self.setFixedHeight(46)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)

    def set_state(self, owned: bool, dimmed: bool, prism: bool) -> None:
        self._owned = owned
        self._dimmed = dimmed
        self._prism = prism
        self.setToolTip(_card_tooltip(self.card, owned, prism))
        self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        if self._dimmed:
            p.setOpacity(0.24)

        rc = _rarity_color(self.card.rarity)
        hov = self._hover.x

        # 底色与描边
        if self._owned:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() + (0.14 if theme.dark else 0.10) + 0.06 * hov))
            border = QtGui.QColor(rc)
            border.setAlphaF(0.68 if theme.dark else 0.55)
            pen = QtGui.QPen(border, 1.2)
        else:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(bg.alphaF() * (0.48 + 0.25 * hov))
            border = theme.text(0.18 + 0.18 * hov)
            pen = QtGui.QPen(border, 1.0, Qt.PenStyle.DashLine)

        p.setBrush(bg)
        p.setPen(pen)
        p.drawRoundedRect(r, 10, 10)

        # 左侧品质光条
        bar = QtCore.QRectF(r.x() + 5, r.y() + 8, 3.5, r.height() - 16)
        p.setPen(Qt.PenStyle.NoPen)
        if self._owned and self._prism:
            p.setBrush(_prism_gradient(QtCore.QRectF(r.x(), r.y(), r.width(), 4)))
        else:
            bar_c = QtGui.QColor(rc)
            if not self._owned:
                bar_c.setAlphaF(0.45)
            p.setBrush(bar_c)
        p.drawRoundedRect(bar, 1.8, 1.8)

        # 主标题 + 副标题（品质 · 地图）
        tx = r.x() + 15
        tw = r.width() - 44
        p.setFont(ui_font(12.5, W.DemiBold if self._owned else W.Medium))
        p.setPen(theme.text(0.95) if self._owned else theme.text2(0.75))
        p.drawText(QtCore.QRectF(tx, r.y() + 6, tw, 18), Qt.AlignmentFlag.AlignVCenter, self.card.name)

        sub = f"{RARITY_LABEL[self.card.rarity]} · {self.card.map_name}"
        p.setFont(ui_font(10.5, W.Normal))
        p.setPen(theme.text3(0.85 if self._owned else 0.7))
        p.drawText(QtCore.QRectF(tx, r.y() + 24, tw, 15), Qt.AlignmentFlag.AlignVCenter, sub)

        # 右侧状态圆章
        badge = QtCore.QRectF(r.right() - 25, r.center().y() - 9, 18, 18)
        if self._owned:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(rc)
            p.drawEllipse(badge)
            p.setFont(icon_font(10))
            p.setPen(QtGui.QColor("#ffffff"))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, G.CHECK)
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(theme.text(0.24 + 0.16 * hov), 1.2))
            p.drawEllipse(badge)


class _PokerTile(Hoverable):
    """4×13 矩阵中的单张微缩扑克牌。"""

    def __init__(self, card: CardSpec, parent=None):
        super().__init__(parent)
        self.card = card
        self._owned = False
        self._dimmed = False
        self._prism = False
        self.setFixedHeight(44)
        self.setMinimumWidth(36)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)

    def set_state(self, owned: bool, dimmed: bool, prism: bool) -> None:
        self._owned = owned
        self._dimmed = dimmed
        self._prism = prism
        self.setToolTip(_card_tooltip(self.card, owned, prism))
        self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        if self._dimmed:
            p.setOpacity(0.20)

        rc = _rarity_color(self.card.rarity)
        hov = self._hover.x

        if self._owned:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() + (0.16 if theme.dark else 0.12) + 0.06 * hov))
            border = QtGui.QColor(rc)
            border.setAlphaF(0.62 if theme.dark else 0.50)
            p.setBrush(bg)
            p.setPen(QtGui.QPen(border, 1.1))
            p.drawRoundedRect(r, 7, 7)

            # 顶部品质光带
            stripe = QtCore.QRectF(r.x() + 5, r.y() + 2.5, r.width() - 10, 2.8)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_prism_gradient(stripe) if self._prism else rc)
            p.drawRoundedRect(stripe, 1.4, 1.4)

            # 右上角小勾
            p.setFont(icon_font(8))
            p.setPen(rc)
            p.drawText(
                QtCore.QRectF(r.right() - 12, r.y() + 5, 10, 10),
                Qt.AlignmentFlag.AlignCenter,
                G.CHECK,
            )

            # 牌面点数 + 小花色
            p.setFont(ui_font(13, W.Bold, num=True))
            p.setPen(_suit_color(self.card.is_red_suit, 0.96))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 10, r.width(), 19),
                Qt.AlignmentFlag.AlignCenter,
                self.card.rank,
            )
            p.setFont(ui_font(9.5, W.Normal))
            p.setPen(_suit_color(self.card.is_red_suit, 0.72))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 28, r.width(), 13),
                Qt.AlignmentFlag.AlignCenter,
                self.card.suit_sym,
            )
        else:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(bg.alphaF() * (0.38 + 0.30 * hov))
            border = theme.text(0.15 + 0.20 * hov)
            p.setBrush(bg)
            p.setPen(QtGui.QPen(border, 0.9, Qt.PenStyle.DashLine))
            p.drawRoundedRect(r, 7, 7)

            # 左上角品质小色点
            dot = QtGui.QColor(rc)
            dot.setAlphaF(0.68 + 0.25 * hov)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot)
            p.drawEllipse(QtCore.QRectF(r.x() + 4.5, r.y() + 4.5, 4.2, 4.2))

            # 暗态点数
            p.setFont(ui_font(12.5, W.Medium, num=True))
            p.setPen(theme.text3(0.75 + 0.20 * hov))
            p.drawText(
                QtCore.QRectF(r.x(), r.y() + 11, r.width(), 22),
                Qt.AlignmentFlag.AlignCenter,
                self.card.rank,
            )


class _SuitHeader(Hoverable):
    """行首花色标：显示花色与当前收集数，右键可整行全选/清空。"""

    def __init__(self, suit_id: str, sym: str, cn_name: str, is_red: bool, parent=None):
        super().__init__(parent)
        self.suit_id = suit_id
        self.sym = sym
        self.cn_name = cn_name
        self.is_red = is_red
        self._count = 0
        self.setFixedSize(28, 44)
        self.setToolTip(f"{cn_name}（右键可整行全选 / 清空）")

    def set_count(self, n: int) -> None:
        if n != self._count:
            self._count = n
            self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        if self._hover.x > 0.01:
            bg = QtGui.QColor(theme.hover())
            bg.setAlphaF(bg.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r.adjusted(1, 2, -1, -2), 7, 7)

        p.setFont(ui_font(15, W.DemiBold))
        p.setPen(_suit_color(self.is_red, 0.92))
        p.drawText(QtCore.QRectF(r.x(), r.y() + 5, r.width(), 20), Qt.AlignmentFlag.AlignCenter, self.sym)

        p.setFont(ui_font(9.5, W.Medium, num=True))
        done = self._count >= 13
        p.setPen(_rarity_color("green") if done else theme.text3(0.85))
        p.drawText(
            QtCore.QRectF(r.x(), r.y() + 26, r.width(), 13),
            Qt.AlignmentFlag.AlignCenter,
            f"{self._count}/13",
        )


class _MapPill(Hoverable):
    """底部「去哪刷」地图胶囊：显示该图缺牌数，点击就地高亮对应卡牌。"""

    def __init__(self, map_id: str, map_name: str, parent=None):
        super().__init__(parent)
        self.map_id = map_id
        self.map_name = map_name
        self._missing = 0
        self._selected = False
        self.setFixedHeight(26)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)

    def set_state(self, missing: int, selected: bool) -> None:
        self._missing = missing
        self._selected = selected
        if missing == 0:
            self.setToolTip(f"{self.map_name}：推荐卡牌已全部毕业（点击仍可高亮查看）")
        else:
            self.setToolTip(f"{self.map_name}：还缺 {missing} 张推荐卡牌（点击高亮）")
        self.update()

    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        hov = self._hover.x

        if self._selected:
            bg = QtGui.QColor(theme.on_color())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            fg = theme.on_fg(0.98)
        else:
            bg = QtGui.QColor(theme.card())
            bg.setAlphaF(min(1.0, bg.alphaF() * (0.65 + 0.35 * hov)))
            p.setBrush(bg)
            p.setPen(QtGui.QPen(theme.text(0.14 + 0.16 * hov), 0.9))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            fg = theme.text(0.88) if self._missing > 0 else theme.text3(0.75)

        suffix = "✓" if self._missing == 0 else f"缺{self._missing}"
        p.setFont(ui_font(11, W.DemiBold if self._selected else W.Medium))
        p.setPen(fg)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, f"{self.map_name} {suffix}")


class DeltaPokerPage(Page):
    """三角洲行动 · 阿萨拉扑克牌收藏册插件页。"""

    key = "delta_poker"
    glyph = _GLYPH_GAME
    title = "阿萨拉牌"
    height = 388

    def __init__(self, ctx=None, store: CollectionStore | None = None):
        super().__init__(ctx)
        self.store = store if store is not None else CollectionStore(ctx)
        self._filter = FILTER_ALL
        self._map_filter: str | None = None

        self._special_widgets: dict[str, _SpecialCard] = {}
        self._poker_widgets: dict[str, _PokerTile] = {}
        self._suit_headers: dict[str, _SuitHeader] = {}
        self._map_pills: dict[str, _MapPill] = {}

        self._build_ui()
        self._sync_ui()

    def _build_ui(self) -> None:
        root = vbox(spacing=8, margins=(4, 2, 4, 4))
        self.setLayout(root)

        # 1) 顶栏：卡组切换 + 总进度 + 筛选 + 清空
        top = hbox(spacing=8)
        self._deck_seg = Segmented([label for _, label in DECKS], height=26)
        self._deck_seg.set_index(1 if self.store.deck == DECK_PRISM else 0)
        self._deck_seg.changed.connect(self._on_deck_changed)
        top.addWidget(self._deck_seg)

        self._summary_lbl = Label("0/55 · 0%", px=12.5, weight=W.DemiBold, num=True)
        top.addWidget(self._summary_lbl, 1)

        self._filter_seg = Segmented(["全部", "缺牌", "已收"], height=26)
        self._filter_seg.changed.connect(self._on_filter_changed)
        top.addWidget(self._filter_seg)

        self._reset_btn = IconButton(G.TRASH, size=26, icon_px=13, tip="清空当前进度")
        self._reset_btn.clicked.connect(self._open_reset_menu)
        top.addWidget(self._reset_btn)
        root.addLayout(top)

        # 2) 分段进度条
        self._progress = _RarityProgressBar()
        root.addWidget(self._progress)

        # 3) 顶稀三卡（牌盒 / 大王 / 小王）
        sp_row = hbox(spacing=8)
        for card in SPECIAL_CARDS:
            w = _SpecialCard(card)
            w.clicked.connect(lambda cid=card.id: self._on_card_clicked(cid))
            self._special_widgets[card.id] = w
            sp_row.addWidget(w, 1)
        root.addLayout(sp_row)

        # 4) 4×13 扑克矩阵
        grid_box = vbox(spacing=5)
        for suit_id, sym, cn_name, is_red in SUITS:
            row = hbox(spacing=4)
            hdr = _SuitHeader(suit_id, sym, cn_name, is_red)
            hdr.right_clicked.connect(lambda s=suit_id, h=hdr: self._open_suit_menu(s, h))
            hdr.clicked.connect(lambda s=suit_id, h=hdr: self._open_suit_menu(s, h))
            self._suit_headers[suit_id] = hdr
            row.addWidget(hdr)

            for card in POKER_CARDS:
                if card.suit != suit_id:
                    continue
                tile = _PokerTile(card)
                tile.clicked.connect(lambda cid=card.id: self._on_card_clicked(cid))
                self._poker_widgets[card.id] = tile
                row.addWidget(tile, 1)
            grid_box.addLayout(row)
        root.addLayout(grid_box)

        # 5) 底部「去哪刷」地图缺口条
        bot = hbox(spacing=6)
        bot.addWidget(Label("去哪刷", px=11, weight=W.Medium, level=3))
        for map_id, map_name in MAPS:
            pill = _MapPill(map_id, map_name)
            pill.clicked.connect(lambda mid=map_id: self._on_map_clicked(mid))
            self._map_pills[map_id] = pill
            bot.addWidget(pill, 1)
        root.addLayout(bot)

    # ------------------------------------------------------------ 交互槽

    def _on_deck_changed(self, idx: int) -> None:
        deck = DECK_PRISM if idx == 1 else DECK_NORMAL
        self.store.set_deck(deck)
        self._sync_ui()

    def _on_filter_changed(self, idx: int) -> None:
        if 0 <= idx < len(_FILTER_KEYS):
            self._filter = _FILTER_KEYS[idx]
            self._sync_ui()

    def _on_map_clicked(self, map_id: str) -> None:
        self._map_filter = None if self._map_filter == map_id else map_id
        self._sync_ui()

    def _on_card_clicked(self, card_id: str) -> None:
        before = len(self.store.owned())
        present = self.store.toggle(card_id)
        after = len(self.store.owned())
        self._sync_ui()
        if present and before < TOTAL_COUNT and after == TOTAL_COUNT:
            self._celebrate_complete()

    def _open_suit_menu(self, suit_id: str, anchor: QtWidgets.QWidget) -> None:
        cids = suit_card_ids(suit_id)
        owned = self.store.owned()
        suit_cn = next((cn for sid, _, cn, _ in SUITS if sid == suit_id), suit_id)
        all_owned = all(cid in owned for cid in cids)
        any_owned = any(cid in owned for cid in cids)

        menu = self._make_menu()
        if not all_owned:
            act_all = menu.addAction(f"全选 {suit_cn}（13 张）")
            act_all.triggered.connect(lambda: self._batch_suit(cids, True))
        if any_owned:
            act_clear = menu.addAction(f"清空 {suit_cn}")
            act_clear.triggered.connect(lambda: self._batch_suit(cids, False))
        menu.exec(anchor.mapToGlobal(QtCore.QPoint(0, anchor.height())))

    def _batch_suit(self, cids: list[str], present: bool) -> None:
        before = len(self.store.owned())
        if self.store.set_many(cids, present):
            after = len(self.store.owned())
            self._sync_ui()
            if present and before < TOTAL_COUNT and after == TOTAL_COUNT:
                self._celebrate_complete()

    def _open_reset_menu(self) -> None:
        deck_label = "炫彩" if self.store.deck == DECK_PRISM else "阿萨拉"
        count = len(self.store.owned())
        menu = self._make_menu()
        if count == 0:
            act = menu.addAction(f"「{deck_label}」当前已为空")
            act.setEnabled(False)
        else:
            act = menu.addAction(f"确认清空「{deck_label}」全部 {count} 项标记")
            act.triggered.connect(self._clear_current)
        menu.exec(self._reset_btn.mapToGlobal(QtCore.QPoint(0, self._reset_btn.height())))

    def _clear_current(self) -> None:
        if self.store.clear():
            self._sync_ui()

    def _make_menu(self) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self)
        bg, fg, bd = theme.menu_qss()
        menu.setStyleSheet(
            f"QMenu {{ background: {bg}; color: {fg}; border: 1px solid {bd}; "
            f"border-radius: 10px; padding: 4px; }}"
            f"QMenu::item {{ padding: 6px 14px; border-radius: 6px; }}"
            f"QMenu::item:selected {{ background: rgba(128,128,128,0.22); }}"
        )
        return menu

    def _celebrate_complete(self) -> None:
        deck_label = "炫彩扑克牌" if self.store.deck == DECK_PRISM else "阿萨拉扑克牌"
        island = self.island or getattr(self.ctx, "island", None)
        if island is not None and hasattr(island, "activity"):
            try:
                island.activity(G.CHECK, f"{deck_label} 55/55 全图鉴集齐！")
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ 视图同步

    def _is_dimmed(self, card: CardSpec, owned: bool) -> bool:
        if self._filter == FILTER_MISSING and owned:
            return True
        if self._filter == FILTER_OWNED and not owned:
            return True
        if self._map_filter is not None and card.map_id != self._map_filter:
            return True
        return False

    def _sync_ui(self) -> None:
        owned = self.store.owned()
        prism = self.store.deck == DECK_PRISM
        stats = progress_stats(owned)

        self._summary_lbl.setText(
            f"已收 {stats['count']}/{stats['total']} · {stats['pct']}%"
        )
        self._progress.set_data(stats, prism=prism)

        for cid, w in self._special_widgets.items():
            card = CARD_BY_ID[cid]
            has = cid in owned
            w.set_state(has, self._is_dimmed(card, has), prism)

        for cid, tile in self._poker_widgets.items():
            card = CARD_BY_ID[cid]
            has = cid in owned
            tile.set_state(has, self._is_dimmed(card, has), prism)

        for suit_id, hdr in self._suit_headers.items():
            hdr.set_count(sum(1 for cid in suit_card_ids(suit_id) if cid in owned))

        by_map = stats["by_map_missing"]
        for map_id, pill in self._map_pills.items():
            pill.set_state(by_map.get(map_id, 0), selected=(self._map_filter == map_id))
