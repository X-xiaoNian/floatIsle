# -*- coding: utf-8 -*-
"""控制中心（音量 / 亮度 / WiFi / 蓝牙 / 外观 / 保持唤醒 / 快捷系统动作 / Clash Verge）与性能监控。"""
from __future__ import annotations

import ctypes
import os

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.bg import launch, run_bg
from ...core.config import cfg
from ..anim import clamp
from ..theme import G, THEME_NAMES, W, icon_font, theme, ui_font
from ..widgets import (Card, Hoverable, IconButton, Label, PillButton, Segmented, Slider, Sparkline,
                       Themed, Tile, fmt_bytes, hbox, painter, vbox)
from .base import Page

Qt = QtCore.Qt
MODES = [("rule", "规则"), ("global", "全局"), ("direct", "直连")]
MENU_ON = "#34c759"        # 菜单圆点「开 / 显示」：绿

# Win32 电源 / 唤醒常量
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002
_HWND_BROADCAST = 0xFFFF
_WM_SYSCOMMAND = 0x0112
_SC_MONITORPOWER = 0xF170

# 性能色板
_COL_CPU = "#4f8cff"
_COL_GPU = "#bf5af2"
_COL_MEM = "#30d158"
_COL_UP = "#ff9f0a"
_COL_DN = "#64d2ff"
_COL_WARN = "#ff9f0a"
_COL_CRIT = "#ff453a"

_THEME_LABELS = {k: name.replace("毛玻璃", "").replace("跟随背景自动", "跟随背景") for k, name in THEME_NAMES}


def short_node(name: str) -> str:
    """"JMS-1411881@c51s2.xxx:443" -> "c51s2"（@ 后面 5 个字符）。"""
    if "@" in name:
        return name.split("@", 1)[1][:5]
    return name


def _load_color(base: str | QtGui.QColor, pct: float | None) -> QtGui.QColor:
    """按负载百分比返回对应视觉色：常规用主色，>=75% 琥珀预警，>=90% 珊瑚红。"""
    if pct is None:
        return QtGui.QColor(base)
    if pct >= 90.0:
        return QtGui.QColor(_COL_CRIT)
    if pct >= 75.0:
        return QtGui.QColor(_COL_WARN)
    return QtGui.QColor(base)


def _set_keep_awake(on: bool) -> bool:
    """调用 Win32 SetThreadExecutionState 防止系统休眠 / 息屏。"""
    try:
        k32 = getattr(ctypes, "windll", None)
        if k32 is None:
            return False
        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED if on else 0)
        return bool(k32.kernel32.SetThreadExecutionState(flags))
    except Exception:  # noqa: BLE001
        return False


def _close_on_outside_click(m: QtWidgets.QMenu):
    """灵动岛不抢焦点，Qt 的"点外面关闭菜单"不会触发；这里轮询鼠标键，点到菜单外就关闭。"""
    u32 = ctypes.WinDLL("user32")
    st = {"armed": False}
    t = QtCore.QTimer(m)
    t.setInterval(25)

    def down() -> bool:
        return any(u32.GetAsyncKeyState(k) & 0x8000 for k in (0x01, 0x02, 0x04))

    def tick():
        if not m.isVisible():
            t.stop()
            return
        if not st["armed"]:
            st["armed"] = not down()          # 先等打开菜单的那次按键松开
            return
        if down():
            pos = QtGui.QCursor.pos()
            menus = [w for w in QtWidgets.QApplication.topLevelWidgets()
                     if isinstance(w, QtWidgets.QMenu) and w.isVisible()]
            if not any(w.geometry().contains(pos) for w in menus):
                m.close()
                t.stop()
    t.timeout.connect(tick)
    m.aboutToShow.connect(lambda: (st.update(armed=False), t.start()))
    m.aboutToHide.connect(t.stop)


def styled_menu(parent=None) -> QtWidgets.QMenu:
    m = QtWidgets.QMenu(parent)
    _close_on_outside_click(m)
    m.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    m.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    m.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint)
    bg, fg, sel = theme.menu_qss()
    # 可勾选项用圆点表示：绿 = 开，灰 = 关。原来 indicator 宽度被压成 0，
    # 菜单里根本看不出哪一项是勾上的（右键「显示页面」全靠这个）。
    # 注意尺寸和 border-radius 必须写在 :checked / :unchecked 里：只写在基规则
    # QMenu::indicator 上会被 Qt 忽略，圆点会画成方块。
    off = theme.qss_color(theme.text3(0.30))
    m.setStyleSheet(
        f"QMenu{{background:{bg};border-radius:14px;padding:6px;color:{fg};font-family:'HarmonyOS Sans','Microsoft YaHei UI';font-size:13px}}"
        f"QMenu::item{{padding:6px 22px 6px 14px;border-radius:9px}}"
        f"QMenu::item:selected{{background:{sel}}}"
        f"QMenu::item:disabled{{color:gray}}"
        "QMenu::separator{height:6px;background:transparent}"
        "QMenu::indicator{width:9px;height:9px;margin:0 7px 0 5px;background:transparent}"
        f"QMenu::indicator:checked{{width:9px;height:9px;border-radius:4px;background:{MENU_ON}}}"
        f"QMenu::indicator:unchecked{{width:9px;height:9px;border-radius:4px;background:{off}}}"
        "QMenu::indicator:disabled{background:transparent}")
    return m


# ======================================================================== 控制中心
class _QuickAction(Hoverable):
    """底栏快捷系统动作按钮：图标 + 文字，悬停轻浮胶囊底，按下微缩。"""

    def __init__(self, glyph: str, text: str, tooltip: str = "", parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.text = text
        self.setFixedHeight(34)
        if tooltip:
            self.setToolTip(tooltip)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(2, 1, -2, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        if self._hover.x > 0.01:
            bg = QtGui.QColor(theme.hover())
            bg.setAlphaF(bg.alphaF() * clamp(self._hover.x, 0.0, 1.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, 10, 10)
        p.setFont(icon_font(13))
        ifm = QtGui.QFontMetrics(p.font())
        iw = ifm.horizontalAdvance(self.glyph)
        tf = ui_font(12, W.Medium)
        tfm = QtGui.QFontMetrics(tf)
        tw = tfm.horizontalAdvance(self.text)
        gap = 6
        x0 = r.center().x() - (iw + gap + tw) * 0.5
        p.setPen(theme.text(0.88))
        p.drawText(QtCore.QRectF(x0, r.y(), iw + 2, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.glyph)
        p.setFont(tf)
        p.setPen(theme.text(0.92))
        p.drawText(QtCore.QRectF(x0 + iw + gap, r.y(), tw + 2, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text)


class _MiniToggle(Hoverable):
    """Clash 卡内的紧凑开关胶囊（替代原右栏的两个大磁贴，只在 Clash 运行时可见）。"""

    def __init__(self, glyph: str, text: str, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.text = text
        self.on = False
        self.enabled_ = True
        self.setFixedHeight(28)
        fm = QtGui.QFontMetrics(ui_font(11.5, W.Medium))
        self.setFixedWidth(fm.horizontalAdvance(text) + 38)

    def set_state(self, on: bool, sub: str = "", enabled: bool = True):
        self.on = bool(on)
        self.enabled_ = bool(enabled)
        if sub:
            self.setToolTip(f"{self.text}：{sub}")
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        bg = theme.on_color() if self.on else theme.card(1.1 + 0.5 * self._hover.x)
        p.setBrush(bg)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        fg = theme.on_fg() if self.on else theme.text(0.85 if self.enabled_ else 0.45)
        p.setFont(icon_font(12))
        p.setPen(fg)
        p.drawText(QtCore.QRectF(r.x() + 9, r.y(), 16, r.height()),
                   Qt.AlignmentFlag.AlignCenter, self.glyph)
        p.setFont(ui_font(11.5, W.Medium))
        p.drawText(QtCore.QRectF(r.x() + 27, r.y(), r.width() - 34, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text)


class _Hairline(QtWidgets.QWidget, Themed):
    """极淡竖向分隔线（用于快捷动作条）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(1, 18)
        self._hook_theme()

    def paintEvent(self, e):
        p = painter(self)
        p.fillRect(self.rect(), theme.text3(0.18))


class ControlsPage(Page):
    key, glyph, title = "ctl", G.SLIDERS, "控制"
    HEIGHT_BASE = 176
    HEIGHT_CLASH = 256
    height = HEIGHT_BASE

    def __init__(self, ctx):
        super().__init__(ctx)
        self._radio: dict = {}
        self._clash: dict = {}
        self._awake_on = False

        # ---- 左上：音量 + 亮度聚合卡片 ----
        self.vol = Slider(G.VOLUME, height=36)
        self.bri = Slider(G.SUN, height=36)
        self.vol.moved.connect(self._set_vol)
        self.vol.icon_clicked.connect(lambda: ctx.audio.toggle_mute())
        self.bri.moved.connect(lambda v: ctx.brightness.set(None, round(v * 100)))
        vol_cfg = IconButton(G.OPEN, 30, 12, "声音设置")
        vol_cfg.clicked.connect(lambda: self._open_settings("ms-settings:sound"))
        bri_cfg = IconButton(G.MONITOR, 30, 12, "显示设置")
        bri_cfg.clicked.connect(lambda: self._open_settings("ms-settings:display"))

        self.sliders_card = Card(radius=18)
        self.sliders_card.setFixedHeight(112)
        self.sliders_card.setLayout(vbox(
            hbox((self.vol, 1), vol_cfg, spacing=6),
            hbox((self.bri, 1), bri_cfg, spacing=6),
            spacing=10, margins=(12, 14, 10, 14),
        ))

        # ---- 右上：2x2 磁贴网格（WLAN / 蓝牙 / 外观 / 保持唤醒）----
        self.wifi = Tile(G.WIFI, "WLAN")
        self.bt = Tile(G.BT, "蓝牙")
        self.appearance = Tile(G.MOON, "外观")
        self.awake = Tile(G.BOLT, "保持唤醒")
        self.wifi.clicked.connect(lambda: self._toggle("wifi"))
        self.bt.clicked.connect(lambda: self._toggle("bt"))
        self.appearance.clicked.connect(self._toggle_appearance)
        self.awake.clicked.connect(self._toggle_awake)
        self._sync_appearance()
        self.awake.set_state(False, "已关闭")
        theme.changed.connect(self._sync_appearance)
        self.destroyed.connect(self._cleanup_awake)

        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for i, t in enumerate((self.wifi, self.bt, self.appearance, self.awake)):
            grid.addWidget(t, i // 2, i % 2)
        gw = QtWidgets.QWidget()
        gw.setLayout(grid)
        gw.setFixedSize(274, 112)

        top_row = hbox((self.sliders_card, 1), gw, spacing=10)

        # ---- 中间：代理卡片（Clash 满宽；v2rayN 左半 + 右半系统工具卡；未运行则零占位）----
        self.card = Card(radius=18)
        self.mode = Segmented([n for _, n in MODES])
        self.mode.setFixedWidth(156)
        self.mode.changed.connect(lambda i: ctx.clash.set_mode(MODES[i][0]))
        self.proxy = _MiniToggle(G.GLOBE, "系统代理")
        self.tun = _MiniToggle(G.BOLT, "TUN")
        # 取反以注册表为准（传 None），不用界面读数：界面最多落后一轮轮询，
        # 拿它取反会写出和真实状态相反的值，表现就是「点了没反应」。
        self.proxy.clicked.connect(lambda: ctx.clash.set_sysproxy())
        self.tun.clicked.connect(lambda: ctx.clash.set_tun(not self._clash.get("tun")))
        self.node = PillButton("节点", G.GLOBE, height=28)
        self.node.clicked.connect(self._node_menu)
        self.node.setMaximumWidth(175)
        self.speed = Label("", 11.5, level=2, num=True)
        self.clash_state = Label("Clash Verge", 13, W.DemiBold)
        self.open_proxy = IconButton(G.OPEN, 26, 12, "打开代理客户端")
        self.open_proxy.clicked.connect(lambda: ctx.clash.open_app())
        self.card.setLayout(vbox(
            hbox(self.clash_state, None, self.speed, self.open_proxy, spacing=6),
            hbox(self.mode, self.proxy, self.tun, None, self.node, spacing=6),
            spacing=6, margins=(14, 10, 10, 10),
        ))
        self.card.hide()

        # v2rayN 时的右半卡：高频系统工具（与左半 v2rayN 卡严格等高对齐）
        self.v2_side_card = Card(radius=18)
        mixer_btn = IconButton(G.VOLUME, 26, 12, "音量合成器")
        mixer_btn.clicked.connect(lambda: self._open_settings("ms-settings:apps-volume"))
        btn_taskmgr = PillButton("任务管理", G.PULSE, height=28)
        btn_term = PillButton("终端", G.TERMINAL, height=28)
        btn_calc = PillButton("计算器", G.APPS, height=28)
        btn_taskmgr.clicked.connect(lambda: self._launch_tool("taskmgr.exe"))
        btn_term.clicked.connect(self._open_terminal)
        btn_calc.clicked.connect(lambda: self._launch_tool("calc.exe"))
        self.v2_side_card.setLayout(vbox(
            hbox(Label("系统工具", 13, W.DemiBold), None, mixer_btn, spacing=6),
            hbox((btn_taskmgr, 1), (btn_term, 1), (btn_calc, 1), spacing=6),
            spacing=6, margins=(14, 10, 10, 10),
        ))
        self.v2_side_card.hide()

        self.mid_row = QtWidgets.QWidget()
        self.mid_row.setLayout(hbox((self.card, 1), (self.v2_side_card, 1), spacing=8))
        self.mid_row.hide()

        # ---- 底部：全宽快捷系统操作条 ----
        self.quick_bar = Card(radius=16)
        self.quick_bar.setFixedHeight(44)
        self.act_snip = _QuickAction(G.SNIP, "截图", "框选截图 / 贴图")
        self.act_screen = _QuickAction(G.MONITOR, "息屏", "立即关闭显示器")
        self.act_lock = _QuickAction(G.LOCK, "锁屏", "锁定 Windows 屏幕")
        self.act_sys = _QuickAction(G.GEAR, "系统设置", "打开 Windows 设置")
        self.act_snip.clicked.connect(self._run_snip)
        self.act_screen.clicked.connect(self._screen_off)
        self.act_lock.clicked.connect(self._lock_screen)
        self.act_sys.clicked.connect(lambda: self._open_settings("ms-settings:"))
        self.quick_bar.setLayout(hbox(
            (self.act_snip, 1), _Hairline(),
            (self.act_screen, 1), _Hairline(),
            (self.act_lock, 1), _Hairline(),
            (self.act_sys, 1),
            spacing=4, margins=(6, 5, 6, 5),
        ))

        self.setLayout(vbox(top_row, self.mid_row, self.quick_bar, None, spacing=8))

    # --- 动作 ---
    def _launch_tool(self, exe: str):
        launch(exe)
        if self.island:
            self.island.collapse()

    def _open_terminal(self):
        if not launch("wt.exe"):
            launch("powershell.exe")
        if self.island:
            self.island.collapse()

    def _open_settings(self, uri: str):
        try:
            os.startfile(uri)  # noqa: S606
        except Exception:  # noqa: BLE001
            pass
        if self.island:
            self.island.collapse()

    def _run_snip(self):
        actions = getattr(self.ctx, "actions", None)
        if actions is not None:
            actions.snip()

    def _screen_off(self):
        if self.island:
            self.island.collapse()

        def fire():
            try:
                u32 = getattr(ctypes, "windll", None)
                if u32 is not None:
                    u32.user32.PostMessageW(_HWND_BROADCAST, _WM_SYSCOMMAND, _SC_MONITORPOWER, 2)
            except Exception:  # noqa: BLE001
                pass

        # 延迟 220ms 再息屏，避免本次点击的鼠标松开事件立刻把屏幕唤醒
        QtCore.QTimer.singleShot(220, fire)

    def _lock_screen(self):
        if self.island:
            self.island.collapse()
        try:
            u32 = getattr(ctypes, "windll", None)
            if u32 is not None:
                u32.user32.LockWorkStation()
        except Exception:  # noqa: BLE001
            pass

    def _toggle_appearance(self):
        nxt = "light" if theme.dark else "dark"
        cfg.set("island.theme", nxt)
        theme.set_mode(nxt)
        self._sync_appearance()

    def _sync_appearance(self):
        mode = cfg.get("island.theme", theme.mode) or "auto"
        sub = _THEME_LABELS.get(mode, "深色" if theme.dark else "浅色")
        self.appearance.glyph = G.MOON if theme.dark else G.SUN
        self.appearance.set_state(bool(theme.dark), sub)

    def _toggle_awake(self):
        want = not self._awake_on
        _set_keep_awake(want)
        self._awake_on = want
        self.awake.set_state(want, "防息屏中" if want else "已关闭")
        if self.island:
            self.island.activity(
                {"glyph": G.BOLT, "title": "保持唤醒", "sub": "已开启防息屏" if want else "已恢复系统休眠"}, 2.0)

    def _cleanup_awake(self):
        if self._awake_on:
            _set_keep_awake(False)
            self._awake_on = False

    def _toggle(self, kind: str):
        """可用就切换开关；检测不到（台式机没蓝牙 / 驱动不支持）时打开对应的系统设置页。"""
        if not self._radio.get(f"{kind}_available", False):
            self._open_settings("ms-settings:" + ("bluetooth" if kind == "bt" else "network-wifi"))
            return
        if kind == "bt":
            self.ctx.radio.set_bluetooth(not self._radio.get("bt_on"))
        else:
            self.ctx.radio.set_wifi(not self._radio.get("wifi_on"))

    def _set_vol(self, v: float):
        a = self.ctx.audio
        a.set_volume(v)
        if v > 0.001 and a.muted():
            a.set_muted(False)          # 调大音量时顺便取消静音（否则看起来"没反应"）

    # --- 数据 ---
    def set_volume(self, v: float, muted: bool):
        self.vol.glyph = G.MUTE if muted else (G.VOLUME_LOW if v < 0.34 else G.VOLUME)
        self.vol.label = "静音" if muted else ""
        self.vol.set_value(v)

    def set_brightness(self, mons: list):
        if not mons:
            self.bri.label = "不支持"
            self.bri.update()
            return
        vals = [m.get("brightness") for m in mons if m.get("brightness") is not None]
        if vals:
            self.bri.label = ""
            self.bri.set_value(sum(vals) / len(vals) / 100)

    def set_radio(self, d: dict):
        self._radio = d
        self.wifi.set_state(bool(d.get("wifi_on")),
                            (d.get("wifi_ssid") or ("已开启" if d.get("wifi_on") else "已关闭"))
                            + (f" · {d['wifi_signal']}%" if d.get("wifi_signal") and d.get("wifi_ssid") else ""),
                            d.get("wifi_available", True))
        bt_ok = d.get("bt_available", True)
        self.bt.set_state(bool(d.get("bt_on")),
                          ("已开启" if d.get("bt_on") else "已关闭") if bt_ok else "未检测到 · 点击打开设置", bt_ok)

    def set_clash(self, d: dict):
        self._clash = d
        ok = bool(d.get("ok"))
        is_v2 = d.get("backend") == "v2rayn"
        # 只有检测到代理客户端（Clash Verge / v2rayN）在运行时才显示中间行，并同步自适应高度
        self.mid_row.setVisible(ok)
        self.card.setVisible(ok)
        self.v2_side_card.setVisible(ok and is_v2)
        self.set_height(self.HEIGHT_CLASH if ok else self.HEIGHT_BASE)
        self.mode.setVisible(ok and not is_v2)
        self.tun.setVisible(ok and not is_v2)
        port = d.get("port") or (10808 if is_v2 else 7897)
        self.proxy.set_state(bool(d.get("sysproxy")), f"127.0.0.1:{port}" if d.get("sysproxy") else "已关闭", ok)
        self.tun.set_state(bool(d.get("tun")), "已开启" if d.get("tun") else "已关闭", ok)
        if ok:
            if is_v2:
                self.clash_state.setText("v2rayN")
                tun_tag = "TUN · " if d.get("tun") else ""
                self.speed.setText(f"{tun_tag}:{port}")
                self.open_proxy.setToolTip("打开 v2rayN")
                self.node.setMaximumWidth(175)
                self.node.setToolTip("点击测试当前代理延迟")
            else:
                self.clash_state.setText("Clash Verge")
                self.speed.setText(f"↑ {fmt_bytes(d.get('up', 0), True)}   ↓ {fmt_bytes(d.get('down', 0), True)}")
                self.open_proxy.setToolTip("打开 Clash Verge")
                self.node.setMaximumWidth(175)
                self.node.setToolTip("切换节点 / 测速")
                keys = [k for k, _ in MODES]
                if d.get("mode") in keys:
                    self.mode.set_index(keys.index(d["mode"]))
            delay = d.get("delay")
            node = (d.get("node") or "—") if is_v2 else short_node(d.get("node") or "—")
            self.node.set_text(f"{node}" + (f"  {delay}ms" if delay else ""))
        else:
            self.clash_state.setText("代理未运行")
            self.speed.setText(d.get("error") or "")
            self.node.set_text("—")

    def _node_menu(self):
        d = self._clash
        if d.get("backend") == "v2rayn":
            node = d.get("node") or "v2rayN"
            self.node.set_text(f"{node}  测速中…")
            self.ctx.clash.test_delay(
                node,
                lambda ms: self.node.set_text(f"{node}  {ms}ms" if ms else f"{node}  超时"),
            )
            return
        nodes = d.get("nodes") or []
        if not nodes:
            return
        m = styled_menu(self)
        group = d.get("group")
        for n in nodes[:60]:
            a = m.addAction(("✓  " if n == d.get("node") else "    ") + short_node(n) + ("" if "@" not in n else f"    {n.split('@')[0]}"))
            a.triggered.connect(lambda _=False, n=n: self.ctx.clash.select(group, n))
        m.addSeparator()
        t = m.addAction("    测试当前节点延迟")
        t.triggered.connect(lambda: self.ctx.clash.test_delay(d.get("node"), lambda ms: self.node.set_text(
            f"{short_node(d.get('node') or '')}  {ms}ms" if ms else f"{short_node(d.get('node') or '')}  超时")))
        if self.island:
            self.island.locks.add("menu")
            m.aboutToHide.connect(lambda: self.island.locks.discard("menu"))
        m.popup(QtGui.QCursor.pos())

    def on_show(self):
        super().on_show()
        self._sync_appearance()
        self.ctx.brightness.refresh()
        self.ctx.radio.refresh()


# ======================================================================== 性能
class _StatusDot(QtWidgets.QWidget, Themed):
    """卡片标题前的彩色状态圆点。"""

    def __init__(self, color: str, size: int = 7, parent=None):
        super().__init__(parent)
        self.color = QtGui.QColor(color)
        self.setFixedSize(size + 2, size + 2)
        self._hook_theme()

    def set_color(self, color: QtGui.QColor):
        if color != self.color:
            self.color = QtGui.QColor(color)
            self.update()

    def paintEvent(self, e):
        p = painter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.color)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.drawEllipse(r)


class _MiniBar(QtWidgets.QWidget, Themed):
    """4px 细圆角负载进度条。"""

    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self.ratio = 0.0
        self.color = QtGui.QColor(color)
        self.setFixedHeight(4)
        self._hook_theme()

    def set_value(self, pct: float | None, color: QtGui.QColor | None = None):
        self.ratio = clamp((pct or 0.0) / 100.0, 0.0, 1.0)
        if color is not None:
            self.color = QtGui.QColor(color)
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        rad = r.height() / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(r, rad, rad)
        if self.ratio > 0.005:
            fw = max(r.height(), r.width() * self.ratio)
            p.setBrush(self.color)
            p.drawRoundedRect(QtCore.QRectF(r.x(), r.y(), fw, r.height()), rad, rad)


class Meter(Card):
    """单指标监控卡（CPU / GPU / 内存）：色点标题 + 副信息 + 大数字 + 细进度条 + 平滑曲线。"""

    def __init__(self, title: str, color: str, parent=None):
        super().__init__(parent, 18)
        self.base_color = QtGui.QColor(color)
        self.dot = _StatusDot(color)
        self.t = Label(title, 12, W.DemiBold, level=2)
        self.v = Label("--", 23, W.DemiBold, num=True)
        self.v.setFixedHeight(30)
        self.sub = Label("", 10.5, level=3, num=True, align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.bar = _MiniBar(color)
        self.spark = Sparkline(color=QtGui.QColor(color), fixed_max=100)
        self.spark.setFixedHeight(46)
        self.setLayout(vbox(
            hbox(self.dot, self.t, None, self.sub, spacing=5),
            self.v,
            self.bar,
            self.spark,
            spacing=4, margins=(12, 9, 12, 8),
        ))

    def set_metric(self, pct: float | None, values: list, sub: str = ""):
        col = _load_color(self.base_color, pct)
        self.dot.set_color(col)
        self.v.setText("--" if pct is None else f"{pct:.0f}%")
        self.v.set_color(col if (pct is not None and pct >= 75.0) else None)
        self.sub.setText(sub)
        self.bar.set_value(pct, col)
        self.spark.set_color(col)
        self.spark.set_values(values)


class _DualSparkline(QtWidgets.QWidget, Themed):
    """网络双曲线叠加图（下载青 + 上传琥珀），共享自动量程与极淡峰值标注。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dn: list[float] = []
        self.up: list[float] = []
        self.c_dn = QtGui.QColor(_COL_DN)
        self.c_up = QtGui.QColor(_COL_UP)
        self._hook_theme()

    def set_series(self, up: list, dn: list):
        self.up = [float(v) for v in up if v is not None]
        self.dn = [float(v) for v in dn if v is not None]
        self.update()

    def _draw_one(self, p: QtGui.QPainter, r: QtCore.QRectF, vals: list[float], hi: float,
                  col: QtGui.QColor, fill_alpha: int):
        if len(vals) < 2:
            return
        n = len(vals)
        pts = [QtCore.QPointF(r.x() + r.width() * i / (n - 1),
                              r.bottom() - clamp(v / hi, 0.0, 1.0) * r.height())
               for i, v in enumerate(vals)]
        path = Sparkline._build_path(pts, True)
        fill = QtGui.QPainterPath(path)
        fill.lineTo(pts[-1].x(), r.bottom())
        fill.lineTo(pts[0].x(), r.bottom())
        fill.closeSubpath()
        g = QtGui.QLinearGradient(0, r.top(), 0, r.bottom())
        c1, c2 = QtGui.QColor(col), QtGui.QColor(col)
        c1.setAlpha(fill_alpha)
        c2.setAlpha(0)
        g.setColorAt(0.0, c1)
        g.setColorAt(1.0, c2)
        p.fillPath(fill, g)
        p.setPen(QtGui.QPen(col, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
        last = pts[-1]
        halo = QtGui.QColor(col)
        halo.setAlpha(60)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(last, 4.0, 4.0)
        p.setBrush(col)
        p.drawEllipse(last, 2.0, 2.0)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(2, 6, -4, -3)
        if r.width() <= 2 or r.height() <= 2:
            return
        mid_y = r.bottom() - 0.5 * r.height()
        p.setPen(QtGui.QPen(theme.text3(0.18), 1, Qt.PenStyle.DashLine))
        p.drawLine(QtCore.QPointF(r.x(), mid_y), QtCore.QPointF(r.right(), mid_y))
        peak = max([1024.0] + self.dn + self.up)
        if len(self.dn) < 2 and len(self.up) < 2:
            p.setPen(QtGui.QPen(theme.text3(0.28), 1.2, Qt.PenStyle.DashLine))
            p.drawLine(QtCore.QPointF(r.x(), r.bottom() - 1), QtCore.QPointF(r.right(), r.bottom() - 1))
            return
        self._draw_one(p, r, self.dn, peak, self.c_dn, 62)
        self._draw_one(p, r, self.up, peak, self.c_up, 42)
        # 右上角极淡峰值标尺，让曲线幅度一目了然
        p.setFont(ui_font(9.5, W.Medium, num=True))
        p.setPen(theme.text3(0.72))
        p.drawText(QtCore.QRectF(r.x(), r.y() - 4, r.width() - 2, 14),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, fmt_bytes(peak, True))


class _ProcessList(QtWidgets.QWidget, Themed):
    """自绘进程占用排行（单次 paintEvent 画 4 行）：等宽像素对齐 + 比例背景条。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []
        self.sort_by = "cpu"
        self.setMinimumHeight(88)
        self._hook_theme()

    def set_rows(self, rows: list[dict], sort_by: str = "cpu"):
        self.rows = list(rows or [])[:4]
        self.sort_by = sort_by
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        if not self.rows:
            p.setFont(ui_font(11.5))
            p.setPen(theme.text3())
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "采样中…")
            return
        n = 4
        gap = 3.0
        rh = (r.height() - gap * (n - 1)) / n
        max_cpu = max(10.0, max((float(x.get("cpu") or 0.0) for x in self.rows), default=10.0))
        max_mem = max(1.0, max((float(x.get("mem") or 0.0) for x in self.rows), default=1.0))
        bar_col = QtGui.QColor(_COL_CPU if self.sort_by == "cpu" else _COL_MEM)
        bar_col.setAlpha(38 if theme.dark else 34)
        f_name = ui_font(11.5, W.Medium)
        f_num = ui_font(11, W.Medium, num=True)
        fm_name = QtGui.QFontMetrics(f_name)
        cpu_w, mem_w = 42.0, 54.0

        for i, row in enumerate(self.rows):
            y = r.y() + i * (rh + gap)
            rr = QtCore.QRectF(r.x(), y, r.width(), rh)
            val = float(row.get("cpu") or 0.0) if self.sort_by == "cpu" else float(row.get("mem") or 0.0)
            ratio = clamp(val / (max_cpu if self.sort_by == "cpu" else max_mem), 0.0, 1.0)
            if ratio > 0.02:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(bar_col)
                p.drawRoundedRect(QtCore.QRectF(rr.x(), rr.y(), max(6.0, rr.width() * ratio), rr.height()), 6, 6)
            name_w = max(20.0, rr.width() - cpu_w - mem_w - 14.0)
            name = str(row.get("name") or "").removesuffix(".exe")
            p.setFont(f_name)
            p.setPen(theme.text(0.92))
            p.drawText(QtCore.QRectF(rr.x() + 5, rr.y(), name_w, rr.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fm_name.elidedText(name, Qt.TextElideMode.ElideRight, int(name_w)))
            p.setFont(f_num)
            cpu_txt = f"{float(row.get('cpu') or 0.0):.1f}%"
            mem_txt = fmt_bytes(float(row.get("mem") or 0.0))
            p.setPen(theme.text() if self.sort_by == "cpu" else theme.text3())
            p.drawText(QtCore.QRectF(rr.right() - mem_w - cpu_w - 6, rr.y(), cpu_w, rr.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, cpu_txt)
            p.setPen(theme.text() if self.sort_by == "mem" else theme.text3())
            p.drawText(QtCore.QRectF(rr.right() - mem_w - 3, rr.y(), mem_w, rr.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, mem_txt)


class PerfPage(Page):
    key, glyph, title, height = "perf", G.PULSE, "性能", 304
    HIDE_STOP_MS = 12000

    def __init__(self, ctx):
        super().__init__(ctx)
        self._top_sort = "cpu"
        self._top_busy = False

        # ---- 顶排：CPU / GPU / 内存 三卡 ----
        self.cpu = Meter("CPU", _COL_CPU)
        self.gpu = Meter("GPU", _COL_GPU)
        self.mem = Meter("内存", _COL_MEM)

        # ---- 左下：网络双曲线 + 磁盘 I/O 独立底栏 ----
        self.net = Card(radius=18)
        self.net_up = Label("↑ 0 B/s", 11.5, W.Medium, num=True,
                            align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.net_dn = Label("↓ 0 B/s", 11.5, W.Medium, num=True,
                            align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.net_up.set_color(QtGui.QColor(_COL_UP))
        self.net_dn.set_color(QtGui.QColor(_COL_DN))
        self.net_spark = _DualSparkline()
        self.net_spark.setMinimumHeight(64)
        self.disk_r = Label("读 0 B/s", 11, level=2, num=True)
        self.disk_w = Label("写 0 B/s", 11, level=2, num=True)
        self.net.setLayout(vbox(
            hbox(Label("网络", 12, W.DemiBold, level=2), None, self.net_up, self.net_dn, spacing=10),
            (self.net_spark, 1),
            hbox(Label("磁盘", 11, W.DemiBold, level=3), _StatusDot(_COL_MEM, 5), self.disk_r,
                 _StatusDot(_COL_GPU, 5), self.disk_w, None, spacing=6),
            spacing=5, margins=(12, 9, 12, 8),
        ))

        # ---- 右下：占用最高（像素对齐自绘 + CPU/内存排序切换）----
        self.top_list = _ProcessList()
        self.top_mode = Segmented(["CPU", "内存"], height=22)
        self.top_mode.setFixedWidth(96)
        self.top_mode.changed.connect(self._on_sort_changed)
        topcard = Card(radius=18)
        topcard.setLayout(vbox(
            hbox(Label("占用最高", 12, W.DemiBold, level=2), None, self.top_mode, spacing=6),
            (self.top_list, 1),
            spacing=6, margins=(12, 8, 10, 8),
        ))

        self.setLayout(vbox(
            hbox(self.cpu, self.gpu, self.mem, spacing=8),
            hbox((self.net, 3), (topcard, 2), spacing=8),
            spacing=8,
        ))
        self.ttimer = QtCore.QTimer(self, interval=4000, timeout=self._top)
        # 切页动画约 260ms：错开动画窗口再启冷采样与进程遍历，避免 GIL 争抢造成切页掉帧
        self._start_timer = QtCore.QTimer(self, singleShot=True, interval=160, timeout=self._start_perf)
        self._top_delay = QtCore.QTimer(self, singleShot=True, interval=320, timeout=self._kick_top)
        # 离页后保活 12 秒再停线程与 PDH：短时间内来回切页零冷启动、零卡顿
        self._stop_timer = QtCore.QTimer(self, singleShot=True, interval=self.HIDE_STOP_MS, timeout=self._stop_perf)

    def _on_sort_changed(self, idx: int):
        self._top_sort = "mem" if idx == 1 else "cpu"
        self.top_list.set_rows(self.top_list.rows, self._top_sort)
        self._top()

    def set_data(self, d: dict):
        if not self.active:
            return
        h = d.get("history") or {}
        cpu = d.get("cpu")
        ncpu = d.get("cpu_count") or len(d.get("cpu_per_core") or [])
        self.cpu.set_metric(cpu, h.get("cpu") or [], f"{ncpu} 线程" if ncpu else "")
        g = d.get("gpu")
        gm = d.get("gpu_mem")
        g_sub = f"显存 {fmt_bytes(gm)}" if gm else ("" if g is not None else "等待采样…")
        self.gpu.set_metric(g, [x for x in (h.get("gpu") or []) if x is not None], g_sub)
        self.mem.set_metric(
            d.get("mem_pct"),
            h.get("mem") or [],
            f"{fmt_bytes(d.get('mem_used', 0))} / {fmt_bytes(d.get('mem_total', 0))}",
        )
        self.net_up.setText(f"↑ {fmt_bytes(d.get('net_up', 0), True)}")
        self.net_dn.setText(f"↓ {fmt_bytes(d.get('net_down', 0), True)}")
        self.net_spark.set_series(h.get("net_up") or [], h.get("net_down") or [])
        self.disk_r.setText(f"读 {fmt_bytes(d.get('disk_r', 0), True)}")
        self.disk_w.setText(f"写 {fmt_bytes(d.get('disk_w', 0), True)}")

    def _top(self):
        if self._top_busy or not self.active:
            return
        self._top_busy = True
        sort_by = self._top_sort

        def done(rows):
            self._top_busy = False
            if not self.active:
                return
            if rows:
                self.top_list.set_rows(rows, sort_by)
                # 冷启动首拍还没 CPU 增量：先展示内存排行，700ms 后补采一次真实 CPU%
                if sort_by == "cpu" and any(not r.get("primed", True) for r in rows):
                    QtCore.QTimer.singleShot(700, self._top)

        def fail(_ex):
            self._top_busy = False

        run_bg(self.ctx.perf.top_processes, 4, sort_by, on_done=done, on_error=fail)

    def _start_perf(self):
        if not self.active:
            return
        try:
            self.ctx.perf.start()
        except Exception:      # noqa: BLE001
            pass

    def _stop_perf(self):
        if self.active:
            return
        try:
            self.ctx.perf.stop()
        except Exception:      # noqa: BLE001
            pass

    def _kick_top(self):
        if not self.active:
            return
        self._top()
        self.ttimer.start()

    def on_show(self):
        super().on_show()
        self._stop_timer.stop()
        st = getattr(self.ctx.perf, "state", None)
        if st:
            self.set_data(st)
            self._start_perf()
        else:
            # 首次冷启动错开 160ms，让岛的弹簧展开动画先丝滑跑完
            self._start_timer.start()
        # 进程扫描延迟 320ms，彻底避开切页过渡帧
        self._top_delay.start()

    def on_hide(self):
        super().on_hide()
        self._start_timer.stop()
        self._top_delay.stop()
        self.ttimer.stop()
        self._top_busy = False
        if self.HIDE_STOP_MS > 0:
            self._stop_timer.start(self.HIDE_STOP_MS)
        else:
            self._stop_perf()
