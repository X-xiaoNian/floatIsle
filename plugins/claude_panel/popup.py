# -*- coding: utf-8 -*-
"""ClaudePopup：插件自建的顶层提醒浮窗（设计稿 §7.3 / §17.8）。

- 独立顶层 QWidget（非岛内页），紧凑卡片式，样式全走 floatisle.ui.theme 变量，
  跟随当前主题（8 套色板），不创建独立配色体系；
- 不抢焦点：WA_ShowWithoutActivating + Qt.Tool——浮窗出现/点击都不打断正在
  打字的前台应用（设计稿风险 3 的落地）；
- 多条事件不堆叠：单窗轮换队列，显示第 n/N 条，新高优先级事件更新当前内容；
- 关闭浮窗 ≠ 已读/已处理（§18.2），只是把这一条从轮换里移走；
- 出现/消失用 120ms 淡入淡出（Qt windowOpacity，无高频动画）。
"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from floatisle.ui.theme import G, W, theme
from floatisle.ui.widgets import IconButton, Label, PillButton, painter

Qt = QtCore.Qt

POPUP_W = 320
POPUP_QUEUE_MAX = 6
FADE_MS = 120
#: 无交互自动隐退：浮窗不是确认面板，留着只会挡桌面
POPUP_HOLD_S = 20.0

KIND_TITLE = {
    "waiting_permission": "等待权限确认",
    "waiting_input": "等待你输入",
    "waiting_elicitation": "等待你补充信息",
}


def _hbox(*items, spacing: int = 6) -> QtWidgets.QHBoxLayout:
    lay = QtWidgets.QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(0, 0, 0, 0)
    for it in items:
        if it is None:
            lay.addStretch(1)
        else:
            lay.addWidget(it)
    return lay


def _vbox(*items, spacing: int = 6) -> QtWidgets.QVBoxLayout:
    lay = QtWidgets.QVBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(0, 0, 0, 0)
    for it in items:
        lay.addWidget(it)
    return lay


class ClaudePopup(QtWidgets.QWidget):
    """单实例浮窗；信号携带当前展示的 payload（dict）。"""

    go_clicked = QtCore.Signal(dict)
    snooze_clicked = QtCore.Signal(dict)
    ignore_clicked = QtCore.Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._queue: list[dict] = []
        self._idx = -1
        self._alpha = 0.0
        self._target = 0.0
        self._fade = QtCore.QTimer(self, interval=16, timeout=self._fade_tick)
        self._hold = QtCore.QTimer(self, interval=int(POPUP_HOLD_S * 1000),
                                   timeout=self._hold_tick)

        self._badge = Label("", 10.5, W.Medium, level=3, num=True)
        self._kind = Label("", 12.0, W.DemiBold)
        self._title = Label("", 13.5, W.DemiBold)
        self._cwd = Label("", 10.5, level=3)
        self._msg = Label("", 11.5, level=2, wrap=True)
        self._prev = IconButton(G.PREV, 26, 11, "上一条")
        self._next = IconButton(G.NEXT, 26, 11, "下一条")
        self._close = IconButton(G.CLOSE, 26, 11, "关闭（不改变已读状态）")
        self._prev.clicked.connect(lambda: self._cycle(-1))
        self._next.clicked.connect(lambda: self._cycle(1))
        self._close.clicked.connect(self.dismiss)
        self._go = PillButton("去处理", G.OPEN, primary=True)
        self._later = PillButton("稍后提醒")
        self._ignore = PillButton("忽略")
        self._go.clicked.connect(lambda: self._emit(self.go_clicked))
        self._later.clicked.connect(lambda: self._emit(self.snooze_clicked))
        self._ignore.clicked.connect(lambda: self._emit(self.ignore_clicked))

        head = QtWidgets.QWidget()
        head.setLayout(_hbox(self._badge, self._kind, None, self._prev, self._next,
                             self._close, spacing=4))
        self._head = head
        actions = QtWidgets.QWidget()
        actions.setLayout(_hbox(self._go, self._later, self._ignore, None, spacing=6))
        self._actions = actions
        rows = _vbox(head, self._title, self._cwd, self._msg, actions, spacing=6)
        rows.setContentsMargins(14, 10, 14, 12)
        self.setLayout(rows)
        self.setFixedWidth(POPUP_W)
        self.setMinimumHeight(96)

    # ------------------------------------------------------------ 队列
    def push(self, payload: dict) -> None:
        """进队并展示。队列封顶丢最旧；可见时新高优先级直接顶到当前。"""
        eid = payload.get("event_id")
        if eid and any(p.get("event_id") == eid for p in self._queue):
            return
        self._queue.append(payload)
        if len(self._queue) > POPUP_QUEUE_MAX:
            self._queue = self._queue[-POPUP_QUEUE_MAX:]
            if self._idx >= len(self._queue):
                self._idx = len(self._queue) - 1
        if not self.isVisible() or self._idx < 0:
            self._idx = len(self._queue) - 1
        elif payload.get("priority", 0) > self._current().get("priority", 0):
            self._idx = len(self._queue) - 1          # 新高优先级顶到当前
        self._show_current()

    def dismiss(self) -> None:
        """关闭当前条（不改变事件处理状态）；队列空了整窗隐退。"""
        if 0 <= self._idx < len(self._queue):
            self._queue.pop(self._idx)
        if not self._queue:
            self._idx = -1
            self._hide()
            return
        self._idx = min(max(0, self._idx), len(self._queue) - 1)
        self._show_current()

    def _cycle(self, step: int) -> None:
        if not self._queue:
            return
        self._idx = (self._idx + step) % len(self._queue)
        self._show_current()

    def _current(self) -> dict:
        if 0 <= self._idx < len(self._queue):
            return self._queue[self._idx]
        return {}

    def _emit(self, signal) -> None:
        cur = self._current()
        if cur:
            signal.emit(cur)

    # ------------------------------------------------------------ 显示
    def _show_current(self) -> None:
        cur = self._current()
        if not cur:
            self._hide()
            return
        kind = cur.get("kind") or ""
        self._kind.setText(KIND_TITLE.get(kind, "Claude Code 通知"))
        self._kind.set_color(theme.up() if kind == "waiting_permission" else None)
        self._title.setText(cur.get("title") or "未命名会话")
        self._cwd.setText(cur.get("cwd_tail") or "工作目录未知")
        msg = cur.get("message") or ""
        self._msg.setText(msg if msg else "（无摘要）")
        n = len(self._queue)
        self._badge.setText("%d/%d" % (self._idx + 1, n) if n > 1 else "")
        self._adjust_height()
        if not self.isVisible():
            self._place()
            self._alpha = 0.0
            self.setWindowOpacity(0.0)
            self.show()
        self._target = 1.0
        if not self._fade.isActive():
            self._fade.start()
        self._hold.start()                      # 重新计时
        self.update()

    def _adjust_height(self) -> None:
        """高度按真实内容求和（子件 sizeHint + 换行摘要的 heightForWidth）。

        早期公式 88+msg 低估约 42px 会裁掉按钮行——改成逐行求和，不再靠魔法数。
        """
        msg_h = self._msg.heightForWidth(POPUP_W - 28) if self._msg.wrap else 18
        h = (22 + self._head.sizeHint().height() + self._title.sizeHint().height()
             + self._cwd.sizeHint().height() + max(18, msg_h)
             + self._actions.sizeHint().height() + 24)
        self.setFixedHeight(max(96, h))

    def _place(self) -> None:
        """主屏右下角（任务栏之上），不越界。"""
        screen = QtWidgets.QApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1280, 800)
        self.adjustSize()
        x = geo.right() - self.width() - 20
        y = geo.bottom() - self.height() - 20
        self.move(max(geo.left() + 8, x), max(geo.top() + 8, y))

    def _hide(self) -> None:
        self._target = 0.0
        if not self._fade.isActive():
            self._fade.start()
        self._hold.stop()

    def _hold_tick(self) -> None:
        """静置超时自动隐退；不删事件，解除后页面仍可查看（§7.3）。"""
        self._queue = []
        self._idx = -1
        self._hide()

    def _fade_tick(self) -> None:
        step = 16.0 / FADE_MS
        self._alpha += step if self._target > self._alpha else -step
        self._alpha = max(0.0, min(1.0, self._alpha))
        self.setWindowOpacity(self._alpha)
        if self._alpha <= 0.0 and self._target == 0.0:
            self.hide()
            self._fade.stop()
        elif self._alpha >= 1.0 and self._target == 1.0:
            self._fade.stop()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, e) -> None:
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -1.5, -1.5)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.96))
        p.drawRoundedRect(r, 16, 16)
        p.setPen(QtGui.QPen(theme.rim_top(), 1))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 16, 16)

    def closeEvent(self, e) -> None:
        self._fade.stop()
        self._hold.stop()
        e.accept()
