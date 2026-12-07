# Agent 统一页面与多 Provider 接入 —— Phase 1 架构设计

> 对应方案：`floatIsle Agent 页面重构与多 Provider 接入实施方案`（下称「方案」）Phase 1。
> 对应前序：`docs/架构/agent-refactor-audit.md`（下称「Phase 0」）。
> 本文只做设计，不含任何生产代码改动。所有数字引自 Phase 0 实测或本文补测，方法随文标注。

---

## 0. 怎么读这份文档

- 想快速知道「最终做成什么样」→ 看 §1 决策总览、§2 模块划分。
- 想知道「状态为什么这么判」→ 看 §4。这是本设计信息密度最高的一节，也是两个 Provider 能力边界的核心。
- 想知道「改哪些文件」→ 看 §10，可以直接当施工单。
- 想知道「哪里还没定」→ 看 §14。

本文所有路径常量都在 §2.4 的白名单表里；表外的文件，Provider 一个字节都不读。

---

## 1. 决策总览

### 1.1 修正意见的落点（逐条）

先是首轮 10 条修正意见的落点：

| # | 修正意见 | 本文落点 | 结论 |
| --- | --- | --- | --- |
| 1 | Claude 不能只凭 mtime + 进程存在判 active | §4.2 | **Claude 不产出 `active`**，只出 `idle` / `completed` / `unknown` |
| 2 | DSH 不能把非运行中一律判 completed | §4.3 | **DSH 不产出 `completed`**，只出 `active` / `idle` / `unknown` |
| 3 | 明确四项 Token 映射与 totalTokens 口径 | §3.2 | 两个 Provider 字段映射逐项列表；**跨 Provider 的 totalTokens 不可相加** |
| 4 | projcache 有、磁盘无的会话保守处理 | §4.6 | 显示但标 `on_disk=False`，不改状态、不删除 |
| 5 | 不过度拆分 Registry / Store / Scheduler | §2.1 | **三者都不建**；只有 5 个生产模块 |
| 6 | 采集复用 `run_bg`，不新建线程/定时器 | §6、§7 | 无 QThread、无 QTimer、无新线程池；仅 `on_show` + 手动按钮触发 |
| 7 | 只读白名单路径，禁读凭据 | §2.4 | 白名单表 + 三条「显式禁止」 |
| 8 | Agent 页没有旧实现要兼容 | §1.2 / §2.1 | 页面代码全新（仓库里从来没有 Agent 页），但它**占的是原用量页的位置**，不是新加一页：删 `ui/pages/usage.py`、`pages` 列表原位替换、导航仍 9 项。因此无兼容层、无迁移垫片 |
| 9 | 保留五套主题，只用现有 theme API | §9.3 | 零新增色值；状态色全部取自 `theme.accent()` / `theme.up()` / `theme.text*()` |
| 10 | 不修改 `usage.sqlite3` 与 `services/usage.py` | §10.4 | 两者都**保留不动**；被删除的只有页面文件 `ui/pages/usage.py` |

### 1.2 页面替换决策（审核已确认，不再变）

**Agent 页面接替原有「用量」页面的位置，不新增第十个页面。**

| # | 决策 | 落点 |
| --- | --- | --- |
| 1 | 删除 `floatisle/ui/pages/usage.py` | §10.3 |
| 2 | `app.py` 的 `UsagePage` 换成 `AgentPage`（两处：import 与 pages 列表） | §10.2 |
| 3 | `home.py` 启动器 `usage` 换成 `agent`，标题与图标同步 | §10.2 |
| 4 | 导航仍是 **9 项**，不新增第十页 | §9.4 |
| 5 | 页面名用简短的「Agent」 | §9.1 |
| 6 | 保留 `services/usage.py` 与 `data/usage.sqlite3`，不删、不迁、不改表结构 | §10.4 |
| 7 | 保留 `record_usage` / `balance_text` 等仍被翻译模块使用的底层能力 | §10.4 |
| 8 | **不要求**把 Codex Session Token / Codex Limits / DeepSeek 余额迁到 Agent 页 | §10.4 |

关于第 8 条：原用量页的 5 样能力（翻译 token、DeepSeek/有道余额、Codex 最近会话 token、Codex 额度、`docs/截图/usage.png`）在 Agent 页**不再提供**。Agent 页只做 Claude Code 与 DeepSeek Harness 的会话统一管理。`services/usage.py` 里的 `token_totals` / `latest_session_tokens` / `codex_limits` / `format_limits` 因此变成**无生产调用方**的函数，但保留不删（理由见 §10.4）。

### 1.3 三处与方案原文的偏离（先说清楚）

| 偏离 | 方案原文 | 本文做法 | 原因 |
| --- | --- | --- | --- |
| 筛选 4 项 vs 5 项 | §6 布局示意 4 项、§6.3B 正文 5 项（自相矛盾） | **5 项**：全部 / 运行中 / 空闲 / 已完成 / 异常 | 数据模型有 5 态，UI 就该能筛 5 态；少一项会让 `completed` 没有入口 |
| 轮询调度器 | §7.2 要求 `Polling Scheduler` 统一调度 | **不做轮询**，`on_show` + 手动刷新 | 修正意见 6 明确禁止后台轮询定时器。轮询与「不新增定时器」二选一，取后者 |
| 需要 `Store` | §3.3 Registry + 统一 Store | **状态留在页面里**，不留全局单例 | 只有 Agent 页一个消费者。全局 Store 会引入生命周期与跨模块清理负担，与方案 §十二.5「不改目录结构」无关但违反其精神 |

### 1.4 一句话架构

> 两个 Provider 各自把本地文件读成同一个 `AgentSession` 列表 → `AgentService` 做进页节流（`agent.refresh_s`，默认 60 秒）与增量缓存 → `AgentPage` 渲染。没有 Registry、没有 Store、没有 Scheduler、没有后台线程。

### 1.5 审核意见的落点（逐条）

v1 提交后未获批准进入 Phase 2，提出 6 个技术问题（下表 R1~R6）。v2 提交后仍未获批准，又提出 6 项（R7~R12）。两轮合计 12 条，落点如下。

**第一轮（v2 修订）**

| # | 审核要求 | 本文落点 | 结论 |
| --- | --- | --- | --- |
| R1 | DSH 状态按 `true` / `false` / `unknown` 三态处理，字段缺失/null/类型异常不得当 false | §4.4 | `_tri()` 只认 `is True` / `is False`；**9 行穷举真值表**；冲突优先保留 active 证据；唯一实现点 `DshProvider._status_of()` |
| R2 | 异步任务生命周期保护（销毁后不碰控件、关闭无无效回调、旧结果不覆盖新结果、明确防重入） | §7.1 / §7.2 | `_closed` + `_gen` 代次 + `_pending` 计数 + 页面侧 `_alive` 双保险；`run_bg` 回调在主线程的依据写进 docstring |
| R3 | `fmt_tokens()` 区分 `None` 与 `0`；四项齐全才算 total，不补 0 | §3.3 / §3.4 | 判定改 `is None`；`total_of()` 任一为 None 即返回 None |
| R4 | Claude usage 主源 / 兜底分界，不补 0、不假标 native、不相加 | §3.2 | 「主源可用性判定」七情形表 + 「兜底按 `message.id` 去重」六行边界表；结构上不可能相加 |
| R5 | Provider 回调结果结构统一 | §5.1 / §7.1 | `ScanResult(provider_id, sessions, error, ok, failed_paths, installed)` 为唯一跨层结构；`scan()` 返回它，`on_error` 也构造它 |
| R6 | 增量缓存异常策略（成功才淘汰、失败保留、单条失败不丢会话、空列表≠失败、幽灵会话保留） | §6.3 | 6 个子节：三种结局 / `can_evict` 三条件 / 单条失败「保留+stale」/ 三行区分表 / 幽灵会话 / 生命周期 |

**第二轮（v3 修订）**

| # | 审核要求 | 本文落点 | 结论 |
| --- | --- | --- | --- |
| R7 | `expected=0` 时直接发布 `RoundResult(gen, expected=0, results=[], finished=True)` 并调一次 `on_done`；`_pending` 不得减到 −1；不得伪造 `provider_id=""` 的 `ScanResult` | §7.1「空 Provider 列表的处理」 | 新增 `_on_discovered()` 早退分支，**不经 `_finish`、不碰 `_pending`**；`_finish()` 加 `if self._pending <= 0: return` 防御；反例表逐条写明三种错法的后果 |
| R8 | `probe()` 若涉及文件系统操作，不得在 `refresh()` 主线程调用；补主线程与后台职责边界 | §5.1 / §7.1 开头 | 确认 `os.path.isdir` 是 `stat` 系统调用；`refresh()` 拆成两阶段（`_discover` 后台探测 → `_on_discovered` 主线程扇出）；新增「主线程禁止任何 `stat`/`scandir`/`open`/`json.load`」边界表 |
| R9 | `refresh_s = 0` 统一为「关闭自动刷新，只允许手动」；缺失或非法回退 60；同步 §8 / §11 | §6.1 / §8.2 / §11.2 | `_refresh_gap()` 三分支；触发条件从 `gap <= 0 or ...` 改为 `gap > 0 and ...`；§8.2 加三值语义表 + 「为什么 0 是关闭」；§11 删掉「0 → 每次进页都刷」的旧用例 |
| R10 | `close()` 幂等：重复安全、关闭后不接受刷新、迟到回调不改缓存/UI、确认不与 Qt 生命周期冲突 | §7.2「`close()` 必须幂等」+「与 Qt 原生 `close()` 的关系」 | 两个 `close()` 都以「标志已置→return」开头；`_closed` 检查在 `_pending` 之前；实测 9 个页面均无 `close()` 覆盖、`Island.closeEvent()` 与页面无关；`destroyed` 兜底只改标志不读 Qt 属性 |
| R11 | 修正 §12.1「稳态磁盘读 0 字节」的无依据承诺，未实测前只能标待测 | §12.1「稳态磁盘读 0 字节的说法已撤回」 | 拆出「磁盘元数据（`stat`/`scandir`）」行（**每轮必有**）与「磁盘读（`open`+`read`）」行（**待测**）；从「设计保证」里剔除稳态磁盘读，只留线程 0 / 定时器 0 / 无后台轮询三条 |
| R12 | §12 增加「主线程刷新耗时」与「单次结果处理耗时」两个测量项，防结果集中返回导致 UI 卡顿 | §12.1「主线程开销：两个必须单独测的量」+ §12.2 测量方法 | 两个量单独定义边界（不许跨 `run_bg` 相加）、单独预算（p95 < 8 ms / 单次 < 4 ms）、给出超标时的三种缓解与「须回审核」的边界 |

第一轮审核的页面替换决策（§1.2）：8 条全部落实，其中最关键的一条是「**删 `ui/pages/usage.py` ≠ 删 `services/usage.py`**」。

---

## 2. 模块划分

### 2.1 最终文件清单（5 个生产模块 + 1 个空包）

```
floatisle/services/agent/__init__.py      空文件（与 ui/pages/__init__.py 同规格）
floatisle/services/agent/model.py         AgentSession / AgentUsage / 状态常量 / fmt_tokens / total_of
floatisle/services/agent/providers.py     ScanResult / BaseProvider / ClaudeProvider / DshProvider / 白名单 / _tri
floatisle/services/agent/service.py       AgentService：RoundResult、并发调度、代次、缓存淘汰、close()
floatisle/ui/pages/agent.py               AgentPage：顶部工具行 + 筛选 + 会话列表 + 生命周期双保险
```

不建的东西，以及不建的理由：

| 方案提到 | 不建 | 理由 |
| --- | --- | --- |
| `Registry` | ✅ 不建 | 只有 2 个 Provider，且是固定两个类。`providers.py` 末尾一个 `PROVIDERS = (ClaudeProvider, DshProvider)` 元组就够。造一个 `register()/getAll()/错误隔离/生命周期` 的类，是为了满足架构图而多写 80 行没人用的代码 |
| `Store` | ✅ 不建 | 唯一消费者是 `AgentPage`。状态放页面属性里，页面销毁即释放，天然满足方案 §十二.14「监听器要能释放」 |
| `Scheduler` | ✅ 不建 | 调度逻辑是「`on_show` 时若距上次 >60 s 就跑一次」，共 3 行。抽成类没有收益 |
| `normalizeSession()` 独立函数 | ✅ 不建 | 每个 Provider 的映射逻辑差异极大（DSH 读 JSON 行，Claude 走行扫描 + 去重）。硬抽一个通用 `normalize` 只会变成一个 `if provider == ...` 的巨型分支。映射写在各自 `_read_one()` 里，用同一个 dataclass 收口 |

### 2.2 各模块职责

| 模块 | 职责 | 明确不做 |
| --- | --- | --- |
| `model.py` | 定义 `AgentSession`、`AgentUsage`、五个状态常量、`STATUS_LABELS`、`provider_label()`、`fmt_tokens()`、`total_of()` | 不碰文件系统、不碰 Qt、不 import 任何业务模块 |
| `providers.py` | 定义白名单常量与 `ScanResult`（含 `installed`）；`BaseProvider` 给出 `probe()/scan()/available()` 三方法契约；`_tri()` 三态解析；两个具体 Provider 负责「枚举 → 读 → 映射成 `AgentSession` → 判定状态」 | 不排序（排序在 Service）、不节流、不碰 UI、不写日志到界面 |
| `service.py` | 持有 Provider 实例与增量缓存；`refresh(on_done)` 起 `run_bg`；**`_discover()` 在后台跑 `probe()`、`_on_discovered()` 回主线程扇出**；`RoundResult` 聚合；`_gen` 代次、`_busy` 整轮标志、`_pending` 计数；缓存保留/淘汰；幂等 `close()`；单个 Provider 失败只影响自己 | 不建线程、不建定时器、不做持久化；**主线程不碰任何文件系统调用** |
| `agent.py` (page) | 布局、筛选、排序、渲染、空态/错态、刷新按钮、`_refresh_gap()` 三值语义、`_alive` + `close()` 幂等、`destroyed` → `_on_destroyed` | 不认识任何文件格式；不 import `providers`（只 import `model` 与 `service`） |

**模块数与测试数的对应**：5 个生产模块 ↔ 4 个测试文件（`model` / `providers` / `service` / `page` 各一个；`__init__.py` 不测）。这个对应关系在 §10、§11、§12、§14 中保持一致。

### 2.3 依赖方向

```
ui/pages/agent.py ──► services/agent/service.py ──► services/agent/providers.py ──► services/agent/model.py
                   └──────────────────────────────────► services/agent/model.py
```

- 页面**不** import `providers`。这条约束保证「页面不认识底层格式」（方案 §3.2 第 5 条），也让页面测试可以用假 Provider。
- `service.py` 只 import `core/bg.py`、`core/crash.py`、`core/config.py`——与仓库现有 `services/*` 一致，不破坏分层（`services/` 不 import `ui/`）。
- `providers.py` 只用 `pathlib`、`json`、`os`、`re`、`datetime`。**不 import `httpx`、不 import `psutil`**。

### 2.4 读取白名单（修正意见 7）

`providers.py` 顶部集中定义，任何新增路径必须先改这张表：

| Provider | 只读 | 用途 |
| --- | --- | --- |
| Claude | `~/.claude/projects/<escaped>/<uuid>.jsonl` | 会话正文（标题、cwd、模型、消息、usage、末尾状态） |
| Claude | `~/.claude/projects/` 的**一级目录名** | 枚举用（`os.scandir`，不递归其它位置） |
| DSH | `~/.dsh/storages/session_projcache/sessions/<session-id>.json` | 会话投影（标题、cwd、模型、token totals、turn 边界） |
| DSH | `~/.dsh/sessions/<workspace>/<session-id>/session.v4.jsonl.zstd` 的 **`stat()`** | 只取 `st_size` / `st_mtime_ns` 判断 `on_disk`，**不读内容** |

显式禁止（写进模块 docstring，评审时逐条核对）：

1. 禁读 `~/.claude/settings.json`（含 `ANTHROPIC_AUTH_TOKEN`）。
2. 禁读 `~/.claude/credentials*`、`~/.claude/session-env/`、`~/.claude/daemon/`、`~/.claude/jobs/`。
3. 禁读 `~/.dsh/.credentials.yaml`、`~/.dsh/profiles/`、`~/.dsh/.dshw-*.json`、`~/.dsh/prompt-inject.md`、`~/.dsh/dsh-ops/`。

实现约束：

- 一律用 `os.scandir()` 逐层枚举，**禁止** `Path.glob("**")` / `os.walk()`（避免符号链接与深层递归）。
- 所有路径来自 `Path.home()` 与本表拼接，**不接受任何来自文件内容或界面的路径**。
- 不写文件。整个 `agent` 包对文件系统是只读的。

> 白名单是本设计唯一的安全边界，`providers.py` 里出现 `open(` 的地方必须能在上表里找到对应行。评审用 `grep -n "open(" providers.py` 逐条对。

---

## 3. 数据结构

### 3.1 `AgentSession`

```python
# floatisle/services/agent/model.py
from dataclasses import dataclass, field

STATUS_ACTIVE = "active"
STATUS_IDLE = "idle"
STATUS_COMPLETED = "completed"
STATUS_ERROR = "error"
STATUS_UNKNOWN = "unknown"
STATUSES = (STATUS_ACTIVE, STATUS_IDLE, STATUS_COMPLETED, STATUS_ERROR, STATUS_UNKNOWN)

STATUS_LABELS = {
    STATUS_ACTIVE: "运行中",
    STATUS_IDLE: "空闲",
    STATUS_COMPLETED: "已完成",
    STATUS_ERROR: "异常",
    STATUS_UNKNOWN: "未知",
}


@dataclass
class AgentUsage:
    """一个会话的 token 用量。四项为 None 表示该 Provider 给不出这一项。"""
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    total_tokens: int | None = None
    source: str = "unknown"      # "native" | "estimated" | "unknown"


@dataclass
class AgentSession:
    id: str                      # 全局唯一，形如 "claude:<uuid>" / "dsh:session-<uuid>"
    provider_id: str             # "claude" | "dsh"
    title: str = ""
    project_path: str = ""       # 项目名，取 working_directory 末段
    working_directory: str = ""
    model: str = ""
    status: str = STATUS_UNKNOWN
    started_at: int = 0          # epoch 毫秒，0 = 未知
    updated_at: int = 0          # epoch 毫秒，0 = 未知
    message_count: int | None = None
    usage: AgentUsage | None = None
    on_disk: bool = True         # False = 投影里有、本地会话文件已不存在
    metadata: dict = field(default_factory=dict)
```

字段来源逐项对应方案 §3.4 的清单：`id` / `providerId` / `title` / `projectPath` / `workingDirectory` / `model` / `status` / `startedAt` / `updatedAt` / `messageCount` / `usage` / `metadata` 全部覆盖，另加 `on_disk`（修正意见 4 要求）。

设计约束：

- **时间是 int 毫秒**，与 `cfg`、`monotonic()`、Qt 的 `QDateTime` 都不混用。Claude 的 ISO8601 在这里转一次，此后全链路是整数，排序不会踩时区。
- **`id` 带 Provider 前缀**，落实方案 §10.2「不同 Provider 的 Session ID 不冲突」。原始 id 留在 `metadata["raw_id"]`。
- **`message_count` 可为 None**，不补 0。DSH 的 `turns` 是「轮次」不是「消息数」，语义不同；DSH 一律给 `None`，Claude 给「去掉 sidechain 后的消息行数」。方案 §3.5 要求「缺失字段」显式处理，用 `None` 比用 0 诚实。
- **`metadata` 只放已知键**，本期是 `{"raw_id", "turns"|"file_size", "source_path"}`。**不放**任何 cwd 之外的路径、不放凭据、不放消息正文（方案 §十二.17）。

### 3.2 `AgentUsage` 四项映射与 `totalTokens` 口径（修正意见 3）

#### DSH

数据源：`record.rows.tokenUsage.val.totals`（Phase 0 §4.6 实测结构）。

| `AgentUsage` 字段 | DSH 原始字段 | 实测样本（`session-041d1fdf`） |
| --- | --- | ---: |
| `input_tokens` | `uncachedInputTokens` | 3 015 650 |
| `output_tokens` | `outputTokens` | 743 481 |
| `cache_read_tokens` | `cacheReadTokens` | 346 222 528 |
| `cache_write_tokens` | `cacheWriteTokens` | 0 |
| `total_tokens` | 四项齐全才求和（§3.4） | **349 981 659** |
| `source` | 四项齐全时 `"native"`，否则 `"unknown"` | — |

- `totalTokens` 公式：`uncachedInputTokens + outputTokens + cacheReadTokens + cacheWriteTokens`，**且要求四项都存在**。
  用同一公式验算 `tokenMeasurement.anchor.usage.totalTokens`：2 309 + 743 + 386 944 + 0 = **389 996**，与该字段实测值一致 → 公式成立。
- **`cacheWriteTokens` 在本机 77 条会话里恒为 0**，是真实读到的 0，计入 total。不做「读到 0 就省略」的优化——省略会让 `0` 变成「未知」。
- 结构完整性判定：`tokenUsage.val.totals` 缺失、不是 dict、或任一字段不是 `int` 时，`usage` 降级为 `None`（`source` 不出现 `native`）。实测 77/77 都齐全，但这是数据现状，不是结构保证。

#### Claude Code

两条数据源，主次分明：

**主源：`cost-state` 行（文件最后一行，每会话 1 条）** —— `modelUsage` 是按模型聚合的官方累计值：

```json
"modelUsage": {
  "claude-opus-5[1m]": {"inputTokens": 101761, "outputTokens": 39151,
                        "cacheReadInputTokens": 4723456, "cacheCreationInputTokens": 0,
                        "costUSD": 3.849308},
  "claude-haiku-4-5":  {"inputTokens": 745, "outputTokens": 27,
                        "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}
}
```

| `AgentUsage` 字段 | Claude 原始字段 | 多模型时 |
| --- | --- | --- |
| `input_tokens` | `inputTokens` | 各模型求和 |
| `output_tokens` | `outputTokens` | 各模型求和 |
| `cache_read_tokens` | `cacheReadInputTokens` | 各模型求和 |
| `cache_write_tokens` | `cacheCreationInputTokens` | 各模型求和 |
| `total_tokens` | 四项齐全才求和（§3.4） | 先逐模型求和，再算 total |
| `source` | `"native"`，**仅当结构完整** | — |

#### 主源可用性判定（审核意见二.4）

「结构完整」有严格定义，不满足就**整体放弃主源**，不做部分采用：

| 情形 | 处理 |
| --- | --- |
| 没有 `cost-state` 行 | 主源不存在 → 走兜底 |
| `cost-state` 行有，但 `modelUsage` 缺失 / 为 `null` / 不是 dict | 主源不可用 → 走兜底 |
| `modelUsage` 是**空对象** `{}` | 主源不可用 → 走兜底（空聚合不等于「用量为 0」） |
| 某个模型的四字段**齐全**且都是合法整数 | 该模型计入求和 |
| 某个模型的四字段**有缺失**（如只有 `inputTokens`） | **该模型整体不计入**，并标记主源「部分不完整」 |
| 部分模型完整、部分模型不完整 | **不用主源**，整体走兜底（因为残缺的聚合值会低估用量） |
| 所有模型都完整 | 用主源，`source="native"` |

**绝不把缺失字段补 0**，**绝不把部分完整的聚合值标成 `native`**。宁可整条降级到 `estimated`，也不给用户一个看起来精确、实际偏小的 `native` 数字。

#### 兜底：`assistant.message.usage`，必须先按 `message.id` 去重

只有主源不可用时才启动兜底。Phase 0 §4.2 实测：一个会话 119 行 assistant，只有 **56 个唯一 `message.id`**；同 id 的多行 `usage` 字节级相同（实测「同一 id 多行 usage 不一致的条数: 0」），重复的原因是同一条回复被拆成 `thinking` / `tool_use` 等多行落盘。

| 累计方式 | input | output | cacheRead |
| --- | ---: | ---: | ---: |
| 不去重直接累加 | 225 805 | 85 133 | 9 676 544 |
| **按 `message.id` 去重后** | **100 536** | **39 098** | **4 588 800** |
| 官方 `modelUsage` | 102 506 | 39 178 | 4 723 456 |

- 不去重会把 token 虚增 **2.11 倍**（225 805 / 100 536 = 2.246，85 133 / 39 098 = 2.177）。
- 去重后与官方 `modelUsage` 差约 1.9%（100 536 vs 102 506）——差异来自 `modelUsage` 把子 agent 与 title 生成等旁路调用也算进去了。这就是兜底只能标 `estimated` 的原因。

兜底的边界处理：

| 情形 | 处理 |
| --- | --- |
| `assistant.message.usage` 缺失 | 该行跳过不计 |
| `usage` 里某字段缺失 | 该字段记 `None`（不补 0），`total_tokens` 随之 `None`（§3.4） |
| `message.id` 缺失 | 用 `message.uuid` 或行内 `uuid` 代替；两者都没有则该行不计（无法安全去重） |
| 同一 `message.id` 多行且 `usage` 不一致 | 取**第一条**，并 `crash.note` 记一次（实测 0 例，但不假定永不发生） |
| 一条 `assistant` 行都没有 | `usage = None` |
| 所有行都有但字段全缺 | `usage = AgentUsage(source="estimated")`，四项全 `None`，`total=None` |

**主源与兜底绝不相加。** 二者是互斥的两条路径，同一时刻最多一条产出 `AgentUsage`。代码上用一个 `if 主源可用: ... else: ...` 保证结构上不可能相加。

#### 跨 Provider 不可相加（方案 §8.2「只有确认数据含义一致时才能合并统计」）

| 维度 | DSH | Claude | 可直接相加？ |
| --- | --- | --- | --- |
| `input_tokens` 是否含缓存命中 | **否**（字段名就是 `uncached`） | **是**（本机 `cache_creation` 恒 0，`input_tokens` 未扣缓存） | ❌ |
| 缓存写入语义 | `cacheWriteTokens`（实测恒 0） | `cacheCreationInputTokens` + `cache_creation.ephemeral_5m/1h` | ❌ |
| 是否含旁路调用 | 未含（只有主会话） | `modelUsage` 含 title/子 agent | ❌ |
| `source` 分布 | 纯 `native` | `native` 或 `estimated` | ❌ |

**结论：Agent 页只在单个会话行上展示该会话的 token，不做跨 Provider 合计，不做「今日总用量」。** 页面上任何数字都能追到某一条会话。若将来要做汇总，必须先定义归一化口径，不能直接 `sum()`。

### 3.3 `fmt_tokens()` 与零/未知的区分

`total_tokens` 实测最大 3.5 亿，直接 `str()` 会撑破 30 px 行高。`model.py` 提供：

```python
def fmt_tokens(n: int | None) -> str:
    """None = 未知（显示破折号）；0 = 真的是 0（显示 0）。两者绝不混同。"""
    if n is None:
        return "—"
    if n < 10_000:
        return str(n)
    if n < 1_000_000:
        return f"{n / 1000:.1f}K"
    return f"{n / 1_000_000:.1f}M"
```

修正要点（审核意见二.3）：**旧版 `if not n: return "—"` 会把 `0` 也显示成破折号**，等于把「真的是 0」伪装成「不知道」。新版的判定是 `is None`，不是真假值。

| 输入 | 输出 | 含义 |
| --- | --- | --- |
| `None` | `—` | 未知 / Provider 给不出 |
| `0` | `0` | 确实是 0 |
| `2309` | `2309` | — |
| `9999` | `9999` | — |
| `10000` | `10.0K` | — |
| `349981659` | `350.0M` | — |

不引入 `ui/widgets.py` 的 `fmt_bytes`（那是字节语义，单位后缀不同）。

### 3.4 `total_tokens` 的完整性规则（审核意见二.3）

**只有当四项都拿到了可靠数值，才计算 `total_tokens`；任一项为 `None` 时 `total_tokens` 必须为 `None`。**

```python
def total_of(*parts: int | None) -> int | None:
    """四项齐全才求和；任一为 None 就返回 None（不把缺失当 0）。"""
    if any(p is None for p in parts):
        return None
    return sum(parts)          # type: ignore[arg-type]
```

`total_of()` 定义在 `model.py`，两个 Provider 共用它算 `total_tokens`（§3.2 的映射表里三个字段都写「四项齐全才求和（§3.4）」，指的就是调用它）。

规则：

| 情形 | `total_tokens` | 说明 |
| --- | --- | --- |
| 四项齐全（含全 0） | 四项之和，可以是 `0` | `0` 是合法值，不等于未知 |
| 任一项缺失 | `None` | **不把缺失当 0** |
| 全部缺失 | `None`，且 `usage` 直接是 `None` | — |

为什么这条很重要：DSH 的 `cacheWriteTokens` 实测恒为 0，但那是**真实读到 0**（字段存在）；而 Claude 的 `modelUsage` 里某个模型可能整块缺 `cacheCreationInputTokens`（字段不存在）。前者算 0，后者算未知，两者在 UI 上一个显示 `350.0M`、一个显示 `—`，语义完全不同。

原始字段映射继续保持各自独立（DSH 用 `totals`，Claude 用 `modelUsage` / `assistant.message.usage`），**不做跨 Provider 的字段名归一化**。

---

## 4. 五种会话状态的判定依据

### 4.1 判定矩阵

| status | Claude Code | DeepSeek Harness |
| --- | --- | --- |
| `active` | **不产出**（见 §4.2） | 三态真值表的第 1/2/3/4/7 行（见 §4.4） |
| `idle` | 有消息行，但末条是 `user`，或末条 `assistant` 的 `stop_reason != "end_turn"`；会话文件存在但 0 条消息行 | 三态真值表的第 5/6 行 |
| `completed` | 末条消息行是 `assistant` 且 `message.stop_reason == "end_turn"` | **不产出**（见 §4.3） |
| `error` | **不产出** | **不产出** |
| `unknown` | 文件不可读 / 整体解析失败 / 缺 `sessionId` / 坏行占比 > 50% | 三态真值表的第 8/9 行；整体解析失败 |

两个 Provider **都产不出 `error`**。这是本期能力边界，不是遗漏。UI 保留「异常」筛选与红色状态渲染，筛到空时走空态文案「没有异常会话」。将来任何 Provider 能拿到错误信号时，只要把 `status` 设成 `"error"` 即可生效，页面不需要改。

**DSH 的状态判定必须走 §4.4 的九行真值表，不允许在别处再写一个 `if` 分支。** 判定逻辑只出现在 `DshProvider._status_of(rows)` 一个函数里，这是唯一实现点。

### 4.2 Claude 为什么没有 `active`（修正意见 1）

Phase 0 §4.4 与本轮补测的结论是：**本机不存在把运行进程绑定到具体会话的可靠信号**。

| 候选信号 | 实测 | 能否用 |
| --- | --- | --- |
| `~/.claude/ide/` | 空目录 | ❌ |
| `~/.claude/sessions/` | 空目录 | ❌ |
| `~/.claude/session-env/<uuid>/` | 有 2 个目录，**内含 0 个文件** | ❌ |
| `~/.claude/daemon/pty-pids` | 空 | ❌ |
| `~/.claude/jobs/pins.json` | `{}` | ❌ |
| `~/.claude/daemon/attach-journal/*.json` | 有 `pid` + `procStart`，**无 sessionId**，且是历史记录 | ❌ |
| `psutil` 遍历进程 `open_files()` 找持有者 | 16 个进程 562 个句柄耗时 **1 278 ms**，且本机无任何进程持有会话文件 | ❌（太慢，且 DSH/Claude 都不长期持有句柄） |
| 进程 `cmdline` 含 `--session-id` | 当前无 claude 进程；即便有，cli 参数只在启动时出现，`--resume` 后的会话 id 不在参数里 | ⚠️ 不可靠 |

「mtime 在 120 秒内 + 系统里有 claude 进程」这种组合判定，在**两个会话同时存在、只有一个在跑**的场景下必然误判，且用户刚敲完一行就离开时 mtime 会持续新鲜，造成「假运行中」。方案 §3.4 明确「不要将无法确认的状态强行转换成 active」，方案 §十二.16 明确「不允许伪造 Provider 状态」。

**因此：`ClaudeProvider` 的返回值里永远不出现 `active`。** 判定 `completed` 的条件是文件内可证的事实（末条 assistant 的 `stop_reason == "end_turn"`，两个实测文件均满足），不是推断。

`idle` 的两种情形需要区分一下，因为文案可以更准：

- 末条 `user` → 用户已提问、模型还没答完 → `idle`（会话活着，但没在动）。
- 末条 `assistant` 且 `stop_reason == "tool_use"` → 工具调用中 → `idle`。
- 文件存在但一条 `user`/`assistant` 都没有 → `idle`（空会话），`title` 用「（无标题）」。

### 4.3 DSH 为什么没有 `completed`（修正意见 2）

方案 §4.2 与 §5.3 都要求状态可信。Phase 0 §4.5 已经发现 projcache 无法区分「正常完成 / 用户中断 / 出错」，本轮把它钉死：

**逐条对照表（61 个有磁盘文件的会话，解 zstd 尾帧读 `turn/end.reason.kind` 作为真值）：**

| `reason.kind` | `openTurnStartSeq` | `approvalState.turnOpen` | `llmRetry` | `goal.failure` | `conversationContinuation` | `sessionStats.openStep` | 条数 |
| --- | --- | --- | --- | --- | --- | --- | ---: |
| `completed` | null | false | `{}` | null | `failedAttempt:false, ending:null` | null | 26 |
| `aborted` | null | false | `{}` | null | `failedAttempt:false, ending:null` | null | 5 |
| `error` | null | false | `{}` | null | `failedAttempt:false, ending:null` | null | 1 |
| （尾帧无 turn/end） | null | false | `{}` | null | `failedAttempt:false, ending:null` | null | 28 |
| （运行中） | **1403** | **true** | `{}` | null | `admitted:true` | `{turn:4,step:20,…}` | 1 |

`completed` / `aborted` / `error` 三行的**所有字段完全一样**。`lastStepBoundary.kind` 也不区分：

| `reason.kind` | `lastStepBoundary.kind` | 是否打开 turn | 条数 |
| --- | --- | --- | ---: |
| （无） | null | closed | 28 |
| `completed` | `end` | closed | 26 |
| `aborted` | `end` | closed | 5 |
| `error` | `end` | closed | 1 |
| （无） | `start` | **OPEN** | 1 |

`sessions/` 目录实测 61 个 `session.v4.jsonl.zstd`，`sessionStats.turns` 与 `len(turnOutline.turns)` **完全一致（抽查 12 条全部相等）**，所以 `turns > 0` 是可靠的「有过对话」判据；但「怎么结束的」只在 zstd 里。

**解 zstd 在本机做不到（不加依赖的前提下）：**

| 检查项 | 结果 |
| --- | --- |
| `compression.zstd`（Python 3.14+） | 无（运行时 3.12.10） |
| `zstandard` / `pyzstd` wheel | 未安装 |
| 系统 `zstd.dll` / `libzstd.dll` | 都不存在 |
| `ctypes.CDLL('zstd')` / `find_library('zstd')` | 均失败 |
| DSH 自带的 zstd | 纯 TS 实现（`dsh-session-persistence-jsonl/src/zstd.ts`），无 `.node` 原生模块 |
| Node `zlib.zstdDecompressSync` | **可用**，61 会话扫尾帧 60 ms —— 但不能假定用户装了 Node |

方案 §十二.4「不随意增加依赖」，本期不加 `pyzstd`。**所以 DSH 只出 `active` / `idle` / `unknown`。**

### 4.4 DSH 状态三态判定真值表（审核意见二.1）

两个信号各自先归一成 `True` / `False` / `None`（= 不可知），**绝不把缺失、`null`、类型异常当成 `False`**：

```python
def _tri(value) -> bool | None:
    """把任意 JSON 值归一成三态。只认真正的布尔。"""
    if value is True:
        return True
    if value is False:
        return False
    return None            # None / 缺失 / 0 / "false" / [] / {} 全部归 None
```

两个信号的取法：

| 信号 | 原始位置 | `True` | `False` | `None` |
| --- | --- | --- | --- | --- |
| `open`（有 turn 未关） | `rows.turnBoundary.val.openTurnStartSeq` | 是**非负整数**（0 也算打开） | 显式 `null` | `turnBoundary` 缺失 / `val` 不是 dict / 键缺失 / 值是字符串或浮点 |
| `approve`（有待审批） | `rows.approvalState.val.turnOpen` | `true` | `false` | `approvalState` 缺失（实测 9/77）/ `val` 不是 dict / 键缺失 / 非布尔 |

**判定真值表（9 种组合，穷举）：**

| # | `open` | `approve` | 结果 | 理由 |
| --- | --- | --- | --- | --- |
| 1 | True | True | **`active`** | 双信号一致确认 |
| 2 | True | False | **`active`** | 有 turn 打开即是活跃 |
| 3 | True | None | **`active`** | **信号冲突时保留明确的 active 证据** |
| 4 | False | True | **`active`** | 有待审批的 turn，模型侧可能没开新 turn |
| 5 | False | False | **`idle`** | 双信号一致确认关闭 |
| 6 | False | None | **`idle`** | `turnBoundary` 明确关闭，`approvalState` 不可知 → 采信唯一可用的明确证据 |
| 7 | None | True | **`active`** | 有审批在等，必是活跃 |
| 8 | None | False | **`unknown`** | 唯一可用的信号说「没打开」，但主信号缺失 —— **不能确认，不猜 idle** |
| 9 | None | None | **`unknown`** | 两个都不可知 |

关键判定说明：

- **第 3、7 行是「冲突优先 active」**：审核意见要求「如果存在信号冲突，优先保留明确的 active 证据」。`active` 是「有证据证明在跑」，`idle` 是「有证据证明不在跑」，前者证据更强（turn 打开是硬状态，审批等待是硬状态），所以取并集。
- **第 6 行判 `idle` 而非 `unknown`**：审核原文「`turnBoundary` 明确存在且关闭，同时 `approvalState` 缺失或明确关闭时，可以判定 idle」。这里 `turnBoundary` 是主信号且明确，`approvalState` 只是辅助，辅助不可知不该拖累主信号。
- **第 8 行判 `unknown` 而非 `idle`**：主信号缺失时，只剩「没在等审批」这一条弱证据。会话可能正在跑（只是 turnBoundary 读写异常），判 `idle` 会造假。实测 0 例落在这一格，但结构上必须定义。
- **`turns == 0` 的空会话**：其 `turnBoundary` 实测存在（`openTurnStartSeq: null`），走第 5 或第 6 行 → `idle`。标题「（无标题）」。它是「已建立但没聊过」，不是「读不到」。
- **`on_disk=False` 不参与状态判定**：见 §4.6。

`approvalState` 实测缺失 9/77，`turnBoundary` 实测缺失 0/77 —— 所以第 8、9 行在本机数据上是 0 例，但它们必须存在，因为「实测 0 例」不等于「结构上不可能」。

### 4.5 `idle` 不区分「正常结束」与「中断」的后果

DSH 的 26 个正常完成会话和 5 个用户中断会话，在页面上都显示「空闲」。这在语义上是**弱化**。

评审时需要确认这一点可接受。如果不接受，唯一出路是允许新增 `pyzstd`（约 1 MB wheel，纯 C 扩展，无外部服务依赖），届时 DSH 可升级到完整 5 态，改动量限于 `DshProvider._read_one()` 内 20 行。见 §14.1。

**本期结论（审核已确认）：不加 `pyzstd`，DSH 不产出 `completed`。**

### 4.6 幽灵会话（修正意见 4）

Phase 0 §4.6 实测：projcache 有 **77** 条，磁盘 `sessions/` 只有 **61** 条，多出 **16** 条。16 条里 `openTurnStartSeq` 全部为 null（**没有一条会被误判成 active**），`turns` 从 1 到 17 不等，创建时间从 08-17 到 11-30 分布。

处理规则：

1. **不删除**、**不改 projcache**（Provider 对 DSH 目录只读）。
2. **照常显示**，`on_disk=False`。
3. 状态**不因 `on_disk=False` 而改变**：它有自己的 `turnBoundary`，该判 `idle` 就判 `idle`。方案 §十二.16 禁止「伪造状态」，所以也不能因为文件没了就一律打成 unknown。
4. 视觉上：标题右侧加一个浅色「本地文件缺失」小字（`theme.text3(0.7)`），不进 `metadata` 之外的结构。

为什么不隐藏：这 16 条里有「电脑蓝屏重启原因排查」「卸载 dsh-purge 插件」这类用户可能想找回来的历史。隐藏等于数据丢失的错觉。

---

## 5. 两个 Provider 的读取流程

### 5.1 公共契约

```python
# floatisle/services/agent/providers.py
from dataclasses import dataclass, field


@dataclass
class ScanResult:
    """一次 Provider 扫描的结果。成功、失败、未安装走同一个结构。"""
    provider_id: str
    sessions: list[AgentSession] = field(default_factory=list)
    error: str = ""          # 空串 = 成功；非空 = 该 Provider 整体失败
    ok: bool = True          # 冗余但显式，等价于 not error
    installed: bool = True   # False = probe() 判定目录不存在，跳过扫描
    failed_paths: list[str] = field(default_factory=list)   # 单条失败的文件（不上屏）


class BaseProvider:
    id: str = ""
    name: str = ""

    def probe(self) -> bool:
        """目录是否存在。内部是 os.path.isdir —— 这是一次 **stat 系统调用**，
        属于文件系统操作，因此只能在 run_bg 的工作任务里调（§7.1），不得在主线程调。"""
        ...

    def scan(self, cache: dict) -> ScanResult:
        """穷举式扫描，绝不抛异常。cache 是本 Provider 私有的增量缓存 dict。
        内部会先调 probe()，未安装时返回 installed=False 的空结果并短路。"""
        ...
```

**`probe()` 是文件系统操作，不是纯内存判断。** `os.path.isdir()` 走 `stat()`，在机械盘/网络盘上有毫秒级抖动，主线程连调两次就是一次可感知的卡顿源。因此本设计把它**整体挪进 `run_bg` 的工作任务**（§7.1），主线程一次 `stat` 都不做。这是本次修订改正的一个真实缺陷：上一版 §7.1 的 `providers = [p for p in PROVIDERS if ... and p.probe()]` 在主线程跑，与本设计「主线程零 I/O」的原则自相矛盾。

`ScanResult` 是本设计里**唯一**的跨层传输结构，成功、失败、未安装三种结局都用它：

| 字段 | 成功 | 整体失败 | 部分失败 | **未安装** |
| --- | --- | --- | --- | --- |
| `provider_id` | 有值 | 有值 | 有值 | 有值 |
| `sessions` | 全部会话 | **上次缓存的会话**（见 §6.3.2、§6.3.3） | 本轮读成功的会话 + 上次缓存里未失效的 | `[]` |
| `error` | `""` | 友好文案 | `""`（单条失败不上屏，只记 `failed_paths`） | `""` |
| `ok` | `True` | `False` | `True` | `True` |
| `installed` | `True` | `True` | `True` | **`False`** |
| `failed_paths` | `[]` | `[]` | 有值，只进 `crash.warn` | `[]` |

**`installed=False` 不是错误。** 用户没装 Claude Code 是正常状态，不该显示「读取失败」，该进空态 A（§9.5）。用独立的布尔而不是拿 `ok=False` 兼表两种含义，是为了让 §7.3 的错误隔离只处理真正的读取失败。

**Provider 身份永远不丢**：`ScanResult.provider_id` 在四条路径上都必须有值，`AgentService._finish()` 用它归位。

`cache` 由 `AgentService` 按 Provider 分配一个 dict，生命周期跟随 Service 实例（跟页面同寿）。

### 5.2 ClaudeProvider

```
probe()   os.path.isdir(~/.claude/projects)
   │
scan(cache)
   ├─ os.scandir(~/.claude/projects) → 一级子目录
   │     └─ os.scandir(dir) → *.jsonl
   │           └─ stat() → (size, mtime_ns)
   │                 └─ cache 命中且 size+mtime 未变 → 复用上次的 AgentSession
   │                       └─ 未命中 → _read_one(path)
   │
   └─ _read_one(path)
         ├─ 逐行 json.loads（坏行跳过，计数）
         ├─ 累积：aiTitle → title
         │        cwd（最后一次出现）→ working_directory
         │        timestamp（最大值）→ updated_at
         │        assistant.message.model → model
         │        assistant.message.id → usage 去重键
         │        assistant.message.usage → 兜底累计
         │        cost-state.modelUsage → 主源 usage
         │        末条 user/assistant 行 → status 判定
         └─ 产出 AgentSession
```

关键细节：

| 点 | 做法 | 依据 |
| --- | --- | --- |
| 标题 | `ai-title` 行的 `aiTitle`；无则用 cwd 末段 + 「会话」 | 实测 `a03e414a` 有 `aiTitle`，`7fb799b9` 也有 |
| cwd | 行内 `cwd` 字段**最后一次出现的值** | 同一文件内 cwd 会变（`a03e414a`：`C:\Users\nian` → `C:\Users\nian\dsh-purge-cwd-fix-wsl`）。目录名 `C--Users-nian` 的 `--` 转义不可逆推（对应 3 个不同 cwd） |
| 模型 | `assistant.message.model` 的**最后一次非空值**；`cost-state` 存在时优先用 `modelUsage` 的键（单模型时） | 实测本机是 `deepseek-flash`，不是 Anthropic 模型名 —— **不得硬编码模型映射** |
| 更新时间 | 所有含 `timestamp` 的行取最大值 | 最后一行是 `cost-state`，**没有 timestamp**；直接取末行会得到空值 |
| 开始时间 | 首个含 `timestamp` 的行 | — |
| 消息数 | `type in ("user","assistant")` 且 `isSidechain is not True` 的行数 | 实测两个文件 `isSidechain` 全为 false |
| 增量粒度 | **文件级**：`(size, mtime_ns)` 都未变则整条跳过 | 单文件全量解析实测 15.7 ms（2 文件 1.46 MiB），不值得做行级偏移。会话数上千时再改 |
| 坏行处理 | 单行 `json.JSONDecodeError` → 跳过并计数；坏行占比 > 50% 才把整条降级为 `unknown` | 会话文件正在被写入时尾部可能是半行 |

**为什么用全量逐行扫而不是尾读：** 实测尾读 256 KiB 能覆盖 `ai-title` / `cost-state` / 末条 `end_turn`（两个文件都命中），成本 0.82 ms/轮。但**标题与初始 cwd 在文件头部**，只用尾读就拿不到。折中是：首次（cache 未命中）全量扫，之后用 `size+mtime` 判定，未变就完全跳过——增量成本降为 0，而不是 0.82 ms。见 §6.2。

### 5.3 DshProvider

```
probe()   os.path.isdir(~/.dsh/storages/session_projcache/sessions)
   │
scan(cache)
   ├─ os.scandir(cache 目录) → *.json
   │     └─ stat() → mtime_ns
   │           └─ 命中且 mtime 未变 → 复用
   │                 └─ 未命中 → _read_one(path)
   │
   ├─ 一次性建 disk_index：os.scandir(~/.dsh/sessions) → 二层 → session-id 集合
   │     （只 stat 目录，不 open 任何 .zstd）
   │
   └─ _read_one(path)
         ├─ json.load（整文件，611 KiB / 77 个，21.85 ms）
         ├─ record.identity.cwd → working_directory, createdAt → started_at
         ├─ rows.title.val → title
         ├─ rows.modelSelection.val.lastUsed.model → model
         ├─ rows.tokenUsage.val.totals → AgentUsage
         ├─ rows.sessionStats.val → turns, message_count=None
         ├─ rows.timeContext.val.lastMessageTime → updated_at（回退链见下）
         ├─ rows.turnBoundary.val + rows.approvalState.val → status（走 §4.4 九行真值表，_status_of()）
         └─ on_disk = (id in disk_index)
```

`updated_at` 回退链（实测缺失率很高，**必须四级回退**）：

| 优先级 | 字段 | 缺失率（77 条实测） |
| ---: | --- | ---: |
| 1 | `rows.timeContext.val.lastMessageTime` | 32/77 为 null |
| 2 | `rows.sessionListMetadata.val.lastPromptAt` | 28/77 为 null |
| 3 | `record.identity.createdAt` | 0/77 |
| 4 | projcache 文件 `mtime` | 0/77 |

四级全空在结构上不可能（第 3 级一定有），所以 `updated_at` 永不缺。

其他字段缺失处理：

| 字段 | 缺失率 | 缺失时 |
| --- | ---: | --- |
| `title` | 28/77（且这 28 条恰好都是 `turns == 0`） | 「（无标题）」 |
| `modelSelection` | 0/77 | — |
| `tokenUsage` | 0/77 | `usage = None` |
| `approvalState` | 9/77 | 只信 `turnBoundary`；按 §4.4 真值表，主信号缺失时才可能落到 `unknown`（第 8、9 行） |
| `workingDirectory` | 6/77 | 回落到 `identity.cwd` |
| `contextPressure` / `tokenMeasurement` / `plan` / `goal` | — | 本期不用，不读 |

**为什么读整文件而不做部分解析：** 611 KiB / 77 个文件全量 `json.load` 实测 21.85 ms，只取 4 个必需字段的版本 0.16 ms 需要手写流式 JSON 解析器——收益 21 ms，成本是一个自研解析器，不值。会话数到 1000 时再优化（届时 284 ms，仍可接受，配合增量缓存实际每轮只解析变化的那几条）。

**为什么不用 `~/.dsh/sessions/` 做主索引：** 磁盘 61 条 ⊂ projcache 77 条。以磁盘为主索引会丢 16 条历史。projcache 是超集，且字段更全（标题、token、状态都在里面）。

### 5.4 排序（方案 §6.4）

排序由 `AgentService._sort()` 统一做，Provider 里不重复实现：

```python
def _rank(s: AgentSession) -> tuple:
    return (0 if s.status == STATUS_ACTIVE else 1,
            -(s.updated_at or 0),
            0 if s.updated_at else 1,
            s.title)
```

四级键：运行中优先 → 最近活动倒序 → 时间未知靠后 → 标题字典序（保证稳定，避免每次刷新顺序抖动）。

---

## 6. 增量缓存与刷新机制

### 6.1 触发点只有两个（修正意见 6）

| 触发 | 代码位置 | 条件 |
| --- | --- | --- |
| 页面显示 | `AgentPage.on_show()` | `gap = _refresh_gap()`；`gap > 0 and (not self._updated or monotonic() - self._updated > gap)` |
| 用户点刷新 | `refresh_btn.clicked` | `gap` **不参与**判断；只受 `not self._pending` 约束（防重入） |

**`agent.refresh_s` 的三个取值域，语义互斥且明确**：

| 取值 | 语义 | `on_show()` 行为 | `refresh_btn` 行为 |
| --- | --- | --- | --- |
| `0` | **关闭自动刷新，只允许手动刷新** | **不自动刷**（连首次进入也不刷，列表为空时显示空态 + 「点刷新」提示） | 照常可点，点了就刷 |
| `> 0`（默认 60） | 进页节流阈值 | 距上次刷新超过该值才刷 | 照常可点 |
| `< 0` / 非法 / 缺失 | 视为配置无效 | 按 `60` 处理 | 照常可点 |

```python
def _refresh_gap(self) -> int:
    """读 agent.refresh_s。< 0、非法、缺失一律回退 60；0 原样返回（0 = 只手动刷新）。"""
    raw = cfg.get("agent.refresh_s")
    if raw is None:
        return 60
    try:
        gap = int(raw)
    except (TypeError, ValueError):
        return 60
    return gap if gap >= 0 else 60
```

要点：

- **`0` 只关自动刷新，不关手动刷新。** 这一条是本次修订改正的第二处缺陷：上一版把 `gap <= 0` 写成「每次都刷」，等于把 `0` 解释成了「最激进」，与 `agent.refresh_s=0` 的注释「0 = 只手动刷新」正好相反。改成 `gap > 0 and ...` 之后，`0` 短路整条判断 —— 自动刷新彻底不发生。
- 为什么不用 `int(cfg.get(...) or 60)`：`or` 会把 `0` 当成假值替换成 `60`，正好吃掉这个语义。
- `try/except` 兜住配置被手改成字符串的情况（`int("abc")` 抛 `ValueError`）。
- `gap < 0` 视为无效而不是「更激进」：负数没有业务含义，多半是手改错了，回退 60 比让它变成立即刷新更不容易出事。

按钮点击走 `self.refresh()`，`on_show()` 走上面那条判断，两者最终都进 `AgentService.refresh()`，服务内部还有 `_pending` 挡重入（§7.1）。

**没有 QTimer、没有 threading.Timer、没有 QThread。** 用户停在页面上超过一个节流周期不会自动刷新——这是有意的：方案 §7.3 要求「页面隐藏时降低频率」，这里做到极端（隐藏时为零），换来的是零后台开销，代价是长驻页面时数据会变旧。刷新按钮就在标题右边，一直是可点的。

页面离开后再回来：`gap > 0` 且超过节流周期会立刻刷一次，周期内回来用缓存值；`gap == 0` 时永远用缓存值，直到用户点刷新。

### 6.2 增量缓存结构

`AgentService` 持有两个 dict，按 Provider 分开（互不可见）：

```python
self._cache: dict[str, dict[str, tuple[int, int, AgentSession]]] = {
    "claude": {},   # path -> (size, mtime_ns, session)
    "dsh": {},      # path -> (mtime_ns, 0, session)
}
self._stale: dict[str, set[str]] = {"claude": set(), "dsh": set()}
```

每轮扫描时：

1. `os.scandir` 拿到当前文件集合与 `stat()`。
2. 逐条比对 `(size, mtime_ns)`：**都相等 → 直接复用上次的 `AgentSession` 对象，一个字节都不读。**
3. 不等 → `_read_one()`，覆盖缓存项。
4. 本轮没出现的路径 → **仅在整体扫描成功时**才从缓存里删掉（见 §6.3）。

缓存 key 用路径而不是会话 id：路径是枚举的直接产物，`stat()` 也拿到；用 id 反而要多一次映射。路径只进 `metadata["source_path"]`，不上屏。

### 6.3 缓存保留与淘汰规则（审核意见二.6）

这是本设计里最容易写错的一节。核心原则：**「读失败」和「文件没了」必须区分，前者不能删缓存，后者才能删。**

#### 6.3.1 三种扫描结局

| 结局 | 定义 | 缓存动作 | `ScanResult` |
| --- | --- | --- | --- |
| **整体成功** | 目录枚举成功，且每一条会话都读成功（或该条是新出现的且读成功） | 允许淘汰本轮未出现的路径 | `ok=True, error=""` |
| **部分失败** | 目录枚举成功，但有 ≥1 条会话读取失败 | **不淘汰任何缓存项** | `ok=True, error="", failed_paths=[...]` |
| **整体失败** | 目录本身读不了（`PermissionError` / `NotADirectoryError` / `scandir` 抛错） | **完全不碰缓存** | `ok=False, error="友好文案"` |

#### 6.3.2 淘汰条件（必须三个都满足）

```
can_evict = scan_ok and not failed_paths and dir_enumeration_complete
```

- `scan_ok`：不是整体失败。
- `not failed_paths`：这一轮没有任何单条读取失败。**只要有一条失败，整轮都不淘汰**——因为「本轮没出现」和「本轮没读成」在枚举结果上可能看起来一样（例如某个目录 `scandir` 抛错被吞掉）。
- `dir_enumeration_complete`：`os.scandir` 的迭代没有被异常提前中断。

淘汰是按路径做的：`for p in list(cache): if p not in seen_paths: del cache[p]`。

#### 6.3.3 单条文件读取失败的处理（二选一，本设计选「保留 + 标 stale」）

| 方案 | 做法 | 后果 | 采用 |
| --- | --- | --- | --- |
| **保留旧数据 + 标 `stale`** | 该路径沿用上次成功读到的 `AgentSession`，在 `metadata["stale"]=True` | 用户仍能看到这条会话，状态可能过时 | ✅ **采用** |
| 降级为 `unknown` | 用一条空 `AgentSession`，`status=unknown` | 标题、时间、token 全部丢失 | ❌ |

**采用「保留 + 标 stale」的理由**：审核明确要求「不能静默丢失已有会话」。一个正在被写入的文件、一个临时的权限抖动，不该让用户看到会话从列表里消失再出现。`stale` 只是内部标记，**不进 `metadata` 之外的对外字段，也不在 UI 上显示**——因为对用户而言「上次读到的内容」比「一个空的未知行」更有用。

`stale` 的清除：下一次该路径读取成功即删除 `metadata["stale"]` 并覆盖缓存项。

`failed_paths` 记入 `ScanResult`，`AgentService` 只用它做两件事：`crash.warn("agent/claude 读取失败: <basename>")` 与判定本轮能否淘汰缓存。**不把路径写进任何界面文案**（方案 §6.3F）。

#### 6.3.4 空列表 vs 扫描失败的区分（审核意见二.6）

这是「数据看起来一样、含义完全不同」的典型。三条路径必须产出三个不同的结果：

| 情形 | `sessions` | `error` | `ok` | 页面表现 |
| --- | --- | --- | --- | --- |
| 目录存在但一条会话都没有 | `[]` | `""` | `True` | 空态 B「还没有会话记录」 |
| 目录存在、有会话、全部读成功 | `[s1..sn]` | `""` | `True` | 正常列表 |
| 目录读不了 | **上次缓存的会话**（可能为空） | `"读取失败"` | `False` | 顶部错误行 + 已有会话继续显示 |

**绝不用「返回空列表」表示失败。** `sessions=[]` 且 `ok=True` 才是真的空。

#### 6.3.5 DSH 幽灵会话

`on_disk=False` 的会话**永远留在缓存里**，不受淘汰规则影响：

- 它的「文件」是 projcache 的 `<session-id>.json`，只要该 json 还在，缓存项就不该被删。
- 磁盘上 `.zstd` 不存在只影响 `on_disk` 字段，不影响缓存键的存在性。
- 淘汰判断只针对 projcache 路径集合，**不针对 `~/.dsh/sessions/` 的目录集合**。

#### 6.3.6 缓存的生命周期

- 页面销毁不需要清——`AgentService` 与页面同寿，GC 一起回收。方案 §十二.14「监听器要能释放」在这里天然满足：**本设计没有任何监听器**。
- 缓存**没有容量上限**，但键集合的规模由文件系统决定（本机 2 + 77）。这不是「无界缓存」——方案 §十二.11 禁止的是随运行时间无限增长的累积型缓存，这里每轮都是全量比对后覆盖，规模上界等于会话文件数。
- 不持久化。重启 App 后首次进页全量扫一次（~48 ms）。

### 6.4 稳态成本

| 场景 | 动作 | 成本 |
| --- | --- | ---: |
| 冷启动（首次进页） | 全量解析 2 个 Claude jsonl + 77 个 DSH json + 61 个 stat | Claude 15.7 ms（实测）+ DSH 21.85 ms（实测）+ DSH disk 扫描 10.5 ms（实测）≈ **48 ms（三者相加，外推）** |
| 增量（无文件变化） | 2 次 `os.scandir` + 63 次 `stat` | Claude 0.85 ms + DSH 0.69 ms（**均预估**）+ disk **10.5 ms（实测）** ≈ **12 ms（外推）** |
| 增量（DSH 磁盘索引） | `~/.dsh/sessions` 二层 `scandir` | 10.5 ms（实测，61 条） |

DSH 的磁盘索引每轮都要重扫（10.5 ms），因为 `on_disk` 会随用户清理变化。这一项能否优化到「只在 `sessions/` 的 mtime 变化时重扫」，见 §14.2 Q4。

> 逐项标注了实测 / 预估：三个分项里 4 个数字是实测（Phase 0 §4 与本轮补测，方法见 §12.2），Claude 0.85 ms 与 DSH 0.69 ms 是「两次 scandir + 63 次 stat」的预估值；合计行是相加结果，**不是一次跑出来的实测**。会话数外推见 §12.3。

---

## 7. `run_bg` 的并发、生命周期与错误处理

### 7.1 并发模型（统一回调结构）

**主线程与后台的职责边界**（本节的核心约定）：

| 谁 | 允许做 | 明确禁止 |
| --- | --- | --- |
| 主线程 | 读写 `_gen` / `_busy` / `_pending` 等纯内存字段；建 `RoundResult`；调 `run_bg()` 投递任务；调 `on_done` 之后做的那一次渲染 | **任何 `stat` / `scandir` / `open` / `json.load`**，包括看起来无害的 `os.path.isdir`（`probe()`） |
| 后台（`run_bg` 工作线程） | `probe()` 探测、目录枚举、`stat`、读文件、`json.loads`、构造 `AgentSession`、排序可留主线程 | 碰任何 Qt 控件；碰 `self._pending` 等计数（这些只在主线程改） |

这条边界的理由：`os.path.isdir()` 内部是一次 `stat()` 系统调用，机械盘与网络盘上有毫秒级抖动；主线程每个 Provider 调一次，两次抖动叠加就是一次可感知的输入延迟。本设计既然宣称「主线程零 I/O」，就不能在 `refresh()` 里留 `p.probe()` 这个例外 —— 这是本次修订改正的缺陷之一（上一版 §7.1 的 `providers = [p for p in PROVIDERS if ... and p.probe()]` 在主线程跑）。

#### 两阶段：先探测，再扫描

一轮刷新拆成「探测（后台）」→「扇出扫描（主线程只做投递）」两个阶段：

```python
# floatisle/services/agent/service.py
@dataclass
class RoundResult:
    """一轮扫描的完整结果。AgentPage 只消费这一个对象。"""
    gen: int                                    # 代次，页面可用于丢弃过期结果
    expected: int                               # 本轮应回的 Provider 数；0 = 一个都没探测到
    results: list[ScanResult] = field(default_factory=list)
    finished: bool = False

    # 便捷访问器，页面用它们，不直接遍历 results
    def sessions(self) -> list[AgentSession]: ...
    def errors(self) -> dict[str, str]:         # provider_id -> 友好文案
        ...
```

```python
def refresh(self, on_done) -> bool:
    """on_done(result: RoundResult) 在主线程被调用恰好一次。
    返回 False = 本轮被拒绝（已关闭 / 上一轮还没回来）。"""
    if self._closed:
        return False
    if self._busy:                      # 一轮在飞（含正在探测的那一段）
        return False

    self._gen += 1
    gen = self._gen
    self._busy = True
    self._round = None                  # 探测结果回来前还没有轮次对象
    self._pending = 0

    # 主线程只做上面三次赋值；probe() 与枚举一律进后台
    run_bg(self._discover,
           on_done=lambda ids, g=gen: self._on_discovered(ids, g, on_done),
           on_error=lambda e, g=gen: self._fail_discover(e, g, on_done))
    return True


def _discover(self) -> list[BaseProvider]:
    """后台线程。唯一允许调 probe() 的地方。

    单个 Provider 的 probe() 抛异常时按「未安装」处理而不是让整轮失败：
    一个 Provider 的目录权限问题不该拖死另一个。
    """
    found: list[BaseProvider] = []
    for p in PROVIDERS:
        if p.id not in self._enabled:
            continue
        try:
            if p.probe():
                found.append(p)
        except Exception as exc:  # noqa: BLE001
            crash.warn("agent/%s probe 失败: %r" % (p.id, exc))
    return found
```

```python
def _fail_discover(self, exc: Exception, gen: int, on_done) -> None:
    """主线程。_discover 整体崩掉时的兜底（上面的逐 Provider try 已挡住绝大多数情况）。

    不发错误 ScanResult（没有 Provider 归属可言），发一个空且已完成的轮次，
    由页面按「一个 Provider 都不可用」进空态 + 错误行（§9.5）。同样不碰 _pending。
    """
    if self._closed or gen != self._gen:
        return
    crash.warn("agent 探测阶段失败: %r" % exc)
    self._busy = False
    self._round = RoundResult(gen=gen, expected=0, finished=True)
    on_done(self._round)
```

探测回来之后，主线程决定「直接发布」还是「扇出」：

```python
def _on_discovered(self, providers: list[BaseProvider], gen: int, on_done) -> None:
    """主线程（run_bg 的 on_done 已回主线程）。"""
    if self._closed or gen != self._gen:
        return                          # 已关闭 / 本轮过期 → 静默丢弃，不发 on_done
    if not providers:
        # 一个 Provider 都没探测到：直接发布空轮次。
        # 不走 _finish()，因为 _pending 此刻是 0，减一就成了 -1；也不伪造 provider_id="" 的 ScanResult。
        self._busy = False
        self._round = RoundResult(gen=gen, expected=0, finished=True)
        on_done(self._round)            # 恰好一次
        return

    self._round = RoundResult(gen=gen, expected=len(providers))
    self._pending = len(providers)
    for p in providers:
        run_bg(self._scan_one, p,
               on_done=lambda r, g=gen: self._finish(r, g, on_done),
               on_error=lambda e, p=p, g=gen: self._finish(
                   ScanResult(provider_id=p.id, error=_friendly(e), ok=False), g, on_done))
```

```python
def _finish(self, result: ScanResult, gen: int, on_done) -> None:
    """主线程执行。run_bg 已保证回调在主线程。"""
    if self._closed or gen != self._gen:
        return                            # 页面已销毁 / 本轮已过期 → 丢弃
    if self._pending <= 0:
        return                            # 防御：不该发生，但绝不让计数减到负数
    self._pending -= 1
    self._round.results.append(result)
    if self._pending > 0:
        return                            # 还没齐，等下一次
    self._round.finished = True
    self._busy = False
    on_done(self._round)                  # 恰好一次
```

**空 Provider 列表的处理（审核意见）**：走 `_on_discovered` 里的独立分支，`expected=0` 且 `results=[]` 直接发布。

| 反例（已废弃） | 为什么错 |
| --- | --- |
| `self._finish(ScanResult(provider_id="", ...), gen, on_done)` | `_pending` 是 0，`-= 1` 变成 **-1**；下一轮 `refresh()` 的 `if self._pending:` 判非零，**永久拒绝刷新** |
| 伪造 `provider_id=""` 的 `ScanResult` | 下游 `errors()` 会产出一个空 key 的错误项，§7.3 的错误行显示成「：读取失败」 |
| 特判 `if not providers: on_done(RoundResult(...))` 但不清 `_busy` | 服务卡在「一轮在飞」，再也刷不了 |

`_fail_discover`（探测阶段整体崩掉）走同一套约束：**不清 `_pending`、不伪造 `ScanResult`、只清 `_busy`**。它与「空 Provider 列表」的区别只在 `crash.warn` 一行日志 —— 对外都是一个 `expected=0` 的已完成空轮次，页面无法也不需要区分这两种情况。

**统一结构（审核意见二.5）**：`_finish()` 只有一种入参形状 —— `ScanResult`（§5.1），成功与失败都构造它。旧版「成功传 tuple、失败传 `([], str(e))` 再加位置参数 `p`」的双轨写法已废弃，因为它让失败路径的 Provider 归属靠 lambda 默认参数硬绑，容易错位。

关键点：

| 点 | 做法 |
| --- | --- |
| 成功路径 | `_scan_one()` 返回 `ScanResult`，`provider_id` 由 Provider 自己填 |
| 失败路径 | `on_error` 里**显式**用 `p.id` 构造带 Provider 身份的 `ScanResult` |
| 未安装 | `scan()` 内部 `probe()` 为假时返回 `installed=False` 的空结果（§5.1），`ok` 仍为 `True` |
| Provider 身份丢失的可能 | 结构上不存在：`ScanResult.provider_id` 是必填 |
| 并发完成 | `_pending -= 1`，**减到 0 才发布**；每轮只发布一次 |
| 单 Provider 失败 | 只影响自己那条 `ScanResult`，另一条的 `sessions` 照常合并 |
| 空 Provider 列表 | `_on_discovered` 里直接发布 `expected=0` 的空轮次，**不经 `_finish`、不碰 `_pending`** |
| 两个状态位 | `_busy` 管「一整轮在飞」（含探测段），`_pending` 管「本轮还剩几个 Provider 没回」 |

### 7.2 生命周期保护（审核意见二.2）

四个必须防住的问题，逐个给机制：

| # | 问题 | 机制 |
| --- | --- | --- |
| 1 | 页面销毁后回调更新已删除的 Qt 控件 | `AgentService.close()`（页面 `deleteLater` 前调）+ `self._closed` 标志，`_finish` 首行丢弃 |
| 2 | 应用关闭时出现无效回调 | `close()` 由页面的 `destroyed` 信号与 `app.aboutToQuit` 双保险触发；`_finish` 已做空判 |
| 3 | 旧任务结果覆盖更新的任务结果 | `self._gen` 代次：每轮 `refresh()` 自增，`_finish` 比对 `gen != self._gen` 即丢弃 |
| 4 | 重入导致并发两轮各发一次 `on_done` | `self._pending` 计数在 `refresh()` 入口拒绝；`_pending` 归零前不接受新一轮 |

**为什么用代次而不是取消任务**：`ThreadPoolExecutor` 的任务无法真正取消（`Future.cancel()` 对已在跑的无效）。代次是零成本的「逻辑取消」——旧任务照跑完，结果直接丢，不需要 `QThread`、不需要 interruption flag、不需要锁。

**`run_bg` 回调在主线程的前提**：`core/bg.py:init()` 里 `bg.ui()` 用的是 `QMetaObject.invokeMethod(..., Qt.QueuedConnection)`（Phase 0 §1.3 实测）。`run_bg(work, *args, on_done=..., on_error=...)` 内部把 `on_done` 与 `on_error` 都经 `ui()` 投递，所以**回调一定在主线程**。这条前提写进 `service.py` 的模块 docstring，评审时核对 `core/bg.py` 没改过投递方式。

`on_done` 之外还有一层保护：**`AgentPage` 自己也持一个 `self._alive` 标志**，在 `close()` 里置 False，`_render()` 首行检查。双保险的原因是 `Service.close()` 与 `Page.close()` 之间存在窗口期（`deleteLater` 是延迟的）。

#### `close()` 必须幂等（审核意见）

`close()` 会被调用**不止一次**：`destroyed` 信号一次、`shutdown()` 里一次，测试里还会手动调。因此它不能依赖「只会被调一次」这个假设。

```python
# floatisle/services/agent/service.py
def close(self) -> None:
    """幂等。重复调用安全，第二次起是空操作。"""
    if self._closed:
        return
    self._closed = True
    self._busy = False
    self._pending = 0
    self._round = None
    self._cache.clear()
    self._stale.clear()
    # 注意：不 cancel、不 join。run_bg 的任务照跑完，结果在 _finish 首行被丢弃。
```

```python
# floatisle/ui/pages/agent.py
def close(self) -> bool:
    """幂等。与 QWidget.close() 同签名（返回 bool），重复调用安全。"""
    if not self._alive:
        return True
    self._alive = False
    self.service.close()
    return True
```

**幂等的四条判据**（对应审核意见 R4）：

| 判据 | 保证方式 |
| --- | --- |
| 重复调用安全 | 两个 `close()` 都以「标志已置 → 直接 return」开头；不重复 `clear()`、不重复改计数 |
| 关闭后不再接受刷新 | `AgentService.refresh()` 首行 `if self._closed: return False`，不再起任何 `run_bg` |
| 迟到回调不改缓存也不改 UI | `_finish` / `_on_discovered` 首行 `if self._closed or gen != self._gen: return`，在 **碰缓存之前** 返回；页面侧 `_render` 首行 `if not self._alive: return` |
| 关闭后 `_round` 为 `None` | `_finish` 已先判 `_closed`，不会走到 `self._round.results.append`，所以不会有 `AttributeError` |

`_closed` 检查**必须在 `_pending` 检查之前**：反过来的话，关闭后若 `_pending` 是 0，`refresh()` 会走进 `_discover` 分支又起一个后台任务。

#### 与 Qt 原生 `close()` 的关系（会不会冲突）

`Page` 基类（`floatisle/ui/pages/base.py`）**没有定义 `close()`**，全仓 9 个页面也**没有一处覆盖 `close`**（实测 grep `def close` 在 `floatisle/ui/pages/` 零命中）。`QWidget.close()` 是 Qt 自带的槽，语义是「请求关闭」，对**没有 `WA_QuitOnClose` 且非顶层窗口的子控件**，它只发一个 `QCloseEvent` 然后返回 `True`，控件并不会被销毁。

所以这里覆盖 `AgentPage.close()` 的实际影响是：

| 问题 | 结论 |
| --- | --- |
| 会不会破坏「页面切 tab 不销毁」的现有行为 | **不会**。切页走 `Island.show_page()` → `setCurrentIndex()`，从不调 `close()` |
| 会不会破坏岛自身的关闭流程 | **不会**。岛走自己的 `Island.closeEvent()`（`ui/island.py:1445`，注销热键 / 停 backdrop / 存配置），与页面 `close()` 无关 |
| 会不会让 `deleteLater()` 提前触发 | **不会**。`deleteLater` 是独立的延迟销毁机制，不等同于 `close()` |
| `destroyed` 信号里调 `self.close()` 安全吗 | **安全**。`destroyed` 在 C++ 对象析构时发；此时 Python 侧 `self._alive` 是纯 Python 属性，读写不碰 Qt 对象，`self.service.close()` 也只在 Python 对象上置标志 |
| `QWidget.close()` 原来的返回值约定要不要保留 | **要**。因此签名写成 `def close(self) -> bool:` 并 `return True`，与基类一致，避免 `island` 将来若真调 `close()` 时拿到 `None` 出意外 |

补一条兜底：`AgentPage.__init__` 里 `self.destroyed.connect(self._on_destroyed)`，`_on_destroyed(self, *_obj)` 只做 `self._alive = False; self.service.close()`，**不读 `self.service` 之外的任何 Qt 属性**（`destroyed` 回调里 Qt 对象已不可靠）。

**不重写 `closeEvent`**：页面是子控件，不是顶层窗口，`closeEvent` 对它不触发；重写它只会让人误以为有额外的销毁路径。

**close() 的触发点**（三处）：

| 触发点 | 位置 | 覆盖场景 |
| --- | --- | --- |
| `destroyed` 信号 | `AgentPage.__init__` 里 `self.destroyed.connect(self._on_destroyed)` | 常规销毁（`deleteLater` 后） |
| `app.aboutToQuit` | `app.py` 的 `shutdown()` 里调 `P["agent"].close()` | 应用退出 |
| 测试手动调 | `tests/test_agent_page.py` | 验证幂等与迟到回调 |

因为 Agent 页**永不销毁直到退出**（导航切页只是 `setCurrentIndex`，页面对象一直在），实际触发几乎只有第 2 条。前两条都必须写，否则将来改动页面生命周期就会漏。

**不加的东西**（审核明确要求）：不加线程池、不加 `QThread`、不加 `QTimer`、不加常驻后台任务、不加 `asyncio`、不加锁。生命周期保护只用三个标志（`_closed` / `_busy` / `_alive`）加一个整数（`_pending`）。

### 7.3 错误隔离（方案 §7.6）

三层隔离，逐层降级：

| 层 | 失败 | 表现 |
| --- | --- | --- |
| 单条会话 | `_read_one` 抛异常 | 记入 `failed_paths`，**保留上次缓存并标 `stale`**（§6.3.3），其余照常 |
| 整个 Provider | `ScanResult.ok == False` | 该 Provider **沿用上次缓存**；页面顶部状态行显示「Claude 读取失败」，另一个 Provider 照常显示 |
| 全部 Provider | 两条都是 `ok == False` | 页面上显示空态 + 错误行 + 可重试（刷新按钮） |

**`installed=False` 不走这条链。** 目录不存在是「没装」，不是「读取失败」（§5.1）：它返回 `ScanResult(ok=True, installed=False, sessions=[])`，因此既不进 `failed_paths`、也不消耗错误行，只在 §9.5 空态 A 里体现。把两件事混成一个 `ok` 布尔，会让没装 Claude Code 的用户每次进页都看到一条红色的「读取失败」。

错误文案规则（方案 §6.3F：**不展示敏感路径与堆栈**）：

```python
def _friendly(exc: Exception) -> str:
    if isinstance(exc, PermissionError):
        return "没有读取权限"
    if isinstance(exc, FileNotFoundError):
        return "目录不存在"
    if isinstance(exc, OSError):
        return "文件读取失败"
    return "读取失败"
```

原始异常 **只** 进 `crash.warn("agent/<provider> 扫描失败: %r" % exc)`，不上屏。`failed_paths` 只记 basename，不记完整路径。

### 7.4 生命周期小结

- `AgentService` 是页面的属性（`self.service = AgentService(ctx)`），不挂在 `ctx` 上。
- 页面销毁 → `close()` → Service 的 `_closed=True` → `_cache` / `_stale` / `_round` 立即 `clear()` 与置 `None` 释放。
- **没有 `start()` / `stop()`**：没有线程、没有定时器，无事可停。这比方案 §十二.13「异步任务要有明确生命周期」更简单——任务的生命周期就是「`run_bg` 返回或被代次丢弃」。
- 退出时的完整顺序：`app.aboutToQuit` → `shutdown()` → `P["agent"].close()` → `_alive=False` + `_closed=True`。此后任何迟到的 `_finish` / `_on_discovered` 都在首行返回（且在碰缓存之前），不会碰已销毁控件。
- `close()` 幂等：`destroyed` 与 `shutdown()` 各调一次也不会出问题；标志先判后置，第二次是空操作。
- **不 cancel 不 join**：`run_bg` 的任务在 `ThreadPoolExecutor` 里无法真取消（`Future.cancel()` 对已在跑的无效），强行 join 会让 `shutdown()` 卡住，违反 AGENTS.md「`stop()` 必须让 `shutdown()` 一秒内返回」。所以选择「让它跑完再丢」，代价只是退出瞬间多一次无用的读盘。

---

## 8. 配置

### 8.1 结论：新增一个 `agent` 顶层键，**不升 `CONFIG_VERSION`**

| 问题 | 结论 |
| --- | --- |
| 需要新增配置吗 | **需要**，3 项 |
| 需要版本迁移吗 | **不需要**（下面给依据） |
| 需要改 `config.example.json` 吗 | **需要** |
| 需要改 `README.md` 配置段吗 | **需要** |

**不需要迁移的依据**：`Config.load()` 走 `_merge(DEFAULTS, user)` 深合并，用户 `config.json` 里缺的键由默认值补齐（Phase 0 §1.4 实测）。`_migrate()` 只在**改已有键的默认值**时才需要（`CONFIG_VERSION` 那 3 条历史迁移全是这个用途）。本次是**纯新增**，没有旧值需要覆盖，所以不动 `CONFIG_VERSION`。

### 8.2 新增结构

```python
# floatisle/core/config.py 的 DEFAULTS，放在 "snip" 之后、"launcher" 之前
"agent": {
    "enabled": ["claude", "dsh"],   # 只扫这里列出的 Provider
    "refresh_s": 60,                # 进页自动刷新的节流阈值；0 = 关闭自动刷新（只允许手动）
    "max_sessions": 60,             # 列表最多渲染多少条
},
```

| 键 | 类型 | 作用 | 为什么值得让用户改 |
| --- | --- | --- | --- |
| `enabled` | list[str] | 决定 `probe()` 之后扫哪几个。留空 = 页面直接进空态，**不调任何 `probe()`**（连目录探测都省） | 只装了一个工具的用户可以关掉另一个，省一次目录遍历 |
| `refresh_s` | int | `on_show` 的自动刷新节流阈值。**`0` = 关闭自动刷新，只允许点刷新按钮**；`< 0` / 非数字 / 缺失 → 按 60 处理 | 大目录用户可能想调大；完全不想要自动刷新的人可以设 0 |
| `max_sessions` | int | 渲染上限，超出只显示前 N 条（已按 §5.4 排好序） | 与现有 `HistoryList` 的 `rows[:30]` 同类需求，给个可调值 |

**`refresh_s` 的三值语义表**（与 §6.1 必须逐字一致）：

| 值 | 含义 | 进页是否自动刷 |
| --- | --- | --- |
| `0` | **关闭自动刷新，只允许手动刷新** | 否，永远不自动刷 |
| `> 0`（默认 60） | 节流阈值（秒） | 距上次超过该秒数才刷 |
| `< 0` / 非 int / 缺失 | 视为无效，回退 `60` | 同 `> 0` |

**为什么 `0` 是「关闭」而不是「每次都刷」**：`refresh_s` 的字面含义是「两次自动刷新的最小间隔」。间隔为 0 在数学上是「无间隔」，但用户把它设成 0 的**动机**是「别自己刷，我要手动控制」——没有任何人会为了「无限频繁刷新」去改这个配置。所以语义按动机定：`0` = 关闭。这条与「`refresh_s ≤ 0` 就每次都刷」的朴素读法相反，是本节唯一需要记住的反直觉点。

同步三处（AGENTS.md 硬要求）：`core/config.py` 的 `DEFAULTS`、`config.example.json`、`README.md` 的「配置」段。

### 8.3 明确不新增的配置

| 不新增 | 理由 |
| --- | --- |
| 自定义 Provider 路径 | 方案 §十二.7「Provider 只读白名单」。允许用户配路径等于把白名单变成用户输入，安全边界失效 |
| 状态颜色 / 主题 | 方案 §九：只用现有五套，禁止新增配色 |
| 轮询间隔（后台） | 没有后台轮询（§6.1） |
| 会话分组 / 标签 / 收藏 | 方案 §6.1「页面不应成为复杂的数据分析仪表盘」 |
| 详情面板开关 | 本期不做详情（方案 §6.5 允许） |

---

## 9. 页面布局、高度与主题适配

### 9.1 布局

```
┌──────────────────────────────────────────────────────────────┐  高度 34
│ Agent   [全部][运行中][空闲][已完成][异常]      ⟳            │  ← 工具行
├──────────────────────────────────────────────────────────────┤
│ ● claude  DeepSeek 修复与仓库整理          2 小时前   120.5K │  30
│ ● dsh     宗族新旧                         3 分钟前   350.0M │  30
│ ● claude  桌面 新建 文本文档.txt 中的任务   10-30     78.7K │  30
│ ...                                                          │
└──────────────────────────────────────────────────────────────┘
```

- 工具行：`hbox(title, segmented, None, refresh_btn)`。
  - `title = Label("Agent", 15, W.DemiBold)`
  - `segmented = Segmented(["全部", "运行中", "空闲", "已完成", "异常"])` —— Phase 0 §8.2 实测 `minimumWidth = 264 px`，页面内容宽 616 px，放得下。
  - `refresh_btn = IconButton(G.REFRESH, 28, 12, "刷新会话")`
  - **状态行不常驻**：只在出错时用 `Label("", 11, level=3)` 显示一行错误文案，成功时隐藏。省一行高度。
- 列表：`ScrollArea` + 自定义 `AgentList(QtWidgets.QWidget, Themed)`，`ROW_H = 30.0`。

单行布局（`paintEvent`，不改用 QWidget 子控件，理由同 `HistoryList`）：

| x 起点 | 宽 | 内容 |
| ---: | ---: | --- |
| 10 | 4（圆点）+ 8 | 状态点，4 px 圆 |
| 24 | 52 | Provider 徽标（文本胶囊，`theme.track()` 底） |
| 84 | 剩余 − 200 | 标题，`theme.text()`，`ElideRight` |
| 右侧 | 92 | 相对时间，`theme.text3()`，右对齐 |
| 右侧 | 88 | token，`theme.text2()`，右对齐，`num=True` |

### 9.2 高度

`height = 570`。

依据（Phase 0 §8 实测，`Island.expanded_size()` = `66 + 页面高度`）：

| 场景 | 可用逻辑高度 | `570 + 66` | 结论 |
| --- | ---: | ---: | --- |
| 本机 1707×1019 @100% | 1019 | 636 | ✅ 余 383 |
| 1080p @125% | 815（1019/1.25） | 636 | ✅ 余 179 |
| 1080p @150% | 679（1019/1.5） | 636 | ✅ 余 43 |
| 768p @100% | 728 | 636 | ✅ 余 92 |

570 是「1080p@150% 仍然放得下」的最大整十值（`679 - 66 = 613`，取 570 留 43 px 余量给未来加一行）。对比现有页面：`clip 400` / `trans 330` / `cfg 360` / `stock 330`，570 是当前最高页面，但仍然安全。

570 可用行数：`570 - 34（工具行）= 536` → **17 行 × 30 px = 510**，余 26 px 给滚动条与边距。

### 9.3 主题适配（修正意见 9 / 方案 §九）

**零新增色值。** 所有取色走现有 API：

| 元素 | 取值 | 说明 |
| --- | --- | --- |
| 行 hover 底 | `theme.hover()` | 与 `StockList` / `HistoryList` 同款 |
| 行选中底 | `theme.active_pill()` | 只在点击后 200 ms 内短暂高亮 |
| 标题 | `theme.text()` | — |
| Provider 徽标文字 | `theme.text3()` | — |
| Provider 徽标底 | `theme.track()` | — |
| 时间 / 空态文案 | `theme.text3()` | — |
| token | `theme.text2()` | — |
| 状态点 `active` | `theme.accent()` | 主题主色；四套色板各有自己的 accent，天然适配 |
| 状态点 `idle` | `theme.text3()` | — |
| 状态点 `completed` | `theme.text2()` | — |
| 状态点 `error` | `theme.up()` | 仓库现有「红」语义（`up` 是涨红，见 Phase 0 §3.2） |
| 状态点 `unknown` | `theme.text3(0.5)` | — |
| 滚动条 | `ScrollArea` 自带 | — |

**为什么不给 Provider 徽标上颜色**：方案 §9.2 禁止「将绿色、红色、蓝色等固定写死在页面中」。仓库现有的 `KIND_COLORS`（`theme.py:324`）是集中表，但它服务于消息来源（QQ/微信/邮件/飞书），语义已占满。再塞两个 Agent Provider 进去会把「消息来源」表变成「杂物表」。本期用**纯文本徽标**（`theme.track()` 底 + `theme.text3()` 字）完全避免这个问题。若 Phase 4 视觉评审要求区分，则新增一个 `PROVIDER_COLORS` 到 `theme.py`，与 `KIND_COLORS` 并列——见 §14.2 Q2。

**主题切换即时生效**：`AgentList` 继承 `Themed`（`ui/widgets.py:25`），`_hook_theme()` 会自动连 `theme.changed` 并 `update()`。页面本身不需要额外写 `_style()`。

**对现有硬编码色的态度**：仓库 `floatisle/ui/` 下（除 `theme.py`）现有 **12 个字面色值分布在 7 个代码位置**（`nav.py:234`、`home.py:1548`、`home.py:1762`、`info.py:315`、`info.py:369`、`info.py:370`、`system.py:17`、`system.py:356`、`system.py:357`、`system.py:358`、`system.py:363`、`system.py:364`；其中 `system.py:356-364` 五处属未挂载的死页面 `PerfPage`）。这些是历史债，本期**一处都不动**（改了会超出任务范围、且 `PerfPage` 是死代码不值得动）。本期只保证 Agent 页**不新增第 8 个位置**——Agent 页的全部取色来自上表 13 行，零字面量。

**QSS 坑**（Phase 0 §5.2，从 `UsagePage._style()` 继承的教训）：如果确实要给某个子控件设样式表，**必须带选择器**（`QLabel{...}` 而不是裸 `background:...`），否则会连 `QToolTip` 调色板一起改，弹出来的 tooltip 全透明。本期尽量不用 QSS，全部自绘。

### 9.4 导航栏

`用量` 替换为 `Agent`，**页数不变，仍是 9 项**。

实测（`NavBar.set_items()` + `_rects()`，离屏构造后读 `bar.w[i].x` 与 `bar._rects()`，`ui_font(12.5, W.DemiBold)` 度量）：

| 指标 | 用量（改前） | Agent（改后） | 差 |
| --- | ---: | ---: | ---: |
| 当前项 `full_w` | 104.0 | **140.0** | +36.0 |
| 标签文字宽 | 24 px（2 汉字） | 60 px（5 拉丁字符） | +36 |
| 整排实占（只有当前项展开） | 504.0 | **540.0** | +36.0 |
| 全展开极端上界（永远不会发生） | 1 076.0 | 1 112.0 | +36.0 |

判定：

- **可用宽度 616 px**（`EXP_W 640 - 2 × PAD 12`）。整排实占 540 < 616，**余 76 px，不溢出**。
- `NavBar` 同一时刻只有当前项展开（`set_current()` 把其余项 `Spring.to(ICON_W)`），所以「全展开上界 1 112」只是算术上界，不构成风险。
- Phase 0 R6 原判「加第 10 页会溢出」——本方案页数不变，**该风险不成立**。若将来真要加第 10 页，按当前度量每加一项约 +50~90 px，会突破 616。

图标用 `G.CPU`（`U+E950`）。本轮补测：在真实 Windows 图形平台下渲染 13 个候选码位，**13 个哈希全不同**，说明字形齐全、没有退化成豆腐块。（离屏 `offscreen` 平台下 13 个哈希全相同，是那套平台缺字体目录导致的，不能用来判断字形——这条也写进 §12.2 的测量方法。）

`G.CPU` 当前未被任何页面使用（`PULSE` 被用量页占用、`SPEED`/`BOLT` 空置）。语义上「智能体」用 CPU 芯片比用脉冲更贴。

### 9.5 空态与错态（方案 §6.3E / §6.3F）

| 情形 | 判据 | 文案 |
| --- | --- | --- |
| 无任何 Provider 可用 | 所有 Provider 返回 `installed=False`（`probe()` 为假） | 「没有检测到 Claude Code 或 DeepSeek Harness」 + 小字说明会去哪里找 |
| Provider 可用但无会话 | 至少一个 `installed=True`，且本轮所有会话数为 0 | 「还没有会话记录」 |
| 数据不可读 | 所有可用的 Provider 都返回 `ok=False` | 「读取失败」+ 刷新按钮 |
| 全部未启用 | `cfg.get("agent.enabled")` 为空 —— 此时**连 `probe()` 都不调**，直接进本态 | 「没有启用任何 Provider，请到设置页开启」 |
| 当前筛选无结果 | 筛选后列表为空但总数 > 0 | 「没有符合条件的会话」 |

五种空态互斥且有明确优先级（从上到下第一个命中者胜）。

**`installed` 与 `ok` 必须分开判**（§5.1）：用户没装 Claude Code 时该进第 1 行，不是第 3 行。上一版只靠 `ok` 一个布尔兼表两种含义，会把「没装」误报成「读取失败」，让用户以为出了问题。

---

## 10. 修改文件清单

### 10.1 新建（5 个生产文件，1 个空包）

| 文件 | 预估行数 | 内容 |
| --- | ---: | --- |
| `floatisle/services/agent/__init__.py` | 0 | 空文件（与 `ui/pages/__init__.py` 同规格，不加 coding 行，不加 `__future__`） |
| `floatisle/services/agent/model.py` | ~150 | `AgentUsage` / `AgentSession` / 5 状态常量 / `STATUS_LABELS` / `provider_label()` / `fmt_tokens()` / `total_of()` |
| `floatisle/services/agent/providers.py` | ~390 | 白名单常量 / `ScanResult`（含 `installed`）/ `BaseProvider` / `ClaudeProvider` / `DshProvider` / `_tri()` / `PROVIDERS` 元组 |
| `floatisle/services/agent/service.py` | ~230 | `AgentService`：`refresh()` / `_discover()`（后台 `probe`）/ `_on_discovered()`（空 Provider 直发）/ `_scan_one()` / `_finish()` / `RoundResult` / `_sort()` / 缓存淘汰 / 幂等 `close()` / `_friendly()` |
| `floatisle/ui/pages/agent.py` | ~290 | `AgentPage` / `AgentList` / 筛选 / 空态 / 错态 / `_refresh_gap()` 三值语义 / `close()` 幂等 / `_on_destroyed()` |

合计约 1 060 行。作为参照：`ui/pages/usage.py` 是 105 行，`services/usage.py` 是 202 行。

比 v2 多约 60 行，来源：**两阶段刷新**（`_discover` + `_on_discovered` 两个方法 + 空列表分支）与 **`close()` 幂等化**（两处 `if 标志: return` + 三标志清理）。这是审核意见 R1 / R2 / R4 的直接成本。

### 10.2 修改（9 处改动，涉及 6 个文件）

| 文件 | 行 | 改动 | 漏改的后果 |
| --- | ---: | --- | --- |
| `floatisle/app.py` | 235 | `from .ui.pages.usage import UsagePage` → `from .ui.pages.agent import AgentPage` | `ImportError`，启动即崩 |
| `floatisle/app.py` | 276 | `UsagePage(ctx)` → `AgentPage(ctx)` | 导航里没有 Agent 页，旧页面还在 |
| `floatisle/app.py` | `shutdown()`（`app.py:752-779`） | 在 `lock.unlock()` 之前加 `P["agent"].close()`（幂等，不担心与 `destroyed` 重复触发） | 退出时若还有 in-flight 扫描，回调可能碰到半销毁的控件 |
| `floatisle/ui/pages/home.py` | 326 | `"usage": ("用量", G.PULSE)` → `"agent": ("Agent", G.CPU)` | 启动器格子显示原始字符串 `usage`，glyph 为空 |
| `floatisle/ui/pages/home.py` | 331 | `"usage": "usage"` → `"agent": "agent"` | **点启动器无反应，静默无日志**（`home.py:1050` 的 `key in PAGE_ACTIONS` 落空） |
| `floatisle/core/config.py` | `DEFAULTS` | 加 `agent` 键（§8.2） | `cfg.get("agent.refresh_s")` 返回 `None`（`Config.get` 对缺失路径返回 `None`，不抛异常）。`_merge` 只在 `DEFAULTS` 有该键时才补默认，所以漏改会让页面首次进页就异常。读取必须按 §6.1 的 `_refresh_gap()` 处理 `None` / `0` / 负数 / 非数字四种情况 |
| `config.example.json` | 尾 | 加 `agent` 段 | 文档与代码脱节 |
| `README.md` | 51 / 58 / 172 / 303 + §配置 113 行起 | 51 行「用量」页描述换成 Agent 页描述；58 行启动器动作列表里「用量」换成「Agent」；172 行「Codex 额度」那一行随能力一起删除；303 行 `services/` 清单加 `agent`；配置段加 `agent` 三条（`refresh_s` 那条要写明 **0 = 关闭自动刷新，只允许手动**） | 文档骗人 |
| `docs/PROJECT.md` | 页面表 + 代码地图 | `usage` 行换成 `agent`；`services/agent/` 与 `ui/pages/agent.py` 登记；删掉 `ui/pages/usage.py` 那行 | 同上 |

**导航仍是 9 项**，`pages` 列表长度不变（`usage` 换成 `agent`，不是追加）。

### 10.3 删除（1 个文件）

`floatisle/ui/pages/usage.py`（105 行）——整文件删除。

### 10.4 明确不碰

| 文件 | 理由 |
| --- | --- |
| `floatisle/services/usage.py` | 被 `services/translate.py:30`、`live/translate.py:13` 引用（`record_usage` / `balance_text`）。页面删了，翻译的 token 记账与余额查询照旧工作。**页面删除 ≠ 服务删除** |
| `data/usage.sqlite3` | 不迁移、不清空、不改表结构。用户历史数据完整保留 |
| `tests/test_usage.py`（6 个用例） | 测的是 `services/usage.py`，与服务模块一起保留，不删不改 |
| `ui/pages/usage.py` 的 `_style()` 教训 | 只在 §9.3 记录，不搬运代码 |
| `docs/截图/usage.png` | 保留（README 不再引用即可；删图片是不可逆操作，留给发版时统一处理） |

**为什么 `services/usage.py` 要保留**：`token_totals()` / `latest_session_tokens()` / `codex_limits()` / `format_limits()` 在页面删除后**没有生产调用方**了，但删掉它们是 200 行不可逆改动，且 `record_usage` / `balance_text` 两个函数仍在热路径上。留着不碍事，删了要重写测试。这与方案 §十二.7「不删现有功能」一致。

**原用量页的 5 样能力不再在 Agent 页提供**（审核意见一.8 明确不要求迁移）：

| 原能力 | 原位置 | 现在在哪 |
| --- | --- | --- |
| 翻译累计 token | `UsagePage`「翻译」卡 `tokens` | 不再显示（数据仍在 `usage.sqlite3`，`token_totals()` 可读） |
| DeepSeek / 有道余额 | 「翻译」卡 `balance` | 不再显示（`balance_text()` 保留可用） |
| Codex 最近会话 token | 「Codex」卡 `session` | 不再显示（`latest_session_tokens()` 保留可用） |
| Codex 额度 | 「Codex」卡 `limits` | 不再显示（`codex_limits()` 保留可用） |
| 用量页截图 | `docs/截图/usage.png` | 保留文件，README 不再引用 |

这些都是「不再有 UI 入口」，不是「功能被删除」——底层函数仍在，任何未来的页面或脚本都能直接调。

---

## 11. 单元测试设计

### 11.1 总体原则

- 全部用 `unittest`，与仓库现有 13 个测试文件同规格。
- **造假的 `~/.claude` / `~/.dsh`**：Provider 构造函数接受 `root: Path | None = None`，测试传 `tempfile.TemporaryDirectory()` 下的假目录。**绝不读真实用户目录**。
- Qt 用例：`os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")` + `setUpClass` 建 `QApplication`（照 `tests/test_desktop.py`）。
- 涉及配置：`patch.dict(cfg.data, agent={...})` + `patch.object(cfg, "save")`（AGENTS.md 标配）。
- **不给生产代码加测试钩子**：假 Provider 写在测试文件里，继承 `BaseProvider`。

### 11.2 四个测试文件

| 文件 | 用例数 | 覆盖 |
| --- | ---: | --- |
| `tests/test_agent_model.py` | 18 | `fmt_tokens` 零/未知分离、`total_of` 完整性、状态常量与标签、默认值 |
| `tests/test_agent_providers.py` | 55 | 见下表（含 DSH 三态真值表 9 行、类型异常 6 例、`_tri()` 6 例、Claude usage 主源/兜底 14 例、Claude 其他与通用 20 例） |
| `tests/test_agent_service.py` | 26 | 见下表（统一回调结构、空 Provider 分支、`probe()` 在后台、`_fail_discover`、`close()` 幂等、代次、缓存保留/淘汰、错误隔离） |
| `tests/test_agent_page.py` | 27 | 见下表（布局、筛选、`refresh_s` 三值语义、生命周期幂等、空态） |

**用例数是数出来的，不是估的**：上表四个数字等于下文四张表里逐行展开后的条数（多合一的写明「N 个用例」）。合计 **126** 例。

#### `test_agent_model.py`（审核意见二.3 重点）

| 用例 | 断言 |
| --- | --- |
| `fmt_tokens(None) == "—"` | 未知显示破折号 |
| `fmt_tokens(0) == "0"` | **零显示 0，不是破折号** |
| `fmt_tokens(1) == "1"` | 极小值 |
| `fmt_tokens(9999) == "9999"` | 万以下不走 K |
| `fmt_tokens(10_000) == "10.0K"` | 边界 |
| `fmt_tokens(1_000_000) == "1.0M"` | 边界 |
| `fmt_tokens(349_981_659) == "350.0M"` | 实测最大值 |
| `total_of(1,2,3,4) == 10` | 四项齐全 |
| `total_of(0,0,0,0) == 0` | **全零是合法值** |
| `total_of(1,2,None,4) is None` | 任一项缺 → None |
| `total_of(None,None,None,None) is None` | 全缺 |
| `STATUSES` 与 `STATUS_LABELS` 键集合相等 | 5 项 |
| `provider_label("claude")` / `("dsh")` | 已知 |
| `provider_label("unknown-x")` | 回落原样，不抛 |
| `AgentSession()` 默认 `status == "unknown"` | 默认不猜状态 |
| `AgentSession().usage is None` | — |
| `AgentUsage().total_tokens is None` | 不预填 0 |
| `AgentUsage(source="native").source` | 枚举值校验 |

#### `test_agent_providers.py`

**DSH 三态真值表（审核意见二.1，9 行全覆盖 + 4 个类型异常）**

| # | `open` | `approve` | 断言 `status` |
| --- | --- | --- | --- |
| 1 | `0`（int） | `true` | `active` |
| 2 | `0` | `false` | `active` |
| 3 | `1403` | 字段缺失 | `active` |
| 4 | `null` | `true` | `active` |
| 5 | `null` | `false` | `idle` |
| 6 | `null` | 字段缺失 | **`idle`** |
| 7 | `turnBoundary` 整体缺失 | `true` | `active` |
| 8 | `turnBoundary` 整体缺失 | `false` | **`unknown`** |
| 9 | `turnBoundary` 整体缺失 | 字段缺失 | `unknown` |

类型异常（全部归 `None`，不得当 `False`）：

| 用例 | 造法 | 断言 |
| --- | --- | --- |
| `openTurnStartSeq = "1403"`（字符串） | `turnBoundary.val` 里放字符串 | 与 `approve` 组合按 `None` 行处理 |
| `openTurnStartSeq = 0.0`（浮点） | — | 归 `None` |
| `turnOpen = "false"`（字符串） | — | 归 `None`，不得解析成 `False` |
| `turnOpen = 0`（int） | — | 归 `None`（JSON `false` 才是 `False`） |
| `turnBoundary.val = []`（类型不对） | — | `open = None` |
| `approvalState = null` | — | `approve = None` |

**`_tri()` 直接单测**：`_tri(True) is True` / `_tri(False) is False` / `_tri(None) is None` / `_tri(0) is None` / `_tri("") is None` / `_tri([]) is None`。

**Claude usage 主源/兜底（审核意见二.4，14 例）**

| 用例 | 造法 | 断言 |
| --- | --- | --- |
| 主源完整、单模型 | `modelUsage` 一个模型四字段齐 | `source=="native"`，四项等于该模型值 |
| 主源完整、多模型求和 | 两个模型各四字段齐 | 四项分别为两模型之和 |
| 主源存在但 `modelUsage` 缺失 | `cost-state` 行无该键 | 走兜底，`source=="estimated"` |
| 主源存在但 `modelUsage = null` | — | 走兜底 |
| 主源 `modelUsage = {}` | 空对象 | 走兜底，**不得判为全 0** |
| 主源某模型缺一个字段 | 只有 `inputTokens` | **整体走兜底**，不部分采用 |
| 主源部分模型完整、部分不完整 | 模型 A 齐、模型 B 缺 | 整体走兜底 |
| 主源全缺 | 无 `cost-state` 行 | 走兜底 |
| 兜底按 `message.id` 去重 | 3 行同 id 同 usage | 只计一次 |
| 兜底同 id 但 usage 不一致 | 2 行同 id 不同 usage | 取第一条 + 记一次 `crash.note` |
| 兜底 `message.id` 缺失 | 有 `uuid` | 用 `uuid` 去重 |
| 兜底 id 与 uuid 都缺 | — | 该行不计 |
| 兜底全缺 | 无 assistant 行 | `usage is None` |
| **主源与兜底绝不相加** | 两者都给 | 只出主源值，不出现两者之和 |

**Claude 其他 + 通用**

| 用例 | 断言 |
| --- | --- |
| Claude 标题取 `aiTitle` | — |
| Claude cwd 取最后一次出现 | 同文件内 cwd 变化取末尾 |
| Claude `updated_at` 跳过无 timestamp 的 `cost-state` | 等于最后一个 `timestamp` |
| Claude `end_turn` → `completed` | — |
| Claude 末条 user → `idle` | — |
| Claude `stop_reason == "tool_use"` → `idle` | — |
| **Claude 永不产出 `active`** | 遍历全部构造结果 |
| Claude 空文件 → `idle` + 「（无标题）」 | — |
| Claude 坏行 ≤50% 跳过 / >50% → `unknown` | 两个用例 |
| Claude 目录不存在 → `probe()` False、`scan()` 返回 `ok=True, sessions=[]` | **不是 `ok=False`** |
| DSH `turns == 0` → `idle` + 「（无标题）」 | — |
| DSH `updated_at` 四级回退 | 4 个用例 |
| DSH `on_disk=False` 时 `status` 不被改写 | — |
| DSH 3 磁盘 + 5 projcache → 5 条都在，3 条 `on_disk=True` | — |
| 两个 Provider 的 `id` 前缀不冲突 | `"claude:x" != "dsh:x"` |
| `scan()` 返回 `ScanResult.provider_id` 与类属性一致 | — |

#### `test_agent_service.py`（审核意见二.5 / 二.6 / R1 / R2 / R4）

| 用例 | 断言 |
| --- | --- |
| 成功路径 `ScanResult` 带正确 `provider_id` | — |
| 失败路径 `ScanResult.ok is False` 且 `provider_id` 不丢 | `_friendly()` 文案 |
| 两个 Provider 都成功 → `on_done` 恰好一次 | 计数 |
| 一个成功一个失败 → 成功的 `sessions` 照常进结果 | 错误另存 `errors()` |
| 两个都失败 → `sessions()` 为空、`errors()` 两项 | — |
| **空 Provider（`expected=0`）→ 直接发布 `finished=True`、`results=[]`** | 假 Provider 全部 `probe()` 返 False |
| **空 Provider 时 `_pending` 保持 0，永不为负；紧接的下一轮能正常开始** | 连调两次 `refresh()`，第二次返回 `True` |
| **空 Provider 分支不产生 `provider_id=""` 的 `ScanResult`** | `errors() == {}`，`results == []` |
| **`probe()` 只在后台调**：`refresh()` 返回后立即断言 probe 调用计数为 0，等 `on_done` 后才 > 0 | 用计数假 Provider + `QTest.qWait` |
| **探测阶段 `_busy=True` 时 `refresh()` 返回 `False`** | 假 `_discover` 阻塞 100 ms |
| **`_discover` 内部单个 `probe()` 抛异常 → 该 Provider 被跳过，其余照常返回** | 一个假 Provider 抛 `PermissionError`，另一个正常 |
| **`_fail_discover` → `expected=0` 空轮次 + `crash.warn`** | 假 `_discover` 直接抛 `OSError` |
| 并发完成顺序颠倒 → `_pending` 计数正确 | 先回的不发布 |
| `refresh()` 在 `_pending > 0` 时返回 `False` | 防重入 |
| 代次：旧轮结果到达时被丢弃 | `gen != _gen` |
| `close()` 后到达的回调不改任何状态 | `_closed` |
| **`close()` 幂等：连调 3 次不抛、`_cache` 已空、`_closed` 仍为 True** | 手动连调 |
| **`close()` 后 `refresh()` 返回 `False`，且不再投递任何 `run_bg`** | 投递计数为 0 |
| **扫描成功 + 无失败 → 允许淘汰** | 缓存少一项 |
| **扫描成功 + 有 `failed_paths` → 不淘汰** | 缓存项全保留 |
| **整体失败 → 完全不碰缓存** | 缓存项数与内容不变 |
| 单条读失败 → 沿用旧值 + `metadata["stale"]=True` | — |
| 单条恢复成功 → `stale` 被清除 | — |
| 空列表（`ok=True`）与失败（`ok=False`）可区分 | `sessions()` / `errors()` |
| DSH 幽灵会话不被淘汰 | projcache 在、磁盘无 → 缓存保留 |
| 排序：运行中优先 → 时间倒序 → 未知靠后 → 标题 | 7 条乱序 |

#### `test_agent_page.py`

| 用例 | 断言 |
| --- | --- |
| 页面 key / glyph / title / height | `("agent", G.CPU, "Agent", 570)` |
| `preferred_height()` 返回 570 | — |
| 筛选 5 项各返回正确子集 | 5 个用例 |
| 筛选无结果时进空态 | — |
| 空 Provider 时进空态 A / 全未启用进空态 D | 2 个用例 |
| 节流：`on_show` 两次（间隔 < `refresh_s`）只刷一次 | 假 Service 计数 |
| `agent.refresh_s` 缺失（`cfg.get` 返回 `None`）→ 按 60 处理，不抛 `TypeError` | 删掉配置键跑一次 |
| **`agent.refresh_s = 0` → 进页不自动刷**（两次 `on_show` 都不调 `refresh`） | 配置设为 0，进页两次，Service 计数为 0 |
| **`agent.refresh_s = 0` 时刷新按钮仍可点，点了就刷** | 0 只关自动，不关手动 |
| **`agent.refresh_s = -5` → 按 60 处理** | 负数视为无效 |
| **`agent.refresh_s = "abc"` → 按 60 处理，不抛 `ValueError`** | 手改配置的容错 |
| 刷新按钮在 pending 时禁用 | — |
| `max_sessions` 截断 | 100 → 10 |
| 主题切换不崩 | light / dark |
| 错误行显示友好文案 | — |
| **`close()` 后迟到的 `_render` 不动控件** | 造一个假 Service 在 close 后回调 |
| **`_alive=False` 时 `_render` 直接返回** | — |
| **`close()` 幂等：连调 3 次不抛，第二次起是空操作** | — |
| **`close()` 返回 `True`**（与 `QWidget.close()` 同签名） | — |
| **`destroyed` 信号连到 `_on_destroyed`，且它只改标志不碰 Qt 属性** | 手动 `emit` |
| 导航项数仍为 9 | `len(island.nav.keys()) == 9` |
| 启动器 key 为 `agent` | `home.py` 的 `PAGE_ACTIONS` 命中 |

### 11.3 测试成本预估

**126 个新用例**（model 18 + providers 55 + service 26 + page 27），总数 **150 → 276**。

时长无法预估：本仓库现有 150 例耗时 44.8 s（实测），但新增用例大量是纯函数与假文件，单例成本低于 Qt 用例；按现有密度外推 1.5~2 分钟属于**预估**，Phase 6 出真实数字后回填。这个总量在 §10、§12、§14 不得再出现别的版本。

`tests/` 不是包，测试文件用绝对导入 `from floatisle.services.agent.model import ...`。

**测试文件数变化**：`tests/` 从 13 个文件 → **17 个文件**（新增 4 个）。仓库测试总数 150 → **276**。这两个数字在 §10、§12、§14 中不得再出现其它版本。

---

## 12. 预计资源开销与测量方法

### 12.1 开销：实测值 vs 预估值

**本文严格的区分规则**：标「实测」的数字来自 Phase 0 与本轮真机/离屏跑分；标「预估」的是从实测外推、尚未在新代码上跑过。**Phase 6 之前，没有任何 Agent 代码的真实开销数据**——因为代码还没写。

#### 实测（既有仓库行为，Phase 0 数据）

| 维度 | 实测值 | 来源 |
| --- | ---: | --- |
| 启动总耗时 | 3.42 s | Phase 0 §8.1，离屏构造全链 |
| 其中 4 次 `httpx.Client()` | 2.58 s | Phase 0 §8.1，与 Agent 无关的既有债 |
| `usage` 页构造 | 3.4 ms | Phase 0 §8.1 |
| 内存工作集 / 私有 | 198 MB / 643 MB | Phase 0 §8.1，主进程稳态 |
| 空闲 CPU | 1.94% 单核 | Phase 0 §8.1，10 s 采样 |
| 线程 / 句柄 | 45 / 1 962 | Phase 0 §8.1 |
| `HistoryList` 30 行 render | 4.10 ms | Phase 0 §8.2 |
| 整页装配（工具行+筛选+滚动+列表） | 1.90 ms | Phase 0 §8.2 |
| DSH 77 个 projcache 全量 `json.load` | 20.1–23.2 ms（5 轮） | 本轮 Python 实测 |
| Claude 2 个 jsonl 全量逐行解析 | 13.0–14.5 ms | 本轮 Python 实测 |
| Claude 尾读 64 KiB ×2 文件 | 1.55 ms/轮 | 本轮 Python 实测 |
| DSH 磁盘索引二层 `scandir` | 10.5 ms（61 条） | 本轮 Python 实测 |

#### 预估（Agent 页上线后，Phase 6 实测前）

| 维度 | 冷启动（首次进页） | 稳态（每 60 s 一次） | 依据 |
| --- | ---: | ---: | --- |
| CPU | ~48 ms（一次性） | ~12 ms / 60 s ≈ **0.02%** 单核 | 由上表三项相加 / 相除 |
| 内存 | 63 条 `AgentSession` ≈ **63 KB** | 不增长（按路径覆盖，不累积） | 单对象约 1 KB 估算 |
| 磁盘**读**（`open` + `read`） | ~1.5 MB | **待测** | 见下方「稳态磁盘读 0 字节的说法已撤回」 |
| 磁盘**元数据**（`stat` / `scandir`） | 63 次 `stat` + 3 次 `scandir` | 63 次 `stat` + 3 次 `scandir`，**每轮必有** | 结构决定：增量判定本身就要 `stat` |
| 线程 | 0（用既有 8 槽池） | 0 | 结构决定 |
| 定时器 | 0 | 0 | 结构决定 |
| 渲染 | 17 行 × 2.63 ms ≈ **2.6 ms** | 只在交互时 | 同构列表实测外推 |

#### 稳态磁盘读 0 字节的说法已撤回（审核意见）

上一版在这里写「稳态磁盘读 **0 字节**（只 `stat`）」，并把它归进「**设计保证**」，这是**没有依据的**。撤回的理由：

| 问题 | 事实 |
| --- | --- |
| 「只 `stat` 不读」依赖什么 | 依赖「`(size, mtime_ns)` 未变」这个**变化检测信号是可靠的** |
| 该信号可靠吗 | **本机没有验证过**。Phase 0 只测了「projcache 与磁盘 mtime 相差 ≈0 s」这一条弱证据，没有测过「同一秒内的两次追加写入是否一定改变 mtime」 |
| Windows 上 mtime 的粒度 | NTFS 的 `LastWriteTime` 是 100 ns 精度，但**实际更新由缓存管理器决定**；快速连续写入在部分情况下会合并。本项目**没有做过这个实验** |
| 一旦信号失效会怎样 | 文件变了但 `(size, mtime_ns)` 没变 → 缓存命中 → **显示出过期的会话**（静默错误，不会崩，但数据是旧的） |
| 若为了保险加「内容校验」 | 那就必须 `open` + 读，磁盘读**不再是 0**，回到「每轮 ~1.5 MB」那一档 |

因此正确的写法是：**稳态磁盘读取决于变化检测信号的可靠性，本机未验证，标为待测；Phase 6 必须实测 `ReadFile` 字节数（不是 `stat` 次数）后才能给结论。**

**可以当设计保证说的只剩下三件事**（它们不依赖任何外部假设）：

| 保证 | 为什么是保证 |
| --- | --- |
| 线程数不增加 | `run_bg` 复用既有 8 槽池，代码里没有任何 `Thread(` / `QThread(` |
| 定时器数不增加 | 代码里没有任何 `QTimer` / `threading.Timer` |
| 无后台轮询 | 只有 `on_show` 与按钮两个触发点（§6.1），页面隐藏时调用次数为零 |

**时间类指标（48 ms / 12 ms / 2.6 ms）全部是外推**，误差可能 ±50%，Phase 6 必须实测重置。**磁盘读字节数与变化检测可靠性同属「待测」**，不得写进「设计保证」那一栏。

#### 主线程开销：两个必须单独测的量（审核意见）

后台扫描快不等于界面不卡。真正的卡顿源有两个，都在**主线程**：

| 量 | 为什么必须单独测 | 预算（拟定，Phase 6 校准） |
| --- | --- | --- |
| **主线程刷新总耗时**：从 `refresh()` 被调用到 `run_bg` 返回、`RoundResult` 交给页面为止，主线程上花的时间 | 这个量包含「建 `RoundResult` + 投递 2 个 `run_bg` + 收 2 个回调 + 排序 + 组装渲染数据」。若它超过一帧（16 ms），用户就能感到点刷新按钮后界面迟滞 | **< 8 ms**（半帧） |
| **单次结果处理耗时**：`_finish()` 收到一个 `ScanResult` 到它被 append 完、以及最后一次 `on_done` 之后的整段渲染 | 两个 Provider 的结果可能**几乎同时**回来（本机两者都是十几毫秒量级），主线程会在一帧内连续处理两条回调 + 一次全量重排。若单次处理 > 8 ms，两次叠加就掉帧 | 单次 **< 4 ms**，两次连续 **< 8 ms** |

**为什么这两条不能并进「采集耗时」**：采集耗时是后台线程的墙钟时间（48 ms / 12 ms），它与界面流畅度没有直接关系 —— 后台跑 200 ms，只要主线程只花 2 ms 收结果，界面照样不卡；反过来后台只跑 5 ms，若主线程收结果时做了 200 行列表的全量 `setFixedHeight` + 重排，一样会卡。

**缓解手段（若 Phase 6 实测超标）**：

| 超标情形 | 缓解 | 是否本期做 |
| --- | --- | --- |
| 两次回调在同一帧内叠加超预算 | 渲染合并：`on_done` 里不立即画，置 `_dirty=True` 后 `QtCore.QTimer.singleShot(0, ...)` 合帧 | **本期不做**（会引入定时器，违反「不加 QTimer」）；先靠 `max_sessions` 截断与排序在后台做来控制 |
| 排序在主线程占大头 | 把 `_sort()` 挪进 `_scan_one` 的末尾（后台线程各排各的），主线程只做归并 | 本期**不在计划内**，Phase 6 视实测决定；注意这会让「跨 Provider 排序」分成两段，需重新验证 §5.4 的稳定性 |
| 渲染本身慢 | 只在 `rows` 变化时 `setFixedHeight`（照 `HistoryList._relayout()` 的写法），不无条件重设 | **本期就做**，已写进 §9.1 |

**注意**：上表「本期不做」的两条都是为了守住「不增加定时器 / 不增加后台任务」的既有约束。若 Phase 6 实测确实需要合帧，那属于**新的架构决策**，必须回到审核，不能在本期私自引入 `singleShot`。

#### 对启动时间的影响

**预估 0（结构上无 I/O）**：`AgentPage` 在 `app.py` 的 `pages` 列表里构造，但 `AgentService.__init__` 不做任何 I/O（`probe()` 只在 `refresh()` 里调），所以构造耗时与现有 `usage` 页同量级（实测 3.4 ms）。

派生变化（**预估，未实测**）：删掉 `ui/pages/usage.py` 后 `app.py` 不再 import `services.usage` 的 `codex_limits`（该函数会 `shutil.which("codex")` + PowerShell 回退子进程），**启动可能快 1~8 ms**。这个数字没有任何直接测量支持，Phase 6 用「改前/改后各 5 次取中位数」验证；若差异 < 20 ms 则视为噪声。

### 12.2 测量方法（Phase 6 复用）

| 指标 | 方法 | 判定 |
| --- | --- | --- |
| 采集耗时（后台） | 在 `service.py` 的 `_discover` / `_scan_one` 里临时插 `time.perf_counter()`（Phase 6 关闭前必删），或按 Phase 0 §0.2 的复现方式自建一次性探针脚本 | 冷启动 < 100 ms，增量 < 20 ms |
| **主线程刷新耗时** | 在 `refresh()` 入口与 `on_done` 进入页面的那一行各取一次 `perf_counter()`，**只计主线程段**（不要跨 `run_bg` 算，那是墙钟时间不是主线程时间）。跑 20 次取 **p95** | **p95 < 8 ms** |
| **单次结果处理耗时** | 在 `_finish()` 入口到 `append` 完之间取差值；再单独量 `on_done` 之后 `_render()` 的整段。两个数分别记，不要相加后只报一个 | 单次 < 4 ms；两次连续 < 8 ms |
| 启动时间 | `python -c "import time; t=time.perf_counter(); ...; print(time.perf_counter()-t)"`，对比改前改后各 5 次取中位数 | 差异 < 20 ms |
| 内存 | `Get-Process -Id <pid> \| Select WorkingSet64, PrivateMemorySize64`，进页前 / 进页后 / 停留 10 分钟后各一次 | 三次差 < 2 MB |
| 空闲 CPU | `(Get-Process -Id <pid>).TotalProcessorTime` 间隔 10 s 两次相减，除以 10 s 与逻辑核数 | < 0.1% |
| 线程数 | `(Get-Process -Id <pid>).Threads.Count`，进页前 / 后 | **不变**（验证零线程承诺） |
| 句柄数 | `(Get-Process -Id <pid>).HandleCount`，进页前 / 后 / 反复进出 20 次 | 差值 < 20（验证无泄漏） |
| **稳态磁盘读字节数** | Windows 用 `Get-Counter '\Process(<name>)\IO Read Bytes/sec'` 或 ETW；Linux 用 `/proc/<pid>/io` 的 `read_bytes`。**必须在「连续两次进页、中间不改任何会话文件」的条件下采** | **待测**。首轮先测出真实数字，再判断是否需要优化；在拿到数字之前不接受「0 字节」的说法 |
| **变化检测信号可靠性** | 写一个临时脚本：对一个 `tempfile` 里的文件做两次间隔 50 ms 的追加，检查 `st_mtime_ns` 是否都变化；再对真实 Claude jsonl 做同样实验。跑 20 轮统计「变了但 mtime 没变」的比例 | **待测**。若出现漏检，说明 `(size, mtime_ns)` 不足以判定缓存有效，需在 Phase 6 重新讨论是否加内容校验（那会推翻「稳态零读」的前提） |
| 滚动手感 | 真机 GPU 下拖 200 条列表 | 无掉帧（只能目检，方案 §7.5 允许） |

**离屏平台陷阱**（本轮踩到，写进测试纪律）：`QT_QPA_PLATFORM=offscreen` 下 `.venv` 的 PySide6 缺 `lib/fonts` 目录，**所有 `Segoe Fluent Icons` 码位渲染成同一个豆腐块**，图像哈希 13 个全相同。判断字形是否存在必须在**真实 Windows 图形平台**下跑（去掉 `QT_QPA_PLATFORM`）。否则会误判「图标缺失」而去改 `theme.py`。

### 12.3 规模外推（全部为**预估**，无实测）

| 会话数 | DSH 全量 parse | Claude 全量 parse | 增量（无变化） |
| ---: | ---: | ---: | ---: |
| 63（本机，此行为实测） | 21.9 ms | 15.7 ms | 12 ms |
| 300 | ~85 ms | ~240 ms | ~12 ms |
| 1000 | ~285 ms | ~800 ms | ~12 ms |

除第一行外，**都是按线性外推的预估值**，没有任何 300 / 1000 会话的真实数据。本机只有 2 个 Claude 会话与 77 个 DSH projcache，无法验证大规模表现。

1000 会话时冷启动 800 ms（预估）偏慢。缓解手段（Phase 6 视实测决定）：Claude 的 `_read_one` 改为「首行 + `ai-title` 尾读」两段式，把全量扫降到 ~5 ms/会话。本期不做。见 §14.2 Q5。

---

## 13. 与 Phase 0 的对应关系

| Phase 0 章节 | 结论 | 本文如何用 |
| --- | --- | --- |
| §1.2 页面机制 | 新增页面只需进 `pages` 列表 | §10.2 换掉 `pages` 列表里的一项（不是追加） |
| §1.3 后台任务契约 | `run_bg` 池大小 8，共享 | §7.1 一轮最多占 2 槽（探测 1 + 扫描最多 2，但探测先返回、扫描才投递，峰值同 2） |
| §1.4 配置契约 | `_merge` 深合并，新增键不需要迁移 | §8.1 不升 `CONFIG_VERSION` |
| §2.1 用量页 105 行逐行处置 | 5 样能力随页面消失 | §10.4 明确这些能力不再提供 |
| §3.2 主题 API 全集 | 22 个取色方法 | §9.3 全部取自这些方法 |
| §3.2 硬编码色盘点 | 12 个字面量分布 7 个代码位置（历史债） | §9.3 明确不新增第 8 处位置 |
| §4.2 Claude 行结构与去重 | **不去重虚增 2.11 倍** | §3.2 作为主源与兜底的分界依据 |
| §4.3 Claude 无活跃信号 | 目录全空、`open_files` 不可行 | §4.2 不产出 `active` |
| §4.5 DSH projcache 结构 | 31 个 row、字段缺失率 | §5.3 逐字段缺失处理 |
| §4.6 幽灵会话 16 条 | projcache 超集 | §4.6 显示 + `on_disk=False` |
| §5.2 可复用范式 | `pending` 计数 / QSS 选择器坑 / 60 s 节流 | §7.1、§9.3、§6.1 |
| §6.1-6.3 需改文件 | 11 新建 / 15 修改 / 1 删除 | §10 收敛为 **5 个生产模块 + 1 个空包** 新建 / 9 处修改 / 1 删除 |
| §7 R1-R11 技术风险 | 含 R11「页面 key 迁移静默失效」 | §10.2 逐行标注漏改后果 |
| §8 性能基线 | 启动 3.42 s、内存 198 MB、空闲 1.94% | §12.1 作为对照基线 |
| §8.2 尺寸约束 | `expanded_size = 66 + H`，1080p 上限 ~950 | §9.2 高度推导 |

与 Phase 0 §6.1 的主要差异：Phase 0 预估新建 11 个文件（含 Registry / Store / 独立 provider 双文件），本文收敛为 **5 个生产模块 + 1 个空包**。原因是修正意见 5。

**Phase 0 没覆盖、本文新增的实测项**（v3 修订产生）：`os.path.isdir` 是 `stat` 系统调用这一事实（决定了 `probe()` 必须进后台）；`Page` 基类与全部 9 个页面均未定义 `close()`（决定了覆盖 `close()` 无冲突）；`Island.closeEvent()` 存在且与页面 `close()` 无关。这三条是 v3 新增的源码核对结果，Phase 0 报告未记录。

---

## 14. 仍未确定的问题

### 14.1 已由审核裁决、不再是开放问题

| 原问题 | 裁决 | 依据 |
| --- | --- | --- |
| 是否加 `pyzstd` 换来 DSH 的 `completed` | **不加**。DSH 只产出 `active` / `idle` / `unknown` | 审核意见三.3、三.4 |
| 幽灵会话（`on_disk=False`）是否显示 | **显示**，保留在列表里，不因磁盘缺失被淘汰 | 审核意见二.6、三.5 |
| 是否需要把原用量页的 5 样能力搬到 Agent 页 | **不需要**。Agent 页只做 Claude / DSH 会话管理 | 审核意见一.8 |
| `usage.sqlite3` 与 Agent 页是否打通 | **不打通**。数据库结构不动，Agent 页不读它 | 审核意见一.6、三.9 |
| 是否新增第十个页面 | **不新增**。替换 `usage` 位，导航仍 9 项 | 审核意见一.1–一.4 |
| 是否建 Registry / Store / Scheduler | **都不建** | 审核意见三.1、三.12 |

### 14.2 仍需决策或待实测的问题

| # | 问题 | 现状 | 需要谁定 |
| --- | --- | --- | --- |
| Q1 | Claude 的 `active` 是否有可能 | 本机所有候选信号（`sessions/`、`daemon/pty-pids`、`jobs/pins.json`）全为空，无法验证 `--session-id` 回显是否存在于其它版本。**本期 Claude 不产出 `active`** | Claude Code 侧文档 / 更高版本实测；不影响本期 |
| Q2 | Provider 徽标要不要上色 | 本期纯文本胶囊（`theme.track()` 底 + `theme.text3()` 字），零硬编码色 | Phase 4 视觉评审 |
| Q3 | `G.CPU` 是否就是最终图标 | 真机渲染验证 13 个候选码位全部有字形；选 CPU 是语义判断 | Phase 4 视觉评审 |
| Q4 | DSH 磁盘索引每轮 10.5 ms 能否省掉 | 可改为「`~/.dsh/sessions` 自身 mtime 未变则复用索引」，但该目录 mtime 只在直接子项增删时更新，子目录内变化不触发，不可靠 | Phase 6 实测决定 |
| Q5 | 1000 会话规模的真实表现 | 本机仅 2 个 Claude 会话 + 77 个 projcache。§12.3 的 300/1000 行全是线性外推，**无实测** | Phase 6 造数据实测 |
| Q6 | 原用量页的能力删除后是否需要别处可见 | 用户已确认本期不需要。若将来要「翻译 token 累计」有 UI 入口，`token_totals()` 仍在，可另起轻量展示 | 用户（本期已定不需要） |
| **Q7** | **`(size, mtime_ns)` 变化检测信号在 Windows 上是否可靠** | **未验证**。这直接决定「稳态是否零磁盘读」。若快速连续追加时 mtime 被合并，缓存会命中过期数据，列表显示旧会话。§12.2 给了实验方法 | **Phase 6 实测**；若不可靠则需重新讨论是否加内容校验（会推翻「稳态零读」前提） |
| **Q8** | **两次 `ScanResult` 在同一帧内叠加是否导致掉帧** | **未验证**。本机两个 Provider 都是十几毫秒量级，回调很可能落在同一帧。§12.1 给了「主线程刷新耗时」与「单次结果处理耗时」两个测量项与 8 ms / 4 ms 预算 | **Phase 6 实测**；若超标需回到审核讨论是否允许 `singleShot(0)` 合帧 |
| **Q9** | **`refresh_s = 0` 时首次进页显示空列表，用户是否会误以为坏了** | 语义已定：0 = 关闭自动刷新。但「进页即空白」对用户来说需要一句引导文案（当前计划显示「点 ⟳ 刷新」）。**这是 UX 判断**，不影响功能 | Phase 4 视觉评审 |

**注意 Q2 / Q3 / Q9 属于视觉与文案打磨，不阻塞功能验收；Q1 已明确不影响本期交付；Q7 / Q8 是本期唯一的两个「可能推翻现有设计前提」的未知项，必须在 Phase 6 实测后回报。**

---

## 15. 修订记录

| 版本 | 日期 | 变更 |
| --- | --- | --- |
| v1 | 2026-12-03 | 首版。基于 Phase 0 实测 + 本轮补测（Claude 进程关联、DSH zstd 尾帧交叉表、幽灵会话逐条、图标字形真机渲染）。 |
| v2 | 2026-12-03 | 按审核意见修订（未通过 Phase 1，改后重审）：① §1.2 新增「页面替换决策」八行表，明确删除 `ui/pages/usage.py`、`app.py` 换类、`home.py` 启动器改名、导航仍 9 项、保留 `services/usage.py` 与 `usage.sqlite3`；② §3.3 新增 `fmt_tokens()` 零/未知分离（旧版 `if not n` 把 0 显示成 `—`）；③ §3.4 新增 `total_of()` 完整性规则（任一缺失 → None，不补 0）；④ §3.2 Claude 段新增「主源可用性判定」七情形表与「兜底按 `message.id` 去重」六行边界表，明确主源与兜底结构上不可能相加；⑤ §4.4 新增 DSH 三态真值表（`_tri()` + 9 行穷举 + 6 类类型异常），判定唯一实现点为 `DshProvider._status_of()`；⑥ §5.1 新增 `ScanResult` 统一回调结构，`scan()` 返回类型从 tuple 改为 `ScanResult`；⑦ §6.3 新增缓存保留与淘汰规则（三种扫描结局、`can_evict` 三条件、单条失败「保留+stale」、空列表 vs 失败三行区分、幽灵会话不淘汰）；⑧ §7.1 重写为 `RoundResult` + 代次 + `_pending`，新增 §7.2 生命周期保护（`_closed` / `_gen` / `_alive` 双保险 + `close()` 三触发点）；⑨ §10.1 从 4 个模块扩到 5 个（`service.py` 增 `RoundResult`/`_finish`/`close`，`providers.py` 增 `ScanResult`/`_tri`，`model.py` 增 `total_of`），§10.2 增 `shutdown()` 一处共 9 行改动，§10.4 增「原用量页 5 样能力不再提供」表；⑩ §11.2 测试从 3 文件扩到 4 文件（新增 `test_agent_service.py`），用例逐行点数后为 **112** 例（model 18 + providers 55 + service 18 + page 21），总数 150 → 262（**该数字已被 v3 取代**）；⑪ §12.1 拆成「实测 12 行 / 预估 6 行」两张表并标注可信度，§12.3 全表标注为预估；⑫ §14 拆成「已由审核裁决」6 项与「仍需决策或待实测」6 项。 |
| **v3** | **2026-12-03** | **第二次审核（第二轮 6 项 R7~R12，仍未批准进 Phase 2）后的修订**：① **§5.1** `ScanResult` 增 `installed` 字段，`probe()` docstring 明确「内部是 `os.path.isdir`，是 `stat` 系统调用，只能在后台调」；新增「`probe()` 是文件系统操作」与「`installed=False` 不是错误」两段；`ScanResult` 表从 3 列扩到 4 列（新增「未安装」列）。② **§6.1** 触发条件从 `gap <= 0 or ...` 改为 `gap > 0 and ...`（修掉 `0` 被当成「每次都刷」的语义反向缺陷）；`_refresh_gap()` 加 `gap < 0 → 60` 分支；新增「`agent.refresh_s` 的三个取值域」表。③ **§7.1** 新增「主线程与后台的职责边界」表（主线程禁止任何 `stat`/`scandir`/`open`/`json.load`）；`refresh()` 拆成 `_discover()`（后台 `probe`）+ `_on_discovered()`（主线程扇出）两阶段；新增「空 Provider 列表的处理」反例表 3 行（`_pending` 0→−1 会永久拒绝刷新、伪造 `provider_id=""`、特判不清 `_busy`）；`_finish()` 加 `if self._pending <= 0: return` 防御；关键点表新增「未安装」「空 Provider 列表」「两个状态位」3 行。④ **§7.2** 新增「`close()` 必须幂等」（四条判据表：重复安全 / 关闭后不接受刷新 / 迟到回调不改缓存也不改 UI / `_round` 为 None）与「与 Qt 原生 `close()` 的关系」（实测 9 个页面均未覆盖 `close()`、`Island.closeEvent()` 与页面无关、`QWidget.close()` 返回值约定 → `def close(self) -> bool: ... return True`）；补 `destroyed` → `_on_destroyed()` 兜底（只改标志不读 Qt 属性）。⑤ **§7.3** 补「`installed=False` 不走错误隔离」段。⑥ **§8.2** `refresh_s` 注释与语义改为「`0` = 关闭自动刷新，只允许手动」；新增三值语义表与「为什么 `0` 是关闭」段。⑦ **§9.5** 空态判据改用 `installed`，新增「`installed` 与 `ok` 必须分开判」段。⑧ **§10.1** 行数上调（`providers.py` 380→390、`service.py` 190→230、`ui/pages/agent.py` 280→290），合计 ~1 000 → **约 1 060 行**；**§10.2** `config.py` 行改为「按 `_refresh_gap()` 处理 `None`/`0`/负数/非数字四种情况」，`README.md` 行补「`refresh_s` 那条要写明 0 = 关闭自动刷新」。⑨ **§11.2/§11.3** `test_agent_service.py` 18→**26**（新增空 Provider ×3、`probe()` 在后台、探测期 `_busy`、单 `probe()` 抛异常被跳过、`_fail_discover`、`close()` 幂等 ×2）、`test_agent_page.py` 21→**27**，合计 112→**126 例**，总数 150 → **276**，`tests/` 仍 13 → 17 文件。⑩ **§12.1** 撤回「稳态磁盘读 0 字节」并新增专节说明（5 行问题表 + 「可以当设计保证说的只剩下三件事」）；新增「磁盘元数据（`stat`/`scandir`）」行（每轮必有）；新增「主线程开销：两个必须单独测的量」（主线程刷新耗时 p95 < 8 ms、单次结果处理耗时 < 4 ms）与「缓解手段」表（渲染合并 `singleShot(0)` **本期不做**）。⑪ **§12.2** 新增 4 项测量方法（主线程刷新耗时、单次结果处理耗时、稳态磁盘读字节数、变化检测信号可靠性）。⑫ **§13** 修正 `run_bg` 槽数与硬编码色计数（12 字面量 / 7 处位置），新增「Phase 0 没覆盖、本文新增的实测项」段。⑬ **§14.2** 新增 Q7（`(size, mtime_ns)` 信号可靠性）、Q8（两次 `ScanResult` 同帧叠加是否掉帧）、Q9（`refresh_s=0` 首屏空列表的 UX）。⑭ **§1.5** 从「第二轮 6 条」扩为「两轮 12 条」（R1~R6 + R7~R12）。⑮ **§2.2** 职责表同步 `installed` / `_discover()` / `_on_discovered()` / `_refresh_gap()` / `close()` 幂等 / `_busy`。 |
