# -*- coding: utf-8 -*-
"""后台执行小工具：线程池跑阻塞任务，结果通过 Qt 信号回到主线程。"""
from __future__ import annotations

import subprocess
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from PySide6 import QtCore

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="floatisle")

CREATE_NO_WINDOW = 0x08000000


class _Invoker(QtCore.QObject):
    call = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(lambda fn: fn(), QtCore.Qt.ConnectionType.QueuedConnection)


_invoker: _Invoker | None = None


def init() -> None:
    """必须在主线程、QApplication 创建之后调用一次（让调度对象归属主线程）。"""
    global _invoker
    if _invoker is None:
        _invoker = _Invoker()
        app = QtCore.QCoreApplication.instance()
        if app is not None:
            _invoker.moveToThread(app.thread())


def ui(fn: Callable[[], None]) -> None:
    """在主线程执行 fn（可在任意线程调用）。"""
    if _invoker is None:
        init()
    _invoker.call.emit(fn)


def on_ui_thread() -> bool:
    """当前线程是否 Qt 主线程（插件事件分发用）。"""
    app = QtCore.QCoreApplication.instance()
    return app is not None and QtCore.QThread.currentThread() is app.thread()


def submit_bg(fn: Callable, *args):
    """直接提交共享线程池，返回 concurrent.futures.Future。

    与 run_bg 的区别：不吞异常、不做主线程回调编排——结果 / 异常由调用方
    通过 Future 或插件任务句柄（core/plugin.py 的 PluginTask）自行读取；
    P4 插件后台任务复用同一设施，不另建线程池。
    """
    return _pool.submit(fn, *args)


def run_bg(fn: Callable, *args, on_done: Callable | None = None, on_error: Callable | None = None):
    """后台执行 fn(*args)；完成后在主线程调用 on_done(result) / on_error(exc)。"""
    def task():
        try:
            res = fn(*args)
        except Exception as e:  # noqa: BLE001
            if on_error:
                # 调用方自己处理错误（例如后端没启动、网络超时）：不再打印整段堆栈
                ui(lambda e=e: on_error(e))
            else:
                traceback.print_exc()
            return
        if on_done:
            ui(lambda: on_done(res))
    return _pool.submit(task)


def run_hidden(args, timeout: float = 10.0, **kw) -> subprocess.CompletedProcess:
    """无窗口执行命令行（netsh 等），输出按系统编码解码。"""
    return subprocess.run(args, capture_output=True, timeout=timeout,
                          creationflags=CREATE_NO_WINDOW, **kw)


def launch(path: str, args: list[str] | None = None) -> bool:
    """启动外部程序（不等待）。"""
    import os
    try:
        if path.lower().endswith((".exe", ".bat", ".cmd")):
            subprocess.Popen([path, *(args or [])], cwd=os.path.dirname(path) or None,
                             creationflags=0x00000008 | 0x00000200)  # DETACHED | NEW_PROCESS_GROUP
        else:
            os.startfile(path)  # noqa: S606
        return True
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return False
