# -*- coding: utf-8 -*-
"""休息教练：连续工作过久时，让岛用现有的气泡 / 鼓起 / 瞬态表情提醒休息。

对外暴露 `RestCoach`。它不认识任何服务内部：只要一个会 `bump()` 的 `living`、
一个会 `flash()` 的 `face`（`CompactView.pet`）、一个会 `activity()` 的 `island`，
测试里全部用替身（docs/rest-coach/README.md）。

判定规则（README §2，tick 是唯一的状态推进入口）：

    每 tick（默认 30 s）：
      输入空闲 >= afk_reset_min  → 人已走开：计时归零、静默解除
      本 tick 内有输入           → 计时 +tick（挂着没动不算工作）
      计时 >= work_min 且不在静默期、不在全屏、活岛开着 → 提醒一次，进入静默
      （计时不清零：提醒过了人没走，静默一过仍超阈值就再提一次）

性能：一个 tick 就一次 GetLastInputInfo（微秒级），无其它轮询；开关关掉后定时器停、
状态归零，回到基线。
"""
from __future__ import annotations

import ctypes
import random
import sys
import time

from PySide6 import QtCore

from ..core.config import cfg
from .compact import REST_MOODS
from .theme import G

DEF_WORK_MIN = 50.0
DEF_AFK_MIN = 5.0
DEF_SNOOZE_MIN = 10.0


if sys.platform == "win32":
    class _LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_ulong)]

    _user32 = ctypes.WinDLL("user32")
    _kernel32 = ctypes.WinDLL("kernel32")
    # 64 位下不声明 argtypes/restype 会把返回值与指针截断成 32 位（ui/island.py 顶部同款纪律）
    _user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
    _user32.GetLastInputInfo.restype = ctypes.c_int
    _kernel32.GetTickCount.argtypes = []
    _kernel32.GetTickCount.restype = ctypes.c_ulong

    def _idle_seconds() -> float:
        """系统级输入空闲秒数（键鼠都算）。GetTickCount 49.7 天回绕，用无符号差值兜住。"""
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not _user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        return ((int(_kernel32.GetTickCount()) - int(lii.dwTime)) & 0xFFFFFFFF) / 1000.0
else:
    def _idle_seconds() -> float:
        return 0.0


class RestCoach(QtCore.QObject):
    """休息教练。定时器只负责调 tick()；测试直接调 tick()，不经事件循环。"""

    def __init__(self, living=None, face=None, island=None, parent=None,
                 tick_s: float = 30.0, idle_fn=None, clock=time.monotonic):
        super().__init__(parent)
        self.living = living
        self.face = face
        self.island = island
        # 只挡非正值；测试会注入 0.05 这样的小 tick，不设 1 秒下限
        self._tick_s = float(tick_s) if tick_s and tick_s > 0 else 30.0
        self._idle_fn = idle_fn if idle_fn is not None else _idle_seconds
        self._clock = clock
        self.working_s = 0.0
        self._snooze_until = 0.0
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(int(self._tick_s * 1000))
        self._timer.timeout.connect(self.tick)

    # -------------------------------------------------- 配置
    def _rest_cfg(self) -> dict:
        node = cfg.get("island.living")
        rest = node.get("rest") if isinstance(node, dict) else None
        return rest if isinstance(rest, dict) else {}

    def enabled(self) -> bool:
        return bool(self._rest_cfg().get("enabled", True))

    @staticmethod
    def _num(rest: dict, key: str, default: float) -> float:
        try:
            v = float(rest.get(key, default))
        except (TypeError, ValueError):
            return default
        return v if v >= 0 else default

    # -------------------------------------------------- 生命周期
    def start(self):
        if self.enabled() and not self._timer.isActive():
            self._timer.start()

    def stop(self):
        """关掉开关 / 退出时调：定时器停、计时与静默全部归零。"""
        self._timer.stop()
        self.working_s = 0.0
        self._snooze_until = 0.0

    def reload(self):
        """设置页改完配置调：开就确保在跑，关就立刻停并归零。"""
        if self.enabled():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self.stop()

    # -------------------------------------------------- 判定
    def tick(self):
        rest = self._rest_cfg()
        if not bool(rest.get("enabled", True)):
            self.stop()
            return
        work_min = self._num(rest, "work_min", DEF_WORK_MIN)
        afk_s = self._num(rest, "afk_reset_min", DEF_AFK_MIN) * 60.0
        snooze_s = self._num(rest, "snooze_min", DEF_SNOOZE_MIN) * 60.0
        idle = max(0.0, float(self._idle_fn()))
        if idle >= afk_s:
            # 人已经走开了：算休息过，计时归零、静默解除
            self.working_s = 0.0
            self._snooze_until = 0.0
            return
        if idle < self._tick_s:
            # 这个 tick 里有输入才算在工作；挂着没动不累计
            self.working_s += self._tick_s
        if self.working_s < work_min * 60.0:
            return
        now = self._clock()
        if now < self._snooze_until:
            return
        if self.living is not None:
            # 活岛总开关关着 / 全屏细边：不打扰，但计时保留（下一轮继续判）
            if not getattr(self.living, "enabled", True):
                return
            if callable(getattr(self.living, "wants_strip", None)) and self.living.wants_strip():
                return
        self._remind(work_min, snooze_s, now)

    def _remind(self, work_min: float, snooze_s: float, now: float):
        """提醒一次：表情 → 鼓起 → 气泡，顺序固定；随后进入静默，计时不清零。"""
        if self.face is not None:
            self.face.flash(random.choice(REST_MOODS), 2.0)
        if self.living is not None:
            self.living.bump()
        minutes = int(round(work_min))
        if self.island is not None:
            self.island.activity({"type": "rest", "glyph": G.SUN,
                                  "title": "起来走走",
                                  "sub": f"连续工作 {minutes} 分钟了"}, 6.0)
        self._snooze_until = now + snooze_s
