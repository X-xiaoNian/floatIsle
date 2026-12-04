# -*- coding: utf-8 -*-
"""本地 OCR（Windows.Media.Ocr）。

只做一件事：把一张 QImage 变成文字。截图工具条的「识别并翻译」和拖进岛里的
图片走的就是这里，保证两条路径识别结果完全一致。

设计取舍：
- 用系统自带的 Windows.Media.Ocr：不引第三方识别库、不联网、不落临时文件。
- winrt 的模块按需加载，缺包时 ``available()`` 返回 False，调用方降级到「不支持」，
  不要在 import 阶段把整个应用炸掉。
- WinRT 的异步等待不能在主线程直接 ``asyncio.run``（Qt 主线程里会死锁），
  这里自带一个常驻后台线程跑事件循环，所以 ``recognize()`` 在哪个线程调都安全；
  它本身是阻塞的（一张截图约 60–300ms），界面侧仍建议走 ``core.bg.run_bg``。
"""
from __future__ import annotations

import asyncio
import threading

from PySide6 import QtGui

# 引擎有内部语言包，重复创建很贵；进程内留一个（首次使用时建）。
_ENGINE = None
_ENGINE_LOCK = threading.Lock()
_ENGINE_STATE = 0          # 0 = 未探测 / 1 = 可用 / -1 = 不可用

# OCR 专用的后台事件循环（daemon 线程，进程退出即回收）
_LOOP = None
_LOOP_LOCK = threading.Lock()


def _imports():
    """按需拿 winrt 类型；缺包返回 None。"""
    try:
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    except Exception:  # noqa: BLE001
        return None
    return OcrEngine, BitmapDecoder, DataWriter, InMemoryRandomAccessStream


def available() -> bool:
    """系统是否装好了 OCR（有识别语言包）。"""
    global _ENGINE, _ENGINE_STATE
    if _ENGINE_STATE:
        return _ENGINE_STATE > 0
    mods = _imports()
    if mods is None:
        _ENGINE_STATE = -1
        return False
    OcrEngine = mods[0]
    try:
        engine = OcrEngine.try_create_from_user_profile_languages()
    except Exception:  # noqa: BLE001
        _ENGINE_STATE = -1
        return False
    if engine is None:
        _ENGINE_STATE = -1
        return False
    with _ENGINE_LOCK:
        _ENGINE = engine
        _ENGINE_STATE = 1
    return True


def _png_bytes(img: QtGui.QImage) -> bytes:
    from PySide6 import QtCore

    buf = QtCore.QBuffer()
    buf.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    data = bytes(buf.data())
    buf.close()
    return data


async def _recognize_async(payload: bytes) -> str:
    mods = _imports()
    if mods is None or _ENGINE is None:
        return ""
    _, BitmapDecoder, DataWriter, InMemoryRandomAccessStream = mods
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(payload)
    await writer.store_async()
    await writer.flush_async()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    result = await _ENGINE.recognize_async(bitmap)
    return (result.text or "").strip()


def _loop() -> asyncio.AbstractEventLoop:
    """拿（或懒建）OCR 专用事件循环。"""
    global _LOOP
    with _LOOP_LOCK:
        if _LOOP is not None:
            return _LOOP
        loop = asyncio.new_event_loop()
        th = threading.Thread(target=loop.run_forever, name="floatisle-ocr", daemon=True)
        th.start()
        _LOOP = loop
        return loop


def recognize(img: QtGui.QImage) -> str:
    """识别一张图，返回按行拼好的纯文本（识别不出返回空串）。"""
    if img is None or img.isNull():
        return ""
    if not available():
        return ""
    # 太大先缩：超过 MaxImageDimension（10000）引擎会直接抛
    limit = 4000
    if img.width() > limit or img.height() > limit:
        from PySide6 import QtCore

        img = img.scaled(
            limit, limit,
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )
    try:
        payload = _png_bytes(img)
        fut = asyncio.run_coroutine_threadsafe(_recognize_async(payload), _loop())
        return fut.result(timeout=20.0) or ""
    except Exception:  # noqa: BLE001
        return ""


def lines_of(img: QtGui.QImage) -> list[str]:
    """按行切好的识别结果；界面要分行排版时用这个。"""
    text = recognize(img)
    if not text:
        return []
    return [ln for ln in text.splitlines() if ln.strip()]
