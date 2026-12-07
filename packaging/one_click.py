# -*- coding: utf-8 -*-
"""双击打包入口：自动找解释器 / uv / Inno Setup，然后一步出安装包。

``打包.bat`` 调这个文件。它只做编排，真正的构建仍然是
``packaging/build_installer.py``（唯一事实来源，别在这里重写它的步骤）：

1. 找到 Python 3.12 x64（优先 ``.venv``，与 build_installer 的硬校验一致）；
2. 保证 ``.venv\\Scripts\\uv.exe`` 存在（缺了就 pip 装，PyPI 不通退清华镜像）；
3. 找到 Inno Setup 6 的 ``ISCC.exe``（环境变量 → PATH → 注册表 → 常见安装位置）；
4. 把 python-3.12.10-embed-amd64.zip 缓存到 ``build\\cache\\`` 并按 SHA256 校验；
5. 跑 build_installer，产物落 ``dist\\``，失败时按日志尾部的关键词给出定位建议。

``--check`` 只做环境自检不构建，用来确认这台机器能不能打包。
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "packaging"
BUILD = ROOT / "build"
CACHE = BUILD / "cache"
LOCK = BUILD / ".building"
LOG = BUILD / "last-build.log"
DIST = ROOT / "dist"
MIN_FREE_BYTES = 2 * 1024 ** 3
PROBE = "import struct,sys;print(sys.version.split()[0],struct.calcsize('P')*8)"


def _say(text: str = "") -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def _rule(width: int = 64) -> None:
    _say("=" * width)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _embed_info() -> tuple[str, str]:
    sys.path.insert(0, str(PACKAGE))
    import build_installer  # noqa: PLC0415 - 只在需要时导入，避免污染 --help

    return build_installer.EMBED_URL, build_installer.EMBED_SHA256


def source_version() -> str:
    text = (ROOT / "floatisle" / "__init__.py").read_text(encoding="utf-8")
    found = re.search(r'(?m)^__version__ = "([^"]+)"', text)
    if not found:
        raise SystemExit("floatisle/__init__.py 里找不到 __version__ 定义")
    return found.group(1)


def normalize_version(raw: str) -> str:
    text = raw.strip().lstrip("vV")
    if re.fullmatch(r"\d+\.\d+", text):
        text += ".0"
    if not re.fullmatch(r"\d+\.\d+\.\d+", text):
        raise SystemExit(f"版本号要三段式（如 1.6.0），收到的是 {raw!r}")
    return text


def _probe(argv: list[str]) -> str | None:
    try:
        done = subprocess.run([*argv, "-c", PROBE], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    bits = done.stdout.split()
    if len(bits) != 2 or not bits[0].startswith("3.12") or bits[1] != "64":
        return None
    return f"{bits[0]} x64"


def pick_python() -> tuple[list[str], str]:
    candidates = [
        [str(ROOT / ".venv" / "Scripts" / "python.exe")],
        [sys.executable],
        ["py", "-3.12"],
        [str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Python/Python312/python.exe")],
    ]
    for argv in candidates:
        if Path(argv[0]).suffix.lower() == ".exe" and not Path(argv[0]).is_file():
            continue
        detail = _probe(argv)
        if detail:
            return argv, detail
    raise SystemExit(
        "找不到 Python 3.12 x64（打包脚本有硬校验，3.13 不行）。\n"
        "  先双击 setup.bat 建 .venv，或从 python.org 装 Python 3.12 x64 后重试。"
    )


def find_uv() -> Path | None:
    exe = ROOT / ".venv" / "Scripts" / "uv.exe"
    if exe.is_file():
        return exe
    found = shutil.which("uv")
    return Path(found) if found else None


def ensure_uv(python: list[str]) -> Path:
    found = find_uv()
    if found:
        return found
    _say("  未见 uv，装进 .venv（build_installer 直接用 PATH 里的 uv）…")
    for extra in ([], ["-i", "https://pypi.tuna.tsinghua.edu.cn/simple"]):
        done = subprocess.run([*python, "-m", "pip", "install", "--upgrade", "uv", *extra])
        if done.returncode == 0:
            break
    found = find_uv()
    if not found:
        raise SystemExit("uv 装不上。检查网络 / 代理，或手工执行：\n"
                         "  .venv\\Scripts\\python.exe -m pip install uv")
    return found


def _registry_iscc() -> tuple[Path, str] | None:
    import winreg  # noqa: PLC0415 - 只有 Windows 打包机才走到这里

    roots = [
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE,
         r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, path in roots:
        try:
            parent = winreg.OpenKey(hive, path)
        except OSError:
            continue
        with parent:
            index = 0
            while True:
                try:
                    name = winreg.EnumKey(parent, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(parent, name) as sub:
                        display = str(_reg_value(sub, "DisplayName") or "")
                        if "inno setup" not in display.lower():
                            continue
                        where = str(_reg_value(sub, "InstallLocation") or "")
                        version = str(_reg_value(sub, "DisplayVersion") or "")
                except OSError:
                    continue
                if where:
                    exe = Path(where) / "ISCC.exe"
                    if exe.is_file():
                        return exe, version
    return None


def _reg_value(key, name: str):
    import winreg  # noqa: PLC0415

    try:
        return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def find_iscc() -> tuple[Path | None, str]:
    for env in ("FLOATISLE_ISCC", "ISCC"):
        raw = os.environ.get(env, "").strip()
        if raw and Path(raw).is_file():
            return Path(raw), f"环境变量 {env}"
    found = shutil.which("iscc") or shutil.which("ISCC")
    if found:
        return Path(found), "PATH"
    hit = _registry_iscc()
    if hit:
        exe, version = hit
        return exe, f"注册表 Inno Setup {version}".strip()
    local = os.environ.get("LOCALAPPDATA", "")
    files = os.environ.get("ProgramFiles", r"C:\Program Files")
    files86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    common = [
        Path(local) / "Programs/Inno Setup 6/ISCC.exe",
        Path(files) / "Inno Setup 6/ISCC.exe",
        Path(files86) / "Inno Setup 6/ISCC.exe",
    ]
    for exe in common:
        if exe.is_file():
            return exe, "常见安装位置"
    return None, ""


def cached_embed_zip() -> tuple[Path, str, str]:
    url, sha = _embed_info()
    name = Path(urllib.parse.urlsplit(url).path).name
    return CACHE / name, url, sha


def ensure_embed_zip() -> tuple[Path, bool]:
    target, url, sha = cached_embed_zip()
    if target.is_file() and _sha256(target) == sha:
        return target, True
    CACHE.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    part = target.with_suffix(target.suffix + ".part")
    _say(f"  下载 {url}")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, part.open("wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = response.read(1 << 18)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if total:
                    sys.stdout.write(f"\r    {done * 100 // total:3d}%  "
                                     f"{done / 1048576:6.1f} / {total / 1048576:.1f} MB")
                    sys.stdout.flush()
    except (OSError, urllib.error.URLError) as exc:
        part.unlink(missing_ok=True)
        raise SystemExit(f"下载 Python embed 包失败：{exc}\n"
                         "  代理不通时先关系统代理，或手工下载后传 --embed-zip <zip 路径>") from exc
    if total:
        _say()
    if _sha256(part) != sha:
        part.unlink(missing_ok=True)
        raise SystemExit("Python embed 包 SHA256 不符（下载被劫持/截断）。已删除，重跑即可。")
    os.replace(part, target)
    return target, False


def _free_bytes(path: Path) -> int:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return MIN_FREE_BYTES


def _acquire_lock(force: bool) -> bool:
    BUILD.mkdir(parents=True, exist_ok=True)
    if LOCK.exists():
        try:
            age = time.time() - LOCK.stat().st_mtime
        except OSError:
            age = 0
        if age < 1800 and not force:
            _say(f"  上一次打包仍在进行（build\\.building，{int(age)} 秒前）。")
            _say("  等它跑完；若确认没有在跑，删掉 build\\.building 或加 --force。")
            return False
    LOCK.write_text(str(os.getpid()), encoding="ascii")
    atexit.register(_release_lock)
    return True


def _release_lock() -> None:
    LOCK.unlink(missing_ok=True)


def run_logged(cmd: list[str], env: dict[str, str]) -> tuple[int, str]:
    """跑构建子进程：全量进日志，终端上折叠 Inno 每个文件的 Compressing 行。"""
    LOG.parent.mkdir(parents=True, exist_ok=True)
    tail = ""
    pending = ""
    packed = 0

    def show(text: str) -> None:
        nonlocal packed
        for line in text.splitlines(keepends=True):
            if line.lstrip().startswith("Compressing:"):
                packed += 1
                if packed % 500 == 0:
                    sys.stdout.write(f"\r  已压缩 {packed} 个文件…")
                    sys.stdout.flush()
                continue
            sys.stdout.write(line)
            sys.stdout.flush()

    with LOG.open("w", encoding="utf-8", errors="replace") as log:
        log.write("$ " + " ".join(cmd) + "\n\n")
        log.flush()
        proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        try:
            while True:
                chunk = os.read(fd, 1 << 16)
                if not chunk:
                    break
                text = chunk.decode("utf-8", "replace")
                log.write(text)
                tail = (tail + text)[-6000:]
                pending += text
                if "\n" in pending:
                    head, _, pending = pending.rpartition("\n")
                    show(head + "\n")
        except KeyboardInterrupt:
            proc.terminate()
            raise
        finally:
            proc.stdout.close()
        if pending:
            show(pending)
        if packed:
            _say(f"\r  已压缩 {packed} 个文件。")
        return proc.wait(), tail


def diagnose(tail: str) -> None:
    checks = [
        ("Local build path in", "payload 里混进了构建机绝对路径：查 config.json / data/ / 缓存的绝对路径。"),
        ("Unexpected CPython archive hash", "embed 包不对：删掉 build\\cache 里的 zip 后重跑。"),
        ("__version__ 定义", "floatisle/__init__.py 的版本行被改坏了。"),
        ("iscc", "ISCC 报错：确认装的是 Inno Setup 6（6.0+），路径别指向 5.x。"),
        ("uv: command not found", "uv 不在 PATH：删 .venv\\Scripts\\uv.exe 后重跑，让脚本重装。"),
        ("Failed to download", "网络不通：检查代理，或先跑一次成功的构建把依赖灌进 uv 缓存。"),
        ("error: unrecognized command", "uv 版本太旧：.venv\\Scripts\\python.exe -m pip install -U uv。"),
    ]
    lowered = tail.lower()
    hints = [hint for needle, hint in checks if needle.lower() in lowered]
    if hints:
        _say()
        _say("可能的原因：")
        for hint in dict.fromkeys(hints):
            _say(f"  - {hint}")
    _say(f"  完整日志：{LOG.relative_to(ROOT)}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="双击打包浮屿安装包")
    parser.add_argument("--version", help="三段式版本号，默认取 floatisle/__init__.py")
    parser.add_argument("--iscc", type=Path, help="ISCC.exe 路径，默认自动查找")
    parser.add_argument("--output", type=Path, default=DIST, help="产物目录，默认 dist")
    parser.add_argument("--embed-zip", type=Path, help="已下好的 python embed 包")
    parser.add_argument("--check", action="store_true", help="只做环境自检，不构建")
    parser.add_argument("--no-open", action="store_true", help="结束后不打开资源管理器")
    parser.add_argument("--force", action="store_true", help="忽略 build\\.building 残留")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    args = parse_args(argv)
    version = normalize_version(args.version) if args.version else normalize_version(
        source_version())
    output = args.output if args.output.is_absolute() else (ROOT / args.output)

    _rule()
    _say("  浮屿 FloatIsle 打包")
    _rule()
    _say(f"  仓库    {ROOT}")
    python, py_detail = pick_python()
    _say(f"  解释器  {python[-1] if len(python) > 1 else python[0]}  ({py_detail})")

    uv = find_uv()
    _say(f"  uv      {uv if uv else '缺失（构建前自动安装）'}")
    iscc, iscc_origin = (args.iscc, "参数 --iscc") if args.iscc else find_iscc()
    if iscc and not iscc.is_file():
        raise SystemExit(f"--iscc 指向的文件不存在：{iscc}")
    _say(f"  ISCC    {iscc if iscc else '缺失'}"
         + (f"  ({iscc_origin})" if iscc and iscc_origin else ""))
    embed, url, _sha = cached_embed_zip()
    _say(f"  运行时  {embed.name}  缓存{'命中' if embed.is_file() else '未命中'}")
    _say(f"  版本    {version}  →  {output / f'floatisle-{version}-windows-x64-setup.exe'}")

    ready = bool(uv and iscc)
    if args.check:
        _say()
        _say(f"  自检结论：{'可以打包' if ready else '还缺东西，见上'}")
        if not iscc:
            _say("  装 Inno Setup 6：winget install --id JRSoftware.InnoSetup --exact")
        return 0 if ready else 1

    if not iscc:
        raise SystemExit("找不到 ISCC.exe。装 Inno Setup 6：\n"
                         "  winget install --id JRSoftware.InnoSetup --exact\n"
                         "  或用 --iscc <ISCC.exe> 指定")
    if _free_bytes(output) < MIN_FREE_BYTES:
        raise SystemExit(f"磁盘剩余空间不足 2 GB（{output}），清一下再打包。")
    output.mkdir(parents=True, exist_ok=True)
    if not _acquire_lock(args.force):
        return 1

    started = time.time()
    _say()
    _say("[1/2] 准备 Python embed 运行时包（首次约 10 MB，之后走 build\\cache）")
    embed, hit = ensure_embed_zip()
    _say(f"  {'缓存命中' if hit else '已下载并校验'}: {embed}")

    _say()
    _say("[2/2] 构建安装包（装依赖 → 复制代码 → Inno Setup 压缩）")
    uv = ensure_uv(python)
    env = dict(os.environ)
    env["PATH"] = str(ROOT / ".venv" / "Scripts") + os.pathsep + env.get("PATH", "")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    cmd = [*python, str(PACKAGE / "build_installer.py"), "--version", version,
           "--iscc", str(iscc), "--output", str(output), "--embed-zip", str(embed)]
    code, tail = run_logged(cmd, env)
    if code != 0:
        _say()
        _say(f"[x] 构建失败，退出码 {code}")
        diagnose(tail)
        return code

    target = output / f"floatisle-{version}-windows-x64-setup.exe"
    elapsed = time.time() - started
    _rule()
    if target.is_file():
        _say(f"  完成，用时 {elapsed:.0f} 秒")
        _say(f"  产物  {target}")
        _say(f"         {target.stat().st_size / 1048576:.1f} MB")
    else:
        _say(f"  构建返回 0，但没找到 {target.name}（检查 OutputDir 与 Inno Setup 日志）")
        return 2
    _rule()
    if not args.no_open:
        subprocess.Popen(["explorer", f"/select,{target}"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
