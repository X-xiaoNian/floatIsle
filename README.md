# 浮屿 FloatIsle

贴在屏幕边缘的液态毛玻璃胶囊。悬停弹性展开，鼠标移开自动收起；按住拖到别的显示器、别的边，它会记住位置。

Windows 10 / 11 x64 · Python 3.10+ · PySide6

<p align="center"><img src="docs/截图/home.png" width="720"></p>

---

## 装

**源码运行**

1. 装 [Python 3.10+](https://www.python.org/downloads/windows/)，勾选 **Add python.exe to PATH**
2. `git clone https://github.com/X-xiaoNian/floatIsle.git`
3. 双击 **`setup.bat`**：建 `.venv`、装依赖（PyPI 不通时自动走清华镜像）
4. 双击 **`floatisle.vbs`** 启动

**做成安装包**

双击仓库根目录的 **`打包.bat`**。详见 [docs/packaging.md](docs/packaging.md)。

产物约 142 MB，自带 Python 运行时，装到 `%LOCALAPPDATA%\Programs\FloatIsle`，不需要管理员。本仓库不发布构建产物，安装包自己打。

安装包没签名，首次运行会弹 SmartScreen，点「更多信息 → 仍要运行」。

**卸载**：先退出（托盘右键 → 退出浮屿），再从「设置 → 应用」卸载。`config.json`、`data`、`models` 会保留。

---

## 能干什么

### 岛

- **液态外形**：与屏幕边缘以表面张力相连；拖动时拉丝、断开，松手吸附最近的边
- **跨屏拖动**：从收起的胶囊或展开后的导航栏空白处拖，在目标屏松手
- **位置固定**：设置里可钉在中上 / 中下 / 中左 / 中右，选中后不能再拖动
- **收起态**：时钟 / 小形象 / 正在播放，滚轮切换；开飞书日历条后时钟旁常驻「下一场会议 · 倒计时」，会前几分钟岛鼓一下
- **小形象**：发光双眼跟着鼠标看，靠近时随机换表情，按压会被挤歪
- **极简细边**：收起后只在吸附边留 4 个逻辑像素，悬停即展开
- **配色**：跟随背景自动 / 浅色 / 深色 / 胭脂 / 晴空 / 暮光 / 极光 / 珊瑚 / 墨蓝 / 自定义。自定义可调渐变起点与终点、通透度

### 页面

| 页面 | 内容 |
| --- | --- |
| 主页 | 播放控制、展开方式、可穿透、静音、实时字幕、可自定义的启动器 |
| 消息 | QQ / 微信 / 邮件 / 飞书提醒。点一条打开对应应用；可按类型筛选、搜索 |
| 股票 | A 股 / 港股 / 美股行情与分时，点 + 搜索添加 |
| 天气 | 多城市，8 个 3 小时步长 + 最多 5 天预报；加城市时弹出候选列表 |
| 控制 | 音量、亮度、WLAN、蓝牙；检测到 Clash Verge 时多出代理控制 |
| 性能 | CPU / GPU / 内存（60 秒走势）、网络与磁盘速率、占用最高的进程；只在打开这页时采样 |
| 剪贴板 | 最近文字 / 图片，点击复制，可置顶、钉到屏幕上、删除；另一分类是截图缩略图网格 |
| 翻译 | 任意语言互译，一键切 DeepSeek / 有道；实时字幕可滚轮上翻，点词查词、加单词本；历史可回填 |
| Agent | 本机 Claude Code 与 DeepSeek Harness 的会话清单（仪表盘 + 详情）；只读本地记录，不联网 |
| 设置 | 外观 / 服务 / 高级三组 |

### 首页启动器

主页底部一条，默认只有「文件资源管理器」。

- 点「＋」：添加程序、文件夹、网址，或浮屿自己的动作（翻译剪贴板 / 截图 / 剪贴板 / 消息 / Agent / 设置）
- 右键：重命名、换图标（本地或网络）、上移、下移、移除
- 网址项会自动抓站点图标（缓存到 `data/favicons/`）

### 截图 / 贴图

`F1` 冻结全屏框选。工具条支持矩形、椭圆、箭头、画笔、马赛克、文字；`Enter` 交付（默认复制），`Ctrl+T` 贴到屏幕上，`Ctrl+L` 长截图。贴图可拖动、滚轮缩放、双击跳倍。详见 [docs/snip.md](docs/snip.md)。

### 实时字幕

系统声音 → 语音识别（sherpa-onnx，首次在翻译页点「下载模型」）→ 翻译。收起态上显示源语言与译文。语言在翻译页顶部下拉选。

### 插件

往 `floatisle/plugins/`（随仓库）或 `data/plugins/`（自己写，不进仓库）放一个 `.py`，在设置页「服务 → 插件」里启用并重启浮屿，导航栏就多一个页面：

```python
title = "你好"

def setup(ctx):
    from floatisle.ui.pages.base import Page
    class HelloPage(Page):
        key = "hello"
        glyph = "☀"      # 图标码位，可用 ui.theme.G 里的
        title = "你好"
        height = 120
    return [HelloPage(ctx)]
```

坏插件只影响自己：setup 抛错会被跳过并记进崩溃日志，页面 key 与现有页面重复时只丢那一页。未启用的插件一个字节都不会执行。

### 设置页

导航栏右边齿轮，或右键菜单「设置…」。三组：

- **外观**：主题、自定义渐变、展开方式、收起态、自动轮换、位置固定、全屏隐藏、出现在截图里、鼠标穿透、细边、活岛效果
- **服务**：翻译服务商与密钥、翻译方向与识别模型、天气、邮件账户、飞书、插件
- **高级**：热键、截图、手感（悬停/收起延迟、毛玻璃帧率）、开机自启、重新加载配置、崩溃记录

大多数改动立即生效，只有「自动轮换」需要重启。

### 崩溃记录

每次启动在 `data/crash/` 开一个会话日志。闪退后翻最新的那个就能看到死在哪。

---

## 怎么用

| 动作 | 结果 |
| --- | --- |
| 悬停 | 展开，停在上次看的页面 |
| 移开 | 收起 |
| 双击 | 切换「长关」（不再自动展开） |
| 右键 | 菜单：设置、显示页面、截图、主题、展开方式、可穿透、开机自启、打开数据目录 / 崩溃日志、退出 |
| `Ctrl+Alt+I` | 展开 / 收起 |
| `Ctrl+Alt+J` | 翻译剪贴板 |
| `Ctrl+Alt+V` | 剪贴板历史 |
| `F1` | 截图 |

滚轮在收起态上循环切换时钟 / 小形象 / 正在播放。

### 活岛

外观设置里的「活岛效果」开着时：

| 动作 | 结果 |
| --- | --- |
| 把文字 / 网页图片拖到岛上 | 吸进去并翻译，结果摊在胶囊上（可复制 / 关闭）；图片先本地 OCR |
| 把文件 / 文件夹拖到岛上 | 加进主页启动器 |
| 把剪贴板历史里的内容拖到岛上 | 同上，吸入并翻译 |
| 前台是 IDE / 终端 | 收起态显示运行中的 Agent 数量，形状略变细长 |
| 正在放音乐 | 收起态胶囊染上封面主色 |
| 全屏看视频 / 开会 | 压成 4 px 细边、半透明 |
| 来新消息 | 胶囊鼓起一下再回弹 |
| 连续工作 50 分钟 | 气泡 + 小形象伸懒腰 / 打哈欠，提醒起来走走；离开 5 分钟自动重新计时（设置里可关） |
| 「生命感」开着时 | 通知、新邮件、切歌、Agent 说完、吞噬成功、光标靠近、戳一下（点击小形象）等事件喂给本地内核，小形象偶尔眨眼回应、探头好奇、兴奋或打哈欠（低频克制，默认关）；点击收起态的小形象会开心一下再展开，展开态点大形象也有回应；普通消息到达时小形象先察觉，再把消息气泡从它身边拉出来（Life Leads）；**同一个会话** 20 分钟内连续完成 3 轮以上会算作「持续工作」，小形象的关注会更明显（会话标识以本机密钥 HMAC 匿名后再进情绪系统；可在设置里单独关掉 Agent 事件影响，或用「影响强度」滑杆调轻重，守望气泡不受影响） |

关掉总开关后立刻回到原来的样子。

---

## 配置

`config.json` 在程序目录，首次启动自动生成。设置页能改绝大部分，手改完右键 → 重新加载配置。

常用键：

| 键 | 作用 |
| --- | --- |
| `translate.provider` / `api_key` / `youdao.*` | 翻译服务商与密钥 |
| `hotkeys.*` | 全局热键 |
| `island.theme` / `position` / `living.*` | 主题、位置固定、活岛效果（含 `living.rest.*` 休息提醒、`living.life.enabled` 生命感与 `living.life.agent_influence` Agent 事件影响开关（关掉后守望气泡与收起态计数照常）、`living.life.agent_strength` Agent 事件影响强度 0~1（设置页「影响强度」滑杆，1=默认观感，0 等于安静）、`living.life.reduce_motion` 减少动态（消息直显不播牵引动画），生命感默认关） |
| `mail.imap` | 多邮箱账户 |
| `feishu.*` / `feishu.calendar.*` | 飞书开放平台配置、日历条（需日历只读权限 + 重新授权） |
| `agent.enabled` / `refresh_s` / `watch_*` | Agent 扫描范围（claude / dsh / cursor）、刷新间隔、守望提醒（会话说完 / 读取失败时气泡） |
| `launcher` / `plugins.enabled` | 主页启动器列表、要加载的插件（重启生效） |

完整模板见 [config.example.json](config.example.json)。

### 需要额外配的

| 功能 | 怎么弄 |
| --- | --- |
| 翻译 / 字幕 | 填 DeepSeek Key，或切到有道并填 `app_key` / `app_secret` |
| 实时字幕模型 | 翻译页点「下载模型」（首次约 73–656 MB，断点续传） |
| 点词查词词典 | 运行 `scripts/download_models.py --dict` |
| 天气用 OpenWeather | 填 `weather.api_key`，留空走免费的 Open-Meteo |
| Agent 会话 | 不用配，自动发现 `~/.claude` 与 `~/.dsh` 下的本地记录 |

---

## 隐私

所有数据都在本机：`config.json`（含 API Key）、`data/`（剪贴板、截图、单词本、崩溃日志）。没有遥测，没有账号，不上传任何东西。

外发请求只在你显式使用对应功能时发生：

| 去向 | 什么时候 |
| --- | --- |
| `api.deepseek.com` | 用 DeepSeek 翻译时 |
| `openapi.youdao.com` | 用有道翻译时 |
| 腾讯财经接口 | 打开股票页 / 有自选股时 |
| OpenStreetMap / Photon | 加城市时查候选地点 |
| Open-Meteo / OpenWeather | 天气刷新 |
| 网易云 / LRCLIB | 查歌词 |
| Hugging Face / hf-mirror | 首次下载语音模型 |

会读本机的东西：Windows 通知库、剪贴板、网易云日志、Thunderbird 的 IMAP 配置、Agent 会话目录。消息正文可用「隐私模式」关掉。

---

## 开发

```
floatisle/
  app.py            入口、页面装配、热键
  core/             配置、后台线程、崩溃记录
  services/         天气、股票、媒体、剪贴板、翻译、邮件、Agent…
  live/             实时字幕流水线
  learn/            词典、分词、单词本
  ui/               主窗口、控件、配色、页面
  snip/             截图与贴图（懒加载）
tests/              单元测试
```

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
```

版本号、发版流程、代码地图、质量门 → [docs/PROJECT.md](docs/PROJECT.md)。  
打包 → [docs/packaging.md](docs/packaging.md)。截图 → [docs/snip.md](docs/snip.md)。  
改动记录 → [CHANGELOG.md](CHANGELOG.md)。

---

实时字幕与单词本流水线移植自 [YishengTranslator-White](https://github.com/kayson-39/YishengTranslator-White)（MIT）。

MIT License © 2026 FloatIsle contributors
