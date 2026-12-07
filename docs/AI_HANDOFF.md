# floatIsle AI / 开发者交接入口

**最后更新**：2026-12-07  
**用途**：任何新 AI、新会话或新开发者接手时，先读本文，再按顺序读取项目文档。本文只记录已核实状态；不要把对话历史当作唯一事实来源。

## 1. 接手必读顺序

1. `docs/AI_HANDOFF.md`（本文）：当前状态、边界和下一步。
2. `docs/ROADMAP.md`：全阶段目标、依赖与验收门。
3. `docs/PROJECT.md`：项目结构、分支、质量门、维护约定。
4. `docs/architecture/overview.md`：六项核心架构原则与模块边界。
5. 当前工作对应的专项规范：
   - 动画：`docs/architecture/performance-animation.md`
   - 数字生命：`docs/architecture/life-core.md`
   - Agent：`docs/agent-provider-architecture.md`
   - Living Island 既有交互：`docs/requirements/living-island.md`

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
- `docs/architecture/overview.md`：总体架构规范 v1.0。
- `docs/architecture/performance-animation.md`：性能与动画生命周期规范 v1.0。
- `docs/requirements/living-island.md`：既有 Living Island 功能规划与完成记录。
- `docs/agent-provider-architecture.md`：Claude Code / DeepSeek Harness Agent 页面与 Provider 架构设计。
- `docs/agent-refactor-audit.md`：Agent 重构前期源码审查。

### G0 动画生命周期阶段
- 分支：`feat/anim-lifecycle`。
- 2026-12-07 远程只读复核：相对 main 领先 4 commits、落后 0；涉及 7 个文件。
- 已核实：`living.py` 删除 step 逐帧 `effects_changed`；`island.py` 细边时不推进隐藏 PetFace；`tests/test_island_schedule.py` 已存在四项集成测试。
- 开发者报告完整测试 473/473 通过；该数字尚未由本交接文档维护者在当前环境重新执行。
- **状态：待合并 main，并在合并后重新跑完整测试和真机回归。**
- `PetWidget` 固定 16ms 更新保留为后续测量项，不阻断 G0。

### 后续阶段
- G1 LifeCore 核心内核：设计规范已建立，未实现。
- G2 生命输入与表现适配：未开始。
- G3 Agent Hub / Provider 插件化深化：现有 Claude 与 DSH 读取功能存在，插件生命周期契约尚待设计与实现。
- G4 生命 × Agent 协作：未开始。
- G5 视觉与交互成熟：未开始。
- G6 性能、稳定性与可维护性：持续阶段。
- G7 发布流程：持续阶段。

阶段定义与退出条件以 `docs/ROADMAP.md` 为准。

## 5. 下一步唯一建议动作

**先完成 G0 合并门**：
1. 确认 `feat/anim-lifecycle` 已合并到 main。
2. 读取 main 上的 `living.py`、`island.py`、`tests/test_island_schedule.py`，确认修复没有在合并时丢失。
3. 在 main 运行完整测试并记录真实结果。
4. 真机回归收起/展开、形象/时钟、细边、吞噬、媒体、拖动吸附。
5. 更新本文和路线图 G0 状态，再进入 G1 实施任务拆解。

不要同时启动 LifeCore 生产代码实现；可以先做只读接口盘点和任务设计。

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
