# -*- coding: utf-8 -*-
"""浮屿 FloatIsle 入口：创建服务、页面、灵动岛，把信号连成"活动"提示。"""
from __future__ import annotations

import os
import sys
import time
import traceback
import winreg
from types import SimpleNamespace

from PySide6 import QtCore, QtGui, QtWidgets

from .core import bg
from .core.config import CONFIG_PATH, DATA_DIR, ROOT, cfg, expand

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class Actions(QtCore.QObject):
    """跨页面的动作（热键 / 快捷按钮共用）。"""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._trans_req = -1
        self._trans_show_page = False

    def translate_clipboard(self, show_page: bool = False):
        text = QtGui.QGuiApplication.clipboard().text().strip()
        if not text:
            self.ctx.island.activity({"glyph": _G().TRANSLATE, "title": "剪贴板里没有文字"}, 2.0)
            return
        self.translate_text(text, show_page)

    def translate_text(self, text: str, show_page: bool = False):
        from .ui.theme import G
        text = text.strip()[:4000]
        if not text:
            return
        rid = self.ctx.translate.translate(text)
        self._trans_req = rid
        self._trans_show_page = show_page
        self.ctx.pages["trans"].start(text, rid)
        isl = self.ctx.island
        if show_page:
            isl.expand("trans")
        elif not isl.expanded:
            isl.activity({"glyph": G.TRANSLATE, "title": "翻译中…", "sub": text[:30]}, 20)

    def on_translated(self, rid: int, out: str):
        from .ui.theme import G
        isl = self.ctx.island
        if rid != self._trans_req or isl.expanded:
            return
        first = " ".join(out.split())
        isl.activity({"glyph": G.TRANSLATE, "title": first[:60], "sub": ""}, min(12.0, 3.5 + len(first) * 0.12))

    def on_trans_failed(self, rid: int, err: str):
        from .ui.theme import G
        if rid == self._trans_req and not self.ctx.island.expanded:
            self.ctx.island.activity({"glyph": G.TRANSLATE, "title": "翻译失败", "sub": err}, 4)

    # ---------------- 识别 ----------------
    def ocr_translate(self, img):
        """截图工具条与拖入图片共用的那条路：识别 → 翻译。"""
        from .ui.theme import G
        from .core import ocr
        from .core.bg import run_bg

        isl = self.ctx.island
        if not ocr.available():
            if isl is not None:
                isl.activity({"glyph": G.IMAGE, "title": "这台机器没有可用的识别语言"}, 3.0)
            return
        if isl is not None:
            isl.activity({"glyph": G.IMAGE, "title": "识别中…"}, 20)

        def done(text: str):
            text = (text or "").strip()
            if not text:
                if isl is not None:
                    isl.activity({"glyph": G.IMAGE, "title": "没有识别到文字"}, 2.4)
                return
            self.translate_text(text)

        def failed(ex):
            if isl is not None:
                isl.activity({"glyph": G.IMAGE, "title": "识别失败", "sub": str(ex)}, 3.0)

        run_bg(ocr.recognize, img, on_done=done, on_error=failed)

    # ---------------- 截图 / 贴图 ----------------
    def _snip(self):
        """懒加载：不用截图的用户永远不会导入这个包。"""
        from .snip.service import SnipService
        s = getattr(self.ctx, "snip", None)
        if s is None:
            s = SnipService(self.ctx)
            self.ctx.snip = s
        return s

    def snip(self):
        try:
            self._snip().start()
        except Exception:      # noqa: BLE001
            traceback.print_exc()

    def snip_hotkey(self):
        try:
            self._snip().ask_hotkey()
        except Exception:      # noqa: BLE001
            traceback.print_exc()

    def pin_clip(self, item: dict):
        """把剪贴板里的一条内容钉到屏幕上（剪贴板页那个图钉按钮走这里）。"""
        try:
            self._snip().pin_clip(item)
        except Exception:      # noqa: BLE001
            traceback.print_exc()


def _G():
    from .ui.theme import G
    return G


def _registered_autostart() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, "floatisle")[0]
    except OSError:
        return ""


def autostart_enabled() -> bool:
    return _registered_autostart().casefold() == _autostart_cmd().casefold()


def _is_gui_exe(path) -> bool:
    """读 PE 头的 Subsystem 字段：2 = 窗口程序（不弹控制台），3 = 控制台程序。"""
    try:
        with open(path, "rb") as f:
            f.seek(0x3C)
            pe = int.from_bytes(f.read(4), "little")
            f.seek(pe + 0x5C)
            return int.from_bytes(f.read(2), "little") == 2
    except OSError:
        return False


def _autostart_cmd() -> str:
    """优先用不弹控制台的 pythonw.exe 直接启动，省掉 wscript/vbs 这层
    （WSH 可能被组策略或安全软件拦下，vbs 也更容易被误报）。"""
    for pyw in (ROOT / "runtime" / "pythonw.exe", ROOT / ".venv" / "Scripts" / "pythonw.exe"):
        if pyw.is_file() and _is_gui_exe(pyw):
            return f'"{pyw}" -B "{ROOT / "run.pyw"}"'
    wscript = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wscript.exe")
    return f'"{wscript}" "{ROOT / "floatisle.vbs"}"'


def fix_autostart():
    """旧版本直接用 .venv/Scripts/pythonw.exe 自启：在 uv 创建的环境里会弹出终端窗口，
    关掉窗口灵动岛也会退出。检测到旧的命令就改成通过 floatisle.vbs 启动。"""
    cur = _registered_autostart().casefold()
    old_python = str(ROOT / ".venv" / "Scripts" / "pythonw.exe").casefold()
    if old_python in cur and str(ROOT / "run.pyw").casefold() in cur:
        if set_autostart(True):
            cfg.set("island.autostart", True)


def _log(fn: str, text: str) -> None:
    """把自启相关的事实写进会话日志（crash 模块可能没装好，静默放弃）。"""
    try:
        from .core import crash
        getattr(crash, fn)(text)
    except Exception:  # noqa: BLE001
        pass


def set_autostart(on: bool) -> bool:
    """写/删 HKCU\\…\\Run，写完立刻读回校验。返回是否真的生效。
    （旧实现在删除时先判断 autostart_enabled()，一旦注册表里是旧命令就永远删不掉。）"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, "floatisle", 0, winreg.REG_SZ, _autostart_cmd())
            else:
                try:
                    winreg.DeleteValue(k, "floatisle")
                except OSError:
                    pass
    except OSError as e:
        _log("warn", f"写注册表自启失败：{e}")
        return False
    want = _autostart_cmd().casefold() if on else ""
    now = _registered_autostart().casefold()
    ok = now == want
    if ok:
        _log("note", f"开机自启已{'写入' if on else '移除'}：{_autostart_cmd() if on else '(空)'}")
    else:
        _log("warn", f"自启写入后读回不一致：期望 {want!r}，实际 {now!r}")
    return ok


def autostart_wanted() -> bool:
    try:
        return bool(cfg.get("island.autostart", False))
    except Exception:  # noqa: BLE001
        return False


def sync_autostart() -> None:
    """启动时把 config 与注册表对齐。
    - 只在 config 说"要开"时补写；不会再因为注册表里有值就擅自打开用户没要的自启。
    - 写入失败就把 config 改回 False，避免开关假装是开的。"""
    reg = _registered_autostart()
    want = autostart_wanted()
    if want and not autostart_enabled():
        if not set_autostart(True):
            cfg.set("island.autostart", False)
            want = False
    _log("note", f"开机自启：config={want} 注册表={reg or '(空)'} 命令={_autostart_cmd()}")


def main():
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
    app = QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("floatisle")
    app.setApplicationDisplayName("浮屿 FloatIsle")
    try:
        from .core import crash
        crash.attach_app(app)
    except Exception:  # noqa: BLE001
        pass
    bg.init()

    lock = QtCore.QLockFile(str(DATA_DIR / "floatisle.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        print("浮屿已在运行")
        return 0
    fix_autostart()
    sync_autostart()

    from .services.audio import AudioService, BrightnessService
    from .services.clash import ClashService
    from .services.clipboard import ClipboardService
    from .services.mailcheck import MailCheckService
    from .services.media import MediaService
    from .services.notify import NotifyService
    from .services.stocks import StockService
    from .services.system import PerfService, RadioService, WindowService
    from .services.lyrics import LyricsService
    from .services.translate import TranslateService
    from .services.weather import WeatherService, weather_glyph
    from .ui.island import Island
    from .ui.living import Living, apply_living_cfg, dominant_color
    from .ui.pages.home import HomePage, MessagesPage
    from .ui.pages.info import StocksPage, WeatherPage
    from .ui.pages.system import ControlsPage, PerfPage, styled_menu
    from .ui.pages.settings import SettingsPage
    from .ui.pages.tools import ClipboardPage, TranslatePage
    # Agent 页已轻拆为插件 plugins/agent_page/（2026-12-10）：经 PluginManager
    # 的 load_enabled 拼进 pages，导航栏 / 隐藏页过滤与内建页走同一条路。
    from .ui.theme import KIND_COLORS, THEME_NAMES, G, theme
    from .ui.widgets import glyph_pixmap

    theme.set_mode(cfg.get("island.theme", "auto"))

    def apply_tooltip_style():
        """QToolTip 是独立顶层窗口，父控件的 QSS 传不到它；只在 app 级兜一层，
        否则深色主题下会退回到系统默认的黑底黑字。
        （带选择器，不会波及其它控件。）"""
        app.setStyleSheet(theme.tooltip_qss())

    apply_tooltip_style()
    theme.changed.connect(apply_tooltip_style)
    ctx = SimpleNamespace()
    ctx.media = MediaService()
    ctx.audio = AudioService()
    ctx.brightness = BrightnessService()
    ctx.radio = RadioService()
    ctx.windows = WindowService()
    ctx.perf = PerfService()
    ctx.notify = NotifyService()
    ctx.stocks = StockService()
    ctx.weather = WeatherService()
    ctx.clash = ClashService()
    ctx.translate = TranslateService()
    ctx.lyrics = LyricsService()
    ctx.clipboard = ClipboardService()
    ctx.mailcheck = MailCheckService()
    from .services.feishu import FeishuService
    ctx.feishu = FeishuService(ctx)
    from .services.feishu_calendar import FeishuCalendar
    ctx.feishu_calendar = FeishuCalendar(ctx.feishu)
    from .live.service import LiveService
    ctx.live = LiveService()
    from .learn.service import LearnService
    ctx.learn = LearnService()
    ctx.actions = Actions(ctx)
    ctx.notify.opener = lambda path: ctx.windows.open_or_focus(path)
    ctx.notify.summoner = lambda exe: ctx.windows.summon(exe)
    ctx.windows.notice.connect(lambda t: ctx.island and ctx.island.activity({"glyph": _G().MESSAGE, "title": t}, 5.0))
    ctx.island = None

    # 插件管理器必须先于页面构造：SettingsPage.__init__ 建插件卡时就要读
    # ctx.plugins，此前「先页面后管理器」的顺序让卡片永远显示「插件管理器未就绪」、
    # 开关根本出不来（2026-12-10 用户实测）。load_enabled 仍留在 pages 之后：
    # existing_keys 要拿全部内建页的 key 才能挡住撞车。
    from .core.plugin import PluginManager
    ctx.plugins = PluginManager(ctx)

    pages = [HomePage(ctx), MessagesPage(ctx), StocksPage(ctx), WeatherPage(ctx), ControlsPage(ctx),
             PerfPage(ctx), ClipboardPage(ctx), TranslatePage(ctx),
             SettingsPage(ctx)]

    # 插件一阶段（docs/plugins/phase1-implementation.md）：在 Island 构造前拼进
    # pages，导航栏 / hidden_pages 过滤 / 右键菜单全部自动。此时服务已全部就绪，
    # 插件页的 setup(ctx) 拿得到全套；坏插件在管理器里逐个隔离。
    pages = pages + ctx.plugins.load_enabled(existing_keys={p.key for p in pages})
    ctx.pages = {p.key: p for p in pages}
    P = ctx.pages

    def peak():
        try:
            return ctx.audio.peak()
        except Exception:  # noqa: BLE001
            return 0.0

    island = Island(pages, peak_fn=peak, living=Living(ctx.windows))
    ctx.island = island
    ctx.living = island.living
    compact = island.compact

    # ---------------- 休息教练：连续工作过久提醒起来走走 ----------------
    from .ui.rest import RestCoach

    ctx.rest = RestCoach(living=island.living, face=compact.pet, island=island)

    # ---------------- 生命感：LifeCore 内核的宿主（事实 → 情绪 → 表情小变化） ----------------
    # 默认关（island.living.life.enabled）；开关与说明见设置页「活岛效果」卡。
    from .ui.life_host import LifeHost

    ctx.life_host = LifeHost(living=island.living, face=compact.pet,
                             home_face=P["home"].pet.face, island=island)

    # ---------------- 可吞噬（阶段 B）：被吞的东西就地摊在胶囊上 ----------------
    from .ui.absorb import Absorb

    absorb = Absorb(ctx)
    absorb.attach(island, island.living)
    island.absorb = absorb
    ctx.absorb = absorb

    # ---------------- 拖拽（剪贴板吸入） ----------------
    # 不用 QDrag：OLE 落到分层窗口上不可靠。这里用普通鼠标事件 + 幽灵，
    # 落点统一走 on_drop，见 ui/dragghost.py 的模块说明。
    from .ui import dragghost
    from .ui.absorb import payload_for_clip

    def drop_absorb(payload: dict, gp: QtCore.QPoint) -> bool:
        """剪贴板条目拖到岛上：松开处命中岛本体才吞。"""
        item = (payload or {}).get("item") or {}
        if not island.accepts_drop(gp):
            return False
        plug = payload_for_clip(item)
        if plug is None:
            absorb.reject("这条吞不了")
            return False
        return bool(absorb.absorb(plug))

    def on_drop(payload: dict, mode: str, gp: QtCore.QPoint) -> bool:
        return drop_absorb(payload, gp)

    def drag_begin():
        """起手：岛先别收。

        剪贴板页就在展开的岛里，拖出去的那一瞬间如果收起，面板会在手底下消失，
        用户会以为「拖没了」。落点判定 `_inside()` 在展开态覆盖整块面板，
        拖回来落在面板上同样算吞（见 island.accepts_drop）。
        """
        island.locks.add("pin")

    def drag_finish():
        island.locks.discard("pin")

    dragghost.session().bind(on_drop=on_drop, on_begin=drag_begin, on_finish=drag_finish)

    # ---------------- 媒体 ----------------
    media_st = {"key": None, "lyr": None, "prev_view": None, "playing": False}
    back_timer = QtCore.QTimer(app, singleShot=True, interval=8000)

    def update_lyrics(m):
        k = ctx.lyrics.key(m) if m.get("title") else None
        if k != media_st["lyr"]:
            media_st["lyr"] = k
            compact.set_lyrics(None)
        if k:
            lyr = ctx.lyrics.get(m)
            if lyr is not None and compact.lyrics is not lyr:
                compact.set_lyrics(lyr)

    def on_lyrics_ready(k):
        if k == media_st["lyr"]:
            update_lyrics(compact.media)
            island._kick()
    ctx.lyrics.ready.connect(on_lyrics_ready)

    def back_to_view():
        # 暂停一段时间后回到原来的收起视图（时间天气 / 小形象）
        if not compact.playing() and media_st["prev_view"] and compact.view == "music":
            compact.set_view(media_st["prev_view"])
            island._kick()
        media_st["prev_view"] = None
    back_timer.timeout.connect(back_to_view)

    def on_media(m):
        compact.set_media(m)
        P["home"].media.set_media(m)
        update_lyrics(m)
        playing = bool(m.get("playing") and m.get("title"))
        key = (m.get("app_id"), m.get("title"), m.get("artist"))
        if cfg.get("media.auto_show", True):
            if playing and (not media_st["playing"] or key != media_st["key"]):
                back_timer.stop()
                if compact.view in ("clock", "pet"):
                    media_st["prev_view"] = compact.view
                    compact.set_view("music")
            elif not playing and media_st["playing"] and media_st["prev_view"]:
                back_timer.start()
        media_st["playing"], media_st["key"] = playing, key
        island._kick()
    ctx.media.changed.connect(on_media)

    def on_cover(img):
        compact.set_cover(img)
        P["home"].media.set_cover(img)
        # 活岛：从封面取一个主色给毛玻璃染色（纯本地采样，不引图像库）
        if island.living is not None:
            island.living.media_tint(dominant_color(img) if img else None)
        island._kick()
    ctx.media.cover_changed.connect(on_cover)

    # ---------------- 音量（外部改动也弹出提示，像手机一样） ----------------
    vol_state = {"init": True, "last": None}

    def on_volume(v, muted):
        P["ctl"].set_volume(v, muted)
        P["home"].set_muted(muted)
        key = (round(v, 3), muted)
        if vol_state["init"]:
            vol_state["init"] = False
        elif key != vol_state["last"] and not island.expanded:
            act = {"type": "volume", "glyph": G.MUTE if muted else G.VOLUME, "value": v, "muted": muted}
            if compact.activity and compact.activity.get("type") == "volume":
                compact.update_activity(**act, until=time.monotonic() + 1.8)
            else:
                island.activity(act, 1.8)
            island._kick()
        vol_state["last"] = key
    ctx.audio.volume_changed.connect(on_volume)
    compact.set_view(cfg.get("island.compact_view", "clock"))

    def on_wheel(d):
        v = compact.cycle_view(d)
        cfg.set("island.compact_view", v)
        island._kick()
    island.wheel_compact.connect(on_wheel)
    ctx.brightness.changed.connect(P["ctl"].set_brightness)
    ctx.radio.changed.connect(P["ctl"].set_radio)
    ctx.perf.updated.connect(P["perf"].set_data)

    # ---------------- Clash ----------------
    clash_state = {"mode": None}

    def on_clash(d):
        P["ctl"].set_clash(d)
        m = d.get("mode")
        if d.get("ok") and clash_state["mode"] and m != clash_state["mode"] and not island.expanded:
            names = {"rule": "规则模式", "global": "全局模式", "direct": "直连模式"}
            island.activity({"glyph": G.GLOBE, "title": "Clash", "sub": names.get(m, m)}, 2.2)
        if d.get("ok"):
            clash_state["mode"] = m
    ctx.clash.updated.connect(on_clash)

    def on_clash_notice(text: str):
        island.activity({"glyph": G.GLOBE, "title": "系统代理", "sub": text}, 3.0)

    # 这条提示可能来自轮询线程，统一挪回主线程再碰界面
    ctx.clash.notice.connect(lambda t: bg.ui(lambda: on_clash_notice(t)))


    # ---------------- 消息提醒 ----------------
    def on_notified(n):
        kind = n.get("kind", "other")
        if n.get("silent"):
            # 去重时的替换事件：只刷新列表，不再弹一次气泡
            if P["msg"].active:
                P["msg"].refresh()
            return
        glyph = {"mail": G.MAIL, "qq": G.CHAT, "wechat": G.MESSAGE,
                 "feishu": G.SEND}.get(kind, G.BELL)
        if kind == "mail":
            sub = n.get("subject") or "新邮件"
        elif kind == "feishu":
            # 「飞书」是标题，气泡副标题要能看出谁在哪个会话里说了什么
            who, txt = n.get("sender") or "", n.get("body") or ""
            where = n.get("chat_name") or ("单聊" if n.get("p2p") else "")
            if where and where == who:
                # 单聊的会话名就是对方，别拼成「X · X」
                where = ""
            head = f"{where} · {who}" if where and who else (who or where)
            sub = f"{head}: {txt}" if head and txt else (txt or head or "新消息")
        else:
            sub = n.get("body") or n.get("sender") or "新消息"
        compact.pet.react("surprise")
        P["home"].pet.face.react("surprise")
        # 活岛阶段 A：新消息鼓起回弹 + 来源色光波双拍脉冲（细边态临时探出展示气泡）
        msg_col = KIND_COLORS.get(kind, KIND_COLORS["other"])
        if island.living is not None:
            island.living.bump()
        island.pulse_message(msg_col)
        island.activity({"glyph": glyph, "color": msg_col,
                         "title": n.get("name", kind), "sub": sub,
                         "peek_strip": True}, 4.5,
                        leads=island.leads_available())   # Life Leads：生命先反应再拉出消息
        if P["msg"].active:
            P["msg"].refresh()

    def on_counts(c):
        compact.badges = dict(c)
        total = sum(c.values())
        island.nav.set_badge("msg", total)
        if total <= 0:
            island.set_unread_color(None)
        elif island._unread_col is None:
            for k in ("feishu", "mail", "wechat", "qq", "other"):
                if c.get(k):
                    island.set_unread_color(KIND_COLORS.get(k, KIND_COLORS["other"]))
                    break
        if P["msg"].active:
            P["msg"].refresh()
        island._kick()
    ctx.notify.notified.connect(on_notified)
    ctx.notify.counts_changed.connect(on_counts)
    island.flash.connect(ctx.notify.on_flash)

    def on_mail(m):
        cnt = int(m.get("count") or 1)
        subj = m.get("subject") or ""
        ctx.notify._emit({"kind": "mail", "name": "邮件", "source": "imap", "time": time.time(),
                          "sender": m.get("sender") or "", "subject": subj, "body": subj,
                          "count": cnt, "uid": m.get("uid"), "uidvalidity": m.get("uidvalidity"),
                          "account": m.get("user") or ""})
    ctx.mailcheck.new_mail.connect(on_mail)

    # ---------------- 飞书 ----------------
    # 飞书只负责拉取与解析，消息本身走 NotifyService._emit 那条链：
    # 导航徽标、气泡、历史列表、隐私门全都复用，不用另起一套。
    def on_feishu_state(state, note):
        if state in ("need_auth", "error"):
            island.activity({"glyph": G.SEND, "color": KIND_COLORS.get("feishu"),
                             "title": "飞书", "sub": note}, 5.0)
    ctx.feishu.state_changed.connect(on_feishu_state)

    # ---------------- 飞书日历条 ----------------
    def on_calendar_event(ev):
        compact.set_next_event(ev or None)
        island._kick()

    def on_calendar_remind(_ev):
        # 会前提醒只鼓一下：倒计时文本本身会染强调色（compact._paint_event）
        if island.living is not None:
            island.living.bump()

    ctx.feishu_calendar.updated.connect(on_calendar_event)
    ctx.feishu_calendar.remind.connect(on_calendar_remind)

    # ---------------- 股票 ----------------
    ctx.stocks.updated.connect(P["stock"].set_data)

    def on_stock_alert(a):
        pct = a.get("pct") or 0
        col = theme.up() if pct > 0 else theme.down()
        island.activity({"glyph": G.STOCK, "color": col, "title": a.get("name", a.get("code", "")),
                         "sub": a.get("text", ""), "sub_color": col}, 5.0)
    ctx.stocks.alert.connect(on_stock_alert)

    # ---------------- 天气 ----------------
    def on_weather(d):
        P["weather"].set_data(d)
        if d.get("ok") or d.get("temp") is not None:
            g, fam = weather_glyph(d.get("icon"))
            compact.weather = (g, f"{round(d.get('temp', 0))}°", fam)
        island._kick()
    ctx.weather.updated.connect(on_weather)

    # ---------------- 翻译 ----------------
    ctx.translate.finished.connect(ctx.actions.on_translated)
    ctx.translate.failed.connect(ctx.actions.on_trans_failed)

    # ---------------- 实时字幕：收起态显示最新一句 ----------------
    # 收起态两行显示：上面源语言、下面译文；有人说话时优先显示，安静几秒后回到原视图（不打断音乐）
    sub_st = {"sid": None}

    def on_partial(text):
        if text:
            compact.set_sub(src=text)
            island._kick()

    def on_segment(sid, text):
        if sid != sub_st["sid"]:
            sub_st["sid"] = sid
        compact.set_sub(src=text)
        island._kick()

    def on_zh(sid, zh):
        if zh:
            compact.set_sub(zh=zh)
            island._kick()

    def on_running(on):
        compact.set_sub_running(on)
        island._kick()
    ctx.live.partial.connect(on_partial)
    ctx.live.segment.connect(on_segment)
    ctx.live.live_zh.connect(on_zh)
    ctx.live.final_zh.connect(on_zh)
    ctx.live.running_changed.connect(on_running)
    island.play_pause_requested.connect(lambda: ctx.media.play_pause())
    ctx.learn.notice.connect(lambda t: island.activity({"glyph": _G().CHECK, "title": t}, 2.6))
    ctx.live.error.connect(lambda m: island.activity({"glyph": G.LIVE, "title": "实时字幕", "sub": m}, 4))

    # ---------------- 热键 ----------------
    def on_hotkey(name):
        if name == "toggle":
            island.toggle()
        elif name == "translate":
            ctx.actions.translate_clipboard()
        elif name == "clipboard":
            island.toggle("clip")
        elif name == "snip":
            ctx.actions.snip()
    island.hotkey.connect(on_hotkey)

    # ---------------- 菜单 / 托盘 ----------------
    def apply_pages():
        island.refresh_pages()
        if "stock" in island.nav.keys():
            ctx.stocks.start()
        else:
            ctx.stocks.stop()

    def set_page_enabled(key, enabled):
        hidden = list(cfg.get("island.hidden_pages") or [])
        if enabled:
            hidden = [k for k in hidden if k != key]
        elif key not in hidden:
            hidden.append(key)
        cfg.set("island.hidden_pages", hidden)
        if key == "stock":
            apply_pages()
        else:
            island.refresh_pages()

    def refresh_page_checks(menu: QtWidgets.QMenu):
        """打开「显示页面」时按当前导航栏的实际项重刷圆点（配置在别处改过也对得上）。"""
        shown = set(island.nav.keys())
        for action in menu.actions():
            key = action.data()
            if not isinstance(key, str):
                continue
            action.blockSignals(True)
            action.setChecked(key in shown)
            action.blockSignals(False)

    def reload_cfg():
        cfg.load()
        apply_pages()
        theme.set_mode(cfg.get("island.theme", "auto"))
        island.register_hotkeys()
        P["home"].build_launcher()
        ctx.weather.refresh()
        if island.living is not None:
            apply_living_cfg(island.living)
        try:
            ctx.rest.reload()
            ctx.agent_watch.reload()
            ctx.life_host.reload()
        except Exception:      # noqa: BLE001
            pass
        island.activity({"glyph": G.CHECK, "title": "配置已重新加载"}, 1.8)

    ctx.reload_cfg = reload_cfg

    def menu_toggle(menu: QtWidgets.QMenu, label: str, on: bool, on_set,
                    group: QtGui.QActionGroup | None = None) -> QtGui.QAction:
        """菜单里的开关项：前面一个圆点，绿 = 开 / 灰 = 关（圆点样式见 styled_menu）。
        on_set(checked) 收到的是点击后的新状态。传 group 就变成单选（点已选项不会取消）。"""
        action = menu.addAction(label)
        action.setCheckable(True)
        if group is not None:
            group.addAction(action)          # 先入组，再设勾选：互斥组会自动取消其它的
        action.setChecked(bool(on))          # 先设好再连接，避免建菜单时触发一次
        action.toggled.connect(lambda checked: on_set(bool(checked)))
        return action

    def radio_group(menu: QtWidgets.QMenu) -> QtGui.QActionGroup:
        g = QtGui.QActionGroup(menu)
        g.setExclusive(True)
        return g

    def build_menu(menu: QtWidgets.QMenu):
        def open_settings():
            """从菜单进设置页：展开并临时按住，免得鼠标还在菜单上就收起。"""
            island.expand("cfg")
            island.locks.add("pin")
            QtCore.QTimer.singleShot(600, lambda: island.locks.discard("pin"))

        menu.addAction("设置…").triggered.connect(open_settings)
        menu.addSeparator()
        pm = menu.addMenu("显示页面")
        for page in pages:
            if page.key != "home":
                action = pm.addAction(page.title)
                action.setCheckable(True)
                action.setData(page.key)
                action.setChecked(page.key in island.nav.keys())
                action.toggled.connect(lambda checked, k=page.key: set_page_enabled(k, checked))
        pm.aboutToShow.connect(lambda: refresh_page_checks(pm))
        menu.addSeparator()
        spec = cfg.get("hotkeys.snip") or "未设置"
        menu.addAction(f"截图    {spec}").triggered.connect(ctx.actions.snip)
        menu.addAction("设置截图快捷键…").triggered.connect(ctx.actions.snip_hotkey)
        note = island.hotkey_fail_note()
        if note:
            # 菜单每次弹出重建，读的是实时注册结果；禁用行只报状态不响应点击
            menu.addSeparator()
            failed = menu.addAction(note)
            failed.setEnabled(False)
        menu.addSeparator()
        menu.addAction("编辑配置 config.json").triggered.connect(lambda: os.startfile(str(CONFIG_PATH)))  # noqa: S606
        menu.addAction("重新加载配置").triggered.connect(reload_cfg)
        tm = menu.addMenu("主题")
        tg = radio_group(tm)
        for mode, label in THEME_NAMES:
            menu_toggle(tm, label, cfg.get("island.theme") == mode,
                        lambda on, m=mode: (on and (cfg.set("island.theme", m), theme.set_mode(m))), tg)
        em = menu.addMenu("展开方式")
        eg = radio_group(em)
        for mode, label in (("hover", "悬停展开"), ("always", "常驻展开"), ("never", "长关")):
            menu_toggle(em, label, island.expand_mode() == mode,
                        lambda on, m=mode: on and island.set_expand_mode(m), eg)
        pm = menu.addMenu("位置固定")
        pg = radio_group(pm)
        for mode, label in (("free", "自由拖动"), ("top", "中上"), ("bottom", "中下"),
                            ("left", "中左"), ("right", "中右")):
            menu_toggle(pm, label, island.position_preset == mode,
                        lambda on, m=mode: on and island.set_position_preset(m), pg)
        menu_toggle(menu, "收起时显示极简细边", island.edge_strip, island.set_edge_strip)
        menu_toggle(menu, "可穿透", island.passthrough(), island.set_passthrough)
        menu_toggle(menu, "参与截图", island.capture_visible(), island.set_capture_visible)

        def apply_autostart(on: bool):
            ok = set_autostart(on)
            cfg.set("island.autostart", bool(ok) and on)

        menu_toggle(menu, "开机自启", autostart_wanted(), apply_autostart)
        menu.addAction("打开数据目录").triggered.connect(lambda: os.startfile(str(DATA_DIR)))  # noqa: S606
        def open_crash():
            from .core import crash
            p = crash.path()
            target = p.parent if p is not None else (DATA_DIR / "crash")
            if target.exists():
                os.startfile(str(target))  # noqa: S606
        menu.addAction("打开崩溃日志").triggered.connect(open_crash)
        menu.addSeparator()
        menu.addAction("退出浮屿").triggered.connect(app.quit)

    def show_menu(pos):
        m = styled_menu(island)
        build_menu(m)
        island.locks.add("menu")
        m.aboutToHide.connect(lambda: island.locks.discard("menu"))
        m.popup(pos)
    island.menu_requested.connect(show_menu)
    # 导航：「主页」标签放在播放器封面正上方
    def nav_anchor():
        m = P["home"].media
        if m.width() < 10:
            return None
        g = m.mapToGlobal(QtCore.QPoint(m.width() // 2, 0))
        return island.nav.mapFromGlobal(g).x()
    island.nav.anchor_fn = nav_anchor

    # 主页的「保持展开」「可穿透」按钮
    home = P["home"]
    MODE_UI = {"hover": (G.EYE, "悬停展开"), "always": (G.PIN, "常驻展开"), "never": (G.EYE_OFF, "长关")}
    NEXT = {"hover": "always", "always": "never", "never": "hover"}
    # 按钮只在 常驻展开 ↔ 悬停展开 之间切换；长关用双击灵动岛切换
    home.a_pin.clicked.connect(lambda: island.set_expand_mode("hover" if island.expand_mode() == "always" else "always"))
    home.a_pt.clicked.connect(lambda: island.set_passthrough(not island.passthrough()))

    def on_mode(mode):
        # 按钮只表示 常驻展开 / 悬停展开；长关不在按钮上显示
        if mode == "never":
            mode = "hover"
        g, label = MODE_UI.get(mode, MODE_UI["hover"])
        home.a_pin.set_on(mode == "always", g, label)

    def on_pt(on):
        home.a_pt.set_on(on, None, "可穿透")
        if on:
            compact.set_view("pet")            # 穿透时直接显示小形象
            island._kick()
    island.mode_changed.connect(on_mode)
    island.passthrough_changed.connect(on_pt)
    on_mode(island.expand_mode())
    home.a_pt.set_on(island.passthrough(), None, "可穿透")
    if island.passthrough():
        compact.set_view("pet")

    tray = QtWidgets.QSystemTrayIcon(QtGui.QIcon(glyph_pixmap(G.APPS, 32, QtGui.QColor("#4f8cff"))), app)
    tray.setToolTip("浮屿 FloatIsle")
    tmenu = QtWidgets.QMenu()
    def foreground_island():
        island.set_fullscreen_hidden(False)
        island.showNormal()
        island.expand()
        island.raise_()
        island.request_focus()

    def build_apps_menu(menu):
        import psutil
        menu.clear()
        windows = ctx.windows.list_windows()
        for window in windows:
            action = menu.addAction(window["title"].replace("&", "&&"))
            action.triggered.connect(lambda _, h=window["hwnd"]: ctx.windows.activate(h))
        visible = {w["exe"].lower() for w in windows}
        running = {(p.info["name"] or "").lower() for p in psutil.process_iter(["name"])}
        for exe in cfg.get("apps.restore_hotkey") or {}:
            if exe.lower() in running - visible:
                action = menu.addAction(exe)
                action.triggered.connect(lambda _, e=exe: ctx.windows.restore_running(e))
        if not menu.actions():
            menu.addAction("没有可唤醒的窗口").setEnabled(False)

    def build_tray_menu():
        tmenu.clear()
        tmenu.addAction("唤醒灵动岛").triggered.connect(foreground_island)
        tmenu.addAction("展开 / 收起").triggered.connect(lambda: island.toggle())
        apps_menu = tmenu.addMenu("唤醒应用窗口")
        apps_menu.aboutToShow.connect(lambda: build_apps_menu(apps_menu))
        build_menu(tmenu)

    tmenu.aboutToShow.connect(build_tray_menu)
    tray.setContextMenu(tmenu)
    tray.activated.connect(lambda r: island.toggle() if r == QtWidgets.QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()

    # ---------------- 收起态：时间天气与小形象每隔几十秒自动轮换 ----------------
    def auto_cycle():
        if island.expanded or island.passthrough() or compact.view not in ("clock", "pet"):
            return
        compact.set_view("pet" if compact.view == "clock" else "clock")
        island._kick()
    cyc = int(cfg.get("island.auto_cycle_s", 30) or 0)
    if cyc > 0:
        QtCore.QTimer(app, interval=cyc * 1000, timeout=auto_cycle).start()

    # ---------------- Agent 守望：会话说完/读取失败主动提醒 + 收起态脉搏数字 ----------------
    from .services.agent.watch import AgentWatch

    watch = AgentWatch()
    ctx.agent_watch = watch
    agent_count_raw = [0]        # 守望扫出的原始计数；显示层再做 IDE 前台门控

    def apply_agent_count():
        # 门控只在显示层：守望每轮照常扫，「在跑」的判定不跟前台走（docs/agent-watch/README.md §1.4）
        living = island.living
        if island.expanded:
            return               # 展开时收起态不可见，保持原值，收起后下一轮自然刷新
        n = agent_count_raw[0] if (living is not None and living.enabled
                                   and living.context == "ide") else 0
        if n != compact.agent_count:
            compact.agent_count = n
            island._kick()

    def on_agent_count(n):
        agent_count_raw[0] = n
        apply_agent_count()

    def on_agent_event(kind, payload):
        # 守望事件落一条日志：气泡只在收起态可见，展开期间弹没弹过查这里就知道
        crash.note("agent 守望事件 %s：%s" % (kind, payload.get("title") or "?"))
        title = str(payload.get("title") or "Agent")
        bits = []
        if payload.get("tokens"):
            bits.append(f"token {payload['tokens']}")
        if payload.get("detail"):
            bits.append(str(payload["detail"]))
        if kind == "error":
            text = f"{title} 读取失败"
            sub = "；".join(bits) or "下一轮自动重试"
        else:
            text = f"{title} · 说完了"
            sub = "；".join(bits)
        island.activity({"glyph": _G().PULSE, "title": text, "sub": sub}, 6.0)
        if island.living is not None:
            island.living.bump()

    watch.event.connect(on_agent_event)
    watch.counted.connect(on_agent_count)

    def sync_debug(*_a):
        living = island.living
        if living is None:
            return
        text = living.debug_text()
        if compact.debug_text != text:
            compact.debug_text = text
            island._kick()
    if island.living is not None:
        island.living.context_changed.connect(lambda _k: apply_agent_count())
        island.living.context_changed.connect(sync_debug)
        island.living.mode_changed.connect(sync_debug)

    # 生命感接线要等 agent_watch 建好（wire 还接 notify / mailcheck / stocks /
    # media / absorb / living.context_changed，六路一次接齐）
    ctx.life_host.wire(ctx)
    compact.pet.on_near = ctx.life_host.on_near
    P["home"].pet.face.on_near = ctx.life_host.on_near
    compact.pet.on_poke = ctx.life_host.on_poke          # G5 T2：戳一下喂内核
    P["home"].pet.face.on_poke = ctx.life_host.on_poke

    # ---------------- 全屏时隐藏 ----------------
    def check_fullscreen():
        # 活岛形态记忆开着时，「全屏」处理成压成 4px 细边（规范阶段 A），不是整块藏起来。
        # 想要旧行为就把「形态记忆」关掉，或关掉「全屏时隐藏」以外的活岛总开关。
        living = island.living
        if living is not None and living.wants_strip():
            island.set_fullscreen_hidden(False)
            return
        if not cfg.get("island.hide_fullscreen", True):
            island.set_fullscreen_hidden(False)
            return
        try:
            island.set_fullscreen_hidden(ctx.windows.foreground_is_fullscreen(int(island.winId())))
        except Exception:  # noqa: BLE001
            pass
    fs_timer = QtCore.QTimer(app, interval=1000, timeout=check_fullscreen)

    # ---------------- 启动 ----------------
    island.show()

    def warn_hotkey_failures():
        """热键被占时只在日志里 print，pythonw 下用户完全看不见；启动几秒后用气泡报一次。"""
        note = island.hotkey_fail_note()
        if note:
            island.activity({"glyph": G.BELL, "title": note}, 6.0)

    QtCore.QTimer.singleShot(4000, warn_hotkey_failures)
    for s in (ctx.media, ctx.audio, ctx.brightness, ctx.radio, ctx.windows, ctx.notify,
              ctx.weather, ctx.clash, ctx.translate, ctx.clipboard, ctx.mailcheck, ctx.feishu,
              ctx.feishu_calendar, ctx.learn):
        try:
            if hasattr(s, "start"):
                s.start()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    if "stock" in island.nav.keys():
        ctx.stocks.start()
    fs_timer.start()
    watch.reload()
    ctx.rest.start()
    ctx.life_host.start()
    if island.living is not None:
        island.living.set_own_hwnd(int(island.winId()))
        sync_debug()
    # 插件生命周期（P3）：主程序就绪（island 已显示、服务已 start）后再启动插件自身工作
    try:
        ctx.plugins.start_all()
    except Exception:  # noqa: BLE001
        traceback.print_exc()

    def shutdown():
        from .core import crash
        crash.note("收到退出请求，开始收尾")
        try:
            ctx.plugins.stop_all()            # P3：最先清理插件（幂等，加载逆序）
        except Exception as e:  # noqa: BLE001
            crash.warn(f"插件退出钩子失败：{e}")
        try:
            ctx.rest.stop()
        except Exception as e:  # noqa: BLE001
            crash.warn(f"停止休息教练失败：{e}")
        try:
            watch.close()
        except Exception as e:  # noqa: BLE001
            crash.warn(f"停止 Agent 守望失败：{e}")
        try:
            ctx.life_host.close()
        except Exception as e:  # noqa: BLE001
            crash.warn(f"停止生命感宿主失败：{e}")
        try:
            if island.living is not None:
                island.living.watcher.stop()
        except Exception as e:  # noqa: BLE001
            crash.warn(f"停止前台分类失败：{e}")
        try:
            ctx.live.stop(wait=True)
            crash.note("实时字幕已停")
        except Exception as e:  # noqa: BLE001
            crash.warn(f"停止实时字幕失败：{e}")
        for s in (ctx.media, ctx.audio, ctx.brightness, ctx.radio, ctx.perf, ctx.notify, ctx.stocks,
                  ctx.weather, ctx.clash, ctx.translate, ctx.clipboard, ctx.mailcheck,
                  ctx.feishu, ctx.feishu_calendar, ctx.learn):
            try:
                s.stop()
            except Exception as e:  # noqa: BLE001
                crash.warn(f"{type(s).__name__}.stop 失败：{e}")
        try:
            snip = getattr(ctx, "snip", None)
            if snip is not None:
                snip.stop_longshot()
        except Exception as e:  # noqa: BLE001
            crash.warn(f"停止长截图失败：{e}")
        try:
            cfg.save()
        except Exception as e:  # noqa: BLE001
            crash.warn(f"保存配置失败：{e}")
        try:
            # Agent 页自己拿 run_bg 结果，关掉它再解锁，迟到回调就不会碰已销毁的控件
            P["agent"].close()
        except Exception as e:  # noqa: BLE001
            crash.warn(f"关闭 Agent 页失败：{e}")
        lock.unlock()
        crash.note("收尾完成，进程即将结束")
    app.aboutToQuit.connect(shutdown)

    def _prev_crash_hint():
        from .core import crash
        pid = crash.previous_hard_kill()
        if pid is None:
            return
        island.activity({"glyph": G.BELL, "title": "上次异常退出",
                         "sub": crash.previous_reason() or "见 data\\crash"}, 8.0)
    QtCore.QTimer.singleShot(3500, _prev_crash_hint)

    rc = app.exec()
    try:
        from .core import crash
        crash.note(f"事件循环已退出，返回码 {rc}")
    except Exception:  # noqa: BLE001
        pass
    return rc
