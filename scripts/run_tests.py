# -*- coding: utf-8 -*-
"""按改动自动挑选并运行受影响的单元测试（分层质量门工具）。

日常改代码只跑与改动相关的测试文件（通常几秒）；改公共底座、大重构或发版前
再用 ``--all`` 跑全量回归。纯标准库、零外部依赖，默认开启 ``--buffer`` 与
``QT_QPA_PLATFORM=offscreen``，PowerShell 下可直接执行。

用法：
    .venv\\Scripts\\python.exe scripts\\run_tests.py               # 按当前 git 改动跑受影响测试
    .venv\\Scripts\\python.exe scripts\\run_tests.py --since HEAD~1 # 按与某提交的 diff 跑
    .venv\\Scripts\\python.exe scripts\\run_tests.py feishu weather # 按关键字跑指定测试文件
    .venv\\Scripts\\python.exe scripts\\run_tests.py --all          # 跑全量基线
    .venv\\Scripts\\python.exe scripts\\run_tests.py --list         # 只看会选中哪些文件，不执行
    .venv\\Scripts\\python.exe scripts\\run_tests.py --all --profile # 输出各文件耗时排行
"""
from __future__ import annotations

import argparse
import ast
import compileall
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = ROOT / "tests"
PKG_DIR = ROOT / "floatisle"

# 公共底座模块：被大量测试间接导入。改动它们时不做全图扩散（避免日常秒检退化成全量），
# 而是运行直接针对它们的测试，并提示在提交前补跑一次 --all。
BASE_MODULES: dict[str, tuple[str, ...]] = {
    "floatisle.core.config": ("test_config.py",),
    "floatisle.core.bg": ("test_resilience.py",),
    "floatisle.core.crash": ("test_resilience.py",),
    "floatisle.ui.theme": ("test_custom_theme.py", "test_favicon.py", "test_plugin_ui.py"),
    "floatisle.ui.widgets": ("test_settings_page.py",),
    "floatisle.ui.pages.base": ("test_desktop.py", "test_plugins.py"),
    "floatisle.ui.island": (
        "test_desktop.py",
        "test_edge_strip.py",
        "test_island_schedule.py",
        "test_absorb.py",
        "test_life_leads.py",
    ),
    "floatisle.app": ("test_desktop.py",),
}

# 目录前缀 -> 对应测试文件（用于插件、示例等不通过常规 import 关联的路径）
PREFIX_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("plugins/claude_panel/", ("test_claude_panel.py",)),
    ("plugins/agent_page/", ("test_agent_page.py",)),
    ("examples/plugins/", ("test_plugin_ui.py",)),
)


def _all_test_files() -> list[Path]:
    return sorted(TESTS_DIR.glob("test_*.py"))


def _path_to_module(rel_posix: str) -> str | None:
    """将 floatisle/a/b.py 转为 floatisle.a.b；非源码 .py 返回 None。"""
    if not rel_posix.startswith("floatisle/") or not rel_posix.endswith(".py"):
        return None
    parts = rel_posix[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else None


def _module_exists(mod: str) -> bool:
    parts = mod.split(".")
    if parts[0] != "floatisle":
        return False
    base = ROOT.joinpath(*parts)
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def _extract_imports(py_file: Path, current_mod: str | None = None) -> set[str]:
    """解析单个 .py 文件中导入的所有 floatisle.* 模块名。"""
    try:
        src = py_file.read_text(encoding="utf-8-sig")
        tree = ast.parse(src, filename=str(py_file))
    except (OSError, SyntaxError):
        return set()

    mods: set[str] = set()
    pkg_parts = current_mod.split(".") if current_mod else []
    if current_mod and py_file.name != "__init__.py" and pkg_parts:
        pkg_parts = pkg_parts[:-1]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("floatisle"):
                    mods.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base_mod = node.module or ""
            if node.level > 0:
                if not pkg_parts:
                    continue
                up = node.level - 1
                anchor = pkg_parts[: len(pkg_parts) - up] if up <= len(pkg_parts) else []
                if not anchor:
                    continue
                base_mod = ".".join(anchor + ([base_mod] if base_mod else []))
            if not base_mod.startswith("floatisle"):
                continue
            matched_child = False
            for alias in node.names:
                if alias.name == "*":
                    continue
                candidate = f"{base_mod}.{alias.name}"
                if _module_exists(candidate):
                    mods.add(candidate)
                    matched_child = True
            if not matched_child:
                mods.add(base_mod)
    return mods


def _build_reverse_src_graph() -> dict[str, set[str]]:
    """构建 floatisle 内部 1 跳反向依赖表：mod -> {导入了 mod 的模块}。"""
    rev: dict[str, set[str]] = {}
    for py_file in PKG_DIR.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        mod = _path_to_module(rel)
        if not mod:
            continue
        for imported in _extract_imports(py_file, current_mod=mod):
            if imported in BASE_MODULES:
                continue
            rev.setdefault(imported, set()).add(mod)
    return rev


def _build_test_import_index() -> dict[str, set[str]]:
    """构建测试文件索引：module -> {直接导入该模块的 test_*.py 文件名}。"""
    index: dict[str, set[str]] = {}
    for test_file in _all_test_files():
        for mod in _extract_imports(test_file):
            if mod in BASE_MODULES:
                continue
            index.setdefault(mod, set()).add(test_file.name)
    return index


def _git_changed_files(since: str | None) -> list[str]:
    """获取相对工作区（或指定 git ref）变更的文件列表（POSIX 相对路径）。"""
    if since:
        cmd = ["git", "diff", "--name-only", since]
    else:
        cmd = ["git", "status", "--porcelain", "-uall"]
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        return []
    files: list[str] = []
    for raw in proc.stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        if since:
            path = line
        else:
            # porcelain 格式: "XY path" 或 "XY old -> new"
            path = raw[3:].strip()
            if " -> " in path:
                path = path.split(" -> ", 1)[1].strip()
            path = path.strip('"')
        files.append(path.replace("\\", "/"))
    return sorted(set(files))


def select_tests_for_changes(
    changed: list[str],
) -> tuple[list[Path], dict[str, list[str]], list[str], list[str]]:
    """根据变更文件列表挑选受影响的测试文件。

    返回:
        (选中的测试 Path 列表, 命中原因映射, 触及的底座模块列表, 未命中测试的源码文件列表)
    """
    existing = {p.name: p for p in _all_test_files()}
    test_index = _build_test_import_index()
    rev_src = _build_reverse_src_graph()

    reasons: dict[str, list[str]] = {}
    touched_bases: list[str] = []
    unmatched_code: list[str] = []

    def _add(test_name: str, why: str) -> None:
        if test_name in existing:
            reasons.setdefault(test_name, [])
            if why not in reasons[test_name]:
                reasons[test_name].append(why)

    for rel in changed:
        # 1) 直接修改了测试文件
        if rel.startswith("tests/test_") and rel.endswith(".py"):
            name = Path(rel).name
            if name in existing:
                _add(name, f"直接修改 {rel}")
            continue

        # 2) 目录前缀规则（插件、示例等）
        prefix_hit = False
        for prefix, targets in PREFIX_RULES:
            if rel.startswith(prefix):
                for t in targets:
                    _add(t, f"规则命中 {rel}")
                prefix_hit = True
        if prefix_hit:
            continue

        # 3) floatisle/ 下的源码
        mod = _path_to_module(rel)
        if not mod:
            continue

        hit_any = False
        if mod in BASE_MODULES:
            touched_bases.append(mod)
            for t in BASE_MODULES[mod]:
                _add(t, f"公共底座 {mod}")
                hit_any = True
            continue

        # 直接导入该模块的测试
        for t in sorted(test_index.get(mod, ())):
            _add(t, f"导入 {mod}")
            hit_any = True

        # 1 跳反向依赖：谁导入了 mod，就也跑覆盖它的测试
        for caller in sorted(rev_src.get(mod, ())):
            for t in sorted(test_index.get(caller, ())):
                _add(t, f"{caller} 依赖 {mod}")
                hit_any = True

        if not hit_any:
            unmatched_code.append(rel)

    selected = [existing[name] for name in sorted(reasons)]
    return selected, reasons, sorted(set(touched_bases)), unmatched_code


def select_tests_by_targets(targets: list[str]) -> list[Path]:
    """按用户输入的文件路径或关键字挑选测试文件。"""
    all_tests = _all_test_files()
    selected: dict[str, Path] = {}
    for raw in targets:
        needle = raw.replace("\\", "/").removesuffix(".py").lower()
        base = Path(needle).name
        for p in all_tests:
            stem = p.stem.lower()
            if stem == base or needle in stem or needle in p.name.lower():
                selected[p.name] = p
    return [selected[k] for k in sorted(selected)]


def _compile_check() -> bool:
    ok = compileall.compile_dir(str(PKG_DIR), quiet=1, force=False)
    if not ok:
        print("[FAIL] compileall 检查未通过", file=sys.stdout)
    return bool(ok)


def _run_test_files(files: list[Path], profile: bool) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if str(TESTS_DIR) not in sys.path:
        sys.path.insert(0, str(TESTS_DIR))

    loader = unittest.TestLoader()
    runner = unittest.TextTestRunner(stream=sys.stdout, verbosity=1, buffer=True)

    timings: list[tuple[float, int, str]] = []
    total_tests = 0
    total_failed = 0
    total_errors = 0
    total_skipped = 0
    t_all = time.perf_counter()

    for path in files:
        mod_name = path.stem
        t0 = time.perf_counter()
        try:
            suite = loader.loadTestsFromName(mod_name)
        except Exception as exc:  # noqa: BLE001
            print(f"[ERROR] 加载 {path.name} 失败: {exc}", file=sys.stdout)
            total_errors += 1
            continue
        count = suite.countTestCases()
        if profile:
            print(f"--- {path.name} ({count} 例) ---", file=sys.stdout)
        res = runner.run(suite)
        dt = time.perf_counter() - t0
        timings.append((dt, res.testsRun, path.name))
        total_tests += res.testsRun
        total_failed += len(res.failures)
        total_errors += len(res.errors)
        total_skipped += len(res.skipped)

    elapsed = time.perf_counter() - t_all
    print(
        f"\n汇总：{len(files)} 个文件，{total_tests} 例，"
        f"失败 {total_failed}，错误 {total_errors}，跳过 {total_skipped}，"
        f"耗时 {elapsed:.2f}s",
        file=sys.stdout,
    )

    if profile and timings:
        print("\n耗时排行（最慢前 10）：", file=sys.stdout)
        for dt, n, name in sorted(timings, reverse=True)[:10]:
            print(f"  {dt:6.2f}s | {n:4d} 例 | {name}", file=sys.stdout)

    return 0 if (total_failed == 0 and total_errors == 0) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按改动或指定目标运行浮屿单元测试")
    parser.add_argument("targets", nargs="*", help="可选：测试文件名或关键字（如 feishu weather）")
    parser.add_argument("--all", action="store_true", help="运行全量测试基线")
    parser.add_argument("--since", metavar="REF", help="按与指定 git ref（如 HEAD~1）的 diff 选测")
    parser.add_argument("--list", action="store_true", help="仅列出选中的测试文件，不执行")
    parser.add_argument("--profile", action="store_true", help="输出各测试文件耗时排行")
    parser.add_argument("--no-compile", action="store_true", help="跳过 compileall 语法检查")
    args = parser.parse_args(argv)

    if not args.list and not args.no_compile:
        if not _compile_check():
            return 1

    touched_bases: list[str] = []
    unmatched_code: list[str] = []
    reasons: dict[str, list[str]] = {}

    if args.all:
        files = _all_test_files()
    elif args.targets:
        files = select_tests_by_targets(args.targets)
        if not files:
            print(f"未匹配到任何测试文件：{', '.join(args.targets)}", file=sys.stdout)
            return 1
    else:
        changed = _git_changed_files(args.since)
        if not changed:
            print(
                "当前工作区无改动。可用 `--since HEAD~1`、`--all` 或直接传模块关键字（如 `feishu`）。",
                file=sys.stdout,
            )
            return 0
        files, reasons, touched_bases, unmatched_code = select_tests_for_changes(changed)
        if not files:
            if unmatched_code:
                print("以下源码改动暂无对应自动化测试：", file=sys.stdout)
                for p in unmatched_code:
                    print(f"  - {p}", file=sys.stdout)
                print("建议手动验证或按需运行 `--all`。", file=sys.stdout)
            else:
                print("本次改动不涉及源码或测试文件（纯文档/配置），跳过测试。", file=sys.stdout)
            return 0

    print(f"选中 {len(files)} 个测试文件：", file=sys.stdout)
    for p in files:
        why = f"  ({'; '.join(reasons[p.name])})" if p.name in reasons else ""
        print(f"  - {p.name}{why}", file=sys.stdout)

    if touched_bases:
        print(
            f"\n[提示] 改动涉及公共底座：{', '.join(touched_bases)}。"
            "日常先跑上述直接测试，提交/发版前建议补跑一次 `--all`。",
            file=sys.stdout,
        )
    if unmatched_code:
        print(
            f"[提示] 以下源码改动无直接对应测试：{', '.join(unmatched_code)}",
            file=sys.stdout,
        )

    if args.list:
        return 0

    print("", file=sys.stdout)
    return _run_test_files(files, profile=args.profile)


if __name__ == "__main__":
    raise SystemExit(main())
