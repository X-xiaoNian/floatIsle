# Agent 守望（Agent Watch）

**目的**：把 Agent 能力从「被动仪表盘」（要自己点开 Agent 页看）升级为「主动守望」——会话跑完、出异常、在等你的时候，岛用现有的气泡 / 鼓起 / 脉搏数字主动告诉你。
**读者**：未来实现这个功能的 AI 或开发者。
**约束**：复用 `services/agent/` 现有扫描与缓存，不改 Provider 的白名单边界与状态判定规则（`docs/架构/agent-provider-architecture.md` §1.1 的 10 条修正意见继续生效）。
**版本**：已完成 v1（2026-12-07）
**位置**：`docs/Agent守望/README.md`
**优先级**：第二个做（在 `docs/休息教练/` 之后）。

> **状态：一阶段已完成（2026-12-07）**。落地位置：`services/agent/watch.py`（`diff_rounds`
> 纯函数 + `running_count` 脉搏口径 + `AgentWatch` 外壳）；Claude `_read_one` 的
> `metadata` 已带 `last_kind` / `last_stop`（§1.3 v2 的前置，但「在等你」判定本身未做，
> 见下）；`app.py` 里 `pulse_svc` / `agent_timer` 已被 `AgentWatch` 取代，事件接
> `island.activity` 气泡 + `Living.bump()`；配置 `agent.watch_enabled` /
> `watch_interval_s` / `watch_running_window_s` 三处同步；设置页「服务」组新增
> 「Agent」卡；`tests/test_agent_watch.py` 12 例。
> 与规范的偏差：① §1.2 的「该 Provider 整轮 ok=False」error 事件按 ok→坏转移发，
> 基线轮就坏不提醒，恢复后再坏才报（比原文多一个防抖）；② §1.3 的「在等你确认」
> （`last_stop == "tool_use"` 连续两轮）**尚未实现**，metadata 已备好，后续要开就补
> `consume_round` 里的一个分支；③ §1.6 的「点气泡唤回终端」仍未做（本来就说暂不做）。

---

## 0. 现状盘点（实现前先读，全部已核实）

1. `AgentService`（`services/agent/service.py`）是**拉取式**的：`refresh(on_done) -> bool`，
   代次 + `_pending` 计数做逻辑取消，无信号、无定时器。Agent 页持有自己的实例
   （`plugins/agent_page/page.py` 的 `__init__` 里 `self.service = AgentService()`，2026-12-10
   自 `ui/pages/agent.py` 轻拆为插件），`on_show` + 手动按钮触发。
2. `app.py` 里已经有第二个实例 `pulse_svc` + `agent_timer`（活岛「运行中 Agent 数量」脉搏），
   但它**只在 `living.context == "ide"` 且收起时才扫**，数的是 `status == STATUS_ACTIVE` 的会话。
3. **关键缺口**：按架构文档修正意见 #1，Claude Provider **永不产出 `active`**（只有
   `idle` / `completed` / `unknown`）；`active` 只有 DSH 会产出。所以**现在的脉搏数字实际上只数 DSH**，
   Claude 会话跑得再多也不计入。本功能要顺手修掉这个缺口。
4. Claude Provider 的 `_read_one` 已经解析出 `last_kind`（最后一条 user/assistant 行）与
   `last_stop`（最后一条 assistant 的 `stop_reason`，如 `end_turn` / `tool_use`），但两者都是
   **局部变量**，没进 `AgentSession.metadata`。状态判定规则：`last_kind == "assistant"` 时
   `end_turn → completed`、否则 `idle`；最后是 user 行 → `idle`。
5. `AgentSession.metadata` 的既有约定（`services/agent/model.py` docstring）：只放内部诊断信息，
   **不上屏**、不放凭据与消息正文。把 `last_kind` / `last_stop` 放进去是合规的。

## 1. 设计

### 1.1 新模块 `services/agent/watch.py`（服务层，不 import ui）

```python
class AgentWatch(QtCore.QObject):
    event = QtCore.Signal(str, dict)   # ("turn_done"|"error"|"waiting", payload)
```

- 自己持有一个 `AgentService` 实例（替换 `app.py` 现在的 `pulse_svc`，**不动 Agent 页那个实例**——
  页面的生命周期与开关页绑定，架构文档 §6 明确页面侧「无 QTimer、仅 on_show 触发」，合并反而破坏它）。
- 主线程 `QtCore.QTimer`，间隔 `agent.watch_interval_s`（默认 60，下限 30）。每轮
  `refresh(on_done)`，拿到 `RoundResult` 后与上一轮按 `session.id` 做 diff。
- **首轮是基线**：只记录、不发任何事件（否则启动时把历史会话全弹一遍）。
- 不再受 `ide` 前台门控——守望的意义就是「你去干别的了它替你看」。扫描本身有
  `(size, mtime)` 缓存，没变的文件零读取，60 s 一轮的常驻成本可忽略（性能预算内）。

### 1.2 事件判定（v1，全部基于现有解析结果）

| 条件（对同一个 `session.id`，prev → cur） | 事件 | 气泡文案 |
|------|------|------|
| `cur.updated_at > prev.updated_at` 且 `cur.provider_id == "claude"` 且 `cur.status == completed` | `turn_done` | 「{标题} · 说完了」+ token 数 |
| `cur.provider_id == "dsh"` 且 `prev.status == active` 且 `cur.status == idle` | `turn_done` | 同上（DSH 不产出 completed，active→idle 就是它说完了一轮） |
| `cur.status == error` 或该 Provider 整轮 `ok=False`（且 prev 轮不是） | `error` | 「{Provider 名} 读取失败：{friendly_error}」 |

token 数取 `cur.usage`：`source == "native"` 才报（`fmt_tokens(total_tokens)`）；
`estimated` 不报，避免气泡里出现一个不准的数。**跨 Provider 的 total 不可相加**（架构文档修正 #3），
每条气泡只报自己那个会话的。

### 1.3 v2（可选）：「在等你」检测

- 前置改动：`ClaudeProvider._read_one` 把 `last_kind` / `last_stop` 写进 `metadata`（合规，见 §0.5）。
- 判定：`metadata.last_stop == "tool_use"` 且 `now - updated_at > 60 s` 且连续两轮如此
  → 发 `waiting` 事件：「{标题} · 在等你确认工具调用」。连续两轮是防抖：
  刚写完 `tool_use` 行时 Claude 往往马上就继续，等一轮确认它真的停住了。
- `end_turn` 的「在等输入」不需要单独事件——它已经映射为 `completed`，v1 的 `turn_done` 已覆盖。

### 1.4 顺手修脉搏数字（并入本功能）

`compact.agent_count` 的「运行中」口径改为：

- DSH：`status == active`（严格）；
- Claude：`updated_at` 距今 ≤ `agent.watch_running_window_s`（默认 120 s）
  **且** `metadata.last_kind == "user"`（最后一行是 user —— Claude 正在消化你的输入，跑着的合理推断）。

这不违反修正意见 #1：不给 Claude 会话**标** `active`（Agent 页状态列不动），只是脉搏这个
「数字指示器」用「最近在动」做近似。IDE 前台门控保留在**显示层**（离开 IDE 时
`compact.agent_count` 归零，维持现状），扫描层不再门控。

### 1.5 接线（`app.py`）

- 删掉 `pulse_svc` / `agent_timer` / `agent_count_done`，换 `AgentWatch`；
- `watch.event` → `bg.ui`（信号本身在主线程发，可直连）→
  `Living.bump()` + `compact.show_activity(...)` / `island.activity(...)`；
- `shutdown()` 里 `watch.stop()`（停表 + `service.close()`）。

### 1.6 明确暂不做

- **点气泡唤回对应终端窗口**：`services/system.py` 的 `send_hotkey` + `apps` 配置只能按进程名唤回，
  「会话 → 哪个终端窗口」的映射（cwd 匹配窗口标题）不可靠，留到有真实方案再评估。
- **逐事件音效**：通知链路已有自己的表现，不叠加。

## 2. 配置键（必须同时改三处）

```json
"agent": {
  "refresh_s": 60,              // 现有键，页面刷新节流，不动
  "watch_enabled": true,
  "watch_interval_s": 60,
  "watch_running_window_s": 120
}
```

| 键 | 默认 | 含义 |
|----|------|------|
| `watch_enabled` | `true` | 总开关；`false` 时退回「只有 Agent 页自己拉取」的现状 |
| `watch_interval_s` | `60` | 守望轮询间隔，下限 30 |
| `watch_running_window_s` | `120` | Claude 计入脉搏数字的「最近活跃」窗口 |

新增键走深合并自动补默认，不需要升 `CONFIG_VERSION`。
同步修改：`floatisle/core/config.py` 的 `DEFAULTS`、`config.example.json`、README 配置段。

## 3. 明确不做（Non-goals）

- 不改 Provider 白名单、不读凭据、不解析消息正文（`metadata` 只放枚举与时间戳）。
- 不改 Agent 页的状态判定与筛选（页面的 `AgentService` 实例保持独立）。
- 不做跨 Provider 的用量合计。
- 不做「新会话出现」提醒（打开旧会话文件也会触发，噪音大）。

## 4. 测试与验收

1. 质量门照跑。
2. `tests/test_agent_watch.py`（替身写在测试文件里）：
   - 构造两轮假 `RoundResult`（直接喂 diff 函数，不起线程），断言：首轮静默；
     Claude `completed` / DSH `active→idle` 各产生一条 `turn_done`；
     `usage.source == "estimated"` 时气泡 payload 不带 token；error 只在状态变坏那一轮发一次；
   - 脉搏口径：DSH active 计数、Claude `last_kind == "user"` 且在窗口内计数、
     `last_kind == "assistant"` 不计（它已经说完了）。
3. 手动验收：开一个真实 Claude Code 会话跑个小任务 → 完成后 ≤ 一个轮询间隔内岛鼓起 +
   气泡「{标题} · 说完了」；启动应用本身不弹任何历史会话；`watch_enabled=false` 后行为与现在一致。

## 5. 实现顺序

1. `providers.py`：`_read_one` 的 metadata 补 `last_kind` / `last_stop`（v2 前置，顺手做）。
2. `services/agent/watch.py`：diff 逻辑（纯函数，方便单测）+ `AgentWatch` 外壳。
3. `app.py`：替换 `pulse_svc` / `agent_timer`，接事件到气泡 / 鼓起 / `compact.agent_count`。
4. 配置三处同步；设置页「服务」组加开关（照现有 `Row` 模式）。
5. `tests/test_agent_watch.py` + README / `docs/PROJECT.md` 同步。
