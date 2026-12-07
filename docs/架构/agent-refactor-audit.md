# Agent 页面重构与多 Provider 接入 —— Phase 0 现状审查

> 对应方案：`floatIsle Agent 页面重构与多 Provider 接入实施方案`（下称「方案」）Phase 0。
> 对应后序：`docs/架构/agent-provider-architecture.md`（Phase 1 架构设计，下称「架构」）。
> 本文只做审查，不含任何代码改动。所有数字为本机实测，方法见 §9。
> **本文只记录「现状是什么」，不重复架构设计。** 凡涉及「该怎么实现」的，一律指向架构文档的对应节。

---

## 0. 结论

| # | 结论 | 对实施的影响 |
| --- | --- | --- |
| 1 | **重构对象是现有用量页**（`ui/pages/usage.py`，105 行）。全仓 `grep -i agent` 只命中 7 处 `User-Agent` HTTP 头，没有名为 Agent 的页面。 | 第 9 页**原位替换**，不是新建第 10 页。导航仍 9 项，`island.hidden_pages` 语义不变。 |
| 2 | DSH 的会话高层数据全在 `~/.dsh/storages/session_projcache/` 的**纯 JSON** 里，含标题、cwd、模型、token、活跃状态。 | DSH Provider 不碰 zstd 会话体，零新增依赖。77 文件全量 `json.load` **20~23 ms**。 |
| 3 | DSH 会话体是 **zstd 多帧堆叠**，Python 3.12 与系统都没有 zstd 库。 | 会话体（逐条消息）本期读不了。方案 §6.5「只保列表」已授权。 |
| 4 | Claude Code **没有可靠的活跃状态信号**（`sessions/`、`daemon/pty-pids` 全空，jsonl 无 session-end 标记）。 | Claude 不产出 `active`（架构 §4.2）。 |
| 5 | 「五套主题」= `auto` + **4 套色板**；`G` 图标表**没有 code/terminal/agent 语义**的码位。 | 取色 API 完备无需新增；图标要从现有码位挑（取 `G.CPU`）。 |
| 6 | 启动 **3.42 s**，其中 **2.58 s 是 4 个 `httpx.Client()` 建 SSL context**。 | Agent 数据源全是本地文件，**一个 `httpx.Client` 都不许建**。 |
| 7 | 岛展开高度 = `66 + 页面高度`，**无屏幕上限 clamp**。 | Agent 页 `height` 必须 ≤ 950（定 570，架构 §9.2）。 |
| 8 | 列表渲染 30 行 **2.6~4.1 ms/帧**，整页装配 **1.9 ms**。 | 对 16 ms 帧预算无压力，不需要虚拟化。 |
| 9 | 换标签后导航总宽 1095 → **1134 px**（+39），`EXP_W=640` 不受影响。 | 页数不变，原「加第 10 页会溢出」风险消失。 |
| 10 | 替换有 **4 处代码引用**必须同步改，其中 2 处漏改**静默无报错**。 | 最危险的失效模式，见 §7.3 / R11。 |
| 11 | `services/usage.py` 被 **2 处生产代码**依赖（`services/translate.py:30`、`live/translate.py:13`）。 | **页面删除 ≠ 服务删除**，该文件一行不改。 |

---

## 1. 架构概览

### 1.1 装配链路

```
run.pyw → floatisle/app.py:main()
  ├─ QApplication / crash.attach_app / bg.init()
  ├─ QLockFile(data/floatisle.lock)          ← 单实例
  ├─ 16 个服务挂到 ctx.*                     ← app.py:247-268
  ├─ pages = [...9 个页面实例...]            ← app.py:275-276
  ├─ island = Island(pages, peak_fn=peak)    ← app.py:286
  └─ app.aboutToQuit → shutdown()            ← app.py:752-779
```

依赖方向（不可破）：`ui/ → learn/ → live/ → services/ → core/`。

- `services/` **不得** import `ui/`；`core/` **不得** import 业务模块。
- Agent Provider 落在 `services/agent/`，因此**只能 import `core/` 与同包**。

### 1.2 页面接入面（替换一个页面要碰的东西）

| 环节 | 位置 | 动作 |
| --- | --- | --- |
| 继承基类 | `ui/pages/base.py:7` | 设 `key` / `glyph` / `title` / `height`，实现 `on_show()` |
| 注册 | `app.py:275` 的 `pages` 列表 | 换一个元素（不是追加） |
| 导航栏 | `ui/island.py:489` `refresh_pages()` | **自动**，按 `hidden_pages` 过滤 |
| 右键「显示页面」 | `app.py` `build_menu()` | **自动**，每帧从 `island.nav.keys()` 生成 |
| 尺寸 | `ui/island.py:379` `expanded_size()` | **自动**，取 `preferred_height()` |
| 主页启动器 | `home.py:326` / `home.py:331` | **手动**，两张表都要改 |

切换时序（`island.py:496` `show_page()` + `:516` `_defer_show()`）：`on_hide()` 旧页 → `setCurrentIndex()` → `QTimer.singleShot(40, on_show)`。**`on_show` 天生带 40 ms 延迟**，采集起点就在这里，页面上量不出来。

### 1.3 后台任务契约

`core/bg.py`（80 行）是全仓唯一线程池：

```python
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="floatisle")
run_bg(work, arg, on_done=..., on_error=...)   # 结果经 QueuedConnection 回主线程
ui(lambda: widget.update())                    # 任意线程 → 主线程
```

**所有 Provider 的 I/O 必须经 `run_bg` 排队**，池大小 8 是全仓共享预算，不得自建 `QThread` / `Timer`。

### 1.4 配置契约

`core/config.py`，`CONFIG_VERSION = 3`，`DEFAULTS` 顶层 18 键。

- 新增键必须**同时改三处**：`DEFAULTS` / `config.example.json` / `README.md` 配置段。
- 改**已有键的默认值**才需要 `CONFIG_VERSION += 1` + `_migrate()`；纯新增键靠 `_merge()` 深合并自动补齐，不用升版本。

---

## 2. 现有实现：用量页

### 2.1 裁决

**产品裁决（2026-12-03）**：`UsagePage` 连同两张卡（翻译 token/余额、Codex 会话/额度）**整体删除**，原位换成 Agent 页。原用量展示显式废弃，不是回退缺陷。

这推翻了方案里两条判断——§1.3「用量页面暂时不进行无依据的大规模重构」与 §8.3「第一阶段保留现有用量页面」，均据此作废。

### 2.2 页面结构（105 行，逐段处置）

| 行 | 内容 | 处置 |
| ---: | --- | --- |
| 1-13 | docstring + import（`httpx`、`run_bg`、`codex_limits` 等） | 整文件删除 |
| 16-17 | `key, glyph, title, height = "usage", G.PULSE, "用量", 330` | 改 `("agent", G.CPU, "Agent", 570)` |
| 19-47 | `__init__`：`pending` / `updated` / 两张 `Card` / `ScrollArea` / `theme.changed` | 重写，但**保留三个模式**：`pending` 计数、`updated` 时间戳、`theme.changed` 订阅 |
| 49-52 | `_style()`：`qss_color(theme.text2())`，注释点明「无选择器会连子控件一起改，QToolTip 调色板变全透明」 | **必须继承这个坑**：写 `QLabel{...}` 而非裸 `color:` |
| 54-57 | `on_show()`：60 s 节流后才 `refresh()` | **原样沿用**，全仓唯一的「按需采集」范式 |
| 59-82 | `refresh()`：4 个 `run_bg` + `pending = len(jobs)` + 禁用按钮 | 沿用骨架，任务数变 2 |
| 84-97 | `_error()`：按异常类型本地化文案（`httpx.HTTPStatusError` → 查 Key） | 改造：Agent 侧无 HTTP，改为按 **Provider** 隔离 |
| 99-105 | `_done()`：`setText` → `pending -= 1` → 归零写 `%H:%M 更新` | 沿用 |

### 2.3 随页面一起消失的能力

| 东西 | 原数据源 | 删除后 |
| --- | --- | --- |
| 翻译 token 累计 | `token_totals()` 读 `data/usage.sqlite3` | 不再显示；**数据仍被 `record_usage()` 写入**，只是没人看 |
| DeepSeek / 有道余额 | `ctx.translate.balance` 走 HTTP | 不再显示；`balance_text()` 保留 |
| Codex 最近会话 token | `latest_session_tokens()` 读 `~/.codex/sessions` | 不再显示；函数保留 |
| Codex 额度 | `codex_limits()` 起子进程 JSON-RPC | 不再显示；**方案 §7.1「禁止无条件启动外部 Agent 进程」的风险随之消失** |
| `docs/截图/usage.png` | — | 保留文件，README 不再引用 |

### 2.4 `services/usage.py` 的存废

| 引用点 | 导入 | 页面删除后 |
| --- | --- | --- |
| `ui/pages/usage.py:10` | `codex_limits, latest_session_tokens, token_totals` | 随页面消失 |
| **`services/translate.py:30`** | **`balance_text, record_usage`** | **必须保留** |
| **`live/translate.py:13`** | **`record_usage`** | **必须保留** |

删了会让文本翻译与实时字幕两处直接 `ImportError`。

`token_totals` / `latest_session_tokens` / `codex_limits` / `format_limits` 页面删除后**无生产调用方**，但保留：`tests/test_usage.py` 有 6 个用例直接测它们（AGENTS.md §3 要求测试数只增不减），且 Phase 5 若要恢复额度展示是现成实现。

**处置：只删 `ui/pages/usage.py`，`services/usage.py` 一行不改。**

---

## 3. 数据源实测

### 3.1 Claude Code

位置 `%USERPROFILE%\.claude\projects\<路径转义>\<session-id>.jsonl`，每行一个 JSON 对象。

| 字段 | 来源 |
| --- | --- |
| 标题 | `{"type":"ai-title","aiTitle":"..."}` 行 |
| 模型 | `assistant.message.model`（实测 `deepseek-flash`） |
| cwd | **每行都有 `cwd`**，取最后一条 |
| token | `assistant.message.usage`：`input_tokens` / `output_tokens` / `cache_creation_input_tokens` / `cache_read_input_tokens` |
| 最后活动 | 最后一个非空行的 `timestamp`（ISO 8601 UTC） |
| **活跃状态** | **无可靠信号** |

**三个必须知道的坑：**

1. **目录名不可逆推 cwd。** `C--Users-nian` 一个目录下出现过 3 个不同 cwd。cwd 只能从 jsonl 行里读。
2. **没有会话结束标记。** 实测行类型并集：`ai-title api-request api-request-blob api-request-shape assistant atis-latch attachment cost-state file-history-delta file-history-snapshot last-prompt mode permission-mode system user` —— 无 `session-end` / `closed` / `exit`。`sessions/` 空、`daemon/pty-pids` 空、`jobs/pins.json` 为 `{}`。
3. **`settings.json` 含凭据。** 里面有 `ANTHROPIC_AUTH_TOKEN`，且 `ANTHROPIC_BASE_URL` 指向 `https://api.deepseek.com/anthropic` —— 所以**不能假设「Claude Code = Anthropic 模型」**，模型名只能从 `assistant.message.model` 读。白名单必须排除该文件。

规模：本机 6 个 `--` 目录，2 个含 jsonl，合计 1456.5 KiB。全量扫描 13~14.5 ms，尾读 64 KiB 1.55 ms/轮。

### 3.2 DeepSeek Harness

三层数据，从便宜到贵：

| 层 | 位置 | 内容 | 成本 |
| --- | --- | --- | --- |
| **索引** | `~/.dsh/storages/session_projcache/sessions/<id>.json` | 标题、cwd、模型、token、状态、最后活动**全都有** | 77 文件 611 KiB，`json.load` **20~23 ms** |
| 会话体 | `~/.dsh/sessions/--<cwd>--/<id>/session.v4.jsonl.zstd` | 逐条消息 | zstd，本期不读 |
| 摘要 | `~/.dsh/.dshw-usage.json` | 第三方插件记的**金额**，不是 token | 忽略 |

`record.rows` 实测 31 个键，与本页相关的：

| row | 实测 `val` |
| --- | --- |
| `title` | `"宗族新旧"` |
| `modelSelection` | `{"lastUsed":{"provider":"workbuddy-global","model":"deepseek-v4.1-flash"}}` |
| `tokenUsage` | `{"totals":{"uncachedInputTokens":3015650,"outputTokens":743481,"cacheReadTokens":346222528,"cacheWriteTokens":0}}` |
| `turnBoundary` | `{"openTurnStartSeq":null,"lastTurn":28,"lastStepStartSeq":6308}` |
| `approvalState` | `{"policy":"never","turnOpen":false}` |
| `sessionListMetadata` | `{"blank":false,"lastPromptAt":1795888303528}` |

**活跃状态可判且零假阳性**：判据 `turnBoundary.openTurnStartSeq` + `approvalState.turnOpen`。73 条历史会话中只有 1 条判为运行中，正是当前活动会话（cwd `D:\wisland-src`，mtime 0.1 分钟前）。三态真值表见架构 §4.4。

**覆盖率陷阱：projcache 是超集。** 磁盘 61 个会话全部在 cache 里，但 cache 另有 **16 条磁盘上不存在**（已删除 / 异机）。只读 cache 会显示幽灵会话，只读磁盘会漏这 16 条 → **以 projcache 为主索引，磁盘存在性做 `on_disk` 标记**（架构 §4.6）。

mtime 同步性：最新会话差 5 s（正在写入中），历史会话差 ~0 s → projcache 近实时，仍以磁盘 mtime 做最后校验。

### 3.3 DSH 为什么读不了会话体

```
Python 3.12.10：无 compression.zstd（3.14 才有）、无 zstandard、无 pyzstd
系统：C:\Windows\System32\zstd.dll / libzstd.dll 都不存在
      ctypes.CDLL('zstd') → OSError；find_library('zstd') → None
DSH 自带的 zstd 是 TS 实现（dsh-session-persistence-jsonl/src/zstd.ts），无 .node 原生模块
Node v24.19.0：zlib.zstdDecompressSync 存在（但那要求用户装 node）
```

会话体是**多帧堆叠**（实测 1 412 165 B → 840 帧 → 5 691 544 B → 1469 行）。

两条出路都要付代价：新增 Python 依赖（违反方案 §十二.4）或 `subprocess` 调 node（用户机器不一定有）。**都不选**：本期只读 projcache。projcache 的信息量已覆盖方案 §6.3C 要求的全部列表字段。

### 3.4 性能基准（三轮取最小）

| 路径 | 耗时 | 判定 |
| --- | ---: | --- |
| 只读头 4 KiB + 解首帧（61 会话，Node） | 12.1 ms | 可用 |
| 全量 parse 77 个 projcache（Node） | 14.3 ms | — |
| 同上，Python `json.load` | **20.1~23.2 ms** | **推荐** |
| stat 枚举（61 + 77） | 12.5 ms | 可用 |
| 只解尾帧（61 会话） | 19.0 ms | 不必 |
| 全量解压最大会话（6.4 MB → 25 MB） | 139.1 ms | 单文件已超标 |
| **全量解压全部会话（70 MB → 287 MB）** | **1444.1 ms** | **禁止** |

### 3.5 两家能否满足方案要求

| 方案要求 | Claude Code | DSH |
| --- | --- | --- |
| 存储位置 / 格式 | ✅ jsonl | ✅ projcache JSON |
| 项目与会话关联 | ✅ 行内 `cwd`（不能靠目录名） | ✅ `identity.cwd` |
| 模型来源 | ✅ `message.model` | ✅ `modelSelection` |
| Token 来源 | ✅ `message.usage` 四项 | ✅ `totals` 四项 |
| 更新时间 | ✅ 行内 `timestamp` | ✅ `sessionListMetadata` / mtime |
| **活跃状态** | ❌ 无信号 | ✅ 双字段可判 |
| **CLI / 本地 API** | — | ❌ 无 CLI；端口 50286-50288 需鉴权（401） |
| 会话体 | ✅ 可读 | ❌ zstd |

**结论：两家都可行，Claude 状态列多数为 `unknown`，DSH 只做列表层。**

---

## 4. 主题系统

### 4.1 「五套主题」的真实构成

```python
THEME_NAMES = [("auto","跟随背景自动"), ("light","浅色毛玻璃"), ("dark","深色毛玻璃"),
               ("rouge","胭脂撞色"), ("sky","晴空渐变")]
PALETTES = {"dark":…, "light":…, "rouge":…, "sky":…}      # 只有 4 套色板
```

`auto` 在运行时按背景亮度解析成 `light`/`dark`（`feed_luminance()`，阈值 0.64 / 0.42，带 3 s 滞回）。

→ 用户视角 5 个可选值成立，代码视角 4 套 `pal`。Agent 页只要走 `theme.*` 取色，两者都不受影响。

### 4.2 唯一允许的颜色入口

| API | 语义 | Agent 页用途 |
| --- | --- | --- |
| `text(a)` / `text2(a)` / `text3(a)` | 三级文字 | 会话名 / 副信息 / 时间与空态 |
| `card(a)` / `hover()` | 卡片底 / 悬停底 | 会话行 |
| `active_pill()` / `pill_text(a)` | 选中态 | 筛选段、选中行 |
| `track()` / `fill()` | 槽 / 填充 | 分隔 |
| `accent`（property） | 强调色 | 可点元素 |
| `on_color()` / `on_fg(a)` | 强调色上的前景 | 徽标文字 |
| `rim_top()` / `rim_bottom()` / `outline()` | 边框 | 卡片描边（`Card` 默认不画） |
| `menu_qss()` / `menu_bg()` / `tooltip_qss()` | 菜单 / 提示 | 右键菜单 |
| `qss_color(QColor)` | 转 QSS | 必须用它，不能手拼 `rgba()` |

`up()` / `down()` 是**涨跌业务色，不能拿来当「运行/异常」**。

### 4.3 硬编码色反例清单（12 处字面量 / 7 个代码位置，Agent 页一处都不要照抄）

| 位置 | 色值 | 用途 | 在用？ |
| --- | --- | --- | --- |
| `ui/nav.py:234` | `#ff453a` | 导航徽标红点 | 是 |
| `ui/pages/home.py:1548` | `#ff8a3d` | 消息行 `[tag]` | 是 |
| `ui/pages/home.py:1762` | `#ff8a3d` | `HistoryList` 行内 `[tag]` | 是 |
| `ui/pages/info.py:315` | `#4f9cff` | 股票分时线 | 是 |
| `ui/pages/info.py:369-370` | `#5ac8fa` / `#ff9f0a` | 天气渐变 | 是 |
| `ui/pages/system.py:17` | `#34c759` | 菜单圆点「开」 | 是 |
| `ui/pages/system.py:356-364` | 5 个色值 | `PerfPage` 的 Meter / Sparkline | **否（死页面）** |

这些都是历史遗留，**不属于本方案范围**，不顺手动。

**正确做法**照现有集中表 `theme.py:324` 的 `KIND_COLORS`（`qq` / `wechat` / `mail` / `feishu` / `stock` / `other`），Provider 徽标若上色也放集中表，不在 `agent.py` 里写字面量。

### 4.4 图标缺口

`G` 类 52 个码位里**没有任何 code / terminal / robot / agent 语义的图标**。近似候选：`G.SPEED`(EC4A)、`G.BOLT`(E945)、`G.WINDOWS`(E7C4) 语义都弱；`G.SLIDERS` / `G.PULSE` 已被占用。

**处置：取 `G.CPU`(E950)**，真机渲染 13 个候选码位全部有字形（离屏缺 `lib/fonts`，全部渲成同一豆腐块，必须在真实图形平台判字形）。

---

## 5. 用量系统现状（方案 §2.4 七项）

| 问题 | 答案 |
| --- | --- |
| **数据来源** | 翻译 tokens = `data/usage.sqlite3` 的 `totals` 表；余额 = `api.deepseek.com/user/balance`；Codex 会话 = `~/.codex/sessions` 尾读；Codex 额度 = `codex app-server` 子进程 JSON-RPC |
| **采集频率** | 仅 `on_show()` + 距上次 > 60 s。页面不在前台时**零开销**。手动入口是 `IconButton(G.REFRESH)` |
| **计算方式** | `record_usage()` 只在 base_url 是 DeepSeek 官方且 token 是 `int` ≥ 0 时累加，`ON CONFLICT DO UPDATE SET input = input + excluded.input`；`latest_session_tokens()` 从文件尾 64 KiB 块倒读找 `"token_count"` |
| **历史存储** | 单一 SQLite，一张表两列（`input` / `output`），**无时间、无模型、无 Provider 维度** |
| **模型/Provider 区分** | **没有。** 硬编码两张卡 `(("translate",...), ("Codex",...))`；翻译卡标题随 `provider()` 切换，但数据只有一条累积线，切 provider 不重置不分流 |
| **重复采集** | 无重复，`pending` 计数防重入。**但跨模块有隐性重复**：`live/translate.py` 的 `usage_cost()` 算钱、`services/usage.py` 的 `record_usage()` 记数，Phase 5 统一时必须确认不把同一笔算两次 |
| **多 Provider 兼容** | **不能。** 三个硬阻碍：表无 Provider 列、卡片是硬编码元组、`record_usage()` 只认 DeepSeek 官方 base_url |

### 5.1 Token 口径冲突

| 字段 | Claude Code | DSH |
| --- | --- | --- |
| 非缓存输入 | `input_tokens` | `uncachedInputTokens` |
| 输出 | `output_tokens` | `outputTokens` |
| 缓存读 | `cache_read_input_tokens` | `cacheReadTokens` |
| 缓存写 | `cache_creation_input_tokens` | `cacheWriteTokens` |
| 总量 | 需自算 | 需自算（无 `total` 字段） |

实测同一会话：Claude `input 225 805 / output 85 133 / cacheRead 9 676 544` —— **cache read 是 input 的 43 倍**。若 `totalTokens` 定义成 `input + output`，99% 的真实消耗被隐掉。

→ 口径已由架构 §3.2/§3.4 定死：四项齐全才求和，任一缺失 `total_tokens = None`，**不估算、不补 0**。

### 5.2 `AgentUsage` 与 `usage.sqlite3` 的关系

- `AgentUsage` **只活在内存与 UI 里，不写 `usage.sqlite3`**。各 Provider 显示各自原生 token，不合并、不估算。
- 表结构与写入路径**完全不动**（`record_usage()` 继续由翻译链路调用），只是页面不再展示它。
- 若 Phase 5 要合并，表需加 `provider` / `model` / `ts` 三列，属**破坏性迁移**，另立评估。

---

## 6. 可复用组件

### 6.1 直接可用（零改造）

| 组件 | 位置 | 用途 |
| --- | --- | --- |
| `Page` | `ui/pages/base.py:7` | 页面基类 |
| `Card` / `Label` | `ui/widgets.py:610` / `:193` | 容器 / 全部文字（`level=1/2/3` 自动取色） |
| `IconButton` | `ui/widgets.py:95` | 刷新按钮 |
| `Segmented` | `ui/widgets.py:438` | 五类筛选。实测 `minimumWidth == 264`，页面内容宽 616，**放得下** |
| `ScrollArea` | `ui/widgets.py:625` | 透明底 + 6 px 细滚动条 |
| `hbox` / `vbox` | `ui/widgets.py:656` / `:665` | 布局（`vbox(..., (scroll, 1))` 是伸缩位惯用法） |
| `Themed` / `painter()` | `ui/widgets.py:25` / `:17` | 主题订阅基类 / 抗锯齿 |
| `run_bg` | `core/bg.py` | 全部 I/O |

### 6.2 可对标但需改写

| 参考 | 位置 | 要点 |
| --- | --- | --- |
| `HistoryList` | `ui/pages/home.py:1630` | **最成熟的行列表**。`ROW_H=30`，`_relayout()` 里「高没变就不动」防递归；`mousePressEvent` **必须 `accept()`**（不 accept 会冒泡到岛拿走隐式 grab，release 永远收不到，**且 `QTest` 直接投递看不出这个问题**）；`contextMenuEvent` 不吃会弹岛主菜单 |
| `StockList` | `ui/pages/info.py:26` | 更简单的行列表，`ROW=36`，胶囊标签着色可直接用于 Provider 徽标 |
| `pending` 计数 | `ui/pages/usage.py:77` | 多任务并行 + 全部回来才更新状态栏 |
| `_style()` 的 QSS 选择器坑 | `ui/pages/usage.py:49-52` | 无选择器的 QSS 会连子控件一起改 |
| `on_show()` 节流 | `ui/pages/usage.py:54-57` | 全仓唯一的「按需采集」范式 |

### 6.3 明确不要用

| 东西 | 原因 |
| --- | --- |
| `httpx.Client` | 单个 ~1000 ms（§9），数据源全是本地文件 |
| 自建 `QThread` / `QTimer` 轮询 | 违反方案 §7.2，且 `bg` 池已存在 |
| `logging` | 全仓只有一处且无 handler。用 `crash.note()` / `crash.warn()` |
| 新配色 | 方案 §9.1 禁止 |
| `QPropertyAnimation` | 动画统一走 `ui/anim.py` 的 `Spring` |

---

## 7. 改动面

### 7.1 删除

`floatisle/ui/pages/usage.py`（105 行，整文件）。

### 7.2 新建

Phase 0 预估 11 个文件；**Phase 1 收敛为 5 个生产模块 + 1 个空包**（去掉 Registry / Store / 独立 provider 双文件），清单见架构 §10.1。

### 7.3 修改（4 处必改 + 5 处文档）

| 文件 | 改动 | 漏改后果 |
| --- | --- | --- |
| `app.py:235` | import `UsagePage` → `AgentPage` | `ImportError`，启动即崩 |
| `app.py:276` | `UsagePage(ctx)` → `AgentPage(ctx)` | 导航里没有 Agent 页 |
| `app.py:752-779` `shutdown()` | 加 `P["agent"].close()` | 退出时 in-flight 回调可能碰半销毁控件 |
| **`home.py:326`** `ACTIONS` | `"usage"` → `"agent"` | 启动器图标位显示原始字符串 `usage`，glyph 为空 |
| **`home.py:331`** `PAGE_ACTIONS` | `"usage"` → `"agent"` | **点了没反应，无报错无日志**（`home.py:1050` 的 `key in PAGE_ACTIONS` 落空） |
| `core/config.py` | `DEFAULTS` 加 `agent` 键 | `cfg.get("agent.refresh_s")` 返 `None` |
| `config.example.json` / `README.md` / `docs/PROJECT.md` | 同步 | 文档骗人 |

### 7.4 明确不碰

`services/usage.py`、`data/usage.sqlite3`、`tests/test_usage.py`、`live/` 全包、`snip/` 全包、`ui/island.py`、`ui/shape.py`、`ui/glass.py`、`core/bg.py`。

页数不变意味着**不需要改 `ui/island.py`** —— `refresh_pages()` 按 `pages` 列表自动生成。

### 7.5 老配置连带影响

| 配置项 | 本机现值 | 若老用户有 `usage` |
| --- | --- | --- |
| `island.last_tab` | `"home"` | `island.py:300` 回落 `nav.keys()[0]`（主页），**不崩** |
| `island.hidden_pages` | `["stock"]` | 该项变死值，无害 |
| `launcher[].action` | 10 项全 path 类型 | 见 §7.3 的 `home.py:326` |

---

## 8. 技术风险

| # | 风险 | 缓解 |
| --- | --- | --- |
| **R1** | **验收口径**：不能按「原功能不回退」验收（原功能是被显式废弃的） | 按方案 §6 / §十三 的功能验收项验收；架构文档开头声明「替换非回退」 |
| **R2** | Claude 状态不可信：`active`/`unknown` 都无法保证准确 | 不产出 `active`；`unknown` 有独立视觉，不挤进「空闲」 |
| **R3** | DSH 会话体读不了（zstd） | 只读 projcache；方案 §6.5 已授权「只保列表」 |
| **R4** | projcache 是超集，会显示幽灵会话 | 保留并标 `on_disk=False`，不删不改状态 |
| **R5** | 配置迁移污染：`_migrate()` 判断写错会覆盖用户已改的值 | `agent` 是全新键，**不升 `CONFIG_VERSION`**，风险归零 |
| **R6** | 导航栏宽度（原「加第 10 页溢出」） | **已消解**：页数仍 9。实测 `用量` full_w 106 → `Agent` 145，整排 1095 → 1134（+39），`_rects()` 对称布局吸收 |
| **R7** | 岛高度无屏幕上限：`expanded_size()` 直接返 `66 + H` | 页面 `height` ≤ 950（1080p 工作区 1019）。定 570 |
| **R8** | 列表交互必须 `accept()`，否则点击永不触发 | 照抄 `HistoryList` 三段骨架；**Phase 6 必须在真机点一次** |
| **R9** | 中文路径与编码 | `open(..., encoding='utf-8')` 必写；`crash.note()` 已是 UTF-8 |
| **R10** | `settings.json` / `.credentials.yaml` 里有凭据 | 白名单写死在代码里，只读 `projects/**/*.jsonl` 与 `session_projcache/sessions/*.json`。**加一条测试兜底** |
| **R11** | **页面 key 迁移的静默失效**（替换方案特有） | 4 处一次改完；加测试断言「`ACTIONS` 与 `PAGE_ACTIONS` 里的每个 key 都在 `pages` 列表中」 |

---

## 9. 性能基线

### 9.1 启动（离屏，`perf_counter`，三轮）

| 阶段 | 耗时 |
| --- | ---: |
| `QApplication([])` | 174 ms |
| import 全部 services | 351 ms |
| import pages + island | 63 ms |
| **构造 16 个服务** | **2 612 ms** |
| 构造 9 个页面 | 269 ms |
| 构造 `Island` | 3 ms |
| **合计** | **≈ 3.42 s** |

2 612 ms 里 **2 577 ms 是 4 次 `httpx.Client()`**：`weather` 1 006 / `lyrics` 956 / `stocks` 308 / `clash` 307。`cProfile` 定位到 `_ssl._SSLContext.load_verify_locations`。**这是既有技术债，与 Agent 无关，本方案不动。**

### 9.2 稳态（主进程采样）

| 指标 | 值 |
| --- | ---: |
| 工作集 / 私有内存 | 198.1 MB / 643.2 MB |
| 空闲 CPU（10 s，16 逻辑核） | 3 109 ms → **1.94% 单核** |
| 线程 / 句柄 | 45 / 1 956~1 962 |

### 9.3 渲染（离屏）

| 操作 | 耗时 |
| --- | ---: |
| `HistoryList` 渲染 30 行（900 px 高） | 4.10 ms |
| 同构自绘列表 30 行 | 2.63 ms |
| 整页装配（顶部 + Segmented + ScrollArea） | 1.90 ms |
| 主题切换 | 0.01 ms/轮（仅 set，重绘在下帧） |

16 ms 帧预算下 30 行占 16~26%，**不需要虚拟化**。

### 9.4 本方案的开销

启动 +0（页面构造 3.4 ms 量级，Provider 构造不读文件）；首次开页 25~45 ms（projcache 20~23 + Claude 13，并行取大值）；热刷新 <5 ms；常驻内存 <3 MB；退出 0。预估与实测的区分详见架构 §12。

### 9.5 必须避免的三件事

1. **不要为每个 Provider 建 `httpx.Client`** —— 现有 4 个已吃掉 2.5 s。
2. **不要全量解压 zstd 会话体** —— 61 会话全解 1 444 ms。
3. **不要用定时器轮询** —— 当前空闲基线 1.94%，经不起再加。

### 9.6 未测项（诚实标注）

真机 GPU 滚动、2 小时内存曲线、1000+ 会话规模、Provider 异常隔离 —— 都需真机长跑，Phase 6 按架构 §12.2 的方法补。方案 §7.5 明确「不要编造性能测试结果」。

### 9.7 测量方法与陷阱

- 脚本走 `QT_QPA_PLATFORM=offscreen`，`perf_counter()` 取三轮最小值。离屏无 GPU 合成，渲染耗时**偏高**，只作相对比较。
- 进程指标用 `TotalProcessorTime` / `WS` / `PrivateMemorySize64` / `Threads.Count` / `HandleCount` 前后取样。
- **离屏缺 `lib/fonts`**：所有 `Segoe Fluent Icons` 码位渲成同一豆腐块，图像哈希 13 个全相同 —— 判字形必须在真实 Windows 图形平台跑。
- 离屏 `primaryScreen()` 只报 800×800，**几何判断必须用真机数值**（1707×1067，工作区 1707×1019）。
- 探针脚本用完即删，不留工作区。

---

## 10. 遗留未知项

| # | 未知 | 何时能答 |
| --- | --- | --- |
| U1 | `G` 类哪个码位可渲染成 Agent 语义图标 | **已答**：`G.CPU`，13 候选真机全部有字形 |
| U2 | DSH `modelSelection.lastUsed.provider = "workbuddy-global"` 的语义 | Phase 3 |
| U3 | Claude `cost-state` 的 `totalCostUSD` 能否替代 token 计算 | Phase 5 |
| U4 | 1000+ 会话规模表现 | Phase 6 造 fixture |
| U5 | 真机 GPU 下滚动手感 | Phase 6 |
| U6 | **文档漂移**：`docs/PROJECT.md` 四处、`AGENTS.md` 测试表都写 142，实测 **150**（差 8 来自 `tests/test_msg_row_click.py`） | 顺手修，不单开任务 |
| U7 | projcache 比磁盘多的 16 条是否异机会话 | Phase 3 实现时自然得到 |
| U8 | 老用户 `island.last_tab` 是否曾是 `"usage"` | 接受回落，或 Phase 4 加改写 |
| U9 | 老 `config.json` 的 `launcher` 是否有 `{"action":"usage"}` | Phase 4 `_migrate()` 改写 |

---

## 11. Phase 0 验收对照

| 方案要求 | 状态 | 位置 |
| --- | --- | --- |
| 了解项目结构 | ✅ | §1 |
| 检查 Agent 页面 | ✅ 结论：无同名页面；替换对象是 `ui/pages/usage.py`，已逐段审查 | §2 |
| 检查主题系统 | ✅ | §4 |
| 检查用量页面 | ✅ 7 项全答 | §5 |
| 检查数据来源 | ✅ 两家到目录与字段级 | §3 |
| 建立性能基线 | ⚠️ 部分（可离屏部分已测，长跑项标注未测） | §9 |
| 交付本文档 | ✅ | — |
| 「明确具体修改文件及风险」 | ✅ 1 删除 / 5 修改 + 5 文档 / R1~R11 | §7 / §8 |

方案 §14 的 9 项输出：① Agent 页面分析 §2 ② 主题 §4 ③ 用量 §5 ④ Claude 可行性 §3.1/§3.5 ⑤ DSH 可行性 §3.2/§3.5 ⑥ 性能影响 §9 ⑦ 需改文件 §7 ⑧ 推荐架构 → 已由架构文档取代 ⑨ 风险 §8。

### 11.1 方案内部不一致（已裁决）

| 冲突 | 裁决 |
| --- | --- |
| §1.3 / §8.3「暂时不动用量页」 vs 产品裁决 | **作废**，用量页整体替换 |
| §6 布局示意写 4 项筛选 vs §6.3B 正文写 5 项（含「空闲」） | 取 **5 项**（架构 §1.3）；`Segmented` 实测 264 px 放得下 |
| §4.3 / §12.7「不删现有功能」 vs 删 `UsagePage` | 删页面是产品决策，非回退；架构文档已显式声明，避免被当回归 |

---

## 附：审查触及但未修改的生产文件

`app.py`、`core/{config,bg}.py`、`services/{usage,translate}.py`、`ui/theme.py`、`ui/widgets.py`、`ui/{nav,island}.py`、`ui/pages/{base,usage,home,info,settings}.py`、`tests/*`、`config.example.json`。

全部只读。质量门：`compileall floatisle` 返回 0；`unittest discover -s tests -p "test_*.py" --buffer` 跑 **150 个用例 / 约 45 s / 全过**。

---

## 修订记录

| 版本 | 时间 | 变更 |
| --- | --- | --- |
| v1 | 2026-12-03 14:26 | 初稿（789 行）。按「仓库无 Agent 页 → 从零新建」口径 |
| v2 | 2026-12-03 14:41 | 按产品裁决改口径：重构对象 = 用量页原位替换（913 行） |
| **v3** | **2026-12-03 15:45** | **压缩（913 → 516 行，−43%）**：删掉 `UsagePage` 逐行表、`_error()` 分支表、R1~R11 分节等实现细节，改为指向架构文档；合并 §3.1~§3.4 的数据源叙述与 §4.1~§4.7 的用量七项为问答表；删除已被架构取代的「推荐架构」与「分阶段落地」推测；新增 §9.7 测量陷阱；U1 标记已答；全篇改为「记录现状、不重复设计」 |
