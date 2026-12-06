# 浮屿 Living Island 规划规范

**文档目的**：把「形态记忆」「活的视觉语言」「可吞噬交互」三个方向写成可执行、可验收、不跑偏的实现规范。
**读者**：未来实现这些功能的 AI 或开发者。
**约束**：必须复用现有模块，禁止为新功能重新实现已有能力。
**版本**：草案 v1.3（2026-12-04）
**位置**：`docs/requirements/living-island.md`

## 0. 总体原则（违反即失败）

1. **不增加页面数量**。四个功能都作用在现有岛（`ui/island.py`）和收起态（`ui/compact.py`）上，不新增导航页。
2. **复用优先**。形状、动画、毛玻璃、窗口枚举、媒体/Agent/消息服务、首页启动器、小形象表情必须直接调用现有实现，禁止复制粘贴或重写。
3. **本地优先、无云**。所有状态与配置只存在本机，不引入网络依赖。
4. **性能预算**：收起态空闲时 CPU 增量 < 1%，展开动画保持现有弹簧帧率（默认 12 fps）。形状重算、染色、分类轮询只在状态真正变化时执行。
5. **配置向后兼容**：新增键必须走 `DEFAULTS` 深合并，老配置自动补默认值。
6. **一次只做一件事**：按阶段提交，每阶段可独立运行、可回退。
7. **占用可控**：所有新功能必须能通过设置一键关闭，关闭后 CPU/内存回到当前基线。

## 1. 共享基础（必须先完成）

在做任何功能前，先抽出以下共享能力，避免后续重复实现。

| 能力 | 复用点 | 新增内容 | 验收标准 |
|------|--------|----------|----------|
| 前台窗口分类 | `services/system.py` 的窗口枚举 | 增加 `classify_foreground()`，返回 `ide` / `media` / `fullscreen` / `chat` / `other`。只做白名单，轮询 ≥ 800ms | 能正确识别常见 IDE、播放器、全屏窗口；匹配不到归 `other` |
| 液态形变参数 | `ui/shape.py` 的 `deform` / `neck_path` | 增加 `pulse(amount)`、`tint(color, strength)`、`bulge(scale)` 三个纯函数 | 调用后形状路径正确变化，不影响现有拖拽吸附 |
| 状态机 | 新建 `ui/living.py` | `IslandMode` 状态机（`idle` / `context` / `absorbing`） | 状态转换有日志，禁止直接改形状 |
| OCR | 无（当前仓库无 OCR） | 轻量本地 OCR（优先 Windows.Media.Ocr，不引新依赖） | 截图工具条与拖入共用同一路径 |

**禁止**：
- 在 `island.py` 里直接写 if-else 判断前台窗口或颜色。
- 修改 `snip/pin.py` 的 `PinWindow` 现有关闭、内存上限和 owner 逻辑。

> **状态：已完成（2026-12-04）**。落地位置：`classify_foreground()` / `foreground_info()` /
> `ForegroundWatcher`（事件钩子 + 800ms 兜底）在 `services/system.py`；`pulse` / `bulge` / `tint`
> 在 `ui/shape.py`；状态机在 `ui/living.py`
> 的 `Living`（`MODE_IDLE` / `MODE_CONTEXT` / `MODE_ABSORBING`）；
> OCR 在 `core/ocr.py`，截图工具条「识别并翻译」与 `Actions.ocr_translate()` 共用。
> 偏差说明：OCR 需要 `winrt-Windows.Media.Ocr` 与 `winrt-Windows.Graphics.Imaging` 两个包
> （原先仓库未装），已获准加入 `requirements.txt` 与 `packaging/windows-x64-constraints.txt`。

## 2. 阶段顺序与依赖

必须按以下顺序实现，前一阶段未验收通过不得进入下一阶段。

### 阶段 A：形态记忆 + 活的视觉语言（1 + 4）
**目标**：岛根据环境自动变形、变色、呼吸，用户无操作时也能感知到「活」。

**规则表（必须实现且可配置）**：

| 条件 | 收起态表现 | 形状变化 | 颜色变化 |
|------|------------|----------|----------|
| 前台为 IDE / 终端 | 显示运行中 Agent 数量（脉搏数字） | 略变细长 | 无 |
| 媒体正在播放 | 显示极简波形 | 正常 | 专辑主色染色（强度 0.35） |
| 全屏视频 / 会议 | 更薄细边 | 高度降至 4px | 透明度 +20% |
| 新消息到达 | 保持当前内容 | 短暂鼓起 1.15x 后回弹 | 无 |
| 无特殊状态 | 现有时钟 / 形象 / 音乐 | 正常 | 跟随主题 |

**复用点**：
- 窗口分类 → `classify_foreground()`
- 专辑取色 → 现有媒体服务 `cover_changed` + `QImage` 采样（禁止引入新图像库）
- 弹簧动画 → `ui/anim.py`
- 形状 → `ui/shape.py` 的 `pulse` / `tint` / `bulge`

**验收标准**：
- 切换前台应用后 500ms 内收起态内容与形状切换完成。
- 染色只影响毛玻璃，文字对比度保持可读。
- 关闭形态记忆后完全回退到现有行为。

> **状态：已完成（2026-12-04）**。前台分类 → `Living._on_foreground` → `size_mul()` / `wave()`；
> 专辑主色 → `dominant_color()` + `Living.media_tint()`（只填毛玻璃那层，文字后画）；
> 细边 → `Living.wants_strip()` + `alpha_mul()`，由 `Island._strip_wanted()` 消费；
> 鼓起 → `Living.bump()`（两段弹簧，实测峰值 1.17、收敛 1.001）。
> 与规范的差异：全屏时不再整块隐藏，而是压成细边（`app.py:check_fullscreen()` 里活岛优先）；
> 想要旧行为把「形态记忆」关掉。

### 阶段 B：可吞噬交互（2）
**目标**：拖入内容被岛「吸入」并分发，结果就地摊在收起态胶囊上。

**交互规范**：
- 文件夹 / 应用：复用首页启动器（加入 `launcher` 数组，取系统图标），效果与现在点「＋」添加一致。
- 文本：翻译。
- 图片：OCR + 翻译（与截图工具条共用同一 OCR 路径）。
- 吸入动画：使用 `shape.py` 的颈部收缩 + 内容缩小淡出（时长 280ms）。
- **小形象表情**：
  - 吸入过程中，收起态的小形象切换到新的「吞噬 / 吃」表情。提供两种表情（吞噬、吃），每次随机一种。动画结束后自动回到之前的表情。
  - 吸入失败（无法识别）时，小形象短暂切换到「困惑 / 吐出」表情（约 1.2 秒），随后恢复。
  - 必须复用现有 `ui/compact.py` 的表情系统，不另做一套。
- 吐出：结果直接摊在收起态胶囊上（`compact.show_result()`），右上有复制 / 关闭。
- 失败处理：无法识别的内容回弹并显示「不支持」2 秒后消失。
- 外部拖放（浏览器文字 / 网页图片 / 资源管理器文件与文件夹）与岛内拖动、剪贴板吸入同属「怎么进岛」，三类都要支持：
  岛是 `WA_TranslucentBackground` 的分层窗口，Windows 按逐像素 alpha 做命中测试，**胶囊以外的透明区对 OLE 完全不存在**
  （拖到那里事件直接落到下面的窗口）。所以拖拽期间要在落点区上铺一层 alpha=1 的感应带（肉眼不可辨），
  否则连「拖近出表情」都收不到任何事件。

**复用点**：
- 启动器 → 首页现有 launcher 逻辑
- 翻译 → `services/translate.py`
- OCR → 新增轻量本地实现（与截图共用）
- 结果承载 → `ui/compact.py` 的 result 视图（不另开窗口）
- 动画 → `shape.py` + `anim.py`
- 小形象表情 → `ui/compact.py` 现有表情系统

**验收标准**：
- 拖入文本后 1 秒内在胶囊上出现译文结果。
- 吸入动画期间小形象显示吞噬/吃表情（随机），结束后恢复。
- 失败时小形象短暂显示困惑/吐出表情。
- 结果条按 `RES_HOLD_S` 自动收起，不残留窗口。
- 现有截图贴图功能完全不受影响。

> **状态：已完成（2026-12-04）**。落地位置：`ui/absorb.py`（`Absorb`，拖放 / 剪贴板的唯一分发口，
> 文本→`services/translate.py`、图片→`core/ocr.py`→翻译、路径→`P["home"].add_program()`）；
> `ui/island.py` 的 `dragEnterEvent/dragMoveEvent/dragLeaveEvent/dropEvent` 只做转交；
> 吸入视觉在 `island._update_geometry()`（宽 ×0.86、高 ×0.70）与 `_paint_rest()`（内容 ×0.78 + 淡出）；
> 表情走 `PetFace.flash()`（`EAT_MOODS=("devour","chew")` 随机、`FAIL_MOODS=("confused","spit")` 1.2 s）；
> 吐出改为就地摊在胶囊上：`compact.show_result()`（`mode == "result"`，高 `H_RES` 60、宽 360~680），
> 不再另开窗口。实测数据：`absorb_progress` 在 24 帧（约 280 ms）内从 0.045
> 平滑到 0.995；拖入文本后 20 ms 的假翻译即出结果条；非法内容走 `reject()`（2 s 提示 + 表情）。
>
> **外部拖放（2026-12-06 补齐）**：`Island.setAcceptDrops(True)` 注册 IDropTarget，OLE 的
> `dragEnter/dragMove/dragLeave/drop` 全部由 `ui/island.py` 接住后转交 `Absorb`。落点区
> `_drop_box()` = 胶囊本体外扩 `DROP_SLACK`（40 逻辑 px），展开时连面板一起算，拖入那一刻量一次定死。
> 分层窗口的透明区不算命中，所以 `_poll_hover()` 里用「左键按住 + 光标移动过 + 进入本体外扩
> `DROP_BAND_REACH`（48 px）」判断「有人在拖」，据此在 `paintEvent` 里给落点区铺一层
> `DROP_BAND_A`（alpha=1）的感应带 —— 1 就够被 OLE 命中，肉眼分辨不出，松手或拖远立即收掉。
> 实测（一次性 Qt `QDrag.exec()` 跨进程探针，验完已删）：text / text/html / image / 文件四种
> 负载在胶囊下方 100 物理像素处松手都能吞下，文件写入 `launcher`，text/html/image 得到
> `DROPEFFECT_COPY`；落点超出感应带（如 150 px）正确判为不收。
>
> **结果就地显示（2026-12-06 改）**：吞下东西处理完之后**不再另开窗口**，改为摊在收起态胶囊上
> （`compact.show_result()`，`RES_HOLD_S` 14 s 后自动收掉，右上有复制 / 关闭）。
> **旧的小卫星方案已整节撤销**（见阶段 C 的开头说明），`Absorb._spawn()` 里只剩这一条路径。
> （`CompactView.show_result()` → 新 `mode == "result"`，高 `H_RES`(60)、宽 360~680 自适应）。
> 上面「吐出：从岛中心生成小卫星」「拖入文本后 1 秒内出现译文小卫星」两条属于**已撤销的阶段 C**，
> 现在不成立。`Absorb._spawn()` 只走 `compact.show_result()` 这一条路径。结果条右侧一排工具键：`copy` 复制、`close`
> 收起，文件 / 文件夹 / 网址类结果多一个 `open`（`os.startfile` / `QDesktopServices.openUrl`），
> 底部一条按剩余时间缩短的进度线（`RES_HOLD_S` 14 s），展开面板或再吞一次立即收掉。
### 阶段 C：小卫星（5）——**已撤销（2026-12-06）**

> **这一段整节作废，仅作历史记录保留。** 用户判断「独立出来一个岛就没必要」：卫星能装的内容
> 不如岛收起态的结果条，落点又只是在岛边几像素，代价却是一整套第二窗口生命周期。
> 已删除 `ui/satellite.py` / `ui/feed.py` / `ui/longpress.py`、四处长按入口、`Island.long_press`
> 与 `lp_timer`、`Living.MODE_SATELLITE`、`Absorb` 的吐卫星回退、`DragSession` 的 `carry`，
> 以及配置里的 `island.living.satellites` / `max_satellites`。下面内容不再作为实现依据。

**目标**：长按内容可从岛分裂出保持实时更新的小胶囊，拖回即融合。

**规范**：
- 触发：在消息、股票、Agent 会话、翻译结果上长按 400ms。
- 小卫星内容：实时绑定原数据源（价格、消息数、会话状态），走现有服务信号，不额外开轮询。
- 限制：同时最多 3 颗（超出时最旧的自动回归），上限独立于 `snip.max_pins`。
- 回归：拖到岛上或点击小卫星上的「收回」按钮。
- **跨屏**：小卫星允许拖到其他屏幕，不限制在岛当前所在屏幕。
- 视觉风格：必须复用现有液态毛玻璃材质与圆角风格，尺寸建议为收起态高度的 0.6–1.2 倍。
- 与现有贴图的区别：现有 `PinWindow` 是静态图片；小卫星是活的、可回归的胶囊。必须新建类，不得修改 `PinWindow`。

**复用点**：
- 载体 → 新建 `Satellite`
- 数据源 → 现有各服务（stocks / notify / agent）
- 形状与融合动画 → `shape.py`

**验收标准**：
- 小卫星在原数据变化时 2 秒内更新。
- 拖回岛时有融合动画，窗口正确销毁。
- 超过 3 颗时自动回收最旧的。
- 可以拖到其他屏幕并正常显示。

> **状态：曾于 2026-12-04 实现，2026-12-06 整体删除**。下面这段是实现记录，用来对照「为什么删」。
> 长按判定在 `ui/longpress.py`（`LongPress`：400 ms、位移 6 px
> 内算长按，`release()` 返回本次按下是否已被长按消费，消费掉就不再触发点击）；数据绑定在
> `ui/feed.py`（`SatelliteFeed`：消息跟 `notify.counts_changed`、股票跟 `stocks.updated`、
> Agent 复用 `app.py` 里已有的 `agent_count_done` 那一轮扫描、译文是长按当时的快照）；
> 窗口与上限仍是 `ui/satellite.py`（`SatelliteHost.max_count` 取 `island.living.max_satellites`，
> 满了先 `recall()` 最旧那颗）；跨屏靠 `_clamp_to_screens()` 按所有屏幕并集夹位置。
> 长按入口五处：消息/主页历史列表（`HistoryList.row_long`）、股票自选（`StockList.row_long`）、
> Agent 会话（`AgentList.row_long`）、翻译页译文卡片（`_PinCard.long_pressed`）、以及收起态
> 直接长按岛本身（`Island.long_press` → 最近一条未读）。
> 实测：`LongPress` 400 ms 触发、移动取消、消费后 `release()` 为 True；`HistoryList` / `StockList` /
> `AgentList` 长按均只发 `row_long` 不触发 `picked`，短按仍走点击；消息未读从 3 → 9 时卫星文字
> 同步变成「9 条未读」；股票 3210.50 → 3222.00 / +1.23% → -0.55% 同步；Agent `active` →
> `completed` 同步；spawn 5 颗恒为 3 颗且最旧被回收；拖到 `(2000, 900)` 仍可见；`hit_test` 命中
> 后 `count` 减一且窗口 `isVisible()` 为 False；收起态长按岛能出 `long_press`，展开态不启动定时器。
> 与规范的差异：`Island.lp_timer` 原先只 `stop()` 从不 `start()`（`_long_press` 是死代码），
> 当年在收起态 `mousePressEvent` 里补了 `start()`，并保持展开态 / 细边 / 穿透不接管。
> **2026-12-06 全部移除**：上面提到的 `lp_timer` / `_long_press` / `long_press` 信号、
> `LongPress`、`SatelliteFeed`、`SatelliteHost`、五处长按入口、`Living.MODE_SATELLITE`、
> `DragSession.carry` 都不在源码里了，本节只作为决策记录保留。

## 3. 配置键（必须同时改三处）

在 `config.json` 的 `island` 段新增（默认值见下）：

```json
"living": {
  "enabled": true,
  "morph": true,
  "visual": true,
  "absorb": true,
  "debug": false
}
```

必须同步修改：
- `floatisle/core/config.py` 的 `DEFAULTS`
- `config.example.json`
- README 配置段

## 4. 明确不做（Non-goals）

- 不做语音输入 / 环境耳语。
- 不做新的导航页面。
- 不做跨屏漂浮的独立内容窗口（小卫星方案已撤销）。
- 不修改现有九个页面的布局与高度。
- 不引入新的第三方图像处理或动画库。
- 不在 `island.py` 里堆业务逻辑（必须下沉到 `ui/living.py`）。
- 不修改现有 `PinWindow`（截图贴图）的行为。

## 5. 测试与验收总则

每阶段完成后必须：
1. 跑现有质量门（`compileall` + 全部单元测试）。
2. 手动验证：收起 / 展开 / 拖拽吸附 / 现有页面 / 现有贴图不受影响。
3. 写一条 CHANGELOG 记录。
4. 更新本规范中对应阶段的「已完成」标记。

## 6. 补充建议

- **性能开关**：在设置页「外观」增加「活岛效果」总开关，关闭后立即停止所有轮询、形变和吸入更新（不只是隐藏）。
- **调试模式**：`living.debug = true` 时在收起态角落显示当前模式与前台分类，方便排查。
- **无障碍**：所有形状变化必须保留文字或数字提示，不能只靠颜色/形变传达信息。
- **OCR 与截图**：补 OCR 时同步在截图工具条增加「识别并翻译」入口，与拖入共用。

---

**使用说明**：本文档是 Living Island 相关实现的唯一依据。任何偏离必须先更新本文档并说明原因。
