# -*- coding: utf-8 -*-
"""可吞噬（阶段 B）：把拖到岛上的东西吸进去，按类型分发，再把结果吐成小卫星。

只有这一个模块知道「文本→翻译 / 图片→识别+翻译 / 程序→启动器」这条映射；
拖动本身由 `ui/dragghost.py` 管（普通鼠标事件，不走 OLE，否则落到分层窗口上没反应），
落点判定在 `ui/island.py` 的 `accepts_drop()`，两边通过 app 里的 on_drop 连起来。
`ui/living.py` 只管状态机与形变。
"""
from __future__ import annotations

import html as _html
import os
import random
import re
import time
from urllib.parse import urlsplit

from PySide6 import QtCore, QtGui

from ..core.bg import run_bg
from ..core.crash import note, warn
from .compact import RES_HOLD_S
from .living import ABSORB_S
from .theme import G

# 吸入时随机挑一个「吃」的表情；失败时随机挑一个「吐」的表情
EAT_MOODS = ("devour", "chew")
FAIL_MOODS = ("confused", "spit")

# 失败提示停留时长（规范：回弹并显示「不支持」2 秒）
FAIL_TIP_S = 2.0

# 拖近时「吞噬」表情的续期间隔（拖多久就续多久，松手后靠 HOVER_LINGER_S 收回）
HOVER_REFRESH_S = 1.5
# 松手后多久清掉悬停表情：要盖住 absorb() 那 0.45 秒的吞噬动作
HOVER_LINGER_S = 0.55

# 认得出这些后缀的远程地址直接当图片，不用等 HTML 里的 <img>
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".avif", ".svg")

_TAG_RE = re.compile(r"<[^>]+>")
# 整条 <img ...> 一起吃掉（末尾的 > 也要吞，否则 sub 完剩个孤零零的 ">"，
# 那点残渣会让「只有一个 <img>」的判定失效，网页拖图被当成纯文字）
_IMG_SRC_RE = re.compile(r"(?is)<img\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>")


def payload_for_path(path: str) -> dict | None:
    """程序 / 文件夹 / 快捷方式统一成 path payload；不存在的路径当不支持。"""
    path = (path or "").strip().strip('"')
    if not path or not os.path.exists(path):
        return None
    return {"kind": "path", "path": path}


def payload_for_paths(paths) -> dict | None:
    """多选文件：一个走 path，多个走 paths（一次写配置、一次重建启动器）。"""
    clean = []
    for p in paths or ():
        p = str(p or "").strip().strip('"')
        if p and os.path.exists(p) and p not in clean:
            clean.append(p)
    if not clean:
        return None
    if len(clean) == 1:
        return {"kind": "path", "path": clean[0]}
    return {"kind": "paths", "paths": clean}


def clean_text(text: str) -> str:
    """外部来源的文字先洗一遍：HTML 片段去标签、实体反转义、空白折叠。

    网页里拖出来的东西经常是 `<b>foo</b><br>bar` 这种，直接丢给翻译会原样翻标签。
    """
    raw = str(text or "")
    if not raw:
        return ""
    if "<" in raw and ">" in raw:
        raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", raw)
        raw = _TAG_RE.sub(" ", raw)
        raw = _html.unescape(raw)
    return " ".join(raw.split())


def payload_for_text(text: str) -> dict | None:
    t = clean_text(text)
    return {"kind": "text", "text": t} if t else None


def is_image_url(url: str) -> bool:
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    return path.endswith(IMAGE_EXTS)


def payload_for_url(url: str, force_image: bool = False) -> dict | None:
    """远程地址：图片直链当图片吞（下载后 OCR），其余当网址加进启动器。

    force_image 用于「这个地址确实来自 <img src>」的场合 —— 很多图床地址没有扩展名
    （`/photo?id=123`），靠后缀判不出来，但来源已经说明它是图片了。
    """
    url = str(url or "").strip()
    if not url or "://" not in url:
        return None
    if force_image or is_image_url(url):
        return {"kind": "image_url", "url": url}
    return {"kind": "url", "url": url}


def _local_paths(mime) -> list[str]:
    """text/uri-list 里 file:// 形式的本地路径（资源管理器拖过来的）。"""
    out = []
    if not mime.hasUrls():
        return out
    for u in mime.urls():
        if not isinstance(u, QtCore.QUrl) or not u.isLocalFile():
            continue
        p = u.toLocalFile()
        if p and p not in out:
            out.append(p)
    return out


def _remote_urls(mime) -> list[str]:
    """text/uri-list 里 http(s) 形式的远程地址（浏览器拖过来的链接 / 图片）。"""
    out = []
    if not mime.hasUrls():
        return out
    for u in mime.urls():
        if not isinstance(u, QtCore.QUrl) or u.isLocalFile():
            continue
        s = u.toString()
        if s.startswith(("http://", "https://")) and s not in out:
            out.append(s)
    return out


def payload_from_mime(mime) -> dict | None:
    """外部拖放（OLE）的 QMimeData → payload。判定顺序即优先级。

    1. 本地文件 / 文件夹（资源管理器）→ 启动器
    2. 真图数据（浏览器里的 <img>、画图、截图工具）→ OCR + 翻译
    3. 远程地址：图片直链当图片，其余当网址
    4. HTML 片段里只有一个 <img>（有的浏览器只给 HTML 不给 imageData）→ 当图片
    5. 纯文本 / HTML 片段 → 翻译
    """
    if mime is None:
        return None
    local = _local_paths(mime)
    if local:
        return payload_for_paths(local)
    if mime.hasImage():
        data = mime.imageData()
        if isinstance(data, QtGui.QImage) and not data.isNull():
            return {"kind": "image", "image": data}
        if isinstance(data, QtGui.QPixmap) and not data.isNull():
            return {"kind": "image", "image": data.toImage()}
        if isinstance(data, QtCore.QUrl) and data.isLocalFile():
            img = QtGui.QImage(data.toLocalFile())
            if not img.isNull():
                return {"kind": "image", "image": img}
    for url in _remote_urls(mime):
        plug = payload_for_url(url)
        if plug is not None:
            return plug
    if mime.hasHtml():
        html = mime.html() or ""
        # 只有一个 <img>、没别的话：多半是网页里拖出来的一张图，按图片处理更有用
        text_part = clean_text(_IMG_SRC_RE.sub(" ", html))
        srcs = _IMG_SRC_RE.findall(html)
        if srcs and not text_part and srcs[0].startswith(("http://", "https://")):
            return payload_for_url(srcs[0], force_image=True)
        plug = payload_for_text(html)
        if plug is not None:
            return plug
    if mime.hasText():
        return payload_for_text(mime.text())
    return None


class Absorb(QtCore.QObject):
    """把一次「吞」拆成三步：起动画 → 干活 → 吐卫星 / 回弹。"""

    done = QtCore.Signal(str, bool)          # (kind, ok)

    KINDS = ("text", "image", "image_url", "path", "paths", "url")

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
        self._hover_until = 0.0              # 悬停「吞噬」表情的到期时刻（monotonic）
        self._peek_mood = ""                 # 本次悬停固定用同一个吞噬表情（别每 1.5s 换一次）
        self._peek_view = ""                 # 悬停期间临时借用的收起态视图（吞完要还回去）
        self._peek_timer = QtCore.QTimer(self)
        self._peek_timer.setSingleShot(True)
        self._peek_timer.timeout.connect(self._restore_view)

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

    # ---------------- 拖近（悬停）----------------
    def peek(self):
        """拖到岛上方：立刻切「吞噬」表情，让用户看到「这里可以吞」。

        拖拽期间 Qt 收不到普通的悬停轮询（OLE 拖放独占消息循环），所以必须由
        dragMoveEvent 主动续期；松手后 HOVER_LINGER_S 内不收回，盖住吸入动作本身。
        只在快到期时续一次：每帧都重设 flash_until 会让表情一直卡在同一个、并且
        每次都重掷随机数，看起来像在抽搐。
        """
        if not self.enabled():
            return
        now = time.monotonic()
        if now < self._hover_until - 0.25:
            return
        if not self._peek_mood:
            self._peek_mood = random.choice(EAT_MOODS)
        self._hover_until = now + HOVER_REFRESH_S
        self._borrow_pet_view()
        self._flash_one(self._peek_mood, HOVER_REFRESH_S)
        note(f"拖近：表情={self._peek_mood} 视图={getattr(getattr(self.island, 'compact', None), 'view', '?')} "
             f"借来的={self._peek_view or '无'}")

    def _borrow_pet_view(self):
        """收起态停在时钟 / 音乐时，拖近了也要看得见吞噬表情 —— 临时切到小形象。

        吞完 / 拖走 / 超时都由 _restore_view() 还回去；用户自己在这期间滚轮换了
        视图就不还（他明确选了别的）。`_peek_view` 只在真的切过去时才有值，
        所以重复调用只是续期，不会把「原来是什么」丢掉。
        """
        compact = getattr(self.island, "compact", None)
        if compact is None:
            return
        if self._peek_view:
            if compact.view != "pet":        # 被别处改走了：拉回来，否则表情看不见
                try:
                    compact.set_view("pet")
                except Exception as e:       # noqa: BLE001
                    warn(f"切到小形象失败：{e}")
                    self._peek_view = ""
                    return
            self._peek_timer.start(self._peek_ms())
            return
        if compact.view == "pet":
            return                           # 本来就在小形象：不用借，也不用还
        self._peek_view = compact.view
        try:
            compact.set_view("pet")
        except Exception as e:               # noqa: BLE001
            warn(f"切到小形象失败：{e}")
            self._peek_view = ""
            return
        self._peek_timer.start(self._peek_ms())

    def _peek_ms(self) -> int:
        return int((HOVER_REFRESH_S + HOVER_LINGER_S) * 1000)

    def _restore_view(self):
        """把悬停时借来的视图还回去（只在仍停在 pet 且没在吞的时候还）。"""
        if not self._peek_view:
            return
        compact = getattr(self.island, "compact", None)
        if compact is None:
            self._peek_view = ""
            return
        if self.absorbing():
            self._peek_timer.start(self._peek_ms())   # 吞完再还，别打断吸入动画
            return
        old = self._peek_view
        self._peek_view = ""
        self._peek_timer.stop()
        if compact.view != "pet":
            return                           # 用户自己换了视图：尊重他
        try:
            compact.set_view(old)
        except Exception as e:               # noqa: BLE001
            warn(f"还原收起态视图失败：{e}")

    def clear_peek(self):
        """拖走了：表情立刻回常态（松手时不清，见 HOVER_LINGER_S）。"""
        # 正在吞的时候别清：dropEvent 之后紧跟的那次收尾会把「吞噬」表情打断，
        # 看起来像吞到一半变回常态。
        if self.living is not None and self.living.absorbing():
            return
        self._hover_until = 0.0
        self._peek_mood = ""
        self._restore_view()
        isl = self.island
        pet = getattr(getattr(isl, "compact", None), "pet", None)
        if pet is not None and str(getattr(pet, "flash_mood", "")) in EAT_MOODS:
            try:
                pet.clear_flash()
            except Exception as e:           # noqa: BLE001
                warn(f"清除悬停表情失败：{e}")

    def absorbing(self) -> bool:
        return bool(self.living is not None and self.living.absorbing())

    # ---------------- 入口 ----------------
    def absorb(self, payload: dict | None) -> bool:
        """吞一个 payload；已经在吞的时候直接拒绝，避免两次动画打架。"""
        if not self.enabled() or not payload:
            return False
        if self.living.absorbing():
            return False
        kind = str(payload.get("kind") or "")
        if kind not in self.KINDS:
            self.reject("这个东西吞不了")
            return False
        if kind == "text":
            text = clean_text(str(payload.get("text") or ""))
            if not text:
                self.reject("里面没有文字")
                return False
            payload = {"kind": "text", "text": text}
        elif kind == "image" and not isinstance(payload.get("image"), QtGui.QImage):
            path = str(payload.get("path") or "")
            img = QtGui.QImage(path) if path else QtGui.QImage()
            if img.isNull():
                self.reject("这张图读不出来")
                return False
            payload = {"kind": "image", "image": img}
        elif kind == "image_url":
            if not str(payload.get("url") or "").strip():
                self.reject("这个地址读不出来")
                return False
        elif kind == "path" and not os.path.exists(str(payload.get("path") or "")):
            self.reject("找不到这个文件")
            return False
        elif kind == "paths" and not [p for p in (payload.get("paths") or []) if os.path.exists(p)]:
            self.reject("找不到这些文件")
            return False
        elif kind == "url" and "://" not in str(payload.get("url") or ""):
            self.reject("这个网址看不懂")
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
        # 悬停已经闪过的就别再从头闪：连续两次 flash 会让表情在拖到位的瞬间跳一下
        if time.monotonic() >= self._hover_until:
            self._peek_mood = ""
            self._flash(EAT_MOODS, 0.45)
        self._hover_until = time.monotonic() + HOVER_LINGER_S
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
        elif kind == "image_url":
            self._start_image_download(str(payload.get("url") or ""))
        elif kind == "path":
            self._add_program(str(payload.get("path") or ""))
        elif kind == "paths":
            self._add_programs([str(p) for p in (payload.get("paths") or [])])
        elif kind == "url":
            self._add_url(str(payload.get("url") or ""))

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
                           "sub": "启动器", "glyph": G.ADD, "key": f"launch:{path.lower()}",
                           "open": path})
        else:
            self._fail("这个已经加过了" if page is not None else "主页还没准备好")

    def _add_programs(self, paths: list[str]):
        """多选拖入：一次写配置、一次重建启动器（和首页「＋」多选同一条路径）。"""
        page = (getattr(self.ctx, "pages", None) or {}).get("home")
        if page is None:
            self._fail("主页还没准备好")
            return
        try:
            page.add_programs(paths)
        except Exception as e:               # noqa: BLE001
            warn(f"吸入多个文件失败：{e}")
            self._fail("这些加不进去")
            return
        # add_programs 自己去重并提示；这里只补一句小卫星（失败时它内部已提示过）
        rows = []
        try:
            from .pages.home import launcher_rows

            rows = launcher_rows()
        except Exception:                    # noqa: BLE001
            rows = []
        have = {str(r.get("path") or "").replace("\\", "/").lower() for r in rows}
        added = [p for p in paths if p.replace("\\", "/").lower() in have]
        if not added:
            self._fail("这些都已经在主页了")
            return
        self._succeed({"kind": "text", "title": "已加入主页",
                       "value": f"{len(added)} 项" if len(added) > 1
                                else (os.path.splitext(os.path.basename(added[0]))[0]
                                      or os.path.basename(added[0])),
                       "sub": "启动器", "glyph": G.ADD,
                       "key": f"launch:{added[0].lower()}",
                       # 单个文件才给「打开」，多选那一坨没有唯一的打开目标
                       "open": added[0] if len(added) == 1 else ""})

    def _add_url(self, url: str):
        """网页链接：加进启动器（网址项会自动抓站点图标）。"""
        page = (getattr(self.ctx, "pages", None) or {}).get("home")
        if page is None:
            self._fail("主页还没准备好")
            return
        try:
            ok = bool(page.add_url(url))
        except Exception as e:               # noqa: BLE001
            warn(f"吸入网址失败：{e}")
            ok = False
        if not ok:
            self._fail("这个网址已经加过了")
            return
        host = url.split("://", 1)[-1].split("/")[0] or url
        self._succeed({"kind": "text", "title": "已加入主页", "value": host,
                       "sub": "网址", "glyph": G.GLOBE, "key": f"launch:{url.lower()}",
                       "open": url})

    def _start_image_download(self, url: str):
        """远程图片（网页里拖出来的 <img>）：先下载再走同一条 OCR 路径。"""
        if not url:
            self._fail("这个地址读不出来")
            return

        def work() -> QtGui.QImage:
            from ..live.http_util import make_client

            with make_client(url, timeout=15.0) as cli:
                r = cli.get(url, headers={"User-Agent": "Mozilla/5.0 FloatIsle"})
                r.raise_for_status()
                data = r.content
            if not data or len(data) > 24 * 1024 * 1024:
                raise ValueError("图片太大或为空")
            img = QtGui.QImage()
            if not img.loadFromData(data):
                raise ValueError("不是能识别的图片")
            return img

        def done(img):
            self._start_ocr(img)

        def bad(ex):
            warn(f"吸入远程图片失败：{ex}")
            self._fail("这张图下载不下来")

        run_bg(work, on_done=done, on_error=bad)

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
        isl = self.island
        compact = getattr(isl, "compact", None) if isl is not None else None
        if compact is not None and hasattr(compact, "show_result"):
            # 就地摊在胶囊上（带复制 / 关闭工具条），不再另开一颗小卫星：
            # 用户明确要求「翻译直接显示在岛上面」，另开窗口既抢焦点又挡住原来那一块。
            info = dict(info)
            info.setdefault("copy", str(info.get("value") or ""))
            compact.show_result(info, RES_HOLD_S)
            # finish_absorb() 成功时会把活岛切到「吐卫星」态，这里不进卫星，退回常态
            self.living.leave_satellite()
            kick = getattr(isl, "_kick", None)
            if callable(kick):
                kick()
            self.done.emit(self._kind, True)
            self._payload = None
            return
        self.living.enter_satellite("吸入完成")
        host = self.host
        if host is None:
            self.living.leave_satellite()
            return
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
        self._flash_one(random.choice(tuple(moods)), seconds)

    def _flash_one(self, mood: str, seconds: float):
        isl = self.island
        if isl is None:
            return
        pet = getattr(getattr(isl, "compact", None), "pet", None)
        if pet is None:
            return
        try:
            pet.flash(mood, seconds)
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


__all__ = ["Absorb", "payload_for_path", "payload_for_paths", "payload_for_clip",
           "payload_for_text", "payload_for_url", "payload_from_mime", "clean_text",
           "is_image_url", "EAT_MOODS", "FAIL_MOODS", "HOVER_LINGER_S", "HOVER_REFRESH_S"]
