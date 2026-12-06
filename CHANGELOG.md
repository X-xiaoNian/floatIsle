# 更新记录

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)：主版本号在不兼容的配置 / 接口变更时递增，
次版本号在新增功能时递增，修订号只用于修复。

> **版本号已重置**：浮屿 FloatIsle 是从上游 `AsamiAkito/wisland` 1.3.0 重命名并重新起算的独立项目，
> 因此本文件的第一条正式版本是 `1.0.0`；`1.3.0` 及更早的提交属于上游历史，
> 只在下文「上游历史」里保留一行摘要，不再作为本项目的版本号使用。

## [未发布]

### 移除

- **小卫星整条线撤掉**（用户反馈「独立出来一个岛就没必要」）：长按分裂出的浮动小胶囊从来没
  比岛上的结果条多装一点东西 —— 岛收起态的 result 视图是 60 px 两行文字 + 工具键，卫星是
  40 px 一行字 + 一个叉，而落点就在鼠标旁 `(+14, +10)`，所谓「拖到任意位置」根本走不出岛边。
  代价却是一整套第二窗口生命周期（跨屏 DPR、分层窗口拖动、截图排除、穿透、焦点、回收时机）。
  - 删 `ui/satellite.py`（`Satellite` / `SatelliteHost` / `_clamp_to_screens`）、`ui/feed.py`
    （`SatelliteFeed`）、`ui/longpress.py`（`LongPress`）。
  - 删四处长按入口：消息历史、自选股、Agent 会话、译文卡片；删收起态长按岛本身分裂最近一条
    未读（`Island.long_press` 信号与 `lp_timer` 一并移除，`ui/island.py` 里的鼠标事件不再有
    dragghost 转发分支）。
  - `ui/living.py` 去掉 `MODE_SATELLITE` 及其合法转换，状态机剩 `idle` / `context` / `absorbing`。
  - `ui/absorb.py` 的 `_spawn()` 只保留「就地 `compact.show_result()`」，删掉吐卫星的回退分支。
  - `ui/dragghost.py` 删 `carry` 机制（直接拖着真窗口走），拖动会话只剩「幽灵 + 落点」。
  - 配置删 `island.living.satellites` / `max_satellites`，设置页「活岛效果」少一行开关。
    `_merge` 不删多余键，老 `config.json` 里留着的这两个键没有任何代码读，无害。

- 保留不动：剪贴板 / 外部文件拖进岛被吸入（`absorb` + `dragghost`）这条线一行未改。

## [1.5.0] — 2026-12-04

### 新增

- **活岛（Living Island）共享基础**：
  - `services/system.py` 加 `classify_foreground()` / `foreground_info()`：把前台窗口归成
    `ide` / `media` / `fullscreen` / `chat` / `other` 五类，只查白名单 exe，匹配不到一律 other。
    `ForegroundWatcher` 用 `SetWinEventHook(EVENT_SYSTEM_FOREGROUND)` 拿切换事件即时算一次，
    再用 800 ms 定时器兜底，只在分类真变时发信号（实测切换前台 < 100 ms 就出结果）。
  - `ui/shape.py` 加三个纯函数 `pulse()` / `bulge()` / `tint()`：前者返回喂给 `deform(wave=...)`
    的法向位移函数，`tint()` 只改 alpha。不传 wave 时原有拖拽 / 吸附路径逐字节不变。
  - 新建 `ui/satellite.py`：`Satellite`（活内容小胶囊，可拖动、双击回归、可跨屏）+ `SatelliteHost`
    （最多 N 颗、满了先回收最旧、可选写 `data/satellites.json`）。与 `snip/pin.py` 的
    `PinWindow` 是两套东西，PinWindow 一行未改。
  - 新建 `ui/living.py`：`Living` 状态机（`idle` / `context` / `absorbing` / `satellite`，
    非法转换会被拒绝并记日志），对外只暴露「尺寸倍数 / 形变波函数 / 染色层 / 要不要细边 / 透明度」，
    `island.py` 不判断前台窗口、不认识任何服务。
  - `core/ocr.py`：本地 OCR（Windows.Media.Ocr），QImage → 文字，常驻 `floatisle-ocr` 事件循环线程。
    截图工具条因此多一个「识别并翻译」（`snip/overlay.py` 的 `ACTIONS` 加 `ocr`），
    与拖入图片共用 `Actions.ocr_translate()` 同一条路径。
- **活岛阶段 A（形态记忆 + 活的视觉语言）**：
  - 前台是 IDE / 终端：收起态右侧显示运行中 Agent 数量（呼吸圆点 + 数字），形状略变细长
    （宽 ×1.05、高 ×0.93），不变色。Agent 数量由独立的 `AgentService` 在「前台是 IDE 且岛收起」
    时按 `agent.refresh_s` 刷新，展开或切走立刻清零。
  - 媒体正在播放：用封面主色给毛玻璃染色（强度 0.35，`dominant_color()` 缩到 12×12 取 HSV 加权），
    文字层后画不受影响。
  - 全屏视频 / 会议：压成 4 px 细边并整体 80% 不透明。此时不再走「全屏时隐藏」，想保留旧行为
    把「形态记忆」关掉即可。
  - 新消息：收起态胶囊鼓起 1.15 倍再回弹（两段弹簧，避免单次 `to()` 被自己覆盖）。
  - 小形象加三个瞬态表情 `devour`（吞噬）/ `chew`（吃）/ `spit`（吐出），由 `PetFace.flash()`
    触发、优先级高于 `surprise`，不进随机池，所以鼠标靠近不会突然蹦出来。
  - 设置页 → 外观 → 活岛效果：总开关 + 形态记忆 / 活视觉 / 可吞噬 / 小卫星 / 调试角标六项，
    关掉总开关后分类、形变、染色立即停机，岛完全回到 1.4.1 的样子（实测 `size_mul == (1,1)`、
    `wave is None`、`tint_layer is None`）。

- **活岛阶段 B（可吞噬）**：
  - 新建 `ui/absorb.py`：`Absorb.attach(island, living, satellites)` 之后，岛接到的拖放 / 剪贴板条目
    统一走 `absorb(payload)`。文本 → 翻译，图片 → OCR 再翻译，文件 / 文件夹 → 复用主页启动器
    （`P["home"].add_program()`，与点「＋」完全同源，重复项会明确提示）。
  - 吸入动画：`living.start_absorb()` 期间本体宽收 14%、高收 30%，收起态内容同时缩小 22% 并淡出，
    全程 280 ms，结束后按 `finish_absorb()` 回到上下文态或吐出小卫星。
  - 小形象在吸入瞬间随机切「吞噬 / 吃」（0.45 s），失败时切「困惑 / 吐出」（1.2 s）并浮一条
    「不支持 / 找不到这个文件 / 没有识别到文字 …」2 s，随后自动恢复原表情。
  - 岛内部拖出：剪贴板页的 `ClipRow` 可以拖到岛上（自定义 MIME `application/x-floatisle-item`），
    右拖动预览缩到 96×96。外部文件拖放保持原行为（规范里明确排除）。
  - 小卫星拖回岛上即融合：`SatelliteHost.hit_test` 接 `island._inside`，命中就播放回收动画并销毁窗口
    （实测融合后 `count == 0`、可见顶层窗口为 0，无残留）。

- **活岛阶段 C（长按分裂出小卫星）**：
  - 新建 `ui/longpress.py`：`LongPress` 判定「按下 400 ms、位移不超过 6 px」，`release()` 返回
    这次按下是否已被长按消费（消费掉的就不再当点击）。消息行 / 自选股行 / Agent 行 / 译文卡片
    都用它，移动超过阈值会自己取消，不会和点击打架。
  - 新建 `ui/feed.py`：`SatelliteFeed` 把长按的对象挂到数据源上 —— 消息挂未读数（跟
    `notify.counts_changed`）、股票挂行情（跟 `stocks.updated`）、Agent 挂会话状态（复用已有的
    Agent 扫描回调，不另开轮询）、译文挂当时那一段。更新一律来自现有信号。
  - 长按入口四处：消息页/主页的历史列表、股票页的自选列表、Agent 页的会话列表、翻译页的译文卡片；
    另外收起态直接长按岛本身，会把最近一条未读消息分裂出去（`Island.long_press` 信号，
    `lp_timer` 改为收起态按下时启动 —— 之前这个定时器只 stop 不 start，`_long_press` 是死代码）。
  - 小卫星落后于鼠标也不会丢：`_clamp_to_screens()` 按所有屏幕的并集夹位置，跨屏拖动正常。

### 修复

- **前台切换钩子每秒抛一次 TypeError，实际从未生效**：`ForegroundWatcher` 注册
  `SetWinEventHook` 时写成 `ctypes.WINFUNCTYPE(W.DWORD, W.DWORD, W.HWND, W.LONG, W.LONG,
  W.DWORD, W.DWORD)(self._on_event)` —— `WINFUNCTYPE` 的第一个参数是**返回类型**，于是
  只给 `WINEVENTPROC` 声明了 6 个入参（应 7 个），每次 `EVENT_SYSTEM_FOREGROUND` 回调都抛
  `TypeError: missing 1 required positional argument: '_ms'`（实测单次会话累积 19 条），
  形态记忆一直靠 800 ms 定时器兜底。返回类型改 `None`、入参补齐 7 个后钩子正常触发。
- **设置页「配色」一行的十档主题挤成一串**：`Row` 右列固定 240 px，原先用的是 `Segmented`
  分段条，每格宽度 = `240 / 项数`；主题加到十档后每格只剩 24 px，而最宽的标签要 60 px，
  于是十个标签全部溢出、互相压字（实测离屏渲染墨迹全部落在前两格里）。
  这一项改用 `Combo` 下拉框（与「邮箱类型」「有道模式」同一套控件），240 px 下文字可用
  宽度 206 px、最宽标签 60 px，留 146 px 余量。`SHORT_THEME` 同时补全 twilight / aurora /
  coral / ink / custom 五档的中文短名，此前会退回英文键名显示。
- **`THEME_NAMES` 里「胭脂撞色」的「胭」写成异体「脈」**（U+8108 → U+80ED），右键菜单与
  状态栏提示都跟着错。
- **「自定义」配色选了什么也改不了**：`island.custom_palette` 此前只有 `load_custom_palette()`
  读、没有任何写入路径，而 `default_custom_palette()` 就是「晴空渐变」的逐键复制品 ——
  选中后底色确实从当前档换成了天空蓝，但两端的渐变颜色无从调整，看着就像「选自定义没效果」。
  现在 `theme.py` 加了 `save_custom_palette()` / `reset_custom_palette()` / `custom_palette_raw()`
  与 `GRADIENT_PRESETS`，设置页「自定义」下展开编辑区：两个色块点开是带 Alpha 的取色器
  （`QColorDialog` 非原生模式 + 主题 QSS + 置顶），分别改写渐变起点 `tint` 与终点 `tint2`；
  两枚滑杆调两端通透度（拖动只重绘、松手才落盘）；「从预设起步」把晴空 / 暮光 / 极光 / 珊瑚
  任一档抓来当起点；「恢复默认」清空覆盖。切换档位时若已有自定义值保留、没有则继承当前档的
  渐变，不再无脑变成天空。
- **自定义渐变配深色时文字全看不见**：自定义色板原先固定 `text: [12,32,56]`（深蓝字），
  用户把渐变调暗以后深字压深底。现在文字 / 卡片 / 菜单 / 描边按渐变整体亮度自动在
  `_DRAPE_LIGHT` 与 `_DRAPE_DARK` 之间选一套（`gradient_is_dark()`，半透明色按 0.62 亮度折中）；
  用户手写的 `text` / `card` / `on` / `menu` 等键仍然优先。
- **「从预设起步」下拉框永远停在第一项**：它只建项、从不回填，改完颜色以后仍显示「晴空渐变」，
  和旁边色块里的实际色值对不上（截图时才发现）。现在 `_custom_box_update()` 按当前两端色值
  反查匹配的预设，一致就选中那一档，手改过则回到首项「自定义」；首项本身被选中时不改色板。

### 依赖

- `winrt-Windows.Media.Ocr` / `winrt-Windows.Graphics.Imaging`（4!10.0.28000.2957），连同
  `packaging/windows-x64-constraints.txt` 一起锁版本。用于本地 OCR，不走网络。

## [1.4.1] — 2026-12-04

### 修复

- **Agent 页「切到 Harness」唤出来的窗口点不动**：原先用 `ShowWindow(SW_SHOW)` 把
  DeepSeek Harness 从托盘强显出来，Win32 侧一切指标都正常（可见、前台、`WM_NCHITTEST`
  返回 `HTCLIENT`、没有窗口遮挡），但画面停在旧帧、hover / 点击 / 滚轮全被丢弃 —— Electron
  主进程并不知道窗口"已经可见"，Chromium 合成器据此停摆。现在改成替用户点一下托盘图标：
  对 `Electron_NotifyIconHostWindow` 发 `WM_APP+1`（icon id 0..15 逐个试到窗口真的可见为止，
  每次发完要留 ~50 ms 回读，因为 `show()` 是转到窗口侧异步执行的），让应用自己执行
  `show() + focus()`。实测唤出约 0.21 s，唤出后 hover / 点击 / 滚轮重绘恢复正常。
- `WindowService` 新增 `show_from_tray()` 与 `_notify_hosts()`；`reveal()` 的 docstring
  写明它只对「可见但最小化 / 被挡住」的窗口可靠，Electron 应用请改用 `show_from_tray()`。

## [1.4.0] — 2026-12-04

### 变更

- **Agent 页按设计稿重排版面**：「数据概览」的四格改成三行居中（中文标签 / 数值 / 英文副标
  「全部会话 · Active · Idle · Completed」），四格裸放在背景上；下面单独一张 Provider 分布卡，
  每家一行「圆点 + 全名 + 条数 + 占比 + 分色进度条」，条与条之间留出明显间距（原来行距 19，
  进度条几乎贴着下一行名称）。标题前的「01 / 02」编号去掉了 —— 页面一屏到底，编号只是占位。
- **会话详情面板去掉整块描边卡**：深色主题下它和左侧会话卡片叠成两道边框，很脏；现在只用
  一条 1 px 竖线分栏。Token 2×2 格子、信息行间距与字号一起收紧，「Token 使用情况」与
  「会话信息」之间补一条分隔线。
- **工作目录不再单独占一行**：改成挂在「项目」行尾的复制图标，面板高度不够时不再被裁掉，
  四行会话信息（项目 / Session ID / 创建时间 / 最后活动）现在能完整显示。
- Token 数值小于一万时按千分位显示（`8,200`），与设计稿一致；更大的数仍走 `K` / `M`。

## [1.3.0] — 2026-12-02

### 新增

- **飞书消息提醒，不用装飞书客户端**：消息页多一个「飞书」分类。走飞书开放平台的
  「搜索消息」接口（用户身份 `user_access_token`），每 20 秒拉一次新消息，取到完整的发送人、
  群名与正文，交给与 QQ / 微信 / 邮件同一条展示链（磁贴计数、气泡、历史记录）。
  配置在 `config.json` 的 `feishu` 段：App ID / App Secret / 检查间隔 / 授权回调端口 /
  跳过我发的 / 不提醒的会话。授权只需在设置页点一次「去授权」，之后靠 refresh_token 自动续期
  （**授权满 365 天要重新点一次**）。详细申请步骤见 README「需要额外配的」表。
- **消息列表支持多行正文**：一条消息的正文最多铺三行，超出在末尾省略；行高按实际字号算，
  分类名与时间在整行内垂直居中。折行在空格 / 连字符 / 中文标点处断开，不会把
  `lock-minutes` 劈成两截。

### 变更

- `notify.open` 增加 `feishu`：点飞书消息时用浏览器打开的网页版地址（留空则只清计数）。

## [1.2.0] — 2026-12-02

### 新增

- **主页启动器可自定义**：主页最底下那条原来固定只有「文件资源管理器」，现在点末尾的虚线「＋」
  就能加程序（可多选）、文件夹、网址，以及浮屿自己的动作（翻译剪贴板 / 截图 / 剪贴板 / 消息 /
  用量 / 设置）。**右键**任意一格：重命名、更换图标、上移、下移、从主页移除。图标默认取目标
  文件的系统图标，也可以自己指定图片或另一个程序。配置存在 `config.json` 的 `launcher` 数组里，
  一条一项（`path` 程序 / 文件夹 / 网址，`action` 浮屿动作，`name` 显示名，`icon` 可选）。

### 变更

- **毛玻璃帧率默认 30 → 12**：省电，动画观感差别很小。仍停在 30 的老配置会跟着降（`CONFIG_VERSION` 3）。
- **位置固定从下拉框改成滑块**：和同一张卡里的「自动轮换」一致，五项一眼看全，不用点开。
- **翻译页顶部可直接换源 / 目标语言**：原来是纯文本，现在两个下拉就在「文本 / 实时字幕 / 单词本」右边，改完与设置页「翻译方向」双向同步。
- **翻译页的服务切换按钮加长**（最小 128 px）：原来「有道 · 大模型」会被省略成「有道 · 大模…」。
- **设置 → 服务 → 翻译卡片的密钥区分两页**：选 DeepSeek 还是有道之后，下面的输入区跟着翻到对应那一页（DeepSeek Key / 模型，或 app_key / app_secret / 模式 / 子曰模型），不再一长串堆在一起。

### 修复

- **「添加程序」能把浮屿整个进程带崩**：启动器选程序用的是系统原生文件对话框，它会加载 shell
  命名空间扩展，和本进程毛玻璃线程反复 `SetWindowDisplayAffinity` 抢 DWM，最后在
  `python312.dll` 里以 `0xC0000005` 访问冲突退出（崩溃日志里主线程一直停在
  `home.py` 的 `pick_program`）。三处文件对话框改成 `DontUseNativeDialog` 的 Qt 自绘实现，
  并在对话框期间临时摘掉毛玻璃的自我排除。
- 翻译页的服务切换按钮文案被 `elidedText` 截断：`PillButton` 增加 `min_width` 参数，按需要给足最小宽度。

## [1.1.0] — 2026-12-01

### 新增

- **消息页点一下直接开应用**：点一条消息不再弹详情小窗，而是交给它所属的应用——QQ 唤出
  QQ 面板、微信唤出微信面板、邮件交给浏览器打开对应的网页版（QQ 邮件通知里带的链接直达
  那一封）。**右键**才弹原来的详情小窗。托盘里的应用靠模拟它自己的「显示窗口」热键唤出，
  热键在 `apps.restore_hotkey` 里配（QQ 默认 `Ctrl+Alt+Z`、微信默认 `Ctrl+Alt+W`）。
- **三种邮箱**：新增 `mail.provider`（QQ / 163 / Gmail）与 `mail.webmail`（自定义网址）。
  IMAP 服务器按类型自动填默认值（`imap.qq.com` / `imap.163.com` / `imap.gmail.com`，163 早已
  支持，因为连服务器时会先发 `ID` 命令），点开邮件时按账号域名决定开哪个网页版。
- **消息记录带正文**：读 Windows 通知库里的 `<text>` 第二段拿到 QQ 消息正文（QQ 需开
  「通知显示消息摘要」），记录发送者、群名与时间；新增隐私模式（只留发送者、清掉已存正文）、
  历史开关与条数上限三个设置项。
- **配置版本迁移**：新增 `CONFIG_VERSION` 与 `Config._migrate()`，改默认值时能把仍停在旧值的老配置
  升上来，用户自己调过的不动。

### 变更

- **毛玻璃帧率默认 8 → 30**：展开态动画更顺。老配置里仍是 8 的会自动升到 30。
- 右键菜单的勾选项从 `"✓  "` 文本前缀改成 9 px 圆点（绿显示 / 灰不显示），主题、展开方式等
  单选项统一走 `QActionGroup`。

### 修复

- **系统代理开关点了没反应**：磁贴原来对界面读数取反（`not self._clash.get("sysproxy")`），
  界面读数落后一轮轮询时会算出相反的目标值，写完磁贴不动、代理也没开。改为按注册表里的真实
  状态取反；开代理时摘掉 `AutoConfigURL`（PAC 优先于手动代理，留着就是假开启），关代理时还原；
  切换时先乐观推送一次，再后台写入并回读校验。
- **右键菜单看不出哪页是显示的**：`QMenu::indicator` 原来写 `width:0`，勾选标记被彻底隐藏；
  改成圆点后必须把尺寸与圆角写在 `:checked` / `:unchecked` 里，写在基规则上 Qt 会忽略。
- **QQ 面板唤出后点不动**：先前的唤出路径会 `ShowWindow(SW_SHOW)` 强显托盘窗口，QQ 的
  Chromium 外壳被强显后内部仍当面板在托盘里——画得出来却不吃鼠标，只有重启 QQ 才恢复。
  现在只走「可见窗口 activate → 应用自己的热键」两级，不再碰 `ShowWindow`。

## [1.0.0] — 2026-11-30

首个以「浮屿 FloatIsle」名义发布的版本。相对上游 `wisland` 1.3.0 的差异如下。

### 新增

- **设置页**（导航栏第九项，齿轮图标）：外观 / 服务 / 高级三组，把 `config.json` 里最常改的项
  做成可视化控件；行右侧控件统一 240 px 右对齐，密文字段用密码框，失败提示写回状态栏。
  设置项覆盖主题、展开方式、收起态、自动轮换、全屏隐藏、参与截图、穿透、细边、翻译服务与密钥、
  天气、翻译方向、识别模型、热键、手感参数、剪贴板条数、截图参数、开机自启。
- **截图 / 贴图**（`F1`）：冻结画面框选，7 种标注（选择 / 矩形 / 椭圆 / 箭头 / 画笔 / 马赛克 / 文字），
  `Ctrl+Z` 撤销、`Enter` 复制、`Ctrl+S` 保存、`Ctrl+T` 贴图；贴图支持滚轮缩放、双击 1×/2×、
  右键菜单调不透明度、中键关闭。实现说明见 [docs/snip.md](docs/snip.md)。
- **有道智云翻译**：文本翻译（NMT，按字符计费）与大模型翻译（SSE 流式，按 token 计费）两条通路，
  与 DeepSeek 在同一处切换（设置页 / 翻译页右上角按钮）。客户端在 `floatisle/services/youdao.py`。
- **崩溃记录**（`floatisle/core/crash.py`）：每次启动开一个会话日志，写入 Python 异常、线程异常、
  Qt 消息、原生崩溃栈（faulthandler）、心跳与退出码，落在 `data/crash/`；启动 3.5 秒后异常退出会在
  岛内提示「上次异常退出」。闪退取证的读法见 [README](README.md#崩溃记录)。
- **开机自启自愈**：`island.autostart` 成为单一事实来源，启动时按它补写
  `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\floatisle`；写入后读回校验，
  失败则回退开关并提示。自启命令优先用 PE 子系统为 GUI 的 `pythonw.exe` 直连，不再依赖 WSH。
- **GitHub Actions**：推 `v*` 标签自动跑测试、打包，产物留在 workflow 的 artifact 里
  （`.github/workflows/build.yml`）。本仓库不分发构建产物。
- **多语言翻译与识别**：翻译方向不再写死日译中。`translate.from` / `translate.to` 决定提示词、
  有道语言对与字幕识别语言，设置页「服务 → 翻译方向」两个下拉直接改；语言表在
  `floatisle/core/langs.py`（44 种，含粤语），「自动检测」交给模型判断。日语仍保留专用提示词
  （假名读音、俚语），其它语言走通用规则。
- **识别模型可选**（`floatisle/live/models.py`）：注册 7 个 sherpa-onnx 模型，按体积升序——
  日语 ReazonSpeech 73 MB、中文 Paraformer 小 82 MB、全语言 Whisper Tiny 104 MB / Base 161 MB、
  中文 Paraformer 228 MB、中英日韩粤 SenseVoice 240 MB、日语 Parakeet 656 MB。设置页选模型，
  模型不支持所选源语言时直接说清楚该换哪个，不再硬跑出错。

### 变更

- 项目更名：包名 `wisland` → `floatisle`，中文名「浮屿」；窗口标题、托盘提示、注册表键、
  日志名（`data/floatisle.log`）、锁文件（`data/floatisle.lock`）全部随之更新。
- README 按当前代码重写：功能、操作、配置、常见问题、效果图、隐私、开发七节，
  其中「隐私」逐条列出外发端点与本机读取的数据。
- `docs/` 下的截图全部重拍：导航栏九项、含设置页与深色主题，补股票 / 天气 / 消息 /
  剪贴板 / 翻译 / 用量 / 设置七张页面图，`expressions.png` 改为深浅两套 12 种表情。
- 新增 [docs/PROJECT.md](docs/PROJECT.md)：文档地图、项目边界、版本规则、提交约定、
  发版清单、代码地图（含 9 个页面的 key / 标题 / 高度）、配置与数据契约、质量门、
  截图维护方法、技术债、依赖升级、故障速查。
- 右键菜单最上方新增「设置…」，不需要再去点导航栏的齿轮。
- 打包脚本支持 `--version` 注入版本号（写入副本的 `floatisle/__init__.py`），
  安装包与运行时报告的版本从此一致。
- 新增 [docs/packaging.md](docs/packaging.md)：一次性准备、打包命令、八步流程拆解、
  安装包行为、每次发版都要跑的真机验证脚本、产物去向与已知限制。
- `dist/`、`build/` 加入 `.gitignore`，146 MB 的安装包不进仓库。
- **实时字幕的「下载模型」独立成按钮**：从「开始聆听」里拆出来，下载中按钮变「取消下载」并禁用开始，
  下完按钮消失，不再有误点一次就同时开播的路径；缺模型只会提示去下载，不会自己偷偷下。
- **「翻译」页可以加词**：输入框下面新增「加入单词本」，取选区里的词（没选就按源语言取第一个实词）
  弹释义。本地词典没装时用这句的译文当释义，不让加词卡在缺词典上；字幕里点词同样是这条路。

### 修复

- **自启关不掉**：上游 `set_autostart(False)` 先判断 `autostart_enabled()`（要求命令字符串完全一致）
  再删除，注册表里是旧命令时永远删不掉。现在无条件删除并读回校验。
- **导航栏压住右侧按钮**：无锚点时整组按窗口宽度居中，会把最后一个图标顶到右侧按钮下方；
  改为扣除右侧按钮占宽后再居中。
- **示例配置与 `DEFAULTS` 脱节**：`config.example.json` 缺 `snip` 段与 `hotkeys.snip`
  （本地新增键没同步），已补齐并逐键比对一致。
- **打包版本号为空**：`floatisle/__init__.py` 原本没有 `__version__`，打包后版本显示为
  `dev（未标记版本）`；现在源码里写基线值，打包时按 `--version` 改写副本。
- **字幕只有日语**：流水线、ASR 构造、提示词三处都写死 `ja`，换 `from` 也不生效；现在统一走
  `translate.from`，`FinalASR` 与 `Translator` 各自带上源语言。
- **模型下载覆盖整个模型目录**：下载器原来写死 Parakeet 一套文件，选别的模型会下错；现在按
  `models.files(model)` 取清单，`--model` 可传 `all`。

### 移除

- **本地安装版实例**：`D:\Wisland`（Inno Setup 装出来那份）已卸载删除，日常只跑源码树。
  安装包本身仍在维护，由 CI 按标签产出；本地要出包见 [docs/packaging.md](docs/packaging.md)。
- **上游 tag**：`v1.0.0`–`v1.3.0` 已从本仓库删除（`original` remote 里仍可查），版本序列重新起算。
- **Anki 导出与同步**：删掉 `floatisle/learn/anki.py`（AnkiConnect 客户端 + genanki `.apkg` 导出）、
  单词本的「待同步 / 已导出」状态栏、设置页 Anki 卡片，以及 `learn.deck` / `learn.ankiconnect_url` /
  `learn.auto_sync` 三个配置键。同时去掉 20 秒常驻的自动同步定时器与 `genanki` 依赖（依赖树少
  5 个包）。单词本保留本地 SQLite，加词与删除不受影响。

---

## 上游历史

以下版本属于上游 `AsamiAkito/wisland`，只作参考，不属于本项目的版本序列。

| 版本 | 摘要 |
| --- | --- |
| 1.3.0 | 用量页、收起态细边、Windows 安装包；尊重开始菜单组选择 |
| 1.2.2 | 减少定位访问；依赖缺失给出提示；实时字幕首次使用自动下载模型 |
| 1.2.1 | 开机自启改走 `wscript` + vbs，不弹终端、关窗不退出 |
| 1.2.0 | 实时字幕两行显示；歌词 / 字幕加宽；收起态播放键；打开停在上次页面；字幕历史上翻 |
| 1.1.0 | 网易云播放状态与滚动歌词；读取本地日志，收起态显示当前歌词 |
| 1.0.0 | 首个可用版本：一键安装脚本、播放控制、天气、蓝牙修复、60 fps 动画、股票行情 |
