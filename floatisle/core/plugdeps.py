# -*- coding: utf-8 -*-
"""插件依赖声明与检查（P5）：只声明、只检查、只反馈，**不安装**。

设计依据：`docs/插件系统/施工单-P5-依赖声明与检查.md` 与 `docs/插件系统/接口规范.md`
§3。本模块只做三件事，全部是纯计算（无 IO 副作用、无子进程、不 import 插件代码）：

1. `read_manifest()`：读插件目录里的可选 `plugin.json`（单文件插件用同名 `<stem>.json`），
   只解析 JSON 与校验字段类型，**不导入插件入口**；
2. `check()`：拿「环境快照」（解释器版本 + 已安装发行名→版本）逐项核对声明，产出
   `DependencyReport`——区分 缺失 / 版本不符 / 元信息错误 / 检查器不支持；
3. `plan_load()`：在启用集合内按插件间依赖做拓扑排序；静态检查已不可用的插件与
   环上节点，连同它们的**全部下游依赖者**一律标记 blocked（故障沿依赖链传递）。

红线（施工单 §4 / §6，AGENTS.md §2）：不跑 pip/uv/poetry，不建虚拟环境，不改主程序
依赖清单与运行环境，不通过 `sys.path` / `sys.modules` 假装隔离。core 只依赖标准库与
`core.*`，因此版本比较自带一份 PEP 440 子集实现，不引入 `packaging`（它只是打包机
的构建依赖，不在 `requirements.txt` 里，安装包运行时不保证存在）。

版本语义（`docs/插件系统/依赖检查.md` 与本节同步维护）：

- 支持 `==` `!=` `>=` `<=` `>` `<` `~=` `===`，以及 `==1.2.*` 前缀通配；
- 多个子句用逗号分隔（也接受空格）= 逻辑与；
- 空串 / `null` / `*` = 只要装了就算满足（不校验版本）；
- 裸版本 `"0.27"` 等价 `>=0.27`（「至少这个版本」的直觉读法，写死在测试里）；
- 认不出的版本串一律判为「检查器不支持」，**绝不给出「满足」的虚假结论**；
- 预发布（a/b/rc/dev/post）按 PEP 440 排序：dev < pre < 正式 < post；
- 包名做 PEP 503 规范化（小写、`-_.` 折成 `-`），另有若干「导入名 → 发行名」别名表。
"""
from __future__ import annotations

import json
import re
import sys
import threading
from collections import deque
from importlib import metadata as _metadata
from pathlib import Path

from . import crash

#: 目录型插件的元信息文件名（接口规范 §3）；单文件插件用同名 `<stem>.json`。
MANIFEST_NAME = "plugin.json"

#: 依赖模式（施工单 P5 §4）。缺省 hybrid。
DEPENDENCY_MODES = ("shared", "hybrid", "isolated")
DEFAULT_DEPENDENCY_MODE = "hybrid"

#: 本版本真正实现的模式。isolated 需要独立 venv + 独立子进程，当前没有 → 如实标记。
SUPPORTED_MODES = ("shared", "hybrid")

#: 逐项检查的状态（施工单 §5「明确区分」）。
STATUS_OK = "ok"
STATUS_MISSING = "missing"          # 包 / 插件不存在
STATUS_MISMATCH = "mismatch"        # 版本不符
STATUS_INVALID = "invalid"          # 元信息缺失或错误
STATUS_UNSUPPORTED = "unsupported"  # 模式或版本语法超出检查器能力
STATUS_UNAVAILABLE = "unavailable"  # 依赖插件存在但不可用（未启用 / 导入失败 / 在环中）

# ------------------------------------------------------------------ 名称规范化

_NAME_SEP = re.compile(r"[-_.]+")

#: 导入名 → 发行名（PEP 503 规范化后的写法）。只收真正对不上的常见项；
#: 绝大多数包两者同名，规范化之后直接就命中。
_ALIASES = {
    "pil": "pillow",
    "yaml": "pyyaml",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "bs4": "beautifulsoup4",
    "skimage": "scikit-image",
    "serial": "pyserial",
    "usb": "pyusb",
    "crypto": "pycryptodome",
    "docx": "python-docx",
    "pptx": "python-pptx",
    "fitz": "pymupdf",
    "gi": "pygobject",
    "wx": "wxpython",
    "pkg-resources": "setuptools",
    "attr": "attrs",
    "dotenv": "python-dotenv",
    "jose": "python-jose",
    "magic": "python-magic",
    "win32api": "pywin32",
    "win32con": "pywin32",
    "win32gui": "pywin32",
}


def normalize_name(name: str) -> str:
    """PEP 503 规范化：小写、`-_.` 折叠成单个 `-`。"""
    return _NAME_SEP.sub("-", str(name).strip()).lower()


# ------------------------------------------------------------------ 版本解析

_VERSION_RE = re.compile(
    r"""^\s*v?
    (?:(?P<epoch>\d+)!)?
    (?P<release>\d+(?:\.\d+)*)
    (?:[-_.]?(?P<pre_l>a|b|c|rc|alpha|beta|pre|preview)[-_.]?(?P<pre_n>\d*))?
    (?P<post>(?:-(?P<post_n1>\d+))|(?:[-_.]?(?:post|rev|r)[-_.]?(?P<post_n2>\d+)))?
    (?:[-_.]?dev[-_.]?(?P<dev_n>\d*))?
    (?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?
    \s*$""",
    re.VERBOSE | re.IGNORECASE,
)

_PRE_RANK = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "c": 2, "rc": 2, "pre": 2, "preview": 2}


def parse_version(text):
    """解析成可比较的键；认不出返回 None。

    键的结构（逐段比较即可得到 PEP 440 的排序）：
    `(epoch, release, pre_key, post_key, dev_key, local_key)`
    - `release` 去掉尾部 0，所以 `1.0 == 1.0.0`；
    - `pre_key`：有预发布 → `(0, 字母档, 序号)`；只有 dev → `(-1, 0, 0)`（排在预发布前）；
      都没有 → `(1, 0, 0)`（排在预发布后）；
    - `post_key`：`(0, 0)` / `(1, 序号)`；`dev_key`：`(1, 0)` / `(0, 序号)`；
    - `local_key`：无本地版本 `(0,)`，有则 `(1, 分段元组)`，保证 `1.0+abc > 1.0`。
    """
    if not isinstance(text, str):
        return None
    m = _VERSION_RE.match(text)
    if m is None:
        return None
    epoch = int(m.group("epoch") or 0)
    release = [int(x) for x in m.group("release").split(".")]
    while len(release) > 1 and release[-1] == 0:
        release.pop()
    pre_l = m.group("pre_l")
    dev_n = m.group("dev_n")
    if pre_l:
        pre_key = (0, _PRE_RANK.get(pre_l.lower(), 2), int(m.group("pre_n") or 0))
    elif dev_n is not None:                   # 只有 dev：1.0.dev1 < 1.0a1
        pre_key = (-1, 0, 0)
    else:
        pre_key = (1, 0, 0)
    post_raw = m.group("post_n1") or m.group("post_n2")
    post_key = (0, 0) if m.group("post") is None else (1, int(post_raw or 0))
    dev_key = (1, 0) if dev_n is None else (0, int(dev_n or 0))
    local = m.group("local")
    if local is None:
        local_key = (0,)
    else:
        parts = []
        for piece in _NAME_SEP.split(local.lower()):
            parts.append((0, int(piece), "") if piece.isdigit() else (1, 0, piece))
        local_key = (1, tuple(parts))
    return (epoch, tuple(release), pre_key, post_key, dev_key, local_key)


def compare_versions(a: str, b: str):
    """比较两个版本串；任一认不出返回 None。"""
    ka, kb = parse_version(a), parse_version(b)
    if ka is None or kb is None:
        return None
    return (ka > kb) - (ka < kb)


# ------------------------------------------------------------------ 版本约束

_OPERATORS = ("===", "~=", "==", "!=", ">=", "<=", ">", "<")
_CLAUSE_SPLIT = re.compile(r"[,;\s]+")


def _clauses(spec: str) -> list[str]:
    return [c for c in _CLAUSE_SPLIT.split(spec.strip()) if c]


def _split_operator(clause: str):
    for op in _OPERATORS:
        if clause.startswith(op):
            return op, clause[len(op):].strip()
    return "", clause


def _wildcard_prefix(text: str):
    """`1.2.*` / `1.2.x` → `1.2` 的版本键；不是通配返回 None。"""
    lowered = text.strip().lower()
    for tail in (".*", ".*", ".x"):
        if lowered.endswith(tail):
            base = lowered[: -len(tail)]
            return parse_version(base) if base else None
    return None


def spec_problem(spec) -> str | None:
    """校验约束表达式；返回问题描述（None = 可用）。"""
    if spec is None:
        return "版本约束缺失"
    if not isinstance(spec, str):
        return "版本约束必须是字符串"
    text = spec.strip()
    if text == "" or text == "*":
        return None
    for clause in _clauses(text):
        op, body = _split_operator(clause)
        if not body:
            return f"约束子句不完整：{clause!r}"
        if op == "===":
            continue
        if _wildcard_prefix(body) is not None:
            if op in ("==", "!="):
                continue
            return f"通配只支持 == / !=：{clause!r}"
        if parse_version(body) is None:
            return f"看不懂的版本：{body!r}"
    return None


def _prefix_of(key, base_key) -> bool:
    prefix = base_key[1]
    return bool(prefix) and key[1][: len(prefix)] == prefix


def _release_prefix_from_text(text: str):
    """`1.0.0` → `(1, 0)`（去掉最后一段，保留写出来的位数）。

    `~=` 的前缀必须按**字面**位数算：`parse_version` 会去掉尾部零，`1.0.0` 只剩
    `(1,)`，拿它当前缀会错误放行 2.x。这里直接读字面数字段。
    """
    m = _VERSION_RE.match(text)
    if m is None:
        return None
    parts = [int(x) for x in m.group("release").split(".")]
    return tuple(parts[:-1]) if len(parts) > 1 else tuple(parts)


def _clause_match(key, version_text: str, clause: str) -> bool:
    op, body = _split_operator(clause)
    if body == "":
        return False
    if op == "":
        op = "=="                      # 不会走到：裸版本前面已改写成 >=
    if op == "===":
        return version_text.strip().lower() == body.lower()
    wildcard = _wildcard_prefix(body)
    if wildcard is not None:
        hit = _prefix_of(key, wildcard)
        return not hit if op == "!=" else hit
    base = parse_version(body)
    if base is None:
        return False
    if op == "~=":
        if key < base:
            return False
        prefix = _release_prefix_from_text(body)
        if prefix is None:
            return False
        return key[1][: len(prefix)] == prefix
    if op == "==":
        return key == base
    if op == "!=":
        return key != base
    if op == ">=":
        return key >= base
    if op == "<=":
        return key <= base
    if op == ">":
        return key > base
    return key < base


def matches(version: str, spec: str) -> bool:
    """版本是否满足约束。版本或约束认不出时返回 False（调用方先用 spec_problem 判过）。"""
    key = parse_version(version)
    if key is None or spec is None:
        return False
    text = str(spec).strip()
    if text == "" or text == "*":
        return True
    for clause in _clauses(text):
        op, body = _split_operator(clause)
        if not op:
            if not _clause_match(key, version, ">=" + body):
                return False
            continue
        if not _clause_match(key, version, clause):
            return False
    return True


# ------------------------------------------------------------------ 环境快照

_INSTALLED: dict[str, str] | None = None
_INSTALLED_LOCK = threading.Lock()


def installed_packages() -> dict[str, str]:
    """当前解释器里已安装的「规范化发行名 → 版本」。进程内只扫一次。"""
    global _INSTALLED
    with _INSTALLED_LOCK:
        if _INSTALLED is not None:
            return _INSTALLED
        found: dict[str, str] = {}
        broken = 0
        try:
            dists = list(_metadata.distributions())
        except Exception:  # noqa: BLE001  —— 元数据目录坏掉也不能拖死启动
            crash.warn("plugin/deps 读取已安装包列表失败，依赖检查降级为「无法判断」")
            dists = []
        for dist in dists:
            try:
                name = dist.metadata["Name"]
                version = dist.version
            except Exception:  # noqa: BLE001  —— 单个发行包元数据坏了跳过
                broken += 1
                continue
            if not name:
                broken += 1
                continue
            found[normalize_name(name)] = str(version or "")
        if broken:
            crash.warn(f"plugin/deps 有 {broken} 个发行包元数据不可读，未计入环境快照")
        _INSTALLED = found
        return _INSTALLED


def reset_cache() -> None:
    """丢掉已安装包缓存（换环境 / 测试用）。"""
    global _INSTALLED
    with _INSTALLED_LOCK:
        _INSTALLED = None


def runtime_python_version() -> str:
    return "%d.%d.%d" % sys.version_info[:3]


class Env:
    """依赖检查的环境快照：解释器版本 + 已安装发行名→版本。

    纯数据、无副作用。生产路径用 `Env.from_runtime()`；测试直接构造，不碰真实环境。
    """

    __slots__ = ("python_version", "packages")

    def __init__(self, python_version: str | None = None, packages: dict | None = None):
        self.python_version = python_version
        self.packages: dict[str, str] = {}
        for key, value in (packages or {}).items():
            if isinstance(key, str) and value is not None:
                self.packages[normalize_name(key)] = str(value)

    @classmethod
    def from_runtime(cls) -> "Env":
        return cls(runtime_python_version(), installed_packages())

    def version_of(self, name: str):
        """按发行名（也接受导入名，走别名表）查版本；没有返回 None。"""
        if not isinstance(name, str) or not name:
            return None
        key = normalize_name(name)
        if key in self.packages:
            return self.packages[key]
        alias = _ALIASES.get(key)
        if alias is not None:
            return self.packages.get(alias)
        return None

    def describe(self) -> str:
        return f"Python {self.python_version}，已安装 {len(self.packages)} 个发行包"


# ------------------------------------------------------------------ 元信息


def manifest_path(name: str, path: Path) -> Path:
    """元信息文件位置：目录型 `<dir>/plugin.json`，单文件型 `<stem>.json`。"""
    path = Path(path)
    return path / MANIFEST_NAME if path.is_dir() else path.with_suffix(".json")


def _is_version_text(value) -> bool:
    return isinstance(value, str) and parse_version(value) is not None


def validate(meta: dict, name: str) -> str | None:
    """字段合法性；返回第一条问题（None = 全部可用）。只查结构，不碰环境。"""
    if not isinstance(meta, dict):
        return f"{MANIFEST_NAME} 顶层必须是对象"
    if "id" in meta:
        pid = meta["id"]
        if not isinstance(pid, str):
            return "id 必须是字符串"
        if pid != name:
            return f"id {pid!r} 必须与插件名 {name!r} 一致"
    for field in ("name", "description", "entry"):
        if field in meta and not isinstance(meta[field], str):
            return f"{field} 必须是字符串"
    if "version" in meta and not _is_version_text(meta["version"]):
        return "version 必须是可解析的版本字符串（如 1.0.0）"
    if "api_version" in meta:
        av = meta["api_version"]
        if isinstance(av, bool) or not isinstance(av, int) or av < 1:
            return "api_version 必须是正整数"
    if "dependency_mode" in meta:
        mode = meta["dependency_mode"]
        if not isinstance(mode, str) or mode not in DEPENDENCY_MODES:
            return f"dependency_mode 必须是 {' / '.join(DEPENDENCY_MODES)} 之一"
    if "dependencies" in meta:
        deps = meta["dependencies"]
        if not isinstance(deps, dict):
            return "dependencies 必须是对象"
        if "python" in deps and not isinstance(deps["python"], str):
            return "dependencies.python 必须是字符串"
        if "packages" in deps:
            packages = deps["packages"]
            if not isinstance(packages, dict):
                return "dependencies.packages 必须是对象"
            for key, value in packages.items():
                if not isinstance(key, str) or not key:
                    return "dependencies.packages 的键必须是包名字符串"
                if value is not None and not isinstance(value, str):
                    return f"dependencies.packages[{key!r}] 必须是字符串或 null"
        if "plugins" in deps:
            plugins = deps["plugins"]
            if not isinstance(plugins, list):
                return "dependencies.plugins 必须是数组"
            for item in plugins:
                if not isinstance(item, str) or not item:
                    return "dependencies.plugins 的项必须是非空字符串"
    return None


def read_manifest(name: str, path: Path):
    """读并校验元信息；返回 `(meta, problem)`。

    - 文件不存在：`(None, None)` —— 未声明依赖是合法状态（兼容 P4 之前的插件）；
    - JSON 坏 / 顶层不是对象：`(None, 问题描述)`；
    - 结构有问题：`(meta, 问题描述)`，meta 仍带出来供展示。
    """
    target = manifest_path(name, path)
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, None
    except OSError as e:
        return None, f"元信息读取失败：{e}"
    try:
        meta = json.loads(text)
    except ValueError as e:
        return None, f"{MANIFEST_NAME} 不是合法 JSON：{e}"
    if not isinstance(meta, dict):
        return None, f"{MANIFEST_NAME} 顶层必须是对象"
    return meta, validate(meta, name)


def declared_plugin_deps(meta) -> list[str]:
    """声明里依赖的插件 id（去重保序）；结构不对时返回空。"""
    if not isinstance(meta, dict):
        return []
    deps = meta.get("dependencies")
    if not isinstance(deps, dict):
        return []
    raw = deps.get("plugins")
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item and item not in out:
            out.append(item)
    return out


def declared_mode(meta) -> str:
    mode = meta.get("dependency_mode") if isinstance(meta, dict) else None
    return mode if isinstance(mode, str) and mode in DEPENDENCY_MODES else DEFAULT_DEPENDENCY_MODE


# ------------------------------------------------------------------ 检查结果


class DependencyReport:
    """一个插件的依赖检查结果（可诊断、可序列化给界面用）。

    `status` 取第一条给出的失败原因（先到先得），`checks` 保留全部逐项明细，
    所以「包缺失 + 插件未启用」这类复合问题都能在界面上一并看到。
    """

    __slots__ = ("plugin_id", "mode", "mode_supported", "status", "reasons", "checks")

    def __init__(self, plugin_id: str, mode: str = DEFAULT_DEPENDENCY_MODE,
                 mode_supported: bool = True):
        self.plugin_id = plugin_id
        self.mode = mode
        self.mode_supported = mode_supported
        self.status = STATUS_OK
        self.reasons: list[str] = []
        self.checks: list[dict] = []

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK

    def fail(self, status: str, reason: str = "") -> None:
        if status == STATUS_OK:
            return
        if self.status == STATUS_OK:
            self.status = status
        if reason and reason not in self.reasons:
            self.reasons.append(reason)

    def add(self, kind: str, name: str, spec: str, found, status: str,
            detail: str = "") -> None:
        self.checks.append({"kind": kind, "name": name, "spec": spec,
                            "found": found, "status": status, "detail": detail})
        if status != STATUS_OK:
            self.fail(status, detail or f"{name} {status}")

    def summary(self) -> str:
        return "；".join(self.reasons) if self.reasons else "依赖满足"

    def to_dict(self) -> dict:
        return {"plugin_id": self.plugin_id, "ok": self.ok, "status": self.status,
                "mode": self.mode, "mode_supported": self.mode_supported,
                "reasons": list(self.reasons),
                "checks": [dict(c) for c in self.checks]}


def invalid_report(plugin_id: str, problem: str) -> DependencyReport:
    """元信息缺失/格式错误的报告（此时无从得知 mode，按缺省 hybrid）。"""
    report = DependencyReport(plugin_id)
    report.fail(STATUS_INVALID, problem)
    return report


# ------------------------------------------------------------------ 检查本体


def check(plugin_id: str, meta, env: Env, discovered, enabled,
          api_version: int) -> DependencyReport:
    """核对一个插件的依赖声明。`meta` 为 None（未声明）时直接通过。

    `discovered` 是发现到的插件名集合，`enabled` 是 `plugins.enabled` 里的名字集合；
    `api_version` 是主程序当前 PLUGIN_API_VERSION（由 plugin.py 传入，避免循环导入）。
    """
    mode = declared_mode(meta)
    report = DependencyReport(plugin_id, mode, mode in SUPPORTED_MODES)
    if mode not in SUPPORTED_MODES:
        report.fail(STATUS_UNSUPPORTED,
                    f"{mode} 模式尚未支持：本版本没有独立虚拟环境与独立子进程运行能力，"
                    "需要人工准备环境后手动运行，不能在同一进程里假装隔离")
    if not isinstance(meta, dict):
        return report
    declared_api = meta.get("api_version")
    if isinstance(declared_api, int) and not isinstance(declared_api, bool):
        if declared_api != api_version:
            report.add("api", "api_version", str(api_version), declared_api,
                       STATUS_UNSUPPORTED,
                       f"接口版本 {declared_api} 与主程序 {api_version} 不兼容")
    deps = meta.get("dependencies")
    if not isinstance(deps, dict):
        return report

    python_spec = deps.get("python")
    if python_spec is not None:
        problem = spec_problem(python_spec)
        current = env.python_version
        if problem is not None:
            report.add("python", "python", str(python_spec), current,
                       STATUS_UNSUPPORTED, f"Python 约束无法解析：{problem}")
        elif current is None or parse_version(current) is None:
            report.add("python", "python", python_spec, current, STATUS_UNSUPPORTED,
                       "无法确定当前 Python 版本，不能判断是否满足")
        elif matches(current, python_spec):
            report.add("python", "python", python_spec, current, STATUS_OK)
        else:
            report.add("python", "python", python_spec, current, STATUS_MISMATCH,
                       f"需要 Python {python_spec}，当前 {current}")

    packages = deps.get("packages")
    if isinstance(packages, dict):
        for raw_name in sorted(packages):
            _check_package(report, env, raw_name, packages[raw_name])

    plugins = deps.get("plugins")
    if isinstance(plugins, list):
        for dep in declared_plugin_deps(meta):
            if dep not in discovered:
                report.add("plugin", dep, "", None, STATUS_MISSING,
                           f"依赖插件 {dep} 不存在（未发现同名插件目录或文件）")
            elif dep not in enabled:
                report.add("plugin", dep, "", "未启用", STATUS_UNAVAILABLE,
                           f"依赖插件 {dep} 未启用（不会自动启用，请在设置页手动开启）")
            else:
                report.add("plugin", dep, "", "已启用", STATUS_OK)
    return report


def _check_package(report: DependencyReport, env: Env, raw_name: str, spec) -> None:
    problem = spec_problem(spec) if spec is not None else None
    if spec is not None and problem is not None:
        report.add("package", raw_name, str(spec), None, STATUS_UNSUPPORTED,
                   f"{raw_name} 的版本约束无法解析：{problem}")
        return
    found = env.version_of(raw_name)
    if found is None:
        report.add("package", raw_name, "" if spec is None else str(spec), None,
                   STATUS_MISSING,
                   f"缺少依赖包 {raw_name}（若 {raw_name} 是导入名，请改用发行名声明）")
        return
    if spec is None or str(spec).strip() in ("", "*"):
        report.add("package", raw_name, "", found, STATUS_OK)
        return
    if parse_version(found) is None:
        report.add("package", raw_name, str(spec), found, STATUS_UNSUPPORTED,
                   f"{raw_name} 已安装但版本号 {found!r} 无法解析，不能判断是否满足")
        return
    if matches(found, str(spec)):
        report.add("package", raw_name, str(spec), found, STATUS_OK)
    else:
        report.add("package", raw_name, str(spec), found, STATUS_MISMATCH,
                   f"{raw_name} 需要 {spec}，当前 {found}")


def mark_unavailable(report: DependencyReport, reason: str) -> None:
    """前置导入失败 / 未启用等运行期事实，回头补进已有报告。"""
    report.fail(STATUS_UNAVAILABLE, reason)


# ------------------------------------------------------------------ 加载顺序


def _cycle_path(start: str, edges: dict, nodes: set) -> list[str]:
    """从 start 出发找一条回到 start 的最短路径；找不到返回 [start]。"""
    from collections import deque

    prev: dict[str, str] = {}
    queue = deque()
    for dep in edges.get(start, ()):
        if dep == start:
            return [start, start]
        if dep in nodes and dep not in prev:
            prev[dep] = start
            queue.append(dep)
    while queue:
        cur = queue.popleft()
        for nxt in edges.get(cur, ()):
            if nxt == start:
                path = [cur]
                while path[-1] != start:
                    path.append(prev[path[-1]])
                path.reverse()
                path.append(start)
                return path
            if nxt in nodes and nxt not in prev:
                prev[nxt] = cur
                queue.append(nxt)
    return [start]


def plan_load(edges: dict,
              unavailable: dict | None = None) -> tuple[list[str], dict[str, str]]:
    """按插件间依赖排序可加载集合；返回 `(加载顺序, 被挡的插件 → 原因)`。

    `edges` 是「插件名 → 声明依赖的插件名列表」，**应当包含全部启用插件**（含依赖
    检查没通过的那些）：只有依赖者自己也在表里，才能顺着依赖链把故障往下传。
    `unavailable` 是「静态检查已判不可用的插件 → 原始原因」，它们既不进加载顺序，
    也不出现在返回的 `blocked` 里——那些插件的状态与报告由调用方在前面填好。

    传播是传递闭包：`C → B → A` 里 A 不可用（或自依赖、在环上）时，B 与 C 都被
    挡，原因里带出**直接**依赖的那个插件名与它自己的原因，便于定位第一现场。
    指向表外的依赖不构成边（那种插件在 `check()` 阶段已被判 missing，依赖者自己
    早就不可用了）。

    采用 Kahn 拓扑，就绪集合按名字排序，因此无依赖时顺序与 `discover()` 的按名
    排序一致。环上节点与环的下游节点都不进入加载顺序，原因里带出环节点。
    """
    known = dict(unavailable or {})
    names = sorted(edges)
    blocked: dict[str, str] = {}
    reason_of: dict[str, str] = {n: known[n] for n in names if n in known}
    for name in names:
        if name in known:
            continue
        if name in (edges.get(name) or ()):
            blocked[name] = f"插件依赖了自己：{name}"
            reason_of[name] = blocked[name]
    users: dict[str, list[str]] = {n: [] for n in names}
    for name in names:
        for dep in edges.get(name) or ():
            if dep != name and dep in users and name not in users[dep]:
                users[dep].append(name)
    queue = deque(reason_of)
    while queue:                              # 故障沿「依赖 → 依赖者」传递
        current = queue.popleft()
        for user in users[current]:
            if user in reason_of:
                continue
            blocked[user] = f"依赖插件 {current} 不可用（{reason_of[current]}）"
            reason_of[user] = blocked[user]
            queue.append(user)

    active = [n for n in names if n not in reason_of]
    indegree = {n: 0 for n in active}
    for name in active:
        for dep in edges[name]:
            if dep != name and dep in indegree:
                indegree[name] += 1
    ready = sorted(n for n in active if indegree[n] == 0)
    order: list[str] = []
    while ready:
        current = ready.pop(0)
        order.append(current)
        for user in users[current]:
            if user not in indegree:
                continue
            indegree[user] -= 1
            if indegree[user] == 0:
                ready.append(user)
                ready.sort()

    rest = [n for n in active if n not in order]
    if rest:
        rest_set = set(rest)
        cycle_members: set[str] = set()
        paths: dict[str, list[str]] = {}
        for name in rest:
            path = _cycle_path(name, edges, rest_set)
            if len(path) > 1:
                cycle_members.add(name)
                paths[name] = path
        for name in rest:
            if name in cycle_members:
                blocked[name] = "循环依赖：" + " → ".join(paths[name])
        pending = [n for n in rest if n not in blocked]
        while pending:                        # 环的下游：一路带出第一现场
            left: list[str] = []
            for name in pending:
                hit = next((d for d in edges.get(name) or ()
                            if d != name and d in blocked), None)
                if hit is None:
                    left.append(name)
                    continue
                blocked[name] = f"依赖插件 {hit} 不可用（{blocked[hit]}）"
            if left == pending:               # 没进展 = 剩下的不在任何故障下游
                break
            pending = left
        for name in pending:
            blocked[name] = "依赖插件不可用（依赖链上有循环依赖）"
    return order, blocked
