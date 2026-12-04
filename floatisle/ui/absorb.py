# -*- coding: utf-8 -*-
"""可吞噬（阶段 B）：把拖到岛上的东西吸进去，按类型分发，再把结果吐成小卫星。

只有这一个模块知道「文本→翻译 / 图片→识别+翻译 / 程序→启动器」这条映射；
拖动本身由 `ui/dragghost.py` 管（普通鼠标事件，不走 OLE，否则落到分层窗口上没反应），
落点判定在 `ui/island.py` 的 `accepts_drop()`，两边通过 app 里的 on_drop 连起来。
`ui/living.py` 只管状态机与形变。
"""
from __future__ import annotations

import os
import random

from PySide6 import QtCore, QtGui

from ..core.bg import run_bg
from ..core.crash import warn
from .living import ABSORB_S
from .theme import G

# 吸入时随机挑一个「吃」的表情；失败时随机挑一个「吐」的表情
EAT_MOODS = ("devour", "chew")
FAIL_MOODS = ("confused", "spit")

# 失败提示停留时长（规范：回弹并显示「不支持」2 秒）
FAIL_TIP_S = 2.0


def payload_for_path(path: str) -> dict | None:
    """程序 / 文件夹 / 快捷方式统一成 path payload；不存在的路径当不支持。"""
    path = (path or "").strip().strip('"')
    if not path or not os.path.exists(path):
        return None
    return {"kind": "path", "path": path}


class Absorb(QtCore.QObject):
    """把一次「吞」拆成三步：起动画 → 干活 → 吐卫星 / 回弹。"""

    done = QtCore.Signal(str, bool)          # (kind, ok)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.island = None
        self.living = None
        self.host = None
        self._payload: dict | None = None
        self._kind = ""
        self._ready = False                  # 结果是否已经拿到
        self._result: dict | None = None     # 待吐出的卫星内容
        self._failed = ""
        self._req = -1
        self._spawned = False

    # ---------------- 装配 ----------------
    def attach(self, island, living, host):
        self.island = island
        self.living = living
        self.host = host
        if self.ctx is not None and hasattr(self.ctx, "translate"):
            self.ctx.translate.finished.connect(self._on_translated)
            self.ctx.translate.failed.connect(self._on_trans_failed)

    def enabled(self) -> bool:
        return bool(self.living is not None and self.living.enabled and self.living.absorb)

    # ---------------- 入口 ----------------
    def absorb(self, payload: dict | None) -> bool:
        """吞一个 payload；已经在吞的时候直接拒绝，避免两次动画打架。"""
        if not self.enabled() or not payload:
            return False
        if self.living.absorbing():
            return False
        kind = str(payload.get("kind") or "")
        if kind not in ("text", "image", "path"):
            self.reject("这个东西吞不了")
            return False
        text = str(payload.get("text") or "").strip()
        if kind == "text" and not text:
            self.reject("里面没有文字")
            return False
        if kind == "image" and not isinstance(payload.get("image"), QtGui.QImage):
            path = str(payload.get("path") or "")
            img = QtGui.QImage(path) if path else QtGui.QImage()
            if img.isNull():
                self.reject("这张图读不出来")
                return False
            payload = {"kind": "image", "image": img}
        if kind == "path" and not os.path.exists(str(payload.get("path") or "")):
            self.reject("找不到这个文件")
            return False

        self._payload = dict(payload)
        self._kind = kind
        self._ready = False
        self._result = None
        self._failed = ""
        self._req = -1
        self._spawned = False

        if not self.living.start_absorb(ABSORB_S, self._on_absorb_end):
            return False
        self._flash(EAT_MOODS, 0.45)
        self._work()
        return True

    def reject(self, why: str = "不支持"):
        """吞不了：表情切「困惑/吐出」，岛回弹一下，再给两秒提示。"""
        self._flash(FAIL_MOODS, 1.2)
        isl = self.island
        if isl is not None:
            if self.living is not None:
                self.living.bump()
            isl.activity({"glyph": G.CLOSE, "title": why or "不支持"}, FAIL_TIP_S)

    # ---------------- 干活 ----------------
    def _work(self):
        kind = self._kind
        payload = self._payload or {}
        if kind == "text":
            self._start_translate(str(payload.get("text") or ""))
        elif kind == "image":
            self._start_ocr(payload.get("image"))
        elif kind == "path":
            self._add_program(str(payload.get("path") or ""))

    def _start_translate(self, text: str):
        text = text.strip()[:4000]
        if not text:
            self._fail("没有可翻译的文字")
            return
        try:
            self._req = int(self.ctx.translate.translate(text))
        except Exception as e:                # noqa: BLE001
            warn(f"吸入文本翻译失败：{e}")
            self._fail("翻译失败了")

    def _start_ocr(self, img):
        from ..core import ocr

        if not isinstance(img, QtGui.QImage) or img.isNull():
            self._fail("这张图读不出来")
            return
        if not ocr.available():
            self._fail("这台机器没有可用的识别语言")
            return

        def done(text: str):
            text = (text or "").strip()
            if not text:
                self._fail("没有识别到文字")
                return
            self._start_translate(text)

        def bad(ex):
            warn(f"吸入图片识别失败：{ex}")
            self._fail("识别失败了")

        run_bg(ocr.recognize, img, on_done=done, on_error=bad)

    def _add_program(self, path: str):
        page = None
        pages = getattr(self.ctx, "pages", None) or {}
        page = pages.get("home")
        ok = False
        if page is not None:
            try:
                ok = bool(page.add_program(path))
            except Exception as e:           # noqa: BLE001
                warn(f"吸入程序失败：{e}")
                ok = False
        if ok:
            name = os.path.splitext(os.path.basename(path))[0] or os.path.basename(path)
            self._succeed({"kind": "text", "title": "已加入主页", "value": name,
                           "sub": "启动器", "glyph": G.ADD, "key": f"launch:{path.lower()}"})
        else:
            self._fail("这个已经加过了" if page is not None else "主页还没准备好")

    # ---------------- 收尾 ----------------
    def _on_translated(self, rid: int, out: str):
        if self._req < 0 or rid != self._req:
            return
        self._req = -1
        first = " ".join((out or "").split())
        if not first:
            self._fail("翻译结果为空")
            return
        src = str((self._payload or {}).get("text") or "")
        self._succeed({"kind": "text", "title": "翻译", "value": first[:80],
                       "sub": src.strip()[:28], "glyph": G.TRANSLATE,
                       "key": f"trans:{first[:24]}"})

    def _on_trans_failed(self, rid: int, err: str):
        if self._req < 0 or rid != self._req:
            return
        self._req = -1
        self._fail(str(err or "翻译失败了"))

    def _succeed(self, info: dict):
        self._ready = True
        self._result = info
        if not self.living.absorbing():
            self._spawn()

    def _fail(self, why: str):
        self._ready = True
        self._failed = why or "不支持"
        if self.living.absorbing():
            self.living.finish_absorb(False)
        self.reject(self._failed)

    def _on_absorb_end(self, ok: bool):
        """吸入动画走完：成功就吐，失败（或结果还没到）就等/回弹。"""
        if not ok:
            self.reject(self._failed or "不支持")
            return
        if self._failed:
            self.reject(self._failed)
            return
        if not self._ready:
            # 结果还没回来（翻译 / 识别慢）：先不吐，等信号到了再吐
            QtCore.QTimer.singleShot(900, self._late_check)
            return
        self._spawn()

    def _late_check(self):
        if self._ready and not self._spawned and self._result is not None:
            self._spawn()

    def _spawn(self):
        if self._spawned or self.living is None:
            return
        info = self._result
        if not info:
            return
        self._spawned = True
        self.living.enter_satellite("吸入完成")
        host = self.host
        if host is None:
            self.living.leave_satellite()
            return
        isl = self.island
        if isl is not None:
            c = isl.body.center().toPoint() if isl.body is not None else QtCore.QPoint(0, 0)
            host.set_anchor(isl.mapToGlobal(c))
        sat = host.spawn(info.get("kind", "text"), info.get("title", ""), info.get("value", ""),
                         info.get("sub", ""), glyph=info.get("glyph"), key=info.get("key", ""))
        if sat is None:
            self.living.leave_satellite()
            return
        self.done.emit(self._kind, True)
        self._payload = None

    # ---------------- 表情 ----------------
    def _flash(self, moods, seconds: float):
        isl = self.island
        if isl is None:
            return
        pet = getattr(getattr(isl, "compact", None), "pet", None)
        if pet is None:
            return
        try:
            pet.flash(random.choice(tuple(moods)), seconds)
        except Exception as e:               # noqa: BLE001
            warn(f"切换表情失败：{e}")


def payload_for_clip(item: dict) -> dict | None:
    """剪贴板条目 → payload：文本原样，图片读回 QImage（缩略图太糊不能用）。"""
    kind = str((item or {}).get("kind") or "")
    if kind == "text":
        text = str(item.get("text") or "").strip()
        return {"kind": "text", "text": text} if text else None
    if kind == "image":
        path = str(item.get("image_path") or "")
        if not path or not os.path.exists(path):
            return None
        img = QtGui.QImage(path)
        if img.isNull():
            return None
        return {"kind": "image", "image": img}
    return None


__all__ = ["Absorb", "payload_for_path", "payload_for_clip", "EAT_MOODS", "FAIL_MOODS"]
