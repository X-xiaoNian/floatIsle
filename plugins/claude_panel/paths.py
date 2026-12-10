# -*- coding: utf-8 -*-
"""claude_panel 插件的数据目录约定（设计稿 §5.6）。

目录布局：

    data/claude_panel/
      inbox/        hook 落盘的待消费事件（正式文件 *.json；临时文件 .tmp-* 不扫）
      processed/    已成功消费的事件归档
      failed/       解析失败 / 处理失败的事件归档
      hook.log      hook.py 的独立错误日志（插件不写它）
      events.jsonl  事件历史（追加，限行数）
      state.json    会话状态 + 事件处理状态快照

所有函数都接受 `root` 覆盖参数（测试注入临时目录用）；不传时使用
`floatisle.core.config.DATA_DIR / "claude_panel"`。hook.py 是独立脚本，
不 import 本模块——它只认命令行传入的 --data-dir。
"""
from __future__ import annotations

import os
from pathlib import Path


def default_root() -> Path:
    """插件数据根目录：主程序 data/ 下的 claude_panel。"""
    from floatisle.core.config import DATA_DIR
    return DATA_DIR / "claude_panel"


def inbox_dir(root: Path) -> Path:
    return Path(root) / "inbox"


def processed_dir(root: Path) -> Path:
    return Path(root) / "processed"


def failed_dir(root: Path) -> Path:
    return Path(root) / "failed"


def events_path(root: Path) -> Path:
    return Path(root) / "events.jsonl"


def state_path(root: Path) -> Path:
    return Path(root) / "state.json"


def hook_log_path(root: Path) -> Path:
    return Path(root) / "hook.log"


def ensure_dirs(root: Path) -> bool:
    """建齐 inbox / processed / failed；失败（权限 / 磁盘）返回 False，调用方降级。"""
    try:
        for d in (Path(root), inbox_dir(root), processed_dir(root), failed_dir(root)):
            d.mkdir(parents=True, exist_ok=True)
        return True
    except OSError:
        return False


def event_files(inbox: Path) -> list[Path]:
    """inbox 里的正式事件文件：*.json 且不以点开头（.tmp-* 是 hook 的半成品）。"""
    try:
        return sorted(p for p in Path(inbox).iterdir()
                      if p.name.endswith(".json") and not p.name.startswith("."))
    except OSError:
        return []


def atomic_write_json(path: Path, data) -> None:
    """原子写 JSON：先写同目录 .tmp 再 os.replace（hook.py 内联同款逻辑）。"""
    tmp = path.with_name(".tmp-" + path.name)
    text = json_dumps(data)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
    os.replace(tmp, path)


def json_dumps(data) -> str:
    import json
    return json.dumps(data, ensure_ascii=False)
