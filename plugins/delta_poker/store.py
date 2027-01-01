# -*- coding: utf-8 -*-
"""阿萨拉扑克牌收集进度持久化层（走插件隔离配置 ctx.config）。

两套收藏进度独立存放：
- `owned_normal`：普通阿萨拉扑克牌已拥有 ID 列表
- `owned_prism`：S12 炫彩扑克牌已拥有 ID 列表
- `last_deck`：上次查看的卡组（"normal" | "prism"）

当脱离插件宿主运行（如离屏单元测试未传入 ctx.config）时，退回纯内存态，
保证界面与逻辑依然完整可测。
"""
from __future__ import annotations

from .catalog import ALL_IDS, DECK_NORMAL, DECK_PRISM, sanitize_owned

_VALID_DECKS = frozenset((DECK_NORMAL, DECK_PRISM))
STYLE_STANDARD = "standard"
STYLE_FANCY = "fancy"
_VALID_STYLES = frozenset((STYLE_STANDARD, STYLE_FANCY))
_VALID_SORTS = frozenset(("profit_per_hour", "profit"))


def _cfg_key(deck: str) -> str:
    return "owned_prism" if deck == DECK_PRISM else "owned_normal"


class CollectionStore:
    """封装两套扑克牌收集进度、偏好与在线数据缓存的读写。"""

    def __init__(self, ctx=None):
        self._cfg = getattr(ctx, "config", None)
        self._log = getattr(ctx, "log", None)
        self._decks: dict[str, set[str]] = {
            DECK_NORMAL: set(),
            DECK_PRISM: set(),
        }
        self._deck: str = DECK_NORMAL
        self._style: str = STYLE_STANDARD
        self._ws_level: int = 3
        self._ws_sort: str = "profit_per_hour"
        self._pwd_cache: dict | None = None
        self._ws_cache: dict | None = None
        self._gun_cache: dict | None = None
        self._my_guns: list[dict] = []
        self._load()

    def _warn(self, msg: str) -> None:
        if self._log is not None and hasattr(self._log, "warn"):
            try:
                self._log.warn(msg)
            except Exception:  # noqa: BLE001
                pass

    def _save_key(self, key: str, value) -> None:
        if self._cfg is None:
            return
        try:
            self._cfg.set(key, value)
        except Exception as e:  # noqa: BLE001
            self._warn(f"保存 {key} 失败：{e!r}")

    def _load(self) -> None:
        if self._cfg is None:
            return
        try:
            saved_deck = self._cfg.get("last_deck", DECK_NORMAL)
            if saved_deck in _VALID_DECKS:
                self._deck = saved_deck
            saved_style = self._cfg.get("visual_style", STYLE_STANDARD)
            if saved_style in _VALID_STYLES:
                self._style = saved_style
            lv = self._cfg.get("workshop_level", 3)
            if isinstance(lv, int) and 1 <= lv <= 3:
                self._ws_level = lv
            sort = self._cfg.get("workshop_sort", "profit_per_hour")
            if sort in _VALID_SORTS:
                self._ws_sort = sort
            pc = self._cfg.get("passwords_cache", None)
            if isinstance(pc, dict) and isinstance(pc.get("items"), list):
                self._pwd_cache = pc
            wc = self._cfg.get("workshop_cache", None)
            if isinstance(wc, dict) and isinstance(wc.get("recipes"), list):
                self._ws_cache = wc
            gc = self._cfg.get("gunsmith_cache", None)
            if isinstance(gc, dict) and isinstance(gc.get("items"), list):
                self._gun_cache = gc
            mg = self._cfg.get("my_gunsmith", [])
            if isinstance(mg, list):
                self._my_guns = [
                    dict(it) for it in mg
                    if isinstance(it, dict) and isinstance(it.get("code"), str) and it["code"].strip()
                ]
            for deck in _VALID_DECKS:
                raw = self._cfg.get(_cfg_key(deck), [])
                self._decks[deck] = sanitize_owned(raw)
        except Exception as e:  # noqa: BLE001
            self._warn(f"读取插件数据失败：{e!r}")

    def _save_deck(self, deck: str) -> None:
        self._save_key(_cfg_key(deck), sorted(self._decks[deck]))

    @property
    def fancy(self) -> bool:
        return self._style == STYLE_FANCY

    def set_fancy(self, on: bool) -> bool:
        style = STYLE_FANCY if on else STYLE_STANDARD
        if style != self._style:
            self._style = style
            self._save_key("visual_style", style)
        return self.fancy

    def toggle_fancy(self) -> bool:
        return self.set_fancy(not self.fancy)

    @property
    def workshop_level(self) -> int:
        return self._ws_level

    def set_workshop_level(self, level: int) -> int:
        lv = max(1, min(3, int(level)))
        if lv != self._ws_level:
            self._ws_level = lv
            self._save_key("workshop_level", lv)
        return self._ws_level

    @property
    def workshop_sort(self) -> str:
        return self._ws_sort

    def set_workshop_sort(self, sort_by: str) -> str:
        s = sort_by if sort_by in _VALID_SORTS else "profit_per_hour"
        if s != self._ws_sort:
            self._ws_sort = s
            self._save_key("workshop_sort", s)
        return self._ws_sort

    @property
    def passwords_cache(self) -> dict | None:
        return self._pwd_cache

    def save_passwords_cache(self, data: dict) -> None:
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            self._pwd_cache = data
            self._save_key("passwords_cache", data)

    @property
    def workshop_cache(self) -> dict | None:
        return self._ws_cache

    def save_workshop_cache(self, data: dict) -> None:
        if isinstance(data, dict) and isinstance(data.get("recipes"), list):
            self._ws_cache = data
            self._save_key("workshop_cache", data)

    @property
    def gunsmith_cache(self) -> dict | None:
        return self._gun_cache

    def save_gunsmith_cache(self, data: dict) -> None:
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            self._gun_cache = data
            self._save_key("gunsmith_cache", data)

    def my_gunsmith(self) -> list[dict]:
        """返回用户收藏的改枪方案（置顶在前，其余按加入顺序倒序）。"""
        pinned = [dict(x) for x in self._my_guns if x.get("pinned")]
        normal = [dict(x) for x in self._my_guns if not x.get("pinned")]
        return pinned + normal

    def has_my_gunsmith(self, code: str) -> bool:
        c = (code or "").strip()
        return bool(c) and any(x.get("code") == c for x in self._my_guns)

    def add_my_gunsmith(self, item: dict) -> bool:
        """收藏或新增一条改枪方案（按 code 去重），返回是否新增。"""
        if not isinstance(item, dict):
            return False
        code = str(item.get("code") or "").strip()
        if not code or self.has_my_gunsmith(code):
            return False
        entry = {
            "weapon": str(item.get("weapon") or "未知武器").strip(),
            "category": str(item.get("category") or "其他").strip(),
            "title": str(item.get("title") or item.get("weapon") or "未命名方案").strip(),
            "summary": str(item.get("summary") or "").strip(),
            "guide": str(item.get("guide") or "").strip(),
            "code": code,
            "scene": str(item.get("scene") or "").strip(),
            "pinned": bool(item.get("pinned", False)),
        }
        self._my_guns.insert(0, entry)
        self._save_key("my_gunsmith", self._my_guns)
        return True

    def add_many_gunsmith(self, items: list[dict]) -> int:
        """批量导入改枪方案，返回实际新增条数。"""
        added = 0
        for it in reversed(items or []):
            if self.add_my_gunsmith(it):
                added += 1
        return added

    def remove_my_gunsmith(self, code: str) -> bool:
        c = (code or "").strip()
        before = len(self._my_guns)
        self._my_guns = [x for x in self._my_guns if x.get("code") != c]
        if len(self._my_guns) != before:
            self._save_key("my_gunsmith", self._my_guns)
            return True
        return False

    def toggle_pin_gunsmith(self, code: str) -> bool:
        c = (code or "").strip()
        for x in self._my_guns:
            if x.get("code") == c:
                x["pinned"] = not bool(x.get("pinned"))
                self._save_key("my_gunsmith", self._my_guns)
                return bool(x["pinned"])
        return False

    @property
    def deck(self) -> str:
        return self._deck

    def set_deck(self, deck: str) -> str:
        if deck not in _VALID_DECKS:
            deck = DECK_NORMAL
        if deck != self._deck:
            self._deck = deck
            if self._cfg is not None:
                try:
                    self._cfg.set("last_deck", deck)
                except Exception as e:  # noqa: BLE001
                    self._warn(f"保存卡组选择失败：{e!r}")
        return self._deck

    def owned(self, deck: str | None = None) -> set[str]:
        d = deck if deck in _VALID_DECKS else self._deck
        return set(self._decks[d])

    def has(self, card_id: str, deck: str | None = None) -> bool:
        d = deck if deck in _VALID_DECKS else self._deck
        return card_id in self._decks[d]

    def toggle(self, card_id: str, deck: str | None = None) -> bool:
        """切换单张卡牌状态，返回切换后是否已拥有。"""
        if card_id not in ALL_IDS:
            return False
        d = deck if deck in _VALID_DECKS else self._deck
        bucket = self._decks[d]
        if card_id in bucket:
            bucket.remove(card_id)
            present = False
        else:
            bucket.add(card_id)
            present = True
        self._save_deck(d)
        return present

    def set_many(self, card_ids, present: bool, deck: str | None = None) -> bool:
        """批量设置多张牌（如整行花色全选/清空），返回状态是否发生变化。"""
        d = deck if deck in _VALID_DECKS else self._deck
        valid = [cid for cid in (card_ids or ()) if cid in ALL_IDS]
        if not valid:
            return False
        bucket = self._decks[d]
        before = len(bucket)
        if present:
            bucket.update(valid)
        else:
            bucket.difference_update(valid)
        changed = len(bucket) != before
        if changed:
            self._save_deck(d)
        return changed

    def clear(self, deck: str | None = None) -> bool:
        """清空当前套牌全部进度，返回是否有变化。"""
        d = deck if deck in _VALID_DECKS else self._deck
        if not self._decks[d]:
            return False
        self._decks[d].clear()
        self._save_deck(d)
        return True
