# -*- coding: utf-8 -*-
"""崩溃记录：每次启动开一个会话日志，把 Python 异常、线程异常、Qt 消息、
原生崩溃（faulthandler）、心跳和退出码全部落到 data/crash/ 下。

闪退以后翻最新的 <时间>-<pid>.log：
  - 最后一条心跳的时间 ≈ 掉线的时刻；
  - 有 "#### " 开头的段  = Python 层未捕获异常，下面就是完整栈；
  - 有 "Windows fatal exception" = 原生崩溃（访问冲突 / abort），下面是所有线程的栈；
  - 什么都没有但日志突然断掉，而 alive.txt 还比日志新 → GUI 主循环卡死而不是进程退出。
"""
from __future__ import annotations

import atexit
import faulthandler
import os
import platform
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CRASH_DIR = ROOT / "data" / "crash"
KEEP = 40            # 最多保留多少个会话日志
HEARTBEAT_S = 60.0   # 日志心跳间隔（秒）
ALIVE_S = 5.0        # alive.txt 刷新间隔（秒）
QT_QUIET_CAP = 400   # 调试/信息类 Qt 消息最多记这么多行，避免刷屏

_stream = None          # 文本日志
_raw = None             # 给 faulthandler 的独立句柄
_path: Path | None = None
_started = 0.0
_lock = threading.RLock()
_stop = threading.Event()
_alive: threading.Thread | None = None
_hb_timer = None
_hb_count = 0
_qt_quiet = 0
_qt_skipped = 0
_prev_hard_kill: int | None = None   # 上个会话是被硬杀的 pid，启动后提示一次
_prev_reason: str = ""               # 上个会话结束原因（退出码解释）


# ---------------------------------------------------------------- 基础
def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def uptime_text() -> str:
    if not _started:
        return "0s"
    total = int(time.time() - _started)
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h}h{m:02d}m{s:02d}s"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"


def _write(text: str, flush: bool = True) -> None:
    """线程安全地写一行。日志自身出任何问题都不能影响程序。"""
    if _stream is None:
        return
    with _lock:
        try:
            _stream.write(text if text.endswith("\n") else text + "\n")
            if flush:
                _stream.flush()
                os.fsync(_stream.fileno())
        except Exception:
            pass


def note(text: str) -> None:
    """记一条普通事件。"""
    _write(f"[{_now()}] {text}")


def warn(text: str) -> None:
    _write(f"[{_now()}] !! {text}")


def path() -> Path | None:
    """当前会话日志路径。"""
    return _path


def previous_hard_kill() -> int | None:
    """上个会话没留下退出记录时返回它的 pid，供界面提示一次。"""
    return _prev_hard_kill


def previous_reason() -> str:
    """上个会话结束时判定出的原因（正常退出返回空串）。"""
    return _prev_reason if _prev_hard_kill is not None else ""


def _git_head(root: Path) -> str:
    """不启子进程，直接读 .git 里的小文件拿分支和短哈希。读不到就返回空串。"""
    try:
        git = root / ".git"
        if git.is_file():                      # worktree / submodule：gitdir: 路径
            line = git.read_text(encoding="utf-8", errors="replace").strip()
            if not line.startswith("gitdir:"):
                return ""
            git = (root / line.split(":", 1)[1].strip()).resolve()
        head = (git / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
        if not head.startswith("ref:"):
            return head[:7]
        ref = head.split(":", 1)[1].strip()
        try:
            sha = (git / ref).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            packed = git / "packed-refs"
            sha = ""
            if packed.exists():
                for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                    if line.endswith(" " + ref) or line.endswith("\t" + ref):
                        sha = line.split(" ", 1)[0]
                        break
        branch = ref.rsplit("/", 1)[-1]
        return f"{branch}@{sha[:7]}" if sha else branch
    except Exception:
        return ""


def _version() -> str:
    try:
        from .. import __version__ as v       # floatisle/__init__.py 里可能定义
        if v:
            return str(v)
    except Exception:
        pass
    tag = _git_head(ROOT)
    return f"dev {tag}" if tag else "dev（未标记版本）"


def _trim() -> None:
    try:
        logs = sorted(CRASH_DIR.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in logs[KEEP:]:
            try:
                old.unlink()
            except OSError:
                pass
    except Exception:
        pass


# ---------------------------------------------------------------- 安装
def _pid_alive(pid: int) -> bool:
    """判断进程是否还活着（不打开进程句柄权限，只用查询权限）。"""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        PROCESS_QUERY_LIMITED = 0x1000
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
        if not h:
            return False
        try:
            code = wintypes.DWORD(0)
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return True
            return code.value == 259    # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    except Exception:
        return False


def _last_exit_entry() -> tuple[int, int | None] | None:
    """读 exits.log 的最后一条：返回 (pid, 退出码)。"""
    try:
        lines = (CRASH_DIR / "exits.log").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if "pid=" not in line:
            continue
        try:
            head = line.split("pid=", 1)[1]
            pid_txt = head.split(" ", 1)[0]
            code_txt = head.split("退出码=", 1)[1].split(" ", 1)[0]
            pid = int(pid_txt)
            code = None if code_txt.startswith("未知") else int(code_txt, 16)
            return pid, code
        except Exception:
            continue
    return None


def _abnormal(code: int | None) -> bool:
    return code is None or code != 0


def _check_previous_session() -> None:
    """启动时回头看上一个会话是怎么结束的，标记出来供界面提示一次。"""
    global _prev_hard_kill, _prev_reason
    try:
        pid_file = CRASH_DIR / "alive.txt"
        old_pid = None
        if pid_file.exists():
            raw = pid_file.read_text(encoding="utf-8", errors="replace").strip()
            old_pid = int(raw.split("|")[0].strip())
    except Exception:
        old_pid = None

    last = _last_exit_entry()
    if last is not None:
        pid, code = last
        if pid != os.getpid() and _abnormal(code):
            _prev_hard_kill = pid
            _prev_reason = _EXIT_NAMES.get(code, f"退出码 {code}") if code is not None else "无退出码"
            return

    if old_pid is None or old_pid == os.getpid() or _pid_alive(old_pid):
        return
    if last is not None and last[0] == old_pid:
        return                              # 已有退出记录，无需兜底
    _prev_hard_kill = old_pid
    _prev_reason = "被强制结束，或崩溃时守护进程也一起没了"
    logs = sorted(CRASH_DIR.glob(f"*-{old_pid}.log"), key=lambda p: p.stat().st_mtime)
    if not logs:
        return
    try:
        with open(logs[-1], "a", encoding="utf-8") as f:
            f.write(f"[{_now()}] ██ 上个会话（pid={old_pid}）没有留下退出记录："
                    f"{_prev_reason}。上一条心跳之后就是掉线时刻。\n")
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        pass


def install() -> Path | None:
    """尽早调用（导入 app 之前）。重复调用无副作用。"""
    global _stream, _raw, _path, _started
    if _stream is not None:
        return _path
    try:
        CRASH_DIR.mkdir(parents=True, exist_ok=True)
        _trim()
        _check_previous_session()
        _started = time.time()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        _path = CRASH_DIR / f"{stamp}-{os.getpid()}.log"
        _stream = open(_path, "a", encoding="utf-8", buffering=1, errors="replace")
        _raw = open(_path, "a", encoding="utf-8", buffering=1, errors="replace")
    except Exception:
        _stream = None
        return None

    _write("=" * 78)
    _write(f"[{_now()}] floatisle 启动    pid={os.getpid()}")
    _write(f"  版本      {_version()}")
    _write(f"  Python    {sys.version.split()[0]}  {platform.architecture()[0]}")
    _write(f"  系统      {platform.platform()}")
    _write(f"  解释器    {sys.executable}")
    _write(f"  frozen    {getattr(sys, 'frozen', False)}")
    _write(f"  工作目录  {os.getcwd()}")
    _write(f"  参数      {sys.argv}")
    _write("=" * 78)

    try:
        faulthandler.enable(file=_raw, all_threads=True)
        _write(f"[{_now()}] faulthandler 已启用（原生崩溃会打印所有线程的栈）")
    except Exception as e:  # noqa: BLE001
        warn(f"faulthandler 启用失败：{e}")

    sys.excepthook = _excepthook
    threading.excepthook = _thread_hook
    if hasattr(sys, "unraisablehook"):
        sys.unraisablehook = _unraisable_hook

    _install_qt_handler()
    atexit.register(_on_exit)
    _start_alive_thread()
    if _spawn_guard(os.getpid()):
        _write(f"[{_now()}] 守护进程已启动（记录退出码用）")
    return _path


def attach_app(app) -> None:
    """QApplication 建好后调用，起心跳定时器。"""
    global _hb_timer
    try:
        from PySide6 import QtCore
    except Exception:
        return
    if _hb_timer is not None:
        return
    try:
        _hb_timer = QtCore.QTimer()
        _hb_timer.setInterval(int(HEARTBEAT_S * 1000))
        _hb_timer.timeout.connect(_beat)
        _hb_timer.start()
        note(f"心跳已启动，每 {int(HEARTBEAT_S)}s 一行")
    except Exception as e:  # noqa: BLE001
        warn(f"心跳定时器启动失败：{e}")


# ---------------------------------------------------------------- 钩子
def _dump(title: str, exc_type, exc, tb) -> None:
    try:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
    except Exception:
        text = f"{exc_type} {exc}\n"
    _write(f"[{_now()}] #### {title}   运行 {uptime_text()}\n{text}")


def _excepthook(exc_type, exc, tb):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    _dump("主线程未捕获异常", exc_type, exc, tb)
    sys.__excepthook__(exc_type, exc, tb)


def _thread_hook(args):
    if args.exc_type is SystemExit:
        return
    name = getattr(args.thread, "name", "?")
    _dump(f"线程 {name} 未捕获异常", args.exc_type, args.exc_value, args.exc_traceback)
    try:
        threading.__excepthook__(args)
    except Exception:
        pass


def _unraisable_hook(unraisable):
    try:
        text = "".join(traceback.format_exception(
            unraisable.exc_type, unraisable.exc_value, unraisable.exc_traceback))
        obj = repr(getattr(unraisable, "object", None))[:160]
        _write(f"[{_now()}] ~~ 无法抛出的异常（{unraisable.err_msg}）对象={obj}\n{text}")
    except Exception:
        pass


def _install_qt_handler() -> None:
    global _qt_quiet
    try:
        from PySide6 import QtCore
    except Exception:
        return

    names = {}
    try:
        names = {
            QtCore.QtMsgType.QtDebugMsg: "调试",
            QtCore.QtMsgType.QtInfoMsg: "信息",
            QtCore.QtMsgType.QtWarningMsg: "警告",
            QtCore.QtMsgType.QtCriticalMsg: "严重",
            QtCore.QtMsgType.QtFatalMsg: "致命",
        }
    except Exception:
        pass

    def handler(mode, context, message):
        global _qt_quiet, _qt_skipped
        level = names.get(mode, str(mode))
        loc = ""
        try:
            if context is not None and context.file:
                loc = f" ({context.file}:{context.line})"
        except Exception:
            pass
        text = f"[{_now()}] Qt{level}{loc} {message}"
        if mode in (QtCore.QtMsgType.QtWarningMsg,
                    QtCore.QtMsgType.QtCriticalMsg,
                    QtCore.QtMsgType.QtFatalMsg):
            _write(text)                    # 立刻落盘，致命消息之后进程就没了
        else:
            if _qt_quiet < QT_QUIET_CAP:
                _qt_quiet += 1
                _write(text, flush=False)
            elif _qt_skipped == 0:
                _qt_skipped = 1
                _write(f"[{_now()}] …调试/信息类 Qt 消息超过 {QT_QUIET_CAP} 条，之后不再记录")

    try:
        QtCore.qInstallMessageHandler(handler)
        _write(f"[{_now()}] Qt 消息处理器已接管（警告及以上全部记录）")
    except Exception as e:  # noqa: BLE001
        warn(f"Qt 消息处理器安装失败：{e}")


# ---------------------------------------------------------------- 心跳
def _beat() -> None:
    global _hb_count
    _hb_count += 1
    _write(f"[{_now()}] · 运行中 {uptime_text()}（心跳 #{_hb_count}）")


def _start_alive_thread() -> None:
    """独立守护线程：每 5 秒刷新 data/crash/alive.txt。
    进程活着但 GUI 卡死时，alive.txt 仍在更新而日志心跳会停 —— 一眼区分。"""
    global _alive
    if _alive is not None:
        return

    def loop():
        target = CRASH_DIR / "alive.txt"

        def tick():
            try:
                tmp = target.with_suffix(".tmp")
                tmp.write_text(f"{os.getpid()} | {_now()} | 运行 {uptime_text()}\n",
                               encoding="utf-8")
                os.replace(tmp, target)
            except Exception:
                pass

        tick()                                  # 立刻写一次，避免刚启动时看不到
        while not _stop.wait(ALIVE_S):
            tick()

    _alive = threading.Thread(target=loop, name="crash-alive", daemon=True)
    _alive.start()


# ---------------------------------------------------------------- 退出
def _on_exit() -> None:
    _stop.set()
    _write(f"[{_now()}] ==== 解释器结束（atexit）   运行 {uptime_text()} ====")
    with _lock:
        for f in (_raw, _stream):
            try:
                if f is not None:
                    f.flush()
                    os.fsync(f.fileno())
            except Exception:
                pass


# ---------------------------------------------------------------- 守护进程
_EXIT_NAMES = {
    0: "正常退出（返回码 0）",
    1: "退出码 1（Python 未捕获异常或 sys.exit(1)）",
    2: "退出码 2（命令行用法错误）",
    3: "退出码 3（解释器初始化失败）",
    0xC0000005: "原生崩溃：访问冲突 0xC0000005（access violation）",
    0xC0000409: "原生崩溃：0xC0000409（stack buffer overrun / fail-fast）",
    0xC0000374: "原生崩溃：堆损坏 0xC0000374（heap corruption）",
    0xC00000FD: "原生崩溃：栈溢出 0xC00000FD",
    0xC000013A: "被 Ctrl+C / 控制台关闭终止 0xC000013A",
    0x80000003: "断点异常 0x80000003",
    0xFFFFFFFF: "被 TerminateProcess 强制结束（任务管理器 / 杀软 / 优化工具）",
}


def _spawn_guard(pid: int) -> bool:
    """起一个游离的小进程守着本进程；本进程一消失就把退出码写进 exits.log。
    这是唯一能抓到「进程悄无声息没了」的手段。"""
    try:
        import subprocess
        exe = os.path.join(os.path.dirname(getattr(sys, "_base_executable", "") or sys.executable),
                           "pythonw.exe")
        if not os.path.isfile(exe):
            exe = sys.executable
        script = str(Path(__file__).resolve().parents[2] / "run.pyw")
        if not os.path.isfile(script):
            return False
        subprocess.Popen([exe, script, "--guard", str(pid)],
                         cwd=str(Path(__file__).resolve().parents[2]),
                         creationflags=0x00000008 | 0x08000000 | 0x00000200,
                         close_fds=True,
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def guard_main(pid: int) -> int:
    """守护进程主体：等目标进程结束后记录退出码。"""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    SYNCHRONIZE = 0x00100000
    PROCESS_QUERY_LIMITED = 0x1000
    h = None
    for _ in range(60):                       # 最多等 6 秒让它起来
        h = kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED, False, pid)
        if h:
            break
        time.sleep(0.1)
    if not h:
        _append_exit(pid, None, "守护进程无法打开目标进程（可能已经退出）")
        return 0

    try:
        kernel32.WaitForSingleObject(h, 0xFFFFFFFF)
        code = wintypes.DWORD(0)
        ok = kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        value = int(code.value) if ok else None
    finally:
        kernel32.CloseHandle(h)

    reason = _EXIT_NAMES.get(value, "未知退出码") if value is not None else "无法取到退出码"
    if value is not None and value not in _EXIT_NAMES and 0 <= value < 0xC0000000:
        reason = f"普通退出码 {value}（Python 的 sys.exit / SystemExit）"
    _append_exit(pid, value, reason)
    return 0


def _append_exit(pid: int, code: int | None, reason: str) -> None:
    try:
        CRASH_DIR.mkdir(parents=True, exist_ok=True)
        line = (f"[{_now()}] pid={pid} 退出码={('0x%08X' % code) if code is not None else '未知'}"
                f"  {reason}\n")
        with open(CRASH_DIR / "exits.log", "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        # 同时在会话日志里留一句，方便对照
        latest = sorted(CRASH_DIR.glob(f"*-{pid}.log"), key=lambda p: p.stat().st_mtime)
        if latest:
            with open(latest[-1], "a", encoding="utf-8") as f:
                f.write(f"[{_now()}] ██ 进程结束：{reason}"
                        f"（退出码 {('0x%08X' % code) if code is not None else '未知'}）\n")
    except Exception:
        pass
