# 项目管理

浮屿 FloatIsle 的维护手册：版本怎么起、改动怎么进、代码在哪、东西坏了先看哪。

这份文档写给未来的自己。目标是「半年后打开仓库，能在十分钟内重新上手」。

- [0. 文档地图](#0-文档地图)
- [1. 项目边界](#1-项目边界)
- [2. 版本号](#2-版本号)
- [3. 分支与提交](#3-分支与提交)
- [4. 发版流程](#4-发版流程)
- [5. 代码地图](#5-代码地图)
- [6. 配置与数据契约](#6-配置与数据契约)
- [7. 质量门](#7-质量门)
- [8. 维护文档里的截图](#8-维护文档里的截图)
- [9. 已知限制与技术债](#9-已知限制与技术债)
- [10. 升级依赖](#10-升级依赖)
- [11. 出问题时先看哪](#11-出问题时先看哪)

---

## 0. 文档地图

| 文件 | 给谁看 | 内容 |
| --- | --- | --- |
| `README.md` | 第一次接触这个项目的人 | 能干什么、怎么装、怎么用、配置项、常见问题、隐私 |
| `docs/PROJECT.md`（本文） | 维护者 | 版本规则、发布流程、代码地图、契约、质量门、技术债 |
| `CHANGELOG.md` | 想知道「什么时候改了什么」的人 | 按版本记录变更，破坏性变更标 **BREAKING** |
| `docs/packaging.md` | 要出安装包的人 | Inno Setup + uv 打包、安装包行为、验收脚本 |
| `docs/snip.md` | 要改截图模块的人 | 截图 / 贴图的用法与实现要点 |
| `docs/架构/agent-refactor-audit.md` | 要接 Agent 页的人 | Phase 0 现状审查：页面/主题/用量/数据源、性能基线、改动面与风险 |
| `docs/架构/agent-provider-architecture.md` | 要写 Agent 页 / 接 Provider 的人 | Phase 1 架构设计：模块划分、数据结构、状态判定、读取流程、缓存与刷新、配置、测试设计 |
| `docs/AI_HANDOFF.md` | 新 AI / 新开发者接手项目的入口 | 必读顺序、协作边界、已核实状态、下一步唯一动作与交接规则 |
| `docs/ROADMAP.md` | 产品与工程负责人 | G0–G7 全阶段目标、依赖关系、阶段退出条件、任务模板与状态记录 |
| `docs/架构/life-core.md` | 数字生命系统开发者 | LifeCore 领域模型、事件、情绪演化、人格、行为决策、表现适配、故障隔离与测试规范 |
| `docs/架构/life-expression.md` | G2.2 数字生命表现开发者 | A1 元气可爱型表现、情绪调制、自主行为，以及生命先反应并把消息卡片拉出的协同呈现规范 |
| `docs/tasks/G2.2-life-expression.md` | G2.2 实际开发人员 | T0–T5 可执行任务、源码盘点要求、消息牵引动效、测试矩阵与阶段退出条件 |
| `docs/架构/overview.md` | 负责总体架构与跨模块设计的人 | 六项核心原则、模块边界、事件契约、生命与 Agent 解耦、动画生命周期、故障隔离、性能与验收要求 |
| `docs/架构/performance-animation.md` | 负责动画调度、性能优化与相关回归测试的人 | 当前动画实现基线、活动生命周期、PetFace 更新 / 绘制边界、Living 活动判定、定时器与轮询、性能测量和验收矩阵 |
| `docs/架构/expression-matrix.md` | G5 交互与视觉开发者 | 表情优先级与过渡规则、行为 × 情绪候选矩阵、调度冷却、颜色与主题边界（D3/D4 拍板备案） |

写作约定：

- **能验证的才写**。README 和本文里出现的每个函数名、行号、配置键，都要能在源码里对上。
  写完一遍用 `grep` 抽查——这个仓库出过「README 说有滚轮翻历史、代码里根本没接 UI」的事。
- 数字给区间不给精确值（「约 146 MB」），除非它是契约（「142 个测试」）。
- 中文。「装 / 用 / 改 / 坏」四个字能说清的，不写「安装 / 使用 / 修改 / 故障排查」。

---

## 1. 项目边界

**是什么**：一个常驻 Windows 桌面的液态毛玻璃胶囊，聚合同一屏里散落的状态——媒体、消息、股票、天气、剪贴板、翻译、截图。

**不是什么**：

- **不是跨平台项目**。全项目重度依赖 Win32（`ctypes` 调 `user32` / `shcore` / `dwmapi`）、WASAPI loopback、SMTC、`winrt`、`pycaw`。换平台等于重写。
- **不做账号体系、不做云同步**。所有数据在本机 `config.json` 与 `data/`。
- **不追求功能数量**。灵动岛展开高度有限（页面 180–400 px），加功能前先想清楚挤掉谁。
- **不做自动更新**。安装包 146 MB，后台静默下载 + 替换运行中的进程，风险远大于收益。

**上游关系**：派生自 [`AsamiAkito/wisland`](https://github.com/AsamiAkito/wisland) 1.3.0（MIT）。上游以 `original` 为名保留为**只读 remote**（push 已设为 `DISABLED`），只用于对照历史。本仓库是独立演化的主线，不与上游同步。

**第三方代码**：`floatisle/live/` 与 `floatisle/learn/` 的实时字幕、分词、单词本流水线移植自 [`kayson-39/YishengTranslator-White`](https://github.com/kayson-39/YishengTranslator-White)（MIT）。许可证副本在 `floatisle/live/LICENSE-YishengTranslator.txt`，**改动这两块时必须保留该文件**，否则打包脚本找不到它会失败。

---

## 2. 版本号

### 起算点

**从 `1.0.0` 起算**，与上游的 `1.x` 序列无关。

理由：更名 + 包目录重命名（`wisland` → `floatisle`）+ 配置键新增，对任何从上游升级过来的人都是不兼容变更。继续沿用 1.4 / 1.5 会让「哪个版本对应哪份 README」永远说不清。

上游的 `v1.0.0`–`v1.3.0` 六个 tag 已从本仓库删除（`git ls-remote --tags original` 仍可查），`CHANGELOG.md` 的「上游历史」表只作参考。

### 规则

[语义化版本](https://semver.org/lang/zh-CN/)：

| 位 | 什么时候加 | 例子 |
| --- | --- | --- |
| 主版本 | `config.json` 键被删 / 改名 / 语义反转；`data/` 布局变化且不自动迁移 | 把 `translate.model` 拆成 `translate.deepseek.model` |
| 次版本 | 新增页面、新增服务、新增设置项、新增快捷键 | 加设置页 |
| 修订 | 只修 bug，不动配置结构 | 修自启开关 |

**新增**配置键不算不兼容——`Config.load()` 会与 `DEFAULTS` 深合并，老配置自动补上新键的默认值。只有删除、改名、含义反转才算。

### 改版本号要动的地方

| 位置 | 作用 | 漏了会怎样 |
| --- | --- | --- |
| `floatisle/__init__.py` 的 `__version__` | 源码树运行的版本，崩溃日志抬头 `版本 x.y.z` 的来源（`floatisle/core/crash.py:131` `_version()`） | 日志里写旧号，取证时对不上 |
| `CHANGELOG.md` | 新增一节，日期用发布日 | 说不清这版改了什么 |
| `packaging/build_installer.py` 的 `--version` 默认值 | 只在手动打包不传参时用到 | 安装包顶着旧号 |
| `git tag vX.Y.Z` | 只有需要一份可复现产物时才打 | 无（CI 也可手动触发） |

`floatisle/__init__.py` 是**唯一基线**。打包时会拿 `--version` 的值改写复制出去的那一份（`copy_application()` 里做正则替换，找不到定义就抛 `ValueError`），所以安装版报告的版本永远等于打进去的那个号。

---

## 3. 分支与提交

- 主线只有 `main`，保持随时能跑、随时能打包。
- 大改（换 ASR 引擎、重写岛动画）开 `feat/xxx`，改完 squash 合回 `main`。
- **提交信息用中文**，一句话说清「改了什么、为什么」。不写 `update`、`fix bug`、`wip`。参考现有历史：

  ```
  打包：版本号随 --version 注入安装版；dist/ 加入忽略
  修 自启开关关不掉：家目录注册表里是旧命令时永远删不掉
  重写 README：按当前功能重排，补隐私与开发说明；右键菜单加「设置…」入口
  ```

- 提交前跑一遍[质量门](#7-质量门)。测试没过不进 `main`。
- **一次提交只做一件事**。改功能 + 改文档 + 改格式拆成三个提交，回退的时候才知道该退哪个。

---

## 4. 发版流程

### 清单

按顺序做，每步都能回退：

1. **定版本号**：判断主 / 次 / 修订（见上），改 `floatisle/__init__.py`。
2. **写 CHANGELOG**：在 `CHANGELOG.md` 顶部插入新一节，日期用发布日。破坏性变更放最前面并标 **BREAKING**。
3. **跑质量门**：`compileall` + 1139 个单元测试（[第 7 节](#7-质量门)）。
4. **真机跑一遍**：从源码树启动，确认展开 / 收起 / 各页面能开、设置页能写回、`F1` 截图能出。
5. **同步文档**：README 里被改动的说法、本文的行号、`config.example.json` 的新键。
6. **提交**：`git add -A && git commit -m "发版：浮屿 x.y.z"`。
7. **推送**：

   ```powershell
   git -c http.proxy=http://127.0.0.1:7897 push origin main
   ```

   直连 GitHub 常报 `OpenSSL SSL_read: Connection was reset`，本机代理在 `127.0.0.1:7897`（系统设置里能看到），走 `-c http.proxy=` 最省事。**注意仓库地址是小写 `X-xiaoNian/floatIsle`**，大写会 301。

8. **出包（可选）**：只有要给别人一份可安装文件时才做。
9. **验收**：按 [docs/packaging.md](packaging.md#验证每次发版都跑) 静默装到临时目录，确认版本戳、窗口标题、启动日志三处都是新号，然后卸载清干净。

### 产物怎么处理

**不分发**。仓库是私有的，`dist/` 与 `build/` 都在 `.gitignore` 里，CI 也不建 Release、不挂附件、`permissions` 只给 `contents: read`。

安装包只存在两个地方：

- 自己的 `dist/`，用完想留就留、想删就删；
- CI 的 workflow artifact（推 `v*` 标签或手动触发 `build.yml`，默认保留 90 天，在 Actions 运行页的 Artifacts 区下载）。

要给某个人，就把这一个 exe 直接发过去。

**为什么不建 Release**：这个项目没有公开下载渠道，Release 只会让「哪里能下到」显得含糊；版本说明的职责已经由 `CHANGELOG.md` 承担，不需要第二份。README 里也只写「自己打包」，不出现任何下载链接。

### 安装包没签名

首次运行必弹 SmartScreen。这是已知取舍，不是 bug：OV 证书约 ¥2000/年，EV 更贵；自签证书对拿到包的人没有意义。README 的「装」一节写明了怎么点过去。

---

## 5. 代码地图

`floatisle/` 共 **83 个 Python 文件、约 31 000 行**。按「谁依赖谁」分四层，**依赖只能自上而下**：

```
app.py ──► ui/ ──► services/ ──► core/
                     ├──► live/  └──► learn/
                     └──► snip/
```

`services/` 不 import `ui/`，`core/` 不 import 任何业务模块——破坏这条就会出现循环导入，启动直接崩。

各包体量（行）：

| 包 | 行 | 说明 |
| --- | ---: | --- |
| `ui/` | 16 823 | 主窗口、自绘控件、页面、配色、形状、毛玻璃 |
| `services/` | 9 741 | 16 个系统 / 网络服务（含 `agent/` 子包） |
| `live/` | 1 888 | 实时字幕流水线 |
| `snip/` | 2 148 | 截图与贴图（懒加载） |
| `learn/` | 728 | 词典、分词、单词本 |
| `core/` | 4 086 | 配置、后台线程、崩溃记录、插件装载（`plugin.py` + `plugdeps.py`）、LifeCore 数字生命内核（`life/` 子包，纯标准库） |
| `app.py` + `__init__.py` | 1 038 | 入口与装配 |

全仓 **88 个 `.py`、36 115 行**（2026-12-09 实测；行数会变，用
`Get-ChildItem floatisle -Recurse -Filter *.py | ForEach-Object { (Get-Content $_.FullName -Encoding UTF8).Count }` 现算，别背数字）。

### 入口与装配

| 文件 | 行 | 职责 |
| --- | ---: | --- |
| `run.pyw` | — | 引导：检测到控制台就换 GUI 解释器重启；`_Tee` 把 stdout/stderr 写 `data/floatisle.log`；`--guard <pid>` 守护模式 |
| `floatisle/app.py` | 1032 | `main()`：QApplication → 崩溃记录 → 抢锁（`QLockFile`）→ 16 个服务 → PluginManager（先于页面：设置页建插件卡要读它）→ 9 个内建页面 → 插件页拼进 → Island → 热键 → 右键菜单；`Actions` 是页面调用的动作总线；`shutdown()` 收尾 |
| `floatisle/core/config.py` | 446 | `DEFAULTS` + 点号路径读写；`save()` 走临时文件 + `os.replace` |
| `floatisle/core/bg.py` | 96 | 线程池 + `run_bg(fn, on_done=, on_error=)`，结果回主线程；`on_ui_thread()` / `submit_bg()`（P4 插件任务复用同池） |
| `floatisle/core/crash.py` | 540 | 会话日志、faulthandler、心跳、退出码解释、`data/crash/` 轮转（`KEEP = 40`） |
| `floatisle/core/plugin.py` | 1375 | 插件装载：扫 `floatisle/plugins/`（内置）与 `data/plugins/`（自写），`plugins.enabled` 里的名字才 import；传给 `setup` 的是每插件一个的 `PluginContext` 门面（只读 `plugin_id` / `api_version` + `ctx.log` + P2 的 `ctx.config` 独立配置视图 + P4 的 `ctx.events` / `ctx.tasks` 视图，其余属性透传宿主），返回页面列表由 `app.py` 拼进 `pages`（重启生效）；插件配置单文件落 `data/plugins_config.json` 按 ID 隔离（惰性加载、存取双向深拷贝、先落盘成功才提交内存、损坏抢救含部分命名空间自愈）；P3 生命周期：`on_start` / `on_stop` 可选钩子（`start_all` 就绪后正序、`stop_all` 退出逆序幂等、`states()` 簿记）；P4 事件与后台任务：四路登记事件（`_PLUGIN_EVENTS`）+ `plugin.<id>.` 命名空间发布、订阅句柄可释放且 stop_all 统一退订（接线先于登记，失败整体回滚）、主线程分发逐订阅者深拷贝、递归防护；任务复用 `core/bg.py` 共享池（工作函数签名 `fn(task, *args)`、`PluginTask` 协作取消、单插件在册上限 16、提交与关闸同锁、退出不等待）；P5 依赖检查：`load_enabled()` 在**任何 `_import` 之前**读 `plugin.json` + 核对依赖（详见下行的 `plugdeps.py`），不满足标 `blocked` 且不 import、其余插件不受影响，通过者按插件间依赖拓扑序加载（无声明仍按名排序），`reports()` 暴露逐插件诊断；P6 体验：`plugin_dirs()` 目录定位、`plugin_status()` 九态推导（`running_disabled` 关开关不卸载、「仍持有资源」按 `setup()` 是否完成判定）、`_stages` / `_errors` 失败阶段诊断、`skipped()` 忽略清单、`rescan()` 只读重扫 |
| `floatisle/core/plugdeps.py` | 745 | 插件依赖声明与检查（P5）：`read_manifest()` 读可选 `plugin.json`（目录型 `plugin.json` / 单文件型同名 `<stem>.json`）只解析 JSON 不 import 插件；`validate()` 校验 13 类字段；`check()` 产出 `DependencyReport`（六种状态 ok / missing / mismatch / invalid / unsupported / unavailable，`reasons` 全留而 `status` 取第一条）；`plan_load()` Kahn 拓扑排序，环与环下游 blocked 并带出环节点路径；版本比较自带 PEP 440 子集（`==` `!=` `>=` `<=` `>` `<` `~=` `===` + `==1.2.*` 通配、预发布与本地版本全序、裸版本读作 >=、认不出的串绝不判「满足」），**不引入 `packaging`**（运行时不在 `requirements.txt` 里）；包名 PEP 503 规范化 + 导入名别名表；三模式如实分档（`shared` / `hybrid` 只查共享环境且行为相同，`isolated` 判 unsupported 并跳过，不假装隔离）；只读 `importlib.metadata` 与 `sys.version_info`，不跑 pip、不改 `sys.path` / `sys.modules` / 依赖清单 |
| `floatisle/core/life/model.py` | 238 | LifeCore 领域模型（G1）：`LifeEvent` / `EmotionState` / `Personality` / `BehaviorDecision` / `LifeSnapshot`；事件来源与六类行为白名单、数值边界构造期裁剪 | 纯标准库；AST 审计测试禁 Qt / ctypes / 网络 / floatisle 依赖 |
| `floatisle/core/life/kernel.py` | 376 | LifeCore 内核：惰性情绪演化（休眠补算封顶 600s）、来源级权重、同类递减收益、去重 / 过期 / 乱序、行为优先级 / 冷却 / 用户抢占 / 概率门、`on_event` 异常整批回滚、`due_behaviors` 纯查询、`reset` 重建 rng | 零 timer 零线程；宿主注入时钟与种子 |

16 个服务（`app.py` 里的 `ctx.*`）：`media` `audio` `brightness` `radio` `windows` `notify` `stocks` `weather` `clash` `translate` `lyrics` `clipboard` `mailcheck` `feishu` `live` `learn`，外加动作总线 `actions`。

9 个内建页面（`app.py` 的 `pages` 列表，key / 标题 / 默认高度；插件页 `agent` 与 `claude_panel` 由 PluginManager 另行拼进）：

| key | 标题 | 高 | 文件 |
| --- | --- | ---: | --- |
| `home` | 主页 | 240 | `ui/pages/home.py`（同文件另有 `MessagesPage`） |
| `msg` | 消息 | 270 | 同上 |
| `stock` | 股票 | 330 | `ui/pages/info.py`（同文件另有 `WeatherPage`） |
| `weather` | 天气 | 318 | 同上 |
| `ctl` | 控制 | 180 | `ui/pages/system.py` |
| `perf` | 性能 | 296 | 同上（`PerfPage`） |
| `clip` | 剪贴板 | 400 | `ui/pages/tools.py`（同文件另有 `TranslatePage`）；页内分「剪贴板 / 截图」两类，截图网格在 `ui/pages/shots.py` 的 `ShotGallery` |
| `trans` | 翻译 | 330 | 同上 |
| `cfg` | 设置 | 380 | `ui/pages/settings.py` |

**插件页**（经 `PluginManager.load_enabled` 拼进同一列表，`plugins.enabled` 不含即不出现）：`agent`（Agent，620，`plugins/agent_page/`，2026-12-10 自内建页轻拆）与 `claude_panel`（`plugins/claude_panel/`）。

新页面 = 继承 `ui/pages/base.py` 的 `Page`（设 `key` / `glyph` / `title` / `height`）+ 加进 `app.py` 的列表。导航栏由 `Island.refresh_pages()` 按 `island.hidden_pages` 过滤后自动生成，不需要手动改图标组。

### UI 层

| 文件 | 行 | 职责 |
| --- | ---: | --- |
| `ui/island.py` | 1927 | 主窗口：贴边吸附、弹簧展开、毛玻璃、拖拽、热键、页面栈 |
| `ui/widgets.py` | 906 | 全部自绘控件（`Segmented` / `Combo` / `Slider` / `PillButton` / `Label` / `Card` / `LineEdit` / `ScrollArea`…），跟随主题；`ScrollArea` 的滚轮走 `Spring`（一格 90 px，k=540 / ratio=0.84 / eps=2.0，约 150 ms 到 95%） |
| `ui/compact.py` | 1566 | 收起态视图（时钟 / 形象 / 音乐 / 字幕 / 结果条）与小形象表情（含吞噬、伸懒腰等瞬态表情、Life Leads 气泡与表情时刻陪演、靠近换脸 6s 节流、poke 点击回应、表情小剧场步进） |
| `ui/rest.py` | 158 | 休息教练：`GetLastInputInfo` 计工作时长，超阈值用气泡 + 表情提醒（`island.living.rest.*`） |
| `ui/life_host.py` | 927 | 生命感适配层（G2–G5）：`evt_*` payload→LifeEvent 纯函数、`RecentGate` 合并窗、`BEHAVIOR_FACES` / `apply_decision` 表现适配、G2.2 T1 情绪调制、G4 `AgentRhythm` 节奏摘要与 `agent_influence` / `agent_strength` 开关、G5 poke 槽、`LifeHost` 宿主（持 LifeCore、接信号、30s 问自主行为、`island.living.life.enabled` 开关默认关）；Pet Life 2.0 起兼小剧场分派（自主决策 / G4 摘要里程碑轮 → `SkitDirector` 排期升级成连贯小动作） |
| `ui/skits.py` | 148 | 表情小剧场（Pet Life 2.0）：peek / sleepy / joy 三份剧本生成器（每步 = 既有表情 + 可选视线覆盖 + 区间随机时长）与 `SkitDirector` 排期口（在册占用 / 同名冷却 / 全局间隔 / 概率 / 深夜窗）；无定时器线程，剧场由 `PetFace.update()` 既有节奏步进 |
| `ui/pages/tools.py` | 1239 | 剪贴板页 + 翻译页（顶部两个语言下拉 + 服务切换；实时字幕视图，字幕区可滚轮上翻） |
| `ui/pages/info.py` | 908 | 股票页 + 天气页（含候选地点列表） |
| `ui/pages/home.py` | 1920 | 主页（播放卡片 + 四个快捷动作 + 可自定义的启动器条）与消息页；启动器项支持程序 / 文件夹 / 网址 / 浮屿动作，右键就地编辑 |
| `ui/icons.py` | 167 | 图标取用：图片 / SVG / 程序与快捷方式的系统图标，带缓存；`load_icon()` 统一处理「网络图片 → 本地文件 → 站点图标 → 程序图标」 |
| `services/favicon.py` | 420 | 站点图标抓取（直连 `favicon.ico` → favicon.im → DuckDuckGo，再退回解析 `<link rel=icon>`），落 `data/favicons/`；自带代理探测 |
| `ui/pages/settings.py` | 1929 | 设置页：左栏十组索引（`GroupRail`，`RAIL_H=32` 一屏列全）+ 顶部跨组搜索（`show_hits` 按卡粒度命中）+ 单组显示（`show_group`）；`Row` 统一右对齐（`CTRL_W=240`）；`Switch` 定义在此文件；翻译卡片的密钥区按服务分两页；「服务 → 插件」卡片（P6）：目录行 +「打开」/「重新扫描」按钮、插件列表九态与失败态「详情」诊断 |
| `ui/pages/system.py` | 313 | 控制中心 + 性能页（均已接进导航；死页 `TasksPage` 与其独占的 `WinCard` 已于 2026-12-09 删除） |
| `plugins/agent_page/page.py` | 1597 | Agent 页插件（2026-12-10 自 `ui/pages/agent.py` 轻拆，守望与 `services/agent/` 留守主程序）：仪表盘式「数据概览」（四张 KPI 卡 + 一条 Provider 堆叠条与图例）、「会话监控」（搜索 / Provider 胶囊 / 排序 + 紧凑两行会话卡，悬停显示完整路径）、点卡片滑出的详情面板（Token 2×2 + 会话信息 + 三个操作，再点同一张或 × 收回）、按 `agent.refresh_s` 节流；窄宽度改成列表/详情二选一并占满整宽。`_open_session()` 负责「打开会话」：Claude 走 `claude --resume`，Harness 只唤前台（桌面端不支持按会话直达）；G3 起按钮按 manifest 的 `can_open` 门控（Cursor 不可开） |
| `ui/theme.py` | 563 | 八套配色（`PALETTES`，含 auto / custom 共 10 项 `THEME_NAMES`）、字体、`G` 图标码位 |
| `ui/glass.py` · `ui/shape.py` · `ui/anim.py` · `ui/nav.py` | 237 / 298 / 64 / 236 | 毛玻璃取样、液态形状、弹簧、导航栏 |

### 服务层

| 文件 | 行 | 职责 | 外部依赖 |
| --- | ---: | --- | --- |
| `services/system.py` | 1239 | 音频设备、无线电、窗口枚举（托盘窗口唤出：`summon` 走热键、`show_from_tray` 发 Electron 托盘回调、`reveal` 只救可见窗口）、性能采样 | `pycaw`, `winrt` |
| `services/audio.py` | 557 | 音量 / 亮度（WASAPI、DDC-CI） | `pycaw`, `comtypes` |
| `services/weather.py` | 819 | 天气（8 个 3 小时步长 + 最多 5 天）+ 候选地点搜索 | Open-Meteo / OpenWeather / Photon / Nominatim |
| `services/clash.py` | 535 | Clash Verge Rev 状态、切节点、系统代理 | mihomo REST |
| `services/media.py` | 388 | 媒体会话 | SMTC (`winrt`) |
| `services/stocks.py` | 370 | 自选股行情与分时 | 腾讯财经公开接口 |
| `services/notify.py` | 975 | QQ / 微信 / 邮件提醒 | `wpndatabase.db`、HSHELL_FLASH |
| `services/feishu.py` | 617 | 飞书消息提醒：用户身份搜索接口轮询，不依赖客户端 | `open.feishu.cn` |
| `services/feishu_calendar.py` | 315 | 飞书日历条：只读主日历（`/calendar/v4/calendars/primary`，路径经无 scope 探针实测）、选「下一场未结束」、会前提醒；令牌复用 `FeishuService.ensure_token()` | 复用 `core/bg`，QTimer 主线程 |
| `services/clipboard.py` | 338 | 剪贴板历史（跳过密码管理器标记） | Win32 |
| `services/translate.py` | 355 | 翻译服务：DeepSeek / 有道分流 | httpx |
| `services/youdao.py` | 261 | 有道智云客户端（NMT + 大模型 SSE） | `openapi.youdao.com` |
| `services/usage.py` | 202 | 用量统计（DeepSeek 余额、Codex 会话） | `~/.codex/sessions` |
| `services/agent/model.py` | 139 | `AgentSession` / `AgentUsage` / 五种状态 / `fmt_tokens` / `total_of` / `provider_full_name`（G3 起为 manifest 的回退表） | — |
| `services/agent/providers.py` | 1075 | G3.2 契约（`BaseProvider`：manifest + `events`/`is_running` hook）+ 三家实现：`ClaudeProvider`（`~/.claude/projects/*.jsonl`）、`DshProvider`（`~/.dsh/storages/session_projcache/sessions/*.json`）、`CursorProvider`（新版读 `Cursor/User/globalStorage/conversation-search.db` 清单 + `~/.cursor/projects/*/agent-transcripts/<id>/<id>.jsonl` 正文，旧版退回 `workspaceStorage/*/state.vscdb` key 发现式；turn 语义来自正文 `turn_ended` 行），只读、只 `scandir` 逐层 | 本地文件 |
| `services/agent/service.py` | 219 | 两阶段扫描（后台 `probe` → 扇出 `scan`）、代次取消、按路径增量缓存（键从注册表派生）、`provider_meta()` manifest 转发 | 复用 `core/bg` 线程池 |
| `services/agent/watch.py` | 214 | Agent 守望：`diff_rounds` 两轮对比出「说完/失败」事件（turn_done 口径在各 Provider `events()` hook，G3）、`running_count` 脉搏口径（同走 `is_running()` hook）、`AgentWatch` 定时拉取发信号 | 复用 `core/bg`，QTimer 主线程 |
| `services/netease.py` · `lyrics.py` · `mailcheck.py` | 197 / 172 / 334 | 网易云日志、歌词、IMAP 未读（`mail.imap` 可同时配多个账户，逐账户记水位） | 本机日志 / LRCLIB / IMAP |

### 其它

- `live/` 1 888：实时字幕流水线（WASAPI loopback → VAD 断句 → sherpa-onnx 识别 → 翻译）。识别模型不随包发布，按需下载，清单见 `floatisle/live/models.py`。
- `learn/` 728：分词（fugashi + unidic-lite）、离线词典（SQLite）、单词本。
- `snip/` 2 148：截图覆盖层、点击选中指针所在窗口（`capture.window_at`）、7 种标注、贴图窗口、长截图（手动滚动 + 逐帧拼接）、快捷键录制；也负责「把剪贴板内容钉到屏幕上」。**懒加载**，不进启动路径。
- `tests/` 1139 个用例，见[第 7 节](#7-质量门)。

---

## 6. 配置与数据契约

### `config.json`

- 位置：项目根目录（安装版是安装目录）。**不进仓库**（`.gitignore` 已忽略），模板是 `config.example.json`。
- 结构以 `DEFAULTS`（`floatisle/core/config.py`）为唯一事实来源。**新增键必须同时改三处**：`DEFAULTS`、`config.example.json`、README 的配置段。这三处脱节过一次（示例缺 `snip` 段），排查了半天。
- 加载时 `_merge(DEFAULTS, user)` 深合并：用户配置里多的键保留、少的补默认。`alerts` 是唯一不做深合并的键（怕把用户清空的告警表又填回来）。
- 写入：先写 `.tmp` 再 `os.replace`，中途断电不会留下半截文件。
- **热生效 / 需重启**：设置页每行都标了。真正需要重启的只有 `island.auto_cycle_s`（`QTimer` 在启动时一次性算好）。

### `data/`

| 路径 | 内容 | 是否可删 |
| --- | --- | --- |
| `data/crash/*.log` | 会话日志（保留 40 个） | 可 |
| `data/clips/` | 剪贴板里的图片 | 可 |
| `data/snips/` | 截图默认保存目录（可改到别处） | 可 |
| `data/wordbook/wordbook.db` | 单词本（SQLite） | **不要** |
| `data/clipboard.json` | 剪贴板历史（**明文**） | 可 |
| `data/translate_history.json` | 翻译历史（30 条，暂无 UI 读取） | 可 |
| `data/messages.json` | 消息历史（**明文**，含 QQ 正文；隐私模式下只留发送者） | 可 |
| `data/mail_seen.json` | IMAP 已读水位（UIDVALIDITY + 最后 UID），删了会重新建基线、不重复提醒 | 可 |
| `data/floatisle.lock` | 单实例锁 | 可（退出后自动释放） |
| `data/favicons/` | 启动器里的站点 / 网络图标缓存（保留 240 个，按 mtime 淘汰） | 可 |
| `data/floatisle.log` | stdout/stderr 重定向 | 可 |

`data/` 整个目录在 `.gitignore` 里——里面有 API Key 附近的上下文、剪贴板全文、截图。**任何时候都不要把 `data/` 或 `config.json` 提交上去**，也不要贴进 issue。

### 注册表

只碰 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\floatisle` 一个值，用于开机自启。

- 写入后**读回校验**，不一致就回退开关并提示。
- 卸载程序只删自己写的这个值，删除前比对命令字符串。
- 自启命令优先用 PE 子系统为 GUI（`0x5C` 处 == 2）的 `pythonw.exe` 直连，不再依赖 WSH——`wisland.vbs` 那套会被组策略或安全软件拦掉。

别的地方一律不动。

---

## 7. 质量门

提交前必跑：

```powershell
cd D:\wisland-src
& .\.venv\Scripts\python.exe -m compileall -q floatisle
& .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" --buffer
```

当前基线：**1139 个用例全过**（约 3 分钟），`compileall` 返回 0。

| 测试文件 | 用例 | 覆盖 |
| --- | ---: | --- |
| `test_youdao.py` | 23 | 有道签名、分块、NMT/LLM、错误码、provider 切换、`TranslateService` 路由 |
| `test_agent_model.py` | 18 | `fmt_tokens` 边界（`None`/`0`/万/K/M）、`total_of` 缺项、五种状态标签 |
| `test_agent_providers.py` | 94 | DSH 三态真值表 9 行 + 4 类类型异常、Claude usage 主源七情形与兜底去重、cwd 取末值、坏行阈值、增量缓存与淘汰；契约 5 例 + hook 语义 8 例；Cursor 旧版 state.vscdb 7 例 + 新版 conversation-search.db/正文 JSONL 8 例 |
| `test_agent_service.py` | 27 | 两阶段扫描、`expected=0` 也要放 `_busy`、代次丢弃迟到结果、`close()` 幂等、缓存三种淘汰结局、排序 |
| `test_agent_page.py` | 77 | 布局身份、3 项 Provider 筛选、搜索与两种排序、选中项与详情联动（默认收起 / 点开 / 再点收回 / × 收起）、详情操作（复制 Session ID / 复制目录 / 打开目录）、窄宽度二选一布局、`refresh_s` 三值语义、`close()` 后迟到 `_render` 不碰控件、五种空态优先级、相对时间、截断时每家 Provider 至少留一条、can_open 门控 6 例 |
| `test_usage.py` | 6 | 用量解析、Codex 会话计数、错误映射 |
| `test_lyrics.py` | 4 | 歌词时间轴、翻译合并 |
| `test_codex_process.py` | 2 | Codex 进程识别 |
| `test_desktop.py` | 4 | 屏幕 / 缩放换算、位置固定与禁拖 |
| `test_edge_strip.py` | 1 | 收起态细边命中 |
| `test_mail_dedupe.py` | 12 | 邮件标题提取、同题不同信各自提醒、QQ toast 与 IMAP 跨来源合并 |
| `test_mail_accounts.py` | 16 | 多邮箱迁移（不销毁授权码）、`_accounts()` 逐账户生效、单账户炸掉不牵连别人 |
| `test_config.py` | 16 | 配置：坏根 / 损坏文件抢救（先救再覆写）、形状不符回落默认、int/float 互换、bool 不算数、未知键保留、`alerts` 整体替换不深合并、坏版本号不炸、blur 迁移只动旧默认、单邮箱迁列表不丢授权码、usage→agent 页键迁移、`agent.enabled` 只在旧默认时补 cursor |
| `test_longshot.py` | 10 | 长截图拼接、工具栏与滚轮方向 |
| `test_snip_window.py` | 17 | 截图「点击选中窗口」：`window_at` 假窗口表验证 Z 序 / 本进程 / cloaked / 最小化 / 穿透窗 / 桌面过滤与 DWM 边界回退 + 真机冒烟；offscreen Overlay 点击选窗 / 桌面选整屏 / 拖拽自由选区 / hover 跟踪与清除 |
| `test_clip_pin.py` | 8 | 剪贴板文本→卡片图、`pin_clip` 落点、工具条浅色底与深色图标 |
| `test_weather_geo.py` | 44 | 地理编码排序（行政中心压过村/山）、Photon 摊平与限流降级、候选标签与上级行政区、`search_candidates` 过期结果丢弃、缓存、`add_place` 判重、`relocate()` 覆写坐标 |
| `test_absorb.py` | 29 | 可吞噬：拖入负载识别与分发（文本去 HTML/实体、MIME 判别本地文件 / 远程图片 / 网页 / 多文件） |
| `test_custom_theme.py` | 49 | 自定义渐变解析：rgba 列表、长短 hex、越界钳制、非法值回退 |
| `test_favicon.py` | 12 | 站点地址归一、图片格式嗅探、占位图识别、`<link rel=icon>` 挑选、深色图标判定、图标缓存 |
| `test_msg_row_click.py` | 8 | 消息列表行的按下 / 点击 / 右键菜单命中（单行约束、跨行释放不误触、行外事件交还岛） |
| `test_pages_extra.py` | 8 | 剪贴板搜索过滤、翻译历史筛选与回填、消息按来源筛选、截图画廊按时间排序 |
| `test_settings_page.py` | 14 | 设置页：左栏十组、单组互斥与还原、组计数=行数、搜索摊平带头部 / 卡粒度 / 空查询回组 / 无命中横幅、回滚还原子行、隐藏卡不可搜、内容放得下忽略滚轮、弹簧滚动收敛与外部吸附、数字框文本过构造存活 |
| `test_resilience.py` | 11 | 韧性：字幕缺依赖 / 缺模型报错不炸且 `start_listen` 不重入、标记失败降级为不可点块、Agent 目录权限拒绝友好且坏项目不牵连、死流上 note 存活、无流钩子空操作、线程钩子不吞 SystemExit |
| `test_rest.py` | 10 | 休息教练：触发顺序（表情→鼓起→气泡）、静默与 AFK 重置、无输入不累计、活岛关闭 / 全屏跳过、开关启停、非法数值回退 |
| `test_agent_watch.py` | 14 | 守望 diff（Claude 转入 completed / DSH active→idle / 补写不重报 / 新会话静默 / error 只发一次 / token 只报 native）、脉搏计数口径与窗口边界、AgentWatch 基线与 Provider 失败转移；G4 复审：HMAC 匿名（同 id 稳定 / 16 位 / 密钥落盘复用） |
| `test_feishu_calendar.py` | 15 | 事件解析（真实形态 timestamp+timezone、全天与已取消跳过、坏 timestamp 与 end≤start 丢弃、整数 timestamp 兼容）、选「下一场未结束」、主日历 id 提取（实测 `data.calendar_id` 单形）、开关 off 发布空、need_auth、提醒每事件一次且窗口外与 ahead_min=0 不发 |
| `test_plugins.py` | 71 | 插件装载：空配置零开销、未启用不 import（哨兵文件）、setup 炸掉不牵连、缺 setup 跳过、页面 key 撞车只丢该页（跨插件先来后到）、同名外部让位内置、真 `Page` 子类集成、`set_enabled` 配置增删；P1 上下文门面：`plugin_id` / `api_version` 只读、日志带 `plugin/{id}` 前缀（note/warn 分档、exception 带栈）、日志设施炸掉不影响加载、宿主属性透传含后挂的 `ctx.island`、包目录插件同样拿到门面、上下文错误逐插件隔离、setup 写自定义属性经门面落到宿主且页面读回（写透传，身份字段仍拒写）；P2 独立配置：缺键默认值与惰性零 IO、写后落盘重读、两插件同键隔离且无跨命名空间入口、setup 用 `ctx.config` 而 cfg 一尘不染、禁用 / 移除插件配置保留、缺失与损坏抢救（含根非对象）、写失败抛 OSError 并诊断、类型闸门（tuple / 非有限 float / 非 str 键 / 深嵌套拒绝）、并发写终态一致、delete 幂等不动文件、门面 config 入口锁定；P3 生命周期：setup→start→stop 时序与逆序清理、无钩子旧插件、on_start / on_stop 抛错隔离、on_start 失败者仍拿 on_stop、幂等单次闸、setup 失败与未启用不进钩子、慢钩子全部执行（不构成时长限制证明）、states 快照与 list_all 字段；P4 事件与后台任务：订阅收载荷与主线程回调（跨线程发射投递回主线程）、退订 / 退出统一退订与设施关闸、载荷隔离、回调异常隔离带插件 ID 诊断、未登记 / 保留 / 越界命名空间与不可调用回调全拒、同命名空间发布、重复订阅去重、同名递归拒绝与 8 层嵌套上限、来源服务缺失明确报错；任务提交 / 结果 / 状态、排队真取消不执行、运行中协作取消请求、失败隔离带诊断、在册上限 16 拒绝且按插件独立、stop_all 请求取消 + 拒新提交 + 钩子照跑不等待、退出不 join 卡住任务、空插件零新增线程；复审修正：submit 与 close 并发竞态（关闸后必拒 / 全部可取消 / 无遗留在册 / 无重复登记）、提交失败回滚登记、工作函数开局即拿到句柄并响应取消、接线失败（服务缺失 / connect 炸）回滚且修复后重订成功、其他订阅不受影响；P7 矩阵补测：enabled 残留指向已移除插件被忽略（其余照常加载）、缺页面字段的返回对象被丢弃而同插件合法页保留 |
| `test_plugdeps.py` | 56 | P5 依赖声明与检查：版本解析与全序（尾部零归一、预发布 dev<pre<post、本地版本排序）、运算符表（`==` `!=` `>=` `<=` `>` `<` `~=` `===` `==1.2.*` 通配、裸版本读作 >=）、约束语法（空 / `*` 放行、子句不完整拒绝、不可解析版本串绝不给「满足」）；PEP 503 规范化与导入名别名（`yaml`→pyyaml、`PIL`→pillow）、运行时环境快照键全规范化；元信息路径规则（目录型 `plugin.json` / 单文件型同名 `.json`）、缺失合法、坏 JSON / 顶层非对象 / id 不一致 / 13 类字段类型错误逐个校验；六种状态逐项（Python 满足与不符、当前版本未知判 unsupported、包缺失 / 版本不符 / 已装版本不可解析、`isolated` 判不支持、`api_version` 不等、依赖插件存在 / 缺失 / 未启用）、报告首个状态先到先得而 reasons 全留、`to_dict` 出参副本；拓扑排序（无依赖保持名序、依赖先行、环与环下游 blocked 且原因带路径、自依赖、集合外依赖不成边）；真管理器端到端（阻断插件一字节未执行而同批正常插件 loaded、Python 不符 / isolated / 坏元信息均不 import、插件依赖决定 setup 顺序、依赖未启用只阻断不自动启用、双环双双 blocked、环境零改动含 `subprocess` 未被调用且 `sys.path`·`sys.modules` 不变、未启用既不检查也不执行、`list_all` 对未加载插件暴露元信息、无元信息插件照常加载） |
| `test_plugin_ui.py` | 46 | P6 外部插件体验：列表不执行未启用代码（`.flag` 哨兵）、单文件 / 包目录 / 无 manifest 回退显示、坏 manifest 不拖垮列表、九态推导与 `running_disabled`（关开关不卸载，「仍持有资源」按 `setup()` 是否完成判定）、失败 / 阻断态「详情」写崩溃日志、重扫只读目录不执行代码、八套色板状态行对比度 ≥2.0、开关写配置无回归；`ExamplePluginTests` 把 `examples/plugins/` 当生产代码钉住（真加载 / 钩子真跑 / 码位存在 / manifest 声明的发行名真装着） |
| `test_island_schedule.py` | 7 | Island 调度集成：展开态停表后 bump / 染色唤醒并收敛、时钟视图零推进表情而形象视图推进、细边停表与表情冻结 |
| `test_living.py` | 12 | Living 活动判定与 step 推进集对齐（五组弹簧离靶即活动、收敛即安静）、`effects_changed` 真变化才发 |
| `test_petface.py` | 14 | PetFace 推进与绘制分离：paint 前后状态逐位不变、时钟视图不空推、全表情渲染；G5 poke（开心系轮换 / 回调隔离）与靠近换脸 6s 节流 |
| `test_life_model.py` | 24 | LifeCore 领域模型：边界裁剪、白名单拒绝、frozen 不可变、AST import 纯净 |
| `test_life_kernel.py` | 44 | LifeCore 内核：惰性衰减与休眠封顶、去重 / 过期 / 乱序 / 合并收益、冷却 / 抢占 / 概率门、种子复现、异常整批回滚、复位重建 rng、系统·提醒档（G2 修订）轻微正影响与优先级 2 轻回应；G2.2 T2 按类自主节奏窗（首问排班、三档窗口首演、事件-询问共用冷却、10h 频率钉子、一次一决策） |
| `test_life_host.py` | 109 | G2 生命感适配层：九类 payload→event 字段、RecentGate 语义合并键（按应用/账号/代码/提供方分键）、BEHAVIOR_FACES 映射与白名单离屏校验、`apply_decision` 单适配器异常隔离与独立限频诊断、LifeHost 开关门 / 合并窗 / 双形象 / wire-unwire / 诊断限频 / 开关关闭复位、暂停不清曲目身份、真内核→真 PetFace 全链路、表情时刻（借形象视图演完即还）；G2.2 T1 情绪调制（候选池分布 / 时长调制 / 种子可复现 / 无快照回退）、T2 顽皮加权 |
| `test_life_leads.py` | 18 | G2.2 T3 Life Leads：察觉期借视图不弹气泡、直显路径零变化、合并计数不重播察觉（普通气泡覆盖不合并、音量条永不合并）、leads 气泡全程要帧与静态气泡入场后释放、过期补帧 singleShot 的 arm/替换/触发、`leads_available()` 判定链、三种气泡离屏绘制冒烟 |
| `test_skits.py` | 29 | Pet Life 2.0 表情小剧场：剧本生成（表情可画 / 时长区间 / 同种子复现 / 先看哪边与开心款随机）、PetFace 生命周期（逐步推进与结束、同刻至多一场、flash / surprise / 靠近打断、剧场视线覆盖、冻结自愈、演出中照画）、`SkitDirector` 排期口（概率 / 在册 / 同名与全局冷却 / 深夜窗 / 复位）、宿主分派（自主决策升级双脸小剧场、排期拒绝落回原 flash、事件优先级不拦截、G4 摘要里程碑轮升级 joy 与拒绝回退、深夜加场、细边不演、替身脸回退、关闭复位、借视图） |

**测试注意事项**：

- 必须用 `-m unittest discover -s tests -p "test_*.py"`。加 `-t .` 会报 `Start directory is not importable`（`tests/` 不是包）。
- 涉及配置的用例一律 `cfg.set(..., save=False)`，并在 `tearDown` 还原——`save=True` 会污染真实 `config.json`。
- Qt 相关用例用 `QT_QPA_PLATFORM=offscreen`，并在 `setUpClass` 里先建 `QApplication`。
- `FakeIsland` / `FakeSvc` 这类替身写在测试文件里，**不要为了测试给生产代码加钩子**。
- `Segmented` / `Switch` 这类自绘控件在离屏测试里必须用 `QTest.mouseClick`；手搓 `QMouseEvent` 的坐标判定不可靠。

**人工验证**（自动化测不到的部分，改完对应模块手点一遍）：

| 改了 | 手点 |
| --- | --- |
| `ui/island.py`、`ui/shape.py`、`ui/glass.py` | 展开 / 收起 / 拖到四条边 / 换屏 / 换主题，看有没有残影和跳变 |
| `ui/pages/*` | 每个页面开一次，改一项设置再改回来，看有没有卡顿 |
| `services/*` | 对应页面打开一次，看有没有报错弹窗 |
| `snip/*` | `F1` → 悬停看指针处窗口高亮（桌面上是整屏）、单击选中整个窗口 → 拖拽仍是自由框选 → 每种标注画一笔 → `Ctrl+Z` → `Enter` 确认 → `Ctrl+T` 贴图 → 滚轮缩放 → 中键关闭；框住一个网页正文按 `Ctrl+L` 看滚动拼接、中途点「结束」看是否照样交付 |
| `app.py` 的菜单 / 热键 | 右键菜单每一项点一次；四个热键各按一次 |
| 打包相关 | 走一遍[发版清单](#4-发版流程)的第 9 步 |

---

## 8. 维护文档里的截图

`docs/截图/` 下 19 张图全部是**真机截的**（`expressions.png` 除外，是离屏直绘）。程序改了外观就要重拍，否则 README 会骗人——上一版 README 的图中导航栏只有 8 个图标，而代码里早就是 9 个。

### 为什么不能用常规截图

岛是**分层窗口 + 毛玻璃**：

- `QScreen.grabWindow(0)` 会把桌面、任务栏、其他窗口一起抓进来；
- `grabWindow(hwnd)` 和 `PrintWindow(PW_RENDERFULLCONTENT)` 抓到的是**全黑**——DWM 合成的内容拿不到。

### 可用做法

`scratch/` 下有一套脚本（该目录在 `.gitignore` 里，属于本地工具，不进仓库）：

1. **清场**：`Win+D`（`keybd_event` 发 `0x5B` + `0x44`），然后自己开一个无边框全屏窗口画渐变当背景——毛玻璃需要有东西可透，纯桌面太素。
2. **真交互**：`island.expand_mode` 设 `hover`，启动后 `SetCursorPos(宽//2, 8)` 把光标停在顶部热区，等 2.6 秒自然展开。**不要用 `always` 模式拍照**，主页右下角会显示「常驻展开」，和用户看到的不一样。
3. **定位**：先截「无岛基线」，再截「有岛」，**逐像素做差求包围盒**（阈值 12–14），按包围盒 + 16 px 裁切，最后 `scaledToWidth` 缩到目标宽。
4. **`data/crash/` 必须先清空**（整个目录，不只是 `*.log`）。只要 `alive.txt` 和 `exits.log` 还在，启动就会弹「上次异常退出」提示条并进画面。清理时机要在守护进程把记录写完**之后**（先等 pythonw 全退，再 sleep 1.5 秒，清两遍）。

### 清单

| 文件 | 内容 | 生成方式 |
| --- | --- | --- |
| `home.png` | 主页，晴空配色 | 悬停截图 |
| `theme_sky/light/dark/rouge.png` | 四套配色下的主页 | 悬停截图 |
| `stocks.png` `weather.png` `messages.png` `clipboard.png` `translate.png` `usage.png` `settings.png` `settings_dark.png` | 各页面 | 悬停截图，`island.last_tab` 指定页面 |
| `settings_custom.png` | 设置页「自定义渐变」编辑区 | 同上，`island.theme` 设 `custom` + 手写 `island.custom_palette` 两端色 |
| `subtitles.png` | 实时字幕有内容的状态 | 包装进程 + monkeypatch 喂演示台词 |
| `compact_clock/pet/music.png` | 三种收起态 | 光标甩到右下角保持收起 |
| `expressions.png` | 12 种表情 × 深浅两套 | 离屏直绘，弹簧先跑到稳态 |

截图脚本会临时改 `config.json`，**跑完必须写回原始字节**（`CFG.write_bytes(origin)`，包在 `try/finally` 里）。

---

## 9. 已知限制与技术债

按「影响用户」而不是「代码丑不丑」排序。修之前先确认值不值得。

### 影响用户的

1. **安装包未签名**：SmartScreen 拦截。需要代码签名证书，成本问题不是技术问题。
2. **只能单实例**：`QLockFile` 抢不到锁就打印「浮屿已在运行」并退出，不会把已有窗口拉出来。
3. **实时字幕的模型不在安装包里**：安装包只有 146 MB（不含任何 ASR 模型），模型在翻译页点「下载模型」按需下载（Whisper Tiny 104 MB 起）。下载器自研（`live/download.py`），走 `.part` 临时文件支持 HTTP Range 续传，下完按字节数校验，长度不符会删掉重下。
4. ~~**翻译历史只存不读**~~：已补「翻译 → 历史」页（ui/pages/tools.py 的 TranslationHistoryView），读取 data/translate_history.json，可搜索、点回填、清空。
5. ~~**`island.scale` 是死配置**~~：已于 2026-12-09 删除（`DEFAULTS` / `config.example.json` 同步；引用全查零读才动手，见 AGENTS §9.2）。

### 只影响维护的

6. ~~**`Config.changed` 是死信号**~~：已于 2026-12-09 删除。
7. ~~**`ui/pages/system.py` 里的 `TasksPage` 没注册**~~：已于 2026-12-09 删除（连同只有它用的 `WinCard`）。`PerfPage` 已接进导航（key `perf`，只在页面打开时采样）。顺带备案：`WindowService.close(hwnd)` 暂无界面用户（`list_windows` / `activate` 有托盘菜单与 Agent 页在用），服务保留。
8. **`app.py` 697 行且职责偏多**：页面装配、菜单、热键、自启、影像都在里面。真要拆，优先把「注册表 / 自启」（`_autostart_cmd` / `sync_autostart` / `set_autostart`）与「右键菜单」（`build_menu`）拆成 `core/startup.py` 和 `ui/menu.py`——但改动面大，收益只是好看，不急。
9. **`ui/island.py` 1457 行**：走位、弹簧、绘制、命中、热键混在一起。同理，不急。
10. **`data/floatisle.log` 只追加不轮转**：`run.pyw` 的 `_Tee` 没有上限，长期运行会一直长。量不大（正常一天几十 KB），但要知道它就在那儿。

### 明确不做的

- **不做自动更新**。安装包 146 MB，静默替换运行中的进程风险远大于收益。
- **不做多语言**。UI 文案是中文硬编码，抽 i18n 的成本与收益不成比例。
- **不为测试而重构 UI**。`ui/` 里的绘制逻辑用离屏渲染截图目检，不写像素级单测。
- **不建 Release**。仓库私有、无公开下载渠道，见[发版流程](#产物怎么处理)。
- **不接微信消息**。微信 4.x 的库是 SQLCipher，key 绑定账号且无公开格式；原生应用无 CDP 入口；它也不往 Windows 通知库写 toast。只剩任务栏闪烁，拿不到正文，不再投入。
- **不自动读 QQ / 微信的「显示窗口」热键**。微信 4.x 存 mmkv（`%APPDATA%\Tencent\xwechat\radium\users\<id>\mmkv\user_config_storage`，读时被 Weixin.exe 独占锁），QQ 的 `%APPDATA%\Tencent\QQ\PublicConfing\config.db` 不是 SQLite，注册表里也只有 `Install` / `InstallPath` 而没有热键。实测扫 10 099 个文件，370 处命中全是 webview / node_modules 噪声。所以走内置默认值（QQ `Ctrl+Alt+Z`、微信 `Ctrl+Alt+W`）+ `apps.restore_hotkey` 配置覆盖。
- **不用 `ntqq-notification://…subcmd=openEmail` 开 QQ 邮箱**。这条 URI 确实能被 `timwp.exe` 收下（`%TEMP%\Timwp.log` 每次都记 `http send success:1`，`127.0.0.1:9210/tencent` 回 200），但它只是把 QQ 那个「QQ邮箱提醒」独立窗口**选中 / 取消未读**：窗口本来就存在时会被激活，托盘态下则根本不显形；而 `ShowWindow(SW_SHOW)` 强显出来是白屏（Chromium 外壳没走自己的显示流程，`PrintWindow(PW_RENDERFULLCONTENT)` 才读得到内容），并且 QQ 重启后那个窗口压根不存在。改成直接把通知里带的 `https://wx.mail.qq.com/login/login?...&mailid=...` 交给浏览器——落地窗口的标题就叫「QQ邮箱」，和 Windows 通知中心点它的观感一致。
- **不破解 QQ / 微信本地库**。`nt_msg.db` 头部是 `SQLite header 3` + `QQ_NT DB` 的自定义封装，改 magic 读不出来；需要 QQ 进程里的 key，会引入 `cryptography` 这类依赖并显著撑大安装包。

---

## 10. 升级依赖

`requirements.txt` 只写下限，实际版本由 `packaging/windows-x64-constraints.txt` 钉死。升级流程：

```powershell
# 1. 放开下限后重新编译约束文件
& .\.venv\Scripts\python.exe -m pip install --upgrade uv
& .\.venv\Scripts\uv.exe pip compile requirements.txt -o packaging\windows-x64-constraints.txt

# 2. 装上试试
& .\.venv\Scripts\uv.exe pip install -r requirements.txt -c packaging\windows-x64-constraints.txt

# 3. 跑质量门 + 真机点一遍，再打包验证
```

**重点盯 PySide6**：Qt 的次要版本之间偶有行为变化（尤其 `QGraphicsEffect`、`QWidget.setMask`、高 DPI 换算）。升 Qt 之后必须手点灵动岛的展开动画与吸附，光跑单测发现不了。

**别升到 Python 3.13**：打包脚本硬校验 3.12（`packaging/build_installer.py`），因为要往 embed 目录塞 `win_amd64.pyd`，embed 官方只提供与解释器同版本的包。要升 Python 得同时改 `EMBED_SHA256` 与 `windows.iss` 里的路径。

---

## 11. 出问题时先看哪

| 症状 | 先看 |
| --- | --- |
| 闪退、没反应 | `data/crash/` 里最新的 `<时间>-<pid>.log`；读法见 [README 的「常见问题」](../README.md#常见问题) |
| 启动就退，没有日志 | 命令行跑 `python run.pyw` 看控制台；`run.pyw` 的 `_Tee` 没建起来时错误只在这里 |
| 提示「浮屿已在运行」但看不到窗口 | `data/floatisle.lock` 残留（进程被硬杀）；删掉重开 |
| 开机不自启 | 设置页开关是否灰；`HKCU\...\Run\floatisle` 的值是否等于 `_autostart_cmd()` 的输出（会话日志里有记录） |
| 设置项改了没反应 | 该行是否标注「需重启」；改的是不是死配置（见第 9 节） |
| 截图 `F1` 没反应 | 热键是否被别的程序占用；设置页「系统 → 热键 → 截图」是否为空 |
| 翻译报错 | 设置页「翻译」组：provider 是否选对、Key 是否填了、有道是否建成「API」类型应用（否则报 205） |
| 打包失败 | `check_payload()` 抛 `Local build path in <文件>`——说明有构建机绝对路径被带进 payload，通常是新增的第三方包里写死了路径 |
| 文档里的行号对不上 | 代码改过。本文的行号只保证在**当次发版**时正确，`grep 函数名` 比信行号可靠 |
