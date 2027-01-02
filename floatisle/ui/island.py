# -*- coding: utf-8 -*-
"""灵动岛主窗口。

几何有三种模式：
- anchored：吸附在某条屏幕边上，贴边一侧与屏幕边缘通过两侧"表面张力"内凹圆角相连；
- drag：长按后跟随鼠标（弹簧跟随产生拖拽惯性），本体按速度变成泪滴形；
         离开原边缘时液桥被拉长、变细，超过阈值后断开，边缘残留的小水滴缩回；
         靠近任意边缘时会重新"伸出"液桥；
- snap：松手后吸附到最近的边，垂直方向欠阻尼弹簧带回弹，冲过边缘时转化为挤压形变。

窗口本身是固定大小的透明分层窗口，跟着本体移动；透明区域不接收鼠标。
毛玻璃 = 截取身后画面（本窗口已排除在截图之外）-> 缩小模糊 -> 纹理画刷填充形状。
"""
from __future__ import annotations

import ctypes
import math
import os
import time
from ctypes import wintypes

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.config import cfg
from ..core.crash import note, warn
from . import dragghost
from .anim import Spring, clamp, lerp, smooth
from .compact import CompactView
from .glass import Backdrop, exclude_from_capture
from .nav import NavBar
from .pet import FORM_CAPSULE, VALID_FORMS, PetAvatar, PetState, create_avatar, is_pet_form
from .shape import body_path, body_points, deform, drip_path, edge_corners, neck_path, poly_path
from .theme import G, theme

Qt = QtCore.Qt
user32 = ctypes.WinDLL("user32")

WIN_W, WIN_H = 900, 720          # 窗口（逻辑像素），需容纳展开尺寸 + 液桥 + 阴影
                                 # （Agent 页 620 高 → 展开态 686，680 会把岛底切掉 6 px）
EXP_W = 640
PAD = 12
NAV_H = 36
FILLET = 13.0                    # 贴边两侧内凹圆角
BREAK = 64.0                     # 液桥拉断距离
JOIN = 30.0                      # 靠近到这个距离时液桥伸出
EDGE_MARGIN = 6
STRIP_LENGTH, STRIP_DEPTH = 96.0, 4.0
AMBIENT_MS = 100                 # 纯常态重绘间隔（§6.3-① 脏标记跳帧）：收起时钟静置时画面里
                                 # 只剩圆角呼吸 0.27Hz / 底边光带呼吸 0.19Hz / Agent 脉搏 0.54Hz，
                                 # 变化率都 ≤1.1Hz，10fps 与 38Hz 观感无差；动画一动立刻回 16ms
DROP_SLACK = 40.0                # 拖放感应带：胶囊外这一圈都算落点、都会出吞噬表情
DROP_BAND_A = 1                  # 感应带的 alpha，1 就能被分层窗口命中（肉眼看不见）
DROP_BAND_REACH = 48.0           # 感应带提前量：光标进到离本体这么近就先铺，拖得到才吞得下
TOPMOST_REASSERT_S = 5.0         # 置顶看门狗周期：Windows 会把岛从 topmost 带里挤下去（详见
                                 # __init__ 计时器区注释），每 5 s 重新断言一次 HWND_TOPMOST

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TRANSPARENT = 0x00000020
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
WM_HOTKEY = 0x0312
HSHELL_FLASH = 0x8006
MOD = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000

user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetForegroundWindow.restype = wintypes.HWND
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]


def parse_hotkey(s: str) -> tuple[int, int] | None:
    parts = [x.strip().lower() for x in (s or "").split("+") if x.strip()]
    if not parts:
        return None
    mods = 0
    vk = 0
    for x in parts:
        if x in MOD:
            mods |= MOD[x]
        elif len(x) == 1 and x.isalnum():
            vk = ord(x.upper())
        elif x.startswith("f") and x[1:].isdigit():
            vk = 0x70 + int(x[1:]) - 1
        elif x == "space":
            vk = 0x20
    return (mods | MOD_NOREPEAT, vk) if vk else None


class _RightClickHook:
    """穿透模式下窗口对鼠标完全透明；用低级鼠标钩子只截获落在灵动岛上的右键。
    只在穿透模式开启时安装，回调对非右键消息立即放行。"""
    WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0204, 0x0205

    def __init__(self, island):
        self.island = island
        self.handle = None
        self._proc = None

    def install(self):
        if self.handle:
            return
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)

        class MSLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        LRESULT = ctypes.c_ssize_t
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        u.SetWindowsHookExW.restype = ctypes.c_void_p
        u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        u.CallNextHookEx.restype = LRESULT
        u.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        k.GetModuleHandleW.restype = wintypes.HMODULE
        self._u = u
        isl = self.island

        def proc(code, wparam, lparam):
            if code == 0 and wparam == 0x020A:        # WM_MOUSEWHEEL
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                dpr = isl.scr.devicePixelRatio()
                sg = isl.scr.geometry()
                lx = sg.x() + (info.pt.x - sg.x()) / dpr
                ly = sg.y() + (info.pt.y - sg.y()) / dpr
                if isl.isVisible() and not isl.expanded and isl._inside(QtCore.QPoint(round(lx), round(ly))):
                    delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
                    QtCore.QTimer.singleShot(0, lambda d=delta: isl.wheel_compact.emit(1 if d > 0 else -1))
                    return 1
            if code == 0 and wparam in (self.WM_RBUTTONDOWN, self.WM_RBUTTONUP):
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                # 钩子坐标是物理像素，换算成 Qt 逻辑坐标
                dpr = isl.scr.devicePixelRatio()
                sg = isl.scr.geometry()
                lx = sg.x() + (info.pt.x - sg.x()) / dpr
                ly = sg.y() + (info.pt.y - sg.y()) / dpr
                if isl.isVisible() and isl._inside(QtCore.QPoint(round(lx), round(ly))):
                    if wparam == self.WM_RBUTTONUP:
                        pos = QtCore.QPoint(round(lx), round(ly))
                        QtCore.QTimer.singleShot(0, lambda: isl.menu_requested.emit(pos))
                    return 1          # 吞掉右键，不传给下面的窗口
            return u.CallNextHookEx(self.handle, code, wparam, lparam)

        self._proc = HOOKPROC(proc)
        self.handle = u.SetWindowsHookExW(14, self._proc, k.GetModuleHandleW(None), 0)

    def remove(self):
        if self.handle:
            self._u.UnhookWindowsHookEx(self.handle)
        self.handle = None
        self._proc = None


class _BlankDoubleClick(QtCore.QObject):
    """灵动岛展开后，双击空白区域（不是按钮 / 输入框等控件）也切换 悬停展开 ↔ 长关。"""

    def __init__(self, island):
        super().__init__(island)
        self.island = island

    def eventFilter(self, obj, ev):
        if ev.type() != QtCore.QEvent.Type.MouseButtonDblClick or not isinstance(obj, QtWidgets.QWidget):
            return False
        isl = self.island
        if obj is isl or obj.window() is not isl or ev.button() != Qt.MouseButton.LeftButton:
            return False
        if self._blank(obj, ev):
            isl.toggle_long_off()
            return True
        return False

    @staticmethod
    def _blank(w, ev) -> bool:
        from .nav import NavBar
        from .pages.base import Page
        from .widgets import Card
        if isinstance(w, NavBar):
            return w._hit(ev.position()) < 0
        if isinstance(w, (Page, Card, QtWidgets.QStackedWidget)):
            return True
        if type(w) is QtWidgets.QWidget:                 # 普通容器（内容区、滚动区内层等）
            return True
        p = w.parentWidget()
        if isinstance(p, QtWidgets.QAbstractScrollArea) and w is p.viewport():
            return True
        return False


class _PageGhost:
    """M1 页面切换过渡状态（v8 单画布原子合成版，island.page_transition）：
    dissolve 溶解 / push 推移 / glass 玻璃沉浮。

    核心防闪屏设计（彻底解决旧版子 QWidget 显隐/重排导致的闪屏）：
    - 不再创建独立的可见子 QWidget，不再触发分层窗口的子控件 show/hide/setGeometry 抖动；
    - 过渡帧由 Island.paintEvent 在绘制完毛玻璃后、同一 QPainter 事务内直接按液态路径
      self.path 裁剪并原子合成，从根源上消除毛玻璃与页面内容不同步、圆角裁切越界与双倍叠画；
    - 修正三套曲线为等亮度互补交叉融合（无中段全透空窗），连切时直接离屏合成当前过渡帧
      作为下一次的旧帧起点，衔接丝滑无跳变；
    - 仅在过渡动画结束且岛体高度弹簧基本落位后才恢复实况 stack.show()，杜绝收尾露边闪跳。
    """

    DRIFT_PX = 8.0
    LIFE_BY_MODE = {"dissolve": 0.18, "push": 0.22, "glass": 0.22}
    MAX_WAIT_S = 0.42                # 高度弹簧兜底上限，绝不无限卡住 stack 显示

    def __init__(self, pm_old: QtGui.QPixmap, pm_new: QtGui.QPixmap | None,
                 direction: int, island, mode: str):
        self.mode = mode
        self.pm = pm_old
        self.pm_new = pm_new
        self.dir = direction
        self._island = island
        self.life = self.LIFE_BY_MODE.get(mode, 0.18)
        self.t0 = time.perf_counter()
        self._dead = False

    def dismiss(self, restore_stack: bool = True):
        """立即退场（到点或快速连切时调用），不留残相并恢复实况 stack。"""
        if self._dead:
            return
        self._dead = True
        if restore_stack:
            try:
                self._island.stack.show()
                self._island.update()
            except RuntimeError:
                pass
        if self._island._page_ghost is self:
            self._island._page_ghost = None

    def progress(self) -> float:
        return clamp((time.perf_counter() - self.t0) / self.life, 0.0, 1.0)

    def _tick(self):
        if self._dead:
            return
        elapsed = time.perf_counter() - self.t0
        if elapsed >= self.life:
            # 高度弹簧还没到位时多撑几帧再切回实况 stack，避免子控件超出正在变形的毛玻璃造成闪跳
            sh_close = abs(self._island.sh.x - self._island.sh.target) <= 3.0
            if sh_close or elapsed >= self.MAX_WAIT_S:
                self.dismiss()

    @staticmethod
    def _ease_out(x: float) -> float:
        x = clamp(x, 0.0, 1.0)
        inv = 1.0 - x
        return 1.0 - inv * inv * inv

    @staticmethod
    def _smooth(x: float) -> float:
        x = clamp(x, 0.0, 1.0)
        return x * x * (3.0 - 2.0 * x)

    def paint(self, pt: QtGui.QPainter, ox: float, oy: float, w: float, h: float):
        """在指定原点 (ox, oy) 处绘制当前过渡帧（由 Island.paintEvent 统一裁剪与调用）。"""
        if self._dead:
            return
        t = self.progress()
        base_op = pt.opacity()
        pt.save()
        pt.translate(ox, oy)
        if self.mode == "glass":
            # 玻璃沉浮：旧页微缩下沉淡出、新页微缩上浮淡入，全程互补叠加无空窗暗闪
            p = self._smooth(t)
            cx, cy = w * 0.5, h * 0.5
            if p < 0.999:
                s_out = 1.0 - 0.018 * p
                pt.save()
                pt.setOpacity(base_op * (1.0 - p))
                pt.translate(cx, cy + 6.0 * p)
                pt.scale(s_out, s_out)
                pt.translate(-cx, -cy)
                pt.drawPixmap(0, 0, self.pm)
                pt.restore()
            if self.pm_new is not None and p > 0.001:
                s_in = 0.982 + 0.018 * p
                pt.save()
                pt.setOpacity(base_op * p)
                pt.translate(cx, cy - 6.0 * (1.0 - p))
                pt.scale(s_in, s_in)
                pt.translate(-cx, -cy)
                pt.drawPixmap(0, 0, self.pm_new)
                pt.restore()
        elif self.mode == "push":
            # 柔和视差推移：克制位移 + 互补淡入淡出，顺滑不眩晕
            p = self._ease_out(t)
            dist = min(56.0, w * 0.12)
            if p < 0.999:
                pt.setOpacity(base_op * (1.0 - p))
                pt.drawPixmap(round(-self.dir * dist * p), 0, self.pm)
            if self.pm_new is not None and p > 0.001:
                pt.setOpacity(base_op * p)
                pt.drawPixmap(round(self.dir * dist * (1.0 - p)), 0, self.pm_new)
        else:
            # dissolve（默认）：等亮度互补交叉溶解 + 轻微方向微漂，零空窗零闪屏
            p = self._smooth(t)
            if p < 0.999:
                pt.setOpacity(base_op * (1.0 - p))
                pt.drawPixmap(round(-self.dir * self.DRIFT_PX * p), 0, self.pm)
            if self.pm_new is not None and p > 0.001:
                pt.setOpacity(base_op * p)
                pt.drawPixmap(round(self.dir * self.DRIFT_PX * (1.0 - p)), 0, self.pm_new)
        pt.restore()

    def snapshot(self, w: int, h: int, dpr: float) -> QtGui.QPixmap:
        """快速连切时把当前中途帧离屏合成为新起点。"""
        pm = QtGui.QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        pt = QtGui.QPainter(pm)
        pt.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        self.paint(pt, 0.0, 0.0, float(w), float(h))
        pt.end()
        return pm


class Island(QtWidgets.QWidget):
    expanded_changed = QtCore.Signal(bool)
    hotkey = QtCore.Signal(str)
    flash = QtCore.Signal(int)
    wheel_compact = QtCore.Signal(int)
    menu_requested = QtCore.Signal(QtCore.QPoint)
    passthrough_changed = QtCore.Signal(bool)
    mode_changed = QtCore.Signal(str)
    form_changed = QtCore.Signal(str)

    play_pause_requested = QtCore.Signal()      # 收起态音乐视图的播放 / 暂停键

    def __init__(self, pages: list, peak_fn=None, living=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setWindowTitle("浮屿 FloatIsle")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.resize(WIN_W, WIN_H)
        self.peak_fn = peak_fn or (lambda: 0.0)

        # 活岛：唯一允许判断前台窗口的地方（ui/living.py）。这里只读它的出参。
        self.living = living
        if living is not None:
            living.effects_changed.connect(self._kick)
            living.context_changed.connect(self._on_living_context)

        # 可吞噬（阶段 B）：ui/absorb.py 负责「吞什么、怎么分发」，这里只负责把落点
        # 判定交出去（accepts_drop / _drop_absorb）。岛内拖动不走 OLE，见 ui/dragghost.py；
        # 外部拖放（浏览器 / 资源管理器）走的是 Windows 的 OLE，必须让窗口注册成
        # IDropTarget —— 少了下面这一行，系统会直接给「禁止」光标，事件一个都收不到。
        self.absorb = None
        self.setAcceptDrops(True)
        self._drop_mime = None          # 本次拖拽缓存（mime → payload，别每帧解析图片）
        self._drop_plug: dict | None = None
        self._dropping = False          # 外部拖放正压在岛上（OLE 期间不响应悬停展开）
        self._drop_zone: QtCore.QRectF | None = None   # 本次拖拽的固定命中区（全局坐标）
        self._drop_band = False         # 是否正铺着拖放感应带（拖拽期间才有，见 _poll_hover）
        self._drop_band_pt = None       # 上一帧的光标位置：判「按住之后有没有动过」
        self._poll_last: tuple | None = None  # 25ms 轮询静止早退快照

        self.backdrop = Backdrop()
        self.compact = CompactView()
        self.compact.kick = self._kick   # Life Leads：气泡过期补一帧（compact 注入回调）
        self.pages = pages
        self.page_by_key = {pg.key: pg for pg in pages}

        # ---- 几何状态 ----
        self.edge: str = cfg.get("island.edge", "top")
        if self.edge not in ("top", "bottom", "left", "right"):
            self.edge = "top"
        self.pos_frac: float = float(cfg.get("island.pos", 0.5))
        _preset = str(cfg.get("island.position", "free") or "free").lower()
        if _preset in ("top", "bottom", "left", "right"):   # 位置固定：钉在该边正中，忽略上次拖到的偏移
            self.edge = _preset
            self.pos_frac = 0.5
        self.scr: QtGui.QScreen = self._pick_screen()
        self._form: str = str(cfg.get("island.form", FORM_CAPSULE) or FORM_CAPSULE)
        if self._form not in VALID_FORMS:
            self._form = FORM_CAPSULE
        self._pet: PetAvatar | None = create_avatar(self._form)
        self._pet_anchor_before_expand: QtCore.QPointF | None = None
        self._pet_collapsing = False
        self._pet_dock_side: str | None = None
        self._pet_manual_dock = False
        self._pet_pre_dock_pos: QtCore.QPointF | None = None
        self._pet_peeking = False
        self._pet_dock_y = 0.0
        self._pet_dock_alpha = Spring(1.0, 220, 0.9, 0.005)
        self._pet_returning_from_dock = False
        self._pet_hover_suppress_until = 0.0
        self._pet_look_prev = QtCore.QPointF()
        self._pet_look_moved = False
        self._pet_save_t = 0.0
        self._pet_last_saved: tuple[float, float] = (-999.0, -999.0)
        self.mode = "anchored"
        self.expanded = False
        cw, ch = self.target_size()
        self.sw = Spring(cw, 300, 0.62, 0.2)
        self.sh = Spring(ch, 300, 0.62, 0.2)
        self.fx = Spring(0, 900, 0.78, 0.2)
        self.fy = Spring(0, 900, 0.78, 0.2)
        self.along = Spring(0, 260, 0.72, 0.2)
        self.gap = Spring(0, 320, 0.40, 0.2)
        self.neck_edge: str | None = None if self._pet is not None else self.edge
        if self._pet is not None:
            pos = self._load_pet_anchor()
            self._pet.set_position(pos.x(), pos.y())
            self.fx.snap(pos.x())
            self.fy.snap(pos.y())
        self.neck_s = Spring(1, 520, 1.0, 0.01)
        self.drips: list[dict] = []
        self.content_a = Spring(0, 700, 1.0, 0.01)
        self.compact_a = Spring(1, 700, 1.0, 0.01)
        self.drag_off = QtCore.QPointF()
        self.locks: set[str] = set()
        self._t0 = time.perf_counter()
        self._last = self._t0
        self._last_cap = 0.0
        self._msg_pulse_t0 = 0.0
        self._msg_pulse_col: QtGui.QColor | None = None
        self._unread_col: QtGui.QColor | None = None
        self._win_origin = QtCore.QPoint(0, 0)
        self.path = QtGui.QPainterPath()
        self.body = QtCore.QRectF()
        self._hover_since = None
        self._out_since = None
        self._press: QtCore.QPointF | None = None
        self._fs_hidden = False
        self._prev_fg = None
        self._registered_hotkeys: dict[int, str] = {}
        self._hotkey_failures: dict[str, str] = {}    # name → 用户填的组合键串；给菜单 / 气泡报没用上
        self._rhook = _RightClickHook(self)
        self._mask_rect = None
        self._floor_t: dict = {}
        self.poke = Spring(0, 380, 0.55, 0.004)
        self._poke_pt = QtCore.QPointF()
        self._poke_sm = QtCore.QPointF()          # 平滑后的按压位置（凹陷跟着鼠标滑动）
        self._floor_on: dict = {}
        self._bd_shown = None
        self._bd_prev = None
        self._bd_fade_t0 = 0.0
        self._last_paint = 0.0                    # 脏标记跳帧：上一帧真正落笔的时刻
        self._shell_msg = 0
        self._dirty = QtCore.QRect()

        # ---- 展开内容 ----
        self.content = QtWidgets.QWidget(self)
        self.nav = NavBar([(pg.key, getattr(pg, "paint_glyph", None) or pg.glyph, pg.title) for pg in pages],
                          self.content, NAV_H)
        self.stack = QtWidgets.QStackedWidget(self.content)
        sp = self.stack.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.stack.setSizePolicy(sp)
        for pg in pages:
            self.stack.addWidget(pg)
            pg.island = self
        lay = QtWidgets.QVBoxLayout(self.content)
        lay.setSpacing(8)
        self._content_lay = lay
        self._nav_bottom = None
        self._place_nav()
        self.nav.changed.connect(self.show_page)
        self.nav.drag_requested.connect(self.begin_drag)
        self.nav.reordered.connect(self._on_nav_reordered)
        self.content.hide()
        self._opacity: QtWidgets.QGraphicsOpacityEffect | None = None
        self._page_ghost: _PageGhost | None = None    # M1 旧页快照覆叠层（show_page 用）
        default = cfg.get("island.last_tab") or cfg.get("island.default_tab", "home")
        self._page_key = default if default in self.nav.keys() else self.nav.keys()[0]
        self.nav.set_current(self._page_key)
        self.stack.setCurrentWidget(self.page_by_key[self._page_key])

        # ---- 计时器 ----
        self.timer = QtCore.QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self.poll = QtCore.QTimer(self, interval=25, timeout=self._poll_hover)
        self._click_timer = QtCore.QTimer(self, singleShot=True, timeout=self._single_click)
        # 置顶看门狗：岛带 WindowStaysOnTopHint，但 Windows 只在窗口创建时按样式位摆一次
        # Z 序；之后锁屏 / 全屏应用切换 / 其它程序动 Z 序（实测 Orca 最小化了仍排在本岛
        # 上面）都会把岛挤到 topmost 带外——样式位不丢、排位会丢，岛从此被普通窗口盖住。
        # 解法是定期用 SetWindowPos(HWND_TOPMOST) 重新断言，一次调用就能顶回带首。
        self._topmost_watch = QtCore.QTimer(self, interval=int(TOPMOST_REASSERT_S * 1000),
                                            timeout=self._reassert_topmost)
        self._topmost_watch.start()
        self._dbl_filter = _BlankDoubleClick(self)
        QtWidgets.QApplication.instance().installEventFilter(self._dbl_filter)
        self.backdrop.ready.connect(self._on_backdrop)
        theme.changed.connect(self.update)

        self._place_initial()
        self.refresh_pages()
        QtGui.QGuiApplication.instance().screenRemoved.connect(self._screen_removed)

    # ================================================================ 屏幕 / 位置
    def _pick_screen(self) -> QtGui.QScreen:
        screens = QtGui.QGuiApplication.screens()
        name = cfg.get("island.screen_name")
        if name:
            return next((s for s in screens if s.name() == name), QtGui.QGuiApplication.primaryScreen())
        i = int(cfg.get("island.screen", 0) or 0)
        return screens[i] if 0 <= i < len(screens) else QtGui.QGuiApplication.primaryScreen()

    def _screen_removed(self, screen):
        if screen == self.scr:
            self.scr = QtGui.QGuiApplication.primaryScreen()
            if self.mode == "drag":
                QtWidgets.QApplication.restoreOverrideCursor()
            self.mode = "anchored"
            self.drips.clear()
            self._update_geometry(force=True)
            self._kick()

    def _avail(self) -> QtCore.QRectF:
        return QtCore.QRectF(self.scr.availableGeometry())

    def _line(self, edge: str, R: QtCore.QRectF | None = None) -> float:
        R = R or self._avail()
        return {"top": R.top(), "bottom": R.bottom() + 1, "left": R.left(), "right": R.right() + 1}[edge]

    def _along_range(self, edge: str, w: float, h: float) -> tuple[float, float]:
        R = self._avail()
        if edge in ("top", "bottom"):
            half = w / 2 + FILLET + EDGE_MARGIN
            return R.left() + half, R.right() + 1 - half
        half = h / 2 + FILLET + EDGE_MARGIN
        return R.top() + half, R.bottom() + 1 - half

    def _anchor_along(self, w: float, h: float) -> float:
        R = self._avail()
        if self.edge in ("top", "bottom"):
            a = R.left() + self.pos_frac * R.width()
        else:
            a = R.top() + self.pos_frac * R.height()
        lo, hi = self._along_range(self.edge, w, h)
        return clamp(a, lo, hi) if lo <= hi else (lo + hi) / 2

    def _center_on_edge(self, edge: str, along: float, gap: float, w: float, h: float) -> QtCore.QPointF:
        line = self._line(edge)
        if edge == "top":
            return QtCore.QPointF(along, line + gap + h / 2)
        if edge == "bottom":
            return QtCore.QPointF(along, line - gap - h / 2)
        if edge == "left":
            return QtCore.QPointF(line + gap + w / 2, along)
        return QtCore.QPointF(line - gap - w / 2, along)

    def _place_initial(self):
        self._update_geometry(force=True)

    # ================================================================ 展开 / 收起
    def expanded_size(self) -> tuple[float, float]:
        """打开时的尺寸（按上次停留的页面的高度）。"""
        pg = self.pages[self.stack.currentIndex()]
        return EXP_W, PAD - 2 + NAV_H + 8 + pg.preferred_height() + PAD

    # ================================================================ 形态切换（胶囊 / 桌宠）
    def form(self) -> str:
        return self._form

    def is_pet_form(self) -> bool:
        return self._pet is not None and is_pet_form(self._form)

    def _load_pet_anchor(self) -> QtCore.QPointF:
        R = self._avail()
        avatar = self._pet
        if avatar is None:
            return R.center()
        px = cfg.get("island.pet_x", -1.0)
        py = cfg.get("island.pet_y", -1.0)
        try:
            fx = float(px)
            fy = float(py)
        except (TypeError, ValueError):
            fx = fy = -1.0
        if 0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0 and R.width() > 1 and R.height() > 1:
            cw, ch = avatar.compact_size()
            x = clamp(R.left() + fx * R.width(), R.left() + cw / 2.0, R.right() + 1.0 - cw / 2.0)
            y = clamp(R.top() + fy * R.height(), R.top() + ch / 2.0, R.bottom() + 1.0 - ch / 2.0)
            return QtCore.QPointF(x, y)
        return avatar.default_anchor(R)

    def _save_pet_pos(self, force: bool = False) -> None:
        if self._pet is None:
            return
        now = time.monotonic()
        pos = self._pet.position()
        if not force:
            if now - self._pet_save_t < 2.0:
                return
            if math.hypot(pos.x() - self._pet_last_saved[0], pos.y() - self._pet_last_saved[1]) < 8.0:
                return
        R = self._avail()
        if R.width() <= 1 or R.height() <= 1:
            return
        fx = clamp((pos.x() - R.left()) / R.width(), 0.0, 1.0)
        fy = clamp((pos.y() - R.top()) / R.height(), 0.0, 1.0)
        cfg.set("island.pet_x", round(fx, 4), save=False)
        cfg.set("island.pet_y", round(fy, 4))
        self._pet_save_t = now
        self._pet_last_saved = (pos.x(), pos.y())

    def _pet_morph_t(self) -> float:
        if self._pet is None:
            return 0.0
        cw, ch = self._pet.compact_size()
        ew, eh = self.expanded_size()
        dw = max(1.0, ew - cw)
        dh = max(1.0, eh - ch)
        tx = clamp((self.sw.x - cw) / dw, 0.0, 1.0)
        ty = clamp((self.sh.x - ch) / dh, 0.0, 1.0)
        return clamp((tx + ty) * 0.5, 0.0, 1.0)

    def _pet_expand_center(self, anchor: QtCore.QPointF) -> QtCore.QPointF:
        R = self._avail()
        ew, eh = self.expanded_size()
        pad = 12.0
        # 优先让展开面板底边贴近桌宠原底边，向上生长避免被任务栏遮挡
        pet_h = self._pet.compact_size()[1] if self._pet is not None else 72.0
        target_y = anchor.y() + pet_h / 2.0 - eh / 2.0
        cx = clamp(anchor.x(), R.left() + ew / 2.0 + pad, max(R.left() + ew / 2.0 + pad, R.right() + 1.0 - ew / 2.0 - pad))
        cy = clamp(target_y, R.top() + eh / 2.0 + pad, max(R.top() + eh / 2.0 + pad, R.bottom() + 1.0 - eh / 2.0 - pad))
        return QtCore.QPointF(cx, cy)

    def _pet_stage_box(self, anchor: QtCore.QPointF) -> QtCore.QRect:
        """桌宠驻留区 + 预备展开面板区的联合全局矩形（让静态 900×720 窗口与毛玻璃一次全覆盖）。"""
        cw, ch = self._pet.compact_size() if self._pet is not None else (84.0, 72.0)
        pet_box = QtCore.QRectF(
            anchor.x() - cw / 2.0 - 56.0,
            anchor.y() - ch / 2.0 - 64.0,
            cw + 112.0,
            ch + 80.0,
        )
        ew, eh = self.expanded_size()
        ce = self._pet_expand_center(anchor)
        vpad = min(16.0, max(6.0, (WIN_H - eh) / 2.0 - 2.0))
        exp_box = QtCore.QRectF(
            ce.x() - ew / 2.0 - 16.0,
            ce.y() - eh / 2.0 - vpad,
            ew + 32.0,
            eh + vpad * 2.0,
        )
        return pet_box.united(exp_box).toAlignedRect()

    def _pet_pick_stage_origin(self, anchor: QtCore.QPointF) -> QtCore.QPoint:
        sg = self.scr.geometry()
        stage = self._pet_stage_box(anchor)
        wx = int(clamp(round(stage.center().x() - WIN_W / 2.0), sg.left(), sg.right() + 1 - WIN_W))
        wy = int(clamp(round(stage.center().y() - WIN_H / 2.0), sg.top(), sg.bottom() + 1 - WIN_H))
        return QtCore.QPoint(wx, wy)

    def _on_living_context(self, _kind: str) -> None:
        if self.is_pet_form():
            self._sync_pet_dock()
            self._kick()

    def _pet_wants_dock(self) -> bool:
        """全屏应用（游戏/视频/演示）、手动贴边躲藏或开了留细边时，桌宠自动贴侧边躲藏。"""
        if not self.is_pet_form() or self._fs_hidden:
            return False
        if self._pet_manual_dock or self.edge_strip:
            return True
        if self.living is not None and self.living.enabled and self.living.morph:
            return self.living.context == "fullscreen"
        return False

    def pet_is_docked(self) -> bool:
        return self._pet_dock_side is not None or self._pet_manual_dock

    def set_pet_manual_dock(self, docked: bool) -> None:
        """右键菜单手动切换「去躲边 / 隐匿边缘」与「回桌面」。"""
        if not self.is_pet_form():
            return
        self._pet_manual_dock = bool(docked)
        self._sync_pet_dock()
        self._kick()

    def pet_recenter(self) -> None:
        """把桌宠平滑召回默认位置（右下任务栏 / 默认巡航点）。"""
        if not self.is_pet_form() or self._pet is None:
            return
        self._pet_manual_dock = False
        self._pet_dock_side = None
        self._pet_peeking = False
        self._pet_dock_alpha.to(1.0, 260, 0.9)
        target = self._pet.default_anchor(self._avail())
        self._pet_returning_from_dock = True
        self.fx.to(target.x(), 400, 0.78)
        self.fy.to(target.y(), 400, 0.78)
        self._save_pet_pos(force=True)
        self._kick()

    def _pet_dock_target(self, peeking: bool) -> QtCore.QPointF:
        sg = self.scr.geometry()
        cw, ch = self._pet.compact_size() if self._pet is not None else (84.0, 72.0)
        y = clamp(self._pet_dock_y, sg.top() + 90.0, max(sg.top() + 90.0, sg.bottom() - 90.0))
        if self._pet_dock_side == "left":
            x = (sg.left() + cw / 2.0 + 10.0) if peeking else (sg.left() - cw / 2.0 + 8.0)
        else:
            x = (sg.right() + 1.0 - cw / 2.0 - 10.0) if peeking else (sg.right() + 1.0 + cw / 2.0 - 8.0)
        return QtCore.QPointF(x, y)

    def _inside_pet_dock_strip(self, gp: QtCore.QPoint) -> bool:
        if self._pet_dock_side is None or self.expanded or self.passthrough():
            return False
        sg = self.scr.geometry()
        _, ch = self._pet.compact_size() if self._pet is not None else (84.0, 72.0)
        y_ok = abs(gp.y() - self._pet_dock_y) <= ch / 2.0 + 20.0
        if not y_ok:
            return False
        if self._pet_dock_side == "left":
            return gp.x() <= sg.left() + 14
        return gp.x() >= sg.right() - 14

    def _sync_pet_dock(self) -> None:
        if not self.is_pet_form() or self._pet is None:
            return
        want = self._pet_wants_dock()
        if want and self._pet_dock_side is None:
            if self.mode == "drag":
                return
            pos = self._pet_anchor_before_expand or self._pet.position()
            self._pet_pre_dock_pos = QtCore.QPointF(pos)
            sg = self.scr.geometry()
            self._pet_dock_side = "left" if pos.x() < sg.center().x() else "right"
            self._pet_dock_y = clamp(pos.y(), sg.top() + 90.0, max(sg.top() + 90.0, sg.bottom() - 90.0))
            self._pet_peeking = False
            self._pet_returning_from_dock = False
            if self.expanded and not self.locks and not self.pinned():
                self.collapse()
            if not self.expanded:
                t = self._pet_dock_target(peeking=False)
                self.fx.snap(pos.x())
                self.fy.snap(pos.y())
                self.fx.to(t.x(), 380, 0.80)
                self.fy.to(t.y(), 380, 0.80)
                self._pet_dock_alpha.to(0.36, 200, 0.9)
            self._kick()
        elif (not want) and self._pet_dock_side is not None:
            self._pet_dock_side = None
            self._pet_peeking = False
            self._pet_dock_alpha.to(1.0, 260, 0.9)
            if not self.expanded and self._pet_pre_dock_pos is not None:
                R = self._avail()
                cw, ch = self._pet.compact_size()
                tx = clamp(self._pet_pre_dock_pos.x(), R.left() + cw / 2.0, R.right() + 1.0 - cw / 2.0)
                ty = clamp(self._pet_pre_dock_pos.y(), R.top() + ch / 2.0, R.bottom() + 1.0 - ch / 2.0)
                self._pet_returning_from_dock = True
                self.fx.to(tx, 380, 0.78)
                self.fy.to(ty, 380, 0.78)
            self._pet_pre_dock_pos = None
            self._kick()

    def _pet_active_60fps(self) -> bool:
        """桌宠形态是否处于需要 60fps 全速重绘的活跃状态。"""
        if not self.is_pet_form() or self._pet is None or self._fs_hidden:
            return False
        if (self.mode != "anchored" or self._pet_collapsing
                or self._pet_returning_from_dock or self._dropping or self._drop_band):
            return True
        if not (self.sw.rest and self.sh.rest and self.fx.rest and self.fy.rest and self._pet_dock_alpha.rest):
            return True
        if self._msg_pulse_active():
            return True
        # 全屏贴边静静躲藏时（未探头、未展开）不必空转 60fps，省电不抢游戏帧率
        if self._pet_dock_side is not None and not self._pet_peeking and not self.expanded:
            return False
        if self._pet.is_busy():
            return True
        if not self.expanded:
            lvl = self.compact.pet.activity_level(self._pet_look_moved)
            if lvl != "ambient":
                return True
        return False

    def _build_pet_state(self) -> PetState:
        gp = QtCore.QPointF(QtGui.QCursor.pos())
        center = self.body.center() + QtCore.QPointF(self._win_origin)
        rel = gp - center
        near = (abs(rel.x()) < self.body.width() / 2.0 + 48.0
                and abs(rel.y()) < self.body.height() / 2.0 + 48.0)
        bubble_text = ""
        bubble_color = None
        act = getattr(self.compact, "_act", None)
        if isinstance(act, dict) and act.get("title") and not self.compact.result_active():
            bubble_text = str(act.get("title") or "")
            bubble_color = self.compact.activity_color()
        pulse = self._msg_pulse_strength()
        unread = sum(v for v in self.compact.badges.values() if isinstance(v, (int, float)))
        return PetState(
            mood=str(getattr(self.compact.pet, "mood", "idle") or "idle"),
            look=rel,
            cursor_global=gp,
            near=near,
            dragging=(self.mode == "drag"),
            dropping=bool(self._dropping or self._drop_band),
            agent_active=int(getattr(self.compact, "agent_count", 0) or 0),
            unread=int(unread),
            pulse=pulse,
            pulse_color=self._msg_pulse_col if pulse > 0.01 else self._unread_col,
            audio_peak=float(self.peak_fn() or 0.0),
            reduce_motion=bool(cfg.get("island.living.life.reduce_motion")),
            t=time.perf_counter() - self._t0,
            bubble_text=bubble_text,
            bubble_color=bubble_color,
            face=self.compact.pet,
        )

    def set_form(self, form: str) -> None:
        target = str(form or FORM_CAPSULE)
        if target not in VALID_FORMS:
            target = FORM_CAPSULE
        if target == self._form:
            return
        if self.mode == "drag":
            QtWidgets.QApplication.restoreOverrideCursor()
        if self._pet is not None and target == FORM_CAPSULE:
            self._save_pet_pos(force=True)
        prev_was_pet = self.is_pet_form()
        self._form = target
        cfg.set("island.form", target)
        self.drips.clear()
        self.locks.discard("pet_open")
        self._pet_anchor_before_expand = None
        self._pet_collapsing = False
        self._pet_dock_side = None
        self._pet_manual_dock = False
        self._pet_pre_dock_pos = None
        self._pet_peeking = False
        self._pet_returning_from_dock = False
        self._pet_dock_alpha.snap(1.0)
        self._pet_hover_suppress_until = 0.0
        self._press = None
        self._click_timer.stop()

        if is_pet_form(target):
            old_pos = self._pet.position() if self._pet is not None else None
            self._pet = create_avatar(target)
            if self._pet is not None:
                pos = old_pos if old_pos is not None else self._load_pet_anchor()
                self._pet.set_position(pos.x(), pos.y())
                R = self._avail()
                # 切入桌宠时确保位置落在当前可用区内
                cw, ch = self._pet.compact_size()
                cx = clamp(pos.x(), R.left() + cw / 2.0, R.right() + 1.0 - cw / 2.0)
                cy = clamp(pos.y(), R.top() + ch / 2.0, R.bottom() + 1.0 - ch / 2.0)
                self._pet.set_position(cx, cy)
                self.fx.snap(cx)
                self.fy.snap(cy)
                self._pet_last_saved = (cx, cy)
            self.neck_edge = None
            self.neck_s.snap(0)
            self.mode = "anchored"
            if self.expanded:
                c_exp = self._pet_expand_center(self._pet.position()) if self._pet else self._avail().center()
                self.fx.to(c_exp.x(), 460, 0.78)
                self.fy.to(c_exp.y(), 460, 0.78)
            else:
                cw, ch = self.target_size()
                self.sw.to(cw, 420, 0.66)
                self.sh.to(ch, 420, 0.66)
                self._sync_pet_dock()
        else:
            self._pet = None
            self.neck_edge = self.edge
            self.neck_s.snap(1)
            self.mode = "anchored"
            cw, ch = self.target_size()
            if prev_was_pet:
                self.sw.to(cw, 420, 0.66)
                self.sh.to(ch, 420, 0.66)
        self._place_nav()
        self._update_geometry(force=True)
        self.form_changed.emit(target)
        self._kick()

    def _strip_wanted(self) -> bool:
        """是否想压成细边：用户开了「收起时留细边」，或活岛判定全屏 / 顶边浏览器避让。
        新消息到达期间临时探出展示气泡，结束后自动缩回细边。"""
        if self.is_pet_form():
            return False
        if self.compact.wants_peek_from_strip():
            return False
        if self.edge_strip:
            return True
        return self.living is not None and self.living.wants_strip(self.edge)

    def target_size(self) -> tuple[float, float]:
        if self.expanded:
            return self.expanded_size()
        if self.is_pet_form():
            if self.compact.result_active():
                return self.compact.size_hint()
            return self._pet.compact_size()
        if self._strip_wanted() and self.mode != "drag":
            if self.edge in ("top", "bottom"):
                return STRIP_LENGTH, STRIP_DEPTH
            return STRIP_DEPTH, STRIP_LENGTH
        w, h = self.compact.size_hint()
        if self.living is not None and self.mode == "anchored":
            mw, mh = self.living.size_mul()
            w, h = w * mw, h * mh
        return w, h

    # ================================================================ 位置固定
    @property
    def position_preset(self) -> str:
        """位置固定："free" 自由拖动；top/bottom/left/right 钉在对应边的正中，且不可拖动。"""
        p = str(cfg.get("island.position", "free") or "free").lower()
        return p if p in ("top", "bottom", "left", "right") else "free"

    def pinned_position(self) -> bool:
        """位置被固定（不可拖动）。"""
        return self.position_preset != "free"

    def set_position_preset(self, preset: str):
        p = str(preset or "free").lower()
        if p not in ("free", "top", "bottom", "left", "right"):
            p = "free"
        cfg.set("island.position", p)
        if p != "free":
            # 固定：立刻归位到该边正中；正在拖动就直接落位，不走吸附动画
            if self.mode == "drag":
                QtWidgets.QApplication.restoreOverrideCursor()
                self.drips.clear()
                self.neck_edge = None
                self.neck_s.snap(0)
            self.mode = "anchored"
            self.edge = p
            self.pos_frac = 0.5
        else:
            # 回到自由：从这里的位置继续，拖到哪记到哪
            self.mode = "anchored"
            cfg.set("island.edge", self.edge, save=False)
            cfg.set("island.pos", round(self.pos_frac, 4), save=False)
        self._place_nav()
        self._update_geometry(True)
        self._kick()

    @property
    def edge_strip(self) -> bool:
        return bool(cfg.get("island.edge_strip", False))

    def set_edge_strip(self, enabled: bool):
        cfg.set("island.edge_strip", enabled)
        self.poke.snap(0)
        if self.is_pet_form():
            self._sync_pet_dock()
        self._kick()

    def expand(self, page: str | None = None):
        if self.mode != "anchored" or self._fs_hidden:
            return
        if self.compact.result_active():
            # 展开就把结果条收掉：面板盖上来之后那段文字再也看不见，
            # 留着只会让紧凑态在收起时又突然冒出来。
            self.compact.clear_result()
        if not self.expanded:
            # 打开时停留在上次收起前的页面（热键 / 托盘等指定了页面的除外）
            self.show_page(page or self._page_key)
        elif page:
            self.show_page(page)
        if not self.expanded:
            self.expanded = True
            self._pet_collapsing = False
            self._pet_returning_from_dock = False
            self._reassert_topmost()                  # 展开瞬间必须立刻在最上面，不等看门狗
            if self.is_pet_form() and self._pet is not None:
                if self._pet_dock_side is not None:
                    self._pet_peeking = True
                    anchor = self._pet_dock_target(peeking=True)
                    self._pet_dock_alpha.to(1.0, 320, 0.9)
                else:
                    anchor = self._pet.position()
                self._pet_anchor_before_expand = QtCore.QPointF(anchor)
                # 展开第 0 帧一次性把静态 900×720 舞台对齐到联合包围盒，之后整段展开/收起零窗口移动
                stage_orig = self._pet_pick_stage_origin(anchor)
                if stage_orig != self._win_origin:
                    self._win_origin = stage_orig
                    self.move(stage_orig)
                c_exp = self._pet_expand_center(anchor)
                self.fx.snap(anchor.x())
                self.fy.snap(anchor.y())
                self.fx.to(c_exp.x(), 460, 0.78)
                self.fy.to(c_exp.y(), 460, 0.78)
            self.compact_a.to(0, 900, 1.0)
            self.poke.snap(0.0)                       # 展开时清掉按压形变
            # 清掉上一轮「不缩回目标以下」的地板状态：收起期间那段逻辑不跑，
            # _floor_t 还停在展开尺寸、_floor_on 也还是 True，不清的话第二次
            # 以后的展开会在第一帧就把弹簧吸附到目标尺寸——形状整块弹开，
            # 只剩内容淡入（实测 sw 一帧从 157 跳到 640）。
            self._floor_t.clear()
            self._floor_on.clear()
            w, h = self.target_size()
            zeta = 0.74 if self.is_pet_form() else 0.62
            stiff = 460 if self.is_pet_form() else 420
            self.sw.to(w, stiff, zeta)
            self.sh.to(h, stiff, zeta)
            self.content_a.snap(0)
            tw, th = self.target_size()
            self.content.setGeometry(self._content_rect(tw, th))   # 先隐藏，形状长大后再显示
            if self.passthrough():
                self._apply_passthrough()
            self._defer_show(self.pages[self.stack.currentIndex()])
            self.expanded_changed.emit(True)
        self._kick()

    def collapse(self):
        if not self.expanded or self.pinned():     # 图钉：保持展开
            return
        if self._page_ghost is not None:
            self._page_ghost.dismiss()
            self._page_ghost = None
        self.expanded = False
        self.content_a.snap(0)
        self.content.hide()                   # 立即隐藏内容，玻璃形状再收回胶囊
        self.release_focus()
        if self.passthrough():
            self._apply_passthrough()
        self.locks.discard("pin")
        if self.is_pet_form() and self._pet is not None:
            self.locks.discard("pet_open")
            self._pet_collapsing = True
            if self._pet_dock_side is not None or self._pet_wants_dock():
                if self._pet_dock_side is None:
                    self._sync_pet_dock()
                self._pet_peeking = False
                anchor = self._pet_dock_target(peeking=False)
                self._pet_dock_alpha.to(0.36, 200, 0.9)
            else:
                anchor = self._pet_anchor_before_expand or self._pet.position()
            self._pet.set_position(anchor.x(), anchor.y())
            self.fx.to(anchor.x(), 460, 0.76)
            self.fy.to(anchor.y(), 460, 0.76)
            cw, ch = self.target_size()
            self.sw.to(cw, 460, 0.72)
            self.sh.to(ch, 460, 0.72)
            self._pet_anchor_before_expand = None
        self.pages[self.stack.currentIndex()].on_hide()
        if cfg.get("island.last_tab") != self._page_key:
            cfg.set("island.last_tab", self._page_key)          # 下次（包括重启后）打开仍是这一页
        self.expanded_changed.emit(False)
        self._kick()

    def toggle(self, page: str | None = None):
        if page and page not in self.nav.keys():
            return
        if self.expanded and (page is None or page == self._page_key):
            if self.pinned():
                self.set_pinned(False)
            self.collapse()
        else:
            self.expand(page)
            self.locks.add("pin")

    def refresh_pages(self):
        hidden = cfg.get("island.hidden_pages") or []
        items = [(pg.key, getattr(pg, "paint_glyph", None) or pg.glyph, pg.title) for pg in self.pages
                 if pg.key == "home" or pg.key not in hidden]
        # 用户拖拽过的顺序优先（island.page_order 只存图标 key，home 永远第一位）
        order = cfg.get("island.page_order") or []
        if isinstance(order, list) and order:
            rank = {str(key): i for i, key in enumerate(order)}
            items.sort(key=lambda t: (0 if t[0] == "home"
                                      else 1 + rank.get(t[0], len(order))))
        current = self._page_key if any(key == self._page_key for key, _, _ in items) else "home"
        self.nav.set_items(items, current)
        self.show_page(current)

    def _on_nav_reordered(self, keys: list) -> None:
        """导航图标拖拽排序后持久化（home 固定第一位，不写进配置）。"""
        cfg.set("island.page_order", [k for k in keys if k != "home"], save=True)
        self.refresh_pages()

    def show_page(self, key: str):
        keys = self.nav.keys()
        if key not in keys:
            return
        old = self.stack.currentIndex()
        i = self.stack.indexOf(self.page_by_key[key])
        self._page_key = key
        self.nav.set_current(key)
        if i != old:
            pm_old = None
            if self.expanded:
                self.pages[old].on_hide()
                # 连切时直接离屏合成当前过渡中途帧，否则抓旧页纯透明控件像素（不含毛玻璃底）
                if self._page_ghost is not None and not self._page_ghost._dead:
                    sz = self.stack.size()
                    if not sz.isEmpty():
                        dpr = max(1.0, float(self.devicePixelRatioF()))
                        pm_old = self._page_ghost.snapshot(sz.width(), sz.height(), dpr)
                else:
                    pm_old = self._page_snapshot(self.pages[old])
            # 切换期间短暂暂停 stack 刷屏，防止切页与隐藏之间漏出半切换帧导致闪屏
            self.stack.setUpdatesEnabled(False)
            try:
                self.stack.setCurrentIndex(i)
                if self.expanded:
                    self._page_handoff(pm_old, old, i)
            finally:
                self.stack.setUpdatesEnabled(True)
            if self.expanded:
                self._defer_show(self.pages[i])
        if self.expanded:
            w, h = self.target_size()
            self.sw.to(w, 440, 0.68)
            self.sh.to(h, 440, 0.68)
            if self.is_pet_form() and self._pet is not None:
                anchor = self._pet_anchor_before_expand or self._pet.position()
                c_exp = self._pet_expand_center(anchor)
                self.fx.to(c_exp.x(), 440, 0.76)
                self.fy.to(c_exp.y(), 440, 0.76)
            self.update()
        self._kick()

    def _defer_show(self, pg):
        """页面的数据刷新稍后执行，让形变动画先跑起来。"""
        QtCore.QTimer.singleShot(40, lambda: pg.on_show() if self.expanded and self.pages[self.stack.currentIndex()] is pg else None)

    def _grab_widget(self, widget: QtWidgets.QWidget, size: QtCore.QSize | None = None) -> QtGui.QPixmap | None:
        """把单个页面或幽灵控件渲染到纯透明 QPixmap（不含岛本体毛玻璃，彻底防重影闪屏）。"""
        if bool(cfg.get("island.living.life.reduce_motion")):
            return None
        if not self.content.isVisible():
            return None
        sz = size if (size is not None and not size.isEmpty()) else widget.size()
        if sz.isEmpty():
            return None
        prev_sz = widget.size()
        resized = sz != prev_sz
        if resized:
            widget.resize(sz)
            lay = widget.layout()
            if lay is not None:
                lay.activate()
        dpr = max(1.0, float(self.devicePixelRatioF()))
        pm = QtGui.QPixmap(max(1, round(sz.width() * dpr)), max(1, round(sz.height() * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        # 只传 DrawChildren（不带 DrawWindowBackground），防止滚动区等子控件在透明底上刷出不透明块
        widget.render(pm, QtCore.QPoint(), QtGui.QRegion(0, 0, sz.width(), sz.height()),
                      QtWidgets.QWidget.RenderFlag.DrawChildren)
        if resized:
            widget.resize(prev_sz)
        return None if pm.isNull() else pm

    def _page_snapshot(self, page: QtWidgets.QWidget | None = None):
        """抓页面纯透明像素；减少动效 / 区域无效时返回 None（调用方退化为硬切）。"""
        pg = page if page is not None else self.pages[self.stack.currentIndex()]
        sz = self.stack.size()
        if sz.isEmpty():
            return None
        return self._grab_widget(pg, sz)

    def _page_handoff(self, pm_old, old_i: int, new_i: int):
        """M1 换页过渡（v8 单画布原子合成版，island.page_transition）：
        dissolve 溶解（默认）/ push 推移 / glass 玻璃沉浮，cut 硬切不建幽灵。"""
        mode = cfg.get("island.page_transition")
        if mode not in ("dissolve", "push", "glass"):
            if self._page_ghost is not None:
                self._page_ghost.dismiss()
                self._page_ghost = None
            return                                  # cut / 未知值：硬切
        if pm_old is None:
            return
        if self._page_ghost is not None:
            self._page_ghost.dismiss(restore_stack=False)
            self._page_ghost = None
        # 按目标页最终高度预排版抓取新帧，过渡收尾显示实况 stack 时零错位、零闪屏
        new_pg = self.pages[new_i]
        target_sz = QtCore.QSize(max(1, self.stack.width()), max(1, new_pg.preferred_height()))
        pm_new = self._grab_widget(new_pg, target_sz)
        if pm_new is None:
            self.stack.show()
            return
        self.stack.hide()
        self._page_ghost = _PageGhost(pm_old, pm_new, 1 if new_i > old_i else -1, self, mode)

    def page_size_changed(self):
        """页面内容高度变化时由页面调用。"""
        if self.expanded:
            w, h = self.target_size()
            self.sh.to(h, 440, 0.62)
            if self.is_pet_form() and self._pet is not None:
                anchor = self._pet_anchor_before_expand or self._pet.position()
                c_exp = self._pet_expand_center(anchor)
                self.fx.to(c_exp.x(), 440, 0.76)
                self.fy.to(c_exp.y(), 440, 0.76)
            self._kick()

    def activity(self, act: dict, duration: float = 2.4, leads: bool = False):
        self.compact.show_activity(act, duration, leads=leads)
        self._kick()

    def pulse_message(self, color: QtGui.QColor | str | None):
        """新消息到达：触发来源色双拍光波脉冲并记住最新未读来源色。"""
        if color is None:
            return
        c = QtGui.QColor(color)
        if not c.isValid():
            return
        self._msg_pulse_col = c
        self._unread_col = QtGui.QColor(c)
        self._msg_pulse_t0 = time.monotonic()
        self._kick()

    def set_unread_color(self, color: QtGui.QColor | str | None):
        """同步未读常驻光带颜色（未读归零传 None 恢复主题色）。"""
        if color is None:
            if self._unread_col is not None:
                self._unread_col = None
                self._kick()
            return
        c = QtGui.QColor(color)
        if c.isValid() and self._unread_col != c:
            self._unread_col = c
            self._kick()

    def _msg_pulse_strength(self) -> float:
        """到达脉冲强度 0..1：1.8s 内两拍亮脉冲，减少动效时为平缓单段。"""
        if self._msg_pulse_col is None or self._msg_pulse_t0 <= 0.0:
            return 0.0
        dt = time.monotonic() - self._msg_pulse_t0
        if dt < 0.0 or dt >= 1.8:
            return 0.0
        u = dt / 1.8
        if bool(cfg.get("island.living.life.reduce_motion")):
            return clamp(1.0 - u, 0.0, 1.0) * 0.75
        beat = abs(math.sin(u * math.pi * 2.0))
        env = (1.0 - u) ** 0.75
        return clamp((0.25 + 0.75 * beat) * env, 0.0, 1.0)

    def _msg_pulse_active(self) -> bool:
        return self._msg_pulse_strength() > 0.005

    def _unread_glow_active(self) -> bool:
        return (self._unread_col is not None
                and any(v > 0 for v in self.compact.badges.values()))

    def leads_available(self) -> bool:
        """Life Leads 是否可用（app.on_notified 决定消息要不要走察觉期）：
        收起态、可见、非细边、没在拖动，生命感开着且未开减少动效。其余场景一律直显。"""
        if self.expanded or self._strip_wanted() or self.mode == "drag" or not self.isVisible():
            return False
        life = cfg.get("island.living.life") or {}
        return bool(life.get("enabled")) and not bool(life.get("reduce_motion"))

    def _set_content_opacity(self, a: float):
        """不再使用 QGraphicsOpacityEffect：在透明分层窗口里，带效果的子控件会单独重绘，
        偶尔出现"有内容、没有玻璃底"的帧。内容改为：形状长到约 70% 后直接显示（被形状裁剪），收起时立即隐藏。"""
        return

    # ================================================================ 拖动
    def begin_drag(self, gpos: QtCore.QPoint | None = None):
        if self.mode == "drag" or self.passthrough():
            return
        if not self.is_pet_form() and self.pinned_position():   # 位置固定：胶囊不许拖动
            return
        gpos = QtCore.QPointF(gpos or QtGui.QCursor.pos())
        c = self.body.center() + QtCore.QPointF(self._win_origin)
        if self.expanded:
            self.expanded = False
            self.content_a.snap(0)
            self._set_content_opacity(0)
            self.content.hide()
            self.release_focus()
            self.locks.discard("pin")
            self.locks.discard("pet_open")
            self._pet_anchor_before_expand = None
            self._pet_collapsing = False
            self.pages[self.stack.currentIndex()].on_hide()
            self.expanded_changed.emit(False)
            # 收成胶囊 / 桌宠，中心向鼠标靠拢
            c = QtCore.QPointF(gpos)
        self.compact_a.to(1, 500, 1.0)
        cw, ch = self._pet.compact_size() if self.is_pet_form() else self.compact.size_hint()
        self.sw.to(cw, 300, 0.55)
        self.sh.to(ch, 300, 0.55)
        self.mode = "drag"
        self.fx.snap(c.x())
        self.fy.snap(c.y())
        if self.is_pet_form() and self._pet is not None:
            self._pet_dock_side = None
            self._pet_manual_dock = False
            self._pet_peeking = False
            self._pet_returning_from_dock = False
            self._pet_dock_alpha.to(1.0, 260, 0.9)
            self._pet.set_position(c.x(), c.y())
            self._pet.begin_drag(gpos)
        self.drag_off = c - gpos
        if not (self.body.contains(QtCore.QPointF(gpos) - QtCore.QPointF(self._win_origin))):
            self.drag_off = QtCore.QPointF(0, 0)
        QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.ClosedHandCursor)
        self._kick()

    def _drag_target(self):
        cursor = QtGui.QCursor.pos()
        target = QtCore.QPointF(cursor) + self.drag_off
        screen = QtGui.QGuiApplication.screenAt(cursor)
        if screen and screen != self.scr:
            self.scr = screen
            self.neck_edge = None
            self.neck_s.snap(0)
            self.drips.clear()
            # 不让弹簧穿过不同 DPI 的屏幕之间没有逻辑坐标的区域。
            self.fx.snap(target.x())
            self.fy.snap(target.y())
        return target

    def _end_drag(self):
        QtWidgets.QApplication.restoreOverrideCursor()
        c = self._drag_target()
        if self.is_pet_form() and self._pet is not None:
            self._pet.set_position(c.x(), c.y())
            self._pet.end_drag(self.fx.v, self.fy.v)
            self.neck_edge = None
            self.neck_s.snap(0)
            self.mode = "anchored"
            self._save_pet_pos(force=True)
            self._sync_pet_dock()
            self._kick()
            return
        R = self._avail()
        w, h = self.sw.target, self.sh.target
        body = QtCore.QRectF(c.x() - w / 2, c.y() - h / 2, w, h)
        gaps = {
            "top": body.top() - R.top(),
            "bottom": R.bottom() + 1 - body.bottom(),
            "left": body.left() - R.left(),
            "right": R.right() + 1 - body.right(),
        }
        # 横向的边更"吸"一点（胶囊横放时贴左右边比较少见）
        weights = {"top": 1.0, "bottom": 1.0, "left": 1.35, "right": 1.35}
        edge = min(gaps, key=lambda k: gaps[k] * weights[k])
        self.edge = edge
        horiz = edge in ("top", "bottom")
        along0 = c.x() if horiz else c.y()
        v_along = self.fx.v if horiz else self.fy.v
        # 速度投影：朝边缘运动 => gap 减小
        v_toward = (-self.fy.v if edge == "top" else self.fy.v if edge == "bottom"
                    else -self.fx.v if edge == "left" else self.fx.v)
        self.along.snap(along0)
        self.along.v = v_along
        lo, hi = self._along_range(edge, w, h)
        self.along.to(clamp(along0, lo, hi), 240, 0.74)
        self.gap.snap(max(-4.0, gaps[edge]))
        self.gap.v = -v_toward
        self.gap.to(0, 300, 0.38)
        self.mode = "snap"
        if self.neck_edge and self.neck_edge != edge:
            self._break_neck()
        self._kick()

    def _break_neck(self):
        if not self.neck_edge:
            return
        e = self.neck_edge
        horiz = e in ("top", "bottom")
        c = self.body.center() + QtCore.QPointF(self._win_origin)
        s = Spring(7.5, 160, 0.45, 0.05)
        s.to(0)
        self.drips.append({"edge": e, "line": self._line(e), "c": c.x() if horiz else c.y(), "r": s})
        self.neck_edge = None
        self.neck_s.snap(0)

    # ================================================================ 每帧
    def _set_interval(self, ms: int):
        """只在目标值与当前值不同时才改间隔。

        对运行中的 QTimer 调 setInterval() 会**重建定时器**（计时从改的那一刻重新
        开始），每帧都调一次等于把周期变成「本帧耗时 + 间隔」。展开这种重绘要
        8~9ms 的阶段，16ms 档会因此掉成 ~32ms 一帧（实测 work=8ms + 每帧
        setInterval 时帧间隔中位数 31.5ms）。所以只在档位真变了才写。"""
        if self.timer.interval() != ms:
            self.timer.setInterval(ms)

    def _animating(self) -> bool:
        """是否硬动画在跑（形变 / 内容显隐 / 液体颈 / 拖拽）：这些必须全速帧，
        不能等 100ms 的常态心跳。"""
        if self._pet_active_60fps():
            return True
        if self.mode != "anchored":
            return True
        for s in (self.sw, self.sh, self.content_a, self.compact_a, self.neck_s):
            if not s.rest:
                return True
        return False

    def _shaping(self) -> bool:
        """形状正在变（展开 / 收起 / 吸附 / 拖拽）：此时玻璃要每帧重画整块，
        描边和形变波都退到简化路径（见 _update_geometry 与 paintEvent 的说明）。"""
        if self.is_pet_form() and not (self.fx.rest and self.fy.rest):
            return True
        return self.mode != "anchored" or not (self.sw.rest and self.sh.rest)

    def _kick(self):
        if not self.timer.isActive():
            self._last = time.perf_counter()
            self.timer.start()
        elif self.timer.interval() > 16 and self._animating():
            # 常态心跳（AMBIENT_MS）或 33ms 档期间启动了硬动画：立刻拉回全速档，
            # 否则展开 / 收起的第一帧要等下一次心跳，最多晚 100ms 才动起来。
            self.timer.setInterval(16)

    def _weather_anim_active(self) -> bool:
        return (self.expanded and self._page_key == "weather"
                and not bool(cfg.get("island.living.life.reduce_motion")))

    def _ghost_active(self) -> bool:
        return self._page_ghost is not None and not self._page_ghost._dead

    def _needs_frames(self) -> bool:
        if self.is_pet_form() and not self._fs_hidden:
            return True
        if self.mode != "anchored" or self.drips or self._bd_prev is not None:
            return True
        if self._ghost_active() or self._weather_anim_active():
            return True
        for s in (self.sw, self.sh, self.content_a, self.compact_a, self.neck_s):
            if not s.rest:
                return True
        if self.living is not None and self.living.moving():
            return True
        if self._msg_pulse_active():
            return True
        if not self.expanded and not self._fs_hidden and (not self._strip_wanted() or self._unread_glow_active()):
            return True                  # 收起态：常态动画（圆角呼吸 + 底边光带）或细边未读呼吸
        return False

    def _ambient_only(self) -> bool:
        """纯常态动画：收起 + 时钟视图 + 全部弹簧静止 + 活岛安静 + 无气泡/字幕/结果/到达脉冲。

        此刻画面里只剩圆角呼吸（0.27Hz）/ 底边光带呼吸（0.19Hz）/ Agent 脉搏（0.54Hz）/
        时钟进位（1/分钟）这类慢效果，重绘不必跟满 38Hz（§6.3-①）。音乐/形象视图、
        气泡字幕期间 busy() 为真，不在此列。玻璃交叉淡化不算硬动画（那是身后画面
        变了，不是岛自己在动），同样按常态档节流。"""
        if self.is_pet_form():
            return False
        return (self.mode == "anchored" and not self.expanded and not self.drips
                and (self.living is None or not self.living.moving())
                and not self._msg_pulse_active()
                and not self.compact.busy()
                and all(s.rest for s in (self.sw, self.sh, self.fx, self.fy, self.along,
                                         self.gap, self.neck_s, self.content_a,
                                         self.compact_a, self.poke)))

    def _frame_due(self) -> bool:
        """本 tick 要不要真的重绘（脏标记跳帧）。准绳：动画请求非零就照画——

        硬动画（吸附外的拖/吸、任一弹簧、水滴、活岛形变、到达脉冲、气泡/字幕/结果）全部照画
        不误；真正静下来后（含玻璃交叉淡化——那是身后画面变了，不是岛自己在动）
        按 AMBIENT_MS 节流，窗口一过必画一帧（心跳兜底，任何漏标的变化最多迟
        AMBIENT_MS 现身）。跳的是 update() 请求，tick 本身照跑。"""
        if self._pet_active_60fps():
            self._last_paint = time.perf_counter()
            return True
        if (self.mode != "anchored" or self.drips
                or self._ghost_active()
                or (self.living is not None and self.living.moving())
                or self._msg_pulse_active()
                or self.compact.busy()):
            self._last_paint = time.perf_counter()
            return True
        for s in (self.sw, self.sh, self.fx, self.fy, self.along, self.gap,
                  self.neck_s, self.content_a, self.compact_a, self.poke):
            if not s.rest:
                self._last_paint = time.perf_counter()
                return True
        now = time.perf_counter()
        if self.is_pet_form() and not self.expanded:
            # 桌宠静置呼吸与珠光流转保持至少 30fps，绝不掉进 10fps 档位造成肉眼顿挫
            if now - self._last_paint >= 1 / 32.0:
                self._last_paint = now
                return True
            return False
        if self._weather_anim_active() and now - self._last_paint >= 1 / 30.0:
            self._last_paint = now
            return True
        if now - self._last_paint >= AMBIENT_MS / 1000.0:
            self._last_paint = now
            return True
        return False

    def _tick(self):
        now = time.perf_counter()
        dt = min(1 / 30, max(1 / 240, now - self._last))
        self._last = now
        if self.living is not None:
            self.living.step(dt)

        if self.mode == "drag":
            if not (user32.GetAsyncKeyState(0x01) & 0x8000):
                self._end_drag()
            else:
                cp = self._drag_target()
                if self.is_pet_form():
                    self.fx.to(cp.x(), 2200, 0.88)
                    self.fy.to(cp.y(), 2200, 0.88)
                else:
                    self.fx.to(cp.x())
                    self.fy.to(cp.y())
        if not self.expanded:
            cw, ch = self.target_size()
            if abs(self.sw.target - cw) > 0.5 or abs(self.sh.target - ch) > 0.5:
                if self.content_a.x < 0.12:
                    self.sw.to(cw, 460, 0.64)
                    self.sh.to(ch, 460, 0.64)
                    if self.compact_a.target < 1:
                        self.compact_a.to(1, 420, 1.0)
        else:
            w, h = self.target_size()
            # 形状长到完整尺寸后才显示内容（之后不会再缩到比内容小），全程不需要遮罩。
            # 桌宠形态同时等待位移弹簧基本到位，避免显示后子控件再跟着移位引起重绘掉帧。
            pos_ready = (
                not self.is_pet_form()
                or (abs(self.fx.x - self.fx.target) <= 2.5 and abs(self.fy.x - self.fy.target) <= 2.5)
            )
            if self.sh.x >= h - 1.5 and self.sw.x >= w - 1.5 and pos_ready and self.content_a.target < 1:
                self.content_a.snap(1)
                tw, th = self.target_size()
                self.content.setGeometry(self._content_rect(tw, th, self.body))
                self.content.show()

        for s in (self.sw, self.sh, self.fx, self.fy, self.along, self.gap, self.neck_s,
                  self.content_a, self.compact_a, self.poke, self._pet_dock_alpha):
            s.step(dt)
        if self.is_pet_form() and self._pet is not None:
            # 贴边躲藏透明度动态调整：静置 0.36，新消息脉冲 0.85，探头或展开 1.0
            want_alpha = 1.0
            if self._pet_dock_side is not None and not self._pet_peeking and not self.expanded:
                want_alpha = 0.85 if self._msg_pulse_active() else 0.36
            if abs(self._pet_dock_alpha.target - want_alpha) > 0.01:
                self._pet_dock_alpha.to(want_alpha, 240, 0.9)

            if self.mode == "drag":
                self._pet_collapsing = False
                self._pet_returning_from_dock = False
                self._pet.drag_to(QtCore.QPointF(self.fx.x, self.fy.x), dt)
            elif not self.expanded:
                if self._pet_collapsing:
                    # 面板正在缩回桌宠：暂不推进重力与自主跳跃，等尺寸与位置均收敛到 2px 内立即交接并给轻柔果冻抖动
                    settled = (
                        abs(self.sw.x - self.sw.target) < 2.2
                        and abs(self.sh.x - self.sh.target) < 2.2
                        and abs(self.fx.x - self.fx.target) < 2.2
                        and abs(self.fy.x - self.fy.target) < 2.2
                    )
                    if settled:
                        self._pet_collapsing = False
                        self._pet.set_position(self.fx.target, self.fy.target)
                        self.fx.snap(self.fx.target)
                        self.fy.snap(self.fy.target)
                        self.sw.snap(self.sw.target)
                        self.sh.snap(self.sh.target)
                        if self._pet_dock_side is None:
                            self._pet.on_collapse_land()
                elif self._pet_dock_side is not None:
                    # 全屏贴边躲猫猫状态：暂停重力小跳，平滑贴住侧边（或探头滑出）
                    target = self._pet_dock_target(peeking=self._pet_peeking)
                    if abs(self.fx.target - target.x()) > 0.5 or abs(self.fy.target - target.y()) > 0.5:
                        self.fx.to(target.x(), 420, 0.78)
                        self.fy.to(target.y(), 420, 0.78)
                    self._pet.set_position(self.fx.x, self.fy.x)
                elif self._pet_returning_from_dock:
                    # 退出全屏：平滑蹦回躲藏前的桌面位置后再交还自由物理
                    if abs(self.fx.x - self.fx.target) < 2.2 and abs(self.fy.x - self.fy.target) < 2.2:
                        self._pet_returning_from_dock = False
                        self._pet.set_position(self.fx.target, self.fy.target)
                        self.fx.snap(self.fx.target)
                        self.fy.snap(self.fy.target)
                        self._pet.on_collapse_land()
                    else:
                        self._pet.set_position(self.fx.x, self.fy.x)
                else:
                    self._pet.step(dt, self._avail(), self._build_pet_state())
                    pos = self._pet.position()
                    self.fx.snap(pos.x())
                    self.fy.snap(pos.y())
                    self._save_pet_pos()
        if abs(self.poke.x) > 0.01 or self.poke.target:
            if self._poke_sm.isNull():
                self._poke_sm = QtCore.QPointF(self._poke_pt)
            self._poke_sm += (self._poke_pt - self._poke_sm) * 0.3
        if not self.expanded:
            # 小形象看向光标；靠近时开心
            c = self.body.center() + QtCore.QPointF(self._win_origin)
            rel = QtCore.QPointF(QtGui.QCursor.pos()) - c
            self._pet_look_moved = (
                abs(rel.x() - self._pet_look_prev.x()) + abs(rel.y() - self._pet_look_prev.y()) > 1.5
            )
            self._pet_look_prev = QtCore.QPointF(rel)
            self.compact.look = rel
            self.compact.near = abs(rel.x()) < self.body.width() / 2 + 40 and abs(rel.y()) < self.body.height() / 2 + 40
            # PetFace 的唯一推进入口：形象视图或桌宠形态下均实时推进 28 种弹簧表情与小剧场
            if (self.is_pet_form() or self.compact.view == "pet") and not self._strip_wanted():
                self.compact.pet.reduce_motion = bool(cfg.get("island.living.life.reduce_motion"))
                if self.is_pet_form() and (self._dropping or self._drop_band):
                    self.compact.pet.flash("devour", 0.35)
                scale = 1.18 if self.is_pet_form() else 1.0
                self.compact.pet.update(self.compact.look, self.compact.near, scale)
        if self.expanded:
            # 展开态：越过目标后不再回落到目标以下（保留过冲回弹，但不会比内容小）
            for sp, key in ((self.sw, "w"), (self.sh, "h")):
                if self._floor_t.get(key) != sp.target:
                    self._floor_t[key] = sp.target
                    self._floor_on[key] = sp.x >= sp.target
                if sp.x >= sp.target:
                    self._floor_on[key] = True
                elif self._floor_on.get(key):
                    sp.x, sp.v = sp.target, 0.0
        for d in self.drips:
            d["r"].step(dt)
        self.drips = [d for d in self.drips if not (d["r"].rest or d["r"].x < 0.3 and d["r"].v < 0)]

        if self.mode == "snap" and self.along.rest and self.gap.rest:
            self.mode = "anchored"
            self._place_nav()
            if self.pinned():
                QtCore.QTimer.singleShot(80, self.expand)
            R = self._avail()
            horiz = self.edge in ("top", "bottom")
            if self.pinned_position():        # 位置固定：始终归位到该边正中，不让吸附结果改写偏移
                self.edge = self.position_preset
                self.pos_frac = 0.5
                horiz = self.edge in ("top", "bottom")
            else:
                self.pos_frac = clamp(((self.along.x - R.left()) / R.width()) if horiz
                                      else ((self.along.x - R.top()) / R.height()), 0, 1)
            cfg.set("island.edge", self.edge, save=False)
            cfg.set("island.pos", round(self.pos_frac, 4), save=False)
            screens = QtGui.QGuiApplication.screens()
            cfg.set("island.screen_name", self.scr.name(), save=False)
            cfg.set("island.screen", screens.index(self.scr) if self.scr in screens else 0)
            self.neck_edge = self.edge
            self.neck_s.to(1)

        # 收起时：内容立即隐藏（不做透明度渐变，理由见展开处的注释）
        if not self.expanded and self.content.isVisible() and self.content_a.x < 0.05:
            self.content.hide()
            self._set_content_opacity(0)

        if self._ghost_active():
            self._page_ghost._tick()
        self._update_geometry()
        if not self.expanded:
            # 按压形变参数：原来在 _paint_rest 里现算现写（绘制路径不该改状态），
            # 挪到 tick 算好写进 compact，paint 只读（规范 §4.1）。
            pk = clamp(self.poke.x, -0.5, 1.2) if self.mode == "anchored" else 0.0
            _horiz = self.edge in ("top", "bottom")
            bb = self.body
            _cu = bb.center().x() if _horiz else bb.center().y()
            _half = max(1.0, (bb.width() if _horiz else bb.height()) / 2)
            _pp = self._poke_sm - QtCore.QPointF(self._win_origin)
            _rel = clamp(((_pp.x() if _horiz else _pp.y()) - _cu) / _half, -1.0, 1.0) if pk > 0.005 else 0.0
            self.compact.press = (max(0.0, pk), _rel)
            self.compact.squash = ((1 + 0.05 * pk, 1 - 0.16 * pk) if _horiz
                                   else (1 - 0.16 * pk, 1 + 0.05 * pk))
            side_w = abs(_rel)
            self.compact.pet.spread = self.compact.press[0] * (1 - side_w) * 9.0
            self.compact.pet.tilt = self.compact.press[0] * (1 - side_w) * 14.0
        if not self._needs_frames() and self.mode == "anchored":
            self.timer.stop()
            self._set_interval(16)
        elif self._ambient_only():
            # 纯常态：tick 也降到 100ms（重绘由 _frame_due 同步节流）；动画一动，busy/弹簧
            # 判定立刻把档位拉回 16/33ms
            self._set_interval(AMBIENT_MS)
        elif self.mode == "anchored" and self.sw.rest and self.sh.rest and not self.expanded:
            # 只有常态动画：表情 / 音乐律动 / 提醒时 60fps，空闲（只有圆角呼吸）时 30fps
            busy = self._pet_active_60fps() if self.is_pet_form() else self.compact.busy()
            self._set_interval(16 if busy else 33)
        else:
            self._set_interval(16)

    # ================================================================ 形状计算
    def _nearest_edge(self, body: QtCore.QRectF) -> tuple[str, float]:
        R = self._avail()
        gaps = {
            "top": body.top() - R.top(),
            "bottom": R.bottom() + 1 - body.bottom(),
            "left": body.left() - R.left(),
            "right": R.right() + 1 - body.right(),
        }
        e = min(gaps, key=gaps.get)
        return e, gaps[e]

    @staticmethod
    def _gap_to(edge: str, body: QtCore.QRectF, line: float) -> float:
        return {"top": body.top() - line, "bottom": line - body.bottom(),
                "left": body.left() - line, "right": line - body.right()}[edge]

    def _update_geometry(self, force: bool = False):
        if self.is_pet_form() and self._pet is not None:
            self._update_geometry_pet(force)
            return
        strip = self.mode == "anchored" and not self.expanded and self._strip_wanted()
        w = max(STRIP_DEPTH if strip else 40.0, self.sw.x)
        h = max(STRIP_DEPTH if strip else 24.0, self.sh.x)
        # 吸入：本体朝中心收，像被吸进喉咙（配合 ui/living.py 的 absorb 弹簧）
        suck = 0.0
        if self.living is not None and not self.expanded:
            suck = clamp(self.living.absorb_progress(), 0.0, 1.0)
            if suck > 0.001 and not strip:
                w *= 1.0 - 0.14 * suck
                h *= 1.0 - 0.30 * suck
        vx = vy = 0.0
        squash = 0.0
        if self.mode == "anchored":
            pk = clamp(self.poke.x, -0.5, 1.2)
            if abs(pk) > 0.002 and not self.expanded and not strip:
                # 可穿透时被鼠标"按住"：整颗水滴朝屏幕边压扁、略微变宽，松开后带回弹
                if self.edge in ("top", "bottom"):
                    h, w = h * (1 - 0.16 * pk), w * (1 + 0.05 * pk)
                else:
                    w, h = w * (1 - 0.16 * pk), h * (1 + 0.05 * pk)
            a = self._anchor_along(w, h)
            c = self._center_on_edge(self.edge, a, 0, w, h)
            if strip and self.edge == "bottom":
                c.setY(c.y() - 1)
            elif strip and self.edge == "right":
                c.setX(c.x() - 1)
            self.neck_edge = self.edge
        elif self.mode == "snap":
            g = self.gap.x
            if g < 0:                       # 冲过边缘 -> 挤压
                squash = -g
                g = 0.0
            horiz = self.edge in ("top", "bottom")
            if horiz:
                h2 = max(h * 0.62, h - squash)
                w = w + squash * 1.1
                h = h2
            else:
                w2 = max(w * 0.62, w - squash)
                h = h + squash * 1.1
                w = w2
            c = self._center_on_edge(self.edge, self.along.x, g, w, h)
            va, vg = self.along.v, self.gap.v
            vx, vy = {"top": (va, vg), "bottom": (va, -vg), "left": (vg, va), "right": (-vg, va)}[self.edge]
            if self.neck_edge is None and g < JOIN:
                self.neck_edge = self.edge
                self.neck_s.snap(0)
                self.neck_s.to(1, 520, 1.0)
        else:  # drag
            c = QtCore.QPointF(self.fx.x, self.fy.x)
            vx, vy = self.fx.v, self.fy.v
        body = QtCore.QRectF(c.x() - w / 2, c.y() - h / 2, w, h)

        if self.mode == "drag":
            if self.neck_edge:
                gn = self._gap_to(self.neck_edge, body, self._line(self.neck_edge))
                if gn > BREAK:
                    self._break_neck()
            if not self.neck_edge:
                e, g = self._nearest_edge(body)
                if g < JOIN:
                    self.neck_edge = e
                    self.neck_s.snap(0)
                    self.neck_s.to(1, 520, 1.0)

        # ---- 窗口位置：让本体大致居中，并夹在屏幕内（避免跨屏缩放） ----
        sg = self.scr.geometry()
        if self.mode == "anchored":
            # 吸附时窗口贴住吸附边、位置固定：展开 / 收起 / 切页都不移动窗口
            # （移动分层窗口与重绘不是原子操作，会出现内容错位、没有玻璃底的帧）
            R = self._avail()
            line = self._line(self.edge)
            if self.edge in ("top", "bottom"):
                a = R.left() + self.pos_frac * R.width()
                cx_, cy_ = a, (line - 4 + WIN_H / 2) if self.edge == "top" else (line + 4 - WIN_H / 2)
            else:
                a = R.top() + self.pos_frac * R.height()
                cx_, cy_ = ((line - 4 + WIN_W / 2) if self.edge == "left" else (line + 4 - WIN_W / 2)), a
            wx = int(clamp(round(cx_ - WIN_W / 2), sg.left(), sg.right() + 1 - WIN_W))
            wy = int(clamp(round(cy_ - WIN_H / 2), sg.top(), sg.bottom() + 1 - WIN_H))
        else:
            wx = int(clamp(round(c.x() - WIN_W / 2), sg.left(), sg.right() + 1 - WIN_W))
            wy = int(clamp(round(c.y() - WIN_H / 2), sg.top(), sg.bottom() + 1 - WIN_H))
        origin = QtCore.QPoint(wx, wy)
        if origin != self._win_origin or force:
            self._win_origin = origin
            self.move(origin)
        off = QtCore.QPointF(-wx, -wy)
        lbody = body.translated(off)

        # ---- 半径 ----
        base_r = min(h / 2, w / 2, 30.0)
        if self.expanded or h > 60:
            base_r = min(30.0, h / 2, w / 2)
        t_now = time.perf_counter() - self._t0
        fillet = FILLET
        if self.mode == "anchored" and not self.expanded:
            fillet *= 1.0 + 0.07 * math.sin(t_now * 1.7)            # 常态：圆角轻微"呼吸"
        fillet += min(12.0, (abs(self.sw.v) + abs(self.sh.v)) * 0.012)   # 形变越快，液面拉得越开

        path = QtGui.QPainterPath()
        neck = None
        gap_n = 0.0
        if self.neck_edge and not strip:
            ne = self.neck_edge
            line = self._line(ne)
            gap_n = max(0.0, self._gap_to(ne, body, line))
            t = clamp(gap_n / BREAK, 0, 1)
            corner_r = base_r * smooth(t * 1.8)
            corner_r = lerp(base_r, corner_r, self.neck_s.x)
            radii = tuple(corner_r if flag else base_r for flag in edge_corners(ne))
            horiz = ne in ("top", "bottom")
            along_c = body.center().x() if horiz else body.center().y()
            length = w if horiz else h
            lline = line + (-wy if horiz else -wx)
            neck = neck_path(ne, lline, along_c + (-wx if horiz else -wy), length, gap_n, t,
                             self.neck_s.x, fillet, corner_r)
        else:
            radii = (base_r,) * 4

        speed = math.hypot(vx, vy)
        # 形变波（媒体 / 活岛呼吸 / 按压）要按 4px 采样成几百个点的多边形。粗画笔描边
        # 的代价跟着顶点数走：展开 / 收起动画期间形状还在动，这点波纹本来也看不出来，
        # 却把三层阴影描边拖到 40ms 一帧（实测收起前几帧 stroke 45ms、元素 900 个，
        # 静止时只有 91 个元素 / 3ms）。形变过程中一律退回圆角矩形路径，动画结束再还原。
        shaping = self._shaping()
        playing_wave = (self.mode == "anchored" and not strip and not self.expanded
                        and not shaping and self.compact.mode() == "media"
                        and self.compact.playing())
        poking = self.mode == "anchored" and not strip and not shaping and abs(self.poke.x) > 0.01
        living_wave = None
        if (self.living is not None and self.mode == "anchored" and not strip
                and not self.expanded and not poking and not shaping):
            living_wave = self.living.wave(min(w, h) / 2 + 12)
        if speed > 30 or playing_wave or poking or living_wave is not None:
            pts = body_points(lbody, radii, 4.0)
            wave = None
            poke_params = None
            if poking:
                # 按压：沿"远离屏幕边"的方向整体位移（不是沿中心放射方向），外侧半边（含两端圆角）都参与
                ppt = self._poke_sm - QtCore.QPointF(wx, wy)
                amp = clamp(self.poke.x, -0.6, 1.2) * 8.0
                farv = {"top": (0, 1), "bottom": (0, -1), "left": (1, 0), "right": (-1, 0)}[self.edge]
                horiz = farv[0] == 0
                c_u = lbody.center().x() if horiz else lbody.center().y()
                half = max(20.0, (lbody.width() if horiz else lbody.height()) / 2)
                depth = lbody.height() if horiz else lbody.width()
                u0 = clamp((ppt.x() if horiz else ppt.y()), c_u - half, c_u + half)
                sig = half * 0.5
                near_line = {"top": lbody.top(), "bottom": lbody.bottom(), "left": lbody.left(), "right": lbody.right()}[self.edge]
                poke_params = (amp, farv, horiz, u0, sig, near_line, depth)
            else:
                poke_params = None
            if living_wave is not None:
                prev = wave

                def wave(px, py, nx, ny, prev=prev, liv=living_wave):
                    extra = prev(px, py, nx, ny) if prev else 0.0
                    return extra + liv(px, py, nx, ny)
            if playing_wave:
                pk = clamp(self.peak_fn() * 1.5, 0, 1)
                far = {"top": (0, 1), "bottom": (0, -1), "left": (1, 0), "right": (-1, 0)}[self.edge]
                tt = t_now

                prev = wave

                def wave(px, py, nx, ny, pk=pk, far=far, tt=tt, prev=prev):
                    extra = prev(px, py, nx, ny) if prev else 0.0
                    wgt = max(0.0, nx * far[0] + ny * far[1])
                    if wgt < 0.3:
                        return extra
                    u = px if far[0] == 0 else py
                    return extra + pk * 2.4 * wgt * wgt * math.sin(u * 0.09 - tt * 7.0)

            pts = deform(pts, lbody.center().x(), lbody.center().y(), vx, vy,
                         min(w, h) / 2 + 12, wave)
            if poke_params is not None:
                amp, farv, horiz, u0, sig, near_line, depth = poke_params
                out = []
                for px, py in pts:
                    v = abs((py if horiz else px) - near_line)          # 离屏幕边的距离
                    wgt = clamp((v - depth * 0.3) / (depth * 0.7), 0.0, 1.0)
                    if wgt > 0:
                        d = ((px if horiz else py) - u0) / sig
                        g = math.exp(-0.5 * d * d)
                        disp = amp * wgt * wgt * (-g + 0.35 * (1.0 - g))   # 光标处凹进，其余略鼓（体积守恒）
                        px += farv[0] * disp
                        py += farv[1] * disp
                    out.append((px, py))
                pts = out
            body_p = poly_path(pts)
        else:
            body_p = body_path(lbody, radii)
        path = body_p
        if neck is not None and not neck.isEmpty():
            path = path.united(neck)
        for d in self.drips:
            e = d["edge"]
            horiz = e in ("top", "bottom")
            lline = d["line"] + (-wy if horiz else -wx)
            dp = drip_path(e, lline, d["c"] + (-wx if horiz else -wy), max(0.0, d["r"].x))
            if not dp.isEmpty():
                path = path.united(dp)
        path.setFillRule(Qt.FillRule.WindingFill)

        old = self.path.boundingRect().toAlignedRect()
        self.path = path
        self.body = lbody
        new = path.boundingRect().toAlignedRect()
        dirty = old.united(new).adjusted(-16, -16, 16, 16)

        # ---- 内容区 ----
        if self.content.isVisible() and self.expanded:   # 收起淡出时保持原尺寸，不再挤压内容
            tw, th = self.target_size()
            cr = self._content_rect(tw, th, lbody)
            if cr != self.content.geometry():
                self.content.setGeometry(cr)
            # 切页高度弹簧期间不再每帧 setMask/clearMask（Windows 分层窗上 setMask 会触发
            # 无玻璃底的子控件单独重绘，导致明显闪屏）；过渡帧由 _PageGhost 自行按 body 裁剪。
            if self._mask_rect is not None:
                self._mask_rect = None
                self.content.clearMask()

        # ---- 毛玻璃采样（后台线程）：覆盖当前形状 + 目标形状，一次截图够整段展开动画用 ----
        self._request_backdrop()
        if self._frame_due():                 # 脏标记跳帧：相同帧不再请求重绘
            self.update(dirty)

    def _content_rect(self, tw, th, lbody: QtCore.QRectF | None = None) -> QtCore.QRect:
        """内容区：贴着吸附边、沿边居中（窗口坐标）。"""
        if lbody is None:
            if self.is_pet_form():
                c = QtCore.QPointF(self.fx.target, self.fy.target) - QtCore.QPointF(self._win_origin)
            else:
                c = self._center_on_edge(self.edge, self._anchor_along(tw, th), 0, tw, th) - QtCore.QPointF(self._win_origin)
            return QtCore.QRect(round(c.x() - tw / 2), round(c.y() - th / 2), round(tw), round(th))
        cr = QtCore.QRect(round(lbody.center().x() - tw / 2), round(lbody.top()), round(tw), round(th))
        if (not self.is_pet_form()) and self.edge == "bottom" and self.mode == "anchored":
            cr.moveBottom(round(lbody.bottom()))
        return cr

    def _update_geometry_pet(self, force: bool = False):
        """桌宠形态几何计算：采用静态舞台死区避免分层窗口每帧 SetWindowPos 撕裂抖动。"""
        avatar = self._pet
        if avatar is None:
            return
        morph_t = self._pet_morph_t()
        w = max(40.0, self.sw.x)
        h = max(36.0, self.sh.x)
        sx, sy = avatar.squash_factors()
        sx = lerp(sx, 1.0, morph_t)
        sy = lerp(sy, 1.0, morph_t)
        base_h = h
        w *= sx
        h *= sy

        if (self.mode == "drag" or self.expanded or self._pet_collapsing
                or self._pet_dock_side is not None or self._pet_returning_from_dock
                or not (self.fx.rest and self.fy.rest)):
            c = QtCore.QPointF(self.fx.x, self.fy.x)
        else:
            c = QtCore.QPointF(avatar.position())
        if (avatar.uses_gravity and morph_t < 0.35 and not self.expanded
                and self.mode != "drag" and self._pet_dock_side is None):
            c = QtCore.QPointF(c.x(), c.y() + (base_h - h) / 2.0)

        self.neck_edge = None
        body = QtCore.QRectF(c.x() - w / 2.0, c.y() - h / 2.0, w, h)
        sg = self.scr.geometry()

        if self.mode == "drag":
            # 鼠标主动拖拽跨越屏幕：让窗口中心平滑跟随，远离屏幕边缘时 lbody 恒定居中不闪烁
            wx = int(clamp(round(c.x() - WIN_W / 2.0), sg.left(), sg.right() + 1 - WIN_W))
            wy = int(clamp(round(c.y() - WIN_H / 2.0), sg.top(), sg.bottom() + 1 - WIN_H))
            origin = QtCore.QPoint(wx, wy)
        elif self._pet_dock_side is not None and not self.expanded:
            # 全屏贴边躲猫猫：把 900×720 舞台紧贴屏幕该侧边缘，超出屏幕的 85% 自动干净裁切
            wx = sg.left() if self._pet_dock_side == "left" else (sg.right() + 1 - WIN_W)
            wy = int(clamp(round(self._pet_dock_y - WIN_H / 2.0), sg.top(), sg.bottom() + 1 - WIN_H))
            origin = QtCore.QPoint(wx, wy)
        else:
            # 非拖拽态（待机/悬停/小跳/展开/收起）：只要当前 900×720 舞台装得下所需绘制区，
            # 绝不调用 self.move()，彻底根除 Win32 SetWindowPos 与 UpdateLayeredWindow 不同步抖动
            cur_stage = QtCore.QRect(self._win_origin, QtCore.QSize(WIN_W, WIN_H))
            if self.expanded or self._pet_collapsing or not (self.sw.rest and self.sh.rest):
                tw, th = self.target_size()
                tbox = QtCore.QRectF(self.fx.target - tw / 2.0, self.fy.target - th / 2.0, tw, th)
                need_box = body.united(tbox).adjusted(-24.0, -24.0, 24.0, 24.0).toAlignedRect().intersected(sg)
            else:
                need_box = body.adjusted(-58.0, -68.0, 58.0, 28.0).toAlignedRect().intersected(sg)
            if force or not cur_stage.contains(need_box):
                anchor = self._pet_anchor_before_expand or avatar.position()
                origin = self._pet_pick_stage_origin(anchor)
                # 极端大跨度弹跳途中若仍超出联合舞台，直接以当前 need_box 为中心兜底包住
                test_stage = QtCore.QRect(origin, QtCore.QSize(WIN_W, WIN_H))
                if not test_stage.contains(need_box):
                    wx = int(clamp(round(need_box.center().x() - WIN_W / 2.0), sg.left(), sg.right() + 1 - WIN_W))
                    wy = int(clamp(round(need_box.center().y() - WIN_H / 2.0), sg.top(), sg.bottom() + 1 - WIN_H))
                    origin = QtCore.QPoint(wx, wy)
            else:
                origin = self._win_origin

        if origin != self._win_origin or force:
            self._win_origin = origin
            self.move(origin)
        lbody = body.translated(QtCore.QPointF(-origin.x(), -origin.y()))
        pet_state = self._build_pet_state() if morph_t < 0.55 else None
        custom_path = avatar.build_path(lbody, morph_t, pet_state)
        path = custom_path if custom_path is not None else body_path(lbody, avatar.body_radii(w, h, morph_t))
        path.setFillRule(Qt.FillRule.WindingFill)

        old = self.path.boundingRect().toAlignedRect()
        self.path = path
        self.body = lbody
        new = path.boundingRect().toAlignedRect()
        dirty = old.united(new).adjusted(-56, -72, 56, 32)

        if self.content.isVisible() and self.expanded:
            tw, th = self.target_size()
            cr = self._content_rect(tw, th, lbody)
            if cr != self.content.geometry():
                self.content.setGeometry(cr)
            if self._mask_rect is not None:
                self._mask_rect = None
                self.content.clearMask()

        self._request_backdrop()
        if self._frame_due():
            self.update(dirty)

    def _place_nav(self):
        """吸附在屏幕底边时，导航栏放到面板最下方（靠近吸附边），其余位置放在最上方。"""
        bottom = (not self.is_pet_form()) and self.edge == "bottom"
        if bottom == self._nav_bottom:
            return
        self._nav_bottom = bottom
        lay = self._content_lay
        lay.removeWidget(self.nav)
        lay.removeWidget(self.stack)
        if bottom:
            lay.setContentsMargins(PAD, PAD, PAD, PAD - 2)
            lay.addWidget(self.stack, 1)
            lay.addWidget(self.nav)
        else:
            lay.setContentsMargins(PAD, PAD - 2, PAD, PAD)
            lay.addWidget(self.nav)
            lay.addWidget(self.stack, 1)

    def _request_backdrop(self):
        if self.is_pet_form() and self._pet is not None:
            dragging = self.mode == "drag"
            if dragging:
                g = self.path.boundingRect().toAlignedRect().translated(self._win_origin)
                pad, q = 140, 96
            else:
                # 预截取整个「桌宠活动带 ∪ 展开面板」联合区并按 64px 量化：
                # 小跳、悬停与双击展开全程命中同一块毛玻璃缓存，零 GDI 唤醒、零 SetWindowDisplayAffinity 阻塞
                anchor = self._pet_anchor_before_expand or self._pet.position()
                g = self._pet_stage_box(anchor).united(
                    self.path.boundingRect().toAlignedRect().translated(self._win_origin)
                )
                pad, q = 32, 64
            g = g.adjusted(-pad, -pad, pad, pad)
            x0, y0 = (g.left() // q) * q, (g.top() // q) * q
            x1, y1 = -((-(g.right() + 1)) // q) * q, -((-(g.bottom() + 1)) // q) * q
            g = QtCore.QRect(x0, y0, x1 - x0, y1 - y0)
            if dragging:
                interval = (1 / 12) if self.capture_visible() else (1 / 36)
            else:
                fps = max(2.0, float(cfg.get("island.blur_fps", 12)))
                interval = 1 / (fps if self.expanded else min(fps, 3.0))
                if self.capture_visible():
                    interval = 1 / (1.5 if self.expanded else 1.0)
            need = self.path.boundingRect().toAlignedRect().translated(self._win_origin).intersected(self.scr.geometry())
            self.backdrop.request(self.scr, g, interval, urgent=not self.backdrop.covers(need))
            return

        moving = self.mode != "anchored" or not (self.sw.rest and self.sh.rest)
        if self.mode == "anchored":
            tw, th = self.target_size()
            tc = self._center_on_edge(self.edge, self._anchor_along(tw, th), 0, tw, th)
            g = QtCore.QRectF(tc.x() - tw / 2, tc.y() - th / 2, tw, th).toAlignedRect()
            if not self.expanded:
                # 收起时也预先截取展开尺寸的背景：打开的第一帧就有正确的玻璃，不会闪
                ew, eh = self.expanded_size()
                ec = self._center_on_edge(self.edge, self._anchor_along(ew, eh), 0, ew, eh)
                g = g.united(QtCore.QRectF(ec.x() - ew / 2, ec.y() - eh / 2, ew, eh).toAlignedRect())
            if not (self.sw.rest and self.sh.rest):
                g = g.united(self.body.toAlignedRect().translated(self._win_origin))
            pad = 40                      # 覆盖两侧表面张力圆角
        else:
            g = self.path.boundingRect().toAlignedRect().translated(self._win_origin)
            pad = 90
        g = g.adjusted(-pad, -pad, pad, pad)
        q = 16                            # 对齐网格：区域不随轮廓的细微变化而抖动
        x0, y0 = (g.left() // q) * q, (g.top() // q) * q
        x1, y1 = -((-(g.right() + 1)) // q) * q, -((-(g.bottom() + 1)) // q) * q
        g = QtCore.QRect(x0, y0, x1 - x0, y1 - y0)
        if moving:
            interval = 1 / 40
        else:
            fps = max(2.0, float(cfg.get("island.blur_fps", 12)))
            interval = 1 / (fps if self.expanded else min(fps, 3.0))   # 收起静止时身后画面变化不敏感
            if self.capture_visible():
                # 参与截图时，每次取背景都要临时把自己排除约 17ms：静止时降低频率，
                # 让截图 / 录屏几乎总能拍到灵动岛（动画、拖动时仍高频刷新）
                interval = 1 / (1.5 if self.expanded else 1.0)
        need = self.path.boundingRect().toAlignedRect().translated(self._win_origin).intersected(self.scr.geometry())
        self.backdrop.request(self.scr, g, interval, urgent=not self.backdrop.covers(need))

    def _on_backdrop(self, changed: bool):
        theme.feed_luminance(self.backdrop.luminance)
        if not changed:
            return
        if self._bd_shown is not None and self._bd_shown[0] is not self.backdrop.state[0]:
            self._bd_prev = self._bd_shown            # 旧背景淡出、新背景淡入
            self._bd_fade_t0 = time.perf_counter()
            self._last_paint = 0.0                    # 新背景到达：不等心跳，下一 tick 立刻开画
        self._kick()

    # ================================================================ 绘制
    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        path = self.path
        if path.isEmpty():
            return
        # 感应带：在落点区上铺一层 alpha=1 的黑。分层窗口按 alpha 判命中，1 就够让这块
        # 透明区真正接到 OLE 拖放（实测 alpha=0 时事件直接落到下面的 Chrome）；视觉上
        # 分辨不出。只铺落点区那一圈、只在别的程序拖着东西时铺 —— 铺满整窗会把下面
        # 整个 900×720 的透明区都挡住，别人的落点全被岛吃掉。
        if self._drop_band:
            band = self._drop_box()
            if not band.isEmpty():
                p.fillRect(band, QtGui.QColor(0, 0, 0, DROP_BAND_A))
        if self.living is not None:
            p.setOpacity(clamp(self.living.alpha_mul(), 0.0, 1.0))
        if self._strip_wanted() and not self.expanded and self.mode == "anchored" and min(
                self.body.width(), self.body.height()) <= STRIP_DEPTH:
            if self._unread_glow_active() and self._unread_col is not None:
                t = time.perf_counter() - self._t0
                s = 0.5 + 0.5 * math.sin(t * 2.4)
                col = QtGui.QColor(self._unread_col)
                col.setAlphaF(clamp(0.68 + 0.32 * s, 0.0, 1.0))
                p.fillPath(path, col)
            else:
                p.fillPath(path, theme.accent)
            self._bd_prev = None
            return
        # 1) 柔和阴影（几层半透明描边，廉价近似）
        sp = path.translated(0, 1.5)
        for wdt, a in ((14, 5), (8, 9), (4, 14)):
            p.strokePath(sp, QtGui.QPen(QtGui.QColor(0, 0, 0, a), wdt))
        if self.is_pet_form() and self._pet is not None:
            p.setOpacity(p.opacity() * clamp(self._pet_dock_alpha.x, 0.0, 1.0))
            morph_t = self._pet_morph_t()
            pet_state = self._build_pet_state()
            bb = self.body
            self._pet.paint_underlay(p, bb, morph_t, pet_state, path)
            self._paint_glass(p, path)
            if self.expanded and self._ghost_active():
                p.save()
                p.setClipPath(path)
                ox = round(bb.center().x() - EXP_W / 2) + PAD
                oy = round(bb.top()) + (PAD if self._nav_bottom else (PAD - 2 + NAV_H + 8))
                sw = max(1.0, float(self.stack.width() or (EXP_W - PAD * 2)))
                sh = max(1.0, float(bb.height() - (PAD * 2 - 2 + NAV_H + 8)))
                self._page_ghost.paint(p, float(ox), float(oy), sw, sh)
                p.restore()
            if (not self.expanded) and self.compact.result_active():
                p.save()
                p.setClipPath(path)
                self.compact.paint(p, bb, 1.0, 0.0)
                p.restore()
            self._pet.paint_overlay(p, bb, morph_t, pet_state, path)
            p.end()
            return
        self._paint_glass(p, path)
        bb = self.body
        # 4) 轮廓：外侧极淡暗线 + 内侧高光边（新消息到达时叠一层来源色脉冲亮边）
        p.strokePath(path, QtGui.QPen(theme.outline(), 1.6))
        rg = QtGui.QLinearGradient(0, bb.top(), 0, bb.bottom())
        rg.setColorAt(0, theme.rim_top())
        rg.setColorAt(1, theme.rim_bottom())
        p.strokePath(path, QtGui.QPen(QtGui.QBrush(rg), 1.0))
        pulse = self._msg_pulse_strength()
        if pulse > 0.01 and self._msg_pulse_col is not None and not self.expanded:
            pc = QtGui.QColor(self._msg_pulse_col)
            pc.setAlpha(round((215 if theme.dark else 190) * pulse))
            p.strokePath(path, QtGui.QPen(pc, 2.0))
        self._paint_rest(p, path, bb)

    def _paint_glass(self, p: QtGui.QPainter, path: QtGui.QPainterPath):
        """毛玻璃底 + 色调 + 光泽（灵动岛本体）。"""
        base_opacity = p.opacity()
        # 2) 毛玻璃底（新截图与上一张交叉淡入，避免跳变）
        state = self.backdrop.state
        br = self.backdrop.brush_for(state, self._win_origin)
        fade = (time.perf_counter() - self._bd_fade_t0) / 0.25 if self._bd_prev is not None else 1.0
        if fade < 1.0:
            prev = self.backdrop.brush_for(self._bd_prev, self._win_origin)
            if prev is not None:
                p.fillPath(path, prev)
            if br is not None:
                p.setOpacity(base_opacity * max(0.0, fade))
                p.fillPath(path, br)
                p.setOpacity(base_opacity)
        else:
            self._bd_prev = None
            if br is not None:
                p.fillPath(path, br)
            else:
                p.fillPath(path, QtGui.QColor(128, 128, 128, 200))
        self._bd_shown = state
        # 3) 色调 + 纵向光泽
        p.fillPath(path, theme.tint_brush(self.body))
        if self.living is not None:
            # 媒体主色：只染毛玻璃这一层，文字（compact / 页面内容）后画，不受影响
            layer = self.living.tint_layer()
            if layer is not None:
                p.fillPath(path, layer)
        if self.expanded and self._page_key == "weather":
            wpg = self.page_by_key.get("weather")
            if wpg is not None and hasattr(wpg, "weather_scene"):
                from .pages.info import paint_weather_atmosphere
                wt = 0.0 if cfg.get("island.living.life.reduce_motion") else (time.perf_counter() - self._t0)
                paint_weather_atmosphere(p, path, self.body, wpg.weather_scene(), wt)
        if not self.expanded:
            pulse = self._msg_pulse_strength()
            msg_col = self._msg_pulse_col if pulse > 0.01 else self.compact.activity_color()
            if msg_col is not None:
                wash = 0.24 * pulse if pulse > 0.01 else 0.11
                wc = QtGui.QColor(msg_col)
                wc.setAlphaF(clamp(wash, 0.0, 0.30))
                p.fillPath(path, wc)
        bb = self.body
        g = QtGui.QLinearGradient(0, bb.top(), 0, bb.bottom())
        g.setColorAt(0, QtGui.QColor(255, 255, 255, 26 if not theme.dark else 14))
        g.setColorAt(0.5, QtGui.QColor(255, 255, 255, 0))
        g.setColorAt(1, QtGui.QColor(255, 255, 255, 10))
        p.fillPath(path, g)

    def _paint_rest(self, p: QtGui.QPainter, path: QtGui.QPainterPath, bb: QtCore.QRectF):
        # 5) 常态动画：底边渐变呼吸——远侧边缘一道柔和辉光，亮度以 ~5.2s 周期缓慢起伏。
        #    新消息到达时切为来源色双拍高亮脉冲；存在未读消息时切为来源色轻快呼吸，
        #    确保气泡退去后仍有清晰的视觉锚点。
        pulse = self._msg_pulse_strength()
        unread_glow = self._unread_glow_active() and self._unread_col is not None
        draw_glow = (not self.expanded) and (
            (pulse > 0.01 and self._msg_pulse_col is not None)
            or unread_glow
            or bool(cfg.get("island.glow", True))
        )
        if draw_glow:
            t = time.perf_counter() - self._t0
            if pulse > 0.01 and self._msg_pulse_col is not None:
                gc = self._msg_pulse_col
                glow = 0.55 + 0.85 * pulse
            elif unread_glow and self._unread_col is not None:
                gc = self._unread_col
                s = 0.5 + 0.5 * math.sin(t * 2.2)
                glow = clamp(0.60 + 0.65 * (s ** 1.2), 0.0, 1.25)
            else:
                s = 0.5 + 0.5 * math.sin(t * 1.2)
                glow = clamp(0.45 + 0.55 * (s ** 1.35) + 0.04 * math.sin(t * 2.7 + 0.9), 0.0, 1.0)
                gc = theme.glow()
            base = (gc.red(), gc.green(), gc.blue())
            a0 = clamp((70 if theme.dark else 58) * glow, 0.0, 165.0)
            p.save()
            p.setClipPath(path)               # 光带只落在胶囊内部
            if theme.dark:
                p.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Plus)
            if self.edge in ("top", "bottom"):
                y_far = bb.bottom() if self.edge != "bottom" else bb.top()
                sign = -1.0 if self.edge != "bottom" else 1.0
                band = max(14.0, bb.height() * 0.45)

                def band_fill(color, alpha, depth):
                    y1 = y_far + sign * band * depth
                    g = QtGui.QLinearGradient(0.0, y_far, 0.0, y1)
                    g.setColorAt(0.0, QtGui.QColor(*color, round(alpha)))
                    g.setColorAt(1.0, QtGui.QColor(*color, 0))
                    rect = QtCore.QRectF(bb.left(), min(y_far, y1), bb.width(), abs(y1 - y_far))
                    p.fillRect(rect, QtGui.QBrush(g))
            else:
                x_far = bb.right() if self.edge == "left" else bb.left()
                sign = -1.0 if self.edge == "left" else 1.0
                band = max(14.0, bb.width() * 0.45)

                def band_fill(color, alpha, depth):
                    x1 = x_far + sign * band * depth
                    g = QtGui.QLinearGradient(x_far, 0.0, x1, 0.0)
                    g.setColorAt(0.0, QtGui.QColor(*color, round(alpha)))
                    g.setColorAt(1.0, QtGui.QColor(*color, 0))
                    rect = QtCore.QRectF(min(x_far, x1), bb.top(), abs(x1 - x_far), bb.height())
                    p.fillRect(rect, QtGui.QBrush(g))

            def toward_white(k: float) -> tuple:
                return tuple(round(v + (255 - v) * k) for v in base)

            band_fill(base, a0 * 0.42, 1.00)           # halo：外围弥散
            band_fill(toward_white(0.30), a0 * 0.62, 0.38)   # core：核心光
            band_fill(toward_white(0.55), a0 * 0.72, 0.10)   # rim：贴边亮线
            p.restore()
        if self.expanded and self._ghost_active():
            # 切页过渡帧与毛玻璃同一帧原子合成，直接按液态路径裁剪，零子控件切换闪屏
            p.save()
            p.setClipPath(path)
            ox = round(bb.center().x() - EXP_W / 2) + PAD
            oy = round(bb.top()) + (PAD if self._nav_bottom else (PAD - 2 + NAV_H + 8))
            sw = max(1.0, float(self.stack.width() or (EXP_W - PAD * 2)))
            sh = max(1.0, float(bb.height() - (PAD * 2 - 2 + NAV_H + 8)))
            self._page_ghost.paint(p, float(ox), float(oy), sw, sh)
            p.restore()
        # 6) 收起状态内容（按压形变参数由 _tick 算好写进 compact，这里只读）
        if self.compact_a.x > 0.01 and (not self._strip_wanted() or self.mode == "drag"):
            p.save()
            p.setClipPath(path)               # 内容（含表情）不超出灵动岛
            ca = self.compact_a.x
            if self.living is not None and not self.expanded:
                # 吸入时内容缩小淡出（280ms 那条动画的「内容」半边）
                suck = clamp(self.living.absorb_progress(), 0.0, 1.0)
                if suck > 0.001:
                    ca *= 1.0 - suck
                    k = 1.0 - 0.22 * suck
                    p.translate(bb.center())
                    p.scale(k, k)
                    p.translate(-bb.center())
            self.compact.paint(p, bb, ca, self.peak_fn() if self.compact.mode() == "media" else 0.0)
            p.restore()
        p.end()

    # ================================================================ 拖放（可吞噬）
    # 两条完全不同的通路，别混：
    # - 岛内拖动（剪贴板行 → 岛）：普通鼠标事件 + ui/dragghost.py 的幽灵，落点走 accepts_drop；
    # - 外部拖放（网页 / 资源管理器 → 岛）：Windows 的 OLE，靠下面的 dragEnter/Move/Drop 三个
    #   事件。窗口必须 setAcceptDrops(True) 才会注册 IDropTarget，否则系统直接给禁止光标。
    #
    # 落点坐标的换算：Qt 会把拖放事件交给「光标下第一个接受放置的窗口」，岛里的
    # 子控件（content / stack / 页面）都没开 acceptDrops，所以事件直接落到 Island，
    # position() 是岛自己的局部坐标 —— mapToGlobal 一次就是全局坐标。万一将来有子
    # 控件自己收下了拖放（局部坐标会是小一号的坐标系），这里靠「是否落在岛窗口
    # 矩形内」认出这种情况，退回 QCursor.pos()，不会判错。
    def _drop_gp(self, e) -> QtCore.QPoint:
        try:
            p = e.position().toPoint()
        except Exception:                    # noqa: BLE001
            return QtGui.QCursor.pos()
        if 0 <= p.x() < self.width() and 0 <= p.y() < self.height():
            return self.mapToGlobal(p)
        return QtGui.QCursor.pos()

    def dragEnterEvent(self, e):
        """第一关：**只要内容认得出来就收下**，不管光标在哪。

        这里有个 OLE 的坑：IDropTarget::DragEnter 返回 DROPEFFECT_NONE 之后，源就
        不再发 DragOver 了 —— 也就是「从窗口透明区（900×720 的大部分）进入」会直接
        把整次拖拽判死，光标一路红圈，移到胶囊上也不会恢复。所以 enter 一律接受，
        真正的落点判定交给 dragMoveEvent 每帧算。
        """
        plug = self._drop_payload(e.mimeData())
        if plug is None:
            self._drop_mime = None
            self._drop_plug = None
            self._dropping = False
            self._drop_zone = None
            note("拖入被拒：内容认不出来")
            e.ignore()
            return
        self._drop_mime = e.mimeData()
        self._drop_plug = plug
        # 落点区域在这里定死：拖进来之后岛可能换视图（切到小形象会变窄），
        # 每帧重算的话光标会在「里面 / 外面」之间反复跳，表情跟着闪。
        self._drop_zone = self._drop_zone_rect()
        gp = self._drop_gp(e)
        self._dropping = self._drop_inside(gp)
        z = self._drop_zone
        ho = None if self.absorb is None else self.absorb.enabled()
        note(f"拖入：{plug.get('kind')} 落点区={z} 光标={gp} 在区内={self._dropping} 活岛={ho}")
        self._drop_hover(self._dropping)
        e.setDropAction(Qt.DropAction.CopyAction)
        e.accept()

    def dragMoveEvent(self, e):
        inside = self._drop_inside(self._drop_gp(e))
        if inside and self._drop_plug is None:
            plug = self._drop_payload(e.mimeData())
            if plug is not None:
                self._drop_mime = e.mimeData()
                self._drop_plug = plug
                if self._drop_zone is None:
                    self._drop_zone = self._drop_zone_rect()
        self._dropping = inside and self._drop_plug is not None
        self._drop_hover(self._dropping)
        if self._dropping:
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._drop_mime = None
        self._drop_plug = None
        self._dropping = False
        self._drop_zone = None
        self._drop_hover(False)
        e.accept()

    def dropEvent(self, e):
        plug = self._drop_plug or self._drop_payload(e.mimeData())
        gp = self._drop_gp(e)
        inside = self._drop_inside(gp)
        self._drop_mime = None
        self._drop_plug = None
        self._dropping = False
        self._hover_since = None
        note(f"松手：payload={'无' if plug is None else plug.get('kind')} 光标={gp} "
             f"在区内={inside}")
        if plug is None or not inside:
            self._drop_zone = None
            self._drop_hover(False)
            e.ignore()
            return
        # 注意顺序：先吞再收表情。absorb() 自己会把「吞噬」表情续到 HOVER_LINGER_S，
        # 提前 clear_peek() 会让吞下去的那一帧表情突然跳回常态。
        # 也不能在 _drop_absorb 之前清 _drop_zone：它内部要再算一次 accepts_drop，
        # 清早了就会退回胶囊本体的 _inside()，落在感应带上的松手会被判成「不在区内」。
        ok = self._drop_absorb(plug, gp)
        self._drop_zone = None
        if ok:
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
        else:
            self._drop_hover(False)
            e.ignore()

    def _drop_box(self) -> QtCore.QRectF:
        """落点区（**岛局部坐标**）：胶囊本体外扩 DROP_SLACK，展开时连面板一起算。

        DROP_SLACK 是给「拖近」留的手感：贴着胶囊边松手也算吞，不用像素级对准；
        这一圈同时是「拖近了就出吞噬表情」的范围，也是 dragEnter 时铺感应带的位置。
        宽度兜到 190：时钟视图和形象视图宽度不一样，拖入瞬间切视图会缩窄，
        按切换前的宽度量完再缩，光标就刚好掉到边上。
        """
        b = QtCore.QRectF(self.body)
        if b.isEmpty():
            b = QtCore.QRectF(0, 0, WIN_W, WIN_H)
        if self.expanded and self.content.isVisible():
            b = b.united(QtCore.QRectF(self.content.geometry()))
        if b.width() < 190.0:
            c = b.center()
            b.setLeft(c.x() - 95.0)
            b.setRight(c.x() + 95.0)
        return b.adjusted(-DROP_SLACK, -DROP_SLACK, DROP_SLACK, DROP_SLACK)

    def _drop_zone_rect(self) -> QtCore.QRectF:
        """落点区（**全局坐标**）：拖入那一刻量一次就定死，内容见 _drop_box。

        不跟着几何动画走 —— 拖进来之后岛可能换视图（切到小形象会变窄），
        每帧重算的话光标会在「里面 / 在外面」之间反复跳，表情跟着闪。
        """
        return self._drop_box().translated(QtCore.QPointF(self._win_origin))

    def _drop_inside(self, gp: QtCore.QPoint) -> bool:
        """拖放过程中的落点判定：优先用 dragEnter 定下的固定区域，见 dragEnterEvent。"""
        if self.absorb is None or not self.absorb.enabled():
            return False
        if self.passthrough():
            return False        # 穿透态窗口收不到 OLE，判 true 只会让光标骗人
        if self._drop_zone is not None:
            return self._drop_zone.contains(QtCore.QPointF(gp))
        return self._inside(gp)

    def _drop_payload(self, mime) -> dict | None:
        """QMimeData → payload。解析失败一律当「吞不了」，不抛异常（拖放回调里抛会静默丢事件）。"""
        from .absorb import payload_from_mime

        try:
            return payload_from_mime(mime)
        except Exception as exc:             # noqa: BLE001
            warn(f"解析拖入内容失败：{exc}")
            return None

    def _drop_hover(self, on: bool):
        """拖到岛上 / 拖走：切「吞噬」表情 + 让岛看起来在准备吞。

        这里不走 _poll_hover —— OLE 拖放期间普通鼠标轮询收不到位置，
        `compact.near` 那套「靠近随机换表情」根本不会触发（这就是拖近了没表情的原因）。
        """
        if self.absorb is None:
            return
        if on:
            self.absorb.peek()
        else:
            self.absorb.clear_peek()
        # 拖拽期间岛不再因为「悬停」而展开，手指一松就吞
        self._hover_since = None

    def accepts_drop(self, gp: QtCore.QPoint) -> bool:
        """落点判定：鼠标在岛的本体上（含细边），且活岛开着可吞噬。

        发起拖动的瞬间岛会先收起（见 app.drag_begin），所以这里的「岛」是那颗
        胶囊，不是展开的整块面板 —— 否则从列表里拖一条出来，随便松手都算落点。
        外部拖放同理：判的是液态外形的实际路径，不是 900×720 的透明窗口矩形。
        正在外部拖放时（`_drop_zone` 已定）按那次量的区域判，否则按当前几何判。
        """
        return self._drop_inside(gp)

    def _drop_absorb(self, payload: dict, gp: QtCore.QPoint) -> bool:
        if not self.accepts_drop(gp):
            return False
        ok = bool(self.absorb.absorb(payload))
        if self.is_pet_form() and self._pet is not None:
            self._pet.on_absorb_result(ok)
            self._kick()
        return ok

    # ================================================================ 鼠标
    def _inside(self, gp: QtCore.QPoint) -> bool:
        lp = QtCore.QPointF(gp - self._win_origin)
        if self.is_pet_form() and not self.expanded and self._pet is not None:
            if self._pet_dock_side is not None and not self._pet_peeking:
                return self._inside_pet_dock_strip(gp)
            m = self._pet.hit_margin()
            return self.body.adjusted(-m, -m, m, m).contains(lp)
        if self._strip_wanted() and not self.expanded and self.mode == "anchored":
            return self.path.contains(lp + QtCore.QPointF(0.5, 0.5))
        if self.path.contains(lp):
            return True
        return self.body.adjusted(-4, -4, 4, 4).contains(lp)

    def _drop_band_wanted(self) -> bool:
        """别的程序正拖着东西、且已经靠近岛 → 在落点区铺一层感应带（见 paintEvent）。

        为什么不用 GetCapture()：它是**线程级** API，只返回调用线程（本岛）捕获的窗口，
        别人在拖时这里永远是 0；GetGUIThreadInfo 又只认前台线程，拖拽源不一定是前台。
        改用「左键按着 + 光标已经进到岛附近 + 这次按住之后光标真的动过」三个条件，
        实测在真·跨进程 OLE 拖放里稳定成立，且不会误伤普通点击（按下不动不铺）。
        """
        if self.absorb is None or not self.absorb.enabled():
            return False
        if self.passthrough() or self.mode != "anchored" or self._fs_hidden:
            return False
        if not (user32.GetAsyncKeyState(0x01) & 0x8000):
            self._drop_band_pt = None
            return False
        # 岛内拖动（拖岛、拖剪贴板条目）自己会画幽灵，别掺和
        if dragghost.busy() or self.mode == "drag":
            return False
        gp = QtGui.QCursor.pos()
        prev = self._drop_band_pt
        self._drop_band_pt = gp
        near = self._drop_box().translated(QtCore.QPointF(self._win_origin))
        near = near.adjusted(-DROP_BAND_REACH, -DROP_BAND_REACH,
                             DROP_BAND_REACH, DROP_BAND_REACH)
        inside = near.contains(QtCore.QPointF(gp))
        # 已经铺开就一直铺到松开左键或拖远：拖到目标后手会停住不动，这时收带子会让
        # OLE 丢掉目标窗口，松开那一刻等于什么都没落上去；但拖远了要收回来，否则这一圈
        # 会一直挡着别人的落点。
        if self._drop_band:
            return inside
        if prev is None or (gp - prev).manhattanLength() < 3:
            return False                    # 刚按下 / 按着没动：先当成点击，不铺
        return inside

    def _poll_hover(self):
        # 输入框的键盘焦点：切到别的窗口后立即释放，否则会一直保持展开
        if "focus" in self.locks and user32.GetForegroundWindow() != int(self.winId()):
            self._prev_fg = None
            self.release_focus()
        if self._fs_hidden and not self._drop_band:
            self._hover_since = self._out_since = None
            self._poll_last = None
            return
        gp_cur = QtGui.QCursor.pos()
        lbtn = bool(user32.GetAsyncKeyState(0x01) & 0x8000)
        # 静止早退：光标与左键均未变、无悬停/离开倒计时、无拖放感应带与按压回弹时跳过几何命中
        if (not lbtn and not self._drop_band and not self._dropping
                and self._hover_since is None and self._out_since is None
                and abs(self.poke.target) < 0.001
                and self.compact.play_hover <= 0.01 and not self.compact.res_hover
                and self.mode == "anchored" and not dragghost.busy()):
            snap = (gp_cur.x(), gp_cur.y(), self.expanded,
                    self._win_origin.x(), self._win_origin.y(),
                    round(self.body.width()), round(self.body.height()),
                    self._pet_dock_side, self._pet_peeking,
                    self.sw.rest and self.sh.rest and self.fx.rest and self.fy.rest)
            if snap == self._poll_last:
                return
            self._poll_last = snap
        else:
            self._poll_last = None
        # 拖放感应带：别的程序发起拖拽时，窗口是 alpha 分层的，透明区对 OLE 根本不存在，
        # 拖近胶囊也只会看到「禁止」光标。在落点区上铺一层 alpha=1 的底色就能让那一圈
        # 参与命中测试（肉眼看不出来），代价是只有拖拽期间才铺，平时依然是真透明。
        band = self._drop_band_wanted()
        if band != self._drop_band:
            self._drop_band = band
            self.update()
        # 正拖着剪贴板条目出岛：鼠标一定压在岛上，别让悬停展开把岛撑大（拖到一半岛变形很难受）
        if dragghost.busy():
            self._hover_since = self._out_since = None
            return
        # 外部拖放压在岛上：同样别展开（一展开，落点就从胶囊变成整块面板），
        # 表情由 _drop_hover() 负责，这里不插手。
        if self._dropping:
            self._hover_since = self._out_since = None
            return
        if self._fs_hidden or self.mode != "anchored":
            self._hover_since = self._out_since = None
            return
        if self.is_pet_form():
            # 2A：同步全屏贴边躲猫猫状态，并处理边缘蹭边探头
            self._sync_pet_dock()
            now = time.monotonic()
            lp = QtCore.QPointF(gp_cur) - QtCore.QPointF(self._win_origin)
            if self._pet_dock_side is not None and not self.expanded:
                if not self._pet_peeking:
                    if self._inside_pet_dock_strip(gp_cur):
                        self._pet_peeking = True
                        self._kick()
                else:
                    # 探头时留较宽的 26px 退出缓冲，防止光标在边缘抖动引起反复探出/缩回
                    keep_peek = (
                        self._inside_pet_dock_strip(gp_cur)
                        or self.body.adjusted(-26.0, -26.0, 26.0, 26.0).contains(lp)
                    )
                    if not keep_peek:
                        self._pet_peeking = False
                        self._hover_since = None
                        self._kick()

            # 鼠标靠近未躲藏的桌宠时即时唤醒 60fps 眼神追踪
            if not self.expanded and (self._pet_dock_side is None or self._pet_peeking):
                c = self.body.center()
                if abs(lp.x() - c.x()) < 160.0 and abs(lp.y() - c.y()) < 160.0:
                    if self.timer.interval() > 16:
                        self._set_interval(16)
                    self._kick()

            # 吞噬结果条工具键悬停高亮
            res = ""
            inside_raw = self._inside(gp_cur)
            if not self.expanded and inside_raw and not self.passthrough():
                res = self._on_result_button(lp)
            if res != self.compact.res_hover:
                self.compact.res_hover = res
                self._kick()
            if res and not self.expanded:
                self._hover_since = None
                return

            inside = inside_raw and not self.passthrough()
            # 1A：一步到位悬停展开 + 移开自动缩回桌宠（与原版胶囊肌肉记忆一致）
            if inside:
                self._out_since = None
                if not self.expanded and self.compact.result_active():
                    self._hover_since = None
                    return
                if not self.expanded and self.expand_mode() != "never":
                    if now < self._pet_hover_suppress_until:
                        self._hover_since = None
                        return
                    if self._hover_since is None:
                        self._hover_since = now
                    else:
                        # 桌宠形态悬停门槛至少 240ms，给伸手抓取拖拽留出自然反应窗口
                        delay_ms = max(240, int(cfg.get("island.hover_expand_ms", 120) or 120))
                        if (now - self._hover_since) * 1000 >= delay_ms and not lbtn:
                            self._hover_since = None
                            self.expand()
            else:
                self._hover_since = None
                if self.expanded:
                    shaping = not (self.sw.rest and self.sh.rest and self.fx.rest and self.fy.rest)
                    if self.locks or self.pinned() or shaping:
                        self._out_since = None
                        return
                    if self._out_since is None:
                        self._out_since = now
                    elif (now - self._out_since) * 1000 >= cfg.get("island.collapse_delay_ms", 320):
                        self._out_since = None
                        self.collapse()
            return
        inside = self._inside(gp_cur)
        now = time.monotonic()
        if not self.expanded and not self.edge_strip:
            # 收起时（任何展开方式）：鼠标靠近就把水滴"挤"一下，离开后带回弹地恢复
            # 只有鼠标进入灵动岛范围才挤压；越靠近中心挤压越强（边缘处几乎不变形）。
            # 靠近但没碰到时只有表情变化（由小形象自己处理），不挤压。
            gp = QtCore.QPointF(QtGui.QCursor.pos())
            lp = gp - QtCore.QPointF(self._win_origin)
            b = self.body
            if b.contains(lp):
                nx = (lp.x() - b.center().x()) / max(1.0, b.width() / 2)
                ny = (lp.y() - b.center().y()) / max(1.0, b.height() / 2)
                depth = 1.0 - min(1.0, math.hypot(nx, ny))           # 0 = 边缘，1 = 中心
                target = depth ** 1.4
                self._poke_pt = gp
                if abs(self.poke.target - target) > 0.01:
                    self.poke.to(target, 260, 0.75)
                    self._kick()
            elif self.poke.target != 0.0:
                self.poke.to(0.0, 300, 0.22)          # 欠阻尼：弹回时会外鼓几下
                self._kick()
        on_btn = inside and self._on_play_button(QtCore.QPointF(QtGui.QCursor.pos()) - QtCore.QPointF(self._win_origin))
        hv = 1.0 if on_btn and not self.passthrough() else 0.0
        if abs(self.compact.play_hover - hv) > 0.01:
            self.compact.play_hover += (hv - self.compact.play_hover) * 0.5
            self._kick()
        # 结果条上的工具键：悬停高亮（同一次轮询里顺手做，不另开定时器）
        res = ""
        if inside and not self.passthrough():
            res = self._on_result_button(QtCore.QPointF(QtGui.QCursor.pos()) - QtCore.QPointF(self._win_origin))
        if res != self.compact.res_hover:
            self.compact.res_hover = res
            self._kick()
        if (on_btn or res) and not self.expanded:
            self._hover_since = None              # 在播放键 / 工具键上停留不展开
            return
        if inside and self.passthrough():
            inside = False                        # 可穿透：鼠标视为不在灵动岛上（只响应右键）
            self._hover_since = None
            if not self.expanded:
                return
        if inside:
            self._out_since = None
            if not self.expanded and self.compact.result_active():
                # 刚吞完东西、结果正摊在胶囊上：鼠标还压在岛上，别因为悬停就展开把结果顶掉
                self._hover_since = None
                return
            if not self.expanded and self.expand_mode() != "never":
                if self._hover_since is None:
                    self._hover_since = now
                elif (now - self._hover_since) * 1000 >= cfg.get("island.hover_expand_ms", 220) \
                        and not (user32.GetAsyncKeyState(0x01) & 0x8000):
                    self._hover_since = None
                    self.expand()
        else:
            self._hover_since = None
            if self.expanded:
                if self.locks or self.pinned():
                    self._out_since = None
                    return
                if self._out_since is None:
                    self._out_since = now
                elif (now - self._out_since) * 1000 >= cfg.get("island.collapse_delay_ms", 450):
                    self._out_since = None
                    self.collapse()

    def mousePressEvent(self, e):
        if not self._inside(e.globalPosition().toPoint()):
            e.ignore()
            return
        if e.button() == Qt.MouseButton.LeftButton:
            # 结果条上的工具键优先：按下就吃掉，不给拖动岛
            btn = self._on_result_button(e.position())
            if btn:
                self._hit_result(btn)
                e.accept()
                return
            if not self.expanded:
                # 按下瞬间立刻清空悬停计时，避免刚准备抓起拖拽或戳一下就误触展开
                self._hover_since = None
                # 展开态不记录拖动起点：面板里的按下大多会从页面控件冒泡上来，
                # 记了之后手一移就把整块面板拖走。展开态拖岛只走导航栏长按。
                self._press = e.position()
        elif e.button() == Qt.MouseButton.RightButton:
            # 只有「没人认领」的右键才落到这里：列表行（消息 / 自选股）会在自己的
            # mousePressEvent 里 accept 掉右键，否则菜单会在按下瞬间弹出并抢走鼠标，
            # 行自己的右键（看详情）永远等不到。
            self.menu_requested.emit(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        # 收起态按住并移动即开始拖动岛（不需要长按）；固定时不允许拖动。
        # 必须确认左键还按着：release 丢失留下的 _press 不能让纯悬停也拖岛。
        if self._press is not None \
                and e.buttons() & Qt.MouseButton.LeftButton \
                and (e.position() - self._press).manhattanLength() > 4:
            self._press = None
            if self.is_pet_form() or not self.pinned_position():
                self.begin_drag(QtGui.QCursor.pos())

    def _on_play_button(self, local: QtCore.QPointF) -> bool:
        r = self.compact.play_rect
        return (not self.edge_strip and r is not None and not self.expanded and self.compact.mode() == "media"
                and r.adjusted(-6, -8, 6, 8).contains(local))

    def _on_result_button(self, local: QtCore.QPointF) -> str:
        """结果条右侧那排工具键：返回 "copy" / "open" / "close"，没压到就空串。

        只在收起态、结果还在显示时算 —— 展开态与细边态根本不画工具条。
        边缘各放宽 3px，26px 的键点起来不至于太挑。
        """
        if self.expanded or self.edge_strip:
            return ""
        hit = self.compact.hit_result_button(local)
        if not hit:
            return ""
        r = self.compact.res_rects.get(hit)
        if r is None or not r.adjusted(-3, -3, 3, 3).contains(local):
            return ""
        return hit

    def _hit_result(self, btn: str) -> None:
        if btn == "copy":
            text = self.compact.result_text()
            if text:
                QtWidgets.QApplication.clipboard().setText(text)
                self.compact.res_copied_t = time.monotonic() + 1.2
                # 打完勾立刻让这一行重画一次，否则要等下一帧才看到对勾
                self._kick()
            return
        if btn == "open":
            target = self.compact.result_open_target()
            if target:
                self._open_target(target)
            return
        if btn == "close":
            self.compact.clear_result()
            self._kick()
            self.locks.discard("pin")

    def _open_target(self, target: str) -> None:
        """打开结果指向的东西：网址交给浏览器，文件 / 文件夹交给资源管理器。

        `os.startfile` 只认本地路径，网址会当成相对路径找文件，所以先看有没有 "://"。
        """
        try:
            if "://" in target:
                QtGui.QDesktopServices.openUrl(QtCore.QUrl(target))
            else:
                os.startfile(target)       # noqa: S606 - 就是「用默认程序打开」这个动作
        except Exception as e:             # noqa: BLE001
            warn(f"打开失败：{e}")
            self.activity({"glyph": G.CLOSE, "title": "打不开"}, 2.0)

    def mouseReleaseEvent(self, e):
        if self._press is not None and self._on_play_button(e.position()) and self._on_play_button(self._press):
            self._press = None
            self.play_pause_requested.emit()
            return
        if self._press is not None and e.button() == Qt.MouseButton.LeftButton \
                and not self.expanded:
            # G5 T2 点击回应：点了收起态的形象——先开心一下（展开等待期看得见），
            # 拖动（_press 已被 mouseMoveEvent 清掉）与右键不会走到这。
            self.compact.pet.poke()
            if self.is_pet_form() and self._pet is not None:
                self._pet.on_poke()
                # 戳一戳后暂缓悬停展开 1.2s，方便连续逗宠物玩而不被突然弹出的面板打断
                self._pet_hover_suppress_until = time.monotonic() + 1.2
                self._hover_since = None
                self._press = None
                self._kick()
                return
        if self._press is not None and self.mode == "anchored" and not self.expanded \
                and self.expand_mode() != "never":
            self._click_timer.start(QtWidgets.QApplication.doubleClickInterval())
        self._press = None

    def _single_click(self):
        if self.mode == "anchored" and not self.expanded and self.expand_mode() != "never":
            self.expand()
            home = next((pg for pg in self.pages if pg.key == "home"), None)
            if home is not None and getattr(home, "pet", None) is not None:
                home.pet.face.poke()       # 展开动画落定后大脸也接住这一戳
            self.locks.add("pin")
            QtCore.QTimer.singleShot(600, lambda: self.locks.discard("pin"))

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._on_play_button(e.position()):
            self.play_pause_requested.emit()       # 快速连点播放键：当作第二次点击，不切换长关
            return
        if e.button() == Qt.MouseButton.LeftButton and self._on_result_button(e.position()):
            return                                 # 连点工具键不该被当成「切换长关」
        if e.button() == Qt.MouseButton.LeftButton and self._inside(e.globalPosition().toPoint()):
            self._click_timer.stop()
            self._press = None
            self.toggle_long_off()

    def toggle_long_off(self):
        """双击：悬停展开 ↔ 长关（常驻展开时双击也切到长关）。"""
        new = "hover" if self.expand_mode() == "never" else "never"
        self.set_expand_mode(new)
        if new == "never" and self.expanded:
            # 双击长关：立即收起，不等鼠标移出；也不显示任何提示文字
            self.locks.discard("pin")
            self.release_focus()
            self.collapse()
        if self.is_pet_form() and self._pet is not None:
            tip = "已锁为纯桌宠（双击恢复悬停）" if new == "never" else "已恢复悬停展开"
            self._pet.say(tip, 1.8)
            self._pet_hover_suppress_until = time.monotonic() + 1.2
            self._kick()

    # ---------------- 穿透模式 ----------------
    def passthrough(self) -> bool:
        return bool(cfg.get("island.passthrough", False))

    def set_passthrough(self, on: bool):
        cfg.set("island.passthrough", bool(on))
        self._apply_passthrough()
        if on and self.expanded and not self.pinned():
            self.collapse()
        self.passthrough_changed.emit(bool(on))

    def _apply_passthrough(self):
        """穿透 = 鼠标完全穿过（WS_EX_TRANSPARENT），只靠钩子响应右键。"""
        hwnd = int(self.winId())
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        on = self.passthrough()
        transparent = on
        ex = (ex | WS_EX_TRANSPARENT) if transparent else (ex & ~WS_EX_TRANSPARENT)
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex)
        if on:
            self._rhook.install()
        else:
            self._rhook.remove()

    def _reassert_topmost(self):
        """把岛顶回 topmost 带首（被别的窗口挤下去时的自救，周期见 TOPMOST_REASSERT_S）。
        右键菜单打开期间（"menu" in locks）不抢 Z 序，避免把菜单压到面板后面。"""
        if self.isVisible() and "menu" not in self.locks:
            user32.SetWindowPos(int(self.winId()), HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def capture_visible(self) -> bool:
        return not bool(cfg.get("island.exclude_from_capture", False))

    def set_capture_visible(self, on: bool):
        cfg.set("island.exclude_from_capture", not on)
        self.apply_capture_mode()

    def apply_capture_mode(self):
        """参与屏幕捕获：截图 / 录屏里能看到灵动岛；毛玻璃取背景时只在那一瞬间临时排除自己。
        不参与：一直排除（截图里看不到灵动岛）。"""
        hwnd = int(self.winId())
        visible = self.capture_visible()
        exclude_from_capture(hwnd, not visible)
        self.backdrop.hwnd = hwnd
        self.backdrop.self_exclude = visible

    def expand_mode(self) -> str:
        m = cfg.get("island.expand_mode")
        if m not in ("hover", "always", "never"):
            m = "always" if cfg.get("island.pinned", False) else "hover"
        return m

    def set_expand_mode(self, mode: str):
        """hover = 鼠标悬停展开、离开收起；always = 一直展开；never = 一直收起（悬停 / 单击都不展开）。"""
        if mode not in ("hover", "always", "never"):
            return
        cfg.set("island.expand_mode", mode, save=False)
        cfg.set("island.pinned", mode == "always")
        if mode == "always":
            self.expand()
        elif mode == "never":
            # 不立即收起：鼠标离开灵动岛后才收起（之后悬停 / 单击都不再展开）
            self.locks.discard("pin")
            if not self._inside(QtGui.QCursor.pos()):
                self.collapse()
        self.mode_changed.emit(mode)

    def pinned(self) -> bool:
        return self.expand_mode() == "always"

    def set_pinned(self, on: bool):
        self.set_expand_mode("always" if on else "hover")
        return

    def _set_pinned_old(self, on: bool):
        """图钉：保持展开（不会因鼠标移开而收起），仍可拖动。"""
        cfg.set("island.pinned", bool(on))
        if on and not self.expanded:
            self.expand()

    def wheelEvent(self, e):
        if not self.expanded:
            self.wheel_compact.emit(1 if e.angleDelta().y() > 0 else -1)

    # ================================================================ 焦点（输入框需要键盘）
    def request_focus(self):
        hwnd = int(self.winId())
        fg = user32.GetForegroundWindow()
        if fg and fg != hwnd:
            self._prev_fg = fg
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex & ~WS_EX_NOACTIVATE)
        cur = user32.GetCurrentThreadId() if hasattr(user32, "GetCurrentThreadId") else ctypes.windll.kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        if fg_tid and fg_tid != cur:
            user32.AttachThreadInput(cur, fg_tid, True)
        user32.SetForegroundWindow(hwnd)
        self.activateWindow()
        if fg_tid and fg_tid != cur:
            user32.AttachThreadInput(cur, fg_tid, False)
        self.locks.add("focus")

    def release_focus(self):
        if "focus" not in self.locks:
            return
        self.locks.discard("focus")
        hwnd = int(self.winId())
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)
        fw = QtWidgets.QApplication.focusWidget()
        if fw is not None:
            fw.clearFocus()
        if self._prev_fg and user32.IsWindow(self._prev_fg):
            user32.SetForegroundWindow(self._prev_fg)
        self._prev_fg = None

    # ================================================================ 原生：热键、闪烁、样式
    def showEvent(self, e):
        super().showEvent(e)
        hwnd = int(self.winId())
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)
        self.apply_capture_mode()
        if not self._shell_msg:
            self._shell_msg = user32.RegisterWindowMessageW("SHELLHOOK")
            user32.RegisterShellHookWindow(hwnd)
        if not self._registered_hotkeys:
            self.register_hotkeys()
        self._apply_passthrough()
        if self.pinned():
            QtCore.QTimer.singleShot(600, self.expand)
        self.poll.start()
        self.backdrop.start()
        self._kick()

    def register_hotkeys(self):
        hwnd = int(self.winId())
        for hid in list(self._registered_hotkeys):
            user32.UnregisterHotKey(hwnd, hid)
        self._registered_hotkeys.clear()
        self._hotkey_failures.clear()
        for i, (name, spec) in enumerate((cfg.get("hotkeys") or {}).items()):
            hk = parse_hotkey(spec)
            if not hk:
                # 留空 = 主动不注册，不算失败；填了但解析不动才是「莫名其妙失效」
                if str(spec or "").strip():
                    self._hotkey_failures[name] = str(spec)
                    print(f"热键解析失败（写法不对）：{name} = {spec}")
                continue
            hid = 0xB000 + i
            if user32.RegisterHotKey(hwnd, hid, hk[0], hk[1]):
                self._registered_hotkeys[hid] = name
            else:
                self._hotkey_failures[name] = str(spec)
                print(f"热键注册失败（可能被占用）：{name} = {spec}")

    def hotkey_failures(self) -> dict[str, str]:
        """这一轮注册没成功的热键：name → 用户填的组合键串。空 dict = 全部注册上了。"""
        return dict(self._hotkey_failures)

    def hotkey_fail_note(self) -> str:
        """一句话人话版：给托盘菜单禁用行和启动气泡用，全部注册上时返回空串。"""
        if not self._hotkey_failures:
            return ""
        specs = "、".join(self._hotkey_failures.values())
        return f"热键 {specs} 没注册上，可能被其它程序占用"

    def nativeEvent(self, etype, message):
        try:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                name = self._registered_hotkeys.get(int(msg.wParam))
                if name:
                    self.hotkey.emit(name)
                    return True, 0
            elif self._shell_msg and msg.message == self._shell_msg:
                if int(msg.wParam) == HSHELL_FLASH:
                    self.flash.emit(int(msg.lParam or 0))
        except Exception:  # noqa: BLE001
            pass
        return False, 0

    def set_fullscreen_hidden(self, hidden: bool):
        if hidden == self._fs_hidden:
            return
        self._fs_hidden = hidden
        if hidden:
            self.collapse()
            self.hide()
        else:
            self.show()
            self._kick()

    def closeEvent(self, e):
        hwnd = int(self.winId())
        for hid in self._registered_hotkeys:
            user32.UnregisterHotKey(hwnd, hid)
        try:
            user32.DeregisterShellHookWindow(hwnd)
        except Exception:  # noqa: BLE001
            pass
        self.backdrop.stop()
        self._rhook.remove()
        cfg.save()
        super().closeEvent(e)



_ = G
