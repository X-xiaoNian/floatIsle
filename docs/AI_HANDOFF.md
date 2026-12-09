# floatIsle AI / 开发者交接入口

**最后更新**：2026-12-09（P5 依赖声明与检查 · 验收通过，含复审修正与一条已知限制备案）
**用途**：任何新 AI、新会话或新开发者接手时，先读本文，再按顺序读取项目文档。本文只记录已核实状态；不要把对话历史当作唯一事实来源。

## 1. 接手必读顺序

1. `docs/AI_HANDOFF.md`（本文）：当前状态、边界和下一步。
2. `docs/ROADMAP.md`：全阶段目标、依赖与验收门。
3. `docs/PROJECT.md`：项目结构、分支、质量门、维护约定。
4. `docs/架构/overview.md`：六项核心架构原则与模块边界。
5. 当前工作对应的专项规范：
   - 动画：`docs/架构/performance-animation.md`
   - 数字生命内核：`docs/架构/life-core.md`
   - G2.2 表现与消息协同：`docs/架构/life-expression.md`、`docs/tasks/G2.2-life-expression.md`
   - Agent：`docs/架构/agent-provider-architecture.md`
   - Living Island 既有交互：`docs/需求/living-island.md`

如文档互相冲突，先列出冲突和源码证据，不能自行挑选方便的一份。

## 2. 项目协作边界

用户负责产品选择与最终决策。AI 的默认职责：
- 产品方向、设计规范、架构把关、任务拆分、只读源码审查、验收与文档维护。
- 不直接修改生产代码、不提交代码实现、不替代实际开发人员。
- 用户明确授权的 Markdown 设计规范、路线图、索引和交接文档可以直接写入 GitHub。
- 不因用户说“继续”就把它理解为修改代码授权。
- 不要求用户重复粘贴已在仓库中的源码；通过 GitHub 只读工具定点读取。
- 每次审查小范围进行，先取差异和目标文件，不无目的全文扫描。

## 3. 六项硬约束

1. 数字生命独立于 Agent。
2. Provider 通过 Adapter 接入。
3. 事件驱动优先。
4. 动画按需运行。
5. 兼容现有功能与五套预设主题。
6. 所有模块可独立失效。

性能轻量、隐私本地优先、渐进迁移同样是项目约束。具体定义见总体架构规范。

## 4. 当前已核实状态

### 已存在的规范
- `docs/架构/overview.md`：总体架构规范 v1.0。
- `docs/架构/performance-animation.md`：性能与动画生命周期规范 v1.0。
- `docs/需求/living-island.md`：既有 Living Island 功能规划与完成记录。
- `docs/架构/agent-provider-architecture.md`：Claude Code / DeepSeek Harness Agent 页面与 Provider 架构设计。
- `docs/架构/agent-refactor-audit.md`：Agent 重构前期源码审查。

### G0 动画生命周期阶段 —— **通过（2026-12-07）**
- 分支 `feat/anim-lifecycle` 已合并 main（merge commit `3d85b01`），合并后分支已删除。
- 完整测试于 2026-12-07 在本机复核：**473/473 通过，36.2s**（Windows 11，`.venv` Python 3.12.10 + PySide6 6.12.0）。
- 真机回归（收起/展开、形象/时钟、细边、吞噬、媒体、拖动吸附）由用户 2026-12-07 确认无问题。
- 未完成项：`PetWidget` 固定 16ms 更新保留为后续测量项，进 G6 测量清单，不阻断任何阶段。

### 后续阶段
- G1 LifeCore 核心内核 —— **通过（2026-12-07）**：T1–T6 + 复核修正已合并 main（merge commit `3f5e573`）；`core/life/` 两模块 64 例纯单测，全套 **537/537**（36s，Windows 11 本机 `.venv`）；八项复核发现全部处置（1 项 important：`due_behaviors` 补齐同类冷却）。内核不接 UI、不动现有功能，无需真机回归。
- G2 生命输入与表现适配 —— **通过（2026-12-08）**：T1–T6 已合并 main（merge commit `126d57c`）；`ui/life_host.py` 适配层 59 例 + 内核 41 例，全套 **597/597**（36s，本机 `.venv`）；真机回归（生命感开：切歌眨眼 / 表情时刻借视图、关：彻底安静）由用户 2026-12-08 确认。实施中按使用规则修订了 life-core.md §6（系统来源拆「提醒 / 生命周期」，内核两行映射跟上）；差异备案见 ROADMAP G2 实施结果。功能默认关（`island.living.life.enabled`）。**G2.1 收尾已完成**（`54c62fb`，2026-12-08）：RecentGate 语义合并键（按应用/账号/代码/提供方分键）、表现适配器异常独立限频诊断、开关关闭即复位（重开干净新生）；全套 **602/602**（`test_life_host` 64）。
- G2.2 元气可爱型生命表现与消息协同 —— **通过（2026-12-08，merge `c4d83bb`，分支已删）**。T0 报告 `docs/tasks/G2.2-T0-inventory.md`；T1 `docs/tasks/G2.2-T1-emotion-map.md`（表情与时长按内核快照加权，中性回归 G2 基准）；T2 `docs/tasks/G2.2-T2-autonomous.md`（life-core.md §5 修订为按类节奏窗：好奇 30–90s / 放松 2–5min / 调皮 3–8min，首问排班、一次一决策、事件-询问共用冷却）；T3 `docs/tasks/G2.2-T3-leads.md`（察觉→拉出→合并→直显降级全链；真机反馈修订：气泡脸放大留呼吸、播放条来源察觉期 0.5s、系统提醒改用交互感表情池）；T4 `docs/tasks/G2.2-T4-expression-personality.md`（P0 全覆盖零新增、补 P1 eager/down 两脸，A1 人格 `A1_PERSONALITY` 在 LifeHost 构造处覆盖、内核默认不动、传参可校准）；T5 `docs/tasks/G2.2-T5-acceptance.md`（**643/643 + 性能六项全过**：静态气泡帧请求省 ~80%、paint 无 >33ms 尖峰、100 条 MERGED 内存平坦、真机空闲 CPU 1.14%；**真机 12 场景由用户确认通过**）。功能默认开到 A1 人格（`island.living.life.enabled` 用户已开，`reduce_motion` 关）。遗留：表情/动效观感调优进 G5；`PetFace` 16ms 测量项进 G6。
- G3 Agent Hub / Provider 插件化深化 —— **通过（2026-12-08，merge `1f17176`，分支已删）**。契约：`BaseProvider` manifest（id/name/label/can_open/token_source）+ `events`/`is_running` 行为 hook，页面经 `service.provider_meta()` 间接取（不 import providers）；watch 只编排不分支；`CursorProvider` 双布局（新版 `conversation-search.db` 清单 + `~/.cursor/projects` 正文 JSONL，turn 语义来自正文 `turn_ended` 行；旧版 `workspaceStorage` key 发现式保留），真机对拍完成；`agent.enabled` 默认补 cursor（CONFIG_VERSION 5 迁移）；Agent 页筛选胶囊四枚（写死三元组漏加第四枚的教训：**新 Provider 进 manifest 后页面胶囊那一行仍要跟**）；守望事件落 crash 日志。信任模型首期只内置（用户拍板）。全套 **678/678**（providers 92 / page 77）。用户真机确认：胶囊 / 列表 / 收起态「说完了」气泡。任务文档：`docs/tasks/G3.1-baseline.md`、`docs/tasks/G3.2-contract.md`（§7 真机对拍）。
- G4 生命 × Agent 协作 —— **通过（2026-12-08，merge `718f8c5`，`feat/g4-life-agent` 分支已删）**。交付：工作节奏摘要 `AgentRhythm`（20min 窗 ≥3 轮「持续工作」一波至多一条，**按「提供方+会话」分账**——复审修正：三会话各一轮不算持续工作）；事件信封 R4（会话匿名 = 本机密钥 HMAC-SHA256 前 16 位 64-bit，密钥落 `data/agent_anon.key` 跨重启稳定——复审修正：原 sha1[:8] 32-bit 无密钥；30s 过期）；独立开关 R5 `agent_influence` + 强度滑杆 `agent_strength`（0~1，逐事件现读）；原始事件合并键带会话；`island.living.life.*` 三新键 deep-merge 免迁移。随同一线合入 G5 前段（见下）。全套 **709/709**（life_host 109 / agent_watch 14）。用户真机验收确认（含三轮反馈修正：设置页子开关随父显隐、直显气泡脸陪伴与联动退场、滑杆 setText float 污染修复）。任务文档：`docs/tasks/G4.1-baseline.md`、`docs/tasks/G4.2-rhythm.md`（§0 复审修订）。
- G5 交互与视觉成熟 —— **通过（2026-12-08）**。G5.0 只读盘点（`docs/tasks/G5.0-inventory.md`，D1–D5 用户拍板：点击回应 / 靠近换脸 6s 节流 / 保持品牌粉 / 双脸保持独立）；T1 表情体系成文（`docs/架构/expression-matrix.md`）；T2 互动反馈（poke 点击回应全链路 + `NEAR_MOOD_GAP_S`，随 G4 线 merge `718f8c5` 在 main）；T4/T5 真机回归与验收通过（`docs/tasks/G5.1-acceptance.md`：完成门五项对照 + 拍板备案 + G6 遗留清单）。全套 **709/709**。用户真机确认（2026-12-08）。
- G6 性能、稳定性与可维护性 —— **通过（2026-12-09，merge `392e1d1`，`feat/g6-perf` 分支已删；观感用户确认，长稳用户裁定豁免）**：`docs/tasks/G6.0-baseline.md` 全套——终态回归对照（§6.8，G0 `e47361e` vs 终态 `c25c4a7` 同一套协议）：收起静置 **9.41 → 3.47 单核（−63%，地板 4.66 → 0.0）**、展开静置 **2.02 → 0.99（−51%，峰 34.36 → 3.11）**、WS 末值 217.1/215.7 → 217.4/218.1、私有提交两边 ≈642MB、线程 +2 与句柄 +20~32 判**跨会话噪声**（两次同协议逐拍账本差值符号相反；GDI/USER 逐拍完全一致，TCP 两边均 6 条）；异常注入（§6.9）六类全过（非法 JSON / 根非对象 / 类型全错 / 真 `icacls` 会话目录局部与根不可读 / 依赖全缺），机制层证「目录不存在 → `ok=True/installed=False`」「未知 Provider id → `provider_meta=None`」；`PetWidget` 16ms 已修（§6.6：14.09% → ~1.2%）；隐藏场景 ≤0.5s 进出（§6.7）、启动 p95 n=6 = 3410ms。**纠正一处旧口径**：§3 的 WS ~198MB 是「Agent 扫描未跑/已回收」态，含扫描稳态 ~217MB（G0 同曲线，+33MB 台阶归因 `ClaudeProvider` 文件级增量 + `_read_one` 全量攒 `rows`，非 G6 回归）。方法论教训：宿主窗口固定 900×720 物理，**窗口矩形 ≠ 岛状态**，状态判定用 PrintWindow 内容；**后台进程抢前台先 keybd_event 赚前台权**；**凡拿脚本输出当判据必须同时看 stdout/stderr 与退出码**（本轮 `wait_title` 只看 stdout 把「没起来」误判成「0.1s 起来」）。观感（呼吸/底边光带/形象静止降帧/淡化 10fps）用户 2026-12-09 真机确认**通过**；长稳 30min+24h 用户裁定不测（豁免关闭）。scratch 一次性探针已清（留 7 个复用工具，索引在 `scratch/README.md`）。**流光已替换**（2026-12-08 晚用户裁定 → 底边渐变呼吸光带，G6.0 §6.5）。
- G7 发布流程：**进行中（2026-12-09）**——1.6.0 已发版（CHANGELOG 补齐 G1–G6、本地出包 `dist/floatisle-1.6.0-windows-x64-setup.exe`，用户真机验证通过）；G7.1 Agent Provider 流式读取完成（`feat/g7-agent-memory`，`docs/tasks/G7.1-agent-memory.md`：Claude 扫描峰值内存 90→4.6MB 压掉 95%、冷扫 0.53→0.45s、语义逐位保真、**769/769**）。下一候选：死代码清理（TasksPage / `island.scale` / 三个死信号）。
- 插件系统 P1 PluginContext 基础接口 —— **通过（2026-12-09 用户审查通过；提交 `0305df1` + 两轮复审修正 `696239f` / `2a7fb33`，验收备案 `f9304e4`，779/779）**：`core/plugin.py` 新增 `PluginContext` 门面（只读 `plugin_id` / `api_version` + `ctx.log` 四档复用 crash、自动带 `plugin/{id}` 前缀、自身故障只丢当条），其余属性动态透传宿主（后挂的 `ctx.island` / `ctx.pages` 照常可读，有测试钉住）；写路径分类（用户拍板）：`_LOCKED_ATTRS` 身份字段与槽位赋值删除一律拒写，其余属性写 / 删透传宿主保持旧共享命名空间行为；旧 `setup(ctx)` 插件零改动兼容。P2–P7 执行位置以 `docs/插件系统/实施路线图.md` §七 为准。**工作流约定（用户 2026-12-09 拍板）：每个 P 阶段完成后先提交（并推送），等用户审查通过再进下一阶段。**
- 插件系统 P2 插件独立配置 —— **通过（2026-12-09 用户审查通过；提交 `88db23c` + 复审修正 `a56d148`，796/796）**：`ctx.config`（`PluginConfig`）按 plugin_id 严格隔离——句柄生而绑定发现期注入的 ID，API 无任何跨命名空间入口，门面上不可替换（`_LOCKED_ATTRS` 含 `config`）；全部插件配置单文件落 `data/plugins_config.json`（与主配置物理隔离），键值限 JSON 兼容类型（dict / list / str / bool / int / 有限 float / None，嵌套 ≤32 层），越界当场 TypeError/ValueError 不悄悄转换；`get` 缺键返回 default 且存取双向深拷贝（读后改返回值 / 写后改原对象都不碰持久化）；`set` / `delete` **先原子落盘成功才提交内存**（`_flush_data(快照)`），写失败磁盘与内存双留旧值，记诊断后抛 OSError 不假成功；文件缺失按空、整文件损坏原文另存 `plugins_config.broken-<ts>[-N].json` 后按空继续、部分命名空间损坏原文留档 + 丢坏留好 + 清洗态写回自愈；惰性加载——不碰配置零 IO 不建文件；禁用 / 移除插件不删配置；17 个配置测试（`test_plugins` 36 例，配置路径经构造参数注入临时目录）。
- 插件系统 P3 生命周期管理 —— **通过（2026-12-09 用户审查通过；提交 `a497496` + 复审修正 `bc82b79`，806/806）**：可选模块级钩子 `on_start(ctx)` / `on_stop(ctx)`，收到与 setup 相同的门面；`PluginManager.start_all()` 由 `app.py` 在主程序就绪点（island.show + 服务 start 之后）按**加载顺序**调用——无钩子视作 started，抛错标记 failed（页面保留）不牵连他人；`stop_all()` 由 `shutdown()` 最先调用，**幂等单次闸**（多重退出路径只一次有效清理）+ **加载逆序**（依赖按建立相反顺序拆），on_start 失败的插件同样拿到 on_stop（setup 期资源不豁免清理），单钩子抛错记诊断继续；状态簿记 `_states` / `_order` / `_facades`，`states()` 快照 + `list_all()` 新增 `state` 字段；钩子全部 Qt 主线程同步；**阻塞限制为契约约束**（复审修正统一口径）——`on_stop` 必须快速返回、禁止无限等待 / 长时间同步网络请求 / 无界阻塞，插件作者负责保证清理可及时完成，管理器负责捕获异常 / 隔离插件 / 退出钩子最多调用一次，不通过后台线程强行执行 Qt 清理也不引入线程终止机制；**插件违约仍可能阻塞主程序退出，管理器不承诺中断**（Python 无法安全终止插件代码）；退出路径单一漏斗（托盘「退出浮屿」→ `app.quit()` → `aboutToQuit` → `shutdown()`），硬杀无钩子（与原生服务同限制）。新增 10 测试（`test_plugins` 46 例；慢钩子测试只证明有限工作量会完整执行，不构成时长限制证明）。

- 插件系统 P4 事件与后台任务 —— **通过（2026-12-09 用户审查通过，含一轮复审修正；提交 `f86da83` + 复审修正 `f71fe8a`，829/829）**：门面新增 `ctx.events` / `ctx.tasks`（P4 视图按插件 ID 绑定，与 log / config 一样锁死不可替换）。**事件**：公共目录只有四路环境信息流——`media.changed` / `notify.notified` / `mail.new_mail` / `stocks.alert`，正是主程序生命感适配层（`ui/life_host.py`）自己也在消费的信号族，载荷字段成表在《接口规范》§5.2；插件自定义事件只能发在 `plugin.<自身id>.<名>` 命名空间（保留事件不得发布，越界 ValueError）；`subscribe` 返回可释放句柄（`cancel()` 幂等，重复订阅去重返回既有句柄），未登记名字拒绝订阅（不得冒充主程序事件）；分发**永远在 Qt 主线程**（`media.changed` 的 floatisle-media 线程发射经 `bg.ui` 投递回主线程），载荷按订阅者各给独立深拷贝（订阅者 / 发布方互不能通过载荷互通修改）；回调异常逐个隔离记插件 ID + 事件名；同名递归发布无条件拒绝、不同事件嵌套最深 8 层；**惰性接线**——首个订阅才 connect 源信号、最后退订即 disconnect，无订阅时对主程序零连接（空载成本）；stop_all 统一退订断开，之后订阅 / 发布一律 RuntimeError。**后台任务**：复用 `core/bg.py` 共享线程池（新增最小复用点 `submit_bg` / `on_ui_thread`，8 workers），不另建线程设施、不预启线程；句柄 `PluginTask` 给 `state`（queued→running→done/failed/cancelled）/ `cancel_requested` / `cancel()` / `result(timeout)` / `exception()`；取消是**协作式**——queued 真取消（不执行）、running 只记请求，不宣称可强杀线程；任务异常捕获在句柄 + 记诊断不牵连他人；单插件在册（排队+运行）上限 16，超出 submit 当场 RuntimeError（可观测拒绝），按插件独立计数；退出顺序（施工单 P4 §5）：先拒新提交 → 再请求取消在册任务（**不 join 不等待**）→ 释放全部订阅 → 才跑 on_stop 钩子；任务不响应取消时线程池 join 会拖住进程退出，管理器不等待不强杀（与 on_stop 同一阻塞契约）。`core/plugin.py` 986 行；新增 19 测试（`test_plugins` 65 例）。**P4 复审修正（2026-12-09 用户修正单三点，829/829）**：① 任务提交与退出同锁协调——closed 检查、上限检查、Future 获取与在册登记同一锁段完成，close 后必拒新任务，不存在「已登记但关闭流程拿不到 Future」的窗口，提交失败不遗留占名额登记（并发竞态 + 失败回滚测试钉住）；② 工作函数签名定案 `fn(task, *args)`——句柄作第一个参数，从第一条指令起可读 `cancel_requested`，不再依赖 submit 返回后才赋值的闭包变量（开局可见性 + 退出响应测试钉住）；③ 事件订阅接线先于登记——来源服务缺失 / connect 抛错时本次订阅整体回滚（不留无效订阅与残留 `_slots`），异常向调用方抛出，修复后重新订阅即恢复、其他事件既有订阅不受影响（服务缺失与 connect 炸两类回滚恢复测试钉住）。`core/plugin.py` 1008 行；`test_plugins` 69 例。

- 插件系统 P5 依赖声明与检查 —— **已验收通过（2026-12-09 用户复审确认，含一轮复审修正：依赖状态传播，885/885）**：`core/plugdeps.py`（纯标准库，不引入 `packaging`）提供 `read_manifest` / `validate` / `check` / `plan_load` 四件事；`PluginManager.load_enabled()` 在**任何 `_import` 之前**完成元信息解析与依赖核对（只读 JSON + 查 `importlib.metadata`，不执行插件代码），不通过者标 `blocked` 并跳过、与它无依赖关系的插件不受影响；通过者按插件间依赖拓扑序加载（无声明时仍按名排序，与 P4 行为一致）。可选 `plugin.json`（目录型放插件目录内，单文件型放同名 `<stem>.json`），缺省视为未声明依赖，旧插件零改动。三模式实际支持程度如实分档：`shared` / `hybrid` 只检查共享环境（两者当前行为相同），`isolated` 判 `unsupported` 并跳过（本版本没有独立 venv 与子进程，不假装隔离）。红线守住：不跑 pip、不建环境、不改 `sys.path` / `sys.modules` / 主程序依赖清单、不自动启用被依赖插件；环与环下游 blocked 且原因带出环节点路径。诊断三处出口：`reports()`（逐插件 `status` / `mode_supported` / `reasons` / 逐项 `checks`）、`list_all()` 新增 `version` / `dependency_mode` / `dependency_status` / `dependency_reasons`、`crash.warn` 落日志。**复审修正（本轮）**：① 静态检查失败的插件原来被丢掉声明，依赖它的插件那条边指向集合外被 `plan_load()` 忽略、照样加载——现在 `edges` 收全部启用插件的声明，失败者进 `unavailable` 一起传进 `plan_load()`，`plan_load()` 做传递闭包把故障沿「依赖 → 依赖者」一路传下去（`C → B → A` 三层都挡），原因写 `依赖插件 <直接依赖> 不可用（<它的原因>）`；② 运行时加载原来只 try/except 不看依赖是否成功——现在按拓扑序执行**前**用 `_unready_dep()` 复核声明的每个依赖都必须是 `loaded`，否则当前插件标 `blocked`、`reports()[name].fail(STATUS_UNAVAILABLE, "依赖插件 X 未就绪（…）")`、入口代码零执行，且该 blocked 继续往下传。新增 10 个测试（`test_plugdeps` 56 例）：缺包阻断 / isolated 阻断 / import 炸阻断 / setup 炸阻断 / 静态与运行时各一条三层传播 / state·reports·list_all 三处口径一致。**全套 885/885**（基线 829 + 46 + 10），`compileall` 0。文档已同步 `依赖检查.md` §5/§6/§7/§8、`施工单-P5` §5/§7/§8/§9、`接口规范.md` §4.1/§6/§6.1、`实施路线图.md` P5 节与当前待审查条目。

阶段定义与退出条件以 `docs/ROADMAP.md` 为准。

## 5. 下一步唯一建议动作

**插件系统 P5 已验收通过（2026-12-09 用户复审确认，含一轮复审修正：依赖状态传播，885/885）。**

成果：`core/plugdeps.py` 纯标准库实现依赖声明与检查（版本比较自带 PEP 440 子集，不引入 `packaging`）；检查在插件入口执行**之前**完成，失败标 `blocked` 且不 import；**依赖目标必须真的可用**——静态检查失败（缺包 / 版本不符 / 元信息错误 / isolated 不支持 / 未启用 / 不存在）或运行时 import / setup 失败，都把依赖它的插件一起标 `blocked`（`STATUS_UNAVAILABLE` + 第一现场原因），多层依赖 `C → B → A` 一路传到底；与故障插件无依赖关系的照常加载；`isolated` 如实判不支持而非假装隔离；插件列表与 `crash` 日志给出具体原因。全套 **885/885**（`test_plugdeps` 56 例），`compileall` 0。

**P5 已知限制（用户 2026-12-09 裁定暂不修复，个人使用收益不成比例）**：插件运行时 import / setup 失败时，生命周期状态为 `failed`，但该插件**自己的**依赖报告可能仍保留静态检查通过时的 `ok`——界面可能一边显示「依赖满足」一边显示「加载失败」。只影响诊断信息，**不影响依赖者阻断**（`_unready_dep()` 读的是生命周期状态 `_states`，不是依赖报告）与插件加载安全性。复核入口：`plugin.py` `load_enabled()` 的 `except` 分支只写 `_states` 与诊断、不动 `_reports`；详见施工单 §9.2。

下一步唯一动作：按《实施路线图》§三进 **P6 外部插件体验**（`data/plugins/` 放置说明、插件列表状态与错误诊断——P5 已把状态与原因送进 `list_all()` 与插件页，剩下的是面向用户的放置说明与最小示例插件）。工作流约定不变（每个 P 先提交推送、用户审查通过再进下一阶段；红线：不自动 pip install、不动主程序依赖、不 sys.path 伪造隔离）。G7 挂账候选：① docs/ 截图重拍（外观动画变化静态截图体现不出，已备案）；② 表情时刻 face-aware busy（G5 已验收观感，当时裁定暂不动）。

## 6. 每次交接必须更新的内容

每次阶段状态变化，更新本文与 `docs/ROADMAP.md`：
- 日期；
- 当前 main commit；
- 当前工作分支；
- 阶段状态；
- 已核实的代码与测试证据；
- 未完成项；
- 下一步唯一动作；
- 阻塞原因与解除条件（如有）。

只有合并到 main 且完成对应验收，才允许把阶段标记为“通过”。开发者报告、功能截图或单独分支状态不能替代完整验收。

## 7. 不可做的事

- 不擅自改变产品优先级、六项架构原则或五套主题。
- 不把 LifeCore 设计成 Agent 的 UI 装饰层。
- 不把 Agent Provider 的文件读取逻辑放进页面。
- 不增加无明确必要的后台线程、定时器、轮询和第三方依赖。
- 不把已撤销的小卫星方案重新当成需求；其撤销记录见 Living Island 规范。
- 不把目标架构、预计数据或口头报告写成已实现事实。
- 不在未经用户明确授权时修改生产代码。

---

**交接原则**：如果新 AI 无法读取此前聊天记录，只需按本文的必读顺序和下一步动作继续；所有关键决策必须以仓库文档和最新源码为准。
