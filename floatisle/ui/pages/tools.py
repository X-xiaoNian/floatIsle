# -*- coding: utf-8 -*-
"""剪贴板历史、文本翻译与实时字幕。"""
from __future__ import annotations

import re
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ...core import langs
from ...core.config import cfg
from ...live import models as live_models
from ..anim import clamp
from ..theme import G, W, icon_font, theme, ui_font
from ..widgets import (Card, Combo, Hoverable, IconButton, Label, LineEdit, PillButton, ScrollArea,
                       Segmented, TextEdit, hbox, painter, vbox)
from .base import Page

Qt = QtCore.Qt


def _lang_opts(for_source: bool) -> list[tuple[str, str]]:
    """语言下拉的 (显示名, 代码)；「自动检测」只做源语言。"""
    return [(l.name, l.code) for l in langs.LANGS if for_source or l.code != langs.AUTO]


class ClipRow(Hoverable):
    """一条剪贴板记录：点击复制；右侧「置顶 / 钉到屏幕上 / 删除」三个按钮。"""
    pin_toggled = QtCore.Signal()       # 置顶排序
    screen_clicked = QtCore.Signal()    # 把这条内容钉到屏幕上
    delete_clicked = QtCore.Signal()

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        self.item = item
        self.flash = 0.0
        th = item.get("thumb")
        self.pm = QtGui.QPixmap.fromImage(th) if isinstance(th, QtGui.QImage) and not th.isNull() else None
        self._pm_cache: tuple[int, int, QtGui.QPixmap] | None = None
        self._text_cache: tuple[int, int, str, list[str], int] | None = None
        self.setMinimumHeight(150)
        self._hot = None
        self._drag_from: QtCore.QPointF | None = None
        self._dragging = False
        self.setToolTip("点击复制这条内容")
        # 提示按格给（见 _tip）：整行一句「点击复制 · 置顶 · 图钉 · 删除」挤在一起，
        # 鼠标指到哪个按钮上也看不出那个按钮干嘛。

    def resizeEvent(self, e):
        # 接近正方形：高度跟随宽度
        h = max(150, round(self.width() * 0.82))
        if self.height() != h:
            self.setFixedHeight(h)
        self.setMouseTracking(True)
        self._hot = None

    def _top_rect(self):
        return QtCore.QRectF(self.width() - 96, self.height() - 34, 26, 26)

    def _screen_rect(self):
        return QtCore.QRectF(self.width() - 66, self.height() - 34, 26, 26)

    def _del_rect(self):
        return QtCore.QRectF(self.width() - 36, self.height() - 34, 26, 26)

    def _tip(self, pos: QtCore.QPointF) -> str:
        """按鼠标落在哪一格给提示：指到图钉就说图钉，指到空白处才说整行。"""
        if self._top_rect().contains(pos):
            return "置顶这条"
        if self._screen_rect().contains(pos):
            return "钉到屏幕上"
        if self._del_rect().contains(pos):
            return "删除这条"
        return "点击复制这条内容"

    def event(self, e):
        # 整行只有一条提示时，指到「图钉」上也只会说「点击复制…」——按钮各说各的才看得懂。
        if e.type() == QtCore.QEvent.Type.ToolTip:
            QtWidgets.QToolTip.showText(e.globalPos(), self._tip(e.pos()), self, self.rect())
            return True
        return super().event(e)

    def mouseMoveEvent(self, e):
        if self._top_rect().contains(e.position()):
            hot = "top"
        elif self._screen_rect().contains(e.position()):
            hot = "screen"
        elif self._del_rect().contains(e.position()):
            hot = "del"
        else:
            hot = None
        if hot != self._hot:
            self._hot = hot
            self.update()
        # 按住往岛上拖 = 吞掉这条（阶段 B 的「岛内部拖出」）。按钮区不参与，免得误触。
        if self._dragging:
            from .. import dragghost
            dragghost.session().move(e.globalPosition().toPoint())
            return
        if hot is None and (e.buttons() & Qt.MouseButton.LeftButton):
            if self._drag_from is None:
                self._drag_from = e.position()
            elif (e.position() - self._drag_from).manhattanLength() > 12:
                self._drag_from = None
                self._start_drag(e.globalPosition().toPoint())
                return
        else:
            self._drag_from = None

    def _drag_payload(self) -> dict | None:
        """拖动载荷：只带剪贴板条目本身，图片到落点再解码，别在起手瞬间读盘。"""
        kind = str(self.item.get("kind") or "")
        if kind == "text":
            text = str(self.item.get("text") or "")
            if not text.strip():
                return None
            return {"kind": "clip", "item": self.item}
        if kind == "image" and str(self.item.get("image_path") or ""):
            return {"kind": "clip", "item": self.item}
        return None

    def _drag_preview(self) -> str:
        kind = str(self.item.get("kind") or "")
        if kind == "image":
            return "图片 · 拖到岛上识别"
        t = " ".join(str(self.item.get("text") or "").split())
        return (t if len(t) <= 18 else t[:17] + "…") or "拖到岛上翻译"

    def _start_drag(self, gpos: QtCore.QPoint):
        """把这条内容拖出去。

        不用 QDrag：它走 OLE，落到分层窗口（岛）上不可靠，实测拖过去毫无反应。
        改成普通鼠标事件 + 跟着鼠标的幽灵，见 ui/dragghost.py。
        """
        from .. import dragghost

        payload = self._drag_payload()
        if payload is None:
            return
        glyph = G.IMAGE if str(self.item.get("kind")) == "image" else G.TRANSLATE
        self._dragging = dragghost.session().start(
            payload, self._drag_preview(), mode="absorb", glyph=glyph)
        if self._dragging:
            dragghost.session().move(gpos)

    def mouseReleaseEvent(self, e):
        if self._dragging:
            # 松手 = 落点。落点判定与吞的动作都由 app 的 on_drop 决定。
            from .. import dragghost
            self._dragging = False
            self._drag_from = None
            dragghost.session().drop(e.globalPosition().toPoint())
            return
        if e.button() == Qt.MouseButton.LeftButton:
            if self._top_rect().contains(e.position()):
                self.pin_toggled.emit()
                return
            if self._screen_rect().contains(e.position()):
                self.screen_clicked.emit()
                return
            if self._del_rect().contains(e.position()):
                self.delete_clicked.emit()
                return
        super().mouseReleaseEvent(e)

    def mark_copied(self):
        self.flash = 1.0
        self.update()
        def off():
            try:
                self.flash = 0.0
                self.update()
            except RuntimeError:      # 行已被重建删除
                pass
        QtCore.QTimer.singleShot(900, off)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        sc = self.press_scale()
        p.translate(r.center())
        p.scale(sc, sc)
        p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.active_pill() if self.flash else theme.card(0.75 + 0.8 * self._hover.x))
        p.drawRoundedRect(r, 18, 18)
        pinned = bool(self.item.get("pinned"))
        if pinned:
            # 置顶的行在左边留一条强调色竖条，并描一圈浅边：一眼能和普通行区分开
            p.setBrush(theme.accent)
            p.drawRoundedRect(QtCore.QRectF(r.x() + 5, r.y() + 16, 3, r.height() - 32), 1.5, 1.5)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(theme.accent, 1.4))
            p.drawRoundedRect(r.adjusted(0.7, 0.7, -0.7, -0.7), 18, 18)
            p.setPen(Qt.PenStyle.NoPen)
        body = QtCore.QRectF(r.x() + 12, r.y() + 12, r.width() - 24, r.height() - 48)
        if self.flash:
            p.setFont(ui_font(14, W.DemiBold))
            p.setPen(theme.pill_text())
            p.drawText(body, Qt.AlignmentFlag.AlignCenter, "已复制")
        elif self.pm is not None:
            path = QtGui.QPainterPath()
            path.addRoundedRect(body, 10, 10)
            p.save()
            p.setClipPath(path)
            p.setBrush(theme.track())
            p.drawRoundedRect(body, 10, 10)
            sz = body.size().toSize()
            cw, ch = max(1, sz.width()), max(1, sz.height())
            if self._pm_cache is not None and self._pm_cache[0] == cw and self._pm_cache[1] == ch:
                img = self._pm_cache[2]
            else:
                img = self.pm.scaled(sz * 2, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
                img.setDevicePixelRatio(2)
                self._pm_cache = (cw, ch, img)
            off = QtCore.QPointF((body.width() - img.width() / 2) / 2, (body.height() - img.height() / 2) / 2)
            p.drawPixmap(body.topLeft() + off, img)
            p.restore()
        else:
            txt = " ".join((self.item.get("text") or "").split())
            p.setFont(ui_font(12.5))
            p.setPen(theme.text())
            bw, bh = int(body.width()), int(body.height())
            if (self._text_cache is not None and self._text_cache[0] == bw
                    and self._text_cache[1] == bh and self._text_cache[2] == txt):
                out, line_h = self._text_cache[3], self._text_cache[4]
            else:
                fm = QtGui.QFontMetrics(p.font())
                line_h = fm.lineSpacing()
                lines = max(1, int(body.height() // line_h))
                # 手动按宽度断行，最多 lines 行，末行省略
                out, cur = [], ""
                for ch in txt:
                    if fm.horizontalAdvance(cur + ch) > body.width():
                        out.append(cur)
                        cur = ch
                        if len(out) >= lines:
                            break
                    else:
                        cur += ch
                if len(out) < lines and cur:
                    out.append(cur)
                if len(out) == lines and (len("".join(out)) < len(txt)):
                    out[-1] = fm.elidedText(out[-1] + "…", Qt.TextElideMode.ElideRight, bw)
                out = out[:lines]
                self._text_cache = (bw, bh, txt, out, line_h)
            for i, line in enumerate(out):
                p.drawText(QtCore.QRectF(body.x(), body.y() + i * line_h, body.width(), line_h),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
        # 底栏：时间 · 置顶 · 钉到屏幕上 · 删除
        p.setFont(ui_font(10.5, num=True))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(r.x() + 14, r.bottom() - 34, 80, 30), Qt.AlignmentFlag.AlignVCenter,
                   time.strftime("%H:%M", time.localtime(self.item.get("time", 0))))
        top_ink = theme.accent if pinned else theme.text(0.34)
        buttons = ((self._top_rect(), G.UP, self._hot == "top", top_ink),
                   (self._screen_rect(), G.PIN, self._hot == "screen", theme.text(0.44)),
                   (self._del_rect(), G.CLOSE, self._hot == "del", theme.text(0.44)))
        for rect, glyph, hot, ink in buttons:
            if hot:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.hover())
                p.drawEllipse(rect)
            p.setFont(icon_font(11))
            p.setPen(theme.text(1.0) if hot else ink)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)


class ClipboardPage(Page):
    """剪贴板页：文本 / 图片历史，以及「截图」分类下的历史截图。"""

    key, glyph, title, height = "clip", G.CLIP, "剪贴板", 400

    def __init__(self, ctx):
        super().__init__(ctx)
        from .shots import ShotGallery

        # 截图和剪贴板条目是同一类东西（都是临时留在手边的内容），
        # 所以不单开一页，在这里分两个分类放
        self.mode = Segmented(["剪贴板", "截图"])
        self.mode.setFixedWidth(132)
        self.mode.changed.connect(lambda _: self._sync_mode())

        clear = PillButton("清空", G.TRASH, height=28)
        self.clear_btn = clear
        clear.clicked.connect(lambda: ctx.clipboard.clear())
        shot = PillButton("截图", G.SNIP, height=28)
        self.shot_btn = shot
        shot.clicked.connect(lambda: ctx.actions.snip())
        self.scan_btn = IconButton(G.REFRESH, 30, 12, "重新扫描")
        self.scan_btn.clicked.connect(lambda: self.gallery.refresh())
        self.folder_btn = PillButton("打开文件夹", G.OPEN, height=28)
        self.folder_btn.clicked.connect(lambda: self.gallery.open_dir())
        # 保留条数最多能调到 200（设置页），没有搜索就只能一直往下滚
        self.search = LineEdit("搜索剪贴板")
        self.search.textChanged.connect(lambda _: self.refresh())
        self.search.focus_wanted.connect(self.want_focus)
        self.count = Label("", 11.5, level=3)
        self.sc = ScrollArea()
        self.list = QtWidgets.QGridLayout(self.sc.inner)
        self.list.setContentsMargins(36, 2, 40, 10)     # 与两侧边缘留出更大距离
        self.list.setHorizontalSpacing(22)
        self.list.setVerticalSpacing(20)
        self.list.setColumnStretch(0, 1)
        self.list.setColumnStretch(1, 1)
        self.gallery = ShotGallery(ctx, page=self)
        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.sc)
        self.stack.addWidget(self.gallery)
        self.setLayout(vbox(hbox(self.mode, (self.search, 1), self.count, self.shot_btn, self.scan_btn,
                                 self.folder_btn, clear, spacing=6, margins=(0, 0, 14, 0)),
                            (self.stack, 1), spacing=6))
        ctx.clipboard.changed.connect(self._changed)
        self._dirty = True
        self._just = None
        self._total = 0
        self.mode.set_index(0)
        self._sync_mode()

    def _sync_mode(self):
        """按分类切换两套工具条、内容区和页面高度。"""
        shots = self.mode.index == 1
        if shots:
            self.gallery.refresh()
        else:
            self.refresh()
        self.stack.setCurrentIndex(1 if shots else 0)
        self.shot_btn.setVisible(not shots)
        self.clear_btn.setVisible(not shots and self._total > 0)
        self.scan_btn.setVisible(shots)
        self.folder_btn.setVisible(shots)
        self.search.setVisible(not shots and self._total > 0)
        if shots:
            self.count.setText(self.gallery.label())
            self.set_height(380 if self.gallery.total() else 240)
        else:
            self.set_height(400 if self._total else 150)

    def _changed(self):
        self._dirty = True
        if self.active and self.mode.index == 0:
            self.refresh()

    def _query(self) -> str:
        return self.search.text().strip().lower()

    def refresh(self):
        self._dirty = False
        while self.list.count():
            it = self.list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        q = self._query()
        items = self.ctx.clipboard.items()
        n = 0
        for item in items:
            # 搜索只匹配文本条目：图片没有可搜的正文，留在列表里只会碍事
            if q and (item.get("kind") != "text" or q not in (item.get("text") or "").lower()):
                continue
            row = ClipRow(item)
            iid = item["id"]
            row.clicked.connect(lambda iid=iid, row=row: self._copy(iid, row))
            row.pin_toggled.connect(lambda iid=iid, it=item: self.ctx.clipboard.pin(iid, not it.get("pinned")))
            row.screen_clicked.connect(lambda it=item: self.ctx.actions.pin_clip(it))
            row.delete_clicked.connect(lambda iid=iid: self.ctx.clipboard.remove(iid))
            self.list.addWidget(row, n // 2, n % 2)
            if self._just and self._just[0] == iid and time.monotonic() - self._just[1] < 0.9:
                row.mark_copied()
            n += 1
        if q and n == 0:
            self.list.addWidget(Label("没有匹配的条目", 12.5, level=3,
                                      align=Qt.AlignmentFlag.AlignCenter), 0, 0, 1, 2)
        self.list.setRowStretch(max(1, (n + 1) // 2), 1)
        total = len(items)
        self._total = total
        if self.mode.index == 1:
            return                                    # 截图分类的计数归画廊自己管
        self.search.setVisible(total > 0)
        self.count.setText(f"{n} / {total} 条" if q else f"{total} 条")
        self.sc.setVisible(n > 0)
        self.clear_btn.setVisible(n > 0)
        self.set_height(400 if n > 0 else 150)        # 没有内容时回到默认高度

    def _copy(self, iid, row):
        """点击 = 复制到剪贴板（不粘贴）。"""
        self._just = (iid, time.monotonic())
        row.mark_copied()
        self.ctx.clipboard.copy(iid)

    def on_show(self):
        super().on_show()
        if self.mode.index == 1:
            self.gallery.refresh()
            self.count.setText(self.gallery.label())
        elif self._dirty:
            self.refresh()
            self.refresh()


class LiveView(QtWidgets.QWidget):
    """实时字幕：源语言小字（可点词查词）+ 译文大字，最新的在最下面；正在说的一句（草稿）实时更新。"""
    MAX = 80
    word_clicked = QtCore.Signal(object, dict)      # (Token, 所在字幕行)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []          # {sid, src, zh, final}
        self.partial = ""
        self.partial_zh = ""
        self.hint = ""
        self.tokens_fn = None               # text -> list[Token]（学习服务提供）
        self._hits: list[tuple[QtCore.QRectF, object, dict]] = []
        self._hover = None
        self.scroll = 0.0                   # 距离底部（最新一行）的滚动距离，0 = 跟随最新
        self._content_h = 0.0
        self._flow_cache: dict = {}
        self._latest_btn: QtCore.QRectF | None = None
        self.setMouseTracking(True)
        theme.changed.connect(self.update)

    def _find(self, sid):
        for r in reversed(self.rows):
            if r["sid"] == sid:
                return r
        return None

    def _row(self, sid):
        r = self._find(sid)
        if r is not None:
            return r
        r = {"sid": sid, "src": "", "zh": "", "final": False}
        self.rows.append(r)
        del self.rows[:-self.MAX]
        return r

    def on_segment(self, sid, text):
        before = self._content_h
        r = self._row(sid)
        r["src"] = text
        if not r["zh"] and self.partial_zh:
            r["zh"] = self.partial_zh          # 草稿译文先挂到这一句，等最终译文覆盖
        self.partial, self.partial_zh = "", ""
        self._grow(before)
        self.update()

    def on_live(self, sid, zh):
        r = self._find(sid)
        if r is None:
            self.partial_zh = zh               # 句子还没定稿：译文跟着草稿行显示，不单独成行
        elif not r["final"]:
            r["zh"] = zh
        self.update()

    def on_final(self, sid, zh):
        before = self._content_h
        r = self._row(sid)
        r["zh"], r["final"] = zh, True
        self._grow(before)
        self.update()

    def on_partial(self, text):
        self.partial = text
        self.update()

    def clear(self):
        self.rows, self.partial, self.partial_zh = [], "", ""
        self.scroll = 0.0
        self._flow_cache.clear()
        self.update()

    # ---------- 滚动：滚轮上翻看历史；有新内容时停在原处，点「回到最新」或滚到底恢复跟随 ----------
    def _max_scroll(self) -> float:
        return max(0.0, self._content_h - self.height() + 8)

    def wheelEvent(self, e):
        d = e.angleDelta().y() or e.pixelDelta().y()
        if not d:
            e.ignore()
            return
        self.scroll = clamp(self.scroll + d / 120.0 * 52.0, 0.0, self._max_scroll())
        self.update()
        e.accept()

    def _grow(self, before: float):
        """内容变高时：如果正在看历史，就把滚动量加上增量，保持画面不动。"""
        if self.scroll > 0:
            self._measure()
            self.scroll = clamp(self.scroll + (self._content_h - before), 0.0, self._max_scroll())

    # ---------- 源语言行：按词排版（可点击，仅日语有分词） ----------
    def _flow(self, text: str, w: float, fm: QtGui.QFontMetrics, clickable: bool):
        """返回 [(x, line_index, width, Token|None, piece)] 与行数（按文本 / 宽度缓存，分词只做一次）。"""
        key = (text, int(w), clickable)
        hit = self._flow_cache.get(key)
        if hit is not None:
            return hit
        res = self._flow_raw(text, w, fm, clickable)
        if len(self._flow_cache) > 400:
            self._flow_cache.clear()
        self._flow_cache[key] = res
        return res

    def _flow_raw(self, text: str, w: float, fm: QtGui.QFontMetrics, clickable: bool):
        toks = self.tokens_fn(text) if (clickable and self.tokens_fn) else []
        pieces = [(t.surface, t) for t in toks] if toks else [(ch, None) for ch in text]
        out, x, line = [], 0.0, 0
        for piece, tok in pieces:
            pw = fm.horizontalAdvance(piece)
            if x > 0 and x + pw > w:
                x, line = 0.0, line + 1
            out.append((x, line, pw, tok, piece))
            x += pw
        return out, line + 1

    def paintEvent(self, e):
        p = painter(self)
        w = self.width() - 8
        self._measure()
        self.scroll = clamp(self.scroll, 0.0, self._max_scroll())
        y = self.height() - 4 + self.scroll
        fj, fz = ui_font(12.5), ui_font(16, W.Medium)
        fmj, fmz = QtGui.QFontMetrics(fj), QtGui.QFontMetrics(fz)
        lh = fmj.height() + 1
        flags = int(Qt.AlignmentFlag.AlignLeft) | int(Qt.TextFlag.TextWordWrap)
        items = list(self.rows)
        if self.partial or self.partial_zh:
            items.append({"src": self.partial, "zh": self.partial_zh, "final": False, "draft": True})
        self._hits = []
        if not items:
            p.setFont(ui_font(13))
            p.setPen(theme.text3())
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.hint)
            return
        for it in reversed(items):
            zh = it.get("zh", "")
            hz = fmz.boundingRect(QtCore.QRect(0, 0, w, 10000), flags, zh).height() if zh else 0
            draft = bool(it.get("draft"))
            flow, nlines = self._flow(it.get("src", ""), w, fmj, not draft)
            hj = nlines * lh
            if y - hz - hj - 2 > self.height():          # 整条都在可见区下方（正在看历史）：跳过
                y -= hz + hj + 2 + 12
                continue
            y -= hz
            if zh:
                p.setFont(fz)
                p.setPen(theme.text(1.0 if it.get("final") else 0.8))
                p.drawText(QtCore.QRect(4, int(y), w, hz), flags, zh)
            y -= hj + 2
            p.setFont(fj)
            for x, line, pw, tok, piece in flow:
                r = QtCore.QRectF(4 + x, y + line * lh, pw, lh)
                hot = tok is not None and tok.clickable and self._hover is not None \
                    and self._hover[0] == it.get("sid") and self._hover[1] == (line, round(x))
                if hot:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(theme.hover())
                    p.drawRoundedRect(r.adjusted(-2, 0, 2, 0), 5, 5)
                p.setPen(theme.text3() if draft else (theme.text() if hot else theme.text2()))
                p.drawText(r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, piece)
                if tok is not None and tok.clickable and not draft and r.bottom() > 0:
                    self._hits.append((r, tok, it, (line, round(x))))
            y -= 12
            if y < 0:
                break
        # 正在看历史：右下角「回到最新」
        self._latest_btn = None
        if self.scroll > 1:
            f = ui_font(11.5, W.Medium)
            txt = "↓ 回到最新"
            bw = QtGui.QFontMetrics(f).horizontalAdvance(txt) + 22
            br = QtCore.QRectF(self.width() - bw - 6, self.height() - 30, bw, 24)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.card(1.8))
            p.drawRoundedRect(br, 12, 12)
            p.setFont(f)
            p.setPen(theme.text())
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, txt)
            self._latest_btn = br

    def _measure(self):
        """全部字幕的总高度（用于滚动范围）。"""
        w = self.width() - 8
        fj, fz = ui_font(12.5), ui_font(16, W.Medium)
        fmj, fmz = QtGui.QFontMetrics(fj), QtGui.QFontMetrics(fz)
        lh = fmj.height() + 1
        flags = int(Qt.AlignmentFlag.AlignLeft) | int(Qt.TextFlag.TextWordWrap)
        items = list(self.rows)
        if self.partial or self.partial_zh:
            items.append({"src": self.partial, "zh": self.partial_zh, "draft": True})
        total = 4.0
        for it in items:
            zh = it.get("zh", "")
            hz = fmz.boundingRect(QtCore.QRect(0, 0, w, 10000), flags, zh).height() if zh else 0
            _, nlines = self._flow(it.get("src", ""), w, fmj, not it.get("draft"))
            total += hz + nlines * lh + 2 + 12
        self._content_h = total

    def _hit(self, pos):
        for r, tok, row, key in self._hits:
            if r.contains(pos):
                return r, tok, row, key
        return None

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        new = (h[2].get("sid"), h[3]) if h else None
        if new != self._hover:
            self._hover = new
            self.setCursor(Qt.CursorShape.PointingHandCursor if h else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        if self._hover is not None:
            self._hover = None
            self.update()

    def mouseReleaseEvent(self, e):
        if self._latest_btn is not None and self._latest_btn.contains(e.position()):
            self.scroll = 0.0
            self.update()
            return
        h = self._hit(e.position())
        if h and e.button() == Qt.MouseButton.LeftButton:
            self.word_clicked.emit(h[1], h[2])


class LevelBar(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.v = 0.0
        self.setFixedSize(46, 8)

    def set_level(self, v):
        self.v = self.v * 0.6 + float(v) * 0.4
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(r, 4, 4)
        p.setBrush(theme.on_color())
        p.drawRoundedRect(QtCore.QRectF(0, 0, max(8, r.width() * min(1.0, self.v * 1.6)), r.height()), 4, 4)


class WordRow(Hoverable):
    """单词本的一行：单词【读音】 释义；右侧删除。"""
    delete_clicked = QtCore.Signal()

    def __init__(self, card, parent=None):
        super().__init__(parent)
        self.card = card
        self.setFixedHeight(50)
        self.setMouseTracking(True)
        self._hot = False

    def _del_rect(self):
        return QtCore.QRectF(self.width() - 32, (self.height() - 26) / 2, 26, 26)

    def mouseMoveEvent(self, e):
        hot = self._del_rect().contains(e.position())
        if hot != self._hot:
            self._hot = hot
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._del_rect().contains(e.position()):
            self.delete_clicked.emit()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.7 + 0.8 * self._hover.x))
        p.drawRoundedRect(r, 14, 14)
        c = self.card
        x = r.x() + 14
        p.setFont(ui_font(15, W.DemiBold))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(QtCore.QRectF(x, r.y(), 200, r.height()), Qt.AlignmentFlag.AlignVCenter, c.word)
        x += fm.horizontalAdvance(c.word) + 6
        if c.reading and c.reading != c.word:
            p.setFont(ui_font(12))
            p.setPen(theme.on_color())
            rd = f"【{c.reading}】"
            p.drawText(QtCore.QRectF(x, r.y(), 200, r.height()), Qt.AlignmentFlag.AlignVCenter, rd)
            x += QtGui.QFontMetrics(p.font()).horizontalAdvance(rd) + 8
        tw = r.right() - 44 - x
        meaning = (c.meaning or "").splitlines()[0] if c.meaning else ""
        p.setFont(ui_font(12.5))
        p.setPen(theme.text2())
        p.drawText(QtCore.QRectF(x, r.y(), max(0, tw), r.height()), Qt.AlignmentFlag.AlignVCenter,
                   QtGui.QFontMetrics(p.font()).elidedText(meaning, Qt.TextElideMode.ElideRight, int(max(0, tw))))
        if self._hover.x > 0.05:
            dr = self._del_rect()
            if self._hot:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.hover())
                p.drawEllipse(dr)
            p.setFont(icon_font(11))
            p.setPen(theme.text(0.9 if self._hot else 0.45))
            p.drawText(dr, Qt.AlignmentFlag.AlignCenter, G.CLOSE)


class WordbookView(QtWidgets.QWidget):
    """单词本：搜索 / 查新词、删除；数据留在本机 SQLite。"""
    def __init__(self, ctx, lookup_cb, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.lookup_cb = lookup_cb
        self.search = LineEdit("搜索单词本 · 回车查词")
        self.search.textChanged.connect(lambda _: self.refresh())
        self.search.returnPressed.connect(lambda: self.lookup_cb(self.search.text().strip(), {}))
        self.count = Label("", 11.5, level=3)
        self.sc = ScrollArea()
        self.list = QtWidgets.QVBoxLayout(self.sc.inner)
        self.list.setContentsMargins(0, 0, 4, 0)
        self.list.setSpacing(6)
        self.setLayout(vbox(self.search, hbox(None, self.count, spacing=6),
                            (self.sc, 1), spacing=8))
        ctx.learn.changed.connect(self._changed)
        self._dirty = True

    def want_focus(self, cb):
        self.search.focus_wanted.connect(cb)

    def _changed(self):
        self._dirty = True
        if self.isVisible():
            self.refresh()

    def showEvent(self, e):
        if self._dirty:
            self.refresh()

    def refresh(self):
        self._dirty = False
        while self.list.count():
            it = self.list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        cards = self.ctx.learn.cards(self.search.text().strip())
        for c in cards[:200]:
            row = WordRow(c)
            row.clicked.connect(lambda c=c: self.lookup_cb(c.word, {"sentence": c.sentence, "sentence_zh": c.sentence_zh}))
            row.delete_clicked.connect(lambda cid=c.id: self.ctx.learn.delete([cid]))
            self.list.addWidget(row)
        if not cards:
            self.list.addWidget(Label("空", 12.5, level=3,
                                      align=Qt.AlignmentFlag.AlignCenter))
        self.list.addStretch(1)
        self.count.setText(f"{len(cards)} 个词")


class HistoryRow(Hoverable):
    """一条翻译历史：源文小字 + 译文；点一下回填输入框。"""
    clicked = QtCore.Signal(dict)

    def __init__(self, rec: dict, parent=None):
        super().__init__(parent)
        self.rec = rec
        self.setMinimumHeight(58)
        self.setMouseTracking(True)
        self.setToolTip("点击把这条放回翻译框")

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        sc = self.press_scale()
        p.translate(r.center())
        p.scale(sc, sc)
        p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.55 + 0.7 * self._hover.x))
        p.drawRoundedRect(r, 14, 14)
        src = " ".join((self.rec.get("src") or "").split())
        dst = " ".join((self.rec.get("dst") or "").split())
        p.setPen(theme.text2(0.85))
        p.setFont(ui_font(11.5))
        p.drawText(QtCore.QRectF(r.x() + 12, r.y() + 6, r.width() - 24, 16),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   src[:200])
        p.setPen(theme.text())
        p.setFont(ui_font(13))
        p.drawText(QtCore.QRectF(r.x() + 12, r.y() + 24, r.width() - 24, r.height() - 30),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop), dst[:300])

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.rec)
            return
        super().mouseReleaseEvent(e)


class TranslationHistoryView(QtWidgets.QWidget):
    """翻译历史：本地 data/translate_history.json，最多 HISTORY_MAX 条。

    以前这份数据只写不读——用户既看不见也清不掉，白占磁盘。
    """
    def __init__(self, ctx, restore_cb, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.restore_cb = restore_cb
        self.search = LineEdit("搜索历史")
        self.search.textChanged.connect(lambda _: self.refresh())
        clear = IconButton(G.TRASH, 30, 12, "清空历史")
        clear.clicked.connect(self._clear)
        self.count = Label("", 11.5, level=3)
        self.sc = ScrollArea()
        self.list = QtWidgets.QVBoxLayout(self.sc.inner)
        self.list.setContentsMargins(0, 0, 4, 0)
        self.list.setSpacing(6)
        self.setLayout(vbox(self.search, hbox(None, self.count, clear, spacing=6),
                            (self.sc, 1), spacing=8))
        self._dirty = True

    def want_focus(self, cb):
        self.search.focus_wanted.connect(cb)

    def showEvent(self, e):
        if self._dirty:
            self.refresh()

    def _clear(self):
        self.ctx.translate.clear_history()
        self.refresh()

    def refresh(self):
        self._dirty = False
        while self.list.count():
            it = self.list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        q = self.search.text().strip().lower()
        rows = list(getattr(self.ctx.translate, "history", []) or [])
        if q:
            rows = [r for r in rows
                    if q in (r.get("src") or "").lower() or q in (r.get("dst") or "").lower()]
        for rec in rows[:60]:
            row = HistoryRow(rec)
            row.clicked.connect(self.restore_cb)
            self.list.addWidget(row)
        if not rows:
            self.list.addWidget(Label("没有匹配的记录" if q else "还没有翻译记录", 12.5, level=3,
                                      align=Qt.AlignmentFlag.AlignCenter))
        self.list.addStretch(1)
        total = len(getattr(self.ctx.translate, "history", []) or [])
        self.count.setText(f"{len(rows)} / {total} 条" if q else f"{total} 条")


class TranslatePage(Page):
    key, glyph, title, height = "trans", G.TRANSLATE, "翻译", 330

    def __init__(self, ctx):
        super().__init__(ctx)
        self.req = -1
        self.input = TextEdit("")
        self.input.setFixedHeight(86)
        self.input.focus_wanted.connect(self.want_focus)
        self.input.submit.connect(self.go)
        go = PillButton("翻译", G.TRANSLATE, height=30, primary=True)
        go.clicked.connect(self.go)
        clipb = PillButton("翻译剪贴板", G.CLIP, height=30)
        clipb.clicked.connect(lambda: ctx.actions.translate_clipboard(show_page=True))
        self.copy = IconButton(G.COPY, 30, 13, "复制译文")
        self.copy.clicked.connect(self._copy)
        self.out_card = Card(radius=16)
        self.out = QtWidgets.QLabel()
        self.out.setWordWrap(True)
        self.out.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.out.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.out.setFont(ui_font(15, W.Medium))
        sc = ScrollArea()
        lay = QtWidgets.QVBoxLayout(sc.inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.out)
        lay.addStretch(1)
        self.state = Label("", 11, level=3)
        # 从输入框里的词查词加卡：选中哪个词就查哪个，没选就按源语言取第一个实词
        self.add_btn = PillButton("加入单词本", G.ADD, height=30)
        self.add_btn.clicked.connect(self._add_from_text)
        self._auto_add = ""        # 先翻译、拿到译文后自动加词的那个词
        self._auto_sentence = ""
        self.out_card.setLayout(vbox(hbox(self.state, None, self.copy),
                                     (sc, 1), spacing=2, margins=(14, 6, 8, 10)))
        text_w = QtWidgets.QWidget()
        text_w.setLayout(vbox(self.input, hbox(go, clipb, self.add_btn, None, spacing=6),
                              (self.out_card, 1), spacing=8))

        # 实时字幕（移植自译声：系统声音 → 语音识别 → 翻译）
        self.live_btn = PillButton("开始聆听", G.LIVE, height=30, primary=True)
        self.live_btn.clicked.connect(lambda: ctx.live.toggle())
        self.dl_btn = PillButton("下载模型", G.DOWN, height=30)
        self.dl_btn.clicked.connect(self._download_clicked)
        self.live_status = Label("", 11.5, level=3)
        self.level = LevelBar()
        clear = IconButton(G.TRASH, 30, 12, "清空")
        self.view = LiveView()
        self.view.hint = ""
        clear.clicked.connect(self.view.clear)
        live_card = Card(radius=16)
        live_card.setLayout(vbox((self.view, 1), margins=(10, 8, 10, 8)))
        live_w = QtWidgets.QWidget()
        live_w.setLayout(vbox(hbox(self.live_btn, self.dl_btn, self.level, self.live_status, None, clear, spacing=8),
                              (live_card, 1), spacing=8))

        # 查词与单词本
        from ..lookup import LookupPopup
        self.popup = LookupPopup(ctx.learn)
        self.view.word_clicked.connect(self._word_clicked)   # tokens_fn 由 _sync_langs 按源语言设置
        self.book = WordbookView(ctx, self.lookup)
        self.book.want_focus(self.want_focus)
        # 翻译历史：数据一直在落盘（services/translate.py），这里终于有人读它
        self.history = TranslationHistoryView(ctx, self._restore_history)
        self.history.want_focus(self.want_focus)

        self.mode = Segmented(["文本", "实时字幕", "单词本", "历史"])
        self.mode.setFixedWidth(300)
        # 语言方向：和设置页那份是同一对配置键，两边改了互相回填
        self.lang_from = Combo([], width=96)
        self.lang_to = Combo([], width=96)
        self.lang_from.changed.connect(lambda i: self._pick_lang("translate.from", i))
        self.lang_to.changed.connect(lambda i: self._pick_lang("translate.to", i))
        # 翻译服务：点一下在 DeepSeek 与有道之间切换（写回 config.json → translate.provider）
        self.prov = PillButton("", height=24, min_width=128)
        self.prov.clicked.connect(self._toggle_provider)
        self._sync_provider()
        self.modes = QtWidgets.QStackedWidget()
        self.modes.addWidget(text_w)
        self.modes.addWidget(live_w)
        self.modes.addWidget(self.book)
        self.modes.addWidget(self.history)
        self.mode.changed.connect(self.modes.setCurrentIndex)
        self.setLayout(vbox(
            hbox(self.mode, None, self.lang_from, Label("→", 12, level=3), self.lang_to, self.prov, spacing=6),
            (self.modes, 1), spacing=8))

        lv = ctx.live
        lv.segment.connect(self.view.on_segment)
        lv.live_zh.connect(self.view.on_live)
        lv.final_zh.connect(self.view.on_final)
        lv.partial.connect(self.view.on_partial)
        lv.level.connect(self.level.set_level)
        lv.status.connect(self.live_status.setText)
        lv.error.connect(lambda m: self.live_status.setText(m))
        lv.running_changed.connect(self._live_state)
        lv.downloading_changed.connect(self._dl_state)
        lv.models_changed.connect(self._models_state)
        theme.changed.connect(self._style)
        self._sync_langs()
        self._sync_models()
        self._style()
        ctx.translate.delta.connect(self._delta)
        ctx.translate.finished.connect(self._done)
        ctx.translate.failed.connect(self._fail)
        self._buf = ""
        # 输入框右上角的清空按钮（有内容时才出现）
        self.clear_btn = IconButton(G.CLOSE, 24, 10, "清空", self.input)
        self.clear_btn.clicked.connect(self._clear_all)
        self.clear_btn.hide()
        self.input.textChanged.connect(self._sync_clear)
        self.input.installEventFilter(self)

    def lookup(self, word: str, ctx: dict):
        if not word:
            return
        self.popup.island = self.island
        self.popup.show_for(word, sentence=ctx.get("sentence", ""), sentence_zh=ctx.get("sentence_zh", ""))

    def _pick_word(self, src: str) -> str:
        """取要查的词：输入框里选中的优先；没选就按源语言取句首第一个实词。"""
        cur = self.input.textCursor()
        if cur.hasSelection():
            sel = cur.selectedText().replace("\u2029", " ").strip()
            if sel:
                return sel
        text = self.input.toPlainText().strip()
        if not text:
            return ""
        if src == langs.AUTO or src == "ja":
            # 日语（自动检测也按日语试）走 fugashi 分词挑实词，比按空格切准
            toks = [t for t in self.ctx.learn.tokens(text) if t.clickable]
            if toks:
                return toks[0].lemma or toks[0].surface
        # 拉丁/西里尔等有空格的语言：取第一个词
        m = re.search(r"[^\W\d_][\w'’-]*", text)
        if m and not re.search(r"[\u4e00-\u9fff]", m.group(0)):
            return m.group(0)
        # 中文等无空格语言没法可靠自动切词，交给用户选
        return ""

    def _add_from_text(self):
        """从输入框取词查词 → 弹出释义 → 加入单词本（句子自动带上译文）。

        日语优先走本地词典；词典没装（或不是日语源）时用「这句的译文」当释义，
        还没译文就先翻这一句，回来再补，不让加词这条路断在缺词典上。
        """
        src = langs.normalize(cfg.get("translate.from"), "ja")
        word = self._pick_word(src)
        if not word:
            self.state.setText("先在输入框里选中要加入的那个词")
            return
        sentence = self.input.toPlainText().strip()
        zh = self.out.text().strip()
        self.popup.island = self.island
        self.popup.show_for(word, sentence=sentence, sentence_zh=zh)
        if self.popup._entries or self.popup._error_kind == "other":
            return                       # 有词典释义：直接在弹窗里点「加入单词本」
        if zh:
            self._offer(zh)
            return
        # 还没译文：先翻这一句，拿到译文再补释义
        self._auto_add = word
        self._auto_sentence = sentence
        self.state.setText("先翻这一句，拿到译文再加词…")
        self.ctx.actions.translate_text(sentence, show_page=True)

    def _offer(self, zh: str):
        """没词典释义时，把译文当释义摆进弹窗；点按钮就按这个释义写进单词本。"""
        meaning = self._fallback_meaning(zh)
        if meaning:
            self.popup.set_fallback(meaning)

    @staticmethod
    def _fallback_meaning(zh: str) -> str:
        """没词典时能给出的释义：取译文第一句。"""
        first = (zh or "").strip().splitlines()
        return first[0].strip() if first else ""

    def _word_clicked(self, tok, row):
        self.popup.island = self.island
        self.popup.show_for(tok.lemma or tok.surface, surface=tok.surface, reading=tok.reading, pos=tok.pos,
                            sentence=row.get("src", ""), sentence_zh=row.get("zh", ""),
                            audio=self.ctx.live.clip(row.get("sid", "")))
        # 词典没装时，字幕这行自带译文，直接拿来当释义，点词照样能加
        if not self.popup._entries and self.popup._error_kind != "other":
            self._offer(row.get("zh", ""))

    def _sync_clear(self):
        self.clear_btn.setVisible(bool(self.input.toPlainText().strip()))
        self._place_clear()

    def _place_clear(self):
        self.clear_btn.move(self.input.width() - self.clear_btn.width() - 8, 6)
        self.clear_btn.raise_()

    def eventFilter(self, obj, ev):
        if obj is self.input and ev.type() == QtCore.QEvent.Type.Resize:
            self._place_clear()
        return False

    def _clear_all(self):
        self.ctx.translate.cancel() if hasattr(self.ctx.translate, "cancel") else None
        self.req = -1
        self.input.clear()
        self.out.setText("")
        self.state.setText("")

    def show_live(self):
        self.mode.set_index(1)
        self.modes.setCurrentIndex(1)

    # ---------- 翻译服务切换 ----------
    def _sync_provider(self):
        name = str(cfg.get("translate.provider") or "deepseek").lower()
        if name == "youdao":
            mode = str(cfg.get("translate.youdao.mode") or "nmt").lower()
            self.prov.set_text(f"有道 · {'大模型' if mode == 'llm' else '文本'}")
            has = bool(str(cfg.get("translate.youdao.app_key") or "").strip()
                       and str(cfg.get("translate.youdao.app_secret") or "").strip())
        else:
            self.prov.set_text("DeepSeek")
            has = bool(self.ctx.translate.has_key()) if hasattr(self.ctx.translate, "has_key") else True
        self.prov.primary = has                     # 没配好凭据时按钮变灰，点一下还是能切
        self.prov.setToolTip("点击切换翻译服务：DeepSeek ⇄ 有道")
        self.prov.update()

    def _toggle_provider(self):
        cur = str(cfg.get("translate.provider") or "deepseek").lower()
        cfg.set("translate.provider", "youdao" if cur != "youdao" else "deepseek")
        self._sync_provider()
        # 有道没填密钥时直接把配置推给用户，省得去翻 JSON
        if (str(cfg.get("translate.provider")) == "youdao"
                and not str(cfg.get("translate.youdao.app_key") or "").strip()):
            self.state.setText("未填有道密钥：config.json → translate.youdao")

    def showEvent(self, e):
        self._sync_langs()
        self._sync_models()
        super().showEvent(e)

    def _download_clicked(self):
        if self.ctx.live.downloading:
            self.ctx.live.cancel_download()
        else:
            self.ctx.live.download()

    def _sync_langs(self):
        src = langs.normalize(cfg.get("translate.from"), "ja")
        dst = langs.normalize(cfg.get("translate.to"), "zh")
        self.input.setPlaceholderText(f"输入{langs.prompt_name(src)}，回车翻译")
        self._fill_lang_combos(src, dst)
        # 点词查词依赖 fugashi 分词 + Yomitan 日语词典，只有日语源能点；
        # 其他语言照常显示字幕，只是不做可点击切词（不假装支持）。
        self.view.tokens_fn = self.ctx.learn.tokens if src == "ja" else None
        self._sync_hint()

    def _fill_lang_combos(self, src: str, dst: str):
        """按配置回填顶部那两个语言下拉；emit=False，不会反过来改配置。"""
        for cb, opts, cur in ((self.lang_from, _lang_opts(True), src),
                              (self.lang_to, _lang_opts(False), dst)):
            texts = [t for t, _ in opts]
            if cb.items != texts:
                cb.set_items(texts)
            codes = [c for _, c in opts]
            cb.set_index(codes.index(cur) if cur in codes else 0)

    def _pick_lang(self, key: str, i: int):
        opts = _lang_opts(key == "translate.from")
        if not 0 <= i < len(opts):
            return
        code = opts[i][1]
        if langs.normalize(cfg.get(key), "") == code:
            return
        cfg.set(key, code)
        self._sync_langs()
        # 设置页那两个下拉跟着变（它那边 set_index(emit=False)，不会绕回来）
        page = (getattr(self.ctx, "pages", None) or {}).get("cfg")
        if page is not None and hasattr(page, "_sync_dir_ui"):
            page._sync_dir_ui()

    def _sync_hint(self):
        src = langs.normalize(cfg.get("translate.from"), "ja")
        model = live_models.selected()
        what = "视频" if src == langs.AUTO else f"{langs.prompt_name(src)}视频"
        if self.ctx.live.downloading:
            self.view.hint = f"正在下载{model.name}…"
            return
        ok, msg = self.ctx.live.available()
        if not ok:
            # 语言不匹配时先提示换模型，避免让人下完几百 MB 才发现开不起来
            self.view.hint = msg if model.present() else (
                msg if not live_models.supports(model, src)
                else f"播放{what}后，先点「下载模型」（约 {model.size_mb}MB），再点「开始聆听」")
            return
        self.view.hint = f"播放{what}后点「开始聆听」"

    def _sync_models(self):
        present = self.ctx.live.models_present()
        self.dl_btn.setVisible(not present)
        ok, _ = self.ctx.live.available()
        self.live_btn.setEnabled(ok or self.ctx.live.running)
        self._sync_hint()
        self.view.update()

    def _models_state(self, ok: bool):
        self._sync_models()

    def _dl_state(self, on: bool):
        if on:
            self.dl_btn.set_text("取消下载")
            self.dl_btn.primary = False
            self.live_btn.setEnabled(False)
        else:
            self.dl_btn.set_text("下载模型")
            self.dl_btn.primary = True
            self._sync_models()
        self.dl_btn.update()
        self._sync_hint()
        self.view.update()

    def _live_state(self, on: bool):
        self.live_btn.set_text("停止聆听" if on else "开始聆听")
        self.live_btn.primary = not on
        self.live_btn.update()
        if on:
            self.live_status.setText("正在聆听系统声音…")
        else:
            self.level.set_level(0)
            self.live_status.setText("")
        self._sync_models()

    def _style(self):
        # 带选择器：无选择器的 QSS 会连子控件一起改，QToolTip 调色板会被解析成全透明
        self.out.setStyleSheet(f"QLabel{{color:{theme.qss_color(theme.text())};background:transparent}}")

    def go(self):
        txt = self.input.toPlainText().strip()
        if txt:
            self.ctx.actions.translate_text(txt, show_page=True)

    def start(self, text: str, req: int):
        if self.input.toPlainText().strip() != text.strip():
            self.input.setPlainText(text)
        self.req = req
        self._buf = ""
        self.out.setText("")
        self.state.setText("翻译中…")

    def _delta(self, rid, piece):
        if rid == self.req:
            self._buf += piece
            self.out.setText(self._buf)

    def _done(self, rid, text):
        if rid == self.req:
            self.out.setText(text)
            self.state.setText("")
            self._flush_auto_add(text)
            self.history._dirty = True          # 刚翻完，历史里多了一条
            if self.history.isVisible():
                self.history.refresh()

    def _restore_history(self, rec: dict):
        """点历史：把源文放回输入框、译文放回结果卡（不重新请求，省 token）。"""
        src = rec.get("src") or ""
        dst = rec.get("dst") or ""
        if not src:
            return
        self.mode.set_index(0)
        self.modes.setCurrentIndex(0)
        self.input.setPlainText(src)
        self.req = -1
        self._buf = dst
        self.out.setText(dst)
        self.state.setText("历史记录")

    def _fail(self, rid, err):
        if rid == self.req:
            self.state.setText("")
            self.out.setText(f"翻译失败：{err}")
            self._auto_add = ""

    def _flush_auto_add(self, zh: str):
        """「加入单词本」时还没译文 → 翻译回来之后补上释义，弹窗直接进入可加状态。"""
        word, self._auto_add = self._auto_add, ""
        if not word:
            return
        sentence = self._auto_sentence or self.input.toPlainText().strip()
        self._auto_sentence = ""
        if not (zh or "").strip():
            return
        self.popup.island = self.island
        self.popup.show_for(word, sentence=sentence, sentence_zh=zh)
        if not self.popup._entries:
            self._offer(zh)

    def _copy(self):
        QtGui.QGuiApplication.clipboard().setText(self.out.text())
        self.state.setText("已复制")
