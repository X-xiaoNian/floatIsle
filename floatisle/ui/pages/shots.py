# -*- coding: utf-8 -*-
"""截图画廊：剪贴板页的「截图」分类，把 snip 落盘的 PNG 摆成缩略图网格。

以前截图只能去资源管理器翻 `data/snips`（或配置里改过的保存目录），应用里没有入口。
这里只读目录：不复制文件、不改命名，删除也是直接删原文件。
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.config import DATA_DIR, cfg, expand
from ..theme import G, icon_font, theme, ui_font
from ..widgets import Hoverable, Label, ScrollArea, painter, vbox

MAX_SHOTS = 60          # 一页最多画这么多张；再多就只留最近的
TILE = 132              # 缩略图边长（逻辑像素）


def shots_dir(ctx) -> Path:
    """和 snip.service.save_dir() 同一套解析：配置优先，否则 data/snips。"""
    snip = getattr(ctx, "snip", None)
    if snip is not None:
        try:
            return snip.save_dir()
        except Exception:      # noqa: BLE001
            pass
    raw = str(cfg.get("snip.save_dir") or "").strip()
    if raw:
        return Path(expand(raw))
    return DATA_DIR / "snips"


def list_pngs(directory: Path) -> list[Path]:
    try:
        files = [p for p in directory.iterdir() if p.suffix.lower() == ".png" and p.is_file()]
    except OSError:
        return []

    def key(p: Path):
        try:
            return (p.stat().st_mtime, p.name)
        except OSError:
            return (0.0, p.name)

    # 新的在前；同一秒落盘的两张靠文件名（里面就带时间戳）定序，避免顺序抖动
    files.sort(key=key, reverse=True)
    return files


class ShotTile(Hoverable):
    """一张截图的缩略图：点击复制到剪贴板，右键在资源管理器里定位。"""
    clicked = QtCore.Signal(object)
    menu_requested = QtCore.Signal(object)

    def __init__(self, path: Path, parent=None):
        super().__init__(parent)
        self.path = path
        self.pm: QtGui.QPixmap | None = None
        self.setFixedSize(TILE, TILE + 26)
        self.setToolTip(f"{path.name}\n点击复制 · 右键更多")
        self._load()

    def _load(self):
        img = QtGui.QImage(str(self.path))
        if img.isNull():
            return
        dpr = 2.0
        px = int(TILE * dpr)
        # 先按「短边铺满」缩放，再从正中裁一块正方形 —— 负偏移的 drawPixmap 不被接受
        scaled = img.scaled(px, px, QtCore.Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            QtCore.Qt.TransformationMode.SmoothTransformation)
        sw, sh = scaled.width(), scaled.height()
        src = QtCore.QRectF((sw - px) / 2.0, (sh - px) / 2.0, px, px)
        out = QtGui.QPixmap(px, px)
        out.fill(QtCore.Qt.GlobalColor.transparent)
        p = QtGui.QPainter(out)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        path = QtGui.QPainterPath()
        path.addRoundedRect(QtCore.QRectF(0, 0, px, px), 10 * dpr, 10 * dpr)
        p.setClipPath(path)
        p.drawImage(QtCore.QRectF(0, 0, px, px), scaled, src)
        p.end()
        out.setDevicePixelRatio(dpr)
        self.pm = out

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(0, 0, TILE, TILE).adjusted(1, 1, -1, -1)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(theme.card(0.55 + 0.6 * self._hover.x))
        p.drawRoundedRect(r, 10, 10)
        if self.pm is not None:
            p.drawPixmap(1, 1, self.pm)
        else:
            p.setFont(icon_font(20))
            p.setPen(theme.text3())
            p.drawText(r, QtCore.Qt.AlignmentFlag.AlignCenter, G.IMAGE)
        p.setFont(ui_font(10.5))
        p.setPen(theme.text3())
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(QtCore.QRectF(2, TILE + 2, TILE - 4, 20),
                   QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self.path.stem, QtCore.Qt.TextElideMode.ElideMiddle, TILE - 6))

    def mouseReleaseEvent(self, e):
        if e.button() == QtCore.Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.path)
            return
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e):
        self.menu_requested.emit(self.path)
        e.accept()


class ShotGallery(QtWidgets.QWidget):
    """截图网格本体。计数与工具栏由外层（剪贴板页）统一摆放。"""

    def __init__(self, ctx, page=None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.page = page                 # 外层页面，用来拿 island（提示气泡）与 want_focus
        self.sc = ScrollArea()
        self.grid = QtWidgets.QGridLayout(self.sc.inner)
        self.grid.setContentsMargins(0, 0, 4, 0)
        self.grid.setSpacing(10)
        self.setLayout(vbox((self.sc, 1)))
        self._sig: tuple | None = None
        self._cols = 0
        self._n = 0
        self._extra = 0

    # --- 对外 ---
    def invalidate(self):
        """强制下次 refresh 重画（目录内容或可用宽度变了）。"""
        self._sig = None
        self._cols = 0

    def total(self) -> int:
        return self._n

    def label(self) -> str:
        if not self._n:
            return "0 张"
        return f"{self._n} 张" + (f"（显示最近 {MAX_SHOTS}）" if self._extra > 0 else "")

    def cols(self) -> int:
        return max(1, (self.width() - 20) // (TILE + 10)) if self.width() > 50 else 4

    def resizeEvent(self, e):
        super().resizeEvent(e)
        c = self.cols()
        if c != self._cols:          # 宽度变了要重排，不然列数停在旧值上
            self._cols = c
            self._sig = None
            self.refresh()


    def open_dir(self):
        d = shots_dir(self.ctx)
        try:
            d.mkdir(parents=True, exist_ok=True)
            os.startfile(str(d))      # noqa: S606
        except OSError:
            pass

    def refresh(self):
        d = shots_dir(self.ctx)
        files = list_pngs(d)
        sig = tuple((str(p), p.stat().st_mtime) for p in files[:MAX_SHOTS])
        if sig == self._sig:
            return
        self._sig = sig
        self._cols = self.cols()
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        cols = self._cols
        shown = files[:MAX_SHOTS]
        for i, p in enumerate(shown):
            t = ShotTile(p)
            t.clicked.connect(self._copy)
            t.menu_requested.connect(self._menu)
            self.grid.addWidget(t, i // cols, i % cols)
        for k in range(cols):
            self.grid.setColumnStretch(k, 1)
        if not files:
            self.grid.addWidget(Label("还没有截图 · 按 F1 截一张", 12.5, level=3,
                                      align=QtCore.Qt.AlignmentFlag.AlignCenter), 0, 0, 1, cols)
        self.grid.setRowStretch(len(shown) // cols + 1, 1)
        self._n = len(files)
        self._extra = len(files) - len(shown)

    # --- 内部 ---
    def _island(self):
        return getattr(self.page, "island", None)

    def _copy(self, path: Path):
        img = QtGui.QImage(str(path))
        if img.isNull():
            return
        QtGui.QGuiApplication.clipboard().setImage(img)
        island = self._island()
        if island is not None:
            island.activity({"glyph": G.COPY, "title": "已复制截图", "sub": path.name}, 2.0)

    def _menu(self, path: Path):
        from .system import styled_menu
        m = styled_menu(self)
        m.addAction("复制到剪贴板").triggered.connect(lambda: self._copy(path))
        m.addAction("在资源管理器中显示").triggered.connect(
            lambda: os.system(f'explorer /select,"{path}"'))     # noqa: S605
        m.addSeparator()
        m.addAction("删除").triggered.connect(lambda: self._delete(path))
        island = self._island()
        if island is not None:
            island.locks.add("menu")
            m.aboutToHide.connect(lambda: island.locks.discard("menu"))
        m.popup(QtGui.QCursor.pos())

    def _delete(self, path: Path):
        try:
            path.unlink()
        except OSError:
            pass
        self._sig = None
        self.refresh()
        if self.page is not None:
            self.page._sync_mode()