# 插件设计：Claude Code 控制面板（初稿，待用户审定）

> 状态：**设计稿**（2026-12-09）。方向确认后再拆实施单动码；本文不描述任何未实现能力为已有。

## 1. 一句话

把「Claude Code 干完了什么、什么时候在等你」浮到浮屿上：任务完成或需要你做决定时，岛上出提示（可弹小浮窗），点几下就能回到对应会话把回复送过去。

## 2. 现有设施盘点（设计依据，全部已验收）

| 设施 | 位置 | 对本插件的价值 | 边界 |
| --- | --- | --- | --- |
| `AgentService` | `services/agent/service.py` | 拉取式扫描 `~/.claude/projects/*.jsonl`，会话模型带**原始 id**（`claude:<sid>`）、`working_directory`、标题、状态、更新时间 | 拉取式（on_show / 手动 refresh）；Agent 页「页内自建 AgentService」是现成先例 |
| `AgentWatch` | `ctx.agent_watch` | QTimer 主动事件（`turn_done` / `error`） | **payload 是匿名哈希**（G4 拍板），无原始 id / cwd——不能用于定位会话，只配当脉搏 |
| `_open_claude` | `ui/pages/agent.py:1153` | 新终端 `claude --resume <id>`（Windows Terminal 优先、cmd 回退）——「去处理」的复用件 | 在 `ui/` 里，插件经 `ctx` 透传不可 import `ui`（插件可以 import，它跑在宿主进程里，但那是依赖原生页面内部函数——更稳的做法是把机制抄进插件，不 import 页面模块） |
| `WindowService` | `ctx.windows` | 窗口枚举 + 唤前台 | 终端标题格式各异，按 cwd 匹配命中率要实测 |
| 插件四件套 | `ctx.config` / `ctx.events` / `ctx.tasks` / `ctx.log` | 配置、任务、日志 | 四路事件目录里**没有** agent 事件——本插件数据源不走 `ctx.events`（见 §3） |

## 3. 架构：双通道数据源

「Claude 在等你」这个瞬间，**transcript 轮询只能猜**（turn_done 的判定是「转入 completed」，而「卡在权限确认 / 等你选方案」在 jsonl 里没有可靠标记）。所以：

### 通道 A：Claude Code hooks 落盘（实时、精确——本插件的核心）

Claude Code 支持 hooks（`~/.claude/settings.json` 配置）：`Notification` 钩子在「需要权限确认 / 等你输入」时触发，`Stop` 钩子在一轮说完时触发，均带 stdin JSON（session_id、cwd、message 等，具体字段以本机实测为准）。

```
Claude Code（终端）──hook 触发──► hook 脚本（独立 stdlib Python，插件同目录）
                                      │ 写一行 JSON
                                      ▼
                     data/claude_panel/inbox/<时间戳>-<sid>.json   ← spool
                                      │ 插件 QTimer 轮询（默认 2s，on_stop 停表）
                                      ▼
                     插件：消费（移入 processed/）→ 提示 + 浮窗 + 页面未读
```

- hook 脚本是**独立脚本**（stdlib 读写 JSON，不 import 浮屿任何模块），由 Claude Code 直接调，崩了也只丢一条通知不伤 Claude；
- spool 在 `data/` 下（不进仓库）；消费即移走，不留堆积；
- `Stop` 与 `Notification` 都收 →「任务完成」和「等你决定」两类事件天然齐了，比 `AgentWatch` 的 60s 轮询实时。

### 通道 B：自建 `AgentService` 扫描（列表、兜底）

页面列表的数据源：插件自建 `AgentService`（on_show / 事件到达时 refresh），拿到的是**原始会话模型**（id / cwd / 标题 / 状态），能定位、能「去处理」。没装 hooks 的会话也能显示（只是没有实时「等你」信号）。

> 不走 `ctx.events`：四路目录是主程序业务事件（媒体/通知/邮件/股票），agent 流不在其中。若日后要稳定化，可提一个小单把 hooks 类事件加进目录——v1 不动插件系统。

## 4. 提示与「对话窗口」

- **轻提示**：hooks 事件到达 → `ctx.island.activity(时长)`（透传逃生舱，代码注释标注非稳定 API）+ 收起态靠现有脉搏数字；island 未就绪时静默跳过。
- **对话浮窗**（v1 就做，用户点名要的）：插件自建的顶层 `QWidget`（独立窗口，非岛内页）——
  - 内容：谁（标题 / cwd 尾段）、什么事（hook 的 message 摘要，超长省略）、几个动作按钮；
  - 动作：「去处理」（见 §5）、「10 分钟内别催」（免打扰窗口）、「忽略」；
  - 样式全走 `floatisle.ui.theme` 变量，中文文案，跟随主题；Esc / 点击外区域关闭；
  - 开关可关（`ctx.config`）：关掉后只做轻提示 + 页面未读。

## 5. 回复通道的诚实边界（本设计的核心取舍）

| 通道 | 可行性 | 结论 |
| --- | --- | --- |
| 向**你已开着的终端里正在等待的** Claude 进程注入回复 | Windows 上没有可靠的跨进程 stdin 注入手段 | **不做、不承诺** |
| 浮窗输入回复 → 写剪贴板 + 唤起对应终端 | 完全可行 | **v1 主通道**：「送去终端」= 复制 + 聚焦（`ctx.windows` 按 cwd 匹配，失败退 `_open_claude` 同款新终端 `claude --resume`）→ 你 Ctrl+V 回车，两下键 |
| `claude -p --resume <id> "<回复>"` 无头续聊 | 技术上能跑，但与你终端里的交互实例是**两个进程**，transcript 会分叉，终端侧看不到 | **v2 实验项**，实测语义前不进 v1 |

## 6. 页面布局（导航栏一页，`key="claude_panel"`）

- 顶部：运行中计数脉搏（复用「最近有更新且末行是 user」近似口径）+ 「刷新」按钮；
- 列表三组：**在等你**（hooks 未读，高亮置顶）／**进行中**（近窗口有更新）／**近期完成**（今天内 completed）；
- 每行：标题、cwd 尾段、相对时间、状态点；行尾按钮「去处理」（未装 hooks 的会话也有）；
- 空态：没装 hooks 时显示一行引导 + 「复制 hooks 配置」按钮（见 §8）。

## 7. 配置键（`ctx.config`，插件私有）

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `poll_interval_s` | 2.0 | spool 轮询间隔；on_stop 停表，退出不留定时器 |
| `popup_enabled` | true | 浮窗开关（关=只轻提示+未读） |
| `snooze_s` | 600 | 「别催」窗口 |
| `ignore_cwds` | [] | 忽略的目录列表（后台杂鱼会话） |
| `running_window_s` | 120 | 「进行中」的判定窗口（对齐 AgentWatch 口径） |

## 8. hooks 安装（v1 手动 + 一键复制）

v1 **不写** `~/.claude/settings.json`（那是用户的 Claude 配置，插件不碰）：页面空态给出配置片段，「复制」按钮把它送进剪贴板，用户自己粘进去。片段形如：

```json
{ "hooks": {
  "Notification": [{ "hooks": [{ "type": "command",
      "command": "D:/wisland-src/.venv/Scripts/python.exe D:/wisland-src/data/plugins/claude_panel/hook.py notification" }] }],
  "Stop": [{ "hooks": [{ "type": "command",
      "command": "D:/wisland-src/.venv/Scripts/python.exe D:/wisland-src/data/plugins/claude_panel/hook.py stop" }] }] } }
```

v2 候选：读原文件 → 深合并 → 原子写回（带备份），实测后再说。

## 9. 范围划分

**v1（本次实施）**：通道 A+B、页面三组列表、对话浮窗、「送去终端」（剪贴板+聚焦/新开）、轻提示、hooks 手动安装引导、上表五个配置键、`on_stop` 全量清理（停表、取消任务、关浮窗）。

**v2 候选（每项单独再立项，不随 v1 承诺）**：一键安装 hooks（合并写回）、无头续聊实验、多 Provider（DSH / Cursor）接入 hooks 类通道、免打扰按 cwd 细分。

## 10. 风险与待实测

1. hooks stdin JSON 的真实字段（session_id / cwd / message 名称）——实现第一步先写探针脚本实测本机 Claude Code，字段对上才动面板；
2. 终端窗口按 cwd 匹配的命中率（Windows Terminal / cmd / VS Code 终端标题各异）——命中率低于预期就退「新开终端」策略；
3. 插件顶层浮窗与岛的 `WS_EX_NOACTIVATE` 无冲突（独立窗口默认可激活），但要在真机确认浮窗抢焦点不打断你正在打的字——必要时浮窗改 no-activate + 闪烁提示；
4. QTimer 轮询纪律：2s 常驻表是本插件唯一的常驻开销，`on_stop` 必须停表、退出不留线程（插件系统已有测试钉住 stop_all 语义）。

## 11. 放置与验收

- 放 `data/plugins/claude_panel/`（自用先行，不进仓库）；稳定后若要随安装包分发，再迁 `floatisle/plugins/` 并补 manifest；
- 验收要点：装 hooks 后 Claude 问问题时浮窗 2s 内出现；「去处理」能到对应终端；没装 hooks 时列表与「去处理」仍可用；插件关掉开关 + 重启后无残留定时器/窗口；全套测试全过 + 新增插件自测。
