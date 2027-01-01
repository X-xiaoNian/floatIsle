# -*- coding: utf-8 -*-
"""主题：浅色 / 深色毛玻璃配色、字体、图标码位。auto 模式按身后画面亮度自动切换。

支持自定义主题：mode == "custom" 时从 cfg.get("island.custom_palette") 加载色板。
带 animated=True 的主题会在绘制时叠加轻量动效。
"""
from __future__ import annotations

import functools

from PySide6 import QtCore, QtGui

UI_FAMILIES = ["HarmonyOS Sans", "MiSans", "Segoe UI Variable Text", "Microsoft YaHei UI", "Segoe UI"]
NUM_FAMILIES = ["HarmonyOS Sans", "Segoe UI Variable Display", "Segoe UI"]
ICON_FAMILIES = ["Segoe Fluent Icons", "Segoe MDL2 Assets"]


def _opaque(css: str) -> str:
    s = str(css).strip()
    if not s.startswith("rgba(") or not s.endswith(")"):
        return s
    parts = [p.strip() for p in s[5:-1].split(",")]
    if len(parts) != 4:
        return s
    return f"rgba({parts[0]},{parts[1]},{parts[2]},255)"


def css_color(css: str, fallback: str = "#000000") -> QtGui.QColor:
    s = str(css or "").strip()
    if s.startswith("rgba(") and s.endswith(")"):
        try:
            r, g, b, a = (int(float(x)) for x in s[5:-1].split(","))
            return QtGui.QColor(r, g, b, a)
        except ValueError:
            pass
    elif s.startswith("rgb(") and s.endswith(")"):
        try:
            r, g, b = (int(float(x)) for x in s[4:-1].split(","))
            return QtGui.QColor(r, g, b)
        except ValueError:
            pass
    c = QtGui.QColor(s)
    return c if c.isValid() else QtGui.QColor(fallback)


class G:
    HOME = "\uE80F"
    MESSAGE = "\uE8BD"
    MAIL = "\uE715"
    STOCK = "\uEAFC"
    SUN = "\uE706"
    CLOUD = "\uE753"
    SLIDERS = "\uE9E9"
    WINDOWS = "\uE7C4"
    CPU = "\uE950"
    PULSE = "\uE9D9"
    CLIP = "\uE77F"
    COPY = "\uE8C8"
    TRANSLATE = "\uF2B7"
    VOLUME = "\uE767"
    VOLUME_LOW = "\uE995"
    MUTE = "\uE74F"
    WIFI = "\uE701"
    BT = "\uE702"
    GLOBE = "\uE774"
    SNIP = "\uE924"
    SAVE = "\uE74E"
    UNDO = "\uE7A7"
    PLAY = "\uE768"
    PAUSE = "\uE769"
    PREV = "\uE892"
    NEXT = "\uE893"
    PIN = "\uE718"
    UNPIN = "\uE77A"
    CLOSE = "\uE711"
    REFRESH = "\uE72C"
    POWER = "\uE7E8"
    SPEED = "\uEC4A"
    BOLT = "\uE945"
    OPEN = "\uE8A7"
    APPS = "\uECA5"
    GEAR = "\uE713"
    IMAGE = "\uE91B"
    CHECK = "\uE73E"
    BELL = "\uEA8F"
    CHAT = "\uE8F2"
    MUSIC = "\uE8D6"
    MONITOR = "\uE7F4"
    TRASH = "\uE74D"
    UP = "\uE74A"
    DOWN = "\uE74B"
    ADD = "\uE710"
    POINTER = "\uE8B0"
    EYE = "\uE890"
    EYE_OFF = "\uED1A"
    SEARCH = "\uE721"
    LIVE = "\uE720"
    SEND = "\uE724"
    LOCK = "\uE72E"
    MOON = "\uE708"
    TERMINAL = "\uE756"


@functools.lru_cache(maxsize=128)
def _ui_font_cached(px: int, weight: int, num: bool) -> QtGui.QFont:
    f = QtGui.QFont()
    f.setFamilies(NUM_FAMILIES + UI_FAMILIES if num else UI_FAMILIES)
    f.setPixelSize(px)
    f.setWeight(QtGui.QFont.Weight(weight))
    f.setHintingPreference(QtGui.QFont.HintingPreference.PreferNoHinting)
    return f


def ui_font(px: float, weight: QtGui.QFont.Weight = QtGui.QFont.Weight.Normal, num: bool = False) -> QtGui.QFont:
    # 返回隐式共享副本（CoW 原子引用计数），既避免每帧重解析字体族，又防调用方原地修改污染缓存
    return QtGui.QFont(_ui_font_cached(max(1, round(px)), int(weight), bool(num)))


@functools.lru_cache(maxsize=64)
def _icon_font_cached(px: int) -> QtGui.QFont:
    f = QtGui.QFont()
    f.setFamilies(ICON_FAMILIES)
    f.setPixelSize(px)
    return f


def icon_font(px: float) -> QtGui.QFont:
    return QtGui.QFont(_icon_font_cached(max(1, round(px))))


W = QtGui.QFont.Weight

PALETTES = {
    "dark": {
        "dark": True, "text": (255, 255, 255), "t2": 0.66, "t3": 0.45,
        "tint": (28, 28, 34, 120), "card": (255, 255, 255, 26), "hover": (255, 255, 255, 30),
        "pill": (255, 255, 255, 52), "track": (255, 255, 255, 34), "fill": (255, 255, 255, 235),
        "on": "#3b82f6", "up": "#ff5a52", "down": "#35c98e",
        "rim1": (255, 255, 255, 60), "rim2": (255, 255, 255, 14), "outline": (0, 0, 0, 70),
        "glow": (255, 255, 255),
        "menu": ("rgba(36,36,40,240)", "white", "rgba(255,255,255,40)"),
    },
    "light": {
        "dark": False, "text": (16, 18, 24), "t2": 0.74, "t3": 0.56,
        "tint": (238, 240, 245, 205), "card": (255, 255, 255, 150), "hover": (0, 0, 0, 14),
        "pill": (255, 255, 255, 250), "track": (0, 0, 0, 30), "fill": (255, 255, 255, 255),
        "on": "#2f6fe0", "up": "#d42c25", "down": "#08875a",
        "rim1": (255, 255, 255, 200), "rim2": (255, 255, 255, 60), "outline": (0, 0, 0, 40),
        # 呼吸灯光带统一走「光 = 白掺主题色相」：高明度、中低饱和，只保留色相当身份。
        # 旧值直接用 accent 原色（S 74~100% / L 50~74%），在 tint 玻璃上像颜料色块不像光
        # （2026-12-10 用户反馈 + scratch/ 离屏对比实测）。dark 纯白用户点名满意，保持不动。
        "glow": (156, 182, 229),
        "menu": ("rgba(248,248,250,245)", "#14161c", "rgba(0,0,0,18)"),
    },
    "rouge": {
        "dark": True, "text": (255, 255, 255), "t2": 0.70, "t3": 0.50,
        "tint": (0, 0, 0, 205), "card": (255, 255, 255, 24), "hover": (255, 255, 255, 34),
        "pill": (255, 124, 162, 235), "pill_fg": "#000000", "track": (255, 255, 255, 36), "fill": "#FF7CA2",
        "on": "#FF7CA2", "on_fg": "#000000", "up": "#FF7CA2", "down": "#5fe0b0",
        "rim1": (255, 124, 162, 170), "rim2": (255, 124, 162, 40), "outline": (0, 0, 0, 140),
        "glow": (240, 191, 209),
        "menu": ("rgba(8,8,10,245)", "white", "rgba(255,124,162,90)"),
    },
    "sky": {
        "dark": False, "text": (12, 32, 56), "t2": 0.78, "t3": 0.60,
        "tint": (50, 171, 253, 215), "tint2": (247, 239, 225, 230),
        "card": (255, 255, 255, 105), "hover": (255, 255, 255, 120),
        "pill": (255, 255, 255, 190), "track": (12, 32, 56, 34), "fill": (255, 255, 255, 250),
        "on": "#1667c9", "up": "#d42c25", "down": "#06805a",
        "rim1": (255, 255, 255, 210), "rim2": (255, 255, 255, 70), "outline": (12, 32, 56, 60),
        "glow": (156, 202, 235),
        "menu": ("rgba(247,239,225,248)", "#0c2038", "rgba(50,171,253,70)"),
    },
    "twilight": {
        "dark": True, "animated": True, "text": (255, 248, 240), "t2": 0.72, "t3": 0.48,
        "tint": (72, 38, 120, 210), "tint2": (180, 80, 60, 200),
        "card": (255, 255, 255, 28), "hover": (255, 255, 255, 36),
        "pill": (255, 200, 160, 220), "pill_fg": "#1a1020", "track": (255, 255, 255, 36),
        "fill": (255, 255, 255, 235),
        "on": "#e8a0c0", "up": "#ff6b6b", "down": "#6ee7b7",
        "rim1": (255, 200, 180, 100), "rim2": (255, 140, 100, 40), "outline": (0, 0, 0, 120),
        "glow": (244, 221, 197),
        "menu": ("rgba(28,16,40,245)", "white", "rgba(232,160,192,80)"),
    },
    "aurora": {
        "dark": False, "animated": True, "text": (12, 36, 48), "t2": 0.76, "t3": 0.58,
        "tint": (64, 200, 180, 200), "tint2": (180, 160, 230, 210),
        "card": (255, 255, 255, 110), "hover": (255, 255, 255, 130),
        "pill": (255, 255, 255, 200), "track": (12, 36, 48, 34), "fill": (255, 255, 255, 250),
        "on": "#0d9488", "up": "#ef4444", "down": "#10b981",
        "rim1": (255, 255, 255, 200), "rim2": (255, 255, 255, 60), "outline": (12, 36, 48, 50),
        "glow": (155, 220, 207),
        "menu": ("rgba(240,248,250,248)", "#0c2430", "rgba(64,200,180,70)"),
    },
    "coral": {
        "dark": False, "text": (40, 24, 20), "t2": 0.75, "t3": 0.55,
        "tint": (255, 140, 120, 200), "tint2": (255, 220, 180, 210),
        "card": (255, 255, 255, 120), "hover": (255, 255, 255, 140),
        "pill": (255, 255, 255, 210), "track": (40, 24, 20, 34), "fill": (255, 255, 255, 250),
        "on": "#e11d48", "up": "#dc2626", "down": "#059669",
        "rim1": (255, 255, 255, 200), "rim2": (255, 255, 255, 70), "outline": (40, 24, 20, 45),
        "glow": (234, 166, 184),
        "menu": ("rgba(255,248,245,248)", "#281810", "rgba(255,140,120,70)"),
    },
    "ink": {
        "dark": True, "text": (230, 235, 245), "t2": 0.68, "t3": 0.46,
        "tint": (16, 28, 48, 200), "card": (255, 255, 255, 22), "hover": (255, 255, 255, 30),
        "pill": (100, 160, 255, 180), "track": (255, 255, 255, 34), "fill": (255, 255, 255, 235),
        "on": "#60a5fa", "up": "#f87171", "down": "#34d399",
        "rim1": (160, 190, 255, 80), "rim2": (100, 140, 220, 30), "outline": (0, 0, 0, 100),
        "glow": (172, 195, 238),
        "menu": ("rgba(12,18,32,245)", "white", "rgba(96,165,250,60)"),
    },
}

THEME_NAMES = [("auto", "跟随背景自动"), ("light", "浅色毛玻璃"), ("dark", "深色毛玻璃"),
               ("rouge", "胭脂撞色"), ("sky", "晴空渐变"),
               ("twilight", "暮光流光"), ("aurora", "极光呼吸"),
               ("coral", "珊瑚渐变"), ("ink", "墨蓝"),
               ("custom", "自定义")]


# 「自定义」只把渐变两端交给用户改，其余（文字 / 卡片 / 菜单 / 描边）按渐变
# 本身的明暗自动挑一套底子。不这么做的话，用户把渐变调成深色以后，深色字压在
# 深色底上，整个岛的字全读不出来——这正是「自定义」看起来没生效之外的另一半坑。
_DRAPE_LIGHT = {
    "text": [12, 32, 56], "t2": 0.78, "t3": 0.60,
    "card": [255, 255, 255, 105], "hover": [255, 255, 255, 120],
    "pill": [255, 255, 255, 190], "track": [12, 32, 56, 34], "fill": [255, 255, 255, 250],
    "on": "#1667c9", "up": "#d42c25", "down": "#06805a",
    "rim1": [255, 255, 255, 210], "rim2": [255, 255, 255, 70],
    "outline": [12, 32, 56, 60],
}

_DRAPE_DARK = {
    "text": [255, 255, 255], "t2": 0.66, "t3": 0.45,
    "card": [255, 255, 255, 26], "hover": [255, 255, 255, 30],
    "pill": [255, 255, 255, 52], "track": [255, 255, 255, 34], "fill": [255, 255, 255, 235],
    "on": "#3b82f6", "up": "#ff5a52", "down": "#35c98e",
    "rim1": [255, 255, 255, 60], "rim2": [255, 255, 255, 14],
    "outline": [0, 0, 0, 70],
}

# 设置页「从预设起步」里那几档带渐变的内置配色
GRADIENT_PRESETS = [("sky", "晴空渐变"), ("twilight", "暮光流光"),
                    ("aurora", "极光呼吸"), ("coral", "珊瑚渐变")]

_FALLBACK_TINT = [50, 171, 253, 215]
_FALLBACK_TINT2 = [247, 239, 225, 230]


def _rgba(val, fallback) -> list:
    """把配置里的颜色统一成 [r, g, b, a]：认列表、认 "#rgb" / "#rrggbb" / "#aarrggbb"。

    手改 config.json 的人写法五花八门，解析失败时退回 fallback，别抛异常——
    一个色值写错不该让整个界面起不来。
    """
    out = list(fallback)
    if isinstance(val, (list, tuple)) and len(val) >= 3:
        try:
            out[:3] = [max(0, min(255, int(c))) for c in val[:3]]
        except (TypeError, ValueError):
            return list(fallback)
        if len(val) >= 4:
            try:
                out[3] = max(0, min(255, int(val[3])))
            except (TypeError, ValueError):
                pass
        return out
    if isinstance(val, str):
        s = val.strip().lstrip("#")
        if len(s) == 3:
            s = "".join(ch * 2 for ch in s)
        if len(s) in (6, 8):
            try:
                nums = [int(s[i:i + 2], 16) for i in range(0, len(s), 2)]
            except ValueError:
                return list(fallback)
            out[:len(nums)] = nums
            if len(nums) == 3:
                out[3] = fallback[3]
    return out


def _luma(rgba) -> float:
    """感知亮度（0..1）。半透明时按「身后看不清的中亮灰」折中，别当它是不透明色。

    折中值取 0.62 而不是 0.5：壁纸绝大多数偏亮，全透明的色值本身不含亮度信息，
    这种情况宁可当成浅色底（配深字）——配反了是白字压白底，一个字都看不见。
    """
    a = max(0, min(255, int(rgba[3]))) / 255.0
    lum = (0.2126 * rgba[0] + 0.7152 * rgba[1] + 0.0722 * rgba[2]) / 255.0
    return lum * a + 0.62 * (1.0 - a)


def gradient_is_dark(tint, tint2) -> bool:
    """渐变整体偏暗？两端各铺半个胶囊，直接取平均。"""
    return (_luma(tint) + _luma(tint2)) / 2.0 < 0.52


def preset_gradient(name: str) -> tuple:
    """取某档内置配色的渐变两端；名字不认识就给天空那套。"""
    pal = PALETTES.get(name) or {}
    tint = _rgba(pal.get("tint"), _FALLBACK_TINT)
    tint2 = _rgba(pal.get("tint2"), _FALLBACK_TINT2)
    return tint, tint2


def _custom_menu(tint, dark: bool) -> tuple:
    """菜单底色跟着自定义渐变的明暗走，选中项用渐变起点色。"""
    sel = f"rgba({tint[0]},{tint[1]},{tint[2]},86)"
    if dark:
        return ("rgba(24,24,28,245)", "white", sel)
    return ("rgba(248,246,243,248)", "#141a22", sel)


def _custom_from(raw: dict) -> dict:
    tint = _rgba(raw.get("tint"), _FALLBACK_TINT)
    tint2 = _rgba(raw.get("tint2"), _FALLBACK_TINT2)
    dark = raw.get("dark")
    if not isinstance(dark, bool):
        dark = gradient_is_dark(tint, tint2)
    # 浅拷贝不够：底子里存的是 list，改了用户色板不该回头污染 _DRAPE_*
    pal = {k: (list(v) if isinstance(v, list) else v)
           for k, v in (_DRAPE_DARK if dark else _DRAPE_LIGHT).items()}
    pal["dark"] = dark
    pal["tint"] = tint
    pal["tint2"] = tint2
    pal["menu"] = _custom_menu(tint, dark)
    # 呼吸灯默认跟渐变起点（用户选的渐变就是他的身份色）；想单独改就写 "glow" 键
    pal["glow"] = list(tint[:3])
    # 用户手写的其余键（card / on / 描边…）照旧生效，只让渐变和底子是自动的
    for k in ("t2", "t3", "card", "hover", "pill", "pill_fg", "track", "fill",
              "on", "on_fg", "up", "down", "rim1", "rim2", "outline", "text", "glow"):
        if k in raw:
            pal[k] = raw[k]
    m = raw.get("menu")
    if isinstance(m, (list, tuple)) and len(m) >= 3:
        pal["menu"] = tuple(m[:3])
    return pal


def default_custom_palette() -> dict:
    return _custom_from({})


def load_custom_palette() -> dict:
    from ..core.config import cfg
    raw = cfg.get("island.custom_palette")
    return _custom_from(raw if isinstance(raw, dict) else {})


def custom_palette_raw() -> dict:
    """用户在 config.json 里真正存下的那层覆盖（不含自动补的默认值）。"""
    from ..core.config import cfg
    raw = cfg.get("island.custom_palette")
    return dict(raw) if isinstance(raw, dict) else {}


def save_custom_palette(patch: dict) -> dict:
    """把若干键并进 island.custom_palette，写完立刻重绘。None 表示删掉该键。

    只存用户真改过的那几项，别把整份解析后的色板灌回配置文件——那样以后改默认
    值对老用户就失效了（和 config.py 迁移那条规矩是一个道理）。
    """
    from ..core.config import cfg
    merged = custom_palette_raw()
    for k, v in patch.items():
        if v is None:
            merged.pop(k, None)
        else:
            merged[k] = v
    cfg.set("island.custom_palette", merged)
    theme.reload_custom()
    return merged


def reset_custom_palette() -> None:
    from ..core.config import cfg
    cfg.set("island.custom_palette", {})
    theme.reload_custom()


class Theme(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, mode: str = "auto"):
        super().__init__()
        self.mode = mode
        self._lum = 0.5
        self.pal_name = None
        self._apply(mode if mode in PALETTES or mode == "custom" else "dark")

    def feed_luminance(self, lum: float):
        import time as _t
        self._lum = self._lum * 0.8 + lum * 0.2
        if self.mode != "auto":
            return
        elif self.dark and self._lum > 0.64:
            want = False
        elif not self.dark and self._lum < 0.42:
            want = True
        else:
            want = self.dark
        if want == self.dark:
            self._flip_since = None
            return
        now = _t.monotonic()
        if self.mode == "auto":
            if getattr(self, "_flip_since", None) is None:
                self._flip_since = now
                return
            if now - self._flip_since < 3.0:
                return
        self._flip_since = None
        self._apply("dark" if want else "light")

    def set_mode(self, mode: str):
        self.mode = mode
        if mode == "custom":
            self._apply("custom")
        else:
            pal = mode if mode in PALETTES else ("dark" if self.dark else "light")
            self._apply(pal)

    def reload_custom(self):
        if self.mode == "custom" or self.pal_name == "custom":
            self._apply("custom")

    def _apply(self, pal: str):
        changed = pal != getattr(self, "pal_name", None)
        self.pal_name = pal
        if pal == "custom":
            self.pal = load_custom_palette()
        else:
            self.pal = PALETTES.get(pal, PALETTES["dark"])
        self.dark = bool(self.pal.get("dark", True))
        if changed or pal == "custom":
            self.changed.emit()

    @property
    def animated(self) -> bool:
        return bool(self.pal.get("animated"))

    def _c(self, key: str, a: float = 1.0) -> QtGui.QColor:
        val = self.pal.get(key)
        if val is None:
            return QtGui.QColor(128, 128, 128)
        if isinstance(val, (list, tuple)) and len(val) >= 3:
            c = QtGui.QColor(*val[:4]) if len(val) >= 4 else QtGui.QColor(*val[:3])
        else:
            c = QtGui.QColor(str(val))
        c.setAlphaF(max(0.0, min(1.0, c.alphaF() * a)))
        return c

    def text(self, a: float = 1.0) -> QtGui.QColor:
        return self._c("text", a)

    def text2(self, a: float = 1.0) -> QtGui.QColor:
        return self._c("text", self.pal.get("t2", 0.7) * a)

    def text3(self, a: float = 1.0) -> QtGui.QColor:
        return self._c("text", self.pal.get("t3", 0.5) * a)

    def tint(self) -> QtGui.QColor:
        return self._c("tint")

    def tint2(self) -> QtGui.QColor:
        """渐变终点；这套配色没有 tint2（纯色档）时返回起点色。"""
        g2 = self.pal.get("tint2")
        if not g2:
            return self.tint()
        if isinstance(g2, (list, tuple)) and len(g2) >= 3:
            return QtGui.QColor(*g2[:4]) if len(g2) >= 4 else QtGui.QColor(*g2[:3])
        c = QtGui.QColor(str(g2))
        return c if c.isValid() else self.tint()

    def tint_brush(self, rect: QtCore.QRectF) -> QtGui.QBrush:
        g2 = self.pal.get("tint2")
        if not g2:
            return QtGui.QBrush(self.tint())
        g = QtGui.QLinearGradient(rect.left(), rect.top(), rect.right() * 0.25 + rect.left() * 0.75, rect.bottom())
        g.setColorAt(0, self._c("tint"))
        g.setColorAt(1, self.tint2())
        return QtGui.QBrush(g)

    def card(self, a: float = 1.0) -> QtGui.QColor:
        return self._c("card", a)

    def hover(self) -> QtGui.QColor:
        return self._c("hover")

    def active_pill(self) -> QtGui.QColor:
        return self._c("pill")

    def pill_text(self, a: float = 1.0) -> QtGui.QColor:
        fg = self.pal.get("pill_fg")
        if not fg:
            return self.text(a)
        c = QtGui.QColor(fg)
        c.setAlphaF(max(0.0, min(1.0, a)))
        return c

    def track(self) -> QtGui.QColor:
        return self._c("track")

    def fill(self) -> QtGui.QColor:
        return self._c("fill")

    @property
    def accent(self) -> QtGui.QColor:
        return self._c("on")

    def on_color(self) -> QtGui.QColor:
        return self._c("on")

    def on_fg(self, a: float = 1.0) -> QtGui.QColor:
        c = QtGui.QColor(self.pal.get("on_fg", "#ffffff"))
        c.setAlphaF(a)
        return c

    def up(self) -> QtGui.QColor:
        return self._c("up")

    def down(self) -> QtGui.QColor:
        return self._c("down")

    def rim_top(self) -> QtGui.QColor:
        return self._c("rim1")

    def rim_bottom(self) -> QtGui.QColor:
        return self._c("rim2")

    def outline(self) -> QtGui.QColor:
        return self._c("outline")

    def glow(self) -> QtGui.QColor:
        """收起态底边呼吸光带的颜色：每档配色自带；自定义档默认跟渐变起点，
        island.custom_palette 写 "glow" 键（[r,g,b] 或 "#rrggbb"）可单独覆盖。
        色值坏了退白色，不让一个错值把光带画没。"""
        g = self.pal.get("glow")
        if isinstance(g, str):
            c = QtGui.QColor(g)
            return c if c.isValid() else QtGui.QColor(255, 255, 255)
        if isinstance(g, (list, tuple)) and len(g) >= 3:
            try:
                return QtGui.QColor(*[max(0, min(255, int(v))) for v in g[:3]])
            except (TypeError, ValueError):
                pass
        return QtGui.QColor(255, 255, 255)

    def menu_qss(self) -> tuple:
        m = self.pal.get("menu")
        if isinstance(m, (list, tuple)) and len(m) >= 3:
            return tuple(m[:3])
        return ("rgba(36,36,40,240)", "white", "rgba(255,255,255,40)")

    def menu_bg(self) -> QtGui.QColor:
        c = css_color(self.menu_qss()[0], "#1c1c20")
        return c if c.isValid() else QtGui.QColor(28, 28, 32, 255)

    def tooltip_qss(self) -> str:
        bg, fg, _sel = self.menu_qss()
        gc = self.qss_color(self.rim_top())
        return (f"QToolTip{{background-color:{_opaque(bg)};color:{fg};"
                f"border:1px solid {gc};border-radius:6px;"
                "padding:5px 8px;font-family:'HarmonyOS Sans','Microsoft YaHei UI';font-size:12px}")

    def qss_color(self, c: QtGui.QColor) -> str:
        return f"rgba({c.red()},{c.green()},{c.blue()},{c.alpha()})"


KIND_COLORS = {
    "qq": QtGui.QColor("#12b7f5"),
    "wechat": QtGui.QColor("#07c160"),
    "mail": QtGui.QColor("#ff9f0a"),
    "feishu": QtGui.QColor("#3370ff"),
    "stock": QtGui.QColor("#ff5a52"),
    "other": QtGui.QColor("#8e8e93"),
}

theme = Theme()
