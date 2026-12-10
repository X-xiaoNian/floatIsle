# -*- coding: utf-8 -*-
"""Hooks 配置片段生成（设计稿 §11）：路径全部运行时解析，绝不硬编码开发机路径。

实测要点（2026-12-10 真机回归，2.1.121）：Claude Code 在 Windows 上可能经
**cmd** 或 **Git Bash** 执行 hook。两种壳的兼容矩阵：
- PowerShell 的 `& "exe" ...` 调用形式：cmd/bash 都报语法错误 → 会话报错；
- `cmd /c ""exe" ..."` 包装：cmd 可以，但 bash 会把 cmd 启动成交互式静默挂起；
- **裸引号 `"exe" "script" args`（采用）**：cmd 与 Git Bash 双壳实测均可执行、
  stdin 正常透传、exit 0（PowerShell 不认这种形式，但 Claude Code 不用 PS）。
三个事件都要订阅——UserPromptSubmit 是等待状态唯一实测可靠的清除信号；
每个 matcher 项必须带 `matcher` 键（交互 TUI 强校验）。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HOOK_TIMEOUT_S = 15

#: 事件名 → hook.py 的位置参数标签
HOOK_EVENTS = (("Notification", "notification"),
               ("Stop", "stop"),
               ("UserPromptSubmit", "user_prompt"))


def interpreter_path() -> str:
    """外部 hook 可用的解释器路径。

    宿主常以 pythonw.exe 跑（无控制台），hook 是被 Claude Code 管道调起的
    短进程，pythonw 也能工作，但 python.exe 更稳（stderr 行为可预期）——
    优先取 pythonw 旁边的 python.exe，缺了再退 sys.executable。
    """
    exe = sys.executable or ""
    base = os.path.basename(exe).lower()
    if base in ("python.exe", "pythonw.exe"):
        sibling = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.isfile(sibling):
            return sibling
    return exe


def plugin_dir() -> Path:
    """插件实际安装目录（本模块所在目录）。"""
    return Path(__file__).resolve().parent


def user_settings_path() -> Path:
    """Claude Code 用户级设置文件路径（只读检测用，绝不代写）。"""
    return Path.home() / ".claude" / "settings.json"


def hook_config_present(settings_path: Path | str | None = None) -> bool:
    """用户 settings.json 里是否已登记本插件的 hook 命令（只读、容错）。

    用于页面区分「未安装」与「已配置但尚未收到事件」：只做存在性判断，
    不解析执行，不代写文件；文件缺失 / 损坏一律按「不存在」处理。
    """
    path = Path(settings_path) if settings_path else user_settings_path()
    try:
        node = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    hooks = node.get("hooks") if isinstance(node, dict) else None
    if not isinstance(hooks, dict):
        return False
    for entries in hooks.values():
        if not isinstance(entries, list):
            continue
        for item in entries:
            handlers = item.get("hooks") if isinstance(item, dict) else None
            for h in handlers or []:
                cmd = h.get("command") if isinstance(h, dict) else None
                if isinstance(cmd, str) and "claude_panel" in cmd \
                        and "hook.py" in cmd:
                    return True
    return False


def hook_command(event_tag: str, data_dir: str,
                 interpreter: str | None = None, script: str | None = None) -> str:
    """单条 hook 命令：`"<解释器>" "<hook.py>" <tag> --data-dir "<目录>"`。

    裸引号形式（见模块 docstring）：cmd 与 Git Bash 都能执行；不要加 `&`
    （cmd/bash 语法错误）也不要加 `cmd /c` 包装（bash 下静默挂起）。路径一律
    双引号包裹（空格 / 中文实测安全）；data_dir 由插件显式传入（设计稿 §5.6：
    脚本目录 ≠ 数据目录，两个路径各自解析、不得互相假定）。
    """
    interp = interpreter or interpreter_path()
    py = script or str(plugin_dir() / "hook.py")
    return '"%s" "%s" %s --data-dir "%s"' % (interp, py, event_tag, data_dir)


def build_snippet(data_dir: str, interpreter: str | None = None,
                  script: str | None = None) -> str:
    """完整 settings.json 片段（只含本插件需要的三个 matcher，不覆盖用户已有 hooks）。"""
    hooks = {}
    for event, tag in HOOK_EVENTS:
        hooks[event] = [{
            "matcher": "",
            "hooks": [{
                "type": "command",
                "command": hook_command(tag, data_dir, interpreter, script),
                "timeout": HOOK_TIMEOUT_S,
            }],
        }]
    import json
    return json.dumps({"hooks": hooks}, ensure_ascii=False, indent=2)


def guidance_text(data_dir: str) -> str:
    """安装引导文案（§17.6：合并提醒 + 测试方法 + 排错入口）。"""
    return (
        "把上面的片段合并进 ~/.claude/settings.json 的 hooks 对象"
        "（只添加缺的事件键，不要替换整个文件，改前先备份）。\n"
        "保存后开一个新的 Claude Code 会话说一句话，等它回完：本轮结束约 2 秒内"
        "这里应出现「本轮已结束」；静置约 1 分钟应出现「等待你输入」。\n"
        "没出现就检查：解释器与脚本路径是否存在、数据目录是否可写"
        "（hook.log 记录写入端错误）、hooks 是否合并到了正确的配置层级。"
    )
