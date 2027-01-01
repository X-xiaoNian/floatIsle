# -*- coding: utf-8 -*-
"""Windows 开机自启（HKCU\\…\\Run）读写与校验。

从 app.py 抽出，避免设置页（ui/pages/settings.py）反向导入 app.py 形成循环依赖。
"""
from __future__ import annotations

import os
import winreg

from .config import ROOT, cfg

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _log(fn: str, text: str) -> None:
    """把自启相关的事实写进会话日志（crash 模块可能没装好，静默放弃）。"""
    try:
        from . import crash
        getattr(crash, fn)(text)
    except Exception:  # noqa: BLE001
        pass


def _registered_autostart() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, "floatisle")[0]
    except OSError:
        return ""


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


def autostart_enabled() -> bool:
    return _registered_autostart().casefold() == _autostart_cmd().casefold()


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


def fix_autostart():
    """旧版本直接用 .venv/Scripts/pythonw.exe 自启：在 uv 创建的环境里会弹出终端窗口，
    关掉窗口灵动岛也会退出。检测到旧的命令就改成通过 floatisle.vbs 启动。"""
    cur = _registered_autostart().casefold()
    old_python = str(ROOT / ".venv" / "Scripts" / "pythonw.exe").casefold()
    if old_python in cur and str(ROOT / "run.pyw").casefold() in cur:
        if set_autostart(True):
            cfg.set("island.autostart", True)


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
