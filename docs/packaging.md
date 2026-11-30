# 打包

面向 Windows 10 / 11 x64。产出单个 `floatisle-<版本>-windows-x64-setup.exe`（约 146 MB），
自带 Python 3.12 运行时，用户不需要装 Python。

## 一次性准备

```powershell
# 1. Inno Setup 6（生成安装包）
winget install --id JRSoftware.InnoSetup --exact

# 2. uv（拉依赖，比 pip 快十倍且能锁版本）
& .\.venv\Scripts\python.exe -m pip install uv
```

`ISCC.exe` 装在 `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`（不是 `Program Files`）。

## 打包

```powershell
cd D:\wisland-src
$env:PATH = "D:\wisland-src\.venv\Scripts;" + $env:PATH

& "C:\Users\nian\AppData\Local\Programs\Python\Python312\python.exe" `
  packaging\build_installer.py `
  --version 1.0.0 `
  --iscc "C:\Users\nian\AppData\Local\Programs\Inno Setup 6\ISCC.exe" `
  --output D:\wisland-src\dist
```

产物：`dist\floatisle-1.0.0-windows-x64-setup.exe`（约 22 秒）。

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
Start-Process .\dist\floatisle-1.0.0-windows-x64-setup.exe `
  -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/NOICONS","/DIR=D:\_fi_test" -Wait

# 版本戳 + 依赖自检
& D:\_fi_test\runtime\python.exe -c "import sys;sys.path.insert(0,r'D:\_fi_test');import floatisle;print(floatisle.__version__)"
& D:\_fi_test\runtime\python.exe -c "import sys;sys.path.insert(0,r'D:\_fi_test');import floatisle.app,floatisle.snip.service,floatisle.ui.pages.settings;print('imports OK')"

# 真跑一次，看窗口标题和会话日志
Start-Process D:\_fi_test\runtime\pythonw.exe -ArgumentList "-B","`"D:\_fi_test\run.pyw`"" -WorkingDirectory D:\_fi_test
Get-Process pythonw | Select-Object Id,MainWindowTitle          # 期望 "浮屿 FloatIsle"
Get-Content D:\_fi_test\data\crash\*.log | Select-Object -First 6  # 期望 "版本 1.0.0"

# 收尾
Get-Process pythonw | Where-Object { $_.Path -like "*_fi_test*" } | Stop-Process -Force
Start-Process D:\_fi_test\unins000.exe -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART" -Wait
Remove-Item D:\_fi_test -Recurse -Force
```

## 发布到 GitHub Releases

推 tag 就够了——`.github/workflows/build.yml` 会自动跑测试、打包、建 Release 并挂上产物：

```powershell
cd D:\wisland-src
git tag v1.0.0
git -c http.proxy=http://127.0.0.1:7897 push origin main --tags
```

Release 说明由 `gh release create --generate-notes` 从提交记录生成；要写正式的发版说明，
就先把说明写进 `CHANGELOG.md` 对应那一节，再在网页上编辑 Release 正文。

手动发（CI 不可用时）：

```powershell
gh release create v1.0.0 .\dist\floatisle-1.0.0-windows-x64-setup.exe `
  --title "浮屿 FloatIsle 1.0.0" --generate-notes
```

README 里的下载链接已经指向 `releases/latest`，发完即生效。版本号规则与发版清单见
[PROJECT.md](PROJECT.md#4-发版流程)。

## 已知限制

- **未数字签名**：首次运行会弹 SmartScreen「Windows 已保护你的电脑」，点「更多信息 → 仍要运行」。
  去掉它需要代码签名证书（OV 约 ¥2000/年，EV 更贵但立即通过）。自签证书对普通用户没意义。
- 安装包 146 MB，其中 PySide6 占大头；`lzma2/fast` 是为了把编译时间压在 20 秒级，
  换成 `lzma2/max` 能再小十几 MB，但要多花几分钟。
- `requirements.txt` 里不锁版本，可重现性靠 `packaging/windows-x64-constraints.txt`。
  升级依赖时先 `uv pip compile` 重生成这个文件，再打包验证。
