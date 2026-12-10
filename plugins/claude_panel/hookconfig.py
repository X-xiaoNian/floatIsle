# -*- coding: utf-8 -*-
"""Hooks 配置片段生成（设计稿 §11）：路径全部运行时解析，绝不硬编码开发机路径。

实测要点（探针报告 §1）：命令必须写成 PowerShell `&` 调用形式（本机 hook 经
Windows PowerShell 5.1 执行）；每个 matcher 项必须带 `matcher` 键（交互 TUI
强校验）；三个事件都要订阅——UserPromptSubmit 是等待状态唯一实测可靠的清除信号。
"""
from __future__ import annotations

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


def hook_command(event_tag: str, data_dir: str,
                 interpreter: str | None = None, script: str | None = None) -> str:
    """单条 hook 命令：`& "<解释器>" "<hook.py>" <tag> --data-dir "<数据目录>"`。

    路径一律双引号包裹（空格 / 中文实测安全）；data_dir 由插件显式传入
    （设计稿 §5.6：脚本目录 ≠ 数据目录，两个路径各自解析、不得互相假定）。
    """
    interp = interpreter or interpreter_path()
    py = script or str(plugin_dir() / "hook.py")
    return '& "%s" "%s" %s --data-dir "%s"' % (interp, py, event_tag, data_dir)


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
