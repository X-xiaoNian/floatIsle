# 打包

面向 Windows 10 / 11 x64。产出单个 `floatisle-<版本>-windows-x64-setup.exe`（约 142 MB），
自带 Python 3.12 运行时，用户不需要装 Python。

## 双击打包（推荐）

仓库根目录的 **`打包.bat`** 双击即可，参数全部自动探测：

- 解释器：优先 `.venv\Scripts\python.exe`，否则 `py -3.12`，都要求 3.12 x64；
- `uv`：优先 `.venv\Scripts\uv.exe`，缺失时自动 `pip install uv`（PyPI 不通退清华镜像）；
- `ISCC.exe`：`FLOATISLE_ISCC` / `ISCC` 环境变量 → PATH → 注册表 → `%LOCALAPPDATA%` 等常见位置；
- Python embed 包：下载一次后缓存在 `build\cache\`，按 `build_installer.py` 里的 SHA256 校验；
- 版本号：默认取 `floatisle/__init__.py` 的 `__version__`。

编排逻辑在 `packaging/one_click.py`（只负责找环境 + 调 `build_installer.py`，构建步骤不在这里重复）。
参数原样透传：

```powershell
打包.bat                        # 按源码版本号打包，完成后在资源管理器里选中产物
打包.bat --version 1.6.0        # 指定版本（两段式 1.6 会补成 1.6.0）
打包.bat --check                # 只做环境自检，不构建
打包.bat --iscc D:\tools\ISCC.exe --output E:\out
打包.bat --embed-zip D:\python-3.12.10-embed-amd64.zip   # 离线：用现成的运行时包
打包.bat --force                # 忽略残留的 build\.building
```

`--no-open` 关掉结束后自动打开资源管理器。全量日志在 `build\last-build.log`；
终端上 Inno 每个文件的 `Compressing:` 行会被折叠成一行计数，不然要刷两千多行。

耗时参考：**首次**要下 embed 包 + 让 uv 装一遍依赖，本机实测约 16 分钟（网络是瓶颈）；
之后缓存命中、依赖已在 uv cache 里，重跑约 1 分钟（Inno 压缩 30 秒是固定成本）。

## 一次性准备（双击方式会自动跳过已就绪的步骤）

```powershell
# 1. Inno Setup 6（生成安装包）
winget install --id JRSoftware.InnoSetup --exact

# 2. uv（拉依赖，比 pip 快十倍且能锁版本）
& .\.venv\Scripts\python.exe -m pip install uv
```

`ISCC.exe` 通常装在 `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`（不是 `Program Files`）；
装在别处也没关系，`打包.bat` 会从注册表里读 `InstallLocation`。

## 命令行打包（CI / 脚本用）

```powershell
cd D:\wisland-src
$env:PATH = "D:\wisland-src\.venv\Scripts;" + $env:PATH

& "C:\Users\nian\AppData\Local\Programs\Python\Python312\python.exe" `
  packaging\build_installer.py `
  --version 1.1.0 `
  --iscc "C:\Users\nian\AppData\Local\Programs\Inno Setup 6\ISCC.exe" `
  --output D:\wisland-src\dist
```

要求构建机是 **Windows x64 + Python 3.12 x64**（脚本里有硬校验，因为要往
`python312.zip` 同级的 embed 目录里塞 `win_amd64.pyd`）。

## 它做了哪几步

`packaging/build_installer.py`：

1. 下载官方 `python-3.12.10-embed-amd64.zip` 并**校验 SHA256**（`EMBED_SHA256`，换版本要同步改）。
2. `uv pip install --target runtime\Lib\site-packages -r requirements.txt -c packaging\windows-x64-constraints.txt`
   —— 依赖版本全部由 `windows-x64-constraints.txt` 钉死，保证可重现。
3. 清掉 `site-packages\bin`（uv 的 console 入口里带构建机的绝对路径）和所有 `__pycache__`。
4. 把 `shiboken6\*140*.dll` 复制到 runtime 根目录（embed 解释器只在自身目录找 DLL）。
5. 重写 `python312._pth` 为 `python312.zip / . / Lib/site-packages / ..`。
6. 复制 `run.pyw`、`LICENSE`、`README.md`、`config.example.json`、`scripts/download_models.py`、
   `floatisle\**\*.py`，并把 `floatisle/__init__.py` 里的 `__version__` 改成 `--version` 的值。
7. `check_payload()`：全量扫描 payload，**发现任何 `D:\wisland-src` 或用户主目录的绝对路径就报错**，
   防止把构建机的路径带进安装包。
8. 生成 `CleanupRules`（按实际 Python 文件推导出 `__pycache__` 目录清单），交给 Inno Setup。

## 安装包行为

`packaging/windows.iss`：

- `PrivilegesRequired=lowest` → 装到 `%LOCALAPPDATA%\Programs\FloatIsle`，不需要管理员。
- 开始菜单快捷方式直接跑 `runtime\pythonw.exe -B run.pyw`（embed 的 pythonw 是 GUI 子系统，不弹控制台）。
- 卸载时**只删自己写的** `HKCU\...\Run\floatisle`（比对命令字符串，别的不动），
  `config.json` / `data` / `models` 保留。
- `AppId` 固定为 `{AC875173-B628-420D-9BD5-CE4CA81AF3F9}`，升级安装能原位覆盖。

## 验证（每次发版都跑）

```powershell
# 静默装到临时目录
Start-Process .\dist\floatisle-1.1.0-windows-x64-setup.exe `
  -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/NOICONS","/DIR=D:\_fi_test" -Wait

# 版本戳 + 依赖自检
& D:\_fi_test\runtime\python.exe -c "import sys;sys.path.insert(0,r'D:\_fi_test');import floatisle;print(floatisle.__version__)"
& D:\_fi_test\runtime\python.exe -c "import sys;sys.path.insert(0,r'D:\_fi_test');import floatisle.app,floatisle.snip.service,floatisle.ui.pages.settings;print('imports OK')"

# 真跑一次，看窗口标题和会话日志
Start-Process D:\_fi_test\runtime\pythonw.exe -ArgumentList "-B","`"D:\_fi_test\run.pyw`"" -WorkingDirectory D:\_fi_test
Get-Process pythonw | Select-Object Id,MainWindowTitle          # 期望 "浮屿 FloatIsle"
Get-Content D:\_fi_test\data\crash\*.log | Select-Object -First 6  # 期望 "版本 1.1.0"

# 收尾
Get-Process pythonw | Where-Object { $_.Path -like "*_fi_test*" } | Stop-Process -Force
Start-Process D:\_fi_test\unins000.exe -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART" -Wait
Remove-Item D:\_fi_test -Recurse -Force
```

## 产物去哪

**这个仓库不分发构建产物**——仓库是私有的，`dist/` 也不进版本库。安装包只在两个地方短暂存在：

- 自己的 `dist/` 目录，用完想留就留、想删就删；
- CI 的 workflow artifact（推 `v*` 标签时由 `.github/workflows/build.yml` 产出，默认保留 90 天，
  在 Actions 运行页面的 Artifacts 区下载）。`.gitignore` 已挡掉 `dist/` 与 `build/`，不会误传。

如果哪天要把包给某个人，直接把这一个 exe 发过去即可；不需要、也不要把它提交进仓库。
真要走 Release，务必先确认仓库可见性——当前是私有仓库，Release 也只有自己能看见。

## 已知限制

- **未数字签名**：首次运行会弹 SmartScreen「Windows 已保护你的电脑」，点「更多信息 → 仍要运行」。
  去掉它需要代码签名证书（OV 约 ¥2000/年，EV 更贵但立即通过）。自签证书对普通用户没意义。
- 安装包约 142 MB，其中 PySide6 占大头；**不内置任何语音识别模型**，用户在翻译页按需下载（Whisper Tiny 104 MB 起）。
  `lzma2/fast` 是为了把编译时间压在 20 秒级，换成 `lzma2/max` 能再小十几 MB，但要多花几分钟。
- `requirements.txt` 里不锁版本，可重现性靠 `packaging/windows-x64-constraints.txt`。
  升级依赖时先 `uv pip compile` 重生成这个文件，再打包验证。
- `打包.bat` 只接受 **Python 3.12 x64**：`build_installer.py` 的硬校验如此，3.13 会在第一步就被拒。
