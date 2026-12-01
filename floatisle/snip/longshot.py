# -*- coding: utf-8 -*-
"""长截图：用户自己滚，程序只负责逐帧抓屏 + 按重叠带拼成一张。

Windows 没有可用的「整页抓取」接口（浏览器 / Electron / 自绘控件都不暴露），能拿到的只有
屏幕像素。所以做法是「抓屏 + 重叠带匹配」，但**不模拟滚轮**：滚多少、停在哪儿由用户自己
决定，这样才能只截其中一段（自动滚只能从头接到尾）。

1. 选区换算成虚拟桌面的物理像素矩形，前台窗口交还回去（覆盖层已经关了）；
2. 循环抓帧（约 0.1 s 一张），相邻两帧各取三条灰度横带做差，搜出竖直位移 dy：
   dy > 0 —— 页面往上滚了 dy 行，新帧最后 dy 行是之前没露出来的内容，追加到结果尾部；
   dy == 0 —— 没动，继续等（这是手动模式最常见的情况，不是结束）；
   dy < 0 —— 用户滚回去了：已经拼了东西就不动结果，等他滚回来自然对上；还没拼到东西时
              把起点上移到这一帧，方便他从更靠前的一段开始；
3. 完全找不到重叠（一步跳了一屏以上、或者换了个页面）先宽限一秒当重绘，仍不行就带着
   已经拼好的部分收工，并说明有一屏没接上；
4. 用户点 HUD 上的「结束」立即交付；一直没滚动则超时自动收工。

顶部固定条 / 底部输入框这类「不跟着滚」的区域会让匹配失准，所以取三条横带（约 1/4、1/2、
2/3 处，都避开上下边缘）分别匹配再投票；内容还在动（视频、倒计时）时误差会超阈值，宽限
几次仍不行就带着已有结果收工。高度与像素数都有上限。
"""
from __future__ import annotations

import threading
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.bg import run_bg, ui
from ..core.config import cfg
from ..ui import glass
from ..ui.theme import ui_font
from .filing import save_png

MAX_FRAMES = 200              # 最多追加多少段（内容每位移一次算一段）
MAX_HEIGHT = 12000            # 结果最大高度（物理像素）
MAX_PIXELS = 30_000_000       # 结果最大像素数，约 120 MB 位图
POLL_S = 0.10                 # 抓帧间隔：小一点才跟得上手动滚动
GAP_GRACE_S = 0.9             # 画面在变却接不上，宽限这么久就收工
IDLE_FINISH_S = 300.0         # 一直没滚动就自动收工，免得忘在那里一直抓屏
MATCH_WINDOW = 160            # 匹配窗口高度（行）
MATCH_COLUMNS = 96            # 匹配采样列数
MATCH_TOLERANCE = 4.0         # 灰度平均绝对误差阈值，超过就算「没匹配上」
MATCH_REACH = 600             # 单方向最多搜多少行的位移
FROZEN_LIMIT = 0.35           # 帧底部最多有多少比例算「固定条」（输入框 / 悬浮工具条）


def _gray(img: QtGui.QImage):
    """QImage -> 灰度 numpy 数组（去掉每行末尾的字节对齐填充）。"""
    import numpy as np
    g = img.convertToFormat(QtGui.QImage.Format.Format_Grayscale8)
    w, h, bpl = g.width(), g.height(), g.bytesPerLine()
    raw = bytes(g.constBits())
    if len(raw) < bpl * h or w <= 0 or h <= 0:
        return None
    return np.frombuffer(raw, dtype=np.uint8).reshape(h, bpl)[:, :w]


def _bands(h: int, win: int) -> list[int]:
    """三条横带的顶边：约 1/4、1/2、2/3 处，都让开上下边缘（固定条就在那）。"""
    out = []
    for frac in (0.28, 0.5, 0.68):
        y0 = int(h * frac) - win // 2
        out.append(max(2, min(y0, h - win - 2)))
    return out


def _match_at(prev, cur, y0: int, win: int, cols) -> tuple[int, float]:
    """在 prev 里给 cur[y0:y0+win] 找位置，返回 (偏移, 误差)。

    偏移为正 = 这段内容在 prev 里更靠下，也就是页面往上滚了；为负 = 用户滚回去了；
    0 = 两帧这一带一模一样。搜索半径受 MATCH_REACH 限制，超出就当「接不上」。
    """
    import numpy as np
    a = cur[y0:y0 + win][:, cols].astype(np.int16)
    same = prev[y0:y0 + win][:, cols].astype(np.int16)
    if float(np.abs(a - same).mean()) <= 1.2:
        return 0, 0.0
    h = prev.shape[0]
    # 至少留 1/4 屏的重叠才可信：只搭上几行就说是「同一段内容」纯属撞运气
    reach = min(MATCH_REACH, int(h * 0.75))
    best, best_err = 0, 1e9
    for off in range(1, reach + 1):
        for cand in (off, -off):
            y = y0 + cand
            if y < 0 or y + win > h:
                continue
            err = float(np.abs(a - prev[y:y + win][:, cols].astype(np.int16)).mean())
            if err < best_err:
                best_err, best = err, cand
                if err < 0.5:
                    return best, best_err
    return best, best_err


def _shift(prev, cur) -> int | None:
    """cur 相对 prev 的竖直位移（行）；0 = 没动，None = 完全接不上。

    正数是页面往上滚了（新内容在下面），负数是滚回去了。
    顶部固定条、底部悬浮输入框都不跟着滚，单窗口匹配容易被它们带偏，所以取三条横带
    （约 1/4、1/2、2/3 处，避开上下边缘）各自搜一遍，再按多数票决定位移。
    搜不到时把窗口缩小重搜：窗口越矮可搜的位移范围越大，应付「一步滚过头」的目标。
    """
    import numpy as np
    if prev is None or cur is None:
        return None
    h, w = cur.shape
    if h < 60:
        return None
    cols = (np.linspace(0, w - 1, MATCH_COLUMNS).astype(np.int32) if w > MATCH_COLUMNS
            else np.arange(w))
    for scale in (1.0, 0.5, 0.25):
        win = max(16, int(min(MATCH_WINDOW, max(16, h // 6)) * scale))
        if h < win * 2 + 4:
            continue
        votes: list[int | None] = []
        for y0 in _bands(h, win):
            dy, err = _match_at(prev, cur, y0, win, cols)
            votes.append(dy if err <= MATCH_TOLERANCE else None)
        good = [v for v in votes if v is not None]
        if not good:
            continue            # 三条带都没匹配上，换更小的窗口再搜
        if good.count(0) >= 2:
            return 0            # 两条以上判定「没动」才算停住
        moved = [v for v in good if v != 0]
        if not moved:
            return 0
        counts: dict[int, int] = {}
        for v in moved:
            counts[v] = counts.get(v, 0) + 1
        top = max(counts.values())
        cands = [v for v, c in counts.items() if c == top]
        # 平票时优先绝对值大的，再优先正值：宁可多裁一点，也不要漏内容
        return max(cands, key=lambda v: (abs(v), v))
    return None


def _frozen_bottom(prev, cur, limit: int) -> int:
    """帧底有多少行是不跟着滚的固定条（聊天输入框、悬浮工具条、播放控制栏）。

    逐行从底往上比，遇到第一处不一致就停。返回值只用来在拼接时「不重复贴这段」，
    并在最后补一次，所以宁少不多：少于 8 行当没有，超过 limit 也按 limit 截断。
    """
    import numpy as np
    if prev is None or cur is None:
        return 0
    h = min(prev.shape[0], cur.shape[0])
    limit = max(0, min(limit, h - 8))
    k = 0
    while k < limit:
        y = h - 1 - k
        if float(np.abs(prev[y].astype(np.int16) - cur[y].astype(np.int16)).mean()) > 0.6:
            break
        k += 1
    return k if k >= 8 else 0


class LongShotHud(QtWidgets.QWidget):
    """长截图进度小窗：贴在选区外面，不抢焦点，点「结束」立刻停止。"""

    def __init__(self, on_stop):
        super().__init__(None)
        self.on_stop = on_stop
        self.total = 0
        self.frames = 0
        self.setWindowFlags(QtCore.Qt.WindowType.FramelessWindowHint
                            | QtCore.Qt.WindowType.WindowStaysOnTopHint
                            | QtCore.Qt.WindowType.Tool
                            | QtCore.Qt.WindowType.WindowDoesNotAcceptFocus
                            | QtCore.Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(268, 56)
        self.setToolTip("长截图进行中：自己滚动页面，到想要的结尾点「结束」")

    def _stop_rect(self) -> QtCore.QRectF:
        return QtCore.QRectF(self.width() - 64, 15, 50, 26)

    def set_progress(self, total: int, frames: int):
        self.total = total
        self.frames = frames
        self.update()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QtGui.QPen(QtGui.QColor(18, 20, 26, 34), 1))
        p.setBrush(QtGui.QColor(250, 250, 253, 240))
        p.drawRoundedRect(r, 13, 13)
        p.setFont(ui_font(12))
        p.setPen(QtGui.QColor(26, 28, 34, 236))
        p.drawText(QtCore.QRectF(14, 8, 186, 18), QtCore.Qt.AlignmentFlag.AlignVCenter,
                   "长截图 · 自己滚动")
        p.setFont(ui_font(11, num=True))
        p.setPen(QtGui.QColor(26, 28, 34, 132))
        p.drawText(QtCore.QRectF(14, 29, 186, 18), QtCore.Qt.AlignmentFlag.AlignVCenter,
                   f"已拼 {self.total} px · {self.frames} 段")
        box = self._stop_rect()
        p.setPen(QtGui.QPen(QtGui.QColor(18, 20, 26, 40), 1))
        p.setBrush(QtGui.QColor(18, 20, 26, 18))
        p.drawRoundedRect(box, 8, 8)
        p.setFont(ui_font(11))
        p.setPen(QtGui.QColor(26, 28, 34, 236))
        p.drawText(box, QtCore.Qt.AlignmentFlag.AlignCenter, "结束")

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.MouseButton.LeftButton and \
                self._stop_rect().contains(e.position()):
            self.on_stop()

    def place(self, grect: QtCore.QRectF, screen: QtGui.QScreen):
        g = screen.geometry()
        w, h = self.width(), self.height()
        x = int(round(grect.center().x() - w / 2))
        x = min(max(x, g.left() + 6), g.right() - w - 6)
        y = int(round(grect.top() - h - 12))
        if y < g.top() + 6:
            y = int(round(grect.bottom() + 12))
        if y + h > g.bottom() - 6:
            y = g.bottom() - h - 6
        self.move(x, y)


class LongShot(QtCore.QObject):
    """一次长截图任务：HUD + 后台线程 + 结果交付。滚动完全交给用户。"""

    def __init__(self, service, rect: QtCore.QRect, geo: QtCore.QRectF, dpr: float):
        super().__init__()
        self.service = service
        self.rect = QtCore.QRect(rect)
        self.geo = QtCore.QRectF(geo)
        self.dpr = float(dpr or 1.0)
        self.stop_event = threading.Event()
        self.capped = False
        self.gapped = False         # 有一屏没接上（用户跳得太远 / 换了页面）
        self._cursor = QtGui.QCursor.pos()
        self._island = None
        self.hud = LongShotHud(self.stop)

    # -------------------------------------------------- 入口
    def start(self):
        scr = (QtGui.QGuiApplication.screenAt(self.geo.center().toPoint())
               or QtGui.QGuiApplication.primaryScreen())
        self.hud.place(self.geo, scr)
        self.hud.show()
        glass.exclude_from_capture(int(self.hud.winId()))
        # 岛要是正好压在选区上，会被逐帧抓进去、在拼接结果里重复出现。
        # 用和「不参与截图」同一套 WDA_EXCLUDEFROMCAPTURE 临时排除它，结束后 apply_capture_mode() 还原。
        # 不 hide()：一藏一显会把贴边状态和细边命中区一起打乱。
        isl = getattr(self.service.ctx, "island", None)
        if isl is not None:
            try:
                self._island = isl
                glass.exclude_from_capture(int(isl.winId()))
            except RuntimeError:
                self._island = None
        # 光标放进选区中间：滚轮消息按光标位置路由，用户直接滚就行，不用先找窗口
        QtGui.QCursor.setPos(self.geo.center().toPoint())
        threading.Thread(target=self._run, name="floatisle-longshot", daemon=True).start()

    def stop(self):
        self.stop_event.set()

    # -------------------------------------------------- 后台
    def _run(self):
        try:
            img = self._capture()
        except Exception as e:      # noqa: BLE001
            msg = str(e) or e.__class__.__name__
            ui(lambda: self._fail(msg))
            return
        ui(lambda: self._done(img))

    def _progress(self, total: int, frames: int):
        ui(lambda: self.hud.set_progress(total, frames))

    @staticmethod
    def _blit(dst: QtGui.QImage, src: QtGui.QImage, y_dst: int, y_src: int, rows: int):
        p = QtGui.QPainter(dst)
        p.drawImage(0, y_dst, src, 0, y_src, src.width(), rows)
        p.end()

    def _grow(self, acc: QtGui.QImage, need: int, w: int) -> QtGui.QImage:
        if acc.height() >= need:
            return acc
        cap = max(need, acc.height() * 2)
        bigger = QtGui.QImage(w, cap, QtGui.QImage.Format.Format_RGB32)
        bigger.fill(0)
        self._blit(bigger, acc, 0, 0, acc.height())
        return bigger

    def _capture(self) -> QtGui.QImage | None:
        r = self.rect
        w, h = r.width(), r.height()
        first = glass.grab_physical(r.x(), r.y(), w, h)
        if first is None or first.isNull():
            raise RuntimeError("抓屏失败（可能是受保护内容或显示驱动不支持）")
        acc = QtGui.QImage(w, h * 2, QtGui.QImage.Format.Format_RGB32)
        acc.fill(0)
        self._blit(acc, first, 0, 0, h)
        total = h
        added = 0
        k = 0                       # 帧底部那截不跟着滚的固定条（聊天输入框、悬浮工具条）
        prev, prev_g = first, _gray(first)
        self._progress(total, 0)
        gap_since = None            # 画面在变却接不上的起点
        idle_since = time.monotonic()
        while added < MAX_FRAMES:
            if self.stop_event.is_set():
                break
            if time.monotonic() - idle_since > IDLE_FINISH_S:
                break               # 一直没滚动，别留一个一直抓屏的线程
            time.sleep(POLL_S)
            frame = glass.grab_physical(r.x(), r.y(), w, h)
            if frame is None or frame.isNull():
                continue
            frame_g = _gray(frame)
            if frame_g is None:
                continue
            dy = _shift(prev_g, frame_g)
            if dy is None:
                # 可能是重绘中的半帧，也可能已经跳到没有重叠的位置：先宽限，再收工
                if gap_since is None:
                    gap_since = time.monotonic()
                elif time.monotonic() - gap_since >= GAP_GRACE_S:
                    self.gapped = True
                    break
                continue
            gap_since = None
            if dy < 0:
                if added == 0:
                    # 还没拼到任何东西就往上滚：把起点往上挪，让用户能从更靠前的一段开始
                    acc = QtGui.QImage(w, h * 2, QtGui.QImage.Format.Format_RGB32)
                    acc.fill(0)
                    self._blit(acc, frame, 0, 0, h)
                    total, k = h, 0
                    prev, prev_g = frame, frame_g
                    self._progress(total, 0)
                # 已经拼了东西再往上滚就不动结果：等他滚回来自然重合
                idle_since = time.monotonic()
                continue
            if dy == 0:
                continue            # 没动：手动模式下这是常态，继续等
            idle_since = time.monotonic()
            if not k and added == 0:
                # 只在第一次真正位移时认一次：认出来的高度决定整轮的行基准，中途改会错位
                k = _frozen_bottom(prev_g, frame_g, int(h * FROZEN_LIMIT))
                total = h - k
            usable = h - k
            if dy >= usable:
                self.gapped = True
                break               # 一步滚过一屏，接不上，别硬拼
            if total + dy > MAX_HEIGHT or (total + dy) * w > MAX_PIXELS:
                self.capped = True
                break
            acc = self._grow(acc, total + dy, w)
            self._blit(acc, frame, total, usable - dy, dy)
            total += dy
            added += 1
            prev, prev_g = frame, frame_g
            self._progress(total, added)
        if added and k > 0 and prev is not None:
            # 固定底栏只在最末尾出现一次，否则会在每一段接缝里重复一遍
            acc = self._grow(acc, total + k, w)
            self._blit(acc, prev, total, h - k, k)
            total += k
        if added == 0:
            return None
        return acc.copy(0, 0, w, total)

    # -------------------------------------------------- 收尾（主线程）
    def _release(self):
        try:
            QtGui.QCursor.setPos(self._cursor)
        except Exception:       # noqa: BLE001
            pass
        isl = self._island
        self._island = None
        if isl is not None:
            try:
                isl.apply_capture_mode()
            except RuntimeError:
                pass
        self.hud.hide()
        self.hud.deleteLater()

    def _done(self, img: QtGui.QImage | None):
        self._release()
        self.service.longshot_finished(self)
        if img is None or img.isNull():
            self.service.toast("没有拼到新内容",
                               "自己往下滚一点，两帧之间要有重叠才能接上")
            return
        self.service.deliver_long(img)
        if self.gapped:
            self.service.toast("有一屏没接上", f"已保存拼好的部分 {img.width()} × {img.height()}")
        elif self.capped:
            self.service.toast("长截图已到上限", f"{img.width()} × {img.height()}")

    def _fail(self, msg: str):
        self._release()
        self.service.longshot_finished(self)
        self.service.toast("长截图失败", msg)


def deliver(service, img: QtGui.QImage):
    """把拼好的长图交付出去：默认复制到剪贴板，关掉 auto_copy 就存 PNG。"""
    if img is None or img.isNull():
        return
    if cfg.get("snip.auto_copy", True):
        QtWidgets.QApplication.clipboard().setImage(img)
        service.toast("长截图已复制", f"{img.width()} × {img.height()}")
        return
    path = service.next_path()
    run_bg(save_png, img, str(path),
           on_done=lambda p: service.toast("长截图已保存", str(p)),
           on_error=lambda ex: service.toast("保存失败", str(ex)))


__all__ = ["LongShot", "LongShotHud", "deliver"]
