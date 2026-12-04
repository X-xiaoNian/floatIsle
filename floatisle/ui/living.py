# -*- coding: utf-8 -*-
"""活岛：形态记忆 + 活视觉 + 可吞噬 + 小卫星的总调度。

这个模块是「Living Island」唯一允许判断前台窗口、唯一持有活岛状态的地方。
`ui/island.py` 只从这里读三个数字：尺寸倍数、形变波函数、染色层，加上一个
「要不要变成细边」的布尔；它不认识 ide / media / chat，也不认识任何服务。

四个状态（规范 §1.4）：

    idle       什么都没发生，岛跟以前完全一样
    context    前台应用给出上下文（IDE / 媒体 / 全屏 / 聊天）
    absorbing  正在把东西吸进去（颈部收缩 + 内容缩小淡出）
    satellite  已经吐出小卫星

状态转换必须走 set_mode()，那里有白名单和日志；形状不在这个类里改 —— 这里只产出
参数（倍数 / 波函数 / 颜色），真正动形状的还是 island 的 _update_geometry。

性能：前景分类 800ms 一次且只在变化时发信号；形变波是纯函数，每帧算一次没有状态；
所有开关关掉后 step() 直接返回，弹簧不动、不申请重绘。
"""
from __future__ import annotations

import time

from PySide6 import QtCore, QtGui

from ..core.config import cfg
from ..core.crash import note, warn
from ..services.system import ForegroundWatcher, WindowService
from .anim import Spring, clamp
from .shape import bulge, pulse, tint as tint_color

MODE_IDLE = "idle"
MODE_CONTEXT = "context"
MODE_ABSORBING = "absorbing"
MODE_SATELLITE = "satellite"
MODES = (MODE_IDLE, MODE_CONTEXT, MODE_ABSORBING, MODE_SATELLITE)

KIND_IDE = "ide"
KIND_MEDIA = "media"
KIND_FULLSCREEN = "fullscreen"
KIND_CHAT = "chat"
KIND_OTHER = "other"

_LEGAL = {
    MODE_IDLE: {MODE_CONTEXT, MODE_ABSORBING, MODE_SATELLITE},
    MODE_CONTEXT: {MODE_IDLE, MODE_ABSORBING, MODE_SATELLITE},
    MODE_ABSORBING: {MODE_IDLE, MODE_CONTEXT, MODE_SATELLITE},
    MODE_SATELLITE: {MODE_IDLE, MODE_CONTEXT, MODE_ABSORBING},
}

ABSORB_S = 0.28          # 吸入动画时长（规范阶段 B）
BULGE_SCALE = 1.15       # 新消息鼓起倍数（规范阶段 A）
TINT_STRENGTH = 0.35     # 媒体主色染色强度（规范阶段 A）
TINT_FADE_S = 0.45


class Living(QtCore.QObject):
    """活岛状态机 + 形变参数源。island 每帧调 step(dt)，关掉开关后什么都不做。"""

    mode_changed = QtCore.Signal(str)
    context_changed = QtCore.Signal(str)     # 前台分类变化（ide/media/fullscreen/chat/other）
    effects_changed = QtCore.Signal()        # 需要重画

    def __init__(self, windows: WindowService, own_hwnd=None, parent=None):
        super().__init__(parent)
        self.windows = windows
        self.watcher = ForegroundWatcher(windows, own_hwnd, self)
        self.watcher.changed.connect(self._on_foreground)

        self.mode = MODE_IDLE
        self.prev_mode = MODE_IDLE
        self.context = KIND_OTHER
        self.started_at = time.perf_counter()
        self._mode_at = self.started_at

        # 形变参数（弹簧，都归零就是「岛跟以前一样」）
        self._pulse = Spring(0.0, 190.0, 0.55, 0.004)     # 呼吸幅度（像素）
        self._bulge = Spring(1.0, 240.0, 0.62, 0.002)     # 鼓起倍数
        self._tint = Spring(0.0, 150.0, 0.9, 0.004)       # 染色强度
        self._proportion = Spring(0.0, 220.0, 0.8, 0.004)  # 0=正常 1=细长
        self._absorb = Spring(0.0, 320.0, 0.7, 0.004)     # 0..1 吸入进度
        self._tint_col = QtGui.QColor(255, 255, 255)
        self._phase = 0.0
        self._absorb_until = 0.0
        self._on_done = None
        self._reentry = MODE_IDLE     # 从吸入/卫星回到哪儿
        self._bump_on = False         # 鼓起动画是否在「鼓出去」那半程
        self._bump_t = 0.0
        self._absorb_at = 0.0

        self._read_cfg()
        if self.enabled:
            self.watcher.start()

    # -------------------------------------------------- 配置
    def _read_cfg(self):
        node = cfg.get("island.living") or {}
        if not isinstance(node, dict):
            node = {}
        self.enabled = bool(node.get("enabled", True))
        self.morph = bool(node.get("morph", True))
        self.visual = bool(node.get("visual", True))
        self.absorb = bool(node.get("absorb", True))
        self.satellites = bool(node.get("satellites", True))
        self.debug = bool(node.get("debug", False))
        self.max_satellites = max(1, int(node.get("max_satellites", 3) or 3))

    def reload(self):
        """设置页改完调这个：关掉总开关会立刻停轮询并把所有形变归零。"""
        was = self.enabled
        self._read_cfg()
        if self.enabled and not was:
            self.watcher.start()
        elif not self.enabled and was:
            self.watcher.stop()
            self.reset()

    def reset(self):
        """把一切推回基线：岛回到「跟以前一样」，不残留形变/染色/细边。"""
        self._bump_on = False
        self._absorb_until = 0.0
        self._on_done = None
        self._pulse.snap(0.0)
        self._bulge.snap(1.0)
        self._tint.snap(0.0)
        self._proportion.snap(0.0)
        self._absorb.snap(0.0)
        if self.mode != MODE_IDLE:
            self.set_mode(MODE_IDLE, "reset")
        self.effects_changed.emit()

    def set_own_hwnd(self, hwnd):
        self.watcher.own_hwnd = hwnd
        self.watcher.poll()

    # -------------------------------------------------- 状态机
    def set_mode(self, mode: str, reason: str = "") -> bool:
        """唯一的状态入口。非法转换直接拒绝并记一条日志，不抛异常打断界面。"""
        if mode not in MODES:
            return False
        if mode == self.mode:
            return False
        if mode not in _LEGAL.get(self.mode, set()):
            note(f"活岛状态转换被拒绝：{self.mode} -> {mode}（{reason or '未说明'}）")
            return False
        self.prev_mode = self.mode
        self.mode = mode
        self._mode_at = time.perf_counter()
        if mode in (MODE_ABSORBING, MODE_SATELLITE):
            self._reentry = self.prev_mode
        note(f"活岛状态：{self.prev_mode} -> {mode}（{reason or '未说明'}）")
        self.mode_changed.emit(mode)
        self.effects_changed.emit()
        return True

    def _on_foreground(self, kind: str):
        self.context = kind
        self.context_changed.emit(kind)
        if not self.morph:
            self._proportion.to(0.0)
            self._pulse.to(0.0)
            return
        # 吸入/吐卫星期间不让前台抢状态；结束后自然回落
        if self.mode in (MODE_ABSORBING, MODE_SATELLITE):
            return
        self.set_mode(MODE_IDLE if kind == KIND_OTHER else MODE_CONTEXT, f"前台 {kind}")
        self._proportion.to(1.0 if kind == KIND_IDE else 0.0, 220.0, 0.8)
        # 只有 IDE 有脉搏（Agent 在跑的那口气）；媒体靠波形和染色，别叠加
        self._pulse.to(1.4 if kind == KIND_IDE else 0.0, 190.0, 0.55)

    # -------------------------------------------------- 阶段 A：活视觉
    def media_tint(self, color: QtGui.QColor | None):
        """媒体主色。传 None 表示「没有主色」，染色淡回去。"""
        if not self.visual or not self.enabled or color is None or not color.isValid():
            self._tint.to(0.0, TINT_FADE_S * 1000.0, 0.9)
            return
        self._tint_col = QtGui.QColor(color)
        self._tint.to(TINT_STRENGTH, TINT_FADE_S * 1000.0, 0.9)

    def bump(self):
        """新消息：鼓起 1.15x 后回弹。分两段走，别一次 to 两次（后者会把前者覆盖掉）。"""
        if not self.enabled:
            return
        self._bump_t = 0.0
        self._bump_on = True
        self._bulge.to(BULGE_SCALE, 340.0, 0.5)
        self.effects_changed.emit()

    # -------------------------------------------------- 阶段 B：吸入
    def start_absorb(self, duration: float = ABSORB_S, on_done=None) -> bool:
        """开始吸入。返回 False 表示现在不该吸（关掉了/已经在吸）。"""
        if not self.enabled or not self.absorb:
            return False
        if self.mode == MODE_ABSORBING:
            return False
        self.set_mode(MODE_ABSORBING, "开始吸入")
        self._absorb.snap(0.0)
        self._absorb.to(1.0, 300.0, 0.95)
        # 用单调时钟，别用 perf_counter 的绝对值做比较基准（重启进程会跳）
        self._absorb_until = time.monotonic() + max(0.08, duration)
        self._absorb_at = time.monotonic()
        self._on_done = on_done
        return True

    def finish_absorb(self, ok: bool = True):
        """吸入结束。ok=False 走「困惑/吐出」那条：回弹 + 一句提示。"""
        if self.mode != MODE_ABSORBING:
            return
        self._absorb.snap(0.0)
        self._absorb_until = 0.0
        cb, self._on_done = self._on_done, None
        if ok and self.enabled and self.satellites:
            self.set_mode(MODE_SATELLITE, "吐出小卫星")
        else:
            self.set_mode(self._fallback_mode(), "吸入结束")
        if callable(cb):
            cb(ok)

    def _fallback_mode(self) -> str:
        """退出吸入/卫星时回哪个状态：记得进来之前是什么，别一律回 idle。"""
        base = self._reentry if self._reentry in (MODE_IDLE, MODE_CONTEXT) else MODE_IDLE
        if self.morph:
            return MODE_CONTEXT if self.context != KIND_OTHER else MODE_IDLE
        return base

    # -------------------------------------------------- 阶段 C：卫星
    def enter_satellite(self, reason: str = "吐出小卫星"):
        if not self.enabled or not self.satellites:
            return False
        return self.set_mode(MODE_SATELLITE, reason)

    def leave_satellite(self):
        if self.mode == MODE_SATELLITE:
            self.set_mode(self._fallback_mode(), "小卫星收回")

    # -------------------------------------------------- 出参：给 island 的三个数字
    def size_mul(self) -> tuple[float, float]:
        """尺寸倍数 (宽, 高)。细长 = 高收一点、宽放一点；鼓起 = 整体放大。"""
        if not self.enabled:
            return 1.0, 1.0
        p = clamp(self._proportion.x, 0.0, 1.0)
        b = clamp(self._bulge.x, 1.0, BULGE_SCALE)
        wx = (1.0 + 0.05 * p) * b
        hy = (1.0 - 0.07 * p) * b
        return wx, hy

    def wave(self, half_extent: float):
        """合成形变波：呼吸 + 鼓起。没有效果时返回 None（deform 走原路径）。"""
        if not self.enabled:
            return None
        a = self._pulse.x
        g = self._bulge.x - 1.0
        if abs(a) < 0.05 and abs(g) < 0.004:
            return None
        phases = []
        if abs(a) >= 0.05:
            phases.append(pulse(a, self._phase, 2))
        if abs(g) >= 0.004:
            phases.append(bulge(1.0 + g * 0.35, half_extent))
        if not phases:
            return None
        if len(phases) == 1:
            return phases[0]

        def both(px, py, nx, ny):
            return phases[0](px, py, nx, ny) + phases[1](px, py, nx, ny)

        return both

    def tint_layer(self) -> QtGui.QColor | None:
        """叠在毛玻璃上的染色层；强度为 0 时返回 None（不额外画一次）。"""
        if not self.enabled or not self.visual:
            return None
        a = self._tint.x
        if a < 0.005:
            return None
        return tint_color(self._tint_col, a)

    def wants_strip(self) -> bool:
        """全屏视频/会议：岛压成细边（高度 4px），由 island 决定怎么画。"""
        return (self.enabled and self.visual and self.morph
                and self.context == KIND_FULLSCREEN and not self.debug)

    def alpha_mul(self) -> float:
        """全屏时整体更淡一点（透明度 +20%）。"""
        if self.wants_strip():
            return 0.80
        return 1.0

    def absorbing(self) -> bool:
        return self.mode == MODE_ABSORBING

    def absorb_progress(self) -> float:
        return clamp(self._absorb.x, 0.0, 1.0) if self.enabled else 0.0

    # -------------------------------------------------- 每帧
    def step(self, dt: float):
        if not self.enabled:
            return
        moving = False
        for s in (self._pulse, self._bulge, self._tint, self._proportion, self._absorb):
            if not s.rest:
                s.step(dt)
                moving = True
        self._phase += dt * 1.6
        # 鼓起分两段：先鼓到 1.15，到点（或已到位）再弹回 1.0
        if self._bump_on:
            self._bump_t += dt
            if self._bump_t >= 0.26 or self._bulge.rest:
                self._bump_on = False
                self._bulge.to(1.0, 200.0, 0.62)
        if self.moving() or moving:
            self.effects_changed.emit()
        if (self.mode == MODE_ABSORBING and self._absorb_until
                and time.monotonic() >= self._absorb_until):
            self._absorb_until = 0.0
            self.finish_absorb(True)

    def moving(self) -> bool:
        return abs(self._pulse.x) > 0.05 or abs(self._bulge.x - 1.0) > 0.004

    # -------------------------------------------------- 调试
    def debug_text(self) -> str:
        if not self.debug:
            return ""
        return f"{self.mode} · {self.context}"

    def status_line(self) -> str:
        """给崩溃日志/调试面板的一行摘要。"""
        wx, hy = self.size_mul()
        return (f"mode={self.mode} ctx={self.context} size={wx:.3f}x{hy:.3f} "
                f"tint={self._tint.x:.2f} absorb={self._absorb.x:.2f}")


def dominant_color(img: QtGui.QImage | None) -> QtGui.QColor | None:
    """从封面里挑一个「像样」的主色。

    不引图像库：缩到 12x12 再按饱和度和明度加权投票。近灰、近黑、近白的像素
    直接丢掉（毛玻璃上一块灰没有意义），同一色相桶里再取平均，避免取到噪点。
    """
    if img is None or img.isNull():
        return None
    try:
        small = img.scaled(12, 12, QtCore.Qt.AspectRatioMode.IgnoreAspectRatio,
                           QtCore.Qt.TransformationMode.SmoothTransformation)
    except Exception:      # noqa: BLE001
        return None
    buckets: dict[int, list[float]] = {}
    for y in range(max(1, small.height())):
        for x in range(max(1, small.width())):
            c = small.pixelColor(x, y)
            h, s, v, a = c.getHsvF()
            if a <= 0.05 or s < 0.18 or v < 0.15 or v > 0.97:
                continue
            key = int(h * 24) if h >= 0 else 0
            w = s * v
            slot = buckets.setdefault(key, [0.0, 0.0, 0.0, 0.0])
            slot[0] += c.redF() * w
            slot[1] += c.greenF() * w
            slot[2] += c.blueF() * w
            slot[3] += w
    if not buckets:
        return None
    best = max(buckets.values(), key=lambda s: s[3])
    if best[3] <= 0.0:
        return None
    out = QtGui.QColor()
    out.setRgbF(clamp(best[0] / best[3], 0.0, 1.0),
                clamp(best[1] / best[3], 0.0, 1.0),
                clamp(best[2] / best[3], 0.0, 1.0), 1.0)
    return out


def apply_living_cfg(living: "Living | None") -> bool:
    """设置页改完 island.living 后调一次；失败只记日志，不影响界面。"""
    if living is None:
        return False
    try:
        living.reload()
        return True
    except Exception as e:      # noqa: BLE001
        warn(f"活岛配置应用失败：{e}")
        return False


__all__ = ["Living", "apply_living_cfg", "dominant_color", "MODE_IDLE", "MODE_CONTEXT",
           "MODE_ABSORBING", "MODE_SATELLITE", "MODES", "KIND_IDE", "KIND_MEDIA",
           "KIND_FULLSCREEN", "KIND_CHAT", "KIND_OTHER"]
