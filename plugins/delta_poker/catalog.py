# -*- coding: utf-8 -*-
"""三角洲行动 · 阿萨拉扑克牌收藏册目录与统计（纯 Python，无 Qt 依赖）。

全套共 55 件：
- 顶稀（3 件）：阿萨拉牌盒（红）、大王（红）、小王（金）
- 扑克（52 张）：4 花色（♠ ♥ ♣ ♦）× 13 点数（A, 2–10, J, Q, K）
  - 紫：4 张 A（长弓溪谷）
  - 蓝：12 张 J / Q / K（AZ3 核电站）
  - 绿：36 张 2–10（巴克什集市）

同时支持两套独立收藏进度：普通「阿萨拉」与 S12 限定「炫彩」。
"""
from __future__ import annotations

from dataclasses import dataclass

DECK_NORMAL = "normal"
DECK_PRISM = "prism"
DECKS: tuple[tuple[str, str], ...] = (
    (DECK_NORMAL, "阿萨拉"),
    (DECK_PRISM, "炫彩"),
)

RARITY_ORDER: tuple[str, ...] = ("red", "gold", "purple", "blue", "green")
RARITY_LABEL: dict[str, str] = {
    "red": "红色",
    "gold": "金色",
    "purple": "紫色",
    "blue": "蓝色",
    "green": "绿色",
}
# 品质色：(暗色主题 hex, 浅色主题 hex) —— 保证在深浅两套毛玻璃上都清晰
RARITY_HEX: dict[str, tuple[str, str]] = {
    "red": ("#ff5c5c", "#d93025"),
    "gold": ("#fbbf24", "#c67d00"),
    "purple": ("#c084fc", "#7e22ce"),
    "blue": ("#60a5fa", "#2563eb"),
    "green": ("#4ade80", "#15803d"),
}

SUITS: tuple[tuple[str, str, str, bool], ...] = (
    ("spade", "♠", "黑桃", False),
    ("heart", "♥", "红桃", True),
    ("club", "♣", "梅花", False),
    ("diamond", "♦", "方块", True),
)

RANKS: tuple[str, ...] = (
    "A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K",
)

MAPS: tuple[tuple[str, str], ...] = (
    ("dam", "零号大坝"),
    ("layali", "长弓溪谷"),
    ("az3", "AZ3"),
    ("brakkesh", "巴克什"),
)


@dataclass(frozen=True)
class CardSpec:
    """单张收藏卡牌（或牌盒）的静态规格。"""
    id: str
    name: str
    short: str
    rarity: str
    kind: str            # "special" | "poker"
    map_id: str
    map_name: str
    containers: str
    suit: str = ""       # spade / heart / club / diamond / ""
    suit_sym: str = ""
    rank: str = ""
    is_red_suit: bool = False


def _build_catalog() -> tuple[CardSpec, ...]:
    items: list[CardSpec] = [
        CardSpec(
            id="box",
            name="阿萨拉牌盒",
            short="牌盒",
            rarity="red",
            kind="special",
            map_id="dam",
            map_name="零号大坝",
            containers="大小保险 / 鸟窝 / 隐藏彩蛋木盒",
        ),
        CardSpec(
            id="joker_big",
            name="大王",
            short="大王",
            rarity="red",
            kind="special",
            map_id="dam",
            map_name="零号大坝",
            containers="高级保险箱 / 绝密物资容器",
        ),
        CardSpec(
            id="joker_small",
            name="小王",
            short="小王",
            rarity="gold",
            kind="special",
            map_id="dam",
            map_name="全图 / 零号大坝",
            containers="大型保险箱 / 绝密容器",
        ),
    ]
    for suit_id, sym, suit_cn, is_red in SUITS:
        for rank in RANKS:
            if rank == "A":
                rarity = "purple"
                map_id, map_name = "layali", "长弓溪谷"
                containers = "中型保险箱 / 旅行包"
            elif rank in ("J", "Q", "K"):
                rarity = "blue"
                map_id, map_name = "az3", "AZ3 核电站"
                containers = "普通与机密容器 / 露天刷新点"
            else:
                rarity = "green"
                map_id, map_name = "brakkesh", "巴克什集市"
                containers = "各类常规物资容器（避开武器箱/电脑/医疗包）"
            items.append(
                CardSpec(
                    id=f"{suit_id}_{rank}",
                    name=f"{suit_cn} {rank}",
                    short=rank,
                    rarity=rarity,
                    kind="poker",
                    map_id=map_id,
                    map_name=map_name,
                    containers=containers,
                    suit=suit_id,
                    suit_sym=sym,
                    rank=rank,
                    is_red_suit=is_red,
                )
            )
    return tuple(items)


CATALOG: tuple[CardSpec, ...] = _build_catalog()
CARD_BY_ID: dict[str, CardSpec] = {c.id: c for c in CATALOG}
ALL_IDS: frozenset[str] = frozenset(CARD_BY_ID)
SPECIAL_CARDS: tuple[CardSpec, ...] = tuple(c for c in CATALOG if c.kind == "special")
POKER_CARDS: tuple[CardSpec, ...] = tuple(c for c in CATALOG if c.kind == "poker")
TOTAL_COUNT: int = len(CATALOG)


def suit_card_ids(suit_id: str) -> list[str]:
    """返回某个花色全部 13 张牌的 ID（按 A..K 顺序）。"""
    return [c.id for c in POKER_CARDS if c.suit == suit_id]


def sanitize_owned(raw) -> set[str]:
    """清洗外部读回的已拥有列表：丢弃非字符串或不在目录里的脏 ID。"""
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return set()
    return {x for x in raw if isinstance(x, str) and x in ALL_IDS}


def progress_stats(owned: set[str]) -> dict:
    """按总进度、品质、推荐地图汇总收集情况。"""
    valid = owned & ALL_IDS
    count = len(valid)
    pct = round(count * 100 / TOTAL_COUNT) if TOTAL_COUNT else 0
    by_rarity = {r: 0 for r in RARITY_ORDER}
    rarity_total = {r: 0 for r in RARITY_ORDER}
    by_map_missing = {mid: 0 for mid, _ in MAPS}
    by_map_total = {mid: 0 for mid, _ in MAPS}

    for card in CATALOG:
        rarity_total[card.rarity] += 1
        by_map_total[card.map_id] += 1
        if card.id in valid:
            by_rarity[card.rarity] += 1
        else:
            by_map_missing[card.map_id] += 1

    return {
        "count": count,
        "total": TOTAL_COUNT,
        "pct": pct,
        "complete": count == TOTAL_COUNT,
        "by_rarity": by_rarity,
        "rarity_total": rarity_total,
        "by_map_missing": by_map_missing,
        "by_map_total": by_map_total,
    }
