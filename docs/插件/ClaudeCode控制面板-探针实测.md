# Claude Code Hook 探针实测报告（claude_panel 插件开发前实测）

> 状态：**已完成实测**（2026-12-09 夜～12-10 凌晨）。目标机器：Windows 11 Home China
> 10.0.22000，Claude Code **CLI 2.1.337**（`nodejs/node_modules/@anthropic-ai/claude-code/bin/claude.exe`，
> 用户确认为 CLI 而非桌面版），hook 脚本解释器 `D:/wisland-src/.venv/Scripts/python.exe`（3.12.10）。
> 探针脚本：`scratch/hook-probe/probe.py`（stdlib，只记字段名 / 类型 / 脱敏值，不记对话内容）。
> 本文所有结论都是本机实测，字段表只对 2.1.337 保证。

## 1. Hook 执行环境（决定 hook.py 与配置片段的写法）

| 项 | 实测结果 |
| --- | --- |
| hook 命令的 shell | **2026-12-10 真机回归（2.1.121）修正**：真实会话可能经 **cmd** 或 **Git Bash** 执行 hook。`& "exe" ...`（PowerShell 形式）在 cmd/bash 里都是语法错误、会让会话报错；`cmd /c "..."` 包装在 cmd 可以但 bash 下会启动交互式 cmd 静默挂起；**最终采用裸引号形式 `"exe" "script" args`——cmd 与 Git Bash 双壳实测可执行、stdin 透传、exit 0**。原探针的 PowerShell 结论仅适用于手动探针环境 |
| 路径含空格与中文 | `& "D:/.../python.exe" "D:/.../dir with 空格/probe.py" stop` 实测触发成功，正斜杠可用 |
| settings 格式 | `{"hooks": {"事件名": [{"matcher": "", "hooks": [{"type": "command", "command": "...", "timeout": 秒}]}]}}`。**交互 TUI 强制要求每项带 `matcher` 键**（缺失弹 Settings Warning 并整体忽略该事件）；`-p` 模式宽松。`matcher: ""` 两边都接受 |
| `-p` 模式的加载源 | 项目级 / local settings 的 hooks **不加载**（即使 `--setting-sources user,project,local`，实测静默忽略）；`--settings <文件或内联 JSON>` 的 hooks **加载**（用 claude.exe 直调；经 claude.cmd 的 batch 层会破坏参数引号） |
| 超时 | 强制执行：`timeout: 3` 的 hook 跑 8s 被杀，`-p` 整体用时不受影响（6.7s 完成） |
| 退出码 1 | 无影响，`-p` 正常完成，stderr 无投诉 |
| 退出码 2 | **Stop hook 退 2 会让 Claude 不结轮**（实测 -p 从 ~4s 拖到 31.5s，模型被拉着继续说话）。**hook.py 任何情况都必须 exit 0** |
| headless（-p）限制 | 权限请求被自动拒绝且**不触发 Notification**；会话即跑即结，也不会 idle。`Stop` / `UserPromptSubmit` 正常触发 |
| 交互 TUI | `idle_prompt` / `permission_prompt` 都只在这里触发 |

## 2. stdin JSON 字段（逐事件实测）

探针记录的字段名 + 类型（`probe.log` 原样数据，session_id 为随机 UUID 已略）。

### 2.1 Stop（每次轮结束触发；`-p` 与交互都触发；实测 416~1776 字节）

| 字段 | 类型 | 备注 |
| --- | --- | --- |
| `session_id` | str | 本会话真实 UUID，跨事件一致 |
| `transcript_path` | str | `~/.claude/projects/<转义目录>/<sid>.jsonl` |
| `cwd` | str | 会话工作目录 |
| `prompt_id` | str | 本轮 prompt 标识 |
| `permission_mode` | str | `default` / `auto` / `bypassPermissions` |
| `effort` | dict | 推理档位 |
| `hook_event_name` | str | `"Stop"` |
| `stop_hook_active` | bool | Stop 链防递归标记 |
| `last_assistant_message` | str | 本轮最后一条助手消息（**完整文本**——插件只取长度/摘要） |
| `background_tasks` | list | 后台任务 |
| `session_crons` | list | 会话定时项 |

**没有** `message` 字段（Notification 才有）。触发时机：回复结束约 2s 内。

### 2.2 UserPromptSubmit（用户提交输入即触发；340~382 字节）

| 字段 | 类型 |
| --- | --- |
| `session_id` / `transcript_path` / `cwd` / `prompt_id` / `permission_mode` / `hook_event_name` | 同上 |
| `prompt` | str（完整输入——插件不落盘，只用它的到达作为「新一轮输入」信号） |

**触发时序实测**（同一次交互会话）：`UserPromptSubmit → Stop →（静置 60s）→ Notification(idle_prompt) → 下一次 UserPromptSubmit …`。
**这直接证实状态机的清除信号：新一轮 `UserPromptSubmit` 到达即可结束该会话此前的等待状态。** → v1 把 UserPromptSubmit 纳入订阅并写进配置片段。

### 2.3 Notification（356 字节；仅交互会话触发）

| 字段 | 类型 | 备注 |
| --- | --- | --- |
| `session_id` / `transcript_path` / `cwd` / `prompt_id` / `hook_event_name` | 同上 | **没有 `permission_mode`** |
| `message` | str | 提示文本（如 "Claude is waiting for your input"） |
| `notification_type` | str | 见下 |

实测触发的类型：

| notification_type | 实测时机 | message 实测长度 |
| --- | --- | --- |
| `idle_prompt` | 轮结束（Stop）后静置 **60s** 触发一次；有对话框在屏时不触发 | 32 |
| `permission_prompt` | 权限对话框挂起约 **10s** 后触发（二进制内常量 6s + 延迟；实测 AskUserQuestion 的授权弹窗） | 28 |
| `elicitation_dialog` | **未实测到**（2.1.337 的二进制类型表里存在；AskUserQuestion 弹的是 permission_prompt） | — |

二进制（claude.exe 2.1.337）中的完整类型表：`permission_prompt, idle_prompt, auth_success,
elicitation_dialog, agent_needs_input, agent_completed, elicitation_url_dialog,
worker_permission_prompt, push_notification, computer_use_enter, computer_use_exit, …`。
**未知类型必须降级为通用通知处理（§4.1 的约束实测成立）。**

## 3. 终端窗口标题实测

交互式 Claude Code 的控制台窗口标题就是 **`claude`**（TUI 覆写了标题；`Get-Process` 实测）。
同一台机器开多个会话 → 多个同名 `claude` 窗口，**按标题/cwd 匹配命中率必然有限**。
v1 结论（对齐设计 §8.1）：按 exe ∈ {WindowsTerminal, cmd, conhost, powershell, pwsh, wezterm, OpenConsole}
+ 标题包含 cwd 尾段或等于 `claude` 做启发式匹配；**唯一**命中才聚焦，多候选不静默选择，兜底新开终端 `claude --resume`。

## 4. 未能验证项（如实披露）

| 项 | 原因 | v1 处理 |
| --- | --- | --- |
| `elicitation_dialog` 真实触发 | 该类型在 2.1.337 的类型表中存在，但 AskUserQuestion 实测走 `permission_prompt`；无法构造 MCP elicitation 场景 | 按未知类型降级：普通优先级提示、保留原始类型字符串 |
| `PermissionRequest` hook | 设计 §4.1 明确 v1 不接入 | 不订阅 |
| 多终端窗口匹配的真实命中率 | 本机终端窗口标题普遍不含 cwd（多为 "claude"/"cmd"/shell 路径） | 保守策略 + 兜底新开终端 |
| Hook 对 Claude Code 的反向影响面（exit 2 的全部语义） | 已实测 exit 2 会阻止结轮；其余码未逐个穷举 | hook.py 恒 exit 0 |

## 5. 对设计稿的修正（按实测）

1. **配置片段必须带 `matcher` 键且用裸引号命令形式**：`"python.exe" "hook.py" stop --data-dir "..."`（2026-12-10 修正：`&` 形式在 cmd/bash 下语法报错；`cmd /c` 包装在 bash 下静默挂起；裸引号形式 cmd+bash 双壳通过）；
2. **Stop 的摘要在 `last_assistant_message`**，不是 `message`；
3. **UserPromptSubmit 纳入 v1 订阅**（设计 §19 允许：「若目标版本支持且字段可靠，纳入 v1 的可选清除信号」）——它是等待状态唯一实测可靠的清除信号；
4. headless / 后台会话不产生 Notification——插件对「没装 hooks」与「装了但只有后台会话」显示同一中性状态（设计 §17.5 的「已配置但尚无事件」）。
