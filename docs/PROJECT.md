# 项目管理

这份文档说明浮屿 FloatIsle 怎么管版本、怎么改、怎么发。给未来的自己（或者接手的人）看。

- [1. 项目边界](#1-项目边界)
- [2. 版本号](#2-版本号)
- [3. 分支与提交](#3-分支与提交)
- [4. 发版流程](#4-发版流程)
- [5. 代码地图](#5-代码地图)
- [6. 配置与数据契约](#6-配置与数据契约)
- [7. 质量门](#7-质量门)
- [8. 已知限制与技术债](#8-已知限制与技术债)
- [9. 升级依赖](#9-升级依赖)
- [10. 出问题时先看哪](#10-出问题时先看哪)

---

## 1. 项目边界

**是什么**：一个常驻 Windows 桌面的液态毛玻璃胶囊，聚合同一屏里散落的状态——媒体、消息、股票、天气、剪贴板、翻译、截图。

**不是什么**：

- 不是跨平台项目。全项目重度依赖 Win32（`ctypes` 调 `user32` / `shcore` / `dwmapi`）、WASAPI loopback、SMTC、`winrt`、`pycaw`。换平台等于重写。
- 不做账号体系、不做云同步。所有数据在本机 `config.json` 与 `data/`。
- 不追求「功能多」。灵动岛的展开高度有限（默认 300–400 px），能放的东西就那么几行，加功能前先想清楚挤掉谁。

**上游关系**：派生自 [`AsamiAkito/wisland`](https://github.com/AsamiAkito/wisland) 1.3.0（MIT）。上游仓库以 `original` 为名保留为只读 remote（push 已禁用），只用于对照历史；本仓库是独立演化的主线，不再与上游同步。

**第三方代码**：`floatisle/live/` 与 `floatisle/learn/` 的实时字幕、分词、单词本流水线移植自 [`kayson-39/YishengTranslator-White`](https://github.com/kayson-39/YishengTranslator-White)（MIT），许可证副本在 `floatisle/live/LICENSE-YishengTranslator.txt`，改动这两块时保留该文件。

---

## 2. 版本号

### 起算点

**从 `1.0.0` 起算**，与上游的 `1.x` 序列无关。上游的 `v1.0.0`–`v1.3.0` 六个 tag 已从本仓库删除（`original` 里仍可查），`CHANGELOG.md` 的「上游历史」表只作参考记录。

理由：更名 + 包目录重命名（`wisland` → `floatisle`）+ 配置键新增，对任何从上游升级过来的人都是不兼容变更；继续沿用 1.4 / 1.5 会让「哪个版本对应哪份 README」永远说不清。

### 规则

[语义化版本](https://semver.org/lang/zh-CN/)：

| 位 | 什么时候加 | 例子 |
| --- | --- | --- |
| 主版本 | `config.json` 键被删 / 改名 / 语义反转；`data/` 布局变化且不自动迁移 | 把 `translate.model` 拆成 `translate.deepseek.model` |
| 次版本 | 新增页面、新增服务、新增设置项、新增快捷键 | 加设置页 |
| 修订 | 只修 bug，不动配置结构 | 修自启开关 |

新增配置键**不算**不兼容——`Config.load()` 会与 `DEFAULTS` 深合并，老配置自动补上新键的默认值。只有删除、改名、含义反转才算。

### 三个地方必须同步

改版本号时，这三处一起改，漏一处就会出现「安装包叫 1.1.0、日志里写 1.0.0」：

1. `floatisle/__init__.py` 的 `__version__ = "x.y.z"` —— 源码树运行的版本，也是崩溃日志抬头 `版本 x.y.z` 的来源（`floatisle/core/crash.py:131` `_version()`）。
2. `git tag vX.Y.Z` —— CI 只在推 `v*` 标签时打包并挂 Release（`.github/workflows/build.yml`）。
3. `CHANGELOG.md` —— 新增一节，按「新增 / 变更 / 修复 / 移除」分组。

`packaging/build_installer.py` 的 `--version` 默认值是 `1.0.0`，正常走 CI 时不用管；本地手动打包要显式传，否则产出的安装包会顶着旧号。

---

## 3. 分支与提交

- 主线只有 `main`，保持随时能跑、随时能打包。
- 大改（换 ASR 引擎、重写灵动岛动画）开 `feat/xxx`，完成后 squash 合回 `main`。
- 提交信息用中文，一句话说清「改了什么、为什么」，不写「update」「fix bug」。参考现有历史：

  ```
  打包：版本号随 --version 注入安装版；dist/ 加入忽略
  修 自启开关关不掉：家目录下注册表里是旧命令时永远删不掉
  ```

- 提交前跑一遍[质量门](#7-质量门)。测试没过不进 `main`。

---

## 4. 发版流程

### 清单

按顺序做，每步都能回退：

1. **定版本号**：判断是主 / 次 / 修订（见上），改 `floatisle/__init__.py`。
2. **写 CHANGELOG**：在 `CHANGELOG.md` 顶部插入新一节，日期用发布日。破坏性变更放在最前面并标 **BREAKING**。
3. **跑质量门**：编译 + 38 个单元测试（[第 7 节](#7-质量门)）。
4. **真机跑一遍**：从源码树启动，确认展开 / 收起 / 各页面能开、设置页能写回、截图能出。
5. **提交**：`git add -A && git commit -m "发版：浮屿 x.y.z"`。
6. **打标签并推送**：

   ```powershell
   git tag v1.1.0
   git -c http.proxy=http://127.0.0.1:7897 push origin main --tags
   ```

   直连 GitHub 会 `Connection was reset`，本机代理在 `127.0.0.1:7897`（系统设置里能看到），走 `-c http.proxy=` 最省事。

7. **等 CI**：推 tag 后 Actions 自动跑测试 → 打包 → `gh release create`，产物挂在 Release 上。约 6–8 分钟（大部分时间在拉 PySide6）。
8. **验收 Release**：下载 `floatisle-x.y.z-windows-x64-setup.exe`，按 [docs/packaging.md](packaging.md#验证每次发版都跑) 静默装到临时目录，确认版本戳、窗口标题、启动日志三处都是新号，然后卸载清干净。

### 手动打包（CI 不可用时）

见 [docs/packaging.md](packaging.md#打包)。一条命令 22 秒出包，产物 `dist\floatisle-x.y.z-windows-x64-setup.exe` 约 146 MB。

### 安装包没签名

首次运行必弹 SmartScreen。这是已知取舍，不是 bug：OV 证书约 ¥2000/年，EV 更贵；自签证书对下载者没有意义。README 的「装」一节已经写明怎么点过去。

---

## 5. 代码地图

`floatisle/` 共 64 个 Python 文件、约 17 800 行。按「谁依赖谁」分四层，**依赖只能自上而下**：

```
app.py ──► ui/ ──► services/ ──► core/
                     └──► live/  └──► learn/
                     └──► snip/
```

`services/` 不 import `ui/`，`core/` 不 import 任何业务模块——破坏这条就会出现循环导入，启动直接崩。

### 入口与装配

| 文件 | 行 | 职责 |
| --- | ---: | --- |
| `run.pyw` | — | 引导：检测控制台 → 换 GUI 解释器重启；`_Tee` 把 stdout/stderr 写 `data/floatisle.log`；`--guard` 守护模式 |
| `floatisle/app.py` | 697 | `main()`：建 QApplication、开崩溃记录、抢锁、15 个服务、9 个页面、Island 窗口、热键、右键菜单；`Actions` 类是页面调用的动作总线；`shutdown()` 收尾 |
| `floatisle/core/config.py` | 214 | `DEFAULTS` + 点号路径读写；`save()` 走临时文件 + `os.replace` |
| `floatisle/core/bg.py` | 80 | 线程池 + `run_bg(fn, on_done=, on_error=)`，结果回主线程 |
| `floatisle/core/crash.py` | 540 | 会话日志、faulthandler、心跳、退出码解释、`data/crash/` 轮转 |

### UI 层

| 文件 | 行 | 职责 |
| --- | ---: | --- |
| `ui/island.py` | 1410 | 主窗口：贴边吸附、弹簧展开、毛玻璃、拖拽、热键、页面栈 |
| `ui/widgets.py` | 726 | 全部自绘控件（`Switch` / `Segmented` / `Slider` / `PillButton` / `Label` / `Card` / `LineEdit`…），跟随主题 |
| `ui/pages/settings.py` | 478 | 设置页：外观 / 服务 / 高级三组，`Row` 统一 240 px 右对齐 |
| `ui/pages/tools.py` | 819 | 剪贴板页 + 翻译页（含实时字幕视图） |
| `ui/pages/info.py` | 681 | 股票页 + 天气页 |
| `ui/pages/home.py` | 649 | 主页 + 消息页 |
| `ui/pages/system.py` | 407 | 控制中心（音量 / 亮度 / WiFi / 蓝牙 / Clash）+ 窗口切换 + 性能页 |
| `ui/pages/usage.py` | 104 | 用量页（DeepSeek / 有道 / Codex） |
| `ui/theme.py` · `ui/shape.py` · `ui/anim.py` · `ui/glass.py` · `ui/nav.py` · `ui/compact.py` | — | 配色、液态形状、弹簧、毛玻璃、导航栏、收起态 |

### 服务层

| 文件 | 行 | 职责 | 外部依赖 |
| --- | ---: | --- | --- |
| `services/system.py` | 893 | 音频设备亮度、无线电、窗口枚举、性能采样 | `pycaw`, `winrt` |
| `services/audio.py` | 557 | 音量 / 亮度控制 | `pycaw`, DDC-CI |
| `services/weather.py` | 433 | 天气（8 个 3 小时步长 + 最多 5 天） | Open-Meteo / OpenWeather |
| `services/clash.py` | 406 | Clash Verge Rev 状态、切节点、系统代理 | mihomo REST |
| `services/media.py` | 388 | 媒体会话 | SMTC (`winrt`) |
| `services/stocks.py` | 370 | 自选股行情 | 腾讯财经公开接口 |
| `services/notify.py` | 360 | QQ / 微信 / 邮件提醒 | `wpndatabase.db`, HSHELL_FLASH |
| `services/clipboard.py` | 338 | 剪贴板历史（跳过密码管理器标记） | Win32 |
| `services/translate.py` | 321 | 翻译服务：DeepSeek / 有道分流、历史 | httpx |
| `services/youdao.py` | 248 | 有道智云客户端（NMT + 大模型 SSE） | `openapi.youdao.com` |
| `services/usage.py` | 202 | 用量统计（DeepSeek 余额、Codex 会话） | `~/.codex/sessions` |
| `services/netease.py` · `services/lyrics.py` · `services/mailcheck.py` | — | 网易云日志、歌词、IMAP 未读 | 本机日志 / LRCLIB / IMAP |

### 其它

- `live/` 588+：实时字幕流水线（WASAPI loopback → VAD 断句 → Parakeet INT8 → 翻译）。
- `learn/` 1011：分词（fugashi + unidic-lite）、离线词典（SQLite）、单词本、AnkiConnect、`.apkg` 导出。
- `snip/` 1474：截图覆盖层、7 种标注、贴图窗口、快捷键录制。懒加载，不进启动路径。

---

## 6. 配置与数据契约

### `config.json`

- 位置：项目根目录（安装版是安装目录）。**不进仓库**（`.gitignore` 已忽略），模板是 `config.example.json`。
- 结构以 `DEFAULTS`（`floatisle/core/config.py`）为唯一事实来源。新增键必须同时改 `DEFAULTS` 与 `config.example.json`，否则示例配置与真实默认值会脱节——`1.0.0` 之前就出过这个事（示例缺 `snip` 段）。
- 加载时 `_merge(DEFAULTS, user)` 深合并，用户配置里多的键保留、少的补默认。`alerts` 是唯一不做深合并的键（怕把用户清空的告警表又填回来）。
- 写入：先写 `.tmp` 再 `os.replace`，中途断电不会留下半截文件。
- **热生效 / 需重启**：设置页每行都标注了。真正需要重启的只有 `island.auto_cycle_s`（`QTimer` 在启动时一次性算好）和新增键的首次生效。其余都即时。

### `data/`

| 路径 | 内容 | 是否可删 |
| --- | --- | --- |
| `data/crash/*.log` | 会话日志（保留 40 个） | 可 |
| `data/clips/` | 剪贴板里的图片 | 可 |
| `data/snips/` | 截图默认保存目录（可改到别处） | 可 |
| `data/wordbook/wordbook.db` | 单词本（SQLite） | **不要** |
| `data/clipboard.json` | 剪贴板历史（明文！） | 可 |
| `data/translate_history.json` | 翻译历史（30 条） | 可 |
| `data/floatisle.lock` | 单实例锁 | 可（退出后自动释放） |
| `data/floatisle.log` | stdout/stderr 重定向 | 可 |

`data/` 整个目录在 `.gitignore` 里——里面有 API Key 附近的上下文、剪贴板全文、截图。**任何时候都不要把 `data/` 或 `config.json` 提交上去**，也不要把它们贴进 issue。

### 注册表

只碰 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\floatisle` 一个值，用于开机自启。卸载程序只删自己写的这个值，且删除前比对命令字符串。别的地方一律不动。

---

## 7. 质量门

提交前必跑，两条命令：

```powershell
cd D:\wisland-src
& .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
& .\.venv\Scripts\python.exe -m compileall -q floatisle
```

当前基线：**38 个用例全过**，`compileall` 返回 0。

| 测试文件 | 用例 | 覆盖 |
| --- | ---: | --- |
| `test_youdao.py` | 23 | 有道签名、分块、NMT/LLM、错误码、provider 切换、`TranslateService` 路由 |
| `test_usage.py` | 6 | 用量解析、Codex 会话计数、错误映射 |
| `test_lyrics.py` | 4 | 歌词时间轴、翻译合并 |
| `test_codex_process.py` | 2 | Codex 进程识别 |
| `test_desktop.py` | 2 | 屏幕 / 缩放换算 |
| `test_edge_strip.py` | 1 | 收起态细边命中 |

**测试注意事项**：

- 必须用 `-m unittest discover -s tests -p "test_*.py"`。加 `-t .` 会报 `Start directory is not importable`（`tests/` 不是包）。
- 涉及配置的用例一律 `cfg.set(..., save=False)`，并在 `tearDown` 还原——直接 `save=True` 会污染真实 `config.json`。
- Qt 相关的用例用 `QT_QPA_PLATFORM=offscreen`，并在 `setUpClass` 里先建 `QApplication`。
- `FakeIsland` / `FakeSvc` 这类替身写在测试文件里，不要为了测试给生产代码加钩子。

**人工验证**（自动化测不到的部分，改完对应模块手点一遍）：

| 改了 | 手点 |
| --- | --- |
| `ui/island.py`、`ui/shape.py`、`ui/glass.py` | 展开 / 收起 / 拖到四条边 / 换屏 / 换主题，看有没有残影和跳变 |
| `services/*` | 对应页面打开一次，看有没有报错弹窗 |
| `snip/*` | `F1` 截图 → 每种标注画一笔 → `Ctrl+Z` → `Enter` 复制 → `Ctrl+T` 贴图 → 滚轮缩放 → 中键关闭 |
| `app.py` 的菜单 / 热键 | 右键菜单每一项点一次；三个热键各按一次 |
| 打包相关 | 走一遍[发版清单](#4-发版流程)的第 8 步 |

---

## 8. 已知限制与技术债

按「影响用户」而不是「代码丑不丑」排序。修之前先确认值不值得。

### 影响用户的

1. **安装包未签名**：SmartScreen 拦截。需要代码签名证书，成本问题不是技术问题。
2. **只能单实例**：`QLockFile` 抢不到锁就打印「浮屿已在运行」并退出，不会把已有窗口拉出来。
3. **实时字幕首次要下 630 MB 模型**：下载器是自研的（`live/download.py`），不走 HuggingFace 的断点续传协议，网络抖动时整个重下。
4. **翻译历史只存不读**：`floatisle/services/translate.py:283` 写入、`:294` 有 `clear_history()`，但**没有任何 UI 读取或调用**。要么补一个「历史」弹层，要么把存储删掉——现在这样纯占磁盘。
5. **`island.scale` 是死配置**：`DEFAULTS` 里有 `"scale": 1.0`，全项目无人读取。要么接上缩放，要么删。

### 只影响维护的

6. **`Config.changed` 是死信号**：`floatisle/core/config.py:167` 声明了 `changed = QtCore.Signal()`，全项目无人 `emit`、无人 `connect`。想让设置页改造后自动刷新其他页面时才会用到它。
7. **`ui/pages/system.py` 里的 `TasksPage` / `PerfPage` 没注册**：`D:\wisland-src\floatisle\ui\pages\system.py:269` 与 `:339` 定义了窗口页和性能页，但 `app.py:256` 的 `pages` 列表里没有它们，所以用户点不到。要么接进导航，要么删掉。
8. **`app.py` 697 行且职责偏多**：页面装配、菜单、热键、自启、影像都在里面。真要拆，优先把「注册表 / 自启」与「右键菜单」拆成 `core/startup.py` 和 `ui/menu.py`——但改动面大，收益只是好看，不急。
9. **`ui/island.py` 1410 行**：走位、弹簧、绘制、命中、热键混在一起。同理，不急。
10. **缺 `docs/release-x.y.z.md`**：`docs/packaging.md` 的发布命令用 `--notes-file` 指向这个文件，但文件不存在。发版时要么创建，要么改成 `--generate-notes`（CI 里已经是后者）。

### 明确不做的

- 不做自动更新。安装包 146 MB，后台静默下载 + 替换运行中的进程，风险远大于收益。
- 不做多语言。UI 文案是中文硬编码，抽 i18n 的成本与收益不成比例。
- 不为测试而重构 UI。`ui/` 里的绘制逻辑用离屏渲染截图目检，不写像素级单测。

---

## 9. 升级依赖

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

**别升到 Python 3.13**：打包脚本硬校验 3.12（`packaging/build_installer.py:93`），因为要往 embed 目录塞 `win_amd64.pyd`，embed 官方只提供与解释器同版本的包。要升 Python 得同时改 `EMBED_SHA256` 与 `windows.iss` 里的路径。

---

## 10. 出问题时先看哪

| 症状 | 先看 |
| --- | --- |
| 闪退、没反应 | `data/crash/` 里最新的 `<时间>-<pid>.log`；读法见 [README](https://github.com/X-xiaoNian/floatIsle#崩溃记录) |
| 启动就退，没有日志 | 从命令行跑 `python run.pyw`，看控制台输出；`run.pyw` 的 `_Tee` 没来得及建时错误只在这里 |
| 提示「浮屿已在运行」但看不到窗口 | `data/floatisle.lock` 残留（进程被硬杀）；删掉重开 |
| 开机不自启 | 设置页开关是否灰；`HKCU\...\Run\floatisle` 的值是否等于 `_autostart_cmd()` |
| 设置项改了没反应 | 该行是否标注「需重启」；改的是不是死配置（见第 8 节） |
| 截图 `F1` 没反应 | 热键是否被别的程序占用；设置页「热键 → 截图」是否为空 |
| 翻译报错 | 设置页「服务」组：provider 是否选对、Key 是否填了、有道是否建成了「API」类型应用（否则报 205） |
| 打包失败 | `check_payload()` 抛 `Local build path in <文件>`——说明有构建机绝对路径被带进 payload，通常是新增的第三方包里写死了路径 |
