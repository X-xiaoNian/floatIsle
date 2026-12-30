# 浮屿 FloatIsle — 给 AI 助手的项目约定

这份文件是**操作手册**，不是介绍。读完应该能直接改代码、跑验证、判断改完没有。
项目背景、功能清单、用户向说明在 `README.md`；版本规则、发版清单、技术债在 `docs/PROJECT.md`。
两份文档的口径与本文冲突时，**以源码为准**，然后顺手把文档改对。

---

## 0. 一句话

常驻 Windows 桌面的液态毛玻璃胶囊（PySide6 自绘，重度 Win32）。仓库根目录 `D:\wisland-src`，主线分支 `main`，当前源码版本 `1.0.0`。

- 运行环境：`.venv`，Python **3.12.10**，PySide6 **6.12.0**（打包脚本硬校验 3.12，别升 3.13）
- 入口：`run.pyw` → `floatisle/app.py:main()`
- 单实例：`data/floatisle.lock`（`QLockFile`，抢不到锁直接打印「浮屿已在运行」退出）

---

## 1. 改动落地后要自动重启（硬规则）

**凡是改到运行中的浮屿**——`floatisle/` 下的 Python、`config.json` 的默认值、QSS / 配色 / 尺寸——**改完自测通过就自动重启一次**，让新代码真正生效，不要问、不要等确认。

```powershell
# 1) 全杀（入口 / 主进程 / --guard 守护都要杀干净）
cd D:\wisland-src
Get-Process pythonw -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }

# 2) 重新拉起（工作目录必须是仓库根）
Start-Process -FilePath "D:\wisland-src\.venv\Scripts\pythonw.exe" `
              -ArgumentList "run.pyw" -WorkingDirectory "D:\wisland-src"

# 3) 确认起来了
Get-CimInstance Win32_Process -Filter "name='pythonw.exe'" |
    Select-Object ProcessId, ParentProcessId, CommandLine
Get-Process pythonw | Select-Object Id, MainWindowTitle, Responding
```

判据（三条都满足才算成功）：

1. 至少一个 `pythonw.exe` 带着 `run.pyw`，其中一个带 `--guard <pid>`；
2. 有进程的 `MainWindowTitle` 是 `浮屿 FloatIsle` 且 `Responding = True`；
3. `data/floatisle.log` **没有**出现本次启动新增的 traceback（`Get-Item data\floatisle.log` 看 `Length` / `LastWriteTime` 有没有动）。

注意：

- **不杀 `--guard` 会出乱子**：守护进程看到主进程消失会当成崩溃，往 `data/crash/` 写退出码，下次启动弹「上次异常退出」。
- **锁会挡路**：进程没退干净就拉起新实例，新实例会因 `QLockFile` 抢锁失败直接退出，看起来像「启动没反应」。杀完等 ~1 秒再起。
- **不要反复重启**。一次改动只重启一次；纯文档 / 注释 / 临时脚本的改动不重启。
- 重启会打断用户正在用的界面，所以只在「必须让新代码生效」时做。

---

## 2. 代码结构与依赖方向

```
app.py ──► ui/ ──► learn/ ──► live/ ──► services/ ──► core/
  │          │
  └──► snip/ ┴──► (ui.theme / ui.glass / ui.pages.system)   ← snip 反向用 ui，仅此
```

实测的跨包 import（2026-11-30 扫 `from ..x` / `from floatisle.x` 得到）：

| 包 | 依赖 |
| --- | --- |
| `core/` | 只依赖自己（`core/` → `core/`） |
| `services/` | `core/`、`services.notify`（只有 `translate.py` 用） |
| `live/` | `core/`、`services.usage`（`live/translate.py` 算 token 费用） |
| `learn/` | `core/`、`live/` |
| `snip/` | `core/`、`ui/`（`ui.theme` / `ui.glass` / `ui.pages.system`） |
| `ui/` | `core/`、`services/`、`live/`、`learn/` 与自己内部 |

**唯一不能破的两条**（犯了会循环导入，启动直接崩）：`services/` 不许 import `ui/`；`core/` 不许 import 任何业务模块。`snip/` 反向依赖 `ui/` 是既成事实（用 `ui.theme` 画字），别扩大它——尤其别让 `ui/` 去 import `snip/`，那才是环。

规模基线（统计方法见 8.2）：**88 个 .py、约 35 057 行**（仓库顶层 `plugins/` 另有 claude_panel 11 个 + agent_page 2 个插件源码文件，不计入此数）。

按包：`ui/` 15 369（25 = 顶层 17 + `pages/` 8） · `services/` 9 793（23 = 顶层 18 + `agent/` 5） · `core/` 4 087（11 = 顶层 8 + `life/` 3） · `snip/` 2 148（9） · `live/` 1 888（11） · 根 `app.py` + `__init__.py` 1 044（2） · `learn/` 728（6） · `plugins/` 空 `__init__`（1）。

行数是会变的，别背数字——`Get-ChildItem floatisle -Recurse -Filter *.py | ForEach-Object { ([System.IO.File]::ReadAllLines($_.FullName)).Count }` 现算。

仓库根目录长这样（找东西别乱翻）：

```
D:\wisland-src\
├─ run.pyw               入口（--guard 守护、无控制台重启、_Tee 日志）
├─ floatisle\            全部源代码（见上表）
├─ tests\                40 个 unittest 文件（1162 基线用例，含 test_claude_panel 插件测试）
├─ scripts\              download_models.py（拉 ASR 模型 / 词典）
├─ packaging\            build_installer.py + windows.iss + windows-x64-constraints.txt
├─ docs\                 PROJECT.md / packaging.md / snip.md / 插件\ + 截图
├─ plugins\              插件源码目录，**进仓库**（当前有 claude_panel/ 与 agent_page/）
├─ .github\workflows\    build.yml（打 tag 才出包）
├─ models\               ASR 模型缓存，**不进仓库**（当前只有 dict\）
├─ data\                 运行期状态，**不进仓库**（见 4.1）；其中 data\plugins 是指向
│                        仓库 plugins\ 的目录联接（junction）——主程序默认扫
│                        external_dir=data/plugins，联接让它零改动读到仓库插件
├─ scratch\              临时截图 / 草稿脚本，**不进仓库**
├─ .venv\                Python 3.12.10 + PySide6 6.12.0，**不要手改**
├─ config.json           用户实际配置，**不进仓库**（里面有 API Key）
├─ config.example.json   `DEFAULTS` 的对外镜像，必须同步
├─ config.backup.json    手工备份，代码不读它，**不进仓库**
├─ AGENTS.md             本文件
├─ README.md / CHANGELOG.md / LICENSE
├─ floatisle.vbs         无控制台启动器（自启回退用）
├─ setup.bat             建 .venv（PyPI 不通自动走清华镜像）
└─ requirements.txt      依赖（**纯 ASCII**）
```

`.gitattributes` 定了换行：`*.py` / `*.txt` 强制 `eol=lf`，`*.bat` 用 `crlf`，`*.vbs` 当二进制。**新加的脚本按这个走**，别让 `core.autocrlf` 把整文件标成改动。

**`plugins/agent_page/`（Agent 仪表盘插件，2026-12-10 轻拆）**：原内建页 `ui/pages/agent.py`（1591 行）整体搬入 `page.py`，import 改绝对路径；页面自建 `AgentService`、不碰宿主 ctx，`setup(ctx)` 返回 `[AgentPage(ctx)]`，页面 key 仍是 `agent`（导航/隐藏页/主页 usage 按钮跳转全部无感）。**守望 `services/agent/watch.py` 与 `services/agent/{model,providers,service}` 留守主程序**——生命感（LifeHost.on_agent）、收起态脉搏数字、设置页 Agent 卡仍直连 `ctx.agent_watch`，插件停用只丢仪表盘页。测试 `tests/test_agent_page.py`（77 个，CI 无插件目录时整类 skip）。

**`plugins/claude_panel/`（Claude Code 控制面板插件，2026-12-10 进仓库）**：独立小插件，主程序零改动——PluginManager 默认扫 `external_dir=data/plugins`，而 `data\plugins` 是指向仓库 `plugins\` 的 junction（重建命令：`mklink /J data\plugins plugins`，须在 `data\plugins` 不存在时执行）。Hook 落盘在 `data/claude_panel/`（inbox/processed/failed/history.json，**不进仓库**）；把 hook 挂进用户 `~/.claude/settings.json` 的片段在页面「复制 Hooks 配置」里，**不要代写该文件**。测试在 `tests/test_claude_panel.py`（CI 无插件目录时整文件 skip，不影响主程序基线）；设计文档在 `docs/插件/ClaudeCode控制面板-设计.md`。改插件代码同样走第 3 节质量门，测试用 `python -m unittest tests.test_claude_panel --buffer`。

最大的几个文件（行数为 2026-12-09 实测，会随改动浮动）：

| 文件 | 行 | 职责 |
| --- | ---: | --- |
| `ui/island.py` | 1927 | 主窗口：贴边、弹簧展开、毛玻璃、拖拽、命中、热键、页面栈 |
| `ui/pages/home.py` | 1920 | 主页 + 消息页（含 Life Leads 消息牵引的直显降级渲染） |
| `ui/pages/settings.py` | 1929 | 设置页（左栏十组索引 + 跨组搜索，`Row` 统一右对齐，含活岛效果、生命感开关与插件卡） |
| `ui/pages/tools.py` | 1239 | 剪贴板页 + 翻译页（含实时字幕视图） |
| `services/system.py` | 1239 | 音频设备、无线电、窗口枚举（含托盘唤出 `show_from_tray`）、性能采样 |
| `ui/compact.py` | 1479 | 收起态三视图（时钟 / 形象 / 音乐）+ `PetFace` 表情 + 活动气泡与 Life Leads |
| `snip/overlay.py` | 829 | 截图覆盖层与标注 |
| `ui/pages/info.py` | 908 | 股票页 + 天气页（含候选地点列表） |
| `ui/widgets.py` | 906 | 自绘控件（`Slider` / `Tile` / `Segmented` / `Card` / `LineEdit` / `ScrollArea`…） |
| `app.py` | 1029 | 装配、菜单、热键、自启、崩溃提示、G2 生命感接线 |

完整模块清单（想找东西先看这张表，别猜文件名）：

| 包 | 模块 |
| --- | --- |
| `core/` | `bg config crash langs life ocr plugin plugdeps __init__`（`life/` 是 G1 数字生命内核子包，`plugdeps.py` 是 P5 依赖检查，两者都纯标准库） |
| `services/` | `audio clash clipboard favicon feishu feishu_calendar lyrics mailcheck media netease notify stocks system translate usage weather youdao __init__` + `agent/` 子包（`model providers service watch`） |
| `ui/` | `absorb anim compact dragghost glass icons island life_host living lookup nav rest shape skits theme widgets __init__` |
| `ui/pages/` | `base home info settings shots system tools __init__`（`agent` 已轻拆为 `plugins/agent_page/`） |
| `live/` | `asr audio download http_util models paths pipeline segment service translate __init__` |
| `snip/` | `annotate capture filing hotkey overlay pin service __init__` |
| `learn/` | `dictionary dict_download service tokenizer wordbook __init__` |

关键约定：

- **16 个服务**挂在 `ctx.*` 上，全部在 `app.py:main()` 里按序构造（`app.py:234-251`）：`media audio brightness radio windows notify stocks weather clash translate lyrics clipboard mailcheck feishu live learn`，外加动作总线 `ctx.actions = Actions(ctx)`（`app.py:20`）。此后还陆续挂了 `ctx.rest`（休息教练）、`ctx.absorb`（可吞噬）、`ctx.feishu_calendar`、`ctx.agent_watch`（Agent 守望）、`ctx.perf`（性能采样）、`ctx.life_host`（生命感宿主，G2）——它们不在「16 个」的编号里，但同样在 `main()` 里按依赖顺序构造。
- **9 个页面**是 `app.py` 里 `main()` 的 `pages` 列表（其后还有 `PluginManager` 拼进来的插件页：claude_panel 与 agent_page，见仓库顶层 `plugins/`）。新页面 = 继承 `ui/pages/base.py` 的 `Page`（设 `key/glyph/title/height`）+ 加进这个列表，导航栏由 `Island.refresh_pages()` 按 `island.hidden_pages` 自动生成。
- 页面构造**需要 `ctx` 上全套服务**已就绪。想单独把某个页面拉起来验证，必须先把 16 个服务按 `main()` 的顺序都建出来，否则属性缺失。
- `floatisle/ui/pages/__init__.py` 是**空文件**，`from floatisle.ui.pages import HomePage` 一定失败。按模块导入：`from floatisle.ui.pages.home import HomePage`。
- 设置页的 key 是 **`cfg`**，不是 `set`。

### 2.1 服务表（`ctx.<名>` → 类 → 信号 → 线程）

| `ctx.` | 类 | 信号 | 自建线程 |
| --- | --- | --- | --- |
| `media` | `services/media.py:101` `MediaService` | `changed(dict)` `cover_changed(object)` | 常驻 `floatisle-media` |
| `audio` | `services/audio.py:22` `AudioService` | `volume_changed(float, bool)` | `AudioCapture(threading.Thread)` `audio.py:49` |
| `brightness` | `services/audio.py:350` `BrightnessService` | `changed(list)` | 自带 1 线程池 `floatisle-bright` |
| `radio` | `services/system.py:51` `RadioService` | `changed(dict)` | 常驻 `floatisle-radio` |
| `windows` | `services/system.py:341` `WindowService` | `notice(str)` | 无（同步枚举窗口） |
| `notify` | `services/notify.py:244` `NotifyService` | `notified(dict)` `counts_changed(dict)` | 无 |
| `stocks` | `services/stocks.py:155` `StockService` | `updated(dict)` `alert(dict)` | 无；`start()` 只在股票页在导航栏里时被调（`app.py:696`） |
| `weather` | `services/weather.py:218` `WeatherService` | `updated(dict)` `cities_updated(list)` `city_added(bool, str)` | 无 |
| `clash` | `services/clash.py:174` `ClashService` | `updated(dict)` `notice(str)` | 常驻 `floatisle-clash`（成功 1 s / 失败 3 s） |
| `translate` | `services/translate.py:110` `TranslateService` | `delta(int, str)` `finished(int, str)` `failed(int, str)` | 无 |
| `lyrics` | `services/lyrics.py:70` `LyricsService` | `ready(str)` | 无 |
| `clipboard` | `services/clipboard.py:121` `ClipboardService` | `changed()` | 无 |
| `mailcheck` | `services/mailcheck.py:76` `MailCheckService` | `new_mail(dict)` | 无 |
| `feishu` | `services/feishu.py` `FeishuService` | `state_changed(str, str)` | 无（`QTimer` 轮询 + 授权时临时起 `floatisle-feishu-auth`） |
| `live` | `live/service.py:50` `LiveService` | `status error partial segment live_zh final_zh level running_changed downloading_changed models_changed` | `live/pipeline.py:30` `Pipeline(QtCore.QThread)` + 4 个池 |
| `learn` | `learn/service.py:84` `LearnService` | `notice(str)` `changed()` | 无 |

`PerfService`（`services/system.py:768`，`updated(dict)`，常驻 `floatisle-perf`）挂在 `ctx.perf`（app.py:285），给 `perf` 页供数——不再算死代码。

### 2.2 页面表（`key` → 类 → 标题 → 高度）

| key | 类 | 标题 | 高度 |
| --- | --- | --- | ---: |
| `home` | `ui/pages/home.py:463` `HomePage` | 主页 | 240 |
| `msg` | `ui/pages/home.py:633` `MessagesPage` | 消息 | 270 |
| `stock` | `ui/pages/info.py:105` `StocksPage` | 股票 | 330 |
| `weather` | `ui/pages/info.py:443` `WeatherPage` | 天气 | 318 |
| `ctl` | `ui/pages/system.py:82` `ControlsPage` | 控制 | 180 |
| `perf` | `ui/pages/system.py:352` `PerfPage` | 性能 | 296 |
| `clip` | `ui/pages/tools.py:144` `ClipboardPage` | 剪贴板 | 400 |
| `trans` | `ui/pages/tools.py:568` `TranslatePage` | 翻译 | 330 |
| `cfg` | `ui/pages/settings.py` `SettingsPage` | 设置 | 380 |

**插件页**：`agent`（`plugins/agent_page/` `AgentPage`，标题 Agent，高 620，页内自建 `AgentService`）与 `claude_panel`（`plugins/claude_panel/` `ClaudePanelPage`）经 `PluginManager.load_enabled` 拼进导航；`plugins.enabled` 不含对应插件时该页不出现（`island.show_page` 对未知 key 直接忽略，主页 usage 按钮等跳转安全空转）。表头与构建细节见 §2.6 与仓库 `plugins/` 内各 `plugin.json`。

**死页面**：无（2026-12-09 已把从未注册的 `TasksPage` 连同其独占的 `WinCard` 删除，备案见 §9.2；新页面照 §2.2 页面表注册）。

### 2.3 UI 模块各自管什么

| 模块 | 职责 |
| --- | --- |
| `ui/theme.py` | `class G`（Segoe Fluent Icons 码位）、8 套配色 `PALETTES` + 10 项 `THEME_NAMES`（含 auto/custom）、字体 `ui_font` / `icon_font`、取色 API（`text` / `text2` / `text3` / `card` / `track` / `fill` / `accent` / `on_color` / `on_fg` / `glow` 呼吸灯 / `qss_color` / `menu_qss`）、`KIND_COLORS` |
| `ui/widgets.py` | 全部自绘控件：`Hoverable IconButton PillButton Label Slider Tile Segmented Sparkline Card ScrollArea LineEdit TextEdit` + `hbox/vbox/rounded_pixmap/glyph_pixmap/fmt_bytes/fmt_time` |
| `ui/island.py` | 主窗口：贴边与吸附、弹簧动画、`Backdrop` 组装、拖拽、命中测试、`paintEvent`、热键、页面栈、`locks` |
| `ui/nav.py` | 展开态左侧导航栏（图标 + 徽标 + 长按拖动） |
| `ui/living.py` | Living Island 状态机：**唯一**允许判断前台窗口、唯一持有活岛状态（尺寸倍数 / 形变 / 染色 / 细边），`context_changed` 信号给生命感与收起态脉搏 |
| `ui/rest.py` | 休息教练 `RestCoach`（ctx.rest）：GetLastInputInfo 量输入空闲，连续工作过久用气泡 + 表情提醒 |
| `ui/absorb.py` | 可吞噬：文本→翻译 / 图片→识别+翻译 / 程序→启动器的落点映射（拖动走 dragghost，不走 OLE） |
| `ui/dragghost.py` | 拖拽幽灵：分层窗口上 OLE 不可靠，用普通鼠标事件跟手预览 |
| `ui/icons.py` | 启动器图标统一取图（本地 / 程序 / favicon；下载落盘在 `services/favicon.py`） |
| `ui/compact.py` | 收起态三视图（`clock` / `pet` / `music`）+ `PetFace` 表情 + 活动气泡与 Life Leads 牵引动画 |
| `ui/glass.py` | 桌面取背景（离屏 DIB 抓屏 + 高斯模糊）、`exclude_from_capture`、`Backdrop` 节流 |
| `ui/shape.py` | 液态外形几何：`body_path/body_points/deform/poly_path/neck_path/drip_path` |
| `ui/anim.py` | 只有 `class Spring`（欠阻尼弹簧），所有动画都靠它 |
| `ui/lookup.py` | 划词 / 生词本弹窗 `LookupPopup`（挂在 `learn` 上） |
| `ui/pages/base.py` | `class Page`：`key/glyph/title/height` + `preferred_height/on_show/on_hide/want_focus` |
| `ui/life_host.py` | 生命感适配层（G2）：`evt_*` payload→LifeEvent 纯函数、`RecentGate` 合并窗、`BEHAVIOR_FACES` / `apply_decision` 表现适配、`LifeHost` 宿主（持内核、接信号、30s 问自主行为、`island.living.life.enabled` 开关）；Pet Life 2.0 起兼小剧场分派（自主决策 / Agent 摘要 → `SkitDirector` 排期升级成连贯小动作） |
| `ui/skits.py` | 表情小剧场（Pet Life 2.0）：peek / sleepy / joy 三份剧本生成器（每步=既有表情+可选视线覆盖+随机时长）与 `SkitDirector` 排期口（同名冷却 / 全局间隔 / 概率 / 深夜窗）；剧场由 `PetFace.update()` 既有节奏步进，无新定时器线程 |

### 2.4 三个功能子系统（`live/` `learn/` `snip/`）

这三块不走「服务轮询」那套，是独立的小流水线，改之前先认入口。

**`live/`（实时字幕）** —— 音频 → VAD 切句 → ASR → 翻译 → 界面：

| 模块 | 入口 |
| --- | --- |
| `live/service.py` | `LiveService`（门面，界面只认它）；`_LiveConfig`（从 `cfg` 的 `live.*` 读一份快照） |
| `live/pipeline.py` | `Pipeline(QtCore.QThread)`，四个池：final-asr(1) / draft-asr(1) / translate(4) / translate-live(1) |
| `live/audio.py` | `AudioCapture(threading.Thread)`（WASAPI loopback 或麦克风）、`list_devices`、`normalize_gain` |
| `live/asr.py` | `FinalASR`（sherpa-onnx Whisper）、`AsrResult`、`decode_wav` |
| `live/models.py` | `AsrModel` 注册表 + `resolve/selected/supports/choices/files/missing`；模型清单在这里加 |
| `live/download.py` | 模型下载（`progress` / `finished` 信号，`.part` + Range 续传 + 字节校验） |
| `live/translate.py` | `Translator`、`TranslationStream`、`system_prompt` / `build_messages` / `friendly_error`、`usage_cost` |
| `live/http_util.py` | `make_client`（统一带系统代理与超时）、`system_proxy()` 读注册表、`is_local_url` |
| `live/segment.py` | `Segment`（一句字幕的数据结构） |
| `live/paths.py` | `models_dir()`，模块级 `MODELS` |

模型**不进仓库也不进安装包**，第一次开会提示下载。`scripts/download_models.py` 可以提前拉。

**`learn/`（划词 / 生词本）**：

| 模块 | 入口 |
| --- | --- |
| `learn/service.py` | `LearnService`（`notice` / `changed`）、`grab_player_image()`、`_find_window()`、`meaning_for_card()` |
| `learn/tokenizer.py` | `tokenize(text) -> list[Token]`（fugashi + unidic-lite，`available()` 判是否装好）、`kata_to_hira` |
| `learn/dictionary.py` | `Dictionary`（`get()` 单例）、`Entry`、`_render` 处理 HTML / 结构化词条 |
| `learn/dict_download.py` | `download_recommended(progress)`，从 GitHub releases 拉词典 |
| `learn/wordbook.py` | `Wordbook`（`get()` 单例）、`Card`、`save_wav`；落 `data/wordbook/` |

**`snip/`（F1 截图与贴图）**：

| 模块 | 入口 |
| --- | --- |
| `snip/service.py` | `SnipService`（`ctx.actions.snip` 懒加载它）、`empty_working_set()`；贴图列表、自动复制、清理 |
| `snip/capture.py` | `grab_desktop`（虚拟桌面位图）、`window_at`（指针处窗口定位，「点击选中窗口」用）、`foreground/restore_foreground/force_foreground` |
| `snip/overlay.py` | `Overlay`（全屏覆盖层）、`SnipSession`、`Toolbar`、`_Btn`；鼠标/键盘交互都在这里 |
| `snip/annotate.py` | `make/grow/rect_of/draw_items`，箭头与马赛克 |
| `snip/filing.py` | `save_png`、`unique_path`（文件名前缀「截图」） |
| `snip/pin.py` | `PinWindow`（贴图窗口，`closed(object)` 信号） |
| `snip/hotkey.py` | `HotkeyGrab`（`captured(str)`）、`key_name` / `combo_text` |

### 2.5 代码风格（跟着现有文件走，别另起一套）

仓库**没有** `pyproject.toml` / `ruff.toml` / `.editorconfig` / `mypy.ini`，也不装 ruff、pyflakes、mypy。风格全靠现有代码和这一节，**别新增格式化配置**，也别跑会重排全仓库的工具（一次 diff 上万行，别人的改动全被卷进去）。

| 约定 | 现状 | 怎么做 |
| --- | --- | --- |
| 文件头 | 80/88 个文件有 `# -*- coding: utf-8 -*-`；79 个文件第二行就是模块 docstring | 新文件照抄：coding 行 → 空行 → 一段说明「这个模块干什么、对外暴露什么」的 docstring |
| 类型注解 | 74/88 个文件用了 `->` 返回注解 | 函数签名带参数与返回值注解，复杂类型用 `X \| None` 而不是 `Optional[X]` |
| `from __future__ import annotations` | 78/88 个文件**有**（**11 个 `__init__.py` 里 10 个没有**） | 新文件必加，位置在 docstring 之后、其它 import 之前。空 `__init__.py` 不用加 |
| 导入 | 32 个文件用相对导入（`from .core import bg`） | 包内一律相对导入；只有 `run.pyw` / `scripts/` / `tests/` 用绝对导入 |
| 行宽 | 全仓 18 815 行里只有 306 行 >100 字符，15 行 >130（最长 155） | 目标 100 列，硬上限 130。超了就把参数换行，别缩成一个超长行 |
| 日志 | **基本不用 `logging`**：全仓只有 `services/usage.py:40` 一处（函数内 `import logging` + `getLogger(__name__).warning`，写库失败时用） | 会话内事件写 `crash.note()`（普通）/ `crash.warn()`（出问题），落在 `data/crash/` 当次日志里；`app.py` 用 `_log("note"\|"warn", text)` 包一层（`crash` 没装好时静默放弃）。新代码别引入 logging，它没有 handler，输出会掉进 `data/floatisle.log` 之外的黑洞 |
| `print` | 生产代码只有 4 处，**全部面向终端**：`app.py:206` 单实例退出、`core/config.py:195` 配置解析失败、`services/mailcheck.py:227` IMAP 检查失败、`ui/island.py:1367` 热键注册失败 | 只在「用户可能从控制台启动、必须看见」时用；其余走 `crash.*` 或界面 `activity()` |
| 异常 | 172 处 `# noqa`，其中 159 是 `BLE001`（`except Exception`） | 后台线程/轮询/收尾里的 `except Exception:  # noqa: BLE001` 是**有意**的（一个服务崩掉不能拖死整个 UI）。新增时要紧跟着记一条 `crash.warn(...)`，别静默吞 |
| 无 `if __name__ == "__main__"` | 全仓 0 处 | 入口只有 `run.pyw`；写验证脚本用 `tools/` / `scratch/`，不进 `floatisle/` |
| 命名 | 公共 API 无下划线；内部实现/一次性辅助用 `_xxx`（`_poll` / `_push_sysproxy` / `_RightClickHook`） | 沿用它。跨模块被 import 的才去掉下划线 |

### 2.6 `ctx` 是什么

`main()` 里建的是 `ctx = SimpleNamespace()`（`app.py`），然后把 16 个服务、`actions`、`pages`、`island` 逐个挂上去；`P = ctx.pages` 是页面字典的短别名。页面构造签名统一是 `XxxPage(ctx)`，**页面里不要读全局 `cfg` 之外的外部状态，一切走 `self.ctx`**。

`ctx.island` 在 `Island` 造出来之前是 `None`（`app.py:254` 先占位），所以服务的信号回调里访问岛要写 `ctx.island and ctx.island.activity(...)`。

### 2.7 可调常量速查（改「手感 / 节奏」前先在表里找）

想调「多久刷一次」「按住多久算长按」这类，**优先改这里的模块级常量，不要散落魔法数字**。改完记得 `island._kick()` 或重启对应服务。

| 常量 | 位置 | 值 | 管什么 |
| --- | --- | ---: | --- |
| `POLL_MS` | `services/audio.py:27` | 250 | 音量轮询间隔 |
| `DEVICE_CHECK_S` | `services/audio.py:28` | 3.0 | 音频设备增减检测间隔 |
| `DEBOUNCE_MS` / `TWINKLE_CHECK_S` | `services/audio.py:358-359` | 150 / 10.0 | 亮度变化去抖 / 微光提醒检查间隔 |
| `POLL_S` | `services/media.py:29` | 0.7 | 媒体会话轮询 |
| `POLL_MS` | `services/notify.py:35` | 1500 | 通知轮询 |
| `FLASH_DEDUPE_S` / `MAIL_TOAST_GRACE_S` | `services/notify.py:37-38` | 8.0 / 60.0 | 同一条闪烁去重窗口 / 邮件 toast 与 MailCheck 的宽限 |
| `HISTORY_MAX` | `services/notify.py:39` | 200 | 通知历史硬上限（`notify.history_max` 不能超过它） |
| `DEBOUNCE_MS` / `IGNORE_WINDOW_S` | `services/clipboard.py:26-27` | 120 / 0.8 | 剪贴板去抖 / 自己写入后的忽略窗口 |
| `MAX_NEW` | `services/mailcheck.py:30` | 20 | 单次检查最多报几封新邮件 |
| `IDLE_INTERVAL_S` | `services/stocks.py:30` | 60 | 无行情页时的退避刷新间隔 |
| `POLL_S` / `READD_S` | `services/system.py:57` / `:682` | 30.0 / 30.0 | 无线电轮询 / 窗口重加 |
| `INTERVAL` / `HISTORY` | `services/system.py:774-775` | 1.0 / 60 | `PerfService` 采样（`ctx.perf` → perf 页） |
| `NMT_CHUNK` / `_BALANCE_TTL` | `services/youdao.py:29` / `:185` | 4500 / 600.0 | 有道分段长度（官方 5000 上限）/ 余额查询节流 |
| `HISTORY_MAX` / `TOTAL_DEADLINE_S` | `services/translate.py:33` / `:35` | 30 / 60.0 | 翻译历史条数 / 单次翻译总超时 |
| `TARGET_RATE` | `live/audio.py:13` | 16000 | 字幕音频采样率（改它 ASR 模型要跟着换） |
| `DRAFT_CPU_BUDGET` / `LIVE_DUTY_GAP` | `live/pipeline.py:25` / `:27` | 0.5 / 1.2 | 草稿线程 CPU 占空比 / 连续实时翻译的最小间隔 |
| `KEEP` / `HEARTBEAT_S` / `ALIVE_S` / `QT_QUIET_CAP` | `core/crash.py:26-29` | 40 / 60.0 / 5.0 / 400 | 崩溃日志保留数 / 心跳 / alive 刷新 / Qt 消息洪泛上限 |
| `EXP_W` / `PAD` / `NAV_H` | `ui/island.py:35-37` | 640 / 12 / 36 | 展开态宽度 / 内边距 / 导航栏高 |
| `AMBIENT_MS` | `ui/island.py:46` | 100 | 纯常态重绘心跳（G6 跳帧）：收起时钟静置 / 展开静置按它节流 `update()`，硬动画照画 16ms；改小费电、改大呼吸光带变顿 |
| `PET_FRAME_MS` / `PET_DRIFT_MS` / `PET_IDLE_MS` | `ui/pages/home.py:28-30` | 16 / 50 / 100 | 主页形象绘制三档（G6 §6.6）：动 / 东张西望漂移 / 静止心跳；配套 `PetFace.snapshot()` 指纹与 `activity_level()` 分档 |
| `FILLET` / `BREAK` / `JOIN` | `ui/island.py:38-40` | 13.0 / 64.0 / 30.0 | 液态外形：内圆角 / 断开距离 / 聚并距离 |
| `EDGE_MARGIN` | `ui/island.py:41` | 6 | 贴边留白 |
| `H_IDLE` / `H_MEDIA` / `H_ACT` / `H_SUB` / `W_TEXT` | `ui/compact.py:18-23` | 34 / 36 / 40 / 60 / 640 | 收起态四种高度 / 文本展开宽度 |
| `SUB_HOLD_S` | `ui/compact.py:22` | 7.0 | 字幕结束后多久回原视图 |
| `LEADS_NOTICE_S` / `LEADS_NOTICE_MEDIA_S` / `LEADS_REVEAL_S` / `ACTIVITY_ANIM_S` | `ui/compact.py` | 0.20 / 0.50 / 0.30 / 0.8 | Life Leads 察觉期（轻视图 / 播放条来源） / 拉出滑入 / 静态气泡入场帧预算（G2.2 T3） |
| `NEAR_MOOD_GAP_S` | `ui/compact.py` | 6.0 | 靠近换表情最短间隔（G5 T2：鼠标晃动不变脸戏法） |
| `SACCADE_K` / `SACCADE_Z` / `SACCADE_FLICK_S` / `SACCADE_GAP` | `ui/compact.py:56-59` | 800.0 / 0.9 / 0.15 / (0.8, 2.5) | E1 扫视快弹刚度·阻尼比（实测 t90≈121ms）/ 快弹窗 hard 档时长 / 驻留时长区间（秒）；驻留窗内回 140/0.8 |
| `SACCADE_MIN_DIST` / `GAZE_BLINK_P` | `ui/compact.py:60-61` | 0.30 / 0.30 | 相邻注视点最小跳距（归一视线域）/ 大扫视先眨一下的联动概率 |
| `BLINK_DOUBLE_P` / `BLINK_HALF_P` / `BLINK2_GAP_S` | `ui/compact.py:62-64` | 0.12 / 0.06 / 0.12 | E2 眨眼变体：双眨 / 半眨（单眼 55% 深度）概率 / 双眨第二拍间隔（秒）；变体只在排期时抽一次，两拍窗都结束才重排 |
| `STARE_S` / `STARE_R` | `ui/compact.py:65-66` | 0.8 / 55.0 | E4 凝视回报：光标停在脸上多久触发 / 判定半径（px × scale）；受 NEAR_MOOD_GAP_S 限频 |
| `BREATH_HZ` / `BREATH_BUCKETS` | `ui/compact.py:67-68` | 0.25 / 8 | E3/E5 呼吸频率 / 量化档数（呼吸写进快照指纹，主页静止档只在换桶时重绘 ~2Hz） |
| `GATE_POKE_S` / `AGENT_EVENT_TTL_S` | `ui/life_host.py` | 15.0 / 30.0 | 戳一下合并窗（G5 T2 连点防刷屏）/ Agent 事件过期（G4 R4） |
| `AGENT_RHYTHM_WINDOW_S` / `AGENT_RHYTHM_MIN_TURNS` | `ui/life_host.py` | 1200.0 / 3 | G4 R3：「持续工作」一波的窗口（20 分钟）/ 达标轮数 |
| `ICON_W` / `GAP` / `LONG_PRESS_MS` | `ui/nav.py:21-23` | 34.0 / 16.0 / 380 | 导航图标宽 / 间距 / 长按拖动阈值 |
| `DOWN` / `HALFTONE` | `ui/glass.py:18` / `:39` | 12 / 4 | 模糊降采样级别 / 半调采样步长 |
| `CTRL_W` | `ui/pages/settings.py:109` | 240 | 设置页右侧控件统一宽度 |
| `HANDLE` / `CLICK_PX` / `FONT_PX` | `snip/overlay.py:27` / `snip/overlay.py:28` / `snip/annotate.py:19` | 8.0 / 3.0 / 15.0 | 截图手柄命中半径 / 拖出的选区小于它算「点击」→ 选中指针处窗口 / 标注字号 |
| `COVER` / `ROW` / `MAX` | `ui/pages/home.py:109` / `ui/pages/info.py:29` / `ui/pages/tools.py:211` | 58 / 36 / 80 | 封面尺寸 / 列表行高 / 剪贴板单条预览上限 |
| `_EVENT_RECURSION_MAX` / `_TASK_ACTIVE_MAX` | `core/plugin.py` | 8 / 16 | 插件事件分发嵌套深度上限（同名递归无条件拒绝）/ 单插件在册（排队+运行）任务上限，超限 submit 当场 RuntimeError |

| `SKIT_GLOBAL_GAP_S` / `SKIT_NAME_GAP_S` / `NIGHT_GAP_S` | `ui/skits.py` | 240 / 480·1500·900 / 2700 | 小剧场全局间隔 / 三场同名冷却（peek·sleepy·joy）/ 深夜「困困了」加场冷却（秒） |
| `NIGHT_HOURS` / 概率档 | `ui/skits.py` / `ui/life_host.py` | 23–5 点 / 0.30–0.60 | 深夜时段（本地钟）与四档小剧场概率（`SKIT_PROB_*`，见 life_host） |

`POLL_MS` 在 `services/audio.py` 和 `services/notify.py` 里**同名不同值**，改之前确认自己改的是哪个文件。

---

## 3. 质量门（分层跑，日常秒检、大改全量）

全量 1162 例（40 文件，其中 33 个涉及 Qt）串行跑需要 2–3 分钟，**日常改代码不要每次都跑全量**，按两档走：

**第一档：日常快检（每次改完都跑，通常几秒）**

```powershell
cd D:\wisland-src
# 自动按 git 改动选受影响的测试文件（内置 compileall + --buffer + offscreen）
& .\.venv\Scripts\python.exe scripts\run_tests.py
# 或按关键字指定模块（如 feishu / weather / snip）
& .\.venv\Scripts\python.exe scripts\run_tests.py feishu
```

**第二档：全量回归（改公共底座 / 大重构 / 发版前跑）**

改动涉及 `core/`（尤其 `config.py`）、`ui/island.py`、`ui/theme.py`、`ui/widgets.py`、`ui/pages/base.py`、`app.py`，或准备合入主线 / 打包发版时，跑一次全量：

```powershell
cd D:\wisland-src
& .\.venv\Scripts\python.exe scripts\run_tests.py --all
# 需要排查慢用例时加 --profile；也可继续用原始 unittest 命令：
# & .\.venv\Scripts\python.exe -m compileall -q floatisle
# & .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" --buffer
```

用原始 `unittest` 时 `--buffer` 不能省：unittest 往 stderr 打的进度点会被 PowerShell 当成 `NativeCommandError`，不加它看到的失败是假的（详见 8.2）；`scripts/run_tests.py` 已默认走 stdout + buffer。

当前全量基线：**1162 个用例全过**（`test_claude_panel` 132 / `test_life_host` 109 / `test_agent_providers` 96 / `test_agent_page` 77 / `test_plugins` 71 / `test_plugdeps` 56 / `test_custom_theme` 50 / `test_plugin_ui` 46 / `test_life_kernel` 44 / `test_weather_geo` 44 / `test_skits` 29 / `test_absorb` 29 / `test_petface` 28 / `test_agent_service` 27 / `test_life_model` 24 / `test_youdao` 23 / `test_feishu_service` 21 / `test_life_leads` 18 / `test_agent_model` 18 / `test_snip_window` 17 / `test_mail_accounts` 16 / `test_config` 16 / `test_desktop` 16 / `test_feishu_calendar` 15 / `test_settings_page` 15 / `test_agent_watch` 14 / `test_mail_dedupe` 12 / `test_living` 12 / `test_favicon` 12 / `test_resilience` 11 / `test_rest` 10 / `test_longshot` 10 / `test_pages_extra` 8 / `test_msg_row_click` 8 / `test_clip_pin` 8 / `test_island_schedule` 7 / `test_usage` 6 / `test_lyrics` 4 / `test_codex_process` 2 / `test_edge_strip` 1），约 2–3 分钟。`test_agent_page` / `test_claude_panel` 在 CI 无插件目录时整类 skip（插件在仓库里，正常 checkout 都会跑）。

测试五条纪律：

- 必须用 `-m unittest discover -s tests -p "test_*.py"`。加 `-t .` 会报 `Start directory is not importable`（`tests/` 不是包）。
- 涉及配置的用例一律 `cfg.set(..., save=False)`，`tearDown` 里还原——`save=True` 会污染真实 `config.json`（里面有用户的 API Key）。
- Qt 用例先 `os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")`，再在 `setUpClass` 建 `QApplication`。
- 自绘控件（`Segmented` / `Switch` / `Tile`）必须用 `QTest.mouseClick`；手搓 `QMouseEvent` 的坐标判定不可靠。
- `FakeIsland` / `FakeSvc` 写在测试文件里，**不要为了测试给生产代码加钩子**。

**自动化测不到的必须眼看**：`ui/island.py` `ui/shape.py` `ui/glass.py`（展开 / 收起 / 拖四条边 / 换屏 / 换主题，看残影跳变）、`ui/pages/*`（每个页面开一次）、`services/*`（对应页面开一次看报错）、`snip/*`（F1 → 标注 → Ctrl+Z → Enter → Ctrl+T → 滚轮 → 中键）。

`pyflakes` 没装，别指望它。静态检查用 `compileall` + `git diff` 人工复核。

### 3.1 现有测试覆盖什么（加测试前先看有没有）

| 文件 | 用例 | 覆盖 |
| --- | ---: | --- |
| `tests/test_youdao.py` | 23 | 有道签名 / 分段 / NMT / LLM / provider 切换 / `TranslateService` 调度（全仓最厚的测试，改翻译先读它） |
| `tests/test_feishu_service.py` | 21 | 飞书 9499 限流治理：翻页预算 × 间隔不超配额、限流签名识别、指数退避与复位、退避期 `_tick` 空转、滚动分钟闸、`_pace` 最小间隔、truncated 轮水位不推进（下轮续拉）与警告节流、`_save_token` 原子写 |
| `tests/test_mail_accounts.py` | 16 | 多邮箱迁移（**不许销毁授权码**）、`_accounts()` 逐账户生效、单账户炸掉不牵连别人 |
| `tests/test_mail_dedupe.py` | 12 | 邮件标题 / mailid 提取、同题不同信各自提醒、QQ toast 与 IMAP 跨来源合并 |
| `tests/test_longshot.py` | 10 | 长截图拼接、工具栏按钮与滚轮方向 |
| `tests/test_favicon.py` | 12 | 站点地址归一 / 图片格式嗅探 / 占位图识别 / `<link rel=icon>` 挑选 / 深色图标判定 / 图标缓存 / 对话框主题色（`_solid` 收 QColor、`_blend` 不留 alpha、四套色板下输入框不是纯黑） |
| `tests/test_clip_pin.py` | 8 | 剪贴板文本→卡片图、`pin_clip` 落点、工具条浅色底与深色图标 |
| `tests/test_usage.py` | 6 | 用量统计 + SSE 流式 token 累加 |
| `tests/test_lyrics.py` | 4 | `parse_lrc` 与 `Lyrics.at()` 的时间轴 |
| `tests/test_desktop.py` | 16 | `Island` 的导航栏过滤（`hidden_pages`）、页面切换、`last_tab` 回填、页面顺序与导航拖动、切页过渡三档、双屏拖动还原、展开态误拖回归；热键注册失败记录（patch `island.user32` 按 hid 定向占用，留空不算失败、解析不动算失败、重注册复位） |
| `tests/test_codex_process.py` | 2 | `services/usage.py` 里解析 codex 进程命令行 |
| `tests/test_edge_strip.py` | 1 | 四条边的细边命中区（3~4 px）、悬停展开 / 移开收起、`set_edge_strip` 切回收起尺寸 |
| `tests/test_weather_geo.py` | 44 | 地理编码排序（行政中心压过村 / 山）、Photon 摊平与 503 降级、候选标签与上级行政区、`search_candidates` 过期结果丢弃、查询缓存、页面候选面板回归、候选面板底色跟随主题（四套色板实测像素）、`add_place` 判重、`relocate()` 覆写坐标 |
| `tests/test_life_host.py` | 100 | G2 生命感适配层：九类 payload→event 字段、RecentGate 语义合并键（按应用/账号/代码/提供方分键）、BEHAVIOR_FACES 映射与白名单离屏校验、`apply_decision` 单适配器异常隔离与独立限频诊断、LifeHost 开关门 / 合并窗 / 双形象 / wire-unwire / 诊断限频 / 开关关闭复位、暂停不清曲目身份、真内核→真 PetFace 全链路、表情时刻（CompactView 借形象视图演完即还、滚轮转走不拉回、最短借时、pet 视图只记时刻不借、直显气泡期间脸站图标位陪演并与气泡联动同退场）；G2.2 T1 情绪调制（候选池分布 / 时长调制与夹紧 / 固定种子可复现 / 无快照回退 G2 映射 / 候选全在 flash 白名单）、T4 A1 人格默认与传参覆盖、系统提醒交互感池与吞噬情绪池分档、eager/down 入池；G4 事件信封（session 哈希 / 过期 / notify 不外溢）+ AgentRhythm 七例 + agent_influence 开关门 |
| `tests/test_plugins.py` | 69 | 插件加载器全链（P1–P4）：`PluginContext` 门面与作用域日志、`ctx.config` 按 ID 隔离与原子写 / 损坏抢救、`on_start`/`on_stop` 顺序与幂等闸、`ctx.events` 四路登记事件 + 命名空间发布 + 深拷贝载荷 + 递归与嵌套上限、`ctx.tasks` 共享线程池 + 协作式取消 + 单插件在册上限 16 + 关闭后拒新任务 |
| `tests/test_plugdeps.py` | 56 | P5 依赖声明与检查：PEP 440 子集版本比较（六运算符 / 通配 / 预发布 / 本地版本 / 认不出就不给虚假满足）、`Env` 规范化与别名、manifest 路径规则与字段校验、逐项状态与报告语义、`plan_load` 拓扑与环、静态与运行时依赖阻断的多层传播、三处口径一致、环境零改动 |
| `tests/test_plugin_ui.py` | 46 | P6 外部插件体验：外部单文件 / 包目录显示、无 manifest 回退、破损 manifest 不拖垮列表、未启用不 import（`.flag` sentinel）、启用 vs 加载 vs 启动三态区分、重启提示、依赖 / 导入 / setup 失败诊断与阶段、重扫不执行代码、`skipped()` 逐条原因、八套色板下状态行对比度 ≥2.0、开关写配置无回归；关开关不卸载（已启动插件关掉开关后 `state` 仍是 `started`、文案变「当前仍在运行 · 重启后停用」，`stop_all()` 之后才回到「未启用」，重新打开回到真实运行状态，设置页开关实测重建列表）；「仍持有资源」按 `setup()` 是否完成判定（`on_start` 失败与 `loaded` / `started` 同档：页面保留、关开关说「重启后停用」；导入 / setup 失败关开关仍说「未启用」）；`ExamplePluginTests` 把 `examples/plugins/` 当生产代码钉住（真加载 / 钩子真跑 / `theme.G` 码位存在 / manifest 声明的发行名真装着） |
| `tests/test_snip_window.py` | 17 | 截图「点击选中窗口」：`capture.window_at` 用假窗口表驱动（patch `capture._user32` / `capture._dwm`，同 test_edge_strip 手法）逐条验证 Z 序最前者胜、跳过本进程 / cloaked / 最小化隐藏 / 穿透窗、桌面（Progman/WorkerW）返回 None、DWM 边界优先且点落隐形边框不算、失败退 GetWindowRect、真机冒烟；offscreen 真 Overlay + QTest：点击 → sel=窗口矩形、桌面点击 → 整屏、拖拽 → 自由选区不受影响、无选区时 hover 跟踪 / 有选区即清、按下清 hover、`from_desk_rect` 往返；`set_hover` 去重与置空（骨架实例） |

`tests/` 不是包（没有 `__init__.py`），文件直接 `from floatisle...` 绝对导入。

加测试的最小骨架（Qt 相关的照 `test_desktop.py` 抄）：

```python
import unittest
from unittest.mock import patch
from PySide6 import QtWidgets

from floatisle.core.config import cfg


class XxxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, island={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def test_something(self):
        cfg.set("island.blur_fps", 12, save=False)
        self.assertEqual(cfg.get("island.blur_fps"), 12)
```

`patch.dict(cfg.data, island={...})` + `patch.object(cfg, "save")` 是**标配**：前者隔离配置，后者防止误写真实 `config.json`。

---

## 4. 配置契约

`floatisle/core/config.py` 的 `DEFAULTS` 是**唯一事实来源**。

- 位置：仓库根 `config.json`（不在 `data/`）。`ROOT = Path(__file__).resolve().parents[2]`，`CONFIG_PATH = ROOT / "config.json"`。
- 读：`_merge(DEFAULTS, user)` 深合并，用户多出来的键保留、少了的补默认。`alerts` 是唯一不做深合并的键（怕把用户清空的告警表填回来）。
- 写：先写 `.tmp` 再 `os.replace`，断电不留半截文件。
- 新增键必须**同时改三处**：`DEFAULTS`、`config.example.json`、`README.md` 的配置段。这三处脱节过一次。
- **改默认值时要升 `CONFIG_VERSION` 并在 `Config._migrate()` 里写迁移**：老 `config.json` 已经存了旧值，光改 `DEFAULTS` 对老用户无效。迁移的判定标准是「字段仍停在旧默认值」，用户自己改过的一律不动。范例（v1：`blur_fps` 8 → 30）：

  ```python
  CONFIG_VERSION = 1
  # _migrate():
  if int(user.get("_version") or 0) >= CONFIG_VERSION:
      return False
  if island.get("blur_fps") == 8:
      island["blur_fps"] = 30
  self.data["_version"] = CONFIG_VERSION
  return True
  ```

- 热生效 / 需重启：设置页每行都标了。真正需要重启的只有 `island.auto_cycle_s`（`QTimer` 启动时一次性算好）。
- 已删的死配置 / 死信号（2026-12-09，备案 §9.2）：`island.scale`、`Config.changed`。老 `config.json` 里留着的 `island.scale` 键 `_merge` 不删、无人读，无害。

### 4.1 17 个顶层键各管什么

| 键 | 管什么 | 主要读它的地方 |
| --- | --- | --- |
| `_version` | 迁移版本号，`Config._migrate()` 用 | `core/config.py` |
| `island` | 岛自身：贴边 / 位置 / 屏幕 / 主题 / 帧率 / 展开方式 / 收起态视图 / 细边 / 穿透 / 自启 / `hidden_pages` | `ui/island.py`、`app.py`、`ui/compact.py` |
| `hotkeys` | 四个全局热键（名字 → 组合键串），`register_hotkeys()` 遍历它 | `ui/island.py` |
| `media` | 媒体：轮询优先级、封面、歌词、网易云日志开关 | `services/media.py`、`services/lyrics.py` |
| `notify` | 通知：toast 应用映射、闪烁进程映射、点开方式、隐私模式、历史条数 | `services/notify.py` |
| `stocks` | 自选列表（`sh000001` 这类代码）、刷新间隔、涨跌阈值、告警表 | `services/stocks.py`、`ui/pages/info.py` |
| `weather` | 城市 / 经纬度 / 单位 / 语言 / 刷新间隔 / 多城市列表 / OpenWeather Key | `services/weather.py` |
| `brightness` | 显示器「微光」提醒的进程名白名单 | `services/audio.py` |
| `clash` | Verge 配置目录、代理端口、可选的 app 路径 | `services/clash.py` |
| `translate` | provider（`deepseek` / `youdao`）、语言对、Key、模型、有道子配置 | `services/translate.py`、`services/youdao.py` |
| `apps` | 「唤回已最小化应用」的热键映射（进程名 → 组合键） | `services/system.py` |
| `mail` | IMAP 账号 / 授权码 / 间隔 / 开关 | `services/mailcheck.py` |
| `live` | 实时字幕：模型目录、音频源、VAD 阈值、ASR 草稿策略、翻译节流 | `live/*` |
| `learn` | 划词学习：截图开关、播放器标题 / 来源 | `learn/service.py`、`ui/lookup.py` |
| `clipboard` | 剪贴板历史上限 | `services/clipboard.py` |
| `snip` | 截图：保存目录、贴图上限、自动复制、关完释放内存 | `snip/service.py` |
| `launcher` | 主页快捷启动项（名字 + 路径列表） | `ui/pages/home.py` |

`data/` 整个目录在 `.gitignore` 里（剪贴板全文、截图、消息正文、崩溃日志）。**任何时候都不要把 `data/` 或 `config.json` 提交、贴进 issue、复制到别处。**

各服务实际落在 `data/` 下的文件：`clipboard.py` → `clips/` + `clipboard.json`；`notify.py` → `messages.json`；`stocks.py` → `stock_alerts.json`；`translate.py` → `translate_history.json`；`usage.py` → `usage.sqlite3`；`mailcheck.py` → `mail_seen.json`；`learn/wordbook.py` → `wordbook/wordbook.db` + `wordbook/media/`；`snip/service.py` → `snips/`；`core/crash.py` → `crash/`。

---

## 5. 线程与主线程规则

所有 Qt 控件只能在主线程碰。后台任务一律走 `floatisle/core/bg.py`：

```python
from floatisle.core.bg import run_bg, ui

run_bg(work, arg, on_done=done, on_error=bad)   # work 在池里跑，done/bad 回主线程
ui(lambda: widget.update())                     # 任意线程 → 主线程执行
```

给 `on_error` 时不会打印整段栈（调用方自己兜），不给才 `traceback.print_exc()`。

**后台线程发来的信号必须转到主线程**再碰界面。范例（`ClashService.notice` 可能由轮询线程发出）：

```python
ctx.clash.notice.connect(lambda t: bg.ui(lambda: on_clash_notice(t)))
```

`bg.init()` 必须在 `QApplication` 之后、主线程里调一次，`app.py:main()` 已经做了。

### 5.1 服务信号 → 界面接线（都在 `app.py:main()` 里）

改服务别只改服务，**这条链断在哪就得补哪**。以下为现有全部接线：

| 信号 | 接线处 | 落到哪里 |
| --- | --- | --- |
| `ctx.media.changed` | `app.py:315` `on_media` | `compact.set_media` + `P["home"].media.set_media` + 歌词 + 自动切到音乐视图 |
| `ctx.media.cover_changed` | `app.py:321` `on_cover` | `compact.set_cover` + `P["home"].media.set_cover` |
| `ctx.audio.volume_changed` | `app.py:340` `on_volume` | `P["ctl"].set_volume` + `P["home"].set_muted` + 收起态音量气泡 |
| `island.wheel_compact` | `app.py:347` `on_wheel` | `compact.cycle_view` + 写回 `island.compact_view` |
| `ctx.brightness.changed` | `app.py:348` | `P["ctl"].set_brightness` |
| `ctx.radio.changed` | `app.py:349` | `P["ctl"].set_radio` |
| `ctx.clash.updated` | `app.py:362` `on_clash` | `P["ctl"].set_clash` + 模式变化气泡 |
| `ctx.clash.notice` | `app.py:368`（经 `bg.ui`） | `on_clash_notice` → `island.activity(3.0 s)` |
| `ctx.notify.notified` / `counts_changed` | `app.py:392-394` | `nav.set_badge("msg")` + `P["msg"].refresh()` + `island.flash` → `notify.on_flash` |
| `ctx.mailcheck.new_mail` | `app.py:401` | 邮件气泡 + 消息页 |
| `ctx.stocks.updated` | `app.py:404` | `P["stock"].set_data` |
| `ctx.stocks.alert` | `app.py:411` | 涨跌气泡（`theme.up()/down()` 着色） |
| `ctx.weather.updated` | `app.py:420` | `P["weather"].set_data` + `compact.weather` |
| `ctx.translate.finished` / `failed` | `app.py:423-424` | `ctx.actions.on_translated` / `on_trans_failed` |
| `ctx.live.partial` / `segment` / `live_zh` / `final_zh` / `running_changed` | `app.py:449-453` | `P["trans"]` 的字幕视图 |
| `island.play_pause_requested` | `app.py:454` | `ctx.media.play_pause` |
| `ctx.learn.notice` | `app.py:455` | `island.activity(2.6 s)` |
| `ctx.live.error` | `app.py:456` | `island.activity(4.0 s)` |
| `ctx.windows.notice` | `app.py:253` | `island.activity(5.0 s)` |
| `ctx.life_host.wire()`（G2） | `app.py`（agent_watch 建好后调一次） | notify.notified / mailcheck.new_mail / stocks.alert / media.changed / agent_watch.event / absorb.done / living.context_changed 七路接进 `LifeHost.on_*` 槽（过开关与合并窗再喂内核）；两处 `pet.on_near` 也指向它 |
| `island.hotkey` | `app.py:468` `on_hotkey` | `toggle` / `translate` / `clipboard` / `snip` 四路分发 |
| `island.mode_changed` | `app.py:620` | `on_mode`：主页两个按钮的文案同步 |
| `island.passthrough_changed` | `app.py:621` | `on_pt`：主页穿透按钮状态 |
| `ctx.lyrics.ready` | `app.py:289` | `on_lyrics_ready`：把 LRC 交给 `compact` 与主页 |
| `tray.activated` | `app.py:663` | 左键单击 `island.toggle()`（右键走 `tmenu`） |
| `app.aboutToQuit` | `app.py:720` | `shutdown()`：停服务 → `cfg.save()` → 解锁 → 记日志 |

页面内部自己订阅的信号（音量滑杆、Tab 切换等）在 `ui/pages/*` 里就地连接，不经过 `app.py`。

**服务侧的三条实情**（现状不一致，写新服务时按「有防护」那套来）：

- `start()` 由 `app.py:689-697` 的循环各调**一次**，别在别处重复调。现状：`clash` / `media` / `radio` / `stocks` / `clipboard` 有 `if self._thread and self._thread.is_alive()` 或 `if self._running` 防护；`notify` / `audio` / `mailcheck` / `weather` / `brightness` / `translate` **没有**，重复调会起两套定时器或线程。
- `stop()` 必须能让 `shutdown()` 一秒内返回——阻塞读要带超时或能被 `Event.set()` 打断（参考 `ClashService._wake` / `_stop`）。`LiveService.stop(wait=False)` 被单独放在 `shutdown()` 最前面调，`wait=True` 才真正 join 管道线程。
- `LiveService.start()` 是空实现（`live/service.py:185-186`），真正的入口是 `start_listen()`（`live/service.py:120`，内部已有 `if self.running or self.downloading: return` 防重入）。同理 `WindowService.start/stop` 都是 `pass`（`services/system.py:352-355`）。

---

## 6. Qt 界面改造：踩过的坑

这些都是在本仓库里**实测**得出的，不是理论。改界面之前先看这一节。

### 6.1 `QMenu::indicator` 的圆角必须写在状态规则里

```python
# ✗ 画成方块：基规则里的 border-radius 被 Qt 忽略
"QMenu::indicator{width:9px;height:9px;border-radius:4px;background:#34c759}"

# ✓ 尺寸和圆角都写在 :checked / :unchecked 里
"QMenu::indicator{width:9px;height:9px;margin:0 7px 0 5px;background:transparent}"
f"QMenu::indicator:checked{{width:9px;height:9px;border-radius:4px;background:{MENU_ON}}}"
f"QMenu::indicator:unchecked{{width:9px;height:9px;border-radius:4px;background:{off}}}"
"QMenu::indicator:disabled{background:transparent}"
```

另外两条：

- **`width:0` 会把勾选标记彻底隐藏**。原 `styled_menu()` 就是这么写的，导致右键「显示页面」完全看不出哪页是显示的——这就是当时那个 bug 的根因。
- `border` trick（`width:0` + `border:4px solid` + `border-radius:8px`）实测**还是方块**，别用。
- `margin:0 7px 0 5px` 与默认文字缩进天然对齐（实测圆点占 x=11..19，文字一律从 x=41 起），**不需要负 margin**。截图里看着偏 2px 是汉字字形左侧空白造成的错觉，要用逐列扫色的方式量，不要用眼睛量。

### 6.2 菜单里「开关项」和「单选项」的写法

```python
def menu_toggle(menu, label, on, on_set, group=None):
    action = menu.addAction(label)
    action.setCheckable(True)
    if group is not None:
        group.addAction(action)      # 先入组
    action.setChecked(bool(on))      # 再设勾选 —— 顺序反了互斥组会把它取消
    action.toggled.connect(lambda checked: on_set(bool(checked)))
    return action
```

- 先用 `setChecked` 再 `connect`，否则建菜单时就触发一次 `on_set`，配置被莫名改写。
- 单选项要 `QActionGroup` + `setExclusive(True)`，**并且 `addAction` 必须在 `setChecked` 之前**。
- 别再用 `"✓  "` / `"    "` 文本前缀冒充勾选（老代码到处是），一律改圆点。
- 「显示页面」这类动态子菜单：`aboutToShow` 里按当前真实状态重刷勾选，并 `blockSignals(True)` 防止刷新时反向写配置。

  ```python
  pm.aboutToShow.connect(lambda: refresh_page_checks(pm))
  ```

- 测试里 `QMenu.show()` **不会**发 `aboutToShow`，必须手动 `pm.aboutToShow.emit()`。

### 6.3 写 QSS 的辅助函数

- 颜色一律 `theme.qss_color(theme.text3(0.30))` 这类，别手拼 `rgba()`。
- `theme.menu_qss()` 返回 `(bg, fg, sel)` 三元组。
- 半透明窗口要 `WA_TranslucentBackground` + `FramelessWindowHint`，菜单再加 `NoDropShadowWindowHint`。

### 6.4 自绘控件

`ui/widgets.py` 里全是自绘的（`Hoverable` / `Tile` / `Segmented` / `Slider` / `Card` / `Label`），跟随主题。加控件优先复用，别引入新的 QSS 体系。绘制走 `paintEvent`，动画走 `ui/anim.py` 的弹簧，别开 `QPropertyAnimation` 硬编码时长。

### 6.5 帧率与定时器

- 主循环 `island.timer`：常态 16 ms，空闲 `33 ms`（`island.py:696-703`）。
- 毛玻璃取背景的帧率来自 `island.blur_fps`（`island.py:983`，默认 **30**），展开态用它、收起态压到 `min(fps, 3.0)`，`capture_visible` 时再降到 1.5 / 1.0 Hz。
- 改完刷新率记得 `island._kick()`，否则要等下一帧才生效。

### 6.6 Win32 窗口行为（穿透 / 截图 / 激活）

岛是**分层窗口**，几个能力和 Win32 扩展样式直接绑定，改之前要知道代价：

| 能力 | 实现 | 注意 |
| --- | --- | --- |
| 可穿透 | `_apply_passthrough()` 加减 `WS_EX_TRANSPARENT`，开时 `_RightClickHook` 装低级鼠标钩子 | 穿透后**所有**鼠标事件都收不到，只靠钩子截右键和滚轮（`WM_MOUSEWHEEL 0x020A`）。开穿透会强制收起 |
| 参与截图 | `apply_capture_mode()` → `exclude_from_capture(hwnd, not visible)` | 不参与时用 `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` 一类手段一直排除；参与时只在毛玻璃取背景的那一瞬间临时排除自己 |
| 不抢焦点 | `WS_EX_NOACTIVATE`（`island.py:1310` / `1327` / `1340`） | 需要键盘输入时（设置页的 `LineEdit`）要 `request_focus()` 临时去掉，`locks` 里的 `"focus"` 负责还原 |
| 收起态细边 | `set_edge_strip()` + `edge_strip` 配置 | 命中区只有沿吸附边 4 px、96 长，改动要同步 `tests/test_edge_strip.py` |

`ctypes` 调 `user32` 时**必须给 `argtypes` / `restype`**（64 位的 `SetWindowLongPtrW` 不声明会截断成 32 位，指针高位丢失 → 窗口样式写坏、甚至崩）。文件顶部的声明就是为此存在的，别删。

`locks` 是「临时按住不收起」的集合，值为 `"pin"`（点击后 600 ms）或 `"focus"`（要键盘时）。加新锁记得配套 `discard`，否则岛会永久卡在展开态。

---

## 7. 常见改造任务：动哪些文件

照着做，别临场发挥。

### 改一个默认值

`floatisle/core/config.py` 的 `DEFAULTS` → 升 `CONFIG_VERSION` → 在 `Config._migrate()` 里写「旧值 → 新值」的迁移 → `config.example.json` → `README.md` 配置段。
**光改 `DEFAULTS` 对老用户无效**（他们的 `config.json` 里已经写着旧值）。

### 改设置页的某一项

`floatisle/ui/pages/settings.py`：用现成的 `Row(...)` 包一个 `_switch` / `_text` / `_num` / `Combo`，键名是点号路径。需要即时生效就传 `apply=lambda v: ...`（`_num` 在值真变化时才调 `apply`，`_switch` 同理）。改完同步 `README.md` 的「设置页」一节。

### 加一个服务

新建 `floatisle/services/xxx.py`：`class XxxService(QtCore.QObject)` + 一个 `updated = QtCore.Signal(dict)` 类的信号 + `start()` / `stop()`（内部起线程，`stop()` 要能被 `shutdown()` 叫停）。
然后：`app.py:main()` 里 `ctx.xxx = XxxService()`（放在依赖它的服务之前）→ 启动循环里 `s.start()` → 把信号接到页面。

### 加一个页面

`floatisle/ui/pages/` 下继承 `Page`，设 `key` / `glyph`（用 `theme.G` 里的码位）/ `title` / `height`，实现 `on_show()` 拉数据。
然后加进 `app.py:256` 的 `pages` 列表。导航栏、右键「显示页面」菜单、`hidden_pages` 过滤**全部自动**，不需要手工加图标或菜单项。最后补 `docs/PROJECT.md` 的页面表。

### 改右键菜单

`app.py` 的 `build_menu()`：开关项一律 `menu_toggle(menu, 标签, 当前值, 回调)`，单选项再传 `radio_group(menu)`。
菜单在**每次弹出时重建**（`show_menu()`），所以「当前值」直接读 `cfg.get(...)` / `island.xxx()` 就行，不用做增量刷新。改完同步 `README.md` 的「操作」表。

### 改配色 / 主题

`floatisle/ui/theme.py`：`pal` 里加一套色值、`THEME_NAMES` 加一项、`_apply()` 能选中。**改完 `docs/` 里的截图必须重拍**（见第 11 节）。

### 改毛玻璃 / 形状 / 动画

`ui/glass.py`（取背景）、`ui/shape.py`（液态外形）、`ui/anim.py`（`Spring`）、`ui/island.py` 的 `_update_geometry` / `_update_backdrop`。这几处**没有自动化测试**，只能离屏截图 + 真机目检；改完重点看展开/收起有没有残影、跳变、边缘锯齿。

---

## 8. 临时验证脚本

需要证明「界面真的变了」「注册表真的写了」时，写一次性脚本跑，**别靠读代码猜**。本仓库那个「系统代理开关无效」的 bug 有两层，两层都只有探针能看见：

- 第一层是**取反取错了基准**。磁贴原来写 `set_sysproxy(not self._clash.get("sysproxy"))` —— 拿界面读数取反。界面读数最多落后一轮轮询，一旦它和注册表不一致（界面说"开着"、实际是关的），点下去算出的目标值就是"关"，于是又写了一遍关：磁贴不动、代理也没打开。**开关类控件一律对真实状态取反，不要对界面状态取反**（`set_sysproxy(enable=None)` 内部读注册表）。
- 第二层是**假开启**。只写 `ProxyEnable` + `ProxyServer` 不够：`AutoConfigURL`（PAC）在 WinINET 里优先级高于手动代理，只要它还留着，注册表 `ProxyEnable=1`、磁贴也亮着，流量照样按 PAC 走。开代理时要把它摘掉、关代理时还原（`clear_pac()` / `restore_pac()`）。

诊断顺序：先看注册表真值，再看 `WinHttpGetIEProxyConfigForCurrentUser` 报的代理，最后用真实请求验证（`.NET WebRequest` + `GetSystemWebProxy()` 打 `gstatic.com/generate_204`，看结果是 `via http://127.0.0.1:7897/` 还是直连）。三层都对才算真的打开。

**注意 WinHTTP 是另一套**：`netsh winhttp` 的默认代理与 WinINET 互不相通，写它需要管理员（实测未提权 `WinHttpSetDefaultProxyConfiguration` 返回 `ERROR_ACCESS_DENIED (5)`）。浮屿只改 WinINET，不碰 WinHTTP。

规矩：

- 临时脚本放 `tools/`（**没有**进 `.gitignore`）或 `scratch/`（已忽略）。**用完整理掉**，不要把探针留在工作区。
- 脚本要**离屏**：`os.environ["QT_QPA_PLATFORM"]="offscreen"`；需要看效果时用 `grab()` 存 PNG 再放大目检（`scaledToWidth` 3~5 倍）。
- 断言写具体数字并打印：颜色 RGB、几何坐标、注册表值、`cfg.get()` 的值。只说「ok」的脚本没有价值。
- **Windows 上优先实测而不是推理**：注册表直接 `winreg.QueryValueEx`；进程/命令行用 `Get-CimInstance Win32_Process`；HTTP/管道行为起真实服务试探。

### 8.1 诊断陷阱

- 脚本里用 f-string 拼 QSS 时 `}}` 容易出错，Qt 会报 `Could not parse stylesheet of object QMenu(0x...)`——**这是探针脚本的问题，不是被测代码的问题**。逐片段单独测一遍再下结论，别急着改生产代码。
- `data/floatisle.log` 里可能躺着**历史遗留**的 traceback（例如路径写着 `wisland\core\bg.py` 的旧栈、剪贴板的 `PermissionError WinError 32`）。判断「是不是本次引入的回归」要看时间戳和路径，别照单全收。

### 8.2 PowerShell 里查代码的约定

仓库里全是中文，终端默认代码页会吃字。照这个来：

```powershell
cd D:\wisland-src
Get-Content floatisle\ui\island.py -Encoding UTF8 | Select-Object -Skip 689 -First 22   # 看某段
Select-String -Path floatisle\*.py -Pattern "QtCore\.Signal\(" -Encoding UTF8            # 全文搜
Get-ChildItem floatisle -Recurse -Filter *.py | ForEach-Object { (Get-Content $_.FullName).Count }
```

- 读文件一律 `-Encoding UTF8`，搜索一律 `-Encoding UTF8`，否则中文变乱码。
- **统计行数用 `.Count`，不要用 `Measure-Object -Line`**——后者对空行/末行处理不同，实测同一文件能少算 90 多行。
- `Select-String -Pattern` 里别放中文引号（`「」` 之外的全角引号），PowerShell 会报「字符串缺少终止符」；改用不含引号的片段。
- 跑单测加 `--buffer`，否则 unittest 往 stderr 打的进度点会被 PowerShell 当成 `NativeCommandError`，`$LASTEXITCODE` 看起来是 1——**那是假失败**。
- 用 `Get-CimInstance Win32_Process` 而不是 `Get-Process` 看命令行（`Get-Process` 没有 `CommandLine`）。

---

## 9. 启动、进程与日志

| 东西 | 位置 / 说明 |
| --- | --- |
| 启动 | `.venv\Scripts\pythonw.exe run.pyw`（工作目录必须是仓库根） |
| 日志 | `data/floatisle.log`，`run.pyw` 的 `_Tee` 把 stdout/stderr 都追加进去。**只追加不轮转**（`buffering=1`），长期跑会一直长 |
| 崩溃日志 | `data/crash/<时间>-<pid>.log`，保留 40 个；`#### ` 段是 Python 未捕获异常，`Windows fatal exception` 是原生崩溃 |
| 进程 | 正常是「入口 pythonw + 主进程 + `--guard` 守护」两三个。`run.pyw` 发现自己是控制台程序挂着的，会换 base 解释器的 `pythonw.exe` 重启自己（`FLOATISLE_RELAUNCHED=1`） |
| 单实例锁 | `data/floatisle.lock`，进程被硬杀会残留，删掉即可 |
| 无控制台启动器 | `floatisle.vbs`：先查 `.venv\Scripts\pythonw.exe` 与 `.venv\Lib\site-packages\PySide6`，缺则弹 MsgBox 问是否跑 `setup.bat`；`IsConsoleExe()` 读 PE 头 Subsystem（3=控制台），若 venv 的 pythonw 是控制台程序则改用 `pyvenv.cfg` 的 `home` 下那个 pythonw 并设 `__PYVENV_LAUNCHER__`，避免 Windows Terminal 弹空窗口 |
| 依赖安装 | `setup.bat`（建 `.venv`，PyPI 不通自动走清华镜像）。不要手工往 `.venv` 里装东西 |
| 打包 | `packaging/build_installer.py`，见 `docs/packaging.md` |
| 模型下载 | `scripts/download_models.py`：`--list` / `--model <id>` / `--model all` / `--dict`。`models/` 不进仓库 |
| CI | `.github/workflows/build.yml`：只在 `push tags: v*` 或手动 `workflow_dispatch`（输入 version）时跑 |

`requirements.txt` **必须保持纯 ASCII**（中文 Windows 上 pip 按 GBK 读它）。新增依赖后要同步 `packaging/windows-x64-constraints.txt`，并注意别把构建机的绝对路径带进 payload（`check_payload()` 会抛 `Local build path in <文件>`）。

### 9.1 CI 与打包（改这两处会影响出包）

`.github/workflows/build.yml` 的流程（改了要跟着改）：

1. `windows-latest` + `setup-python` **3.12 x64**；
2. 装 `requirements.txt`；
3. 跑 `python -m unittest discover -s tests -p "test_*.py"`（**测试不过就不出包**）；
4. 装 `uv`；
5. 定位或安装 Inno Setup 的 `ISCC.exe`；
6. `python packaging\build_installer.py --version <ver> --iscc <ISCC路径> --output dist`；
7. 上传 artifact `floatisle-<ver>-windows-x64`（glob `dist\floatisle-*-windows-x64-setup.exe`，`if-no-files-found: error`）。

**CI 不建 Release**，产物只在 Actions 里下载。

`packaging/build_installer.py` 的硬约束（改之前先看）：

- `main()` 开头就校验 `sys.platform == "win32"`、`sys.version_info[:2] == (3, 12)`、`struct.calcsize("P") == 8`，不满足直接拒；
- `prepare_runtime()` 抠 Python 运行时 → `copy_application()` 复制代码并按 `--version` 覆写 `floatisle/__init__.py` 的版本行 → `check_payload()` 扫构建机绝对路径 → `write_cache_cleanup()`。

安装包**没有代码签名**（见 `docs/PROJECT.md` 第 4 节），Windows 会弹 SmartScreen。

### 9.2 已知死代码 / 技术债（照着写会踩坑）

| 东西 | 状态 |
| --- | --- |
| `ui/island.py` `_set_pinned_old()` | 遗留实现，真正的入口是 `set_pinned()` → `set_expand_mode()` |

2026-12-09 清理备案：`TasksPage`（连同只有它用的 `WinCard`）、`island.scale` 死配置、`Config.changed` / `island.lock_changed` / `island.pin_changed` 死信号已删（引用全查：零读零连才动手；`pin_changed` 仅有的两处 emit 一并删）。顺带备案：`WindowService.close(hwnd)` 因此暂无界面用户，`list_windows` / `activate` 有托盘菜单与 Agent 页在用，服务保留不动。

另有 6 个文件缺 `# -*- coding: utf-8 -*-` 头（`core/__init__.py`、`services/usage.py`、`services/__init__.py`、`ui/__init__.py`、`ui/pages/usage.py`、`ui/pages/__init__.py`）——Python 3 默认 UTF-8，不影响运行，不要为这个单独改。

外部网络端点（改代理 / 抓包 / 排查失败时先查这张表）：`qt.gtimg.cn` 与 `web.ifzq.gtimg.cn` 与 `smartbox.gtimg.cn`（股票）、`music.163.com/api` 与 `lrclib.net/api/search`（歌词）、`openapi.youdao.com/api`（有道）、`api.deepseek.com`（翻译 / 用量）、OpenWeatherMap 与 open-meteo（天气数据）、photon.komoot.io 与 nominatim.openstreetmap.org（城市名查经纬度）、`www.gstatic.com/generate_204`（Clash 测延迟）、`github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx`（VAD）、`huggingface.co`（识别模型，失败退 `hf-mirror.com`）、`api.github.com/repos/<repo>/releases/latest`（词典）。

### 9.3 症状 → 先看哪里

用户报「有问题」时按这张表定位，别一上来就通读代码。

| 症状 | 先看 | 常见真因 |
| --- | --- | --- |
| 点开关/按钮「没反应」 | 该服务的 `set_*`：有没有**先乐观更新再后台写入**，写完有没有回读校验 | 只等轮询刷新的实现在下一轮（1~3 s）之前界面不动，用户会再点一下，两次互相抵消 → 看起来永远无效。`ClashService.set_sysproxy()` 是修好的范例（`services/clash.py:478`：`_proxy_hold` + `_push_sysproxy()` 先行，`work()` 里写完 `read_sysproxy()[0]` 回读，失败 `notice.emit` 说清原因）。**取反要对真实状态取反**：`set_sysproxy()` 不传参时内部读注册表，磁贴那行因此是 `set_sysproxy()` 而不是 `set_sysproxy(not self._clash.get("sysproxy"))`——后者会写出和真实状态相反的值，磁贴不动、代理也没打开（详见第 8 节） |
| 启动后弹「上次异常退出」 | `data/crash/` 里最新那个文件；`crash.previous_reason()`（`core/crash.py:97`） | 上一轮**没杀 `--guard` 就重启**，守护进程把主进程消失当成崩溃。正常关闭不写这个提示 |
| 双击图标「启动没反应」 | `data/floatisle.log` 末尾是不是「浮屿已在运行」 | 旧进程还活着 → `QLockFile` 抢锁失败退出。杀干净再起（见第 1 节） |
| 热键不生效 | 日志里有没有 `热键注册失败（可能被占用）`（`ui/island.py:1367`） | 组合键被别的程序占了。换一个，或在设置页「快捷键」重新录（`HotkeyGrab`） |
| 全屏看视频时岛不隐藏 | `island.hide_fullscreen`（`app.py:677-685` 每秒查一次 `foreground_is_fullscreen`） | 配置被关成 `false`；或那个播放器不是标准全屏窗口（`services/system.py` 的判定按窗口矩形与显示器比对） |
| 翻译 / 实时字幕请求全失败 | `live/http_util.py` 的 `system_proxy()` 与 `make_client` | 系统代理开着但代理没在跑 → 所有 httpx 请求都走死代理。查注册表 `ProxyEnable` |
| 展开/收起有残影、边缘跳动 | `ui/glass.py` 取背景 + `ui/shape.py` 几何 + `island.py` 的 `_update_geometry` / `_update_backdrop` | 帧率给太低（`island.blur_fps`）、或取背景区域没对齐网格（`q=16`） |
| 中文乱码 / `pip` 装不上依赖 | `requirements.txt` 是不是混进了非 ASCII；`setup.bat` 走没走清华镜像 | 中文 Windows 上 pip 按 GBK 读 requirements |
| 打包报 `Local build path in <文件>` | `packaging/build_installer.py` 的 `check_payload()` | 配置、日志或缓存里混进了构建机的绝对路径 |
| 单测「失败」但用例本身没问题 | 是不是没加 `--buffer` | PowerShell 把 stderr 的进度点当 `NativeCommandError`（假失败） |

---

## 10. Git 约定

- 主线只有 `main`，保持随时能跑、随时能打包。大改开 `feat/xxx`，改完 squash 回 `main`。
- **提交信息用中文**，一句话说清「改了什么、为什么」。不写 `update` / `fix bug` / `wip`。
- **一次提交只做一件事**。功能 + 文档 + 格式拆开提交，方便回退。
- **未经明确要求不要 `git commit`、不要 `git push`**。改完把 diff 留给用户看。
- 推送时仓库地址是**小写** `X-xiaoNian/floatIsle`（大写会 301）。直连 GitHub 常报 `OpenSSL SSL_read: Connection was reset`，走本机代理：`git -c http.proxy=http://127.0.0.1:7897 push origin main`。
- `original` 是上游只读 remote（push 已设 `DISABLED`），只用来对照历史，不要从它拉取或同步。

### 工作区里有别人的改动时

`git status` 里可能同时躺着几条工作线的未提交改动。**只动你这一件事涉及的文件**，不要整体 `git add -A`，不要「顺手回退」别人的 `mailcheck.py` / `notify.py` / `home.py` / 文档改动。判断归属靠 `git diff --stat` 和内容，不靠猜。

---

## 11. 文档同步义务

| 改了什么 | 必须同步 |
| --- | --- |
| 功能、快捷键、右键菜单项、设置项 | `README.md`（有什么 / 操作 / 设置页 / 常见问题）、`docs/PROJECT.md` 的代码地图与页面表 |
| `DEFAULTS` 里的键 | `config.example.json`、`README.md` 配置段；改默认值再升 `CONFIG_VERSION` |
| 发版 | `CHANGELOG.md` 顶部插新节；`floatisle/__init__.py` 的 `__version__` |
| 外观（配色、布局、图标数） | `docs/` 里的截图要重拍，否则 README 骗人 |

写作口径：**能验证的才写**——文档里出现的函数名、配置键、测试数量都要能在源码里对上，`grep` 抽查一遍。行号只保证当次发版时正确，找代码用函数名。

---

## 12. 明确不要做的

- **不要碰 `.venv/`**：重建走 `setup.bat`。
- **不要引入新依赖**，除非确实必要并同步了约束文件（安装包体积敏感，当前 146 MB）。
- **不要做 i18n**：UI 文案是中文硬编码，抽多语言成本与收益不成比例。
- **不要为测试重构 UI**：绘制逻辑用离屏渲染目检，不写像素级单测。
- **不要给生产代码加测试钩子**：替身写在测试文件里。
- **不要破坏分层**：`services/` 不 import `ui/`，`core/` 不 import 业务模块。
- **不要提交 `config.json` / `data/` / `scratch/` / `models/`**。
- **不要「顺手优化」不在任务里的文件**：改动面越大，回退越难。
