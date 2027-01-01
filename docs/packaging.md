# 打包与分发指南

本文档说明如何为 **浮屿 FloatIsle** 构建适用于 Windows 10 / 11（64 位）的独立安装程序。构建产物为单个 `floatisle-<版本>-windows-x64-setup.exe`（约 142 MB），内置精简版 Python 3.12 运行时，终端用户无需预装 Python 即可直接安装运行。

---

## 快速构建（推荐）

直接双击仓库根目录的 **`打包.bat`** 即可完成全自动构建。编排脚本 `packaging/one_click.py` 会自动探测本地环境并透传参数至 `packaging/build_installer.py`：

| 依赖项 | 自动探测策略 |
| :--- | :--- |
| **Python 解释器** | 优先使用 `.venv\Scripts\python.exe`，其次探测 `py -3.12`（严格校验 3.12 x64） |
| **uv 包管理器** | 优先使用 `.venv\Scripts\uv.exe`，缺失时自动执行 `pip install uv`（PyPI 受限时自动切换清华镜像源） |
| **Inno Setup (`ISCC.exe`)** | 依次检索环境变量 `FLOATISLE_ISCC` / `ISCC` → `PATH` → 注册表 → `%LOCALAPPDATA%` 常见路径 |
| **Embed 运行时包** | 首次下载后缓存在 `build\cache\`，并依据 `build_installer.py` 中的 `EMBED_SHA256` 进行完整性校验 |
| **构建版本号** | 默认读取 `floatisle/__init__.py` 中的 `__version__` |

### 常用命令参数

```powershell
# 按源码版本号构建，完成后自动在资源管理器中选中安装包
打包.bat

# 指定版本号构建（两段式如 1.6 将自动补全为 1.6.0）
打包.bat --version 1.7.0

# 仅执行构建环境自检，不触发实际打包
打包.bat --check

# 自定义 ISCC 路径与输出目录
打包.bat --iscc D:\tools\ISCC.exe --output E:\out

# 离线构建：指定本地已下载的 Python Embed 运行时压缩包
打包.bat --embed-zip D:\python-3.12.10-embed-amd64.zip

# 忽略残留的 build\.building 锁文件强制构建
打包.bat --force
```

> [!TIP]
> 附加 `--no-open` 可关闭构建完成后自动打开资源管理器的行为。完整构建日志输出至 `build\last-build.log`；控制台会自动折叠 Inno Setup 的单文件压缩明细以保持输出整洁。
>
> **耗时参考**：首次构建需下载 Embed 运行时并拉取依赖，实测约 16 分钟（受网络带宽影响）；命中本地缓存后重新打包约需 1 分钟（其中 Inno Setup 压缩约 30 秒）。

---

## 前置依赖准备

使用 `打包.bat` 时，已就绪的依赖会自动跳过；若需手动准备环境（或配置 CI 构建机），可执行以下命令：

```powershell
# 1. 安装 Inno Setup 6（用于生成 Windows 安装程序）
winget install --id JRSoftware.InnoSetup --exact

# 2. 安装 uv（用于高速拉取并严格锁定依赖版本）
& .\.venv\Scripts\python.exe -m pip install uv
```

`ISCC.exe` 通常位于 `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`（非 `Program Files`）；安装至自定义路径时，构建脚本会自动通过 Windows 注册表中的 `InstallLocation` 定位。

---

## 命令行构建（CI 与自动化）

```powershell
cd D:\wisland-src
$env:PATH = "D:\wisland-src\.venv\Scripts;" + $env:PATH

& "C:\Users\nian\AppData\Local\Programs\Python\Python312\python.exe" `
  packaging\build_installer.py `
  --version 1.7.0 `
  --iscc "C:\Users\nian\AppData\Local\Programs\Inno Setup 6\ISCC.exe" `
  --output D:\wisland-src\dist
```

> [!WARNING]
> 构建环境必须为 **Windows x64 + Python 3.12 x64**。脚本对此执行硬性校验（需向与 `python312.zip` 同级的 Embed 目录注入匹配的 `win_amd64.pyd` 扩展），使用 Python 3.13 将在第一步被直接拒绝。

---

## 构建流水线说明

`packaging/build_installer.py` 按以下八个阶段组装最终安装包：

1. **获取并校验运行时**：下载官方 `python-3.12.10-embed-amd64.zip`，并执行 `EMBED_SHA256` 校验（升级 Embed 版本时需同步更新校验和）。
2. **安装锁定依赖**：执行 `uv pip install --target runtime\Lib\site-packages -r requirements.txt -c packaging\windows-x64-constraints.txt`，由约束文件严格锁定所有依赖版本以保证构建可复现。
3. **清理冗余与绝对路径**：移除 `site-packages\bin`（uv 生成的控制台入口含构建机绝对路径）及全部 `__pycache__` 目录。
4. **补齐原生运行库**：将 `shiboken6\*140*.dll` 复制至 `runtime` 根目录（Embed 解释器仅在自身目录检索核心 DLL）。
5. **配置模块搜索路径**：重写 `python312._pth` 为 `python312.zip` / `.` / `Lib/site-packages` / `..`。
6. **复制应用源码并注入版本**：复制 `run.pyw`、`LICENSE`、`README.md`、`config.example.json`、`scripts/download_models.py` 及 `floatisle\**\*.py`，并将副本中 `floatisle/__init__.py` 的 `__version__` 替换为 `--version` 指定值。
7. **路径泄漏审计（`check_payload()`）**：全量扫描打包内容，若检出构建机路径（如 `D:\wisland-src` 或用户主目录绝对路径）立即中止构建。
8. **生成清理规则并编译**：根据实际 Python 文件结构生成 `CleanupRules`（`__pycache__` 卸载清理清单），移交 Inno Setup 编译出包。

---

## 安装程序行为规范

`packaging/windows.iss` 定义了以下安装与卸载行为：

- **零管理员权限安装**：`PrivilegesRequired=lowest`，默认安装至 `%LOCALAPPDATA%\Programs\FloatIsle`。
- **无控制台启动**：开始菜单快捷方式直接调用 `runtime\pythonw.exe -B run.pyw`（Embed 版 `pythonw.exe` 为纯 GUI 子系统，启动无黑框闪烁）。
- **克制卸载策略**：卸载时仅在命令字符串比对一致的前提下删除 `HKCU\...\Run\floatisle` 自启项，并完整保留用户的 `config.json`、`data/` 与 `models/` 目录。
- **原地平滑升级**：固定 `AppId` 为 `{AC875173-B628-420D-9BD5-CE4CA81AF3F9}`，新版本安装程序可直接覆盖升级旧版本。

---

## 发版验收流程

每次正式发布前，建议执行以下静默安装与真机冒烟验证脚本：

```powershell
# 1. 静默安装至临时测试目录
Start-Process .\dist\floatisle-1.7.0-windows-x64-setup.exe `
  -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/NOICONS","/DIR=D:\_fi_test" -Wait

# 2. 校验版本戳与核心模块导入
& D:\_fi_test\runtime\python.exe -c "import sys;sys.path.insert(0,r'D:\_fi_test');import floatisle;print(floatisle.__version__)"
& D:\_fi_test\runtime\python.exe -c "import sys;sys.path.insert(0,r'D:\_fi_test');import floatisle.app,floatisle.snip.service,floatisle.ui.pages.settings;print('imports OK')"

# 3. 实机拉起并核验窗口标题与会话日志版本抬头
Start-Process D:\_fi_test\runtime\pythonw.exe -ArgumentList "-B","`"D:\_fi_test\run.pyw`"" -WorkingDirectory D:\_fi_test
Get-Process pythonw | Select-Object Id,MainWindowTitle             # 预期输出: "浮屿 FloatIsle"
Get-Content D:\_fi_test\data\crash\*.log | Select-Object -First 6  # 预期包含: "版本 1.7.0"

# 4. 终止实例、静默卸载并清理临时目录
Get-Process pythonw | Where-Object { $_.Path -like "*_fi_test*" } | Stop-Process -Force
Start-Process D:\_fi_test\unins000.exe -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART" -Wait
Remove-Item D:\_fi_test -Recurse -Force
```

---

## 构建产物管理

> [!NOTE]
> 本仓库不公开发布预编译安装包，`.gitignore` 已显式排除 `dist/` 与 `build/` 目录。

构建产物仅存留于以下两处：

- **本地构建目录**：仓库下的 `dist/` 目录，可按需直接分发单个 `.exe` 或随时清理。
- **CI Workflow Artifacts**：推送 `v*` 标签或手动触发 `.github/workflows/build.yml` 时产出，默认保留 90 天，可在 GitHub Actions 运行详情页的 Artifacts 区域下载。

---

## 已知限制与说明

- **未进行代码签名**：安装程序未附加商业代码签名证书（OV 证书约 ¥2000/年，自签证书对普通用户无效），首次运行时 Windows SmartScreen 将弹出拦截提示，点击「更多信息 → 仍要运行」即可。
- **包体积与按需下载**：约 142 MB 的体积主要由 PySide6 占据；安装包**不内置任何语音识别模型**（用户在翻译页按需下载，Whisper Tiny 起步约 104 MB）。Inno Setup 采用 `lzma2/fast` 将压缩耗时控制在 20–30 秒级，改用 `lzma2/max` 可再缩减十余 MB 但会显著增加构建时间。
- **依赖版本锁定**：`requirements.txt` 仅声明下限，实际打包版本由 `packaging/windows-x64-constraints.txt` 钉死。升级依赖时须先通过 `uv pip compile` 重新生成约束文件，再执行打包验证。
