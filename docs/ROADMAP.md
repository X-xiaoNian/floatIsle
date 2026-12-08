# floatIsle 后续产品与工程路线图

**版本**：v1.0  
**建立日期**：2026-12-07  
**用途**：跨 AI、跨开发者、跨会话的长期执行基准。本文定义阶段顺序、依赖、退出条件和状态记录；不代表目标功能已经实现。

> 本文是后续工作的路线图入口。架构约束以 `架构/overview.md` 为准；动画性能以 `架构/performance-animation.md` 为准；LifeCore 细节以 `架构/life-core.md` 为准；Agent Provider 现状与既有实现细节以 `架构/agent-provider-architecture.md` 为准。若路线图与专项规范冲突，先修订文档，不得自行选择性遵守。

## 1. 产品目标与优先级

floatIsle 是轻量、常驻、具有生命感的桌面浮岛。未来阶段围绕三条主线推进：

1. **数字生命**：从已有表情、形变和环境反馈，演进为独立、可感知、具有稳定人格和自主行为的数字生命。
2. **可插拔 Agent 工作中枢**：以统一 Provider Adapter 管理 Claude Code、DeepSeek Harness 等工作代理，逐步扩展来源与能力。
3. **流畅度、窗口体验与可靠性**：在功能整合后持续降低无效刷新、资源占用和故障传播，保持长期运行稳定。

数字生命与 Agent 是两条独立产品线，先分别成熟，再通过事实事件协作。不得把宠物降格为 Agent 状态灯。

## 2. 不可变更的项目约束

所有阶段都必须遵守：

- LifeCore 独立于 Agent；Agent 事件只能作为感知输入，不能直接指定情绪、人格或表情。
- Provider 通过 Adapter 接入；统一公共模型，同时保留 Provider 原生能力差异与未知状态。
- 事件驱动优先；只有事件不可用且有明确理由时才允许轮询。
- 动画按需运行；无活动动画时允许主动画循环完全停止。
- 兼容现有功能：五套预设主题、已有表情、吞噬交互、展开收起、拖动吸附、跨屏、媒体律动、字幕和页面行为均不得无故退化。
- 模块独立失效；LifeCore、Agent、Provider、可选扩展出错不得拖垮主窗口。
- 本地优先、隐私优先；不擅自上传本机 Agent 会话、消息或用户活动数据。
- 性能是产品要求，不是上线后的补救项；新增线程、定时器、轮询、依赖均需说明 owner、成本、停止条件和测量结果。
- 现有五套主题是唯一主题体系；不得另造固定配色或绕过主题 API。
- 不因抽象而抽象；新增模块、类、线程和目录必须解决已确认的问题。

## 3. 总阶段图

| 阶段 | 名称 | 目标 | 依赖 | 状态 |
|---|---|---|---|---|
| G0 | 动画生命周期收口 | 保证活动判定、更新/绘制边界和停表唤醒正确 | 现有动画系统 | **通过**（2026-12-07 合并 main 并完成回归） |
| G1 | LifeCore 核心内核 | 建立纯 Python、独立于 UI/Agent 的生命状态与决策内核 | G0 验收；LifeCore 规范 | **通过**（2026-12-07 内核合并 main，537/537） |
| G2 | 生命输入与表现适配 | 将用户互动、环境、媒体、时间和 Agent 事实事件接入 LifeCore；由 PetFace/Living 表现 | G1 | **通过**（G2.1，2026-12-08；602/602） |
| G2.2 | 元气可爱型生命表现与消息协同 | 情绪驱动表现、中等主动性自主行为、生命先反应再拉出消息的交互过渡 | G2/G2.1 | **通过（2026-12-08，merge `c4d83bb`）** |
| G3 | Agent Hub 与 Provider 插件化 | 固化 Provider 生命周期、能力发现、错误隔离和扩展接口 | G2.2 验收通过；现有 Agent 架构；G0 | **通过（2026-12-08，merge 见 AI_HANDOFF）**；678/678 |
| G4 | 生命 × Agent 协作 | 通过事件桥接两条独立系统，形成有节制、有语义的互动 | G2、G3 | **通过**（2026-12-08，merge `718f8c5`；随线合入 G5 前段） |
| G5 | 交互与视觉成熟 | 丰富生命表现、互动节奏、状态反馈和细节，保持主题一致 | G2、G4 | **通过**（2026-12-08，T0–T2 随 merge `718f8c5` 在 main，验收备案 `docs/tasks/G5.1-acceptance.md`） |
| G6 | 性能、稳定性与可维护性 | 统一测量、长稳、故障注入、配置与恢复 | G1–G5 | 持续阶段 |
| G7 | 发布与长期演进 | 形成版本验收、迁移、回滚、文档更新闭环 | G6 | 持续阶段 |

阶段是依赖门，不是工期承诺。除明确标注可并行的文档或只读审查外，不得跳过前置阶段。

## 4. 各阶段定义与退出条件

### G0 — 动画生命周期收口

**目的**：先把现有视觉系统的状态推进、绘制和调度边界做稳，为后续生命系统提供可靠表现层。

已确认的远程分支：`feat/anim-lifecycle`。本轮只读复核确认：
- `Living.step()` 不再逐帧发 `effects_changed`；
- `Island._tick()` 仅在形象视图且非细边状态推进 PetFace；
- `tests/test_island_schedule.py` 已包含停表唤醒、媒体染色唤醒、视图门控和细边停表测试；
- 分支相对 main 领先 4 commits，7 个文件变更。

**完成门**：
- [x] `feat/anim-lifecycle` 合并到 main（merge commit `3d85b01`，2026-12-07）。
- [x] 合并后在 main 重新跑完整测试：**473/473 通过，36.2s**（Windows 11 本机 `.venv`，Python 3.12.10 + PySide6 6.12.0）。
- [x] 真机回归收起/展开、形象/时钟、细边、吞噬、媒体、拖动吸附（用户 2026-12-07 确认无问题）。
- [x] `PetWidget` 固定 16ms 更新作为后续测量项记录，不擅自改成停帧（记录于交接文档 §4，进 G6 测量清单）。
- [x] 更新性能专项文档阶段状态（`docs/架构/performance-animation.md` 状态行与 §2.2）。

**禁止**：为了“零刷新”删除现有收起态呼吸与流光；大规模重写 Island；在本阶段引入 LifeCore。（2026-12-08 修订：用户裁定流光效果不佳，已替换为底边渐变呼吸光带，备案见 `docs/tasks/G6.0-baseline.md` §6.5——禁令语境是“不许为省电偷删视觉”，效果本身的产品替换不受此限。）

### G1 — LifeCore 核心内核

**目的**：让数字生命拥有独立于 Agent 和 UI 的状态、情绪、性格、行为选择与时间演化能力。

**交付**：
- 纯 Python 核心包，不依赖 PySide6、窗口、绘制、Provider 或网络。
- 明确的输入事件、状态快照、决策结果和时间推进接口。
- 情绪连续值、人格参数、行为倾向、冷却、衰减和确定性测试。
- 无输入时能保持稳定，不自行高速循环。
- 默认行为克制；随机性必须可注入种子并可复现。

**实施子阶段**：
1. G1.1 领域模型与数据契约：EmotionState、Personality、LifeEvent、LifeSnapshot、BehaviorDecision。
2. G1.2 情绪演化：事件影响、衰减、边界、冲突事件和时间步长。
3. G1.3 行为决策：优先级、冷却、重复抑制、随机选择和行为预算。
4. G1.4 纯单元测试：不启动 QApplication，不依赖真实时钟或真实随机数。
5. G1.5 生命周期：启动、暂停、恢复、关闭、异常复位和状态快照。

**完成门**：
- [x] 无 Agent 输入时可独立运行并产生合理状态（`test_life_without_agent_scenario`：5 分钟用户/媒体/时间会话，行为只出自白名单）。
- [x] 无 UI / Qt 导入，测试可在纯 Python 环境运行（全包 AST 审计钉住，只许标准库白名单 + 包内相对导入）。
- [x] 相同事件序列、时间步长和随机种子产生相同结果（`test_seed_reproducibility`）。
- [x] 重复事件、过期事件、乱序事件不会造成状态失控（去重 LRU / TTL 丢弃 / 乱序只记录不倒退时钟，各一例）。
- [x] 无事件时无后台高频循环（内核零 timer 零线程；10 小时静默模拟自主行为间隔 ≥ 下限）。
- [x] 情绪和行为决策可解释、可测试，不依赖 UI 文案或表情编号（行为输出只含六类白名单 kind + 数值，测试断言非法 kind 拒绝）。

**只读盘点结论（2026-12-07，已完成）**：
- **落点建议**：`core/life/` 子包，`model.py` + `kernel.py` 两个文件起步。`core/` 现只依赖自己（AGENTS.md §2），LifeCore 纯 Python 无 Qt 放这里天然满足红线；`services/`、`ui/` 本就允许依赖 `core`，G2 接线不需要新增反向依赖。实现时若发现不合适，先改本节再动工。
- **Living 出入参（G2 适配面，已核实 `ui/living.py`）**：入口 `set_mode / media_tint / bump / start_absorb / finish_absorb`，出口 `size_mul / wave / tint_layer / wants_strip / alpha_mul / absorb_progress / moving`；前台分类（ide/media/fullscreen/chat/other）由其内部 `ForegroundWatcher` 持有，变化才发 `context_changed`。
- **输入源候选（G2 事件适配原料，均已核实信号存在）**：`media.changed / cover_changed`、`notify.notified / counts_changed`、`mailcheck.new_mail`、`stocks.alert`、`AgentWatch.event（turn_done | error）/ counted`、`RestCoach.tick()`（自带 snooze 冷却）、`Living.context_changed`、吞噬成败（`ui/absorb.py`）、PetFace 靠近/点击。
- **现有决策散点（LifeCore 后续要收编的，G1 不动）**：所有服务事件目前直连 `island.activity() / Living.bump()`，一视同仁「鼓一下」；唯一带冷却概念的是 RestCoach 的 snooze。

**任务清单**（实现分支 `feat/lifecore`，逐任务独立提交与验收）：

| 任务 | 对应 | 范围 | 验收门 |
|---|---|---|---|
| T1 领域模型 | G1.1 | `core/life/model.py`：`LifeEvent`（frozen；event_id/source/kind/occurred_at/intensity/confidence/context/expires_at，构造期校验）、`EmotionState`（valence/arousal/comfort ∈ [-1,1]，默认中性）、`Personality`（四参数 ∈ [0,1]，固定默认）、`BehaviorDecision`（六类白名单 kind + intensity + 触发事件引用 + expires_at + priority + interruptible）、`LifeSnapshot` | 纯单测：边界裁剪、非法 kind 拒绝、frozen 不可变；该模块 import 无 PySide6 / ctypes / 网络库 |
| T2 情绪演化与事件管道 | G1.2 | `core/life/kernel.py` 前半：惰性时间推进（只在事件到达 / 快照 / 查询到期时补算衰减，休眠按最大补算窗口封顶）、事件影响（校验 → 人格调制 → 边界裁剪）、同类事件合并递减收益；event_id 去重（LRU 上限）、TTL 过期丢弃、乱序不倒退内核时钟、队列上限 | 注入时钟单测：时间跳变封顶、衰减时间常数、重复 / 过期 / 乱序 / 超限各一例 |
| T3 行为决策 | G1.3 | `kernel.py` 后半：五级优先级、同类行为独立冷却、用户事件抢占自主行为、自主行为全局频率上限 + 可注入种子随机、到期行为过滤 | 固定种子序列复现；冷却内不出同类；用户事件打断自主行为；过期决策不再输出 |
| T4 内核门面与生命周期 | G1.5 | `LifeCore.on_event(evt) -> list[BehaviorDecision]` 同步返回、`due_behaviors(now)` 纯查询（自主行为靠宿主低频询问，内核自身零 timer 零线程）、`snapshot()`、`reset()`、异常丢弃本次决策恢复默认 | 注入抛异常的事件 → 内核状态不变；`reset()` 后快照等同新实例；无事件调用零推进 |
| T5 单元测试矩阵 | G1.4 | `tests/test_life_model.py` + `tests/test_life_kernel.py`，覆盖 life-core.md §9 纯单元清单全项 | 不建 QApplication、不 sleep、不依赖真实时钟 / 随机数；全套通过 |
| T6 G1 验收审查 | — | 对照 life-core.md §11 清单逐条核（全包 grep 无禁用 import）；同步 `docs/架构/life-core.md` 状态行、AGENTS.md 模块清单 `core/` 行、本文与本交接文档 | §11 全勾，文档三处一致 |

依赖顺序：T1 → T2 → T3 → T4 → T5（测试随各任务同行，最后补全矩阵）→ T6。

> **2026-12-07 实施结果**：T1–T6 已全部完成于 `feat/lifecore` 分支（6 个提交，含复核修正）——
> `core/life/model.py` + `core/life/kernel.py`，64 例纯单测（模型 24 + 内核 40），
> 全套 537/537 通过；`Living/PetFace/Island/absorb` 零改动、零信号接入、零新依赖。
> G1「明确不做」逐条复核无违反。独立复核（四角度代码审查）发现 8 项（1 important +
> 7 nit）已全部处置。已合并 main（merge commit `3f5e573`），G1 标记**通过**。

**G1 明确不做**：不改 `Living / PetFace / Island / absorb` 一行；不接任何 `ctx.*` 信号；不加 timer / 线程 / 第三方依赖；不动 `island.living.*` 现有配置键（内核首期无用户可见开关，开关属 G2 产品决策）。

### G2 — 生命输入与表现适配（**通过**，2026-12-08 合并 `126d57c`）

**目的**：将现有 Living、PetFace 与新 LifeCore 接起来，但不把领域决策塞进绘制层。

**输入来源**：
- 用户主动互动：点击、拖动、吞噬、长时间未互动等。
- 环境上下文：前台应用类别、全屏状态、工作/休息时间段。
- 媒体事实：播放、暂停、曲目变化、音频活动。
- 系统事实：启动、唤醒、休眠恢复、提醒到达。
- Agent 事实：会话开始/结束/失败、工作负载变化（只在数据可信时发送）。

**表现适配**：
- PetFace：只负责将抽象行为映射为已有表情/动画，不负责决定情绪。
- Living：只负责岛体形变、染色、吸入等环境反馈，不承担人格和行为决策。
- Island/Painter：负责窗口与绘制，不直接解释领域事件。
- 新行为优先映射现有表情与形变；新增表情必须另行定义视觉规范与验收，不破坏已有表情集合。

**完成门**：
- [ ] 同一个 LifeCore 决策可被不同表现适配器消费。
- [ ] 某个表现适配器失效不影响 LifeCore 状态演化。
- [ ] 关闭生命功能后，现有浮岛基本行为仍正常。
- [ ] 每种事件均有来源、可信度、去重键、时间语义和过期策略。
- [ ] Agent 断开或未安装时生命系统仍完整运行。

**只读盘点结论（2026-12-07，已完成）**：
- **适配层落点**：`ui/life_host.py` 单模块（`LifeHost` 外壳 + 事件转换纯函数 + 表现映射表）。`ui/` 依赖 `core/` 与 `services/` 都是合法单向边（AGENTS.md §2），`core/life/` 不用改一行——LifeCore 至今无生产调用方，G2 接第一根线。
- **PetFace 可调用面（已核实 `ui/compact.py`）**：`flash(mood, duration)` 白名单 = 23 个常规表情 + `FLASH_MOODS(devour/chew/spit)` + `REST_MOODS(stretch/yawn)`；另有 `react("surprise")`。六类行为都有现成表情可映射：acknowledge→wink、curious→curious、celebrate→excited（另附 `living.bump()`）、comfort→content、rest→yawn、idle_variation→从常规池受控随机——**零新增表情绘制**。
- **装配点（已核实 `app.py`）**：构造挂在 `ctx.rest` 旁（island 之后）、接线进现有服务 connect 区、启动区 `start()`、`shutdown()` 里 `close()`、设置页 apply 闭包里 `reload()`——五处全照 RestCoach 现成模式。
- **设置页（已核实 `ui/pages/settings.py` `_living()`）**：活岛卡加一行「生命感」开关（`island.living.life.enabled`），apply 闭包补 `life_host.reload()`。
- **高频聚合原则**：音量（250ms 轮询）、封面主色（已有直连染色路径）、滚轮、clash / stocks 常规刷新一律不喂内核；`media.changed` 只取「曲目变化」转移；通知 / 邮件 8s 合并窗；PetFace 靠近节流 60s。
- **RestCoach 不收编**：它是独立产品功能（自带决策与 snooze 冷却），G2 不动它；LifeCore 的 rest 行为复用 `REST_MOODS` 白名单（`flash()` 已支持），两者不重复打扰。

**任务清单**（实现分支 `feat/life-adapters`，逐任务独立提交与验收）：

| 任务 | 范围 | 验收门 |
|---|---|---|
| T1 事件适配纯函数 | `ui/life_host.py` 前半：ctx payload → `LifeEvent` 的纯函数集（notify / mail / stock / media / agent / absorb / interaction / context 八类映射，含 kind、来源、强度与可信度口径）+ `RecentGate` 合并窗（通知邮件 8s、媒体切歌 30s、靠近 60s） | 纯单测：每类 payload→event 字段断言、合并窗节流各一例；不建 QApplication |
| T2 表现适配器 | 同模块：`BEHAVIOR_FACES` 行为→(表情, 时长) 映射表 + `apply_decision(dec, face, living)`（细边 / 收起不可见时跳过 face、celebrate 附带 `living.bump()`、单适配器异常不外抛） | 替身单测：六类行为各一例、拒绝逻辑、异常隔离；表情全在 `flash()` 白名单内（循环断言） |
| T3 LifeHost 外壳 | 持 `LifeCore(clock, seed)`、订阅八类信号、30s `QTimer` 调 `due_behaviors()`、开关 reload（关→断开订阅 + 停表 + `reset()`）、`ignored_errors` 增长时 `crash.note` 限频落盘（兑现 G1 豁免义务） | 单测：开关联动启停、信号→事件→决策→替身表现全链路（种子固定）、异常不外抛 |
| T4 装配与配置 | `app.py` 五处接线 + `DEFAULTS.island.living.life.enabled=false` + `config.example.json` + README 配置段与设置页说明 + 设置页「生命感」行 | 默认关时零开销（不订阅不询问）；compileall + 全套通过；三处配置文档一致 |
| T5 集成测试与冒烟 | life-core.md §9 集成清单（适配器可消费决策、单适配器失效核心继续、隐藏 / 细边不堆积、无 Agent 完整运行）+ 离屏探针跑通全链路 | 集成测试进 `tests/test_life_host.py`；探针验完即删 |
| T6 验收审查 | 对照本节完成门逐条核；同步 README（有什么 / 设置页 / 常见问题）、AGENTS.md（模块清单 ui/ 行、§5.1 接线表）、PROJECT.md（模块表） | 完成门全勾，文档一致 |

依赖顺序：T1 → T2 → T3 → T4 → T5 → T6。

**G2 明确不做**：不改 `core/life/` 内核一行（实施中发现缺口，按 life-core.md 使用规则先提证据改规范再动）；不动 `RestCoach`；不新增表情绘制（六类行为全用现有表情）；不新增页面；除 LifeHost 自身的 30s 询问 timer 外不加任何线程 / 定时器 / 第三方依赖；**默认关**——用户不开就零行为、零开销。

> **2026-12-08 实施结果**：T1–T6 已全部完成于 `feat/life-adapters` 分支（9 个提交）——
>
> - T1 事件适配（22 例）+ T2 表现适配（10 例）+ T3 宿主外壳（16 例）+ T5 集成加固（5 例），`test_life_host` 共 53 例；内核修订补 1 例（`test_life_kernel` 40→41），全套 **591/591**。
> - **内核修订（按「明确不做」的例外程序走了规范先行）**：life-core.md §6 原表与 §5 优先级表自相矛盾（系统整类零影响 vs 「重要系统/提醒 = 优先级 2」），已按使用规则修订规范（系统拆「提醒 / 生命周期」两行 + 备案）再改内核两行映射——通知 / 邮件 / 行情告警才有拆解承诺的「轻回应」。
> - 与拆解的差异（均已备案）：① 关开关只停表不断订阅、不 `reset()` 内核（槽内 `enabled()` 门 + 惰性衰减，恢复开关状态连续）；② 邮件事实只走 `mailcheck.new_mail` 一条路（notify.notified 里跳过 `kind=mail` 与 `silent`，防同邮件双喂）；③ 新增 GATE_ABSORB_S / GATE_AGENT_S 合并窗；④ 暂停事件不清曲目身份（恢复同曲不算切歌）；⑤ `apply_decision` 拆 living/face 两段独立 try（规范 §8 单适配器隔离，T5 审查发现共用 try 会互相拖累）；⑥ 事件槽加 payload 空值守卫。
> - T5「离屏探针」以 `PetFaceWhitelistTests` + `RealPipelineTests`（真内核→真 PetFace 离屏全链路）落地，无需一次性脚本。
> - **2026-12-08 追加（用户回归反馈）**：播放音乐时收起态显示播放条，表情演在看不见的形象视图上。补 `CompactView.peek_pet`「表情时刻」——临时借形象视图演完回原视图（字幕同款思路，无新增定时器）；LifeHost 在表情演出后按决策时长 +1s 调它。已在形象视图 / 展开态不借，中途滚轮转走不拉回。6 例新增（全仓 **597/597**，`test_life_host` 59）。
> - T4 后、T5 后与表情时刻后各重启真机一次，三条判据均过；文档同步（README 配置表与活岛段 / AGENTS.md ui 行 + §2.3 + §5.1 + 基线 / PROJECT.md 模块表 + 测试表）完成。
> - 用户真机回归确认（2026-12-08），已合并 main（merge `126d57c`），阶段标记**通过**。
> - **G2.1 收尾（2026-12-08，用户交办）**：①RecentGate 语义合并键——从类别级改为「类别+个体」，修正多只股票同窗告警互吞、不同应用通知互吞；②表现适配器异常独立限频诊断（每侧每分钟一条 `crash.warn`）；③开关关闭即清状态（内核复位、合并窗与曲目身份丢弃），重开干净新生；④回归测试 5 例（`test_life_host` 64，全套 **602/602**）。

### G2.2 — 元气可爱型生命表现与消息协同（**通过（2026-12-08）**）

**产品选择（2026-12-08 用户确认）**：A1 元气可爱型；主动互动频率中等。

**目的**：让 EmotionState 真正参与表现决策，加入低频、可中断的自主行为，并解决消息提示与表情争夺同一视觉时刻的问题。普通单条消息默认采用「生命先察觉 → 轻微牵引/伸展 → 把消息卡片从生命附近拉出并展开 → 用户阅读/操作 → 自然收束」的 Life Leads 体验。

**核心设计要求**：
- 情绪连续调制表情候选、强度、动作节奏和持续时间；不把单个情绪值硬编码成固定表情。
- A1 默认人格倾向：sociability 0.75、curiosity 0.80、calmness 0.45、playfulness 0.70（T0 已核实：内核四字段同名存在、默认全 0.5；建议 LifeHost 构造处传参覆盖，不改内核默认）。
- 自主行为中等频率、低开销、有冷却、可复现、可中断；不增加高频轮询或常驻线程。
- 消息动画不放进 LifeCore；消息正文不进入 LifeEvent。消息控制职责协调生命表现与现有消息卡片。
- 重要消息、宠物不可见、用户忙碌、减少动态效果或生命开关关闭时，消息必须直显或回退原有提示路径。
- 多条消息合并，不能逐条连播；动画中断不能丢消息或破坏点击命中。
- 五套主题、隐私脱敏、现有消息操作、窗口几何和动画生命周期必须兼容。

**任务包**（详见 docs/tasks/G2.2-life-expression.md）：
1. T0 现有能力与消息链路只读盘点（**已完成 2026-12-08**，报告：`docs/tasks/G2.2-T0-inventory.md`；遮挡根因坐实：activity 气泡与宠物脸同窗同内容区、mode() 优先级互斥，非窗口层级问题；缺口 D1–D4 见报告 §5）。
2. T1 情绪到表现适配（**已完成 2026-12-08**：`docs/tasks/G2.2-T1-emotion-map.md`）。
3. T2 自主行为调度（**已完成 2026-12-08**：`docs/tasks/G2.2-T2-autonomous.md`；life-core.md §5 修订为按类节奏窗）。
4. T3 消息协同与「把消息拉出来」过渡动效（**已完成 2026-12-08**：`docs/tasks/G2.2-T3-leads.md`；含真机反馈修订：气泡脸放大、播放条察觉期 0.5s、系统提醒交互感表情池）。
5. T4 表情/互动增补与 A1 人格整合（**已完成 2026-12-08**：`docs/tasks/G2.2-T4-expression-personality.md`；P0 零新增、补 P1 eager/down 两脸，A1 人格在 LifeHost 构造处覆盖、内核默认不动）。
6. T5 全面自动化、真机、主题、性能与交接验收（**自动化门 + 性能六项已过 2026-12-08**：`docs/tasks/G2.2-T5-acceptance.md`——静态气泡帧请求省 ~80%、paint 无 >33ms 尖峰、100 条合并内存平坦、10 套主题渲染过；待真机 12 场景用户确认）。

**依赖顺序**：T0 → T1 → T2 → T3 → T4 → T5。G2.2 不实施 Agent Hub 或生命 × Agent 深度协作。

**完成门**：
- 同一事件在不同情绪背景下产生可感知的不同表达。
- 自主行为有节奏、有冷却、可中断，隐藏时不堆积。
- 普通消息可被用户看见生命先反应并把卡片拉出；重要消息直显；多消息合并；任意中断均安全回退。
- 原有消息操作与隐私规则不变，五套主题通过。
- 自动化、真机和性能验收通过；合并 main 后标记通过。

**阶段边界**：G2.2 完成后进入原计划 G3。G3 的 Claude Code、DeepSeek Harness 优先级、Provider 契约和插件化目标均不改变。

### G3 — Agent Hub 与 Provider 插件化

**目的**：从现有 Claude Code / DeepSeek Harness 本地只读采集，演进为可插拔工作中枢，而不是把 Provider 特例散落在页面。

**工作包**：
1. G3.1 复核现有 `services/agent/model.py`、`providers.py`、`service.py`、`watch.py` 与页面边界，更新现状基线（**已完成 2026-12-08**：`docs/tasks/G3.1-baseline.md`；顺带修正 AGENTS.md 文档漂移）。
2. G3.2 定义 Provider manifest / identity / capabilities / health / lifecycle 契约（**已完成 2026-12-08**：`docs/tasks/G3.2-contract.md`——`BaseProvider` manifest + `events`/`is_running` hook，页面经 `service.provider_meta()` 取，不 import providers）。
3. G3.3 把现有 Claude 与 DSH 适配为契约实现，不能为了统一而丢失各自状态语义（**已完成**：turn_done / 在跑口径迁入 hook，逐字段保真，8 例语义测试钉住）。
4. G3.4 定义启用、禁用、初始化、刷新、关闭、故障隔离和配置迁移（**已完成**：缓存键从注册表派生、未知/未装 id 优雅跳过、`agent.enabled` 用户自管不自动扩）。
5. G3.5 增加第三 Provider 的验证样例，以证明接口不是为两家硬编码（**已完成**：`CursorProvider` 双布局——新版读 `Cursor/User/globalStorage/conversation-search.db` 清单 + `~/.cursor/projects/*/agent-transcripts/` 正文 JSONL，旧版 `workspaceStorage/*/state.vscdb` key 发现式保留；turn_done / is_running 升级为真信号（正文 `turn_ended` 行），真机对拍完成，见 `docs/tasks/G3.2-contract.md` §7）。
6. G3.6 定义插件信任模型：首期只允许内置或用户明确安装的本地 Provider；不自动执行未知代码，不自动联网发现或下载插件（**已完成 2026-12-08 用户拍板**：首期只内置，`data/plugins` 第三方 .py 不支持，推 G4+）。
7. 收尾验收（**已完成 2026-12-08**）：真机对拍发现新版 Cursor 换存储布局后重写解析器；`agent.enabled` 默认补入 cursor（CONFIG_VERSION 4→5 迁移）；Agent 页筛选胶囊补第四枚 Cursor（写死三元组漏加）；守望事件落 crash 日志。用户真机确认：胶囊 / 列表 / 收起态「说完了」气泡全部通过。

**完成门**：
- [x] Provider 可独立启停与报告健康状态。（`agent.enabled` 白名单 + manifest；CONFIG_VERSION 5 迁移）
- [x] 一个 Provider 异常不阻断其他 Provider 和主 UI。（单库失败只记 `failed_paths`，整轮不炸；probe/scan 异常兜底）
- [x] 页面只消费统一模型，不读取 Provider 私有文件。（页面经 `AgentService.provider_meta()` 间接取，不 import providers）
- [x] 缺失字段保持 unknown/None，不伪造 0 或猜测状态。（Cursor 无 token 不估、无创建时间置 0、占位会话跳过）
- [x] 本地文件读取白名单、隐私边界和性能预算有测试保护。（678/678，providers 92 例含白名单/只读/缓存）
- [x] 新增 Provider 不需要修改页面核心布局或其他 Provider 代码。（契约测试第 4 家自动穷举；页面仅筛选胶囊一行需跟随——已备案为已知代价，G4+ 评估从 manifest 派生）

### G4 — 生命与 Agent 协作

**目的**：让生命系统能感知工作节奏，但仍保有独立人格和自主判断。

**规则**：
- Agent Hub 只发布事实事件，不发“开心”“难过”“显示某表情”等表现指令。
- LifeCore 可以忽略、合并、延迟或降权 Agent 事件。
- 同一会话高频 token / 文件变动不得逐条驱动宠物；必须先聚合为低频、有语义的活动摘要。
- 事件需要来源、时间戳、强度/置信度、会话标识（必要时匿名化）和过期时间。
- 用户可以关闭 Agent 对生命系统的影响；关闭后 Agent Hub 本身继续工作。
- 工作失败不能自动映射为宠物负面情绪；只可作为一个上下文事实，由 LifeCore 自行判断。

**完成门**：
- [x] Agent Hub 与 LifeCore 可分别关闭、重启和测试。（`agent.enabled` 白名单与 `life.enabled` / `agent_influence` 开关门，启停与复位有测试钉住）
- [x] Agent 数据源停止时 LifeCore 不冻结。（内核独立运行，「无 Agent 完整运行」有测试）
- [x] 高频输入经过合并、节流和去重。（RecentGate 语义键 10s 窗带会话 + AgentRhythm 会话分账、一波至多一条）
- [x] 无直接 UI / 表情调用跨越领域边界。（watch 只发 payload，LifeHost 转译，内核零 UI 依赖）
- [x] 用户可独立控制联动开关和强度。（`agent_influence` 开关 + `agent_strength` 滑杆 0~1，逐事件现读即时生效）
- [x] 联动不改变五套主题与既有 Agent 页面功能。（页面与主题零改动；709/709）

### G5 — 交互与视觉成熟

**目的**：让数字生命更有辨识度与丰富度，但不靠堆特效或增加持续计算换取“生命感”。

**进度（2026-12-08，已通过）**：
- G5.0 只读盘点完成：`docs/tasks/G5.0-inventory.md`（表情全量清单、互动入口
  矩阵、完成门对照；缺口 D1–D5 用户拍板——D1 加点击回应、D2 靠近换脸 6s
  节流、D3 保持品牌粉、D4 双脸保持独立）。
- T1 表情体系成文完成：`docs/架构/expression-matrix.md`（优先级过渡链、
  行为×情绪候选矩阵、时长调制、调度冷却、主题边界）。
- T2 互动反馈完成（commit `490dd65`）：poke 点击回应全链路 +
  `NEAR_MOOD_GAP_S` 节流。
- T4/T5 真机回归与验收完成：五套主题 / DPI / 多屏 / 细边 + 观感用户确认；
  完成门五项全勾，备案 `docs/tasks/G5.1-acceptance.md`；709/709。

**设计范围**：
- 表情体系：现有表情盘点、情绪/行为映射矩阵、表情组合与过渡规则。
- 自主行为：低频、上下文适配、有冷却；避免频繁抢占用户注意力。
- 互动反馈：鼠标靠近、点击、拖拽、吞噬、长时间未互动等；优先复用现有交互入口。
- 视觉状态：PetFace 表情、Living 形变、收起态与展开态的统一语义。
- 无障碍：不能只用颜色或形变表达重要信息。
- 主题：所有色彩从现有主题系统获取；不得新增第六套主题或硬编码独立色板。

**完成门**：
- [x] 每个新增行为有触发条件、冷却、结束条件和取消规则。（poke / 靠近节流全链有测试钉住，见 `docs/tasks/G5.1-acceptance.md` 表 1）
- [x] 不打断用户输入、拖动和窗口交互。（poke 事件 ignore 透传、拖动路径不触发；真机确认）
- [x] 静置时行为频率可控，且不产生高频刷新。（复用既有节奏窗与 busy 门，零新增定时器线程）
- [x] 动画被隐藏或暂停时能正确恢复，不积累过期行为。（细边不排队 + 内核 TTL 过滤，有测试）
- [x] 五套主题、DPI、多屏和细边场景通过真机检查。（用户 2026-12-08 确认）

### G6 — 性能、稳定性与可维护性

**目的**：用可复现数据证明新增能力没有破坏轻量属性。

**必须测量**：
- 启动耗时、首次打开耗时、稳态 CPU、工作集/私有内存、线程/句柄。
- Inactive / Low / Normal / Interactive 动画状态的刷新频率和 CPU。
- Provider 数量增长时的扫描耗时、文件数、缓存规模和内存。
- LifeCore 空闲状态成本、事件处理成本和决策频率。
- 关闭 / 隐藏 / 休眠 / 恢复时的任务、timer、线程与句柄释放。
- 长时间运行内存趋势与异常日志。

**完成门**：
- [x] 测试环境、硬件、系统版本、采样时间和统计口径完整。
- [ ] 对比 G0 基线，解释每项显著回归。
- [ ] 至少 30 分钟静置与 24 小时长稳测试。
- [ ] 连续启停、异常注入和 Provider 不可用场景通过。
- [ ] 性能不达标时先定位来源，不以降级功能掩盖问题。

> 进度（2026-12-08，G6.0 T0）：口径定稿完成，落 `docs/tasks/G6.0-baseline.md`——**收起静置 3×60 s 空闲门控实测**（单核 ~11% ≈ 总量 0.67~0.83%，与 G2.2 T5 锚点 1.14% 总量对平无回归；线程 42~45 / 句柄 1836~1896 / WS ~198 MB；启动 3427~4048 ms）。方法论教训入档：宿主窗口固定 900×720 物理，**窗口矩形 ≠ 岛状态**，状态判定用 `PrintWindow` 抓内容。构成归因（主循环 30Hz 常转 + 轮询群）待进程内插桩。设置页重构（左栏十组 + 跨组搜索）与 ScrollArea 弹簧滚轮在 main（`075f9cd` / `f1906ce`），补测 709/709 + 离屏探针 21 项行为断言全过；自动化测试补齐见 `tests/test_settings_page.py`（本轮已补）。
>
> 进度（2026-12-08，跳帧实施）：§6.3-① 脏标记跳帧落地（`AMBIENT_MS=100` 心跳档 + `_frame_due()`，玻璃淡化归常态档）——**展开静置 36.9~40.3 → 2.86 单核（14 倍）**、收起静置安静段 ~11 → 3-4（地板 0.0）；收起静置「30s 高档」归因为 G2.2 表情时刻借形象视图（功能成本非回归）；724→727；真机目检渲染一致。详见 `docs/tasks/G6.0-baseline.md` §6.4。剩余：跳帧观感真机确认、交互/隐藏手测、启动 p95、PetWidget 16ms、长稳（用户裁定延后）。

### G7 — 发布与长期演进

每个可发布阶段必须完成：
- 测试质量门、真机回归、配置迁移检查、CHANGELOG、README/文档同步。
- 记录已知限制、性能数据、回滚方案和兼容性影响。
- 文档状态与实际 main 分支一致。
- 不把未合并分支、开发者口头报告或预估性能写成已验收事实。

## 5. 并行规则

允许并行：
- 生命系统规范与 Agent Provider 现状审查可并行（只读/文档阶段）。
- G3 Provider 契约设计可与 G1 纯核心单元测试设计并行，但实现合入仍遵守依赖门。
- 文档、测试方案、测量脚本设计可提前进行。

禁止并行：
- G1 核心模型未稳定前，不做 Agent→情绪的实际联动。
- G2 表现适配未通过前，不新增大量自主表情行为。
- G2.2 消息协同未通过前，不将消息牵引动画视为默认消息送达路径；原有消息提示必须始终可回退。
- Provider 生命周期未定义前，不做第三方插件市场或自动下载执行。
- 性能基线未建立前，不宣称“优化完成”。

## 6. 每个开发任务的固定模板

每项任务必须在开始前写明：

- **任务 ID / 所属阶段**：
- **目标与非目标**：
- **源码现状证据**：文件、类/函数、调用链；禁止把推测当现状。
- **允许修改范围**：
- **禁止修改范围**：
- **接口 / 数据契约**：
- **生命周期与故障隔离**：
- **性能影响假设**：
- **测试计划**：单元、集成、真机、长稳。
- **完成定义**：
- **回滚方式**：
- **文档更新点**：

PR / 提交说明必须报告实际测试结果和环境。若未执行，明确写“未执行”，不得填猜测数字。

## 7. 阶段状态与变更记录

状态只能使用：
- `未开始`：尚未启动。
- `设计中`：规范或任务拆解正在进行。
- `开发中`：有明确负责人和开发分支。
- `待验收`：代码已推送，等待独立复核。
- `通过`：源码、测试和必要真机验收均满足退出条件。
- `阻塞`：有明确阻塞原因和解除条件。

更新状态时必须同时记录日期、分支、commit、证据和未完成项。禁止仅凭对话记忆改变状态。

| 日期 | 阶段 | 变更 | 证据 |
|---|---|---|---|
| 2026-12-07 | G0 | `feat/anim-lifecycle` 定点源码复核通过；等待合并 main 和合并后回归 | 远程分支 4 commits ahead；7 个文件变更；三个目标文件已复核 |
| 2026-12-07 | G0 | 合并 main、完整测试复核、真机回归确认，阶段标记**通过** | merge `3d85b01`；473/473（36.2s，本机 `.venv`）；用户真机确认 |
| 2026-12-07 | G1 | 只读盘点与任务拆解完成（T1–T6，见 G1 节任务清单）；等待用户确认后开 `feat/lifecore` | `ui/living.py`、`ui/rest.py`、`services/agent/watch.py`、`core/plugin.py`、`core/config.py` 五处接口已核实 |
| 2026-12-07 | G1 | T1–T6 实施完成；内核 63 例纯单测 + 全包 AST 纯净审计通过，全套 536/536 | `feat/lifecore` 5 个提交；`core/life/` 两模块零 Qt/ctypes/网络/floatisle 依赖 |
| 2026-12-07 | G1 | 独立代码复核 8 项全处置（due_behaviors 冷却、事务回滚、rng 复位等），合并 main，标记**通过** | merge `3f5e573`；64 例单测；全套 537/537（36s，本机 `.venv`） |
| 2026-12-07 | G2 | 只读盘点与任务拆解完成（T1–T6，见 G2 节）；落点 `ui/life_host.py` 单文件；用户确认后开 `feat/life-adapters` | app.py 五处装配点、PetFace flash 白名单、RestCoach 装配模式已核实 |
| 2026-12-08 | G2 | T1–T6 实施完成（含 life-core.md §6 规范修订 + 内核两行映射先行）；`test_life_host` 53 例 + 内核 41 例；全套 591/591（36s）；真机重启三判据过；文档四处同步 | `feat/life-adapters` 9 个提交 |
| 2026-12-08 | G2 | 用户回归发现播放时表情不可见；补 CompactView.peek_pet「表情时刻」（借形象视图演完即还，无新增定时器）；全套 597/597（`test_life_host` 59）；真机重启三判据过 | 追加 1 提交；继续等用户回归 |
| 2026-12-08 | G2 | 用户真机回归确认（表情时刻生效、节奏可接受）；合并 main，标记**通过** | merge `126d57c`；合并后复核 597/597（36s，本机 `.venv`） |
| 2026-12-08 | G2 | G2.1 收尾：语义合并键（按应用/账号/代码/提供方分键，修多只同告警互吞）、表现异常独立限频诊断、开关关闭即复位；全套 602/602；真机重启三判据过 | `54c62fb`；test_life_host 64 例 |
| 2026-12-08 | G2.2 | 用户确认 A1 元气可爱型、中等主动性；新增情绪表现、自主行为、消息牵引呈现规范与任务书；G3 原计划保留 | `docs/架构/life-expression.md`；`docs/tasks/G2.2-life-expression.md` |
| 2026-12-08 | G2.2 | T0 只读盘点完成：遮挡根因（activity 气泡与脸同窗互斥绘制，非 z-order）、九问全证据、能力矩阵、T1–T4 落点与性能基线方案；4 处设计缺口（D1 重要消息无判据、D2 无减少动效开关、D3 present 帧率、D4 文档漂移）待确认后进 T1 | `docs/tasks/G2.2-T0-inventory.md` |
| 2026-12-08 | G2.2 | 用户确认缺口处置：D1 首版不做紧急通道（全部走 Life Leads）、D2 新增 `island.living.life.reduce_motion`（T3 实施时落配置三处）；T1 情绪调制完成：`expression_for` 候选池加权（中性回归 G2 基准、效价门控、时长调制夹紧 [0.6,3.2]s、种子全链可复现）、候选全在 flash 白名单（225 情绪角落离屏校验）、离屏抽样表 + 28 表情拼图目检；全套 **616/616**（`test_life_host` 78）；真机重启三判据过 | `feat/life-expression` 分支；`docs/tasks/G2.2-T1-emotion-map.md` |
| 2026-12-08 | G2.2 | T2 自主行为调度完成：**先修订 life-core.md §5**（全局间隔改按类节奏窗：好奇 30–90s / 放松 2–5min / 调皮 3–8min，人格概率门分档），内核 `AUTONOMOUS_WINDOWS_S` 按类计时、首问排班不出场、一次最多一决策、最欠账先出、事件-询问共用同类冷却；REST 档从休眠启用；待机池加顽皮加权；10h 模拟频率钉子；全套 **620/620**（内核 44 / 宿主 79） | `docs/tasks/G2.2-T2-autonomous.md`；`docs/架构/life-core.md` §5 修订 |
| 2026-12-08 | G2.2 | T3 消息协同（Life Leads）完成：NOTICE 0.2s 借视图先演脸 → 尺寸弹簧拉出 + 小脸进气泡 + 标题滑入 → PRESENT 脸陪伴（消息不盖脸红线）→ 过期一次性补帧回原视图；MERGED 计数不连播（普通气泡/音量条行为不变）；静态气泡入场后释放帧（D3）；D2 落地 `island.living.life.reduce_motion`（配置四处）；直显降级链全覆盖；全套 **637/637**（`test_life_leads` 17） | `docs/tasks/G2.2-T3-leads.md`；真机观感验收留给 T5 |
| 2026-12-08 | G4 | G4.1 只读盘点完成（五规则对照矩阵 R1R2 满足 · R3R4 部分缺 · R5 缺，缺口 D1–D3 用户拍板：节奏摘要聚合 / 匿名哈希+30s 过期 / 设置页独立开关） | `docs/tasks/G4.1-baseline.md`；分支 `feat/g4-life-agent` 已建 |
| 2026-12-08 | G4 | G4.2 实施完成：`AgentRhythm` 按提供方聚合（20min 窗 3 轮达标一波至多一条）、watch payload 匿名会话哈希 + `evt_agent` 30s 过期（R4）、`island.living.life.agent_influence` 独立开关（R5，关=清节奏账，守望气泡照常）；全套 691/691 | `docs/tasks/G4.2-rhythm.md`；commit `811620c` |
| 2026-12-08 | G4 | 用户反馈三轮修正：①设置页子开关随父显隐；②直显气泡期间表情不可见（pet 视图 peek 空转 + mode() 压制）→ 脚站气泡图标位陪演；③脸与气泡各跑各的计时中途闪退 → 联动陪完整场一起退场；全套 **694/694**；等真机验收后收尾合并 | commits `d23c611` `bc46acb` `51d78ee`；AGENTS.md 基线同步 |
| 2026-12-08 | G4 | 完成门补件「影响强度」滑杆：`island.living.life.agent_strength`（0~1，1=默认观感零变化，0=安静+清节奏账）；设置页滑杆行随「Agent 事件影响」显隐，拖完下一事件即生效；全套 **698/698**（test_life_host 104） | commit `129b5ca`；G4 真机验收仍待用户 |
| 2026-12-08 | G5 | G5 开工（分支 `feat/g5-interaction`）：G5.0 只读盘点完成（表情全量清单 / 互动入口矩阵 / 装饰色硬编码 / 完成门对照，缺口 D1–D5）；用户拍板：D1 加点击回应、D2 靠近换脸加 6s 节流、D3 保持品牌粉、D4 双脸保持独立；T2 实施完成（poke 全链路 + NEAR_MOOD_GAP_S）；全套 **704/704** | `docs/tasks/G5.0-inventory.md` |
| 2026-12-08 | G4 | 复审修订（用户指出两问题）：①节奏按「提供方+会话」分账（observe 加 session 参数，三会话各一轮 ≠ 持续工作；原始事件合并键同带会话，摘要 context 带会话）；②匿名升级本机密钥 HMAC-SHA256 前 16 位（64-bit，`data/agent_anon.key` 首次自动生成，跨重启稳定，无密钥不可离线撞哈希）；全套 **709/709**（life_host 109 / agent_watch 14） | G4.2-rhythm.md §0 修订记录 |
| 2026-12-08 | G4 | 用户真机验收**通过**（节奏摘要 / 开关与强度滑杆 / 气泡表情陪伴 / 两处复审修订）；合并 main，标记**通过**；G5 前段（G5.0 盘点 / T1 表情文档 / T2 互动反馈）随同一线合入 main | merge `718f8c5`（`feat/g5-interaction`）；`feat/g4-life-agent` 分支已删 |
| 2026-12-08 | G5 | 用户真机确认**通过**（五套主题 / DPI / 多屏 / 细边 + 点击回应 / 靠近节流 / 表情观感）；完成门五项勾选，标记**通过**；验收备案 `docs/tasks/G5.1-acceptance.md`；全套 **709/709** | `feat/g5-interaction`（T0–T2 已在 main）；分支转入 G6 |
| 2026-12-08 | G6 | G6.0 T0：测量口径定稿（单核 CPU 口径 / 四场景判定 / 启动与台账口径）+ 首批快照（启动 4048 ms，展开态稳态 ~11% 单核 @ `blur_fps=60`，WS ~265 MB，线程 42 / 句柄 1836，重启判定全过）；设置页重构审读通过（探针 21 项全过，测试补齐列 G6 首项） | `feat/g6-perf`（`docs/tasks/G6.0-baseline.md`；main 已同步设置页重构） |
| 2026-12-08 | G6 | §6.3-① 脏标记跳帧实施：`AMBIENT_MS=100` 常态档 + `_frame_due()` 装在 `update(dirty)`（T1 插桩定位的唯一重绘入口），玻璃淡化归常态档；展开静置 **39%→2.86 单核**、收起安静段 **11%→3-4**；「30s 高档」归因 G2.2 表情时刻借 pet 视图（功能成本）；724→727，真机目检一致 | `feat/g6-perf`（G6.0-baseline.md §6.4）；待用户观感确认 |
| 2026-12-08 | G6 | 视觉二连改（用户裁定）：① 删边缘游走流光换底边渐变呼吸光带；② 光带颜色跟主题（8 档内置各带 `glow`，浅色板饱和色解白光不可见）+ 自定义档默认跟渐变、设置页「呼吸灯光」行可改（`theme.glow()` API）；727→737，离屏 9 档 + 真机胭脂档验证 | `feat/g6-perf`（G6.0-baseline.md §6.5）；待用户观感确认 |

---

**最终原则**：路线图帮助项目持续前进，但不凌驾于源码事实。任何接手者都必须先确认当前分支和代码，再按阶段门推进；不能因为本文写了目标，就声称功能已经存在。
