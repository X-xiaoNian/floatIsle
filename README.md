<div align="center">

# 浮屿 FloatIsle

**常驻 Windows 桌面的液态毛玻璃动态信息岛**

融合系统状态聚合、实时语音字幕、全局截图贴图、智能活岛交互与可扩展插件体系

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20x64-0078D6?style=flat-square&logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20(%E6%89%93%E5%8C%85%203.12)-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![PySide6](https://img.shields.io/badge/UI-PySide6-41CD52?style=flat-square&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![Version](https://img.shields.io/badge/Version-1.7.0-6366F1?style=flat-square)](CHANGELOG.md)
[![License](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](LICENSE)

[核心特性](#核心特性) · [界面预览](#界面预览) · [安装与运行](#安装与运行) · [交互指南](#交互指南) · [插件系统](#插件系统) · [配置参考](#配置参考) · [隐私与安全](#隐私与安全) · [开发指南](#开发指南)

<br>

<img src="docs/截图/home.png" alt="浮屿 FloatIsle 主界面" width="760">

</div>

---

## 项目简介

**浮屿（FloatIsle）** 是一款专为 Windows 10 / 11 打造的桌面液态毛玻璃信息岛。它以表面张力形态吸附于屏幕边缘：悬停时经弹簧物理动效自然展开，移开后自动收起；支持跨显示器自由拖拽与边缘吸附，并将媒体控制、消息提醒、行情天气、系统控制、剪贴板、翻译与实时字幕、全局截图等高频桌面工作流整合于同一轻盈入口。

---

## 核心特性

### 1. 液态视觉与桌面交互

- **液态边缘吸附**：胶囊与屏幕边缘以表面张力衔接；拖拽时呈现拉丝与断开形变，松手后自动吸附至最近屏幕边缘，并持久化记忆位置。
- **跨屏拖拽与位置锁定**：可从收起态胶囊或展开态导航栏空白处拖至任意显示器；亦可在设置中固定于中上、中下、中左或中右位置。
- **可定制导航栏**：长按导航图标即可拖拽重排页签顺序（写入 `island.page_order`）；页面数量增加时自动压缩间距与图标宽度，防止溢出屏幕。
- **多形态收起态**：支持 **时钟 / 小形象 / 正在播放** 三种视图，滚轮即可切换；开启飞书日历条后，时钟旁常驻「下一场会议 · 倒计时」并在会前轻幅提醒。
- **极简细边模式**：收起后仅在贴合边保留 `4 px` 逻辑像素的纤细触控带，悬停即刻展开，兼顾沉浸阅读与高频唤出。
- **十套主题与自定义渐变**：内置自动适配背景、浅色、深色、胭脂、晴空、暮光、极光、珊瑚、墨蓝及完全自定义模式；自定义模式支持调节渐变起止色、双端通透度与底边呼吸光带色彩。

### 2. 功能页面矩阵

| 页面 | 核心能力 |
| :--- | :--- |
| **主页** | 媒体播放控制、展开模式切换、鼠标穿透、一键静音、实时字幕入口及可自定义启动器栏 |
| **消息** | 聚合 QQ、微信、邮件与飞书通知；单击直达对应应用，支持按来源筛选与全文搜索 |
| **股票** | 支持 A 股、港股、美股实时行情与分时曲线，内置搜索添加自选股 |
| **天气** | 多城市管理，提供 8 个 3 小时精细预报与最多 5 天趋势预测；添加城市时弹出候选地点列表 |
| **控制** | 系统音量、屏幕亮度、WLAN 与蓝牙快速调节；检测到 Clash Verge 时自动扩展代理控制 |
| **性能** | CPU、GPU、内存 60 秒实时走势，网络与磁盘速率监控及高占用进程排行（仅打开该页时采样） |
| **剪贴板** | 文本与图片历史管理，支持单击复制、置顶、钉至桌面（贴图）与删除；内置「截图画廊」缩略图网格 |
| **翻译** | 多语言互译，一键切换 DeepSeek / 有道智云；集成实时字幕上翻、点词查词、单词本与历史回填 |
| **Agent** | 以随仓插件形式提供，只读扫描本机 Claude Code、DeepSeek Harness 与 Cursor 会话清单及用量详情（设置页「插件」卡可启停） |
| **设置** | 左栏十组分类索引 + 顶部跨组搜索（外观、交互、活岛、翻译、服务、邮箱、飞书、消息、工具、系统） |

### 3. 首页启动器

位于主页底部的快捷入口栏（默认包含「文件资源管理器」）：

- **灵活添加**：点击「＋」添加本地程序、文件夹、常用网址或浮屿内置动作（翻译剪贴板 / 截图 / 剪贴板 / 消息 / Agent / 设置）。
- **就地管理**：右键任意图标可重命名、更换自定义图标（本地文件或网络图片）、调整顺序或移除。
- **自动抓取图标**：网址项自动抓取站点 Favicon 并缓存至 `data/favicons/`。

### 4. 全局截图与桌面贴图

按下 `F1` 冻结全屏进入截图状态：悬停自动识别并高亮指针处窗口（桌面空白处选中整屏），单击即选中目标窗口，亦支持自由拖拽框选。工具条提供矩形、椭圆、箭头、画笔、马赛克、文字标注与撤销能力；支持 `Enter` 快捷交付、`Ctrl+T` 桌面贴图以及 `Ctrl+L` 手动滚动长截图。贴图窗口支持拖拽、滚轮缩放与双击倍率切换。完整说明请参阅 [截图与贴图功能指南](docs/snip.md)。

### 5. 实时语音字幕

完整本地音频采集链路：**系统声音（WASAPI Loopback）→ VAD 断句 → sherpa-onnx 离线语音识别 → 大模型流式翻译**。支持在收起态实时展示源语言与译文，翻译页顶部可随时切换识别与翻译语言，首次使用时按需下载语音模型。

---

## 界面预览

### 收起态三视图

<table>
  <tr>
    <td align="center" width="33%"><img src="docs/截图/compact_clock.png" alt="时钟视图"><br><sub><b>时钟视图</b></sub></td>
    <td align="center" width="33%"><img src="docs/截图/compact_pet.png" alt="小形象视图"><br><sub><b>小形象视图</b></sub></td>
    <td align="center" width="33%"><img src="docs/截图/compact_music.png" alt="音乐视图"><br><sub><b>音乐播放视图</b></sub></td>
  </tr>
</table>

### 主题风格

<table>
  <tr>
    <td align="center" width="50%"><img src="docs/截图/theme_sky.png" alt="晴空主题"><br><sub><b>晴空渐变</b></sub></td>
    <td align="center" width="50%"><img src="docs/截图/theme_light.png" alt="浅色主题"><br><sub><b>浅色毛玻璃</b></sub></td>
  </tr>
  <tr>
    <td align="center" width="50%"><img src="docs/截图/theme_dark.png" alt="深色主题"><br><sub><b>深色毛玻璃</b></sub></td>
    <td align="center" width="50%"><img src="docs/截图/theme_rouge.png" alt="胭脂主题"><br><sub><b>胭脂撞色</b></sub></td>
  </tr>
</table>

<details>
<summary><b>展开查看更多功能页面与表情预览</b></summary>
<br>
<table>
  <tr>
    <td align="center" width="50%"><img src="docs/截图/messages.png" alt="消息中心"><br><sub><b>消息中心</b></sub></td>
    <td align="center" width="50%"><img src="docs/截图/stocks.png" alt="行情面板"><br><sub><b>自选股行情</b></sub></td>
  </tr>
  <tr>
    <td align="center" width="50%"><img src="docs/截图/weather.png" alt="天气预报"><br><sub><b>多城市天气</b></sub></td>
    <td align="center" width="50%"><img src="docs/截图/clipboard.png" alt="剪贴板与截图画廊"><br><sub><b>剪贴板历史</b></sub></td>
  </tr>
  <tr>
    <td align="center" width="50%"><img src="docs/截图/translate.png" alt="多语言翻译"><br><sub><b>翻译面板</b></sub></td>
    <td align="center" width="50%"><img src="docs/截图/subtitles.png" alt="实时字幕"><br><sub><b>实时语音字幕</b></sub></td>
  </tr>
  <tr>
    <td align="center" width="50%"><img src="docs/截图/settings.png" alt="设置中心（浅色）"><br><sub><b>设置中心</b></sub></td>
    <td align="center" width="50%"><img src="docs/截图/settings_custom.png" alt="自定义渐变"><br><sub><b>自定义主题调色</b></sub></td>
  </tr>
</table>
<p align="center">
  <img src="docs/截图/expressions.png" alt="小形象表情集" width="760"><br>
  <sub><b>小形象表情体系（深浅双色适配）</b></sub>
</p>
</details>

---

## 安装与运行

### 环境要求

- **操作系统**：Windows 10 / 11（64 位）
- **源码运行**：Python 3.10+（推荐 **3.12 x64**，本地构建安装包硬性要求 3.12 x64）

### 方式一：源码运行（推荐）

1. 安装 [Python 3.12 (Windows x64)](https://www.python.org/downloads/windows/)，安装时勾选 **Add python.exe to PATH**。
2. 克隆本仓库：
   ```powershell
   git clone https://github.com/X-xiaoNian/floatIsle.git
   cd floatIsle
   ```
3. 双击运行 **`setup.bat`**，自动创建 `.venv` 虚拟环境并安装依赖（PyPI 连接受限时自动切换至清华镜像源）。
4. 双击运行 **`floatisle.vbs`** 无控制台启动浮屿。
5. **日常更新**：双击 **`update.bat`**，脚本将拉取最新主线代码并平滑重启运行中的实例（若网络拉取失败，不会中断当前实例）。

### 方式二：本地构建独立安装包

双击仓库根目录的 **`打包.bat`** 即可自动探测环境并构建独立安装程序（约 142 MB，内置 Python 3.12 运行时，无需目标机器预装 Python）。完整构建步骤与参数说明请参阅 [打包与分发指南](docs/packaging.md)。

> [!NOTE]
> 安装程序默认安装至 `%LOCALAPPDATA%\Programs\FloatIsle`，无需管理员权限。本仓库不分发预编译安装包；本地构建产物未经数字签名，首次运行时 Windows SmartScreen 可能弹出提示，点击「更多信息 → 仍要运行」即可。

### 卸载说明

先通过系统托盘右键菜单选择「退出浮屿」，再前往 Windows「设置 → 应用」中执行卸载。卸载过程将保留您的 `config.json`、`data/` 与 `models/` 目录，不会误删个人配置与数据。

---

## 交互指南

### 基础手势与全局热键

| 操作 / 快捷键 | 功能说明 |
| :--- | :--- |
| **悬停** | 弹性展开面板，自动恢复上次停留页面 |
| **移开鼠标** | 自动平滑收起为胶囊 |
| **双击胶囊** | 切换「长关」锁定状态（暂停自动悬停展开） |
| **滚轮（收起态）** | 循环切换时钟 / 小形象 / 正在播放三种视图 |
| **右键菜单** | 快速进入设置、切换显示页面、发起截图、切换主题 / 展开方式 / 鼠标穿透 / 开机自启、打开数据目录与崩溃日志 |
| `Ctrl + Alt + I` | 全局展开 / 收起浮屿 |
| `Ctrl + Alt + J` | 快速翻译当前剪贴板文本 |
| `Ctrl + Alt + V` | 打开剪贴板历史页面 |
| `F1` | 启动全局截图 |

> [!TIP]
> 若全局热键被其他应用程序占用，浮屿会在启动数秒后弹出气泡提示，并在右键菜单中以灰字标注冲突热键。您可前往设置页「系统 → 热键」更换组合键（留空表示禁用该热键）。

### 活岛（Living Island）与数字生命

在设置页开启「活岛效果」后，浮屿将根据桌面上下文与事件动态演化形态与表现（关闭总开关即可立即恢复静态行为）：

| 场景 / 交互 | 动态表现 |
| :--- | :--- |
| **拖入文本 / 网页图片** | 胶囊吸入内容并自动翻译，结果直接展开呈现（图片优先经本地 OCR 识别） |
| **拖入文件 / 文件夹** | 自动添加至主页启动器栏 |
| **拖入剪贴板历史条目** | 同上，直接吸入并执行翻译 |
| **前台为 IDE / 终端** | 收起态右侧显示运行中的 Agent 数量，胶囊形态略微收束为细长比例 |
| **正在播放音乐** | 收起态毛玻璃胶囊自动提取并浸染专辑封面主色 |
| **全屏观影 / 视频会议** | 自动压平为 `4 px` 半透明细边，降低视觉干扰 |
| **顶边贴合 + 浏览器前台** | 自动压为 `4 px` 细边避让浏览器标签栏，切回其他应用后自动恢复（`活岛 → 浏览器避让` 可关） |
| **收到新消息** | 胶囊鼓起回弹并触发来源色双拍光波脉冲；存在未读消息期间，底边呼吸光带（含细边态）持续保持最新未读来源色，右侧显示带数字的彩色未读角标 |
| **连续工作达 50 分钟** | 弹出休息提醒气泡，小形象伸懒腰或打哈欠提示起身活动；离开电脑 5 分钟自动重置计时 |
| **数字生命感（可选，默认关闭）** | 将通知、新邮件、切歌、Agent 轮次完成、吞噬成功、光标靠近及点击互动等事件输入本地生命内核，使小形象以低频克制的方式做出眨眼、好奇、开心、打哈欠等反馈；支持 **Life Leads**（消息到达时小形象先察觉再牵引出气泡）、**Agent 持续工作共振**（同会话 20 分钟内连续完成 3 轮以上触发更明显反馈，会话 ID 经本机密钥 HMAC 匿名处理，支持独立开关与强度滑杆）及安静时的**表情小剧场**（左右张望、犯困小憩、忽然开心，任意交互随时打断） |

### 设置中心结构

通过导航栏齿轮图标或右键菜单「设置…」进入。设置页按使用场景划分为十个独立分组，并支持顶部跨组关键字搜索（按功能卡片粒度命中）：

| 分组 | 管理内容 |
| :--- | :--- |
| **外观** | 主题配色、自定义渐变与呼吸灯光、展开方式、收起态视图、切页过渡动画、自动轮换 |
| **交互** | 位置固定、全屏隐藏、参与截图、鼠标穿透、极简细边、悬停延迟、毛玻璃采样帧率 |
| **活岛** | 活岛总开关、形态记忆、活视觉、可吞噬、浏览器避让、休息提醒、生命感与 Agent 事件影响 |
| **翻译** | 翻译服务商与 API 密钥、源/目标语言方向、离线语音识别模型管理 |
| **服务** | 天气城市与 OpenWeather Key、Agent 守望、插件目录定位与状态管理 |
| **邮箱** | 多账户 IMAP（QQ / 163 / Gmail 并存）、逐账户独立开关与默认类型 |
| **飞书** | App ID / App Secret、OAuth 授权、轮询间隔、跳过本人消息、飞书日历条 |
| **消息** | 通知唤起方式、隐私模式、任务栏闪烁进程映射、消息历史保留上限 |
| **工具** | 截图保存路径、桌面贴图数量上限、自动复制策略、剪贴板保留条数 |
| **系统** | 全局热键配置、开机自启、热重载配置、崩溃日志入口 |

> 大多数设置修改后立即生效，仅「自动轮换」与插件启停需重启浮屿生效。

---

## 插件系统

浮屿内置可扩展插件机制，支持从内置目录 `floatisle/plugins/` 与用户目录 `data/plugins/` 加载自定义页面。未启用的插件不会执行任何代码；单个插件发生异常仅隔离自身并写入崩溃日志，不影响主程序与其他插件运行。

### 快速编写一个插件

在 `data/plugins/`（可通过设置页「服务 → 插件」点击「打开」自动创建并定位）中新建一个 `.py` 文件，随后在设置页启用并重启浮屿：

```python
title = "示例页面"

def setup(ctx):
    from floatisle.ui.pages.base import Page

    class HelloPage(Page):
        key = "hello"
        glyph = "☀"      # 可使用 floatisle.ui.theme.G 中定义的图标码位
        title = "示例页面"
        height = 120

    return [HelloPage(ctx)]
```

仓库中的 `examples/plugins/` 目录提供了单文件型与包目录型两个可直接运行的参考示例（不随安装包分发）。

<details>
<summary><b>展开查看：插件生命周期状态与声明式依赖检查</b></summary>

#### 插件九态模型

设置页严格区分「配置已启用」与「当前进程实际运行状态」。关闭开关仅写入 `config.json`，不会在当前进程中热卸载已挂载页面，因此界面会如实提示重启后停用。

| 状态 | 含义说明 | 建议操作 |
| :--- | :--- | :--- |
| **未启用** | 已扫描到文件但开关关闭，代码零执行 | 开启开关并重启 |
| **当前仍在运行 · 重启后停用** | 开关已关闭，但当前进程仍持有已注册页面（含 `on_start` 失败但 `setup` 已成功的情形） | 重启浮屿以彻底停用 |
| **已启用 · 待重启生效** | 已写入启用配置，当前进程尚未加载 | 重启浮屿 |
| **已加载** | `import` 与 `setup(ctx)` 均执行成功 | 正常使用 |
| **已启动** | 可选生命周期钩子 `on_start(ctx)` 执行成功 | 正常使用 |
| **已停止** | 退出时 `on_stop(ctx)` 执行完毕 | — |
| **启动失败** | 导入、`setup` 或 `on_start` 抛出异常 | 查看摘要或点击「详情」写入日志 |
| **依赖不满足** | 静态环境检查未通过，或所依赖插件不可用 | 检查缺失依赖或修复前置插件 |
| **元信息错误** | `plugin.json` 非合法 JSON 或字段校验失败 | 点击「详情」定位错误字段 |

点击「重新扫描」仅刷新目录清单，不执行任何插件代码；放置不规范的条目将在列表下方逐条说明原因。

#### 声明式依赖检查（可选）

在插件目录放置 `plugin.json`（单文件插件放置同名 `<name>.json`），可在任何插件代码导入前完成静态环境校验：

```json
{
  "id": "hello",
  "name": "示例页面",
  "version": "1.0.0",
  "dependency_mode": "hybrid",
  "dependencies": {
    "python": ">=3.12,<3.13",
    "packages": { "httpx": ">=0.27,<1.0" },
    "plugins": ["base_plugin"]
  }
}
```

- **版本语法**：支持 `==`、`!=`、`>=`、`<=`、`>`、`<`、`~=` 及 `==1.2.*` 通配符，逗号分隔表示逻辑与；裸版本号按 `>=` 解释。
- **级联阻断**：若被依赖插件未通过校验或加载失败，依赖方将同步标记为「依赖不满足」并跳过加载，确保入口代码一行不执行。
- **零环境侵入**：依赖检查仅执行只读校验，不调用 `pip`、不修改 `.venv`、不自动启用其他插件。
- **模式说明**：当前支持 `shared` 与 `hybrid`（均校验共享环境）；声明 `isolated` 将被如实标记为不支持并跳过。

完整规范请参阅 [插件接口规范](docs/插件系统/接口规范.md) 与 [依赖检查规范](docs/插件系统/依赖检查.md)。

</details>

---

## 配置参考

首次启动将在程序根目录自动生成 `config.json`（完整默认模板见 [config.example.json](config.example.json)）。绝大多数选项可在设置页可视化调整；手动编辑后可通过托盘或岛体右键菜单「重新加载配置」使其生效。

### 常用配置项

| 配置键 | 说明 |
| :--- | :--- |
| `translate.provider` / `api_key` / `youdao.*` | 翻译服务商选择与对应密钥配置 |
| `hotkeys.*` | 全局快捷键绑定（展开、翻译剪贴板、剪贴板历史、截图） |
| `island.theme` / `position` / `glow` | 主题配色、位置锁定、收起态远侧边缘呼吸光带开关 |
| `island.page_order` / `hidden_pages` | 导航页签顺序（`home` 固定首位）与隐藏页面列表 |
| `island.page_transition` | 展开态切页动效：`dissolve`（溶解，默认）/ `push`（推移）/ `glass`（玻璃沉浮）/ `cut`（硬切） |
| `island.living.*` | 活岛总控与子项：`browser_strip`（顶边浏览器避让）、`rest.*`（休息教练）、`life.enabled`（生命感，默认关）、`life.agent_influence` / `agent_strength`（Agent 联动开关与 0–1 强度）、`life.reduce_motion`（全局减少动态） |
| `mail.imap` | 多账户 IMAP 邮箱列表与独立水位配置 |
| `feishu.*` / `feishu.calendar.*` | 飞书开放平台凭据、轮询策略与日历条设置（需日历只读权限并重新授权） |
| `agent.enabled` / `refresh_s` / `watch_*` | Agent 扫描范围（`claude` / `dsh` / `cursor`）、刷新周期与守望提醒配置 |
| `launcher` / `plugins.enabled` | 主页启动器条目与已启用插件列表（插件变更需重启） |

### 按需配置的外部服务与离线资源

| 功能模块 | 配置方式 |
| :--- | :--- |
| **翻译与字幕翻译** | 填写 DeepSeek API Key，或切换至有道智云并填写 `app_key` 与 `app_secret` |
| **离线语音识别模型** | 在翻译页点击「下载模型」（首次约 73–656 MB，支持断点续传） |
| **划词离线词典** | 运行 `scripts/download_models.py --dict` 下载推荐词典 |
| **OpenWeather 天气源** | 填写 `weather.api_key`；留空时默认使用免费的 Open-Meteo 接口 |
| **Agent 会话监控** | 零配置自动发现本机 `~/.claude`、`~/.dsh` 与 Cursor 会话目录 |

---

## 隐私与安全

> [!IMPORTANT]
> **本地优先设计**：所有配置与运行数据（`config.json`、`data/`、`models/`）均完整保存于本机。浮屿**不包含任何遥测统计、账号体系或云端同步**，不会在后台静默上传个人数据。

### 网络请求边界

仅当您主动使用对应功能时，程序才会向以下明确端点发起请求：

| 目标服务 | 触发场景 |
| :--- | :--- |
| `api.deepseek.com` | 使用 DeepSeek 翻译或实时字幕翻译 |
| `openapi.youdao.com` | 使用有道智云翻译 |
| 腾讯财经公开接口 | 打开股票页或配置自选股行情刷新 |
| OpenStreetMap / Photon | 添加天气城市时检索候选地点 |
| Open-Meteo / OpenWeather | 刷新天气数据 |
| 网易云音乐 / LRCLIB | 匹配并获取当前播放歌曲歌词 |
| Hugging Face / hf-mirror | 首次手动下载离线语音识别模型 |

### 本机读取说明

为实现通知聚合、媒体联动与监控能力，程序会按需读取 Windows 通知数据库、系统剪贴板、网易云本地日志、Thunderbird IMAP 配置及本机 Agent 会话目录。若担心屏幕共享或旁人窥视，可在设置页「消息」分组中开启**隐私模式**，仅保留发送者而不记录或展示消息正文。

---

## 开发指南

### 目录结构

```text
floatIsle/
├── run.pyw                 # 无控制台入口、--guard 守护进程与日志重定向
├── floatisle/
│   ├── app.py              # 应用装配、服务初始化、热键与右键菜单
│   ├── core/               # 配置管理、后台线程池、崩溃取证、插件装载、数字生命内核
│   ├── services/           # 媒体、音频、天气、股票、剪贴板、翻译、邮件、飞书、Agent 等服务
│   ├── live/               # 实时语音字幕流水线（WASAPI → VAD → ASR → 翻译）
│   ├── learn/              # 分词、离线词典与生词本
│   ├── ui/                 # 主窗口、自绘控件、液态几何、毛玻璃、主题配色与各功能页面
│   └── snip/               # 全局截图、标注与桌面贴图（按需懒加载）
├── plugins/                # 随仓插件源码（claude_panel、agent_page）
├── scripts/                # 模型下载、测试门禁与一键更新重启脚本
├── packaging/              # Inno Setup 与 uv 独立安装包构建脚本
├── tests/                  # 单元测试套件
└── docs/                   # 维护手册、架构设计与专题指南
```

### 运行测试

```powershell
.\.venv\Scripts\python.exe -m compileall -q floatisle
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" --buffer
```

### 故障与崩溃诊断

每次启动均会在 `data/crash/` 目录下生成独立的会话日志，自动记录 Python 异常、子线程异常、Qt 警告、原生崩溃栈（`faulthandler`）及守护进程捕获的退出码。如遇异常退出，排查最新生成的日志文件即可快速定位根因。

### 文档索引

| 文档 | 内容说明 |
| :--- | :--- |
| [docs/PROJECT.md](docs/PROJECT.md) | 维护者手册：项目边界、版本号规范、发版流程、代码地图、质量门与技术债 |
| [docs/packaging.md](docs/packaging.md) | 打包与分发指南：一键构建、流水线拆解与发版验收脚本 |
| [docs/snip.md](docs/snip.md) | 截图与贴图指南：交互操作、手动长截图原理与实现架构 |
| [CHANGELOG.md](CHANGELOG.md) | 完整版本更新日志 |

---

## 致谢与许可

- 实时字幕与生词本流水线移植自 [YishengTranslator-White](https://github.com/kayson-39/YishengTranslator-White)（MIT License）。
- 本项目基于 [MIT License](LICENSE) 开源。© 2026 FloatIsle Contributors.
