@echo off
rem One-click packager for floatisle. Double-click this file.
rem ASCII-only on purpose: cmd.exe parses .bat files with the system code page.
rem The real work lives in packaging\one_click.py; every extra argument is passed
rem straight to it (for example: 打包.bat --version 1.6.0 --check).
setlocal EnableExtensions
cd /d "%~dp0"
chcp 65001 >nul
title floatisle packaging
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
set "PATH=%CD%\.venv\Scripts;%PATH%"

set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY (
    py -3.12 -c "import struct,sys;sys.exit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=py -3.12"
)
if not defined PY (
    echo [x] Python 3.12 x64 not found.
    echo     Run setup.bat first, or install Python 3.12 x64 from python.org.
    echo.
    pause
    exit /b 1
)

%PY% "packaging\one_click.py" %*
set "CODE=%ERRORLEVEL%"
echo.
if not "%CODE%"=="0" (
    echo [x] Packaging failed with exit code %CODE%.
) else (
    echo Done. The installer is in the dist folder.
)
echo.
echo Press any key to close this window.
pause >nul
exit /b %CODE%
