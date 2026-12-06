# 浮屿 FloatIsle

贴在屏幕边缘的液态毛玻璃胶囊。悬停弹性展开，鼠标移开自动收起；按住拖到别的显示器、别的边，它会记住位置。

Windows 10 / 11 x64 · Python 3.10+ · PySide6

<p align="center"><img src="docs/home.png" width="720"></p>

---

## 装

**源码运行**（仓库分发的方式就在这里）：

1. 装 [Python 3.10+](https://www.python.org/downloads/windows/)，勾选 **Add python.exe to PATH**
2. `git clone https://github.com/X-xiaoNian/FloatIsle.git`
3. 双击 **`setup.bat`**：建 `.venv`、装依赖（PyPI 不通时自动走清华镜像），三到五分钟
4. 双击 **`floatisle.vbs`** 启动

**想做成安装包**：见 [docs/packaging.md](docs/packaging.md)。Inno Setup 6 + uv，一条命令 22 秒出 `floatisle-<版本号>-windows-x64-setup.exe`（约 146 MB，自带 Python 运行时，装到 `%LOCALAPPDATA%\Programs\FloatIsle`，不需要管理员）。这个仓库不发布构建产物，安装包自己打。

安装包没签名，首次运行会弹 SmartScreen，点「更多信息 → 仍要运行」。

**卸载**：先退出（托盘右键 → 退出浮屿），再从「设置 → 应用」卸载。`config.json`、`data`、`models` 会保留，重装后接着用。

---

## 有什么

### 岛本身

- **液态外形**：与屏幕边缘以表面张力相连；按住拖动会拉丝、断开，松手吸附最近的边
- **跨屏拖动**：从收起的胶囊或展开后的导航栏空白处拖，在目标屏松手
- **位置固定**：外观设置里用滑块把岛钉在中上 / 中下 / 中左 / 中右，选中后不能再拖动；选「自由」才拖到哪记到哪
- **收起态**：时钟 / 小形象 / 正在播放，滚轮切换
- **小形象**：发光双眼跟着鼠标看，靠近时随机换表情，按压会被挤歪
- **极简细边**：收起后只在吸附边留 4 个逻辑像素、96 长，悬停即展开
- **配色**：十档——跟随背景自动 / 浅色毛玻璃 / 深色毛玻璃 / 胭脂撞色 / 晴空渐变 / 暮光流光 / 极光呼吸 / 珊瑚渐变 / 墨蓝 / 自定义。「跟随背景自动」按身后画面亮度自动换深浅；「暮光流光」「极光呼吸」带轻量动效。选「自定义」后设置页会展开一块编辑区：两个色块点开是取色器（带 Alpha），分别定胶囊毛玻璃的渐变起点与终点，右滑杆调两端通透度，「从预设起步」可把上面四档渐变之一抓来当起点（下拉会跟着当前渐变回填，手改过就显示「自定义」），「恢复默认」清空回到内置色板；改完立刻生效，值存在 `config.json` 的 `island.custom_palette`（只写你改过的那几项，缺键退回内置默认；文字与卡片深浅按渐变整体亮度自动配）

### 页面（导航栏九个）

| 页面 | 内容 |
| --- | --- |
| 主页 | 播放控制、展开方式、可穿透、静音、实时字幕、可自定义的启动器（见下） |
| 消息 | QQ / 微信 / 邮件 / 飞书提醒。前三个读 Windows 通知库与任务栏闪烁，取发送者与消息正文（QQ 需开启「通知显示消息摘要」；微信只认闪烁）；飞书走开放平台 API，不装客户端也能收。点一条就打开对应的应用：QQ → QQ 面板，微信 → 微信，邮件 → 浏览器打开对应网页版（QQ / 163 / Gmail，按设置里的邮箱类型），飞书 → 本地客户端（装了就直接唤出，收在托盘里也会顶到前台；没装才开设置里的网页版地址，留空用官方网页版入口）；历史跨天时右侧时间会标「昨天」或具体日期，不只是一串时分。邮件读不到正文，所以不会弹详情小窗 |
| 股票 | A 股 / 港股 / 美股行情与分时，点 + 搜索添加 |
| 天气 | 多城市，接下来 8 个 3 小时步长 + 最多 5 天预报。加城市时输入名字后**弹出候选列表**（带所在省市、类型、是否只是小地名），点一条落库，同名地不会再认错；已有城市右键可「重新定位该城市」 |
| 控制 | 音量、亮度、WLAN、蓝牙；检测到 Clash Verge 时多出代理控制 |
| 剪贴板 | 最近 10 条文字 / 图片，点击复制；底栏 ↑ 置顶、图钉 钉到屏幕上、× 删除 |
| 翻译 | 任意语言互译，顶部两个下拉直接换源 / 目标语言，同一行一键切 DeepSeek / 有道；「实时字幕」里滚轮上翻看之前说过的句子，点词查词、加单词本 |
| Agent | 本机 Claude Code 与 DeepSeek Harness 的会话清单，做成仪表盘：「数据概览」是四张等高 KPI 卡（总会话 / 运行中 / 空闲 / 已完成，数字放大、按状态上色），下面一张 Provider 分布卡，一条分色堆叠条 + 一行图例（名称 / 条数 / 占比）；「会话监控」是搜索框、胶囊只看某一家、右侧换排序（最近活动 / 名称）。会话卡压成紧凑两行（状态徽标 + 标题 + 相对时间；来源 · 项目/末级目录），鼠标停在卡上会把简路径换成完整工作目录。点一张卡右侧滑出详情（默认收起，再点同一张或点右上角 × 收回）：状态与 Provider 胶囊、模型、Input / Output / Cache Read / Cache Write / Total、项目、Session ID、创建与最后活动时间；底下三个按钮：打开会话、复制 Session ID、打开项目目录，「项目」行尾还挂了个只复制目录的小图标。**打开会话**对 Claude Code 是新开终端跑 `claude --resume <id>`；DeepSeek Harness 桌面端没有按会话直达的入口（`dsh://open` 只认裸链接，第二实例也不读参数），所以对它是把 Harness 窗口唤到前台、会话自己在列表里点，按钮文字也相应写成「切到 Harness」。唤出走的是替用户点一下托盘图标（发 Electron 的托盘回调 `WM_APP+1`），不用 `ShowWindow` 强显 —— 强显出来的 Electron 窗口画面还在，但点哪都没反应。窗口窄到放不下双栏时改成一次只看一块，详情占满整宽。**只读本地记录，不联网** |
| 设置 | 见下 |

### 首页启动器

主页最底下那一条是可以自己配的，默认只有一个「文件资源管理器」。

- 点末尾那个虚线「＋」：添加程序（可多选）、文件夹、网址，或浮屿自己的动作（翻译剪贴板 / 截图 / 剪贴板 / 消息 / Agent / 设置）
- 右键任意一格：重命名、本地图标…、网络图标…、恢复默认图标、上移、下移、从主页移除
- 图标默认取目标文件的系统图标（`.exe` / 快捷方式 / 文件夹都行）；网址项会**自动抓站点图标**（缓存到 `data/favicons/`，抓不到就用地球码位）
- 换图标既可以选本地图片 / 另一个程序，也可以直接贴一个图片直链；网址弹窗里左边会实时预览抓到的图标
- 添加程序 / 文件夹 / 换图标的窗口是置顶的，不会被浮屿自身挡住，也不会沉到别的窗口后面；会记住上次停过的目录

配置存在 `config.json` 的 `launcher` 数组里，一条一项：`path` 是程序 / 文件夹 / 网址（网址会自动补 `https://`），`action` 表示浮屿动作（此时不需要 `path`），`name` 是显示名，`icon` 可选（本地图片 / 程序路径，或 `http(s)://` 图片直链）。

### 截图 / 贴图

`F1` 冻结全屏框选，工具条左端实时显示当前工具（鼠标滑过按钮会临时显示那个按钮的说明），右侧依次是选择、矩形、椭圆、箭头、画笔、马赛克、文字 ｜ 撤销、贴图、保存、长截图、关闭、确认。工具条固定浅色，不跟随主题，`Ctrl+Z` 撤销；`Enter` 或点红色「确认」交付（默认复制，`auto_copy` 关掉则贴图）、`Ctrl+C` 复制、`Ctrl+S` 保存、`Ctrl+T` 贴到屏幕上、`Ctrl+L` 长截图（框住可滚动区域后**自己往下滚**，点「结束」交付，所以只截中间一段也行）、`Esc` 关闭。贴图可拖动、滚轮缩放、双击在 1× / 2× 之间跳，右键菜单调不透明度，中键关闭。快捷键在右键菜单「设置截图快捷键」里录。详见 [docs/snip.md](docs/snip.md)。

### 实时字幕

系统声音 → 语音识别（sherpa-onnx，首次在翻译页点「下载模型」）→ 翻译，收起态上源语言一行、译文一行。语言在翻译页顶部的两个下拉里选（「设置 → 服务 → 翻译方向」里也能改，两处联动）；识别模型可选日语、中文、中英日韩粤或全语言 Whisper。翻译页的「实时字幕」里滚轮可上翻之前的句子。

### 设置页

导航栏最右边那个齿轮，或右键菜单最上面的「设置…」。三组：

- **外观**：主题、自定义渐变（选「自定义」时展开：渐变起点 / 终点色块 + 通透度滑杆 + 从预设起步 + 恢复默认）、展开方式、收起态、自动轮换、位置固定（滑块，同自动轮换那组）、全屏时隐藏、出现在截图里、鼠标穿透、收起时留细边、活岛效果（总开关 + 形态记忆 / 活视觉 / 可吞噬 / 小卫星 / 调试角标）
- **服务**：翻译服务商与密钥（选 DeepSeek 还是有道之后，下面的密钥输入区会跟着翻到对应那一页）、翻译方向与识别模型、天气（城市 / OpenWeather Key / 刷新间隔）、邮件账户、飞书（App ID / App Secret / 授权 / 检查间隔 / 跳过我发的 / 网页版兜底地址）
- **高级**：热键、截图（保存目录 / 贴图上限 / Enter 复制 / 截完释放内存）、手感（悬停延迟 / 收起延迟 / 毛玻璃帧率默认 12，越高越顺滑也越费电 / 剪贴板上限）、开机自启、重新加载配置、崩溃记录（打标记 / 打开日志目录）

改完立即生效的不用重启（主题、展开方式、收起态、开关、密钥、热键都是即时生效的）；只有「自动轮换」需要重启，那一行下面有标注。

### 崩溃记录

每次启动在 `data/crash/` 开一个会话日志：Python 异常、线程异常、Qt 消息、原生崩溃（faulthandler 全线程栈）、心跳、退出码全部落盘。闪退以后翻最新的那个就能知道死在哪。

---

## 操作

| 动作 | 结果 |
| --- | --- |
| 悬停 | 展开，停在上次看的页面 |
| 移开 | 收起 |
| 双击 | 切换「长关」（不再自动展开） |
| 右键 | 菜单：设置、显示页面、截图、编辑配置、主题、展开方式、可穿透、开机自启、打开数据目录 / 崩溃日志、退出 |
| `Ctrl+Alt+I` | 展开 / 收起 |
| `Ctrl+Alt+J` | 翻译剪贴板 |
| `Ctrl+Alt+V` | 剪贴板历史 |
| `F1` | 截图 |

滚轮在收起态上循环切换时钟 / 小形象 / 正在播放；字幕页里滚轮上翻看之前的句子，右下角「回到最新」跳回。

主页底部启动器：点末尾「＋」添加程序 / 文件夹 / 网址 / 浮屿动作，右键某一格改名、换图标（本地图片或网络图片直链）、恢复默认图标、上移、下移、移除。网址项会自动抓站点图标。

活岛（外观设置里的「活岛效果」开着时）：

| 动作 | 结果 |
| --- | --- |
| 从别的程序把文字 / 网页里的图片拖到岛上 | 吸进去并翻译，结果直接摊在胶囊上（右侧可复制 / 关闭）；图片先本地 OCR |
| 把文件 / 文件夹拖到岛上 | 加进主页启动器，跟点「＋」一样；结果摊在胶囊上，多一个「打开」键 |
| 把剪贴板历史里的文本 / 图片拖到岛上 | 同上，吸入并翻译，结果摊在胶囊上 |
| 拖着东西靠近岛（还没压到胶囊上） | 胶囊外一圈算落点，小形象先切吞噬/吃表情 |
| 把小卫星拖回岛上 | 融合消失 |
| 双击小卫星 | 收回 |
| 长按一条消息 / 一只自选股 / 一条 Agent 会话 / 一张译文卡片 | 分裂成小卫星，之后未读数 / 行情 / 会话状态 / 译文实时跟着它变 |
| 收起态直接长按岛本身 | 把最近一条未读消息分裂出去 |
| 把小卫星拖到另一块屏幕 | 可以，跨屏放着不回来 |
| 前台是 IDE / 终端 | 收起态右侧显示运行中的 Agent 数量，形状略变细长 |
| 正在放音乐 | 收起态胶囊染上封面主色 |
| 全屏看视频 / 开会 | 压成 4 px 细边、8 成不透明 |
| 来新消息 | 胶囊鼓起一下再回弹 |

拖不动 / 不想看到这些效果时，设置 → 外观 → 活岛效果关掉总开关，岛立刻回到原来的样子。

**网址没有图标 / 图标是地球**

抓站点图标要走网络。直连 `favicon.ico` 失败后会依次试 favicon.im、DuckDuckGo，再解析页面里的 `<link rel="icon">`；全都拿不到就保留地球码位（比如 `example.com` 本身就没有 favicon）。如果站点在内网、或者需要代理才通，先把设置 → 服务里的代理开好——图标抓取会读系统代理（结果只缓存 15 秒，中途开代理不用重启浮屿）。想强制重抓，右键那格 →「恢复默认图标」再等一会儿。

---

## 配置

`config.json` 在程序目录，首次启动自动生成，改完右键 → 重新加载配置。设置页能改绝大部分，剩下的手改：

```jsonc
{
  "translate": {
    "provider": "youdao",              // deepseek | youdao
    "api_key": "",                     // DeepSeek
    "youdao": {
      "app_key": "",
      "app_secret": "",
      "mode": "nmt",                   // nmt 文本翻译 | llm 大模型翻译
      "llm_option": 0                  // 0 子曰 pro 14B | 3 子曰 lite 1.5B
    }
  },
  "hotkeys": { "toggle": "Ctrl+Alt+I", "translate": "Ctrl+Alt+J",
               "clipboard": "Ctrl+Alt+V", "snip": "F1" },
  "snip": { "save_dir": "", "max_pins": 3, "auto_copy": true, "trim_after_close": true },
  "apps": { "restore_hotkey": { "qq.exe": "Ctrl+Alt+Z",
                                "weixin.exe": "Ctrl+Alt+W", "wechat.exe": "Ctrl+Alt+W" } },
  "island": { "theme": "auto", "expand_mode": "hover",
              "custom_palette": { "tint": [50, 171, 253, 215],
                                  "tint2": [247, 239, 225, 230] },
              "compact_view": "clock", "position": "free", "autostart": false,
              "living": { "enabled": true, "morph": true, "visual": true,
                          "absorb": true, "satellites": true,
                          "max_satellites": 3, "debug": false } },
  "mail": {
    "interval_s": 120,
    "imap": [ /* {"user":"you@qq.com","password":"授权码","host":"","port":993,
                  "provider":"qq","enabled":true} */ ]
  },
  "feishu": {
    "enabled": false,
    "app_id": "",                      // 企业自建应用的 App ID
    "app_secret": "",
    "interval_s": 20,                  // 检查间隔；搜索接口限额 100 次/分钟
    "redirect_port": 8917,             // 授权回跳端口，要和开放平台登记的一致
    "skip_self": true,                 // 自己发的消息不提醒
    "mute_chats": []                   // 不提醒的会话：群名或 oc_ 开头的 chat_id
  },
  "agent": {
    "enabled": ["claude", "dsh"],       // 要扫哪些本地 Agent；空数组 = 一个都不探测
    "refresh_s": 60,                    // 进页自动刷新的节流秒数；0 = 只手动刷新
    "max_sessions": 60                  // 列表最多渲染多少条
  },
  "launcher": [
    { "name": "文件资源管理器", "path": "C:/Windows/explorer.exe" },
    { "name": "翻译剪贴板", "action": "translate" },
    { "name": "GitHub", "path": "https://github.com" }
  ]
}
```

`island.position` 就是设置页「外观 → 位置固定」：`free` 自由拖动（拖到哪记到哪，落在 `island.edge` + `island.pos`），`top` / `bottom` / `left` / `right` 分别钉在中上、中下、中左、中右，此时位置由它决定、`edge` / `pos` 不再生效，岛也不能拖动。设置页里这一项和「自动轮换」一样是滑块，不是下拉框。

`apps.restore_hotkey` 是消息页点击时用的「显示窗口」热键：浮屿先找已经可见的窗口直接切过去，找不到就模拟发这个热键，让应用自己把面板展开（托盘里收着的也能唤出来）。QQ 默认 `Ctrl+Alt+Z`、微信默认 `Ctrl+Alt+W`；如果你在应用里改过，这里改成一样的即可。飞书不需要配：客户端默认装在 `%LOCALAPPDATA%\Feishu`（国际版 `%LOCALAPPDATA%\Lark`），浮屿会自己找；托盘里收着时再拉一次 exe，单实例会把它已有的主窗口顶到前台。

`launcher` 是主页底部那条启动器，一条一项：`path` 程序 / 文件夹 / 网址，`name` 显示名，`icon` 可选（本地图片 / 另一个程序的路径，或 `https://…` 图片直链；网址项不写 `icon` 就自动抓站点图标），`action` 表示浮屿动作（`translate` / `snip` / `clipboard` / `messages` / `usage` / `settings`，此时不用写 `path`）。界面上点「＋」和右键就能改，手改完右键 → 重新加载配置。

`island.living` 是「活岛效果」总开关（对应设置页「外观 → 活岛效果」）。`enabled` 关掉后分类轮询、形变、染色、小卫星全部立刻停工，岛回到没有这套功能前的样子；`morph` 只管形状（前台是 IDE / 终端时略变细长、全屏时收成 4 像素细边、来消息鼓起一下），`visual` 只管颜色与透明（专辑主色染色、全屏时透明度 +20%），`absorb` 管吸入（别的程序拖进来的文字 / 网页图片 / 文件 / 文件夹 / 网址，以及剪贴板文本 → 翻译，剪贴板图片 → 识别并翻译），`satellites` 管长按分裂出来的小胶囊，`max_satellites` 是同时最多几颗（超出回收最旧的，和截图贴图的 `snip.max_pins` 互不相干），`debug` 打开后收起态角落会显示当前模式与前台分类，排查用。

### 需要额外配的

| 功能 | 怎么弄 |
| --- | --- |
| 翻译 / 字幕的中文翻译 | **DeepSeek**：`translate.api_key`。**有道智云**：`translate.provider` 设为 `youdao`，填 `youdao.app_key` / `app_secret`——翻译页右上角按钮可一键切换 |
| 实时字幕的识别模型 | 不用配。翻译页点「下载模型」（默认 Whisper Base 161 MB，全语言；也有 73 MB 日语、82 MB 中文轻量版和各种 240~656 MB 的专用模型，断点续传，连不上 Hugging Face 自动转 hf-mirror）。设置 → 服务 → 识别模型 里换，或 `scripts\download_models.py --list` 看清单 |
| 点词查词的词典 | `.\runtime\python.exe scripts\download_models.py --dict`（源码版用 `.\.venv\Scripts\python.exe`） |
| 天气用 OpenWeather | `weather.api_key`，留空走 Open-Meteo（免费、无需 Key） |
| Agent 页的会话清单 | 不用配。自动发现本机 `~/.claude/projects/` 与 `~/.dsh/storages/session_projcache/sessions/`，只读不改；两个目录都不存在时页面会说明「没有检测到」。想关掉某一个就把 `agent.enabled` 里的 id 删掉 |
| 邮件未读 | 设置 → 服务 → 邮件：点「添加账户」，每行开头选类型（自动识别 / QQ / 163 / Gmail），填账号与授权码，**可加任意多个账户同时检查**（各账户独立记水位、独立提醒）。类型选「自动识别」时按账号域名推服务器，选具体类型就以你选的为准（行尾小字写着实际会连哪台）；点开邮件时用浏览器打开对应网页版 |
| 飞书消息 | **不用装飞书客户端**。去 [open.feishu.cn](https://open.feishu.cn) 建一个**企业自建应用**，在「凭证与基础信息」抄下 App ID / App Secret 填进设置 → 服务 → 飞书；在「权限管理」加上 `search:message`、`im:message:readonly`、`im:message.p2p_msg:get_as_user`、`im:message.group_msg:get_as_user`、`contact:user.base:readonly`、`offline_access`；在「安全设置 → 重定向 URL」登记 `http://127.0.0.1:8917/callback`（端口要和设置里的回调端口一致）；发布一个版本让管理员批准。最后回设置页点「去授权」，用你自己的飞书账号同意一次即可——之后靠 refresh_token 自动续期，**授权满 365 天要重新点一次** |

---

## 常见问题

**双击 vbs 报 80070002 / 没反应 / No module named 'PySide6'**
依赖没装进 `.venv`。运行 `setup.bat`，别用全局 `pip install`。还不行就删掉 `.venv` 重跑。日志在 `data\floatisle.log`。

**实时字幕没反应**
第一次要下载模型，按钮旁有进度。下载失败就查网络 / 代理后再点一次，会接着下。没有任何翻译密钥时只显示原文、不翻译。

**有道报 205 / 110**
在 ai.youdao.com 建应用时必须选 **「API」** 平台类型（Android / iOS 的 AppKey 用不了），并给这个应用开通「文本翻译」或「大模型翻译」服务。报 202 是签名失败，检查 `app_secret`。

**程序突然消失（闪退）**
打开 `data\crash\` 最新的 `<时间>-<pid>.log`：

- 最后一条心跳的时间 ≈ 掉线时刻
- `#### ` 开头的段 = Python 未捕获异常，下面就是完整栈
- `Windows fatal exception` = 原生崩溃，下面带所有线程的栈
- 日志突然断掉、而 `alive.txt` 比它新 → 是主循环卡死，不是进程退出

**没显示正在播放 / 没歌词**
网易云不用配（读它的本地日志）；QQ 音乐要在 设置 → 常规设置 勾选「显示系统媒体传输控制(SMTC)」。没接系统媒体控件的播放器，播放按钮会改发键盘媒体键。

**不想自动切到音乐 / 不要歌词**
`config.json → media.auto_show` / `media.lyrics` 改 false。

**蓝牙磁贴是灰的**
没有蓝牙适配器，或驱动不支持系统开关。点它会打开系统蓝牙设置。

**热键无效**
可能被别的软件占了。设置页 → 高级 → 热键 里改。截图默认 `F1`，和 IDE 的帮助键冲突很常见，先在右键菜单「设置截图快捷键」换一个。

**有新邮件但没提醒**
邮件走两条路：浮屿自己直连 IMAP 拉新邮件（`mailcheck.py`，按「检查间隔」轮询），以及 QQ / Thunderbird 自己弹的 toast（从 Windows 通知库读）。两条路报到同一封时只保留一条，**标题相同但其实是两封不同邮件**（连续回复、邮件列表里的跟帖都长这样）会各自提醒一次。

排查顺序：

1. 设置 → 服务 → 邮件里的账户列表——没有账户、或某个账户后面写着「待填授权码」时，浮屿不会连它；
2. 把「检查间隔」的数字改一下再按回车——改完会立即重新计时并马上查一次，不用重启浮屿；间隔最小 30 秒（填 5 也按 30 走）；
3. 多账户时逐个看：增删改账户本身也会立刻重排一次检查，但如果某个账户的授权码填错，只有它自己不出声（`data\floatisle.log` 里是它自己的主机名）；
4. QQ 邮箱要单独开 IMAP：QQ 邮箱网页版 → 设置 → 账户 → 开启 IMAP/SMTP 服务 → 生成授权码，**授权码填在该账户的「授权码」里，不是 QQ 密码**；163 同样要开 IMAP，Gmail 要用应用专用密码；
5. 消息页的「邮件」磁贴点开是网页版，能不能点进去只说明浏览器跳转正常，和 IMAP 无关；
6. 真的连不上时 `data\floatisle.log` 里会有 `IMAP 检查失败 <服务器>: <原因>`（超时 / 认证失败 / 服务未开启），照这行查；同时 `data\crash\` 当次会话日志里有 `IMAP 检查失败 <主机>: …` 与 `IMAP <账号>: 新邮件 N 封 …` 两行，能直接看出是哪个账户没连上、哪个账户真的收到了。

**setup.bat 提示找不到 Python**
装的时候没勾 Add to PATH。重跑安装程序选 Modify 勾上。

---

## 效果图

收起态三种：时钟 / 形象 / 正在播放。

<p align="center">
<img src="docs/compact_clock.png" width="260">&nbsp;
<img src="docs/compact_pet.png" width="200">&nbsp;
<img src="docs/compact_music.png" width="260">
</p>

展开后的四套配色：

<p align="center">
<img src="docs/theme_sky.png" width="420">
<img src="docs/theme_light.png" width="420">
</p>
<p align="center">
<img src="docs/theme_dark.png" width="420">
<img src="docs/theme_rouge.png" width="420">
</p>

小形象的十二种表情（上排深色主题、下排浅色主题）：

<p align="center"><img src="docs/expressions.png" width="900"></p>

实时字幕：原文一行、译文一行，滚轮上翻看之前说过的句子。

<p align="center"><img src="docs/subtitles.png" width="620"></p>

其余页面：

<p align="center">
<img src="docs/stocks.png" width="440">
<img src="docs/weather.png" width="440">
</p>
<p align="center">
<img src="docs/messages.png" width="440">
<img src="docs/clipboard.png" width="440">
</p>
<p align="center">
<img src="docs/translate.png" width="440">
</p>
<p align="center">
<img src="docs/settings.png" width="400">
<img src="docs/settings_dark.png" width="400">
</p>
<p align="center">
<img src="docs/settings_custom.png" width="440">
</p>

---

## 隐私

所有数据都在本机：`config.json`（含你的 API Key）、`data/`（剪贴板历史、截图、单词本、崩溃日志）。没有遥测，没有账号，不上传任何东西。

外发请求只有这些，且都在你显式使用对应功能时发生：

| 去向 | 什么时候 |
| --- | --- |
| `api.deepseek.com` | 用 DeepSeek 翻译时，只发待译文本 + 你的 Key |
| `openapi.youdao.com` | 用有道翻译时，同上 |
| `qt.gtimg.cn` 等腾讯财经 | 打开股票页 / 有自选股时 |
| `nominatim.openstreetmap.org` | 加城市时查候选地点 / 重新定位时查经纬度 |
| `api.open-meteo.com` 或 `api.openweathermap.org` | 天气刷新 |
| `music.163.com`、`lrclib.net` | 查歌词 |
| `huggingface.co` / `hf-mirror.com` | 首次下载语音模型 |
| `gstatic.com/generate_204` | 网络连通性探测 |

会读本机的东西：Windows 通知库（发送者与消息正文，可用「隐私模式」关掉）、剪贴板、网易云日志、Thunderbird 的 IMAP 配置（只取 host / 账号）、`~/.codex/sessions` 的 token 计数，以及 Agent 页的两个会话目录（`~/.claude/projects/` 的 `*.jsonl`、`~/.dsh/storages/session_projcache/sessions/` 的 `*.json`，后者只额外 `stat` 一下 `~/.dsh/sessions/` 判断会话文件是否还在）。

---

## 开发

```
floatisle/
  app.py            入口、页面装配、右键菜单、热键分发
  core/             配置、后台线程、崩溃记录
  services/         天气、股票、媒体、剪贴板、翻译、有道、邮件、用量、Clash…
  services/agent/   本机 Agent 会话扫描（Claude Code / DeepSeek Harness，只读）
  live/             实时字幕流水线（音频 → 识别 → 分段 → 翻译）
  learn/            词典、分词、单词本
  ui/               island.py 主窗口、widgets.py 自绘控件、theme.py 配色、pages/
  snip/             截图与贴图（懒加载）
tests/              326 个单元测试
```

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
```

版本号规则、发版清单、代码地图、质量门、已知技术债 → [docs/PROJECT.md](docs/PROJECT.md)。
打包 → [docs/packaging.md](docs/packaging.md)。截图模块 → [docs/snip.md](docs/snip.md)。
改动记录 → [CHANGELOG.md](CHANGELOG.md)。

---

实时字幕与单词本流水线移植自 [YishengTranslator-White](https://github.com/kayson-39/YishengTranslator-White)（MIT）。

MIT License © 2026 FloatIsle contributors
