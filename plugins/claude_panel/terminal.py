# -*- coding: utf-8 -*-
"""终端定位与备用入口（设计稿 §8）。

匹配是启发式：本机实测交互 Claude Code 的控制台标题就是「claude」（探针报告 §3），
cwd 出现在标题里的情况有但不可靠。因此：

- 只有「强匹配且唯一」才自动聚焦：标题包含 cwd 尾段（大小写不敏感、段长 ≥3）；
- 弱匹配（标题恰为 claude / 终端类进程）只作候选展示，不自动选择；
- **Agent 宿主应用（如 Orca 这类在应用内跑 Claude Code 的工作台）**：外部无法
  直接选中其应用内标签页（Electron 单窗口、标题恒为 Orca、无会话深链），能做到
  的最优解是聚焦宿主主窗口，由用户自己切标签——绝不为此新开终端窗口；
- 多候选 / 零候选且无宿主 → 返回失败原因，由界面给「新开终端」兜底；
- 不做跨进程 stdin 注入、不模拟 Enter（§8.2 严格限制）。
"""
from __future__ import annotations

import os

TERMINAL_EXES = {
    "windowsterminal.exe", "wt.exe", "openconsole.exe", "conhost.exe",
    "cmd.exe", "powershell.exe", "pwsh.exe", "wezterm.exe",
    "alacritty.exe", "mintty.exe", "tabby.exe",
}

#: 在应用内托管 Claude Code 会话的工作台（Electron 单窗口，无会话深链）
AGENT_HOST_EXES = {"orca.exe"}
AGENT_HOST_TITLE = "orca"

#: 交互式 Claude Code 的实测标题（探针报告 §3）
CLAUDE_TITLE = "claude"

STRONG_SCORE = 2
WEAK_SCORE = 1


def cwd_tail(cwd: str) -> str:
    """cwd 的末级目录名，小写、去尾分隔符；根盘符返回空串。"""
    tail = os.path.basename(str(cwd or "").rstrip("\\/")).lower()
    return tail if len(tail) >= 3 else ""


def score_window(win: dict, tail: str) -> int:
    """单窗口得分：标题含 cwd 尾段 = 强；标题恰为 claude = 弱；其余 0。"""
    title = str(win.get("title") or "").strip()
    low = title.lower()
    exe = str(win.get("exe") or "").lower()
    if exe not in TERMINAL_EXES:
        return 0
    if tail and tail in low:
        return STRONG_SCORE
    if low == CLAUDE_TITLE:
        return WEAK_SCORE
    return 0


def find_candidates(windows: list[dict], cwd: str) -> list[dict]:
    """终端类窗口里的候选（按得分降序、稳定排序），不入名单的一律滤掉。"""
    tail = cwd_tail(cwd)
    scored = []
    for i, win in enumerate(windows or []):
        s = score_window(win, tail)
        if s > 0:
            scored.append((s, -i, win))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [w for _, _, w in scored]


def decide_focus(windows: list[dict], cwd: str) -> tuple[int | None, str]:
    """(hwnd, 结论)。强匹配且唯一 → 自动聚焦；否则给原因，绝不静默选错窗口。"""
    cands = find_candidates(windows, cwd)
    strong = [w for w in cands if score_window(w, cwd_tail(cwd)) >= STRONG_SCORE]
    if len(strong) == 1:
        return int(strong[0].get("hwnd") or 0), "unique_strong_match"
    if len(strong) > 1:
        return None, "ambiguous:%d" % len(strong)
    if cands:
        return None, "weak_only:%d" % len(cands)
    return None, "no_candidate"


def agent_host_hwnd(windows: list[dict]) -> int | None:
    """会话宿主应用（Orca 等）的主窗口句柄：标题恰为 Orca 的最优先，其次进程名。

    单窗口内托管多个会话，外部没有选中应用内标签页的手段，只做窗口聚焦。
    """
    exact, by_exe = [], []
    for win in windows or []:
        title = str(win.get("title") or "").strip().lower()
        exe = os.path.basename(str(win.get("exe") or "").lower())
        hwnd = int(win.get("hwnd") or 0)
        if not hwnd:
            continue
        if title == AGENT_HOST_TITLE:
            exact.append(win)
        elif exe in AGENT_HOST_EXES:
            by_exe.append(win)
    pool = exact or by_exe
    return int(pool[0].get("hwnd") or 0) if pool else None


def open_new_terminal(raw_id: str, cwd: str) -> tuple[bool, str]:
    """新终端 `claude --resume <id>`（机制抄自 ui/pages/agent.py 的 _open_claude，
    插件不 import 页面模块）。优先 Windows Terminal，回退 cmd start。"""
    work = cwd if cwd and os.path.isdir(cwd) else ""
    cmd = 'claude --resume "%s"' % raw_id
    wt = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WindowsApps\wt.exe")
    if os.path.isfile(wt):
        args = ["-d", work] if work else []
        args += ["--", "cmd", "/k", cmd]
        try:
            from floatisle.core.bg import launch
            if launch(wt, args):
                return True, "已在终端打开 Claude 会话"
        except Exception:                 # noqa: BLE001 — wt 启动失败走回退
            pass
    start = ["cmd", "/c", "start", "cmd", "/k", cmd]
    if work:
        start = ["cmd", "/c", "start", "cmd", "/k", 'cd /d "%s" && %s' % (work, cmd)]
    try:
        import subprocess
        subprocess.Popen(start, creationflags=0x00000008 | 0x00000200)
        return True, "已在终端打开 Claude 会话"
    except Exception as e:                # noqa: BLE001
        return False, "打开终端失败（%s），请手动恢复会话" % (e,)
